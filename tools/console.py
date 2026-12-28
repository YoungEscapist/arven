#!/usr/bin/env python3
"""Open a local generation's serial console in a diskless QEMU guest."""
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
import boot  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--network", action="store_true", help="restricted QEMU DHCP only")
    args = parser.parse_args()
    if os.getuid() == 0:
        parser.error("run as a normal user")
    directory = args.directory.absolute()
    meta = boot.check(directory)
    cmd = boot.machine(directory, args.network)
    # Let the shell read Ctrl-C instead of terminating the emulator.
    at = cmd.index("-serial")
    cmd[at:at + 2] = ["-chardev", "stdio,id=tty,signal=off", "-serial", "chardev:tty"]
    print(f"Linux {meta['kernel']} · {meta['system']['init']} · {meta['system']['desktop']}")
    print("Тестовая консоль root. Для выключения гостя введите off.", flush=True)
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
