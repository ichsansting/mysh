from concurrent.futures import ThreadPoolExecutor
from configparser import RawConfigParser
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import shlex
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs

PLUGIN_CACHE = Path(os.environ.get("TF_PLUGIN_CACHE_DIR", str(Path.home() / ".terraform.d/plugin-cache"))).expanduser().resolve()

# Skip comments and heredocs so example text cannot become a module override.
TOKENS = re.compile(
    r'(?P<comment>\#[^\n]*|//[^\n]*|/\*.*?\*/)'
    r'|(?P<heredoc><<-?(?P<marker>[\w-]+)[^\n]*\n.*?^\s*(?P=marker)\s*$)'
    r'|(?P<string>"(?:\\.|[^"\\])*")'
    r'|(?P<token>[\w-]+|[^\s])', re.MULTILINE | re.DOTALL,
)
TRAVELOKA = re.compile(
    r'^(?:git::)?(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/|github\.com/)'
    r'traveloka/([^/?]+)(?://([^?]*))?(?:\?(.*))?$'
)


# shortcut: literal sources only; use an HCL parser if computed sources are adopted.
def native_module_sources(configuration):
    modules = {}
    tokens = [match.group() for match in TOKENS.finditer(configuration)
              if match.lastgroup in ("string", "token")]
    depth = 0
    module = None
    for index, token in enumerate(tokens):
        if (depth == 0 and token == "module" and index + 2 < len(tokens)
                and tokens[index + 1].startswith('"') and tokens[index + 2] == "{"):
            module = json.loads(tokens[index + 1])
        if (depth == 1 and module and token == "source" and index + 2 < len(tokens)
                and tokens[index + 1] == "=" and tokens[index + 2].startswith('"')):
            modules[module] = json.loads(tokens[index + 2])
        depth += (token == "{") - (token == "}")
        if depth == 0 and token == "}":
            module = None
    return modules


def module_sources(directory):
    modules = {}
    filenames = sorted([*directory.glob("*.tf"), *directory.glob("*.tf.json")])
    filenames.sort(key=lambda path: path.name in ("override.tf", "override.tf.json")
                   or path.name.endswith(("_override.tf", "_override.tf.json")))
    for filename in filenames:
        configuration = filename.read_text()
        if filename.name.endswith(".json"):
            module_blocks = json.loads(configuration).get("module", {})
            modules.update({name: settings["source"] for name, settings in module_blocks.items()
                            if "source" in settings})
            continue
        modules.update(native_module_sources(configuration))
    return modules


def expand_sparse_module(directory):
    existing_parent = directory
    while not existing_parent.is_dir() and existing_parent != existing_parent.parent:
        existing_parent = existing_parent.parent
    git_root = subprocess.run(["git", "-C", str(existing_parent), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True)
    if git_root.returncode:
        return
    checkout = Path(git_root.stdout.strip()).resolve()
    relative_path = directory.relative_to(checkout)
    if relative_path == Path("."):
        return
    sparse = subprocess.run(["git", "-C", str(checkout), "config", "--bool", "core.sparseCheckout"],
                            capture_output=True, text=True)
    if sparse.stdout.strip() == "true":
        subprocess.run(["git", "-C", str(checkout), "sparse-checkout", "add", "--", str(relative_path)], check=True)


@cache
def ref_worktree(checkout, reference, cache_directory, upgrade):
    reference_cache = cache_directory / checkout.parent.name / hashlib.sha256(reference.encode()).hexdigest()
    if reference_cache.is_file() and not upgrade:
        commit = reference_cache.read_text().strip()
    else:
        subprocess.run(["git", "-C", str(checkout), "fetch", "--no-tags", "--", "origin", reference], check=True)
        commit = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "--verify", "FETCH_HEAD^{commit}"], text=True).strip()
    module_cache = checkout.parent / "refs"
    module_cache.mkdir(parents=True, exist_ok=True)
    cached_worktree = module_cache / commit
    if cached_worktree.is_dir():
        worktree = cached_worktree
    else:
        branch = "tf-module-" + commit
        existing_branch = subprocess.run(["git", "-C", str(checkout), "show-ref", "--verify", "--quiet", "refs/heads/" + branch])
        if existing_branch.returncode not in (0, 1):
            existing_branch.check_returncode()
        worktree_setting = "worktree-path=" + json.dumps(str(cached_worktree), ensure_ascii=False)
        command = ["wt", "-C", str(checkout), "--config-set", worktree_setting,
                   "switch", branch, "--no-hooks", "--no-cd", "--format=json"]
        if existing_branch.returncode == 1:
            command.extend(["--create", "--base", commit])
        worktree = Path(json.loads(subprocess.check_output(command, text=True))["path"]).resolve()
    actual_commit = subprocess.check_output(["git", "-C", str(worktree), "rev-parse", "HEAD"], text=True).strip()
    if actual_commit != commit:
        raise ValueError(f"Worktree {worktree} has moved away from requested ref {reference}; expected {commit}")
    if worktree != cached_worktree:
        if worktree == checkout.resolve():
            raise ValueError(f"Cannot move the main checkout into the module cache: {worktree}")
        subprocess.run(["git", "-C", str(checkout), "worktree", "move", str(worktree), str(cached_worktree)], check=True)
        worktree = cached_worktree
    reference_cache.parent.mkdir(parents=True, exist_ok=True)
    descriptor, filename = tempfile.mkstemp(dir=reference_cache.parent)
    try:
        with os.fdopen(descriptor, "w") as cached_reference:
            cached_reference.write(commit)
        os.replace(filename, reference_cache)
    finally:
        Path(filename).unlink(missing_ok=True)
    return worktree


def resolve_module_path(checkout, subdirectory, source):
    module_path = (checkout / (subdirectory or "")).resolve()
    if not module_path.is_relative_to(checkout.resolve()):
        raise ValueError(f"Module path escapes Traveloka checkout: {source}")
    return module_path


def module_override(directory, source, cache_directory, upgrade):
    match = TRAVELOKA.fullmatch(source)
    if not match:
        if source.startswith(("./", "../", "/")):
            return None, directory / source
        return None, None
    repository = match[1].removesuffix(".git")
    if repository in ("", ".", ".."):
        raise ValueError(f"Invalid Traveloka repository: {source}")
    checkout = PLUGIN_CACHE.parent / "module-cache" / repository / "checkout"
    module_path = resolve_module_path(checkout, match[2], source)
    if not checkout.exists():
        checkout.parent.mkdir(parents=True, exist_ok=True)
        print(f"terraform local: cloning traveloka/{repository} -> {checkout}", file=sys.stderr)
        subprocess.run(["gh", "repo", "clone", f"traveloka/{repository}", str(checkout),
                        "--", "--depth", "1", "--filter=blob:none", "--sparse"], check=True)
    reference = parse_qs(match[3] or "").get("ref", ["HEAD"])[0]
    checkout = ref_worktree(checkout, reference, cache_directory, upgrade)
    module_path = resolve_module_path(checkout, match[2], source)
    local_source = checkout.resolve().as_uri()
    subdirectory = module_path.relative_to(checkout.resolve())
    # Preserve repository ancestry for nested modules that reference ../../.
    if subdirectory != Path("."):
        local_source += "//" + subdirectory.as_posix()
    return {"source": local_source}, module_path


def repository_overrides(directory, sources, cache_directory, upgrade):
    # One queue owns each repository because fetches share FETCH_HEAD and worktree metadata.
    return {name: module_override(directory, source, cache_directory, upgrade) for name, source in sources.items()}


def directory_overrides(directory, cache_directory, upgrade):
    replacements = {}
    children = []
    sources = module_sources(directory)
    if not sources:
        return replacements, children
    queues = {}
    for name, source in sources.items():
        match = TRAVELOKA.fullmatch(source)
        repository = match[1].removesuffix(".git") if match else None
        queues.setdefault(repository, {})[name] = source
    resolved_sources = {}
    with ThreadPoolExecutor(max_workers=len(queues)) as executor:
        futures = [executor.submit(repository_overrides, directory, queue, cache_directory, upgrade) for queue in queues.values()]
        for future in futures:
            resolved_sources.update(future.result())
    for name in sources:
        settings, module_path = resolved_sources[name]
        if settings is not None:
            replacements[name] = settings
        if module_path is not None:
            children.append(module_path)
    return replacements, children


def local_overrides(root, upgrade=False):
    # Keep each working directory on its selected commits until explicitly upgraded.
    cache_directory = (root / (os.environ.get("TF_DATA_DIR") or ".terraform") / "traveloka-module-refs").resolve()
    pending = [root]
    visited = set()
    overrides = {}
    while pending:
        directory = pending.pop().resolve()
        if directory in visited:
            continue
        visited.add(directory)
        expand_sparse_module(directory)
        if not directory.is_dir():
            raise ValueError(f"Missing local module directory: {directory}")
        replacements, children = directory_overrides(directory, cache_directory, upgrade)
        pending.extend(children)
        if replacements:
            overrides[directory] = {"module": replacements}
    return overrides


def module_sources_match(configured, installed):
    if configured.startswith(("./", "../", "/")):
        return os.path.normpath(configured) == os.path.normpath(installed)
    return configured == installed


def write_json_atomically(filename, configuration):
    descriptor, temporary = tempfile.mkstemp(dir=filename.parent)
    try:
        with os.fdopen(descriptor, "w") as destination:
            json.dump(configuration, destination)
        os.replace(temporary, filename)
    finally:
        Path(temporary).unlink(missing_ok=True)


def materialize_installed_module(directory):
    if not directory.is_symlink() or not directory.is_dir():
        return
    with tempfile.TemporaryDirectory(prefix=".traveloka-module-", dir=directory.parent) as staging:
        copied = Path(staging) / "module"
        shutil.copytree(directory.resolve(), copied, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", ".terraform", "traveloka_local_*_override.tf.json"))
        target = os.readlink(directory)
        directory.unlink()
        try:
            os.replace(copied, directory)
        except OSError:
            directory.symlink_to(target, target_is_directory=True)
            raise


def materialize_installed_modules(root):
    data_directory = root / (os.environ.get("TF_DATA_DIR") or ".terraform")
    manifest_path = data_directory / "modules/modules.json"
    if not manifest_path.is_file():
        return
    manifest = json.loads(manifest_path.read_text())
    if legacy_module_manifest(manifest):
        return
    for directory in manifest_path.parent.iterdir():
        materialize_installed_module(directory)
    installed = {module["Key"]: module for module in manifest["Modules"]}
    for module in sorted(manifest["Modules"], key=lambda module: module["Key"].count(".")):
        if not module["Key"] or not module["Source"].startswith(("./", "../")):
            continue
        parent_key, _, _ = module["Key"].rpartition(".")
        parent_directory = root / installed[parent_key]["Dir"]
        module["Dir"] = os.path.relpath(os.path.abspath(parent_directory / module["Source"]), root)
    write_json_atomically(manifest_path, manifest)
    for module in manifest["Modules"]:
        directory = root / module["Dir"]
        if not module["Key"] or not directory.resolve().is_relative_to(manifest_path.parent.resolve()):
            continue
        # Installed copies must retain the execution sources after transient overrides disappear.
        sources = {child["Key"].rpartition(".")[2]: {"source": child["Source"]}
                   for child in manifest["Modules"] if child["Key"].rpartition(".")[0] == module["Key"]}
        if sources:
            write_json_atomically(directory / "traveloka_local_installed_override.tf.json", {"module": sources})


def set_installed_overrides(root, enabled):
    data_directory = root / (os.environ.get("TF_DATA_DIR") or ".terraform")
    manifest_path = data_directory / "modules/modules.json"
    if not manifest_path.is_file():
        return
    modules = json.loads(manifest_path.read_text())["Modules"]
    directories = {root / module["Dir"] for module in modules if module["Key"]}
    pattern = "*_override.tf.json.disabled" if enabled else "*_override.tf.json"
    filenames = (filename for directory in directories for filename in directory.glob(pattern))
    for filename in filenames:
        if (not filename.parent.resolve().is_relative_to(manifest_path.parent.resolve())
                or not filename.name.startswith(("traveloka_local_", "zzzz_traveloka_roles_"))):
            continue
        name = filename.name.removesuffix(".disabled") if enabled else filename.name + ".disabled"
        os.replace(filename, filename.with_name(name))


def restore_execution_sources(root):
    set_installed_overrides(root, enabled=True)
    data_directory = root / (os.environ.get("TF_DATA_DIR") or ".terraform")
    snapshot_path = data_directory / "traveloka-module-sources.json"
    manifest_path = data_directory / "modules/modules.json"
    if not snapshot_path.is_file() or not manifest_path.is_file():
        return
    snapshots = json.loads(snapshot_path.read_text())
    manifest = json.loads(manifest_path.read_text())
    changed = False
    for module in manifest["Modules"]:
        snapshot = snapshots.get(module["Key"])
        if snapshot is None or module["Dir"] != snapshot["Dir"] or module["Source"] != snapshot["original"]:
            continue
        module["Source"] = snapshot["execution"]
        changed = True
    if changed:
        write_json_atomically(manifest_path, manifest)


def editor_module_source(source):
    address = source.removeprefix("git::")
    if address.startswith("git@github.com:"):
        return "git::ssh://git@github.com/" + address.removeprefix("git@github.com:")
    if address.startswith("github.com/"):
        package, _, query = address.partition("?")
        repository, separator, subdirectory = package.partition("//")
        package = repository.removesuffix(".git") + ".git" + separator + subdirectory
        return "git::https://" + package + ("?" + query if query else "")
    return source


def publish_installed_module_manifests(root, data_directory, modules):
    installed_directory = data_directory.resolve()
    for module in modules:
        directory = Path(os.path.abspath(root / module["Dir"]))
        if not module["Key"] or not directory.resolve().is_relative_to(installed_directory):
            continue
        prefix = module["Key"] + "."
        children = [{**child, "Key": child["Key"][len(prefix):],
                     "Dir": os.path.relpath(root / child["Dir"], directory)}
                    for child in modules if child["Key"].startswith(prefix)]
        if not children:
            continue
        manifest_path = directory / ".terraform/modules/modules.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        # Terraform LS resolves remote calls against the edited directory's own manifest.
        write_json_atomically(manifest_path, {"Modules": [{"Key": "", "Source": "", "Dir": "."}, *children]})


def legacy_module_manifest(manifest):
    modules = manifest.get("Modules", [])
    return bool(modules) and all(re.match(r"^\d+\.[^;]+;", module.get("Key", "")) for module in modules)


def publish_editor_sources(root):
    data_directory = root / (os.environ.get("TF_DATA_DIR") or ".terraform")
    manifest_path = data_directory / "modules/modules.json"
    if not manifest_path.is_file():
        return
    manifest = json.loads(manifest_path.read_text())
    if legacy_module_manifest(manifest):
        return
    # Terraform LS treats override blocks as duplicate declarations, so hide them between commands.
    set_installed_overrides(root, enabled=False)
    installed = {module["Key"]: module for module in manifest["Modules"]}
    snapshots = {}
    for module in manifest["Modules"]:
        if not module["Key"]:
            continue
        parent_key, _, name = module["Key"].rpartition(".")
        directory = root / installed[parent_key]["Dir"]
        original = module_sources(directory).get(name)
        if original is None:
            continue
        original = editor_module_source(original)
        if original == module["Source"]:
            continue
        snapshots[module["Key"]] = {"Dir": module["Dir"], "original": original, "execution": module["Source"]}
        module["Source"] = original
    # Save execution sources first, so an interrupted publication remains recoverable.
    write_json_atomically(data_directory / "traveloka-module-sources.json", snapshots)
    if snapshots:
        write_json_atomically(manifest_path, manifest)
    publish_installed_module_manifests(root, data_directory, manifest["Modules"])


def modules_need_init(root):
    data_directory = root / (os.environ.get("TF_DATA_DIR") or ".terraform")
    try:
        manifest = json.loads((data_directory / "modules/modules.json").read_text())
        installed_modules = {module["Key"]: module for module in manifest["Modules"]}
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
        return True
    pending = [("", root)]
    visited = set()
    while pending:
        parent_key, directory = pending.pop()
        if not directory.is_dir():
            return True
        visited.add(parent_key)
        sources = module_sources(directory)
        children = {f"{parent_key}.{name}" if parent_key else name: source
                    for name, source in sources.items()}
        if any(key not in installed_modules or not module_sources_match(source, installed_modules[key]["Source"])
               for key, source in children.items()):
            return True
        pending.extend((key, (root / installed_modules[key]["Dir"]).resolve()) for key in children)
    return visited != installed_modules.keys()


def role_modules_installed(root):
    data_directory = (root / (os.environ.get("TF_DATA_DIR") or ".terraform")).resolve()
    try:
        manifest = json.loads((data_directory / "modules/modules.json").read_text())
        source_prefix = (data_directory / "traveloka-role-modules").as_uri() + "/"
        return any(module["Source"].startswith(source_prefix) for module in manifest["Modules"])
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
        return False


def backend_needs_init(root, filename):
    # shortcut: scalar backend settings only; use an HCL parser for nested settings.
    tokens = [match.group() for match in TOKENS.finditer((root / filename).read_text())
              if match.lastgroup in ("string", "token")]
    if len(tokens) % 3 or any(tokens[index + 1] != "=" for index in range(0, len(tokens), 3)):
        raise ValueError(f"Cannot compare non-scalar backend settings in {filename}; run explicit init")
    settings = {tokens[index]: json.loads(tokens[index + 2]) for index in range(0, len(tokens), 3)}
    data_directory = root / (os.environ.get("TF_DATA_DIR") or ".terraform")
    try:
        cached_backend = json.loads((data_directory / "terraform.tfstate").read_text())["backend"]["config"]
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
        return True
    return any(cached_backend.get(key) != setting for key, setting in settings.items())


def modules_upgrade_requested(command, arguments):
    flag = {"init": "-upgrade", "get": "-update"}.get(command)
    if flag is None:
        return False
    options = shlex.split(os.environ.get("TF_CLI_ARGS", ""))
    options += shlex.split(os.environ.get("TF_CLI_ARGS_" + command, "")) + arguments
    settings = [option for option in options if option.split("=", 1)[0] == flag]
    return bool(settings) and settings[-1].partition("=")[2] in ("", "true", "1", "t", "T", "TRUE", "True")


def apply_uses_saved_plan(arguments):
    options_with_values = {"-backup", "-invoke", "-lock-timeout", "-parallelism", "-replace",
                           "-state", "-state-out", "-target", "-var", "-var-file"}
    remaining = iter(arguments)
    for argument in remaining:
        if argument in options_with_values:
            next(remaining, None)
            continue
        if not argument.startswith("-"):
            return True
    return False


def initialize(terraform, arguments, backend_file):
    chdir = arguments[:1] if arguments[0].startswith("-chdir=") else []
    init_arguments = ["init", "-input=false"]
    if backend_file is not None:
        init_arguments.append("-backend-config=" + backend_file)
    return subprocess.call(terraform + chdir + init_arguments, stdout=sys.stderr)


def role_overrides(root, environment, overrides):
    from terraform_roles import configured_role_overrides
    return configured_role_overrides(root, environment, overrides)


def write_docker_credentials(profiles, directory):
    credentials = RawConfigParser()
    for profile in sorted(profiles):
        exported = subprocess.check_output(
            ["aws", "configure", "export-credentials", "--profile", profile, "--format", "process"],
            text=True,
        )
        identity = json.loads(exported)
        credentials[profile] = {"aws_access_key_id": identity["AccessKeyId"],
                                "aws_secret_access_key": identity["SecretAccessKey"],
                                "aws_session_token": identity["SessionToken"]}
    filename = directory / "credentials"
    with os.fdopen(os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as destination:
        credentials.write(destination)


def ensure_docker_image(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?", version):
        raise ValueError(f"Invalid Terraform version: {version}")
    image = f"local/terraform-aws:{version}-amd64"
    installed = subprocess.run(["docker", "image", "inspect", image],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if installed.returncode:
        dockerfile = ("FROM ghcr.io/traveloka/github-actions-terraform-ci-cd-image:latest\n"
                      f"COPY --from=hashicorp/terraform:{version} /bin/terraform /opt/terraform/terraform\n"
                      'ENTRYPOINT ["/opt/terraform/terraform"]\n')
        subprocess.run(["docker", "build", "--platform", "linux/amd64", "-t", image, "-"],
                       input=dockerfile, text=True, check=True)
    return image


def docker_terraform(version, root, credentials_directory=None):
    working_directory = Path.cwd().resolve()
    home = Path.home()
    docker_plugin_cache = home / ".terraform.d/plugin-cache-docker-amd64"
    command = ["docker", "run", "--rm", "-i", "--platform", "linux/amd64",
               "--user", f"{os.getuid()}:{os.getgid()}", "-w", str(working_directory),
               "-e", f"HOME={home}"]
    mounts = {working_directory, root, home / ".terraform.d", home / ".aws"}
    for name in ("TF_DATA_DIR", "TF_CLI_CONFIG_FILE",
                 "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_CA_BUNDLE"):
        if os.environ.get(name):
            path = Path(os.environ[name]).expanduser().resolve()
            mounts.add(path if path.is_dir() else path.parent)
    for directory in sorted(mounts):
        if directory.is_dir():
            command.extend(["-v", f"{directory}:{directory}"])
    terraformrc = home / ".terraformrc"
    if terraformrc.is_file():
        command.extend(["-v", f"{terraformrc}:{terraformrc}:ro"])
    for name in os.environ:
        if name == "TF_PLUGIN_CACHE_DIR":
            continue
        if name.startswith(("AWS_", "TF_", "DD_", "DATADOG_")) or name in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
            command.extend(["-e", name])
    command.extend(["-e", f"TF_PLUGIN_CACHE_DIR={docker_plugin_cache}"])
    if credentials_directory is not None:
        command.extend(["-v", f"{credentials_directory}:{credentials_directory}:ro",
                        "-e", f"AWS_SHARED_CREDENTIALS_FILE={credentials_directory / 'credentials'}",
                        "-e", "AWS_CONFIG_FILE=/dev/null"])
    return [*command, f"local/terraform-aws:{version}-amd64"]


def main():
    version, environment, *arguments = sys.argv[1:]
    use_role_overrides = "--override" in arguments
    use_docker_amd64 = "--docker-amd64" in arguments
    arguments = [argument for argument in arguments if argument not in ("--override", "--docker-amd64")]
    root = Path.cwd()
    command_arguments = arguments[:]
    if command_arguments and command_arguments[0].startswith("-chdir="):
        root = (root / command_arguments.pop(0).split("=", 1)[1]).resolve()
    command = command_arguments[0] if command_arguments else ""
    if use_docker_amd64:
        ensure_docker_image(version)
        terraform = docker_terraform(version, root)
    else:
        terraform = ["mise", "x", f"terraform@{version}", "--", "terraform"]
    configuration_commands = {"init", "get", "plan", "apply", "destroy", "validate",
                              "console", "import", "refresh", "graph", "test", "providers", "show"}
    uses_configuration = command in configuration_commands or command_arguments[:2] == ["state", "show"]
    if not uses_configuration or any(arg in ("-help", "--help") for arg in arguments):
        return subprocess.call(terraform + arguments)
    if environment:
        explicit_options = {argument.split("=", 1)[0] for argument in command_arguments[1:]}
        default_option = None
        if command == "init" and "-backend-config" not in explicit_options:
            default_option = f"-backend-config=var-{environment}-backend.tfvars"
        elif command in ("plan", "apply") and "-var-file" not in explicit_options:
            default_option = f"-var-file=var-{environment}.tfvars"
        # Saved plans already contain their variables.
        if command == "apply" and apply_uses_saved_plan(command_arguments[1:]):
            default_option = None
        if default_option and (root / default_option.split("=", 1)[1]).is_file():
            arguments.insert(2 if arguments[0].startswith("-chdir=") else 1, default_option)
    backend_file = f"var-{environment}-backend.tfvars" if environment else None
    if backend_file is not None and not (root / backend_file).is_file():
        backend_file = None
    backend_changed = (command not in ("init", "get") and backend_file is not None
                       and backend_needs_init(root, backend_file))
    overrides = local_overrides(root, modules_upgrade_requested(command, command_arguments[1:]))
    temporary_files = []
    docker_credentials = None
    routing = None
    try:
        restore_execution_sources(root)
        for directory, configuration in overrides.items():
            descriptor, filename = tempfile.mkstemp(prefix="traveloka_local_", suffix="_override.tf.json", dir=directory)
            temporary_files.append(filename)
            with os.fdopen(descriptor, "w") as override:
                json.dump(configuration, override)
            for name, settings in configuration["module"].items():
                print(f"terraform local: {directory}: {name} -> {settings['source']}", file=sys.stderr)
        if use_role_overrides:
            from terraform_roles import ModulesNotInstalled
            try:
                routing = role_overrides(root, environment, overrides)
            except ModulesNotInstalled:
                status = initialize(terraform, arguments, backend_file)
                if status:
                    return status
                routing = role_overrides(root, environment, overrides)
            if routing:
                if use_docker_amd64:
                    PLUGIN_CACHE.parent.mkdir(parents=True, exist_ok=True)
                    docker_credentials = tempfile.TemporaryDirectory(
                        prefix="terraform-docker-credentials-", dir=PLUGIN_CACHE.parent,
                    )
                    profiles = {provider["profile"] for provider in routing["provider"]["aws"]}
                    if os.environ.get("AWS_PROFILE"):
                        profiles.add(os.environ["AWS_PROFILE"])
                    write_docker_credentials(profiles, Path(docker_credentials.name))
                    terraform = docker_terraform(version, root, Path(docker_credentials.name))
                descriptor, filename = tempfile.mkstemp(prefix="traveloka_roles_", suffix=".tf.json", dir=root)
                temporary_files.append(filename)
                with os.fdopen(descriptor, "w") as provider_configuration:
                    json.dump({"provider": routing.pop("provider")}, provider_configuration)
                descriptor, filename = tempfile.mkstemp(prefix="zzzz_traveloka_roles_", suffix="_override.tf.json", dir=root)
                temporary_files.append(filename)
                with os.fdopen(descriptor, "w") as override:
                    json.dump(routing, override)
                print(f"terraform roles: YAML overrides enabled for {environment}", file=sys.stderr)
        if command not in ("init", "get") and (backend_changed or
                ((overrides or routing or role_modules_installed(root)) and modules_need_init(root))):
            status = initialize(terraform, arguments, backend_file)
            if status:
                return status
        return subprocess.call(terraform + arguments)
    finally:
        try:
            materialize_installed_modules(root)
        finally:
            if docker_credentials is not None:
                docker_credentials.cleanup()
            for filename in temporary_files:
                Path(filename).unlink(missing_ok=True)
            publish_editor_sources(root)


def terminate(signum, frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as error:
        print(f"terraform local: command failed: {error}", file=sys.stderr)
        sys.exit(error.returncode if error.returncode > 0 else 128 - error.returncode)
    except (OSError, ValueError) as error:
        print(f"terraform local: {error}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
