#!/usr/bin/env python3
"""Boot a personal Nith project with two additional packages from the local nixpkgs pin."""
import argparse
import os
from pathlib import Path
import signal
import subprocess as sp
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]
vm = root / "nixith-vm"
preview = root / "preview"


def require(ok, why):
    if not ok:
        raise AssertionError(why)


def exercise(work, project, fresh_shell, *, arm=False):
    target = "aarch64-linux" if arm else "x86_64-linux"
    extra = "hello" if arm else "jq"
    machine = "aarch64" if arm else "x86-64"
    count = 4 if arm else 7
    env = dict(os.environ, TMPDIR=str(work))
    if fresh_shell:
        env = {var: env[var] for var in ("HOME", "PATH", "TMPDIR")}
    if project is None:
        project = work / "extra"
        sp.run([vm, "init", project, "--system", target, "--packages", "which", "file"],
               env=env, check=True, timeout=180)
    entry = project / "system.nith"
    before = entry.read_bytes()
    package_list = sp.check_output([vm, "packages", entry], cwd=work, env=env, timeout=20)
    require(b"which\t2.25\tboot\n" in package_list and b"file\t5.48\tboot\n" in package_list, package_list)
    offline = [vm, "fetch", "--offline", entry]
    proof = sp.check_output(offline, cwd=work, env=env, timeout=60)
    require((b"Verified 12 paths" if arm else b"Verified 19 paths") in proof, proof)
    no_archives = work / "not-present"
    unavailable = sp.run(offline, cwd=work, env={**env, "ARCHIVES": str(no_archives)},
                         capture_output=True, timeout=20)
    require(unavailable.returncode and not no_archives.exists() and b"Traceback" not in unavailable.stderr,
            (unavailable.returncode, unavailable.stderr))
    cmd = [preview, "arm64" if arm else "system", "--config", entry]
    if fresh_shell:
        cmd = ["fish", "-N", "-c", "exec $argv", *cmd]
    child = sp.Popen(cmd, cwd=work, env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT,
                     start_new_session=True)
    s = Serial(child)

    def check(cmd, *needles):
        reply = s.command(cmd, timeout=90)
        for text in needles:
            require(text.encode() in reply, (cmd, reply))
        return reply

    try:
        boot = s.wait(b"nixith> ", 90)
        require(b"Personal Nith system" in boot and b"NIXITH-TTY ninit " in boot, boot[-900:])
        check('test "$(uname -r)" = "7.4.0" && test "$(ls /sys/class/net)" = lo')
        check("! command -v nix && ! command -v nix-daemon")
        check(f'test "$(uname -m)" = {target.removesuffix("-linux")}')
        if arm:
            check("nith requests --with-system /etc/nixith/source/system.nith", "\naarch64-linux\nfile\nripgrep\nwhich\n")
        else:
            check("nith requests /etc/nixith/source/system.nith", "\nfile\nripgrep\nwhich\n")
        check("nit systems", f"\naarch64-linux\t{count}\nx86_64-linux\t{count}\n")
        check("nit show --system aarch64-linux file", "system: aarch64-linux",
              "/nix/store/cdyi7ihn3xnxyacpd6ksxhw80pabd0cb-file-5.48")
        check("nit show --system x86_64-linux file", "system: x86_64-linux",
              "/nix/store/p9zabl20ylj6gcfmcg8mrpick7jsl1ag-file-5.48")
        check("nit show file", f"system: {target}")
        check("nit available", "file\tinstalled", f"{extra}\tavailable", "which\tinstalled")
        check("nit verify", "generation 1 verified, 11 store paths")
        check("commands", "Installed  file rg which")
        check('test "$(which file)" = /profile/bin/file && test "$(which rg)" = /profile/bin/rg')
        check("file -Lb /profile/bin/rg", "ELF 64-bit", machine)
        check("file -b /etc/os-release", "ASCII text")
        check("cd /etc/nixith/source && cp system.nith /tmp/original")
        check("sed -i 's/ripgrep, file, which/ripgrep, which/' system.nith")
        check("! nixith plan", "required by the boot profile")
        check(f"sed -e 's/ripgrep, file, which/ripgrep, file, which, {extra}/' "
              "-e 's/requires = \\[console\\]/requires = [console, identify]/' /tmp/original >system.nith")
        check("echo 'service identify { type = oneshot exec = [\"pkg:file/file\", \"-Lb\", "
              f"\"/profile/bin/{extra}\"] "
              "log = \"/run/identify.log\" }' >> system.nith")
        check("nixith plan", f"+ {extra}", "start identify")
        check(f"test ! -f /run/identify.log && ! command -v {extra}")
        check("nixith apply", "Service generation 2")
        check("cat /run/identify.log", "ELF 64-bit", machine)
        check("nit verify", "generation 2 verified")
        check("nixith rollback", "Package generation 1  Service generation 1")
        check(f'! command -v {extra} && test "$(which file)" = /profile/bin/file')
        check("nit verify", "generation 1 verified")
        s.send("off")
        output, _ = child.communicate(timeout=18)
        require(not child.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in output,
                "unclean shutdown")
        require(entry.read_bytes() == before, "guest rewrote project")
        print(f"PASS {target}, signed index for both architectures, file, which, {extra}, identify service and rollback")
    except BaseException:
        print(s.data[-2300:].decode(errors="replace"))
        raise
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            child.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, help="already prepared project with file and which")
    parser.add_argument("--fish", action="store_true", help="use fish -N and local tool links")
    parser.add_argument("--arm64", action="store_true", help="boot the native ARM64 console using hello as the optional package")
    options = parser.parse_args()
    if not os.getuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory() as work:
        exercise(Path(work), options.project.absolute() if options.project else None, options.fish, arm=options.arm64)
