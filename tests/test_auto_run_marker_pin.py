"""Cross-pin: the auto run marker and the loop run file key that the TypeScript module reads match their Python producers."""

import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOKS_DIR = HERE.parent / "plugins" / "planwise" / "hooks" / "auto-run"
NAMES_TS = HOOKS_DIR / "names.ts"
DECIDE_TS = HOOKS_DIR / "decide.ts"
SCRIPTS_DIR = HERE.parent / "plugins" / "planwise" / "scripts"

sys.path.insert(0, str(SCRIPTS_DIR))
import auto_run
import backlog_loop

CONFIG_YAML = """project:
  name: "AutoRunPinFixture"
  backlog_dir: "Backlog"
  index_files:
    backlog: "00-Index-Backlog.md"
"""

HUB = (
    "| ID | Title | Priority | Status | Domain | Created | Blocks | Score | File |\n"
    "|----|-------|----------|--------|--------|---------|--------|-------|------|\n"
    "| 001 | Short fix | High | NOT_STARTED | INFRA | 2026-10-01 |  | 0 | [01](001-INFRA-fixture-item.md) |\n"
)

ITEM = "---\nid: 001\nstatus: NOT_STARTED\n---\n\n# Item 001\n\nA small, well-bounded change to one helper.\n"


def _marker_pattern() -> "re.Pattern[str]":
    """Compile the AUTO_MARKER_RE literal from names.ts, read at call time."""
    source = NAMES_TS.read_text(encoding="utf-8")
    found = re.search(r"^export const AUTO_MARKER_RE = /(.+)/[a-z]*\s*$", source, re.MULTILINE)
    assert found is not None, "AUTO_MARKER_RE literal not found in names.ts"
    return re.compile(found.group(1))


def _loop_key_read_by_decide() -> str:
    """The loop run file key that loopReturnOf reads, taken from decide.ts."""
    source = DECIDE_TS.read_text(encoding="utf-8")
    found = re.search(r"const autoRun = run\.([A-Za-z_]+)", source)
    assert found is not None, "the auto run key lookup was not found in decide.ts"
    return found.group(1)


class AutoMarkerPinTest(unittest.TestCase):
    def test_python_marker_matches_typescript_regex(self):
        state = "C:/Users/some user/My Project/runs/run-1.json"
        line = auto_run.MARKER_FORMAT.format(run="r1", seq=4, phase="backlog", state=state)
        match = _marker_pattern().search(line)
        self.assertIsNotNone(match)
        self.assertEqual(match.groups(), ("r1", "4", "backlog", state))

    def test_every_phase_the_script_names_matches(self):
        for phase in auto_run.PHASES:
            with self.subTest(phase=phase):
                line = auto_run.MARKER_FORMAT.format(run="r1", seq=0, phase=phase, state="a.json")
                match = _marker_pattern().search(line)
                self.assertIsNotNone(match)
                self.assertEqual(match.group(3), phase)

    def test_marker_with_a_field_dropped_does_not_match(self):
        line = auto_run.MARKER_FORMAT.format(run="r1", seq=4, phase="run", state="a.json")
        dropped = line.replace(" seq=4", "")
        self.assertNotEqual(dropped, line)
        self.assertIsNone(_marker_pattern().search(dropped))

    def test_paraphrase_does_not_match(self):
        text = "Auto run finished: run=r1 seq=1 phase=run state=a.json"
        self.assertIsNone(_marker_pattern().search(text))


class LoopRunKeyPinTest(unittest.TestCase):
    def test_key_decide_reads_is_a_key_of_the_real_loop_run_file(self):
        key = _loop_key_read_by_decide()
        tmp = Path(tempfile.mkdtemp(prefix="auto_run_pin_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        planwise_dir = tmp / "planwise"
        backlog_dir = planwise_dir / "Backlog"
        backlog_dir.mkdir(parents=True)
        config = planwise_dir / "config.yaml"
        config.write_text(CONFIG_YAML, encoding="utf-8")
        (backlog_dir / "00-Index-Backlog.md").write_text(HUB, encoding="utf-8")
        (backlog_dir / "001-INFRA-fixture-item.md").write_text(ITEM, encoding="utf-8", newline="\n")

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = backlog_loop.main(["--config", str(config), "--init", "--mode", "all", "--auto-run", "auto-r1"])
        self.assertEqual(code, 0, out.getvalue())
        payload = json.loads(out.getvalue().splitlines()[-1])
        run = json.loads(Path(payload["state"]).read_text(encoding="utf-8"))
        self.assertIn(key, run)
        self.assertEqual(run[key], "auto-r1")


if __name__ == "__main__":
    unittest.main()
