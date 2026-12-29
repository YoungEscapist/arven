#!/usr/bin/env python3
"""Inject one host draft and transfer an edited copy to a second, offline user session."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from vm_home import guest, require, root, snapshot


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def exercise(work, archive):
    empty = work / "empty"
    empty.mkdir()
    tools = work / "tools"
    tools.mkdir()
    if dirname := shutil.which("dirname"):
        (tools / "dirname").symlink_to(Path(dirname).absolute())
    if archive:
        before = sha(archive)
        cmd = [sys.executable, "-I", archive]
    else:
        cmd = [sys.executable, root / "preview", "user"]
    path = work / "домашний профиль.nith"
    # No neighbouring host data should be needed to evaluate a native draft.
    text = (root / "configs/user/report.nith").read_bytes()
    path.write_bytes(b"# guest draft\r\n" + text.replace(b"6 * 7", b"100 - 37"))
    path.chmod(0o600)
    original = sha(path)
    store = work / "store"
    (work / "catalog.lock").write_text("untrusted neighbour")
    (work / "private.txt").write_text("never copy")
    with guest(store, packages=True, config=path, archive=archive, expect_hint=b"Your draft") as check:
        check("test ! -e private.txt && test ! -e catalog.lock && test -w profile.nith")
        check("test ! -e report.log && ! command -v jq")
        require(original.encode() in check("busybox sha256sum profile.nith"), "draft changed")
        require(b"+ jq" in check("nixith plan", timeout=120), "no jq in plan")
        check("nixith apply", timeout=120)
        check('test "$(cat report.log)" = 63 && test ! -e /profile/bin/jq')
        check("nixith add tree", timeout=120)
        check("rm report.log && echo private > secret && home save")
        require(not store.exists() and sha(path) == original, "wrote to host before shutdown")
    require(original == sha(path), "host draft was modified")
    first = snapshot(store)

    def cli(*flags, code):
        result = sp.run([*cmd, "--home", store, *flags], cwd=empty, capture_output=True,
                        timeout=15, stdin=sp.DEVNULL, env=dict(HOME=str(empty), PATH=str(empty)))
        require(result.returncode == code and b"Traceback" not in result.stderr, result.stderr)
        return result.stdout + result.stderr

    require(b"\tOK" in cli("--history", code=0), "cannot read generation offline")
    flags = [] if archive else ["--packages"]
    error = cli(*flags, "--config", path, "--system", "x86_64-linux", code=1)
    require(b"existing home" in error, error)
    require(snapshot(store) == first, "refusal changed existing home")

    output = work / "конфиг из вм.nith"
    cli(*flags, "--save-config", output, "--restore", "1", code=0)
    require(output.stat().st_mode & 0o777 == 0o600 and b"100 - 37" in output.read_bytes(), output)
    exported = sha(output)
    require(exported != original and sha(path) == original, "saved the wrong draft")
    cli(*flags, "--save-config", output, code=1)
    require(sha(output) == exported and snapshot(store) == first, "overwrite or generation change")
    require(not (work / "secret").exists(), "unexpected extraction of private file")

    # Remove the explicitly supplied draft before the second boot.
    path.rename(work / "saved draft")
    with guest(store, "aarch64", packages=True, archive=archive) as check:
        check("test ! -e report.log && ! command -v jq && ! command -v tree")
        require(b"100 - 37" in check("cat profile.nith"), "missing custom expression")
        require(exported.encode() in check("busybox sha256sum profile.nith"), "exported draft differs")
        check('test "$(cat secret)" = private')
        plan = check("nixith plan", timeout=180)
        require(all(item in plan for item in (b"+ tree", b"+ jq", b"start report")), plan)
        check("nixith apply", timeout=180)
        check('test "$(cat report.log)" = 63 && tree --version')
        check("nixith rollback", timeout=180)
        check("! command -v tree && ! command -v jq")
    require(snapshot(store) == first and not any(empty.iterdir()), "unexpected host files")
    if archive:
        require(before == sha(archive), "archive was modified")
    print("PASS 63 on both native targets, exact offline export, no implicit activation or extra host files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    opt = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith profile draft ") as tmp:
        exercise(Path(tmp).resolve(), opt.archive.absolute() if opt.archive else None)
