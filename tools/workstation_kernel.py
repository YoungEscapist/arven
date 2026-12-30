"""Check a private Linux 7.4.0 relink and its matching module payload."""
from contextlib import contextmanager, ExitStack, nullcontext
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile

import console_runtime as console
import image
import personal
import uefi_runtime as vm

SOURCE = "59e4a4492710120c2bbbb4308a230137d40e5c3addfda656ef443153f02c5db6"
PROFILE = "8f48d18c3a8426bc01b297cec37af8c0cbef4de8012e06c4b7f09d7a165ca2b5"
VERSION = "7.4.0"
FIELDS = {"source", "profile", "config", "base", "kernel", "modules", "initcalls", "map"}


def own(path, folder=False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode)
    if not valid or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError(f"untrusted kernel input: {path.name}")
    return info


def modules_digest(directory):
    own(directory, True)
    digest = hashlib.sha256()
    files = 0
    size = 0
    for path in sorted(directory.rglob("*")):
        if path.is_dir():
            own(path, True)
            continue
        size += own(path).st_size
        files += 1
        if files > 160 or size > 96 << 20:
            raise ValueError("unexpected relink driver payload")
        digest.update(path.relative_to(directory).as_posix().encode("ascii") + b"\0")
        digest.update(bytes.fromhex(image.sha(path)))
    if not files:
        raise ValueError("empty relink driver payload")
    return digest.hexdigest()


def check(folder):
    own(folder, True)
    if set(os.listdir(folder)) != {"KERNEL.json", "bzImage", "modules"}:
        raise ValueError("unexpected KernShuffle inputs")
    with vm.regular(folder / "KERNEL.json") as stream:
        meta = json.load(stream)
    kernel = folder / "bzImage"
    own(folder / "modules", True)
    modules = folder / "modules" / VERSION
    if (not isinstance(meta, dict) or set(meta) != FIELDS
            or not all(console.digest(value) for value in meta.values())
            or meta["source"] != SOURCE or meta["profile"] != PROFILE
            or meta["kernel"] == meta["base"]
            or not 1 << 20 <= own(kernel).st_size <= 32 << 20
            or image.kernel_version(kernel) != VERSION or image.sha(kernel) != meta["kernel"]
            or set(os.listdir(folder / "modules")) != {VERSION}
            or modules_digest(modules) != meta["modules"]):
        raise ValueError("mismatched KernShuffle kernel, profile or modules")
    return meta


def match(details, folder):
    installed = details.get("kernshuffle")
    if installed is None:
        raise ValueError("the VM requires a KernShuffle Workstation ISO")
    candidate = check(folder)
    for field in FIELDS - {"kernel", "map"}:
        if installed[field] != candidate[field]:
            raise ValueError(f"incompatible KernShuffle {field}")
    if any(installed[field] == candidate[field] for field in ("kernel", "map")):
        raise ValueError("choose a fresh relink, not the installed kernel")
    return candidate


def publish_next(new, current, *, replace):
    if not replace:
        personal.publish(new, current)
        return
    # Keep the known-good layout in place if publication fails. On success
    # the previous layout lives in the temporary tree until its cleanup.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    at_fdcwd, exchange = -100, 2
    if rename(at_fdcwd, os.fsencode(new), at_fdcwd, os.fsencode(current), exchange):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), current)


def rotation(work, name, details, *, verify_only):
    """Prepare a fresh layout during this VM session, never via a host service."""
    import console_saved
    console_saved.name_check(name)
    work = work.absolute()
    own(work, True)
    if "kernshuffle" not in details:
        raise ValueError("the VM requires a KernShuffle Workstation ISO")
    base = work / "base"
    own(base, True)
    installed = details["kernshuffle"]
    for entry in (".config", "defconfig", "arch/x86/boot/bzImage"):
        own(base / entry)
    if (image.sha(base / ".config") != installed["config"]
            or image.sha(base / "defconfig") != installed["profile"]
            or image.sha(base / "arch/x86/boot/bzImage") != installed["base"]):
        raise ValueError("wrong Kbuild workspace for this KernShuffle ISO")
    root = Path(__file__).resolve().parents[1]
    helper, tool = root / "kernel/kernshuffle/build.py", root / "build/kernshuffle"
    if not helper.is_file() or not os.access(tool, os.X_OK):
        raise ValueError("build the local KernShuffle utility first")
    current = work / (".next-" + name + "-" + details["esp"]["sha256"][:16])

    @contextmanager
    def trial(disk):
        with ExitStack() as stack:
            # One workspace can be shared by multiple checkouts. Serialize
            # modification of a pending layout across those independent VM locks.
            lock = stack.enter_context(personal.directory(work))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("this KernShuffle workspace is in use") from exc
            previous = match(details, current) if os.path.lexists(current) else None
            active = previous if previous else installed
            once = overlay(disk, details, current, previous) if previous else nullcontext()
            if verify_only:
                with once:
                    print("KernShuffle · " + active["kernel"][:16] + " · проверка без перелинковки")
                    yield
                return

            with once:
                # Do not pass guest disk descriptors, passphrases or console input to Kbuild.
                try:
                    tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(
                        dir=work, prefix=".next-build-", ignore_cleanup_errors=True)))
                    new = tmp / "new"
                    worker = stack.enter_context(sp.Popen(
                        ["nice", "-n", "10", sys.executable, "-B", helper, "relink", work, new, "--tool", tool],
                        stdin=sp.DEVNULL, stdout=sp.DEVNULL, close_fds=True))
                except OSError as exc:
                    print(f"KernShuffle · сборка не запущена ({exc})", file=sys.stderr)
                    yield
                    return
                print("KernShuffle · готовлю следующее ядро для холодного запуска", flush=True)
                yield
            # A relink failure must not discard a cleanly closed encrypted volume.
            try:
                if worker.wait() != 0:
                    raise ValueError("не удалось перелинковать ядро")
                following = match(details, new)
                if any(following[x] == active[x] for x in ("kernel", "map")):
                    raise ValueError("повторный вариант ядра")
                if previous is not None and match(details, current) != previous:
                    raise ValueError("вариант ядра изменился во время работы")
                publish_next(new, current, replace=previous is not None)
                os.fsync(lock)
                print(f"KernShuffle · следующее ядро {following['kernel'][:16]}", flush=True)
            except (OSError, ValueError) as exc:
                print(f"KernShuffle · новый вариант не подготовлен ({exc})", file=sys.stderr)

    return trial


@contextmanager
def overlay(disk, details, folder, candidate):
    """Boot one verified replacement in the anonymous disk, keeping the saved EFI fixed."""
    import console_efi
    import make_uefi as efi
    import workstation_saved as encrypted

    offset, size = 1 << 20, 128 << 20
    saved = details["esp"]
    installed = details["kernshuffle"]
    encrypted.clean(disk, saved)
    original = os.pread(disk, size, offset)
    if len(original) != size:
        raise ValueError("short read from the installed EFI partition")
    ident = original[saved["offset"]:saved["offset"] + 32]
    start, length = installed["initrd_offset"], installed["initrd_bytes"]
    ramfs = memoryview(original)[start:start + length]
    if len(ramfs) != length or hashlib.sha256(ramfs).hexdigest() != details["system_template"]["initrd"]:
        raise ValueError("installed initramfs does not match the kernel kit")
    with tempfile.TemporaryDirectory(prefix="nx-relink-") as tmp:
        work = Path(tmp)
        initrd = work / "initrd.zst"
        initrd.write_bytes(ramfs)
        grub = Path(os.environ.get("EFI_GRUB_ROOT", "/usr")).resolve(strict=True)
        hashes = console_efi.build_app(work, initrd, "system", grub, shuffled=folder / "bzImage")
        if hashes["kernel"] != candidate["kernel"] or hashes["initrd"] != details["system_template"]["initrd"]:
            raise ValueError("kernel or initramfs changed before boot")
        esp = efi.fat_partition(work, size, "NIXITHOS", hashes[console.APP][:8], (console.APP,))
        new = bytearray(esp.read_bytes())
        slot = console_efi.ID_SLOT.encode("ascii")
        if len(new) != size or new.count(slot) != 1:
            raise ValueError("invalid temporary EFI layout")
        at = new.index(slot) + len("nixith.id=")
        template = {"offset": at, "sha256": hashlib.sha256(new).hexdigest()}
        new[at:at + 32] = ident
        if os.pwrite(disk, new, offset) != size:
            raise ValueError("could not stage temporary EFI partition")
        del new
    encrypted.clean(disk, template)
    print(f"KernShuffle · Linux {VERSION} · {candidate['kernel'][:16]} · разовая загрузка", flush=True)
    yield
    # After an exception the caller discards the entire memfd. On a normal
    # exit, validate the trial EFI before returning to the baseline template.
    encrypted.clean(disk, template)
    if os.pwrite(disk, original, offset) != size:
        raise ValueError("could not restore the original EFI partition")
    encrypted.clean(disk, saved)
