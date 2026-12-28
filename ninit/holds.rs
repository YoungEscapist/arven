// Expiring operator overrides belong to the live manager. They are never
// written into the user's declarative generation.
use super::{Plan, Result, State};
use std::time::{Duration, Instant};

#[derive(Clone, Copy)]
pub(super) struct Hold {
    pub up: bool,
    until: Instant,
}

impl Plan {
    pub fn hold(&mut self, id: usize, duration: &str) -> Result<()> {
        let (digits, scale) = if let Some(ms) = duration.strip_suffix("ms") {
            (ms, 1)
        } else if let Some(seconds) = duration.strip_suffix('s') {
            (seconds, 1000)
        } else if let Some(minutes) = duration.strip_suffix('m') {
            (minutes, 60000)
        } else {
            return Err("hold duration needs ms, s or m".into());
        };
        let ms = digits
            .parse::<u64>()
            .ok()
            .and_then(|v| v.checked_mul(scale))
            .filter(|&v| (1..=86400000).contains(&v))
            .ok_or("hold duration must be in 1ms..24h")?;
        let job = &mut self.jobs[id];
        if job.run.restart || !matches!(job.state, State::Up | State::Down) {
            return Err("cannot hold a transitioning unit".into());
        }
        job.hold = Some(Hold {
            up: job.state == State::Up,
            until: Instant::now() + Duration::from_millis(ms),
        });
        self.revision.bump();
        Ok(())
    }

    pub fn release(&mut self, id: usize) {
        if self.jobs[id].hold.take().is_some() {
            self.revision.bump();
        }
    }

    pub fn expire_holds(&mut self) {
        let now = Instant::now();
        for job in &mut self.jobs {
            if job.hold.is_some_and(|h| now >= h.until) {
                job.hold = None;
                self.revision.bump();
            }
        }
    }
}
