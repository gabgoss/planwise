"""The `NAME CORRECTION:` bullet has one writer and one reader, in different files.

The task runner writes the bullet and the run handler applies it by a rule of the flag-authoring
reference. The three files must agree on the bullet's shape and on the rule's heading.
"""

import re
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"

RUNNER = "agents/task-runner.md"
HANDLER = "handlers/run.md"
CHECKLIST = "templates/orchestration.md"
PROTOCOL = "references/read-confirm-act-protocol.md"
RULE = "references/read-confirm-act-protocol-Part-2-FlagAuthoringSurfaces.md"
HEADING = "A Name Correction Is Applied Before the Next Dispatch"
BULLET_RE = re.compile(r"`(NAME CORRECTION: [^`|]+) \| [^`]+`")


def read(rel):
    return (PLUGIN_ROOT / rel).read_text(encoding="utf-8")


def section(text, start, end):
    assert text.count(start) == 1, start
    return text.split(start)[1].split(end)[0]


def test_the_runner_and_the_rule_name_one_bullet_shape():
    shapes = {rel: set(BULLET_RE.findall(read(rel))) for rel in (RUNNER, RULE)}
    assert shapes == {RUNNER: {"NAME CORRECTION: {old} -> {new}"}, RULE: {"NAME CORRECTION: {old} -> {new}"}}


@pytest.mark.parametrize("start, end", [
    ("After each task completes (DIRECT or DELEGATED, sequential):", "After a **parallel batch**"),
    ("After a **parallel batch** of 3+ task-runners returns:", "> [!gate] Layer-edge stop"),
])
def test_both_post_task_lists_apply_the_bullet(start, end):
    assert "`NAME CORRECTION:` bullet" in section(read(HANDLER), start, end)


@pytest.mark.parametrize("start, end", [
    ("### 5.A Sequential Dispatch", "### 5.B Parallel Dispatch"),
    ("### 5.B Parallel Dispatch", "## Error Handling"),
])
def test_both_dispatch_modes_return_the_bullet(start, end):
    assert "`NAME CORRECTION:` bullet" in section(read(RUNNER), start, end)


def test_the_cited_heading_exists():
    assert f"\n## {HEADING}\n" in read(RULE)
    assert f'"{HEADING}"' in read(HANDLER)
    assert f'"{HEADING}"' in read(CHECKLIST)
    assert f"[{HEADING}]" in read(PROTOCOL)


def test_the_rule_agrees_with_what_the_agent_guard_lets_a_blind_runner_get():
    guard = read("hooks/agent-guard.ts")
    assert "a blind task-runner gets only the three fixed messages" in guard
    rule = section(read(RULE), f"\n## {HEADING}\n", "> [!constraint]")
    blind = section(rule, "**A blind task.**", "\n\n")
    assert "dispatch a fresh runner with a checked prompt instead" in blind
    assert "`**Blind To:**`" in blind and "leave out the added line of step 4" in blind
    assert "resume" in section(rule, "\n1. ", "\n2. ") and "resume" in section(rule, "\n4. ", "\n5. ")


def test_the_record_of_a_correction_keeps_the_old_name():
    rule = section(read(RULE), f"\n## {HEADING}\n", "> [!constraint]")
    names = section(rule, "**What counts as the old name.**", "\n\n")
    assert "a line that records the correction itself" in names and "a flag row" in names
    assert "`NAME CORRECTION applied: {old} -> {new}; evidence: {evidence}`" in section(rule, "\n5. ", "\n6. ")


def test_the_register_row_of_the_bodies_file_is_corrected_too():
    # A forced rebuild renders the register from the MASTER body, so an old row there comes back.
    step = section(section(read(RULE), f"\n## {HEADING}\n", "> [!constraint]"), "\n3. ", "\n4. ")
    assert "Correct the register row first: the `MASTER` body in `{Abbrev}-bodies-plan.md` holds it" in step
    assert step.index("Never touch a `## Contract Keys` table in that pass") < step.index("Correct the register row first")


def test_a_task_the_session_executes_itself_reads_the_runner_rule():
    direct = section(read(HANDLER), "#### DIRECT Mode", "#### DELEGATED Mode")
    assert "fourth case in section 3 of `agents/task-runner.md`" in direct
    assert "is a fourth case.**" in section(read(RUNNER), "## 3. Decisions Beyond Your Brief", "## 4. OUTPUT")
