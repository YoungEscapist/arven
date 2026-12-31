//! The guest has a single foreground shell (PID 1) waiting for this process.
//! The script explicitly stops background tasks. Reject any other live user
//! thread, including a new unpaused thread from an otherwise stopped process.
use super::{invalid, Image};
use std::collections::BTreeSet;
use std::fs;
use std::io;
use std::path::Path;

fn status_field<'a>(status: &'a str, key: &str) -> io::Result<&'a str> {
    status
        .lines()
        .find_map(|line| line.strip_prefix(key))
        .map(str::trim)
        .ok_or(invalid("missing process status field"))
}

fn pin<'a>(
    path: &Path,
    image: &Image<'a>,
    retiring: &BTreeSet<u64>,
    roots: &mut BTreeSet<&'a str>,
) -> io::Result<()> {
    if let Ok(relative) = path.strip_prefix("/staged/nix/store") {
        if let Some(name) = relative.components().next() {
            let name = name
                .as_os_str()
                .to_str()
                .ok_or(invalid("unreadable store name"))?;
            let key = format!("/nix/store/{name}");
            let (&path, _) = image
                .graph
                .get_key_value(key.as_str())
                .ok_or(invalid("process references an unregistered store item"))?;
            roots.insert(path);
        }
    } else if retiring
        .iter()
        .any(|id| path.starts_with(format!("/staged/profiles/{id}")))
    {
        return Err(invalid("process references a retiring profile"));
    }
    Ok(())
}

pub(super) fn roots<'a>(
    image: &Image<'a>,
    retiring: &BTreeSet<u64>,
) -> io::Result<BTreeSet<&'a str>> {
    let mut roots = BTreeSet::new();
    if status_field(&fs::read_to_string("/proc/self/status")?, "PPid:")? != "1" {
        return Err(invalid("PID 1 must wait for the collector directly"));
    }
    let own = std::process::id();
    for entry in fs::read_dir("/proc")? {
        let entry = entry?;
        let Ok(pid) = entry.file_name().to_string_lossy().parse::<u32>() else {
            continue;
        };
        let dir = entry.path();
        let status = fs::read_to_string(dir.join("status"))?;
        match status_field(&status, "Kthread:")? {
            "1" => continue,
            "0" => (),
            _ => return Err(invalid("invalid kernel task flag")),
        }
        let mut tasks = 0;
        for task in fs::read_dir(dir.join("task"))? {
            let task = task?.path();
            tasks += 1;
            let info = fs::read_to_string(task.join("status"))?;
            if ![1, own].contains(&pid) && !status_field(&info, "State:")?.starts_with("T ") {
                return Err(invalid("guest task is not stopped"));
            }
            for link in ["exe", "cwd", "root"] {
                let target = fs::read_link(task.join(link))?;
                pin(&target, image, retiring, &mut roots)?;
            }
            for fd in fs::read_dir(task.join("fd"))? {
                let target = fs::read_link(fd?.path())?;
                pin(&target, image, retiring, &mut roots)?;
            }
        }
        if tasks == 0 || ([1, own].contains(&pid) && tasks != 1) {
            return Err(invalid("unexpected task layout"));
        }
        for line in fs::read_to_string(dir.join("maps"))?.lines() {
            // Pathnames may include whitespace. Splitting at the first slash
            // keeps the entire pathname, including spaces within an object.
            if let Some(i) = line.find('/') {
                pin(Path::new(&line[i..]), image, retiring, &mut roots)?;
            }
        }
    }
    Ok(roots)
}
