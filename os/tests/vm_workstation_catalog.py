#!/usr/bin/env python3
"""Verify all eight optional packages, export only the four public project files, or test their rebuilt ISO."""
from contextlib import ExitStack
from pathlib import Path
import os
import time

from installer_guest import credentials, keys, start
from vm_console_install import command, entry, require, shutdown
from vm_workstation import Workstation
from vm_workstation_personal import setup
from vm_workstation_picker import BASE, CHOICES, states
from vm_workstation_rebuild import ROOT, capture
from vm_workstation_stage import PROMPT
from vm_workstation_tools import NOTICE, audit, exported, saved
import workstation_system

ALL = "fd,file,fzf,hyperfine,jq,micro,tree,which"
OLD = {"jq", "fd", "tree"}
PROFILE = "/etc/nixith/first-extras/255.nith"
TOOLS = ("jq", "fd", "tree", "file", "fzf", "hyperfine", "micro", "which")


def reference(profile=None):
    if profile is None:
        profile = ("next-r17.nith" if os.environ.get("NIXITH_SYSTEM_R17") == "1"
                   else "next-r13.nith" if os.environ.get("NIXITH_SYSTEM_R13") == "1" else "next-network.nith")
    require(profile in ("next-network.nith", "next-r13.nith", "next-r17.nith"), "unexpected reference release")
    project = workstation_system.compile_project(
        ROOT / "configs/console" / profile, ROOT / "build/nith-host",
        Path(os.environ["NIXITH_TEST_NINIT"]), Path(os.environ["NIXITH_TEST_ENGINE"]))
    files = project.sources.copy()
    require(files.keys() == {"next.nith", "workstation.nith", "etc/passwd", "etc/group"},
            "unexpected project files")
    source = files["next.nith"]
    for field, value in ((b"language = ru", b"language = en"), (b"personal = [fd, jq]",
                          b"personal = [fd, file, fzf, hyperfine, jq, micro, tree, which]")):
        require(source.count(field) == 1, "unexpected reference template")
        source = source.replace(field, value)
    files["next.nith"] = source
    return files


def selected(c, enabled):
    until = time.monotonic() + 15
    wanted = "which [+]" if enabled else "which [ ]"
    while time.monotonic() < until:
        if wanted in " ".join(c.text().split()):
            return
        time.sleep(0.1)
    c.snapshot("toggle-failed")
    raise AssertionError("wrong highest bit, expected " + wanted)


def install_full(c, args, password, phrase):
    # The second ISO must supply English and the entire selection itself.
    require(start(c, args, english=False), "TUI required")
    c.wait("Start installation")
    for key, title in (("ret", "Language and time"), ("f10", "System preferences"),
                       ("f10", "Software and Nith profile")):
        keys(c, key)
        c.wait(title)
    page = " ".join(c.wait("which").split())
    require(all(p + " [+]" in page for p in TOOLS), "incomplete preset in the installer")
    c.snapshot("all")
    # Change the last bit, go back and verify the user edit is preserved.
    keys(c, "end up spc")
    selected(c, False)
    keys(c, "esc")
    c.wait("System preferences")
    keys(c, "f10")
    c.wait("Software and Nith profile")
    selected(c, False)
    keys(c, "end up spc")
    selected(c, True)
    keys(c, "f10")
    c.wait("Choose a disk")
    c.wait("/dev/vda")
    c.line("vda")
    plan = " ".join(credentials(c, password, phrase).split())
    require("hello, ripgrep, " + ", ".join(TOOLS) in plan, "review did not expose the entire profile")
    c.snapshot("plan")
    c.line("install vda")
    c.wait("Installation complete", timeout=350 if args.tcg else 110)
    shutdown(c)
    print("PASS all eight preset choices, highest bit edited, retained and restored, exact plan")


def transfer(c, check, work, expected):
    states(check, BASE, BASE | {"fd", "jq"})
    require("Draft updated" in check("nixith add file fzf hyperfine micro tree which", None),
            "could not select all optional programs")
    check("echo '# private note' >>profile.nith")
    check("busybox sed -i s/86400/86399/ profile.nith")
    states(check, BASE, CHOICES)
    require({"stop worker", "start worker"} <= set(check("nixith plan", None).splitlines()),
            "missing private service edit")
    check("nixith system save --draft old", exported("old", "fd,jq,tree"))
    check("nixith system save --draft --all transfer", exported("transfer", ALL))
    check("nixith system plan --installed transfer/next.nith", "~ personal  fd,jq -> " + ALL + "\n" + NOTICE)
    c.snapshot("export")
    check("busybox cp profile.nith full")
    check("s='nixith system packages'")
    check("p=transfer/next.nith")
    reason = check("$s --stage $p 2>&1 >/dev/null", None)
    require("Add --all before FILE" in reason, "a partial edit silently ignored the extended manifest")
    check("busybox cmp full profile.nith && echo kept", "kept")
    check("busybox sed 's/personal = .*/personal = []/' $p >transfer/none.nith")
    check("e=transfer/none.nith")
    require("Updated ~/profile.nith only" in check("$s --stage $e", None), "legacy edit failed")
    states(check, BASE, CHOICES - OLD)
    require("Updated ~/profile.nith only" in check("$s --stage --all $e", None), "full edit failed")
    states(check, BASE, BASE)
    check("busybox cp profile.nith empty")
    plan = check("$s --draft --all $p", None)
    require(plan.startswith("Draft extras  " + ALL + "\n") and plan.endswith(NOTICE)
            and all("  + " + name in plan.splitlines() for name in TOOLS), "partial preview")
    check("busybox cmp empty profile.nith && echo preview", "preview")
    c.snapshot("preview")
    changed = check("$s --stage --all $p", None)
    require(changed.splitlines()[:-2] == plan.splitlines()[:-1] and "Updated ~/profile.nith only" in changed,
            "staged result differs from the preview")
    require("Draft unchanged." in check("$s --stage --all $p", None), "second edit was not a no-op")
    check("busybox grep -c 'private note' profile.nith", "1")
    check("busybox grep -c 86399 profile.nith", "1")
    states(check, BASE, CHOICES)
    require("generation 1 verified" in check("nit verify", None), "unexpected activation during export")
    received = capture(lambda cmd: check(cmd, None), expected)
    workstation_system.write_project(work / "project", received)
    print("PASS legacy scope and all eight choices, exact preview and stage, no activation, public export")


def restored(c, check, expected):
    states(check, BASE, CHOICES)
    check("busybox cmp profile.nith " + PROFILE + " && echo clean", "clean")
    check("nixith system save --installed transfer", saved("transfer"))
    check("nixith system plan --installed transfer/next.nith", "No changes to the installed configuration.\n" + NOTICE)
    capture(lambda cmd: check(cmd, None), expected)
    require("Package generation 2" in check("nixith apply", None), "could not activate all ten programs")
    states(check, CHOICES, CHOICES)
    require("generation 2 verified" in check("nit verify", None), "unverified transfer")
    for name in ("fd", "file", "fzf", "hyperfine", "jq", "micro", "rg", "tree", "which", "hello"):
        check(f"command -v {name} >/dev/null && echo present", "present")
    check("nixith packages --list", None)
    c.snapshot("active")
    print("PASS stock service, exact re-export, confirmed activation, ten programs")


def run(work, args):
    mode = os.environ.get("NIXITH_CATALOG", "export")
    require(mode in ("export", "rebuilt"), "unknown catalog test")
    rebuild = mode == "rebuilt"
    expected = reference()
    with ExitStack() as stack:
        machine = Workstation(work, args, stack, setup=install_full if rebuild else setup)
        for boot in ((1, 2) if rebuild else (1,)):
            with machine.guest(desktop=True) as c:
                if boot == 1:
                    plan = c.wait("Type view, apply or Enter to keep a draft", timeout=130 if args.tcg else 55)
                    if rebuild:
                        require(all("+ " + name in plan for name in TOOLS), "incomplete first-login proposal")
                        c.snapshot("proposal")
                    c.line("")
                    c.wait("Draft kept.")
                c.wait(PROMPT + " nixith>", timeout=120 if args.tcg else 55)

                def check(cmd, expected=""):
                    text = command(c, cmd).removesuffix(PROMPT).rstrip()
                    if expected is not None:
                        require(text == expected, f"{cmd}: {text!r}, expected {expected!r}")
                    return text

                check("uname -r", "7.4.0")
                check("cat /proc/1/comm", "ninit")
                check("id -u", "1000")
                check("doas-rs audit-self", audit())
                if not rebuild:
                    transfer(c, check, work, expected)
                elif boot == 1:
                    restored(c, check, expected)
                else:
                    states(check, CHOICES, CHOICES)
                    require("Package generation 1" in check("nixith rollback", None), "rollback failed")
                    states(check, BASE, CHOICES)
                    require("generation 1 verified" in check("nit verify", None), "unverified rollback")
                    c.snapshot("rollback")
                    print("PASS ten programs across reboot, rollback to two, all draft choices kept")


if __name__ == "__main__":
    entry(__doc__, run)
