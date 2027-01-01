"""Text-pin tests for the plan chain text of the plan handler.

`handlers/plan.md` and its Parts hold one-line hooks that name `handlers/plan-chaining.md`.
Every hook must carry its key condition on the same line, so a plan with
`context.plan_auto_run` false never reads the chain procedure. These tests pin the hooks,
the chain procedure's script calls and stop rows, and the behaviour of a plan with the
key off.

The plugin root comes from one module-level constant. The environment variable
PLANWISE_PLAN_CHAIN_HANDLER_ROOT overrides it, which lets a proof run point the tests at
a scratch copy. A missing root fails the tests and never skips them.

Run with:  python -m pytest tests/test_plan_chain_handler.py -q
"""

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

PLUGIN = Path(
    os.environ.get("PLANWISE_PLAN_CHAIN_HANDLER_ROOT")
    or Path(__file__).resolve().parent.parent / "plugins" / "planwise"
)
HANDLERS = PLUGIN / "handlers"
PLAN = HANDLERS / "plan.md"
PART_2 = HANDLERS / "plan-Part-2-GatherAndGenerate.md"
PART_3 = HANDLERS / "plan-Part-3-VerifyConfirmAndReview.md"
CHAIN = HANDLERS / "plan-chaining.md"
SCRIPT = PLUGIN / "scripts" / "plan_chain.py"

CHAIN_FILE_NAME = "plan-chaining.md"

# The files that hold a hook into the chain procedure, with the least number of hook
# lines each must hold. The tables are copied here once and never read from a design file.
HOOK_FILES = (
    (PLAN, 4),
    (PART_2, 3),
    (PART_3, 1),
)

# A hook line names one of these conditions on the same line.
KEY_CONDITIONS = (
    "`context.plan_auto_run` true",
    "`--auto-resume",
    "In a plan chain",
    # A citation of the chain-turn definition in plan.md Step 0 is the condition of a Part line.
    "In a chain turn, as [`plan.md`](plan.md) heading \"Step 0: Detect Mode\" defines it",
    "A chain turn, as heading \"Step 0: Detect Mode\" defines it",
)

# One real hook line of plan.md, and the condition text the known-bad arm removes.
REAL_HOOK_PREFIX = "- In a plan chain (`context.plan_auto_run` true), finish the Discovery"
REAL_HOOK_CONDITION = "In a plan chain (`context.plan_auto_run` true), f"

# The five actions of plan_chain.py. The chain procedure names all five.
ACTIONS = ("--init", "--boundary", "--stop", "--resume", "--status")

# The five stop literals of plan_chain.py. The Stops section names all five.
STOP_LITERALS = ("build-failed", "critical-question", "review-needs-user", "parked-gates", "other")

STOP_SENTENCE = "End the turn on the marker the stop printed."

SECTIONS = (
    "Rules of Every Chain Turn",
    "Start Turn",
    "Design Turn",
    "Author Turn",
    "Final Boundary",
    "Fix Turn",
    "Close Without a Chain",
    "Stops",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _lines(path: Path) -> list:
    return _read(path).splitlines()


def _sentences(text: str):
    for line in text.splitlines():
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if sentence.strip():
                yield sentence


def _section(text: str, heading: str) -> str:
    """The body of one `## ` heading of a markdown file, up to the next `## ` heading."""
    match = re.search(rf"(?ms)^## {re.escape(heading)}\r?$(.*?)(?=^## |\Z)", text)
    if match is None:
        raise AssertionError(f"heading {heading!r} is missing")
    return match.group(1)


def _hook_lines(lines: list) -> list:
    return [line for line in lines if CHAIN_FILE_NAME in line]


def _hooks_without_condition(lines: list) -> list:
    return [line for line in _hook_lines(lines) if not any(c in line for c in KEY_CONDITIONS)]


def _critical_rows_without_stop(lines: list) -> list:
    rows = [line for line in lines if line.startswith("| ") and "| critical |" in line]
    return [row for row in rows if STOP_SENTENCE not in row]


def _script_text() -> str:
    return _read(SCRIPT)


def _parser_flags() -> set:
    return set(re.findall(r'add_argument\(\s*"(--[a-z-]+)"', _script_text()))


def _script_stop_literals() -> set:
    return set(re.findall(r'(?m)^STOP_[A-Z_]+ = "([a-z-]+)"', _script_text()))


def _script_stages() -> set:
    match = re.search(r"(?m)^STAGES = \(([^)]*)\)", _script_text())
    if match is None:
        raise AssertionError("STAGES is missing from plan_chain.py")
    return set(re.findall(r'"([a-z]+)"', match.group(1)))


def _chain_commands(text: str) -> list:
    """Each backticked plan_chain.py command line the chain procedure names."""
    return re.findall(r"plan_chain\.py ([^`]*)`", text)


class PluginRootTests(unittest.TestCase):
    def test_plugin_root_exists(self):
        self.assertTrue(PLUGIN.is_dir(), f"plugin root {PLUGIN} is not a directory")


class HookConditionTests(unittest.TestCase):
    def test_every_hook_line_carries_its_key_condition(self):
        for path, least in HOOK_FILES:
            with self.subTest(file=path.name):
                lines = _lines(path)
                self.assertGreaterEqual(len(_hook_lines(lines)), least, f"{path.name} lost a hook line")
                self.assertEqual(_hooks_without_condition(lines), [])

    def test_a_hook_line_without_its_condition_fails_the_check(self):
        real = next(line for line in _lines(PLAN) if line.startswith(REAL_HOOK_PREFIX))
        self.assertEqual(_hooks_without_condition([real]), [])
        bad = real.replace(REAL_HOOK_CONDITION, "R")
        self.assertNotEqual(bad, real, "the known-bad arm removed nothing")
        self.assertEqual(_hooks_without_condition([bad]), [bad])

    def test_reading_order_line_routes_the_chain_on_its_condition(self):
        line = next(line for line in _lines(PLAN) if "Reading order by mode" in line)
        self.assertIn(f"`{CHAIN_FILE_NAME}`", line)
        self.assertIn("A chain turn, as heading \"Step 0: Detect Mode\" defines it, reads this file", line)
        self.assertNotIn(RESTATED_ARM, line)
        self.assertNotIn("`context.plan_auto_run` true", line)


class ChainProcedureTests(unittest.TestCase):
    def test_sections_in_order(self):
        text = _read(CHAIN)
        positions = []
        for heading in SECTIONS:
            with self.subTest(heading=heading):
                match = re.search(rf"(?m)^## {re.escape(heading)}\r?$", text)
                self.assertIsNotNone(match, f"heading {heading!r} is missing")
                positions.append(match.start())
        self.assertEqual(positions, sorted(positions), "the sections are out of order")

    def test_never_tells_the_session_to_write_the_state_file(self):
        text = _read(CHAIN)
        self.assertIn("The handler never edits, creates or deletes the state file.", text)
        write_verb = re.compile(
            r"\b(edit|write|rewrite|create|delete|modify|update|patch)\b.{0,60}\bstate file",
            re.IGNORECASE,
        )
        allowed = re.compile(r"\b(never|only writer|only through)\b", re.IGNORECASE)
        for sentence in _sentences(text):
            with self.subTest(sentence=sentence[:80]):
                if write_verb.search(sentence):
                    self.assertRegex(sentence, allowed, f"instruction to change the state file: {sentence!r}")

    def test_every_action_is_a_parser_action_and_all_four_are_named(self):
        flags = _parser_flags()
        commands = _chain_commands(_read(CHAIN))
        self.assertGreater(len(commands), 5, "the chain procedure names too few plan_chain.py commands")
        named = set()
        for command in commands:
            first = re.search(r"--[a-z-]+", command.replace("[--config PATH]", ""))
            if first and first.group(0) in ACTIONS:
                named.add(first.group(0))
        for action in ACTIONS:
            with self.subTest(action=action):
                self.assertIn(action, flags, f"{action} is not a flag of the parser")
                self.assertIn(action, named, f"the chain procedure never runs {action}")

    def test_every_flag_the_commands_name_is_a_parser_flag(self):
        flags = _parser_flags()
        for command in _chain_commands(_read(CHAIN)):
            for flag in re.findall(r"--[a-z-]+", command):
                with self.subTest(command=command[:60], flag=flag):
                    self.assertIn(flag, flags)

    def test_every_stage_the_commands_name_is_a_script_stage(self):
        stages = _script_stages()
        named = set()
        for command in _chain_commands(_read(CHAIN)):
            named |= set(re.findall(r"--stage ([a-z]+)", command))
        self.assertTrue(named, "no --stage value found")
        for stage in sorted(named):
            with self.subTest(stage=stage):
                self.assertIn(stage, stages)

    def test_every_stop_literal_is_a_script_literal_and_all_five_are_named(self):
        script = _script_stop_literals()
        self.assertEqual(script, set(STOP_LITERALS), "the stop literals of plan_chain.py changed")
        stops = _section(_read(CHAIN), "Stops")
        named = set(re.findall(r"--reason ([a-z-]+)", stops)) | set(re.findall(r"records `([a-z-]+)`", stops))
        for literal in sorted(named):
            with self.subTest(named=literal):
                self.assertIn(literal, script)
        self.assertEqual(named, set(STOP_LITERALS))

    def test_stops_name_the_resume_command(self):
        self.assertIn("/planwise plan --auto-resume <chain id>", _section(_read(CHAIN), "Stops"))
        self.assertIn('RESUME_COMMAND = "/planwise plan --auto-resume {run}"', _script_text())

    def test_every_critical_site_carries_the_stop_sentence(self):
        lines = _section(_read(CHAIN), "Stops").splitlines()
        critical = [line for line in lines if "| critical |" in line]
        self.assertGreaterEqual(len(critical), 5)
        self.assertEqual(_critical_rows_without_stop(lines), [])

    def test_a_critical_site_without_the_stop_sentence_fails_the_check(self):
        lines = _section(_read(CHAIN), "Stops").splitlines()
        real = next(line for line in lines if "| critical |" in line)
        bad = real.replace(" " + STOP_SENTENCE, "")
        self.assertNotEqual(bad, real, "the known-bad arm removed nothing")
        self.assertEqual(_critical_rows_without_stop([bad]), [bad])

    def test_each_convenience_site_cites_its_policy_row_or_a_section(self):
        lines = _section(_read(CHAIN), "Stops").splitlines()
        for row in (line for line in lines if "| convenience |" in line):
            with self.subTest(row=row[:60]):
                self.assertTrue("row of references/auto-mode-policy.md" in row or "heading " in row, row)

    def test_the_marker_rule_tells_the_model_to_copy_the_line_into_its_message(self):
        rule = next(line for line in _read(CHAIN).splitlines() if line.startswith("2. **The marker"))
        for words in ("last line of your final message", "verbatim", "The tool output is not enough", "One stage is one turn"):
            self.assertIn(words, rule)
        # "Never type the marker" beside "end the turn on its marker" let a model end on a paraphrase.
        self.assertNotIn("Never type the marker", _read(CHAIN))

    def test_the_design_turn_shares_the_review_file_when_the_host_refuses_plan_mode(self):
        design = _section(_read(CHAIN), "Design Turn")
        start = design.index("**When the host shows plans in a sidebar.**")
        clause = design[start:design.index("**Branch 2:", start)]
        self.assertIn("write the design to the review file the note names", clause)
        self.assertIn("Do not call `EnterPlanMode` again, and do not call `ExitPlanMode`", clause)
        rows = clause.splitlines()
        unattended = next(row for row in rows if "In an unattended chain" in row)
        attended = next(row for row in rows if "In an attended chain" in row)
        self.assertIn("go on in the same turn", unattended)
        # The person approves an attended chain's design, so that chain still waits for them.
        self.assertIn("end the turn", attended)
        self.assertIn("`/planwise plan --auto-resume <chain id>` approves the design", attended)
        self.assertIn("exception to rule 2", attended)
        # A re-entry keeps the file the person may have edited.
        self.assertIn("never write a new design over it", clause)
        self.assertLess(start, design.index("Run `plan_build.py register`"))

    def test_unattended_design_turn_enters_the_worktree_before_plan_mode(self):
        design = _section(_read(CHAIN), "Design Turn")
        self.assertLess(design.index("call `EnterWorktree`"), design.index("Call `EnterPlanMode`"))
        start = _section(_read(CHAIN), "Start Turn")
        self.assertIn("call `EnterWorktree` before `--init`", start)
        self.assertLess(start.index("EnterWorktree"), start.index("plan_chain.py --init"))


class KeyOffBlastRadiusTests(unittest.TestCase):
    """One case per row of the default blast radius: what a plan with the key off reads."""

    def test_key_false_and_a_design_given_reads_step_0_as_written(self):
        lines = _lines(PLAN)
        self.assertIn("- With `context.plan_auto_run` false and no `--auto-resume`, continue with this step as written.", lines)
        row = next(line for line in lines if line.startswith("| No `--plan-mode` flag,"))
        self.assertIn("`context.plan_auto_run` false, a bare prompt by Step 0's input class", row)

    def test_key_false_and_a_bare_prompt_enters_plan_mode_and_the_person_answers(self):
        row = next(line for line in _lines(PLAN) if line.startswith("| No `--plan-mode` flag,"))
        self.assertIn("Plan mode is the default entry.", row)
        self.assertIn("The person answers its dialog.", row)

    def test_key_false_still_stops_at_the_review_gate(self):
        line = next(line for line in _lines(PART_3) if line.startswith("**`skip_review` branch.**"))
        self.assertIn("With `context.skip_review` true", line)
        self.assertIn("overrides the Mega-Scaffold Gate", line)
        self.assertIn("With the key false or absent, the gate and the questions run as written.", line)

    def test_plan_mode_flag_keeps_its_meaning(self):
        lines = _lines(PLAN)
        row = next(line for line in lines if line.startswith("| `--plan-mode` flag, and the mode detection below"))
        self.assertIn("Run the two-turn flow below", row)
        self.assertIn("| `--plan-mode` flag in any other case | Print `--plan-mode ignored: it needs a Standard plan and a session that offers plan mode`, then continue |", lines)

    def test_plan_mode_flag_runs_in_one_turn_with_no_person_at_the_dialog(self):
        row = next(line for line in _lines(PLAN) if line.startswith("| `--plan-mode` flag, a Standard result, in a background session"))
        self.assertIn("(`claude -p`)", row)
        self.assertIn("the tool list holds both `EnterPlanMode` and `ExitPlanMode`", row)
        action = row.split(" | ")[1]
        self.assertIn("in this turn, and print no marker line", action)
        self.assertIn("is no git worktree yet", action)
        self.assertIn("call `EnterWorktree` first", action)

    def test_a_background_session_matches_one_plan_mode_row(self):
        two_turn = next(line for line in _lines(PLAN) if line.startswith("| `--plan-mode` flag, and the mode detection below"))
        self.assertIn("that is no background session", two_turn)

    def test_a_refused_plan_mode_writes_the_review_file_and_only_an_attended_session_waits(self):
        lines = _lines(PLAN)
        start = next(i for i, line in enumerate(lines) if line.startswith("**When the host shows plans in a sidebar.**"))
        self.assertIn("write the full design to that review file", lines[start])
        self.assertIn("Do not call `EnterPlanMode` again, and do not call `ExitPlanMode`", lines[start])
        self.assertIn("Name the path of the file you wrote: it is the plan-mode file that the Design Document Step adopts", lines[start])
        unattended, attended = lines[start + 2], lines[start + 3]
        self.assertTrue(unattended.startswith("- **One turn, with no person at the dialog:**"), unattended)
        self.assertIn("in the same turn", unattended)
        self.assertTrue(attended.startswith("- **Any attended session:**"), attended)
        self.assertIn("end the turn", attended)
        # The person may have edited the file in the sidebar.
        self.assertIn("Read the file again", attended)

    def test_the_input_class_ignores_the_plan_mode_flag(self):
        line = next(line for line in _lines(PLAN) if line.startswith("**Input class.**"))
        self.assertIn("Take the `--plan-mode` flag out first.", line)


# The review handler's chain text. Every line that names the chain carries this condition.
REVIEW = HANDLERS / "review.md"
CHAIN_REFERENCE = PLUGIN / "references" / "plan-chain.md"
REVIEW_CONDITION = "With the argument `--chain <chain id>`"
REVIEW_ENTRY_PREFIX = "   - With the argument `--chain <chain id>`, run `plan_chain.py --status --run <chain id>` first"
REVIEW_EXIT_PREFIX = "7. With the argument `--chain <chain id>`, items 5 and 6 print nothing"
REVIEW_STATUS_WRITE = "1. Set the Master Plan status to `REVIEWED` (or `APPROVED` / `NEEDS_FIXES`)"
REVIEW_STOP_SENTENCE = "stop the chain with verdict `needs-user` by item 7 of Post-Report Actions."

# The critical question sites of review.md, each named by the start of its line.
REVIEW_CRITICAL_SITES = (
    "   e. If still NOT found: FAIL LOUD and STOP.",
    "> If `config.yaml` is present but malformed (YAMLError)",
)

REVIEW_CHAIN_MARKS = ("plan_chain.py", CHAIN_FILE_NAME, "--chain")


def _review_chain_lines(lines: list) -> list:
    return [line for line in lines if any(mark in line for mark in REVIEW_CHAIN_MARKS)]


def _review_chain_lines_without_condition(lines: list) -> list:
    return [line for line in _review_chain_lines(lines) if REVIEW_CONDITION not in line]


def _review_critical_sites_without_stop(lines: list) -> list:
    sites = [line for line in lines if line.startswith(REVIEW_CRITICAL_SITES)]
    return [line for line in sites if REVIEW_STOP_SENTENCE not in line]


def _script_interface_actions() -> set:
    interface = _section(_read(CHAIN_REFERENCE), "Script Interface")
    action_table = interface.split("The stage flags of `--boundary`")[0]
    return set(re.findall(r"(?m)^\| `(--[a-z]+)` \|", action_table))


class ReviewChainTests(unittest.TestCase):
    """The `--chain` entry and exit of the review handler, and a review without the argument."""

    def _line(self, prefix: str) -> str:
        return next(line for line in _lines(REVIEW) if line.startswith(prefix))

    def test_entry_and_exit_hooks_carry_the_chain_condition(self):
        text = _read(REVIEW)
        phase_0 = _section(text, "Phase 0: Plan Discovery")
        entry = self._line(REVIEW_ENTRY_PREFIX)
        self.assertIn(entry, phase_0.splitlines())
        self.assertIn(f"[`{CHAIN_FILE_NAME}`]", entry)
        post_report = text[text.index("### Post-Report Actions"):]
        exit_hook = self._line(REVIEW_EXIT_PREFIX)
        self.assertIn(exit_hook, post_report.splitlines())
        self.assertIn("`plan_chain.py --boundary --run <chain id> --stage review --verdict <verdict>`", exit_hook)
        self.assertIn("End the turn on the script's last line", exit_hook)
        for hook in (entry, exit_hook):
            with self.subTest(hook=hook[:60]):
                self.assertEqual(_review_chain_lines_without_condition([hook]), [])

    def test_each_boundary_that_can_hand_off_names_the_prompts_denied_flag(self):
        # The script passes the flag to the auto run, and only the session can see its own tool list.
        chain = _read(CHAIN)
        sites = {"author": _section(chain, "Final Boundary"), "review": self._line(REVIEW_EXIT_PREFIX),
                 "fix": _section(chain, "Fix Turn")}
        for stage, text in sites.items():
            with self.subTest(stage=stage):
                self.assertIn(f"--stage {stage}", text)
                self.assertRegex(text, r"[Aa]dd `--prompts-denied`")
        self.assertEqual(_script_text().count("return hand_off("), len(sites), "another stage hands off")

    def test_exit_hook_is_the_last_post_report_item(self):
        text = _read(REVIEW)
        tail = [line for line in text[text.index("### Post-Report Actions"):].splitlines() if line.strip()]
        self.assertTrue(tail[-1].startswith(REVIEW_EXIT_PREFIX), "the exit hook is not the last line of the handler")

    def test_a_chain_line_without_the_condition_fails_the_check(self):
        real = self._line(REVIEW_EXIT_PREFIX)
        self.assertEqual(_review_chain_lines_without_condition([real]), [])
        bad = real.replace(REVIEW_CONDITION + ", ", "")
        self.assertNotEqual(bad, real, "the known-bad arm removed nothing")
        self.assertEqual(_review_chain_lines_without_condition([bad]), [bad])

    def test_review_names_only_script_interface_actions(self):
        actions = _script_interface_actions()
        self.assertEqual(actions, set(ACTIONS), "the Script Interface table of plan-chain.md changed")
        interface = _section(_read(CHAIN_REFERENCE), "Script Interface")
        named = re.findall(r"plan_chain\.py ([^`]*)`", _read(REVIEW))
        self.assertGreaterEqual(len(named), 2, "review.md names too few plan_chain.py commands")
        firsts = set()
        for command in named:
            flags = re.findall(r"--[a-z-]+", command)
            firsts.add(flags[0])
            for flag in flags:
                with self.subTest(command=command[:60], flag=flag):
                    self.assertIn(f"`{flag}", interface)
        self.assertLessEqual(firsts, actions)
        self.assertEqual(firsts, {"--status", "--boundary"})

    def test_each_critical_site_carries_the_stop_sentence(self):
        lines = _lines(REVIEW)
        for prefix in REVIEW_CRITICAL_SITES:
            with self.subTest(site=prefix.strip()[:40]):
                self.assertEqual(sum(line.startswith(prefix) for line in lines), 1)
        self.assertEqual(_review_critical_sites_without_stop(lines), [])
        exit_hook = self._line(REVIEW_EXIT_PREFIX)
        self.assertIn("`needs-user`, which stops the chain with `review-needs-user`", exit_hook)
        self.assertIn("review-needs-user", STOP_LITERALS)

    def test_a_critical_site_without_the_stop_sentence_fails_the_check(self):
        real = self._line(REVIEW_CRITICAL_SITES[0])
        bad = real.replace(" " + REVIEW_CONDITION + ", " + REVIEW_STOP_SENTENCE, "")
        self.assertNotEqual(bad, real, "the known-bad arm removed nothing")
        self.assertEqual(_review_critical_sites_without_stop([bad]), [bad])

    def test_review_without_chain_reaches_no_chain_line(self):
        lines = _lines(REVIEW)
        self.assertGreaterEqual(len(_review_chain_lines(lines)), 4, "review.md lost a chain line")
        self.assertEqual(_review_chain_lines_without_condition(lines), [])
        self.assertIn(REVIEW_STATUS_WRITE, lines)


# The Step 0 lines of plan.md that route a chain, named by the start of each line.
RESUME_BULLET = "- With the argument `--auto-resume <chain id>`, read [`plan-chaining.md`]"
CHAIN_BULLET = "- In a plan chain (`context.plan_auto_run` true)"
INPUT_CLASS = "**Input class.**"
# The chain bullet before the fix, copied from the real line, for the known-bad arm of the order test.
OLD_CHAIN_BULLET = ("- In a plan chain (`context.plan_auto_run` true), read [`plan-chaining.md`](plan-chaining.md) "
                    "and follow its Start Turn instead of the rest of this step.")
PLAN_NAME_RULE = "A single token with no spaces is a plan name, and goes straight to Step 1 as before."
NO_INPUT_RULE = "An `--auto-resume <chain id>` argument is no input and is never classified."
DEFAULT_ROW_RULE = "a bare prompt by Step 0's input class (a multi-word prompt, never a single-token plan name)"
START_TURN_RULE = "A plan name, a single token with no spaces, never reaches this turn"
FINDINGS_SKIP = "item 1 is skipped when the verdict is `findings`"
REENTRY_REVIEW = "`review` runs `/planwise review --chain <state file path>`"
REENTRY_STOPPED = "At stage `stopped`, run `plan_chain.py --resume --run <chain id>`"


def _first_index(lines: list, prefix: str) -> int:
    return next(i for i, line in enumerate(lines) if line.startswith(prefix))


def _resume_checked_first(lines: list) -> bool:
    return _first_index(lines, RESUME_BULLET) < _first_index(lines, CHAIN_BULLET)


def _chain_waits_for_mode_detection(line: str) -> bool:
    mode = line.find("Discovery and Scaffolding detection")
    return 0 <= mode < line.find(CHAIN_FILE_NAME) and "Only when the result is Standard" in line


def _missing(line: str, needles: tuple) -> list:
    return [needle for needle in needles if needle not in line]


class ReviewFixRoundTests(unittest.TestCase):
    """One case per handler finding of the code review, each with a known-bad arm."""

    def test_auto_resume_is_checked_before_the_chain_route(self):
        lines = _lines(PLAN)
        self.assertTrue(_resume_checked_first(lines))
        self.assertEqual(_missing(next(l for l in lines if l.startswith(INPUT_CLASS)), (NO_INPUT_RULE,)), [])
        bad = list(lines)
        i, j = _first_index(bad, RESUME_BULLET), _first_index(bad, CHAIN_BULLET)
        bad[i], bad[j] = bad[j], bad[i]
        self.assertFalse(_resume_checked_first(bad))

    def test_the_chain_route_waits_for_discovery_and_scaffolding(self):
        line = next(l for l in _lines(PLAN) if l.startswith(CHAIN_BULLET))
        self.assertTrue(_chain_waits_for_mode_detection(line))
        self.assertIn("`--scaffold` flag", line)
        self.assertFalse(_chain_waits_for_mode_detection(OLD_CHAIN_BULLET))

    def test_a_single_token_is_a_plan_name_on_every_surface(self):
        plan = _lines(PLAN)
        sites = (
            (next(l for l in plan if l.startswith(INPUT_CLASS)), (PLAN_NAME_RULE,)),
            (next(l for l in plan if l.startswith("| No `--plan-mode` flag,")), (DEFAULT_ROW_RULE,)),
            (_section(_read(CHAIN), "Start Turn"), (START_TURN_RULE,)),
        )
        for text, needles in sites:
            with self.subTest(site=text.strip()[:40]):
                self.assertEqual(_missing(text, needles), [])
                self.assertEqual(_missing(text.replace(needles[0], ""), needles), list(needles))

    def test_item_1_is_skipped_on_findings_under_chain_only(self):
        line = next(l for l in _lines(REVIEW) if l.startswith(REVIEW_EXIT_PREFIX))
        self.assertEqual(_missing(line, (REVIEW_CONDITION, FINDINGS_SKIP)), [])
        self.assertIn(REVIEW_STATUS_WRITE, _lines(REVIEW))
        self.assertEqual(_missing(line.replace(FINDINGS_SKIP, ""), (FINDINGS_SKIP,)), [FINDINGS_SKIP])
        self.assertIn("finds no review edit in the built Master Plan to refuse", _section(_read(CHAIN), "Fix Turn"))

    def test_re_entry_routes_review_and_stopped(self):
        line = next(l for l in _lines(CHAIN) if l.startswith("On re-entry with `--auto-resume <chain id>`"))
        self.assertEqual(_missing(line, (REENTRY_REVIEW, REENTRY_STOPPED)), [])
        self.assertEqual(_missing(line.replace(REENTRY_REVIEW, ""), (REENTRY_REVIEW,)), [REENTRY_REVIEW])


# A chain line of a Part applies only in a chain turn, never on the config key alone.
# The Parts cite the one definition in plan.md Step 0 by its heading, and never restate it.
CHAIN_TURN = "In a chain turn, as [`plan.md`](plan.md) heading \"Step 0: Detect Mode\" defines it,"
KEY_ONLY = "In a plan chain (`context.plan_auto_run` true)"
CHAIN_TURN_DEFINITION = ("- A **chain turn** is a Start Turn that the bullet above routed into [`plan-chaining.md`](plan-chaining.md), "
                         "a turn that `--auto-resume <chain id>` re-entered, or a turn that a task or workflow notification "
                         "woke inside one of those.")
# An arm of the definition. A Part or the reading-order line that carries it restates the definition.
RESTATED_ARM = "a turn that `--auto-resume <chain id>` re-entered"
PLAN_NAME_NOT_CHAINED = "Only when the result is Standard and the input class is not a plan name"
STEP_10_PREFIX = CHAIN_TURN
STEP_10_NON_CHAIN = ("Every other turn runs this step as written, the Mega-Scaffold review gate included, "
                     "even with `context.plan_auto_run` true.")


def _part_lines_keyed_on_config_alone(lines: list) -> list:
    return [line for line in _hook_lines(lines) if CHAIN_TURN not in line or KEY_ONLY in line]


class ChainTurnConditionTests(unittest.TestCase):
    """A chain line of plan.md's Parts runs only in a chain turn, and a non-chain flow keeps its own steps."""

    def test_every_part_chain_line_names_the_chain_turn(self):
        for path, least in ((PART_2, 3), (PART_3, 1)):
            with self.subTest(file=path.name):
                lines = _lines(path)
                self.assertGreaterEqual(len(_hook_lines(lines)), least)
                self.assertEqual(_part_lines_keyed_on_config_alone(lines), [])

    def test_a_part_line_keyed_on_the_config_alone_fails_the_check(self):
        real = next(line for line in _lines(PART_3) if CHAIN_FILE_NAME in line)
        bad = real.replace(CHAIN_TURN, KEY_ONLY)
        self.assertNotEqual(bad, real, "the known-bad arm changed nothing")
        self.assertEqual(_part_lines_keyed_on_config_alone([bad]), [bad])

    def test_step_10_runs_as_written_outside_a_chain_turn(self):
        line = next(line for line in _lines(PART_3) if line.startswith(STEP_10_PREFIX))
        self.assertEqual(_missing(line, (STEP_10_NON_CHAIN,)), [])

    def test_the_parts_cite_the_definition_and_never_restate_it(self):
        for path in (PART_2, PART_3):
            with self.subTest(file=path.name):
                self.assertEqual([line for line in _lines(path) if RESTATED_ARM in line], [])

    def test_step_0_defines_the_chain_turn_and_keeps_a_plan_name_out(self):
        lines = _lines(PLAN)
        self.assertEqual(sum(line.startswith(CHAIN_TURN_DEFINITION) for line in lines), 1)
        self.assertEqual(_missing(next(l for l in lines if l.startswith(CHAIN_BULLET)), (PLAN_NAME_NOT_CHAINED,)), [])


# The two forms the review entry accepts after `--chain`, and the rule of its two config-failure sites.
REVIEW_FORMS = "The `--chain` value is the chain id or the state file path"
REVIEW_PATH_RULE = "Give `--run` the `--chain` value when it is the state file path, because no config loads."
REVIEW_ID_RULE = "When it is a bare chain id, the script prints one error line: print it and end the turn."


class ReviewChainFormTests(unittest.TestCase):
    """The review entry takes the chain id or the state file path, on a line with the chain condition."""

    def test_the_entry_names_both_forms_on_its_condition_line(self):
        entry = next(line for line in _lines(REVIEW) if line.startswith(REVIEW_ENTRY_PREFIX))
        self.assertEqual(_missing(entry, (REVIEW_CONDITION, REVIEW_FORMS)), [])
        self.assertEqual(_missing(entry.replace(REVIEW_FORMS, ""), (REVIEW_FORMS,)), [REVIEW_FORMS])

    def test_each_config_failure_site_passes_a_path_and_ends_on_an_id(self):
        lines = _lines(REVIEW)
        for prefix in REVIEW_CRITICAL_SITES:
            with self.subTest(site=prefix.strip()[:40]):
                site = next(line for line in lines if line.startswith(prefix))
                self.assertEqual(_missing(site, (REVIEW_CONDITION, REVIEW_PATH_RULE, REVIEW_ID_RULE)), [])

    def test_the_re_entry_command_names_both_forms(self):
        reference = _section(_read(CHAIN_REFERENCE), "Stage Machine")
        self.assertIn("The hooks module passes the state file path instead, as `/planwise review --chain <state file path>`, "
                      "with the chain id as the fallback for a path that holds whitespace or a quote.", reference)
        line = next(l for l in _lines(CHAIN) if l.startswith("On re-entry with `--auto-resume <chain id>`"))
        self.assertIn(REENTRY_REVIEW + ", the form the hooks module passes, or with the chain id in place of the path "
                      "when the path holds whitespace or a quote", line)


DECISIONS_SCRIPT = PLUGIN / "scripts" / "plan_decisions.py"
AUTO_RUN_REFERENCE = PLUGIN / "references" / "auto-run.md"
POLICY = PLUGIN / "references" / "auto-mode-policy.md"

# The subcommands of plan_decisions.py that a chain turn needs.
LEDGER_SUBCOMMANDS = {"apply", "assume", "list", "park", "withdraw"}

# The critical rows of the stop table that report no question: the start of the event, and the text with its literal.
STOPS_WITHOUT_A_QUESTION = (
    ("Build exit 2 or 3", "--reason build-failed "),
    ("The requirements copy of another plan stands under this plan's name, or a lock", "--reason other "),
    ("`plan_decisions.py` refuses a record a second time", "--reason other "),
    ("Session BLOCKED or PARTIAL after one re-dispatch", "--reason other "),
    ("`auto_run.py --init` refuses the hand-off", "records `other`"),
)

NEW_ANSWER_LABEL = "**A `New answer` block.**"
REJECTED_LABEL = "**A `Rejected gate` line.**"


def _subsection(text: str, heading: str) -> str:
    """The body of one `### ` heading, up to the next heading of its level or above."""
    match = re.search(rf"(?ms)^### {re.escape(heading)}\r?$(.*?)(?=^###? |\Z)", text)
    if match is None:
        raise AssertionError(f"heading {heading!r} is missing")
    return match.group(1)


def _line_of(text: str, prefix: str) -> str:
    """The one line of the text that starts with the prefix."""
    found = [line for line in text.splitlines() if line.startswith(prefix)]
    if len(found) != 1:
        raise AssertionError(f"{len(found)} lines start with {prefix!r}, expected 1")
    return found[0]


def _split_at(text: str, label: str) -> tuple:
    """The text before and after a label that stands once."""
    parts = text.split(label)
    if len(parts) != 2:
        raise AssertionError(f"{label!r} stands {len(parts) - 1} times, expected 1")
    return parts[0], parts[1]


def _first_out_of_order(text: str, needles: tuple):
    """The first needle that does not stand after the ones before it, or None."""
    at = 0
    for needle in needles:
        found = text.find(needle, at)
        if found < 0:
            return needle
        at = found + len(needle)
    return None


class ChainDecisionTests(unittest.TestCase):
    """How a chain turn settles a question, parks a gate, applies an answer and stops."""

    def _rows(self) -> list:
        return [line for line in _section(_read(CHAIN), "Stops").splitlines() if line.startswith("| ")]

    def _row(self, needle: str) -> str:
        found = [row for row in self._rows() if needle in row]
        self.assertEqual(len(found), 1, f"{needle!r} stands in {len(found)} rows of the stop table")
        return found[0]

    def test_decisions_order_of_classification(self):
        rules = _section(_read(CHAIN), "Rules of Every Chain Turn")
        order = ("do-the-hard-things.md", 'heading "Real User Gates"', "plan_decisions.py assume", "plan_decisions.py park")
        self.assertEqual(_missing(rules, order), [])
        self.assertEqual(sorted(order, key=rules.index), list(order), "the first mentions are out of order")

    def test_decisions_ledger_commands_are_script_subcommands(self):
        done = subprocess.run([sys.executable, "-B", str(DECISIONS_SCRIPT), "--help"],
                              capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        listed = set(re.findall(r"(?m)^ {4}([a-z]+) {2,}\S", done.stdout))
        named = set(re.findall(r"plan_decisions\.py ([^\s`]+)", _read(CHAIN))) - {"<subcommand>"}
        self.assertLessEqual(LEDGER_SUBCOMMANDS, named)
        self.assertEqual(named - listed, set())

    def test_decisions_stops_without_a_question_keep_their_literal(self):
        for event, literal in STOPS_WITHOUT_A_QUESTION:
            with self.subTest(event=event):
                row = self._row(f"| {event}")
                self.assertIn("| critical |", row)
                self.assertIn(literal, row)
                self.assertNotIn("Decisions: stop", row)

    def test_decisions_parked_stop_and_the_rows_of_the_value_stop(self):
        commands = [c for c in _chain_commands(_read(CHAIN)) if "--reason parked-gates" in c]
        self.assertTrue(commands, "no stop command with the reason parked-gates")
        for command in commands:
            with self.subTest(command=command):
                self.assertIn("--parked <D ids>", command)
        for literal in ("critical-question", "`needs-user`"):
            with self.subTest(literal=literal):
                self.assertIn("`Decisions: stop`", self._row(literal))
        text = _read(CHAIN)
        self.assertIn("--plan-name", _line_of(text, "- `registration: unknown`"))
        stops = _section(text, "Stops")
        after_table = stops[stops.index(self._rows()[-1]) + len(self._rows()[-1]):]
        self.assertIn("--plan-name", after_table)

    def test_decisions_ledger_is_committed(self):
        text = _read(CHAIN)
        final = _line_of(_section(text, "Final Boundary"), "2. **Commit in a worktree.**")
        self.assertEqual(_missing(final, ("decision ledger", "{plans_dir}/Plan-Decisions/<plan name>.json")), [])
        self.assertIn("decision ledger", _line_of(_section(text, "Fix Turn"), "3. When the chain runs in a git worktree"))

    def test_decisions_new_answers_and_rejected_gates(self):
        text = _read(CHAIN)
        before, after = _split_at(_subsection(text, "New Answers"), REJECTED_LABEL)
        self.assertIsNone(_first_out_of_order(after, ("plan_decisions.py list", "plan_decisions.py withdraw", "final message")))
        self.assertIsNone(_first_out_of_order(
            before, ("New answer: D4 (gate, rejected)", "RATIFIED", "REJECTED", "plan_decisions.py apply")))
        fix = _section(text, "Fix Turn")
        self.assertIn("rejected gate", _line_of(fix, "1. "))
        skip = [sentence for sentence in _sentences(fix) if sentence.endswith("skip the rebuild.")]
        self.assertEqual(len(skip), 1)
        self.assertIn("rejected gate", skip[0])

    def test_decisions_folder_of_the_work(self):
        text = _read(CHAIN)
        rules = _section(text, "Rules of Every Chain Turn")
        folder = _split_at(rules, "**The folder of the work.**")[1].split("### Settle or Park")[0]
        bullets = [line for line in folder.splitlines() if line.startswith("- ")]
        self.assertEqual(len(bullets), 3)
        for bullet, command in zip(bullets, ("--resume", "--status --run", "--boundary")):
            with self.subTest(command=command):
                self.assertIn(command, bullet)
        self.assertEqual(_missing(folder, ("Checkout:", "work-in-other-checkout", "stands in no linked worktree",
                                           '`references/auto-run.md` heading "The Checkout of a Run"')), [])
        self.assertEqual([c for c in _chain_commands(text) if "--here" in c], [])

    def test_decisions_one_record_and_a_refused_tool_call(self):
        settle = _subsection(_read(CHAIN), "Settle or Park")
        once = [s for s in _sentences(_line_of(settle, "- **One record for each question.**")) if "never asked again" in s]
        self.assertEqual(len(once), 1, "the bullet does not say that a rejected question is never asked again")
        self.assertEqual(_missing(once[0], ("rejected", "`withdrawn`")), [])
        refused = _line_of(settle, "- **A refused tool call.**")
        self.assertEqual(_missing(refused, ("never settles it", "park", "class `permission`", "`refused_tool_call`")), [])
        self.assertEqual(_missing(refused, ("the current stage itself needs", "is a stop")), [])

    def test_decisions_the_design_turn_never_works_without_the_typed_request(self):
        # After a refused save and a refused stop, the hooks module still starts the design turn from the state file.
        design = _section(_read(CHAIN), "Design Turn")
        rule = _split_at(design, "**The typed request.**")[1].split("**Branch 1:")[0]
        self.assertEqual(_missing(rule.splitlines()[0], ("`registration: not run` or `unknown`", "first line that applies")), [])
        cases = [line for line in rule.splitlines() if re.match(r"[0-9]\. ", line)]
        wanted = (("review file of this chain waits", "say so in the final message"),
                  ("`{chain id}-request.md`", "in the checkout that holds the chain state"),
                  ("word for word", "Save it there now", "`--request-file -`"),
                  ("In every other case", "stop the chain with reason `other`", "start a new chain with the same request"))
        self.assertEqual(len(cases), len(wanted))
        for case, parts in zip(cases, wanted, strict=True):
            with self.subTest(case=case[:40]):
                self.assertEqual(_missing(case, parts), [])
        # The design turn can follow a compaction with the release review off too, so the save never depends on it.
        save = _line_of(_section(_read(CHAIN), "Start Turn"), "6. **Save the request.**")
        self.assertEqual(_missing(save, ("Never skip this item.", "`design-file`", "with the path")), [])
        self.assertIn("unless it holds only the path of a `design-file`", _line_of(design, "| The request file that the Start Turn saved"))

    def test_decisions_a_refused_call_in_the_start_turn_stops_the_chain(self):
        start = _line_of(_section(_read(CHAIN), "Start Turn"), "**A refused tool call.**")
        wanted = ("Park nothing", "Before `--init`", "`plan_chain.py --stop --run <chain id> --reason other", "marker",
                  "is refused too", "start the chain again with the same request", 'heading "Design Turn"')
        self.assertEqual(_missing(start, wanted), [])

    def test_decisions_a_refused_call_stops_the_stage_or_parks_the_task(self):
        needs_stage = "| A refused tool call with no other route, which the current stage needs |"
        needs_task = "| A refused tool call with no other route, which only a task of the plan needs |"
        stops = _section(_read(CHAIN), "Stops")
        self.assertEqual(_missing(_line_of(stops, needs_stage), (
            "| critical |", "--reason other", "the allow rule", "do not try it again", "with no marker")), [])
        self.assertEqual(_missing(_line_of(stops, needs_task), ("| decision |", "Settle or Park", "`Decisions: stop`")), [])
        table = _section(_read(CHAIN_REFERENCE), "Dispositions")
        self.assertEqual(_missing(_line_of(table, needs_stage), ("`other`", "the allow rule", "Before `--init`")), [])
        self.assertEqual(_missing(_line_of(table, needs_task), ("Park it", "reads `stop`", "`other`")), [])

    def test_decisions_ledger_lines_stand_above_the_marker(self):
        before, after = _split_at(_line_of(_read(CHAIN), "2. **The marker"), "Above it")
        self.assertIn("write nothing after it", before)
        self.assertEqual(_missing(after, ("parked or rejected gate", "assumed decision", "answer", "`Answer:`", "`Ledger:`")), [])

    def test_decisions_author_turn_and_the_abbreviation(self):
        text = _read(CHAIN)
        author = _section(text, "Author Turn")
        first = _line_of(author, "1. **First sprint only.**")
        self.assertIsNone(_first_out_of_order(first, (
            "each open gate", "block `plan`", "first park the question again with the ids",
            "then retire the old gate with `plan_decisions.py withdraw`")))
        every = _line_of(author, "2. **Every sprint.**")
        self.assertEqual(_missing(every, ("D id", "`## Decisions`", "reset `## Open Questions` to `none`",
                                          "dispatch the `plan-author` that returned it again")), [])
        step = _line_of(_section(text, "Start Turn"), "4. **Derive the plan name and the abbreviation**")
        self.assertIsNone(_first_out_of_order(step, ("Check the abbreviation", "When it is taken, derive another free one.")))

    def test_decisions_gate_that_names_nothing_is_parked_again_before_it_is_retired(self):
        line = _line_of(_subsection(_read(CHAIN), "Settle or Park"), "- **A gate that names nothing.**")
        self.assertIsNone(_first_out_of_order(line, (
            "`gate-names-no-task`", "first park the question again with ids of the plan",
            "or with the block `plan` when its work left the plan",
            "then retire the old gate with `plan_decisions.py withdraw`", "run the same boundary again")))

    def test_decisions_review_passes_only_the_ids_that_still_wait(self):
        settle = _subsection(_read(CHAIN), "Settle or Park")
        line = _line_of(settle, "- **The ids of a review.**")
        self.assertIsNone(_first_out_of_order(line, (
            "plan_decisions.py list", "before the review boundary", "`--parked`", "still open or rejected",
            "still refuses an id", "run `list` again and repeat the boundary without that id", "`findings`", "`clean`")))
        bullets = [text for text in settle.splitlines() if text.startswith("- ")]
        self.assertTrue(bullets[bullets.index(line) - 1].startswith("- **A gate that names nothing.**"))

    def test_decisions_lost_ledger_ends_the_turn_and_first_stops_a_live_chain(self):
        settle = _subsection(_read(CHAIN), "Settle or Park")
        line = _line_of(settle, "- **A lost ledger.**")
        self.assertIsNone(_first_out_of_order(line, (
            "`gate-not-in-ledger`", "Never go on without it", "live stage", "first stop the chain with reason `other`",
            "`--detail`", "end the turn", "only a person")))
        bullets = [text for text in settle.splitlines() if text.startswith("- ")]
        self.assertTrue(bullets[bullets.index(line) - 1].startswith("- **The ids of a review.**"))

    def test_decisions_reference_names_the_ledger_that_here_brings(self):
        reference = _read(CHAIN_REFERENCE)
        here = _line_of(_subsection(reference, "The Checkout of a Chain"), "- **`--resume --here`**")
        self.assertEqual(_missing(here, ("`Decision ledger copied to <path>`", "diverged")), [])
        self.assertIn('f"Decision ledger copied to {', _script_text())
        for action in ("--boundary", "--resume"):
            with self.subTest(action=action):
                self.assertIn("`gate-not-in-ledger`", _line_of(_section(reference, "Script Interface"), f"| `{action}` |"))

    def test_decisions_unreadable_ledger_stops_a_live_chain(self):
        line = _line_of(_section(_read(CHAIN), "Rules of Every Chain Turn"), "4. **One command.**")
        self.assertIsNone(_first_out_of_order(line, (
            "Exit 2", "`ledger_error`", "live stage", "reason `other`", "every other case", "end the turn")))

    def test_decisions_value_stop_covers_every_question_with_no_default(self):
        for path in (CHAIN, CHAIN_REFERENCE, POLICY):
            with self.subTest(file=path.name):
                self.assertNotIn("scope, architecture or an invariant", _read(path))
        rows = {value: self._row(f"| Any other open question, with `Decisions: {value}` |") for value in ("recommend", "stop")}
        self.assertIn("| decision |", rows["recommend"])
        self.assertIn("--reason critical-question ", rows["stop"])
        self.assertIn("With `Decisions: stop`, every question with no documented default stops the chain",
                      _subsection(_read(CHAIN), "Settle or Park"))

    def test_decisions_replies_that_allow_nothing(self):
        text = _read(CHAIN)
        settle = _subsection(text, "Settle or Park")
        exit_1 = _split_at(settle, "Exit 1 is a refusal")[1].split("Exit 2 means")[0]
        self.assertIsNone(_first_out_of_order(exit_1, ("repair it and run the command once more", "second refusal", "reason `other`")))
        before, after = _split_at(_subsection(text, "New Answers"), NEW_ANSWER_LABEL)
        self.assertEqual(_missing(before, ("answer of", "not applied:", "postpones", "refuses", "`OPEN`", "`apply`")), [])
        for site, line in (("postponed gate", _line_of(before, "- **It postpones.**")), ("stale decision", _line_of(after, "4. An overturned"))):
            with self.subTest(site=site):
                self.assertIsNone(_first_out_of_order(line, ("`Decisions: stop`", "`critical-question`")))

    def test_decisions_reference_names_the_stops_the_refusals_and_the_keys(self):
        reference = _read(CHAIN_REFERENCE)
        table = _section(reference, "Stop Conditions")
        literals = _script_stop_literals()
        self.assertIn("parked-gates", literals)
        for literal in sorted(literals):
            with self.subTest(literal=literal):
                self.assertTrue(_line_of(table, f"| `{literal}` |"))
        refusals = set(re.findall(r'(?m)^REFUSE_[A-Z_]+ = "([a-z-]+)"', _script_text()))
        self.assertIn("gate-names-no-task", refusals)
        # These refusals are constants of auto_run.py, so their literals stand here.
        self.assertIn("work-in-other-checkout", _script_text())
        spans = [f"`{refusal}`" for refusal in sorted(refusals | {"work-in-other-checkout", "gate-not-in-ledger"})]
        self.assertEqual(_missing(reference, (*spans, "`review.parked`", "`stop.gates`", "holds: plan")), [])
        for flag in ("--parked", "--plan-name"):
            with self.subTest(flag=flag):
                self.assertRegex(reference, rf"`{flag}[ `]")

    def test_decisions_reference_holds_the_checkout_of_a_chain(self):
        reference = _read(CHAIN_REFERENCE)
        self.assertEqual(len(re.findall(r"(?m)^### The Checkout of a Chain\r?$", reference)), 1)
        checkout = _subsection(_section(reference, "Script Interface"), "The Checkout of a Chain")
        self.assertEqual(_missing(checkout, ("`checkout`", "`Checkout: <path>`", "`work-in-other-checkout`", "`--resume --here`",
                                             '[auto-run.md](auto-run.md) heading "The Checkout of a Run"')), [])
        self.assertTrue(_section(_read(AUTO_RUN_REFERENCE), "The Checkout of a Run").strip())
        self.assertTrue(_line_of(_section(reference, "State File"), "| `checkout` |"))
        self.assertEqual(_missing(_script_text(), ("Checkout:", "--here")), [])

    def test_decisions_policy_rows_name_both_values_of_the_key(self):
        policy = _read(POLICY)
        for name in ("Open question with a documented default (plan authoring, plan chain)", "Review fix pass"):
            with self.subTest(row=name):
                row = _line_of(policy, f"| {name}")
                self.assertIsNone(_first_out_of_order(row, ("`context.auto_run_decisions` reads `recommend`", "reads `stop`")))
        self.assertNotIn("critical-question", _line_of(policy, "| Plan name (plan.md Step 0, plan chain) |"))

    def _assert_fails_without(self, check, line: str, named: str):
        """The check holds on the real line, and fails once the named text is removed."""
        self.assertTrue(check(line), "the check fails on the real line")
        bad = line.replace(named, "")
        self.assertNotEqual(bad, line, "the known-bad arm removed nothing")
        self.assertFalse(check(bad), f"the check passes without {named!r}")

    def test_decisions_review_settles_or_parks_before_the_boundary(self):
        def check(line):
            needles = ('heading "Settle or Park"', "plan_chain.py --boundary")
            return _first_out_of_order(line, needles) is None and "--parked <D ids>" in line

        line = _line_of(_read(REVIEW), REVIEW_EXIT_PREFIX)
        for named in ('heading "Settle or Park"', "--parked <D ids>"):
            with self.subTest(named=named):
                self._assert_fails_without(check, line, named)

    def test_decisions_review_needs_user_applies_with_the_value_stop_only(self):
        order = ("`Decisions: stop`", "`needs-user`, which stops the chain with `review-needs-user`")

        def check(line):
            return any(_first_out_of_order(sentence, order) is None for sentence in _sentences(line))

        line = _line_of(_read(REVIEW), REVIEW_EXIT_PREFIX)
        for named in order:
            with self.subTest(named=named):
                self._assert_fails_without(check, line, named)

    def test_decisions_review_maps_the_three_verdicts_in_order(self):
        needs_user = "`needs-user`, which stops the chain with `review-needs-user`"
        approved = "APPROVED with nothing settled is `clean`"
        start = "Else NEEDS_FIXES or a settled finding is `findings`"
        end = "else `clean`."

        def check(line):
            sentences = list(_sentences(line))
            found = [[i for i, s in enumerate(sentences) if needs_user in s],
                     [i for i, s in enumerate(sentences) if approved in s],
                     [i for i, s in enumerate(sentences) if s.startswith(start) and s.endswith(end)]]
            return all(len(hits) == 1 for hits in found) and found[0] < found[1] < found[2]

        line = _line_of(_read(REVIEW), REVIEW_EXIT_PREFIX)
        for named in (needs_user, approved, start, end):
            with self.subTest(named=named):
                self._assert_fails_without(check, line, named)

    def test_decisions_review_writes_a_status_that_the_auto_run_accepts(self):
        proceeds = _line_of(_read(HANDLERS / "run.md"), "- If `READY_TO_EXECUTE`").split(" -- proceed")[0]
        self.assertIn("`REVIEWED`", proceeds)
        self.assertNotIn("NEEDS_FIXES", proceeds)
        named = "writes `REVIEWED` for `clean`"

        def check(line):
            return _first_out_of_order(line, (FINDINGS_SKIP, named)) is None

        self._assert_fails_without(check, _line_of(_read(REVIEW), REVIEW_EXIT_PREFIX), named)

    def test_decisions_review_resolves_check_records_no_verdict(self):
        pointer = ("In a plan chain, a closed item or an existing deliverable needs a user decision: "
                   "see item 7 of Post-Report Actions.")

        def check(line):
            return pointer in line and "needs-user" not in line

        line = _line_of(_read(REVIEW), "     The review continues after a finding.")
        self._assert_fails_without(check, line, "see item 7 of Post-Report Actions")


if __name__ == "__main__":
    unittest.main()
