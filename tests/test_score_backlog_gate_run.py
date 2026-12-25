"""Tests for the gate run of ``score_backlog.py --route --id``: the report runs
the item's gates through ``lint_item_gates`` and prints each WARNING as a
``gate_scope:`` line, with a ``gate_run:`` line that states what ran.

Each test builds a project under a temporary folder, with a ``planwise/config.yaml``
made from the shipped config template. The item file is read by the script's own
frontmatter reader.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))

import score_backlog
from config_loader import load_config
from item_frontmatter import read_item_frontmatter

_VALUES = {
    "plugin-root": PLUGIN.as_posix(), "plugin-version": "1.0.0", "project-name": "sample",
    "install-scope": "project", "planwise-root": "planwise", "plans-dir": "Plans",
    "backlog-dir": "Backlog", "lessons-dir": "LessonsLearned", "feedback-dir": "Feedback",
    "plan-tier": "standard", "context-window": "200000", "token-saver": "false",
}

EMPTY_SET = "Grep pattern='Foo' path='top' glob='{A,B}/*.cs' output_mode='count'"
NAME = "BB-012-01-BUG-Sample.md"
ITEM = (
    '---\nid: 12\ntitle: "Sample"\npriority: Medium\nstatus: NOT_STARTED\nabbrev: BUG\n'
    "created: 2026-01-02\nblocks: []\nrefined: true\n---\n\n"
    "# BB-012-01-BUG-Sample: sample\n\n## Resolution\n\n1. Edit the file.\n\n"
    f"## Verification\n\n```\n{EMPTY_SET}   # expect: 0\n```\n"
)
_HEADER = (
    "# Backlog\n\n| ID | Feature | Priority | Status | Abbrev | Created | Blocks | Files | Items |\n"
    "|----|---------|----------|--------|--------|---------|--------|-------|-------|\n"
)
_ROW = f"| 012 | Sample | Medium | NOT_STARTED | BUG | 2026-01-02 |  | 0 | [012]({NAME}) |\n"


class _Project(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        text = (PLUGIN / "config.yaml.template").read_text(encoding="utf-8")
        for name, value in _VALUES.items():
            text = text.replace(f"{{{name}}}", value)
        self.config_path = self.write("planwise/config.yaml", text)
        for name in ("A", "B"):
            self.write(f"top/parent/{name}/{name}.cs", "class Foo {}\n")
        self.item_path = self.write(f"planwise/Backlog/{NAME}", ITEM)
        self.write("planwise/Backlog/00-Index-Backlog.md", _HEADER + _ROW)
        self.config = load_config(config_path=self.config_path)

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path


class TestGateRunSignals(_Project):
    def signals(self, **options):
        item = {"id": "012", "feature": "Sample", "priority": "Medium", "status": "NOT_STARTED",
                "file_count": 0, "abbrev": "BUG"}
        frontmatter = read_item_frontmatter(self.item_path)
        return score_backlog.compute_route_signals(item, frontmatter, config=self.config, **options)

    def detail(self, signals):
        return score_backlog.format_route_detail(signals, 10).split("\n")

    def test_the_run_reports_the_empty_file_set(self):
        signals = self.signals(run_gates=True, open_blockers=[])
        messages = [finding["message"] for finding in signals["gate_scope"]]
        self.assertTrue(any("admit no file" in message for message in messages), messages)
        self.assertEqual({finding["severity"] for finding in signals["gate_scope"]}, {"WARNING"})
        line = ITEM.split("\n").index(f"{EMPTY_SET}   # expect: 0") + 1
        self.assertEqual({finding["line"] for finding in signals["gate_scope"]}, {line})

    def test_the_detail_prints_the_finding_and_the_coverage(self):
        lines = self.detail(self.signals(run_gates=True, open_blockers=[]))
        self.assertTrue(any(line.startswith("  gate_scope:        WARNING ") for line in lines), lines)
        [run] = [line for line in lines if line.startswith("  gate_run:")]
        self.assertEqual(
            run[:21] + "|" + run[21:],
            "  gate_run:          |checked 1 of 1 runnable gates (1 in all); 0 refused; 0 placeholders",
        )

    def test_an_item_with_an_open_blocker_runs_no_gate(self):
        signals = self.signals(run_gates=True, open_blockers=["007"])
        self.assertEqual(signals["gate_run"], "not run (open blockers)")
        self.assertEqual(signals["gate_scope"], [])
        self.assertIn("  gate_run:          not run (open blockers)", self.detail(signals))

    def test_the_default_call_computes_no_gate_run(self):
        signals = self.signals()
        self.assertIsNone(signals["gate_run"])
        self.assertEqual(signals["gate_scope"], [])
        self.assertIn("  gate_run:          not run", self.detail(signals))

    def test_a_gate_run_that_fails_is_not_read_as_clean(self):
        original = score_backlog.gate_run_findings

        def broken(*_args):
            raise RuntimeError("boom")

        score_backlog.gate_run_findings = broken
        self.addCleanup(setattr, score_backlog, "gate_run_findings", original)
        signals = self.signals(run_gates=True, open_blockers=[])
        self.assertEqual(signals["gate_run"], "not run (the gate run failed: RuntimeError: boom)")


class TestGateRunCommandLine(_Project):
    def run_score(self, *extra):
        saved = sys.argv
        sys.argv = ["score_backlog", "--config", str(self.config_path), *extra]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                score_backlog.main()
        finally:
            sys.argv = saved
        return out.getvalue()

    def payload(self, out):
        written = Path(out.split("JSON: ", 1)[1].strip().split("\n")[0])
        self.addCleanup(written.unlink, missing_ok=True)
        return json.loads(written.read_text(encoding="utf-8"))

    def test_route_of_one_item_runs_its_gates(self):
        out = self.run_score("--route", "--id", "12", "--json")
        self.assertIn("  gate_run:          checked 1 of 1 runnable gates", out)
        self.assertIn("admit no file", out)
        self.assertEqual(self.payload(out)["gate_run"]["ran"], 1)

    def test_the_listing_of_all_items_computes_no_gate_run(self):
        out = self.run_score("--route", "--json")
        [row] = self.payload(out)
        self.assertIsNone(row["gate_run"])
        self.assertEqual(row["gate_scope"], [])


if __name__ == "__main__":
    unittest.main()
