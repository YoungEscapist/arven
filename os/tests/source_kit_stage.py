#!/usr/bin/env python3
"""Exercise locked Source Kit staging with existing signed kits, offline."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
from unittest.mock import call, patch, sentinel

from source_case import ARM, FILES, HOST, require
import image
import ram_lab
import source_kit as kit
import source_kit_build as builder
import vm_source_build as guest


CASES = {
    "kits": {
        "component-0": ("xxd",),
        "component-1": ("xxd", "header"),
        "variant-0": ("hex",),
        "variant-1": ("xxd", "c"),
    },
    "reuse": {
        "component-0": (),
        "component-1": ("header",),
        "variant-1": ("c",),
    },
}


class Staged(Exception):
    """Stop once a stage without a supplied result is ready to assemble."""


def receive(input_path, work, system):
    source = work / "checked"
    kit.receive(input_path, source)
    choice, request, files = kit.checked(source, kit.raw(input_path / "build.lock"))
    require(choice.system == system, "wrong kit architecture")
    return source, choice, request, files


def exercise(work, input_root, system, group, architecture, option, nodes):
    name = f"{architecture}-{option}"
    source, choice, request, files = receive(input_root / group / name, work, system)
    steps = builder.reviewed(source, choice)
    base = choice.base
    base_data = None
    if choice.uses_base:
        reuse = input_root / "reuse" / name / "inputs"
        base_data = kit.raw(reuse / steps[0].archive, steps[0].size)
    output = work / "unpublished"
    resolved = work / "resolved"
    expect_resolved = nodes[:1] == ("xxd",) and len(nodes) > 1
    lock = kit.raw(source / "build.lock")
    calls = []

    def assemble(folder, step, args, inputs, inspect, argv, env):
        active = resolved if expect_resolved and step.node != "xxd" else source
        prepared = folder / "prepared"
        root = folder / "root"
        _, expected_argv, fixture, _ = builder.SETUPS[step.node]
        calls.append(call(active, choice, request, "--require-build-lock", active / "build.lock",
                          "--stage-build", step.node, prepared))
        require(args is sentinel.args and inspect == fixture / "inspect" and argv == expected_argv
                and env == step.env, "assembler received different reviewed inputs")
        require({entry.name for entry in prepared.iterdir()} == {"inputs"},
                "unexpected staging contents after moving the store")
        require(inputs == step.inputs(prepared) and not any((root / path).exists()
                for path in ("inputs", "prepared")) and not list((root / "input").iterdir()),
                "unexpected guest input placement")

        tool = base.tool
        out = Path(step.out)
        deps = {tool.name, out.name}
        if step.node in ("header", "c"):
            xxd = Path(step.env["NX_XXD"])
            deps.add(xxd.name)
            require((root / xxd.relative_to("/") / "bin/xxd").is_file()
                    and (root / "etc/nixith/base").read_text() == str(xxd) + "\n",
                    "missing staged xxd dependency")
        store = root / "nix/store"
        require({entry.name for entry in store.iterdir()} == deps and not list((store / out.name).iterdir()),
                "guest store does not contain exactly the direct dependencies and empty output")
        require(image.sha(store / tool.name / "bin/busybox") == ram_lab.BUSYBOX[system],
                "unexpected BusyBox bytes after relocation")
        meta = base.fixture if step.node == "xxd" else active / "meta"
        require(all(kit.raw(root / "meta" / file) == kit.raw(meta / file) for file in FILES),
                "guest metadata differs from reviewed metadata")
        if step.node != "xxd":
            raise Staged
        return sentinel.initrd

    with (patch.object(guest, "assemble", side_effect=assemble) as assemble_call,
          patch.object(guest, "launch", return_value=b"guest fixture") as launch,
          patch.object(builder, "answer", return_value=base_data),
          patch.object(builder, "guest_args", return_value=sentinel.args) as args_call,
          patch.object(builder, "publish") as publish,
          patch.object(kit, "plan", wraps=kit.plan) as plan,
          redirect_stderr(StringIO()), redirect_stdout(StringIO())):
        try:
            builder.build(work, source, choice, request, files, output, False)
        except Staged:
            require(nodes and nodes[-1] != "xxd" and not publish.called, "published before the final stage")
        else:
            require(nodes in ((), ("xxd",)), "missing final stage")
            publish.assert_called_once_with(output, steps, {"xxd": base_data}, choice, lock)

    require(tuple(entry.args[1].node for entry in assemble_call.call_args_list) == nodes,
            "unexpected stage order or cached stage assembled")
    require([entry for entry in plan.call_args_list if "--stage-build" in entry.args] == calls,
            "staging did not use the active kit and exact locked request")
    require(launch.call_count == (2 if "xxd" in nodes else 0)
            and all(entry.args[2] is sentinel.initrd for entry in launch.call_args_list)
            and args_call.call_count == bool(nodes), "unexpected build dispatch")
    require(set(path.name for path in (source / "inputs").iterdir()) == set(files)
            and kit.raw(source / "build.lock") == lock and not output.exists()
            and resolved.is_dir() == expect_resolved, "build changed the original kit or published output")
    if expect_resolved:
        require(kit.raw(resolved / "build.lock") == lock
                and kit.raw(resolved / "inputs" / steps[0].archive, steps[0].size) == base_data,
                "subsequent stage did not use a verified xxd under the original lock")
    print("PASS", system, group, option, ", ".join(nodes) or "cached xxd")


def reject_staging(work, input_path, system):
    source, choice, request, _ = receive(input_path, work, system)
    _, step = builder.reviewed(source, choice)
    tool = step.target.tool.relative_to("/")
    base = Path(step.env["NX_XXD"]).relative_to("/")
    script = Path("inputs") / step.env["NIXITH_SCRIPT_SHA256"]
    plan = kit.plan
    staged_tool = builder.unpack(source, choice, request, "tool", work / "legacy")
    require(image.sha(staged_tool / "bin/busybox") == ram_lab.BUSYBOX[system],
            "legacy stage-input did not produce the reviewed tool")

    def extra(_, path):
        path.touch()

    def link(folder, path):
        # Keep renamed objects outside the inventory being tested.
        moved = folder / "moved"
        path.rename(moved)
        path.symlink_to(moved)

    def change(_, path):
        path.write_bytes(b"changed busybox")

    faults = [
        (extra, "inputs/unexpected"),
        (extra, "nix/store/unexpected"),
        (link, "."),
        (link, "nix"),
        (link, "nix/store"),
        (link, "inputs"),
        (link, tool),
        (link, tool / "bin"),
        (link, tool / "bin/busybox"),
        (link, base),
        (link, base / "bin"),
        (link, base / "bin/xxd"),
        (link, script),
        (change, tool / "bin/busybox"),
    ]
    for index, (operation, item) in enumerate(faults):
        folder = work / f"reject-{index}"
        folder.mkdir()

        applied = []

        def corrupt(*args):
            result = plan(*args)
            operation(folder, args[-1] / item)
            applied.append(item)
            return result

        with patch.object(kit, "plan", side_effect=corrupt), patch.object(guest, "assemble") as assemble:
            try:
                builder.prepare(folder, source, choice, request, step, sentinel.args)
            except (OSError, ValueError):
                require(applied and not assemble.called and not (folder / "root").exists(),
                        "invalid stage was moved into the guest or reached assembly")
            else:
                raise ValueError(f"accepted {operation.__name__} at {item}")
    print("PASS", system, f"{len(faults)} staging refusals and legacy stage-input")


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("input_root", type=Path, help="directory containing the signed kits/ and reuse/ sets")
    input_root = cli.parse_args().input_root
    for architecture, system in (("native", HOST.system), ("arm64", ARM.system)):
        for group, cases in CASES.items():
            for option, nodes in cases.items():
                with tempfile.TemporaryDirectory(prefix="kit-stage-") as folder:
                    exercise(Path(folder).resolve(strict=True), input_root, system, group, architecture, option, nodes)
        with tempfile.TemporaryDirectory(prefix="kit-stage-refusal-") as folder:
            reject_staging(Path(folder).resolve(strict=True), input_root / "reuse" / f"{architecture}-component-1",
                           system)


if __name__ == "__main__":
    main()
