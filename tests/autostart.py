"""Edit boot requirements offline without rewriting the source or starting services."""
import os
from pathlib import Path
import re
import subprocess as sp
import tempfile
import unittest


build = Path(os.environ.get("NINIT_TEST_BUILD", Path(__file__).resolve().parents[1] / "build")).absolute()
nith = build / "nith"


class Autostart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.source = self.work / "private project.nith"
        self.edited = self.work / "result.nith"

    def cli(self, *args, error=False):
        result = sp.run([nith, *args], stdin=sp.DEVNULL, capture_output=True, timeout=15,
                        cwd=self.work, env={"PATH": ""})
        self.assertEqual(result.returncode, int(error), (args, result.stderr))
        self.assertEqual(bool(result.stderr), error, result.stderr)
        if error:
            self.assertEqual(result.stdout, b"")
        return result.stdout.decode()

    def edit(self, text, *args, error=False, check=True):
        self.source.write_bytes(text.encode())
        before = self.source.stat()
        files = set(self.work.iterdir())
        output = self.cli("autostart", self.source, *args, error=error)
        after = self.source.stat()
        self.assertEqual((before.st_ino, before.st_ctime_ns), (after.st_ino, after.st_ctime_ns))
        self.assertEqual(self.source.read_bytes(), text.encode())
        self.assertEqual(set(self.work.iterdir()), files)
        if check and not error:
            self.edited.write_bytes(output.encode())
            self.cli("check", self.edited)
        return output

    def why(self, name):
        return [line.split() for line in self.cli("why", self.edited, name).splitlines()]

    def assert_direct(self, name):
        self.assertIn(["boot", "requires", name], self.why(name))

    def assert_outside(self, name):
        self.assertFalse(any(len(row) == 3 and row[1] in ("requires", "wants") for row in self.why(name)))

    def test_enable_disable_idempotent_with_absent_or_empty_list(self):
        declarations = ('service worker-1.dev { exec = ["/bin/sh", "-c", "echo x >executed"] }\n'
                        'target tools {}\ntarget manual {}\n')
        for body in ("", "requires=[]", "after=[manual]", "# requires=[tools]\nrequires=[# empty\n]"):
            with self.subTest(body=body):
                original = declarations + "target boot {" + body + "}"
                active = self.edit(original, "enable", "worker-1.dev", "tools")
                self.assertTrue(active.startswith(declarations))
                self.assert_direct("worker-1.dev")
                self.assert_direct("tools")
                self.assert_outside("manual")
                self.assertEqual(self.edit(active, "enable", "tools", "worker-1.dev"), active)
                idle = self.edit(active, "disable", "tools", "worker-1.dev")
                self.assertTrue(idle.startswith(declarations))
                self.assert_outside("worker-1.dev")
                self.assert_outside("tools")
                self.assertEqual(self.edit(idle, "disable", "worker-1.dev"), idle)

    def test_crlf_comments_and_unrelated_declarations_survive_removing_runs(self):
        prefix = ('# Проверка target boot { requires = [ghost] }\r\n'
                  'service a { exec = ["/bin/echo", "requires=[c] # literal"] }\r\n'
                  'target b {}\r\ntarget c {}\r\ntarget d {}\r\ntarget e {}\r\n')
        suffix = '\r\ntarget other { requires = [a, e] }\r\n'
        original = (prefix + 'target boot { requires = [a, # начало\r\n b, c # middle, ] #\r\n'
                    ' , d, # penultimate\r\n e # конец\r\n ] } # trailing' + suffix)
        partial = self.edit(original, "disable", "a", "c", "e")
        for name in ("b", "d"):
            self.assert_direct(name)
        for name in ("a", "c", "e"):
            self.assert_outside(name)
        empty = self.edit(partial, "disable", "b", "d")
        for name in ("b", "d"):
            self.assert_outside(name)
        added = self.edit(empty, "enable", "d")
        self.assert_direct("d")
        for text in (partial, empty, added):
            self.assertTrue(text.startswith(prefix) and text.endswith(suffix))
            self.assertEqual(re.findall(r"#[^\r\n]*", text), re.findall(r"#[^\r\n]*", original))
            self.assertNotRegex(text, r"(?<!\r)\n|\r(?!\n)")

    def test_disabling_the_last_path_is_a_batch_operation(self):
        for edge in ("requires", "wants"):
            for direct in ("", ", worker"):
                with self.subTest(edge=edge, direct=direct):
                    source = (f"target boot {{ requires = [top{direct}] }}\n"
                              f"target top {{ {edge} = [middle] }}\n"
                              "target middle { requires = [worker] }\ntarget worker {}")
                    self.edit(source, "disable", "worker", error=True)
                    self.edit(source, "disable", "worker", "top")
                    self.assert_outside("worker")
                    self.assert_outside("top")

    def test_optional_and_ordering_edges_are_not_rewritten(self):
        source = ("target boot { wants=[soft] after=[late] requires=[first, last] }\n"
                  "target first { after=[last] }\ntarget last {}\ntarget soft {}\ntarget late {}")
        for args in (("enable", "soft"), ("disable", "first", "soft"), ("enable", "late")):
            self.edit(source, *args, error=True)
        self.edit(source, "disable", "last")
        self.assert_direct("first")
        self.assert_outside("last")
        self.assertIn(["boot", "wants", "soft"], self.why("soft"))
        self.assertIn(["boot", "after", "late"], [row[:3] for row in self.why("late")])

    def test_many_requirements_beyond_personal_package_limit(self):
        names = [f"unit{i}" for i in range(150)]
        source = "".join(f"target {name} {{}}\n" for name in names)
        source += "target boot { requires = [" + ", ".join(names) + "] }"
        self.edit(source, "disable", names[128], names[-1])
        self.assert_direct(names[127])
        self.assert_direct(names[-2])
        self.assert_outside(names[128])
        self.assert_outside(names[-1])

    def test_package_programs_do_not_need_a_lock_for_the_edit(self):
        for platform in ("native", "x86_64-linux"):
            prefix = (f'packages "catalog.lock" "{platform}" [hello, ripgrep] optional [fd]\n'
                      'service probe { type=oneshot exec=["pkg:ripgrep/rg", "--version"] '
                      'stop_exec=["pkg:hello/hello"] }\n')
            active = self.edit(prefix + "target boot {}", "enable", "probe", check=False)
            self.assertTrue(active.startswith(prefix))
            self.assertRegex(active, r"requires\s*=\s*\[\s*probe\s*\]")
            idle = self.edit(active, "disable", "probe", check=False)
            self.assertTrue(idle.startswith(prefix))
            self.assertNotIn("probe", idle[len(prefix):])

    def test_bad_arguments_and_cycle_never_print_partial_source(self):
        source = "target boot {}\ntarget one {}\ntarget two { after=[boot] }"
        for args in ((), ("enable",), ("restart", "one"), ("enable", "one", "one"),
                     ("disable", "one", "one"), ("enable", "one", "missing"), ("disable", "missing"),
                     ("enable", "boot"), ("disable", "boot"), ("enable", "one", "two")):
            with self.subTest(args=args):
                self.edit(source, *args, error=True)

    def test_reject_imports_even_if_the_dependency_is_local_and_reject_invalid_graphs(self):
        (self.work / "module.nith").write_text("target unrelated {}")
        for source in ('import "module.nith"\ntarget boot {}', 'service boot { exec=["/bin/true"] }',
                       'target other {}', 'target boot {} target boot {}', 'target boot { requires=[missing] }',
                       'target boot { wants=[tool] after=[tool] }', 'target boot { requires=[tool,tool] }',
                       'target boot {} target cycle { after=[cycle] }', 'target boot {'):
            with self.subTest(source=source):
                self.edit("target tool {}\n" + source, "enable", "tool", error=True)


if __name__ == "__main__":
    unittest.main()
