#!/usr/bin/env python3
"""Check review reason codes through the Rattle oracle's line protocol."""
import argparse
from itertools import permutations, product, zip_longest
from pathlib import Path
import subprocess


def review(enabled, command, argv, rows=()):
    fields = [enabled, command, argv]
    for row in rows:
        fields.extend(row)
    return "review " + " ".join(map(str, fields))


def valid_cases():
    yield "access 1 1 1 1 1 1 0 0", 1
    yield review(0, 0, 0), 10
    yield "confirm 1 1 1 1 1", 2
    yield review(1, 64, 64), 11
    yield "snapshot 1 1 0 1 0 0 0 0", 1
    yield "access 1 1 1 1 1 1 0 1", 2
    yield "access 1 1 1 1 1 1 1 1", 0
    yield "confirm 1 1 0 1 1", 0
    yield "snapshot 1 1 0 0 1 0 0 0", 0

    # Each pair is absent, denied, or permitted, in every possible row order.
    pairs = tuple(product((1, 2), repeat=2))
    for states in product((None, 0, 1), repeat=len(pairs)):
        decisions = {pair: state for pair, state in zip(pairs, states) if state is not None}
        listed = {command for command, _ in decisions}
        rows = [(permit, command, argv) for (command, argv), permit in decisions.items()]
        for command, argv in product(range(4), repeat=2):
            if not decisions:
                reason = 11
            elif command not in listed:
                reason = 12
            else:
                reason = {None: 13, 0: 14, 1: 15}[decisions.get((command, argv))]
            for ordered in permutations(rows):
                yield review(1, command, argv, ordered), reason

    # Repeated pairs elsewhere do not count as duplicate query matches.
    yield review(1, 1, 1, [(0, 2, 1), (1, 2, 1), (0, 1, 2)]), 13
    rows = [(label % 2, label, label) for label in range(1, 65)]
    for ordered in (rows, rows[::-1]):
        yield review(1, 1, 1, ordered), 15
        yield review(1, 64, 64, ordered), 14
        yield review(1, 64, 1, ordered), 13
        yield review(1, 0, 64, ordered), 12


def malformed_cases():
    yield from (
        "review", "review 1", "review 1 1", "review 1 1 1 0",
        "review 1 1 1 0 2", "review 1 1 1 0 2 2 1",
        "review 0 1 1 1 1 1", "review 1 1 1 1 0 1", "review 1 1 1 1 1 0",
    )
    fields = ["1", "1", "1", "1", "2", "2"]
    for index in (0, 3):
        for invalid in ("2", "01", "+1", "-1"):
            tokens = fields.copy()
            tokens[index] = invalid
            yield "review " + " ".join(tokens)
    for index in (1, 2, 4, 5):
        for invalid in ("65", "256", "00", "01", "+1", "-1", "1.0", "１"):
            tokens = fields.copy()
            tokens[index] = invalid
            yield "review " + " ".join(tokens)
    for first, last in product((0, 1), repeat=2):
        yield review(1, 1, 1, [(first, 1, 1), (1, 2, 2), (last, 1, 1)])
    rows = [(1, label, label) for label in range(1, 65)]
    yield review(1, 0, 0, [*rows, (1, 1, 2)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle", type=Path)
    oracle = parser.parse_args().oracle.resolve()

    def run(lines):
        data = "".join(f"{line}\n" for line in lines).encode()
        return subprocess.run([oracle], input=data, capture_output=True, check=False)

    cases = list(valid_cases())
    result = run(line for line, _ in cases)
    expected = [f"{reason}\n".encode() for _, reason in cases]
    actual = result.stdout.splitlines(keepends=True)
    for index, (want, got) in enumerate(zip_longest(expected, actual)):
        if want != got:
            line = cases[index][0] if index < len(cases) else "<end of input>"
            raise AssertionError(f"{line!r} produced {got!r}, expected {want!r}")
    if result.returncode != 0 or result.stderr:
        raise AssertionError(f"valid batch exited {result.returncode} with stderr {result.stderr!r}")

    invalid_count = 0
    for line in malformed_cases():
        result = run([line])
        if (result.returncode, result.stdout, result.stderr) != (2, b"", b""):
            raise AssertionError(
                f"{line!r} exited {result.returncode} with stdout {result.stdout!r} "
                f"and stderr {result.stderr!r}"
            )
        invalid_count += 1
    print(f"Checked {len(cases)} valid and {invalid_count} malformed oracle inputs")


if __name__ == "__main__":
    main()
