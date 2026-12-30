//! Durable workspace archives written when a space is closed.
//!
//! One JSON file per closed workspace lives under `<app-home>/data/archives/`.
//! The app writes the file before terminating the workspace's terminals so a
//! close never races the process shutdown. Files are unique and never
//! rewritten, which keeps concurrent closes from clobbering one another.

use serde_json::{Value, json};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub const SCHEMA: u64 = 1;
pub const LINES: u64 = 400;

pub fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

pub fn directory(app_dir: &Path) -> PathBuf {
    app_dir.join("data").join("archives")
}

/// Adds the archive envelope to a captured workspace and its terminals.
pub fn entry(space: Value, terminals: Value) -> Value {
    json!({
        "schema": SCHEMA,
        "archivedAt": now_ms(),
        "space": space,
        "terminals": terminals,
    })
}

fn safe_id(id: Option<&str>) -> String {
    let mut out = String::new();
    for ch in id.unwrap_or("workspace").chars() {
        if ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' {
            out.push(ch);
        } else if out.len() < 48 {
            out.push('-');
        }
    }
    if out.is_empty() { "workspace".into() } else { out }
}

fn file_name(entry: &Value, suffix: u32) -> String {
    let stamp = entry.get("archivedAt").and_then(Value::as_u64).unwrap_or(0);
    let id = safe_id(entry.pointer("/space/id").and_then(Value::as_str));
    if suffix == 0 {
        format!("{stamp}-{id}.json")
    } else {
        format!("{stamp}-{id}-{suffix}.json")
    }
}

/// Writes one new archive file. Existing archive files are never overwritten.
pub fn write(app_dir: &Path, entry: &Value) -> std::io::Result<PathBuf> {
    let dir = directory(app_dir);
    std::fs::create_dir_all(&dir)?;
    let bytes = serde_json::to_vec(entry).map_err(std::io::Error::other)?;
    for suffix in 0..1000 {
        let path = dir.join(file_name(entry, suffix));
        let mut file = match std::fs::OpenOptions::new().write(true).create_new(true).open(&path) {
            Ok(file) => file,
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error),
        };
        file.write_all(&bytes)?;
        file.sync_all()?;
        return Ok(path);
    }
    Err(std::io::Error::other("could not allocate a unique archive file"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = crate::test_tmp().join(format!("archive-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        dir
    }

    #[test]
    fn writes_unique_archive_files_without_overwriting() {
        let root = temp_dir("unique");
        let entry = entry(json!({"id": "w/1", "name": "Athena"}), json!([{"terminal": "t1", "output": "hello"}]));
        let first = write(&root, &entry).unwrap();
        let second = write(&root, &entry).unwrap();
        assert_ne!(first, second);
        assert!(first.exists() && second.exists());
        let read: Value = serde_json::from_slice(&std::fs::read(&first).unwrap()).unwrap();
        assert_eq!(read["schema"], SCHEMA);
        assert_eq!(read.pointer("/space/id").and_then(Value::as_str), Some("w/1"));
        assert_eq!(read.pointer("/terminals/0/output").and_then(Value::as_str), Some("hello"));
        let _ = std::fs::remove_dir_all(root);
    }
}
