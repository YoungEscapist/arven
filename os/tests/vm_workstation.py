"""Boot a disposable installed workstation using only bounded anonymous drives."""
import os
from contextlib import contextmanager, ExitStack
import secrets
import time

from vm_console_install import Console, font, login, require, shutdown
from vm_diagnostic import qmp_process, vm
import console_runtime as console
import workstation_saved as saved
import workstation
import installer_guest


def install(c, args, password, phrase, *, wait=True):
    if os.environ.get("ARVEN_MANUAL") == "1":
        import manual_guest
        return manual_guest.install(c, args, password, phrase, wait=wait)
    if installer_guest.default_disk(c, args):
        installer_guest.install(c, args, password, phrase)
        if wait:
            shutdown(c)
        return
    c.snapshot("select")
    require("vda" in c.text() and "LUKS2" in c.text(), "missing encrypted target")
    c.line("vda")
    c.wait("New password:")
    c.line(password)
    c.wait("Confirm password:")
    c.line(password)
    c.wait("New disk passphrase:")
    c.line(phrase)
    c.wait("Repeat disk passphrase:")
    c.line(phrase)
    screen = c.wait("Type 'install vda'")
    require(password not in screen and phrase not in screen and "LUKS2 (ext4 inside)" in screen,
            "unexpected credential echo or layout")
    c.snapshot("confirm")
    c.line("install vda")
    screen = c.wait("Installation complete.", timeout=330 if args.tcg else 100)
    require("Stopped:" not in screen, "installer diagnostics")
    c.snapshot("installed")
    if wait:
        shutdown(c)
    print("PASS offline installation of LUKS2, ext4 and the UEFI image", flush=True)


def installed_prompt(c, args, first):
    """Complete the fd/jq review, without activating packages in a System guest."""
    if first:
        plan = c.wait("Type view, apply or Enter to keep a draft", timeout=140 if args.tcg else 65)
        require("+ fd" in plan and "+ jq" in plan and "+ tree" not in plan, "unexpected initial package choices")
        c.line("")
        c.wait("Draft kept.")
    text = c.wait("demo@arven arven>", timeout=125 if args.tcg else 60)
    require("Welcome, demo." in text, "unexpected console account")


class Workstation:
    def __init__(self, work, args, stack, *, refuse=False, setup=install, guard_console=None):
        self.guard_console = guard_console
        self.refuse = refuse
        self.work = work
        self.args = args
        self.glyphs = font(work, args.font)
        self.password = secrets.token_hex(7)
        self.phrase = secrets.token_hex(10)
        self.disk = console.new_disk(stack)
        with ExitStack() as stick:
            self.optical = (args.directory / "BUILD.json").exists()
            if self.optical:
                import console_iso as iso
                medium, self.details = iso.read_image(args.directory, stick, iso.WORKSTATION)
            else:
                medium, self.details = console.verified(args.directory, stick, "install")
            with self.guest(medium, network=True) as c:
                setup(c, args, self.password, self.phrase)
        self.verify()

    def prepare_drives(self, cmd, fds):
        """Allow the storage test to attach its second bounded disk before boot."""
        return fds

    def verify(self):
        saved.clean(self.disk, self.details["esp"])

    @contextmanager
    def guest(self, medium=None, *, network=False, adapter="virtio-net-pci", restricted=False,
              desktop=False, graphical_login=False, login_test=None, refused=False, verification=False,
              paired=False, exit_shell=False):
        if login_test is not None:
            require(medium is None and not network and not desktop and not graphical_login,
                    "test login requires an isolated installed console")
            require(not (verification and paired), "select one test identity")
        elif refused or verification or paired:
            raise ValueError("admission checks need an isolated test callback")
        with ExitStack() as stack:
            fw = {key: vm.copy_input(self.args.firmware / key, sha, stack)
                  for key, sha in vm.FIRMWARE.items()}
            cmd, fds = workstation.command(fw, medium, self.disk, network=network, tcg=self.args.tcg,
                                           optical=self.optical, desktop=desktop)
            fds = self.prepare_drives(cmd, fds)
            if medium is None and network:
                require("-nic" not in cmd and cmd.count("-netdev") == 1
                        and cmd[cmd.index("-netdev") + 1] == "user,id=eth,ipv4=on,ipv6=off",
                        "unexpected network backend or forwarded port")
                if restricted:
                    cmd[cmd.index("-netdev") + 1] += ",restrict=on"
                cmd[cmd.index("virtio-net-pci,netdev=eth,romfile=")] = f"{adapter},netdev=eth,romfile="
            else:
                require("-netdev" not in cmd and cmd[cmd.index("-nic") + 1] == "none", "unexpected networking")
            if login_test is not None:
                idx = cmd.index("-smbios") + 1
                require(cmd[idx] == "type=1,product=NixithTest", "unexpected machine identity")
                product = ("NixithPairTest01" if paired else
                           "NixithVerifyTest1" if verification else "NixithLoginTest1")
                cmd[idx] = "type=1,product=" + product
            cmd[cmd.index("-display") + 1] = "none"
            host, port, fds = workstation.volume_channel(stack, cmd, fds)
            proc, monitor = stack.enter_context(qmp_process(self.work, cmd, fds))
            port.close()
            c = Console(proc, monitor, self.glyphs, self.work)
            if self.guard_console is not None:
                self.guard_console(c)
            if medium is None:
                c.wait("Disk passphrase (Enter to power off)", timeout=140 if self.args.tcg else 45)
                if self.refuse:
                    self.refuse = False
                    wrong = "not-the-test-key-" + secrets.token_hex(4)
                    c.line(wrong)
                    screen = c.wait("Disk unlock failed.", timeout=150 if self.args.tcg else 25)
                    require("Password:" not in screen and "arven>" not in screen
                            and wrong not in screen, "unexpected access or credential echo")
                    for _ in range(80):
                        if c.text().count("Disk passphrase (Enter to power off)") == 2:
                            break
                        time.sleep(0.125)
                    else:
                        raise TimeoutError("no second disk prompt")
                    c.snapshot("refused")
                    print("PASS wrong disk passphrase refused before login, retry available", flush=True)
                c.line(self.phrase)
            # A Nith default or a TUI choice can open IWC independently of the DMI hint.
            if login_test is not None:
                c.wait("Password:", timeout=160 if self.args.tcg else 50)
                login_test(c)
            elif medium is None and (desktop or graphical_login):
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
                if not refused:
                    c.line("exit" if exit_shell else "off")
                c.wait("LUKS2 data closed.", timeout=35)
                shutdown(c)
            if refused:
                # A failed login must never mark a named disk ready to save.
                host.settimeout(1)
                with host.makefile("rb") as status:
                    require(status.read(8193) == b"NX-BOOT\n", "refused boot permitted a save")
            else:
                require(workstation.confirmed(host), "no confirmation of closed data volume")
        if medium is None:
            self.verify()
