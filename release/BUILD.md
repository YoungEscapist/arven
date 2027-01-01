# Building Arven Linux 0.1.0-alpha.1

Use an ordinary user on x86-64 Linux. The command-line tools build from this checkout. **ISO assembly still requires prepared inputs.** The published [QEMU kit](https://github.com/YoungEscapist/arven/releases/tag/v0.1.0-alpha.1) is the shortest route to a running system. See [the source inventory](SOURCES.md) for third-party code and known gaps.

## Build the local tools

Install current stable Rust and Cargo, a C compiler, GNU Make, Python 3.11+ and the development files for libsodium and zstd. Point the linker at their library directories if they are in nonstandard locations.

~~~sh
make tools
build/rune check os/configs/console/arven.rune
build/arv --version
make check
~~~

`build/ninit`, `build/ninitctl`, `build/rune` and `build/arv` are local to the checkout. The tests do not replace the host's PID 1 or install a bootloader. The full Nixpkgs snapshot test requires its pinned local source and is skipped by the default Cargo test invocation.

On `main`, `make check` runs the host suite without the guest binaries. The original `v0.1.0-alpha.1` tag also checks the five Brush inputs in that command. For the tag, point `NIXITH_BRUSH_STORE` to the matching `nix/store` or prepare the files with `make -C os brush-inputs` before running the full suite. Fetching requires Nix and network access. Verify the prepared files with `make -C os check-brush-inputs`.

## Prepare the image inputs

The reference tree is [os](../os/). Paths in [inputs.sha256](inputs.sha256) are relative to `os/build/`. They identify the inputs used in the release, including the native utilities before guest ELF staging. The exact Rust, C and Rattle toolchains and dependencies affect output bytes.

- Use the upstream `linux-7.4.tar.xz` download, GNU binutils, GCC and the kernel build prerequisites. The [profile](../os/kernel/kernshuffle/workstation.config) and [KernShuffle](../os/kernel/kernshuffle/) build a **7.4.0** kernel and matching modules. Keep the complete kit in one directory. The [release configuration](kernel/x86_64.config) and [manifest](kernel/KERNEL.json) describe that particular relink. A new randomized relink changes its digest.
- Provide a static BusyBox 1.37.0 at `BUSYBOX`, GRUB 2.12 with x86-64 EFI modules at `EFI_GRUB_ROOT` and the native archiving, EFI/FAT, ELF and filesystem tools used by [console_efi.py](../os/tools/console_efi.py) and [console_iso.py](../os/tools/console_iso.py). These include cpio, zstd, tar, unzip, xorriso, mtools, e2fsprogs and patchelf.
- Use the pinned Nix store outputs in the [Brush](../os/tools/workstation_brush.py), [uutils](../os/tools/workstation_uutils.py), [desktop](../os/tools/workstation_desktop.py) and [Foot](../os/tools/workstation_foot.py) builders. `NIXITH_BRUSH_STORE` can point to a private copy of `nix/store`. Set `WAYLAND_SCANNER`, `WAYLAND_INCLUDE`, `WAYLAND_LIB`, `XDG_SHELL` and `XKB_ROOT` for the Wayland scanner, headers, libraries, xdg-shell XML and XKB data. The layer-shell protocol is in [desktop/protocols](../os/desktop/protocols/).
- The current `main` branch adds [Fastfetch 2.71.0](../os/tools/workstation_fastfetch.py) to the live and installed systems. The signed `v0.1.0-alpha.1` image predates this change. Use `make -C os fastfetch-inputs` to fetch signed Nixpkgs outputs into `os/build/fastfetch-inputs/`, or point `ARVEN_FASTFETCH_STORE` at a prepared `nix/store` directory. Run `make -C os check-fastfetch-inputs` to verify the executable and four runtime files offline. The ISO target also checks these files.
- [The IWC build](../os/tools/workstation_iwc.sh) needs the recorded IWC derivation and build inputs and may fetch a pinned Clang NAR. The release reused its patched `build/workstation-iwc`. [Rattle](../os/access/rattle/toolchain.sh) checks the compiler and source tree. Set `RATTLE_COMPILER` and `RATTLE_SOURCE` to these inputs if using a separate store.
- The assembly gate in [console_install.py](../os/tools/console_install.py) accepts the original `os/build/nixith-terminal-7.4.pyz` with SHA-256 `c77af29dbdc63de6077fd492e1284c1a11135589163463bddfbebd3dbbd947c6`. This prepared profile supplies the base initramfs and offline package pool. The release reused that file. The development target `make -C os terminal-demo` needs prepared native and ARM64 profile tools, sessions and caches. A newly generated archive can differ from the pinned input. The exact binary profile is not included in the source downloads.
- The VM tests and QEMU kit also use matching `OVMF_CODE.fd` and `OVMF_VARS.fd` under `os/build/uefi-user/`. The standalone ISO does not depend on the host firmware configuration.

### Prepare a new kernel kit

From the repository root, put the verified archive in `os/build/linux74/` and use fresh work and output directories. If a matching kernel kit already exists, set `KERN_KIT` to its absolute path and skip these commands.

~~~sh
export KERN_KIT="$PWD/os/build/kernshuffle-kernel-7.4"
make -C os kernshuffle-prepare KERN_ARCHIVE=build/linux74/linux-7.4.tar.xz
make -C os kernshuffle-kernel KERN_KIT="$KERN_KIT"
~~~

### Stage the catalog and assemble

Start at the repository root after preparing the inputs above. Run the following in Bash. The catalog reader requires a private user-owned directory. Only the public index, verification key and detached signature are copied. The original boot kernel from the pinned profile is checked separately from the relink used for the ISO.

~~~bash
set -eu
umask 077
export NIXITH_CATALOGS="$PWD/os/build/catalogs"
idx=11fk661p1jq94k1h4czllsc0c5vvzb8pb4p9jz9fdg3bwbymix3y
install -d -m700 "$NIXITH_CATALOGS" "$NIXITH_CATALOGS/$idx"
install -m600 release/catalogs/"$idx"/index.{tsv,pub,sig} "$NIXITH_CATALOGS/$idx/"
profile=os/build/nixith-terminal-7.4.pyz
echo "c77af29dbdc63de6077fd492e1284c1a11135589163463bddfbebd3dbbd947c6  $profile" | sha256sum -c -
export KERNEL="$PWD/os/build/terminal-bzImage"
unzip -p "$profile" x86_64-linux/bzImage > "$KERNEL"
echo "5175417611ef8b6d7f6baddcd82431195c1d1f9801ebcc46a073db1db895bbd4  $KERNEL" | sha256sum -c -
export NIT="$PWD/os/build/access-offline/release/nit"
export NINIT_BIN="$PWD/os/build/user-bin"
make iso KERN_KIT="$KERN_KIT"
(cd os/build/arven-7.4/kit && sha256sum -c SHA256SUMS)
~~~

Use `ARVEN_ISO=/absolute/new/directory` to select a fresh destination. The builder refuses to replace an existing candidate. The `arven-iso` target selects [arven.rune](../os/configs/console/arven.rune), the Brush shell and the `arven_manual` Rust build. The live [install.rune](../os/configs/console/install.rune) is the editable subset. The installed session loads its own authenticated account. The release build excludes the interactive installer wizard and PAM test fixtures.

For a new `main` build, [the Fastfetch VM test](../os/tests/vm_workstation_fastfetch.py) uses an anonymous disk. It checks the live shell, runs the manual installation, reboots into the installed console and opens Foot. Set `CONSOLE_FONT` to the Linux 7.4 source file `lib/fonts/font_8x16.c` and use a fresh screenshot directory.

~~~sh
cd os
python3 tests/vm_workstation_fastfetch.py build/arven-7.4/kit \
  --firmware build/uefi-user --font "$CONSOLE_FONT" --screens build/fastfetch-screens
~~~

The [release checks](TESTING.md) describe the tested paths. Compiling the local tools, assembling a new image with staged inputs and reproducing every byte of the published downloads are separate milestones.
