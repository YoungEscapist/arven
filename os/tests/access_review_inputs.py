#!/usr/bin/env python3
"""Check the read-only review request and response protocol without launching QEMU."""
import io
from itertools import product
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import access_review as review  # noqa: E402
from nixith_newc import records  # noqa: E402


def result(record, *, context=review.CONTEXT, tail=b"NIXITH-SHUTDOWN\n", status=0):
    return sp.CompletedProcess([], status, b"booting\n" + context + b"\nNX-REVIEW " + record + b"\n" + tail)


class ReviewInputs(unittest.TestCase):
    def test_request_preserves_whitespace_utf8_and_argument_boundaries(self):
        data = review.request(True, "anna-1", ["/bin/id", "a b", "я", "", "--"])
        self.assertEqual(data, "nith-review-1\0compare\0anna-1\0/bin/id\0a b\0я\0\0--\0".encode())
        self.assertEqual(review.request(False, "a", []), b"nith-review-1\0review\0a\0")
        review.request(False, "a" * 32, ["/" + "x" * 254, *(["я" * 128] * 16)])
        for user in ("", "John", "a" * 33, "0aa", "a\n", "a\0", "root", "nogroup", "nobody", "я"):
            with self.subTest(login=user), self.assertRaises(ValueError):
                review.request(False, user, [])
        for args in (["id"], [""], ["/" + "x" * 255], ["/bin/id", *[""] * 17],
                     ["/bin/id", "é" * 129], ["/id", "\0"], ["/id", "\n"], ["/id", "\x7f"], ["/id", "\x85"]):
            with self.subTest(args=args), self.assertRaises(ValueError):
                review.request(False, "demo", args)

    def test_audit_compare_requires_both_policies_and_one_argv(self):
        argv = ["/bin/id", "", "-u", "д в а"]
        self.assertEqual(review.request(True, "anna", argv, audit_compare=True),
                         "nith-review-1\0audit-compare\0anna\0/bin/id\0\0-u\0д в а\0".encode())
        for compare, inputs, options in [
            (True, [], {}), (False, argv, {}), (True, ["id"], {}),
            (True, argv, {"audit": True}), (True, argv, {"audit_diff": True}),
        ]:
            with self.subTest(inputs=inputs, options=options), self.assertRaises(ValueError):
                review.request(compare, "anna", inputs, audit_compare=True, **options)

    def test_audit_compare_is_provider_and_reason_sensitive(self):
        options = dict(compare=True, query=True, audit_compare=True)
        for before, after in product(
            ("doas-rs authenticate", "sudo-rs authenticate", "doas-rs command",
             "doas-rs arguments", "doas-rs explicit", "none disabled"), repeat=2
        ):
            with self.subTest(left=before, right=after):
                reply = result(f"audit-compare {before} {after}".encode())
                reply.stdout = b"private boot logs\n" + reply.stdout
                code, text = review.report(reply, **options)
                self.assertEqual(code, int(before != after))
                self.assertEqual(text.splitlines(), [
                    review.TITLE, "Rust + Rattle  both policies checked  exact request",
                    "before  " + review.decision(before.split()), "after   " + review.decision(after.split())])

    def test_audit_compare_never_accepts_an_unchecked_or_partial_result(self):
        valid = b"audit-compare doas-rs command sudo-rs arguments"
        for record in (b"two doas-rs command sudo-rs arguments", b"audit-failed", b"rejected",
                       valid + b" unexpected", valid + b"\nNX-REVIEW " + valid,
                       b"audit-compare none authenticate doas-rs command",
                       b"audit-compare none disabled sudo-rs absent",
                       b"audit-compare bad command sudo-rs command", b"audit-compare doas-rs command",
                       valid.replace(b"arguments", b"private-marker")):
            with self.subTest(record=record), self.assertRaises(ValueError) as error:
                review.report(result(record), compare=True, query=True, audit_compare=True)
            self.assertNotIn("private-marker", str(error.exception))
        for options in (dict(compare=False,query=True), dict(compare=True,query=False),
                        dict(compare=True,query=True,audit=True), dict(compare=True,query=True,audit_diff=True)):
            with self.assertRaises(ValueError):
                review.report(result(valid), audit_compare=True, **options)

    def test_audit_has_no_command_and_counts_each_combination(self):
        self.assertEqual(review.request(False, "anna", [], audit=True), b"nith-review-1\0audit\0anna\0")
        for compare, argv in ((True, []), (False, ["/bin/id"])):
            with self.assertRaises(ValueError):
                review.request(compare, "demo", argv, audit=True)
        for token, count in ((b"none 0 0 1 0 0 0 0 0", 1), (b"doas-rs 3 3 0 0 4 9 1 2", 16),
                             (b"sudo-rs 64 64 0 0 65 4096 0 64", 4225),
                             (b"doas-rs 1 64 0 0 65 1 64 0", 130)):
            reply = result(b"audit " + token)
            code, text = review.report(reply, compare=False, query=False, audit=True)
            self.assertEqual(code, 0)
            self.assertIn(f"Rust + Rattle  {count} checks  0 differences", text)
            for compare, query, audit in ((False, False, False), (True, False, True), (False, True, True)):
                with self.assertRaises(ValueError):
                    review.report(reply, compare=compare, query=query, audit=audit)

    def test_rejects_bad_audit_arithmetic_and_no_fallback_to_review(self):
        def read(token):
            return review.report(result(token), compare=False, query=False, audit=True)
        with self.assertRaisesRegex(ValueError, "Rattle"):
            read(b"audit-failed")
        for token in (b"one doas-rs 1 0", b"rejected", b"audit", b"audit not-a-provider 0 0 1 0 0 0 0 0",
                      b"audit none 0 0 0 0 0 0 0 0", b"audit none 0 0 1 0 0 0 1 0",
                      b"audit doas-rs 0 0 1 0 0 0 0 0", b"audit doas-rs 1 1 0 0 2 0 1 1",
                      b"audit doas-rs 1 3 0 0 4 3 0 1", b"audit doas-rs 3 3 0 0 4 9 1 1",
                      b"audit doas-rs 3 3 0 0 5 8 1 2", b"audit sudo-rs 64 64 0 0 65 4095 0 65",
                      b"audit doas-rs 3 3 1 0 4 9 1 2", b"audit doas-rs 3 3 0 1 4 9 1 2",
                      b"audit doas-rs 3 3 0 0 4 9 1 02", b"audit doas-rs 3 3 0 0 4 9 1 2 private",
                      b"audit doas-rs 3 3 0 0 4 9 1 \xff", b"audit doas-rs 3 3 0 0 4 -9 1 2"):
            with self.subTest(token=token), self.assertRaises(ValueError) as caught:
                read(token)
            self.assertNotIn("private", str(caught.exception))

    def test_audit_diff_requests_two_policies_and_no_command(self):
        self.assertEqual(review.request(True, "anna", [], audit_diff=True),
                         b"nith-review-1\0audit-diff\0anna\0")
        for compare, argv, audit in ((False, [], False), (True, ["/bin/id"], False), (True, [], True)):
            with self.subTest(compare=compare, argv=argv, audit=audit), self.assertRaises(ValueError):
                review.request(compare, "anna", argv, audit=audit, audit_diff=True)
        for paths, argv, audit in ((["before"], [], False), (["a", "b", "c"], [], False),
                                   (["a", "b"], ["/bin/id"], False), (["a", "b"], [], True)):
            with self.subTest(paths=paths, argv=argv, audit=audit), self.assertRaises(ValueError):
                review.review(None, {}, paths, "anna", argv, False, audit=audit, audit_diff=True)

    def test_audit_diff_review_packages_both_files_and_routes_reply(self):
        seen = {}

        def memory(archive, name, stack, *, extend=None):
            if extend is None:
                return 3, "kernel"
            stream = io.BytesIO()
            extend("base", stream)
            body = stream.getvalue()
            *found, _ = records(body, 0)
            seen.update((name, body[start:end]) for name, _, start, end in found)
            return 4, "initrd"

        reply = result(b"audit-diff none 0 0 0 0 doas-rs 1 0 1 1 1 1 0 1 0 0 3")
        with (patch.object(review.choice, "snapshot", side_effect=[b"old", b"new"]),
              patch.object(review.portable, "memory", side_effect=memory),
              patch.object(review, "verify") as verify,
              patch.object(review.vm, "sha", return_value="hash"),
              patch.object(review.vm, "kernel_version", return_value="7.4.0"),
              patch.object(review.choice, "command", return_value=["fake", "-append", "quiet"]),
              patch.object(review.sp, "run", return_value=reply)):
            code, _ = review.review(None, {"bzImage": "hash"}, ["before", "after"], "anna", [], False,
                                    audit_diff=True)
        self.assertEqual(code, 1)
        self.assertEqual(seen, {b"project/first.nith": b"old",
                                b"project/request": b"nith-review-1\0audit-diff\0anna\0",
                                b"project/second.nith": b"new"})
        verify.assert_called_once_with("base", {"bzImage": "hash"})

    def test_audit_diff_has_the_same_six_lines_as_the_installed_report(self):
        body = b"audit-diff doas-rs 2 0 2 2 sudo-rs 3 0 2 3 3 4 1 2 1 8 8"
        reply = result(body)
        reply.stdout = b"private boot logs\n" + reply.stdout
        expected = "\n".join((
            review.TITLE,
            "Simulation only  uid=1000  provider=doas-rs -> sudo-rs",
            "Rust + Rattle  before=9  after=12  engine-mismatches=0",
            "Joint cases=20  paths=4  vectors=5  (including unlisted)",
            "authenticate  kept=1  gained=2  lost=1",
            "deny  same=8  reason-changed=8",
            "policy-changed=true",
        ))
        self.assertEqual(review.report(reply, compare=True, query=False, audit_diff=True), (1, expected))
        for compare, query, audit, audit_diff in ((True, False, False, False), (False, False, False, True),
                                                  (True, True, False, True), (True, False, True, True)):
            with self.assertRaises(ValueError):
                review.report(reply, compare=compare, query=query, audit=audit, audit_diff=audit_diff)

    def test_audit_diff_status_and_largest_joint_grid(self):
        for body, expected, totals in (
                (b"none 0 0 0 0 none 0 0 0 0 0 0 0 0 0 1 0", 0, (1, 1, 1)),
                (b"doas-rs 1 0 1 1 doas-rs 1 0 1 1 1 1 1 0 0 3 0", 0, (4, 4, 4)),
                (b"doas-rs 1 0 1 1 sudo-rs 1 0 1 1 1 1 1 0 0 3 0", 1, (4, 4, 4)),
                (b"doas-rs 0 1 1 1 doas-rs 0 1 1 1 1 2 0 0 0 4 2", 1, (4, 4, 6)),
                (b"none 0 0 0 0 sudo-rs 1 1 1 2 1 2 0 1 0 0 5", 1, (1, 6, 6)),
                (b"sudo-rs 1 1 1 2 none 0 0 0 0 1 2 0 0 1 0 5", 1, (6, 1, 6)),
                (b"doas-rs 64 0 64 64 doas-rs 64 0 64 64 128 128 0 64 64 129 16384",
                 1, (4225, 4225, 16641))):
            with self.subTest(body=body):
                code, text = review.report(result(b"audit-diff " + body), compare=True, query=False,
                                           audit_diff=True)
                before, after, joint = totals
                self.assertEqual(code, expected)
                self.assertIn(f"Rust + Rattle  before={before}  after={after}  engine-mismatches=0", text)
                self.assertIn(f"Joint cases={joint} ", text)

    def test_audit_diff_rejects_bad_counts_and_protocol_fallbacks(self):
        def read(token, **kwargs):
            return review.report(result(token, **kwargs), compare=True, query=False, audit_diff=True)

        with self.assertRaisesRegex(ValueError, "Rattle"):
            read(b"audit-failed")
        with self.assertRaisesRegex(ValueError, "Nith policy rejected"):
            read(b"rejected")
        for token in (b"one none 0 0", b"two none 0 0 none 0 0 0 0 0 0", b"audit none 0 0 1 0 0 0 0 0",
                      b"audit-failed private", b"audit-diff"):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, f"^{review.BAD}$"):
                read(token)
        valid = b"audit-diff doas-rs 1 1 1 2 sudo-rs 1 1 2 1 2 2 1 0 0 4 4"
        self.assertEqual(read(valid)[0], 1)
        for index, value in ((1, b"private"), (2, b"01"), (3, b"64"), (4, b"0"), (5, b"1"),
                             (11, b"1"), (12, b"4"), (13, b"2"), (14, b"1"), (15, b"-1"),
                             (16, b"6"), (17, b"16642"), (17, b"\xff")):
            words = valid.split()
            words[index] = value
            with self.subTest(index=index, value=value), self.assertRaisesRegex(ValueError, f"^{review.BAD}$"):
                read(b" ".join(words))
        for token in (valid + b" private", valid.replace(b" 1 ", b"  1 ", 1),
                      b"audit-diff none 0 0 1 0 none 0 0 0 0 1 0 0 0 0 2 0",
                      b"audit-diff none 0 0 0 0 none 0 0 0 0 0 0 0 0 0 0 1",
                      b"audit-diff none 0 0 0 0 doas-rs 0 1 1 1 1 1 0 0 0 1 3",
                      b"audit-diff doas-rs 1 0 1 1 doas-rs 1 0 1 1 1 2 1 0 0 5 0",
                      b"audit-diff doas-rs 0 2 2 2 doas-rs 0 3 2 2 2 2 0 0 0 9 0",
                      b"audit-diff doas-rs 0 1 1 1 doas-rs 0 1 1 1 1 2 0 0 0 6 0",
                      b"audit-diff doas-rs 1 0 1 1 doas-rs 1 0 1 1 2 2 0 1 1 4 3",
                      b"audit-diff doas-rs 1 0 1 1 doas-rs 1 0 1 1 2 2 0 1 1 0 7"):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, f"^{review.BAD}$"):
                read(token)
        with self.assertRaisesRegex(ValueError, f"^{review.BAD}$"):
            read(valid, tail=b"NX-REVIEW audit-failed\nNIXITH-SHUTDOWN\n")

    def test_all_pairs_of_two_by_two_tables(self):
        # A tiny independent model covers all 6561 pairs, including the empty
        # table (disabled), path and argument collisions, and explicit denials.
        def table(cells):
            records = {key: value for key, value in zip(product(range(2), repeat=2), cells) if value}
            paths = {p for p, _ in records}
            vectors = {v for _, v in records}
            provider = "doas-rs" if records else "none"
            fields = f"{provider} {cells.count(1)} {cells.count(2)} {len(paths)} {len(vectors)}"

            def decision(path, vector):
                if not records:
                    return "disabled"
                if path not in paths:
                    return "unknown path"
                return {1: "password", 2: "deny"}.get(records.get((path, vector)), "arguments")

            return paths, vectors, fields, decision

        tables = [table(cells) for cells in product(range(3), repeat=4)]
        for (pa, va, a, first), (pb, vb, b, second) in product(tables, repeat=2):
            paths, vectors = pa | pb, va | vb
            counts = [0] * 5
            for path, vector in product(paths | {2}, vectors | {2}):
                old, new = first(path, vector), second(path, vector)
                if old == new == "password":
                    index = 0
                elif new == "password":
                    index = 1
                elif old == "password":
                    index = 2
                else:
                    index = 3 if old == new else 4
                counts[index] += 1
            reply = f"audit-diff {a} {b} {len(paths)} {len(vectors)} " + " ".join(map(str, counts))
            status, _ = review.report(result(reply.encode()), compare=True, query=False, audit_diff=True)
            self.assertEqual(status, int(first is not second), reply)

    def test_fixed_file_names_lengths_and_modes(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "entry"
            data = b"x" * 65536
            path.write_bytes(data)
            self.assertEqual(review.choice.snapshot(path, limit=65536), data)
            with self.assertRaises(ValueError):
                review.choice.snapshot(path)
            path.write_bytes(data + b"x")
            with self.assertRaises(ValueError):
                review.choice.snapshot(path, limit=65536)
        rows = [(b"project/first.nith", data), (b"project/request", b"ask"), (b"project/second.nith", b"next")]
        for allowed in (rows[:2], rows):
            stream = io.BytesIO()
            review.choice.append_files(stream, allowed)
            body = stream.getvalue()
            *found, trailer = records(body, 0)
            self.assertEqual(trailer, (None, 0, len(body), len(body)))
            self.assertEqual([(n, body[a:b]) for n, mode, a, b in found], allowed)
            self.assertEqual({mode for _, mode, _, _ in found}, {stat.S_IFREG | 0o444})
        for rejected in ([], rows[:1], rows[::-1], rows + rows[:1], [rows[0], rows[0]],
                         [rows[0], (b"project/request", b"")], [rows[0], (b"project/request", data + b"x")],
                         [rows[0], (b"etc/passwd", b"x")], [(b"../request", b"x"), rows[1]]):
            with self.assertRaises(ValueError):
                review.choice.append_files(io.BytesIO(), rejected)

    def test_summary_status_is_distinct_from_single_request_status(self):
        for body, compare, query, expected in (
                (b"one none 0 0", False, False, 0), (b"one none disabled", False, True, 1),
                (b"one doas-rs 64 0", False, False, 0), (b"one doas-rs authenticate", False, True, 0),
                (b"two doas-rs command doas-rs command", True, True, 0),
                (b"two doas-rs command sudo-rs command", True, True, 1),
                (b"two doas-rs explicit doas-rs arguments", True, True, 1),
                (b"two doas-rs 2 1 doas-rs 2 1 1 0 1 0", True, False, 1),
                (b"two doas-rs 2 1 sudo-rs 2 1 0 0 0 0", True, False, 1),
                (b"two doas-rs 2 1 doas-rs 2 1 0 0 0 0", True, False, 0)):
            with self.subTest(body=body):
                output = result(body)
                output.stdout = b"ignored-private-line\n" + output.stdout
                code, text = review.report(output, compare=compare, query=query)
                self.assertEqual(code, expected)
                self.assertNotIn("private", text)

    def test_rejects_missing_or_duplicated_records_context_and_untrusted_output(self):
        body = b"one doas-rs authenticate"
        for output in (result(body, status=3), result(body, context=review.CONTEXT.replace(b"1000", b"0")),
                       result(body, context=b"NX-REVIEW Linux 7.4.1"),
                       result(body, tail=b""), result(body, tail=b"NIXITH-SHUTDOWN\nNIXITH-SHUTDOWN\n"),
                       result(body, tail=b"NX-REVIEW one doas-rs authenticate\nNIXITH-SHUTDOWN\n"),
                       result(body, tail=b"ignored\n" + b"x" * 65536 + b"\nNIXITH-SHUTDOWN\n"),
                       result(b"one none authenticate"), result(b"one doas-rs disabled"), result(b"rejected"),
                       result(b"one doas-rs private"), result(b"one doas-rs \xff"), result(b"one evil authenticate"),
                       result(body + b"\x1b"), result(body + b" "), result(b"one doas-rs 1 0")):
            with self.assertRaises(ValueError) as caught:
                review.report(output, compare=False, query=True)
            self.assertNotIn("private", str(caught.exception))

    def test_counts_are_canonical_and_deltas_must_balance(self):
        for body in (b"one doas-rs 65 0", b"one sudo-rs 64 1", b"one none 0 1", b"one doas-rs 0 0",
                     b"one doas-rs 01 0", b"one sudo-rs +1 0", b"one sudo-rs -1 0", b"one  doas-rs 1 0",
                     b"two doas-rs 2 1 doas-rs 2 1 0 0 1 0", b"two doas-rs 1 0 doas-rs 1 0 2 0 2 0",
                     b"two doas-rs 1 0 none 0 0 0 0 0 0"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                review.report(result(body), compare=body.startswith(b"two "), query=False)


if __name__ == "__main__":
    unittest.main()
