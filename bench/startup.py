#!/usr/bin/env python3
"""Measure four existing Linux 7.4.0 images in rotating order on one KVM host."""
import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess as sp
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import boot  # noqa: E402

RELEASE = "7.4.0"
PROFILES = {
    "ninit": ("ninit", "console"),
    "dinit": ("dinit", "console"),
    "iwc": ("ninit", "iwc"),
    "dwr-rattle": ("ninit", "dwr-rattle"),
}
ROUNDS = 5


def schedule():
    names = list(PROFILES)
    for i in range(ROUNDS):
        offset = i % len(names)
        yield from names[offset:] + names[:offset]


def inputs(root):
    hashes = {}
    for name, (manager, desktop) in PROFILES.items():
        meta = boot.check(root / name)
        if (meta["kernel"], meta["system"]["init"], meta["system"]["desktop"]) != (
                RELEASE, manager, desktop):
            raise ValueError(f"{name}: wrong profile or kernel")
        hashes[name] = {key: meta[key] for key in ("initrd", "lock")}
        hashes[name]["kernel"] = meta["objects"]["kernel"]
    for field in ("kernel", "lock"):
        if len({item[field] for item in hashes.values()}) != 1:
            raise ValueError(f"all profiles must have the same {field}")
    return hashes


def check_run(name, report):
    manager, desktop = PROFILES[name]
    if (report["release"], report["init"], report["desktop"]) != (RELEASE, manager, desktop):
        raise ValueError(f"{name}: mismatched result")
    metrics = ["tty_guest_s", "tty_host_s", "used_at_console_kib"]
    if desktop == "console":
        metrics += ["network_guest_s", "network_host_s"]
        if report["network_host_s"] < report["tty_host_s"]:
            raise ValueError("network started before console")
        second = "network_guest_s"
    else:
        metrics += ["frame_guest_s", "used_at_desktop_kib"]
        if report["network_host_s"] is not None or "network_guest_s" in report:
            raise ValueError("unexpected network on desktop")
        second = "frame_guest_s"
    if report[second] < report["tty_guest_s"]:
        raise ValueError("guest clock moved backwards")
    if any(not math.isfinite(report[k]) or report[k] <= 0 for k in metrics):
        raise ValueError("invalid timing or memory reading")
    return {"profile": name, **{k: report[k] for k in metrics}}


def summarize(rows):
    if [row["profile"] for row in rows] != list(schedule()):
        raise ValueError("incomplete or reordered sample")
    print("profile metric median min max")
    for name in PROFILES:
        group = [row for row in rows if row["profile"] == name]
        for metric in group[0]:
            if metric == "profile":
                continue
            values = [row[metric] for row in group]
            print(name, metric, median(values), min(values), max(values))


def measure(root):
    hashes = inputs(root)
    cmd = boot.machine(root / "ninit", True)
    if cmd[cmd.index("-accel") + 1] != "kvm":
        raise RuntimeError("requires access to /dev/kvm")
    result = {
        "start_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kernel": RELEASE,
        "qemu": sp.check_output([cmd[0], "--version"], text=True, timeout=5).splitlines()[0],
        "accel": "kvm",
        "cpu": cmd[cmd.index("-cpu") + 1],
        "vcpus": int(cmd[cmd.index("-smp") + 1]),
        "memory_mib": int(cmd[cmd.index("-m") + 1]),
        "sha256": hashes,
        "runs": [],
    }
    if result["vcpus"] != 2 or result["cpu"] != "host" or result["memory_mib"] != 640:
        raise ValueError("unexpected VM configuration")
    for name in schedule():
        print(f"Booting {name}", flush=True)
        report = boot.boot(root / name, network=PROFILES[name][1] == "console")
        result["runs"].append(check_run(name, report))
    if inputs(root) != hashes:
        raise RuntimeError("inputs changed during measurement")
    result["end_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="contains ninit, dinit, iwc and dwr-rattle")
    parser.add_argument("output", type=Path, help="new file for raw JSON")
    args = parser.parse_args()
    if os.getuid() == 0:
        parser.error("run as a regular KVM user")
    if os.path.lexists(args.output):
        parser.error("choose a new output file")
    data = measure(args.directory)
    summarize(data["runs"])
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(data, file, allow_nan=False, separators=(",", ":"), indent=1)
        file.write("\n")
