"""Opt-in RAM-only input and one bounded, post-shutdown user home checkpoint."""
from contextlib import contextmanager, ExitStack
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
    from . import arm64_runtime as arm, home_store, home_wire, personal, vm_runtime as x86
else:
    import arm64_runtime as arm
    import home_store
    import home_wire
    import personal
    import vm_runtime as x86


root = Path(__file__).resolve().parents[1]


def _newc(stream, name, data, mode=0o440, *, gid=1000):
    """Emit one fixed guest path, owned by root with a caller-selected group."""
    def pad(n):
        stream.write(bytes(-stream.tell() % n))

    def entry(name, mode, size):
        fields = (1, mode, 0, gid, 1, 0, size, 0, 0, 0, 0, len(name) + 1, 0)
        stream.write(b"070701" + "".join(f"{n:08x}" for n in fields).encode("ascii"))
        stream.write(name + b"\0")
        pad(4)

    entry(name, stat.S_IFREG | mode, len(data))
    stream.write(data)
    pad(4)
    entry(b"TRAILER!!!", 0, 0)
    pad(512)


def write_seed(stream, number, data):
    if type(number) is not int or not 0 <= number <= 99999999 or (number == 0) != (data is None):
        raise ValueError("invalid home seed")
    if data is not None:
        home_wire.validate(data)
    _newc(stream, b"etc/nixith/home.seed", number.to_bytes(8, "big") + (data or b""))


@contextmanager
def _draft_location(source):
    """Pin one direct .nith path, keeping only the current and next descriptor."""
    path = Path(source).absolute()
    if (path.suffix != ".nith" or ".." in path.parts or path.parent.resolve(strict=True) != path.parent
            or not str(path).isprintable()):
        raise ValueError("expected a direct path to a personal .nith file")
    flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
    cursor = os.open("/", flags)
    try:
        for part in path.parent.parts[1:]:
            child = os.open(part, flags, dir_fd=cursor)
            os.close(cursor)
            cursor = child
        with personal.directory(".", cursor) as parent:
            if not os.path.samestat(path.parent.lstat(), os.fstat(parent)):
                raise ValueError("the draft directory changed")
            yield path, parent
    finally:
        os.close(cursor)


def _draft_text(data):
    if b"\0" in data or not data.strip() or len(data) > personal.MAX:
        raise ValueError("expected a non-empty UTF-8 Nith profile up to 2 MiB")
    data.decode("utf-8")
    return data


def save_config(path, generation, output):
    """Copy a saved draft offline without mounting, extracting or running anything."""
    with home_store.Store(path, generation) as store:
        if not store.number:
            raise ValueError("no saved home generation")
        draft = _draft_text(home_wire.profile(store.data))
        with _draft_location(output) as (dst, parent):
            store.save_config(parent, dst, draft)
        print(f"Saved profile.nith from generation {store.number} ({len(draft)} bytes) to {dst}")
    return 0


def read_draft(source, store=None):
    """Copy one explicitly requested file into RAM. Do not follow project links or load imports."""
    if source is None:
        return None
    if store is not None and store.number:
        raise ValueError("an existing home already supplies its own draft, choose a new --home path")
    with _draft_location(source) as (path, parent):
        info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & 0o022 or not 0 < info.st_size <= 2 << 20):
            raise ValueError("expected your own regular .nith file up to 2 MiB without links or outside write access")
        with os.fdopen(os.open(path.name, personal.FLAGS, dir_fd=parent), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError("profile draft changed before opening")
            data = stream.read(info.st_size + 1)
            if (len(data) != info.st_size or os.fstat(stream.fileno()).st_ctime_ns != info.st_ctime_ns
                    or not os.path.samestat(info, path.lstat()) or path.parent.resolve(strict=True) != path.parent):
                raise ValueError("profile draft changed while reading")
    return _draft_text(data)


class ReviewedHome:
    """Bind the one permitted activation to the immutable bytes read under the store lock."""

    def __init__(self, number, store, draft):
        if (type(number) is not int or number < 1 or store is None or store.number != number
                or type(store.data) is not bytes or type(draft) is not bytes):
            raise ValueError("--resume-profile requires a specific saved home generation")
        if _draft_text(home_wire.profile(store.data)) != draft:
            raise ValueError(f"reviewed profile differs from profile.nith in home generation {number}")
        self.number = number
        self._data = store.data
        self._draft = draft

    def verify(self, store, draft):
        if (store is None or store.number != self.number
                or store.data is not self._data or draft is not self._draft):
            raise ValueError("the reviewed home generation or its draft changed before startup")


def session_draft(options, store):
    """Return a draft with manual, fresh or explicitly reviewed startup."""
    path = getattr(options, "boot_profile", None)
    reviewed = getattr(options, "resume_profile", None)
    if reviewed is not None:
        if path is not None or getattr(options, "config", None) is not None or options.check:
            raise ValueError("--resume-profile cannot replace another input or run during a check")
        draft = read_draft(reviewed)
        return draft, ReviewedHome(getattr(options, "restore", None), store, draft)
    if path is not None:
        if store is not None or getattr(options, "config", None) is not None or options.check:
            raise ValueError("an initial profile requires a fresh session without a home or draft")
        return read_draft(path), True
    return read_draft(getattr(options, "config", None), store), False


def check_session(profile, store, draft, activate):
    """A plain activation flag must never allow a restored guest to run its draft."""
    if isinstance(activate, ReviewedHome):
        if not profile:
            raise ValueError("a reviewed home requires a personal profile")
        activate.verify(store, draft)
        return activate
    if type(activate) is not bool or (activate and (not profile or store is not None or draft is None)):
        raise ValueError("activation requires a fresh user profile and a host file")
    if draft is not None and (not profile or (store is not None and store.number)):
        raise ValueError("a profile draft needs a fresh user profile")
    return None


def write_draft(stream, draft, *, boot_target=None, console=None, reviewed=False):
    # A fresh session copies this template. A reviewed restore compares it
    # with the existing file. Neither operation overwrites a restored draft.
    _newc(stream, b"etc/nixith/user/profile.nith", draft, mode=0o640)
    if boot_target is not None:
        # A standalone v2 archive carries both guest scripts as verified data.
        # The local launcher also supports a plain layer and older v1 archives.
        if console is None:
            if __package__:
                from . import profile_start
            else:
                import profile_start
            console = profile_start.console(boot_target)
        if reviewed:
            # Only replace one fixed guard. No saved data, service text or
            # host path becomes part of the executable login script.
            guard = b"   test ! -e /etc/nixith/home.seed &&\n"
            compare = b"   busybox cmp -s /etc/nixith/user/profile.nith /home/demo/profile.nith &&\n"
            if (console.count(guard) != 1 or console.count(compare) != 1
                    or not console.index(guard) < console.index(compare) < console.index(b"/bin/nixith apply")):
                raise ValueError("unsupported console for a reviewed home")
            console = console.replace(guard, b"   test -s /etc/nixith/home.seed &&\n")
        _newc(stream, b"bin/console", console, mode=0o755, gid=0)


def memory(stack, name, inputs, seed=None, *, draft=None, boot_target=None, review=None):
    if review is not None:
        if not isinstance(review, ReviewedHome) or boot_target is None:
            raise ValueError("missing reviewed home activation")
        review.verify(seed, draft)
    elif boot_target is not None and (draft is None or seed is not None):
        raise ValueError("profile activation requires an explicit draft without a home seed")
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
        if draft is not None:
            write_draft(out, draft, boot_target=boot_target, reviewed=review is not None)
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


def check_manifest(raw, target, meta, *, profile=False):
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
    expected = "nixith-profile-layer-1" if profile else "nixith-home-layer-1"
    if (not isinstance(details, dict) or set(details) != {"format", "kernel", "layer", "base", "target"}
            or any(not isinstance(details[k], str) or not re.fullmatch("[0-9a-f]{64}", details[k])
                   for k in ("base", "layer", "kernel"))
            or details["format"] != expected or details["base"] != digest or details["target"] != target
            or ((profile or not native) and (not isinstance(meta.get("objects"), dict)
                                             or details["kernel"] != meta["objects"].get("kernel")))):
        raise ValueError("the layer belongs to a different user VM")
    return details


def read_layer(target, meta, profile):
    suffix = "arm" if target == arm.TARGET else "x86"
    kind = "profile" if profile else "home"
    variable = f"NIXITH_{kind.upper()}_{suffix.upper()}"
    location = root / f"build/{kind}-{suffix}"
    if profile:
        current = root / f"build/user-profile-{suffix}"
        if os.path.lexists(current) or not os.path.lexists(location):
            location = current
    layer = Path(os.environ.get(variable, location)).absolute()
    info = layer.lstat()
    manifest = layer / "manifest.json"
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022
            or not stat.S_ISREG(manifest.lstat().st_mode) or manifest.lstat().st_size > 2048):
        raise ValueError(f"expected a trusted {kind} layer directory")
    with os.fdopen(os.open(manifest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        m = os.fstat(stream.fileno())
        if not stat.S_ISREG(m.st_mode) or m.st_uid != os.getuid() or m.st_mode & 0o022:
            raise ValueError(f"invalid {kind} layer manifest")
        raw = stream.read(2049)
        if len(raw) != m.st_size or len(raw) > 2048:
            raise ValueError(f"changed or oversized {kind} layer manifest")
    return layer, check_manifest(raw, target, meta, profile=profile)


def prepare(stack, target, base, meta, cmd, store, *, profile=False, draft=None, activate=False):
    review = check_session(profile, store, draft, activate)
    if target not in ("x86_64-linux", arm.TARGET) or (store is None and not profile):
        raise ValueError("unsupported user VM architecture or mode")
    native = target == arm.TARGET
    digest = meta["sha256"]["initrd"] if native else meta["initrd"]
    inputs = [(base / "initrd", digest, 256 << 20)]
    if store is not None:
        layer, details = read_layer(target, meta, False)
        kernel = layer / "Image" if native else base / "bzImage"
        kernel_sha = details["kernel"]
        inputs.append((layer / "home.cpio", details["layer"], 16 << 20))
    else:
        kernel = base / ("Image" if native else "bzImage")
        kernel_sha = meta["objects"]["kernel"]
    if profile:
        layer, details = read_layer(target, meta, True)
        inputs.append((layer / "profile.cpio", details["layer"], 64 << 20))
    kfd = memory(stack, "nixith-kernel", [(kernel, kernel_sha, 64 << 20)])
    if native:
        arm.kernel_check(Path(f"/proc/self/fd/{kfd}"))
    ifd = memory(stack, "nixith-session", inputs, seed=store, draft=draft,
                 boot_target=target if activate else None, review=review)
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


def verified_session(stack, target, base, meta, cmd, store, *, profile, draft, activate=False):
    """Verify content hashes during the only copy and check headers in the sealed bytes."""
    if target == arm.TARGET and store is not None:
        # The transfer-enabled ARM kernel is a different image. Verify the base
        # kernel too, even though only the alternate kernel goes to QEMU.
        arm.check_file(meta, "Image", base / "Image")
        arm.kernel_check(base / "Image")
    cmd, fds = prepare(stack, target, base, meta, cmd, store, profile=profile, draft=draft, activate=activate)
    if target == arm.TARGET:
        # prepare already checked the selected ARM kernel after sealing it.
        arm.initrd_check(Path(f"/proc/self/fd/{fds[1]}"))
    elif x86.kernel_version(Path(f"/proc/self/fd/{fds[0]}")) != meta["kernel"]:
        raise ValueError("generation does not match the Linux 7.4 kernel")
    return cmd, fds


def launch(options, target, base, meta, cmd):
    with ExitStack() as stack:
        store = (stack.enter_context(home_store.Store(options.home, options.restore))
                 if options.home is not None else None)
        profile = getattr(options, "packages", False)
        draft, activate = session_draft(options, store)
        cmd, fds = verified_session(stack, target, base, meta, cmd, store, profile=profile, draft=draft,
                                    activate=activate)
        if activate:
            print("Личный профиль будет применён в памяти ВМ от имени demo при входе.", flush=True)
        elif draft is not None:
            print("Черновик скопирован в память. Проверка и запуск в госте через nixith plan и nixith apply.", flush=True)
        if profile:
            print("Личный профиль пакетов и служб · /home/demo/profile.nith", flush=True)
        if store is not None:
            return finish(store, target, cmd, fds, check=options.check)
        if options.check:
            return 0
        if not shutil.which(cmd[0]):
            raise ValueError(f"missing QEMU: {cmd[0]}")
        print("Учебный сеанс без пароля и сети. Выход — off. Данные в памяти исчезнут.", flush=True)
        for fd in fds:
            os.set_inheritable(fd, True)
        os.execvp(cmd[0], cmd)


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
