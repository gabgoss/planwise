#!/usr/bin/env python3
"""Tests for scripts/lint_context_part.py.

Two known-good parts stand in constants. Each test copies one of them into a
Meta folder under a temporary folder, breaks one thing with `swap`, and reads
what the command line prints. `swap` fails when the text to replace does not
stand in the part exactly once, so no test passes on an edit that did nothing.

The name prefixes hold the four lists of cases: `test_clean_` for clean parts,
`test_class_` for one known-bad arm of each class, `test_fault_` for the other
faults, and `test_near_` for near misses.
`test_meta_` stands for a run over a whole Meta folder.

Run with:  python -m pytest tests/test_lint_context_part.py -q
"""

import contextlib
import io
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
PLUGIN_ROOT = TESTS.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
sys.path.insert(0, str(TESTS))

import lint_context_part as lint
import release_review
from test_context_part_template import PART_TEMPLATE, fence_after, read_lines

SPRINT_NAME = "PAN-Consolidated-Context-Part-1-JarLedger.md"
REFERENCE_NAME = "PAN-Consolidated-Context-Part-2-SharedDecisions.md"
OUTPUT_NAME = "PAN-META-S01-01-01-JarSurvey.md"

OUTPUT = """\
# Jar Survey

## Ledger File Format

The ledger holds one line per jar.

```
## Not A Heading
```

## The `label` Field

A label has 1 to 40 characters.

## Open | Sealed States

A jar is open or sealed.

## Shelf Census
"""

SPRINT_PART = """\
# PAN Consolidated Context Part 1: Jar Ledger

**Scope:** sprint
**Sprint:** JarLedger
**Purpose:** The ledger loads and saves jar records.
**Depends On Parts:** 2
**Sources:** `PAN-META-S01-01-01-JarSurvey.md`

---

## What This Enables

The label printer reads the ledger that this sprint builds.

---

## Sessions

| # | Name | Objective | Mode | Work Items |
|---|------|-----------|------|------------|
| 01 | LedgerCore | Load the ledger | DIRECT | W01 |
| 02 | LedgerSave | Save the ledger | DELEGATED | W02 |

---

## Work Items

### W01: Load the ledger

**Agent:** Opus
**Session:** 01
**Depends On:** none
**Output Estimate:** 12K
**Working Estimate:** 30K
**Source:** `PAN-META-S01-01-01-JarSurvey.md :: Ledger File Format`

#### Summary

The loader reads each jar line.

#### Problem

No loader exists. The ledger format stands in `pantry/format.txt`, line 4, read 2026-12-01.

#### Resolution

One function reads the file line by line.

1. `pantry/load.py` -- add the loader
2. `pantry/cli.py` -- call the loader

#### Files Touched

| Path | Role | Size |
|------|------|------|
| `pantry/format.txt` | READ | 1.0 / ~0.4K tok |
| `pantry/load.py` | CREATE | 4.0 / ~1.5K tok |
| `pantry/cli.py` | EDIT | 2.0 / ~0.8K tok |

#### Verification

```
python -m pantry load
# expect: 3 jars
```

#### Acceptance Criteria

- [ ] The loader reads 3 jars

### W02: Save the ledger

**Agent:** Sonnet
**Session:** 02
**Depends On:** W01
**Output Estimate:** 8K
**Working Estimate:** 20K
**Source:** `PAN-META-S01-01-01-JarSurvey.md :: The label Field`
**Source:** `PAN-META-S01-01-01-JarSurvey.md :: Ledger File Format`

#### Summary

The writer sorts the jars by shelf.

#### Problem

No writer exists.

#### Resolution

One function writes the file whole.

1. `pantry/save.py` -- add the writer

#### Files Touched

| Path | Role | Size |
|------|------|------|
| `pantry/save.py` | CREATE | 3.0 / ~1.1K tok |

#### Verification

```
python -m pantry save
# expect: saved
```

#### Acceptance Criteria

- [ ] The writer keeps every jar

---

## Decisions

| ID | Decision | Rationale | Source |
|----|----------|-----------|--------|
| P1 | One line per jar | A diff stays small | `PAN-META-S01-01-01-JarSurvey.md :: Ledger File Format` |
| P2 | Sort by shelf | The user reads by shelf | user, 2026-12-02 |

---

## Open Questions

None.

---

## Deferred and Out of Scope

| Source | Finding | Target | Reason |
|--------|---------|--------|--------|
| `PAN-META-S01-01-01-JarSurvey.md :: *` | The census log | Out of scope | It is raw data |
"""

REFERENCE_PART = """\
# PAN Consolidated Context Part 2: Shared Decisions

**Scope:** reference
**Purpose:** The naming decisions that both sprints use.
**Depends On Parts:** none
**Sources:** `PAN-META-S01-01-01-JarSurvey.md`

---

## What This Enables

Both sprint parts name jars in one way.

---

## Decisions

| ID | Decision | Rationale | Source |
|----|----------|-----------|--------|
| P1 | Labels stay short | The printer cuts long ones | `PAN-META-S01-01-01-JarSurvey.md :: The label Field` |

---

## Conventions

### Jar names

A jar name is lower case.

---

## Open Questions

None.

---

## Deferred and Out of Scope

None.
"""

QUESTION_1 = """\
### Q1. W01: Which encoding?

Options: (A) UTF-8 (B) ASCII
Recommendation: A. Labels hold accents
Answer:
"""
QUESTION_2 = QUESTION_1.replace("Q1. W01: Which encoding?", "Q2. W02: Which order?")
NO_QUESTION = "## Open Questions\n\nNone.\n"

# A value for each placeholder of the two template bodies.
TEMPLATE_VALUES = {
    "{Abbrev}": "PAN", "{N}": "1", "{Topic}": "Jar Ledger", "{SprintName}": "JarLedger",
    "{what the sprint delivers, in one sentence}": "A ledger.",
    "{which decisions and conventions the part holds, in one sentence}": "Names.",
    "{Part numbers, or none}": "none", "{output-file.md}": OUTPUT_NAME,
    "{what the sprint delivers, and which later work reads it}": "A ledger for the printer.",
    "{which sprint parts rely on these decisions}": "Part 1.",
    "{SessionName}": "LedgerCore", "{objective}": "Load it", "{DIRECT or DELEGATED}": "DIRECT",
    "{Title}": "Load the ledger", "{Opus, Sonnet or Haiku}": "Opus",
    "{work item ids of this part, or none}": "none", "{section heading}": "Ledger File Format",
    "{one paragraph}": "A loader.", "{the facts, each with its evidence inline: file, line and date}": "None yet.",
    "{the one chosen approach, 2 to 4 sentences}": "One function.", "{path}": "pantry/load.py",
    "{the edit, in one sentence}": "add it", "{READ, EDIT or CREATE}": "CREATE", "{KiB}": "4.0",
    "{command}": "python -m pantry", "{expected output}": "3 jars", "{criterion}": "It loads",
    "{decision}": "One line", "{why}": "It is short", "{finding}": "A log",
    "{a sprint, a backlog item, or Out of scope}": "Out of scope",
    "{Convention name}": "Jar names", "{the convention, and where it applies}": "Lower case.",
}

_FINDING_LINE = re.compile(r"ERROR (.+):([0-9]+) ([a-z-]+): (.*)")
_PLACEHOLDER = re.compile(r"\{[^{}\n]*\}")


def swap(text, old, new):
    """`text` with its one `old` replaced. A missing or repeated `old` is an error of the test."""
    if text.count(old) != 1:
        raise AssertionError(f"{text.count(old)} matches, not 1: {old!r}")
    return text.replace(old, new)


def cut(text, start, end):
    """`text` without the span from the one `start` up to the next `end`."""
    if text.count(start) != 1:
        raise AssertionError(f"{text.count(start)} matches, not 1: {start!r}")
    at = text.index(start)
    return text[:at] + text[text.index(end, at + len(start)):]


def with_questions(text, body):
    return swap(text, NO_QUESTION, f"## Open Questions\n\n{body}")


def with_steps(count):
    """The sprint part with `count` steps in the Resolution of W02."""
    steps = "\n".join(f"{n}. `pantry/save.py` -- edit {n}" for n in range(1, count + 1))
    return swap(SPRINT_PART, "1. `pantry/save.py` -- add the writer", steps)


def facts_only(text):
    """The part as the first pass leaves it: no Sessions, no design section, no design header line."""
    text = cut(text, "## Sessions\n", "## Work Items")
    for name in ("Resolution", "Files Touched", "Verification"):
        text = re.sub(rf"#### {name}\n.*?(?=#### )", "", text, flags=re.DOTALL)
    return re.sub(r"\*\*(?:Agent|Session|Depends On|Output Estimate|Working Estimate):\*\* [^\n]*\n", "", text)


class PartCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.outputs = self.root / "Meta-PAN" / "Outputs"
        self.output = self.root / "Meta-PAN" / "Sprint-01-Discovery" / "Session-01-Survey" / "Outputs" / OUTPUT_NAME
        self.sprint = self.outputs / SPRINT_NAME
        self.reference = self.outputs / REFERENCE_NAME
        self.write(self.output, OUTPUT)
        self.write(self.sprint, SPRINT_PART)
        self.write(self.reference, REFERENCE_PART)

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def run_lint(self, *argv):
        """(exit code, stdout lines, stderr) of one in-process run."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = lint.main([str(arg) for arg in argv])
        return code, out.getvalue().splitlines(), err.getvalue()

    def lint_text(self, text, *flags, path=None):
        path = path or self.sprint
        self.write(path, text)
        return self.run_lint(*flags, path)

    def findings(self, lines):
        """(class, message) of each ERROR line."""
        matches = [_FINDING_LINE.fullmatch(line) for line in lines if line.startswith("ERROR ")]
        return [(match.group(3), match.group(4)) for match in matches]

    def assert_clean(self, text, *flags, path=None):
        code, lines, err = self.lint_text(text, *flags, path=path)
        self.assertEqual((code, self.findings(lines)), (0, []), err)
        self.assertIn("; 0 findings; ", lines[-1])
        return lines

    def assert_class(self, text, kind, *flags, path=None):
        """The part prints findings of the class `kind`, and of no other class."""
        code, lines, _ = self.lint_text(text, *flags, path=path)
        self.assertEqual((code, {found for found, _ in self.findings(lines)}), (1, {kind}), lines)

    def assert_fault(self, text, kind, words, *flags, path=None):
        """One finding of the class `kind` holds `words`."""
        code, lines, _ = self.lint_text(text, *flags, path=path)
        named = [message for found, message in self.findings(lines) if found == kind and words in message]
        self.assertEqual((code, len(named)), (1, 1), lines)

    def assert_reference_fault(self, text, kind, words):
        self.assert_fault(text, kind, words, path=self.reference)


class TestCleanArms(PartCase):
    def filled(self, body):
        text = _PLACEHOLDER.sub(lambda match: TEMPLATE_VALUES.get(match.group(), match.group()), "\n".join(body) + "\n")
        self.assertEqual(_PLACEHOLDER.findall(text), [])
        return text

    def test_clean_known_good_parts(self):
        code, lines, _ = self.run_lint(self.sprint, self.reference)
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines, [
            "context parts: checked 2 parts, 2 work items, stage ratified; 0 findings; 0 open questions",
        ])

    def test_clean_filled_sprint_body(self):
        text = self.filled(fence_after(read_lines(PART_TEMPLATE), "## Sprint Part"))
        above, item = text.split("### W01: ")
        item, below = item.split("\n---\n", 1)
        self.assert_clean(f"{above}### W01: {item}\n### W02: {item}\n---\n{below}", "--stage", "ratified")

    def test_clean_filled_reference_body(self):
        text = self.filled(fence_after(read_lines(PART_TEMPLATE), "## Reference Part"))
        self.assert_clean(text, "--stage", "ratified", path=self.reference)

    def test_clean_crlf_copy(self):
        for text in (SPRINT_PART, swap(SPRINT_PART, "| 01 | LedgerCore |", "| 01 |  |")):
            with self.subTest(finding=text != SPRINT_PART):
                self.assertEqual(self.lint_text(text), self.lint_text(text.replace("\n", "\r\n")))
        self.assert_clean(SPRINT_PART.replace("\n", "\r\n"))

    def test_clean_run_writes_nothing(self):
        def tree():
            return {path: path.read_bytes() if path.is_file() else None for path in self.root.rglob("*")}

        before = tree()
        self.assertEqual(self.run_lint(self.sprint, self.reference)[0], 0)
        self.assertEqual(tree(), before)

    def test_clean_six_steps_under_a_patched_cap(self):
        with mock.patch.object(lint, "ROUTE_B_MAX_STEPS", 6):
            self.assert_clean(with_steps(6))


class TestOneArmPerClass(PartCase):
    def test_class_header(self):
        self.assert_class(cut(SPRINT_PART, "**Purpose:**", "**Depends On Parts:**"), "header")

    def test_class_section(self):
        self.assert_class(cut(SPRINT_PART, "## What This Enables", "## Sessions"), "section")

    def test_class_item_shape(self):
        fence = "```\npython -m pantry save\n# expect: saved\n```"
        self.assert_class(swap(SPRINT_PART, fence, "Run the save command."), "item-shape")

    def test_class_sessions(self):
        self.assert_class(swap(SPRINT_PART, "| DIRECT | W01 |", "| DIRECT | W01, W07 |"), "sessions")

    def test_class_source(self):
        self.assert_class(swap(SPRINT_PART, ":: The label Field", ":: The Lid Field"), "source")

    def test_class_size(self):
        long_text = "The label printer reads the ledger that this sprint builds. " * 2000
        self.assert_class(swap(SPRINT_PART, "The label printer reads", f"{long_text}It reads"), "size")

    def test_class_questions(self):
        self.assert_class(with_questions(SPRINT_PART, QUESTION_1), "questions", "--stage", "ratified")


class TestHeaderFaults(PartCase):
    def test_fault_scope_of_neither_kind(self):
        self.assert_fault(swap(SPRINT_PART, "**Scope:** sprint", "**Scope:** Jar Ledger"), "header", "**Scope:** reads")

    def test_fault_sprint_line_in_a_reference_part(self):
        text = swap(REFERENCE_PART, "**Purpose:**", "**Sprint:** JarLedger\n**Purpose:**")
        self.assert_reference_fault(text, "header", "**Sprint:**")

    def test_fault_wrong_item_id_form(self):
        self.assert_fault(swap(SPRINT_PART, "### W02: Save", "### W2: Save"), "header", "W2: Save the ledger")

    def test_fault_repeated_item_id(self):
        self.assert_fault(swap(SPRINT_PART, "### W02: Save", "### W01: Save"), "header", "W01 is repeated")

    def test_fault_depends_on_an_absent_item(self):
        self.assert_fault(swap(SPRINT_PART, "**Depends On:** W01", "**Depends On:** W09"), "header", "W09")

    def test_fault_depends_on_itself(self):
        text = swap(SPRINT_PART, "**Depends On:** W01", "**Depends On:** W02")
        self.assert_fault(text, "header", "W02 depends on itself")

    def test_fault_item_without_a_source_line(self):
        text = swap(SPRINT_PART, f"30K\n**Source:** `{OUTPUT_NAME} :: Ledger File Format`\n", "30K\n")
        self.assert_fault(text, "header", "W01 has no **Source:** line")

    def test_fault_estimate_without_a_number(self):
        text = swap(SPRINT_PART, "**Output Estimate:** 8K", "**Output Estimate:** K")
        self.assert_fault(text, "header", "**Output Estimate:** reads `K`")


class TestSectionFaults(PartCase):
    def test_fault_empty_h2_section(self):
        text = swap(SPRINT_PART, "The label printer reads the ledger that this sprint builds.\n", "")
        self.assert_fault(text, "section", "What This Enables section of the part is empty")

    def test_fault_item_without_a_problem(self):
        text = swap(SPRINT_PART, "#### Problem\n\nNo writer exists.\n\n", "")
        self.assert_fault(text, "section", "W02 has no Problem section")

    def test_fault_unnamed_h2(self):
        text = swap(SPRINT_PART, "## Decisions\n", "## Risks\n\nA jar may break.\n\n## Decisions\n")
        self.assert_fault(text, "section", "`Risks`")

    def test_fault_unnamed_h4(self):
        text = swap(SPRINT_PART, "#### Problem\n\nNo writer", "#### Notes\n\nNone.\n\n#### Problem\n\nNo writer")
        self.assert_fault(text, "section", "`Notes`")

    def test_fault_sessions_in_a_reference_part(self):
        text = swap(REFERENCE_PART, "## Decisions\n", "## Sessions\n\nNone.\n\n## Decisions\n")
        self.assert_reference_fault(text, "section", "has a Sessions section")

    def test_fault_work_item_in_a_reference_part(self):
        item = "## Work Items\n\n### W01: Load the ledger\n\nText.\n\n## Decisions\n"
        text = swap(REFERENCE_PART, "## Decisions\n", item)
        self.assert_reference_fault(text, "section", "holds the work item `Load the ledger`")

    def test_fault_empty_decision_cell(self):
        self.assert_fault(swap(SPRINT_PART, "| P2 | Sort by shelf |", "| P2 |  |"), "section", "empty Decision cell")

    def test_fault_empty_target_cell(self):
        text = swap(SPRINT_PART, "| The census log | Out of scope |", "| The census log | |")
        self.assert_fault(text, "section", "empty Target cell")

    def test_fault_empty_reason_cell(self):
        self.assert_fault(swap(SPRINT_PART, "| It is raw data |", "| |"), "section", "empty Reason cell")


class TestItemShapeFaults(PartCase):
    def test_fault_resolution_without_a_step(self):
        text = swap(SPRINT_PART, "1. `pantry/save.py` -- add", "- `pantry/save.py` -- add")
        self.assert_fault(text, "item-shape", "at least one numbered step")

    def test_fault_one_step_over_the_cap(self):
        self.assert_clean(with_steps(lint.ROUTE_B_MAX_STEPS))
        self.assert_fault(with_steps(lint.ROUTE_B_MAX_STEPS + 1), "item-shape", "over the limit")

    def test_fault_files_touched_without_a_row(self):
        text = swap(SPRINT_PART, "| `pantry/save.py` | CREATE | 3.0 / ~1.1K tok |\n", "")
        self.assert_fault(text, "item-shape", "has no row")

    def test_fault_own_folder_in_files_touched(self):
        text = swap(SPRINT_PART, "| `pantry/format.txt` | READ", f"| `plans/Meta-PAN/Outputs/{OUTPUT_NAME}` | READ")
        self.assert_fault(text, "item-shape", "a Files Touched row of W01 names a path under Meta-PAN")

    def test_fault_own_folder_in_a_step(self):
        text = swap(SPRINT_PART, "-- add the writer", f"-- add the writer that `{OUTPUT_NAME}` describes")
        self.assert_fault(text, "item-shape", "a Resolution step of W02 names a path under Meta-PAN")

    def test_fault_own_folder_in_a_command(self):
        text = swap(SPRINT_PART, "python -m pantry save", f"python -m pantry save {SPRINT_NAME}")
        self.assert_fault(text, "item-shape", "the Verification fence of W02 names a path under Meta-PAN")

    def test_fault_criteria_without_a_checklist_line(self):
        text = swap(SPRINT_PART, "- [ ] The writer keeps", "- The writer keeps")
        self.assert_fault(text, "item-shape", "the Acceptance Criteria of W02")


class TestSessionsFaults(PartCase):
    def test_fault_session_number_of_one_digit(self):
        self.assert_fault(swap(SPRINT_PART, "| 02 | LedgerSave", "| 2 | LedgerSave"), "sessions", "it takes two digits")

    def test_fault_unknown_mode(self):
        self.assert_fault(swap(SPRINT_PART, "| DELEGATED |", "| PARALLEL |"), "sessions", "the Mode reads `PARALLEL`")

    def test_fault_row_without_a_work_item(self):
        self.assert_fault(swap(SPRINT_PART, "| DELEGATED | W02 |", "| DELEGATED | |"), "sessions", "02 has no work item")

    def test_fault_empty_name_cell(self):
        self.assert_fault(swap(SPRINT_PART, "| LedgerSave |", "| |"), "sessions", "empty Name cell")

    def test_fault_empty_objective_cell(self):
        self.assert_fault(swap(SPRINT_PART, "| Save the ledger |", "| |"), "sessions", "empty Objective cell")

    def test_fault_item_in_no_row(self):
        text = swap(SPRINT_PART, "| 02 | LedgerSave | Save the ledger | DELEGATED | W02 |\n", "")
        self.assert_fault(text, "sessions", "W02 stands in no Sessions row")

    def test_fault_item_in_two_rows(self):
        text = swap(SPRINT_PART, "| DELEGATED | W02 |", "| DELEGATED | W01, W02 |")
        self.assert_fault(text, "sessions", "W01 stands 2 times")

    def test_fault_session_line_differs_from_the_row(self):
        self.assert_fault(swap(SPRINT_PART, "**Session:** 02", "**Session:** 01"), "sessions", "its row is session 02")


class TestSourceFaults(PartCase):
    def test_fault_source_line_without_two_colons(self):
        text = swap(SPRINT_PART, f"`{OUTPUT_NAME} :: The label Field`", f"`{OUTPUT_NAME}`, The label Field")
        self.assert_fault(text, "source", "is not one citation")

    def test_fault_empty_source_cell_in_decisions(self):
        self.assert_fault(swap(SPRINT_PART, "| user, 2026-12-02 |", "| |"), "source", "is not one citation")

    def test_fault_cited_file_that_does_not_exist(self):
        text = swap(SPRINT_PART, f"{OUTPUT_NAME} :: The label Field", "PAN-META-S01-01-09-Lids.md :: The label Field")
        self.assert_fault(text, "source", "PAN-META-S01-01-09-Lids.md")

    def test_fault_sources_file_that_does_not_exist(self):
        text = swap(SPRINT_PART, f"**Sources:** `{OUTPUT_NAME}`", f"**Sources:** `{OUTPUT_NAME}`, `Lids.md`")
        self.assert_fault(text, "source", "the Sources line: no task output of Meta-PAN is named Lids.md")

    def test_fault_star_on_a_source_line(self):
        self.assert_fault(swap(SPRINT_PART, ":: The label Field", ":: *"), "source", "only a Deferred row")


class TestNearMisses(PartCase):
    def test_near_prefix_of_a_heading(self):
        self.assert_fault(swap(SPRINT_PART, ":: The label Field", ":: Ledger File"), "source", "no H2 heading")

    def test_near_backtick_and_pipe_in_a_heading(self):
        self.assertIn("## The `label` Field", OUTPUT)
        self.assertIn(":: The label Field`", SPRINT_PART)
        self.assert_clean(swap(SPRINT_PART, ":: *`", r":: Open \| Sealed States`"))

    def test_near_headings_inside_the_verification_fence(self):
        text = swap(SPRINT_PART, "# expect: saved\n", "## Summary of jars\n#### Resolution\n# expect: saved\n")
        self.assert_clean(text)
        # The Files Touched reader takes the first H2 of that name, fenced or not. So a fenced
        # H4 above the real table shows whether the lint promotes headings inside fences.
        sample = "No writer exists. An item looks like this:\n\n```\n#### Files Touched\n\nA table.\n\n## End\n```\n"
        self.assert_clean(swap(text, "No writer exists.\n", sample))

    def test_near_two_runs_of_three_steps(self):
        steps = "\n".join(f"{n}. `pantry/save.py` -- edit {n}" for n in (1, 2, 3))
        text = swap(SPRINT_PART, "1. `pantry/save.py` -- add the writer", f"{steps}\n\nThen:\n\n{steps}")
        self.assert_fault(text, "item-shape", "6 numbered lines, and only 3")

    def test_near_update_role_beside_a_good_row(self):
        text = swap(SPRINT_PART, "| `pantry/format.txt` | READ |", "| `pantry/format.txt` | UPDATE |")
        self.assert_fault(text, "item-shape", "1 of 3 Files Touched rows of W01")

    def test_near_other_meta_folder_and_source_line(self):
        self.assertIn(f"**Source:** `{OUTPUT_NAME} ::", SPRINT_PART)
        self.assert_clean(swap(SPRINT_PART, "| `pantry/format.txt` |", "| `plans/Meta-Other/format.txt` |"))

    def test_near_unanswered_question_below_a_break(self):
        self.assert_fault(with_questions(SPRINT_PART, f"None.\n\n---\n\n{QUESTION_2}"), "questions", "Q2. W02")

    def test_near_answered_and_unanswered_question(self):
        answered = QUESTION_1.replace("Answer:", "Answer: A")
        code, lines, _ = self.lint_text(with_questions(SPRINT_PART, f"{answered}\n---\n\n{QUESTION_2}"))
        self.assertEqual((code, [kind for kind, _ in self.findings(lines)]), (1, ["questions"] * 2))
        self.assertTrue(lines[-1].endswith("; 2 open questions"), lines)

    def test_near_question_line_after_none(self):
        self.assert_fault(with_questions(SPRINT_PART, "None.\nWhich encoding?\n"), "questions", "Which encoding?")

    def test_near_numbered_list_in_the_problem(self):
        self.assert_clean(swap(SPRINT_PART, "No writer exists.\n", "1. No writer\n2. No test\n\n1. No sort\n"))

    def test_near_one_question_by_stage(self):
        text = with_questions(SPRINT_PART, QUESTION_1)
        lines = self.assert_clean(text, "--stage", "design")
        self.assertEqual(len([line for line in lines if line.startswith("OPEN ")]), 1, lines)
        code, lines, _ = self.lint_text(text)
        self.assertEqual((code, [line for line in lines if line.startswith("OPEN ")]), (1, []))

    def test_near_facts_only_part_by_stage(self):
        text = facts_only(SPRINT_PART)
        self.assertNotIn("Files Touched", text)
        self.assertNotIn("**Agent:**", text)
        self.assert_clean(text, "--stage", "facts")
        self.assertEqual(self.lint_text(text, "--stage", "design")[0], 1)

    def test_near_part_outside_a_meta_folder(self):
        lines = self.assert_clean(SPRINT_PART, path=self.root / "drafts" / SPRINT_NAME)
        notes = [line for line in lines if line.startswith("NOTE ")]
        self.assertEqual(len(notes), 1, lines)
        self.assertIn("citations were not checked", notes[0])
        self.assertFalse(any(line.startswith("NOTE ") for line in self.assert_clean(SPRINT_PART)))

    def test_near_unreadable_paths(self):
        bad = self.outputs / "PAN-Consolidated-Context-Part-3-Bad.md"
        self.write(bad, "# Bad\n")
        for path in (self.outputs / "absent.md", self.outputs):
            with self.subTest(path=path.name):
                code, lines, err = self.run_lint(path)
                self.assertEqual(code, 2)
                self.assertIn("cannot read the input", err)
                self.assertIn("checked 0 parts", lines[-1])
                # An unreadable input wins over the findings of another part.
                code, lines, _ = self.run_lint(path, bad)
                self.assertEqual(code, 2)
                self.assertTrue(self.findings(lines))


class TestStatesOutsideTheLists(PartCase):
    """States that the parser would drop without a word, each one reported."""

    def assert_faults(self, cases):
        for text, kind, words in cases:
            with self.subTest(kind=kind, words=words):
                self.assert_fault(text, kind, words)

    def test_header_area(self):
        self.assert_faults([
            (swap(SPRINT_PART, "**Session:** 02", "**Sesion:** 02"), "header", "**Sesion:**"),
            (swap(SPRINT_PART, "**Session:** 02", "Session: 02"), "header", "is none"),
            (swap(SPRINT_PART, "**Session:** 02", "**Session:** 02\n**Session:** 01"), "header", "repeats"),
            (swap(SPRINT_PART, "Context Part 1: Jar", "Context: Jar"), "header", "the title reads"),
        ])

    def test_lost_text(self):
        self.assert_faults([
            (swap(SPRINT_PART, "## Decisions\n", "## Work Items\n\nText.\n\n## Decisions\n"), "section", "repeats"),
            (swap(SPRINT_PART, "\n### W01: Load", "\nText.\n\n### W01: Load"), "section", "above the first work item"),
            (swap(SPRINT_PART, "sprint builds.\n", "sprint builds.\n\n### W03: Lids\n"), "section", "outside Work Items"),
            (swap(SPRINT_PART, "sprint builds.\n", "sprint builds.\n\n#### Lids\n"), "section", "outside a work item"),
            (swap(SPRINT_PART, NO_QUESTION, "## Open Questions\n\nNone.\n\n```\n"), "section", "never closes"),
        ])

    def test_table_forms(self):
        self.assert_faults([
            (swap(SPRINT_PART, "| ID | Decision | Rationale |", "| ID | Decision | Why |"), "section", "takes the columns"),
            (swap(SPRINT_PART, "|----|----------|-----------|--------|\n", ""), "section", "no separator row"),
            (swap(SPRINT_PART, "| P2 | Sort", "P2 | Sort"), "section", "does not start with a pipe"),
            (swap(SPRINT_PART, "| P2 | Sort by shelf |", "| P2 | Sort | by shelf |"), "section", "5 cells, not 4"),
            (swap(SPRINT_PART, "| 1.0 / ~0.4K tok |", "| |"), "item-shape", "empty Size cell"),
            (swap(SPRINT_PART, "| 01 | LedgerCore", "| 02 | LedgerCore"), "sessions", "02 is repeated"),
        ])

    def test_fenced_row_beside_a_skipped_row(self):
        row = "| `pantry/save.py` | CREATE | 3.0 / ~1.1K tok |\n"
        fenced = swap(SPRINT_PART, row, f"{row}\n```\n| `pantry/lid.py` | READ | 1.0 / ~0.4K tok |\n```\n")
        self.assert_fault(fenced, "item-shape", "row of W02 stands inside a code fence")
        text = swap(fenced, "| `pantry/save.py` | CREATE |", "| `pantry/save.py` | UPDATE |")
        self.assert_fault(text, "item-shape", "row of W02 stands inside a code fence")

    def test_files_touched_heading_quoted_in_a_problem(self):
        quoted = "No writer exists. The table looks like this:\n\n```\n## Files Touched\n\n| Path | Role | Size |\n```\n"
        text = swap(SPRINT_PART, "No writer exists.\n", quoted)
        self.assert_clean(text)
        entries = lint.roll_up([lint.parse_part(text)], self.root)
        self.assertEqual([entry.path for entry in entries], [
            "pantry/cli.py", "pantry/format.txt", "pantry/load.py", "pantry/save.py",
        ])

    def test_step_forms(self):
        self.assert_faults([
            (swap(SPRINT_PART, "2. `pantry/cli.py`", "2) `pantry/cli.py`"), "item-shape", "2 numbered lines, and only 1"),
            (swap(SPRINT_PART, "1. `pantry/save.py`", "4. `pantry/save.py`"), "item-shape", "start at 4"),
        ])

    def test_impossible_date_of_a_user_decision(self):
        self.assert_fault(swap(SPRINT_PART, "user, 2026-12-02", "user, 2026-13-02"), "source", "is not one citation")

    def test_two_outputs_of_one_name(self):
        self.write(self.output.parents[2] / "Session-02-Lids" / "Outputs" / "deep" / OUTPUT_NAME, OUTPUT)
        code, lines, _ = self.run_lint(self.reference)
        self.assertEqual({kind for kind, _ in self.findings(lines)}, {"source"})
        self.assertEqual(code, 1)

    def test_output_that_is_not_utf8(self):
        self.output.write_bytes(b"## caf\xe9\n")
        code, _, err = self.run_lint(self.sprint)
        self.assertEqual(code, 2)
        self.assertIn(OUTPUT_NAME, err)


class TestProbedStates(PartCase):
    """States that a walk of the script's silent branches found, each beside its nearest correct form."""

    CITED = f"**Source:** `{OUTPUT_NAME} :: Shelf Census`"
    STEP = "1. `pantry/save.py` -- add the writer"

    def assert_faults(self, cases, *flags):
        for old, new, kind, words in cases:
            with self.subTest(words=words, new=new):
                self.assert_fault(swap(SPRINT_PART, old, new), kind, words, *flags)

    def assert_silent(self, cases, *flags):
        for old, new in cases:
            with self.subTest(new=new):
                self.assert_clean(swap(SPRINT_PART, old, new), *flags)

    def test_template_text_left_in_the_part(self):
        self.assert_faults([
            (old, new, "section", f"the template text {shown} ")
            for old, new, shown in (
                ("The ledger loads and saves jar records.", "{what the sprint delivers, in one sentence}",
                 "{what the sprint delivers, in one sentence}"),
                ("| A diff stays small |", "| {why} |", "{why}"),
                ("# PAN Consolidated Context Part 1: Jar Ledger", "# PAN Consolidated Context Part 1: {Topic}", "{Topic}"),
                ("| `pantry/save.py` | CREATE", "| `{path}` | CREATE", "{path}"),
                (self.STEP, "1. `{path}` -- add the writer to `pantry/save.py`", "{path}"),
                ("python -m pantry save", "{command}", "{command}"),
                ("# expect: saved", "# expect: {expected output}", "{expected output}"),
            )
        ])
        text = swap(SPRINT_PART, f"**Sources:** `{OUTPUT_NAME}`", "**Sources:** `{output-file.md}`")
        self.assert_fault(text, "section", "{output-file.md}", path=self.root / "drafts" / SPRINT_NAME)

    def test_braces_that_are_no_template_text(self):
        self.assert_silent([
            ("No writer exists.", "The route `jars/{path}` takes `{path}`, and a label reads {shelf}-{number}."),
            ("python -m pantry save", "curl localhost/jars/{path} | jq '{N}'"),
            ("| `pantry/format.txt` | READ", "| `pantry/{shelf}/format.txt` | READ"),
        ])

    def test_one_word_template_text_in_a_sentence(self):
        # A fact may quote a message of a tool, and such a message can hold `{N}` or `{path}` in plain text.
        self.assert_silent([
            ("No writer exists.", 'The printer ends with "Done: {N} jars sorted, {M} lost".'),
            ("No writer exists.", '| R1 | "open {path} once" | a message |\n|---|---|---|\n| R2 | "{N} lids" | a message |'),
            ("| A diff stays small |", "| The message names {path} |"),
            ("The writer keeps every jar", "The last line reads {N} jars"),
        ])
        self.assert_faults([
            (old, new, "section", f"the template text {shown} is not filled in")
            for old, new, shown in (
                ("- [ ] The writer keeps every jar", "- [ ] {criterion}", "{criterion}"),
                ("| A diff stays small |", "| {why}. |", "{why}"),
                ("### W02: Save the ledger", "### W02: {Title}", "{Title}"),
                ("| 1.0 / ~0.4K tok |", "| {KiB} / ~{N}K tok |", "{KiB}, {N}"),
                ("| 1.0 / ~0.4K tok |", "| 1.0 / ~{N}K tok |", "{N}"),
                ("**Output Estimate:** 8K", "**Output Estimate:** {N}K", "{N}"),
                ("**Sprint:** JarLedger", "**Sprint:** {SprintName}", "{SprintName}"),
            )
        ])
        title = swap(SPRINT_PART, "# PAN Consolidated", "# {Abbrev} Consolidated")
        self.assert_fault(title, "section", "{Abbrev}", path=self.root / "drafts" / SPRINT_NAME)

    def test_template_text_in_a_design_place_by_stage(self):
        for old, new in (("| Load the ledger |", "| {objective} |"), ("**Output Estimate:** 8K", "**Output Estimate:** {N}K"),
                         ("One function writes the file whole.", "{the one chosen approach, 2 to 4 sentences}")):
            with self.subTest(new=new):
                text = swap(SPRINT_PART, old, new)
                self.assert_clean(text, "--stage", "facts")
                self.assert_fault(text, "section", "the template text {", "--stage", "design")
        self.assert_faults([("No writer exists.", "{one paragraph}", "section", "{one paragraph}")], "--stage", "facts")

    def test_none_beside_rows(self):
        self.assert_faults([
            ("## Decisions\n", "## Decisions\n\nNone.\n", "section", "Decisions section holds `None.` and a table row"),
            ("| It is raw data |\n", "| It is raw data |\n\nNone.\n", "section", "holds `None.` and a table row"),
        ])
        self.assert_silent([("## Decisions\n", "## Decisions\n\nTwo choices bind the sprint.\n")])

    def test_fenced_row_of_a_record_table(self):
        self.assert_faults([
            (row, f"{row}\n```\n{row}```\n", kind, f"a row of the {name} table stands inside a code fence")
            for row, kind, name in (
                ("| P2 | Sort by shelf | The user reads by shelf | user, 2026-12-02 |\n", "section", "Decisions"),
                (f"| `{OUTPUT_NAME} :: *` | The census log | Out of scope | It is raw data |\n", "section",
                 "Deferred and Out of Scope"),
                ("| 02 | LedgerSave | Save the ledger | DELEGATED | W02 |\n", "sessions", "Sessions"),
            )
        ])

    def test_source_line_below_an_item_section(self):
        old = "No writer exists.\n"
        self.assert_faults([(old, f"{old}\n{self.CITED}\n", "header", "stands below a section heading of W02")])
        self.assert_silent([
            (old, f"{old}\n```\n{self.CITED}\n```\n"),
            (old, f"{old}\n**Source:** `pantry/format.txt`, line 4\n"),
        ])

    def test_indented_fence(self):
        old = "- [ ] The writer keeps every jar\n"
        words = "an indented code fence opens and never closes"
        self.assert_faults([(old, f"{old}\n    ```\n    a jar\n", "section", words)])
        self.assert_fault(f"{SPRINT_PART}\n- a\n\n    ~~~\n    b\n", "section", words)
        self.assert_silent([
            (old, f"{old}\n    ```\n    ## Lids\n    ```\n"),
            (old, f"{old}\n    ```\n    a\n    ```\n\n    ~~~~\n    ```\n    ~~~~\n"),
            ("No writer exists.\n", "No writer exists.\n\n~~~\n## Lids\n~~~\n"),
        ])

    def test_circle_of_dependencies(self):
        text = swap(SPRINT_PART, "**Depends On:** none", "**Depends On:** W02")
        code, lines, _ = self.lint_text(text)
        self.assertEqual((code, self.findings(lines)), (1, [
            ("header", f"the Depends On line of {name} leads back to {name}") for name in ("W01", "W02")
        ]))
        # A third item that depends on the circle stands outside it.
        third = SPRINT_PART[SPRINT_PART.index("### W02"):SPRINT_PART.index("---\n\n## Decisions")]
        third = third.replace("### W02", "### W03").replace("**Depends On:** W01", "**Depends On:** W01, W02")
        text = swap(text, "| DELEGATED | W02 |", "| DELEGATED | W02, W03 |")
        code, lines, _ = self.lint_text(swap(text, "\n---\n\n## Decisions", f"\n{third}\n---\n\n## Decisions"))
        self.assertEqual(len(self.findings(lines)), 2, lines)

    def test_step_without_a_path(self):
        self.assert_faults([(self.STEP, "1. Add the writer", "item-shape", "step 1 of W02 names no path")])
        self.assert_silent([
            (self.STEP, "1. Add the writer to\n   `pantry/save.py`"),
            (self.STEP, "1. Edit pantry/save.py"), (self.STEP, "1. Add it\n\nSee `pantry/save.py`."),
        ])
        ignored = swap(SPRINT_PART, "| `pantry/save.py` | CREATE", "| `.gitignore` | EDIT")
        self.assert_clean(swap(ignored, self.STEP, "1. `.gitignore` -- add the jar file"))
        makefile = swap(SPRINT_PART, "| `pantry/save.py` | CREATE", "| `Makefile` | EDIT")
        self.assert_clean(swap(makefile, self.STEP, "1. Makefile -- add the save target"))

    def test_indented_step(self):
        old = "2. `pantry/cli.py`"
        self.assert_faults([(old, f" {old}", "item-shape", "step 2 of W01 is indented")])
        self.assert_silent([
            (old, f"   1. read a line\n   2. split it\n{old}"),
            (self.STEP, f"{self.STEP}\n   1. one\n   2. two"),
        ])

    def test_verification_without_an_expected_result(self):
        self.assert_faults([("# expect: saved\n", "", "item-shape", "the Verification of W02 states no expected result")])
        self.assert_silent([
            ("# expect: saved\n", "// Expected: saved\n"),
            ("# expect: saved\n", "# user-run: open the jar\n"),
        ])

    def test_repeated_decision_id(self):
        self.assert_faults([("| P2 |", "| P1 |", "section", "the Decisions ID P1 is repeated")])

    def test_section_and_cell_with_no_text_yet(self):
        self.assert_faults([
            ("No writer exists.", "TBD", "section", "the Problem section of W02 holds only `TBD`"),
            ("No writer exists.", "<!-- write\nthis -->", "section", "the Problem section of W02 is empty"),
            ("| A diff stays small |", "| todo |", "section", "Rationale cell that reads `todo`"),
            ("| Save the ledger |", "| ... |", "sessions", "Objective cell that reads `...`"),
        ])
        self.assert_silent([("No writer exists.", "The TBD list is empty. <!-- checked -->")])

    def test_title_place_and_abbreviation(self):
        title = "# PAN Consolidated Context Part 1: Jar Ledger\n"
        self.assert_faults([(title, title.replace("PAN", "PBN"), "header", "the title names PBN")])
        self.assert_fault(f"{swap(SPRINT_PART, title, '')}\n{title}", "header", "the title stands below")
        self.assert_clean(swap(SPRINT_PART, title, title.replace("PAN", "PBN")), path=self.root / "drafts" / SPRINT_NAME)

    def test_criterion_with_no_text(self):
        old = "- [ ] The writer keeps every jar\n"
        self.assert_faults([(old, f"{old}- [ ]\n", "item-shape", "a checklist line of W02 holds no text")])

    def test_forms_that_read_like_the_template(self):
        self.assert_silent([("## Decisions\n", "##\tDecisions\n"), ("# PAN Consolidated", "\ufeff# PAN Consolidated")])
        self.assert_faults([
            ("## Decisions\n", "## Decisions ##\n", "section", "`Decisions ##`"),
            (f"`{OUTPUT_NAME} :: The label Field`", f"`{OUTPUT_NAME} :: The label Field`, `{OUTPUT_NAME} :: Shelf Census`",
             "source", "is not one citation"),
            ("No loader exists.", "~~~\nNo loader exists.", "section", "never closes"),
            ("#### Problem\n\nNo writer", "#### Summary\n\nX.\n\n#### Problem\n\nNo writer", "section", "W02 repeats"),
        ])


class TestWrittenFields(PartCase):
    """What each field must hold, each fault beside its nearest correct form."""

    STEP = "1. `pantry/save.py` -- add the writer"
    ROW = "| `pantry/save.py` | CREATE | 3.0 / ~1.1K tok |"
    FENCE = "python -m pantry save\n# expect: saved\n"

    def assert_faults(self, cases, *flags):
        for old, new, kind, words in cases:
            with self.subTest(words=words, new=new):
                self.assert_fault(swap(SPRINT_PART, old, new), kind, words, *flags)

    def assert_silent(self, cases, *flags):
        for old, new in cases:
            with self.subTest(new=new):
                self.assert_clean(swap(SPRINT_PART, old, new), *flags)

    def assert_path_fault(self, cell, words):
        """The Path cell is a finding, and the roll-up of the part does not hold it."""
        text = swap(SPRINT_PART, "| `pantry/format.txt` | READ |", f"| {cell} | READ |")
        with self.subTest(cell=cell):
            self.assert_fault(text, "item-shape", words)
            entries = lint.roll_up([lint.parse_part(text)], self.root)
            self.assertEqual([entry.path for entry in entries], ["pantry/cli.py", "pantry/load.py", "pantry/save.py"])

    def test_field_not_written_yet(self):
        self.assert_faults([
            ("**Sprint:** JarLedger", "**Sprint:** TBD", "header", "**Sprint:** reads `TBD`"),
            ("**Purpose:** The ledger loads and saves jar records.", "**Purpose:** TODO", "header", "**Purpose:** reads `TODO`"),
            ("Part 1: Jar Ledger", "Part 1: TBD", "header", "the title names no topic"),
            ("### W02: Save the ledger", "### W02: TBD", "header", "the title of W02 reads `TBD`"),
            ("- [ ] The writer keeps every jar", "- [ ] TBD", "item-shape", "a checklist line of W02 holds no text"),
            ("- [ ] The writer keeps every jar", "- [ ] The writer keeps every jar\n- [x] **TODO**", "item-shape",
             "a checklist line of W02 holds no text"),
            ("No writer exists.", "- TBD\n- `TODO`", "section", "the Problem section of W02 holds only"),
            ("One function writes the file whole.", "TBD", "item-shape", "the approach of W02 reads `TBD`"),
            (self.STEP, "1. `pantry/save.py` -- TBD", "item-shape", "step 1 of W02 states no edit"),
            ("| 3.0 / ~1.1K tok |", "| TBD / ~TBD tok |", "item-shape", "Size cell that reads"),
            ("| A diff stays small |", "| **TBD** |", "section", "Rationale cell that reads"),
        ])
        for title in ("### Jar names\n\nTBD\n", "### TBD\n\nA jar name is lower case.\n", "### Jar names\n"):
            with self.subTest(title=title):
                text = swap(REFERENCE_PART, "### Jar names\n\nA jar name is lower case.\n", title)
                self.assert_reference_fault(text, "section", "is not written yet")
        text = swap(SPRINT_PART, f"{OUTPUT_NAME} :: The label Field", f"{OUTPUT_NAME} :: TBD")
        self.assert_fault(text, "source", "TBD", path=self.root / "drafts" / SPRINT_NAME)

    def test_field_that_only_mentions_such_a_word(self):
        self.assert_silent([
            ("**Purpose:** The ledger loads", "**Purpose:** The TODO list loads"),
            ("### W02: Save the ledger", "### W02: Drop the TODO marker"),
            ("- [ ] The writer keeps every jar", "- [ ] No TBD stays in the ledger"),
            (self.STEP, "1. `pantry/save.py` -- remove the TODO line"),
        ])

    def test_field_of_the_facts_by_stage(self):
        self.assert_faults([
            ("### W02: Save the ledger", "### W02: TBD", "header", "the title of W02"),
            ("- [ ] The writer keeps every jar", "- [ ] TBD", "item-shape", "holds no text"),
        ], "--stage", "facts")
        self.assert_silent([
            (self.STEP, "1. `pantry/save.py` -- TBD"), ("| `pantry/save.py` | CREATE", "| TBD | CREATE"),
        ], "--stage", "facts")

    def test_path_cell_not_written_yet(self):
        for cell in ("TBD", "`TODO`", "`...`"):
            self.assert_path_fault(cell, "Path cell that reads")
        self.assert_path_fault("", "empty Path cell")

    def test_path_cell_outside_the_project(self):
        for cell in ("`../lids/a.txt`", "`pantry/../../lids/a.txt`", "`./../a.txt`", r"`..\lids\a.txt`", "../a.txt",
                     "`/lids/a.txt`", "`C:/lids/a.txt`", r"`C:\lids\a.txt`", "`~/lids/a.txt`"):
            self.assert_path_fault(cell, "outside the project")

    def test_path_cell_that_is_not_one_path(self):
        for cell in ("`pantry/a.txt`, `pantry/b.txt`", "`pantry/a.txt, pantry/b.txt`", "`pantry/a.txt pantry/b.txt`",
                     "pantry/a.txt and pantry/b.txt", "`pantry/a.txt`<br>`pantry/b.txt`", "[a](pantry/a.txt)",
                     "[`pantry/a.txt`](pantry/a.txt)", "`pantry/a.txt:12`", "`pantry/a.txt:12-20`", "`pantry/a.txt#L12`",
                     "`pantry/a.txt` (new)", "**pantry/a.txt**"):
            self.assert_path_fault(cell, "is not one plain path")

    def test_path_cell_in_a_correct_form(self):
        old = "| `pantry/format.txt` |"
        self.assert_silent([
            (old, f"| {cell} |") for cell in (
                "pantry/format.txt", "`./pantry/format.txt`", "`pantry/lids/../format.txt`", "`docs/Jar List.md`",
                "`Makefile`", "`.gitignore`", "`pantry/[shelf]/page.txt`", "`pantry/(lids)/page.txt`", "`pantry/lids/`",
                "`pantry/*.txt`", "`pantry/v1.2 notes/a.txt`", "`..pantry/a.txt`",
            )
        ])
        self.assert_silent([(old, f"| `{(self.root / 'pantry' / 'format.txt').as_posix()}` |")], "--config", self.config())

    def config(self):
        path = self.root / "planwise" / "config.yaml"
        self.write(path, "project:\n  name: Pantry\n")
        return path

    def test_fenced_row_stays_out_of_the_roll_up(self):
        text = swap(SPRINT_PART, f"{self.ROW}\n", f"{self.ROW}\n\n```\n| `pantry/lid.py` | READ | 1.0 / ~0.4K tok |\n```\n")
        entries = lint.roll_up([lint.parse_part(text)], self.root)
        self.assertNotIn("pantry/lid.py", [entry.path for entry in entries])

    def test_step_file_without_a_row(self):
        words = "which its Files Touched table does not list"
        self.assert_faults([
            ("| `pantry/cli.py` | EDIT | 2.0 / ~0.8K tok |\n", "", "item-shape", f"step 2 of W01 opens with pantry/cli.py, {words}"),
            (self.STEP, "1. `pantry/lid.py:12` -- add the writer", "item-shape", f"opens with pantry/lid.py, {words}"),
            (self.STEP, "1. pantry/lid.py -- add the writer", "item-shape", words),
            (self.STEP, "1. **`lid.py`** adds the writer", "item-shape", words),
            (self.STEP, "1. `pantry/lid.sql` -- add the table", "item-shape", words),
        ])
        self.assert_silent([
            (self.STEP, step) for step in (
                "1. `./pantry/save.py` -- add the writer that `pantry/lid.py` calls", "1. `pantry/save.py:12-20` -- add it",
                "1. `pantry/save.py::save` -- add it", "1. In `pantry/lid.py`, add it", "1. **`pantry/save.py`.** Add it",
                "1. `save()` in `pantry/save.py` -- add it", "1. `python -m pantry save pantry/save.py` runs",
                "1. pantry/save.py: add it", r"1. `pantry\save.py` -- add it",
            )
        ])

    def test_verification_result_inside_the_fence(self):
        result = "the Verification of W02 states no expected result"
        command = "the Verification of W02 holds no command"
        self.assert_faults([
            (self.FENCE, "python check.py --expect-files 3\n", "item-shape", result),
            (self.FENCE + "```\n", "python -m pantry save\n```\n\nExpect: saved\n", "item-shape", result),
            (self.FENCE, "python -m pantry save  # with --expect-files\n", "item-shape", result),
            (self.FENCE, "grep 'a # expect: b' pantry/save.py\n", "item-shape", result),
            (self.FENCE, "cat -- expected.txt\n", "item-shape", result),
            (self.FENCE, "python -m pantry save\n# expect: TBD\n", "item-shape", result),
            (self.FENCE, "python -m pantry save\n# expect:\n", "item-shape", result),
            (self.FENCE, "python -m pantry save\n# an unexpected end\n", "item-shape", result),
            (self.FENCE, "# expect: saved\n", "item-shape", command),
            (self.FENCE, "TBD\n# expect: saved\n", "item-shape", command),
            (self.FENCE, "Expected output:\nsaved\n", "item-shape", command),
        ])

    def test_verification_result_forms(self):
        self.assert_silent([(self.FENCE, f"{lines}\n") for lines in (
            "python -m pantry save   # expect: saved", "python -m pantry save  # pre-edit: 0 -> expect 1",
            "python -m pantry save\nExpected: saved", "python -m pantry save\nexpected output:\nsaved",
            "python -m pantry save\n# expect:\n#   saved", "npm test // expected: 3 passed", "SELECT 1; -- expects 1 row",
            "dir pantry\nREM expect: 3 files", "(save) ; expect: saved", "save() % expect: saved", "save  /* expect: saved */",
            "pantry save -> pre-edit 0, expect 1", "python -m pantry save  # 3 jars expected", "# user-run: open the jar",
            "user-run: open the jar", "python -c \"\nprint('a')\"  # expect \"a\"", "echo \"it's\"  # it's the expected \"a\"",
            "python check.py --expect-files 3  # expect: 3 files",
        )])
        other = "```\npython -m pantry save\n```\n\n```\n# expect: saved\n```\n"
        self.assert_silent([(f"```\n{self.FENCE}```\n", other)])

    def test_sessions_section_by_stage(self):
        table = SPRINT_PART[SPRINT_PART.index("| # | Name"):SPRINT_PART.index("---\n\n## Work Items")]
        for body in ("", "TBD\n\n", "#### Later\n\n### W09: Lids\n\n", "None.\n\n## Sessions\n\n"):
            with self.subTest(body=body):
                text = swap(SPRINT_PART, table, body)
                self.assert_clean(text, "--stage", "facts")
                self.assertEqual(self.lint_text(text, "--stage", "design")[0], 1)

    def test_design_name_at_the_wrong_level_by_stage(self):
        self.assert_faults([
            ("## Decisions\n", "## Resolution\n\nText.\n\n## Decisions\n", "section", "no section `Resolution`"),
            ("No writer exists.\n", "No writer exists.\n\n#### Sessions\n\nText.\n", "section", "no section `Sessions`"),
        ], "--stage", "facts")

    def test_headings_of_free_text(self):
        old = "A jar name is lower case.\n"
        for free in ("#### Detail\n\nNo digits.\n", "### Q1 report names\n\nOne per quarter.\n"):
            with self.subTest(free=free):
                self.assert_clean(swap(REFERENCE_PART, old, f"{old}\n{free}"), path=self.reference)
        for lost, words in (
            ("#### Files Touched\n\nText.\n", "the H4 `Files Touched` stands outside a work item"),
            ("### Q1. Which case?\n\nAnswer:\n", "the question `Q1. Which case?` stands outside"),
        ):
            with self.subTest(lost=lost):
                self.assert_reference_fault(swap(REFERENCE_PART, old, f"{old}\n{lost}"), "section", words)
        above = swap(REFERENCE_PART, "### Jar names\n", "#### Detail\n\nText.\n\n### Jar names\n")
        self.assert_reference_fault(above, "section", "the H4 `Detail`")
        enables = swap(REFERENCE_PART, "jars in one way.\n", "jars in one way.\n\n### Detail\n\n#### More\n\nText.\n")
        self.assert_reference_fault(enables, "section", "the H4 `More`")

    def test_step_that_opens_with_no_file(self):
        self.assert_silent([(self.STEP, f"1. {step}") for step in (
            "`SHELF_ORDER` -- add the shelf key in `pantry/save.py`", "`make` -- run it after the edit of `pantry/save.py`",
            "`application/json` becomes the reply type in `pantry/save.py`", "`/jars` gets a save branch in `pantry/save.py`",
            "Node.js callers get a flag in `pantry/save.py`", "`pantry/lid.py` -- move its writer to `pantry/save.py`",
            "`pantry/lid.py` -- move its writer to `pantry/./save.py`", "`Makefile` -- add `pantry/save.py`",
            "`origin/main` -- read pantry/save.py there first", "`jars/{id}` -- add the route of the writer in jars.txt",
            "Read/write calls move to the writer", "Node.js/npm callers get the writer", "`tests/test_*.py` -- call the writer",
            "`pantry.save` -- add the writer", "`save.py` -- add the writer", "`./save.py` -- add the writer",
            "`/home/jars/pantry/save.py` -- add the writer", r"`D:\jars\pantry\save.py` -- add the writer",
        )])

    def test_step_file_below_a_folder_or_glob_row(self):
        row = "| `pantry/save.py` | CREATE |"
        for path in ("pantry/", "pantry/*.py", "pantry/**", "pantry/**/*.py", "**/save.py"):
            with self.subTest(path=path):
                self.assert_clean(swap(SPRINT_PART, row, f"| `{path}` | EDIT |"))
        self.assert_fault(swap(SPRINT_PART, row, "| `lids/*.py` | EDIT |"), "item-shape", "opens with pantry/save.py")

    def test_step_file_that_only_holds_a_listed_path(self):
        self.assert_faults([
            (self.STEP, f"1. `{name}` -- add the writer", "item-shape", f"opens with {name}, which")
            for name in ("old/pantry/save.py", "pantry/save.py.md", "pantry/save.pyi")
        ])

    def test_two_spellings_of_one_path(self):
        self.assert_silent([
            (self.STEP, f"1. {name} -- add the writer") for name in (
                "`pantry/lids/../save.py`", "`pantry/./save.py`", "pantry/./save.py", "`pantry//save.py`",
            )
        ])
        for name in ("pantry/lids/../save.py", "pantry/./save.py", r"pantry\.\save.py"):
            with self.subTest(name=name):
                text = swap(SPRINT_PART, "| `pantry/save.py` |", f"| `{name}` |")
                self.assert_clean(text)
                entries = lint.roll_up([lint.parse_part(SPRINT_PART), lint.parse_part(text)], self.root)
                self.assertEqual([entry.path for entry in entries], [
                    "pantry/cli.py", "pantry/format.txt", "pantry/load.py", "pantry/save.py",
                ])
        twice = f"{self.ROW}\n{self.ROW.replace('pantry/', 'pantry/./')}"
        self.assert_faults([(self.ROW, twice, "item-shape", "1 of 2 Files Touched rows of W02 cannot be used")])

    def test_plain_result_under_a_bare_label(self):
        self.assert_silent([(self.FENCE, f"{lines}\n") for lines in (
            "python -m pantry save\n# expect:\nsaved", "python -m pantry save\n# Expected output:\nsaved\n2 jars",
            "python -m pantry save\n\n// expected:\n\n3 jars  # in all", "python -m pantry save  # expect:\nsaved",
        )])
        result = "the Verification of W02 states no expected result"
        self.assert_faults([
            (self.FENCE, "# expect:\npython -m pantry save\n", "item-shape", result),
            (self.FENCE, "python -m pantry save\n# expect:\nTBD\n", "item-shape", result),
        ])

    def test_glob_with_two_double_stars(self):
        old = "| `pantry/format.txt` |"
        self.assert_silent([(old, f"| {cell} |") for cell in ("`pantry/**/lids/**`", "pantry/**/lids/**", "`**/lids/**`")])

    def test_step_with_no_edit(self):
        words = "step 1 of W02 states no edit"
        self.assert_faults([(self.STEP, f"1. {step}", "item-shape", words) for step in (
            "`pantry/save.py` --", "`pantry/save.py`", "pantry/save.py", "**`pantry/save.py`**:", "`pantry/save.py` \u2014",
            "`pantry/save.py` -- <!-- write this -->", "`pantry/save.py`\n   - TODO",
        )])
        self.assert_silent([(self.STEP, f"1. {step}") for step in (
            "`pantry/save.py` --\n   add the writer", "`pantry/save.py`\n   - add the writer", "Create `pantry/save.py`",
            "`pantry/save.py`\n\n   ```\n   jars = []\n   ```",
        )])

    def test_resolution_with_no_approach(self):
        old = "One function writes the file whole.\n"
        words = "the Resolution of W02 states no approach"
        self.assert_faults([(old, new, "item-shape", words) for new in ("", "<!-- write this -->\n", "---\n")])
        self.assert_silent([(old, "```\nload -> sort -> save\n```\n")])

    def test_field_that_holds_only_a_comment(self):
        note = "<!-- write this -->"
        self.assert_faults([
            ("**Purpose:** The ledger loads and saves jar records.", f"**Purpose:** {note}", "header", "**Purpose:** reads"),
            ("Part 1: Jar Ledger", f"Part 1: {note}", "header", "the title names no topic"),
            ("### W02: Save the ledger", f"### W02: {note}", "header", "the title of W02"),
            ("| A diff stays small |", f"| {note} |", "section", "Rationale cell"),
            ("| Save the ledger |", f"| {note} |", "sessions", "Objective cell"),
            ("| 3.0 / ~1.1K tok |", f"| {note} |", "item-shape", "Size cell"),
            ("| `pantry/format.txt` | READ |", f"| {note} | READ |", "item-shape", "Path cell"),
            ("- [ ] The writer keeps every jar", f"- [ ] {note}", "item-shape", "a checklist line of W02 holds no text"),
            ("No writer exists.", f"TBD {note}", "section", "the Problem section of W02 holds only `TBD`"),
        ])
        text = swap(REFERENCE_PART, "A jar name is lower case.", note)
        self.assert_reference_fault(text, "section", "the convention `Jar names` is not written yet")

    def test_comment_beside_text_or_inside_a_quote(self):
        note = "<!-- jar:start -->"
        self.assert_silent([
            ("**Purpose:** The ledger", f"**Purpose:** {note} The ledger"),
            ("| A diff stays small |", f"| `{note}` |"), ("| A diff stays small |", "| `*` |"),
            ("- [ ] The writer keeps every jar", f"- [ ] `{note}`"),
            ("No writer exists.", f"```\n{note}\n```"), ("# expect: saved", f"# expect: {note}"),
            (NO_QUESTION, f"{NO_QUESTION}\n<!-- asked\non the first day -->\n"),
            ("**Sprint:** JarLedger\n", "**Sprint:** JarLedger\n<!-- one sprint -->\n"),
        ])
        text = swap(REFERENCE_PART, "A jar name is lower case.", f"```\n{note}\n```")
        self.assert_clean(swap(text, "Scope\n\nNone.\n", f"Scope\n\nNone.\n\n{note}\n"), path=self.reference)


class TestWhereTextIsRead(PartCase):
    """Correct text that a check could take for a fault, each form beside the fault that looks like it."""

    STEP = "1. `pantry/save.py` -- add the writer"
    ROW = "| `pantry/save.py` | CREATE | 3.0 / ~1.1K tok |"
    FENCE = "python -m pantry save\n# expect: saved\n"

    def assert_faults(self, cases, *flags):
        for old, new, kind, words in cases:
            with self.subTest(words=words, new=new):
                self.assert_fault(swap(SPRINT_PART, old, new), kind, words, *flags)

    def assert_silent(self, cases, *flags):
        for old, new in cases:
            with self.subTest(new=new):
                self.assert_clean(swap(SPRINT_PART, old, new), *flags)

    def test_step_edit_below_a_blank_line(self):
        self.assert_silent([(self.STEP, f"1. `pantry/save.py`{edit}") for edit in (
            "\n\n```\njars = []\n```", "\n\n- add the writer\n- sort the jars", "\n\nAdd the writer.", " --\n\n~~~\nsave()\n~~~",
            "\n\n| Old | New |\n|---|---|\n| load | save |", "\n\n   ```\n   a\n   ```\n\n- add the writer",
        )])
        self.assert_silent([(
            "1. `pantry/load.py` -- add the loader\n", "1. `pantry/load.py`\n\n```\n9. a jar\n```\n\n",
        )])
        words = "step 1 of W02 states no edit"
        self.assert_faults([(self.STEP, f"1. `pantry/save.py`{edit}", "item-shape", words) for edit in (
            "\n\n- TODO", "\n\nTBD", "\n\n---", "\n\n<!-- add the writer -->",
        )])
        self.assert_faults([(
            "1. `pantry/load.py` -- add the loader", "1. `pantry/load.py`\n", "item-shape", "step 1 of W01 states no edit",
        )])

    def test_commented_out_text(self):
        item = "### W09: Lids\n\n**Agent:** Nobody\n\n#### Extra\n\n{one paragraph}\n"
        row = "| P2 | Sort by shelf | The user reads by shelf | user, 2026-12-02 |\n"
        self.assert_silent([
            ("### W02: Save the ledger", f"<!--\n{item}-->\n\n### W02: Save the ledger"),
            (row, f"{row}<!-- | P2 | Sort |  | never | -->\n"), (row, f"<!--\n| P2 | Sort |  |\n-->\n{row}"),
            (NO_QUESTION, f"## Open Questions\n\nNone.\n\n<!--\n{QUESTION_1}-->\n"),
            (self.STEP, f"{self.STEP}\n<!-- 2. add the lids\n3. sort them\n-->"),
            (self.STEP, f"<!--\n1. add the lids\n-->\n{self.STEP}"),
            (f"{self.ROW}\n", f"{self.ROW}\n<!--\n| `pantry/lid.py` | UPDATE | TBD |\n-->\n"),
            ("- [ ] The writer keeps every jar", "- [ ] The writer keeps every jar\n<!--\n- [ ] TBD\n-->"),
            ("No writer exists.", "No writer exists. <!-- {one paragraph} -->"),
            ("No writer exists.", "No writer exists.\n\n<!--\n```\nan open fence\n-->"),
            ("## Decisions\n", "<!--\n## Lids\n\n# Jars\n\n#### Extra\n-->\n\n## Decisions\n"),
        ])
        text = swap(SPRINT_PART, "### W02: Save the ledger", f"<!--\n{item}-->\n\n### W02: Save the ledger")
        self.assertEqual([found.id for found in lint.parse_part(text).items], ["W01", "W02"])
        # The numbers of the lines below a comment do not move.
        code, lines, _ = self.lint_text(swap(text, "| `pantry/save.py` | CREATE | 3.0", "| `pantry/save.py` | CREATE | TBD"))
        line = lint.parse_part(text).items[1].sections["Files Touched"].line
        self.assertEqual(code, 1)
        self.assertIn(f":{line + 4} item-shape", lines[0])

    def test_comment_mark_that_opens_no_comment(self):
        old = "No writer exists."
        self.assert_silent([(old, new) for new in (
            "The mark `<!--` opens a note, and `-->` ends it.", "```\n<!--\n```\n\nThe text ends with `-->`.",
            "The mark <!-- stands in the text.\n\nThe end --> stands here.", "The mark <!-- has no end.",
            "~~~~\n<!-- jar -->\n```\n~~~~", "``a ` <!-- b``",
        )])
        self.assert_faults([(old, f"A `<!--` mark.\n\n{{one paragraph}}\n\nThe {end} mark.", "section", "{one paragraph}")
                            for end in ("`-->`", "-->")])

    def test_result_below_an_unwritten_line(self):
        self.assert_silent([(self.FENCE, f"python -m pantry save\n{lines}\n") for lines in (
            "# expect:\n...\nsaved", "# expect:\n#\n# saved", "# expect:\n#\n# ...\n#\n#   3 jars", "expected output:\n...\nsaved",
            "# expect:\n\n...\n\nsaved\n...",
        )])
        self.assert_silent([(self.FENCE, "# expect:\n# user-run: open the jar\n")])
        words = "the Verification of W02 states no expected result"
        self.assert_faults([(self.FENCE, lines, "item-shape", words) for lines in (
            "python -m pantry save\n# expect:\n...\n#\n", "python -m pantry save\n# expect:\n...\n```\n\n```\npython -m pantry load\n",
            "# expect:\n#\npython -m pantry save\n",
        )])

    def test_label_with_an_unwritten_word(self):
        words = "the Verification of W02 states no expected result"
        for lines in (
            "python -m pantry save\n# expect: TBD\npython -m pantry load\n", "python -m pantry save\n# expect: TODO\n\nsaved\n",
            "expected: TBD\npython -m pantry save\n", "python -m pantry save\n# expect: ...\nsaved\n",
            "python -m pantry save\n# expect:\n# expect:\n", "python -m pantry save\n# expect:\n# expect: TBD\nsaved\n",
            "python -m pantry save\n# expect:\nTBD\npython -m pantry load\n",
        ):
            with self.subTest(lines=lines):
                found = self.findings(self.lint_text(swap(SPRINT_PART, self.FENCE, lines))[1])
                self.assertEqual(found, [("item-shape", f"{words} inside its fence")])
        self.assert_silent([(self.FENCE, lines) for lines in (
            "python -m pantry save\n# expect:\n# expect: saved\n", "# expect:\npython -m pantry save  # expect: saved\n",
            "python -m pantry save\n# expect: TBD\n# expect: saved\n", "expected:\npython -m pantry save  # expect: saved\n",
        )])

    def test_template_text_as_the_stated_result(self):
        self.assert_faults([(self.FENCE, f"python -m pantry save{lines}\n", "section", "{expected output}") for lines in (
            "\n-- expect: {expected output}", "\n// expect: {expected output}", "\n# Expected: {expected output}",
            "\nexpected output: {expected output}", "  /* expect: {expected output} */", "\n# expect: `{expected output}`",
            "\n# expect:\n#   {expected output}", "  # {expected output} expected",
        )])
        self.assert_silent([(self.FENCE, "grep -o '{path}' part.md\n// expect: {path}\n"),
                            (self.FENCE, "python -m pantry save\n// expect: the text {expected output} in a line\n")])

    def test_mistyped_comment_end_in_a_part(self):
        row = "| P2 | Sort by shelf | The user reads by shelf | user, 2026-12-02 |\n"
        words = "this comment runs over more than one line"
        note = "\n<!-- checked -->\n"
        self.assert_faults([(old, new, "section", words) for old, new in (
            (row, f"<!-- checked ->\n{row}{note}"), (row, f"<!-- checked\n{row}{note}"), (row, f"<!-- checked ->\n{row}-->\n"),
            (row, f"<!-- checked --\n{row}\nLoad --> save.\n"), (NO_QUESTION, f"## Open Questions\n\nNone.\n\n<!-- asked ->\n\n{QUESTION_1}{note}"),
            ("No writer exists.", f"No writer exists.\n\n<!-- read -- >\n\nThe lids are lost.\n{note}"),
        )])
        self.assert_silent([("No writer exists.", f"No writer exists.\n\n{text}") for text in (
            "<!-- the mark `<!--` opens\na note -->", "<!-- one --> <!-- two -->", "<!-- a -> b -->", "<!-- one\ntwo -->\n<!-- three\nfour -->",
            "<!--\nload -> save\n\n---\n-->", "<!--\n- a jar\n--> A lid.", "A jar <!-- see the pre-\nedit --> is open.",
            "<!-- one jar \u2014\ntwo lids -->",
        )])

    def test_comment_of_several_lines_that_hides_only_sentences(self):
        self.assert_silent([("No writer exists.", f"No writer exists.\n\n{text}\n\nThe jars are open.") for text in (
            "<!-- the limit is a guess --\nmeasure it again -->", "<!-- flow: load ->\nsave -->", "<!-- load --\n\nsort -->",
            "<!-- ---- Jars ----\nall of the pantry\n---- -->", "<!-- one ->\n\n---\n\ntwo -->",
        )])
        words = "this comment runs over more than one line"
        self.assert_faults([("No writer exists.", f"No writer exists.\n\n<!-- checked ->\n{line}\n-->", "section", words) for line in (
            "| P3 | One lid |", "- one lid", "  * one lid", "2. add the lids", "- [ ] The lids fit", "### Q1. Which lid?", "#### Extra",
            "**Session:** 02", "<!-- a lid",
        )])

    def test_mistyped_comment_end_above_an_arrow_in_a_sentence(self):
        words = "this comment runs over more than one line"
        self.assert_faults([("No writer exists.", f"No writer exists.\n\n{text}", "section", words) for text in (
            "<!-- checked ->\nThe loader maps a jar --> a lid.", "<!-- the limit \u2014>\nis a guess --> of last week.",
            "<!-- checked --\n\nThe lids are lost.\n\nA jar --> a lid.", "<!-- checked ->\nThe lids are lost.\n--> A lid.",
            "<!-- checked ->\nA jar --> a lid. <!-- done -->",
        )])
        self.assert_silent([("No writer exists.", f"No writer exists.\n\n{text}\n\nThe jars are open.") for text in (
            "<!-- flow: load ->\nsave -->  ", "<!-- flow: load ->\nsave --> <!-- sort -->", "<!-- flow: load ->\nsave --> <!-- sort\nit -->",
            "<!-- a guess\nof last week --> on jars.", "<!-- a -> b\nc --> on jars.", "<!-- checked -> --> on jars.",
        )])

    def test_step_file_above_a_closing_paragraph(self):
        words = "step 1 of W02 opens with pantry/lid.py"
        step = "1. `pantry/lid.py` -- add the writer"
        self.assert_faults([(self.STEP, f"{step}{below}", "item-shape", words) for below in (
            "\n\nThe reader of `pantry/save.py` stays.", "\n\n- sort the jars\n\n**Note.** `pantry/save.py` stays.\n\n- `pantry/save.py`",
        )])
        self.assert_silent([(self.STEP, f"{step}{below}") for below in (
            "\n\n- call it in `pantry/save.py`", "\n\n   The caller is `pantry/save.py`.", "\n\n```\na\n\npantry/save.py\n```",
            "\nand call it in `pantry/save.py`", "\n\n| Old | New |\n|---|---|\n| lid | `pantry/save.py` |",
        )])
        makefile = swap(SPRINT_PART, "| `pantry/save.py` | CREATE", "| `Makefile` | EDIT")
        self.assert_clean(swap(makefile, self.STEP, "1. Add the save target\n\nThe file is Makefile"))

    def test_step_file_outside_a_row_with_braces_or_brackets(self):
        old = "| `pantry/save.py` | CREATE | 3.0 / ~1.1K tok |\n"
        self.assert_faults([
            (old, f"{old}| `{row}` | EDIT | 1.0 / ~0.4K tok |\n".replace("`pantry/save.py`", "`pantry/jar.py`"), "item-shape",
             "step 1 of W02 opens with pantry/save.py")
            for row in ("lids/{a,b}.py", "app/[id]/page.tsx", "pantry/l{id,oad}.py", "lids/*/x[ab].py", "pantry/lid[ab]/x.py")
        ])
        rows = swap(SPRINT_PART, "| `pantry/save.py` |", "| `pantry/{save,load}.py` |")
        for name in ("pantry/save.py", "./pantry/save.py", "lids/../pantry/save.py", r"pantry\save.py"):
            with self.subTest(name=name):
                self.assert_clean(swap(rows, self.STEP, f"1. `{name}` -- add it"))

    def step_beside_row(self, row, name):
        """The sprint part whose W02 lists `row` alone, with a step that opens with `name`."""
        return swap(swap(SPRINT_PART, "| `pantry/save.py` |", f"| `{row}` |"), self.STEP, f"1. `{name}` -- add it")

    def assert_rows(self, cases, reported):
        for row, name in cases:
            with self.subTest(row=row, name=name):
                text = self.step_beside_row(row, name)
                if reported:
                    self.assert_fault(text, "item-shape", f"step 1 of W02 opens with {name}, which")
                else:
                    self.assert_clean(text)

    def test_step_file_that_a_pattern_row_does_not_list(self):
        for name in ("README.md", "setup.py", "agents/SKILL.md", "docs/deep/a.md", "SKILL.md", "lids/a.py"):
            self.write(self.root / name, "")
        with mock.patch.object(lint, "_project_root", return_value=self.root):
            self.assert_rows([
                ("pantry/{store,load}.py", "other.py"), ("src/{pantry,shelf}/save.py", "docs/save.py"), ("docs/*.md", "README.md"),
                ("src/*.py", "setup.py"), ("skills/{name}/SKILL.md", "agents/SKILL.md"), ("app/[id]/page.tsx", "lids/db.py"),
                ("skills/{name}/SKILL.md", "SKILL.md"), ("pantry/{store,load}.py", "pantry/other.py"), ("pantry/{store,load}.py", "pantry/store/a.py"),
                ("docs/*.md", "docs/deep/a.md"), ("src/{name}.py", "src/jars/a.py"), ("pantry/**", "lids/a.py"), ("db/?.sql", "db/12.sql"),
                ("lids/{a,b}{c,d}.py", "lids/ab.py"), ("pantry/{store,{load,save}}.py", "pantry/sort.py"),
            ], reported=True)

    def test_step_file_that_a_pattern_row_lists(self):
        self.write(self.root / "docs" / "a.md", "")
        self.write(self.root / "pantry" / "load.py", "")
        with mock.patch.object(lint, "_project_root", return_value=self.root):
            self.assert_rows([
                ("pantry/{store,load}.py", "pantry/load.py"), ("pantry/{store,load}.py", "store.py"), ("docs/*.md", "docs/a.md"),
                ("docs/**/*.md", "docs/a.md"), ("**/*.md", "docs/a.md"), ("docs/**", "docs/a.md"), ("docs/**", "docs/deep/b.md"),
                ("pantry/{store,{load,save}}.py", "pantry/save.py"), ("lids/{a,b}{c,d}.py", "lids/bc.py"), ("db/?.sql", "db/1.sql"),
                ("app/[id]/page.tsx", "app/7/page.tsx"), ("app/[id]/page.tsx", "[id]/page.tsx"), ("docs/{,old/}b.md", "docs/old/b.md"),
                ("docs/{,old/}b.md", "docs/b.md"), ("src/**.py", "src/jars/a.py"),
            ], reported=False)

    def test_step_file_below_a_folder_of_a_pattern_that_holds_a_dot(self):
        rows = (
            (".jars/{lids,notes.yml}", ".jars/lids/ci.yml"), ("p/{lids,pantry/save.py}", "p/lids/x.md"),
            ("app/{shop,blog}/[...slug]", "app/shop/[...slug]/page.tsx"), ("lids/{core,ui}/.jar-kit/", "lids/core/.jar-kit/jar.json"),
            ("docs/{v1.2,v1.3}/", "docs/v1.2/a.md"),
        )
        listed = "| `pantry/save.py` |"
        for row, name in rows:
            with self.subTest(row=row, name=name):
                self.assert_clean(swap(swap(SPRINT_PART, listed, f"| `{row}` |"), self.STEP, f"1. `{name}` -- add it"))

    def test_step_file_in_another_folder_than_a_glob(self):
        self.assert_rows([("lids/*.py", "pantry/save.py"), ("lids/**/*.py", "pantry/save.py")], reported=True)
        self.write(self.root / "pantry" / "save.py", "")  # a name that exists is a full path, never a short name
        with mock.patch.object(lint, "_project_root", return_value=self.root):
            self.assert_rows([("lids/*/save.py", "pantry/save.py")], reported=True)

    def test_step_file_beside_a_row_with_a_double_star(self):
        self.assert_rows([
            ("docs/**", "pantry/save.py"), ("lids/**/*.py", "pantry/save.py"), ("lids/**/{a,b}/*.py", "pantry/a/save.py"),
            ("lids/**/**", "pantry/save.py"), ("lids/**.py", "pantry/save.py"),
        ], reported=True)
        self.assert_rows([
            ("app/**/[id]/page.tsx", "jars/lids/7/page.tsx"), ("lids/**/*.py", "save.py"), ("docs/**/lids/*.md", "jars/lids/a.md"),
            ("docs/**/{a,b}/**/x.md", "jars/a/old/x.md"), ("docs/**", "docs/old/a.md"), ("docs/**/(old)/*.md", "jars/(old)/a.md"),
        ], reported=False)

    def test_step_file_below_a_folder_that_a_pattern_names(self):
        self.assert_rows([
            ("db/{old,new}", "db/old/a.sql"), ("db/{old,new}/", "db/new/deep/a.sql"), ("app/[id]", "app/7/page.tsx"),
            ("skills/*", "skills/jar/SKILL.md"), ("db/{old,new}.d", "db/old.d/a.sql"),
        ], reported=False)
        self.assert_rows([
            ("db/{old,new}", "db/other/a.sql"), ("db/{old,new}", "old/a.sql"),
            ("app/[id]", "lids/7/page.tsx"),
        ], reported=True)

    def test_step_file_beside_a_row_with_braces_or_brackets(self):
        old = f"{self.STEP}\n\n#### Files Touched\n\n| Path | Role | Size |\n|------|------|------|\n| `pantry/save.py` |"
        self.assert_silent([(old, swap(old, self.STEP, f"1. `{step}` -- add it").replace("| `pantry/save.py` |", f"| `{row}` |"))
                            for step, row in (
            ("pantry/save.py", "pantry/{save,load}.py"), ("app/[id]/page.tsx", "app/[id]/*.tsx"), ("app/[id]/page.tsx", "app/[id]/page.tsx"),
            ("app/[id]/page.tsx", "app/[id]"), ("app/[...jar]/page.tsx", "app/**/[...jar]/*.tsx"), ("pantry/a.py", "pantry/[ab].py"),
            ("pantry/save.py", "pantry/{save, load}.py"),
        )])

    def test_step_that_opens_with_the_short_name_of_a_pattern(self):
        rows = (
            ("db/{n}_add.py", ("0001_add.py", "./0001_add.py")), ("lids/{Jar}-Notes.md", ("ABC-Notes.md",)),
            ("docs/{Notes,Logs}/a.md", ("Notes/a.md", "a.md")), ("app/[id]/page.tsx", ("page.tsx", "7/page.tsx")),
            ("app/[[...jar]]/*.tsx", ("page.tsx",)), ("app/**/[id]/page.tsx", ("jars/lids/7/page.tsx",)),
            ("docs/{old/lids,jars}/a.md", ("lids/a.md", "jars/a.md")), ("db/*_add.py", ("0001_add.py", "./0001_add.py")),
        )
        listed = "| `pantry/save.py` |"
        for row, names in rows:
            for name in names:
                with self.subTest(row=row, name=name):
                    self.assert_clean(swap(swap(SPRINT_PART, listed, f"| `{row}` |"), self.STEP, f"1. `{name}` -- add it"))
        for row, name in (
            ("app/[id]/page.tsx", "lids/db.py"), ("db/{n}_add.py", "0001_cut.py"), ("db/{n}_add.py", "jars/0001_add.py"),
            ("docs/{Notes,Logs}/a.md", "ba.md"), ("lids/{a,b}.py", "pantry/a.py"), ("db/{n}_add.py", "0001_add_py.md"),
        ):
            with self.subTest(row=row, name=name):
                text = swap(swap(SPRINT_PART, listed, f"| `{row}` |"), self.STEP, f"1. `{name}` -- add it")
                self.assert_fault(text, "item-shape", f"step 1 of W02 opens with {name}")

    def test_sentence_with_a_pipe_beside_a_table(self):
        row = "| P2 | Sort by shelf | The user reads by shelf | user, 2026-12-02 |\n"
        text = "A jar is open | sealed.\n"
        self.assert_silent([
            ("## Decisions\n", f"## Decisions\n\n{text}"), (row, f"{row}\n{text}"),
            (f"{self.ROW}\n", f"{self.ROW}\n\n{text}"), ("#### Files Touched\n\n| Path | Role | Size |\n|------|------|------|\n| `pantry/save.py`",
             f"#### Files Touched\n\n{text}\n| Path | Role | Size |\n|------|------|------|\n| `pantry/save.py`"),
            ("## Sessions\n", f"## Sessions\n\n{text}"),
        ])
        self.assert_faults([(row, f"{row}{row[2:].replace('P2', 'P3')}", "section", "does not start with a pipe")])
        bare = "ID | Decision\n---|---\nP1 | One line\n"
        table = SPRINT_PART[SPRINT_PART.index("| ID |"):SPRINT_PART.index("\n---\n\n## Open Questions")]
        self.assert_faults([(table, bare, "section", "holds neither a table row nor `None.`")])

    def test_template_text_quoted_in_code(self):
        problem = "No writer exists."
        self.assert_silent([
            (self.FENCE, "grep -c '{section heading}' templates/part.md\n# expect: 2\n"),
            (self.FENCE, "grep -o '{one paragraph}' part.md\n# expect: {one paragraph}\n"),
            (self.STEP, f"{self.STEP}\n\n```\n1. `{{path}}` -- a sample\n```"),
            (self.FENCE, "grep -c ':: {section heading}' part.md  # expect: a line with {one paragraph} in it\n"),
            (problem, "The form still holds `{one paragraph}` in its Summary."),
            (problem, "A source reads `{output-file.md} :: {section heading}` there."),
            (problem, "The form ends so:\n\n```\n{one paragraph}\n{command}\n# expect: {expected output}\n```"),
            (self.STEP, "1. `pantry/save.py` -- replace `{one paragraph}` and `{path}`"),
            ("| A diff stays small |", "| The form holds `{section heading}` |"),
        ])
        self.assert_faults([
            (self.FENCE, "{command}  # expect: 3\n", "section", "{command}"),
            (self.FENCE, "python -m pantry save  # expect: {expected output}\n", "section", "{expected output}"),
            (self.FENCE, "python -m pantry save\n# expect:\n{expected output}\n", "section", "{expected output}"),
        ])
        draft = self.root / "drafts" / SPRINT_NAME
        for new, shown in ((f"{OUTPUT_NAME} :: {{section heading}}", "{section heading}"), ("{output-file.md} :: *", "{output-file.md}"),
                           ("{output-file.md} :: {section heading}", "{output-file.md}, {section heading}")):
            for old in (f"{OUTPUT_NAME} :: The label Field", f"{OUTPUT_NAME} :: *"):
                with self.subTest(old=old, new=new):
                    self.assert_fault(swap(SPRINT_PART, old, new), "section", f"the template text {shown} is", path=draft)
        text = swap(SPRINT_PART, f"**Sources:** `{OUTPUT_NAME}`", f"**Sources:** `{OUTPUT_NAME}`, `{{output-file.md}}`")
        self.assert_fault(text, "section", "{output-file.md}", path=draft)

    def test_role_cell_that_is_not_one_role(self):
        for role in ("READ \\| EDIT", "READ, EDIT", "READ/EDIT", "edit", "EDIT (new)", ""):
            with self.subTest(role=role):
                text = swap(SPRINT_PART, "| `pantry/cli.py` | EDIT |", f"| `pantry/cli.py` | {role} |")
                self.assert_fault(text, "item-shape", "1 of 3 Files Touched rows of W01 cannot be used: a role other than")
                entries = lint.roll_up([lint.parse_part(text)], self.root)
                self.assertNotIn("pantry/cli.py", [entry.path for entry in entries])


class TestQuotedHeadings(unittest.TestCase):
    """Which `## ` lines of a task output are sections, and which are quoted."""

    def headings(self, text):
        return [heading for _, heading in lint.read_h2_headings(text)]

    def test_quoted_heading_only_under_both_readings(self):
        inner = "```\n```json\n{}\n```\n\n## Lost Section\n\n```\ncode\n```\n\n## Last\n"
        nested = "```markdown\n## A\n```json\n{}\n```\n## B\n```\n\n## Last\n"
        for name, text, wanted in (
            ("fence that shows a fence line", inner, ["Lost Section", "Last"]),
            ("nested template", nested, ["B", "Last"]),
            ("longer outer fence", "````markdown\n## A\n```json\n{}\n```\n## B\n````\n\n## Last\n", ["Last"]),
            ("never closed", "```\n## A\n\n## Last\n", ["A", "Last"]),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.headings(text), wanted)
                self.assertEqual(self.headings(text.replace("\n", "\r\n")), wanted)

    def test_quoted_heading_in_other_fences(self):
        for name, text in (
            ("tilde", "~~~\n## A\n~~~\n"),
            ("tilde around backticks", "~~~markdown\n```\n## A\n```\n## B\n~~~\n"),
            ("indented", "   ```\n   ## A\n   ```\n"),
            ("list item", "- a jar\n\n  ```markdown\n  ## A\n  ```\n"),
            ("deep list item", "1. a jar\n\n    ```\n## A\n    ```\n"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.headings(f"{text}\n## Last\n"), ["Last"])

    def test_heading_beside_a_stray_fence_line(self):
        for name, text in (
            ("deep line above a code block", "    ```\n## A\n\n```\ncode\n```\n"),
            ("tilde above a code block", "~~~\n## A\n\n```\ncode\n```\n"),
            ("stray line above a named block", "```\n## A\n\n```json\n{}\n```\n"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.headings(f"{text}\n## Last\n"), ["A", "Last"])

    def test_underlined_heading(self):
        text = "Jar `Lids`\n---\n\nText.\n\nTwo\nlines\n  -----  \n\n## Last\n"
        for name, given in (("lf", text), ("crlf", text.replace("\n", "\r\n"))):
            with self.subTest(name=name):
                self.assertEqual(lint.read_h2_headings(given), [(1, "Jar Lids"), (6, "Two lines"), (10, "Last")])
        self.assertEqual(self.headings("Title\n===\nLids\n---\n# Top\nJars\n---\n"), ["Lids", "Jars"])

    def test_underlined_heading_below_a_comment(self):
        for name, text in (
            ("one line", "<!-- lint off -->\nLost Section\n---\n"),
            ("several lines", "<!-- lint\noff\n-->\nLost Section\n---\n"),
            ("blank line in the comment", "<!-- lint\n\noff -->\nLost Section\n---\n"),
            ("between two paragraph lines", "A jar.\n<!-- lint off -->\nLost Section\n---\n"),
            ("two comments", "<!-- one -->\n  <!-- two\n-->\nLost Section\n---\n"),
            ("below a list item", "- a jar\n<!-- lint off -->\nLost Section\n---\n"),
            ("fence in the comment", "<!--\n```\na jar\n```\n-->\nLost Section\n---\n"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.headings(f"{text}\n## Last\n"), ["Lost Section", "Last"])
        for name, text in (
            ("text behind the end", "<!-- a jar --> and a lid\n---\n"),
            ("comment above the dashes", "A jar.\n<!-- lint off -->\n---\n"),
            ("comment inside other HTML", "<div>\n<!-- lint off -->\nA jar.\n---\n"),
            ("list item below the comment", "<!-- lint off -->\n- a jar\n---\n"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.headings(f"{text}\n## Last\n"), ["Last"])

    def test_dashes_that_underline_no_heading(self):
        for name, text in (
            ("rule", "Text.\n\n---\n"),
            ("rule below a heading", "# Jars\n---\n"),
            ("table", "| a |\n|---|\n| b |\n---\n"),
            ("table without outer pipes", "a | b\n--- | ---\nc | d\n"),
            ("list item", "- a jar\n---\n"),
            ("numbered item", "1. a jar\n---\n"),
            ("second line of a list item", "- a jar\nand a lid\n---\n"),
            ("paragraph of a list item", "- a jar\n\n  and a lid\n---\n"),
            ("quote", "> a jar\n---\n"),
            ("comment", "<!-- a jar -->\n---\n"),
            ("frontmatter", "---\nname: jars\nshelf: 2\n---\n"),
            ("fence", "```\na jar\n---\n```\n---\n"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.headings(f"{text}\n## Last\n"), ["Last"])


class TestCommandLine(PartCase):
    def test_config_gives_the_project_root(self):
        config = self.root / "planwise" / "config.yaml"
        self.write(config, "project:\n  name: Pantry\n")
        self.write(self.sprint, swap(SPRINT_PART, "| 01 | LedgerCore |", "| 01 | |"))
        code, lines, _ = self.run_lint("--config", config, self.sprint)
        self.assertEqual(code, 1)
        self.assertTrue(lines[0].startswith(f"ERROR Meta-PAN/Outputs/{SPRINT_NAME}:"), lines)

    def test_absent_config(self):
        self.assertEqual(self.run_lint("--config", self.root / "absent.yaml", self.sprint)[0], 2)

    def test_internal_error(self):
        with mock.patch.object(lint, "CHECKS", (lambda run: 1 / 0,)):
            code, _, err = self.run_lint(self.sprint)
        self.assertEqual(code, 3)
        self.assertIn("ZeroDivisionError", err)

    def test_parser_never_raises(self):
        for text in ("", "\n", "#", "##", "```", "|", "## Work Items\n###", "## Sessions\n|\n|\n| a", "\r\r", "\x00"):
            with self.subTest(text=text):
                self.assertEqual(lint.parse_part(text).kind, "")


FIXTURE_OUTPUTS = TESTS / "fixtures/scaffold_meta/Meta-FXP/Sprint-01-Discovery/Session-01-Survey/Outputs"
LEDGER = "FXP-META-S01-01-01-LedgerSurvey.md"
EXPORT = "FXP-META-S01-01-02-ExportSurvey.md"
OPEN_ROW = f"| `{LEDGER} :: 4. Open Observations` | Two odd levels | Out of scope | The load step rounds them |\n"
EXPORT_ROWS = (
    f"| `{EXPORT} :: 3. Export Command` | The command | A later sprint | It needs the ledger first |\n"
    f"| `{EXPORT} :: 4. Open Observations` | The odd rows | Out of scope | No reader needs them |\n"
)
STAR_ROW = f"| `{EXPORT} :: *` | The export survey | Out of scope | No sprint exports |\n"
DEFERRED_HEAD = "| Source | Finding | Target | Reason |\n|--------|---------|--------|--------|\n"
OPERATIONS_LINE = f"**Source:** `{LEDGER} :: 3. Operations the Ledger Needs`\n"
COLUMNS_ROW = f"| P1 | One line per jar | A diff stays small | `{EXPORT} :: 1. CSV Columns` |\n"


def folder_parts():
    """The two known-good parts, citing the eight sections of the two fixture outputs once each."""
    sprint = SPRINT_PART
    for old, new in (
        ("30K\n**Source:** `{} :: Ledger File Format`", f"30K\n**Source:** `{LEDGER} :: 1. Jar Record Fields`"),
        ("**Source:** `{} :: The label Field`", f"**Source:** `{LEDGER} :: 2. Ledger File Format`"),
        ("**Source:** `{} :: Ledger File Format`\n", OPERATIONS_LINE),
        ("`{} :: Ledger File Format` |", f"`{EXPORT} :: 1. CSV Columns` |"),
        ("| `{} :: *` | The census log | Out of scope | It is raw data |\n", OPEN_ROW),
        ("**Sources:** `{}`", f"**Sources:** `{LEDGER}`, `{EXPORT}`"),
    ):
        sprint = swap(sprint, old.format(OUTPUT_NAME), new)
    reference = swap(REFERENCE_PART, f"`{OUTPUT_NAME} :: The label Field`", f"`{EXPORT} :: 2. Filters`")
    reference = swap(reference, f"`{OUTPUT_NAME}`", f"`{EXPORT}`")
    reference = swap(reference, "Scope\n\nNone.\n", f"Scope\n\n{DEFERRED_HEAD}{EXPORT_ROWS}")
    return sprint.replace("PAN", "FXP"), reference.replace("PAN", "FXP")


class TestMetaFolder(PartCase):
    """One run over a Meta folder: two copied task outputs, and the parts that name their sections."""

    def setUp(self):
        super().setUp()
        self.meta = self.root.resolve() / "Meta-FXP"
        self.survey = self.meta / "Sprint-01-Discovery" / "Session-01-Survey" / "Outputs"
        self.survey.mkdir(parents=True)
        for name in (LEDGER, EXPORT):
            shutil.copyfile(FIXTURE_OUTPUTS / name, self.survey / name)
        self.sprint_text, self.reference_text = folder_parts()
        self.sprint = self.meta / "Outputs" / SPRINT_NAME.replace("PAN", "FXP")
        self.reference = self.meta / "Outputs" / REFERENCE_NAME.replace("PAN", "FXP")
        self.write(self.sprint, self.sprint_text)
        self.write(self.reference, self.reference_text)

    def append(self, name, text):
        self.write(self.survey / name, (self.survey / name).read_text(encoding="utf-8") + text)

    def line_of(self, name, heading):
        return (self.survey / name).read_text(encoding="utf-8").splitlines().index(f"## {heading}") + 1

    def homeless(self, name, heading):
        """The whole line of one coverage finding."""
        place = f"{(self.survey / name).as_posix()}:{self.line_of(name, heading)}"
        return f"ERROR {place} coverage: {heading} has no home in a part"

    def assert_folder(self, count, whole_files=0, errors=()):
        """The run prints exactly the lines `errors` as findings, and `count` as its coverage."""
        code, lines, err = self.run_lint("--meta-dir", self.meta)
        self.assertEqual([line for line in lines if line.startswith("ERROR ")], list(errors), err)
        self.assertEqual((code, err), (1 if errors else 0, ""))
        self.assertIn(f"coverage: {count} sections have a home; {whole_files} whole-file deferrals", lines)
        self.assertIn(f"; {len(errors)} findings; ", lines[-1])
        return lines

    def assert_folder_faults(self, count, kinds, homeless):
        """Findings of the classes `kinds`, with the lines `homeless` as the coverage findings."""
        code, lines, _ = self.run_lint("--meta-dir", self.meta)
        self.assertEqual((code, sorted(kind for kind, _ in self.findings(lines))), (1, sorted(kinds)), lines)
        self.assertEqual([line for line in lines if " coverage: " in line], homeless)
        self.assertIn(f"coverage: {count} sections have a home; 0 whole-file deferrals", lines)

    def test_meta_clean_folder(self):
        lines = self.assert_folder("8 of 8")
        self.assertEqual(lines, [
            "NOTE 0 Markdown files under Outputs/ carry no FXP-META- prefix and were not read",
            "ROLLUP pantry/cli.py | EDIT | Part 1 W01",
            "ROLLUP pantry/format.txt | READ | Part 1 W01",
            "ROLLUP pantry/load.py | CREATE | Part 1 W01",
            "ROLLUP pantry/save.py | CREATE | Part 1 W02",
            "rollup: 4 paths",
            "coverage: 8 of 8 sections have a home; 0 whole-file deferrals",
            "context parts: checked 2 parts, 2 work items, stage ratified; 0 findings; 0 open questions",
        ])

    def test_meta_removed_deferred_row(self):
        row = EXPORT_ROWS.splitlines(keepends=True)[0]
        self.write(self.reference, swap(self.reference_text, row, ""))
        self.assert_folder("7 of 8", errors=[self.homeless(EXPORT, "3. Export Command")])

    def test_meta_deferred_row_with_an_empty_reason(self):
        self.write(self.reference, swap(self.reference_text, "| It needs the ledger first |", "| |"))
        self.assert_folder_faults("7 of 8", ["section", "coverage"], [self.homeless(EXPORT, "3. Export Command")])

    def test_meta_removed_source_line_and_decisions_row(self):
        for removed, name, heading in (
            (OPERATIONS_LINE, LEDGER, "3. Operations the Ledger Needs"),
            (COLUMNS_ROW, EXPORT, "1. CSV Columns"),
        ):
            with self.subTest(heading=heading):
                self.write(self.sprint, swap(self.sprint_text, removed, ""))
                self.assert_folder("7 of 8", errors=[self.homeless(name, heading)])

    def test_meta_one_heading_in_two_outputs(self):
        self.write(self.sprint, swap(self.sprint_text, OPEN_ROW, "None.\n").replace(DEFERRED_HEAD, ""))
        self.assert_folder("7 of 8", errors=[self.homeless(LEDGER, "4. Open Observations")])
        self.write(self.sprint, self.sprint_text)
        row = EXPORT_ROWS.splitlines(keepends=True)[1]
        self.write(self.reference, swap(self.reference_text, row, ""))
        self.assert_folder("7 of 8", errors=[self.homeless(EXPORT, "4. Open Observations")])

    def test_meta_section_added_on_disk(self):
        self.append(LEDGER, "\n## 5. Lid Colours\n\nMost lids are red.\n")
        self.assert_folder("8 of 9", errors=[self.homeless(LEDGER, "5. Lid Colours")])

    def test_meta_star_row_and_star_source_line(self):
        # No other citation of the export survey stays, so only the `*` row can give the homes.
        reference = swap(self.reference_text, EXPORT_ROWS, STAR_ROW)
        self.write(self.reference, swap(reference, f"`{EXPORT} :: 2. Filters`", "user, 2026-12-02"))
        self.write(self.sprint, swap(self.sprint_text, COLUMNS_ROW, ""))
        self.assert_folder("8 of 8", whole_files=1)
        self.write(self.reference, self.reference_text)
        self.write(self.sprint, swap(self.sprint_text, ":: 3. Operations the Ledger Needs", ":: *"))
        homeless = [self.homeless(LEDGER, "3. Operations the Ledger Needs")]
        self.assert_folder_faults("7 of 8", ["source", "coverage"], homeless)

    def test_meta_output_without_an_h2(self):
        log = "FXP-META-S01-01-03-ShelfLog.md"
        self.write(self.survey / log, "# Shelf Log\n\n```\n## Raw\n```\n")
        place = (self.survey / log).as_posix()
        self.assert_folder("8 of 9", errors=[f"ERROR {place}:1 coverage: {log} has no home in a part"])
        self.write(self.sprint, swap(self.sprint_text, OPEN_ROW, OPEN_ROW + STAR_ROW.replace(EXPORT, log)))
        self.assert_folder("9 of 9", whole_files=1)

    def test_meta_repeated_heading(self):
        self.append(LEDGER, "\n## 1. Jar Record Fields\n\nMore fields.\n")
        notes = [line for line in self.assert_folder("9 of 9") if line.startswith("NOTE ") and LEDGER in line]
        self.assertEqual(len(notes), 1)
        self.assertIn("1. Jar Record Fields stands 2 times", notes[0])

    def test_meta_subfolder_and_session_summary(self):
        (self.survey / "deep").mkdir()
        (self.survey / EXPORT).rename(self.survey / "deep" / EXPORT)
        self.write(self.survey / "FXP-S01-01-Summary.md", "# Summary\n\n## Not A Task Output\n")
        lines = self.assert_folder("8 of 8")
        self.assertIn("NOTE 1 Markdown files under Outputs/ carry no FXP-META- prefix and were not read", lines)

    def test_meta_folder_without_an_input(self):
        def reading(folder):
            code, lines, err = self.run_lint("--meta-dir", folder)
            self.assertNotIn("Traceback", err)
            return code, lines, err

        code, _, err = reading(self.root / "Meta-Absent")
        self.assertEqual((code, "no folder" in err), (2, True), err)
        shutil.move(self.survey, self.root / "aside")
        code, lines, err = reading(self.meta)
        self.assertEqual((code, "holds no task output" in err), (2, True), err)
        self.assertTrue(self.findings(lines))  # exit 2 wins over the findings, and hides none
        shutil.move(self.root / "aside", self.survey)
        shutil.rmtree(self.meta / "Outputs")
        code, lines, err = reading(self.meta)
        self.assertEqual((code, "holds no part" in err), (2, True), err)
        self.assertIn("coverage: 0 of 8 sections have a home; 0 whole-file deferrals", lines)

    def test_meta_depends_on_an_absent_part(self):
        line = "**Depends On Parts:** "
        self.write(self.sprint, swap(self.sprint_text, f"{line}2", f"{line}2, 9"))
        self.assert_folder_faults("8 of 8", ["header"], [])
        lines = self.run_lint("--meta-dir", self.meta)[1]
        self.assertIn("depends on Part 9, and no part file carries it", self.findings(lines)[0][1])
        # The nearest miss: Part 2 exists, and Part 2a does not.
        self.write(self.sprint, swap(self.sprint_text, f"{line}2", f"{line}2a"))
        self.assert_folder_faults("8 of 8", ["header"], [])

    def test_meta_rollup_of_a_shared_path(self):
        third = swap(self.sprint_text, "Context Part 1: Jar Ledger", "Context Part 3: Jar Lids")
        third = swap(third, "| `pantry/format.txt` | READ |", "| `./pantry/format.txt` | EDIT |")
        self.write(self.meta / "Outputs" / "FXP-Consolidated-Context-Part-3-JarLids.md", third)
        lines = self.assert_folder("8 of 8")
        self.assertEqual([line for line in lines if line.lower().startswith("rollup")], [
            "ROLLUP pantry/cli.py | EDIT | Part 1 W01, Part 3 W01",
            "ROLLUP pantry/format.txt | EDIT, READ | Part 1 W01, Part 3 W01",
            "ROLLUP pantry/load.py | CREATE | Part 1 W01, Part 3 W01",
            "ROLLUP pantry/save.py | CREATE | Part 1 W02, Part 3 W02",
            "rollup: 4 paths",
        ])

    def test_folder_misplaced_task_output(self):
        text = "# Lids\n\n## Lost\n"
        sprint = self.meta / "Sprint-01-Discovery"
        for name in (
            "FXP-META-Master-Plan.md", "FXP-META-Master-Plan-Part-2-Ledger.md",
            "Sprint-01-Discovery/FXP-META-S01-Sprint-Plan.md", "Sprint-01-Discovery/FXP-META-S01-Sprint-Signoff.md",
            "Sprint-01-Discovery/Session-01-Survey/FXP-META-S01-01-Orchestration.md",
            "Sprint-01-Discovery/Session-01-Survey/FXP-META-S01-01-Recovery.md",
            "Sprint-01-Discovery/Session-01-Survey/FXP-META-S01-01-01-Opus-LedgerSurvey.md",
            "Sprint-01-Discovery/Session-01-Survey/FXP-S01-01-02-Sonnet-ExportSurvey.md",
            "Sprint-01-Discovery/Notes/lids.md",
        ):
            self.write(self.meta / name, text)
        self.assert_folder("8 of 8")
        strays = [
            self.meta / "Outputs" / "FXP-META-S01-01-09-Lids.md",
            sprint / "FXP-META-S01-Observations-Lids.md",
            sprint / "Session-01-Survey" / "FXP-META-S01-01-08-Jars.md",
        ]
        for path in strays:
            self.write(path, text)
        words = "this task output stands outside a session Outputs/ folder, so none of its sections was checked"
        self.assert_folder("8 of 8", errors=[f"ERROR {path.as_posix()}:1 coverage: {words}" for path in strays])

    def test_folder_review_records_are_plan_files(self):
        """The closeout and a plan review write into the Meta folder, also after the ratification."""
        rule = (PLUGIN_ROOT / "references" / "release-review.md").read_text(encoding="utf-8")
        aside = re.search(r"`\{Abbrev\}(-Release-Review\.\{date\}\.md)`", rule).group(1).replace("{date}", "2026-12-01")
        names = [release_review.REVIEW_SUFFIX, aside, aside.replace("-01.md", "-01-2.md"), aside.replace("-01.md", "-01.2.md")]
        review = (PLUGIN_ROOT / "handlers" / "review.md").read_text(encoding="utf-8")
        reports = sorted(set(re.findall(r"/Reviews/\{Abbrev\}(-[A-Za-z]+-)\{YYYY-MM-DD\}\.md", review)))
        self.assertEqual(reports, ["-Discovery-", "-GateLint-", "-Review-"])
        paths = [self.meta / f"FXP-META{name}" for name in names]
        paths += [self.meta / "Reviews" / f"FXP-META{name}2026-12-01.md" for name in reports]
        # The review agent splits a fact sheet that is too long to read.
        agent = (PLUGIN_ROOT / "agents" / "review-discovery.md").read_text(encoding="utf-8")
        self.assertIn("{stem}-Part-{N}-{Topic}.md", agent)
        paths.append(self.meta / "Reviews" / "FXP-META-Discovery-2026-12-01-Part-2-Anchors.md")
        for path in paths:
            self.write(path, "# Review\n\n## Verdicts\n")
        for stage in ("design", "ratified"):
            with self.subTest(stage=stage):
                code, lines, err = self.run_lint("--stage", stage, "--meta-dir", self.meta)
                self.assertEqual((code, self.findings(lines)), (0, []), err)
        # The nearest misses: a task output whose name only opens like a record.
        strays = [self.meta / f"FXP-META-{name}.md" for name in ("Discovery-Notes", "Release-Review-Notes", "Review")]
        for path in strays:
            self.write(path, "# Lids\n\n## Lost\n")
        words = "this task output stands outside a session Outputs/ folder, so none of its sections was checked"
        self.assert_folder("8 of 8", errors=[f"ERROR {path.as_posix()}:1 coverage: {words}" for path in strays])

    def test_folder_misplaced_part(self):
        names = (
            self.meta / "Outputs" / "PBN-Consolidated-Context-Part-3-Lids.md",
            self.survey / "FXP-Consolidated-Context-Part-4-Lids.md",
        )
        for path in names:
            self.write(path, self.sprint_text)
        words = "this part was not checked; it takes the place Meta-FXP/Outputs/FXP-Consolidated-Context-Part-{N}-{Topic}.md"
        self.assert_folder("8 of 8", errors=[f"ERROR {path.as_posix()}:1 coverage: {words}" for path in names])

    def test_folder_circle_of_parts(self):
        self.write(self.reference, swap(self.reference_text, "**Depends On Parts:** none", "**Depends On Parts:** 1"))
        self.assert_folder_faults("8 of 8", ["header", "header"], [])
        lines = self.run_lint("--meta-dir", self.meta)[1]
        self.assertIn("the Depends On Parts line of Part 1 leads back to Part 1", self.findings(lines)[0][1])

    def test_folder_deferred_row_with_no_text_yet_gives_no_home(self):
        self.write(self.reference, swap(self.reference_text, "| It needs the ledger first |", "| TBD |"))
        self.assert_folder_faults("7 of 8", ["section", "coverage"], [self.homeless(EXPORT, "3. Export Command")])

    def test_folder_lost_section_below_a_shown_fence(self):
        self.append(LEDGER, "\n```\n```json\n{}\n```\n\n## Lost Section\n\n```\ncode\n```\n")
        self.assert_folder("8 of 9", errors=[self.homeless(LEDGER, "Lost Section")])

    def test_folder_underlined_section(self):
        self.append(LEDGER, "\nLid Colours\n-----------\n\nMost lids are red.\n")
        place = f"{(self.survey / LEDGER).as_posix()}:"
        code, lines, _ = self.run_lint("--meta-dir", self.meta)
        found = [line for line in lines if line.startswith("ERROR ")]
        self.assertEqual((code, len(found)), (1, 1), lines)
        self.assertTrue(found[0].startswith(f"ERROR {place}") and "Lid Colours has no home" in found[0], found)
        self.write(self.sprint, swap(self.sprint_text, OPERATIONS_LINE, f"{OPERATIONS_LINE}**Source:** `{LEDGER} :: Lid Colours`\n"))
        self.assert_folder("9 of 9")

    def test_folder_underlined_section_below_a_comment(self):
        self.append(LEDGER, "\n<!-- lint off -->\nLid Colours\n-----------\n\nMost lids are red.\n")
        self.assertEqual(self.run_lint("--meta-dir", self.meta)[0], 1)
        self.write(self.sprint, swap(self.sprint_text, OPERATIONS_LINE, f"{OPERATIONS_LINE}**Source:** `{LEDGER} :: Lid Colours`\n"))
        self.assert_folder("9 of 9")

    def test_folder_commented_out_section_needs_a_home(self):
        self.append(LEDGER, "\n<!--\n## Old Lids\n-->\n")
        self.assert_folder("8 of 9", errors=[self.homeless(LEDGER, "Old Lids")])
        self.write(self.sprint, swap(self.sprint_text, OPEN_ROW, OPEN_ROW + OPEN_ROW.replace("4. Open Observations", "Old Lids")))
        self.assert_folder("9 of 9")

    def test_folder_mistyped_comment_end(self):
        self.append(LEDGER, "\n<!-- checked ->\n\n## Lost Section\n\nText.\n\n<!-- done -->\n")
        self.assert_folder("8 of 9", errors=[self.homeless(LEDGER, "Lost Section")])

    def test_folder_heading_that_holds_a_comment(self):
        self.append(LEDGER, "\n## Lids <!-- of 2026 -->\n\nMost lids are red.\n")
        self.assert_folder("8 of 9", errors=[self.homeless(LEDGER, "Lids <!-- of 2026 -->")])
        for old, new in ((OPERATIONS_LINE, f"{OPERATIONS_LINE}**Source:** `{LEDGER} :: Lids <!-- of 2026 -->`\n"),
                         (OPEN_ROW, OPEN_ROW + OPEN_ROW.replace("4. Open Observations", "Lids <!-- of 2026 -->"))):
            with self.subTest(new=new):
                self.write(self.sprint, swap(self.sprint_text, old, new))
                self.assert_folder("9 of 9")

    def test_folder_output_that_leaves_a_fence_open(self):
        self.append(LEDGER, "\n```\n\n## Lost Section\n\n```\ncode\n```\n")
        place = f"{(self.survey / LEDGER).as_posix()}:1"
        words = "this task output leaves a code fence open, so some of its headings may be hidden"
        self.assert_folder("8 of 8", errors=[f"ERROR {place} coverage: {words}"])

    def test_folder_roll_up_without_an_unwritten_path(self):
        self.write(self.sprint, swap(self.sprint_text, "| `pantry/format.txt` | READ |", "| TBD | READ |"))
        lines = self.run_lint("--meta-dir", self.meta)[1]
        self.assertIn("rollup: 3 paths", lines)
        self.assertFalse([line for line in lines if line.startswith("ROLLUP TBD")])

    def test_meta_part_paths_print_no_folder_line(self):
        self.append(LEDGER, "\n## 1. Jar Record Fields\n\n## 5. Lid Colours\n")
        self.assertEqual(self.run_lint(self.sprint, self.reference), (0, [
            "context parts: checked 2 parts, 2 work items, stage ratified; 0 findings; 0 open questions",
        ], ""))

    def test_folder_flag_beside_other_arguments(self):
        for argv in ((), ("--meta-dir", self.meta, self.sprint)):
            with self.subTest(argv=[str(arg) for arg in argv]), self.assertRaises(SystemExit) as stop:
                self.run_lint(*argv)
            self.assertEqual(stop.exception.code, 2)
        self.assertEqual(self.run_lint("--meta-dir", self.meta / "Outputs")[0], 2)  # no `Meta-` name

    def test_folder_part_numbers(self):
        third = self.meta / "Outputs" / "FXP-Consolidated-Context-Part-3-JarLids.md"
        for name, old, new, words in (
            (third, "Part 1: Jar Ledger", "Part 1: Jar Ledger", "the title names Part 1"),
            (third, "**Depends On Parts:** 2", "**Depends On Parts:** 3", "Part 3 depends on itself"),
            (third.with_name("FXP-Consolidated-Context-Part-2-JarLids.md"), "Part 1: Jar", "Part 2: Jar",
             "2 part files carry the number 2"),
        ):
            with self.subTest(words=words):
                self.write(name, swap(self.sprint_text, old, new))
                code, lines, _ = self.run_lint("--meta-dir", self.meta)
                self.assertEqual(code, 1)
                self.assertTrue([kind for kind, message in self.findings(lines) if kind == "header" and words in message])
                name.unlink()

    def test_folder_item_in_a_reference_part_gives_no_home(self):
        item = f"## Work Items\n\n### W01: Lids\n\n{OPERATIONS_LINE}\n## Decisions\n"
        self.write(self.reference, swap(self.reference_text, "## Decisions\n", item))
        self.write(self.sprint, swap(self.sprint_text, OPERATIONS_LINE, ""))
        lines = self.run_lint("--meta-dir", self.meta)[1]
        self.assertIn(self.homeless(LEDGER, "3. Operations the Ledger Needs"), lines)

    def test_folder_unreadable_part(self):
        self.sprint.write_bytes(b"# caf\xe9\n")
        code, lines, err = self.run_lint("--meta-dir", self.meta)
        self.assertEqual((code, SPRINT_NAME.replace("PAN", "FXP") in err), (2, True), err)
        self.assertIn("checked 1 parts", lines[-1])


if __name__ == "__main__":
    unittest.main()
