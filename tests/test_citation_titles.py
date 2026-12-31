"""Tests for citation_titles.py: whether a file holds the section that a citation names.

Most cases build a small tree in ``tmp_path`` and read the verdicts of
``check_section_citations.check_tree``, because that is where the readers of this
script meet the forms of a citation. No test reads the rules of the project around it.

Run with:  python -m pytest -q tests/test_citation_titles.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import check_section_citations as csc
import citation_titles

LIMITS = "## Read Limits (tokens)\n\n## Limits (tokens)\n"
F3 = "`" * 3
F4 = "`" * 4


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _verdicts(tmp_path, heads, line, target="references/x.md", **kwargs):
    root = tmp_path / "root"
    _write(root, target, heads)
    _write(root, "references/src.md", line + "\n")
    return [(f.verdict, f.target) for f in csc.check_tree(root, **kwargs) if f.file == "references/src.md"]


def _verdict(tmp_path, heads, line, target="references/x.md"):
    ((verdict, _where),) = _verdicts(tmp_path, heads, line, target)
    return verdict


# ---------------------------------------------------------------- a title that ends before a bracket


@pytest.mark.parametrize("line", [
    "see x.md § Read Limits",
    "see x.md § Read Limits here",
    "see `x.md § Read Limits` for the cap",
    "see `x.md` § Limits",
    "see `x.md` § Limits.",
    "see `x.md` § Limits, which holds",
    "see `x.md` § LIMITS of the reader",
    "see [x.md § Limits](x.md)",
    "see `x.md § Limits` (the second table)",
    "see **the file x.md § Limits** (the second table)",
    "(see x.md § Limits)",
    "| x.md § Limits | (tokens) |",
    "see `x.md` § Limits (tokens)",
])
def test_a_title_resolves_to_the_heading_that_goes_on_with_a_bracket(tmp_path, line):
    assert _verdict(tmp_path, LIMITS, line) == "ok"


@pytest.mark.parametrize("line", [
    "see `x.md` § Limit",
    "see `x.md` § Limitss",
    "see `x.md` § Limits-based reading",
    "see `x.md` § Limits.md",
    "see `x.md` § Limits (lines)",
    "see `x.md` § `Limits` (lines)",
    "see `x.md` § Limits(lines)",
    "see `x.md` § Limits [lines]",
    "see `x.md` § Read",
    "see `x.md` § Read Rules here",
    "see `x.md` § The Limits",
    "see `x.md` § Tokens",
])
def test_another_title_stays_dangling(tmp_path, line):
    assert _verdict(tmp_path, LIMITS, line) == "dangling"


@pytest.mark.parametrize("heads, line, verdict", [
    ("## (Draft) Limits\n", "x.md § Limits", "dangling"),
    ("## (Draft) Limits\n", "x.md § Draft", "dangling"),
    ("## [Limits](y.md)\n", "x.md § Other words", "dangling"),
    ("## `run(plan)` returns\n", "x.md § Run the tests", "dangling"),
    ("## Limits [tokens] (old)\n", "x.md § Limits here", "ok"),
    ("## 3. Limits (tokens)\n", "x.md § Limits here", "ok"),
    ("## 3. Limits (tokens)\n", "x.md §3", "ok"),
    ("## 3. Limits (tokens)\n", "x.md §4", "dangling"),
    ("## Limits: (tokens)\n", "x.md § Limits", "ok"),
    ("## Commas, colons (tokens)\n", "x.md § Commas, colons here", "ok"),
    ("## Commas, colons (tokens)\n", "x.md § Commas, dots here", "dangling"),
    ("## C (language)\n", "x.md § C++ rules", "dangling"),
    ("## Limits (tokens)\r\n", "x.md § Limits here", "ok"),
])
def test_forms_of_the_heading(tmp_path, heads, line, verdict):
    assert _verdict(tmp_path, heads, line) == verdict


def test_two_headings_that_share_the_words_before_the_bracket(tmp_path):
    heads = "## Limits (tokens)\n\n## Limits (bytes)\n"
    line = "x.md § Limits (bytes), x.md § Limits here, x.md § Limits (lines)"
    assert [verdict for verdict, _where in _verdicts(tmp_path, heads, line)] == ["ok", "ok", "dangling"]


def test_a_whole_title_wins_over_a_title_before_a_bracket(tmp_path):
    # The citation stands apart, so the file named earlier and the scanned file are both tried.
    line = "`x.md` holds the caps, and § Limits says why.\n\n## Limits"
    ((verdict, where),) = _verdicts(tmp_path, LIMITS, line)
    assert (verdict, where) == ("ok", "references/src.md")


def test_a_part_that_holds_the_title_before_a_bracket_is_a_redirect(tmp_path):
    root = tmp_path / "root"
    _write(root, "references/x-Part-2-Caps.md", LIMITS)
    assert _verdicts(tmp_path, "## Other\n", "x.md § Limits here") == [("redirected", "references/x-Part-2-Caps.md")]
    assert _verdicts(tmp_path, "## Other\n", "x.md § Limit here") == [("dangling", "references/x.md")]


# ---------------------------------------------------------------- a heading in a template fence

SPAWN = f"# T\n\n{F3}markdown\n## Spawn Prompt\n\n## 4. Steps\n{F3}\n"


def test_a_fenced_heading_of_a_template_counts(tmp_path):
    line = "see `templates/t.md` § Spawn Prompt, and `templates/t.md` §4"
    assert [v for v, _w in _verdicts(tmp_path, SPAWN, line, "templates/t.md")] == ["ok", "ok"]
    assert [v for v, _w in _verdicts(tmp_path, SPAWN, line.replace("4", "5"), "templates/t.md")] == ["ok", "dangling"]


def test_the_same_fenced_heading_outside_templates_stays_dangling(tmp_path):
    line = "see `references/t.md` § Spawn Prompt, and `references/t.md` §4"
    assert [v for v, _w in _verdicts(tmp_path, SPAWN, line, "references/t.md")] == ["dangling", "dangling"]


def test_a_templates_folder_below_a_skill_counts_and_one_above_the_root_does_not(tmp_path):
    line = "see `t.md` § Spawn Prompt"
    assert _verdict(tmp_path / "a", SPAWN, line, "skills/s/templates/t.md") == "ok"
    assert _verdict(tmp_path / "templates", SPAWN, line, "references/t.md") == "dangling"
    # A file with the name `templates.md` is in no such folder.
    assert _verdict(tmp_path / "b", SPAWN, "see `templates.md` § Spawn Prompt", "references/templates.md") == "dangling"


def test_an_extra_root_that_is_a_templates_folder(tmp_path):
    folder = tmp_path / "templates"
    file = _write(folder, "t.md", SPAWN)
    for extra in (folder, file):
        assert _verdicts(tmp_path, "## X\n", "see `t.md` § Spawn Prompt", extra_roots=[extra])[0][0] == "ok"


def test_the_fenced_lines_of_a_template_are_not_scanned(tmp_path):
    root = tmp_path / "root"
    _write(root, "templates/t.md", f"{F3}markdown\n## Spawn Prompt\nsee `x.md` § Nothing\n{F3}\nsee § Spawn Prompt\n")
    (found,) = csc.check_tree(root)
    assert (found.line, found.verdict) == (5, "ok")


@pytest.mark.parametrize("text, titles", [
    (f"{F3}\n## A\n{F3}\n## B\n", ["A", "B"]),
    ("~~~markdown\n## A\n~~~\n## B\n", ["A", "B"]),
    (f"{F4}markdown\n## A\n{F3}bash\n# not a title\n{F3}\n## B\n{F4}\n## C\n", ["A", "B", "C"]),
    (f"{F3}markdown\n## A\n{F3}bash\n# not a title\n{F3}\n## B\n{F3}\n## C\n", ["A", "B", "C"]),
    (f"~~~md\n## A\n{F3}python\n# not a title\n{F3}\n## B\n~~~\n## C\n", ["A", "B", "C"]),
    (f"{F3}bash\n# not a title\n{F3}\n## B\n", ["B"]),
    ("~~~yaml\n# not a title\n~~~\n## B\n", ["B"]),
    (f"{F4}markdown\n{F3}\n## A\n{F4}\n{F3}sh\n# not a title\n{F3}\n", ["A"]),
    (f"{F3}markdown\n## A\n", ["A"]),
    (f"{F3}Markdown title=x\r\n## A\r\n{F3}\r\n## B\r\n", ["A", "B"]),
    (f"> {F3}markdown\n> ## Quoted\n> {F3}\n## B\n", ["B"]),
    ("", []),
])
def test_the_headings_of_a_template(text, titles):
    heads = citation_titles.template_headings(text)
    assert [h.title for h in heads] == titles
    lines = text.replace("\r\n", "\n").split("\n")
    assert [lines[h.line - 1] for h in heads] == [h.raw for h in heads]


# ---------------------------------------------------------------- the rules of the project


def _project(tmp_path) -> tuple[Path, Path]:
    root, project = tmp_path / "root", tmp_path / "project"
    _write(root, "references/both.md", "## 1. Plugin\n")
    _write(root, "references/src.md", "see `own.md` § Limits, `both.md` §1 and `both.md` §2\n")
    _write(project, ".claude/rules/own.md", LIMITS + "\nsee § Nothing and `both.md` §9\n")
    _write(project, ".claude/rules/planwise/both.md", "## 2. Copy\n")
    return root, project


def test_a_project_rule_is_indexed_and_not_scanned(tmp_path):
    root, project = _project(tmp_path)
    before = csc.check_tree(root)
    assert [(f.verdict, f.target) for f in before] == [
        ("unresolved-target", "own.md"), ("ok", "references/both.md"), ("dangling", "references/both.md")]
    for given in (project, str(project), f"{project.as_posix()}/"):
        got = csc.check_tree(root, project_root=given)
        # The rules folder is a root, and the plugin file still wins for a name that stands in both.
        assert [(f.file, f.verdict, f.target) for f in got] == [
            ("references/src.md", "ok", "rules/own.md"),
            ("references/src.md", "ok", "references/both.md"),
            ("references/src.md", "dangling", "references/both.md"),
        ]
        assert csc.check_tree(root, project_root=given, scan_roots=[root]) == got


def test_a_path_into_the_project_rules_reads_that_file(tmp_path):
    root, project = _project(tmp_path)
    _write(root, "references/src.md", "see `.claude/rules/planwise/both.md` §2 and `.claude/rules/planwise/both.md` §1\n")
    got = csc.check_tree(root, project_root=project)
    assert [(f.verdict, f.target) for f in got] == [("ok", "rules/planwise/both.md"), ("dangling", "rules/planwise/both.md")]


def test_a_missing_section_of_a_project_rule_stays_dangling(tmp_path):
    root, project = _project(tmp_path)
    _write(root, "references/src.md", "see `own.md` § Limit\n")
    assert [(f.verdict, f.target) for f in csc.check_tree(root, project_root=project)] == [("dangling", "rules/own.md")]


def test_a_project_without_rules_changes_nothing(tmp_path):
    root, _with_rules = _project(tmp_path)
    before = csc.check_tree(root)
    bare = tmp_path / "bare"
    _write(bare, ".claude/settings.json", "{}")
    _write(tmp_path / "odd", ".claude/rules", "a file")
    for given in (None, "", bare, tmp_path / "absent", tmp_path / "odd"):
        assert csc.check_tree(root, project_root=given) == before


def test_a_rules_folder_that_the_caller_gives_is_scanned_as_before(tmp_path):
    root, project = _project(tmp_path)
    rules = project / ".claude" / "rules"
    given = csc.check_tree(root, extra_roots=[rules], scan_roots=[rules])
    assert {f.file for f in given} == {"rules/own.md"}
    assert csc.check_tree(root, extra_roots=[rules], scan_roots=[rules], project_root=project) == given
    assert csc.check_tree(root, project_root=project, exclude=[rules]) == csc.check_tree(root)


def test_a_rules_folder_is_no_scan_root_without_an_extra_root(tmp_path):
    root, project = _project(tmp_path)
    with pytest.raises(csc.CitationCheckError, match="scan root is not"):
        csc.check_tree(root, project_root=project, scan_roots=[project / ".claude" / "rules"])
