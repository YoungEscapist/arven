"""Reproduce the two-run System r5 ls comparison from the published TSV."""
import argparse
from math import ceil
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / "docs/results/workstation-7.4/ls.tsv"
SIZES = (8, 128, 512, 1024, 2048, 8192)
NAMES = ("busybox", "uutils")
COLUMNS = "run\tworkload\titeration\timplementation\telapsed_ns\tpeak_RSS_KiB"


def read_samples(text):
    lines = iter(text.splitlines())
    if next(lines, None) != COLUMNS:
        raise ValueError("unexpected ls table header")
    rows = {}
    for run in (1, 2):
        for size in SIZES:
            for index in range(1, 22):
                for name in NAMES if index % 2 else reversed(NAMES):
                    cols = next(lines, "").split("\t")
                    if len(cols) != 6 or cols[:4] != [str(run), f"ls_{size}_files", str(index), name]:
                        raise ValueError("incomplete or reordered ls samples")
                    if not all(s.isascii() and s.isdigit() and 0 < int(s) < 2**63 for s in cols[4:]):
                        raise ValueError("invalid ls time or RSS")
                    rows[run, size, index, name] = (int(cols[4]), int(cols[5]))
    if next(lines, None) is not None:
        raise ValueError("extra ls samples")
    return rows


def summary(rows, size, runs=(1, 2)):
    pairs = [[rows[run, size, index, name] for name in NAMES] for run in runs for index in range(1, 22)]
    metrics = {}
    for name, measurements in zip(NAMES, zip(*pairs)):
        times = sorted(ns for ns, rss in measurements)
        metrics[name] = (statistics.median(times) / 1e6,
                         times[ceil(0.95 * len(times)) - 1] / 1e6,
                         max(rss for ns, rss in measurements))
    return metrics, sum(u[0] < b[0] for b, u in pairs)


def number(n):
    return f"{n:,}".replace(",", " ") if isinstance(n, int) else f"{n:.3f}".replace(".", ",")


def markdown(rows):
    for size in SIZES:
        stats, wins = summary(rows, size)
        values = [number(n) for pair in zip(*stats.values()) for n in pair]
        yield "| " + " | ".join([number(size), *values, str(wins)]) + " |"


def chart(rows):
    groups = []
    for key, title, unit, position in (("median", "Медиана времени", "мс", 0),
                                       ("tail", "95-й процентиль времени", "мс", 1),
                                       ("rss", "Максимум RSS", "КиБ", 2)):
        data = {n: summary(rows, n)[0] for n in SIZES}
        maximum = max(pair[position] for stats in data.values() for pair in stats.values())
        groups.append(f'<section class="{key}"><h2>{title}, {unit}</h2>')
        for size, stats in data.items():
            groups.append(f'<div class="row"><strong>{number(size)}</strong><div>')
            for name, pair in stats.items():
                label = "BusyBox" if name == "busybox" else name
                value = pair[position]
                width = value * 100 / maximum
                groups.append(f'<div class="series {name}"><span>{label}</span>'
                              f'<div class="rail" aria-hidden="true"><div style="width:{width:.4f}%"></div></div>'
                              f'<b>{number(value)}</b></div>')
            groups.append("</div></div>")
        groups.append("</section>")
    return "\n".join(groups)


def render(rows):
    template = (ROOT / "tools/listing_report.html").read_text(encoding="utf-8")
    if template.count("<!--CHART-->") != 1:
        raise ValueError("invalid chart template")
    return template.replace("<!--CHART-->", chart(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--html", action="store_true", help="print the offline chart instead of Markdown rows")
    options = parser.parse_args()
    samples = read_samples(TABLE.read_text(encoding="ascii"))
    print(render(samples) if options.html else "\n".join(markdown(samples)))
