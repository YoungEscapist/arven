//! The only allowed graph in the diagnostic RAM guest. Operational fields
//! and the compiled graph come from the same observation on PID 1's thread.
// The last two flags distinguish observation from stopping, and the
// normal path from recovery. There is no "start while retiring" operation.
#[derive(Clone, Copy, Debug)]
pub enum Stage {
    Idle,
    Stopping,
    Retiring,
    Retired,
}

impl Stage {
    fn flags(self) -> [bool; 2] {
        match self {
            Self::Idle => [false, false],
            Self::Stopping => [true, false],
            Self::Retiring => [true, true],
            Self::Retired => [false, true],
        }
    }
}

// Kept independent of the Rattle function to compare every combination,
// including impossible or contradictory observations.
fn usable(facts: [bool; 8]) -> bool {
    let result = rust_usable(facts);
    #[cfg(access_paired)]
    let result = crate::paired::snapshot(facts, result);
    result
}

pub(crate) fn rust_usable(facts: [bool; 8]) -> bool {
    let [owner, ready, recovering, down, up, starting, before_stop, retire] = facts;
    if !owner || ready == recovering || (recovering && !retire) {
        return false;
    }
    match (down, up, starting) {
        (true, false, false) => !before_stop || retire,
        (false, true, false) => before_stop,
        (false, false, true) => before_stop && retire,
        _ => false,
    }
}

fn live_pid(text: &str) -> Option<u32> {
    let pid = text.parse::<u32>().ok()?;
    (pid > 1 && text == pid.to_string()).then_some(pid)
}

#[derive(Debug, Eq, PartialEq)]
pub struct Revision(String);

impl Revision {
    pub fn parse(data: &[u8], plan: &[u8], stage: Stage) -> Option<Self> {
        let owner = cfg!(access_service).then_some(std::process::id());
        Self::check(data, plan, stage, owner)
    }

    fn check(data: &[u8], plan: &[u8], stage: Stage, owner: Option<u32>) -> Option<Self> {
        let states = data.strip_suffix(b"+OK\n")?.strip_suffix(plan)?;
        let text = std::str::from_utf8(states).ok()?.strip_suffix('\n')?;
        let mut lines = text.split('\n');
        let token = lines
            .next()?
            .strip_prefix("ninit-snapshot-1\t")?
            .strip_suffix(if owner.is_some() {
                "\tsystem\t4"
            } else {
                "\tsystem\t3"
            })?;
        // Never allow syntax from the reply into the conditional command.
        let (stamp, seq) = token.strip_prefix("1-")?.split_once('-')?;
        for (field, limit) in [(stamp, 32), (seq, 16)] {
            if field.is_empty()
                || field.len() > limit
                || !field
                    .bytes()
                    .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
            {
                return None;
            }
        }
        let controller = lines
            .next()?
            .strip_prefix("access-test\tup\t")?
            .strip_suffix("\t0\t0\tprocess\t1\t-\t")?;
        let controller = live_pid(controller)?;
        if Some(controller) == owner
            || lines.next()? != "boot\tup\t0\t0\t0\tinternal\t2\t-\t+access-test"
        {
            return None;
        }
        let state = lines
            .next()?
            .strip_prefix("nx-identity\t")?
            .strip_suffix("\tscripted\t3\t-\t")?;
        let [same, ready, recovering] = if let Some(pid) = owner {
            // A replacement may retire a pending operation before signaling
            // readiness. Admitting a new request always requires the up state.
            let peer = lines
                .next()?
                .strip_prefix("nx-verifier\t")?
                .strip_suffix("\t0\t0\tprocess\t4\t-\t")?;
            let (phase, actual) = peer.split_once('\t')?;
            [live_pid(actual)? == pid, phase == "up", phase == "starting"]
        } else {
            // The one-shot graph has no managed verifier. Its caller holds
            // the exclusive lease, with no readiness transition.
            [true, true, false]
        };
        let down = state == "down\t0\t0\t0";
        let up = state == "up\t0\t0\t0";
        let starting = state
            .strip_prefix("starting\t")
            .and_then(|s| s.strip_suffix("\t0\t0"))
            .and_then(live_pid)
            .is_some_and(|pid| pid != controller && Some(pid) != owner);
        let [before_stop, retire] = stage.flags();
        if lines.next().is_some()
            || !usable([
                same,
                ready,
                recovering,
                down,
                up,
                starting,
                before_stop,
                retire,
            ])
        {
            return None;
        }
        Some(Self(token.to_owned()))
    }

    pub fn token(&self) -> &str {
        &self.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const PLAN: &[u8] = b"ninit-4\nexample\0compiled\n";
    const VALID: &str = concat!(
        "ninit-snapshot-1\t1-34a9-5\tsystem\t3\n",
        "access-test\tup\t98\t0\t0\tprocess\t1\t-\t\n",
        "boot\tup\t0\t0\t0\tinternal\t2\t-\t+access-test\n",
        "nx-identity\tdown\t0\t0\t0\tscripted\t3\t-\t\n",
        "ninit-4\nexample\0compiled\n+OK\n",
    );

    #[test]
    fn exact_graph_and_idle_service_required_for_start() {
        let initial = Revision::parse(VALID.as_bytes(), PLAN, Stage::Idle).unwrap();
        assert_eq!(initial.token(), "1-34a9-5");
        let later = VALID.replace("1-34a9-5", "1-34a9-6");
        assert_ne!(
            Revision::parse(later.as_bytes(), PLAN, Stage::Idle).unwrap(),
            initial
        );
        for (state, expected) in [
            ("down\t0", [true, false, true, true]),
            ("up\t0", [false, true, true, false]),
            ("starting\t246", [false, false, true, false]),
            ("stopping\t246", [false; 4]),
            ("starting\t98", [false; 4]),
            ("starting\t+246", [false; 4]),
            ("starting\t0246", [false; 4]),
        ] {
            let text = VALID.replace("down\t0", state);
            let stages = [
                Stage::Idle,
                Stage::Stopping,
                Stage::Retiring,
                Stage::Retired,
            ];
            let got = stages.map(|stage| Revision::parse(text.as_bytes(), PLAN, stage).is_some());
            assert_eq!(got, expected, "{state}");
        }
    }

    #[test]
    fn verifier_must_be_the_same_live_process() {
        let graph = VALID.replace("system\t3", "system\t4").replace(
            "ninit-4\n",
            "nx-verifier\tup\t177\t0\t0\tprocess\t4\t-\t\nninit-4\n",
        );
        let accepts = |data: &str, pid, retiring| {
            let stage = if retiring {
                Stage::Retired
            } else {
                Stage::Idle
            };
            Revision::check(data.as_bytes(), PLAN, stage, Some(pid)).is_some()
        };
        assert!(accepts(&graph, 177, false));
        assert!(!accepts(&graph, 178, false));
        assert!(!accepts(VALID, 177, true));
        assert!(Revision::check(graph.as_bytes(), PLAN, Stage::Idle, None).is_none());
        let starting = graph.replace("up\t177", "starting\t177");
        assert!(!accepts(&starting, 177, false));
        assert!(accepts(&starting, 177, true));
        let active = starting.replace("down\t0", "up\t0");
        assert!(Revision::check(active.as_bytes(), PLAN, Stage::Retiring, Some(177)).is_some());
        assert!(Revision::check(active.as_bytes(), PLAN, Stage::Stopping, Some(177)).is_none());
        let overlap = graph.replace("down\t0", "starting\t177");
        assert!(Revision::check(overlap.as_bytes(), PLAN, Stage::Retiring, Some(177)).is_none());
        assert!(!accepts(&graph.replace("up\t98", "up\t177"), 177, true));
        for change in ["down\t177", "stopping\t177", "up\t0177", "up\t177\t1"] {
            assert!(!accepts(&graph.replace("up\t177", change), 177, true));
        }
        for change in [
            "process\t5",
            "internal\t4",
            "process\t4\tup",
            "process\t4\t-",
        ] {
            assert!(!accepts(&graph.replace("process\t4", change), 177, false));
        }
    }

    #[test]
    fn rattle_agrees_on_all_snapshot_facts() {
        use std::io::Write;
        use std::process::{Command, Stdio};

        let mut input = String::new();
        let mut expected = Vec::new();
        for mask in 0..256 {
            let facts = std::array::from_fn(|i| (mask & (128 >> i)) != 0);
            input.push_str("snapshot");
            for bit in facts {
                input.push_str(if bit { " 1" } else { " 0" });
            }
            input.push('\n');
            expected.extend_from_slice(if usable(facts) { b"1\n" } else { b"0\n" });
        }
        assert_eq!(expected.iter().filter(|&&b| b == b'1').count(), 10);
        let engine = std::env::var_os("ACCESS_RATTLE").expect("use make check-access");
        let mut child = Command::new(engine)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(input.as_bytes())
            .unwrap();
        let output = child.wait_with_output().unwrap();
        assert!(output.status.success() && output.stderr.is_empty());
        assert_eq!(output.stdout, expected);
    }

    #[test]
    fn wrong_manager_state_and_malformed_replies_refused() {
        for (before, after) in [
            ("1-34a9-5", "2-34a9-5"),
            ("1-34a9-5", "1-34a9-5 stop"),
            ("1-34a9-5", "1-34a9-5\nstart"),
            ("1-34a9-5", "1-34a9-"),
            ("1-34a9-5", "1-34a9-12345678901234567"),
            ("system", "user@demo"),
            ("system\t3", "system\t2"),
            ("+access-test", "+nx-identity"),
            ("down\t0", "down\t42"),
            ("down\t0", "stopping\t42"),
            ("down\t0", "stopping\t0"),
            ("down\t0\t0\t0", "down\t0\t1\t0"),
            ("down\t0\t0\t0", "down\t0\t0\t1"),
            ("down\t0", "starting\t0"),
            ("scripted\t3\t-", "scripted\t3\tdown"),
            ("nx-identity", "nx-identity\nnx-identity"),
            ("compiled", "different"),
            ("+OK\n", "+OK\njunk"),
            ("+OK\n", ""),
        ] {
            let bad = VALID.replace(before, after);
            assert_ne!(bad, VALID);
            for stage in [
                Stage::Idle,
                Stage::Stopping,
                Stage::Retiring,
                Stage::Retired,
            ] {
                assert!(
                    Revision::parse(bad.as_bytes(), PLAN, stage).is_none(),
                    "{after:?}"
                );
            }
        }
    }
}
