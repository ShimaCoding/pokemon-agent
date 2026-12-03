//! Exposes the locked Strands SDK versions to the binary (`/health` reports them).

use std::fs;

fn locked_version(lock: &str, package: &str) -> Option<String> {
    let needle = format!("name = \"{package}\"");
    let mut lines = lock.lines();
    while let Some(line) = lines.next() {
        if line.trim() == needle {
            let version = lines.next()?.trim().strip_prefix("version = \"")?.strip_suffix('"')?;
            return Some(version.to_owned());
        }
    }
    None
}

fn main() {
    println!("cargo:rerun-if-changed=Cargo.lock");
    let lock = fs::read_to_string("Cargo.lock").unwrap_or_default();
    for (package, variable) in [
        ("strands", "STRANDS_VERSION"),
        ("strands-harness", "STRANDS_HARNESS_VERSION"),
    ] {
        let version = locked_version(&lock, package).unwrap_or_else(|| "unknown".to_owned());
        println!("cargo:rustc-env={variable}={version}");
    }
}
