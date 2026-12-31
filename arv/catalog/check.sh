#!/bin/sh
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
nix --extra-experimental-features nix-command eval \
    --option allow-import-from-derivation false --raw --file generate.nix > "$tmp"
cmp small.tsv "$tmp"
