"""Text-pin tests for the auto-run text of the handlers, the status-block contract and the agents.

`handlers/run.md` holds fourteen one-line hooks that name `handlers/run-Part-2-AutoRun.md`.
Every hook must carry its flag condition, so a normal run never reads the Part. These
tests pin the fourteen hooks, the Part's site table and outcomes, the hold on a commit of
session work, the three auto-run rules of the backlog loop Part, the `CANDIDATE:` bullet
contract and the provenance rule, so a later edit cannot silently drop one.

The plugin root comes from one module-level constant. The environment variable
PLANWISE_AUTO_RUN_HANDLER_ROOT overrides it, which lets a proof run point the tests at a
scratch copy. A missing root fails the tests and never skips them.

Run with:  python -m pytest tests/test_auto_run_handler.py -q
"""

import os
import re
import subprocess
import sys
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
DECISIONS_SCRIPT = PLUGIN / "scripts" / "plan_decisions.py"
AUTO_RUN_REFERENCE = PLUGIN / "references" / "auto-run.md"
SKILL = PLUGIN / "skills" / "planwise" / "SKILL.md"
RECOVERY_TEMPLATE = PLUGIN / "templates" / "recovery.md"
CONFIRM_REFERENCE = PLUGIN / "references" / "read-confirm-act-protocol.md"
CLAIM_EXPIRY_REFERENCE = PLUGIN / "references" / "dispatch-preflight-claim-expiry.md"
EXECUTION_PROTOCOL = PLUGIN / "references" / "session-execution-protocol.md"
PLANNING_PROTOCOL = PLUGIN / "references" / "session-planning-protocol.md"
RELEASE_REVIEW = PLUGIN / "references" / "release-review.md"
MODE_POLICY = PLUGIN / "references" / "auto-mode-policy.md"

PART_FILE_NAME = "run-Part-2-AutoRun.md"

# The fourteen hook sites of handlers/run.md, in document order:
# (name the Part's site table holds, heading pattern that opens the site in run.md).
# The tables are copied here once and never read from a design file at test time.
HOOK_SITES = (
    ("Step 0.1 Parse Arguments", r"^### Step 0\.1: Parse Arguments"),
    ("Step 1.1g Live-Orchestrator Check", r"^### Step 1\.1g: LIVE-ORCHESTRATOR CHECK"),
    ("Step 1.2a Structural Finding", r"^#### Step 1\.2a: Structural Finding"),
    ("Step 1.3 ACT", r"^### Step 1\.3: ACT"),
    ("Step 3.1 Pre-Task Setup", r"^### Step 3\.1: Pre-Task Setup"),
    ("Step 3.2a Handle Permission Denial", r"^### Step 3\.2a: Handle Permission Denial"),
    ("Step 3.3 Post-Task Update", r"^### Step 3\.3: Post-Task Update"),
    ("Step 3.4 Handle Task Failure", r"^### Step 3\.4: Handle Task Failure"),
    ("Step 3.5 Session-Length Checkpoint", r"^### Step 3\.5: Session-Length Checkpoint"),
    ("The session-end gate, before Step 4.0", r"^\*\*Session-end gate\.\*\*"),
    ("Step 4.2.1 Release Review", r"^### Step 4\.2\.1: Release Review"),
    (
        "The filing step, after Step 4.2 and before Step 4.3",
        r"^### Step 4\.2a: Candidate Filing \(auto run only\)",
    ),
    ("Step 4.5 Git Commit, the include list", r"^### Step 4\.5: Git Commit"),
    ("Step 4.6 Output Completion", r"^### Step 4\.6: Output Completion"),
)

OUTCOMES = ("COMPLETE", "INCOMPLETE", "PARKED", "CHECKPOINT")
STOP_REASONS = ("critical-question", "push-refused", "other")

# The nine subcommands of auto_run.py. The Part names all nine.
SUBCOMMANDS = (
    "--init",
    "--enter",
    "--resume",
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
        self.assertEqual(len(hooks), 14, "run.md must name the Part on exactly 14 lines")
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

    def test_part_holds_the_four_outcomes(self):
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
        self.assertEqual(len(rows), 8)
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


# The key-dependent sites of the Part: (start of the site cell, the whole `stop` cell).
# Each `stop` cell keeps the effect that the site had before the key existed.
_STOP_OTHER = "Stop (`--stop --reason other`)"
_CANDIDATE = "Candidate, then continue with independent tasks"
DECISION_SITES = (
    ("Step 1.2a structural finding", _STOP_OTHER),
    ("Step 3.1 item 2, a declared gate that blocks the next task", _STOP_OTHER),
    ("Step 3.1 item 4, `/code-review ultra` owed for a task", _STOP_OTHER),
    ("Phase 4 session-end gate", _STOP_OTHER),
    ("Step 4.5 Gate 2, `/code-review ultra` owed for the session's own diff", _STOP_OTHER),
    ("Step 3.2a permission denial that stops a task", _CANDIDATE),
    ("Step 3.4 task BLOCKED by a question", _CANDIDATE + ". The session closes INCOMPLETE"),
    ("Any other critical question", "Stop (`--stop --reason critical-question`)"),
)

PARKED_STEPS_RUN = "Steps 4.0, 4.1, 4.2, 4.2a, 4.5 and 4.6"
PARKED_STEPS_SKIPPED = "skips Step 4.2.1 and Step 4.3"
ASSUMED_ITEM_LINE = "`Assumed answers of item <id>: <labels>`"
CHECKOUT_HEADING = "The Checkout of a Run"


def _subcommand_row(section: str, subcommand: str) -> str:
    (row,) = [line for line in section.splitlines() if line.startswith(f"| `{subcommand}` |")]
    return row


class DecisionTextTests(unittest.TestCase):
    """Pins for the text on settled questions, parked gates and the checkout of a run."""

    def assert_holds(self, text: str, names, where: str):
        for name in names:
            with self.subTest(where=where, name=name):
                self.assertTrue(name in text, f"{where} does not hold {name!r}")

    def test_decisions_key_table_holds_the_eight_sites(self):
        body = _section(_read(AUTO_RUN_PART), "Question and Stop Sites")
        table = body.split("| `recommend` | `stop` |", 1)[1].split("\n\n", 1)[0]
        rows = [[cell.strip() for cell in line.strip().strip("|").split(" | ")] for line in table.splitlines()[2:]]
        self.assertEqual([(row[0], row[-1]) for row in rows], list(DECISION_SITES))
        for row in rows:
            with self.subTest(site=row[0]):
                self.assertEqual(len(row), 3, row)
                self.assertFalse(row[1].startswith("Stop"), row[1])

    def test_decisions_are_classified_in_order(self):
        body = _section(_read(AUTO_RUN_PART), "Question and Stop Sites")
        names = ("do-the-hard-things.md", "Real User Gates", "plan_decisions.py assume", "plan_decisions.py park")
        self.assert_holds(body, names, "Question and Stop Sites")
        places = [body.find(name) for name in names]
        self.assertEqual(places, sorted(places), "the order of classification is wrong")

    def test_decisions_subcommands_exist_in_the_ledger_script(self):
        done = subprocess.run([sys.executable, "-B", str(DECISIONS_SCRIPT), "--help"],
                              capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        known = set(re.findall(r"(?m)^    ([a-z]+)\s", done.stdout))
        text = _read(AUTO_RUN_PART)
        named = set(re.findall(r"plan_decisions\.py (\w[\w-]*)", text))
        self.assertEqual(named - known, set(), "the Part names a subcommand that the script lacks")
        self.assertEqual({"assume", "park", "list", "apply", "withdraw", "runnable"} - named, set())
        calls = [span for span in re.findall(r"`(plan_decisions\.py[^`\n]*)`", text) if " --" in span]
        self.assertTrue(calls)
        for call in calls:
            with self.subTest(call=call):
                self.assertIn(" --plan ", call, "the script requires --plan")

    def test_decisions_reference_names_every_stop_literal_and_outcome(self):
        script = _read(AUTO_RUN_SCRIPT)
        literals = re.findall(r'(?m)^(?:STOP|REFUSE)_[A-Z_]+ = "([a-z-]+)"', script)
        outcomes = re.findall(r'"([A-Z]+)"', re.search(r"(?m)^OUTCOMES = \(([^)]*)\)", script).group(1))
        self.assertGreaterEqual(len(literals), 23)
        self.assertEqual(len(outcomes), 4, outcomes)
        self.assert_holds(_read(AUTO_RUN_REFERENCE), [f"`{name}`" for name in (*literals, *outcomes)], "auto-run.md")

    def test_decisions_parked_close_and_held_paths(self):
        text = _read(AUTO_RUN_PART)
        (rule,) = [line for line in _section(text, "Boundary").splitlines() if "`parked-work-can-run`" in line]
        self.assertIn("no marker line", rule)
        (parked,) = [line for line in _section(text, "Outcomes").splitlines() if line.startswith("- **PARKED.**")]
        self.assert_holds(parked, (PARKED_STEPS_RUN, PARKED_STEPS_SKIPPED), "Outcomes")
        printed = ("Held path, not committed:", "note: the held paths were not checked")
        self.assert_holds(_section(text, "Entry"), (*printed, "`held_paths`"), "Entry")
        self.assert_holds(_read(AUTO_RUN_SCRIPT), printed, "auto_run.py")

    def test_decisions_final_message_keys_and_lines(self):
        script, part, reference = _read(AUTO_RUN_SCRIPT), _read(AUTO_RUN_PART), _read(AUTO_RUN_REFERENCE)
        keys = ("parked", "assumed_decisions", "assumed_items", "ledger_error")
        stops = _section(reference, "Stop Conditions")
        self.assert_holds(stops, [f"`{key}`" for key in keys], "Stop Conditions")
        self.assertIn("`answers`", _subcommand_row(_section(reference, "Script Interface"), "--enter"))
        self.assert_holds(script, [f'"{key}"' for key in (*keys, "answers")], "auto_run.py")
        for where, body in (("Boundary", _section(part, "Boundary")), ("Stop", _section(part, "Stop")),
                            ("Stop Conditions", stops)):
            self.assert_holds(body, (ASSUMED_ITEM_LINE,), where)
        self.assertIn("Assumed answers of item", script)
        self.assert_holds(_section(part, "Without the Hooks Module"),
                          ("open-run-exists", "/planwise run --answer <plan name>"), "Without the Hooks Module")

    def test_decisions_checkout_of_a_run(self):
        reference, part = _read(AUTO_RUN_REFERENCE), _read(AUTO_RUN_PART)
        self.assertEqual(reference.splitlines().count(f"## {CHECKOUT_HEADING}"), 1)
        names = ("checkout", "Checkout: <path>", "work-in-other-checkout", "EnterWorktree", "--resume --here",
                 "scripts/plan_chain.py")
        self.assert_holds(_section(reference, CHECKOUT_HEADING), [f"`{name}`" for name in names], CHECKOUT_HEADING)
        self.assert_holds(_section(reference, "State File"), ("`checkout`", f'"{CHECKOUT_HEADING}"'), "State File")
        rows = [line for line in _section(reference, "Stop Conditions").splitlines()
                if line.startswith("|") and "`work-in-other-checkout`" in line]
        self.assertEqual(len(rows), 1, rows)
        step = next(line for line in _section(part, "Entry").splitlines() if line.startswith("4. "))
        self.assert_holds(step, ("`work-in-other-checkout`", f'`references/auto-run.md` heading "{CHECKOUT_HEADING}"'),
                          "Entry item 4")
        self.assertIn("Checkout:", _section(part, "Without the Hooks Module"))
        self.assert_holds(_read(AUTO_RUN_SCRIPT), ("work-in-other-checkout", "Checkout:", "--here"), "auto_run.py")

    def test_decisions_lost_ledger_of_a_run(self):
        refusal, heading = "`gate-not-in-ledger`", '"A Lost Ledger"'
        self.assertIn('REFUSE_LOST_GATE = "gate-not-in-ledger"', _read(AUTO_RUN_SCRIPT))
        reference, part = _read(AUTO_RUN_REFERENCE), _read(AUTO_RUN_PART)
        lost = _subsection(_section(reference, "State File"), "A Lost Ledger")
        self.assert_holds(lost, (refusal, "end the turn", "`gates`", "the same question and the same blocks",
                                 "It counts with any status when it was parked after the recorded one",
                                 "it still counts after its answer was applied", "An entry with no time",
                                 "do not apply its answer, before an `--enter` has recorded it", "asked once more"), heading)
        for name, text in (("auto-run.md", reference), ("run-Part-2-AutoRun.md", part)):
            for command in ("--enter", "--resume", "--boundary"):
                with self.subTest(file=name, command=command):
                    (row,) = [line for line in text.splitlines() if line.startswith(f"| `{command}` |")]
                    self.assertIn(refusal, row)
        step = next(line for line in _section(part, "Entry").splitlines() if line.startswith("4. "))
        (rule,) = [line for line in _section(part, "Boundary").splitlines() if line.startswith(refusal)]
        self.assert_holds(step, (refusal, heading), "Entry item 4")
        self.assert_holds(rule, (heading, "no marker line", "end the turn", "Never park a question"), "Boundary")


COMMIT_WORDS = re.compile(r"\b(commit|commits|committed|push|pushes|pushed)\b|git add", re.IGNORECASE)
HOLD_TEXTS = ("held", "Held Work Paths", "session end", "bookkeeping")
HELD_PARAGRAPH = "**Held work paths.**"
GIT_BLOCK = "```bash\ngit add -- "

# Lines that name a commit or a push and hold no text of HOLD_TEXTS: (start of the line, why the
# line orders no commit of session work). Read a new line before you add it here.
REVIEWED_PART_LINES = (
    ("- [Backlog-Phase Commit]", "an entry of the table of contents"),
    ("| `--stop` |", "names the stop reason push-refused"),
    ("| `--land` |", "names a refused push as an outcome"),
    ("- **Worktree, before the first edit.**", "says why the work stays in the worktree"),
    ("3. **Exit 4.**", "names a heading"),
    ("## Backlog-Phase Commit", "a heading"),
    ("A push refusal here stops the run", "a stop, and a ban on a path that the script did not list"),
    ("| Step 4.5 push refused |", "a stop"),
    ("| Step 4.5 Git Commit, the include list |", "a row of the hook table"),
    ("- **A structural finding.**", "bans a commit of the work of another session"),
    ("1. The orchestrator appends candidate blocks", "names a refused push as a stop"),
    ("6. Record the filed ids for Step 4.5.", "adds bookkeeping files to the include list"),
    ("7. Then run `plan_decisions.py apply` for each overturned decision", "names a commit of the fact sheet as a place"),
    ("7. When the script printed phase `done`,", "reports a commit and a push that are done"),
    ("2. **A refused push** at Step 4.5.", "a stop, and the push of a commit that Step 4.5 made under its hold"),
)
REVIEWED_PHASE_4_LINES = (
    ("> A plan and a backlog item that name the same deliverables", "names how another route shipped the work"),
    ("> Every row in the Recovery file's `Cross-Task", "puts the flags before the commit step"),
    ("### Step 4.5: Git Commit", "a heading"),
    ("> - `DEFERRED (user action required)`:", "names the state that a diff needs before the commit"),
    ("git add -- {this session's whole-owned paths}", "the git block, under the held-paths paragraph"),
    ("git diff --name-only -- {this session's paths}", "the git block, under the held-paths paragraph"),
    ('git commit -m "{type}: {description}" -- {the same paths}', "the git block, under the held-paths paragraph"),
    ("git push", "the git block, under the held-paths paragraph"),
    ("**A partly staged file.**", "says how a path of the session's list is staged"),
    ("- Stage specific files", "a rule on staging"),
    ("- `git add` by path alone", "a rule on staging"),
    ("- In an auto run, also include this attempt's candidates file", "adds bookkeeping files to the include list"),
    ("- Commit types:", "a list of message prefixes"),
    ("- Step 4.0's prior-sprint Outputs guard", "a condition before staging"),
)

# The bookkeeping paths of a session, as Step 4.5 and the Part both name them.
BOOKKEEPING_PATHS = (
    "Recovery file",
    "Summary",
    "candidates file",
    "decision ledger",
    "filed items",
    "backlog index",
    "lesson files",
    "`Scripts/LL-*/`",
    "lessons index files",
    "lessons changelog",
    "requirements copy",
)

PREVIOUS_SESSION = "the session directly before this one in plan order"
FLAG_SOURCE = "**Every immediately-upstream session's Recovery `Cross-Task Coordination Flags` table**"
DECISIONS_VALUE = "by the value of `Decisions:`"
PARK_OR_STOP = "parked or stops the run"


def _subsection(text: str, heading: str) -> str:
    """The body of one `### ` heading that starts with `heading`, up to the next `## ` or `### ` heading."""
    match = re.search(rf"(?ms)^### {re.escape(heading)}[^\n]*\n(.*?)(?=^###? |\Z)", text)
    if match is None:
        raise AssertionError(f"heading {heading!r} is missing")
    return match.group(1)


def _phase_4(text: str) -> str:
    return _section(text, "Phase 4: Post-Session Integration")


def _commit_line_problems(text: str, reviewed) -> tuple:
    """(number of lines that name a commit or a push, one message for each line or entry at fault)."""
    lines = [line.strip() for line in text.splitlines() if COMMIT_WORDS.search(line)]
    unheld = [line for line in lines if not any(hold in line for hold in HOLD_TEXTS)]
    starts = tuple(start for start, _ in reviewed)
    problems = [f"no hold and not reviewed: {line}" for line in unheld if not line.startswith(starts)]
    for start in starts:
        found = sum(line.startswith(start) for line in unheld)
        if found != 1:
            problems.append(f"the reviewed entry {start!r} matches {found} lines")
    return len(lines), problems


def _held_paragraph_stands_before_the_git_block(phase_4: str) -> bool:
    step = _subsection(phase_4, "Step 4.5:")
    return 0 <= step.find(HELD_PARAGRAPH) < step.find(GIT_BLOCK)


def _site_hook(name: str) -> str:
    """The one line of a hook site of run.md that names the Part."""
    lines = _lines(RUN_HANDLER)
    names = [site for site, _ in HOOK_SITES]
    anchors = [next(i for i, line in enumerate(lines) if re.match(pattern, line)) for _, pattern in HOOK_SITES]
    anchors.append(len(lines))
    position = names.index(name)
    (hook,) = [line for line in lines[anchors[position]:anchors[position + 1]] if PART_FILE_NAME in line]
    return hook


class HeldWorkTests(unittest.TestCase):
    """Pins for the hold on session work and for the answer to a parked gate."""

    def assert_order(self, text: str, first: str, second: str):
        self.assertIn(first, text)
        self.assertIn(second, text)
        self.assertLess(text.find(first), text.find(second), f"{first!r} stands after {second!r}")

    def test_hold_covers_every_line_that_names_a_commit_or_a_push(self):
        phase_4 = _phase_4(_read(RUN_HANDLER))
        part_count, part_problems = _commit_line_problems(_read(AUTO_RUN_PART), REVIEWED_PART_LINES)
        phase_count, phase_problems = _commit_line_problems(phase_4, REVIEWED_PHASE_4_LINES)
        self.assertGreaterEqual(part_count + phase_count, 20, "the search did not see the lines")
        self.assertEqual(part_problems + phase_problems, [])
        self.assertTrue(_held_paragraph_stands_before_the_git_block(phase_4),
                        "Step 4.5 does not hold the work paths before its git block")

    def test_hold_checks_can_fail(self):
        phase_4 = _phase_4(_read(RUN_HANDLER))
        start = phase_4.index(HELD_PARAGRAPH)
        without = phase_4[:start] + phase_4[phase_4.index(GIT_BLOCK, start):]
        self.assertFalse(_held_paragraph_stands_before_the_git_block(without))
        order = "Commit the work of the session."
        _, problems = _commit_line_problems(phase_4 + order + "\n", REVIEWED_PHASE_4_LINES)
        self.assertEqual(problems, [f"no hold and not reviewed: {order}"])

    def test_hold_flag_sources_name_the_previous_session(self):
        expiry = _subsection(_read(CLAIM_EXPIRY_REFERENCE), "13.3 ")
        rules = (
            ("the flag sources of Step 1.1a", _read(RUN_HANDLER), FLAG_SOURCE),
            ("the flag sources of the read-confirm-act reference", _read(CONFIRM_REFERENCE), FLAG_SOURCE),
            ("the commit pin rule of Step 1.1f", _read(RUN_HANDLER), "**Upstream commit pin.**"),
            ("the commit pin rule of heading 13.3", expiry, "read its Recovery `Session Commit Pin`"),
        )
        for where, text, marker in rules:
            with self.subTest(where=where):
                (line,) = [line for line in text.splitlines() if marker in line]
                self.assertIn(PREVIOUS_SESSION, line)
                self.assertIn("`None`", line)

    def test_hold_step_3_1_stores_the_answer_before_it_applies_it(self):
        step = _subsection(_read(RUN_HANDLER), "Step 3.1:")
        for name in ("`--reject`", "--text-file"):
            with self.subTest(name=name):
                self.assertIn(name, step)
        self.assert_order(step, " answer --plan ", "`apply --plan ")

    def test_hold_gate_status_is_set_before_apply(self):
        self.assert_order(_subsection(_read(RUN_HANDLER), "Step 3.1:"), "`RATIFIED`", "`apply --plan ")
        part = _read(AUTO_RUN_PART)
        answer = _subsection(part, "After an Answer")
        for status in ("`RATIFIED`", "`REJECTED`"):
            with self.subTest(status=status):
                self.assert_order(answer, status, "plan_decisions.py apply")
        self.assertIn("`REJECTED`", _section(part, "Outcomes"))

    def test_hold_hook_lines_name_both_values_of_the_setting(self):
        both = ("Step 3.1 Pre-Task Setup", "The session-end gate, before Step 4.0")
        for name in (*both, "Step 3.2a Handle Permission Denial", "Step 3.4 Handle Task Failure"):
            with self.subTest(site=name):
                hook = _site_hook(name)
                self.assertIn(DECISIONS_VALUE, hook)
                if name in both:
                    self.assertIn(PARK_OR_STOP, hook)

    def test_hold_bookkeeping_lists_name_the_same_paths(self):
        step = _subsection(_read(RUN_HANDLER), "Step 4.5:")
        held = _subsection(_read(AUTO_RUN_PART), "Held Work Paths")
        lists = {
            "Step 4.5": step[step.index(HELD_PARAGRAPH):step.index(GIT_BLOCK)],
            "the Part": held[held.index("\n1. "):held.index("\n2. ")],
        }
        for where, text in lists.items():
            for path in BOOKKEEPING_PATHS:
                with self.subTest(where=where, path=path):
                    self.assertIn(path, text)

    def test_hold_parked_close_skips_the_review_and_leaves_the_sprint_open(self):
        text = _read(RUN_HANDLER)
        self.assertIn("not when it closes PARKED", _subsection(text, "Step 4.2.1:"))
        first = next(line for line in _subsection(text, "Step 4.3:").splitlines() if line.startswith("1. "))
        self.assertIn("every other session of the sprint reads COMPLETE", first)
        self.assertNotIn("the sprint's last session", first)

    def test_hold_template_and_references_state_the_same_rules(self):
        template = _read(RECOVERY_TEMPLATE)
        self.assertIn("`GATE_PENDING: D3`", template)
        (parked,) = [line for line in template.splitlines() if "`pending, parked as D3`" in line]
        self.assertIn("`RATIFIED`", parked)
        self.assertIn("`REJECTED`", parked)
        push = next(line for line in _lines(EXECUTION_PROTOCOL) if line.startswith("> - **Push** automatically"))
        self.assertIn("bookkeeping paths", push)
        checklist = _read(PLANNING_PROTOCOL).split("> [!checklist] Post-Session Validation", 1)[1]
        self.assertIn("bookkeeping paths", checklist.split("\n>\n", 1)[0])
        rows = [line for line in _section(_read(RELEASE_REVIEW), "When the Review Runs").splitlines()
                if line.startswith("|")]
        before = next(i for i, row in enumerate(rows)
                      if row.startswith("| An auto run closes the session INCOMPLETE or CHECKPOINT |"))
        self.assertTrue(rows[before + 1].startswith("| An auto run closes the session PARKED |"), rows[before + 1])
        self.assertIn("No review and no Summary line", rows[before + 1])


class UnattendedCloseTests(unittest.TestCase):
    """Pins for the closes, answers and refusals that a run meets with no person present."""

    def assert_holds(self, text: str, names, where: str):
        for name in names:
            with self.subTest(where=where, name=name):
                self.assertTrue(name in text, f"{where} does not hold {name!r}")

    def line(self, text: str, start: str) -> str:
        found = [line for line in text.splitlines() if line.strip().startswith(start)]
        self.assertEqual(len(found), 1, f"{start!r} starts {len(found)} lines")
        return found[0]

    def outcome(self, name: str) -> str:
        return self.line(_section(_read(AUTO_RUN_PART), "Outcomes"), f"- **{name}.**")

    def include_line(self) -> str:
        return self.line(_subsection(_read(RUN_HANDLER), "Step 4.5:"), "- In an auto run, also include")

    def test_decisions_a_refused_call_that_the_run_needs_stops_it(self):
        body = _section(_read(AUTO_RUN_PART), "Question and Stop Sites")
        row = self.line(body, "| A refused call that the run itself needs")
        self.assert_holds(row, (_STOP_OTHER, "adds no candidate"), "Question and Stop Sites")
        candidate = self.line(body, "**A refused tool call that is not parked is filed with an open question.**")
        self.assert_holds(candidate, ("stops neither a task nor the run itself",), "the candidate paragraph")
        reference = self.line(_section(_read(AUTO_RUN_REFERENCE), "Dispositions"), "| Refused tool call |")
        self.assert_holds(reference, ("the run itself needs stops the run",), "Dispositions")
        fallback = self.line(_section(_read(AUTO_RUN_PART), "Stop"), "When the call of `auto_run.py` itself is refused")
        self.assert_holds(fallback, ("do not try it again", "with no marker"), "Stop")
        rule = self.line(_read(MODE_POLICY), "- **A refused tool call.**")
        self.assert_holds(rule, ("names the allow rule", "grants no permission"), "Real User Gates")

    def test_close_writer_never_runs_on_an_incomplete_or_parked_close(self):
        step = _subsection(_read(RUN_HANDLER), "Step 4.5:")
        route = self.line(step[step.index("Route a DEFERRED state"):], "2. ")
        self.assert_holds(route, ("In an auto run", "INCOMPLETE", "PARKED", "never runs", "by hand", "Step 4.4"),
                          "Step 4.5, item 2")
        for name in ("INCOMPLETE", "PARKED"):
            self.assert_holds(self.outcome(name), ("`closeout_session.py` never runs", "by hand"), name)

    def test_close_a_blocked_task_is_not_dispatched_again(self):
        part = _read(AUTO_RUN_PART)
        self.assert_holds(_subsection(part, "Before Each Dispatch"),
                          ("this attempt marked BLOCKED", "INCOMPLETE", "later attempt"), "Before Each Dispatch")
        self.assert_holds(self.parked_refusal(), ("this attempt did not mark BLOCKED", "INCOMPLETE",
                                                  "`runnable` tasks only", "`waiting` task"), "parked-work-can-run")

    def parked_refusal(self) -> str:
        boundary = _section(_read(AUTO_RUN_PART), "Boundary")
        return boundary[boundary.index("`parked-work-can-run` is a refusal"):]

    def test_close_runs_phase_4_again_after_the_parked_refusal(self):
        rule = self.parked_refusal()
        steps = ("run Phase 4 again", "from the session-end gate to Step 4.5", "Steps 4.2.1 and 4.3", "`--boundary` again")
        self.assert_holds(rule, steps, "parked-work-can-run")
        self.assertEqual(sorted(steps, key=rule.find), list(steps))

    def test_close_reads_an_answer_that_arrives_during_the_turn(self):
        part = _read(AUTO_RUN_PART)
        self.assert_holds(_subsection(part, "Before Each Dispatch"),
                          ("plan_decisions.py list --plan <plan name>", "`not applied:`", '"After an Answer"',
                           "session end", "`runnable` again"), "Before Each Dispatch")
        for where, text in (("Held Work Paths", _subsection(part, "Held Work Paths")),
                            ("Filing", _section(part, "Filing"))):
            self.assert_holds(text, ('"Before Each Dispatch"',), where)
        self.assertIn('", not applied"', _read(DECISIONS_SCRIPT))

    def released_nothing(self) -> str:
        """The rule for a reply that releases nothing: its paragraph and the list below it."""
        answer = _subsection(_read(AUTO_RUN_PART), "After an Answer")
        start = self.line(answer, "**A reply that postpones a gate or refuses it.**")
        return answer[answer.index(start):answer.index("For every other answer, take these steps:")]

    def test_close_a_reply_that_postpones_is_no_answer(self):
        step = self.line(_subsection(_read(RUN_HANDLER), "Step 3.1:"), "**A gate with a decision id.**")
        self.assert_holds(step, ("postpones", "is no answer", "Never store it"), "Step 3.1")
        rule = self.released_nothing()
        self.assert_holds(rule, ("is no answer", "new record", "`context`", "before the next `runnable` call",
                                 "`held_paths`", "`apply`", "new id", "`OPEN`"), "After an Answer")
        self.assertLess(rule.index("new record"), rule.index("Run `apply`"), "the work is not held at every moment")

    def test_close_a_refusal_by_letter_releases_no_work(self):
        part = _read(AUTO_RUN_PART)
        self.assert_holds(self.released_nothing(), ("refuses the act while the ledger reads `answered`", "how the plan changes",
                                                    "`REJECTED`", "Change Log row", "Allowed Answers"),
                          "After an Answer")
        declared = self.line(_section(part, "Question and Stop Sites"), "- **A gate that the Orchestration declares.**")
        self.assert_holds(declared, ("postpones the gate or refuses it", "no answer waits for its steps"),
                          "a declared gate")
        # The cause: the script gives a gate the status `answered` for every letter.
        self.assertIn('return "rejected" if reject else "answered"', _read(DECISIONS_SCRIPT))

    def test_close_paths_of_another_session_stay_held_after_the_answer(self):
        part = _read(AUTO_RUN_PART)
        rule = self.line(_subsection(part, "Held Work Paths"), "**Held paths of another session.**")
        self.assert_holds(rule, ("until that session has committed them", "`open` or `rejected`", "`answered`",
                                 "`git status`", "`ledger`", "`held_paths`", "`source.where`", "Never edit"),
                          "Held Work Paths")
        entry = self.line(_section(part, "Entry"), "- **Held paths.**")
        step = _subsection(_read(RUN_HANDLER), "Step 4.5:")
        after_list = step[step.index("A held path never enters"):step.index(GIT_BLOCK)]
        for where, text in (("Entry", entry), ("Step 4.5", after_list)):
            self.assert_holds(text, ('"Held Work Paths"', "after the answer"), where)
        skip = self.line(_subsection(part, "Before Each Dispatch"), "- The list also names")
        self.assert_holds(skip, ('"Held Work Paths"', "another session", "INCOMPLETE", "first open session"),
                          "Before Each Dispatch")
        self.assertIn("another session", self.outcome("INCOMPLETE"))
        for where, text in (("Filing", _section(part, "Filing")), ("parked-work-can-run", self.parked_refusal())):
            self.assert_holds(text, ('"Before Each Dispatch" does not skip',), where)

    def test_close_a_normal_run_reads_the_ledger_before_it_asks(self):
        text = _read(RUN_HANDLER)
        gate = self.line(_subsection(text, "Step 3.1:"), "**A gate with a decision id.**")
        steps = ('`plan_decisions.py list --plan "{plan name}"`', "`not applied:`", "ask nothing",
                 "call no `answer`", "ask the user before the dispatch")
        self.assert_holds(gate, (*steps, "releases nothing"), "Step 3.1")
        self.assertEqual(sorted(steps, key=gate.find), list(steps))
        end = self.line(_phase_4(text), "A `session end` gate that has a decision id")
        self.assert_holds(end, ("Step 3.1", "before the question"), "the session-end gate")

    def test_close_a_second_phase_4_parks_no_approved_work(self):
        held = _subsection(_read(AUTO_RUN_PART), "Held Work Paths")
        rule = self.line(held, "4. ")
        self.assert_holds(rule, ("uncommitted work path", "Leave out", "code review of Step 4.5", "answered",
                                 "park nothing"), "Held Work Paths, item 4")
        push = self.line(_section(_read(AUTO_RUN_PART), "Stop"), "2. **A refused push**")
        self.assertIn("pushes the commit that stands", push)

    def test_close_held_work_paths_win_over_the_checklist(self):
        rule = self.line(_subsection(_read(AUTO_RUN_PART), "Held Work Paths"), "**The Post-Session Checklist.**")
        self.assert_holds(rule, ("Orchestration", "this section wins", "bookkeeping paths", "while the gate is open"),
                          "Held Work Paths")

    def test_close_held_paths_cover_work_after_an_answer_or_a_rejection(self):
        part = _read(AUTO_RUN_PART)
        held = _subsection(part, "Held Work Paths")
        rule = held[held.index("\n4. "):held.index("**The Post-Session Checklist.**")]
        steps = ("Park a new record for the same gate", "plan_decisions.py withdraw --plan <plan name>",
                 "back to `OPEN`")
        self.assert_holds(rule, (*steps, "every uncommitted work path", "`context`", "open or rejected",
                                 "An answered record stays"), "item 4")
        self.assertEqual(sorted(steps, key=rule.find), list(steps), "the work is not held at every moment")
        self.assertNotIn("two cases", part.replace(_section(part, "Capture"), ""))
        self.assertIn("while other tasks are open", held)
        self.assertIn("open or rejected", self.outcome("INCOMPLETE"))
        sites = _section(part, "Question and Stop Sites")
        for start in ("- **A gate that the Orchestration declares.**", "**A rejected gate.**"):
            with self.subTest(exception=start):
                self.assertIn('"Held Work Paths"', self.line(sites, start))

    def test_close_here_refuses_held_work_of_another_checkout(self):
        part, reference = _read(AUTO_RUN_PART), _read(AUTO_RUN_REFERENCE)
        section = _section(reference, CHECKOUT_HEADING)
        self.assert_holds(self.line(section, "- **Its refusals.**"),
                          ("held path", "missing", "differs", "Copy each named file to the same place",
                           "answered gate", "withdrawn gate", "newer version", "merge the two", "both places"),
                          "Its refusals")
        advice = self.line(section, "A recorded folder that is gone")
        self.assertIn("held paths", advice)
        rows = {"the Part": _section(part, "Purpose"), "the reference": _section(reference, "Script Interface")}
        for where, text in rows.items():
            with self.subTest(where=where):
                self.assertIn("held path", _subcommand_row(text, "--resume"))

    def test_close_commits_each_plan_file_that_took_an_answer(self):
        filing = self.line(_section(_read(AUTO_RUN_PART), "Filing"), "6. ")
        for where, text in (("Step 4.5", self.include_line()), ("Filing, item 6", filing)):
            self.assert_holds(text, ("each plan file, of any session,", "an answer or a decision"), where)

    def test_close_a_refused_record_stops_the_run(self):
        part = _read(AUTO_RUN_PART)
        purpose = self.line(_section(part, "Purpose"), "Call the ledger script")
        self.assert_holds(purpose, ("exits 1", "once more", "second refusal", "--stop --reason other --detail"),
                          "Purpose")
        stale = self.line(_subsection(part, "After an Answer"), "3. ")
        self.assert_holds(stale, ("`Decisions: stop`", "--stop --reason critical-question"), "After an Answer, item 3")
        exits = self.line(_section(_read(AUTO_RUN_REFERENCE), "Decision Records"), "Exit 1 is a refusal")
        self.assert_holds(exits, ("once more", "second refusal", "stop the run"), "Decision Records")

    def test_close_loop_leaves_an_item_open_that_needs_a_held_path(self):
        contract = _section(_read(LOOP_PART), "Per-iteration contract")
        rule = contract[contract.index("   5b. In an auto run"):contract.index("\n6. Phase 3")]
        self.assert_holds(rule, ("before the first edit", "plan_decisions.py list --plan", "`ledger`", "`held_paths`",
                                 "`answered`", "`halted-mid-item`", "stays open", "this iteration", "in each prompt",
                                 "must not edit", "Before the item closes"), "the loop Part")
        self.assert_holds(rule, ("undo every edit that this iteration made for the item, in each file",
                                 "nothing else in those files", "Never use a git command"), "the undo of a late Skip")
        self.assertNotIn("own edit of the held path", rule)
        self.assertIn("held path", _section(_read(AUTO_RUN_PART), "Backlog-Phase Commit").split("3. ", 1)[1])
        ledger = _read(DECISIONS_SCRIPT)
        self.assert_holds(ledger, ('"ledger"', '"held_paths"'), "plan_decisions.py")

    def test_close_files_the_new_candidates_after_the_parked_refusal(self):
        filing = _section(_read(AUTO_RUN_PART), "Filing")
        self.assertNotIn("runs once only", filing)
        self.assert_holds(filing, ("plan_decisions.py runnable", "Phase 3", "`parked-work-can-run`",
                                   "only the new blocks", "same fact sheet"), "Filing")

    def test_close_files_each_block_that_no_admit_counted(self):
        filing = _section(_read(AUTO_RUN_PART), "Filing")
        rule = self.line(filing, "**A second filing.**")
        self.assert_holds(rule, ("no `--admit` of this attempt counted", "also when `--enter` printed `Filing: done`",
                                 "after a stop", "whose label the fact sheet of the first filing does not hold"),
                          "a second filing")
        self.assertNotIn("It also skips when `--enter` printed", filing)

    def test_close_policy_row_separates_a_failure_from_a_question(self):
        row = self.line(_read(MODE_POLICY), "| BLOCKED task (run.md Step 3.4, auto run) |")
        self.assert_holds(row, ("failure", "question", "`stop`", "`recommend`", "Real User Gates"), "the policy row")

    def test_close_an_undeclared_gate_takes_its_answer_in_the_change_log(self):
        first = self.line(_subsection(_read(AUTO_RUN_PART), "After an Answer"), "1. ")
        self.assert_holds(first, ("no declared row", "`person-act`", "Change Log row"), "After an Answer, item 1")
        gate = self.line(_subsection(_read(RUN_HANDLER), "Step 4.5:"), "> - `SATISFIED`:")
        self.assert_holds(gate, ("Change Log row", "its findings are fixed", "regression tests"), "Gate 2")

    def test_close_commits_the_ledger_only_from_its_own_checkout(self):
        filing = self.line(_section(_read(AUTO_RUN_PART), "Filing"), "6. ")
        for where, text in (("Step 4.5", self.include_line()), ("Filing, item 6", filing)):
            self.assert_holds(text, ("when it lies in this checkout",), where)

    def test_close_a_ledger_gate_adds_no_awaiting_note(self):
        status = self.line(_subsection(_read(RUN_HANDLER), "Step 4.3:"), "4. Decide the Master Plan status")
        self.assert_holds(status, ("decision ledger holds never adds", "no note"), "Step 4.3, item 4")

    def overturn_item(self) -> str:
        """Item 4 of "After an Answer": the affected work of an overturned decision."""
        answer = _subsection(_read(AUTO_RUN_PART), "After an Answer")
        self.assertIn("\n4. ", answer)
        return answer[answer.index("\n4. "):answer.index("**A rejected gate.**")]

    def test_decisions_overturn_treats_the_three_groups(self):
        part, item = _read(AUTO_RUN_PART), self.overturn_item()
        rows = [[cell.strip() for cell in line.strip().strip("|").split("|")]
                for line in item.splitlines() if line.startswith("   |")][2:]
        keys = re.findall(r'(?m)^(?:NOT_STARTED|IN_PROGRESS|COMPLETE) = "(\w+)"', _read(DECISIONS_SCRIPT))
        self.assertEqual([row[0] for row in rows], [key.replace("_", " ") for key in keys])
        self.assertEqual(len(rows), 3, rows)
        self.assert_holds(rows[1][1], ("dispatch the task again", "output is on disk", "another session", "`PENDING`"),
                          "the row in progress")
        self.assert_holds(rows[2][1], ("Revert nothing", "one candidate", '"Capture"'), "the row complete")
        answer = _subsection(part, "After an Answer")
        self.assert_holds(self.line(answer, "1. "), ("For an overturned decision, read item 4 first",), "item 1")
        self.assert_holds(self.line(answer, "2. "), ("For an overturned decision, do not run it here: item 4",), "item 2")
        # The list marks the decision as not applied until the filing, so a second look must not treat it again.
        self.assert_holds(self.line(_subsection(part, "Before Each Dispatch"), "**An answer that arrives"),
                          ("Treat an overturned decision once in a turn",), "Before Each Dispatch")

    def test_decisions_overturn_stops_only_on_a_folder_that_cannot_be_read(self):
        item, script = self.overturn_item(), _read(DECISIONS_SCRIPT)
        folder = self.line(item, "- `a plan folder cannot be read`")
        unknown = self.line(item, "- `used_by of D3 names work that no plan folder holds`")
        self.assert_holds(folder, ("leave it unapplied", "--stop --reason other", "`affected work: unknown`"), "the folder")
        self.assert_holds(unknown, ("add each one to its group", "add one candidate"), "the lost entries")
        self.assertNotIn("stop", unknown.lower())
        self.assert_holds(script, ("warning: a plan folder cannot be read", "names work that no plan folder holds",
                                   "affected work: unknown"), "plan_decisions.py")
        for sentence in ("With no candidate for the decision, run `apply` after the texts",
                         "With a candidate, run it after the filing"):
            with self.subTest(sentence=sentence):
                self.assertIn(sentence, item)
                self.assertLess(item.index(unknown), item.index(sentence))

    def test_decisions_overturn_adds_one_candidate_for_each_attempt(self):
        capture = _section(_read(AUTO_RUN_PART), "Capture")
        self.assert_holds(self.line(capture, "3. "), ("only in two cases", "stops a task of this session", "an overturned decision"),
                          "Capture, item 3")
        self.assertIn("see item 6", self.line(capture, "1. "))
        rule = capture[capture.index("\n6. "):]
        new = self.line(rule, "- It holds no block with that label")
        self.assert_holds(new, ("add the block, also when `--enter` printed `Filing: done`", "second filing"), "a new block")
        filed = self.line(rule, "- It holds the label, and the filing of the block ended")
        self.assert_holds(filed, ("the filed item stands in the backlog", "`RESOLVED`", "`DUPLICATE`", "Add nothing",
                                  "run the `apply`"), "a filed block")
        self.assertIn("add nothing", self.line(rule, "- It holds the label, and no fact sheet and no filed item"))

    def test_decisions_overturn_a_filing_that_did_not_end(self):
        # The preflight writes the fact sheet before the author files the item, so the sheet alone proves no item.
        part = _read(AUTO_RUN_PART)
        capture, filing = _section(part, "Capture"), _section(part, "Filing")
        open_block = self.line(capture, "- It holds the label, and the fact sheet holds it too")
        self.assert_holds(open_block, ("no such item and no such disposition", "the filing did not end",
                                       '"A filing that did not end"', "`apply` waits"), "Capture, item 6")
        rule = self.line(filing, "**A filing that did not end.**")
        self.assert_holds(rule, ("between the preflight and the author", "still waits for filing", "no new `--admit`",
                                 "it is no new block", "a new hand-over directory", "replace the old block"), "Filing")

    def test_close_a_stop_between_the_admit_and_the_fact_sheet_admits_nothing_twice(self):
        filing, script = _section(_read(AUTO_RUN_PART), "Filing"), _read(AUTO_RUN_SCRIPT)
        rule = self.line(filing, "A stop can also fall between `--admit` and the fact sheet.")
        self.assert_holds(rule, ("`Filing: done`", "no fact sheet of this attempt exists", "without a filed item",
                                 "all of these blocks", "item 1"), "the stop after --admit")
        count = self.line(filing, "1. ")
        self.assert_holds(count, ("take off the blocks that this attempt admitted already", "`auto_run.py --status --run <run-id>`",
                                  "`record.history`", "`<session id> count <number>`", "`<session id> attempt `",
                                  "With a rest of 0, run no `--admit`"), "Filing, item 1")
        self.assertIn("run `--admit` by item 1", self.line(filing, "**A second filing.**"))
        self.assertNotIn("their count alone", filing)
        # The rows that item 1 adds up.
        self.assert_holds(script, ('"admit", f"{session} count {args.count}"',
                                   '"enter", f"{session} attempt {record[\'attempts\']}"'), "auto_run.py")
        path = self.line(filing, "2. ")
        self.assert_holds(path, ("Before the path starts", "`{handover_dir}/preflight.md`", "the attempt number",
                                 "Change Log row"), "Filing, item 2")
        self.assertIn("the first one that exists on disk is the fact sheet of the attempt", self.line(filing, "5. "))

    def test_decisions_overturn_an_open_covering_item_stops_before_the_boundary(self):
        rule = self.line(_section(_read(AUTO_RUN_PART), "Boundary"), "3. ")
        steps = ("retired as `DUPLICATE`", "while such a covering item is open", "run no `--boundary`",
                 "`--stop --reason other`", "`--detail`", "The attempt stays open", "same candidates file and fact sheet")
        self.assert_holds(rule, (*steps, "When this session filed the covering item"), "Boundary, item 3")
        self.assertEqual(sorted(steps, key=rule.find), list(steps))
        self.assertIn("id(s) this session did not file", _read(AUTO_RUN_SCRIPT))

    def test_decisions_overturn_a_duplicate_keeps_the_answer(self):
        last = self.line(_section(_read(AUTO_RUN_PART), "Filing"), "7. ")
        self.assert_holds(last, ("read the covering item before `apply`", "does not state the answer", "`## Notes`",
                                 "the decision id and the words of the user", "include list of the Step 4.5 commit"),
                          "Filing, item 7")

    def test_decisions_overturn_is_applied_after_the_filing(self):
        filing = _section(_read(AUTO_RUN_PART), "Filing")
        items = re.findall(r"(?m)^(\d)\. ", filing)
        self.assertEqual(items, [str(number) for number in range(1, len(items) + 1)])
        last = self.line(filing, f"{items[-1]}. ")
        self.assert_holds(last, ("`plan_decisions.py apply`", "also after a second filing", "Never run `apply` before the filing"),
                          "the last item of Filing")
        self.assertEqual(filing.count("plan_decisions.py apply"), 1)
        self.assertLess(filing.index('heading "Filing path"'), filing.index("plan_decisions.py apply"))

    def test_decisions_overturn_label_stands_in_the_reference(self):
        reference = _read(AUTO_RUN_REFERENCE)
        rule = self.line(_section(reference, "Candidate Block"), "**Overturned decision.**")
        self.assert_holds(rule, ("`decision-overturned-<D id>`", "no work is reverted", "on one line", "`blocks-session`",
                                 "only after the filing"), "Candidate Block")
        row = self.line(_section(reference, "Dispositions"), "| Overturned decision that finished work rests on |")
        self.assert_holds(row, ("one candidate", "revert nothing"), "Dispositions")
        # A block that joins after a filing is filed too, so no text may skip the step on `Filing: done`.
        for old in ("The step skips when `--enter`", "skips its filing step"):
            self.assertNotIn(old, reference)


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
