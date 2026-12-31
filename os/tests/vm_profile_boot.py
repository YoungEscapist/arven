#!/usr/bin/env python3
"""Check explicitly selected Nith startup, recovery and draft-only user sessions."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import tempfile

from vm_profile_session import Serial, arm, machine, require, root, unprivileged
from vm_profile_tools import sha
from vm_user_packages import lines, services


APPLIED = b"NIXITH-PROFILE-APPLIED"
FAILED = b"NIXITH-PROFILE-FAILED"
UNKNOWN = b"nixithNoSuchPackage73041"


def profile(case):
    # A non-default result distinguishes the host declaration from the bundled demo.
    template = (root / "configs/user/report.nith").read_bytes()
    valid = "# Личный профиль\r\n".encode() + template.replace(b"6 * 7", b"100 - 37")
    if case == "failed":
        return valid.replace(b"pkg:jq/jq", b"/bin/false"), valid
    if case == "invalid":
        return valid.replace(b"ripgrep, jq", b"ripgrep, jq, " + UNKNOWN), valid
    return valid, valid


def check_startup(log, case):
    require(b"NIXITH-INIT ninit " in log and b"UID 1000" in log, log[-1600:])
    require(log.count(APPLIED) == int(case == "happy"), log[-1600:])
    require(log.count(FAILED) == int(case in ("failed", "invalid")), log[-1600:])
    if case == "failed":
        require(b"restored previous selections" in log, log[-1600:])


def session(serial, arch, case, original, valid):
    def check(cmd, *, timeout=180):
        return serial.command(cmd, timeout=timeout)

    def draft(expected):
        digest = hashlib.sha256(expected).hexdigest()
        require(lines(check, "busybox sha256sum profile.nith") == [digest + "  profile.nith"],
                "the guest changed the supplied profile")

    def selection(active):
        wanted = ["hello", "jq", "ripgrep"] if active else ["hello", "ripgrep"]
        names = [row.split("\t")[0] for row in lines(check, "nit list")]
        require(names == wanted, names)
        check("nit verify")
        check("busybox cmp /tmp/system.lock /profile/nit.lock && test ! -e /profile/bin/jq")
        if active:
            check('test "$(command -v jq)" = "$personal/bin/jq" && jq --version')
            check('test "$(cat report.log)" = 63 && test "$(wc -l <report.log)" = 1')
            check('test "$(busybox stat -c %u report.log)" = 1000')
        else:
            check('! command -v jq && test ! -e "$personal/bin/jq" && ! svc status report')
            check('busybox cmp "$personal/nit.lock" /tmp/system.lock')

    serial.wait_boot(timeout=90)
    check(f'test "$(uname -mr)" = "7.4.0 {arch}" && test "$(cat /proc/1/comm)" = ninit')
    check('test "$(id -un)" = demo && test "$HOME" = /home/demo && test "$PWD" = "$HOME"')
    check('test "$(ls /sys/class/net)" = lo && ! command -v home')
    check("test ! -e /dev/vport0p1 && test ! -e /etc/nixith/home.seed && test ! -e /bin/home")
    check("test ! -w /run/ninitctl && test ! -w /profile/nit.lock && test ! -w /nix/store")
    check('test "$(nixith source)" = /home/demo/profile.nith && test -w profile.nith')
    check('test ! -e private.txt && test ! -e catalog.lock && test ! -e /run/report.log')
    check("personal=/run/user/1000/nit/profile && busybox cp /profile/nit.lock /tmp/system.lock")
    check(f'test "$(busybox head -n1 "$personal/nit.lock" | busybox cut -f4)" = {arch}-linux')
    unprivileged(check("cat /proc/$$/status"))
    draft(original)
    worker = services(check, report=case == "happy")
    unprivileged(check(f"cat /proc/{worker}/status"))
    if case != "happy":
        selection(False)
        require(b"no pending change" in check("nixith recover"), "unresolved boot transaction")
        if case == "failed":
            # The oneshot failed after jq was selected. Its log may exist but must be empty.
            check("test ! -s report.log")
            check("busybox sed -i 's|/bin/false|pkg:jq/jq|' profile.nith")
        else:
            check("test ! -e report.log")
            if case == "invalid":
                check(f"busybox sed -i 's/, {UNKNOWN.decode()}//' profile.nith")
        draft(valid)
        plan = check("nixith plan")
        require(b"+ jq" in plan and b"start report" in plan, plan)
        check("! command -v jq && test ! -s report.log")
        services(check, worker)
        check("nixith apply")
    services(check, worker, report=True)
    selection(True)
    # The explicit application must be idempotent even after an automatic one.
    check("nixith apply")
    check('test "$(cat report.log)" = 63 && test "$(wc -l <report.log)" = 1')
    services(check, worker, report=True)
    check("nixith rollback")
    selection(False)
    services(check, worker)
    draft(valid)


def standalone_inputs(work, archive, binary, arch):
    """Expose just the trusted .pyz, one emulator and the personal draft."""
    bundle = work / "trusted user session.pyz"
    shutil.copyfile(archive, bundle)
    tools = work / "tools"
    tools.mkdir()
    name = f"qemu-system-{arch}"
    source = Path(binary).resolve(strict=True)
    if source.is_relative_to(root):
        # The project's ARM emulator wrapper uses its sibling bin/ and lib/.
        # Copy that small runtime so the archive cannot find the checkout via PATH.
        shutil.copy2(source, tools / name)
        if arch == "aarch64" and (source.parent / "bin" / name).is_file():
            (tools / "bin").mkdir()
            shutil.copy2(source.parent / "bin" / name, tools / "bin" / name)
            shutil.copytree(source.parent / "lib", tools / "lib")
    else:
        (tools / name).symlink_to(source)
    if arch == "aarch64" and (dirname := shutil.which("dirname")):
        (tools / "dirname").symlink_to(Path(dirname).resolve(strict=True))
    require(all(not p.resolve().is_relative_to(root) for p in tools.rglob("*") if p.is_symlink()),
            "test emulator refers to the project")
    return bundle, tools


def exercise(work, target, case, archive, *, standalone=False):
    arch = target.removesuffix("-linux")
    native = target == arm.TARGET
    binary = shutil.which(arm.local_qemu(root) if native else os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, f"set QEMU for {target}")
    empty = work / "empty"
    empty.mkdir()
    folder = work / "personal files"
    folder.mkdir()
    path = folder / "службы.nith"
    original, valid = profile(case)
    path.write_bytes(original)
    path.chmod(0o600)
    (folder / "private.txt").write_text("never copy")
    (folder / "catalog.lock").write_text("untrusted neighbour")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    if archive is not None:
        digest = sha(archive)
    if standalone:
        bundle, tools = standalone_inputs(work, archive, binary, arch)
        require(sha(bundle) == digest, "inconsistent trusted archive copy")
        env = dict(HOME=str(empty), TMPDIR=str(empty), PATH=str(tools))
        command = [sys.executable, "-I", bundle, "--system", target]
    else:
        # In local mode the launcher reads a supplied archive only as data.
        env = dict(os.environ, HOME=str(empty), TMPDIR=str(empty), PYTHONDONTWRITEBYTECODE="1")
        env["QEMU_AARCH64" if native else "QEMU"] = str(Path(binary).absolute())
        command = [sys.executable, root / "preview", "user", "--system", target]
        if archive is not None:
            command += ["--archive", archive]
        elif case == "manual":
            command.append("--packages")
    command += ["--config" if case == "manual" else "--boot-profile", path]
    entries = set(work.rglob("*"))
    proc = sp.Popen(command, cwd=empty, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        log = serial.wait(b"nixith> ", timeout=240)
        check_startup(log, case)
        accel = machine(proc.pid, False, arch)
        info = Path("/proc") / str(proc.pid)
        args = (info / "cmdline").read_bytes()
        if b"-accel" not in args.split(b"\0"):
            child, = (info / "task" / str(proc.pid) / "children").read_text().split()
            args = (info.parent / child / "cmdline").read_bytes()
        require(os.fsencode(folder) not in args and (archive is None or os.fsencode(archive) not in args),
                "private input path passed through to QEMU")
        if standalone:
            require(os.fsencode(bundle) not in args and set(work.rglob("*")) == entries,
                    "archive path in QEMU arguments or unexpected files during startup")
        session(serial, arch, case, original, valid)
        serial.send("off")
        output, _ = proc.communicate(timeout=90)
        require(proc.returncode == 0 and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in serial.data + output,
                output[-1200:])
    except BaseException:
        sys.stderr.buffer.write(serial.data[-2600:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    require(not any(empty.iterdir()) and set(work.rglob("*")) == entries, "unexpected files on the host")
    if standalone:
        require(digest == sha(bundle), "modified standalone archive copy")
    require(before == {p.name: p.read_bytes() for p in folder.iterdir()}, "modified host inputs")
    if archive is not None:
        require(digest == sha(archive), "modified input archive")
    launcher = "standalone" if standalone else "preview"
    print(f"PASS {launcher} {accel} {arch} {case}, report 63 once, worker preserved, rollback and clean shutdown")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", choices=("x86_64-linux", arm.TARGET), default="x86_64-linux")
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--standalone", action="store_true",
                        help="execute a trusted --archive in isolated Python, without the local launcher")
    parser.add_argument("--case", choices=("happy", "failed", "invalid", "manual"), default="happy")
    opt = parser.parse_args()
    if opt.standalone and opt.archive is None:
        parser.error("--standalone requires a trusted --archive")
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith boot profile ") as tmp:
        exercise(Path(tmp).resolve(), opt.system, opt.case, opt.archive.absolute() if opt.archive else None,
                 standalone=opt.standalone)
