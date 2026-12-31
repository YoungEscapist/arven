//! Export a validated, ordered Nith graph. Never load a running dinit instance.
use crate::{StartMode, Unit};
use std::fmt::Write as _;
use std::fs;
use std::io::{self, Write as _};
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;

fn command(output: &mut String, argv: &[String]) {
    output.push_str("command =");
    for arg in argv {
        output.push_str(" \"");
        // dinit tokenizes first, then expands variables even inside quotes.
        for ch in arg.chars() {
            match ch {
                '"' | '\\' => output.push('\\'),
                '$' => output.push('$'),
                _ => {}
            }
            output.push(ch);
        }
        output.push('"');
    }
    output.push('\n');
}

fn timeout(output: &mut String, property: &str, ms: u32) {
    writeln!(output, "{property} = {}.{:03}", ms / 1000, ms % 1000).unwrap();
}

fn description(unit: &Unit) -> Result<String, String> {
    // Match all fields so extending the common model requires an explicit
    // decision about support here as well.
    let Unit {
        name,
        cwd,
        listen,
        log,
        credentials,
        isolation,
        exec,
        mode,
        start_ms,
        stop_ms,
        stop_exec,
        restart,
        requires,
        wants,
        after,
    } = unit;
    if isolation.workload.is_some() {
        return Err(format!("{name}: dinit export does not support workload"));
    }
    if isolation.requested() {
        return Err(format!(
            "{name}: dinit export does not support isolation or cgroup limits"
        ));
    }
    if listen.is_some() || log.is_some() {
        return Err(format!(
            "{name}: dinit export does not support listen or log"
        ));
    }
    if credentials.is_some() || cwd != "/" {
        return Err(format!(
            "{name}: dinit export does not support credentials, env or a custom cwd"
        ));
    }
    if restart.is_some() {
        return Err(format!(
            "{name}: dinit cannot preserve restart = on_failure (different failure and rate limits)"
        ));
    }
    if !stop_exec.is_empty() {
        return Err(format!(
            "{name}: dinit cannot preserve stop_exec (a failed stop command is reported as stopped)"
        ));
    }
    let kind = match (exec, mode) {
        (None, _) => "internal",
        (Some(_), StartMode::Immediate) => "process",
        (Some(_), StartMode::Oneshot) => "scripted",
        (Some(_), StartMode::ReadyFd) => return Err(format!(
            "{name}: dinit cannot preserve readiness = fd (requires a newline, Nith accepts one byte)"
        )),
    };
    // dinit enables automatic restart by default.
    let mut output = format!("type = {kind}\nrestart = no\n");
    if let Some(argv) = exec {
        output.push_str("working-dir = /\n");
        command(&mut output, argv);
        if *mode == StartMode::Oneshot {
            timeout(&mut output, "start-timeout", *start_ms);
        } else {
            output.push_str("failure-conditions = process-stops\n");
        }
        timeout(&mut output, "stop-timeout", *stop_ms);
    }
    for (property, names) in [
        ("depends-on", requires),
        ("waits-for", wants),
        ("after", after),
    ] {
        for dep in names {
            writeln!(output, "{property}: {dep}").unwrap();
        }
    }
    Ok(output)
}

pub fn write(units: &[Unit], out: &Path) -> Result<(), String> {
    // Reject unsupported settings even on services outside the boot closure
    // before creating any files. graph::order validates filenames and argv.
    let files: Vec<_> = units
        .iter()
        .map(|unit| Ok((unit.name.as_str(), description(unit)?)))
        .collect::<Result<_, String>>()?;
    let error = |e| format!("{}: {e}", out.display());
    fs::DirBuilder::new()
        .mode(0o700)
        .create(out)
        .map_err(error)?;
    let mut created = Vec::new();
    let result = (|| -> io::Result<()> {
        for (name, data) in files {
            let path = out.join(if name == "boot" { ".boot.tmp" } else { name });
            let mut file = fs::File::create_new(&path)?;
            created.push(path);
            file.write_all(data.as_bytes())?;
        }
        // Only publish the boot entry point after all descriptions are complete.
        fs::rename(out.join(".boot.tmp"), out.join("boot"))
    })();
    if result.is_err() {
        for path in created {
            let _ = fs::remove_file(path);
        }
        let _ = fs::remove_dir(out);
    }
    result.map_err(error)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_millisecond_precision() {
        let mut output = String::new();
        timeout(&mut output, "start-timeout", 1);
        timeout(&mut output, "stop-timeout", 2_147_483_646);
        assert_eq!(
            output,
            "start-timeout = 0.001\nstop-timeout = 2147483.646\n"
        );
    }

    #[test]
    fn quotes_every_argument_before_dinit_variable_substitution() {
        let mut output = String::new();
        command(
            &mut output,
            &["/a b".into(), "".into(), " # ".into(), "a\\\"b$HOME".into()],
        );
        assert_eq!(
            output,
            "command = \"/a b\" \"\" \" # \" \"a\\\\\\\"b$$HOME\"\n"
        );
    }
}
