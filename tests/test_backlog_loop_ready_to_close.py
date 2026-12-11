#!/usr/bin/env python3
"""The backlog loop leaves a decomposed parent whose sub-items all closed to the user.

A parent is an unrefined item whose numbered `## Resolution` steps name the
sub-items that block it. Once every row that blocks it is COMPLETE or CLOSED,
`--init` excludes it with the reason `ready to close (every sub-item closed)`.
`--next` skips a queued parent whose last sub-item closed during the run.
`--mode specific` drops it with a warning. A parent with an open sub-item
behaves as before. Every fixture index is rendered by the real producer,
`generate_backlog_index.py --write`.

Run with:  python -m pytest tests/test_backlog_loop_ready_to_close.py
"""

import contextlib
import io
import json
import re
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
REASON = "ready to close (every sub-item closed)"

# Two numbered steps and enough lines to keep an item out of the short branch.
BODY = "\n## Steps\n\n1. First step.\n2. Second step.\n" + ("\nfiller\n" * 30)
PARENT_BODY = (
    BODY + "\n## Resolution\n\n"
    + "1. Item 101 covers the first part.\n2. Item 102 covers the second part.\n"
)


class _ReadyToCloseBase(_GeneratorFixtureBase):
    def build(self, first_status: str, second_status: str, *, parent_extra: str = "") -> None:
        """The parent, its two sub-items (a closed one lives in Archive) and a free item."""
        self.write_item(PARENT, title="Parent", body=PARENT_BODY, extra_frontmatter=parent_extra)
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

    def excluded_reasons(self, payload: dict) -> dict:
        return {entry["id"]: entry["reason"] for entry in payload["excluded"]}


class TestInitExcludesAReadyParent(_ReadyToCloseBase):
    def test_the_parent_is_listed_as_excluded_and_never_queued(self):
        self.build("COMPLETE", "CLOSED")

        text, payload = self.init("--mode", "all")

        self.assertEqual([entry["id"] for entry in payload["queue"]], [FREE])
        self.assertEqual(self.excluded_reasons(payload).get(PARENT), REASON)
        self.assertRegex(text, rf"(?m)^  {PARENT}  route \S+  {re.escape(REASON)}$")

    def test_the_reason_is_recorded_in_the_run_file(self):
        self.build("COMPLETE", "COMPLETE")

        _text, payload = self.init("--mode", "all")

        run = json.loads(Path(payload["state"]).read_text(encoding="utf-8"))
        self.assertEqual({entry["id"]: entry["reason"] for entry in run["excluded"]}[PARENT], REASON)

    def test_a_refined_parent_is_not_excluded_for_this_reason(self):
        self.build("COMPLETE", "COMPLETE", parent_extra="refined: true\n")

        _text, payload = self.init("--mode", "all")

        self.assertNotEqual(self.excluded_reasons(payload).get(PARENT), REASON)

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
        self.assertNotEqual(self.excluded_reasons(payload).get(PARENT), REASON)


class TestAnOpenSubItemBehavesAsBefore(_ReadyToCloseBase):
    def test_the_parent_queues_behind_its_open_sub_item(self):
        self.build("NOT_STARTED", "COMPLETE")

        _text, payload = self.init("--mode", "all")

        queued = [entry["id"] for entry in payload["queue"]]
        self.assertIn(FIRST_SUB, queued)
        self.assertIn(PARENT, queued)
        self.assertLess(queued.index(FIRST_SUB), queued.index(PARENT))
        self.assertNotEqual(self.excluded_reasons(payload).get(PARENT), REASON)


class TestNextSkipsAParentWhoseLastSubItemClosed(_ReadyToCloseBase):
    def test_the_parent_is_skipped_with_the_reason_as_its_note(self):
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
        self.assertEqual(after["skipped"], [PARENT])
        self.assertIsNone(after["next"])
        self.assertIn(f"Skipped {PARENT}: {REASON}", text)
        run = json.loads(Path(payload["state"]).read_text(encoding="utf-8"))
        self.assertEqual(run["items"][PARENT]["outcome"], "SKIPPED")
        self.assertEqual(run["items"][PARENT]["note"], REASON)

    def test_the_parent_waits_while_the_sub_item_file_stays_open(self):
        self.build("NOT_STARTED", "COMPLETE")
        _text, payload = self.init("--mode", "specific", "--items", f"{FIRST_SUB},{PARENT}")
        run_id = payload["run"]
        self.loop("--next", "--run", run_id)
        # The run file records the sub-item as done, but its item file still reads NOT_STARTED.
        self.loop("--mark", "--run", run_id, "--id", FIRST_SUB, "--outcome", "COMPLETE")

        code, text, after = self.loop("--next", "--run", run_id)

        # The parent is not ready, so the ready-to-close skip never fires. The open blocker holds it.
        self.assertEqual(code, 0)
        self.assertEqual(after["skipped"], [PARENT])
        self.assertIn(f"Skipped {PARENT}: blocker-open", text)
        self.assertNotIn(REASON, text)


class TestModeSpecificDropsAReadyParent(_ReadyToCloseBase):
    def test_a_named_ready_parent_is_dropped_with_a_warning(self):
        self.build("COMPLETE", "COMPLETE")

        _text, payload = self.init("--mode", "specific", "--items", f"{PARENT},{FREE}")

        self.assertEqual([entry["id"] for entry in payload["queue"]], [FREE])
        self.assertEqual(payload["warnings"], [f"warning: item {PARENT} dropped: {REASON}"])


if __name__ == "__main__":
    unittest.main()
