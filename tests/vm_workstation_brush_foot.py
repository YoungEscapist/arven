#!/usr/bin/env python3
"""Verify the installed Brush shell in IWC's Foot terminal and on the Linux console."""
from contextlib import ExitStack
import time

from installer_guest import keys
from vm_console_install import command, entry, require
from vm_workstation import Workstation, installed_prompt
from vm_workstation_desktop import chord, click, panel, terminal, wait_frame
from vm_workstation_personal import setup


CONSOLE_PS1 = "demo@nixith-next nixith> "
FOOT_PS1 = "nixith> "
WORK = "brush-foot"


def open_foot(c, name, tcg):
    click(c, 224)
    wait_frame(c, name, terminal, timeout=30 if tcg else 14)
    time.sleep(0.75 if tcg else 0.5)


def run(work, args):
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(desktop=True) as c:
            installed_prompt(c, args, first=True)

            def check(cmd, expected):
                text = command(c, cmd).removesuffix(CONSOLE_PS1.split()[0]).rstrip()
                require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")

            check("printf '<%s>\\n' \"$PS1\"", f"<{CONSOLE_PS1}>")
            check("echo 'export FOOT_RC=loaded' >.brushrc", "")
            c.line("desktop")
            wait_frame(c, "desktop", panel, timeout=30 if args.tcg else 14)
            open_foot(c, "foot", args.tcg)
            c.line(f'd="$HOME/{WORK}"; mkdir "$d"')
            c.line("{ printf '<%s>\\n' \"$PS1\" \"$SHELL\" \"$TERM\" \"${PATH%%:*}\"; "
                   "readlink /proc/$$/exe; id -u; command -v cat; "
                   "test -t 0 && echo tty; } >\"$d/session\"")
            c.line('a=(zero brush); printf "%s\\n" "${a[1]}" >"$d/array"')
            c.line('type -t commands nixith >"$d/helpers"; commands >"$d/commands"; '
                   'nixith system source >"$d/source"')
            c.line('echo "$FOOT_RC $HISTFILE" >"$d/rc"')
            c.line('echo ok >"$d/Unique-Brush-Sample.txt"')
            c.type_text("cat brush-foot/Unique-B")
            keys(c, "tab")
            time.sleep(0.6)
            c.line(' >"$d/completed"')
            c.line('echo again >>"$d/history"')
            time.sleep(0.4)
            keys(c, "up ret")
            time.sleep(0.4)
            c.line("sleep 20")
            time.sleep(0.5)
            chord(c, "ctrl", "c")
            c.line('echo "$?" >"$d/interrupt"')
            c.line("clear")
            c.line("echo NixithOS Next")
            c.line("uname -mr")
            c.line("echo $SHELL $BRUSH_VERSION")
            c.line("readlink /proc/$$/exe")
            c.line("echo $TERM")
            c.line("command -v cat")
            c.line("nixith system source")
            c.line("nixith system doctor --ru")
            time.sleep(0.75 if args.tcg else 0.5)
            # This screen shows only probe output from the disposable guest.
            wait_frame(c, "brush-foot", terminal)

            c.line("exit")
            wait_frame(c, "foot-closed", lambda frame: panel(frame) and not terminal(frame))
            open_foot(c, "foot-reopened", args.tcg)
            c.line(f'readlink /proc/$$/exe >"$HOME/{WORK}/again"')
            time.sleep(0.75 if args.tcg else 0.5)
            keys(c, "f12")
            c.wait("Returned to the console.")
            c.wait(CONSOLE_PS1.rstrip())

            check("printf '<%s>\\n' \"$PS1\"", f"<{CONSOLE_PS1}>")
            check("printf '%s\\n' \"$SHELL\"", "/bin/brush")
            check("readlink /proc/$$/exe", "/bin/brush")
            check("id -u", "1000")
            check("uname -mr", "7.4.0 x86_64")
            check(f"d={WORK}", "")
            check("cat $d/session", f"<{FOOT_PS1}>\n</bin/brush>\n<foot>\n</libexec/uutils>\n"
                  "/bin/brush\n1000\n/libexec/uutils/cat\ntty")
            check("cat $d/rc", "loaded /run/brush/foot.history")
            check("cat $d/completed", "ok")
            check("cat $d/history", "again\nagain")
            check("cat $d/interrupt", "130")
            check("cat $d/array $d/helpers", "brush\nfunction\nfunction")
            check("busybox grep -c 'nit list.*nit verify' $d/commands", "1")
            check("cat $d/source $d/again", "/etc/nixith/system/next.nith\n/bin/brush")
            print("PASS personal rc, per-boot Foot history, Tab completion, arrow recall and Ctrl-C", flush=True)
            print("PASS Brush in Foot on IWC, terminal exit and relaunch, F12 return to Brush on the console",
                  flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
