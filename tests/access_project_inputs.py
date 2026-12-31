#!/usr/bin/env python3
"""Exercise access-project preparation and reject altered bundled inputs."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import access_project as app  # noqa: E402


class PrepareInputs(unittest.TestCase):
    nith = Path("build/nith-host")
    ninit = Path("build/ninit")
    engine = Path("build/access-rattle")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="access-project-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "config"
        shutil.copytree(app.CONFIG, self.config)
        self.policies = {"action": self.config / "access-pam.nith",
                         "service": self.config / "access-service.nith",
                         "sudo": self.config / "access-sudo.nith"}
        self.policy_constants = {"action": "ACTION_POLICY", "service": "SERVICE_POLICY",
                                 "sudo": "SUDO_POLICY"}
        self.constants = [patch.object(app, "CONFIG", self.config)]
        self.constants.extend(patch.object(app, key, self.policies[name])
                              for name, key in self.policy_constants.items())
        for item in self.constants:
            item.start()
            self.addCleanup(item.stop)

    def prepare(self, name, *, alternate=False):
        work = Path(tempfile.mkdtemp(prefix="work-" + name + "-", dir=self.root))
        return app.prepare(work,
                           self.policies[name], self.nith, self.ninit, self.engine,
                           alternate=alternate)

    @contextmanager
    def changed(self, path, old, new):
        original = path.read_bytes()
        self.assertEqual(original.count(old), 1, f"expected one input token in {path.name}")
        path.write_bytes(original.replace(old, new))
        try:
            yield
        finally:
            path.write_bytes(original)

    def test_three_bundled_policies(self):
        self.assertEqual(self.prepare("action").proposal.provider, "doas-rs")
        self.assertEqual(self.prepare("service").proposal.provider, "doas-rs")
        self.assertEqual(self.prepare("sudo").proposal.provider, "sudo-rs")

    def test_alternate_revision_changes_only_service_graph(self):
        project = self.prepare("action", alternate=True)
        self.assertIsNotNone(project.alternate)
        self.assertEqual(project.alternate, (project.services / "plan").read_bytes().replace(
            b"\x004000\x00", b"\x003500\x00"))

    def test_private_copy_survives_replacement_of_policy_source(self):
        policy = self.policies["action"]
        original = policy.read_bytes()
        real_export = app.export
        seen = []

        def replace_then_export(source, dest, nith, ninit, accounts):
            seen.append(source.read_bytes())
            policy.write_bytes(b"replacement after private snapshot\n")
            return real_export(source, dest, nith, ninit, accounts)

        try:
            with patch.object(app, "export", side_effect=replace_then_export):
                self.prepare("action")
            self.assertEqual(seen, [original])
            self.assertEqual(policy.read_bytes(), b"replacement after private snapshot\n")
        finally:
            policy.write_bytes(original)

    def test_rejects_changed_command_graph_settings_hostname_revocation_provider_and_foreign_policy(self):
        action = self.policies["action"]
        service = self.policies["service"]
        with self.changed(service, b"/bin/check-access", b"/bin/false"):
            with self.assertRaises(ValueError):
                self.prepare("service")
        with self.changed(service, b"start_timeout = 4s", b"start_timeout = 3s"):
            with self.assertRaises(ValueError):
                self.prepare("service")
        with self.changed(action, b"init = ninit", b"init = ninit\n    desktop = iwc"):
            with self.assertRaises(ValueError):
                self.prepare("action")
        with self.changed(action, b'hostname = "access-test"', b'hostname = "other-test"'):
            with self.assertRaises(ValueError):
                self.prepare("action")
        with self.changed(self.config / "access-revoked.nith",
                          b"/libexec/nixith/identity", b"/bin/true"):
            with self.assertRaises(ValueError):
                self.prepare("action")
        with self.changed(self.policies["sudo"], b"provider = sudo-rs", b"provider = doas-rs"):
            with self.assertRaisesRegex(ValueError, "unexpected diagnostic rule"):
                self.prepare("sudo")
        with self.changed(action, b'"--uid"]]', b'"--gid"]]'):
            with self.assertRaisesRegex(ValueError, "unexpected diagnostic rule"):
                self.prepare("action")
        with self.assertRaises(ValueError):
            app.prepare(self.root / "foreign-work", self.config / "foreign.nith",
                        self.nith, self.ninit, self.engine)
        with self.assertRaises(ValueError):
            self.prepare("service", alternate=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ninit", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--nith", type=Path, default=Path("build/nith-host"))
    args = parser.parse_args()
    PrepareInputs.nith, PrepareInputs.ninit, PrepareInputs.engine = args.nith, args.ninit, args.engine
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(PrepareInputs))
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
