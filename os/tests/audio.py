#!/usr/bin/env python3
"""Check ALSA underrun and recovery on snd_dummy inside diskless Linux 7.4."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

import boot
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench import audio
from tools import image


def measure(serial, stall):
    output = serial.command("/bench/audio 1" + (" --stall" if stall else ""))
    match = re.search(rb"^NIXITH-AUDIO .+$", output, re.M)
    if not match:
        raise RuntimeError(f"missing measurement: {output!r}")
    line = match.group().decode("ascii")
    print(line, flush=True)
    stats = {k: int(v) for k, v in (pair.split("=") for pair in line.split()[1:])}
    expected = dict(seconds=1, forced=int(stall), rate=48000, period=96, buffer=384)
    if not expected.items() <= stats.items() or stats["frames"] < 24000 or stats["elapsed_us"] < 1000000:
        raise RuntimeError("PCM configuration or progress check failed")
    if stats["xruns"] < int(stall) or stats["recoveries"] != stats["xruns"]:
        raise RuntimeError("missing underrun or incomplete recovery")


def exercise(cmd):
    process = sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = boot.Serial(process)
    try:
        serial.wait(b"nixith> ", timeout=30)
        serial.command("sh /bench/audio-setup")
        # A second call must work without attempting a second module insertion.
        serial.command("sh /bench/audio-setup")
        serial.command("! /bench/audio 0")
        measure(serial, stall=False)
        measure(serial, stall=True)
        measure(serial, stall=False)
        serial.send("off")
        output, _ = process.communicate(timeout=10)
        serial.data += output
        if process.returncode or b"NIXITH-SHUTDOWN" not in serial.data or b"Kernel panic" in serial.data:
            raise RuntimeError("unclean VM shutdown")
        print("NIXITH-AUDIO-OK")
    except BaseException:
        print(serial.data.decode(errors="replace"), file=sys.stderr)
        raise
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


def run(directory):
    meta = boot.check(directory)
    version = image.kernel_version(directory / "bzImage")
    if version != meta["kernel"] or meta["system"]["init"] != "ninit":
        raise ValueError("expected Linux 7.4 ninit guest")
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise SystemExit("requires KVM")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        root, overlay, initrd = tmp / "root", tmp / "overlay", tmp / "initrd"
        audio.prepare(root, version)
        image.cpio(root, overlay)
        with initrd.open("xb") as target:
            for path in directory / "initrd", overlay:
                with path.open("rb") as source:
                    shutil.copyfileobj(source, target)
        cmd = boot.machine(directory, False)
        cmd[cmd.index("-initrd") + 1] = initrd
        exercise(cmd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("generation", type=Path)
    run(parser.parse_args().generation)
