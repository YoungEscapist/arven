#!/usr/bin/env python3
"""Boot a diskless console, reject damaged releases, then switch to an offline update."""
import argparse
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import boot
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402

openssl = os.environ.get("OPENSSL", "openssl")


def checked_file(path, digest):
    if (not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not stat.S_ISREG(path.lstat().st_mode) or image.sha(path) != digest):
        raise ValueError(f"invalid local object {path.name}")
    return path


def release(base, candidate, cache, overlay):
    old = boot.check(base)
    new = boot.check(candidate)
    if (image.kernel_version(base / "bzImage") != old["kernel"]
            or image.kernel_version(candidate / "bzImage") != new["kernel"]
            or new["kernel"] != old["kernel"]
            or old["system"] != new["system"] or old["system"]["init"] != "ninit"):
        raise ValueError("this test needs two consoles on the same Linux 7.4 and ninit")
    for record in (old, new):
        if set(record["objects"]) != set(image.component_names):
            raise ValueError("incomplete or unexpected generation components")
    changed = {key for key, value in new["objects"].items() if old["objects"][key] != value}
    if changed != {"packages"}:
        raise ValueError("the candidate must change only the packages component")
    data = overlay / "update"
    local = overlay / "var/cache/nixith"
    data.mkdir()
    local.mkdir(parents=True)
    shutil.copyfile(base / "generation.json", local / "generation.json")
    for name in ("generation.json", "nit.lock"):
        shutil.copyfile(candidate / name, data / name)
    rows = [("base", image.sha(local / "generation.json")),
            ("current-lock", old["lock"]),
            ("generation", image.sha(data / "generation.json")),
            ("next-lock", new["lock"])]
    for key in ("kernel", *image.parts):
        digest = new["objects"][key]
        blob = checked_file(cache / digest, digest)
        shutil.copyfile(blob, (data if key in changed else local) / digest)
        rows.append((key, digest))
    rows.append(("initrd", new["initrd"]))
    text = "nixith-update-1\n" + "".join(f"{key}\t{value}\n" for key, value in rows)
    (data / "manifest").write_text(text)
    return old, new


def prepare(tmp, base, candidate, cache, *, trial=None):
    overlay = tmp / "overlay"
    overlay.mkdir()
    old, new = release(base, candidate, cache, overlay)
    fixtures = overlay / "fixtures"
    fixtures.mkdir()
    data = overlay / "update"

    def cli(*args):
        return sp.check_output([openssl, *args], timeout=15)

    def private(name):
        key = tmp / name
        cli("genpkey", "-algorithm", "ED25519", "-out", key)
        return key

    def sign(key, src, dst):
        cli("pkeyutl", "-sign", "-rawin", "-inkey", key, "-in", src, "-out", dst)

    # Only public information enters the overlay. OpenSSL creates fresh private
    # keys outside the CPIO input directory for each isolated test.
    key = private("ephemeral.pem")
    other = private("different.pem")
    try:
        spki = cli("pkey", "-in", key, "-pubout", "-outform", "DER")
        if len(spki) != 44 or spki[:-32] != bytes.fromhex("302a300506032b6570032100"):
            raise ValueError("expected an Ed25519 public key")
        public = tmp / "pinned.pub"
        public.write_bytes(spki[-32:])
        sign(key, data / "manifest", data / "manifest.sig")
        sign(other, data / "manifest", fixtures / "untrusted.sig")
        original = (data / "manifest").read_text()
        for case, altered in (
            ("wrong-base", original.replace(image.sha(base / "generation.json"), "0" * 64)),
            ("duplicate", original + original.splitlines()[1] + "\n"),
            ("wrong-aggregate", original.replace(new["initrd"], "0" * 64)),
        ):
            (fixtures / case).write_text(altered)
            sign(key, fixtures / case, fixtures / (case + ".sig"))
    finally:
        key.unlink()
        other.unlink()

    client = tmp / "nixith-update"
    extra_flags, env = ([], {})
    if trial is not None:
        extra_flags = ["--cfg", "trial_vm"]
        env = trial(tmp, overlay)
    sp.run([os.environ.get("RUSTC", "rustc"), "--edition=2021", "-O", "-Dwarnings",
            *shlex.split(os.environ.get("RUSTFLAGS", "")),
            *extra_flags, root / "update/client.rs", "-o", client], timeout=90, check=True,
           env={**os.environ, **env, "UPDATE_VERIFIER_KEY": str(public)})
    image.trusted_program(overlay, client, "bin/nixith-update")
    # The Nix build of libsodium carries its own RUNPATH for libpthread.
    # Limit this adjustment to the private copy of that trusted library.
    for library in (overlay / "lib/nixith").glob("libsodium.so.*"):
        library.chmod(0o755)
        image.run("patchelf", "--set-rpath", "/lib/nixith", library)
    if trial is None:
        binary = shutil.which(os.environ.get("KEXEC", "kexec"))
        if not binary:
            raise ValueError("kexec-tools is required as a guest payload")
        image.trusted_program(overlay, Path(binary), "bin/kexec")
        shutil.copy(root / "update/reject.sh", fixtures / "reject")
    extra = tmp / "payload.cpio"
    image.cpio(overlay, extra)
    combined = tmp / "initrd"
    with combined.open("xb") as out:
        for path in (base / "initrd", extra):
            with path.open("rb") as stream:
                shutil.copyfileobj(stream, out)
    print(f"Only packages changed. Reused {len(old['objects']) - 1} objects. "
          f"Offline update payload {sum(p.stat().st_size for p in data.iterdir())} bytes.",
          flush=True)
    return combined, old, new


def console(serial, meta):
    if b"NIXITH-TTY ninit " not in serial.wait(b"nixith> ", 60):
        raise RuntimeError("expected ninit serial console")
    serial.command('test "$(cat /proc/1/comm)" = ninit')
    serial.command(f'test "$(uname -r)" = "{meta["kernel"]}"')
    serial.command('! command -v nix && ! command -v nix-daemon && ! command -v nix-store')
    serial.command('test "$(busybox ls /sys/class/net)" = lo')
    serial.command('rg --no-config -q "^ID=nixith$" /etc/os-release')
    serial.command(f'echo "{meta["lock"]}  /profile/nit.lock" | busybox sha256sum -c -')
    output = serial.command("cat /proc/sys/kernel/random/boot_id")
    return re.search(rb"\n([a-f0-9-]{36})\n", output).group(1)


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="nixith-update-") as work:
        initrd, old, new = prepare(Path(work), args.base, args.candidate, args.cache)
        cmd = boot.machine(args.base, network=False)
        cmd[cmd.index("-initrd") + 1] = initrd
        cmd[cmd.index("-m") + 1] = "1024"
        cmd[cmd.index("-append") + 1] += " nixith.update-test=1"
        cmd += ["-smbios", "type=1,product=NixithOfflineUpdate"]
        p = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
        serial = boot.Serial(p)
        verbose = args.verbose
        try:
            before = console(serial, old)
            serial.command('! command -v hello')
            serial.command('test ! -e /profile/bin/hello')
            rejected = serial.command('/fixtures/reject', 60)
            if b"NIXITH-UPDATE-REJECTIONS-OK" not in rejected:
                raise RuntimeError("missing rejection marker")
            print("NIXITH-UPDATE-REJECTIONS-OK", flush=True)
            serial.command('nixith-update verify')
            serial.command('test "$(cat /sys/kernel/kexec_loaded)" = 0')
            serial.send("exec /bin/nixith-update activate")
            serial.wait(b"NIXITH-UPDATE-LOADED", 60)
            after = console(serial, new)
            if before == after:
                raise RuntimeError("boot ID unchanged")
            serial.command('rg -q "nixith.updated=1" /proc/cmdline')
            serial.command('test ! -e /update && test ! -e /bin/nixith-update')
            serial.command('test "$(hello)" = "Hello, world!"')
            serial.command('svc status boot | busybox grep -q "State: started"')
            serial.send("off")
            output, _ = p.communicate(timeout=18)
            serial.data += output
            if (p.returncode or b"NIXITH-SHUTDOWN" not in serial.data
                    or b"Kernel panic" in serial.data or b"console failed" in serial.data):
                raise RuntimeError("unclean shutdown")
            print("NIXITH-UPDATE-OK: new boot ID, new lock, hello and rg on " + new["kernel"])
        except BaseException:
            verbose = True
            raise
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=10)
            if verbose:
                print(serial.data.decode(errors="replace"), file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--cache", type=Path, default=root / "build/objects")
    parser.add_argument("--verbose", action="store_true")
    exercise(parser.parse_args())
