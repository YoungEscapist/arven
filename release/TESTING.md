# Checks for 0.1.0-alpha.1

The test target is an x86-64 UEFI virtual machine. These checks cover this release's ISO, which also ships inside the QEMU kit. They do not establish hardware compatibility, upgrade support, or production suitability.

| Artifact | SHA-256 |
| --- | --- |
| `Arven-Linux-0.1.0-alpha.1-x86_64.iso` | `069421b14393b8566189eaac8f1d66ec3f65ab1253bf7053d466ab5bd4c25b80` |
| `Arven-Linux-0.1.0-alpha.1-x86_64.tar.gz` | `a7188cd22eb4a56fdc2b58c4067e007b133361d40d5753d4b504f106cecc3c0c` |

Verify the [signed release manifest](VERIFY.md) before using either artifact. For an interactive check, use the [manual installation guide](../README.md#manual-installation) or [инструкцию на русском](../os/docs/arven-iso.ru.md). After installation, type `arven system doctor`, `uname -r`, `cat /proc/1/comm` and `arv verify`. Expect Linux `7.4.0`, PID 1 `ninit` and a verified package generation.

## Build and image checks

- `make check` runs local ninit, Rune, arv, manual setup, installed client and Brush tests. The additional pinned Nixpkgs query test was run separately with its snapshot.
- `make -C os check-access-system-audit` checks the Rust client against the Rattle policy evaluator. No elevation is enabled.
- The staged [ISO build](BUILD.md) used a separate checkout. Two build paths produced identical manual setup, doas-rs and Rattle executables. This comparison covers those executables only.
- [workstation_access_image.py](../os/tests/workstation_access_image.py) opens both initramfs layers as data. It checks the live Brush guides, installed EFI template, executable digests, service graph, offline package drafts and 90 uutils links. It rejects test authentication modules, set-ID files and builder paths. The live system alone carries `arven-install`.
- [workstation_release_inputs.py](../os/tests/workstation_release_inputs.py) and [workstation_portable_inputs.py](../os/tests/workstation_portable_inputs.py) test the kit, including modified files, symlinks, extra state and malformed inputs.

## Guest checks

These tests use the virtual keyboard to run the manual commands. The storage tests use disposable virtual disks. Only use generated test passwords. The network tests use a restricted virtual network.

| Test under [os/tests](../os/tests/) | Coverage |
| --- | --- |
| `vm_workstation_login_shell.py` | Both guides, cold boot, default Brush session, version checks, system diagnostic and saved Rune project |
| `vm_manual_settings.py` | Reject an unsupported shell, edit the hostname with vi, change the language and verify a custom account after reboot |
| `vm_workstation_storage.py --bus sata` | Refuse a nonempty disk, incorrect confirmations and duplicate writes. Verify the spare disk byte for byte. Unlock and boot through SATA and NVMe |
| `vm_workstation_brush.py` | Activate packages, use a safe session, check shell initialization, roll back the profile and reboot |
| `vm_workstation_brush_foot.py` | Use Brush inside Foot, reopen the terminal and return to the console |
| `vm_workstation_request.py --tcg` | Compare private policy requests through Rust and Rattle under CPU emulation. Check status codes without executing the requested programs |
| `vm_workstation_portable.py` | Install from the unpacked kit, verify IWC and restricted DHCP, move the kit, restore a backup and compare the saved profile and policy |

The Python harnesses need the [build inputs](BUILD.md), QEMU, OVMF, a console font source for the screen reader and an empty scratch directory. Set `ARVEN_MANUAL=1` for these ISO guest tests. From `os/`, an example with a prepared tree and `CONSOLE_FONT` pointing to the matching Linux console font source is

~~~sh
ARVEN_MANUAL=1 python3 tests/vm_manual_settings.py build/arven-7.4/kit \
  --firmware build/uefi-user --font "$CONSOLE_FONT" --screens build/manual-settings-screens
~~~

The policy implementation is experimental. Permission decisions are simulated.
