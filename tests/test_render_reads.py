"""Tests for scripts/render_reads.py: the reading list that the renderer writes from the typed fields of a task."""

import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import render_reads as rr
import scaffold_plan as sp
from plan_part_rules import PLUGIN
from plan_price_rules import _task_file
from read_limits import estimate_tokens
from render_rows import Rec
from test_plan_fields import Sample, _git, _press, _write
from test_render_rows import (
    INDEX,
    PARSE,
    REPORT,
    make_meta,
    pairs_of,
    render_2,
    table_under,
)
from test_scaffold_plan import TEMPLATES

HEAD = "| Priority | File |"
GUIDE, NOTES = "docs/orchard-guide.md", "docs/index-notes.md"


@pytest.fixture
def sample(tmp_path):
    sample = Sample(tmp_path)
    sample.hold_parts()
    return sample


def rows_of(text):
    """{the File cell: (priority, KiB, tokens, role, purpose)} without the row of the task file itself."""
    return {row[1]: (row[0], *row[2:]) for row in table_under(text, HEAD)[1:] if not row[1].startswith("`QZX-")}


def reads_of(sample, file=PARSE, **more):
    return rows_of(render_2(sample, **more)[1][file])


def cell_of(rows, path):
    found = [cell for cell in rows if cell.startswith(f"`{path}`")]
    assert len(found) == 1, list(rows)
    return found[0]


def add_read(sample, path, **more):
    sample.task["steps"][0]["reads"].append({"path": path, "for": "The rows", **more})


def check_of(sample):
    return sample.task["criteria"][0]["checks"][0]


# ---- one row for each source

def test_a_file_that_only_expect_from_names_has_a_row(sample):
    _write(sample.root, "src/orchard/limits.py")
    sample.task["steps"][1]["text"] = "Compare the rows with the limits."
    check_of(sample)["expect_from"] = "src/orchard/limits.py"
    rows = reads_of(sample)
    assert rows["`src/orchard/limits.py`"] == ("1", "0.0", "~0.0K", "READ", "check C1.1: the expected value")


def test_a_read_of_a_step_shows_what_the_task_takes(sample):
    add_read(sample, NOTES)
    rows = reads_of(sample)
    assert rows[f"`{NOTES}`"][0] == "1" and rows[f"`{NOTES}`"][3:] == ("READ", "The rows")
    assert f"`{GUIDE}` — ## Ledger, lines 3 to 5" in rows


@pytest.mark.parametrize("place", ["run", "check", "claim"])
def test_a_path_that_a_command_names_has_a_row_with_the_word_run(sample, place):
    _write(sample.root, "docs/rows.md")
    command = "grep -c '^# Notes' docs/rows.md docs/gone.md *.txt"
    if place == "run":
        sample.task["steps"][0]["runs"] = [{"command": command, "expect": ["exit 0"]}]
    elif place == "check":
        check_of(sample)["command"] = command
    else:
        sample.task["claims"][0]["command"] = command
    said = {"run": "step 1", "check": "check C1.1", "claim": "claim K1"}[place]
    rows = reads_of(sample)
    assert rows["`docs/rows.md` — run"] == ("2", "0.0", "~0.0K", "READ", said)
    assert not any("gone.md" in cell or "txt" in cell for cell in rows)


@pytest.mark.parametrize("folder", [None, "docs"])
def test_a_command_finds_a_script_of_the_plugin_from_each_folder(sample, folder):
    run = {"command": "python {plugin_root}/scripts/render_rules.py index-notes.md && python {plugin_root}/scripts/no_such_script.py", "expect": ["exit 0"]}
    sample.task["steps"][0]["runs"] = [{**run, **({"folder": folder} if folder else {})}]
    rows = reads_of(sample)
    size = (PLUGIN / "scripts/render_rules.py").stat().st_size
    assert rows["`{plugin_root}/scripts/render_rules.py` — run"][1] == f"{size / 1024:.1f}"
    assert not any("no_such_script" in cell or "docs/{plugin_root}" in cell for cell in rows)
    assert (f"`{NOTES}` — run" in rows) == bool(folder)


def test_a_command_reads_from_its_folder_and_what_an_earlier_task_writes(sample):
    sample.index["steps"][0]["runs"] = [{"command": "grep -c Row parse-notes.md", "folder": "docs", "expect": ["exit 0"]}]
    row = reads_of(sample, INDEX)["`docs/parse-notes.md` — run"]
    assert row[2:] == ("~0.0K", "READ (plan-time estimate)", "step 1; written by QZX-S01-01-01")


def test_a_file_that_a_check_reads_has_a_row(sample):
    _write(sample.root, "docs/a.md", "docs/b.md")
    check_of(sample)["reads"] = ["docs/a.md", "none"]
    sample.index["criteria"][0]["checks"][0]["reads"] = [NOTES, "docs/b.md"]
    files = render_2(sample)[1]
    assert rows_of(files[PARSE])["`docs/a.md` — run"][-1] == "check C1.1"
    assert rows_of(files[INDEX])["`docs/b.md`"] == ("1", "0.0", "~0.0K", "READ", "check C1.1")


@pytest.mark.parametrize(("key", "purpose"), [
    ("items_from", "C1: the full list"), ("keeps_from", "change 1: what must stay"), ("source", "claim K1: its source"), ("recompute", "verdict Fit: its rule"),
])
@pytest.mark.parametrize("text", ["docs/list.md ## Rows", "docs/list.md ## Rows at base"])
def test_each_source_that_names_a_file_has_a_row(sample, key, purpose, text):
    (sample.root / "docs/list.md").write_text("# List\n\n## Rows\n\nOne\n\n## More\n", encoding="utf-8")
    if key == "items_from":
        sample.task["criteria"][0][key] = text
    elif key == "keeps_from":
        sample.task["changes"][0].update(keeps=["One"], keeps_from=text)
    elif key == "source":
        sample.task["claims"][0][key] = {"path": "docs/list.md", "part": "## Rows"}
    else:
        sample.task["verdicts"] = [{"name": "Fit", "words": "yes or no", "evidence": ["docs/list.md"], key: text}]
    assert reads_of(sample)["`docs/list.md` — ## Rows, lines 3 to 6"][-1] == purpose


@pytest.mark.parametrize(("text", "wanted"), [
    ("items", None), ("{fact:row_size}", None), ("the cap of docs/list.md", None), ("3 + the rows of docs/list.md", "`docs/list.md`"),
    ("docs/list.md headings at base", "`docs/list.md`"), ("docs/list.md because it counts them", "`docs/list.md`"), ("docs/gone.md ## Rows", None),
    ("grep -c One docs/list.md", "`docs/list.md` — run"), ("cap", None), ("docs/list.md \"One\"", "`docs/list.md` — \"One\", line 5"),
])
def test_only_a_file_that_the_runner_opens_has_a_row(sample, text, wanted):
    (sample.root / "docs/list.md").write_text("# List\n\n## Rows\n\nOne\n", encoding="utf-8")
    check_of(sample)["expect_from"] = text
    assert [cell for cell in reads_of(sample) if "list.md" in cell or "gone.md" in cell] == ([wanted] if wanted else [])


LISTED = "# List\n\n## Rows\n\nOne\n\n## The --check flag\n\nTwo\n\n## Rows <n>\n\n| a | b |\n\n## Read cap\n\nThree\n"
ROWS = "`docs/list.md` — ## Rows, lines 3 to 6"


@pytest.mark.parametrize(("text", "wanted"), [
    ('docs/list.md "| a | b |"', ['`docs/list.md` — "| a | b |", line 13']),
    ("docs/list.md ## The --check flag", ["`docs/list.md` — ## The --check flag, lines 7 to 10"]),
    ("docs/list.md ## Rows <n>", ["`docs/list.md` — ## Rows <n>, lines 11 to 14"]),
    ("docs/list.md ## Read cap", ["`docs/list.md` — ## Read cap, lines 15 to 17"]),
    ("docs/list.md ## No such --part", ["`docs/list.md`"]),
    ("docs/list.md, ## Rows", [ROWS]), ("docs/list.md: ## Rows", [ROWS]), ("docs/list.md#Rows", ["`docs/list.md` — Rows, lines 3 to 6"]),
    ("`docs/list.md ## Rows`", [ROWS]), ("`docs/list.md` ## Rows", [ROWS]), ("docs/list.md.", ["`docs/list.md`"]),
    ('"docs/a list.md" ## Rows', ["`docs/a list.md` — ## Rows, lines 3 to 6"]), ("docs/a list.md ## Rows", ["`docs/a list.md` — ## Rows, lines 3 to 6"]),
    ("docs/list.md ## Rows and docs/a list.md", [ROWS, "`docs/a list.md`"]), ("docs/gone.md ## Rows, docs/list.md ## Rows", [ROWS]),
    ("the rows of docs/list.md and of docs/a list.md", ["`docs/list.md`", "`docs/a list.md`"]), ("docs/read-cap-list.md ## Rows", ["`docs/read-cap-list.md` — ## Rows, lines 3 to 6"]),
    ("cap of docs/list.md", []), ("2 below the cap of docs/list.md", []), ("tools/list.py --rows docs/list.md", ["`tools/list.py` — run", "`docs/list.md` — run"]),
    ("3 + the rows " + "and more rows " * 30 + "of docs/list.md", ["`docs/list.md`"]),
])
def test_a_source_is_cut_into_a_file_and_its_part(sample, text, wanted):
    (sample.root / "tools").mkdir()
    for name in ("docs/list.md", "docs/a list.md", "docs/read-cap-list.md"):
        (sample.root / name).write_text(LISTED, encoding="utf-8")
    (sample.root / "tools/list.py").write_text("ROWS = '--rows'\n", encoding="utf-8")
    check_of(sample)["expect_from"] = text
    assert sorted(cell for cell in reads_of(sample) if "list." in cell) == sorted(wanted)


def test_one_part_in_two_spellings_has_one_row(sample):
    (sample.root / "docs/list.md").write_text(LISTED, encoding="utf-8")
    add_read(sample, "docs/list.md", part="## Rows")
    add_read(sample, "docs/list.md", part="Rows", **{"for": "The names"})
    check_of(sample)["expect_from"] = "docs/list.md the Rows section"
    rows = reads_of(sample)
    assert rows[cell_of(rows, "docs/list.md")][-1] == "The rows; The names; check C1.1: the expected value" and ROWS in rows


def test_one_part_of_an_earlier_task_in_two_spellings_has_one_row(sample):
    sample.report["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "part": "Row Format", "for": "The names"})
    rows = reads_of(sample, REPORT)
    assert cell_of(rows, "docs/parse-notes.md") == "`docs/parse-notes.md` — ## Row Format"


def test_a_text_that_stands_in_a_file_today_is_a_search(sample):
    _write(sample.root, "docs/list.md")
    check_of(sample)["literal_from"] = ["today: docs/list.md", "step 1", "tool: pytest"]
    assert reads_of(sample)["`docs/list.md` — search"][-1] == "check C1.1: a searched text"


@pytest.mark.parametrize("use", ["search", "run", "copy"])
def test_a_read_with_a_use_has_the_word_and_no_price(sample, use):
    (sample.root / "docs/long.md").write_text("word\n" * 4000, encoding="utf-8")
    add_read(sample, "docs/long.md", use=use)
    size = (sample.root / "docs/long.md").stat().st_size
    assert reads_of(sample)[f"`docs/long.md` — {use}"] == ("2", f"{size / 1024:.1f}", "~0.0K", "READ", "The rows")


def test_two_reads_of_one_file_give_one_row_with_a_price(sample):
    add_read(sample, "docs\\index-notes.md", use="search")
    sample.task["steps"][1]["reads"] = [{"path": f"./{NOTES}", "for": "The keys"}, {"path": NOTES, "for": "The keys"}]
    rows = reads_of(sample)
    assert rows[cell_of(rows, NOTES)][0] == "1" and rows[cell_of(rows, NOTES)][-1] == "The rows; The keys"
    assert cell_of(rows, NOTES) == f"`{NOTES}`"


def test_a_list_fact_gives_one_row_for_each_file(sample):
    sample.spec["facts"].append({"id": "both", "kind": "list", "value": [GUIDE, NOTES], "from": "assumption"})
    add_read(sample, "{fact:both}")
    assert {f"`{GUIDE}`", f"`{NOTES}`"} <= set(reads_of(sample))


def test_a_file_of_the_session_starts_at_the_project_root(sample):
    sample.index["steps"][0]["reads"].append({"path": "Outputs/rows.md", "for": "The rows"})
    cell = "`planwise/Plans/OrchardLedger/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/rows.md`"
    assert cell in reads_of(sample, INDEX)
    assert cell in reads_of(sample, INDEX, config=sample.config)


def test_a_pipe_and_a_line_break_break_no_row(sample):
    (sample.root / "docs/table.md").write_text("# T\n\n| a | b |\n|---|---|\n", encoding="utf-8")
    add_read(sample, "docs/table.md", part="\"| a | b |\"", **{"for": "The | head\nof it"})
    rows = reads_of(sample)
    assert rows[cell_of(rows, "docs/table.md")][-1] == "The | head of it"


def test_a_file_below_the_home_folder_names_no_user(sample, monkeypatch):
    _press(sample, monkeypatch)
    add_read(sample, "~/press/docs/press-notes.md")
    rows = reads_of(sample)
    assert "`~/press/docs/press-notes.md`" in rows and rows["`~/press/docs/press-notes.md`"][3] == "READ"


def test_a_file_of_the_installed_plugin_has_its_own_size(sample):
    add_read(sample, "{plugin_root}/scripts/render_rules.py")
    size = (PLUGIN / "scripts/render_rules.py").stat().st_size
    assert reads_of(sample)["`{plugin_root}/scripts/render_rules.py`"][1] == f"{size / 1024:.1f}"


def test_a_file_that_the_run_names_shows_the_value_of_the_run(sample):
    sample.spec["facts"].append({"id": "newest", "kind": "value", "value": "docs/new.md", "from": "assumption", "on_drift": "Read it again"})
    sample.spec["facts"].append({"id": "names", "kind": "list", "command": "ls docs", "counted": "The files of docs"})
    add_read(sample, "docs/{fact:names}")
    rows = reads_of(sample)
    assert "`docs/{census:names}`" in rows and rows["`docs/{census:names}`"][3] == "READ"


def test_a_meta_plan_names_the_writer_as_its_task_file_does(sample):
    make_meta(sample)
    rows = next(rows_of(text) for file, text in render_2(sample)[1].items() if file.endswith("ReportRows.md"))
    assert rows["`docs/parse-notes.md` — ## Row Format"][-1] == "The format; written by QZX-S01-01-01"


@pytest.mark.parametrize("value", [None, 3, "x", {}, [3], [None]])
@pytest.mark.parametrize("key", ["verdicts", "changes", "claims"])
def test_a_list_of_a_wrong_type_gives_no_row(sample, key, value):
    spec, errors = sample.derived()
    assert errors == []
    core = pf.to_core(spec, sample.root)
    spec["sprints"][0]["sessions"][0]["tasks"][0][key] = value
    files = sp.render_all(core, TEMPLATES, project_root=sample.root, fields=spec)[0]
    assert f"`{GUIDE}` — ## Ledger, lines 3 to 5" in rows_of(files[PARSE])


# ---- an output in another repository

def test_an_edited_file_of_another_repository_is_read_in_full(sample):
    press = "vendor/press/docs/parse-notes.md"
    _write(sample.root, press)
    _git(sample.root / "vendor/press", "init", "-q")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1].update(path=press, action="edit")
    sample.task["outputs"][1]["path"] = press
    sample.task["criteria"][1]["checks"][0]["command"] = f"grep -c '^## Row Format' {press}"
    sample.report["steps"][0]["reads"][0]["path"] = press
    add_read(sample, press, part="# Notes")
    rows = reads_of(sample)
    assert rows[f"`{press}`"][0] == "1" and rows[f"`{press}`"][3] == "EDIT"
    assert rows[f"`{press}`"][-1].endswith("BINDING SOURCE — full read required")
    assert rows[f"`{press}` — # Notes, line 1"][-1] == "The rows"
    assert not any("BINDING" in row[-1] for file in (INDEX, REPORT) for row in reads_of(sample, file).values())


# ---- the lines of a part

def test_the_lines_of_a_part_move_with_the_file(sample):
    guide, cells = sample.root / GUIDE, []
    text = guide.read_text(encoding="utf-8")
    for above in ("", "Old\n\n"):
        guide.write_bytes((above + text).replace("\n", "\r\n").encode())
        cells.append(cell_of(reads_of(sample), GUIDE))
    assert cells == [f"`{GUIDE}` — ## Ledger, lines 3 to 5", f"`{GUIDE}` — ## Ledger, lines 5 to 7"]


def test_a_part_that_an_earlier_task_writes_has_no_lines(sample):
    (sample.root / "docs/parse-notes.md").write_text("## Row Format\n\nOld.\n", encoding="utf-8")
    assert "`docs/parse-notes.md` — ## Row Format" in reads_of(sample, REPORT)


def test_a_part_that_an_earlier_task_adds_to_a_file_of_today_has_no_lines(sample):
    sample.report["steps"][0]["reads"].append({"path": NOTES, "part": "## Key Order", "for": "The order"})
    assert f"`{NOTES}` — ## Key Order" in reads_of(sample, REPORT)


# ---- the sizes

def test_two_tasks_that_list_one_file_print_one_measured_size(sample):
    (sample.root / "docs/handler.md").write_text("A line of the handler.\n" * 900, encoding="utf-8")
    add_read(sample, "docs/handler.md")
    sample.index["steps"][0]["reads"].append({"path": "docs/handler.md", "for": "The keys"})

    def typed(core):
        for k, size in enumerate((12.0, 31.5)):
            for row in core["sprints"][0]["sessions"][0]["tasks"][k]["required_context"]:
                row["kib"] = row["tokens_k"] = size
    files = render_2(sample, change=typed)[1]
    kib = f"{(sample.root / 'docs/handler.md').stat().st_size / 1024:.1f}"
    assert {rows_of(files[file])["`docs/handler.md`"][1] for file in (PARSE, INDEX)} == {kib}
    # The row of the task file itself can have such a size.
    assert not any(row[1] in ("12.0", "31.5") for file in (PARSE, INDEX) for row in rows_of(files[file]).values())


def test_a_file_that_an_earlier_task_grows_has_its_size_behind_that_task(sample):
    sample.index["outputs"][0]["adds_bytes"] = 5000
    sample.report["steps"][0]["reads"].append({"path": NOTES, "for": "The keys"})
    spec, files = render_2(sample)
    after = pf.size_after(spec, NOTES, "QZX-S01-01-02", sample.root)
    assert after == (sample.root / NOTES).stat().st_size + 5000
    row = rows_of(files[REPORT])[f"`{NOTES}`"]
    assert row[1:] == (f"{after / 1024:.1f}", f"~{estimate_tokens(after, 'sonnet') / 1000:.1f}K", "READ (plan-time estimate)", "The keys; written by QZX-S01-01-02")


@pytest.mark.parametrize("choice", ["paged read", "BB-12", None])
def test_a_file_over_the_read_limit_shows_the_mark_the_routes_and_the_choice(sample, choice):
    (sample.root / "docs/long.md").write_text("word and word\n" * 9000, encoding="utf-8")
    add_read(sample, "docs/long.md")
    if choice:
        sample.task["over_limit"] = [{"what": "docs/long.md", "choice": choice, "why": "One | table"}, {"what": "task", "choice": "1M", "why": "x"}]
    purpose = reads_of(sample)["`docs/long.md`"][-1]
    assert purpose.startswith("The rows ⚠ PAGED ≥25K sonnet-tok") and "`offset`/`limit` pages" in purpose
    assert ("Choice for this file:" in purpose) == bool(choice)
    if choice:
        assert purpose.endswith(f"Choice for this file: {choice}, because One | table")


def test_only_the_row_over_the_limit_shows_the_choice(sample):
    (sample.root / "docs/long.md").write_text("# L\n\n## A\n\nOne\n\n## B\n" + "word and word\n" * 9000, encoding="utf-8")
    add_read(sample, "docs/long.md", use="search")
    add_read(sample, "docs/long.md", part="## A")
    sample.task["over_limit"] = [{"what": "docs/long.md", "choice": "paged read", "why": "One table"}]
    rows = reads_of(sample)
    assert rows["`docs/long.md` — ## A, lines 3 to 6"][-1] == rows["`docs/long.md` — search"][-1] == "The rows"
    add_read(sample, "docs/long.md")
    assert reads_of(sample)["`docs/long.md`"][-1].endswith("Choice for this file: paged read, because One table")


def test_a_searched_file_over_the_read_limit_has_no_mark(sample):
    (sample.root / "docs/long.md").write_text("word and word\n" * 9000, encoding="utf-8")
    add_read(sample, "docs/long.md", use="search")
    assert "PAGED" not in reads_of(sample)["`docs/long.md` — search"][-1]


def sums(sample):
    """(the sum of the token cells, the addend `reads` of `price`, the number of rows) of the first task, each without the task file."""
    spec, files = render_2(sample)
    session, rows = spec["sprints"][0]["sessions"][0], rows_of(files[PARSE])
    tasks = list(pf._walk(spec, None, sample.root))
    up = next(up for kind, _at, up in tasks if kind == "task")
    own = _task_file(spec, up, up["task"], tasks, sample.root, None, "sonnet")
    return sum(float(row[2].strip("~K")) for row in rows.values()) * 1000, pf.price(spec, session, session["tasks"][0], root=sample.root)["addends"]["reads"] - own, len(rows)


def many(sample, folder="docs/many"):
    (sample.root / folder).mkdir(parents=True)
    for name in ("a.md", "b.md", "c.txt"):
        (sample.root / folder / name).write_text("word word word word word word\n" * 1000, encoding="utf-8")


def edit_folder(sample, path, **more):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": path, "action": "edit", "endings": [".md"], "names_from": "pick"})
    sample.task["outputs"].append({"path": path, "adds_bytes": 0, "holds": [{"name": "## Rows", "from": "step 1"}]})
    sample.spec["facts"] += [{"id": "pick", "kind": "value", "value": 2, "from": "assumption"}, {"id": "dir", "kind": "value", "value": "many", "from": "assumption"}]


@pytest.mark.parametrize("source", ["expect_from", "run", "items_from", "keeps_from", "recompute", "claim", "part", "two spellings", "method", "plugin", "command"])
def test_the_price_counts_each_source_of_the_reading_list(sample, source):
    (sample.root / "docs/list.md").write_text("# L\n\n## One\n\n" + "word\n" * 9000 + "\n## Two\n\nx\n", encoding="utf-8")
    path, least = "docs/list.md", 15_000
    if source in ("expect_from", "part", "two spellings"):
        check_of(sample)["expect_from"] = path if source == "expect_from" else f"{path} ## One"
        if source == "two spellings":
            add_read(sample, path, part="One")
    elif source == "run":
        sample.task["steps"][0]["runs"] = [{"command": "ls src", "expect": ["= 1"], "expect_from": path}]
    elif source == "items_from":
        sample.task["criteria"][0][source] = path
    elif source == "keeps_from":
        sample.task["changes"][0].update(keeps=["One"], keeps_from=path)
    elif source == "recompute":
        sample.task["verdicts"] = [{"name": "Fit", "words": "yes or no", "evidence": [path], source: path}]
    elif source == "claim":
        sample.task["claims"][0]["source"] = {"path": path}
    elif source == "method":
        del check_of(sample)["command"]
        check_of(sample).update(method="Read the list", reads=[path])
    elif source == "plugin":
        add_read(sample, "{plugin_root}/scripts/scaffold_plan.py")
        least = 100_000
    else:
        sample.task["steps"][0]["runs"] = [{"command": f"grep -c word {path}", "expect": ["exit 0"]}]
        least = 0
    shown, priced, count = sums(sample)
    assert shown == pytest.approx(priced, abs=50 * count) and least <= priced < max(2 * least, 500_000 if source == "plugin" else 1_000)


@pytest.mark.parametrize("path", ["docs/many/", "docs/{fact:dir}/"])
@pytest.mark.parametrize("read", [True, False])
def test_an_edited_folder_shows_the_files_that_its_fact_counts(sample, path, read):
    many(sample)
    edit_folder(sample, path)
    if read:
        add_read(sample, path)
    size = (sample.root / "docs/many/a.md").stat().st_size
    row = reads_of(sample)["`docs/many/`"]
    assert row[1:3] == (f"{2 * size / 1024:.1f}", f"~{2 * estimate_tokens(size, 'sonnet') / 1000:.1f}K")
    assert row[-1] == ("The rows" if read else "the files that the task edits")
    shown, priced, count = sums(sample)
    assert shown == pytest.approx(priced, abs=50 * count)


def test_an_edited_folder_that_a_step_only_searches_costs_nothing(sample):
    many(sample)
    edit_folder(sample, "docs/many/")
    add_read(sample, "docs/many/", use="search")
    assert [row[2] for cell, row in reads_of(sample).items() if "many" in cell] == ["~0.0K"]


def test_the_price_counts_an_edited_file_of_another_repository(sample):
    press = "vendor/press/docs/parse-notes.md"
    _write(sample.root, press)
    (sample.root / press).write_text("word\n" * 9000, encoding="utf-8")
    _git(sample.root / "vendor/press", "init", "-q")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1].update(path=press, action="edit")
    sample.task["outputs"][1]["path"] = press
    sample.task["criteria"][1]["checks"][0]["command"] = f"grep -c '^## Row Format' {press}"
    sample.report["steps"][0]["reads"][0]["path"] = press
    shown, priced, count = sums(sample)
    assert shown == pytest.approx(priced, abs=50 * count) and priced > 15_000


@pytest.mark.parametrize(("name", "written"), [("a.md", True), ("c.txt", False)])
def test_a_file_of_a_folder_that_an_earlier_task_edits_names_that_task(sample, name, written):
    many(sample)
    edit_folder(sample, "docs/many/")
    sample.index["steps"][0]["reads"].append({"path": f"docs/many/{name}", "for": "The keys"})
    row = reads_of(sample, INDEX)[f"`docs/many/{name}`"]
    assert row[3:] == (("READ (plan-time estimate)", "The keys; written by QZX-S01-01-01") if written else ("READ", "The keys"))


def test_the_table_counts_the_reads_that_the_price_counts(sample):
    folder = sample.root / "docs/many"
    folder.mkdir()
    for k in range(3):
        (folder / f"{k}.md").write_text("word\n" * 900, encoding="utf-8")
    (folder / "x.png").write_bytes(b"x" * 90000)
    (sample.root / "docs/long.md").write_text("# L\n\n## One\n\n" + "word\n" * 3000 + "\n## Two\n" + "word\n" * 3000, encoding="utf-8")
    add_read(sample, "docs/many")
    add_read(sample, "docs/long.md", part="## One")
    add_read(sample, "docs/long.md", use="search")
    del check_of(sample)["command"]
    check_of(sample).update(method="Read the notes", reads=[NOTES])
    sample.task["criteria"][1]["checks"][0].pop("expect_from")
    shown, priced, count = sums(sample)
    assert shown == pytest.approx(priced, abs=50 * count)


def test_a_folder_shows_its_files_and_a_picture_costs_no_text(sample):
    folder = sample.root / "docs/many"
    folder.mkdir()
    (folder / "a.md").write_text("word\n" * 1000, encoding="utf-8")
    (sample.root / "docs/x.png").write_bytes(b"x" * 20480)
    add_read(sample, "docs/many/")
    add_read(sample, "docs/x.png")
    rows, size = reads_of(sample), (folder / "a.md").stat().st_size
    assert rows["`docs/many/`"][1:3] == (f"{size / 1024:.1f}", f"~{estimate_tokens(size, 'sonnet') / 1000:.1f}K")
    assert rows["`docs/x.png`"][1:3] == ("20.0", "~0.0K")


# ---- the helpers

def helpers_of(sample):
    return dict(pairs_of(render_2(sample)[1][PARSE]))["helpers"]


def test_each_copied_helper_and_each_run_script_has_a_row(sample):
    _write(sample.root, "tools/sort.py")
    add_read(sample, "tools/sort.py", use="run", **{"for": "The order | of keys"})
    sample.task["changes"].append({"kind": "copy", "old": "src/orchard/index.py index_rows", "new": "sort_rows(text)", "home": ["parse.py"], "step": 1,
                                   "criterion": "C1", "keeps": ["text", "sorted"], "keeps_from": "src/orchard/index.py index_rows"})
    lines = helpers_of(sample)
    assert "| `sort_rows(text)` | `src/orchard/index.py index_rows` | `src/orchard/parse.py` | `text`, `sorted` |" in lines
    assert "| `tools/sort.py` | `tools/sort.py` | runs at its place: The order \\| of keys | - |" in lines
    assert not any(re.search(r"\{helper_name", line) for line in lines)


def test_a_task_without_a_helper_has_no_pair_for_it(sample):
    text = render_2(sample)[1][PARSE]
    assert "helpers" not in dict(pairs_of(text)) and "helper_name_1" not in text


def test_the_handler_leaves_a_pair_without_a_row(sample):
    spec, _files = render_2(sample)
    sprint = spec["sprints"][0]
    session = sprint["sessions"][0]
    env = SimpleNamespace(version=2, typed_plan=spec, typed_task=session["tasks"][0], task=session["tasks"][0], spec=spec, sprint=sprint, session=session,
                          project_root=sample.root, config=None, rec=Rec())
    assert rr.t_helpers(["<!-- from: helpers -->", "<!-- /from: helpers -->"], 0, env) is None
