#!/usr/bin/env python3
"""Static checks for workflows/plan-bodies.js, the plan-bodies workflow script.

The script runs only inside the Workflow tool, so these tests read it as text.
They also hold its hand-copied bodies grammar to the module docstring of
scripts/plan_build.py, which is read as text and never imported.

The path under test can be overridden with the environment variable
PLAN_BODIES_JS, so a corrupted scratch copy can prove the checks fail.

Run from the project root:
    python -B -m pytest -q -c cloned-repos/planwise/pytest.ini cloned-repos/planwise/tests/test_plan_bodies_workflow.py
"""

import ast
import os
import re
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_DIR / "plugins" / "planwise"
SCRIPT = Path(os.environ.get("PLAN_BODIES_JS") or PLUGIN_DIR / "workflows" / "plan-bodies.js")
PLAN_BUILD = PLUGIN_DIR / "scripts" / "plan_build.py"
PREFLIGHT_AGENT = PLUGIN_DIR / "agents" / "plan-preflight.md"
HANDLER = PLUGIN_DIR / "handlers" / "plan-Part-2-GatherAndGenerate.md"
PLAN_AUTHOR = PLUGIN_DIR / "agents" / "plan-author.md"

PHASES_RE = re.compile(r"phases:\s*\[(.*?)\]\s*,?\s*\n\}", re.DOTALL)
PHASE_TITLE_RE = re.compile(r"\{\s*title:\s*'([^']+)'")
REQUIRED_ARGS_RE = re.compile(r"const REQUIRED_ARGS = \[(.*?)\]")
AGENT_OPTIONS_RE = re.compile(r"\{ label: [^\n]*\}")  # the options object of one agent() call
OPTIONS_PHASE_RE = re.compile(r"phase: '([^']+)'")

GRAMMAR_RE = re.compile(r"const BODIES_GRAMMAR = \[(.*?)\]\.join\(", re.DOTALL)
DIRECTIVE_RE = re.compile(r"<!-- (?:doc|fill|section): [^>]*?-->")
FORBIDDEN = ("import(", "Date.now(", "Math.random(", "new Date()", "AskUserQuestion")


def script_text():
    return SCRIPT.read_text(encoding="utf-8")


def plan_build_docstring():
    return ast.get_docstring(ast.parse(PLAN_BUILD.read_text(encoding="utf-8")), clean=False)


def grammar_directives():
    match = GRAMMAR_RE.search(script_text())
    assert match, "BODIES_GRAMMAR array not found in " + str(SCRIPT)
    return DIRECTIVE_RE.findall(match.group(1))


def test_meta_block_names_the_workflow():
    text = script_text()
    assert text.startswith("export const meta = {")
    assert "export const meta" in text
    assert "name: 'plan-bodies'" in text


def test_script_runs_only_the_session_lint():
    assert "plan_build.py lint --session" in script_text()


def test_script_holds_no_forbidden_call():
    text = script_text()
    found = [token for token in FORBIDDEN if token in text]
    assert found == []


def test_grammar_directives_match_the_plan_build_docstring():
    directives = grammar_directives()
    assert len(directives) == 4, directives  # doc, fill, indexed fill, section
    doc = plan_build_docstring()
    missing = [d for d in directives if d not in doc]
    assert missing == []


TURN_KEYS = ("turn extra calls", "turn dispatches")


def bodies_format_section():
    """The docstring text from "Bodies format." up to the next labelled section."""
    doc = plan_build_docstring()
    assert doc, "no module docstring in " + str(PLAN_BUILD)
    return doc[doc.index("Bodies format.") : doc.index("Discovery: ")]


def test_grammar_and_docstring_both_name_the_turn_estimate_markers():
    match = GRAMMAR_RE.search(script_text())
    assert match, "BODIES_GRAMMAR array not found in " + str(SCRIPT)
    section = " ".join(bodies_format_section().split())
    for key in TURN_KEYS:
        assert key in match.group(1), "BODIES_GRAMMAR does not name " + key
        assert key in section, "the Bodies format section does not name " + key


def phase_titles():
    match = PHASES_RE.search(script_text())
    assert match, "meta.phases array not found in " + str(SCRIPT)
    return PHASE_TITLE_RE.findall(match.group(1))


def test_meta_phases_are_title_objects():
    # The Workflow tool reads each phase as an object. A bare string entry is malformed,
    # and no plugin validator reports it.
    match = PHASES_RE.search(script_text())
    assert match, "meta.phases array not found in " + str(SCRIPT)
    entries = [line.strip() for line in match.group(1).splitlines() if line.strip()]
    assert len(entries) >= 4, entries
    not_objects = [entry for entry in entries if not entry.startswith("{ title: '")]
    assert not_objects == []


def test_every_agent_call_names_a_declared_phase():
    options = AGENT_OPTIONS_RE.findall(script_text())
    assert len(options) >= 5, options  # preflight, read, author, review, apply
    titles = set(phase_titles())
    undeclared = []
    for option in options:
        phase = OPTIONS_PHASE_RE.search(option)
        if not phase or phase.group(1) not in titles:
            undeclared.append(option)
    assert undeclared == []


STAGE_TIERS = {  # phase title: (model, effort) each agent() call of these phases must name
    "Read": ("sonnet", "medium"),
    "Author": ("opus", "high"),
    "Review": ("sonnet", "high"),
    "Apply": ("sonnet", "medium"),
}
OPTIONS_MODEL_RE = re.compile(r"\bmodel: '([^']+)'")
OPTIONS_EFFORT_RE = re.compile(r"\beffort: '([^']+)'")
PHASE_MODEL_RE = re.compile(r"\{\s*title:\s*'([^']+)'[^\n]*?\bmodel:\s*'([^']+)'")


def stage_tier_problems(text):
    """One line per agent() call that would inherit the session's model or effort."""
    problems = []
    seen = set()
    for option in AGENT_OPTIONS_RE.findall(text):
        phase = OPTIONS_PHASE_RE.search(option)
        title = phase.group(1) if phase else "(no phase)"
        if "agentType:" in option and title not in STAGE_TIERS:
            continue  # a typed call outside the pinned phases takes both values from its agent definition
        seen.add(title)
        model = OPTIONS_MODEL_RE.search(option)
        effort = OPTIONS_EFFORT_RE.search(option)
        found = (model.group(1) if model else None, effort.group(1) if effort else None)
        if found != STAGE_TIERS.get(title):
            problems.append(f"{title}: {found} != {STAGE_TIERS.get(title)}")
    for title in sorted(set(STAGE_TIERS) - seen):
        problems.append(f"{title}: no agent() call found")
    return problems


def test_no_stage_inherits_the_session_model_or_effort():
    # An untyped workflow agent runs on the session's model at the session's effort.
    # Every such call therefore names both, and the values are pinned here.
    assert stage_tier_problems(script_text()) == []


def test_stage_tier_check_fails_on_an_unpinned_call():
    # Known-bad arm: the same script with the author stage's two options removed.
    text = script_text()
    bad = text.replace(", model: 'opus', effort: 'high' }", " }")
    assert bad != text, "the author stage's pinned options were not found in " + str(SCRIPT)
    assert stage_tier_problems(bad) == ["Author: (None, None) != ('opus', 'high')"]


def test_author_stage_runs_as_the_plan_author_agent():
    # The author runs typed, for the agent's turn ceiling and tool denials, and still names its tier.
    options = [o for o in AGENT_OPTIONS_RE.findall(script_text()) if "phase: 'Author'" in o]
    assert len(options) == 1, options
    for needle in ("agentType: 'planwise:plan-author'", "model: 'opus'", "effort: 'high'"):
        assert needle in options[0], (needle, options[0])
    assert "\nname: plan-author\n" in PLAN_AUTHOR.read_text(encoding="utf-8")


LIFT_SENTENCE = "The five-block stop in your budget rules does not apply to this run"
AUTHOR_PROMPT_RE = re.compile(r"function authorPrompt\(session\) \{(.*?)\n\}", re.DOTALL)


def author_prompt_problems(text):
    """One line per way the workflow author prompt fails to lift the five-block stop."""
    match = AUTHOR_PROMPT_RE.search(text)
    if not match:
        return ["authorPrompt function not found"]
    body = match.group(1)
    problems = []
    if LIFT_SENTENCE not in body:
        problems.append("the prompt does not lift the five-block stop")
    if "/agents/plan-author.md" in body:
        problems.append("the prompt still points at the agent file the typed agent already holds")
    return problems


def test_author_prompt_lifts_the_five_block_stop():
    assert author_prompt_problems(script_text()) == []


def test_author_prompt_check_fails_without_the_lift():
    # Known-bad arm: the same script with the lift sentence replaced by an empty string.
    text = script_text()
    bad = text.replace(LIFT_SENTENCE, "")
    assert bad != text, "the lift sentence was not found in " + str(SCRIPT)
    assert author_prompt_problems(bad) == ["the prompt does not lift the five-block stop"]


FREE_READ_PHRASE = "Read what you need yourself"
BOUNDED_READ_PHRASE = "Read the sources each document block cites yourself."
AUTHOR_STEP_2_RE = re.compile(r"\n## Step 2: AUTHOR\n(.*?)\n## Step 3", re.DOTALL)


def author_read_problems(text):
    """One line per way the workflow script leaves the author free to read plugin files."""
    problems = []
    if "agentType: 'planwise:plan-author'" not in text:
        problems.append("the author call is not typed as the plan-author agent")
    if FREE_READ_PHRASE in text:
        problems.append("the facts fallback invites free reading")
    return problems


def test_author_reads_only_what_the_protocol_names():
    assert author_read_problems(script_text()) == []


def test_author_read_check_fails_on_the_free_read_fallback():
    # Known-bad arm: the same script with the bounded fallback put back to the free-read wording.
    text = script_text()
    bad = text.replace(BOUNDED_READ_PHRASE, FREE_READ_PHRASE + ".")
    assert bad != text, "the bounded fallback was not found in " + str(SCRIPT)
    assert author_read_problems(bad) == ["the facts fallback invites free reading"]


def test_plan_author_step_2_forbids_reading_templates_and_script_source():
    agent = PLAN_AUTHOR.read_text(encoding="utf-8")
    match = AUTHOR_STEP_2_RE.search(agent)
    assert match, "## Step 2: AUTHOR section not found in " + str(PLAN_AUTHOR)
    step = match.group(1)
    assert "Take every marker and heading from the `keys` output." in step
    assert (
        "Read no file under `{plugin_root}/templates/`, `{plugin_root}/scripts/` or `{plugin_root}/agents/`."
        in step
    )
    assert "templates/plan-notes.md" not in agent  # the agent file names no template the author must not read


def test_meta_phase_models_match_the_stage_calls():
    match = PHASES_RE.search(script_text())
    assert match, "meta.phases array not found in " + str(SCRIPT)
    declared = dict(PHASE_MODEL_RE.findall(match.group(1)))
    assert declared == {title: tier[0] for title, tier in STAGE_TIERS.items()}


def test_caller_passes_no_plugin_root():
    text = script_text()
    match = REQUIRED_ARGS_RE.search(text)
    assert match, "REQUIRED_ARGS not found in " + str(SCRIPT)
    assert "'planwise_root'" in match.group(1)  # control: the capture holds the list
    assert "'plugin_root'" not in match.group(1)
    assert "args.plugin_root" not in text and "input.plugin_root" not in text


def test_plugin_root_comes_from_the_preflight_agent_definition():
    # The placeholder resolves in an agent definition body, and stays literal in a
    # workflow script. So the script names the agent type and never holds the placeholder.
    text = script_text()
    assert "agentType: 'planwise:plan-preflight'" in text
    assert "${CLAUDE_PLUGIN_ROOT}" not in text
    agent = PREFLIGHT_AGENT.read_text(encoding="utf-8")
    assert "\nname: plan-preflight\n" in agent
    assert "\nPlugin root: ${CLAUDE_PLUGIN_ROOT}\n" in agent
    tools = [line for line in agent.splitlines() if line.startswith("tools:")]
    assert tools == ["tools: Read, Glob, Grep, Bash"]  # read-only: no Write, no Edit


def test_handler_launch_step_matches_the_script_contract():
    text = HANDLER.read_text(encoding="utf-8")
    start = text.index("**Workflow opt-in, before item 2.**")
    step = text[start:text.index("  2. For each session in order", start)]
    assert 'Workflow({ name: "planwise:plan-bodies"' in step
    assert "`REFUSED:` line, STOP" in step
    assert "as one command, with nothing chained after it" in step
    assert "Do not call `ScheduleWakeup`" in step
    assert "/planwise:plan-bodies" not in step  # the slash form sends a caller to the Skill tool
    assert "`plugin_root`" not in step  # the caller passes no plugin path


def test_handler_workflow_mode_launches_without_the_question():
    text = HANDLER.read_text(encoding="utf-8")
    start = text.index("#### Plan Authoring Mode")
    section = text[start:text.index("### Step 8", start)]
    heading = section.splitlines()[0]
    assert "(`workflow` by default)" in heading
    assert "returns `inline`, `delegated` or `workflow`" in section
    assert "any other value reads as `workflow`" in section
    bullet_start = section.index("- **`workflow`**")
    bullet = section[bullet_start:section.index("\n", bullet_start)]
    assert "with no opt-in question" in bullet
    assert "also under Auto Mode" in bullet
    assert "put every recorded Open Question to the user" in bullet
    assert "fall back to the delegated dispatches" in bullet
    assert "On the fallback path, run inline" in bullet
    # the delegated mode keeps its opt-in question
    assert "ask the user once with `AskUserQuestion`" in section


def _workflow_section_and_bullet():
    text = HANDLER.read_text(encoding="utf-8")
    start = text.index("#### Plan Authoring Mode")
    section = text[start:text.index("### Step 8", start)]
    bullet_start = section.index("- **`workflow`**")
    return section, section[bullet_start:section.index("\n", bullet_start)]


def test_handler_workflow_mode_orders_the_plan_bodies_before_the_notes():
    # The launch's Preflight Globs the plan bodies file, so the workflow bullet itself
    # orders keys, the plan bodies file and the notes file, and says the workflow
    # replaces item 4's session bodies.
    _section, bullet = _workflow_section_and_bullet()
    keys = bullet.index("`keys`")
    plan_bodies = bullet.index("`{Abbrev}-bodies-plan.md`")
    notes = bullet.index("item 1")
    assert keys < plan_bodies < notes
    assert "replaces item 4's session bodies" in bullet


def test_handler_states_one_fallback_list():
    section, bullet = _workflow_section_and_bullet()
    start = section.index("Fallback", section.index("**Workflow opt-in, before item 2.**"))
    fallback = section[start:section.index("\n", start)]
    fallback = fallback[:fallback.index(". ") + 1]
    for case in ("not include `Workflow`", "listed but disabled", "host refuses the call", "`scriptPath`"):
        assert case in fallback, case
    assert section.count("host refuses the call") == 1  # one list, in one place
    assert "Fallback sentence" in bullet  # the workflow bullet points to it
