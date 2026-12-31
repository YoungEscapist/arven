#!/usr/bin/env python3
"""Check archived paired measurements and print comparable per-policy summaries."""
import argparse
import json
from pathlib import Path
import statistics

if __package__:
    from .measurements import cases, percentile, summary, validate
else:
    from measurements import cases, percentile, summary, validate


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
