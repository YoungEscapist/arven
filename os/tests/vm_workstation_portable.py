#!/usr/bin/env python3
"""Install from an unpacked tester kit, then reopen its encrypted VM after moving the kit."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import stat
import subprocess as sp
import sys
import tempfile
import time

from diagnostic_screen import Monitor
from vm_console_install import Console, command as console_command, entry, font, require
from vm_workstation import install
from vm_workstation_desktop import click, panel, terminal, wait_frame
import workstation_release


# Observe one private QEMU process. Only change the display backend and
# restrict the optional user network to the built-in virtual DHCP server.
WRAPPER = r"""
import os
import socket
import sys

def require(ok):
    if not ok:
        sys.exit("unexpected workstation machine")

args = sys.argv[1:]
setup = "-no-reboot" in args
require("-nodefaults" in args and "-no-user-config" in args)
require(args[args.index("-display")+1] == "gtk,gl=off,zoom-to-fit=on")
require(not any(x in args for x in ("-virtfs", "-fsdev", "-blockdev", "-hda", "-cdrom", "-net")))
expected = ["OVMF_CODE.fd", "OVMF_VARS.fd", "nx-console-preview"]
if setup:
    expected.append("disk.raw")
drives = [args[i+1] for i, key in enumerate(args) if key == "-drive"]
require(len(drives) == len(expected))
for name, drive in zip(expected, drives):
    path = next(x[5:] for x in drive.split(",") if x.startswith("file="))
    require(path.startswith("/proc/self/fd/") and path[14:].isdigit())
    require(os.readlink(path) == "/memfd:" + name + " (deleted)")
if setup:
    require("media=cdrom,readonly=on" in drives[-1])
if setup or os.environ["MODE"] == "offline":
    require("-netdev" not in args and args[args.index("-nic")+1] == "none")
else:
    idx = args.index("-netdev")+1
    require(args[idx] == "user,id=eth,ipv4=on,ipv6=off" and args.count("-netdev") == 1)
    args[idx] += ",restrict=on"
    require("type=1,product=NixithDesktop" in args)
args[args.index("-display")+1] = "none"
conn = socket.socket(socket.AF_UNIX)
conn.connect(os.environ["CAPTURE"])
conn.set_inheritable(True)
args.extend(["-chardev", "socket,id=monitor,fd=" + str(conn.fileno()),
             "-object", "monitor-qmp,id=qm,chardev=monitor"])
binary = os.environ["EMULATOR"]
os.execv(binary, [binary, *args])
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def exercise(root, screens, args):
    kit = root / "Переносимая ВМ"
    shutil.copytree(args.directory, kit, copy_function=shutil.copyfile)
    edition = workstation_release.release(kit)
    one_request = edition in ("system-r21", "system-arven")
    brush = one_request or edition in ("system-r18", "system-r19", "system-r20")
    r17 = brush or edition == "system-r17"
    doctor = r17 or edition == "system-r16"
    detailed_audit = doctor or edition == "system-r15"
    paired_audit = detailed_audit or edition == "system-r14"
    migrated_tools = paired_audit or edition == "system-r13"
    full_catalog = migrated_tools or edition == "system-r12"
    picker = full_catalog or edition == "system-r11"
    network_defaults = picker or edition == "system-r10"
    exporting = network_defaults or edition == "system-r9"
    staging = exporting or edition == "system-r8"
    personal = staging or edition == "system-r7"
    utility_shell = personal or edition == "system-r6"
    listings = utility_shell or edition in ("system-r4", "system-r5")
    direct_rules = listings or edition == "system-r3"
    installed_choices = direct_rules or edition == "system-tools"
    unified = installed_choices or edition in ("system-r1", "system-r2")
    access = "access-r5" if unified else edition

    def command(c, text):
        output = console_command(c, text)
        return output.removesuffix("demo@arven").rstrip() if unified else output

    def check_r17_links(c):
        if brush:
            require(command(c, "echo $SHELL $BRUSH_VERSION") == "/bin/brush 0.5.0",
                    "wrong portable login shell")
            require(command(c, "readlink /proc/$$/exe") == "/bin/brush", "unexpected portable shell")
        for name in ("chgrp", "chown", "dd", "echo", "hostname", "printf"):
            require(command(c, f"busybox readlink /libexec/uutils/{name}") == "coreutils",
                    f"missing or incorrect uutils link for {name}")

    glyphs = font(root, args.font)
    password, phrase = secrets.token_hex(7), secrets.token_hex(10)
    home, state = root / "home", root / "state"
    home.mkdir(mode=0o700)
    snap = state / "arven/workstation/console-vms/studio/disk.nx"
    backup = root / "studio-portable-backup.nx"
    binary = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(binary, "QEMU not found")
    with tempfile.TemporaryDirectory(prefix="nx-qemu-") as tools, socket.socket(socket.AF_UNIX) as server:
        wrapper = Path(tools) / "qemu"
        wrapper.write_text(f"#!{sys.executable} -I\n" + WRAPPER)
        wrapper.chmod(0o700)
        sock = str(root / "qmp")
        server.bind(sock)
        server.listen(2)
        server.settimeout(120 if args.tcg else 45)
        env = dict(PATH=str(home), HOME=str(home), XDG_STATE_HOME=str(state), TMPDIR=str(root),
                   QEMU=str(wrapper), EMULATOR=str(Path(binary).absolute()), CAPTURE=sock, LANG="C.UTF-8")

        def cli(*flags, name="studio"):
            return [sys.executable, "-I", str(kit / "run.pyz"), "--vm", name, *flags]

        def check(expect_ok, name="studio"):
            done = sp.run(cli("--check", name=name), env=env, cwd=home,
                          stdout=sp.PIPE, stderr=sp.STDOUT, timeout=30)
            require((done.returncode == 0) == expect_ok and b"Traceback" not in done.stdout, str(done.stdout))

        @contextmanager
        def launch(mode, *flags, name="studio"):
            if args.tcg:
                flags += ("--tcg",)
            with (screens / (mode + ".log")).open("xb") as log:
                proc = sp.Popen(cli(*flags, name=name), env=dict(env, MODE=mode), cwd=home,
                                start_new_session=True, stdin=sp.DEVNULL, stdout=log, stderr=log)
                try:
                    yield proc
                    require(proc.wait(timeout=55) == 0, "portable launcher failed to save")
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=10)

        @contextmanager
        def guest(proc, setup=False):
            with server.accept()[0] as channel:
                c = Console(proc, Monitor(channel, root), glyphs, screens)
                if not setup:
                    c.wait("Disk passphrase (Enter to power off)", timeout=160 if args.tcg else 50)
                    c.line(phrase)
                    c.wait("Password:", timeout=160 if args.tcg else 50)
                    c.line(password)
                yield c
                if not setup:
                    c.line("off")
                    c.wait("LUKS2 data closed.", timeout=40)

        with launch("online", "--network", "--desktop") as proc:
            with guest(proc, setup=True) as c:
                if edition == "system-arven":
                    import manual_guest
                    manual_guest.install(c, args, password, phrase, wait=False, english=True)
                else:
                    install(c, args, password, phrase, wait=False)
            with guest(proc) as c:
                if personal:
                    first = c.wait("Type view, apply or Enter to keep a draft", timeout=120 if args.tcg else 60)
                    require("+ fd\n+ jq" in first and "+ tree" not in first, "default selection lost")
                    c.line("")
                    c.wait("Draft kept.")
                if unified:
                    c.wait("demo@arven arven>", timeout=90 if args.tcg else 35)
                    c.line("desktop")
                wait_frame(c, "desktop", panel, timeout=70 if args.tcg else 18)
                require(snap.exists(), "installation not committed before login")
                check(False)  # Cannot open a live VM even for offline verification.
                click(c, 222)
                wait_frame(c, "foot", terminal, timeout=40 if args.tcg else 12)
                time.sleep(0.5)
                c.line("echo portable >moved-note")
                c.line("net status")
                time.sleep(0.5)
                live_backup = sp.run(cli("--backup", str(backup)), env=env, cwd=home,
                                     stdout=sp.PIPE, stderr=sp.STDOUT, timeout=30)
                require(live_backup.returncode != 0 and b"Traceback" not in live_backup.stdout,
                        "backup accepted a live VM")
                require(not backup.exists(), "live backup left an archive")
                c.monitor.key("f12")
                c.wait("Returned to the console.", timeout=35)
                c.wait("arven>")
                require("10.0.2.15/24" in command(c, "net wait"), "missing desktop lease")
                require(command(c, "cat moved-note") == "portable", "terminal did not write the file")
                if r17:
                    check_r17_links(c)
                if access == "access-r5":
                    for cmd in ("mkdir -p mine/etc", "cp /etc/passwd mine/etc/passwd",
                                "doas-rs example-self >mine/test.nith", "nith access mine/test.nith >p.plan"):
                        require(command(c, cmd) == "", f"portable project step failed: {cmd}")
                    require(command(c, "test -s p.plan && echo ready") == "ready", "plan was not written")
                c.snapshot("before-move")
        require(stat.S_IMODE(snap.stat().st_mode) == 0o600, "wrong permissions")
        check(True)
        saved_disk = digest(snap)
        made = sp.run(cli("--backup", str(backup)), env=env, cwd=home,
                      stdout=sp.PIPE, stderr=sp.STDOUT, timeout=60)
        require(made.returncode == 0 and b"Traceback" not in made.stdout, str(made.stdout))
        require(backup.is_file() and backup.stat().st_size > 0, "backup archive missing")
        saved_backup = digest(backup)
        require(saved_backup == saved_disk and stat.S_IMODE(backup.stat().st_mode) == 0o600, "bad backup")
        print("PASS portable lock, IWC, Foot, restricted DHCP, private XDG snapshot and clean shutdown", flush=True)
        kit = kit.rename(root / "relocated")
        restored = sp.run(cli("--restore-from", str(backup), name="recovered"), env=env, cwd=home,
                          stdout=sp.PIPE, stderr=sp.STDOUT, timeout=60)
        require(restored.returncode == 0 and b"Traceback" not in restored.stdout, str(restored.stdout))
        check(True, "recovered")
        restored_snap = state / "arven/workstation/console-vms/recovered/disk.nx"
        require(restored_snap.is_file() and digest(restored_snap) == saved_backup, "bad restored disk")
        with launch("offline", name="recovered") as proc:
            with guest(proc) as c:
                c.wait("arven>")
                require("Offline" in command(c, "net status"), "offline boot acquired network")
                if edition in ("kernshuffle", "tui") or access.startswith("access"):
                    require(command(c, "kernshuffle status") == "KernShuffle 7.4.0 63c39a3841ca09b8",
                            "unexpected portable relink")
                    require("uutils coreutils" in command(c, "cat --version"), "missing Rust tools")
                if access.startswith("access"):
                    require(command(c, "doas-rs check") == "valid simulation: doas-rs (3 rules)",
                            "restored VM lost its policy simulator")
                    require(command(c, "doas-rs explain demo root -- /bin/sh") == "deny: explicit deny",
                            "restored VM did not enforce the simulation rule")
                    require(command(c, "command -v paste") == "/libexec/uutils/paste", "missing paste")
                if access in ("access-r2", "access-r3", "access-r4", "access-r5"):
                    require(command(c, "doas-rs explain-self -- /bin/id -u") ==
                            "simulation: doas-rs: exact rule, authentication required (not executed)",
                            "restored VM lost its bound UID")
                    require(command(c, "command -v tac") == "/libexec/uutils/tac", "missing tac")
                    print(f"PASS restored {edition}, Linux 7.4.0, current UID, denied shell and tac", flush=True)
                if access in ("access-r3", "access-r4", "access-r5"):
                    require('deny root ["/bin/sh"]' in command(c, "doas-rs list-self"),
                            "restored VM lost its own policy listing")
                    require(command(c, "sha256sum -c /etc/nixith/nit.sha256") == "/bin/nit: OK",
                            "offline client differs from the installed build")
                    require(command(c, "command -v arch") == "/libexec/uutils/arch", "missing arch")
                    print(f"PASS restored {edition} list-self, offline client digest and arch", flush=True)
                if access in ("access-r4", "access-r5"):
                    require(command(c, "doas-rs diff-self /etc/nixith/access.plan") ==
                            "simulation: diff-self uid=1000 (no execution)", "policy comparison failed")
                    require(command(c, "numfmt --from=iec 1K") == "1024", "missing numfmt")
                    require(command(c, "command -v numfmt") == "/libexec/uutils/numfmt", "wrong numfmt")
                    print(f"PASS restored {edition} diff-self and numfmt", flush=True)
                if access == "access-r5":
                    require(command(c, "nith access mine/test.nith >again.plan") == "", "project was lost")
                    require(command(c, "busybox cmp p.plan again.plan && echo same") == "same", "project changed")
                    require(command(c, "doas-rs preview-self p.plan -- /bin/sh") ==
                            "proposal only: uid=1000 (not applied)\ndeny: explicit deny", "preview changed")
                    require(command(c, "command -v sha512sum") == "/libexec/uutils/sha512sum",
                            "missing SHA-512 after restore")
                    require(command(c, "id -u") == "1000", "incorrect restored UID")
                    print(f"PASS restored {edition} private Nith example, preview-self and sha512sum", flush=True)
                if unified:
                    require(command(c, "busybox hostname") == "arven", "hostname lost after transfer")
                    require(command(c, "p=/etc/arven/system.rune") == "", "cannot set project path")
                    require(command(c, "nith system --no-packages $p out && echo done") == "done",
                            "unified project missing or invalid after transfer")
                    require(command(c, "f=etc/nixith/access.plan") == "", "cannot set plan path")
                    require(command(c, "busybox cmp out/$f /$f && echo same") == "same", "system policy changed")
                    if installed_choices or edition == "system-r2":
                        summary = " ".join(command(c, "nixith system").split())
                        require("timezone Europe/Moscow Europe/Moscow" in summary
                                and "locale ru_RU.UTF-8 ru_RU.UTF-8" in summary,
                                "restored installation settings or project defaults changed")
                        require(command(c, "nixith system plan $p") == "No changes to the image configuration.\n"
                                "Preview only. System and personal profile unchanged.", "restored preview differs")
                    if installed_choices:
                        from vm_workstation_tools import INSTALLED, saved
                        count = 90 if r17 else 84 if migrated_tools else 79 if network_defaults else 74 if utility_shell else 69 if listings else 64
                        require(f"uutils {count} commands in image, enabled" in summary, "lost extended file commands")
                        require(command(c, "command -v install") == "/libexec/uutils/install", "missing install")
                        if migrated_tools:
                            require(command(c, "command -v ptx") == "/libexec/uutils/ptx", "missing new applets")
                        if r17:
                            check_r17_links(c)
                        require(command(c, "nixith system save --installed choices") == saved("choices"),
                                "cannot export restored preferences")
                        require(command(c, "nixith system plan choices/next.nith") == INSTALLED,
                                "restored preferences do not match installation choices")
                        print(f"PASS restored guest exports the installed choices and exposes {count} uutils", flush=True)
                    if direct_rules:
                        preface = "Nith: system.access only (imports ignored)\n"
                        require(command(c, "doas-rs diff-self --nith choices/next.nith; echo $?") ==
                                preface + "simulation: diff-self uid=1000 (no execution)\n0",
                                "exported rules differ after restore")
                        require(command(c, "doas-rs preview-self --nith mine/test.nith -- /bin/sh; echo $?") ==
                                preface + "proposal only: uid=1000 (not applied)\ndeny: explicit deny\n1",
                                "direct Nith preview changed after restore")
                        print("PASS restored direct Nith preview and installed rule comparison", flush=True)
                    if listings:
                        require(command(c, "d='doas-rs diff-self --between-nith'") == "", "cannot set diff command")
                        reply = command(c, "$d mine/test.nith choices/next.nith -- /bin/uname -r; echo $?")
                        require("before  doas-rs  deny  command not listed for subject" in reply
                                and reply.endswith("after   doas-rs  authenticate  exact rule, authentication required\n1"),
                                "wrong comparison after restore")
                        require(command(c, "pathchk --portability -- moved-note; echo $?") == "0",
                                "path check failed after restore")
                        require(command(c, "dir -1N choices") == "etc\nnext.nith\nworkstation.nith",
                                "wrong restored project listing")
                        require(command(c, "pr -t -n:2 moved-note") == " 1:portable", "page formatter changed")
                        print("PASS restored personal comparison, dir, pathchk and pr", flush=True)
                    if utility_shell or edition == "system-r5":
                        require("utilities uutils uutils" in " ".join(summary.split()), "lost shell default")
                        require(command(c, "busybox grep -c 'utilities = uutils' choices/next.nith") == "1",
                                "installed choice was not exported")
                        require(command(c, "doas-rs example-self --provider sudo-rs >sudo.nith") == "",
                                "could not generate a sudo-rs proposal")
                        require(command(c, "doas-rs example-self --provider none >off.nith") == "",
                                "could not generate a disabled proposal")
                        reply = command(c, "$d sudo.nith off.nith -- /bin/id -u; echo $?")
                        require("before  sudo-rs  authenticate  exact rule, authentication required" in reply
                                and reply.endswith("after   none  deny  provider disabled\n1"), "wrong provider change")
                        require(command(c, "doas-rs check") == "valid simulation: doas-rs (3 rules)",
                                "provider example changed the installed policy")
                        print("PASS restored shell preference and isolated provider examples", flush=True)
                    if utility_shell:
                        from vm_workstation_tools import NOTICE
                        require(command(c, "nixith system plan --installed choices/next.nith") ==
                                "No changes to the installed configuration.\n" + NOTICE, "different restored settings")
                        require(command(c, "nixith system diff $p choices/next.nith") == INSTALLED,
                                "project comparison lost the installed settings")
                        require(command(c, "command -v expr") == "/libexec/uutils/expr", "new tools not restored")
                        require(command(c, "echo 'expr 4 + 8' | nixith system shell choices/next.nith") == "12",
                                "could not run a temporary shell after restoring the VM")
                        print("PASS restored installed defaults, two-project diff and temporary shell", flush=True)
                    if personal:
                        from vm_workstation_personal import preview
                        require("personal fd,jq fd,jq" in summary, "personal selection lost")
                        require(command(c, "nixith system packages choices/next.nith") == preview("fd,jq", "+ fd\n+ jq"),
                                "wrong package preview after restoring the VM")
                        require(command(c, "command -v jq || echo absent") == "absent", "restore applied a draft")
                        require(command(c, "busybox cmp profile.nith /etc/nixith/first-extras/3.nith && echo ok")
                                == "ok", "draft did not survive backup")
                        print("PASS restored original package suggestion without activation", flush=True)
                    if staging:
                        require(command(c, "busybox sed 's/fd, jq/tree/' choices/next.nith >choices/tree.nith") == "",
                                "cannot prepare restored draft")
                        plan = command(c, "nixith system packages --draft choices/tree.nith")
                        require({"Draft extras  tree", "  - jq", "  - fd", "  + tree", "+ tree", NOTICE}
                                <= set(plan.splitlines()), "unexpected restored draft plan")
                        reply = command(c, "nixith system packages --stage choices/tree.nith")
                        require("Updated ~/profile.nith only" in reply and
                                command(c, "command -v tree || echo absent") == "absent",
                                "unexpected activation in restored VM")
                        require("+ tree" in command(c, "nixith plan").splitlines(), "new draft not saved")
                        print("PASS restored profile accepts draft-only changes without activation", flush=True)
                    if exporting:
                        from vm_workstation_tools import audit, exported
                        require(command(c, "doas-rs audit-self") == audit(), "audit failed after restore")
                        require(command(c, "nixith system save --draft transfer") == exported("transfer", "tree"),
                                "export failed after restore")
                        require(command(c, "busybox cmp transfer/next.nith choices/tree.nith && echo ok") == "ok",
                                "unexpected project after backup and restore")
                        print("PASS audited and exported restored draft to a new Nith project", flush=True)
                    if picker:
                        from vm_workstation_picker import BASE, states
                        states(lambda cmd, _: command(c, cmd), BASE, BASE | {"tree"})
                        print("PASS restored local package list distinguishes draft from active profile", flush=True)
                        if full_catalog:
                            require("Draft updated" in command(c, "nixith add which"), "new package after restore")
                            require(command(c, "nixith system save --draft --all travel") == exported("travel", "tree,which"),
                                    "full project export failed after restore")
                            states(lambda cmd, _: command(c, cmd), BASE, BASE | {"tree", "which"})
                            print("PASS full export after restore, no activation", flush=True)
                        if migrated_tools:
                            require(command(c, "t='nixith system tools --use-image travel/next.nith'") == "",
                                    "failed to prepare migration")
                            require(command(c, "$t moved >/dev/null; echo $?") == "0",
                                    "copy failed after restore")
                            require(command(c, "$t moved >/dev/null 2>&1; echo $?") == "1",
                                    "occupied destination should return failure")
                            require(command(c, "busybox cmp travel/next.nith moved/next.nith && echo ok") == "ok",
                                    "no-op changed the source selection")
                            require(command(c, "stat -c '%a' moved moved/next.nith") == "700\n600",
                                    "unsafe permissions after restore")
                            print("PASS restored tools command, exact 0/1 exit codes and private copy", flush=True)
                        if paired_audit:
                            from vm_workstation_compare import INSTALLED as ORIGIN, NITH, PAIR, maximum, report
                            require(command(c, "a='doas-rs audit-self'") == "", "audit command")
                            for query, source in (
                                ("--compare --nith moved/next.nith", ORIGIN + "\n" + NITH),
                                ("--between-nith travel/next.nith moved/next.nith", PAIR),
                            ):
                                wanted = report(source, (16, 16), (4, 4), (2, 0, 0), (14, 0))
                                require(command(c, f"$a {query}; echo $?") == wanted + "\n0",
                                        "restored paired audit changed")
                            if detailed_audit:
                                require(command(c, "d='doas-rs audit-self --changes'") == "", "details command")
                                require(command(c, "doas-rs example-self >base") == "", "missing local example")
                                wanted = report(ORIGIN + "\n" + NITH, (16, 9), (4, 4), (1, 0, 1), (11, 3))
                                wanted += ('\nChanged requests  listed=1  other-denials=3'
                                           '\nauthenticate -> command  ["/bin/uname", "-r"]\n1')
                                require(command(c, "$d --compare --nith base; echo $?") == wanted,
                                        "changed requests and installed plan differ after restore")
                                c.snapshot("restored-changes")
                                print("PASS detailed audit after restoration", flush=True)
                            if one_request:
                                prefix = (f"{ORIGIN}\n{NITH}\n"
                                          "Simulation only  uid=1000  provider=doas-rs -> doas-rs\n"
                                          "Rust + Rattle  before=16  after=9  engine-mismatches=0\n"
                                          "One request  before=authenticate  after=")
                                for query, answer, changed in (("/bin/id -u", "authenticate", False),
                                                               ("/bin/uname -r", "command", True)):
                                    cmd = f"$a --request --compare --nith base -- {query}; echo $?"
                                    wanted = prefix + answer + f"\nrequest-changed={str(changed).lower()}\n{int(changed)}"
                                    require(command(c, cmd) == wanted, "one-request audit changed after restore")
                                c.snapshot("restored-request")
                                print("PASS exact private requests after restoration", flush=True)
                            maximum(c, lambda cmd: command(c, cmd))
                            print("PASS installed and paired audit after restoration", flush=True)
                            if doctor:
                                health = command(c, "nixith system doctor; echo $?")
                                require(health.endswith("\n0") and health.count("[ok]") == 10
                                        and f"uutils links  {count}" in health
                                        and "Journal matches selections" in health
                                        and "Rust + Rattle agree" in health, "restored diagnostics failed")
                                print("PASS diagnostic on restored system", flush=True)
                    print(f"PASS restored {edition} defaults and recompiled original rules", flush=True)
                require(command(c, "cat moved-note") == "portable", "file lost after moving kit")
                command(c, "echo recovered >moved-note")
                require(command(c, "cat moved-note") == "recovered", "restored VM did not accept a write")
                require("generation 1 verified" in command(c, "nit verify"), "package check")
                c.snapshot("after-move")
        check(True, "recovered")
        require(digest(snap) == saved_disk, "restore changed original VM")
        require(digest(backup) == saved_backup, "restored VM changed backup")
        check(True)
        workstation_release.verify(kit)
        require(not list(home.iterdir()), "unexpected files in test home")
        print("PASS moved kit, independent archive restore, saved note, offline packages and unchanged source")


def run(screens, args):
    # Don't execute any copied Python until the package matches local sources.
    workstation_release.verify(args.directory)
    with tempfile.TemporaryDirectory(prefix="nx-hand-", dir="/dev/shm") as folder:
        exercise(Path(folder), screens, args)


if __name__ == "__main__":
    entry(__doc__, run)
