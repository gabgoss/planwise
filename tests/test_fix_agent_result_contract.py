#!/usr/bin/env python3
"""Contract pin between the Route A fix-agent and the handlers that spawn it.

Predicate. The agent forbids a backgrounded command whatever the spawn prompt
says, names the commands it defers, and reports before its turn limit. The
backlog handler's Route A spawn prompt states the same execution rule, gives a
return with no status a recovery step, and runs each deferred command in Phase 5.
Harvest and the loop-mode table carry the same recovery, and harvest runs each
deferred command in its VERIFY.

Input. The real `agents/fix-agent.md`, `handlers/backlog.md`,
`handlers/harvest.md` and `handlers/backlog-Part-2-LoopMode.md`.

Cannot see. Whether a dispatched agent obeys any statement.

Run with:  python -m pytest tests/test_fix_agent_result_contract.py -q
"""

import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
AGENT = (PLUGIN / "agents" / "fix-agent.md").read_text(encoding="utf-8")
HANDLER = (PLUGIN / "handlers" / "backlog.md").read_text(encoding="utf-8")
HARVEST = (PLUGIN / "handlers" / "harvest.md").read_text(encoding="utf-8")
LOOP_PART = (PLUGIN / "handlers" / "backlog-Part-2-LoopMode.md").read_text(encoding="utf-8")


def span(text: str, start: str, end: str) -> str:
    """The text from `start` up to the next `end`. A missing marker fails."""
    begin = text.index(start)
    return text[begin : text.index(end, begin + len(start))]


def row(text: str, first_cell: str) -> str:
    """The one table row that opens with `first_cell`. None or two fails."""
    rows = [line for line in text.splitlines() if line.startswith(f"| {first_cell} |")]
    if len(rows) != 1:
        raise AssertionError(f"{len(rows)} rows open with {first_cell!r}")
    return rows[0]


class TestFixAgent(unittest.TestCase):
    def test_no_background_and_deferred_commands(self):
        verify = span(AGENT, "## 3. VERIFY", "## 4. REPORT")
        self.assertIn("Never background a command, whatever the spawn prompt says.", verify)
        self.assertIn("Deferred:", verify)

    def test_report_is_due_before_the_turn_limit(self):
        report = span(AGENT, "## 4. REPORT", "## Constraints")
        self.assertIn("**Deferred:**", report)
        self.assertIn("returns PARTIAL", report)
        limits = [int(n) for n in re.findall(r"^maxTurns: (\d+)$", AGENT, re.MULTILINE)]
        due = [int(n) for n in re.findall(r"by turn (\d+)", report)]
        self.assertEqual(len(limits), 1, "the frontmatter names one maxTurns")
        self.assertTrue(due, "the report section names no write-by turn")
        self.assertLess(max(due), limits[0])


class TestBacklogHandler(unittest.TestCase):
    def test_route_a_states_the_execution_rule_and_the_recovery(self):
        route_a = span(HANDLER, "### Route A: Direct Fix", "### Route B: Task List")
        for text in (
            "FOREGROUND",
            "Deferred:",
            "returns neither status",
            "status PARTIAL",
            "§1.17.6",
            "Run the build command when the config names one",
        ):
            with self.subTest(text=text):
                self.assertIn(text, route_a)

    def test_phase_5_runs_the_deferred_commands(self):
        verify = span(HANDLER, "**After Route A (Direct Fix):**", "**After Route B (Task List):**")
        self.assertIn("Deferred:", verify)


class TestHarvest(unittest.TestCase):
    def test_route_a_carries_the_execution_rule_and_the_deferred_run(self):
        route = span(HARVEST, "**Route behaviour:**", "#### Stage 4: Land")
        for text in (
            "`Execution:` line",
            "each command listed under `DEFERRED:` or under **Deferred:** in the Fix Report",
            "§1.27.2",
            "`Status: FIXED` written as `TASK_STATUS: COMPLETE`",
        ):
            with self.subTest(text=text):
                self.assertIn(text, route)

    def test_the_status_block_carries_partial_and_deferred(self):
        block = span(HARVEST, "**Status-block field set**", "**Route behaviour:**")
        self.assertRegex(block, r"TASK_STATUS:\s+COMPLETE \| BLOCKED \| PARTIAL\n")
        self.assertRegex(block, r"\nDEFERRED:\s")

    def test_a_return_with_no_status_has_a_failure_row(self):
        failures = span(HARVEST, "### Step 5: Failure Classification", "### Step 6")
        recovery = row(failures, "fix-agent returns no status, or PARTIAL")
        for text in (
            "steps 1 to 3 of the recovery list under **Result handling**",
            "Its steps 4 and 5 and its Phase 5 do not apply here",
            "With no landed edit the fix-agent BLOCKED row applies",
            "the main session finishes the remaining steps",
            "the configured build command",
            "`## Verification`",
            "only the item's own affected files",
        ):
            with self.subTest(text=text):
                self.assertIn(text, recovery)


class TestLoopTable(unittest.TestCase):
    def test_a_return_with_neither_status_has_a_row(self):
        recovery = row(LOOP_PART, "Route A fix-agent returns neither status, or `PARTIAL`")
        for text in ("**Result handling**", "documented skip"):
            with self.subTest(text=text):
                self.assertIn(text, recovery)

    def test_a_failed_check_has_one_fix_then_a_skip(self):
        verify = row(
            LOOP_PART,
            "Phase 5 a `build_commands.verify` command fails, "
            "or a command under `Deferred:` fails or does not finish",
        )
        for text in ("Fix it once", "documented skip", "the main session fixes it"):
            with self.subTest(text=text):
                self.assertIn(text, verify)


if __name__ == "__main__":
    unittest.main()
