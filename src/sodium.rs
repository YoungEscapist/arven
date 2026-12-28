//! Narrow bindings to libsodium's stable Ed25519, base64 and SHA-256 APIs.
use std::ffi::c_char;
use std::ffi::c_int;
use std::ptr;

#[link(name = "sodium")]
extern "C" {
    fn sodium_init() -> c_int;
    fn crypto_sign_ed25519_verify_detached(
        signature: *const u8,
        message: *const u8,
        len: u64,
        public: *const u8,
    ) -> c_int;
    fn crypto_hash_sha256(out: *mut u8, input: *const u8, len: u64) -> c_int;
    fn sodium_base642bin(
        out: *mut u8,
        cap: usize,
        input: *const c_char,
        len: usize,
        ignore: *const c_char,
        written: *mut usize,
        end: *mut *const c_char,
        variant: c_int,
    ) -> c_int;
}

fn init() -> Result<(), String> {
    // SAFETY: libsodium permits concurrent, repeated initialization.
    if unsafe { sodium_init() } < 0 {
        Err("libsodium initialization failed".into())
    } else {
        Ok(())
    }
}

pub fn verify(key: &[u8; 32], signature: &[u8; 64], data: &[u8]) -> Result<(), String> {
    init()?;
    // SAFETY: fixed-size arrays enforce the Ed25519 ABI. The slice remains
    // valid for the duration of this call, including an empty message.
    let rc = unsafe {
        crypto_sign_ed25519_verify_detached(
            signature.as_ptr(),
            data.as_ptr(),
            data.len() as u64,
            key.as_ptr(),
        )
    };
    if rc == 0 {
        Ok(())
    } else {
        Err("invalid Ed25519 signature".into())
    }
}

pub fn sha256_nix32(data: &[u8]) -> Result<String, String> {
    init()?;
    let mut digest = [0u8; 32];
    // SAFETY: output is the required 32 bytes and cannot overlap the input.
    if unsafe { crypto_hash_sha256(digest.as_mut_ptr(), data.as_ptr(), data.len() as u64) } != 0 {
        return Err("SHA-256 failed".into());
    }
    Ok(encode_digest(digest))
}

fn encode_digest(digest: [u8; 32]) -> String {
    // Nix32 emits little-endian 5-bit groups most significant first.
    let mut encoded = String::from("sha256:");
    for group in (0..52).rev() {
        let bit = group * 5;
        let pos = bit / 8;
        let pair = u16::from_le_bytes([digest[pos], digest.get(pos + 1).copied().unwrap_or(0)]);
        let value = (pair >> (bit % 8)) & 31;
        encoded.push(crate::catalog::NIX32[value as usize] as char);
    }
    encoded
}

#[cfg(feature = "build-cache")]
mod stream {
    use super::{c_int, encode_digest, init};

    // Size and alignment from libsodium's crypto_hash_sha256.h. Check the
    // linked version's state length before giving it a pointer to our buffer.
    #[repr(C)]
    pub(crate) struct Sha256 {
        state: [u32; 8],
        count: u64,
        buf: [u8; 64],
    }

    #[link(name = "sodium")]
    unsafe extern "C" {
        fn crypto_hash_sha256_statebytes() -> usize;
        fn crypto_hash_sha256_init(state: *mut Sha256) -> c_int;
        fn crypto_hash_sha256_update(state: *mut Sha256, data: *const u8, len: u64) -> c_int;
        fn crypto_hash_sha256_final(state: *mut Sha256, out: *mut u8) -> c_int;
    }

    impl Sha256 {
        pub(crate) fn new() -> Result<Self, String> {
            init()?;
            let mut state = Self {
                state: [0; 8],
                count: 0,
                buf: [0; 64],
            };
            // SAFETY: size and C layout match, and state is uniquely borrowed.
            if unsafe { crypto_hash_sha256_statebytes() } != std::mem::size_of::<Self>()
                || unsafe { crypto_hash_sha256_init(&mut state) } != 0
            {
                return Err("cannot initialize SHA-256 stream".into());
            }
            Ok(state)
        }

        pub(crate) fn update(&mut self, data: &[u8]) -> Result<(), String> {
            // SAFETY: the input lives for the call and does not overlap state.
            if unsafe { crypto_hash_sha256_update(self, data.as_ptr(), data.len() as u64) } != 0 {
                return Err("SHA-256 update failed".into());
            }
            Ok(())
        }

        pub(crate) fn finish(mut self) -> Result<String, String> {
            let mut digest = [0; 32];
            // SAFETY: libsodium writes exactly 32 bytes. This consumes the state.
            if unsafe { crypto_hash_sha256_final(&mut self, digest.as_mut_ptr()) } != 0 {
                return Err("SHA-256 finalization failed".into());
            }
            Ok(encode_digest(digest))
        }
    }
}

#[cfg(feature = "build-cache")]
pub(crate) use stream::Sha256;

pub fn decode<const N: usize>(text: &str) -> Result<[u8; N], String> {
    init()?;
    const ORIGINAL: c_int = 1; // sodium_base64_VARIANT_ORIGINAL (padded)
    let mut result = [0u8; N];
    let mut written = 0;
    // SAFETY: lengths match both slices. Null ignore and end forbid skipped
    // characters and require consumption of the entire input.
    let rc = unsafe {
        sodium_base642bin(
            result.as_mut_ptr(),
            N,
            text.as_ptr().cast(),
            text.len(),
            ptr::null(),
            &mut written,
            ptr::null_mut(),
            ORIGINAL,
        )
    };
    if rc == 0 && written == N {
        Ok(result)
    } else {
        Err("invalid base64 or length".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_base64() {
        assert_eq!(decode::<3>("YWJj").unwrap(), *b"abc");
        assert!(decode::<3>("YWJj!").is_err());
        assert!(decode::<2>("YWJj").is_err());
        assert!(decode::<4>("YWJj").is_err());
    }
}
