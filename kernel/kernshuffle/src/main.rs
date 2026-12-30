use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::error::Error;
use std::fmt::Write as _;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};

mod assessment;

type Result<T> = std::result::Result<T, Box<dyn Error>>;

const LINKER_SCRIPT: &str = "arch/x86/kernel/vmlinux.lds";
const IMAGE: &str = "arch/x86/boot/bzImage";
const SECTIONS: [(&str, &str, assessment::Region); 4] = [
    (".text", "*(.text ", assessment::Region::Text),
    (
        ".rodata",
        "*(.rodata) *(.rodata.*)",
        assessment::Region::Rodata,
    ),
    (".data", "*(.data .data.[", assessment::Region::Data),
    (".bss", "*(.bss .bss.[", assessment::Region::Bss),
];

fn enabled(config: &str, name: &str) -> bool {
    config
        .lines()
        .any(|line| line.strip_suffix("=y") == Some(name))
}

fn archive_members(list: &str) -> Result<Vec<&str>> {
    let mut seen = BTreeSet::new();
    let mut members = Vec::new();
    for path in list.lines() {
        if !path.ends_with(".o")
            || path.split('/').any(|part| {
                part.is_empty()
                    || part == "."
                    || part == ".."
                    || !part
                        .bytes()
                        .all(|byte| byte.is_ascii_alphanumeric() || b"_.+-".contains(&byte))
            })
            || !seen.insert(path)
        {
            return Err(format!("unsupported vmlinux.a member: {path:?}").into());
        }
        members.push(path);
    }
    if members.len() < 2 {
        return Err("vmlinux.a must contain at least two objects".into());
    }
    Ok(members)
}

fn shuffle<T>(values: &mut [T], random: &mut impl Read) -> Result<()> {
    for index in (1..values.len()).rev() {
        let bound = index as u64 + 1;
        let threshold = bound.wrapping_neg() % bound;
        let offset = loop {
            let mut bytes = [0; 8];
            random.read_exact(&mut bytes)?;
            let draw = u64::from_ne_bytes(bytes);
            if draw >= threshold {
                break (draw % bound) as usize;
            }
        };
        values.swap(index, offset);
    }
    Ok(())
}

fn selectors(members: &[&str], section: &str) -> String {
    let mut output = String::new();
    for path in members {
        writeln!(output, "vmlinux.a:{path}({section})").expect("writing to String");
    }
    output
}

fn rewrite_script(original: &str, orders: &[String; SECTIONS.len()]) -> Result<String> {
    let mut script = original.to_owned();
    for ((section, anchor, _), order) in SECTIONS.into_iter().zip(orders) {
        let mut slots = script.match_indices(anchor).filter(|(offset, matched)| {
            section != ".text"
                || script[offset + matched.len()..]
                    .split_once(')')
                    .is_some_and(|(sections, _)| {
                        sections.ends_with(" .text.fixup") && !sections.contains('(')
                    })
        });
        let (Some((slot, _)), None) = (slots.next(), slots.next()) else {
            return Err(format!(
                "unsupported x86 linker script: expected exactly one ordinary {section} slot"
            )
            .into());
        };
        script.insert_str(slot, order);
    }
    Ok(script)
}

fn symbols<'map>(map: &'map str, kinds: &[&str]) -> BTreeMap<&'map str, Option<u64>> {
    let mut symbols = BTreeMap::new();
    for line in map.lines() {
        let mut fields = line.split_whitespace();
        if let (Some(address), Some(symbol_kind), Some(name)) =
            (fields.next(), fields.next(), fields.next())
        {
            if !kinds.is_empty() && !kinds.contains(&symbol_kind) {
                continue;
            }
            if let Ok(address) = u64::from_str_radix(address, 16) {
                symbols
                    .entry(name)
                    .and_modify(|value| *value = None)
                    .or_insert(Some(address));
            }
        }
    }
    symbols
}

fn layout_changed(before: BTreeMap<&str, u64>, after: BTreeMap<&str, u64>) -> bool {
    let mut pairs: Vec<_> = after
        .into_iter()
        .filter_map(|(name, after)| Some((after, *before.get(name)?)))
        .collect();
    pairs.sort_unstable();
    let mut previous = None;
    let mut max_before = 0;
    let mut group_max = 0;
    for (after, before) in pairs {
        if previous != Some(after) {
            max_before = max_before.max(group_max);
            previous = Some(after);
        }
        if before < max_before {
            return true;
        }
        group_max = group_max.max(before);
    }
    false
}

fn initcalls(map: &str) -> impl Iterator<Item = &str> {
    map.lines()
        .filter_map(|line| line.split_whitespace().nth(2))
        .filter(|name| name.starts_with("__initcall__"))
}

fn run(make: &mut Command, target: &str, flags: &[&str]) -> Result<()> {
    let status = make.args(flags).arg(target).status()?;
    if !status.success() {
        return Err(format!("Kbuild target {target} failed: {status}").into());
    }
    Ok(())
}

fn make(source: &Path, work: &Path) -> Command {
    let mut make = Command::new("make");
    make.arg("-C")
        .arg(work)
        .arg("-f")
        .arg(source.join("Makefile"));
    for key in [
        "KBUILD_OUTPUT",
        "KCONFIG_ALLCONFIG",
        "KBUILD_EXTMOD",
        "KBUILD_EXTMOD_OUTPUT",
        "MAKEFLAGS",
        "MAKEOVERRIDES",
        "MFLAGS",
        "GNUMAKEFLAGS",
    ] {
        make.env_remove(key);
    }
    make.stdin(Stdio::null());
    make.args(["--no-print-directory", "ARCH=x86", "may-sync-config="]);
    make
}

fn remove_if_present(path: &Path) -> io::Result<()> {
    match fs::remove_file(path) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
        result => result,
    }
}

fn verify_inputs(source: &Path, work: &Path) -> Result<()> {
    let makefile = fs::read_to_string(source.join("Makefile"))?;
    for (key, value) in [
        ("VERSION", "7"),
        ("PATCHLEVEL", "4"),
        ("SUBLEVEL", "0"),
        ("EXTRAVERSION", ""),
    ] {
        let line = makefile
            .lines()
            .find(|line| line.starts_with(&format!("{key} =")));
        if line.and_then(|s| s.split_once('=')).map(|(_, v)| v.trim()) != Some(value) {
            return Err("expected Linux 7.4.0 sources".into());
        }
    }
    if fs::read_to_string(work.join("include/config/kernel.release"))? != "7.4.0\n" {
        return Err("expected a Linux 7.4.0 Kbuild tree".into());
    }
    let marker = work.join(".nixith-relink");
    if !fs::symlink_metadata(&marker)?.is_file()
        || fs::read_to_string(&marker)? != "nixith-workstation-7.4.0\n"
    {
        return Err("use the disposable NixithOS relink tree".into());
    }
    Ok(())
}

fn verify_layout(before: &str, after: &str) -> Result<()> {
    if initcalls(before).next().is_none() {
        return Err("cannot verify an empty initcall list".into());
    }
    if !initcalls(before).eq(initcalls(after)) {
        return Err("initcall order changed; refusing to build an image".into());
    }
    for (section, _, region) in SECTIONS {
        if !layout_changed(
            assessment::offsets(before, region)?,
            assessment::offsets(after, region)?,
        ) {
            return Err(format!(
                "kernel {section} order did not change; refusing to build an image"
            )
            .into());
        }
    }
    Ok(())
}

fn relink(source: &Path, work: &Path) -> Result<()> {
    if source == work {
        return Err("relink requires a separate, disposable Kbuild output directory".into());
    }
    verify_inputs(source, work)?;
    let config = fs::read_to_string(work.join("include/config/auto.conf"))?;
    for option in [
        "CONFIG_X86_64",
        "CONFIG_CC_IS_GCC",
        "CONFIG_LD_IS_BFD",
        "CONFIG_RELOCATABLE",
        "CONFIG_RANDOMIZE_BASE",
        "CONFIG_EFI_STUB",
    ] {
        if !enabled(&config, option) {
            return Err(format!("relink requires {option}=y").into());
        }
    }
    if ["CONFIG_LTO_CLANG", "CONFIG_KLP_BUILD", "CONFIG_LIVEPATCH"]
        .iter()
        .any(|option| enabled(&config, option))
    {
        return Err("LTO and livepatch build configurations are not supported".into());
    }
    let ibt = enabled(&config, "CONFIG_X86_KERNEL_IBT");
    let mut archive = File::open(work.join("vmlinux.a"))?;
    let mut magic = [0; 8];
    archive.read_exact(&mut magic)?;
    if &magic != b"!<thin>\n" {
        return Err("expected a thin Kbuild vmlinux.a archive".into());
    }
    let list = Command::new("ar")
        .args(["t", "vmlinux.a"])
        .current_dir(work)
        .output()?;
    if !list.status.success() {
        return Err(format!(
            "ar could not list vmlinux.a: {}",
            String::from_utf8_lossy(&list.stderr)
        )
        .into());
    }
    let list = String::from_utf8(list.stdout)?;
    let mut members = archive_members(&list)?;
    let before = fs::read_to_string(work.join("System.map"))?;
    // Consume this copy before touching any linker input. A failed tree cannot be reused.
    fs::remove_file(work.join(".nixith-relink"))?;
    let mut random = BufReader::new(File::open("/dev/urandom")?);
    let mut orders = [const { String::new() }; SECTIONS.len()];
    for ((section, _, _), order) in SECTIONS.into_iter().zip(&mut orders) {
        shuffle(&mut members, &mut random)?;
        *order = selectors(&members, section);
    }
    let mut options = vec![
        "--assume-old=vmlinux.a",
        "--assume-old=modpost",
        "--assume-old=arch/x86/kernel/vmlinux.lds",
    ];
    if ibt {
        let mut order = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(work.join(".kernshuffle.lds"))?;
        for ((section, _, _), selectors) in SECTIONS.into_iter().zip(&orders) {
            write!(order, "{section} : {{\n{selectors}}}\n")?;
        }
        options.push(
            "vmlinux-o-ld-args-y=-Map=vmlinux.o.map --section-ordering-file=.kernshuffle.lds",
        );
        options.extend(["--assume-old=arch/x86/lib/lib.a", "--assume-old=lib/lib.a"]);
    } else {
        let path = work.join(LINKER_SCRIPT);
        let script = rewrite_script(&fs::read_to_string(&path)?, &orders)?;
        fs::write(path, script)?;
        options.push("--assume-old=vmlinux.o");
    }
    remove_if_present(&work.join("vmlinux.unstripped"))?;
    run(&mut make(source, work), "vmlinux", &options)?;
    let after = fs::read_to_string(work.join("System.map"))?;
    verify_layout(&before, &after)?;
    remove_if_present(&work.join(IMAGE))?;
    run(
        &mut make(source, work),
        "bzImage",
        &["--assume-old=vmlinux", "--assume-old=vmlinux.unstripped"],
    )?;
    println!(
        "KernShuffle: verified changed .text, .rodata, .data and .bss order in {}",
        work.join(IMAGE).display()
    );
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<_> = env::args().skip(1).collect();
    let result = match args.as_slice() {
        [command, source, work] if command == "relink" => {
            let source = PathBuf::from(source).canonicalize();
            let work = PathBuf::from(work).canonicalize();
            source.and_then(|source| work.map(|work| (source, work))).map_err(Into::into)
                .and_then(|(source, work)| relink(&source, &work))
        }
        [command, reference, candidate] if command == "verify-layout" => {
            assessment::read_map(Path::new(reference)).and_then(|before| {
                let after = assessment::read_map(Path::new(candidate))?;
                verify_layout(&before, &after)?;
                println!("Verified all four regions and {} ordered initcalls", initcalls(&before).count());
                Ok(())
            })
        }
        [command, reference, candidate] if command == "assess-layout" => {
            assessment::report(Path::new(reference), Path::new(candidate), assessment::Region::Text)
        }
        [command, area, reference, candidate] if command == "assess-layout" => {
            assessment::Region::from_flag(area)
                .and_then(|region| assessment::report(Path::new(reference), Path::new(candidate), region))
        }
        _ => Err("usage: kernshuffle relink SOURCE DISPOSABLE_BUILD_DIR\n       kernshuffle verify-layout REFERENCE_SYSTEM_MAP CANDIDATE_SYSTEM_MAP\n       kernshuffle assess-layout [--data|--rodata|--bss] REFERENCE_SYSTEM_MAP CANDIDATE_SYSTEM_MAP".into()),
    };
    if let Err(error) = result {
        eprintln!("KernShuffle: {error}");
        ExitCode::FAILURE
    } else {
        ExitCode::SUCCESS
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn short_random_input_is_an_error() {
        let mut members = [1, 2, 3];
        assert!(shuffle(&mut members, &mut &[0; 7][..]).is_err());
    }

    #[test]
    fn rejects_draws_below_the_sampling_threshold() {
        let draws = [0u64, 2, 1].map(u64::to_ne_bytes).concat();
        let mut bytes = &draws[..];
        let mut members = [1, 2, 3];
        shuffle(&mut members, &mut bytes).unwrap();
        assert_eq!(members, [1, 2, 3]);
        assert!(bytes.is_empty());
    }

    #[test]
    fn archive_paths_must_be_unique_and_relative() {
        assert_eq!(
            archive_members("init/main.o\nlib/a-b.o\n").unwrap().len(),
            2
        );
        for list in [
            "init/main.o\ninit/main.o",
            "../../bad.o\nlib/a.o",
            "/bad.o\nlib/a.o",
            "a*b.o\nlib/a.o",
        ] {
            assert!(archive_members(list).is_err());
        }
    }

    #[test]
    fn only_ordinary_slots_are_changed() {
        let slots = [
            "*(.text .text.[_0-9A-Za-df-rt-z]* .text.fixup)",
            "*(.rodata) *(.rodata.*)",
            "*(.data .data.[0-9a-zA-Z_]*)",
            "*(.bss .bss.[0-9a-zA-Z_]*)",
        ];
        let script = format!("*(.entry.text) {} *(.initcall6.init)", slots.join(" "));
        let orders =
            SECTIONS.map(|(section, _, _)| selectors(&["lib/first.o", "kernel/second.o"], section));
        let mut output = rewrite_script(&script, &orders).unwrap();
        for (slot, order) in slots.into_iter().zip(&orders) {
            assert!(output.contains(&format!("{order}{slot}")));
            output = output.replace(order, "");
            assert!(rewrite_script(&script.replace(slot, ""), &orders).is_err());
            assert!(rewrite_script(&format!("{script} {slot}"), &orders).is_err());
        }
        assert_eq!(output, script);
    }

    #[test]
    fn initcalls_must_be_present_and_stay_in_order() {
        let baseline = "8000 D __initcall__first\n8008 D __initcall__second\n";
        for bad in [
            "",
            "8000 D __initcall__first\n",
            "8000 D __initcall__second\n8008 D __initcall__first\n",
        ] {
            assert!(verify_layout(baseline, bad)
                .unwrap_err()
                .to_string()
                .contains("initcall order changed"));
        }
        assert!(verify_layout("", "")
            .unwrap_err()
            .to_string()
            .contains("empty initcall"));
    }

    #[test]
    fn every_region_needs_an_actual_reordering() {
        fn map(swaps: u8) -> String {
            let mut out = String::new();
            for (i, (kind, start, end)) in [
                ("T", "_text", "_etext"),
                ("R", "__start_rodata", "__end_rodata"),
                ("D", "_sdata", "_edata"),
                ("B", "__bss_start", "__bss_stop"),
            ]
            .into_iter()
            .enumerate()
            {
                let base = (i + 1) * 4096;
                let (a, b) = if swaps & (1 << i) == 0 {
                    (1, 2)
                } else {
                    (2, 1)
                };
                writeln!(out, "{base:x} {kind} {start}").unwrap();
                writeln!(out, "{:x} {kind} item_{i}_{a}", base + 16).unwrap();
                writeln!(out, "{:x} {kind} item_{i}_{b}", base + 32).unwrap();
                writeln!(out, "{:x} {kind} {end}", base + 64).unwrap();
            }
            out.push_str("8000 D __initcall__driver\n");
            out
        }
        let baseline = map(0);
        verify_layout(&baseline, &map(15)).unwrap();
        for (i, (name, _, _)) in SECTIONS.into_iter().enumerate() {
            let err = verify_layout(&baseline, &map(15 ^ (1 << i))).unwrap_err();
            assert!(err.to_string().contains(name));
        }
    }

    #[test]
    fn a_base_shift_or_alias_split_is_not_a_reorder() {
        let before = BTreeMap::from([("one", 10), ("alias", 10), ("two", 20), ("three", 30)]);
        assert!(!layout_changed(
            before.clone(),
            BTreeMap::from([("alias", 100), ("one", 101), ("two", 110), ("three", 120)])
        ));
        assert!(layout_changed(
            before,
            BTreeMap::from([("two", 100), ("one", 110), ("three", 120)])
        ));
    }
}
