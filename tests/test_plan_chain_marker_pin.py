"""Cross-pin: the plan chain marker, the resume text and the state keys the TypeScript module reads match plan_chain.py."""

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
HOOKS_DIR = HERE.parent / "plugins" / "planwise" / "hooks" / "plan-chain"
NAMES_TS = HOOKS_DIR / "names.ts"
REENTRY_TS = HOOKS_DIR / "reentry.ts"
SCRIPTS_DIR = HERE.parent / "plugins" / "planwise" / "scripts"

sys.path.insert(0, str(SCRIPTS_DIR))
import plan_chain

CONFIG_YAML = """project:
  name: "PlanChainPinFixture"
"""

STATE = "C:/Users/some user/My Project/planwise/Plans/Plan-Chains/20261212-131105.json"


def _marker_pattern() -> "re.Pattern[str]":
    """Compile the CHAIN_MARKER_RE literal from names.ts, read at call time."""
    source = NAMES_TS.read_text(encoding="utf-8")
    found = re.search(r"^export const CHAIN_MARKER_RE = /(.+)/[a-z]*\s*$", source, re.MULTILINE)
    assert found is not None, "CHAIN_MARKER_RE literal not found in names.ts"
    return re.compile(found.group(1))


def _key_values(name: str) -> list[str]:
    """The quoted values of one key literal in names.ts, read by the constant's name."""
    source = NAMES_TS.read_text(encoding="utf-8")
    found = re.search(rf"^export const {name} = \{{(.*)\}} as const\s*$", source, re.MULTILINE)
    assert found is not None, f"{name} literal not found in names.ts"
    return re.findall(r":\s*'([^']*)'", found.group(1))


def _init_state() -> dict:
    """The state file `plan_chain.py --init` writes in a temp folder."""
    tmp = Path(tempfile.mkdtemp(prefix="plan_chain_pin_"))
    try:
        planwise_dir = tmp / "planwise"
        planwise_dir.mkdir()
        config = planwise_dir / "config.yaml"
        config.write_text(CONFIG_YAML, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = plan_chain.main(["--config", str(config), "--init", "--input", "prompt", "--mode", "unattended"])
        assert code == 0, out.getvalue()
        payload = json.loads(out.getvalue().splitlines()[-1])
        return json.loads(Path(payload["state"]).read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class ChainMarkerPinTest(unittest.TestCase):
    def test_every_stage_the_script_names_matches_with_each_field(self):
        for stage in plan_chain.STAGES:
            with self.subTest(stage=stage):
                line = plan_chain.MARKER_FORMAT.format(run="20261212-131105", seq=4, stage=stage, state=STATE)
                match = _marker_pattern().search(line)
                self.assertIsNotNone(match)
                self.assertEqual(match.groups(), ("20261212-131105", "4", stage, STATE))

    def test_marker_with_a_field_dropped_does_not_match(self):
        line = plan_chain.MARKER_FORMAT.format(run="c1", seq=4, stage="author", state="a.json")
        for field in (" seq=4", " stage=author", " state=a.json"):
            with self.subTest(field=field):
                dropped = line.replace(field, "")
                self.assertNotEqual(dropped, line)
                self.assertIsNone(_marker_pattern().search(dropped))

    def test_paraphrase_does_not_match(self):
        text = "Plan chain finished: run=c1 seq=1 stage=author state=a.json"
        self.assertIsNone(_marker_pattern().search(text))

    def test_resume_text_holds_the_script_resume_command(self):
        self.assertIn(plan_chain.RESUME_COMMAND, REENTRY_TS.read_text(encoding="utf-8"))


class ChainStateKeyPinTest(unittest.TestCase):
    def test_each_literal_holds_at_least_one_value(self):
        for name in ("CHAIN_STATE_KEYS", "CHAIN_GATE_KEYS"):
            with self.subTest(name=name):
                self.assertGreater(len(_key_values(name)), 0)

    def test_state_and_gate_keys_are_keys_of_a_real_state_file(self):
        state = _init_state()
        for key in _key_values("CHAIN_STATE_KEYS"):
            with self.subTest(key=key):
                self.assertIn(key, state)
        self.assertIsInstance(state["gate"], dict)
        for key in _key_values("CHAIN_GATE_KEYS"):
            with self.subTest(gate_key=key):
                self.assertIn(key, state["gate"])


if __name__ == "__main__":
    unittest.main()
