#!/usr/bin/env python3
"""Share selected or older saved VM bytes without rebuilding, switching or exposing the source."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

from boot import Serial


vm = Path(__file__).resolve().parents[1] / "nixith-vm"
members = {"generation.json", "bzImage", "initrd", "nit.lock"}
secret = b"private-neighbour-never-in-a-generation"
comment = b"personal-source-comment-only"


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(state):
    result = {}
    for item in state.rglob("*"):
        info = item.lstat()
        regular = stat.S_ISREG(info.st_mode)
        require(regular or stat.S_ISDIR(info.st_mode), item)
        result[item.relative_to(state)] = (info.st_ino, info.st_ctime_ns, info.st_mode, sha(item) if regular else None)
    return result


def compare(bundle, saved, work):
    info = bundle.lstat()
    require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077, "expected private bundle")
    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        require(members.issubset(names) and "__main__.py" in names and len(names) == len(set(names)), names)
        for name in names:
            require(name in members or (name.endswith(".py") and "/" not in name), name)
            data = archive.read(name)
            if name in members:
                require(hashlib.sha256(data).hexdigest() == sha(saved / name), (name, "generation mismatch"))
            for private in (os.fsencode(work), secret, comment):
                require(private not in data, (name, "private data in bundle"))
            del data


def boot(bundle, empty, qemu, hostname, hello):
    missing = str(empty / "missing")
    env = {"HOME": str(empty), "PATH": missing, "TMPDIR": str(empty), "QEMU": missing}
    argv = [sys.executable, "-I", bundle]
    before = bundle.stat()
    result = sp.run([*argv, "--check"], cwd=empty, env=env, capture_output=True, timeout=90)
    require(not result.returncode and b"Linux 7.4.0" in result.stdout and hostname.encode() in result.stdout,
            (result.stdout, result.stderr))
    require(not list(empty.iterdir()), "checking the bundle left files behind")
    env["QEMU"] = qemu
    process = sp.Popen(argv, cwd=empty, env=env, start_new_session=True,
                       stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(process)
    try:
        log = serial.wait(b"nixith> ", 240)
        require(b"NIXITH-TTY ninit " in log, log[-1000:])
        serial.wait_boot(timeout=90)
        args = Path(f"/proc/{process.pid}/cmdline").read_bytes().split(b"\0")
        require(b"-nic" in args and args[args.index(b"-nic") + 1] == b"none", args)
        require(not set(args).intersection({b"-netdev", b"-drive", b"-blockdev", b"-fsdev",
                                            b"-virtfs", b"-hda", b"-cdrom", b"-device"}), args)
        for flag in (b"-kernel", b"-initrd"):
            require(args[args.index(flag) + 1].startswith(b"/proc/self/fd/"), args)
        serial.command('test "$(uname -r)" = 7.4.0 && test "$(cat /proc/1/comm)" = ninit')
        serial.command(f'test "$(hostname)" = {hostname} && test "$(ls /sys/class/net)" = lo')
        serial.command("test ! -e /etc/nixith/source && test ! -e /etc/private.txt && ! command -v nix")
        listing = serial.command("nit list", timeout=90)
        expected = (b"hello\t2.12.3\n" if hello else b"") + b"ripgrep\t15.2.0\n"
        require(listing.partition(b"\n")[2].partition(b"__RESULT_0\n")[0] == expected, listing)
        serial.command('test "$(hello)" = "Hello, world!"' if hello else "! command -v hello")
        serial.command("rg -q '^ID=nixith$' /etc/os-release")
        serial.send("off")
        output, _ = process.communicate(timeout=90)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, "unclean shutdown")
        require(not list(empty.iterdir()), "running the bundle left files behind")
        after = bundle.stat()
        require(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns, "bundle changed")
    except BaseException:
        print(serial.data[-1800:].decode(errors="replace"))
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except sp.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)


def exercise(work):
    state = work / "private history"
    env = {**os.environ, "TMPDIR": str(work), "PYTHONDONTWRITEBYTECODE": "1"}
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(qemu, "set QEMU to a local qemu-system-x86_64 executable")
    env["QEMU"] = str(Path(qemu).absolute())

    def run(*args, reject=False):
        result = sp.run([vm, "--state", state, *args], cwd=work, env=env, capture_output=True, timeout=180)
        require((result.returncode > 0 if reject else not result.returncode) and b"Traceback" not in result.stderr,
                (args, result.returncode, result.stdout[-800:], result.stderr[-800:]))
        return result.stdout.decode()

    projects = work / "personal projects"
    projects.mkdir()
    for number in (1, 2):
        folder = projects / f"project {number}"
        entry = folder / "system.nith"
        run("init", folder)
        text = entry.read_text().replace('hostname = "nixith"', f'hostname = "packed-{number}"')
        if number == 2:
            text = text.replace("[ripgrep]", "[ripgrep, hello]")
        entry.write_text(text + "\n# " + comment.decode() + "\n")
        (folder / "etc/private.txt").write_bytes(secret)
        (folder / "private.txt").write_bytes(secret)
        require(f"Selected generation {number}" in run("apply", entry), "failed to save personal VM")

    projects.rename(work / "hidden projects")
    history = json.loads((state / "state.json").read_bytes())
    require(history["selected"] == 2 and len(history["entries"]) == 2, "wrong initial history")
    original = snapshot(state)
    for name in ("NIT_TREE", "NIT", "NINIT_TREE", "NITH", "ARCHIVES", "NIT_METADATA_CACHE",
                 "NIXITH_CATALOGS", "METADATA", "BUSYBOX", "KERNEL", "MODULES", "QEMU"):
        env[name] = str(work / "missing" / name)
    outputs = work / "готовые ВМ"
    outputs.mkdir()
    current, first = outputs / "active copy.pyz", outputs / "first copy.pyz"
    for number, bundle, flags in ((2, current, ()), (1, first, ("--generation", "1"))):
        output = run("pack", bundle, *flags)
        require(sha(bundle) in output and str(bundle) in output, output)
        compare(bundle, state / history["entries"][number - 1]["digest"], work)
        require(snapshot(state) == original, "pack changed the saved VM history")

    before = current.stat()
    run("pack", current, "--generation", "1", reject=True)
    require(before.st_ctime_ns == current.stat().st_ctime_ns, "replaced an existing bundle")
    alias = outputs / "dangling.pyz"
    alias.symlink_to(work / "never-created")
    run("pack", alias, reject=True)
    require(alias.is_symlink() and not alias.exists(), "followed an output symlink")
    run("pack", outputs / "unknown.pyz", "--generation", "3", reject=True)
    require(set(outputs.iterdir()) == {first, current, alias}, "unexpected published output")
    require(snapshot(state) == original, "a rejected command changed history")

    hidden = state.rename(work / "hidden history")
    empty = work / "empty"
    empty.mkdir()
    for number, bundle in ((2, current), (1, first)):
        boot(bundle, empty, str(Path(qemu).absolute()), f"packed-{number}", number == 2)
    require(snapshot(hidden) == original and not state.exists(), "standalone launch changed history")
    print("PASS two offline Linux 7.4.0 ninit generations, exact portable bytes, private inputs excluded,"
          " exclusive publication, isolated launches, history unchanged")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith pack ") as tmp:
        exercise(Path(tmp).resolve())
