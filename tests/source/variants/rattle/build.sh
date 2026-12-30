#!/usr/bin/env bash
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
out=$(realpath -m -- "${1:?Usage: bash tests/source/variants/rattle/build.sh OUTPUT}")
source "$src/../../../../access/rattle/toolchain.sh"

work=$(mktemp -d "${TMPDIR:-/tmp}/nit-variant-rattle.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

(
    cd "$tree/rattle"
    source bootstrap/steps.sh
    compile "$compiler" "$work" library/std
)

cd "$work"
args=(--library-crates core,os,access,heap,global,alloc,std --crate-name variant_oracle)
deps=()
for lib in core std; do
    deps+=(--interface "$lib.interface" --codegen-interface "$lib.codegen-interface")
done
objects=(core.object os.object access.object heap.object global.object alloc.object std.object oracle.object)
"$compiler" object "${args[@]}" --output oracle.object --baseline "${deps[@]}" "$src/main.rt"
"$compiler" imports "${args[@]}" --output oracle.o "${objects[@]}"
cc oracle.o -o oracle.image -pthread
"$compiler" link --unproved "${args[@]}" --output oracle --image oracle.image "${objects[@]}"
chmod +x oracle
mkdir -p -- "$(dirname -- "$out")"
mv -T -- oracle "$out"
