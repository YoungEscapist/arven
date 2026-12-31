"""Reproduce the reviewed NixithOS Source Kit examples in diskless Linux 7.4.0 VMs."""
import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile
import zipfile
import zlib

import arm64_runtime as arm
import personal
import portable
from source_build_common import answer, diagnostic, publish_files, require
import source_kit_zip
import vm_runtime as x86

X86 = "x86_64-linux"
SYSTEMS = (X86, arm.TARGET)
KERNEL = {X86: "bzImage", arm.TARGET: "Image"}
NAMES = {"xxd": "xxd-include.nar", "header": "xxd-header.nar",
         "hex": "xxd-render.nar", "c": "xxd-render-c.nar"}
JOBS = {"hex": ("hex",), "include": ("xxd",), "header": ("xxd", "header"),
        "array": ("xxd", "c")}
EXAMPLES = (*JOBS, "include-reuse", "header-reuse", "array-reuse")
SCRIPTS = ("__main__.py", "arm64_runtime.py", "vm_runtime.py", "portable.py", "personal.py",
           "source_kit_zip.py", "source_build_common.py")
INDEX = "builder.json"
VERSION = "nixith-source-builder-1"
NIX32 = "0123456789abcdfghijklmnpqrsvwxyz"
DIGEST = r"[01][" + NIX32 + r"]{51}"
FIXED = {"options.nith", "build.lock", "inputs.tsv"} | {
    "meta/" + kind + "." + suffix for kind in ("index", "recipe") for suffix in ("tsv", "sig", "pub")}
LIMITS = dict.fromkeys(SCRIPTS, 64 << 10)
for system in SYSTEMS:
    LIMITS[system + "/" + KERNEL[system]] = 64 << 20
    LIMITS[system + "/base.cpio"] = 48 << 20
    for node in NAMES:
        LIMITS[f"{system}/{node}.cpio"] = 1 << 20
    for example in EXAMPLES:
        LIMITS[f"{system}/{example}.zip"] = 7 << 20


def sha(data):
    return hashlib.sha256(data).hexdigest()


def field(data):
    n = int.from_bytes(hashlib.sha256(data).digest(), "little")
    return "sha256:" + "".join(NIX32[(n >> i) & 31] for i in range(255, -1, -5))


def manifest(files, kits):
    doc = {"format": VERSION, "kernel": "7.4.0", "files": files, "kits": kits}
    return (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def validate(archive):
    items = archive.infolist()
    bounds = {**LIMITS, INDEX: 128 << 10}
    require(len(items) == len(bounds) and {i.filename for i in items} == bounds.keys(),
            "unexpected Source Builder contents")
    for item in items:
        require(0 < item.file_size <= bounds[item.filename] and not item.flag_bits
                and item.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED),
                "unsupported Source Builder archive member")
    data = archive.read(INDEX)
    doc = json.loads(data)
    require(isinstance(doc, dict) and isinstance(doc.get("files"), dict)
            and isinstance(doc.get("kits"), dict), "bad Source Builder manifest")
    files, kits = doc["files"], doc["kits"]
    require(manifest(files, kits) == data and set(files) == set(LIMITS)
            and set(kits) == {name for name in LIMITS if name.endswith(".zip")},
            "unexpected Source Builder format")
    require(all(isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value)
                for value in files.values()) and len({files[name] for name in kits}) == len(kits),
            "invalid Source Builder digest")
    for name in SCRIPTS:
        require(sha(archive.read(name)) == files[name], "launcher checksum mismatch")
    return files, kits


@dataclass(frozen=True)
class Output:
    node: str
    store: str
    expected: str
    size: int

    @property
    def filename(self):
        return NAMES[self.node]

    @property
    def archive(self):
        return "inputs/" + self.expected[7:] + ".nar"

    def verify(self, data):
        require(len(data) == self.size and field(data) == self.expected,
                "unexpected bytes for " + self.filename)


def read(path, limit):
    with personal.directory(path.parent) as fd:
        return personal.read(fd, path.name, limit)


def payload(archive, files, name):
    data = archive.read(name)
    require(sha(data) == files[name], "damaged builder resource: " + name)
    return data


def select(files, kits, key, contents, lock=None):
    system, name = key.split("/")
    label = name.removesuffix(".zip")
    require(sha(contents) == files[key], "input ZIP differs from the reviewed example")
    data = source_kit_zip.decode(contents, FIXED, r"inputs/" + DIGEST + r"(?:\.nar)?")
    if lock is not None:
        require(lock == data["build.lock"], "different build lock requested")
    doc = kits[key]
    require(isinstance(doc, dict) and set(doc) == {"outputs", "selection"}
            and isinstance(doc["selection"], str) and doc["selection"].startswith("nit-lock-v1\t")
            and isinstance(doc["outputs"], list), "invalid selection")
    required = JOBS[label.removesuffix("-reuse")]
    steps = []
    for row in doc["outputs"]:
        require(isinstance(row, list) and len(row) == 4 and all(isinstance(s, str) for s in row[:3])
                and type(row[3]) is int and 0 < row[3] < 65536, "bad output metadata")
        step = Output(*row)
        require(re.fullmatch(r"/nix/store/[a-z0-9]{32}-[a-z0-9-]+-0\.1", step.store)
                and re.fullmatch("sha256:" + DIGEST, step.expected), "bad output path or hash")
        steps.append(step)
    require(tuple(s.node for s in steps) == required, "unexpected selected outputs")
    reuse = label.endswith("-reuse")
    for step in steps:
        require((step.archive in data) == (reuse and step.node == "xxd"), "unexpected cached output")
        if step.archive in data:
            step.verify(data[step.archive])
    data["selection.lock"] = doc["selection"].encode("ascii")
    return system, steps, data


def controls(steps, data):
    lock = data["build.lock"]
    rows = [f"nit-kit-results-v1\t{field(lock)}\t{len(steps)}\n"]
    rows.extend(f"{s.node}\t{s.filename}\t{s.store}\t{s.expected}\t{s.size}\n" for s in steps)
    return {"build.lock": lock, "options.nith": data["options.nith"],
            "outputs.tsv": "".join(rows).encode("ascii")}


def check_results(folder, steps, data):
    expected = controls(steps, data)
    with personal.directory(folder) as fd:
        require(set(os.listdir(fd)) == set(expected) | {s.filename for s in steps},
                "incomplete result directory or unexpected files")
        for name, value in expected.items():
            require(personal.read(fd, name, len(value)) == value, "result differs: " + name)
        for step in steps:
            step.verify(personal.read(fd, step.filename, step.size))


def overlay(stream, data, intermediate):
    """Append regular data records only. Parents come from the trusted boot image."""
    def put(index, name, mode, body):
        name = name.encode("ascii") + b"\0"
        fields = (index, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name), 0)
        stream.write(b"070701" + "".join(f"{n:08x}" for n in fields).encode() + name)
        stream.write(bytes(-stream.tell() % 4))
        stream.write(body)
        stream.write(bytes(-stream.tell() % 4))

    for i, (name, raw) in enumerate(sorted(data.items()), 1):
        require(name in FIXED or name == "selection.lock" or re.fullmatch(r"inputs/" + DIGEST + r"(?:\.nar)?", name),
                "invalid guest input name")
        put(i, "kit/" + name, stat.S_IFREG | 0o444, raw)
    if intermediate is not None:
        put(100, "intermediate/base.nar", stat.S_IFREG | 0o444, intermediate)
    put(0, "TRAILER!!!", 0, b"")
    stream.write(bytes(-stream.tell() % 512))


def command(system, kernel, initrd, tcg):
    if system == arm.TARGET:
        arm.kernel_check(kernel)
        arm.initrd_check(initrd)
        cmd = arm.qemu(kernel, initrd, software=True)
    else:
        require(x86.kernel_version(kernel) == "7.4.0", "expected Linux 7.4.0")
        cmd = x86.qemu(kernel, initrd, software=tcg)
        cmd += ["-smbios", "type=1,product=NixithSourceLab1"]
    cmd[cmd.index("-append") + 1] += " nixith.source-test=1"
    for opt, arg in (("-nic", "none"), ("-display", "none"), ("-serial", "stdio")):
        require(cmd.count(opt) == 1 and cmd[cmd.index(opt) + 1] == arg, "expected isolated guest")
    require(set(cmd).isdisjoint({"-drive", "-virtfs", "-fsdev", "-device", "-blockdev", "-netdev",
                                 "-hda", "-qmp", "-monitor", "-chardev"}), "unexpected guest device")
    return cmd


def reproduce(archive, files, system, steps, data, tcg):
    result = controls(steps, data)
    intermediate = None
    with ExitStack() as stack:
        kernel_name = system + "/" + KERNEL[system]
        firmware = None
        for step in steps:
            if step.archive in data:
                result[step.filename] = data[step.archive]
                print("Reusing verified", step.filename, file=sys.stderr)
                continue
            if firmware is None:
                firmware, kernel = portable.memory(archive, kernel_name, stack)
                require(x86.sha(kernel) == files[kernel_name], "kernel checksum mismatch")
            base = system + "/base.cpio"

            def extend(path, stream):
                require(x86.sha(path) == files[base], "guest checksum mismatch")
                stream.write(payload(archive, files, f"{system}/{step.node}.cpio"))
                overlay(stream, data, intermediate)

            with ExitStack() as run:
                fd, initrd = portable.memory(archive, base, run, extend=extend)
                cmd = command(system, kernel, initrd, tcg)
                first = None
                for attempt in (1, 2):
                    print(f"{system}  {step.filename}  guest {attempt}/2", file=sys.stderr)
                    with tempfile.TemporaryDirectory(prefix="nx-source-") as work:
                        serial = sp.run(cmd, pass_fds=(firmware, fd), stdin=sp.DEVNULL, stdout=sp.PIPE,
                                        stderr=sp.STDOUT, cwd=work, timeout=180 if "tcg" in cmd else 90,
                                        check=True).stdout
                    try:
                        require(serial.splitlines().count(b"NX-BUILD authenticated inputs uid=1002") == 1,
                                "guest did not authenticate the input kit")
                        current = answer(serial, step)
                        step.verify(current)
                    except ValueError as exc:
                        raise ValueError(f"{exc}\n{diagnostic(serial)}") from exc
                    require(first is None or first == current, "the two builds disagree")
                    first = current
                result[step.filename] = first
                if step.node == "xxd":
                    intermediate = first
    return result


def cli():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="list available examples and checksums", allow_abbrev=False)
    for name in ("check", "build"):
        cmd = actions.add_parser(name, allow_abbrev=False)
        source = cmd.add_mutually_exclusive_group(required=True)
        source.add_argument("--kit", type=Path, action=personal.Once, metavar="INPUT.zip")
        source.add_argument("--example", choices=EXAMPLES, action=personal.Once)
        cmd.add_argument("--system", choices=SYSTEMS, action=personal.Once)
        cmd.add_argument("--require-build-lock", type=Path, action=personal.Once, metavar="FILE")
        if name == "check":
            cmd.add_argument("--results", type=Path, action=personal.Once)
        else:
            cmd.add_argument("destination", type=Path, metavar="NEW_DIR")
            cmd.add_argument("--tcg", action="store_true", help="emulate also x86-64 on x86-64 hosts")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    if getattr(args, "kit", None) is not None and args.system is not None:
        parser.error("--system only applies to --example")
    return args


def main():
    args = cli()
    with zipfile.ZipFile(sys.argv[0]) as archive:
        files, kits = validate(archive)
        if args.action == "list":
            for name in sorted(kits):
                print(files[name], name)
            return
        if args.example:
            key = (args.system or X86) + "/" + args.example + ".zip"
            contents = payload(archive, files, key)
        else:
            contents = read(args.kit, 7 << 20)
            fingerprint = sha(contents)
            key = next((name for name in kits if files[name] == fingerprint), None)
            require(key, "expected a reviewed Source Kit r1 ZIP")
        lock = read(args.require_build_lock, 256 << 10) if args.require_build_lock else None
        system, steps, data = select(files, kits, key, contents, lock)
        if args.action == "check":
            for name in (system + "/" + KERNEL[system], system + "/base.cpio",
                         *(f"{system}/{step.node}.cpio" for step in steps)):
                payload(archive, files, name)
            if args.results:
                check_results(args.results, steps, data)
            print("Verified", key, *(s.filename for s in steps))
            return
        parent = args.destination.parent.resolve(strict=True)
        require(not any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix"))
                and args.destination.name not in ("", ".", "..")
                and not os.path.lexists(args.destination), "choose a new output directory")
        result = reproduce(archive, files, system, steps, data, args.tcg)
        publish_files(parent / args.destination.name, result)
        print("Saved", key, *(s.filename for s in steps))


if __name__ == "__main__":
    try:
        main()
    except (sp.CalledProcessError, sp.TimeoutExpired) as error:
        sys.exit("source-builder: guest failed or timed out\n" + diagnostic(error.stdout))
    except (OSError, ValueError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as error:
        sys.exit(f"source-builder: {error}")
