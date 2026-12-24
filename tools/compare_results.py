#!/usr/bin/env python3
"""Compare test results by test name, not by totals. Dev-repo tool.

Each input is a JUnit XML file: `tools/suite.py` writes `<cache>/last-<mode>.xml` on every run, and
CI uploads `last-full.xml` of each platform in the artifact `suite-results-<os>`. Two runs can
report the same totals and still differ, one test passing where another skips, so this prints
each test whose outcome differs, with the outcome in each file.

Usage:
    python -B tools/compare_results.py <a.xml> <b.xml> [more.xml ...]
    python -B tools/compare_results.py --only-common <a.xml> <b.xml>   # ignore tests one run lacks

Exit codes: 0 every test has one outcome in every file, 1 some test differs, 2 a file is unreadable.
"""

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def outcomes(path):
    """{test id: outcome} for one JUnit file. An outcome is passed, failed, error or skipped."""
    found = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        parts = case.get("classname", "").split(".")
        # pytest writes a module path dotted, then the class names. tests/ holds no package folder.
        test = "/".join(parts[:2]) + ".py" + "".join(f"::{part}" for part in parts[2:]) + "::" + case.get("name", "")
        tags = {child.tag for child in case}
        outcome = "failed" if "failure" in tags else "error" if "error" in tags else \
            "skipped" if "skipped" in tags else "passed"
        # A test reported twice (a teardown error after a pass) keeps its worst outcome.
        rank = ["passed", "skipped", "failed", "error"]
        if test not in found or rank.index(outcome) > rank.index(found[test]):
            found[test] = outcome
    return found


def differences(runs, only_common=False):
    """[(test, [outcome or "absent" per run])] for each test whose outcomes differ."""
    tests = set().union(*runs)
    if only_common:
        tests = set.intersection(*(set(run) for run in runs))
    rows = []
    for test in sorted(tests):
        seen = [run.get(test, "absent") for run in runs]
        if len(set(seen)) > 1:
            rows.append((test, seen))
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--only-common", action="store_true", help="compare only the tests every file holds")
    args = parser.parse_args(argv)
    if len(args.files) < 2:
        parser.error("give at least two result files")
    try:
        runs = [outcomes(path) for path in args.files]
    except (OSError, ET.ParseError) as exc:
        print(f"compare_results: cannot read a result file: {exc}")
        return 2
    for path, run in zip(args.files, runs):
        counts = {o: sum(1 for v in run.values() if v == o) for o in ("passed", "skipped", "failed", "error")}
        print(f"{path}: {len(run)} test(s), " + ", ".join(f"{n} {o}" for o, n in counts.items()))
    rows = differences(runs, args.only_common)
    for test, seen in rows:
        print(f"DIFFERS {test}: " + " | ".join(seen))
    print(f"{len(rows)} test(s) differ")
    return 1 if rows else 0


if __name__ == "__main__":
    sys.exit(main())
