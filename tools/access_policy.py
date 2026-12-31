"""Build-time cross-checks for system-only Nith access proposals."""
from dataclasses import dataclass
from itertools import product
from pathlib import Path
import os
import shlex
import subprocess as sp
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "build/doas-rs"
ORACLE = ROOT / "build/access-rattle"
ACCOUNT_FILE = ROOT / "configs/console/etc/passwd"


@dataclass(frozen=True)
class Proposal:
    provider: str
    data: bytes
    rules: tuple


def run(cmd, stdin=b"", *, ok=(0,)):
    # Path("./binary") loses the leading ./; keep the exact local program.
    executable = Path(cmd[0]).absolute()
    result = sp.run([executable, *cmd[1:]], input=stdin, capture_output=True, timeout=15,
                    env={"LC_ALL": "C", "PATH": "/bin"})
    if result.returncode not in ok or result.stderr:
        raise ValueError(f"{Path(cmd[0]).name} rejected the access proposal")
    return result.returncode, result.stdout


def matrix(engine):
    rows = list(product((0, 1), repeat=8))
    data = "".join("access " + " ".join(map(str, row)) + "\n" for row in rows)
    _, reply = run([engine], data.encode())
    if len(reply) != 2 * len(rows) or reply[1::2] != b"\n" * len(rows):
        raise ValueError("noncanonical Rattle reply")
    decisions = dict(zip(rows, reply.split(b"\n")[:-1], strict=True))
    for row in rows:
        wanted = (b"2" if row[-1] else b"1") if all(row[:6]) and not row[6] else b"0"
        if decisions[row] != wanted:
            raise ValueError("Rattle decision mismatch")
    return decisions


def check_confirmation(engine):
    """The final PAM check is enabled only in the disposable console guest."""
    rows = list(product((0, 1), repeat=5))
    data = "".join("confirm " + " ".join(map(str, row)) + "\n" for row in rows)
    _, reply = run([engine], data.encode())
    expected = b"".join(b"2\n" if all(row) else b"0\n" for row in rows)
    if reply != expected:
        raise ValueError("Rattle final confirmation mismatch")


def compile_policy(source, nith, engine, *, passwd=ACCOUNT_FILE, client=CLIENT, show=False):
    """Compile once, then inspect exactly those bytes against the guest account database."""
    if not os.getuid() or not os.geteuid():
        raise ValueError("use an ordinary build account")
    _, data = run([nith, "access", source])
    return verify_policy(data, engine, passwd=passwd, client=client, show=show)


def verify_policy(data, engine, *, passwd=ACCOUNT_FILE, client=CLIENT, show=False):
    """Check a standalone plan or the exact plan emitted with the ninit graph."""
    if not os.getuid() or not os.geteuid():
        raise ValueError("use an ordinary build account")
    if len(data) > 65536 or not data.endswith(b"\n"):
        raise ValueError("invalid compiled plan size")
    header, *lines = data.decode("utf-8").split("\n")[:-1]
    version, provider, count = header.split("\t")
    if version != "nith-access-1" or str(len(lines)) != count or len(lines) > 64:
        raise ValueError("invalid compiled plan header")
    table = matrix(engine)
    rules = []
    with tempfile.TemporaryDirectory(prefix="access-") as tmp:
        plan = Path(tmp) / "access.plan"
        plan.write_bytes(data)
        base = [client, "--plan", plan, "--passwd", passwd]
        _, summary = run([*base, "check"])
        if show:
            print(summary.decode("ascii").rstrip())
        for line in lines:
            kind, uid, subject, target, command, *args = line.split("\t")
            query = [*base, "explain", subject, target, "--", command, *args]
            status, text = run(query, ok=(0, 1))
            answer = table[1, 1, 1, 1, 1, int(kind == "permit"), int(kind == "deny"), 0]
            if ((status == 0) != (answer == b"1") or
                    (status == 0 and b"authentication required" not in text) or
                    (status == 1 and text != b"deny: explicit deny\n")):
                raise ValueError("Rust and Rattle disagree on a rule")
            if show:
                print("  " + shlex.join(["doas-rs", *query[len(base):]]))
                print("    " + text.decode("ascii").rstrip())
            rules.append((kind, int(uid), subject, target, command, *args))
    return Proposal(provider, data, tuple(rules))


def stage(root, proposal):
    """Only the simulator may be included in an installable Workstation."""
    if proposal.provider == "none":
        return b""
    if proposal.provider != "doas-rs":
        raise ValueError("sudo-rs requires the dedicated disposable authentication test VM")
    from workstation_desktop import include
    include(root, CLIENT, "bin/doas-rs", "access")
    plan = root / "etc/nixith/access.plan"
    plan.write_bytes(proposal.data)
    plan.chmod(0o444)
    if (root / "bin/doas-rs").stat().st_mode & 0o6000:
        raise ValueError("unexpected set-ID permission on the simulator")
    print(f"doas-rs: {len(proposal.rules)} verified proposal rows, simulation only")
    return (b"echo 'doas-rs   simulation only    doas-rs list-self    doas-rs diff-self FILE'\n"
            b"echo '          doas-rs explain-self -- /bin/id -u'\n"
            b"echo '          doas-rs example-self    doas-rs preview-self FILE'\n")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Explain all rules without executing commands.",
                                     allow_abbrev=False)
    parser.add_argument("source", type=Path)
    parser.add_argument("--engine", type=Path, default=ORACLE)
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--passwd", type=Path, default=ACCOUNT_FILE)
    args = parser.parse_args()
    try:
        compile_policy(args.source, args.nith, args.engine, passwd=args.passwd, show=True)
    except (ValueError, OSError, sp.TimeoutExpired) as exc:
        parser.error(str(exc))
