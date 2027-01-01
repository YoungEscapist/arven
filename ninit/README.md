# ninit

Experimental Linux PID 1 and service manager for [Arven Linux](../README.md). The manager starts a precompiled dependency graph, waits for service readiness, reaps children and stops dependents before their prerequisites. Rust handles scheduling and control requests. A small C adapter provides Linux signal, epoll and process interfaces.

The same source tree builds **Rune**, a Rust compiler for service and system descriptions. Its compatibility command is `nith`. The examples below use this name. PID 1 reads the generated files. It never evaluates Nith source. See the [Russian language guide](docs/nith-v0.ru.md) and [development checklist](docs/roadmap.ru.md).

## Build and preview a plan

On x86-64 Linux, use a recent stable Rust compiler, a C compiler, GNU Make and Python 3. No Cargo registry downloads are needed. Run the tests as an ordinary user for full coverage of user sessions.

```sh
make
make check
work=$(mktemp -d)
build/nith check examples/minimal.nith
build/nith compile examples/minimal.nith "$work/plan"
build/ninit --check "$work/plan"
build/nith diff examples/minimal.nith tests/guest.nith
build/nith plan examples/minimal.nith tests/guest.nith
```

The outputs are `build/ninit`, `build/ninitctl` and `build/nith`. Each compile requires a new destination. Previewing a plan does not run its commands. The two-file preview assumes all services selected by the old `boot` target are running. Use `build/nith plan --socket PATH NEW` for a [live snapshot](docs/runtime.ru.md) including time-limited operator overrides.

| Task | Entry point |
| --- | --- |
| Preview a [package list edit](docs/packages.ru.md#правка-списка-без-редактора) without writing the source | `build/nith packages FILE add NAME...` or `build/nith packages FILE remove NAME...` |
| Drop a name entirely from a personal draft | `build/nith packages --user FILE forget NAME...` |
| List required and optional programs in a [user profile](docs/packages.ru.md#личный-профиль) before creating `catalog.lock` | `build/nith requests --user FILE` |
| Print each program's name and `required` or `optional` in two tab-separated columns | `build/nith requests --user --roles FILE` |
| Export a [user profile](docs/packages.ru.md#личный-профиль) for x86-64 or ARM64 | `build/nith profile --system PLATFORM FILE NEW_DIR` |
| [Explain how a unit joins boot](docs/nith-v0.ru.md#почему-служба-запускается) | `build/nith why FILE UNIT` or `build/nith why --compiled PLAN UNIT` |
| [Edit direct boot requirements](docs/nith-v0.ru.md#изменить-автозапуск) without applying them | `build/nith autostart FILE (enable\|disable) NAME...` |
| [Read service PIDs](docs/nith-v0.ru.md#посмотреть-процессы-служб) from the live manager | `build/nith ps --socket PATH [NAME]` |
| Compile services and [locked package references](docs/packages.ru.md) | `build/nith compile FILE NEW_DIR` |
| Export the [portable dinit subset](docs/dinit.ru.md) | `build/nith dinit FILE NEW_DIR` |
| Export [settings, services, /etc and nit.lock](docs/system.ru.md) for a separate image builder | `build/nith system FILE NEW_DIR` |
| List requested [interactive uutils commands](docs/uutils.ru.md) | `build/nith uutils FILE` |
| Inspect a [system access proposal](docs/access.ru.md) without granting privileges | `build/nith access FILE` |
| Run a named [user session](docs/user.ru.md) | `build/ninit --user NAME` and `build/ninitctl --user NAME snapshot` |
| Try journaled apply, recovery and rollback | [Private manager walkthrough](docs/apply.ru.md) |

Use trusted plans. By default, jobs inherit the manager's privileges. A private control socket separates the experiment from the system manager. The programs themselves still have access to the caller's files. Journaled changes are available in `--sandbox-manager` and opt-in `--user NAME --generations` sessions. Ordinary PID 1 and fixed user sessions reject these transactions.

## Plan versions

The compiler selects the minimum version for the entire graph. The current manager accepts all five versions.

| First version | Supported features |
| --- | --- |
| `ninit-1` | Dependencies, process and oneshot commands, readiness on fd 3, timeouts, working directory and file logging |
| `ninit-2` | [Bounded retries](docs/restart.ru.md) |
| `ninit-3` | [UID, GID, supplementary groups and explicit environment](docs/credentials.ru.md) |
| `ninit-4` | [Isolation and CPU or memory limits](docs/isolation.ru.md), [UNIX listener on fd 4](docs/sockets.ru.md) |
| `ninit-5` | [Workload classes](docs/workload.ru.md) mapped to cgroup v2 CPU weights |

CPU and memory controls, including explicit workload classes, require PID 1 and a mounted cgroup v2 hierarchy. A manager-owned UNIX listener survives service restarts. A connection alone does not start a service.

## Tests

`make check` runs Rust and Python tests, including private managers with temporary plans, without replacing the host init. `make check-dinit` needs `dinit`, `dinit-check` and `dinitctl` on PATH. It runs a separate unprivileged instance.

`make check-verified ENGINE=/path/to/nixith-policy` checks dispatch, rank constraints and a finite set of offline transitions against Rattle. Build the policy executable in the NixithOS checkout with `nix-build --no-out-link -A verified.engine`. The current checks do not prove the correctness of all runtime transitions.

### Diskless guests on Linux 7.4.0

Provide an x86-64 Linux 7.4.0 bzImage with initramfs support, a static BusyBox, QEMU for x86-64, GNU cpio and ldd. The isolation and workload tests need cgroup v2 with CPU and memory controllers. The isolation and socket tests also need network namespaces. KVM is optional.

```sh
export KERNEL=/path/to/linux-7.4.0/bzImage
export BUSYBOX=/path/to/static-busybox
make vm-test nith-vm-test apply-vm-test
make credentials-vm-test isolation-vm-test workload-vm-test sockets-vm-test
```

`vm-test` uses a [handwritten fixture](tests/pid1.py), deliberately fails one prerequisite and checks that its dependent never runs. Look for `NINIT-BOOT-OK` and `NINIT-FINAL-OK`. The other targets exercise compiled Nith plans under PID 1. Set `QEMU` to override the emulator path. Set `ENGINE` to generate the fixture tables with [verify.py](ninit/verify.py) or to cross-check the compiled guest plan in `nith-vm-test`.

## System integration

System PID 1 reads `plan` and `dispatch` from `/run/units/.db/ninit`. Its control socket is `/run/ninitctl`. In a test VM, use `ninitctl list` or `ninitctl status boot`. The `rescan` command reloads compatible definitions. Changes to credentials, isolation, resource controls or endpoint paths require stopping the affected service first. Replacing PID 1 itself takes a reboot. Keep a working boot entry.

The separate [NixithOS guide](https://github.com/YoungEscapist/nixithos/blob/main/docs/ninit.md) describes the existing Nix integration, service wrappers and generation switching. With Nix and a configured `<nixpkgs>`, `nix-build` packages `ninit` and `ninitctl` under `result/bin`. Use Make for the standalone compiler. The [package directory](ninit) also has a [NixithOS counterpart](https://github.com/YoungEscapist/nixithos/tree/main/pkgs/ninit) for offline builds.

## License

[MIT](LICENSE). Extracted from the NixithOS project.
