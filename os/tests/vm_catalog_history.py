#!/usr/bin/env python3
"""Edit one project and boot both saved generations without the original signed catalogue."""
import os
from pathlib import Path
import signal
import subprocess as sp
import tempfile

from boot import Serial
import local_index


root = Path(__file__).resolve().parents[1]


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def objects():
    cache = root / "build/objects"
    result = {}
    if cache.exists():
        for item in cache.iterdir():
            info = item.lstat()
            result[item.name] = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return result


def boot(command, options, expanded):
    process = sp.Popen([*command, "run"], **options, stdin=sp.PIPE, stdout=sp.PIPE,
                       stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(process)
    try:
        log = serial.wait(b"nixith> ", timeout=60)
        require(b"NIXITH-TTY ninit " in log, log[-1000:])
        serial.wait_boot()
        check = serial.command
        check('test "$(uname -r)" = 7.4.0 && test "$(cat /proc/1/comm)" = ninit')
        check('test "$(ls /sys/class/net)" = lo && test ! -e /etc/nixith/source')
        check('! command -v nix && ! command -v nix-daemon && test "$(command -v rg)" = /profile/bin/rg')
        count = "7" if expanded else "6"
        systems = check("nit systems")
        require(f"\naarch64-linux\t{count}\nx86_64-linux\t{count}\n".encode() in systems, systems)
        packages = check("nit list")
        require(b"\nripgrep\t15.2.0\n" in packages, packages)
        if expanded:
            require(b"\nfile\t5.48\n" in packages and b"\nwhich\t2.25\n" in packages, packages)
            check('test "$(which file)" = /profile/bin/file && test "$(which rg)" = /profile/bin/rg')
            check('svc status inspect | grep -q "State: started"')
            output = check("cat /run/file.log")
            require(output.count(b"ELF 64-bit") == 1 and b"x86-64" in output, output)
        else:
            require(b"\nfile\t" not in packages and b"\nwhich\t" not in packages, packages)
            check("test ! -e /profile/bin/file && test ! -e /profile/bin/which && test ! -e /run/file.log")
        check('svc status boot | grep -q "State: started"')
        serial.send("off")
        output, _ = process.communicate(timeout=18)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output
                and b"Kernel panic" not in serial.data + output, "unclean shutdown")
    except BaseException:
        print(serial.data[-2200:].decode(errors="replace"))
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)


def exercise(work):
    project, state, registry = work / "personal", work / "history", work / "registry"
    entry = project / "system.nith"
    env = {**os.environ, "NIXITH_CATALOGS": str(registry), "TMPDIR": str(work)}
    for key in local_index.OVERRIDES:
        env.pop(key, None)
    options = dict(cwd=work, env=env)
    command = [root / "nixith-vm", "--state", state]

    def run(*args):
        result = sp.run([*command, *args], **options, capture_output=True, text=True, timeout=200)
        require(not result.returncode, (args, result.returncode, result.stdout, result.stderr))
        return result.stdout

    baseline = objects()
    require(run("init", project).strip() == str(entry), "wrong init entry")
    require("Selected generation 1" in run("apply", entry), "first boot failed")
    require(not registry.exists(), "built-in pins created a local index")
    first = run("status")
    require("Generation 1" in first and "Packages  ripgrep 15.2.0\n" in first, first)
    require(objects() == baseline, "first apply changed shared objects")
    index = state / "state.json"
    previous = index.read_bytes()
    text = entry.read_text().replace("[ripgrep]", "[ripgrep, file, which]")
    text = text.replace("requires = [console]", "requires = [console, inspect]")
    text += """
service inspect {
    type = oneshot
    exec = ["pkg:file/file", "-Lb", "/profile/bin/rg"]
    log = "/run/file.log"
}
"""
    entry.write_text(text)
    require("Updated" in run("lock", entry), "missing catalogue update")
    require(entry.read_text() == text and registry.is_dir(), "unexpected project change")
    plan = run("plan")
    require(all(s in plan for s in ("+ file 5.48", "+ which 2.25", "+ inspect", "start inspect")), plan)
    require(all(s not in plan for s in ("-Lb", "/profile/bin/rg", "/run/file.log", "stop console")), plan)
    require(index.read_bytes() == previous, "lock or plan changed selected generation")
    require("Selected generation 2" in run("apply"), "second boot failed")
    require(objects() == baseline, "personal rebuild changed shared objects")

    # The history must still work when the source, trust directory and download cache are gone.
    project.rename(work / "saved-project")
    registry.rename(work / "saved-registry")
    env.update(ARCHIVES=str(work / "unavailable"), METADATA=str(work / "unavailable"))
    saved = run("diff", "1", "2")
    require("Generation 1 -> 2" in saved and saved == run("diff"), saved)
    require(plan.splitlines()[1:] == saved.splitlines()[1:], (plan, saved))
    boot(command, options, expanded=True)
    require("Selected generation 1" in run("rollback"), "offline rollback failed")
    require(run("status") == first and run("diff", "1", "2") == saved, "saved state changed")
    reverse = run("diff")
    require(all(s in reverse for s in ("Generation 2 -> 1", "- file", "- which", "stop inspect")), reverse)
    boot(command, options, expanded=False)
    require(not registry.exists() and not project.exists() and not (work / "unavailable").exists(),
            "offline actions recreated inputs")
    require(objects() == baseline, "offline actions changed shared objects")
    print("PASS Linux 7.4.0 ninit, private lock, plan = saved diff, file and which, ELF x86-64, "
          "offline rollback without inputs, unchanged shared objects")


if __name__ == "__main__":
    if not os.getuid():
        raise SystemExit("run as a normal user")
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work).resolve())
