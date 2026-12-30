//! The only allowed graph in the diagnostic RAM guest. Operational fields
//! and the compiled graph come from the same observation on PID 1's thread.
#[derive(Debug, Eq, PartialEq)]
pub struct Revision(String);

impl Revision {
    pub fn parse(data: &[u8], plan: &[u8], require_idle: bool, retiring: bool) -> Option<Self> {
        let owner = cfg!(access_service).then_some((std::process::id(), retiring));
        Self::check(data, plan, require_idle, owner)
    }

    fn check(
        data: &[u8],
        plan: &[u8],
        require_idle: bool,
        owner: Option<(u32, bool)>,
    ) -> Option<Self> {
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
        if controller.parse::<u32>().ok()? <= 1
            || lines.next()? != "boot\tup\t0\t0\t0\tinternal\t2\t-\t+access-test"
        {
            return None;
        }
        let state = lines
            .next()?
            .strip_prefix("nx-identity\t")?
            .strip_suffix("\tscripted\t3\t-\t")?;
        if let Some((pid, retiring)) = owner {
            // A replacement may retire a pending operation before signaling
            // readiness. Admitting a new request always requires the up state.
            let peer = lines
                .next()?
                .strip_prefix("nx-verifier\t")?
                .strip_suffix("\t0\t0\tprocess\t4\t-\t")?;
            let (phase, actual) = peer.split_once('\t')?;
            if pid <= 1
                || actual != pid.to_string()
                || !(phase == "up" || (retiring && phase == "starting"))
            {
                return None;
            }
        }
        if lines.next().is_some() || require_idle && state != "down\t0\t0\t0" {
            return None;
        }
        if !matches!(state, "down\t0\t0\t0" | "up\t0\t0\t0") {
            // A verifier can die with a pending start. Only retirement
            // may stop one that has not exited yet.
            let pid = state.strip_prefix("starting\t")?.strip_suffix("\t0\t0")?;
            if pid.parse::<u32>().ok()? <= 1 {
                return None;
            }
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
        let initial = Revision::parse(VALID.as_bytes(), PLAN, true, false).unwrap();
        assert_eq!(initial.token(), "1-34a9-5");
        let later = VALID.replace("1-34a9-5", "1-34a9-6");
        assert_ne!(
            Revision::parse(later.as_bytes(), PLAN, true, false).unwrap(),
            initial
        );
        for state in ["up\t0", "starting\t246"] {
            let text = VALID.replace("down\t0", state);
            assert!(Revision::parse(text.as_bytes(), PLAN, true, false).is_none());
            assert!(Revision::parse(text.as_bytes(), PLAN, false, false).is_some());
        }
    }

    #[test]
    fn verifier_must_be_the_same_live_process() {
        let graph = VALID.replace("system\t3", "system\t4").replace(
            "ninit-4\n",
            "nx-verifier\tup\t177\t0\t0\tprocess\t4\t-\t\nninit-4\n",
        );
        let accepts = |data: &str, pid, retiring| {
            Revision::check(data.as_bytes(), PLAN, true, Some((pid, retiring))).is_some()
        };
        assert!(accepts(&graph, 177, false));
        assert!(!accepts(&graph, 178, false));
        assert!(!accepts(VALID, 177, true));
        assert!(Revision::check(graph.as_bytes(), PLAN, true, None).is_none());
        let starting = graph.replace("up\t177", "starting\t177");
        assert!(!accepts(&starting, 177, false));
        assert!(accepts(&starting, 177, true));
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
            for idle in [false, true] {
                assert!(
                    Revision::parse(bad.as_bytes(), PLAN, idle, false).is_none(),
                    "{after:?}"
                );
            }
        }
    }
}
