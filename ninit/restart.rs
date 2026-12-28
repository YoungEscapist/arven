//! Shared by the standalone Nith compiler and ninit's plan decoder. This
//! module is deliberately independent of the runtime and the CLI.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct RestartPolicy {
    pub delay_ms: u32,
    pub limit: u32,
    pub window_ms: u32,
}

impl Default for RestartPolicy {
    fn default() -> Self {
        Self {
            delay_ms: 1000,
            limit: 3,
            window_ms: 30_000,
        }
    }
}

impl RestartPolicy {
    pub fn valid(self) -> bool {
        (1..=1000).contains(&self.limit)
            && (1..i32::MAX as u32).contains(&self.delay_ms)
            && (1..i32::MAX as u32).contains(&self.window_ms)
    }

    pub fn fields(policy: Option<Self>) -> [u32; 3] {
        policy.map_or([0; 3], |p| [p.delay_ms, p.limit, p.window_ms])
    }
}
