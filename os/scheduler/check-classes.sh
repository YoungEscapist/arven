# Sourced by check-guest.sh only in a dedicated guest with workload.nith.
test "${base-}" = /sys/kernel/sched_ext || exit 1
test "$(cat /sys/class/dmi/id/product_name)" = NixithSchedulerVM || exit 1
test -f /sys/fs/cgroup/cgroup.controllers
svc start batch
svc start regular
svc start ui

# Identify groups by the PID for each declaration, never by scanning for
# weights. Otherwise switching two workload names would pass the experiment.
group_for() {
    leader=$(busybox awk -v unit="$1" '$1 == unit && $2 == "up" {print $3}' /run/services)
    test "$leader" -gt 1 || return 1
    member=$(cat "/proc/$leader/cgroup") || return 1
    echo "$member" | busybox grep -Eq '^0::/ninit\.[0-9]+$' || return 1
    dir=/sys/fs/cgroup/${member##*/}
    busybox grep -qx "$leader" "$dir/cgroup.procs" || return 1
    actual=$(cat "$dir/cpu.weight") || return 1
    if test "$actual" != "$2"; then
        echo "Unexpected cpu.weight for $1, got $actual, expected $2" >&2
        return 1
    fi
    echo "$dir"
}

usage() {
    busybox awk '$1 == "usage_usec" {print $2}' "$1/cpu.stat"
}

sample() {
    busybox sleep 0.1
    for task in $pids; do
        busybox awk '{if ($19 != 0) exit 1; print $14 + $15}' "/proc/$task/stat" > "/run/before-$task"
    done
    low_start=$(usage "$2")
    mid_start=$(usage "$3")
    high_start=$(usage "$4")
    busybox sleep 0.8
    low=$(($(usage "$2") - low_start))
    mid=$(($(usage "$3") - mid_start))
    high=$(($(usage "$4") - high_start))
    echo "NIXITH-CPU-US $1 background=$low normal=$mid interactive=$high"
    for task in $pids; do
        after=$(busybox awk '{if ($19 != 0) exit 1; print $14 + $15}' "/proc/$task/stat")
        test "$after" -gt "$(cat /run/before-$task)"
    done
    for dir in "$batch" "$regular" "$ui"; do
        test "$(busybox sort -n "$dir/cgroup.procs")" = "$(cat "/run/${dir##*/}")"
    done
    test "$(cat "$base/state")" = enabled
}

svc snapshot > /run/services
batch=$(group_for batch 25)
regular=$(group_for regular 100)
ui=$(group_for ui 400)
pids=
for dir in "$batch" "$regular" "$ui"; do
    workers=$(busybox sort -n "$dir/cgroup.procs")
    test "$(echo "$workers" | busybox wc -l)" = 3
    echo "$workers" > "/run/${dir##*/}"
    for task in $workers; do
        test "$(cat "/proc/$task/cgroup")" = "0::/${dir##*/}"
        busybox grep -Eq '^Uid:[[:space:]]+45701[[:space:]]+45701[[:space:]]' "/proc/$task/status"
    done
    pids="$pids $workers"
done

busybox rm -f /run/scx-stop
LD_LIBRARY_PATH=/scx/lib /scx/controller >/run/controller.log 2>&1 &
pid=$!
until_state enabled
test "$(cat "$base/root/ops")" = nixith_test
test "$(cat "$base/switch_all")" = 1
sample initial "$batch" "$regular" "$ui"
# Keep the processes, code, priority and group membership unchanged.
echo 400 > "$batch/cpu.weight"
echo 25 > "$ui/cpu.weight"
test "$(cat "$batch/cpu.weight")" = 400
test "$(cat "$regular/cpu.weight")" = 100
test "$(cat "$ui/cpu.weight")" = 25
sample swapped "$ui" "$regular" "$batch"
check_events
svc stop batch
svc stop regular
svc stop ui
: > /run/scx-stop
wait "$pid"
cat /run/controller.log
until_state disabled
test ! -f "$base/root/ops"
test "$(cat "$base/switch_all")" = 0
test "$(cat "$base/enable_seq")" = 3
for dir in "$batch" "$regular" "$ui"; do
    test ! -e "$dir"
done
echo NIXITH-CLASSES-OK
