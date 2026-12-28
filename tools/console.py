#!/usr/bin/env python3
"""Open a local generation's serial console in a diskless QEMU guest."""
import argparse
import os
from pathlib import Path

import guest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--network", action="store_true", help="restricted QEMU DHCP only")
    args = parser.parse_args()
    if os.getuid() == 0:
        parser.error("run as a normal user")
    directory = args.directory.absolute()
    meta = guest.check(directory)
    user = meta.get("console_uid") == 1000
    if args.network and user:
        parser.error("this user console is offline")
    cmd = guest.machine(directory, args.network, interactive=True)
    print(f"Linux {meta['kernel']} · {meta['system']['init']} · {meta['system']['desktop']}")
    account = "demo (UID 1000)" if user else "root"
    print(f"Тестовая консоль {account}. Для выключения гостя введите off.", flush=True)
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
