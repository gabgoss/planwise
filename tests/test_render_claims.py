"""Tests for scripts/render_claims.py: the claims of a task, the census of a session and the values of earlier sprints."""

import copy
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import render_claims as rc
import scaffold_plan as sp
from markdown_parser import split_row_cells
from scaffold_depends import register_pairs
from test_plan_fields import Sample, _write
from test_render_rows import (
    INDEX,
    ORCHESTRATION,
    PARSE,
    PLAN,
    REPORT,
    SPRINT_PLAN,
    line_of,
    make_meta,
    pairs_of,
    render_2,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

CLAIMS, CENSUS, CONSUMES = "| Id | Claim |", "| Name | Scaffold value |", "| Name | Artifact |"
SPRINT_2 = "Sprint-02-LedgerPrint/QZX-S02-Sprint-Plan.md"
PRINT = "Sprint-02-LedgerPrint/Session-01-Close/QZX-S02-01-01-Sonnet-ReportRows.md"
COUNT = "git ls-files | wc -l"


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def add_sprint(sample, step="Write the report."):
    """A second sprint with one task, whose fields come back."""
    late = {**copy.deepcopy(sample.spec["sprints"][0]["sessions"][1]), "number": 1, "name": "Close"}
    sample.spec["sprints"].append({**copy.deepcopy(sample.spec["sprints"][0]), "number": 2, "name": "LedgerPrint", "sessions": [late]})
    sample.files["S02-01"] = {"tasks": [copy.deepcopy(sample.report)]}
    task = sample.files["S02-01"]["tasks"][0]
    task["steps"][0].update(text=step, covers=[])
    return task


def fact(name, **more):
    return {"id": name, "kind": "measured", "command": COUNT, "counted": "The files of the repository", **more}


def claim(**more):
    return {"kind": "figure", "statement": "The repository holds many files.", "command": COUNT, "counted": "Files that git tracks", **more}


def commands_of(text, pair):
    """{id: (command, the note behind it or "")}, read back from the fence of a pair."""
    lines = dict(pairs_of(text))[pair]
    at = next(k for k, line in enumerate(lines) if line.startswith("```"))
    end = next(k for k in range(at + 1, len(lines)) if lines[k] == lines[at])
    assert not any(line.startswith("|") for line in lines[at:end] if line.startswith("| "))
    found, name = {}, None
    for line in lines[at + 1:end]:
        if line.startswith("# id: "):
            name = line[len("# id: "):]
            found[name] = ([], [])
        else:
            found[name][line.startswith("# with ")].append(line)
    return {name: ("\n".join(command), "\n".join(note)) for name, (command, note) in found.items()}


def assert_whole_rows(text, start):
    rows = table_under(text, start)
    assert {len(row) for row in rows} == {len(split_row_cells(line_of(text, start)))}
    return rows


# ---- the claims of a task

def test_a_claim_shows_its_measured_cells_and_its_command_stands_in_the_fence(sample):
    sample.task["claims"] = [claim(value=0, tool="git 2.50", commit="a1b2c3d", date="2030-01-14"), claim(id="K7", statement="Two | words\nstand here.")]
    _spec, files = render_2(sample)
    rows = assert_whole_rows(files[PARSE], CLAIMS)
    assert rows[1] == ["K1", "The repository holds many files.", "0", "Files that git tracks", "git 2.50", "a1b2c3d", "2030-01-14"]
    assert r"| Two \| words stand here. |" in files[PARSE]
    assert rows[2] == ["K7", "Two | words stand here.", "not run yet", "Files that git tracks", "-", "not run yet", "not run yet"]
    assert commands_of(files[PARSE], "claims") == {"K1": (COUNT, "# with tool: git 2.50"), "K7": (COUNT, "")}


def test_a_claim_that_nobody_could_test_shows_the_reason(sample):
    sample.task["claims"] = [{"kind": "behavior", "statement": "The host waits.", "unverified": "no host here"}]
    _spec, files = render_2(sample)
    assert table_under(files[PARSE], CLAIMS)[1:] == [["K1", "The host waits.", "UNVERIFIED (no host here)", "-", "-", "-", "-"]]
    assert "```" not in "\n".join(dict(pairs_of(files[PARSE]))["claims"])


@pytest.mark.parametrize("path", ["docs/index-notes.md", "./docs/index-notes.md", "docs\\index-notes.md"])
def test_a_quote_shows_the_line_where_its_words_stand_today(sample, path):
    sample.hold_parts()
    sample.task["claims"] = [{"kind": "quote", "statement": "Keys are sorted.", "source": {"path": path}, "commit": "a1b2c3d", "date": "2030-01-14"}]
    _spec, files = render_2(sample)
    assert table_under(files[PARSE], CLAIMS)[1][2] == f"from `{path}`, line 5"


def test_a_quote_with_literal_braces_and_a_quote_that_stands_nowhere(sample):
    (sample.root / "docs/index-notes.md").write_text("# Notes\n\nA {key} opens a row.\n", encoding="utf-8")
    source = {"path": "docs/index-notes.md"}
    sample.task["claims"] = [{"kind": "quote", "statement": "A {{key}} opens a row.", "source": source},
                             {"kind": "quote", "statement": "No such words.", "source": source},
                             {"kind": "quote", "statement": "No such file.", "source": {"path": "docs/none.md"}}]
    _spec, files = render_2(sample)
    rows = table_under(files[PARSE], CLAIMS)
    assert [row[1:3] for row in rows[1:]] == [["A {key} opens a row.", "from `docs/index-notes.md`, line 3"], ["No such words.", "from `docs/index-notes.md`, not found today"],
                                              ["No such file.", "from `docs/none.md`, and the file is absent"]]


def test_a_quote_from_the_plugin_and_from_a_file_that_an_earlier_task_moves(sample):
    sample.hold_parts()
    first = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]
    first["outputs"].append({"path": "docs/moved.md", "action": "move", "moved_from": "docs/orchard-guide.md"})
    sample.task["outputs"].append({"path": "docs/moved.md", "adds_bytes": 0})
    title = (SCRIPTS.parent / "templates" / "task-file.md").read_text(encoding="utf-8").splitlines()
    line = next(k for k, text in enumerate(title, 1) if text.startswith("The table holds each measured figure"))
    sample.report["claims"] = [{"kind": "quote", "statement": "A crate takes a line.", "source": {"path": "docs/moved.md"}},
                               {"kind": "quote", "statement": "The table holds each measured figure", "source": {"path": "{plugin_root}/templates/task-file.md"}}]
    _spec, files = render_2(sample)
    assert [row[2] for row in table_under(files[REPORT], CLAIMS)[1:]] == [
        "from `docs/moved.md`, line 5 of `docs/orchard-guide.md` today", f"from `{{plugin_root}}/templates/task-file.md`, line {line}"]


def test_a_claim_with_a_source_shows_its_part_beside_the_value(sample):
    sample.task["claims"] = [claim(value=["pear", "plum"], source={"path": "src/orchard/index.py", "part": "index_rows"}),
                             {"kind": "behavior", "statement": "Rows are sorted.", "source": {"path": "src/orchard/index.py", "part": "index_rows"}, "commit": "a1b2c3d"}]
    _spec, files = render_2(sample)
    rows = table_under(files[PARSE], CLAIMS)
    assert [row[2] for row in rows[1:]] == ["pear, plum; from `src/orchard/index.py` index_rows", "from `src/orchard/index.py` index_rows"]
    assert rows[2][5:] == ["a1b2c3d", "-"]


def test_the_fence_of_the_claims_holds_a_command_of_several_lines_and_one_with_backticks(sample):
    long = "for f in docs/*.md; do\n  wc -l \"$f\"\ndone"
    sample.task["claims"] = [claim(command=long), claim(command="grep -c '```' {fact:row_file}")]
    sample.spec["facts"].append({"id": "row_file", "kind": "name", "value": "docs/index-notes.md", "from": "assumption"})
    _spec, files = render_2(sample)
    assert commands_of(files[PARSE], "claims") == {"K1": (long, ""), "K2": ("grep -c '```' docs/index-notes.md", "")}


def test_a_command_of_a_task_with_its_own_folder_names_it(sample):
    sample.task.update(folder="tools", shell="powershell")
    sample.task["claims"] = [claim(tool="git 2.50", on_drift="halt")]
    _spec, files = render_2(sample)
    said = (COUNT, "# with folder: tools; shell: powershell; tool: git 2.50")
    assert commands_of(files[PARSE], "claims") == {"K1": said}
    assert commands_of(files[ORCHESTRATION], "census") == {"S01-01-01 K1": said}


HERE = "{run:plan_root}/Sprint-01-LedgerCore/Session-"


def test_a_claim_names_an_output_of_its_session_from_the_project_root(sample):
    sample.task["claims"] = [claim(command="grep -c Row Outputs/report.md", on_drift="halt")]
    _spec, files = render_2(sample)
    said = (f'grep -c Row "{HERE}01-ReadPath/Outputs/report.md"', "")
    assert commands_of(files[PARSE], "claims") == {"K1": said}
    assert commands_of(files[ORCHESTRATION], "census") == {"S01-01-01 K1": said}


def test_a_claim_in_a_folder_of_its_own_keeps_its_path(sample):
    sample.task.update(folder="tools")
    sample.task["claims"] = [claim(command="cat Outputs/report.md")]
    assert commands_of(render_2(sample)[1][PARSE], "claims") == {"K1": ("cat Outputs/report.md", "# with folder: tools")}


@pytest.mark.parametrize("is_meta", [False, True])
def test_a_value_names_an_output_of_the_session_that_makes_it(sample, is_meta):
    hand_on(sample, made_by="QZX-S01-02-01", command="wc -l < Outputs/report.md", on_drift="halt")
    if is_meta:
        make_meta(sample)
    _spec, files = render_2(sample)
    file = "QZX-META-S01-02-report.md" if is_meta else "report.md"
    said = f'wc -l < "{HERE}02-WriteReport/Outputs/{file}"'
    for part, pair in (("S02-Sprint-Plan", "consumes"), ("S02-01-Orchestration", "census")):
        text = next(text for name, text in files.items() if part in name)
        assert commands_of(text, pair) == {"rows": (said, "")}


def test_a_value_of_a_session_without_a_maker_belongs_to_that_session(sample):
    sample.files["S01-02"]["facts"].append(fact("own", on_drift="halt", command="cat Outputs/report.md"))
    sample.report["steps"][0]["text"] = "Write {fact:own} rows."
    text = next(text for name, text in render_2(sample)[1].items() if "S01-02-Orchestration" in name)
    assert commands_of(text, "census") == {"S01-02.own": (f'cat "{HERE}02-WriteReport/Outputs/report.md"', "")}


def test_the_printed_command_of_a_value_runs_from_the_project_root(sample):
    from test_render_checks import ran, report_here
    hand_on(sample, made_by="QZX-S01-02-01", command="wc -l < Outputs/report.md")
    (command, _note), = commands_of(render_2(sample)[1][SPRINT_2], "consumes").values()
    report_here(sample)
    code, out = ran(sample, command)
    assert (code, out.strip()) == (0, "1")


def test_a_task_without_claims_and_a_plan_of_version_1_get_no_table(sample):
    _spec, files = render_2(sample)
    assert "### Claims" not in files[INDEX]
    old, _rec = sp.render_all(make_spec(), TEMPLATES, fields=make_spec())
    assert not any(word in text for text in old.values() for word in (CLAIMS, "# id: ", "<!-- from:"))


# ---- the census

def test_a_census_command_with_a_pipe_stands_whole_in_the_fence(sample):
    sample.spec["facts"] += [fact("files", value=104, on_drift="substitute", tool="git 2.50"), fact("calm", value=3, command="python --version")]
    sample.task["steps"][0]["text"] = "Write the parser beside {fact:files} files and {fact:calm} more."
    _spec, files = render_2(sample)
    rows = assert_whole_rows(files[ORCHESTRATION], CENSUS)
    assert rows[1:] == [["`files`", "104", "The files of the repository", "not run yet", "not run yet", "in the fence below, under `files`", "substitute"]]
    assert commands_of(files[ORCHESTRATION], "census") == {"files": (COUNT, "# with tool: git 2.50")}
    # The text of the task cites the row, because its value can move.
    assert "Write the parser beside {census:files} files and 3 more." in files[PARSE]


def test_two_tasks_that_both_count_from_k1_have_two_rows(sample):
    sample.task["claims"] = [claim(value=7, commit="a1b2c3d", date="2030-01-14", on_drift="pinned because the release froze it")]
    sample.index["claims"] = [claim(statement="Other", command="python --version"), claim(on_drift="halt", command="wc -c docs/orchard-guide.md")]
    _spec, files = render_2(sample)
    rows = assert_whole_rows(files[ORCHESTRATION], CENSUS)
    assert [row[0] for row in rows[1:]] == ["`S01-01-01 K1`", "`S01-01-02 K2`"]
    assert rows[1][1:5] == ["7", "Files that git tracks", "a1b2c3d", "2030-01-14"]
    assert [row[-1] for row in rows[1:]] == ["pinned because the release froze it", "halt"]
    assert commands_of(files[ORCHESTRATION], "census") == {"S01-01-01 K1": (COUNT, ""), "S01-01-02 K2": ("wc -c docs/orchard-guide.md", "")}


def test_the_census_of_a_session_holds_only_what_its_tasks_cite(sample):
    sample.files["S01-02"]["facts"].append(fact("own", on_drift="substitute"))
    sample.report["steps"][0]["text"] = "Write {fact:own} rows."
    _spec, files = render_2(sample)
    other = ORCHESTRATION.replace("Session-01-ReadPath/QZX-S01-01", "Session-02-WriteReport/QZX-S01-02")
    assert [row[0] for row in table_under(files[other], CENSUS)[1:]] == ["`S01-02.own`"]
    assert "{census:S01-02.own}" in files[REPORT]
    assert "## Session Start Census" not in files[ORCHESTRATION]


# ---- the values of an earlier sprint

def hand_on(sample, **more):
    sample.spec["facts"].append({"id": "rows", "kind": "handoff", "made_by": "QZX-S01-01-01 step 1", "command": "sort docs/parse-notes.md | wc -l",
                                 "counted": "number: The rows of the notes", **more})
    return add_sprint(sample, "Write {fact:rows} rows.")


def test_a_value_of_an_earlier_sprint_has_one_row_with_each_task_that_cites_it(sample):
    hand_on(sample, tool="GNU sort 9.4")
    second = copy.deepcopy(sample.spec["sprints"][1]["sessions"][0])
    sample.spec["sprints"][1]["sessions"].append({**second, "number": 2, "name": "Again"})
    sample.files["S02-02"] = copy.deepcopy(sample.files["S02-01"])
    _spec, files = render_2(sample)
    rows = assert_whole_rows(files[SPRINT_2], CONSUMES)
    assert rows[1:] == [["`rows`", "number: The rows of the notes", "QZX-S01-01-01 step 1", "in the fence below, under `rows`", "one number", "QZX-S02-01-01, QZX-S02-02-01"]]
    assert commands_of(files[SPRINT_2], "consumes") == {"rows": ("sort docs/parse-notes.md | wc -l", "# with tool: GNU sort 9.4")}
    assert "## Consumes" not in files[SPRINT_PLAN]
    assert "Write {census:rows} rows." in files[PRINT]
    pairs = [pair[:2] for pair in register_pairs({SPRINT_2: files[SPRINT_2]})]
    assert pairs == [("QZX-S01-01-01", "QZX-S02-01-01"), ("QZX-S01-01-01", "QZX-S02-02-01")]


def test_the_step_that_makes_a_handoff_records_it(sample):
    hand_on(sample)
    _spec, files = render_2(sample)
    said = "- **Records:** the value `rows`: number: The rows of the notes, from `sort docs/parse-notes.md | wc -l`"
    assert files[PARSE].count("**Records:**") == 1 and said in files[PARSE]


@pytest.mark.parametrize(("more", "told"), [
    ({"counted": "text: The last line"}, "a text that is not empty"), ({"counted": "list: The files"}, "a list with at least one line"),
    ({"kind": "measured", "counted": "Rows"}, "a result that is not empty"), ({"value": 12}, "`12`")])
def test_the_form_of_a_value_says_what_its_reader_asserts(sample, more, told):
    hand_on(sample, **more)
    _spec, files = render_2(sample)
    assert table_under(files[SPRINT_2], CONSUMES)[1][4] == told


def test_a_value_that_cites_another_one_stands_resolved_in_each_table(sample):
    sample.spec["facts"] += [{"id": "n", "kind": "count", "value": 12, "from": "arithmetic"},
                             {"id": "moves", "kind": "measured", "value": 3, "command": COUNT, "counted": "Files", "on_drift": "halt because the notes quote it"}]
    hand_on(sample, kind="text", value="{fact:n} rows and {fact:moves} files")
    sample.task["claims"] = [claim(value="{fact:n} files", on_drift="halt because the notes quote it"), {"kind": "behavior", "statement": "It waits.", "unverified": "no {fact:n} hosts"},
                             claim(value=["a", "{fact:n}"]), claim(value="${{ x }}")]
    _spec, files = render_2(sample)
    assert table_under(files[SPRINT_2], CONSUMES)[1][4] == "`12 rows and {census:moves} files`"
    assert [row[2] for row in table_under(files[PARSE], CLAIMS)[1:]] == ["12 files", "UNVERIFIED (no 12 hosts)", "a, 12", "${{ x }}"]
    assert "12 files" in [row[1] for row in table_under(files[ORCHESTRATION], CENSUS)[1:]]


def test_a_value_of_a_meta_plan_prints_the_id_of_its_files(sample):
    sample.task["claims"] = [claim(value="QZX-S01-01-02"), {"kind": "behavior", "statement": "It waits.", "unverified": "QZX-S01-01-02 tells"}]
    make_meta(sample)
    text = next(text for name, text in render_2(sample)[1].items() if "S01-01-01" in name)
    assert [row[2] for row in table_under(text, CLAIMS)[1:]] == ["QZX-S01-01-02", "UNVERIFIED (QZX-S01-01-02 tells)"]


def test_a_name_and_a_list_of_words_of_an_earlier_sprint_need_no_command(sample):
    hand_on(sample)
    sample.spec["facts"] += [{"id": "loader", "kind": "name", "value": "parse_rows", "from": "assumption", "made_by": "QZX-S01-01-01"},
                             {"id": "marks", "kind": "words", "from": "assumption", "made_by": "QZX-S01-01-01",
                              "outcomes": [{"value": "PASS: exit 0", "then": "go"}, {"value": "FAIL", "then": "stop"}]}]
    sample.files["S02-01"]["tasks"][0]["steps"][0]["text"] = "Call {fact:loader} for {fact:rows} rows until {fact:marks}."
    _spec, files = render_2(sample)
    rows = {row[0]: row[1:] for row in assert_whole_rows(files[SPRINT_2], CONSUMES)[1:]}
    assert rows["`loader`"] == ["-", "QZX-S01-01-01", "none, the plan holds the value", "`parse_rows`", "QZX-S02-01-01"]
    assert rows["`marks`"][2:4] == ["none, the plan holds the value", "one of `PASS`, `FAIL`"]
    assert list(commands_of(files[SPRINT_2], "consumes")) == ["rows"]


def test_the_rows_of_a_meta_plan_name_the_tasks_as_the_files_do(sample):
    hand_on(sample)
    make_meta(sample)
    sample.files["S02-01"]["tasks"][0]["claims"] = [claim(on_drift="substitute")]
    _spec, files = render_2(sample)
    row = next(table_under(text, CONSUMES)[1] for name, text in files.items() if "S02-Sprint-Plan" in name)
    assert (row[2], row[5]) == ("QZX-S01-01-01 step 1", "QZX-S02-01-01")


def test_a_read_of_a_file_of_another_sprint_stands_in_the_cross_sprint_refs(sample):
    task = add_sprint(sample)
    path = f"{PLAN.as_posix()}/Sprint-01-LedgerCore/Session-02-WriteReport/Outputs/report.md"
    _write(sample.root, path)
    task["steps"][0]["reads"] = [{"path": path, "part": "## Rows", "for": "The rows"}]
    _spec, files = render_2(sample)
    assert f"`{path}`" in line_of(files[PRINT], "**Cross-Sprint Refs:**")
    assert not re.search(r"^\*\*Cross-Sprint Refs:\*\*", files[REPORT], re.MULTILINE)


def test_a_second_render_gives_the_same_files(sample):
    hand_on(sample)
    sample.task["claims"] = [claim(on_drift="substitute")]
    assert render_2(sample)[1] == render_2(sample)[1]


@pytest.mark.parametrize("name", ["render_claims", "render_shared"])
def test_the_module_can_be_the_first_import(name):
    code = f"import sys; sys.path.insert(0, sys.argv[1]); import {name}"
    assert subprocess.run([sys.executable, "-B", "-c", code, str(SCRIPTS)], check=False).returncode == 0


def test_a_claim_of_a_wrong_form_ends_in_no_traceback(sample):
    spec = sample.derived()[0]
    core = pf.to_core(spec, sample.root)
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    task["claims"] = [{"id": 3, "statement": None, "command": ["x"], "value": {"a": 1}, "source": "docs/x.md", "tool": 5, "commit": None, "on_drift": "halt"}, "words"]
    files, _rec = sp.render_all(core, TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec)
    assert table_under(files[PARSE], CLAIMS)[1][0] == "K1"
    assert table_under(files[ORCHESTRATION], CENSUS)[1][0] == "`S01-01-01 K1`"
    assert rc.TASK_CLAIMS
