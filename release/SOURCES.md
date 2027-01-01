# Sources for A New Chapter

The signed tag `v0.1.0-alpha.1` contains [the system](../os/), [arv](../arv/), [ninit and Rune](../ninit/) and the VM launcher sources. See the [build notes](BUILD.md) for system assembly. The repository keeps the inherited component histories and license notices. There is no single license covering every component.

## Companion downloads

[Verify](VERIFY.md) each file from [the release](https://github.com/YoungEscapist/arven/releases/tag/v0.1.0-alpha.1) before extracting it as an ordinary user. Use a separate empty directory for each archive. The three `sources-*.tar.zst` files have the prefix `Arven-Linux-0.1.0-alpha.1-`.

| Download | Contents |
| --- | --- |
| `linux-7.4.tar.xz` | Upstream Linux. The exact [configuration](kernel/x86_64.config), [relink manifest](kernel/KERNEL.json), [profile and tools](../os/kernel/kernshuffle/) accompany the project. |
| `sources-build.tar.zst` | `nixpkgs/` at the [pinned revision](../arv/nixpkgs.json), plus selected recipes, notices, patches and build records in `recipes/`. GRUB 2.12 uses a different recipe from the pinned tree. |
| `sources-core.tar.zst` | `vendor-src/` with source, patches and dependency inputs for the bootloader, shell, utilities, compositor, runtime and OVMF. |
| `sources-runtime.tar.zst` | `runtime-src/` with additional libraries and data providers, and `catalog-src/` for the ten x86-64 catalog packages. |

Use `tar --zstd -xf FILE.tar.zst` with GNU tar and zstd. Each source inventory includes a README, `sources.tsv` with package paths and hashes, and `licenses.tsv` for selected notices. Retain the notices in the upstream sources. The two EDK II trees use Nix archives to preserve a symlink to `/opt/X11/include`. Follow the included restoration instructions in a disposable directory.

## Scope of the inventory

- The core inventory has 190 records. The combined IWC Cargo vendor output was unavailable. Its 48 locked crates are provided individually.
- The runtime inventory lists 138 inputs across 77 component labels. Its README identifies replacements from matching versions when the original derivations were unavailable.
- For fzf, hyperfine and micro the catalog inventory uses the pinned package recipes. The other seven catalog entries were matched to local derivations.
- The Linux archive digest is `59e4a4492710120c2bbbb4308a230137d40e5c3addfda656ef443153f02c5db6`. The Nixpkgs NAR hash is `sha256-vJFigjmXHH8iHNqF5rExgZeRZktXNgyxaGLo+jFnY28=`.

The archives document the recovered inputs. They do not constitute a complete offline build environment. The release uses a prepared terminal profile and a local toolchain. An independent rebuild of every upstream binary is still outstanding.
