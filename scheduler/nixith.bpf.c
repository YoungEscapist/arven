// SPDX-License-Identifier: GPL-2.0-only
// Test-only Linux 7.4 scheduler for NixithOS. No host attach path.
typedef unsigned long long u64;
typedef unsigned int u32;
typedef int s32;
typedef _Bool bool;

#define SEC(name) __attribute__((section(name), used))
#define KSYM __attribute__((section(".ksyms")))

struct task_struct;
extern s32 scx_bpf_dsq_nr_queued(u64 id) KSYM;
extern bool scx_bpf_dsq_insert___v2(struct task_struct *p, u64 id, u64 slice, u64 flags) KSYM;

// libbpf matches struct_ops members to the running kernel's BTF by name.
// Only enqueue is overridden. CPU selection and idle placement stay in-kernel.
struct sched_ext_ops {
    void (*enqueue)(struct task_struct *, u64);
    u32 timeout_ms;
    char name[128];
};

#define SCX_DSQ_GLOBAL 0x8000000000000001ULL
#define SCX_ENQ_WAKEUP 1ULL

// Shared with Counters in controller.rs. Count dispatch decisions, not runtime.
struct counters {
    u64 sparse, busy, saturated, wakeups, rejected;
} stats;

SEC("struct_ops/nixith_enqueue")
int nixith_enqueue(u64 *ctx)
{
    struct task_struct *p = (struct task_struct *)ctx[0];
    u64 flags = ctx[1];
    s32 waiting = scx_bpf_dsq_nr_queued(SCX_DSQ_GLOBAL);
    u64 slice;

    // Avoid long delays behind batches of runnable work. Give a fresh
    // wakeup a short first burst without jumping the queue.
    if (waiting >= 4) {
        slice = 1000000;
        __sync_fetch_and_add(&stats.saturated, 1);
    } else if (waiting >= 1) {
        slice = 2500000;
        __sync_fetch_and_add(&stats.busy, 1);
    } else {
        slice = 5000000;
        __sync_fetch_and_add(&stats.sparse, 1);
    }
    if (flags & SCX_ENQ_WAKEUP) {
        if (slice > 1500000)
            slice = 1500000;
        __sync_fetch_and_add(&stats.wakeups, 1);
    }
    if (!scx_bpf_dsq_insert___v2(p, SCX_DSQ_GLOBAL, slice, flags))
        __sync_fetch_and_add(&stats.rejected, 1);
    return 0;
}

SEC(".struct_ops.link")
struct sched_ext_ops nixith_ops = {
    .enqueue = (void *)nixith_enqueue,
    .timeout_ms = 2500,
    .name = "nixith_test",
};

char nixith_license[] SEC("license") = "GPL";
