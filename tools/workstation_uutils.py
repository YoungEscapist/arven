"""Optional Rust coreutils in the logged-in Workstation shell only."""
import os
from pathlib import Path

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
SHELL = b'if ! test -f /run/safe-profile && ! test -f /run/nx-busybox; then export PATH=/libexec/uutils:$PATH; fi\n'


def stage(root, *, extra=False, files=False):
    commands = WITH_FILES if files else EXPANDED_COMMANDS if extra else COMMANDS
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
    return SHELL
