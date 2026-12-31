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
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_initial  # noqa: E402
import console_install as installer  # noqa: E402
import installer_profile as profiles  # noqa: E402
import workstation_system  # noqa: E402


CATALOG = ("jq", "fd", "tree", "file", "fzf", "hyperfine", "micro", "which")
HEADER = b"nith-system-2\nhostname\tDesk\ninit\tninit\ndesktop\tconsole\n"


def chosen(mask):
    return [name for bit, name in enumerate(CATALOG) if mask & (1 << bit)]


def rejects(call, *args):
    try:
        call(*args)
    except ValueError:
        return
    raise AssertionError(f"{call.__name__} accepted {args!r}")


def check_masks():
    assert profiles.CATALOG == CATALOG
    assert tuple(profiles.MASKS) == tuple(range(1, 8))
    assert tuple(profiles.ALL_MASKS) == tuple(range(1, 256))
    for mask in range(256):
        names = chosen(mask)
        assert profiles.selected(mask) == names
        expected = ",".join(sorted(names)) or "none"
        assert profiles.personal(mask) == expected
        header = HEADER + f"setup\tpersonal\t{expected}\n".encode("ascii")
        assert workstation_system.defaults(header) == (header, "Desk", "console", {"personal": expected})
    for value in ("", "tree,jq", "which,micro", "fd,fd", "fd, tree", "jq,", "iso", "none,fd", "hello", "256"):
        rejects(workstation_system.defaults, HEADER + f"setup\tpersonal\t{value}\n".encode("ascii"))
    for value in (-100, -1, 256, 1000, True, False, None, "1", 1.0, b"1"):
        rejects(profiles.selected, value)
        rejects(profiles.personal, value)


def verify_drafts(compiler, src, meta, fd, *, workstation):
    transition = profiles.profile_plan.transition
    compiled = {}

    def record(work, host, target, inputs, files, draft, programs, **options):
        result = transition(work, host, target, inputs, files, draft, programs, **options)
        lock = (work / "export/nit.lock").read_bytes()
        compiled[draft] = installer.lab.selection(lock, target)[2]
        return result

    # Read the compiler's actual exported selections before the verifier removes its scratch files.
    with patch.object(profiles.profile_plan, "transition", side_effect=record):
        drafts = profiles.verify(compiler, src, meta, fd, workstation=workstation)
    assert set(drafts) == set(range(1, 256 if workstation else 8))
    assert len(compiled) == len(drafts)
    for mask, draft in drafts.items():
        required = ["hello", "ripgrep", *chosen(mask)]
        declaration = draft.splitlines()[0].decode("ascii").split("[")[1].split("]")[0].split(", ")
        assert declaration == required, mask
        assert compiled[draft] == sorted(required), mask
    return drafts


def verified(base):
    compiler = ROOT / "build/nith-host"
    with ExitStack() as stack:
        src = stack.enter_context(base.open("rb"))
        assert hashlib.file_digest(src, "sha256").hexdigest() == installer.PROFILE
        with zipfile.ZipFile(src) as archive:
            expected = archive.comment
        meta, (_, fd), (_, init) = installer.lab.load(src, stack, installer.vm.SYSTEM, expected=expected)
        before = os.lseek(fd, 0, os.SEEK_CUR), installer.image.sha(init)
        console = verify_drafts(compiler, src, meta, fd, workstation=False)
        workstation = verify_drafts(compiler, src, meta, fd, workstation=True)
        assert before == (os.lseek(fd, 0, os.SEEK_CUR), installer.image.sha(init))
        assert {mask: workstation[mask] for mask in range(1, 8)} == console
        body = (ROOT / "configs/user/report.nith").read_bytes()
        first = console_initial.verify(body, compiler, src, meta, fd)
        assert first.body == body
    return first, console, workstation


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


def stage_fixture(root, first, drafts, *, workstation=False):
    for directory in ("etc/nixith", "bin", "run/user/1000/nixith", "state/.initial/home", "home"):
        (root / directory).mkdir(parents=True)
    profiles.stage(root, "system", first, extras=drafts, workstation=workstation)
    (root / "state/.initial/home").rename(root / "home/demo")
    (root / "state/.initial/home").symlink_to(root / "home/demo")
    (root / "home/anna").symlink_to(root / "home/demo")


def copy_profile(root, first, drafts, mask, choice, *, safe=False):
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


def scenario(root, first, drafts, mask, choice, *, safe=False):
    stage_fixture(root, first, drafts)
    return copy_profile(root, first, drafts, mask, choice, safe=safe)


def workstation_copy(root, first, drafts):
    stage_fixture(root, first, drafts, workstation=True)
    sources = root / "etc/nixith/first-extras"
    assert {source.name for source in sources.iterdir()} == {f"{mask}.nith" for mask in range(1, 256)}
    marker = root / "run/first-profile"
    copy_profile(root, first, drafts, 0, 0)
    for mask, body in drafts.items():
        source = sources / f"{mask}.nith"
        assert source.read_bytes() == body and source.stat().st_mode & 0o777 == 0o444, mask
        draft = copy_profile(root, first, drafts, mask, 0)
        draft.unlink()
        (marker / "profile.nith").unlink()
        marker.rmdir()

    # With one staged catalogue, invalid values must fail validation before copying any file.
    copy = (installer.BOOT / "first-copy").read_text()
    for value in (
        "", "00", "01", "0255", "-1", "+1", " 1", "1 ", "1\t", "1\n2", "1.0",
        "１", "*", "../first-profile", "1; touch unexpected", "256", "260", "299",
        "300", "999", "1000", "99999999999999999999",
    ):
        (root / "run/nx-extras").write_text(f"{value}\n", encoding="utf-8")
        result = run(root, copy)
        assert result.returncode == 1 and not result.stderr, (value, result.stderr)
        assert not draft.exists() and not marker.exists() and not (root / "unexpected").exists(), value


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
    base = parser.parse_args().base
    check_masks()
    first, drafts, workstation = verified(base)
    with tempfile.TemporaryDirectory(prefix="installer-profile-test-") as tmp:
        work = Path(tmp)
        for name, catalog, expanded in (("console", drafts, False), ("workstation", workstation, True)):
            media = work / f"{name}-media"
            (media / "etc/nixith").mkdir(parents=True)
            profiles.stage(media, "install", first, extras=catalog, workstation=expanded)
            assert (media / "etc/nixith/first-profile.nith").read_bytes() == first.body
            assert not (media / "etc/nixith/first-extras").exists()
        workstation_copy(work / "workstation", first, workstation)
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
    print("PASS 7 Console and 255 Workstation variants, all 256 TSV selections, first-copy masks, "
          "embedded choices, safe mode, alias, explicit apply and tamper checks")


if __name__ == "__main__":
    main()
