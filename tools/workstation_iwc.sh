#!/usr/bin/env bash
# Run after sourcing build/local-env.sh. Reuse an existing private tmpfs
# build directory with IWC_CACHE=/dev/shm/nixith-iwc.<suffix>.
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/.." && pwd)
export TMPDIR=/dev/shm
: "${IWC_CACHE:=$(mktemp -d /dev/shm/nixith-iwc.XXXXXXXX)}"
cd "$IWC_CACHE"
[[ $PWD == /dev/shm/* && -O . && $(stat -c %a .) == 700 ]]
echo "IWC cache: $PWD"
exec 9>build.lock
flock 9

drv=/nix/store/n50sax636qlmidl4pi2ljhv24gwdw71n-iwc-0.4.0.drv
nix --extra-experimental-features nix-command --offline derivation show "$drv" >iwc.drv.json
read -r source_dir inputs < <(python3 - <<\PY
import json
with open("iwc.drv.json") as data:
    env = next(iter(json.load(data)["derivations"].values()))["env"]
print(env["src"], env["buildInputs"])
PY
)

# Pinned compressed NAR for clang-21.1.8-lib from cache.nixos.org.
clang=/nix/store/xixmdr4184bgrb5jjp4a1wi0j0phslam-clang-21.1.8-lib
if [[ ! -f $clang/lib/libclang.so ]]; then
    clang=$PWD/clang
    if [[ ! -f $clang/lib/libclang.so ]]; then
        url=https://cache.nixos.org/nar/0lcr2gaszbw9b56hag8vn8hs0pnpr1bda6x6d4cjsynf46hlxvi8.nar.zst
        if [[ ! -f clang.nar.zst ]]; then
            curl -fsS --retry 3 "$url" -o clang.part
            mv clang.part clang.nar.zst
        fi
        echo "222c0b989ff68832adf309211bcf34d7eca81d23e5774de8505c1086c21483dd  clang.nar.zst" | sha256sum -c -
        unpack=$(mktemp -d "$PWD/unpack.XXXXXXXX")
        zstd -dc clang.nar.zst | nix-store --restore "$unpack/clang"
        mv "$unpack/clang" "$clang"
        rmdir "$unpack"
    fi
fi
export LIBCLANG_PATH=$clang/lib
export CARGO_HOME=$PWD/cargo
export PATH=/nix/store/pwb58krz8i9lh9dhgi3nzp046abawapl-pkg-config-wrapper-0.29.2/bin:$(dirname "$WAYLAND_SCANNER"):$PATH
unset RUSTFLAGS
udev=/nix/store/6kbrsk17rg58gkjwhxwi902m1jgg94kz-systemd-minimal-libs-262.2-dev
glibc=/nix/store/7669nqi1z4wx0srfysq2zfwbk99rz7m4-glibc-2.44-57-dev
export BINDGEN_EXTRA_CLANG_ARGS="-I$udev/include -isystem $(gcc -print-file-name=include) -isystem $glibc/include"
export PKG_CONFIG_PATH=$(for p in $inputs "$udev"; do
    echo "$p/lib/pkgconfig:$p/share/pkgconfig"
done | paste -sd:)

# Keep Cargo's target directory across patch changes.
work=$(mktemp -d "$PWD/source.XXXXXXXX")
cp -R "$source_dir/." "$work/"
chmod -R u+w "$work"
patch -d "$work" -p1 --fuzz=0 <"$root/desktop/iwc-workstation.patch"
mkdir -p src
cp -R "$work/." src/
rm -rf "$work"
cd src
cargo fetch --locked --target x86_64-unknown-linux-gnu --offline || cargo fetch --locked --target x86_64-unknown-linux-gnu
cargo build --release --locked --offline -j4
output=$root/build/workstation-iwc
install -Dm755 target/release/iwc "$output.tmp.$$"
mv -f "$output.tmp.$$" "$output"
