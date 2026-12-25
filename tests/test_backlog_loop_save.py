"""Tests for the loop's run-file save when Windows refuses the replace.

A replace of a file that another process holds open raises `PermissionError`.
The save retries it. A save that fails on every try exits 4, keeps the run
file's bytes, and leaves no temporary file, so the same command can run again.

Each case refuses `os.replace` for the run folder only, so the item-file writers
of the same command still work. A `--mark` that writes the item file saves the
run file twice: once before the writes, to say what they will be, and once after.
A refusal that starts between the two leaves writes to report. The failed mark
names them, and its rerun reports them.

Run with:  python -m pytest tests/test_backlog_loop_save.py -q
"""

import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import atomic_replace
import backlog_loop
import update_backlog
from simulated_error import simulated_errors
from test_backlog_loop import RUN_ID, _LoopFixtureBase, item_filename
from test_backlog_loop_user_check import CHECK, _RunBase

REAL_REPLACE = os.replace
DECISION = "Question: which helper?\nOptions: (A) the reader (B) the writer"
RECORD = "Closed: the helper is in place."


class _RefusingSave:
    """Refuses the run file's replace on demand, with no real wait between tries."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(atomic_replace.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def refuse(self, times: int | None = None, after: int = 0):
        """Refuse the replace of a run file `times` times, or every time.

        The first `after` replaces go through."""
        sim = self.enterContext(simulated_errors())
        self.refusals = 0
        passed = []

        def fake(src, dst):
            if Path(dst).parent.name == "Backlog-Runs" and (times is None or self.refusals < times):
                if len(passed) < after:
                    passed.append(dst)
                else:
                    self.refusals += 1
                    raise sim.error(PermissionError(13, "Access is denied"))
            REAL_REPLACE(src, dst)

        return mock.patch.object(atomic_replace.os, "replace", fake)


class TestRunFileSave(_RefusingSave, _LoopFixtureBase):
    def popped(self) -> tuple[dict, str]:
        """A new run with its first item popped: (the init payload, the item id)."""
        with mock.patch.object(backlog_loop, "run_id_now", return_value=RUN_ID):
            payload = self.init("--mode", "all")
        code, _text, next_payload = self.loop("--next", "--run", RUN_ID)
        self.assertEqual(code, 0, next_payload)
        return payload, next_payload["next"]

    def leftovers(self) -> list[str]:
        return sorted(path.name for path in self.runs_dir.iterdir() if path.name.endswith(".tmp"))

    def test_a_refusal_that_passes_is_retried(self):
        payload, item_id = self.popped()
        with self.refuse(times=2):
            code, _text, marked = self.loop("--mark", "--run", RUN_ID, "--id", item_id, "--phase", "acting")
        self.assertEqual(code, 0, marked)
        self.assertEqual(self.refusals, 2)
        self.assertEqual(self.read_run(payload)["items"][item_id]["phase"], "acting")

    def test_a_refusal_on_every_try_exits_4_and_keeps_the_run_file(self):
        payload, item_id = self.popped()
        before = self.run_path(payload).read_bytes()
        with self.refuse():
            code, _text, error = self.loop("--mark", "--run", RUN_ID, "--id", item_id, "--phase", "acting")
        self.assertEqual(code, 4, error)
        self.assertEqual(self.refusals, atomic_replace.REPLACE_ATTEMPTS)
        self.assertIn("could not save the run file", error["error"])
        self.assertIn("Run the same command again", error["error"])
        self.assertEqual(self.run_path(payload).read_bytes(), before)
        self.assertEqual(self.leftovers(), [])

    def item_text_of(self, item_id: str) -> str:
        return (self.backlog_dir / item_filename(item_id)).read_text(encoding="utf-8")

    def record_file(self) -> str:
        path = self.tmp / "resolution.md"
        path.write_text(RECORD, encoding="utf-8")
        return str(path)

    def fail_after_the_item_writes(self, *mark: str) -> dict:
        """Run a mark whose final save is refused. Returns the error payload."""
        with self.refuse(after=1):
            code, _text, error = self.loop(*mark)
        self.assertEqual(code, 4, error)
        self.assertIn("could not save the run file", error["error"])
        return error

    def test_the_same_command_works_afterwards_and_writes_no_second_question(self):
        payload, item_id = self.popped()
        mark = ("--mark", "--run", RUN_ID, "--id", item_id, "--outcome", "SKIPPED", "--decision", DECISION)
        error = self.fail_after_the_item_writes(*mark)
        self.assertEqual(error["item_file_written"], ["a question block"])

        code, _text, marked = self.loop(*mark)
        self.assertEqual(code, 0, marked)
        self.assertIs(marked["decision_written"], True)
        self.assertEqual(self.item_text_of(item_id).count("### Q"), 1)
        record = self.read_run(payload)["items"][item_id]
        self.assertEqual((record["outcome"], record["user_input_needed"]), ("SKIPPED", True))
        self.assertNotIn("pending_mark", record)

    def test_a_refusal_before_the_item_writes_leaves_the_item_file_alone(self):
        payload, item_id = self.popped()
        self.write_item(item_id, "IN_PROGRESS", "short")
        before = (self.item_text_of(item_id), self.run_path(payload).read_bytes())
        with self.refuse():
            code, _text, error = self.loop(
                "--mark", "--run", RUN_ID, "--id", item_id, "--outcome", "SKIPPED", "--decision", DECISION
            )
        self.assertEqual((code, error["item_file_written"]), (4, []))
        self.assertNotIn("already holds", error["error"])
        self.assertEqual((self.item_text_of(item_id), self.run_path(payload).read_bytes()), before)

    def test_a_needs_plan_refusal_writes_no_question(self):
        payload, item_id = self.popped()
        path = self.backlog_dir / item_filename(item_id)
        path.write_text("# An item with no frontmatter\n", encoding="utf-8", newline="\n")
        before = (path.read_bytes(), self.run_path(payload).read_bytes())

        code, _text, error = self.loop(
            "--mark", "--run", RUN_ID, "--id", item_id, "--outcome", "SKIPPED", "--needs-plan", "--decision", DECISION
        )
        self.assertEqual(code, 1, error)
        self.assertIn("--needs-plan could not write needs_plan", error["error"])
        self.assertEqual((path.read_bytes(), self.run_path(payload).read_bytes()), before)

    def test_a_rerun_reports_the_resolution_the_failed_mark_appended(self):
        payload, item_id = self.popped()
        mark = ("--mark", "--run", RUN_ID, "--id", item_id, "--outcome=COMPLETE",
                "--resolution-file", self.record_file())
        error = self.fail_after_the_item_writes(*mark)
        self.assertEqual(error["item_file_written"], ["the Resolution"])
        self.assertIn("The item file already holds: the Resolution.", error["error"])
        # A second failure in a row still knows what the first one wrote.
        with self.refuse():
            code, _text, again = self.loop(*mark)
        self.assertEqual((code, again["item_file_written"]), (4, ["the Resolution"]))

        code, _text, marked = self.loop(*mark)
        self.assertEqual(code, 0, marked)
        self.assertIs(marked["resolution_written"], True)
        self.assertIs(self.read_run(payload)["items"][item_id]["resolution_written"], True)
        self.assertEqual(self.item_text_of(item_id).count(RECORD), 1)

        # The mark is saved now, so one more call is a repeat and wrote nothing.
        code, _text, repeat = self.loop(*mark)
        self.assertEqual((code, repeat["resolution_written"]), (0, False))

    def test_a_rerun_reports_a_resolution_added_to_a_saved_outcome(self):
        _payload, item_id = self.popped()
        mark = ("--mark", "--run", RUN_ID, "--id", item_id, "--outcome=COMPLETE")
        code, _text, saved = self.loop(*mark)
        self.assertEqual(code, 0, saved)
        mark = (*mark, "--resolution-file", self.record_file())
        self.fail_after_the_item_writes(*mark)

        code, _text, marked = self.loop(*mark)
        self.assertEqual((code, marked["resolution_written"]), (0, True))

    def test_a_first_mark_claims_no_resolution_that_was_already_there(self):
        # The unattended close: update_backlog.py appends the record, then the mark passes it too.
        _payload, item_id = self.popped()
        path = self.backlog_dir / item_filename(item_id)
        update_backlog.append_resolution_section(path, RECORD)

        code, _text, marked = self.loop(
            "--mark", "--run", RUN_ID, "--id", item_id, "--outcome=COMPLETE",
            "--resolution-file", self.record_file(),
        )
        self.assertEqual((code, marked["resolution_written"]), (0, False))

    def test_a_rerun_reports_the_status_the_failed_skip_restored(self):
        _payload, item_id = self.popped()
        self.write_item(item_id, "IN_PROGRESS", "short")
        mark = ("--mark", "--run", RUN_ID, "--id", item_id, "--outcome", "SKIPPED")
        error = self.fail_after_the_item_writes(*mark)
        self.assertEqual(error["item_file_written"], ["status restored to NOT_STARTED"])

        code, text, marked = self.loop(*mark)
        self.assertEqual(code, 0, marked)
        self.assertEqual(marked["restored_status"], "NOT_STARTED")
        self.assertIn(f"Restored {item_id} status to NOT_STARTED", text)

    def test_a_first_skip_of_an_item_never_started_restores_nothing(self):
        _payload, item_id = self.popped()
        code, text, marked = self.loop("--mark", "--run", RUN_ID, "--id", item_id, "--outcome", "SKIPPED")
        self.assertEqual((code, marked["restored_status"]), (0, None))
        self.assertNotIn("Restored", text)

    def refuse_remove(self, times: int | None = None):
        """Refuse the delete of a file in the run folder `times` times, or every time."""
        sim = self.enterContext(simulated_errors())
        real, refused = os.remove, []

        def fake(path):
            if Path(path).parent.name == "Backlog-Runs" and (times is None or len(refused) < times):
                refused.append(path)
                raise sim.error(PermissionError(13, "Access is denied"))
            real(path)

        return mock.patch.object(atomic_replace.os, "remove", fake)

    def test_init_under_a_lasting_refusal_leaves_no_run_file(self):
        with self.refuse():
            code, _text, error = self.loop("--init", "--mode", "all")
        self.assertEqual(code, 4, error)
        self.assertEqual(list(self.runs_dir.iterdir()), [])

    def test_a_refused_delete_is_retried_too(self):
        with self.refuse(), self.refuse_remove(times=1):
            code, _text, error = self.loop("--init", "--mode", "all")
        self.assertEqual(code, 4, error)
        self.assertEqual(list(self.runs_dir.iterdir()), [])

    def test_init_reports_exit_4_when_the_delete_is_refused_as_well(self):
        # A process that holds the new file can block both the replace and the delete.
        with self.refuse(), self.refuse_remove():
            code, _text, error = self.loop("--init", "--mode", "all")
        self.assertEqual(code, 4, error)
        self.assertIn("Run the same command again", error["error"])

    def test_a_new_run_file_has_the_mode_of_a_normal_new_file(self):
        # `--init` claims the name with an empty file, and the save keeps that file's mode.
        plain = self.tmp / "plain.txt"
        plain.write_text("x", encoding="utf-8")
        payload = self.init("--mode", "all")
        self.assertEqual(
            stat.S_IMODE(self.run_path(payload).stat().st_mode), stat.S_IMODE(plain.stat().st_mode)
        )


class TestAHoldSaveThatFails(_RefusingSave, _RunBase):
    def test_a_rerun_reports_the_check_block_the_failed_hold_wrote(self):
        self.start()
        self.rewrite(CHECK)
        hold = ("--outcome", "AWAITING_CHECK")
        with self.refuse(after=1):
            code, _text, error = self.mark(*hold)
        self.assertEqual(code, 4, error)
        self.assertEqual(error["item_file_written"], ["1 user check block(s)"])

        code, text, held = self.mark(*hold)
        self.assertEqual(code, 0, held)
        self.assertIn("Wrote 1 user check block(s)", text)
        self.assertEqual(self.path.read_text(encoding="utf-8").count("### Q"), 1)


if __name__ == "__main__":
    unittest.main()
