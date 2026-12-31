#!/usr/bin/env python3
"""Build a portable, diskless two-platform Source Lab from verified local NARs."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import zipfile

import arm64_runtime as arm
import image
import personal
import source_console as console
import source_console_results as results
import source_builder
import source_kit
import source_try_image
from make_demo import write

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / "boot/source-lab"
sys.path.insert(1, str(ROOT / "tests"))
import vm_source_transfer as transfer  # noqa: E402
from source_case import require  # noqa: E402


def script(path, body):
    path.write_bytes(body)
    path.chmod(0o755)


def guest_tree(root, args, kind):
    """Replace the automated profile suite with a normal UID 1000 console."""
    meta, programs = root / "etc/nit", root / "bin"
    require(not any((root / "home/demo").iterdir()), "unexpected home data")
    (programs / "profile-check").unlink()
    for name in ("mixed-check", "transfer-check", kind + "-check", "binary.nith"):
        (meta / name).unlink()
    if kind == "variant":
        for name in ("base.out", "c.out", "hex.out", "mixed.nith"):
            (meta / name).unlink()
        for source, dest in (("hex", "off"), ("c", "on")):
            shutil.copyfile(meta / (source + ".options.nith"), meta / (dest + ".nith"))
    else:
        text = (meta / "header-options.nith").read_bytes()
        (meta / "off.nith").write_bytes(text.replace(b"header = true", b"header = false"))
        (meta / "on.nith").write_bytes(text)
        shutil.copyfile(meta / "mixed.nith", meta / "profile.nith")
    # An interactive session can last longer than the scripted 180 s lab.
    for path in meta.glob("*.nith"):
        data = path.read_bytes()
        if b"service worker " in data:
            old = b'["/bin/busybox", "sleep", "180"]'
            require(data.count(old) == 1, "unexpected worker template")
            path.write_bytes(data.replace(old, b'["/bin/busybox", "sleep", "86400"]'))
    choices = meta / "choices"
    choices.mkdir()
    for key, name in zip(transfer.KEYS, console.SELECTIONS, strict=True):
        data = transfer.reference(meta, args.system, kind, key)
        require(0 < len(data) <= console.MAX_CHOICE, "invalid reference choice")
        (choices / name).write_bytes(data)
        (choices / name).chmod(0o444)
    tty = b"/dev/ttyAMA0" if args.system == arm.TARGET else b"/dev/ttyS0"
    for name in ("source-console", "source-interactive", "source-session", "seed-image"):
        script(programs / name, (BOOT / name).read_bytes().replace(b"/dev/ttyS0", tty))
    for name in ("off", "end-session"):
        script(programs / name, (ROOT / "boot/user" / name).read_bytes())
    # No pre-existing user state. The single-purpose logout FIFO is the
    # only door to the privileged shutdown service.
    init = (root / "init").read_bytes()
    marker = b"echo 'NIT-PROFILE Linux 7.4.0'\n"
    require(init.count(marker) == 1, "unexpected init template")
    start = (b"test -c " + tty + b" || fail\n"
             b"busybox mkfifo -m 0200 /run/logout\n"
             b"busybox chmod 0600 " + tty + b"\n"
             b"busybox chown 1000:1000 /run/logout " + tty + b"\n"
             b"echo 'NixithOS Next  /  Verifying the local source and binary inputs...'\n")
    script(root / "init", init.replace(marker, start))
    bind = programs / "bind-image"
    script(bind, bind.read_bytes().replace(b"NIT-PROFILE verified guest store mounted read-only",
                                           b"Source Lab  /  Verified store mounted read-only"))
    (root / "etc/os-release").write_text('NAME="NixithOS Next"\nID=nixith\nVERSION_ID=source-r3\n')
    services = root / "etc/nixith/services"
    for name in ("dispatch", "plan"):
        (services / name).unlink()
    services.rmdir()
    image.run(args.nith, "compile", BOOT / "services.nith", services)
    image.run(args.ninit, "--check", services)
    for app in ("ninit", "nith", "nit", "nixith"):
        binary = (programs / app).read_bytes()
        require(not any(token in binary for token in (b"NITH_INTERRUPT", b"NIXITH_INTERRUPT",
                    b"NX-VERDICT", b"NX-PAM begin", b"NX-UNIT unavailable")), "test program in guest")
    require(b"--require-build-lock" in (programs / "nixith").read_bytes()
            and b"--print-build-lock" in (programs / "nit").read_bytes()
            and b"export-source" in (programs / "nixith").read_bytes()
            and b"source-options" in (programs / "nith").read_bytes(), "missing source client")
    expected = {"bind-image", "busybox", "cat", "end-session", "false", "final", "id", "machine",
                "ninit", "ninitctl", "nit", "nith", "nixith", "off", "seed-image", "sh", "source-console",
                "source-interactive", "source-session", "svc", "true"}
    require({p.name for p in programs.iterdir()} == expected, "unexpected program in source lab")
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        require(not mode & 0o6000 and not path.name.endswith("-check"), "test or set-ID file in guest")
        if stat.S_ISLNK(mode):
            require(path.parent == programs and os.readlink(path) in ("busybox", "ninit"), "unexpected link")
    return choices


def programs(work, args):
    folder = work / "apps"
    folder.mkdir()
    if args.system == arm.TARGET:
        shutil.copy(args.session / "nit", folder / "nit")
        shutil.copy(args.arm_client / "nith", folder / "nith")
        shutil.copy(args.arm_client / "nixith", folder / "nixith")
    else:
        shutil.copy(args.nith, folder / "nith")
        shutil.copy(args.host_client, folder / "nixith")
    args.session = folder


def detach_results(root, folder, system, kind, entries):
    """Keep package bytes outside the base initrd, even for the built-in choices."""
    for choice in console.SELECTIONS:
        ref = source_kit.Choice(system, kind == "variant", choice == "on")
        meta = root / "etc/nit"
        require(ref.inline == (meta / f"{choice}.nith").read_bytes(),
                "unexpected source options in lab")
        lock = (meta / f"{choice}.build.lock").read_bytes()
        paths = results.paths(lock, kind, choice)
        steps = []
        for line in lock.decode("ascii").splitlines():
            if not line.startswith("node\t"):
                continue
            _, node, out, digest, size = line.split("\t")
            if node not in paths:
                continue
            step = source_builder.Output(node, out, digest, int(size))
            require(step.filename == results.NAMES[node], "mismatched NAR name")
            steps.append(step)
            source = root / "input" / paths[node][0]
            key = results.package(system, node)
            # Each package is present exactly once in the launcher, including
            # xxd shared by the two interactive examples.
            if source.is_file():
                raw = source.read_bytes()
                step.verify(raw)
                if key in entries:
                    require(entries[key].read_bytes() == raw, "different shared result")
                else:
                    target = folder / step.filename
                    target.write_bytes(raw)
                    entries[key] = target
                source.unlink()
            require(key in entries, "missing source output")
            step.verify(entries[key].read_bytes())
        controls = source_builder.controls(steps, {"build.lock": lock, "options.nith": ref.document})
        for name in results.CONTROLS:
            target = folder / f"{kind}-{choice}.{name}"
            target.write_bytes(controls[name])
            entries[f"{system}/{kind}/{choice}.{name}"] = target
    remaining = list((root / "input").glob("*.nar"))
    require(len(remaining) == 1 and remaining[0].stat().st_size > results.MAX,
            "unexpected embedded source outputs")


def payloads(work, args):
    entries = {}
    targets = transfer.platforms(args)
    require(tuple(t.system for t in targets) == console.SYSTEMS, "both architectures are required")
    for target in targets:
        system = target.system
        folder = work / system
        folder.mkdir()
        programs(folder, target)
        kernel = target.kernel or (target.arm_tools / "kernel/Image" if system == arm.TARGET else image.kernel)
        if system == arm.TARGET:
            arm.kernel_check(kernel)
        else:
            require(image.kernel_version(kernel) == "7.4.0", "Linux 7.4.0 required")
        entries[f"{system}/{console.KERNEL[system]}"] = kernel
        for kind in console.EXAMPLES:
            root = transfer.machine(folder / kind, target, kind)
            choices = guest_tree(root, target, kind)
            detach_results(root, folder, system, kind, entries)
            output = folder / (kind + ".cpio")
            image.cpio(root, output)
            entries[f"{system}/{kind}.cpio"] = output
            for name in console.SELECTIONS:
                entries[f"{system}/{kind}/{name}.nxsrc"] = choices / name
                entries[f"{system}/{kind}/{name}.lock"] = root / "etc/nit" / f"{name}.build.lock"
            print("Source Lab", system, kind, output.stat().st_size, "bytes", flush=True)
    return entries


def pack(entries, work, candidate):
    for name in console.SCRIPTS:
        entries[name] = ROOT / "tools" / ("source_console.py" if name == "__main__.py" else name)
    require(entries.keys() == console.LIMITS.keys(), "incomplete source lab")
    index = work / console.INDEX
    index.write_bytes(console.manifest({name: image.sha(path) for name, path in entries.items()}))
    with candidate.open("xb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(stream, "w") as archive:
            write(archive, console.INDEX, index)
            for name, path in sorted(entries.items()):
                write(archive, name, path)
        stream.flush()
        os.fsync(stream.fileno())
    candidate.chmod(0o500)
    with zipfile.ZipFile(candidate) as archive:
        rows, _, _ = console.validate(archive)
        for platform in console.SYSTEMS:
            for example in console.EXAMPLES:
                with ExitStack() as stack:
                    console.load(archive, rows, stack, platform, example)
    sp.run([sys.executable, "-I", candidate, "--check"], cwd=work, check=True, timeout=90)


def build(args):
    output = args.output.absolute()
    require(not os.path.lexists(output), "choose a new output file")
    with tempfile.TemporaryDirectory(prefix=".source-lab-", dir=output.parent) as tmp:
        work = Path(tmp)
        candidate = work / "source.pyz"
        if args.from_r4:
            entries = source_try_image.reuse_complete(work, args.from_r4)
        else:
            entries = source_try_image.reuse(work, args.base) if args.base else payloads(work, args)
            source_try_image.add(work, entries, args)
        pack(entries, work, candidate)
        personal.publish(candidate, output)
    print(image.sha(output), output)


if __name__ == "__main__":
    refresh = any(s.split("=", 1)[0] == "--from-r4" for s in sys.argv[1:])
    if refresh:
        p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
        p.add_argument("--from-r4", type=Path, required=True, help="copy all reviewed r4 guest payloads")
    elif "--base" in sys.argv[1:] or any(s.startswith("--base=") for s in sys.argv[1:]):
        p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
        p.add_argument("--base", type=Path, required=True, help="reuse the reviewed Source Lab r3 payloads")
        p.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
        p.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    else:
        p = transfer.parser()
        p.set_defaults(base=None)
        p.description = __doc__
        for arg in ("host-client", "arm-client"):
            p.add_argument("--" + arg, required=True, type=Path)
    if not refresh:
        p.set_defaults(from_r4=None)
        p.add_argument("--builder", type=Path, required=True, help="Source Builder r1 archive")
    p.add_argument("--output", type=Path, required=True)
    if not os.getuid() or not os.geteuid():
        p.error("use an ordinary build account")
    os.umask(0o022)
    try:
        build(p.parse_args())
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"source lab: {error}")
