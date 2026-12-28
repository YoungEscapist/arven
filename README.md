# ninit

Experimental Linux PID 1 and service manager used by [NixithOS](https://github.com/YoungEscapist/nixithos). The manager runs a precompiled dependency graph, waits for service readiness, reaps children and stops dependents before their prerequisites. Rust handles scheduling and control requests. A small C adapter provides the Linux signal, epoll and process interfaces.

## Experimental Nith frontend

This branch builds a standalone Rust compiler for the service subset of the proposed NixithOS language. PID 1 reads compiled `ninit-1` plans and the optional `ninit-2` extension for bounded retries. See the [Russian specification](docs/nith-v0.ru.md) and [development checklist](docs/roadmap.ru.md).

```sh
make check
build/nith check examples/minimal.nith
build/nith compile examples/minimal.nith build/demo
build/ninit --check build/demo
build/nith diff examples/minimal.nith tests/guest.nith
build/nith plan examples/minimal.nith tests/guest.nith
```

Use a fresh destination directory for each compile. The two-file preview assumes a converged old generation. Use `nith plan --socket PATH NEW` for a [live snapshot](docs/runtime.ru.md) including expiring operator overrides. Use a [private manager](docs/apply.ru.md) for journaled apply, recovery and rollback. The test manager runs trusted programs with the permissions of its owner. No host activation command is provided. Nith supports [locked package references](docs/packages.ru.md) and [export to dinit](docs/dinit.ru.md). The Nix build below still packages the original manager on its own.

Run `make nith-vm-test apply-vm-test` with the same kernel and static BusyBox described below. An optional `ENGINE=/path/to/nixith-policy` compares the guest plan against Rattle. Run `make check-verified ENGINE=/path/to/nixith-policy` to check dispatch, rank constraints and a finite set of offline transitions. Build the policy executable in the NixithOS checkout with `nix-build --no-out-link -A verified.engine`.

## Build and test

On x86-64 Linux, use a recent stable Rust compiler, a C compiler, GNU Make and Python 3. No Cargo registry downloads are needed.

```sh
make
make check
```

The outputs are `build/ninit`, `build/ninitctl` and `build/nith`. The test uses an ordinary child process with a private control socket and a temporary plan. It exercises plan validation, start, stop, restart, rescan and shutdown. It leaves the host init alone.

With Nix and a configured `<nixpkgs>`, run `nix-build`. The result provides the same two commands under `result/bin`. The [package directory](ninit) is mirrored in [NixithOS](https://github.com/YoungEscapist/nixithos/tree/main/pkgs/ninit) for offline builds.

## Boot a diskless guest

Use QEMU for x86-64, GNU cpio, ldd, a static BusyBox and an x86-64 kernel with initramfs support. The test builds a temporary initramfs, starts ninit as PID 1 and checks service ordering, failure handling, logging, readiness and final cleanup. KVM is optional.

```sh
KERNEL=/path/to/bzImage BUSYBOX=/path/to/static-busybox make vm-test
```

The expected markers are `NINIT-BOOT-OK` and `NINIT-FINAL-OK`. The test deliberately fails one prerequisite and verifies that the dependent never runs. Set `QEMU` to override the emulator path. The default test uses a fixed dispatch fixture. Set `ENGINE` to the NixithOS `verified.engine` executable (`nixith-policy`) to generate the tables with [verify.py](ninit/verify.py).

## System integration

Try this in a VM first. A full NixithOS system provides the service compiler, policy checks, service wrappers, socket activation and user service managers. For that setup see the [NixithOS guide](https://github.com/YoungEscapist/nixithos/blob/main/docs/ninit.md).

* PID 1 reads `plan` and `dispatch` from `/run/units/.db/ninit`. The [VM fixture](tests/pid1.py) demonstrates the versioned, NUL-separated job format. Only use trusted plans. Jobs execute with the manager's privileges.
* Check a generated plan directory with `ninit --check DIR`. The production compiler also generates a `changes` table for switching generations.
* The default control socket is `/run/ninitctl`. Use `ninitctl list` or `ninitctl status multi-user.target` with appropriate privileges. A running manager can reload the plan with `ninitctl rescan`.
* Keep a known working boot entry. Changing the PID 1 binary takes a reboot. The NixithOS module selects ninit with `nixithos.init = "ninit";`.

## License

[MIT](LICENSE). Extracted from the NixithOS project.
