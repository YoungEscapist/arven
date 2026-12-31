"""Start the opt-in workstation edition, keeping the installer and firmware offline."""
from contextlib import ExitStack
import os
import socket
import stat

import console_iso as iso
import console_runtime as console
import console_saved as saved
import uefi_runtime as vm
import workstation_saved as encrypted


def command(firmware, medium, disk, *, network=False, tcg=False, optical=False, desktop=False):
    """Provide an IPv4 user network only after the installation medium is removed."""
    factory = iso.command if optical else console.command
    cmd, fds = factory(firmware, medium, disk, tcg=tcg)
    cmd[cmd.index("-m") + 1] = "2048"
    # Fit the whole guest, including the bottom prompt, inside a tiled window.
    cmd[cmd.index("-display") + 1] = "gtk,gl=off,zoom-to-fit=on"
    if medium is None:
        cmd[cmd.index("VGA")] = "VGA,xres=1280,yres=720"
        cmd.extend(["-device", "usb-tablet,bus=usb.0,port=3"])
        cmd[cmd.index("-name") + 1] = "NixithOS Next - Workstation"
        if desktop:
            cmd[cmd.index("-smbios") + 1] = "type=1,product=NixithDesktop"
        if network:
            at = cmd.index("-nic")
            if cmd[at + 1] != "none":
                raise ValueError("unexpected network in the base VM")
            cmd[at:at + 2] = ["-netdev", "user,id=eth,ipv4=on,ipv6=off",
                              "-device", "virtio-net-pci,netdev=eth,romfile="]
    return cmd, fds


def volume_channel(stack, cmd, fds):
    """The root-only guest finalizer confirms unmount and close before save.

    A fresh socket pair is private to one QEMU process. All messages are
    fixed-size lifecycle events. No console input, passwords or files cross it.
    """
    host, guest = socket.socketpair()
    stack.enter_context(host)
    stack.enter_context(guest)
    fd = guest.fileno()
    cmd.extend(["-chardev", f"socket,id=state,fd={fd}",
                "-device", "virtio-serial-pci,id=report,romfile=",
                "-device", "virtserialport,bus=report.0,chardev=state,name=org.nixith.volume"])
    return host, guest, (*fds, fd)


def confirmed(channel):
    """Read after QEMU exits. Reject malformed, incomplete or stale reports."""
    channel.settimeout(1)
    report = bytearray()
    while len(report) <= 8192:
        try:
            part = channel.recv(8193 - len(report))
        except OSError:
            return False
        if not part:
            break
        report.extend(part)
    cycle = b"NX-BOOT\nNX-CLOSED\n"
    return 0 < len(report) <= 8192 and report == cycle * (len(report) // len(cycle))


def storage(build, *, create):
    mode = build.lstat()
    if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.getuid() or mode.st_mode & 0o022:
        raise ValueError("expected a user-owned build directory")
    folder = build / "workstation"
    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    if not folder.exists():
        raise ValueError("no installed workstation VM")
    mode = folder.lstat()
    if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.getuid() or stat.S_IMODE(mode.st_mode) != 0o700:
        raise ValueError("expected a private workstation directory")
    return folder


def launch(build, *, name, check, tcg, network, desktop=False, kit=None, backup=None, restore_from=None,
           next_kernel=None, rotate_kernel=None):
    media = kit if kit is not None else build / "workstation-7.4"

    def image(stack):
        return iso.read_image(media, stack, iso.WORKSTATION, complete=True)

    def firmware(stack):
        return {key: vm.copy_input(build / "uefi-user" / key, sha, stack)
                for key, sha in vm.FIRMWARE.items()}

    if kit is not None:
        print(f"Комплект Workstation: {media}", flush=True)
    return run(image, firmware, lambda create: storage(build, create=create),
               name=name, check=check, tcg=tcg, network=network, desktop=desktop,
               backup=backup, restore_from=restore_from, next_kernel=next_kernel, rotate_kernel=rotate_kernel)


def run(image, firmware, state, *, name, check, tcg, network, desktop, backup=None, restore_from=None,
        next_kernel=None, rotate_kernel=None):
    """Use the same VM lifecycle for source-tree and standalone launches."""
    if not os.getuid() or not os.geteuid():
        raise ValueError("use the workstation as an ordinary user")
    if name is not None:
        saved.name_check(name)
    if next_kernel is not None and rotate_kernel is not None:
        raise ValueError("choose a single kernel mode")
    if (next_kernel is not None or rotate_kernel is not None) and (
            not name or backup is not None or restore_from is not None):
        raise ValueError("KernShuffle requires --vm NAME and a boot or --check")
    if backup is not None or restore_from is not None:
        if name is None or check or tcg or network or desktop:
            raise ValueError("use --vm NAME with --backup or --restore-from and no boot flags")
        import workstation_backup
        with ExitStack() as stack:
            _, details = image(stack)
        return workstation_backup.transfer(state, name, details["esp"],
                                             backup=backup, restore_from=restore_from)

    def boot(medium, disk):
        with ExitStack() as stack:
            fw = firmware(stack)
            cmd, fds = command(fw, medium, disk, network=network, tcg=tcg, optical=True, desktop=desktop)
            host, guest, fds = volume_channel(stack, cmd, fds)
            iso.run_command(cmd, fds, check)
            guest.close()
            return not check and confirmed(host)

    mode = "IPv4 через QEMU после установки" if network else "без сетевого адаптера"
    print(f"NixithOS Next · Workstation · Linux {vm.VERSION} · ninit · x86-64 UEFI · {mode}", flush=True)
    if desktop:
        print("IWC после входа · F12 возвращает в консоль", flush=True)
    if name is not None:
        # Validate before creating even the parent of a new named VM. Transfer
        # ownership of the sealed CD to the installation phase only.
        with ExitStack() as inputs:
            verified = image(inputs)
            trial = None
            if next_kernel is not None:
                import workstation_kernel
                candidate = workstation_kernel.match(verified[1], next_kernel)

                def trial(disk):
                    return workstation_kernel.overlay(disk, verified[1], next_kernel, candidate)

            elif rotate_kernel is not None:
                import workstation_kernel
                trial = workstation_kernel.rotation(rotate_kernel, name, verified[1], verify_only=check)
            folder = state(not check)

            def take_disc(stack):
                stack.enter_context(inputs.pop_all())
                return verified

            print(f"Каталог этой ВМ: {folder}/console-vms/{name}", flush=True)
            return encrypted.session(folder, name, take_disc, boot, check=check, trial=trial)
    with ExitStack() as stack:
        disk = console.new_disk(stack)
        with ExitStack() as stick:
            medium, details = image(stick)
            if not check:
                print("Установите систему на vda. Одноразовый диск исчезнет после off.", flush=True)
            completed = boot(medium, disk)
        if check:
            boot(None, disk)
            return 0
        if not completed or not encrypted.ready(disk, details["esp"]):
            print("Установка отменена.")
            return 1
        print("ISO отключён. Загружаю установленную систему.", flush=True)
        boot(None, disk)
    return 0
