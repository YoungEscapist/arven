#!/usr/bin/env python3
"""Exercise a personal project without writing the user's selection or sharing files with QEMU."""
import mmap
import os
from pathlib import Path
import signal
import stat
import subprocess as sp
import tempfile

from boot import Serial
import image
import vm_diff


root = Path(__file__).resolve().parents[1]
preview = root / "preview"
vm = root / "nixith-vm"


def require(ok, why):
    if not ok:
        raise AssertionError(why)


def exercise(work):
    env = {**os.environ, "TMPDIR": str(work)}
    directory = work / "мой проект"
    state = work / "history"
    host = [vm, "--state", state]

    def run(*cmd, reject=False, error=""):
        result = sp.run(cmd, cwd=work, env=env, capture_output=True, timeout=90)
        require((result.returncode > 0 if reject else not result.returncode)
                and error.encode() in result.stderr and b"Traceback" not in result.stderr,
                (cmd, result.returncode, result.stderr[-800:]))
        return result.stdout.decode()

    path = directory / "system.nith"
    require(run(*host, "init", directory.name).strip() == str(path), "wrong init entry")
    require(not state.exists(), "init changed VM history")
    expected = {"system.nith", "catalog.lock", "etc", "etc/hosts", "etc/passwd",
                "etc/motd", "etc/group", "etc/os-release"}
    require({str(p.relative_to(directory)) for p in directory.rglob("*")} == expected,
            "unexpected project file")
    for item in (directory, *directory.rglob("*")):
        require(stat.S_IMODE(item.stat().st_mode) == (0o700 if item.is_dir() else 0o600), item)
    entry = path.rename(directory / "personal.nith")
    original = entry.read_text()
    run(*host, "init", directory.name, reject=True, error="choose a new")
    require(not path.exists() and entry.read_text() == original, "init overwrote an existing directory")
    link = work / "link"
    link.symlink_to(work / "absent")
    run(*host, "init", link, reject=True, error="choose a new")
    require(link.is_symlink() and not link.exists(), "followed an output symlink")
    link.unlink()
    cmd = [preview, "system", "--config", entry.relative_to(work)]
    require(run(*cmd, "--source").strip() == str(entry), "wrong personal entry")
    run(*cmd, "--network", reject=True, error="offline")
    (directory / "extra.nith").write_text("target extra {}")
    (directory / "etc/other").write_text("private data")
    for invalid, error in (
            (original.replace("init = ninit", "init = dinit"), "init = ninit"),
            (original.replace('"/bin/console"', '"/bin/off"'), "keep the console"),
            (original.replace("requires = [console]", "requires = []"), "keep the console"),
            (original.replace('"hosts"', '"other"'), "other"),
            (original.replace("[ripgrep]", "[ripgrep, busybox]"), "offline medium"),
            (original + '\nimport "extra.nith"\n', "extra.nith")):
        entry.write_text(invalid)
        run(*cmd, "--check", reject=True, error=error)

    entry.write_text(original)
    catalog = directory / "catalog.lock"
    pins = catalog.read_bytes()
    catalog.write_bytes(pins.replace(b"busybox\t1.37.0", b"busybox\t9.99.9"))
    run(*cmd, "--check", reject=True)
    catalog.write_bytes(pins)
    for name in ("catalog.lock", "etc", "etc/motd", entry.name):
        item = directory / name
        original_path = item.rename(work / "real")
        item.symlink_to(original_path)
        run(*cmd, "--check", reject=True)
        item.unlink()
        original_path.rename(item)
    text = directory / "etc/hosts"
    old = text.read_bytes()
    text.unlink()
    os.mkfifo(text)
    run(*cmd, "--check", reject=True, error="regular file")
    text.unlink()
    text.write_bytes(old)
    with entry.open("wb") as stream:
        stream.truncate(2 * 1024 * 1024 + 1)
    run(*cmd, "--check", reject=True, error="regular file")

    config = original.replace('"nixith"', '"my-nixith"').replace('[ripgrep]', '[ripgrep, hello]')
    entry.write_text(config + "\n# Personal entry only\n")
    (directory / "report.nith").write_text("never include the ambient demo")
    (directory / "etc/motd").write_text("Personal console\n")
    details = run(*cmd, "--check")
    require(str(entry.relative_to(work)) in details and "my-nixith" in details and "hello 2." in details,
            details)
    before = {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    objects = root / "build/objects"
    seen = set(objects.iterdir()) if objects.exists() else set()

    child = sp.Popen(cmd, cwd=work, env=env, start_new_session=True,
                     stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(child)
    try:
        log = serial.wait(b"nixith> ", 60)
        require(b"Personal Nith system in RAM" in log and b"Personal console" in log
                and b"plan demo" not in log, log[-1000:])
        check = serial.command
        check('test "$(hostname)" = my-nixith && test "$(uname -r)" = 7.4.0')
        check('test "$(cat /proc/1/comm)" = ninit && test "$(ls /sys/class/net)" = lo')
        check('test "$(hello)" = "Hello, world!" && ! command -v jq')
        check('cd /etc/nixith/source && test "$(nixith source)" = "$PWD/system.nith"')
        check("test ! -e /etc/other && test ! -e etc/other && test ! -e extra.nith && test ! -e report.nith")
        check("rg -q 'Personal entry only' system.nith")
        check("! commands | grep -q 'plan demo'")
        check("! nixith help | grep -q 'plan demo'")
        require(b"bundled preview" in check("! nixith plan demo"), "unannounced missing demo")
        check('console=$$; nixith plan')
        check("sed -i -e 's/ripgrep, hello/ripgrep, hello, jq/' "
              "-e 's/requires = \\[console\\]/requires = [console, sum]/' system.nith")
        check("echo 'service sum { type = oneshot exec = [\"pkg:jq/jq\", \"-n\", \"40 + 3\"] "
              "log = \"/run/sum.log\" }' >> system.nith")
        proposal = check("nixith plan")
        require(b"+ jq" in proposal and b"start sum" in proposal, proposal)
        check("nixith apply")
        check('test "$(cat /run/sum.log)" = 43 && nit verify')
        check("nixith rollback")
        check('test "$console" = "$$" && ! command -v jq && test "$(hello)" = "Hello, world!"')
        serial.send("off")
        output, _ = child.communicate(timeout=18)
        require(not child.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in output,
                "unclean shutdown")
    except BaseException:
        print(serial.data[-1800:].decode(errors="replace"))
        raise
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            child.wait(timeout=10)
    require(before == {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}, "host project changed")
    require(set(work.iterdir()) == {directory}, "temporary files or history survived the preview")
    require((set(objects.iterdir()) if objects.exists() else set()) == seen, "preview wrote to shared cache")
    # Only an explicit apply may publish a generation. It uses compiled files only.
    require("Selected generation 1" in run(*host, "apply", entry), "could not save a separate image")
    require(run(*host, "source").strip() == str(entry), "wrong saved source")
    require("my-nixith" in run(*host, "status"), "personal selection lost")
    archive, = state.glob("*/initrd")
    with archive.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for needle in (b"Personal entry only", b"never include the ambient demo"):
            require(data.find(needle) < 0, "personal content in saved image")
        # The interactive guide mentions a source path for public examples.
        # Check actual archive member names separately from the text above.
        offset = 0
        for layer in image.parts:
            for name, _, _, end in vm_diff.records(data, offset):
                if name is None:
                    offset = end
                    break
                require(not name.startswith(b"etc/nixith/source/"), (layer, name))
        require(offset == len(data), "unparsed archive data")
    print("PASS private project, filtered inputs, edited hostname, sum 43, paired rollback, separate saved image")


if __name__ == "__main__":
    if not os.getuid():
        raise SystemExit("run as a normal user")
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work))
