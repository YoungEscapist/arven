#!/usr/bin/env python3
"""Exercise the Access Lab r7 archive's offline project selection CLI."""
import argparse
from contextlib import suppress
import os
from pathlib import Path
import re
import signal
import subprocess as sp
import sys
import tempfile


PROVIDERS = (b"doas-rs", b"sudo-rs")
PERMIT = b'permit = [["demo", "root", "/libexec/nixith/identity", "--uid"]]'
MARKER = b"access-selection-private-fixture-217"


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def replace_once(data, old, new):
    require(data.count(old) == 1, "unexpected fixture template")
    return data.replace(old, new)


def exercise(archive, work, tcg):
    command = [sys.executable, "-I", archive]
    acceleration = ("--tcg",) if tcg else ()

    def run(label, *args, rejected=False):
        with sp.Popen([*command, *args], cwd=work, stdin=sp.DEVNULL,
                      stdout=sp.PIPE, stderr=sp.PIPE, start_new_session=True) as process:
            try:
                stdout, stderr = process.communicate(timeout=120)
            except sp.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                raise AssertionError(f"{label} timed out") from None
        if rejected:
            require(process.returncode > 0, f"{label} did not exit with a clean error")
            require(not stdout, f"{label} wrote to stdout")
            require(stderr.strip(), f"{label} lacked a stderr diagnostic")
            require(MARKER not in stderr, f"{label} disclosed project contents")
            require(b"Traceback" not in stderr, f"{label} exposed a Python traceback")
        else:
            require(process.returncode == 0, f"{label} failed (exit {process.returncode})")
            require(not stderr, f"{label} wrote to stderr")
            require(stdout, f"{label} produced no output")
        return stdout

    def fixture(name, data):
        (work / name).write_bytes(data)
        return name

    def check_example(data, provider):
        provider_lines = re.findall(rb"^[ \t]*provider[ \t]*=[ \t]*([^\r\n]+)", data, re.M)
        require(provider_lines == [provider], "example has incorrect provider")
        require(PERMIT in [line.strip() for line in data.splitlines()],
                "example is missing the fixed permit rule")
        declarations = re.findall(rb"^[ \t]*(?:service|target)[ \t][^\n]*", data, re.M)
        require(declarations == [b"target boot {}"], "example needs only the empty Nith boot target")

    compact = run("default example", "--example")
    check_example(compact, b"doas-rs")
    require(compact == run("explicit doas example", "--example", "--provider", "doas-rs"),
            "explicit doas example differs from default")
    check_example(run("explicit sudo example", "--example", "--provider", "sudo-rs"), b"sudo-rs")
    edited = replace_once(compact, b"provider = doas-rs", b"provider = sudo-rs")

    baseline = {}
    for provider in PROVIDERS:
        name = provider.decode("ascii")
        for mode in ("--source", "--plan"):
            baseline[provider, mode] = run(f"{name} {mode}", "--provider", name, mode)
    full_doas = baseline[b"doas-rs", "--source"]
    full_sudo = baseline[b"sudo-rs", "--source"]
    require(full_doas != full_sudo, "provider source baselines are indistinguishable")
    require(baseline[b"doas-rs", "--plan"] != baseline[b"sudo-rs", "--plan"],
            "provider plan baselines are indistinguishable")

    bogus_passwd = b"demo:x:9999:9999:" + MARKER + b":/invalid:/bin/false\n"
    fixture("passwd", bogus_passwd)
    (work / "etc").mkdir()
    fixture("etc/passwd", bogus_passwd)
    (work / "projects").mkdir()
    fixture("projects/passwd", bogus_passwd)

    projects = (
        (b"doas-rs", "--plan", "projects/commented.nith",
         b"# " + MARKER + b"\n" + compact + b"\n# trailing comment\n"),
        (b"sudo-rs", "--source", "projects/edited.nith", edited),
        (b"doas-rs", "--source", "full-doas.nith", full_doas),
        (b"sudo-rs", "--plan", "full-sudo.nith", full_sudo),
    )
    for provider, mode, name, data in projects:
        actual = run(name, "--project", fixture(name, data), mode, *acceleration)
        require(actual == baseline[provider, mode], f"{name} did not match the provider baseline")

    fixture("imported.nith", b"# An otherwise harmless adjacent source.\n")
    malformed = (
        ("changed-command", replace_once(compact, b"/libexec/nixith/identity", b"/" + MARKER)),
        ("changed-argument", replace_once(compact, b"--uid", b"--" + MARKER)),
        ("changed-subject", replace_once(compact, b'"demo"', b'"' + MARKER + b'"')),
        ("changed-hostname", replace_once(compact, b'"access-test"', b'"my-lab"')),
        ("extra-service", compact + b'\nservice extra { exec = ["/bin/review"] }\n'),
        ("extra-setup", replace_once(compact, b'init = ninit', b'init = ninit\n    setup = { language = en }')),
        ("changed-timeout", replace_once(full_doas, b"start_timeout = 4s", b"start_timeout = 5s")),
        ("explicit-import", compact + b'\nimport "imported.nith"\n'),
        ("bad-syntax", compact + b'\n"unterminated'),
        ("oversize", compact + b"\n#" + b"x" * 8192),
    )
    for name, data in malformed:
        path = fixture(name + ".nith", b"# " + MARKER + b"\n" + data)
        run(name, "--project", path, "--plan", *acceleration, rejected=True)

    empty = fixture("empty.nith", b"")
    os.mkfifo(work / "fifo.nith")
    os.symlink("full-doas.nith", work / "symlink.nith")
    for path in (empty, "fifo.nith", "symlink.nith", "projects", "missing.nith"):
        run(path, "--project", path, "--plan", *acceleration, rejected=True)

    for label, args in (
        ("provider conflict", ("--plan", "--provider", "doas-rs")),
        ("repeated project", ("--plan", "--project", "full-sudo.nith")),
        ("example conflict", ("--example",)),
        ("check conflict", ("--check",)),
    ):
        run(label, "--project", "full-doas.nith", *args, rejected=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--tcg", action="store_true")
    args = parser.parse_args()
    try:
        archive = args.archive.resolve(strict=True)
        require(archive.is_file(), "archive must be a regular file")
        with tempfile.TemporaryDirectory(prefix="access-selection-cli-") as directory:
            exercise(archive, Path(directory), args.tcg)
    except (AssertionError, OSError) as error:
        parser.exit(1, f"access selection CLI: {error}\n")
    print("Access Lab project selection CLI passed")


if __name__ == "__main__":
    main()
