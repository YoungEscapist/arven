use super::super::Record;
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

fn record(data: &[u8], encoded: &[u8]) -> Record {
    // Test only the decoder. The CLI must authenticate the record separately.
    Record {
        file_size: encoded.len() as u64,
        file_hash: sha256_nix32(encoded).unwrap(),
        info: VerifiedNarInfo {
            path: String::new(),
            nar_hash: sha256_nix32(data).unwrap(),
            nar_size: data.len() as u64,
            references: Vec::new(),
            url: String::new(),
            compression: "zstd".into(),
        },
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
        expected.info.nar_size = size;
        let mut output = Vec::new();
        let err = verified(&bytes[..], &mut output, &expected).unwrap_err();
        assert!(err.contains("exceeds"), "{err}");
        assert!(output.len() as u64 <= size);
    }
}
