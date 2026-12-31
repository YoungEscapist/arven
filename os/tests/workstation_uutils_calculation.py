#!/usr/bin/env python3
"""Check arithmetic, shuffling, checksums and SHA-2 applets in the uutils shell."""
import hashlib
import os
import shutil
from pathlib import Path
import subprocess as sp
import sys
import tempfile


def exercise(check, boot):
    for name in ("expr", "shuf", "sum", "sha224sum", "sha384sum"):
        check(f"command -v {name}", f"/libexec/uutils/{name}")
    check("expr 7 + 5", "12")
    check("expr 7 / 0 >/dev/null 2>&1; echo $?", "2")
    check("shuf -i 4-4", "4")
    check("shuf --bad >/dev/null 2>&1; echo $?", "1")
    check("printf 'foo\\n' >calc-data; sum calc-data", "00106     1 calc-data")
    check("sum missing-calc-data >/dev/null 2>&1; echo $?", "1")
    check("printf 'abc\\n' >calc-data; sha224sum calc-data | cut -c1-8", "f5c93b6f")
    check("printf 'abc\\n' >calc-data; sha384sum calc-data | cut -c1-8", "e8d1420b")
    for tool in ("sha224sum", "sha384sum"):
        check(f"{tool} calc-data >sum.ok", "")
        check(f"{tool} --check sum.ok; echo $?", "calc-data: OK\n0")
        check("echo edit >>calc-data", "")
        check(f"{tool} --check sum.ok >/dev/null 2>&1; echo $?", "1")
        check("printf 'abc\\n' >calc-data", "")
    print(f"PASS boot {boot}, arithmetic, shuffling and checksum validation")


def self_test(work):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import workstation_uutils as uu

    binary = Path(os.environ.get("UUTILS_COREUTILS", uu.BINARY)).resolve()
    for name in ("cut", "expr", "shuf", "sum", "sha224sum", "sha384sum"):
        (work / name).symlink_to(binary)

    def call(name, *args, data=None):
        return sp.run([work / name, *args], cwd=work, input=data, capture_output=True,
                      env={**os.environ, "LC_ALL": "C"}, timeout=5)

    (work / "calc-data").write_bytes(b"abc\n")
    cases = (
        ("expr", ("7", "+", "5"), 0, b"12\n"),
        ("expr", ("7", "/", "0"), 2, b""),
        ("shuf", ("-i", "4-4"), 0, b"4\n"),
        ("shuf", ("--bad",), 1, None),
    )
    for name, args, status, expected in cases:
        result = call(name, *args)
        assert result.returncode == status, (name, args, result.returncode, result.stderr)
        if expected is not None:
            assert result.stdout == expected, (name, args, result.stdout)

    result = call("sum", "calc-data")
    assert (result.returncode, result.stdout) == (0, b"08288     1 calc-data\n"), result
    result = call("sum", "missing-calc-data")
    assert result.returncode == 1 and result.stderr, result

    for name, algorithm in (("sha224sum", hashlib.sha224), ("sha384sum", hashlib.sha384)):
        digest = algorithm(b"abc\n").hexdigest()
        good = f"{digest}  calc-data\n".encode()
        result = call(name, "--check", "-", data=good)
        assert (result.returncode, result.stdout, result.stderr) == (0, b"calc-data: OK\n", b""), result
        bad = ("0" * len(digest) + "  calc-data\n").encode()
        result = call(name, "--check", "-", data=bad)
        assert result.returncode == 1 and b"FAILED" in result.stdout, result

    def check(cmd, expected):
        result = sp.run([shutil.which("bash"), "-c", cmd], cwd=work, capture_output=True,
                        env={**os.environ, "LC_ALL": "C", "PATH": str(work)}, timeout=5)
        observed = result.stdout.decode("utf-8").rstrip()
        expected = expected.replace("/libexec/uutils/", str(work) + "/")
        assert observed == expected, (cmd, observed, expected, result.stderr)

    exercise(check, 1)

    print("PASS expr, shuf, sum, sha224sum and sha384sum positive and negative checks")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="uutils-r6-") as temporary:
        self_test(Path(temporary))
