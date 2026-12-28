#!/usr/bin/env python3
"""Every shipped cross-prefix ``Depends On`` form is one the plan linter reads.

A ``cross-sprint:`` or ``cross-session:`` entry names the producer's full Task ID.
The shipped markdown states that form in examples, in Reviewer Check Fix strings
and in Detection patterns. Each must agree with ``lint_gate_checks_layers``, the
parser the linter runs.

Three predicates:

- An example is a ``cross-...: {Abbrev}-S...`` token in any shipped ``.md`` file,
  written with ``{Abbrev}`` or ``{ABBREV}``.
  With its placeholders filled, the linter's parser must read it as a prefixed
  entry whose body is a full Task ID.
- A Detection pattern is the first ``cross-...:`` code span of a
  ``**Detection:**`` bullet in any shipped ``.md`` file. It must match a full Task
  ID and no sprint or session id.
- A ``**Depends On:** {...}`` placeholder line in any shipped ``.md`` file must name
  both cross-prefix forms. ``OWN_PART_PLACEHOLDERS`` lists the exempt files, each
  with its exact count of exempt lines.

The test cannot see a form stated in words, such as "the session id", or a token
written without the ``{Abbrev}`` placeholder.
"""

import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

import lint_gate_checks_layers as layers

REFERENCE = PLUGIN_ROOT / "references" / "task-file-and-tracking-requirements.md"
TASK_TEMPLATE = PLUGIN_ROOT / "templates" / "task-file.md"

EXAMPLE_RE = re.compile(r"(cross-(?:session|sprint)):\s*(\{(?:Abbrev|ABBREV)\}-S[0-9A-Za-z{}#-]*[0-9}])")
DETECTION_RE = re.compile(r"^- \*\*Detection:\*\*.*?`(cross-(?:sprint|session):[^`]+)`")
FILL = {"{Abbrev}": "QZX", "{ABBREV}": "QZX", "{XX}": "01", "{YY}": "02", "{##}": "03"}
FULL_ID = "QZX-S01-02-03"
SHORT_IDS = ("QZX-S01-02", "QZX-S01")

# Relative path -> exact count of placeholder lines that omit the cross-prefix forms.
# A work item of a Consolidated Context Part depends only on work items of its own
# part, so a cross-session or cross-sprint form would be wrong on its line.
OWN_PART_PLACEHOLDERS = {"templates/consolidated-context-part.md": 1}


def examples(text):
    """``(line number, prefix, token)`` of each cross-prefix example in ``text``."""
    return [
        (number, prefix, token)
        for number, line in enumerate(text.splitlines(), 1)
        for prefix, token in EXAMPLE_RE.findall(line)
    ]


def unreadable_examples(text):
    """The examples the linter's parser does not read as a full Task ID."""
    found = []
    for number, prefix, token in examples(text):
        filled = token
        for placeholder, value in FILL.items():
            filled = filled.replace(placeholder, value)
        entries = layers._dependency_set(f"{prefix}: {filled}")
        if not any(p == prefix and layers._parse_task_id(body) for p, body in entries):
            found.append((number, prefix, token))
    return found


def incomplete_placeholders(text):
    """The line numbers of ``Depends On`` placeholder lines that omit a cross-prefix form."""
    return [
        number
        for number, line in enumerate(text.splitlines(), 1)
        if line.lstrip("> \t").startswith("**Depends On:** {")
        and not ("cross-session:" in line and "cross-sprint:" in line)
    ]


def shipped_markdown():
    """``(relative path, text)`` of every shipped markdown file."""
    for path in sorted(PLUGIN_ROOT.rglob("*.md")):
        yield path.relative_to(PLUGIN_ROOT).as_posix(), path.read_text(encoding="utf-8")


def detection_patterns(text):
    """The cross-prefix pattern of each Detection bullet that states one."""
    return [m.group(1) for line in text.splitlines() if (m := DETECTION_RE.match(line))]


def passes_a_short_form(pattern):
    """True when ``pattern`` misses a full Task ID or accepts a sprint or session id."""
    prefix = pattern.split(":")[0]
    compiled = re.compile(re.sub(r"\\\{(?:Abbrev|ABBREV)\\\}", "[A-Za-z0-9]+", pattern))
    if not compiled.search(f"{prefix}: {FULL_ID}"):
        return True
    return any(compiled.search(f"{prefix}: {short}") for short in SHORT_IDS)


class ShippedDependsOnForms(unittest.TestCase):
    def test_every_shipped_example_is_a_full_task_id(self):
        offenders = []
        for relative, text in shipped_markdown():
            for number, prefix, token in unreadable_examples(text):
                offenders.append(f"{relative}:{number} {prefix}: {token}")
        self.assertEqual(offenders, [])

    def test_the_example_scan_sees_the_shipped_examples(self):
        for path, least in ((REFERENCE, 6), (TASK_TEMPLATE, 2)):
            with self.subTest(path=path.name):
                self.assertGreaterEqual(len(examples(path.read_text(encoding="utf-8"))), least)

    def test_each_detection_pattern_requires_a_full_task_id(self):
        for relative, text in shipped_markdown():
            for pattern in detection_patterns(text):
                with self.subTest(path=relative, pattern=pattern):
                    self.assertFalse(passes_a_short_form(pattern))

    def test_the_detection_scan_sees_both_prefixes(self):
        patterns = detection_patterns(REFERENCE.read_text(encoding="utf-8"))
        self.assertEqual(
            sorted(p.split(":")[0] for p in patterns), ["cross-session", "cross-sprint"]
        )

    def test_each_depends_on_placeholder_names_both_cross_forms(self):
        # A positive control: the scan below reads at least the task template's placeholder line.
        self.assertIn("**Depends On:** {", TASK_TEMPLATE.read_text(encoding="utf-8"))
        incomplete = {
            relative: incomplete_placeholders(text) for relative, text in shipped_markdown()
        }
        offenders = [
            f"{relative}:{number}"
            for relative, numbers in incomplete.items()
            if relative not in OWN_PART_PLACEHOLDERS
            for number in numbers
        ]
        self.assertEqual(offenders, [])
        for relative, count in OWN_PART_PLACEHOLDERS.items():
            with self.subTest(path=relative):
                self.assertEqual(len(incomplete.get(relative, [])), count)


class KnownBadForms(unittest.TestCase):
    """The lines that shipped before, so each predicate is shown to fail."""

    def test_a_sprint_id_and_a_session_id_are_reported(self):
        for line in (
            'Fix: Add "cross-sprint: {Abbrev}-S{XX}" per the reference',
            'Fix: Add "cross-session: {Abbrev}-S{XX}-{YY}" per the reference',
            'Fix: Add "cross-sprint: {ABBREV}-S{XX}" per the reference',
        ):
            with self.subTest(line=line):
                self.assertEqual(len(unreadable_examples(line)), 1)

    def test_a_placeholder_without_the_cross_forms_is_reported(self):
        self.assertEqual(incomplete_placeholders('**Depends On:** {task numbers or "-"}'), [1])

    def test_a_pattern_that_accepts_a_sprint_id_is_reported(self):
        line = "- **Detection:** grep `Depends On` for `cross-sprint:\\s*\\{Abbrev\\}-S\\d+`."
        patterns = detection_patterns(line)
        self.assertEqual(len(patterns), 1)
        self.assertTrue(passes_a_short_form(patterns[0]))


if __name__ == "__main__":
    unittest.main()
