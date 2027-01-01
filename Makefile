# Arven Linux. Host tools are local to the checkout. ISO assembly needs staged inputs.
CARGO ?= cargo
PYTHON ?= python3
CARGO_ARGS = --manifest-path arv/Cargo.toml --offline --locked --target-dir build/cargo
PROFILE = os/configs/console/arven.rune
.PHONY: all tools manager packages check iso

all: tools

tools: manager packages

manager:
	$(MAKE) -C ninit all
	mkdir -p build
	ln -sfn ../ninit/build/ninit build/ninit
	ln -sfn ../ninit/build/ninitctl build/ninitctl
	ln -sfn ../ninit/build/nith build/rune

packages:
	$(CARGO) build $(CARGO_ARGS) --release
	mkdir -p build
	ln -sfn cargo/release/nit build/arv

check: tools
	./build/rune check $(PROFILE)
	./build/arv --version
	$(MAKE) -C ninit build/ninit-tests build/nith-tests
	./ninit/build/ninit-tests
	./ninit/build/nith-tests
	$(CARGO) test $(CARGO_ARGS) --features offline-profile --bin nit --test query
	$(CARGO) test $(CARGO_ARGS) --features source-image --bin nit --test source_plan
	$(MAKE) -C os check-manual check-installed-client
	$(PYTHON) os/tests/workstation_brush_inputs.py Inputs
	$(PYTHON) os/tests/workstation_fastfetch_inputs.py

# The staging prerequisites and platform-specific tools are listed in release/BUILD.md.
iso:
	$(MAKE) -C os arven-iso
