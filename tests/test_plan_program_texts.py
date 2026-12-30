"""Tests for scripts/plan_program_texts.py: the lines that a source can print, and the program of a command that prints a searched text.

The tables of whole plans, the ones with programs included, stand in test_plan_producer_rules.py.
"""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_program_texts as texts
import test_plan_fields as base
from test_plan_fields import _one, _write
from test_plan_producer_rules import TOOL, _checked

sample = base.sample


@pytest.mark.parametrize("text", ["keys_missing", "keys_missing: 0"])
def test_a_line_that_the_program_never_prints_is_refused(sample, text):
    _write(sample.root, TOOL)
    (sample.root / TOOL).write_text("print('keys_lost: 0')\n", encoding="utf-8")
    _one(_checked(sample, f"python {TOOL}", f'has "{text}"')[1], f'the check searches "{text}"')
    _one(_checked(sample, f"python {TOOL} | grep -c '{text}'", "= 1")[1], f'the check searches "{text}"')


@pytest.mark.parametrize(("source", "ok"), [("print('keys_missing: 0')\n", True), ("from words import LINE\nprint(LINE)\n", True), ("print('keys')\n", False)])
def test_a_program_of_the_repository_counts_when_its_source_holds_the_text(sample, source, ok):
    _write(sample.root, TOOL)
    (sample.root / TOOL).write_text(source, encoding="utf-8")
    (sample.root / "tools" / "words.py").write_text("LINE = 'keys_missing: 0'\n", encoding="utf-8")
    check, errors = _checked(sample, f"python {TOOL}", 'has "keys_missing"')
    assert (errors == []) is ok and check.get("literal_from") == ([f"tool: {TOOL}"] if ok else None)
    assert (_checked(sample, f"python {TOOL}", 'has "keys_missing"', literal_from=[f"tool: {TOOL}"])[1] == []) is ok


def test_a_program_from_outside_the_repository_is_taken_at_its_name(sample):
    assert _checked(sample, "python -m pytest tests/test_parse.py", 'has "1 passed"')[0]["literal_from"] == ["tool: pytest"]
    assert _checked(sample, "git log --oneline | grep -c rows", ">= 1")[0]["literal_from"] == ["tool: git"]


@pytest.mark.parametrize(("name", "source", "left"), [
    ("a.sh", "a -- b # c", "a -- b "), ("a.sh", "a 'b # c' \\# d#e ${#f} $#", None), ("a.sh", "echo \"$(b \"c # d\")\" # e", "echo \"$(b \"c # d\")\" "),
    ("a.sh", "cat <<'EOF'\nit's # a\nEOF\nls # b", "cat <<'EOF'\nit's # a\nEOF\nls "), ("a", "#!/usr/bin/env bash\nls // b # c", "\nls // b "),
    ("a.js", "a('//b') // c", "a('//b') "), ("a.js", "a = b.replace(/\"/g, ''); c('http://d e')", None), ("a.ts", "a /* b\nc */ d", "a  d"), ("a.js", "this.#a = `//b\n// c`", None),
    ("a", "#!/usr/bin/env node\na # b // c", "\na # b "), ("a.sql", "SELECT 'a -- b' -- c", "SELECT 'a -- b' "), ("a.sql", "a /* b */ c # d", "a  c # d"),
    ("a.lua", "a('--b') --[[ c\nd ]] e --f", "a('--b')  e "), ("a.lua", "a = [[ -- b ]] # c // d", None), ("a.ps1", "a \"b # c\" <# d\ne #> f # g", "a \"b # c\"  f "),
    ("a.rb", "# a\nb # c // d -- e", "\nb # c // d -- e"), ("a.go", "/* a\n b */\nc /* d */", "\nc /* d */"), ("a", "// a\n-- b\nc", "\n\nc")])
def test_each_language_has_its_own_signs_of_a_comment(name, source, left):
    assert texts._uncommented(source, texts._language(name, source)) == (source if left is None else left)


@pytest.mark.parametrize(("pattern", "line", "ok"), [
    ("^rows: [0-9]+$", "rows: \0", True), ("^rows: [0-9]+ of", "rows: \0", True), ("^rows: x$", "rows: \0 of 9", False), ("^rows: x of 9$", "rows: \0 of 9", True),
    ("^(?:rows|cols): .{3}$", "cols: \0", True), ("^(?:rows|cols): .{3}$", "colt: \0", False), (r"\brows\b", "\0rows\0", True), (r"\brows\b", "brows 3", False),
    (r"(?<!\w)rows(?!\w)", "xrows 3", False), (r"(?<!\w)rows(?!\w)", "x rows \0", True), ("^a*b$", "aaab\0", True), ("^a{2}b$", "aaab\0", False), ("^[^:]+: x", "\0: x", True),
    (r"^\d+ rows$", "\0 rows", True), (r"^\D+ rows$", "3 rows\0", False), ("(?:a|b)*c$", "abab\0", True), ("^$", "\0", True), ("^$", "a\0", False), (r"(a)\1", "aa\0", True)])
def test_a_hole_of_a_printed_line_can_hold_each_value(pattern, line, ok):
    assert texts._fits(texts.re.compile(pattern), line) is ok


def test_a_program_that_stands_in_a_list_prints_the_text(sample):
    _write(sample.root, TOOL)
    (sample.root / TOOL).write_text("print('rows read')\n", encoding="utf-8")
    sample.spec["facts"].append({"id": "listed", "kind": "set", "value": [TOOL, "--all"], "from": "assumption"})
    for more in ({}, {"literal_from": ["tool: rows"]}):
        typed, listed = (_checked(sample, f"python {words} | grep -c 'rows read'", "= 1", passes_on="rows read", **more) for words in (f"{TOOL} --all", "{fact:listed}"))
        assert typed[0]["literal_from"] == listed[0]["literal_from"] == more.get("literal_from", [f"tool: {TOOL}"])
        assert typed[1] == listed[1] == []
    (sample.root / TOOL).write_text("print('no cell')\n", encoding="utf-8")
    _one(_checked(sample, "python {fact:listed} | grep -c 'rows read'", "= 1", passes_on="rows read", literal_from=["tool: rows"])[1], "whose source does not hold it")
