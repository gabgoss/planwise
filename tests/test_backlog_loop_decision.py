#!/usr/bin/env python3
"""Tests for the loop-mode documented skip and the no-question contract.

Two groups:

  * Script behaviour. `--mark --outcome SKIPPED` restores the item's pre-loop
    status, `--decision` writes a `### Q` block under `## Open Questions` in
    the item file, never a `## Loop Decision Needed` section, and
    `--mark --lessons` records lesson ids in the run file.
  * Text pins. After the setup questions, the loop-mode text of
    `handlers/backlog.md` and `handlers/backlog-Part-2-LoopMode.md` issues no
    question except the HALT question.

Run with:  python -m pytest tests/test_backlog_loop_decision.py -q
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_backlog_loop import _LoopFixtureBase

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
BACKLOG_HANDLER = PLUGIN / "handlers" / "backlog.md"
CLOSE_PART5 = PLUGIN / "handlers" / "backlog-Part-5-CloseAndFollowUp.md"  # Phases 6 to 8 of the same handler
LOOP_PART2 = PLUGIN / "handlers" / "backlog-Part-2-LoopMode.md"
AUTO_MODE_POLICY = PLUGIN / "references" / "auto-mode-policy.md"
README = PLUGIN / "README.md"

HEADING = "## Loop Decision Needed"
QUESTIONS = "## Open Questions"
DECISION = "Question: route A or B?\nOptions: A, B.\nEvidence: the premise probe found no target."


def _handler_text() -> str:
    """The handler with the Part that holds its Phases 6 to 8."""
    return BACKLOG_HANDLER.read_text(encoding="utf-8") + CLOSE_PART5.read_text(encoding="utf-8")


class TestDocumentedSkip(_LoopFixtureBase):
    def pop_and_select(self, run_id: str, item_id: str = "001") -> None:
        """Pop the next item and flip it IN_PROGRESS, as the handler's Phase 2 does."""
        code, _text, popped = self.loop("--next", "--run", run_id)
        self.assertEqual((code, popped["next"]), (0, item_id))
        self.write_item(item_id, "IN_PROGRESS", "short")

    def item_file(self, item_id: str) -> Path:
        return self.backlog_dir / f"{item_id}-INFRA-fixture-item.md"

    def test_next_records_pre_loop_status(self):
        payload = self.init("--mode", "all")
        code, _text, popped = self.loop("--next", "--run", payload["run"])

        self.assertEqual(code, 0)
        self.assertEqual(popped["pre_status"], "NOT_STARTED")
        self.assertEqual(self.read_run(payload)["items"]["001"]["pre_status"], "NOT_STARTED")

    def test_documented_skip_writes_section_and_restores_status(self):
        payload = self.init("--mode", "all")
        run_id = payload["run"]
        self.pop_and_select(run_id)

        code, text, marked = self.loop(
            "--mark", "--run", run_id, "--id", "001", "--outcome", "SKIPPED", "--decision", DECISION,
        )

        self.assertEqual(code, 0)
        self.assertEqual(marked["restored_status"], "NOT_STARTED")
        self.assertTrue(marked["decision_written"])
        self.assertIn("Restored 001 status to NOT_STARTED", text)

        body = self.item_file("001").read_text(encoding="utf-8")
        self.assertIn("status: NOT_STARTED", body)
        self.assertNotIn("status: IN_PROGRESS", body)
        self.assertNotIn(HEADING, body)
        self.assertEqual(body.count(QUESTIONS), 1)
        self.assertIn(
            f"{QUESTIONS}\n\n### Q1. Loop decision (run {run_id})\n<!-- loop-decision run={run_id} -->\n"
            f"{DECISION}\n\nAnswer:\n",
            body,
        )
        self.assertIn("Wrote a ### Q block under ## Open Questions", text)

        record = self.read_run(payload)["items"]["001"]
        self.assertEqual((record["phase"], record["outcome"]), ("closed", "SKIPPED"))
        self.assertTrue(record["user_input_needed"])
        self.assertTrue(record["note"].startswith("USER INPUT NEEDED"))

    def test_repeated_mark_does_not_stack_a_second_section(self):
        payload = self.init("--mode", "all")
        run_id = payload["run"]
        self.pop_and_select(run_id)
        args = ("--mark", "--run", run_id, "--id", "001", "--outcome", "SKIPPED", "--decision", DECISION)

        self.loop(*args)
        _code, _text, again = self.loop(*args)

        self.assertFalse(again["decision_written"])
        body = self.item_file("001").read_text(encoding="utf-8")
        self.assertEqual(body.count("### Q"), 1)
        self.assertNotIn(HEADING, body)

    def test_skip_without_decision_restores_status_and_writes_no_section(self):
        payload = self.init("--mode", "all")
        run_id = payload["run"]
        self.pop_and_select(run_id)

        code, _text, marked = self.loop(
            "--mark", "--run", run_id, "--id", "001", "--outcome", "SKIPPED", "--note", "halted-mid-item",
        )

        self.assertEqual(code, 0)
        self.assertEqual(marked["restored_status"], "NOT_STARTED")
        self.assertFalse(marked["decision_written"])
        body = self.item_file("001").read_text(encoding="utf-8")
        self.assertNotIn(HEADING, body)
        self.assertNotIn(QUESTIONS, body)
        record = self.read_run(payload)["items"]["001"]
        self.assertEqual(record["note"], "halted-mid-item")
        self.assertNotIn("user_input_needed", record)

    def test_skip_leaves_an_item_that_was_already_in_progress(self):
        self.write_item("001", "IN_PROGRESS", "short")
        payload = self.init("--mode", "all")
        run_id = payload["run"]
        code, _text, popped = self.loop("--next", "--run", run_id)
        self.assertEqual((code, popped["next"], popped["pre_status"]), (0, "001", "IN_PROGRESS"))

        _code, _text, marked = self.loop(
            "--mark", "--run", run_id, "--id", "001", "--outcome", "SKIPPED", "--decision", DECISION,
        )

        self.assertIsNone(marked["restored_status"])
        self.assertIn("status: IN_PROGRESS", self.item_file("001").read_text(encoding="utf-8"))

    def test_decision_keeps_crlf_line_endings(self):
        payload = self.init("--mode", "all")
        run_id = payload["run"]
        self.pop_and_select(run_id)
        path = self.item_file("001")
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))

        self.loop("--mark", "--run", run_id, "--id", "001", "--outcome", "SKIPPED", "--decision", DECISION)

        raw = path.read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "a bare LF entered a CRLF file")

    def test_decision_rejects_other_outcomes_and_empty_text(self):
        payload = self.init("--mode", "all")
        run_id = payload["run"]
        self.pop_and_select(run_id)
        before = self.run_path(payload).read_bytes()

        code, _text, error = self.loop(
            "--mark", "--run", run_id, "--id", "001", "--outcome", "COMPLETE", "--decision", DECISION,
        )
        self.assertEqual(code, 1)
        self.assertIn("SKIPPED only", error["error"])
        code, _text, error = self.loop(
            "--mark", "--run", run_id, "--id", "001", "--outcome", "SKIPPED", "--decision", "  ",
        )
        self.assertEqual(code, 1)
        code, _text, error = self.loop(
            "--mark", "--run", run_id, "--id", "001", "--phase", "acting", "--decision", DECISION,
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.run_path(payload).read_bytes(), before)
        self.assertNotIn(HEADING, self.item_file("001").read_text(encoding="utf-8"))

    def test_end_summary_lists_flagged_items_and_lessons(self):
        payload = self.init("--mode", "n", "--n", "2")
        run_id = payload["run"]
        self.pop_and_select(run_id, "001")
        self.loop("--mark", "--run", run_id, "--id", "001", "--outcome", "SKIPPED", "--decision", DECISION)
        code, _text, lessons = self.loop("--mark", "--run", run_id, "--id", "001", "--lessons", "LL-900, LL-901")
        self.assertEqual((code, lessons["lessons"]), (0, ["LL-900", "LL-901"]))
        self.loop("--boundary", "--run", run_id)
        self.loop("--next", "--run", run_id)
        self.loop("--mark", "--run", run_id, "--id", "002", "--outcome", "COMPLETE")

        _code, text, boundary = self.loop("--boundary", "--run", run_id)

        self.assertEqual(boundary["remaining"], 0)
        self.assertIn("User input needed", text)
        self.assertIn("Lessons filed during this run:", text)
        self.assertIn("001: LL-900, LL-901", text)


class TestLessonsMark(_LoopFixtureBase):
    def test_lessons_merge_without_duplicates_and_keep_the_boundary_event(self):
        payload = self.init("--mode", "all")
        run_id = payload["run"]
        self.loop("--next", "--run", run_id)
        self.loop("--mark", "--run", run_id, "--id", "001", "--outcome", "COMPLETE")
        self.loop("--boundary", "--run", run_id)

        self.loop("--mark", "--run", run_id, "--id", "001", "--lessons", "LL-900")
        _code, _text, merged = self.loop("--mark", "--run", run_id, "--id", "001", "--lessons", "LL-900,LL-901")

        self.assertEqual(merged["lessons"], ["LL-900", "LL-901"])
        run = self.read_run(payload)
        self.assertEqual(run["items"]["001"]["lessons"], ["LL-900", "LL-901"])
        self.assertEqual(run["items"]["001"]["outcome"], "COMPLETE")
        # A lessons record is not a mark event, so the recorded boundary still stands.
        self.assertEqual([e["event"] for e in run["history"] if e["id"] == "001"][-3:],
                         ["boundary", "lessons", "lessons"])

    def test_lessons_stands_alone(self):
        payload = self.init("--mode", "all")
        run_id = payload["run"]
        self.loop("--next", "--run", run_id)

        code, _text, error = self.loop(
            "--mark", "--run", run_id, "--id", "001", "--lessons", "LL-900", "--outcome", "COMPLETE",
        )
        self.assertEqual(code, 1)
        self.assertIn("stands alone", error["error"])
        code, _text, error = self.loop("--mark", "--run", run_id, "--id", "001", "--lessons", " , ")
        self.assertEqual(code, 1)


def _question_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if "AskUserQuestion" in line]


class TestNoQuestionsAfterSetup(unittest.TestCase):
    """Text pins: the loop-mode sections ask nothing after Q1-Q3 and the HALT question."""

    def test_part_2_questions_are_the_setup_questions_and_halt(self):
        allowed = ("**Q1.**", "**Q2.**", "**HALT question.**", "a trailing `AskUserQuestion` defers")
        for line in _question_lines(LOOP_PART2.read_text(encoding="utf-8")):
            with self.subTest(line=line[:80]):
                self.assertTrue(any(anchor in line for anchor in allowed), f"unexpected question site: {line}")

    def test_backlog_loop_mode_lines_issue_no_question(self):
        for line in _handler_text().splitlines():
            if "In loop mode" in line or "in loop mode" in line:
                with self.subTest(line=line[:80]):
                    self.assertNotIn("AskUserQuestion", line)

    def test_part_2_carries_the_no_question_contract(self):
        text = LOOP_PART2.read_text(encoding="utf-8")
        for needle in (
            "## No questions after setup",
            "### Documented skip",
            "### Phase 8 in loop mode",
            "--decision",
            "--lessons",
            "### Q{n}. Loop decision (run {run-id})",
            "user_input_needed",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_part_2_carries_the_unattended_close_and_bounded_skip(self):
        text = LOOP_PART2.read_text(encoding="utf-8")
        for needle in (
            "### Unattended close",
            "### Verification is in scope",
            "--resolution-file",
            "--needs-plan",
            "/planwise backlog --answer {item-id}",
            "1,200",
            "## Resolution",
            "<!-- loop-decision run={run-id} -->",
            "build_commands.verify",
            "--check",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertNotIn("The handler does not close an item unattended", text)
        self.assertNotIn("It appends a dated", text)

    def test_backlog_handler_hooks_point_at_the_contract(self):
        text = _handler_text()
        for needle in ("--mark --lessons", "§ No questions after setup", "§ Documented skip"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_auto_mode_policy_lists_each_loop_default(self):
        text = AUTO_MODE_POLICY.read_text(encoding="utf-8")
        for row in (
            "Lessons capture (backlog-Part-5-CloseAndFollowUp.md Phase 8, loop mode)",
            "Phase 5 approval (backlog.md Phase 5, loop mode)",
            "Phase 3 conflict or failed premise (backlog.md Phase 3, loop mode)",
            "Route C or fix-agent `BLOCKED` (backlog.md Phase 4, loop mode)",
            "Follow-up candidate filing (backlog-Part-5-CloseAndFollowUp.md Phase 7, loop mode)",
            "Held-item notice (backlog.md Phase 2, loop mode)",
            "Refine step (backlog-Part-2-LoopMode.md § Refine step, loop mode)",
        ):
            with self.subTest(row=row):
                self.assertIn(row, text)

    def test_gate_scope_finding_has_a_recorded_loop_disposition(self):
        # The route report's `gate_scope:` lines ask for a gate rewrite before
        # Route B. Under automation the rewrite proceeds, and each one is named
        # in `Reason:`, so an unattended run never weakens a gate silently.
        for path, needle in (
            (LOOP_PART2, "| Phase 3 `gate_scope:` finding | Proceed."),
            (AUTO_MODE_POLICY, "A `gate_scope:` finding proceeds"),
            (BACKLOG_HANDLER, "Name each rewrite in `Reason:`"),
        ):
            with self.subTest(file=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn(needle, text)
                self.assertIn("in `Reason:`", text[text.index(needle):text.index(needle) + 400])

    def test_empty_gate_finding_asks_for_a_control_on_every_surface(self):
        # A `gate_scope:` line can also name an empty-asserted gate with no positive
        # control (Check 80). Its remedy is a control beside the gate, not a rewrite,
        # and the handler, the loop table and the policy all say so.
        for path in (LOOP_PART2, AUTO_MODE_POLICY, BACKLOG_HANDLER):
            with self.subTest(file=path.name):
                text = path.read_text(encoding="utf-8")
                start = text.index("`gate_scope:`")
                self.assertIn("add its control", text[start:start + 900])

    def test_part_2_carries_the_refine_step(self):
        text = LOOP_PART2.read_text(encoding="utf-8")
        for needle in (
            "## Refine step",
            "--mark --refined",
            "Answer:",
            "refined: false",
            "open questions unanswered",
            "marked for a planning session",
            "A refine skip uses",
            "--mark --outcome CLOSED",
            "Answered close",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_refine_step_asks_no_question(self):
        text = LOOP_PART2.read_text(encoding="utf-8")
        start = text.index("## Refine step")
        end = text.index("\n## ", start + 1)
        self.assertEqual(_question_lines(text[start:end]), [])

    def test_refined_design_runs_in_the_same_iteration(self):
        for path in (LOOP_PART2, AUTO_MODE_POLICY, README):
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertIn("no stop for design approval", text)
                for stale in (
                    "refined; review before run",
                    "A refined item stops there for review",
                    "so the items behind it wait for the next run",
                ):
                    self.assertNotIn(stale, text)
        loop = LOOP_PART2.read_text(encoding="utf-8")
        self.assertIn("continues to Phase 3 in the same iteration", loop)
        self.assertIn("runs in the same loop run once that blocker closes `COMPLETE`", loop)
        # Starting the loop is the approval, so the opt-in question says so.
        question = next(line for line in loop.splitlines() if line.startswith("**Q1.**"))
        self.assertIn("approves the designs the refine step writes", question)

    def test_a_new_design_is_checked_as_init_checks_one(self):
        # `--init` never saw a design written this iteration, so the handler checks it.
        text = LOOP_PART2.read_text(encoding="utf-8")
        paragraph = next(
            line for line in text.splitlines() if line.startswith("**Checks on a new design.**")
        )
        self.assertIn("`# user-run:`", paragraph)
        self.assertIn("build the item, then apply § Hold for a user check", paragraph)
        self.assertNotIn("user-run verification", paragraph)
        self.assertIn("`shape gate: FAIL`", paragraph)
        self.assertIn('--note "refined; shape gate failed"', paragraph)

    @staticmethod
    def section(heading: str) -> str:
        """One Part 2 section, from its heading to the next heading of its own level or above."""
        text = LOOP_PART2.read_text(encoding="utf-8")
        start = text.index(f"\n{heading}\n") + 1
        ends = [text.find(f"\n{mark} ", start) for mark in ("##", "###") if len(mark) <= len(heading.split(" ")[0])]
        return text[start:min(end for end in ends if end != -1)]

    def test_part_2_holds_a_built_item_for_its_user_check(self):
        hold = self.section("### Hold for a user check")
        for needle in (
            "`pending_checks`",
            "--mark --outcome AWAITING_CHECK --run {run-id}",
            "Do not run `update_backlog.py --status=COMPLETE`",
            "never runs the line and never reports it as passed",
            "Its question names the step",
            # A refused hold must still record an outcome, or `--boundary` stops the run.
            '--mark --outcome SKIPPED --note "{short reason}"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, hold)
        # The only status call the section names is the one it bans.
        self.assertEqual(hold.count("--status"), 1)

    def test_a_failed_user_check_never_closes_the_item(self):
        # The script counts any answer as recorded, so only the handler tells a pass from a failure.
        hold = self.section("### Hold for a user check")
        self.assertIn("only when it states the pass plainly", hold)
        self.assertIn("run § Refine step in the same iteration", hold)
        self.assertIn("`ALREADY_MET` sheet in § Refine step, never close the item", hold)
        # Without an UNMET line the sheet reads ALREADY_MET, and no planner ever sees the failure.
        self.assertIn("one more criterion that reads `UNMET`", hold)
        proof = self.section("## Prove and close")
        self.assertIn("When one reports a failure, run § Refine step in the same iteration", proof)
        self.assertLess(proof.index("When one reports a failure"), proof.index("\n1. "))

    def test_a_recorded_check_is_read_against_the_current_text_and_never_refined_away(self):
        self.assertIn("Ignore a block for a check that was reworded or removed", self.section("### Hold for a user check"))
        self.assertIn("disposition `close`, run § Prove and close instead", self.section("## Resume model"))
        answers = (LOOP_PART2.parent / "backlog-Part-3-Answers.md").read_text(encoding="utf-8")
        self.assertIn("Do not refine it, because the refine step removes the recorded result", answers)

    def test_every_close_path_takes_the_hold(self):
        loop = LOOP_PART2.read_text(encoding="utf-8")
        already_met = next(line for line in loop.splitlines() if line.startswith("| `ALREADY_MET` |"))
        gates_pass = next(line for line in loop.splitlines() if line.startswith("| Phase 5 gates pass |"))
        for name, text in (
            ("unattended close", self.section("### Unattended close")),
            ("prove and close", self.section("## Prove and close")),
            ("refine step", already_met),
            ("no questions table", gates_pass),
        ):
            with self.subTest(path=name):
                self.assertIn("§ Hold for a user check", text)
        # The outcome table names the hold before the row that closes the item.
        contract = self.section("## Per-iteration contract")
        self.assertLess(contract.index("| `AWAITING_CHECK` ("), contract.index("| Every gate passed, or task list done |"))
        # Both Phase 5 spots and the Phase 6 sentence of the handler.
        self.assertEqual(_handler_text().count("Part 2 § Hold for a user check"), 3)

    def test_a_design_behind_an_open_blocker_is_not_built(self):
        text = LOOP_PART2.read_text(encoding="utf-8")
        paragraph = next(
            line for line in text.splitlines()
            if line.startswith("When the `--next` JSON line carries `unlanded_blockers`")
        )
        self.assertIn("builds nothing while a blocker is open", paragraph)
        self.assertIn("On a `REFINED` design, run `--mark --refined REFINED`", paragraph)

    def test_pin_discriminates_a_planted_question(self):
        planted = LOOP_PART2.read_text(encoding="utf-8") + "\nUse `AskUserQuestion`: route or skip?\n"
        allowed = ("**Q1.**", "**Q2.**", "**HALT question.**", "a trailing `AskUserQuestion` defers")
        unexpected = [line for line in _question_lines(planted) if not any(a in line for a in allowed)]
        self.assertEqual(len(unexpected), 1)

    def test_part_2_pins_one_call_per_setup_question(self):
        text = LOOP_PART2.read_text(encoding="utf-8")
        for needle in ("in its own call", "Never batch Q1, Q2 and Q3 into one call"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_one_call_pin_discriminates_a_stripped_sentence(self):
        text = LOOP_PART2.read_text(encoding="utf-8")
        stripped = "\n".join(line for line in text.splitlines() if "in its own call" not in line)
        self.assertIn("in its own call", text)
        self.assertNotIn("in its own call", stripped)
        self.assertNotIn("Never batch Q1, Q2 and Q3 into one call", stripped)


if __name__ == "__main__":
    unittest.main()
