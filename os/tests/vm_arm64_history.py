#!/usr/bin/env python3
"""Check ARM64 and x86_64 in one private VM history, including an offline handoff."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile
import zipfile

from boot import Serial
import arm64_runtime as runtime
import vm_diff

root = Path(__file__).resolve().parents[1]
vm = root / "nixith-vm"


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def isolated(work):
    env = dict(PATH=os.environ["PATH"], HOME=str(work), TMPDIR=str(work),
               QEMU_AARCH64=runtime.local_qemu(root))
    for key in ("NIT", "NITH", "NITH_HOST", "NIT_TREE", "NINIT_TREE", "ARCHIVES", "METADATA",
                "NIXITH_ARM_TOOLS", "NIXITH_ARM_PROGRAMS"):
        env[key] = str(work / "absent")
    return env


def boot(cmd, work, env):
    proc = sp.Popen(cmd, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE,
                    stderr=sp.STDOUT, start_new_session=True)
    console = Serial(proc)
    try:
        log = console.wait(b"nixith> ", 60)
        require(b"NIXITH-TTY ninit " in log, log[-500:])
        console.wait_boot()
        console.command('test "$(hostname)" = private-arm && test "$(uname -mr)" = "7.4.0 aarch64"')
        console.command("test ! -e /etc/nixith/source && ! command -v nixith")
        console.command('test "$(ls /sys/class/net)" = lo && test -z "$(ls /sys/block)"')
        console.command("nit verify", 90)
        console.command('! command -v hello && nit install hello && test "$(hello)" = "Hello, world!"', 90)
        console.command("nit rollback && ! command -v hello", 90)
        console.send("off")
        output, _ = proc.communicate(timeout=20)
        require(not proc.returncode and b"NIXITH-SHUTDOWN" in output, output[-1000:])
    except BaseException:
        sys.stderr.buffer.write(console.data[-1800:])
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def exercise_saved(work):
    history = work / "state"
    selected = (history / "state.json").read_bytes()
    info = json.loads(selected)
    record = info["entries"][info["selected"] - 1]
    require(not Path(record["source"]).exists(), "project should be unavailable")
    saved = history / record["digest"]
    bundle = work / "private.pyz"
    with zipfile.ZipFile(bundle) as archive:
        data = archive.read("generation.json")
        require(hashlib.sha256(data).hexdigest() == record["digest"], "packed the wrong generation")
        for name in runtime.LIMITS:
            with archive.open(name) as packed:
                require(hashlib.file_digest(packed, "sha256").hexdigest() == runtime.sha(saved / name), name)
        payload = archive.read("initrd")
        for forbidden in (b"NEVER_INCLUDE_ARM_HOST_TEXT", os.fsencode(work)):
            require(forbidden not in payload, "personal source leaked into the saved image")
        # The shared help script mentions this path. Check cpio member names.
        offset = 0
        for _ in vm_diff.image.parts:
            for name, _, _, end in vm_diff.records(payload, offset):
                if name is None:
                    offset = end
                    break
                require(not name.startswith(b"etc/nixith/source"), "unexpected source entry")
        require(offset == len(payload), "unparsed layer")
        del payload
    env = isolated(work)
    boot([vm, "--state", history, "run"], work, env)
    boot([sys.executable, "-I", bundle, "--tcg"], work, env)
    require((history / "state.json").read_bytes() == selected, "run or pack changed selection")
    print("PASS offline run and .pyz, no private text, no build inputs, guest-only install and rollback")


def exercise(work):
    state = work / "state"
    project = work / "arm"
    entry = project / "system.nith"
    image = root / "configs/console/apps.nith"
    cmd = [vm, "--state", state]

    def run(*args, env=None):
        return sp.check_output([*cmd, *args], env=env, timeout=160, text=True)

    run("init", project, "--system", "aarch64-linux", "--optional", "hello")
    entry.write_text(entry.read_text().replace('"nixith-arm64"', '"private-arm"') +
                     "\n# NEVER_INCLUDE_ARM_HOST_TEXT\n")
    require("aarch64-linux" in run("plan", entry) and not state.exists(), "plan changed history")
    require("Selected generation 1" in run("apply", entry), "first selection")
    require("Unchanged generation 1" in run("apply"), "unstable assembly")
    require("platform  aarch64-linux -> x86_64-linux" in run("plan", image), "missing platform change")
    require("Selected generation 2" in run("apply", image), "x86 activation")
    require("platform  aarch64-linux -> x86_64-linux" in run("diff"), "missing saved platform change")
    project.rename(work / "hidden")
    env = isolated(work)
    before = (state / "state.json").read_bytes()
    failed = sp.run([*cmd, "rollback"], env={**env, "QEMU_AARCH64": str(work / "missing-qemu")},
                    capture_output=True, timeout=15)
    require(failed.returncode != 0 and before == (state / "state.json").read_bytes(),
            "a failed ARM64 boot changed the selection")
    run("pack", work / "private.pyz", "--generation", "1", env=env)
    require(before == (state / "state.json").read_bytes(), "packing changed the selection")
    require("Selected generation 1" in run("rollback", env=env), "offline rollback")
    exercise_saved(work)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
