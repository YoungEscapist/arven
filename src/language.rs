//! Shared Nith input layer. Independent of CLI, plan encoding and PID 1.
#[path = "graph.rs"]
pub mod graph;
#[path = "modules.rs"]
mod modules;
#[path = "parser.rs"]
pub mod parser;
pub use modules::load;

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
