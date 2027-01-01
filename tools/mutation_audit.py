#!/usr/bin/env python3
"""Prove that each handler a simulated OSError reaches has a test that needs it. Dev-repo tool.

tests/simulated_error.py proves that a simulated error fires. It cannot prove that the test checks
what the handler does: a test can pass with the handler removed, because another handler catches
the error or because its assertions do not look. This audit removes each handler in turn and
counts the tests that then fail.

1. Run every test file that simulates an OSError (tools/simulated_sites.py finds them) with the
   pytest plugin tools/reach_probe.py, which records each simulated error and who caught it.
2. Name the catcher of each error: the first `except` clause in plugins/planwise/scripts/ whose
   type matches it. A `with` or `finally` frame only cleans up, so the walk goes past it.
3. For each catcher, in a copy of the repo, empty the clause's type to `()`, which matches nothing,
   and run the tests whose error it caught. A test that passes in the unchanged copy and fails in
   the changed one needs the handler.

A handler that no test needs is a finding. Some handlers act on one platform only (a Windows retry
re-raises at once elsewhere), so CI runs the audit on each platform with --out and gates the
merged results with --merge: a handler passes when a test needs it on at least one platform.

The audit of one platform is long, so --part N/M audits what every M-th test reaches, and CI runs the
parts on several runners. --merge joins them: a handler that two parts reach passes when a test of any
part needs it. With a part missing, or a test that no part ran, --merge names each fault and judges no
handler. --expect names the platforms that must be there, and holds the parts against every file that
simulates an OSError.

Usage, from anywhere:
    python -B tools/mutation_audit.py                       # report this platform
    python -B tools/mutation_audit.py --gate                # also exit 1 on a handler no test needs
    python -B tools/mutation_audit.py --out audit-linux.json
    python -B tools/mutation_audit.py --merge audit-linux.json audit-win32.json
    python -B tools/mutation_audit.py --part 1/2 --out audit-linux-1.json
    python -B tools/mutation_audit.py --merge audit-*.json --expect linux win32
    python -B tools/mutation_audit.py --linux                # the same audit in the Linux container

Exit codes: 0 every handler is needed (or the run only reports), 1 a handler no test needs
(with --gate or --merge) or a part with no result (with --merge), 2 the audit could not run.
"""

import argparse
import ast
import builtins
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
SCRIPTS = "plugins/planwise/scripts/"
WORK = REPO / ".pytest_cache" / "mutation-audit"
COPY_IGNORE = shutil.ignore_patterns(".git", ".pytest_cache", "__pycache__", ".ruff_cache", "node_modules")

sys.path.insert(0, str(TOOLS))
import simulated_sites
import suite_part

# ------------------------------------------------------------------ probe

def run_probe(files, workers, part=(1, 1)):
    """Run one part of the tests of `files` under the reach probe. Returns (event rows, pytest exit code)."""
    out = WORK / "events"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", REACH_OUT=str(out), REACH_PART=f"{part[0]}/{part[1]}",
               PYTHONPATH=os.pathsep.join(filter(None, [str(TOOLS), os.environ.get("PYTHONPATH")])))
    cmd = [sys.executable, "-B", "-m", "pytest", "-q", "-p", "reach_probe", "-p", "no:cacheprovider",
           "-c", str(REPO / "pytest.ini"), *files]
    if workers > 1:
        cmd += ["-n", str(workers), "--dist", "loadfile"]
    code = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, check=False).returncode
    rows = []
    for log in sorted(out.glob("events-*.jsonl")):
        rows += [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows, code


# --------------------------------------------------------------- catchers

def _rel(path):
    path = path.replace("\\", "/")
    at = path.rfind("/" + SCRIPTS)
    return path[at + 1:] if at >= 0 else None


def _names(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            yield sub.id
        elif isinstance(sub, ast.Attribute):
            yield sub.attr


def _mro(type_name):
    cls = getattr(builtins, type_name, OSError)  # a test's own OSError subclass reads as OSError
    return {base.__name__ for base in cls.__mro__}


class Sources:
    """Parsed plugin scripts, by repo-relative path."""

    def __init__(self, root):
        self.root = root
        self.trees = {}

    def clause(self, rel, line, type_name):
        """The except clause that catches `type_name` in the try whose handler code starts at `line`.

        sys.monitoring reports the line of the try's FIRST except clause, so the match is the first
        clause of that try whose type names a class in the error's MRO. None for a `with` or
        `finally` frame, which re-raises.
        """
        if rel not in self.trees:
            self.trees[rel] = ast.parse((self.root / rel).read_bytes())
        mro = _mro(type_name)
        for node in ast.walk(self.trees[rel]):
            if isinstance(node, ast.Try) and node.handlers and node.handlers[0].lineno == line:
                for handler in node.handlers:
                    if handler.type is None or mro & set(_names(handler.type)):
                        return handler
        return None


def catchers(rows, root=REPO):
    """{key: {"file", "line", "clause", "qual", "tests"}} for each plugin-script clause that caught a
    simulated error in a passing test, and the list of errors no plugin script caught."""
    sources = Sources(root)
    found, outside = {}, []
    for row in rows:
        if row["outcome"] != "passed":
            continue
        test = row["test"].split("[")[0]
        for rec in row["raises"]:
            caught = None
            for entry in rec["handlers"]:
                path, line, qual = entry.rsplit(":", 2)
                rel = _rel(path)
                if rel is None or line == "cleanup":  # a with or finally frame passes the error on
                    continue
                handler = sources.clause(rel, int(line), rec["type"])
                if handler is not None:
                    text = ast.get_source_segment((root / rel).read_text(encoding="utf-8"), handler.type) if handler.type else ""
                    caught = (rel, handler.lineno, text, qual)
                    break
            if caught is None:
                outside.append({"test": test, "type": rec["type"], "handlers": rec["handlers"]})
                continue
            rel, line, text, qual = caught
            key = f"{rel}:{line}"
            slot = found.setdefault(key, {"file": rel, "line": line, "clause": text, "qual": qual, "tests": set()})
            slot["tests"].add(test)
    return found, outside


# -------------------------------------------------------------- mutation

def mutated_source(data, line):
    """`data` with the except clause at `line` changed to match nothing."""
    tree = ast.parse(data)
    handler = next(n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.lineno == line)
    lines = data.splitlines(keepends=True)
    if handler.type is None:  # a bare `except:`
        at = sum(len(x) for x in lines[: line - 1]) + handler.col_offset + len(b"except")
        return data[:at] + b" ()" + data[at:]
    start = sum(len(x) for x in lines[: handler.type.lineno - 1]) + handler.type.col_offset  # ast columns count bytes
    end = sum(len(x) for x in lines[: handler.type.end_lineno - 1]) + handler.type.end_col_offset
    return data[:start] + b"()" + data[end:]


def _junit(path):
    verdict = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        parts = case.get("classname", "").split(".")
        key = "/".join(parts[:2]) + ".py" + "".join(f"::{p}" for p in parts[2:]) + "::" + case.get("name", "").split("[")[0]
        state = "failed" if any(c.tag in ("failure", "error") for c in case) else \
            "skipped" if any(c.tag == "skipped" for c in case) else "passed"
        if verdict.get(key) != "failed":
            verdict[key] = state
    return verdict


def run_tests(copy, tests, label):
    xml = copy.parent / f"{copy.name}-{label}.xml"
    xml.unlink(missing_ok=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", str(copy / "pytest.ini"),
                    f"--junitxml={xml}", *sorted(tests)], cwd=copy, env=env, capture_output=True, check=False)
    return _junit(xml) if xml.is_file() else {}


def mutate_all(found, workers):
    """Fill each catcher's `needed_by` and `baseline_failed`, mutating in `workers` repo copies at once."""
    keys = sorted(found)
    workers = max(1, min(workers, len(keys)))
    copies = []
    for number in range(workers):
        copy = WORK / f"copy-{number}"
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(REPO, copy, ignore=COPY_IGNORE)
        copies.append(copy)
    every = sorted(set().union(*(found[k]["tests"] for k in keys))) if keys else []
    baseline = run_tests(copies[0], every, "baseline") if every else {}

    def one(job):
        index, key = job
        copy = copies[index % workers]
        entry = found[key]
        path = copy / entry["file"]
        original = path.read_bytes()
        try:
            path.write_bytes(mutated_source(original, entry["line"]))
            verdict = run_tests(copy, entry["tests"], "mutant")
        finally:
            path.write_bytes(original)
        return key, verdict

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        # One job per copy at a time: job i runs in copy i % workers, so a copy is never shared.
        for start in range(0, len(keys), workers):
            for key, verdict in pool.map(one, list(enumerate(keys))[start:start + workers]):
                entry = found[key]
                usable = {t for t in entry["tests"] if baseline.get(t) == "passed"}
                entry["needed_by"] = sorted(t for t in usable if verdict.get(t) == "failed")
                entry["baseline_failed"] = sorted(set(entry["tests"]) - usable)
    for copy in copies:
        shutil.rmtree(copy, ignore_errors=True)


# ----------------------------------------------------------------- report

def uncounted(rows):
    """The passing tests that raised a simulated error tests/simulated_error.py did not count.

    tools/simulated_sites.py cannot see an error held in a variable (`raise error`, `side_effect=full`).
    The probe sees every one that a `raise` statement in tests/ or a mock raises, counted or not.
    """
    return sorted({row["test"].split("[")[0] for row in rows if row["outcome"] == "passed"
                   for rec in row["raises"] if not rec.get("counted", True)})


def report(found, outside, platform, missed=()):
    handlers = []
    for key in sorted(found):
        entry = found[key]
        handlers.append({"key": key, "file": entry["file"], "line": entry["line"], "clause": entry["clause"],
                         "qual": entry["qual"], "tests": sorted(entry["tests"]),
                         "needed_by": entry.get("needed_by", []), "baseline_failed": entry.get("baseline_failed", [])})
    return {"platform": platform, "handlers": handlers, "caught_outside_scripts": outside, "uncounted": list(missed)}


def unneeded(results):
    """Keys no test needs on any of the platforms in `results`."""
    keys = {h["key"] for r in results for h in r["handlers"]}
    return sorted(k for k in keys if not any(h["needed_by"] for r in results for h in r["handlers"] if h["key"] == k))


def part_record(rows, files, part):
    """What --merge needs to see a lost part or a lost test. Only an audit that ran to its end writes it, so `returncode` is 0."""
    return {"part": part[0], "of": part[1], "files": list(files), "returncode": 0,
            "ran": sorted({row["test"].split("[")[0] for row in rows}), "collected": max(row["collected"] for row in rows)}


def faults(results, platforms, files):
    """What keeps `results` from being the whole audit of `files` on each of `platforms`."""
    found = []
    for platform in platforms:
        parts = [r for r in results if r["platform"] == platform]
        found += [f"{platform}: {fault}" for fault in suite_part.faults(parts, files)]
        ran = {test for r in parts for test in r["ran"]}
        collected = max((r["collected"] for r in parts), default=0)
        if len(ran) < collected:
            found.append(f"{platform}: the parts ran {len(ran)} of {collected} tests")
    return found


def merge(paths, expect):
    """Judge the results of every part and platform together. Returns the exit code."""
    results, found = [], []
    for path in paths:
        try:
            results.append(json.loads(Path(path).read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            found.append(f"{path}: no readable result ({type(exc).__name__})")
    platforms = expect or sorted({r["platform"] for r in results})
    files = simulated_files() if expect else sorted({name for r in results for name in r["files"]})
    found += faults(results, platforms, files)
    if found:
        for fault in found:
            print(f"::error::{fault}")
        print(f"mutation audit: {len(found)} fault(s), so no handler was judged")
        return 1
    missing = unneeded(results)
    names = ", ".join(sorted({r["platform"] for r in results}))
    for key in missing:
        print(f"NOT NEEDED {key}: no test fails without this handler on {names}")
    missed = sorted({t for r in results for t in r.get("uncounted", [])})
    for test in missed:
        print(f"UNCOUNTED  {test}: raised a simulated OSError that skipped tests/simulated_error.py")
    print(f"mutation audit: {len({h['key'] for r in results for h in r['handlers']})} handler(s) on {names}, "
          f"{len(missing)} no test needs, {len(missed)} test(s) with an uncounted simulated error")
    return 1 if missing or missed else 0


def simulated_files():
    return sorted({site["file"] for site in simulated_sites.scan()[0]})


def part_number(text):
    """`N/M` as two numbers, where part N of M exists."""
    part, _, parts = text.partition("/")
    if not (part.isdecimal() and parts.isdecimal() and 1 <= int(part) <= int(parts)):
        raise argparse.ArgumentTypeError(f"there is no part {text}. Write N/M, such as 1/2")
    return int(part), int(parts)


def print_report(result):
    for h in result["handlers"]:
        mark = "needed" if h["needed_by"] else "NOT NEEDED"
        print(f"{mark:10} {h['key']} except {h['clause'] or '(bare)'} in {h['qual']}: "
              f"{len(h['needed_by'])} of {len(h['tests'])} test(s) fail without it")
    for item in result["caught_outside_scripts"]:
        print(f"outside    {item['test']}: {item['type']} caught by no plugin script clause")
    for test in result.get("uncounted", []):
        print(f"UNCOUNTED  {test}: raised a simulated OSError that skipped tests/simulated_error.py")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", help="write the result as JSON to this path")
    parser.add_argument("--gate", action="store_true", help="exit 1 when a handler no test needs is found")
    parser.add_argument("--merge", nargs="+", metavar="JSON", help="gate the results of several platforms or parts")
    parser.add_argument("--expect", nargs="+", metavar="PLATFORM", help="the platforms that --merge must find, such as linux win32")
    parser.add_argument("--part", type=part_number, default=(1, 1), metavar="N/M", help="audit what every M-th test reaches, from test N on")
    parser.add_argument("-n", "--workers", type=int, default=min(16, max(4, (os.cpu_count() or 4) // 2)))
    parser.add_argument("--linux", action="store_true",
                        help="run the audit in the Linux container of tools/suite.py --linux; the JSON lands at --out, or in .pytest_cache/mutation-audit")
    parser.add_argument("files", nargs="*", help="test files to audit (default: every file with a simulated OSError)")
    args = parser.parse_args(argv)
    if args.gate and args.part[1] > 1:
        parser.error("--gate judges a whole audit. Write each part with --out and judge them with --merge")

    if args.linux:
        import suite

        part, parts = args.part
        name = "mutation-audit-linux.json" if parts == 1 else f"mutation-audit-linux-{part}.json"
        forward = ["--out", f"/out/{name}", "--part", f"{part}/{parts}", "-n", str(args.workers), *(["--gate"] if args.gate else []), *args.files]
        written = suite.LINUX_CACHE / "out" / name
        written.unlink(missing_ok=True)  # a run that does not start, as without Docker, leaves the folder as it was
        code = suite.run_linux(forward, suite.DEFAULT_WAIT, tool="tools/mutation_audit.py")
        if written.is_file():  # the next Linux run clears that folder, and --merge needs every part
            kept = Path(args.out) if args.out else WORK / name
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(written, kept)
            print(f"  result: {kept}")
        return code

    if args.merge:
        return merge(args.merge, args.expect)

    start = time.monotonic()
    files = args.files or simulated_files()
    rows, code = run_probe(files, args.workers, args.part)
    if not rows:
        print(f"mutation audit: the probe recorded no test (pytest exit {code}), so nothing was audited")
        return 2
    found, outside = catchers(rows)
    mutate_all(found, args.workers)
    result = report(found, outside, sys.platform, uncounted(rows)) | part_record(rows, files, args.part)
    print_report(result)
    missing = unneeded([result])
    print(f"mutation audit: {len(rows)} test(s) in {len(files)} file(s), {len(found)} handler(s), "
          f"{len(missing)} no test needs, {len(result['uncounted'])} test(s) with an uncounted simulated error, "
          f"{round(time.monotonic() - start)} s")
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=1), encoding="utf-8")
    return 1 if args.gate and (missing or result["uncounted"]) else 0


if __name__ == "__main__":
    sys.exit(main())
