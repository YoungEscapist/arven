//! Shared Nith input layer. Independent of CLI, plan encoding and PID 1.
#[path = "access.rs"]
pub mod access;
#[path = "uutils.rs"]
pub mod uutils;
#[path = "autostart.rs"]
mod autostart;
#[path = "../ninit/credentials.rs"]
pub mod credentials;
#[path = "../ninit/endpoint.rs"]
pub mod endpoint;
#[path = "graph.rs"]
pub mod graph;
#[path = "../ninit/isolation.rs"]
pub mod isolation;
#[path = "ipv4.rs"]
mod ipv4;
#[path = "modules.rs"]
mod modules;
#[path = "packages.rs"]
mod packages;
#[path = "parser.rs"]
pub mod parser;
#[path = "../ninit/restart.rs"]
mod restart;
pub use autostart::edit_autostart;
pub use credentials::{Credentials, Identity};
pub use isolation::{Isolation, Profile, Workload};
pub use modules::{load, load_project, Configuration};
pub use packages::{
    edit_packages, edit_user_packages, requests, requests_with_system, retarget,
    user_request_roles, user_requests, user_source,
};
pub use restart::RestartPolicy;

#[derive(Debug, Clone, Eq, PartialEq)]
pub struct System {
    pub hostname: String,
    pub init: String,
    pub desktop: String,
    pub setup: Option<Setup>,
    pub etc: Vec<String>,
    pub access: Option<access::Access>,
    pub uutils: Option<uutils::Commands>,
}

#[derive(Debug, Clone, Default, Eq, PartialEq)]
pub struct Setup {
    pub language: Option<String>,
    pub locale: Option<String>,
    pub timezone: Option<String>,
    pub keyboard: Option<String>,
    pub network: Option<String>,
    pub utilities: Option<String>,
    pub shell: Option<String>,
    pub personal: Option<Vec<String>>,
}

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
    pub cwd: String,
    pub listen: Option<String>,
    pub log: Option<String>,
    pub credentials: Option<Credentials>,
    pub isolation: Isolation,
    pub restart: Option<RestartPolicy>,
    pub requires: Vec<String>,
    pub wants: Vec<String>,
    pub after: Vec<String>,
}
