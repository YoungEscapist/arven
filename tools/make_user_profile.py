#!/usr/bin/env python3
"""Build a native optional personal Nith profile on a verified UID 1000 console."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import arm64_runtime as arm
import image
import make_home
import user_pool
import vm_diff
import vm_runtime as x86


def scripts(layer, source, native, old):
    """Reuse the already verified startup sequence, including the architecture-specific tty."""
    boot = source / "boot"
    snippets = boot / "user-profile"
    for name in ("prepare-user", "console", "user-session"):
        original = (boot / "user" / name).read_bytes()
        if native and name in ("console", "prepare-user"):
            original = original.replace(b"/dev/ttyS0", b"/dev/ttyAMA0")
        if old[b"bin/" + name.encode()] != original:
            raise ValueError(f"unexpected user startup script {name}")
    dst = layer / "bin"
    console, marker, _ = old[b"bin/console"].partition(b"echo 'NixithOS Next ")
    guide = image.user_interactive(old[b"bin/interactive"], (boot / "user/interactive").read_bytes())
    interactive, command, _ = guide.partition(b"commands() {")
    if not marker or not command:
        raise ValueError("unrecognised user console")
    for name, prefix, snippet in (("prepare-user", old[b"bin/prepare-user"], "prepare"),
                                  ("console", console, "console"),
                                  ("interactive", interactive, "interactive"),
                                  ("user-session", b"", "session"), ("svc", b"", "svc")):
        path = dst / name
        path.write_bytes(prefix + (snippets / snippet).read_bytes())
        path.chmod(0o644 if name == "interactive" else 0o755)


def templates(work, layer, source, compiler, target, base, old, *, names=user_pool.PROGRAMS):
    """The built-in profile must compile to precisely the unchanged user boot plan."""
    guest = layer / "etc/nixith/user"
    guest.mkdir(parents=True)
    inputs = work / "templates"
    inputs.mkdir()
    shutil.copyfile(layer / "etc/nit/available.lock", inputs / "catalog.lock")
    for name in ("profile.nith", "report.nith"):
        template = source / "configs/user" / name
        if not stat.S_ISREG(template.lstat().st_mode):
            raise ValueError(f"invalid profile template {name}")
        shutil.copyfile(template, inputs / name)
        extra = sorted(set(names).difference(user_pool.PROGRAMS))
        if extra:
            # Add the optional names with the same editor the guest uses.
            # Only committed templates and validated package names enter the archive.
            for action in ("add", "remove"):
                edited = sp.check_output([compiler, "packages", "--user", inputs / name, action, *extra], timeout=30)
                (inputs / name).write_bytes(edited)
        image.run(compiler, "profile", "--system", target, inputs / name, inputs / (name + ".out"))
        shutil.copyfile(inputs / name, guest / name)
    initial = inputs / "profile.nith.out"
    (inputs / "services.nith").write_bytes(old[b"etc/nixith/user/services.nith"])
    image.run(compiler, "compile", inputs / "services.nith", inputs / "boot")
    if (initial / "nit.lock").read_bytes() != (base / "nit.lock").read_bytes() or any(
            (initial / "services" / name).read_bytes() != (inputs / "boot" / name).read_bytes()
            for name in ("plan", "dispatch")):
        raise ValueError("personal defaults do not match the boot profile")


def check_clients(layer):
    """Check for a common compiler interface without executing a foreign binary."""
    programs = layer / "bin"
    client = (programs / "nixith").read_bytes()
    compiler = (programs / "nith").read_bytes()
    if b"missing or non-executable guest program" in client and b"profile [--commands] --system" not in compiler:
        raise ValueError("the personal nixith client needs nith profile --commands, rebuild both clients together")
    if b"nixith why [--draft] NAME" in client and b"why [--compiled] FILE UNIT" not in compiler:
        raise ValueError("the personal nixith client needs nith why, rebuild both clients together")


def service_guide(layer):
    """Offer the service commands only when this client and compiler support them."""
    programs = layer / "bin"
    if b"nixith enable NAME..." not in (programs / "nixith").read_bytes():
        return
    compiler = (programs / "nith").read_bytes()
    if any(flag not in compiler for flag in (b"autostart FILE (enable|disable)", b"ps --socket PATH [NAME]")):
        raise ValueError("the personal nixith client needs nith autostart and ps, rebuild both clients together")
    guide = programs / "interactive"
    text = guide.read_text()
    marker = "Services   svc list"
    if text.count(marker) != 1:
        raise ValueError("unexpected personal service guide")
    guide.write_text(text.replace(marker, "Processes  nixith ps   nixith ps worker   busybox pstree -p 1\n"
                                  "Boot       nixith why NAME   nixith enable NAME   nixith disable NAME\n" + marker))


def discover(layer, candidates):
    """Add the pinned names for offline search, independent of signed package availability."""
    expected = {"nit": ((image.nit / "catalog/names.pin").read_bytes().strip(), b"--exact NAME..."),
                "nixith": (b"nixith request NAME", b"--exact"),
                "nith": (b"add|remove|forget", b"requests --user --roles")}
    for program, markers in expected.items():
        binary = (layer / "bin" / program).read_bytes()
        # Refuse native tools compiled with private absolute source locations.
        trees = (image.ninit, image.nit, Path(__file__).resolve().parents[1])
        if any(os.fsencode(tree.resolve()) + b"/" in binary for tree in trees):
            raise ValueError(f"{program} contains the local source path, rebuild with --remap-path-prefix")
        if any(marker not in binary for marker in markers):
            raise ValueError(f"{program} is missing personal discovery support, use make discover-profile-tools")
    with (layer / "etc/nit/nixpkgs.names").open("xb") as output:
        output.write(candidates)
    guide = layer / "bin/interactive"
    text = guide.read_text()
    marker = "Packages   nit list"
    if text.count(marker) != 1:
        raise ValueError("unexpected personal package guide")
    text = text.replace(marker, "Find       nit discover --limit 5 vim   (Nixpkgs candidate names only)\n"
                        "Requests   nixith request NAME   nixith requests   nixith forget NAME\n" + marker)
    guide.write_text(text + "\necho 'Nixpkgs names    nit discover --limit 5 vim    Local programs    nit available'\n")


def stage(work, base, programs, nit, target, compiler, *, source=None, names=user_pool.PROGRAMS,
          candidates=None):
    if target not in (make_home.X86, arm.TARGET):
        raise ValueError("unsupported user profile architecture")
    if source is None:
        source = image.source
    native = target == arm.TARGET
    info = arm.validate(base, user=True, saved=True) if native else x86.validate(base)
    output, layer, pool = work / "output", work / "layer", work / "pool"
    output.mkdir(mode=0o700)
    layer.mkdir()
    pool.mkdir(mode=0o700)
    additions = user_pool.stage(pool, base, info, layer, target, names=names)
    scripts_to_check = (b"bin/console", b"bin/interactive", b"bin/user-session", b"bin/prepare-user",
                        b"etc/nixith/user/services.nith")
    old = dict.fromkeys(scripts_to_check)
    vm_diff.contents(base, info, collect=old)
    if not all(old.values()):
        raise ValueError("missing user boot files")
    (layer / "bin").mkdir()
    scripts(layer, source, native, old)
    templates(work, layer, source, compiler, target, base, old, names=names)
    for name in ("nith", "nixith", "nit"):
        make_home.program(nit if name == "nit" else programs / name, layer, native, name=name)
    check_clients(layer)
    service_guide(layer)
    if candidates is not None:
        discover(layer, candidates)
    path = output / "profile.cpio"
    image.cpio(layer, path)
    if path.stat().st_size > 64 << 20:
        raise ValueError(f"{target} personal package layer exceeds 64 MiB, select fewer or smaller programs")
    digest = info["sha256"]["initrd"] if native else info["initrd"]
    data = dict(format="nixith-profile-layer-1", target=target, base=digest, layer=image.sha(path),
                kernel=info["objects"]["kernel"])
    (output / "manifest.json").write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    for item in output.iterdir():
        item.chmod(0o400)
    print(f"Verified personal {target} profile with {additions} additional store paths", flush=True)
    return output


def build(args):
    if os.path.lexists(args.output):
        raise ValueError(f"choose a new profile layer directory: {args.output}")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        result = stage(Path(tmp).resolve(), args.base, args.programs, args.nit, args.system, args.compiler)
        image.publish(result, args.output)
    print(f"Prepared {args.system} user profile in {args.output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--system", choices=(make_home.X86, arm.TARGET), required=True)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--programs", type=Path, required=True)
    parser.add_argument("--nit", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, default=image.source / "build/profile-bin/nith")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o022)
    try:
        build(args)
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(f"make-user-profile: {error}")
