"""Tests for scripts/plan_cover_rules.py: the backlog items that a plan closes, the items that a task covers, who adds the call of a new name, and who acts on an outcome."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import test_plan_fields as base
from test_plan_fields import AT, _one, _read, _recovery
from test_scaffold_plan import make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
SORT, KEEP = "planwise/Backlog/BB-012-SortRows.md", "planwise/Backlog/BB-014.md"


def _items(sample, *paths, **more):
    """One plan item from each file, for the first task."""
    for k, path in enumerate(paths, 1):
        (sample.root / path).parent.mkdir(parents=True, exist_ok=True)
        (sample.root / path).write_text("# Item\n\nThe rows are sorted.\n", encoding="utf-8")
        sample.spec["items"].append({"id": f"Q{k}", "kind": "requirement", "statement": "The rows are sorted.", "tasks": ["QZX-S01-01-01"],
                                     "source": {"path": path, "part": "The rows are sorted."}, **more})


def test_two_items_from_one_backlog_item_fill_the_list_once(sample):
    _items(sample, SORT, SORT)
    spec, errors = sample.derived()
    assert errors == [] and spec["resolves"] == "BB-012"
    before = copy.deepcopy(spec)
    assert pf.derive(spec, sample.root, config=sample.config) == [] and spec == before
    assert base._lints(sample) == []


def test_a_typed_list_that_differs_needs_a_reason_and_both_lists_are_printed(sample):
    _items(sample, SORT, KEEP)
    sample.spec["resolves"] = "BB-012"
    _one(sample.derived()[1], "plan: 'resolves' is BB-012", "the build computes BB-012, BB-014", "because <reason>")
    sample.spec["resolves"] = "BB-012 because the owner keeps the other one open"
    spec, errors = sample.derived()
    assert errors == [] and spec["resolves"] == sample.spec["resolves"]
    assert pf.derive(spec, sample.root, config=sample.config) == []
    assert base._lints(sample) == []


@pytest.mark.parametrize(("typed", "ok"), [
    ("BB-014, BB-012", True), ("BB-12 and BB-14", True), ("BB-012 (2 files), BB-014", True), ("none", False), ("none because the owner closes both by hand", True),
    ("BB-012, BB-014, BB-015", False), ("BB-012 because", False), ("BB-012 because BB-014 stays open", False)])
def test_the_order_and_the_spelling_of_a_typed_list_do_not_count(sample, typed, ok):
    _items(sample, SORT, KEEP)
    sample.spec["resolves"] = typed
    assert (sample.derived()[1] == []) is ok


def test_a_list_that_no_item_gives_needs_a_reason_too(sample):
    sample.spec["resolves"] = "BB-012"
    _one(sample.derived()[1], "'resolves' is BB-012", "the build computes none")
    for text in ("none", "none, the user asked for it", "BB-012 because its rows come with the parser"):
        sample.spec["resolves"] = text
        assert sample.derived()[1] == []


@pytest.mark.parametrize("change", [
    {"tasks": [], "owed_to": "BB-099"}, {"kind": "deferral", "owed_to": "BB-099"}, {"kind": "question"}, {"kind": "risk"}, {"kind": "hypothesis"}])
def test_an_item_on_which_no_task_acts_closes_nothing(sample, change):
    _items(sample, SORT, **change)
    assert "resolves" not in sample.derived()[0]


def test_a_step_that_covers_an_item_acts_on_it(sample):
    _items(sample, SORT, tasks=[])
    sample.task["steps"][0]["covers"] = ["Q1"]
    assert sample.derived()[0]["resolves"] == "BB-012"


def test_only_a_file_of_an_open_backlog_item_counts(sample):
    _items(sample, "docs/orchard-guide.md", "planwise/Backlog/Archive/BB-011-Old.md", "docs/about-BB-013.md")
    assert "resolves" not in sample.derived()[0]


def test_the_index_of_the_backlog_names_the_item_in_the_part(sample):
    _items(sample, "planwise/Backlog/00-Index-Backlog.md")
    sample.spec["items"][-1]["source"]["part"] = "BB-012 sorts the rows"
    assert sample.derived()[0]["resolves"] == "BB-012"


def test_an_old_plan_keeps_its_list(sample, tmp_path):
    old = dict(make_spec(), resolves="BB-012")
    assert pf.derive(old, tmp_path) == [] and old == dict(make_spec(), resolves="BB-012")
    _items(sample, SORT)
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][1]
    spec["spec_version"], session["spec_version"], spec["resolves"] = 1, 2, "none"
    pf.derive(spec, sample.root, config=sample.config)
    assert spec["resolves"] == "none"


# ---- each item with its tasks

INDEX, LATE = "sprint[0].session[0].task[1]", "sprint[0].session[1].task[0]"


def _item(sample, sort, *tasks, name="G2", **more):
    item = {"id": name, "kind": sort, "statement": "No row is lost.", "tasks": list(tasks) or ["QZX-S01-01-02"], **more}
    sample.spec["items"].append(item)
    return item


@pytest.mark.parametrize("kind", ["guardrail", "constraint", "exit criterion", "hypothesis"])
def test_an_item_that_needs_a_proof_and_has_no_criterion_is_refused(sample, kind):
    _item(sample, kind, **({"answer": "yes"} if kind == "hypothesis" else {}))
    _one(sample.errors(), f"{INDEX}: no criterion of this task covers G2, a", kind, "`covers` of the criterion")
    sample.index["criteria"][0]["covers"] = ["G2"]
    assert sample.errors() == []


@pytest.mark.parametrize("kind", ["requirement", "risk", "flag"])
def test_an_item_of_another_kind_needs_a_step(sample, kind):
    _item(sample, kind, **({"answer": "none"} if kind == "risk" else {}))
    sample.index["criteria"][0]["covers"] = ["G2"]
    _one(sample.errors(), f"{INDEX}: no step of this task covers G2, a {kind}")
    sample.index["steps"][0]["covers"] = ["N1", "G2"]
    assert sample.errors() == []


def test_a_criterion_covers_the_items_of_the_steps_whose_work_it_proves(sample):
    _item(sample, "guardrail", "QZX-S01-01-01")
    sample.task["steps"][1]["covers"] = ["G2"]  # this step only runs the checks
    _one(sample.errors(), f"{AT}: no criterion of this task covers G2")
    sample.task["steps"][1]["covers"], sample.task["steps"][0]["covers"] = [], ["D1", "G2"]
    assert sample.errors() == []


def test_a_rule_needs_a_step_and_a_criterion(sample):
    rule = {"id": "G2", "kind": "rule", "statement": "No row is lost.", "tasks": ["QZX-S01-01-01"], "check": "none because each row is read by a person"}
    sample.spec["items"].append(rule)
    sample.task["steps"][1]["covers"] = ["G2"]
    _one(sample.errors(), f"{AT}: no criterion of this task covers G2, a rule")
    sample.task["criteria"][1]["covers"] = ["G2"]
    assert sample.errors() == []
    sample.task["steps"][1]["covers"] = []
    _one(sample.errors(), f"{AT}: no step of this task covers G2, a rule")


def test_the_step_of_a_deliverable_writes_an_output(sample):
    _item(sample, "deliverable", "QZX-S01-01-01")
    sample.task["steps"][1]["covers"] = ["G2"]
    _one(sample.errors(), f"{AT}: step 2 covers G2, a deliverable, and writes no output of the task")
    sample.task["steps"][0]["covers"] = ["D1", "G2"]
    assert sample.errors() == []


def test_a_must_criterion_needs_a_check_that_the_runner_runs(sample):
    _item(sample, "guardrail")
    criterion = sample.index["criteria"][0]
    criterion["covers"], criterion["checks"][0]["owner"] = ["G2"], "orchestrator"
    _one(sample.errors(), f"{INDEX}: C1 covers G2, a guardrail, and this task runs none of its checks")
    criterion["strength"] = "report"
    assert sample.errors() == []


def test_a_folder_stands_for_each_task_that_writes_there(sample):
    _item(sample, "guardrail", "writes: docs/")
    errors = sample.errors()
    assert [error.partition(":")[0] for error in errors] == [AT, INDEX] and all("no criterion of this task covers G2" in error for error in errors)
    sample.index["criteria"][0]["covers"] = ["G2"]
    _one(sample.errors(), f"{AT}: no criterion")
    sample.task["criteria"][1]["covers"] = ["G2"]
    assert sample.errors() == []
    sample.spec["items"][-1]["tasks"] = ["writes: docs/other/"]
    _one(sample.errors(), "plan.items[2]: 'tasks' holds writes: docs/other/, and no task of the plan writes there")


def test_a_task_that_two_entries_name_is_reported_once(sample):
    _item(sample, "guardrail", "QZX-S01-01-02", "writes: docs/index-notes.md")
    _one(sample.errors(), f"{INDEX}: no criterion of this task covers G2")


# ---- each task with its items

def _unserved(sample):
    """The second task, which no item names."""
    del sample.files["S01-01"]["items"]
    sample.index["steps"][0]["covers"] = []
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["title"] = "Tidy the helpers"


def test_a_task_that_no_item_names_is_refused(sample):
    _unserved(sample)
    _one(sample.errors(), f"{INDEX}: no item of the plan names QZX-S01-01-02 (Tidy the helpers)", "`tasks` of the item", "drop the task")
    sample.index["steps"][0]["covers"] = ["R1"]  # the task cites an item that does not name it
    _one(sample.errors(), f"{INDEX}: no item of the plan names QZX-S01-01-02")


@pytest.mark.parametrize("item", [
    {"kind": "requirement", "tasks": ["writes: docs/index-notes.md"]}, {"kind": "requirement", "tasks": ["writes: docs/"]},
    {"kind": "question", "tasks": ["QZX-S01-01-01"], "settled_by": "QZX-S01-01-02", "decider": "planner", "default": "x"}])
def test_an_item_names_a_task_by_its_folder_or_as_the_one_that_settles_it(sample, item):
    _unserved(sample)
    sample.spec["items"].append({"id": "G2", "statement": "No row is lost.", **item})
    assert not [error for error in sample.errors() if "no item of the plan" in error]
    sample.spec["items"][-1].update(tasks=["writes: docs/parse-notes.md"], settled_by="QZX-S01-01-01")
    assert [error for error in sample.errors() if "no item of the plan" in error]


def test_two_tasks_with_the_same_items_give_a_line_and_no_error(sample):
    def lines():
        notes = []
        assert sample.errors(notes) == []
        return [note for note in notes if "the same items" in note]
    assert lines() == []
    _unserved(sample)
    sample.spec["items"][0]["tasks"].append("QZX-S01-01-02")
    sample.index["steps"][0]["covers"] = ["D1"]
    _one(lines(), "QZX-S01-01-01 (Read the ledger file into rows) and QZX-S01-01-02 (Tidy the helpers)", "the same items: D1")
    _item(sample, "requirement")
    sample.index["steps"][0]["covers"] = ["D1", "G2"]
    assert lines() == [], "one of them has an item more"


def test_only_a_task_of_version_2_owes_an_item(sample):
    _unserved(sample)
    spec = sample.merged()
    spec["spec_version"], spec["sprints"][0]["sessions"][1]["spec_version"] = 1, 2
    assert not [error for error in pf.resolve(spec, sample.config, sample.root) if "no item of the plan" in error]
    spec["items"] = []
    _one([error for error in pf.resolve(spec, sample.config, sample.root) if "no item of the plan" in error], LATE)


# ---- a new name with its callers

MAIN = "src/orchard/main.py"


def _wired(sample, entry=f"{MAIN} run", text="def run():\n    pass\n", **more):
    (sample.root / MAIN).write_text(text, encoding="utf-8")
    sample.task["changes"][0].update(wired_at=[entry], **more)
    return sample.errors()


def _writes_main(sample, task):
    """A task, the first or the second one, edits the caller."""
    out = {"path": MAIN, "action": "edit"}
    sample.spec["sprints"][0]["sessions"][0]["tasks"][task]["outputs"].append(dict(out))
    entry = (sample.task, sample.index)[task]
    entry["outputs"].append({"path": MAIN, "adds_bytes": "1 line"})
    entry["changes"].append({"kind": "change text", "home": [MAIN], "old": "    pass", "new": "    parse_rows()", "search": "run", "step": 1,
                             **({"criterion": "C1"} if task == 0 else {})})


NOBODY = f"'wired_at' names {MAIN}, and QZX-S01-01-0"


def test_a_caller_that_no_task_writes_is_refused(sample):
    _one(_wired(sample), f"{AT}.changes[0]: {NOBODY}1 does not write this file, so nobody adds the call of parse_rows there")


def test_a_caller_among_the_outputs_of_the_wiring_task_passes(sample):
    _writes_main(sample, 0)
    assert not [error for error in _wired(sample) if "wired_at" in error]


def test_a_caller_that_a_named_task_writes_passes_and_another_task_does_not(sample):
    _writes_main(sample, 1)
    _one([error for error in _wired(sample) if "wired_at" in error], f"{NOBODY}1 does not write", "QZX-S01-01-02 writes it")
    assert not [error for error in _wired(sample, f"QZX-S01-01-02: {MAIN} run") if "wired_at" in error]
    _one([error for error in _wired(sample, f"QZX-S01-02-01: {MAIN} run") if "wired_at" in error], "QZX-S01-02-01 does not write")


@pytest.mark.parametrize(("text", "ok"), [
    ("def run():\n    parse_rows('a')\n", True), ("def run():\n    pass\n\nROWS = {'parse': parse_rows}\n", True), ("def run():\n    parse_rows_twice()\n", False),
    ("def run():\n    pass  # parse_rows comes later\n", False), ("# parse_rows(text)\ndef run():\n    pass\n", False), ("def run():\n    pass\n\ndef parse_rows(text):\n    pass\n", False)])
def test_a_file_that_calls_the_name_already_passes(sample, text, ok):
    errors = [error for error in _wired(sample, text=text) if "wired_at" in error]
    assert errors == [] if ok else len(errors) == 1 and "nobody adds the call" in errors[0]


@pytest.mark.parametrize(("path", "line"), [("src/orchard/half.py", "HALF = len(ROWS) // parse_rows(1)"), ("src/run.sh", "orchard run -- parse_rows"),
                                          ("src/rows.c", "    *out = parse_rows(text);"), ("docs/run.md", "# Call parse_rows")])
def test_a_sign_that_opens_no_comment_in_this_file_hides_no_call(sample, path, line):
    (sample.root / path).write_text(f"index_rows\n{line}\n", encoding="utf-8")
    sample.task["changes"][0]["wired_at"] = [f"{path} index_rows"]
    assert not [error for error in sample.errors() if "nobody adds the call" in error]


def test_a_design_names_who_wires_it(sample):
    (sample.root / MAIN).write_text("def run():\n    pass\n", encoding="utf-8")
    change = sample.index["changes"][0]
    for entry, ok in ((f"PressPlan: {MAIN} run", True), (f"ABC-S01-01-01: {MAIN} run", True), ("none, the owner decides", True), (f"{MAIN} run", False)):
        change.update(kind="design", new="print_rows()", wired_at=[entry])
        assert bool([error for error in sample.errors() if "nobody adds the call of print_rows" in error]) is not ok, entry


def test_a_task_that_has_started_owes_no_caller(sample):
    _recovery(sample, "IN_PROGRESS", "PENDING")
    assert not [error for error in _wired(sample) if "wired_at" in error]


# ---- who acts on an outcome

WORDS = ("PASS", "FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")


@pytest.fixture
def judged(sample):
    """The first task writes a verdict below a heading of its own, and the report reads another part."""
    sample.marks = {"id": "marks", "kind": "words", "from": "assumption", "outcomes": [{"value": word, "then": "stop"} for word in WORDS]}
    sample.spec["facts"].append(sample.marks)
    sample.task["outputs"][1]["holds"] += [{"name": "## Result", "from": "step 1", "criterion": "C2"}, {"name": "Row Verdict", "kind": "status", "from": "step 1", "criterion": "C2"}]
    sample.task["verdicts"] = [{"name": "Row Verdict", "words": "marks", "evidence": ["Row"], "recompute": "grep -c bad docs/parse-notes.md"}]
    sample.task["criteria"][1]["outcomes"] = [{"value": word, "then": "stop"} for word in WORDS]
    sample.report["criteria"][0]["outcomes"] = [{"value": "named", "then": "stop"}, {"value": "blocked", "then": "stop"}]
    return sample


def _shows(judged, **more):
    judged.report["steps"][0]["reads"][1:] = [_read("docs/parse-notes.md", **more)]
    judged.report["outputs"][0]["holds"][0]["from"] = "step 1: docs/parse-notes.md"


@pytest.mark.parametrize(("read", "ok"), [
    ({"part": "## Result"}, False), ({"part": "## Result", "only_if": ["PASS"]}, True), ({"part": "## Row Format"}, True)])
def test_a_read_that_shows_a_verdict_owes_the_values_with_which_the_task_goes_on(judged, read, ok):
    assert judged.errors() == []
    _shows(judged, **read)
    if ok:
        assert judged.errors() == [] and base._lints(judged) == []
    else:
        _one(judged.errors(), f"{LATE}.steps[0].reads[1]: this read shows the verdict Row Verdict of QZX-S01-01-01", "no 'only_if'", "PASS, FAIL, BLOCKED")
        assert base._lints(judged) == []


@pytest.mark.parametrize("read", [{"part": "the Row Verdict line"}, {}])
def test_the_lint_refuses_a_read_that_names_the_verdict_so_there_is_no_second_error(judged, read):
    _shows(judged, **read)
    assert not [error for error in judged.errors() if "missing 'part'" not in error]
    _one(base._lints(judged), f"{LATE}.steps[0].reads[1]: missing required key")


def test_the_task_behind_an_outcome_takes_it_up(judged):
    judged.marks["outcomes"][1]["then"] = "QZX-S01-01-02: repair the rows"
    _one(judged.errors(), "plan.facts[1].outcomes[1]: 'then' sends FAIL to QZX-S01-01-02, and nothing in this task takes the outcome up")
    judged.index["steps"][0]["reads"].append(_read("docs/parse-notes.md", part="## Result", only_if=["FAIL"]))
    judged.index["criteria"][0]["outcomes"] = [{"value": "ordered", "then": "stop"}, {"value": "blocked", "then": "stop"}]
    assert judged.errors() == []
    judged.index["steps"][0]["reads"][1]["only_if"] = ["PASS"]
    _one(judged.errors(), "'then' sends FAIL to QZX-S01-01-02, and `only_if` of its read lists PASS, so the task halts on FAIL")


@pytest.mark.parametrize("item", [{"settled_by": "QZX-S01-01-01", "kind": "hypothesis"}, {"source": {"path": "docs/parse-notes.md", "part": "## Result"}}])
def test_an_item_that_hangs_on_the_deciding_task_takes_the_outcome_up(judged, item):
    judged.marks["outcomes"][1]["then"] = "QZX-S01-01-02: repair the rows"
    _item(judged, "requirement", **item)
    judged.index["steps"][0]["covers"], judged.index["criteria"][0]["covers"] = ["N1", "G2"], ["G2"]
    assert not [error for error in judged.errors() if "'then'" in error]
    judged.spec["items"][-1] = {"id": "G2", "kind": "requirement", "statement": "No row is lost.", "tasks": ["QZX-S01-01-02"]}
    _one(judged.errors(), "nothing in this task takes the outcome up")


def test_an_outcome_that_names_an_earlier_task_is_refused(sample):
    outcomes = sample.report["criteria"][0]["outcomes"] = [{"value": "named", "then": "stop"}, {"value": "missing", "then": "QZX-S01-01-01: write the format again"}]
    _one(sample.errors(), f"{LATE}.criteria[0].outcomes[1]: 'then' names QZX-S01-01-01, which runs before QZX-S01-02-01", "Name a later task")
    for then in ("QZX-S01-02-01: write it again", "this task: write it again", "stop, because QZX-S01-01-01 wrote no format"):
        outcomes[1]["then"] = then
        assert sample.errors() == []


@pytest.mark.parametrize("then", ["continue", "This task writes it again", "stopped", "write it again in QZX-S01-02-01"])
def test_an_outcome_of_a_criterion_opens_with_who_acts(sample, then):
    sample.report["criteria"][0]["outcomes"] = [{"value": "named", "then": "stop"}, {"value": "missing", "then": then}]
    _one(sample.errors(), f"{LATE}.criteria[0].outcomes[1]: 'then' must open with a task id, `this task` or `stop`")


def _gate(sample, no="stop", yes="this task: start", **more):
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [{"id": "A1", "before": "QZX-S01-01-02", "hands": "docs/parse-notes.md", "outcomes": [
        {"value": "good", "allows": "yes", "then": yes}, {"value": "bad", "allows": "no", "then": no}], **more}]


def test_an_answer_of_a_gate_names_who_acts(sample):
    _gate(sample)
    assert sample.errors() == []
    _gate(sample, no="ask again")
    _one(sample.errors(), "sprint[0].session[0].gates[0].outcomes[1]: 'then' must open with a task id")
    _gate(sample, no="QZX-S01-01-01: write the notes again")
    _one(sample.errors(), "gates[0].outcomes[1]: 'then' names QZX-S01-01-01, which runs before QZX-S01-01-02 behind the gate A1")
    _gate(sample, no="QZX-S01-02-01: report it", yes="QZX-S01-01-02: start")
    assert sample.errors() == []  # the report reads the file that the user gets
    _gate(sample, no="QZX-S01-02-01: report it", hands="docs/orchard-guide.md")
    _one(sample.errors(), "sends bad to QZX-S01-02-01, and nothing in this task takes the outcome up", "the gate A1")


@pytest.mark.parametrize(("status", "outcomes", "said"), [
    ("PARTIAL", ["ordered", "PARTIAL"], None), ("PARTIAL", ["ordered", "refuted"], "step 1 may end with PARTIAL"), ("go on", ["ordered", "refuted"], "step 1 may end with go on"),
    ("go on", ["ordered", "the order is missing"], None), ("BLOCKED", ["ordered", "refuted"], None), (None, ["ordered", "refuted"], None)])
def test_an_ending_of_a_step_stands_in_the_outcomes_of_its_criterion(sample, status, outcomes, said):
    sample.index["steps"][0].update({"fail_status": status} if status else {})
    sample.index["criteria"][0]["outcomes"] = [{"value": value, "then": "stop"} for value in outcomes]
    if said:
        _one(sample.errors(), f"{INDEX}.criteria[0]: {said}, and no entry of 'outcomes' names this ending")
    else:
        assert sample.errors() == []


def test_an_ending_touches_only_the_criterion_of_its_step(sample):
    sample.task["steps"][1]["fail_status"] = "PARTIAL"  # this step makes no change and no part
    for criterion in sample.task["criteria"]:
        criterion["outcomes"] = [{"value": "met", "then": "stop"}, {"value": "refuted", "then": "stop"}]
    assert sample.errors() == []
    sample.task["steps"][0]["fail_status"] = "PARTIAL"
    assert [error.partition(":")[0] for error in sample.errors()] == [f"{AT}.criteria[0]", f"{AT}.criteria[1]"]


def test_a_read_that_halts_the_task_is_an_ending_too(judged):
    judged.report["criteria"][0].pop("outcomes")
    _shows(judged, part="## Result", only_if=["PASS"])
    _one(judged.errors(), f"{LATE}.criteria[0]: step 1 halts on each value but PASS")
    judged.report["steps"][0]["reads"][1]["only_if"] = list(WORDS)
    assert judged.errors() == [], "no word of the verdict halts the step"
    judged.report["steps"][0]["reads"][1]["only_if"] = ["PASS"]
    judged.report["answers"].append({"ask": "endings", "about": "criteria[0]", "answer": "The report stops as BLOCKED"})
    assert judged.errors() == []


@pytest.mark.parametrize(("value", "ok"), [("not applicable", True), ("the order is open", True), ("refuted", False)])
def test_a_conditional_output_is_an_ending(sample, value, ok):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["when"] = "only when the order is open"
    sample.index["criteria"][0]["outcomes"] = [{"value": "stated", "then": "stop"}, {"value": value, "then": "stop"}]
    errors = [error for error in sample.errors() if "names this ending" in error]
    assert errors == [] if ok else "docs/index-notes.md is written only when the order is open" in errors[0]


def test_a_task_that_has_started_keeps_its_outcomes(sample):
    sample.task["criteria"][0]["outcomes"] = [{"value": "met", "then": "go"}, {"value": "refuted", "then": "go"}]
    assert len(sample.errors()) == 2
    _recovery(sample, "IN_PROGRESS", "PENDING")
    assert sample.errors() == []


def test_a_plan_of_version_1_has_no_outcome_and_no_item_to_test(tmp_path):
    assert pf.resolve(make_spec(), {}, tmp_path) == []


@pytest.mark.parametrize("number", ["gone", None, [], "1"])
def test_an_outcome_of_a_task_without_a_number_ends_in_no_traceback(sample, number):
    sample.task["criteria"][0]["outcomes"] = [{"value": "met", "then": "stop"}, {"value": "short", "then": "QZX-S01-02-01"}]
    spec, _errors = sample.derived()
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    task["number"] = number
    if number == "gone":
        del task["number"]
    assert not [error for error in pf.resolve(spec, sample.config, sample.root) if "runs before" in error]


def test_an_outcome_that_names_an_earlier_task_is_still_refused(sample):
    sample.report["criteria"][0]["outcomes"] = [{"value": "met", "then": "stop"}, {"value": "short", "then": "QZX-S01-01-01"}]
    assert [error for error in sample.errors() if "'then' names QZX-S01-01-01, which runs before QZX-S01-02-01" in error]


@pytest.mark.parametrize("name", [None, [], ["Q1"], 7])
def test_an_item_with_a_wrong_id_ends_in_no_traceback(sample, name):
    _items(sample, SORT)
    del sample.spec["items"][-1]["tasks"]
    spec = sample.merged()
    next(item for item in spec["items"] if item["id"] == "Q1")["id"] = name
    pf.derive(spec, sample.root, config=sample.config)
    assert "resolves" not in spec, "no task acts on the item"
