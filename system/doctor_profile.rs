//! A short shared lock prevents a normal apply/rollback from racing this
//! snapshot. No package install, activation, daemon requests or repairs here.
use crate::{context, current, journal, managed, require, saved, Journal, Pair, Target};
use std::fs::{self, File};
use std::io;
use std::path::Path;

#[derive(Debug, PartialEq)]
pub(super) enum Status {
    Selected(Pair),
    Busy,
    Pending,
    Conflict,
}

pub(super) fn check() -> io::Result<Status> {
    context::check_session()?;
    require(managed(), "no offline catalog")?;
    let root = Path::new(context::ROOT);
    let lock = File::open(root)?;
    match lock.try_lock_shared() {
        Ok(()) => (),
        Err(fs::TryLockError::WouldBlock) => return Ok(Status::Busy),
        Err(fs::TryLockError::Error(e)) => return Err(e),
    }
    let record = Journal::read(root)?;
    let now = current()?;
    let payload = generation(now)?;
    let tx = transaction()?;
    let next = match tx {
        Some((_, graph)) if record.pending.is_some() => {
            Some(generation(Pair { graph, ..now })?.plan)
        }
        _ => None,
    };
    let status = classify(&record, now, &payload, tx, next.as_deref());
    // Direct nit/nith calls do not participate in the joint writer lock.
    if current()? != now || transaction()? != tx || generation(now)? != payload {
        return Ok(Status::Busy);
    }
    Ok(status)
}

fn generation(pair: Pair) -> io::Result<Target> {
    for (parent, folder, n) in [
        (context::PACKAGES, "profiles", pair.packages),
        (context::SERVICES, "generations", pair.graph),
    ] {
        let path = Path::new(parent).join(folder).join(n.to_string());
        require(path.canonicalize()? == path, "indirect generation")?;
    }
    let data = saved(pair)?;
    require(
        !data.plan.is_empty() && !data.lock.is_empty(),
        "empty generation",
    )?;
    Ok(data)
}

fn transaction() -> io::Result<Option<(u64, u64)>> {
    let path = Path::new(context::SERVICES).join("transaction");
    match path.symlink_metadata() {
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        result => require(result?.is_file(), "not a regular transaction")?,
    }
    let data = crate::bytes(&path)?;
    let end = data
        .iter()
        .take(128)
        .position(|b| *b == b'\n')
        .ok_or_else(|| io::Error::other("incomplete transaction"))?;
    let line = &data[..end];
    let text = std::str::from_utf8(line).map_err(io::Error::other)?;
    let fields = text.split('\t').collect::<Vec<_>>();
    match fields.as_slice() {
        ["nith-transaction-1", from, to] => {
            Ok(Some((journal::number(from)?, journal::number(to)?)))
        }
        _ => Err(io::Error::other("invalid transaction")),
    }
}

// Pending is advisory. Only nixith recover may decide whether to switch
// generations. A manual selection outside the journal must stay visible.
fn classify(
    record: &Journal,
    now: Pair,
    payload: &Target,
    tx: Option<(u64, u64)>,
    next_plan: Option<&[u8]>,
) -> Status {
    let old = record.history.selected;
    let Some(target) = &record.pending else {
        return if now == old && tx.is_none() {
            Status::Selected(now)
        } else {
            Status::Conflict
        };
    };
    if now.packages != old.packages && payload.lock != target.lock {
        return Status::Conflict;
    }
    let matches = match tx {
        Some((from, to)) => {
            from == old.graph
                && (now.graph == from || now.graph == to)
                && next_plan == Some(target.plan.as_slice())
        }
        None => now.graph == old.graph || payload == target,
    };
    if matches {
        Status::Pending
    } else {
        Status::Conflict
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::History;

    #[test]
    fn generation_and_interruption_states() {
        let mut record = Journal {
            history: History::first(),
            pending: None,
        };
        let old = record.history.selected;
        let new = Pair {
            packages: 2,
            graph: 3,
        };
        let partial = Pair {
            graph: old.graph,
            ..new
        };
        let before = Target {
            plan: vec![1],
            lock: vec![1],
        };
        let after = Target {
            plan: vec![3],
            lock: vec![2],
        };
        let tx = Some((1, 3));
        assert_eq!(
            classify(&record, old, &before, None, None),
            Status::Selected(old)
        );
        assert_eq!(classify(&record, old, &before, tx, None), Status::Conflict);
        assert_eq!(classify(&record, new, &after, None, None), Status::Conflict);
        record.pending = Some(Target {
            plan: vec![3],
            lock: vec![2],
        });
        assert_eq!(classify(&record, old, &before, None, None), Status::Pending);
        assert_eq!(
            classify(&record, partial, &after, None, None),
            Status::Pending
        );
        assert_eq!(
            classify(&record, partial, &before, None, None),
            Status::Conflict
        );
        assert_eq!(classify(&record, new, &after, None, None), Status::Pending);
        assert_eq!(
            classify(&record, new, &before, None, None),
            Status::Conflict
        );
        assert_eq!(
            classify(&record, old, &before, tx, Some(&[3])),
            Status::Pending
        );
        assert_eq!(
            classify(&record, new, &after, tx, Some(&[3])),
            Status::Pending
        );
        assert_eq!(
            classify(&record, old, &before, tx, Some(&[4])),
            Status::Conflict
        );
        assert_eq!(
            classify(&record, new, &after, Some((4, 3)), Some(&[3])),
            Status::Conflict
        );
    }
}
