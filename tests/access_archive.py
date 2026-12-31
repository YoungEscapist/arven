#!/usr/bin/env python3
"""Check the real menu archive offline and reject inconsistent newc contents."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import access_console as app  # noqa: E402
import access_details as details  # noqa: E402
from nixith_newc import records  # noqa: E402


class Archive(unittest.TestCase):
    def run_cli(self, *args, failure=False):
        with tempfile.TemporaryDirectory(prefix="access-offline-") as directory:
            p = sp.run([sys.executable, "-I", self.path, *args], cwd=directory, timeout=30,
                       stdin=sp.DEVNULL, capture_output=True,
                       env={"PATH": directory, "QEMU": directory + "/absent", "HOME": directory})
            self.assertEqual(list(Path(directory).iterdir()), [])
            self.assertEqual(p.returncode, 2 if failure else 0, p.stderr)
            if failure:
                self.assertFalse(p.stdout)
            else:
                self.assertFalse(p.stderr)
            return p.stdout

    def test_cli_no_emulator(self):
        check = self.run_cli("--check")
        self.assertIn(b"Verified Nith selector", check)
        self.assertIn(b"Verified read-only policy review and Rattle audit binary", check)
        self.assertIn(b"Verified doas-rs", check)
        self.assertIn(b"Verified sudo-rs", check)
        for provider in app.PROVIDERS:
            with self.subTest(provider=provider):
                self.assertEqual(self.run_cli("--example", "--provider", provider), app.choice.example(provider))
                doas = provider == "doas-rs"
                source = "access-service.nith" if doas else "access-sudo.nith"
                self.assertEqual(self.run_cli("--source", "--provider", provider),
                                 (ROOT / "configs/console" / source).read_bytes())
                plan = self.run_cli("--plan", "--provider", provider)
                self.assertIn(b"Access Lab r9", plan)
                self.assertIn(b"boot -> access-test", plan)
                self.assertIn(b"Offline preview only", plan)
                self.assertIn(details.DOAS_RULE if doas else details.SUDO_RULE, plan)
                self.assertIn((details.SERVICE_PLAN if doas else details.CONTROLLER_PLAN).encode(), plan)
                self.assertEqual(b"nx-verifier" in plan, doas)
                self.assertEqual(b"nx-identity" in plan, doas)
                self.assertNotIn(b"visitor:", plan)
        for args in (("--plan", "--source"), ("--check", "--plan"), ("--source", "--tcg"),
                     ("--plan", "--tcg"), ("--example", "--tcg"), ("--example", "--source"),
                     ("--project", "x", "--provider", "sudo-rs"), ("--provider", "sudo-rs", "--provider", "doas-rs"),
                     ("--provider", "../doas-rs"), ("--check", "--provider", "sudo-rs")):
            with self.subTest(combination=args):
                self.run_cli(*args, failure=True)

    def test_selection_rejects_modified_metadata_references_and_layers(self):
        with zipfile.ZipFile(self.path) as archive, tempfile.TemporaryDirectory() as work:
            data = archive.read(app.choice.IMAGE)
            image = Path(work) / "selector"
            image.write_bytes(data)
            app.choice.inspect(image)
            changes = [data[:-1], data + bytes(512),
                       data[:22] + b"000003e8" + data[30:],
                       data.replace(b"project/etc/passwd\0", b"project/entry.nith\0", 1)]
            for name, _, start, end in records(data, 0):
                if name in (b"etc/nixith/services/plan", b"bin/review", b"expected/sudo-rs/full/settings",
                            b"expected/doas-rs/compact/etc/nixith/access.plan", b"bin/sh"):
                    changes.append(data[:start] + bytes([data[start] ^ 1]) + data[start + 1:])
            self.assertEqual(len(changes), 9)
            for index, bad in enumerate(changes):
                with self.subTest(change=index):
                    image.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        app.choice.inspect(image)

    def test_preflight_seals_only_the_project_and_closes_both_fds(self):
        with zipfile.ZipFile(self.path) as archive, tempfile.TemporaryDirectory() as work:
            rows = app.validate(archive)
            path = Path(work) / "untrusted-name.nith"
            data = app.choice.example("sudo-rs")
            path.write_bytes(data)
            passed = []

            def preflight(cmd, *, pass_fds, stdin, **kwargs):
                self.assertEqual(stdin, sp.DEVNULL)
                self.assertEqual(len(pass_fds), 2)
                self.assertNotIn(str(path), " ".join(map(str, cmd)))
                self.assertNotIn(data.decode(), " ".join(map(str, cmd)))
                for fd in pass_fds:
                    with self.assertRaises(PermissionError):
                        os.pwrite(fd, b"x", 0)
                    passed.append(fd)
                image = Path(cmd[cmd.index("-initrd") + 1]).read_bytes()
                offset = archive.getinfo(app.choice.IMAGE).file_size
                self.assertEqual(details.sha(image[:offset]), rows[app.choice.IMAGE])
                (_, _, start, end), trailer = records(image, offset)
                self.assertEqual(image[start:end], data)
                self.assertEqual(trailer[-1], len(image))
                message = app.choice.CONTEXT + b"\nNX-SELECT accepted sudo-rs\nNIXITH-SHUTDOWN\n"
                return sp.CompletedProcess(cmd, 0, message)

            with patch.object(sp, "run", side_effect=preflight):
                self.assertEqual(app.choice.choose(archive, rows, path, True), "sudo-rs")
            self.assertEqual(len(passed), 2)
            for fd in passed:
                with self.assertRaises(OSError):
                    os.fstat(fd)
            for name in ("bzImage", app.choice.IMAGE):
                with self.subTest(name=name), patch.object(sp, "run") as launch:
                    with self.assertRaises(ValueError):
                        app.choice.choose(archive, {**rows, name: "0" * 64}, path, True)
                    launch.assert_not_called()
            with patch.object(sp, "run", side_effect=sp.TimeoutExpired("guest", 5)):
                with self.assertRaisesRegex(ValueError, "timed out"):
                    app.choice.choose(archive, rows, path, True)

    def test_review_uses_a_separate_minimal_guest(self):
        with zipfile.ZipFile(self.path) as archive, tempfile.TemporaryDirectory() as work:
            rows = app.validate(archive)
            image = Path(work) / "review"
            body = archive.read(app.review.IMAGE)
            image.write_bytes(body)
            app.review.verify(image, rows)
            guests = dict((name, body[start:end]) for name, _, start, end in records(body, 0) if name)
            self.assertEqual(guests.keys(), app.review.inventory().keys())
            self.assertIn(b"audit-diff", guests[b"bin/review"])
            self.assertIn(b"audit-compare", guests[b"bin/review"])
            self.assertFalse(any(name.startswith((b"project/", b"expected/", b"etc/pam", b"etc/passwd",
                                                  b"etc/shadow", b"bin/sudo", b"bin/nith")) for name in guests))
            bad = [body[:-1], body + bytes(512), body[:22] + b"000003e8" + body[30:],
                   body.replace(b"project\0", b"outside\0", 1)]
            for name in (b"bin/review", b"bin/access-rattle", b"etc/nixith/services/plan", b"bin/sh", b"init"):
                blob = guests[name]
                bad.append(body.replace(blob, bytes(len(blob)), 1))
            for index, value in enumerate(bad):
                with self.subTest(change=index):
                    image.write_bytes(value)
                    with self.assertRaises(ValueError):
                        app.review.inspect(image)

    def test_review_sealed_fixed_inputs_no_host_data_or_command_in_qemu_argv(self):
        with zipfile.ZipFile(self.path) as archive, tempfile.TemporaryDirectory() as work:
            rows = app.validate(archive)
            paths = [Path(work) / name for name in ("private-before.nith", "private-after.nith")]
            for path, provider in zip(paths, app.PROVIDERS, strict=True):
                path.write_bytes(app.choice.example(provider))
            words = ("/bin/id", "private argument", "", "--")
            values = [paths[0].read_bytes(), app.review.request(True, "anna", words), paths[1].read_bytes()]
            passed = []

            def preflight(cmd, *, pass_fds, stdin, **kwargs):
                self.assertEqual(stdin, sp.DEVNULL)
                self.assertEqual(len(pass_fds), 2)
                for secret in ("anna", "private", work, "/bin/id", "first.nith"):
                    self.assertNotIn(secret, " ".join(map(str, cmd)))
                self.assertIn("nixith.review-test=1", cmd[cmd.index("-append") + 1].split())
                self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
                self.assertFalse(set(cmd) & {"-drive", "-monitor", "-device", "-qmp", "-virtfs", "-netdev"})
                for fd in pass_fds:
                    with self.assertRaises(PermissionError):
                        os.pwrite(fd, b"x", 0)
                    passed.append(fd)
                data = Path(cmd[cmd.index("-initrd") + 1]).read_bytes()
                offset = archive.getinfo(app.review.IMAGE).file_size
                self.assertEqual(details.sha(data[:offset]), rows[app.review.IMAGE])
                *payload, trailer = records(data, offset)
                self.assertEqual([x[0] for x in payload],
                                 [b"project/first.nith", b"project/request", b"project/second.nith"])
                self.assertEqual([data[a:b] for _, _, a, b in payload], values)
                self.assertEqual(trailer[-1], len(data))
                mode = b"audit-compare" if audited else b"two"
                output = (app.review.CONTEXT + b"\nNX-REVIEW " + mode
                          + b" doas-rs command sudo-rs command\nNIXITH-SHUTDOWN\n")
                return sp.CompletedProcess(cmd, 0, output)

            for audited in (False, True):
                values[1] = app.review.request(True, "anna", words, audit_compare=audited)
                with patch.object(sp, "run", side_effect=preflight):
                    status, summary = app.review.review(archive, rows, paths, "anna", words, False,
                                                        audit_compare=audited)
                    self.assertEqual(status, 1)
                    self.assertEqual("Rust + Rattle" in summary, audited)
                    self.assertNotIn("private", summary)
            self.assertEqual(len(passed), 4)
            for fd in passed:
                with self.assertRaises(OSError):
                    os.fstat(fd)
            for name in ("bzImage", app.review.IMAGE):
                with self.subTest(name=name), patch.object(sp, "run") as launch:
                    with self.assertRaises(ValueError):
                        app.review.review(archive, {**rows, name: "0" * 64}, paths, "anna", words, True)
                    launch.assert_not_called()
            with patch.object(sp, "run", side_effect=sp.TimeoutExpired("guest", 5)):
                with self.assertRaisesRegex(ValueError, "timed out"):
                    app.review.review(archive, rows, paths, "anna", words, True)

    def test_paired_verifier_is_confined_to_doas(self):
        paired = details.PAIRED_LIBRARY
        verifier = b"bin/verdict-probe"
        with zipfile.ZipFile(self.path) as archive:
            for image in ("doas-rs.cpio", "sudo-rs.cpio", app.choice.IMAGE, app.review.IMAGE):
                with self.subTest(image=image):
                    data = archive.read(image)
                    layers = {name: (mode, start, end) for name, mode, start, end in records(data, 0)
                              if name is not None}
                    libraries = {name for name in layers if name.rsplit(b"/", 1)[-1] == b"libnx_policy.so"}
                    if image != "doas-rs.cpio":
                        self.assertFalse(libraries)
                        self.assertNotIn(verifier, layers)
                        continue
                    self.assertEqual(libraries, {paired})
                    for name in (paired, verifier):
                        mode, start, end = layers[name]
                        self.assertTrue(stat.S_ISREG(mode))
                        self.assertTrue(data[start:end].startswith(b"\x7fELF"))
                    _, start, end = layers[verifier]
                    marker = data.index(details.PAIRED_READY, start, end)
                    damaged = data[:marker] + b"?" + data[marker + 1:]
                    with self.assertRaises(ValueError):
                        details.read(damaged, "doas-rs")
                    _, start, _ = layers[paired]
                    damaged = data[:start] + b"?" + data[start + 1:]
                    with self.assertRaises(ValueError):
                        details.read(damaged, "doas-rs")

    def test_guest_must_match_provider_and_inputs(self):
        with zipfile.ZipFile(self.path) as archive:
            rows = app.validate(archive)
            for name in app.SCRIPTS:
                path = ROOT / "tools" / ("access_console.py" if name == "__main__.py" else name)
                self.assertEqual(archive.read(name), path.read_bytes())
            for provider in app.PROVIDERS:
                with self.subTest(provider=provider), ExitStack() as stack:
                    _, _, guest = app.load(archive, rows, stack, provider)
                    data = guest.read_bytes()
                    selected = details.read(data, provider)
                    self.assertEqual(selected.keys(), details.EXPECTED[provider].keys())
                    for other in (x for x in app.PROVIDERS if x != provider):
                        with self.assertRaises(ValueError):
                            details.read(data, other)
                    for key, _, start, end in records(data, 0):
                        if key is None or key not in selected:
                            continue
                        damaged = data[:start] + bytes([data[start] ^ 1]) + data[start + 1:]
                        with self.assertRaisesRegex(ValueError, "unexpected Access Lab contents"):
                            details.read(damaged, provider)
                    # Duplicate the first record without depending on its name or contents.
                    _, _, _, end = next(records(data, 0))
                    boundary = (end + 3) & ~3
                    with self.assertRaisesRegex(ValueError, "duplicate"):
                        details.read(data[:boundary] + data, provider)
                    with self.assertRaisesRegex(ValueError, "unexpected layer"):
                        details.read(data + bytes(512), provider)
                    with self.assertRaises(ValueError):
                        details.read(data[:-1], provider)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    Archive.path = parser.parse_args().archive.resolve(strict=True)
    unittest.main(argv=[sys.argv[0]])
