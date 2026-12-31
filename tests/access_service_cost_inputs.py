#!/usr/bin/env python3
"""Check timing protocol boundaries, refusal modes, and retained numeric rows."""
from argparse import Namespace
import csv
from pathlib import Path
import tempfile
import unittest

import vm_access_service_cost as bench

PAIR = b"example-canary", b"sample-record"


def trace(kind="paired"):
    rows = [f"NX-SERVICE-COST start {kind} 17",
            "NX-SERVICE-COST sample 1 72312381 34",
            "NX-SERVICE-COST sample 2 67356413 51"]
    if kind == "paired":
        rows += [f"NX-SERVICE-COST batch {i} 69632 311227 1982123" for i in range(1, 23)]
    return rows + ["NX-SERVICE-COST complete", "NIXITH-SHUTDOWN"]


def read(rows, kind="paired", count=2):
    return bench.parse(("\r\n".join(rows) + "\r\n").encode("ascii"), kind, count, PAIR)


class ServiceCost(unittest.TestCase):
    def test_exact_order_and_count(self):
        for kind in ("paired", "rust"):
            rows = trace(kind)
            actions, batches = read(rows, kind)
            self.assertEqual(actions, [(72312381, 17, 34), (67356413, 17, 51)])
            self.assertEqual(batches, [(69632, 311227, 1982123)] * (22 if kind == "paired" else 0))
            for i in range(len(rows)):
                with self.assertRaises(ValueError):
                    read(rows[:i] + rows[i+1:], kind)
            for bad in (rows[::-1], rows + rows, rows[:1] + rows[2:3] + rows[1:2] + rows[3:],
                        rows + ["ninit: nx-verifier failed"], ["panicked at src"] + rows, rows + ["NX-PAIRED mismatch"]):
                with self.assertRaises(ValueError):
                    read(bad, kind)
        with self.assertRaises(ValueError):
            read(trace("rust"))
        with self.assertRaises(ValueError):
            read(trace(), "sudo-rs")
        with self.assertRaises(ValueError):
            read(trace(), count=22)

    def test_reject_ambiguous_measurements(self):
        for index, before, replacement in (
            (0, "17", "1"), (1, "34", "17"), (2, "51", "34"), (1, "34", "4194304"),
            (1, "72312381", "25000000000"), (2, "67356413", "-4"), (1, "72312381", "01"),
            (3, "69632", "544"), (5, "311227", "0"), (12, "1982123", "30000000000"),
            (4, "batch 2", "batch 1"), (4, "batch 2", "sample 2"),
        ):
            rows = trace()
            rows[index] = rows[index].replace(before, replacement)
            with self.assertRaises(ValueError):
                read(rows)
        for text in PAIR + (b"$argon2id$",):
            with self.assertRaises(ValueError):
                read([text.decode("ascii")] + trace())

    def test_forbidden_modes_stop_before_workspace_creation(self):
        good = dict(doas=True, doas_service=True, paired=True, policy=bench.pam.SERVICE_POLICY,
                    console=True, doas_action=True, local=True, sudo_validate=False, sudo_session=False)
        for name in good.keys() - {"paired"}:
            value = bench.pam.ACTION_POLICY if name == "policy" else not good[name]
            with self.assertRaises(ValueError):
                bench.pam.prepare_tree(None, Namespace(**{**good, name: value}), service_clock=True)
        for name in ("menu", "action_clock", "timing"):
            with self.assertRaises(ValueError):
                bench.pam.prepare_tree(None, Namespace(**good), service_clock=True, **{name: True})

    def test_publish_only_to_a_new_directory(self):
        with tempfile.TemporaryDirectory() as parent:
            dest = Path(parent) / "samples"
            bench.save(dest, [("first",)], [])
            with self.assertRaises(FileExistsError):
                bench.save(dest, [("replacement",)], [])
            self.assertEqual((dest / "service.tsv").read_text().splitlines()[-1], "first")
            self.assertEqual(list(Path(parent).iterdir()), [dest])

    def test_recorded_runs(self):
        folder = bench.ROOT / "docs/results/workstation-7.4"
        with (folder / "access-service.tsv").open() as a, (folder / "access-rules.tsv").open() as b:
            actions, batches = (csv.reader(f, delimiter="\t") for f in (a, b))
            self.assertEqual(next(actions), list(bench.SERVICE))
            self.assertEqual(next(batches), list(bench.BATCH))
            for accel in ("kvm", "tcg"):
                for boot, name in enumerate(bench.ORDER, 1):
                    server, rows = None, []
                    for i in range(22):
                        row = next(actions)
                        self.assertEqual(row[:4], [accel, str(boot), name, str(i)])
                        if i == 0:
                            server = row[5]
                            rows.append(f"NX-SERVICE-COST start {name} {server}")
                        self.assertEqual(row[5], server)
                        rows.append(f"NX-SERVICE-COST sample {i+1} {row[4]} {row[6]}")
                    if name == "paired":
                        for i in range(22):
                            row = next(batches)
                            self.assertEqual(row[:3], [accel, str(boot), str(i)])
                            rows.append(f"NX-SERVICE-COST batch {i+1} " + " ".join(row[3:]))
                    read(rows + trace()[-2:], name, 22)
            self.assertIsNone(next(actions, None))
            self.assertIsNone(next(batches, None))


if __name__ == "__main__":
    unittest.main()
