//! TTL cleanup of the session store, the Rust twin of `backend.sessions.prune_sessions`.
//!
//! The harness keeps each conversation under `<dir>/<conversation_id>/`; a conversation nobody
//! wrote to for the TTL is removed whole.

use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

const PRUNE_INTERVAL: Duration = Duration::from_secs(60 * 60);

/// The newest modification time of the files under `path`.
fn newest_file_mtime(path: &Path) -> Option<SystemTime> {
    let metadata = std::fs::symlink_metadata(path).ok()?;
    if !metadata.is_dir() {
        return metadata.modified().ok();
    }
    std::fs::read_dir(path)
        .ok()?
        .flatten()
        .filter_map(|entry| newest_file_mtime(&entry.path()))
        .max()
}

/// Removes the conversations idle for longer than `ttl`; how many it removed.
pub fn prune(sessions_dir: &Path, ttl: Duration, now: SystemTime) -> usize {
    let Ok(entries) = std::fs::read_dir(sessions_dir) else {
        return 0;
    };
    let mut removed = 0;
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        // A conversation with no file yet is being created: its directory's own time counts.
        let newest = newest_file_mtime(&path).or_else(|| entry.metadata().ok()?.modified().ok());
        let idle = newest.and_then(|mtime| now.duration_since(mtime).ok());
        if idle.is_some_and(|idle| idle > ttl) && std::fs::remove_dir_all(&path).is_ok() {
            removed += 1;
        }
    }
    removed
}

pub async fn prune_periodically(sessions_dir: PathBuf, ttl: Duration) {
    let mut ticks = tokio::time::interval(PRUNE_INTERVAL);
    loop {
        ticks.tick().await;
        let dir = sessions_dir.clone();
        match tokio::task::spawn_blocking(move || prune(&dir, ttl, SystemTime::now())).await {
            Ok(0) => {}
            Ok(removed) => tracing::info!("pruned {removed} idle sessions"),
            Err(error) => tracing::warn!("session pruning failed: {error}"),
        }
    }
}

#[cfg(test)]
mod tests {
    use std::fs::File;

    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("agent-rs-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        dir
    }

    /// A conversation as the harness lays it out, last written `age` ago.
    fn conversation(dir: &Path, id: &str, age: Duration) {
        let snapshots = dir.join(id).join("scopes/agent/agent/snapshots");
        std::fs::create_dir_all(&snapshots).unwrap();
        let file = File::create(snapshots.join("snapshot_latest.json")).unwrap();
        file.set_modified(SystemTime::now() - age).unwrap();
    }

    #[test]
    fn only_idle_conversations_are_removed() {
        let dir = scratch("prune");
        conversation(&dir, "conversation-old", Duration::from_secs(2 * 60 * 60));
        conversation(&dir, "conversation-new", Duration::from_secs(60));

        assert_eq!(prune(&dir, Duration::from_secs(60 * 60), SystemTime::now()), 1);

        assert!(!dir.join("conversation-old").exists());
        assert!(dir.join("conversation-new").exists());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_missing_store_is_not_an_error() {
        assert_eq!(prune(&scratch("missing"), Duration::from_secs(1), SystemTime::now()), 0);
    }
}
