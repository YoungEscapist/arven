#!/usr/bin/env python3
"""Check package service commands in a synthetic guest archive, without QEMU."""
import os
from pathlib import Path
import stat
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from image import guest_executable  # noqa: E402


STORE = "/nix/store"
A = STORE + "/" + "a" * 32 + "-wrapper"
B = STORE + "/" + "b" * 32 + "-runtime"
COMMAND = A + "/bin/tool"
PROGRAM = B + "/libexec/tool"
DIRECTORY = stat.S_IFDIR | 0o755
LINK = stat.S_IFLNK | 0o777
PROGRAM_MODE = stat.S_IFREG | 0o755


class GuestCommands(unittest.TestCase):
    def setUp(self):
        self.files = {name: DIRECTORY for name in (
            "/bin", "/nix", STORE, A, A + "/bin", A + "/lib", B, B + "/libexec",
        )}
        self.files["/bin/console"] = self.files[PROGRAM] = PROGRAM_MODE
        self.links = {}

    def link(self, name, target):
        self.files[name] = LINK
        self.links[name] = target

    def accepts(self, command=COMMAND):
        return guest_executable(command, self.files, self.links)

    def test_demo_can_follow_guest_busybox_and_profile_links_without_host_reads(self):
        self.files["/bin/busybox"] = stat.S_IFREG | 0o555
        self.link("/bin/sh", "busybox")
        self.link("/profile", "profiles/1")
        for directory in ("/profiles", "/profiles/1", "/profiles/1/bin"):
            self.files[directory] = DIRECTORY
        self.link("/profiles/1/bin/tool", PROGRAM)
        with patch.object(os, "stat", side_effect=AssertionError), \
                patch.object(os, "readlink", side_effect=AssertionError), \
                patch.object(Path, "resolve", side_effect=AssertionError):
            for command in ("/bin/sh", "/profile/bin/tool", PROGRAM):
                self.assertTrue(guest_executable(command, self.files, self.links, personal=True), command)
            # Personal offline programs are root-owned and accessed as demo.
            self.files["/bin/busybox"] = stat.S_IFREG | 0o700
            self.files[B] = stat.S_IFDIR | 0o750
            for command in ("/bin/sh", "/profile/bin/tool", PROGRAM, "/bin/missing", "/usr/bin/env"):
                self.assertFalse(guest_executable(command, self.files, self.links, personal=True), command)
            self.assertTrue(self.accepts(PROGRAM))

    def test_personal_link_must_stay_inside_the_guest(self):
        for target in ("../../bin/console", "/bin/cycle", "/etc/passwd"):
            self.link("/bin/cycle", target)
            self.assertFalse(guest_executable("/bin/cycle", self.files, self.links, personal=True))

    def test_only_regular_executables_outside_store(self):
        self.assertTrue(self.accepts("/bin/console"))
        self.link("/bin/entry", PROGRAM)
        self.link("/nix/store-other", PROGRAM)
        for command in ("/bin/entry", "/nix/store-other", "/bin", "/bin/missing", "/bin/./console"):
            self.assertFalse(self.accepts(command), command)

    def test_relative_absolute_and_cross_package_links(self):
        self.assertTrue(self.accepts(PROGRAM))
        self.link(COMMAND, "../lib/local")
        self.link(A + "/lib/local", "../../" + B.split("/")[-1] + "/libexec/alias")
        self.link(B + "/libexec/alias", PROGRAM)
        # All data must come from the registry of entries even if a path has
        # the same spelling in the host's own Nix store.
        with patch.object(os, "stat", side_effect=AssertionError), \
                patch.object(os, "lstat", side_effect=AssertionError), \
                patch.object(os, "readlink", side_effect=AssertionError), \
                patch.object(Path, "resolve", side_effect=AssertionError):
            self.assertTrue(self.accepts())

    def test_intermediate_directory_link_before_parent_step(self):
        self.link(COMMAND, "../lib/runtime/../tool")
        self.link(A + "/lib/runtime", B + "/libexec//./nested")
        self.files[B + "/libexec/nested"] = DIRECTORY
        self.assertTrue(self.accepts())
        del self.files[B + "/libexec/nested"]
        self.assertFalse(self.accepts())
        # A regular file in place of a directory also blocks the traversal.
        self.files[B + "/libexec/nested"] = PROGRAM_MODE
        self.assertFalse(self.accepts())

    def test_alias_in_the_command_path(self):
        self.link(A + "/bin", B + "/libexec")
        self.assertTrue(self.accepts())
        self.link(A + "/bin", "/bin")
        self.files["/bin/tool"] = PROGRAM_MODE
        self.assertFalse(self.accepts())

    def test_reject_outside_targets_even_if_they_return_to_the_store(self):
        for target in ("/bin/console", "/nix/store-extra/command", "../../../bin/console",
                       "../../../nix/store/" + PROGRAM[len(STORE) + 1:],
                       STORE + "/../store/" + PROGRAM[len(STORE) + 1:]):
            with self.subTest(target=target):
                self.link(COMMAND, target)
                self.assertFalse(self.accepts())

    def test_missing_non_executable_and_unusable_targets(self):
        for target in ("", "missing", PROGRAM + "/", PROGRAM + "/.", PROGRAM + "/../tool",
                       B + "/libexec", PROGRAM + "\0", B + "/missing/../libexec/tool"):
            with self.subTest(target=target):
                self.link(COMMAND, target)
                self.assertFalse(self.accepts())
        self.link(COMMAND, PROGRAM)
        for mode in (stat.S_IFREG | 0o644, stat.S_IFIFO | 0o755, LINK):
            self.files[PROGRAM] = mode
            self.assertFalse(self.accepts())

    def test_loop_and_hop_limit(self):
        self.link(COMMAND, "self")
        self.link(A + "/bin/self", COMMAND)
        self.assertFalse(self.accepts())
        previous = COMMAND
        for i in range(39):
            current = A + f"/bin/step{i}"
            self.link(previous, current)
            previous = current
        self.link(previous, PROGRAM)
        self.assertTrue(self.accepts())
        self.link(previous, "other")
        self.link(A + "/bin/other", PROGRAM)
        self.assertFalse(self.accepts())

    def test_byte_limit_counts_the_unprocessed_suffix(self):
        # Repeated separators leave the guest target unchanged. The expanded
        # path includes the trailing program name after this directory link.
        folder = B + "/программы"
        self.files[folder] = DIRECTORY
        self.files[folder + "/tool"] = PROGRAM_MODE
        padding = 4095 - len(os.fsencode(folder + "/tool"))
        for extra in (0, 1):
            target = STORE + "/" * (padding + extra) + folder[len(STORE):]
            self.link(A + "/bin", target)
            self.assertEqual(self.accepts(), extra == 0)


if __name__ == "__main__":
    unittest.main()
