#!/usr/bin/env python3
"""Move a public all-programs export from System r12 to r13 or from System r13/r16 to r17."""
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

R13_ADDITIONS = ("more", "ptx", "stty", "sync", "yes")
R17_ADDITIONS = ("chgrp", "chown", "dd", "echo", "hostname", "printf")


# Exact shared result from the KVM and TCG System r12 export tests.
# A later compiler change must not silently update the migration input.
R12_EXPORT = {
    "next.nith": "2efd927d6556f1a719ba3117d39f25196e360ce26a646c2a90718642c5cf5baa",
    "workstation.nith": "57b55ff4ffd6e28ada51fb4942c4f9cb2e4be030a80b3e439e0ff53dd61e5aa3",
    "etc/passwd": "1d8107023819e94d79e37d2d51e435c79bc765c8dfc33fdc18fa97e373b870f4",
    "etc/group": "e529f6b1d4f05def46c85d3c8e08631787d61d5e446618ac87bcd3feb3c5fe21",
}


# Public project exported from both emulators with 84 commands and all ten programs.
R13_EXPORT = {**R12_EXPORT,
              "next.nith": "f24f0823e2ad41bbdc43d454833404e95661ea2b781de821ae9aaaf114504487"}


def previous(r17):
    version = "r13/r16" if r17 else "r12"
    files = reference("next-r13.nith" if r17 else "next-network.nith")
    expected = R13_EXPORT if r17 else R12_EXPORT
    require({k: hashlib.sha256(v).hexdigest() for k, v in files.items()} == expected,
            f"the rebuilt project no longer matches the original System {version} export")
    if os.environ.get("NIXITH_LEGACY_EXPORT"):
        # Never pass unchecked input to a guest. Read only the four files
        # of the known public export for this migration.
        directory = Path(os.environ["NIXITH_LEGACY_EXPORT"])
        require(directory.is_dir() and not directory.is_symlink()
                and (directory / "etc").is_dir() and not (directory / "etc").is_symlink(),
                "unexpected export directory")
        for key, wanted in files.items():
            source = directory / key
            require(source.is_file() and not source.is_symlink() and source.stat().st_size == len(wanted),
                    f"unexpected {version} project file")
            data = source.read_bytes()
            require(data == wanted, f"not the public {version} ten-program export")
            files[key] = data
    return files


def preview(c, check, before, after, r17):
    version = "r13/r16" if r17 else "r12"
    old_count, new_count = (84, 90) if r17 else (79, 84)
    additions = R17_ADDITIONS if r17 else R13_ADDITIONS
    changes = "\n".join("+ uutils  " + name for name in additions)
    migration = f"uutils  {old_count} -> {new_count} commands\n{changes}\n"
    same = f"uutils  {new_count} -> {new_count} commands\nAlready matches the image selection.\n"
    # The three shared public templates are already present on the image.
    # Transfer the old public entry using the offline test keyboard.
    require(all(before[key] == after[key] for key in before if key != "next.nith"),
            f"templates changed since {version}")
    if r17:
        check("busybox echo '# private draft comment' >>profile.nith")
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
    check("$t $p", migration + NOTICE)
    check("test ! -e transfer && echo unchanged", "unchanged")
    check("busybox cmp keep profile.nith && echo unchanged", "unchanged")
    if r17:
        fallback = check("""echo 'busybox readlink "${PATH%%:*}/chgrp" || echo absent' | nixith system shell $p""", None)
        require(fallback in ("/bin/busybox", "absent"), "old project selected the new chgrp")
    else:
        check("echo 'command -v ptx || echo absent' | nixith system shell $p", "absent")
    c.snapshot("tools-preview")
    added = "six" if r17 else "five"
    print(f"PASS exact {version} export, {old_count} commands, preview of {added} additions without activation")
    check("$t --use-image $p transfer", migration +
          "Saved ~/transfer/next.nith\nOnly the uutils list was selected from the image.")
    check("nixith system diff $p $q", changes + "\n" + NOTICE)
    check("$t $q", same + NOTICE)
    c.snapshot("tools-copy")
    if r17:
        # Inspect the temporary PATH entries directly because ash has built-ins.
        for name in additions:
            check(f"""echo 'busybox readlink "${{PATH%%:*}}/{name}"' | nixith system shell $q""",
                  f"/libexec/uutils/{name}")
        check("busybox find transfer -mindepth 1 | busybox wc -l", "5")
    else:
        check("echo 'readlink $(command -v ptx)' | nixith system shell $q", "/libexec/uutils/ptx")
    check("nixith system plan --installed $q", "~ personal  fd,jq -> " + ALL + "\n" + NOTICE)
    check("$t --use-image $p transfer >/dev/null 2>&1; echo $?", "1")
    check("busybox cp $p legacy/edit.nith")
    check("echo '# outside the export' >>legacy/edit.nith")
    check("$t --use-image legacy/edit.nith extra >/dev/null 2>&1; echo $?", "1")
    check("test ! -e extra && echo unchanged", "unchanged")
    check("busybox sed 's@network = dhcp@network = [\"10.0.2.33/24\", \"10.0.2.2\", \"10.0.2.3\"]@' $p >legacy/ip.nith")
    check("i=legacy/ip.nith")
    check("$t $i", migration + NOTICE)
    check("$t --use-image $i ip >/dev/null 2>&1; echo $?", "1")
    check("test ! -e ip && echo unchanged", "unchanged")
    check("$t --use-image $i --include-ipv4 ip >/dev/null && echo copied", "copied")
    check("nixith system diff $i ip/next.nith", changes + "\n" + NOTICE)
    check("busybox rm legacy/edit.nith legacy/ip.nith")
    check("busybox cmp keep profile.nith && echo unchanged", "unchanged")
    states(check, BASE, BASE | {"fd", "jq"})
    require("generation 1 verified" in get("nit verify"), "migration activated a generation")
    print("PASS existing destination, unreviewed content and unapproved static IPv4 refused, opt-in honored")
    capture(get, before, "legacy")
    return capture(get, after)


def run(work, args):
    r17 = os.environ.get("NIXITH_SYSTEM_R17") == "1"
    old = previous(r17)
    new = reference("next-r17.nith" if r17 else "next-r13.nith")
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
            output = preview(c, check, old, new, r17)
            if r17:
                from workstation_uutils_r17 import exercise, demo
                exercise(check, 1)
                demo(c, check)
        workstation_system.write_project(work / "project", output)
    count = 90 if r17 else 84
    print(f"PASS {count} commands, original untouched, four public files and ten programs preserved")


if __name__ == "__main__":
    entry(__doc__, run)
