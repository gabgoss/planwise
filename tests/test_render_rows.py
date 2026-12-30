"""Tests for scripts/render_rows.py and for the way by which a handler of the renderer reaches the typed fields.

`render_2` renders the correct sample plan of version 2. The tests of the later handlers import it from here.
"""

import itertools
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import dispatch_preflight as dp
import plan_build as pb
import plan_fields as pf
import render_rows as rr
import scaffold_plan as sp
import scaffold_render as sr
from markdown_parser import split_row_cells
from test_plan_fields import Sample, _write
from test_scaffold_deviations import plain_lines
from test_scaffold_plan import TEMPLATES, make_spec

PLAN = Path("planwise/Plans/OrchardLedger")
READ_PATH = "Sprint-01-LedgerCore/Session-01-ReadPath"
PARSE = f"{READ_PATH}/QZX-S01-01-01-Sonnet-ParseRows.md"
INDEX = f"{READ_PATH}/QZX-S01-01-02-Opus-IndexRows.md"
REPORT = "Sprint-01-LedgerCore/Session-02-WriteReport/QZX-S01-02-01-Sonnet-ReportRows.md"
ORCHESTRATION = f"{READ_PATH}/QZX-S01-01-Orchestration.md"
SPRINT_PLAN = "Sprint-01-LedgerCore/QZX-S01-Sprint-Plan.md"
MASTER = "QZX-Master-Plan.md"
PAIR_RE = re.compile(r"<!-- (/?)from: (\S+) -->")


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def render_2(sample, change=None, config=None):
    """(the merged spec behind `derive`, the files of the sample plan, rendered with its typed fields).

    `change` gets the plain spec before the render, and `config` is the loaded project config.
    """
    spec, errors = sample.derived()
    assert errors == []
    shared = {}  # one search of the repository serves both calls
    core = pf.to_core(spec, sample.root, shared=shared)
    if change:
        change(core)
    files, _rec = sp.render_all(core, TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec, shared=shared, config=config)
    return spec, files


def make_meta(sample):
    """The sample as a Meta plan: each typed id holds `-META-`, and so does the file in the `Outputs` folder of a session."""
    text = json.dumps([sample.spec, sample.files]).replace("QZX-S", "QZX-META-S").replace("Outputs/report.md", "Outputs/QZX-META-S01-02-report.md")
    sample.spec, sample.files = json.loads(text)
    sample.spec["meta"] = True


def pairs_of(text):
    """The opening names of a text, each one with the lines up to its close."""
    lines, found = text.split("\n"), []
    for i, line in enumerate(lines):
        if (mark := PAIR_RE.fullmatch(line)) and not mark[1]:
            found.append((mark[2], lines[i + 1:lines.index(f"<!-- /from: {mark[2]} -->", i)]))
    return found


def line_of(text, start):
    return next(line for line in text.split("\n") if line.startswith(start))


def table_under(text, start):
    """The rows of the table whose header line opens with `start`, as cells, the header first."""
    lines = text.split("\n")
    at = next(i for i, line in enumerate(lines) if line.startswith(start))
    return [split_row_cells(line) for k, line in enumerate(lines[at:at + rr.table_run(lines, at)]) if k != 1]


# ---- the way to the typed fields

def test_a_handler_reads_the_typed_fields(sample, monkeypatch):
    def parts(lines, i, env):
        if env.version == 1:
            return None
        inner, count = rr.read_pair(lines, i)
        assert inner
        names = [part["name"] for out in env.typed_task["outputs"] for part in out.get("holds", ())]
        return [lines[i], f"{env.typed_plan['plan_name']} {env.typed_sprint['number']} {env.typed_session['number']}: {names}",
                lines[i + count - 1]], count

    monkeypatch.setitem(sr.KIND_HANDLERS, "task", ([rr.H("<!-- from: parts -->", parts), *sr.TASK],))
    _spec, files = render_2(sample)
    assert dict(pairs_of(files[PARSE]))["parts"] == ["OrchardLedger 1 1: ['## Row Format']"]
    assert dict(pairs_of(files[REPORT]))["parts"] == ["OrchardLedger 1 2: ['## Rows']"]


def test_a_plan_of_version_1_renders_the_same_with_and_without_its_fields(rendered_1):
    files, _rec = sp.render_all(make_spec(), TEMPLATES, fields=make_spec())
    assert files == rendered_1
    assert not any("<!-- from:" in text or "<!-- /from:" in text for text in files.values())


@pytest.fixture(scope="module")
def rendered_1():
    return sp.render_all(make_spec(), TEMPLATES)[0]


def test_an_environment_without_fields_holds_no_typed_object(monkeypatch):
    seen = []
    monkeypatch.setitem(sr.KIND_HANDLERS, "task", ([rr.H(r"\*\*Agent:", lambda lines, i, env: seen.append(env))],))
    sp.render_all(make_spec(), TEMPLATES)
    assert seen and {(e.version, e.typed_plan, e.typed_sprint, e.typed_session, e.typed_task) for e in seen} == {(1, None, None, None, None)}


def test_the_fields_and_the_spec_of_the_caller_stay_as_they_are(sample):
    spec = sample.derived()[0]
    core, before = pf.to_core(spec, sample.root), repr(spec)
    old = repr(core)
    sp.render_all(core, TEMPLATES, project_root=sample.root, fields=spec)
    assert (repr(core), repr(spec)) == (old, before)


def test_only_the_session_of_version_2_of_an_old_plan_keeps_its_pairs(sample):
    late = {**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2}
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    sample.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    _write(sample.root, "src/orchard/ledger.py")
    (sample.root / "docs/parse-notes.md").write_text("## Row Format\n", encoding="utf-8")
    _spec, files = render_2(sample)
    assert {rel.split("/")[-1] for rel, text in files.items() if "<!-- from:" in text} == {
        "QZX-S01-03-Orchestration.md", "QZX-S01-03-Recovery.md", "QZX-S01-03-01-Sonnet-ReportRows.md"}
    rows = table_under(files[SPRINT_PLAN], "| Path | Task |")
    assert [row[3:6] for row in rows if row[1] == "QZX-S01-01-01"] == [["-", "-", "-"]]


def test_the_write_back_finds_each_pair_with_its_table(sample):
    def ask_for_each_section(core):
        optional = sp.optional_headings(TEMPLATES)
        core["optional_sections"] = sorted(optional["master"])
        for sprint in core["sprints"]:
            sprint["optional_sections"] = sorted(optional["sprint"])
            for session in sprint["sessions"]:
                session["optional_sections"] = sorted(optional["orchestration"] | optional["recovery"])
                for task in session["tasks"]:
                    task["optional_sections"] = sorted(optional["task"])

    _spec, files = render_2(sample, ask_for_each_section)
    written, _notes, findings = sp.sprint_writeback(files, "QZX")
    assert findings == []
    for rel, kind in ((MASTER, "master"), (SPRINT_PLAN, "sprint"), (ORCHESTRATION, "orchestration"), (PARSE, "task"),
                      (ORCHESTRATION.replace("Orchestration", "Recovery"), "recovery")):
        body = sp.extract_body(TEMPLATES / sp.TEMPLATE_FILES[kind])
        expected, got = sorted(name for name, _inner in pairs_of(files[rel])), pairs_of(written[rel])
        assert expected and sorted(name for name, _inner in got) == expected, rel
        # A table of the template still stands between its two comments.
        tables = {name for name, inner in pairs_of(body) if name in expected and any(line.startswith("|--") for line in inner)}
        assert {name for name, inner in got if any(line.startswith("|--") for line in inner)} == tables, rel


@pytest.mark.parametrize(("lines", "inner", "count"), [
    (["<!-- from: a -->", "<!-- /from: a -->", "x"], [], 2),
    (["<!-- from: a -->", "```text", "| x |", "```", "> [!gate]", "", "<!-- /from: a -->"], ["```text", "| x |", "```", "> [!gate]", ""], 7),
    (["<!-- from: a -->", "text <!-- /from: a -->", "<!-- /from: a -->"], ["text <!-- /from: a -->"], 3),
])
def test_a_pair_gives_its_lines(lines, inner, count):
    assert rr.read_pair(["before", *lines], 1) == (inner, count)


@pytest.mark.parametrize("lines", [["<!-- from: a -->", "x"], ["<!-- from: a -->", "<!-- /from: ab -->"], ["x"]])
def test_a_pair_without_its_close_is_refused(lines):
    with pytest.raises(ValueError, match=r"from: a|no line"):
        rr.read_pair(lines, 0)


# ---- a Meta plan

def _plan_with_ids(sample):
    """The sample with a task id in each kind of text that the renderer prints. The function returns the sections to print."""
    first, second, third = "QZX-S01-01-01", "QZX-S01-01-02", "QZX-S01-02-01"
    sample.spec["facts"] += [{"id": "loader", "kind": "name", "value": "load_cfg", "from": f"handoff: {first}", "made_by": f"{first} step 1"}]
    sample.spec["items"] += [
        {"id": "D7", "kind": "decision", "statement": f"{first} writes the loader", "reason": f"`{second}` reads it", "reason_from": "own judgment", "tasks": [first]},
        {"id": "R7", "kind": "deferral", "statement": "The totals wait", "reason": "No reader", "owed_to": third, "owed_when": f"{second} is done"}]
    planned = sample.spec["sprints"][0]["sessions"]
    planned[0]["gates"] = [{"id": "G1", "before": first, "hands": f"The costs of {first}", "outcomes": [{"value": "go", "allows": "yes", "then": f"start {first}"}]}]
    planned[0]["objective"] = f"Read the ledger before {third}"
    planned[0]["tasks"][1].update(title=f"Index the rows of {first}", blind_to=first)
    planned[1]["tasks"][0]["depends_on"] = [{"task": second, "why": "The keys"}]
    sample.spec["sprints"][0]["purpose"] = f"{third} reports the rows"
    sample.task["effects"] = [{"step": 1, "kind": "paid", "target": "the press service", "approval": "G1", "cost_expected": "2 USD", "cost_per_launch": "2 USD",
                               "cost_total": "5 USD", "before": [f"rehearsal: {first}"]}]
    sample.task["over_limit"] = [{"what": "task", "choice": "1M", "why": f"{second} needs it whole"}]
    sample.report["steps"][0]["text"] = "Write {fact:loader} and {fact:row_limit}."
    sample.report["steps"][0]["reads"][0]["for"] = f"What {first} wrote"

    def ask(core):
        core["optional_sections"] = core["sprints"][0]["optional_sections"] = ["Contract Keys"]
        for session in core["sprints"][0]["sessions"]:
            session["optional_sections"] = ["User-Action Gate"]
    return ask


def _built(sample, ask):
    """The files of the sample behind the write-back, by their plain names."""
    _spec, files = render_2(sample, ask)
    written, _notes, _findings = sp.sprint_writeback(files, "QZX")
    return written


def test_a_meta_plan_prints_each_task_id_as_its_task_file_does(tmp_path):
    plain, meta = Sample(tmp_path / "plain"), Sample(tmp_path / "meta")
    ask = _plan_with_ids(plain)
    _plan_with_ids(meta)
    make_meta(meta)
    expected, files = _built(plain, ask), pb.meta_tree(_built(meta, ask), "QZX")
    known = {rel.split("/")[-1] for rel in files} | {"QZX-META-S01-02-report.md"}
    for rel, text in files.items():
        assert not {name.rstrip(".") for name in re.findall(r"QZX-META-S\d[\w.-]*", text)} - known, rel
    for rel in (PARSE, INDEX, REPORT):
        assert line_of(files[rel], "**Depends On:**") == line_of(expected[rel], "**Depends On:**")
    assert line_of(files[REPORT], "**Depends On:**") == "**Depends On:** cross-session: QZX-S01-01-02, cross-session: QZX-S01-01-01"
    assert line_of(files[INDEX], "**Blind To:**") == "**Blind To:** QZX-S01-01-01"
    assert table_under(files["QZX-META-Master-Plan.md"], "| Key | Kind |")[1][3:] == ["handoff: QZX-S01-01-01", "QZX-S01-01-01", "QZX-S01-02-01"]


@pytest.mark.parametrize(("text", "printed"), [
    ("QZX-META-S01-02-03, (QZX-META-S01-02) and QZX-META-S1.", "QZX-S01-02-03, (QZX-S01-02) and QZX-S1."),
    *[(text, text) for text in ("Outputs/QZX-META-S01-02-report.md", "QZX-META-S01-02-*.md", "QZX-META-S01-02-03.md", "QZX-META-Master-Plan.md",
                                "OLD-META-S01-02-03", "XQZX-META-S01-02-03", "Outputs/QZX-META-S01-02-03/", "QZX-META-S01-Sprint-Plan")]])
def test_only_an_id_of_the_own_plan_loses_its_mark(text, printed):
    assert rr.printed_ids(text, {"abbrev": "QZX", "meta": True}) == printed
    assert rr.printed_ids(text, {"abbrev": "QZX"}) == text


# ---- the values in the other texts

def test_each_text_that_a_handler_prints_gets_its_values(sample):
    sample.spec["facts"].append({"id": "most", "kind": "value", "value": 9, "from": "assumption"})
    text = "At most {fact:most} files"
    planned = sample.spec["sprints"][0]
    sample.spec.update(resolves=text, token_saver=text)
    planned["purpose"] = planned["sessions"][0]["objective"] = planned["sessions"][0]["tasks"][0]["title"] = text
    planned["sessions"][0]["tasks"][0]["runs_in"] = f"main session, {text}"
    sample.report["steps"][0]["reads"][0]["for"] = text
    sample.task["over_limit"] = [{"what": "task", "choice": "1M", "why": text}]
    _spec, files = render_2(sample)
    assert not [rel for rel, whole in files.items() if "{fact:most}" in whole]
    assert line_of(files[PARSE], "**Token Budget:**").endswith("because: At most 9 files)")
    assert line_of(files[PARSE], "**Runs In:**") == "**Runs In:** main session, At most 9 files"
    assert line_of(files[MASTER], "**Resolves:**") == "**Resolves:** At most 9 files"
    assert "At most 9 files" in files[SPRINT_PLAN] and "At most 9 files" in files[ORCHESTRATION] and "At most 9 files" in files[REPORT]
    planned["sessions"][0]["tasks"][0]["title"] = "{fact:gone}"
    with pytest.raises(ValueError, match="QZX-S01-01-01, `title`: .*fact:gone"):
        render_2(sample)


# ---- each line of a handler stands in a pair

def unpaired(body, handlers):
    """The template lines that a handler matches outside a pair, and the pairs of the handlers that the template lacks."""
    found, name, version_1, started = [], None, False, False
    for line in plain_lines(body):
        if mark := PAIR_RE.fullmatch(line):
            name = None if mark[1] else mark[2]
        elif line.startswith("#"):
            started = started or line.startswith("## ")
            version_1 = "spec version is 1 -->" in line
        elif started and name is None and not version_1 and not line.startswith(">"):
            found += [line for rx, fn in handlers if rx.match(line) and fn is not sr.passthrough]
    names = {name for name, _inner in pairs_of(body)}
    wanted = {m[1] for rx, _fn in handlers if (m := re.match(r"<!-- from: (\S+) -->", rx.pattern))}
    return found + sorted(wanted - names)


def test_both_constants_hold_the_same_kinds():
    assert set(sr.KIND_HANDLERS) == set(sr.TEMPLATE_FILES)
    assert sr.SPRINT_INNER in sr.KIND_HANDLERS["sprint"]


@pytest.mark.parametrize("kind", sorted(sp.TEMPLATE_FILES))
def test_each_line_of_a_handler_stands_in_a_pair(kind):
    body = sp.extract_body(TEMPLATES / sp.TEMPLATE_FILES[kind])
    handlers = [handler for group in sr.KIND_HANDLERS[kind] for handler in group]
    assert unpaired(body, handlers) == []
    # A copy without one pair fails, by the line inside it and by the handler that names it.
    first = body.index("\n## ")
    held = {name for name, inner in pairs_of(body) for line in inner for rx, fn in handlers
            if rx.match(line) and not line.startswith("#") and fn is not sr.passthrough and body.index(f"<!-- from: {name} -->") > first}
    assert held or kind == "signoff"  # version 1 renders no Signoff, so no handler matches a line inside a pair
    for name in held:
        cut = body.replace(f"<!-- from: {name} -->\n", "").replace(f"<!-- /from: {name} -->\n", "")
        assert unpaired(cut, handlers) != [], name
        assert unpaired(cut, [rr.H(f"<!-- from: {name} -->", None)]) == [name]


# ---- one function writes each table row

HEADER = ["ID", "Decision", "Rationale"]


@pytest.mark.parametrize(("cell", "written"), [
    ("PASS|FAIL", r"PASS\|FAIL"), (r"PASS\|FAIL", r"PASS\|FAIL"), ("||", r"\|\|"), ("`a|b`", r"`a\|b`"), ("one\r\ntwo\nthree", "one two three"),
    ("", ""), (7, "7"),
])
def test_a_cell_keeps_the_row_whole(cell, written):
    row = rr.table_row("Decisions", HEADER, ["D1", cell, "why"])
    assert row == f"| D1 | {written} | why |"
    assert len(split_row_cells(row)) == 3


@pytest.mark.parametrize(("cells", "said"), [
    (["D1", "flat"], "'Rationale' has no cell"), (["D1"], "'Decision' has no cell"), ([], "'ID' has no cell"),
    (["D1", "flat", "why", "more"], "'more' has no column"),
])
def test_a_row_with_another_number_of_cells_is_refused(cells, said):
    with pytest.raises(ValueError) as caught:
        rr.table_row("Decisions", HEADER, cells)
    assert "Decisions" in str(caught.value) and said in str(caught.value)
    assert (repr(cells[0]) if cells else "row") in str(caught.value)


def test_a_pipe_in_a_text_moves_no_cell_of_any_table():
    spec, text = make_spec(), "PASS|FAIL\nor open"
    spec["decisions"][0]["decision"] = spec["dependencies"][0]["status"] = text
    spec["decisions"][0]["rationale"] = r"PASS\|FAIL"
    spec["sprints"][0]["purpose"] = spec["sprints"][0]["sessions"][0]["objective"] = text
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    task["title"] = task["required_context"][0]["purpose"] = text
    task["outputs"].append("src/orchard/a|b.py")
    files, _rec = sp.render_all(spec, TEMPLATES)
    decision = table_under(files[MASTER], "| ID | Decision |")
    assert decision[1][1:] == ["PASS|FAIL or open", "PASS|FAIL", "-"]
    seen = 0
    for rel, whole in files.items():
        lines = sp.strip_plain_comments(whole).split("\n")
        for i, line in enumerate(lines):
            if line.startswith("|") and not lines[i - 1].startswith("|"):
                width = len(split_row_cells(line))
                for row in lines[i:i + rr.table_run(lines, i)]:
                    assert len(split_row_cells(row)) == width, (rel, row)
                    seen += "PASS|FAIL or open" in split_row_cells(row) or "ParseRows: PASS|FAIL or open" in split_row_cells(row)
    assert seen >= 6


# ---- one text for each write target

def _entry(**more):
    return {"path": "docs/keys.md", "action": "edit", **more}


@pytest.mark.parametrize(("entry", "text"), [
    ({"path": "docs/keys.md"}, "`docs/keys.md`"),
    (_entry(), "`docs/keys.md` (edit)"),
    (_entry(section="## Keys"), "`docs/keys.md` (edit, section: ## Keys)"),
    (_entry(split=["keys-1.md", "docs/keys-2.md"]), "`docs/keys.md` (edit, split: `docs/keys-1.md`, `docs/keys-2.md`)"),
    (_entry(when="the count is\nabove 9"), "`docs/keys.md` (edit, when: the count is above 9)"),
    (_entry(adds_bytes=400, size_from="docs/parse.md"), "`docs/keys.md` (edit, adds 400 bytes, from “docs/parse.md”)"),
    (_entry(adds_bytes=-40), "`docs/keys.md` (edit, adds -40 bytes)"),
    (_entry(adds_bytes=0), "`docs/keys.md` (edit, adds 0 bytes)"),
    (_entry(adds_bytes="0.6 x docs/parse.md"), "`docs/keys.md` (edit, adds 0.6 x “docs/parse.md”)"),
    (_entry(path="docs/rows/", action="create", endings=[".md", "none"]), "`docs/rows/` (create, files: .md, none)"),
    (_entry(section="## Keys", when="open", adds_bytes=4, size_from="arithmetic"),
     "`docs/keys.md` (edit, section: ## Keys; when: open; adds 4 bytes, from arithmetic)"),
    # Bold marks go. A recursive glob and a `**name` stay.
    (_entry(section="**Keys** of load(**options)"), "`docs/keys.md` (edit, section: Keys of load[**options])"),
    (_entry(section="the tables / e.g. the rows"), "`docs/keys.md` (edit, section: the “tables/e.g”. the rows)"),
    # What a reader of the plan would take for another path, a second bracket or the end of the path.
    (_entry(section="parse_rows(text)"), "`docs/keys.md` (edit, section: parse_rows[text])"),
    (_entry(section="## Keys — old", when="`docs/a.md` / b exists"), "`docs/keys.md` (edit, section: ## Keys - old; when: “docs/a.md”/b exists)"),
])
def test_the_text_of_a_write_target(entry, text):
    assert rr.output_text(entry) == text


@pytest.mark.parametrize("more", [
    {"section": "parse_rows(text) -- old §4"}, {"when": "docs/a.md lines 3-9 exist, or docs/new/ does"},
    {"adds_bytes": 9, "size_from": "`docs/b.md`: 3 rows"}, {"section": ")(", "when": "x (y"},
    *[{key: value} for key, value in itertools.product(("section", "when"), (
        "§4 Keys", "§ §4", "-- old", "— old", "-- — old", "(old) keys", ")", "[old]", "`docs/a.md`", "docs/a.md", "/ x", "x /", "/", "a file matches src/**/*.py", "load(**options)", "**/rows/*.md", "a / , b", "docs/new/",
        "lines 3-9", "line 3 – 9", "<docs/a.md>", "'docs/a.md'", "**docs/a.md**", "**§4 Keys**", "the '3'/", "x /: y", "x / * y", ", docs/a.md", "; docs/new/", ":12", "## Keys",
        "the tables / e.g. the rows", "the tables / i.e. the rows", "a / b / e.g. c", "and / ... more", "`docs/a.md` / e.g. b", "e.g. / docs/a.md", "docs/a.md / docs/b.md"))],
    {"adds_bytes": 9, "size_from": "§4 of docs/b.md"}, {"adds_bytes": 9, "size_from": "-- docs/b.md"},
])
def test_no_reader_takes_the_text_for_another_path(more, tmp_path):
    text = rr.output_text(_entry(**more))
    line = f"**Output:** {text}, and `docs/z.md` (edit)"
    assert dp.output_paths(line) == dp.write_targets(line) == {"docs/keys.md", "docs/z.md"}
    assert not [path for path in dp.bare_path_tokens(text) if path.endswith((".md", "/"))]
    assert rr.role_spellings(rr._clean_file_cell(text), tmp_path)[-1] == "docs/keys.md"
    # The Sprint Plan and the Master Plan read the row under one key, so the file counts once.
    assert rr._clean_file_cell(text).startswith("docs/keys.md (edit") and rr._clean_file_cell(text).endswith(")")


@pytest.mark.parametrize(("typed", "told"), [
    ("[the guide](docs/orchard-guide.md) asks for it", "the guide at “docs/orchard-guide.md” asks for it"), ("{link:docs/orchard-guide.md} is open", "“docs/orchard-guide.md” is open"),
    ("[`docs/a.md`](docs/a.md) is open", "“docs/a.md” is open"), ("[the page](https://example.org/a.md) is up", "the page at “https://example.org/a.md” is up"),
    ("rows[0](x) is open", "rows[0][x] is open"), ('[a](docs/a.md "the (one)") is open', "a at “docs/a.md” is open"), ("[a](#rows) is open", "a is open")])
def test_a_link_in_the_text_of_a_write_target_stands_in_words(sample, typed, told):
    out = sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]
    out.update(when=typed, section=typed)
    files = render_2(sample)[1]
    wanted = f"section: {told}; when: {told}; adds 400 bytes"
    assert wanted in line_of(files[INDEX], "**Output:**") and wanted in table_under(files[MASTER], "| Sprint | Write-set |")[1][1]
    assert rr.output_text(_entry(when=typed)) == f"`docs/keys.md` (edit, when: {told})"


def _change_outputs(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0].update(
        section="## Keys | Order (old) — kept", when="the count of {fact:row_size} is open")


def test_each_surface_prints_the_same_text(sample):
    _change_outputs(sample)
    sample.spec["sprints"][0]["sessions"][0]["mode"] = "DELEGATED"  # only such a session has the table of the layers
    spec, files = render_2(sample)
    parse = spec["sprints"][0]["sessions"][0]["tasks"][0]
    grown = [out["adds_bytes"] for out in parse["outputs"]]
    texts = [line_of(files[PARSE], "**Output:**").removeprefix("**Output:** "), line_of(files[INDEX], "**Output:**").removeprefix("**Output:** ")]
    assert texts[0].startswith(f"`src/orchard/parse.py` (create, adds {grown[0]} bytes, from ")
    assert "section: ## Keys | Order [old] - kept; when: the count of " in texts[1] and "{fact:" not in texts[1]
    assert texts[1].endswith("adds 400 bytes, from fact row_size)")
    rows = table_under(files[SPRINT_PLAN], "| Path | Task |")
    assert ", and ".join(row[0] for row in rows if row[1] == "QZX-S01-01-01") == texts[0]
    own = next(row for row in rows if row[1] == "QZX-S01-01-02")
    assert (own[0], own[3:6]) == (texts[1], ["edit", "## Keys | Order (old) — kept", "400 bytes"])
    targets = {row[1]: row[2] for row in table_under(files[ORCHESTRATION], "| Layer | Members |")[1:]}
    assert targets == {"{1}": texts[0].replace(", and ", ", "), "{2}": texts[1]}
    cell = next(row[1] for row in table_under(files[MASTER], "| Sprint | Write-set |") if row[0] == "Sprint-01")
    assert cell == ", ".join([texts[0].replace(", and ", ", "), texts[1]])


def _check_59(folder):
    run = subprocess.run([sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), "--no-execute", "--checks", "59", str(folder)],
                         capture_output=True, text=True, encoding="utf-8", check=False)
    assert run.returncode in (0, 1), run.stderr
    return [line for line in run.stdout.split("\n") if re.match(r"\[\w+\] Check 59:", line)]


def test_the_check_of_the_write_surfaces_finds_nothing(sample):
    _change_outputs(sample)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1].update(split=["parse-1.md", "parse-2.md"])
    _spec, files = render_2(sample)
    sp.write_tree(files, sample.root / PLAN)
    assert "split: `docs/parse-1.md`, `docs/parse-2.md`" in files[PARSE]
    assert _check_59(sample.root / PLAN) == []
    task = sample.root / PLAN / INDEX
    task.write_text(files[INDEX].replace("(edit, section: ", "(edit, only: "), encoding="utf-8")
    assert len(_check_59(sample.root / PLAN)) == 1


def test_a_typed_action_gives_the_role_and_the_disk_only_an_old_one(tmp_path):
    sprint = make_spec()["sprints"][0]
    session = sprint["sessions"][0]
    _write(tmp_path, "docs/there.md")

    def role(path, **more):
        return rr.role_for(path, {"outputs": [{"path": path, **more} if more else path]}, sprint, session, tmp_path)

    assert [role("docs/there.md"), role("docs/absent.md")] == ["EDIT", "CREATE"]
    for path in ("docs/there.md", "docs/absent.md"):
        assert [role(path, action=a) for a in ("create", "edit", "delete", "move")] == ["CREATE", "EDIT", "EDIT", "CREATE"]


@pytest.mark.parametrize(("path", "role"), [
    ("docs/rows/new.md", "CREATE"), ("docs/rows/deep/old.md", "CREATE"), ("docs/rows/deep/kept/a.md", "EDIT"), ("docs/rows/a.md", "EDIT"),
    ("docs/rows/", "EDIT"), ("docs/a.md", "READ")])
def test_the_nearest_output_gives_the_role(tmp_path, path, role):
    sprint = make_spec()["sprints"][0]
    outs = [{"path": "docs/rows/", "action": "edit"}, {"path": "docs/rows/new.md", "action": "create"}, {"path": "docs/rows/deep", "action": "create"},
            {"path": "docs/rows/deep/kept/", "action": "edit"}]
    for order in itertools.permutations(outs):
        assert rr.role_for(path, {"outputs": order}, sprint, sprint["sessions"][0], tmp_path) == role


def test_a_created_file_that_stands_on_disk_stays_a_created_one(sample):
    _write(sample.root, "src/orchard/parse.py", "docs/parse-notes.md")
    _spec, files = render_2(sample)
    assert {row[2].split()[0] for row in table_under(files[SPRINT_PLAN], "| Path | Task |") if row[1] == "QZX-S01-01-01"} == {"CREATE"}


@pytest.mark.parametrize(("choice", "printed"), [("1M", "1M (cost)"), ("paged read", "paged-read (read)"), ("split", "split")])
def test_the_header_names_the_choice_of_a_task_over_its_limit(sample, choice, printed):
    sample.task["over_limit"] = [{"what": "docs/orchard-guide.md", "choice": "split", "why": "Not the task"},
                                 {"what": "task", "choice": choice, "why": "One\nlong read"}]
    _spec, files = render_2(sample)
    estimate = re.search(r"~([\d.]+)K", line_of(files[PARSE], "**Estimated Tokens:**"))[1]
    assert line_of(files[PARSE], "**Token Budget:**") == f"**Token Budget:** ~{estimate}K (exception: {printed}, because: One long read)"
    assert "**Token Budget:**" not in files[INDEX]


def test_a_plain_spec_that_differs_from_its_fields_is_refused(sample):
    spec = sample.derived()[0]
    core = pf.to_core(spec, sample.root)
    core["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].pop()
    with pytest.raises(ValueError, match=r"QZX-S01-01-01.*outputs"):
        sp.render_all(core, TEMPLATES, project_root=sample.root, fields=spec)


# ---- the one text of an item

def _with_items(sample, *items):
    sample.spec["items"] += [{"tasks": ["QZX-S01-01-01"], **item} for item in items]
    return sample.derived()[0]


def test_a_text_that_names_a_decision_gets_what_the_plan_says_about_it(sample):
    plan = _with_items(sample, {"id": "D9", "kind": "decision", "statement": "Each writer locks the ledger first", "reason": "Two writers lost rows",
                                "reason_from": "own judgment"})
    assert rr.item_text("D9", plan) == "Each writer locks the ledger first. Reason: Two writers lost rows."


def test_the_text_of_an_item_keeps_its_exception_and_its_fallback(sample):
    plan = _with_items(
        sample, {"id": "D9", "kind": "decision", "statement": "Each writer locks the ledger,\nexcept the loader.", "reason": "It runs alone!"},
        {"id": "Q1", "kind": "question", "statement": "Which order do the keys take?", "decider": "user", "default": "The file order", "settled_by": "G1"},
        {"id": "Q2", "kind": "question", "statement": "Who reads it?", "decider": "owner", "default": "Nobody", "answer": "The owner"})
    assert rr.item_text("D9", plan) == "Each writer locks the ledger, except the loader. Reason: It runs alone!"
    assert rr.item_text("Q1", plan) == "Which order do the keys take? Until it is settled: The file order."
    assert rr.item_text("Q2", plan) == "Who reads it? Answer: The owner."
    assert rr.item_text("R1", plan) == "No module writes the ledger."


def test_the_text_of_an_item_holds_the_value_of_each_fact(sample):
    sample.spec["facts"].append({"id": "limit", "kind": "value", "value": 40, "from": "assumption"})
    plan = _with_items(sample, {"id": "R5", "kind": "rule", "statement": "At most {fact:limit} rows in {{braces}}"},
                       {"id": "R6", "kind": "rule", "statement": "At most {fact:absent} rows"},
                       {"id": "R7", "kind": "rule", "source": {"path": "docs/orchard-guide.md", "part": '"A crate takes two lines"'}})
    before = repr(plan)
    assert rr.item_text("R5", plan, sample.root) == "At most 40 rows in {braces}"
    assert rr.item_text("S01-01.N1", plan) == "The notes state the key order."
    assert rr.item_text("R7", plan) == "A crate takes two lines"
    with pytest.raises(ValueError, match=r"item R6, `statement`: \{fact:absent\} names nothing"):
        rr.item_text("R6", plan)
    assert repr(plan) == before


@pytest.mark.parametrize("name", ["D99", "d1", "", None])
def test_an_unknown_item_is_refused(sample, name):
    with pytest.raises(ValueError, match=r"`items`.*Give the id of an item") as caught:
        rr.item_text(name, sample.derived()[0])
    assert repr(name) in str(caught.value)


def test_an_item_that_says_nothing_is_refused(sample):
    plan = _with_items(sample, {"id": "R8", "kind": "rule", "statement": " "})
    with pytest.raises(ValueError, match=r"item R8, `statement`: "):
        rr.item_text("R8", plan)
