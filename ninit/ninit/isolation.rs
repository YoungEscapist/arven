//! Shared declaration and wire representation. No cgroup I/O here.
use std::fmt::Write as _;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Profile {
    #[default]
    Inherit,
    Basic,
    PrivateNet,
}

impl Profile {
    pub fn parse(token: &str) -> Result<Self, String> {
        match token {
            "basic" => Ok(Self::Basic),
            "private_net" => Ok(Self::PrivateNet),
            _ => Err("expected isolation = basic or private_net".into()),
        }
    }

    fn name(self) -> &'static str {
        match self {
            Self::Inherit => "",
            Self::Basic => "basic",
            Self::PrivateNet => "private_net",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Workload {
    Background,
    Normal,
    Interactive,
}

impl Workload {
    pub fn parse(token: &str) -> Result<Self, String> {
        match token {
            "background" => Ok(Self::Background),
            "normal" => Ok(Self::Normal),
            "interactive" => Ok(Self::Interactive),
            _ => Err("expected workload = background, normal or interactive".into()),
        }
    }

    fn name(self) -> &'static str {
        match self {
            Self::Background => "background",
            Self::Normal => "normal",
            Self::Interactive => "interactive",
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Isolation {
    pub workload: Option<Workload>,
    pub profile: Profile,
    pub cpu_percent: Option<u32>,
    pub memory_max: Option<u64>,
}

impl Isolation {
    pub fn requested(self) -> bool {
        self != Self::default()
    }

    pub fn limited(self) -> bool {
        self.workload.is_some() || self.cpu_percent.is_some() || self.memory_max.is_some()
    }

    pub fn check(self) -> Result<(), String> {
        if self.cpu_percent.is_some_and(|p| !(1..=100).contains(&p)) {
            return Err("cpu_percent must be in 1..100".into());
        }
        if self
            .memory_max
            .is_some_and(|n| n == 0 || n > i64::MAX as u64 || n % 4096 != 0)
        {
            return Err(
                "memory_max requires a positive multiple of 4096 bytes up to i64::MAX".into(),
            );
        }
        Ok(())
    }

    pub fn append(self, text: &mut String) {
        write!(
            text,
            "\0{}\0{}\0{}",
            self.profile.name(),
            self.cpu_percent.unwrap_or(0),
            self.memory_max.unwrap_or(0)
        )
        .unwrap();
    }

    // ninit-5 adds the workload after the ninit-4 socket, before argv.
    pub fn append_workload(self, text: &mut String) {
        text.push('\0');
        if let Some(workload) = self.workload {
            text.push_str(workload.name());
        }
    }

    pub fn read_workload(mut self, fields: &[&str], first: usize) -> Result<(Self, usize), String> {
        let value = fields.get(first).ok_or("truncated ninit-5 workload")?;
        if !value.is_empty() {
            self.workload = Some(Workload::parse(value)?);
        }
        Ok((self, first + 1))
    }

    pub fn read(fields: &[&str], first: usize) -> Result<(Self, usize), String> {
        let invalid = "invalid ninit-4 isolation settings";
        let [profile, cpu, memory, ..] = fields.get(first..).ok_or(invalid)? else {
            return Err(invalid.into());
        };
        let settings = Self {
            workload: None,
            profile: if profile.is_empty() {
                Profile::Inherit
            } else {
                Profile::parse(profile)?
            },
            cpu_percent: if *cpu == "0" {
                None
            } else {
                Some(
                    cpu.parse::<u32>()
                        .ok()
                        .filter(|x| x.to_string() == *cpu)
                        .ok_or(invalid)?,
                )
            },
            memory_max: if *memory == "0" {
                None
            } else {
                Some(
                    memory
                        .parse::<u64>()
                        .ok()
                        .filter(|x| x.to_string() == *memory)
                        .ok_or(invalid)?,
                )
            },
        };
        settings.check()?;
        Ok((settings, first + 3))
    }
}
