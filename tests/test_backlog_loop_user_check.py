#!/usr/bin/env python3
"""A built item with a `# user-run:` check stays open until a person records the result.

The check is one fenced `# user-run:` line of `## Verification`. The item shape
reads it as `absent`, `pending`, `held` or `recorded`. `--mark --outcome=COMPLETE`
refuses an unrecorded check, and `--mark --outcome AWAITING_CHECK` writes it as a
`### Q` block and leaves the item open. Every fixture index is rendered by the
real producer, `generate_backlog_index.py --write`, and every block and answer by
the real writers.

The user-run line is written after `--init`, so these tests say nothing about how
`--init` treats an item that already carries one.

Run with:  python -m pytest tests/test_backlog_loop_user_check.py
"""

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import backlog_loop
import backlog_questions
from generate_backlog_index_fixtures import _GeneratorFixtureBase
from item_shape import compute_item_shape

ITEM = "100"
RUN = "20261223-120000"
CHECK = "open the live probe -> the probe prints PASS"
OTHER_CHECK = "run /planwise list -> the banner shows no drift"
SUMMARY_HEADING = "Built, waiting for your check"


def item_body(*checks: str, tail: str = "") -> str:
    """A refined item's sections, with one `# user-run:` line per check."""
    fence = "".join(f"# user-run: {check}\n" for check in checks)
    return (
        "\n## Resolution\n\n1. Edit the file.\n2. Test the file.\n"
        f"\n## Verification\n\n```\npython -m pytest\n# expect: exit 0\n{fence}```\n{tail}"
    )


def shape_of(body: str) -> dict:
    return compute_item_shape({"refined": True, "_body": body})


def check_block(*checks: str, answer: str = "", run: str = RUN, number: int = 1) -> str:
    """The block the writer makes, with its answer filled in when `answer` has text."""
    text = "\n".join(f"Check: {check}" for check in checks)
    lines = backlog_questions._block_lines(number, run, text, check=True)
    return "\n".join(lines) + (f" {answer}" if answer else "") + "\n"


def questions(*blocks: str) -> str:
    return "\n## Open Questions\n\n" + "\n".join(blocks)


class TestUserCheckStates(unittest.TestCase):
    def test_the_four_states(self):
        cases = (
            ("absent", item_body()),
            ("absent", item_body(tail=questions(check_block(CHECK, answer="passed")))),
            ("pending", item_body(CHECK)),
            ("pending", item_body(CHECK, tail="\n## Open Questions\n\nNone.\n")),
            ("held", item_body(CHECK, tail=questions(check_block(CHECK)))),
            ("recorded", item_body(CHECK, tail=questions(check_block(CHECK, answer="passed")))),
        )
        for expected, body in cases:
            with self.subTest(expected=expected, body=body):
                self.assertEqual(shape_of(body)["user_check"], expected)

    def test_a_reworded_check_reads_pending(self):
        reworded = CHECK.replace("PASS", "OK")
        for answer in ("", "passed"):
            with self.subTest(answer=answer):
                shape = shape_of(item_body(reworded, tail=questions(check_block(CHECK, answer=answer))))
                self.assertEqual(shape["user_check"], "pending")

    def test_one_unrecorded_check_of_two_keeps_the_item_unrecorded(self):
        recorded = check_block(CHECK, answer="passed")
        self.assertEqual(
            shape_of(item_body(CHECK, OTHER_CHECK, tail=questions(recorded)))["user_check"], "pending"
        )
        held = questions(recorded, check_block(OTHER_CHECK, number=2))
        self.assertEqual(shape_of(item_body(CHECK, OTHER_CHECK, tail=held))["user_check"], "held")
        both = questions(check_block(CHECK, OTHER_CHECK, answer="both passed"))
        self.assertEqual(shape_of(item_body(CHECK, OTHER_CHECK, tail=both))["user_check"], "recorded")

    def test_an_answered_question_with_no_check_tag_records_nothing(self):
        plain = f"### Q1. Did it pass?\nCheck: {CHECK}\n\nAnswer: passed\n"
        self.assertEqual(shape_of(item_body(CHECK, tail=questions(plain)))["user_check"], "pending")

    def test_a_tag_quoted_in_a_fence_records_nothing(self):
        quoted = "### Q1. Keep the tag?\n```\n<!-- user-check run=1 -->\n" + f"Check: {CHECK}\n```\n\nAnswer: yes\n"
        self.assertEqual(shape_of(item_body(CHECK, tail=questions(quoted)))["user_check"], "pending")

    def test_the_check_texts_and_the_boolean_come_from_the_same_lines(self):
        shape = shape_of(item_body(CHECK, OTHER_CHECK, CHECK))
        self.assertEqual(shape["user_run_checks"], [CHECK, OTHER_CHECK])
        self.assertIs(shape["user_run_verification"], True)
        none = shape_of(item_body())
        self.assertEqual((none["user_run_checks"], none["user_run_verification"]), ([], False))

    def test_a_check_line_with_no_text_still_counts(self):
        shape = shape_of("\n## Resolution\n\n1. x\n\n## Verification\n\n```\n# user-run:\n```\n")
        self.assertIs(shape["user_run_verification"], True)
        self.assertEqual((len(shape["user_run_checks"]), shape["user_check"]), (1, "pending"))


class TestTheCheckBlock(_GeneratorFixtureBase):
    def test_the_block_shape(self):
        path = self.write_item(ITEM, body=item_body(CHECK))
        outcome = backlog_questions.append_question(path, RUN, f"Check: {CHECK}", check=True)
        self.assertEqual(outcome, "appended")
        text = path.read_text(encoding="utf-8")
        self.assertIn(
            f"### Q1. User check (run {RUN})\n<!-- user-check run={RUN} -->\nCheck: {CHECK}\n\nAnswer:\n", text
        )
        self.assertNotIn("loop-decision", text)

    def test_a_retry_in_the_same_run_writes_nothing(self):
        path = self.write_item(ITEM, body=item_body(CHECK))
        backlog_questions.append_question(path, RUN, f"Check: {CHECK}", check=True)
        before = path.read_bytes()
        self.assertEqual(backlog_questions.append_question(path, RUN, f"Check: {CHECK}", check=True), "same_run")
        self.assertEqual(path.read_bytes(), before)

    def test_a_decision_of_the_same_run_does_not_hide_the_check(self):
        path = self.write_item(ITEM, body=item_body(CHECK))
        backlog_questions.append_question(path, RUN, "Question: A or B?")
        self.assertEqual(backlog_questions.append_question(path, RUN, f"Check: {CHECK}", check=True), "appended")
        self.assertIn("### Q2. User check", path.read_text(encoding="utf-8"))

    def test_a_long_check_has_no_length_cap_and_a_decision_keeps_it(self):
        path = self.write_item(ITEM, body=item_body(CHECK))
        long_text = "Check: " + "x" * (backlog_questions.QUESTION_MAX_CHARS + 1)
        with self.assertRaises(backlog_questions.QuestionError):
            backlog_questions.append_question(path, RUN, long_text)
        self.assertEqual(backlog_questions.append_question(path, RUN, long_text, check=True), "appended")


class _RunBase(_GeneratorFixtureBase):
    def loop(self, *argv: str) -> tuple[int, str, dict]:
        """Run the loop's main() against the fixture. Returns (exit code, stdout, last JSON line)."""
        return self.call(backlog_loop.main, *argv)

    def call(self, main, *argv: str) -> tuple[int, str, dict]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--config", str(self.config_path), *argv])
        text = out.getvalue()
        return code, text, json.loads(text.splitlines()[-1])

    def start(self) -> None:
        """Queue and pop a plain refined item, with its index row rendered."""
        self.path = self.write_item(ITEM, title="Probe item", body=item_body(), extra_frontmatter="refined: true\n")
        code, _out, err = self.run_main("--write")
        self.assertEqual(code, 0, err)
        code, _text, payload = self.loop("--init", "--mode", "specific", "--items", ITEM)
        self.assertEqual(code, 0, payload)
        self.run_id, self.state = payload["run"], Path(payload["state"])
        code, _text, popped = self.loop("--next", "--run", self.run_id)
        self.assertEqual((code, popped["next"]), (0, ITEM))

    def rewrite(self, *checks: str, tail: str = "", status: str = "IN_PROGRESS", archived: bool = False) -> None:
        self.path = self.write_item(
            ITEM, title="Probe item", status=status, archived=archived, body=item_body(*checks, tail=tail),
            extra_frontmatter="refined: true\n",
        )

    def mark(self, *argv: str) -> tuple[int, str, dict]:
        return self.loop("--mark", "--run", self.run_id, "--id", ITEM, *argv)

    def record(self) -> dict:
        return json.loads(self.state.read_text(encoding="utf-8"))["items"][ITEM]

    def answer(self, number: int, text: str) -> None:
        answer = self.tmp / "answer.txt"
        answer.write_text(text, encoding="utf-8")
        code, _text, payload = self.call(
            backlog_questions.main, "--answer", "--id", ITEM, "--q", str(number), "--text-file", str(answer)
        )
        self.assertEqual(code, 0, payload)


class TestABuiltItemStaysOpenUntilItsCheckIsRecorded(_RunBase):
    def test_from_verifying_to_a_recorded_check_that_closes(self):
        self.start()
        self.rewrite(CHECK)

        code, _text, verifying = self.mark("--phase", "verifying")
        self.assertEqual((code, verifying["pending_checks"]), (0, [CHECK]))

        # A COMPLETE before the check is refused, and nothing is written.
        item_before, state_before = self.path.read_bytes(), self.state.read_bytes()
        code, text, refused = self.mark("--outcome=COMPLETE")
        self.assertEqual(code, 1)
        self.assertEqual(refused["pending_checks"], [CHECK])
        self.assertIn(f"update_backlog.py --id {ITEM} --status IN_PROGRESS", text)
        self.assertIn("AWAITING_CHECK", text)
        self.assertEqual((self.path.read_bytes(), self.state.read_bytes()), (item_before, state_before))

        code, _text, held = self.mark("--outcome", "AWAITING_CHECK")
        self.assertEqual((code, held["outcome"], held["pending_checks"]), (0, "AWAITING_CHECK", [CHECK]))
        item_text = self.path.read_text(encoding="utf-8")
        self.assertIn("status: IN_PROGRESS", item_text)
        self.assertIn(f"### Q1. User check (run {self.run_id})", item_text)
        self.assertEqual((self.record()["outcome"], self.record()["user_checks"]), ("AWAITING_CHECK", [CHECK]))

        code, _text, listed = self.call(backlog_questions.main, "--list", "--id", ITEM)
        self.assertEqual([q["question"] for q in listed["questions"]], [f"Check: {CHECK}"])

        # The held check still refuses a COMPLETE.
        item_before = self.path.read_bytes()
        code, _text, _refused = self.mark("--outcome=COMPLETE")
        self.assertEqual((code, self.path.read_bytes()), (1, item_before))

        self.answer(1, "passed, the probe printed PASS")
        code, _text, done = self.mark("--outcome=COMPLETE")
        self.assertEqual((code, done["outcome"]), (0, "COMPLETE"))

    def test_the_end_summary_lists_each_waiting_check(self):
        self.start()
        self.rewrite(CHECK, OTHER_CHECK)
        self.mark("--outcome", "AWAITING_CHECK")

        code, text, _payload = self.loop("--boundary", "--run", self.run_id)

        self.assertEqual(code, 0)
        lines = text.splitlines()
        at = next(i for i, line in enumerate(lines) if line.startswith(SUMMARY_HEADING))
        self.assertEqual(lines[at + 1:at + 3], [f"  {ITEM}: {CHECK}", f"  {ITEM}: {OTHER_CHECK}"])
        self.assertRegex(text, rf"(?m)^\| {ITEM} \| Probe item \| [ABC] \| AWAITING_CHECK \| - \|$")

    def test_a_closed_item_drops_out_of_the_waiting_list(self):
        self.start()
        self.rewrite(CHECK)
        self.mark("--outcome", "AWAITING_CHECK")
        self.answer(1, "passed")
        self.mark("--outcome=COMPLETE")

        _code, text, _payload = self.loop("--boundary", "--run", self.run_id)

        self.assertNotIn(SUMMARY_HEADING, text)


class TestTheRefusalOfComplete(_RunBase):
    def test_an_item_already_flipped_and_archived_is_refused_too(self):
        # The handler flips the status before it records the outcome, so the file sits in Archive.
        self.start()
        self.path.unlink()
        self.rewrite(CHECK, status="COMPLETE", archived=True)
        before = self.path.read_bytes()

        code, text, _payload = self.mark("--outcome=COMPLETE")

        self.assertEqual((code, self.path.read_bytes()), (1, before))
        self.assertIn(f"update_backlog.py --id {ITEM} --status IN_PROGRESS", text)
        self.assertIsNone(self.record()["outcome"])

    def test_a_resolution_file_does_not_pass_the_refusal(self):
        self.start()
        self.rewrite(CHECK)
        before = self.path.read_bytes()
        resolution = self.tmp / "resolution.md"
        resolution.write_text("Closed: every criterion was already met.\n", encoding="utf-8")

        code, _text, _payload = self.mark("--outcome=COMPLETE", "--resolution-file", str(resolution))

        self.assertEqual((code, self.path.read_bytes()), (1, before))

    def test_an_item_with_no_check_closes_as_before(self):
        self.start()
        code, _text, verifying = self.mark("--phase", "verifying")
        self.assertEqual((code, verifying["pending_checks"]), (0, []))
        code, _text, _payload = self.mark("--outcome=COMPLETE")
        self.assertEqual(code, 0)


class TestTheHold(_RunBase):
    def refused(self, needle: str) -> None:
        item_before, state_before = self.path.read_bytes(), self.state.read_bytes()
        code, text, _payload = self.mark("--outcome", "AWAITING_CHECK")
        self.assertEqual(code, 1)
        self.assertIn(needle, text)
        self.assertEqual((self.path.read_bytes(), self.state.read_bytes()), (item_before, state_before))

    def test_an_item_with_no_check_is_refused(self):
        self.start()
        self.refused("no unrecorded user check")

    def test_an_item_whose_check_is_recorded_is_refused(self):
        self.start()
        self.rewrite(CHECK, tail=questions(check_block(CHECK, answer="passed")))
        self.refused("no unrecorded user check")

    def test_a_closed_item_is_refused_and_the_way_back_is_named(self):
        self.start()
        self.path.unlink()
        self.rewrite(CHECK, status="COMPLETE", archived=True)
        self.refused(f"update_backlog.py --id {ITEM} --status IN_PROGRESS")

    def test_a_retry_writes_no_second_block(self):
        self.start()
        self.rewrite(CHECK)
        self.mark("--outcome", "AWAITING_CHECK")
        before = self.path.read_bytes()

        code, _text, _payload = self.mark("--outcome", "AWAITING_CHECK")

        self.assertEqual((code, self.path.read_bytes()), (0, before))

    def test_only_the_check_no_block_holds_is_written(self):
        self.start()
        self.rewrite(CHECK, OTHER_CHECK, tail=questions(check_block(CHECK, run="20261201-000000")))

        code, _text, held = self.mark("--outcome", "AWAITING_CHECK")

        self.assertEqual((code, held["pending_checks"]), (0, [CHECK, OTHER_CHECK]))
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual((text.count(f"Check: {CHECK}"), text.count(f"Check: {OTHER_CHECK}")), (1, 1))

    def test_one_answer_records_one_check_only(self):
        self.start()
        self.rewrite(CHECK, OTHER_CHECK)
        self.mark("--outcome", "AWAITING_CHECK")

        self.answer(1, "the first one passed, the second is not run yet")
        code, _text, refused = self.mark("--outcome=COMPLETE")
        self.assertEqual((code, refused["pending_checks"]), (1, [OTHER_CHECK]))

        self.answer(2, "passed")
        code, _text, _payload = self.mark("--outcome=COMPLETE")
        self.assertEqual(code, 0)

    def test_a_check_reworded_after_the_hold_is_written_in_the_same_run(self):
        self.start()
        self.rewrite(CHECK)
        self.mark("--outcome", "AWAITING_CHECK")
        text = self.path.read_text(encoding="utf-8")
        self.path.write_text(text.replace(f"# user-run: {CHECK}", f"# user-run: {OTHER_CHECK}"), encoding="utf-8")

        code, _text, _payload = self.mark("--outcome", "AWAITING_CHECK")

        self.assertEqual(code, 0)
        self.assertIn(f"Check: {OTHER_CHECK}\n", self.path.read_text(encoding="utf-8"))


class TestARecordedCheckCloses(_RunBase):
    def test_closes_now_needs_the_record_and_every_answer(self):
        recorded = check_block(CHECK, answer="passed")
        open_question = "### Q2. Keep the flag?\n\nAnswer:\n"
        cases = (
            (True, item_body(CHECK, tail=questions(recorded))),
            (False, item_body(CHECK, tail=questions(recorded, open_question))),
            # An answer to another question is a decision the refine step carries out.
            (False, item_body(CHECK, tail=questions(recorded, open_question.replace("Answer:", "Answer: yes")))),
            (False, item_body(CHECK, tail=questions(check_block(CHECK)))),
            (False, item_body(CHECK)),
            (False, item_body(tail=questions("### Q1. Keep the flag?\n\nAnswer: yes\n"))),
        )
        for expected, body in cases:
            with self.subTest(expected=expected, body=body):
                self.assertIs(backlog_loop.closes_now(False, shape_of(body)), expected)

    def pop(self, queued_as: str, tail: str) -> dict:
        """Queue a plain item, record its disposition as `queued_as`, give it a check, and pop it."""
        self.write_item(ITEM, title="Probe item", body=item_body(), extra_frontmatter="refined: true\n")
        self.assertEqual(self.run_main("--write")[0], 0)
        _code, _text, payload = self.loop("--init", "--mode", "specific", "--items", ITEM)
        state = Path(payload["state"])
        run = json.loads(state.read_text(encoding="utf-8"))
        run["queue_meta"][ITEM]["disposition_at_init"] = queued_as
        state.write_text(json.dumps(run), encoding="utf-8")
        self.rewrite(CHECK, tail=tail, status="NOT_STARTED")
        code, _text, popped = self.loop("--next", "--run", payload["run"])
        self.assertEqual(code, 0)
        return popped

    def test_next_pops_an_item_whose_check_was_recorded_as_close(self):
        for queued_as in ("run", "close"):
            with self.subTest(queued_as=queued_as):
                popped = self.pop(queued_as, questions(check_block(CHECK, answer="passed")))
                self.assertEqual((popped["next"], popped["disposition"]), (ITEM, "close"))

    def test_another_answered_question_sends_a_recorded_item_to_refine(self):
        decision = "### Q2. Loop decision (run 1)\n<!-- loop-decision run=1 -->\nRefine it?\n\nAnswer: refine\n"
        for queued_as in ("run", "close"):
            with self.subTest(queued_as=queued_as):
                popped = self.pop(queued_as, questions(check_block(CHECK, answer="passed"), decision))
                self.assertEqual((popped["next"], popped["disposition"]), (ITEM, "refine"))

    def test_an_item_queued_as_close_whose_check_was_reworded_is_skipped(self):
        popped = self.pop("close", questions(check_block(OTHER_CHECK, answer="passed")))
        self.assertEqual((popped["next"], popped["skipped"]), (None, [ITEM]))


if __name__ == "__main__":
    unittest.main()
