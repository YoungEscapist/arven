CC ?= cc
RUSTC ?= rustc
PYTHON ?= python3
CFLAGS ?= -O2 -Wall -Wextra
ENGINE ?= nixith-policy

.PHONY: all check check-dinit check-verified vm-test nith-vm-test apply-vm-test credentials-vm-test isolation-vm-test workload-vm-test sockets-vm-test clean
all: build/ninit build/ninitctl build/nith

build/linux.o: ninit/linux.c
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

build/ninit build/ninit-tests: ninit/main.rs ninit/activation.rs ninit/limits.rs ninit/user.rs ninit/sandbox.rs ninit/state.rs ninit/credentials.rs ninit/endpoint.rs ninit/isolation.rs ninit/restart.rs ninit/retry.rs ninit/observe.rs ninit/holds.rs ninit/journal.rs ninit/query.rs ninit/switch.rs build/linux.o
	$(RUSTC) --edition 2021 --crate-name ninit $(if $(filter build/ninit-tests,$@),--test,-O) $(RUSTFLAGS) -C link-arg=build/linux.o $< -o $@

build/ninitctl: build/ninit
	ln -sf ninit $@

NITH_LANG := src/language.rs src/access.rs src/uutils.rs src/autostart.rs ninit/credentials.rs ninit/endpoint.rs ninit/isolation.rs ninit/restart.rs src/modules.rs src/packages.rs src/parser.rs src/graph.rs src/ipv4.rs

build/libnith_lang.rlib: $(NITH_LANG)
	mkdir -p build
	$(RUSTC) --edition 2021 --crate-name nith_lang --crate-type lib $(RUSTFLAGS) $< -o $@

build/nith build/nith-tests build/nith-interrupt: src/main.rs src/system.rs src/profile.rs src/dinit.rs src/transaction.rs ninit/state.rs src/generations.rs src/plan.rs src/why.rs src/live.rs $(NITH_LANG) ../VERSION
	mkdir -p build
	$(RUSTC) --edition 2021 --crate-name nith $(if $(filter build/nith-tests,$@),--test,-O) $(if $(filter build/nith-interrupt,$@),--cfg test_interrupts) $(RUSTFLAGS) $< -o $@

check: all build/ninit-tests build/nith-interrupt build/nith-tests build/libnith_lang.rlib
	build/ninit-tests
	build/nith-tests
	$(PYTHON) tests/manager.py
	$(PYTHON) tests/user.py
	$(PYTHON) tests/user_generations.py
	$(PYTHON) tests/snapshot.py
	$(PYTHON) tests/live.py
	$(PYTHON) tests/sandbox.py
	$(PYTHON) tests/apply.py
	$(PYTHON) tests/nith.py
	$(PYTHON) tests/why.py
	$(PYTHON) tests/autostart.py
	$(PYTHON) tests/modules.py
	$(PYTHON) tests/packages.py
	$(PYTHON) tests/profile.py
	$(PYTHON) tests/system.py
	$(PYTHON) tests/setup_network.py
	$(PYTHON) tests/access.py
	$(PYTHON) tests/uutils.py
	$(PYTHON) tests/source_options.py
	$(PYTHON) tests/service_options.py
	$(PYTHON) tests/credentials.py
	$(PYTHON) tests/isolation.py
	$(PYTHON) tests/workload.py
	$(PYTHON) tests/sockets.py
	$(PYTHON) tests/restart.py
	$(PYTHON) tests/transition.py

check-dinit: build/nith
	$(PYTHON) tests/dinit.py

check-verified: all
	ENGINE="$(ENGINE)" $(PYTHON) tests/nith.py
	ENGINE="$(ENGINE)" $(PYTHON) tests/profile.py
	ENGINE="$(ENGINE)" $(PYTHON) tests/restart.py
	ENGINE="$(ENGINE)" $(PYTHON) tests/credentials.py
	ENGINE="$(ENGINE)" $(PYTHON) tests/isolation.py
	ENGINE="$(ENGINE)" $(PYTHON) tests/workload.py
	ENGINE="$(ENGINE)" $(PYTHON) tests/sockets.py
	ENGINE="$(ENGINE)" $(PYTHON) tests/verified_transitions.py

vm-test: all
	NINIT="$(CURDIR)/build/ninit" $(PYTHON) tests/pid1.py

nith-vm-test: all
	NINIT="$(CURDIR)/build/ninit" $(PYTHON) tests/nith_vm.py

apply-vm-test: all build/nith-interrupt
	NINIT="$(CURDIR)/build/ninit" $(PYTHON) tests/apply_vm.py

credentials-vm-test: all
	NINIT="$(CURDIR)/build/ninit" CC="$(CC)" $(PYTHON) tests/credentials_vm.py

isolation-vm-test: all
	NINIT="$(CURDIR)/build/ninit" CC="$(CC)" $(PYTHON) tests/isolation_vm.py

workload-vm-test: all
	NINIT="$(CURDIR)/build/ninit" CC="$(CC)" $(PYTHON) tests/workload_vm.py

sockets-vm-test: all
	NINIT="$(CURDIR)/build/ninit" CC="$(CC)" $(PYTHON) tests/sockets_vm.py

clean:
	rm -f build/ninit build/ninit-tests build/ninitctl build/linux.o build/nith build/nith-interrupt build/nith-tests build/libnith_lang.rlib
