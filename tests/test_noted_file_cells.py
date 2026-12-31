"""A note behind the path of a File cell is no part of the file's name.

`docs/a.md (edit, all * rows)` names `docs/a.md`. Its class, its resolution and its place in the session
surface are those of the bare path, whatever the note says.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
import lint_gate_checks_dispatch as dispatch
import token_saver_derived as tsd
import token_saver_scan as tss
import token_saver_writeback as tsw

PROSE = "not a path (prose or command output)"
NOTES = ["(edit)", "(create, output table)", "(edit, all * rows)", "(edit, why?)", "(edit, {id} rows)",
         "(reads Outputs/x.md)", "(rules) (output)", f"({'edit row ' * 45})", f"({'x' * 400})", f"({'ab/' * 134})"]
ids = [note[:24] for note in NOTES]


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "docs").mkdir()
    for name in ("here.md", "My Notes.md"):
        (tmp_path / "docs" / name).write_text("x\n", encoding="utf-8")
    session = tmp_path / "planwise" / "Plans" / "P" / "Sprint-01-A" / "Session-01-B"
    session.mkdir(parents=True)
    return tmp_path, session.parent.parent, session / "QZX-S01-01-01-Opus-A.md"


@pytest.mark.parametrize("note", NOTES, ids=ids)
@pytest.mark.parametrize("bare", ["docs/new.md", "new.md", "docs/new", "docs/", "docs/*.md", "docs/{id}.md",
                                  "docs/My Plan.md", "docs/a - b.md", "Outputs/new.md", "n/a", "TBD"])
def test_a_note_leaves_the_reason_of_the_bare_path(tmp_path, bare, note):
    reason = tss.unresolved_reason(bare, tmp_path)
    for cell in (f"{bare} {note}", f"`{bare}` {note}"):
        assert tss.unresolved_reason(cell, tmp_path) == reason


@pytest.mark.parametrize("cell", ["the full suite summary output", "ruff output lines (all)",
                                  "`CURRENT_LEDGER` (Session Start)", "Makefile (edit)", "node build.js (output)",
                                  "npm run build/all.js (its output, 3 lines)", "tools/run --out=x.txt (its output)",
                                  "tools/run.sh all (its output)", ".venv/bin/python tools/x.py (output)",
                                  "docs/new.md and docs/b.md (output)", "`docs/x.md`, `docs/y.md` (Task 2's output)",
                                  "/context (output)", "/planwise (the skill)", "https://example.org/z (page)"])
def test_text_with_no_path_in_front_of_its_note_stays_prose(tmp_path, cell):
    assert tss.unresolved_reason(cell, tmp_path) == PROSE


def test_several_words_that_are_no_single_path_keep_their_note(tmp_path):
    assert tss.unresolved_reason("node build.js (all * targets)", tmp_path) == "pattern"
    assert tss.unresolved_reason("docs/x.md and docs/y.md (the {id} rows)", tmp_path) == "placeholder"


@pytest.mark.parametrize("note", NOTES, ids=ids)
def test_an_absent_file_with_a_note_keeps_its_surface_row(tree, note):
    root, plan, task = tree
    assert tsd._surface_key(f"docs/new.md {note}", task, {}, plan, root) == f"docs/new.md {note}"


@pytest.mark.parametrize("note", NOTES, ids=ids)
@pytest.mark.parametrize("name", ["docs/here.md", "docs/My Notes.md"])
def test_a_file_with_a_note_is_found_and_never_missing(tree, name, note):
    root, plan, task = tree
    cell = f"`{name}` {note}"
    assert tss.resolve_noted_path(cell, task, plan, root) == root / name
    assert tsd._surface_key(cell, task, {}, plan, root) == name
    assert dispatch._file_state(cell, task, plan, root) is True
    # The note may narrow the read, so the write-back keeps the author's figure.
    assert tsw.price_row(cell, task, plan, root, None) == {"priced": False, "reason": tsw._QUALIFIED_ROW}
    task.write_text("**Agent:** Opus\n\n## Required Context\n\n| Priority | File | KiB | ~Tokens |\n"
                    f"|---|---|---|---|\n| 1 | {cell} | 1.0 | ~1.0K |\n", encoding="utf-8")
    scan = tss.scan_plan(plan, {"context": {"token_saver": True}}, root)
    assert scan["unresolved"] == [] and [f["path"] for f in scan["tasks"][0]["files"]] == [str(root / name)]


def test_a_name_that_ends_in_brackets_wins_over_the_name_without_them(tree):
    root, plan, task = tree
    (root / "docs" / "here.md (old)").write_text("x\n", encoding="utf-8")
    assert tss.resolve_noted_path("docs/here.md (old)", task, plan, root) == root / "docs" / "here.md (old)"


@pytest.mark.parametrize("cell", ["docs/", "docs/ (3 files, output)", "gone/", "gone\\ (3 files)", "docs", "docs (all)",
                                  "planwise/Plans", "planwise/Plans (3 files)", "Session-01-B (this folder)",
                                  "{project_root}/planwise/Plans (3 files)", "Outputs/ of the session"])
def test_the_lint_says_nothing_about_a_folder(tree, cell):
    root, plan, task = tree
    assert dispatch._file_state(cell, task, plan, root) is None


@pytest.mark.parametrize("note", ["", " (edit)"])
def test_a_folder_name_that_starts_with_a_bracket_hides_no_file(tree, note):
    root, plan, task = tree
    (root / "app" / "(shop)").mkdir(parents=True)
    (root / "app" / "(shop)" / "page.md").write_text("x\n", encoding="utf-8")
    assert dispatch._file_state(f"app/(shop)/page.md{note}", task, plan, root) is True
    assert dispatch._file_state(f"app/(shop)/gone.md{note}", task, plan, root) is False


@pytest.mark.parametrize("target, reason", [("docs/{id}.md", "placeholder"), ("docs/*.md", "pattern"),
                                            ("../Outputs/x.md", "plan output (not yet created)")])
def test_the_target_of_a_link_is_no_note(tmp_path, target, reason):
    assert tss.unresolved_reason(f"[x.md]({target})", tmp_path) == reason
    assert tss.path_spellings(f"[x.md]({target}) (edit)") == [f"[x.md]({target}) (edit)", f"[x.md]({target})"]


@pytest.mark.parametrize("cell, bare", [("app/[slug](all routes)", "app/[slug]"), ("[slug] (all routes)", "[slug]")])
def test_a_folder_name_in_square_brackets_loses_its_note(cell, bare):
    assert tss.path_spellings(cell) == [cell, bare]
