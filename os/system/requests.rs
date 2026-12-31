//! Queue names for a future user image. Candidates are never treated as signed outputs.
use super::{nit, nith, require, Draft, ENTRY};
use std::collections::BTreeSet;
use std::io;
use std::path::Path;

pub(super) fn enabled() -> bool {
    Path::new("/etc/nit/nixpkgs.names").is_file()
}

pub(super) fn help() {
    if enabled() {
        reportln!("nixith request NAME...  Add missing Nixpkgs candidates for a future image");
        reportln!("nixith forget NAME...   Drop requested names missing from this image");
        reportln!("nixith requests         Show names missing from this image");
    }
}

fn available() -> io::Result<BTreeSet<String>> {
    let output = nit(&["available"])?;
    let mut result = BTreeSet::new();
    for row in output.lines() {
        let (name, state) = row
            .split_once('\t')
            .ok_or_else(|| io::Error::other("invalid nit available output"))?;
        require(
            matches!(state, "installed" | "available") && result.insert(name.to_string()),
            "inconsistent program availability",
        )?;
    }
    require(
        result.contains("hello") && result.contains("ripgrep"),
        "missing boot programs",
    )?;
    Ok(result)
}

// The builder always includes this fixed pool, even when a personal
// declaration omits some optional tools. Count it once at the same limit.
const BASE: [&str; 5] = ["fd", "hello", "jq", "ripgrep", "tree"];

fn missing_names(
    output: &str,
    current: &BTreeSet<String>,
    validate: bool,
) -> io::Result<Vec<String>> {
    let mut missing = Vec::new();
    let mut required = BTreeSet::new();
    let mut pool = BTreeSet::from(BASE);
    let mut last = "";
    for row in output.lines() {
        let (name, role) = row
            .split_once('\t')
            .ok_or_else(|| io::Error::other("invalid nith requests output"))?;
        require(
            name > last && matches!(role, "required" | "optional"),
            "unexpected Nith package declaration",
        )?;
        last = name;
        pool.insert(name);
        if role == "required" {
            required.insert(name);
        }
        if !current.contains(name) {
            missing.push(name.to_string());
        }
    }
    require(!required.is_empty(), "missing required packages")?;
    if validate {
        require(
            required.contains("hello") && required.contains("ripgrep"),
            "the boot profile requires hello and ripgrep",
        )?;
        require(
            pool.len() <= 128,
            "at most 128 names including the five base programs",
        )?;
        require(
            !pool.contains("busybox"),
            "busybox belongs to the boot image",
        )?;
    }
    Ok(missing)
}

fn selected(draft: &Draft, current: &BTreeSet<String>, validate: bool) -> io::Result<Vec<String>> {
    let names = nith(&["requests", "--user", "--roles", &draft.path(ENTRY)])?;
    missing_names(&names, current, validate)
}

fn exact(output: &str, names: &[String], target: &str) -> bool {
    output.lines().eq(names
        .iter()
        .map(|name| format!("{name}\t{target}\tcandidate")))
}

fn check_candidates(names: &[String]) -> io::Result<()> {
    // One verified snapshot scan per architecture, even at the 128-name limit.
    for target in ["x86_64-linux", "aarch64-linux"] {
        let mut query = vec!["discover", "--system", target, "--exact"];
        query.extend(names.iter().map(String::as_str));
        let result = nit(&query)?;
        require(
            exact(&result, names, target),
            &format!("unexpected pinned Nixpkgs candidates for {target}"),
        )?;
    }
    Ok(())
}

pub(super) fn edit(draft: &Draft, args: &[String]) -> io::Result<Vec<String>> {
    let action = args[0].as_str();
    let remote = matches!(action, "request" | "forget");
    if !enabled() {
        require(!remote, "this profile needs a build with --nixpkgs")?;
        return Ok(Vec::new());
    }
    let current = available()?;
    for name in &args[1..] {
        if remote {
            require(
                !current.contains(name),
                &format!("{name} is already in this image. Use nixith add or nixith remove."),
            )?;
        } else {
            require(
                current.contains(name),
                &format!("{name} is missing from this image. Use nixith request or nixith forget."),
            )?;
        }
    }
    // Allow incomplete, manually edited drafts to be repaired one name at a time.
    let missing = selected(draft, &current, action != "forget")?;
    if action == "request" {
        check_candidates(&args[1..])?;
    }
    // Only the host can resolve missing programs and validate both native service graphs.
    Ok(missing)
}

pub(super) fn report(missing: &[String]) {
    reportln!("Missing from this image: {}", missing.join(", "));
    reportln!("Candidates only. The host must check availability on both architectures.");
    if Path::new("/etc/nixith/home.seed").is_file() {
        reportln!("Use home save, then off. On the host, build a profile from this --home.");
    } else {
        reportln!("Temporary session. Use --home on the next boot to keep your requests.");
    }
}

pub(super) fn explain(draft: &Draft) -> io::Result<()> {
    let missing = selected(draft, &available()?, false)?;
    if !missing.is_empty() {
        report(&missing);
    }
    Ok(())
}

pub(super) fn show(draft: &Draft) -> io::Result<()> {
    require(enabled(), "this profile needs a build with --nixpkgs")?;
    let missing = selected(draft, &available()?, false)?;
    if missing.is_empty() {
        reportln!("No missing package names.");
    } else {
        report(&missing);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pool_counts_implicit_base_and_optional_names() {
        let current = BTreeSet::from(BASE.map(String::from));
        let mut rows = String::from("fd\toptional\nhello\trequired\nripgrep\trequired\n");
        for i in 0..123 {
            rows.push_str(&format!("t{i:03}\toptional\n"));
        }
        assert_eq!(missing_names(&rows, &current, true).unwrap().len(), 123);
        rows.push_str("z\trequired\n");
        assert!(missing_names(&rows, &current, true).is_err());
        assert_eq!(missing_names(&rows, &current, false).unwrap().len(), 124);
    }

    #[test]
    fn incomplete_edits_preserve_boot_programs_and_refuse_bad_roles() {
        let current = BTreeSet::from(BASE.map(String::from));
        let base = "hello\trequired\nripgrep\trequired\n";
        for bad in [
            base.replace("hello\trequired", "hello\toptional"),
            base.replace("ripgrep\trequired", "ripgrep\tunknown"),
            format!("busybox\trequired\n{base}"),
            format!("{base}{base}"),
        ] {
            assert!(missing_names(&bad, &current, true).is_err());
        }
        assert_eq!(
            missing_names(&format!("file\toptional\n{base}"), &current, true).unwrap(),
            ["file"]
        );
    }

    #[test]
    fn exact_names_need_the_requested_case_order_and_target() {
        let target = "x86_64-linux";
        let names = ["which".to_string(), "file".to_string()];
        let rows = "which\tx86_64-linux\tcandidate\nfile\tx86_64-linux\tcandidate\n";
        assert!(exact(rows, &names, target));
        assert!(!exact(rows, &names, "aarch64-linux"));
        assert!(!exact(rows, &names[..1], target));
        assert!(!exact(rows.lines().next().unwrap(), &names, target));
        for bad in [
            rows.replace("file", "File"),
            rows.replace("file", "filezilla"),
            rows.replace("candidate", "installed"),
            rows.replace("file", "which"),
        ] {
            assert!(!exact(&bad, &names, target));
        }
        let mut reversed = names;
        reversed.reverse();
        assert!(!exact(rows, &reversed, target));
    }
}
