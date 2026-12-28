#!/usr/bin/env python3
"""Check archived paired measurements and print comparable per-policy summaries."""
import argparse
import json
import math
from pathlib import Path
import statistics

from compare import cases, orders, percentile, require, summary


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def validate(data):
    spec, rows = data["spec"], data["samples"]
    require(spec["format"] == "nixith-comparison-1" and spec["vcpus"] == 2 and
            spec["ram_mib"] == 640, "wrong experimental setup")
    a, b = (spec["guests"][k] for k in ("plain", "tkg"))
    require(a["kernel"] == "7.4.0" and b["kernel"] == "7.4.0-tkg" and a["lock"] == b["lock"]
            and a["system"] == b["system"] and a["system"]["desktop"] == "iwc"
            and a["system"]["init"] == "ninit" and set(a["objects"]) == set(b["objects"])
            and {k for k in a["objects"] if a["objects"][k] != b["objects"][k]}
            == {"boot", "kernel"}, "comparison inputs differ")
    require(rows and len(rows) % 16 == 0, "missing or unbalanced rounds")
    for idx, row in enumerate(rows):
        require(row["case"] == cases[orders[(idx // 4) % 4][idx % 4]], "incorrect run order")
        frames = row["frame_ns"]
        ticks = row["cpu_ticks"]
        require(len(frames) == 240 and all(integer(t, 1) for t in frames), "bad frame samples")
        require(len(ticks) == 8 and all(integer(t) for t in ticks) and sum(ticks) > 0,
                "bad CPU ticks")
        busy = 100 * sum(ticks[k] for k in (0, 1, 2, 5, 6)) / sum(ticks)
        require(math.isclose(row["cpu_percent"], busy), "incorrect CPU measurement")
        sound, build = row["audio"], row["compile"]
        require(sound["seconds"] == 5 and sound["rate"] == 48000 and sound["period"] == 96
                and sound["buffer"] == 384 and sound["forced"] == 0 and integer(sound["xruns"])
                and sound["xruns"] == sound["recoveries"] and integer(sound["frames"], 1)
                and integer(sound["elapsed_us"], 5000000), "invalid PCM result")
        require(build["workers"] == 4 and build["objects"] == 80 and integer(build["wall_us"], 1)
                and integer(build["cpu_us"], 1), "invalid build result")
        if row["case"].endswith("-scx"):
            stats = row["scheduler"]
            require(stats["missing"] == 0 and integer(stats["background"], 1) and
                    integer(stats["interactive"], 1) and integer(stats["wakeups"], 1),
                    "invalid policy result")
            if "promoted" in stats:
                require(integer(stats["promoted"], 1) and integer(stats["throttled"]) and
                        stats["promoted"] + stats["throttled"] <= stats["wakeups"],
                        "invalid wakeup accounting")
        else:
            require("scheduler" not in row, "unexpected policy")
    return rows


def show(path):
    rows = validate(json.loads(path.read_text()))
    print(path.name)
    summary(rows)
    for case in cases:
        group = [s for s in rows if s["case"] == case]
        p99 = [percentile(s["frame_ns"], .99) / 1e6 for s in group]
        times = [s["compile"]["wall_us"] / 1e6 for s in group]
        count = sum(t > 20_000_000 for s in group for t in s["frame_ns"])
        print(f"{case:12} p99 by run {min(p99):.3f}..{max(p99):.3f} ms "
              f"median={statistics.median(p99):.3f} ms >20ms={count} "
              f"build={min(times):.3f}..{max(times):.3f}s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    for file in parser.parse_args().reports:
        show(file)
