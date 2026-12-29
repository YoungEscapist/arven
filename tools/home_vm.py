"""Opt-in RAM-only input and one bounded, post-shutdown user home checkpoint."""
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess as sp

if __package__:
    from . import arm64_runtime as arm, home_store, home_wire
else:
    import arm64_runtime as arm
    import home_store
    import home_wire


root = Path(__file__).resolve().parents[1]


def write_seed(stream, number, data):
    """Emit a single newc file for group demo, without host filesystem staging."""
    def pad(n):
        stream.write(bytes(-stream.tell() % n))

    def entry(name, mode, size):
        fields = (1, mode, 0, 1000, 1, 0, size, 0, 0, 0, 0, len(name) + 1, 0)
        stream.write(b"070701" + "".join(f"{n:08x}" for n in fields).encode("ascii"))
        stream.write(name + b"\0")
        pad(4)

    if type(number) is not int or not 0 <= number <= 99999999 or (number == 0) != (data is None):
        raise ValueError("invalid home seed")
    if data is not None:
        home_wire.validate(data)
    payload = data or b""
    entry(b"etc/nixith/home.seed", stat.S_IFREG | 0o440, 8 + len(payload))
    stream.write(number.to_bytes(8, "big"))
    stream.write(payload)
    pad(4)
    entry(b"TRAILER!!!", 0, 0)
    pad(512)


def memory(stack, name, inputs, seed=None):
    fd = os.memfd_create(name, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    with os.fdopen(fd, "wb", closefd=False) as out:
        for path, digest, maximum in inputs:
            chk = hashlib.sha256()
            count = 0
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
                    or not 0 < info.st_size <= maximum):
                raise ValueError(f"untrusted user VM input: {path.name}")
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
                if not os.path.samestat(info, os.fstat(source.fileno())):
                    raise ValueError(f"changed user VM input: {path.name}")
                while chunk := source.read(1 << 20):
                    count += len(chunk)
                    if count > info.st_size:
                        raise ValueError(f"oversized user VM input: {path.name}")
                    chk.update(chunk)
                    out.write(chunk)
            if count != info.st_size or chk.hexdigest() != digest:
                raise ValueError(f"changed user VM bytes: {path.name}")
        if seed is not None:
            write_seed(out, seed.number, seed.data)
    os.lseek(fd, 0, os.SEEK_SET)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS,
                fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL)
    return fd


def manifest_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate home layer manifest key")
    return fields


def check_manifest(raw, target, meta):
    if target not in ("x86_64-linux", arm.TARGET) or len(raw) > 2048:
        raise ValueError("invalid home layer manifest")
    try:
        details = json.loads(raw.decode("utf-8"), object_pairs_hook=manifest_fields)
    except RecursionError:
        raise ValueError("invalid home layer manifest") from None
    native = target == arm.TARGET
    if not isinstance(meta, dict) or not isinstance(meta.get("sha256" if native else "objects"), dict):
        raise ValueError("invalid base image manifest")
    digest = meta["sha256"].get("initrd") if native else meta.get("initrd")
    if (not isinstance(details, dict) or set(details) != {"format", "kernel", "layer", "base", "target"}
            or any(not isinstance(details[k], str) or not re.fullmatch("[0-9a-f]{64}", details[k])
                   for k in ("base", "layer", "kernel"))
            or details["format"] != "nixith-home-layer-1" or details["base"] != digest or details["target"] != target
            or (not native and details["kernel"] != meta["objects"].get("kernel"))):
        raise ValueError("the home layer belongs to a different user VM")
    return details


def prepare(stack, target, base, meta, cmd, store):
    if target not in ("x86_64-linux", arm.TARGET):
        raise ValueError("unsupported user VM architecture")
    native = target == arm.TARGET
    layer = Path(os.environ.get("NIXITH_HOME_ARM" if native else "NIXITH_HOME_X86",
                               root / ("build/home-arm" if native else "build/home-x86"))).absolute()
    info = layer.lstat()
    manifest = layer / "manifest.json"
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
            or not stat.S_ISREG(manifest.lstat().st_mode) or manifest.lstat().st_size > 2048):
        raise ValueError("expected a trusted home layer directory")
    with os.fdopen(os.open(manifest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        m = os.fstat(stream.fileno())
        if not stat.S_ISREG(m.st_mode) or m.st_uid != os.getuid() or m.st_mode & 0o022:
            raise ValueError("invalid home layer manifest")
        raw = stream.read(2049)
        if len(raw) != m.st_size or len(raw) > 2048:
            raise ValueError("changed or oversized home layer manifest")
    details = check_manifest(raw, target, meta)
    digest = details["base"]
    kernel = layer / "Image" if native else base / "bzImage"
    kfd = memory(stack, "nixith-kernel", [(kernel, details["kernel"], 64 << 20)])
    if native:
        arm.kernel_check(Path(f"/proc/self/fd/{kfd}"))
    ifd = memory(stack, "nixith-session", [(base / "initrd", digest, 256 << 20),
                                           (layer / "home.cpio", details["layer"], 16 << 20)], seed=store)
    cmd = list(cmd)
    cmd[cmd.index("-kernel") + 1] = f"/proc/self/fd/{kfd}"
    cmd[cmd.index("-initrd") + 1] = f"/proc/self/fd/{ifd}"
    return cmd, (kfd, ifd)


def run(cmd, fds, native):
    if not shutil.which(cmd[0]):
        raise ValueError(f"missing QEMU: {cmd[0]}")
    bus = "virtio-serial-device" if native else "virtio-serial-pci"
    host, port = socket.socketpair()
    with host, port:
        cmd += ["-device", f"{bus},id=transfer",
                "-chardev", f"socket,id=home,fd={port.fileno()}",
                "-device", "virtserialport,bus=transfer.0,nr=1,chardev=home,name=org.nixith.home"]
        with sp.Popen(cmd, pass_fds=(*fds, port.fileno())) as proc:
            port.close()
            try:
                payload = home_wire.receive(host)
                if proc.wait(timeout=60):
                    raise RuntimeError("guest stopped abnormally, home unchanged")
            except BaseException:
                if proc.poll() is None:
                    proc.kill()
                raise
    return payload


def show_history(path):
    rows = home_store.history(path, home_wire.validate)
    if not rows:
        print("No saved home generations.")
        return 0
    print("Generation\tBytes\tEntries\tStatus")
    damaged = False
    for number, size, count in rows:
        if size is None:
            print(f"{number}\t-\t-\tDAMAGED")
            damaged = True
        else:
            print(f"{number}\t{size}\t{count}\tOK")
    return int(damaged)


def launch(options, target, base, meta, cmd):
    with home_store.Store(options.home, options.restore) as store, ExitStack() as stack:
        cmd, fds = prepare(stack, target, base, meta, cmd, store)
        return finish(store, target, cmd, fds, check=options.check)


def finish(store, target, cmd, fds, *, check=False):
    print(f"Home {store.path} · generation {store.number} of {store.latest}", flush=True)
    if check:
        return 0
    print("Временная ВМ без сети и диска. Для сохранения введите home save, затем off.", flush=True)
    payload = run(cmd, fds, target == arm.TARGET)
    if payload is None:
        print("Сохранение не запрошено. Версии не изменились.")
    else:
        number = store.publish(payload)
        print(f"Saved home generation {number} ({len(payload)} bytes) in {store.path}")
    return 0
