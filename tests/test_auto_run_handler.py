"""Text-pin tests for the auto-run text of the handlers, the status-block contract and the agents.

`handlers/run.md` holds eleven one-line hooks that name `handlers/run-Part-2-AutoRun.md`.
Every hook must carry its flag condition, so a normal run never reads the Part. These
tests pin the eleven hooks, the Part's site table and outcomes, the three auto-run rules of
the backlog loop Part, the `CANDIDATE:` bullet contract and the provenance rule, so a
later edit cannot silently drop one.

The plugin root comes from one module-level constant. The environment variable
PLANWISE_AUTO_RUN_HANDLER_ROOT overrides it, which lets a proof run point the tests at a
scratch copy. A missing root fails the tests and never skips them.

Run with:  python -m pytest tests/test_auto_run_handler.py -q
"""

import os
import re
import unittest
from pathlib import Path

PLUGIN = Path(
    os.environ.get("PLANWISE_AUTO_RUN_HANDLER_ROOT")
    or Path(__file__).resolve().parent.parent / "plugins" / "planwise"
)
RUN_HANDLER = PLUGIN / "handlers" / "run.md"
AUTO_RUN_PART = PLUGIN / "handlers" / "run-Part-2-AutoRun.md"
LOOP_PART = PLUGIN / "handlers" / "backlog-Part-2-LoopMode.md"
STATUS_BLOCK_REFERENCE = (
    PLUGIN / "references" / "agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md"
)
TASK_RUNNER = PLUGIN / "agents" / "task-runner.md"
BACKLOG_AUTHOR = PLUGIN / "agents" / "backlog-author.md"
CREATION_PROCESS = PLUGIN / "references" / "backlog-creation-process.md"
AUTO_RUN_SCRIPT = PLUGIN / "scripts" / "auto_run.py"
AUTO_RUN_REFERENCE = PLUGIN / "references" / "auto-run.md"
SKILL = PLUGIN / "skills" / "planwise" / "SKILL.md"

PART_FILE_NAME = "run-Part-2-AutoRun.md"

# The eleven hook sites of handlers/run.md, in document order:
# (name the Part's site table holds, heading pattern that opens the site in run.md).
# The tables are copied here once and never read from a design file at test time.
HOOK_SITES = (
    ("Step 0.1 Parse Arguments", r"^### Step 0\.1: Parse Arguments"),
    ("Step 1.1g Live-Orchestrator Check", r"^### Step 1\.1g: LIVE-ORCHESTRATOR CHECK"),
    ("Step 1.3 ACT", r"^### Step 1\.3: ACT"),
    ("Step 3.2a Handle Permission Denial", r"^### Step 3\.2a: Handle Permission Denial"),
    ("Step 3.3 Post-Task Update", r"^### Step 3\.3: Post-Task Update"),
    ("Step 3.4 Handle Task Failure", r"^### Step 3\.4: Handle Task Failure"),
    ("Step 3.5 Session-Length Checkpoint", r"^### Step 3\.5: Session-Length Checkpoint"),
    ("Step 4.2.1 Release Review", r"^### Step 4\.2\.1: Release Review"),
    (
        "The filing step, after Step 4.2 and before Step 4.3",
        r"^### Step 4\.2a: Candidate Filing \(auto run only\)",
    ),
    ("Step 4.5 Git Commit, the include list", r"^### Step 4\.5: Git Commit"),
    ("Step 4.6 Output Completion", r"^### Step 4\.6: Output Completion"),
)

OUTCOMES = ("COMPLETE", "INCOMPLETE", "CHECKPOINT")
STOP_REASONS = ("critical-question", "push-refused", "other")

# The eight subcommands of auto_run.py. The Part names all eight.
SUBCOMMANDS = (
    "--init",
    "--enter",
    "--admit",
    "--boundary",
    "--loop-candidate",
    "--stop",
    "--status",
    "--land",
)

FLAG_CONDITIONS = ("--auto-run", "--auto-resume", "auto run")

PROVENANCE_LINE = "source: {label} — {source document} {task id}"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _lines(path: Path) -> list:
    return _read(path).splitlines()


def _sentences(text: str):
    for line in text.splitlines():
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if sentence.strip():
                yield sentence


def _has_auto_run_sentence(text: str, *required: str) -> bool:
    for sentence in _sentences(text):
        if "in an auto run" not in sentence.lower():
            continue
        if all(word in sentence for word in required):
            return True
    return False


def _hook_line_indexes(lines: list) -> list:
    return [i for i, line in enumerate(lines) if PART_FILE_NAME in line]


class PluginRootTests(unittest.TestCase):
    def test_plugin_root_exists(self):
        self.assertTrue(PLUGIN.is_dir(), f"plugin root {PLUGIN} is not a directory")


class RunHandlerHookTests(unittest.TestCase):
    def test_every_hook_line_carries_its_flag_condition(self):
        lines = _lines(RUN_HANDLER)
        hooks = _hook_line_indexes(lines)
        self.assertEqual(len(hooks), 11, "run.md must name the Part on exactly 11 lines")
        for index in hooks:
            with self.subTest(line_text=lines[index][:80]):
                window = lines[index].lower() + " " + (lines[index - 1].lower() if index else "")
                self.assertTrue(
                    any(cond in window for cond in FLAG_CONDITIONS),
                    f"hook names the Part without its flag condition: {lines[index]!r}",
                )

    def test_each_site_holds_exactly_one_hook(self):
        lines = _lines(RUN_HANDLER)
        hooks = _hook_line_indexes(lines)
        anchors = []
        for name, pattern in HOOK_SITES:
            matches = [i for i, line in enumerate(lines) if re.match(pattern, line)]
            self.assertEqual(len(matches), 1, f"site {name!r}: heading pattern {pattern!r} matched {len(matches)} lines")
            anchors.append(matches[0])
        self.assertEqual(anchors, sorted(anchors), "the sites are out of document order")
        for position, (name, _) in enumerate(HOOK_SITES):
            with self.subTest(site=name):
                low = anchors[position]
                high = anchors[position + 1] if position + 1 < len(anchors) else len(lines)
                inside = [h for h in hooks if low <= h < high]
                self.assertEqual(len(inside), 1, f"site {name!r} holds {len(inside)} hook lines")


class AutoRunPartTests(unittest.TestCase):
    def test_part_holds_every_site_row(self):
        lines = _lines(AUTO_RUN_PART)
        for name, _ in HOOK_SITES:
            with self.subTest(site=name):
                self.assertTrue(
                    any(line.startswith("| " + name + " |") for line in lines),
                    f"site row {name!r} is missing from the Part",
                )

    def test_part_holds_the_three_outcomes(self):
        text = _read(AUTO_RUN_PART)
        for outcome in OUTCOMES:
            with self.subTest(outcome=outcome):
                self.assertIn(f"- **{outcome}.**", text)

    def test_part_holds_the_three_stop_reasons(self):
        text = _read(AUTO_RUN_PART)
        for reason in STOP_REASONS:
            with self.subTest(reason=reason):
                self.assertIn(f"--reason {reason}", text)

    def test_part_never_tells_the_handler_to_write_the_state_file(self):
        text = _read(AUTO_RUN_PART)
        self.assertIn("The handler never edits, creates or deletes the state file.", text)
        write_verb = re.compile(
            r"\b(edit|write|rewrite|create|delete|modify|update|patch)\b.{0,60}\b(state file|Plan-Runs)",
            re.IGNORECASE,
        )
        allowed = re.compile(r"\b(never|only writer|only through)\b", re.IGNORECASE)
        for sentence in _sentences(text):
            with self.subTest(sentence=sentence[:80]):
                if write_verb.search(sentence):
                    self.assertRegex(sentence, allowed, f"instruction to change the state file: {sentence!r}")

    def test_every_subcommand_the_part_names_is_a_parser_subcommand(self):
        script = _read(AUTO_RUN_SCRIPT)
        parser_flags = set(re.findall(r'add_argument\(\s*"(--[a-z-]+)"\s*,\s*action="store_true"', script))
        for sub in SUBCOMMANDS:
            with self.subTest(parser_subcommand=sub):
                self.assertIn(sub, parser_flags, f"{sub} is not a subcommand of the parser")
        text = _read(AUTO_RUN_PART)
        named = set(re.findall(r"(?m)^\| `(--[a-z-]+)` \|", text))
        named |= set(re.findall(r"auto_run\.py (--[a-z-]+)", text))
        if "`--loop-candidate`" in text:
            named.add("--loop-candidate")
        self.assertEqual(named, set(SUBCOMMANDS))


def _section(text: str, heading: str) -> str:
    """The body of one `## ` heading of a markdown file, up to the next `## ` heading."""
    match = re.search(rf"(?ms)^## {re.escape(heading)}\r?$(.*?)(?=^## |\Z)", text)
    if match is None:
        raise AssertionError(f"heading {heading!r} is missing")
    return match.group(1)


class AutoRunPartFlowTests(unittest.TestCase):
    """Pins for the order of the closeout: filing, the boundary call and the per-attempt candidates file."""

    def test_boundary_passes_the_factsheet_only_when_filing_wrote_it(self):
        body = _section(_read(AUTO_RUN_PART), "Boundary")
        call = [line for line in body.splitlines() if "auto_run.py --boundary" in line]
        self.assertEqual(len(call), 1, call)
        self.assertNotIn("--factsheet", call[0], "the boundary call always passes --factsheet")
        self.assertTrue(
            any("--factsheet" in line and "only when" in line for line in body.splitlines()),
            "the boundary heading does not make --factsheet conditional",
        )

    def test_a_phase_4_failure_after_filing_stops_and_adds_no_candidate(self):
        text = _read(AUTO_RUN_PART)
        row = [line for line in text.splitlines() if line.startswith("| Step 4.3 closeout refusal")]
        self.assertEqual(len(row), 1, row)
        self.assertIn("--stop --reason other", row[0])
        self.assertNotIn("Candidate", row[0])
        capture = _section(text, "Capture")
        first = next(line for line in capture.splitlines() if line.startswith("1. "))
        self.assertIn("before Step 4.2a", first)
        self.assertNotIn("after one retry", first)
        incomplete = next(line for line in _section(text, "Outcomes").splitlines() if "**INCOMPLETE.**" in line)
        self.assertNotIn("closeout refused", incomplete)

    def test_entry_runs_phase_0_from_step_0_2(self):
        body = _section(_read(AUTO_RUN_PART), "Entry")
        step = next(line for line in body.splitlines() if line.startswith("2. "))
        self.assertIn("from Step 0.2", step)
        self.assertNotIn("Run Phase 0 and Phase 1", step)

    def test_the_candidates_file_name_carries_the_attempt_number(self):
        for path in (AUTO_RUN_PART, AUTO_RUN_REFERENCE):
            with self.subTest(file=path.name):
                text = _read(path)
                self.assertIn("Outputs/{Abbrev}-S{XX}-{YY}-Candidates-{n}.md", text)
                self.assertNotIn("Candidates.md", text)
        run_text = _read(RUN_HANDLER)
        self.assertNotIn("session candidates file", run_text)
        self.assertEqual(run_text.count("`Candidates-{n}.md`"), 2)

    def test_entry_exit_0_branch_names_phase_run(self):
        body = _section(_read(AUTO_RUN_PART), "Entry")
        step = next(line for line in body.splitlines() if line.startswith("2. "))
        self.assertTrue(step.startswith("2. **Exit 0 with phase `run`.**"), step)

    def test_entry_states_when_a_new_attempt_starts(self):
        for path, heading in ((AUTO_RUN_PART, "Entry"), (AUTO_RUN_REFERENCE, "Script Interface")):
            with self.subTest(file=path.name):
                body = _section(_read(path), heading)
                self.assertIn("A re-entry after a stop keeps the attempt", body)

    def test_capture_names_the_push_refusal_as_the_exception(self):
        capture = _section(_read(AUTO_RUN_PART), "Capture")
        first = next(line for line in capture.splitlines() if line.startswith("1. "))
        self.assertIn("--stop --reason push-refused", first)

    def test_subcommand_table_has_no_semicolon(self):
        rows = [line for line in _lines(AUTO_RUN_PART) if re.match(r"^\| `--[a-z-]+` \|", line)]
        self.assertEqual(len(rows), 7)
        for row in rows:
            with self.subTest(row=row[:20]):
                self.assertNotIn(";", row)

    def test_skill_help_names_the_resume_flag(self):
        run_line = next(line for line in _lines(SKILL) if line.startswith("  run ["))
        self.assertIn("[--auto-resume <run-id>]", run_line)


LOOP_CANDIDATE_FLAGS = ("--run", "--label", "--class", "--claim", "--source")


class AutoRunPartTransitionTests(unittest.TestCase):
    """Pins for the Part's side of the stop, resume and filing transitions."""

    def test_entry_resumes_without_a_boundary_note_after_a_plain_stop(self):
        body = _section(_read(AUTO_RUN_PART), "Entry")
        self.assertIn("no `## Session Boundary Note`", body,
                      "Entry sends every resume to a Session Boundary Note that no plain stop writes")

    def test_filing_skips_when_enter_reports_filing_done(self):
        body = _section(_read(AUTO_RUN_PART), "Filing")
        self.assertIn("`Filing: done`", body, "a resume after filing runs the filing step again")

    def test_entry_exit_1_without_a_marker_is_an_error_not_a_stop(self):
        body = _section(_read(AUTO_RUN_PART), "Entry")
        step = next(line for line in body.splitlines() if line.startswith("4. "))
        self.assertIn("error", step, "Entry reads every exit 1 of --enter as a stop")
        self.assertNotIn("resume command", step,
                         "Entry prints a resume command for an --enter error that recorded no stop")

    def test_capture_names_the_loop_candidate_flags(self):
        body = _section(_read(AUTO_RUN_PART), "Capture")
        for flag in LOOP_CANDIDATE_FLAGS:
            with self.subTest(flag=flag):
                self.assertIn(f"`{flag}", body, f"the Capture heading does not name the --loop-candidate flag {flag}")


class LoopPartTests(unittest.TestCase):
    def test_arming_rule_in_an_auto_run(self):
        self.assertTrue(
            _has_auto_run_sentence(_read(LOOP_PART), "starts the first iteration", "armed"),
            "the arming rule for an auto run is missing from the loop Part",
        )

    def test_halt_default_in_an_auto_run(self):
        self.assertTrue(
            _has_auto_run_sentence(_read(LOOP_PART), "Skip", "halted-mid-item"),
            "the HALT default for an auto run is missing from the loop Part",
        )

    def test_loop_candidate_call_in_an_auto_run(self):
        self.assertTrue(
            _has_auto_run_sentence(_read(LOOP_PART), "auto_run.py --loop-candidate"),
            "the --loop-candidate call for an auto run is missing from the loop Part",
        )


class CandidateContractTests(unittest.TestCase):
    def test_status_block_reference_names_the_candidate_field(self):
        self.assertTrue(
            _has_auto_run_sentence(_read(STATUS_BLOCK_REFERENCE), "`CANDIDATE:`", "`KEY_FINDINGS`"),
            "the status-block reference does not name the CANDIDATE: bullet",
        )

    def test_task_runner_candidate_rule_sits_at_each_flag_rule_site(self):
        lines = _lines(TASK_RUNNER)
        # A site that states the FLAG: bullet rule also names KEY_FINDINGS and says the runner
        # never assigns a flag id. Lines that apply the rule to one case do not.
        rule_sites = [
            line for line in lines
            if "FLAG:" in line and "KEY_FINDINGS" in line and "never assigns a flag id" in line
        ]
        self.assertEqual(len(rule_sites), 2, "expected two paragraphs that state the FLAG: bullet rule")
        for site in rule_sites:
            with self.subTest(site=site[:60]):
                self.assertIn("`CANDIDATE:` bullet in `KEY_FINDINGS` that names that file", site)
        total = sum(line.count("CANDIDATE:") for line in lines)
        self.assertEqual(total, len(rule_sites), "CANDIDATE: appears outside the FLAG: rule sites")


class ProvenanceRuleTests(unittest.TestCase):
    def test_author_body_holds_the_provenance_rule(self):
        text = _read(BACKLOG_AUTHOR)
        self.assertIn(PROVENANCE_LINE, text)
        self.assertGreaterEqual(text.count("source session"), 2)
        self.assertIn("## Related", text)

    def test_author_spawn_prompt_holds_the_provenance_rule(self):
        text = _read(CREATION_PROCESS)
        self.assertIn(PROVENANCE_LINE, text)
        self.assertIn("source session", text)


if __name__ == "__main__":
    unittest.main()
