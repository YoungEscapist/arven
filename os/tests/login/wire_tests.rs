//! Exercise packet boundaries and hidden input on unnamed local socket pairs.
//! No daemon, user records, PAM, real passwords or connected guest required.
extern crate nith_access;
#[allow(dead_code)]
mod hidden;
#[path = "../../access/input.rs"]
#[allow(dead_code)]
mod input;
#[path = "../../console_install/raw_mode.rs"]
#[allow(dead_code)]
mod raw_mode;
#[path = "../../console_install/secret.rs"]
#[allow(dead_code)]
mod secret;
#[allow(dead_code)]
mod wire;

use std::io::{self, Write};
use std::net::Shutdown;
use std::os::unix::net::UnixStream;
use std::time::Duration;
use wire::{arguments, receive};

const LIMIT: Duration = Duration::from_secs(2);

fn bytes(packet: &[u8]) -> UnixStream {
    let (mut writer, reader) = UnixStream::pair().unwrap();
    writer.write_all(packet).unwrap();
    writer.shutdown(Shutdown::Write).unwrap();
    reader
}

#[test]
fn four_queries_no_freeform_input() {
    assert_eq!(arguments(0).unwrap(), ["/bin/id", "-u"]);
    assert_eq!(arguments(1).unwrap(), ["/bin/uname", "-r"]);
    assert_eq!(arguments(2).unwrap(), ["/bin/id", "-g"]);
    assert_eq!(arguments(3).unwrap(), ["/bin/sh"]);
    for i in 4..=u8::MAX {
        assert!(arguments(i).is_none());
    }
}

#[test]
fn frame_must_be_complete() {
    for n in 0..5 {
        let mut reader = bytes(&b"NXV1\x00"[..n]);
        assert!(receive(&mut reader, &mut [0; 5], LIMIT, false).is_err());
    }
    let mut reader = bytes(b"NXV1\x01");
    let mut buf = [0; 5];
    assert_eq!(receive(&mut reader, &mut buf, LIMIT, false).unwrap(), 5);
    assert_eq!(&buf, b"NXV1\x01");
}

#[test]
fn frame_does_not_consume_the_following_bytes() {
    let mut reader = bytes(b"NXV1\x01test");
    let mut buf = [0; 5];
    receive(&mut reader, &mut buf, LIMIT, false).unwrap();
    assert_eq!(&buf, b"NXV1\x01");
    let count = receive(&mut reader, &mut buf, LIMIT, true).unwrap();
    assert_eq!(&buf[..count], b"test");
}

#[test]
fn answer_room_for_eof() {
    for length in [0, 1, 9, 10, 11, 127, 128, 129, 130, 4096] {
        let mut reader = bytes(&vec![0x55; length]);
        let mut buf = [0; 129];
        let count = receive(&mut reader, &mut buf, LIMIT, true);
        if length >= buf.len() {
            assert!(count.is_err());
        } else {
            // Syntactic validation (length, NUL) is the caller's job.
            assert_eq!(count.unwrap(), length);
            assert!(buf[..length].iter().all(|&b| b == 0x55));
        }
    }
}

#[test]
fn single_final_status_and_eof() {
    for message in [&b"A"[..], b"N", b"B", b"AA", b"NA", b"BA", b"A\n", b""] {
        let mut reader = bytes(message);
        let count = receive(&mut reader, &mut [0; 2], LIMIT, true);
        assert_eq!(matches!(count, Ok(1)), message.len() == 1);
    }
}

#[test]
fn expired_packet_is_not_resumed() {
    let mut reader = bytes(b"A");
    let error = receive(&mut reader, &mut [0; 2], Duration::ZERO, true).unwrap_err();
    assert_eq!(error.kind(), io::ErrorKind::TimedOut);
}

#[test]
fn status_without_eof_times_out() {
    let (mut writer, mut reader) = UnixStream::pair().unwrap();
    writer.write_all(b"A").unwrap();
    let result = receive(&mut reader, &mut [0; 2], Duration::from_millis(40), true);
    assert!(matches!(result, Err(error) if matches!(error.kind(),
        io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut)));
}
