//! Nith compiler and opt-in private transaction client. The service manager never evaluates source text.
mod dinit;
mod generations;
mod language;
mod live;
mod plan;
#[path = "../ninit/state.rs"]
mod state;
mod system;
mod transaction;

use language::load;
pub use language::{graph, StartMode, Unit};
use std::env;
use std::path::Path;
use std::process::ExitCode;
use transaction::Operation;

fn run(args: &[String]) -> Result<(), String> {
    match args {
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
        [cmd, file, out] if cmd == "system" => {
            system::export(file, Path::new(out))?;
        }
        [cmd, file, out] if cmd == "compile" => {
            let units = load(file)?;
            plan::write(&units, Path::new(out)).map_err(|e| format!("{out}: {e}"))?;
        }
        [cmd, file, out] if cmd == "dinit" => {
            dinit::write(&load(file)?, Path::new(out))?;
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
                "usage: nith check FILE | init-state FILE NEW_DIR | apply --state DIR [--if-revision TOKEN] NEW | recover --state DIR | rollback --state DIR | compile FILE NEW_DIR | system FILE NEW_DIR | dinit FILE NEW_DIR | diff OLD NEW | plan OLD NEW | plan --socket PATH NEW"
                    .into(),
            )
        }
    }
    Ok(())
}

fn main() -> ExitCode {
    let args: Result<Vec<_>, _> = env::args_os().skip(1).map(|s| s.into_string()).collect();
    match args
        .map_err(|_| "expected UTF-8 paths".to_string())
        .and_then(|a| run(&a))
    {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("nith: {e}");
            ExitCode::FAILURE
        }
    }
}
