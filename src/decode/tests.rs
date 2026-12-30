use super::*;
use crate::{narinfo::VerifiedNarInfo, sodium::sha256_nix32};
use std::io::BufReader;

#[link(name = "zstd")]
unsafe extern "C" {
    fn ZSTD_compressBound(size: usize) -> usize;
    fn ZSTD_compress(
        output: *mut u8,
        capacity: usize,
        input: *const u8,
        size: usize,
        level: c_int,
    ) -> usize;
}

fn frame(data: &[u8]) -> Vec<u8> {
    // SAFETY: the C function returns the maximum space needed for this slice.
    let mut buffer = vec![0; unsafe { ZSTD_compressBound(data.len()) }];
    // SAFETY: separate live buffers of the lengths passed to libzstd.
    let n = check(unsafe {
        ZSTD_compress(
            buffer.as_mut_ptr(),
            buffer.len(),
            data.as_ptr(),
            data.len(),
            1,
        )
    })
    .unwrap();
    buffer.truncate(n);
    buffer
}

fn record(data: &[u8], encoded: &[u8]) -> VerifiedNarInfo {
    // Test only the decoder. The CLI must authenticate the record separately.
    VerifiedNarInfo {
        file_size: encoded.len() as u64,
        file_hash: sha256_nix32(encoded).unwrap(),
        path: String::new(),
        nar_hash: sha256_nix32(data).unwrap(),
        nar_size: data.len() as u64,
        references: Vec::new(),
        url: String::new(),
        compression: "zstd".into(),
    }
}

#[test]
fn short_reads_and_multiple_output_buffers() {
    let source = b"highly compressible bytes\n".repeat(100_000);
    let bytes = frame(&source);
    let expected = record(&source, &bytes);
    for chunk in [1, 7, 64, 128 << 10] {
        let input = BufReader::with_capacity(chunk, bytes.as_slice());
        let mut spool = Vec::new();
        verified(input, &mut spool, &expected).unwrap();
        assert_eq!(spool, source);
    }
}

#[test]
fn encoded_attributes_do_not_replace_the_signed_hash() {
    let bytes = frame(b"different");
    let wrong = record(b"expected!", &bytes);
    let err = verified(&bytes[..], std::io::sink(), &wrong).unwrap_err();
    assert!(err.contains("NarHash"), "{err}");
    let mut matching = record(b"different", &bytes);
    matching.file_hash = sha256_nix32(b"not the frame").unwrap();
    let err = verified(&bytes[..], std::io::sink(), &matching).unwrap_err();
    assert!(err.contains("FileHash"), "{err}");
}

#[test]
fn reject_truncation_trailers_and_concatenated_frames() {
    let input = b"test archive";
    let bytes = frame(input);
    for n in 0..bytes.len() {
        let bad = &bytes[..n];
        assert!(verified(bad, std::io::sink(), &record(input, bad)).is_err());
    }
    for extension in [&b"trailer"[..], &frame(&[])[..]] {
        let mut bad = bytes.clone();
        bad.extend_from_slice(extension);
        let err = verified(&bad[..], std::io::sink(), &record(input, &bad)).unwrap_err();
        assert!(err.contains("trailing data"), "{err}");
    }
}

#[test]
fn never_write_more_than_signed_size() {
    let source = vec![0; 524288];
    let bytes = frame(&source);
    for size in [0, 1, 128 << 10, 524287] {
        let mut expected = record(&source, &bytes);
        expected.nar_size = size;
        let mut output = Vec::new();
        let err = verified(&bytes[..], &mut output, &expected).unwrap_err();
        assert!(err.contains("exceeds"), "{err}");
        assert!(output.len() as u64 <= size);
    }
}

#[test]
fn authenticated_extraction_on_both_sides_of_the_spool_threshold() {
    use crate::archive;
    use std::fs;
    use std::os::unix::fs::{symlink, DirBuilderExt};
    use std::path::PathBuf;

    struct Scratch(PathBuf);
    impl Drop for Scratch {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).unwrap();
        }
    }

    let dir = std::env::temp_dir().join(format!("nit-archive-test-{}", std::process::id()));
    fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
    let scratch = Scratch(dir);
    let source = scratch.0.join("archive");
    let dest = scratch.0.join("stage");
    let spool = scratch.0.join(".nit-spool");

    for length in [7, (1 << 20) + 1] {
        let contents: Vec<_> = (0..length).map(|i| (i % 251) as u8).collect();
        let mut nar = Vec::new();
        for field in [
            b"nix-archive-1".as_slice(),
            b"(",
            b"type",
            b"regular",
            b"contents",
            &contents,
            b")",
        ] {
            nar.extend_from_slice(&(field.len() as u64).to_le_bytes());
            nar.extend_from_slice(field);
            nar.resize(nar.len().next_multiple_of(8), 0);
        }
        let bytes = frame(&nar);
        let mut info = record(&nar, &bytes);
        let limit = bytes.len() as u64;
        fs::write(&source, &bytes).unwrap();
        assert!(archive::extract(&source, &info, limit - 1, &dest, false).is_err());
        info.file_size += 1;
        assert!(archive::extract(&source, &info, limit, &dest, false)
            .unwrap_err()
            .contains("FileSize"));
        info.file_size -= 1;
        let hash = std::mem::take(&mut info.nar_hash);
        assert!(archive::extract(&source, &info, limit, &dest, false)
            .unwrap_err()
            .contains("NarHash"));
        assert!(!dest.exists() && !spool.exists());
        info.nar_hash = hash;

        // A pre-existing link must survive. Small inputs bypass disk spooling.
        symlink(&source, &spool).unwrap();
        let object = archive::extract(&source, &info, limit, &dest, false);
        assert!(spool.is_symlink());
        assert_eq!(fs::read(&source).unwrap(), bytes);
        fs::remove_file(&spool).unwrap();
        let file = if length > 1 << 20 {
            assert!(object.is_err());
            assert!(!dest.exists());
            archive::extract(&source, &info, limit, &dest, false).unwrap()
        } else {
            object.unwrap()
        };
        assert_eq!(fs::read(file).unwrap(), contents);
        assert!(!spool.exists());
        fs::remove_dir_all(&dest).unwrap();

        let synced = archive::extract(&source, &info, limit, &dest, true).unwrap();
        assert_eq!(fs::read(synced).unwrap(), contents);
        assert!(!spool.exists());
        fs::remove_dir_all(&dest).unwrap();
    }
}
