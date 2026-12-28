"""Measure Linux nit verify on a private hello + ripgrep root, using only local inputs.

python3 tests/verify_memory.py --nit target/release/nit [--baseline /path/to/old/nit]
Requires GNU time (TIME_BIN), util-linux prlimit and target/{extended.lock,extended,archives}.
Only the candidate verify runs under the added limit.
"""
import argparse
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parents[1]
TARGET = SOURCE / "target"
LIMIT = 24 << 20
ENV = {"PATH": "", "LC_ALL": "C"}
EXPECTED = b"generation 1 verified, 9 store paths\n"


def prepare(nit, work):
    config, root = work / "config", work / "image"
    config.mkdir(mode=0o700)
    fixtures = SOURCE / "tests/fixtures"
    shutil.copyfile(SOURCE / "catalog/small.tsv", config / "index.tsv")
    for suffix in ("pub", "sig"):
        shutil.copyfile(fixtures / ("demo." + suffix), config / ("index." + suffix))
    inputs = ["--root", root, "--metadata", TARGET / "extended", "--system", "x86_64-linux"]
    subprocess.run([nit, "install", *inputs, "--lock", TARGET / "extended.lock",
                    "--archives", TARGET / "archives", "--index", config / "index.tsv",
                    "--key", config / "index.pub", "--signature", config / "index.sig",
                    "hello", "ripgrep"], env=ENV, check=True, timeout=60, stdout=subprocess.DEVNULL)
    return ["verify", *inputs, "--config", config]


def measure(prlimit, timer, nit, args, limited):
    limits = [f"--as={LIMIT}"] if limited else []
    # Linux may count the parent's RSS at fork as part of a child's high-water mark.
    # GNU time starts nit from a small process, keeping Python out of the samples.
    result = subprocess.run([prlimit, *limits, "--", timer, "-f", "%M", "--", nit, *args],
                            env=ENV, capture_output=True, timeout=60, check=True)
    rss = result.stderr.removesuffix(b"\n")
    if result.stdout != EXPECTED or not rss.isdigit() or not int(rss):
        raise RuntimeError(f"unexpected verify result: {result}")
    return int(rss)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nit", type=Path, default=os.environ.get("NIT", TARGET / "release/nit"))
    parser.add_argument("--baseline", type=Path, help="also measure an older nit without the new limit")
    options = parser.parse_args()
    if sys.platform != "linux" or not os.getuid() or not os.geteuid():
        parser.error("run on Linux as a normal user")
    prlimit = shutil.which("prlimit")
    timer = shutil.which(os.environ.get("TIME_BIN", "time"))
    if not prlimit or not timer:
        parser.error("install util-linux prlimit and GNU time, or set TIME_BIN for the latter")
    programs = {"candidate": options.nit.absolute()}
    if options.baseline:
        programs["baseline"] = options.baseline.absolute()
    samples = {name: [] for name in programs}
    with tempfile.TemporaryDirectory(prefix="nit-verify-") as tmp:
        work = Path(tmp)
        args = prepare(programs["candidate"], work)
        for turn in range(3):
            for name in (reversed(programs) if turn % 2 else programs):
                peak = measure(prlimit, timer, programs[name], args, name == "candidate")
                samples[name].append(peak)
    print(EXPECTED.decode().strip())
    for name, peaks in samples.items():
        limit = "24 MiB" if name == "candidate" else "inherited"
        print(f"{name} RLIMIT_AS={limit}, peak RSS KiB {peaks}, median {statistics.median(peaks)}")


if __name__ == "__main__":
    main()
