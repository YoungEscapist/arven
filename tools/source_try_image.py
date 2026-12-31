"""Assemble the shared Source Lab console, isolated Nith check and paired builder."""
from contextlib import contextmanager
import io
from pathlib import Path
import shutil
import stat
import zipfile

import image
from nixith_newc import records
import source_builder as builder
import source_kit
import source_try as trial
from source_build_common import require

BOOT = Path(__file__).resolve().parents[1] / "boot"
R4 = "5cda9bdbb66437905919512e332abcc22c441e52e331ebb759a6ee98a94c71c1"
R3 = "83a23f28cee30d02b0863bc33f4fabda2003ba1540ba7d073c774a71c0516b1d"
R1 = "006196b55a9be2a00304295700b22ec55abc5eca3a4a178a03140f1a934dfaba"


@contextmanager
def reviewed(path, digest, limit=80 << 20):
    source = path.resolve(strict=True)
    require(source.is_file(), "expected an existing source archive")
    with source.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(builder.sha(raw) == digest, "unexpected source archive version")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        yield archive


def console_script(raw, script):
    """Update only the UID 1000 console in one deterministic r3 newc archive."""
    cursor = 0
    position = None
    for name, mode, start, end in records(raw, 0):
        if name is None:
            require(end == len(raw), "unexpected extra layer")
            break
        if name == b"bin/source-console":
            require(position is None and mode == stat.S_IFREG | 0o755, "unexpected r3 console")
            position = cursor, start, (end + 3) & ~3
        cursor = (end + 3) & ~3
    require(position is not None, "r3 console missing")
    header, start, after = position
    # Size is field 6 after the magic. Include exactly one TRAILER!!!, then
    # recompute newc padding in case the new script crossed a block boundary.
    trailer = (cursor + 110 + len(b"TRAILER!!!\0") + 3) & ~3
    out = bytearray(raw[:start])
    out[header + 54:header + 62] = b"%08x" % len(script)
    out.extend(script)
    out.extend(bytes(-len(out) % 4))
    out.extend(memoryview(raw)[after:trailer])
    out.extend(bytes(-len(out) % 512))
    require(list(records(out, 0))[-1] == (None, 0, len(out), len(out)), "misaligned console")
    return out


def reuse_complete(work, base):
    """Reuse the reviewed r4 guests, signed inputs and recipes, byte for byte."""
    entries = {}
    with reviewed(base, R4, limit=96 << 20) as archive:
        for index, name in enumerate(sorted(archive.namelist())):
            if name.endswith(".py") or name == "source-lab.json":
                continue
            target = work / f"r4-{index}"
            target.write_bytes(archive.read(name))
            entries[name] = target
    return entries


def reuse(work, base):
    entries = {}
    with reviewed(base, R3) as archive:
        for index, name in enumerate(sorted(archive.namelist())):
            if name.endswith(".py") or name == "source-lab.json":
                continue
            data = archive.read(name)
            if name.endswith(".cpio"):
                tty = b"/dev/ttyAMA0" if name.startswith(builder.arm.TARGET + "/") else b"/dev/ttyS0"
                new = (BOOT / "source-lab/source-console").read_bytes().replace(b"/dev/ttyS0", tty)
                data = console_script(data, new)
            target = work / f"r3-{index}"
            target.write_bytes(data)
            entries[name] = target
    return entries


def templates(work, nith):
    root = work / "choices"
    for choice in source_kit.choices():
        kind = "variant" if choice.variant else "component"
        dest = root / choice.system / kind
        dest.mkdir(exist_ok=True, parents=True)
        request = work / "request.nith"
        request.write_bytes(choice.document)
        name = "on" if choice.enabled else "off"
        prefix = f"nith-source-options-1\t{choice.package}\t{choice.system}\t{choice.system}\t"
        expected = prefix + f"1\nflag\t{choice.flag}\t{int(choice.enabled)}\n"
        require(image.run(nith, "source-options", request) == expected, "different Nith option schema")
        (dest / name).write_text(expected, encoding="ascii")
        if not choice.enabled:
            (dest / "default").write_text(prefix + "0\n", encoding="ascii")
    return root


def selector(work, entries, system, templates, plan):
    """Derive a compiler-only guest without running cross binaries on the host."""
    root = work / ("selector-" + system)
    for name in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "kit"):
        (root / name).mkdir(parents=True)
    arm = system == builder.arm.TARGET
    lib = "lib/nixith/" if arm else "lib/lab/"
    loader = "ld-linux-aarch64.so.1" if arm else "ld-linux-x86-64.so.2"
    required = {b"bin/nith", b"bin/ninit", b"bin/busybox", b"bin/machine", b"bin/final",
                b"etc/nixith/platform", b"etc/passwd", b"etc/group"}
    required.update((lib + name).encode("ascii") for name in (loader, "libc.so.6", "libgcc_s.so.1"))
    data = entries[system + "/variant.cpio"].read_bytes()
    for name, mode, start, end in records(data, 0):
        if name not in required:
            continue
        required.remove(name)
        require(stat.S_ISREG(mode) and not mode & 0o6022 and end > start, "invalid compiler member")
        target = root / name.decode("ascii")
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(data[start:end])
        target.chmod(0o644 if name.startswith(b"etc/") else 0o755)
    require(not required, "missing runtime for source options: " + repr(sorted(required)))
    (root / "bin/sh").symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    for name, dest in (("init", "init"), ("review", "bin/review")):
        shutil.copyfile(BOOT / "source-select" / name, root / dest)
        (root / dest).chmod(0o755)
    shutil.copytree(templates, root / "choices")
    shutil.copytree(plan, root / "etc/nixith/services")
    require((root / "etc/nixith/platform").read_text().strip() == system, "wrong selector architecture")
    output = work / (system + "-options.cpio")
    image.cpio(root, output)
    return output


def add(work, entries, args):
    with reviewed(args.builder, R1) as archive:
        files, _ = builder.validate(archive)
        for index, name in enumerate(sorted([*files, builder.INDEX])):
            if name in builder.SCRIPTS:
                continue
            if name in entries:
                require(image.sha(entries[name]) == files[name], "builder and console use different kernels")
                continue
            target = work / f"builder-{index}"
            target.write_bytes(archive.read(name))
            entries[name] = target
    choices = templates(work, args.nith)
    plan = work / "review"
    image.run(args.nith, "compile", BOOT / "nith-review.nith", plan)
    image.run(args.ninit, "--check", plan)
    for system in builder.SYSTEMS:
        entries[system + "/options.cpio"] = selector(work, entries, system, choices, plan)
    require(set(trial.LIMITS).issubset(entries), "incomplete trial assets")
