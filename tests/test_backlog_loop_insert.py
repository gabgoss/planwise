#!/usr/bin/env python3
"""Unit tests for `backlog_loop.py --insert`, which adds items to a running loop.

Each test runs a real `--init` on the `_LoopFixtureBase` tree of
`test_backlog_loop.py`, then writes new items into the fixture backlog, as a
split or a filed review finding does, and inserts them. A `--mode all` run over
that tree queues 001, 002, 006 and 007.

Run with:  python -m pytest tests/test_backlog_loop_insert.py -q
"""

import json
import sys
import unittest
from pathlib import Path

# Allow imports whether pytest is launched from the repo root or scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import backlog_loop
from test_backlog_loop import _LoopFixtureBase, item_filename

ORIGINAL_QUEUE = ["001", "002", "006", "007"]


def refined_text(item_id: str, resolution_extra: str = "", verification_extra: str = "") -> str:
    """A short refined item: route A unless `resolution_extra` carries a signal."""
    lines = [
        "---", f"id: {item_id}", "status: NOT_STARTED", "refined: true", "---", "", f"# Item {item_id}", "",
        "## Resolution", "", "1. Adjust the helper.",
    ]
    if resolution_extra:
        lines.extend(["", resolution_extra])
    lines.extend(["", "## Verification", "", "```", "python -m pytest -q", "# expect: all pass"])
    if verification_extra:
        lines.append(verification_extra)
    lines.extend(["```", "", "## Open Questions", "", "None."])
    return "\n".join(lines) + "\n"


class _InsertBase(_LoopFixtureBase):
    def add_item(self, item_id: str, kind: str = "short", status: str = "NOT_STARTED",
                 blocks: str = "", text: str | None = None) -> Path:
        """Write one new item file and append its hub row, as the author does."""
        path = self.write_item(item_id, status, kind)
        if text is not None:
            path.write_text(text, encoding="utf-8", newline="\n")
        with open(self.backlog_dir / "00-Index-Backlog.md", "a", encoding="utf-8") as handle:
            handle.write(
                f"| {item_id} | Item {item_id} | Low | {status} | INFRA | 2026-10-02 | "
                f"{blocks} | 0 | [01]({item_filename(item_id)}) |\n"
            )
        return path

    def set_blocks(self, item_id: str, blocks: str) -> None:
        index = self.backlog_dir / "00-Index-Backlog.md"
        lines = index.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines):
            cells = line.split("|")
            if len(cells) > 8 and cells[1].strip() == item_id:
                cells[7] = f" {blocks} "
                lines[number] = "|".join(cells)
        index.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def insert(self, payload: dict, *extra: str) -> tuple[int, str, dict]:
        return self.loop("--insert", "--run", payload["run"], *extra)


class TestInsertOrder(_InsertBase):
    def test_inserted_items_head_the_queue(self):
        payload = self.init("--mode", "all")
        self.add_item("010")
        self.add_item("011")

        code, text, result = self.insert(payload, "--items", "010,011")

        self.assertEqual(code, 0, result)
        self.assertEqual(result["queued"], ["010", "011"])
        self.assertEqual(self.read_run(payload)["queue"], ["010", "011", *ORIGINAL_QUEUE])
        self.assertIn("Queued 010 (refine)", text)

    def test_a_sibling_blocker_is_ordered_first(self):
        payload = self.init("--mode", "all")
        self.add_item("010")
        self.add_item("011", blocks="[010]")

        _code, _text, result = self.insert(payload, "--items", "010,011")

        self.assertEqual(result["queued"], ["011", "010"])
        run = self.read_run(payload)
        self.assertEqual(run["queue"], ["011", "010", *ORIGINAL_QUEUE])
        self.assertEqual(run["queue_meta"]["010"]["blocked_by_at_init"], ["011"])

    def test_a_queued_blocker_moves_ahead_and_no_other_item_moves(self):
        payload = self.init("--mode", "all")
        self.add_item("010")
        self.set_blocks("007", "[010]")

        self.insert(payload, "--items", "010")

        self.assertEqual(self.read_run(payload)["queue"], ["007", "010", "001", "002", "006"])

    def test_a_held_blocker_leaves_the_item_and_its_dependant_waiting(self):
        payload = self.init("--mode", "all")
        self.add_item("011")
        self.add_item("010", blocks="[011]")
        self.set_blocks("004", "[005, 010]")

        code, _text, result = self.insert(payload, "--items", "010,011")

        self.assertEqual(code, 0, result)
        self.assertEqual(result["queued"], [])
        run = self.read_run(payload)
        self.assertEqual(run["queue"], ORIGINAL_QUEUE)
        waiting = {entry["id"]: entry["blocked_by"] for entry in run["waiting"]}
        self.assertEqual(waiting["010"], ["004"])
        self.assertEqual(waiting["011"], ["010"])


    def test_a_worked_blocker_that_is_still_open_leaves_the_item_waiting(self):
        payload = self.init("--mode", "all")
        self.loop("--next", "--run", payload["run"])
        self.loop("--mark", "--run", payload["run"], "--id", "001", "--outcome", "SKIPPED", "--note", "held")
        self.add_item("010")
        self.set_blocks("001", "[010]")

        _code, _text, result = self.insert(payload, "--items", "010")

        self.assertEqual(result["queued"], [])
        self.assertEqual(result["waiting"], [{"id": "010", "blocked_by": ["001"]}])

    def test_the_current_item_does_not_hold_back_what_it_blocks(self):
        payload = self.init("--mode", "all")
        self.loop("--next", "--run", payload["run"])
        self.add_item("010")
        self.set_blocks("001", "[010]")

        _code, _text, result = self.insert(payload, "--items", "010")

        self.assertEqual(result["queued"], ["010"])

    def test_a_cycle_moves_no_queued_item(self):
        payload = self.init("--mode", "all")
        self.add_item("010", blocks="[011]")
        self.add_item("011", blocks="[010]")
        self.set_blocks("007", "[010]")

        _code, _text, result = self.insert(payload, "--items", "010,011")

        self.assertEqual(result["queued"], [])
        self.assertEqual(self.read_run(payload)["queue"], ORIGINAL_QUEUE)
        self.assertEqual(sorted(entry["id"] for entry in result["waiting"]), ["010", "011"])


class TestInsertVerdicts(_InsertBase):
    def test_an_unrefined_item_is_refined_whatever_the_cap(self):
        payload = self.init("--mode", "all")
        self.add_item("010")

        self.insert(payload, "--items", "010")

        run = self.read_run(payload)
        self.assertEqual(run["refine_max"], 0)
        meta = run["queue_meta"]["010"]
        self.assertEqual(meta["disposition_at_init"], "refine")
        self.assertFalse(meta["refined_at_init"])
        self.assertEqual(
            set(meta),
            {"route_at_init", "score", "feature", "refined_at_init", "disposition_at_init", "enqueued_from"},
        )
        self.assertIsNone(meta["enqueued_from"])

    def test_a_refined_route_a_item_runs(self):
        payload = self.init("--mode", "all")
        self.add_item("010", text=refined_text("010"))

        self.insert(payload, "--items", "010")

        meta = self.read_run(payload)["queue_meta"]["010"]
        self.assertEqual((meta["route_at_init"], meta["disposition_at_init"]), ("A", "run"))

    def test_the_eligibility_reasons_exclude(self):
        payload = self.init("--mode", "all")
        self.add_item("010", text=refined_text("010", resolution_extra="This work spans a multi-sprint effort."))
        self.add_item("011", text=refined_text("011", verification_extra="# user-run: open the app -> it starts"))
        self.add_item("012", kind="needs_plan")
        self.add_item("013", kind="questions")
        self.add_item(
            "014",
            text="---\nid: 014\nstatus: NOT_STARTED\n---\n\n# Item 014\n\n## Files Touched\n\n"
                 "| Path | Role | Size |\n|------|------|------|\n| `.claude/rules/new-rule.md` | CREATE | S |\n",
        )

        code, _text, result = self.insert(payload, "--items", "010,011,012,013,014")

        self.assertEqual(code, 0, result)
        # A user check alone never keeps an item out: the loop builds it, then holds it for the check.
        self.assertEqual(result["queued"], ["011"])
        reasons = {entry["id"]: entry["reason"] for entry in self.read_run(payload)["excluded"]}
        self.assertEqual(reasons["010"], backlog_loop.EXCLUDED_REASON)
        self.assertEqual(reasons["012"], backlog_loop.NEEDS_PLAN_REASON)
        self.assertEqual(reasons["013"], backlog_loop.OPEN_QUESTIONS_REASON)
        self.assertEqual(reasons["014"], backlog_loop.PLACEMENT_REASON)

    def test_a_second_insert_replaces_the_excluded_entry(self):
        payload = self.init("--mode", "all")
        path = self.add_item("010", kind="needs_plan")
        self.insert(payload, "--items", "010")
        path.write_text(refined_text("010"), encoding="utf-8", newline="\n")

        self.insert(payload, "--items", "010")

        run = self.read_run(payload)
        self.assertEqual(run["queue"][0], "010")
        self.assertNotIn("010", [entry["id"] for entry in run["excluded"]])

    def test_queued_worked_closed_and_unknown_ids_are_refused(self):
        payload = self.init("--mode", "all")
        self.loop("--next", "--run", payload["run"])
        self.add_item("010", status="COMPLETE")

        code, text, result = self.insert(payload, "--items", "001,002,010,999")

        self.assertEqual(code, 0, result)
        self.assertEqual(result["queued"], [])
        self.assertEqual([entry["id"] for entry in result["refused"]], ["001", "002", "010", "999"])
        self.assertIn("Not queued 001: already worked in this run", text)
        self.assertIn("Not queued 002: already queued", text)
        self.assertIn("Not queued 010: closed", text)
        self.assertIn("Not queued 999: not in the backlog index", text)


class TestInsertSources(_InsertBase):
    def test_decomposed_takes_the_recorded_sub_items_in_record_order(self):
        payload = self.init("--mode", "all")
        self.loop("--next", "--run", payload["run"])
        paths = [self.add_item(item_id, kind="needs_plan") for item_id in ("010", "011")]
        self.loop("--mark", "--run", payload["run"], "--id", "001", "--refined", "DECOMPOSE",
                  "--sub-items", "011,010")
        for item_id, path in zip(("010", "011"), paths):
            path.write_text(refined_text(item_id).replace("refined: true", "refined: false"),
                            encoding="utf-8", newline="\n")

        code, text, result = self.insert(payload, "--decomposed")

        self.assertEqual(code, 0, result)
        self.assertEqual(result["queued"], ["011", "010"])
        run = self.read_run(payload)
        self.assertEqual(run["queue"][:2], ["011", "010"])
        self.assertEqual(run["queue_meta"]["011"]["enqueued_from"], "001")
        self.assertNotIn("001", result["queued"])
        self.assertIn("Queued 011 (refine) from 001", text)

    def test_source_names_the_parent(self):
        payload = self.init("--mode", "all")
        self.add_item("010")

        self.insert(payload, "--items", "010", "--source", "007")

        self.assertEqual(self.read_run(payload)["queue_meta"]["010"]["enqueued_from"], "007")

    def test_items_or_decomposed_and_not_both(self):
        payload = self.init("--mode", "all")

        for extra in ([], ["--items", "010", "--decomposed"]):
            with self.subTest(extra=extra):
                code, _text, result = self.insert(payload, *extra)
                self.assertEqual(code, 1, result)
                self.assertIn("exactly one of --items or --decomposed", result["error"])


class TestInsertPullsInBlockers(_InsertBase):
    def test_an_open_blocker_outside_the_run_is_added_ahead(self):
        payload = self.init("--mode", "all")
        self.add_item("011")
        self.add_item("010")
        self.set_blocks("011", "[010]")

        code, text, result = self.insert(payload, "--items", "010", "--source", "007")

        self.assertEqual(code, 0, result)
        self.assertEqual(result["queued"], ["011", "010"])
        self.assertEqual(self.read_run(payload)["queue"], ["011", "010", *ORIGINAL_QUEUE])
        self.assertIn("note: added blocker 011 ahead of 010.", text)
        meta = self.read_run(payload)["queue_meta"]
        self.assertEqual(meta["010"]["enqueued_from"], "007")
        self.assertIsNone(meta["011"]["enqueued_from"])

    def test_the_whole_chain_is_added(self):
        payload = self.init("--mode", "all")
        for item_id in ("010", "011", "012"):
            self.add_item(item_id)
        self.set_blocks("012", "[011]")
        self.set_blocks("011", "[010]")

        _code, _text, result = self.insert(payload, "--items", "010")

        self.assertEqual(result["queued"], ["012", "011", "010"])

    def test_a_blocker_that_cannot_queue_adds_nothing_above_it(self):
        payload = self.init("--mode", "all")
        self.add_item("012")
        self.add_item("011", kind="needs_plan")
        self.add_item("010")
        self.set_blocks("012", "[011]")
        self.set_blocks("011", "[010]")

        code, _text, result = self.insert(payload, "--items", "010")

        self.assertEqual(code, 0, result)
        self.assertEqual(result["queued"], [])
        self.assertEqual(self.read_run(payload)["queue"], ORIGINAL_QUEUE)
        self.assertEqual(result["waiting"], [{"id": "010", "blocked_by": ["011"]}])
        self.assertEqual([entry["id"] for entry in result["excluded"]], ["011"])


class TestDecomposeQueuesTheSubItems(_InsertBase):
    def split(self, payload: dict, parent: str, sub_items: str) -> tuple[int, str, dict]:
        """Record a split the way the handler does, then close the parent's pass."""
        code, text, result = self.loop("--mark", "--run", payload["run"], "--id", parent,
                                       "--refined", "DECOMPOSE", "--sub-items", sub_items)
        self.loop("--mark", "--run", payload["run"], "--id", parent, "--outcome", "SKIPPED",
                  "--note", f"decomposed: {sub_items}")
        return code, text, result

    def add_split(self, parent: str, *sub_items: str) -> None:
        """File the sub-items, each blocking `parent`."""
        for item_id in sub_items:
            self.add_item(item_id, blocks=f"[{parent}]", text=refined_text(item_id))

    def name_in_parent(self, parent: str, *sub_items: str) -> None:
        """Give the parent the numbered steps the author writes on a split."""
        steps = "\n".join(f"{n}. Item {item_id} covers part {n}." for n, item_id in enumerate(sub_items, 1))
        path = self.backlog_dir / item_filename(parent)
        path.write_text(path.read_text(encoding="utf-8") + f"\n## Resolution\n\n{steps}\n",
                        encoding="utf-8", newline="\n")

    def close(self, payload: dict, item_id: str) -> None:
        """Work the popped item to COMPLETE, in the run file and in its own file."""
        code, _text, popped = self.loop("--next", "--run", payload["run"])
        self.assertEqual((code, popped["next"]), (0, item_id), popped)
        self.loop("--mark", "--run", payload["run"], "--id", item_id, "--outcome", "COMPLETE")
        path = self.backlog_dir / item_filename(item_id)
        path.write_text(path.read_text(encoding="utf-8").replace("status: NOT_STARTED", "status: COMPLETE"),
                        encoding="utf-8", newline="\n")

    def start(self) -> dict:
        payload = self.init("--mode", "all")
        _code, _text, popped = self.loop("--next", "--run", payload["run"])
        self.assertEqual(popped["next"], "001")
        return payload

    def test_the_sub_items_head_the_queue_and_the_parent_follows_them_as_close(self):
        payload = self.start()
        self.add_split("001", "010", "011")
        self.set_blocks("011", "[001, 010]")

        code, text, result = self.split(payload, "001", "010,011")

        self.assertEqual(code, 0, result)
        self.assertEqual(result["queued"], ["011", "010"])
        run = self.read_run(payload)
        self.assertEqual(run["queue"], ["011", "010", "001", "002", "006", "007"])
        self.assertEqual(run["queue_meta"]["001"]["disposition_at_init"], "close")
        self.assertEqual(run["queue_meta"]["010"]["enqueued_from"], "001")
        self.assertNotIn("enqueued_from", run["queue_meta"]["001"])
        self.assertIn("Queued 011 (run) from 001", text)
        self.assertIn("Queued 001 (close) behind 010", text)
        self.assertEqual(result["remaining"], 6)

    def test_the_boundary_counts_the_inserted_items_and_the_parent(self):
        payload = self.start()
        self.add_split("001", "010", "011")
        self.split(payload, "001", "010,011")

        _code, _text, result = self.loop("--boundary", "--run", payload["run"])

        self.assertEqual(result["remaining"], len(ORIGINAL_QUEUE) - 1 + 3)

    def test_the_parent_is_popped_as_close_and_keeps_its_first_record(self):
        payload = self.start()
        self.name_in_parent("001", "010", "011")
        self.add_split("001", "010", "011")
        self.split(payload, "001", "010,011")
        self.loop("--mark", "--run", payload["run"], "--id", "001", "--lessons", "LL-001")
        self.close(payload, "010")
        self.close(payload, "011")

        code, _text, popped = self.loop("--next", "--run", payload["run"])

        self.assertEqual((code, popped["next"], popped["disposition"]), (0, "001", "close"), popped)
        record = self.read_run(payload)["items"]["001"]
        self.assertIsNone(record["outcome"])
        self.assertEqual(len(record["passes"]), 1)
        self.assertEqual(record["passes"][0]["refine"]["outcome"], "DECOMPOSE")

        self.loop("--mark", "--run", payload["run"], "--id", "001", "--outcome", "COMPLETE")
        _code, text, _result = self.loop("--end", "--run", payload["run"])
        row = next(line for line in text.splitlines() if line.startswith("| 001 "))
        self.assertTrue(row.endswith("| COMPLETE | DECOMPOSE |"), row)
        self.assertIn("  DECOMPOSE: 001", text)
        self.assertIn("  001: LL-001", text)

    def test_decomposed_still_reads_a_split_recorded_on_an_earlier_pass(self):
        payload = self.start()
        self.name_in_parent("001", "010")
        self.add_split("001", "010")
        held = self.add_item("011", kind="needs_plan")
        self.split(payload, "001", "010,011")
        self.close(payload, "010")
        self.loop("--next", "--run", payload["run"])
        held.write_text(refined_text("011"), encoding="utf-8", newline="\n")

        _code, _text, result = self.insert(payload, "--decomposed")

        self.assertEqual(result["queued"], ["011"])

    def test_a_split_of_a_split_goes_ahead_of_the_queued_siblings(self):
        payload = self.start()
        self.add_split("001", "010", "011")
        self.split(payload, "001", "010,011")
        _code, _text, popped = self.loop("--next", "--run", payload["run"])
        self.assertEqual(popped["next"], "010")
        self.add_split("010", "012", "013")

        self.split(payload, "010", "012,013")

        self.assertEqual(
            self.read_run(payload)["queue"], ["012", "013", "010", "011", "001", "002", "006", "007"]
        )

    def test_the_parent_is_blocker_open_while_a_sub_item_is_skipped(self):
        payload = self.start()
        self.name_in_parent("001", "010", "011")
        self.add_split("001", "010", "011")
        self.split(payload, "001", "010,011")
        self.close(payload, "010")
        self.loop("--next", "--run", payload["run"])
        self.loop("--mark", "--run", payload["run"], "--id", "011", "--outcome", "SKIPPED", "--note", "held")

        _code, text, result = self.loop("--next", "--run", payload["run"])

        self.assertIn("Skipped 001: blocker-open", text)
        self.assertEqual(result["next"], "002")
        record = self.read_run(payload)["items"]["001"]
        self.assertEqual(record["blocked_by"], ["011"])
        self.assertEqual(len(record["passes"]), 1)

    def test_an_excluded_sub_item_still_queues_the_parent(self):
        payload = self.start()
        self.add_item("010", blocks="[001]", kind="needs_plan")

        _code, _text, result = self.split(payload, "001", "010")

        self.assertEqual(result["queued"], [])
        self.assertEqual(self.read_run(payload)["queue"], ["001", "002", "006", "007"])

    def test_sub_items_the_backlog_does_not_hold_queue_nothing(self):
        payload = self.start()

        _code, text, result = self.split(payload, "001", "090")

        self.assertEqual(result["queued"], [])
        self.assertEqual(self.read_run(payload)["queue"], ["002", "006", "007"])
        self.assertIn("Not queued 090: not in the backlog index", text)
        self.assertIn("001 is not queued again: the backlog index holds none of its sub-items", text)

    def test_a_parent_that_is_not_ready_is_not_popped_to_close(self):
        payload = self.start()
        self.name_in_parent("001", "010")
        # The sub-item lacks the blocks: edge to the parent and stays open.
        self.add_item("010", kind="needs_plan")
        self.split(payload, "001", "010")

        _code, text, result = self.loop("--next", "--run", payload["run"])

        self.assertIn(f"Skipped 001: {backlog_loop.NOT_READY_NOTE}", text)
        self.assertEqual(result["next"], "002")

    def test_recording_the_split_twice_queues_each_id_once(self):
        payload = self.start()
        self.add_split("001", "010")
        for _attempt in range(2):
            self.loop("--mark", "--run", payload["run"], "--id", "001", "--refined", "DECOMPOSE",
                      "--sub-items", "010")

        self.assertEqual(self.read_run(payload)["queue"], ["010", "001", "002", "006", "007"])


class TestInsertRunFile(_InsertBase):
    def test_dry_run_writes_nothing(self):
        payload = self.init("--mode", "all")
        self.add_item("010")
        before = self.run_path(payload).read_bytes()

        code, text, result = self.insert(payload, "--items", "010", "--dry-run")

        self.assertEqual(code, 0, result)
        self.assertEqual(result["queued"], ["010"])
        self.assertIn("Queued 010 (refine)", text)
        self.assertEqual(self.run_path(payload).read_bytes(), before)

    def test_an_ended_run_is_refused(self):
        payload = self.init("--mode", "all")
        self.add_item("010")
        self.loop("--end", "--run", payload["run"])

        code, _text, result = self.insert(payload, "--items", "010")

        self.assertEqual(code, 1, result)
        self.assertEqual(result["error"], "run already ended")

    def test_one_history_event(self):
        payload = self.init("--mode", "all")
        self.add_item("010")
        self.add_item("011")

        self.insert(payload, "--items", "010,011")

        events = [event for event in self.read_run(payload)["history"] if event["event"] == "insert"]
        self.assertEqual(len(events), 1)
        self.assertIn("010", events[0]["detail"])

    def test_the_end_summary_lists_the_inserted_items(self):
        payload = self.init("--mode", "all")
        self.add_item("010")
        self.add_item("011")
        self.insert(payload, "--items", "010", "--source", "007")

        _code, text, _result = self.loop("--end", "--run", payload["run"])

        queued, filed = text.split("Queued during this run:", 1)[1], text.split("Filed during this run", 1)[1]
        self.assertIn("  010  (from 007)", queued)
        # Match the item's row, not the bare id: the summary's last line holds the run's
        # timestamp and temp path, whose digits can spell an id.
        filed_rows = filed.split("Queued during this run:", 1)[0]
        self.assertIn("  011  ", filed_rows)
        self.assertNotIn("  010  ", filed_rows)

    def test_the_summary_table_lists_the_rows_in_the_order_they_ran(self):
        payload = self.init("--mode", "all")
        self.add_item("010")
        self.insert(payload, "--items", "010")
        self.loop("--next", "--run", payload["run"])

        _code, text, _result = self.loop("--end", "--run", payload["run"])

        rows = [line.split("|")[1].strip() for line in text.splitlines() if line.startswith("| 0")]
        self.assertEqual(rows, ["010", *ORIGINAL_QUEUE])

    def test_init_records_plan_exit(self):
        self.assertIs(self.read_run(self.init("--mode", "all"))["plan_exit"], False)
        self.assertIs(self.read_run(self.init("--mode", "all", "--plan-exit"))["plan_exit"], True)

    def test_a_run_file_without_plan_exit_takes_an_insert_and_pops_it_first(self):
        payload = self.init("--mode", "all")
        run = self.read_run(payload)
        del run["plan_exit"]
        self.run_path(payload).write_text(json.dumps(run), encoding="utf-8")
        self.add_item("010")

        self.insert(payload, "--items", "010")
        code, _text, popped = self.loop("--next", "--run", payload["run"])

        self.assertEqual(code, 0, popped)
        self.assertEqual((popped["next"], popped["disposition"]), ("010", "refine"))
        self.assertEqual(popped["remaining"], len(ORIGINAL_QUEUE))


if __name__ == "__main__":
    unittest.main()
