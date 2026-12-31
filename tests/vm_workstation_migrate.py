#!/usr/bin/env python3
"""Move an exact all-programs System r12 export to the System r13 uutils selection."""
from contextlib import ExitStack
from pathlib import Path
import base64
import hashlib
import os

from vm_console_install import command, entry, require
from vm_workstation import Workstation
from vm_workstation_catalog import ALL, reference
from vm_workstation_personal import setup
from vm_workstation_picker import BASE, states
from vm_workstation_rebuild import capture
from vm_workstation_stage import PROMPT
from vm_workstation_tools import NOTICE, saved
import workstation_system

CHANGES = "\n".join("+ uutils  " + name for name in ("more", "ptx", "stty", "sync", "yes"))
PREVIEW = "uutils  79 -> 84 commands\n" + CHANGES + "\n" + NOTICE
SAME = "uutils  84 -> 84 commands\nAlready matches the image selection.\n" + NOTICE


# Exact shared result from the KVM and TCG System r12 export tests.
# A later compiler change must not silently update the migration input.
R12_EXPORT = {
    "next.nith": "2efd927d6556f1a719ba3117d39f25196e360ce26a646c2a90718642c5cf5baa",
    "workstation.nith": "57b55ff4ffd6e28ada51fb4942c4f9cb2e4be030a80b3e439e0ff53dd61e5aa3",
    "etc/passwd": "1d8107023819e94d79e37d2d51e435c79bc765c8dfc33fdc18fa97e373b870f4",
    "etc/group": "e529f6b1d4f05def46c85d3c8e08631787d61d5e446618ac87bcd3feb3c5fe21",
}


def previous():
    files = reference("next-network.nith")
    require({k: hashlib.sha256(v).hexdigest() for k, v in files.items()} == R12_EXPORT,
            "the rebuilt project no longer matches the original System r12 export")
    if os.environ.get("NIXITH_LEGACY_EXPORT"):
        # Never pass unchecked input to a guest. Read only the four files
        # of the specific public export already covered in the r12 tests.
        directory = Path(os.environ["NIXITH_LEGACY_EXPORT"])
        require(directory.is_dir() and not directory.is_symlink()
                and (directory / "etc").is_dir() and not (directory / "etc").is_symlink(),
                "unexpected export directory")
        for key, wanted in files.items():
            source = directory / key
            require(source.is_file() and not source.is_symlink() and source.stat().st_size == len(wanted),
                    "unexpected r12 project file")
            data = source.read_bytes()
            require(data == wanted, "not the public r12 ten-program export")
            files[key] = data
    return files


def preview(c, check, before, after):
    # The three shared public templates are already present on the image.
    # Transfer just the actual r12 entry using the offline test keyboard.
    require(all(before[key] == after[key] for key in before if key != "next.nith"),
            "templates changed since r12")
    check("nixith system save --installed legacy", saved("legacy"))
    check("p=legacy/next.nith")
    check("q=transfer/next.nith")
    check("t='nixith system tools'")
    check("busybox cp profile.nith keep")
    data = base64.b64encode(before["next.nith"]).decode("ascii")
    check(": >entry.b64")
    for start in range(0, len(data), 80):
        check("echo " + data[start:start+80] + " >>entry.b64")
    check("busybox base64 -d entry.b64 >$p")
    check("busybox rm entry.b64")
    get = lambda cmd: check(cmd, None)
    capture(get, before, "legacy")
    c.line(r"printf '\033[H\033[2J'")
    c.wait(PROMPT + " nixith>")
    check("$t $p", PREVIEW)
    check("test ! -e transfer && echo unchanged", "unchanged")
    check("busybox cmp keep profile.nith && echo unchanged", "unchanged")
    check("echo 'command -v ptx || echo absent' | nixith system shell $p", "absent")
    c.snapshot("tools-preview")
    print("PASS exact r12 export, 79 commands, preview of five additions without activation")
    check("$t --use-image $p transfer", PREVIEW.removesuffix(NOTICE) +
          "Saved ~/transfer/next.nith\nOnly the uutils list was selected from the image.")
    check("nixith system diff $p $q", CHANGES + "\n" + NOTICE)
    check("$t $q", SAME)
    c.snapshot("tools-copy")
    check("echo 'readlink $(command -v ptx)' | nixith system shell $q", "/libexec/uutils/ptx")
    check("nixith system plan --installed $q", "~ personal  fd,jq -> " + ALL + "\n" + NOTICE)
    check("$t --use-image $p transfer >/dev/null 2>&1; echo $?", "1")
    check("busybox cp $p legacy/edit.nith")
    check("echo '# outside the export' >>legacy/edit.nith")
    check("$t --use-image legacy/edit.nith extra >/dev/null 2>&1; echo $?", "1")
    check("test ! -e extra && echo unchanged", "unchanged")
    check("busybox sed 's@network = dhcp@network = [\"10.0.2.33/24\", \"10.0.2.2\", \"10.0.2.3\"]@' $p >legacy/ip.nith")
    check("i=legacy/ip.nith")
    check("$t $i", PREVIEW)
    check("$t --use-image $i ip >/dev/null 2>&1; echo $?", "1")
    check("test ! -e ip && echo unchanged", "unchanged")
    check("$t --use-image $i --include-ipv4 ip >/dev/null && echo copied", "copied")
    check("nixith system diff $i ip/next.nith", CHANGES + "\n" + NOTICE)
    check("busybox rm legacy/edit.nith legacy/ip.nith")
    check("busybox cmp keep profile.nith && echo unchanged", "unchanged")
    states(check, BASE, BASE | {"fd", "jq"})
    require("generation 1 verified" in get("nit verify"), "migration activated a generation")
    print("PASS existing destination, unreviewed content and unapproved static IPv4 refused, opt-in honored")
    capture(get, before, "legacy")
    return capture(get, after)


def run(work, args):
    old, new = previous(), reference("next-r13.nith")
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=setup)
        with machine.guest(desktop=True) as c:
            c.wait("Type view, apply or Enter to keep a draft", timeout=130 if args.tcg else 55)
            c.line("")
            c.wait("Draft kept.")
            c.wait(PROMPT + " nixith>", timeout=120 if args.tcg else 55)

            def check(cmd, wanted=""):
                actual = command(c, cmd).removesuffix(PROMPT).rstrip()
                if wanted is not None:
                    require(actual == wanted, f"{cmd}: {actual!r}, expected {wanted!r}")
                return actual

            check("uname -r", "7.4.0")
            check("cat /proc/1/comm", "ninit")
            check("id -u", "1000")
            output = preview(c, check, old, new)
        workstation_system.write_project(work / "project", output)
    print("PASS 84 commands, original untouched, four public files and ten programs preserved")


if __name__ == "__main__":
    entry(__doc__, run)
