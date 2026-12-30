# The same release and source snapshot as nixith-verified.
: "${RATTLE_STORE:=/nix/store}"
: "${RATTLE_COMPILER:=$RATTLE_STORE/3w1idgxnpdxkjxn8dxb6pbz96rayxikd-rattle-compiler}"
: "${RATTLE_SOURCE:=$RATTLE_STORE/n5xxmb2mr4njyiicbdkv3s6lig9mh11r-rattle-source}"

if [[ ! -x $RATTLE_COMPILER || ! -f $RATTLE_SOURCE/rattle/bootstrap/steps.sh ]]; then
    echo "Expected pinned Rattle toolchain. Set RATTLE_COMPILER and RATTLE_SOURCE." >&2
    exit 1
fi

compiler=$(realpath -- "$RATTLE_COMPILER")
tree=$(realpath -- "$RATTLE_SOURCE")
expected_compiler=f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0
printf '%s  %s\n' "$expected_compiler" "$compiler" | sha256sum --check --status
expected_tree=sha256-vP0nbrTQ+sGUjBq2HPUCi1hbwbjXNOz4GeM5JCItBHo=
if [[ $(nix --extra-experimental-features nix-command hash path "$tree") != "$expected_tree" ]]; then
    echo "Rattle source hash differs from the pinned snapshot." >&2
    exit 1
fi
