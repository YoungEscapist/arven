"""Cross-check offline Nith transitions with the NixithOS Rattle policy.

Run ENGINE=/path/to/nixith-policy python3 tests/verified_transitions.py.
Only the policy and the planner run. Generated service commands never execute.
"""
from itertools import product
import os
from pathlib import Path
import subprocess as sp
import tempfile


NITH = Path(__file__).resolve().parents[1] / "build/nith"
EDGES = ("requires", "wants", "after")


def cases():
    # A leaf change may propagate through three levels of hard dependencies.
    # Boot also pulls in an independent service that must survive all changes.
    for a, b, c in product(EDGES, repeat=3):
        roots = {a: ["app"]}
        roots.setdefault("requires", []).append("stable")
        old = {
            "boot": (None, roots),
            "app": (1, {b: ["middle"]}),
            "middle": (None, {c: ["db"]}),
            "db": (1, {}),
            "stable": (1, {}),
        }
        yield old, dict(old, db=(2, {}))

    # Changing a shared prerequisite only tears down its hard dependents.
    shared = {
        "boot": (None, {"requires": ["via_" + edge for edge in EDGES]}),
        "db": (1, {}),
        **{"via_" + edge: (1, {edge: ["db"]}) for edge in EDGES},
    }
    yield shared, dict(shared, db=(2, {}))

    # All pairs cover identity, addition/removal, changes while idle, changing
    # reachability, changing edge types, and replacing a service with a target.
    tiny = [{"boot": (None, {})}]
    for edge in (None, *EDGES):
        for version in (1, 2, None):
            tiny.append({"boot": (None, {edge: ["job"]} if edge else {}),
                         "job": (version, {})})
    yield from product(tiny, repeat=2)

    # All peers are pulled in separately. Reversing the dependency changes the
    # valid ordering between generations, including for weak and order-only edges.
    for edge in EDGES:
        boot = (None, {"requires": ["a", "b"]})
        yield ({"boot": boot, "a": (1, {edge: ["b"]}), "b": (1, {})},
               {"boot": boot, "a": (1, {}), "b": (1, {edge: ["a"]})})


def source(graph):
    lines = []
    for name, (version, edges) in graph.items():
        kind = "target" if version is None else "service"
        fields = [] if version is None else [f'exec = ["/bin/job", "{version}"]']
        fields.extend(f"{k} = [{', '.join(names)}]" for k, names in edges.items())
        lines.append(f"{kind} {name} {{ {' '.join(fields)} }}")
    return "\n".join(lines) + "\n"


def policy(engine, size):
    # These fixtures use no once, special or reload units, including internal targets.
    # A changed active job always permits restart and needs stop before rescan.
    queries = {}
    for present, same, active in product(range(2), repeat=3):
        if same and not present:
            continue
        queries["change", present, same, active] = (
            f"change {present} {same} 0 {active} 0 0 1 1")
    for boot, missing in product(range(2), repeat=2):
        queries["start", boot, missing] = f"start {boot} {missing} 0"
    for i, j in product(range(size), repeat=2):
        queries["ordered", i, j] = f"ordered {i} {j}"
    result = sp.run([engine], input="\n".join(queries.values()) + "\n",
                    stdout=sp.PIPE, check=True, timeout=60, text=True)
    return dict(zip(queries, map(int, result.stdout.splitlines()), strict=True))


def reachable(graph):
    active = set()
    todo = ["boot"]
    while todo:
        node = todo.pop()
        if node not in active:
            active.add(node)
            for edge in ("requires", "wants"):
                todo.extend(graph[node][1].get(edge, []))
    return active


def actions(old, new, rules):
    active, wanted = reachable(old), reachable(new)
    stop = active - wanted
    for name, unit in old.items():
        change = rules["change", name in new, unit == new.get(name), name in active]
        if change in (6, 8):  # stop-start, stop
            stop.add(name)
        elif change not in (0, 1, 3):  # none, same, idle
            raise ValueError(f"unexpected change decision {change}")

    # Independent fixed point on the old graph, without the planner's ordering.
    while True:
        cascade = {name for name in active - stop
                   if stop.intersection(old[name][1].get("requires", []))}
        if not cascade:
            break
        stop.update(cascade)
    kept = active - stop
    start = {name for name in new if rules["start", name in wanted, name not in kept]}
    return stop, start


def check(old, new, rules, lines):
    stop, start = actions(old, new, rules)
    expected = {f"stop {name}" for name in stop} | {f"start {name}" for name in start}
    if old != new:
        expected.add("rescan")
    if len(lines) != len(expected) or set(lines) != expected:
        raise AssertionError(f"expected exactly {sorted(expected)}, got {lines}")
    if not lines:
        return 0
    boundary = lines.index("rescan")
    checks = 0
    for graph, jobs, verb in ((old, stop, "stop"), (new, start, "start")):
        ranks = {}
        for name in jobs:
            position = lines.index(f"{verb} {name}")
            if (position < boundary) != (verb == "stop"):
                raise AssertionError(f"{verb} {name} on wrong side of rescan: {lines}")
            ranks[name] = abs(position - boundary) - 1
        for name in jobs:
            for deps in graph[name][1].values():
                for dep in jobs.intersection(deps):
                    if rules["ordered", ranks[name], ranks[dep]] != 1:
                        raise AssertionError(f"{verb} order for {name} -> {dep}: {lines}")
                    checks += 1
    return checks


def main():
    if not os.getenv("ENGINE"):
        raise SystemExit("Set ENGINE to the verified.engine executable from NixithOS")
    pairs = list(cases())
    rules = policy(os.environ["ENGINE"], max(len(g) for pair in pairs for g in pair))
    checks = 0
    with tempfile.TemporaryDirectory() as tmp:
        a, b = Path(tmp, "old.nith"), Path(tmp, "new.nith")
        for index, (old, new) in enumerate(pairs, 1):
            a.write_text(source(old))
            b.write_text(source(new))
            try:
                lines = sp.check_output([NITH, "plan", a, b], timeout=10, text=True)
                checks += check(old, new, rules, lines.splitlines())
            except (AssertionError, sp.SubprocessError) as error:
                raise AssertionError(
                    f"case {index}\nOLD\n{source(old)}NEW\n{source(new)}{error}") from error
    print(f"Rattle change/start/ordered: {len(pairs)} offline transitions, "
          f"{checks} ordered action pairs passed")
    print("Assumes converged boot. Python models reachability and stop propagation. "
          "Finite cases only, no live execution or proof of the planner.")


if __name__ == "__main__":
    main()
