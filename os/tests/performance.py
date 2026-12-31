#!/usr/bin/env python3
"""Verify measurements and interruption handling without a guest or network."""
from contextlib import redirect_stdout
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from bench import compare  # noqa: E402
from bench.measurements import percentile, validate  # noqa: E402

results = root / "docs/results"


def archived(name="preempt"):
    return json.loads((results / f"compare-{name}.json").read_bytes())


class Archived(unittest.TestCase):
    def test_interleaving_and_controlled_inputs(self):
        specs = []
        for name in ("fifo", "limited", "burst", "preempt"):
            data = archived(name)
            self.assertEqual(len(validate(data)), 32)
            spec = data["spec"]
            policy = spec["inputs"].pop("nixith.bpf.c")
            spec["inputs"].pop("controller.rs")
            self.assertTrue(all(policy != other for other, _ in specs))
            if specs:
                self.assertEqual(spec, specs[0][1])
            specs.append((policy, spec))

    def test_final_sources(self):
        inputs = archived()["spec"]["inputs"]
        for directory, names in [
            ("bench", ("audio.c", "compile.c", "sample.sh", "workload.nith")),
            ("scheduler", ("controller.rs", "nixith.bpf.c")), ("desktop", ("probe.c",))
        ]:
            for name in names:
                self.assertEqual(hashlib.sha256((root / directory / name).read_bytes()).hexdigest(),
                                 inputs[name], name)

    def test_invalid_sample(self):
        for chain, value in [
            (("case",), "tkg-stock"), (("cpu_percent",), 0.00001), (("cpu_ticks", 1), -3),
            (("frame_ns",), [1] * 239), (("frame_ns", 93), True), (("audio", "xruns"), -1),
            (("audio", "recoveries"), 42), (("audio", "elapsed_us"), 4999999),
            (("compile", "objects"), 79), (("scheduler", "wakeups"), 10 ** 6),
            (("scheduler", "throttled"), True), (("scheduler", "preempt_requests"), 10 ** 8),
            (("scheduler", "normal"), 0), (("scheduler", "missing"), 1)
        ]:
            with self.subTest(chain=chain):
                data = archived()
                parent = data["samples"][1]
                for key in chain[:-1]:
                    parent = parent[key]
                parent[chain[-1]] = value
                with self.assertRaises(ValueError):
                    validate(data, partial=True)

    def test_unequal_guests(self):
        data = archived()
        data["spec"]["guests"]["tkg"]["objects"]["services"] = "0" * 64
        with self.assertRaises(ValueError):
            validate(data)

    def test_order_and_percentile(self):
        data = archived()
        data["samples"].pop()
        with self.assertRaises(ValueError):
            validate(data)
        self.assertEqual(len(validate(data, partial=True)), 31)
        self.assertEqual(percentile(list(range(240, 0, -1)), 0.99), 238)
        with self.assertRaises(ValueError):
            percentile([], 0.99)

    def test_guest_marks(self):
        for bad in ["missing", "x=-1", "x=2 x=3", "x=1.5", "x=1\nTAG x=2"]:
            with self.assertRaises(ValueError):
                compare.marks("TAG " + bad, "TAG")


class Checkpoint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "report"
        self.data = archived()
        self.spec = self.data["spec"]
        self.rows = self.data["samples"]
        self.fake = self.enterContext(patch.object(compare, "sample"))
        self.enterContext(redirect_stdout(io.StringIO()))

    def run_series(self):
        compare.run_cases(self.file, self.spec, {"plain": (), "tkg": ()}, 4)

    def prefix(self, length):
        self.file.write_text(json.dumps(dict(spec=self.spec, samples=self.rows[:length])))

    def test_resume_only_missing_samples(self):
        def replay(policy):
            row = self.rows[self.fake.call_count - 1]
            self.assertTrue(row["case"].endswith("-" + policy))
            if self.fake.call_count == 6:
                raise KeyboardInterrupt
            return {k: v for k, v in row.items() if k != "case"}
        self.fake.side_effect = replay
        with self.assertRaises(KeyboardInterrupt):
            self.run_series()
        self.assertEqual(json.loads(self.file.read_bytes())["samples"], self.rows[:5])
        self.fake.reset_mock()
        self.fake.side_effect = [{k: v for k, v in row.items() if k != "case"}
                                 for row in self.rows[5:16]]
        self.run_series()
        self.assertEqual(self.fake.call_count, 11)
        self.run_series()
        self.assertEqual(self.fake.call_count, 11)
        self.assertEqual(validate(json.loads(self.file.read_bytes())), self.rows[:16])

    def test_mismatch_and_malformed_prefix_never_rewritten(self):
        self.prefix(4)
        other = copy.deepcopy(self.spec)
        other["qemu"] += " changed"
        for spec in (other, self.spec):
            if spec == self.spec:
                self.rows[1]["audio"]["xruns"] = -1
                self.prefix(4)
            before = self.file.read_bytes()
            with self.assertRaises(ValueError):
                compare.run_cases(self.file, spec, {}, 4)
            self.assertEqual(self.file.read_bytes(), before)
            self.fake.assert_not_called()

    def test_symlinks_and_pipes(self):
        target = self.file.with_name("untouched")
        self.file.symlink_to(target)
        with self.assertRaises(ValueError):
            self.run_series()
        self.assertTrue(self.file.is_symlink())
        self.assertFalse(target.exists())
        self.file.unlink()
        os.mkfifo(self.file)
        with self.assertRaises(ValueError):
            self.run_series()
        self.fake.assert_not_called()

    def test_unrelated_file_appears(self):
        def collision(policy):
            self.file.write_bytes(b"other")
            return {k: v for k, v in self.rows[0].items() if k != "case"}
        self.fake.side_effect = collision
        with self.assertRaises(FileExistsError):
            self.run_series()
        self.assertEqual(self.file.read_bytes(), b"other")
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])


if __name__ == "__main__":
    unittest.main()
