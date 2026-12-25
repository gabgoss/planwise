#!/usr/bin/env python3
"""What `score_backlog.py --route` says about an item it cannot read cleanly.

A frontmatter block YAML cannot load is read at the text level, and the report
says so. An item with no frontmatter block at all has no body to read, so
`--route --id` refuses it instead of routing from empty signals.

Run with:  python -m pytest tests/test_score_backlog_unreadable_body.py -q
"""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

# Allow imports whether pytest is launched from the repo root or scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import item_frontmatter
import score_backlog

CONFIG_YAML_FIXTURE = """project:
  name: "ScoreBacklogUnreadableBodyFixture"
  backlog_dir: "Backlog"
  index_files:
    backlog: "00-Index-Backlog.md"
"""

_HEADER = (
    "| ID | Title | Priority | Status | Domain | Created | Blocks | Score | File |\n"
    "|---|---|---|---|---|---|---|---|---|\n"
)

_ROW = "| {id} | Item | Low | NOT_STARTED | DOC | 2020-01-01 |  | 0 | [{id}](BB-{id}-01-DOC-Item.md) |\n"

_BODY = "\n# Item\n\n## Problem\n\nSee `scripts/score_backlog.py` line 10.\n"

# 001 does not load as YAML. 002 has no frontmatter block. 003 is clean.
_ITEMS = {
    "001": "---\nid: 001\ntitle: Fix route: colon\nstatus: NOT_STARTED\n---\n" + _BODY,
    "002": "# BB-002-01 - A legacy item\n" + _BODY,
    "003": '---\nid: 003\ntitle: "Fix route: colon"\nstatus: NOT_STARTED\n---\n' + _BODY,
}


@unittest.skipUnless(item_frontmatter.HAS_YAML, "PyYAML is absent, so no block fails to load")
class TestRouteOnAnUnreadableItem(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="score_backlog_unreadable_body_test_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        planwise_dir = tmp / "planwise"
        backlog_dir = planwise_dir / "Backlog"
        backlog_dir.mkdir(parents=True)
        self.config_path = planwise_dir / "config.yaml"
        self.config_path.write_text(CONFIG_YAML_FIXTURE, encoding="utf-8")
        for item_id, content in _ITEMS.items():
            (backlog_dir / f"BB-{item_id}-01-DOC-Item.md").write_text(content, encoding="utf-8")
        rows = "".join(_ROW.format(id=item_id) for item_id in _ITEMS)
        (backlog_dir / "00-Index-Backlog.md").write_text(_HEADER + rows, encoding="utf-8")

    def _run(self, *extra_args: str) -> tuple[str, str, "str | int | None"]:
        saved_argv = sys.argv
        sys.argv = ["score_backlog", "--config", str(self.config_path), *extra_args]
        out, err = io.StringIO(), io.StringIO()
        code = None
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    score_backlog.main()
                except SystemExit as exc:
                    code = exc.code
        finally:
            sys.argv = saved_argv
        return out.getvalue(), err.getvalue(), code

    def test_route_id_reads_a_yaml_invalid_item_and_warns(self):
        out, _err, code = self._run("--route", "--id", "001")

        self.assertIsNone(code)
        self.assertIn("WARNING: frontmatter is not valid YAML (mapping values", out)
        self.assertIn("read at text level -- correct that line", out)
        self.assertNotIn("body unavailable", out)
        self.assertIn("scripts/score_backlog.py", out)

    def test_route_id_on_a_clean_item_prints_no_warning(self):
        out, _err, code = self._run("--route", "--id", "003")

        self.assertIsNone(code)
        self.assertNotIn("WARNING", out)

    def test_route_id_refuses_an_item_with_no_frontmatter_block(self):
        out, err, code = self._run("--route", "--id", "002")

        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn(
            "Error: item 002 body unavailable -- BB-002-01-DOC-Item.md has no readable frontmatter block", err
        )

    def test_route_id_names_a_missing_file(self):
        (self.config_path.parent / "Backlog" / "BB-002-01-DOC-Item.md").unlink()

        _out, err, code = self._run("--route", "--id", "002")

        self.assertEqual(code, 1)
        self.assertIn("BB-002-01-DOC-Item.md does not exist", err)

    def test_a_file_that_is_not_utf8_does_not_abort_the_report(self):
        (self.config_path.parent / "Backlog" / "BB-002-01-DOC-Item.md").write_bytes(b"---\nid: 002\n---\n\xe9\n")

        out, err, code = self._run("--route")
        self.assertIsNone(code)
        self.assertIn("ID 003 |", out)
        self.assertIn("Warning: item 002 body unavailable -- BB-002-01-DOC-Item.md is not valid UTF-8", err)

        _out, err, code = self._run("--route", "--id", "002")
        self.assertEqual(code, 1)
        self.assertIn("is not valid UTF-8", err)

    def test_the_score_modes_name_an_item_they_score_from_its_row_alone(self):
        for args, warned in ((["--review"], True), (["--id", "002", "--explain"], True), (["--id", "003"], False)):
            with self.subTest(args=args):
                _out, err, code = self._run(*args)
                self.assertIsNone(code)
                self.assertEqual("Warning: item 002 body unavailable" in err, warned, err)
                self.assertNotIn("Warning: item 001", err)

    def test_route_json_gives_no_route_to_an_item_with_no_body(self):
        out, _err, code = self._run("--route", "--json")

        self.assertIsNone(code)
        json_path = Path(out.rsplit("JSON: ", 1)[1].strip())
        self.addCleanup(shutil.rmtree, json_path.parent, ignore_errors=True)
        rows = {row["id"]: row for row in json.loads(json_path.read_text(encoding="utf-8"))}
        self.assertIsNone(rows["002"]["route"])
        self.assertIn(rows["003"]["route"], ("A", "B", "C"))

    def test_route_list_warns_once_for_each_such_item(self):
        out, err, code = self._run("--route")

        self.assertIsNone(code)
        # An item with no body gets no route letter.
        self.assertIn("ID 002 | ? |", out)
        self.assertNotIn("ID 001 | ? |", out)
        warnings = sorted(line for line in err.splitlines() if line.startswith("Warning: item "))
        self.assertEqual(len(warnings), 2, err)
        self.assertIn("Warning: item 001 frontmatter is not valid YAML", warnings[0])
        self.assertIn("Warning: item 002 body unavailable", warnings[1])


if __name__ == "__main__":
    unittest.main()
