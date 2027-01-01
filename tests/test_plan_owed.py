"""Tests for scripts/plan_owed.py: the missing fields and the open questions that keys, lint and build print for a plan of version 2."""

import contextlib
import copy
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_build as pb
import plan_fields as pf
import plan_fields_command as fc
import plan_owed as po
import scaffold_plan as sp
from test_plan_fields_command import Fields, copied
from test_typed_build import (
    ANSWERS,
    CONFIG,
    MASTER,
    Plan,
    answers_of,
    built_line,
    late_session,
    lints,
    version_1,
)

FILE = "QZX-fields-S01-02.json"
PROJECT = CONFIG + "plan_checks:\n  - id: harvest-month\n    kind: question\n    words: \"Which month does this plan serve?\"\n    bad: \"TBD\"\n    good: \"The month of May\"\n"


@pytest.fixture
def plan(tmp_path, capsys):
    return Plan(tmp_path, capsys)


class Printed:
    """What `capsys` does, for a fixture of the module: the text goes to a stream of its own."""

    def readouterr(self):
        held = sys.stdout.getvalue() if isinstance(sys.stdout, io.StringIO) else ""
        if held:
            sys.stdout.truncate(0)
            sys.stdout.seek(0)
        return type("Text", (), {"out": held})


def starts(lines, word):
    return [line for line in lines if line.startswith(word)]


# ---------------------------------------------------------------- the missing fields

def test_a_missing_field_is_an_error_text_that_a_copy_keeps(plan):
    del plan.report["criteria"][0]["checks"][0]["expect"]
    errors = sp.lint_spec(plan.merged(), sp.DEFAULT_TEMPLATES, plan.root, config=plan.config)
    [field] = [error for error in errors if isinstance(error, po.MissingField)]
    assert field == "sprint[0].session[1].task[0].criteria[0].checks[0]: missing required key 'expect'"
    assert (field.session, field.path) == ("S01-02", "task[0].criteria[0].checks[0].expect") and "non-empty" in field.need
    assert vars(copy.deepcopy(field)) == vars(field)


@pytest.mark.parametrize("change", [
    lambda plan: plan.spec["sprints"][0]["sessions"][1].pop("objective"), lambda plan: plan.spec["sprints"][0]["sessions"][1]["tasks"][0].pop("agent"),
    lambda plan: plan.spec["sprints"][0]["sessions"][0]["tasks"][1].update(depends_on=[{"task": "QZX-S01-01-01"}]),
    lambda plan: plan.spec["items"][0].pop("statement"),
], ids=["session", "task", "edge", "item"])
def test_an_absent_key_of_the_planner_stays_an_error(plan, change):
    change(plan)
    code, lines = plan.run("lint")
    assert code == 2 and any("missing required key" in line for line in lints(lines)) and not starts(lines, "FIELDS-MISSING")


def test_a_fact_of_a_fields_file_has_its_place_in_that_file(plan):
    del plan.files["S01-02"]["facts"][0]["value"]
    code, lines = plan.run("lint")
    [line] = starts(lines, "FIELDS-MISSING")
    assert code == 1 and line.startswith("FIELDS-MISSING: S01-02 facts[0].value: a string, a number or a list of them (owed when ")


@pytest.mark.parametrize("change", [lambda row: row.pop("checks"), lambda row: row.update(checks=[])], ids=["absent", "empty"])
def test_a_task_without_a_typed_check_is_missing_one(plan, change):
    plan.fill()
    plan.answer()
    assert plan.run("lint")[0] == 0
    change(plan.report["criteria"][0])
    code, lines = plan.run("lint")
    assert code == 1 and lints(lines) == [], lints(lines)
    assert starts(lines, "FIELDS-MISSING") == ["FIELDS-MISSING: S01-02 task[0].criteria[0].checks: a list with at least one check"]
    assert "session=S01-01 keys_missing=0 errors=0 asks_open=0" in lines
    assert lines[-1].startswith("session=S01-02 keys_missing=1 errors=0 asks_open=")
    code, lines = plan.run("build")
    assert code == 2 and any("missing required key 'checks'" in line for line in lints(lines)) and not plan.out.exists()


def test_a_session_prints_twenty_missing_fields_and_counts_them_all(plan):
    plan.fill()
    check = plan.report["criteria"][0]["checks"][0]
    plan.report["criteria"][0]["checks"] = [{key: value for key, value in check.items() if key != "fails_on"} for _k in range(21)]
    code, lines = plan.run("lint")
    rows = starts(lines, "FIELDS-MISSING")
    assert code == 1 and len(rows) == 21 and rows[-1] == "FIELDS-MISSING: S01-02 +1 more"
    assert lines[-1].startswith("session=S01-02 keys_missing=21 errors=0 ")


def test_a_wrong_form_is_no_missing_field(plan):
    plan.report["criteria"][0]["checks"] = "none"
    code, lines = plan.run("lint")
    assert code == 2 and any("'checks' must be a list of objects" in line for line in lints(lines)) and not starts(lines, "FIELDS-MISSING")


def test_a_refused_lint_still_prints_the_missing_fields(plan):
    del plan.report["criteria"]
    plan.task["steps"] = 5
    code, lines = plan.run("lint")
    assert code == 2 and starts(lines, "FIELDS-MISSING: S01-02 task[0].criteria: ")
    assert lines[-1] == f"REFUSED: {len(lints(lines))} spec lint error(s). Fix: correct the spec or the fields file, then re-run this command."


def without(plan, *names):
    plan.store()
    for name in names:
        (plan.bodies / f"QZX-fields-{name}.json").unlink()
        del plan.files[name]


def test_keys_names_the_owed_fields_before_a_fields_file_exists(plan):
    without(plan, "S01-01", "S01-02")
    code, lines = plan.run("keys")
    assert lints(lines) == [] and code == 2  # the questions of the spec
    at = lines.index(next(line for line in lines if line.startswith("doc S01-02-01 ")))
    [line] = [line for line in lines[at:] if line.startswith("  fields=")][:1]
    assert line == f"  fields={FILE} owed=outputs[0].adds_bytes,outputs[0].holds,steps,criteria"
    assert lines[-1].startswith("fill_markers=") and lines[-2].startswith("plan_size ")


def test_keys_names_no_owed_field_of_a_whole_task(plan):
    _code, lines = plan.run("keys", "--session", "S01-02")
    assert f"  fields={FILE} owed=none" in lines and len([line for line in lines if line.startswith("  fields=")]) == 1


def test_lint_counts_a_missing_file_and_its_fields_and_no_error_that_rests_on_it(plan):
    plan.fill()
    without(plan, "S01-02")
    code, lines = plan.run("lint")
    rows = starts(lines, "FIELDS-MISSING")
    assert code == 1 and lints(lines) == [] and rows[0].startswith(f"FIELDS-MISSING: S01-02 {FILE}: this file is missing from ")
    assert len(rows) == 5 and not [row for row in rows if "S01-01" in row]
    assert any("error(s) that rest on the missing fields of S01-02 are left out" in line for line in starts(lines, "NOTE"))


@pytest.mark.parametrize("other", ["{", '{"tasks": [{"number": 1}]}', '{"tasks": 5, "notes": 1}', None], ids=["broken", "half", "wrong", "absent"])
@pytest.mark.parametrize("name", ["S01-01", "S01-02"])
def test_another_session_never_fails_the_author_of_one(plan, name, other):
    plan.fill()
    plan.answer()
    left = "S01-02" if name == "S01-01" else "S01-01"
    if other is None:
        without(plan, left)
    else:
        plan.files[left] = other
    code, lines = plan.run("lint", "--session", name)
    assert (code, lines[-1]) == (0, f"session={name} keys_missing=0 errors=0 asks_open=0"), "\n".join(lines)
    assert not [line for line in lines if line.startswith("session=") and left in line]
    assert plan.run("lint")[0] != 0


def test_a_file_that_nobody_can_read_owes_no_field(plan):
    plan.files["S01-02"] = "{"
    code, lines = plan.run("lint")
    assert code == 2 and len(lints(lines)) == 1 and f"{FILE}: cannot read this file" in lints(lines)[0] and not starts(lines, "FIELDS-MISSING")


@pytest.mark.parametrize("command", ["keys", "lint"])
def test_an_unknown_session_is_refused_as_before(plan, command):
    code, lines = plan.run(command, "--session", "S09-09")
    assert code == 2 and lines[-1] == "REFUSED: session S09-09 is not in the spec. Fix: pass a session such as S01-01."


@pytest.mark.parametrize("task", ["task", "index", "report"])
def test_no_absent_field_of_a_task_stops_the_render(plan, task):
    plan.fill()
    entry = getattr(plan, task)
    for key in [key for key in entry if key not in ("number", "outputs")]:
        held = entry.pop(key)
        code, lines = plan.run("lint")
        assert lines[-1].startswith("session=S01-02 ") or lints(lines), (key, lines[-3:])
        assert code in (1, 2), key
        entry[key] = held


# ---------------------------------------------------------------- a missing field below a list

OWNER = "docs/orchard-guide.md ## Ledger"
RECORDS = ("missing: run it again; empty: run it again; double: keep the first; wrong version: drop it; not exercised: run it again; "
           "wrong setting: drop it, the header shows it")


def _outcomes(first, *others):
    return [{"value": "PASS", "then": first}, *({"value": word, "then": "stop, and ask the owner"} for word in others)]


def enrich(plan):
    """Give the report task and its session an entry of nearly each kind. The plan keeps every rule of the lint."""
    words = ("FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")
    held, task, session = plan.files["S01-02"], plan.report, plan.spec["sprints"][0]["sessions"][1]
    chart = plan.root / "planwise/Plans/ChartPlan"
    chart.mkdir(parents=True)
    (chart / "CHP-Master-Plan.md").write_text("# Master Plan: ChartPlan\n\n**Status:** PLANNED\n", encoding="utf-8")
    (plan.root / "tools").mkdir()
    (plan.root / "tools/scale.sh").write_text("echo 1\n", encoding="utf-8")
    session.update(mode="DELEGATED", mode_reason="The answers stay hidden", gates=[{
        "id": "G1", "before": "QZX-S01-02-01", "hands": "docs/orchard-guide.md",
        "outcomes": [{"value": "go", "allows": "yes", "then": "QZX-S01-02-01 starts"}, {"value": "wait", "allows": "no", "then": "stop"}]}])
    held["facts"] += [
        {"id": "verdict_words", "kind": "words", "from": "assumption", "outcomes": _outcomes("stop, and ask the owner", *words)},
        {"id": "row_form", "kind": "pattern", "value": "a.c", "from": "assumption", "matches": "abc", "matches_not": "xyz"},
        {"id": "note_lines", "kind": "measured", "command": "wc -l docs/orchard-guide.md", "counted": "number: the lines of the guide", "on_drift": "substitute"}]
    held["items"] += [
        {"id": "Q1", "kind": "question", "statement": "Which order do the rows have?", "tasks": ["QZX-S01-02-01"], "decider": "The owner",
         "default": "The file order", "answer": "The file order"},
        {"id": "D2", "kind": "decision", "statement": "The report has one table.", "reason": "One reader", "reason_from": "own judgment", "tasks": ["QZX-S01-02-01"]},
        {"id": "X1", "kind": "deferral", "statement": "The chart comes later.", "reason": "No data yet", "reason_from": "own judgment", "owed_to": "ChartPlan",
         "owed_when": {"command": "test -f docs/chart.md", "expect": ["exit 0"]}},
        {"id": "R2", "kind": "rule", "statement": "No report names a price.",
         "check": {"command": "grep -rc price src", "expect": ["= 0"], "fails_on": "a price", "fails_with": "1"}},
        {"id": "N3", "kind": "requirement", "source": {"path": "docs/orchard-guide.md", "part": "A crate takes a line."}, "tasks": ["QZX-S01-02-01"]}]
    first, output, criterion = task["steps"][0], task["outputs"][0], task["criteria"][0]
    first["covers"] += ["Q1", "D2", "N3"]
    first["text"] += " Keep the form {fact:row_form} and the size {fact:note_lines}."
    task["steps"] += [
        {"text": "Check the report.", "checks": ["C1"], "if_fails": "Report the row",
         "runs": [{"command": "wc -l Outputs/report.md", "expect": ["= 20"], "expect_from": OWNER, "tool": "wc 9", "minutes": 1}],
         "reads": [{"path": "docs/orchard-guide.md", "part": "## Ledger", "for": "The words", "only_if": ["the report is long"]}]},
        {"text": "Start the scale.", "runs": [{"command": "bash tools/scale.sh", "minutes": 2, "times": 1}], "if_fails": "Report the scale"}]
    output["holds"][0]["criterion"] = "C1"
    output["holds"] += [{"name": "row verdict", "kind": "status", "from": "step 1", "criterion": "C1"},
                        {"name": "Amount", "kind": "column", "from": "step 1", "criterion": "C1"}]
    output.update(rows=["Amount: >= 1"], cap="4000 bytes", size_from=OWNER)
    criterion.update(id="C1", outcomes=_outcomes("this task ends", *words))
    task["criteria"] += [
        {"text": "The guide is counted once.", "outcomes": _outcomes("this task ends", "FAIL"),
         "checks": [{"command": "wc -l docs/orchard-guide.md", "expect": ["= 5"], "tool": "wc 9", "expect_from": OWNER, "fails_on": "an empty guide",
                     "fails_with": "0", "proves": ["Outputs/report.md"], "record_rule": RECORDS, "repeats": 3}]},
        {"text": "The report reads well.", "items": ["one", "two"],
         "checks": [{"method": "Visit each item of the report", "reads": ["Outputs/report.md"], "expect": ["seen \"a table\""], "fails_on": "an empty report",
                     "fails_with": "no table"}]}]
    task.update(
        claims=[{"kind": "figure", "statement": "The notes are short.", "command": "wc -l docs/parse-notes.md", "counted": "lines of the notes", "tool": "wc 9",
                 "on_drift": "halt because the size moves"},
                {"kind": "quote", "statement": "A crate takes a line.", "source": {"path": "docs/orchard-guide.md", "part": "## Ledger"}, "commit": "abc1234",
                 "date": "2030-01-02"},
                {"kind": "behavior", "statement": "The owner reads it.", "unverified": "nobody can ask now"}],
        changes=[{"kind": "change text", "old": "Keys", "new": "All keys", "search": "Keys", "home": ["Outputs/report.md"], "step": 1, "criterion": "C1"}],
        effects=[{"step": 2, "kind": "delete", "target": "build/old.txt", "undo": "touch build/old.txt", "log": "docs/log.md", "control": "ls build"},
                 {"step": 3, "kind": "live", "target": "the scale", "approval": "G1", "cost_expected": "2 USD", "cost_per_launch": "2 USD", "cost_total": "4 USD",
                  "before": ["review: none, the owner wrote it", "rehearsal: none, the scale is free", "condition: `test -f tools/scale.sh` expect exit 0"]}],
        verdicts=[{"name": "row verdict", "words": "{fact:verdict_words}", "evidence": ["Outputs/report.md"], "recompute": "grep -c PASS Outputs/report.md",
                   "controls": [{"item": "row one", "answer": "PASS"}, {"item": "row two", "answer": "FAIL"}]}],
        untouched=[{"path": "docs/orchard-guide.md", "why": "The guide is the source"}],
        takes=[{"kind": "temp name", "name": "build/tmp-report", "freed_in": 2}], stops=[{"after_step": 1, "leaves": "the report without a check"}])


def enrich_more(plan):
    """The kinds that the rules of the lint keep out of one task. Only the render sees this plan."""
    held, task = plan.files["S01-02"], plan.report
    cases = [{"given": "a | b", "kind": "works", "result": "one row", "test": "tests/test_parse.py::test_row"}]
    path = {"path": "src/orchard/index.py"}
    plan.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({**path, "action": "edit"})
    plan.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]["when"] = "the guide has rows"
    task["outputs"].append({**path, "adds_bytes": 40, "size_from": OWNER})
    task["steps"][0]["text"] += " See {claim:K1}."
    task["steps"][1]["number"] = 2
    task["steps"][0]["reads"][0]["if_absent"] = "stop, and say so"
    task["criteria"][0]["checks"][0]["id"] = "C1.1"
    task["steps"][1]["checks"].append("C1.1")
    task["claims"][0]["id"] = "K1"
    task["claims"].append({"kind": "behavior", "statement": "The guide has rows.", "source": {"path": "docs/orchard-guide.md", "part": "## Ledger"}, "commit": "abc1234",
                           "date": "2030-01-02"})
    task["criteria"].append({"text": "Each row stands there.", "items_from": "docs/orchard-guide.md",
                             "checks": [{"method": "Compare", "reads": ["Outputs/report.md"], "expect": ["same as items"], "fails_on": "today"}]})
    task["changes"] += [
        {"kind": "add", "new": "report_rows(rows)", "after": "index_rows", "home": ["src/orchard/index.py"], "step": 1, "criterion": "C1", "wired_at": ["src/orchard/index.py index_rows"],
         "cases": copy.deepcopy(cases)},
        {"kind": "repair", "defect": "It drops a row", "old": "sorted", "new": "sorted_rows", "search": "sorted", "home": ["src/orchard/index.py"], "step": 1, "criterion": "C1",
         "cases": copy.deepcopy(cases)},
        {"kind": "remove", "old": "parse_rows", "search": "parse_rows", "keeps": ["index_rows"], "keeps_from": "docs/orchard-guide.md", "home": ["src/orchard/index.py"], "step": 1,
         "criterion": "C1"}]
    task["over_limit"] = [{"what": "Outputs/report.md", "choice": "one file", "why": "One reader"}]
    task["omit_sections"] = [{"name": "Change-Surface Census", "reason": "No signature moves"}]
    task["answers"].append({"ask": "typed-copy:7ac6ba46268e", "about": "steps[0].text", "answer": "dismiss", "reason": "One owner"})
    held["facts"].append({"id": "tally", "kind": "handoff", "made_by": "QZX-S01-02-01", "command": "wc -l Outputs/report.md", "counted": "number: the rows"})
    held["items"] += [
        {"id": "F1", "kind": "deferral", "finding": "The first review", "statement": "The rows are slow.", "reason": "No data", "reason_from": "own judgment", "owed_to": "ChartPlan",
         "owed_when": "The chart exists", "shown_by": "row_limit", "remedy_changes": ["src/orchard/index.py"]},
        {"id": "Q2", "kind": "question", "statement": "Who reads it?", "tasks": ["QZX-S01-02-01"], "decider": "The owner", "default": "Nobody",
         "settled_by": "QZX-S01-02-01"}]


def owed_keys():
    """{(kind, key)} of each nested field that `SCHEMA_2` owes by a condition of code, and that the author of a session types."""
    typed = {kind: tuple(keys) for kind, keys in pf.AUTHOR_KEYS.items()}
    kinds, open_kinds = set(), [("task", key) for key in typed["task"]] + [("output", key) for key in typed["output"]] + [("", "fact"), ("", "item")]
    while open_kinds:
        kind, key = open_kinds.pop()
        form = f"[{key}]" if not kind else sp.SCHEMA_2[kind][key][0]
        below = re.search(r"[\[{](.+)[\]}]", form) if isinstance(form, str) else None
        if below and below[1] not in kinds:
            kinds.add(below[1])
            open_kinds += [(below[1], name) for name in sp.SCHEMA_2[below[1]]]
    rows = [(kind, key) for kind in sorted(kinds) for key in sp.SCHEMA_2[kind]] + [(kind, key) for kind, keys in typed.items() for key in keys]
    return [(kind, key) for kind, key in rows if any(clause == sp.ALWAYS or isinstance(clause, sp.When) for clause in sp.SCHEMA_2[kind][key][1:])
            and (kind, key) not in {("fact", "id"), ("item", "id")}]  # no reader can tell the session of an entry without an id


def objects(fields):
    """(kind, object) for each typed object of the second session in the merged fields."""
    def below(kind, value):
        yield kind, value
        for key, held in value.items():
            form = sp.SCHEMA_2[kind].get(key, (None,))[0]
            if found := re.search(r"[\[{](.+)[\]}]", form) if isinstance(form, str) else None:
                for one in held if isinstance(held, list) else [held]:
                    if isinstance(one, dict):
                        yield from below(found[1], one)
    rows = [("task", task) for task in fields["sprints"][0]["sessions"][1]["tasks"]]
    for kind in ("fact", "item"):
        rows += [(kind, row) for row in fields[f"{kind}s"] if row["id"].startswith("S01-02.")]
    for kind, row in rows:
        yield from below(kind, row)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """One built plan with a rich second session, which each test copies."""
    folder = tmp_path_factory.mktemp("owed")
    one = Fields(folder, Printed())
    enrich(one)
    one.answer_all()
    one.fill()
    with contextlib.redirect_stdout(io.StringIO()):
        assert built_line(one.run("build")[1]).startswith("built ")
        assert one.fields()[0] == 0
    return folder


@pytest.fixture
def rich(built, tmp_path, capsys):
    one = copied(built, tmp_path, capsys)
    one.renews = False  # an answer that follows the texts would change with each field
    return one


def rendered(plan, fields):
    """The files that the renderers give for merged fields, whatever the rules of the lint say about them, and the missing fields."""
    with contextlib.suppress(*sp.SPEC_VALUE_ERRORS):  # a reader may stop at the missing field, and the lint names it
        pf.derive(fields, plan.root, [], config=plan.config)
    lacks = [error for error in sp.lint_spec(fields, sp.DEFAULT_TEMPLATES, plan.root, config=plan.config) if isinstance(error, po.MissingField)]
    skeleton, _filled, _notes, errors = fc.render_plan(fields, plan.out, {}, templates=sp.DEFAULT_TEMPLATES, project_root=plan.root, config=plan.config, lacks=lacks)
    assert errors == []
    assert po.NEUTRAL not in json.dumps(fields)
    return skeleton, lacks


@pytest.fixture
def one_git(monkeypatch):
    """Each question to git once, because no file changes between two renders."""
    real, held = subprocess.run, {}

    def run(args, **more):
        key = repr((args, sorted(more.items(), key=lambda one: one[0])))
        if key not in held:
            held[key] = real(args, **more)
        return held[key]
    monkeypatch.setattr(subprocess, "run", run)


KEYS = owed_keys()


@pytest.mark.parametrize("kind", list(dict.fromkeys(kind for kind, _key in KEYS)))
def test_no_owed_field_of_the_schema_stops_the_render(plan, one_git, kind):
    enrich(plan)
    enrich_more(plan)
    plan.config["repos"] = [{"path": ".", "paid": ["tools/scale.sh"]}]  # a paid program owes an effect
    merged, faults = plan.load()
    assert faults == []
    keys, lost = [key for one, key in KEYS if one == kind], []
    for key in keys:
        for at in range(len(list(objects(merged)))):
            fields = copy.deepcopy(merged)
            one, row = list(objects(fields))[at]
            if one != kind or key not in row:
                continue
            del row[key]
            if any(isinstance(error, po.MissingField) and error.path.endswith(f".{key}") for error in lint_alone(plan, fields)):
                files, _lacks = rendered(plan, fields)
                assert not [rel for rel, text in files.items() if "Session-01" in rel and po.NEUTRAL in text], key
                break
        else:
            lost.append(key)
    assert lost == []
    fields = copy.deepcopy(merged)
    for one, row in list(objects(fields)):  # each of them at once, in each object of the kind
        for key in keys if one == kind else ():
            row.pop(key, None)
    rendered(plan, fields)


def lint_alone(plan, fields):
    return sp.lint_spec(copy.deepcopy(fields), sp.DEFAULT_TEMPLATES, plan.root, config=plan.config)


def _pop(*places):
    def change(plan):
        for place in places:
            *steps, key = place
            value = plan.files["S01-02"]
            for step in steps:
                value = value[step]
            del value[key]
    return change


STEP, CRITERION = ("tasks", 0, "steps", 0), ("tasks", 0, "criteria", 0)


@pytest.mark.parametrize(("change", "owed"), [
    (_pop((*STEP, "text")), "steps[0].text"), (_pop((*CRITERION, "text")), "criteria[0].text"),
    (_pop((*CRITERION, "checks", 0, "command")), "criteria[0].checks[0].command,criteria[0].checks[0].method"),
    (_pop((*CRITERION, "text"), (*STEP, "text"), (*STEP, "reads", 0, "path")), "steps[0].text,steps[0].reads[0].path,criteria[0].text"),
    (_pop((*CRITERION, "outcomes", 0, "value")), "criteria[0].outcomes[0].value"), (_pop(("facts", 1, "outcomes", 0, "value")), "none"),
    (_pop(("tasks", 0, "answers", 0, "ask")), "answers[0].ask"), (_pop(("items", 2, "statement")), "none"),
    (_pop(("tasks", 0, "effects", 1, "cost_expected"), ("tasks", 0, "effects", 1, "cost_total")), "effects[1].cost_expected"),
], ids=["step", "criterion", "check", "three", "outcome", "word", "answer", "item", "cost"])
def test_each_command_goes_on_without_a_nested_field_of_another_session(rich, change, owed):
    change(rich)
    code, lines = rich.run("lint")
    assert (code, lints(lines)) == (1, []), lints(lines)
    assert [line.split()[0] for line in lines if line.startswith("session=")] == ["session=S01-01", "session=S01-02"]
    assert starts(lines, "FIELDS-MISSING: S01-02 ")
    _code, lines = rich.run("keys")
    assert f"  fields={FILE} owed={owed}" in lines
    assert "  fields=QZX-fields-S01-01.json owed=none" in lines
    assert lines[-1].startswith("fill_markers=")
    before = rich.tree()
    code, out = rich.fields()
    assert code == 0, out
    assert not [rel for rel, data in rich.tree().items() if data != before.get(rel) and po.NEUTRAL.encode() in data]
    code, out = rich.fields("S01-02")
    assert code == 1
    assert "FIELDS-MISSING: S01-02 " in out
    code, lines = rich.run("build")
    assert code == 2
    assert any("missing required key" in line for line in lints(lines))


def test_a_file_that_would_show_a_missing_field_of_another_session_is_refused(rich):
    rich.renews = True
    rich.task["steps"][0]["text"] = "Write the parser for {fact:S01-02.row_limit} rows."
    del rich.files["S01-02"]["facts"][0]["value"]
    before = rich.tree()
    code, out = rich.fields()
    assert code == 2, out
    assert "QZX-S01-01-01-Sonnet-ParseRows.md: it shows a field of another session that nobody typed yet: S01-02 facts[0].value" in out
    assert {rel for rel, data in rich.tree().items() if data != before.get(rel)} <= {f"planwise/bodies/{name}" for name in (FILE, "QZX-fields-S01-01.json", "spec.json")}


@pytest.mark.parametrize("change", [
    lambda plan: plan.spec["sprints"][0]["sessions"][1]["tasks"][0].update(name="report rows"),
    lambda plan: plan.spec["sprints"][0]["sessions"][1]["tasks"][0].pop("agent"),
    lambda plan: plan.report["steps"][1].update(retries="often"), lambda plan: plan.report["steps"][1].update(note="x"),
], ids=["name", "agent", "form", "unknown"])
def test_an_error_beside_a_missing_nested_field_still_refuses(rich, change):
    _pop((*STEP, "text"))(rich)
    change(rich)
    for command in ("lint", "keys"):
        code, lines = rich.run(command)
        assert code == 2 and lints(lines), command


def test_a_rule_waits_for_the_missing_field_of_its_task_and_then_prints(rich):
    value = rich.report["criteria"][0]["outcomes"].pop(0)
    assert any("lacks PASS" in line for line in lints(rich.run("lint")[1]))
    rich.report["criteria"][0]["outcomes"].insert(0, {"then": value["then"]})
    code, lines = rich.run("lint")
    assert (code, lints(lines)) == (1, [])
    assert any(line.startswith("NOTE: ") and "rest on the missing fields of S01-02 are left out" in line for line in lines)


@pytest.mark.parametrize("session", [None, "S01-01", "S01-02"])
@pytest.mark.parametrize("command", ["keys", "lint", "fields"])
def test_each_command_counts_the_errors_that_wait_in_its_own_session(rich, command, session):
    rich.report["criteria"][0]["outcomes"].pop(0)
    rich.report["criteria"][0].pop("strength", None)
    rich.report["steps"][0].pop("text")
    if command == "fields":
        ready = fc.settle(rich.store() or rich.spec, rich.spec_path, rich.bodies, session or po.PLAN, rich.out, templates=sp.DEFAULT_TEMPLATES, project_root=rich.root, config=rich.config)
        notes = ready.notes
    else:
        notes = starts(rich.run(command, *(("--session", session) if session else ()))[1], "NOTE")
    assert any("rest on the missing fields of S01-02 are left out" in line for line in notes) == (session != "S01-01"), notes


# ---------------------------------------------------------------- the open questions

def test_an_open_question_keeps_the_plan_from_being_ready(plan):
    plan.fill()
    plan.answer()
    code, lines = plan.run("lint")
    assert code == 0 and not starts(lines, "ASK")
    plan.run("build")
    assert "**Status:** READY_TO_EXECUTE" in plan.text(MASTER)
    held = plan.report["answers"]
    plan.report["answers"] = [row for row in held if row["ask"] != "left-open"]
    code, lines = plan.run("lint")
    [ask] = starts(lines, "ASK")
    assert ask.startswith("ASK: QZX-S01-02-01 left-open: With the listed files alone, ")
    assert "| about: sprint[0].session[1].task[0] | answer: " in ask
    assert code == 1 and lines[-1] == "session=S01-02 keys_missing=0 errors=0 asks_open=1"
    code, lines = plan.run("build")
    assert code == 1 and built_line(lines).startswith("built ") and starts(lines, "ASK") == [ask]
    assert "**Status:** PLANNING" in plan.text(MASTER)
    plan.report["answers"] = held
    plan.run("build")
    assert "**Status:** READY_TO_EXECUTE" in plan.text(MASTER)


def test_keys_prints_the_question_of_a_task_and_waits_for_none(plan):
    plan.answer()
    plan.report["answers"] = [row for row in plan.report["answers"] if row["ask"] != "left-open"]
    code, lines = plan.run("keys")
    [ask] = starts(lines, "ASK")
    assert code == 0 and ask.startswith("ASK: QZX-S01-02-01 left-open: ")
    assert lines[lines.index(ask) - 1] == f"  fields={FILE} owed=none"


def test_a_question_that_a_later_session_can_settle_is_not_asked_without_it(plan):
    plan.spec["sprints"][0]["sessions"].reverse()
    for number, session in enumerate(plan.spec["sprints"][0]["sessions"], 1):
        session["number"] = number
    plan.files = {"S01-01": plan.files["S01-02"]}
    _code, lines = plan.run("keys", "--session", "S01-01")
    assert not [line for line in starts(lines, "ASK") if "who-reads" in line]


def test_the_question_of_the_project_goes_to_the_planner(plan):
    plan.fill()
    plan.answer()
    plan.config_path.write_text(PROJECT, encoding="utf-8")
    line = "ASK: PLAN harvest-month: Which month does this plan serve? | about: plan | answer: "
    for command, code in (("keys", 2), ("lint", 1), ("build", 1)):
        found = plan.run(command)
        assert found[0] == code and len(starts(found[1], line)) == 1, (command, found[1][-4:])
    lines = plan.run("lint", "--session", "PLAN")[1]
    assert lines.index(starts(lines, "ASK")[0]) < lines.index(starts(lines, "plan missing=")[0])
    assert plan.run("lint", "--session", "S01-02")[0] == 0
    plan.spec["answers"].append({"ask": "harvest-month", "about": "plan", "answer": "The month of May"})
    assert plan.run("keys")[0] == 0 and plan.run("lint")[0] == 0


def test_an_open_question_of_the_design_is_asked(plan):
    plan.fill()
    plan.answer()
    (plan.root / "docs/design.md").write_text(
        "# Ledger\n\n## Design Parts\n\n### Row parser\n\n**Kind:** check\n\nThe parser refuses a row without three cells.\n", encoding="utf-8")
    plan.spec["design"] = "docs/design.md"
    code, lines = plan.run("keys")
    assert code == 2 and starts(lines, "ASK: PLAN ") and lints(lines) == [], "\n".join(lines[-6:])
    code, lines = plan.run("lint")
    assert code == 1 and starts(lines, "ASK: PLAN ") and lints(lines) == []


def test_an_answered_question_opens_again_in_a_built_plan_when_its_text_changed(plan):
    plan.fill()
    plan.answer()
    plan.run("build")
    plan.report["outputs"][0]["adds_bytes"] = "21 lines"
    for command in ("lint", "build"):
        code, lines = plan.run(command)
        assert code == 2 and any("who-reads" in line and "changed since the answer" in line for line in lints(lines))


def test_a_lint_of_one_session_keeps_the_answers_of_the_others(plan):
    plan.fill()
    plan.answer()
    plan.run("lint")
    before = (plan.bodies / ANSWERS).read_bytes()
    plan.files["S01-01"] = "{"
    plan.run("lint", "--session", "S01-02")
    assert (plan.bodies / ANSWERS).read_bytes() == before
    plan.report["answers"][0]["reason"] = "Another reason"
    plan.spec["answers"][0]["reason"] = "This one waits for the lint of the plan"
    plan.run("lint", "--session", "S01-02")
    old, new = [json.loads(line) for line in before.decode().splitlines()], answers_of(plan)
    assert [(row["at"], row["ask"]) for row in new] == [(row["at"], row["ask"]) for row in old]
    assert [row["at"] for row, was in zip(new, old, strict=True) if row != was] == ["sprint[0].session[1].task[0].answers[0]"]


def test_a_missing_fields_file_loses_no_answer(plan):
    plan.fill()
    plan.answer()
    plan.run("lint")
    before = (plan.bodies / ANSWERS).read_bytes()
    without(plan, "S01-01")
    plan.run("lint")
    assert (plan.bodies / ANSWERS).read_bytes() == before


# ---------------------------------------------------------------- the bodies

def with_body(plan, doc, text, name="QZX-bodies-S01-01.md"):
    path = plan.bodies / name
    held = path.read_text(encoding="utf-8")
    assert f"<!-- doc: {doc} -->\n" in held
    path.write_text(held.replace(f"<!-- doc: {doc} -->\n", f"<!-- doc: {doc} -->\n{text}\n", 1), encoding="utf-8")


@pytest.mark.parametrize("heading", ["## Verification Commands", "## Execution Steps", "## Required Context", "## Expected Output"])
def test_a_section_body_never_replaces_a_generated_block(plan, heading):
    plan.fill()
    with_body(plan, "S01-01-01", f"<!-- section: {heading} -->\nMy own text.")
    for command in ("lint", "build"):
        code, lines = plan.run(command)
        told = [line for line in lints(lines) if f"key=section: {heading}: the typed fields fill " in line]
        assert code == 2 and len(told) == 1 and not plan.out.exists()
        assert not any("no marker in this doc asks" in line for line in lines)


def test_a_section_without_a_generated_block_still_takes_a_body(plan):
    plan.fill()
    path = plan.bodies / "QZX-bodies-S01-01.md"
    text = path.read_text(encoding="utf-8")
    fill = re.search(r"<!-- fill: Clear, specific goal[^\n]*-->\n[^<]*", text)[0]
    path.write_text(text.replace(fill, "<!-- section: ## Objective -->\nRead the ledger.\n", 1), encoding="utf-8")
    code, lines = plan.run("lint")
    assert code == 1 and lints(lines) == [], "\n".join(lints(lines))


def test_a_marker_inside_a_pair_is_no_owed_body(plan):
    plan.spec["dependencies"] = [{"dependency": "The parser", "required_for": "Sprint 1", "status": "{Which state it has}"}]
    lines = plan.run("keys", "--session", "PLAN")[1]
    assert not [line for line in lines if "Which state it has" in line]
    lines = plan.run("lint", "--session", "PLAN")[1]
    assert not [line for line in starts(lines, "MISSING") if "Which state it has" in line]


def test_a_plan_without_a_dependency_says_so(plan):
    for command in ("keys", "lint"):
        assert not [line for line in plan.run(command, "--session", "PLAN")[1] if "Document or prior plan" in line]
    plan.fill()
    plan.run("build")
    text = (plan.out / MASTER).read_text(encoding="utf-8")
    assert "| None | - | - |\n<!-- /from: dependencies -->" in text


# ---------------------------------------------------------------- version 1

def test_a_plan_of_version_1_prints_no_line_of_version_2(plan):
    version_1(plan)
    for command in ("keys", "lint"):
        _code, lines = plan.run(command)
        assert not [line for line in lines if "asks_open" in line or "fields=" in line or line.startswith(("ASK", "FIELDS"))]
    assert re.fullmatch(r"session=S01-01 keys_missing=\d+ errors=\d+", lines[-1]) or lines[-1].startswith("session=S01-02 keys_missing=")


def test_only_the_typed_session_of_an_old_plan_counts_its_questions(plan):
    late_session(plan)
    lines = plan.run("lint")[1]
    counted = {line.split()[0]: "asks_open=" in line for line in starts(lines, "session=")}
    assert counted.pop("session=S01-03") is True and set(counted.values()) == {False}
    code, lines = plan.run("lint", "--session", "S01-01")
    assert code == 1 and "asks_open" not in lines[-1] and not starts(lines, "FIELDS")
    assert pf.version_of(plan.spec) == 1 and pb.PLAN_GROUP == po.PLAN
