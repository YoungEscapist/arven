#!/usr/bin/env python3
"""Check an extended Linux 7.4 profile archive with native hyperfine and a private Nith draft."""
import argparse
import hashlib
import os
from pathlib import Path
import tempfile
import zipfile

from vm_profile_session import guest
from vm_user import require
from vm_user_packages import services


DRAFT = b"""# private-hyperfine-draft-7dc7ba94
packages "catalog.lock" "native" [hello, ripgrep, hyperfine] optional [fd, jq, tree]

service worker {
    exec = ["/bin/busybox", "sleep", "86400"]
}

service report {
    type = oneshot
    exec = ["pkg:hyperfine/hyperfine", "--version"]
    log = "/home/demo/report.log"
}

target boot { requires = [worker, report] }
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_archive(archive):
    marker = DRAFT.splitlines()[0]
    with zipfile.ZipFile(archive) as bundle:
        for info in bundle.infolist():
            with bundle.open(info) as member:
                tail = b""
                while chunk := member.read(1 << 20):
                    data = tail + chunk
                    require(marker not in data, f"private draft in {info.filename}")
                    tail = data[-len(marker):]


def exercise(check, target, draft=None):
    check('test "$(cat /proc/1/comm)" = ninit && test "$(id -un)" = demo')
    check('personal=/run/user/1000/nit/profile && test ! -e private.txt && test ! -e catalog.lock')
    check('busybox cp /profile/nit.lock /tmp/system && busybox cp "$personal/nit.lock" /tmp/base')
    worker = services(check)

    def stable(*, active=False):
        services(check, worker, report=active and draft is not None)
        check('test "$(busybox readlink /profile)" = profiles/1 && test ! -e /profile/bin/hyperfine')
        check("busybox cmp /tmp/system /profile/nit.lock")
        check(f'test "$(busybox head -n1 "$personal/nit.lock" | busybox cut -f4)" = {target}')
        if active:
            check("nit available", "hyperfine\tinstalled")
            check("nit list", "hello\t", "hyperfine\t2.0.0\n", "ripgrep\t")
            check('test "$(command -v hyperfine)" = "$personal/bin/hyperfine"')
            check('test "$(hyperfine --version)" = "hyperfine 2.0.0"')
        else:
            check("nit available", "hyperfine\tavailable")
            require(b"hyperfine\t" not in check("nit list", "hello\t", "ripgrep\t"), "unexpected hyperfine")
            check('! command -v hyperfine && test ! -e "$personal/bin/hyperfine"')
            check('busybox cmp /tmp/base "$personal/nit.lock"')

    stable()
    if draft is None:
        check("nixith add hyperfine")
    else:
        check("busybox sha256sum profile.nith", digest(draft))
    plan = check("nixith plan", "+ hyperfine")
    require((b"start report" in plan) == (draft is not None), plan)
    check("test ! -e report.log")
    stable()
    check("nixith apply")
    stable(active=True)
    check("nit verify", "generation 2 verified")
    if draft is not None:
        check('test "$(cat report.log)" = "hyperfine 2.0.0" && test "$(busybox stat -c %u report.log)" = 1000')
    else:
        check("test ! -e report.log")
    selected = check('busybox readlink -f "$personal/bin/hyperfine"', "/nix/store/", "-hyperfine-2.0.0/bin/hyperfine")
    check("nixith rollback")
    stable()
    check("nit verify", "generation 1 verified")
    check("! svc status report")
    if draft is not None:
        check("busybox sha256sum profile.nith", digest(draft))
    return selected.split(b"/nix/store/", 1)[1].split(b"/", 1)[0]


def run(work, archive):
    original = digest(archive)
    check_archive(archive)
    empty = work / "empty"
    empty.mkdir()
    host = work / "host"
    host.mkdir()
    draft = host / "my profile.nith"
    draft.write_bytes(DRAFT)
    draft.chmod(0o600)
    (host / "private.txt").write_bytes(b"host only")
    (host / "catalog.lock").write_bytes(b"untrusted neighbour")
    before = {item.name: digest(item) for item in host.iterdir()}
    paths = {}
    for target in ("x86_64-linux", "aarch64-linux"):
        for config in (None, draft):
            with guest(empty, target, tcg=target == "aarch64-linux", archive=archive, config=config) as check:
                path = exercise(check, target, config)
                require(path == paths.setdefault(target, path), "different package in imported profile")
            require({item.name: digest(item) for item in host.iterdir()} == before, "host files changed")
            require(digest(archive) == original, "archive changed")
    require(len(set(paths.values())) == 2, "expected architecture-specific hyperfine outputs")
    print("PASS native hyperfine 2.0.0 via add and a private draft, stable worker, intact system and host")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    if os.uname().machine != "x86_64" or not os.access("/dev/kvm", os.R_OK | os.W_OK):
        parser.error("this test needs an x86-64 KVM host")
    if not opt.archive.is_file():
        parser.error("expected a profile archive with hyperfine for both architectures")
    with tempfile.TemporaryDirectory(prefix="extra-probe-") as tmp:
        run(Path(tmp).resolve(), opt.archive.absolute())
