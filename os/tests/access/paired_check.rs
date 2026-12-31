//! No PAM, sockets, or unit management. Exercise the exact guest decision code.
#![allow(dead_code)]
extern crate nith_access;
mod paired;
#[path = "../../access/policy.rs"]
mod policy;
mod unit_snapshot;
