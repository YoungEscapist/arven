"""Load a personal archive as data, using the local launcher and the local QEMU binaries."""
from contextlib import ExitStack
import os
import shutil
import stat
from types import SimpleNamespace
import zipfile
import zlib

import home_vm
from launcher import root
import universal_guest as guest


def prepare(stack, source, options, store, draft, *, activate=False):
    """Check the selected image or both targets for --check. Never import the bundle."""
    info = source.lstat()
    if (source.suffix != ".pyz" or not stat.S_ISREG(info.st_mode)
            or not 0 < info.st_size <= sum(guest.PROFILE_LIMITS.values()) + (1 << 20)):
        raise ValueError("expected a regular personal profile .pyz")
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("the archive changed before opening")
        with zipfile.ZipFile(stream) as archive:
            expected = archive.comment
        if not expected.startswith(guest.PROFILE):
            raise ValueError("user --archive expects a personal package profile")
        if options.check:
            targets = (options.system,) if options.system else guest.TARGETS
            seed = store if store is not None else SimpleNamespace(number=0, data=None)
            for target in targets:
                with ExitStack() as test:
                    guest.load(stream, test, target, expected=expected, store=seed)
                print(f"Verified {target}  Linux 7.4.0  ninit  nixith-user + home + profile")
            result = None
        else:
            target = options.system or os.uname().machine + "-linux"
            _, fds, inputs = guest.load(stream, stack, target, expected=expected, store=store, draft=draft,
                                         activate=activate)
            result = target, fds, inputs
        if (os.fstat(stream.fileno()).st_ctime_ns != info.st_ctime_ns
                or not os.path.samestat(info, source.lstat())):
            raise ValueError("the archive changed while reading")
    return result


def run(options):
    with ExitStack() as stack:
        store = (stack.enter_context(home_vm.home_store.Store(options.home, options.restore))
                 if options.home is not None else None)
        draft, activate = home_vm.session_draft(options, store)
        try:
            result = prepare(stack, options.archive, options, store, draft, activate=activate)
        except (zipfile.BadZipFile, zlib.error, EOFError, RecursionError) as error:
            raise ValueError("invalid or damaged personal profile archive") from error
        if options.check:
            return 0
        target, fds, inputs = result
        settings = dict(interactive=True, software=options.tcg, memory_mib=options.memory or 640)
        if target == guest.arm.TARGET:
            cmd = guest.arm.qemu(*inputs, executable=guest.arm.local_qemu(root), **settings)
        else:
            cmd = guest.x86.qemu(*inputs, **settings)
        if not shutil.which(cmd[0]):
            raise ValueError(f"missing QEMU for {target}: {cmd[0]}")
        print(f"NixithOS Next · Linux 7.4.0 · ninit · {target} · demo (UID 1000)")
        print("Личный профиль пакетов и служб · /home/demo/profile.nith")
        if activate:
            print("Личный профиль будет применён в памяти ВМ от имени demo при входе.")
        elif draft is not None:
            print("Черновик скопирован в память. В госте используйте nixith plan и nixith apply.")
        if store is not None:
            return home_vm.finish(store, target, cmd, fds)
        print("Временная ВМ без сети и диска. Справка — commands. Выход — off.", flush=True)
        for fd in fds:
            os.set_inheritable(fd, True)
        os.execvp(cmd[0], cmd)
