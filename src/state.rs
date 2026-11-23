//! Python-compatible service state and advisory locks.

use fs2::FileExt;
use serde_json::{Map, Value};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
#[cfg(unix)]
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;

pub const SNAPSHOT: &str = "/var/lib/liberty/subscription/snapshot.json";
pub const STATUS: &str = "/var/lib/liberty/subscription/refresh.json";
pub const TOKENS: &str = "/var/lib/liberty/tokens/clients.json";

/// The lock file is never replaced; holding this guard holds its exclusive lock.
pub struct StateLock(File);

impl StateLock {
    /// Acquire the same sibling flock used by the Python services.
    pub fn acquire(path: &Path, wait: bool) -> io::Result<Self> {
        let file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(path.with_extension("lock"))?;
        if wait {
            FileExt::lock_exclusive(&file)?;
        } else {
            FileExt::try_lock_exclusive(&file)?;
        }
        Ok(Self(file))
    }
}

impl Drop for StateLock {
    fn drop(&mut self) {
        let _ = FileExt::unlock(&self.0);
    }
}

/// Read a state object, treating an absent state file as an empty object.
pub fn read_state(path: &Path) -> io::Result<Map<String, Value>> {
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(Map::new()),
        Err(error) => return Err(error),
    };
    let value: Value = serde_json::from_slice(&bytes).map_err(io::Error::other)?;
    value
        .as_object()
        .cloned()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "Invalid service state"))
}

/// Publish an object by atomically replacing it with a private sibling file.
pub fn write_state(path: &Path, value: &Map<String, Value>) -> io::Result<()> {
    let bytes = serde_json::to_vec(value).map_err(io::Error::other)?;
    let parent = path
        .parent()
        .filter(|path| !path.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent)?;
    for counter in 0..1000 {
        let temporary = parent.join(format!(
            ".liberty-state-{}-{counter}.tmp",
            std::process::id()
        ));
        let mut options = OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        options.mode(0o600);
        match options.open(&temporary) {
            Ok(mut file) => {
                let result = file
                    .write_all(&bytes)
                    .and_then(|()| fs::rename(&temporary, path));
                if result.is_err() {
                    let _ = fs::remove_file(&temporary);
                }
                return result;
            }
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error),
        }
    }
    Err(io::Error::new(
        io::ErrorKind::AlreadyExists,
        "No temporary state filename available",
    ))
}
