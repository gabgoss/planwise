#!/usr/bin/env python3
"""The backlog loop queues a decomposed parent whose sub-items all closed as `close`.

A parent is an unrefined item whose numbered `## Resolution` steps name the
sub-items that block it. Once every row that blocks it is COMPLETE or CLOSED,
`--init` queues it with disposition `close`, and the handler proves its own
criteria. `--next` pops a queued parent as `close` when its last sub-item closed
during the run, and skips one that is no longer ready. An unanswered question
still excludes the parent, and an answered one queues it as `refine`. A parent
with an open sub-item behaves as before. Every fixture index is rendered by the
real producer, `generate_backlog_index.py --write`.

Run with:  python -m pytest tests/test_backlog_loop_ready_to_close.py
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
from generate_backlog_index_fixtures import _GeneratorFixtureBase

PARENT = "100"
FIRST_SUB = "101"
SECOND_SUB = "102"
FREE = "103"
RULE_PATH = ".claude/rules/new-topic.md"
LOOP_PART2 = (
    Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "handlers" / "backlog-Part-2-LoopMode.md"
)

# Two numbered steps and enough lines to keep an item out of the short branch.
BODY = "\n## Steps\n\n1. First step.\n2. Second step.\n" + ("\nfiller\n" * 30)
PARENT_BODY = (
    BODY + "\n## Resolution\n\n"
    + "1. Item 101 covers the first part.\n2. Item 102 covers the second part.\n"
)
# A body line that gives an item the scoped-rule verdict `placement`.
NEW_RULE_LINE = f"\n## Files Touched\n\n| Path | Role |\n|---|---|\n| `{RULE_PATH}` | CREATE |\n"
USER_RUN_VERIFICATION = "\n## Verification\n\n```\n# user-run: look at the screen\n```\n"


def question(answer: str = "") -> str:
    """An `## Open Questions` section with one question, answered when `answer` has text."""
    return f"\n## Open Questions\n\n### Q1. Close it?\n\nAnswer: {answer}\n"


class _ReadyToCloseBase(_GeneratorFixtureBase):
    def build(
        self, first_status: str, second_status: str, *, parent_extra: str = "",
        parent_tail: str = "", free_tail: str = "",
    ) -> None:
        """The parent, its two sub-items (a closed one lives in Archive) and a free item."""
        self.write_item(PARENT, title="Parent", body=PARENT_BODY + parent_tail, extra_frontmatter=parent_extra)
        self.write_item(FIRST_SUB, title="First sub", status=first_status, blocks=[PARENT], body=BODY)
        self.write_item(
            SECOND_SUB, title="Second sub", status=second_status, blocks=[PARENT],
            archived=second_status in ("COMPLETE", "CLOSED"), body=BODY,
        )
        self.write_item(FREE, title="Free", body=BODY + free_tail)
        code, _out, err = self.run_main("--write")
        self.assertEqual(code, 0, err)

    def loop(self, *argv: str) -> tuple[int, str, dict]:
        """Run the loop's main() against the fixture. Returns (exit code, stdout, last JSON line)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = backlog_loop.main(["--config", str(self.config_path), *argv])
        text = out.getvalue()
        lines = text.splitlines()
        self.assertTrue(lines, "the command printed nothing")
        return code, text, json.loads(lines[-1])

    def init(self, *extra: str) -> tuple[str, dict]:
        code, text, payload = self.loop("--init", *extra)
        self.assertEqual(code, 0, payload)
        return text, payload

    def dispositions(self, payload: dict) -> dict:
        return {entry["id"]: entry["disposition"] for entry in payload["queue"]}

    def excluded_reasons(self, payload: dict) -> dict:
        return {entry["id"]: entry["reason"] for entry in payload["excluded"]}

    def read_run(self, payload: dict) -> dict:
        return json.loads(Path(payload["state"]).read_text(encoding="utf-8"))


class TestInitQueuesAReadyParentAsClose(_ReadyToCloseBase):
    def test_the_parent_is_queued_as_close_and_never_excluded(self):
        self.build("COMPLETE", "CLOSED")

        text, payload = self.init("--mode", "all")

        self.assertEqual(self.dispositions(payload), {PARENT: "close", FREE: "run"})
        self.assertNotIn(PARENT, self.excluded_reasons(payload))
        self.assertRegex(text, rf"(?m)^  \d+\. {PARENT}  score \d+  route \S+  close  Parent$")

    def test_the_disposition_is_recorded_in_the_run_file(self):
        self.build("COMPLETE", "COMPLETE")

        _text, payload = self.init("--mode", "all")

        self.assertEqual(self.read_run(payload)["queue_meta"][PARENT]["disposition_at_init"], "close")

    def test_the_refine_cap_never_turns_the_parent_into_refine(self):
        self.build("COMPLETE", "COMPLETE")

        _text, payload = self.init("--mode", "all", "--refine-max", "5")

        self.assertEqual(self.dispositions(payload), {PARENT: "close", FREE: "refine"})

    def test_a_refined_parent_is_not_queued_as_close(self):
        self.build("COMPLETE", "COMPLETE", parent_extra="refined: true\n")

        _text, payload = self.init("--mode", "all")

        self.assertNotEqual(self.dispositions(payload).get(PARENT), "close")

    def test_an_unanswered_question_excludes_the_parent(self):
        self.build("COMPLETE", "COMPLETE", parent_tail=question())

        _text, payload = self.init("--mode", "all")

        self.assertEqual(self.dispositions(payload), {FREE: "run"})
        self.assertEqual(self.excluded_reasons(payload), {PARENT: "open questions unanswered"})

    def test_an_answered_question_queues_the_parent_as_refine(self):
        self.build("COMPLETE", "COMPLETE", parent_tail=question("close"))

        _text, payload = self.init("--mode", "all")

        self.assertEqual(self.dispositions(payload), {PARENT: "refine", FREE: "run"})

    def test_a_pending_user_check_does_not_exclude_the_parent(self):
        # The handler proves the criteria, then holds the parent for the check.
        self.build("COMPLETE", "COMPLETE", parent_tail=USER_RUN_VERIFICATION)

        _text, payload = self.init("--mode", "all")

        self.assertEqual(self.dispositions(payload), {PARENT: "close", FREE: "run"})
        self.assertEqual(self.excluded_reasons(payload), {})

    def test_a_placement_verdict_does_not_hold_a_parent_that_builds_nothing(self):
        # The free item carries the same line and is held, so the line does give the verdict.
        for tail, expected in (("", "close"), (question("close"), "refine")):
            with self.subTest(expected=expected):
                self.build(
                    "COMPLETE", "COMPLETE", parent_tail=NEW_RULE_LINE + tail, free_tail=NEW_RULE_LINE,
                )

                _text, payload = self.init("--mode", "all")

                self.assertEqual(self.dispositions(payload), {PARENT: expected})
                self.assertEqual(self.excluded_reasons(payload), {FREE: "placement"})

    def test_an_open_prerequisite_that_no_step_names_keeps_the_parent_queued(self):
        # Step 1 names 101, which is closed. Row 102 blocks the parent, no step names it, and it is open.
        self.write_item(PARENT, title="Parent", body=PARENT_BODY.replace("Item 102", "The other part"))
        self.write_item(FIRST_SUB, title="First sub", status="COMPLETE", blocks=[PARENT], body=BODY)
        self.write_item(SECOND_SUB, title="Prerequisite", blocks=[PARENT], body=BODY)
        self.write_item(FREE, title="Free", body=BODY)
        code, _out, err = self.run_main("--write")
        self.assertEqual(code, 0, err)

        _text, payload = self.init("--mode", "all")

        queued = [entry["id"] for entry in payload["queue"]]
        self.assertLess(queued.index(SECOND_SUB), queued.index(PARENT))
        self.assertNotEqual(self.dispositions(payload)[PARENT], "close")


class TestAnOpenSubItemBehavesAsBefore(_ReadyToCloseBase):
    def test_the_parent_queues_behind_its_open_sub_item(self):
        self.build("NOT_STARTED", "COMPLETE")

        _text, payload = self.init("--mode", "all")

        queued = [entry["id"] for entry in payload["queue"]]
        self.assertIn(FIRST_SUB, queued)
        self.assertIn(PARENT, queued)
        self.assertLess(queued.index(FIRST_SUB), queued.index(PARENT))
        self.assertNotEqual(self.dispositions(payload)[PARENT], "close")


class TestNextReadsTheParentAgain(_ReadyToCloseBase):
    def test_a_parent_whose_last_sub_item_closed_is_popped_as_close(self):
        self.build("NOT_STARTED", "COMPLETE")
        _text, payload = self.init("--mode", "specific", "--items", f"{FIRST_SUB},{PARENT}")
        run_id = payload["run"]
        self.assertEqual([entry["id"] for entry in payload["queue"]], [FIRST_SUB, PARENT])
        code, _text, popped = self.loop("--next", "--run", run_id)
        self.assertEqual((code, popped["next"]), (0, FIRST_SUB))
        # The sub-item closes during the run. The index is not regenerated.
        self.loop("--mark", "--run", run_id, "--id", FIRST_SUB, "--outcome", "COMPLETE")
        self.write_item(FIRST_SUB, title="First sub", status="COMPLETE", blocks=[PARENT], body=BODY)

        code, text, after = self.loop("--next", "--run", run_id)

        self.assertEqual(code, 0)
        self.assertEqual((after["next"], after["disposition"], after["skipped"]), (PARENT, "close", []))
        self.assertRegex(text, rf"(?m)^Next: {PARENT} .*, close\); 0 remaining$")

    def pop(self) -> tuple[dict, dict, str]:
        """Run `--next`. Returns its JSON line, the parent's run record and the text."""
        code, text, after = self.loop("--next", "--run", self.payload["run"])
        self.assertEqual(code, 0)
        return after, self.read_run(self.payload)["items"][PARENT], text

    def test_a_parent_whose_sub_item_reopened_after_init_is_skipped(self):
        self.build("COMPLETE", "COMPLETE")
        _text, self.payload = self.init("--mode", "specific", "--items", PARENT)
        self.assertEqual(self.dispositions(self.payload), {PARENT: "close"})
        self.write_item(FIRST_SUB, title="First sub", status="NOT_STARTED", blocks=[PARENT], body=BODY)
        code, _out, err = self.run_main("--write")
        self.assertEqual(code, 0, err)

        after, record, text = self.pop()

        self.assertEqual((after["next"], after["skipped"]), (None, [PARENT]))
        self.assertIn(f"Skipped {PARENT}: blocker-open", text)
        self.assertEqual((record["outcome"], record["blocked_by"]), ("SKIPPED", [FIRST_SUB]))

    def test_a_parent_refined_after_init_is_no_longer_ready(self):
        self.build("COMPLETE", "COMPLETE")
        _text, self.payload = self.init("--mode", "specific", "--items", PARENT)
        self.write_item(PARENT, title="Parent", body=PARENT_BODY, extra_frontmatter="refined: true\n")

        after, record, _text = self.pop()

        self.assertEqual((after["next"], after["skipped"]), (None, [PARENT]))
        self.assertEqual((record["outcome"], record["note"]), ("SKIPPED", "no-longer-selectable"))

    def test_a_user_check_written_after_init_keeps_the_parent_as_close(self):
        self.build("COMPLETE", "COMPLETE")
        _text, self.payload = self.init("--mode", "specific", "--items", PARENT)
        self.write_item(PARENT, title="Parent", body=PARENT_BODY + USER_RUN_VERIFICATION)

        after, _record, _text = self.pop()

        self.assertEqual((after["next"], after["disposition"]), (PARENT, "close"))

    def test_a_question_answered_after_init_turns_close_into_refine(self):
        self.build("COMPLETE", "COMPLETE")
        _text, self.payload = self.init("--mode", "specific", "--items", PARENT)
        self.write_item(PARENT, title="Parent", body=PARENT_BODY + question("close"))

        after, _record, _text = self.pop()

        self.assertEqual((after["next"], after["disposition"]), (PARENT, "refine"))

    def test_the_parent_waits_while_the_sub_item_file_stays_open(self):
        self.build("NOT_STARTED", "COMPLETE")
        _text, payload = self.init("--mode", "specific", "--items", f"{FIRST_SUB},{PARENT}")
        run_id = payload["run"]
        self.loop("--next", "--run", run_id)
        # The run file records the sub-item as done, but its item file still reads NOT_STARTED.
        self.loop("--mark", "--run", run_id, "--id", FIRST_SUB, "--outcome", "COMPLETE")

        code, text, after = self.loop("--next", "--run", run_id)

        # The parent is not ready, so it is not popped as `close`. The open blocker holds it.
        self.assertEqual(code, 0)
        self.assertEqual(after["skipped"], [PARENT])
        self.assertIn(f"Skipped {PARENT}: blocker-open", text)


class TestModeSpecificQueuesAReadyParent(_ReadyToCloseBase):
    def test_a_named_ready_parent_is_queued_as_close_with_no_warning(self):
        self.build("COMPLETE", "COMPLETE")

        _text, payload = self.init("--mode", "specific", "--items", f"{PARENT},{FREE}")

        self.assertEqual(self.dispositions(payload), {PARENT: "close", FREE: "refine"})
        self.assertEqual(payload["warnings"], [])


class TestTheCloseIsRecordedAsUnattended(_ReadyToCloseBase):
    def test_a_complete_mark_with_the_record_reads_unattended(self):
        self.build("COMPLETE", "COMPLETE")
        _text, payload = self.init("--mode", "specific", "--items", PARENT)
        run_id = payload["run"]
        self.loop("--next", "--run", run_id)
        self.loop("--mark", "--phase", "selected", "--run", run_id, "--id", PARENT)
        record = self.tmp / "resolution.md"
        record.write_text("Closed 2026-12-23: every acceptance criterion was already met.\n", encoding="utf-8")

        code, _text, marked = self.loop(
            "--mark", "--outcome=COMPLETE", "--run", run_id, "--id", PARENT, "--resolution-file", str(record)
        )

        self.assertEqual(code, 0)
        self.assertTrue(marked["resolution_written"])
        self.assertTrue(self.read_run(payload)["items"][PARENT]["unattended_close"])


class TestPart2HoldsTheProofProcedure(unittest.TestCase):
    def section(self) -> str:
        text = LOOP_PART2.read_text(encoding="utf-8")
        start = text.index("\n## Prove and close\n")
        return text[start:text.index("\n## ", start + 1)]

    def test_the_section_decides_on_the_criteria_lines(self):
        section = self.section()
        for needle in (
            "`planwise:backlog-preflight`", "`refine` mode", "`CRITERIA`", "never on `DISPOSITION`",
            "§ Unattended close", "§ Documented skip",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, section)

    def test_the_section_reads_the_questions_before_the_dispatch(self):
        # A Retry runs Phase 3 again, where the gate fires with no look at the answer.
        section = self.section()
        self.assertLess(section.index("For an answered question, run § Refine step instead"), section.index("\n1. "))

    def test_keeping_the_item_open_is_an_empty_answer_not_an_option(self):
        # Every filled answer queues the item as `refine`, so an option would get it built.
        section = self.section()
        self.assertIn("leave the answer empty to keep the item open", section)
        self.assertNotIn("(C)", section)

    def test_every_step_that_meets_a_ready_parent_points_at_the_section(self):
        text = LOOP_PART2.read_text(encoding="utf-8")
        rest = text.replace(self.section(), "")
        self.assertGreaterEqual(rest.count("§ Prove and close"), 4)
        self.assertNotIn("ready to close (every sub-item closed)", text)


class TestAStaleIndex(_ReadyToCloseBase):
    def test_a_sub_item_closed_in_its_file_makes_the_parent_ready(self):
        self.build("NOT_STARTED", "COMPLETE")
        # The sub-item closes and the index is not regenerated.
        self.write_item(FIRST_SUB, title="First sub", status="COMPLETE", blocks=[PARENT], body=BODY)

        _text, payload = self.init("--mode", "all")

        self.assertEqual(self.dispositions(payload).get(PARENT), "close")


class TestASplitOnAGeneratedIndex(_ReadyToCloseBase):
    """The split path read from an index the real producer renders."""

    def test_the_sub_items_queue_next_and_the_parent_is_popped_to_close(self):
        self.write_item(PARENT, title="Parent", body=BODY)
        self.write_item(FREE, title="Free", body=BODY)
        self.assertEqual(self.run_main("--write")[0], 0)
        _text, payload = self.init("--mode", "specific", "--items", f"{PARENT},{FREE}")
        run_id = payload["run"]
        self.loop("--next", "--run", run_id)
        # The split: two sub-items, a prerequisite of the first, and the parent's numbered steps.
        self.write_item(PARENT, title="Parent", body=PARENT_BODY)
        self.write_item(FIRST_SUB, title="First sub", blocks=[PARENT], body=BODY)
        self.write_item(SECOND_SUB, title="Second sub", blocks=[PARENT], body=BODY)
        self.write_item("104", title="Prerequisite", blocks=[FIRST_SUB], body=BODY)
        self.assertEqual(self.run_main("--write")[0], 0)

        _code, _text, marked = self.loop(
            "--mark", "--run", run_id, "--id", PARENT, "--refined", "DECOMPOSE",
            "--sub-items", f"{FIRST_SUB},{SECOND_SUB}",
        )
        self.loop("--mark", "--run", run_id, "--id", PARENT, "--outcome", "SKIPPED", "--note", "decomposed")

        self.assertLess(marked["queued"].index("104"), marked["queued"].index(FIRST_SUB))
        run = json.loads(Path(payload["state"]).read_text(encoding="utf-8"))
        self.assertEqual(sorted(run["queue"][:3]), [FIRST_SUB, SECOND_SUB, "104"])
        self.assertEqual(run["queue"][3:], [PARENT, FREE])
        for _position in range(3):
            _code, _text, popped = self.loop("--next", "--run", run_id)
            item_id = popped["next"]
            self.loop("--mark", "--run", run_id, "--id", item_id, "--outcome", "COMPLETE")
            self.write_item(item_id, title="Done", status="COMPLETE",
                            blocks=[FIRST_SUB] if item_id == "104" else [PARENT], body=BODY)

        _code, _text, last = self.loop("--next", "--run", run_id)

        self.assertEqual((last["next"], last["disposition"]), (PARENT, "close"))


if __name__ == "__main__":
    unittest.main()
