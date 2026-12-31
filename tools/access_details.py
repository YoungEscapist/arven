"""Verify the fixed Nith inputs and effective rules in one sealed Access Lab guest."""
import hashlib
import mmap
import stat

from nixith_newc import records

PAIRED_LIBRARY = b"lib/auth/libnx_policy.so"
PAIRED_READY = b"NX-PAIRED 544 ok pid="
PAIRED_VERIFIER = b"bin/verdict-probe"
PAIRED_SYMBOLS = (b"nx_access_vote\0", b"nx_access_snapshot\0", b"nx_access_confirm\0")
SERVICE_PLAN = "8809ecb3d7543979142d8be16b0344dccf3dd90eb25f3fe7c47ab28c291c09d4"
CONTROLLER_PLAN = "07ec2f3b09b8c6b9c32516df58553ffc2b33f5ee7b7256f31cc990d361775a4b"
DISPATCH = b"00001202"
ACTION = "/libexec/nixith/identity --uid"
DOAS_RULE = (b"nith-access-1\tdoas-rs\t2\ndeny\t1000\tdemo\troot\t/bin/sh\n"
             b"permit\t1000\tdemo\troot\t/libexec/nixith/identity\t--uid\n")
SUDO_RULE = (b'Defaults secure_path="/bin"\nDefaults timestamp_timeout=0\n'
             b'Defaults passwd_tries=1\nDefaults !pwfeedback\n'
             b'demo ALL=(root) PASSWD: /libexec/nixith/identity --uid\n')


def sha(value):
    return hashlib.sha256(value).hexdigest()


# Only these known, printable Nith sources can be displayed on the host terminal.
COMMON = {
    b"etc/passwd": "31521f559c29fea2611ab1a9273788b217e8c7028c662b21ba17783c5ae0a93a",
    b"etc/group": "e529f6b1d4f05def46c85d3c8e08631787d61d5e446618ac87bcd3feb3c5fe21",
    b"etc/nixith/services/dispatch": sha(DISPATCH),
}
EXPECTED = {
    "doas-rs": {
        **COMMON,
        b"etc/nixith/services/plan": SERVICE_PLAN,
        b"etc/nixith/allow.nith": "5564b3b1a5ee3cd753e1620d4532e005774a65dba341ca57c373ed21482a8d5e",
        b"etc/nixith/deny.nith": "152159e9062ab09c185a2d3d6bf72b74cf631081cb0182acf096729dd50a684f",
        b"etc/nixith/access.plan": sha(DOAS_RULE),
    },
    "sudo-rs": {
        **COMMON,
        b"etc/nixith/services/plan": CONTROLLER_PLAN,
        b"etc/nixith/allow.nith": "1de15d7c4c788089ce1e91fe74d400ad2747ba2c2eefa086b7c62d5e5d8b0194",
        b"etc/sudoers-rs": sha(SUDO_RULE),
    },
}


def read(data, provider):
    """Check a single, sorted newc layer. Never extract paths or run programs."""
    if provider not in EXPECTED:
        raise ValueError("unknown Access Lab provider")
    expected = EXPECTED[provider]
    found = {}
    paired = set()
    previous = b""
    for name, mode, start, end in records(data, 0):
        if name is None:
            if end != len(data):
                raise ValueError("unexpected layer after the Access Lab guest")
            break
        if name <= previous or mode & 0o6000:
            raise ValueError("out-of-order, duplicate or set-ID Access Lab member")
        previous = name
        if name.rsplit(b"/", 1)[-1] in (b"libnx_policy.so", b"verdict-probe"):
            if (provider != "doas-rs" or name not in (PAIRED_LIBRARY, PAIRED_VERIFIER)
                    or mode != stat.S_IFREG | 0o755 or not 0 < end - start <= 4 << 20):
                raise ValueError("unexpected Access Lab verifier or Rattle library")
            # Structural inspection only. The outer manifest covers the whole
            # guest. No extraction, dlopen or execution is needed on the host.
            value = data[start:end]
            if (not value.startswith(b"\x7fELF\x02\x01\x01")
                    or b"libnx_policy.so\0" not in value
                    or any(symbol not in value for symbol in PAIRED_SYMBOLS)
                    or (name == PAIRED_VERIFIER and PAIRED_READY not in value)):
                raise ValueError("invalid paired Access Lab component")
            paired.add(name)
        elif name in expected:
            if not stat.S_ISREG(mode) or not 0 < end - start <= 8192:
                raise ValueError("expected a small regular Access Lab file")
            value = data[start:end]
            if sha(value) != expected[name]:
                raise ValueError("unexpected Access Lab contents in " + name.decode("ascii"))
            found[name] = value
        elif (name in (b"etc/shadow", b"etc/sudoers", b"etc/sudoers-rs")
              or (name.startswith(b"etc/nixith/") and name not in
                  (b"etc/nixith/services", b"etc/nixith/console-input"))):
            raise ValueError("unexpected policy or account state in the Access Lab guest")
        elif name in (b"etc", b"etc/nixith", b"etc/nixith/services") and not stat.S_ISDIR(mode):
            raise ValueError("invalid Access Lab configuration directory")
    if provider == "doas-rs" and paired != {PAIRED_LIBRARY, PAIRED_VERIFIER}:
        raise ValueError("missing Rust or Rattle component")
    if found.keys() != expected.keys():
        raise ValueError("missing Access Lab configuration")
    return found


def inspect(path, provider):
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        return read(data, provider)


def summary(files, provider):
    graph = sha(files[b"etc/nixith/services/plan"])
    source = sha(files[b"etc/nixith/allow.nith"])
    lines = [
        f"NixithOS Next  /  Access Lab r7  /  {provider}  /  Linux 7.4.0",
        f"  Nith    {source}", f"  ninit   {graph}",
        "", "boot -> access-test   /bin/check-access",
    ]
    if provider == "doas-rs":
        lines += ["  controller starts nx-verifier   /bin/verdict-probe serve",
                  "  Rust + Rattle     544 checks before readiness, then both on each request",
                  "  on request        nx-identity   " + ACTION + "   (oneshot, 4s)",
                  "", "Nith access.plan", files[b"etc/nixith/access.plan"].decode("ascii").rstrip(),
                  "  [5] revoke / restore the diagnostic"]
    else:
        lines += ["  controller runs sudo-rs with a fresh PAM session", "",
                  "sudoers-rs", files[b"etc/sudoers-rs"].decode("ascii").rstrip(),
                  "  [5] refuse / restore PAM sessions"]
    lines += ["", "Offline preview only. No authentication menu, password prompt or diagnostic."]
    return "\n".join(lines)
