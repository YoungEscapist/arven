#!/bin/sh
# Optional network check. Request only the known metadata names from the
# checked-in closure, not any URL supplied by an unverified response.
set -eu
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for fixture in tests/fixtures/ripgrep/*.narinfo; do
    file=${fixture##*/}
    curl -q --fail --silent --show-error --max-time 30 --max-filesize 65536 \
        "https://cache.nixos.org/$file" --output "$tmp/$file"
done
set -- --index catalog/small.tsv --key tests/fixtures/demo.pub \
    --signature tests/fixtures/demo.sig --system x86_64-linux ripgrep
target/release/nit lock "$@" > "$tmp/lock"
target/release/nit closure --lock "$tmp/lock" --metadata "$tmp" "$@"
