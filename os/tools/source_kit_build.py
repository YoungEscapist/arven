"""Reproduce the two reviewed Source Kit recipes in isolated, diskless guests."""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
from types import SimpleNamespace

import personal
import source_kit as kit
from source_build_common import answer, diagnostic, publish_files
from source_case import ARGS, ARM, FILES, LAB, Target, digest, field, require, tsv
import source_components as components
import source_variants as variants

# These are the only guest commands. Never dispatch a supplied builder, name,
# argument list, environment, service declaration or executable on the host.
SETUPS = {
    "xxd": ("xxd-include.nar", ARGS, LAB, "build"),
    "header": ("xxd-header.nar", components.ARGS, components.COMPONENTS, "header"),
    "hex": ("xxd-render.nar", variants.ARGS, variants.VARIANTS, "render"),
    "c": ("xxd-render-c.nar", variants.ARGS, variants.VARIANTS, "render"),
}


@dataclass(frozen=True)
class Step:
    target: Target
    node: str
    out: str
    expected: str
    size: int
    env: dict

    @property
    def filename(self):
        return SETUPS[self.node][0]

    @property
    def archive(self):
        return self.expected.removeprefix("sha256:") + ".nar"

    def verify(self, work, source, choice, data):
        require(len(data) == self.size and field(data) == self.expected,
                "unexpected NAR for " + self.node)
        work.mkdir()
        if self.node == "xxd" and choice.variant:
            # The renderer's intermediate is independently signed as xxd-include.
            kit.verify_base(work, self.target, data)
        else:
            path = work / self.filename
            kit.write(path, data)
            output = kit.verify_output(work, source, choice, path, self.node == "header")
            require(output == tsv([("verified-output", self.node, self.out, self.expected, self.size)]),
                    "signed result differs for " + self.node)

    def inputs(self, source):
        _, _, folder, name = SETUPS[self.node]
        builder = kit.raw(source / "inputs" / self.env["NIXITH_SCRIPT_SHA256"])
        require(builder == kit.raw(folder / "build"), "unreviewed build script")
        files = [(name, builder)]
        if self.node == "xxd":
            body = kit.raw(source / "inputs" / self.env["NIXITH_BODY_SHA256"])
            require(digest(body) == self.env["NIXITH_BODY_SHA256"], "changed xxd source")
            files.append(("xxd", body))
        return files


def reviewed(source, choice):
    """Match the authenticated kit to a local fixture before using any paths."""
    folder = (variants.VARIANTS if choice.variant else components.COMPONENTS) / choice.system
    for name in FILES:
        require(kit.raw(source / "meta" / name) == kit.raw(folder / name),
                "no reviewed guest build for these metadata")
    # Read only trusted local definitions. The Rust recipe parser has already
    # authenticated and validated identical bytes for this exact selection.
    nodes = {}
    for line in kit.raw(folder / "recipe.tsv").decode("ascii").splitlines():
        row = line.split("\t")
        if row[0] == "node":
            _, node, out, expected, size, owner, program = row
            require(Path(out).parent == Path("/nix/store"), "unexpected output location")
            if node == "tool":
                require(out == str(choice.base.tool), "unexpected tool path")
                continue
            require(node in SETUPS and (owner, program) == ("tool", "bin/busybox"),
                    "no reviewed builder for selected output")
            nodes[node] = Step(choice.base, node, out, expected, int(size), {})
        elif row[0] == "env":
            nodes[node].env[row[1]] = row[2]
    base = nodes["xxd"]
    require((base.expected, base.size) == (choice.base.expected, choice.base.size),
            "different base dependency")
    steps = [base] if choice.uses_base else []
    if choice.variant:
        steps.append(nodes["c" if choice.enabled else "hex"])
    elif choice.enabled:
        steps.append(nodes["header"])
    for step in steps:
        require(step.env.get("out") == step.out and step.env.get("PATH") == str(step.target.tool / "bin"),
                "unexpected guest environment")
        if step.node in ("c", "header"):
            require(step.env.get("NX_XXD") == base.out
                    and step.env.get("NIXITH_BASE_NAR_SHA256") == base.expected.removeprefix("sha256:"),
                    "unexpected base dependency")
    return steps


def result_index(steps, lock):
    return tsv([("nit-kit-results-v1", field(lock), len(steps)),
                *((s.node, s.filename, s.out, s.expected, s.size) for s in steps)])


def check(work, source, choice, folder):
    steps = reviewed(source, choice)
    lock = kit.raw(source / "build.lock")
    control = {"build.lock": lock, "options.nith": choice.document,
               "outputs.tsv": result_index(steps, lock)}
    with personal.directory(folder) as fd:
        require(set(os.listdir(fd)) == set(control) | {s.filename for s in steps},
                "expected the complete result set without extra files")
        for name, data in control.items():
            require(personal.read(fd, name, kit.MAX) == data, "result differs from selection: " + name)
        for step in steps:
            data = personal.read(fd, step.filename, step.size)
            step.verify(work / ("check-" + step.node), source, choice, data)
    print("Verified", choice.system, *(s.filename for s in steps))


def publish(target, steps, outputs, choice, lock):
    files = {"options.nith": choice.document, "build.lock": lock,
             "outputs.tsv": result_index(steps, lock)}
    files.update({step.filename: outputs[step.node] for step in steps})
    publish_files(target, files)


def unpack(source, choice, request, node, dest):
    # nit authenticates the NAR again into a private byte snapshot. The
    # returned tree is data for cpio, never a search path for host programs.
    output = kit.plan(source, choice, request, "--require-build-lock", source / "build.lock",
                      "--stage-input", node, dest)
    tree = dest / "object"
    require(not output and stat.S_ISDIR(tree.lstat().st_mode), "unexpected staged tree")
    return tree


def guest_args(choice, tcg):
    arm = choice.system == ARM.system
    ninit = kit.TOOLS / "ninit"
    programs = kit.TOOLS / "aarch64-linux"
    arm_tools = Path(os.environ.get("NIXITH_ARM_TOOLS", programs / "toolchain")).absolute()
    kernel = arm_tools / "kernel/Image" if arm else kit.TOOLS / "bzImage"
    needed = [kernel, ninit, *([programs / "ninit", programs / "nit"] if arm else [])]
    make = "arm64-source-kit-builder" if arm else "source-kit-builder"
    require(all(path.is_file() for path in needed), "prepare the trusted tools with make " + make)
    if arm:
        # arm64_runtime.local_qemu uses the same setting as the library copier.
        os.environ.setdefault("NIXITH_ARM_TOOLS", str(arm_tools))
    return SimpleNamespace(kernel=kernel, ninit=ninit, nit=kit.NIT, nith=kit.NITH, system=choice.system,
                           arm_programs=programs, arm_tools=arm_tools, tcg=tcg)


def dependency(work, source, choice, request, step, data):
    if (source / "inputs" / step.archive).exists():
        return source
    # Keep the received kit intact. With a newly verified dependency the
    # exact same build lock now resolves to a smaller input inventory.
    current = work / "resolved"
    current.mkdir()
    shutil.copytree(source / "meta", current / "meta")
    kit.write(current / "build.lock", kit.raw(source / "build.lock"))
    inputs = current / "inputs"
    shutil.copytree(source / "inputs", inputs)
    kit.write(inputs / step.archive, data)
    _, names = kit.selection(current, choice, request, kit.raw(current / "build.lock"))
    require(step.archive in names, "base output did not become a reachable dependency")
    return current


def staged_executable(tree, name):
    require(all(stat.S_ISDIR(path.lstat().st_mode) for path in (tree, tree / "bin")),
            "unexpected staged directory for " + name)
    executable = tree / "bin" / name
    mode = executable.lstat().st_mode
    require(stat.S_ISREG(mode) and mode & 0o111, "unexpected staged executable " + name)
    return executable


def prepare(work, active, choice, request, step, args):
    """Check the locked input snapshot and assemble a fresh guest tree."""
    import image
    import ram_lab
    import vm_source_build as guest

    prepared = work / "prepared"
    output = kit.plan(active, choice, request, "--require-build-lock", active / "build.lock",
                      "--stage-build", step.node, prepared)
    require(not output, "unexpected build staging output")
    sources = {step.env["NIXITH_SCRIPT_SHA256"]}
    if step.node == "xxd":
        sources.add(step.env["NIXITH_BODY_SHA256"])
    deps = {step.target.tool.name}
    base = None
    if step.node in ("c", "header"):
        base = Path(step.env["NX_XXD"])
        require(base.parent == Path("/nix/store"), "unexpected base path")
        deps.add(base.name)

    store = prepared / "nix/store"
    for path, names in ((prepared, {"nix", "inputs"}), (prepared / "nix", {"store"}),
                        (store, deps), (prepared / "inputs", sources)):
        require(stat.S_ISDIR(path.lstat().st_mode) and {entry.name for entry in path.iterdir()} == names,
                "unexpected staged " + path.name)
    executable = staged_executable(store / step.target.tool.name, "busybox")
    require(image.sha(executable) == ram_lab.BUSYBOX[choice.system], "unexpected guest tool")
    if base is not None:
        staged_executable(store / base.name, "xxd")
    # Step.inputs opens only regular source files and checks their reviewed bytes.
    inputs = step.inputs(prepared)

    # Move only the verified store snapshot into the fresh guest tree.
    root = work / "root"
    root.mkdir()
    (prepared / "nix").rename(root / "nix")
    for folder in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "work", "check", "input", "meta"):
        (root / folder).mkdir(parents=True)
    (root / step.out.lstrip("/")).mkdir()
    (root / "etc/nixith/output").write_text(step.out + "\n")
    (root / "etc/nixith/tool").write_text(str(step.target.tool) + "\n")
    if base is not None:
        (root / "etc/nixith/base").write_text(str(base) + "\n")
    if step.node in ("hex", "c"):
        (root / "etc/nixith/variant").write_text(str(int(step.node == "c")) + "\n")
    # xxd is also the intermediate of the two renderer alternatives. Use
    # the independently pinned base recipe for its separate inspection VM.
    meta = step.target.fixture if step.node == "xxd" else active / "meta"
    for name in FILES:
        raw = kit.raw(meta / name)
        dest = root / "meta" / name
        dest.write_bytes(raw)
        dest.chmod(0o444)
    _, argv, folder, _ = SETUPS[step.node]
    return guest.assemble(work, step, args, inputs, folder / "inspect", argv, step.env)


def reproduce(work, active, choice, request, step, args):
    import vm_source_build as guest
    folder = work / step.node
    folder.mkdir()
    initrd = prepare(folder, active, choice, request, step, args)
    first = None
    for attempt in (1, 2):
        print(f"Building {step.node} for {choice.system} in disposable guest {attempt}/2", file=sys.stderr)
        try:
            serial = guest.launch(folder, args, initrd)
        except (sp.CalledProcessError, sp.TimeoutExpired) as exc:
            detail = diagnostic(exc.stdout)
            raise ValueError(f"{step.node} guest failed or timed out\n{detail}") from exc
        try:
            result = answer(serial, step)
        except ValueError as exc:
            raise ValueError(f"{exc}\n{diagnostic(serial)}") from exc
        step.verify(folder / f"verified-{attempt}", active, choice, result)
        if first is None:
            first = result
        else:
            require(first == result, "independent builds differ for " + step.node)
    return first


def build(work, source, choice, request, files, target, tcg):
    steps = reviewed(source, choice)
    outputs = {}
    active = source
    args = None
    # Limit the more permissive mask to guest tree construction inside the
    # launcher's private 0700 temporary directory. Result files stay 0400.
    previous = os.umask(0o022)
    try:
        for i, step in enumerate(steps):
            if step.archive in files:
                require(step.node == "xxd", "only the reviewed base can be supplied already built")
                data = kit.raw(active / "inputs" / step.archive, step.size)
                step.verify(work / "cached", active, choice, data)
                print("Reusing authenticated xxd-include", file=sys.stderr)
            else:
                if args is None:
                    args = guest_args(choice, tcg)
                data = reproduce(work, active, choice, request, step, args)
            outputs[step.node] = data
            if step.node == "xxd" and i + 1 < len(steps):
                active = dependency(work, active, choice, request, step, data)
    finally:
        os.umask(previous)
    publish(target, steps, outputs, choice, kit.raw(source / "build.lock"))
    print("Saved", choice.system, *(s.filename for s in steps))
