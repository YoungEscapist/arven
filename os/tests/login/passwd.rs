//! Exact passwd snapshot expected by the isolated PAM session verifier.
//! The recovery profile is denied before this check. It never authenticates
//! against an alternate shell in the same verifier.
const TEMPLATE: &str = include_str!("../../configs/console/etc/passwd");
const DEFAULT: &str = "demo:x:1000:1000:Demo:/home/demo:/bin/sh";

#[cfg(all(brush_shell, nx_pair_test))]
const SHELL: &str = "/bin/brush";
#[cfg(not(all(brush_shell, nx_pair_test)))]
const SHELL: &str = "/bin/sh";

pub(crate) fn matches(actual: &str, name: &str, display: &str) -> bool {
    let record = format!("{name}:x:1000:1000:{display}:/home/{name}:{SHELL}");
    TEMPLATE.matches(DEFAULT).count() == 1 && actual == TEMPLATE.replacen(DEFAULT, &record, 1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_compiled_session_and_full_canonical_account_file_match() {
        let entry = format!("anna:x:1000:1000:Anna:/home/anna:{SHELL}");
        let correct = TEMPLATE.replace(DEFAULT, &entry);
        let other = if SHELL == "/bin/sh" {
            "/bin/brush"
        } else {
            "/bin/sh"
        };
        assert!(matches(&correct, "anna", "Anna"));
        for malformed in [
            correct.replace(&entry, &entry.replace(SHELL, other)),
            correct.replace(&entry, &entry.replace(SHELL, "/bin/false")),
            correct.replace("anna:x:1000", "anna:x:1001"),
            correct.replace(":/home/anna:", ":/home/demo:"),
            correct.replace("root:x:0", "root:x:1"),
            format!("{correct}{entry}\n"),
            format!("{correct}bob:x:1000:1000:Bob:/home/bob:{SHELL}\n"),
        ] {
            assert_ne!(malformed, correct);
            assert!(!matches(&malformed, "anna", "Anna"));
        }
    }
}
