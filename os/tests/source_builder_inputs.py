#!/usr/bin/env python3
"""Check a portable Source Builder against released fixtures without launching QEMU."""
import argparse
from hashlib import file_digest
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile
from zipfile import BadZipFile, ZipFile


SYSTEMS = ("x86_64-linux", "aarch64-linux")
EXAMPLES = ("hex", "array", "include", "header", "array-reuse", "include-reuse", "header-reuse")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").digest()


def snapshot(root, *, stat_only=None, permissions=True):
    entries = {}
    for path in root.rglob("*"):
        info = path.lstat()
        mode = info.st_mode
        data = None
        if stat.S_ISREG(mode):
            if path == stat_only:
                data = (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            else:
                data = digest(path)
        elif stat.S_ISLNK(mode):
            data = os.readlink(path)
        entries[path.relative_to(root)] = (mode if permissions else stat.S_IFMT(mode), data)
    return entries


def flipped(data):
    return data[:-1] + bytes([data[-1] ^ 1])


class Builder:
    def __init__(self, work, archive):
        self.work = work
        self.archive = work / "Source Builder.pyz"
        shutil.copyfile(archive, self.archive)
        self.cwd = work / "empty-cwd"
        self.cwd.mkdir()
        temp = work / "tmp"
        temp.mkdir()
        self.env = {
            "PATH": "",
            "HOME": str(work),
            "TMPDIR": str(temp),
            "QEMU": str(work / "missing-qemu"),
            "QEMU_AARCH64": str(work / "missing-qemu-aarch64"),
        }

    def invoke(self, *args, ok=True, published=None):
        before = snapshot(self.work, stat_only=self.archive)
        child = sp.run([sys.executable, "-I", self.archive, *args], cwd=self.cwd,
                       env=self.env, stdin=sp.DEVNULL, capture_output=True, timeout=30)
        status = (f"{args}: exit {child.returncode}, stdout {child.stdout[:150]!r}, "
                  f"stderr {child.stderr[:240]!r}")
        if ok:
            require(child.returncode == 0 and child.stdout.strip(), status)
        else:
            require(child.returncode != 0 and not child.stdout and child.stderr.strip()
                    and b"Traceback" not in child.stderr, f"unclean refusal {status}")
        after = snapshot(self.work, stat_only=self.archive)
        if published is not None:
            relative = published.relative_to(self.work)
            after = {path: value for path, value in after.items()
                     if path != relative and relative not in path.parents}
        changed = sorted(str(path) for path in before.keys() | after.keys()
                         if before.get(path) != after.get(path))
        require(not changed, f"{args}: unexpected filesystem changes: {changed}")


def check_examples(builder, examples, results):
    for system in SYSTEMS:
        for name in EXAMPLES:
            group = name.removesuffix("-reuse")
            lock = examples / system / f"{group}.lock"
            expected = results / system / group
            builder.invoke("check", "--kit", examples / system / f"{name}.zip",
                           "--require-build-lock", lock, "--results", expected)
            system_arg = ("--system", system) if system != SYSTEMS[0] else ()
            builder.invoke("check", "--example", name, *system_arg,
                           "--require-build-lock", lock, "--results", expected)
    print("PASS external and embedded kits for all choices on both architectures")


def check_selection_refusals(builder, examples, results):
    x86, arm = (examples / system for system in SYSTEMS)
    source = x86 / "include-reuse.zip"
    dest = builder.work / "refused"
    for pin in (x86 / "array.lock", arm / "include.lock"):
        builder.invoke("check", "--kit", source, "--require-build-lock", pin, ok=False)
        builder.invoke("build", "--kit", source, dest, "--require-build-lock", pin, ok=False)
    builder.invoke("check", "--kit", source, "--system", SYSTEMS[0], ok=False)
    builder.invoke("build", "--kit", source, dest, "--system", SYSTEMS[1], ok=False)
    builder.invoke("check", "--kit", source, "--example", "include-reuse", ok=False)
    builder.invoke("check", "--example", "missing", ok=False)
    builder.invoke("check", "--example", "include", "--system", "arm-linux", ok=False)
    builder.invoke("check", "--kit", source, "--results", results / SYSTEMS[1] / "include", ok=False)
    builder.invoke("check", "--example", "include-reuse",
                   "--results", results / SYSTEMS[1] / "include", ok=False)
    print("PASS incompatible locks, selectors, architectures and results refused")


def check_bad_inputs(builder, source):
    damaged = builder.work / "damaged.zip"
    dest = builder.work / "refused"
    damaged.write_bytes(source.read_bytes()[:-1])
    builder.invoke("check", "--kit", damaged, ok=False)
    builder.invoke("build", "--kit", damaged, dest, ok=False)

    with ZipFile(source) as original:
        nar, = (name for name in original.namelist() if name.endswith(".nar"))
    for corrupt in ("options.nith", "build.lock", "meta/recipe.sig", nar):
        # Recalculate the ZIP checksums, so member verification must catch the edit.
        with ZipFile(source) as before, ZipFile(damaged, "w", allowZip64=False) as after:
            for entry in before.infolist():
                data = before.read(entry)
                after.writestr(entry, flipped(data) if entry.filename == corrupt else data)
        builder.invoke("check", "--kit", damaged, ok=False)
        builder.invoke("build", "--kit", damaged, dest, ok=False)
    print("PASS truncated ZIP and changed kit members refused")


def check_bad_results(builder, source, expected):
    folder = builder.work / "Результаты с пробелами"
    shutil.copytree(expected, folder)
    args = ("check", "--kit", source, "--results", folder)
    builder.invoke(*args)
    for path in sorted(folder.iterdir()):
        original = path.read_bytes()
        path.unlink()
        builder.invoke(*args, ok=False)
        path.write_bytes(flipped(original))
        path.chmod(0o400)
        builder.invoke(*args, ok=False)
        path.unlink()
        shutil.copyfile(expected / path.name, path)
        path.chmod(0o400)
    extra = folder / "extra"
    extra.touch()
    builder.invoke(*args, ok=False)
    extra.unlink()
    nar, = folder.glob("*.nar")
    nar.unlink()
    nar.symlink_to(expected / nar.name)
    builder.invoke(*args, ok=False)
    nar.unlink()
    os.mkfifo(nar)
    builder.invoke(*args, ok=False)
    print("PASS missing, changed, extra and nonregular result entries refused")


def check_publication(builder, examples, results):
    for system in SYSTEMS:
        source = examples / system / "include-reuse.zip"
        lock = examples / system / "include.lock"
        expected = results / system / "include"
        kit_target = builder.work / f"Новый результат {system}"
        example_target = builder.work / f"Из примера {system}"
        builder.invoke("build", "--kit", source, kit_target,
                       "--require-build-lock", lock, "--tcg", published=kit_target)
        system_arg = ("--system", system) if system != SYSTEMS[0] else ()
        builder.invoke("build", "--example", "include-reuse", example_target,
                       *system_arg, published=example_target)
        for directory in (kit_target, example_target):
            require(stat.S_ISDIR(directory.lstat().st_mode), f"expected result directory: {directory}")
            require(snapshot(directory, permissions=False) == snapshot(expected, permissions=False),
                    f"result differs: {directory}")
            builder.invoke("check", "--kit", source, "--results", directory)
        builder.invoke("build", "--kit", source, kit_target, ok=False)

    file = builder.work / "occupied-file"
    file.write_bytes(b"existing file")
    directory = builder.work / "occupied-directory"
    directory.mkdir()
    link = builder.work / "occupied-link"
    link.symlink_to("missing-target")
    for occupied in (file, directory, link):
        builder.invoke("build", "--example", "include-reuse", occupied, ok=False)
    print("PASS include-reuse published exact results without QEMU and preserved occupied paths")


def run(archive, examples, results):
    before = (snapshot(examples), snapshot(results), digest(archive))
    with tempfile.TemporaryDirectory(prefix="source-builder-inputs-", dir="/tmp") as directory:
        builder = Builder(Path(directory), archive)
        check_examples(builder, examples, results)
        check_selection_refusals(builder, examples, results)
        source = examples / SYSTEMS[0] / "include-reuse.zip"
        check_bad_inputs(builder, source)
        check_bad_results(builder, source, results / SYSTEMS[0] / "include")
        check_publication(builder, examples, results)
    require(before == (snapshot(examples), snapshot(results), digest(archive)),
            "the supplied archive or fixtures changed")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("archive", type=Path, metavar="PATH.pyz")
    cli.add_argument("examples", type=Path, metavar="EXAMPLES")
    cli.add_argument("results", type=Path, metavar="RESULTS")
    args = cli.parse_args()
    if not os.getuid() or not os.geteuid():
        cli.error("run as a normal user")
    try:
        run(args.archive.resolve(strict=True), args.examples.resolve(strict=True),
            args.results.resolve(strict=True))
    except (OSError, ValueError, BadZipFile, sp.SubprocessError) as error:
        sys.exit(f"source builder test: {error}")
