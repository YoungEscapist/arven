//! Bound the zstd window, hashed input, and spool file independently. One
//! complete zstd frame is the format used by the pinned binary cache.
#[cfg(test)]
mod tests;

use crate::{narinfo::VerifiedNarInfo, sodium};
use std::ffi::{c_int, c_uint, c_void};
use std::io::{BufRead, Write};
use std::ptr::NonNull;

#[repr(C)]
struct Input {
    src: *const u8,
    size: usize,
    pos: usize,
}

#[repr(C)]
struct Output {
    dst: *mut u8,
    size: usize,
    pos: usize,
}

#[link(name = "zstd")]
unsafe extern "C" {
    fn ZSTD_createDStream() -> *mut c_void;
    fn ZSTD_freeDStream(stream: *mut c_void) -> usize;
    fn ZSTD_initDStream(stream: *mut c_void) -> usize;
    fn ZSTD_DCtx_setParameter(stream: *mut c_void, param: c_int, value: c_int) -> usize;
    fn ZSTD_decompressStream(stream: *mut c_void, out: *mut Output, input: *mut Input) -> usize;
    fn ZSTD_isError(code: usize) -> c_uint;
}

struct Decoder(NonNull<c_void>);

impl Drop for Decoder {
    fn drop(&mut self) {
        // SAFETY: this wrapper owns the non-null stream and never clones it.
        unsafe { ZSTD_freeDStream(self.0.as_ptr()) };
    }
}

fn check(code: usize) -> Result<usize, String> {
    // SAFETY: accepts any libzstd result code.
    if unsafe { ZSTD_isError(code) } != 0 {
        return Err("invalid or oversized zstd frame".into());
    }
    Ok(code)
}

impl Decoder {
    fn new() -> Result<Self, String> {
        // SAFETY: the C constructor takes no arguments. Null is an allocation failure.
        let ptr =
            NonNull::new(unsafe { ZSTD_createDStream() }).ok_or("cannot create zstd stream")?;
        let decoder = Self(ptr);
        // ZSTD_d_windowLogMax in zstd.h.
        const WINDOW_LOG_MAX: c_int = 100;
        // SAFETY: initialized once before decoding. Limit the window to 32 MiB.
        check(unsafe { ZSTD_initDStream(ptr.as_ptr()) })?;
        check(unsafe { ZSTD_DCtx_setParameter(ptr.as_ptr(), WINDOW_LOG_MAX, 25) })?;
        Ok(decoder)
    }
}

/// Nothing in the spool is interpreted before its signed size and digest match.
pub(super) fn verified(
    mut source: impl BufRead,
    mut spool: impl Write,
    record: &VerifiedNarInfo,
) -> Result<(), String> {
    let decoder = Decoder::new()?;
    let mut buffer = vec![0u8; 128 << 10];
    let mut encoded = sodium::Sha256::new()?;
    let mut decoded = sodium::Sha256::new()?;
    let (mut read, mut written) = (0u64, 0u64);
    loop {
        let data = source.fill_buf().map_err(|e| e.to_string())?;
        let mut input = Input {
            src: data.as_ptr(),
            size: data.len(),
            pos: 0,
        };
        let mut out = Output {
            dst: buffer.as_mut_ptr(),
            size: buffer.len(),
            pos: 0,
        };
        // SAFETY: the C buffer layouts match zstd.h. Disjoint slices remain
        // valid for the duration of this call. Neither escapes the decoder.
        let remaining =
            check(unsafe { ZSTD_decompressStream(decoder.0.as_ptr(), &mut out, &mut input) })?;
        if input.pos > data.len() || out.pos > buffer.len() {
            return Err("invalid decoder offsets".into());
        }
        read += input.pos as u64;
        written += out.pos as u64;
        if read > record.file_size || written > record.nar_size {
            return Err("archive exceeds expected size".into());
        }
        encoded.update(&data[..input.pos])?;
        decoded.update(&buffer[..out.pos])?;
        spool
            .write_all(&buffer[..out.pos])
            .map_err(|e| format!("cannot stage NAR: {e}"))?;
        source.consume(input.pos);
        if remaining == 0 {
            if !source.fill_buf().map_err(|e| e.to_string())?.is_empty() {
                return Err("trailing data after the zstd frame".into());
            }
            break;
        }
        if input.pos == 0 && out.pos == 0 {
            return Err("incomplete zstd frame".into());
        }
    }
    if read != record.file_size || encoded.finish()? != record.file_hash {
        return Err("archive FileSize or FileHash mismatch".into());
    }
    if written != record.nar_size || decoded.finish()? != record.nar_hash {
        return Err("signed NarSize or NarHash mismatch".into());
    }
    Ok(())
}
