"""Tests for scripts/plan_blind_checks.py: a task that judges without a value, and a file that a measured agent reads."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_blind_checks as vc
import plan_checks as pc
import test_plan_checks
import test_typed_build
from test_plan_checks import one, run, tree, write
from test_plan_wording_checks import with_plan

root = test_plan_checks.root  # the fixtures
plan = test_typed_build.plan
CHECK = "blind-values"
RATED = {"outputs": [{"path": "docs/verdicts.md", "action": "create"}], "steps": [{"text": "Rate each row."}]}
COUNT = {"id": "bad_rows", "kind": "measured", "command": "grep -c x docs/rows.md", "value": 4127}
BRIEF = "docs/brief.md"
PAID = "claude -p \"$(cat docs/brief.md)\" > docs/answers.md"


def judge(blind="01", text="Rate each row again.", **more):
    return {"blind_to": blind, "outputs": [{"path": "docs/second.md", "action": "create"}], "steps": [{"text": text, **more.pop("step", {})}], **more}


def reads(path):
    return {"reads": [{"path": path, "for": "The rows"}]}


def experiment(command=PAID, items=(), facts=(), **more):
    """A task that writes a brief, and one that hands it to a paid agent."""
    write_it = {"outputs": [{"path": BRIEF, "action": "create"}], "steps": [{"text": "Write the brief."}]}
    ask = {"outputs": [{"path": "docs/answers.md", "action": "create"}], "steps": [{"text": "Ask the agent.", "runs": [{"command": command}]}],
           "effects": [{"step": 1, "kind": "paid", "target": "the service"}], **more}
    return with_plan(tree([write_it, ask]), items=list(items), facts=list(facts))


def hypothesis(text="The agent skips the second table."):
    return {"id": "H1", "kind": "hypothesis", "statement": text}


def reported(files, root, **more):
    return run(files, root, CHECK, **more)


@pytest.mark.parametrize("data", [b"\xff\xfe\x00", b"x" * (vc.LARGEST + 1)], ids=["encoding", "size"])
def test_a_handed_file_that_the_check_cannot_read_leaves_it_incomplete(root, data):
    done, notes = {}, []
    write(root, {BRIEF: "Read the rows.\n"})
    reported(experiment(), root, ran=done)
    assert CHECK in done
    (root / BRIEF).write_bytes(data)
    done.clear()
    reported(experiment(), root, ran=done, notes=notes)
    assert CHECK not in done and any(CHECK in note and BRIEF in note for note in notes)


def test_the_entry_is_in_the_list_with_its_moments():
    assert [(row["id"], row["versions"], row["moments"], row["severity"]) for row in vc.CHECKS] == [(CHECK, (2,), ("lint", "build", "review", "dispatch"), "ERROR")]
    assert CHECK in {row["id"] for row in pc.CHECKS}


@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_the_entry_reports_its_faulty_sample_and_passes_its_good_one(root, moment):
    held = vc.CHECKS[0]
    assert len(run(held["bad"]["tree"], root, CHECK, at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, CHECK, at=moment) == []


# ---- a task with `blind_to`

@pytest.mark.parametrize("path", ["docs/verdicts.md", "./docs/verdicts.md", "docs\\verdicts.md", "docs/"])
def test_a_step_that_reads_the_output_of_the_withheld_task_is_refused_with_its_field(root, path):
    row = one(reported(tree([RATED, judge(step=reads(path))]), root), "ERROR", "QZX-S01-01-02", "docs/verdicts.md")
    assert (row["field"], row["session"]) == ("task[1].steps[0].reads[0].path", "S01-01")


def test_a_claim_and_a_gate_that_open_the_withheld_file_are_refused(root):
    more = {"claims": [{"id": "K1", "kind": "status", "statement": "x", "command": "grep -c a docs/verdicts.md"}],
            "criteria": [{"text": "x", "checks": [{"command": "wc -l docs/verdicts.md", "expect": ["exit 0"], "fails_on": "today"}]}]}
    assert sorted(row["field"] for row in reported(tree([RATED, judge(**more)]), root)) == ["task[1].claims[0].command", "task[1].criteria[0].checks[0].command"]


@pytest.mark.parametrize("blind", ["-", "none", "", None])
def test_a_task_that_is_not_blind_passes(root, blind):
    assert reported(tree([RATED, judge(blind, step=reads("docs/verdicts.md"))]), root) == []


@pytest.mark.parametrize(("text", "said"), [("Expect {fact:bad_rows} rows.", "cites the fact bad_rows"), ("Expect 4127 rows.", "holds the value"), ("Expect 4,127 rows.", "holds the value"),
                                            ("Compare with {fact:last_count}.", "the fact last_count, which has the value")])
def test_a_text_that_shows_a_withheld_fact_is_refused(root, text, said):
    facts = [COUNT, {"id": "last_count", "kind": "value", "value": 4127, "from": "assumption"}]
    row = one(reported(tree([RATED, judge("census:bad_rows", text)], facts=facts), root), "ERROR", said)
    assert (row["field"], row["command"]) == ("task[1].steps[0].text", text)


@pytest.mark.parametrize("text", ["Expect 41270 rows.", "Read version 3.4127.", "Rate each row again.", "Cite {fact:other}."])
def test_a_text_without_the_withheld_value_passes(root, text):
    facts = [COUNT, {"id": "other", "kind": "value", "value": 12, "from": "assumption"}]
    assert reported(tree([RATED, judge("census:bad_rows", text)], facts=facts), root) == []


def test_a_fact_that_a_withheld_task_makes_is_withheld_too(root):
    made = {**COUNT, "kind": "handoff", "made_by": "QZX-S01-01-01 step 1"}
    one(reported(tree([RATED, judge("01", "Expect {fact:bad_rows} rows.")], facts=[made]), root), "ERROR", "cites the fact bad_rows")
    assert reported(tree([RATED, judge("01", "Expect {fact:bad_rows} rows.")], facts=[COUNT]), root) == []


def test_a_common_word_as_a_withheld_value_counts_only_in_code_marks(root):
    facts = [{"id": "state", "kind": "value", "value": "lost", "from": "assumption"}]
    assert reported(tree([RATED, judge("census:state", "Say which rows are lost.")], facts=facts), root) == []
    assert len(reported(tree([RATED, judge("census:state", "The answer is `lost`.")], facts=facts), root)) == 1


def test_a_line_of_the_task_file_that_shows_the_withheld_file_is_refused(root):
    files = tree([RATED, judge()])
    folder = "Sprint-01-Ledger/Session-01-Rows"
    first = "# Task\n\n**Task ID:** QZX-S01-01-01\n**Blind To:** -\n**Output:** `docs/verdicts.md`\n"
    second = ("# Task\n\n**Task ID:** QZX-S01-01-02\n**Blind To:** 01\n**Output:** `docs/second.md`\n\n## Required Context\n\n| Priority | File | Purpose |\n|---|---|---|\n"
              "| 1 | `docs/verdicts.md` | The rows |\n")
    files = {**files, f"{folder}/QZX-S01-01-01-Sonnet-Task1.md": first, f"{folder}/QZX-S01-01-02-Sonnet-Task2.md": second}
    row = one(reported(files, root), "ERROR", "docs/verdicts.md")
    assert (row["file"], row["line"]) == (f"{folder}/QZX-S01-01-02-Sonnet-Task2.md", 11)
    write(root, {f"planwise/Plans/Ledger/{name}": text for name, text in files.items()}, newline="\r\n")
    assert one(reported(root / "planwise/Plans/Ledger", root), "ERROR")["line"] == 11


def test_a_built_plan_with_a_blind_task_that_sees_nothing_passes(plan):
    plan.spec["sprints"][0]["sessions"][0]["tasks"][1]["blind_to"] = "01"
    plan.fill()
    plan.run("build")
    for moment in ("lint", "build", "dispatch"):
        assert reported(plan.out, plan.root, at=moment) == [], moment


# ---- a measured agent

def with_brief(root, text):
    write(root, {BRIEF: text})


def test_a_brief_that_tells_the_measured_agent_what_the_run_looks_for_is_refused(root):
    with_brief(root, "# Brief\n\nRead the page. The agent skips\nthe second table.\n")
    row = one(reported(experiment(items=[hypothesis()]), root), "ERROR", BRIEF, "the hypothesis H1", "an arm of the experiment")
    assert (row["file"], row["line"], row["field"], row["command"]) == (BRIEF, 3, "task[1].steps[0].runs[0].command", PAID)
    with_brief(root, "# Brief\n\nRead the page and list its tables.\n")
    assert reported(experiment(items=[hypothesis()]), root) == []


@pytest.mark.parametrize("command", ["claude -p < docs/brief.md", "python tools/ask.py --brief=./docs/brief.md", "cd docs && claude -p \"$(cat brief.md)\"", "python tools/ask.py --all docs/", "python tools\\ask.py docs\\brief.md"])
def test_each_way_to_hand_a_file_over_counts(root, command):
    with_brief(root, "The agent skips the second table.\n")
    assert len(reported(experiment(command, items=[hypothesis()]), root)) == 1


@pytest.mark.parametrize("command", ["claude -p hello > docs/brief.md", "claude -p hello --output docs/brief.md", "claude -p docs/brief.md.old", "claude -p hello"])
def test_a_file_that_the_agent_does_not_get_passes(root, command):
    with_brief(root, "The agent skips the second table.\n")
    assert reported(experiment(command, items=[hypothesis()]), root) == []


def test_a_fails_with_an_answer_and_a_verdict_word_are_refused(root):
    words = {"id": "verdicts", "kind": "words", "outcomes": [{"value": "TABLE_LOST: exit 1", "then": "stop"}, {"value": "kept", "then": "go on"}], "from": "assumption"}
    more = {"criteria": [{"text": "x", "checks": [{"command": "python tools/grade.py", "expect": ["exit 0"], "fails_on": "a page", "fails_with": "table two is missing"}]}],
            "verdicts": [{"name": "v", "words": "{fact:verdicts}", "controls": [{"item": "page 3", "answer": "row R7 only"}]}]}
    for text, said in (("Take care: Table two is missing.", "`fails_with`"), ("Page 3 has row R7 only.", "`controls`"), ("Say TABLE_LOST then.", "a verdict word of the fact verdicts"), ("Say `kept` then.", "a verdict word")):
        with_brief(root, f"# Brief\n\n{text}\n")
        assert one(reported(experiment(facts=[words], **more), root), "ERROR", said)["line"] == 3
    with_brief(root, "# Brief\n\nSay which tables you kept, in exit 1 form.\n")
    assert reported(experiment(facts=[words], **more), root) == []


def test_a_common_fails_with_does_not_count(root):
    with_brief(root, "Return exit 1 when the page is empty. An error is fine.\n")
    for common in ("exit 1", "1", "error", "exit code other than 0", "none"):
        more = {"criteria": [{"text": "x", "checks": [{"command": "a", "expect": ["exit 0"], "fails_on": "x", "fails_with": common}]}]}
        assert reported(experiment(**more), root) == [], common


@pytest.mark.parametrize(("text", "count"), [("The file docs/brief.md is the arm with the hint.", 0), ("`brief.md` and `plain.md` are the two arms.", 0), ("The file docs/brief.md stays short.", 1),
                                             ("The arms are docs/other-brief.md and x.", 1)])
def test_a_decision_that_names_the_file_as_an_arm_allows_it(root, text, count):
    with_brief(root, "The agent skips the second table.\n")
    decision = {"id": "D1", "kind": "decision", "statement": text, "reason": "Two texts."}
    assert len(reported(experiment(items=[hypothesis(), decision]), root)) == count


def test_a_typed_text_for_a_brief_that_nobody_wrote_yet_counts(root):
    files = experiment(items=[hypothesis()])
    name = next(name for name in files if name.endswith("-Fields.json"))
    data = json.loads(files[name])
    data["session"]["tasks"][0]["changes"] = [{"kind": "add", "new": "The agent skips the second table."}]
    assert len(reported({**files, name: json.dumps(data)}, root)) == 1


def test_a_step_without_a_paid_effect_passes(root):
    with_brief(root, "The agent skips the second table.\n")
    assert reported(experiment(items=[hypothesis()], effects=[]), root) == []


@pytest.mark.parametrize("odd", [{"blind_to": 7}, {"blind_to": ["01"]}, {"verdicts": [7, {"words": 7, "controls": "x"}]}, {"criteria": [{"checks": 7}]}, {"steps": 7}, {"effects": [{"step": "x", "kind": "paid"}]}])
def test_a_value_of_a_wrong_type_raises_nothing(root, odd):
    with_brief(root, "x\n")
    assert reported(experiment(**odd), root) == []
    assert not [row for row in reported(tree([RATED, {**judge(), **odd}]), root) if "crash" in row["message"]]
