"""Tests for scripts/plan_mode_rules.py: the mode of a session, the trigger behind it, and a task that cannot be blind."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_mode_rules as rules
import plan_price_rules
import test_plan_fields as base
from test_plan_fields import AT, _one, _read, _recovery
from test_scaffold_plan import make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
MAIN = "main session, because step 1 asks the user"


def _session(sample):
    return sample.spec["sprints"][0]["sessions"][0]


def _mode(sample):
    """(the mode, its reason) of the first session behind `derive`."""
    session = sample.derived()[0]["sprints"][0]["sessions"][0]
    return session.get("mode"), session.get("mode_reason")


def _errors(sample):
    """The errors of `resolve` on the mode and on a blind task."""
    return [error for error in sample.errors() if "'mode'" in error or "'blind_to'" in error]


def _two_opus(sample):
    for task in _session(sample)["tasks"]:
        task["agent"] = "Opus"


def _chain(sample):
    sample.index["steps"][0]["reads"].append(_read("docs/parse-notes.md", part="## Row Format"))


def test_two_opus_tasks_in_the_typed_mode_direct_are_refused(sample):
    _two_opus(sample)
    _session(sample)["mode"] = "DIRECT"
    _one(_errors(sample), "sprint[0].session[0]: 'mode' is DIRECT", "DELEGATED", "2 Opus tasks: QZX-S01-01-01 and QZX-S01-01-02", "mode_reason")


def test_a_typed_mode_that_differs_passes_with_its_reason(sample):
    _two_opus(sample)
    _session(sample).update(mode="DIRECT", mode_reason="The owner watches both tasks")
    assert sample.errors() == [] and _mode(sample) == ("DIRECT", "The owner watches both tasks")


def test_a_session_without_a_trigger_is_direct(sample):
    assert _mode(sample) == ("DIRECT", None)
    _session(sample)["mode"] = "DIRECT"
    assert sample.errors() == []
    _session(sample)["mode"] = "DELEGATED"
    _one(_errors(sample), "'mode' is DELEGATED", "DIRECT", "no trigger holds")


def _large(sample, monkeypatch=None):
    path = sample.root / "docs" / "long.csv"
    path.write_text("pear,plum\n" * 40_000, encoding="utf-8")
    sample.task["steps"][0]["reads"].append(_read("docs/long.csv"))


@pytest.mark.parametrize(("arrange", "told"), [
    (_two_opus, "2 Opus tasks"), (_chain, "output chain: QZX-S01-01-02 uses docs/parse-notes.md of QZX-S01-01-01"),
    (_large, "tokens, which is more than 50,000"), (lambda s: s.spec.update(meta=True), "Meta plan")])
def test_each_trigger_makes_the_session_delegated_and_is_its_reason(sample, arrange, told):
    arrange(sample)
    mode, reason = _mode(sample)
    assert mode == "DELEGATED" and told in reason
    _session(sample)["mode"] = "DELEGATED"
    assert _mode(sample) == (mode, reason), "a typed mode that agrees gets the trigger too"


def test_two_triggers_both_stand_in_the_reason(sample):
    _two_opus(sample)
    _chain(sample)
    assert "2 Opus tasks" in _mode(sample)[1] and "output chain" in _mode(sample)[1]


@pytest.mark.parametrize("arrange", [_two_opus, _chain, _large])
def test_a_task_in_the_main_session_fires_no_trigger_of_count_size_or_chain(sample, arrange):
    arrange(sample)
    _session(sample)["tasks"][0]["runs_in"] = MAIN
    assert _mode(sample) == ("DIRECT", None)


def test_a_task_in_the_main_session_does_not_free_a_meta_plan(sample):
    sample.spec["meta"] = True
    for task in _session(sample)["tasks"]:
        task["runs_in"] = MAIN
    assert _mode(sample)[0] == "DELEGATED"


def test_a_check_and_a_claim_on_the_file_of_an_earlier_task_are_no_chain(sample):
    sample.index["criteria"][0]["checks"][0]["reads"].append("docs/parse-notes.md")
    sample.index["claims"] = [{"kind": "figure", "statement": "Two modules.", "command": "grep -rlc rows src", "counted": "the modules below src"}]
    assert "QZX-S01-01-01" in {row["task"] for row in pf.edges(sample.derived()[0], root=sample.root)["QZX-S01-01-02"]}
    assert _mode(sample) == ("DIRECT", None)


def test_two_tasks_that_only_change_one_file_are_no_chain(sample):
    _session(sample)["tasks"][0]["outputs"].append({"path": "docs/index-notes.md", "action": "edit"})
    sample.index["steps"][0]["reads"], sample.index["criteria"], sample.spec["facts"] = [], [], []
    assert _mode(sample) == ("DIRECT", None)


@pytest.mark.parametrize(("load", "mode"), [(50_000, "DIRECT"), (50_001, "DELEGATED")])
def test_the_size_limit_itself_is_no_trigger(sample, monkeypatch, load, mode):
    addends = {"reads": load - 700, "rules": 400, "output": 300, "work": 90_000}
    monkeypatch.setattr(plan_price_rules, "estimate", lambda *_args: {"addends": addends, "total": load + 90_000})
    found, reason = _mode(sample)
    assert found == mode and (mode == "DIRECT" or "the context load of QZX-S01-01-01 is about 50,001 tokens, which is more than 50,000" in reason)


def test_the_allowance_for_turns_is_no_context_load(sample):
    task = _session(sample)["tasks"][0]
    sample.task["steps"] += [{"text": f"Look at row {k}."} for k in range(60)]
    spec = sample.derived()[0]
    price = pf.price(spec, spec["sprints"][0]["sessions"][0], spec["sprints"][0]["sessions"][0]["tasks"][0], root=sample.root)
    assert task["number"] == 1 and price["addends"]["work"] > 50_000 > price["total"] - price["addends"]["work"]
    assert _mode(sample) == ("DIRECT", None)
    _large(sample)
    assert _mode(sample)[0] == "DELEGATED"


def test_a_blind_task_cannot_run_in_the_main_session(sample):
    task = _session(sample)["tasks"][1]
    task.update(blind_to="01")
    assert _errors(sample) == []
    task["runs_in"] = MAIN
    _one(_errors(sample), f"{AT[:-3]}[1]: 'blind_to' and 'runs_in'", "main session knows")


def test_a_session_whose_tasks_have_all_started_keeps_its_mode(sample):
    _two_opus(sample)
    _session(sample).update(mode="DIRECT")
    _recovery(sample, "COMPLETE", "PENDING")
    assert len(_errors(sample)) == 1
    _recovery(sample, "COMPLETE", "IN_PROGRESS")
    assert _errors(sample) == []


def test_a_second_derive_changes_nothing(sample):
    _large(sample)
    _two_opus(sample)
    spec = sample.derived()[0]
    before = copy.deepcopy(spec)
    pf.derive(spec, sample.root, config=sample.config)
    assert spec == before


def test_a_session_of_version_1_keeps_its_mode(sample):
    late = {**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2}
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    spec = sample.derived()[0]
    first, second, third = spec["sprints"][0]["sessions"]
    assert [first, second] == make_spec()["sprints"][0]["sessions"] and third["mode"] == "DIRECT"


def test_a_name_that_a_task_wires_into_its_own_output_is_no_chain(sample):
    for task in _session(sample)["tasks"]:
        task["outputs"].append({"path": "src/orchard/index.py", "action": "edit"})
    sample.index["steps"][0]["reads"], sample.index["criteria"], sample.spec["facts"], sample.task["claims"] = [], [], [], []
    sample.index["changes"].append({"kind": "new name", "new": "sort_rows(rows)", "home": ["src/orchard/index.py"], "wired_at": ["src/orchard/index.py"]})
    assert _mode(sample) == ("DIRECT", None)
    assert "QZX-S01-01-01" in {row["task"] for row in pf.edges(sample.derived()[0], root=sample.root)["QZX-S01-01-02"]}


@pytest.mark.parametrize(("blind_to", "count"), [("-", 0), ("none", 0), ("`None`", 0), ("01, census:rows", 1), ("census:rows", 1)])
def test_a_word_for_nothing_makes_no_blind_task(sample, blind_to, count):
    _session(sample)["tasks"][1].update(blind_to=blind_to, runs_in=MAIN)
    assert len(_errors(sample)) == count


def _early(sample, *sessions):
    """The errors of `modes` while only these sessions have their fields."""
    sample.load()
    spec, errors = sample.load(sessions=list(sessions))[0], []
    rules.modes(spec, sample.config, sample.root, list(pf._walk(spec, sample.config, sample.root)), errors, [])
    return errors


def test_a_mode_waits_for_the_fields_that_can_give_its_trigger(sample):
    _chain(sample)
    _session(sample)["mode"] = "DELEGATED"
    assert sample.errors() == [] == _early(sample, "S01-02")
    _session(sample)["mode"] = "DIRECT"
    assert len(_early(sample, "S01-01")) == 1
    _two_opus(sample)
    assert len(_early(sample, "S01-02")) == 1, "the planner's part alone gives this trigger"


@pytest.mark.parametrize("arrange", [_two_opus, _chain, lambda s: s.spec.update(meta=True)])
def test_no_task_is_priced_when_a_cheaper_trigger_holds(sample, monkeypatch, arrange):
    priced, real = [], plan_price_rules.estimate
    del sample.spec["sprints"][0]["sessions"][1]
    del sample.files["S01-02"]
    monkeypatch.setattr(plan_price_rules, "estimate", lambda *args: priced.append(args) or real(*args))
    assert _mode(sample)[0] == "DIRECT" and len(priced) == 2
    priced.clear()
    arrange(sample)
    assert _mode(sample)[0] == "DELEGATED" and priced == []


@pytest.mark.parametrize("mode", [7, ["DIRECT"], {}, "SOLO"])
def test_a_mode_of_a_wrong_form_is_left_to_the_lint(sample, mode):
    spec = sample.merged()
    spec["sprints"][0]["sessions"][0]["mode"] = mode
    errors = []
    rules.modes(spec, sample.config, sample.root, list(pf._walk(spec, sample.config, sample.root)), errors, [])
    assert errors == []


def _cites_a_key(sample, place):
    sample.spec["facts"].append({"id": "best_key", "kind": "handoff", "made_by": "QZX-S01-01-01", "command": "cat key.txt", "counted": "text: the key"})
    if place == "check":
        sample.index["criteria"][0]["checks"][0]["expect"] = ["= {fact:best_key}"]
    elif place == "claim":
        sample.index["claims"] = [{"kind": "status", "statement": "The key is {fact:best_key}."}]
    else:
        sample.index["steps"][0]["text"] = "Sort by {fact:best_key}."


@pytest.mark.parametrize(("place", "chain"), [("check", False), ("claim", False), ("step", True)])
def test_a_value_that_only_a_check_uses_is_no_chain(sample, place, chain):
    _cites_a_key(sample, place)
    assert pf.edges(sample.derived()[0], root=sample.root)["QZX-S01-01-02"] == [{"task": "QZX-S01-01-01", "cause": "cites the fact best_key"}]
    assert _mode(sample) == (("DELEGATED", "output chain: QZX-S01-01-02 cites the fact best_key of QZX-S01-01-01") if chain else ("DIRECT", None))
