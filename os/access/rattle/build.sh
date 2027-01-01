#!/usr/bin/env bash
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
out=$(realpath -m -- "${1:?Usage: bash access/rattle/build.sh OUTPUT}")
source "$src/toolchain.sh"

work=$(mktemp -d "${TMPDIR:-/tmp}/nixith-access-rattle.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

(
    cd "$tree/rattle"
    source bootstrap/steps.sh
    compile "$compiler" "$work" library/std
)

cd "$work"
# Rattle records the source argument in the binary. Keep it relative even
# when the checkout lives in a developer's home directory.
cp "$src/main.rt" "$src/policy.rt" .
args=(--library-crates core,os,access,heap,global,alloc,std --crate-name access_oracle)
deps=()
for lib in core std; do
    deps+=(--interface "$lib.interface" --codegen-interface "$lib.codegen-interface")
done
objects=(core.object os.object access.object heap.object global.object alloc.object std.object oracle.object)
"$compiler" object "${args[@]}" --output oracle.object --baseline "${deps[@]}" main.rt
"$compiler" imports "${args[@]}" --output oracle.o "${objects[@]}"
cc oracle.o -o oracle.image -pthread
"$compiler" link --unproved "${args[@]}" --output oracle --image oracle.image "${objects[@]}"
chmod +x oracle
mkdir -p -- "$(dirname -- "$out")"
mv -T -- oracle "$out"
