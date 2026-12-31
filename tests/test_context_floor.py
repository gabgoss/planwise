"""Ratchet on the folded always-load floor for the plan, run and backlog flows.

Derives the structural floor from the plugin tree with
`context_calibration.derive_structural_floor` and asserts each flow's token
figure stays at or below its pin. A split handler's Parts are folded into the
parent key, so the figure counts every Part (load per mode is not verified).

Run with:  python -m pytest tests/test_context_floor.py
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from context_calibration import derive_structural_floor

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"

# The pins are ceilings on CRLF checkout bytes, so an LF checkout passes with slack.
# Do not loosen the comparison: a tolerance would defeat the ratchet.
# Each line holds its number and nothing else, because a history here conflicts on
# every merge. Say why a floor moved in the commit message. `tools/repin_floor.py`
# measures the floors and writes these three numbers.
PLAN_FLOOR_PIN = 63764
RUN_FLOOR_PIN = 101723
BACKLOG_FLOOR_PIN = 55585

REPIN_HINT = "Cut the text, or re-pin from the plugin repo root: python -B tools/repin_floor.py"
MAX_LINE_LENGTH = 200

PINS = {"plan": PLAN_FLOOR_PIN, "run": RUN_FLOOR_PIN, "backlog": BACKLOG_FLOOR_PIN}

# Rule 6: the `run["includes_parts"]` assertion is armed when the `run.md` split
# lands (Sprint-12). Before that, this module asserts nothing about `run`'s
# `includes_parts`.


class TestContextFloor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.subcommands = derive_structural_floor(PLUGIN_ROOT)["subcommands"]

    def test_floor_keys_exist(self):
        for key in PINS:
            with self.subTest(key=key):
                self.assertIn(key, self.subcommands, f"floor dict has no {key!r} key")

    def test_floor_within_pins(self):
        for key, pin in PINS.items():
            with self.subTest(key=key):
                tokens = self.subcommands[key]["tokens"]
                self.assertGreater(tokens, 0, f"{key} floor is not above 0")
                self.assertLessEqual(tokens, pin, f"{key} floor {tokens} exceeds pin {pin}. {REPIN_HINT}")

    def test_floor_dict_has_no_part_keys(self):
        part_keys = [key for key in self.subcommands if "-Part-" in key]
        self.assertEqual(part_keys, [], "a Part key survived the fold")


class TestThisFileStaysMergeable(unittest.TestCase):
    def test_no_line_is_long(self):
        lines = Path(__file__).read_text(encoding="utf-8").splitlines()
        too_long = {number: len(line) for number, line in enumerate(lines, 1) if len(line) > MAX_LINE_LENGTH}
        self.assertEqual(too_long, {}, "a pin line holds its number only; the reason goes in the commit message")


class TestFloorCountsTheSkillBody(unittest.TestCase):
    def test_skill_frontmatter_is_not_counted(self):
        body = b"# body\r\n\r\n---\r\n\r\nafter a rule\r\n"
        fronts = (b"", b"---\nname: x\n---\n", b"---\r\nname: x\r\nallowed-tools: >-\r\n  Read(a)\r\n---\r\n")
        with tempfile.TemporaryDirectory() as tmp:
            skill = Path(tmp) / "skills" / "planwise" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            for front in fronts:
                with self.subTest(front=front):
                    skill.write_bytes(front + body)
                    self.assertEqual(derive_structural_floor(tmp)["skill"], {"lines": 5, "bytes": len(body)})


class TestFloorReportsEveryBreach(unittest.TestCase):
    def test_two_breaches_two_failures(self):
        # Two of the three keys breach their pins. One run must report both, so the
        # ratchet shows every breach and not only the first key in the loop.
        case = TestContextFloor("test_floor_within_pins")
        # An instance attribute skips setUpClass and the floor derivation.
        case.subcommands = {"plan": {"tokens": 10}, "run": {"tokens": 10}, "backlog": {"tokens": 10}}
        result = unittest.TestResult()
        with mock.patch.dict(PINS, {"plan": 5, "run": 5, "backlog": 50}):
            case.run(result)
        self.assertEqual(len(result.failures), 2)


if __name__ == "__main__":
    unittest.main()
