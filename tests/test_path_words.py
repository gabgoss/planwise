"""Tests for path_words.py: the file paths that a plan text names in its code spans.

The cases of the reader come first. The last class lints a rendered plan, so a dot name in a
Write-Set row is compared with the Output line of its task.

Run with:  python -m pytest -q tests/test_path_words.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(TESTS))

import lint_execution_input as core
import lint_execution_input_plan as plan_rules
import lint_gate_checks_layers as layers
import path_words
import test_lint_gate_checks_layers as rendered


def test_the_plan_rules_offer_the_reader_under_its_old_name():
    assert plan_rules._paths is path_words.paths


@pytest.mark.parametrize("name", [
    ".gitignore", ".gitkeep", ".env", ".dockerignore", ".python-version", ".env.local", ".mcp.json",
    ".eslintrc.json", ".pre-commit-config.yaml", "docs/.gitkeep", "./.gitignore", ".\\.gitignore", "docs\\.gitkeep",
])
@pytest.mark.parametrize("first_word", [False, True])
def test_a_dot_name_is_a_path(name, first_word):
    assert path_words.paths(f"edit `{name}` and `Makefile`", first_word=first_word) == [name]


@pytest.mark.parametrize("token", [
    ".", "..", "...", "....", ".md", ".py", ".MD", ".yml", ".tsx", ".d.ts", ".test.py", "docs\\.md",
    ".5", ".format()", ".get(key)", ".name=x", ".gitignore:3", ".gitignore#top", "\\.gitignore", "\\.md",
])
@pytest.mark.parametrize("first_word", [False, True])
def test_dots_a_known_ending_and_code_are_no_path(token, first_word):
    assert path_words.paths(f"each `{token}` file", first_word=first_word) == []


@pytest.mark.parametrize("token", ["*.gitignore", "{x}.gitignore", "<.gitignore>"])
def test_a_wildcard_or_placeholder_is_no_path(token):
    assert path_words.paths(f"`{token}`") == []


def test_a_name_that_starts_with_no_dot_reads_as_before():
    text = "`notes.md`, `src/app`, `README`, `a.b:3`, `src/x.py,` and `src/pages/.md`"
    assert path_words.paths(text) == ["notes.md", "src/app", "src/x.py", "src/pages/.md"]


def test_text_behind_a_dot_name():
    assert path_words.paths("`.gitignore` (append the two lines)", first_word=True) == [".gitignore"]
    assert path_words.paths("`.gitignore append the two lines`", first_word=True) == [".gitignore"]
    # Without `first_word` a span that holds a space names no path, as for each other name.
    assert path_words.paths("`.gitignore append the two lines`") == []
    assert path_words.paths("`.gitignore`, `.gitkeep`; `.md`.") == [".gitignore", ".gitkeep"]


def test_each_ending_of_the_layer_checks_is_a_known_ending():
    words = layers._SUFFIX_ONLY_RE.pattern.removeprefix(r"(?:\.(?:").removesuffix("))+").split("|")
    endings = {form for word in words for form in (word.replace("a?", "a"), word.replace("a?", ""))}
    assert {"md", "yaml", "yml", "html"} <= endings
    assert all(layers._SUFFIX_ONLY_RE.fullmatch(f".{ending}") for ending in endings)
    assert endings <= path_words.KNOWN_ENDINGS


def test_the_write_set_reader_takes_a_dot_name_with_a_note_behind_it():
    lines = [
        "## Write-Set", "", "| File | Task |", "|---|---|",
        "| `.gitignore` (append `dist`) | QZX-S01-01-01 |", "| `.md` | QZX-S01-01-01 |", "| `...` | QZX-S01-01-02 |",
    ]
    rows = plan_rules._write_set(core.Doc(Path("Sprint-Plan.md"), lines))
    assert [(path, tasks) for _index, path, tasks in rows] == [(".gitignore", ["QZX-S01-01-01"])]


class TestADotNameInTheWriteSet(rendered._RenderedPlan):
    OUTPUT = "**Output:** `src/orchard/index.py`, and `.gitignore`\n"

    def test_good_the_write_set_row_and_the_output_line_name_it(self):
        edits = (
            (rendered.SPRINT_ONE_PLAN, rendered.INDEX_WRITE_ROW, rendered._hook_row(".gitignore")),
            (rendered.TASK_ONE_TWO, rendered.INDEX_OUTPUT, self.OUTPUT),
        )
        findings = [f for f in self.lint(59, *edits) if "Write-Set" in f["message"]]
        self.assertEqual(findings, [])

    def test_bad_only_the_output_line_names_it(self):
        findings = self.lint(59, (rendered.TASK_ONE_TWO, rendered.INDEX_OUTPUT, self.OUTPUT))
        self.assertIn("'.gitignore'", "".join(f["message"] for f in findings if "no " in f["message"]))

    def test_bad_only_the_write_set_row_names_it(self):
        edit = (rendered.SPRINT_ONE_PLAN, rendered.INDEX_WRITE_ROW, rendered._hook_row(".gitignore"))
        findings = self.lint(59, edit)
        self.assertEqual([(f["severity"], f["file"]) for f in findings], [("ERROR", rendered.TASK_ONE_TWO)])
        self.assertIn("'.gitignore'", findings[0]["message"])
