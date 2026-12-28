// SPDX-License-Identifier: GPL-2.0-only
// Test-only Linux 7.4 scheduler for NixithOS. No host attach path.
typedef unsigned long long u64;
typedef unsigned int u32;
typedef int s32;
typedef _Bool bool;

#define SEC(name) __attribute__((section(name), used))
#define KSYM __attribute__((section(".ksyms")))

// Minimal CO-RE projection for Linux 7.4. The per-task weight is derived
// from static priority. cpu.weight is stored separately in the task group.
#define CORE __attribute__((preserve_access_index))
struct scx_task_group { u32 weight; } CORE;
struct task_group { struct scx_task_group scx; } CORE;
struct sched_ext_entity { u32 weight; } CORE;
struct task_struct {
    struct task_group *sched_task_group;
    struct sched_ext_entity scx;
} CORE;
extern s32 scx_bpf_create_dsq(u64 id, s32 node) KSYM;
extern bool scx_bpf_dsq_move_to_local(u64 id) KSYM;
extern s32 scx_bpf_dsq_nr_queued(u64 id) KSYM;
extern void scx_bpf_dsq_insert(struct task_struct *p, u64 id, u64 slice, u64 flags) KSYM;

// libbpf matches struct_ops members to the running kernel's BTF by name.
// CPU selection and idle placement stay in-kernel.
struct sched_ext_ops {
    void (*enqueue)(struct task_struct *, u64);
    void (*dispatch)(s32, struct task_struct *);
    s32 (*init)(void);
    u32 timeout_ms;
    char name[128];
};

#define NIXITH_QUEUE 5ULL
#define SCX_ENQ_WAKEUP 1ULL

// Shared with Counters in controller.rs. Count dispatch decisions, not runtime.
struct counters {
    u64 sparse, busy, saturated, wakeups, missing;
    u64 background, normal, interactive, task100;
} stats;

static inline u64 class_slice(struct task_struct *p, u64 slice)
{
    struct task_group *group = p->sched_task_group;
    u32 weight = group ? group->scx.weight : 100;

    // Match Nith service classes. Unspecified or custom weights keep the
    // normal quantum. FIFO order and the [1, 5] ms bounds are preserved.
    if (weight == 25) {
        __sync_fetch_and_add(&stats.background, 1);
        slice /= 2;
    } else if (weight == 400) {
        __sync_fetch_and_add(&stats.interactive, 1);
        slice *= 2;
    } else {
        __sync_fetch_and_add(&stats.normal, 1);
        return slice;
    }
    if (p->scx.weight == 100)
        __sync_fetch_and_add(&stats.task100, 1);
    return slice > 5000000 ? 5000000 : slice;
}

SEC("struct_ops/nixith_enqueue")
int nixith_enqueue(u64 *ctx)
{
    struct task_struct *p = (struct task_struct *)ctx[0];
    u64 flags = ctx[1];
    s32 waiting = scx_bpf_dsq_nr_queued(NIXITH_QUEUE);
    u64 slice;

    // Avoid long delays behind batches of runnable work. Give a fresh
    // wakeup a short first burst without jumping the queue.
    if (waiting < 0)
        __sync_fetch_and_add(&stats.missing, 1);
    if (waiting >= 4) {
        slice = 2000000;
        __sync_fetch_and_add(&stats.saturated, 1);
    } else if (waiting >= 1) {
        slice = 3000000;
        __sync_fetch_and_add(&stats.busy, 1);
    } else {
        slice = 5000000;
        __sync_fetch_and_add(&stats.sparse, 1);
    }
    slice = class_slice(p, slice);
    if (flags & SCX_ENQ_WAKEUP) {
        if (slice > 1500000)
            slice = 1500000;
        __sync_fetch_and_add(&stats.wakeups, 1);
    }
    scx_bpf_dsq_insert(p, NIXITH_QUEUE, slice, flags);
    return 0;
}

SEC("struct_ops/nixith_dispatch")
int nixith_dispatch(u64 *ctx)
{
    (void)ctx;
    scx_bpf_dsq_move_to_local(NIXITH_QUEUE);
    return 0;
}

SEC("struct_ops.s/nixith_init")
int nixith_init(u64 *ctx)
{
    (void)ctx;
    return scx_bpf_create_dsq(NIXITH_QUEUE, -1);
}

SEC(".struct_ops.link")
struct sched_ext_ops nixith_ops = {
    .enqueue = (void *)nixith_enqueue,
    .dispatch = (void *)nixith_dispatch,
    .init = (void *)nixith_init,
    .timeout_ms = 2500,
    .name = "nixith_test",
};

char nixith_license[] SEC("license") = "GPL";
