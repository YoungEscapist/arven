//! Preserve authenticated bytes without holding two full trees on tmpfs.
//! At most 16 unlinked files are needed, including for large build objects.
use std::collections::VecDeque;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Seek, Take, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;

pub(super) struct Spool {
    path: PathBuf,
    expected: u64,
    written: u64,
    chunk: u64,
    files: Vec<File>,
}

impl Spool {
    pub(super) fn new(path: PathBuf, expected: u64) -> Self {
        Self {
            path,
            expected,
            written: 0,
            chunk: expected.div_ceil(16).next_multiple_of(4096).max(4 << 20),
            files: Vec::new(),
        }
    }

    pub(super) fn reader(self) -> io::Result<Reader> {
        if self.written != self.expected {
            return Err(io::Error::other("incomplete NAR spool"));
        }
        let mut parts = VecDeque::new();
        let mut left = self.expected;
        for mut file in self.files {
            let count = left.min(self.chunk);
            file.rewind()?;
            parts.push_back(file.take(count));
            left -= count;
        }
        Ok(Reader(parts))
    }
}

impl Write for Spool {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        if data.is_empty() {
            return Ok(0);
        }
        if data.len() as u64 > self.expected - self.written {
            return Err(io::Error::other("NAR exceeds spool budget"));
        }
        let offset = self.written % self.chunk;
        if offset == 0 {
            let file = OpenOptions::new()
                .read(true)
                .write(true)
                .create_new(true)
                .mode(0o600)
                .open(&self.path)?;
            fs::remove_file(&self.path)?;
            self.files.push(file);
        }
        let count = data.len().min((self.chunk - offset) as usize);
        self.files.last_mut().unwrap().write_all(&data[..count])?;
        self.written += count as u64;
        Ok(count)
    }

    fn flush(&mut self) -> io::Result<()> {
        // Writes go directly to File, with no pending userspace buffers.
        Ok(())
    }
}

pub(super) struct Reader(VecDeque<Take<File>>);

impl Read for Reader {
    fn read(&mut self, data: &mut [u8]) -> io::Result<usize> {
        if data.is_empty() {
            return Ok(0);
        }
        let Some(first) = self.0.front_mut() else {
            return Ok(0);
        };
        let count = first.read(data)?;
        if count == 0 {
            return Err(io::Error::new(
                io::ErrorKind::UnexpectedEof,
                "truncated NAR spool",
            ));
        }
        if first.limit() == 0 {
            self.0.pop_front();
        }
        Ok(count)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::DirBuilderExt;

    #[test]
    fn release_private_segments_as_soon_as_their_bytes_are_consumed() {
        let path = std::env::temp_dir().join(format!("nit-spool-{}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&path).unwrap();
        let name = path.join(".nit-spool");
        let mut spool = Spool::new(name.clone(), 17);
        spool.chunk = 5;
        let payload = b"123456789abcdefgh";
        spool.write_all(&payload[..4]).unwrap();
        spool.write_all(&payload[4..]).unwrap();
        assert!(spool.write_all(b"extra").is_err());
        assert!(!name.exists());
        let mut reader = spool.reader().unwrap();
        assert_eq!(reader.0.len(), 4);
        assert_eq!(reader.read(&mut []).unwrap(), 0);
        let mut data = [0; 17];
        reader.read_exact(&mut data[..5]).unwrap();
        assert_eq!(reader.0.len(), 3);
        reader.read_exact(&mut data[5..16]).unwrap();
        assert_eq!(reader.0.len(), 1);
        reader.read_exact(&mut data[16..]).unwrap();
        assert!(reader.0.is_empty());
        assert_eq!(&data, payload);
        assert_eq!(reader.read(&mut data).unwrap(), 0);

        let mut short = Spool::new(name.clone(), 2);
        short.write_all(b"a").unwrap();
        assert!(short.reader().is_err());
        let mut truncated = Spool::new(name, 2);
        truncated.write_all(b"ab").unwrap();
        truncated.files[0].set_len(0).unwrap();
        let err = truncated.reader().unwrap().read(&mut data).unwrap_err();
        assert_eq!(err.kind(), io::ErrorKind::UnexpectedEof);
        fs::remove_dir(path).unwrap();
    }
}
