"""Optional Rust coreutils in the logged-in Workstation shell only."""
import os
from pathlib import Path
import subprocess as sp

import image
from workstation_desktop import include

BINARY = Path("/nix/store/v5hw4rvmmgdwfnsa1djnzhpykk37xl4l-uutils-coreutils-0.13.0/bin/coreutils")
DIGEST = "aed84d0da2aff1586562bec3158093a06a57bfaf7f57c7fa6473af02beea3b5d"
ORIGINAL_COMMANDS = (
    "basename", "cat", "chmod", "cp", "cut", "date", "df", "dirname", "du", "env", "head",
    "id", "ln", "ls", "mkdir", "mktemp", "mv", "nproc", "readlink", "realpath", "rm",
    "rmdir", "seq", "sha256sum", "sort", "stat", "tail", "tee", "touch", "tr", "uname",
    "uniq", "wc", "whoami",
)
TEXT_COMMANDS = ("base64", "comm", "fold", "nl", "paste")
ADDITIONAL_TEXT_COMMANDS = ("expand", "join", "tac", "tsort", "unexpand")
SESSION_COMMANDS = ("arch", "groups", "printenv", "pwd", "tty")
COMMANDS = tuple(sorted(ORIGINAL_COMMANDS + TEXT_COMMANDS + ADDITIONAL_TEXT_COMMANDS + SESSION_COMMANDS))
EXTRA_COMMANDS = ("base32", "basenc", "cksum", "fmt", "numfmt")
EXPANDED_COMMANDS = tuple(sorted(COMMANDS + EXTRA_COMMANDS))
FILE_COMMANDS = ("b2sum", "csplit", "od", "sha512sum", "split")
WITH_FILES = tuple(sorted(EXPANDED_COMMANDS + FILE_COMMANDS))
FILESYSTEM_COMMANDS = ("install", "link", "mkfifo", "truncate", "unlink")
WITH_FILESYSTEM = tuple(sorted(WITH_FILES + FILESYSTEM_COMMANDS))
LISTING_COMMANDS = ("dir", "dircolors", "pathchk", "pr", "vdir")
WITH_LISTING = tuple(sorted(WITH_FILESYSTEM + LISTING_COMMANDS))
CALCULATION_COMMANDS = ("expr", "sha224sum", "sha384sum", "shuf", "sum")
WITH_CALCULATION = tuple(sorted(WITH_LISTING + CALCULATION_COMMANDS))
PROCESS_COMMANDS = ("nice", "nohup", "sleep", "timeout", "uptime")
WITH_PROCESS = tuple(sorted(WITH_CALCULATION + PROCESS_COMMANDS))
R13_COMMANDS = ("more", "ptx", "stty", "sync", "yes")
WITH_R13 = tuple(sorted(WITH_PROCESS + R13_COMMANDS))
R17_COMMANDS = ("chgrp", "chown", "dd", "echo", "hostname", "printf")
REVIEWED = tuple(sorted(WITH_R13 + R17_COMMANDS))
SHELL = b'if ! test -f /run/safe-profile && ! test -f /run/nx-busybox; then export PATH=/libexec/uutils:$PATH; fi\n'
HEADER = b"nith-uutils-1\n"


def selected(plan):
    """Only make links to reviewed applets, even for an unexpected compiler reply."""
    fields = plan.removeprefix(HEADER).decode("ascii").splitlines()
    names = tuple(field.removeprefix("command\t") for field in fields)
    if (names != tuple(sorted(set(names)))
            or plan != HEADER + b"".join(f"command\t{name}\n".encode() for name in names)):
        raise ValueError("expected a canonical Nith selection of uutils commands")
    for name in names:
        if name not in REVIEWED:
            raise ValueError(f"unsupported interactive uutils command: {name[:48]!r}")
    return names


def catalog(plan: bytes | None) -> tuple[str, ...]:
    """Keep earlier images reproducible with their original interactive catalog."""
    names = selected(plan) if plan is not None else ()
    if any(name in R17_COMMANDS for name in names):
        return REVIEWED
    if any(name in R13_COMMANDS for name in names):
        return WITH_R13
    return WITH_PROCESS


def compile_profile(nith, profile):
    result = sp.run([Path(nith).absolute(), "uutils", Path(profile).absolute()], stdin=sp.DEVNULL,
                    capture_output=True, timeout=15, env={"LC_ALL": "C", "PATH": "/bin"})
    if result.returncode or result.stderr:
        raise ValueError("nith rejected the uutils profile")
    selected(result.stdout)
    return result.stdout


def document(names):
    # This is the interactive selection only. Never copy unrelated source
    # comments, service definitions, user data or access proposals into it.
    return ('system {\n    hostname = "nixith"\n    init = ninit\n    desktop = iwc\n'
            '    uutils = [' + ", ".join(names) + ']\n}\n\ntarget boot {}\n').encode("ascii")


def stage(root, *, extra=False, files=False, plan=None):
    if plan is not None:
        if files or extra:
            raise ValueError("choose a Nith profile or a built-in uutils selection")
        commands = selected(plan)
    else:
        commands = WITH_FILES if files else EXPANDED_COMMANDS if extra else COMMANDS
    if commands:
        install_commands(root, commands)
    if plan is not None:
        (root / "etc/nixith/uutils.plan").write_bytes(plan)
        (root / "etc/nixith/uutils.nith").write_bytes(document(commands))
    return SHELL if commands else b""


def install_commands(root, commands):
    binary = Path(os.environ.get("UUTILS_COREUTILS", BINARY))
    if not binary.is_file() or image.sha(binary) != DIGEST:
        raise ValueError("expected the pinned uutils coreutils 0.13.0 executable")
    available = image.run(binary, "--list").splitlines()
    if not set(commands).issubset(available) or len(set(commands)) != len(commands):
        raise ValueError("uutils applet set mismatch")
    dest = "libexec/uutils/coreutils"
    include(root, binary, dest, "uutils")
    for command in commands:
        (root / "libexec/uutils" / command).symlink_to("coreutils")
    (root / "etc/nixith/coreutils").write_text("uutils 0.13.0\n" + " ".join(commands) + "\n")
    print(f"uutils 0.13.0: {len(commands)} interactive commands")


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--nith", type=Path, required=True)
    parser.add_argument("profile", type=Path)
    args = parser.parse_args()
    try:
        sys.stdout.buffer.write(compile_profile(args.nith, args.profile))
        sys.stdout.buffer.flush()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"uutils: {error}")
