//! Offline profile changes within an installed image. The owner must keep the
//! image and its ancestors private. flock serializes cooperating nit processes.
use crate::{catalog, install, narinfo, read_limited, sodium};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::unix::fs::{symlink, DirBuilderExt, PermissionsExt};
use std::path::{Component, Path, PathBuf};

mod gc;
#[cfg(feature = "guest-gc")]
mod guest;
#[cfg(feature = "offline-profile")]
pub(crate) mod offline;
#[cfg(any(feature = "offline-profile", feature = "source-image"))]
mod scratch;
#[cfg(feature = "source-image")]
pub(crate) mod source;
mod store;
#[cfg(test)]
mod tests;
pub(crate) mod verify;

const USAGE: &str = "usage: nit remove --root IMAGE NAME | nit rollback --root IMAGE | nit switch --root IMAGE N | nit generations --root IMAGE | nit gc --root IMAGE --dry-run [--exclude N]...";

// References expand store basenames by "/nix/store/" when persisted.
const MAX_IMAGE_INFO: usize = 2 * narinfo::MAX_METADATA;

fn invalid(detail: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, detail)
}

fn directory(path: &Path) -> io::Result<()> {
    if !path.symlink_metadata()?.is_dir() {
        return Err(invalid("expected a real image directory"));
    }
    Ok(())
}

pub(crate) fn directory_chain(path: &Path) -> io::Result<()> {
    let mut prefix = PathBuf::new();
    for component in std::path::absolute(path)?.components() {
        prefix.push(component);
        directory(&prefix)?;
    }
    Ok(())
}

fn regular(path: &Path) -> io::Result<()> {
    if !path.symlink_metadata()?.is_file() {
        return Err(invalid("expected a regular manifest file"));
    }
    Ok(())
}

fn read(path: &Path, max: usize) -> io::Result<String> {
    regular(path)?;
    String::from_utf8(read_limited(path, max).map_err(io::Error::other)?)
        .map_err(|_| invalid("non-UTF8 manifest"))
}

pub(crate) fn lock_root(root: &Path) -> io::Result<File> {
    let path = std::path::absolute(root)?;
    if path == Path::new("/") || path.starts_with("/nix") {
        return Err(invalid("choose an isolated image root"));
    }
    if path.components().any(|c| c == Component::ParentDir) {
        return Err(invalid("unexpected parent component in image path"));
    }
    directory_chain(&path)?;
    let file = File::open(path)?;
    if file.metadata()?.permissions().mode() & 0o077 != 0 {
        return Err(invalid("image root must be private"));
    }
    file.try_lock()
        .map_err(|e| io::Error::other(format!("cannot lock image: {e}")))?;
    for name in ["nix", "nix/store", "profiles"] {
        directory(&root.join(name))?;
    }
    Ok(file)
}

fn sync(path: &Path, file: &File) -> io::Result<()> {
    #[cfg(test)]
    tests::before_sync(path)?;
    file.sync_all()
        .map_err(|e| io::Error::other(format!("sync {}: {e}", path.display())))
}

fn sync_dir(path: &Path) -> io::Result<()> {
    directory(path)?;
    sync(path, &File::open(path)?)
}

fn write_manifest(path: &Path, contents: &str) -> io::Result<()> {
    let mut file = File::create_new(path)?;
    file.write_all(contents.as_bytes())?;
    sync(path, &file)
}

fn sync_generation(dir: &Path) -> io::Result<()> {
    for name in ["parent", "nit.lock", "paths"] {
        let path = dir.join(name);
        regular(&path)?;
        sync(&path, &File::open(&path)?)?;
    }
    sync_dir(&dir.join("bin"))?;
    sync_dir(dir)
}

fn cleanup<T>(result: io::Result<T>, cleanup: io::Result<()>) -> io::Result<T> {
    match (result, cleanup) {
        (result, Ok(())) => result,
        (Ok(_), Err(error)) => Err(error),
        (Err(error), Err(cleanup)) => Err(io::Error::other(format!(
            "{error}. Cleanup failed: {cleanup}"
        ))),
    }
}

fn hash(s: &str) -> io::Result<String> {
    sodium::sha256_nix32(s.as_bytes()).map_err(io::Error::other)
}

fn kind(root: &Path, path: &str) -> io::Result<&'static str> {
    let meta = install::store_item(root, path).symlink_metadata()?;
    if meta.is_dir() {
        Ok("dir")
    } else if meta.is_file() {
        Ok("file")
    } else if meta.is_symlink() {
        Ok("link")
    } else {
        Err(invalid("unexpected store object type"))
    }
}

// Record only the verified selection and its reachable graph. Local hashes
// detect accidental changes; they are not publisher signatures.
pub(crate) fn initialize(
    root: &Path,
    lock: &str,
    closure: &BTreeMap<String, narinfo::VerifiedNarInfo>,
) -> io::Result<()> {
    initialize_graph(
        root,
        lock,
        "nit-image-v2",
        closure.values().map(|item| {
            (
                item.path.as_str(),
                item.references.iter().map(String::as_str),
            )
        }),
    )
}

pub(crate) fn initialize_graph<'a, R>(
    root: &Path,
    lock: &str,
    version: &str,
    closure: impl IntoIterator<Item = (&'a str, R)>,
) -> io::Result<()>
where
    R: IntoIterator<Item = &'a str>,
{
    let mut count = 0;
    let mut graph = String::new();
    for (path, refs) in closure {
        graph.push_str(path);
        graph.push('\t');
        graph.push_str(kind(root, path)?);
        for reference in refs {
            graph.push('\t');
            graph.push_str(reference);
        }
        graph.push('\n');
        count += 1;
    }
    let marker = format!("{version}\t{}\t{}\n{graph}", hash(lock)?, hash(&graph)?);
    let image = Image::parse(root, lock, &marker)?;
    let selection = image.select(image.packages.keys().copied())?;
    if selection.lock != lock || selection.paths.lines().count() != count {
        return Err(invalid("unexpected initial selection or closure"));
    }
    // A real copy remains available independently of generation 1.
    fs::write(root.join(".nit-origin.lock"), lock)?;
    fs::write(root.join(".nit-image"), &marker)?;
    #[cfg(feature = "guest-gc")]
    if version == "nit-image-v2" {
        guest::inventory(&image)?;
    }
    let first = root.join("profiles/1");
    fs::create_dir_all(&first)?;
    let initial = if image.initial_empty {
        image.select(std::iter::empty())?
    } else {
        selection
    };
    image.write(&first, 0, &initial)?;
    symlink("profiles/1", root.join("profile"))
}

fn origin(root: &Path, marker: &str) -> io::Result<String> {
    let path = root.join(".nit-origin.lock");
    match marker.split_once('\t').map(|(version, _)| version) {
        Some("nit-image-v2") => read(&path, catalog::MAX_BYTES),
        #[cfg(feature = "source-image")]
        Some(source::FULL | source::EMPTY | source::MIXED | source::MIXED_EMPTY) => {
            read(&path, catalog::MAX_BYTES)
        }
        Some("nit-image-v1") => {
            // Read old images in place without upgrading them on inspection.
            match path.symlink_metadata() {
                Err(e) if e.kind() == io::ErrorKind::NotFound => {
                    read(&root.join("profiles/1/nit.lock"), catalog::MAX_BYTES)
                }
                _ => Err(invalid("unexpected origin lock in a v1 image")),
            }
        }
        _ => Err(invalid("unsupported image version")),
    }
}

pub(crate) struct Image<'a> {
    root: &'a Path,
    header: &'a str,
    // Empty in a normal build. Only the guest experiment can retire IDs.
    retired: BTreeSet<u64>,
    collected: BTreeSet<String>,
    // An opt-in offline profile can extend the package set beyond generation 1.
    // The pinned boot selection must remain a subset of every generation.
    minimum: Option<&'a str>,
    initial_empty: bool,
    // Attribute -> (full lock row, package path) from the verified selection.
    packages: BTreeMap<&'a str, (&'a str, &'a str)>,
    graph: BTreeMap<&'a str, (&'a str, Vec<&'a str>)>,
}

struct Selection<'a> {
    lock: String,
    paths: String,
    packages: BTreeMap<&'a str, &'a str>,
}

impl<'a> Image<'a> {
    fn parse(root: &'a Path, lock: &'a str, marker: &'a str) -> io::Result<Self> {
        let (tag, body) = marker
            .split_once('\n')
            .ok_or(invalid("invalid image marker"))?;
        let (version, sums) = tag
            .split_once('\t')
            .ok_or(invalid("invalid image header"))?;
        #[cfg(not(feature = "source-image"))]
        let versions = ["nit-image-v1", "nit-image-v2"];
        #[cfg(feature = "source-image")]
        let versions = [
            "nit-image-v1",
            "nit-image-v2",
            source::FULL,
            source::EMPTY,
            source::MIXED,
            source::MIXED_EMPTY,
        ];
        if !versions.contains(&version) || sums != format!("{}\t{}", hash(lock)?, hash(body)?) {
            return Err(invalid("changed initial lock or dependency graph"));
        }
        if !body.ends_with('\n')
            || !lock.ends_with('\n')
            || body.contains('\r')
            || lock.contains('\r')
        {
            return Err(invalid("invalid image or lock line endings"));
        }
        let mut graph = BTreeMap::new();
        for row in body.lines() {
            let mut fields = row.split('\t');
            let path = fields.next().unwrap();
            let ty = fields.next().ok_or(invalid("missing store object type"))?;
            let refs: Vec<_> = fields.take(narinfo::MAX_PATHS + 1).collect();
            if !catalog::store_path(path)
                || !matches!(ty, "dir" | "file" | "link")
                || refs.len() > narinfo::MAX_PATHS
                || !refs.iter().all(|p| catalog::store_path(p))
                || refs.windows(2).any(|pair| pair[0] >= pair[1])
                || graph
                    .last_key_value()
                    .is_some_and(|(&last, _)| last >= path)
                || graph.len() >= narinfo::MAX_PATHS
            {
                return Err(invalid("invalid dependency graph"));
            }
            graph.insert(path, (ty, refs));
        }
        let mut rows = lock.lines();
        let (header, count) = rows
            .next()
            .and_then(|s| s.rsplit_once('\t'))
            .ok_or(invalid("missing lock header"))?;
        let parts = header.split('\t').collect::<Vec<_>>();
        let ["nit-lock-v1", "nit-index-v1", revision, platform, digest] = parts.as_slice() else {
            return Err(invalid("invalid origin lock header"));
        };
        if !catalog::valid_revision(revision)
            || !catalog::supported(platform)
            || narinfo::digest(digest).is_err()
        {
            return Err(invalid("invalid revision, platform or index digest"));
        }
        let mut packages = BTreeMap::new();
        for row in rows {
            let mut fields = row.split('\t');
            let (Some(name), Some(version), Some(path), None) =
                (fields.next(), fields.next(), fields.next(), fields.next())
            else {
                return Err(invalid("invalid package row"));
            };
            if !catalog::token(name, b"_-")
                || !catalog::token(version, b"._+-")
                || !graph.contains_key(path)
                || packages
                    .last_key_value()
                    .is_some_and(|(&last, _)| last >= name)
            {
                return Err(invalid("invalid package in initial selection"));
            }
            packages.insert(name, (row, path));
        }
        if packages.is_empty() || count != packages.len().to_string() {
            return Err(invalid("invalid initial selection"));
        }
        Ok(Self {
            root,
            header,
            retired: BTreeSet::new(),
            collected: BTreeSet::new(),
            minimum: None,
            initial_empty: {
                #[cfg(feature = "source-image")]
                {
                    matches!(version, source::EMPTY | source::MIXED_EMPTY)
                }
                #[cfg(not(feature = "source-image"))]
                {
                    false
                }
            },
            packages,
            graph,
        })
    }

    fn closure(&self, roots: impl Iterator<Item = &'a str>) -> io::Result<BTreeSet<&'a str>> {
        let mut pending = roots.collect::<Vec<_>>();
        let mut seen = BTreeSet::new();
        while let Some(path) = pending.pop() {
            if seen.insert(path) {
                let (ty, refs) = self
                    .graph
                    .get(path)
                    .ok_or(invalid("incomplete dependency graph"))?;
                if kind(self.root, path)? != *ty {
                    return Err(invalid("changed store object type"));
                }
                pending.extend(refs);
            }
        }
        Ok(seen)
    }

    fn select<'b>(&self, names: impl Iterator<Item = &'b str>) -> io::Result<Selection<'a>> {
        let mut packages = BTreeMap::new();
        let mut rows = String::new();
        for name in names {
            let (&key, &(row, path)) = self
                .packages
                .get_key_value(name)
                .ok_or(invalid("package outside the installed selection"))?;
            if packages
                .last_key_value()
                .is_some_and(|(&last, _)| last >= key)
            {
                return Err(invalid("unordered or duplicate package"));
            }
            packages.insert(key, path);
            rows.push_str(row);
            rows.push('\n');
        }
        let lock = format!("{}\t{}\n{rows}", self.header, packages.len());
        let seen = self.closure(packages.values().copied())?;
        let mut paths = String::new();
        for path in seen {
            paths.push_str(path);
            paths.push('\n');
        }
        Ok(Selection {
            lock,
            paths,
            packages,
        })
    }

    fn load(&self, n: u64) -> io::Result<(u64, Selection<'a>)> {
        let dir = self.root.join(format!("profiles/{n}"));
        directory(&dir)?;
        let bin = dir.join("bin");
        directory(&bin)?;
        let previous = read(&dir.join("parent"), 32)?;
        let parent = previous
            .strip_suffix('\n')
            .and_then(|s| s.parse::<u64>().ok())
            .ok_or(invalid("invalid parent generation"))?;
        if parent >= n || (parent == 0) != (n == 1) || previous != format!("{parent}\n") {
            return Err(invalid("invalid parent generation"));
        }
        let lock = read(&dir.join("nit.lock"), catalog::MAX_BYTES)?;
        let selected = self.select(
            lock.lines()
                .skip(1)
                .map(|row| row.split('\t').next().unwrap()),
        )?;
        if selected.lock != lock
            || selected.paths != read(&dir.join("paths"), catalog::MAX_BYTES)?
            || match self.minimum {
                Some(base) => {
                    (n == 1 && base != lock)
                        || base.lines().skip(1).any(|line| {
                            let name = line.split('\t').next().unwrap();
                            !selected.packages.contains_key(name)
                        })
                }
                None if self.initial_empty => n == 1 && !selected.packages.is_empty(),
                None => n == 1 && selected.packages.len() != self.packages.len(),
            }
        {
            return Err(invalid("generation does not match the initial selection"));
        }
        let mut count = 0;
        for path in selected.packages.values() {
            install::binaries(self.root, path, |name, target| {
                if fs::read_link(bin.join(name))?.as_os_str() != target.as_os_str() {
                    return Err(invalid("incorrect executable link"));
                }
                count += 1;
                Ok(())
            })?;
        }
        let actual = fs::read_dir(bin)?.try_fold(0, |n, entry| entry.map(|_| n + 1))?;
        if actual != count {
            return Err(invalid("unexpected executable in profile"));
        }
        Ok((parent, selected))
    }

    fn write(&self, staging: &Path, parent: u64, selected: &Selection<'_>) -> io::Result<()> {
        let bin = staging.join("bin");
        fs::create_dir(&bin)?;
        for path in selected.packages.values() {
            install::binaries(self.root, path, |name, target| {
                symlink(target, bin.join(name))
            })?;
        }
        write_manifest(&staging.join("parent"), &format!("{parent}\n"))?;
        write_manifest(&staging.join("nit.lock"), &selected.lock)?;
        write_manifest(&staging.join("paths"), &selected.paths)?;
        sync_dir(&bin)?;
        sync_dir(staging)
    }
}

fn number(s: &str) -> io::Result<u64> {
    s.parse::<u64>()
        .ok()
        .filter(|n| *n != 0 && n.to_string() == s)
        .ok_or(invalid("expected a positive generation number"))
}

fn active(root: &Path) -> io::Result<u64> {
    let target = fs::read_link(root.join("profile"))?;
    number(
        target
            .to_str()
            .and_then(|s| s.strip_prefix("profiles/"))
            .ok_or(invalid("invalid profile target"))?,
    )
}

fn generations(root: &Path) -> io::Result<BTreeSet<u64>> {
    let mut ids = BTreeSet::new();
    for entry in fs::read_dir(root.join("profiles"))? {
        let entry = entry?;
        directory(&entry.path())?;
        let id = number(
            entry
                .file_name()
                .to_str()
                .ok_or(invalid("invalid generation name"))?,
        )?;
        ids.insert(id);
    }
    Ok(ids)
}

// Persist the target generation before replacing the active link. After the
// rename reports success, an fsync error can no longer undo the visible switch.
fn switch(
    root: &Path,
    staging: &Path,
    from: u64,
    to: u64,
    prepare: impl FnOnce() -> io::Result<()>,
) -> io::Result<()> {
    let pending = staging.join(".nit-switch");
    symlink(format!("profiles/{to}"), &pending)?;
    let result = (|| {
        prepare()?;
        sync_dir(&root.join("profiles"))?;
        sync_dir(staging)?;
        if active(root)? != from {
            return Err(invalid("active profile changed"));
        }
        fs::rename(&pending, root.join("profile"))
    })();
    if let Err(error) = result {
        return cleanup(
            Err(error),
            fs::remove_file(pending).and_then(|()| sync_dir(staging)),
        );
    }

    let target = sync_dir(root);
    let source = if staging != root {
        sync_dir(staging)
    } else {
        Ok(())
    };
    cleanup(target, source).map_err(|e| {
        io::Error::other(format!(
            "generation {to} is active. Profile sync failed: {e}"
        ))
    })
}

fn lock_image(root: &Path) -> io::Result<File> {
    let guard = lock_root(root)?;
    match root.join(".nit-offline").symlink_metadata() {
        Ok(_) => return Err(invalid("offline profile requires its dedicated interface")),
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        Err(e) => return Err(e),
    }
    Ok(guard)
}

fn execute(root: &Path, cmd: &str, args: &[String]) -> io::Result<()> {
    let _guard = lock_image(root)?;
    let ids = generations(root)?;
    let current = active(root)?;
    if !ids.contains(&current) {
        return Err(invalid("missing active or initial generation"));
    }
    let marker = read(&root.join(".nit-image"), MAX_IMAGE_INFO)?;
    #[cfg(feature = "source-image")]
    if matches!(
        marker.split_once('\t').map(|(version, _)| version),
        Some(source::MIXED | source::MIXED_EMPTY)
    ) {
        return Err(invalid("mixed source image requires source-profile"));
    }
    let initial = origin(root, &marker)?;
    let image = Image::parse(root, &initial, &marker)?;
    #[cfg(feature = "guest-gc")]
    let image = guest::load(image, &ids, &marker)?;
    if !ids.contains(&1) && !image.retired.contains(&1) {
        return Err(invalid("missing initial generation"));
    }
    match (cmd, args) {
        #[cfg(feature = "guest-gc")]
        ("gc", [mode, rest @ ..]) if mode == "--guest-collect" => {
            guest::collect(image, &ids, current, &marker, rest)
        }
        ("gc", args) => {
            let listing = gc::preview(&image, &ids, current, args)?;
            io::stdout().lock().write_all(listing.as_bytes())
        }
        _ => manage(&image, root, &ids, current, cmd, args),
    }
}

fn publish_profile(
    image: &Image<'_>,
    work: &Path,
    ids: &BTreeSet<u64>,
    current: u64,
    selected: &Selection<'_>,
) -> io::Result<()> {
    let root = image.root;
    let next = ids
        .last()
        .max(image.retired.last())
        .unwrap()
        .checked_add(1)
        .ok_or(invalid("generation overflow"))?;
    let staging = work.join(".nit-profile");
    switch(root, work, current, next, || {
        fs::DirBuilder::new().mode(0o700).create(&staging)?;
        let result = image
            .write(&staging, current, selected)
            .and_then(|_| install::publish(&staging, &root.join(format!("profiles/{next}"))));
        if let Err(error) = result {
            return cleanup(
                Err(error),
                fs::remove_dir_all(&staging).and_then(|()| sync_dir(work)),
            );
        }
        Ok(())
    })
}

fn manage(
    image: &Image<'_>,
    staging: &Path,
    ids: &BTreeSet<u64>,
    current: u64,
    cmd: &str,
    args: &[String],
) -> io::Result<()> {
    let root = image.root;
    match (cmd, args) {
        ("generations", []) => {
            let mut list = String::new();
            for id in ids {
                let (parent, selection) = image.load(*id)?;
                let status = if *id == current { "active" } else { "inactive" };
                let names = selection
                    .packages
                    .keys()
                    .copied()
                    .collect::<Vec<_>>()
                    .join(",");
                list.push_str(&format!("{id}\t{parent}\t{status}\t{names}\n"));
            }
            io::stdout().lock().write_all(list.as_bytes())
        }
        ("remove", [name]) => {
            let (_, selection) = image.load(current)?;
            if !selection.packages.contains_key(name.as_str()) {
                return Err(invalid("package not in active profile"));
            }
            let selected =
                image.select(selection.packages.keys().copied().filter(|&s| s != name))?;
            if image.minimum.is_some_and(|lock| {
                lock.lines()
                    .skip(1)
                    .any(|row| row.split_once('\t').is_some_and(|(key, _)| key == name))
            }) {
                return Err(invalid("package required by the boot profile"));
            }
            publish_profile(image, staging, ids, current, &selected)
        }
        ("rollback", []) | ("switch", [_]) => {
            let to = match args.first() {
                Some(n) => number(n)?,
                None => image.load(current)?.0,
            };
            if !ids.contains(&to) {
                return Err(invalid("no such generation"));
            }
            image.load(to)?;
            switch(root, staging, current, to, || {
                sync_generation(&root.join(format!("profiles/{to}")))
            })
        }
        _ => Err(invalid(USAGE)),
    }
}

pub fn run(args: &[String]) -> Result<(), String> {
    let [cmd, flag, root, tail @ ..] = args else {
        return Err(USAGE.into());
    };
    if flag != "--root" || root.starts_with("--") {
        return Err(USAGE.into());
    }
    execute(Path::new(root), cmd, tail).map_err(|e| format!("{cmd}: {e}"))
}
