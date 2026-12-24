#!/usr/bin/env python3
"""The backlog loop queues a decomposed parent whose sub-items all closed, to close it.

A parent is an unrefined item whose numbered `## Resolution` steps name the
sub-items that block it. Once every row that blocks it is COMPLETE or CLOSED,
`--init` queues it with disposition `close`, in every mode, and `--next` pops it
as `close`. The handler then checks the parent's own acceptance criteria. A
parent with an open sub-item behaves as before. Every fixture index is rendered by the real producer,
`generate_backlog_index.py --write`.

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
QUESTION = "\n## Open Questions\n\n### Q1. Is the parent done?\n\nAnswer:\n"
USER_RUN = "\n## Verification\n\n```\n# user-run: open the app -> it starts\n```\n"

# Two numbered steps and enough lines to keep an item out of the short branch.
BODY = "\n## Steps\n\n1. First step.\n2. Second step.\n" + ("\nfiller\n" * 30)
PARENT_BODY = (
    BODY + "\n## Resolution\n\n"
    + "1. Item 101 covers the first part.\n2. Item 102 covers the second part.\n"
)


class _ReadyToCloseBase(_GeneratorFixtureBase):
    def build(self, first_status: str, second_status: str, *, parent_extra: str = "",
              parent_tail: str = "") -> None:
        """The parent, its two sub-items (a closed one lives in Archive) and a free item."""
        self.write_item(PARENT, title="Parent", body=PARENT_BODY + parent_tail, extra_frontmatter=parent_extra)
        self.write_item(FIRST_SUB, title="First sub", status=first_status, blocks=[PARENT], body=BODY)
        self.write_item(
            SECOND_SUB, title="Second sub", status=second_status, blocks=[PARENT],
            archived=second_status in ("COMPLETE", "CLOSED"), body=BODY,
        )
        self.write_item(FREE, title="Free", body=BODY)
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


class TestInitQueuesAReadyParent(_ReadyToCloseBase):
    def test_the_parent_is_queued_to_close(self):
        self.build("COMPLETE", "CLOSED")

        text, payload = self.init("--mode", "all")

        self.assertEqual(self.dispositions(payload).get(PARENT), "close")
        self.assertEqual(payload["excluded"], [])
        self.assertRegex(text, rf"(?m)^  \d+\. {PARENT}  score \d+  route \S+  close  Parent$")

    def test_the_disposition_is_recorded_in_the_run_file(self):
        self.build("COMPLETE", "COMPLETE")

        _text, payload = self.init("--mode", "all")

        run = json.loads(Path(payload["state"]).read_text(encoding="utf-8"))
        self.assertEqual(run["queue_meta"][PARENT]["disposition_at_init"], "close")

    def test_the_parent_takes_no_refine_slot(self):
        self.build("COMPLETE", "COMPLETE")

        _text, payload = self.init("--mode", "all", "--refine-max", "1")

        self.assertEqual(self.dispositions(payload), {PARENT: "close", FREE: "refine"})

    def test_next_pops_the_parent_as_close(self):
        self.build("COMPLETE", "COMPLETE")
        _text, payload = self.init("--mode", "specific", "--items", PARENT)

        code, _text, popped = self.loop("--next", "--run", payload["run"])

        self.assertEqual((code, popped["next"], popped["disposition"]), (0, PARENT, "close"))
        self.assertFalse(popped["refined"])

    def test_a_refined_parent_is_not_queued_to_close(self):
        self.build("COMPLETE", "COMPLETE", parent_extra="refined: true\n")

        _text, payload = self.init("--mode", "all")

        self.assertNotEqual(self.dispositions(payload).get(PARENT), "close")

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
        self.assertNotEqual(self.dispositions(payload).get(PARENT), "close")


class TestAnOpenSubItemBehavesAsBefore(_ReadyToCloseBase):
    def test_the_parent_queues_behind_its_open_sub_item(self):
        self.build("NOT_STARTED", "COMPLETE")

        _text, payload = self.init("--mode", "all")

        queued = [entry["id"] for entry in payload["queue"]]
        self.assertIn(FIRST_SUB, queued)
        self.assertIn(PARENT, queued)
        self.assertLess(queued.index(FIRST_SUB), queued.index(PARENT))
        self.assertNotEqual(self.dispositions(payload).get(PARENT), "close")


class TestNextPopsAParentWhoseLastSubItemClosed(_ReadyToCloseBase):
    def test_the_parent_is_popped_as_close(self):
        self.build("NOT_STARTED", "COMPLETE")
        _text, payload = self.init("--mode", "specific", "--items", f"{FIRST_SUB},{PARENT}")
        run_id = payload["run"]
        self.assertEqual([entry["id"] for entry in payload["queue"]], [FIRST_SUB, PARENT])
        code, _text, popped = self.loop("--next", "--run", run_id)
        self.assertEqual((code, popped["next"]), (0, FIRST_SUB))
        # The sub-item closes during the run. The index is not regenerated.
        self.loop("--mark", "--run", run_id, "--id", FIRST_SUB, "--outcome", "COMPLETE")
        self.write_item(FIRST_SUB, title="First sub", status="COMPLETE", blocks=[PARENT], body=BODY)

        code, _text, after = self.loop("--next", "--run", run_id)

        self.assertEqual(code, 0)
        self.assertEqual((after["next"], after["disposition"], after["skipped"]), (PARENT, "close", []))

    def test_the_parent_waits_while_the_sub_item_file_stays_open(self):
        self.build("NOT_STARTED", "COMPLETE")
        _text, payload = self.init("--mode", "specific", "--items", f"{FIRST_SUB},{PARENT}")
        run_id = payload["run"]
        self.loop("--next", "--run", run_id)
        # The run file records the sub-item as done, but its item file still reads NOT_STARTED.
        self.loop("--mark", "--run", run_id, "--id", FIRST_SUB, "--outcome", "COMPLETE")

        code, text, after = self.loop("--next", "--run", run_id)

        # The parent is not ready, so it is not popped to close. The open blocker holds it.
        self.assertEqual(code, 0)
        self.assertEqual(after["skipped"], [PARENT])
        self.assertIn(f"Skipped {PARENT}: blocker-open", text)


class TestModeSpecificQueuesAReadyParent(_ReadyToCloseBase):
    def test_a_named_ready_parent_is_queued_to_close_without_a_warning(self):
        self.build("COMPLETE", "COMPLETE")

        _text, payload = self.init("--mode", "specific", "--items", f"{PARENT},{FREE}")

        self.assertEqual([entry["id"] for entry in payload["queue"]], [PARENT, FREE])
        self.assertEqual(self.dispositions(payload)[PARENT], "close")
        self.assertEqual(payload["warnings"], [])


class TestAReadyParentStillWaitsForTheUser(_ReadyToCloseBase):
    def test_an_unanswered_question_or_a_user_run_step_excludes_it(self):
        for tail, reason in (
            (QUESTION, backlog_loop.OPEN_QUESTIONS_REASON),
            (USER_RUN, backlog_loop.USER_RUN_REASON),
        ):
            with self.subTest(reason=reason):
                self.build("COMPLETE", "COMPLETE", parent_tail=tail)

                _text, payload = self.init("--mode", "all")

                self.assertNotIn(PARENT, self.dispositions(payload))
                reasons = {entry["id"]: entry["reason"] for entry in payload["excluded"]}
                self.assertEqual(reasons.get(PARENT), reason)

    def test_one_that_appears_after_init_skips_it_at_next(self):
        for tail, note in (
            (QUESTION, backlog_loop.OPEN_QUESTIONS_NOTE),
            (USER_RUN, backlog_loop.USER_RUN_REASON),
        ):
            with self.subTest(note=note):
                self.build("COMPLETE", "COMPLETE")
                _text, payload = self.init("--mode", "specific", "--items", PARENT)
                self.write_item(PARENT, title="Parent", body=PARENT_BODY + tail)

                _code, text, after = self.loop("--next", "--run", payload["run"])

                self.assertEqual((after["next"], after["skipped"]), (None, [PARENT]))
                self.assertIn(f"Skipped {PARENT}: {note}", text)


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
