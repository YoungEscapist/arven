use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

use crate::{symbols, Result};

const PAGE_SIZE: u64 = 4096;

#[derive(Clone, Copy)]
pub(super) enum Region {
    Text,
    Rodata,
    Data,
    Bss,
}

impl Region {
    pub(super) fn from_flag(flag: &str) -> Result<Self> {
        match flag {
            "--rodata" => Ok(Self::Rodata),
            "--data" => Ok(Self::Data),
            "--bss" => Ok(Self::Bss),
            _ => Err(format!("unknown assessment region: {flag}").into()),
        }
    }
}

#[derive(Debug, PartialEq, Eq)]
struct Assessment {
    reference: usize,
    compared: usize,
    exact: usize,
    same_page: usize,
}

pub(super) fn offsets(map: &str, region: Region) -> Result<BTreeMap<&str, u64>> {
    let boundaries = symbols(map, &[]);
    let (bases, end_name, kinds): (&[&str], _, &[&str]) = match region {
        Region::Text => (&["_text", "start"], "_etext", &["T"]),
        Region::Rodata => (&["__start_rodata"], "__end_rodata", &["R", "D"]),
        Region::Data => (&["_sdata", "__data_start"], "_edata", &["D"]),
        Region::Bss => (&["__bss_start"], "__bss_stop", &["B"]),
    };
    let base_name = bases
        .iter()
        .copied()
        .find(|name| boundaries.contains_key(name))
        .ok_or_else(|| format!("System.map is missing {}", bases.join(" or ")))?;
    let base = boundaries
        .get(base_name)
        .and_then(|address| *address)
        .filter(|&address| address != 0)
        .ok_or_else(|| format!("System.map must have a unique nonzero {base_name} symbol"))?;
    let end = boundaries
        .get(end_name)
        .and_then(|address| *address)
        .filter(|&address| address > base)
        .ok_or_else(|| format!("System.map must have a unique {end_name} above {base_name}"))?;

    // Some x86-64 Linux link scripts include executable input in .data.
    // In that case nm marks even the global data symbols T. Limit the
    // exception to two matching Linux landmarks and their half-open range.
    let kinds = if matches!(region, Region::Data)
        && base_name == "_sdata"
        && ["_sdata", "_edata"].iter().all(|symbol| {
            map.lines().any(|line| {
                let mut fields = line.split_whitespace().skip(1);
                fields.next() == Some("T") && fields.next() == Some(*symbol)
            })
        }) {
        &["D", "T"][..]
    } else {
        kinds
    };
    Ok(symbols(map, kinds)
        .into_iter()
        .filter_map(|(name, address)| {
            let address = address?;
            if name == base_name || name == "_stext" || !(base..end).contains(&address) {
                return None;
            }
            Some((name, address - base))
        })
        .collect())
}

fn assess(reference: &str, candidate: &str, region: Region) -> Result<Assessment> {
    let reference = offsets(reference, region)?;
    let candidate = offsets(candidate, region)?;
    let mut result = Assessment {
        reference: reference.len(),
        compared: 0,
        exact: 0,
        same_page: 0,
    };
    for (name, old) in reference {
        if let Some(&new) = candidate.get(name) {
            result.compared += 1;
            result.exact += usize::from(old == new);
            result.same_page += usize::from(old / PAGE_SIZE == new / PAGE_SIZE);
        }
    }
    if result.compared == 0 {
        return Err("no unambiguous symbols in common in the selected region".into());
    }
    Ok(result)
}

pub(super) fn read_map(path: &Path) -> Result<String> {
    if path.file_name().and_then(|name| name.to_str()) != Some("System.map")
        || !fs::symlink_metadata(path)?.is_file()
    {
        return Err(format!(
            "expected a regular build artifact named System.map: {}",
            path.display()
        )
        .into());
    }
    Ok(fs::read_to_string(path)?)
}

pub(super) fn report(reference: &Path, candidate: &Path, region: Region) -> Result<()> {
    let result = assess(&read_map(reference)?, &read_map(candidate)?, region)?;
    let percent = |hits| 100.0 * hits as f64 / result.compared as f64;
    println!(
        "compared={} exact={} ({:.2}%) same_4k_page={} ({:.2}%) reference={}",
        result.compared,
        result.exact,
        percent(result.exact),
        result.same_page,
        percent(result.same_page),
        result.reference,
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const REFERENCE: &str = "1000 T _text\n1000 T _stext\n1010 T anchor\n1020 T near\n\
        2010 T far\n3010 T _etext\n4010 T init_only";

    #[test]
    fn a_base_shift_preserves_every_offset() {
        let candidate = "a000 T _text\na000 T _stext\na010 T anchor\na020 T near\n\
            b010 T far\nc010 T _etext\nc020 T init_only";
        assert_eq!(
            assess(REFERENCE, candidate, Region::Text).unwrap(),
            Assessment {
                reference: 3,
                compared: 3,
                exact: 3,
                same_page: 3,
            }
        );
    }

    #[test]
    fn exact_and_page_hits_are_counted_separately() {
        let candidate = "1000 T _text\n1010 T anchor\n1ff0 T near\n1fff T far\n3010 T _etext";
        assert_eq!(
            assess(REFERENCE, candidate, Region::Text).unwrap(),
            Assessment {
                reference: 3,
                compared: 3,
                exact: 1,
                same_page: 2,
            }
        );
    }

    #[test]
    fn ambiguous_and_missing_matches_lower_coverage() {
        let candidate = "1000 T _text\n1010 T anchor\n1020 T near\n1030 T near\n3010 T _etext";
        assert_eq!(
            assess(REFERENCE, candidate, Region::Text).unwrap(),
            Assessment {
                reference: 3,
                compared: 1,
                exact: 1,
                same_page: 1,
            }
        );
    }

    #[test]
    fn invalid_or_disjoint_maps_are_rejected() {
        for candidate in [
            "0 T _text\n1010 T anchor\n3010 T _etext",
            "1000 T _text\n1010 T anchor",
            "1000 T _text\n1010 T unknown\n3010 T _etext",
        ] {
            assert!(assess(REFERENCE, candidate, Region::Text).is_err());
        }
    }

    #[test]
    fn openbsd_maps_use_elf_landmarks_and_data_has_its_own_base() {
        let reference = "1000 T start\n1100 T code\n2000 T _etext\n3000 A __data_start\n\
            3100 D item\n3200 D _edata\n4000 B excluded";
        let candidate = "1000 T start\n1110 T code\n2000 T _etext\n5000 A __data_start\n\
            5100 D item\n5200 D _edata\n6000 B excluded";
        let text = assess(reference, candidate, Region::Text).unwrap();
        let data = assess(reference, candidate, Region::Data).unwrap();
        assert_eq!((text.compared, text.exact), (1, 0));
        assert_eq!((data.compared, data.exact), (1, 1));
    }

    #[test]
    fn linux_data_marked_as_text_requires_matching_landmarks() {
        let map = "900 T code\n1000 T _sdata\n1010 T item\n1020 t local\n1030 D mixed\n\
            2000 T _edata\n2010 T outside";
        assert_eq!(
            offsets(map, Region::Data).unwrap(),
            BTreeMap::from([("item", 16), ("mixed", 48)])
        );
        let ordinary = map.replace("T _sdata", "D _sdata");
        assert_eq!(
            offsets(&ordinary, Region::Data).unwrap(),
            BTreeMap::from([("mixed", 48)])
        );
    }

    #[test]
    fn rodata_uses_boundaries_not_just_the_symbol_type() {
        let map = "1000 D __start_rodata\n1010 D table\n1020 R label\n\
            2000 R __end_rodata\n2010 D outside";
        assert_eq!(
            offsets(map, Region::Rodata).unwrap(),
            BTreeMap::from([("table", 16), ("label", 32),])
        );
    }
}
