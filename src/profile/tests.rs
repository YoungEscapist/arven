use super::*;
use crate::{lock, narinfo::VerifiedNarInfo};
use std::sync::atomic::{AtomicUsize, Ordering};

const COMMON: &str = "/nix/store/00000000000000000000000000000000-common";
const TRANSITIVE: &str = "/nix/store/11111111111111111111111111111111-leaf";
const FD_ONLY: &str = "/nix/store/22222222222222222222222222222222-fd-only";

fn signed(names: &[&str]) -> lock::Selection<'static> {
    lock::select(
        include_bytes!("../../catalog/small.tsv"),
        include_bytes!("../../tests/fixtures/demo.pub"),
        include_bytes!("../../tests/fixtures/demo.sig"),
        "x86_64-linux",
        &names.iter().map(|s| s.to_string()).collect::<Vec<_>>(),
    )
    .unwrap()
}

struct Temp(PathBuf);

impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

// Use real signed root selections but synthetic store objects and edges.
// No packages, host store, external binaries or archives are required.
fn fixture() -> Temp {
    static SEQ: AtomicUsize = AtomicUsize::new(0);
    let id = SEQ.fetch_add(1, Ordering::Relaxed);
    let root = std::env::temp_dir().join(format!("nit-profiles-{}-{id}", std::process::id()));
    fs::DirBuilder::new().mode(0o700).create(&root).unwrap();
    let tmp = Temp(root);
    let root = &tmp.0;
    let selection = signed(&["fd", "ripgrep"]);
    let mut closure = BTreeMap::new();
    for (path, refs, command) in [
        (selection.roots[0], vec![COMMON, FD_ONLY], Some("fd")),
        (selection.roots[1], vec![COMMON], Some("rg")),
        (COMMON, vec![COMMON, TRANSITIVE], None),
        (TRANSITIVE, vec![], None),
        (FD_ONLY, vec![], None),
    ] {
        let item = install::store_item(root, path);
        fs::create_dir_all(&item).unwrap();
        if let Some(name) = command {
            fs::create_dir(item.join("bin")).unwrap();
            let exe = item.join("bin").join(name);
            fs::write(&exe, "fixture only").unwrap();
            fs::set_permissions(exe, fs::Permissions::from_mode(0o755)).unwrap();
        }
        closure.insert(
            path.to_owned(),
            VerifiedNarInfo {
                path: path.into(),
                references: refs.into_iter().map(str::to_owned).collect(),
                nar_hash: String::new(),
                nar_size: 0,
                url: String::new(),
                compression: String::new(),
            },
        );
    }
    initialize(root, &selection.lock, &closure).unwrap();
    tmp
}

fn remove(root: &Path, name: &str) -> io::Result<()> {
    execute(root, "remove", &[name.into()])
}

fn choose(root: &Path, id: &str) -> io::Result<()> {
    execute(root, "switch", &[id.into()])
}

fn rollback(root: &Path) -> io::Result<()> {
    execute(root, "rollback", &[])
}

#[test]
fn removal_preserves_history_and_recomputes_shared_closure() {
    let Temp(ref root) = fixture();
    let original = signed(&["fd", "ripgrep"]);
    let rg = signed(&["ripgrep"]);
    assert!(rollback(root).is_err());
    assert!(remove(root, "absent").is_err());
    remove(root, "fd").unwrap();
    assert_eq!(active(root).unwrap(), 2);
    let second = root.join("profiles/2");
    assert_eq!(
        fs::read_to_string(second.join("nit.lock")).unwrap(),
        rg.lock
    );
    assert_eq!(
        fs::read_to_string(second.join("paths")).unwrap(),
        format!("{COMMON}\n{TRANSITIVE}\n{}\n", rg.roots[0])
    );
    assert!(!second.join("bin/fd").is_symlink());
    assert_eq!(
        fs::read_link(second.join("bin/rg")).unwrap(),
        Path::new(rg.roots[0]).join("bin/rg")
    );
    assert!(remove(root, "fd").is_err());

    remove(root, "ripgrep").unwrap();
    let empty = root.join("profiles/3");
    assert_eq!(fs::read_dir(empty.join("bin")).unwrap().count(), 0);
    assert_eq!(fs::read(empty.join("paths")).unwrap(), b"");
    assert!(fs::read_to_string(empty.join("nit.lock"))
        .unwrap()
        .ends_with("\t0\n"));
    assert_eq!(fs::read_dir(root.join("nix/store")).unwrap().count(), 5);
    assert_eq!(
        fs::read_to_string(root.join("profiles/1/nit.lock")).unwrap(),
        original.lock
    );
    assert_eq!(
        fs::read(install::store_item(root, original.roots[0]).join("bin/fd")).unwrap(),
        b"fixture only"
    );

    rollback(root).unwrap();
    assert_eq!(active(root).unwrap(), 2);
    rollback(root).unwrap();
    assert_eq!(active(root).unwrap(), 1);
    remove(root, "ripgrep").unwrap();
    assert_eq!(active(root).unwrap(), 4);
    rollback(root).unwrap();
    assert_eq!(active(root).unwrap(), 1);
    choose(root, "3").unwrap();
    assert_eq!(active(root).unwrap(), 3);
    choose(root, "2").unwrap();
    assert_eq!(active(root).unwrap(), 2);
    assert_eq!(generations(root).unwrap(), BTreeSet::from([1, 2, 3, 4]));
    assert_eq!(
        fs::read_to_string(second.join("nit.lock")).unwrap(),
        rg.lock
    );
}

#[test]
fn lock_and_failed_switch_leave_prior_state() {
    let Temp(ref root) = fixture();
    let guard = File::open(root).unwrap();
    guard.try_lock().unwrap();
    assert!(remove(root, "fd")
        .unwrap_err()
        .to_string()
        .contains("cannot lock image"));
    drop(guard);

    for key in [".nit-switch", ".nit-profile"] {
        let path = root.join(key);
        fs::write(&path, "occupied").unwrap();
        assert!(remove(root, "fd").is_err());
        assert_eq!(fs::read(&path).unwrap(), b"occupied");
        fs::remove_file(path).unwrap();
        assert_eq!(active(root).unwrap(), 1);
        assert_eq!(generations(root).unwrap(), BTreeSet::from([1]));
        assert!(!root.join(".nit-switch").is_symlink());
    }

    remove(root, "fd").unwrap();
    assert!(switch(root, 2, 1, || {
        assert_eq!(active(root).unwrap(), 2);
        assert!(root.join(".nit-switch").is_symlink());
        Err(io::Error::other("injected failure before rename"))
    })
    .is_err());
    assert_eq!(active(root).unwrap(), 2);
    assert!(!root.join(".nit-switch").is_symlink());
    rollback(root).unwrap();
}

#[test]
fn refuses_substituted_directories_and_manifests() {
    let Temp(ref root) = fixture();
    let alias = root.join("alias");
    symlink(".", &alias).unwrap();
    assert!(remove(&alias, "fd").is_err());
    let saved = root.join("backup");
    let selection = signed(&["fd"]);
    let fd = install::store_item(root, selection.roots[0]);
    for target in [
        root.join("nix"),
        root.join("nix/store"),
        root.join("profiles"),
        root.join("profiles/1"),
        root.join("profiles/1/bin"),
        root.join("profiles/1/nit.lock"),
        root.join("profiles/1/paths"),
        root.join("profiles/1/parent"),
        root.join(".nit-image"),
        root.join(".nit-origin.lock"),
        fd.join("bin"),
        fd,
        install::store_item(root, COMMON),
    ] {
        fs::rename(&target, &saved).unwrap();
        symlink(&saved, &target).unwrap();
        assert!(remove(root, "fd").is_err(), "accepted {}", target.display());
        fs::remove_file(&target).unwrap();
        fs::rename(&saved, &target).unwrap();
        assert_eq!(active(root).unwrap(), 1);
    }
    assert_eq!(generations(root).unwrap(), BTreeSet::from([1]));
    remove(root, "fd").unwrap();
}

#[test]
fn refuses_noncanonical_links_and_corrupt_rollback_targets() {
    let Temp(ref root) = fixture();
    for id in ["01", "0", "+1", "../1", "1/", "2", "18446744073709551616"] {
        assert!(choose(root, id).is_err());
        assert_eq!(active(root).unwrap(), 1);
    }
    let link = root.join("profile");
    for target in [
        "profiles/01",
        "profiles/../profiles/1",
        "/profiles/1",
        "profiles/1/",
    ] {
        fs::remove_file(&link).unwrap();
        symlink(target, &link).unwrap();
        assert!(remove(root, "fd").is_err());
        assert_eq!(fs::read_link(&link).unwrap().as_os_str(), target);
    }
    fs::remove_file(&link).unwrap();
    symlink("profiles/1", &link).unwrap();
    remove(root, "fd").unwrap();
    for name in ["paths", "nit.lock", "parent"] {
        let file = root.join("profiles/1").join(name);
        let before = fs::read(&file).unwrap();
        fs::write(&file, "invalid\n").unwrap();
        assert!(rollback(root).is_err());
        assert_eq!(active(root).unwrap(), 2);
        fs::write(file, before).unwrap();
    }
    let fd = root.join("profiles/1/bin/fd");
    fs::remove_file(&fd).unwrap();
    symlink("/elsewhere", &fd).unwrap();
    assert!(rollback(root).is_err());
    assert_eq!(active(root).unwrap(), 2);
}

#[test]
fn origin_is_independent_and_v1_images_remain_readable() {
    let Temp(ref root) = fixture();
    let marker = root.join(".nit-image");
    let v2 = fs::read_to_string(&marker).unwrap();
    let file = root.join(".nit-origin.lock");
    let expected = signed(&["fd", "ripgrep"]).lock;
    assert!(v2.starts_with("nit-image-v2\t"));
    assert_eq!(origin(root, &v2).unwrap(), expected);
    let first = root.join("profiles/1/nit.lock");
    fs::write(&first, "damaged").unwrap();
    assert_eq!(origin(root, &v2).unwrap(), expected);
    assert!(remove(root, "fd").is_err());
    fs::write(&first, &expected).unwrap();
    fs::write(&file, "bad origin").unwrap();
    assert!(remove(root, "fd").is_err());
    fs::remove_file(&file).unwrap();
    assert!(remove(root, "fd").is_err());
    let v1 = v2.replacen("nit-image-v2", "nit-image-v1", 1);
    fs::write(&marker, &v1).unwrap();
    assert_eq!(origin(root, &v1).unwrap(), expected);
    remove(root, "fd").unwrap();
    rollback(root).unwrap();
    assert!(!file.exists());
    assert_eq!(fs::read_to_string(marker).unwrap(), v1);
}
