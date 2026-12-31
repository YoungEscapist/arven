#!/usr/bin/env python3
"""Prepare and reproduce the signed NixithOS source examples offline."""
import argparse
from contextlib import redirect_stdout
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile

import local_index
import personal
import source_receipt
import source_kit_zip

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(1, str(ROOT / "tests"))
from source_case import (ARM, ARM_PIN, HOST, FILES, LAB, NAME, TOOL, Case, cli, digest, field,  # noqa: E402
                         require, tool_input)
import source_components as components  # noqa: E402
import source_variants as variants  # noqa: E402

TOOLS = ROOT / "build/source-kit"
NIT, NITH, ORACLE = (TOOLS / name for name in ("nit", "nith", "variant-rattle"))
TARGETS = {item.system: item for item in (HOST, ARM)}
FIXED = ("options.nith", "build.lock", "inputs.tsv")
ARCHIVE_FILES = set(FIXED) | {"meta/" + name for name in FILES}
BINARY = ("--binary", "hello")
HASH = r"[01][0-9abcdfghijklmnpqrsvwxyz]{51}"
MAX = 256 << 10
WORKER = b'["/bin/busybox", "sleep", "180"]'
LONG_WORKER = b'["/bin/busybox", "sleep", "86400"]'


def raw(path, limit=MAX):
    with personal.directory(path.parent) as folder:
        return personal.read(folder, path.name, limit)


def write(path, data):
    with path.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o400)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def run(command, data=b""):
    result = sp.run(command, input=data, capture_output=True, timeout=30, env={"PATH": "", "LC_ALL": "C"})
    if result.returncode or result.stderr:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        reason = ascii(detail[-1][:240]) if detail else f"status {result.returncode}"
        raise ValueError(f"{Path(command[0]).name} rejected input: {reason}")
    return result.stdout


@dataclass(frozen=True)
class Choice:
    system: str
    variant: bool
    enabled: bool

    @property
    def package(self):
        return variants.NAME if self.variant else NAME

    @property
    def flag(self):
        return variants.FLAG if self.variant else "header"

    @property
    def uses_base(self):
        return not self.variant or self.enabled

    @property
    def document(self):
        # Normalize the checked choice. Never copy comments or adjacent files.
        return (f'source "{self.package}" {{\n'
                f'    build_system = "{self.system}"\n    system = "{self.system}"\n'
                f'    flags = {{ {self.flag} = {str(self.enabled).lower()} }}\n}}\n').encode("ascii")

    @property
    def inline(self):
        return (f'source "{self.package}" {{ build_system = "{self.system}" system = "{self.system}" '
                f'flags = {{ {self.flag} = {str(self.enabled).lower()} }} }}\n').encode("ascii")

    @property
    def pins(self):
        return (variants if self.variant else components).PINS[self.system]

    @property
    def base(self):
        return TARGETS[self.system]

    @classmethod
    def compile(cls, file):
        stream = run([NITH, "source-options", file])
        for candidate in choices():
            head = (f"nith-source-options-1\t{candidate.package}\t{candidate.system}"
                    f"\t{candidate.system}\t")
            exact = head + f"1\nflag\t{candidate.flag}\t{int(candidate.enabled)}\n"
            if stream == exact.encode() or (not candidate.enabled and stream == (head + "0\n").encode()):
                return candidate, stream
        raise ValueError("use xxd-include with header or xxd-render with c_array for one supported system")


def metadata(kit, choice):
    folder = kit / "meta"
    for kind, pin in choice.pins.items():
        require(digest(raw(folder / (kind + ".pub"), 32)) == pin, "unexpected public key for " + kind)
    return {name: folder / name for name in FILES}


def plan(kit, choice, request, *args):
    cmd = cli(NIT, kit / "meta", kit / "inputs", choice.system, package=choice.package)
    return run([*cmd[:cmd.index("--build-system")], "--nith-stdin", "--inputs", kit / "inputs",
                *BINARY, *args], request)


def inventory(table, lock):
    # The incoming list only limits which names are copied into a private
    # snapshot. nit must regenerate it from scratch before use.
    rows = table.decode("ascii").split("\n")
    require(rows.pop() == "" and 2 <= len(rows) <= 9, "invalid input list")
    result = {}
    total = 0
    for line in rows[1:]:
        kind, name, size = line.split("\t")
        require(kind == "file" and re.fullmatch(HASH + r"(?:\.nar)?", name)
                and re.fullmatch(r"[1-9][0-9]{0,6}", size) and int(size) <= 2 << 20
                and name not in result, "invalid input record")
        total += int(size)
        result[name] = int(size)
    require(rows[0] == f"nit-source-inputs-v1\t{field(lock)}\t{len(result)}\t{total}"
            and sorted(result) == list(result) and total <= 4 << 20, "input list header or order mismatch")
    return result


def selection(kit, choice, request, lock):
    files = metadata(kit, choice)
    expected = ["hello"]
    if choice.variant:
        expected.append(variants.ALT if choice.enabled else variants.NAME)
    else:
        expected.append(NAME)
        if choice.enabled:
            expected.append(components.ATTRIBUTE)
    selected = plan(kit, choice, request, "--print-lock", "--require-build-lock", kit / "build.lock")
    require(selected == local_index.lock_for(NIT, files, expected, target=choice.system),
            "signed catalogue selection differs")
    if choice.variant:
        names = {row.split("\t")[0] for row in selected.decode("ascii").splitlines()[1:]}
        valid = variants.oracle(ORACLE)
        require(valid[choice.enabled, variants.NAME in names, variants.ALT in names] == 1,
                "Rattle rejected the selected implementation")
    table = plan(kit, choice, request, "--print-inputs", "--require-build-lock", kit / "build.lock")
    return table, inventory(table, lock)


def verify_base(folder, target, data):
    # The original recipe vouches for xxd-include independently of the two
    # current requests. This path is also used when xxd is an intermediate.
    require(field(data) == target.expected and len(data) == target.size, "wrong base NAR for this system")
    for kind in ("index", "recipe"):
        public = raw(target.fixture / (kind + ".pub"), 32)
        require(digest(public) == getattr(target, kind + "_key"), "unexpected base public key")
    name = digest(data) + ".nar"
    write(folder / name, data)
    run([*cli(NIT, target.fixture, folder, target.system), "--verify-output"])


def populate(work, inputs, choice, reuse):
    if reuse is not None:
        require(choice.uses_base, "this implementation does not use xxd-include")
        verify_base(inputs, choice.base, raw(reuse, choice.base.size))
        if not choice.variant and not choice.enabled:
            return

    tree = TOOL
    if choice.system == ARM.system:
        import build_inputs
        cache = Path(os.environ.get("NIT_BUILD_CACHE", ROOT.parent / "nit-next/target/native-cache/release/nit"))
        files = Path(os.environ.get("ARM64_INPUTS", ROOT / "build/arm-inputs"))
        with redirect_stdout(sys.stderr):
            tree = build_inputs.unpack("arm-busybox", ARM_PIN, cache, files, False, work)
    if choice.uses_base and reuse is None:
        case = Case.load(choice.base, tree=tree)
        tool = case.nar
        for data in (case.builder, case.body):
            write(inputs / digest(data), data)
    else:
        # A plain hex renderer or an already built dependency needs only the
        # tool. Never evaluate xxd.nix just to discard the resulting source.
        tool = tool_input(choice.base, tree)
    write(inputs / (digest(tool) + ".nar"), tool)
    if choice.variant or choice.enabled:
        directory = variants.VARIANTS if choice.variant else components.COMPONENTS
        builder = raw(directory / "build")
        write(inputs / digest(builder), builder)


def snapshot(folder, directory):
    # No tools or scripts from the incoming directory are executed. Pin each
    # directory while copying a bounded, fixed layout without following links.
    directory.mkdir(mode=0o700)
    for name in ("meta", "inputs"):
        (directory / name).mkdir(mode=0o700)
    with personal.directory(folder) as root:
        require(set(os.listdir(root)) == {*FIXED, "meta", "inputs"}, "incomplete or unexpected kit contents")
        for name in FIXED:
            write(directory / name, personal.read(root, name, MAX))
        with personal.directory("meta", root) as meta:
            require(set(os.listdir(meta)) == set(FILES), "unexpected signed input names")
            for name in FILES:
                write(directory / "meta" / name, personal.read(meta, name, MAX))
        names = inventory(raw(directory / "inputs.tsv"), raw(directory / "build.lock"))
        with personal.directory("inputs", root) as inputs:
            require(set(os.listdir(inputs)) == set(names), "missing or extra build input")
            for name, size in names.items():
                data = personal.read(inputs, name, size)
                require(len(data) == size and digest(data) == name.removesuffix(".nar"),
                        "unexpected file size or contents")
                write(directory / "inputs" / name, data)


def checked(kit, pin):
    choice, request = Choice.compile(kit / "options.nith")
    require(choice.document == raw(kit / "options.nith"), "expected normalized Nith options")
    lock = raw(kit / "build.lock")
    if pin is not None:
        require(lock == pin, "different build lock requested")
    table, names = selection(kit, choice, request, lock)
    require(table == raw(kit / "inputs.tsv"), "inventory differs from the signed plan")
    require(set(names) == set(os.listdir(kit / "inputs")), "unused or missing inputs")
    base = choice.base
    cached = base.expected[7:] + ".nar"
    if cached in names:
        with tempfile.TemporaryDirectory(prefix="nit-base-") as work:
            verify_base(Path(work), base, raw(kit / "inputs" / cached, base.size))
    return choice, request, names


def choices():
    for package in (NAME, variants.NAME):
        for system in TARGETS:
            for enabled in (False, True):
                yield Choice(system, package == variants.NAME, enabled)


def project(kit, choice, request):
    files = metadata(kit, choice)
    if choice.variant:
        template = variants.VARIANTS / ("c.nith" if choice.enabled else "hex.nith")
        packages = ["hello", variants.NAME, variants.ALT]
    else:
        template = components.COMPONENTS / "header.nith" if choice.enabled else LAB / "mixed.nith"
        packages = ["hello", NAME, components.ATTRIBUTE]
    # The offline console extends the lifetime of the example worker.
    profile = raw(template)
    require(profile.count(WORKER) == 1, "unexpected worker in local profile")
    profile = profile.replace(WORKER, LONG_WORKER)
    available = local_index.lock_for(NIT, files, packages, target=choice.system)
    selected = plan(kit, choice, request, "--print-lock", "--require-build-lock", kit / "build.lock")
    return source_receipt.render(choice.system, choice.inline, profile, available, selected,
                                 raw(files["index.tsv"]), raw(files["recipe.tsv"]))


def new_destination(target):
    parent = target.parent.resolve(strict=True)
    require(not any(parent.is_relative_to(name) for name in ("/dev", "/sys", "/proc", "/nix"))
            and not os.path.lexists(target) and target.name not in ("", ".", ".."),
            "choose a new destination outside system paths")
    return parent / target.name


def transport(kit):
    files = {name: raw(kit / name) for name in ARCHIVE_FILES}
    for name in inventory(files["inputs.tsv"], files["build.lock"]):
        files["inputs/" + name] = raw(kit / "inputs" / name, 2 << 20)
    return source_kit_zip.encode(files)


def receive(source, kit):
    if source.suffix == ".zip" and not stat.S_ISDIR(source.lstat().st_mode):
        files = source_kit_zip.decode(raw(source, 7 << 20), ARCHIVE_FILES,
                                      r"inputs/" + HASH + r"(?:\.nar)?")
        kit.mkdir(mode=0o700)
        for name in ("meta", "inputs"):
            (kit / name).mkdir(mode=0o700)
        for name, data in files.items():
            write(kit / name, data)
    else:
        snapshot(source, kit)


def publish_file(target, data):
    with tempfile.TemporaryDirectory(prefix=".nit-project-", dir=target.parent) as tmp:
        stage = Path(tmp) / "project"
        write(stage, data)
        personal.publish(stage, target)
        with personal.directory(target.parent) as fd:
            os.fsync(fd)


def publish_kit(kit, target):
    for folder in (kit / "meta", kit / "inputs", kit):
        with personal.directory(folder) as fd:
            os.fsync(fd)
    personal.publish(kit, target)
    with personal.directory(target.parent) as fd:
        os.fsync(fd)


def save_copy(kit, target):
    destination = new_destination(target)
    with tempfile.TemporaryDirectory(prefix=".nit-inputs-", dir=destination.parent) as tmp:
        stage = Path(tmp) / "kit"
        snapshot(kit, stage)
        publish_kit(stage, destination)


def export(kit, choice, request, destination):
    target = new_destination(destination)
    require(target.suffix == ".nxsrc", "choose a new .nxsrc file")
    data = project(kit, choice, request)
    require(0 < len(data) <= 65536, "invalid source project size")
    publish_file(target, data)


def prepare(work, args, pin):
    target = new_destination(args.directory)
    parent = target.parent
    data = raw(args.options, 65536)
    imported = args.options.suffix == ".nxsrc"
    if imported:
        # Match only known constants before preparing local metadata. No
        # service or path supplied by a project is ever used on the host.
        hint = next((item for item in choices()
                     if data.startswith(source_receipt.prefix(item.system, item.inline))), None)
        require(hint is not None, "unknown Source Lab project")
        write(work / "request.nith", hint.document)
    else:
        write(work / "request.nith", data)
    choice, request = Choice.compile(work / "request.nith")
    source = (variants.VARIANTS if choice.variant else components.COMPONENTS) / choice.system
    with tempfile.TemporaryDirectory(prefix=".nit-inputs-", dir=parent) as tmp:
        kit = Path(tmp) / "kit"
        kit.mkdir(mode=0o700)
        for name in ("meta", "inputs"):
            (kit / name).mkdir(mode=0o700)
        for name in FILES:
            write(kit / "meta" / name, raw(source / name))
        metadata(kit, choice)
        lock = plan(kit, choice, request, "--print-build-lock")
        if pin is not None:
            require(lock == pin, "different build lock requested")
        write(kit / "build.lock", lock)
        write(kit / "options.nith", choice.document)
        if imported:
            require(data == project(kit, choice, request), "project differs from verified Source Lab selection")
        populate(work, kit / "inputs", choice, args.reuse_base)
        table, _ = selection(kit, choice, request, lock)
        write(kit / "inputs.tsv", table)
        # Reopen the private tree exactly as a future recipient would.
        snapshot(kit, work / "checked")
        result = checked(work / "checked", lock)
        if target.suffix == ".zip":
            publish_file(target, transport(work / "checked"))
        else:
            publish_kit(kit, target)
        return result


def verify_output(work, kit, choice, source, header):
    require(not header or (not choice.variant and choice.enabled), "the header was not selected")
    folder = work / ("header" if header else "result")
    folder.mkdir()
    data = raw(source, 2 << 20)
    write(folder / (digest(data) + ".nar"), data)
    command = cli(NIT, kit / "meta", folder, choice.system, package=choice.package)
    command.extend(("--flag", f"{choice.flag}={int(choice.enabled)}", "--require-build-lock",
                    kit / "build.lock", *BINARY))
    if header:
        command.extend(("--component-output", "header"))
    return run([*command, "--verify-output"])


def parser():
    main = argparse.ArgumentParser(prog="source-kit", description=__doc__, allow_abbrev=False)
    actions = main.add_subparsers(dest="action", required=True)
    for name, help_text in (("prepare", "save a new kit from a Nith request and local Nixpkgs inputs"),
                            ("check", "verify a transferred kit and optional build outputs offline"),
                            ("build", "reproduce missing signed outputs in pairs of disposable Linux 7.4.0 guests"),
                            ("export", "write a verified Source Lab project without starting QEMU"),
                            ("pack", "save checked inputs in a deterministic ZIP"),
                            ("unpack", "save a verified ZIP as a new directory"),
                            ("plan", "show the signed plan for the exact saved inputs")):
        command = actions.add_parser(name, help=help_text, allow_abbrev=False)
        if name == "prepare":
            command.add_argument("options", type=Path, help="Nith source options or a Source Lab .nxsrc project")
            command.add_argument("--reuse-base", type=Path, action=personal.Once, metavar="NAR",
                                 help="use a previously verified xxd-include result for this architecture")
        if name == "check":
            command.add_argument("--output-nar", type=Path, action=personal.Once)
            command.add_argument("--header-nar", type=Path, action=personal.Once)
            command.add_argument("--results", type=Path, action=personal.Once, metavar="DIR",
                                 help="verify the complete output directory from a previous build")
        command.add_argument("directory", type=Path, metavar="KIT", help="project directory or a .zip kit")
        if name == "pack":
            command.add_argument("destination", type=Path, metavar="FILE.zip")
        if name in ("unpack", "build"):
            command.add_argument("destination", type=Path, metavar="NEW_DIR")
        if name == "build":
            command.add_argument("--tcg", action="store_true", help="use CPU emulation also for x86-64")
        if name == "export":
            command.add_argument("destination", type=Path, metavar="FILE.nxsrc")
        command.add_argument("--require-build-lock", type=Path, action=personal.Once, metavar="FILE")
    return main


def main():
    cli_parser = parser()
    args = cli_parser.parse_args()
    if not os.getuid() or not os.geteuid():
        cli_parser.error("run as a normal user")
    if not NIT.is_file() or not NITH.is_file():
        cli_parser.error("prepare the trusted tools with make source-kit-tools")
    pin = raw(args.require_build_lock) if args.require_build_lock else None
    with tempfile.TemporaryDirectory(prefix="nit-source-kit-") as temp:
        # The private directory is ours. Pass its physical path to nit even
        # if the caller configured TMPDIR through a symbolic link.
        work = Path(temp).resolve(strict=True)
        kit = work / "checked"
        if args.action == "prepare":
            choice, request, files = prepare(work, args, pin)
        else:
            receive(args.directory, kit)
            choice, request, files = checked(kit, pin)
        if args.action == "build" or (args.action == "check" and args.results is not None):
            import source_kit_build
            if args.action == "build":
                target = new_destination(args.destination)
                require(not target.is_relative_to(args.directory.resolve(strict=True)),
                        "put results outside the input kit")
                source_kit_build.build(work, kit, choice, request, files, target, args.tcg)
            else:
                require(args.output_nar is None and args.header_nar is None,
                        "choose --results or individual NAR files")
                source_kit_build.check(work, kit, choice, args.results)
            return
        if args.action == "pack":
            target = new_destination(args.destination)
            require(target.suffix == ".zip", "choose a new .zip file")
            publish_file(target, transport(kit))
        if args.action == "unpack":
            require(args.directory.suffix == ".zip" and not args.directory.is_dir(),
                    "expected an input ZIP")
            save_copy(kit, args.destination)
        if args.action == "export":
            export(kit, choice, request, args.destination)
            print("Exported", choice.package, choice.system, f"{choice.flag}={int(choice.enabled)}")
            return
        if args.action == "plan":
            sys.stdout.buffer.write(plan(kit, choice, request, "--require-build-lock", kit / "build.lock"))
            return
        results = []
        if args.action == "check":
            for header, source in ((False, args.output_nar), (True, args.header_nar)):
                if source is not None:
                    results.append(verify_output(work, kit, choice, source, header))
        label = {"prepare": "Prepared", "pack": "Packed", "unpack": "Unpacked"}.get(args.action, "Verified")
        print(label, choice.package, choice.system, f"{choice.flag}={int(choice.enabled)}")
        print(f"Source inputs: {len(files)} files, {sum(files.values())} bytes")
        print("Build lock:", field(raw(kit / "build.lock")))
        for report in results:
            print(report.decode("ascii").rstrip())


if __name__ == "__main__":
    # The optional builder imports this API. Keep the same trusted tool paths
    # and Choice type when the CLI is invoked as a script.
    sys.modules["source_kit"] = sys.modules[__name__]
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"source-kit: {error}")
