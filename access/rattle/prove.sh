#!/usr/bin/env bash
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
source "$src/toolchain.sh"

work=$(mktemp -d "${TMPDIR:-/mnt/data}/nixith-access-rattle.XXXXXXXX")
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
        "$compiler" theorem --crate-name access_policy --output "$work/$1.theorem" "${logic[@]}" \
            --antt "Lib.antt=$src/Lib.antt" "$2"
    }
    prove policy "$src/policy.rt"
    test -s "$work/policy.theorem"

    sed 's/ || explicit_deny {/ {/' "$src/policy.rt" > "$work/broken.rt"
    if cmp -s "$src/policy.rt" "$work/broken.rt" ||
       prove broken "$work/broken.rt" > "$work/broken.log" 2>&1; then
        echo "Expected the policy variant that ignores explicit deny to fail verification." >&2
        exit 1
    fi
    grep -q 'decide-ensures-verdict' "$work/broken.log" || { cat "$work/broken.log" >&2; exit 1; }

    sed 's/ || !record_present || !record_equal {/ || !record_equal {/' "$src/policy.rt" > "$work/absent.rt"
    if cmp -s "$src/policy.rt" "$work/absent.rt" ||
       prove absent "$work/absent.rt" > "$work/absent.log" 2>&1; then
        echo "Expected the policy variant accepting two absent records to fail verification." >&2
        exit 1
    fi
    grep -q 'confirm-ensures-confirmed' "$work/absent.log" || { cat "$work/absent.log" >&2; exit 1; }

    sed 's/else if matched_deny {/else if matched_deny \&\& !matched_permit {/' "$src/policy.rt" > "$work/shadow.rt"
    if cmp -s "$src/policy.rt" "$work/shadow.rt" ||
       prove shadow "$work/shadow.rt" > "$work/shadow.log" 2>&1; then
        echo "Expected the review variant ignoring a deny beside a permit to fail verification." >&2
        exit 1
    fi
    grep -q 'review-ensures-reason' "$work/shadow.log" || { cat "$work/shadow.log" >&2; exit 1; }

    for mutation in starting owner; do
        case "$mutation" in
            starting) pattern='s/ || (recovering \&\& !retire) {/ {/' ;;
            owner) pattern='s/if !owner || /if /' ;;
        esac
        sed "$pattern" "$src/policy.rt" > "$work/$mutation.rt"
        if cmp -s "$src/policy.rt" "$work/$mutation.rt" ||
           prove "$mutation" "$work/$mutation.rt" > "$work/$mutation.log" 2>&1; then
            echo "Expected the $mutation snapshot variant to fail verification." >&2
            exit 1
        fi
        grep -q 'snapshot-ensures-observed' "$work/$mutation.log" || { cat "$work/$mutation.log" >&2; exit 1; }
    done
)
echo "PASS Rattle policy, review reason, final confirmation and snapshot theorems with five negative controls"
