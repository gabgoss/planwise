"""Controls for scripts/lint_plan_strategy.py.

Each mutation fixture differs from the positive fixture by one defect, and a
comment names the reference section whose rule the defect breaks.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import lint_plan_strategy as lps

PLAN_ROWS = [
    "| 1 | `ABC-S01-01-Orchestration.md` (this file) | task list |",
    "| 1 | `ABC-S01-01-Recovery.md` | resume point |",
    "| 1 | the task files (Task Files table) | dispatch content |",
    "| 2 | `../ABC-S01-Sprint-Plan.md` | write-set |",
]
REASON = "**Reason:** two Opus tasks (01, 02) and task 02 above 50K."


def task_text(number, agent, tokens, runs_in=None, steps=None):
    marker = f"**Runs In:** {runs_in}\n" if runs_in is not None else ""
    body = f"\n## Execution Steps\n\n{steps}\n" if steps is not None else ""
    return (
        f"# Task: {agent}-Thing{number}\n\n"
        f"**Task ID:** ABC-S01-01-{number:02d}\n"
        f"**Agent:** {agent}\n"
        f"**Estimated Tokens:** ~{tokens}K\n"
        f"{marker}"
        f"**Output:** `Outputs/ABC-S01-01-{number:02d}-Thing.md`\n"
        f"{body}"
    )


def build(tmp_path, *, mode="DELEGATED", reason=REASON, rows=PLAN_ROWS,
          tasks=(("Opus", 40), ("Opus", 62)), task_table=True):
    for number, (agent, tokens, *extra) in enumerate(tasks, start=1):
        name = f"ABC-S01-01-{number:02d}-{agent}-Thing{number}.md"
        (tmp_path / name).write_text(task_text(number, agent, tokens, *extra), encoding="utf-8")
    table = "\n".join(
        f"| {n} | [ABC-S01-01-{n:02d}-{a}-Thing{n}.md](ABC-S01-01-{n:02d}-{a}-Thing{n}.md) | {a} |"
        for n, (a, *_) in enumerate(tasks, start=1)
    )
    text = "\n".join([
        "# Session Orchestration - ABC-S01-01",
        "",
        "## Required Context Files",
        "",
        "| Priority | File | Purpose |",
        "|----------|------|---------|",
        *rows,
        "",
        "## Execution Strategy",
        "",
        f"**Mode:** {mode}",
        reason,
        "",
        "## Task Files",
        "",
        "| # | Task File | Agent |",
        "|---|-----------|-------|",
        table if task_table else "",
        "",
    ])
    orch = tmp_path / "ABC-S01-01-Orchestration.md"
    orch.write_text(text, encoding="utf-8")
    return orch


def run(capsys, *paths):
    code = lps.main([str(p) for p in paths])
    return code, capsys.readouterr().out


def test_positive_delegated_session_with_named_trigger_and_plan_only_context(tmp_path, capsys):
    code, out = run(capsys, build(tmp_path))
    assert code == 0, out
    assert "task files read: 2" in out


def test_mutation_direct_mode_with_two_opus_tasks(tmp_path, capsys):
    # breaks agent-orchestration-delegated.md §1.1: two Opus tasks require DELEGATED
    code, out = run(capsys, build(tmp_path, mode="DIRECT", tasks=(("Opus", 40), ("Opus", 30))))
    assert code == 1, out
    assert "[§1.1 strategy] 2 Opus tasks (1, 2)" in out
    assert "the mode is DIRECT" in out


def test_mutation_direct_mode_with_one_task_over_50k(tmp_path, capsys):
    # breaks agent-orchestration-delegated.md §1.1: a task over 50K requires DELEGATED
    code, out = run(capsys, build(tmp_path, mode="DIRECT", tasks=(("Sonnet", 40), ("Opus", 62))))
    assert code == 1, out
    assert "tasks over 50K (2: 62K)" in out


def test_mutation_delegated_without_a_named_trigger(tmp_path, capsys):
    # breaks agent-orchestration-delegated.md §1.1: "for consistency" names no trigger
    code, out = run(capsys, build(tmp_path, reason="**Reason:** for consistency."))
    assert code == 1, out
    assert "DELEGATED names no trigger" in out


def test_a_checked_trigger_item_names_the_trigger(tmp_path, capsys):
    reason = "- [x] Session has 2 or more Opus tasks"
    code, out = run(capsys, build(tmp_path, reason=reason))
    assert code == 0, out


def test_mutation_execution_input_row_in_delegated_required_context(tmp_path, capsys):
    # breaks agent-orchestration-delegated.md §1.3: a DELEGATED Required Context lists plan files only
    rows = PLAN_ROWS + ["| 1 | `../ABC-S01-Execution-Input-Part-1-Tree.md` | conventions |"]
    code, out = run(capsys, build(tmp_path, rows=rows))
    assert code == 1, out
    assert "[§1.3 context-boundary]" in out
    assert "../ABC-S01-Execution-Input-Part-1-Tree.md" in out
    assert "ABC-S01-01-Orchestration.md:11:" in out


def test_boundary_applies_only_to_delegated(tmp_path, capsys):
    rows = PLAN_ROWS + ["| 1 | `references/some-rule.md` | rules |"]
    tasks = (("Sonnet", 30), ("Sonnet", 20))
    code, out = run(capsys, build(tmp_path, mode="DIRECT", rows=rows, tasks=tasks))
    assert code == 0, out


def test_sibling_task_files_are_read_without_a_task_files_table(tmp_path, capsys):
    # breaks agent-orchestration-delegated.md §1.1: two Opus tasks under DIRECT
    orch = build(tmp_path, mode="DIRECT", task_table=False)
    code, out = run(capsys, orch)
    assert code == 1, out
    assert "task files read: 2" in out


def test_usage_missing_orchestration_exits_2(tmp_path, capsys):
    code, out = run(capsys, tmp_path / "absent-Orchestration.md")
    assert code == 2
    assert "error: cannot read" in out


def test_usage_no_task_files_at_all_exits_2(tmp_path, capsys):
    orch = tmp_path / "ABC-S01-01-Orchestration.md"
    orch.write_text("# Session Orchestration\n\nNo sections, no tables.\n", encoding="utf-8")
    code, out = run(capsys, orch)
    assert code == 2
    assert "no task files found" in out


def test_no_strategy_or_context_section_is_read_not_crashed(tmp_path, capsys):
    orch = build(tmp_path, tasks=(("Sonnet", 30),))
    text = orch.read_text(encoding="utf-8")
    text = text.replace("## Execution Strategy", "## Notes").replace("## Required Context Files", "## Other")
    orch.write_text(text.replace("**Mode:** DELEGATED", ""), encoding="utf-8")
    code, out = run(capsys, orch)
    assert code == 0, out


def test_usage_task_files_link_to_a_missing_file_exits_2(tmp_path, capsys):
    orch = build(tmp_path)
    next(tmp_path.glob("*-01-Opus-*.md")).unlink()
    code, out = run(capsys, orch)
    assert code == 2
    assert "names a missing file" in out


# The main-session marker: session-plan-requirements.md § Execution Strategy (Set by Planner)
ASKS = "main session, because step 2 asks the user"
ASK_STEPS = "1. Read the list.\n2. Ask the user which row to keep."


def marked(runs_in=ASKS, steps=ASK_STEPS, *, tokens=40):
    """One Opus task with a main-session marker and its Execution Steps."""
    return ("Opus", tokens, runs_in, steps)


def test_two_marked_opus_tasks_do_not_fire_under_direct(tmp_path, capsys):
    orch = build(tmp_path, mode="DIRECT", tasks=(marked(), marked(tokens=62)))
    code, out = run(capsys, orch)
    assert code == 0, out
    assert "task files read: 2, main-session tasks: 2" in out
    assert f"{orch}: main-session task 1 (asks the user, step 2)" in out
    assert f"{orch}: main-session task 2 (asks the user, step 2)" in out


def test_an_unmarked_session_prints_a_zero_marker_count(tmp_path, capsys):
    code, out = run(capsys, build(tmp_path))
    assert code == 0, out
    assert "task files read: 2, main-session tasks: 0" in out


@pytest.mark.parametrize(
    "runs_in, steps",
    [
        ("main session, because step 1 starts agents", "1. Dispatch one runner for each row."),
        ("main session, because step 1 starts agents", "1. Start two subagents."),
        ("main session, because step 1 starts agents", "1. Call the Agent tool once."),
        ("main session, because step 1 runs a skill", "1. Run `/planwise review` on the plan."),
        ("main session, because step 1 runs a skill", "1. Invoke the Skill tool."),
        ("main session, because step 1 asks the user", "1. Put the choice to AskUserQuestion."),
        ("main session, because step 5b asks the user", "5. Prepare.\n5b. Ask the user."),
        ("main session, because step 2 asks the user",
         "1. Read.\n2. Close the gate:\n   - show the user both rows."),
        ("main session, because step 1 runs a skill",
         "1. Run the command below.\n\n   ```\n   /planwise doctor in a Skill call\n   ```"),
        ("main session, because step 2 asks the user",
         "### Step 1: Read\n\n1. Open the list.\n\n### Step 2: Decide\n\nAsk the user to pick."),
        ("main session, because step 1 asks the user. <!-- why -->", "1. Ask the user."),
        ("main session, because step 1 starts agents",
         "1. Start [the agent](agents/task-runner.md) once."),
    ],
)
def test_each_cause_is_honoured_when_its_step_shows_it(tmp_path, capsys, runs_in, steps):
    tasks = (marked(runs_in, steps), ("Opus", 30))
    code, out = run(capsys, build(tmp_path, mode="DIRECT", tasks=tasks))
    assert code == 0, out
    assert "main-session tasks: 1" in out


@pytest.mark.parametrize(
    "runs_in, steps, message",
    [
        ("main session, because step 2 needs a person", ASK_STEPS,
         'cause "needs a person" is not one of starts agents, runs a skill, asks the user'),
        ("main session, because step 7 asks the user", ASK_STEPS,
         "cites step 7, which its Execution Steps do not hold"),
        ("main session, because step 1 asks the user", ASK_STEPS, "cites step 1, which names no"),
        ("main session, because step 1 starts agents", ASK_STEPS, "cites step 1, which names no"),
        ("main session, because step 1 runs a skill", "1. Read `/tmp/a/list.md`.",
         "cites step 1, which names no"),
        ("main session, because step 2 asks the user", None,
         "cites step 2, which its Execution Steps do not hold"),
        ("main session, because step 3 asks the user",
         "### Step 1: Read\n\n3. Ask the user.", "cites step 3, which its Execution Steps do not hold"),
        ("main session", ASK_STEPS, "does not read"),
        ("main session, because it asks the user", ASK_STEPS, "does not read"),
        ("a subagent", ASK_STEPS, "does not read"),
        # a path or a file name is not evidence
        ("main session, because step 1 asks the user", "1. Read `C:\\Users\\me\\data.csv`.",
         "cites step 1, which names no"),
        ("main session, because step 1 starts agents",
         "1. Edit `agents/task-runner.md` and dispatch_preflight.py.",
         "cites step 1, which names no"),
        ("main session, because step 1 runs a skill", "1. Edit skills/planwise/SKILL.md.",
         "cites step 1, which names no"),
        ("main session, because step 1 runs a skill", "1. Empty `/tmp` first.",
         "cites step 1, which names no"),
        # a paragraph after the list is not part of the last step
        ("main session, because step 1 asks the user", "1. Read the list.\n\nDo not ask the user.",
         "cites step 1, which names no"),
        # step 1.5 is not step 1
        ("main session, because step 1 asks the user",
         "### Step 1: Read\n\n### Step 1.5: Ask the user.", "cites step 1, which names no"),
    ],
)
def test_mutation_bad_marker_is_reported_and_exempts_nothing(
    tmp_path, capsys, runs_in, steps, message
):
    tasks = (marked(runs_in, steps), ("Opus", 30))
    code, out = run(capsys, build(tmp_path, mode="DIRECT", tasks=tasks))
    assert code == 1, out
    assert "-01-Opus-Thing1.md:6: [§1.1 strategy] task 1:" in out
    assert message in out
    assert "2 Opus tasks (1, 2)" in out
    assert "main-session tasks: 0" in out


def rewrite_first_task(tmp_path, old, new):
    task = next(tmp_path.glob("*-01-Opus-*.md"))
    text = task.read_text(encoding="utf-8")
    assert text.count(old) == 1
    task.write_text(text.replace(old, new), encoding="utf-8")


@pytest.mark.parametrize(
    "label", ["**Runs in:**", "> **Runs In:**", "- **Runs In:**", "**Runs In**:"]
)
def test_mutation_a_misspelled_marker_label_is_reported(tmp_path, capsys, label):
    orch = build(tmp_path, mode="DIRECT", tasks=(marked(), ("Opus", 30)))
    rewrite_first_task(tmp_path, "**Runs In:**", label)
    code, out = run(capsys, orch)
    assert code == 1, out
    assert "task 1: **Runs In:** does not read" in out
    assert "2 Opus tasks (1, 2)" in out


def test_mutation_a_second_marker_line_is_reported(tmp_path, capsys):
    orch = build(tmp_path, mode="DIRECT", tasks=(marked(), ("Opus", 30)))
    rewrite_first_task(tmp_path, "**Output:**", "**Runs In:** a subagent\n**Output:**")
    code, out = run(capsys, orch)
    assert code == 1, out
    assert "-01-Opus-Thing1.md:7: [§1.1 strategy] task 1: **Runs In:** appears 2 times" in out
    assert "2 Opus tasks (1, 2)" in out


def test_mixed_direct_session_names_only_the_unmarked_tasks(tmp_path, capsys):
    tasks = (marked(tokens=62), ("Opus", 30), ("Opus", 62))
    code, out = run(capsys, build(tmp_path, mode="DIRECT", tasks=tasks))
    assert code == 1, out
    assert "2 Opus tasks (2, 3) and tasks over 50K (3: 62K) require DELEGATED" in out
    assert "main-session tasks: 1" in out


def test_mutation_reason_line_claim_exempts_nothing(tmp_path, capsys):
    reason = "**Reason:** DIRECT, both tasks are main session because step 1 asks the user."
    tasks = (("Opus", 40), ("Opus", 30))
    code, out = run(capsys, build(tmp_path, mode="DIRECT", reason=reason, tasks=tasks))
    assert code == 1, out
    assert "2 Opus tasks (1, 2)" in out
    assert "main-session tasks: 0" in out


def test_a_marker_quoted_in_a_fence_is_not_a_marker(tmp_path, capsys):
    steps = "1. Add this line:\n\n```\n**Runs In:** main session\n```"
    tasks = (("Opus", 40, None, steps), ("Sonnet", 20))
    code, out = run(capsys, build(tmp_path, mode="DIRECT", tasks=tasks))
    assert code == 0, out
    assert "main-session tasks: 0" in out


@pytest.mark.parametrize(
    "value, matches",
    [
        ("main session, because step 3 starts agents", True),
        ("main session, because step 12a runs a skill", True),
        ("main session, because step 1 asks the user.", True),
        ("main session, because step 1 needs a person", False),
        ("main session, because step {n} {cause}", False),
        ("a subagent", False),
    ],
)
def test_runs_in_re_is_the_one_valid_form(value, matches):
    assert bool(lps.RUNS_IN_RE.match(value)) is matches
