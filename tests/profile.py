"""Portable Nith user profiles. The package catalogue is a synthetic fixture."""
import os
from pathlib import Path
import stat
import subprocess as sp
import sys
import tempfile
import unittest

from user_generations import Session, manager, nith

X86 = "x86_64-linux"
ARM = "aarch64-linux"
PROGRAMS = ("fd", "hello", "jq", "ripgrep", "tree")
CHOICE = 'packages "catalog.lock" "native" [ripgrep, hello] optional [fd, jq, tree]'
GRAPH = ('service probe { type = oneshot exec = ["pkg:ripgrep/rg", "native"] '
         'stop_exec = ["pkg:hello/hello"] }\r\ntarget boot { requires = [probe] }\n')
SOURCE = '# Профиль "native"\r\n' + CHOICE + ' # optional [xyz]\n' + GRAPH


def store(name, platform):
    prefix = "a" if platform == ARM else "b"
    return f"/nix/store/{prefix * 32}-{name}-1"


def catalogue(platform=X86, names=PROGRAMS):
    text = f"nit-lock-v1\tnit-index-v1\t{'c' * 40}\t{platform}\tsha256:{'0' * 52}\t{len(names)}\n"
    return (text + ''.join(f"{n}\t1\t{store(n, platform)}\n" for n in names)).encode()


class Profile(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "Мой профиль"
        self.project.mkdir()
        self.entry = self.project / "draft.nith"
        self.lock = self.project / "catalog.lock"
        self.out = self.root / "export"
        self.entry.write_bytes(SOURCE.encode())
        self.lock.write_bytes(catalogue())
        self.entry.chmod(0o600)
        self.lock.chmod(0o600)

    def cli(self, *args, error=None):
        p = sp.run([nith, *args], cwd=self.project, env={"PATH": ""}, stdin=sp.DEVNULL,
                   capture_output=True, timeout=8)
        self.assertEqual(p.returncode, int(error is not None), (args, p))
        if error is not None:
            self.assertTrue(p.stderr and error.encode() in p.stderr, (args, p))
            self.assertEqual(p.stdout, b"")
        return p.stdout

    def export(self, platform=X86, *, error=None):
        args = ("--system", platform, self.entry, self.out)
        self.assertEqual(self.cli("profile", *args, error=error), b"")
        if error is not None:
            self.assertFalse(os.path.lexists(self.out))
            self.cli("profile", "--commands", *args, error=error)
            self.assertFalse(os.path.lexists(self.out))

    def test_native_selection_and_resolved_graph_for_each_architecture(self):
        for target in (X86, ARM):
            with self.subTest(target=target):
                self.lock.write_bytes(catalogue(target))
                self.out = self.root / target
                self.export(target)
                self.assertEqual({p.name for p in self.out.iterdir()},
                                 {"services", "profile.nith", "catalog.lock", "nit.lock"})
                self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
                for name in ("profile.nith", "catalog.lock", "nit.lock"):
                    self.assertEqual(stat.S_IMODE((self.out / name).stat().st_mode), 0o600)
                materialized = self.out / "profile.nith"
                expected = SOURCE.replace(CHOICE, CHOICE.replace('"native"', f'"{target}"'))
                self.assertEqual(materialized.read_bytes(), expected.encode())
                self.assertEqual((self.out / "catalog.lock").read_bytes(), catalogue(target))
                self.assertEqual((self.out / "nit.lock").read_bytes(), catalogue(target, ["hello", "ripgrep"]))
                self.assertEqual(self.entry.read_bytes(), SOURCE.encode())
                self.assertEqual(self.lock.read_bytes(), catalogue(target))
                # Nothing outside the output directory is needed to compile this copy.
                self.lock.unlink()
                check = self.root / f"{target}-check"
                self.cli("compile", materialized, check)
                if os.getenv("ENGINE"):
                    verifier = Path(__file__).resolve().parents[1] / "ninit/verify.py"
                    sp.run([sys.executable, verifier, os.environ["ENGINE"], check / "plan"],
                           check=True, timeout=130)
                for name in ("plan", "dispatch"):
                    self.assertEqual((self.out / "services" / name).read_bytes(), (check / name).read_bytes())
                plan = (check / "plan").read_bytes()
                self.assertIn(f"{store('ripgrep', target)}/bin/rg\0native".encode(), plan)
                self.assertIn(f"{store('hello', target)}/bin/hello".encode(), plan)
                sp.run([manager, "--check", self.out / "services"], check=True,
                       capture_output=True, timeout=5)

    def test_commands_match_the_exported_plan_without_changing_files(self):
        def files(folder):
            return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}

        for target in (X86, ARM):
            with self.subTest(target=target):
                self.lock.write_bytes(catalogue(target))
                self.out = self.root / target
                self.export(target)
                out = self.root / (target + "-commands")
                args = ("profile", "--commands", "--system", target, self.entry, out)
                commands = self.cli(*args)
                self.assertEqual(commands, self.cli("commands", "--compiled", out / "services/plan"))
                self.assertEqual(commands, (f"probe\texec\t{store('ripgrep', target)}/bin/rg\n"
                                            f"probe\tstop_exec\t{store('hello', target)}/bin/hello\n").encode())
                self.cli(*args, error="")
                self.assertEqual(files(out), files(self.out))
        self.cli("profile", "--system", "--commands", X86, self.entry, self.out, error="usage")
        self.cli("profile", "--commands", "--commands", "--system", X86, self.entry, self.out, error="usage")

    def test_requests_reads_only_the_draft_before_catalogue_selection(self):
        self.lock.unlink()
        expected = b"fd\nhello\njq\nripgrep\ntree\n"
        self.assertEqual(self.cli("requests", "--user", self.entry), expected)
        # A blocking read of either neighbour would time out.
        os.mkfifo(self.lock)
        os.mkfifo(self.project / "other.nith")
        self.assertEqual(self.cli("requests", "--user", self.entry.name), expected)
        self.assertEqual(self.entry.read_bytes(), SOURCE.encode())
        self.cli("requests", self.entry, error="expected system")
        self.cli("requests", "--with-system", self.entry, error="expected system")
        self.cli("requests", "--user", error="usage")
        self.cli("requests", "--user", "--with-system", self.entry, error="usage")
        self.cli("requests", "--with-system", "--user", self.entry, error="usage")
        self.cli("requests", "--user", self.entry, "extra", error="usage")
        self.entry.write_text('packages "catalog.lock" "native" [pkg]\n')
        self.assertEqual(self.cli("requests", "--user", self.entry), b"pkg\n")
        self.entry.write_text(SOURCE + 'import "other.nith"')
        self.cli("requests", "--user", self.entry, error="imports")
        for tail in (b"service bad {", b"\xff"):
            self.entry.write_bytes(SOURCE.encode() + tail)
            self.cli("requests", "--user", self.entry, error="")
        self.assertTrue(stat.S_ISFIFO(self.lock.stat().st_mode))

    def test_request_roles_preserve_byte_order_without_opening_a_catalogue(self):
        self.lock.unlink()
        cmd = ("requests", "--user", "--roles")
        expected = b"fd\toptional\nhello\trequired\njq\toptional\nripgrep\trequired\ntree\toptional\n"
        self.assertEqual(self.cli(*cmd, self.entry), expected)
        os.mkfifo(self.lock)
        self.assertEqual(self.cli(*cmd, self.entry.name), expected)
        names = b"".join(row.split(b"\t")[0] + b"\n" for row in expected.splitlines())
        self.assertEqual(self.cli("requests", "--user", self.entry), names)
        self.assertEqual(self.entry.read_bytes(), SOURCE.encode())
        self.entry.write_text('packages "catalog.lock" "native" [custom]\n')
        self.assertEqual(self.cli(*cmd, self.entry), b"custom\trequired\n")
        self.entry.write_text('packages "catalog.lock" "native" [item] optional [hello, ripgrep]\n')
        self.assertEqual(self.cli(*cmd, self.entry), b"hello\toptional\nitem\trequired\nripgrep\toptional\n")
        self.assertTrue(stat.S_ISFIFO(self.lock.stat().st_mode))

    def test_request_roles_require_the_exact_command_and_complete_input(self):
        for args in (("--roles",), ("--roles", self.entry), ("--user", "--roles"),
                     ("--roles", "--user", self.entry), ("--user", self.entry, "--roles"),
                     ("--with-system", "--roles", self.entry), ("--user", "--roles", "--roles"),
                     ("--user", "--roles", self.entry, "extra")):
            with self.subTest(args=args):
                self.cli("requests", *args, error="usage")
        for tail in (b"service bad {", b"\xff", b'import "other.nith"'):
            self.entry.write_bytes(SOURCE.encode() + tail)
            self.cli("requests", "--user", "--roles", self.entry, error="")

    def test_edit_preserves_source_and_does_not_require_a_catalogue(self):
        self.lock.unlink()
        add = ("packages", "--user", self.entry.name, "add")
        output = self.cli(*add, "jq")
        self.assertEqual(self.entry.read_bytes(), SOURCE.encode())
        self.assertEqual(output, SOURCE.replace("[ripgrep, hello] optional [fd, jq, tree]",
                                              "[ripgrep, hello, jq] optional [fd, tree]").encode())
        self.entry.write_bytes(output)
        self.assertEqual(self.cli(*add, "jq"), output)
        reduced = self.cli("packages", "--user", self.entry, "remove", "jq")
        self.assertEqual(reduced, SOURCE.replace("[fd, jq, tree]", "[fd, tree, jq]").encode())
        self.cli(*add, "jq", "jq", error="duplicate")
        self.cli("packages", "--user", self.entry, "remove", "hello", "jq", "ripgrep", error="last")
        self.cli("packages", self.entry, "add", "tree", error="expected system")
        self.assertFalse(self.lock.exists())
        self.assertEqual(self.entry.read_bytes(), output)

    def test_forget_cancels_requests_and_removes_empty_optional_without_a_catalogue(self):
        self.lock.unlink()
        cmd = ("packages", "--user", self.entry)
        # A requested program may not yet be present in the offline image.
        self.entry.write_bytes(self.cli(*cmd, "add", "hyperfine"))
        self.assertIn(b"hyperfine\n", self.cli("requests", "--user", self.entry))
        self.assertEqual(self.cli(*cmd, "forget", "hyperfine"), SOURCE.encode())
        self.entry.write_bytes(self.cli(*cmd, "remove", "hyperfine"))
        self.assertIn(b"optional [fd, jq, tree, hyperfine]", self.entry.read_bytes())
        self.assertIn(b"hyperfine\n", self.cli("requests", "--user", self.entry))
        self.entry.write_bytes(self.cli(*cmd, "forget", "tree", "hyperfine", "fd", "jq"))
        self.assertEqual(self.entry.read_bytes(), SOURCE.replace(" optional [fd, jq, tree]", "").encode())
        self.assertEqual(self.cli("requests", "--user", self.entry), b"hello\nripgrep\n")
        self.assertFalse(self.lock.exists())
        self.assertEqual(self.cli(*cmd, "forget", "hello"),
                         self.entry.read_bytes().replace(b"[ripgrep, hello]", b"[ripgrep]"))

    def test_forget_rejects_bad_names_and_system_projects_without_partial_output(self):
        cmd = ("packages", "--user", self.entry.name, "forget")
        for names, why in (([], "128"), (["fd", "unknown"], "not declared"), (["fd", "fd"], "duplicate"),
                           (["hello", "hello"], "duplicate"), (["ripgrep", "hello"], "last required"),
                           (["fd", "-bad"], "invalid package"), (["x"] * 129, "128")):
            with self.subTest(names=names):
                self.cli(*cmd, *names, error=why)
        self.assertEqual(self.entry.read_bytes(), SOURCE.encode())
        self.assertEqual(self.lock.read_bytes(), catalogue())
        for platform in (X86, ARM):
            system = 'system { hostname = "vm" init = ninit }\n' + CHOICE.replace('"native"', f'"{platform}"')
            self.entry.write_text(system)
            self.cli("packages", self.entry, "forget", "fd", error="expected add or remove")
            self.cli(*cmd, "fd", error="expected packages")
            self.assertEqual(self.entry.read_text(), system)

    def test_separate_grammar_and_limits(self):
        system = 'system { hostname = "vm" init = ninit }\n'
        for draft in (
            system + SOURCE, SOURCE + system, GRAPH + CHOICE, SOURCE + CHOICE,
            SOURCE + 'import "x.nith"', SOURCE.replace("catalog.lock", "other.lock"),
            SOURCE.replace('"native"', f'"{X86}"'), SOURCE.replace(CHOICE, 'packages "catalog.lock" "native"'),
            SOURCE.replace("optional [fd", "optional [hello"), SOURCE.replace("hello]", "ripgrep]"),
        ):
            with self.subTest(draft=draft):
                self.entry.write_bytes(draft.encode())
                self.export(error="")
                self.cli("requests", "--user", self.entry, error="")
                self.cli("requests", "--user", "--roles", self.entry, error="")
                self.cli("packages", "--user", self.entry, "add", "tree", error="")
                self.cli("packages", "--user", self.entry, "forget", "tree", error="")
        names = [f"n{i:03}" for i in range(128)]
        self.entry.write_text('packages "catalog.lock" "native" [n000] optional [' +
                              ", ".join(names[1:]) + ']\ntarget boot {}\n')
        self.lock.write_bytes(catalogue(X86, names))
        self.assertEqual(self.cli("requests", "--user", self.entry), ("\n".join(names) + "\n").encode())
        expected = "n000\trequired\n" + "".join(f"{name}\toptional\n" for name in names[1:])
        self.assertEqual(self.cli("requests", "--user", "--roles", self.entry), expected.encode())
        self.cli("packages", "--user", self.entry, "add", "n128", error="128")
        self.cli("packages", "--user", self.entry, "add", "n127")
        self.cli("profile", "--system", X86, self.entry.name, "relative")
        self.assertEqual((self.project / "relative/nit.lock").read_bytes(), catalogue(X86, ["n000"]))
        self.entry.write_text(self.entry.read_text().replace("n127]", "n127, n128]"))
        self.cli("requests", "--user", self.entry, error="128")
        self.cli("requests", "--user", "--roles", self.entry, error="128")
        self.export(error="128")

    def test_invalid_export_leaves_no_partial_output(self):
        self.export(ARM, error="platform mismatch")
        self.export("native", error="unsupported")
        self.lock.write_bytes(catalogue().replace(b"tree-1", b"../tree-1"))
        self.export(error="invalid package")
        self.lock.write_bytes(catalogue())
        for draft, error in (
            (SOURCE.replace("pkg:ripgrep/rg", "pkg:jq/jq"), "optional"),
            (SOURCE.replace("tree]", "absent]"), "absent from lock"),
            (SOURCE.replace("[probe]", "[missing]"), "missing"),
        ):
            self.entry.write_bytes(draft.encode())
            self.export(error=error)
        self.entry.write_bytes(SOURCE.encode())
        self.export()
        marker = self.out / "keep"
        marker.write_text("unchanged")
        self.cli("profile", "--system", X86, self.entry, self.out, error="")
        self.assertEqual(marker.read_text(), "unchanged")

    def test_regular_owned_single_link_inputs_and_fresh_output_only(self):
        for file in (self.entry, self.lock):
            other = self.root / "other"
            file.rename(other)
            for form in ("symlink", "hardlink", "fifo", "writable", "oversized"):
                with self.subTest(file=file.name, form=form):
                    if form == "symlink":
                        file.symlink_to(other)
                    elif form == "hardlink":
                        os.link(other, file)
                    elif form == "fifo":
                        os.mkfifo(file)
                    elif form == "writable":
                        file.write_bytes(other.read_bytes())
                        file.chmod(0o620)
                    else:
                        with file.open("wb") as stream:
                            stream.truncate((2 if file == self.entry else 1) * 1024 * 1024 + 1)
                    self.export(error="")
                    if file == self.entry:
                        self.cli("requests", "--user", file, error="")
                        self.cli("requests", "--user", "--roles", file, error="")
                        self.cli("packages", "--user", file, "add", "tree", error="")
                    file.unlink()
            other.rename(file)
        alias = self.root / "link"
        alias.symlink_to(self.project)
        self.cli("requests", "--user", alias / self.entry.name, error="")
        self.cli("requests", "--user", "--roles", alias / self.entry.name, error="")
        self.cli("profile", "--system", X86, alias / self.entry.name, self.out, error="")
        self.assertFalse(self.out.exists())
        self.cli("profile", "--system", X86, self.entry, alias / "new", error="")
        self.assertFalse((self.project / "new").exists())
        self.out.symlink_to(self.project / "missing")
        self.cli("profile", "--system", X86, self.entry, self.out, error="")
        self.assertTrue(self.out.is_symlink())
        self.assertFalse((self.project / "missing").exists())

    @unittest.skipUnless(os.getuid() and os.geteuid(), "requires an ordinary user")
    def test_exported_profile_with_a_live_user_manager(self):
        # The temporary worker and the report use local executables. The fake
        # catalogue is never installed or used to execute a store program.
        session = Session(self.root, "profile")
        self.entry.write_text(CHOICE + "\n" + session.new.read_text())
        self.export()
        entry = self.out / "profile.nith"
        with session.running():
            token, worker = session.worker(1)
            plan = sp.check_output([nith, "plan", "--socket", session.socket, entry],
                                   env=session.env, timeout=8, text=True)
            self.assertIn(f"revision {token} {session.scope}", plan)
            self.assertIn("start report", plan)
            self.assertEqual(session.worker(1), (token, worker))
            session.cli("apply", "--if-revision", token, entry)
            self.assertEqual(session.worker(2)[1], worker)
            self.assertEqual((session.root / "current/plan").read_bytes(),
                             (self.out / "services/plan").read_bytes())
            session.cli("rollback")
            self.assertEqual(session.worker(1)[1], worker)


if __name__ == "__main__":
    os.umask(0o077)
    unittest.main()
