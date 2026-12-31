#!/usr/bin/env python3
"""Check startup refusal and live disagreement recovery in disposable Linux 7.4 guests."""
import argparse
import os
from pathlib import Path
import tempfile

import vm_access_pam as pam


EARLY = ("vote", "snapshot", "confirm", "missing")
LATE = ("live-preview", "live-snapshot", "live-vote", "live-confirm", "live-stop")


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="access-paired-") as directory:
        work = Path(directory)
        options = argparse.Namespace(**vars(args), doas_service=True, paired=True, policy=pam.SERVICE_POLICY,
                                     doas=True, doas_action=True, local=True, console=True,
                                     sudo_validate=False, sudo_session=False)
        root = pam.prepare_tree(work, options)
        provider = root / "lib/auth/libnx_policy.so"
        for label in args.case or (*EARLY, *LATE):
            live = label in LATE
            fault = label.removeprefix("live-")
            script = "check-paired-live" if live else "check-paired-fault"
            (root / "bin/check-access").write_text((pam.LAB / script).read_text().replace("@CASE@", fault))
            provider.unlink(missing_ok=True)
            if fault != "missing":
                pam.image.run(os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
                              "--cfg", "access_console_lab", "--cfg", "access_pam_lab", "--cfg", "fault_" + fault,
                              *(["--cfg", "fault_late"] if live else []),
                              "--extern", f"nith_access={pam.ROOT}/build/libnith_access.rlib", "--crate-type=cdylib",
                              "-C", "panic=abort", "-C", "strip=symbols", pam.LAB / "paired_fault.rs", "-o", provider)
                if pam.image.run("patchelf", "--print-rpath", provider).strip():
                    pam.image.run("patchelf", "--remove-rpath", provider)
                provider.chmod(0o755)
            archive = work / (label + ".cpio")
            pam.image.cpio(root, archive)
            serial = pam.ram_lab.launch(work, args.kernel, archive, lab="access", tcg=args.tcg)
            expected = b"PAIRED missing library refused" if fault == "missing" else b"PAIRED mismatch refused"
            if live:
                expected = b"PAIRED live refusal " + fault.encode("ascii")
            trace = [line for line in serial.splitlines() if line.startswith(b"PAIRED ")]
            runs = [line for line in serial.splitlines() if line.startswith(b"NX-IDENTITY-")]
            if (trace != [expected] or serial.splitlines().count(b"NIXITH-SHUTDOWN") != 1
                    or runs != ([b"NX-IDENTITY-ENTERED"] if fault == "stop" else [])
                    or any(tag in serial for tag in (b"NX-RUN ", b"panicked at ", b"$argon2"))):
                raise ValueError(f"{label}: refusal was not confirmed, stages {trace!r}, actions {len(runs)}")
            outcome = "no success or replay, verified restart" if live else "no readiness, listener, PAM or action"
            print(f"PASS {label}, {outcome}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ninit", type=Path, default=pam.ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=pam.ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=pam.access_policy.ORACLE)
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--kernel", type=Path, default=pam.image.kernel)
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--case", action="append", choices=EARLY + LATE)
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid() or not options.busybox or not options.busybox.is_file():
        parser.error("run as a build user and supply a static BUSYBOX")
    os.umask(0o022)
    exercise(options)
