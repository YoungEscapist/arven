#!/usr/bin/env python3
"""Check the read-only review request and response protocol without launching QEMU."""
import io
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest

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
