"""The way out of `gate-not-in-ledger` when the plan no longer holds the work of the lost gate.

A person asks the question again with `plan_decisions.py park --lost-gate` and answers it. The open gate holds
the whole plan, so the flag alone releases nothing, and the ledger records the question, the blocks and the answer.
The same calls serve an auto run and a plan chain.
"""

import json
import shutil
import unittest
from unittest import mock

import test_auto_run as runs
import test_plan_chain as chains

LOST = "gate-not-in-ledger"
QUESTION = "Buy the paid tier?"


class LostGateOfARun(runs._PantryBase):
    def begin(self) -> None:
        self.p = self.pantry(self.new_project())
        self.run_id = self.start_pantry(self.p)

    def lose(self, *blocks: str, where: str | None = None) -> dict:
        """Record a gate in the state, lose the ledger, and drop the second session from the plan. Returns the entry."""
        self.begin()
        p = self.p
        self.park(p, *blocks, where=where)
        self.assertEqual(p.auto("--stop", "--run", self.run_id, "--reason", "other")[0], 0)
        (entry,) = p.state(self.run_id)["gates"]
        self.ledger(p).unlink()
        shutil.rmtree(self.pantry_file(p, f"{runs.P2}-Orchestration.md").parent)
        master = self.pantry_file(p, "PNT-Master-Plan.md")
        rows = master.read_text(encoding="utf-8").splitlines(keepends=True)
        master.write_text("".join(row for row in rows if "Session-02" not in row and runs.P2 not in row), encoding="utf-8")
        self.assume(p)  # the lost gate gets another id in the new ledger
        return entry

    def ask(self, entry: dict, *flags: str) -> tuple[int, list[str], dict]:
        record = {"question": entry["question"], "gate_class": "money", "blocks": entry["blocks"]}
        if entry["where"]:
            record["source"] = {"where": entry["where"]}
        path = self.p.inputs / "again.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return runs._run_main(runs.plan_decisions, ["--config", str(self.p.config_path), "park", "--plan", "Pantry",
                                                    "--record-file", str(path), *flags])

    def refusal(self, call: str) -> dict:
        before = self.p.state_path(self.run_id).read_bytes()
        code, _lines, payload = self.p.auto(call, "--run", self.run_id)
        self.assertEqual((code, payload.get("refusal")), (1, LOST), payload)
        self.assertEqual(self.p.state_path(self.run_id).read_bytes(), before)
        return payload

    def test_from_the_refusal_to_a_live_marker(self):
        for blocks, where in (((runs.P2,), None), ((runs.P1, runs.P2), None), (("session end",), runs.P2)):
            with self.subTest(blocks=blocks):
                entry = self.lose(*blocks, where=where)
                p, run = self.p, self.run_id
                for call in ("--enter", "--resume"):
                    self.assertIn("--lost-gate", self.refusal(call)["error"])
                code, _lines, payload = self.ask(entry)
                self.assertEqual(code, 1, payload)
                self.assertIn("does not hold", payload["error"])
                self.assertIn("keeps its blocks and adds --lost-gate", payload["error"])
                code, lines, payload = self.ask(entry, "--lost-gate")
                self.assertEqual(code, 0, payload)
                gate = payload["id"]
                self.assertNotEqual(gate, entry["id"])
                self.assertIn("the plan Pantry no longer holds", lines[0])
                self.answer(p, gate, text="The plan dropped this work.")
                code, lines, payload = p.auto("--resume", "--run", run)
                self.assertEqual(code, 0, payload)
                self.assert_marker(lines, payload, "run")
                lines, payload = self.enter(p, run)
                self.assertEqual((payload["session"], [row["id"] for row in payload["answers"]]), (runs.P1, [gate]))
                self.assertEqual(p.state(run)["gates"], [{**entry, "id": gate}])
                record = self.records(p)[-1]
                self.assertEqual((record["question"], record["blocks"], record["answer"]["text"]),
                                 (entry["question"], list(blocks), "The plan dropped this work."))
                self.apply(p, gate)
                self.enter(p, run)
                self.assertNotIn("gates", p.state(run))

    def test_the_flag_alone_releases_nothing(self):
        entry = self.lose(runs.P2)
        p, run = self.p, self.run_id
        gate = self.ask(entry, "--lost-gate")[2]["id"]
        self.assertEqual(self.records(p)[-1]["dependents"], ["PNT-S01-01-01", "PNT-S01-01-02", "PNT-S01-01-END"])
        self.assertEqual(self.close_first(), "parked-gates")
        code, _lines, payload = p.auto("--resume", "--run", run)
        self.assertEqual((code, payload.get("refusal"), payload.get("gates")), (1, "parked-gates", [gate]), payload)

    def close_first(self) -> str:
        """Take the run through a PARKED close, as a turn of the run does, and return its stop."""
        self.enter(self.p, self.run_id)  # the open attempt of the first session goes on
        code, _lines, payload = self.close(self.p, self.run_id, "PARKED")
        self.assertEqual(code, 1, payload)
        return payload["stop"]

    def test_with_no_open_work_the_run_ends_with_the_gate_open(self):
        entry = self.lose(runs.P2)
        p, run = self.p, self.run_id
        p.write_config(runs.LAND_KEY_ON + runs.RECOMMEND)
        self.finish_session(p, runs.P1)
        code, lines, payload = self.ask(entry, "--lost-gate")
        self.assertEqual((code, self.records(p)[-1]["dependents"]), (0, []), payload)
        self.assertIn("so the gate holds nothing", lines[0])
        self.enter(p, run)  # the open attempt of the first session goes on, and its close ends the plan
        with mock.patch.object(runs.auto_run, "land_outcome", side_effect=AssertionError("a land ran")):
            _lines, payload = self.closed(p, run, "COMPLETE")
        self.assertEqual((payload["phase"], payload["land"], p.state(run)["stop"]["reason"]),
                         ("done", "skipped", "plan-complete-open-items"))

    def test_a_rejected_gate_is_withdrawn_after_an_enter_recorded_it(self):
        for recorded in (True, False):
            with self.subTest(recorded=recorded):
                entry = self.lose(runs.P2)
                p, run = self.p, self.run_id
                gate = self.ask(entry, "--lost-gate")[2]["id"]
                self.answer(p, gate, "--reject", text="Without it.")
                if recorded:
                    self.assertEqual(self.close_first(), "parked-gates")
                    self.assertEqual(p.state(run)["gates"], [{**entry, "id": gate}])
                self.decide(p, "withdraw", "--plan", "Pantry", "--id", gate, "--reason", "the plan dropped the work")
                if recorded:
                    self.assertEqual(self.enter(p, run)[1]["session"], runs.P1)
                else:
                    self.refusal("--enter")

    def test_a_postponed_gate_is_parked_again_with_the_block_plan(self):
        entry = self.lose(runs.P2)
        p, run = self.p, self.run_id
        gate = self.ask(entry, "--lost-gate")[2]["id"]
        self.answer(p, gate, text="Later.")
        self.enter(p, run)
        code, _lines, payload = self.ask(entry)
        self.assertEqual(code, 1, payload)
        self.assertIn("name the block `plan` instead", payload["error"])
        again = self.park(p, "plan")
        self.assertEqual(self.records(p)[-1]["dependents"], ["PNT-S01-01-01", "PNT-S01-01-02", "PNT-S01-01-END"])
        self.apply(p, gate)
        self.assertEqual(self.close_first(), "parked-gates")
        self.assertEqual([row["id"] for row in p.state(run)["gates"]], [again])

    def test_the_flag_takes_no_free_text(self):
        entry = self.lose(runs.P2)
        code, _lines, payload = self.ask({**entry, "blocks": ["the second session"]}, "--lost-gate")
        self.assertEqual(code, 1, payload)
        self.assertIn("is no task id, no session id", payload["error"])
        self.assertEqual(len(self.records(self.p)), 1)


class LostGateOfAChain(chains._GateBase):
    def lose(self) -> None:
        self.ledger_path().unlink()
        shutil.rmtree(next(self.plan_dir.rglob("DEM-S01-02-Orchestration.md")).parent)
        self.write_master("READY_TO_EXECUTE", (chains.NOT_STARTED, chains.NOT_STARTED))
        rows = self.master_path.read_text(encoding="utf-8").splitlines(keepends=True)
        self.master_path.write_text("".join(row for row in rows if "Session-02" not in row), encoding="utf-8")

    def ask(self) -> str:
        source = self.tmp / "again.json"
        source.write_text(json.dumps({**chains.SAMPLE_GATE, "blocks": ["DEM-S01-02"]}), encoding="utf-8")
        return self.decide("park", "--plan", "Demo", "--record-file", str(source), "--lost-gate")["id"]

    def assert_refused(self, call, refusal: str | None) -> dict:
        code, _lines, payload = call()
        self.assertEqual((code, payload.get("refusal")), (1, refusal), payload)
        return payload

    def test_a_chain_that_waits_goes_on_after_the_answer(self):
        run = self.to_author()
        gate = self.park("DEM-S01-02")
        self.assertEqual(self.stop(run, "parked-gates", "--parked", gate)[0], 0)
        self.lose()
        self.assertIn("--lost-gate", self.assert_refused(lambda: self.resume(run), LOST)["error"])
        again = self.ask()
        self.assertIn("waits for an answer", self.assert_refused(lambda: self.resume(run), None)["error"])
        self.answer(again)
        code, lines, payload = self.resume(run)
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines[-1], run, "author")

    def test_a_fix_boundary_goes_on_after_the_answer(self):
        run = self.to_review()
        gate = self.park("DEM-S01-02")
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        self.lose()
        self.assert_refused(lambda: self.boundary(run, "fix"), LOST)
        again = self.ask()
        self.assert_refused(lambda: self.boundary(run, "fix"), "gate-names-no-task")
        self.answer(again)
        code, lines, payload = self.boundary(run, "fix")
        self.assertEqual(code, 0, payload)
        self.assert_handed_off(run, lines)

    def test_a_fix_turn_keeps_the_whole_plan_held(self):
        run = self.to_review()
        gate = self.park("DEM-S01-02")
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        self.lose()
        again = self.ask()
        self.assertIn("the block `plan` when its work left the plan",
                      self.assert_refused(lambda: self.boundary(run, "fix"), "gate-names-no-task")["error"])
        held = self.park("plan")
        self.withdraw(again)
        code, _lines, payload = self.boundary(run, "fix")
        self.assertEqual((code, self.state(run)["stop"]["reason"], self.state(run)["stop"]["gates"]), (1, "parked-gates", [self.entry(held, "plan")]), payload)
        self.assertEqual(self.resume(run)[0], 1)
        self.answer(held)
        code, lines, payload = self.resume(run)
        self.assertEqual(code, 0, payload)
        self.assert_marker(lines[-1], run, "fix")

    def test_a_refused_fix_boundary_records_the_new_id_so_the_turn_can_withdraw_the_gate(self):
        run = self.to_review()
        gate = self.park("DEM-S01-02")
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        self.lose()
        self.assume()
        again = self.ask()
        self.assert_refused(lambda: self.boundary(run, "fix"), "gate-names-no-task")
        state = self.state(run)
        self.assertEqual((state["stage"], state["review"]["fix"], state["review"]["parked"]),
                         ("fix", None, [self.entry(again, "DEM-S01-02")]))
        self.assertEqual((state["seq"], state["history"][-1]["detail"]), (len(state["history"]), f"{gate} asked again as {again}"))
        held = self.park("plan")
        self.withdraw(again)
        code, _lines, payload = self.boundary(run, "fix")
        self.assertEqual((code, self.state(run)["stop"]["gates"]), (1, [self.entry(held, "plan")]), payload)

    def test_a_resume_records_the_new_id_so_the_fix_turn_can_withdraw_the_gate(self):
        run = self.to_review()
        gate = self.park("DEM-S01-02")
        self.assertEqual(self.boundary(run, "review", "--verdict", "findings", "--parked", gate)[0], 0)
        self.lose()
        self.assertEqual(self.stop(run, "other", "--detail", LOST)[0], 0)
        self.assume()  # the lost gate gets another id in the new ledger
        again = self.ask()
        self.assertNotEqual(again, gate)
        self.assertEqual(self.resume(run)[0], 0)
        self.assertEqual(self.state(run)["review"]["parked"], [self.entry(again, "DEM-S01-02")])
        held = self.park("plan")
        self.withdraw(again)
        code, _lines, payload = self.boundary(run, "fix")
        self.assertEqual((code, self.state(run)["stop"]["gates"]), (1, [self.entry(held, "plan")]), payload)


class TheReferencesNameTheWayOut(unittest.TestCase):
    def line(self, name: str, start: str) -> str:
        text = (chains.SCRIPTS.parent / "references" / name).read_text(encoding="utf-8")
        (line,) = [line for line in text.splitlines() if line.startswith(start)]
        return line

    def test_the_flag_the_answer_and_the_ban(self):
        for name, start, parts in (
                ("auto-run.md", "- **A plan that changed.**",
                 ("`--lost-gate`", "/planwise run --answer <plan name>", "holds the whole plan", "no open work is left, it holds nothing", "No turn of an unattended run or chain",
                  "first let one `--enter` record the new id", "the block `plan` in place of its blocks")),
                ("plan-chain.md", "- **The refusal `gate-not-in-ledger`.**", ("`--lost-gate`", '"A Lost Ledger"'))):
            for part in parts:
                with self.subTest(file=name, part=part):
                    self.assertIn(part, self.line(name, start))


if __name__ == "__main__":
    unittest.main()
