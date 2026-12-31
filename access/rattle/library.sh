#!/usr/bin/env bash
# Build the in-process witness for the disposable ninit service guest.
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
out=${1:?Usage: bash access/rattle/library.sh OUTPUT}
case "$out" in /*) ;; *) out=$PWD/$out ;; esac
source "$src/toolchain.sh"
mkdir -p -- "$(dirname -- "$out")"
work=$(mktemp -d "$(dirname -- "$out")/.nixith-witness.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
(
    cd "$tree/rattle"
    source bootstrap/steps.sh
    compile "$compiler" "$work" library/std
)
cd "$work"
args=(--library-crates core,os,access,heap,global,alloc,std --crate-name nx_checks)
deps=()
for lib in core std; do
    deps+=(--interface "$lib.interface" --codegen-interface "$lib.codegen-interface")
done
objects=(core.object os.object access.object heap.object global.object alloc.object std.object paired.object)
"$compiler" object "${args[@]}" --output paired.object --baseline "${deps[@]}" "$src/paired.rt"
"$compiler" imports "${args[@]}" --output exports.o "${objects[@]}"
"${CC:-cc}" -shared -Wl,-z,now,-z,nodelete,-z,relro,-soname,libnx_policy.so -o image.so exports.o -pthread
# Rattle's contract proofs are checked separately by prove.sh. A joined
# foreign ELF image has no end-to-end proof. These three calls use no heap.
"$compiler" link --unproved "${args[@]}" --table-space 1048576 --output libnx_policy.so --image image.so "${objects[@]}"
test "$(patchelf --print-soname libnx_policy.so)" = libnx_policy.so
chmod 755 libnx_policy.so
mv -T -- libnx_policy.so "$out"
