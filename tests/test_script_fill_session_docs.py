"""The Orchestration and Recovery placeholders the scaffolder fills, or keeps for the runner.

Each test covers one placeholder of the two session documents and asserts its group:

- derived: the render fills the line from the spec or from the `config` argument, and keys
  never lists the name. A config-derived name still renders its FILL marker when the config
  is None, the key is absent or the value is blank.
- run-time literal: the `{run:<name>}` placeholder stays literal for the runner, and keys
  never lists it.

The fixture is the shared sample spec with one change: a task of the second session reads an
Output of the first session, and the first session has one Output no later session reads.
"""
import copy
import posixpath
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(TESTS))

import constants
import scaffold_depends as sd
import scaffold_plan as sp
from lint_verification_gates import lint_plan
from test_scaffold_plan import make_spec

ORCH_TEMPLATE = sp.DEFAULT_TEMPLATES / "orchestration.md"
RECOVERY_TEMPLATE = sp.DEFAULT_TEMPLATES / "recovery.md"
LINT = "python -m ruff check"
TEST_CMD = "python -m pytest -q"
CONFIG = {"build_commands": {"default": "make", "test": TEST_CMD, "lint": LINT}}
UNREAD = "Outputs/QZX-index-notes.md"

ROW_REF = "prints the count}"
ROW_SPLIT = "prints the boundary name}"
ROW_CRLF = "prints the tally}"
CENSUS_NOTE = "Before the first dispatch the orchestrator runs every row's command"
PREFLIGHT = "Before each dispatch the orchestrator runs the preflight set checks"
MEASURE = "compares the sum with the `(output)` addend"
LINT_ITEM = "If a later task also edits a file this dispatch edited"
LABELS = "For a layer of two or more members"
EXPECT = "When the layer's task files carry"
ITEMS = "When the outputs must cover a required id list"
SUITE = "over the whole suite or in the project's affected-tests form"
STATUS = "If a status block is lost or disputed"
COVERAGE = "Separate the paths in each `--tasks` slot"
NEXT = "| Next Dispatch |"
GATE_ROW = "| OPEN |"
QUESTION_HEAD = "| Gate | Question | Answer |"


# ---- fixture builder (copied from test_script_fill_task_file.py, extended to the session documents)

def only_line(text, needle):
    """The one line of `text` that holds `needle`."""
    hits = [ln for ln in text.split("\n") if needle in ln]
    assert len(hits) == 1, (needle, hits)
    return hits[0]


def row_after(text, header, offset=2):
    lines = text.split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.startswith(header)]
    assert len(idx) == 1, (header, idx)
    return lines[idx[0] + offset]


def template_body(path):
    return sp.extract_body(path)


def session_spec():
    spec = copy.deepcopy(make_spec())
    sprint = spec["sprints"][0]
    first, second = sprint["sessions"]
    first["tasks"][1]["outputs"].append(UNREAD)
    read = f"{sp.session_dir(sprint, first)}/Outputs/QZX-parse.md"
    second["tasks"][0]["required_context"].append(
        {"priority": 1, "path": read, "kib": 1.0, "tokens_k": 0.4, "purpose": "the parse notes"})
    for session in (first, second):
        session["optional_sections"] = ["User-Action Gate"]
    return spec


def render(config=None):
    spec = session_spec()
    files, rec = sp.render_all(spec, sp.DEFAULT_TEMPLATES, config=config)
    sprint = spec["sprints"][0]
    docs = {}
    for n, session in enumerate(sprint["sessions"], 1):
        sd, sid = sp.session_dir(sprint, session), sp.session_id(spec, sprint, session)
        docs[f"orch{n}"] = files[f"{sd}/{sid}-Orchestration.md"]
        docs[f"rec{n}"] = files[f"{sd}/{sid}-Recovery.md"]
    return spec, docs, rec


@pytest.fixture(scope="module")
def built():
    return render(CONFIG)


@pytest.fixture(scope="module")
def bare():
    return render(None)


def plan_root_path(rel):
    return "{run:plan_root}/" + rel


def task_paths(spec, session):
    sprint = spec["sprints"][0]
    sd = sp.session_dir(sprint, session)
    return " ".join(plan_root_path(f"{sd}/{sp.task_filename(spec, sprint, session, t)}") for t in session["tasks"])


def outputs_dir(spec, session):
    return plan_root_path(f"{sp.session_dir(spec['sprints'][0], session)}/Outputs")


def assert_derived(rec, doc, name):
    assert rec.classes(doc)[name] == "derived"


def assert_run_time(rendered, template, needle, name, rec, doc, whole_line=True):
    """The run-time name stays literal on its line, and keys never lists it."""
    line = only_line(rendered, needle)
    assert "{" + name + "}" in line
    assert "FILL: {" + name + "}" not in rendered
    if whole_line:
        assert line == only_line(template, needle)
    assert rec.classes(doc)[name] == "inert"


def orch_template():
    return template_body(ORCH_TEMPLATE)


def rec_template():
    return template_body(RECOVERY_TEMPLATE)


# ---- Session Start Census dates: derived from the spec's created date

def test_census_ref_date(built):
    """Kind: {census_ref_date}"""
    spec, docs, rec = built
    assert f"| {spec['created']} |" in only_line(docs["orch1"], ROW_REF)
    assert "census_ref_date" not in docs["orch1"]
    assert_derived(rec, "orchestration", "census_ref_date")


def test_census_split_date(built):
    """Kind: {census_split_date}"""
    spec, docs, rec = built
    assert f"| {spec['created']} |" in only_line(docs["orch1"], ROW_SPLIT)
    assert "census_split_date" not in docs["orch1"]
    assert_derived(rec, "orchestration", "census_split_date")


def test_census_crlf_date(built):
    """Kind: {census_crlf_date}"""
    spec, docs, rec = built
    assert f"| {spec['created']} |" in only_line(docs["orch1"], ROW_CRLF)
    assert "census_crlf_date" not in docs["orch1"]
    assert_derived(rec, "orchestration", "census_crlf_date")


def test_census_written_date_stays_literal(built):
    """Kind: {run:census_written_date}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), CENSUS_NOTE, "run:census_written_date", rec,
                    "orchestration", whole_line=False)
    assert "; {run:census_written_date})`" in only_line(docs["orch1"], CENSUS_NOTE)


# ---- the preflight line: run-time names, the Sprint Plan path and the scaffold date

def test_overlap_task_file_stays_literal(built):
    """Kind: {run:overlap_task_file}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), PREFLIGHT, "run:overlap_task_file", rec, "orchestration",
                    whole_line=False)
    assert "overlap --candidate {run:overlap_task_file}" in only_line(docs["orch1"], PREFLIGHT)


def test_upstream_task_file_stays_literal(built):
    """Kind: {run:upstream_task_file}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), PREFLIGHT, "run:upstream_task_file", rec, "orchestration",
                    whole_line=False)
    assert "upstream --candidate {run:upstream_task_file}" in only_line(docs["orch1"], PREFLIGHT)


def test_census_sprint_plan(built):
    """Kind: {census_sprint_plan}"""
    spec, docs, rec = built
    expected = plan_root_path(sp.sprint_plan_path(spec, spec["sprints"][0]))
    assert f"--sprint-plan {expected}`" in only_line(docs["orch1"], PREFLIGHT)
    assert_derived(rec, "orchestration", "census_sprint_plan")


def test_census_scaffold_date(built):
    """Kind: {census_scaffold_date}"""
    spec, docs, rec = built
    assert f"siblings --since {spec['created']} " in only_line(docs["orch1"], PREFLIGHT)
    assert_derived(rec, "orchestration", "census_scaffold_date")


def test_surface_matrix_stays_literal(built):
    """Kind: {run:surface_matrix}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), PREFLIGHT, "run:surface_matrix", rec, "orchestration",
                    whole_line=False)


def test_consolidated_output_stays_literal(built):
    """Kind: {run:consolidated_output}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), PREFLIGHT, "run:consolidated_output", rec, "orchestration",
                    whole_line=False)


def test_plan_root_stays_literal(built):
    """Kind: {run:plan_root}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), PREFLIGHT, "run:plan_root", rec, "orchestration",
                    whole_line=False)
    assert "--plan-root {run:plan_root}" in only_line(docs["orch1"], PREFLIGHT)


# ---- Post-Dispatch Step 2

def test_measure_output_files_stays_literal(built):
    """Kind: {run:measure_output_files}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), MEASURE, "run:measure_output_files", rec, "orchestration")


def test_items_output_files_stays_literal(built):
    """Kind: {run:items_output_files}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), ITEMS, "run:items_output_files", rec, "orchestration")


def test_layer_lint_cmd_from_config(built, bare):
    """Kind: {layer_lint_cmd}"""
    _spec, docs, rec = built
    line = only_line(docs["orch1"], LINT_ITEM)
    assert f"run `{LINT}` on that file" in line
    assert "A command that takes no file path, such as a build, runs as written." in line
    assert "layer_lint_cmd" not in line
    assert_derived(rec, "orchestration", "layer_lint_cmd")
    _spec, plain, plain_rec = bare
    assert "`<!-- FILL: {layer_lint_cmd} -->`" in only_line(plain["orch1"], LINT_ITEM)
    assert plain_rec.classes("orchestration")["layer_lint_cmd"] == "fill"


def test_layer_output_files_stays_literal(built):
    """Kind: {run:layer_output_files}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), LABELS, "run:layer_output_files", rec, "orchestration")


def test_expect_task_file_stays_literal(built):
    """Kind: {run:expect_task_file}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), EXPECT, "run:expect_task_file", rec, "orchestration")


def test_expect_output_file_stays_literal(built):
    """Kind: {run:expect_output_file}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), EXPECT, "run:expect_output_file", rec, "orchestration")


def test_required_id_file_stays_literal(built):
    """Kind: {run:required_id_file}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), ITEMS, "run:required_id_file", rec, "orchestration")


def test_layer_test_cmd_from_config(built, bare):
    """Kind: {layer_test_cmd}"""
    _spec, docs, rec = built
    line = only_line(docs["orch1"], SUITE)
    assert f"run `{TEST_CMD}` over the whole suite" in line
    assert "layer_test_cmd" not in line
    assert_derived(rec, "orchestration", "layer_test_cmd")
    _spec, plain, plain_rec = bare
    assert "`<!-- FILL: {layer_test_cmd} -->`" in only_line(plain["orch1"], SUITE)
    assert plain_rec.classes("orchestration")["layer_test_cmd"] == "fill"


def test_status_field_regex_stays_literal(built):
    """Kind: {run:status_field_regex}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), STATUS, "run:status_field_regex", rec, "orchestration")


def test_agent_transcript_stays_literal(built):
    """Kind: {run:agent_transcript}"""
    _spec, docs, rec = built
    assert_run_time(docs["orch1"], orch_template(), STATUS, "run:agent_transcript", rec, "orchestration")


# ---- the outputs_coverage line: derived from the spec's sessions, tasks and Required Context paths

def coverage(docs, doc):
    return only_line(docs[doc], COVERAGE)


def test_session_outputs_dir(built):
    """Kind: {session_outputs_dir}"""
    spec, docs, rec = built
    first = spec["sprints"][0]["sessions"][0]
    assert f"--side producer --outputs {outputs_dir(spec, first)} --tasks" in coverage(docs, "orch1")
    # The last session has no later reader, so its producer run is skipped and recorded instead.
    assert commands(coverage(docs, "orch2"), "producer") == []
    assert ("Skip the producer run and record it as not applicable in Recovery, "
            "because no later task file reads this session's Outputs.") in coverage(docs, "orch2")
    assert_derived(rec, "orchestration", "session_outputs_dir")


def test_session_outputs_dir_count(built):
    """Kind: {session_outputs_dir_count}"""
    spec, docs, rec = built
    first = spec["sprints"][0]["sessions"][0]
    assert f"outputs_coverage.py\" count --outputs {outputs_dir(spec, first)} --tasks" in coverage(docs, "orch1")
    assert "session_outputs_dir" not in coverage(docs, "orch1")
    assert_derived(rec, "orchestration", "session_outputs_dir_count")


def test_downstream_task_files(built):
    """Kind: {downstream_task_files}"""
    spec, docs, rec = built
    sprint = spec["sprints"][0]
    second = sprint["sessions"][1]
    reader = plan_root_path(f"{sp.session_dir(sprint, second)}/{sp.task_filename(spec, sprint, second, second['tasks'][0])}")
    assert f"--tasks {reader} --terminal" in coverage(docs, "orch1")
    # The last session has no later reader.
    assert "--side producer --outputs" not in coverage(docs, "orch2")
    assert_derived(rec, "orchestration", "downstream_task_files")


def test_downstream_task_files_count(built):
    """Kind: {downstream_task_files_count}"""
    spec, docs, rec = built
    sprint = spec["sprints"][0]
    second = sprint["sessions"][1]
    reader = plan_root_path(f"{sp.session_dir(sprint, second)}/{sp.task_filename(spec, sprint, second, second['tasks'][0])}")
    assert f"--tasks {reader}` exits 1" in coverage(docs, "orch1")
    assert "downstream_task_files" not in coverage(docs, "orch1")
    assert_derived(rec, "orchestration", "downstream_task_files_count")


def test_terminal_outputs(built):
    """Kind: {terminal_outputs}"""
    _spec, docs, rec = built
    line = coverage(docs, "orch1")
    unread = UNREAD.split("/", 1)[1]
    assert f"--terminal {unread}`" in line
    assert "--terminal QZX-parse.md" not in line
    assert_derived(rec, "orchestration", "terminal_outputs")


def test_upstream_outputs_dir(built):
    """Kind: {upstream_outputs_dir}"""
    spec, docs, rec = built
    first = spec["sprints"][0]["sessions"][0]
    assert f"--side receiver --outputs {outputs_dir(spec, first)} --tasks" in coverage(docs, "orch2")
    # The first session reads no earlier Outputs folder.
    assert "--side receiver --outputs" not in coverage(docs, "orch1")
    assert_derived(rec, "orchestration", "upstream_outputs_dir")


def test_session_task_files(built):
    """Kind: {session_task_files}"""
    spec, docs, rec = built
    first, second = spec["sprints"][0]["sessions"]
    # The first session reads no earlier Outputs folder, so it has no receiver run.
    assert task_paths(spec, first) not in coverage(docs, "orch1")
    assert f"--tasks {task_paths(spec, second)}`: the producer run" in coverage(docs, "orch2")
    assert_derived(rec, "orchestration", "session_task_files")


# ---- Recovery: the Next Dispatch reference row and the User-Action Gate rows

def test_next_task_stays_literal(built):
    """Kind: {run:next_task}"""
    _spec, docs, rec = built
    assert_run_time(docs["rec1"], rec_template(), NEXT, "run:next_task", rec, "recovery")


def test_next_agent_stays_literal(built):
    """Kind: {run:next_agent}"""
    spec, docs, rec = built
    assert_run_time(docs["rec1"], rec_template(), NEXT, "run:next_agent", rec, "recovery")
    # The step rows still render each task's own agent.
    first = spec["sprints"][0]["sessions"][0]
    assert f"| 2 | IndexRows | {first['tasks'][1]['agent']} | PENDING |" in docs["rec1"]


def test_next_layer_stays_literal(built):
    """Kind: {run:next_layer}"""
    _spec, docs, rec = built
    assert_run_time(docs["rec1"], rec_template(), NEXT, "run:next_layer", rec, "recovery")


def question_row(text):
    return row_after(text, QUESTION_HEAD)


def assert_question_name(built, name):
    _spec, docs, rec = built
    row = question_row(docs["rec1"])
    assert "{" + name + "}" in row
    # The Answer cell is not a renamed name, so only this cell is compared with the template row.
    def cells(line):
        return [c.strip() for c in line.strip().strip("|").split("|")]

    cell = cells(row).index("{" + name + "}")
    assert cells(question_row(rec_template()))[cell] == "{" + name + "}"
    assert "FILL: {" + name + "}" not in docs["rec1"]
    assert rec.classes("recovery")[name] == "inert"


def test_gate_row_id_stays_literal(built):
    """Kind: {run:gate_row_id}"""
    _spec, docs, rec = built
    assert_run_time(docs["rec1"], rec_template(), GATE_ROW, "run:gate_row_id", rec, "recovery")


def test_gate_question_id_stays_literal(built):
    """Kind: {run:gate_question_id}"""
    assert_question_name(built, "run:gate_question_id")


def test_gate_opened_date_stays_literal(built):
    """Kind: {run:gate_opened_date}"""
    _spec, docs, rec = built
    assert_run_time(docs["rec1"], rec_template(), GATE_ROW, "run:gate_opened_date", rec, "recovery")


def test_gate_answered_date_stays_literal(built):
    """Kind: {run:gate_answered_date}"""
    assert_question_name(built, "run:gate_answered_date")


def test_gate_answer_summary_stays_literal(built):
    """Kind: {run:gate_answer_summary}"""
    _spec, docs, rec = built
    assert_run_time(docs["rec1"], rec_template(), GATE_ROW, "run:gate_answer_summary", rec, "recovery")


def test_gate_question_stays_literal(built):
    """Kind: {run:gate_question}"""
    assert_question_name(built, "run:gate_question")


def test_gate_answerer_stays_literal(built):
    """Kind: {run:gate_answerer}"""
    assert_question_name(built, "run:gate_answerer")


def test_gate_reason_stays_literal(built):
    """Kind: {run:gate_reason}"""
    assert_question_name(built, "run:gate_reason")


# ---- the outputs_coverage line: one receiver run per upstream folder, a skipped run instead of an
# empty slot, and Outputs names matched by whole path segment

def render_orchs(spec, config=CONFIG):
    files, _rec = sp.render_all(spec, sp.DEFAULT_TEMPLATES, config=config)
    sprint = spec["sprints"][0]
    return [files[f"{sp.session_dir(sprint, s)}/{sp.session_id(spec, sprint, s)}-Orchestration.md"]
            for s in sprint["sessions"]]


def commands(line, side):
    """The backticked `outputs_coverage.py named` commands of one side on the coverage line."""
    return [seg for seg in line.split("`") if seg.startswith("python -B") and f"--side {side}" in seg]


def context_row(path, purpose):
    return {"priority": 1, "path": path, "kib": 1.0, "tokens_k": 0.4, "purpose": purpose}


def test_coverage_one_receiver_run_per_upstream_folder():
    spec = session_spec()
    sprint = spec["sprints"][0]
    first, second = sprint["sessions"]
    third = copy.deepcopy(second)
    third["number"], third["name"] = 3, "CheckPath"
    third["tasks"][0]["required_context"].append(
        context_row(f"{sp.session_dir(sprint, second)}/Outputs/QZX-write-notes.md", "the write notes"))
    sprint["sessions"].append(third)
    line = only_line(render_orchs(spec)[2], COVERAGE)
    receivers = commands(line, "receiver")
    assert len(receivers) == 2, receivers
    for cmd, upstream in zip(receivers, (first, second)):
        assert cmd.endswith(f"--side receiver --outputs {outputs_dir(spec, upstream)} --tasks {task_paths(spec, third)}")


def test_coverage_skips_the_receiver_run_without_an_upstream_folder(built):
    _spec, docs, _rec = built
    line = coverage(docs, "orch1")
    assert commands(line, "receiver") == []
    assert "Skip the receiver run" in line
    assert " none" not in line


def test_coverage_skips_the_producer_run_without_a_downstream_task_file(built):
    _spec, docs, _rec = built
    line = coverage(docs, "orch2")
    assert commands(line, "producer") == []
    assert "Skip the producer run and record it as not applicable in Recovery" in line
    assert "Skip `count` as well" in line
    assert " none" not in line


def test_coverage_drops_terminal_when_every_output_has_a_consumer():
    spec = session_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].remove(UNREAD)
    producer = commands(only_line(render_orchs(spec)[0], COVERAGE), "producer")
    assert len(producer) == 1, producer
    assert "--terminal" not in producer[0]


def test_terminal_outputs_are_direct_children_matched_by_whole_segment():
    spec = session_spec()
    sprint = spec["sprints"][0]
    first, second = sprint["sessions"]
    first["tasks"][1]["outputs"] += ["Outputs/QZX-a.md", "Outputs/sub/QZX-b.md"]
    second["tasks"][0]["required_context"].append(
        context_row(f"{sp.session_dir(sprint, first)}/Outputs/QZX-a.md.bak", "the backup"))
    producer = commands(only_line(render_orchs(spec)[0], COVERAGE), "producer")
    assert len(producer) == 1, producer
    terminal = producer[0].split("--terminal ", 1)[1].split()
    assert "QZX-a.md" in terminal
    assert not any("/" in name for name in terminal), terminal


# ---- a same-sprint relative read and a read with a trailing qualifier still name the folder

def terminal_names(orch):
    """The `--terminal` names of the producer run, or [] when the run drops the flag."""
    producer = commands(only_line(orch, COVERAGE), "producer")
    assert len(producer) == 1, producer
    return producer[0].split("--terminal ", 1)[1].split() if "--terminal " in producer[0] else []


def reader_task_path(spec, session, task):
    sprint = spec["sprints"][0]
    return plan_root_path(f"{sp.session_dir(sprint, session)}/{sp.task_filename(spec, sprint, session, task)}")


def test_coverage_resolves_a_same_sprint_relative_read():
    spec = session_spec()
    sprint = spec["sprints"][0]
    first, second = sprint["sessions"]
    rows = second["tasks"][0]["required_context"]
    row = next(r for r in rows if r["path"].endswith("/Outputs/QZX-parse.md"))
    row["path"] = f"../{posixpath.basename(sp.session_dir(sprint, first))}/Outputs/QZX-parse.md"
    orch1, orch2 = render_orchs(spec)
    producer = commands(only_line(orch1, COVERAGE), "producer")
    assert len(producer) == 1, producer
    assert reader_task_path(spec, second, second["tasks"][0]) in producer[0]
    assert "QZX-parse.md" not in terminal_names(orch1)
    receivers = commands(only_line(orch2, COVERAGE), "receiver")
    assert len(receivers) == 1, receivers
    assert f"--outputs {outputs_dir(spec, first)} " in receivers[0]


@pytest.mark.parametrize("qualifier", [":10-20", " (summary)"])
def test_coverage_strips_a_trailing_qualifier_from_a_read(qualifier):
    spec = session_spec()
    sprint = spec["sprints"][0]
    first, second = sprint["sessions"]
    second["tasks"][0]["required_context"].append(
        context_row(f"{sp.session_dir(sprint, first)}/{UNREAD}{qualifier}", "the index notes"))
    assert terminal_names(render_orchs(spec)[0]) == []


def test_coverage_reads_the_real_spec_shape_of_a_relative_read():
    """A later session reads `../Session-01-ReviseAndWriter/Outputs/<task output>.md`."""
    spec = session_spec()
    sprint = spec["sprints"][0]
    first, second = sprint["sessions"]
    first["name"] = "ReviseAndWriter"
    assert posixpath.basename(sp.session_dir(sprint, first)) == "Session-01-ReviseAndWriter"
    first["tasks"][1]["outputs"].append("Outputs/QZX-S01-01-02-WriterFlag.md")
    second["tasks"][0]["required_context"].append(
        context_row("../Session-01-ReviseAndWriter/Outputs/QZX-S01-01-02-WriterFlag.md", "the writer flag"))
    orch1, orch2 = render_orchs(spec)
    assert "QZX-S01-01-02-WriterFlag.md" not in terminal_names(orch1)
    receivers = commands(only_line(orch2, COVERAGE), "receiver")
    assert len(receivers) == 1, receivers
    assert f"--outputs {outputs_dir(spec, first)} " in receivers[0]


def test_a_folder_reader_leaves_no_output_terminal():
    """A later task that cites the whole `Outputs/` folder reads every file in it."""
    spec = session_spec()
    sprint = spec["sprints"][0]
    first, second = sprint["sessions"]
    second["tasks"][0]["required_context"].append(
        context_row(f"{sp.session_dir(sprint, first)}/Outputs/", "the whole folder"))
    assert terminal_names(render_orchs(spec)[0]) == []


def test_coverage_line_split_in_a_custom_template_renders(tmp_path):
    """A custom orchestration template may put the producer and receiver commands on separate lines."""
    import shutil

    import scaffold_render

    templates = tmp_path / "templates"
    shutil.copytree(sp.DEFAULT_TEMPLATES, templates)
    path = templates / "orchestration.md"
    text = path.read_text(encoding="utf-8", newline="")
    receiver = next(m for m in scaffold_render._COVERAGE_CMD_RE.finditer(text) if m.group(1) == "receiver")
    eol = "\r\n" if "\r\n" in text else "\n"
    path.write_text(text[:receiver.start()] + eol + text[receiver.start():], encoding="utf-8", newline="")
    files, _rec = sp.render_all(session_spec(), templates, config=CONFIG)
    assert any(k.endswith("-Orchestration.md") for k in files)


def other_plan_read(spec, plan):
    """Point the second session's read of the first session's Output at `plan`'s same-named folders."""
    sprint = spec["sprints"][0]
    first, second = sprint["sessions"]
    row = next(r for r in second["tasks"][0]["required_context"] if r["path"].endswith("/Outputs/QZX-parse.md"))
    row["path"] = f"planwise/Plans/{plan}/{sp.session_dir(sprint, first)}/Outputs/QZX-parse.md"
    return spec


def test_a_read_into_another_plan_is_no_reader_and_no_upstream_folder():
    orch1, orch2 = render_orchs(other_plan_read(session_spec(), "OtherPlan"))
    assert commands(only_line(orch1, COVERAGE), "producer") == []
    assert commands(only_line(orch2, COVERAGE), "receiver") == []


def test_a_read_anchored_at_this_plan_folder_is_a_reader():
    spec = session_spec()
    orch1, orch2 = render_orchs(other_plan_read(spec, spec["plan_name"]))
    assert len(commands(only_line(orch1, COVERAGE), "producer")) == 1
    assert len(commands(only_line(orch2, COVERAGE), "receiver")) == 1


# ---- a configured command that holds a brace keeps its FILL marker

@pytest.mark.parametrize("command", ["python -m pytest ${PYTEST_ARGS}", "xargs -I{} python -m ruff check {}"])
def test_a_braced_command_keeps_the_fill_marker(command):
    orch1 = render_orchs(session_spec(), {"build_commands": {"default": command, "test": command, "lint": command}})[0]
    assert "`<!-- FILL: {layer_lint_cmd} -->`" in only_line(orch1, LINT_ITEM)
    assert "`<!-- FILL: {layer_test_cmd} -->`" in only_line(orch1, SUITE)


# ---- the test command comes from `build_commands.test` only; `default` stays the build command

def test_layer_test_cmd_reads_the_test_key_and_never_the_build_command():
    orch1 = render_orchs(session_spec(), {"build_commands": {"default": "make", "lint": LINT}})[0]
    assert "`<!-- FILL: {layer_test_cmd} -->`" in only_line(orch1, SUITE)
    orch1 = render_orchs(session_spec(), {"build_commands": {"default": "make", "test": TEST_CMD}})[0]
    assert f"run `{TEST_CMD}` over the whole suite" in only_line(orch1, SUITE)


@pytest.mark.parametrize("value", ["", "   ", constants.OLD_BUILD_DEFAULT_PLACEHOLDER])
def test_layer_test_cmd_keeps_the_marker_for_an_unset_test_key(value):
    orch1 = render_orchs(session_spec(), {"build_commands": {"default": "make", "test": value}})[0]
    assert "`<!-- FILL: {layer_test_cmd} -->`" in only_line(orch1, SUITE)


def test_gate_tables_keep_the_answer_rules_in_prose():
    body = rec_template()
    start = body.index("| Gate | Question | Answer |")
    prose = body[start:body.index("*Status is `OPEN`", start)]
    for rule in ("never the agent", "`pending`", "see the question rows below", "`n/a` for a `no answer` row",
                 "none given"):
        assert rule in prose, rule


# ---- Sprint Plan write-back: the build counts the Deliverables rows and copies the Master Plan
# Contract Keys rows of each sprint. Every fixture plan is built by `plan_build.py build`.

import contextlib
import io
import json
import shutil

import plan_build as pb
import test_plan_build as tpb
from markdown_parser import split_row_cells

KEYS_HEAD = ["| Key | Kind | Literal | Source | Defining Task | Consuming Tasks |",
             "|-----|------|---------|--------|---------------|-----------------|"]
MASTER_KEYS = [
    "| `alpha` | function | `alpha_fn` | requirement: \"call it `alpha_fn`\" | QZX-S01-01-01 | QZX-S02-01-01 |",  # defined in S01, consumed in S02
    "| `beta` | column | `beta_col` | convention: src/orchard/rows.py:12 | QZX-S02-01-01 | QZX-S02-01-02, QZX-S02-02-01 |",  # consumed by two S02 tasks
    "| `gamma` | table prefix | `gm_` | assumption | QZX-S01-01-02 | QZX-S01-02-01 |",  # S01 only
    "| `delta` | function | `delta\\|fn` | assumption | QZX-S02-02-01 | QZX-S02-02-02 |",  # S02 only
]
S01_KEYS = [MASTER_KEYS[0], MASTER_KEYS[2]]
S02_KEYS = [MASTER_KEYS[0], MASTER_KEYS[1], MASTER_KEYS[3]]
DELIVERABLES = "## Deliverables"
CONTRACT_KEYS = "## Contract Keys"
NO_KEYS_NOTE = ("NOTE: doc=S01 key=section: ## Contract Keys: the Master Plan holds no Contract Keys row for this "
                "sprint, so the table has no rows. Fix: add the rows to the Master Plan, or drop Contract Keys from "
                "the sprint's optional_sections.")
DISAGREE_NOTE = ("NOTE: doc=S02 key=section: ## Deliverables: the body states 4, and the build writes 5 from the "
                 "Deliverables rows. Fix: delete the body, or correct its Total to the row count.")


def two_sprint_spec(master_keys=True):
    spec = tpb.make_spec()
    second = json.loads(json.dumps(spec["sprints"][0]).replace("src/orchard/", "src/tail/")
                        .replace("Outputs/QZX-", "Outputs/QZX-tail-"))
    second.update(number=2, name="LedgerTail", purpose="Extend the ledger")
    spec["sprints"].append(second)
    spec["optional_sections"] = ["Contract Keys"] if master_keys else []
    for sprint in spec["sprints"]:
        sprint["optional_sections"] = ["Contract Keys"]
    return spec


def section_skip(index, doc, heading):
    """The (doc, marker) pairs whose every occurrence sits under `heading`, so a section body replaces them."""
    inside = {}
    for m in index[doc]["markers"]:
        inside.setdefault(m[0], []).append(heading in m[1:])
    return {(doc, name) for name, flags in inside.items() if all(flags)}


def deliverables_body(rows, stated):
    table = ["| # | Deliverable | Class | Producer | Description |",
             "|---|-------------|-------|----------|-------------|",
             *(f"| {n} | Part {n} | edit | QZX-S02-01-01 | The part {n} change |" for n in range(1, rows + 1))]
    return "\n".join([*table, "", f"**Total: {stated} deliverables** — count the rows above.", "",
                      f'Every other artifact cites "every row of this table" rather than repeating {stated}. That',
                      "includes the Orchestration."])


def plan_bodies(spec, master_keys=True, stated=5, sections=None):
    """The bodies files of `spec`: every marker filled, the S02 Deliverables and the Master Plan Contract Keys as sections.

    `sections` maps a doc id to (heading, text): one more section body each."""
    index = pb.doc_index(sp.render_all(spec, sp.DEFAULT_TEMPLATES)[0], sp.DEFAULT_TEMPLATES)
    skip, extra = set(), {}
    for doc, (heading, text) in (sections or {}).items():
        skip |= section_skip(index, doc, heading)
        extra[doc] = f"<!-- section: {heading} -->\n\n{text}\n"
    if "S02" in index:
        skip |= section_skip(index, "S02", DELIVERABLES)
        extra["S02"] = f"<!-- section: {DELIVERABLES} -->\n\n{deliverables_body(5, stated)}\n"
    if master_keys:
        skip |= section_skip(index, "MASTER", CONTRACT_KEYS)
        extra["MASTER"] = f"<!-- section: {CONTRACT_KEYS} -->\n\nKeys.\n\n" + "\n".join(KEYS_HEAD + MASTER_KEYS) + "\n"
    bodies = tpb.bodies_set(index, skip)
    for doc, text in extra.items():
        bodies = tpb.add_keys(bodies, doc, text)
    return bodies


def build_plan(root, master_keys=True, stated=5):
    """Build the two-sprint plan under `root`. Return (Build, spec, stdout)."""
    root.mkdir(parents=True, exist_ok=True)
    spec = two_sprint_spec(master_keys)
    bodies = plan_bodies(spec, master_keys, stated)
    build = tpb.Build(root, None, bodies, spec)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        pb.main(build.argv())
    return build, spec, out.getvalue()


def sprint_text(build, spec, number):
    return (build.out / sp.sprint_plan_path(spec, spec["sprints"][number - 1])).read_text(encoding="utf-8")


def table_rows(text, heading):
    """The data rows of the first table under `heading`."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.split("<!--")[0].strip() == heading)
    first = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("|"))
    rows = []
    for line in lines[first + 2:]:
        if not line.startswith("|"):
            break
        rows.append(line)
    return rows


def key_cells(rows):
    return [split_row_cells(r) for r in rows]


def keys_names(spec):
    index = pb.doc_index(sp.render_all(spec, sp.DEFAULT_TEMPLATES)[0], sp.DEFAULT_TEMPLATES)
    return {m[0] for info in index.values() for m in info["markers"]}


@pytest.fixture(scope="module")
def wb(tmp_path_factory):
    return build_plan(tmp_path_factory.mktemp("wb"))


@pytest.fixture(scope="module")
def raw(tmp_path_factory):
    """The same plan built with the write-back switched off: what a hand fill of the render leaves."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sp, "sprint_writeback", lambda files, abbrev, master=None: (files, [], []))
        return build_plan(tmp_path_factory.mktemp("raw"))


@pytest.fixture(scope="module")
def unfilled(tmp_path_factory):
    """The same plan built with only the Sprint Plan half of the write-back switched off.

    The derived Depends On entries are written, so the task files hold the bytes of the full build.
    A task file that cites itself takes its size from its own bytes. Use this tree to compare
    Sprint Plan bytes with the full build.
    """
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sp, "sprint_writeback", lambda files, abbrev, master=None: sd.depends_writeback(files, abbrev, master))
        return build_plan(tmp_path_factory.mktemp("unfilled"))


def test_writeback_deliverables_total(wb):
    """Kind: {writeback:deliverables_total}"""
    build, spec, _out = wb
    assert "**Total: 3 deliverables** — count the rows above." in sprint_text(build, spec, 1)
    assert "**Total: 5 deliverables** — count the rows above." in sprint_text(build, spec, 2)
    assert "writeback:deliverables_total" not in keys_names(spec)


def test_writeback_deliverables_total_ref(wb):
    """Kind: {writeback:deliverables_total_ref}"""
    build, spec, _out = wb
    assert "rather than repeating 3. That" in sprint_text(build, spec, 1)
    assert "rather than repeating 5. That" in sprint_text(build, spec, 2)
    assert "writeback:deliverables_total_ref" not in keys_names(spec)


def test_writeback_deliverables_body_that_disagrees_gets_the_count_and_one_note(tmp_path):
    build, spec, out = build_plan(tmp_path, stated=4)
    text = sprint_text(build, spec, 2)
    assert "**Total: 5 deliverables**" in text and "rather than repeating 5. That" in text
    assert [line for line in out.splitlines() if line.startswith("NOTE: doc=S02")] == [DISAGREE_NOTE]


def test_writeback_contract_key_name(wb):
    """Kind: {writeback:contract_key_name}"""
    build, spec, _out = wb
    assert table_rows(sprint_text(build, spec, 1), CONTRACT_KEYS) == S01_KEYS
    assert table_rows(sprint_text(build, spec, 2), CONTRACT_KEYS) == S02_KEYS
    assert "writeback:contract_key_name" not in keys_names(spec)


def test_writeback_contract_key_kind(wb):
    """Kind: {writeback:contract_key_kind}"""
    build, spec, _out = wb
    for number, expected in ((1, S01_KEYS), (2, S02_KEYS)):
        got = key_cells(table_rows(sprint_text(build, spec, number), CONTRACT_KEYS))
        assert [c[1] for c in got] == [c[1] for c in key_cells(expected)]


def test_writeback_contract_key_literal(wb):
    """Kind: {writeback:contract_key_literal}"""
    build, spec, _out = wb
    rows = table_rows(sprint_text(build, spec, 2), CONTRACT_KEYS)
    assert "| `delta\\|fn` |" in rows[2]
    assert [c[2] for c in key_cells(rows)] == ["`alpha_fn`", "`beta_col`", "`delta|fn`"]


def test_writeback_contract_key_source(wb):
    """Kind: {writeback:contract_key_source}"""
    build, spec, _out = wb
    got = key_cells(table_rows(sprint_text(build, spec, 2), CONTRACT_KEYS))
    assert [c[3] for c in got] == ['requirement: "call it `alpha_fn`"', "convention: src/orchard/rows.py:12", "assumption"]
    assert "writeback:contract_key_source" not in keys_names(spec)


def test_the_register_header_and_source_forms_agree_across_the_plan_surfaces():
    root = Path(sp.DEFAULT_TEMPLATES).parent
    for name in ("master-plan.md", "sprint-plan.md"):
        text = (root / "templates" / name).read_text(encoding="utf-8")
        at = text.index("\n## Contract Keys")
        section = text[at:text.index("\n---\n", at)]
        assert "\n".join(KEYS_HEAD) in section, name
    handler = (root / "handlers" / "plan-Part-2-GatherAndGenerate.md").read_text(encoding="utf-8")
    assert "`" + KEYS_HEAD[0].strip("| ") + "`" in handler
    for text in (handler, *((root / "templates" / n).read_text(encoding="utf-8") for n in ("master-plan.md", "sprint-plan.md"))):
        assert all(form in text for form in ('`requirement: "{quote}"`', "`convention: {path}:{line}`", "`assumption`"))


OLD_HEAD = ["| Key | Kind | Literal | Defining Task | Consuming Tasks |",
            "|-----|------|---------|---------------|-----------------|"]
OLD_ROW = "| `alpha` | function | `alpha_fn` | QZX-S01-01-01 | QZX-S02-01-01 |"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_writeback_a_master_table_without_a_source_column_gives_the_sprint_plan_its_header(raw, newline):
    """A plan authored before the Source column keeps one shape: the copied rows sit under their own header."""
    rel, text = raw_sprint(raw, 1)
    text = text.replace("\r\n", "\n").replace("\n", newline)
    master = newline.join(["## Contract Keys", "", *OLD_HEAD, OLD_ROW, ""])
    files, _notes, _findings = sp.sprint_writeback({rel: text}, "QZX", master=master)
    lines, at = _line_at(files[rel].replace("\r\n", "\n"), CONTRACT_KEYS)
    first = next(i for i in range(at, len(lines)) if lines[i].startswith("|"))
    assert lines[first:first + 4] == [*OLD_HEAD, OLD_ROW, ""]
    assert files[rel].count("\n") == files[rel].count(newline)
    assert sp.sprint_writeback(files, "QZX", master=master)[0] == files
    current = newline.join(["## Contract Keys", "", *KEYS_HEAD, MASTER_KEYS[0], ""])  # the author adds the column later
    files, _notes, _findings = sp.sprint_writeback(files, "QZX", master=current)
    assert "\n".join([*KEYS_HEAD, MASTER_KEYS[0]]) in files[rel].replace("\r\n", "\n")


def test_writeback_command_applies_a_corrected_master_row(wb, tmp_path):
    """A corrected row keeps its key, so the command writes it. The old header goes with the old rows."""
    build, spec, _out = wb
    rel = sp.sprint_plan_path(spec, spec["sprints"][0])
    master = built_master(wb).replace("`alpha_fn` |", "`alpha_func` |")
    folder = write_folder(tmp_path / "Exec-QZX", {"QZX-Master-Plan.md": master, rel: sprint_text(build, spec, 1)})
    assert sp.main(["writeback", "--dir", str(folder)]) == 0
    rows = table_rows((folder / rel).read_text(encoding="utf-8"), CONTRACT_KEYS)
    assert "`alpha_func`" in rows[0] and len(rows) == 2


def test_writeback_reports_a_register_row_with_an_unescaped_pipe(raw):
    rel, text = raw_sprint(raw, 1)
    bad = '| `fmt` | CLI flag | `--format` | requirement: "add --format json|csv" | QZX-S01-01-01 | QZX-S02-01-01 |'
    for row, count in ((bad, 1), (bad.replace("json|csv", "json\\|csv"), 0)):
        master = "\n".join(["## Contract Keys", "", *KEYS_HEAD, row, ""])
        files, _notes, findings = sp.sprint_writeback({rel: text}, "QZX", master=master)
        assert len([f for f in findings if f.startswith("NOTE: doc=MASTER ") and "`fmt`" in f]) == count, findings
    assert table_rows(files[rel], CONTRACT_KEYS) == [row]


def test_writeback_reads_each_register_table_by_its_own_columns(raw):
    rel, text = raw_sprint(raw, 1)
    part = "| `zed` | function | `zed_fn` | assumption | QZX-S02-01-01 | QZX-S01-02-01 |"  # S01 only consumes it
    files = {rel: text, "QZX-Master-Plan.md": "\n".join(["## Contract Keys", "", *OLD_HEAD, OLD_ROW, ""]),
             "QZX-Master-Plan-Part-2.md": "\n".join(["## Contract Keys", "", *KEYS_HEAD, part, ""])}
    new, _notes, findings = sp.sprint_writeback(files, "QZX")
    assert table_rows(new[rel], CONTRACT_KEYS) == [OLD_ROW, part]
    assert len([f for f in findings if "tables with different columns" in f]) == 1, findings
    files["QZX-Master-Plan.md"] = files["QZX-Master-Plan.md"].replace("QZX-S01-01-01", "QZX-S02-01-02")  # no S01 row
    new, _notes, _findings = sp.sprint_writeback(files, "QZX")
    assert "\n".join([*KEYS_HEAD, part]) in new[rel].replace("\r\n", "\n")  # the header of the table that gave the row


def test_an_old_kind_fill_of_the_master_register_is_a_note(tmp_path):
    spec = two_sprint_spec()
    info = pb.doc_index(sp.render_all(spec, sp.DEFAULT_TEMPLATES)[0], sp.DEFAULT_TEMPLATES)["MASTER"]
    assert "function, column or table prefix" in pb.retired_names(info)


def test_writeback_contract_defining_sprint(wb):
    """Kind: {writeback:contract_defining_sprint}"""
    build, spec, _out = wb
    first = key_cells(table_rows(sprint_text(build, spec, 1), CONTRACT_KEYS))[0]
    second = key_cells(table_rows(sprint_text(build, spec, 2), CONTRACT_KEYS))[0]
    assert first[0] == second[0] == "`alpha`"
    assert first[4] == second[4] == "QZX-S01-01-01"


def test_writeback_contract_defining_session(wb):
    """Kind: {writeback:contract_defining_session}"""
    build, spec, _out = wb
    got = key_cells(table_rows(sprint_text(build, spec, 2), CONTRACT_KEYS))
    assert [c[4].split("-")[2] for c in got] == [c[4].split("-")[2] for c in key_cells(S02_KEYS)]
    assert "writeback:contract_defining_session" not in keys_names(spec)


def test_writeback_contract_consuming_session(wb):
    """Kind: {writeback:contract_consuming_session}"""
    build, spec, _out = wb
    got = key_cells(table_rows(sprint_text(build, spec, 1), CONTRACT_KEYS))
    assert [c[5].split("-")[2] for c in got] == [c[5].split("-")[2] for c in key_cells(S01_KEYS)]
    assert "writeback:contract_consuming_session" not in keys_names(spec)


def test_writeback_contract_defining_task(wb):
    """Kind: {writeback:contract_defining_task}"""
    build, spec, _out = wb
    got = key_cells(table_rows(sprint_text(build, spec, 1), CONTRACT_KEYS))
    assert [c[4] for c in got] == ["QZX-S01-01-01", "QZX-S01-01-02"]
    assert "writeback:contract_defining_task" not in keys_names(spec)


def test_writeback_contract_consuming_task(wb, tmp_path):
    """Kind: {writeback:contract_consuming_task}"""
    build, spec, _out = wb
    got = key_cells(table_rows(sprint_text(build, spec, 2), CONTRACT_KEYS))
    assert got[1][5] == "QZX-S02-01-02, QZX-S02-02-01"
    bare_build, bare_spec, out = build_plan(tmp_path, master_keys=False)
    assert table_rows(sprint_text(bare_build, bare_spec, 1), CONTRACT_KEYS) == []
    assert out.splitlines().count(NO_KEYS_NOTE) == 1


def tree_bytes(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_writeback_a_second_build_writes_the_same_bytes(wb, tmp_path):
    build, _spec, _out = wb
    again, _again_spec, _again_out = build_plan(tmp_path)
    assert tree_bytes(again.out) == tree_bytes(build.out)
    files = {rel: data.decode("utf-8") for rel, data in tree_bytes(build.out).items() if rel.endswith(".md")}
    assert sp.sprint_writeback(files, "QZX") == (files, [], [])


def test_writeback_function_reads_a_passed_master_text(wb, unfilled):
    build, spec, _out = wb
    raw_build, _spec, _raw_out = unfilled
    rel = sp.sprint_plan_path(spec, spec["sprints"][1])
    master = (raw_build.out / "QZX-Master-Plan.md").read_text(encoding="utf-8")
    tree = {path.relative_to(raw_build.out).as_posix(): path.read_text(encoding="utf-8")  # no Master Plan
            for path in raw_build.out.rglob("*.md") if "-Master-Plan" not in path.name}
    files, notes, findings = sp.sprint_writeback(tree, "QZX", master=master)
    assert files[rel] == sprint_text(build, spec, 2)
    assert notes == findings == []


def test_writeback_command_gives_the_build_bytes_on_a_plan_built_without_it(wb, unfilled, tmp_path, capsys):
    build, spec, _out = wb
    raw_build, _spec, _raw_out = unfilled
    folder = tmp_path / "Exec-QZX"
    shutil.copytree(raw_build.out, folder)
    rels = [sp.sprint_plan_path(spec, sprint) for sprint in spec["sprints"]]
    assert [(folder / rel).read_bytes() for rel in rels] != [(build.out / rel).read_bytes() for rel in rels]
    assert sp.main(["writeback", "--dir", str(folder)]) == 0
    assert [(folder / rel).read_bytes() for rel in rels] == [(build.out / rel).read_bytes() for rel in rels]
    capsys.readouterr()
    before = tree_bytes(folder)
    assert sp.main(["writeback", "--dir", str(folder)]) == 0
    assert tree_bytes(folder) == before
    assert "NOTE:" not in capsys.readouterr().out


def test_writeback_a_heading_line_inside_a_fence_does_not_end_the_section(raw):
    raw_build, spec, _out = raw
    rel = sp.sprint_plan_path(spec, spec["sprints"][0])
    text = (raw_build.out / rel).read_text(encoding="utf-8")
    lines = text.split("\n")
    at = next(i for i, line in enumerate(lines) if line.split("<!--")[0].strip() == DELIVERABLES)
    fenced = "\n".join([*lines[:at + 1], "", "```bash", "# sweep", "```", *lines[at + 1:]])
    files, _notes, _findings = sp.sprint_writeback({rel: fenced}, "QZX", master="")
    assert "**Total: 3 deliverables**" in files[rel]
    assert "rather than repeating 3. That" in files[rel]


@pytest.mark.parametrize("master_eol, sprint_eol", [(b"\n", b"\r\n"), (b"\r\n", b"\n")])
def test_writeback_copied_rows_take_the_sprint_plan_line_ending(raw, tmp_path, capsys, master_eol, sprint_eol):
    raw_build, spec, _out = raw
    rel = sp.sprint_plan_path(spec, spec["sprints"][1])
    folder = tmp_path / "Exec-QZX"
    for name, eol in (("QZX-Master-Plan.md", master_eol), (rel, sprint_eol)):
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((raw_build.out / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", eol))
    assert sp.main(["writeback", "--dir", str(folder)]) == 0
    data = (folder / rel).read_bytes()
    crlf, lines = data.count(b"\r\n"), data.count(b"\n")
    assert (crlf, lines - crlf) == ((lines, 0) if sprint_eol == b"\r\n" else (0, lines))
    assert table_rows(data.decode("utf-8").replace("\r\n", "\n"), CONTRACT_KEYS) == S02_KEYS


def test_writeback_add_sessions_prints_the_new_sprint_rows_from_the_bodies_master(tmp_path, capsys):
    full = two_sprint_spec()
    first = copy.deepcopy(full)
    first["sprints"] = first["sprints"][:1]
    build = tpb.Build(tmp_path, capsys, plan_bodies(first), first)
    code, out = build.run()
    assert code in (0, 1), out
    added = "| `eps` | column | `eps_col` | assumption | QZX-S02-01-02 | QZX-S02-02-01 |"  # only the bodies hold it, not the built --out master
    assert added not in (build.out / "QZX-Master-Plan.md").read_text(encoding="utf-8")
    build.spec.write_text(json.dumps(full), encoding="utf-8")
    for name, body in plan_bodies(full).items():
        (build.bodies / name).write_bytes(body.replace(MASTER_KEYS[3], MASTER_KEYS[3] + "\n" + added).encode("utf-8"))
    pb.main(["add-sessions", "--spec", str(build.spec), "--bodies-dir", str(build.bodies), "--out", str(build.out),
             "--config", str(build.config), "--skip-index", "--session", "S02-01", "--session", "S02-02"])
    prefix = f"BLOCK: {sp.sprint_plan_path(full, full['sprints'][1])}: "
    printed = "\n".join(line[len(prefix):] for line in capsys.readouterr().out.splitlines() if line.startswith(prefix))
    assert "**Total: 5 deliverables**" in printed
    assert table_rows(printed, CONTRACT_KEYS) == [MASTER_KEYS[0], MASTER_KEYS[1], MASTER_KEYS[3], added]


def test_writeback_add_sessions_reads_the_out_master_only_for_a_tree_without_one(wb):
    import plan_add_sessions as pas
    build, spec, _out = wb
    sprint = sp.sprint_plan_path(spec, spec["sprints"][1])
    built = ["QZX-Master-Plan.md", sprint]
    on_disk = (build.out / "QZX-Master-Plan.md").read_text(encoding="utf-8")
    assert pas.writeback_master({sprint: "text"}, build.out, built) == on_disk
    assert pas.writeback_master({"QZX-Master-Plan.md": "tree", sprint: "text"}, build.out, built) is None


# ---- max-review round: fence resync, findings, plan-folder rules, code-span cells, NOTE text, add-sessions drift

def built_master(wb):
    return (wb[0].out / "QZX-Master-Plan.md").read_text(encoding="utf-8")


def raw_sprint(raw, number):
    build, spec, _out = raw
    rel = sp.sprint_plan_path(spec, spec["sprints"][number - 1])
    return rel, (build.out / rel).read_text(encoding="utf-8")


def write_folder(folder, files):
    for rel, text in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text, encoding="utf-8", newline="\n")
    return folder


def without_keys(master):
    return "".join(line for line in master.splitlines(keepends=True) if line.rstrip("\n") not in MASTER_KEYS)


def test_writeback_a_stray_fence_in_an_earlier_section_resyncs_at_the_next_heading(raw):
    rel, text = raw_sprint(raw, 1)
    lines = text.split("\n")
    first = next(i for i, line in enumerate(lines) if line.startswith("## "))
    stray = "\n".join([*lines[:first + 1], "", "```", *lines[first + 1:]])
    files, _notes, _findings = sp.sprint_writeback({rel: stray}, "QZX", master="")
    assert "**Total: 3 deliverables**" in files[rel]


def test_writeback_a_surviving_name_and_a_missing_total_line_are_findings(raw, tmp_path, capsys):
    rel, text = raw_sprint(raw, 1)
    broken = text.replace("{writeback:deliverables_total} deliverables**", "{writeback:deliverables_total} items**")
    assert broken != text
    _files, _notes, findings = sp.sprint_writeback({rel: broken}, "QZX", master="")
    assert len(findings) == 2 and all(f.startswith("NOTE: doc=S01 ") for f in findings)
    folder = write_folder(tmp_path / "Exec-QZX", {"QZX-Master-Plan.md": "# Plan\n", rel: broken})
    assert sp.main(["writeback", "--dir", str(folder)]) == 1


def test_writeback_removing_rows_a_table_held_is_a_finding(wb, raw, tmp_path):
    build, spec, _out = wb
    rel = sp.sprint_plan_path(spec, spec["sprints"][0])
    held = write_folder(tmp_path / "held", {"QZX-Master-Plan.md": without_keys(built_master(wb)),
                                            rel: sprint_text(build, spec, 1)})
    before = tree_bytes(held)
    assert sp.main(["writeback", "--dir", str(held)]) == 1
    assert tree_bytes(held) == before  # a finding writes no file, so the authored rows survive for the repair
    empty = write_folder(tmp_path / "empty", {"QZX-Master-Plan.md": without_keys(built_master(wb)),
                                              rel: raw_sprint(raw, 1)[1]})
    assert sp.main(["writeback", "--dir", str(empty)]) == 0


def test_writeback_reads_a_register_held_in_a_master_part_file(wb, raw, tmp_path):
    rel, text = raw_sprint(raw, 2)
    master = built_master(wb)
    keys = "## Contract Keys\n\n" + "\n".join(KEYS_HEAD + MASTER_KEYS) + "\n"
    folder = write_folder(tmp_path / "Exec-QZX", {"QZX-Master-Plan.md": without_keys(master),
                                                  "QZX-Master-Plan-Part-2-Keys.md": keys, rel: text})
    sp.main(["writeback", "--dir", str(folder)])
    assert table_rows((folder / rel).read_text(encoding="utf-8"), CONTRACT_KEYS) == S02_KEYS


def test_writeback_a_meta_folder_uses_the_plan_abbreviation(wb, raw, tmp_path):
    rel, text = raw_sprint(raw, 2)
    folder = write_folder(tmp_path / "Meta-QZX", {"QZX-META-Master-Plan.md": built_master(wb), rel: text})
    sp.main(["writeback", "--dir", str(folder)])
    assert table_rows((folder / rel).read_text(encoding="utf-8"), CONTRACT_KEYS) == S02_KEYS


def test_writeback_leaves_a_nested_plan_and_an_outputs_folder_alone(wb, raw, tmp_path):
    rel, text = raw_sprint(raw, 2)
    folder = write_folder(tmp_path / "Exec-QZX", {
        "QZX-Master-Plan.md": built_master(wb), rel: text,
        "fixtures/QZX-Master-Plan.md": built_master(wb), f"fixtures/{rel}": text,
        f"Outputs/{rel.rsplit('/', 1)[-1]}": text})
    sp.main(["writeback", "--dir", str(folder)])
    assert (folder / "fixtures" / rel).read_text(encoding="utf-8") == text
    assert (folder / "Outputs" / rel.rsplit("/", 1)[-1]).read_text(encoding="utf-8") == text
    assert (folder / rel).read_text(encoding="utf-8") != text


def test_writeback_a_pipe_inside_a_literal_code_span_keeps_the_row(raw):
    rel, text = raw_sprint(raw, 1)
    pipe = "| `pipe` | function | `a|b` | assumption | QZX-S02-01-01 | QZX-S01-02-01 |"
    master = "## Contract Keys\n\n" + "\n".join(KEYS_HEAD + [pipe]) + "\n"
    files, _notes, _findings = sp.sprint_writeback({rel: text}, "QZX", master=master)
    assert table_rows(files[rel], CONTRACT_KEYS) == [pipe]


def test_writeback_a_contract_keys_mismatch_names_the_differing_rows(wb):
    build, spec, _out = wb
    rel = sp.sprint_plan_path(spec, spec["sprints"][0])
    omega = "| `omega` | function | `omega_fn` | assumption | QZX-S01-02-02 | QZX-S02-01-01 |"
    master = "## Contract Keys\n\n" + "\n".join(KEYS_HEAD + [MASTER_KEYS[0], omega]) + "\n"
    _files, notes, findings = sp.sprint_writeback({rel: sprint_text(build, spec, 1)}, "QZX", master=master)
    note = next(line for line in notes + findings if "## Contract Keys" in line)
    assert "`gamma`" in note and "`omega`" in note and "rows ... " not in note and " 1 rows" not in note


@pytest.mark.parametrize("key, is_finding", [("`pipe`", False), ("`tube`", True)])
def test_writeback_a_corrected_literal_is_a_note_only_while_the_key_stays(raw, key, is_finding):
    """The name-correction rule tells the orchestrator to change the Literal and the Source and to keep the Key."""
    rel, text = raw_sprint(raw, 1)
    old = "| `pipe` | function | `read_xml` | assumption | QZX-S01-02-01 | QZX-S01-02-02 |"
    new = f"| {key} | function | `load_xml` | convention: pkg/io.py:12 | QZX-S01-02-01 | QZX-S01-02-02 |"
    planned, corrected = ("## Contract Keys\n\n" + "\n".join([*KEYS_HEAD, row]) + "\n" for row in (old, new))
    built, _notes, _findings = sp.sprint_writeback({rel: text}, "QZX", master=planned)
    assert table_rows(built[rel], CONTRACT_KEYS) == [old]
    files, notes, findings = sp.sprint_writeback(built, "QZX", master=corrected)
    assert table_rows(files[rel], CONTRACT_KEYS) == [new]
    assert any(CONTRACT_KEYS in line for line in findings) is is_finding
    assert any(CONTRACT_KEYS in line for line in notes) is not is_finding


ZETA = "| `zeta` | column | `zeta_col` | assumption | QZX-S01-02-02 | QZX-S02-01-01 |"


def add_second_sprint(tmp_path, capsys, extra=None, edit=None, early_reader=False, reader=True, rewrite=None,
                      sections=None):
    """Build sprint 1, optionally edit the built tree, then add sprint 2, whose first task reads an S01-01 Output.

    With `early_reader`, a sprint 1 task reads that Output too, so the built coverage line already runs.
    `reader=False` drops the sprint 2 read. `rewrite` edits each bodies file of the second run, and
    `sections` adds section bodies to both runs (see `plan_bodies`).
    Return (exit code, stdout, Sprint Plan rel of sprint 1, Orchestration rel of S01-01)."""
    full = two_sprint_spec()
    s1 = full["sprints"][0]
    read = f"{sp.session_dir(s1, s1['sessions'][0])}/Outputs/QZX-parse.md"
    readers = [full["sprints"][1]["sessions"][0]["tasks"][0]] if reader else []
    if early_reader:
        readers.append(s1["sessions"][1]["tasks"][0])
    for task in readers:
        task["required_context"].append({"priority": 1, "path": read, "kib": 1.0, "tokens_k": 0.4, "purpose": "the parse notes"})
    first = copy.deepcopy(full)
    first["sprints"] = first["sprints"][:1]
    build = tpb.Build(tmp_path, capsys, plan_bodies(first, sections=sections), first)
    build.run()
    orch_rel = f"{sp.session_dir(s1, s1['sessions'][0])}/QZX-S01-01-Orchestration.md"
    if edit:
        edit(build.out / orch_rel)
    build.spec.write_text(json.dumps(full), encoding="utf-8")
    for name, body in plan_bodies(full, sections=sections).items():
        if extra:
            body = body.replace(MASTER_KEYS[3], MASTER_KEYS[3] + "\n" + extra)
        if rewrite:
            body = rewrite(body)
        (build.bodies / name).write_bytes(body.encode("utf-8"))
    code = pb.main(["add-sessions", "--spec", str(build.spec), "--bodies-dir", str(build.bodies), "--out", str(build.out),
                    "--config", str(build.config), "--skip-index", "--session", "S02-01", "--session", "S02-02"])
    return code, capsys.readouterr().out, sp.sprint_plan_path(full, s1), orch_rel


def test_writeback_add_sessions_reports_changed_lines_of_existing_files(tmp_path, capsys):
    code, out, sprint_rel, orch_rel = add_second_sprint(tmp_path, capsys, extra=ZETA)
    assert code == 1
    assert any(line.startswith(f"NOTE: {sprint_rel}: ") and "zeta" in line for line in out.splitlines()), out
    assert any(line.startswith(f"NOTE: {orch_rel}: ") for line in out.splitlines()), out


def test_writeback_add_sessions_a_changed_coverage_line_alone_exits_1(tmp_path, capsys):
    code, out, _sprint_rel, orch_rel = add_second_sprint(tmp_path, capsys)
    assert any(line.startswith(f"NOTE: {orch_rel}: the fresh render changes") for line in out.splitlines()), out
    assert code == 1, out


def test_writeback_add_sessions_a_derived_coverage_line_with_run_names_still_exits_1(tmp_path, capsys):
    built = {}

    def keep(path):
        built["text"] = path.read_bytes().decode("utf-8")

    code, out, _sprint_rel, orch_rel = add_second_sprint(tmp_path, capsys, edit=keep, early_reader=True)
    assert any("--side" in line and "{run:" in line for line in built["text"].split("\n")), "the built line holds no run name"
    assert any(line.startswith(f"NOTE: {orch_rel}: the fresh render changes") for line in out.splitlines()), out
    assert code == 1, out


def _line_at(text, heading):
    lines = text.split("\n")
    return lines, next(i for i, line in enumerate(lines) if line.split("<!--")[0].strip() == heading)


def test_writeback_a_heading_inside_a_closed_fence_is_text(raw, wb):
    rel, text = raw_sprint(raw, 1)
    lines, at = _line_at(text, DELIVERABLES)
    fenced = "\n".join([*lines[:at + 1], "", "```markdown", "## Notes", "```", *lines[at + 1:]])
    files, _notes, _findings = sp.sprint_writeback({rel: fenced}, "QZX", master="")
    assert "**Total: 3 deliverables**" in files[rel]
    fake = "| `fake` | function | `fake_fn` | assumption | QZX-S01-01-01 | QZX-S01-01-02 |"
    sample = "\n".join(["```markdown", CONTRACT_KEYS, "", *KEYS_HEAD, fake, "```", ""])
    files, _notes, _findings = sp.sprint_writeback({rel: text}, "QZX", master=sample + built_master(wb))
    assert table_rows(files[rel], CONTRACT_KEYS) == S01_KEYS


def test_writeback_a_renamed_deliverables_heading_is_a_finding(raw):
    rel, text = raw_sprint(raw, 1)
    lines, at = _line_at(text, DELIVERABLES)
    lines[at] = "## Deliverables (3)"
    _files, _notes, findings = sp.sprint_writeback({rel: "\n".join(lines)}, "QZX", master="")
    assert any("## Deliverables (3)" in f and "`## Deliverables`" in f for f in findings), findings


def test_writeback_a_sprint_without_a_contract_keys_section_reports_its_register_rows(raw, wb):
    rel, text = raw_sprint(raw, 1)
    lines, at = _line_at(text, CONTRACT_KEYS)
    end = next(i for i in range(at + 1, len(lines)) if lines[i].startswith("## "))
    cut = "\n".join(lines[:at] + lines[end:])
    _files, _notes, findings = sp.sprint_writeback({rel: cut}, "QZX", master=built_master(wb))
    assert any("`alpha`" in f and "`gamma`" in f for f in findings), findings
    other = "## Contract Keys\n\n" + "\n".join(KEYS_HEAD + [MASTER_KEYS[3]]) + "\n"  # names only S02 tasks
    _files, notes, findings = sp.sprint_writeback({rel: cut}, "QZX", master=other)
    assert not [line for line in notes + findings if CONTRACT_KEYS in line]


def _old_coverage_line(path):
    data = path.read_bytes().decode("utf-8")
    assert "--side" in data
    path.write_bytes(data.replace("--side", "--outputs <!-- FILL: session outputs dir --> --side", 1).encode("utf-8"))


def test_writeback_add_sessions_an_old_template_coverage_line_gets_a_migration_note(tmp_path, capsys):
    code, out, _sprint_rel, orch_rel = add_second_sprint(tmp_path, capsys, edit=_old_coverage_line)
    notes = [line for line in out.splitlines() if line.startswith(f"NOTE: {orch_rel}: ")]
    assert notes and all("predates the derived form" in line for line in notes), out
    assert code == 0, out


def test_writeback_a_finding_writes_no_file(wb, tmp_path):
    build, spec, _out = wb
    rel = sp.sprint_plan_path(spec, spec["sprints"][0])
    broken = sprint_text(build, spec, 1).replace("**Total: 3 deliverables**", "**Total: 3 items**")
    folder = write_folder(tmp_path / "Exec-QZX", {"QZX-Master-Plan.md": without_keys(built_master(wb)), rel: broken})
    before = tree_bytes(folder)
    assert sp.main(["writeback", "--dir", str(folder)]) == 1
    assert tree_bytes(folder) == before


def test_writeback_a_meta_root_pairs_its_exec_child_with_the_exec_master(wb, raw, tmp_path):
    rel, text = raw_sprint(raw, 2)
    folder = write_folder(tmp_path / "Meta-QZX", {"QZX-META-Master-Plan.md": without_keys(built_master(wb)),
                                                  "Exec-QZX/QZX-Master-Plan.md": built_master(wb),
                                                  f"Exec-QZX/{rel}": text})
    sp.main(["writeback", "--dir", str(folder)])
    assert table_rows((folder / "Exec-QZX" / rel).read_text(encoding="utf-8"), CONTRACT_KEYS) == S02_KEYS


def test_writeback_add_sessions_reports_drift_on_a_meta_plan(tmp_path, capsys):
    one, full = tpb.meta_spec(), tpb.meta_spec()
    one["sprints"][0]["sessions"] = one["sprints"][0]["sessions"][:1]

    def bodies(spec):
        return tpb.bodies_set(pb.doc_index(sp.render_all(spec, sp.DEFAULT_TEMPLATES)[0], sp.DEFAULT_TEMPLATES))

    build = tpb.meta_build(tmp_path, capsys, one, bodies(one))
    build.run()
    sprint = next(build.root.rglob("*-Sprint-Plan.md"))  # the meta name the build wrote
    data = sprint.read_bytes()
    assert b"**Total: 3 deliverables**" in data
    sprint.write_bytes(data.replace(b"**Total: 3 deliverables**", b"**Total: 2 deliverables**"))
    build.spec.write_text(json.dumps(full), encoding="utf-8")
    for name, text in bodies(full).items():
        (build.bodies / name.replace("QZX-", f"{tpb.META}-")).write_bytes(text.encode("utf-8"))
    code = pb.main(["add-sessions", "--spec", str(build.spec), "--bodies-dir", str(build.bodies), "--out",
                    str(build.out), "--config", str(build.config), "--skip-index", "--session", "S01-02"])
    out = capsys.readouterr().out
    assert any(line.startswith(f"NOTE: {sprint.relative_to(build.root).as_posix()}: the fresh render changes")
               and "Total: 3 deliverables" in line for line in out.splitlines()), out
    assert code == 1, out


# ---- fix-diff review round 3: command-span compare, ordered lists, prose-only section, id boundaries, bodies

def _tick(path):
    lines = path.read_bytes().decode("utf-8").split("\n")
    hits = [i for i, line in enumerate(lines) if "--side" in line and "- [ ]" in line]
    assert hits, "no coverage checklist line to tick"
    for i in hits:
        lines[i] = lines[i].replace("- [ ]", "- [x]", 1)
    path.write_bytes("\n".join(lines).encode("utf-8"))


def test_writeback_add_sessions_a_ticked_coverage_line_with_the_same_command_is_no_drift(tmp_path, capsys):
    _code, out, _sprint_rel, orch_rel = add_second_sprint(tmp_path, capsys, edit=_tick, early_reader=True, reader=False)
    assert not [line for line in out.splitlines() if line.startswith(f"NOTE: {orch_rel}: ")], out


def test_writeback_add_sessions_a_ticked_coverage_line_with_a_changed_command_is_drift(tmp_path, capsys):
    code, out, _sprint_rel, orch_rel = add_second_sprint(tmp_path, capsys, edit=_tick, early_reader=True)
    assert any(line.startswith(f"NOTE: {orch_rel}: ") for line in out.splitlines()), out
    assert code == 1, out


def test_writeback_add_sessions_reports_a_row_the_master_dropped(tmp_path, capsys):
    code, out, sprint_rel, _orch_rel = add_second_sprint(
        tmp_path, capsys, reader=False, rewrite=lambda body: body.replace(MASTER_KEYS[2] + "\n", ""))
    assert any(line.startswith(f"NOTE: {sprint_rel}: ") and "gamma" in line for line in out.splitlines()), out
    assert code == 1, out


def test_writeback_add_sessions_reports_a_reorder(tmp_path, capsys):
    old = "\n".join(MASTER_KEYS[:3])
    new = "\n".join([MASTER_KEYS[2], MASTER_KEYS[1], MASTER_KEYS[0]])
    code, out, sprint_rel, _orch_rel = add_second_sprint(tmp_path, capsys, reader=False,
                                                         rewrite=lambda body: body.replace(old, new))
    assert any(line.startswith(f"NOTE: {sprint_rel}: ") for line in out.splitlines()), out
    assert code == 1, out


def test_writeback_a_contract_keys_section_with_no_table_reports_its_register_rows(raw, wb):
    rel, text = raw_sprint(raw, 1)
    lines, at = _line_at(text, CONTRACT_KEYS)
    end = next(i for i in range(at + 1, len(lines)) if lines[i].startswith("## "))
    prose = "\n".join(lines[:at + 1] + [line for line in lines[at + 1:end] if not line.startswith("|")] + lines[end:])
    _files, _notes, findings = sp.sprint_writeback({rel: prose}, "QZX", master=built_master(wb))
    assert any("`alpha`" in f and "`gamma`" in f for f in findings), findings


def test_writeback_task_ids_match_only_the_whole_abbreviation_and_number(raw, wb):
    rel, text = raw_sprint(raw, 1)
    rows = ["| `a1` | function | `a1_fn` | assumption | AQZX-S01-01-01 | AQZX-S01-02-01 |",
            "| `a2` | function | `a2_fn` | assumption | QZX-S01-01-011 | QZX-S03-01-01 |"]
    master = "## Contract Keys\n\n" + "\n".join(KEYS_HEAD + rows) + "\n"
    files, _notes, _findings = sp.sprint_writeback({rel: text}, "QZX", master=master)
    assert table_rows(files[rel], CONTRACT_KEYS) == []
    files, _notes, _findings = sp.sprint_writeback({rel: text}, "ZX", master=built_master(wb))
    assert table_rows(files[rel], CONTRACT_KEYS) == []


def _coverage_section(spec):
    s1 = spec["sprints"][0]
    rel = f"{sp.session_dir(s1, s1['sessions'][0])}/QZX-S01-01-Orchestration.md"
    lines = sp.render_all(spec, sp.DEFAULT_TEMPLATES)[0][rel].split("\n")
    at = next(i for i, line in enumerate(lines) if "--side" in line)
    return next(lines[i].split("<!--")[0].strip() for i in range(at, -1, -1) if lines[i].startswith("## "))


def test_writeback_add_sessions_a_bodies_override_of_the_coverage_section_is_no_drift(tmp_path, capsys):
    heading = _coverage_section(two_sprint_spec())
    custom = "- [ ] Run `python -B outputs_coverage.py --side producer --custom`."
    _code, out, _sprint_rel, orch_rel = add_second_sprint(tmp_path, capsys, early_reader=True, reader=False,
                                                          sections={"S01-01-ORCH": (heading, custom)})
    assert not [line for line in out.splitlines() if line.startswith(f"NOTE: {orch_rel}: ")], out


# ---- derived cross-session and cross-sprint Depends On entries

CONSUMES = "## Consumes"
DEPENDS = "**Depends On:**"
CROSS_EDGES = {  # task id -> the Depends On value each of its three layers holds after the write-back
    "QZX-S01-02-01": "cross-session: QZX-S01-01-02",
    "QZX-S02-01-01": "cross-sprint: QZX-S01-01-01, cross-sprint: QZX-S01-02-01",
    "QZX-S02-01-02": "01",
    "QZX-S02-02-01": "cross-session: QZX-S02-01-01",
    "QZX-S02-02-02": "01",
}


def consumes_row(producer, consumer):
    """The template's first `## Consumes` data row, with its two task ids and its read command filled."""
    template = template_body(sp.DEFAULT_TEMPLATES / "sprint-plan.md")
    row = next(line for line in template.split("\n") if line.startswith("| `{ProducerCommit}`"))
    return (row.replace("{Abbrev}-S{XX_prior}-{YY}-{##}", producer).replace("{Abbrev}-S{XX}-{YY}-{##}", consumer)
            .replace("{path/to/file.ext}", "src/orchard/parse.py | head"))  # a pipe inside the code span


def edit_lines(path, edit):
    """Rewrite `path` through `edit`, which takes and returns the lines without their carriage returns."""
    data = path.read_bytes()
    eol = "\r\n" if b"\r\n" in data else "\n"
    path.write_bytes(eol.join(edit(data.decode("utf-8").split(eol))).encode("utf-8"))


def heading_at(lines, heading):
    return next(i for i, line in enumerate(lines) if line.split("<!--")[0].strip() == heading)


def table_span(lines, heading):
    """(first, end) of the data rows of the first table under `heading`."""
    first = next(i for i in range(heading_at(lines, heading) + 1, len(lines)) if lines[i].startswith("|")) + 2
    end = first
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    return first, end


def depends_places(folder, tid):
    """(task file, Orchestration, Sprint Plan, the Sprint Plan subsection heading) of task `tid`."""
    task = next(folder.rglob(f"{tid}-*.md"))
    session = tid.rsplit("-", 1)[0]
    sprint = next(task.parent.parent.glob("*-Sprint-Plan.md"))
    head = next(line for line in sprint.read_text(encoding="utf-8").split("\n")
                if line.startswith("### ") and f"({session})" in line)
    return task, task.parent / f"{session}-Orchestration.md", sprint, head.split("<!--")[0].strip()


def depends_layers(folder, tid):
    """The Depends On value of task `tid` in its header, its Orchestration row and its Sprint Plan row."""
    task, orch, sprint, head = depends_places(folder, tid)
    header = next(line for line in task.read_text(encoding="utf-8").split("\n") if line.startswith(DEPENDS))
    values = [header[len(DEPENDS):].strip()]
    for path, heading in ((orch, "## Session Task List"), (sprint, head)):
        rows = [split_row_cells(row) for row in table_rows(path.read_text(encoding="utf-8"), heading)]
        values.append(next(cells[-1] for cells in rows if cells[0] == str(int(tid[-2:]))))
    return tuple(values)


def set_depends(folder, tid, value, header_only=False):
    """Put `value` in the three Depends On layers of task `tid`, or in its header alone."""
    task, orch, sprint, head = depends_places(folder, tid)
    edit_lines(task, lambda lines: [f"{DEPENDS} {value}" if line.startswith(DEPENDS) else line for line in lines])
    if header_only:
        return
    for path, heading in ((orch, "## Session Task List"), (sprint, head)):
        def edit(lines, heading=heading):
            first, end = table_span(lines, heading)
            for i in range(first, end):
                if split_row_cells(lines[i])[0] == str(int(tid[-2:])):
                    lines[i] = lines[i].rstrip()[:-1].rsplit("|", 1)[0] + f"| {value} |"
            return lines
        edit_lines(path, edit)


@pytest.fixture
def unwritten(raw, tmp_path):
    """The two-sprint plan as built without the write-back, with one Consumes row in the Sprint 2 Plan."""
    build, spec, _out = raw
    folder = tmp_path / "Exec-QZX"
    shutil.copytree(build.out, folder)

    def edit(lines):
        first, end = table_span(lines, CONSUMES)
        return lines[:first] + [consumes_row("QZX-S01-02-01", "QZX-S02-01-01")] + lines[end:]

    edit_lines(folder / sp.sprint_plan_path(spec, spec["sprints"][1]), edit)
    return folder, spec


def depends_refusal(folder, capsys):
    """The Depends On finding lines of a `writeback` that writes no file."""
    before = tree_bytes(folder)
    capsys.readouterr()
    assert sp.main(["writeback", "--dir", str(folder)]) == 1
    assert tree_bytes(folder) == before
    return [line for line in capsys.readouterr().out.splitlines() if " key=depends-on: " in line]


def test_writeback_derives_cross_edges_from_contract_keys_and_consumes(unwritten, capsys):
    folder, _spec = unwritten
    assert sp.main(["writeback", "--dir", str(folder)]) == 0
    assert {tid: depends_layers(folder, tid) for tid in CROSS_EDGES} == {tid: (v,) * 3 for tid, v in CROSS_EDGES.items()}
    capsys.readouterr()
    before = tree_bytes(folder)
    assert sp.main(["writeback", "--dir", str(folder)]) == 0
    assert tree_bytes(folder) == before
    assert "NOTE:" not in capsys.readouterr().out
    assert [f for f in lint_plan(folder, execute=False) if f["check"] == 57] == []
    set_depends(folder, "QZX-S02-02-01", "-", header_only=True)  # control: Check 57 sees this tree
    assert len([f for f in lint_plan(folder, execute=False) if f["check"] == 57]) == 1


def test_writeback_a_task_with_no_session_details_row_gets_the_other_layers_and_a_note(unwritten, capsys):
    folder, _spec = unwritten
    _task, _orch, sprint, head = depends_places(folder, "QZX-S02-02-01")

    def edit(lines):
        first, _end = table_span(lines, head)
        return lines[:first] + lines[first + 1:]

    edit_lines(sprint, edit)
    capsys.readouterr()
    assert sp.main(["writeback", "--dir", str(folder)]) == 0
    notes = [line for line in capsys.readouterr().out.splitlines() if " key=depends-on: " in line]
    assert len(notes) == 1 and notes[0].startswith("NOTE: doc=S02-02-01 ") and "Session Details has no row" in notes[0]
    task = next(folder.rglob("QZX-S02-02-01-*.md")).read_text(encoding="utf-8")
    assert f"{DEPENDS} cross-session: QZX-S02-01-01" in task


def test_register_pairs_reads_any_plan_abbreviation_and_skips_a_cell_with_no_task_id():
    keys = "\n".join(["## Contract Keys", "", *KEYS_HEAD,
                      "| `eps` | column | `eps_col` | assumption | QZX-S01-01-01 | external |",
                      "| `zeta` | column | `zeta_col` | assumption | QZX-S01-01-01 | QZX-S01-02-01, ABQZX-S01-02-02 |"])
    files = {"QZX-Master-Plan.md": keys}
    assert [pair[:2] for pair in sd.register_pairs(files, "QZX")] == [("QZX-S01-01-01", "QZX-S01-02-01")]
    assert [pair[:2] for pair in sd.register_pairs(files)] == [
        ("QZX-S01-01-01", "QZX-S01-02-01"), ("QZX-S01-01-01", "ABQZX-S01-02-02")]


CONSUMES_HEAD = "| Name | Artifact | Producing Task | Read Command | Consumer Asserts | Consuming Task |"
CONSUMES_HEAD += "\n|---|---|---|---|---|---|\n"
ONE, FIVE = "QZX-S01-01-01", "QZX-S01-01-05"
GAP_CELLS = [f"{ONE} to {FIVE}", f"`{ONE}` to `{FIVE}`", f"{ONE}–05", f"{ONE}-{FIVE}", f"{ONE}, 02", f"{ONE}, -02",
             f"{ONE} and 03", f"{ONE} (parser), 02", f"{ONE} (parser (a, b)) to {FIVE}", "QZX-S01-01 to QZX-S01-03",
             "QZX-META-S01-01-01 to QZX-META-S01-01-05",
             f"{ONE} and task 3", f"{ONE} to task 05", f"{ONE}, #03", f"02 to {ONE}", f"01, {ONE}", "02, 03",
             f"{ONE}, external, 03", f"{ONE} … {FIVE}", f"{ONE}, …, {FIVE}", f"{ONE} <!-- a --> to {FIVE}",
             "S01-01-02, S01-01-03", "task 3", f"{ONE}, 3 to 5", f"{ONE} to 2 as the shelf row",
             f"{ONE}–2 inclusive", f"{ONE} to S3 COMPLETE", f"{ONE} to qzx-s01-01-05", f"{ONE}/02", f"{ONE} / 3",
             f"{ONE}, 3 and 4", f"{ONE}, 3, the shelf row", f"{ONE}, 02 as the shelf row", "tasks 3 and 4",
             f"{ONE} and 3 others", f"{ONE}, 2 as the shelf row", f"{ONE}, S3", f"{ONE}, 2 COMPLETE",
             f"{ONE}, 2: the shelf", f"{ONE}, 2 - the shelf", f"{ONE}, 2 [parser]", "02 (parser), 03", "3 to 5"]
WHOLE_CELLS = [ONE, f"{ONE}, {FIVE}", f"`{ONE}`, **{FIVE}**", f"{ONE} and {FIVE}", f"{ONE}, external",
               f"{ONE} (rows 1 to 3)", f"{ONE}, as the shelf row", "external", "{Abbrev}-S{XX}-{YY}-{ZZ}",
               "ABQZX-S01-01-01, 02", "02, ABQZX-S01-01-01", f"{ONE}, 2 columns", f"{ONE} - 3 rows",
               f"{ONE}, 3 to 5 rows", f"{ONE}, 2026-12-30", f"{ONE}, docs/02-parser.md", f"{ONE} <!-- was 01, 02 -->",
               "the reader tasks of Sprint-03", "...", f"{ONE}, `Sprint-01/02-parser.md`", f"{ONE}, docs/v2/03-x.md",
               f"{ONE}, 02-parser.md", "external, 02-parser.md", "external, 05 rows", "external, 1,200 rows",
               "external, 2026/12/30", f"{ONE}, 3 and 4 columns", f"{ONE}, 3, 4 and 5 columns",
               "external, S3", "external, #1234", "external, #12", f"{ONE}, #1234", "external, HTTP 200, 404",
               "external, task 3 of the ABC plan", "external, S3-2 bucket", "Sprint-02, 03", "external, 3",
               f"{ONE}, 3 - 5 columns", f"{ONE}, at 3:30"]


def register_files(cell, column):
    """{path: text} of a Master Plan and of a Sprint Plan whose one register row holds `cell` in `column` (0 or 1)."""
    ids = [cell, "QZX-S02-01-01"] if column == 0 else ["QZX-S00-01-01", cell]
    keys = "\n".join(["## Contract Keys", "", *KEYS_HEAD, "| `eps` | column | `eps_col` | assumption | {} | {} |".format(*ids)])
    consumes = f"{CONSUMES}\n\n{CONSUMES_HEAD}{consumes_row(*ids)}"
    return [{"QZX-Master-Plan.md": keys}, {"Sprint-02-Index/QZX-S02-Sprint-Plan.md": consumes}]


@pytest.mark.parametrize("column", [0, 1])
@pytest.mark.parametrize("cell", GAP_CELLS)
def test_register_gaps_names_a_range_or_a_short_number(cell, column):
    for files, section in zip(register_files(cell, column), ("Contract Keys", "Consumes")):
        [(rel, text)] = files.items()
        [(path, line, message)] = sd.register_gaps(files, "QZX")
        assert path == rel and cell in text.split("\n")[line]
        assert message.startswith(f"the {section} row ") and Path(rel).name in message and repr(cell) in message
        assert sd.register_gaps(files) == [(path, line, message)]


@pytest.mark.parametrize("column", [0, 1])
@pytest.mark.parametrize("cell", WHOLE_CELLS)
def test_register_gaps_is_silent_on_a_cell_with_whole_ids(cell, column):
    for files in register_files(cell, column):
        assert sd.register_gaps(files, "QZX") == []


@pytest.mark.parametrize("column", [0, 1])
@pytest.mark.parametrize(("cell", "count"), [
    (f"{ONE}, ABQZX-S01-01-01, 02", 1), (f"02, ABQZX-S01-01-01, {ONE}", 1), (f"`ABQZX-S01-01-01`, 02, `{ONE}`", 1),
    (f"{ONE}, ABQZX-S01-01-01/02", 1), (f"ABQZX-S01-01-01/02, {ONE}", 1), (f"ABQZX-S01-01-01, 02 ({ONE})", 0),
    (f"ABQZX-S01-01-01 to {ONE}", 1), (f"{ONE} to ABQZX-S01-01-05", 1), (f"{ONE}, ABQZX-S01-01-01 to ABQZX-S01-01-05", 0),
    (f"{ONE}, ABQZX-S01-01-01–05", 0), (f"{ONE}, ABQZX-S01-01-01", 0), ("ABQZX-S01-01-01, 02, XYZ-S01-01-01, 03", 0)])
def test_register_gaps_reports_a_number_that_may_name_a_task_of_either_plan(cell, count, column):
    for files in register_files(cell, column):
        assert len(sd.register_gaps(files, "QZX")) == count
        assert len(sd.register_gaps(files, {"QZX", "ABQZX"})) == (cell != f"{ONE}, ABQZX-S01-01-01")


@pytest.mark.parametrize(("rel", "abbrev"), [
    ("QZX-Master-Plan.md", "QZX"), ("QZX-Master-Plan-Part-2-Keys.md", "QZX"), ("QZX-META-Master-Plan.md", "QZX"),
    ("Sprint-02-Index/QZX-S02-Sprint-Plan.md", "QZX"), ("Sprint-02-Index\\QZX-S02-Sprint-Plan.md", "QZX"),
    ("QZX-META-S02-Sprint-Plan.md", "QZX"), ("Meta-QZX-Master-Plan.md", "QZX"), ("AB-CD-S01-Sprint-Plan.md", "AB-CD"),
    ("QZX-S01-01-Orchestration.md", None), ("-Master-Plan.md", None), ("Master-Plan.md", None)])
def test_document_abbrev_is_the_abbreviation_of_the_task_ids(rel, abbrev):
    assert sd.document_abbrev(rel) == abbrev


def test_register_gaps_reads_an_abbreviation_that_looks_like_a_number():
    for abbrev in ("S3X", "3D"):
        first, second = f"{abbrev}-S01-01-01", f"{abbrev}-S01-01-02"
        for cell, count in ((f"{first}, {second}", 0), (f"{first}, and {second}", 0), (f"{first} to {second}", 1)):
            for files in register_files(cell, 1):
                assert len(sd.register_gaps(files, abbrev)) == count, cell


def test_an_entry_without_the_abbreviation_names_the_task_of_a_hyphenated_plan():
    assert sd._names_id("S01-01-01", "AB-CD-S01-01-01") and sd._names_id("AB-CD-S01-01-01", "AB-CD-S01-01-01")
    assert not sd._names_id("XY-S01-01-01", "AB-CD-S01-01-01")


def test_writeback_same_session_pair_missing_from_spec_is_a_finding(unwritten, capsys):
    folder, _spec = unwritten
    set_depends(folder, "QZX-S02-01-02", "-")  # the Contract Keys row `beta` still names it as a consumer of task 01
    lines = depends_refusal(folder, capsys)
    assert len(lines) == 1, lines
    assert lines[0].startswith("NOTE: doc=S02-01-02 key=depends-on: ") and "QZX-S02-01-01" in lines[0]


@pytest.mark.parametrize("written", ["QZX-S01-01-01", "cross-session: QZX-S01-01-01", "`QZX-S01-01-01`",
                                     "cross-sprint: S01-01-01"])
def test_writeback_wrong_form_entry_is_a_finding(unwritten, capsys, written):
    folder, _spec = unwritten
    set_depends(folder, "QZX-S02-01-01", written)
    lines = depends_refusal(folder, capsys)
    assert len(lines) == 1, lines
    assert lines[0].startswith("NOTE: doc=S02-01-01 key=depends-on: ") and "cross-sprint: QZX-S01-01-01" in lines[0]


def test_writeback_accepts_the_task_word_form_of_a_same_session_entry(unwritten, capsys):
    folder, _spec = unwritten
    set_depends(folder, "QZX-S02-01-02", "Task 01")
    assert sp.main(["writeback", "--dir", str(folder)]) == 0, capsys.readouterr().out
    assert depends_layers(folder, "QZX-S02-01-02") == ("Task 01",) * 3


def test_writeback_two_task_files_with_one_consumer_id_are_a_finding(unwritten, capsys):
    folder, _spec = unwritten
    task = next(folder.rglob("QZX-S02-02-01-*.md"))
    task.with_name("QZX-S02-02-01-Sonnet-Copy.md").write_bytes(task.read_bytes())
    lines = depends_refusal(folder, capsys)
    assert len(lines) == 1, lines
    assert lines[0].startswith("NOTE: doc=S02-02-01 ") and "QZX-S02-02-01-Sonnet-Copy.md" in lines[0]


def test_writeback_a_producer_that_does_not_come_first_is_a_finding(unwritten, capsys):
    folder, spec = unwritten

    def edit(lines):
        _first, end = table_span(lines, CONSUMES)
        return lines[:end] + [consumes_row("QZX-S02-02-02", "QZX-S02-01-01")] + lines[end:]

    edit_lines(folder / sp.sprint_plan_path(spec, spec["sprints"][1]), edit)
    lines = depends_refusal(folder, capsys)
    assert len(lines) == 1, lines
    assert "QZX-S02-02-02" in lines[0] and "not earlier" in lines[0]


def test_writeback_a_range_in_a_register_cell_is_a_finding(unwritten, capsys):
    folder, spec = unwritten

    def edit(lines):
        _first, end = table_span(lines, CONSUMES)
        return lines[:end] + [consumes_row("QZX-S01-01-01 to QZX-S01-02-01", "QZX-S02-01-01")] + lines[end:]

    edit_lines(folder / sp.sprint_plan_path(spec, spec["sprints"][1]), edit)
    lines = depends_refusal(folder, capsys)
    assert len(lines) == 1, lines
    assert lines[0].startswith("NOTE: doc=S02 key=depends-on: the Consumes row "), lines
    assert "'QZX-S01-01-01 to QZX-S01-02-01'" in lines[0] and "QZX-S02-Sprint-Plan.md" in lines[0]


def test_writeback_a_range_in_a_master_plan_row_is_a_finding(unwritten, capsys):
    folder, _spec = unwritten
    row = "| `eta` | column | `eta_col` | assumption | QZX-S02-01-01 | QZX-S02-01-02, 03 |"
    edit_lines(folder / "QZX-Master-Plan.md", lambda lines: [
        text for line in lines for text in ([line, row] if line == MASTER_KEYS[3] else [line])])
    lines = depends_refusal(folder, capsys)
    assert len(lines) == 1, lines
    assert lines[0].startswith("NOTE: doc=MASTER key=depends-on: the Contract Keys row "), lines


@pytest.mark.parametrize("place", ["master", "built sprint plan"])
def test_add_sessions_reports_a_range_in_a_register_row_once(tmp_path, capsys, place):
    cut, whole = "QZX-S02-01-02 to QZX-S02-02-02", "QZX-S02-01-02, QZX-S02-02-02"
    results = []
    for name, cell in (("cut", cut), ("whole", whole)):
        extra, sections = None, None
        if place == "master":
            extra = f"| `eta` | column | `eta_col` | assumption | QZX-S02-01-01 | {cell} |"
        else:  # another plan makes the value, so the whole ids of this row change no task
            row = consumes_row("external", cell.replace("QZX-S02", "QZX-S01"))
            sections = {"S01": (CONSUMES, CONSUMES_HEAD + row)}
        (tmp_path / name).mkdir()
        code, out, _sprint_rel, _orch_rel = add_second_sprint(tmp_path / name, capsys, extra=extra, reader=False,
                                                              sections=sections)
        results.append((code, [line for line in out.splitlines() if " key=depends-on: " in line]))
    (code, lines), control = results
    assert control == (0, [])
    assert code == 1 and len(lines) == 1, lines
    assert lines[0].startswith("NOTE: doc={} key=depends-on: ".format("MASTER" if place == "master" else "S01")), lines


def test_writeback_layers_that_disagree_are_a_finding(unwritten, capsys):
    folder, _spec = unwritten
    set_depends(folder, "QZX-S02-02-01", "cross-sprint: QZX-S01-01-01", header_only=True)
    lines = depends_refusal(folder, capsys)
    assert len(lines) == 1, lines
    assert lines[0].startswith("NOTE: doc=S02-02-01 key=depends-on: ") and "disagree" in lines[0]
