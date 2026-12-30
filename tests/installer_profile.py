#!/usr/bin/env python3
"""Check offline package choices and the first-login gate without booting a VM."""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_initial  # noqa: E402
import console_install as installer  # noqa: E402
import installer_profile as profiles  # noqa: E402


def verified(base):
    compiler = ROOT / "build/nith-host"
    with ExitStack() as stack:
        src = stack.enter_context(base.open("rb"))
        assert hashlib.file_digest(src, "sha256").hexdigest() == installer.PROFILE
        with zipfile.ZipFile(src) as archive:
            expected = archive.comment
        meta, (_, fd), (_, init) = installer.lab.load(src, stack, installer.vm.SYSTEM, expected=expected)
        before = os.lseek(fd, 0, os.SEEK_CUR), installer.image.sha(init)
        drafts = profiles.verify(compiler, src, meta, fd)
        assert before == (os.lseek(fd, 0, os.SEEK_CUR), installer.image.sha(init))
        body = (ROOT / "configs/user/report.nith").read_bytes()
        first = console_initial.verify(body, compiler, src, meta, fd)
        assert first.body == body
    assert set(drafts) == set(range(1, 8))
    for mask, draft in drafts.items():
        required = draft.splitlines()[0].split(b"[")[1].split(b"]")[0].split(b", ")
        assert required == [b"hello", b"ripgrep"] + [
            name for bit, name in enumerate((b"jq", b"fd", b"tree")) if mask & (1 << bit)
        ]
    return first, drafts


def run(root, script, reply=b""):
    # Redirect fixed guest paths into the fixture. Simulate only the privileged UID operations.
    for prefix in ("/home/demo", "/run/", "/etc/nixith/", "/bin/nixith"):
        script = script.replace(prefix, str(root) + prefix)
    shell = """
    id() { echo 1000; }
    busybox() {
        if test "$1" = chown; then
            test "$2" = 1000:1000
        else
            "$BUSYBOX" "$@"
        fi
    }
    new="$PWD/state/.initial"
    """
    env = dict(os.environ, HOME=str(root / "home/anna"), XDG_RUNTIME_DIR=str(root / "run/user/1000"))
    return sp.run([os.environ["BUSYBOX"], "sh", "-eu", "-c", shell + script],
                  cwd=root, env=env, input=reply, capture_output=True)


def scenario(root, first, drafts, mask, choice, *, safe=False):
    for directory in ("etc/nixith", "bin", "run/user/1000/nixith", "state/.initial/home", "home"):
        (root / directory).mkdir(parents=True)
    profiles.stage(root, "system", first, extras=drafts)
    (root / "state/.initial/home").rename(root / "home/demo")
    (root / "state/.initial/home").symlink_to(root / "home/demo")
    (root / "home/anna").symlink_to(root / "home/demo")
    for key, value in (("extras", mask), ("draft", choice)):
        if value is not None:
            (root / "run" / ("nx-" + key)).write_text(f"{value}\n")
    if safe:
        (root / "run/safe-profile").touch()
    copy = (installer.BOOT / "first-copy").read_text()
    result = run(root, copy)
    assert result.returncode == 0, result.stderr
    draft = root / "home/demo/profile.nith"
    marker = root / "run/first-profile"
    if not mask and (first is None or choice == 0):
        assert not draft.exists() and not marker.exists()
        return
    body = drafts[mask] if mask else first.body
    assert draft.read_bytes() == body and draft.stat().st_mode & 0o777 == 0o600
    if safe:
        assert not marker.exists()
        return
    assert (marker / "profile.nith").read_bytes() == body
    assert not (marker / "profile.nith").stat().st_mode & 0o222
    return draft


def review(root, draft, reply, *, changed=False):
    script = (root / "bin/first-review").read_text()
    stub = root / "bin/nixith"
    stub.write_text("#!/bin/sh\necho \"$1\" >>calls\n" +
                    ("echo changed >>home/demo/profile.nith\n" if changed else ""))
    stub.chmod(0o755)
    result = run(root, script, reply)
    calls = (root / "calls").read_text().splitlines()
    if changed:
        assert result.returncode and calls == ["plan"]
    else:
        assert result.returncode == 0, result.stderr
        assert draft.read_bytes() in result.stdout
        assert calls == (["plan", "apply"] if reply.endswith(b"apply\n") else ["plan"])
    assert run(root, script, b"apply\n").returncode
    assert (root / "calls").read_text().splitlines() == calls


def main():
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=ROOT / "build/nixith-terminal-7.4.pyz")
    first, drafts = verified(parser.parse_args().base)
    with tempfile.TemporaryDirectory(prefix="installer-profile-test-") as tmp:
        work = Path(tmp)
        media = work / "media"
        (media / "etc/nixith").mkdir(parents=True)
        profiles.stage(media, "install", first, extras=drafts)
        assert (media / "etc/nixith/first-profile.nith").read_bytes() == first.body
        assert not (media / "etc/nixith/first-extras").exists()
        for mask in range(1, 8):
            root = work / str(mask)
            draft = scenario(root, first, drafts, mask, 0)
            review(root, draft, b"view\napply\n")
        scenario(work / "default", None, drafts, 0, 1)
        scenario(work / "legacy", None, drafts, None, None)
        invalid = work / "invalid"
        scenario(invalid, None, drafts, 0, 0)
        (invalid / "run/nx-extras").write_text("1; touch unexpected\n")
        assert run(invalid, (installer.BOOT / "first-copy").read_text()).returncode
        assert not (invalid / "unexpected").exists()
        scenario(work / "disabled", first, drafts, 0, 0)
        scenario(work / "safe", None, drafts, 7, 0, safe=True)
        root = work / "embedded"
        review(root, scenario(root, first, drafts, None, None), b"view\n\n")
        root = work / "changed"
        review(root, scenario(root, None, drafts, 1, 0), b"apply\n", changed=True)
    print("PASS offline variants, base and embedded choices, safe mode, alias, explicit apply and tamper checks")


if __name__ == "__main__":
    main()
