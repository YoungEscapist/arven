use super::*;
use crate::{lock, narinfo::VerifiedNarInfo};
use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::sync::atomic::{AtomicUsize, Ordering};

type SyncCheck = Box<dyn Fn(&Path) -> io::Result<()>>;
thread_local! {
    static SYNC_CHECK: RefCell<Option<SyncCheck>> = const { RefCell::new(None) };
}

pub(super) fn before_sync(path: &Path) -> io::Result<()> {
    SYNC_CHECK.with(|slot| {
        if let Some(check) = slot.borrow().as_ref() {
            check(path)
        } else {
            Ok(())
        }
    })
}

fn with_sync_check<T>(
    check: impl Fn(&Path) -> io::Result<()> + 'static,
    run: impl FnOnce() -> T,
) -> T {
    struct Reset;
    impl Drop for Reset {
        fn drop(&mut self) {
            SYNC_CHECK.with(|slot| slot.replace(None));
        }
    }
    SYNC_CHECK.with(|slot| {
        assert!(slot.borrow().is_none());
        slot.replace(Some(Box::new(check)));
    });
    let _reset = Reset;
    run()
}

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

pub(super) struct Temp(pub(super) PathBuf);
impl Temp {
    pub(super) fn new() -> Self {
        static SEQ: AtomicUsize = AtomicUsize::new(0);
        let id = SEQ.fetch_add(1, Ordering::Relaxed);
        let root = std::env::temp_dir().join(format!("nit-profiles-{}-{id}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&root).unwrap();
        Temp(root)
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

// Use real signed root selections but synthetic store objects and edges.
// No packages, host store, external binaries or archives are required.
fn fixture() -> Temp {
    let tmp = Temp::new();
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
                file_hash: String::new(),
                file_size: 0,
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
    assert!(switch(root, root, 2, 1, || {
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
fn syncs_generation_and_its_publication_before_switching() {
    let Temp(ref root) = fixture();
    let events = Rc::new(RefCell::new(Vec::new()));
    with_sync_check(
        {
            let root = root.clone();
            let events = events.clone();
            move |path| {
                events.borrow_mut().push((
                    path.strip_prefix(&root).unwrap().to_owned(),
                    active(&root)?,
                    root.join("profiles/2").exists(),
                ));
                Ok(())
            }
        },
        || remove(root, "fd").unwrap(),
    );
    let expected = [
        (".nit-profile/parent", 1, false),
        (".nit-profile/nit.lock", 1, false),
        (".nit-profile/paths", 1, false),
        (".nit-profile/bin", 1, false),
        (".nit-profile", 1, false),
        ("profiles", 1, true),
        ("", 1, true),
        ("", 2, true),
    ];
    assert_eq!(
        *events.borrow(),
        expected.map(|(path, id, published)| (PathBuf::from(path), id, published))
    );
}

#[test]
fn sync_failure_reports_the_correct_side_of_the_switch() {
    for (failed_path, active_at_failure, expected_ids) in [
        (".nit-profile/parent", 1, BTreeSet::from([1])),
        ("profiles", 1, BTreeSet::from([1, 2])),
        ("", 2, BTreeSet::from([1, 2])),
    ] {
        let Temp(ref root) = fixture();
        let failures = Rc::new(Cell::new(0));
        let result = with_sync_check(
            {
                let root = root.clone();
                let failures = failures.clone();
                move |path| {
                    if path == root.join(failed_path) && active(&root)? == active_at_failure {
                        failures.set(failures.get() + 1);
                        return Err(io::Error::other("injected sync failure"));
                    }
                    Ok(())
                }
            },
            || remove(root, "fd"),
        );
        let error = result.unwrap_err().to_string();
        assert_eq!(failures.get(), 1);
        assert!(error.contains("injected sync failure"), "{error}");
        assert_eq!(
            error.contains("generation 2 is active"),
            active_at_failure == 2
        );
        assert_eq!(active(root).unwrap(), active_at_failure);
        assert_eq!(generations(root).unwrap(), expected_ids);
        for pending in [".nit-switch", ".nit-profile"] {
            assert!(root.join(pending).symlink_metadata().is_err());
        }
        let marker = read(&root.join(".nit-image"), MAX_IMAGE_INFO).unwrap();
        let initial = origin(root, &marker).unwrap();
        let image = Image::parse(root, &initial, &marker).unwrap();
        for id in expected_ids {
            image.load(id).unwrap();
        }
    }
}

#[test]
fn switching_to_existing_generation_syncs_its_manifests_before_activation() {
    let Temp(ref root) = fixture();
    remove(root, "fd").unwrap();
    let error = with_sync_check(
        {
            let lock = root.join("profiles/1/nit.lock");
            move |path| {
                if path == lock {
                    return Err(io::Error::other("injected sync failure"));
                }
                Ok(())
            }
        },
        || choose(root, "1").unwrap_err(),
    );
    assert!(error.to_string().contains("injected sync failure"));
    assert_eq!(active(root).unwrap(), 2);
    assert!(!root.join(".nit-switch").is_symlink());
    choose(root, "1").unwrap();
    assert_eq!(active(root).unwrap(), 1);
}

#[cfg(any(feature = "offline-profile", feature = "source-image"))]
#[test]
fn cross_directory_switch_syncs_both_parents_and_persists_staging_removal() {
    use super::scratch::Scratch;

    let Temp(ref root) = fixture();
    let observed = Rc::new(RefCell::new(Vec::new()));
    let staging = format!(".nit-work-{}-0", std::process::id());
    let run = || {
        Scratch::run(root, |work| {
            let marker = read(&root.join(".nit-image"), MAX_IMAGE_INFO)?;
            let initial = origin(root, &marker)?;
            let image = Image::parse(root, &initial, &marker)?;
            manage(
                &image,
                work,
                &BTreeSet::from([1]),
                1,
                "remove",
                &["fd".into()],
            )
        })
    };
    let error = with_sync_check(
        {
            let root = root.clone();
            let staging = root.join(&staging);
            let observed = observed.clone();
            move |path| {
                if active(&root)? == 2 && (path == root || path == staging) {
                    let exists = staging.exists();
                    observed.borrow_mut().push((path == root, exists));
                    if !exists {
                        return Err(io::Error::other("injected staging removal sync failure"));
                    }
                }
                Ok(())
            }
        },
        || run().unwrap_err(),
    );
    // Destination and source are synced after rename, followed by the
    // image directory again after the private staging entry is removed.
    assert_eq!(
        *observed.borrow(),
        [(true, true), (false, true), (true, false)]
    );
    assert!(error
        .to_string()
        .contains("injected staging removal sync failure"));
    assert_eq!(active(root).unwrap(), 2);
    assert!(!root.join(staging).exists());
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

// Keep the lock and both manifest buffers alive as long as a GC plan borrows
// them. Return owned sets to make assertions independent of the test buffers.
fn reach(
    root: &Path,
    exclusions: &[u64],
    extra: &[&str],
) -> io::Result<(BTreeSet<String>, BTreeSet<String>)> {
    let _guard = lock_root(root)?;
    let marker = read(&root.join(".nit-image"), MAX_IMAGE_INFO)?;
    let initial = origin(root, &marker)?;
    let image = Image::parse(root, &initial, &marker)?;
    let plan = gc::plan(
        &image,
        &generations(root)?,
        active(root)?,
        &exclusions.iter().copied().collect(),
        extra,
    )?;
    Ok((
        plan.keep.into_iter().map(str::to_owned).collect(),
        plan.candidates.into_iter().map(str::to_owned).collect(),
    ))
}

fn gc_cli(root: &Path, args: &[&str]) -> io::Result<()> {
    execute(
        root,
        "gc",
        &args.iter().map(|s| s.to_string()).collect::<Vec<_>>(),
    )
}

#[test]
fn gc_respects_generations_transitive_edges_and_extra_roots() {
    let Temp(ref root) = fixture();
    let paths = signed(&["fd", "ripgrep"]).roots;
    let [fd, rg] = paths[..] else { panic!() };
    let set = |paths: &[&str]| paths.iter().map(|s| s.to_string()).collect::<BTreeSet<_>>();
    let all = set(&[fd, rg, COMMON, TRANSITIVE, FD_ONLY]);
    let none = BTreeSet::new();
    remove(root, "fd").unwrap();
    // An unregistered object is not traversed or proposed for collection.
    let unmanaged = "/nix/store/33333333333333333333333333333333-unmanaged";
    let link = install::store_item(root, unmanaged);
    symlink("does-not-exist", &link).unwrap();
    assert_eq!(reach(root, &[], &[]).unwrap(), (all.clone(), none.clone()));
    assert_eq!(
        reach(root, &[1], &[]).unwrap(),
        (set(&[rg, COMMON, TRANSITIVE]), set(&[fd, FD_ONLY]))
    );
    // A package and its transitive dependencies may be pinned independently.
    assert_eq!(
        reach(root, &[1], &[fd]).unwrap(),
        (all.clone(), none.clone())
    );
    assert_eq!(
        reach(root, &[1], &[FD_ONLY]).unwrap(),
        (set(&[rg, COMMON, TRANSITIVE, FD_ONLY]), set(&[fd]))
    );
    assert!(reach(root, &[1], &[unmanaged]).is_err());
    assert!(reach(root, &[1], &["/"]).is_err());
    assert_eq!(fs::read_link(link).unwrap(), Path::new("does-not-exist"));
    remove(root, "ripgrep").unwrap();
    assert_eq!(reach(root, &[1, 2], &[]).unwrap(), (none, all));
    assert_eq!(
        reach(root, &[1, 2], &[COMMON, COMMON]).unwrap(),
        (set(&[COMMON, TRANSITIVE]), set(&[fd, FD_ONLY, rg]))
    );
    // Two branches retain each other's store objects as long as both exist.
    choose(root, "1").unwrap();
    remove(root, "ripgrep").unwrap();
    assert_eq!(active(root).unwrap(), 4);
    assert!(reach(root, &[1], &[]).unwrap().1.is_empty());
    assert_eq!(reach(root, &[1, 2], &[]).unwrap().1, set(&[rg]));
    assert_eq!(generations(root).unwrap(), BTreeSet::from([1, 2, 3, 4]));
    rollback(root).unwrap();
}

#[test]
fn gc_refuses_unsafe_exclusions_occupied_lock_and_pending_switch() {
    let Temp(ref root) = fixture();
    remove(root, "fd").unwrap();
    for args in [
        &[][..],
        &["--delete"],
        &["--dry-run", "--exclude"],
        &["--dry-run", "--exclude", "01"],
        &["--dry-run", "--exclude", "1", "--exclude", "1"],
        &["--dry-run", "--exclude", "2"],
        &["--dry-run", "--exclude", "3"],
        &["--dry-run", "--unknown", "1"],
        &["--dry-run", "--dry-run"],
    ] {
        assert!(gc_cli(root, args).is_err(), "accepted {args:?}");
    }
    let guard = lock_root(root).unwrap();
    assert!(gc_cli(root, &["--dry-run"])
        .unwrap_err()
        .to_string()
        .contains("cannot lock image"));
    drop(guard);
    for pending in [".nit-profile", ".nit-switch"] {
        let path = root.join(pending);
        symlink("absent", &path).unwrap();
        assert!(gc_cli(root, &["--dry-run"]).is_err());
        assert_eq!(fs::read_link(&path).unwrap(), Path::new("absent"));
        fs::remove_file(path).unwrap();
    }
    assert_eq!(active(root).unwrap(), 2);
    assert_eq!(generations(root).unwrap(), BTreeSet::from([1, 2]));
}

#[test]
fn gc_checks_inactive_generations_even_when_excluded() {
    let Temp(ref root) = fixture();
    remove(root, "fd").unwrap();
    for name in [
        "profiles/1/nit.lock",
        "profiles/1/paths",
        "profiles/1/parent",
        ".nit-image",
        ".nit-origin.lock",
    ] {
        let path = root.join(name);
        let original = fs::read(&path).unwrap();
        fs::write(&path, "broken\n").unwrap();
        assert!(gc_cli(root, &["--dry-run", "--exclude", "1"]).is_err());
        assert_eq!(fs::read(&path).unwrap(), b"broken\n");
        fs::write(path, original).unwrap();
    }
    let fd = root.join("profiles/1/bin/fd");
    let target = fs::read_link(&fd).unwrap();
    fs::remove_file(&fd).unwrap();
    symlink("elsewhere", &fd).unwrap();
    assert!(reach(root, &[1], &[]).is_err());
    fs::remove_file(&fd).unwrap();
    symlink(target, &fd).unwrap();
    let known = install::store_item(root, FD_ONLY);
    fs::rename(&known, root.join("saved")).unwrap();
    assert!(reach(root, &[1], &[]).is_err());
    symlink("absent", &known).unwrap();
    assert!(reach(root, &[1], &[]).is_err());
    fs::remove_file(&known).unwrap();
    fs::rename(root.join("saved"), &known).unwrap();
    remove(root, "ripgrep").unwrap();
    fs::rename(root.join("profiles/2"), root.join("saved")).unwrap();
    assert!(reach(root, &[], &[]).is_err());
    assert!(gc_cli(root, &["--dry-run"]).is_err());
}

#[test]
fn gc_rejects_even_well_formed_markers_with_orphan_nodes() {
    let Temp(ref root) = fixture();
    let marker = root.join(".nit-image");
    let original = fs::read_to_string(&marker).unwrap();
    let lock = origin(root, &original).unwrap();
    let node = "/nix/store/zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz-orphan";
    let mut body = original.split_once('\n').unwrap().1.to_owned();
    body.push_str(&format!("{node}\tdir\n"));
    fs::create_dir(install::store_item(root, node)).unwrap();
    fs::write(
        marker,
        format!(
            "nit-image-v2\t{}\t{}\n{body}",
            hash(&lock).unwrap(),
            hash(&body).unwrap()
        ),
    )
    .unwrap();
    assert!(gc_cli(root, &["--dry-run"])
        .unwrap_err()
        .to_string()
        .contains("unreachable"));
}

#[test]
fn explicit_verification_rejects_rehashed_graph_even_if_reachable_set_is_unchanged() {
    let tmp = Temp::new();
    let root = &tmp.0;
    let config = root.join("config");
    fs::create_dir(&config).unwrap();
    fs::copy("catalog/small.tsv", config.join("index.tsv")).unwrap();
    for ext in ["pub", "sig"] {
        fs::copy(
            format!("tests/fixtures/demo.{ext}"),
            config.join(format!("index.{ext}")),
        )
        .unwrap();
    }
    let metadata = Path::new("tests/fixtures/ripgrep");
    let selection = signed(&["ripgrep"]);
    let all = narinfo::closure(&selection.roots, metadata).unwrap();
    for path in all.keys() {
        fs::create_dir_all(install::store_item(root, path)).unwrap();
    }
    initialize(root, &selection.lock, &all).unwrap();
    let check = || verify::run(root, "x86_64-linux", metadata, &config);
    // Stub directories have the right type but the wrong contents.
    assert!(check()
        .unwrap_err()
        .to_string()
        .contains("differs from signed archive"));
    remove(root, "ripgrep").unwrap();
    check().unwrap();

    // Remove a self edge and recompute the local, unsigned marker. Loading the
    // profile still succeeds. The signed graph must independently reject it.
    let marker = root.join(".nit-image");
    let original = fs::read_to_string(&marker).unwrap();
    let body = original.split_once('\n').unwrap().1;
    let path = all
        .values()
        .find(|info| info.references.contains(&info.path))
        .unwrap()
        .path
        .as_str();
    let row = body.lines().find(|row| row.starts_with(path)).unwrap();
    let changed = body.replacen(row, &row.replacen(&format!("\t{path}"), "", 1), 1);
    assert_ne!(body, changed);
    let modified = format!(
        "nit-image-v2\t{}\t{}\n{changed}",
        hash(&selection.lock).unwrap(),
        hash(&changed).unwrap()
    );
    Image::parse(root, &selection.lock, &modified)
        .unwrap()
        .load(1)
        .unwrap();
    fs::write(&marker, modified).unwrap();
    assert!(check()
        .unwrap_err()
        .to_string()
        .contains("graph does not match signed closure"));
}
