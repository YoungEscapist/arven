//! Exercise cache-status using only the signed narinfo fixtures and private empty caches.
use std::fs;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::atomic::{AtomicUsize, Ordering};

const FIXTURES: &str = "tests/fixtures/ripgrep";
const RG: &str = "/nix/store/y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p-ripgrep-15.2.0";
const GLIBC: &str = "/nix/store/fnbham638axrrfpkmkhrmkhs50d76cyh-glibc-2.44-79";
const LIBGCC: &str = "/nix/store/i2fnvbk2zf0ja5aqqg18gygfkv001y9m-gcc-16.2.0-libgcc";
const UNISTRING: &str = "/nix/store/f2i0dpmh1pbk1mbjn4kbp1ddixm946ma-libunistring-1.4.2";
const HELLO: &str = "/nix/store/s8pga4pj15p7yhx2ksgcy12rif9xqbrc-hello-2.12.3";
const LIBGCC_ARCHIVE: &str =
    "archives/nar/1qp62adnjfrnimm7m8qxv40qip8v5zhmaf9dvmcp0smj8zwn07f4.nar.zst";

struct Cache(PathBuf);

impl Cache {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let path = std::env::temp_dir().join(format!(
            "nit-cache-status-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        for dir in ["one", "two", "three", "four", "five", "archives/nar"] {
            fs::create_dir_all(path.join(dir)).unwrap();
        }
        Self(path)
    }

    fn import(&self, dirs: &[&str]) {
        let mut records: Vec<_> = fs::read_dir(FIXTURES)
            .unwrap()
            .map(|entry| entry.unwrap().file_name())
            .collect();
        records.sort();
        for (i, name) in records.iter().enumerate() {
            let dest = self.0.join(dirs[i % dirs.len()]).join(name);
            fs::copy(Path::new(FIXTURES).join(name), dest).unwrap();
        }
    }

    fn record(&self, dir: &str, path: &str) -> PathBuf {
        let (hash, _) = path
            .strip_prefix("/nix/store/")
            .unwrap()
            .split_once('-')
            .unwrap();
        self.0.join(dir).join(format!("{hash}.narinfo"))
    }

    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_nit"))
            .current_dir(&self.0)
            .env_clear()
            .env("PATH", "")
            .arg("cache-status")
            .args(args)
            .output()
            .unwrap()
    }

    fn status(&self, dirs: &[&str], paths: &[&str]) -> Output {
        self.query(dirs, paths, false)
    }

    fn total(&self, dirs: &[&str], paths: &[&str]) -> Output {
        self.query(dirs, paths, true)
    }

    fn needed(&self, dirs: &[&str], paths: &[&str]) -> Output {
        let mut args = vec!["--needed"];
        for dir in dirs {
            args.extend(["--metadata", *dir]);
        }
        args.extend_from_slice(paths);
        self.run(&args)
    }

    fn query(&self, dirs: &[&str], paths: &[&str], total: bool) -> Output {
        let mut args = Vec::new();
        if total {
            args.push("--total");
        }
        for dir in dirs {
            args.extend(["--metadata", *dir]);
        }
        args.extend(["--archives", "archives"]);
        args.extend_from_slice(paths);
        self.run(&args)
    }
}

impl Drop for Cache {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn missing(out: Output, expected: &str) {
    assert_eq!(out.status.code(), Some(1), "{out:?}");
    assert_eq!(out.stdout, expected.as_bytes(), "{out:?}");
}

fn rejected(out: Output) {
    assert_eq!(out.status.code(), Some(2), "{out:?}");
    assert!(out.stdout.is_empty(), "{out:?}");
}

#[test]
fn shared_and_self_references_count_once_per_root_in_argument_order() {
    let cache = Cache::new();
    let dirs = ["one", "two", "three", "four"];
    cache.import(&dirs);
    // glibc is reachable from three parents in RG's graph. glibc and
    // libunistring also reference themselves. The totals are signed NarSize.
    missing(
        cache.status(&dirs, &[RG, HELLO, UNISTRING, GLIBC, LIBGCC]),
        &format!(
            "{RG}\tmissing-archive\t8\t58415784\n\
             {HELLO}\tmissing-metadata\t-\t-\n\
             {UNISTRING}\tmissing-archive\t1\t2083096\n\
             {GLIBC}\tmissing-archive\t4\t38235888\n\
             {LIBGCC}\tmissing-archive\t1\t202344\n"
        ),
    );
    assert_eq!(
        fs::read_dir(cache.0.join("archives/nar")).unwrap().count(),
        0
    );
}

const UNKNOWN_TOTAL: &str = "total\tmissing-metadata\t-\t-\t-\t-\t-\t-\n";

#[test]
fn total_counts_the_union_once_and_ignores_unrelated_records() {
    let cache = Cache::new();
    let dirs = ["one", "two", "three", "four"];
    cache.import(&dirs);
    for roots in [[RG, GLIBC, LIBGCC], [LIBGCC, RG, GLIBC]] {
        missing(
            cache.total(&dirs, &roots),
            "total\tmissing-archive\t8\t58415784\t8\t13862898\t8\t13862898\n",
        );
    }
    // glibc includes libunistring and xgcc-libgcc. The separate gcc-libgcc
    // output contributes exactly one more archive and one more store path.
    missing(
        cache.total(&dirs, &[GLIBC, UNISTRING, LIBGCC]),
        "total\tmissing-archive\t5\t38438232\t5\t9123831\t5\t9123831\n",
    );
    assert_eq!(
        fs::read_dir(cache.0.join("archives/nar")).unwrap().count(),
        0
    );
}

#[test]
fn total_with_incomplete_metadata_never_reports_partial_sizes() {
    let cache = Cache::new();
    missing(cache.total(&["one"], &[RG]), UNKNOWN_TOTAL);
    cache.import(&["one"]);
    missing(cache.total(&["one"], &[RG, HELLO]), UNKNOWN_TOTAL);
    fs::remove_file(cache.record("one", UNISTRING)).unwrap();
    missing(cache.total(&["one"], &[LIBGCC, RG]), UNKNOWN_TOTAL);
    missing(
        cache.total(&["one"], &[LIBGCC]),
        "total\tmissing-archive\t1\t202344\t1\t95678\t1\t95678\n",
    );
}

#[test]
fn total_requires_a_single_leading_flag_and_one_to_128_distinct_roots() {
    let cache = Cache::new();
    for args in [
        &[
            "--total",
            "--total",
            "--metadata",
            "one",
            "--archives",
            "archives",
            RG,
        ][..],
        &["--metadata", "one", "--total", "--archives", "archives", RG],
        &["--metadata", "one", "--archives", "archives", "--total", RG],
        &["--metadata", "one", "--archives", "archives", RG, "--total"],
        &["--total", "--metadata", "one", RG],
    ] {
        rejected(cache.run(args));
    }
    rejected(cache.total(&[], &[RG]));
    rejected(cache.total(&["one", "one"], &[RG]));
    rejected(cache.total(&["one"], &[]));
    rejected(cache.total(&["one"], &[RG, LIBGCC, RG]));
    rejected(cache.total(&["one"], &[RG, "invalid"]));
    let names: Vec<_> = (0..129)
        .map(|id| format!("/nix/store/{id:032}-test"))
        .collect();
    let roots: Vec<_> = names.iter().map(String::as_str).collect();
    missing(cache.total(&["one"], &roots[..128]), UNKNOWN_TOTAL);
    rejected(cache.total(&["one"], &roots));
}

#[test]
fn a_missing_transitive_record_invalidates_only_dependent_totals() {
    let cache = Cache::new();
    cache.import(&["one"]);
    fs::remove_file(cache.record("one", UNISTRING)).unwrap();
    missing(
        cache.status(&["one"], &[GLIBC, LIBGCC, RG]),
        &format!(
            "{GLIBC}\tmissing-metadata\t-\t-\n\
             {LIBGCC}\tmissing-archive\t1\t202344\n\
             {RG}\tmissing-metadata\t-\t-\n"
        ),
    );
}

#[test]
fn duplicate_metadata_is_an_error_even_when_identical() {
    let cache = Cache::new();
    cache.import(&["one"]);
    fs::copy(cache.record("one", GLIBC), cache.record("two", GLIBC)).unwrap();
    for dirs in [["one", "two"], ["two", "one"]] {
        rejected(cache.status(&dirs, &[HELLO, LIBGCC, RG]));
        rejected(cache.total(&dirs, &[HELLO, LIBGCC, RG]));
    }
}

#[test]
fn bad_transitive_metadata_suppresses_preceding_results() {
    let cache = Cache::new();
    cache.import(&["one"]);
    let record = cache.record("one", GLIBC);
    let valid = fs::read_to_string(&record).unwrap();
    let forged = valid.replace("NarSize: 35578200", "NarSize: 35578208");
    assert_ne!(valid, forged);
    let reject = || rejected(cache.status(&["one"], &[HELLO, LIBGCC, RG]));
    fs::write(&record, forged).unwrap();
    reject();
    fs::write(&record, "not narinfo\n").unwrap();
    reject();
    fs::copy(cache.record("one", LIBGCC), &record).unwrap();
    reject();
    fs::remove_file(&record).unwrap();
    symlink("missing.narinfo", &record).unwrap();
    reject();
}

#[test]
fn invalid_archives_are_errors_even_when_other_archives_are_missing() {
    let cache = Cache::new();
    cache.import(&["one"]);
    let archive = cache.0.join(LIBGCC_ARCHIVE);
    // Matching FileSize alone is insufficient. None of the other NARs exist.
    fs::write(&archive, vec![0u8; 95678]).unwrap();
    rejected(cache.status(&["one"], &[HELLO, GLIBC, RG]));
    rejected(cache.total(&["one"], &[HELLO, GLIBC, RG]));
    rejected(cache.status(&["one"], &[GLIBC, LIBGCC]));
    fs::remove_file(&archive).unwrap();
    symlink("missing.nar.zst", &archive).unwrap();
    rejected(cache.status(&["one"], &[HELLO, LIBGCC]));
}

#[test]
fn validate_options_and_all_store_roots_before_reporting() {
    let cache = Cache::new();
    for args in [
        &[][..],
        &["--archives", "archives", RG],
        &["--metadata", "one", RG],
        &["--metadata", "one", "--archives", "archives"],
        &[
            "--metadata",
            "one",
            "--archives",
            "archives",
            "--archives",
            "two",
            RG,
        ],
        &["--metadata", "", "--archives", "archives", RG],
        &["--metadata", "one", "--archives", "", RG],
        &[
            "--metadata",
            "one",
            "--unknown",
            "two",
            "--archives",
            "archives",
            RG,
        ],
    ] {
        rejected(cache.run(args));
    }
    rejected(cache.status(&["one", "one"], &[RG]));
    rejected(cache.status(&["one", "two", "three", "four", "five"], &[RG]));
    rejected(cache.status(&["one"], &[RG, HELLO, RG]));
    for bad in [
        "",
        "rg",
        "/nix/store/short-name",
        "/nix/store/00000000000000000000000000000000-a/b",
        "/nix/store/eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee-bad",
    ] {
        rejected(cache.status(&["one"], &[RG, bad]));
    }
    let names: Vec<_> = (0..33)
        .map(|id| format!("/nix/store/{id:032}-test"))
        .collect();
    let roots: Vec<_> = names.iter().map(String::as_str).collect();
    let output: String = roots[..32]
        .iter()
        .map(|root| format!("{root}\tmissing-metadata\t-\t-\n"))
        .collect();
    missing(cache.status(&["one"], &roots[..32]), &output);
    rejected(cache.status(&["one"], &roots));
}

#[test]
fn absent_cache_directories_are_reported_without_creating_them() {
    let cache = Cache::new();
    cache.import(&["one"]);
    let run = |metadata: &str| cache.run(&["--metadata", metadata, "--archives", "not-cached", RG]);
    missing(
        run("not-indexed"),
        &format!("{RG}\tmissing-metadata\t-\t-\n"),
    );
    missing(run("one"), &format!("{RG}\tmissing-archive\t8\t58415784\n"));
    missing(
        cache.status(&["not-indexed", "one"], &[LIBGCC]),
        &format!("{LIBGCC}\tmissing-archive\t1\t202344\n"),
    );
    for absent in ["not-indexed", "not-cached"] {
        assert_eq!(
            cache.0.join(absent).symlink_metadata().unwrap_err().kind(),
            std::io::ErrorKind::NotFound,
        );
    }
}

#[test]
#[ignore = "requires the local x86_64 ripgrep archives in target/archives"]
fn real_closure_is_streamed_and_corruption_of_a_shared_nar_aborts() {
    let cache = Cache::new();
    cache.import(&["one"]);
    for item in fs::read_dir(FIXTURES).unwrap() {
        let data = fs::read_to_string(item.unwrap().path()).unwrap();
        let name = data.lines().find_map(|s| s.strip_prefix("URL: ")).unwrap();
        fs::copy(
            Path::new("target/archives").join(name),
            cache.0.join("archives").join(name),
        )
        .unwrap();
    }
    let out = cache.status(&["one"], &[LIBGCC, RG, GLIBC]);
    assert!(out.status.success(), "{out:?}");
    assert!(out.stderr.is_empty());
    assert_eq!(
        out.stdout,
        format!(
            "{LIBGCC}\tverified\t1\t202344\n\
             {RG}\tverified\t8\t58415784\n\
             {GLIBC}\tverified\t4\t38235888\n"
        )
        .as_bytes()
    );
    let total = cache.total(&["one"], &[LIBGCC, RG, GLIBC]);
    assert!(total.status.success(), "{total:?}");
    assert!(total.stderr.is_empty());
    assert_eq!(
        total.stdout,
        b"total\tverified\t8\t58415784\t8\t13862898\t0\t0\n"
    );
    let archive = cache.0.join(LIBGCC_ARCHIVE);
    let mut broken = fs::read(&archive).unwrap();
    *broken.last_mut().unwrap() ^= 1;
    fs::write(&archive, broken).unwrap();
    rejected(cache.status(&["one"], &[UNISTRING, RG, GLIBC]));
    rejected(cache.total(&["one"], &[HELLO, RG, GLIBC]));
    fs::remove_file(archive).unwrap();
    missing(
        cache.total(&["one"], &[UNISTRING, RG, LIBGCC]),
        "total\tmissing-archive\t8\t58415784\t8\t13862898\t1\t95678\n",
    );
    missing(
        cache.status(&["one"], &[UNISTRING, RG]),
        &format!("{UNISTRING}\tverified\t1\t2083096\n{RG}\tmissing-archive\t8\t58415784\n"),
    );
}

#[test]
fn invalid_cache_directories_are_not_misses() {
    let cache = Cache::new();
    cache.import(&["one"]);
    fs::write(cache.0.join("file"), b"").unwrap();
    symlink("one", cache.0.join("linked-metadata")).unwrap();
    symlink("archives", cache.0.join("linked-archives")).unwrap();
    for dir in ["file", "linked-metadata"] {
        rejected(cache.status(&[dir], &[RG]));
    }
    for dir in ["file", "linked-archives"] {
        rejected(cache.run(&["--metadata", "one", "--archives", dir, RG]));
    }
}

fn frontier(out: Output, expected: &str) {
    assert_eq!(out.status.code(), Some(0), "{out:?}");
    assert!(out.stderr.is_empty(), "{out:?}");
    assert_eq!(out.stdout, expected.as_bytes(), "{out:?}");
}

#[test]
fn needed_only_expands_verified_edges_and_never_uses_archives() {
    let cache = Cache::new();
    let dirs = ["one", "two", "three", "four"];
    let root = cache.record("one", RG);
    fs::remove_dir_all(cache.0.join("archives")).unwrap();
    frontier(
        cache.needed(&["absent"], &[RG]),
        "y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p.narinfo\n",
    );
    fs::copy(Path::new(FIXTURES).join(root.file_name().unwrap()), &root).unwrap();
    frontier(
        cache.needed(&dirs, &[RG]),
        "3r57nrabqka34f0rscv7i167sivz3fly.narinfo\n\
         64hlzai4rmv2kp593yfcl6syxw87a6vw.narinfo\n\
         fnbham638axrrfpkmkhrmkhs50d76cyh.narinfo\n",
    );
    fs::remove_file(root).unwrap();
    cache.import(&dirs);
    frontier(cache.needed(&dirs, &[RG, GLIBC, UNISTRING]), "");
    assert!(!cache.0.join("absent").exists());
    assert!(!cache.0.join("archives").exists());
    let count: usize = dirs
        .iter()
        .map(|dir| fs::read_dir(cache.0.join(dir)).unwrap().count())
        .sum();
    assert_eq!(count, 8);
}

#[test]
fn needed_reports_shared_dependencies_once_and_in_filename_order() {
    let cache = Cache::new();
    cache.import(&["one"]);
    let glibc = cache.record("one", GLIBC);
    fs::remove_file(&glibc).unwrap();
    fs::remove_file(cache.record("one", UNISTRING)).unwrap();
    // Three parents refer to glibc. Until its signed record is available
    // there is no verified path to libunistring from these roots.
    for roots in [[RG, HELLO], [HELLO, RG]] {
        frontier(
            cache.needed(&["one"], &roots),
            "fnbham638axrrfpkmkhrmkhs50d76cyh.narinfo\n\
             s8pga4pj15p7yhx2ksgcy12rif9xqbrc.narinfo\n",
        );
    }
    fs::copy(Path::new(FIXTURES).join(glibc.file_name().unwrap()), &glibc).unwrap();
    frontier(
        cache.needed(&["one"], &[HELLO, RG, GLIBC, UNISTRING]),
        "f2i0dpmh1pbk1mbjn4kbp1ddixm946ma.narinfo\n\
         s8pga4pj15p7yhx2ksgcy12rif9xqbrc.narinfo\n",
    );
}

#[test]
fn needed_checks_every_reachable_record_before_printing() {
    let cache = Cache::new();
    cache.import(&["one"]);
    let glibc = cache.record("one", GLIBC);
    let other = cache.record("two", GLIBC);
    let query = || cache.needed(&["one", "two"], &[HELLO, RG]);
    fs::copy(&glibc, &other).unwrap();
    rejected(query());
    fs::remove_file(other).unwrap();
    let valid = fs::read_to_string(&glibc).unwrap();
    let forged = valid.replace("NarSize: 35578200", "NarSize: 35578208");
    assert_ne!(valid, forged);
    fs::write(&glibc, forged).unwrap();
    rejected(query());
    // Unrelated records do not affect a smaller query.
    frontier(cache.needed(&["one"], &[LIBGCC]), "");
    fs::remove_file(&glibc).unwrap();
    symlink("missing.narinfo", glibc).unwrap();
    rejected(query());
}

#[test]
fn needed_requires_metadata_only_and_validates_the_whole_request() {
    let cache = Cache::new();
    for args in [
        &["--needed", "--total", "--metadata", "one", RG][..],
        &["--total", "--needed", "--metadata", "one", RG],
        &["--needed", "--needed", "--metadata", "one", RG],
        &[
            "--needed",
            "--metadata",
            "one",
            "--archives",
            "archives",
            RG,
        ],
        &["--needed", "--metadata", "one", "--unknown", "two", RG],
        &["--metadata", "one", "--needed", RG],
        &["--metadata", "one", RG, "--needed"],
        &["--needed", "--metadata", "", RG],
    ] {
        rejected(cache.run(args));
    }
    rejected(cache.needed(&[], &[RG]));
    rejected(cache.needed(&["one", "one"], &[RG]));
    rejected(cache.needed(&["one", "two", "three", "four", "five"], &[RG]));
    rejected(cache.needed(&["one"], &[]));
    rejected(cache.needed(&["one"], &[HELLO, RG, HELLO]));
    rejected(cache.needed(&["one"], &[HELLO, "invalid"]));
    symlink("one", cache.0.join("linked-metadata")).unwrap();
    rejected(cache.needed(&["linked-metadata"], &[RG]));
    let names: Vec<_> = (0..129)
        .map(|id| format!("/nix/store/{id:032}-test"))
        .collect();
    let roots: Vec<_> = names.iter().map(String::as_str).collect();
    let expected: String = (0..128).map(|id| format!("{id:032}.narinfo\n")).collect();
    frontier(cache.needed(&["one"], &roots[..128]), &expected);
    rejected(cache.needed(&["one"], &roots));
}
