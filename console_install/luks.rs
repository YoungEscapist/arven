//! Guest-only LUKS2 lifecycle. Credentials go to cryptsetup on a private
//! pipe, never through an argument, a file in the initrd or an environment variable.
use super::{device::Disk, hex, layout::Layout, secret, uuid, Id};
use std::fs::File;
use std::io::{self, Error};
use std::os::unix::fs::FileExt;
use std::path::Path;
use std::process::{Command, Stdio};
use std::thread;
use std::time::Duration;

const PROGRAM: &str = "/bin/cryptsetup";
const NAME: &str = "nx-state";

pub fn identifier(mut id: Id) -> String {
    id[0] ^= 0x20;
    uuid(id)
}

fn check_header(header: &[u8; 208], id: Id) -> io::Result<()> {
    // Primary LUKS2 header, version in network order, fixed-size UUID field.
    // cryptsetup is still responsible for parsing and validating all metadata.
    if header[..8] != *b"LUKS\xba\xbe\0\x02"
        || &header[168..204] != identifier(id).as_bytes()
        || header[204..].iter().any(|b| *b != 0)
    {
        return Err(Error::other("missing or unexpected LUKS2 header"));
    }
    Ok(())
}

fn inspect(file: &File, id: Id) -> io::Result<()> {
    let mut header = [0; 208];
    file.read_exact_at(&mut header, 0)?;
    check_header(&header, id)
}

fn invoke(mut command: Command, pass: &secret::Password) -> io::Result<bool> {
    let mut child = command
        .args(["--key-file=-", "--batch-mode", "--type", "luks2"])
        .env_clear()
        .env("PATH", "/bin")
        .env("LC_ALL", "C")
        .stdin(Stdio::piped())
        .spawn()?;
    let write = pass.write_to(child.stdin.take().expect("piped stdin"));
    let status = child.wait()?;
    if !status.success() {
        if status.code() == Some(2) {
            return Ok(false);
        }
        return Err(Error::other(format!("cryptsetup failed ({status})")));
    }
    write?;
    Ok(true)
}

fn open(path: &Path, pass: &secret::Password) -> io::Result<bool> {
    let mut cmd = Command::new(PROGRAM);
    cmd.arg("open").arg(path).arg(NAME).args(["--tries", "1"]);
    invoke(cmd, pass)
}

pub fn format(disk: &Disk, gpt: &Layout, id: Id, pass: secret::Password) -> io::Result<()> {
    let (path, file) = disk.data(gpt)?;
    let mut command = Command::new(PROGRAM);
    command.arg("luksFormat").arg(&path).args([
        "--label",
        "NXDATA",
        "--uuid",
        &identifier(id),
        "--cipher",
        "aes-xts-plain64",
        "--key-size",
        "512",
        "--sector-size",
        "512",
        "--pbkdf",
        "argon2id",
        "--pbkdf-memory",
        "131072",
        "--pbkdf-parallel",
        "2",
        "--iter-time",
        "2000",
    ]);
    if !invoke(command, &pass)? {
        return Err(Error::other("could not initialize LUKS2"));
    }
    inspect(&file, id)?;
    let (_, guard) = disk.data(gpt)?;
    inspect(&guard, id)?;
    if !open(&path, &pass)? {
        return Err(Error::other("could not reopen the new LUKS2 container"));
    }
    drop(pass);
    super::create("/run/nx-mapped", &hex(id))
}

pub fn unlock(disk: &Disk, gpt: &Layout, id: Id) -> io::Result<bool> {
    let (path, file) = disk.data(gpt)?;
    inspect(&file, id)?;
    println!("\x1b[2J\x1b[H\x1b[1;36mNixithOS Next   /   Linux 7.4.0   /   LUKS2\x1b[0m");
    println!(
        "Unlock {} for your home, profile and local account. Keyboard: US.",
        disk.name
    );
    for _ in 0..3 {
        match secret::unlock_disk() {
            Ok(Some(pass)) => {
                let (_, guard) = disk.data(gpt)?;
                inspect(&guard, id)?;
                if open(&path, &pass)? {
                    drop(pass);
                    super::create("/run/nx-mapped", &hex(id))?;
                    return Ok(true);
                }
            }
            Ok(None) => return Ok(false),
            Err(_) => (),
        }
        println!("Disk unlock failed.");
        thread::sleep(Duration::from_secs(2));
    }
    Err(Error::other("too many disk unlock attempts"))
}

pub fn close() -> io::Result<()> {
    super::checked(Command::new(PROGRAM).args(["close", NAME]), "close LUKS2")?;
    std::fs::remove_file("/run/nx-mapped")
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn wrong_version_identity_and_incomplete_header_fail_closed() {
        let id = [1u8; 16];
        let mut header = [0; 208];
        assert!(check_header(&header, id).is_err());
        header[..8].copy_from_slice(b"LUKS\xba\xbe\0\x02");
        header[168..204].copy_from_slice(identifier(id).as_bytes());
        assert!(check_header(&header, id).is_ok());
        assert!(check_header(&header, [2u8; 16]).is_err());
        header[7] = 1;
        assert!(check_header(&header, id).is_err());
    }
}
