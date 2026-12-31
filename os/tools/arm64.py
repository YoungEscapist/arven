#!/usr/bin/env python3
"""Build a native aarch64-linux Nith project using only prepared, local inputs."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess as sp
import sys
import tempfile

if __package__:
    from . import arm64_runtime as runtime, image
else:
    import arm64_runtime as runtime
    import image


entry = image.source / "configs/arm64/system.nith"
target = runtime.TARGET
libraries = ("ld-linux-aarch64.so.1", "libc.so.6", "libgcc_s.so.1", "libpthread.so.0",
             "libsodium.so.26", "libzstd.so.1", "libm.so.6")


def arm_elf(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 64 <= info.st_size <= 64 << 20:
        raise ValueError(f"expected a regular ARM64 binary: {path}")
    with path.open("rb") as stream:
        elf = stream.read(64)
    if elf[:7] != b"\x7fELF\x02\x01\x01" or struct.unpack_from("<H", elf, 18)[0] != 183:
        raise ValueError(f"expected a little-endian ARM64 ELF: {path}")


def export_kernel(directory):
    """Match the export-specific kernel and its built-in drivers before boot."""
    kernel = directory / "Image"
    config = directory / ".config"
    info = directory / "provenance.json"
    if not all(path.is_file() and not path.is_symlink() for path in (kernel, config, info)):
        raise ValueError(f"prepare {directory} with kernel/arm64.py --export-port")
    metadata = json.loads(info.read_bytes())
    expected = {"arch": "arm64", "release": runtime.VERSION, "kernel": image.sha(kernel),
                "config": image.sha(config), "fragment": image.sha(image.source / "kernel/arm64.config"),
                "export_fragment": image.sha(image.source / "kernel/arm64-export.config")}
    if not isinstance(metadata, dict) or any(metadata.get(k) != v for k, v in expected.items()):
        raise ValueError("the ARM64 export kernel does not match its provenance")
    settings = set(config.read_text().splitlines())
    if not {"CONFIG_VIRTIO_CONSOLE=y", "CONFIG_VIRTIO_MMIO=y", "CONFIG_VIRTIO=y"} <= settings:
        raise ValueError("the ARM64 export kernel needs the built-in virtio console and MMIO transport")
    return kernel


def bootstrap(work, tools, programs, *, live, exporting=False, with_names=False, user=False):
    if user and (live or exporting or with_names):
        raise ValueError("the user session excludes system and export clients")
    boot = work / "boot"
    busybox = tools / "guest/busybox"
    arm_elf(busybox)
    image.early_userspace(boot, busybox, joint=live, exporting=exporting, network=False)
    if exporting:
        # The ARM64 transfer drivers are built into the kernel.
        (boot / "lib/nixith/export-drivers").touch()
    # No ldd or binfmt execution of guest programs on the build host.
    clients = ("nixith",) if live else ()
    for name in ("ninit", "nith", "nit", *clients):
        source = programs / ("nixith-export" if exporting and name == "nixith" else name)
        if with_names and name == "nit":
            candidate = image.source / "build/arm-nit/nit"
            pin = (image.nit / "catalog/names.pin").read_bytes().strip()
            if "NIXITH_ARM_NIT" in os.environ:
                source = Path(os.environ["NIXITH_ARM_NIT"])
            elif candidate.is_file() and pin not in source.read_bytes():
                source = candidate
        arm_elf(source)
        if not source.stat().st_mode & 0o111:
            raise ValueError(f"guest program is not executable: {source}")
        if (image.run("patchelf", "--print-interpreter", source).strip() != "/lib/nixith/ld-linux-aarch64.so.1"
                or image.run("patchelf", "--print-rpath", source).strip() != "/lib/nixith"):
            raise ValueError(f"wrong guest loader or library path: {source}")
        shutil.copy(source, boot / "bin" / name)
    (boot / "bin/ninitctl").symlink_to("ninit")
    for name in libraries:
        source = tools / "lib" / name
        arm_elf(source)
        shutil.copy(source, boot / "lib/nixith" / name)
    # libsodium uses DT_RUNPATH, which overrides the path inherited from nit.
    sodium = boot / "lib/nixith/libsodium.so.26"
    sodium.chmod(0o755)
    image.run("patchelf", "--set-rpath", "/lib/nixith", sodium)
    for folder in ("bin", "lib/nixith"):
        for path in (boot / folder).iterdir():
            if path.name not in (*libraries, "ninit", "nith", "nit", "nixith"):
                continue
            missing = set(image.run("patchelf", "--print-needed", path).splitlines()) - set(libraries)
            if missing:
                raise ValueError(f"missing libraries for {path.name}: {sorted(missing)}")
    if user:
        image.user_console(work, arm=True)
        return
    shell = work / "desktop/bin"
    shell.mkdir(parents=True)
    source = image.source / "boot"
    shutil.copy(source / "interactive", shell / "interactive")
    if exporting:
        with (shell / "interactive").open("a") as out:
            out.write((source / "export-help").read_text())
    body = (source / "console").read_bytes()
    if body.count(b"/dev/ttyS0") != 2:
        raise ValueError("unexpected serial console script")
    (shell / "console").write_bytes(body.replace(b"/dev/ttyS0", b"/dev/ttyAMA0"))
    (shell / "console").chmod(0o755)


def assemble(work, result, tools, programs, *, project=None, saved=False, export_inputs=None,
             declared_only=False, with_names=False, example=None):
    exporting = export_inputs is not None
    if example is not None and (saved or exporting or project is None or example != project.with_name("report.nith")):
        raise ValueError("the editable example requires the adjacent public lab project")
    if declared_only and (not saved or project is None):
        raise ValueError("narrowing packages requires a saved personal generation")
    if with_names and saved:
        raise ValueError("discover requires a temporary offline Nith system")
    if saved and exporting:
        raise ValueError("saved ARM64 generations cannot export projects")
    kernel = export_kernel(tools / "kernel-export") if exporting else tools / "kernel/Image"
    runtime.kernel_check(kernel)
    export = work / "config"
    initial = entry if project is None else project
    image.run(image.nith, "system", initial, export)
    config, commands = image.settings(export)
    if project is not None:
        image.check_personal(initial, export, work=work, target=target, declared_only=declared_only)
    elif config != runtime.SYSTEM:
        raise ValueError("expected the nixith-arm64 ninit console")
    lock = export / "nit.lock"
    image.install(lock, work / "packages", target=target)
    image.include_catalogue(work / "packages", lock, target=target)
    # A saved personal VM contains compiled services, never source text or
    # a sibling project. Only a disposable --config preview opts into editing.
    live = project is None or not saved
    bootstrap(work, tools, programs, live=live, exporting=exporting, with_names=with_names)
    image.service_project(initial, export, work, config, custom=project is not None,
                          target=target, include_project=live, export_inputs=export_inputs)
    if example is not None:
        checked = work / "example"
        image.run(image.nith, "system", example, checked)
        if image.settings(checked)[0] != config:
            raise ValueError("the lab example must preserve system settings")
        image.include_catalogue(work / "example-index", checked / "nit.lock", target=target)
        shutil.copyfile(example, work / "services/etc/nixith/source/report.nith")
    image.check_commands(work, commands)
    # The complete ARM lock defines the offline pool. Optional outputs stay
    # archived until the user applies the example.
    if project is None:
        allowed = work / "available"
        image.run(image.nith, "system", entry.with_name("report.nith"), allowed)
        if image.settings(allowed)[0] != config:
            raise ValueError("the ARM64 demo must preserve system settings")
        pins = work / "packages/etc/nixith/source/catalog.lock"
        if (allowed / "nit.lock").read_bytes() != pins.read_bytes():
            raise ValueError("the ARM64 demo must select the complete signed catalogue")
    optional_bytes = image.offline_medium(work, joint=live, target=target, with_names=with_names)
    image.finish_init(work, live=live, optional_bytes=optional_bytes)
    if not live:
        image.package_guide(work)
    return write_generation(work, result, kernel, lock, config, saved=saved, personal=project is not None)


def write_generation(work, result, kernel, lock, config, *, saved, personal=False, user=False):
    result.mkdir()
    layers = {}
    with (result / "initrd").open("xb") as out:
        for part in image.parts:
            path = work / (part + ".cpio")
            image.cpio(work / part, path)
            if saved:
                layers[part] = image.sha(path)
            with path.open("rb") as stream:
                shutil.copyfileobj(stream, out)
    shutil.copyfile(kernel, result / "Image")
    shutil.copyfile(lock, result / "nit.lock")
    digests = {name: image.sha(result / name) for name in ("Image", "initrd", "nit.lock")}
    meta = dict(format=runtime.FORMAT, kernel=runtime.VERSION, system=config, target=target, sha256=digests)
    if saved:
        meta.update(format=runtime.SAVED, objects=dict(layers, kernel=digests["Image"]))
    if user:
        meta["console_uid"] = 1000
    (result / "generation.json").write_text(json.dumps(meta, sort_keys=True, indent=2) + "\n")
    return runtime.validate(result, personal=personal, saved=saved, user=user)


def build(output, *, config=None, saved=False, export_inputs=None, declared_only=False, with_names=False):
    if os.path.lexists(output):
        raise ValueError(f"choose a new generation directory: {output}")
    tools = Path(os.environ.get("NIXITH_ARM_TOOLS", image.source / "build/arm-toolchain")).absolute()
    default = "arm-programs-export" if export_inputs is not None else "arm-programs"
    # Interactive client updates are opt-in. Saved generations keep their
    # established toolchain until an explicit override is selected.
    if not saved and os.path.lexists(image.source / "build/arm-live"):
        default = "arm-live"
    programs = Path(os.environ.get("NIXITH_ARM_PROGRAMS", image.source / "build" / default)).absolute()
    output.parent.mkdir(exist_ok=True, parents=True)
    mask = os.umask(0o022)
    try:
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            work = Path(tmp).absolute()
            result = work / "generation"
            project = image.personal.snapshot(config, work / "input") if config else None
            meta = assemble(work, result, tools, programs, project=project, saved=saved,
                            export_inputs=export_inputs, declared_only=declared_only, with_names=with_names)
            image.publish(result, output)
            return meta
    finally:
        os.umask(mask)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, metavar="NEW_DIR")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    meta = build(options.output)
    print(f"{options.output}: Linux {meta['kernel']} {meta['target']} initrd {meta['sha256']['initrd']}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        sys.exit(f"arm64: {error}")
