//! Single-writer VM journal. One replace records either the previous pair or
//! a pending transition including the exact expected plan and package lock.
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::Path;

pub const MAX: usize = 2 * 1024 * 1024;

#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Pair {
    pub packages: u64,
    pub graph: u64,
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub struct History {
    pub selected: Pair,
    pub previous: Pair,
}

#[derive(PartialEq, Debug)]
pub struct Target {
    pub plan: Vec<u8>,
    pub lock: Vec<u8>,
}

#[derive(PartialEq, Debug)]
pub struct Journal {
    pub history: History,
    pub pending: Option<Target>,
}

fn invalid() -> io::Error {
    io::Error::other("invalid system transaction journal")
}

pub fn number(text: &str) -> io::Result<u64> {
    text.parse::<u64>()
        .ok()
        .filter(|n| *n > 0 && n.to_string() == text)
        .ok_or_else(invalid)
}

impl History {
    pub fn first() -> Self {
        let start = Pair {
            packages: 1,
            graph: 1,
        };
        Self {
            selected: start,
            previous: start,
        }
    }

    pub fn commit(self, selected: Pair) -> Self {
        if self.selected == selected {
            return self;
        }
        Self {
            selected,
            previous: self.selected,
        }
    }
}

impl Journal {
    pub fn read(root: &Path) -> io::Result<Self> {
        let path = root.join("journal");
        let meta = match path.symlink_metadata() {
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                return Ok(Self {
                    history: History::first(),
                    pending: None,
                })
            }
            other => other?,
        };
        if !meta.is_file() || meta.len() > (MAX * 2 + 256) as u64 {
            return Err(invalid());
        }
        Self::decode(&super::source::limited(&path, MAX * 2 + 256)?)
    }

    fn decode(data: &[u8]) -> io::Result<Self> {
        let mut parts = data.splitn(2, |&b| b == b'\n');
        let header =
            std::str::from_utf8(parts.next().ok_or_else(invalid)?).map_err(|_| invalid())?;
        let body = parts.next().ok_or_else(invalid)?;
        let fields = header.split(' ').collect::<Vec<_>>();
        let ["nixith-change-1", p, g, old_p, old_g, plan_size, lock_size] = fields.as_slice()
        else {
            return Err(invalid());
        };
        let history = History {
            selected: Pair {
                packages: number(p)?,
                graph: number(g)?,
            },
            previous: Pair {
                packages: number(old_p)?,
                graph: number(old_g)?,
            },
        };
        let pending = if *plan_size == "0" && *lock_size == "0" && body.is_empty() {
            None
        } else {
            let a = usize::try_from(number(plan_size)?).map_err(|_| invalid())?;
            let b = usize::try_from(number(lock_size)?).map_err(|_| invalid())?;
            if a > MAX || b > MAX || a + b != body.len() {
                return Err(invalid());
            }
            Some(Target {
                plan: body[..a].to_vec(),
                lock: body[a..].to_vec(),
            })
        };
        Ok(Self { history, pending })
    }

    pub fn save(root: &Path, history: History, pending: Option<&Target>) -> io::Result<()> {
        let History { selected, previous } = history;
        let (a, b) = if let Some(target) = pending {
            let sizes = (target.plan.len(), target.lock.len());
            if sizes.0 == 0 || sizes.0 > MAX || sizes.1 == 0 || sizes.1 > MAX {
                return Err(invalid());
            }
            sizes
        } else {
            (0, 0)
        };
        let temp = root.join("journal.next");
        // A crash before rename leaves an unpublished file. Only discard this
        // fixed temporary name while holding the exclusive directory lock.
        match temp.symlink_metadata() {
            Ok(m) if m.is_file() => fs::remove_file(&temp)?,
            Ok(_) => return Err(invalid()),
            Err(e) if e.kind() == io::ErrorKind::NotFound => (),
            Err(e) => return Err(e),
        }
        let mut output = File::create_new(&temp)?;
        writeln!(
            output,
            "nixith-change-1 {} {} {} {} {a} {b}",
            selected.packages, selected.graph, previous.packages, previous.graph
        )?;
        if let Some(target) = pending {
            output.write_all(&target.plan)?;
            output.write_all(&target.lock)?;
        }
        output.sync_all()?;
        fs::rename(&temp, root.join("journal"))?;
        File::open(root)?.sync_all()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_binary_record() {
        let input = b"nixith-change-1 2 3 1 1 4 3\nx\0\nyend";
        let record = Journal::decode(input).unwrap();
        assert_eq!(
            record.history.selected,
            Pair {
                packages: 2,
                graph: 3
            }
        );
        assert_eq!(record.pending.unwrap().plan, b"x\0\ny");
        for n in 0..input.len() {
            assert!(Journal::decode(&input[..n]).is_err());
        }
        for bad in [
            "nixith-change-1 0 1 1 1 0 0\n",
            "nixith-change-1 1 1 1 1 0 0\njunk",
            "nixith-change-1 1 1 1 1 18446744073709551615 1\n",
            "nixith-change-1 1 1 1 1 0 1\nx",
        ] {
            assert!(Journal::decode(bad.as_bytes()).is_err());
        }
    }

    #[test]
    fn unpublished_file_and_failed_save_preserve_last_intent() {
        let root = std::env::temp_dir().join(format!("nixith-history-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let initial = History::first();
        assert_eq!(Journal::read(&root).unwrap().history, initial);
        let target = Target {
            plan: vec![0, 2, 0, 4],
            lock: b"package\n".to_vec(),
        };
        Journal::save(&root, initial, Some(&target)).unwrap();
        fs::write(root.join("journal.next"), b"truncated").unwrap();
        assert_eq!(
            Journal::read(&root).unwrap().pending.as_ref(),
            Some(&target)
        );
        let next = initial.commit(Pair {
            packages: 2,
            graph: 3,
        });
        Journal::save(&root, next, None).unwrap();
        fs::create_dir(root.join("journal.next")).unwrap();
        assert!(Journal::save(&root, initial, Some(&target)).is_err());
        assert_eq!(
            Journal::read(&root).unwrap(),
            Journal {
                history: next,
                pending: None
            }
        );
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn reusable_rollback_pair() {
        let a = History::first();
        let b = a.commit(Pair {
            packages: 2,
            graph: 1,
        });
        assert_eq!(b, b.commit(b.selected));
        let c = b.commit(Pair {
            packages: 3,
            graph: 2,
        });
        assert_eq!(c.previous, b.selected);
        let back = c.commit(c.previous);
        assert_eq!(back.selected, b.selected);
        assert_eq!(back.commit(back.previous), c);
    }
}
