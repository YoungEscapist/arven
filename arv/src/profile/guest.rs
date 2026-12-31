//! Experimental collector restricted to the disposable VM in tests/guest.py.
//! No process signalling, mount changes or control over the host from here.
use super::{gc, hash, install, invalid, kind, number, read, sync_dir, Image, MAX_IMAGE_INFO};
use std::collections::BTreeSet;
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::Path;

mod processes;

const HISTORY: &str = ".nit-guest-history";
const PENDING: &str = ".nit-guest-pending";
const CONTENTS: &str = ".nit-guest-contents";

fn absent(path: &Path) -> io::Result<bool> {
    match path.symlink_metadata() {
        Ok(_) => Ok(false),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(true),
        Err(e) => Err(e),
    }
}

// Bind each path to the exact objects seen at installation. In particular,
// dropping a directory must not remove unowned files added after unpacking.
// Never follow a symlink, including links inside store items.
fn record(path: &Path, out: &mut Vec<u8>, depth: usize) -> io::Result<()> {
    let m = path.symlink_metadata()?;
    if depth > 256 || !(m.is_dir() || m.is_file() || m.is_symlink()) {
        return Err(invalid("unexpected store object"));
    }
    let name = path.file_name().unwrap().as_bytes();
    out.extend_from_slice(name);
    out.push(0);
    for value in [
        m.dev(),
        m.ino(),
        m.mode() as u64,
        m.len(),
        m.mtime() as u64,
        m.mtime_nsec() as u64,
    ] {
        out.extend_from_slice(&value.to_le_bytes());
    }
    if m.is_dir() {
        let mut entries = fs::read_dir(path)?
            .map(|r| r.map(|e| e.path()))
            .collect::<io::Result<Vec<_>>>()?;
        entries.sort();
        out.extend_from_slice(&(entries.len() as u64).to_le_bytes());
        for entry in entries {
            record(&entry, out, depth + 1)?;
        }
    }
    Ok(())
}

fn fingerprint(root: &Path, path: &str) -> io::Result<String> {
    let mut buffer = vec![];
    record(&install::store_item(root, path), &mut buffer, 0)?;
    crate::sodium::sha256_nix32(&buffer).map_err(io::Error::other)
}

pub(super) fn inventory(image: &Image<'_>) -> io::Result<()> {
    let mut file = File::create_new(image.root.join(CONTENTS))?;
    for &path in image.graph.keys() {
        writeln!(file, "{path}\t{}", fingerprint(image.root, path)?)?;
    }
    Ok(())
}

fn validate_contents(image: &Image<'_>) -> io::Result<()> {
    let data = read(&image.root.join(CONTENTS), MAX_IMAGE_INFO)?;
    let mut lines = data.lines();
    for (&path, &(ty, _)) in &image.graph {
        let Some((name, expected)) = lines.next().and_then(|line| line.split_once('\t')) else {
            return Err(invalid("missing entry in guest inventory"));
        };
        if path != name {
            return Err(invalid("guest inventory out of order"));
        }
        if image.collected.contains(path) {
            if !absent(&install::store_item(image.root, path))? {
                return Err(invalid("collected store item reappeared"));
            }
        } else if kind(image.root, path)? != ty || fingerprint(image.root, path)? != expected {
            return Err(invalid("store item changed since installation"));
        }
    }
    if lines.next().is_some() {
        return Err(invalid("extra guest inventory entries"));
    }
    Ok(())
}

fn history(image: &Image<'_>, marker: &str) -> io::Result<String> {
    let mut body = String::new();
    for id in &image.retired {
        body.push_str(&format!("generation\t{id}\n"));
    }
    for path in &image.collected {
        body.push_str(&format!("path\t{path}\n"));
    }
    Ok(format!(
        "guest-gc-v1\t{}\t{}\n{body}",
        hash(marker)?,
        hash(&body)?
    ))
}

// A crash during a destructive test is fatal to this image. Fail closed on
// the next call instead of treating absent files as implicit success.
pub(super) fn load<'a>(
    mut image: Image<'a>,
    ids: &BTreeSet<u64>,
    marker: &str,
) -> io::Result<Image<'a>> {
    if !absent(&image.root.join(PENDING))? {
        return Err(invalid("unfinished guest collection"));
    }
    let path = image.root.join(HISTORY);
    if absent(&path)? {
        return Ok(image);
    }
    check_guest(image.root, marker)?;
    let text = read(&path, MAX_IMAGE_INFO)?;
    for line in text.lines().skip(1) {
        match line.split_once('\t') {
            Some(("generation", id)) => {
                image.retired.insert(number(id)?);
            }
            Some(("path", path)) if image.graph.contains_key(path) => {
                image.collected.insert(path.to_owned());
            }
            _ => return Err(invalid("invalid guest history")),
        }
    }
    if text != history(&image, marker)? {
        return Err(invalid("changed guest history"));
    }
    gc::validate_history(&image, ids)?;
    Ok(image)
}

fn check_guest(root: &Path, marker: &str) -> io::Result<()> {
    if root.as_os_str() != "/staged"
        || root.symlink_metadata()?.uid() != 0
        || !marker.starts_with("nit-image-v2\t")
        || !absent(Path::new("/nix"))?
        || !fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|x| x == "nit.guest_gc=1")
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != "Nit-GC-Guest"
        || !fs::read_to_string("/proc/sys/kernel/osrelease")?.starts_with("7.4.")
        || fs::read_link("/proc/1/exe")? != Path::new("/bin/busybox")
    {
        return Err(invalid("expected a disposable Linux 7.4 guest"));
    }
    let mut ram_root = false;
    for line in fs::read_to_string("/proc/self/mountinfo")?.lines() {
        let (info, fs_info) = line
            .split_once(" - ")
            .ok_or(invalid("malformed mountinfo"))?;
        let mount = info
            .split_whitespace()
            .nth(4)
            .ok_or(invalid("malformed mountpoint"))?;
        if Path::new(mount).starts_with(root) {
            return Err(invalid("nested mounts not allowed"));
        }
        if mount == "/" {
            ram_root = matches!(
                fs_info.split_whitespace().next(),
                Some("rootfs" | "ramfs" | "tmpfs")
            );
        }
    }
    if !ram_root {
        return Err(invalid("expected an in-memory root filesystem"));
    }
    Ok(())
}

fn validate_profile(dir: &Path) -> io::Result<()> {
    // Image::load already verified all manifest files and exact bin links.
    let names = fs::read_dir(dir)?
        .map(|r| r.map(|e| e.file_name()))
        .collect::<io::Result<BTreeSet<_>>>()?;
    let expected = ["bin", "nit.lock", "parent", "paths"].map(std::ffi::OsString::from);
    if names != BTreeSet::from(expected) {
        return Err(invalid("unexpected entry in retiring profile"));
    }
    Ok(())
}

pub(super) fn collect(
    mut image: Image<'_>,
    ids: &BTreeSet<u64>,
    current: u64,
    marker: &str,
    args: &[String],
) -> io::Result<()> {
    check_guest(image.root, marker)?;
    gc::validate_history(&image, ids)?;
    let drop = match args {
        [] => BTreeSet::new(),
        [flag, id] if flag == "--drop" => BTreeSet::from([number(id)?]),
        _ => return Err(invalid("expected --guest-collect [--drop N]")),
    };
    validate_contents(&image)?;
    let roots = processes::roots(&image, &drop)?;
    let pins: Vec<_> = roots.iter().copied().collect();
    let plan = gc::plan(&image, ids, current, &drop, &pins)?;
    for id in &drop {
        validate_profile(&image.root.join(format!("profiles/{id}")))?;
        image.retired.insert(*id);
    }
    image
        .collected
        .extend(plan.candidates.iter().map(|p| p.to_string()));
    if !drop.is_empty() || !plan.candidates.is_empty() {
        let pending = image.root.join(PENDING);
        let mut intent = File::create_new(&pending)?;
        intent.write_all(history(&image, marker)?.as_bytes())?;
        intent.sync_all()?;
        sync_dir(image.root)?;
        for id in &drop {
            fs::remove_dir_all(image.root.join(format!("profiles/{id}")))?;
        }
        for &path in &plan.candidates {
            let item = install::store_item(image.root, path);
            if item.symlink_metadata()?.is_dir() {
                fs::remove_dir_all(item)?;
            } else {
                fs::remove_file(item)?;
            }
        }
        if !drop.is_empty() {
            sync_dir(&image.root.join("profiles"))?;
        }
        if !plan.candidates.is_empty() {
            sync_dir(&image.root.join("nix/store"))?;
        }
        fs::rename(pending, image.root.join(HISTORY))?;
        sync_dir(image.root).map_err(|e| {
            io::Error::other(format!("guest history published. Image sync failed: {e}"))
        })?;
    }
    for id in drop {
        println!("dropped\t{id}");
    }
    for root in pins {
        println!("pin\t{root}");
    }
    for item in plan.keep {
        println!("keep\t{item}");
    }
    for item in plan.candidates {
        println!("collected\t{item}");
    }
    Ok(())
}
