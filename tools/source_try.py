"""Bind a single Nith source request to the portable builder and the RAM console."""
from contextlib import ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import personal
import portable
import source_builder as builder
from source_build_common import publish_files, require
import source_console_results as results

# The r1 builder manifest connects the exact input kits, kernels, launchers and
# guest programs. The console shares the kernels and common modules.
BUILDER_INDEX = "654a696b345ecaeb60fc20c2d5ee5220e930174d87f77e2d8f595a0b55f46bc0"
SCRIPTS = ("source_try.py", "source_builder.py", "source_build_common.py", "source_kit_zip.py")
LIMITS = {name: limit for name, limit in builder.LIMITS.items() if name not in builder.SCRIPTS}
LIMITS[builder.INDEX] = 128 << 10
for arch in builder.SYSTEMS:
    LIMITS[arch + "/options.cpio"] = 16 << 20

NAMES = {("component", "off"): "include", ("component", "on"): "header",
         ("variant", "off"): "hex", ("variant", "on"): "array"}
CONTEXT = b"NX-OPTIONS Linux 7.4.0 ninit uid=1000 gid=1000"


def metadata(archive, rows):
    raw = builder.payload(archive, rows, builder.INDEX)
    require(builder.sha(raw) == BUILDER_INDEX, "expected the reviewed Source Builder r1 inventory")
    doc = json.loads(raw)
    for name, digest in doc["files"].items():
        member = "source_builder.py" if name == "__main__.py" else name
        require(rows[member] == digest, "inconsistent Source Builder payload: " + name)
    return doc["kits"]


def request(path):
    try:
        with personal.directory(path.parent) as parent:
            info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "expected one regular source request")
            raw = personal.read(parent, path.name, 65536)
    except (OSError, ValueError):
        raise ValueError("expected a single regular Nith or .nxsrc file of at most 65536 bytes") from None
    require(raw and b"\0" not in raw, "invalid source request")
    return raw


def verdict(status):
    lines = [line for line in status.stdout.splitlines() if line.startswith((b"NX-OPTIONS", b"NIXITH-SHUTDOWN"))]
    if status.returncode == 0:
        if lines == [CONTEXT, b"NX-OPTIONS rejected", b"NIXITH-SHUTDOWN"]:
            raise ValueError("unsupported Nith choice. Use --print-options on or --print-options off")
        for system in builder.SYSTEMS:
            for kind, choice in NAMES:
                msg = f"NX-OPTIONS accepted {system} {kind} {choice}".encode("ascii")
                if lines == [CONTEXT, msg, b"NIXITH-SHUTDOWN"]:
                    return system, kind, choice
    raise ValueError("incomplete Nith source selection")


def compiler():
    native = builder.arm.TARGET if os.uname().machine == "aarch64" else builder.X86
    names = {builder.arm.TARGET: ("QEMU_AARCH64", "qemu-system-aarch64"),
             builder.X86: ("QEMU", "qemu-system-x86_64")}
    for system in (native, *[s for s in builder.SYSTEMS if s != native]):
        if shutil.which(os.environ.get(*names[system])):
            return system
    raise ValueError("Nith selection needs qemu-system-x86_64 or qemu-system-aarch64")


def choose(archive, rows, projects, path, tcg):
    raw = request(path)
    if path.suffix == ".nxsrc":
        matches = [key for key, project in projects.items() if raw == project]
        require(len(matches) == 1, "expected an exact Source Lab project")
        return matches[0]
    system = compiler()
    boot = system + "/" + builder.KERNEL[system]
    base = system + "/options.cpio"

    def extend(image, stream):
        require(builder.x86.sha(image) == rows[base], "Nith compiler checksum mismatch")
        require(stream.tell() % 512 == 0, "unaligned Nith compiler image")
        builder.overlay(stream, {"options.nith": raw}, None)

    with ExitStack() as stack:
        kfd, kernel = portable.memory(archive, boot, stack)
        require(builder.x86.sha(kernel) == rows[boot], "compiler kernel checksum mismatch")
        ifd, initrd = portable.memory(archive, base, stack, extend=extend)
        cmd = builder.command(system, kernel, initrd, tcg)
        cmd[cmd.index("-append") + 1] += " nixith.options-test=1"
        try:
            status = sp.run(cmd, pass_fds=(kfd, ifd), stdin=sp.DEVNULL, stdout=sp.PIPE,
                            stderr=sp.STDOUT, timeout=100 if "tcg" in cmd else 40)
        except sp.TimeoutExpired:
            raise ValueError("Nith source selection timed out") from None
    return verdict(status)


def recipe(archive, rows, kits, key, lock, *, reuse=False):
    system, kind, choice = key
    name = NAMES[kind, choice] + ("-reuse" if reuse else "")
    kit = f"{system}/{name}.zip"
    raw = builder.payload(archive, rows, kit)
    platform, steps, data = builder.select(rows, kits, kit, raw, lock)
    require(platform == system and tuple(step.node for step in steps) == results.NODES[kind, choice],
            "builder does not match the requested project")
    controls = builder.controls(steps, data)
    for control in results.CONTROLS:
        results.verified(controls[control], rows, f"{system}/{kind}/{choice}.{control}")
    return steps, data


def check_all(archive, rows, locks):
    kits = metadata(archive, rows)
    for name in LIMITS:
        if name.endswith(".cpio"):
            raw = builder.payload(archive, rows, name)
            require(raw.startswith(b"070701") and not len(raw) % 512, "invalid builder or selector image")
    for key, lock in locks.items():
        recipe(archive, rows, kits, key, lock)
        if "xxd" in results.NODES[key[1:]]:
            recipe(archive, rows, kits, key, lock, reuse=True)


@dataclass
class Trial:
    key: tuple
    steps: list
    data: dict
    cached: dict

    @property
    def build_count(self):
        return 2 * (len(self.steps) - len(self.cached))

    def plan(self, *, build_only=False):
        system, kind, choice = self.key
        package, flag = ("xxd-render", "c_array") if kind == "variant" else ("xxd-include", "header")
        lines = [f"{system}  {package}  {flag} = {str(choice == 'on').lower()}",
                 "build.lock  SHA-256  " + builder.sha(self.data["build.lock"]),
                 "binary  hello  2.12.3"]
        for step in self.steps:
            action = "reuse " if step.node in self.cached else "build "
            lines.append(f"{action}  {step.filename}  {step.size} bytes  {step.expected}")
        after = "no activation or session" if build_only else "then one temporary UID 1000 session"
        lines.append(f"{self.build_count} disposable build VMs, {after}")
        return "\n".join(lines)

    def build(self, archive, rows, tcg):
        system = self.key[0]
        if len(self.cached) == len(self.steps):
            outputs = builder.controls(self.steps, self.data)
            for step in self.steps:
                print("Reusing verified", step.filename, file=sys.stderr)
                outputs[step.filename] = self.cached[step.node]
        else:
            outputs = builder.reproduce(archive, rows, system, self.steps, self.data, tcg)
        require(set(outputs) == {"build.lock", *results.CONTROLS, *(step.filename for step in self.steps)},
                "unexpected build results")
        expected = builder.controls(self.steps, self.data)
        require(all(outputs[name] == value for name, value in expected.items()), "builder controls changed")
        supplied = {}
        for step in self.steps:
            raw = outputs[step.filename]
            step.verify(raw)
            supplied[step.node] = results.verified(raw, rows, results.package(system, step.node))
        return outputs, supplied


def prepare(archive, rows, locks, key, previous, cache=None):
    kits = metadata(archive, rows)
    cached = cache.available(key) if cache else {}
    if previous:
        other, supplied = results.read(previous, rows, locks)
        require(other[0] == key[0], "cached results belong to a different architecture")
        explicit = {node: supplied[node] for node in results.NODES[key[1:]] if node in supplied}
        require(explicit, "no verified output is shared with this selection")
        cached.update(explicit)
    partial = 0 < len(cached) < len(results.NODES[key[1:]])
    steps, data = recipe(archive, rows, kits, key, locks[key], reuse=partial)
    for step in steps:
        if step.node in cached:
            step.verify(cached[step.node])
            if partial:
                # The signed reuse kit lists a dependency in inputs.tsv. Supply
                # precisely the caller's authenticated bytes under that name.
                require(data.get(step.archive) == cached[step.node], "wrong cached dependency")
                data[step.archive] = cached[step.node]
    return Trial(key, steps, data, cached)


@dataclass(frozen=True)
class Destination:
    fd: int
    name: str
    parent: Path

    @classmethod
    def open(cls, stack, path):
        parent = path.parent.resolve(strict=True)
        require(not any(parent.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix"))
                and path.name not in ("", ".", ".."), "choose a new results directory")
        fd = stack.enter_context(personal.directory(parent))
        dest = cls(fd, path.name, parent)
        require(not os.path.lexists(dest.pinned() / path.name), "choose a new results directory")
        return dest

    def pinned(self):
        require(os.path.samestat(os.fstat(self.fd), self.parent.stat()), "results parent changed")
        return Path(f"/proc/self/fd/{self.fd}")

    def publish(self, files):
        # Keep the original directory open across the build. A renamed parent or a
        # concurrent destination must never redirect output or replace another run.
        with tempfile.TemporaryDirectory(prefix=".nx-trial-", dir=self.pinned()) as tmp:
            stage = Path(tmp) / "complete"
            publish_files(stage, files)
            personal.publish(stage, self.pinned() / self.name)
        os.fsync(self.fd)
