//! Explain the declaration that pulls a unit into boot without inspecting a process.
use crate::Unit;
use std::collections::{hash_map::Entry, HashMap, VecDeque};
use std::fmt::Write as _;

// Only run on validated graphs. Each adjacency list is already sorted by name.
// Prefer a requires-only path, even if a shorter chain contains a wants edge.
fn route<'a>(
    graph: &HashMap<&'a str, &'a Unit>,
    goal: &'a str,
    allow_wants: bool,
) -> Option<String> {
    let mut previous = HashMap::new();
    let mut queue = VecDeque::from(["boot"]);
    while let Some(parent) = queue.pop_front() {
        let unit = graph[parent];
        for (relation, children) in [("requires", &unit.requires), ("wants", &unit.wants)] {
            if relation == "wants" && !allow_wants {
                continue;
            }
            for child in children {
                let Entry::Vacant(slot) = previous.entry(child.as_str()) else {
                    continue;
                };
                slot.insert((parent, relation));
                if child == goal {
                    let mut current = goal;
                    let mut chain = Vec::new();
                    while current != "boot" {
                        let (from, edge) = previous[current];
                        chain.push((from, edge, current));
                        current = from;
                    }
                    let role = if allow_wants {
                        "optional at boot"
                    } else {
                        "required by boot"
                    };
                    let mut result = format!("{goal} is {role}\n");
                    for (from, edge, to) in chain.into_iter().rev() {
                        writeln!(result, "{from} {edge} {to}").unwrap();
                    }
                    return Some(result);
                }
                queue.push_back(child.as_str());
            }
        }
    }
    None
}

pub fn explain(units: &[Unit], name: &str) -> Result<String, String> {
    let graph: HashMap<_, _> = units.iter().map(|u| (u.name.as_str(), u)).collect();
    let unit = graph.get(name).ok_or("unknown unit in the service graph")?;
    if name == "boot" {
        return Ok("boot is the startup target\n".into());
    }
    if let Some(chain) = route(&graph, name, false).or_else(|| route(&graph, name, true)) {
        return Ok(chain);
    }
    // 'after' constrains order only. Show it without treating the unit as a
    // dependency or making any claims about its state in the running machine.
    let mut ordering = Vec::new();
    for after in &unit.after {
        ordering.push((name, after.as_str()));
    }
    for other in units {
        if other.after.iter().any(|after| after == name) {
            ordering.push((other.name.as_str(), name));
        }
    }
    ordering.sort_unstable();
    let mut result = format!("{name} is outside the boot transaction\n");
    for (from, to) in ordering {
        writeln!(result, "{from} after {to} (order only)").unwrap();
    }
    Ok(result)
}
