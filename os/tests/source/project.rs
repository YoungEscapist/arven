//! A project records a verified choice. It never supplies service definitions,
//! trust anchors or a location from which the planner may fetch new inputs.
use super::{bytes, require, Draft, ENTRY, TARGET};
use crate::source::{O_NOFOLLOW, O_NONBLOCK};
use std::collections::BTreeMap;
use std::ffi::{c_char, c_int, c_uint, CString};
use std::fs::{self, File, Metadata};
use std::io::{self, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

pub(super) type Files = BTreeMap<&'static str, Vec<u8>>;
const NAMES: [&str; 7] = [
    "project",
    "options.nith",
    ENTRY,
    "catalog.lock",
    "nit.lock",
    "index.tsv",
    "recipe.tsv",
];

pub(super) fn validate_name(name: &str) -> io::Result<()> {
    require(
        (1..=48).contains(&name.len())
            && name.as_bytes()[0].is_ascii_lowercase()
            && name
                .bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, b'_' | b'-')),
        "expected a lowercase project name starting with a letter (up to 48 characters)",
    )
}

fn header() -> Vec<u8> {
    format!("nixith-source-project-1\t{TARGET}\n").into_bytes()
}

pub(super) fn contents(draft: &Draft) -> io::Result<Files> {
    Ok(BTreeMap::from([
        ("project", header()),
        ("options.nith", bytes(&draft.0.join("options.nith"))?),
        (ENTRY, bytes(&draft.0.join(ENTRY))?),
        ("catalog.lock", bytes(&draft.0.join("catalog.lock"))?),
        ("nit.lock", bytes(&draft.0.join("export/nit.lock"))?),
        ("index.tsv", bytes(Path::new("/etc/nit/index.tsv"))?),
        ("recipe.tsv", bytes(Path::new("/etc/nit/recipe.tsv"))?),
    ]))
}

// The only allowed records are the seven locally regenerated files, in
// fixed order. No input-controlled lengths, paths or instructions are parsed.
fn record(output: &mut Vec<u8>, name: &str, data: &[u8]) -> io::Result<()> {
    require(!data.is_empty(), "empty project record")?;
    writeln!(output, "{name}\t{}", data.len())?;
    require(
        output.len().saturating_add(data.len()) <= crate::journal::MAX,
        "source export too large",
    )?;
    output.extend_from_slice(data);
    Ok(())
}

pub(super) fn prefix(options: &[u8]) -> io::Result<Vec<u8>> {
    let mut output = format!("nixith-source-export-1\t{TARGET}\n").into_bytes();
    record(&mut output, "project", &header())?;
    record(&mut output, "options.nith", options)?;
    Ok(output)
}

pub(super) fn bundle(files: &Files) -> io::Result<Vec<u8>> {
    require(
        files.len() == NAMES.len()
            && NAMES.iter().all(|key| files.contains_key(key))
            && files["project"] == header(),
        "invalid source project for export",
    )?;
    let mut output = prefix(&files["options.nith"])?;
    for &name in &NAMES[2..] {
        record(&mut output, name, &files[name])?;
    }
    Ok(output)
}

pub(super) fn incoming(path: &Path) -> io::Result<Vec<u8>> {
    let before = path.symlink_metadata()?;
    require(
        before.is_file()
            && before.nlink() == 1
            && before.len() > 0
            && before.mode() & 0o7133 == 0
            && before.mode() & 0o400 != 0
            && (before.uid() == 0 || before.uid() == fs::metadata("/proc/self")?.uid()),
        "expected a regular source export with a single link and trusted ownership",
    )?;
    let data = bytes(path)?;
    require(
        same(&before, &path.symlink_metadata()?),
        "source export changed during read",
    )?;
    Ok(data)
}

// Bind subsequent opens to a directory we have actually checked, including
// when another process renames a directory during a snapshot.
fn anchor(dir: &File) -> PathBuf {
    PathBuf::from(format!("/proc/self/fd/{}", dir.as_raw_fd()))
}

fn same(a: &Metadata, b: &Metadata) -> bool {
    (a.dev(), a.ino(), a.ctime(), a.ctime_nsec(), a.len())
        == (b.dev(), b.ino(), b.ctime(), b.ctime_nsec(), b.len())
}

fn directory(path: &Path) -> io::Result<File> {
    let before = path.symlink_metadata()?;
    require(
        before.is_dir()
            && before.uid() == fs::metadata("/proc/self")?.uid()
            && before.mode() & 0o7777 == 0o700,
        "expected a private source project directory",
    )?;
    let dir = File::options()
        .read(true)
        .custom_flags(O_NOFOLLOW | O_NONBLOCK)
        .open(path)?;
    require(
        same(&before, &dir.metadata()?),
        "project directory changed during open",
    )?;
    Ok(dir)
}

fn storage(home: &Path, create: bool) -> io::Result<File> {
    let owner = directory(home)?;
    let root = anchor(&owner).join("sources");
    if create {
        match fs::DirBuilder::new().mode(0o700).create(&root) {
            Ok(()) => owner.sync_all()?,
            Err(err) if err.kind() == io::ErrorKind::AlreadyExists => {}
            Err(err) => return Err(err),
        }
    }
    directory(&root)
}

fn snapshot(dir: &File) -> io::Result<Files> {
    let root = anchor(dir);
    let before = dir.metadata()?;
    let mut entries = 0;
    for entry in fs::read_dir(&root)? {
        let name = entry?.file_name();
        require(
            NAMES.iter().any(|key| *key == name),
            "unexpected source project file",
        )?;
        entries += 1;
    }
    require(entries == NAMES.len(), "incomplete source project")?;
    let mut files = Files::new();
    for key in NAMES {
        let path = root.join(key);
        let info = path.symlink_metadata()?;
        require(
            info.is_file()
                && info.len() > 0
                && info.nlink() == 1
                && info.uid() == before.uid()
                && info.mode() & 0o7777 == 0o600,
            "expected one private, nonempty source project file",
        )?;
        let data = bytes(&path)?;
        require(
            same(&info, &path.symlink_metadata()?),
            "project file changed during read",
        )?;
        files.insert(key, data);
    }
    require(
        same(&before, &dir.metadata()?),
        "project directory changed during read",
    )?;
    require(
        files["project"] == header(),
        "unexpected source project version or platform",
    )?;
    Ok(files)
}

pub(super) fn read(home: &Path, name: &str) -> io::Result<Files> {
    validate_name(name)?;
    let root = storage(home, false)?;
    let path = anchor(&root).join(name);
    let project = directory(&path)?;
    let files = snapshot(&project)?;
    require(
        same(&project.metadata()?, &path.symlink_metadata()?),
        "source project moved during read",
    )?;
    Ok(files)
}

extern "C" {
    fn renameat2(
        oldfd: c_int,
        old: *const c_char,
        newfd: c_int,
        new: *const c_char,
        flags: c_uint,
    ) -> c_int;
}

pub(super) fn publish(home: &Path, name: &str, files: &Files) -> io::Result<()> {
    validate_name(name)?;
    let dest = CString::new(name)?;
    let root = storage(home, true)?;
    let stage = Draft::create(&anchor(&root))?;
    let parent = directory(&stage.0)?;
    let folder = anchor(&parent).join("bundle");
    fs::DirBuilder::new().mode(0o700).create(&folder)?;
    let bundle = directory(&folder)?;
    for key in NAMES {
        let data = files
            .get(key)
            .ok_or_else(|| io::Error::other("missing project data"))?;
        let mut output = File::options()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(anchor(&bundle).join(key))?;
        output.write_all(data)?;
        output.sync_all()?;
    }
    require(&snapshot(&bundle)? == files, "incomplete staged project")?;
    bundle.sync_all()?;
    parent.sync_all()?;
    crate::checkpoint("source-staged");
    const RENAME_NOREPLACE: c_uint = 1;
    // SAFETY: Both descriptors are open directories. Only single-component,
    // NUL-terminated names are passed. The kernel refuses any existing target.
    let status = unsafe {
        renameat2(
            parent.as_raw_fd(),
            c"bundle".as_ptr(),
            root.as_raw_fd(),
            dest.as_ptr(),
            RENAME_NOREPLACE,
        )
    };
    if status != 0 {
        return Err(io::Error::last_os_error());
    }
    crate::checkpoint("source-renamed");
    parent.sync_all()?;
    drop(stage);
    root.sync_all()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{symlink, PermissionsExt};

    fn payload() -> Files {
        let mut files: Files = NAMES
            .iter()
            .map(|&name| (name, name.as_bytes().to_vec()))
            .collect();
        files.insert("project", header());
        files
    }

    fn home() -> Draft {
        Draft::create(&std::env::temp_dir()).unwrap()
    }

    #[test]
    fn export_has_fixed_order_and_byte_lengths() {
        let data = payload();
        let package = bundle(&data).unwrap();
        let mut expected = format!("nixith-source-export-1\t{TARGET}\n").into_bytes();
        for key in NAMES {
            writeln!(expected, "{key}\t{}", data[key].len()).unwrap();
            expected.extend_from_slice(&data[key]);
            let mut damaged = data.clone();
            damaged.remove(key);
            assert!(bundle(&damaged).is_err());
            damaged.insert(key, Vec::new());
            assert!(bundle(&damaged).is_err());
        }
        assert_eq!(package, expected);
        assert!(package.starts_with(&prefix(&data["options.nith"]).unwrap()));
        let mut extra = data.clone();
        extra.insert("another", b"value".to_vec());
        assert!(bundle(&extra).is_err());
        let mut foreign = data.clone();
        foreign.insert(
            "project",
            b"nixith-source-project-1\tunknown-linux\n".to_vec(),
        );
        assert!(bundle(&foreign).is_err());
        let mut huge = data;
        huge.insert("recipe.tsv", vec![b'x'; crate::journal::MAX]);
        assert!(bundle(&huge).is_err());
    }

    #[test]
    fn incoming_is_one_bounded_ordinary_file() {
        let work = home();
        let path = work.0.join("choice");
        let alias = work.0.join("other");
        assert!(incoming(&work.0).is_err());
        fs::write(&path, b"").unwrap();
        assert!(incoming(&path).is_err());
        let data = bundle(&payload()).unwrap();
        fs::write(&path, &data).unwrap();
        for mode in [0o400, 0o600, 0o640, 0o644] {
            fs::set_permissions(&path, fs::Permissions::from_mode(mode)).unwrap();
            assert_eq!(incoming(&path).unwrap(), data);
        }
        for mode in [0o620, 0o666, 0o700, 0o6044, 0o111, 0o200] {
            fs::set_permissions(&path, fs::Permissions::from_mode(mode)).unwrap();
            assert!(incoming(&path).is_err());
        }
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        symlink(&path, &alias).unwrap();
        assert!(incoming(&alias).is_err());
        fs::remove_file(&alias).unwrap();
        fs::hard_link(&path, &alias).unwrap();
        assert!(incoming(&path).is_err());
        assert!(incoming(&alias).is_err());
        fs::remove_file(&alias).unwrap();
        File::options()
            .write(true)
            .open(&path)
            .unwrap()
            .set_len(crate::journal::MAX as u64 + 1)
            .unwrap();
        assert!(incoming(&path).is_err());
    }

    #[test]
    fn one_component_only() {
        for name in ["a", "project-1", "hello_demo", &"x".repeat(48)] {
            validate_name(name).unwrap();
        }
        for name in [
            "",
            "A",
            "1a",
            ".",
            "a.",
            "..",
            "../p",
            "a/b",
            "-c",
            "a\nb",
            "é",
            "a\0",
            &"x".repeat(49),
        ] {
            assert!(validate_name(name).is_err(), "{name:?}");
        }
    }

    #[test]
    fn snapshot_is_private_and_never_clobbered() {
        let home = home();
        let data = payload();
        assert!(read(&home.0, "cfg").is_err());
        assert!(!home.0.join("sources").exists());
        publish(&home.0, "cfg", &data).unwrap();
        let dir = home.0.join("sources/cfg");
        let before = dir.metadata().unwrap();
        let mut other = data.clone();
        other.insert(ENTRY, b"second".to_vec());
        assert_eq!(
            publish(&home.0, "cfg", &other).unwrap_err().kind(),
            io::ErrorKind::AlreadyExists
        );
        assert!(same(&before, &dir.metadata().unwrap()));
        assert_eq!(read(&home.0, "cfg").unwrap(), data);
        for path in [&dir, &dir.join(ENTRY)] {
            let mode = path.metadata().unwrap().permissions();
            fs::set_permissions(path, fs::Permissions::from_mode(0o755)).unwrap();
            assert!(read(&home.0, "cfg").is_err());
            fs::set_permissions(path, mode).unwrap();
        }
        fs::write(
            dir.join("project"),
            b"nixith-source-project-1\tunknown-linux\n",
        )
        .unwrap();
        assert!(read(&home.0, "cfg").is_err());
    }

    #[test]
    fn invalid_stage_and_untrusted_paths_leave_no_choice() {
        let home = home();
        let base = home.0.join("sources");
        for bad in [vec![], vec![0; crate::journal::MAX + 1]] {
            let mut data = payload();
            data.insert("nit.lock", bad);
            assert!(publish(&home.0, "cfg", &data).is_err());
            assert!(fs::read_dir(&base).unwrap().next().is_none());
        }
        fs::create_dir(base.join("blank")).unwrap();
        assert!(publish(&home.0, "blank", &payload()).is_err());
        assert!(fs::read_dir(base.join("blank")).unwrap().next().is_none());
        symlink("blank", base.join("link")).unwrap();
        assert!(publish(&home.0, "link", &payload()).is_err());
        assert!(read(&home.0, "link").is_err());
        assert!(base.join("link").is_symlink());
        fs::rename(&base, home.0.join("real")).unwrap();
        symlink("real", &base).unwrap();
        assert!(publish(&home.0, "new", &payload()).is_err());
        assert!(!base.join("new").exists());
    }

    #[test]
    fn one_whole_publisher_wins() {
        let home = home();
        storage(&home.0, true).unwrap();
        let start = std::sync::Barrier::new(2);
        let results = std::thread::scope(|s| {
            let writer = |n: u8| {
                let mut data = payload();
                for (key, value) in &mut data {
                    if *key != "project" {
                        value.push(n);
                    }
                }
                start.wait();
                publish(&home.0, "same", &data).ok().map(|_| data)
            };
            let first = s.spawn(move || writer(1));
            let second = s.spawn(move || writer(2));
            [first.join().unwrap(), second.join().unwrap()]
        });
        let winners: Vec<_> = results.into_iter().flatten().collect();
        assert_eq!(winners.len(), 1);
        assert_eq!(read(&home.0, "same").unwrap(), winners[0]);
    }
}
