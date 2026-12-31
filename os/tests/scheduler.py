#!/usr/bin/env python3
"""Build a test scheduler locally. Only an isolated Linux 7.4 guest runs it."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

import boot
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import image

src = Path(__file__).resolve().parents[1] / "scheduler"


def compile_for_guest(tmp, root):
    bpf_lib = Path(os.environ["BPF_LIB"] if "BPF_LIB" in os.environ else
                   image.run("pkg-config", "--variable=libdir", "libbpf").strip())
    obj = tmp / "nixith.bpf.o"
    clang = os.environ.get("CLANG", "clang")
    rustc = os.environ.get("RUSTC", "rustc")
    # Keep a development toolchain's shared libraries local to the compiler.
    compiler = os.environ.copy()
    if "CLANG_LIB" in compiler:
        compiler["LD_LIBRARY_PATH"] = compiler["CLANG_LIB"]
    sp.run([clang, "-Wall", "-Wextra", "-Werror", "-target", "bpfel", "-mcpu=v3",
            "-g", "-O2", "-c", src / "nixith.bpf.c", "-o", obj],
           check=True, env=compiler, timeout=60)
    guest = root / "scx"
    libs = guest / "lib"
    libs.mkdir(parents=True)
    sp.run([rustc, "-Dwarnings", "--edition", "2021", "-C", "opt-level=s",
            "-L", f"native={bpf_lib}", src / "controller.rs", "-o", guest / "controller"],
           check=True, env={**os.environ, "SCHED_OBJECT": str(obj)}, timeout=60)
    # Inspect the trusted libbpf installation only. Neither ldd nor the host
    # loader is asked to run the controller, even for dependency discovery.
    shared = bpf_lib / "libbpf.so.1"
    shutil.copy(shared, libs / shared.name)
    for line in image.run("ldd", shared).splitlines():
        field = line.strip().split(" (0x", 1)[0].split(" => ")
        if field[0].startswith("linux-vdso."):
            continue
        path, name = Path(field[-1]), Path(field[0]).name
        if not path.is_absolute() or not path.is_file() or name in ("", ".", ".."):
            raise ValueError(f"unresolved libbpf dependency {line}")
        shutil.copy(path, libs / name)
    shutil.copy(image.run("cc", "-print-file-name=libgcc_s.so.1").strip(), libs / "libgcc_s.so.1")
    if not (libs / "ld-linux-x86-64.so.2").is_file():
        raise ValueError("missing guest loader")
    image.run("patchelf", "--set-interpreter", "/scx/lib/ld-linux-x86-64.so.2", guest / "controller")
    shutil.copyfile(src / "check-guest.sh", guest / "check")


def compile_classes(root):
    # Overlay the test service plan and matching ninit in the temporary
    # initramfs. The regular boot files and service image remain untouched.
    units = root / "etc/nixith/services"
    units.parent.mkdir(parents=True)
    image.run(image.nith, "compile", src / "workload.nith", units)
    manager = image.ninit / "build/ninit"
    image.run(manager, "--check", units)
    image.trusted_program(root, manager, "bin/ninit")
    for script in ("worker", "check-classes"):
        shutil.copyfile(src / (script + ".sh"), root / "scx" / script)


def run(directory, tmp, classes=False):
    metadata = boot.check(directory)
    if (metadata["system"]["init"] != "ninit"
            or image.kernel_version(directory / "bzImage") != metadata["kernel"]):
        raise ValueError("expected a Linux 7.4 ninit console image")
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise SystemExit("requires KVM")
    root, overlay, initrd = tmp / "root", tmp / "overlay", tmp / "initrd"
    compile_for_guest(tmp, root)
    if classes:
        compile_classes(root)
    image.cpio(root, overlay)
    with initrd.open("xb") as target:
        for path in directory / "initrd", overlay:
            with path.open("rb") as source:
                shutil.copyfileobj(source, target)
    cmd = boot.machine(directory, False)
    cmd[cmd.index("-initrd") + 1] = initrd
    # Confirm that an ordinary console cannot accidentally enable this test.
    exercise(cmd, guarded=False)
    cmd[cmd.index("-append") + 1] += " nixith.scx=guest-test"
    cmd += ["-smbios", "type=1,product=NixithSchedulerVM"]
    exercise(cmd, guarded=True, classes=classes)


def check_report(result, classes):
    lines = result.splitlines()
    markers = [b"NIXITH-RESTORED orderly 1", b"NIXITH-RESTORED crash 2", b"NIXITH-SCHED-OK"]
    if classes:
        markers.append(b"NIXITH-CLASSES-OK")
    for marker in markers:
        if lines.count(marker) != 1:
            raise RuntimeError(f"missing or duplicate marker {marker!r}")
    # SIGKILL prevents the second controller from printing its statistics.
    reports = 2 if classes else 1
    stats = re.findall(rb"^NIXITH-SCHED-COUNTERS sparse=(\d+) busy=(\d+) "
                       rb"saturated=(\d+) wakeups=(\d+) missing=(\d+)$", result, re.M)
    weights = re.findall(rb"^NIXITH-SCHED-CLASSES background=(\d+) normal=(\d+) "
                         rb"interactive=(\d+) task100=(\d+)$", result, re.M)
    fast = re.findall(rb"^NIXITH-SCHED-WAKE promoted=(\d+) throttled=(\d+) preempt_requests=(\d+)$",
                      result, re.M)
    if (lines.count(b"NIXITH-SCHED-ATTACHED") != reports + 1
            or len(stats) != reports or len(weights) != reports or len(fast) != reports):
        raise RuntimeError("wrong number of scheduler runs or reports")
    for counters, decisions in zip(stats, fast):
        _, _, saturated, wakeups, missing = counters
        promoted, throttled, preempt = map(int, decisions)
        if preempt > promoted or promoted + throttled > int(wakeups):
            raise RuntimeError("inconsistent wakeup accounting")
        if not int(saturated) or not int(wakeups) or int(missing):
            raise RuntimeError("no loaded-queue decisions, no wakeups or dispatch errors")
    if not classes:
        return
    if not int(fast[-1][2]):
        raise RuntimeError("no preemption requests for a background task")
    low, normal, high, task100 = map(int, weights[-1])
    if not min(low, normal, high) or task100 != low + high:
        raise RuntimeError("missing class decisions or unexpected per-task weights")
    samples = re.findall(rb"^NIXITH-CPU-US (\w+) background=(\d+) normal=(\d+) "
                         rb"interactive=(\d+)$", result, re.M)
    if [row[0] for row in samples] != [b"initial", b"swapped"]:
        raise RuntimeError("missing or duplicate CPU sample")
    # Require a margin above jitter in both directions. The three groups have
    # identical numbers of CPU-bound workers. This is not a fixed-share ABI.
    for phase, *durations in samples:
        low, normal, high = map(int, durations)
        if low <= 0 or normal * 10 < low * 11 or high * 10 < normal * 11:
            raise RuntimeError(f"CPU time separation below 10% in {phase!r}: {durations!r}")


def exercise(cmd, guarded, classes=False):
    process = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = boot.Serial(process)
    try:
        serial.wait(b"nixith> ", timeout=30)
        if not guarded:
            result = serial.command("! LD_LIBRARY_PATH=/scx/lib /scx/controller")
            if b"expected the isolated Linux 7.4" not in result:
                raise RuntimeError(f"VM guard failed: {result!r}")
            serial.command('test "$(cat /sys/kernel/sched_ext/enable_seq)" = 0')
            print("NIXITH-SCHED-GUARD-OK")
        else:
            result = serial.command("sh /scx/check" + (" --classes" if classes else ""), timeout=25)
            print(result.decode(errors="replace"))
            check_report(result, classes)
        serial.send("off")
        output, _ = process.communicate(timeout=10)
        serial.data += output
        if process.returncode or b"NIXITH-SHUTDOWN" not in serial.data or b"Kernel panic" in serial.data:
            raise RuntimeError("unclean VM shutdown")
    except BaseException:
        print(serial.data.decode(errors="replace"), file=sys.stderr)
        raise
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("generation", type=Path)
    parser.add_argument("--classes", action="store_true", help="test Nith cpu.weight under contention")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        run(args.generation, Path(work), args.classes)
