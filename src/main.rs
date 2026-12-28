//! Offline Nith compiler. The service manager never evaluates source text.
mod generations;
mod language;
mod live;
mod plan;

use language::load;
pub use language::{graph, StartMode, Unit};
use std::env;
use std::path::Path;
use std::process::ExitCode;

fn run(args: &[String]) -> Result<(), String> {
    match args {
        [cmd, file] if cmd == "check" => {
            let units = load(file)?;
            println!("OK: {} units", units.len());
        }
        [cmd, file, root] if cmd == "init-state" => {
            generations::init(Path::new(root), &load(file)?).map_err(|e| format!("{root}: {e}"))?;
        }
        [cmd, file, out] if cmd == "compile" => {
            let units = load(file)?;
            plan::write(&units, Path::new(out)).map_err(|e| format!("{out}: {e}"))?;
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
                "usage: nith check FILE | init-state FILE NEW_DIR | compile FILE NEW_DIR | diff OLD NEW | plan OLD NEW | plan --socket PATH NEW"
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
