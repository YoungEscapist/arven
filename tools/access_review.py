"""Read-only system.access reports from a separate guest. Never boot a proposal."""
from contextlib import ExitStack
import re
import stat
import subprocess as sp

import access_choice as choice
import portable
import vm_runtime as vm

IMAGE = "review.cpio"
CONTEXT = b"NX-REVIEW Linux 7.4.0 ninit uid=1000 gid=1000"
TITLE = "Access Lab  /  simulation only  /  UID 1000  /  system.access (imports ignored)"
BAD = "invalid or incomplete policy review"
PROVIDERS = (*choice.NAMES, "none")
DECISIONS = {
    "authenticate": "authenticate  exact rule, authentication required",
    "explicit": "deny  explicit deny",
    "arguments": "deny  arguments differ",
    "command": "deny  command not listed for subject",
    "absent": "deny  no rule for current uid",
    "disabled": "deny  provider disabled",
}


def inventory():
    # The reviewed compiler guest supplies only boot files, never a compiled
    # policy, an authentication program, a shell login or a mutable service.
    expected = {key: value for key, value in choice.inventory().items()
                if not key.startswith((b"expected/", b"project/"))
                and key not in (b"expected", b"bin/nith", b"etc/passwd", b"etc/group")}
    for name in (b"bin/review", b"bin/access-rattle", b"lib/selection/libpthread.so.0"):
        expected[name] = (stat.S_IFREG | 0o755, None)
    return expected


def inspect(base):
    def inspector(elf):
        return (elf.startswith(b"\x7fELF\x02\x01") and b"NX-REVIEW" in elf
                and b"/project/request" in elf and b"/project/first.nith" in elf
                and b"/bin/access-rattle" in elf)

    def engine(elf):
        return (elf.startswith(b"\x7fELF\x02\x01") and b"review" in elf and b"snapshot" in elf
                and b"confirm" in elf and b"/project/request" not in elf)

    choice.inspect_layer(base, inventory(), validators={b"bin/review": inspector, b"bin/access-rattle": engine})


def verify(base, rows):
    if vm.sha(base) != rows[IMAGE]:
        raise ValueError("review image checksum mismatch")
    inspect(base)


def request(compare, login, argv, *, audit=False):
    if audit and (compare or argv):
        raise ValueError("the audit requires exactly one policy and no command")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", login) or login in ("root", "nobody", "nogroup"):
        raise ValueError("expected one regular installer login")
    if len(argv) > 17 or (argv and not argv[0].startswith("/")):
        raise ValueError("expected an absolute command and at most 16 arguments")
    for pos, word in enumerate(argv):
        if (any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in word)
                or len(word.encode("utf-8")) > (256 if pos else 255)):
            raise ValueError("oversized command or unsupported control character")
    mode = "audit" if audit else "compare" if compare else "review"
    fields = ("nith-review-1", mode, login, *argv, "")
    return "\0".join(fields).encode("utf-8")


def number(token):
    if not re.fullmatch(r"0|[1-9][0-9]?", token) or int(token) > 64:
        raise ValueError(BAD)
    return int(token)


def summary(triple):
    name, a, d = triple
    permit, deny = number(a), number(d)
    if name not in PROVIDERS or permit + deny > 64 or (name == "none") != (permit + deny == 0):
        raise ValueError(BAD)
    return name, permit, deny


def decision(pair):
    name, reason = pair
    if name not in PROVIDERS or reason not in DECISIONS or (name == "none") != (reason == "disabled"):
        raise ValueError(BAD)
    return f"{name}  {DECISIONS[reason]}"


def format_counts(row):
    name, permit, deny = row
    return f"{name}  authenticate {permit}  deny {deny}"


def audit_summary(record):
    if record == b"NX-REVIEW audit-failed":
        raise ValueError("the independent Rattle check failed or disagreed with Rust")
    prefix = b"NX-REVIEW audit "
    if not record.startswith(prefix) or not record.isascii():
        raise ValueError(BAD)
    name, *counts = record[len(prefix):].decode("ascii").split(" ")
    if (name not in PROVIDERS or len(counts) != 8
            or any(not re.fullmatch(r"0|[1-9][0-9]{0,3}", token) for token in counts)):
        raise ValueError(BAD)
    paths, vectors, disabled, absent, unlisted, args, explicit, auth = map(int, counts)
    total = (paths + 1) * (vectors + 1)
    rules = explicit + auth
    if name == "none":
        if (paths, vectors, disabled, absent, unlisted, args, rules) != (0, 0, 1, 0, 0, 0, 0):
            raise ValueError(BAD)
    elif (disabled or absent or min(paths, vectors) < 1 or max(paths, vectors) > rules
          or rules > min(64, paths * vectors) or unlisted != vectors + 1
          or args != paths * (vectors + 1) - rules):
        raise ValueError(BAD)
    return 0, "\n".join((TITLE,
        f"{name}  rules {rules}  commands {paths}  argument vectors {vectors}",
        f"Rust + Rattle  {total} checks  0 differences",
        f"authenticate {auth}  deny {total - auth}",
        f"deny reasons  explicit {explicit}  arguments {args}  unlisted {unlisted}  disabled {disabled}"))


def report(result, *, compare, query, audit=False):
    """Return only fixed text, canonical counts and allowlisted verdicts. Drop all other guest output."""
    if result.returncode or len(result.stdout) > 65536:
        raise ValueError(BAD)
    records = [line for line in result.stdout.splitlines()
               if line.startswith((b"NX-REVIEW", b"NIXITH-SHUTDOWN"))]
    if len(records) != 3 or records[0] != CONTEXT or records[2] != b"NIXITH-SHUTDOWN":
        raise ValueError(BAD)
    if records[1] == b"NX-REVIEW rejected":
        raise ValueError("Nith policy rejected. Check system.access and the simulated login.")
    if audit:
        if compare or query:
            raise ValueError(BAD)
        return audit_summary(records[1])
    prefix = b"NX-REVIEW two " if compare else b"NX-REVIEW one "
    if not records[1].startswith(prefix) or not records[1].isascii():
        raise ValueError(BAD)
    words = records[1][len(prefix):].decode("ascii").split(" ")
    required = (4 if compare else 2) if query else (10 if compare else 3)
    if len(words) != required:
        raise ValueError(BAD)
    if query:
        first = decision(words[:2])
        if not compare:
            return int(words[1] != "authenticate"), f"{TITLE}\n{first}"
        second = decision(words[2:])
        return int(first != second), f"{TITLE}\nbefore  {first}\nafter   {second}"
    before = summary(words[:3])
    if not compare:
        return 0, f"{TITLE}\n{format_counts(before)}"
    after = summary(words[3:6])
    removed = (number(words[6]), number(words[7]))
    added = (number(words[8]), number(words[9]))
    for old, new, drop, add in zip(before[1:], after[1:], removed, added, strict=True):
        if drop > old or add > new or old - drop != new - add:
            raise ValueError(BAD)
    changed = before[0] != after[0] or any(removed) or any(added)
    return int(changed), "\n".join((TITLE,
        "before  " + format_counts(before), "after   " + format_counts(after),
        format_counts(("removed", *removed)), format_counts(("added  ", *added))))


def review(archive, rows, paths, login, argv, tcg, *, audit=False):
    if len(paths) not in (1, 2):
        raise ValueError("expected one or two proposals")
    compare = len(paths) == 2
    data = request(compare, login, argv, audit=audit)
    files = [(b"project/first.nith", choice.snapshot(paths[0], limit=65536)), (b"project/request", data)]
    if compare:
        files.append((b"project/second.nith", choice.snapshot(paths[1], limit=65536)))
    with ExitStack() as stack:
        kfd, kernel = portable.memory(archive, "bzImage", stack)
        if vm.sha(kernel) != rows["bzImage"] or vm.kernel_version(kernel) != "7.4.0":
            raise ValueError("expected the reviewed Linux 7.4.0 kernel")

        def extend(base, stream):
            verify(base, rows)
            choice.append_files(stream, files)

        ifd, initrd = portable.memory(archive, IMAGE, stack, extend=extend)
        cmd = choice.command(kernel, initrd, tcg)
        cmd[cmd.index("-append") + 1] += " nixith.review-test=1"
        try:
            result = sp.run(cmd, pass_fds=(kfd, ifd), stdin=sp.DEVNULL,
                            stdout=sp.PIPE, stderr=sp.STDOUT, timeout=100 if tcg else 40)
        except sp.TimeoutExpired:
            raise ValueError("policy review VM timed out") from None
    return report(result, compare=compare, query=bool(argv), audit=audit)
