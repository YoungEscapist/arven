//! Build the two GPT regions in memory. All offsets returned to the caller
//! are bytes. The last sector in a GPT partition entry is inclusive.

const SECTOR: u64 = 512;
const MIB: u64 = 1 << 20;
const ENTRY_SIZE: usize = 128;
const ENTRY_COUNT: usize = 128;
const TABLE_SIZE: usize = ENTRY_COUNT * ENTRY_SIZE;
const TABLE_SECTORS: u64 = TABLE_SIZE as u64 / SECTOR;
const HEADER_SIZE: usize = 92;
const EFI_SYSTEM: [u8; 16] = 0xc12a7328_f81f_11d2_ba4b_00a0c93ec93b_u128.to_be_bytes();
#[cfg(workstation)]
const LINUX_FS: [u8; 16] = 0xca7d7ccb_63ed_4c53_861c_1742536059cc_u128.to_be_bytes();
#[cfg(not(workstation))]
const LINUX_FS: [u8; 16] = 0x0fc63daf_8483_4772_8e79_3d69d8477de4_u128.to_be_bytes();

#[derive(Debug)]
pub struct Layout {
    pub front: Vec<u8>,
    pub back: Vec<u8>,
    pub esp_offset: u64,
    pub esp_size: u64,
    pub data_offset: u64,
    pub data_size: u64,
}

// GPT uses the reflected IEEE polynomial with initial and final complements.
fn crc32(bytes: &[u8]) -> u32 {
    let mut crc = !0u32;
    for &byte in bytes {
        crc ^= u32::from(byte);
        for _ in 0..8 {
            crc = (crc >> 1) ^ if crc & 1 != 0 { 0xedb8_8320 } else { 0 };
        }
    }
    !crc
}

// The first three fields of a GUID use little-endian integer encoding.
fn guid(mut id: [u8; 16]) -> [u8; 16] {
    id[..4].reverse();
    id[4..6].reverse();
    id[6..8].reverse();
    id
}

fn protective_mbr(sectors: u64) -> [u8; 512] {
    let mut mbr = [0; 512];
    let span = (sectors - 1).min(u32::MAX as u64) as u32;
    mbr[447..450].copy_from_slice(&[0, 2, 0]);
    mbr[450] = 0xee;
    mbr[451..454].fill(0xff);
    mbr[454..458].copy_from_slice(&1u32.to_le_bytes());
    mbr[458..462].copy_from_slice(&span.to_le_bytes());
    mbr[510..].copy_from_slice(&[0x55, 0xaa]);
    mbr
}

fn header(sectors: u64, disk: [u8; 16], table_crc: u32, primary: bool) -> [u8; 512] {
    let last = sectors - 1;
    let backup_table = last - TABLE_SECTORS;
    let (here, other, table) = if primary {
        (1, last, 2)
    } else {
        (last, 1, backup_table)
    };
    let mut block = [0; 512];
    block[..8].copy_from_slice(b"EFI PART");
    block[8..12].copy_from_slice(&0x0001_0000u32.to_le_bytes());
    block[12..16].copy_from_slice(&(HEADER_SIZE as u32).to_le_bytes());
    block[24..32].copy_from_slice(&here.to_le_bytes());
    block[32..40].copy_from_slice(&other.to_le_bytes());
    block[40..48].copy_from_slice(&(2 + TABLE_SECTORS).to_le_bytes());
    block[48..56].copy_from_slice(&(backup_table - 1).to_le_bytes());
    block[56..72].copy_from_slice(&guid(disk));
    block[72..80].copy_from_slice(&table.to_le_bytes());
    block[80..84].copy_from_slice(&(ENTRY_COUNT as u32).to_le_bytes());
    block[84..88].copy_from_slice(&(ENTRY_SIZE as u32).to_le_bytes());
    block[88..92].copy_from_slice(&table_crc.to_le_bytes());
    let checksum = crc32(&block[..HEADER_SIZE]);
    block[16..20].copy_from_slice(&checksum.to_le_bytes());
    block
}

fn entry(kind: [u8; 16], id: [u8; 16], start: u64, end: u64, name: &str) -> [u8; ENTRY_SIZE] {
    let mut bytes = [0; ENTRY_SIZE];
    bytes[..16].copy_from_slice(&guid(kind));
    bytes[16..32].copy_from_slice(&guid(id));
    bytes[32..40].copy_from_slice(&(start / SECTOR).to_le_bytes());
    bytes[40..48].copy_from_slice(&(end / SECTOR - 1).to_le_bytes());
    for (field, ch) in bytes[56..].chunks_exact_mut(2).zip(name.encode_utf16()) {
        field.copy_from_slice(&ch.to_le_bytes());
    }
    bytes
}

/// Accept canonical UUID bytes. Place front at byte zero, and back at
/// total_bytes - back.len(). Neither buffer includes any partition data.
pub fn layout(
    total_bytes: u64,
    disk: [u8; 16],
    esp: [u8; 16],
    data: [u8; 16],
) -> Result<Layout, String> {
    if !(512 * MIB..=16u64 << 40).contains(&total_bytes) || total_bytes % SECTOR != 0 {
        return Err("expected 512 MiB to 16 TiB in whole 512-byte sectors".into());
    }
    if [disk, esp, data].contains(&[0; 16]) || disk == esp || disk == data || esp == data {
        return Err("disk and partition UUIDs must be nonzero and distinct".into());
    }

    let sectors = total_bytes / SECTOR;
    let esp_offset = MIB;
    let esp_size = 128 * MIB;
    let data_offset = esp_offset + esp_size;
    // Keep at least the last MiB for the backup GPT and alignment padding.
    let data_end = (total_bytes / MIB - 1) * MIB;
    let mut table = vec![0; TABLE_SIZE];
    table[..ENTRY_SIZE].copy_from_slice(&entry(
        EFI_SYSTEM,
        esp,
        esp_offset,
        data_offset,
        "Nixith Boot",
    ));
    table[ENTRY_SIZE..2 * ENTRY_SIZE].copy_from_slice(&entry(
        LINUX_FS,
        data,
        data_offset,
        data_end,
        "Nixith Data",
    ));
    let checksum = crc32(&table);
    let mut front = Vec::with_capacity(TABLE_SIZE + 1024);
    front.extend_from_slice(&protective_mbr(sectors));
    front.extend_from_slice(&header(sectors, disk, checksum, true));
    front.extend_from_slice(&table);
    let mut back = table;
    back.extend_from_slice(&header(sectors, disk, checksum, false));
    Ok(Layout {
        front,
        back,
        esp_offset,
        esp_size,
        data_offset,
        data_size: data_end - data_offset,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const DISK: [u8; 16] = 0x00112233_4455_6677_8899_aabbccddeeff_u128.to_be_bytes();
    const BOOT: [u8; 16] = [1; 16];
    const DATA: [u8; 16] = [2; 16];

    fn u64_at(bytes: &[u8], at: usize) -> u64 {
        u64::from_le_bytes(bytes[at..at + 8].try_into().unwrap())
    }

    #[test]
    fn known_encodings() {
        assert_eq!(crc32(b"123456789"), 0xcbf4_3926);
        assert_eq!(
            guid(DISK),
            [
                0x33, 0x22, 0x11, 0, 0x55, 0x44, 0x77, 0x66, 0x88, 0x99, 0xaa, 0xbb, 0xcc, 0xdd,
                0xee, 0xff
            ]
        );
    }

    #[test]
    fn exact_extents_and_checksums() {
        for size in [512 * MIB, 513 * MIB - 512, 16u64 << 40] {
            let gpt = layout(size, DISK, BOOT, DATA).unwrap();
            let sectors = size / 512;
            assert_eq!(gpt.front.len(), 34 * 512);
            assert_eq!(gpt.back.len(), 33 * 512);
            assert_eq!(gpt.front[450], 0xee);
            assert_eq!(&gpt.front[510..512], &[0x55, 0xaa]);
            assert_eq!(
                &gpt.front[458..462],
                &((sectors - 1).min(u32::MAX as u64) as u32).to_le_bytes()
            );
            assert_eq!(gpt.esp_offset, MIB);
            assert_eq!(gpt.esp_size, 128 * MIB);
            assert_eq!(gpt.data_offset, 129 * MIB);
            assert_eq!(gpt.data_size % MIB, 0);
            let tail = size - gpt.data_offset - gpt.data_size;
            assert!((MIB..2 * MIB).contains(&tail));
            let table = &gpt.front[1024..];
            assert_eq!(table, &gpt.back[..16384]);
            assert!(table[256..].iter().all(|&b| b == 0));
            assert_eq!(u64_at(table, 32), 2048);
            assert_eq!(u64_at(table, 40), 129 * 2048 - 1);
            assert_eq!(u64_at(table, 128 + 32), 129 * 2048);
            assert_eq!(u64_at(table, 128 + 40), (size - tail) / 512 - 1);
            for (block, here, other, entries) in [
                (&gpt.front[512..1024], 1, sectors - 1, 2),
                (&gpt.back[16384..], sectors - 1, 1, sectors - 33),
            ] {
                assert_eq!(&block[..8], b"EFI PART");
                assert_eq!(u64_at(block, 24), here);
                assert_eq!(u64_at(block, 32), other);
                assert_eq!(u64_at(block, 40), 34);
                assert_eq!(u64_at(block, 48), sectors - 34);
                assert_eq!(u64_at(block, 72), entries);
                assert_eq!(&block[88..92], &crc32(table).to_le_bytes());
                let mut header = block[..92].to_vec();
                header[16..20].fill(0);
                assert_eq!(&block[16..20], &crc32(&header).to_le_bytes());
            }
        }
    }

    #[test]
    fn rejects_bad_geometry_and_ids() {
        for size in [
            0,
            512 * MIB - 512,
            512 * MIB + 1,
            (16u64 << 40) + 512,
            u64::MAX,
        ] {
            assert!(layout(size, DISK, BOOT, DATA).is_err());
        }
        let nil = [0; 16];
        for (d, e, p) in [
            (nil, BOOT, DATA),
            (DISK, nil, DATA),
            (DISK, BOOT, nil),
            (DISK, DISK, DATA),
            (DISK, BOOT, DISK),
            (DISK, DATA, DATA),
        ] {
            assert!(layout(512 * MIB, d, e, p).is_err());
        }
    }
}
