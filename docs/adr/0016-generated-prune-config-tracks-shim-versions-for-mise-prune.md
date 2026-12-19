# Apply generates a mise config of every Shim's Specifier so `mise prune` keeps only the versions in use

`mise prune` deletes every installed version that no tracked mise config file (or mise
tool stub) selects. Packages are Shims running `mise x <specifier>` (ADR-0007), and mise
does not record versions used only through `mise x`. So plain `mise prune` treats almost
every Package as unused and deletes nearly all of them. Verified live with
`mise prune --dry-run` on mise 2026.12.10. Meanwhile old versions pile up: each `@latest`
Shim installs a new version on its next run and never removes the old one.

Apply now collects every Shim's Specifier, eager and lazy, writes them as a `[tools]`
table to `.mysh/mise.toml`, and makes mise trust and load that file once
(`mise trust`, then `mise --cd .mysh ls --current`). mise then tracks the file, and
`mise prune` keeps exactly the version each Specifier resolves to (`latest` when it has
no pin) and deletes the rest.

This does not undo ADR-0007's fix. ADR-0007 removed `[tools]` because mise *activation*
put those tools on `PATH` and shadowed host tools. mise loads a `mise.toml` only from the
current directory and the directories above it. `.mysh` is below `$HOME`, never above a
working directory, so `mise activate` doesn't load it in `~` or in a project. This was
verified live. The file is also not a second declaration: it lives in Target, not
Source, and Apply rewrites it from the Shims every time, so it can't drift from them.

## Considered Options

- **A shell command or fish function that keeps the newest installed version of each
  tool and `mise uninstall`s the rest.** Works without changing mysh, but it isn't
  `mise prune`, and it can't tell a deliberately pinned old version from a stale one.
- **Rewrite Shims as mise tool stubs**, which `mise prune` tracks natively. Rejected:
  that changes the Shim format that ADR-0015's eager/lazy shebang signal depends on,
  for a cleanup-only benefit.
- **Put the `[tools]` table in the rendered global `~/.config/mise/config.toml`.**
  Rejected: that file is loaded everywhere, which brings back ADR-0007's shadowing.

## Consequences

- A Specifier built at run time from shell variables or quotes (for example
  `terraform@$terraform_version`) can't be resolved by Apply, so it is left out of the
  file. `mise prune` deletes every version of that tool, and its next use reinstalls it.
- Tools installed through `mise exec` outside any Shim (for example `release.sh`'s
  `rust`) are also prunable. That is mise's normal behavior, not something mysh adds.
- mise records the file under `~/.local/state/mise/tracked-configs`, outside mysh's
  prefix. Teardown deletes `.mysh` (and the file with it) but not that record. It goes
  stale, and mise forgets it on its own (`mise prune --configs`, or after a week).
- With `auto_install = true`, running mise-activated commands inside `~/.mysh` itself
  can install every listed tool. That directory isn't a working directory, so this is
  accepted.
- Every Apply with at least one Shim runs two extra mise calls (trust, load).
