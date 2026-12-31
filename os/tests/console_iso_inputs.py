#!/usr/bin/env python3
"""Exercise the CLI and reject damaged ISO media in an isolated copy without QEMU."""
import argparse
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_iso as iso  # noqa: E402


@contextmanager
def rejected(message):
    try:
        yield
    except ValueError as exc:
        if message not in str(exc):
            raise AssertionError(f"expected {message!r}, got {exc!r}") from exc
    else:
        raise AssertionError(f"accepted invalid input, expected {message!r}")


def preview(work, status, message, *args):
    env = dict(PATH="", HOME=str(work), LANG="C.UTF-8", QEMU=str(work / "no-emulator"))
    proc = sp.run([sys.executable, "-B", "./preview", *args], cwd=work, env=env, stdin=sp.DEVNULL,
                  stdout=sp.PIPE, stderr=sp.STDOUT, text=True, timeout=30)
    if proc.returncode != status or message not in proc.stdout or "Traceback" in proc.stdout:
        raise AssertionError(f"unexpected result for {args}, status {proc.returncode}\n{proc.stdout}")


def copy_preview(work, firmware):
    shutil.copyfile(ROOT / "preview", work / "preview")
    (work / "tools").mkdir()
    for module in ("console_iso", "console_runtime", "console_saved", "uefi_runtime", "launcher", "personal"):
        path = ROOT / f"tools/{module}.py"
        shutil.copyfile(path, work / "tools" / path.name)
    fw = work / "build/uefi-user"
    fw.mkdir()
    for name in iso.vm.FIRMWARE:
        shutil.copyfile(firmware / name, fw / name)


def check_cli(work, media, firmware):
    copy_preview(work, firmware)
    preview(work, 0, "UEFI CD · Linux 7.4.0", "installer", "--iso", "--check")
    preview(work, 1, "no installation saved for VM empty", "installer", "--iso", "--vm", "empty", "--check")
    for options in (["--tty"], ["--source"], ["--vm", "new", "--upgrade-from", "old"]):
        preview(work, 2, "--iso requires installer", "installer", "--iso", *options)
    preview(work, 2, "--iso requires installer", "system", "--iso")
    preview(work, 2, "fixed offline UEFI console", "installer", "--iso", "--network")
    preview(work, 2, "--save-config requires", "installer", "--iso", "--save-config", "draft.nith")
    image = media / iso.NAME
    image.chmod(0o666)
    preview(work, 1, "trusted regular UEFI input", "installer", "--iso", "--vm", "empty")
    image.chmod(0o600)
    if (work / "build/console-vms").exists() or (work / "draft.nith").exists():
        raise AssertionError("offline check or invalid options created state")
    print("PASS isolated ISO preview, offline check, CLI conflicts and no side effects")


def check_inputs(media):
    def load():
        with ExitStack() as stack:
            iso.read_image(media, stack)

    iso.verify_kit(media)
    with rejected("new output directory"):
        iso.publish(media, media.parent / "missing")
    extra = media / "extra"
    extra.touch()
    with rejected("missing or extra"):
        iso.verify_kit(media)
    extra.unlink()
    doc = media / "README.ru.md"
    original = doc.read_bytes()
    doc.write_bytes(original + b"\n")
    with rejected("kit checksums"):
        iso.verify_kit(media)
    doc.write_bytes(original)

    image = media / iso.NAME
    held = media.parent / "original.iso"
    image.rename(held)
    image.symlink_to(held)
    with rejected("trusted regular"):
        load()
    image.unlink()
    held.rename(image)
    metadata = media / "BUILD.json"
    initial = metadata.read_bytes()
    for key, value, message in (("role", "diagnostic", "wrong console manifest"),
                                ("version", "0.0.0", "wrong console manifest"),
                                ("terminal", "ttyS0", "serial console medium")):
        data = json.loads(initial)
        data["installer"][key] = value
        metadata.write_text(json.dumps(data))
        with rejected(message):
            load()
    metadata.write_bytes(initial)

    for offset, error in ((512, "GPT layout"), (iso.START + 1, "ISO boot records"),
                          (22 * iso.BLOCK + 32, "ISO boot records"), (iso.vm.OFFSET + 3, "original installer"),
                          (iso.SIZE - 512, "original installer")):
        with image.open("r+b", buffering=0) as stream:
            byte = os.pread(stream.fileno(), 1, offset)
            os.pwrite(stream.fileno(), bytes([byte[0] ^ 1]), offset)
            if offset == 512:
                with rejected("size or digest"):
                    load()
            # Even if the outer digest is recalculated, the optical records
            # and bytes of the original installer must match independently.
            data = json.loads(initial)
            data["sha256"] = iso.checksum(image)
            metadata.write_text(json.dumps(data))
            with rejected(error):
                load()
            os.pwrite(stream.fileno(), byte, offset)
            metadata.write_bytes(initial)
    iso.verify_kit(media)
    print("PASS kit checksums, type, role, Linux version, GPT copies, El Torito, ISO9660 and FAT damage")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--firmware", type=Path, default=ROOT / "build/uefi-user")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o077)
    iso.verify_kit(args.directory)
    with tempfile.TemporaryDirectory(prefix="nx-iso-", dir="/dev/shm") as folder:
        work = Path(folder)
        media = work / "build/console-iso-7.4"
        shutil.copytree(args.directory, media, copy_function=shutil.copyfile)
        check_cli(work, media, args.firmware)
        check_inputs(media)
