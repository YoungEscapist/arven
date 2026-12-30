#!/usr/bin/env python3
"""Review, decline, apply and roll back report.nith on a private LUKS2 workstation."""
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import tempfile
from unittest.mock import patch

from vm_console_install import Console, command, entry, font, require, shutdown
from vm_diagnostic import ROOT, qmp_process, vm
from vm_workstation import install
from vm_workstation_desktop import panel, wait_frame
from vm_workstation_saved import checksum
import console_iso as iso
import workstation


def run(work, args):
    source = ROOT / "configs/user/report.nith"
    iso.verify_kit(args.directory, iso.WORKSTATION)
    meta = json.loads((args.directory / "BUILD.json").read_bytes())["workstation"]
    require(meta.get("first_profile") == {"activation": "review", "bytes": source.stat().st_size,
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}, "build with FIRST_PROFILE=configs/user/report.nith")
    glyphs = font(work, args.font)
    password, phrase = secrets.token_hex(7), secrets.token_hex(10)
    calls = []

    def drive(cmd, fds, check):
        if check:
            raise AssertionError("unexpected boot during verification")
        step = len(calls)
        calls.append(step)
        cmd[cmd.index("-display") + 1] = "none"
        require(cmd[cmd.index("-nic") + 1] == "none", "this test stays offline")
        with qmp_process(work, cmd, fds) as (proc, monitor):
            c = Console(proc, monitor, glyphs, work)
            if step == 0:
                install(c, args, password, phrase)
                return
            c.wait("Disk passphrase (Enter to power off)", timeout=160 if args.tcg else 55)
            if step == 1:
                # The launcher has committed the installation. The VM only
                # sees an anonymous RAM disk. Keep a second copy for 'apply'.
                clone.parent.mkdir(mode=0o700)
                shutil.copyfile(draft, clone)
                clone.chmod(0o600)
            c.line(phrase)
            c.wait("Password:", timeout=160 if args.tcg else 50)
            c.line(password)
            if step in (1, 2):
                review = c.wait("Type view, apply or Enter to keep a draft", timeout=60)
                require("+ jq" in review and "start report" in review, "missing first plan")
                c.line("view")
                c.wait("pkg:jq/jq")
                c.snapshot("review" if step == 1 else "activate")
                if step == 1:
                    c.line("")
                    require("Draft kept." in c.wait("nixith>"), "skipped activation")
                else:
                    c.line("apply")
                    wait_frame(c, "after-apply", panel, timeout=70)
                    monitor.key("f12")
                    c.wait("Returned to the console.", timeout=30)
                    c.wait("nixith>")
            else:
                require("First login" not in c.wait("nixith>"), "first review repeated")
            if "kernshuffle" in meta:
                expected = "KernShuffle 7.4.0 " + meta["kernshuffle"]["kernel"][:16]
                require(command(c, "kernshuffle status") == expected, "profile booted on a different kernel")
            if "coreutils" in meta:
                require(command(c, "cat --version") == "cat (uutils coreutils) 0.13.0", "profile lost Rust tools")
            require(command(c, "busybox stat -c '%u %a' profile.nith") == "1000 600", "draft mode")
            if step in (1, 4):
                require(command(c, "busybox cmp profile.nith /etc/nixith/first-profile.nith && echo ok") == "ok",
                        "draft bytes changed")
                require("generation 1 verified" in command(c, "nit verify"), "skipped profile activated")
                require(command(c, "test ! -f report.log && echo ok") == "ok", "service ran without consent")
                require("+ jq" in command(c, "nixith plan"), "draft was not kept")
                print("PASS draft retained without jq or report service activation", flush=True)
            elif step == 2:
                require(command(c, "cat report.log") == "42", "report did not start")
                require("generation 2 verified" in command(c, "nit verify"), "activation failed")
                print("PASS explicit activation, report = 42, IWC after review", flush=True)
            elif step == 3:
                require(command(c, "cat report.log") == "42\n42", "service restart")
                require("Package generation 1" in command(c, "nixith rollback"), "package rollback")
                require("generation 1 verified" in command(c, "nit verify"), "rollback verification")
                c.snapshot("rolled-back")
                print("PASS one run per boot, generation rollback after unlock", flush=True)
            else:
                raise AssertionError("unexpected boot")
            c.line("off")
            c.wait("LUKS2 data closed.", timeout=40)
            shutdown(c)

    with tempfile.TemporaryDirectory(prefix="nx-first-", dir="/dev/shm") as folder:
        build = Path(folder)
        fw = build / "uefi-user"
        fw.mkdir()
        for name in vm.FIRMWARE:
            shutil.copyfile(args.firmware / name, fw / name)
        shutil.copytree(ROOT / "build/workstation-7.4", build / "workstation-7.4", copy_function=shutil.copyfile)
        state = build / "workstation/console-vms"
        draft, clone = state / "draft/disk.nx", state / "active/disk.nx"

        def launch(name, *, desktop=False, kit=args.directory, check=False):
            return workstation.launch(build, name=name, check=check, tcg=args.tcg,
                                      desktop=desktop, network=False, kit=kit)

        with patch.object(iso, "run_command", side_effect=drive):
            require(launch("draft") == 0 and len(calls) == 2, "first install")
            before = checksum(clone)
            try:
                launch("active", kit=None)
            except ValueError as exc:
                require("original installer build" in str(exc), "unexpected snapshot rejection")
            else:
                raise AssertionError("wrong kit accepted")
            require(checksum(clone) == before and len(calls) == 2, "wrong kit modified the VM")
            print("PASS original kit required, snapshot untouched", flush=True)
            require(launch("active", desktop=True) == 0, "activation")
            require(launch("active") == 0, "rollback")
            require(launch("draft") == 0, "reopen draft")
            require(launch("active", check=True) == 0 and len(calls) == 5, "unexpected launch count")


if __name__ == "__main__":
    entry(__doc__, run)
