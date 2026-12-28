#!/usr/bin/env python3
"""Move a personal Nith project from ARM64 to x86_64 and back, booting both results."""
import os
from pathlib import Path
import signal
import stat
import subprocess as sp
import sys
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]
source = root / "configs/arm64/report.nith"
names = ("system.nith", "catalog.lock", "etc/os-release", "etc/passwd", "etc/group", "etc/motd", "etc/hosts")


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def project(folder, expected):
    require({p.relative_to(folder).as_posix() for p in folder.rglob("*")} == {*names, "etc"}, folder)
    for path in (folder, folder / "etc"):
        require(path.lstat().st_mode == stat.S_IFDIR | 0o700, path)
    for name in names:
        path = folder / name
        require(path.lstat().st_mode == stat.S_IFREG | 0o600 and path.read_bytes() == expected[name], path)


def boot(folder, arch, env):
    profile = "arm64" if arch == "aarch64" else "system"
    cmd = [root / "preview", profile, "--config", folder.name + "/system.nith"]
    proc = sp.Popen(cmd, cwd=folder.parent, env=env, start_new_session=True,
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", 180)
        require(b"Personal Nith system in RAM" in log and b"NIXITH-TTY ninit " in log, log[-1000:])
        serial.wait_boot(timeout=90)
        check = serial.command
        check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(hostname)" = nixith-arm64 && test "$(ls /sys/class/net)" = lo')
        check('test ! -e /dev/vport0p1 && ! ls /sys/block | busybox grep -Ev "^(loop|ram|zram)[0-9]+$"')
        check(f'test "$(head -n1 /profile/nit.lock | cut -f4)" = {arch}-linux')
        require(b"State: started" in check("svc status report"), "report did not start")
        check('test "$(hello)" = "Hello, world!" && test "$(cat /run/report.log)" = "Hello, world!"')
        verified = check("nit verify", timeout=120)
        require(b"generation 1 verified, 9 store paths" in verified, verified)
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(not proc.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in output,
                output[-1000:])
    except BaseException:
        sys.stderr.buffer.write(serial.data[-1800:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)


def exercise(work):
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work), NIXITH_CATALOGS=str(work / "absent"))
    for name in ("NIXITH_ARM_TOOLS", "NIXITH_ARM_PROGRAMS", "NIT_TREE", "NINIT_TREE", "NIT_OFFLINE",
                 "NITH", "NIT", "ARCHIVES", "METADATA", "NIT_METADATA_CACHE", "NIXITH_CLIENT"):
        if name in env:
            env[name] = str(Path(env[name]).absolute())
    for name in ("NIT_INDEX", "NIT_PUBKEY", "NIT_SIGNATURE"):
        env.pop(name, None)
    original = {name: (source if name == "system.nith" else source.parent / name).read_bytes() for name in names}
    native = {**original, "system.nith": original["system.nith"].replace(b'"aarch64-linux"', b'"x86_64-linux"'),
              "catalog.lock": (root / "configs/console/catalog.lock").read_bytes()}
    x86, arm = work / "перенос x86", work / "обратно ARM64"
    entry = source
    for folder, arch, expected in ((x86, "x86_64", native), (arm, "aarch64", original)):
        # No Nix binaries or local package registry are needed for either conversion.
        sp.run([sys.executable, root / "nixith-vm", "retarget", entry, folder.name,
                "--system", arch + "-linux", "--no-nix"], cwd=work, check=True, timeout=90,
               env={**env, "PATH": str(work / "no-tools")})
        project(folder, expected)
        boot(folder, arch, env)
        entry = folder / "system.nith"
    project(x86, native)
    project(arm, original)
    require(set(work.iterdir()) == {x86, arm}, list(work.iterdir()))
    print("PASS ARM64 → x86_64 → ARM64, no Nix, seven identical files after round trip,"
          " Linux 7.4.0 ninit, verified hello and report on both platforms")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith retarget ") as tmp:
        exercise(Path(tmp).resolve())
