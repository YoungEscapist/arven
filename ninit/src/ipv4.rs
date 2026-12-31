use std::net::Ipv4Addr;

fn unicast(text: &str) -> Option<Ipv4Addr> {
    let addr = text.parse::<Ipv4Addr>().ok()?;
    let first = addr.octets()[0];
    if first == 0 || first >= 224 || addr.is_loopback() || addr.is_link_local() {
        return None;
    }
    (addr.to_string() == text).then_some(addr)
}

pub fn valid(text: &str) -> bool {
    let mut fields = text.split(' ');
    let Some((address, prefix)) = fields.next().and_then(|field| field.split_once('/')) else {
        return false;
    };
    let (Some(address), Some(gateway), Some(dns)) = (
        unicast(address),
        fields.next().and_then(unicast),
        fields.next().and_then(unicast),
    ) else {
        return false;
    };
    let Ok(bits) = prefix.parse::<u8>() else {
        return false;
    };
    if fields.next().is_some() || !(1..=30).contains(&bits) || bits.to_string() != prefix {
        return false;
    }
    let mask = u32::MAX << (32 - bits);
    let address = u32::from(address);
    let gateway = u32::from(gateway);
    let dns = u32::from(dns);
    let network = address & mask;
    let broadcast = network | !mask;
    address != gateway
        && (network + 1..broadcast).contains(&address)
        && (network + 1..broadcast).contains(&gateway)
        && dns != network
        && dns != broadcast
}

#[cfg(test)]
mod tests {
    use super::valid;

    #[test]
    fn canonical_hosts_and_external_resolver() {
        for text in [
            "10.0.2.15/24 10.0.2.2 10.0.2.3",
            "192.168.10.1/30 192.168.10.2 1.1.1.1",
            "10.5.3.0/23 10.5.2.1 8.8.8.8",
        ] {
            assert!(valid(text), "{text}");
        }
    }

    #[test]
    fn invalid_hosts_and_subnets() {
        for text in [
            "10.0.2.0/24 10.0.2.2 10.0.2.3",
            "10.0.2.255/24 10.0.2.2 10.0.2.3",
            "10.0.2.15/24 10.0.2.0 10.0.2.3",
            "10.0.2.15/24 10.0.2.255 10.0.2.3",
            "10.0.2.15/24 10.0.2.15 10.0.2.3",
            "10.0.2.15/24 10.0.3.1 10.0.2.3",
            "10.0.2.15/24 10.0.2.2 10.0.2.255",
            "10.0.2.15/0 10.0.2.2 10.0.2.3",
            "10.0.2.15/31 10.0.2.14 10.0.2.3",
            "10.0.2.15/32 10.0.2.2 10.0.2.3",
            "10.0.2.15/33 10.0.2.2 10.0.2.3",
            "10.0.2.15/24 10.0.2.2 0.0.0.0",
            "10.0.2.15/24 10.0.2.2 127.0.0.1",
            "10.0.2.15/24 10.0.2.2 169.254.1.1",
            "10.0.2.15/24 10.0.2.2 224.1.1.1",
            "10.0.2.15/24 10.0.2.2 255.255.255.255",
        ] {
            assert!(!valid(text), "{text}");
        }
    }

    #[test]
    fn strict_single_line_syntax() {
        for text in [
            "",
            "10.0.2.15/24 10.0.2.2",
            "10.0.2.15/24 10.0.2.2 10.0.2.3 1.1.1.1",
            "10.0.2.015/24 10.0.2.2 10.0.2.3",
            "10.0.2.15/024 10.0.2.2 10.0.2.3",
            "10.0.2.15/+24 10.0.2.2 10.0.2.3",
            "10.0.2.15/24  10.0.2.2 10.0.2.3",
            "10.0.2.15/24\t10.0.2.2 10.0.2.3",
            "10.0.2.15/24 10.0.2.2 10.0.2.3\n",
            "10.0.2.15/24 10.0.2.2 10.0.2.3;echo",
        ] {
            assert!(!valid(text), "{text}");
        }
    }
}
