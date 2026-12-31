#!/usr/bin/env python3
"""Check the personal Nith archive and RAM-only draft on two tiny guest images."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import stat
import struct
import subprocess as sp
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import home_archive as fixtures
from home_archive import ARM, EMPTY, PRIVATE, SNAPSHOT, X86, builder, guest, image, vm_diff
import home_store
import profile_start

DRAFT = ('# Личный черновик\r\npackages "catalog.lock" "native" [hello, ripgrep]\n'
         'target boot {}\n').encode()
SAVED = SimpleNamespace(number=5, data=SNAPSHOT)


class ProfileArchive(unittest.TestCase):
    # Reuse the two user images and the distinct ARM kernel with a home port.
    generation = fixtures.HomeArchive.generation
    user_profiles = fixtures.HomeArchive.user_profiles
    publish = fixtures.HomeArchive.publish

    def setUp(self):
        fixtures.HomeArchive.setUp(self)
        self.profiles = {}
        for target in guest.TARGETS:
            layer = self.profiles[target] = self.work / ("profile-" + target)
            tree = layer / "tree"
            tree.mkdir(parents=True)
            (tree / "profile-client").write_text(target)
            image.cpio(tree, layer / "profile.cpio")
            base = self.folders[target]
            info = json.loads((base / "generation.json").read_bytes())
            manifest = dict(format="nixith-profile-layer-1", target=target, base=image.sha(base / "initrd"),
                            kernel=info["objects"]["kernel"], layer=image.sha(layer / "profile.cpio"))
            (layer / "manifest.json").write_text(json.dumps(manifest))
            # The builder must not package unrelated files beside its inputs.
            (layer / "profile.nith").write_bytes(DRAFT)
        self.modes = dict(user=True, home=self.layers, profile=self.profiles)

    def single_file(self, data, offset, expected, permission, content, *, gid=1000):
        entry, trailer = vm_diff.records(data, offset)
        name, mode, start, end = entry
        self.assertEqual((name, mode), (expected, stat.S_IFREG | permission))
        uid, actual_gid, links = (int(data[offset + i:offset + i + 8], 16) for i in (22, 30, 38))
        self.assertEqual((uid, actual_gid, links), (0, gid, 1))
        self.assertEqual(data[start:end], content)
        self.assertEqual(trailer[:2], (None, 0))
        return trailer[-1]

    def test_exact_layer_order_and_no_private_inputs_in_archive(self):
        self.publish(**self.modes)
        before = self.path.read_bytes()
        with zipfile.ZipFile(self.path) as archive:
            self.assertTrue(archive.comment.startswith(guest.PROFILE))
            self.assertEqual(set(archive.namelist()), set(guest.PROFILE_LIMITS))
            for name in archive.namelist():
                self.assertNotIn(DRAFT, archive.read(name))
                self.assertNotIn(PRIVATE, archive.read(name))
        for target, name in guest.TARGETS.items():
            base, home = self.folders[target], self.layers[target]
            for store, draft in ((None, None), (None, DRAFT), (EMPTY, None), (EMPTY, DRAFT), (SAVED, None)):
                with self.subTest(target=target, store=store, draft=bool(draft)), ExitStack() as stack:
                    _, fds, files = guest.load(self.path, stack, target, store=store, draft=draft)
                    for fd in fds:
                        self.assertFalse(os.get_inheritable(fd))
                        flags = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
                        self.assertEqual(fcntl.fcntl(fd, fcntl.F_GET_SEALS) & flags, flags)
                    kernel, ramdisk = (file.read_bytes() for file in files)
                    selected = home if target == ARM and store is not None else base
                    self.assertEqual(kernel, (selected / name).read_bytes())
                    prefix = (base / "initrd").read_bytes()
                    if store is not None:
                        prefix += (home / "home.cpio").read_bytes()
                    prefix += (self.profiles[target] / "profile.cpio").read_bytes()
                    self.assertTrue(ramdisk.startswith(prefix))
                    end = len(prefix)
                    if draft is not None:
                        end = self.single_file(ramdisk, end, b"etc/nixith/user/profile.nith", 0o640, draft)
                    if store is not None:
                        seed = struct.pack(">Q", store.number) + (store.data or b"")
                        end = self.single_file(ramdisk, end, b"etc/nixith/home.seed", 0o440, seed)
                    self.assertEqual(end, len(ramdisk))
        self.assertEqual(self.path.read_bytes(), before)

    def test_draft_requires_profile_and_fresh_session(self):
        for kind, modes, stores in (("plain", dict(user=True), (None,)),
                                    ("home", dict(user=True, home=self.layers), (None, EMPTY)),
                                    ("profile", self.modes, (SAVED,))):
            self.path = self.work / (kind + ".pyz")
            self.publish(**modes)
            for target in guest.TARGETS:
                for store in stores:
                    with self.subTest(kind=kind, target=target), ExitStack() as stack, self.assertRaises(ValueError):
                        guest.load(self.path, stack, target, store=store, draft=DRAFT)

    def test_explicit_activation_is_memory_only_and_cannot_use_saved_drafts(self):
        self.publish(**self.modes)
        before = self.path.read_bytes()
        for target in guest.TARGETS:
            base = self.folders[target]
            prefix = (base / "initrd").read_bytes() + (self.profiles[target] / "profile.cpio").read_bytes()
            for store in (EMPTY, SAVED):
                with ExitStack() as stack, self.assertRaises(ValueError):
                    guest.load(self.path, stack, target, draft=DRAFT, store=store, activate=True)
            with ExitStack() as stack, self.assertRaises(ValueError):
                guest.load(self.path, stack, target, activate=True)
            with ExitStack() as stack:
                _, fds, (_, initrd) = guest.load(self.path, stack, target, draft=DRAFT, activate=True)
                data = initrd.read_bytes()
                self.assertTrue(data.startswith(prefix))
                end = self.single_file(data, len(prefix), b"etc/nixith/user/profile.nith", 0o640, DRAFT)
                entry, trailer = vm_diff.records(data, end)
                name, mode, start, stop = entry
                self.assertEqual((name, mode), (b"bin/console", stat.S_IFREG | 0o755))
                self.assertEqual(data[start:stop].count(b"/bin/nixith apply"), 1)
                self.assertNotIn(DRAFT, data[start:stop])
                self.assertEqual(trailer[-1], len(data))
                self.assertTrue(fcntl.fcntl(fds[1], fcntl.F_GET_SEALS) & fcntl.F_SEAL_WRITE)
        self.assertEqual(self.path.read_bytes(), before)

    def startup_inputs(self):
        consoles = {target: self.work / (target + ".console") for target in guest.TARGETS}
        for target, path in consoles.items():
            path.write_bytes(profile_start.console(target))
        return consoles

    def test_v2_uses_exact_embedded_console_only_on_explicit_activation(self):
        consoles = self.startup_inputs()
        self.publish(**self.modes, consoles=consoles)
        before = self.path.read_bytes()
        with zipfile.ZipFile(self.path) as archive:
            self.assertTrue(archive.comment.startswith(guest.START_PROFILE))
            self.assertEqual(set(archive.namelist()), set(guest.START_LIMITS))
            for name in archive.namelist():
                self.assertNotIn(DRAFT, archive.read(name))
                self.assertNotIn(PRIVATE, archive.read(name))
        with patch.object(profile_start, "console", side_effect=AssertionError("unexpected host script")):
            for target, path in consoles.items():
                expected = path.read_bytes()
                path.unlink()
                prefix = ((self.folders[target] / "initrd").read_bytes()
                          + (self.profiles[target] / "profile.cpio").read_bytes())
                for store in (EMPTY, SAVED):
                    with ExitStack() as stack, self.assertRaises(ValueError):
                        guest.load(self.path, stack, target, draft=DRAFT, store=store, activate=True)
                with ExitStack() as stack, self.assertRaises(ValueError):
                    guest.load(self.path, stack, target, activate=True)
                for activate in (False, True):
                    with self.subTest(target=target, activate=activate), ExitStack() as stack:
                        _, fds, (_, initrd) = guest.load(self.path, stack, target, draft=DRAFT, activate=activate)
                        data = initrd.read_bytes()
                        self.assertTrue(data.startswith(prefix))
                        offset = self.single_file(data, len(prefix), b"etc/nixith/user/profile.nith", 0o640, DRAFT)
                        if activate:
                            offset = self.single_file(data, offset, b"bin/console", 0o755, expected, gid=0)
                        self.assertEqual(offset, len(data))
                        self.assertTrue(fcntl.fcntl(fds[1], fcntl.F_GET_SEALS) & fcntl.F_SEAL_WRITE)
        self.assertEqual(self.path.read_bytes(), before)

    def test_reject_incomplete_swapped_or_changed_startup_scripts_on_build(self):
        consoles = self.startup_inputs()
        for changes in (dict(profile=None, consoles=consoles), dict(consoles={X86: consoles[X86]}),
                        dict(consoles={**consoles, "unknown": consoles[X86]}),
                        dict(consoles={X86: consoles[ARM], ARM: consoles[X86]})):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.publish(**{**self.modes, **changes})
            self.assertFalse(self.path.exists())
        write = builder.write
        wrong = self.work / "other.console"
        wrong.write_bytes(consoles[X86].read_bytes() + b"# changed after validation\n")

        def substitute(archive, name, path):
            write(archive, name, wrong if name == f"{X86}/boot-console" else path)

        with patch.object(builder, "write", side_effect=substitute), self.assertRaises(ValueError):
            self.publish(**self.modes, consoles=consoles)
        self.assertFalse(self.path.exists())

    def test_incomplete_activation_rejected_before_fingerprinting(self):
        consoles = self.startup_inputs()
        script = consoles[X86].read_bytes()
        for part in (b"\nexec /bin/sh -i", b'test "$(id -u)" = 1000 &&', b"test ! -e /etc/nixith/home.seed",
                     b"busybox cmp", b"boot-attempt", b"</dev/null", b"NIXITH-TTY"):
            with self.subTest(missing=part), self.assertRaises(ValueError):
                consoles[X86].write_bytes(script.replace(part, b""))
                self.publish(**self.modes, consoles=consoles)
            self.assertFalse(self.path.exists())
        for part in (b"\0", b"\r", b"/dev/ttyAMA0", b"/bin/nixith apply"):
            with self.subTest(extra=part), self.assertRaises(ValueError):
                consoles[X86].write_bytes(script.replace(b"umask 077", b"umask 077\n# " + part))
                self.publish(**self.modes, consoles=consoles)
            self.assertFalse(self.path.exists())

    def test_v2_binds_both_consoles_even_for_the_other_cpu(self):
        self.publish(**self.modes, consoles=self.startup_inputs())
        with zipfile.ZipFile(self.path) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
            key = archive.comment
        changed = self.work / "different.pyz"
        for target, other in ((X86, ARM), (ARM, X86)):
            member = f"{target}/boot-console"
            script = members[member]
            for label, replacement in (("checksum", script + b"\n"), ("missing", None),
                                       ("oversize", b"x" * 16385), ("other", members[f"{other}/boot-console"]),
                                       ("shebang", script[1:]), ("apply", script.replace(b" apply", b" plan")),
                                       ("downgrade", script)):
                with zipfile.ZipFile(changed, "w") as archive:
                    archive.comment = key if label != "downgrade" else guest.PROFILE + key.split()[1]
                    for name, data in members.items():
                        if name != member:
                            archive.writestr(name, data)
                        elif replacement:
                            archive.writestr(name, replacement)
                with self.subTest(target=target, label=label), ExitStack() as stack, self.assertRaises(ValueError):
                    guest.load(changed, stack, other)

    def test_only_v2_standalone_offers_activation_for_a_fresh_session(self):
        cwd = self.work / "recipient"
        cwd.mkdir()
        draft = cwd / "profile.nith"
        draft.write_bytes(DRAFT)
        store = cwd / "home"
        env = dict(PATH="", HOME=str(cwd), TMPDIR=str(cwd))

        def cli(*args, expected=2):
            process = sp.run([sys.executable, "-I", self.path, *args], cwd=cwd, env=env, stdin=sp.DEVNULL,
                             text=True, capture_output=True, timeout=15)
            self.assertNotIn("Traceback", process.stderr)
            self.assertEqual(process.returncode, expected, (args, process.stderr))
            return process.stdout + process.stderr

        self.publish(**self.modes)
        self.assertNotIn("--boot-profile", cli("--help", expected=0))
        cli("--boot-profile", draft)
        self.path = self.work / "v2.pyz"
        self.publish(**self.modes, consoles=self.startup_inputs())
        self.assertIn("--boot-profile", cli("--help", expected=0))
        self.assertEqual(cli("--check", expected=0).count(" + home + profile"), 2)
        cli("--boot-prof", draft)
        self.assertIn("only once", cli("--boot-profile", draft, "--boot-profile=other.nith"))
        for flags in (["--home", store], ["--config", draft], ["--check"], ["--history"], ["--restore", "1"],
                      ["--home", store, "--restore", "1"], ["--home", store, "--save-config", cwd / "out.nith"]):
            with self.subTest(flags=flags):
                cli("--boot-profile", draft, *flags)
        self.assertEqual(list(cwd.iterdir()), [draft])
        self.assertEqual(draft.read_bytes(), DRAFT)

    def test_reject_incomplete_or_mixed_profile_pairs(self):
        for changes in (dict(user=False), dict(lab=True), dict(home=None), dict(profile={X86: self.profiles[X86]}),
                        dict(profile={**self.profiles, "extra": self.profiles[X86]}),
                        dict(profile={X86: self.profiles[ARM], ARM: self.profiles[X86]})):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.publish(**{**self.modes, **changes})
            self.assertFalse(self.path.exists())

    def test_fresh_fingerprint_does_not_allow_the_wrong_base_or_transport_kernel(self):
        for target in guest.TARGETS:
            path = self.profiles[target] / "manifest.json"
            original = path.read_bytes()
            info = json.loads(original)
            for change in (dict(base="a" * 64), dict(kernel=image.sha(self.layers[ARM] / "Image")),
                           dict(format="nixith-home-layer-1"), dict(extra=True)):
                path.write_text(json.dumps({**info, **change}))
                with self.subTest(target=target, change=change), self.assertRaises(ValueError):
                    self.publish(**self.modes)
                self.assertFalse(self.path.exists())
            path.write_bytes(original)

    def test_reject_profile_change_while_packing(self):
        write = builder.write
        wrong = self.work / "wrong"
        wrong.write_bytes(b"unexpected profile layer")
        for member in sorted(guest.PROFILE_LIMITS.keys() - guest.HOME_LIMITS.keys()):
            def substitute(archive, name, path):
                write(archive, name, wrong if member == name else path)

            with self.subTest(member=member), patch.object(builder, "write", side_effect=substitute), \
                    self.assertRaises(ValueError):
                self.publish(**self.modes)
            self.assertFalse(self.path.exists())

    def test_reject_changed_layers_launcher_and_fingerprint_after_publication(self):
        self.publish(**self.modes)
        with zipfile.ZipFile(self.path) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
            key = archive.comment
        changed = self.work / "changed.pyz"
        for target, other in ((X86, ARM), (ARM, X86)):
            for member, replacement in (
                (f"{target}/profile.cpio", members[f"{other}/profile.cpio"]),
                (f"{target}/home.cpio", members[f"{target}/profile.cpio"]),
                # A space preserves all parsed manifest fields but invalidates its fingerprint.
                (f"{target}/profile.json", members[f"{target}/profile.json"] + b" "),
                ("home_vm.py", members["home_vm.py"] + b"\n"),
                ("__main__.py", members["__main__.py"] + b"\n"),
                (None, guest.PROFILE + b"0" * 64),
                (None, guest.HOME + key.removeprefix(guest.PROFILE)),
            ):
                with zipfile.ZipFile(changed, "w") as archive:
                    archive.comment = key if member else replacement
                    for name, data in members.items():
                        archive.writestr(name, replacement if member == name else data)
                stores = (EMPTY,) if member == f"{target}/home.cpio" else (None, EMPTY)
                for store in stores:
                    with self.subTest(target=target, member=member, store=store), ExitStack() as stack, \
                            self.assertRaises(ValueError):
                        guest.load(changed, stack, target, store=store)

    def test_local_reader_imports_no_modules_from_the_input(self):
        self.publish(**self.modes)
        with zipfile.ZipFile(self.path) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        # Give the archive its own consistent fingerprint and a deliberately
        # incompatible entrypoint. The host checks these bytes only as data.
        for name in (*guest.PROGRAMS, *guest.HOME_PROGRAMS):
            members[name] = b'raise Exception("unexpected execution of embedded code")\n'
        changed = self.work / "data.pyz"
        with zipfile.ZipFile(changed, "x") as archive:
            archive.comment = guest.fingerprint(
                members, {t: members[f"{t}/generation.json"] for t in guest.TARGETS}, user=True,
                home={t: members[f"{t}/home.json"] for t in guest.TARGETS},
                profile={t: members[f"{t}/profile.json"] for t in guest.TARGETS})
            for name, data in members.items():
                archive.writestr(name, data)

        def invoke(archive, *more, code=0, mode="user"):
            preview = Path(__file__).resolve().parents[1] / "preview"
            cmd = [sys.executable, "-B", preview, mode, "--archive", archive, "--check", *more]
            p = sp.run(cmd, cwd=self.work, stdin=sp.DEVNULL, capture_output=True, timeout=10,
                       env=dict(PATH="", HOME=str(self.work), TMPDIR=str(self.work),
                                NIXITH_USER="/missing", NIXITH_USER_ARM64="/missing"))
            self.assertNotIn(b"Traceback", p.stderr)
            self.assertEqual(p.returncode, code, p.stderr)
            return p.stdout

        self.assertEqual(invoke(changed).count(b"Verified "), 2)
        self.assertEqual(invoke(changed, "--system", ARM).count(b"Verified "), 1)
        self.assertEqual(invoke(changed, "--packages", "--system", X86).count(b"Verified "), 1)
        store = self.work / "no store"
        invoke(changed, "--home", store)
        self.assertFalse(store.exists())
        invoke(changed, "--config", "my.nith", code=2)
        invoke(changed, mode="demo", code=2)
        invoke(changed, "--network", code=2)
        link = self.work / "link.pyz"
        link.symlink_to(changed)
        invoke(link, code=1)
        pipe = self.work / "pipe.pyz"
        os.mkfifo(pipe)
        invoke(pipe, code=1)
        changed.write_bytes(b"not a zip file")
        invoke(changed, code=1)
        self.path = self.work / "ordinary-user.pyz"
        self.publish(user=True)
        invoke(self.path, code=1)

    def test_cli_check_history_and_config_are_distinct(self):
        self.publish(**self.modes)
        cwd = self.work / "recipient"
        cwd.mkdir()
        draft = cwd / "my draft.nith"
        draft.write_bytes(DRAFT)
        draft.chmod(0o600)
        env = dict(PATH="", HOME=str(cwd), TMPDIR=str(cwd), QEMU="/missing/qemu", QEMU_AARCH64="/missing/arm")

        def cli(*args, expected=0):
            p = sp.run([sys.executable, "-I", self.path, *args], cwd=cwd, env=env, stdin=sp.DEVNULL,
                       text=True, capture_output=True, timeout=15)
            self.assertNotIn("Traceback", p.stderr)
            self.assertEqual(p.returncode, expected, (args, p.stderr))
            return p.stdout + p.stderr

        store = cwd / "new home"
        for flags in (["--history"], ["--history", "--check"], ["--home", store, "--history", "--config", draft],
                      ["--config", draft, "--check"], ["--home", store, "--config", draft, "--restore", "1"],
                      ["--home", store, "--history", "--system", ARM], ["--home", store, "--history", "--tcg"]):
            with self.subTest(flags=flags):
                cli(*flags, expected=2)
        self.assertEqual(cli("--check").count(" + home + profile"), 2)
        self.assertIn(ARM, cli("--home", store, "--check", "--system", ARM))
        self.assertIn("No saved", cli("--home", store, "--history"))
        self.assertEqual(list(cwd.iterdir()), [draft])
        with home_store.Store(store) as history:
            history.publish(SNAPSHOT)
        before = {item.name: item.read_bytes() for item in store.iterdir()}
        self.assertIn("already supplies", cli("--home", store, "--config", draft, expected=1))
        self.assertIn("\tOK", cli("--home", store, "--history"))
        self.assertEqual({item.name: item.read_bytes() for item in store.iterdir()}, before)
        self.assertEqual(draft.read_bytes(), DRAFT)

        output = cwd / "saved draft.nith"
        for flags in ([], ["--home", store, "--history"], ["--home", store, "--check"],
                      ["--home", store, "--config", draft], ["--home", store, "--system", ARM],
                      ["--home", store, "--tcg"], ["--home", store, "--memory", "640"]):
            with self.subTest(flags=flags):
                cli(*flags, "--save-config", output, expected=2)
        cli("--home", store, "--save-config", output, expected=1)
        self.assertFalse(output.exists())
        with home_store.Store(store) as history:
            record = struct.pack(">BHI", 1, len(b"profile.nith"), len(DRAFT)) + b"profile.nith" + DRAFT
            history.publish(b"NXHOME1\n" + struct.pack(">I", 2) + SNAPSHOT[12:] + record)
        cli("--home", store, "--save-config", output, "--restore", "2")
        self.assertEqual(output.read_bytes(), DRAFT)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        self.assertEqual(set(cwd.iterdir()), {draft, store, output})
        cli("--home", store, "--save-config", output, expected=1)
        self.assertEqual(output.read_bytes(), DRAFT)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    unittest.main()
