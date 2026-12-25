#!/usr/bin/env python3
"""Measure the context floors and write them as the pins of tests/test_context_floor.py. Dev-repo tool.

The floor test fails when a flow's always-load text grows past its pin. This tool derives each
floor with the function that test calls, and writes the number. It measures a copy of the markdown
with CRLF line endings, because the pins are defined on a CRLF checkout, so every platform reads
the same number.

A person or an agent runs it on purpose, after an edit whose growth is intended. No test and no CI
job runs it, because a pin that follows its floor stops nothing. Say in the commit message why a
floor moved.

After a merge, resolve every other conflict first and run it on the merged tree. It settles a
conflict in the test file by itself when both sides hold only pin lines, because it measures the
number again. It refuses any other conflict marker in the files that it reads, and --check refuses
that one too, because a conflicted file has no pin to compare.

Usage (from the plugin repo root, or with an absolute path):
    python -B tools/repin_floor.py            # write each floor as its pin, up or down
    python -B tools/repin_floor.py --check    # print key, floor, pin and slack, write nothing

Exit codes: 0 done, 1 --check found a floor above its pin, 2 refused and wrote nothing.
"""

import argparse
import ast
import re
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True  # keep the shipped scripts/ tree free of __pycache__

REPO = Path(__file__).resolve().parent.parent
PLUGIN_ROOT = REPO / "plugins" / "planwise"
PIN_FILE = REPO / "tests" / "test_context_floor.py"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from context_calibration import derive_structural_floor

# A pin line, with the trailing comment that a branch older than this tool still carries.
PIN_LINE = re.compile(r"^([A-Z]+)_FLOOR_PIN = ([0-9]+)[ \t]*(?:#[^\r\n]*)?(?=\r?$)", re.MULTILINE)
CONFLICT = re.compile(
    r"^<{7}[^\n]*\n(?P<ours>.*?)(?:^\|{7}[^\n]*\n.*?)?^={7}\r?\n(?P<theirs>.*?)^>{7}[^\n]*(?:\n|\Z)",
    re.MULTILINE | re.DOTALL,
)
# Any one of the four marker lines: a half-resolved merge can leave only the middle one.
MARKER = re.compile(rb"^(?:<{7}|\|{7}|={7}|>{7})(?: |\r?$)", re.MULTILINE)
PIN_SUFFIX = "_FLOOR_PIN"


class Refused(Exception):
    """The tool cannot give a true number, so it writes nothing."""


def settle_pin_conflicts(text):
    """Keep one side of each conflict whose two sides hold only the same pins."""
    def settle(match):
        sides = []
        for side in (match["ours"], match["theirs"]):
            if PIN_LINE.sub("", side).strip():
                return match[0]
            sides.append(sorted(name for name, _pin in PIN_LINE.findall(side)))
        return match["ours"] if sides[0] and sides[0] == sides[1] else match[0]

    return CONFLICT.sub(settle, text)


def read_pins(text):
    """{flow: pin} from the text of the test file."""
    if MARKER.search(text.encode("utf-8")):
        raise Refused(f"{PIN_FILE.name} holds a conflict that is not only pin lines. Resolve it, then run again")
    found = [(name.lower(), int(pin)) for name, pin in PIN_LINE.findall(text)]
    pins = dict(found)
    try:
        tree = ast.parse(text.encode("utf-8"))  # bytes, so a byte order mark reads as Python reads it
    except SyntaxError as exc:
        raise Refused(f"{PIN_FILE.name} is not valid Python: {exc}") from exc
    # Python decides what the file assigns, so a pin line in a form this tool cannot rewrite never hides.
    names = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id.endswith(PIN_SUFFIX)]
    used = sorted({node.id.removesuffix(PIN_SUFFIX).lower() for node in names})
    assigned = sorted(node.id.removesuffix(PIN_SUFFIX).lower() for node in names if isinstance(node.ctx, ast.Store))
    if not found or not used == assigned == sorted(name for name, _pin in found):
        raise Refused(f"{PIN_FILE.name} must hold one `<NAME>_FLOOR_PIN = <digits>` line for each of {used}, "
                      f"found {[name for name, _pin in found]} and assignments to {assigned}")
    return pins


def measure(plugin_root):
    """{flow: tokens} of the plugin tree, as a CRLF checkout holds it."""
    with tempfile.TemporaryDirectory() as tmp:
        for folder in ("handlers", "references", "skills"):
            for source in (plugin_root / folder).rglob("*.md"):
                data = source.read_bytes()
                name = source.relative_to(plugin_root)
                if MARKER.search(data):
                    raise Refused(f"{name.as_posix()} holds a conflict marker. Resolve it, then run again")
                try:
                    data.decode("utf-8")
                except UnicodeDecodeError as exc:  # the floor would count none of its always-load references
                    raise Refused(f"{name.as_posix()} is not valid UTF-8: {exc}") from exc
                copy = Path(tmp) / name
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_bytes(data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        floor = derive_structural_floor(tmp)
        for flow, entry in floor["subcommands"].items():
            for reference in entry["always_load"]:  # the floor counts an absent one as 0 bytes
                if not (Path(tmp) / "references" / reference).is_file():
                    raise Refused(f"the {flow} flow always loads references/{reference}, which does not exist")
    if not floor["skill"]["bytes"]:
        raise Refused(f"no skill body under {plugin_root}")
    return {flow: entry["tokens"] for flow, entry in floor["subcommands"].items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="print key, floor, pin and slack, and write nothing")
    args = parser.parse_args(argv)
    try:
        before = PIN_FILE.read_bytes().decode("utf-8")
        text = settle_pin_conflicts(before)
        pins = read_pins(text)
        if args.check and text != before:
            raise Refused(f"{PIN_FILE.name} holds a conflict on its pins. Run again without --check to settle it")
        floors = measure(PLUGIN_ROOT)
        missing = sorted(set(pins) - set(floors))
        if missing:
            raise Refused(f"no handler for the pinned flow(s) {missing}")
    except (Refused, OSError, UnicodeDecodeError) as exc:
        print(f"repin_floor: {exc}", file=sys.stderr)
        return 2

    if args.check:
        for flow, pin in pins.items():
            print(flow, floors[flow], pin, pin - floors[flow])
        return 1 if any(floors[flow] > pin for flow, pin in pins.items()) else 0

    after = PIN_LINE.sub(lambda match: f"{match[1]}_FLOOR_PIN = {floors[match[1].lower()]}", text)
    if after != before:
        PIN_FILE.write_bytes(after.encode("utf-8"))
    for flow, pin in pins.items():
        print(f"{flow} {pin} -> {floors[flow]} ({floors[flow] - pin:+d})")
    print(f"{PIN_FILE.name} {'written' if after != before else 'unchanged'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
