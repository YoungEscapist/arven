#!/usr/bin/env python3
"""Explicit Internet smoke test. Only fetch the public Nix cache description."""
from contextlib import ExitStack

from vm_console_install import command, entry, require
from vm_workstation import Workstation


def run(work, args):
    with ExitStack() as stack:
        vm = Workstation(work, args, stack)
        with vm.guest(network=True) as c:
            require("DNS: " in command(c, "net wait"), "no resolver")
            dns = command(c, "nslookup cache.nixos.org")
            require("Address" in dns and "cache.nixos.org" in dns and "can't resolve" not in dns, "DNS failed")
            result = command(c, "curl -fsS -m 15 https://cache.nixos.org/nix-cache-info")
            require("StoreDir: /nix/store" in result and "Priority:" in result, "cache HTTPS request failed")
            c.snapshot("https")
            print("PASS guest DNS + HTTPS with the default certificate store, cache.nixos.org/nix-cache-info")
        with vm.guest(network=True) as c:
            require("DNS: " in command(c, "net wait"), "network did not return after reboot")
            require("DNS: " in command(c, "net up"), "idempotent network activation failed")
            require("10.0.2.15/24" in command(c, "net status"), "lost address")
            print("PASS DHCP after reboot, repeated net up")


if __name__ == "__main__":
    entry(__doc__, run)
