CC ?= cc
RUSTC ?= rustc
PYTHON ?= python3
CFLAGS ?= -O2 -Wall -Wextra

.PHONY: all check vm-test clean
all: build/ninit build/ninitctl

build/linux.o: ninit/linux.c
	mkdir -p build
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

build/ninit: ninit/main.rs ninit/journal.rs ninit/query.rs ninit/switch.rs build/linux.o
	$(RUSTC) --edition 2021 --crate-name ninit -O $(RUSTFLAGS) -C link-arg=build/linux.o $< -o $@

build/ninitctl: build/ninit
	ln -sf ninit $@

check: all
	$(PYTHON) tests/manager.py

vm-test: all
	NINIT="$(CURDIR)/build/ninit" $(PYTHON) tests/pid1.py

clean:
	rm -f build/ninit build/ninitctl build/linux.o
