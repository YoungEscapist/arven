"""Offline syntax and system export checks for setup.network."""
from pathlib import Path
import subprocess as sp
import sys
import tempfile

nith = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "build/nith"
base = '''system {
    hostname = "test-host"
    init = ninit
    setup = { network = %s utilities = busybox }
}
target boot {}
'''
static = '["10.0.2.33/24", "10.0.2.2", "10.0.2.3"]'


def run(*args):
    return sp.run([nith, *args], capture_output=True, timeout=5)


with tempfile.TemporaryDirectory() as work:
    root = Path(work)
    entry = root / "system.nith"
    for network, value in (
        ("dhcp", b"dhcp"),
        ("manual", b"manual"),
        (static, b"static 10.0.2.33/24 10.0.2.2 10.0.2.3"),
    ):
        entry.write_text(base % network)
        check = run("check", entry)
        assert check.returncode == 0, check
        dest = root / value.split()[0].decode()
        export = run("system", "--no-packages", entry, dest)
        assert export.returncode == 0, export
        assert (dest / "settings").read_bytes() == (
            b"nith-system-2\nhostname\ttest-host\ninit\tninit\ndesktop\tconsole\n"
            b"setup\tnetwork\t" + value + b"\nsetup\tutilities\tbusybox\n"
        )

    lock = (
        "nit-lock-v1\tnit-index-v1\t" + "0" * 40 + "\tx86_64-linux\tsha256:"
        + "0" * 52 + "\t1\nprobe\t1\t/nix/store/" + "a" * 32 + "-probe\n"
    )
    (root / "nit.lock").write_text(lock)
    entry.write_text(base % static + 'packages "nit.lock" "x86_64-linux"\n')
    dest = root / "static-with-packages"
    export = run("system", entry, dest)
    assert export.returncode == 0, export
    assert (dest / "settings").read_bytes() == (root / "static/settings").read_bytes()

    for network, error in (
        ('"10.0.2.33/24 10.0.2.2 10.0.2.3"', b"expected a name"),
        ('["10.0.2.33/24", "10.0.2.2"]', b"invalid setup network"),
        ('["10.0.2.33/24", "10.0.2.2", 10.0.2.3]', b"expected a quoted argument"),
        ('["10.0.2.033/24", "10.0.2.2", "10.0.2.3"]', b"invalid setup network"),
        ('["10.0.2.33/24", "10.0.3.2", "10.0.2.3"]', b"invalid setup network"),
        ('["10.0.2.33/24", "10.0.2.2", "10.0.2.255"]', b"invalid setup network"),
        (static + " network = manual", b"duplicate setup field network"),
    ):
        entry.write_text(base % network)
        dest = root / "reject"
        for result in (run("check", entry), run("system", "--no-packages", entry, dest)):
            assert result.returncode == 1, result
            assert not result.stdout, result
            assert error in result.stderr, result
            assert b"10.0." not in result.stderr, result
        assert not dest.exists()
