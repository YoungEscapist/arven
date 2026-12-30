//! The only allowed graph in the diagnostic RAM guest. Operational fields
//! and the compiled graph come from the same observation on PID 1's thread.
#[derive(Debug, Eq, PartialEq)]
pub struct Revision(String);

impl Revision {
    pub fn parse(data: &[u8], plan: &[u8], require_idle: bool) -> Option<Self> {
        let states = data.strip_suffix(b"+OK\n")?.strip_suffix(plan)?;
        let text = std::str::from_utf8(states).ok()?.strip_suffix('\n')?;
        let mut lines = text.split('\n');
        let token = lines
            .next()?
            .strip_prefix("ninit-snapshot-1\t")?
            .strip_suffix("\tsystem\t3")?;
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
        let initial = Revision::parse(VALID.as_bytes(), PLAN, true).unwrap();
        assert_eq!(initial.token(), "1-34a9-5");
        let later = VALID.replace("1-34a9-5", "1-34a9-6");
        assert_ne!(
            Revision::parse(later.as_bytes(), PLAN, true).unwrap(),
            initial
        );
        for state in ["up\t0", "starting\t246"] {
            let text = VALID.replace("down\t0", state);
            assert!(Revision::parse(text.as_bytes(), PLAN, true).is_none());
            assert!(Revision::parse(text.as_bytes(), PLAN, false).is_some());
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
                    Revision::parse(bad.as_bytes(), PLAN, idle).is_none(),
                    "{after:?}"
                );
            }
        }
    }
}
