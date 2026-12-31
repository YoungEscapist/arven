//! Opt-in display for installed comparisons. Never part of the Access Lab
//! wire format. Only explicit argv vectors for this UID may be printed.
use super::{project, Batch, Policy, Result, BAD};
use std::collections::BTreeSet;
use std::fmt::Write as _;

pub(super) fn render(
    before: &Policy,
    after: &Policy,
    uid: u32,
    left: &Batch,
    right: &Batch,
    totals: [usize; 3],
) -> Result<String> {
    let requests: BTreeSet<&[String]> = before
        .rules_for_uid(uid)
        .chain(after.rules_for_uid(uid))
        .map(|(_, row)| &row[2..])
        .collect();
    // A cross product can join an argument vector from one rule with a
    // different program. Do not present such combinations as actual rules.
    let [mut gained, mut lost, mut remaining] = totals;
    let mut lines = String::new();
    let mut count = 0;
    for request in requests {
        let a = project(left, before, uid, request)?;
        let b = project(right, after, uid, request)?;
        if a == b {
            continue;
        }
        let bucket = match (a, b) {
            ("authenticate", _) => &mut lost,
            (_, "authenticate") => &mut gained,
            _ => &mut remaining,
        };
        *bucket = bucket.checked_sub(1).ok_or(BAD)?;
        // Debug formatting keeps empty arguments, quotes and whitespace
        // unambiguous. No input is interpreted as shell text.
        write!(lines, "\n{a} -> {b}  {request:?}").map_err(|_| BAD)?;
        count += 1;
    }
    // A request which begins or ceases to require authentication must occur
    // verbatim in at least one of the tables. Never silently omit a change.
    if gained != 0 || lost != 0 {
        return Err(BAD.into());
    }
    Ok(format!(
        "Changed requests  listed={count}  other-denials={remaining}{lines}"
    ))
}
