"""Validate the serial protocol without booting a guest."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
from subprocess import CompletedProcess
import unittest

import vm_uutils_bench as bench


def transcript(sha256=False, listing=False, dd=False):
    lines = [bench.CONTEXT]
    modes = ["empty", "input"]
    if listing:
        sizes = [8, 128, 512, 1024, 2048, 8192]
        modes = [f"ls_{n}" for n in sizes]
        for n in sizes:
            digest = hashlib.sha256()
            for index in range(n):
                digest.update(b"item-%05d\n" % index)
            lines.append(f"UUTILS-BENCH listing {n} {digest.hexdigest()}")
    elif dd:
        digest = hashlib.sha256()
        payload = (b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz+/" * 16)[:1016]
        for index in range(65536):
            digest.update(b"%08x" % index + payload)
        lines.extend(["UUTILS-BENCH dd sample 65536 " + hashlib.sha256(b"sample\n").hexdigest(),
                      "UUTILS-BENCH dd input 65536 " + digest.hexdigest()])
        modes = ["dd_sample", "dd_input"]
    elif sha256:
        digest = hashlib.sha256()
        block = bytes(1024 * 1024)
        for _ in range(64):
            digest.update(block)
        lines.extend(["UUTILS-BENCH sha256 sample " + hashlib.sha256(b"sample\n").hexdigest(),
                      "UUTILS-BENCH sha256 input " + digest.hexdigest()])
        modes = ["sha256_sample", "sha256_input"]
    else:
        lines.append("UUTILS-BENCH encoded_sha256 a100c27321d9eddd72286fe279a159107a66a59839ee94eda9d13aee925d1312")
    for mode in modes:
        for i in range(1, 22):
            for name in ("busybox", "uutils") if i % 2 else ("uutils", "busybox"):
                lines.append(f"UUTILS-BENCH sample {mode} {i} {name} 1000 500")
    return lines + ["UUTILS-BENCH complete", "NIXITH-SHUTDOWN"]


def parse(lines, sha256=False, listing=False, dd=False):
    output = StringIO()
    with redirect_stdout(output), redirect_stderr(StringIO()):
        bench.report(CompletedProcess([], 0, "\n".join(lines).encode()), sha256=sha256, listing=listing, dd=dd)
    return output.getvalue()


class BenchInputs(unittest.TestCase):
    def check_extra(self, files):
        lines = [
            "UUTILS-EXTRA Linux 7.4.0 ninit uid=1000 gid=1000",
            "UUTILS-FILES checked" if files else "UUTILS-EXTRA complete",
            "UUTILS-EXTRA recovery used BusyBox",
            "UUTILS-EXTRA recovery used BusyBox",
            "UUTILS-EXTRA restored uutils",
            "UUTILS-EXTRA finished", "NIXITH-SHUTDOWN"]

        def extra(rows, code=0):
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                bench.extra_report(CompletedProcess([], code, "\n".join(rows).encode()), files=files)

        extra(lines)
        other = "UUTILS-EXTRA complete" if files else "UUTILS-FILES checked"
        with self.assertRaises(SystemExit):
            extra([lines[0], other, *lines[2:]])
        with self.assertRaises(SystemExit):
            extra([other] + lines)
        for index in range(len(lines)):
            with self.assertRaises(SystemExit):
                extra(lines[:index] + lines[index + 1:])
        for line in ("ninit: service failed", "thread main panicked at check", lines[2]):
            with self.assertRaises(SystemExit):
                extra([line] + lines)
        with self.assertRaises(SystemExit):
            extra(lines, 1)

    def test_extra(self):
        self.check_extra(False)

    def test_files(self):
        self.check_extra(True)

    def test_explicit_profile(self):
        for count in (0, 3, 59):
            lines = ["UUTILS-EXTRA Linux 7.4.0 ninit uid=1000 gid=1000",
                     f"UUTILS-PROFILE checked {count}",
                     "UUTILS-EXTRA recovery used BusyBox",
                     "UUTILS-EXTRA recovery used BusyBox",
                     "UUTILS-EXTRA restored uutils",
                     "UUTILS-EXTRA finished", "NIXITH-SHUTDOWN"]
            result = CompletedProcess([], 0, "\n".join(lines).encode())
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                bench.extra_report(result, count=count)
                for wrong in (count + 1, None):
                    with self.assertRaises(SystemExit):
                        bench.extra_report(result, count=wrong)

    def test_filesystem_profile_requires_normal_and_restored_checks(self):
        rows = ["UUTILS-EXTRA Linux 7.4.0 ninit uid=1000 gid=1000",
                "UUTILS-FS links, modes, pipe, truncation, full filesystem",
                "UUTILS-PROFILE checked 64", "UUTILS-EXTRA recovery used BusyBox",
                "UUTILS-EXTRA recovery used BusyBox", "UUTILS-FS restored",
                "UUTILS-EXTRA restored uutils", "UUTILS-EXTRA finished", "NIXITH-SHUTDOWN"]

        def check(lines, enabled=True):
            result = CompletedProcess([], 0, "\n".join(lines).encode())
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                bench.extra_report(result, count=64, filesystem=enabled)
        check(rows)
        with self.assertRaises(SystemExit):
            check(rows, False)
        for i in range(len(rows)):
            with self.subTest(missing=i), self.assertRaises(SystemExit):
                check(rows[:i] + rows[i + 1:])

    def test_listing_profile_needs_both_markers_and_recovery(self):
        rows = ["UUTILS-EXTRA Linux 7.4.0 ninit uid=1000 gid=1000", "UUTILS-LIST checked",
                "UUTILS-PROFILE checked 5", "UUTILS-EXTRA recovery used BusyBox",
                "UUTILS-EXTRA recovery used BusyBox", "UUTILS-LIST restored",
                "UUTILS-EXTRA restored uutils", "UUTILS-EXTRA finished", "NIXITH-SHUTDOWN"]

        def check(lines, enabled=True):
            result = CompletedProcess([], 0, "\n".join(lines).encode())
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                bench.extra_report(result, count=5, listing=enabled)
        check(rows)
        with self.assertRaises(SystemExit):
            check(rows, False)
        for i in range(len(rows)):
            with self.subTest(missing=i), self.assertRaises(SystemExit):
                check(rows[:i] + rows[i + 1:])

    def test_default(self):
        lines = transcript(False)
        output = parse(lines)
        self.assertIn("encode_64_MiB", output)
        self.assertNotIn("sha256_64_MiB", output)
        with self.assertRaises(SystemExit):
            parse(lines, True)

        lines[1] = "UUTILS-BENCH encoded_sha256 " + "a" * 64
        with self.assertRaises(SystemExit):
            parse(lines)

    def test_listing_protocol(self):
        lines = transcript(False, listing=True)
        output = parse(lines, listing=True)
        self.assertIn("ls_8_files\tbusybox\t0.001\t0.001\t500", output)
        self.assertIn("ls_8192_files\tuutils\t0.001\t0.001\t500", output)
        self.assertEqual(output.count("\t1000\t500\n"), 252)
        self.assertNotIn("encode_64_MiB", output)
        with self.assertRaises(SystemExit):
            parse(lines)
        for index in (0, 1, 6, 7, -3, -2, -1):
            with self.subTest(missing=index), self.assertRaises(SystemExit):
                bad = lines.copy()
                bad.pop(index)
                parse(bad, listing=True)
        for line in (lines[0], lines[1], lines[7], "UUTILS-BENCH sample corrupted", "UUTILS-BENCH failed"):
            with self.subTest(duplicate=line), self.assertRaises(SystemExit):
                parse(lines[:-2] + [line] + lines[-2:], listing=True)
        for index, replacement in ((1, lines[1][:-1] + "0"), (6, lines[6].replace("8192", "8191")),
                                   (7, lines[7].replace("1000", "0")), (7, lines[7].replace("ls_8", "ls_4"))):
            with self.subTest(changed=index), self.assertRaises(SystemExit):
                bad = lines.copy()
                bad[index] = replacement
                parse(bad, listing=True)
        lines[7], lines[8] = lines[8], lines[7]
        with self.assertRaises(SystemExit):
            parse(lines, listing=True)

    def test_dd_protocol(self):
        lines = transcript(dd=True)
        output = parse(lines, dd=True)
        self.assertIn("dd_7_B\tbusybox\t0.001\t0.001\t500", output)
        self.assertIn("dd_64_MiB\tuutils\t0.001\t0.001\t500", output)
        self.assertEqual(output.count("\t1000\t500\n"), 84)
        with self.assertRaises(SystemExit):
            parse(lines)
        for index in (1, 2, 3, -3):
            with self.subTest(missing=index), self.assertRaises(SystemExit):
                bad = lines.copy()
                bad.pop(index)
                parse(bad, dd=True)
        for index in (1, 2):
            for replacement in (lines[index].replace("65536", "65535"), lines[index][:-1] + "0"):
                with self.subTest(replacement=replacement), self.assertRaises(SystemExit):
                    bad = lines.copy()
                    bad[index] = replacement
                    parse(bad, dd=True)
        lines[3], lines[4] = lines[4], lines[3]
        with self.assertRaises(SystemExit):
            parse(lines, dd=True)

    def test_sha256(self):
        lines = transcript(True)
        output = parse(lines, True)
        self.assertIn("sha256_7_B", output)
        self.assertNotIn("encode_64_MiB", output)
        self.assertIn("sha256_64_MiB", output)
        with self.assertRaises(SystemExit):
            parse(lines)
        for index in (1, 2):
            corrupted = lines.copy()
            corrupted[index] = corrupted[index][:-1] + "0"
            with self.assertRaises(SystemExit):
                parse(corrupted, True)
        lines[-4], lines[-3] = lines[-3], lines[-4]
        with self.assertRaises(SystemExit):
            parse(lines, True)


if __name__ == "__main__":
    unittest.main()
