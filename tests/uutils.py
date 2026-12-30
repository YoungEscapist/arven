"""System uutils declarations, canonical plan output and validation boundaries."""
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory

NITH = Path(__file__).resolve().parents[1] / "build/nith"
BASE = '''system {
    hostname = "test-host" init = ninit
    etc = ["passwd"]
    ACCESS
    UUTILS
}
packages "nit.lock" "x86_64-linux"
target boot {}
'''
LOCK = ("nit-lock-v1\tnit-index-v1\t" + "0" * 40 + "\tx86_64-linux\tsha256:"
        + "0" * 52 + "\t1\nprobe\t1\t/nix/store/" + "a" * 32 + "-probe\n")
ACCOUNTS = "root:x:0:0:root:/root:/bin/sh\ndemo:x:1000:1000:Demo:/home/demo:/bin/sh\n"
ACCESS_ROW = '["demo", "root", "/bin/id", "-u"]'
ACCESS = ('access = { provider = doas-rs permit = [' + ACCESS_ROW
          + '] deny = [["demo", "root", "/bin/id"]] }')
ACCESS_PLAN = (b"nith-access-1\tdoas-rs\t2\ndeny\t1000\tdemo\troot\t/bin/id\n"
               b"permit\t1000\tdemo\troot\t/bin/id\t-u\n")


def plan(names):
    return b"nith-uutils-1\n" + b"".join(b"command\t" + name.encode("ascii") + b"\n"
                                         for name in sorted(names))


def run(*args, ok=True):
    p = sp.run([NITH, *map(str, args)], capture_output=True, timeout=5)
    assert p.returncode == (0 if ok else 1), (args, p)
    if not ok:
        assert not p.stdout and p.stderr, (args, p)
    return p.stdout


with TemporaryDirectory() as folder:
    root = Path(folder)
    (root / "etc").mkdir()
    (root / "etc/passwd").write_text(ACCOUNTS)
    (root / "nit.lock").write_text(LOCK)
    entry = root / "system.nith"

    def source(field="", access=""):
        return BASE.replace("ACCESS", access).replace("UUTILS", field)

    def check(field, names):
        entry.write_text(source(field))
        assert run("uutils", entry) == plan(names)

    def rejected(field, access=""):
        entry.write_text(source(field, access))
        run("uutils", entry, ok=False)
        destination = root / "rejected"
        run("system", entry, destination, ok=False)
        assert not destination.exists()

    # The field is explicit to uutils, including the valid empty list.
    check("uutils = [cat, od, sha512sum]", ["cat", "od", "sha512sum"])
    check("uutils = [sha512sum, cat, od]", ["cat", "od", "sha512sum"])
    check("uutils = []", [])

    entry.write_text(source())
    run("uutils", entry, ok=False)
    run("uutils", root / "missing.nith", ok=False)
    run("system", entry, root / "without-uutils")
    assert not (root / "without-uutils/etc/nixith").exists()

    # Combining declarations exports both plans and leaves access behavior intact.
    entry.write_text(source("uutils = [od, cat]", ACCESS))
    assert run("uutils", entry) == plan(["cat", "od"])
    assert run("access", entry) == ACCESS_PLAN
    run("system", entry, root / "combined")
    assert (root / "combined/etc/nixith/uutils.plan").read_bytes() == plan(["cat", "od"])
    assert (root / "combined/etc/nixith/access.plan").read_bytes() == ACCESS_PLAN

    # Enforce both project-owned output paths against user etc declarations.
    for path in ("nixith/uutils.plan", "nixith/access.plan"):
        entry.write_text(source("uutils = [cat]", ACCESS).replace(
            'etc = ["passwd"]', f'etc = ["passwd", "{path}"]'))
        run("system", entry, root / "reserved", ok=False)
        assert not (root / "reserved").exists()

    # Names are ASCII identifiers of at most 48 bytes, unique, and cannot be coreutils.
    good = "a" * 48
    check(f"uutils = [{good}]", [good])
    names = [f"cmd-{i:03}" for i in range(128)]
    check("uutils = [" + ", ".join(reversed(names)) + "]", names)
    for value in (
        'uutils = ["cat"]', "uutils = [coreutils]", "uutils = [Cat]",
        "uutils = [bad_name]", "uutils = [bad.name]", "uutils = [bad/name]",
        "uutils = [" + "a" * 49 + "]", "uutils = [cat, cat]",
        "uutils = [" + ", ".join(f"cmd-{i:03}" for i in range(129)) + "]",
        "uutils = [cat] uutils = [od]", "uutils = cat", "uutils = [cat,]",
    ):
        rejected(value)

    rejected("uutils = []", ACCESS + " " + ACCESS)
    entry.write_text("target boot {}")
    run("uutils", entry, ok=False)
print("PASS system uutils declarations, canonical plan, access combination and bounds")
