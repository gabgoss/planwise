#!/usr/bin/env python3
"""Contract pins for the three scaffolding agents.

The orchestrator hands a sprint to the extractor, the extractor's status block
feeds the scaffolder, and the harmonizer grades the whole pass. The agents are
prose, so the field names one party writes and the next reads can drift apart
with no error. These tests pin the model and effort values, the prohibitions
every agent states in words, the status-block fields, the handoff fields each
agent reads, the template headings the scaffolder carries, and the gate the
harmonizer names. PlanAuthorContractTests pins the plan-author agent's bodies-file
contract the same way, because the plan handler reads its status block.

Test-only override: the environment variable PLANWISE_TEST_AGENTS_DIR
redirects ONLY the agents directory, so a mutation run reads a scratch copy.
It is unset in a normal run, and the default run reads the real agents folder.
The templates are always read from their real path. The status-block fields
and the handoff fields live in literal tables in this file, so no run skips them.

Run with:  python -m pytest tests/test_scaffolding_agents.py -q
"""

import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import lint_execution_input as lint_ei
import lint_execution_input_plan as lint_plan
import markdown_parser
import scaffold_render

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
AGENTS = Path(os.environ.get("PLANWISE_TEST_AGENTS_DIR") or PLUGIN / "agents")
TEMPLATES = PLUGIN / "templates"

EXTRACTOR = AGENTS / "ei-extractor.md"
SCAFFOLDER = AGENTS / "sprint-scaffolder.md"
HARMONIZER = AGENTS / "scaffold-harmonizer.md"
PLAN_AUTHOR = AGENTS / "plan-author.md"
ALL_AGENTS = [EXTRACTOR, SCAFFOLDER, HARMONIZER]
HANDLER = PLUGIN / "handlers" / "plan-scaffolding.md"
# The fan-out path: its dispatch shapes and agent gates.
FAN_OUT = PLUGIN / "handlers" / "plan-scaffolding-Part-2-FanOut.md"

# agent file -> (model, effort)
PINNED = {
    EXTRACTOR: ("opus", "high"),
    SCAFFOLDER: ("opus", "high"),
    HARMONIZER: ("sonnet", "medium"),
}

TEMPLATE_FILES = ("orchestration.md", "sprint-plan.md", "recovery.md", "task-file.md")

# frozen-contract: no skip guard may enter this file. tests/test_outer_repo_reads.py checks it.
# These tables pin the scaffolding pipeline's handoff contract. A change to an
# agent's status block or inputs updates them in the same commit.
STATUS_FIELDS = {
    EXTRACTOR: (
        "TASK_STATUS", "TASK_ID", "OUTPUT_FILES", "LINES_PRODUCED", "EI_SECTION_MAP", "SOURCE_TOKENS",
        "REFERENCE_TOKENS", "EI_TOKENS", "DEFERRED_TOKENS", "RETENTION_PCT", "EMPTY_SECTIONS", "OPEN_QUESTIONS",
        "KEY_FINDINGS", "ISSUES",
    ),
    SCAFFOLDER: (
        "TASK_STATUS", "TASK_ID", "OUTPUT_FILES", "LINES_PRODUCED", "FILL_REMAINING", "STRAY_H2",
        "SPAN_ROWS_REPOINTED", "PRE_EDIT_CONTRADICTIONS", "OPEN_QUESTIONS", "KEY_FINDINGS", "ISSUES",
    ),
    HARMONIZER: (
        "TASK_STATUS", "TASK_ID", "OUTPUT_FILES", "LINES_PRODUCED", "DEVIATIONS_BEFORE",
        "DEVIATIONS_AFTER", "EDITS_APPLIED", "STRAY_H2", "FILL_REMAINING", "KEY_FINDINGS", "ISSUES",
    ),
}

# (field, agent whose file must name it): one pair per field an agent reads.
AGENT_READS = (
    ("plugin_root", EXTRACTOR),
    ("plugin_root", SCAFFOLDER),
    ("plugin_root", HARMONIZER),
    ("planwise_root", SCAFFOLDER),
    ("abbrev", EXTRACTOR),
    ("abbrev", SCAFFOLDER),
    ("abbrev", HARMONIZER),
    ("sprint_id", EXTRACTOR),
    ("sprint_id", SCAFFOLDER),
    ("sprint_folder", EXTRACTOR),
    ("sprint_folder", SCAFFOLDER),
    ("meta_root", EXTRACTOR),
    ("plan_root", HARMONIZER),
    ("sprint_ids", HARMONIZER),
    ("spec_path", EXTRACTOR),
    ("spec_path", SCAFFOLDER),
    ("source_map", EXTRACTOR),
    ("ei_sections", EXTRACTOR),
    ("answers", EXTRACTOR),
    ("deferred_targets", EXTRACTOR),
    ("ei_paths", SCAFFOLDER),
    ("ei_section_map", SCAFFOLDER),
    ("write_set", SCAFFOLDER),
    ("cross_sprint_markers", SCAFFOLDER),
    ("contract_keys", SCAFFOLDER),
    ("naming_scheme", SCAFFOLDER),
    ("lessons_dir", SCAFFOLDER),
    ("EI_SECTION_MAP", SCAFFOLDER),
)

# Every Execution Input lint rule, classified by the agent whose output it grades.
# A rule added to the lint fails test_every_lint_rule_is_classified until it is
# classified here. Every owner of a rule names it, in backticks, in its own file.
# A rule whose sites span the EI and the plan files has two owners.
OWNED_LINT_RULES = {
    "cross-tier-note": (EXTRACTOR,),
    "cross-tier-propagation": (EXTRACTOR,),
    "retention-threshold": (EXTRACTOR,),
    "header-counters": (EXTRACTOR,),
    "cross-sprint-touch": (SCAFFOLDER,),
}
RULE_OWNERS = {
    "severity-vocabulary": (EXTRACTOR,),
    "four-site-caveat": (EXTRACTOR, SCAFFOLDER),
    "hedge-preservation": (EXTRACTOR,),
    "spec-citation-pair": (EXTRACTOR,),
    "repoint-cluster": (EXTRACTOR,),
    "repair-covers-verify": (EXTRACTOR,),
    "retention-band-class": (SCAFFOLDER,),
    "threshold-alignment": (SCAFFOLDER,),
    "count-claim": (SCAFFOLDER,),
    "token-reconciliation": (SCAFFOLDER,),
    "verbatim-line-range": (SCAFFOLDER,),
    "size-band-derivation": (SCAFFOLDER,),
    "pre-extraction-step": (SCAFFOLDER,),
}
RULES_OUT_OF_SCOPE = {
    "body-citation-presence": "grades the Consolidated Context parts a discovery consolidation writes; "
    "the extractor only reads them and the scaffolder never does",
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _frontmatter_keys(path: Path) -> dict:
    """Return the top-level `key: value` pairs of the YAML frontmatter block.

    Comment lines are skipped. A folded or literal block (`key: >` or `key: |`)
    takes its indented continuation lines, joined by single spaces.
    """
    lines = _read(path).splitlines()
    assert lines and lines[0].strip() == "---", f"{path.name} has no frontmatter"
    keys = {}
    block_key = None
    for line in lines[1:]:
        if line.strip() == "---":
            return keys
        if line.lstrip().startswith("#"):
            continue
        if line[:1].isspace():
            if block_key is not None and line.strip():
                keys[block_key] = f"{keys[block_key]} {line.strip()}".strip()
            continue
        block_key = None
        if ":" in line:
            key, _, value = line.partition(":")
            key, value = key.strip(), value.strip()
            if value[:1] in (">", "|"):
                block_key, value = key, ""
            keys[key] = value
    raise AssertionError(f"{path.name} frontmatter is not closed")


def _tool_list(value: str) -> list:
    """Split a frontmatter tool line such as `Read, Write, Glob` into names."""
    return [name.strip() for name in value.split(",") if name.strip()]


def _section(text: str, heading: str) -> str:
    """Return the body under `heading` up to the next heading of the same or higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = text.splitlines()
    for start, line in enumerate(lines):
        if line.rstrip() == heading:
            break
    else:
        raise AssertionError(f"heading {heading!r} not found")
    body = []
    for line in lines[start + 1:]:
        stripped = line.lstrip("#")
        line_level = len(line) - len(stripped)
        if 0 < line_level <= level and stripped.startswith(" "):
            break
        body.append(line)
    return "\n".join(body)


def _h2_set(text: str) -> set:
    """Return every `## ` heading line of `text`, with a trailing marker comment stripped."""
    found = set()
    for line in text.splitlines():
        if line.startswith("## "):
            found.add(re.sub(r"\s*<!--.*?-->\s*$", "", line).strip())
    return found


# The task-template headings under these conditions hold only for spec version 2, and the scaffolder writes version 1.
VERSION_2_H3_CONDITIONS = ("claims has any", "rules has any")


def _h3_set(text: str) -> set:
    """Return every `### ` heading line of `text` that is outside a fence and holds no `{`
    placeholder, with its marker comment stripped. A heading under one of
    VERSION_2_H3_CONDITIONS is left out. A template nests an info-string fence in a
    bare one, so the plugin's stack-based fence reader decides what is fenced."""
    lines = text.splitlines()
    fenced = markdown_parser.fenced_lines(lines)
    headings = {scaffold_render.norm_heading(line) for i, line in enumerate(lines)
                if i not in fenced and line.startswith("### ")
                and not any(f"<!-- REQUIRED when: {c} -->" in line for c in VERSION_2_H3_CONDITIONS)}
    return {heading for heading in headings if "{" not in heading}


def _title_section(agent_text: str, template: str) -> str:
    """The agent's text from the `### ` title of `template` to the next heading outside a fence.
    A template's H2 lists may be two fences: the Recovery list and the sections after its body."""
    title = re.search(rf"(?m)^### [^\n]*`templates/{re.escape(template)}`$", agent_text)
    assert title, f"no heading list title ends at `templates/{template}`"
    lines = agent_text[title.end():].splitlines()
    fenced = markdown_parser.fenced_lines(lines)
    end = next((i for i, line in enumerate(lines) if i not in fenced and re.match(r"#{2,3} ", line)), len(lines))
    return "\n".join(lines[:end])


def _heading_list(agent_text: str, template: str) -> str:
    """Return the fenced heading list under the agent's `### ` title for `template`. The title
    ends at the template path, so it holds no hand-typed line count."""
    title = re.search(rf"(?m)^### [^\n]*`templates/{re.escape(template)}`$", agent_text)
    assert title, f"no heading list title ends at `templates/{template}`"
    return agent_text[title.end():].split("```")[1]


class ScaffoldingAgentContractTests(unittest.TestCase):
    def test_pinned_model_and_effort_per_agent(self):
        for path, (model, effort) in PINNED.items():
            keys = _frontmatter_keys(path)
            with self.subTest(agent=path.name):
                self.assertEqual(keys.get("model"), model)
                self.assertEqual(keys.get("effort"), effort)
                self.assertNotIn("background", keys)
                self.assertTrue(keys.get("description"), "folded description parsed empty")

    def test_no_agent_names_the_question_tool_or_plan_mode(self):
        for path in ALL_AGENTS:
            text = _read(path)
            for literal in ("AskUserQuestion", "EnterPlanMode"):
                with self.subTest(agent=path.name, literal=literal):
                    self.assertNotIn(literal, text)

    def test_status_block_fields(self):
        for path, fields in STATUS_FIELDS.items():
            status_block = _section(_read(path), "## Status Block")
            for field in fields:
                with self.subTest(agent=path.name, field=field):
                    self.assertRegex(status_block, rf"(?m)^{field}:")

    def test_handoff_fields_named_by_reader(self):
        for field, path in AGENT_READS:
            with self.subTest(agent=path.name, field=field):
                self.assertRegex(_read(path), re.compile(re.escape(field), re.IGNORECASE))

    def test_scaffolder_carries_template_headers(self):
        """Each template's H2 stands in that template's own section of the agent."""
        agent = _read(SCAFFOLDER)
        for name in TEMPLATE_FILES:
            wanted = _h2_set(_read(TEMPLATES / name))
            carried = _h2_set(_title_section(agent, name))
            self.assertTrue(wanted, f"{name} yielded no headings")
            for heading in sorted(wanted):
                with self.subTest(template=name, heading=heading):
                    self.assertIn(heading, carried)

    def test_h2_parity_reports_a_heading_only_another_list_holds(self):
        """Control: an H2 two templates share, removed from one list, is missing for that template."""
        agent = _read(SCAFFOLDER)
        first, second = "task-file.md", "sprint-plan.md"
        shared = sorted(_h2_set(_title_section(agent, first)) & _h2_set(_title_section(agent, second)))
        self.assertTrue(shared, f"{first} and {second} share no H2")
        section = _title_section(agent, first)
        line = next(ln for ln in section.splitlines() if _h2_set(ln) == {shared[0]})
        planted = agent.replace(section, section.replace(line + "\n", "", 1))
        self.assertNotIn(shared[0], _h2_set(_title_section(planted, first)))
        self.assertIn(shared[0], _h2_set(planted))

    def test_scaffolder_carries_template_h3_headers(self):
        """Each template body's H3 stands in that template's own heading list."""
        agent = _read(SCAFFOLDER)
        seen = 0
        for name in TEMPLATE_FILES:
            wanted = _h3_set(scaffold_render.extract_body(TEMPLATES / name))
            seen += len(wanted)
            missing = wanted - set(map(scaffold_render.norm_heading, _heading_list(agent, name).splitlines()))
            with self.subTest(template=name):
                self.assertEqual(sorted(missing), [])
        self.assertTrue(seen, "the templates yielded no H3 headings")

    def test_h3_parity_reports_a_planted_heading(self):
        """Control: an H3 the agent lacks is reported, and one inside a fence or with a
        placeholder is not."""
        body = scaffold_render.extract_body(TEMPLATES / "task-file.md")
        # This heading follows the nested fence, where a reader without a fence stack loses it.
        self.assertTrue(any(h.startswith("### Cross-Sprint Prerequisite Grep Gate") for h in _h3_set(body)))
        planted =f"{body}\n### Planted Heading <!-- CONDITIONAL -->\n### {{Placeholder}}\n```\n### Planted In A Fence\n```"
        carried = set(map(scaffold_render.norm_heading, _heading_list(_read(SCAFFOLDER), "task-file.md").splitlines()))
        self.assertEqual(_h3_set(planted) - carried, {"### Planted Heading"})

    def test_h3_parity_leaves_out_the_two_version_2_headings_only(self):
        body = scaffold_render.extract_body(TEMPLATES / "task-file.md")
        unmarked = re.sub(r"<!-- REQUIRED when: (?:claims|rules) has any -->", "", body)
        self.assertEqual(_h3_set(unmarked) - _h3_set(body), {"### Claims", "### Rules of the Repositories"})

    def test_scaffolder_checklist_matches_template(self):
        """The scaffolder says it carries the Post-Session Checklist verbatim. Its items equal the
        items that the template keeps for spec version 1, in order and without the mark at the end."""

        def items(text: str) -> list:
            return [scaffold_render.norm_heading(line) for line in text.splitlines() if line.startswith("- [ ] **")]

        fence = _read(SCAFFOLDER).split("carries these six items verbatim", 1)[1].split("```")[1]
        section = _section(_read(TEMPLATES / "orchestration.md"), "## Post-Session Checklist <!-- REQUIRED -->")
        self.assertEqual(len(items(section)), 6)
        self.assertEqual(items(fence), items(section))

    def test_extractor_and_template_carry_the_retention_header_line(self):
        """Lint rule retention-threshold reads a `Retention:` line from Part 1 and warns when it
        is absent. The extractor and the template both carry the line, and the line, filled with
        a figure, is one the lint's own pattern reads."""
        line = "**Retention:** {RETENTION_PCT}%"
        filled = line.replace("{RETENTION_PCT}", "96.4")
        self.assertTrue(lint_ei.RETENTION_RE.match(filled), "the stated form is not one the lint reads")
        self.assertEqual(lint_ei.RETENTION_RE.match(filled)["value"], "96.4")
        sources = {
            "extractor": _read(EXTRACTOR),
            "template": _read(TEMPLATES / "execution-input.md"),
            "inline path": _read(PLUGIN / "handlers" / "plan-scaffolding.md"),
        }
        for name in ("extractor", "template"):
            with self.subTest(source=name):
                self.assertIn(line, sources[name].splitlines())
        # Both paths have the line in place before they measure. A line added afterwards would
        # leave the `Extracted:` figure short, and lint rule header-counters would warn.
        literal = "`**Retention:** {RETENTION_PCT}%`"
        reconcile = _section(sources["extractor"], "## Step 3: RECONCILE")
        self.assertIn(literal, reconcile)
        self.assertLess(reconcile.index(literal), reconcile.index('/scripts/measure_files.py"'))
        step = next(row for row in sources["inline path"].splitlines() if row.startswith("6a. "))
        self.assertIn(literal, step)
        self.assertLess(step.index(literal), step.index("compute"))

    def test_harmonizer_names_the_gate(self):
        text = _read(HARMONIZER)
        self.assertIn("scripts/scaffold_deviations.py", text)
        self.assertIn("deviations: A=", text)

    def test_harmonizer_reads_each_line_of_the_gate(self):
        """The total counts no OWED line, so a harmonizer that reads the total alone would stop too early."""
        text = _read(HARMONIZER)
        for line in ("CLASS_A <file>", "CLASS_B <file>", "CLASS_C <PATH parent>", 'OWED <file> missing "<heading, callout or list item>" (<field>)'):
            self.assertIn(line, text)
        self.assertIn("are one deviation. Restore the block once", text)
        for part in ("## Step 3: RE-SWEEP", "- `COMPLETE`"):
            self.assertIn("no `OWED` line remains", text.split(part, 1)[1][:400])

    def test_scaffolder_file_cap_and_handler_no_status_block_route(self):
        """The agent cannot see its turn counter, so a file cap and a skip rule stand
        in for the `maxTurns` row, and the handler routes a dispatch that returns no block."""
        agent = _read(SCAFFOLDER)
        self.assertIn("Fill at most 8 files per dispatch", agent)
        self.assertIn("skip a rendered file whose `<!-- FILL:` count is already 0", agent)
        self.assertNotIn("exceed `maxTurns`", agent)
        fan_out = _read(FAN_OUT)
        gate = fan_out.split("**Scaffolder gate**", 1)[1].split("**Harmonizer gate**", 1)[0]
        self.assertIn("no status block", gate)
        self.assertIn("references/dispatch-boundary-evidence.md", gate)

    def test_extractor_and_harmonizer_write_as_they_go_and_each_gate_routes_no_block(self):
        """The agents cannot see their turn counter, so each leaves resumable state on disk
        and the handler gives each gate its own route for a dispatch that returns no block."""
        extractor = _read(EXTRACTOR)
        harmonizer = _read(HARMONIZER)
        for name, text in (("extractor", extractor), ("harmonizer", harmonizer)):
            with self.subTest(agent=name):
                self.assertNotIn("exceed `maxTurns`", text)
                self.assertNotIn("turn budget", text)
        self.assertIn("EI-PENDING", extractor)
        # The marker must not read as a scaffolder work-set marker.
        self.assertNotIn("<!-- FILL", extractor.replace("`<!-- FILL:`", ""))
        tools_line = next(line for line in extractor.splitlines() if line.startswith("tools:"))
        self.assertRegex(tools_line, r"\bEdit\b")
        self.assertIn("as soon as the gate names it", harmonizer)
        fan_out = _read(FAN_OUT)
        extractor_gate = fan_out.split("**Extractor gate**", 1)[1].split("**Scaffolder gate**", 1)[0]
        scaffolder_gate = fan_out.split("**Scaffolder gate**", 1)[1].split("**Harmonizer gate**", 1)[0]
        harmonizer_gate = fan_out.split("**Harmonizer gate**", 1)[1].split("**Stalled re-dispatch.**", 1)[0]
        self.assertIn("no status block", extractor_gate)
        self.assertIn("EI-PENDING", extractor_gate)
        self.assertIn("no status block", harmonizer_gate)
        self.assertIn("scripts/scaffold_deviations.py", harmonizer_gate)
        self.assertNotIn("ei-extractor", scaffolder_gate)
        for name, text in (("handler", _read(HANDLER)), ("fan-out", fan_out)):
            with self.subTest(file=name):
                self.assertNotIn("turn budget", text)

    def test_each_fan_out_agent_is_held_to_the_practical_session_limit(self):
        """An agent can fit its context window and still exceed the session limit that
        triggered the fan-out. The handler holds each extractor to that limit before any
        dispatch and records each dispatch's token figure. The extractor plans its part
        split before the skeleton."""
        handler = _read(HANDLER)
        fan_out = _read(FAN_OUT)
        fit = next((p for p in handler.split("\n\n") if p.startswith("**Per-agent fit.**")), "")
        extractor_gate = fan_out.split("**Extractor gate**", 1)[1].split("**Scaffolder gate**", 1)[0]
        scaffolder_gate = fan_out.split("**Scaffolder gate**", 1)[1].split("**Harmonizer gate**", 1)[0]
        with self.subTest(check="fit bound"):
            self.assertIn("practical_session_limit", fit)
            self.assertNotIn("54,000 < context_window", fit)
        with self.subTest(check="one AGENT_FIT line in the rule and one in the confirmation block"):
            self.assertEqual(handler.count("AGENT_FIT: {sprint id} S_src="), 2)
        with self.subTest(check="both AGENT_FIT templates have the form that the script prints"):
            self.assertEqual(handler.count("estimate=<2n+overhead> (overhead <overhead>[ assumed]) limit=<practical_session_limit> -> fits | split | over"), 2)
        for name, gate in (("extractor", extractor_gate), ("scaffolder", scaffolder_gate)):
            with self.subTest(gate=name):
                self.assertIn("token figure from its completion notice", gate)
        with self.subTest(check="split planned before the skeleton"):
            self.assertIn("write the skeleton as parts", _read(EXTRACTOR))

    def test_the_scaffolder_dispatch_units_are_planned_up_front(self):
        """A sprint with more files than one dispatch may fill stops `PARTIAL` and is
        resumed. Step 3.5 groups whole sessions into units under the cap, the handler
        dispatches every unit at once, and each agent checks its own unit's files only."""
        agent = _read(SCAFFOLDER)
        handler = _read(PLUGIN / "handlers" / "plan-scaffolding.md")
        with self.subTest(check="the agent takes an optional unit"):
            rows = _section(agent, "## Inputs").splitlines()
            unit = next((line for line in rows if line.startswith("| `unit` |")), "")
            self.assertIn("absent means the whole sprint", unit)
        with self.subTest(check="the agent's counts cover its unit"):
            self.assertIn("unit's files", _section(agent, "## Step 3: RECORD"))
        with self.subTest(check="units are fixed at Step 3.5"):
            step = handler.split("## Scaffolding Step 3.5", 1)[1].split("## Scaffolding Step 4:", 1)[0]
            self.assertIn("scaffold_units", step)
        with self.subTest(check="one dispatch per unit"):
            fan_out = _read(FAN_OUT)
            self.assertIn("Dispatch one `planwise:sprint-scaffolder` per `scaffold_units` row", fan_out)
            self.assertIn("unit: {scaffold_units row}", fan_out)
            self.assertIn("SCAFFOLD_UNITS: {sprint id}", handler)
        with self.subTest(check="the requirements reference agrees"):
            requirements = _read(PLUGIN / "references" / "session-plan-requirements.md")
            self.assertIn("per planned unit", requirements)

    def test_the_write_confirmation_is_computed_and_reaches_the_question(self):
        """A run skipped a hand-filled block and asked a paraphrase, so no fit or unit line reached the person."""
        handler = _read(HANDLER)
        step = handler.split("## Scaffolding Step 3.5", 1)[1].split("## Scaffolding Step 4:", 1)[0]
        confirm = handler.split("## Scaffolding Step 4:", 1)[1].split("### ", 1)[0]
        with self.subTest(check="the script computes the lines"):
            self.assertIn("scripts/scaffold_confirm.py", step)
        with self.subTest(check="the block is printed"):
            self.assertIn("write its output, the block below, as your reply text", confirm)
        with self.subTest(check="the question holds the lines"):
            ask = next(line for line in confirm.splitlines() if "`AskUserQuestion`" in line)
            for line_name in ("`FAN_OUT:`", "`AGENT_FIT:`", "`SCAFFOLD_UNITS:`"):
                self.assertIn(line_name, ask)

    def test_the_sprint_wide_files_wait_for_the_session_units(self):
        """The Sprint Plan and the Sprint Signoff cite step numbers and gates from the
        task files, so a unit that writes them beside the units writing those tasks has
        to guess. A split sprint fills them in a close unit, after the other units."""
        handler = _read(PLUGIN / "handlers" / "plan-scaffolding.md")
        step = handler.split("## Scaffolding Step 3.5", 1)[1].split("## Scaffolding Step 4:", 1)[0]
        agent = _read(SCAFFOLDER)
        with self.subTest(check="Step 3.5 plans a close unit"):
            self.assertIn("close unit", step)
            self.assertNotIn("The Sprint Plan goes in `U1`", step)
        with self.subTest(check="the close unit is dispatched after the session units"):
            layer = _read(FAN_OUT).split("3. **Scaffolder layer.**", 1)[1].split("4. **Master Plan.**", 1)[0]
            self.assertIn("after every session unit of that sprint", layer)
        with self.subTest(check="the close unit reads the finished task files"):
            self.assertIn("close unit", _section(agent, "## Step 2: FILL"))
        with self.subTest(check="the harmonizer names the unit"):
            self.assertNotIn("the sprint's scaffolder |", _read(HARMONIZER))

    def test_the_fit_rule_has_an_exit_when_no_split_reaches_the_bound(self):
        handler = _read(PLUGIN / "handlers" / "plan-scaffolding.md")
        self.assertIn("-> fits | split | over", handler)

    def test_step_7_holds_a_token_line_for_every_dispatch(self):
        """The gates record each dispatch's token figure in the Step 7 block, so the block
        has to hold a line for it, also for a dispatch that did not return `COMPLETE`."""
        step = _read(PLUGIN / "handlers" / "plan-scaffolding.md").split("## Scaffolding Step 7", 1)[1]
        self.assertIn("DISPATCH_TOKENS:", step)
        self.assertIn("every dispatch of the pass", step)

    def test_a_later_decision_amends_the_execution_input_on_both_paths(self):
        """The extractor returns before any later decision exists, so the actor that
        applies the decision amends the EI: this session, or an extractor dispatched
        again with `answers`. The handler and the extractor both cite the one rule."""
        extractor = _read(EXTRACTOR)
        with self.subTest(check="the reference holds the rule"):
            reference = _read(PLUGIN / "references" / "ei-fidelity.md")
            self.assertRegex(reference, r"(?m)^## 4\.7 A Later Decision Amends the Execution Input")
        with self.subTest(check="the handler states it for both paths"):
            paragraph = next(
                (p for p in _read(HANDLER).split("\n\n")
                 if p.startswith("**A decision after an Execution Input is written")),
                "",
            )
            self.assertIn("references/ei-fidelity.md` §4.7", paragraph)
            self.assertIn("`answers`", paragraph)
            self.assertIn("lint_execution_input.py", paragraph)
        with self.subTest(check="the dispatch passes the field"):
            self.assertRegex(_read(FAN_OUT), r"(?m)^\s+answers: ")
        with self.subTest(check="the extractor takes the field"):
            self.assertIn("| `answers` |", _section(extractor, "## Inputs"))
            self.assertIn("references/ei-fidelity.md` §4.7", extractor)
        with self.subTest(check="the field also carries a decision no BLOCKED return asked for"):
            row = next(
                line for line in _section(extractor, "## Inputs").splitlines()
                if line.startswith("| `answers` |")
            )
            self.assertIn("decision", row)
            self.assertIn("recorded", row)
        with self.subTest(check="the reviewer runs the check the reference defines"):
            self.assertIn(
                "Check 143 — Superseded EI Sentence With No Extractor Note → references/ei-fidelity.md §4.7",
                _read(AGENTS / "plan-reviewer.md"),
            )
        with self.subTest(check="the task rows that cite an amended file are measured again"):
            reference = _read(PLUGIN / "references" / "ei-fidelity.md")
            rule = reference.split("## 4.7 A Later Decision", 1)[1].split("### Reviewer Check 143", 1)[0]
            self.assertIn("Required Context", rule)
        with self.subTest(check="an amendment dispatch starts with no marker, so it cannot read as stalled"):
            stalled = next(
                p for p in _read(FAN_OUT).split("\n\n") if p.startswith("**Stalled re-dispatch.**")
            )
            self.assertIn("started with markers left", stalled)

    def test_fill_count_searches_the_marker_not_the_bare_word(self):
        """The Sprint Plan template prose names the word FILL ("CONSUMES FILL"), so a count
        of the bare word reads template prose as a remaining marker. Every file that counts
        markers names `<!-- FILL:` as the search pattern."""
        files = {"harmonizer": _read(HARMONIZER), "scaffolder": _read(SCAFFOLDER), "handler": _read(FAN_OUT)}
        for name, text in files.items():
            with self.subTest(file=name):
                self.assertIn("`<!-- FILL:`", text)
                self.assertNotRegex(
                    text, r"(?i)(literal|for|count|search)\s+`FILL`(?!_)|`FILL`\s+(count|search)"
                )
        self.assertIn("literal `<!-- FILL:`", files["harmonizer"])
        self.assertIn("(CONSUMES FILL)", _read(PLUGIN / "templates" / "sprint-plan.md"))

    def test_extractor_reconcile_states_the_cross_tier_note_the_lint_reads(self):
        """Lint rule cross-tier-note blocks a Cross-References section cited from sources of
        different tiers when no Note paragraph in the same Part names them all. The extractor
        states that rule in Step 3, and its Note label is the one the lint matches."""
        reconcile = _section(_read(EXTRACTOR), "## Step 3: RECONCILE")
        paragraph = next(
            (p for p in reconcile.split("\n\n") if p.startswith("**Cross-tier Note.**")), ""
        )
        self.assertTrue(paragraph, "Step 3 has no Cross-tier Note paragraph")
        label = "**Note (cross-tier duplicate preserved):**"
        self.assertIn(label, paragraph)
        self.assertTrue(lint_ei.NOTE_RE.search(label), "the extractor's label no longer matches the lint")
        self.assertIn("`Spec #{N} ({filename.md})`", paragraph)
        self.assertIn("different tiers", paragraph)
        self.assertIn("same Part", paragraph)
        self.assertIn("no blank line inside", paragraph)
        self.assertIn("references/ei-citation-and-token-reconciliation.md", paragraph)
        # the lint reads a Note to its first blank line, so the stated form must be what it reads
        note = f"{label} Spec #1 (A.md) and Spec #2 (B.md) cite this finding."
        self.assertEqual(len(lint_ei._note_paragraphs([note, "", "other"])), 1)

    def test_scaffolder_cross_sprint_marker_rule_places_the_step_one_gate(self):
        """Lint rule cross-sprint-touch reads only the first line that begins `1.` under
        `## Execution Steps` of the first writing task, and wants a MUST NOT run concurrently
        line for an unordered pair. The scaffolder states where each one goes."""
        rule = next(
            (ln for ln in _read(SCAFFOLDER).splitlines() if ln.startswith("- **Cross-sprint markers.**")), ""
        )
        self.assertTrue(rule, "the scaffolding rules have no Cross-sprint markers bullet")
        self.assertIn("Execution Step `1.`", rule)
        self.assertIn("first line that begins `1.` under `## Execution Steps`", rule)
        self.assertIn("cross-sprint-touch", rule)
        self.assertIn("`### Cross-Sprint Prerequisite Grep Gate` H3", rule)
        self.assertIn("code fence", rule)
        self.assertIn("`Grep`", rule)
        self.assertIn("HALT", rule)
        self.assertIn("first task id in the file's Write-Set row", rule)
        self.assertIn("first writing task of both sprints", rule)
        # the stated MUST NOT line is one the lint's own pattern finds
        self.assertTrue(lint_plan.NOT_CONCURRENT_RE.search("MUST NOT run concurrently"))
        self.assertIn("`MUST NOT run concurrently`", rule)
        # the step the rule describes is one the lint's first-step pattern selects
        self.assertTrue(lint_plan.FIRST_STEP_RE.match("1. Grep the prior sprint's marker"))

    def test_every_lint_rule_is_classified_and_named_by_its_owner(self):
        """Agent output that passes its own reconcile can still fail a lint rule its body
        never names. Every live rule is owned, classified to an agent, or out of scope."""
        live = {rule.word for rule in lint_ei.RULES}
        self.assertEqual(live, set(OWNED_LINT_RULES) | set(RULE_OWNERS) | set(RULES_OUT_OF_SCOPE))
        texts = {EXTRACTOR: _read(EXTRACTOR), SCAFFOLDER: _read(SCAFFOLDER)}
        owners = {**OWNED_LINT_RULES, **RULE_OWNERS}
        for name in sorted(owners):
            for owner in owners[name]:
                with self.subTest(rule=name, owner=owner.name):
                    self.assertTrue(f"`{name}`" in texts[owner], f"{owner.name} does not name `{name}`")
        for name in sorted(RULES_OUT_OF_SCOPE):
            with self.subTest(rule=name):
                self.assertTrue(RULES_OUT_OF_SCOPE[name].strip())


class PlanAuthorContractTests(unittest.TestCase):
    """The plan handler dispatches this agent and parses its status block."""

    def test_writes_one_bodies_file_per_session(self):
        text = _read(PLAN_AUTHOR)
        self.assertIn("`{Abbrev}-bodies-S{XX}-{YY}.md`", text)
        self.assertNotRegex(text, r"in one .Write.")
        self.assertIn("one block per file", text)
        self.assertIn("`{Abbrev}-bodies-S{XX}-{YY}-part{n}.md`", text)
        self.assertIn("compose that block again and write its own file whole", text)
        self.assertRegex(text, r"`partial` after the first write")
        self.assertRegex(text, r"(?m)^maxTurns: 80$")
        self.assertNotIn("exceed `maxTurns`", text)
        self.assertIn("After 5 document blocks written in one dispatch", text)
        self.assertIn("keys --spec {spec_path} --session S{XX}-{YY}", text)

    def test_handler_routes_a_no_status_block_dispatch(self):
        """The agent cannot see its turn counter, so the handler routes a dispatch that
        returns no status block as PARTIAL and resumes it."""
        handler = _read(PLUGIN / "handlers" / "plan-Part-2-GatherAndGenerate.md")
        self.assertIn("A return with no `TASK_STATUS:` line", handler)
        self.assertIn("--bodies-dir {bodies_dir} --session S{XX}-{YY}", handler)
        self.assertIn("keys --spec {spec_path} --session S{XX}-{YY}", handler)
        self.assertIn("`keys_missing=0 errors=0`", handler)
        self.assertIn("references/dispatch-boundary-evidence.md", handler)

    def test_runs_the_session_lint_and_reads_its_line(self):
        text = _read(PLAN_AUTHOR)
        self.assertRegex(
            text,
            r'python -B "\{plugin_root\}/scripts/plan_build\.py" lint --spec \S+ --bodies-dir \S+ '
            r"--session S\{XX\}-\{YY\}",
        )
        self.assertIn("session=S{XX}-{YY} keys_missing=<n> errors=<n>", text)

    def test_status_block_reports_keys_missing(self):
        status_block = _section(_read(PLAN_AUTHOR), "## Status Block")
        for field in (
            "TASK_STATUS", "TASK_ID", "OUTPUT_FILES", "LINES_PRODUCED", "KEYS_MISSING", "KEY_FINDINGS",
            "ISSUES", "NOTES_PATH", "OPEN_QUESTIONS",
        ):
            with self.subTest(field=field):
                self.assertRegex(status_block, rf"(?m)^{field}:")
        self.assertRegex(status_block, r"`COMPLETE` .*`keys_missing=0` and `errors=0`")

    def test_plan_specific_body_needs_the_heading_in_keys(self):
        text = _read(PLAN_AUTHOR)
        self.assertRegex(text, r"write that body only when `keys` lists that heading")
        self.assertRegex(text, r"Otherwise return `BLOCKED` and name the section in `ISSUES`")
        failures = _section(text, "## Failure Semantics")
        self.assertRegex(failures, r"`## Plan-Specific Sections` and `keys` does not list .*\| `BLOCKED`, naming the section")
        self.assertRegex(failures, r"`optional_sections` in the spec, then dispatches again")

    def test_old_task_file_contract_is_gone(self):
        text = _read(PLAN_AUTHOR)
        for literal in ("Write each task file whole", "Skeleton task files", "Grep the written file for `FILL`"):
            with self.subTest(literal=literal):
                self.assertNotIn(literal, text)

    def test_never_writes_a_task_file_or_the_master_plan(self):
        constraints = _section(_read(PLAN_AUTHOR), "## Constraints")
        self.assertRegex(constraints, r"Never write a task file\b.*the Master Plan")

    def test_frontmatter_keeps_the_dispatch_name_and_inherited_effort(self):
        keys = _frontmatter_keys(PLAN_AUTHOR)
        self.assertEqual(keys.get("name"), "plan-author")
        self.assertEqual(keys.get("model"), "opus")
        self.assertNotIn("effort", keys)
        self.assertNotIn("background", keys)
        self.assertIn("bodies file", keys.get("description", ""))


if __name__ == "__main__":
    unittest.main()
