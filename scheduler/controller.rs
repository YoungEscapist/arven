//! A bounded, guest-only owner of one unpinned BPF struct_ops link.
use std::ffi::{c_char, c_int, c_void, CStr};
use std::fs;
use std::io::{self, Write};
use std::ptr;
use std::thread;
use std::time::{Duration, Instant};

const BPF: &[u8] = include_bytes!(env!("SCHED_OBJECT"));
const STATE: &str = "/sys/kernel/sched_ext/state";
const OPS: &str = "/sys/kernel/sched_ext/root/ops";

#[link(name = "bpf")]
unsafe extern "C" {
    fn bpf_object__open_mem(data: *const u8, size: usize, opts: *const c_void) -> *mut c_void;
    fn bpf_object__load(obj: *mut c_void) -> c_int;
    fn bpf_object__find_map_by_name(obj: *const c_void, name: *const c_char) -> *mut c_void;
    fn bpf_object__close(obj: *mut c_void);
    fn bpf_map__attach_struct_ops(map: *const c_void) -> *mut c_void;
    fn bpf_link__destroy(link: *mut c_void) -> c_int;
    fn bpf_map__lookup_elem(
        map: *const c_void,
        key: *const u32,
        key_size: usize,
        value: *mut Counters,
        value_size: usize,
        flags: u64,
    ) -> c_int;
}

#[repr(C)]
#[derive(Default)]
struct Counters {
    sparse: u64,
    busy: u64,
    saturated: u64,
    wakeups: u64,
    missing: u64,
    background: u64,
    normal: u64,
    interactive: u64,
    task100: u64,
    promoted: u64,
    throttled: u64,
    preempt_requests: u64,
    next_wake: [u64; 2],
}

fn sysfs(path: &str) -> io::Result<String> {
    Ok(fs::read_to_string(path)?.trim().to_owned())
}

fn require(condition: bool, message: &str) -> io::Result<()> {
    condition
        .then_some(())
        .ok_or_else(|| io::Error::other(message))
}

fn preflight() -> io::Result<()> {
    // All checks precede any call to libbpf. This prototype belongs in the
    // specific test guest only. These tripwires do not authenticate a VM.
    require(
        sysfs("/proc/cmdline")?
            .split_whitespace()
            .any(|s| s == "nixith.scx=guest-test")
            && sysfs("/sys/class/dmi/id/product_name")? == "NixithSchedulerVM"
            && sysfs("/proc/1/comm")? == "ninit"
            && sysfs("/proc/sys/kernel/osrelease")?.starts_with("7.4.")
            && sysfs("/sys/devices/system/cpu/online")? == "0-1"
            && fs::metadata("/sys/kernel/btf/vmlinux")?.len() > 0,
        "expected the isolated Linux 7.4 NixithOS sched_ext test VM",
    )?;
    require(
        sysfs(STATE)? == "disabled",
        "refusing to replace another scheduler",
    )
}

struct Object(*mut c_void);

impl Drop for Object {
    fn drop(&mut self) {
        // SAFETY: owns a successful open_mem handle, released once.
        unsafe { bpf_object__close(self.0) };
    }
}

struct Link<'a>(*mut c_void, &'a Object);

impl Drop for Link<'_> {
    fn drop(&mut self) {
        // SAFETY: owns a successful unpinned link, released before Object.
        unsafe { bpf_link__destroy(self.0) };
    }
}

fn status(result: c_int) -> io::Result<()> {
    if result < 0 {
        Err(io::Error::from_raw_os_error(-result))
    } else {
        Ok(())
    }
}

impl Object {
    fn open() -> io::Result<Self> {
        // SAFETY: immutable bytes are embedded and live for the lifetime of the program.
        let ptr = unsafe { bpf_object__open_mem(BPF.as_ptr(), BPF.len(), ptr::null()) };
        if ptr.is_null() {
            return Err(io::Error::last_os_error());
        }
        let obj = Object(ptr);
        // SAFETY: valid open object, uniquely held here.
        status(unsafe { bpf_object__load(obj.0) })?;
        Ok(obj)
    }

    fn map(&self, name: &CStr) -> io::Result<*mut c_void> {
        // SAFETY: NUL-terminated name and object live for the call.
        let map = unsafe { bpf_object__find_map_by_name(self.0, name.as_ptr()) };
        if map.is_null() {
            return Err(io::Error::other(format!("missing map {name:?}")));
        }
        Ok(map)
    }

    fn attach(&self) -> io::Result<Link<'_>> {
        let map = self.map(c"nixith_ops")?;
        // SAFETY: self owns the struct_ops map and outlives the returned link.
        let ptr = unsafe { bpf_map__attach_struct_ops(map) };
        if ptr.is_null() {
            return Err(io::Error::last_os_error());
        }
        Ok(Link(ptr, self))
    }
}

impl Link<'_> {
    fn read(&self) -> io::Result<Counters> {
        let map = self.1.map(c".bss")?;
        let mut counters = Counters::default();
        let key = 0u32;
        // SAFETY: typed storage has the same layout as the BPF counters.
        // libbpf checks both lengths against the map specification.
        status(unsafe {
            bpf_map__lookup_elem(
                map,
                &key,
                size_of::<u32>(),
                &mut counters,
                size_of::<Counters>(),
                0,
            )
        })?;
        Ok(counters)
    }
}

fn run() -> io::Result<()> {
    preflight()?;
    let obj = Object::open()?;
    let link = obj.attach()?;
    require(
        sysfs(STATE)? == "enabled" && sysfs(OPS)? == "nixith_test",
        "attach failed",
    )?;
    println!("NIXITH-SCHED-ATTACHED");
    io::stdout().flush()?;
    let end = Instant::now() + Duration::from_secs(8);
    while Instant::now() < end && !std::path::Path::new("/run/scx-stop").try_exists()? {
        thread::sleep(Duration::from_millis(50));
        require(sysfs(STATE)? == "enabled", "unexpected scheduler exit")?;
    }
    let c = link.read()?;
    println!(
        "NIXITH-SCHED-COUNTERS sparse={} busy={} saturated={} wakeups={} missing={}",
        c.sparse, c.busy, c.saturated, c.wakeups, c.missing
    );
    println!(
        "NIXITH-SCHED-CLASSES background={} normal={} interactive={} task100={}",
        c.background, c.normal, c.interactive, c.task100
    );
    println!(
        "NIXITH-SCHED-WAKE promoted={} throttled={} preempt_requests={}",
        c.promoted, c.throttled, c.preempt_requests
    );
    drop(link);
    drop(obj);
    Ok(())
}

fn main() -> io::Result<()> {
    run()
}
