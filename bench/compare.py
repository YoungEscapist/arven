#!/usr/bin/env python3
"""Measure four Linux 7.4 guest configurations under identical fixed work."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess as sp
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
src = root / "bench"
sys.path.insert(0, str(root / "tests"))
sys.path.insert(0, str(root))
import boot  # noqa: E402
import scheduler  # noqa: E402
from bench import audio  # noqa: E402
from kernel import build as kernel  # noqa: E402
from tools import image  # noqa: E402

cases = ("plain-stock", "plain-scx", "tkg-stock", "tkg-scx")
# Balanced Latin square. Each case appears once in every position and
# immediately precedes each of the other cases once per four rounds.
orders = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))


def require(ok, why):
    if not ok:
        raise ValueError(why)


def bundle(tmp, overlay):
    """Bundle actual GCC and GNU as. Preprocess the C adapter once on the host."""
    target = overlay / "bench"
    target.mkdir(parents=True, exist_ok=True)
    cc = os.environ.get("CC", "cc")
    cc1 = Path(image.run(cc, "-print-prog-name=cc1").strip()).resolve(strict=True)
    assembler = Path(shutil.which(os.environ.get("AS", "as"))).resolve(strict=True)
    source = image.ninit / "ninit/linux.c"
    sp.run([cc, "-E", "-O2", "-P", source, "-o", target / "linux.i"], check=True, timeout=30)
    driver = tmp / "driver"
    sp.run([cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", src / "compile.c",
            "-o", driver], check=True, timeout=30)
    for tool, name in ((cc1, "cc1"), (assembler, "as"), (driver, "compile")):
        image.trusted_program(overlay, tool, "bench/" + name, runtime="compiler")
    obj = tmp / "linux.o"
    assembly = tmp / "linux.s"
    sp.run([cc1, "-quiet", "-O2", "-frandom-seed=nixith", "-fpreprocessed",
            "linux.i", "-o", assembly], cwd=target, check=True, timeout=30)
    sp.run([assembler, "-o", obj, assembly], cwd=target, check=True, timeout=30)
    expected = image.sha(obj)
    (target / "checksums").write_text("".join(
        f"{expected}  /tmp/bench-{i}.o\n" for i in range(4)))
    shutil.copyfile(src / "sample.sh", target / "sample")
    project = tmp / "project"
    shutil.copytree(root / "configs/console", project)
    shutil.copyfile(src / "workload.nith", project / "workload.nith")
    entry = project / "iwc.nith"
    with entry.open("a") as out:
        out.write('\nimport "workload.nith"\n')
    units = overlay / "etc/nixith/services"
    units.parent.mkdir(parents=True)
    image.run(image.nith, "compile", entry, units)
    image.run(image.ninit / "build/ninit", "--check", units)
    scheduler.compile_for_guest(tmp, overlay)
    return dict(compiler=image.run(cc, "-dumpfullversion").strip(), cc1=image.sha(cc1),
                assembler=image.sha(assembler), source=image.sha(source),
                preprocessed=image.sha(target / "linux.i"), object=expected)


def inputs(directory):
    meta, settings = {}, {}
    for variant, version in (("plain", "7.4.0"), ("tkg", "7.4.0-tkg")):
        path = directory / variant
        config = path / "config"
        record = json.loads((path / "provenance.json").read_text())
        info = image.validate(path / "iwc")
        require(record["source"] == kernel.pins[kernel.archive] and
                record["config"] == image.sha(config) and
                record["release"] == version == info["kernel"] and
                record["kernel"] == info["objects"]["kernel"] == image.sha(path / "bzImage"),
                "kernel metadata inconsistent")
        patches = {name: digest for name, digest in kernel.pins.items() if name != kernel.archive}
        require(record["patches"] == (patches if variant == "tkg" else {}),
                "unexpected kernel patches")
        require(info["system"]["init"] == "ninit" and info["system"]["desktop"] == "iwc",
                "expected an IWC ninit guest")
        kernel.config_check(config, variant == "tkg")
        settings[variant] = kernel.options(config)
        meta[variant] = info
    a, b = settings.values()
    require({k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
            == {"CONFIG_LOCALVERSION", "CONFIG_ZENIFY"}, "unequal kernel settings")
    a, b = meta.values()
    require(a["system"] == b["system"] and a["lock"] == b["lock"] and
            {k for k in a["objects"] if a["objects"][k] != b["objects"][k]} == {"boot", "kernel"},
            "unexpected userspace changes")
    return meta


def marks(text, tag):
    found = re.findall("^" + tag + r" (.+)$", text, re.M)
    require(len(found) == 1, f"expected one {tag}")
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", found[0])}


def parse(text, policy):
    require("NIXITH-SAMPLE-OK" in text.splitlines(), "incomplete sample")
    lines = re.findall(r"^NIXITH-INTERVALS ([0-9 ]+)$", text, re.M)
    require(len(lines) == 1, "missing frame times")
    frames = list(map(int, lines[0].split()))
    require(len(frames) == 240 and min(frames) > 0 and
            "NIXITH-FRAME uid=1000 outputs=1 frames=241 " in text, "missing frame callbacks")
    sound = marks(text, "NIXITH-AUDIO")
    require(sound["rate"] == 48000 and sound["period"] == 96 and sound["buffer"] == 384
            and sound["seconds"] == 5 and not sound["forced"] and sound["frames"] > 0
            and sound["xruns"] == sound["recoveries"], "incomplete PCM run")
    build = marks(text, "NIXITH-COMPILE")
    require(build["workers"] == 4 and build["objects"] == 80 and build["cpu_us"] > 0
            and build["wall_us"] > 0, "incomplete build")
    times = re.findall(r"^cpu +([0-9 ]+)$", text, re.M)
    require(len(times) == 2, "missing /proc/stat snapshots")
    before, after = [list(map(int, row.split()))[:8] for row in times]
    # Do not double-count guest and guest_nice or count steal as work done.
    delta = [y - x for x, y in zip(before, after)]
    require(len(delta) == 8 and min(delta) >= 0 and sum(delta), "invalid CPU sample")
    busy = sum(delta[i] for i in (0, 1, 2, 5, 6))
    result = dict(frame_ns=frames, audio=sound, compile=build, cpu_ticks=delta,
                  cpu_percent=100 * busy / sum(delta))
    if policy == "scx":
        counters = marks(text, "NIXITH-SCHED-COUNTERS")
        classes = marks(text, "NIXITH-SCHED-CLASSES")
        require(not counters["missing"] and classes["interactive"] and classes["background"],
                "missing CPU classes or invalid scheduler decisions")
        wakes = marks(text, "NIXITH-SCHED-WAKE")
        require(0 < wakes["promoted"] <= counters["wakeups"]
                and wakes["promoted"] + wakes["throttled"] <= counters["wakeups"],
                "invalid fast wakeup count")
        result["scheduler"] = {**counters, **classes, **wakes}
    else:
        require("NIXITH-SCHED-ATTACHED" not in text, "unexpected policy")
    return result


def percentile(values, p):
    if not values or not 0 < p <= 1:
        raise ValueError("invalid percentile")
    return sorted(values)[math.ceil(p * len(values)) - 1]


def sample(directory, initrd, policy):
    cmd = boot.machine(directory, False)
    require(cmd[cmd.index("-accel") + 1] == "kvm", "this experiment requires KVM")
    cmd[cmd.index("-initrd") + 1] = initrd
    cmd[cmd.index("-append") + 1] += " nixith.scx=guest-test"
    cmd += ["-smbios", "type=1,product=NixithSchedulerVM"]
    proc = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = boot.Serial(proc)
    try:
        serial.wait(b"nixith> ")
        serial.command(f'test "$(uname -r)" = "{image.kernel_version(directory / "bzImage")}"')
        output = serial.command("sh /bench/sample " + policy, timeout=30)
        result = parse(output.decode(), policy)
        serial.send("off")
        output, _ = proc.communicate(timeout=10)
        serial.data += output
        require(not proc.returncode and b"NIXITH-SHUTDOWN" in serial.data
                and b"Kernel panic" not in serial.data, "unclean VM shutdown")
        return result
    except BaseException:
        print(serial.data.decode(errors="replace")[-5500:], file=sys.stderr)
        raise
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


def prepare(directory, tmp, meta):
    overlay = tmp / "overlay"
    signature = bundle(tmp, overlay)
    cmds = {}
    common = tmp / "common.cpio"
    image.cpio(overlay, common)
    module_path = os.environ.get("MODULES")
    try:
        for variant in ("plain", "tkg"):
            # These comparison kernels both have the dummy PCM built in.
            os.environ["MODULES"] = str(directory / variant / "modules")
            overlay = tmp / (variant + '-audio')
            audio.prepare(overlay, meta[variant]["kernel"])
            require(not (overlay / "bench/audio-modules").read_bytes(),
                    "the comparison expects the built-in dummy PCM")
            extra = tmp / (variant + ".cpio")
            image.cpio(overlay, extra)
            initrd = tmp / (variant + ".initrd")
            path = directory / variant / "iwc"
            with initrd.open("xb") as dst:
                for file in (path / "initrd", common, extra):
                    with file.open("rb") as stream:
                        shutil.copyfileobj(stream, dst)
            cmds[variant] = (path, initrd)
    finally:
        if module_path is None:
            os.environ.pop("MODULES", None)
        else:
            os.environ["MODULES"] = module_path
    return signature, cmds


def summary(samples):
    for case in cases:
        rows = [s for s in samples if s["case"] == case]
        if not rows:
            continue
        delays = [t for row in rows for t in row["frame_ns"]]
        print(f"{case:12} n={len(rows)} p99={percentile(delays, .99)/1e6:.3f} ms "
              f"xruns={sum(r['audio']['xruns'] for r in rows)} "
              f"cpu={statistics.median(r['cpu_percent'] for r in rows):.2f}% "
              f"build={statistics.median(r['compile']['wall_us'] for r in rows)/1e6:.3f}s",
              flush=True)


def execute(directory, dest, rounds):
    require(1 <= rounds <= 16, "choose 1 to 16 rounds")
    meta = inputs(directory)
    with tempfile.TemporaryDirectory() as work:
        signature, cmds = prepare(directory, Path(work), meta)
        spec = dict(format="nixith-comparison-1", guests=meta, compiler=signature, vcpus=2, ram_mib=640,
                    qemu=image.run(os.environ.get("QEMU", "qemu-system-x86_64"),
                                   "--version").splitlines()[0],
                    inputs={p.name: image.sha(p) for p in (src / "compile.c", src / "sample.sh",
                            src / "workload.nith", src / "audio.c", root / "scheduler/controller.rs",
                            root / "scheduler/nixith.bpf.c", root / "desktop/probe.c")})
        if dest.exists():
            saved = json.loads(dest.read_text())
            require(saved["spec"] == spec and not dest.is_symlink(),
                    "different comparison inputs, choose a new destination")
            samples = saved["samples"]
        else:
            samples = []
        order = [cases[i] for n in range(rounds) for i in orders[n % 4]]
        require([r["case"] for r in samples] == order[:len(samples)] and len(samples) <= len(order),
                "inconsistent sample order or count")
        for idx in range(len(samples), len(order)):
            case = order[idx]
            variant, policy = case.split("-")
            print(f"{idx+1}/{len(order)} {case}", flush=True)
            data = sample(*cmds[variant], policy)
            samples.append(dict(case=case, **data))
            with tempfile.NamedTemporaryFile(mode="w", dir=dest.parent, delete=False) as out:
                json.dump(dict(spec=spec, samples=samples), out, separators=(",", ":"), sort_keys=True)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
            os.replace(out.name, dest)
            summary(samples[-1:])
        summary(samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernels", type=Path, help="directory with plain/{config,iwc,...} and tkg/...")
    parser.add_argument("file", type=Path, help="new report or a matching partial report")
    parser.add_argument("--rounds", default=4, type=int)
    args = parser.parse_args()
    execute(args.kernels.resolve(), args.file, args.rounds)
