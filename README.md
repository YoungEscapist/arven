<p align="center">
  <a href="artwork/arven-ribbon.svg">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="artwork/arven-ribbon-badge.png">
      <img src="artwork/arven-ribbon.png" alt="Arven Linux logo" width="144" height="144">
    </picture>
  </a>
</p>

<h1 align="center">Arven Linux</h1>

[Русский](README.ru.md) · [A New Chapter](https://github.com/YoungEscapist/arven/releases/tag/v0.1.0-alpha.1) · [Verify a download](release/VERIFY.md) · [Build notes](release/BUILD.md) · [Sources](release/SOURCES.md) · [Release checks](release/TESTING.md)

Arven is an independent Linux distribution with a declarative service manager and an offline package manager. A readable [Rune project](os/configs/console/arven.rune) sets the hostname, session, shell, user tools and access policy. Rune compiles the service graph before boot. **ninit** runs as PID 1.

**0.1.0-alpha.1 is a VM preview.** Use a disposable x86-64 UEFI guest and test passwords. Installation overwrites the selected disk. Keep physical disks and host directories disconnected. The only kernel in this release is Linux 7.4.0.

## Try it

The [release](https://github.com/YoungEscapist/arven/releases/tag/v0.1.0-alpha.1) has two ways to try Arven. [Verify your download](release/VERIFY.md) first.

| File | Use |
| --- | --- |
| `Arven-Linux-0.1.0-alpha.1-x86_64.tar.gz` | Recommended. Includes the ISO, OVMF and a launcher for Linux with QEMU. |
| `Arven-Linux-0.1.0-alpha.1-x86_64.iso` | Boot your own empty x86-64 UEFI virtual machine. Use a fresh virtio disk, VGA and USB keyboard. |

The QEMU kit requires Python 3.11+ and `qemu-system-x86_64` with GTK. Run these commands as an ordinary user on Linux.

~~~sh
tar xzf Arven-Linux-0.1.0-alpha.1-x86_64.tar.gz
cd Arven-Linux-0.1.0-alpha.1-x86_64
sha256sum -c SHA256SUMS
python3 -I run.pyz --check
python3 -I run.pyz --vm arven
~~~

Add `--tcg` if KVM is unavailable. You start in a live Brush shell. No disk is selected. Type `guide en` or `guide ru` for the offline instructions.

## Manual installation

Run each command **inside the guest**, waiting for it to finish. In this example `/dev/vda` is a new blank virtual disk of at least 512 MiB. Check its size and name. Do not attach a host drive or paste the entire sequence.

1. Run `arven-install disks` and `cat /run/install.rune`. Edit the [settings](os/configs/console/install.rune) with `vi /run/install.rune` if needed. `arven-install check` validates the changes.
2. Run `arven-install passwd demo` with the login name you want. Use a fresh test password of at least 10 bytes.
3. Run `arven-install partition /dev/vda`. Confirm the displayed name to write a GPT or press Enter to cancel. The command refuses nonempty disks.
4. Run `arven-install encrypt` and enter a separate LUKS2 passphrase of 16–128 printable ASCII characters. There is no recovery key.
5. Run `arven-install mkfs` to create ext4, then `arven-install mount` to mount the new volume at `/state`.
6. Run `arven-install configure` to save and verify the account and system settings. Run `arven-install boot` to close LUKS2 and install the EFI boot image.
7. After `Installation complete.`, run `off`. The launcher saves the VM and boots it without the ISO. If you set up your own VM, eject the ISO first.

Use `arven-install status` for the next step. Unlock the disk and sign in. At first login, Enter keeps the package draft and `apply` activates it.

The console opens in Brush. Type `desktop` for the IWC session. Super+Enter opens Foot. F12 returns to the console. Run `off` to save and shut down, then reuse the same `--vm` name to resume. Add `--network` to opt in to QEMU IPv4 networking after installation.

![The offline installation guide in Brush](release/manual.png)

## Inside the guest

~~~sh
arven system doctor
arv available
arv list
arv verify
arven system source
rune check /etc/arven/system.rune
arven system save --installed example
arven system plan --installed example/system.rune
~~~

The image project at `/etc/arven/system.rune` is read-only. Save a copy before experimenting. Use `arven edit`, `arven plan`, `arven apply` and `arven rollback` for the personal profile. Type `commands` for the short command list.

- [ninit](ninit/) supervises services and reaps children. The same source tree contains the Rune compiler.
- [arv](arv/) verifies a signed local catalog and manages package generations. Search can use a pinned Nixpkgs snapshot. Only the packages included on the medium can be installed offline.
- [The OS](os/) includes the live shell and its English and Russian guides, Brush 0.5.0, 90 selected uutils commands, a Wayland session and the Linux 7.4 [KernShuffle tools](os/kernel/kernshuffle/). The shell used by system scripts and recovery is BusyBox ash.
- [doas-rs](os/access/) compares Rust and Rattle policy decisions in simulation. It never elevates privileges or executes the requested command in this alpha. LUKS2 protects the data volume. The EFI partition is unencrypted.

## Fastfetch on main

New builds include `fastfetch` in the live shell and after installation. The published alpha predates this addition. To try the [Arven logo](os/configs/fastfetch/) with a local Fastfetch installation, run this from the repository root. It leaves your personal configuration untouched.

~~~sh
fastfetch --config "$PWD/os/configs/fastfetch/config.jsonc" --logo "$PWD/os/configs/fastfetch/arven.txt"
~~~

## Build local tools

Use x86-64 Linux, a recent stable Rust toolchain with Cargo, a C compiler, GNU Make, Python 3.11+ and the development libraries for libsodium and zstd. No Cargo registry downloads are required.

~~~sh
make tools
./build/rune check os/configs/console/arven.rune
./build/arv --help
make check
~~~

The [ISO build](release/BUILD.md) additionally needs staged system inputs. Use `make -C os check-brush-inputs check-fastfetch-inputs` to verify the pinned Brush and Fastfetch files before assembly. The imported histories, compatibility commands (`nith`, `nit` and `nixith`) and old experiment names remain available for earlier projects. The first alpha distributes a fixed image. Rolling update channels and supported upgrades between images are future work.
