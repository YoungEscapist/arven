#!/usr/bin/env python3
"""Exercise explicit Nith export, including optional packages and an interrupted poweroff."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import stat
import subprocess as sp
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]
vm = root / "nixith-vm"
preview = root / "preview"
reference = root / "configs/console"


def require(ok, why):
    if not ok:
        raise AssertionError(why)


def exercise(work, fish):
    env = {**os.environ, "TMPDIR": str(work), "NIXITH_CATALOGS": str(work / "registry")}
    if fish:
        env = {key: env[key] for key in ("HOME", "PATH", "TMPDIR", "NIXITH_CATALOGS")}
    else:
        for key in ("NIT_INDEX", "NIT_SIGNATURE", "NIT_PUBKEY"):
            env.pop(key, None)
    options = dict(cwd=work, env=env)

    def cli(*cmd, reject=False):
        result = sp.run(cmd, **options, capture_output=True, timeout=180)
        require((result.returncode > 0 if reject else not result.returncode)
                and b"Traceback" not in result.stderr, (cmd, result.stderr[-900:]))
        return result.stdout

    @contextmanager
    def guest(*args, fail="", force=False):
        cmd = [preview, "system", *args]
        if fish:
            cmd = ["fish", "-N", "-c", "exec $argv", *cmd]
        process = sp.Popen(cmd, **options, start_new_session=True, stdin=sp.PIPE,
                           stdout=sp.PIPE, stderr=sp.STDOUT)
        serial = Serial(process)

        def check(line, *needles):
            reply = serial.command(line, timeout=40)
            for needle in needles:
                require(needle.encode() in reply, (needle, reply[-500:]))
            return reply

        try:
            log = serial.wait(b"nixith> ", 90)
            require(b"NIXITH-TTY ninit " in log, log[-1000:])
            serial.wait_boot()
            check('test "$(uname -r)" = "7.4.0" && test "$(ls /sys/class/net)" = lo')
            check('test "$(cat /proc/1/comm)" = ninit && ! command -v nix')
            if "--export" in args:
                check('test "$(cat /sys/class/virtio-ports/vport0p1/name)" = org.nixith.export')
                check("commands", "nixith export")
            else:
                check("test ! -e /dev/vport0p1 && test ! -f /lib/nixith/export-drivers")
                check("! nixith help | grep -q export")
                check("! commands | grep -q 'nixith export'")
                check("! nixith export")
            yield check
            serial.send("busybox poweroff -f" if force else "off")
            output, _ = process.communicate(timeout=30)
            require(b"Kernel panic" not in output and b"Traceback" not in output, output[-1500:])
            if not force:
                require(b"NIXITH-SHUTDOWN" in output, output[-1000:])
            if fail:
                require(process.returncode and fail.encode() in output, output[-1100:])
            else:
                require(not process.returncode, output[-1100:])
        except BaseException:
            print(serial.data[-1700:].decode(errors="replace"))
            raise
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=12)

    project = work / "исходный проект"
    result = work / "сохранённый проект"
    entry = project / "system.nith"
    cli(vm, "init", project, "--optional", "which", "file")
    original = entry.read_text()
    require("[ripgrep] optional [file, which]" in original, original)
    cli(preview, "--export", result, reject=True)
    cli(preview, "system", "--export", result, "--check", reject=True)
    cli(preview, "system", "--export", result, "--network", reject=True)
    cli(preview, "system", "--export", project, reject=True)
    require(not result.exists(), "bad arguments created a new project")

    # Send more than a socket buffer and check the exact UTF-8 bytes after publication.
    extended = original + ("# длинный комментарий для проверки полноты передачи\n" * 8000)
    entry.write_text(extended)
    extra = 'service inspect { type = oneshot exec = ["pkg:file/file", "-Lb", "/profile/bin/rg"] log = "/run/file.log" }'
    expected = (extended.replace("[ripgrep] optional [file, which]", "[ripgrep, file] optional [which]")
                .replace("requires = [console]", "requires = [console, inspect]") + extra + "\n")
    with guest("--config", entry, "--export", result) as check:
        check("nit available", "file\tavailable", "which\tavailable")
        check("! command -v file && test ! -e /profile/bin/which")
        check("cd /etc/nixith/source && cp system.nith /tmp/base")
        check("! nixith export demo", "bundled")
        check("sed -i 's/\\[ripgrep\\] optional \\[file, which\\]/[ripgrep, file] optional [which]/;"
              "s/requires = \\[console\\]/requires = [console, inspect]/' system.nith")
        check("echo '" + extra + "' >>system.nith")
        check("! nixith export", "apply first")
        check("nixith plan", "+ file", "start inspect")
        check("nixith apply", "Service generation 2")
        check("cat /run/file.log", "ELF 64-bit", "x86-64")
        check("nixith export", "Export queued")
        check("! nixith export", "already exported")
        check("nixith rollback", "Package generation 1  Service generation 1")
        check("! command -v file")
        check("cp /tmp/base system.nith")
        require(not result.exists(), "premature project publication")
    saved = result / "system.nith"
    require(saved.read_bytes() == expected.encode(), "saved source differs from the exported revision")
    require(entry.read_text() == extended, "rewrote original project")
    require((result / "catalog.lock").read_bytes() == (project / "catalog.lock").read_bytes(),
            "export changed catalogue pins")
    for item in (result, *result.rglob("*")):
        require(stat.S_IMODE(item.stat().st_mode) == (0o700 if item.is_dir() else 0o600), item)
    require(b"Unchanged" in cli(vm, "lock", saved), "host cannot recover the optional selection")
    require(b"which\t2.25\toptional" in cli(vm, "packages", saved), "which became mandatory")
    with guest("--config", saved) as check:
        check("cat /run/file.log", "ELF 64-bit", "x86-64")
        check("svc status inspect", "State: started")
        check("nit available", "file\tinstalled", "which\tavailable")
        check("! command -v which")
        check("nit verify", "generation 1 verified")
    print("PASS optional file, applied service, saved revision, exact large UTF-8 input, offline second boot")

    demo = work / "demonstration"
    with guest("--export", demo) as check:
        check("cd /etc/nixith/source && cp system.nith /tmp/original")
        check("sed 's@\"catalog.lock\"@\"./catalog.lock\"@' /tmp/original >system.nith")
        check("! nixith export", "expected catalog.lock")
        check("sed 's/\\[ripgrep\\]/[ripgrep] optional [busybox]/' /tmp/original >system.nith")
        check("! nixith export", "offline medium")
        check("cp /tmp/original system.nith && test ! -e /run/nixith-system/exporting")
        check("! nixith export demo", "apply demo first")
        check("nixith apply demo", "Service generation 2")
        check("cat /run/report.log", "\n42\n")
        check("nixith export demo", "Export queued")
        require(not demo.exists(), "published before shutdown")
    require((demo / "system.nith").read_bytes() == (reference / "report.nith").read_bytes(),
            "wrong demo source")
    require(not (demo / "report.nith").exists(), "unexpected second source")
    cli(preview, "system", "--config", demo / "system.nith", "--check")
    print("PASS bundled demo saved to one new personal project")

    skipped = work / "skipped"
    with guest("--export", skipped) as check:
        check("nixith apply demo", "Service generation 2")
    require(not skipped.exists(), "saved a guest without the explicit command")
    with guest("--export", skipped, fail="incomplete project export", force=True) as check:
        check("nixith export", "Export queued")
    require(not skipped.exists(), "saved an interrupted session")
    require(set(work.iterdir()) == {project, result, demo, work / "registry"}, "unexpected host files")
    print("PASS no export by default, no publication after a forced poweroff")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fish", action="store_true", help="use prepared links from a clean Fish environment")
    args = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp).resolve(), args.fish)
