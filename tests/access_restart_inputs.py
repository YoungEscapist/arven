#!/usr/bin/env python3
"""Check that the offline reboot observer requires evidence from a fresh verifier."""
import unittest

import vm_access_reboot as reboot

READY = "NX-REBOOT supervised verifier, Rust and Rattle 544/544"
STOP = "NX-REBOOT clean verifier stop, socket removed"
ENTER = "NX-IDENTITY-ENTERED"
REQUEST = "NX-REBOOT fresh authorization"
IDLE = "NX-REBOOT fresh runtime, unit stopped"
DONE = "NX-REBOOT one result, service stopped"
TEST_VALUE = b"fixture-data-must-stay-private"


class RestartInputs(unittest.TestCase):
    def observe(self, trace, *, phase="after-started", encrypted=False, supervised=True, sync=False):
        serial = ("\r\n".join(trace) + "\r\n").encode("utf-8")
        medium = reboot.disk.ENCRYPTED if encrypted else reboot.disk.ACCESS
        reboot.report(phase, serial, (TEST_VALUE,), medium, paired=supervised, sync_rename=sync)

    def rejected(self, trace, **kwargs):
        with self.assertRaises(ValueError) as caught:
            self.observe(trace, **kwargs)
        self.assertNotIn(TEST_VALUE.decode(), str(caught.exception))

    def test_require_supervisor_and_new_confirmation(self):
        valid = ["NX-REBOOT Linux 7.4.0 after-started", IDLE, READY,
                 "NX-REBOOT completed action not replayed", REQUEST, ENTER, DONE, STOP,
                 "NX-REBOOT ext4 unmounted", "NIXITH-SHUTDOWN"]
        self.observe(valid)
        for i in range(len(valid)):
            self.rejected(valid[:i] + valid[i+1:])
            self.rejected(valid[:i+1] + valid[i:])
            if i + 1 < len(valid):
                self.rejected(valid[:i] + [valid[i+1], valid[i]] + valid[i+2:])
        legacy = [line for line in valid if line not in (READY, STOP)]
        self.observe(legacy, supervised=False)
        self.rejected(valid, supervised=False)
        self.rejected(legacy)
        for bad in (ENTER, "NX-REBOOT failed stage", "ninit: nx-verifier failed", "NX-RECOVERED published",
                    "NX-REBOOT " + TEST_VALUE.decode(), "$argon2"):
            self.rejected(valid[:3] + [bad] + valid[3:])

    def test_encrypted_recovery_and_fresh_volume_are_distinct(self):
        valid = ["NX-REBOOT LUKS2 opened, ext4 recovery", "NX-REBOOT Linux 7.4.0 after-started",
                 IDLE, READY, "NX-REBOOT completed action not replayed", REQUEST, ENTER, DONE,
                 STOP, "NX-REBOOT ext4 unmounted", "NX-REBOOT LUKS2 closed, ext4 clean", "NIXITH-SHUTDOWN"]
        self.observe(valid, encrypted=True)
        self.rejected(valid)
        self.rejected([valid[0].replace("recovery", "clean"), *valid[1:]], encrypted=True)
        self.rejected([*valid[:-2], valid[-1]], encrypted=True)
        self.rejected([*valid[:3], READY.replace("544/544", "543/544"), *valid[4:]], encrypted=True)

    def test_flushed_rename_requires_live_writer_and_published_outcome(self):
        for step in ("revoke-rename", "restore-rename", "password-rename"):
            cut = "cut-" + step
            trace = ["NX-REBOOT Linux 7.4.0 " + cut, IDLE, READY,
                     "NX-REBOOT flushed rename, writer still waiting", "NX-REBOOT cut=" + step]
            self.observe(trace, phase=cut, sync=True)
            self.rejected(trace, phase=cut)
            self.rejected(trace[:3] + trace[4:], phase=cut, sync=True)
            after = "after-" + step
            trace = ["NX-REBOOT Linux 7.4.0 " + after, IDLE, READY, "NX-RECOVERED published",
                     "NX-REBOOT " + reboot.STEPS[step], REQUEST, ENTER, DONE, STOP,
                     "NX-REBOOT ext4 unmounted", "NIXITH-SHUTDOWN"]
            self.observe(trace, phase=after, sync=True)
            trace[3] = "NX-RECOVERED staged"
            self.rejected(trace, phase=after, sync=True)
            self.observe(trace, phase=after)

    def test_diagnostic_entry_depends_on_cut_point(self):
        for step in reboot.STEPS:
            phase = "cut-" + step
            start = ["NX-REBOOT Linux 7.4.0 " + phase, IDLE, READY]
            end = ["NX-REBOOT cut=" + step]
            count = int(step in {"started", "stopped"})
            self.observe(start + [ENTER] * count + end, phase=phase)
            self.rejected(start + [ENTER] * (1 - count) + end, phase=phase)
            self.rejected(start + [ENTER, ENTER] + end, phase=phase)
            self.rejected(start + [ENTER] * count + end + [STOP], phase=phase)


if __name__ == "__main__":
    unittest.main()
