#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Skip {
    Usb,
    Removable,
    Sector,
    Busy,
    ReadOnly,
    Partitioned,
    Small,
    Large,
    Metadata,
}

pub struct DriveInfo {
    pub name: String,
    pub size: Option<u64>,
    pub skipped: Option<Skip>,
}
