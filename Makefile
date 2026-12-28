PYTHON ?= python3
NINIT_TREE ?= ../ninit-next
NIT_TREE ?= ../nit-next
SET ?= build/demo
CACHE ?= build/objects
ISO ?= build/verified-iso
PROFILE ?= ninit

export NINIT_TREE NIT_TREE
.PHONY: help tools cache fetch profiles graphical console check check-graphics check-boot check-updates check-install check-scheduler check-audio replay-iso
.NOTPARALLEL:

help:
	@printf '%s\n' 'NixithOS Next, Linux 7.4. Run as a normal user.' \
	  'make tools                  build ninit, nith and nit offline' \
	  'make cache                  verify cached package archives' \
	  'make fetch                  fetch missing archives and verify them' \
	  'make profiles               create a new set of three consoles' \
	  'make graphical              create a new set of all five profiles' \
	  'make console PROFILE=apps   enter a VM, type off to shut down' \
	  'make check                  verify generations and boot the consoles' \
	  'make check-graphics         two user sessions in each compositor' \
	  'make check-updates          signed kexec update and BIOS rollback' \
	  'make check-install ISO=DIR  test and retain a VM-only BIOS ISO' \
	  'make replay-iso ISO=DIR     test a saved ISO with a new disk file' \
	  'make check-scheduler        guest-only BPF and CPU classes' \
	  'make check-audio            guest-only silent PCM playback and recovery' \
	  'SET defaults to build/demo. Use a fresh directory when assembling.'

tools:
	$(MAKE) -C "$(NINIT_TREE)" all
	cd "$(NIT_TREE)" && cargo build --locked --offline --release

cache:
	$(PYTHON) tools/cache.py

fetch:
	$(PYTHON) tools/cache.py --fetch

profiles:
	$(PYTHON) tools/profiles.py "$(SET)" --cache "$(CACHE)"

graphical:
	$(PYTHON) tools/profiles.py "$(SET)" --cache "$(CACHE)" --graphical

console:
	$(PYTHON) tools/console.py "$(SET)/$(PROFILE)"

check: check-boot
	$(PYTHON) tests/generations.py "$(SET)" --cache "$(CACHE)" --rebuild

check-boot:
	$(PYTHON) tests/boot.py "$(SET)/ninit"
	$(PYTHON) tests/boot.py "$(SET)/dinit"
	$(PYTHON) tests/boot.py "$(SET)/apps" --offline

check-graphics:
	$(PYTHON) tests/boot.py "$(SET)/iwc" --offline
	$(PYTHON) tests/boot.py "$(SET)/dwr-rattle" --offline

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
