"""Every shipped copy of a tier threshold states both tier values.

The Pro/Max table under ``### Threshold Formulas`` in
``references/session-context-budget.md`` is the one source of
``meta_plan_threshold`` and ``practical_session_limit``. Other shipped files
restate the values where a reader needs them. A line that states only one tier's
value tells a reader on the other tier the wrong number, so each such line must
state both.

The check reads one line at a time. It cannot see a figure on a line that names
none of a variable, a plan type and the "files + growth" total.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
SOURCE = PLUGIN_ROOT / "references" / "session-context-budget.md"
HEADING = "### Threshold Formulas"

# What makes a line a statement of each threshold.
NAMES = {
    "meta_plan_threshold": re.compile(r"meta_plan_threshold|meta-plan|standard plan", re.IGNORECASE),
    "practical_session_limit": re.compile(r"practical_session_limit|files \+ growth", re.IGNORECASE),
}

# The lines as they read before each one stated both values, with the threshold
# each one states.
KNOWN_BAD = (
    ("**When:** Total context exceeds ~100K tokens, or the user explicitly requests a Meta-Plan.",
     "meta_plan_threshold"),
    ("3. **Confirm context exceeds 100K:** Sum total source tokens. If < 100K, recommend Standard plan instead",
     "meta_plan_threshold"),
    ("#### Standard Plan (< 100K context)", "meta_plan_threshold"),
    ("#### With Meta-Plan (> 100K context needed)", "meta_plan_threshold"),
    ("> - [ ] If > 100K needed, Meta-Plan pattern documented", "meta_plan_threshold"),
    ("> - [ ] Total context estimate: Files + Growth < 100K", "practical_session_limit"),
    ("> | Total context (files + growth) < 100K | Session hits ceiling, loses ability to iterate |",
     "practical_session_limit"),
)


def canonical_values(text: str) -> dict[str, tuple[int, int]]:
    """``{variable: (pro, max)}`` from the table under the threshold heading."""
    _, found, section = text.partition(HEADING)
    if not found:
        raise AssertionError(f"{SOURCE.name} has no '{HEADING}' heading")
    values = {}
    for variable in NAMES:
        row = re.search(rf"^\| `{variable}` \| ([\d,]+) \| ([\d,]+) \|", section, re.MULTILINE)
        if row is None:
            raise AssertionError(f"{SOURCE.name} has no `{variable}` row under '{HEADING}'")
        values[variable] = (int(row[1].replace(",", "")), int(row[2].replace(",", "")))
    return values


def states(line: str, value: int) -> bool:
    """True when the line writes ``value``, as ``100K`` or as ``100,000``."""
    spellings = rf"{value // 1000}[Kk]|{value:,}|{value}"
    return re.search(rf"(?<![\d,.])(?:{spellings})(?![\w]|[,.]\d)", line) is not None


def one_tier_only(line: str, values: dict[str, tuple[int, int]]) -> list[str]:
    """The thresholds the line names while it states one tier's value and not the other."""
    found = [
        variable for variable, (pro, top) in values.items()
        if NAMES[variable].search(line) and states(line, pro) != states(line, top)
    ]
    # The two thresholds share the Pro value. A line that gives both values of the
    # session limit, and only mentions a plan type, gives no Meta value to complete.
    session = "practical_session_limit"
    if ("meta_plan_threshold" in found and "meta_plan_threshold" not in line
            and NAMES[session].search(line) and all(states(line, value) for value in values[session])):
        found.remove("meta_plan_threshold")
    return found


class TierThresholdSites(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.values = canonical_values(SOURCE.read_text(encoding="utf-8"))
        cls.lines = [
            (path.relative_to(PLUGIN_ROOT).as_posix(), number, line)
            for path in sorted(PLUGIN_ROOT.rglob("*.md")) if path != SOURCE
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        ]

    def test_every_shipped_line_states_both_tiers(self) -> None:
        breaches = [
            f"{path}:{number} states one tier of {', '.join(found)}: {line.strip()[:160]}"
            for path, number, line in self.lines
            if (found := one_tier_only(line, self.values))
        ]
        self.assertEqual(breaches, [], "\n" + "\n".join(breaches))

    def test_the_walk_sees_each_threshold(self) -> None:
        for variable, pattern in NAMES.items():
            with self.subTest(variable=variable):
                self.assertTrue([1 for _, _, line in self.lines if pattern.search(line)])
        self.assertIn(
            "handlers/plan-discovery.md",
            {path for path, _, line in self.lines if "meta_plan_threshold" in line},
        )

    def test_a_one_tier_line_is_reported(self) -> None:
        for line, variable in KNOWN_BAD:
            with self.subTest(line=line):
                self.assertEqual(one_tier_only(line, self.values), [variable])
        top = self.values["practical_session_limit"][1]
        self.assertEqual(
            one_tier_only(f"`practical_session_limit` = {top:,} tokens", self.values),
            ["practical_session_limit"],
        )

    def test_a_two_tier_line_is_accepted(self) -> None:
        pro, top = self.values["practical_session_limit"]
        session = f"`practical_session_limit` ({pro // 1000}K on Pro, {top // 1000}K on Max)"
        for line in (session, f"In a Standard plan, keep each session under {session}"):
            with self.subTest(line=line):
                self.assertEqual(one_tier_only(line, self.values), [])


if __name__ == "__main__":
    unittest.main()
