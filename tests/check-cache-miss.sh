#!/bin/sh
# Offline integration test with the eight local archives prepared for QEMU.
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
source_cache=${ARCHIVES:-target/archives}
nit=${NIT:-target/release/nit}
set -- --index catalog/small.tsv --key tests/fixtures/demo.pub \
    --signature tests/fixtures/demo.sig --system x86_64-linux ripgrep
"$nit" lock "$@" > "$tmp/lock"
set -- --lock "$tmp/lock" --metadata tests/fixtures/ripgrep "$@"
"$nit" closure "$@" > "$tmp/closure"
mkdir -p "$tmp/cache/nar"
cut -f5 "$tmp/closure" | while IFS= read -r url; do
    cp "$source_cache/$url" "$tmp/cache/$url"
done

missing_archive() {
    role=$1
    path=$2
    shift 2
    url=$(awk -F '\t' -v path="$path" '$1 == path {print $5}' "$tmp/closure")
    test -n "$url"
    rm "$tmp/cache/$url"
    status=0
    "$nit" install --root "$tmp/image" --archives "$tmp/cache" "$@" \
        > "$tmp/stdout" 2> "$tmp/stderr" || status=$?
    cat "$tmp/stderr"
    test "$status" = 2
    grep -Fq "$role $path: local cache miss: cannot read archive $tmp/cache/$url:" "$tmp/stderr"
    test ! -s "$tmp/stdout"
    test ! -e "$tmp/image"
    test -z "$(find "$tmp" -name '.nit-install-*' -print)"
    cp "$source_cache/$url" "$tmp/cache/$url"
}

missing_archive root /nix/store/y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p-ripgrep-15.2.0 "$@"
missing_archive dependency /nix/store/i2fnvbk2zf0ja5aqqg18gygfkv001y9m-gcc-16.2.0-libgcc "$@"
"$nit" install --root "$tmp/image" --archives "$tmp/cache" "$@"
