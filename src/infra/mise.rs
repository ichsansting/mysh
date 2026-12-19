use crate::config::Config;
use crate::domain::log::{AppLog, LogEntry};
use crate::domain::{BIN_DIR_REL, MISE_DATA_DIR_REL};
use crate::error::{Error, Result};
use std::ffi::OsStr;
use std::path::{Path, PathBuf};
use std::process::Command;

/// The mise binary to use, bootstrapping if necessary. Resolution order:
/// a `mise` already on PATH (the host's — never shadowed, ADR-0007), then the
/// mysh-owned one at `.mysh/bin/mise`, else self-bootstrap via mise's installer
/// into the isolated prefix — recorded in the Application Log (ADR-0005).
pub fn ensure_installed(config: &Config, log: &AppLog) -> Result<PathBuf> {
    if Command::new("mise")
        .arg("--version")
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
    {
        return Ok(PathBuf::from("mise"));
    }

    let owned = config.target_dir.join(BIN_DIR_REL).join("mise");
    if owned.is_file() {
        return Ok(owned);
    }

    let status = Command::new("sh")
        .arg("-c")
        .arg("curl -fsSL https://mise.run | sh")
        .env("MISE_INSTALL_PATH", &owned)
        .env("MISE_DATA_DIR", config.target_dir.join(MISE_DATA_DIR_REL))
        .status()
        .map_err(|e| Error::Subprocess {
            program: "curl",
            detail: e.to_string(),
        })?;
    if !status.success() || !owned.is_file() {
        return Err(Error::Subprocess {
            program: "curl",
            detail: "mise bootstrap failed".to_string(),
        });
    }
    log.record(&LogEntry::MiseBootstrapped {
        path: owned.clone(),
    })?;
    Ok(owned)
}

/// Makes mise trust and load the generated prune config once, so mise records
/// it as a tracked config and `mise prune` keeps the versions it names (ADR-0016).
pub fn track_config(mise_bin: &PathBuf, file: &Path, config: &Config) -> Result<()> {
    run(
        mise_bin,
        &[OsStr::new("trust"), OsStr::new("--quiet"), file.as_os_str()],
        config,
    )?;
    let dir = file.parent().unwrap_or(file);
    run(
        mise_bin,
        &[
            OsStr::new("--cd"),
            dir.as_os_str(),
            OsStr::new("ls"),
            OsStr::new("--current"),
        ],
        config,
    )
}

/// One batched `mise install <spec>...` — mise parallelizes the downloads,
/// which is the entire point of eager over lazy (ADR-0007).
pub fn install(mise_bin: &PathBuf, specifiers: &[String], config: &Config) -> Result<()> {
    let mut args = vec![OsStr::new("install")];
    args.extend(specifiers.iter().map(OsStr::new));
    run(mise_bin, &args, config)
}

fn run(mise_bin: &PathBuf, args: &[&OsStr], config: &Config) -> Result<()> {
    let output = Command::new(mise_bin)
        .args(args)
        .env("MISE_DATA_DIR", config.target_dir.join(MISE_DATA_DIR_REL))
        .output()
        .map_err(|e| Error::Subprocess {
            program: "mise",
            detail: e.to_string(),
        })?;
    if !output.status.success() {
        return Err(Error::Subprocess {
            program: "mise",
            detail: format!(
                "{} failed: {}",
                args.join(OsStr::new(" ")).to_string_lossy(),
                String::from_utf8_lossy(&output.stderr).trim()
            ),
        });
    }
    Ok(())
}
