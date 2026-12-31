#!/usr/bin/env bash
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
source "$src/../../../../access/rattle/toolchain.sh"

work=$(mktemp -d "${TMPDIR:-/tmp}/nit-variant-rattle.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT

(
    cd "$tree/rattle"
    source bootstrap/steps.sh
    write_call_table "$work/table/src"

    logic=(--threads 6 --logic-hashes "$work/hashes")
    libraries=$(sed -En '/name = "(compiler_logic|stated_logic|logic)"/,/^\)/ s|.*"//(.*)": "(.*)",|\1 \2|p' bazel/BUILD.bazel |
        sed 's|^antt:std|antt/lib|;s|^antt:native|antt/lib/native|;s|^antt:reals|antt/lib/reals|;s|^antt:text|antt/lib/native-text|;s|^antt:|antt/port/|')
    while read -r dir name; do
        library=$PWD/$dir/src
        if [[ $name == RattleCallTable ]]; then library=$work/table/src; fi
        files=$(find -L "$library" -name '*.antt' -printf '%P\n' | sort)
        mapfile -t modules <<< "$files"
        bash bazel/hash_library.sh "$name" "$library" "${modules[@]}" >> "$work/hashes"
        logic+=(--logic "$name=$library")
    done <<< "$libraries"
    "$compiler" logic --crate-name checked_logic --output "$work/logic" "${logic[@]}"
    logic+=(--checked-logic "$work/logic")

    prove() {
        "$compiler" theorem --crate-name variant_selection --output "$work/$1.theorem" "${logic[@]}" \
            --antt "Lib.antt=$src/Lib.antt" "$2"
    }
    prove selection "$src/selection.rt"
    test -s "$work/selection.theorem"

    # The mutant accepts both outputs when flag selects the alternate.
    sed 's/if !base && alt {/if alt {/' "$src/selection.rt" > "$work/broken.rt"
    if cmp -s "$src/selection.rt" "$work/broken.rt" ||
       prove broken "$work/broken.rt" > "$work/broken.log" 2>&1; then
        echo "Expected the variant accepting both outputs to fail verification." >&2
        exit 1
    fi
    grep -q 'valid-ensures-selected' "$work/broken.log" || { cat "$work/broken.log" >&2; exit 1; }
)
echo "PASS Rattle variant selection theorem and negative control"
