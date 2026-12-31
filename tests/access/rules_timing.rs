//! A separate unprivileged measurement after the service and PAM tests.
//! No request, password, parsing, IPC or logging inside the measured loops.
#![allow(dead_code)]
extern crate nith_access;
mod paired;
#[path = "../../access/policy.rs"]
mod policy;
mod unit_snapshot;

use policy::Verdict;
use std::fs;
use std::hint::black_box;
use std::os::unix::fs::MetadataExt;
use std::path::Path;
use std::time::Instant;

const SWEEPS: u64 = 128;
const CALLS: u64 = 544 * SWEEPS;

fn bits<const N: usize>(mask: u8) -> [bool; N] {
    std::array::from_fn(|i| mask & (1 << i) != 0)
}

// Fixed representative distribution, including unreachable bit patterns.
// The raw lane and paired lane unpack bits and consume their results alike.
#[inline(never)]
fn sweep<const PAIRED: bool>() -> u64 {
    let mut total = 0u64;
    for mask in 0..=u8::MAX {
        let facts = black_box(bits(mask));
        let result = if PAIRED {
            policy::decide(facts)
        } else {
            policy::rust_decide(facts)
        };
        total += black_box(result as u64);
    }
    for mask in 0..32 {
        let initial = black_box(if mask & 1 == 1 {
            Verdict::Allow
        } else {
            Verdict::Deny
        });
        let facts = black_box(bits(mask >> 1));
        let result = if PAIRED {
            policy::confirm(initial, facts)
        } else {
            policy::rust_confirm(initial, facts)
        };
        total += black_box(result as u64);
    }
    for mask in 0..=u8::MAX {
        let facts = black_box(bits(mask));
        let rust = unit_snapshot::rust_usable(facts);
        let result = if PAIRED {
            paired::snapshot(facts, rust)
        } else {
            rust
        };
        total += black_box(u64::from(result));
    }
    total
}

fn elapsed<const PAIRED: bool>(expected: u64) -> u128 {
    let start = Instant::now();
    let mut total = 0;
    for _ in 0..SWEEPS {
        total += sweep::<PAIRED>();
    }
    let duration = start.elapsed().as_nanos();
    assert_eq!(total, expected * SWEEPS);
    assert!(duration > 0 && paired::healthy());
    duration
}

fn main() -> std::io::Result<()> {
    let caller = fs::metadata("/proc/self")?;
    if std::env::args_os().count() != 1
        || caller.uid() != 1000
        || caller.gid() != 1000
        || fs::read_to_string("/proc/1/comm")?.trim() != "ninit"
        || fs::read_to_string("/sys/class/dmi/id/product_name")?.trim() != "NixithAccessLab1"
        || fs::read_to_string("/proc/sys/kernel/osrelease")?.trim() != "7.4.0"
        || !fs::read_to_string("/proc/cmdline")?
            .split_whitespace()
            .any(|w| w == "nixith.access-test=1")
        || !fs::read_to_string("/proc/self/status")?
            .lines()
            .any(|l| l == "NoNewPrivs:\t1")
        || !Path::new("/run/nx-timed-action").is_file()
        || Path::new("/run/nx-verdict").try_exists()?
        || Path::new("/dev/vda").try_exists()?
        || Path::new("/bin/sudo").try_exists()?
        || !paired::consistent()
    {
        return Err(std::io::Error::other("unexpected rules timing state"));
    }
    let expected = sweep::<false>();
    assert_eq!(expected, sweep::<true>());
    assert!(paired::healthy());
    // Alternate block order and keep host I/O outside each pair.
    let mut rows = Vec::with_capacity(22);
    for i in 1..=22 {
        let (raw, paired) = if i % 2 == 1 {
            (elapsed::<false>(expected), elapsed::<true>(expected))
        } else {
            let other = elapsed::<true>(expected);
            (elapsed::<false>(expected), other)
        };
        rows.push((i, raw, paired));
    }
    for (i, raw, paired) in rows {
        println!("NX-SERVICE-COST batch {i} {CALLS} {raw} {paired}");
    }
    Ok(())
}
