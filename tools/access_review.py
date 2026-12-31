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


def request(compare, login, argv, *, audit=False, audit_diff=False, audit_compare=False):
    if audit_compare and (not compare or not argv or audit or audit_diff):
        raise ValueError("the audited comparison requires two policies and one command")
    if audit_diff and (not compare or audit or argv):
        raise ValueError("the audit diff requires exactly two policies and no command")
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
    if audit_compare:
        mode = "audit-compare"
    else:
        mode = "audit-diff" if audit_diff else "audit" if audit else "compare" if compare else "review"
    fields = ("nith-review-1", mode, login, *argv, "")
    return "\0".join(fields).encode("utf-8")


def number(token, limit=64):
    if not re.fullmatch(r"0|[1-9][0-9]{0,4}", token) or int(token) > limit:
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


def audit_fields(record, prefix):
    if record == b"NX-REVIEW audit-failed":
        raise ValueError("the independent Rattle check failed or disagreed with Rust")
    if not record.startswith(prefix) or not record.isascii():
        raise ValueError(BAD)
    return record[len(prefix):].decode("ascii").split(" ")


def audit_summary(record):
    name, *counts = audit_fields(record, b"NX-REVIEW audit ")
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


def audit_side(fields):
    name, permit, deny = summary(fields[:3])
    paths, vectors = map(number, fields[3:])
    rules = permit + deny
    if rules:
        if not (1 <= min(paths, vectors) <= max(paths, vectors) <= rules <= paths * vectors):
            raise ValueError(BAD)
    elif paths or vectors:
        raise ValueError(BAD)
    return name, permit, deny, paths, vectors


def audit_diff_summary(record):
    words = audit_fields(record, b"NX-REVIEW audit-diff ")
    if len(words) != 17:
        raise ValueError(BAD)
    before, permit1, deny1, paths1, vectors1 = audit_side(words[:5])
    after, permit2, deny2, paths2, vectors2 = audit_side(words[5:10])
    paths, vectors = (number(token, 128) for token in words[10:12])
    if not (max(paths1, paths2) <= paths <= paths1 + paths2
            and max(vectors1, vectors2) <= vectors <= vectors1 + vectors2):
        raise ValueError(BAD)
    total = (paths + 1) * (vectors + 1)
    kept, gained, lost, same, changed = (number(token, total) for token in words[12:])
    shared_paths = paths1 + paths2 - paths
    shared_vectors = vectors1 + vectors2 - vectors
    shared_cells = shared_paths * shared_vectors
    known_cells = paths1 * vectors1 + paths2 * vectors2 - shared_cells
    if (kept + lost != permit1 or kept + gained != permit2
            or kept + gained + lost + same + changed != total
            or kept > shared_cells or kept + gained + lost > known_cells
            or max(abs(deny1 - deny2), vectors - shared_vectors) > gained + lost + changed):
        raise ValueError(BAD)
    if before == after == "none":
        if changed:
            raise ValueError(BAD)
    elif "none" in (before, after):
        # The disabled side has a unique reason for every case.
        if same:
            raise ValueError(BAD)
    else:
        # A path known on just one side changes the denial reason, including
        # for the unlisted vector. On shared paths only explicit denies can
        # change a denial reason.
        exclusive_paths = paths - shared_paths
        exclusive_cases = exclusive_paths * (vectors + 1)
        changed_min = max(exclusive_paths, exclusive_cases - lost - gained)
        changed_max = exclusive_cases + min(deny1 + deny2, shared_paths * vectors - kept)
        if not changed_min <= changed <= changed_max:
            raise ValueError(BAD)
    different = before != after or bool(gained or lost or changed)
    return int(different), "\n".join((TITLE,
        f"Simulation only  uid=1000  provider={before} -> {after}",
        f"Rust + Rattle  before={(paths1 + 1) * (vectors1 + 1)}"
        f"  after={(paths2 + 1) * (vectors2 + 1)}  engine-mismatches=0",
        f"Joint cases={total}  paths={paths + 1}  vectors={vectors + 1}  (including unlisted)",
        f"authenticate  kept={kept}  gained={gained}  lost={lost}",
        f"deny  same={same}  reason-changed={changed}",
        f"policy-changed={str(different).lower()}"))


def audit_compare_summary(record):
    words = audit_fields(record, b"NX-REVIEW audit-compare ")
    # Every active policy in this guest belongs to the single simulated UID.
    # An unmapped account must be rejected before the report is produced.
    if len(words) != 4 or "absent" in words:
        raise ValueError(BAD)
    first, second = decision(words[:2]), decision(words[2:])
    return int(words[:2] != words[2:]), "\n".join((
        TITLE,
        "Rust + Rattle  both policies checked  exact request",
        "before  " + first,
        "after   " + second,
    ))


def report(result, *, compare, query, audit=False, audit_diff=False, audit_compare=False):
    """Return only fixed text, canonical counts and allowlisted verdicts. Drop all other guest output."""
    if audit_compare and (not compare or not query or audit or audit_diff):
        raise ValueError(BAD)
    if audit_diff and (not compare or audit or query):
        raise ValueError(BAD)
    if result.returncode or len(result.stdout) > 65536:
        raise ValueError(BAD)
    records = [line for line in result.stdout.splitlines()
               if line.startswith((b"NX-REVIEW", b"NIXITH-SHUTDOWN"))]
    if len(records) != 3 or records[0] != CONTEXT or records[2] != b"NIXITH-SHUTDOWN":
        raise ValueError(BAD)
    if records[1] == b"NX-REVIEW rejected":
        raise ValueError("Nith policy rejected. Check system.access and the simulated login.")
    if audit_compare:
        return audit_compare_summary(records[1])
    if audit_diff:
        return audit_diff_summary(records[1])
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


def review(archive, rows, paths, login, argv, tcg, *, audit=False, audit_diff=False, audit_compare=False):
    if len(paths) not in (1, 2):
        raise ValueError("expected one or two proposals")
    compare = len(paths) == 2
    options = dict(audit=audit, audit_diff=audit_diff, audit_compare=audit_compare)
    data = request(compare, login, argv, **options)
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
    return report(result, compare=compare, query=bool(argv), **options)
