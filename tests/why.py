"""Explain the boot graph offline, from either a project or its canonical plan."""
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest


build = Path(os.environ.get("NINIT_TEST_BUILD", Path(__file__).resolve().parents[1] / "build")).absolute()
nith = build / "nith"


class Why(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.source = self.work / "private project.nith"

    def cli(self, *args, error=False):
        result = sp.run([nith, *args], stdin=sp.DEVNULL, capture_output=True, timeout=15,
                        cwd=self.work, env={"PATH": ""})
        self.assertEqual(result.returncode, int(error), (args, result.stderr))
        self.assertEqual(bool(result.stderr), error, result.stderr)
        if error:
            self.assertEqual(result.stdout, b"")
        self.assertNotIn(b"PRIVATE", result.stdout + result.stderr)
        self.assertFalse((self.work / "executed").exists())
        return result.stdout

    def compile(self, source, output="compiled"):
        self.source.write_text(source)
        directory = self.work / output
        self.cli("compile", self.source, directory)
        self.plan = directory / "plan"
        self.original = self.plan.read_bytes()

    def explain(self, name, *lines):
        expected = "".join(line + "\n" for line in lines).encode()
        self.assertEqual(self.cli("why", self.source, name), expected)
        self.assertEqual(self.cli("why", "--compiled", self.plan, name), expected)
        self.assertEqual(self.plan.read_bytes(), self.original)

    def test_imported_service_without_execution_or_private_fields(self):
        (self.work / "workers.nith").write_text('''
            service worker {
                type = oneshot
                exec = ["/bin/sh", "-c", "echo PRIVATE_ARGUMENT >executed"]
                stop_exec = ["/bin/sh", "-c", "echo PRIVATE_STOP >executed"]
                env = ["KEY=PRIVATE_SECRET"] uid = 45701 gid = 55112
                log = "/tmp/PRIVATE_LOG"
            }
            target console { requires = [worker] }
        ''')
        self.compile('import "workers.nith"\ntarget boot { requires = [console] }')
        self.explain("boot", "boot is the startup target")
        self.explain("worker", "worker is required by boot", "boot requires console", "console requires worker")
        # A compiled query must not load modules from the source directory.
        (self.work / "workers.nith").unlink()
        self.assertEqual(self.cli("why", "--compiled", self.plan, "console"),
                         b"console is required by boot\nboot requires console\n")

    def test_required_path_beats_direct_want_and_uses_shortest_then_name(self):
        self.compile('''
            target boot { requires = [zulu, alpha, beta] wants = [core] }
            target alpha { requires = [middle] }
            target middle { requires = [core] }
            target zulu { requires = [core] }
            target beta { requires = [core] }
            target core {}
        ''')
        self.explain("core", "core is required by boot", "boot requires beta", "beta requires core")

    def test_optional_route_is_stable_across_declaration_orders(self):
        units = ["target alpha { requires = [tool] }", "target zulu { wants = [tool] }",
                 "target beta { wants = [tool] }", "target tool { requires = [worker] }", "target worker {}"]
        for index, order in enumerate(("zulu, beta", "beta, zulu")):
            self.compile(f"target boot {{ wants = [alpha, fast] requires = [{order}] }}\n"
                         "target fast { requires = [worker] }\n" + "\n".join(units), f"order-{index}")
            self.explain("tool", "tool is optional at boot", "boot requires beta", "beta wants tool")
            self.explain("worker", "worker is optional at boot", "boot wants fast", "fast requires worker")
            units.reverse()

    def test_after_is_only_an_ordering_constraint(self):
        self.compile('''
            target boot { requires = [zulu] after = [manual] }
            target zulu { after = [manual] }
            target manual { after = [two, one] requires = [helper] }
            target one {}
            target two {}
            target helper {}
        ''')
        self.explain("manual", "manual is outside the boot transaction", "boot after manual (order only)",
                     "manual after one (order only)", "manual after two (order only)", "zulu after manual (order only)")
        self.explain("helper", "helper is outside the boot transaction")
        self.explain("zulu", "zulu is required by boot", "boot requires zulu")

    def test_every_plan_format(self):
        for version, settings in enumerate(("", "restart=on_failure", 'env=["A=PRIVATE"]',
                                            "isolation=basic", "workload=background"), 1):
            with self.subTest(version=version):
                self.compile('service tool { exec = ["/bin/PRIVATE"] ' + settings + ' }\n'
                             'target boot { wants = [tool] }', f"v{version}")
                self.assertTrue(self.original.startswith(f"ninit-{version}\n".encode()))
                self.explain("tool", "tool is optional at boot", "boot wants tool")

    def test_long_required_chain(self):
        names = ["boot", *(f"unit{i}" for i in range(4096))]
        edges = list(zip(names, names[1:]))
        self.compile("".join(f"target {a} {{ requires = [{b}] }}\n" for a, b in edges)
                     + f"target {names[-1]} {{}}")
        self.explain(names[-1], f"{names[-1]} is required by boot", *(f"{a} requires {b}" for a, b in edges))

    def test_bad_queries_and_noncanonical_plans_never_print_partial_answers(self):
        self.compile("target boot { requires = [base] }\ntarget base {}")
        for args in ((), (self.source,), ("--compiled", self.plan), (self.source, "unknown"),
                     ("--compiled", self.plan, "unknown"), (self.source, "boot", "extra"),
                     ("--compiled", self.plan, "boot", "extra")):
            self.cli("why", *args, error=True)
        for data in (self.original[:-1], self.original + b"\n", self.original.replace(b"+base", b"+base ")):
            self.assertNotEqual(data, self.original)
            self.plan.write_bytes(data)
            self.cli("why", "--compiled", self.plan, "base", error=True)
        for bad in ("target boot {", "target boot { requires = [missing] }",
                    "target boot { wants = [a] } target a { after = [boot] }"):
            self.source.write_text(bad)
            self.cli("why", self.source, "boot", error=True)


if __name__ == "__main__":
    unittest.main()
