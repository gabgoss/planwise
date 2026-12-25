"""Every shipped copy of a bytes-per-token ratio is a cell the code holds.

``BYTES_PER_TOKEN`` in ``scripts/read_limits.py`` is the one source. The table
under ``### Read-Tool Hard Limits`` in
``references/session-context-budget.md`` is its prose copy. Other shipped files
restate single ratios where a reader needs them. A ratio that no cell holds
gives a reader a different read-gate position than the scripts give.

The line walk reads only lines that name the unit, such as ``B/tok``. The class
guide table and the Check 017 bands name no unit on their number lines, so each
has its own test.

The walk is a reading of prose, so it has limits. It does not see a ratio
written with no unit outside those two places. It reads one-decimal numbers
only. It ties a ratio to the model names before it in the same clause, or to a
"for" or "on" name right after it.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from read_limits import BYTES_PER_TOKEN

SOURCE = PLUGIN_ROOT / "references" / "session-context-budget.md"
HEADING = "### Read-Tool Hard Limits"
CLASS_GUIDE = PLUGIN_ROOT / "references" / "task-content-fidelity.md"
CODE = PLUGIN_ROOT / "scripts" / "read_limits.py"

# A line that states a ratio names the unit.
SELECT = re.compile(r"B/tok|bytes/token|bytes[- ]per[- ]token", re.IGNORECASE)
# One decimal digit. This skips a version such as 2.1.296, a measurement such as
# 1.465 and a multiplier such as "0.5 ×". A ratio that ends a sentence or is
# bolded is still read.
RATIO = re.compile(r"(?<![\d.v])(\d\.\d)(?!\.?\d)(?!\s*[×x])(?!\s+\*\s)")
NAME = r"(opus|sonnet|fable|haiku|claude 5)"
MENTION = re.compile(rf"\b{NAME}\b", re.IGNORECASE)
# A model version that can stand beside a name. None of them is a ratio cell.
# 3.x and 4.0 are left out on purpose: each is also a ratio someone can write.
VERSIONS = r"(?:4\.[1-9]|5\.[0-9])"
MODEL_VERSION = re.compile(VERSIONS)
# The place a version takes: after a name, as in "haiku-4.5" or "Opus (5.5/5.6".
VERSION_SLOT = re.compile(
    rf"\b(?:opus|sonnet|fable|haiku)[\s\-*(`]*(?:{VERSIONS}(?:\s*[/,]\s*|\s+(?:and|or)\s+))*$",
    re.IGNORECASE,
)
# What joins two names into one group, as in "sonnet/haiku" or "Opus 5 and Fable".
# Backticks and asterisks are removed before the match.
JOINER = re.compile(
    rf"(?:[\s\-]+(?:{VERSIONS}|\d))?"
    r"(?:\s*[/&+]\s*|\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+(?:(?:a|an|the)\s+)?)"
    r"(?:claude[\s\-]+)?",
    re.IGNORECASE,
)
# A name's reach ends at a semicolon or at the end of a sentence.
CLAUSE_END = re.compile(r";|\.\s")
# A name that follows its ratio, as in "3.5 B/tok for Haiku".
NAMED_AFTER = re.compile(
    rf"\**\s*(?:B/tok|bytes/token|bytes per token)?\s+(?:for|on)\s+[`*]*(?={NAME}\b)", re.IGNORECASE
)

CLAUDE_5 = ("opus", "sonnet", "fable")
TABLE_CLASSES = ("dense-md", "prose", "code", "notebook", "json")
GUIDE_ROWS = {
    "Dense markdown": "dense-md",
    "Prose": "prose",
    "Docs with code": "code",
    "Jupyter notebook": "notebook",
    "Raw JSON": "json",
}
# The guide's one class that the code holds no cell for.
GUIDE_UNMEASURED = "Wide-line reference docs"
BAND = re.compile(r"`\[(\d\.\d), \d\.\d\]` for (?:the )?(Claude 5 family|Haiku)")

# The review reference's read-gate line as it read before it pointed to the table.
SUPERSEDED = (
    "**Read gates (FIXED constants, evaluated per the file's assigned-model bytes-per-token ratio, "
    "in priority order tokens → bytes → lines):** `bytes ÷ {model-family B/tok — opus/fable 2.6, "
    "sonnet/haiku 3.7 gate-conservative}` ≥ `25000` (page cap), warn ≥ `22000`; OR byte ≥ `262144` "
    "(256 KiB), warn ≥ `245760` (240 KiB); OR ≥ `2000` lines (defensive first-page window)."
)


def joined(line: str, left: re.Match, right: re.Match) -> bool:
    """True when two model mentions belong to one group."""
    return JOINER.fullmatch(re.sub(r"[`*]", "", line[left.end():right.start()])) is not None


def families_of(mention: re.Match) -> tuple[str, ...]:
    name = mention[1].lower()
    return CLAUDE_5 if name == "claude 5" else (name,)


def named_group(line: str, start: int, end: int) -> set[str]:
    """The families the ratio at ``line[start:end]`` is stated for.

    A name that follows the ratio with "for" or "on" wins. Otherwise it is the
    last group of names before the ratio in the same clause.
    """
    after = NAMED_AFTER.match(line, end)
    if after:
        mentions = list(MENTION.finditer(line, after.end()))
        group = mentions[:1]
        for mention in mentions[1:]:
            if not joined(line, group[-1], mention):
                break
            group.append(mention)
    else:
        breaks = [found.end() for found in CLAUSE_END.finditer(line, 0, start)]
        mentions = list(MENTION.finditer(line, breaks[-1] if breaks else 0, start))
        group = mentions[-1:]
        for mention in reversed(mentions[:-1]):
            if not joined(line, mention, group[0]):
                break
            group.insert(0, mention)
    return {family for mention in group for family in families_of(mention)}


def unmeasured(line: str) -> list[str]:
    """The ratios on ``line`` that the model families named for them do not hold.

    A group such as "sonnet/haiku" passes only when every family in it holds the
    value. With no family named, any cell passes.
    """
    every_cell = {value for cells in BYTES_PER_TOKEN.values() for value in cells.values()}
    found = []
    for match in RATIO.finditer(line):
        if MODEL_VERSION.fullmatch(match[1]) and VERSION_SLOT.search(line, 0, match.start()):
            continue
        named = named_group(line, match.start(), match.end())
        groups = [set(BYTES_PER_TOKEN[family].values()) for family in named]
        cells = set.intersection(*groups) if groups else every_cell
        if float(match[1]) not in cells:
            found.append(match[1])
    return found


def shipped_ratio_lines() -> list[tuple[str, int, str]]:
    """``(path, line number, line)`` for every shipped line that names the unit."""
    return [
        (path.relative_to(PLUGIN_ROOT).as_posix(), number, line)
        for pattern in ("*.md", "*.py")
        for path in sorted(PLUGIN_ROOT.rglob(pattern)) if path != CODE
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if SELECT.search(line)
    ]


class BytesPerTokenSites(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.lines = shipped_ratio_lines()

    def test_the_canonical_table_matches_read_limits(self) -> None:
        _, found, rest = SOURCE.read_text(encoding="utf-8").partition(HEADING)
        self.assertTrue(found, f"{SOURCE.name} has no '{HEADING}' heading")
        section = re.split(r"^#{1,3} ", rest, maxsplit=1, flags=re.MULTILINE)[0]
        rows = {
            row[1].lower(): [float(value) for value in RATIO.findall(row[0].split("|")[-2])]
            for row in re.finditer(r"^\| (Opus|Sonnet|Fable|Haiku) [\d.]+ \|[^\r\n]*", section, re.MULTILINE)
        }
        self.assertEqual(set(rows), set(BYTES_PER_TOKEN))
        for family, values in rows.items():
            with self.subTest(family=family):
                self.assertEqual(values, [BYTES_PER_TOKEN[family][name] for name in TABLE_CLASSES])

    def test_every_shipped_ratio_is_a_measured_cell(self) -> None:
        breaches = [
            f"{path}:{number} states {value}"
            for path, number, line in self.lines
            for value in unmeasured(line)
        ]
        self.assertEqual(breaches, [], "\n" + "\n".join(breaches))

    def test_the_walk_sees_ratio_lines(self) -> None:
        stated = [path for path, _, line in self.lines if RATIO.search(line)]
        self.assertGreaterEqual(len(stated), 10)
        self.assertIn("references/plans-schema.md", stated)

    def test_the_class_guide_matches_read_limits(self) -> None:
        text = CLASS_GUIDE.read_text(encoding="utf-8")
        _, found, rest = text.partition("| Content class | Bytes/token |")
        self.assertTrue(found, f"{CLASS_GUIDE.name} has no class guide table")
        seen = set()
        for row in rest.split("\n\n", 1)[0].splitlines()[2:]:
            cells = [cell.strip(" >") for cell in row.split("|")]
            if len(cells) < 4 or cells[1].startswith(GUIDE_UNMEASURED):
                continue
            stated = re.match(r"~(\d\.\d)", cells[2])
            if stated is None:
                continue
            name = next((cls for label, cls in GUIDE_ROWS.items() if cells[1].startswith(label)), None)
            with self.subTest(row=cells[1]):
                self.assertIsNotNone(name, "a row with a ratio names a class the test does not map")
                for family in CLAUDE_5:
                    self.assertEqual(float(stated[1]), BYTES_PER_TOKEN[family][name], family)
            seen.add(name)
        self.assertEqual(seen, set(GUIDE_ROWS.values()))

    def test_the_band_floors_are_the_json_cells(self) -> None:
        bands = BAND.findall(CLASS_GUIDE.read_text(encoding="utf-8"))
        self.assertEqual(sorted(name for _, name in bands), ["Claude 5 family", "Haiku"])
        for floor, name in bands:
            for family in (("haiku",) if name == "Haiku" else CLAUDE_5):
                with self.subTest(family=family):
                    self.assertEqual(float(floor), BYTES_PER_TOKEN[family]["json"])

    def test_a_superseded_ratio_is_reported(self) -> None:
        for line, value in (
            (SUPERSEDED, "3.7"),
            ("sonnet 3.5 B/tok", "3.5"),
            ("the B/tok ratio is 3.7.", "3.7"),
            ("use **3.7** B/tok", "3.7"),
            ("sonnet/haiku 3.5 B/tok", "3.5"),
            ("Opus 5, Sonnet 5 and Haiku 3.5 B/tok", "3.5"),
            ("Claude 5 family 3.5 B/tok", "3.5"),
            ("Sonnet 3.7 B/tok", "3.7"),
            ("B/tok: opus/fable 2.6, Haiku/Sonnet 3.7", "3.7"),
            ("| Sonnet 3.7 | B/tok", "3.7"),
            ("Sonnet 3.7 (B/tok)", "3.7"),
            ("`sonnet`/`haiku` 3.5 B/tok", "3.5"),
            ("Sonnet 4.6/Haiku 4.5: 3.5 B/tok", "3.5"),
            ("Sonnet 5.6 and Haiku 5.5 read 3.5 B/tok", "3.5"),
            ("Sonnet or a Haiku runner 3.5 B/tok", "3.5"),
            ("Sonnet and Claude Haiku read 3.5 B/tok", "3.5"),
            ("3.5 B/tok for Sonnet", "3.5"),
            ("2.6 bytes per token on Sonnet and Haiku", "2.6"),
        ):
            with self.subTest(line=line):
                self.assertEqual(unmeasured(line), [value])

    def test_a_measured_ratio_is_accepted(self) -> None:
        for line in (
            "Haiku 4.5 reads 3.5 B/tok",
            "Claude 5 family (opus/sonnet/fable) 2.6 B/tok, haiku 3.5 B/tok",
            "round(0.5 × B/tok)",
            "round(0.5 * warn) B/tok",
            "v2.1.296 measured 1.465 B/tok",
            "the Haiku 4.5 bytes-per-token ratio is 3.5",
            "Haiku 4.5 B/tok: 3.5",
            "Price a Haiku 4.5 bytes/token cell",
            "haiku **4.5** reads 3.5 B/tok",
            "claude-haiku-4.5 reads 3.5 B/tok",
            "Haiku (4.5) reads 3.5 B/tok",
            "Opus 5.5/5.6 at 2.6 B/tok",
            "Fable 5.2 reads 2.6 B/tok",
            "Opus 4.1 reads 2.6 B/tok",
            "Sonnet 4.6, 4.5 at 2.6 B/tok",
            "On Haiku the ratio is 3.5 B/tok; other models use 2.6 B/tok",
            "3.5 B/tok for Haiku; 2.6 for Claude 5",
        ):
            with self.subTest(line=line):
                self.assertEqual(unmeasured(line), [])


if __name__ == "__main__":
    unittest.main()
