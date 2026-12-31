#!/usr/bin/env python3
"""Build a test-only PAM login and post-login verification guest.

Both modules consult the account on the same encrypted disk. They use
separate PAM service files and processes. There is no executable action.
"""
import argparse
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

import workstation_login as auth
import workstation_verify as check
from workstation_login import require
import access_policy
import console_install

VARIANTS = ("normal", "login-deny", "verify-deny")


def compile_tools(out):
    parent = out.parent.resolve(strict=True)
    require(not os.path.lexists(out) and not any(parent.is_relative_to(p)
            for p in ("/dev", "/sys", "/proc", "/nix")), "choose a new private build path")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".pair-build-") as tmp:
        stage = Path(tmp) / "tools"
        stage.mkdir(mode=0o700)
        auth.build(stage / "login", paired=True)
        check.compile_tools(stage / "verify", paired=True)
        stage.rename(out)


def fixture(tools, variant):
    require(variant in VARIANTS, "unknown joint test variant")
    require(auth.image.sha(access_policy.SYSTEM_CLIENT)
            == "732c83328b804b1b603f3f85761757b16f731ebe66a1e9dfbbc32e7fc67095f6",
            "expected the reviewed System r16 policy simulator")
    login = auth.fixture(tools / "login", "deny" if variant == "login-deny" else "normal", paired=True)
    verify = check.fixture(tools / "verify", "deny" if variant == "verify-deny" else "normal", paired=True)

    def install(root, args):
        require(verify(root, args) == args.setup, "verification replaced setup")
        return login(root, args)
    return install


def main():
    require(os.getuid() and os.geteuid(), "use an ordinary user for this offline test")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("compile", *VARIANTS))
    parser.add_argument("tools", type=Path)
    opt = parser.parse_args(sys.argv[1:3])
    if opt.operation == "compile":
        require(len(sys.argv) == 3, "compile expects only its output directory")
        compile_tools(opt.tools)
        return
    del sys.argv[1:3]
    console_install.main(installed_setup=fixture(opt.tools, opt.operation))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"combined PAM test: {error}")
