#!/usr/bin/env python3
"""Verify installation and cold unlock of the guest's encrypted state."""
from contextlib import ExitStack
import json
import mmap
import os
import secrets

from vm_console_install import command as console_command, entry, require
from vm_workstation import Workstation, installed_prompt


def run(work, args):
    system = os.environ.get("NIXITH_SYSTEM_R13") == "1"

    def command(c, cmd):
        output = console_command(c, cmd)
        return output.removesuffix("demo@nixith-next").rstrip() if system else output

    with ExitStack() as stack:
        vm = Workstation(work, args, stack, refuse=True)
        # Inspect only public format selections, never log keyslot material.
        head = os.pread(vm.disk, 4096, 129 << 20)
        length = int.from_bytes(head[8:16], "big")
        require(16384 <= length <= 4 << 20, "unexpected size of LUKS2 header")
        metadata = json.loads(os.pread(vm.disk, length - 4096, (129 << 20) + 4096).rstrip(b"\0"))
        slot = metadata["keyslots"]["0"]
        require(slot["kdf"]["type"] == "argon2id" and slot["key_size"] == 64,
                "unexpected LUKS2 KDF or key length")
        require(metadata["segments"]["0"]["encryption"] == "aes-xts-plain64", "wrong data cipher")
        print("PASS LUKS2 header, Argon2id and AES-XTS with a 512-bit XTS key pair", flush=True)
        tag = "nx-private-" + secrets.token_hex(13)
        with vm.guest(graphical_login=system) as c:
            if system:
                installed_prompt(c, args, True)
                require(command(c, "id -u") == "1000", "unexpected session user")
            require("7.4.0" == command(c, "uname -r"), "kernel mismatch")
            require("nx-state" == command(c, "cat /sys/block/dm-0/dm/name"), "wrong mapping name")
            require("vda2" == command(c, "ls /sys/block/dm-0/slaves"), "unexpected backing partition")
            require("CRYPT-LUKS2-" in command(c, "cat /sys/block/dm-0/dm/uuid"), "unexpected device type")
            require("ext4" in command(c, "grep ' /state ' /proc/mounts"), "state not mounted")
            require(not command(c, f"echo {tag} >private-note"), "write failed")
            c.snapshot("mapped")
        with mmap.mmap(vm.disk, 0, access=mmap.ACCESS_READ) as data:
            for marker in (tag, vm.password, vm.phrase, "$argon2id$", "private-note"):
                require(data.find(marker.encode(), 129 << 20) < 0, "plain data found in the encrypted partition")
        print("PASS mapped ext4, orderly close, no plaintext test markers in the data partition", flush=True)
        with vm.guest(graphical_login=system) as c:
            if system:
                installed_prompt(c, args, False)
            require(command(c, "cat private-note") == tag, "cannot recover the encrypted file")
            require("generation 1 verified" in command(c, "nit verify"), "lost profile")
            print("PASS independent cold unlock, persisted file and package verification", flush=True)


if __name__ == "__main__":
    entry(__doc__, run)
