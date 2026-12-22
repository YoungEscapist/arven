# ninit

Experimental Linux PID 1 and service manager used by [NixithOS](https://github.com/YoungEscapist/nixithos). The manager runs a precompiled dependency graph, waits for service readiness, reaps children and stops dependents before their prerequisites. Rust handles scheduling and control requests. A small C adapter provides the Linux signal, epoll and process interfaces.

## Build and test

On x86-64 Linux, use a recent stable Rust compiler, a C compiler, GNU Make and Python 3. No Cargo registry downloads are needed.

```sh
make
make check
```

The outputs are `build/ninit` and `build/ninitctl`. The test uses an ordinary child process with a private control socket and a temporary plan. It exercises plan validation, start, stop, restart, rescan and shutdown. It leaves the host init alone.

With Nix and a configured `<nixpkgs>`, run `nix-build`. The result provides the same two commands under `result/bin`. The [package directory](ninit) is mirrored in [NixithOS](https://github.com/YoungEscapist/nixithos/tree/main/pkgs/ninit) for offline builds.

## Boot a diskless guest

Use QEMU for x86-64, GNU cpio, ldd, a static BusyBox and an x86-64 kernel with initramfs support. The test builds a temporary initramfs, starts ninit as PID 1 and checks service ordering, failure handling, logging, readiness and final cleanup. KVM is optional.

```sh
KERNEL=/path/to/bzImage BUSYBOX=/path/to/static-busybox make vm-test
```

The expected markers are `NINIT-BOOT-OK` and `NINIT-FINAL-OK`. The test deliberately fails one prerequisite and verifies that the dependent never runs. Set `QEMU` to override the emulator path. The default test uses a fixed dispatch fixture. Set `ENGINE` to a NixithOS `nixith-verified` executable to generate the tables with [verify.py](ninit/verify.py).

## System integration

Try this in a VM first. A full NixithOS system provides the service compiler, policy checks, service wrappers, socket activation and user service managers. For that setup see the [NixithOS guide](https://github.com/YoungEscapist/nixithos/blob/main/docs/ninit.md).

* PID 1 reads `plan` and `dispatch` from `/run/units/.db/ninit`. The [VM fixture](tests/pid1.py) demonstrates the versioned, NUL-separated job format. Only use trusted plans. Jobs execute with the manager's privileges.
* Check a generated plan directory with `ninit --check DIR`. The production compiler also generates a `changes` table for switching generations.
* The default control socket is `/run/ninitctl`. Use `ninitctl list` or `ninitctl status multi-user.target` with appropriate privileges. A running manager can reload the plan with `ninitctl rescan`.
* Keep a known working boot entry. Changing the PID 1 binary takes a reboot. The NixithOS module selects ninit with `nixithos.init = "ninit";`.

## License

[MIT](LICENSE). Extracted from the NixithOS project.
