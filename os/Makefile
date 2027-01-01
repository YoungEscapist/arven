PYTHON ?= python3
NINIT_TREE ?= $(CURDIR)/../ninit
NIT_TREE ?= $(CURDIR)/../arv
# Keep compiler source locations useful without embedding the builder's login or checkout.
NITH_BUILD = $(if $(RUSTC),$(RUSTC),rustc) --edition 2021 --crate-name nith -O -Dwarnings \
             --remap-path-prefix "$(NINIT_TREE)=/src/nith" "$(NINIT_TREE)/src/main.rs"
SET ?= $(if $(NIXITH_SET),$(NIXITH_SET),$(if $(wildcard build/active/apps),build/active,build/preview))
CACHE ?= build/objects
ISO ?= build/preview-iso
DEMO ?= build/nixith-system-7.4.pyz
UNIVERSAL ?= build/nixith-universal-7.4.pyz
LAB ?= build/nixith-lab-7.4.pyz
UEFI ?= build/uefi-lab
USER_UEFI ?= build/uefi-user
USER_UEFI_PROFILE ?= $(DISCOVERY_DEMO)
UEFI_INPUTS ?= build/uefi-inputs
DIAGNOSTIC ?= build/diagnostic-7.4
DIAGNOSTIC_ISO ?= build/diagnostic-iso-7.4
DIAGNOSTIC_DISC = $(DIAGNOSTIC_ISO)/NixithOS-Next-Diagnostic-7.4-x86_64.iso
INSTALLER ?= build/installer-7.4
INSTALLER_TOUR ?= build/installer-tour
TUI_WORKSTATION ?= build/workstation-tui-7.4
TUI_PORTABLE ?= build/NixithOS-Next-TUI-7.4-x86_64
TUI_GUIDE ?= build/NixithOS-Next-TUI-7.4.ru.html
SETUP_SOURCES = $(wildcard console_install/*.rs) console_install/locales.txt console_install/keymaps.txt network/ipv4.rs
WORKSTATION ?= build/workstation-7.4
# An explicit option must agree with setup.shell. Unspecified means the
# project's setting, falling back to Brush for ordinary Workstation media.
WORKSTATION_SHELL ?=
WORKSTATION_SHELL_ARG = $(if $(WORKSTATION_SHELL),--shell "$(WORKSTATION_SHELL)")
SYSTEM_R20_ISO ?= build/next-r20-7.4/kit
SYSTEM_R20_KIT ?= build/NixithOS-Next-System-7.4-r20-x86_64
SYSTEM_R21_ISO ?= build/next-r21-7.4/kit
SYSTEM_R21_KIT ?= build/NixithOS-Next-System-7.4-r21-x86_64
SYSTEM_R19_ISO ?= build/next-r19-7.4/kit
SYSTEM_R19_KIT ?= build/NixithOS-Next-System-7.4-r19-x86_64
SYSTEM_R18_ISO ?= build/next-r18-7.4/kit
SYSTEM_R18_KIT ?= build/NixithOS-Next-System-7.4-r18-x86_64
WORKSTATION_PORTABLE ?= build/NixithOS-Next-Workstation-7.4-x86_64
WORKSTATION_TOUR ?= build/NixithOS-Next-Workstation-7.4.ru.html
WORKSTATION_UUTILS ?= build/workstation-uutils-7.4
KERN_WORK ?= build/kernshuffle-7.4
KERN_ARCHIVE ?= build/linux74/linux-7.4.tar.xz
KERN_JOBS ?= 4
KERN_KIT ?= build/kernshuffle-kernel-7.4
KERN_NEXT ?= build/kernshuffle-next-7.4
KERN_ISO ?= build/workstation-kernshuffle-7.4
WORKSTATION_ISO = $(WORKSTATION)/NixithOS-Next-Workstation-7.4-x86_64.iso
WORKSTATION_VM = "$(WORKSTATION)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")
CONSOLE_ISO ?= build/console-iso-7.4
CONSOLE_DISC = $(CONSOLE_ISO)/NixithOS-Next-7.4-x86_64.iso
INSTALLER_DEMO ?= build/nixith-installer-7.4.pyz
TTY_MEDIA ?= build/installer-tty-7.4
TTY_DEMO ?= build/nixith-installer-tty-7.4.pyz
CONSOLE_KIT ?= build/console-alpha-7.4
CONSOLE_RELEASE ?= build/NixithOS-Next-7.4-console-alpha
FIRST_PROFILE ?=
FIRST_ARG = $(if $(FIRST_PROFILE),--first-profile "$(FIRST_PROFILE)")
SOURCE_BIN ?= $(CURDIR)/build/source-cli
SOURCE_OPTIONS ?= configs/source/plan-demo.nith
SOURCE_DEMO_DIR = $(NIT_TREE)/tests/fixtures/source-plan
SOURCE_NIT = $(SOURCE_BIN)/release/nit
SOURCE_PACKAGE ?= build/xxd-include-0.1.nar
SOURCE_SESSION ?= $(CURDIR)/build/source-session
SOURCE_IMAGE_CLI ?= $(SOURCE_SESSION)/cli
SOURCE_IMAGE_NIT = $(SOURCE_IMAGE_CLI)/release/nit
SOURCE_ARM_PROGRAMS ?= $(CURDIR)/build/arm-source-nit
SOURCE_ARM_SESSION ?= $(CURDIR)/build/arm-source-session
SOURCE_ARM_PACKAGE ?= build/xxd-include-0.1-aarch64.nar
SOURCE_COMPONENT_PACKAGE ?= build/xxd-header-0.1.nar
SOURCE_ARM_COMPONENT_PACKAGE ?= build/xxd-header-0.1-aarch64.nar
SOURCE_VARIANTS ?= $(CURDIR)/build/source-variants
SOURCE_VARIANT_OPTIONS ?=
SOURCE_VARIANT_ENGINE ?= build/variant-rattle
SOURCE_VARIANT_ARM_SESSION ?= $(CURDIR)/build/arm-variant-session
SOURCE_ARM_METADATA ?=
SOURCE_LAB ?= $(CURDIR)/build/NixithOS-Next-Source-7.4-r8.pyz
SOURCE_LAB_R4 ?=
SOURCE_LAB_KIT ?= $(CURDIR)/build/NixithOS-Next-Source-7.4-r8
SOURCE_LAB_BASE ?=
SOURCE_LAB_HOST ?= $(CURDIR)/build/source-lab-host
SOURCE_KIT_INPUTS ?=
SOURCE_KIT_ARCHIVE ?=
SOURCE_KIT_RESULTS ?=
SOURCE_KIT_ARM_NIT ?= build/arm-kit/nit
SOURCE_KIT_ARM_NITH ?= build/arm-kit-compiler/nith
SOURCE_STAGER_ARM ?= build/arm-kit-stager/nit
SOURCE_BUILDER ?= $(CURDIR)/build/NixithOS-Next-Source-Builder-7.4-r1.pyz
SOURCE_BUILDER_KITS ?=
SOURCE_BUILDER_RESULTS ?=
SOURCE_LAB_ARM ?= $(CURDIR)/build/source-lab-arm
SOURCE_SAVE_BUILD_LOCK ?=
SOURCE_REQUIRE_BUILD_LOCK ?=
SOURCE_LOCK_ARGS = $(if $(SOURCE_SAVE_BUILD_LOCK),--save-build-lock "$(SOURCE_SAVE_BUILD_LOCK)") $(if $(SOURCE_REQUIRE_BUILD_LOCK),--require-build-lock "$(SOURCE_REQUIRE_BUILD_LOCK)")
SOURCE_VARIANT_CHOICE = $(if $(SOURCE_VARIANT_OPTIONS),--options "$(SOURCE_VARIANT_OPTIONS)")
VARIANT_ARGS = --nit "$(SOURCE_IMAGE_NIT)" --engine "$(SOURCE_VARIANT_ENGINE)" --outputs "$(SOURCE_VARIANTS)"
VARIANT_HOST = $(VARIANT_ARGS) --session "$(SOURCE_SESSION)" --package "$(SOURCE_PACKAGE)"
VARIANT_ARM = $(VARIANT_ARGS) --session "$(SOURCE_VARIANT_ARM_SESSION)" --package "$(SOURCE_ARM_PACKAGE)"
SOURCE_COMPONENT_OPTIONS ?=
SOURCE_COMPONENT_CHOICE = $(if $(SOURCE_COMPONENT_OPTIONS),--options "$(SOURCE_COMPONENT_OPTIONS)") $(SOURCE_LOCK_ARGS)
SOURCE_COMPONENT_VM = --ninit "$(USER_BIN)/ninit" --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
SOURCE_COMPONENT_ARM = $(SOURCE_ARM_PLATFORM) --ninit "$(USER_BIN)/ninit" --arm-tools "$(ARM64_TOOLS)" --arm-programs "$(SOURCE_ARM_PROGRAMS)"
SOURCE_ARM_PLATFORM = --system aarch64-linux --arm-inputs "$(ARM64_INPUTS)"
SOURCE_ARM_INPUTS = $(SOURCE_ARM_PLATFORM) --nit "$(SOURCE_NIT)"
SOURCE_ARM_ARGS = $(SOURCE_ARM_INPUTS) --arm-tools "$(ARM64_TOOLS)" --arm-programs "$(SOURCE_ARM_PROGRAMS)" --ninit "$(USER_BIN)/ninit"
SOURCE_ARGS = --nit "$(SOURCE_NIT)" --ninit "$(USER_BIN)/ninit" --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
ACCESS_LAB ?= $(CURDIR)/build/NixithOS-Next-Access-Lab-7.4-r9.pyz
ACCESS_LAB_KIT ?= build/NixithOS-Next-Access-Lab-7.4-r9
ACCESS_BASE ?=
ACCESS_ISO ?= build/workstation-access-7.4-r5
ACCESS_PORTABLE ?= build/NixithOS-Next-Access-7.4-r5-x86_64
ACCESS_OFFLINE ?= $(CURDIR)/build/access-offline
ACCESS_PROFILE ?= configs/console/access.nith
UUTILS_PROFILE ?= configs/console/uutils.nith
WORKSTATION_SYSTEM ?= configs/console/next.nith
SYSTEM_ISO ?= build/next-7.4/system
SYSTEM_KIT ?= build/NixithOS-Next-System-7.4-r2-x86_64
SYSTEM_TOOLS_ISO ?= build/next-tools-7.4/kit
SYSTEM_TOOLS_KIT ?= build/NixithOS-Next-System-7.4-tools-x86_64
SYSTEM_R3_ISO ?= build/next-r3-7.4/kit
SYSTEM_R3_KIT ?= build/NixithOS-Next-System-7.4-r3-x86_64
SYSTEM_R4_ISO ?= build/next-r4-7.4/kit
SYSTEM_R4_KIT ?= build/NixithOS-Next-System-7.4-r4-x86_64
SYSTEM_R5_ISO ?= build/next-r5-7.4/kit
SYSTEM_R5_KIT ?= build/NixithOS-Next-System-7.4-r5-x86_64
SYSTEM_R6_ISO ?= build/next-r6-7.4/kit
SYSTEM_R6_KIT ?= build/NixithOS-Next-System-7.4-r6-x86_64
SYSTEM_R7_ISO ?= build/next-r7-7.4/kit
SYSTEM_R7_KIT ?= build/NixithOS-Next-System-7.4-r7-x86_64
SYSTEM_R7_PROJECTS ?= build/system-r7-projects.zip
SYSTEM_R8_ISO ?= build/next-r8-7.4/kit
SYSTEM_R8_KIT ?= build/NixithOS-Next-System-7.4-r8-x86_64
SYSTEM_R9_ISO ?= build/next-r9-7.4/kit
SYSTEM_R9_KIT ?= build/NixithOS-Next-System-7.4-r9-x86_64
SYSTEM_R9_PROJECTS ?= build/system-r9-projects.zip
SYSTEM_R10_ISO ?= build/next-r10-7.4/kit
SYSTEM_R10_KIT ?= build/NixithOS-Next-System-7.4-r10-x86_64
SYSTEM_R10_PROJECTS ?= build/system-r10-projects.zip
LOGIN_LAB ?= build/workstation-login-7.4
VERIFY_LAB ?= build/workstation-verify-7.4
PAIR_LAB ?= build/workstation-pair-7.4
PAIR_BRUSH_LAB ?= build/workstation-pair-brush-7.4
PAIR_VARIANTS = normal login-deny verify-deny
SYSTEM_R11_ISO ?= build/next-r11-7.4/kit
SYSTEM_R11_KIT ?= build/NixithOS-Next-System-7.4-r11-x86_64
SYSTEM_R13_ISO ?= build/next-r13-7.4/kit
SYSTEM_R13_KIT ?= build/NixithOS-Next-System-7.4-r13-x86_64
SYSTEM_R13_PROJECTS ?= build/system-r13-projects.zip
SYSTEM_R14_ISO ?= build/next-r14-7.4/kit
SYSTEM_R14_KIT ?= build/NixithOS-Next-System-7.4-r14-x86_64
SYSTEM_R15_ISO ?= build/next-r15-7.4/kit
SYSTEM_R15_KIT ?= build/NixithOS-Next-System-7.4-r15-x86_64
SYSTEM_R16_ISO ?= build/next-r16-7.4/kit
SYSTEM_R16_KIT ?= build/NixithOS-Next-System-7.4-r16-x86_64
SYSTEM_R17_ISO ?= build/next-r17-7.4/kit
SYSTEM_R17_KIT ?= build/NixithOS-Next-System-7.4-r17-x86_64
SYSTEM_R17_PROJECTS ?= build/system-r17-projects.zip
SYSTEM_R17_MIGRATE ?= build/tools-r17-$(if $(filter 1,$(SYSTEM_TCG)),tcg,kvm)
SYSTEM_R17_SIX ?= build/six-r17-$(if $(filter 1,$(SYSTEM_TCG)),tcg,kvm)
SYSTEM_MIGRATE_TEST ?= build/tools-migration-$(if $(filter 1,$(SYSTEM_TCG)),tcg,kvm)
SYSTEM_R12_ISO ?= build/next-r12-7.4/kit
SYSTEM_R12_KIT ?= build/NixithOS-Next-System-7.4-r12-x86_64
SYSTEM_R12_PROJECTS ?= build/system-r12-projects.zip
SYSTEM_CATALOG_TEST ?= build/catalog-check-$(if $(filter 1,$(SYSTEM_TCG)),tcg,kvm)
SYSTEM_VM_ARGS = "$(SYSTEM_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)") $(if $(filter 1,$(SYSTEM_TCG)),--tcg)
ACCESS_ENGINE ?= build/access-rattle
ACCESS_LIB = build/libnith_access.rlib
ACCESS_LANG = build/libnith_lang.rlib
ACCESS_CLIENT = build/doas-rs
ACCESS_SOURCES = access/main.rs access/input.rs access/policy.rs access/diff.rs access/proposal.rs
ACCESS_ARM_PROGRAMS ?= $(CURDIR)/build/arm-access-nith
ACCESS_INSPECT_ARGS = --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)"
CONSOLE_FONT ?=
CONSOLE_VM = "$(INSTALLER)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")
CONSOLE_RUST = $(if $(RUSTC),$(RUSTC),rustc) --edition 2021 -O -C strip=symbols -Dwarnings
USER_VM ?= build/user
USER_BIN ?= build/user-bin
USER_ARM64 ?= build/user-arm64
USER_ARM_BIN ?= build/arm-user-bin
USER_DEMO ?= build/nixith-user-7.4.pyz
HOME_BIN ?= build/home-bin/home
ARM_HOME_BIN ?= build/arm-home-bin
PROFILE_DEMO ?= build/nixith-profile-7.4-r2.pyz
DISCOVERY_DEMO ?= build/nixith-profile-discovery-7.4.pyz
START_DEMO ?= build/nixith-7.4.pyz
CHECKED_DEMO ?= build/nixith-checked-7.4.pyz
RESUME_DEMO ?= build/nixith-resume-7.4.pyz
WHY_DEMO ?= build/nixith-why-7.4.pyz
TERMINAL_DEMO ?= build/nixith-terminal-7.4.pyz
DISCOVERY_BIN ?= build/discover-bin
DISCOVERY_ARM_BIN ?= build/arm-discover-bin
DISCOVERY_NIT ?= $(NIT_TREE)/target/discovery/release/nit
DISCOVERY_ARM_NIT ?= build/arm-discover-nit
DISCOVERY_ENV = $(HOME_ENV) NIXITH_HOME_BIN="$(abspath $(HOME_BIN))" NIXITH_ARM_HOME_BIN="$(abspath $(ARM_HOME_BIN))/home" \
                NIXITH_PROFILE_BIN="$(abspath $(DISCOVERY_BIN))" NIXITH_PROFILE_ARM_BIN="$(abspath $(DISCOVERY_ARM_BIN))" \
                NIXITH_PROFILE_NIT="$(abspath $(DISCOVERY_NIT))" NIXITH_PROFILE_ARM_NIT="$(abspath $(DISCOVERY_ARM_NIT))/nit" \
                NITH_PROFILE_HOST="$(abspath build/nith-profile-host)"
PROFILE_BIN ?= build/profile-bin
PROFILE_ARM_BIN ?= build/arm-profile-bin
PROFILE_NIT ?= $(NIT_TREE)/target/user-profile/release/nit
PROFILE_ARM_NIT ?= build/arm-profile-nit
PROFILE_X86 ?= build/user-profile-x86
PROFILE_ARM ?= build/user-profile-arm
PROFILE_ENV = $(HOME_ENV) NIXITH_PROFILE_X86="$(abspath $(PROFILE_X86))" NIXITH_PROFILE_ARM="$(abspath $(PROFILE_ARM))" \
              NIXITH_PROFILE_BIN="$(abspath $(PROFILE_BIN))" NIXITH_PROFILE_NIT="$(abspath $(PROFILE_NIT))" \
              NITH="$(abspath $(PROFILE_BIN))/nith" NINIT_BIN="$(abspath $(USER_BIN))"
HOME_DEMO ?= build/nixith-home-7.4.pyz
HOME_X86 ?= build/home-x86
HOME_ARM ?= build/home-arm
HOME_ENV = NIXITH_USER="$(abspath $(USER_VM))" NIXITH_USER_ARM64="$(abspath $(USER_ARM64))" NIXITH_HOME_X86="$(abspath $(HOME_X86))" NIXITH_HOME_ARM="$(abspath $(HOME_ARM))" NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))"
CROSS ?= build/cross
ARM64 ?= build/arm64
ARM64_DEMO ?= build/nixith-arm64-7.4.pyz
ARM64_PROGRAMS ?= build/arm-programs
ARM64_NIT ?= build/arm-nit
ARM64_EXPORT_PROGRAMS ?= build/arm-programs-export
ARM64_TOOLS ?= build/arm-toolchain
ARM64_INPUTS ?= build/arm-inputs
NIT_BUILD_CACHE ?= $(NIT_TREE)/target/native-cache/release/nit
CROSS_DEMO ?= build/nixith-cross-7.4.pyz
NIT_CROSS ?= $(NIT_TREE)/target/cross-cli/release/nit
PROFILE ?= ninit

export NINIT_TREE NIT_TREE
.PHONY: help tools nith-host cache fetch profiles graphical console check check-graphics check-boot check-updates check-install check-scheduler check-audio replay-iso check-console check-offline check-trial check-preview report workbench fetch-tools check-packages check-vm check-live nit-offline check-nit system-client check-system check-policy check-client check-project local-sign check-extra check-catalog demo check-demo check-demo-tcg export-client check-export nit-cross fetch-cross cross check-cross check-cross-tcg cross-demo check-cross-demo check-pack arm64-programs fetch-arm64 arm64 check-arm64 arm64-demo check-arm64-demo check-arm64-project check-arm64-history nit-build-cache arm64-toolchain fetch-arm64-toolchain check-arm64-toolchain check-arm64-binutils check-large-install arm64-export-programs check-arm64-export check-retarget universal check-universal nit-host nixpkgs-names check-nixpkgs-search arm64-nit check-vm-discover check-resolve arm64-live check-package-edit lab check-lab
.PHONY: uefi fetch-uefi check-uefi check-uefi-tcg check-uefi-build
.PHONY: user-uefi check-user-uefi check-user-uefi-tcg check-user-uefi-build
.PHONY: check-user-uefi-install check-user-uefi-install-tcg
.PHONY: discover-profile-tools discover-profile-clients discover-profile-demo check-discover-profile check-discover-reverse
.PHONY: terminal-demo check-terminal check-autostart
.PHONY: user-profile-demo check-user-profile-demo profile-request-host check-profile-project check-profile-extra
.PHONY: check-user-profile-boot start-demo check-start-demo check-profile-plan check-profile-programs check-profile-publish
.PHONY: check-resume-profile check-profile-why
.PHONY: user-profile-tools user-profile user-profile-x86 user-profile-arm check-user-profile check-user-profile-policy
.PHONY: check-user-profile-vm check-user-profile-home check-user-profile-interrupts check-user-profile-layer
.PHONY: home-tools home home-x86 home-arm home-demo check-home-demo check-home check-home-rust check-home-wire check-home-vm check-home-limits
.PHONY: user user-tools check-user check-user-tcg check-user-policy
.PHONY: user-arm64-tools user-arm64 check-user-arm64 user-demo check-user-demo
.NOTPARALLEL:

help:
	@printf '%s\n' 'NixithOS Next, Linux 7.4. Run as a normal user.' \
	  'make tools                  build ninit, nith and nit offline' \
	  'make nith-host              update only the host Nith project parser' \
	  'make nit-host               build only the regular nit client' \
	  'make nixpkgs-names          check or prepare the pinned offline Nixpkgs name list' \
	  'make check-resolve          test exact resolution and estimates with offline fixtures' \
	  'make check-nixpkgs-search   test candidate discovery on both architectures' \
	  'make check-arm64-history    switch architectures and run a saved personal VM without build inputs' \
	  'make check-arm64-project    boot a temporary personal ARM64 project' \
	  'make check-retarget         run one Nith project on both CPU architectures' \
	  'make universal              pack the report example for x86-64 and ARM64 in one .pyz' \
	  'make check-universal        verify the portable file and boot both guest platforms' \
	  'make local-sign             build the temporary signing tool for extra package names' \
	  'make cache                  verify cached package archives' \
	  'make fetch                  fetch missing archives and verify them' \
	  'make nit-build-cache        build the host-only signed cache reader' \
	  'make arm64-toolchain        stage twelve pinned build objects using nit offline' \
	  'make fetch-arm64-toolchain  stage the same objects and obtain missing inputs' \
	  'make check-arm64-toolchain  test offline input validation and output isolation' \
	  'make check-arm64-binutils   test cross binutils with no store in a private bwrap root' \
	  'make lab LAB=FILE.pyz       pack the committed editable lab for x86-64 and ARM64' \
	  'make check-lab              test the existing lab on both architectures' \
	  'make user                   build the unprivileged x86-64 console in a new directory' \
	  'make check-user             test user services and refusal of system control' \
	  'make check-user-tcg         force emulation for the same non-root session' \
	  'make check-user-policy      verify system and user inputs against the Rattle policy' \
	  'make user-arm64-tools       cross-compile user ninit, nith and nit for ARM64' \
	  'make user-arm64             build a native ARM64 user session from the x86-64 Nith profile' \
	  'make check-user-arm64       test an isolated ARM64 user session with QEMU' \
	  'make user-demo              pack both existing user images into a new .pyz file' \
	  'make check-user-demo        verify and boot the user archive on both targets' \
	  'make home-tools             compile the optional home client for x86-64 and ARM64' \
	  'make home                   add home support for the two existing user images' \
	  'make check-home             test snapshot safety and restore in both architectures' \
	  'make home-demo              pack a user archive with optional --home storage' \
	  'make user-profile-tools     build native user nit, nith and nixith for x86-64 and ARM64' \
	  'make user-profile           add declarative personal packages to both user VMs' \
	  'make check-user-profile     verify profiles, interruption recovery and native activation' \
	  'make start-demo             pack both architectures, seven programs and opt-in login activation' \
	  'make terminal-demo          pack the native editor and ten programs from the local cache' \
	  'make check-autostart        test service PID views and boot changes on both CPUs' \
	  'make check-terminal         edit UTF-8 in micro and move a saved note from x86-64 to ARM64' \
	  'make check-profile-why      explain selected and proposed service dependencies on both CPUs' \
	  'make check-resume-profile   resume reviewed profiles with pinned home generations on both CPUs' \
	  'make check-profile-publish  check both guests before writing a personal archive' \
	  'make check-profile-programs test program checks and rollback in the personal archive on both CPUs' \
	  'make check-profile-plan     compare the offline profile plan with live sessions on both CPUs' \
	  'make check-start-demo       boot the trusted portable archive in isolated recipient directories' \
	  'make check-user-profile-boot  test explicit activation at login on both architectures' \
	  'make user-profile-demo      pack portable personal package and service profiles' \
	  'make profile-request-host   build the personal package request reader for this host' \
	  'make discover-profile-tools build personal clients with offline exact Nixpkgs lookup' \
	  'make discover-profile-demo  pack a user session with pinned Nixpkgs candidate names' \
	  'make check-discover-profile test guest requests and a cross-platform profile rebuild' \
	  'make check-profile-project  test declared names and catalogue changes on both targets' \
	  'make check-profile-extra    test extra packages and transfer in six disposable VMs' \
	  'make check-user-profile-demo  test both native architectures from the archive' \
	  'make check-home-demo        test the archive in an empty directory on both targets' \
	  'make uefi                   turn an existing lab into a read-only x86-64 GPT boot test' \
	  'make fetch-uefi             also fetch the pinned OVMF firmware if missing' \
	  'make check-uefi             test refusal and offline UEFI boot on the existing image' \
	  'make check-uefi-tcg         force emulation for the UEFI boot test' \
	  'make check-uefi-build       compare a disposable rebuild with the existing UEFI image' \
	  'make installer              build a self-contained offline console installer for Linux 7.4 UEFI' \
	  'make workstation            build the separate installed workstation UEFI ISO' \
	  'make check-workstation-release  check the four files against the reviewed workstation kit' \
	  'make kernshuffle-prepare   compile the Linux 7.4.0 relink workspace once' \
	  'make kernshuffle-kernel    create a fresh Linux layout under KERN_KIT' \
	  'make workstation-shuffle   separate Workstation ISO with KernShuffle and uutils' \
	  'make check-workstation-shuffle  compare baseline, trial and fallback boots' \
	  'make check-workstation-rotation  test two background relinks, a failed build and fallback' \
	  'make workstation-uutils    build a separate image with Rust coreutils in user shells' \
	  'make check-workstation-uutils  test console and Foot commands inside the encrypted guest' \
	  'make workstation-tour      embed five QEMU screenshots in a standalone Russian HTML guide' \
	  'make workstation-portable  stage a standalone tester kit with firmware and a Python launcher' \
	  'make workstation-archive   verify and export the staged tester kit to a new .tar.gz' \
	  'make check-workstation-portable  verify the launch kit, move it and reboot the private encrypted VM' \
	  'make check-workstation-alone  install the pinned ISO with plain QEMU -cdrom and persistent UEFI variables' \
	  'make check-workstation-profile WORKSTATION=DIR  test a kit built with configs/user/report.nith' \
	  'make check-workstation-net  verify wired DHCP and an offline reboot in disposable QEMU' \
	  'make check-workstation-desktop  exercise IWC, the panel and persistent files in QEMU' \
	  'make check-workstation-luks  verify LUKS2, rejected installs and the named VM recovery path' \
	  'make check-workstation-https  explicitly fetch the Nix cache description from inside QEMU' \
	  'make console-kit            stage the reviewed terminal alpha, guide and checksums for local testing' \
	  'make console-release        stage verified terminal, installer and diagnostic kits for local handoff' \
	  'make check-console-release  check exact release contents against the source-controlled checksum list' \
	  'make check-console-kit      verify the complete kit and test rejection of changed or private files' \
	  'make check-console-transfer move a private terminal VM, use safe mode and change its password' \
	  'make plan-installer-profile FIRST_PROFILE=FILE.nith   verify one personal draft against the installer' \
	  'make check-installer-profile exercise first login, review, rollback and skipped activation' \
	  'make installer-tty          build a separate QEMU serial installer and installed system' \
	  'make installer-tty-demo     pack the serial console in one file with optional saved VMs' \
	  'make installer-iso          wrap the verified UEFI installer as a hybrid optical ISO' \
	  'make check-installer-iso    verify ISO layout and install via a read-only CD in QEMU' \
	  'make check-installer-iso-alone test the pinned alpha via plain QEMU -cdrom' \
	  'make check-installer-iso-usb boot a USB ISO, preserve a second disk and switch controllers' \
	  'make check-installer-iso-saved check saved installs, recovery and draft export from CD' \
	  'make check-installer-draft  export the Nith draft from a stopped VM and check the new installer plan' \
	  'make check-installer-upgrade verify a copy of the previous console VM on both new EFI images' \
	  'make check-installer-journal verify cold recovery from interrupted profile changes' \
	  'make check-installer-tty    install and reopen a named VM without GTK in a private terminal' \
	  'make doas-rs                build the unprivileged policy simulator' \
	  'make bench-workstation-dd  compare file copies on 7 B and 64 MiB inputs in a RAM guest' \
	  'make bench-workstation-listing measure ls on 8 to 8192 visible entries in a disposable VM' \
	  'make bench-workstation-uutils  measure Base64 speed and peak memory in a disposable VM' \
	  'make bench-workstation-sha256  compare sha256sum on 7 B and 64 MiB inputs in a RAM guest' \
	  'make source-plan-demo       inspect the signed offline xxd-include recipe and local inputs' \
	  'make source-options-demo    plan the signed demo recipe using SOURCE_OPTIONS=FILE.nith' \
	  'make check-source-options   compare Nith, nit and Rattle decisions for signed source plans' \
	  'make check-source-build-lock   check pinned build choices and no-clobber publication' \
	  'make source-variant-plan    inspect the selected xxd-render implementation without booting a guest' \
	  'make source-variant-package build the selected implementation or reuse its verified NAR' \
	  'make source-variant-pair    prepare both signed NARs for an offline profile switch' \
	  'make check-source-project   test saved source choices and atomic publication locally' \
	  'make check-source-transfer  transfer both source choices between independent x86-64 VMs' \
	  'make check-arm64-source-transfer  transfer both choices between ARM64 VMs' \
	  'make check-source-transfer-both   cross-check real receipts from both VM architectures' \
	  'make source-kit-tools       prepare the host commands for ./source-kit without a VM' \
	  'make source-kit-builder     prepare x86-64 Source Kit builds from authenticated inputs' \
	  'make arm64-source-kit-builder prepare the ARM64 build guest and compiler' \
	  'make check-source-kit-results verify SOURCE_KIT_ARCHIVE and SOURCE_KIT_RESULTS without QEMU' \
	  'make check-source-kit       test transfer, source inputs, lock checks and safe publication' \
	  'make check-source-kit-vm    verify SOURCE_KIT_INPUTS in an offline x86-64 VM' \
	  'make check-arm64-source-kit-vm verify SOURCE_KIT_INPUTS in an offline ARM64 VM' \
	  'make source-builder         pack a dual-architecture builder from SOURCE_BUILDER_KITS' \
	  'make check-source-builder-inputs test both architectures without QEMU' \
	  'make check-source-builder   compare standalone guest builds with SOURCE_BUILDER_RESULTS' \
	  'make source-lab             pack the Source Builder and dual-architecture RAM console' \
	  'make source-lab-kit         archive the reviewed Source Lab r8 and its eight examples' \
	  'make check-source-lab       test the portable console, named exports, imports and rollback' \
	  'make check-source-try       build, activate and roll back all four Nith options on both targets' \
	  'make check-source-fill-cache check full-cache plans and recovery after an interrupted build' \
	  'make check-source-cache     verify local reuse, simultaneous requests and offline rollbacks' \
	  'make check-source-lab-results import SOURCE_BUILDER_RESULTS, run, roll back and reject damaged NARs' \
	  'make check-source-variant   exercise the same command with different dependencies and rollback' \
	  'make check-source-variant-power-cut  verify interrupted switches on an anonymous ext4 disk' \
	  'make arm64-source-variant-pair       prepare both xxd-render variants using ARM64 guests' \
	  'make check-arm64-source-variant      verify the ARM64 selection and rollback' \
	  'make check-source-build     compare two isolated xxd-include builds with the signed NAR' \
	  'make check-source-profile   activate a verified NAR and service, exercise recovery in a RAM guest' \
	  'make source-package         verify two clean builds and export the NAR to a new file' \
	  'make check-mixed-profile    activate cached hello and built xxd with coordinated rollback' \
	  'make check-mixed-reboot     verify installed contents and recover across cold x86_64 boots' \
	  'make check-mixed-power-cut  stop disposable x86_64 guests during a joint switch and recover' \
	  'make check-arm64-mixed-profile  run the same source and cache checks on ARM64' \
	  'make check-arm64-source-build   verify the ARM64 recipe and compare two native ARM guests' \
	  'make arm64-source-package       export a verified ARM64 NAR to a new file' \
	  'make check-arm64-source-profile exercise the ARM64 source profile including rollback' \
	  'make workstation-access    prepare a separate ISO with the policy simulator and uutils' \
	  'make workstation-access-kit  stage the reviewed Access ISO with an offline test launcher' \
	  'make check-workstation-access  verify simulator isolation and 59 interactive commands in QEMU' \
	  'make check-uutils-extra     test the 54-command profile and emergency PATH in a disposable guest' \
	  'make check-uutils-files     test splitting, binary dumps and checksums with 59 applets' \
	  'make uutils-plan            print the interactive command list from UUTILS_PROFILE' \
	  'make check-uutils-filesystem  test the 64-command profile and two recovery paths' \
	  'make check-uutils-listing   test listings, colors, paths, page formatting and recovery with 69 applets' \
	  'make check-uutils-profile   boot the exact Nith selection and verify both rescue modes' \
	  'make access-plan            compile the system-only Nith access proposal to stdout' \
	  'make check-access           compare Rust with Rattle and test denial paths' \
	  'make check-access-inspect   check identity and file handling with two unprivileged UIDs' \
	  'make check-arm64-access     check the same inspector on ARM64 in a disposable guest' \
	  'make check-console-pam      verify one local login record across console and PAM in a RAM guest' \
	  'make bench-access-pam      measure validation-only PAM work in isolated doas and sudo-rs RAM guests' \
	  'make bench-doas-service    compare managed service requests and Rust/Rattle decision costs' \
	  'make bench-access-action   time a fixed diagnostic in separate doas and sudo-rs RAM guests' \
	  'make check-doas-paired     check Rust and Rattle decisions inside the disposable PAM service' \
	  'make access-lab-plan       inspect the bundled Nith project (ACCESS_PROVIDER=doas-rs or sudo-rs)' \
	  'make check-access-project  verify the Nith graph and fixed diagnostic rules offline' \
	  'make access-lab            pack the offline access review and both practice menus' \
	  'make access-lab-kit        pack the reviewed Access Lab and Nith examples' \
	  'make check-access-lab      test read-only Nith review and both practice menus' \
	  'make check-console-sudo     validate the console password with sudo-rs -v, without an action' \
	  'make check-console-session  test the console account with the fixed sudo-rs identity probe in RAM' \
	  'make check-doas-action      test one fixed ninit diagnostic with the console account in RAM' \
	  'make check-doas-service     test a ninit-owned PAM listener, recovery and restart limit in RAM' \
	  'make check-doas-reboot      cut power and check the diagnostic and account on anonymous ext4' \
	  'make check-doas-luks        run the same interruptions inside an ephemeral LUKS2 volume' \
	  'make check-doas-paired-reboot  verify supervised Rust + Rattle recovery on anonymous ext4' \
	  'make check-doas-paired-luks    test the supervised service across 12 cuts inside LUKS2' \
	  '    ACCESS_SYNC_RENAME=1       run just three cuts after a separate guest sync' \
	  'make check-doas-pam         check doas decisions with PAM and socket peer UIDs inside a RAM guest' \
	  'make check-access-pam       test PAM and a fixed sudo-rs action in a disposable Linux 7.4.0 VM' \
	  'make access-demo            explain the example policy without running any commands' \
	  'make prove-access           check the decision postcondition and negative control in AnTT' \
	  'make workstation-plan       preview one Nith project for the TUI and installed system' \
	  'make workstation-system     build the Workstation ISO from WORKSTATION_SYSTEM' \
	  'make check-workstation-system verify both initramfs layers against WORKSTATION_SYSTEM' \
	  'make check-workstation-system-vm test the unified Next example through two cold boots' \
	  'make check-workstation-system-iwc test automatic IWC and TUI overrides in the alternate example' \
	  'make workstation-login-lab  build isolated PAM login fixtures for encrypted guests' \
	  'make workstation-pair-brush-lab  build test-only paired PAM media for System r21' \
	  'make check-workstation-pair-brush-lab  check Brush, two PAM decisions and safe login' \
	  'make workstation-pair-lab    build isolated login and post-login PAM test media' \
	  'make check-workstation-pair-lab  test separate PAM decisions, password change and safe recovery' \
	  'make check-workstation-login-lab  verify login and recovery in KVM or SYSTEM_TCG=1' \
	  'make workstation-system-r12  build with 8 selectable programs and 2 base programs' \
	  'make workstation-system-r12-kit  package the reviewed r12 ISO and portable launcher' \
	  'make workstation-system-r12-projects  export System r12 Nith examples' \
	  'make brush-inputs            fetch signed Brush 0.5.0 inputs into a private store' \
	  'make fastfetch-inputs        fetch signed Fastfetch 2.71.0 inputs for Arven' \
	  'make workstation-system-r21  build System with a private one-request access audit' \
	  'make workstation-system-r21-kit  package the reviewed System r21' \
	  'make check-workstation-system-r21  test the request audit, recovery and installed guest' \
	  'make workstation-system-r20  build the System installer with a read-only drive overview' \
	  'make workstation-system-r20-kit  package the reviewed System r20' \
	  'make check-workstation-system-r20  check storage eligibility, installation and login' \
	  'make workstation-system-r19  build the Nith login shell and shared Rattle audit deadline' \
	  'make workstation-system-r19-kit  package the reviewed System r19' \
	  'make check-workstation-system-r19  verify the Nith shell, export, recovery and policy audits' \
	  'make workstation-system-r18  build a Workstation with Brush on tty1 and in Foot' \
	  'make workstation-system-r18-kit  package the reviewed System r18' \
	  'make check-workstation-system-r18  test Brush, safe login, Nith and rollback' \
	  'make check-workstation-storage  install on SATA and NVMe beside a writable spare in QEMU' \
	  'make workstation-system-r17  build System with 90 selectable uutils commands' \
	  'make workstation-system-r17-kit  package the tested System r17 image' \
	  'make workstation-system-r17-projects  export 20 reviewed Nith projects' \
	  'make check-workstation-system-r17  test migration, both installations, desktop and recovery' \
	  'make workstation-system-r16  build System with local boot and profile diagnostics' \
	  'make workstation-system-r16-kit  package the verified diagnostic Workstation' \
	  'make check-workstation-system-r16  exercise the desktop, installer, LUKS2 and doctor' \
	  'make check-workstation-doctor  check profile consistency and temporary recovery boots' \
	  'make workstation-system-r15  build Workstation with opt-in exact policy change lists' \
	  'make workstation-system-r15-kit  package the reviewed r15 ISO and portable launcher' \
	  'make check-workstation-system-r15  check full and redacted reports, rollbacks and account isolation' \
	  'make check-workstation-audit-faults  test failed checker replies under both guest UIDs' \
	  'make workstation-system-r14  build Workstation with Rust and Rattle policy comparisons' \
	  'make workstation-system-r14-kit  package the reviewed r14 ISO and portable launcher' \
	  'make check-workstation-system-r14  test comparisons, account changes, encryption and utilities' \
	  'make check-workstation-compare  verify two policies after installation, including 64 rules each' \
	  'make workstation-system-r13  build Workstation with 84 reviewed uutils' \
	  'make check-workstation-system-r13  migrate an r12 project and verify a second installation' \
	  'make check-workstation-system-r12  test project transfer and a second offline install' \
	  'make workstation-system-r11  build System r11 with a local package picker' \
	  'make workstation-system-r11-kit  package the reviewed r11 ISO and portable launcher' \
	  'make check-workstation-system-r11  verify the package picker, drafts and installed commands' \
	  'make workstation-system-r10  build System r10 with Nith IPv4 settings and 79 uutils' \
	  'make workstation-system-r10-kit  package the reviewed r10 ISO and portable launcher' \
	  'make workstation-system-r10-projects  package 12 reviewed Nith projects' \
	  'make check-workstation-system-r10  test installer, shell commands, network and package drafts' \
	  'make check-workstation-ipv4-rebuild  transfer a verified static example to new VMs' \
	  'make workstation-system-r9   build System r9 with draft export and access audit' \
	  'make workstation-system-r9-kit  package the reviewed r9 ISO and portable launcher' \
	  'make check-workstation-system-r9  test draft export and Rust + Rattle in the VM' \
	  'make workstation-system-r8   build System r8 with personal package draft editing' \
	  'make workstation-system-r8-kit  package the reviewed r8 ISO and portable launcher' \
	  'make check-workstation-system-r8  test draft preview, edits, activation and rollback' \
	  'make workstation-system-r7   suggest the Nith package selection in the installer' \
	  'make workstation-system-r7-kit  package the reviewed r7 ISO for a disposable VM' \
	  'make check-workstation-system-r7  check package previews, explicit activation and rollback' \
	  'make check-workstation-personal-rebuild  verify an empty package list across two installers' \
	  'make workstation-system-r6   build System r6 with a temporary Nith-selected utility shell' \
	  'make workstation-system-r6-kit  package the reviewed r6 ISO and portable launcher' \
	  'make check-workstation-system-r6  test installed comparisons, tool choices and rollback to parent PATH' \
	  'make check-workstation-subset-rebuild  install a second ISO with three selected applets' \
	  'make workstation-system-r5   build the console with a declarative shell utility choice' \
	  'make check-workstation-system-r5  verify the ISO, both shell choices and example providers' \
	  'make check-workstation-shell-rebuild  use the exported project in a second UEFI installation' \
	  'make workstation-system-r5-kit  package the reviewed r5 ISO and portable launcher' \
	  'make workstation-system-r4   build the console with two-proposal comparisons and 69 uutils' \
	  'make check-workstation-system-r4  verify the ISO, renamed login, installed choices and new commands' \
	  'make workstation-system-r4-kit  package the reviewed r4 ISO and portable launcher' \
	  'make workstation-system-r3   build the console with direct Nith rule inspection' \
	  'make check-workstation-system-r3  check installed and renamed accounts in the r3 guest' \
	  'make workstation-system-r3-kit  stage a reviewed r3 image for portable testing' \
	  'make workstation-system-tools build the alternate console with 64 Rust commands' \
	  'make check-workstation-system-tools test project exports, renamed users and static IPv4' \
	  'make workstation-system-tools-kit stage the reviewed Tools ISO for a portable VM' \
	  'make workstation-system-kit stage the reviewed System ISO for a portable VM' \
	  'make installer-tour         try the TUI with simulated disks in a local terminal' \
	  'make check-installer-tour   check setup in narrow and wide terminal windows' \
	  'make installer-tui          build a separate interactive Workstation ISO for the supplied KERN_KIT' \
	  'make installer-tui-kit      stage the reviewed TUI ISO with the portable VM launcher' \
	  'make installer-guide        pack the ten-screen offline walkthrough into one HTML file' \
	  'make check-installer-tui-tools check the terminal UI, fonts, locales and offline Nith profiles' \
	  'make check-installer-tui    verify account, locale, static IPv4 and profile rollback in QEMU' \
	  'make installer-demo         pack the verified USB image and firmware in a portable .pyz' \
	  'make check-installer-demo   check damaged archives and run an isolated installation from the .pyz' \
	  'make check-installer        install to anonymous virtio media, log in, apply, reboot and roll back' \
	  'make check-installer-full   also exercise SATA, NVMe, emulation, account, persistence and refusal paths' \
	  'make check-installer-saved  power off an installed VM and reopen its private compressed disk' \
	  'make diagnostic             build a Linux 7.4 UEFI keyboard and hardware check in RAM' \
	  'make diagnostic-iso         package the RAM-only UEFI check as a separate bootable CD' \
	  'make check-diagnostic-iso   test disc identity, offline boot, USB and emulated PS/2 input' \
	  'make check-diagnostic       exercise the USB keyboard with the PS/2 controller disabled' \
	  'make user-uefi              build a read-only x86-64 UEFI disk for the demo user' \
	  'make check-user-uefi        verify the user image and boot through OVMF and GRUB' \
	  'make check-user-uefi-tcg    verify a personal UEFI boot without KVM' \
	  'make check-user-uefi-install      install from a virtual USB onto an empty RAM disk, boot and roll back' \
	  'make check-user-uefi-install-tcg  exercise the same installer without KVM' \
	  'make check-user-uefi-build  compare an independent rebuild of the user disk' \
	  'make arm64-live             update interactive ARM64 tools using an existing ninit' \
	  'make check-package-edit     edit and apply packages on x86-64 and ARM64' \
	  'make arm64-nit              build only the ARM64 package client for discovery' \
	  'make check-vm-discover      test offline discovery in x86-64 and ARM64 guests' \
	  'make arm64-programs         build ARM64 userspace in a new directory' \
	  'make arm64-export-programs  build ARM64 userspace with a separate export client' \
	  'make check-arm64-export     save a project from a disposable ARM64 console and reboot it' \
	  'make fetch-arm64            fetch only missing signed ARM64 package inputs' \
	  'make arm64                  assemble the ARM64 Linux 7.4 console offline' \
	  'make arm64-demo             pack the committed ARM64 system in one file' \
	  'make check-arm64-demo       check and boot the portable ARM64 console' \
	  'make check-arm64            boot ARM64 and check a live apply and rollback' \
	  'make profiles               create a new set of three consoles' \
	  'make fetch-tools            fetch missing signed inputs of the tools example' \
	  'make workbench              include tools in a new set of six profiles' \
	  'make check-packages         test fd, jq and tree in the tools profile' \
	  'make graphical              build the three consoles and two desktops' \
	  'make console PROFILE=apps   enter a VM, type off to shut down' \
	  'make demo DEMO=FILE.pyz     package the committed offline system example in one new file' \
	  'make check-demo             verify a reproducible build and a diskless demo launch' \
	  'make check-demo-tcg         check the demo with CPU emulation instead of KVM' \
	  'make fetch-cross            prepare signed x86_64 and ARM64 inputs' \
	  'make cross                  assemble an offline x86_64 VM with ARM64 programs' \
	  'make check-cross            install and execute ARM64 hello and rg inside the VM' \
	  'make check-cross-tcg        exercise the cross VM without KVM' \
	  'make cross-demo             package the offline ARM64 example in one new file' \
	  'make check-cross-demo       verify the portable image and run its ARM64 service' \
	  'make check                  verify generations and boot the consoles' \
	  'make check-console          commands, nit, Nith, preview and DHCP' \
	  'make check-preview          run a temporary generation with an edited configuration' \
	  'make check-vm               apply, roll back and boot a temporary local history' \
	  'make check-pack             package two saved generations and boot without the build tree' \
	  'make check-live             live ninit PID 1 transactions in an offline VM' \
	  'make check-policy           compare source and compiled plans with the Rattle engine' \
	  'make check-catalog          validate local package selection and lock updates offline' \
	  'make check-extra            run a guest with file and which, using an existing cache' \
	  'make check-project          private personal configuration and guest changes' \
	  'make check-client           ordinary guest client, editor and rollback' \
	  'make check-system           coordinated package and ninit fault recovery in a VM' \
	  'make system-client          build the Rust client for preview system' \
	  'make export-client          build the optional guest client for preview system --export' \
	  'make check-export           save one Nith project from a disposable guest and boot it' \
	  'make nit-offline            build the isolated nit variant for preview --packages' \
	  'make check-nit              install, verify and roll back programs inside an offline VM' \
	  'make check-large-install    exercise 125 MiB qemu-user and recovery on a full guest tmpfs' \
	  'make check-offline          local unit tests without VM or network' \
	  'make report                 read the four archived experiments' \
	  'make check-graphics         two user sessions in each compositor' \
	  'make check-updates          signed kexec update and BIOS rollback' \
	  'make check-trial            signed A to B update on private VM disks' \
	  'make check-install ISO=DIR  test and retain a VM-only BIOS ISO' \
	  'make replay-iso ISO=DIR     test a saved ISO with a new disk file' \
	  'make check-scheduler        guest-only BPF and CPU classes' \
	  'make check-audio            guest-only silent PCM playback and recovery' \
	  'Use a fresh SET directory for assembly. Existing generations are preserved.'

tools:
	$(MAKE) -C "$(NINIT_TREE)" all
	cd "$(NIT_TREE)" && cargo build --locked --offline --release

# A separate host parser lets us retain a previously measured guest toolchain.
nith-host: build/nith-host

build/nith-host: $(wildcard $(NINIT_TREE)/src/*.rs $(NINIT_TREE)/ninit/*.rs) $(NINIT_TREE)/../VERSION
	mkdir -p build
	$(NITH_BUILD) -o "$@"

nit-host:
	cd "$(NIT_TREE)" && cargo build --locked --offline --release

nixpkgs-names: nit-host
	$(PYTHON) tools/name_snapshot.py $(if $(NAMES_FROM),--from-file "$(NAMES_FROM)")

check-resolve: profile-request-host
	$(PYTHON) tests/resolve_cli.py
	$(PYTHON) tests/resolve_data.py
	$(PYTHON) tests/estimate_cli.py

check-nixpkgs-search:
	$(PYTHON) tests/nixpkgs_search.py

local-sign: $(NIT_TREE)/target/local-sign

$(NIT_TREE)/target/local-sign: $(NIT_TREE)/catalog/local-sign.rs $(NIT_TREE)/src/catalog.rs
	mkdir -p "$(NIT_TREE)/target"
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 -O $(RUSTFLAGS) -Dwarnings "$<" -o "$@"

cache:
	$(PYTHON) tools/cache.py

fetch:
	$(PYTHON) tools/cache.py --fetch

fetch-tools:
	$(PYTHON) tools/cache.py --fetch --entry configs/console/tools.nith

nit-build-cache:
	cd "$(NIT_TREE)" && cargo build --locked --offline --release --features build-cache --target-dir target/native-cache

arm64-toolchain fetch-arm64-toolchain:
	$(PYTHON) tools/arm64_toolchain.py --nit "$(NIT_BUILD_CACHE)" --inputs "$(ARM64_INPUTS)" --output "$(ARM64_TOOLS)" $(if $(filter fetch-arm64-toolchain,$@),--fetch)

check-arm64-toolchain:
	NIT_BUILD_CACHE="$(NIT_BUILD_CACHE)" ARM64_INPUTS="$(ARM64_INPUTS)" $(PYTHON) tests/arm64_toolchain.py

check-arm64-binutils:
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/arm64_binutils.py --toolchain "$(ARM64_TOOLS)"

ARM64_LIVE ?= build/arm-live

arm64-live:
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(ARM64_LIVE)" --with-export --reuse-init "$(ARM64_PROGRAMS)/ninit"

check-package-edit: system-client nit-offline
	$(PYTHON) tests/vm_package_edit.py system
	NIXITH_ARM_PROGRAMS="$(abspath $(ARM64_LIVE))" $(PYTHON) tests/vm_package_edit.py arm64

arm64-nit:
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(ARM64_NIT)" --only nit

check-vm-discover:
	$(PYTHON) tests/vm_discover.py system
	NIXITH_ARM_NIT="$(abspath $(ARM64_NIT))/nit" $(PYTHON) tests/vm_discover.py arm64

arm64-programs:
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(ARM64_PROGRAMS)"

arm64-export-programs:
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(ARM64_EXPORT_PROGRAMS)" --with-export

check-arm64-export: nith-host
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" NIXITH_ARM_PROGRAMS="$(abspath $(ARM64_EXPORT_PROGRAMS))" $(PYTHON) tests/vm_arm64_export.py

fetch-arm64:
	$(PYTHON) tools/cache.py --fetch --system aarch64-linux --lock configs/arm64/catalog.lock

arm64:
	NIXITH_ARM_TOOLS="$(ARM64_TOOLS)" NIXITH_ARM_PROGRAMS="$(ARM64_PROGRAMS)" $(PYTHON) tools/arm64.py "$(ARM64)"

check-arm64:
	NIXITH_ARM64="$(ARM64)" $(PYTHON) tests/arm64_inputs.py
	NIXITH_ARM64="$(ARM64)" NIXITH_ARM_TOOLS="$(ARM64_TOOLS)" $(PYTHON) tests/vm_arm64.py --corrupt

check-arm64-history: nith-host
	NIXITH_ARM_TOOLS="$(ARM64_TOOLS)" NIXITH_ARM_PROGRAMS="$(ARM64_PROGRAMS)" $(PYTHON) tests/vm_arm64_history.py

check-retarget: nith-host system-client nit-offline
	$(PYTHON) tests/retarget.py
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" NIXITH_ARM_PROGRAMS="$(abspath $(ARM64_PROGRAMS))" $(PYTHON) tests/vm_retarget.py

check-arm64-project: nith-host
	NIXITH_ARM_TOOLS="$(ARM64_TOOLS)" NIXITH_ARM_PROGRAMS="$(ARM64_PROGRAMS)" $(PYTHON) tests/vm_arm64_project.py

arm64-demo:
	NIXITH_ARM_TOOLS="$(ARM64_TOOLS)" NIXITH_ARM_PROGRAMS="$(ARM64_PROGRAMS)" $(PYTHON) tools/make_arm64_demo.py "$(ARM64_DEMO)"

check-arm64-demo:
	NIXITH_ARM64="$(ARM64)" NIXITH_ARM_TOOLS="$(ARM64_TOOLS)" $(PYTHON) tests/vm_arm64.py --bundle "$(ARM64_DEMO)"

nit-cross:
	cd "$(NIT_TREE)" && cargo build --locked --offline --release --target-dir target/cross-cli

fetch-cross: nit-cross local-sign
	NIT="$(NIT_CROSS)" $(PYTHON) tools/cross.py --fetch

cross: nit-cross
	NIT="$(NIT_CROSS)" $(PYTHON) tools/cross.py --build "$(CROSS)"

check-cross:
	NIT="$(NIT_CROSS)" $(PYTHON) tests/cross_inputs.py
	NIXITH_CROSS="$(CROSS)" $(PYTHON) tests/vm_cross.py

check-cross-tcg:
	NIXITH_CROSS="$(CROSS)" $(PYTHON) tests/vm_cross.py --tcg --service

cross-demo: nit-cross
	NIT="$(NIT_CROSS)" $(PYTHON) tools/make_demo.py --cross "$(CROSS_DEMO)"

check-cross-demo:
	NIXITH_CROSS="$(CROSS)" $(PYTHON) tests/vm_cross.py --bundle "$(CROSS_DEMO)" --service

workbench:
	$(PYTHON) tools/profiles.py "$(SET)" --cache "$(CACHE)" --graphical --tools

check-packages:
	$(PYTHON) tests/selection.py "$(SET)"

profiles:
	$(PYTHON) tools/profiles.py "$(SET)" --cache "$(CACHE)"

graphical:
	$(PYTHON) tools/profiles.py "$(SET)" --cache "$(CACHE)" --graphical

console:
	$(PYTHON) tools/console.py "$(SET)/$(PROFILE)"

lab: system-client nit-offline
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" NIXITH_ARM_PROGRAMS="$(abspath $(ARM64_LIVE))" $(PYTHON) tools/make_lab.py "$(LAB)"

check-lab:
	$(PYTHON) tests/lab.py
	$(PYTHON) tests/vm_lab.py "$(LAB)"

# Keep measured PID 1 and parser binaries for other images unchanged.
$(USER_BIN)/linux.o: $(NINIT_TREE)/ninit/linux.c
	mkdir -p "$(USER_BIN)"
	$(CC) $(CPPFLAGS) $(CFLAGS) -O2 -Wall -Wextra -c "$<" -o "$@"

$(USER_BIN)/ninit: $(wildcard $(NINIT_TREE)/ninit/*.rs) $(USER_BIN)/linux.o Makefile
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 --crate-name ninit -O -Dwarnings -C link-arg="$(USER_BIN)/linux.o" \
	    --remap-path-prefix "$(NINIT_TREE)=/src/nith" "$(NINIT_TREE)/ninit/main.rs" -o "$@"

$(USER_BIN)/nith: $(wildcard $(NINIT_TREE)/src/*.rs $(NINIT_TREE)/ninit/*.rs)
	mkdir -p "$(USER_BIN)"
	$(NITH_BUILD) -o "$@"

user-tools: $(USER_BIN)/ninit $(USER_BIN)/nith

user: user-tools
	NINIT_BIN="$(abspath $(USER_BIN))" NITH="$(abspath $(USER_BIN))/nith" $(PYTHON) tools/image.py configs/console/user.nith "$(USER_VM)" --cache "$(CACHE)"

check-user-policy:
	ENGINE="$(ENGINE)" NITH="$(abspath $(USER_BIN))/nith" $(PYTHON) tests/user_policy.py "$(USER_VM)"

check-user check-user-tcg:
	$(PYTHON) tests/vm_user.py "$(USER_VM)" $(if $(filter check-user-tcg,$@),--tcg)

user-arm64-tools:
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(USER_ARM_BIN)" --only user

user-arm64: user-tools
	NINIT_BIN="$(abspath $(USER_BIN))" NITH="$(abspath $(USER_BIN))/nith" $(PYTHON) tools/user_image.py "$(USER_ARM64)" --tools "$(ARM64_TOOLS)" --programs "$(USER_ARM_BIN)"

check-user-arm64:
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_user.py "$(USER_ARM64)" --system aarch64-linux

# Keep root clients and previously measured user binaries separate.
user-profile-tools:
	@test ! -e "$(PROFILE_ARM_BIN)" && test ! -L "$(PROFILE_ARM_BIN)" || { echo "Choose a new PROFILE_ARM_BIN" >&2; exit 1; }
	@test ! -e "$(PROFILE_ARM_NIT)" && test ! -L "$(PROFILE_ARM_NIT)" || { echo "Choose a new PROFILE_ARM_NIT" >&2; exit 1; }
	mkdir -p "$(PROFILE_BIN)" "$(dir $(PROFILE_ARM_BIN))" "$(dir $(PROFILE_ARM_NIT))"
	$(NITH_BUILD) -o "$(PROFILE_BIN)/nith"
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 --crate-name nixith -O -Dwarnings --cfg user_profile system/main.rs -o "$(PROFILE_BIN)/nixith"
	cd "$(NIT_TREE)" && cargo build --locked --offline --release --features offline-profile --target-dir target/user-profile
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(PROFILE_ARM_BIN)" --only profile
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(PROFILE_ARM_NIT)" --only nit

user-profile-x86:
	$(PYTHON) tools/make_user_profile.py "$(PROFILE_X86)" --system x86_64-linux --base "$(USER_VM)" \
	  --programs "$(PROFILE_BIN)" --compiler "$(PROFILE_BIN)/nith" --nit "$(PROFILE_NIT)"

user-profile-arm:
	$(PYTHON) tools/make_user_profile.py "$(PROFILE_ARM)" --system aarch64-linux --base "$(USER_ARM64)" \
	  --programs "$(PROFILE_ARM_BIN)" --compiler "$(PROFILE_BIN)/nith" --nit "$(PROFILE_ARM_NIT)/nit"

user-profile: user-profile-x86 user-profile-arm

check-user-profile-policy:
	$(PROFILE_ENV) ENGINE="$(ENGINE)" $(PYTHON) tests/user_profile_policy.py

check-user-profile-layer:
	$(PROFILE_ENV) $(PYTHON) tests/user_pool.py
	$(PYTHON) tests/profile_layer.py
	$(PYTHON) tests/profile_draft.py
	$(PYTHON) tests/profile_export.py

check-user-profile-vm:
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_session.py
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_session.py --system aarch64-linux
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_why.py
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_why.py --system aarch64-linux
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_programs.py
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_programs.py --system aarch64-linux

check-autostart:
	$(PROFILE_ENV) $(PYTHON) tests/vm_autostart.py
	$(PROFILE_ENV) $(PYTHON) tests/vm_autostart.py --system aarch64-linux

check-user-profile-boot:
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_boot.py
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_boot.py --case failed
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_boot.py --system aarch64-linux --case invalid
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_boot.py --system aarch64-linux --case manual
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_boot.py --archive "$(PROFILE_DEMO)" --case manual
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_boot.py --archive "$(PROFILE_DEMO)" --case invalid
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_boot.py --archive "$(PROFILE_DEMO)" --system aarch64-linux --case failed
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_boot.py --archive "$(PROFILE_DEMO)" --system aarch64-linux

check-user-profile-home:
	$(PROFILE_ENV) $(PYTHON) tests/vm_user_packages.py
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_draft.py
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_legacy.py

check-user-profile-interrupts: profile-request-host
	$(PROFILE_ENV) NITH_PROFILE_HOST="$(abspath build/nith-profile-host)" $(PYTHON) tests/vm_profile_interrupts.py

check-user-profile: check-user-profile-layer check-user-profile-policy check-user-profile-vm check-user-profile-home check-user-profile-interrupts

# Keep older portable archives and their measured binaries intact.
discover-profile-clients:
	@test ! -e "$(DISCOVERY_ARM_BIN)" && test ! -L "$(DISCOVERY_ARM_BIN)" || { echo "Choose a new DISCOVERY_ARM_BIN" >&2; exit 1; }
	@test ! -e "$(DISCOVERY_BIN)" && test ! -L "$(DISCOVERY_BIN)" || { echo "Choose a new DISCOVERY_BIN" >&2; exit 1; }
	mkdir -p "$(DISCOVERY_BIN)" "$(dir $(DISCOVERY_ARM_BIN))"
	$(NITH_BUILD) -o "$(DISCOVERY_BIN)/nith"
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 --crate-name nixith -O -Dwarnings --cfg user_profile system/main.rs -o "$(DISCOVERY_BIN)/nixith"
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(DISCOVERY_ARM_BIN)" --only profile

discover-profile-tools: discover-profile-clients
	@test ! -e "$(DISCOVERY_ARM_NIT)" && test ! -L "$(DISCOVERY_ARM_NIT)" || { echo "Choose a new DISCOVERY_ARM_NIT" >&2; exit 1; }
	mkdir -p "$(dir $(DISCOVERY_ARM_NIT))"
	cd "$(NIT_TREE)" && cargo build --locked --offline --release --features offline-profile --target-dir target/discovery
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(DISCOVERY_ARM_NIT)" --only nit

discover-profile-demo: profile-request-host
	$(DISCOVERY_ENV) $(PYTHON) nixith-vm profile "$(DISCOVERY_DEMO)" --config configs/user/profile.nith --no-nix --nixpkgs

start-demo: profile-request-host
	$(DISCOVERY_ENV) $(PYTHON) nixith-vm profile "$(START_DEMO)" --config configs/user/tools.nith --no-nix --nixpkgs

terminal-demo: profile-request-host
	$(DISCOVERY_ENV) $(PYTHON) nixith-vm profile "$(TERMINAL_DEMO)" --config configs/user/terminal.nith --no-nix --nixpkgs

check-terminal:
	$(PYTHON) -I "$(TERMINAL_DEMO)" --check
	$(PYTHON) preview user --archive "$(TERMINAL_DEMO)" --check
	$(PYTHON) tests/vm_terminal.py --archive "$(TERMINAL_DEMO)"
	$(PYTHON) tests/vm_terminal.py --archive "$(TERMINAL_DEMO)" --transfer

check-start-demo:
	$(PYTHON) -I "$(START_DEMO)" --check
	$(PYTHON) preview user --archive "$(START_DEMO)" --check
	$(PYTHON) tests/vm_profile_boot.py --standalone --archive "$(START_DEMO)"
	$(PYTHON) tests/vm_profile_boot.py --standalone --archive "$(START_DEMO)" --system aarch64-linux
	$(PYTHON) tests/vm_profile_boot.py --standalone --archive "$(START_DEMO)" --case failed
	$(PYTHON) tests/vm_profile_boot.py --standalone --archive "$(START_DEMO)" --case invalid
	$(PYTHON) tests/vm_profile_boot.py --standalone --archive "$(START_DEMO)" --case manual --system aarch64-linux
	$(PYTHON) tests/vm_profile_tools.py --archive "$(START_DEMO)"

check-profile-why:
	$(PYTHON) tests/vm_profile_why.py --archive "$(WHY_DEMO)"
	$(PYTHON) tests/vm_profile_why.py --archive "$(WHY_DEMO)" --system aarch64-linux

check-resume-profile:
	$(PYTHON) tests/profile_resume_cli.py --archive "$(RESUME_DEMO)"
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_resume.py
	$(PYTHON) tests/vm_profile_resume.py --archive "$(PROFILE_DEMO)"
	$(PYTHON) tests/vm_profile_resume.py --archive "$(CHECKED_DEMO)"
	$(PYTHON) tests/vm_profile_resume.py --standalone --archive "$(RESUME_DEMO)"
	$(PYTHON) tests/vm_profile_resume.py --standalone --archive "$(RESUME_DEMO)" --recovery

check-profile-publish: profile-request-host
	$(PROFILE_ENV) NITH_PROFILE_HOST="$(abspath build/nith-profile-host)" $(PYTHON) tests/profile_publish.py

check-profile-programs:
	$(PYTHON) tests/vm_profile_programs.py --archive "$(CHECKED_DEMO)"
	$(PYTHON) tests/vm_profile_programs.py --archive "$(CHECKED_DEMO)" --system aarch64-linux

check-profile-plan: profile-request-host
	$(PYTHON) tests/guest_commands.py
	$(PYTHON) tests/profile_inputs.py
	NITH_PROFILE_HOST="$(abspath build/nith-profile-host)" $(PYTHON) tests/profile_plan_cli.py --archive "$(START_DEMO)" --previous "$(PROFILE_DEMO)"
	NITH_PROFILE_HOST="$(abspath build/nith-profile-host)" $(PYTHON) tests/vm_profile_plan.py --archive "$(START_DEMO)"

check-discover-profile: profile-request-host
	$(DISCOVERY_ENV) $(PYTHON) tests/vm_profile_request.py --archive "$(DISCOVERY_DEMO)"

check-discover-reverse: profile-request-host
	$(DISCOVERY_ENV) $(PYTHON) tests/vm_profile_reverse.py --archive "$(DISCOVERY_DEMO)"

profile-request-host: build/nith-profile-host

build/nith-profile-host: $(wildcard $(NINIT_TREE)/src/*.rs $(NINIT_TREE)/ninit/*.rs)
	mkdir -p build
	$(NITH_BUILD) -o "$@"

check-profile-project: profile-request-host
	$(PROFILE_ENV) $(PYTHON) tests/profile_project.py
	$(PROFILE_ENV) $(PYTHON) tests/user_rebase.py

PROFILE_EXTRA ?= build/nixith-profile-hyperfine-7.4.pyz
PROFILE_TOOLS ?= build/nixith-profile-tools-7.4.pyz
check-profile-extra:
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_extra.py --archive "$(PROFILE_EXTRA)"
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_tools.py --archive "$(PROFILE_TOOLS)"

user-profile-demo:
	NITH="$(abspath $(PROFILE_BIN))/nith" $(PYTHON) tools/user_image.py "$(PROFILE_DEMO)" --pack "$(USER_VM)" "$(USER_ARM64)" \
	  --home-clients "$(HOME_BIN)" "$(ARM_HOME_BIN)/home" --tools "$(ARM64_TOOLS)" \
	  --profile "$(PROFILE_BIN)" "$(PROFILE_ARM_BIN)" "$(PROFILE_NIT)" "$(PROFILE_ARM_NIT)/nit"

check-user-profile-demo:
	$(PYTHON) tests/profile_archive.py
	$(PYTHON) -I "$(PROFILE_DEMO)" --check
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_session.py --archive "$(PROFILE_DEMO)" --tcg
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_session.py --archive "$(PROFILE_DEMO)" --system aarch64-linux
	$(PROFILE_ENV) $(PYTHON) tests/vm_profile_draft.py --archive "$(PROFILE_DEMO)"

# Layer a new client over each fixed user image. Never replace the base VM.
home-tools:
	@test ! -e "$(ARM_HOME_BIN)" && test ! -L "$(ARM_HOME_BIN)" || { echo "Choose a new ARM_HOME_BIN directory" >&2; exit 1; }
	mkdir -p "$(dir $(HOME_BIN))" "$(dir $(ARM_HOME_BIN))"
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 --crate-name home -O $(RUSTFLAGS) -Dwarnings --remap-path-prefix "$(CURDIR)=/src/home" home/main.rs -o "$(HOME_BIN)"
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(ARM_HOME_BIN)" --only home

home-x86:
	$(PYTHON) tools/make_home.py "$(HOME_X86)" --system x86_64-linux --base "$(USER_VM)" --client "$(HOME_BIN)"

home-arm:
	$(PYTHON) tools/make_home.py "$(HOME_ARM)" --system aarch64-linux --base "$(USER_ARM64)" --client "$(ARM_HOME_BIN)/home" --tools "$(ARM64_TOOLS)"

home: home-x86 home-arm

check-home-rust:
	mkdir -p build
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 -Dwarnings --test home/payload.rs -o build/test-home-payload
	build/test-home-payload

check-home-wire:
	$(PYTHON) tests/home_store.py
	$(PYTHON) tests/home_wire.py
	$(PYTHON) tests/home_cli.py

check-home-vm:
	$(HOME_ENV) $(PYTHON) tests/vm_home.py

check-home-limits:
	$(HOME_ENV) $(PYTHON) tests/vm_home_limits.py

check-home: check-home-rust check-home-wire check-home-vm check-home-limits

home-demo:
	NITH="$(abspath $(USER_BIN))/nith" $(PYTHON) tools/user_image.py "$(HOME_DEMO)" --pack "$(USER_VM)" "$(USER_ARM64)" --home-clients "$(HOME_BIN)" "$(ARM_HOME_BIN)/home" --tools "$(ARM64_TOOLS)"

check-home-demo:
	$(PYTHON) tests/home_archive.py
	$(PYTHON) -I "$(HOME_DEMO)" --check
	$(HOME_ENV) $(PYTHON) tests/vm_home_demo.py "$(HOME_DEMO)"

user-demo:
	NITH="$(abspath $(USER_BIN))/nith" $(PYTHON) tools/user_image.py "$(USER_DEMO)" --pack "$(USER_VM)" "$(USER_ARM64)"

check-user-demo:
	$(PYTHON) tests/universal.py
	$(PYTHON) -I "$(USER_DEMO)" --check
	$(PYTHON) tests/vm_user.py "$(USER_DEMO)" --archive
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_user.py "$(USER_DEMO)" --archive --system aarch64-linux

.PHONY: diagnostic check-diagnostic check-diagnostic-ps2 diagnostic-iso check-diagnostic-iso

build/diagnostic-screen: diagnostic/main.rs
	mkdir -p build
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 -O -C strip=symbols -Dwarnings $< -o "$@"

diagnostic: build/diagnostic-screen nith-host $(USER_BIN)/ninit
	$(PYTHON) tools/console_efi.py "$(DIAGNOSTIC)" --ninit "$(USER_BIN)/ninit"

diagnostic-iso:
	$(PYTHON) tools/console_iso.py "$(DIAGNOSTIC_ISO)" --diagnostic --media "$(DIAGNOSTIC)"

check-diagnostic-iso:
	$(PYTHON) tools/console_iso.py "$(DIAGNOSTIC_ISO)" --diagnostic --check
	$(PYTHON) tests/console_iso_layout.py "$(DIAGNOSTIC_DISC)" "$(DIAGNOSTIC)" --diagnostic
	$(PYTHON) tests/diagnostic_iso_inputs.py "$(DIAGNOSTIC_ISO)" --firmware "$(USER_UEFI)"
	$(PYTHON) tests/vm_diagnostic_iso.py "$(DIAGNOSTIC_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")
	$(PYTHON) tests/vm_diagnostic_iso.py "$(DIAGNOSTIC_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)") --ps2 --tcg

check-diagnostic check-diagnostic-ps2:
	$(PYTHON) tests/diagnostic_input.py
	$(PYTHON) tests/vm_diagnostic.py "$(DIAGNOSTIC)" --firmware "$(USER_UEFI)" $(if $(filter check-diagnostic-ps2,$@),--ps2 --tcg)

.PHONY: installer installer-tools check-installer-tools check-installer check-installer-full
.PHONY: installer-demo check-installer-demo check-installer-saved check-installer-upgrade
.PHONY: installer-iso check-installer-iso check-installer-iso-tcg check-installer-iso-saved
.PHONY: check-installer-iso-alone check-installer-iso-usb
.PHONY: installer-tty installer-tty-demo check-installer-tty check-installer-tty-tcg
.PHONY: console-kit check-console-kit check-console-transfer
.PHONY: plan-installer-profile check-installer-profile check-installer-draft
.PHONY: check-installer-sata check-installer-nvme check-installer-tcg check-installer-refuse
.PHONY: check-installer-account check-installer-recovery check-installer-journal

.PHONY: check-workstation-release check-workstation-alone check-workstation-profile
.PHONY: kernshuffle-prepare kernshuffle-kernel check-kernshuffle workstation-shuffle check-workstation-shuffle check-workstation-rotation
.PHONY: workstation-uutils check-workstation-uutils workstation-tour workstation-portable workstation-archive check-workstation-portable
.PHONY: workstation check-workstation-tools check-workstation-net check-workstation-https check-workstation-desktop check-workstation-luks check-workstation-luks-tools

workstation: installer-tools build/workstation-net build/workstation-iwc build/workstation-setup
	$(PYTHON) tools/make_workstation.py "$(WORKSTATION)" $(WORKSTATION_SHELL_ARG) --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" $(FIRST_ARG)

build/kernshuffle: kernel/kernshuffle/src/main.rs kernel/kernshuffle/src/assessment.rs
	mkdir -p build
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 --crate-name kernshuffle -Dwarnings -O "$<" -o "$@"

kernshuffle-prepare:
	$(PYTHON) kernel/kernshuffle/build.py prepare "$(KERN_ARCHIVE)" "$(KERN_WORK)" -j "$(KERN_JOBS)"

kernshuffle-kernel: build/kernshuffle
	$(PYTHON) kernel/kernshuffle/build.py relink "$(KERN_WORK)" "$(KERN_KIT)" --tool "$<"

check-kernshuffle: build/kernshuffle
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 -Dwarnings --test kernel/kernshuffle/src/main.rs -o build/kernshuffle-tests
	build/kernshuffle-tests
	$(PYTHON) tests/kernshuffle_inputs.py "$(KERN_ISO)" "$(KERN_KIT)" "$(KERN_NEXT)"

workstation-shuffle: installer-tools build/workstation-net build/workstation-iwc build/workstation-setup
	$(PYTHON) tools/make_workstation.py "$(KERN_ISO)" --shell busybox --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" --uutils --kernshuffle "$(KERN_KIT)" $(FIRST_ARG)

check-workstation-shuffle: check-kernshuffle
	$(PYTHON) tests/vm_workstation_kernshuffle.py "$(KERN_ISO)" --next-kernel "$(KERN_NEXT)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-workstation-rotation: build/kernshuffle
	$(PYTHON) tests/vm_workstation_kernshuffle.py "$(KERN_ISO)" --rotate-kernel "$(KERN_WORK)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

workstation-uutils: installer-tools build/workstation-net build/workstation-iwc build/workstation-setup
	$(PYTHON) tools/make_workstation.py "$(WORKSTATION_UUTILS)" --shell busybox --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" --uutils $(FIRST_ARG)

check-workstation-uutils:
	$(PYTHON) tests/workstation_uutils_inputs.py
	$(PYTHON) tests/vm_workstation_uutils.py "$(WORKSTATION_UUTILS)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-workstation-release:
	$(PYTHON) tools/console_iso.py "$(WORKSTATION)" --workstation --check
	cmp docs/results/workstation-7.4/release.sha256 "$(WORKSTATION)/SHA256SUMS"

workstation-tour:
	$(PYTHON) tools/workstation_tour.py "$(WORKSTATION_TOUR)"

workstation-portable:
	$(PYTHON) tools/workstation_release.py "$(WORKSTATION_PORTABLE)"

workstation-archive:
	$(PYTHON) tools/workstation_release.py "$(WORKSTATION_PORTABLE)" --archive "$(WORKSTATION_PORTABLE).tar.gz"

check-workstation-portable:
	$(PYTHON) tools/workstation_release.py "$(WORKSTATION_PORTABLE)" --check
	$(PYTHON) tests/workstation_release_inputs.py "$(WORKSTATION_PORTABLE)"
	$(PYTHON) tests/workstation_portable_inputs.py "$(WORKSTATION_PORTABLE)"
	$(PYTHON) tests/vm_workstation_portable.py "$(WORKSTATION_PORTABLE)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-workstation-alone:
	$(PYTHON) tests/vm_workstation_external.py "$(WORKSTATION_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-workstation-profile:
	$(PYTHON) tests/vm_workstation_profile.py $(WORKSTATION_VM)

check-workstation-tools:
	$(CONSOLE_RUST) --test network/main.rs -o build/workstation-net-test
	./build/workstation-net-test
	$(PYTHON) tests/online_drivers.py
	$(PYTHON) tests/workstation_inputs.py "$(WORKSTATION)" --firmware "$(USER_UEFI)"

check-workstation-net: check-workstation-tools
	$(PYTHON) tests/vm_workstation_net.py $(WORKSTATION_VM)

check-workstation-desktop:
	PYTHONPATH=. $(PYTHON) tests/workstation_foot.py
	$(PYTHON) tests/workstation_libraries.py
	$(PYTHON) tests/vm_workstation_desktop.py $(WORKSTATION_VM)

check-workstation-luks-tools:
	mkdir -p build
	$(CONSOLE_RUST) $(RUSTFLAGS) --test --cfg workstation console_install/main.rs -o build/workstation-setup-tests
	./build/workstation-setup-tests
	$(PYTHON) tests/workstation_hooks.py
	$(PYTHON) tests/workstation_crypto.py
	$(PYTHON) tests/workstation_saved.py

check-workstation-luks: check-workstation-luks-tools
	$(PYTHON) tests/vm_workstation_cancel.py $(WORKSTATION_VM)
	$(PYTHON) tests/vm_workstation_luks.py $(WORKSTATION_VM)
	$(PYTHON) tests/vm_workstation_saved.py $(WORKSTATION_VM)

check-workstation-https:
	$(PYTHON) tests/vm_workstation_https.py $(WORKSTATION_VM)

build/workstation-iwc: tools/workstation_iwc.sh desktop/iwc-workstation.patch
	bash tools/workstation_iwc.sh

build/workstation-net: network/main.rs network/ipv4.rs
	mkdir -p build
	$(CONSOLE_RUST) $< -o "$@"

# Arven media use a shell and separately invoked steps. The historical
# workstation and diagnostic targets below keep their original test frontends.
build/arven-manual build/arven-manual-tests: $(SETUP_SOURCES) configs/console/install.rune configs/console/arven.rune $(ACCESS_LANG)
	mkdir -p build
	$(CONSOLE_RUST) $(RUSTFLAGS) --cfg workstation --cfg brush_shell --cfg arven_manual \
	  --extern nith_lang=$(ACCESS_LANG) $(if $(filter %-tests,$@),--test) console_install/main.rs -o "$@"

build/arven-manual-tests: docs/manual-settings.ru.md

.PHONY: check-manual arven-iso
ARVEN_ISO ?= build/arven-7.4/kit
arven-iso: check-brush-inputs check-fastfetch-inputs access-offline-client nith-host $(USER_BIN)/ninit build/workstation-net build/workstation-iwc build/arven-manual build/console-nixith-brush $(ACCESS_CLIENT) build/doas-rs-system $(ACCESS_ENGINE)
	mkdir -p "$(dir $(ARVEN_ISO))"
	$(PYTHON) tools/make_workstation.py "$(ARVEN_ISO)" --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" \
	    --system-profile configs/console/arven.rune --kernshuffle "$(KERN_KIT)" --access-engine "$(ACCESS_ENGINE)" \
	    --access-nit "$(ACCESS_OFFLINE)/release/nit" --access-audit

check-manual: build/arven-manual build/arven-manual-tests
	build/arven-manual-tests

build/workstation-setup: $(SETUP_SOURCES)
	mkdir -p build
	$(CONSOLE_RUST) $(RUSTFLAGS) --cfg workstation console_install/main.rs -o "$@"

build/console-setup: $(SETUP_SOURCES)
	mkdir -p build
	$(CONSOLE_RUST) $(RUSTFLAGS) console_install/main.rs -o "$@"

INSTALLED_SOURCES = $(wildcard system/*.rs) ../VERSION console_install/terminal.rs console_install/raw_mode.rs network/ipv4.rs console_install/defaults.rs console_install/keymaps.txt console_install/locales.txt configs/console/etc/passwd configs/console/etc/group
build/console-nixith: $(INSTALLED_SOURCES)
	mkdir -p build
	$(CONSOLE_RUST) --crate-name nixith --cfg user_profile --cfg installed system/main.rs -o "$@"

.PHONY: check-mixed-profile check-mixed-reboot check-mixed-power-cut check-arm64-mixed-profile source-options-demo check-source-options source-plan-demo source-client check-source-build source-package check-source-profile source-image-client

.PHONY: arm64-source-plan check-arm64-source-build arm64-source-package check-arm64-source-profile

$(SOURCE_ARM_PROGRAMS)/nit:
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(SOURCE_ARM_PROGRAMS)" --only user

$(sort $(SOURCE_ARM_SESSION)/nixith $(SOURCE_VARIANT_ARM_SESSION)/nixith):
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(@D)" --only source-profile

arm64-source-plan: source-client nit-build-cache
	$(PYTHON) tests/vm_source_build.py $(SOURCE_ARM_INPUTS) --plan

check-arm64-source-build: source-client nit-build-cache nith-host $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit
	$(PYTHON) tests/source_inputs.py $(SOURCE_ARM_INPUTS)
	$(PYTHON) tests/vm_source_build.py $(SOURCE_ARM_ARGS)

arm64-source-package: source-client nit-build-cache nith-host $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit
	$(PYTHON) tests/vm_source_build.py $(SOURCE_ARM_ARGS) --export "$(SOURCE_ARM_PACKAGE)"

check-arm64-source-profile: source-client nit-build-cache nith-host $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_ARM_SESSION)/nixith
	$(PYTHON) tests/vm_source_profile.py $(SOURCE_ARM_ARGS) --session "$(SOURCE_ARM_SESSION)" --package "$(SOURCE_ARM_PACKAGE)"

source-client:
	cargo build --manifest-path "$(NIT_TREE)/Cargo.toml" --locked --offline --release --target-dir "$(SOURCE_BIN)"

.PHONY: check-source-project
check-source-project:
	mkdir -p build
	$(CONSOLE_RUST) --crate-name nixith --cfg user_profile --cfg test_interrupts --cfg source_profile --test system/main.rs -o build/nixith-source-tests
	build/nixith-source-tests
	$(PYTHON) tests/source_transfer_inputs.py

$(SOURCE_SESSION)/nixith: $(wildcard system/*.rs tests/source/*.rs) ../VERSION
	mkdir -p "$(SOURCE_SESSION)"
	$(CONSOLE_RUST) --crate-name nixith --cfg user_profile --cfg test_interrupts --cfg source_profile system/main.rs -o "$@"

$(SOURCE_SESSION)/nith: $(wildcard $(NINIT_TREE)/src/*.rs $(NINIT_TREE)/ninit/*.rs)
	mkdir -p "$(SOURCE_SESSION)"
	$(NITH_BUILD) --cfg test_interrupts -o "$@"

source-image-client:
	cargo build --manifest-path "$(NIT_TREE)/Cargo.toml" --locked --offline --release --features source-image --target-dir "$(SOURCE_IMAGE_CLI)"

check-source-profile: source-image-client nith-host $(USER_BIN)/ninit $(SOURCE_SESSION)/nith $(SOURCE_SESSION)/nixith
	$(PYTHON) tests/vm_source_profile.py --nit "$(SOURCE_IMAGE_NIT)" --session "$(SOURCE_SESSION)" \
	    --ninit "$(USER_BIN)/ninit" --package "$(SOURCE_PACKAGE)" --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(SOURCE_TCG)),--tcg)

check-mixed-profile: source-image-client nith-host $(USER_BIN)/ninit $(SOURCE_SESSION)/nith $(SOURCE_SESSION)/nixith
	$(PYTHON) tests/source_mixed_inputs.py --nit "$(SOURCE_IMAGE_NIT)" --package "$(SOURCE_PACKAGE)"
	$(PYTHON) tests/vm_source_profile.py --mixed --nit "$(SOURCE_IMAGE_NIT)" --session "$(SOURCE_SESSION)" \
	    --ninit "$(USER_BIN)/ninit" --package "$(SOURCE_PACKAGE)" --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(SOURCE_TCG)),--tcg)

.PHONY: check-source-component-power-cut
check-mixed-reboot check-mixed-power-cut check-source-component-power-cut: source-image-client nith-host $(USER_BIN)/ninit $(SOURCE_SESSION)/nith $(SOURCE_SESSION)/nixith
	$(PYTHON) tests/mixed_disk_inputs.py
	$(PYTHON) tests/vm_mixed_reboot.py --kit "$(KERN_KIT)" --session "$(SOURCE_SESSION)" \
	    --ninit "$(USER_BIN)/ninit" --package "$(SOURCE_PACKAGE)" --nit "$(SOURCE_IMAGE_NIT)" \
	    $(if $(filter %-power-cut,$@),--power-cut) $(if $(filter 1,$(SOURCE_TCG)),--tcg) \
	    $(if $(filter check-source-component-power-cut,$@),--activate "$(SOURCE_COMPONENT_PACKAGE)")

check-arm64-mixed-profile: source-image-client nit-build-cache nith-host $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_ARM_SESSION)/nixith
	$(PYTHON) tests/source_mixed_inputs.py $(SOURCE_ARM_PLATFORM) --nit "$(SOURCE_IMAGE_NIT)" --package "$(SOURCE_ARM_PACKAGE)"
	$(PYTHON) tests/vm_source_profile.py --mixed $(SOURCE_ARM_PLATFORM) --nit "$(SOURCE_IMAGE_NIT)" \
	    --session "$(SOURCE_ARM_SESSION)" --ninit "$(USER_BIN)/ninit" --package "$(SOURCE_ARM_PACKAGE)" \
	    --arm-tools "$(ARM64_TOOLS)" --arm-programs "$(SOURCE_ARM_PROGRAMS)"

.PHONY: source-component-plan source-component-package check-source-component check-source-component-inputs
.PHONY: arm64-source-component-plan arm64-source-component-package check-arm64-source-component

.PHONY: check-source-build-lock
check-source-build-lock:
	$(PYTHON) tests/source_build_lock_inputs.py

check-source-component-inputs: check-source-build-lock source-image-client nith-host
	$(PYTHON) tests/source_component_inputs.py --nit "$(SOURCE_IMAGE_NIT)" --nith build/nith-host

source-component-package: $(USER_BIN)/ninit
source-component-plan source-component-package: source-image-client nith-host
	$(PYTHON) tests/vm_source_components.py --nit "$(SOURCE_IMAGE_NIT)" --session "$(SOURCE_SESSION)" \
	    --package "$(SOURCE_PACKAGE)" --archive "$(SOURCE_COMPONENT_PACKAGE)" $(SOURCE_COMPONENT_CHOICE) \
	    $(if $(filter source-component-plan,$@),--plan,$(SOURCE_COMPONENT_VM))

arm64-source-component-package: $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_ARM_SESSION)/nixith
arm64-source-component-plan arm64-source-component-package: source-image-client nit-build-cache nith-host
	$(PYTHON) tests/vm_source_components.py --nit "$(SOURCE_IMAGE_NIT)" --session "$(SOURCE_ARM_SESSION)" \
	    --package "$(SOURCE_ARM_PACKAGE)" --archive "$(SOURCE_ARM_COMPONENT_PACKAGE)" $(SOURCE_COMPONENT_CHOICE) \
	    $(if $(filter arm64-source-component-plan,$@),--plan $(SOURCE_ARM_PLATFORM),$(SOURCE_COMPONENT_ARM))

check-source-component: source-image-client nith-host $(USER_BIN)/ninit $(SOURCE_SESSION)/nith $(SOURCE_SESSION)/nixith
	$(PYTHON) tests/vm_source_components.py --nit "$(SOURCE_IMAGE_NIT)" --session "$(SOURCE_SESSION)" \
	    --package "$(SOURCE_PACKAGE)" --activate "$(SOURCE_COMPONENT_PACKAGE)" $(SOURCE_COMPONENT_VM)

check-arm64-source-component: source-image-client nit-build-cache nith-host $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_ARM_SESSION)/nixith
	$(PYTHON) tests/vm_source_components.py --nit "$(SOURCE_IMAGE_NIT)" --session "$(SOURCE_ARM_SESSION)" \
	    --package "$(SOURCE_ARM_PACKAGE)" --activate "$(SOURCE_ARM_COMPONENT_PACKAGE)" $(SOURCE_COMPONENT_ARM)

VLAB = tests/source/variants/rattle
.PHONY: prove-source-variant check-source-variant-inputs source-variant-plan source-variant-package source-variant-pair
.PHONY: arm64-source-variant-plan arm64-source-variant-package arm64-source-variant-pair
.PHONY: check-source-variant check-arm64-source-variant check-source-variant-power-cut

$(SOURCE_VARIANT_ENGINE): $(VLAB)/build.sh $(VLAB)/main.rt $(VLAB)/selection.rt access/rattle/toolchain.sh
	bash $(VLAB)/build.sh "$@"

prove-source-variant:
	bash $(VLAB)/prove.sh

check-source-variant-inputs: check-source-build-lock source-image-client nith-host $(SOURCE_VARIANT_ENGINE)
	$(PYTHON) tests/source_variant_inputs.py --nit "$(SOURCE_IMAGE_NIT)" --nith build/nith-host --engine "$(SOURCE_VARIANT_ENGINE)"

source-variant-package source-variant-pair: $(USER_BIN)/ninit
source-variant-plan source-variant-package source-variant-pair: source-image-client nith-host $(SOURCE_VARIANT_ENGINE)
	$(PYTHON) tests/vm_source_variants.py $(VARIANT_HOST) \
	    $(if $(filter source-variant-plan,$@),--plan,$(SOURCE_COMPONENT_VM)) \
	    $(if $(filter source-variant-pair,$@),--both,$(SOURCE_VARIANT_CHOICE)) $(SOURCE_LOCK_ARGS)

arm64-source-variant-package arm64-source-variant-pair: $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_VARIANT_ARM_SESSION)/nixith
arm64-source-variant-plan arm64-source-variant-package arm64-source-variant-pair: source-image-client nit-build-cache nith-host $(SOURCE_VARIANT_ENGINE)
	$(PYTHON) tests/vm_source_variants.py $(VARIANT_ARM) \
	    $(if $(filter arm64-source-variant-plan,$@),--plan $(SOURCE_ARM_PLATFORM),$(SOURCE_COMPONENT_ARM)) \
	    $(if $(filter arm64-source-variant-pair,$@),--both,$(SOURCE_VARIANT_CHOICE)) $(SOURCE_LOCK_ARGS)

check-source-variant: source-image-client nith-host $(USER_BIN)/ninit $(SOURCE_SESSION)/nith $(SOURCE_SESSION)/nixith $(SOURCE_VARIANT_ENGINE)
	$(PYTHON) tests/vm_source_variants.py $(VARIANT_HOST) --activate $(SOURCE_COMPONENT_VM)

check-arm64-source-variant: source-image-client nit-build-cache nith-host $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_VARIANT_ARM_SESSION)/nixith $(SOURCE_VARIANT_ENGINE)
	$(PYTHON) tests/vm_source_variants.py $(VARIANT_ARM) --activate $(SOURCE_COMPONENT_ARM)

.PHONY: check-source-transfer check-arm64-source-transfer check-source-transfer-both
TRANSFER_ARM = --arm-tools "$(ARM64_TOOLS)" --arm-inputs "$(ARM64_INPUTS)" --arm-programs "$(SOURCE_ARM_PROGRAMS)" \
	       --cache-nit "$(NIT_BUILD_CACHE)" $(if $(SOURCE_ARM_METADATA),--arm-metadata "$(SOURCE_ARM_METADATA)")
check-source-transfer-both check-arm64-source-transfer: nit-build-cache $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_VARIANT_ARM_SESSION)/nixith
check-source-transfer check-source-transfer-both: source-image-client nith-host $(USER_BIN)/ninit $(SOURCE_SESSION)/nith $(SOURCE_SESSION)/nixith $(SOURCE_VARIANT_ENGINE)
	$(PYTHON) tests/vm_source_transfer.py $(VARIANT_HOST) --component "$(SOURCE_COMPONENT_PACKAGE)" $(SOURCE_COMPONENT_VM) \
	    $(if $(filter check-source-transfer-both,$@),--also-arm $(TRANSFER_ARM) --arm-session "$(SOURCE_VARIANT_ARM_SESSION)" \
		--arm-package "$(SOURCE_ARM_PACKAGE)" --arm-component "$(SOURCE_ARM_COMPONENT_PACKAGE)")

check-arm64-source-transfer: source-image-client nith-host $(USER_BIN)/ninit $(SOURCE_VARIANT_ENGINE)
	$(PYTHON) tests/vm_source_transfer.py $(VARIANT_ARM) --component "$(SOURCE_ARM_COMPONENT_PACKAGE)" \
	    --system aarch64-linux --ninit "$(USER_BIN)/ninit" $(TRANSFER_ARM)

$(SOURCE_LAB_HOST)/nixith: $(wildcard system/*.rs tests/source/*.rs) ../VERSION
	mkdir -p "$(@D)"
	$(CONSOLE_RUST) --crate-name nixith --cfg user_profile --cfg source_profile system/main.rs -o "$@"

$(SOURCE_LAB_ARM)/nixith:
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(@D)" --only source-lab

.PHONY: source-kit-tools check-source-kit
source-kit-tools: source-image-client nith-host $(SOURCE_VARIANT_ENGINE)
	mkdir -p build/source-kit
	cmp -s "$(SOURCE_IMAGE_NIT)" build/source-kit/nit || install -m 500 "$(SOURCE_IMAGE_NIT)" build/source-kit/nit
	cmp -s build/nith-host build/source-kit/nith || install -m 500 build/nith-host build/source-kit/nith
	cmp -s "$(SOURCE_VARIANT_ENGINE)" build/source-kit/variant-rattle || install -m 500 "$(SOURCE_VARIANT_ENGINE)" build/source-kit/variant-rattle

check-source-kit: source-kit-tools
	$(PYTHON) tests/source_kit_inputs.py

.PHONY: source-kit-builder arm64-source-kit-builder source-kit-ninit
source-kit-ninit: source-kit-tools $(USER_BIN)/ninit
	cmp -s "$(USER_BIN)/ninit" build/source-kit/ninit || install -m 500 "$(USER_BIN)/ninit" build/source-kit/ninit

source-kit-builder: source-kit-ninit
	cmp -s "$(KERN_KIT)/bzImage" build/source-kit/bzImage || install -m 400 "$(KERN_KIT)/bzImage" build/source-kit/bzImage

arm64-source-kit-builder: source-kit-ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_KIT_ARM_NIT)
	test -f "$(ARM64_TOOLS)/kernel/Image" && test -d "$(ARM64_TOOLS)/lib"
	mkdir -p build/source-kit/aarch64-linux
	test ! -e build/source-kit/aarch64-linux/toolchain || test -L build/source-kit/aarch64-linux/toolchain
	ln -sfnT "$(abspath $(ARM64_TOOLS))" build/source-kit/aarch64-linux/toolchain
	cmp -s "$(SOURCE_ARM_PROGRAMS)/ninit" build/source-kit/aarch64-linux/ninit || install -m 500 "$(SOURCE_ARM_PROGRAMS)/ninit" build/source-kit/aarch64-linux/ninit
	cmp -s "$(SOURCE_KIT_ARM_NIT)" build/source-kit/aarch64-linux/nit || install -m 500 "$(SOURCE_KIT_ARM_NIT)" build/source-kit/aarch64-linux/nit

.PHONY: check-source-kit-results
check-source-kit-results: source-kit-tools
	@test -n "$(SOURCE_KIT_ARCHIVE)" && test -n "$(SOURCE_KIT_RESULTS)" || { echo 'Set SOURCE_KIT_ARCHIVE and SOURCE_KIT_RESULTS' >&2; exit 2; }
	$(PYTHON) tests/source_kit_results.py "$(SOURCE_KIT_ARCHIVE)" "$(SOURCE_KIT_RESULTS)"

.PHONY: check-source-kit-vm check-arm64-source-kit-vm
check-source-kit-vm: source-kit-tools $(USER_BIN)/ninit
	@test -n "$(SOURCE_KIT_INPUTS)" || { echo 'Set SOURCE_KIT_INPUTS to one or more x86_64-linux kits' >&2; exit 2; }
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_source_kit.py --system x86_64-linux --ninit "$(USER_BIN)/ninit" \
	    --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(SOURCE_TCG)),--tcg) $(SOURCE_KIT_INPUTS)

$(SOURCE_KIT_ARM_NIT):
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(@D)" --only nit

$(SOURCE_KIT_ARM_NITH):
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(@D)" --only nith

check-arm64-source-kit-vm: source-kit-tools nit-build-cache $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_KIT_ARM_NIT) $(SOURCE_KIT_ARM_NITH)
	@test -n "$(SOURCE_KIT_INPUTS)" || { echo 'Set SOURCE_KIT_INPUTS to one or more aarch64-linux kits' >&2; exit 2; }
	$(PYTHON) tests/vm_source_kit.py --system aarch64-linux --ninit "$(USER_BIN)/ninit" --arm-tools "$(ARM64_TOOLS)" \
	    --arm-programs "$(SOURCE_ARM_PROGRAMS)" --arm-nit "$(SOURCE_KIT_ARM_NIT)" --arm-nith "$(SOURCE_KIT_ARM_NITH)" --cache-nit "$(NIT_BUILD_CACHE)" \
	    --arm-inputs "$(ARM64_INPUTS)" $(SOURCE_KIT_INPUTS)

$(SOURCE_STAGER_ARM):
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(@D)" --only nit-stage

.PHONY: source-builder check-source-builder-inputs check-source-builder
source-builder: source-kit-builder arm64-source-kit-builder $(SOURCE_KIT_ARM_NITH) $(SOURCE_STAGER_ARM)
	@test -n "$(SOURCE_BUILDER_KITS)" || { echo 'Set SOURCE_BUILDER_KITS to the Source Kit r1 root' >&2; exit 2; }
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tools/make_source_builder.py \
	    --kits "$(SOURCE_BUILDER_KITS)" --arm-nit "$(SOURCE_STAGER_ARM)" --arm-nith "$(SOURCE_KIT_ARM_NITH)" --output "$(SOURCE_BUILDER)"

SOURCE_BUILDER_FIXTURES = "$(SOURCE_BUILDER)" "$(SOURCE_BUILDER_KITS)" "$(SOURCE_BUILDER_RESULTS)"
check-source-builder-inputs:
	@test -n "$(SOURCE_BUILDER_KITS)" && test -n "$(SOURCE_BUILDER_RESULTS)" || { echo 'Set SOURCE_BUILDER_KITS and SOURCE_BUILDER_RESULTS' >&2; exit 2; }
	$(PYTHON) tests/source_builder_inputs.py $(SOURCE_BUILDER_FIXTURES)

check-source-builder: check-source-builder-inputs
	$(PYTHON) tests/vm_source_builder.py $(SOURCE_BUILDER_FIXTURES) $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_builder.py $(SOURCE_BUILDER_FIXTURES) --system aarch64-linux
	$(PYTHON) tests/vm_source_builder_reject.py "$(SOURCE_BUILDER)" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_builder_reject.py "$(SOURCE_BUILDER)" \
	    --system aarch64-linux --case dependency --case meta/recipe.sig --case options.nith

.PHONY: check-source-lab-results
check-source-lab-results:
	@test -n "$(SOURCE_BUILDER_RESULTS)" || { echo 'Set SOURCE_BUILDER_RESULTS to the Source Kit results root' >&2; exit 2; }
	$(PYTHON) tests/source_console_imports.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)"
	$(PYTHON) tests/vm_source_console.py "$(SOURCE_LAB)" $(if $(filter 1,$(SOURCE_TCG)),--tcg) \
	    --direct --results "$(SOURCE_BUILDER_RESULTS)/x86_64-linux/array"
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_console.py "$(SOURCE_LAB)" \
	    $(if $(filter 1,$(SOURCE_TCG)),--tcg) --results $(foreach sys,x86_64-linux aarch64-linux,$(foreach item,array header hex include,"$(SOURCE_BUILDER_RESULTS)/$(sys)/$(item)"))
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_console_reject.py "$(SOURCE_LAB)" \
	    "$(SOURCE_BUILDER_RESULTS)/x86_64-linux/header" "$(SOURCE_BUILDER_RESULTS)/aarch64-linux/array"
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_console_reject.py "$(SOURCE_LAB)" --dependency --tcg \
	    "$(SOURCE_BUILDER_RESULTS)/x86_64-linux/array" "$(SOURCE_BUILDER_RESULTS)/aarch64-linux/header"

.PHONY: source-lab check-source-lab check-source-lab-inputs check-source-try check-source-cache
ifneq ($(strip $(SOURCE_LAB_R4)),)
source-lab:
	$(PYTHON) tools/make_source_lab.py --from-r4 "$(SOURCE_LAB_R4)" --output "$(SOURCE_LAB)"
else ifneq ($(strip $(SOURCE_LAB_BASE)),)
source-lab: nith-host $(USER_BIN)/ninit
	$(PYTHON) tools/make_source_lab.py --base "$(SOURCE_LAB_BASE)" --builder "$(SOURCE_BUILDER)" \
	    --ninit "$(USER_BIN)/ninit" --output "$(SOURCE_LAB)"
else
source-lab: source-image-client nith-host nit-build-cache $(USER_BIN)/ninit $(SOURCE_ARM_PROGRAMS)/nit $(SOURCE_VARIANT_ARM_SESSION)/nixith $(SOURCE_VARIANT_ENGINE) $(SOURCE_LAB_HOST)/nixith $(SOURCE_LAB_ARM)/nixith
	$(PYTHON) tools/make_source_lab.py $(VARIANT_HOST) --component "$(SOURCE_COMPONENT_PACKAGE)" $(SOURCE_COMPONENT_VM) \
	    --also-arm $(TRANSFER_ARM) --arm-session "$(SOURCE_VARIANT_ARM_SESSION)" --arm-package "$(SOURCE_ARM_PACKAGE)" \
	    --arm-component "$(SOURCE_ARM_COMPONENT_PACKAGE)" --host-client "$(SOURCE_LAB_HOST)/nixith" \
	    --arm-client "$(SOURCE_LAB_ARM)" --builder "$(SOURCE_BUILDER)" --output "$(SOURCE_LAB)"
endif


.PHONY: source-lab-kit
source-lab-kit:
	$(PYTHON) tools/source_lab_release.py "$(SOURCE_LAB)" "$(SOURCE_LAB_KIT)"

check-source-lab-inputs:
	$(PYTHON) tests/source_console_inputs.py
	$(PYTHON) tests/source_try_inputs.py
	$(PYTHON) tests/source_build_only_inputs.py

.PHONY: check-source-fill-cache
check-source-fill-cache:
	@test -n "$(SOURCE_BUILDER_RESULTS)" || { echo 'Set SOURCE_BUILDER_RESULTS to the verified Source Kit results' >&2; exit 2; }
	$(PYTHON) tests/source_fill_cache.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)"
	$(PYTHON) tests/vm_source_fill_cache.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_fill_cache.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --arm --tcg

.PHONY: check-source-build-only
check-source-build-only:
	@test -n "$(SOURCE_BUILDER_RESULTS)" || { echo 'Set SOURCE_BUILDER_RESULTS to the verified Source Kit results' >&2; exit 2; }
	$(PYTHON) tests/vm_source_build_only.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --offline
	$(PYTHON) tests/vm_source_build_only.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --arm --offline
	$(PYTHON) tests/vm_source_build_only.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_build_only.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --arm --tcg

.PHONY: check-source-choose check-source-choose-vm
check-source-choose-vm:
	@test -n "$(SOURCE_BUILDER_RESULTS)" || { echo 'Set SOURCE_BUILDER_RESULTS to the verified Source Kit results' >&2; exit 2; }
	$(PYTHON) tests/vm_source_cache.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --choose $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_cache.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --choose --arm --tcg

check-source-choose:
	$(PYTHON) tests/source_choose_view.py
	$(PYTHON) tests/source_choose_inputs.py "$(SOURCE_LAB)"
	$(PYTHON) tests/source_choose_pty.py "$(SOURCE_LAB)"

check-source-cache:
	@test -n "$(SOURCE_BUILDER_RESULTS)" || { echo 'Set SOURCE_BUILDER_RESULTS to the verified Source Kit results' >&2; exit 2; }
	$(PYTHON) tests/source_cache_cases.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)"
	$(PYTHON) tests/source_cache_publication.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)"
	$(PYTHON) tests/vm_source_cache_shared.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	$(PYTHON) tests/vm_source_cache.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_cache.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --arm

check-source-try: check-source-lab-inputs
	@test -n "$(SOURCE_BUILDER_RESULTS)" || { echo 'Set SOURCE_BUILDER_RESULTS to the verified Source Kit results' >&2; exit 2; }
	$(PYTHON) tests/source_try_cases.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	$(PYTHON) tests/vm_source_try.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_source_try.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --arm
	$(PYTHON) tests/vm_source_try.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --case array --project \
	    --reuse-from "$(SOURCE_BUILDER_RESULTS)/x86_64-linux/header" $(if $(filter 1,$(SOURCE_TCG)),--tcg)
	$(PYTHON) tests/vm_source_try.py "$(SOURCE_LAB)" "$(SOURCE_BUILDER_RESULTS)" --case header --ephemeral \
	    --reuse-from "$(SOURCE_BUILDER_RESULTS)/x86_64-linux/header" $(if $(filter 1,$(SOURCE_TCG)),--tcg)

check-source-lab: check-source-lab-inputs
	$(PYTHON) tests/vm_source_console.py "$(SOURCE_LAB)" $(if $(filter 1,$(SOURCE_TCG)),--tcg)

check-source-variant-power-cut: source-image-client nith-host $(USER_BIN)/ninit $(SOURCE_SESSION)/nith $(SOURCE_SESSION)/nixith $(SOURCE_VARIANT_ENGINE)
	$(PYTHON) tests/mixed_disk_inputs.py
	$(PYTHON) tests/vm_mixed_reboot.py $(VARIANT_HOST) --kit "$(KERN_KIT)" --ninit "$(USER_BIN)/ninit" \
	    --power-cut $(if $(filter 1,$(SOURCE_TCG)),--tcg)

source-options-demo: source-client nith-host
	@build/nith-host source-options "$(SOURCE_OPTIONS)" | "$(SOURCE_NIT)" source-plan --nith-stdin \
	    --index "$(SOURCE_DEMO_DIR)/index.tsv" --index-key "$(SOURCE_DEMO_DIR)/index.pub" \
	    --index-signature "$(SOURCE_DEMO_DIR)/index.sig" --recipe "$(SOURCE_DEMO_DIR)/recipe.tsv" \
	    --recipe-key "$(SOURCE_DEMO_DIR)/recipe.pub" --recipe-signature "$(SOURCE_DEMO_DIR)/recipe.sig" \
	    --inputs "$(SOURCE_DEMO_DIR)/inputs"

check-source-options: source-client nith-host
	$(PYTHON) tests/source_options.py --nith build/nith-host --nit "$(SOURCE_NIT)" \
	    --fixture "$(SOURCE_DEMO_DIR)" --engine "$(ENGINE)" \
	    $(if $(SOURCE_OPTIONS_NAR),--nar "$(SOURCE_OPTIONS_NAR)") \
	    $(if $(SOURCE_OPTIONS_ARM_NAR),--arm-nar "$(SOURCE_OPTIONS_ARM_NAR)")

source-plan-demo: source-client
	$(PYTHON) tests/vm_source_build.py --nit "$(SOURCE_NIT)" --plan

check-source-build: source-client nith-host $(USER_BIN)/ninit
	$(PYTHON) tests/source_inputs.py --nit "$(SOURCE_NIT)"
	$(PYTHON) tests/vm_source_build.py $(SOURCE_ARGS)

source-package: source-client nith-host $(USER_BIN)/ninit
	$(PYTHON) tests/vm_source_build.py $(SOURCE_ARGS) --export "$(SOURCE_PACKAGE)"

.PHONY: doas-rs check-uutils-extra check-uutils-files check-doas-reboot check-doas-luks check-doas-action check-console-pam check-console-sudo check-console-session access-offline-client check-doas-pam check-access-inspect check-arm64-access bench-workstation-uutils bench-workstation-sha256 workstation-access-kit check-access check-access-pam access-plan access-demo prove-access workstation-access check-workstation-access

doas-rs: $(ACCESS_CLIENT)

$(ACCESS_LIB): $(NINIT_TREE)/src/access.rs
	mkdir -p build
	$(CONSOLE_RUST) --crate-name nith_access --crate-type rlib "$<" -o "$@"

# The inspector and the manual installation shell share Rune. Keep the PAM fixtures on
# the standalone access schema above, without a project loader or parser.
$(ACCESS_LANG): $(NINIT_TREE)/src/language.rs $(wildcard $(NINIT_TREE)/src/*.rs) $(addprefix $(NINIT_TREE)/ninit/,credentials.rs endpoint.rs isolation.rs restart.rs) Makefile
	mkdir -p build
	$(CONSOLE_RUST) --crate-name nith_lang --crate-type rlib \
	  --remap-path-prefix "$(NINIT_TREE)=/src/nith" "$<" -o "$@"

$(ACCESS_CLIENT): $(ACCESS_SOURCES) $(ACCESS_LANG) | $(ACCESS_LIB)
	$(CONSOLE_RUST) --crate-name doas_rs --extern nith_lang=$(ACCESS_LANG) access/main.rs -o "$@"

build/doas-rs-system-tests: access/audit_changes_tests.rs
build/doas-rs-system build/doas-rs-system-tests: $(ACCESS_SOURCES) access/audit.rs access/audit_self.rs access/audit_changes.rs access/audit_compare.rs access/audit_transport.rs $(ACCESS_LANG) configs/console/next-personal.nith
	$(CONSOLE_RUST) --cfg access_system_audit $(if $(filter %-tests,$@),--test) --crate-name doas_rs --extern nith_lang=$(ACCESS_LANG) access/main.rs -o "$@"

.PHONY: check-access-system-audit
check-access-system-audit: build/doas-rs-system-tests build/doas-rs-system $(ACCESS_ENGINE)
	ACCESS_RATTLE="$(ACCESS_ENGINE)" build/doas-rs-system-tests

build/access-review-guest build/access-review-tests: $(ACCESS_SOURCES) access/review.rs access/audit.rs access/audit_compare.rs access/audit_transport.rs $(ACCESS_LANG) configs/console/next-tools.nith configs/console/next-personal.nith
	$(CONSOLE_RUST) --cfg access_review_guest $(if $(filter %-tests,$@),--test) --crate-name doas_rs --extern nith_lang=$(ACCESS_LANG) access/main.rs -o "$@"

build/access-rattle: access/rattle/build.sh access/rattle/toolchain.sh access/rattle/main.rt access/rattle/policy.rt
	bash access/rattle/build.sh "$@"

build/libnx_policy.so: access/rattle/library.sh access/rattle/toolchain.sh access/rattle/paired.rt access/rattle/policy.rt
	bash access/rattle/library.sh "$@"

build/access-paired-tests: tests/access/paired_check.rs tests/access/paired.rs tests/access/unit_snapshot.rs access/policy.rs $(ACCESS_LIB) build/libnx_policy.so
	$(CONSOLE_RUST) --cfg access_paired --test --extern nith_access=$(ACCESS_LIB) \
	    -L native="$(CURDIR)/build" -C "link-arg=-Wl,-rpath,$(CURDIR)/build" "$<" -o "$@"

.PHONY: check-access-paired
check-access-paired: build/access-paired-tests $(ACCESS_ENGINE)
	ACCESS_RATTLE="$(ACCESS_ENGINE)" build/access-paired-tests

prove-access:
	bash access/rattle/prove.sh

access-offline-client:
	cargo build --manifest-path "$(NIT_TREE)/Cargo.toml" --locked --offline --release --no-default-features --features offline-profile --target-dir "$(ACCESS_OFFLINE)"

.PHONY: workstation-plan workstation-system workstation-system-kit check-workstation-system
.PHONY: check-workstation-system-vm check-workstation-system-iwc check-installed-client check-workstation-system-region
check-workstation-system-region:
	NIXITH_DEFAULT_CONSOLE=1 $(PYTHON) tests/vm_installer_region.py $(SYSTEM_VM_ARGS)

check-installed-client:
	mkdir -p build
	$(CONSOLE_RUST) --crate-name nixith --cfg user_profile --cfg installed --test system/main.rs -o build/nixith-installed-tests
	build/nixith-installed-tests

workstation-plan: nith-host $(USER_BIN)/ninit $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	@$(PYTHON) tools/workstation_system.py "$(WORKSTATION_SYSTEM)" --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)"

workstation-system workstation-system-r18 workstation-system-r19 workstation-system-r20 workstation-system-r21: access-offline-client installer-tools build/workstation-net build/workstation-iwc build/workstation-setup $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	mkdir -p "$(dir $(SYSTEM_ISO))"
	$(PYTHON) tools/make_workstation.py "$(SYSTEM_ISO)" $(WORKSTATION_SHELL_ARG) --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" \
	    --system-profile "$(WORKSTATION_SYSTEM)" --kernshuffle "$(KERN_KIT)" --access-engine "$(ACCESS_ENGINE)" \
	    --access-nit "$(ACCESS_OFFLINE)/release/nit" $(SYSTEM_AUDIT) $(FIRST_ARG)

.PHONY: workstation-login-lab check-workstation-login-media check-workstation-login-lab
# Separate, non-publishable fixtures. Never make these prerequisites of a release.
workstation-login-lab: access-offline-client installer-tools build/workstation-net build/workstation-iwc build/workstation-setup $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	mkdir -m 700 "$(LOGIN_LAB)"
	$(PYTHON) tests/workstation_login.py compile "$(LOGIN_LAB)/tools"
	@set -e; for variant in normal deny; do \
	    $(PYTHON) tests/workstation_login.py "$$variant" "$(LOGIN_LAB)/tools" "$(LOGIN_LAB)/$$variant" \
	        --workstation --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" \
	        --system-profile configs/console/next-network.nith --kernshuffle "$(KERN_KIT)" \
	        --access-engine "$(ACCESS_ENGINE)" --access-audit --access-nit "$(ACCESS_OFFLINE)/release/nit"; \
	done

check-workstation-login-media:
	@set -e; for variant in normal deny; do \
	    $(PYTHON) tests/workstation_login_image.py "$(LOGIN_LAB)/$$variant" --variant "$$variant" \
	        --tools "$(LOGIN_LAB)/tools" --ninit "$(USER_BIN)/ninit"; \
	done

check-workstation-login-lab: check-workstation-login-media
	@set -e; for scenario in normal rename deny; do \
	    variant=normal; if test "$$scenario" = deny; then variant=deny; fi; \
	    NIXITH_SYSTEM_R10=1 NIXITH_SYSTEM_TOOLS=1 NIXITH_LOGIN_CASE="$$scenario" \
	        $(PYTHON) tests/vm_workstation_login.py "$(LOGIN_LAB)/$$variant" --firmware "$(USER_UEFI)" \
	        $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)") $(if $(filter 1,$(SYSTEM_TCG)),--tcg); \
	done

.PHONY: workstation-verify-lab check-workstation-verify-media check-workstation-verify-lab check-verify-wire
# Only a verification result crosses this socket. Compare the whole fixture
# against an already published System r14 before booting any test guest.
VERIFY_VARIANTS = normal deny account-change policy-change
workstation-verify-lab: access-offline-client installer-tools build/workstation-net build/workstation-iwc build/workstation-setup $(ACCESS_CLIENT) $(ACCESS_ENGINE) $(ACCESS_LIB) $(ACCESS_LANG) build/libnx_policy.so
	mkdir -m 700 "$(VERIFY_LAB)"
	$(PYTHON) tests/workstation_verify.py simulator "$(VERIFY_LAB)/doas-rs-system"
	$(PYTHON) tests/workstation_verify.py profile "$(VERIFY_LAB)/console-nixith"
	$(PYTHON) tests/workstation_verify.py compile "$(VERIFY_LAB)/tools"
	@set -e; for variant in $(VERIFY_VARIANTS); do \
	    $(PYTHON) tests/workstation_verify.py "$$variant" "$(VERIFY_LAB)/tools" "$(VERIFY_LAB)/$$variant" \
	        --workstation --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" \
	        --system-profile configs/console/next-r13.nith --kernshuffle "$(KERN_KIT)" \
	        --access-engine "$(ACCESS_ENGINE)" --access-audit --access-nit "$(ACCESS_OFFLINE)/release/nit"; \
	done

check-workstation-verify-media:
	@set -e; for variant in $(VERIFY_VARIANTS); do \
	    $(PYTHON) tests/workstation_verify_image.py "$(VERIFY_LAB)/$$variant" --variant "$$variant" \
	        --tools "$(VERIFY_LAB)/tools" --reference "$(SYSTEM_R14_ISO)" \
	        --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)"; \
	done

check-verify-wire: $(ACCESS_LIB)
	$(CONSOLE_RUST) $(RUSTFLAGS) --cfg workstation --test --extern nith_access=$(ACCESS_LIB) tests/login/wire_tests.rs -o build/verify-wire-tests
	build/verify-wire-tests

check-workstation-verify-lab: check-workstation-verify-media check-verify-wire
	@set -e; for scenario in $(VERIFY_VARIANTS) rename terminal; do \
	    case $$scenario in rename|terminal) variant=normal;; *) variant=$$scenario;; esac; \
	    NIXITH_SYSTEM_R14=1 NIXITH_SYSTEM_R13=1 NIXITH_SYSTEM_R12=1 NIXITH_SYSTEM_R11=1 \
	    NIXITH_SYSTEM_R10=1 NIXITH_SYSTEM_TOOLS=1 NIXITH_EXPECT_ACCESS=1 NIXITH_EXPECT_SELF=1 \
	    NIXITH_EXPECT_R3=1 NIXITH_EXPECT_R4=1 NIXITH_EXPECT_R5=1 NIXITH_VERIFY_CASE="$$scenario" \
	        $(PYTHON) tests/vm_workstation_verify.py "$(VERIFY_LAB)/$$variant" --firmware "$(USER_UEFI)" \
	        $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)") $(if $(filter 1,$(SYSTEM_TCG)),--tcg); \
	done

PAIR_TEST_R16 = workstation-pair-lab check-workstation-pair-media check-workstation-pair-lab
PAIR_TEST_R21 = workstation-pair-brush-lab check-workstation-pair-brush-media check-workstation-pair-brush-lab
.PHONY: $(PAIR_TEST_R16) $(PAIR_TEST_R21)
$(PAIR_TEST_R16): private PAIR_OUTPUT = $(PAIR_LAB)
$(PAIR_TEST_R16): private PAIR_STOCK = $(SYSTEM_R16_ISO)
$(PAIR_TEST_R16): private PAIR_PROJECT = configs/console/next-r13.nith
$(PAIR_TEST_R16): private PAIR_BRUSH = 0
$(PAIR_TEST_R16): private PAIR_OPTION =
$(PAIR_TEST_R21): private PAIR_OUTPUT = $(PAIR_BRUSH_LAB)
$(PAIR_TEST_R21): private PAIR_STOCK = $(SYSTEM_R21_ISO)
$(PAIR_TEST_R21): private PAIR_PROJECT = configs/console/next-r19.nith
$(PAIR_TEST_R21): private PAIR_BRUSH = 1
$(PAIR_TEST_R21): private PAIR_OPTION = --brush
workstation-pair-brush-lab: build/console-nixith-brush check-brush-inputs
# Separate test identity and no action implementation, even after verification.
workstation-pair-lab workstation-pair-brush-lab: access-offline-client installer-tools build/workstation-net build/workstation-iwc build/workstation-setup $(ACCESS_CLIENT) build/doas-rs-system $(ACCESS_ENGINE) $(ACCESS_LIB) $(ACCESS_LANG) build/libnx_policy.so
	mkdir -m 700 "$(PAIR_OUTPUT)"
	$(PYTHON) tests/workstation_pair.py $(PAIR_OPTION) compile "$(PAIR_OUTPUT)/tools"
	@set -e; for variant in $(PAIR_VARIANTS); do \
	    $(PYTHON) tests/workstation_pair.py $(PAIR_OPTION) "$$variant" "$(PAIR_OUTPUT)/tools" "$(PAIR_OUTPUT)/$$variant" \
	        --workstation --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" \
	        --system-profile "$(PAIR_PROJECT)" --kernshuffle "$(KERN_KIT)" \
	        --access-engine "$(ACCESS_ENGINE)" --access-audit --access-nit "$(ACCESS_OFFLINE)/release/nit"; \
	done

check-workstation-pair-media check-workstation-pair-brush-media:
	@set -e; for variant in $(PAIR_VARIANTS); do \
	    $(PYTHON) tests/workstation_pair_image.py $(PAIR_OPTION) "$(PAIR_OUTPUT)/$$variant" --variant "$$variant" \
	        --login-tools "$(PAIR_OUTPUT)/tools/login" --verify-tools "$(PAIR_OUTPUT)/tools/verify" \
	        --stock "$(PAIR_STOCK)" --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)"; \
	done

check-workstation-pair-lab: check-workstation-pair-media
.PHONY: check-workstation-pair-shell
check-workstation-pair-shell:
	mkdir -p build
	$(CONSOLE_RUST) --test --cfg nx_pair_test tests/login/passwd.rs -o build/pair-sh-test
	build/pair-sh-test
	$(CONSOLE_RUST) --test --cfg nx_pair_test --cfg brush_shell tests/login/passwd.rs -o build/pair-brush-test
	build/pair-brush-test
	$(PYTHON) tests/workstation_brush_inputs.py

check-workstation-pair-brush-lab: check-workstation-pair-brush-media check-workstation-pair-shell
check-workstation-pair-lab check-workstation-pair-brush-lab:
	@set -e; for scenario in $(PAIR_VARIANTS) safe; do \
	    case $$scenario in safe) variant=normal;; *) variant=$$scenario;; esac; \
	    NIXITH_PAIR_BRUSH=$(PAIR_BRUSH) NIXITH_PAIR_CASE="$$scenario" $(PYTHON) tests/vm_workstation_pair.py "$(PAIR_OUTPUT)/$$variant" \
	        --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)") \
	        $(if $(filter 1,$(SYSTEM_TCG)),--tcg); \
	done

.PHONY: fastfetch-inputs check-fastfetch-inputs
.PHONY: brush-inputs check-brush-inputs check-workstation-brush
.PHONY: workstation-system-r18 workstation-system-r18-kit check-workstation-system-r18

# Fetch explicitly. No network access is needed to assemble a Workstation.
fastfetch-inputs:
	$(PYTHON) tools/workstation_fastfetch.py --fetch

check-fastfetch-inputs:
	$(PYTHON) tools/workstation_fastfetch.py --check

brush-inputs:
	$(PYTHON) tools/workstation_brush.py --fetch

check-brush-inputs:
	$(PYTHON) tools/workstation_brush.py --check

build/workstation-setup-brush: $(SETUP_SOURCES)
	mkdir -p build
	$(CONSOLE_RUST) $(RUSTFLAGS) --cfg workstation --cfg brush_shell console_install/main.rs -o "$@"

build/console-nixith-brush: $(INSTALLED_SOURCES)
	mkdir -p build
	$(CONSOLE_RUST) --cfg user_profile --cfg installed --cfg brush_shell --crate-name nixith system/main.rs -o "$@"

# Explicit older editions retain the exact shell used by their reviewed media.
ASH_EDITIONS = tools r3 r4 r5 r6 r7 r8 r9 r10 r11 r12 r13 r14 r15 r16 r17
$(addprefix workstation-system-,$(ASH_EDITIONS)) $(addprefix check-workstation-system-,$(ASH_EDITIONS)): WORKSTATION_SHELL = busybox
check-workstation-r17-migration check-workstation-tools-migration check-workstation-doctor check-workstation-changes \
check-workstation-compare check-workstation-catalog-rebuild check-workstation-ipv4-rebuild check-workstation-draft-rebuild \
check-workstation-personal-rebuild check-workstation-subset-rebuild check-workstation-shell-rebuild: WORKSTATION_SHELL = busybox

.PHONY: workstation-system-r21 workstation-system-r21-kit check-workstation-system-r21 check-workstation-r21-image
workstation-system-r21 workstation-system-r21-kit check-workstation-system-r21 check-workstation-r21-image: SYSTEM_ISO = $(SYSTEM_R21_ISO)
workstation-system-r21 check-workstation-system-r21 check-workstation-r21-image: WORKSTATION_SYSTEM = configs/console/next-r19.nith
workstation-system-r21 check-workstation-system-r21 check-workstation-r21-image: SYSTEM_AUDIT = --access-audit
workstation-system-r21-kit: SYSTEM_KIT = $(SYSTEM_R21_KIT)
check-workstation-system-r21: export NIXITH_SYSTEM_R21 = 1
check-workstation-system-r21: export NIXITH_SYSTEM_R20 = 1
check-workstation-system-r21: check-workstation-r21-image check-access-system-audit check-workstation-request-faults
	$(PYTHON) tests/workstation_brush_inputs.py
	$(PYTHON) tests/vm_workstation_login_shell.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_compare.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_request.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r20 workstation-system-r20-kit check-workstation-system-r20 check-workstation-r20-image check-workstation-inventory
workstation-system-r20 workstation-system-r20-kit check-workstation-system-r20 check-workstation-r20-image check-workstation-inventory: SYSTEM_ISO = $(SYSTEM_R20_ISO)
workstation-system-r20 check-workstation-system-r20 check-workstation-r20-image: WORKSTATION_SYSTEM = configs/console/next-r19.nith
workstation-system-r20 check-workstation-system-r20 check-workstation-r20-image: SYSTEM_AUDIT = --access-audit
workstation-system-r20-kit: SYSTEM_KIT = $(SYSTEM_R20_KIT)
check-workstation-inventory:
	$(PYTHON) tests/vm_workstation_inventory.py $(SYSTEM_VM_ARGS)
check-workstation-system-r20: export NIXITH_SYSTEM_R20 = 1
check-workstation-system-r20: check-workstation-r20-image check-installer-tour check-workstation-inventory
	$(PYTHON) tests/workstation_brush_inputs.py
	$(PYTHON) tests/vm_workstation_login_shell.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_storage.py $(SYSTEM_VM_ARGS) --bus sata
	$(PYTHON) tests/vm_workstation_storage.py $(SYSTEM_VM_ARGS) --bus nvme

.PHONY: workstation-system-r19 workstation-system-r19-kit check-workstation-system-r19 check-workstation-r19-image
workstation-system-r19 workstation-system-r19-kit check-workstation-system-r19 check-workstation-r19-image: SYSTEM_ISO = $(SYSTEM_R19_ISO)
workstation-system-r19 check-workstation-system-r19 check-workstation-r19-image: WORKSTATION_SYSTEM = configs/console/next-r19.nith
workstation-system-r19 check-workstation-system-r19 check-workstation-r19-image: SYSTEM_AUDIT = --access-audit
workstation-system-r19-kit: SYSTEM_KIT = $(SYSTEM_R19_KIT)
NITH_SHELL_CHECKS = check-workstation-system-r19 check-workstation-r19-image check-workstation-system-r20 check-workstation-r20-image check-workstation-system-r21 check-workstation-r21-image
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R19 = 1
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R18 = 1
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R17 = 1
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R16 = 1
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R15 = 1
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R14 = 1
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R13 = 1
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R12 = 1
$(NITH_SHELL_CHECKS): export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r19: check-workstation-r19-image check-access-system-audit
	$(PYTHON) tests/workstation_brush_inputs.py
	$(PYTHON) tests/vm_workstation_login_shell.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_brush.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_brush_foot.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_compare.py $(SYSTEM_VM_ARGS)

workstation-system-r18 workstation-system-r18-kit check-workstation-system-r18 check-workstation-brush: SYSTEM_ISO = $(SYSTEM_R18_ISO)
workstation-system-r18 check-workstation-system-r18 check-workstation-brush: WORKSTATION_SYSTEM = configs/console/next-r17.nith
workstation-system-r18 check-workstation-system-r18 check-workstation-brush: SYSTEM_AUDIT = --access-audit
workstation-system-r18 check-workstation-system-r18 check-workstation-brush: WORKSTATION_SHELL = brush
workstation-system-r18-kit: SYSTEM_KIT = $(SYSTEM_R18_KIT)
.PHONY: check-workstation-r18-image check-workstation-r18-guests

check-workstation-system-r18 check-workstation-brush: export NIXITH_SYSTEM_R18 = 1
check-workstation-system-r18 check-workstation-brush: export NIXITH_SYSTEM_R17 = 1
check-workstation-system-r18 check-workstation-brush: export NIXITH_SYSTEM_R16 = 1
check-workstation-system-r18 check-workstation-brush: export NIXITH_SYSTEM_R15 = 1
check-workstation-system-r18 check-workstation-brush: export NIXITH_SYSTEM_R14 = 1
check-workstation-system-r18 check-workstation-brush: export NIXITH_SYSTEM_R13 = 1
check-workstation-system-r18 check-workstation-brush: export NIXITH_SYSTEM_R12 = 1
check-workstation-system-r18 check-workstation-brush: export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r18: export NIXITH_EXPECT_R5 = 1
check-workstation-brush: check-workstation-r18-image
	$(PYTHON) tests/workstation_brush_inputs.py
	$(PYTHON) tests/vm_workstation_brush.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_brush_foot.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_doctor.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_doctor_safe.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_luks.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_saved.py $(SYSTEM_VM_ARGS)
check-workstation-system-r18: check-workstation-brush check-workstation-r18-guests

.PHONY: check-workstation-storage
check-workstation-storage: SYSTEM_ISO = $(SYSTEM_R18_ISO)
check-workstation-storage:
	$(PYTHON) tests/vm_workstation_storage.py $(SYSTEM_VM_ARGS) --bus sata
	$(PYTHON) tests/vm_workstation_storage.py $(SYSTEM_VM_ARGS) --bus nvme

.PHONY: workstation-system-r17 workstation-system-r17-kit workstation-system-r17-projects
.PHONY: check-workstation-system-r17 check-workstation-r17-migration check-workstation-r17-six check-workstation-r17-shuffle
R17_CHECKS = check-workstation-system-r17 check-workstation-r17-migration
workstation-system-r17 workstation-system-r17-kit $(R17_CHECKS): SYSTEM_ISO = $(SYSTEM_R17_ISO)
workstation-system-r17 $(R17_CHECKS): WORKSTATION_SYSTEM = configs/console/next-r17.nith
workstation-system-r17 $(R17_CHECKS): SYSTEM_AUDIT = --access-audit
workstation-system-r17: workstation-system
workstation-system-r17-kit: SYSTEM_KIT = $(SYSTEM_R17_KIT)
workstation-system-r17-kit: workstation-system-kit
workstation-system-r17-projects: nith-host $(USER_BIN)/ninit $(ACCESS_ENGINE)
	$(PYTHON) tools/workstation_examples.py "$(SYSTEM_R17_PROJECTS)" --r17 $(ACCESS_INSPECT_ARGS)

$(R17_CHECKS): export NIXITH_SYSTEM_R17 = 1
$(R17_CHECKS): export NIXITH_SYSTEM_R16 = 1
$(R17_CHECKS): export NIXITH_SYSTEM_R15 = 1
$(R17_CHECKS): export NIXITH_SYSTEM_R14 = 1
$(R17_CHECKS): export NIXITH_SYSTEM_R13 = 1
$(R17_CHECKS): export NIXITH_SYSTEM_R12 = 1
$(R17_CHECKS): export NIXITH_SYSTEM_R10 = 1
check-workstation-r17-shuffle: SYSTEM_ISO = $(SYSTEM_R17_ISO)
check-workstation-r17-shuffle:
	NIXITH_SYSTEM_R13=1 NIXITH_SYSTEM_R17=1 $(PYTHON) tests/vm_workstation_kernshuffle.py $(SYSTEM_VM_ARGS) --next-kernel "$(KERN_NEXT)"

check-workstation-r17-six: export NIXITH_SYSTEM_R17 = 1
check-workstation-r17-six: export NIXITH_SYSTEM_R16 = 1
check-workstation-r17-six: export NIXITH_SYSTEM_R15 = 1
check-workstation-r17-six: access-offline-client installer-tools build/workstation-net build/workstation-iwc build/workstation-setup $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	mkdir -m 700 "$(SYSTEM_R17_SIX)"
	$(PYTHON) tools/workstation_examples.py "$(SYSTEM_R17_SIX)/examples.zip" --r17 $(ACCESS_INSPECT_ARGS)
	$(PYTHON) -m zipfile -e "$(SYSTEM_R17_SIX)/examples.zip" "$(SYSTEM_R17_SIX)"
	$(PYTHON) tools/make_workstation.py "$(SYSTEM_R17_SIX)/kit" --shell busybox --ninit "$(USER_BIN)/ninit" \
	    --profile "$(TERMINAL_DEMO)" --system-profile "$(SYSTEM_R17_SIX)/system-r17-projects/new-tools/next.nith" \
	    --kernshuffle "$(KERN_KIT)" --access-engine "$(ACCESS_ENGINE)" --access-nit "$(ACCESS_OFFLINE)/release/nit" --access-audit
	$(PYTHON) tests/workstation_access_image.py "$(SYSTEM_R17_SIX)/kit" --nit "$(ACCESS_OFFLINE)/release/nit" \
	    --ninit "$(USER_BIN)/ninit" --system-profile "$(SYSTEM_R17_SIX)/system-r17-projects/new-tools/next.nith" \
	    --engine "$(ACCESS_ENGINE)" --access-audit
	$(PYTHON) tests/vm_workstation_six.py "$(SYSTEM_R17_SIX)/kit" --firmware "$(USER_UEFI)" \
	    $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)") $(if $(filter 1,$(SYSTEM_TCG)),--tcg)

check-workstation-r17-migration: SYSTEM_MIGRATE_TEST = $(SYSTEM_R17_MIGRATE)
check-workstation-system-r17: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r17: check-workstation-tools-guests check-workstation-r17-migration
	$(PYTHON) tests/vm_workstation_doctor.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_doctor_safe.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_luks.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker_foot.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r16 workstation-system-r16-kit check-workstation-system-r16 check-workstation-doctor
workstation-system-r16 workstation-system-r16-kit check-workstation-system-r16 check-workstation-doctor: SYSTEM_ISO = $(SYSTEM_R16_ISO)
workstation-system-r16 check-workstation-system-r16 check-workstation-doctor: WORKSTATION_SYSTEM = configs/console/next-r13.nith
workstation-system-r16 check-workstation-system-r16 check-workstation-doctor: SYSTEM_AUDIT = --access-audit
workstation-system-r16: workstation-system
workstation-system-r16-kit: SYSTEM_KIT = $(SYSTEM_R16_KIT)
workstation-system-r16-kit: workstation-system-kit

check-workstation-system-r16 check-workstation-doctor: export NIXITH_SYSTEM_R16 = 1
check-workstation-system-r16 check-workstation-doctor: export NIXITH_SYSTEM_R15 = 1
check-workstation-system-r16 check-workstation-doctor: export NIXITH_SYSTEM_R14 = 1
check-workstation-system-r16 check-workstation-doctor: export NIXITH_SYSTEM_R13 = 1
check-workstation-system-r16 check-workstation-doctor: export NIXITH_SYSTEM_R12 = 1
check-workstation-system-r16 check-workstation-doctor: export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r16: export NIXITH_EXPECT_R5 = 1
check-workstation-doctor: check-workstation-system
	$(PYTHON) tests/vm_workstation_doctor.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_doctor_safe.py $(SYSTEM_VM_ARGS)
check-workstation-system-r16: check-workstation-tools-guests check-workstation-doctor
	$(PYTHON) tests/vm_workstation_compare.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_luks.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker_foot.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r15 workstation-system-r15-kit check-workstation-system-r15 check-workstation-changes
workstation-system-r15 workstation-system-r15-kit check-workstation-system-r15 check-workstation-changes: SYSTEM_ISO = $(SYSTEM_R15_ISO)
workstation-system-r15 check-workstation-system-r15 check-workstation-changes: WORKSTATION_SYSTEM = configs/console/next-r13.nith
workstation-system-r15 check-workstation-system-r15 check-workstation-changes: SYSTEM_AUDIT = --access-audit
workstation-system-r15: workstation-system
workstation-system-r15-kit: SYSTEM_KIT = $(SYSTEM_R15_KIT)
workstation-system-r15-kit: workstation-system-kit

check-workstation-system-r15 check-workstation-changes: export NIXITH_SYSTEM_R15 = 1
check-workstation-system-r15 check-workstation-changes: export NIXITH_SYSTEM_R14 = 1
check-workstation-system-r15 check-workstation-changes: export NIXITH_SYSTEM_R13 = 1
check-workstation-system-r15 check-workstation-changes: export NIXITH_SYSTEM_R12 = 1
check-workstation-system-r15 check-workstation-changes: export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r15: export NIXITH_EXPECT_R5 = 1
check-workstation-changes: check-workstation-system
	$(PYTHON) tests/vm_workstation_compare.py $(SYSTEM_VM_ARGS)
check-workstation-system-r15: check-access-system-audit check-workstation-tools-guests check-workstation-changes check-workstation-audit-faults
	$(PYTHON) tests/vm_workstation_luks.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker_foot.py $(SYSTEM_VM_ARGS)

.PHONY: check-workstation-audit-faults check-workstation-request-faults
check-workstation-request-faults: AUDIT_VIEW = --request
check-workstation-request-faults check-workstation-audit-faults: nith-host $(ACCESS_CLIENT) build/doas-rs-system $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_workstation_audit.py $(AUDIT_VIEW) $(ACCESS_INSPECT_ARGS) \
	    --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(SYSTEM_TCG)),--tcg)

.PHONY: workstation-system-r14 workstation-system-r14-kit check-workstation-system-r14 check-workstation-compare
workstation-system-r14 workstation-system-r14-kit check-workstation-system-r14 check-workstation-compare: SYSTEM_ISO = $(SYSTEM_R14_ISO)
workstation-system-r14 check-workstation-system-r14 check-workstation-compare: WORKSTATION_SYSTEM = configs/console/next-r13.nith
workstation-system-r14 check-workstation-system-r14 check-workstation-compare: SYSTEM_AUDIT = --access-audit
workstation-system-r14: workstation-system
workstation-system-r14-kit: SYSTEM_KIT = $(SYSTEM_R14_KIT)
workstation-system-r14-kit: workstation-system-kit

check-workstation-system-r14 check-workstation-compare: export NIXITH_SYSTEM_R14 = 1
check-workstation-system-r14 check-workstation-compare: export NIXITH_SYSTEM_R13 = 1
check-workstation-system-r14 check-workstation-compare: export NIXITH_SYSTEM_R12 = 1
check-workstation-system-r14 check-workstation-compare: export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r14: export NIXITH_EXPECT_R5 = 1
check-workstation-compare: check-workstation-system
	$(PYTHON) tests/vm_workstation_compare.py $(SYSTEM_VM_ARGS)
check-workstation-system-r14: check-access-system-audit check-workstation-tools-guests check-workstation-compare
	$(PYTHON) tests/vm_workstation_luks.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker_foot.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r13 workstation-system-r13-kit workstation-system-r13-projects
.PHONY: check-workstation-system-r13 check-workstation-tools-migration check-workstation-r13-shuffle
workstation-system-r13 workstation-system-r13-kit check-workstation-system-r13 check-workstation-tools-migration: SYSTEM_ISO = $(SYSTEM_R13_ISO)
workstation-system-r13 check-workstation-system-r13 check-workstation-tools-migration: WORKSTATION_SYSTEM = configs/console/next-r13.nith
workstation-system-r13 check-workstation-system-r13 check-workstation-tools-migration: SYSTEM_AUDIT = --access-audit
workstation-system-r13: workstation-system
workstation-system-r13-kit: SYSTEM_KIT = $(SYSTEM_R13_KIT)
workstation-system-r13-kit: workstation-system-kit
workstation-system-r13-projects: nith-host $(USER_BIN)/ninit $(ACCESS_ENGINE)
	$(PYTHON) tools/workstation_examples.py "$(SYSTEM_R13_PROJECTS)" --tools $(ACCESS_INSPECT_ARGS)

check-workstation-system-r13 check-workstation-tools-migration: export NIXITH_SYSTEM_R13 = 1
check-workstation-system-r13 check-workstation-tools-migration: export NIXITH_SYSTEM_R12 = 1
check-workstation-system-r13 check-workstation-tools-migration: export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r13: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r13: check-access-system-audit check-workstation-tools-guests check-workstation-tools-migration
	$(PYTHON) tests/vm_workstation_luks.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_personal.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker_foot.py $(SYSTEM_VM_ARGS)

check-workstation-r13-shuffle: SYSTEM_ISO = $(SYSTEM_R13_ISO)
check-workstation-r13-shuffle:
	NIXITH_SYSTEM_R13=1 $(PYTHON) tests/vm_workstation_kernshuffle.py $(SYSTEM_VM_ARGS) --next-kernel "$(KERN_NEXT)"

check-workstation-tools-migration check-workstation-r17-migration: export NIXITH_TEST_NINIT = $(USER_BIN)/ninit
check-workstation-tools-migration check-workstation-r17-migration: export NIXITH_TEST_ENGINE = $(ACCESS_ENGINE)
check-workstation-tools-migration check-workstation-r17-migration: check-workstation-system
	mkdir -m 700 "$(SYSTEM_MIGRATE_TEST)"
	$(PYTHON) tests/vm_workstation_migrate.py $(SYSTEM_VM_ARGS) --screens "$(SYSTEM_MIGRATE_TEST)/first"
	$(PYTHON) tools/make_workstation.py "$(SYSTEM_MIGRATE_TEST)/full" --shell busybox --ninit "$(USER_BIN)/ninit" \
	    --profile "$(TERMINAL_DEMO)" --system-profile "$(SYSTEM_MIGRATE_TEST)/first/project/next.nith" \
	    --kernshuffle "$(KERN_KIT)" --access-engine "$(ACCESS_ENGINE)" --access-nit "$(ACCESS_OFFLINE)/release/nit" --access-audit
	$(PYTHON) tests/workstation_access_image.py "$(SYSTEM_MIGRATE_TEST)/full" --nit "$(ACCESS_OFFLINE)/release/nit" \
	    --ninit "$(USER_BIN)/ninit" --system-profile "$(SYSTEM_MIGRATE_TEST)/first/project/next.nith" \
	    --engine "$(ACCESS_ENGINE)" --access-audit
	NIXITH_CATALOG=rebuilt $(PYTHON) tests/vm_workstation_catalog.py "$(SYSTEM_MIGRATE_TEST)/full" \
	    --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)") $(if $(filter 1,$(SYSTEM_TCG)),--tcg) \
	    --screens "$(SYSTEM_MIGRATE_TEST)/second"

.PHONY: workstation-system-r12 workstation-system-r12-kit workstation-system-r12-projects
.PHONY: check-workstation-system-r12 check-workstation-catalog-rebuild
workstation-system-r12 workstation-system-r12-kit check-workstation-system-r12 check-workstation-catalog-rebuild: SYSTEM_ISO = $(SYSTEM_R12_ISO)
workstation-system-r12 check-workstation-system-r12 check-workstation-catalog-rebuild: WORKSTATION_SYSTEM = configs/console/next-network.nith
workstation-system-r12 check-workstation-system-r12 check-workstation-catalog-rebuild: SYSTEM_AUDIT = --access-audit
workstation-system-r12: workstation-system
workstation-system-r12-kit: SYSTEM_KIT = $(SYSTEM_R12_KIT)
workstation-system-r12-kit: workstation-system-kit
workstation-system-r12-projects: nith-host $(USER_BIN)/ninit $(ACCESS_ENGINE)
	$(PYTHON) tools/workstation_examples.py "$(SYSTEM_R12_PROJECTS)" --catalog $(ACCESS_INSPECT_ARGS)

check-workstation-system-r12 check-workstation-catalog-rebuild: export NIXITH_SYSTEM_R12 = 1
check-workstation-system-r12 check-workstation-catalog-rebuild: export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r12: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r12: check-access-system-audit check-workstation-tools-guests check-workstation-catalog-rebuild
	$(PYTHON) tests/vm_workstation_personal.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_stage.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_draft.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker.py $(SYSTEM_VM_ARGS)
	NIXITH_PICKER_NEGATIVE=1 $(PYTHON) tests/vm_workstation_picker.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker_foot.py $(SYSTEM_VM_ARGS)

check-workstation-catalog-rebuild: export NIXITH_TEST_NINIT = $(USER_BIN)/ninit
check-workstation-catalog-rebuild: export NIXITH_TEST_ENGINE = $(ACCESS_ENGINE)
check-workstation-catalog-rebuild: check-workstation-system
	mkdir -m 700 "$(SYSTEM_CATALOG_TEST)"
	NIXITH_CATALOG=export $(PYTHON) tests/vm_workstation_catalog.py $(SYSTEM_VM_ARGS) --screens "$(SYSTEM_CATALOG_TEST)/first"
	$(PYTHON) tools/make_workstation.py "$(SYSTEM_CATALOG_TEST)/full" --shell busybox --ninit "$(USER_BIN)/ninit" \
	    --profile "$(TERMINAL_DEMO)" --system-profile "$(SYSTEM_CATALOG_TEST)/first/project/next.nith" \
	    --kernshuffle "$(KERN_KIT)" --access-engine "$(ACCESS_ENGINE)" --access-nit "$(ACCESS_OFFLINE)/release/nit" --access-audit
	$(PYTHON) tests/workstation_access_image.py "$(SYSTEM_CATALOG_TEST)/full" --nit "$(ACCESS_OFFLINE)/release/nit" \
	    --ninit "$(USER_BIN)/ninit" --system-profile "$(SYSTEM_CATALOG_TEST)/first/project/next.nith" \
	    --engine "$(ACCESS_ENGINE)" --access-audit
	NIXITH_CATALOG=rebuilt $(PYTHON) tests/vm_workstation_catalog.py "$(SYSTEM_CATALOG_TEST)/full" \
	    --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)") $(if $(filter 1,$(SYSTEM_TCG)),--tcg) \
	    --screens "$(SYSTEM_CATALOG_TEST)/second"

.PHONY: workstation-system-r11 workstation-system-r11-kit check-workstation-system-r11
workstation-system-r11 workstation-system-r11-kit check-workstation-system-r11: SYSTEM_ISO = $(SYSTEM_R11_ISO)
workstation-system-r11 workstation-system-r11-kit check-workstation-system-r11: WORKSTATION_SYSTEM = configs/console/next-network.nith
workstation-system-r11 check-workstation-system-r11: SYSTEM_AUDIT = --access-audit
workstation-system-r11: workstation-system
workstation-system-r11-kit: SYSTEM_KIT = $(SYSTEM_R11_KIT)
workstation-system-r11-kit: workstation-system-kit
check-workstation-system-r11: export NIXITH_SYSTEM_R11 = 1
check-workstation-system-r11: export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r11: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r11: check-access-system-audit check-workstation-system check-workstation-tools-guests
	$(PYTHON) tests/vm_workstation_personal.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_stage.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_draft.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker.py $(SYSTEM_VM_ARGS)
	NIXITH_PICKER_NEGATIVE=1 $(PYTHON) tests/vm_workstation_picker.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_picker_foot.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r10 workstation-system-r10-kit check-workstation-system-r10
workstation-system-r10 workstation-system-r10-kit check-workstation-system-r10: SYSTEM_ISO = $(SYSTEM_R10_ISO)
workstation-system-r10 workstation-system-r10-kit check-workstation-system-r10: WORKSTATION_SYSTEM = configs/console/next-network.nith
workstation-system-r10 check-workstation-system-r10: SYSTEM_AUDIT = --access-audit
workstation-system-r10: workstation-system
workstation-system-r10-kit: SYSTEM_KIT = $(SYSTEM_R10_KIT)
workstation-system-r10-kit: workstation-system-kit
check-workstation-system-r10: export NIXITH_SYSTEM_R10 = 1
check-workstation-system-r10: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r10: check-access-system-audit check-workstation-system check-workstation-tools-guests
	$(PYTHON) tests/vm_workstation_personal.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_stage.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_draft.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r10-projects check-workstation-ipv4-rebuild
workstation-system-r10-projects: nith-host $(USER_BIN)/ninit $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	$(PYTHON) tools/workstation_examples.py "$(SYSTEM_R10_PROJECTS)" --network $(ACCESS_INSPECT_ARGS)

check-workstation-ipv4-rebuild: SYSTEM_ISO = $(SYSTEM_R10_ISO)
check-workstation-ipv4-rebuild: SYSTEM_AUDIT = --access-audit
check-workstation-ipv4-rebuild: WORKSTATION_SYSTEM = configs/console/next-network.nith
check-workstation-ipv4-rebuild: check-workstation-system
	$(PYTHON) tests/workstation_ipv4_rebuild.py $(SYSTEM_VM_ARGS) --ninit "$(USER_BIN)/ninit" \
	    --profile "$(TERMINAL_DEMO)" --kernshuffle "$(KERN_KIT)" --engine "$(ACCESS_ENGINE)" \
	    --nit "$(ACCESS_OFFLINE)/release/nit"

.PHONY: workstation-system-r9 workstation-system-r9-kit check-workstation-system-r9
workstation-system-r9 workstation-system-r9-kit check-workstation-system-r9: SYSTEM_ISO = $(SYSTEM_R9_ISO)
workstation-system-r9 workstation-system-r9-kit check-workstation-system-r9: WORKSTATION_SYSTEM = configs/console/next-personal.nith
workstation-system-r9 check-workstation-system-r9: SYSTEM_AUDIT = --access-audit
workstation-system workstation-system-r18 workstation-system-r19 workstation-system-r20 workstation-system-r21 check-workstation-system check-workstation-r18-image check-workstation-r19-image check-workstation-r20-image check-workstation-r21-image: build/doas-rs-system
workstation-system-r9: workstation-system
workstation-system-r9-kit: SYSTEM_KIT = $(SYSTEM_R9_KIT)
workstation-system-r9-kit: workstation-system-kit
check-workstation-system-r9: export NIXITH_SYSTEM_R9 = 1
check-workstation-system-r9: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r9: check-access-system-audit check-workstation-system check-workstation-tools-guests
	$(PYTHON) tests/vm_workstation_personal.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_stage.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_draft.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r9-projects
workstation-system-r9-projects: nith-host $(USER_BIN)/ninit $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	$(PYTHON) tools/workstation_examples.py "$(SYSTEM_R9_PROJECTS)" --draft --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)"

.PHONY: check-workstation-draft-rebuild
check-workstation-draft-rebuild: SYSTEM_ISO = $(SYSTEM_R9_ISO)
check-workstation-draft-rebuild: SYSTEM_AUDIT = --access-audit
check-workstation-draft-rebuild: WORKSTATION_SYSTEM = configs/console/next-personal.nith
check-workstation-draft-rebuild: check-workstation-system
	$(PYTHON) tests/vm_workstation_rebuild.py $(SYSTEM_VM_ARGS) --draft --ninit "$(USER_BIN)/ninit" \
	    --profile "$(TERMINAL_DEMO)" --kernshuffle "$(KERN_KIT)" --engine "$(ACCESS_ENGINE)" \
	    --nit "$(ACCESS_OFFLINE)/release/nit"

.PHONY: workstation-system-r8 workstation-system-r8-kit check-workstation-system-r8
workstation-system-r8 workstation-system-r8-kit check-workstation-system-r8: SYSTEM_ISO = $(SYSTEM_R8_ISO)
workstation-system-r8 workstation-system-r8-kit check-workstation-system-r8: WORKSTATION_SYSTEM = configs/console/next-personal.nith
workstation-system-r8: workstation-system
workstation-system-r8-kit: SYSTEM_KIT = $(SYSTEM_R8_KIT)
workstation-system-r8-kit: workstation-system-kit
check-workstation-system-r8: export NIXITH_SYSTEM_R8 = 1
check-workstation-system-r8: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r8: check-workstation-system check-workstation-tools-guests
	$(PYTHON) tests/vm_workstation_personal.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_stage.py $(SYSTEM_VM_ARGS)
	$(PYTHON) tests/vm_workstation_draft.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r7 workstation-system-r7-kit check-workstation-system-r7 check-workstation-personal-rebuild
check-workstation-personal-rebuild: SYSTEM_ISO = $(SYSTEM_R7_ISO)
check-workstation-personal-rebuild: WORKSTATION_SYSTEM = configs/console/next-personal.nith
check-workstation-personal-rebuild: check-workstation-system
	$(PYTHON) tests/vm_workstation_rebuild.py $(SYSTEM_VM_ARGS) --personal --ninit "$(USER_BIN)/ninit" \
	    --profile "$(TERMINAL_DEMO)" --kernshuffle "$(KERN_KIT)" --engine "$(ACCESS_ENGINE)" \
	    --nit "$(ACCESS_OFFLINE)/release/nit"
workstation-system-r7 workstation-system-r7-kit check-workstation-system-r7: SYSTEM_ISO = $(SYSTEM_R7_ISO)
workstation-system-r7 workstation-system-r7-kit check-workstation-system-r7: WORKSTATION_SYSTEM = configs/console/next-personal.nith
workstation-system-r7: workstation-system
.PHONY: workstation-system-r7-projects
workstation-system-r7-projects: nith-host $(USER_BIN)/ninit $(ACCESS_ENGINE)
	$(PYTHON) tools/workstation_examples.py "$(SYSTEM_R7_PROJECTS)" --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)"
workstation-system-r7-kit: SYSTEM_KIT = $(SYSTEM_R7_KIT)
workstation-system-r7-kit: workstation-system-kit
check-workstation-system-r7: export NIXITH_SYSTEM_R7 = 1
check-workstation-system-r7: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r7: check-workstation-system check-workstation-tools-guests
	$(PYTHON) tests/vm_workstation_personal.py $(SYSTEM_VM_ARGS)

.PHONY: workstation-system-r6 workstation-system-r6-kit check-workstation-system-r6 check-workstation-subset-rebuild
workstation-system-r6 workstation-system-r6-kit check-workstation-system-r6 check-workstation-subset-rebuild: SYSTEM_ISO = $(SYSTEM_R6_ISO)
workstation-system-r6 workstation-system-r6-kit check-workstation-system-r6 check-workstation-subset-rebuild: WORKSTATION_SYSTEM = configs/console/next-utilities.nith
workstation-system-r6: workstation-system
workstation-system-r6-kit: SYSTEM_KIT = $(SYSTEM_R6_KIT)
workstation-system-r6-kit: workstation-system-kit
check-workstation-system-r6: export NIXITH_SYSTEM_R6 = 1
check-workstation-system-r6: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r6: check-workstation-system check-workstation-tools-guests
	$(PYTHON) tests/workstation_uutils_calculation.py
check-workstation-subset-rebuild: check-workstation-system
	$(PYTHON) tests/vm_workstation_rebuild.py $(SYSTEM_VM_ARGS) --subset --ninit "$(USER_BIN)/ninit" \
	    --profile "$(TERMINAL_DEMO)" --kernshuffle "$(KERN_KIT)" --engine "$(ACCESS_ENGINE)" \
	    --nit "$(ACCESS_OFFLINE)/release/nit"

.PHONY: workstation-system-r5 workstation-system-r5-kit check-workstation-system-r5
workstation-system-r5 workstation-system-r5-kit check-workstation-system-r5: SYSTEM_ISO = $(SYSTEM_R5_ISO)
workstation-system-r5 workstation-system-r5-kit check-workstation-system-r5: WORKSTATION_SYSTEM = configs/console/next-shell.nith
workstation-system-r5: workstation-system
workstation-system-r5-kit: SYSTEM_KIT = $(SYSTEM_R5_KIT)
workstation-system-r5-kit: workstation-system-kit
check-workstation-system-r5: export NIXITH_SYSTEM_R5 = 1
check-workstation-system-r5: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r5: check-workstation-system check-workstation-tools-guests

.PHONY: check-workstation-shell-rebuild
check-workstation-shell-rebuild: SYSTEM_ISO = $(SYSTEM_R5_ISO)
check-workstation-shell-rebuild: WORKSTATION_SYSTEM = configs/console/next-shell.nith
check-workstation-shell-rebuild: check-workstation-system
	$(PYTHON) tests/vm_workstation_rebuild.py $(SYSTEM_VM_ARGS) --ninit "$(USER_BIN)/ninit" \
	    --profile "$(TERMINAL_DEMO)" --kernshuffle "$(KERN_KIT)" --engine "$(ACCESS_ENGINE)" \
	    --nit "$(ACCESS_OFFLINE)/release/nit"

.PHONY: workstation-system-r4 workstation-system-r4-kit check-workstation-system-r4
workstation-system-r4 workstation-system-r4-kit check-workstation-system-r4: SYSTEM_ISO = $(SYSTEM_R4_ISO)
workstation-system-r4 workstation-system-r4-kit check-workstation-system-r4: WORKSTATION_SYSTEM = configs/console/next-listing.nith
workstation-system-r4: workstation-system
workstation-system-r4-kit: SYSTEM_KIT = $(SYSTEM_R4_KIT)
workstation-system-r4-kit: workstation-system-kit
check-workstation-system-r4: export NIXITH_SYSTEM_R4 = 1
check-workstation-system-r4: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r4: check-workstation-system check-workstation-tools-guests

.PHONY: workstation-system-r3 workstation-system-r3-kit check-workstation-system-r3
workstation-system-r3 workstation-system-r3-kit check-workstation-system-r3: SYSTEM_TOOLS_ISO = $(SYSTEM_R3_ISO)
workstation-system-r3: workstation-system-tools
workstation-system-r3-kit: SYSTEM_TOOLS_KIT = $(SYSTEM_R3_KIT)
workstation-system-r3-kit: workstation-system-tools-kit
check-workstation-system-r3: export NIXITH_DIRECT_ACCESS = 1
check-workstation-system-r3: export NIXITH_EXPECT_R5 = 1
check-workstation-system-r3: check-workstation-system-tools

.PHONY: workstation-system-tools workstation-system-tools-kit check-workstation-system-tools
workstation-system-tools workstation-system-tools-kit check-workstation-system-tools: WORKSTATION_SYSTEM = configs/console/next-tools.nith
workstation-system-tools workstation-system-tools-kit check-workstation-system-tools: SYSTEM_ISO = $(SYSTEM_TOOLS_ISO)
workstation-system-tools: workstation-system
workstation-system-tools-kit: SYSTEM_KIT = $(SYSTEM_TOOLS_KIT)
workstation-system-tools-kit: workstation-system-kit
check-workstation-system-tools: check-workstation-system check-workstation-tools-guests
.PHONY: check-workstation-tools-guests
check-workstation-tools-guests: check-workstation-system
check-workstation-r18-guests: check-workstation-r18-image
check-workstation-tools-guests check-workstation-r18-guests:
	$(PYTHON) tests/vm_workstation_tools.py $(SYSTEM_VM_ARGS)
	NIXITH_SYSTEM_TOOLS=1 NIXITH_EXPECT_ACCESS=1 NIXITH_EXPECT_SELF=1 NIXITH_EXPECT_R3=1 NIXITH_EXPECT_R4=1 \
	    $(PYTHON) tests/vm_installer_tui.py $(SYSTEM_VM_ARGS)
	NIXITH_SYSTEM_TOOLS=1 NIXITH_DEFAULT_CONSOLE=1 NIXITH_TEST_NINIT="$(USER_BIN)/ninit" NIXITH_TEST_ENGINE="$(ACCESS_ENGINE)" \
	    $(PYTHON) tests/vm_installer_region.py $(SYSTEM_VM_ARGS)

workstation-system-kit workstation-system-r18-kit workstation-system-r19-kit workstation-system-r20-kit workstation-system-r21-kit:
	$(PYTHON) tools/workstation_release.py "$(SYSTEM_KIT)" --system "$(SYSTEM_ISO)"

check-workstation-system check-workstation-r18-image check-workstation-r19-image check-workstation-r20-image check-workstation-r21-image: check-installed-client access-offline-client installer-tools build/workstation-net build/workstation-iwc build/workstation-setup $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	$(PYTHON) tests/workstation_project.py --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)"
	$(PYTHON) tests/workstation_access_image.py "$(SYSTEM_ISO)" --shell "$(or $(WORKSTATION_SHELL),auto)" --nit "$(ACCESS_OFFLINE)/release/nit" \
	    --ninit "$(USER_BIN)/ninit" --system-profile "$(WORKSTATION_SYSTEM)" --engine "$(ACCESS_ENGINE)" $(SYSTEM_AUDIT)

check-workstation-system-vm: check-workstation-system
	$(PYTHON) tests/vm_workstation_project.py $(SYSTEM_VM_ARGS)

check-workstation-system-iwc: WORKSTATION_SYSTEM = configs/console/next-iwc.nith
check-workstation-system-iwc: SYSTEM_ISO = build/next-7.4/system-iwc
check-workstation-system-iwc: check-workstation-system
	$(PYTHON) tests/vm_workstation_project_iwc.py $(SYSTEM_VM_ARGS)
	NIXITH_DEFAULT_IWC=1 NIXITH_DEFAULT_EN=1 $(PYTHON) tests/vm_installer_tui.py $(SYSTEM_VM_ARGS)

workstation-access: access-offline-client installer-tools build/workstation-net build/workstation-iwc build/workstation-setup $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	$(PYTHON) tools/make_workstation.py "$(ACCESS_ISO)" --shell busybox --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" --uutils-profile "$(UUTILS_PROFILE)" --kernshuffle "$(KERN_KIT)" --access-profile "$(ACCESS_PROFILE)" --access-engine "$(ACCESS_ENGINE)" --access-nit "$(ACCESS_OFFLINE)/release/nit" $(FIRST_ARG)

workstation-access-kit:
	$(PYTHON) tools/workstation_release.py "$(ACCESS_PORTABLE)" --access "$(ACCESS_ISO)"

check-workstation-access: access-offline-client installer-tools $(ACCESS_CLIENT)
	$(PYTHON) tests/workstation_access_image.py "$(ACCESS_ISO)" --nit "$(ACCESS_OFFLINE)/release/nit" \
	    --ninit "$(USER_BIN)/ninit" --profile "$(ACCESS_PROFILE)" --uutils-profile "$(UUTILS_PROFILE)"
	NIXITH_EXPECT_R5=1 NIXITH_EXPECT_R4=1 NIXITH_EXPECT_R3=1 NIXITH_EXPECT_SELF=1 $(PYTHON) tests/vm_workstation_access.py "$(ACCESS_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")
	NIXITH_EXPECT_R5=1 NIXITH_EXPECT_R4=1 NIXITH_EXPECT_R3=1 NIXITH_EXPECT_SELF=1 NIXITH_EXPECT_ACCESS=1 $(PYTHON) tests/vm_installer_tui.py "$(ACCESS_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")
	NIXITH_EXPECT_UUTILS=59 $(PYTHON) tests/vm_workstation_uutils.py "$(ACCESS_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")
	NIXITH_EXPECT_R5=1 NIXITH_EXPECT_R4=1 NIXITH_EXPECT_R3=1 $(PYTHON) tests/vm_workstation_saved.py "$(ACCESS_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

.PHONY: access-lab-plan check-access-project
check-access-project: nith-host $(USER_BIN)/ninit $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	$(PYTHON) tests/access_project_inputs.py $(ACCESS_INSPECT_ARGS)

access-lab-plan: nith-host $(USER_BIN)/ninit $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	@$(PYTHON) tools/access_project.py --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)" $(if $(ACCESS_PROVIDER),--provider "$(ACCESS_PROVIDER)")

access-plan: nith-host
	@build/nith-host access "$(ACCESS_PROFILE)"

.PHONY: uutils-plan check-uutils-profile check-uutils-filesystem check-uutils-listing
check-uutils-listing: UUTILS_PROFILE = configs/console/next-listing.nith
check-uutils-listing: check-uutils-profile
check-uutils-filesystem: UUTILS_PROFILE = configs/console/next-tools.nith
check-uutils-filesystem: check-uutils-profile

uutils-plan: nith-host
	@$(PYTHON) tools/workstation_uutils.py --nith build/nith-host "$(UUTILS_PROFILE)"

check-uutils-profile: nith-host $(USER_BIN)/ninit
	$(PYTHON) tests/workstation_uutils_profile.py --profile "$(UUTILS_PROFILE)"
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_uutils_bench.py --ninit "$(USER_BIN)/ninit" --kernel "$(KERN_KIT)/bzImage" --uutils-profile "$(UUTILS_PROFILE)" $(if $(filter 1,$(UUTILS_TCG)),--tcg)

check-uutils-extra check-uutils-files: nith-host $(USER_BIN)/ninit
	$(PYTHON) tests/workstation_uutils_extra.py
	$(PYTHON) tests/uutils_bench_inputs.py
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_uutils_bench.py --ninit "$(USER_BIN)/ninit" --kernel "$(KERN_KIT)/bzImage" $(if $(filter check-uutils-files,$@),--files,--extra) $(if $(filter 1,$(UUTILS_TCG)),--tcg)

.PHONY: check-listing-report bench-workstation-listing bench-workstation-dd
check-listing-report:
	$(PYTHON) tests/listing_report.py

bench-workstation-dd: nith-host $(USER_BIN)/ninit
	$(PYTHON) tests/uutils_bench_inputs.py
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_uutils_bench.py --ninit "$(USER_BIN)/ninit" --kernel "$(KERN_KIT)/bzImage" --dd $(if $(filter 1,$(UUTILS_TCG)),--tcg)

bench-workstation-listing: nith-host $(USER_BIN)/ninit
	$(PYTHON) tests/uutils_bench_inputs.py
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_uutils_bench.py --ninit "$(USER_BIN)/ninit" --kernel "$(KERN_KIT)/bzImage" --listing $(if $(filter 1,$(UUTILS_TCG)),--tcg)

bench-workstation-sha256: nith-host $(USER_BIN)/ninit
	$(PYTHON) tests/uutils_bench_inputs.py
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_uutils_bench.py --ninit "$(USER_BIN)/ninit" --kernel "$(KERN_KIT)/bzImage" --sha256

bench-workstation-uutils: nith-host $(USER_BIN)/ninit
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_uutils_bench.py --ninit "$(USER_BIN)/ninit" --kernel "$(KERN_KIT)/bzImage" --size

$(ACCESS_ARM_PROGRAMS)/doas-rs:
	$(PYTHON) tools/arm64_programs.py --toolchain "$(ARM64_TOOLS)" --output "$(ACCESS_ARM_PROGRAMS)" --only access

check-access-inspect: nith-host $(ACCESS_CLIENT) build/doas-rs-tests $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_inspect.py $(ACCESS_INSPECT_ARGS) $(if $(filter 1,$(ACCESS_TCG)),--tcg)

check-arm64-access: nit-build-cache nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE) $(SOURCE_ARM_PROGRAMS)/nit $(ACCESS_ARM_PROGRAMS)/doas-rs
	$(PYTHON) tests/vm_access_inspect.py $(ACCESS_INSPECT_ARGS) --system aarch64-linux \
	    --arm-tools "$(ARM64_TOOLS)" --arm-inputs "$(ARM64_INPUTS)" --arm-programs "$(SOURCE_ARM_PROGRAMS)" \
	    --arm-access "$(ACCESS_ARM_PROGRAMS)"

.PHONY: access-lab-kit
access-lab-kit:
	$(PYTHON) tools/access_lab_release.py "$(ACCESS_LAB)" "$(ACCESS_LAB_KIT)"

.PHONY: access-lab check-access-lab check-access-lab-inputs check-access-lab-archive check-access-audit-faults
access-lab: nith-host $(ACCESS_CLIENT) build/libnx_policy.so build/access-review-guest $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tools/make_access_lab.py $(ACCESS_INSPECT_ARGS) \
	    --kernel "$(KERN_KIT)/bzImage" $(if $(ACCESS_BASE),--base "$(ACCESS_BASE)") --output "$(ACCESS_LAB)"

check-access-lab-inputs: build/access-review-tests $(ACCESS_ENGINE)
	ACCESS_RATTLE="$(ACCESS_ENGINE)" build/access-review-tests
	$(PYTHON) tests/access_review_oracle.py "$(ACCESS_ENGINE)"
	$(PYTHON) tests/access_review_inputs.py
	$(PYTHON) tests/access_console_inputs.py
	$(PYTHON) tests/lab_release_inputs.py
	$(PYTHON) tests/access_choice_inputs.py
	$(PYTHON) tests/access_isolation.py

check-access-lab-archive: check-access-lab-inputs
	$(PYTHON) tests/access_archive.py "$(ACCESS_LAB)"

check-access-audit-faults: nith-host build/access-review-guest $(USER_BIN)/ninit
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_review_faults.py --audit-compare --ninit "$(USER_BIN)/ninit" \
	    --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(ACCESS_TCG)),--tcg)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_review_faults.py --ninit "$(USER_BIN)/ninit" \
	    --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

check-access-lab: check-access-lab-archive
	$(PYTHON) tests/access_review_cli.py "$(ACCESS_LAB)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)
	$(PYTHON) tests/access_selection_cli.py "$(ACCESS_LAB)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)
	$(PYTHON) tests/vm_access_console.py "$(ACCESS_LAB)" --via-project $(if $(filter 1,$(ACCESS_TCG)),--tcg)
	$(PYTHON) tests/vm_access_console.py "$(ACCESS_LAB)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

.PHONY: bench-doas-service check-doas-cost
check-doas-cost:
	$(PYTHON) tests/access_service_cost_inputs.py

bench-doas-service: check-doas-cost nith-host $(ACCESS_LIB) $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE) build/libnx_policy.so
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_service_cost.py $(ACCESS_INSPECT_ARGS) --kernel "$(KERN_KIT)/bzImage" \
	    $(if $(filter 1,$(ACCESS_TCG)),--tcg) $(if $(ACCESS_RESULTS),--results "$(ACCESS_RESULTS)")

.PHONY: check-access-timing bench-access-pam bench-access-action
check-access-timing:
	$(PYTHON) tests/access_timing_inputs.py

bench-access-pam bench-access-action: check-access-timing nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_timing.py $(ACCESS_INSPECT_ARGS) --kernel "$(KERN_KIT)/bzImage" \
	    $(if $(filter bench-access-action,$@),--action) \
	    $(if $(filter 1,$(ACCESS_TCG)),--tcg) $(if $(ACCESS_RESULTS),--results "$(ACCESS_RESULTS)")

check-console-session: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_pam.py --sudo-session --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

check-console-sudo: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_pam.py --sudo-validate --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

check-console-pam: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_pam.py --local --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

build/access-snapshot-tests: tests/access/unit_snapshot.rs
	mkdir -p build
	$(CONSOLE_RUST) --test "$<" -o "$@"

.PHONY: check-doas-service check-doas-paired check-doas-paired-faults
check-doas-paired-faults: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE) build/libnx_policy.so
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_paired_faults.py $(ACCESS_INSPECT_ARGS) \
	    --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

check-doas-paired: check-access-paired nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_pam.py --doas-service --paired $(ACCESS_INSPECT_ARGS) \
	    --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

check-doas-service: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE) build/access-snapshot-tests
	ACCESS_RATTLE="$(ACCESS_ENGINE)" build/access-snapshot-tests
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_pam.py --doas-service $(ACCESS_INSPECT_ARGS) \
	    --kernel "$(KERN_KIT)/bzImage" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

check-doas-action: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE) build/access-snapshot-tests
	ACCESS_RATTLE="$(ACCESS_ENGINE)" build/access-snapshot-tests
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_pam.py --doas-action --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

check-doas-pam: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_pam.py --doas --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

.PHONY: check-doas-paired-reboot check-doas-paired-luks check-doas-recovery-inputs
check-doas-recovery-inputs:
	$(PYTHON) tests/mixed_disk_inputs.py
	$(PYTHON) tests/access_restart_inputs.py

check-doas-paired-reboot check-doas-paired-luks: check-doas-recovery-inputs check-access-paired nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_reboot.py --paired --kit "$(KERN_KIT)" $(ACCESS_INSPECT_ARGS) \
	    $(if $(filter 1,$(ACCESS_TCG)),--tcg) $(if $(filter check-doas-paired-luks,$@),--luks) \
	    $(if $(filter 1,$(ACCESS_SYNC_RENAME)),--sync-rename)

check-doas-reboot check-doas-luks: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE)
	$(PYTHON) tests/mixed_disk_inputs.py
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_reboot.py --kit "$(KERN_KIT)" --ninit "$(USER_BIN)/ninit" \
	    --engine "$(ACCESS_ENGINE)" $(if $(filter 1,$(ACCESS_TCG)),--tcg) $(if $(filter check-doas-luks,$@),--luks)

check-access-pam: nith-host $(ACCESS_CLIENT) $(USER_BIN)/ninit $(ACCESS_ENGINE)
	BUSYBOX="$(BUSYBOX)" $(PYTHON) tests/vm_access_pam.py --ninit "$(USER_BIN)/ninit" --engine "$(ACCESS_ENGINE)" $(if $(filter 1,$(ACCESS_TCG)),--tcg)

access-demo: nith-host $(ACCESS_CLIENT) $(ACCESS_ENGINE)
	@$(PYTHON) tools/access_policy.py "$(ACCESS_PROFILE)" --engine "$(ACCESS_ENGINE)"

build/doas-rs-tests: $(ACCESS_SOURCES) $(ACCESS_LANG) configs/console/next-tools.nith
	$(CONSOLE_RUST) --test --crate-name doas_rs --extern nith_lang=$(ACCESS_LANG) access/main.rs -o "$@"

check-access: nith-host $(ACCESS_CLIENT) build/doas-rs-tests build/access-snapshot-tests $(ACCESS_ENGINE)
	ACCESS_RATTLE="$(ACCESS_ENGINE)" build/doas-rs-tests
	ACCESS_RATTLE="$(ACCESS_ENGINE)" build/access-snapshot-tests
	$(PYTHON) tests/access.py --engine "$(ACCESS_ENGINE)"
	$(PYTHON) tests/access_isolation.py

.PHONY: installer-tour check-installer-tour check-installer-tui-tools check-installer-tui installer-tui installer-tui-kit installer-guide

$(INSTALLER_TOUR): $(SETUP_SOURCES)
	mkdir -p "$(@D)"
	$(CONSOLE_RUST) --cfg workstation $(TOUR_RUSTFLAGS) console_install/tour.rs -o "$@"

installer-tour: $(INSTALLER_TOUR)
	"$(INSTALLER_TOUR)"

check-installer-tour: $(INSTALLER_TOUR)
	$(PYTHON) tests/installer_tour.py "$(INSTALLER_TOUR)"

check-installer-tui-tools: check-installer-tour nith-host
	$(PYTHON) tests/installer_font.py
	$(PYTHON) tests/installer_guide.py
	$(PYTHON) tests/installer_locales.py
	$(PYTHON) tests/installer_profile.py --base "$(TERMINAL_DEMO)"

installer-tui:
	$(MAKE) workstation-shuffle KERN_ISO="$(TUI_WORKSTATION)"

installer-guide:
	$(PYTHON) tools/workstation_tour.py "$(TUI_GUIDE)" --installer

installer-tui-kit:
	$(PYTHON) tools/workstation_release.py "$(TUI_PORTABLE)" --tui "$(TUI_WORKSTATION)"

check-installer-tui:
	$(PYTHON) tests/vm_installer_tui.py "$(TUI_WORKSTATION)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")
	$(PYTHON) tests/vm_installer_region.py "$(TUI_WORKSTATION)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

installer-tools: nith-host $(USER_BIN)/ninit build/console-setup build/console-nixith

installer: installer-tools
	$(PYTHON) tools/console_install.py "$(INSTALLER)" --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" $(FIRST_ARG)

.PHONY: console-release check-console-release test-console-release

console-release:
	$(PYTHON) tools/console_release.py "$(CONSOLE_RELEASE)"

check-console-release:
	$(PYTHON) tools/console_release.py "$(CONSOLE_RELEASE)" --check

test-console-release: check-console-release
	$(PYTHON) tests/console_release_inputs.py "$(CONSOLE_RELEASE)"

console-kit:
	$(PYTHON) tools/console_kit.py "$(CONSOLE_KIT)" --source "$(TTY_DEMO)"

check-console-kit:
	$(PYTHON) tools/console_kit.py "$(CONSOLE_KIT)" --check
	$(PYTHON) tests/console_kit.py "$(CONSOLE_KIT)"

check-console-transfer:
	$(PYTHON) tools/console_kit.py "$(CONSOLE_KIT)" --check
	$(PYTHON) tests/vm_console_transfer.py "$(CONSOLE_KIT)"

installer-iso:
	$(PYTHON) tools/console_iso.py "$(CONSOLE_ISO)" --media "$(INSTALLER)"

check-installer-iso:
	$(PYTHON) tools/console_iso.py "$(CONSOLE_ISO)" --check
	$(PYTHON) tests/console_iso_layout.py "$(CONSOLE_DISC)" "$(INSTALLER)"
	$(PYTHON) tests/console_iso_inputs.py "$(CONSOLE_ISO)" --firmware "$(USER_UEFI)"
	$(PYTHON) tests/vm_console_iso.py "$(CONSOLE_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-installer-iso-usb:
	$(PYTHON) tests/vm_console_hybrid.py "$(CONSOLE_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-installer-iso-alone:
	$(PYTHON) tests/vm_console_external.py "$(CONSOLE_DISC)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-installer-iso-saved:
	$(PYTHON) tests/vm_console_saved.py --iso "$(CONSOLE_ISO)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-installer-iso-tcg:
	$(PYTHON) tests/vm_console_iso.py "$(CONSOLE_ISO)" --tcg --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-installer-draft: nith-host
	$(PYTHON) tests/console_draft_inputs.py
	$(PYTHON) tests/vm_console_draft.py "$(TTY_DEMO)"
	$(PYTHON) tests/vm_console_draft_efi.py "$(INSTALLER)" --firmware "$(USER_UEFI)" --base "$(TERMINAL_DEMO)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

PREVIOUS_CONSOLE ?= build/console-rc1
check-installer-upgrade:
	$(PYTHON) tests/console_upgrade_inputs.py
	$(PYTHON) tests/vm_console_upgrade.py --old "$(PREVIOUS_CONSOLE)/nixith-installer-tty-7.4.pyz" --new "$(TTY_DEMO)"
	$(PYTHON) tests/vm_console_upgrade_efi.py --old "$(PREVIOUS_CONSOLE)/installer-7.4" --new "$(INSTALLER)" --firmware "$(USER_UEFI)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-installer-journal: installer-tools
	$(PYTHON) tests/vm_console_journal.py

check-installer-profile: installer-tools
	$(PYTHON) tests/console_first.py --base "$(TERMINAL_DEMO)"
	$(PYTHON) tests/vm_console_first.py --base "$(TERMINAL_DEMO)"

plan-installer-profile: nith-host
	$(PYTHON) tools/console_install.py --plan --profile "$(TERMINAL_DEMO)" $(FIRST_ARG)

installer-tty: installer-tools
	$(PYTHON) tools/console_install.py "$(TTY_MEDIA)" --serial --ninit "$(USER_BIN)/ninit" --profile "$(TERMINAL_DEMO)" $(FIRST_ARG)

installer-tty-demo:
	$(PYTHON) tools/make_console_portable.py "$(TTY_DEMO)" --serial --media "$(TTY_MEDIA)" --firmware "$(USER_UEFI)"

check-installer-tty:
	$(PYTHON) tests/console_tty_checks.py "$(TTY_DEMO)"
	$(PYTHON) tests/vm_console_tty.py "$(TTY_DEMO)"
	$(PYTHON) tests/vm_console_tty.py "$(TTY_DEMO)" --project

check-installer-tty-tcg:
	$(PYTHON) tests/vm_console_tty.py "$(TTY_DEMO)" --tcg

installer-demo:
	$(PYTHON) tools/make_console_portable.py "$(INSTALLER_DEMO)" --media "$(INSTALLER)" --firmware "$(USER_UEFI)"

check-installer-demo:
	$(PYTHON) tests/console_portable.py "$(INSTALLER_DEMO)"
	$(PYTHON) tests/vm_console_portable.py "$(INSTALLER_DEMO)" $(if $(CONSOLE_FONT),--font "$(CONSOLE_FONT)")

check-installer-saved:
	$(PYTHON) tests/console_saved.py
	$(PYTHON) tests/vm_console_saved.py $(CONSOLE_VM)

check-installer-tools:
	mkdir -p build
	$(CONSOLE_RUST) $(RUSTFLAGS) --test console_install/main.rs -o build/console-setup-tests
	build/console-setup-tests
	$(PYTHON) tests/console_storage.py
	$(PYTHON) tests/console_preview.py
	$(PYTHON) tests/diagnostic_input.py

check-installer: check-installer-tools
	$(PYTHON) tests/vm_console_install.py $(CONSOLE_VM)

check-installer-sata:
	$(PYTHON) tests/vm_console_install.py $(CONSOLE_VM) --bus sata --ps2

check-installer-nvme:
	$(PYTHON) tests/vm_console_install.py $(CONSOLE_VM) --bus nvme

check-installer-tcg:
	$(PYTHON) tests/vm_console_install.py $(CONSOLE_VM) --tcg --ps2

check-installer-refuse check-installer-account check-installer-recovery:
	$(PYTHON) tests/vm_console_$(patsubst check-installer-%,%,$@).py $(CONSOLE_VM)

check-installer-full: check-installer check-installer-sata check-installer-nvme check-installer-tcg \
                      check-installer-refuse check-installer-account check-installer-recovery check-installer-saved

uefi fetch-uefi:
	$(PYTHON) tools/make_uefi.py "$(UEFI)" --lab "$(LAB)" --nit "$(NIT_BUILD_CACHE)" --inputs "$(UEFI_INPUTS)" $(if $(filter fetch-uefi,$@),--fetch)

user-uefi:
	$(PYTHON) tools/make_uefi.py "$(USER_UEFI)" --profile "$(USER_UEFI_PROFILE)" --nit "$(NIT_BUILD_CACHE)" --inputs "$(UEFI_INPUTS)"

check-user-uefi:
	$(PYTHON) tests/uefi.py
	$(PYTHON) tests/vm_uefi.py "$(USER_UEFI)" --user

check-user-uefi-tcg:
	$(PYTHON) tests/vm_uefi.py "$(USER_UEFI)" --user --tcg

check-user-uefi-install check-user-uefi-install-tcg:
	$(PYTHON) tests/uefi_install_inputs.py
	$(PYTHON) tests/vm_uefi_install.py "$(USER_UEFI)" $(if $(filter check-user-uefi-install-tcg,$@),--tcg)

check-user-uefi-build:
	$(PYTHON) tests/uefi_rebuild.py "$(USER_UEFI)" --profile "$(USER_UEFI_PROFILE)"

check-uefi:
	$(PYTHON) tests/uefi.py
	$(PYTHON) tests/vm_uefi.py "$(UEFI)"

check-uefi-tcg:
	$(PYTHON) tests/vm_uefi.py "$(UEFI)" --tcg

check-uefi-build:
	$(PYTHON) tests/uefi_rebuild.py "$(UEFI)" --lab "$(LAB)"

universal: nith-host nit-offline
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" NIXITH_ARM_PROGRAMS="$(abspath $(ARM64_PROGRAMS))" $(PYTHON) nixith-vm universal configs/arm64/report.nith "$(UNIVERSAL)"

check-universal:
	$(PYTHON) tests/universal.py
	NIXITH_ARM_TOOLS="$(abspath $(ARM64_TOOLS))" $(PYTHON) tests/vm_universal.py "$(UNIVERSAL)"

demo: system-client
	$(PYTHON) tools/make_demo.py "$(DEMO)"

check-demo: system-client
	$(PYTHON) tests/demo_build.py "$(DEMO)"
	$(PYTHON) tests/portable.py "$(DEMO)"

check-demo-tcg:
	$(PYTHON) tests/portable.py "$(DEMO)" --tcg

check: check-boot
	$(PYTHON) tests/generations.py "$(SET)" --cache "$(CACHE)" --rebuild

check-boot:
	$(PYTHON) tests/boot.py "$(SET)/ninit"
	$(PYTHON) tests/boot.py "$(SET)/dinit"
	$(PYTHON) tests/boot.py "$(SET)/apps" --offline

check-graphics:
	$(PYTHON) tests/boot.py "$(SET)/iwc" --offline
	$(PYTHON) tests/boot.py "$(SET)/dwr-rattle" --offline

check-console:
	$(PYTHON) tests/console.py "$(SET)"

check-preview:
	$(PYTHON) tests/preview.py

check-policy:
	ENGINE="$(ENGINE)" $(PYTHON) tests/system_policy.py "$(SET)"

check-catalog: local-sign
	$(PYTHON) tests/local_catalog.py
	$(PYTHON) tests/local_reuse.py

check-extra: local-sign system-client
	$(PYTHON) tests/vm_extra.py
	$(PYTHON) tests/vm_catalog_history.py

check-project: system-client
	$(PYTHON) tests/vm_personal.py

check-client: system-client
	$(PYTHON) tests/system_client.py

check-system: nith-host
	mkdir -p build
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 --test -Dwarnings system/main.rs -o build/nixith-system-tests
	build/nixith-system-tests
	$(PYTHON) tests/vm_system.py

export-client: nith-host build/nixith-export-client

build/nixith-export-client: system/main.rs system/context.rs system/journal.rs system/source.rs system/export.rs ../VERSION
	mkdir -p build
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 -O -Dwarnings --cfg project_export system/main.rs -o $@

check-export: export-client
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 --test -Dwarnings --cfg project_export system/main.rs -o build/nixith-export-tests
	build/nixith-export-tests
	$(PYTHON) tests/export_project.py
	$(PYTHON) tests/vm_export.py

system-client: nith-host build/nixith-system

build/nixith-system: system/main.rs system/context.rs system/journal.rs system/source.rs ../VERSION
	mkdir -p build
	$(if $(RUSTC),$(RUSTC),rustc) --edition 2021 -O -Dwarnings system/main.rs -o $@

nit-offline:
	cd "$(NIT_TREE)" && cargo build --locked --offline --release --features offline-profile --target-dir target/offline

check-nit:
	$(PYTHON) tests/vm_packages.py

check-large-install: local-sign system-client nit-offline
	$(PYTHON) tests/vm_large_install.py

check-live:
	$(PYTHON) tests/vm_live.py

check-vm:
	$(PYTHON) tests/vm_cli.py

check-pack:
	$(PYTHON) tests/vm_pack.py

check-offline:
	$(PYTHON) tests/pack.py
	$(PYTHON) tests/vm_history.py
	$(PYTHON) tests/vm_diff.py
	$(PYTHON) tests/profiles.py
	$(PYTHON) tests/guest_commands.py
	$(PYTHON) tests/guest_space.py
	$(PYTHON) tests/installer_saved.py
	$(PYTHON) tests/disk.py
	$(PYTHON) tests/performance.py
	$(PYTHON) "$(NIT_TREE)/tests/test_fetch.py"

report:
	$(PYTHON) bench/report.py docs/results/compare-*.json

check-trial:
	$(PYTHON) tests/persistent.py "$(SET)/ninit" "$(SET)/apps" --cache "$(CACHE)"

check-updates:
	$(PYTHON) tests/update.py "$(SET)/ninit" "$(SET)/apps" --cache "$(CACHE)"
	$(PYTHON) tests/rollback.py "$(SET)/ninit" "$(SET)/apps"

check-install:
	$(PYTHON) tests/installer_saved.py
	$(PYTHON) tests/installer.py "$(SET)/ninit" "$(SET)/apps" --save "$(ISO)"

replay-iso:
	$(PYTHON) tests/installer.py --from-verified "$(ISO)"

check-scheduler:
	$(PYTHON) tests/scheduler.py --classes "$(SET)/ninit"

check-audio:
	$(PYTHON) tests/audio.py "$(SET)/ninit"

# Resolve the inherited shell selection after the edition target is known.
.SECONDEXPANSION:
workstation workstation-system workstation-system-r18 workstation-system-r19 workstation-system-r20 workstation-system-r21 check-workstation-system check-workstation-r18-image check-workstation-r19-image check-workstation-r20-image check-workstation-r21-image: $$(if $$(filter brush,$$(WORKSTATION_SHELL)),check-brush-inputs) $$(if $$(filter busybox,$$(WORKSTATION_SHELL)),,build/workstation-setup-brush build/console-nixith-brush)
