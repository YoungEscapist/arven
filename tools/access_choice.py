"""Choose one reviewed Access Lab guest using a separate, unprivileged Nith compiler VM."""
from contextlib import ExitStack
import mmap
import os
import stat
import subprocess as sp

import access_details as details
from nixith_newc import records
import portable
import vm_runtime as vm

NAMES = ("doas-rs", "sudo-rs")
INPUT_LIMIT = 8192
EMPTY_BOOT = "6883947afb13967667217b704aab1e286f82aa8a25e071afe0cee935870b68c6"
IMAGE = "select.cpio"
CONTEXT = b"NX-SELECT Linux 7.4.0 ninit uid=1000 gid=1000"


def example(name):
    if name not in NAMES:
        raise ValueError("unknown Access Lab provider")
    return f"""# Access Lab selection only. The guest supplies its fixed services and accounts.
system {{
    hostname = "access-test"
    init = ninit
    etc = ["passwd", "group"]
    access = {{
        provider = {name}
        permit = [["demo", "root", "/libexec/nixith/identity", "--uid"]]
    }}
}}

target boot {{}}
""".encode("ascii")


def inventory():
    """Expected newc paths, modes and public template digests, independent of the zip index."""
    files = {}

    def add(key, digest, mode=0o644):
        files[key] = (stat.S_IFREG | mode, digest)

    for name in (b"dev", b"proc", b"sys", b"run"):
        files[name] = (stat.S_IFDIR | 0o755, None)
    for name in (b"bin/ninit", b"bin/nith", b"lib/selection/ld-linux-x86-64.so.2",
                 b"lib/selection/libc.so.6", b"lib/selection/libgcc_s.so.1"):
        add(name, None, 0o755)
    for name, target in ((b"bin/sh", b"busybox"), (b"bin/ninitctl", b"ninit")):
        files[name] = (stat.S_IFLNK | 0o777, details.sha(target))
    add(b"init", "878692e2198f86e81db033168c3bd46bebe090b4669ddb2a3ce67f8fa52aac78", 0o755)
    add(b"bin/review", "c905ad45f7411b7c9ed6259a5e64496ece6e9ede69474eccb6bc37c91b96fe39", 0o755)
    add(b"bin/final", "72d0f644617cec4128ab9fdd52688ba8545893cf3ae5959c3e4e6b4d8504eea5", 0o755)
    add(b"bin/busybox", "f8155068994d1fd504e8bbdaa7fd4ad5eacc2b69fb52dd5ba5b2a3d8100214eb", 0o755)
    add(b"etc/nixith/services/plan", "c7700b14716ad78b89835f0d64c9ac91ea9549de7dd435ed79c21969aee1ff5b")
    add(b"etc/nixith/services/dispatch", details.sha(details.DISPATCH))
    files[b"etc/nixith/services"] = (stat.S_IFDIR | 0o700, None)
    templates = {b"etc/passwd": "1d8107023819e94d79e37d2d51e435c79bc765c8dfc33fdc18fa97e373b870f4",
                 b"etc/group": details.COMMON[b"etc/group"]}
    for entry, digest in templates.items():
        add(entry, digest)
        add(b"project/" + entry, digest)
    for name in NAMES:
        for form in ("compact", "full"):
            prefix = f"expected/{name}/{form}/".encode("ascii")
            graph = details.EXPECTED[name][b"etc/nixith/services/plan"] if form == "full" else EMPTY_BOOT
            settings = b"nith-system-1\nhostname\taccess-test\ninit\tninit\ndesktop\tconsole\n"
            rule = (b"nith-access-1\t" + name.encode("ascii") +
                    b"\t1\npermit\t1000\tdemo\troot\t/libexec/nixith/identity\t--uid\n")
            if form == "full":
                settings += b"exec\t/bin/check-access\n"
                if name == "doas-rs":
                    settings += b"exec\t/libexec/nixith/identity\nexec\t/bin/verdict-probe\n"
                    rule = details.DOAS_RULE
            add(prefix + b"services/plan", graph, 0o444)
            add(prefix + b"services/dispatch", details.sha(details.DISPATCH), 0o444)
            add(prefix + b"etc/hostname", details.sha(b"access-test\n"), 0o444)
            add(prefix + b"settings", details.sha(settings), 0o444)
            add(prefix + b"etc/nixith/access.plan", details.sha(rule), 0o444)
            for entry, digest in templates.items():
                add(prefix + entry, digest, 0o444)
            for directory in (b"", b"etc", b"etc/nixith", b"services"):
                files[(prefix + directory).rstrip(b"/")] = (stat.S_IFDIR | 0o555, None)
    for path in list(files):
        while b"/" in path:
            path = path.rsplit(b"/", 1)[0]
            files.setdefault(path, (stat.S_IFDIR | 0o755, None))
    return files


def inspect(path):
    """Forbid extra layers, credentials, writable references and pre-supplied input."""
    inspect_layer(path, inventory())


def inspect_layer(path, expected, *, validators=None):
    """Compare every newc header and payload against a separate inventory."""
    expected = dict(expected)
    previous = b""
    offset = 0
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for key, mode, start, end in records(data, 0):
            if key is None:
                if end != len(data):
                    raise ValueError("unexpected selection layer")
                break
            if key <= previous or key not in expected:
                raise ValueError("unexpected selection member")
            previous = key
            wanted, digest = expected.pop(key)
            # newc uid, gid and link count. All paths are root owned, with no hard links.
            links = b"00000002" if stat.S_ISDIR(mode) else b"00000001"
            if mode != wanted or data[offset + 22:offset + 46] != b"0" * 16 + links:
                raise ValueError("unsafe selection metadata")
            if stat.S_ISDIR(mode) != (start == end):
                raise ValueError("unexpected selection member size")
            if validators and key in validators and not validators[key](data[start:end]):
                raise ValueError("unexpected guest program")
            if digest is not None and details.sha(data[start:end]) != digest:
                raise ValueError("unexpected selection reference")
            offset = (end + 3) & ~3
    if expected:
        raise ValueError("incomplete selection image")


def snapshot(path, *, limit=INPUT_LIMIT):
    """Read one bounded regular file. Do not look up adjacent modules or accounts."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError(f"expected a regular Nith file of 1..{limit} bytes")
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode) or not os.path.samestat(info, meta) or meta.st_size != info.st_size:
                raise ValueError("Nith file changed before reading")
            data = os.read(fd, limit + 1)
            after = os.fstat(fd)
            if ((meta.st_size, meta.st_ctime_ns, meta.st_mtime_ns) !=
                    (after.st_size, after.st_ctime_ns, after.st_mtime_ns) or len(data) != meta.st_size):
                raise ValueError("Nith file changed while reading")
        finally:
            os.close(fd)
    except OSError:
        raise ValueError("cannot read the Nith selection") from None
    if b"\0" in data:
        raise ValueError("invalid Nith text")
    return data


def append(stream, data):
    """Append exactly one file. Its name, owner and mode are independent of the user path."""
    if not 0 < len(data) <= INPUT_LIMIT or stream.tell() % 512:
        raise ValueError("unexpected selection or archive boundary")
    append_files(stream, [(b"project/entry.nith", data)])


def append_files(stream, files):
    """Only insert fixed project filenames. Never encode a source path or command as an archive name."""
    names = [name for name, _ in files]
    if (stream.tell() % 512 or names not in ([b"project/entry.nith"],
            [b"project/first.nith", b"project/request"],
            [b"project/first.nith", b"project/request", b"project/second.nith"])
            or any(not 0 < len(data) <= 65536 for _, data in files)):
        raise ValueError("bad project data or archive boundary")
    members = [(i, name + b"\0", stat.S_IFREG | 0o444, data)
               for i, (name, data) in enumerate(files, 1)]
    for inode, name, mode, body in [*members, (0, b"TRAILER!!!\0", 0, b"")]:
        fields = (inode, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name), 0)
        stream.write(b"070701" + "".join(f"{n:08x}" for n in fields).encode() + name)
        stream.write(bytes(-stream.tell() % 4))
        stream.write(body)
        stream.write(bytes(-stream.tell() % 4))
    stream.write(bytes(-stream.tell() % 512))


def command(kernel, initrd, software):
    cmd = vm.qemu(kernel, initrd, software=software)
    for option, value in (("-nic", "none"), ("-display", "none"), ("-serial", "stdio")):
        if cmd.count(option) != 1 or cmd[cmd.index(option) + 1] != value:
            raise ValueError("offline selection guest required")
    if set(cmd).intersection({"-drive", "-virtfs", "-fsdev", "-device", "-blockdev", "-netdev",
                              "-hda", "-qmp", "-monitor", "-chardev"}):
        raise ValueError("unexpected selection guest device")
    cmd += ["-smbios", "type=1,product=NixithAccessSelect1"]
    cmd[cmd.index("-append") + 1] += " nixith.select-test=1"
    return cmd


def selection(result):
    # Reject incomplete boots, extra verdicts and malformed output without printing guest text.
    records = [line for line in result.stdout.splitlines() if line.startswith((b"NX-SELECT", b"NIXITH-SHUTDOWN"))]
    if result.returncode == 0:
        for name in NAMES:
            if records == [CONTEXT, b"NX-SELECT accepted " + name.encode("ascii"), b"NIXITH-SHUTDOWN"]:
                return name
        if records == [CONTEXT, b"NX-SELECT rejected", b"NIXITH-SHUTDOWN"]:
            raise ValueError("Nith project rejected. Start with --example or --source and keep the fixed action.")
    raise ValueError("incomplete Access Lab selection VM")


def verify(base, rows):
    if vm.sha(base) != rows[IMAGE]:
        raise ValueError("selection image checksum mismatch")
    inspect(base)


def choose(archive, rows, path, tcg):
    data = snapshot(path)
    with ExitStack() as stack:
        kfd, kernel = portable.memory(archive, "bzImage", stack)
        if vm.sha(kernel) != rows["bzImage"] or vm.kernel_version(kernel) != "7.4.0":
            raise ValueError("expected the reviewed Linux 7.4.0 kernel")

        def extend(base, stream):
            verify(base, rows)
            append(stream, data)

        ifd, initrd = portable.memory(archive, IMAGE, stack, extend=extend)
        try:
            result = sp.run(command(kernel, initrd, tcg), pass_fds=(kfd, ifd), stdin=sp.DEVNULL,
                            stdout=sp.PIPE, stderr=sp.STDOUT, timeout=100 if tcg else 40)
        except sp.TimeoutExpired:
            raise ValueError("Access Lab selection VM timed out") from None
    return selection(result)
