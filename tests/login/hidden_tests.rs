//! Synthetic input only. No terminal, command execution or PAM on the host.
use super::*;
use std::io::Read;

const LIMIT: Duration = Duration::from_secs(2);

fn pair() -> (UnixStream, UnixStream) {
    let (a, b) = UnixStream::pair().unwrap();
    for stream in [&a, &b] {
        stream.set_read_timeout(Some(LIMIT)).unwrap();
        stream.set_write_timeout(Some(LIMIT)).unwrap();
    }
    (a, b)
}

fn exchange(keys: &[u8], expected: Option<bool>, sent: &[u8]) {
    let (input, mut tty) = pair();
    let (mut client, mut peer) = pair();
    tty.write_all(keys).unwrap();
    let mut output = Vec::new();
    let result = collect(input.as_raw_fd(), &mut client, &mut output, LIMIT);
    assert_eq!(result.ok(), expected);
    assert!(output.is_empty());
    drop(client);
    let mut data = Vec::new();
    peer.read_to_end(&mut data).unwrap();
    assert_eq!(data, sent);
}

#[test]
fn cancel_is_silent_and_sends_nothing() {
    for keys in [b"".as_slice(), b"fragment", b"0123456789"] {
        for end in [3, 4] {
            exchange(&[keys, &[end]].concat(), Some(false), &[]);
        }
    }
    for keys in [b"\n".as_slice(), b"\r", b"abc\x15\n", b"a\x7f\n"] {
        exchange(keys, Some(false), &[]);
    }
}

#[test]
fn submit_sends_one_complete_answer() {
    exchange(b"0123456789\rnext", Some(true), b"0123456789");
    exchange(
        &[&[b'X'; 128][..], b"\n"].concat(),
        Some(true),
        &[b'X'; 128],
    );
}

#[test]
fn clear_and_erase_characters() {
    for erase in [8, 127] {
        let line = [
            b"ignored\x15".as_slice(),
            &[erase],
            "0123456789я".as_bytes(),
            &[erase],
            b"\r",
        ]
        .concat();
        exchange(&line, Some(true), b"0123456789");
    }
    exchange("тесты\n".as_bytes(), Some(true), "тесты".as_bytes());
}

#[test]
fn malformed_answers_never_reach_peer() {
    for line in [
        b"012345678\n".as_slice(),
        b"1234567890\x00\n",
        b"123456789\xff\n",
        b"123456789\x1b\n",
    ] {
        exchange(line, None, &[]);
    }
    for count in [129, 4096, 4097] {
        exchange(&[vec![b'X'; count], vec![b'\r']].concat(), None, &[]);
    }
}

#[test]
fn input_eof_is_not_submission() {
    let (input, mut tty) = pair();
    let (mut client, mut peer) = pair();
    tty.write_all(b"0123456789").unwrap();
    tty.shutdown(Shutdown::Write).unwrap();
    let mut output = Vec::new();
    assert!(collect(input.as_raw_fd(), &mut client, &mut output, LIMIT).is_err());
    assert!(output.is_empty());
    drop(client);
    assert_eq!(peer.read(&mut [0]).unwrap(), 0);
}

#[test]
fn deadline_or_peer_end_beats_simultaneous_submit() {
    for (idx, end) in [b'\r', b'\n', 3, 4].into_iter().enumerate() {
        let (mut input, mut tty) = pair();
        let (mut client, mut peer) = pair();
        tty.write_all(b"0123456789").unwrap();
        tty.write_all(&[end, b'x']).unwrap();
        let limit = match idx {
            0 => Duration::ZERO,
            1 => {
                peer.shutdown(Shutdown::Write).unwrap();
                LIMIT
            }
            _ => {
                // A verdict before the answer is always out of sequence.
                peer.write_all(b"A").unwrap();
                LIMIT
            }
        };
        let mut output = Vec::new();
        assert!(collect(input.as_raw_fd(), &mut client, &mut output, limit).is_err());
        assert_eq!(output, format!("\n{MESSAGE}").as_bytes());
        assert_eq!(peer.read(&mut [0]).unwrap(), 0);
        let mut rest = [0];
        input.read_exact(&mut rest).unwrap();
        assert_eq!(rest, [b'x']);
    }
}

#[test]
fn timeout_closes_peer_before_discarding_remainder() {
    let (input, mut tty) = pair();
    let (mut client, mut peer) = pair();
    tty.write_all(b"0123456789").unwrap();
    let tail = std::thread::spawn(move || {
        assert_eq!(peer.read(&mut [0]).unwrap(), 0);
        tty.write_all(b"discarded\r").unwrap();
    });
    let mut output = Vec::new();
    let start = Instant::now();
    let limit = Duration::from_millis(30);
    assert!(collect(input.as_raw_fd(), &mut client, &mut output, limit).is_err());
    tail.join().unwrap();
    assert!(start.elapsed() >= limit);
    assert_eq!(output, format!("\n{MESSAGE}").as_bytes());
}
