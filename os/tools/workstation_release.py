#!/usr/bin/env python3
"""Stage a standalone Workstation tester kit. Never package personal VM state."""
import argparse
from contextlib import ExitStack
import gzip
import hashlib
import io
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import zipfile

from console_kit import duplicate, regular
from console_release import directory
import console_iso as iso
import personal
import uefi_runtime as vm
import workstation_portable as launcher

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
ASSETS = ROOT / "docs/results/workstation-7.4"
MEDIA = (iso.WORKSTATION.name, "BUILD.json", "README.ru.md", "SHA256SUMS")
SCREENS = ("install.png", "unlock.png", "desktop.png", "files.png")
TOP = ("README.ru.md", "run.pyz", "media", "screens", "SHA256SUMS")
DIST = "NixithOS-Next-Workstation-7.4-x86_64"
SHUFFLED = "NixithOS-Next-KernShuffle-7.4-x86_64"
TUI = "NixithOS-Next-TUI-7.4-x86_64"
TUI_SCREENS = ("welcome.png", "region.png", "system.png", "packages.png", "disk.png",
               "access.png", "plan.png", "progress.png", "complete.png", "desktop.png")
ACCESS = "NixithOS-Next-Access-7.4-x86_64"
ACCESS_R2 = "NixithOS-Next-Access-7.4-r2-x86_64"
ACCESS_R3 = "NixithOS-Next-Access-7.4-r3-x86_64"
ACCESS_R4 = "NixithOS-Next-Access-7.4-r4-x86_64"
ACCESS_R5 = "NixithOS-Next-Access-7.4-r5-x86_64"
SYSTEM_R1 = "NixithOS-Next-System-7.4-r1-x86_64"
SYSTEM_R2 = "NixithOS-Next-System-7.4-r2-x86_64"
SYSTEM_TOOLS = "NixithOS-Next-System-7.4-tools-x86_64"
SYSTEM_R3 = "NixithOS-Next-System-7.4-r3-x86_64"
SYSTEM_R4 = "NixithOS-Next-System-7.4-r4-x86_64"
SYSTEM_R5 = "NixithOS-Next-System-7.4-r5-x86_64"
SYSTEM_R6 = "NixithOS-Next-System-7.4-r6-x86_64"
SYSTEM_R7 = "NixithOS-Next-System-7.4-r7-x86_64"
SYSTEM_R8 = "NixithOS-Next-System-7.4-r8-x86_64"
SYSTEM_R9 = "NixithOS-Next-System-7.4-r9-x86_64"
SYSTEM_R10 = "NixithOS-Next-System-7.4-r10-x86_64"
SYSTEM_R11 = "NixithOS-Next-System-7.4-r11-x86_64"
SYSTEM_R12 = "NixithOS-Next-System-7.4-r12-x86_64"
SYSTEM_R13 = "NixithOS-Next-System-7.4-r13-x86_64"
SYSTEM_R14 = "NixithOS-Next-System-7.4-r14-x86_64"
SYSTEM_R15 = "NixithOS-Next-System-7.4-r15-x86_64"
SYSTEM_R16 = "NixithOS-Next-System-7.4-r16-x86_64"
SYSTEM_R17 = "NixithOS-Next-System-7.4-r17-x86_64"
SYSTEM_R18 = "NixithOS-Next-System-7.4-r18-x86_64"
SYSTEM_R19 = "NixithOS-Next-System-7.4-r19-x86_64"
SYSTEM_R20 = "NixithOS-Next-System-7.4-r20-x86_64"
SYSTEM_R21 = "NixithOS-Next-System-7.4-r21-x86_64"
ARVEN = "Arven-Linux-0.1.0-alpha.1-x86_64"
# The published alpha kit includes an older guide and desktop screenshot.
ARVEN_ALPHA1_SUMS = "78f38f1c12047e839a1fe6ce4160cfaa80b48e2d16330fb8582d7759b32e1af8"
DISTRIBUTIONS = {"release": DIST, "kernshuffle": SHUFFLED, "tui": TUI, "access": ACCESS,
                 "access-r2": ACCESS_R2, "access-r3": ACCESS_R3, "access-r4": ACCESS_R4,
                 "access-r5": ACCESS_R5, "system-r1": SYSTEM_R1, "system-r2": SYSTEM_R2,
                 "system-tools": SYSTEM_TOOLS, "system-r3": SYSTEM_R3, "system-r4": SYSTEM_R4,
                 "system-r5": SYSTEM_R5, "system-r6": SYSTEM_R6, "system-r7": SYSTEM_R7,
                 "system-r8": SYSTEM_R8, "system-r9": SYSTEM_R9,
                 "system-r10": SYSTEM_R10, "system-r11": SYSTEM_R11, "system-r12": SYSTEM_R12,
                 "system-r13": SYSTEM_R13, "system-r14": SYSTEM_R14, "system-r15": SYSTEM_R15,
                 "system-r16": SYSTEM_R16, "system-r17": SYSTEM_R17, "system-r18": SYSTEM_R18,
                 "system-r19": SYSTEM_R19, "system-r20": SYSTEM_R20, "system-r21": SYSTEM_R21,
                 "system-arven": ARVEN}
ACCESS_SCREENS = ("policy.png", "commands.png", "desktop.png")
EDITION_SCREENS = {"tui": TUI_SCREENS, "system-r1": ("system.png", "project.png"),
                   "system-r2": ("system.png", "settings.png", "diff.png"),
                   "system-tools": ("settings.png", "saved.png", "files.png", "recovery.png"),
                   "system-r3": ("system.png", "rules.png", "renamed-rules.png", "saved.png"),
                   "system-r4": ("system.png", "rules.png", "renamed-rules.png", "listing.png"),
                   "system-r5": ("system.png", "utilities.png", "providers.png", "renamed.png"),
                   "system-r6": ("system.png", "compare.png", "shell.png", "checks.png"),
                   "system-r7": ("preset.png", "first-login.png", "active.png", "rollback.png"),
                   "system-r8": ("draft.png", "staged.png", "active.png", "rollback.png"),
                   "system-r9": ("audit.png", "export.png", "imported.png", "proposal.png"),
                   "system-r10": ("static-fields.png", "private-diff.png", "imported.png", "shell.png"),
                   "system-r11": ("packages.png", "review.png", "saved.png", "applied.png", "foot.png"),
                   "system-r12": ("all.png", "export.png", "preview.png", "plan.png", "active.png", "rollback.png"),
                   "system-r13": ("tools-preview.png", "tools-copy.png", "terminal-tools.png",
                                  "all.png", "active.png", "rollback.png"),
                   "system-r14": ("installed-compare.png", "provider.png", "rule-changes.png", "rejected.png"),
                   "system-r16": ("doctor-ru.png", "doctor.png", "interrupted.png", "renamed.png", "static.png", "safe.png"),
                   "system-r15": ("listed.png", "denials.png", "listed-maximum.png", "rejected.png"),
                   "system-r17": ("tools-preview.png", "tools-copy.png", "terminal-tools.png", "doctor-ru.png"),
                   "system-r18": ("brush-console.png", "brush-preview.png", "brush-foot.png",
                                  "brush-safe.png", "doctor-ru.png"),
                   "system-r19": ("review.png", "shell.png", "diff.png", "foot.png"),
                   "system-r20": ("inventory-ru.png", "inventory-en.png", "review.png", "shell.png"),
                   "system-r21": ("review.png", "shell.png", "request-provider.png", "request-denials.png"),
                   "system-arven": ("welcome.png", "review.png", "doctor.png"),
                   **{name: ACCESS_SCREENS for name in DISTRIBUTIONS if name.startswith("access")}}


def data(path, limit=65536):
    size = path.lstat().st_size
    if not 0 < size <= limit:
        raise ValueError(f"unexpected file size: {path.name}")
    with regular(path, size) as stream:
        result = stream.read(size + 1)
    if len(result) != size:
        raise ValueError(f"file changed during reading: {path.name}")
    return result


def release(folder):
    sums = data(folder / "media/SHA256SUMS")
    for edition in DISTRIBUTIONS:
        if sums == data(ASSETS / (edition + ".sha256")):
            return edition
    raise ValueError("unreviewed Workstation media")


def pack(edition="release"):
    """Only trusted host sources, the pinned media list and two clean OVMF files."""
    def add(archive, name, raw):
        item = zipfile.ZipInfo(name, (2027, 1, 1, 0, 0, 0))
        item.create_system = 3
        item.external_attr = (stat.S_IFREG | 0o400) << 16
        archive.writestr(item, raw)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", allowZip64=False) as archive:
        for name in launcher.SOURCES:
            source = "workstation_portable.py" if name == "__main__.py" else name
            add(archive, name, data(TOOLS / source))
        add(archive, launcher.SUMS, data(ASSETS / (edition + ".sha256")))
        for name in vm.FIRMWARE:
            add(archive, name, data(ROOT / "build/uefi-user" / name, vm.SIZES[name]))
    with zipfile.ZipFile(buf) as archive:
        launcher.inspect(archive)
    return buf.getvalue()


def ancillary(edition):
    if edition in EDITION_SCREENS:
        guide = data(ASSETS / (edition + ".ru.md"))
        # Keep links browsable in both the checkout and the extracted kit.
        guide = guide.replace(f"]({edition}/".encode(), b"](screens/")
        for source in (b"](../../workstation.ru.md)", b"](../../arven-iso.ru.md)"):
            guide = guide.replace(source, b"](media/README.ru.md)")
        return {"run.pyz": pack(edition), "README.ru.md": guide,
                **{f"screens/{name}": data(ASSETS / edition / name, 1 << 20)
                   for name in EDITION_SCREENS[edition]}}
    readme = data(ASSETS / "portable.ru.md")
    if edition == "kernshuffle":
        text = readme.decode("utf-8").replace("studio", "shuffle")
        title, body = text.split("\n", 1)
        readme = (title + " · KernShuffle\n\n" +
                  data(ASSETS / "kernshuffle.ru.md").decode() + body).encode()
    return {"run.pyz": pack(edition), "README.ru.md": readme,
            **{f"screens/{name}": data(ASSETS / name, 1 << 20) for name in SCREENS}}


def checksums(folder, files, edition):
    reviewed = data(ASSETS / (edition + ".sha256"))
    with ExitStack() as stack:
        iso.read_image(folder / "media", stack, iso.WORKSTATION, trusted_sums=reviewed)
    digests = {key: hashlib.sha256(payload).hexdigest() for key, payload in files.items()}
    for line in reviewed.decode("ascii").splitlines():
        digest, name = line.split("  ")
        digests["media/" + name] = digest
    digests["media/SHA256SUMS"] = hashlib.sha256(reviewed).hexdigest()
    return "".join(f"{digest}  {name}\n" for name, digest in sorted(digests.items())).encode("ascii")


def verify(folder):
    directory(folder, TOP)
    directory(folder / "media", MEDIA)
    edition = release(folder)
    screens = EDITION_SCREENS.get(edition, SCREENS)
    manifest = data(folder / "SHA256SUMS")
    alpha1 = edition == "system-arven" and hashlib.sha256(manifest).hexdigest() == ARVEN_ALPHA1_SUMS
    directory(folder / "screens", screens + ("desktop.png",) if alpha1 else screens)
    files = ancillary(edition)
    if alpha1:
        # Match the two retired files against the pinned manifest below.
        files["README.ru.md"] = data(folder / "README.ru.md")
        files["screens/desktop.png"] = data(folder / "screens/desktop.png", 1 << 20)
    for name, content in files.items():
        if data(folder / name, len(content)) != content:
            raise ValueError(f"changed release file: {name}")
    for name in MEDIA:
        if (folder / "media" / name).lstat().st_nlink != 1:
            raise ValueError("unexpected shared media file")
    sums = checksums(folder, files, edition)
    if manifest != sums or data(folder / "SHA256SUMS") != sums:
        raise ValueError("unexpected top-level checksums")
    return hashlib.sha256(sums).hexdigest()


def stage(folder, shuffled=None, *, tui=None, access=None, system=None):
    parent = folder.parent.resolve(strict=True)
    if os.path.lexists(folder) or any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix")):
        raise ValueError("choose a new destination outside system paths")
    if sum(value is not None for value in (shuffled, tui, access, system)) > 1:
        raise ValueError("choose a single Workstation edition")
    if system is not None or access is not None:
        source, family = (system, "system") if system is not None else (access, "access")
        directory(source, MEDIA)
        sums = data(source / "SHA256SUMS")
        editions = [name for name in DISTRIBUTIONS if name.split("-", 1)[0] == family
                    and data(ASSETS / (name + ".sha256")) == sums]
        if len(editions) != 1:
            raise ValueError(f"unreviewed or ambiguous {family} media")
        edition = editions[0]
    elif tui is not None:
        source, edition = tui, "tui"
    elif shuffled is not None:
        source, edition = shuffled, "kernshuffle"
    else:
        source, edition = ROOT / "build/workstation-7.4", "release"
    directory(source, MEDIA)
    with tempfile.TemporaryDirectory(prefix=".workstation-release-", dir=parent) as tmp:
        stage = Path(tmp) / "kit"
        for path in (stage, stage / "media", stage / "screens"):
            path.mkdir(mode=0o700)
        for name in MEDIA:
            target = stage / "media" / name
            original = source / name
            if name == iso.WORKSTATION.name:
                duplicate(original, target, iso.SIZE)
            else:
                target.write_bytes(data(original))
            target.chmod(0o400)
        files = ancillary(edition)
        files["SHA256SUMS"] = checksums(stage, files, edition)
        for key, payload in files.items():
            dest = stage / key
            with dest.open("xb") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            dest.chmod(0o400)
        digest = verify(stage)
        personal.publish(stage, folder)
        return digest


def export(folder, destination):
    """Write a reproducible archive using a fixed allowlist. Copy no owner or path metadata."""
    parent = destination.parent.resolve(strict=True)
    if (os.path.lexists(destination) or not destination.name.endswith(".tar.gz")
            or parent.is_relative_to(folder.resolve(strict=True))
            or any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix"))):
        raise ValueError("choose a new .tar.gz outside the kit and system directories")
    reviewed = verify(folder)
    dist = DISTRIBUTIONS[release(folder)]
    sums = data(folder / "SHA256SUMS")
    if hashlib.sha256(sums).hexdigest() != reviewed:
        raise ValueError("checksum list changed")
    expected = {name: digest for digest, name in (line.split("  ") for line in sums.decode().splitlines())}
    expected["SHA256SUMS"] = reviewed
    with tempfile.TemporaryDirectory(prefix=".workstation-export-", dir=parent) as tmp:
        staged = Path(tmp) / "kit.tar.gz"
        with staged.open("xb") as stream:
            with gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0, compresslevel=1) as gz, \
                    tarfile.open(fileobj=gz, mode="w|", format=tarfile.USTAR_FORMAT) as tar:
                for directory_name in (dist, dist + "/media", dist + "/screens"):
                    item = tarfile.TarInfo(directory_name)
                    item.type, item.mode = tarfile.DIRTYPE, 0o700
                    tar.addfile(item)
                for name in sorted(expected):
                    item = tarfile.TarInfo(f"{dist}/{name}")
                    item.mode = 0o400
                    source = folder / name
                    item.size = source.lstat().st_size
                    if not 0 < item.size <= iso.SIZE:
                        raise ValueError(f"unexpected release file size: {name}")
                    with regular(source, item.size) as raw:
                        tar.addfile(item, raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Check the completed archive itself, including if a source changed during staging.
        with tarfile.open(staged, mode="r|gz") as tar:
            for item in tar:
                if item.isdir():
                    continue
                key = item.name.removeprefix(dist + "/")
                if not item.isreg() or key not in expected:
                    raise ValueError("unexpected archive member")
                with tar.extractfile(item) as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() != expected.pop(key):
                        raise ValueError(f"inconsistent archived file: {key}")
        if expected:
            raise ValueError("incomplete archive")
        staged.chmod(0o400)
        digest = iso.checksum(staged)
        personal.publish(staged, destination)
        print(f"{digest}  {destination}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--kernshuffle", type=Path, help="stage the pinned experimental KernShuffle ISO directory")
    mode.add_argument("--tui", type=Path, help="stage the reviewed TUI installer ISO directory")
    mode.add_argument("--access", type=Path, help="stage the reviewed policy simulator ISO directory")
    mode.add_argument("--system", type=Path, help="stage the reviewed unified Nith Workstation")
    mode.add_argument("--check", action="store_true", help="compare with trusted sources without executing the kit")
    mode.add_argument("--archive", type=Path, help="export the verified folder to a new .tar.gz")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("build or verify as an ordinary user")
    os.umask(0o077)
    if args.archive is not None:
        return export(args.folder, args.archive)
    digest = verify(args.folder) if args.check else stage(
        args.folder, args.kernshuffle, tui=args.tui, access=args.access, system=args.system)
    print(f"{digest}  {args.folder / 'SHA256SUMS'}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, tarfile.TarError, zipfile.BadZipFile) as error:
        sys.exit(f"workstation release: {error}")
