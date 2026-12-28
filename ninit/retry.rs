//! Runtime state separate from Running, which is reset after every exit.
use crate::restart::RestartPolicy;
use std::collections::VecDeque;
use std::time::{Duration, Instant};

pub(super) struct Retry {
    pub policy: RestartPolicy,
    pub due: Option<Instant>,
    launches: VecDeque<Instant>,
}

impl Retry {
    pub fn new(policy: RestartPolicy) -> Self {
        Self {
            policy,
            due: None,
            launches: VecDeque::new(),
        }
    }

    /// Check the sliding window at the time of failure. Once exhausted,
    /// don't wake up and retry forever. A later manual start remains possible.
    pub fn request(&mut self, now: Instant) -> bool {
        let window = Duration::from_millis(self.policy.window_ms.into());
        while self
            .launches
            .front()
            .is_some_and(|&t| now.duration_since(t) >= window)
        {
            self.launches.pop_front();
        }
        if self.launches.len() >= self.policy.limit as usize {
            return false;
        }
        self.due = Some(now + Duration::from_millis(self.policy.delay_ms.into()));
        true
    }

    pub fn launched(&mut self) {
        if self.due.take().is_some() {
            self.launches.push_back(Instant::now());
        }
    }
}
