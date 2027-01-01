//! Nith compiler and opt-in private transaction client. The service manager never evaluates source text.
mod dinit;
mod generations;
mod language;
mod live;
mod plan;
mod profile;
#[path = "../ninit/state.rs"]
mod state;
mod system;
mod transaction;
mod why;

use language::load;
pub use language::{graph, StartMode, Unit};
use std::env;
use std::path::Path;
use std::process::ExitCode;
use transaction::Operation;

fn regular_text(file: &str, kind: &str, mib: u64) -> Result<String, String> {
    read_text(file, kind, mib, None)
}

fn read_text(file: &str, kind: &str, mib: u64, owner: Option<u32>) -> Result<String, String> {
    use std::fs;
    use std::io::Read;
    use std::os::unix::fs::{MetadataExt, OpenOptionsExt};

    let max = mib * 1024 * 1024;
    let io_error = |e| format!("{file}: {e}");
    let meta = fs::symlink_metadata(file).map_err(io_error)?;
    if !meta.is_file() || meta.len() > max {
        return Err(format!(
            "{file}: expected a regular {kind} of at most {mib} MiB"
        ));
    }
    // Linux O_NOFOLLOW | O_NONBLOCK. A last-moment swap to a symlink
    // or a FIFO must not redirect or hang a pre-lock request.
    let mut stream = fs::OpenOptions::new()
        .read(true)
        .custom_flags(crate::state::NOFOLLOW_NONBLOCK)
        .open(file)
        .map_err(io_error)?;
    let opened = stream.metadata().map_err(io_error)?;
    if !opened.is_file()
        || opened.dev() != meta.dev()
        || opened.ino() != meta.ino()
        || opened.len() != meta.len()
    {
        return Err(format!("{file}: {kind} changed before reading"));
    }
    if owner
        .is_some_and(|uid| opened.uid() != uid || opened.nlink() != 1 || opened.mode() & 0o022 != 0)
    {
        return Err(format!(
            "{file}: expected a user-owned {kind} without links or outside write access"
        ));
    }
    let mut text = String::new();
    stream
        .by_ref()
        .take(max + 1)
        .read_to_string(&mut text)
        .map_err(io_error)?;
    if text.len() as u64 != meta.len() {
        return Err(format!("{file}: {kind} length changed"));
    }
    if owner.is_some() {
        let after = stream.metadata().map_err(io_error)?;
        if after.ctime() != opened.ctime()
            || after.ctime_nsec() != opened.ctime_nsec()
            || after.len() != opened.len()
        {
            return Err(format!("{file}: {kind} changed while reading"));
        }
    }
    Ok(text)
}

fn compiled(file: &str) -> Result<Vec<Unit>, String> {
    plan::decode(&regular_text(file, "plan", 16)?).map_err(|why| format!("{file}: {why}"))
}

fn write_source(output: &str) -> Result<(), String> {
    use std::io::{self, Write};
    if output.len() > 2 * 1024 * 1024 {
        return Err("edited source exceeds the 2 MiB limit".into());
    }
    let mut stdout = io::stdout().lock();
    stdout
        .write_all(output.as_bytes())
        .and_then(|_| stdout.flush())
        .map_err(|e| format!("stdout: {e}"))
}

fn run(args: &[String]) -> Result<(), String> {
    match args {
        [cmd, file] if cmd == "requests" && !matches!(file.as_str(), "--user" | "--roles") => {
            let input = regular_text(file, "source file", 2)?;
            for name in language::requests(&input)? {
                println!("{name}");
            }
        }
        [cmd, flag, file] if cmd == "requests" && flag == "--user" && file != "--roles" => {
            let input = profile::source(file)?;
            for name in language::user_requests(&input)? {
                println!("{name}");
            }
        }
        [cmd, flag, roles, file] if cmd == "requests" && flag == "--user" && roles == "--roles" && !file.starts_with("--") => {
            let input = profile::source(file)?;
            for (name, role) in language::user_request_roles(&input)? {
                println!("{name}\t{role}");
            }
        }
        [cmd, flag, file] if cmd == "requests" && flag == "--with-system" && file != "--roles" => {
            let input = regular_text(file, "source file", 2)?;
            let (system, names) = language::requests_with_system(&input)?;
            println!("{system}");
            for name in names {
                println!("{name}");
            }
        }
        [cmd, file, target] if cmd == "retarget" => {
            let input = regular_text(file, "source file", 2)?;
            write_source(&language::retarget(&input, target)?)?;
        }
        [cmd, flag, file, action, names @ ..] if cmd == "packages" && flag == "--user" => {
            let input = profile::source(file)?;
            write_source(&language::edit_user_packages(&input, action, names)?)?;
        }
        [cmd, file, action, names @ ..] if cmd == "packages" => {
            let input = regular_text(file, "source file", 2)?;
            write_source(&language::edit_packages(&input, action, names)?)?;
        }
        [cmd, file, action, names @ ..] if cmd == "autostart" => {
            let input = regular_text(file, "source file", 2)?;
            write_source(&language::edit_autostart(&input, action, names)?)?;
        }
        [cmd, flag, socket, names @ ..] if cmd == "ps" && flag == "--socket" && names.len() <= 1 => {
            print!("{}", live::processes(Path::new(socket), names.first().map(String::as_str))?);
        }
        [cmd, file] if cmd == "check" => {
            let units = load(file)?;
            println!("OK: {} units", units.len());
        }
        [cmd, file, root] if cmd == "init-state" => {
            generations::init(Path::new(root), &load(file)?).map_err(|e| format!("{root}: {e}"))?;
        }
        [cmd, flag, root, file] if cmd == "apply" && flag == "--state" => {
            transaction::run(Path::new(root), None, Operation::Apply(load(file)?)).map_err(|e| e.to_string())?;
        }
        [cmd, flag, root, guard, rev, file] if cmd == "apply" && flag == "--state" && guard == "--if-revision" => {
            transaction::run(Path::new(root), Some(rev), Operation::Apply(load(file)?)).map_err(|e| e.to_string())?;
        }
        [cmd, flag, root] if matches!(cmd.as_str(), "recover" | "rollback") && flag == "--state" => {
            let op = if cmd == "recover" { Operation::Recover } else { Operation::Rollback };
            transaction::run(Path::new(root), None, op).map_err(|e| e.to_string())?;
        }
        [cmd, flag, target, file, out] if cmd == "profile" && flag == "--system" => {
            profile::export(file, target, out)?;
        }
        [cmd, commands, flag, target, file, out] if cmd == "profile" && commands == "--commands" && flag == "--system" => {
            let units = profile::export(file, target, out)?;
            print!("{}", plan::commands(&units));
        }
        [cmd, file] if cmd == "source-options" => {
            let input = regular_text(file, "source selection", 1)?;
            let text = language::parser::source_options(&input).map_err(|why| format!("{file}: {why}"))?;
            write_source(&text)?;
        }
        [cmd, file] if cmd == "uutils" => {
            use std::io::Write;
            let project = language::load_project(file)?;
            let plan = project.etc.get("nixith/uutils.plan")
                .ok_or("uutils requires an explicit system.uutils list in the entry file")?;
            std::io::stdout().write_all(plan).map_err(|e| e.to_string())?;
        }
        [cmd, file] if cmd == "access" => {
            use std::io::Write;
            let project = language::load_project(file)?;
            if project.system.is_none() {
                return Err("access requires a system declaration in the entry file".into());
            }
            let bytes = project.etc.get("nixith/access.plan").map(Vec::as_slice)
                .unwrap_or(language::access::DISABLED.as_bytes());
            std::io::stdout().write_all(bytes).map_err(|e| e.to_string())?;
        }
        [cmd, file, out] if cmd == "system" => {
            system::export(file, Path::new(out), system::Packages::Required)?;
        }
        [cmd, flag, file, out] if cmd == "system" && flag == "--no-packages" => {
            system::export(file, Path::new(out), system::Packages::Excluded)?;
        }
        [cmd, file, out] if cmd == "compile" => {
            let units = load(file)?;
            plan::write(&units, Path::new(out)).map_err(|e| format!("{out}: {e}"))?;
        }
        [cmd, file, out] if cmd == "dinit" => {
            dinit::write(&load(file)?, Path::new(out))?;
        }
        [cmd, file, name] if cmd == "why" && !file.starts_with("--") => {
            let units = load(file).map_err(|_| "expected a valid Nith project, run nith check for details")?;
            print!("{}", why::explain(&units, name)?);
        }
        [cmd, flag, file, name] if cmd == "why" && flag == "--compiled" => {
            let units = compiled(file).map_err(|_| "expected a valid compiled plan")?;
            print!("{}", why::explain(&units, name)?);
        }
        [cmd, flag, file] if cmd == "commands" && flag == "--compiled" => {
            // Diagnostics for malformed plans can include private fields.
            let units = compiled(file).map_err(|_| format!("{file}: expected a valid compiled plan"))?;
            print!("{}", plan::commands(&units));
        }
        [cmd, flag, old, new] if matches!(cmd.as_str(), "diff" | "plan") && flag == "--compiled" => {
            let (before, after) = (compiled(old)?, compiled(new)?);
            if cmd == "diff" {
                print!("{}", plan::diff(&before, &after));
            } else {
                print!("{}", plan::transition(&before, &after));
            }
        }
        [cmd, old, new] if cmd == "diff" => {
            print!("{}", plan::diff(&load(old)?, &load(new)?));
        }
        [cmd, flag, socket, new] if cmd == "plan" && flag == "--socket" => {
            let new = load(new)?;
            let snapshot = live::Snapshot::read(Path::new(socket))?;
            let steps = snapshot.actions(&new)?;
            println!("revision {} {}", snapshot.revision, snapshot.scope);
            for step in steps {
                println!("{step}");
            }
        }
        [cmd, old, new] if cmd == "plan" => {
            print!("{}", plan::transition(&load(old)?, &load(new)?));
        }
        _ => {
            return Err(
                "usage: nith check FILE | requests [--with-system|--user] FILE | requests --user --roles FILE | retarget FILE (aarch64-linux|x86_64-linux) | packages FILE (add|remove) NAME... | packages --user FILE (add|remove|forget) NAME... | profile [--commands] --system (aarch64-linux|x86_64-linux) FILE NEW_DIR | autostart FILE (enable|disable) NAME... | ps --socket PATH [NAME] | init-state FILE NEW_DIR | apply --state DIR [--if-revision TOKEN] NEW | recover --state DIR | rollback --state DIR | compile FILE NEW_DIR | system [--no-packages] FILE NEW_DIR | access FILE | uutils FILE | source-options FILE | dinit FILE NEW_DIR | why [--compiled] FILE UNIT | commands --compiled PLAN | diff [--compiled] OLD NEW | plan [--compiled] OLD NEW | plan --socket PATH NEW"
                    .into(),
            )
        }
    }
    Ok(())
}

fn main() -> ExitCode {
    let rune = env::args_os()
        .next()
        .is_some_and(|arg| Path::new(&arg).file_name() == Some(std::ffi::OsStr::new("rune")));
    if rune && env::args_os().len() == 2 {
        match env::args_os().nth(1).as_deref().and_then(|s| s.to_str()) {
            Some("--help" | "-h") => {
                println!("Rune · Arven Linux configuration compiler\n  rune check FILE\n  rune system --no-packages FILE NEW_DIR\n  rune compile FILE NEW_DIR\n  rune access FILE\n  rune uutils FILE\n  rune source-options FILE\n  rune why FILE UNIT\n  rune diff OLD NEW");
                return ExitCode::SUCCESS;
            }
            Some("--version") => {
                println!("rune {}", include_str!("../../VERSION").trim());
                return ExitCode::SUCCESS;
            }
            _ => (),
        }
    }
    let args: Result<Vec<_>, _> = env::args_os().skip(1).map(|s| s.into_string()).collect();
    match args
        .map_err(|_| "expected UTF-8 paths".to_string())
        .and_then(|a| run(&a))
    {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{}: {e}", if rune { "rune" } else { "nith" });
            ExitCode::FAILURE
        }
    }
}
