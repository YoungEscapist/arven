#!/usr/bin/env python3
"""Exercise the preview CLI from outside the repository, using disposable inputs."""
import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import tempfile

from boot import Serial

root = Path(__file__).resolve().parents[1]
cli = root / "preview"
config = root / "configs/console"


def require(ok, why):
    if not ok:
        raise AssertionError(why)


def exercise(directory, local):
    env = dict(os.environ)
    # Resolve relative build inputs before launching from the caller's
    # temporary working directory. Keep --config relative to that directory.
    for key in ("NIT_TREE", "NINIT_TREE", "NIT", "NITH", "KERNEL", "MODULES", "BUSYBOX",
                "ARCHIVES", "METADATA", "NIT_INDEX", "NIT_SIGNATURE", "NIT_PUBKEY"):
        if key in env:
            env[key] = str(Path(env[key]).absolute())
    env["TMPDIR"] = str(directory)
    if local:
        # Match a fresh Fish terminal on a machine with local input links.
        env = {k: env[k] for k in ("PATH", "HOME", "TMPDIR")}

    def run(*args, expected=0):
        proc = sp.run([cli, *args], env=env, cwd=directory, capture_output=True, timeout=20)
        require(proc.returncode == expected, (args, proc.stderr))
        return proc.stdout.decode()

    require(run("--source").strip() == str(config / "apps.nith"), "wrong source")
    for profile in ("dinit", "tools", "cross"):
        require(run(profile, "--source").strip() == str(config / (profile + ".nith")), "wrong source")
    run("apps", "--config", "ignored", expected=2)
    run("--source", "--network", expected=2)
    run("demo", "--system", "aarch64-linux", expected=2)
    run("demo", "--memory", "1024", expected=2)
    run("universal", "--memory", "1024", "--check", expected=2)
    run("universal", "--memory", "300", expected=2)
    run("universal", "--system", "x86_64-linux", "--source", expected=2)
    require(run("universal", "--source").strip() == str(root / "build/nixith-universal-7.4.pyz"), "wrong archive")
    require(run("lab", "--source").strip() == str(root / "build/nixith-lab-7.4.pyz"), "wrong lab archive")
    require(run("uefi", "--source").strip() == str(root / "build/uefi-lab"), "wrong UEFI lab directory")
    run("uefi", "--nixpkgs", expected=2)
    run("uefi", "--memory", "640", expected=2)
    run("uefi", "--system", "x86_64-linux", expected=2)
    require(run("user", "--source").strip() == str(config / "user.nith"), "wrong user profile")
    run("user", "--nixpkgs", "--archive", "ignored.pyz", expected=2)
    run("user", "--nixpkgs", "--source", expected=2)
    run("user", "--system", "aarch64-linux", "--source", expected=2)
    for profile in ("cross", "demo", "universal", "lab", "uefi", "user"):
        for flag in ("--network", "--live", "--rebuild"):
            run(profile, flag, expected=2)
        if profile != "user":
            run(profile, "--packages", expected=2)
        run(profile, "--config", "ignored", expected=2)
        run(profile, "--export", "ignored", expected=2)
        run(profile, "--source", "--tcg", expected=2)
    run("apps", "--tcg", expected=2)
    project = directory / "my-config"
    shutil.copytree(config, project)
    entry = project / "apps.nith"
    relative = entry.relative_to(directory)
    entry.write_text(entry.read_text().replace('hostname = "nixith"', 'hostname = "my-preview"'))
    expected = run("--config", relative, "--check")
    require("hostname = my-preview" in expected and "9 cache records" in expected, expected)
    lock = project / "apps.lock"
    original = lock.read_bytes()
    lock.write_bytes(original.replace(b"hello\t2.12.3", b"hello\t2.12.4"))
    run("--config", relative, "--check", expected=1)
    lock.write_bytes(original)
    (project / "private.txt").write_text("never include this unrelated file")
    def saved_images():
        result = {}
        for folder in ("active", "preview"):
            base = root / "build" / folder
            result[folder] = base.resolve()
            for item in base.glob("*/generation.json"):
                result[item] = item.read_bytes()
        objects = root / "build/objects"
        result["objects"] = {p.name for p in objects.iterdir()} if objects.exists() else set()
        return result

    before = saved_images()
    proc = sp.Popen([cli, "--config", relative], cwd=directory, env=env,
                    stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, start_new_session=True)
    serial = Serial(proc)
    try:
        serial.wait(b"nixith> ", timeout=60)
        serial.command('test "$(hostname)" = my-preview')
        serial.command('test "$(cat /proc/1/comm)" = ninit')
        serial.command('test "$(hello)" = "Hello, world!"')
        serial.command("nit list | grep -q '^ripgrep'")
        serial.command('test ! -e /etc/nixith/source')
        guide = serial.command("commands")
        require(b"/etc/nixith/source" not in guide and b"Installed  hello rg" in guide,
                "guide leaked or advertised a missing source")
        serial.command('test "$(ls /sys/class/net)" = lo')
        serial.send("off")
        output, _ = proc.communicate(timeout=18)
        require(not proc.returncode and b"NIXITH-SHUTDOWN" in output, "unclean shutdown")
    except BaseException:
        print(serial.data[-1000:].decode(errors="replace"))
        raise
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
    require(set(directory.iterdir()) == {project}, "temporary files left behind")
    require(saved_images() == before, "saved image, selected set or shared objects changed")
    print("PASS custom Nith input, signed closure, changed hostname and private generation cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="use prepared local tool links")
    options = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work), options.local)
