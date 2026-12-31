#!/usr/bin/env python3
"""Build the Nith inspector, selector and two disposable Linux 7.4.0 authentication menus."""
import argparse
import io
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

import access_console as app
import access_project
from access_console import check
import image
import make_access_select
from make_demo import write
import personal

ROOT = Path(__file__).resolve().parents[1]
SESSION = ROOT / "boot/access-lab"
sys.path.insert(1, str(ROOT / "tests"))
import vm_access_pam as pam  # noqa: E402
from vm_access_timing import BUSYBOX  # noqa: E402


def inspect(root, doas, source):
    bins = {"busybox", "check-access", "console-local", "access-menu", "final", "ninit", "ninitctl",
            "false", "true", "sh"}
    bins.update(("verdict-probe", "doas-rs-test") if doas else ("sudo",))
    check({p.name for p in (root / "bin").iterdir()} == bins, "unexpected access lab programs")
    check({p.name for p in (root / "libexec/nixith").iterdir()} == {"identity"}, "unexpected action")
    policies = {"services", "console-input", "allow.nith"}
    if doas:
        policies.update(("access.plan", "deny.nith"))
    check({p.name for p in (root / "etc/nixith").iterdir()} == policies, "unexpected access lab policies")
    check({p.name for p in (root / "etc/pam.d").iterdir()} == {"other", "nx-doas" if doas else "sudo"},
          "unexpected PAM provider")
    for folder in ("root", "run", "home/demo", "tmp"):
        check(not any((root / folder).iterdir()), "unexpected data in the diskless guest")
    check((root / "etc/sudoers-rs").exists() != doas and (root / "lib/auth/pam_unix.so").exists() != doas,
          "incorrect provider")
    paired_library = root / os.fsdecode(app.access_details.PAIRED_LIBRARY)
    check(os.path.lexists(paired_library) == doas, "incorrect paired policy library placement")
    for name in ("etc/shadow", "state", "etc/sudoers", "libexec/nixith/unix_chkpwd"):
        check(not os.path.lexists(root / name), "unexpected system state in the lab")
    links = {"bin/false": "busybox", "bin/true": "busybox", "bin/sh": "busybox",
             "bin/ninitctl": "ninit", "var/run": "/run"}
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        check(not mode & 0o6000, "set-ID file in guest image")
        if stat.S_ISLNK(mode):
            check(links.pop(path.relative_to(root).as_posix(), None) == os.readlink(path), "unexpected link")
    check(not links, "required guest link missing")
    check((root / "bin/check-access").read_bytes() == (SESSION / "control").read_bytes(), "wrong controller")
    graph = root / "etc/nixith/services/plan"
    check((b"nx-verifier\0" in graph.read_bytes()) == doas, "incorrect verifier selection")
    expected = access_project.SERVICE_PLAN if doas else access_project.CONTROLLER_PLAN
    check(image.sha(graph) == expected, "incorrect diagnostic service graph")
    for name in (("allow.nith", "deny.nith") if doas else ("allow.nith",)):
        check((root / "etc/nixith" / name).read_bytes() == (source / name).read_bytes(),
              "wrong Nith document")
    if doas:
        verifier = (root / "bin/verdict-probe").read_bytes()
        check(b"NX-SERVICE ready pid=" in verifier, "missing managed verifier")
        check(app.access_details.PAIRED_READY in verifier, "missing Rust and Rattle verifier")
        check(paired_library.is_file(), "missing regular paired policy library")
        for program in (verifier, (root / "bin/console-local").read_bytes(),
                        (root / "libexec/nixith/identity").read_bytes()):
            check(not any(marker in program for marker in (
                b"/run/nx-keep-client", b"/run/nx-wait-verdict", b"NX-UNIT waiting ",
                b"/run/nx-action/hold-start", b"/run/nx-action/omit", b"NX-IDENTITY-ENTERED",
                b"NX-IDENTITY-HELD", b"NX-IDENTITY-OMIT", b"NX-PAM checkpoint")),
                "unexpected interruption fixture")


def guest(work, args, provider, menu):
    work.mkdir(mode=0o700)
    doas = provider == "doas-rs"
    policy = pam.SERVICE_POLICY if doas else access_project.SUDO_POLICY
    options = argparse.Namespace(**vars(args), doas=doas, local=doas, console=True, doas_action=doas,
                                 doas_service=doas, sudo_session=not doas, sudo_validate=False, policy=policy)
    root = pam.prepare_tree(work, options, menu=True)
    # The menu replaces the automated boot script. No scripted interruptions,
    # presets, copied accounts or unrestricted interactive shell.
    shutil.copyfile(SESSION / "control", root / "bin/check-access")
    image.trusted_program(root, menu, "bin/access-menu", runtime="menu")
    if doas:
        (root / "bin/doas-rs").unlink()
        (root / "etc/nixith/ask").unlink()
    else:
        (root / "bin/run-user").unlink()
    for dest in (("allow.nith", "deny.nith") if doas else ("allow.nith",)):
        target = root / "etc/nixith" / dest
        shutil.copyfile(work / "lab-project" / dest, target)
        target.chmod(0o444)
    inspect(root, doas, work / "lab-project")
    output = work / (provider + ".cpio")
    image.cpio(root, output)
    return output


def pack(work, entries, candidate):
    for name in app.SCRIPTS:
        entries[name] = ROOT / "tools" / ("access_console.py" if name == "__main__.py" else name)
    check(entries.keys() == app.LIMITS.keys(), "incomplete lab")
    index = work / app.INDEX
    index.write_bytes(app.manifest({name: image.sha(path) for name, path in entries.items()}))
    with candidate.open("xb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(stream, "w") as archive:
            write(archive, app.INDEX, index)
            for name, path in sorted(entries.items()):
                write(archive, name, path)
        stream.flush()
        os.fsync(stream.fileno())
    candidate.chmod(0o500)
    sp.run([sys.executable, "-I", candidate, "--check"], cwd=work, check=True, timeout=90)


BASE_R3 = "416d35075276bf59d55476a59f4f8e95e1eb06b83a0aaf99ea737b54cc266f75"
BASE_R4 = "4abd50cd7a51a4fffa5999ad2751bb489944d83a90c2bd25c6d01dae16339386"
BASE_R5 = "967ee5f950160c11474d9463f9594e502690837256d760689b4b7b011f7804d7"
BASE_R6 = "9809c260b370d51b45b9906ad728d9695fa7cb65968aeb274a4a0e34487746de"
BASE_R7 = "9c40400a85360a331b4565de53745f569d201c5e968208b78db2c85af8ec8b7d"
BASE_R8 = "01f5ad9319f67a7e2f32ceee9c8ddf763c9cd41ac30d465ce8cd873b9b866b1f"


def reuse(work, base, kernel):
    """Use only the unchanged guests from pinned archives. Always refresh the inspector."""
    check(stat.S_ISREG(base.lstat().st_mode), "expected an Access Lab r3 through r8 file")
    with base.open("rb") as stream:
        raw = stream.read((32 << 20) + 1)
    digest = app.access_details.sha(raw)
    check(digest in (BASE_R3, BASE_R4, BASE_R5, BASE_R6, BASE_R7, BASE_R8),
          "expected a reviewed Access Lab r3 through r8 archive")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        check(image.sha(kernel) == app.access_details.sha(archive.read("bzImage")), "base kernel mismatch")
        output = work / "sudo-rs.cpio"
        output.write_bytes(archive.read(output.name))
        app.access_details.inspect(output, "sudo-rs")
        yield output
        if digest in (BASE_R4, BASE_R5, BASE_R6, BASE_R7, BASE_R8):
            output = work / app.choice.IMAGE
            output.write_bytes(archive.read(output.name))
            app.choice.inspect(output)
            yield output
        if digest in (BASE_R7, BASE_R8):
            output = work / "doas-rs.cpio"
            output.write_bytes(archive.read(output.name))
            app.access_details.inspect(output, "doas-rs")
            yield output


def build(args):
    check(image.sha(args.busybox) == BUSYBOX, "wrong BusyBox")
    check(app.vm.kernel_version(args.kernel) == "7.4.0", "Linux 7.4.0 required")
    output = args.output.absolute()
    check(not os.path.lexists(output), "choose a new output file")
    with tempfile.TemporaryDirectory(prefix=".access-lab-", dir=output.parent) as tmp:
        work = Path(tmp)
        entries = {"bzImage": args.kernel.resolve(strict=True)}
        for archive in reuse(work, args.base, entries["bzImage"]) if args.base else ():
            entries[archive.name] = archive
            print(archive.name, archive.stat().st_size, "bytes", flush=True)
        menu = work / "menu"
        missing = [provider for provider in app.PROVIDERS if provider + ".cpio" not in entries]
        if missing:
            image.run(os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
                      "-C", "strip=symbols", SESSION / "menu.rs", "-o", menu)
            for provider in missing:
                archive = guest(work / provider, args, provider, menu)
                entries[archive.name] = archive
                print(archive.name, archive.stat().st_size, "bytes", flush=True)
        if app.choice.IMAGE not in entries:
            entries[app.choice.IMAGE] = make_access_select.build(work, args)
        entries[app.review.IMAGE] = make_access_select.build_review(work, args)
        candidate = work / "access.pyz"
        pack(work, entries, candidate)
        personal.publish(candidate, output)
    print(image.sha(output), output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=pam.access_policy.ORACLE)
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--kernel", type=Path, default=image.kernel)
    parser.add_argument("--reviewer", type=Path, default=ROOT / "build/access-review-guest")
    parser.add_argument("--base", type=Path, help="reuse verified provider and selection guests from r3 through r8")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid() or not args.busybox:
        parser.error("use an ordinary build account with BUSYBOX set")
    os.umask(0o022)
    try:
        build(args)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"access lab: {error}")
