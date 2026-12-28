#!/usr/bin/env python3
"""Exercise signed local catalogue reuse with only python3 on PATH."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import image  # noqa: E402
import local_index  # noqa: E402

X86 = "x86_64-linux"
ARM = "aarch64-linux"


def snapshot(folder):
    return {p.relative_to(folder): (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
            for p in folder.rglob("*") if p.is_file()}


class LocalReuse(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.registry = self.work / "registry"
        self.registry.mkdir(mode=0o700)
        self.project = self.work / "project"
        self.entry = self.project / "system.nith"
        self.lock = self.project / "catalog.lock"
        commands = self.work / "bin"
        commands.mkdir()
        (commands / "python3").symlink_to(sys.executable)
        self.env = dict(PATH=str(commands), HOME=str(self.work), TMPDIR=str(self.work),
                        PYTHONDONTWRITEBYTECODE="1", NIXITH_CATALOGS=str(self.registry),
                        NINIT_TREE=str(image.ninit.resolve()), NIT_TREE=str(image.nit.resolve()))
        sample = (image.nit / "catalog/small.tsv").read_text().splitlines()
        self.revision = sample[0].split("\t")[1]
        self.base = [line for line in sample[1:] if line.split("\t")[1] != "busybox"]

    def sign(self, *names, revision=None, version=None):
        rows = self.base.copy()
        for platform, digit, default in ((X86, "1", "1.0"), (ARM, "2", "2.0")):
            for name in names:
                value = version or default
                path = f"/nix/store/{digit * 32}-{name}-{value}"
                rows.append(f"{platform}\t{name}\t{value}\t{path}")
        header = f"nit-index-v1\t{revision or self.revision}\t{len(rows)}"
        data = ("\n".join([header, *sorted(rows)]) + "\n").encode("ascii")
        source = self.work / "input.tsv"
        source.write_bytes(data)
        directory = self.registry / local_index.digest(data)
        signer = image.nit.resolve() / "target/local-sign"
        sp.run([signer, source, directory], env=self.env, cwd=self.work, check=True, timeout=15)
        return directory

    def cli(self, *args, error=None):
        state = self.work / "unused-state"
        result = sp.run([root / "nixith-vm", "--state", state, *args], env=self.env,
                        cwd=self.work, timeout=30, capture_output=True, text=True)
        self.assertFalse(state.exists())
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, args)
            self.assertEqual(result.stdout, "")
            self.assertNotIn("Traceback", result.stderr)
            if error:
                self.assertIn(error, result.stderr)
            else:
                self.assertEqual((result.returncode, result.stderr), (1, ""))
        return result.stdout

    def test_search_deduplicates_names_and_filters_platform(self):
        self.sign("alpha")
        self.sign("beta")
        before = snapshot(self.registry)
        expected = [f"{name}\t{version}\t{system}\n"
                    for system, name, version, _ in (line.split("\t") for line in self.base) if system == X86]
        expected += ["alpha\t1.0\tx86_64-linux\n", "beta\t1.0\tx86_64-linux\n"]
        self.assertEqual(self.cli("search"), "".join(sorted(expected)))
        self.assertEqual(self.cli("search", "LpH"), "alpha\t1.0\tx86_64-linux\n")
        self.assertEqual(self.cli("search", "ALP", "--system", ARM), "alpha\t2.0\taarch64-linux\n")
        self.assertEqual(self.cli("search", "busybox", error=""), "")
        self.assertEqual(snapshot(self.registry), before)

    def test_union_and_repeated_lock_preserve_keys_and_project(self):
        self.sign("alpha")
        self.sign("beta")
        self.cli("init", self.project, "--no-nix", "--packages", "alpha", "--optional", "beta")
        combined = self.registry / local_index.lock_id(self.lock)
        self.assertEqual(len(list(self.registry.iterdir())), 3)
        records = (combined / "index.tsv").read_text().splitlines()[1:]
        names = {line.split("\t")[1] for line in self.base} | {"alpha", "beta"}
        self.assertEqual([line.split("\t")[:2] for line in records],
                         [[target, name] for target in (ARM, X86) for name in sorted(names)])
        listing = self.cli("packages", self.entry)
        self.assertIn("alpha\t1.0\tboot\n", listing)
        self.assertIn("beta\t1.0\toptional\n", listing)
        project = snapshot(self.project)
        registry = snapshot(self.registry)
        self.assertIn("Unchanged", self.cli("lock", self.entry, "--no-nix"))
        self.assertEqual(snapshot(self.project), project)
        self.assertEqual(snapshot(self.registry), registry)

    def test_subset_for_new_project_and_relock_without_nix(self):
        self.sign("alpha", "beta")
        # Even when the fallback is allowed, an existing local slice comes first.
        self.cli("init", self.project, "--packages", "alpha")
        self.assertIn("alpha\t1.0\tboot\n", self.cli("packages", self.entry))
        self.assertNotIn(b"\nbeta\t", self.lock.read_bytes())
        self.entry.write_text(self.entry.read_text().replace("ripgrep, alpha", "ripgrep, beta"))
        self.assertIn("Updated", self.cli("lock", self.entry, "--no-nix"))
        self.assertIn("beta\t1.0\tboot\n", self.cli("packages", self.entry))
        self.assertNotIn(b"\nalpha\t", self.lock.read_bytes())

    def test_arm_selection_uses_arm_store_path(self):
        self.sign("alpha")
        self.cli("init", self.project, "--system", ARM, "--no-nix", "--packages", "alpha")
        data = self.lock.read_text()
        self.assertIn("\taarch64-linux\t", data)
        self.assertIn(f"\nalpha\t2.0\t/nix/store/{'2' * 32}-alpha-2.0\n", data)
        self.assertIn("alpha\t2.0\tboot\n", self.cli("packages", self.entry))

    def test_missing_and_stale_names_do_not_change_files(self):
        self.sign("stale", revision="0" * 40)
        self.sign("alpha")
        before = snapshot(self.registry)
        self.assertEqual(self.cli("search", "stale", error=""), "")
        self.cli("init", self.project, "--no-nix", "--packages", "stale", error="stale")
        self.assertFalse(self.project.exists())
        self.cli("init", self.project, "--no-nix", "--packages", "alpha")
        self.entry.write_text(self.entry.read_text().replace("ripgrep, alpha", "ripgrep, alpha, unavailablepkg"))
        old = snapshot(self.project)
        self.cli("lock", self.entry, "--no-nix", error="unavailablepkg")
        self.assertEqual(snapshot(self.project), old)
        self.assertEqual(snapshot(self.registry), before)

    def test_bad_signature_stops_search_and_publication(self):
        self.sign("alpha")
        sig = self.sign("beta") / "index.sig"
        data = sig.read_bytes()
        sig.write_bytes(bytes([data[0] ^ 1]) + data[1:])
        before = snapshot(self.registry)
        self.cli("search", error="signature")
        self.cli("init", self.project, "--no-nix", "--packages", "alpha", "beta", error="signature")
        self.assertFalse(self.project.exists())
        self.assertEqual(snapshot(self.registry), before)

    def test_conflicting_local_rows_preserve_exact_existing_lock(self):
        self.sign("alpha")
        self.cli("init", self.project, "--no-nix", "--packages", "alpha")
        self.sign("alpha", version="9.0")
        before = snapshot(self.registry)
        project = snapshot(self.project)
        self.cli("search", "alpha", error="conflicting")
        other = self.work / "other"
        self.cli("init", other, "--no-nix", "--packages", "alpha", error="conflicting")
        self.assertFalse(other.exists())
        self.assertIn("Unchanged", self.cli("lock", self.entry, "--no-nix"))
        self.assertEqual(snapshot(self.project), project)
        self.assertEqual(snapshot(self.registry), before)


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("use a regular user")
    unittest.main()
