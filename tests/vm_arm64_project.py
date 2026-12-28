#!/usr/bin/env python3
"""Check an editable ARM64 project from an ordinary shell outside the repository."""
import hashlib
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile

from boot import Serial

root = Path(__file__).resolve().parents[1]
vm = root / "nixith-vm"
preview = root / "preview"


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def exercise(work):
    folder = work / "личная система"
    entry = folder / "system.nith"
    relative = entry.relative_to(work)
    env = dict(os.environ, HOME=str(work), TMPDIR=str(work), NIXITH_CATALOGS=str(work / "no-extra-index"))
    for name in ("NIXITH_ARM_TOOLS", "NIXITH_ARM_PROGRAMS", "NITH", "NIT", "ARCHIVES", "METADATA"):
        if name in env:
            env[name] = str(Path(env[name]).absolute())

    def run(*cmd):
        return sp.check_output(cmd, env=env, cwd=work, timeout=60, text=True)

    def inputs():
        return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).digest()
                for p in folder.rglob("*") if p.is_file()}

    run(vm, "init", folder, "--system", "aarch64-linux", "--optional", "hello")
    entry.write_text(entry.read_text().replace('hostname = "nixith-arm64"', 'hostname = "local-arm"') +
                     "\n# private arm64 project\n")
    (folder / "report.nith").write_text("must not be copied\n")
    (folder / "random.key").write_text("must not be copied\n")
    (folder / "etc/other").write_text("must not be copied\n")
    (folder / "etc/motd").write_text("LOCAL-ARM-BOOT\n")
    require("Unchanged" in run(vm, "lock", relative), "unexpected lock change")
    require("hello\t2.12.3\toptional" in run(vm, "packages", relative), "wrong available selection")
    require("Verified 9 paths" in run(vm, "fetch", "--offline", relative), "incomplete local cache")
    cmd = [preview, "arm64", "--config", relative]
    require(run(*cmd, "--source").strip() == str(entry), "wrong entry")
    require("hostname = local-arm" in run(*cmd, "--check"), "profile ignored hostname")
    before = inputs()
    expected = before[Path("system.nith")].hex()
    proc = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True,
                    cwd=work, env=env)
    serial = Serial(proc)

    def check(cmd, *needles):
        result = serial.command(cmd, timeout=90)
        for text in needles:
            require(text.encode() in result, (text, result))

    try:
        boot = serial.wait(b"nixith> ", 90)
        require(b"Personal Nith system in RAM" in boot and b"LOCAL-ARM-BOOT" in boot, boot[-600:])
        serial.wait_boot()
        check('test "$(uname -mr)" = "7.4.0 aarch64" && test "$(hostname)" = local-arm')
        check('test "$(cat /proc/1/comm)" = ninit && test "$(ls /sys/class/net)" = lo')
        check('cd /etc/nixith/source && test "$(nixith source)" = "$PWD/system.nith"')
        check("busybox sha256sum system.nith", expected)
        check("test ! -e random.key && test ! -e report.nith && test ! -e etc/other && test ! -e /etc/other")
        check("! commands | grep -q 'apply demo'")
        check("! nixith apply demo")
        check("nit verify", "generation 1 verified, 8 store paths")
        check("! command -v hello && cp system.nith /tmp/original")
        check("sed -e 's/\\[ripgrep\\] optional \\[hello\\]/[ripgrep, hello]/' "
              "-e 's/requires = \\[console\\]/requires = [console, greeting]/' /tmp/original >system.nith")
        check("echo 'service greeting { type = oneshot exec = [\"pkg:hello/hello\"] "
              "log = \"/run/greeting.log\" }' >> system.nith")
        check("nixith plan", "+ hello", "start greeting")
        check("nixith apply", "Package generation 2  Service generation 2")
        check('test "$(cat /run/greeting.log)" = "Hello, world!" && hello')
        check("nit verify", "generation 2 verified, 9 store paths")
        check("nixith rollback", "Package generation 1  Service generation 1")
        check("! command -v hello && ! svc status greeting")
        check("nit verify", "generation 1 verified, 8 store paths")
        serial.send("off")
        output, _ = proc.communicate(timeout=20)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output, output[-1000:])
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    require(inputs() == before and list(work.iterdir()) == [folder], "host project or workspace changed")
    print("PASS personal ARM64 generation, guarded file set, native hello service, rollback and cleanup")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
