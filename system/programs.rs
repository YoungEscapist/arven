//! Validate declared entry points in a fresh personal session before changing either generation.
use super::require;
use std::ffi::{c_char, c_int, CString};
use std::fs;
use std::io::{self, Write};

unsafe extern "C" {
    fn access(path: *const c_char, mode: c_int) -> c_int;
}

fn executable(path: &str) -> bool {
    const X_OK: c_int = 1;
    let Ok(name) = CString::new(path) else {
        return false;
    };
    if !fs::metadata(path).is_ok_and(|info| info.is_file()) {
        return false;
    }
    // SAFETY: name is a live NUL-terminated string. The unprivileged user
    // session checks its own access. The kernel checks again on real exec.
    unsafe { access(name.as_ptr(), X_OK) == 0 }
}

fn inspect(records: &str, available: impl Fn(&str) -> bool) -> io::Result<Vec<String>> {
    let invalid = || io::Error::other("invalid service program record from nith");
    let mut deferred = Vec::new();
    if !records.is_empty() && !records.ends_with('\n') {
        return Err(invalid());
    }
    for line in records.split_terminator('\n') {
        let mut fields = line.split('\t');
        let unit = fields.next().ok_or_else(invalid)?;
        let phase = fields.next().ok_or_else(invalid)?;
        let path = fields.next().ok_or_else(invalid)?;
        if fields.next().is_some()
            || unit.is_empty()
            || unit.contains(char::is_control)
            || !matches!(phase, "exec" | "stop_exec")
            || !path.starts_with('/')
            || path.contains(char::is_control)
        {
            return Err(invalid());
        }
        // These paths may be populated by earlier services or by a new
        // package generation. Do not follow a service's /proc or /dev links.
        if ["/dev/", "/proc/", "/sys/", "/run/", "/tmp/", "/home/"]
            .iter()
            .any(|prefix| path.starts_with(prefix))
        {
            deferred.push(format!("{unit} {phase}"));
            continue;
        }
        require(
            available(path),
            &format!("{unit} {phase}: missing or non-executable guest program {path}"),
        )?;
    }
    Ok(deferred)
}

pub(super) fn check(records: &str, diagnostics: bool) -> io::Result<()> {
    let deferred = inspect(records, executable).map_err(|error| {
        if diagnostics {
            error
        } else {
            io::Error::other("invalid service program in personal draft")
        }
    })?;
    if diagnostics {
        for entry in deferred {
            let _ = writeln!(io::stderr(), "Check in the guest: {entry}");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn both_commands_with_spaces_without_arguments() {
        let rows = "worker\texec\t/bin/sleep\nidle\tstop_exec\t/bin/my stop\n";
        let result = inspect(rows, |path| matches!(path, "/bin/sleep" | "/bin/my stop")).unwrap();
        assert!(result.is_empty());
        let error = inspect(rows, |p| p == "/bin/sleep")
            .unwrap_err()
            .to_string();
        assert!(error.starts_with("idle stop_exec: missing"));
        assert!(inspect("", |_| unreachable!()).unwrap().is_empty());
    }

    #[test]
    fn mount_and_home_paths_are_deferred() {
        for root in ["dev", "proc", "sys", "run", "tmp", "home"] {
            let input = format!("worker\texec\t/{root}/demo/tool\n");
            assert_eq!(
                inspect(&input, |_| unreachable!()).unwrap(),
                ["worker exec"]
            );
        }
        assert!(inspect("worker\texec\t/home2/test\n", |_| false).is_err());
    }

    #[test]
    fn malformed_records_fail_without_showing_content() {
        for input in [
            "job\texec\t/bin/valid\tsecret\n",
            "job\texec\tsecret\n",
            "job\tdo\t/bin/secret\n",
            "job\texec\t/bin/secret",
            "job\texec\t/bin/secret\0\n",
            "\tstop_exec\t/bin/secret\n",
            "\n",
        ] {
            let error = inspect(input, |_| unreachable!()).unwrap_err().to_string();
            assert!(!error.contains("secret"));
        }
    }

    #[test]
    fn check_only_regular_files_with_execution_access() {
        let dir = std::env::temp_dir().join(format!("nixith-exec-test-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let file = dir.join("program");
        let text = file.to_str().unwrap();
        assert!(!executable(dir.to_str().unwrap()) && !executable(text));
        fs::write(&file, b"cannot actually run").unwrap();
        fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        assert!(!executable(text));
        fs::set_permissions(&file, fs::Permissions::from_mode(0o700)).unwrap();
        assert!(executable(text));
        fs::remove_dir_all(&dir).unwrap();
    }
}
