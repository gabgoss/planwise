"""Run one part of the full suite, and join the parts into one result. Dev-repo tool for CI.

The full suite outgrew the time limit of one CI job, so ci.yml runs it in parts on several runners. A job named
`Tests (<os>)`, the name that branch protection requires, then joins the parts and gives the verdict.

Usage:
    python -B tools/suite_part.py run 1 2 --out part      # the first of two parts, results in the folder part
    python -B tools/suite_part.py join parts --out whole  # every folder below parts that holds a part.json

`run` takes each n-th test file of the sorted list, so every file stands in exactly one part, also a new one. It calls
`tools/suite.py --tests`, copies its log and its JUnit file into `--out`, and writes `part.json` with the number of the part, the
number of parts, the test files and the exit code. The exit code is the one of the suite.

`join` writes `last-full.log` and `last-full.xml`, the two files that a run of `suite.py --full` leaves. It exits 1 and names
each fault when a part is missing or stands twice, when a part failed, when a part has no JUnit file, or when the parts together do not hold every
test file of this checkout. So a part that ran into its time limit never reads as a pass.
"""

import argparse
import json
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import suite

LOG, XML = "last-full.log", "last-full.xml"


def files_of(part, parts, files):
    """Each test file of one part. `part` counts from 1."""
    return sorted(files)[part - 1::parts]


def run(part, parts, out):
    if not 1 <= part <= parts:
        print(f"suite part: there is no part {part} of {parts}")
        return 2
    files = files_of(part, parts, suite._test_files())
    if not files:
        print(f"suite part: part {part} of {parts} holds no test file")
        return 2
    code = suite.main(["--no-cache", "--tests", *files])
    out.mkdir(parents=True, exist_ok=True)
    for name, source in ((LOG, "last-tests.log"), (XML, "last-tests.xml")):
        if (suite.CACHE / source).is_file():
            shutil.copyfile(suite.CACHE / source, out / name)
    (out / "part.json").write_text(json.dumps({"part": part, "of": parts, "files": files, "returncode": code}), encoding="utf-8")
    return code


def faults(parts, files):
    """What keeps these parts from being one full run. `parts` holds the content of each part.json, and `files` every test file."""
    if not parts:
        return ["no part left a result"]
    found, counts = [], sorted({part["of"] for part in parts})
    if len(counts) > 1:
        return [f"the parts belong to different splits: {counts}"]
    numbers = [part["part"] for part in parts]
    found += [f"part {n} of {counts[0]} left no result" for n in range(1, counts[0] + 1) if n not in numbers]
    found += [f"part {n} stands {numbers.count(n)} times" for n in sorted(set(numbers)) if numbers.count(n) > 1]
    found += [f"part {part['part']} ended with exit code {part['returncode']}" for part in parts if part["returncode"] != 0]
    ran = {name for part in parts for name in part["files"]}
    found += [f"no part ran {name}" for name in sorted(set(files) - ran)]
    return found


def join(folder, out):
    folders = sorted(path.parent for path in folder.rglob("part.json"))
    parts = [json.loads((path / "part.json").read_text(encoding="utf-8")) for path in folders]
    found = faults(parts, suite._test_files())
    out.mkdir(parents=True, exist_ok=True)
    whole = ET.Element("testsuites")
    with open(out / LOG, "wb") as log:
        for path in folders:
            if (path / LOG).is_file():
                log.write((path / LOG).read_bytes() + b"\n")
            try:
                root = ET.parse(path / XML).getroot()
            except (OSError, ET.ParseError) as exc:
                found.append(f"{path.name}: no readable JUnit file ({type(exc).__name__})")
                continue
            whole.extend([root] if root.tag == "testsuite" else list(root))
    ET.ElementTree(whole).write(out / XML, encoding="utf-8", xml_declaration=True)
    print(f"{len(parts)} part(s), {sum(1 for _ in whole.iter('testcase'))} test(s), {len(found)} fault(s)")
    for fault in found:
        print(f"::error::{fault}")
    return 1 if found else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run", help="run one part")
    one.add_argument("part", type=int)
    one.add_argument("parts", type=int)
    one.add_argument("--out", type=Path, required=True)
    all_of_them = commands.add_parser("join", help="join the results of all parts")
    all_of_them.add_argument("folder", type=Path)
    all_of_them.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    return run(args.part, args.parts, args.out) if args.command == "run" else join(args.folder, args.out)


if __name__ == "__main__":
    sys.exit(main())
