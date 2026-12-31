//! Interactive installer tour. All media and credentials are simulated in memory.
mod choices;
mod defaults;
mod design;
#[allow(dead_code)] // Not all exclusion reasons occur in the sample.
mod inventory;
#[path = "../network/ipv4.rs"]
mod ipv4;
mod raw_mode;
mod terminal;
mod wizard;

// The tour only needs the partition sizes from the shared in-memory GPT calculation.
#[allow(dead_code)]
mod layout;

use std::io::{self, IsTerminal};
use std::thread;
use std::time::Duration;

mod device {
    use crate::terminal;
    use std::io;

    // Do not probe the host. Include excluded drives in the overview only.
    pub fn inventory() -> io::Result<Vec<crate::inventory::DriveInfo>> {
        use crate::inventory::{DriveInfo, Skip};
        let mut rows: Vec<_> = Disk::list(true)?
            .into_iter()
            .map(|d| DriveInfo {
                name: d.name,
                size: Some(d.size),
                skipped: None,
            })
            .collect();
        for (name, reason) in [
            ("sda", Skip::Usb),
            ("sdb", Skip::Partitioned),
            ("sdc", Skip::ReadOnly),
            ("sdd", Skip::Sector),
        ] {
            rows.push(DriveInfo {
                name: name.into(),
                size: Some(8 << 30),
                skipped: Some(reason),
            });
        }
        Ok(rows)
    }

    #[derive(PartialEq)]
    pub struct Disk {
        pub name: String,
        pub size: u64,
        pub model: String,
        pub serial: String,
    }

    impl Disk {
        pub fn list(_fresh: bool) -> io::Result<Vec<Self>> {
            Ok(vec![
                Self {
                    name: "vda".into(),
                    size: 512 << 20,
                    model: "VirtIO".into(),
                    serial: "DEMO-01".into(),
                },
                Self {
                    name: "nvme0n1".into(),
                    size: 16 << 30,
                    model: "NVMe".into(),
                    serial: "DEMO-02".into(),
                },
            ])
        }

        pub fn blank(&self, mut progress: impl FnMut(u64) -> io::Result<()>) -> io::Result<()> {
            for step in 1..=10 {
                // Wake early for Esc, just as the real scan checks for cancellation.
                terminal::pending(75)?;
                progress(self.size * step / 10)?;
            }
            Ok(())
        }
    }
}

// The preview wizard ignores typed characters and advances on Enter.
// This zero-sized marker holds no bytes, even for the built-in sample.
mod secret {
    pub struct Password;

    impl Password {
        pub fn empty() -> Self {
            Self
        }

        pub fn filled(&self) -> bool {
            false
        }

        pub fn push(&mut self, _byte: u8) {}
        pub fn erase(&mut self) {}

        pub fn matches(&self, _other: &Self) -> bool {
            true
        }

        pub fn validate(&self) -> Result<(), String> {
            Ok(())
        }

        pub fn hash(&self) -> Result<String, String> {
            Ok(String::new())
        }

        #[cfg(workstation)]
        pub fn check_disk(&self) -> Result<(), String> {
            Ok(())
        }
    }

    // The shared wizard explicitly drops the login marker before disk setup.
    impl Drop for Password {
        fn drop(&mut self) {}
    }

    #[cfg(workstation)]
    pub fn check_separate(_login: &str, _pass: &Password) -> Result<(), String> {
        Ok(())
    }
}

fn data_mib(size: u64) -> io::Result<u64> {
    let plan = layout::layout(size, [1; 16], [2; 16], [3; 16]).map_err(io::Error::other)?;
    Ok(plan.data_size >> 20)
}

fn install_ready(
    _disk: &device::Disk,
    _checked: (),
    _settings: &choices::Settings,
    auth: wizard::Auth,
    mut stage: impl FnMut(usize),
) -> io::Result<()> {
    let _ = auth.login;
    #[cfg(workstation)]
    drop(auth.pass);
    for step in 0..5 {
        stage(step);
        thread::sleep(Duration::from_millis(350));
    }
    Ok(())
}

fn main() -> io::Result<()> {
    if !io::stdin().is_terminal() || !io::stdout().is_terminal() {
        return Err(io::Error::other(
            "The installer tour requires an interactive terminal",
        ));
    }
    let edition = wizard::Edition {
        serial: true,
        ascii: false,
        uutils: true,
        template: true,
        preview: true,
        kernshuffle: false,
    };
    let zones = [
        "America/Chicago",
        "America/Los_Angeles",
        "America/New_York",
        "Asia/Almaty",
        "Asia/Novosibirsk",
        "Asia/Tokyo",
        "Asia/Vladivostok",
        "Asia/Yekaterinburg",
        "Europe/Berlin",
        "Europe/Kaliningrad",
        "Europe/London",
        "Europe/Moscow",
        "Europe/Paris",
        "UTC",
    ];
    wizard::Wizard::new(edition, zones.into_iter().map(String::from).collect(), None)?.run()
}
