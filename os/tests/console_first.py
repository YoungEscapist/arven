#!/usr/bin/env python3
"""Check offline first-login drafts without starting services or a VM."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_initial as first  # noqa: E402
import console_install as installer  # noqa: E402


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def cli(work, *args, extra=None):
    cmd = [sys.executable, "-B", ROOT / "tools/console_install.py", *args]
    env = {**os.environ, "QEMU": "/missing", "TMPDIR": str(work), **(extra or {})}
    p = sp.run(cmd, cwd=work, env=env, stdin=sp.DEVNULL, capture_output=True, timeout=60)
    require(b"Traceback" not in p.stderr, "unexpected builder exception")
    return p


def check(work, base):
    body = (ROOT / "configs/user/report.nith").read_bytes()
    source = work / "Первый профиль.nith"
    source.write_bytes(body)
    options = ["--profile", base, "--first-profile", source]
    for args in (["--plan"], [], [*options, "--plan", "out"], [*options, "--plan", "--first-profile", source]):
        require(cli(work, *args).returncode == 2, "accepted invalid first-profile options")
    for name in ("NIT_INDEX", "NIT_PUBKEY", "NIT_SIGNATURE"):
        p = cli(work, "--plan", *options, extra={name: "untrusted"})
        require(p.returncode and b"unset explicit catalogue" in p.stderr, "explicit catalogue override accepted")
    p = cli(work, "--plan", *options)
    require(p.returncode == 0 and b"+ jq" in p.stdout and b"start report" in p.stdout and
            hashlib.sha256(body).hexdigest().encode() in p.stdout, "offline review did not match the draft")
    require(list(work.iterdir()) == [source], "offline plan left files")
    source.unlink()
    source.symlink_to(ROOT / "configs/user/report.nith")
    p = cli(work, "--plan", *options)
    require(p.returncode and b"regular .nith file" in p.stderr, "followed draft symlink")
    source.unlink()
    os.mkfifo(source)
    require(cli(work, "--plan", *options).returncode != 0, "accepted a FIFO")
    source.unlink()
    source.write_bytes(body)
    source.chmod(0o622)
    require(cli(work, "--plan", *options).returncode != 0, "accepted a shared draft")
    source.chmod(0o600)
    for code, error in [
        (b"# \x1b[2J\n" + body, b"terminal controls"),
        (b"# \rtext\n" + body, b"terminal controls"),
        (b"import \"neighbor.nith\"\n" + body, b"could not be compiled"),
        (body.replace(b"hello, ", b""), b"keep hello and ripgrep"),
        (body.replace(b"fd, tree", b"fd, tree, missing"), b"missing from this installer"),
        (body.replace(b"pkg:jq/jq", b"/home/demo/not-present"), b"must already be in the installer"),
        (body.replace(b"pkg:jq/jq", b"/bin/unknown-program"), b"missing or non-executable"),
        (body.replace(b"worker, report", b"worker, not-declared"), b"could not be compiled"),
    ]:
        source.write_bytes(code)
        p = cli(work, "--plan", *options)
        require(p.returncode != 0 and error in p.stderr, f"unexpected refusal: {p.stderr[-300:]!r}")
        require(list(work.iterdir()) == [source], "rejected profile left output behind")
    note = work / "service-ran"
    source.write_bytes(body.replace(b'"pkg:jq/jq", "-n", "6 * 7"',
                                   f'"/bin/sh", "-c", "echo bad >{note}"'.encode()))
    checked = first.read(source)
    source.write_bytes(b"not the checked bytes")
    with ExitStack() as stack:
        _, profile = installer.base(base, stack, draft=checked, compiler=ROOT / "build/nith-host")
    require(profile.body == checked and not note.exists(), "read the draft twice or ran a service on the host")
    print("PASS one pinned source, offline plan, missing programs, invalid drafts, no service execution or host writes")


def templates(work):
    for serial in [False, True]:
        for enabled in [False, True]:
            for name in ["console", "prepare-user", "start"]:
                installer.script(work, name, name, serial, first=enabled)
                data = (work / name).read_bytes()
                require(b"@FIRST_PROFILE@" not in data and b"@CONSOLE_DEVICE@" not in data,
                        "unexpanded guest template")
                require((b"/dev/ttyS0" if serial else b"/dev/tty1") in data, "wrong terminal references")
                if name != "start":
                    require((b"/run/first-profile" in data) == enabled, "unexpected first login marker")
                sp.run(["/bin/sh", "-n", work / name], check=True)
    sp.run(["/bin/sh", "-n", installer.BOOT / "first-review"], check=True)
    print("PASS default and custom sh scripts for both terminal types")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--base", type=Path, default=ROOT / "build/nixith-terminal-7.4.pyz")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="first-check-", dir="/dev/shm") as folder:
        check(Path(folder), args.base.absolute())
        templates(Path(folder))
