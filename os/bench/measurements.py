"""Common schema, order and calculations for fresh and archived trials."""
import math
import re
import statistics

cases = ("plain-stock", "plain-scx", "tkg-stock", "tkg-scx")
# Balanced Latin square. Each case appears once in every position and
# immediately precedes each of the other cases once per four rounds.
orders = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))


def require(ok, why):
    if not ok:
        raise ValueError(why)


def percentile(values, p):
    if not values or not 0 < p <= 1:
        raise ValueError("invalid percentile")
    return sorted(values)[math.ceil(p * len(values)) - 1]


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


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def hashes(items, names):
    return set(items) == set(names) and all(
        isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
        for value in items.values())


def validate(data, *, partial=False):
    """Allow an unfinished prefix only for a matching resumable experiment."""
    try:
        return _validate(data, partial)
    except (AttributeError, KeyError, TypeError, OverflowError) as error:
        raise ValueError(f"malformed measurement: {error}") from error


def _validate(data, partial):
    require(set(data) == {"spec", "samples"}, "unknown report fields")
    spec, rows = data["spec"], data["samples"]
    require(spec["format"] == "nixith-comparison-1" and spec["vcpus"] == 2 and
            spec["ram_mib"] == 640, "wrong experimental setup")
    require(set(spec["guests"]) == {"plain", "tkg"} and
            hashes(spec["inputs"], ("audio.c", "compile.c", "controller.rs", "nixith.bpf.c",
                                    "probe.c", "sample.sh", "workload.nith")),
            "invalid experiment inputs")
    compiler = spec["compiler"]
    require(compiler["compiler"] and spec["qemu"] and
            hashes({k: v for k, v in compiler.items() if k != "compiler"},
                   ("cc1", "assembler", "object", "preprocessed", "source")),
            "invalid compiler inputs")
    a, b = (spec["guests"][k] for k in ("plain", "tkg"))
    for guest in (a, b):
        require(guest["format"] == "nixith-generation-1" and
                hashes(guest["objects"], ("boot", "desktop", "etc", "kernel", "packages", "services"))
                and hashes({k: guest[k] for k in ("lock", "initrd")}, ("lock", "initrd")),
                "invalid guest metadata")
    require(a["kernel"] == "7.4.0" and b["kernel"] == "7.4.0-tkg" and a["lock"] == b["lock"]
            and a["system"] == b["system"] and a["system"]["desktop"] == "iwc"
            and a["system"]["init"] == "ninit" and set(a["objects"]) == set(b["objects"])
            and {k for k in a["objects"] if a["objects"][k] != b["objects"][k]}
            == {"boot", "kernel"}, "comparison inputs differ")
    require(isinstance(rows, list) and 0 < len(rows) <= 64 and (partial or len(rows) % 16 == 0),
            "missing or unbalanced rounds")
    fields = None
    for idx, row in enumerate(rows):
        require(row["case"] == cases[orders[(idx // 4) % 4][idx % 4]], "incorrect run order")
        frames = row["frame_ns"]
        ticks = row["cpu_ticks"]
        require(isinstance(frames, list) and len(frames) == 240 and all(integer(t, 1) for t in frames), "bad frame samples")
        require(isinstance(ticks, list) and len(ticks) == 8 and all(integer(t) for t in ticks) and sum(ticks) > 0,
                "bad CPU ticks")
        busy = 100 * sum(ticks[k] for k in (0, 1, 2, 5, 6)) / sum(ticks)
        require(type(row["cpu_percent"]) in (int, float) and math.isclose(row["cpu_percent"], busy),
                "incorrect CPU measurement")
        sound, build = row["audio"], row["compile"]
        require(all(integer(x) for x in (*sound.values(), *build.values())), "invalid task counters")
        require(sound["seconds"] == 5 and sound["rate"] == 48000 and sound["period"] == 96
                and sound["buffer"] == 384 and sound["forced"] == 0 and integer(sound["xruns"])
                and sound["xruns"] == sound["recoveries"] and integer(sound["frames"], 1)
                and integer(sound["elapsed_us"], 5000000), "invalid PCM result")
        require(build["workers"] == 4 and build["objects"] == 80 and integer(build["wall_us"], 1)
                and integer(build["cpu_us"], 1), "invalid build result")
        if row["case"].endswith("-scx"):
            stats = row["scheduler"]
            if fields is None:
                fields = set(stats)
            require(set(stats) == fields and all(integer(x) for x in stats.values()),
                    "inconsistent scheduler counters")
            count = stats["sparse"] + stats["busy"] + stats["saturated"]
            require(count == stats["background"] + stats["normal"] + stats["interactive"] and
                    stats["task100"] <= stats["background"] + stats["interactive"] and
                    stats["wakeups"] <= count, "inconsistent enqueue totals")
            require(stats["missing"] == 0 and integer(stats["background"], 1) and
                    integer(stats["interactive"], 1) and integer(stats["wakeups"], 1),
                    "invalid policy result")
            require(("promoted" in stats) == ("throttled" in stats),
                    "incomplete wakeup accounting")
            if "preempt_requests" in stats:
                require(stats["preempt_requests"] <= stats["promoted"], "invalid preemption count")
            if "promoted" in stats:
                require(integer(stats["promoted"], 1) and integer(stats["throttled"]) and
                        stats["promoted"] + stats["throttled"] <= stats["wakeups"],
                        "invalid wakeup accounting")
        else:
            require("scheduler" not in row, "unexpected policy")
    return rows
