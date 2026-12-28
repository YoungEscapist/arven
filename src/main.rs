//! Offline Nith compiler. The service manager never evaluates source text.
mod graph;
mod parser;
mod plan;

use std::env;
use std::fs;
use std::path::Path;
use std::process::ExitCode;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StartMode {
    Immediate,
    ReadyFd,
    Oneshot,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Unit {
    pub name: String,
    pub exec: Option<Vec<String>>,
    pub mode: StartMode,
    pub start_ms: u32,
    pub stop_ms: u32,
    pub stop_exec: Vec<String>,
    pub requires: Vec<String>,
    pub wants: Vec<String>,
    pub after: Vec<String>,
}

fn load(file: &str) -> Result<Vec<Unit>, String> {
    let source = fs::read_to_string(file).map_err(|e| format!("{file}: {e}"))?;
    parser::parse(&source)
        .and_then(graph::order)
        .map_err(|e| format!("{file}: {e}"))
}

fn run(args: &[String]) -> Result<(), String> {
    match args {
        [cmd, file] if cmd == "check" => {
            let units = load(file)?;
            println!("OK: {} units", units.len());
        }
        [cmd, file, out] if cmd == "compile" => {
            let units = load(file)?;
            plan::write(&units, Path::new(out)).map_err(|e| format!("{out}: {e}"))?;
        }
        [cmd, old, new] if cmd == "diff" => {
            print!("{}", plan::diff(&load(old)?, &load(new)?));
        }
        [cmd, old, new] if cmd == "plan" => {
            print!("{}", plan::transition(&load(old)?, &load(new)?));
        }
        _ => {
            return Err(
                "usage: nith check FILE | compile FILE NEW_DIR | diff OLD NEW | plan OLD NEW"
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
