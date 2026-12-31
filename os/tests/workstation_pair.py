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

CLIENT_REV = "7b02523d29edc610275f11a12f88894dc6c56918"
CLIENT_SHA = "732c83328b804b1b603f3f85761757b16f731ebe66a1e9dfbbc32e7fc67095f6"
BRUSH_REV = "fa462bdfe4973077b00f53293cbcc2f9867fe221"
BRUSH_NITH_REV = "264b9e5972e02ff47f484733f2f2b490ec20255d"
BRUSH_SHA = "359e6cf7aeca50002ccdb18fe4caa76b03d3b1d66637f2b5486b2508b77fbaab"
CLIENT = "doas-rs-system"
VARIANTS = ("normal", "login-deny", "verify-deny")


def compile_tools(out, *, brush=False):
    parent = out.parent.resolve(strict=True)
    require(not os.path.lexists(out) and not any(parent.is_relative_to(p)
            for p in ("/dev", "/sys", "/proc", "/nix")), "choose a new private build path")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".pair-build-") as tmp:
        stage = Path(tmp) / "tools"
        stage.mkdir(mode=0o700)
        if brush:
            check.pinned_client(stage / CLIENT, revision=BRUSH_REV, digest=BRUSH_SHA,
                                release="r21", language=BRUSH_NITH_REV)
        else:
            check.pinned_client(stage / CLIENT, revision=CLIENT_REV, digest=CLIENT_SHA, release="r16")
        auth.build(stage / "login", paired=True, brush=brush)
        check.compile_tools(stage / "verify", paired=True, brush=brush)
        stage.rename(out)


def fixture(tools, variant, *, brush=False):
    require(variant in VARIANTS, "unknown joint test variant")
    pinned = tools / CLIENT
    client = pinned if os.path.lexists(pinned) else access_policy.SYSTEM_CLIENT
    require(not client.is_symlink() and client.is_file()
            and auth.image.sha(client) == (BRUSH_SHA if brush else CLIENT_SHA),
            "expected the reviewed System policy simulator for this shell")
    access_policy.SYSTEM_CLIENT = client
    login = auth.fixture(tools / "login", "deny" if variant == "login-deny" else "normal",
                         paired=True, brush=brush)
    verify = check.fixture(tools / "verify", "deny" if variant == "verify-deny" else "normal",
                           paired=True, brush=brush)

    def install(root, args):
        require(verify(root, args) == args.setup, "verification replaced setup")
        return login(root, args)
    return install


def main():
    require(os.getuid() and os.geteuid(), "use an ordinary user for this offline test")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("compile", *VARIANTS))
    parser.add_argument("tools", type=Path)
    parser.add_argument("--brush", action="store_true", help="use the paired System r21 fixture")
    opt, rest = parser.parse_known_args()
    if opt.operation == "compile":
        require(not rest, "compile expects only its output directory")
        compile_tools(opt.tools, brush=opt.brush)
        return
    sys.argv[1:] = rest
    callback = fixture(opt.tools, opt.operation, brush=opt.brush)
    if opt.brush:
        console_install.main(paired_brush_setup=callback)
    else:
        console_install.main(installed_setup=callback)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"combined PAM test: {error}")
