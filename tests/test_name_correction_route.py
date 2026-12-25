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


def test_a_task_the_session_executes_itself_reads_the_runner_rule():
    direct = section(read(HANDLER), "#### DIRECT Mode", "#### DELEGATED Mode")
    assert "fourth case in section 3 of `agents/task-runner.md`" in direct
    assert "is a fourth case.**" in section(read(RUNNER), "## 3. Decisions Beyond Your Brief", "## 4. OUTPUT")
