//! Stand-in for a defective native dependency in the fault-test RAM tree.
//! Disagree on exactly one otherwise successful input. No test switch is
//! compiled into either the verifier or the distributed Rattle library.
#![allow(dead_code)]
extern crate nith_access;
#[path = "../../access/policy.rs"]
mod policy;
mod unit_snapshot;
use std::sync::atomic::{AtomicBool, Ordering};

// Exactly one call for the target mask in the startup sweep. In late
// cases return the correct result until the same input is seen again.
fn corrupt() -> bool {
    static SEEN: AtomicBool = AtomicBool::new(false);
    !cfg!(fault_late) || SEEN.swap(true, Ordering::Relaxed)
}

fn bits<const N: usize>(mask: u8) -> [bool; N] {
    std::array::from_fn(|i| mask & (1 << i) != 0)
}

#[unsafe(no_mangle)]
pub extern "C" fn nx_access_vote(mask: u8) -> u8 {
    if ((cfg!(fault_vote) && mask == 0xbf) || (cfg!(fault_preview) && mask == 0x3f)) && corrupt() {
        return 0;
    }
    policy::rust_decide(bits(mask)) as u8
}

#[unsafe(no_mangle)]
pub extern "C" fn nx_access_confirm(mask: u8) -> u8 {
    if mask > 31 || (cfg!(fault_confirm) && mask == 31 && corrupt()) {
        return 0;
    }
    let initial = if mask & 1 == 1 {
        policy::Verdict::Allow
    } else {
        policy::Verdict::Deny
    };
    policy::rust_confirm(initial, bits(mask >> 1)) as u8
}

#[unsafe(no_mangle)]
pub extern "C" fn nx_access_snapshot(mask: u8) -> u8 {
    if ((cfg!(fault_snapshot) && mask == 11) || (cfg!(fault_stop) && mask == 83)) && corrupt() {
        return 0;
    }
    u8::from(unit_snapshot::rust_usable(bits(mask)))
}
