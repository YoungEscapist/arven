#!/usr/bin/env python3
"""Check wired IP, DHCP, routing, DNS configuration and offline guest login."""
from contextlib import ExitStack

from vm_console_install import command, entry, require
from vm_workstation import Workstation


def run(work, args):
    with ExitStack() as stack:
        vm = Workstation(work, args, stack)
        with vm.guest(network=True) as c:
            status = command(c, "net wait")
            print(status, flush=True)
            require("10.0.2.15/24" in status and "Gateway: 10.0.2.2" in status
                    and "DNS: 10.0.2.3" in status, "unexpected DHCP lease")
            require("default via 10.0.2.2 dev eth0" in command(c, "ip route"), "no default route")
            require(command(c, "cat /etc/resolv.conf") == "nameserver 10.0.2.3", "no guest resolver")
            require("curl " in command(c, "curl --version"), "curl failed to load")
            require("requires the installed" in command(c, "net --serve"), "unprivileged service")
            require("eth0: down" in command(c, "net down"), "cannot stop DHCP")
            require(not command(c, "cat /etc/resolv.conf"), "DNS survived disconnect")
            require("10.0.2." not in command(c, "ip addr show dev eth0"), "IP survived disconnect")
            require("default" not in command(c, "ip route"), "default route survived disconnect")
            require("10.0.2.15/24" in command(c, "net up"), "cannot reconnect")
            require("10.0.2.15/24" in command(c, "net renew"), "cannot renew")
            require(not command(c, "echo private >note"), "cannot write to home")
            c.snapshot("lease")
            print("PASS DHCP, DNS and route, curl, deconfiguration and renewal as demo", flush=True)
        with vm.guest() as c:
            require("Offline" in command(c, "net status"), "missing offline state")
            require("no Ethernet adapter" in command(c, "net up"), "guest enabled a missing adapter")
            require(not command(c, "cat /etc/resolv.conf"), "saved unexpected DNS")
            require("eth0" not in command(c, "ip link"), "unexpected interface")
            require(command(c, "cat note") == "private", "lost state")
            require("generation 1 verified" in command(c, "nit verify"), "offline package check")
            c.snapshot("offline")
            print("PASS offline cold boot, no adapter, home and packages preserved", flush=True)
        with vm.guest(network=True, adapter="e1000", restricted=True) as c:
            result = command(c, "net wait")
            require("10.0.2.15/24" in result, "no emulated e1000 DHCP")
            c.snapshot("e1000")
            print("PASS emulated e1000 and restricted DHCP", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
