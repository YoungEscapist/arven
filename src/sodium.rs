//! Narrow bindings to libsodium's stable Ed25519, base64 and SHA-256 APIs.
#[cfg(test)]
use std::ffi::c_char;
use std::ffi::c_int;
#[cfg(test)]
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
    #[cfg(test)]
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
    // Nix32 emits little-endian 5-bit groups most significant first.
    let mut encoded = String::from("sha256:");
    for group in (0..52).rev() {
        let bit = group * 5;
        let pos = bit / 8;
        let pair = u16::from_le_bytes([digest[pos], digest.get(pos + 1).copied().unwrap_or(0)]);
        let value = (pair >> (bit % 8)) & 31;
        encoded.push(crate::catalog::NIX32[value as usize] as char);
    }
    Ok(encoded)
}

#[cfg(test)]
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
