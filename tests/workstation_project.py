#!/usr/bin/env python3
"""Exercise the Workstation project compiler against local Nith builds."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "configs/console"
COMPILER = ROOT / "tools/workstation_system.py"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def copy_project(work, label):
    path = work / label
    (path / "etc").mkdir(parents=True)
    for key in ("next.nith", "workstation.nith", "etc/passwd", "etc/group", "etc/hosts"):
        shutil.copyfile(BASE / key, path / key)
    return path


def invoke(source, args, *, succeeds, contains=()):
    command = [sys.executable, "-B", str(COMPILER), str(source), "--ninit", str(args.ninit),
               "--nith", str(args.nith), "--engine", str(args.engine)]
    result = sp.run(command, cwd=ROOT, stdin=sp.DEVNULL, capture_output=True,
                    timeout=90)
    require((result.returncode == 0) is succeeds,
            f"unexpected compiler status for {source}: {result.stderr.decode(errors='replace')}")
    output = result.stdout.decode("utf-8")
    if succeeds:
        require(not result.stderr, f"unexpected compiler stderr: {result.stderr!r}")
        require(all(fragment in output for fragment in contains),
                f"compiler report lacks expected fields: {contains!r}")
    else:
        require(not result.stdout and result.stderr and result.stderr.splitlines()[-1].startswith(b"workstation system: "),
                f"unexpected rejection output: {result.stdout!r} {result.stderr!r}")
    return output


def remove_access(source):
    text = source.read_text()
    text, count = re.subn(r"(?ms)^    access = \{\n.*?^    \}\n", "", text, count=1)
    require(count == 1, "example access block not found")
    source.write_text(text)


def replace_uutils(source, value):
    text = source.read_text()
    text, count = re.subn(r"(?ms)^    uutils = \[.*?^    \]\n", "    uutils = " + value + "\n", text, count=1)
    require(count == 1, "example uutils block not found")
    source.write_text(text)


def check_ram_settings(work):
    # The diskless builder has no wizard and must not silently discard its settings.
    sys.path.insert(0, str(ROOT))
    try:
        from tools import image
    finally:
        sys.path.pop(0)
    file = work / "settings"
    file.write_text("nith-system-1\ninit\tninit\nexec\t/bin/net\n")
    require(image.settings(work) == ({"init": "ninit"}, ["/bin/net"]), "unexpected RAM v1 settings")
    for value, expected in (("", "unknown system export version"),
                            ("nith-system-2\nsetup\tlanguage\tru\n", "Workstation installer")):
        file.write_text(value)
        try:
            image.settings(work)
        except ValueError as error:
            require(expected in str(error), f"misleading system settings error: {error}")
        else:
            raise AssertionError("RAM image accepted unsupported installer settings")


def check_network_settings():
    # Also validate the intermediate settings bytes independently of nith-host.
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        from workstation_system import defaults, static_ipv4
    finally:
        sys.path.pop(0)
    header = b"nith-system-2\nhostname\tnixith-next\ninit\tninit\ndesktop\tconsole\nsetup\tnetwork\t"
    for choice in ("manual", "dhcp", "static 10.0.2.33/24 10.0.2.2 10.0.2.3",
                   "static 192.168.10.1/30 192.168.10.2 1.1.1.1",
                   "static 10.5.3.0/23 10.5.2.1 8.8.8.8", "static 1.0.0.1/1 1.0.0.2 1.0.0.3"):
        raw = header + choice.encode() + b"\n"
        normalized, _, _, settings = defaults(raw)
        require(raw == normalized and settings == {"network": choice}, "network setting changed")
    for value in ("", "10.0.2.15/24 10.0.2.2", "10.0.2.15/24 10.0.2.2 10.0.2.3 1.1.1.1",
                  "10.0.2.015/24 10.0.2.2 10.0.2.3", "10.0.2.15/+24 10.0.2.2 10.0.2.3",
                  "10.0.2.15/024 10.0.2.2 10.0.2.3", "10.0.2.15/24  10.0.2.2 10.0.2.3",
                  "10.0.2.15/24\t10.0.2.2 10.0.2.3", "10.0.2.15/24 10.0.2.2 10.0.2.3\n",
                  "10.0.2.15/24 10.0.2.2 10.0.2.3;echo", "10.0.2.15/24 10.0.2.15 10.0.2.3",
                  "10.0.2.15/24 10.0.3.2 10.0.2.3", "10.0.2.15/31 10.0.2.14 10.0.2.3",
                  "10.0.2.15/0 10.0.2.14 10.0.2.3", "10.0.2.15/24 10.0.2.2 10.0.2.255"):
        choice = "static " + value
        require(not static_ipv4(choice), f"accepted malformed address {value!r}")
        try:
            defaults(header + choice.encode() + b"\n")
        except ValueError:
            continue
        raise AssertionError(f"accepted malformed settings {choice!r}")
    for ip in ("0.0.0.0", "10.0.2.0", "10.0.2.255", "127.0.0.1", "169.254.1.1", "224.1.1.1", "255.255.255.255"):
        for index in range(3):
            parts = ["10.0.2.15/24", "10.0.2.2", "10.0.2.3"]
            parts[index] = ip + ("/24" if index == 0 else "")
            require(not static_ipv4("static " + " ".join(parts)), f"unsupported address in {parts!r}")


def run(args):
    require(os.getuid() != 0 and os.geteuid() != 0, "run as an ordinary user")
    with tempfile.TemporaryDirectory(prefix="workstation-project-") as temporary:
        work = Path(temporary)
        check_ram_settings(work)
        check_network_settings()

        # The checked-in example contains the full console graph, account
        # templates, access proposal and the 59 reviewed applets.
        example = copy_project(work, "example") / "next.nith"
        output = invoke(example, args, succeeds=True,
                        contains=("hostname\tnixith-next", "desktop\tconsole",
                                  "access\tdoas-rs", "uutils\t"))
        require("#" not in output, "build comments leaked into the clean report")

        # Installer choices are validated against the same catalogs as both images.
        setup = copy_project(work, "setup") / "next.nith"
        original = re.sub(r"(?ms)^    setup = \{\n.*?^    \}\n", "", setup.read_text(), count=1)
        setup.write_text(original)
        invoke(setup, args, succeeds=True, contains=("nith-system-1\n",))

        def suggest(values):
            setup.write_text(original.replace("desktop = console",
                             f"desktop = console\n    setup = {{ {values} }}"))

        suggest('keyboard = "us,de" timezone = "Europe/Moscow" locale = "ru_RU.UTF-8" '
                'network = manual language = en')
        report = invoke(setup, args, succeeds=True, contains=(
            "nith-system-2\n", "setup\tlanguage\ten\nsetup\tlocale\tru_RU.UTF-8\n"
            "setup\ttimezone\tEurope/Moscow\nsetup\tkeyboard\tus,de\nsetup\tnetwork\tmanual\n"))
        require("exec\t" not in report, "the installer header includes service commands")
        suggest('network = ["10.0.2.33/24", "10.0.2.2", "10.0.2.3"]')
        preview = invoke(setup, args, succeeds=True, contains=("setup\tnetwork\tstatic\n",))
        require("10.0.2." not in preview, "static network leaked into the public build report")
        for invalid in ('["10.0.2.33/24", "10.0.3.2", "10.0.2.3"]',
                        '["10.0.2.33/24", "10.0.2.2"]', 'static', '"dhcp"'):
            suggest("network = " + invalid)
            invoke(setup, args, succeeds=False)
        suggest('network = dhcp')
        invoke(setup, args, succeeds=True, contains=("setup\tnetwork\tdhcp\n",))
        for selection in ("uutils", "busybox"):
            suggest(f"utilities = {selection} network = dhcp")
            invoke(setup, args, succeeds=True, contains=(f"setup\tnetwork\tdhcp\nsetup\tutilities\t{selection}\n",))
        for selection in ("uutils", "busybox"):
            suggest(f"utilities = {selection}")
            replace_uutils(setup, "[]")
            invoke(setup, args, succeeds=(selection == "busybox"))
            suggest(f"utilities = {selection}")
            setup.write_text(re.sub(r"(?ms)^    uutils = \[.*?^    \]\n", "", setup.read_text(), count=1))
            invoke(setup, args, succeeds=(selection == "busybox"))
        for selection in ("none", "fd", "jq", "fd,jq", "tree", "fd,tree", "jq,tree", "fd,jq,tree",
                          "which", "file,fzf,hyperfine,micro", "fd,file,fzf,hyperfine,jq,micro,tree,which"):
            names = "" if selection == "none" else ", ".join(reversed(selection.split(",")))
            suggest(f"personal = [{names}] utilities = uutils")
            invoke(setup, args, succeeds=True, contains=(f"setup\tutilities\tuutils\nsetup\tpersonal\t{selection}\n",))
        for name in ("brush", "busybox"):
            suggest(f"personal = [fd] shell = {name} utilities = uutils")
            invoke(setup, args, succeeds=True, contains=(
                f"setup\tutilities\tuutils\nsetup\tshell\t{name}\nsetup\tpersonal\tfd\n",))
        for value in ('shell = "/bin/sh"', "shell = zsh", "shell = brush shell = busybox",
                      "personal = [jq, jq]", "personal = [hello]", "personal = [tree, sudo]",
                      "personal = [ripgrep]", "personal = [which, file, which]", "personal = [which, extra]",
                      "personal = [fd] personal = []", 'personal = ["jq"]', "personal = none",
                      "utilities = coreutils", 'utilities = "busybox"', 'utilities = uutils utilities = busybox',
                      'keyboard = "zz"', 'timezone = "Test/NoZone"', 'locale = "zz_ZZ.UTF-8"',
                      'language = de', 'network = static', 'disk = "vda"', 'user = "root"',
                      'password = "example"', 'timezone = "../../etc"', 'network = manual network = dhcp'):
            suggest(value)
            invoke(setup, args, succeeds=False)

        # Verify both supported desktop values and safe rendering of argv.
        for desktop in ("console", "iwc"):
            project = copy_project(work, "desktop-" + desktop)
            source = project / "next.nith"
            text = source.read_text().replace("desktop = console", "desktop = " + desktop, 1)
            source.write_text(text)
            invoke(source, args, succeeds=True, contains=("desktop\t" + desktop,))

        quoted = copy_project(work, "quoted") / "next.nith"
        text = quoted.read_text().replace(
            '["demo", "root", "/bin/uname", "-r"]',
            '["demo", "root", "/bin/echo", "привет мир", "кавычка: \\\"" ]', 1)
        require(text != quoted.read_text(), "sample argv was not found")
        quoted.write_text(text)
        invoke(quoted, args, succeeds=True,
               contains=('"привет мир"', '"кавычка: \\\""'))

        for label, selection, count in (("empty", "[]", "uutils\t"),
                                        ("small", "[basename, cat]", "uutils\tbasename cat"),
                                        ("all-59", None, None)):
            project = copy_project(work, label)
            source = project / "next.nith"
            remove_access(source)
            if selection is not None:
                replace_uutils(source, selection)
            output = invoke(source, args, succeeds=True,
                            contains=("access\tnone",) + ((count,) if count else ()))
            if label == "all-59":
                require(output.count("\nuutils\t") == 1,
                        "unexpected formatting in 59-command report")
                names = output.rsplit("uutils\t", 1)[1].strip().split()
                require(len(names) == 59 and names == sorted(set(names)),
                        "example did not report the exact 59 selected applets")

        invoke(BASE / "next-iwc.nith", args, succeeds=True,
               contains=("desktop\tiwc", "access\tnone", "uutils\tcat od sha512sum\n"))

        # sudo-rs is reserved for its separate authentication VM.
        sudo = copy_project(work, "sudo-rs") / "next.nith"
        sudo.write_text(sudo.read_text().replace("provider = doas-rs", "provider = sudo-rs", 1))
        invoke(sudo, args, succeeds=False)

        foreign = copy_project(work, "foreign-account")
        passwd = foreign / "etc/passwd"
        passwd.write_bytes(passwd.read_bytes() + b"outsider:x:4242:4242::/home/outsider:/bin/sh\n")
        invoke(foreign / "next.nith", args, succeeds=False)

        extra_etc = copy_project(work, "extra-etc") / "next.nith"
        extra_etc.write_text(extra_etc.read_text().replace(
            'etc = ["passwd", "group"]', 'etc = ["passwd", "group", "hosts"]', 1))
        invoke(extra_etc, args, succeeds=False)

        changed_graph = copy_project(work, "changed-graph")
        with (changed_graph / "workstation.nith").open("a") as source:
            source.write('\nservice project-regression-extra {\n    exec = ["/bin/true"]\n}\n')
        invoke(changed_graph / "next.nith", args, succeeds=False)

        unsupported = copy_project(work, "unsupported-tool") / "next.nith"
        replace_uutils(unsupported, "[basename, definitely-not-a-uutil]")
        invoke(unsupported, args, succeeds=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ninit", required=True, type=Path)
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=ROOT / "build/access-rattle")
    try:
        run(parser.parse_args())
    except (OSError, ValueError, sp.SubprocessError, AssertionError) as error:
        sys.exit(f"workstation project: {error}")
    print("PASS Workstation project normalization, account and service graph checks, access policy and uutils selection")
