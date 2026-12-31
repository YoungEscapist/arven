#!/usr/bin/env python3
"""Exercise both timing protocols with synthetic text and published scalar measurements."""
from argparse import Namespace
import csv
import contextlib
import io
import itertools
import unittest

import vm_access_timing as bench

PAIR = b"example-canary", b"sample-record"
VALID = [
    "NX-TIMING start doas-rs",
    "NX-TIMING sample 1 80000000 76000000 30000",
    "NX-TIMING sample 2 81000000 77000000 31000",
    "NX-TIMING complete",
    "NIXITH-SHUTDOWN",
]


def parse(lines, provider="doas-rs"):
    return bench.parse(("\r\n".join(lines) + "\r\n").encode("ascii"), provider, 2, PAIR)


class TimingInputs(unittest.TestCase):
    def test_recorded_series(self):
        path = bench.ROOT / "docs/results/workstation-7.4/access-pam.tsv"
        with path.open(encoding="ascii", newline="") as stream:
            rows = csv.reader(stream, delimiter="\t")
            self.assertEqual(next(rows), list(bench.HEADER))
            for accel in ("kvm", "tcg"):
                for boot, name in enumerate(bench.ORDER, 1):
                    trace = [f"NX-TIMING start {name}"]
                    for n in range(22):
                        row = next(rows)
                        self.assertEqual(row[:4], [accel, str(boot), name, str(n)])
                        trace.append(f"NX-TIMING sample {n + 1} " + " ".join(row[4:]))
                    trace.extend(VALID[-2:])
                    self.assertEqual(len(bench.parse("\n".join(trace).encode("ascii"), name, 22, PAIR)), 22)
            self.assertIsNone(next(rows, None))

    def test_strict_trace(self):
        self.assertEqual(parse(VALID), [(80000000, 76000000, 30000), (81000000, 77000000, 31000)])
        for i in range(len(VALID)):
            with self.assertRaises(ValueError):
                parse(VALID[:i] + VALID[i + 1:])
        for trace in (VALID + VALID, VALID[:1] + VALID[2:3] + VALID[1:2] + VALID[3:],
                      VALID[:2] + VALID[1:], VALID[::-1]):
            with self.assertRaises(ValueError):
                parse(trace)
        with self.assertRaises(ValueError):
            parse(VALID, "sudo-rs")

    def test_invalid_span(self):
        for numbers in ("0 1 1", "3 0 1", "3 1 0", "10 5 5", "10 5 6", "25000000000 1 1",
                        "4 02 1", "-1 2 1", "4 2 -1", "4 1", "5 2 1 1", "4 2 1 "):
            with self.assertRaises(ValueError):
                parse(VALID[:1] + ["NX-TIMING sample 1 " + numbers] + VALID[2:])

    def test_failure_messages_are_bounded(self):
        for unexpected in ("example-canary", "sample-record", "$argon2id$", "NX-IDENTITY-ENTERED",
                           "NX-RUN begin", "NX-COST match 5", "ACCESS-LAB exit", "ninit: access-test failed",
                           "thread panicked at x", "NX-TIMING stopped result", "NX-TIMING stopped unexpected"):
            with self.assertRaises(ValueError) as caught:
                parse([unexpected] + VALID)
            self.assertNotIn(unexpected, str(caught.exception))

    def test_actions_and_sessions_never_timed(self):
        for arg in ("sudo_session", "doas_action"):
            kwargs = dict(console=True, sudo_session=False, doas_action=False,
                          doas=True, local=True, sudo_validate=False)
            kwargs[arg] = True
            with self.assertRaisesRegex(ValueError, "validation-only"):
                bench.pam.prepare_tree(None, Namespace(**kwargs), timing=True)
            with self.assertRaisesRegex(ValueError, "validation without"):
                bench.pam.local_probe(None, None, sudo=False, action=arg == "doas_action",
                                      session=arg == "sudo_session", timing=True)

    def test_managed_verifier_has_an_exclusive_graph_and_protocol(self):
        args = dict(console=True, sudo_session=False, doas_action=True, doas_service=True,
                    doas=True, local=True, sudo_validate=False, policy=bench.pam.SERVICE_POLICY)
        for option in ("timing", "action_clock"):
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, "managed verifier"):
                bench.pam.prepare_tree(None, Namespace(**args), **{option: True})
        for graph in (bench.pam.ACTION_POLICY, bench.pam.SERVICE_POLICY):
            bad = Namespace(**{**args, "doas_service": False, "policy": graph})
            with self.assertRaisesRegex(ValueError, "exactly one fixed identity"):
                bench.pam.prepare_tree(None, bad, menu=True)
        for name in ("doas_action", "console", "sudo_session", "sudo_validate", "doas", "local", "policy"):
            override = bench.pam.ACTION_POLICY if name == "policy" else not args[name]
            with self.subTest(field=name), self.assertRaisesRegex(ValueError, "managed verifier"):
                changed = Namespace(**{**args, name: override})
                bench.pam.prepare_tree(None, changed)
            with self.subTest(field=name, menu=True), self.assertRaisesRegex(ValueError, "managed verifier"):
                bench.pam.prepare_tree(None, changed, menu=True)

    def test_report_keeps_first_measurement_separate(self):
        rows = [("kvm", n, name, i, *(t * j for j in (3, 2, 1)))
                for n, name in enumerate(bench.ORDER, 1)
                for i, t in enumerate([99_000_000] + [v * 1_000_000 for v in range(1, 22)])]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bench.summarize(rows)
        report = out.getvalue()
        self.assertEqual(report.count("n=42 "), 6)
        self.assertIn("request_ns first_ms=297.000,297.000 n=42 median_ms=33.000 p95_ms=60.000", report)
        self.assertIn("credential_ns first_ms=198.000,198.000 n=42 median_ms=22.000 p95_ms=40.000", report)


ACTION_TRACE = [
    "NX-ACTION-COST start doas-rs",
    "NX-ACTION-COST sample 1 80000000 43",
    "NX-ACTION-COST sample 2 81000000 71",
    "NX-ACTION-COST complete",
    "NIXITH-SHUTDOWN",
]


def action_trace(lines, provider="doas-rs"):
    return bench.parse_action(("\r\n".join(lines) + "\r\n").encode("ascii"), provider, 2, PAIR)


class ActionInputs(unittest.TestCase):
    def test_exact_guest_configurations(self):
        for choices in itertools.product((False, True), repeat=6):
            doas, local, action, session, console, validate = choices
            args = Namespace(doas=doas, local=local, doas_action=action, sudo_session=session,
                             console=console, sudo_validate=validate, policy=bench.pam.ACTION_POLICY if doas
                             else bench.ROOT / "configs/console/access-sudo.nith")
            with self.assertRaisesRegex(ValueError, "exactly one fixed identity"):
                bench.pam.prepare_tree(None, args, timing=True, action_clock=True)
            for timing, action in ((True, False), (False, True)):
                with self.assertRaisesRegex(ValueError, "exactly one fixed identity"):
                    bench.pam.prepare_tree(None, args, timing=timing, action_clock=action, menu=True)
            if choices in ((True, True, True, False, True, False), (False, False, False, True, True, False)):
                args.policy = bench.ROOT / "configs/console/access-revoked.nith"
            with self.assertRaisesRegex(ValueError, "exactly one fixed identity"):
                bench.pam.prepare_tree(None, args, action_clock=True)
            with self.assertRaisesRegex(ValueError, "exactly one fixed identity"):
                bench.pam.prepare_tree(None, args, menu=True)

    def test_traces_do_not_mix(self):
        self.assertEqual(action_trace(ACTION_TRACE), [(80000000, 43), (81000000, 71)])
        for trace in (ACTION_TRACE + ACTION_TRACE, ACTION_TRACE[::-1], VALID,
                      ACTION_TRACE[:2] + ACTION_TRACE[1:], VALID[:1] + ACTION_TRACE):
            with self.assertRaises(ValueError):
                action_trace(trace)
        for i in range(len(ACTION_TRACE)):
            with self.assertRaises(ValueError):
                action_trace(ACTION_TRACE[:i] + ACTION_TRACE[i + 1:])
        with self.assertRaises(ValueError):
            action_trace(ACTION_TRACE, "sudo-rs")
        with self.assertRaises(ValueError):
            parse(ACTION_TRACE[:1] + VALID)

    def test_require_distinct_diagnostic_pids(self):
        for values in ("1 1 71", "1 0 2", "1 25000000000 2", "1 1 0", "1 1 1", "1 1 4194304", "1 1 02",
                       "2 4 2", "1 1 -2", "1 2", "1 1 2 3", "1 01 2", "1 1 2 "):
            with self.assertRaises(ValueError):
                action_trace(ACTION_TRACE[:1] + ["NX-ACTION-COST sample " + values] + ACTION_TRACE[2:])

    def test_never_return_console_bytes_in_a_diagnostic(self):
        for line in ("example-canary", "sample-record", "$argon2id$", "NX-IDENTITY-ENTERED", "NX-PAM begin",
                     "ACCESS-LAB exit", "ninit: access-test failed", "thread panicked at x", "NX-COST match 5",
                     "NX-ACTION-COST stopped result", "NX-ACTION-COST stopped unknown"):
            with self.assertRaises(ValueError) as caught:
                action_trace([line] + ACTION_TRACE)
            self.assertNotIn(line, str(caught.exception))

    def test_recorded_series(self):
        path = bench.ROOT / "docs/results/workstation-7.4/access-action.tsv"
        with path.open(encoding="ascii", newline="") as stream:
            rows = csv.reader(stream, delimiter="\t")
            self.assertEqual(next(rows), list(bench.ACTION_HEADER))
            for accel in ("kvm", "tcg"):
                for boot, name in enumerate(bench.ORDER, 1):
                    trace = [f"NX-ACTION-COST start {name}"]
                    for n in range(22):
                        row = next(rows)
                        self.assertEqual(row[:4], [accel, str(boot), name, str(n)])
                        trace.append(f"NX-ACTION-COST sample {n + 1} " + " ".join(row[4:]))
                    trace.extend(ACTION_TRACE[-2:])
                    accepted = bench.parse_action("\n".join(trace).encode("ascii"), name, 22, PAIR)
                    self.assertEqual(len(accepted), 22)
            self.assertIsNone(next(rows, None))


if __name__ == "__main__":
    unittest.main()
