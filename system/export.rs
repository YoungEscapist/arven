//! Optional single-use export of the applied Nith source to a dedicated guest port.
use super::{bytes, command, journal, nith, require, saved, Draft, Pair, PROJECT, ROOT};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::os::unix::fs::{FileTypeExt, MetadataExt, OpenOptionsExt};
use std::path::Path;

const NAME: &str = "/sys/class/virtio-ports/vport0p1/name";
const DEVICE: &str = "/dev/vport0p1";
#[cfg(target_arch = "aarch64")]
const O_NOFOLLOW: i32 = 1 << 15;
#[cfg(target_arch = "x86_64")]
const O_NOFOLLOW: i32 = 1 << 17;

pub fn help() {
    reportln!("nixith export        Queue the applied system.nith for the host");
    if Path::new(PROJECT).join("report.nith").is_file() {
        reportln!("nixith export demo   Queue the applied demo project instead");
    }
}

fn open_port() -> io::Result<File> {
    let name = fs::read_to_string(NAME).unwrap_or_default();
    require(
        name.strip_suffix('\n').unwrap_or(&name) == "org.nixith.export",
        "expected the org.nixith.export virtio port",
    )?;
    let info = fs::symlink_metadata(DEVICE)?;
    require(
        info.file_type().is_char_device(),
        "expected a character device for export",
    )?;
    let port = OpenOptions::new()
        .write(true)
        .custom_flags(O_NOFOLLOW)
        .open(DEVICE)?;
    let opened = port.metadata()?;
    require(
        opened.file_type().is_char_device()
            && info.dev() == opened.dev()
            && info.ino() == opened.ino(),
        "export port changed",
    )?;
    Ok(port)
}

fn frame(source: &[u8], sums: &str, paths: [&str; 3]) -> io::Result<Vec<u8>> {
    require(
        !source.is_empty() && source.len() <= journal::MAX,
        "invalid export size",
    )?;
    let mut lines = sums.lines();
    let mut header = format!("NIXITH-EXPORT-1\t{}", source.len());
    for path in paths {
        let Some((hash, name)) = lines.next().and_then(|s| s.split_once("  ")) else {
            return Err(io::Error::other("missing export checksum"));
        };
        require(
            path == name
                && hash.len() == 64
                && hash
                    .bytes()
                    .all(|c| c.is_ascii_digit() || matches!(c, b'a'..=b'f')),
            "invalid export checksum",
        )?;
        header.push('\t');
        header.push_str(hash);
    }
    require(lines.next().is_none(), "unexpected export checksum")?;
    header.push('\n');
    let mut data = header.into_bytes();
    data.extend_from_slice(source);
    Ok(data)
}

fn available(root: &Path) -> io::Result<()> {
    for name in ["exported", "exporting"] {
        match root.join(name).symlink_metadata() {
            Err(error) if error.kind() == io::ErrorKind::NotFound => (),
            Err(error) => return Err(error),
            Ok(_) => {
                return Err(io::Error::other(
                    "already exported or interrupted, type off to shut down",
                ))
            }
        }
    }
    Ok(())
}

fn send(root: &Path, mut port: impl Write, data: &[u8]) -> io::Result<()> {
    // A killed writer can leave a partial message on the stream. Never append
    // a second attempt to it. Only the complete message enables finalization.
    let pending = root.join("exporting");
    File::create_new(&pending)?;
    port.write_all(data)?;
    port.flush()?;
    fs::rename(pending, root.join("exported"))
}

pub fn queue(selected: Pair, demo: bool) -> io::Result<()> {
    // The caller holds WRITER and checked both journals and the selection.
    let root = Path::new(ROOT);
    available(root)?;
    require(
        !demo || Path::new(PROJECT).join("report.nith").is_file(),
        "demo is available in the bundled preview system project",
    )?;
    let draft = Draft::prepare(demo)?;
    // Reject a draft that the host's single-file project loader would refuse
    // while the editor and all unsaved changes are still available.
    let requests = nith(&["requests", "--with-system", &draft.path("system.nith")])?;
    let mut requested = requests.lines();
    let platform = format!("{}-linux", std::env::consts::ARCH);
    require(
        requested.next() == Some(platform.as_str()),
        "exported project must match the guest platform",
    )?;
    let available = fs::read_to_string("/var/lib/nit/.nit-offline/available.lock")?;
    let names = available
        .lines()
        .skip(1)
        .filter_map(|row| row.split_once('\t').map(|(name, _)| name))
        .collect::<std::collections::BTreeSet<_>>();
    require(
        requested.all(|name| names.contains(name)),
        "requested packages must be available on the offline medium",
    )?;
    let active = saved(selected)?;
    require(
        draft.target()? == active,
        if demo {
            "demo does not match the active selection, run nixith apply demo first"
        } else {
            "project does not match the active selection, run nixith apply first"
        },
    )?;
    let source = draft.path("system.nith");
    let lock = draft.path("export/nit.lock");
    let plan = draft.path("export/services/plan");
    let data = bytes(Path::new(&source))?;
    let sums = command("/bin/busybox", &["sha256sum", &source, &lock, &plan])?;
    let message = frame(&data, &sums, [&source, &lock, &plan])?;
    require(
        draft.target()? == active && bytes(Path::new(&source))? == data,
        "draft changed during export",
    )?;
    send(root, open_port()?, &message)?;
    reportln!("Export queued. Type off to shut down and finish the export on the host.");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_header_byte_length_and_no_trailer() {
        let [a, b, c] = ["a", "b", "0"].map(|s| s.repeat(64));
        let paths = ["system.nith", "nit.lock", "plan"];
        let sums = format!("{a}  system.nith\n{b}  nit.lock\n{c}  plan\n");
        let text = "# тест\nsystem {}";
        let data = frame(text.as_bytes(), &sums, paths).unwrap();
        assert_eq!(
            data,
            format!("NIXITH-EXPORT-1\t{}\t{a}\t{b}\t{c}\n{text}", text.len()).as_bytes()
        );
        assert!(frame(&[], &sums, paths).is_err());
        assert!(frame(&vec![1; journal::MAX + 1], &sums, paths).is_err());
        assert!(frame(&vec![1; journal::MAX], &sums, paths).is_ok());
        for malformed in [
            sums.replace(&a, "a"),
            sums.replace(&c, &"G".repeat(64)),
            sums.replace("plan", "nit.lock"),
            sums.repeat(2),
            String::new(),
        ] {
            assert!(frame(text.as_bytes(), &malformed, paths).is_err());
        }
    }

    #[test]
    fn only_a_complete_send_enables_the_final_marker() {
        let root = std::env::temp_dir().join(format!("nixith-export-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let data = b"message";
        let mut partial = [0; 3];
        available(&root).unwrap();
        assert!(send(&root, &mut partial[..], data).is_err());
        assert_eq!(&partial, b"mes");
        assert!(!root.join("exported").exists());
        assert!(available(&root).is_err());
        fs::remove_file(root.join("exporting")).unwrap();
        let mut output = Vec::new();
        available(&root).unwrap();
        send(&root, &mut output, data).unwrap();
        assert_eq!(output, data);
        assert!(root.join("exported").is_file());
        assert!(!root.join("exporting").exists());
        assert!(available(&root).is_err());
        fs::remove_dir_all(&root).unwrap();
    }
}
