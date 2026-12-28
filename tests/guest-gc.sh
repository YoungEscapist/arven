# Inlined into the disposable VM's PID 1. Do not execute as a host script.
set -eu
test "$$" = 1 || exit 1
stage=gc-generation
test "$(busybox uname -r | busybox cut -d. -f1-2)" = 7.4
test "$(busybox cat /sys/class/dmi/id/product_name)" = Nit-GC-Guest
nit switch --root /staged 2
expect() {
    count=$(busybox awk -F '\t' -v tag="$1" '$1 == tag {n++} END {print n+0}' /tmp/records)
    test "$count" = "$2" || { busybox cat /tmp/records; exit 1; }
}
collect() {
    nit gc --root /staged --guest-collect "$@" > /tmp/records
}
collect
expect keep 8
expect collected 0
test -d /staged/profiles/1
if collect --drop 2 2>/tmp/reason; then exit 1; fi
busybox grep -q 'active generation' /tmp/reason
if collect --drop 999 2>/tmp/reason; then exit 1; fi
busybox grep -q 'unknown generation' /tmp/reason
if nit gc --root /staged/ --guest-collect 2>/tmp/reason; then exit 1; fi
busybox grep -q 'disposable Linux' /tmp/reason
test "$(busybox readlink /staged/profile)" = profiles/2
echo NIT-GC-GENERATION-OK

# Nothing belonging to another application may be swept. A store item
# changed since installation aborts the operation before profile removal.
stage=gc-boundaries
rg=$(busybox awk -F '\t' '$1 ~ /-ripgrep-/ {print $1}' /tmp/closure)
pcre=$(busybox awk -F '\t' '$1 ~ /-pcre2-/ {print $1}' /tmp/closure)
test -n "$rg" && test -n "$pcre"
echo sentinel > /tmp/outside
busybox ln -s /tmp/outside /staged/nix/store/unregistered-link
busybox mkdir /staged/nix/store/unregistered-dir
echo keep > /staged/nix/store/unregistered-dir/file
busybox mv "/staged$rg" /tmp/original
busybox ln -s /tmp "/staged$rg"
if collect --drop 1 2>/tmp/reason; then exit 1; fi
busybox grep -q 'store item changed' /tmp/reason
test -d /staged/profiles/1
test -e /tmp/outside
busybox rm "/staged$rg"
busybox mkdir "/staged$rg"
echo other > "/staged$rg/unknown"
if collect --drop 1 2>/tmp/reason; then exit 1; fi
busybox grep -q 'store item changed' /tmp/reason
test "$(busybox cat "/staged$rg/unknown")" = other
test -d /staged/profiles/1
busybox rm "/staged$rg/unknown"
busybox rmdir "/staged$rg"
busybox mv /tmp/original "/staged$rg"
echo NIT-GC-BOUNDARIES-OK

# Start the real cached rg in a chroot. Its first matching line is a
# readiness handshake. The second line lets it exit after resumption.
stage=gc-start-worker
busybox mkfifo /tmp/input
exec 8<>/tmp/input
busybox chroot /staged /profiles/1/bin/rg --no-config -F --line-buffered -m 2 running - \
    <&8 8>&- > /tmp/matches &
worker=$!
printf 'running\n' >&8
i=0
while ! busybox grep -q '^running$' /tmp/matches; do
    i=$((i + 1))
    test "$i" -lt 100
    busybox sleep 0.02
done
test "$(busybox readlink "/proc/$worker/exe")" = "/staged$rg/bin/rg"
busybox grep -Fq '/staged/nix/store/' "/proc/$worker/maps"
stage=gc-unfrozen
if collect --drop 1 2>/tmp/reason; then exit 1; fi
busybox grep -q 'guest task is not stopped' /tmp/reason
test -d /staged/profiles/1
kill -STOP "$worker"
i=0
until busybox grep -q '^State:.*T (stopped)' "/proc/$worker/status"; do
    i=$((i + 1))
    test "$i" -lt 100
    busybox sleep 0.02
done
stage=gc-live-root
collect --drop 1
expect dropped 1
expect keep 8
expect collected 0
busybox awk -F '\t' -v rg="$rg" '$1=="pin" && $2==rg {a=1} END {exit !a}' /tmp/records
test ! -e /staged/profiles/1
test "$(busybox readlink /staged/profile)" = profiles/2
test -e "/staged$rg/bin/rg"
nit generations --root /staged > /tmp/gens
busybox awk -F '\t' '$1==2 && $3=="active" {a=1} END {exit !(a && NR==1)}' /tmp/gens
if nit rollback --root /staged 2>/tmp/reason; then exit 1; fi
busybox grep -q 'no such generation' /tmp/reason
kill -CONT "$worker"
printf 'running\n' >&8
wait "$worker"
exec 8>&-
test "$(busybox wc -l < /tmp/matches)" = 2
echo NIT-GC-LIVE-OK

# A descriptor held by PID 1 alone must retain that object and its
# dependencies even after the executable is gone. Nothing runs in chroot.
stage=gc-fd-root
file=$(busybox find "/staged$pcre/lib" -type f | busybox head -n 1)
test -n "$file"
exec 9<"$file"
collect
expect pin 1
expect keep 5
expect collected 3
busybox awk -F '\t' -v p="$pcre" '$1=="pin" && $2==p {a=1} END {exit !a}' /tmp/records
test -e "$file"
test ! -e "/staged$rg"
exec 9<&-
echo NIT-GC-FD-OK

stage=gc-final
collect
expect pin 0
expect collected 5
expect keep 0
while read -r path rest; do
    test ! -e "/staged$path" && test ! -L "/staged$path"
done < /tmp/closure
test -L /staged/nix/store/unregistered-link
test "$(busybox cat /tmp/outside)" = sentinel
test "$(busybox cat /staged/nix/store/unregistered-dir/file)" = keep
test "$(busybox readlink /staged/profile)" = profiles/2
test -d /staged/profiles/2/bin
test ! -s /staged/profiles/2/paths
collect
test ! -s /tmp/records
nit gc --root /staged --dry-run > /tmp/preview
test ! -s /tmp/preview
echo damaged >> /staged/.nit-guest-history
if collect 2>/tmp/reason; then exit 1; fi
busybox grep -q 'invalid guest history' /tmp/reason
test -d /staged/profiles/2/bin
echo NIT-GC-FINAL-OK
