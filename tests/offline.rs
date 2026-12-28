use std::process::{Command, Output};
const INDEX: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/catalog/small.tsv");

fn nit(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_nit"))
        .args(args)
        .env_clear()
        .env("PATH", "")
        .output()
        .unwrap()
}

#[test]
fn search_and_show_for_each_system() {
    for sys in ["aarch64-linux", "x86_64-linux"] {
        let search = nit(&["search", "--index", INDEX, "--system", sys, "grep"]);
        assert!(search.status.success());
        assert_eq!(search.stdout, b"ripgrep\t15.2.0\n");
        let show = nit(&["show", "--system", sys, "--index", INDEX, "ripgrep"]);
        assert!(show.status.success());
        let details = String::from_utf8(show.stdout).unwrap();
        let data = include_str!("../catalog/small.tsv");
        let row = data
            .lines()
            .find(|line| line.starts_with(&format!("{sys}\tripgrep\t")))
            .unwrap();
        let path = row.rsplit_once('\t').unwrap().1;
        assert!(details.contains(&format!("system: {sys}\n")));
        assert!(details.contains(&format!("path: {path}\n")));
        assert!(details.contains("nixpkgs: 1fbe61b5b2777efca71359c92e61e1a638760997\n"));
    }
}

#[test]
fn missing_matches_are_not_invocation_errors() {
    for cmd in ["show", "search"] {
        let q = if cmd == "show" { "grep" } else { "unknown" };
        let out = nit(&[cmd, "--system", "x86_64-linux", "--index", INDEX, q]);
        assert_eq!(out.status.code(), Some(1));
        assert!(out.stdout.is_empty());
    }
}

#[test]
fn refuses_missing_system_wrong_system_and_bad_file() {
    let bad = concat!(env!("CARGO_MANIFEST_DIR"), "/Cargo.toml");
    for out in [
        nit(&["show", "--index", INDEX, "ripgrep"]),
        nit(&["search", "--index", INDEX, "--system", "linux", "ripgrep"]),
        nit(&["search", "--index", INDEX, "--index", INDEX, "ripgrep"]),
        nit(&[
            "show",
            "--index",
            bad,
            "--system",
            "aarch64-linux",
            "ripgrep",
        ]),
    ] {
        assert_eq!(out.status.code(), Some(2));
        assert!(out.stdout.is_empty());
        assert!(!out.stderr.is_empty());
    }
}
