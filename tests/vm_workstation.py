"""Boot a disposable installed workstation using only bounded anonymous drives."""
from contextlib import contextmanager, ExitStack
import secrets

from vm_console_install import Console, font, install, login, require, shutdown
from vm_diagnostic import qmp_process, vm
import console_runtime as console
import console_saved as saved
import workstation


class Workstation:
    def __init__(self, work, args, stack):
        self.work = work
        self.args = args
        self.glyphs = font(work, args.font)
        self.password = secrets.token_hex(7)
        self.disk = console.new_disk(stack)
        with ExitStack() as stick:
            self.optical = (args.directory / "BUILD.json").exists()
            if self.optical:
                import console_iso as iso
                medium, self.details = iso.read_image(args.directory, stick, iso.WORKSTATION)
            else:
                medium, self.details = console.verified(args.directory, stick, "install")
            with self.guest(medium, network=True) as c:
                install(c, args, self.password)
        self.verify()

    def verify(self):
        saved.clean(self.disk, self.details["esp"])

    @contextmanager
    def guest(self, medium=None, *, network=False, adapter="virtio-net-pci", restricted=False, desktop=False):
        with ExitStack() as stack:
            fw = {key: vm.copy_input(self.args.firmware / key, sha, stack)
                  for key, sha in vm.FIRMWARE.items()}
            cmd, fds = workstation.command(fw, medium, self.disk, network=network, tcg=self.args.tcg,
                                           optical=self.optical, desktop=desktop)
            if medium is None and network:
                require("-nic" not in cmd and cmd.count("-netdev") == 1
                        and cmd[cmd.index("-netdev") + 1] == "user,id=eth,ipv4=on,ipv6=off",
                        "unexpected network backend or forwarded port")
                if restricted:
                    cmd[cmd.index("-netdev") + 1] += ",restrict=on"
                cmd[cmd.index("virtio-net-pci,netdev=eth,romfile=")] = f"{adapter},netdev=eth,romfile="
            else:
                require("-netdev" not in cmd and cmd[cmd.index("-nic") + 1] == "none", "unexpected networking")
            cmd[cmd.index("-display") + 1] = "none"
            proc, monitor = stack.enter_context(qmp_process(self.work, cmd, fds))
            c = Console(proc, monitor, self.glyphs, self.work)
            if medium is None and desktop:
                c.wait("Password:", timeout=120 if self.args.tcg else 40)
                c.line(self.password)
            elif medium is None:
                login(c, self.args, self.password)
            try:
                yield c
            except Exception:
                if proc.poll() is None:
                    c.snapshot("failed")
                raise
            if medium is None:
                c.line("off")
                shutdown(c)
        if medium is None:
            self.verify()
