"""Tests for scripts/plan_limit_rules.py: the turns of a delegated task, and the size of its files, of its work and of a plan file."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_limit_rules as rules
import scaffold_plan as sp
import test_plan_fields as base
import turn_estimate
from test_plan_fields import AT, _one, _read, _recovery
from test_scaffold_plan import make_spec

sample = base.sample
LIMIT = turn_estimate.turn_limit(rules.PLUGIN)
SAMPLE_CALLS = 11  # the first task of the sample, with the commands that the build adds


def _turns(sample, mode="DELEGATED", notes=None):
    """The errors of this rule alone behind `derive`, which gives each check its id, for a plan whose first session has this mode."""
    spec = sample.derived()[0]
    spec["sprints"][0]["sessions"][0]["mode"] = mode
    errors = []
    rules.turns(spec, sample.config, sample.root, list(pf._walk(spec, sample.config, sample.root)), errors, [] if notes is None else notes)
    return errors


def _outputs(sample, count):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"] += [{"path": f"docs/rows-{k}.md", "action": "create"} for k in range(count)]


def _reads(sample, count):
    """More parts that the first step reads. Each one is one call, and the build adds no command for it."""
    reads = sample.task["steps"][0]["reads"]
    reads += [{"path": "docs/orchard-guide.md", "part": f"## P{len(reads) + k}", "for": "x"} for k in range(count)]


def test_a_delegated_task_with_70_outputs_and_no_stops_is_refused(sample):
    _outputs(sample, 70)
    sample.spec["sprints"][0]["sessions"][0]["mode"] = "DELEGATED"
    found = [error for error in sample.errors() if "tool calls" in error]
    _one(found, f"{AT}: the task needs about 151 tool calls (1 reads + 72 edits + 0 runs + 78 checks)", "in 1 dispatch,", f"limit {LIMIT}, 80 percent {4 * LIMIT // 5}", "`stops`")


def test_the_same_task_in_the_main_session_passes(sample):
    _outputs(sample, 70)
    assert _turns(sample, "DIRECT") == [] and len(_turns(sample)) == 1
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = "main session, because step 1 needs a browser"
    assert _turns(sample) == []


def test_exactly_80_percent_passes_and_one_call_more_does_not(sample):
    _reads(sample, 4 * LIMIT // 5 - SAMPLE_CALLS)
    assert _turns(sample) == []
    _reads(sample, 1)
    _one(_turns(sample), f"about {4 * LIMIT // 5 + 1} tool calls")


def test_the_commands_that_the_build_adds_count(sample):
    _reads(sample, 4 * LIMIT // 5 - SAMPLE_CALLS)
    typed = turn_estimate.estimate([], sample.merged()["sprints"][0]["sessions"][0]["tasks"][0]).total
    assert typed < 4 * LIMIT // 5 and _turns(sample) == []
    _outputs(sample, 1)  # one edit, and one check of its size
    _one(_turns(sample), f"about {4 * LIMIT // 5 + 2} tool calls")


def test_fields_that_give_no_command_yet_leave_a_note_and_the_typed_count(sample):
    _outputs(sample, 70)
    del sample.task["criteria"][0]["checks"][0]["command"]
    notes = []
    _one(_turns(sample, notes=notes), "+ 72 edits + 0 runs + 4 checks)")
    _one(notes, "the turns of QZX-S01-01-01 leaves out the commands that the build adds", "nothing settles the check")


def test_stops_bring_each_dispatch_under_the_limit(sample):
    _reads(sample, 2 * (4 * LIMIT // 5) - SAMPLE_CALLS)
    sample.task["stops"] = [{"after_step": 1, "leaves": "The first files"}]
    assert _turns(sample) == []
    _reads(sample, 7)
    _one(_turns(sample), "in 2 dispatches, which is 44 for each one")
    sample.task["stops"] = [{"after_step": 2, "leaves": "All files"}]  # behind the last step no second dispatch starts
    _one(_turns(sample), "in 1 dispatch,")


def test_two_spellings_of_one_read_count_once(sample):
    sample.spec["facts"].append({"id": "guide", "kind": "name", "value": "docs/orchard-guide.md", "from": "assumption"})
    sample.task["steps"][0]["reads"] += [{"path": path, "part": f"## P{k}", "for": "x"} for k in range(4 * LIMIT // 5) for path in ("docs/orchard-guide.md", "{fact:guide}")]
    _one(_turns(sample), f"({4 * LIMIT // 5 + 1} reads")


def test_a_task_that_has_started_keeps_its_size(sample):
    _outputs(sample, 70)
    _recovery(sample, "IN_PROGRESS", "PENDING")
    assert _turns(sample) == []


def test_an_agent_file_without_a_limit_gives_a_note(sample, monkeypatch, tmp_path):
    _outputs(sample, 70)
    monkeypatch.setattr(rules, "PLUGIN", tmp_path)
    notes = []
    assert _turns(sample, notes=notes) == [] and len(notes) == 1 and "names none" in notes[0]


def test_a_plan_of_version_1_is_not_counted(tmp_path):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["mode"] = "DELEGATED"
    assert pf.resolve(spec, {}, tmp_path) == []


# ---- a file, a task and a window over their limit

INDEX = "sprint[0].session[0].task[1]"
GUIDE, NOTES = "docs/orchard-guide.md", "docs/index-notes.md"
WARN = 22_000


def _fill(sample, path, tokens):
    """A file of this many tokens, by the ratio of dense text, which keeps the text that the sample names in it."""
    held = base.PARTS.get(path, "# Notes\n")
    rows = "\n" + "A crate of rows takes one line of it.\n" * 5_000
    (sample.root / path).write_bytes((held + rows)[:round(tokens * 2.6)].encode("utf-8"))


def _limits(sample, config=None, lint=False):
    """The errors of this rule alone, or with `lint` those of the lint on the limits."""
    sample.hold_parts()
    config = {**sample.config, **(config or {})}
    spec, errors = sample.derived(config=config)
    assert errors == []
    if lint:
        return [error for error in sp.lint_spec(spec, sp.DEFAULT_TEMPLATES, sample.root, config=config) if "over_limit" in error]
    rules.limits(spec, config, sample.root, list(pf._walk(spec, config, sample.root)), errors, [])
    return errors


def _entry(task, choice, what, why="none, because nobody edits the file again"):
    task["over_limit"] = [{"what": what, "choice": choice, "why": why}]


def _backlog(sample, status="OPEN"):
    folder = sample.root / "planwise" / "Backlog"
    folder.mkdir(exist_ok=True)
    (folder / "BB-012-SplitNotes.md").write_text(f"---\nid: BB-012\nstatus: {status}\n---\n\n# Split\n", encoding="utf-8")
    sample.config.update(_backlog_dir=folder, _archive_dir=folder / "Archive")


def test_a_whole_read_of_a_large_file_with_the_choice_1m_is_refused(sample):
    _fill(sample, GUIDE, 30_000)
    sample.task["steps"][0]["reads"][0].pop("part")
    _one(_limits(sample, lint=True), f"{AT}.over_limit: {GUIDE} holds 30,000 tokens today")
    assert _limits(sample) == [], "the lint reports the missing entry"
    _entry(sample.task, "1M", GUIDE)
    _one(_limits(sample), f"{AT}.over_limit[0]: 'choice' is 1M, and {GUIDE} crosses only a limit of the Read tool", "30,000 tokens")
    _entry(sample.task, "paged read", GUIDE)
    assert _limits(sample) == []


def test_a_read_of_a_part_owes_no_entry_and_may_not_choose_1m(sample):
    _fill(sample, GUIDE, 30_000)
    assert _limits(sample) == []
    _entry(sample.task, "1M", GUIDE)
    _one(_limits(sample), "'choice' is 1M")


def test_a_large_file_that_only_a_source_names_owes_an_entry(sample):
    _fill(sample, "docs/limits.md", 30_000)
    check = sample.task["criteria"][0]["checks"][0]
    check["expect_from"] = "docs/limits.md"
    _one(_limits(sample), "docs/limits.md holds about 30,000 tokens before this task")
    _entry(sample.task, "paged read", "docs/limits.md")
    assert _limits(sample) == [] and _limits(sample, lint=True) == []
    del sample.task["over_limit"]
    check["expect_from"] = 'docs/limits.md "A crate of rows"'
    assert _limits(sample) == []
    check.pop("expect_from")
    sample.task["claims"][0]["source"] = {"path": "docs/limits.md"}
    _entry(sample.task, "paged read", "docs/limits.md")
    assert _limits(sample) == [] and _limits(sample, lint=True) == []


def _grows(sample, today, by, choice=None, why="none, because nobody edits the file again"):
    _fill(sample, NOTES, today)
    sample.index["outputs"][0].update(adds_bytes=round(by * 2.6), size_from="docs/orchard-guide.md")
    sample.index.pop("over_limit", None)
    if choice:
        _entry(sample.index, choice, NOTES, why)


@pytest.mark.parametrize(("by", "owed"), [(890, False), (910, True), (6_000, True)])
def test_a_file_that_grows_to_its_limit_owes_an_entry(sample, by, owed):
    _grows(sample, 20_000, by)
    assert _limits(sample, lint=True) == []
    errors = _limits(sample)
    if owed:
        _one(errors, f"{INDEX}.over_limit: {NOTES} holds about 20,000 tokens before this task and about {20_000 + by:,} behind it", "`split`")
    else:
        assert errors == []


@pytest.mark.parametrize(("choice", "ok"), [("split", True), ("BB-012", True), ("paged read", False), ("1M", False)])
def test_only_a_split_or_a_backlog_item_settles_a_growth(sample, choice, ok):
    _backlog(sample)
    _grows(sample, 20_000, 6_000, choice)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0].update({"split": ["keys-a.md", "keys-b.md"]} if choice == "split" else {})
    if ok:
        assert _limits(sample) == []
    else:
        _one(_limits(sample), f"{INDEX}.over_limit[0]: 'choice' is {choice}")


@pytest.mark.parametrize(("why", "ok"), [("BB-012 splits it", True), ("none, because the page is an archive", True), ("no split helps a list", True), ("it is long", False), ("BB-099 splits it", False)])
def test_a_paged_read_of_an_edited_file_names_the_item_that_splits_it(sample, why, ok):
    _backlog(sample)
    _grows(sample, 24_000, 100, "paged read", why)
    if ok:
        assert _limits(sample) == []
    else:
        _one(_limits(sample), f"{INDEX}.over_limit[0]: 'why'", "BB-099" if "BB" in why else "the backlog item that will split")


@pytest.mark.parametrize(("choice", "status", "said"), [("BB-012", "OPEN", None), ("BB-099", "OPEN", "BB-099"), ("BB-012", "COMPLETE", "the status COMPLETE")])
def test_a_backlog_id_has_an_item_file_that_is_open(sample, choice, status, said):
    _backlog(sample, status)
    _grows(sample, 24_000, 100, choice)
    if said:
        _one(_limits(sample), f"{INDEX}.over_limit[0]: 'choice' names {choice}", said)
    else:
        assert _limits(sample) == []


@pytest.mark.parametrize(("today", "by", "ok"), [(20_000, 100, False), (20_000, 900, False), (20_000, 910, True), (20_950, -5_000, True), (24_000, -10_000, True)])
def test_an_entry_for_a_file_that_stays_under_the_limit_is_refused(sample, today, by, ok):
    """A file of 95 percent and more today owes the entry by the lint, also when the task makes it shorter."""
    _backlog(sample)
    _grows(sample, today, by, "BB-012")
    assert _limits(sample, lint=True) == []
    if ok:
        assert _limits(sample) == []
    else:
        _one(_limits(sample), f"{INDEX}.over_limit[0]: nothing needs this entry", NOTES)


def test_the_work_of_earlier_tasks_counts(sample):
    outs = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"]
    outs.append({"path": NOTES, "action": "edit"})
    sample.task["outputs"].append({"path": NOTES, "adds_bytes": 13_000, "size_from": GUIDE})
    _grows(sample, 14_000, 3_000)
    _one(_limits(sample), f"{INDEX}.over_limit: {NOTES} holds about 19,000 tokens before this task and about 22,000 behind it")
    _recovery(sample, "COMPLETE", "PENDING")
    assert _limits(sample) == [], "the disk shows the work of the first task"


def test_a_whole_read_behind_the_growth_owes_an_entry(sample):
    _grows(sample, 20_000, 3_000, "split")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["split"] = ["keys-a.md", "keys-b.md"]
    sample.report["steps"][0]["reads"].append(_read(NOTES))
    _one(_limits(sample), f"sprint[0].session[1].task[0].over_limit: {NOTES} holds about 23,000 tokens", "`part`")


def test_a_new_file_over_the_limit_owes_an_entry(sample):
    sample.task["outputs"][1].update(adds_bytes=90_000, size_from=GUIDE)
    _one(_limits(sample), f"{AT}.over_limit: docs/parse-notes.md", "behind it")
    sample.task["outputs"][1].update(adds_bytes=9_000)
    assert _limits(sample) == []


@pytest.mark.parametrize(("cap", "by", "owed"), [("90000 bytes", 1_000, False), ("60000 bytes", 1_000, False), ("60000 bytes", 2_500, True), ("1500 lines", 0, True)])
def test_a_cap_replaces_both_limits(sample, cap, by, owed):
    _fill(sample, NOTES, 21_500 if cap.startswith("9") else 21_000)
    sample.index["outputs"][0].update(adds_bytes=by, size_from=GUIDE, cap=cap)
    errors = _limits(sample) + _limits(sample, lint=True)
    assert len(errors) == owed, errors


def test_a_task_that_brings_a_file_under_its_cap_owes_no_entry(sample):
    _fill(sample, NOTES, 30_000)
    sample.index["outputs"][0].update(adds_bytes=-30_000, size_from=GUIDE, cap="60000 bytes")
    assert _limits(sample) + _limits(sample, lint=True) == []
    _entry(sample.index, "paged read", NOTES)
    _one(_limits(sample), f"{INDEX}.over_limit[0]: nothing needs this entry")


def test_a_task_over_the_target_owes_an_entry_and_one_under_it_none(sample):
    sample.hold_parts()
    spec = sample.derived()[0]
    session = spec["sprints"][0]["sessions"][0]
    total = pf.price(spec, session, session["tasks"][0], root=sample.root)["total"]

    def errors(target, overhead=0):
        return [error for error in _limits(sample, {"context": {"token_saver_session_target": target, "token_saver_runner_overhead": overhead}}) if AT in error]
    assert errors(total) == [] and errors(total + 5, 5) == []
    _one(errors(total + 4, 5), f"{AT}.over_limit: the task needs about {total:,} tokens, and with 5 for its runner", f"target of {total + 4:,}", "`task`")
    _entry(sample.task, "1M", "task")
    assert errors(total - 1) == []
    _one(errors(total + 1_000), f"{AT}.over_limit[0]: nothing needs this entry", "under its target")


def test_only_a_split_or_another_model_settles_the_window(sample, monkeypatch):
    import dispatch_model_override
    sample.hold_parts()
    spec = sample.derived()[0]
    session = spec["sprints"][0]["sessions"][0]
    total = pf.price(spec, session, session["tasks"][0], root=sample.root)["total"]
    monkeypatch.setattr(dispatch_model_override, "WINDOW_K", {"sonnet": (54_000 + total) / 1000, "opus": 1000.0})
    _entry(sample.task, "1M", "task")
    errors = [error for error in _limits(sample, {"context": {"token_saver_session_target": 1_000}}) if AT in error]
    assert len(errors) == 2 and "no window of 1M" in errors[1]
    assert f"{AT}: " in errors[0] and "window of Sonnet" in errors[0] and "Split the task, or give it another model" in errors[0]
    monkeypatch.setattr(dispatch_model_override, "WINDOW_K", {"sonnet": 1000.0, "opus": 1000.0})
    assert not [error for error in _limits(sample, {"context": {"token_saver_session_target": 1_000}}) if AT in error]


def test_a_started_task_and_a_file_of_an_old_task_are_not_measured(sample):
    _grows(sample, 20_000, 6_000)
    _recovery(sample, "PENDING", "IN_PROGRESS")
    assert _limits(sample) == []
    spec = sample.merged()
    spec["spec_version"], spec["sprints"][0]["sessions"][1]["spec_version"] = 1, 2
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"] = ["docs/old.md"]
    task = spec["sprints"][0]["sessions"][1]["tasks"][0]
    task["steps"][0]["reads"].append(_read("docs/old.md"))
    _entry(task, "paged read", "docs/old.md")
    errors = []
    rules.limits(spec, sample.config, sample.root, list(pf._walk(spec, sample.config, sample.root)), errors, [])
    assert errors == []


@pytest.mark.parametrize(("tokens", "level"), [(20_800, None), (21_000, "warn"), (24_900, "warn"), (25_100, "hard")])
def test_a_plan_file_names_its_level_and_its_largest_section(tokens, level):
    text = "# Plan\n\n## Rows\n\nA row.\n\n```\n## Fenced\n```\n\n## Keys\n\n"
    found = rules.oversized(text + "x" * (round(tokens * 2.6) - len(text)))
    assert (found and found[0]) == level
    assert found is None or ("`## Keys`" in found[1] and f"{tokens:,}" in found[1])
