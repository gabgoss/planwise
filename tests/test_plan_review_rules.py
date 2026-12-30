"""Tests for scripts/plan_review_rules.py: the code review in front of a paid step and of a step that deletes."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_review_rules as rules
import test_plan_fields as base
from test_plan_fields import _one, _read, _recovery
from test_plan_order_rules import FIRST, INDEX, LATE, ONE, REPORT, TWO, _part_run, _run
from test_scaffold_plan import make_spec

sample = base.sample
DRIVER, HELPER = "tools/drive.py", "tools/rate.py"
RUN = f"python {DRIVER} --all"


def _effect(step, review, kind="paid"):
    return {"step": step, "kind": kind, "target": "the rate service", "before": [f"review: {review}", "rehearsal: none, it is free", "condition: `true` expect exit 0"]}


def _edits(path, step):
    return {"kind": "change text", "old": "a", "new": "b", "search": "a", "home": [path], "step": step}


def _code(sample):
    (sample.root / "tools").mkdir(exist_ok=True)
    (sample.root / DRIVER).write_text("import rate\n", encoding="utf-8")
    (sample.root / HELPER).write_text("VALUE = 1\n", encoding="utf-8")


def _output(sample, k, path=DRIVER, action="edit"):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][k]["outputs"].append({"path": path, "action": action})


@pytest.fixture
def driver(sample):
    """The first task edits the driver in step 1, reviews it in step 2 and starts the paid run in step 3."""
    _code(sample)
    _output(sample, 0)
    reads = [_read(DRIVER), _read(HELPER)]
    sample.task["steps"] = [{"text": "Edit the driver.", "reads": [_read(DRIVER)], "covers": ["D1"]}, {"text": "Review the driver.", "reads": reads}, {"text": "Start it.", "runs": [{"command": RUN}]},
                            {"text": "Look at the rows."}]
    sample.task["changes"][0]["home"] = ["src/orchard/parse.py"]
    sample.task["changes"].append(_edits(DRIVER, 1))
    sample.task["effects"] = [_effect(3, "step 2")]
    return sample


# ---- the review in front of a paid run

def test_a_change_between_the_review_and_the_paid_run_is_refused(driver):
    assert _run(driver, rules.reviews) == []
    driver.task["changes"][1]["step"] = 3
    driver.task["steps"].insert(2, {"text": "Correct the driver."})
    driver.task["effects"][0]["step"] = 4
    _one(_run(driver, rules.reviews), f"{ONE}.effects[0]: 'before'", "step 2", "step 3", DRIVER, "step 4")
    driver.task["effects"][0]["before"][0] = "review: none, the change is one word"
    assert _run(driver, rules.reviews) == []


def test_an_effect_without_its_step_is_left_to_the_lint(driver):
    del driver.task["effects"][0]["step"]
    assert _run(driver, rules.reviews) == []


@pytest.mark.parametrize("review", ["step 2", INDEX])
def test_a_change_in_the_step_of_the_paid_run_is_refused(driver, review):
    driver.task["changes"][1]["step"] = 3
    if review == INDEX:
        _reviewed_by_index(driver)
        driver.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": DRIVER, "action": "edit"})
        driver.report["changes"] = [_edits(DRIVER, 2)]
    _one(_run(driver, rules.reviews), "'before'", review, DRIVER, "a step of its own")


@pytest.mark.parametrize("step, count", [(1, 1), (2, 0), (3, 1), (4, 1), (9, 1)])
def test_the_review_step_stands_between_the_change_and_the_run(driver, step, count):
    driver.task["steps"][0]["reads"] = driver.task["steps"][1]["reads"]
    driver.task["effects"][0]["before"][0] = f"review: step {step}"
    errors = _run(driver, rules.reviews)
    assert len(errors) == count
    assert all("before step 3" in error for error in errors)


def test_two_sessions_with_one_name_for_a_file_have_two_files(driver):
    """`Outputs/` is the folder of the own session."""
    script = "Outputs/run.py"
    for task, planned in ((driver.task, driver.spec["sprints"][0]["sessions"][0]), (driver.report, driver.spec["sprints"][0]["sessions"][1])):
        planned["tasks"][0]["outputs"].append({"path": script, "action": "create"})
        task["steps"] = [{"text": "Write it."}, {"text": "Review it.", "reads": [_read(script)]}, {"text": "Start it.", "runs": [{"command": f"python {script}"}]}]
        task["changes"] = [_edits(script, 1)]
        task["effects"] = [_effect(3, "step 2")]
    assert _run(driver, rules.reviews) == []
    driver.report["changes"][0]["step"] = 3
    _one(_run(driver, rules.reviews), f"{LATE}.effects[0]", "Session-02", script)


def test_the_code_of_a_run_can_stand_in_a_list_fact(driver):
    driver.spec["facts"].append({"id": "code", "kind": "set", "value": [DRIVER], "from": "assumption"})
    driver.task["steps"][2]["runs"][0]["command"] = "python {fact:code} --all"
    assert _run(driver, rules.reviews) == []
    driver.task["steps"][1]["reads"] = [_read(HELPER)]
    _one(_run(driver, rules.reviews), "does not read", DRIVER)


def test_a_change_behind_the_run_and_one_of_another_file_need_no_review(driver):
    driver.task["changes"][1]["step"] = 4
    assert _run(driver, rules.reviews) == []
    driver.task["changes"][0]["step"] = 3
    assert _run(driver, rules.reviews) == []


@pytest.mark.parametrize("kind, count", [("paid", 1), ("live", 1), ("run once", 1), ("hook", 0), ("outside write", 0)])
def test_only_a_run_that_costs_or_counts_once_owes_the_review(driver, kind, count):
    driver.task["effects"][0]["kind"] = kind
    driver.task["steps"][1]["reads"] = [_read(DRIVER)]
    assert len(_run(driver, rules.reviews)) == count


def test_the_review_reads_each_file_that_the_run_starts(driver):
    driver.task["steps"][1]["reads"] = [_read(DRIVER)]
    _one(_run(driver, rules.reviews), f"{ONE}.effects[0]: 'before'", "step 2", HELPER)
    driver.task["steps"][1]["reads"] = [_read("tools")]
    assert _run(driver, rules.reviews) == []
    driver.task["steps"][1]["reads"] = [_read(DRIVER), _read(HELPER, use="run")]
    assert len(_run(driver, rules.reviews)) == 1


@pytest.mark.parametrize("command", ["python tools/new.py", "python -m tools.new", "cd tools && python new.py", "sh -c 'python tools/new.py'"])
def test_code_that_the_plan_makes_is_known_without_a_file(driver, command):
    _output(driver, 0, "tools/new.py", "create")
    driver.task["changes"].append(_edits("tools/new.py", 1))
    driver.task["steps"][2]["runs"][0]["command"] = command
    _one(_run(driver, rules.reviews), "tools/new.py", "step 2")
    driver.task["steps"][1]["reads"].append(_read("tools/new.py"))
    assert _run(driver, rules.reviews) == []


def test_a_data_file_of_the_run_needs_no_review(driver):
    driver.task["steps"][2]["runs"][0]["command"] = f"{RUN} --out docs/parse-notes.md docs/orchard-guide.md"
    assert _run(driver, rules.reviews) == []


def _reviewed_by_index(driver):
    """The driver is edited by the first task, reviewed by the second one and started by the report task."""
    effect = driver.task.pop("effects")[0]
    driver.task["steps"][2].pop("runs")
    driver.index["steps"][0]["reads"] += [_read(DRIVER), _read(HELPER)]
    driver.report["steps"].append({"text": "Start it.", "runs": [{"command": RUN}]})
    driver.report["effects"] = [{**effect, "step": 2, "before": [f"review: {INDEX}, the code review", *effect["before"][1:]]}]
    driver.spec["sprints"][0]["sessions"][1]["tasks"][0]["depends_on"] = [{"task": INDEX, "why": "The review"}]


def test_a_review_task_stands_between_the_last_change_and_the_run(driver):
    _reviewed_by_index(driver)
    assert _run(driver, rules.reviews) == []
    driver.index["steps"].append({"text": "Start it.", "runs": [{"command": RUN}]})
    driver.index["effects"] = [_effect(2, FIRST)]
    driver.task["steps"][0]["reads"].append(_read(HELPER))
    _one(_run(driver, rules.reviews), f"{TWO}.effects[0]: 'before'", FIRST, DRIVER, "itself")


def test_a_correct_order_starts_no_search_of_the_repository(prune, monkeypatch):
    monkeypatch.setattr("plan_edges._by_readers", lambda *_args: pytest.fail("a search takes many seconds"))
    prune.report["steps"].append({"text": "Start it.", "runs": [{"command": RUN}]})
    prune.report["effects"] = [_effect(2, "QZX-S01-01-04")]
    _tasks(prune)[3]["steps"][0]["reads"].append(_read(HELPER))
    prune.spec["sprints"][0]["sessions"][1]["tasks"][0]["depends_on"] = [{"task": "QZX-S01-01-04", "why": "The review"}]
    assert _run(prune, rules.reviews) == _run(prune, rules.destructive_order) == []


def test_a_review_that_comes_too_late_is_refused(driver):
    driver.report["steps"][0]["reads"] += [_read(DRIVER), _read(HELPER)]
    driver.task["effects"][0]["before"][0] = f"review: {REPORT}"
    errors = _run(driver, rules.reviews)
    _one([error for error in errors if "nothing lets" in error], f"{ONE}.effects[0]: 'before'", REPORT, FIRST)
    _one([error for error in errors if "nothing lets" not in error], "step 1", DRIVER)


def test_a_change_of_a_third_task_behind_the_review_is_refused(driver):
    _reviewed_by_index(driver)
    planned = driver.spec["sprints"][0]["sessions"][0]["tasks"]
    planned.append({**copy.deepcopy(planned[1]), "number": 3, "outputs": [{"path": HELPER, "action": "edit"}], "depends_on": []})
    driver.files["S01-01"]["tasks"].append({"number": 3, "steps": [{"text": "Edit the helper.", "reads": [_read(HELPER)]}], "criteria": [], "outputs": [{"path": HELPER}],
                                            "changes": [_edits(HELPER, 1)]})
    _one(_run(driver, rules.reviews), "QZX-S01-01-03", HELPER, INDEX)


def test_a_review_task_that_changes_the_code_itself_is_refused(driver):
    _reviewed_by_index(driver)
    _output(driver, 1, HELPER)
    driver.index["changes"][0]["home"] = ["docs/index-notes.md"]
    driver.index["changes"].append(_edits(HELPER, 1))
    _one(_run(driver, rules.reviews), INDEX, HELPER)


def test_a_review_of_another_task_does_not_cover_a_change_of_the_own_one(driver):
    _reviewed_by_index(driver)
    driver.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": DRIVER, "action": "edit"})
    driver.report["steps"][0]["reads"].append(_read(DRIVER))
    driver.report["changes"] = [_edits(DRIVER, 1)]
    _one(_run(driver, rules.reviews), REPORT, "step 1", DRIVER, INDEX)


def test_an_unknown_review_task_is_refused(driver):
    driver.task["effects"][0]["before"][0] = "review: QZX-S01-01-09"
    _one(_run(driver, rules.reviews), "QZX-S01-01-09", "no such task")


def test_a_review_is_not_judged_while_its_session_has_no_fields_yet(driver):
    _reviewed_by_index(driver)
    assert _part_run(driver, rules.reviews, "S01-02") == []
    driver.spec["sprints"][0]["sessions"][1]["tasks"][0]["depends_on"] = []
    assert _part_run(driver, rules.reviews, "S01-02") == []
    # Nobody in the plan writes the driver now, so only the fields of the first session can give an order.
    driver.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].pop()
    driver.task["changes"].pop()
    driver.index["steps"][0]["reads"], driver.report["steps"][0]["reads"] = [_read(HELPER)], []
    assert _part_run(driver, rules.reviews, "S01-02") == []
    assert len(_run(driver, rules.reviews)) == 2


def test_a_review_that_changes_the_code_is_refused_without_its_fields(driver):
    _reviewed_by_index(driver)
    _output(driver, 1, HELPER)
    _one(_part_run(driver, rules.reviews, "S01-02"), INDEX, HELPER, "itself")


# ---- the answer to `destructive`

def _answer(sample, text, about=ONE):
    sample.spec["answers"] = [{"ask": "destructive", "about": about, "answer": text}]


@pytest.fixture
def prune(sample):
    """Five tasks in a row: the branch that deletes, the review, the fix, the second review and the run that deletes."""
    _code(sample)
    session = sample.spec["sprints"][0]["sessions"][0]
    planned, tasks = session["tasks"], sample.files["S01-01"]["tasks"]
    _output(sample, 0)
    sample.task["changes"][0]["home"] = ["src/orchard/parse.py"]
    sample.task["changes"].append(_edits(DRIVER, 1))
    sample.task["steps"][0]["reads"].append(_read(DRIVER))
    for number in (3, 4, 5):
        planned.append({**copy.deepcopy(planned[1]), "number": number, "outputs": [{"path": f"docs/notes{number}.md", "action": "create"}]})
        tasks.append({"number": number, "steps": [{"text": "Read the driver.", "reads": [_read(DRIVER)]}], "criteria": [], "outputs": [{"path": f"docs/notes{number}.md"}]})
    for number, task in enumerate(planned[1:], 1):
        task["depends_on"] = [{"task": f"QZX-S01-01-0{number}", "why": "The code"}]
    tasks[1]["steps"][0]["reads"] += [_read(DRIVER), _read("src/orchard/parse.py")]
    tasks[3]["steps"][0]["reads"].append(_read("src/orchard/parse.py"))
    tasks[4]["steps"][0]["runs"] = [{"command": "echo start"}, {"command": RUN}]
    tasks[4]["effects"] = [{"step": 1, "kind": "delete", "target": "data/rows.csv"}]
    _answer(sample, f"yes: rows of last year; review: {INDEX}; fix: QZX-S01-01-03; second review: S01-01-04")
    return sample


def _tasks(sample):
    return sample.files["S01-01"]["tasks"]


@pytest.mark.parametrize("about", [ONE, f"{ONE}.outputs", f"plan.{ONE}", "sprints[0].sessions[0].tasks[0]", FIRST])
def test_the_correct_order_of_the_five_places_passes(prune, about):
    _answer(prune, prune.spec["answers"][0]["answer"], about)
    assert _run(prune, rules.destructive_order) == []
    prune.spec["sprints"][0]["sessions"][0]["tasks"][4]["depends_on"] = []
    _one(_run(prune, rules.destructive_order), "QZX-S01-01-05", "QZX-S01-01-04", "second review")


@pytest.mark.parametrize("kind, count", [("delete", 1), ("paid", 0), ("live", 0), ("run once", 0), ("hook", 0)])
def test_each_run_of_a_step_that_deletes_counts(prune, kind, count):
    """The step of a paid effect holds one run, so only the first one is looked at."""
    prune.spec["sprints"][0]["sessions"][0]["tasks"][4]["depends_on"] = []
    _tasks(prune)[4]["effects"][0]["kind"] = kind
    assert len(_run(prune, rules.destructive_order)) == count


@pytest.mark.parametrize("k, early, late", [(1, FIRST, INDEX), (2, INDEX, "QZX-S01-01-03"), (3, "QZX-S01-01-03", "QZX-S01-01-04")])
def test_each_pair_out_of_order_is_refused_with_both_ids(prune, k, early, late):
    planned = prune.spec["sprints"][0]["sessions"][0]["tasks"]
    planned[k]["depends_on"] = []
    # Without a shared file nothing else gives the order.
    if k == 1:
        planned[0]["outputs"], prune.task["outputs"] = [{"path": "tools/other.py", "action": "edit"}], [{"path": "tools/other.py"}]
        _tasks(prune)[1]["steps"][0]["reads"].append(_read("tools"))
        errors = [e for e in _run(prune, rules.destructive_order) if "does not read" not in e]
        assert errors == []  # the review reads the folder of the code, and this gives the order
        _tasks(prune)[1]["steps"][0]["reads"].pop()
        errors = [e for e in _run(prune, rules.destructive_order) if "must come after" in e]
    else:
        errors = _run(prune, rules.destructive_order)
    _one(errors, early, late, "must come after")


def test_the_second_review_behind_the_first_live_run_is_refused(prune):
    _answer(prune, f"yes: rows; review: {INDEX}; fix: QZX-S01-01-03; second review: QZX-S01-01-05")
    _tasks(prune)[3]["steps"][0]["runs"] = [{"command": RUN}]
    _tasks(prune)[3]["effects"] = [{"step": 1, "kind": "live", "target": "the service"}]
    _tasks(prune)[4].pop("effects")
    _tasks(prune)[4]["steps"][0]["reads"].append(_read("src/orchard/parse.py"))
    _one(_run(prune, rules.destructive_order), "QZX-S01-01-04", "QZX-S01-01-05", "live")


def test_a_run_of_other_code_may_come_first(prune):
    prune.index["steps"][0]["runs"] = [{"command": f"python {HELPER}"}]
    prune.index["effects"] = [{"step": 1, "kind": "live", "target": "the service"}]
    assert _run(prune, rules.destructive_order) == []


def test_the_places_are_not_judged_while_their_session_has_no_fields_yet(prune):
    for task in prune.spec["sprints"][0]["sessions"][0]["tasks"][1:]:
        task["depends_on"] = []
    prune.report["steps"] = [{"text": "Look."}, {"text": "Start it.", "runs": [{"command": RUN}]}]
    prune.report["effects"] = [{"step": 2, "kind": "delete", "target": "data/rows.csv"}]
    assert _part_run(prune, rules.destructive_order, "S01-02") == []
    assert _part_run(prune, rules.destructive_order, "S01-01") != []


@pytest.mark.parametrize("k, name", [(1, INDEX), (3, "QZX-S01-01-04")])
def test_both_reviews_read_the_code_of_the_branch(prune, k, name):
    _tasks(prune)[k]["steps"][0]["reads"] = [_read("docs/orchard-guide.md")]
    _one(_run(prune, rules.destructive_order), name, "does not read", DRIVER)


def test_one_task_cannot_be_the_review_and_the_fix(prune):
    _answer(prune, f"yes: rows; review: {INDEX}; fix: {INDEX}; second review: QZX-S01-01-04")
    _one(_run(prune, rules.destructive_order), INDEX, "must come after")


def test_a_no_for_a_task_that_deletes_is_refused(prune):
    _answer(prune, "no because it only reads")
    assert _run(prune, rules.destructive_order) == []
    prune.task["effects"] = [{"step": 1, "kind": "live", "target": "x"}]
    assert _run(prune, rules.destructive_order) == []
    prune.task["effects"] = [{"step": 1, "kind": "delete", "target": "data/rows.csv"}]
    _one(_run(prune, rules.destructive_order), "plan.answers[0]", "`no`", FIRST, "delete")


# ---- both rules

def test_a_task_that_has_started_is_not_judged(driver):
    driver.task["steps"][1]["reads"] = []
    assert len(_run(driver, rules.reviews)) == 1
    _recovery(driver, "IN_PROGRESS", "PENDING")
    assert _run(driver, rules.reviews) == []


def test_resolve_runs_both_rules_and_leaves_version_1_alone(driver, tmp_path):
    driver.task["steps"][1]["reads"] = [_read(DRIVER)]
    driver.task["effects"].append({"step": 4, "kind": "delete", "target": "data/rows.csv"})
    _answer(driver, "no because it only reads")
    errors = driver.errors()
    assert len([e for e in errors if "'before'" in e and HELPER in e]) == 1
    assert len([e for e in errors if "`no`" in e]) == 1
    assert pf.resolve(make_spec(), {}, tmp_path) == []


def test_a_plan_without_a_root_gives_no_traceback(driver):
    spec = driver.derived()[0]
    tasks = list(pf._walk(spec, None, None))
    for rule in (rules.reviews, rules.destructive_order):
        rule(spec, None, None, tasks, [], [])


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None, "absent"], ids=["number", "text", "list", "object", "null", "absent"])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(prune, wrong):
    prune.index["steps"][0]["runs"] = [{"command": RUN}]
    prune.index["effects"] = [_effect(1, FIRST)]
    spec = prune.merged()
    places = {tuple("" if isinstance(key, int) else key for key in at): at for at in base._fields_of(spec)}
    for at in places.values():
        one = copy.deepcopy(spec)
        above = one
        for key in at[:-1]:
            above = above[key]
        if wrong == "absent":
            del above[at[-1]]
        else:
            above[at[-1]] = wrong
        tasks = list(pf._walk(one, prune.config, prune.root))
        for rule in (rules.reviews, rules.destructive_order):
            rule(one, prune.config, prune.root, tasks, [], [])


@pytest.mark.parametrize(("files", "count"), [([DRIVER, HELPER], 0), ([DRIVER], 1)])
def test_a_review_can_name_its_files_by_a_list_fact(driver, files, count):
    driver.spec["facts"].append({"id": "f", "kind": "set", "value": files, "from": "assumption"})
    driver.task["steps"][1]["reads"] = [_read("{fact:f}")]
    errors = _run(driver, rules.reviews)
    assert len(errors) == count and all(f"does not read {HELPER}," in error for error in errors)
