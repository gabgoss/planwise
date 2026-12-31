"""The blocks of the plan templates that a script or an agent fills: their columns, header lines and texts."""

import re
import shlex
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import dispatch_preflight as dp
import plan_build as pb
import scaffold_plan as sp
import test_closeout_session as closeout
from test_dispatch_preflight import ORCHESTRATION_1, Blind
from test_scaffold_deviations import make_spec

TEMPLATES = sp.DEFAULT_TEMPLATES
VERSION_2 = "<!-- REQUIRED when: spec version is 2 -->"


def body(name):
    return sp.extract_body(TEMPLATES / name)


def section(text, heading):
    """The lines of the one section whose heading line equals `heading`, without that line."""
    lines = text.split("\n")
    assert lines.count(heading) == 1, heading
    start = lines.index(heading) + 1
    level = re.compile(rf"#{{2,{heading.index(' ')}}} ")
    end = next((i for i in range(start, len(lines)) if level.match(lines[i])), len(lines))
    return lines[start:end]


def cells(row):
    return [cell.strip() for cell in row.strip().strip("|").split("|")]


def table(lines):
    """The cells of each row of the first table, the separator row included."""
    rows = [i for i, line in enumerate(lines) if line.startswith("|")]
    assert rows, lines
    end = next((i for i in range(rows[0], len(lines)) if not lines[i].startswith("|")), len(lines))
    return [cells(line) for line in lines[rows[0]:end]]


def pair(text, name):
    """The lines inside one `from` pair."""
    return text.split(f"<!-- from: {name} -->\n", 1)[1].split(f"<!-- /from: {name} -->", 1)[0].splitlines()


# ---- plan notes

@pytest.mark.parametrize("title", ["Measured Facts", "Decisions", "Open Questions", "Authoring Progress",
                                   "Authoring Runs", "Plan Boundary Note"])
def test_a_plan_notes_heading_is_required_for_version_2(title):
    assert f"## {title} {VERSION_2}" in body("plan-notes.md").split("\n")


def test_the_plan_notes_decisions_are_a_table():
    rows = table(section(body("plan-notes.md"), f"## Decisions {VERSION_2}"))
    assert rows[0] == ["Number", "Decision", "Reason", "Item"]
    assert {len(row) for row in rows} == {4}


# ---- execution input

def _numbered(heading):
    """{number: text} of the numbered list in one section below the file block of the Execution Input template."""
    text = sp.read_lf(TEMPLATES / "execution-input.md")
    found = (re.match(r"(\d+)\. (.*)", line) for line in section(text, heading))
    return {int(m.group(1)): m.group(2) for m in found if m}


@pytest.mark.parametrize("number", [1, 2, 6])
def test_an_extraction_step_names_the_three_source_tiers(number):
    step = _numbered("## Extraction Process")[number]
    for tier in ("raw task outputs", "Consolidated Context parts", "triage or cross-reference file"):
        assert tier in step, tier


@pytest.mark.parametrize("number", [1, 3, 4])
def test_an_extraction_rule_says_source(number):
    rule = _numbered("## Rules")[number]
    assert "source" in rule
    assert "Consolidated Context part" not in rule and "source part" not in rule


def test_the_execution_input_header_holds_the_status_the_review_and_the_plan_link():
    head = body("execution-input.md").split("\n---\n", 1)[0].split("\n")
    fields = [line for line in head if line.startswith("**")]
    assert [line.split(":**")[0].strip("*") for line in fields] == [
        "Sprint", "Status", "Review", "Sprint Plan", "Extracted from", "Source lines", "Retention"]
    assert fields[1:4] == ["**Status:** EXTRACTED", "**Review:** not reviewed", "**Sprint Plan:** [{file name}]({path})"]


def test_the_source_lines_of_the_execution_input_stand_in_one_pair():
    text = body("execution-input.md")
    assert [line.split(":**")[0].strip("*") for line in pair(text, "sprint.sources")] == [
        "Extracted from", "Source lines", "Retention"]
    assert [line.split(":**")[0].strip("*") for line in pair(text, "links")] == ["Sprint Plan"]


def test_the_execution_input_lists_the_items_of_its_sprint():
    text = body("execution-input.md")
    heading = "## Items of This Sprint <!-- REQUIRED when: items has sprint -->"
    assert table(section(text, heading))[0] == ["Id", "Kind", "Statement", "Source"]
    assert table(pair(text, "items"))[0] == ["Id", "Kind", "Statement", "Source"]
    assert text.index(heading) < text.index(f"## Cross-References {VERSION_2}")


# ---- master plan

def test_the_master_plan_decisions_have_a_cover_column():
    rows = table(section(body("master-plan.md"), f"## Decisions (Locked) {VERSION_2}"))
    assert rows[0] == ["ID", "Decision", "Rationale", "Covered By"]
    assert {len(row) for row in rows} == {4}


def test_the_master_plan_has_one_traceability_section_per_version():
    text = body("master-plan.md")
    title = "## Requirement Traceability"
    old, new = (line for line in text.split("\n") if line.startswith(title))
    assert old.startswith(f"{title} <!-- REQUIRED when: spec version is 1 --> <!-- OPTIONAL")
    assert new == f"{title} <!-- REQUIRED when: items has any -->"
    assert table(section(text, old))[0] == ["Req", "Requirement", "Surface", "Owning Task", "File"]
    assert table(section(text, new))[0] == ["Id", "Kind", "Statement", "Source", "Covered By"]
    assert table(pair(text, "items"))[0] == ["Id", "Kind", "Statement", "Source", "Covered By"]


def test_the_master_plan_has_a_place_for_the_cost_of_its_effects():
    text = body("master-plan.md")
    overview = "\n".join(section(text, "## Sprint Overview <!-- REQUIRED -->"))
    assert "### Paid Effects <!-- REQUIRED when: gates has any -->" in overview
    assert "Cost" in table(pair(overview, "effects"))[0]


@pytest.mark.parametrize("name", ["strategy", "effects", "items"])
def test_a_version_2_pair_of_the_master_plan_holds_no_author_marker(name):
    assert "{" not in "\n".join(pair(body("master-plan.md"), name))


def test_a_rendered_master_plan_holds_the_review_line_and_no_pair_comment():
    files = sp.render_all(make_spec(), TEMPLATES)[0]
    master = files["QZX-Master-Plan.md"]
    assert master.split("\n---\n", 1)[0].count("\n**Review:** not reviewed") == 1
    assert "from: " not in "".join(re.findall(r"<!--.*?-->", master, re.DOTALL))


# ---- orchestration

SCRIPTS = TEMPLATES.parent / "scripts"
# A slot of the run, or a marker an author still fills.
SLOT_RE = re.compile(r"<!-- FILL: \{.*?\} -->|\{[^{}`]*\}|<[a-z-]+>")
COMMAND_RE = re.compile(r"`(python [^`]+)`")
EXIT_LINE_RE = re.compile(r"\s*Exit codes(?: of `\w+\.py`)?: 0 .*\b2 ")


def orchestrations():
    files = sp.render_all(make_spec(), TEMPLATES)[0]
    found = [text for name, text in files.items() if name.endswith("-Orchestration.md")]
    assert found
    return found


def python_commands(text):
    """Each `python` command of a text: a code span of a line, or a line of a fence without its comment."""
    out = []
    for line in text.split("\n"):
        out += COMMAND_RE.findall(line)
        bare = line.lstrip("> ")
        if bare.startswith("python "):
            out.append(bare.split("   #")[0])
    return out


@cache
def help_text(script, subcommand):
    argv = [sys.executable, "-B", str(SCRIPTS / script), *([subcommand] if subcommand else []), "--help"]
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", check=False)
    assert done.returncode == 0, (argv, done.stderr)
    assert "usage" in done.stdout.lower(), argv
    return done.stdout


def command_problems(command):
    """What keeps one command from running as it stands, with every slot taken as one argument.

    The two root folders are no slots, because the text behind them is the path."""
    try:
        words = shlex.split(SLOT_RE.sub("SLOT", re.sub(r"\{(?:plugin_root|run:plan_root)\}/", "ROOT/", command)))
    except ValueError as error:
        return [str(error)]
    words = words[2:] if words[1:2] == ["-B"] else words[1:]
    script = words[0].removeprefix("ROOT/scripts/") if words else ""
    if not re.fullmatch(r"\w+\.py", script) or not (SCRIPTS / script).is_file():
        return [f"no script: {script}"]
    problems = [f"a slot inside a word: {word}" for word in words if "SLOT" in word and word != "SLOT"]
    problems += [f"a sentence in the place of an argument: {word}" for word in words if re.search(r"\s|:$", word)]
    subcommands = re.search(r"positional arguments:\n +\{([a-z_,]+)\}", help_text(script, ""))
    subcommand = words[1] if len(words) > 1 and re.fullmatch(r"[a-z_]+", words[1]) else ""
    if subcommands and subcommand not in subcommands.group(1).split(","):
        return [*problems, f"no subcommand: {' '.join(words[:2])}"]
    options = set(re.findall(r"(?<![\w-])--?[a-z][\w-]*", help_text(script, subcommand)))
    return problems + [f"no option: {word}" for word in words[1:] if re.match(r"--?[a-z]", word) and word not in options]


def test_each_command_of_a_rendered_orchestration_can_run():
    for text in orchestrations():
        commands = python_commands(text)
        assert len(commands) > 10
        assert {command: found for command in commands if (found := command_problems(command))} == {}


@pytest.mark.parametrize(("command", "problem"), [
    ('python -B "{plugin_root}/scripts/dispatch_preflight.py overlap', "No closing quotation"),
    ('python -B "{plugin_root}/scripts/no_such.py" {file}', "no script: no_such.py"),
    ("python -B {script} --help", "no script: SLOT"),
    ('python -B "{plugin_root}/scripts/dispatch_preflight.py" nothing', "no subcommand: ROOT/scripts/dispatch_preflight.py nothing"),
    ('python -B "{plugin_root}/scripts/dispatch_preflight.py" {check}', "no subcommand: ROOT/scripts/dispatch_preflight.py SLOT"),
    ('python -B "{plugin_root}/scripts/batch_gate.py" items --id {file}', "no option: --id"),
    ('python -B "{plugin_root}/scripts/batch_gate.py" labels {folder}/a.md', "a slot inside a word: SLOT/a.md"),
    ('python -B "{plugin_root}/scripts/batch_gate.py" labels none: no task runs', "a sentence in the place of an argument: none:"),
    ('python -B "{plugin_root}/scripts/batch_gate.py" labels "none: no task runs"', "a sentence in the place of an argument: none: no task runs"),
])
def test_a_command_that_cannot_run_is_named(command, problem):
    assert command_problems(command) == [problem]


def test_each_orchestration_command_stands_whole():
    """A code span that opens with an option, or with a subcommand and its option, and holds a slot is a part."""
    spans = [span for line in body("orchestration.md").split("\n") for span in line.split("`")[1::2]]
    assert len(spans) > 100
    assert [span for span in spans if "{" in span and re.match(r"(?:[a-z]+ )?--[a-z]", span)] == []


def test_the_line_below_an_orchestration_command_gives_its_exit_codes():
    lines = body("orchestration.md").split("\n")
    with_command = [i for i, line in enumerate(lines) if COMMAND_RE.search(line)]
    assert with_command
    assert [lines[i][:80] for i in with_command if not EXIT_LINE_RE.match(lines[i + 1])] == []


def test_each_section_mark_of_the_orchestration_names_its_file():
    marked = [line for line in body("orchestration.md").split("\n") if "§" in line]
    assert len(marked) > 20
    assert [line for line in marked if not re.search(r"\w\.md\b", line)] == []


def test_each_delegated_section_mark_names_the_file_that_holds_the_section():
    """A mark takes the file named last before it on its line."""
    held = {path.name: set(re.findall(r"^#{2,3} (1\.\d+(?:\.\d+)?) ", path.read_text(encoding="utf-8"), re.MULTILINE))
            for path in (TEMPLATES.parent / "references").glob("agent-orchestration-delegated*.md")}
    text, last, wrong, seen = body("orchestration.md"), "", [], 0
    for line in text.split("\n"):
        last = ""
        for m in re.finditer(r"([\w-]+\.md)|§(1\.\d+(?:\.\d+)?)", line):
            if m.group(1):
                last = m.group(1)
                continue
            seen += 1
            if m.group(2) not in held.get(last, ()):
                wrong.append((m.group(2), last))
    assert seen > 20
    assert wrong == []


def test_the_orchestration_header_links_its_parent_and_its_recovery_file():
    head = orchestrations()[0].split("\n---\n", 1)[0].split("\n")
    assert "**Sprint Plan:** [QZX-S01-Sprint-Plan.md](../QZX-S01-Sprint-Plan.md)" in head
    assert "**Recovery:** [QZX-S01-01-Recovery.md](QZX-S01-01-Recovery.md)" in head
    assert "**Review:** not reviewed" in head


def test_the_orchestration_holds_no_fixed_start_cost():
    text = body("orchestration.md")
    note = "\n".join(pair(text, "overhead"))
    assert re.findall(r"\{[^}]+\}", note) == ["{run:overhead_window}", "{run:overhead_ceiling}"]
    assert "references/session-context-budget.md" in note
    assert ">" not in note
    assert "--doctor" not in text
    assert re.findall(r"~(?:54|2[67]|1)K", text) == []


@pytest.mark.parametrize("name", ["window", "acceptance", "direct_acceptance", "exit_criteria", "owed"])
def test_a_version_2_pair_of_the_orchestration_is_empty(name):
    assert pair(body("orchestration.md"), name) == []


@pytest.mark.parametrize(("title", "mark"), [
    ("### Context Boundary", "mode is DELEGATED"), ("## Dispatch Layers", "mode is DELEGATED"),
    ("## Spawn-Prompt Skeleton", "mode is DELEGATED"), ("## Orchestrator Post-Dispatch Checklist", "mode is DELEGATED"),
    ("## Status Block Return Contract", "mode is DELEGATED"), ("## User-Action Gate", "gates has any"),
    ("## Session Start Census", "facts has drift")])
def test_a_conditional_block_of_the_orchestration_names_its_condition(title, mark):
    assert [line for line in body("orchestration.md").split("\n")
            if line.startswith(f"{title} <!-- REQUIRED when: {mark} -->")]


def test_the_trigger_checklist_of_the_orchestration_is_one_line():
    text = body("orchestration.md")
    assert "Reminder" not in text
    assert len([line for line in pair(text, "strategy") if "session-plan-requirements.md" in line]) == 1


# ---- the slots of the spawn prompt

# Each clause of a spawn prompt: the fixed text that opens it, and the slots its open values take.
PROMPT_CLAUSES = {
    "single task": (("You are dispatched to execute ONE task: ", "Execute ONLY "), ()),
    "numbered constraints": (("## HARD CONSTRAINTS (non-negotiable)", "1. Modify ONLY", "9. Install nothing"), ()),
    "return rule": (("Return after writing every file on this task's Output line.", "SendMessage",
                     "Return the status block in the schema of section 5.B"), ()),
    "write limit": (("Files you may write: ", "- **In scope:** "), ("write_list",)),
    "read limit": (("Files you may read: ", "2. Do NOT read files not listed in Required Context."), ("read_list",)),
    "permitted commands": (("6. Permitted per Execution Step (no constraint above forbids these): ",), ("permitted",)),
    "census values": (("Census: ",), ("census",)),
    "pinned blocks": (("Pinned blocks: ",), ("pinned_blocks",)),
    "out of scope": (("## SCOPE BOUNDARY", "- **Out of scope:** "), ("out_of_scope",)),
    "decision branches": (("- **Decision branches:** ",), ("branches",)),
    "approval": ((), ("approval",)),
    "environment": ((), ("environment",)),
    "foreground and poll recipe": (("8. Run every test suite, build or migration command in the FOREGROUND",),
                                   ("long_runs",)),
    "ceiling notice": (("## Operational Ceiling Notice", "Turn economy:"), ("ceiling",)),
    "write-by line": (("Write by tool call ",), ("write_by",)),
    "recovery handling": ((), ("recovery",)),
    "blind dispatch": ((), ("blind",)),
    "planned stop": ((), ("stop",)),
    "first dispatch": ((), ("first_dispatch",)),
    "header lines": (("Task file: ", "Session ID: ", "Plugin root: ", "Project root: ", "Output directory: ",
                      "Recovery file: ", "Dispatched with: ", "Base commit: ", "Do NOT proceed to task"),
                     ("task_id", "task_file", "plugin_root", "project_root", "output_dir", "base", "recovery_file",
                      "dispatched_with", "next_task")),
}
# A slot for a whole block stands alone on its line, with the note that says when to leave the line out.
BLOCK_SLOTS = ("approval", "environment", "first_dispatch", "long_runs", "recovery", "blind", "stop")
SLOT_NAME_RE = re.compile(r"\{prompt:(\w+)\}")


def spawn_prompt():
    return "\n".join(dp.skeleton_fence(sp.read_lf(TEMPLATES / "orchestration.md")))


def guard_clauses():
    guard = sp.read_lf(TEMPLATES.parent / "hooks" / "agent-guard.ts")
    block = guard.split("export const CLAUSES", 1)[1].split("= [\n", 1)[1].split("\n]", 1)[0]
    found = re.findall(r"^  '([^'\n]*)',$", block, re.MULTILINE)
    assert len(found) == len(block.split("\n"))
    return found


@pytest.mark.parametrize("clause", PROMPT_CLAUSES)
def test_a_clause_of_the_spawn_prompt_is_fixed_text_or_a_slot(clause):
    fixed, slots = PROMPT_CLAUSES[clause]
    lines = [line.strip() for line in spawn_prompt().split("\n")]
    assert [text for text in fixed if not any(text.strip() in line for line in lines)] == []
    assert [name for name in slots if f"{{prompt:{name}}}" not in spawn_prompt()] == []


def test_the_spawn_prompt_holds_no_slot_beside_the_clause_table():
    named = {name for _fixed, slots in PROMPT_CLAUSES.values() for name in slots}
    assert set(SLOT_NAME_RE.findall(spawn_prompt())) == named


def test_each_clause_the_agent_guard_wants_is_fixed_text_of_a_named_clause():
    wanted = guard_clauses()
    fixed = [text for texts, _slots in PROMPT_CLAUSES.values() for text in texts]
    assert [clause for clause in wanted if clause not in spawn_prompt()] == []
    assert [clause for clause in wanted if not any(clause in text or text in clause for text in fixed)] == []


def test_the_spawn_prompt_holds_no_open_value_but_a_slot():
    """The build fills the session names. The resume clause and the command of constraint 5 are no part of a dispatch."""
    first = spawn_prompt().split("\nResume clause", 1)[0].split("\n")
    tokens = dp.brace_tokens(dp.drop_inline_code(first))
    assert {token for token in tokens if not SLOT_NAME_RE.fullmatch(token)} == {"{Abbrev}", "{XX}", "{YY}"}


@pytest.mark.parametrize("name", BLOCK_SLOTS)
def test_a_block_slot_says_when_its_line_is_left_out(name):
    lines = [line for line in spawn_prompt().split("\n") if f"{{prompt:{name}}}" in line]
    assert len(lines) == 1
    assert re.fullmatch(rf"\{{prompt:{name}\}}  \(omit when [^()]+\)", lines[0])


def test_a_rendered_orchestration_keeps_each_slot():
    for text in orchestrations():
        assert set(SLOT_NAME_RE.findall(text)) == set(SLOT_NAME_RE.findall(spawn_prompt()))
        assert "FILL: {prompt:" not in text


# The placeholders of an Orchestration built before the slots, by the text that holds the slots now.
OLD_TEXTS = {
    "{prompt:task_id}": "{task-id}",
    "{prompt:task_file}": "{task-file-absolute-path}",
    "{prompt:plugin_root}": "{value of config.yaml plugin_root, read at dispatch}",
    "{prompt:project_root}": "{project root absolute path, resolved at dispatch}",
    "{prompt:output_dir}": "{output-dir-absolute-path}",
    "{prompt:base}": "{resolved SHA literal}",
    "Files you may write: {prompt:write_list}": "Files you may write: {explicit list from the\ntask file's Output}",
    "- **In scope:** {prompt:write_list}": "- **In scope:** {files/modules this task modifies}",
    "{prompt:out_of_scope}": "{adjacent files/modules this task must NOT touch}",
    "{prompt:permitted}": 'Step {n}:\n   launches {commands}, writes {paths}, fetches {URLs or "none"}',
    "{prompt:ceiling}": "- **Edit ceiling:** ~{N} file edits expected (ceiling: 25 per dispatch)\n"
                        "- **Context ceiling:** ~{X}K expected context load\n"
                        "- **Turn ceiling:** ~{T} tool calls expected ({P} per dispatch); "
                        "harness limit {maxTurns} turns",
    "{prompt:next_task}": "{n+1}",
}
OLD_LINE_RE = re.compile(r"(?m)^(?:Dispatched with|Recovery file|Files you may read|\{prompt:)[^\n]*\n"
                         r"|^Write by tool call [\s\S]*?update those files\.\n")


def make_old(blind):
    """Give the Orchestration of a blind project the placeholders of a plan built before the slots."""
    path = blind.plan / ORCHESTRATION_1
    text = path.read_text(encoding="utf-8")
    for new, old in OLD_TEXTS.items():
        assert new in text, new
        text = text.replace(new, old)
    text = OLD_LINE_RE.sub("", text)
    branches = re.search(r"\{prompt:branches\}[^\n]*", text).group(0)
    text = text.replace(branches, "{one entry per branch of the task's decision rule:\n"
                                  '  "{condition} → {permitted write, or STOP and escalate}"}')
    assert "{prompt:" not in text.split("## Spawn-Prompt Skeleton")[1].split("\n---\n")[0].replace(
        "{prompt:census}", "").replace("{prompt:pinned_blocks}", "")
    path.write_text(text, encoding="utf-8", newline="\n")


def relays(blind, prompt):
    code, out = blind.send(prompt)
    found = [line.removeprefix("relay: ") for line in out if line.startswith("relay: ")]
    assert (code, bool(found)) in ((0, False), (1, True)), out
    return found


@pytest.fixture
def blind(tmp_path, capsys):
    return Blind(tmp_path, capsys)


def test_a_filled_blind_prompt_passes_with_the_slots_and_with_the_older_placeholders(blind):
    assert relays(blind, blind.prompt()) == []
    make_old(blind)
    old = blind.prompt()
    assert "Dispatched with" not in old
    assert relays(blind, old) == []
    # A scope fill may use the words that only the older skeleton holds.
    assert relays(blind, old.replace("- **Out of scope:** ", "- **Out of scope:** adjacent files, ")) == []


FOREIGN = "The last reviewer found the totals unbelievably wrong."


@pytest.mark.parametrize("name", BLOCK_SLOTS)
def test_foreign_text_in_the_place_of_a_block_slot_is_relayed(blind, name):
    line = next(line for line in spawn_prompt().split("\n") if line.startswith(f"{{prompt:{name}}}"))
    note = line.split("}", 1)[1]
    for text in (FOREIGN, FOREIGN + note):
        prompt = blind.prompt(**{line: text})
        assert text in prompt
        assert relays(blind, prompt) == [text]


def test_a_block_slot_takes_the_lines_of_its_source(blind):
    listed = next(line for line in blind.check()[1] if line.startswith("withheld paths: ")).split(": ", 1)[1]
    line = next(line for line in spawn_prompt().split("\n") if line.startswith("{prompt:blind}"))
    assert relays(blind, blind.prompt(**{line: blind.blind_block(listed).rstrip("\n")})) == []


@pytest.mark.parametrize(("old", "new"), [
    ("Dispatched with:  none", f"Dispatched with:  {FOREIGN}"),
    ("harness limit 50 turns", "harness limit 49 turns"),
    ("~3 file edits expected", "~3 unbelievably wrong totals expected"),
    ("- **Turn ceiling:**", f"{FOREIGN}\n- **Turn ceiling:**"),
    ("Do NOT proceed to task\n3.", "Do NOT proceed to task\n4."),
    ("Write by tool call 40:", "Write by tool call 51:"),
])
def test_a_wrong_fill_of_a_slot_is_relayed(blind, old, new):
    prompt = blind.prompt()
    assert prompt.count(old) == 1
    assert relays(blind, prompt.replace(old, new))


def test_a_blind_prompt_takes_no_recovery_line_and_no_withheld_read(blind):
    prompt = blind.prompt()
    opening = "Dispatched with:"
    line = f"Recovery file:    {blind.recovery}"
    assert relays(blind, prompt.replace(opening, f"{line}\n{opening}")) == [line]
    opening = "1. Modify ONLY"
    line = "Files you may read: `src/orchard/ledger.py`"
    assert relays(blind, prompt.replace(opening, f"{line}\n{opening}")) == []
    blind.task.write_text(blind.task.read_text(encoding="utf-8") + "\nDo not read `Outputs/QZX-parse.md`.\n",
                          encoding="utf-8")
    line = "Files you may read: `Outputs/QZX-parse.md`"
    assert relays(blind, prompt.replace(opening, f"{line}\n{opening}")) == [line]


def allow_read(blind, name):
    """A prompt whose list of allowed reads holds `name`, beside a task file that holds the name too."""
    blind.task.write_text(blind.task.read_text(encoding="utf-8") + f"\nThe orchestrator writes `{name}`.\n", encoding="utf-8")
    line = f"Files you may read: `{name}`"
    return line, blind.prompt().replace("1. Modify ONLY", f"{line}\n1. Modify ONLY")


@pytest.mark.parametrize("spelling", ["bare", "relative", "absolute", "lower case", "heading", "line", "other session"])
def test_a_blind_prompt_takes_no_recovery_file_as_a_read(blind, spelling):
    file = blind.recovery
    name = {"bare": file.name, "relative": file.relative_to(blind.root).as_posix(), "absolute": file.as_posix(),
            "lower case": file.name.lower(), "heading": f"{file.name}#key-findings", "line": f"{file.name}:12",
            "other session": "QZX-S01-02-Recovery.md"}[spelling]
    line, prompt = allow_read(blind, name)
    assert relays(blind, prompt) == [line]


@pytest.mark.parametrize("name", ["QZX-S01-01-Recovery-notes.md", "QZX-S01-01-Recovery.md.txt", "Recovery.py"])
def test_a_blind_prompt_takes_a_read_whose_name_only_looks_like_a_recovery_file(blind, name):
    assert relays(blind, allow_read(blind, name)[1]) == []


def test_a_blind_prompt_takes_the_recovery_file_that_the_user_accepted(blind):
    blind.row(f"`{blind.recovery.name}`")
    _line, prompt = allow_read(blind, blind.recovery.name)
    found = blind.send(prompt, "--accept", blind.recovery.name)[1]
    assert [text for text in found if text.startswith("relay: Files you may read")] == []


def fill_reads(blind, fill, told=""):
    """(the line of allowed reads with `fill`, its prompt). The task file mentions the fill, so only the form or the file can refuse it."""
    blind.task.write_text(blind.task.read_text(encoding="utf-8") + f"\nThe orchestrator keeps {told or fill} to itself.\n", encoding="utf-8")
    line = f"Files you may read: {fill}"
    return line, blind.prompt().replace("1. Modify ONLY", f"{line}\n1. Modify ONLY")


RECOVERY = "QZX-S01-01-Recovery.md"


@pytest.mark.parametrize("fill", [
    f"<{RECOVERY}>", f"\u201c{RECOVERY}\u201d", f"{RECOVERY}'s row", f"{RECOVERY}\u00a73", f"{RECOVERY}:L12", f"{RECOVERY}.", f"{RECOVERY}::$DATA",
    f"[{RECOVERY}]", f"[it]({RECOVERY})", f"`{RECOVERY}", f"src/orchard/ledger.py and {RECOVERY}", f"src/orchard/ledger.py, {RECOVERY}",
    f"src/orchard/ledger.py,, `{RECOVERY}`", "the session Recovery file", "`the session Recovery file`", "Recovery", "none", "src/orchard/",
    "Outputs/", "Outputs", "./Outputs", "`Outputs/`", "Outputs/*.md", "Outputs/QZX-pars?.md", "QZX-S01-01-Recover[y].md", "Outputs/{name}.md", "**",
    ".", "./", "../", "planwise/Plans/", "Outputs/QZX-parse.md", "Outputs/../Outputs/QZX-parse.md", "Outputs/QZX-parse.md:12",
    "Outputs/QZX-parse.md#totals", "src/orchard/ledger.py; src/orchard/index.py", "src/orchard/ledger.py src/orchard/index.py", "src/orchard/ledger.py:L12",
    "app/[slug]/page.tsx", "`app/[none]/page.tsx`", f"`{RECOVERY}'s row`", f"`({RECOVERY})`"])
def test_a_blind_prompt_takes_only_a_list_of_open_paths(blind, fill):
    line, prompt = fill_reads(blind, fill)
    assert relays(blind, prompt) == [line]


def test_a_blind_prompt_takes_no_closed_file_in_another_case(blind):
    """A file system that ignores the case opens the withheld file. On another one the path names a file that does not exist."""
    line, prompt = fill_reads(blind, "outputs/qzx-PARSE.md")
    opens = (blind.task.parent / "outputs" / "qzx-PARSE.md").is_file()
    assert relays(blind, prompt) == ([line] if opens else [])


@pytest.mark.parametrize("fill", [
    "src/orchard/ledger.py", "`src/orchard/ledger.py`, src/orchard/index.py", "src/orchard/ledger.py:12, `src/orchard/ledger.py:12-20`", "docs/", "`docs`",
    "src/orchard/ledger.py#the-totals-row", "`docs/new rows.md`", "docs/later.md", "LICENSE",
    "`app/[slug]/page.tsx`", "`app/(shop)/page.tsx:12`", "`app/[slug]/`", "`docs/John's notes.md`"])
def test_a_blind_prompt_takes_a_list_of_plain_paths(blind, fill):
    blind.task.write_text(blind.task.read_text(encoding="utf-8") + "\n## The `Totals` Row\n", encoding="utf-8")
    for name in ("docs/new rows.md", "LICENSE", "app/[slug]/page.tsx", "app/(shop)/page.tsx", "docs/John's notes.md"):
        (blind.root / name).parent.mkdir(parents=True, exist_ok=True)
        (blind.root / name).write_text("x\n", encoding="utf-8")
    assert relays(blind, fill_reads(blind, fill, re.sub(r":12(?:-20)?|#[\w-]+", "", fill))[1]) == []


def test_a_read_with_a_heading_that_the_task_file_does_not_hold_is_relayed(blind):
    line, prompt = fill_reads(blind, "`src/orchard/ledger.py#the-last-reviewer-was-wrong`", "src/orchard/ledger.py")
    assert relays(blind, prompt) == [line]


def test_a_slot_of_the_template_left_open_beside_an_older_orchestration_is_named(blind, capsys):
    """The run handler writes the numbered constraints of the template over older ones."""
    make_old(blind)
    path = blind.task.parent / "prompt.md"
    path.write_text(blind.prompt().replace("3. Do NOT spawn", "6. See {prompt:permitted}\n3. Do NOT spawn"),
                    encoding="utf-8")
    assert dp.main(["prompt", "--prompt", str(path)]) == 1
    assert "PLACEHOLDER {prompt:permitted}" in capsys.readouterr().out.splitlines()


# ---- the closing steps of the two checklists

ITEM_RE = re.compile(r"- \[ \] (?:<!-- (REQUIRED[^>]*) --> )?(?:\*\*(.+?)\*\*)?")


def closing_items():
    """(label, condition) of each item of the Post-Session Checklist. The mark stands before the label or at the end."""
    out = []
    for line in section(body("orchestration.md"), "## Post-Session Checklist <!-- REQUIRED -->"):
        if m := ITEM_RE.match(line):
            last = re.search(r"<!-- (REQUIRED[^>]*) -->$", line)
            out.append((m.group(2), m.group(1) or (last.group(1) if last else "")))
    return out


def test_the_closing_steps_stand_in_the_order_of_the_run_handler():
    new = "REQUIRED when: spec version is 2"
    assert closing_items() == [
        ("Verify outputs", ""), ("Finalize recovery", ""), ("Guard the earlier outputs", new),
        ("Generate session summary", ""), ("Capture lessons", ""), ("Release review", new),
        ("Update plan status", ""), ("Route the open flags", new),
        ("Git commit and push", "REQUIRED when: spec version is 1"), ("Git commit and push, {run:repo}", new)]


def test_the_commit_item_sorts_each_changed_path_and_reads_the_unpushed_commits():
    lines = pair(body("orchestration.md"), "commits")
    start = next(i for i, line in enumerate(lines) if "spec version is 2" in line)
    steps = {int(m.group(1)): m.group(2) for line in lines[start:] if (m := re.match(r"  (\d)\. (.*)", line))}
    assert sorted(steps) == [1, 2, 3, 4, 5, 6, 7, 8]
    for path_class in ("an output of a task of this session", "a bookkeeping file of this session", "shared", "foreign"):
        assert path_class in steps[1]
    assert "do not stage, restore or delete it" in steps[2]
    assert "commit only the edits of this session" in steps[3] and "`git apply --cached`" in steps[3]
    assert "the last commands before the commit" in steps[4]
    assert "in a commit of its own, with no path list" in steps[5]
    assert "`git -C {run:repo} diff --cached --name-only` must list only the shared files of this session" in steps[5]
    assert "A foreign path there stops the commit" in steps[5]
    assert "a commit that this session did not make" in steps[6]
    assert "the owner" in steps[8]
    assert re.findall(r"\{(?!run:)", "\n".join(lines)) == []


def test_the_third_step_of_the_dispatch_checklist_stops_a_stalled_task_and_a_halted_layer():
    lines = body("orchestration.md").split("### Step 3 ")[1].split("\n---\n")[0].split("\n")
    items = [line for line in lines if line.startswith("- [ ] <!-- REQUIRED when: spec version is 2 --> ")]
    assert len(items) == 2
    assert items[0].endswith(
        "After two resumes with no new output, record BLOCKED. When two tasks of one layer halt for the same cause, "
        "stop the layer and report the cause. Before the next dispatch, confirm that each `FLAG:` bullet of the "
        "return has a row in Recovery, and that each flag for the next task reads `ROUTED`.")
    assert "Tier 1" in items[1] and "Tier 2" in items[1] and "Tier 3" in items[1]


def test_one_verdict_item_stays_for_version_1():
    text = body("orchestration.md")
    items = [line for line in text.split("\n") if line.startswith("- [ ] Recompute the runner's verdict label")]
    assert len(items) == 1 and items[0].endswith("<!-- REQUIRED when: spec version is 1 -->")
    assert len([line for line in text.split("\n") if "status --short" in line and "each repository" in line]) == 1


def test_an_orchestration_without_the_closing_steps_of_version_2_gets_no_finding(tmp_path):
    files = sp.render_all(make_spec(), TEMPLATES)[0]
    name = next(name for name in files if name.endswith("-Orchestration.md"))
    old = [line for line in files[name].split("\n") if not line.startswith("- [ ] <!-- REQUIRED when: spec version is 2")]
    assert old == files[name].split("\n")
    root = tmp_path / "Exec-QZX"
    (tmp_path / "Scaffold-QZX").mkdir()
    for lines, found in ((old, 0), ([line for line in old if "**Git commit and push**" not in line], 1)):
        sp.write_tree({**files, name: "\n".join(lines)}, root)
        done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "scaffold_deviations.py"), "check", str(root),
                               "--templates", str(TEMPLATES)], capture_output=True, text=True, check=False)
        assert done.stdout.splitlines()[-1] == f"deviations: A=0 B={found} C=0"
        shutil.rmtree(root)


# ---- task file

# The author markers of a version 1 task, in file order. An older bodies file fills each one by its name.
TASK_MARKERS = [
    "turn extra calls", "turn dispatches", "Clear, specific goal for this task - what must be accomplished", "O", "W",
    *["file:line list, or 0", "hits above, or the control id and its count", "yes / no — reason"] * 4,
    "test groups needing an explicit opt-out; construction sites that ship the change",
    "hits above, or the control id and its count", "yes / no — reason",
    "definition pattern", "definition path", "call pattern", "production path", "symbol", "pin helper or pin test class",
    "test path", "old behaviour wording", "documents and manifests path", "type name", "tests and production path",
    "pattern of the zero-hit row", "one file known to match", "table_name",
    "Step 1 - specific action", "Step 2 - specific action", "Step 3 - specific action", "prior-delta-marker",
    "field_name", "how it is used in this task", "source_field_name", "ddl_column_name", "type", "default", "1-line note",
    "helper_name_1", "1-line purpose", "helper_name_2", "1-line purpose", "helper_name_3", "why not used",
    "What the subagent should produce - be specific about format and content", "## Heading 1", "## Heading 2",
    "symbol or location", "quoted text", "why it may now be false", "per_type_lint_cmd",
    "Measurable criterion 1", "Measurable criterion 2", "n", "verbatim quote", "gate",
    "body-block-min", "body-block-max", "Special instructions, edge cases, or context the agent needs",
]
# The callouts that teach the author a rule. A script checks the same rule on the typed fields of version 2.
TEACHING_CALLOUTS = (
    "The Context subtotal is a strict identity, not a prose estimate",
    "No `~?` Placeholders in Token Estimates",
    "Every Verification Command Names Its Owner",
    "Every Verification Commands Block Declares Its Working Directory",
    "Diff-Derived Verification Commands Are Baseline-Scoped",
    "Anchors and Rewrites Name the Write-Set",
    "A Live-Tree Figure Is a Census Placeholder",
    "Every Before/After Gate Records Its Measured Pre-Edit Value",
)
TASK_CONDITIONS = {
    "Comparison-Task Coverage Row": "criteria has full list",
    "Change-Surface Census": "changes has any",
    "Schema Pin": "outputs has sql",
    "Field Mapping": "outputs has sql",
    "USED-Helper Enumeration": "changes has copy",
    "Verification Commands": "spec version is 2",
    "Cross-Sprint Prerequisite Grep Gate": "spec version is 1",
    "Per-File-Type Commands": "spec version is 1",
    "Measured Output-Size Gate": "spec version is 1",
    "Claims": "claims has any",
    "Rules of the Repositories": "rules has any",
    "References Moved That May Now Be False": "changes has move",
    "Verbatim-Copy Line-Count Range": "changes has move",
    "A Command Over the Foreground Ceiling Carries a Poll and a Stall Rule": "runs has long",
    "Connectivity Precheck Placement": "effects has any",
    "Every Verification Command, Before It Ships": "spec version is 1",
    **dict.fromkeys(TEACHING_CALLOUTS, "spec version is 1"),
}


@cache
def rendered_task():
    files = sp.render_all(make_spec(), TEMPLATES)[0]
    return next(text for name, text in files.items() if name.endswith("-ParseRows.md"))


def first_conditions(text):
    """{title: condition} of the headings and callouts whose first mark names a condition."""
    found = {}
    for line in text.split("\n"):
        m = re.match(r"(?:#{2,3}|> \[!\w+\]) ([^<]+?) <!-- REQUIRED when: ([^<>]+) -->", line)
        if m:
            found[re.sub(r" \(Required (?:when|for) .*\)$", "", m.group(1))] = m.group(2)
    return found


def test_a_version_1_task_holds_each_author_marker_in_its_old_order():
    assert pb.MARKER_RE.findall(rendered_task()) == TASK_MARKERS


def test_a_rendered_task_holds_no_pair_comment():
    assert "from: " not in "".join(re.findall(r"<!--.*?-->", rendered_task(), re.DOTALL))


def test_the_task_header_links_its_orchestration_and_shows_its_review():
    head = rendered_task().split("\n---\n", 1)[0].split("\n")
    assert "**Orchestration:** [QZX-S01-01-Orchestration.md](QZX-S01-01-Orchestration.md)" in head
    assert "**Review:** not reviewed" in head


def test_the_expected_output_names_the_parts_of_each_output():
    text = body("task-file.md")
    lines = section(text, "## Expected Output <!-- REQUIRED -->")
    header = ["Output", "Part", "Kind", "Comes from", "Criterion", "Read by"]
    assert table(lines)[0] == header
    assert table(pair("\n".join(lines), "parts"))[0] == header
    lead = lines[lines.index("<!-- from: parts -->") - 2]
    assert "literal name" in lead and "fixed words" in lead


def test_the_claims_and_the_rules_close_the_required_context():
    lines = section(body("task-file.md"), "## Required Context <!-- REQUIRED -->")
    assert [line for line in lines if line.startswith("### ")][-2:] == [
        "### Claims <!-- REQUIRED when: claims has any -->",
        "### Rules of the Repositories <!-- REQUIRED when: rules has any -->"]
    assert table(pair("\n".join(lines), "claims"))[0] == [
        "Id", "Claim", "Value", "What was counted", "Tool", "Commit", "Date"]


@pytest.mark.parametrize("name", ["effects", "claims", "rules", "parts"])
def test_a_version_2_pair_of_the_task_file_holds_no_author_marker(name):
    assert "{" not in "\n".join(pair(body("task-file.md"), name))


def test_the_measured_line_stands_between_the_reads_and_the_subtotal():
    text = body("task-file.md")
    between = text.split("<!-- /from: reads -->")[1].split("<!-- from: subtotal -->")[0]
    lines = [line for line in re.sub(r"<!--.*?-->", "", between, flags=re.DOTALL).split("\n") if line.strip()]
    assert len(lines) == 1 and lines[0].startswith("**Measured:**")


def pair_gaps(text):
    """What of the commands and the criteria stands outside its `from` pair, or with no pair at all."""
    wanted = {"checks": ("**Working directory:**", "> **Before:**", "> {cmd_before_1}", "> **After:**", "> {cmd_after_3}"),
              "criteria": ("- [ ] {Measurable criterion 1}", "- [ ] {Measurable criterion 2}", "- [ ] Discharges")}
    gaps = []
    for name, starts in wanted.items():
        inside = pair(text, name) if f"<!-- from: {name} -->\n" in text else []
        gaps.extend(start for start in starts if not any(line.startswith(start) for line in inside))
    return gaps


def test_the_commands_and_the_criteria_stand_in_a_pair():
    text = body("task-file.md")
    assert pair_gaps(text) == []
    without = re.sub(r"<!-- /?from: (?:checks|criteria) -->\n", "", text)
    assert len(pair_gaps(without)) == 8


def test_no_typed_criterion_or_command_stands_outside_its_pair():
    text = rest = body("task-file.md")
    for name in ("checks", "criteria"):
        rest = rest.replace("\n".join(pair(text, name)), "")
    assert not re.search(r"(?m)^(?:> |- \[ \] )\{(?:cmd_|Measurable criterion)", rest)


@pytest.mark.parametrize("title", TEACHING_CALLOUTS)
def test_a_teaching_callout_holds_for_version_1_only(title):
    assert f"> [!constraint] {title} <!-- REQUIRED when: spec version is 1 -->" in body("task-file.md").split("\n")


def test_each_conditional_block_of_the_task_file_names_its_condition():
    found = first_conditions(body("task-file.md"))
    assert found.pop("Notes for Agent") == "spec version is 2"
    assert found == TASK_CONDITIONS


def test_a_version_1_spec_still_omits_a_heading_with_two_marks():
    names = ["Schema Pin", "USED-Helper Enumeration", "Verification Commands"]
    assert set(names) <= set(pb.omittable_names(TEMPLATES)["task"])
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["omit_sections"] = names
    assert pb.omit_plan(spec, pb.omittable_names(TEMPLATES))[1] == []


def test_the_required_context_keeps_the_two_record_forms_of_version_1():
    assert set(sp.resolution_forms(body("task-file.md"))) == {"span", "command"}


def test_the_task_file_accepts_a_whole_execution_input_with_a_purpose():
    rows = [line for line in body("task-file.md").split("\n") if "whole file, for" in line]
    assert len(rows) == 1 and "**YES**" in rows[0] and "more than half" in rows[0]


# ---- sprint plan

def plain(text):
    """A template body without its marks and its other comments."""
    return re.sub(r" *<!--.*?-->", "", text, flags=re.DOTALL)


def rendered(ending):
    return next(text for name, text in sp.render_all(make_spec(), TEMPLATES)[0].items() if name.endswith(ending))


def test_the_write_set_has_a_column_for_the_action_the_section_and_the_growth():
    header = ["Path", "Task", "Role", "Action", "Section", "Growth", "KiB", "~Tokens"]
    rows = table(pair(body("sprint-plan.md"), "write_set"))
    assert rows[0] == header
    assert {len(row) for row in rows} == {8}
    shown = table(section(rendered("-Sprint-Plan.md"), "## Write-Set <!-- REQUIRED -->"))
    assert shown[0] == header
    assert {len(row) for row in shown} == {8}


@pytest.mark.parametrize("name", ["handlers/plan-scaffolding.md", "agents/sprint-scaffolder.md"])
def test_an_instruction_for_the_write_set_keeps_the_rendered_header(name):
    text = (TEMPLATES.parent / name).read_text(encoding="utf-8")
    line = next(line for line in text.split("\n") if "`## Write-Set` table" in line and "write-back fills" in line)
    assert "rendered header" in line
    assert "the task's outputs" in line and all(f"`{column}`" in line for column in ("Action", "Section", "Growth"))
    assert "| Path |" not in text


def test_the_sprint_plan_links_its_master_plan_and_shows_its_review():
    head = rendered("-Sprint-Plan.md").split("\n---\n", 1)[0].split("\n")
    at = head.index("**Master Plan:** [QZX-Master-Plan.md](../QZX-Master-Plan.md)")
    assert head[at + 1] == "**Review:** not reviewed"


def test_each_session_row_of_the_sprint_plan_links_its_orchestration():
    names = [row[2] for row in table(pair(body("sprint-plan.md"), "sessions"))[2:]]
    assert names == [f"[{{SessionName}}](Session-{n}-{{SessionName}}/{{ABBREV}}-S{{XX}}-{n}-Orchestration.md)"
                     for n in ("01", "02")]


def test_a_session_block_of_the_sprint_plan_holds_its_objective_its_tasks_and_its_requirements():
    text = body("sprint-plan.md")
    assert pair(text, "objective") == ["**Objective:** {What this session accomplishes}"]
    assert table(pair(text, "tasks"))[0] == ["#", "Task", "Agent", "Est. Tokens", "Depends On"]
    assert pair(text, "key_requirements") == ["- {Requirement 1}", "- {Requirement 2}"]
    assert rendered("-Sprint-Plan.md").count("\n**Objective:** ") == len(make_spec()["sprints"][0]["sessions"])


@pytest.mark.parametrize(("title", "condition", "old_mark"), [
    ("## Cross-Sprint File Touches", "outputs has shared", "<!-- OPTIONAL — include when"),
    ("## Consumes", "facts has earlier", "<!-- REQUIRED when Prerequisites"),
])
def test_a_conditional_section_of_the_sprint_plan_keeps_its_older_mark_last(title, condition, old_mark):
    line = next(line for line in body("sprint-plan.md").split("\n") if line.startswith(title + " "))
    assert line.startswith(f"{title} <!-- REQUIRED when: {condition} --> {old_mark}")


def test_the_deliverables_total_stands_with_its_table():
    lines = pair(body("sprint-plan.md"), "deliverables")
    assert table(lines)[0] == ["#", "Deliverable", "Class", "Producer", "Description"]
    assert lines[-1].startswith("**Total: ")


# ---- recovery file

def test_the_recovery_header_links_its_orchestration_and_shows_its_review():
    head = rendered("-Recovery.md").split("\n---\n", 1)[0].split("\n")
    at = head.index("**Orchestration:** [QZX-S01-01-Orchestration.md](QZX-S01-01-Orchestration.md)")
    assert head[at + 1] == "**Review:** not reviewed"


def test_the_base_slot_and_the_commit_pin_hold_one_row_per_repository():
    text = body("recovery.md")
    findings = section(text, f"## Key Findings {VERSION_2}")
    (lead,) = pair("\n".join(findings), "received")
    assert "names no base" in lead and "`BASE`" in lead and "per repository" in lead
    pin = section(text, f"## Session Commit Pin {VERSION_2}")
    rows = table(pair("\n".join(pin), "commit_pin"))
    assert rows[0] == ["Repository", "Session commit", "Push state", "Recorded At"]
    assert rows[2][1:] == ["-", "not pushed", "-"]
    assert "one row per repository" in " ".join(pin).lower()


@pytest.mark.parametrize("name", ["base", "census", "consumes"])
def test_a_slot_of_the_key_findings_is_an_empty_pair(name):
    findings = "\n".join(section(body("recovery.md"), f"## Key Findings {VERSION_2}"))
    assert "*Populated as steps complete*" in findings
    assert pair(findings, name) == []


def test_the_recovery_gate_table_holds_the_approved_caps():
    line = next(line for line in body("recovery.md").split("\n") if line.startswith("## User-Action Gate"))
    assert line.startswith("## User-Action Gate <!-- REQUIRED when: gates has any --> <!-- OPTIONAL")
    rows = table(pair(body("recovery.md"), "gates"))
    assert rows[0] == ["Gate", "Status", "Date Asked", "Answer", "Approved Caps"]
    assert {len(row) for row in rows} == {5}


def older_recovery(text):
    """A Recovery file as the build wrote it before the links, the slots and the row per repository."""
    text, linked = re.subn(r"(?m)^\*\*(?:Orchestration|Review):\*\* .*\n", "", text)
    text, based = re.subn(r"(?m)^\*[^\n]*names no base.*\n\n?", "", text)
    text, pinned = re.subn(r"(?m)^\| Repository \|[^\r\n]*\n[^\r\n]*\n[^\r\n]*",
                           "| Field | Value |\n|-------|-------|\n| Session commit | - |\n"
                           "| Push state | not pushed |\n| Recorded At | - |", text)
    text, marked = re.subn(r"(?m)^(## .*?) <!-- REQUIRED when: [^>]*-->", r"\1", text)
    assert (linked, based, pinned) == (2, 1, 1) and marked > 10
    return text


@pytest.mark.parametrize("change", [lambda text: text, older_recovery], ids=["new", "older"])
def test_the_closeout_closes_a_new_and_an_older_recovery_file(change):
    case = closeout.TestNoFlags("test_the_empty_template_flag_table_leaves_every_flag_file_alone")
    case.setUp()
    try:
        case.recovery.write_text(change(rendered("-Recovery.md")).replace("QZX", "ALP"), encoding="utf-8", newline="\n")
        code, out = case.apply()
        assert code == 0, out
        assert case.status(case.recovery, "Session Status") == "COMPLETE"
    finally:
        case.doCleanups()


# ---- sprint signoff

VERDICT_RE = re.compile(r"\b(?:PASS|PARTIAL|FAIL)\b")


def test_no_table_cell_of_a_new_signoff_holds_a_verdict():
    text = body("sprint-signoff.md")
    rows = [line for line in text.split("\n") if line.startswith("|")]
    assert len(rows) > 8
    assert [row for row in rows if VERDICT_RE.search(row)] == []
    for name, column in (("sessions", "Verdict"), ("anchors", "Result")):
        header, _line, *data = table(pair(text, name))
        assert data and {row[header.index(column)] for row in data} == {"not run"}


def test_the_signoff_header_holds_the_status_the_review_and_the_sprint_plan_link():
    head = body("sprint-signoff.md").split("\n---\n", 1)[0].split("\n")
    fields = [line for line in head if line.startswith("**")]
    assert fields[-3:] == ["**Status:** NOT STARTED", "**Review:** not reviewed", "**Sprint Plan:** [{file name}]({path})"]
    assert pair(body("sprint-signoff.md"), "links") == fields[-1:]


def test_each_session_row_of_the_signoff_links_its_orchestration():
    rows = table(pair(body("sprint-signoff.md"), "sessions"))[2:]
    assert rows and all(re.fullmatch(r"\[\{[^}]+\}\]\(\{path\}\)", row[1]) for row in rows)


def test_an_anchor_row_states_its_criterion_command_folder_and_expected_value():
    header = table(pair(body("sprint-signoff.md"), "anchors"))[0]
    assert header == ["#", "Exit Criterion (verbatim)", "Mechanical Anchor", "Folder", "Expect", "Phase", "Pre-Change",
                      "Branches", "Result"]
    assert "{verbatim block of EI exit criteria, e.g.:" in pair(body("sprint-signoff.md"), "criteria")


# ---- session summary

def test_only_the_run_decides_on_the_two_parts_of_the_context_notes():
    lines = section(body("summary-template.md"), f"## Context Notes {VERSION_2}")
    assert [line for line in lines if line.startswith("### ")] == [
        "### Scope-Expansion Decisions <!-- OPTIONAL -->", "### Cross-Task Coordination Flags <!-- OPTIONAL -->"]


# ---- scaffolded master plan

def test_each_child_file_of_a_scaffolded_master_plan_has_its_link():
    text = body("scaffolding-master-plan.md")
    inputs = [row[1] for row in table(pair(text, "input_lines"))[2:]]
    assert inputs == [f"[`{path}`]({path})" for path in (
        f"Sprint-{n}-{{Name}}/{{ABBREV}}-S{n}-Execution-Input.md" for n in ("01", "02"))]
    names = [row[1] for row in table(pair(text, "sprints"))[2:]]
    assert names == [f"[{{SprintName}}](Sprint-{n}-{{SprintName}}/{{ABBREV}}-S{n}-Sprint-Plan.md)" for n in ("01", "02")]


def test_both_item_tables_of_a_scaffolded_master_plan_follow_its_dependencies():
    text = body("scaffolding-master-plan.md")
    titles = [plain(line) for line in text.split("\n") if line.startswith("## ")]
    at = titles.index("## Dependencies")
    assert titles[at + 1:at + 3] == ["## Decisions (Locked)", "## Requirement Traceability"]
    heading = "## Requirement Traceability <!-- REQUIRED when: items has any -->"
    assert section(text, heading) == section(body("master-plan.md"), heading)
    assert text.split("\n---\n", 1)[0].count("\n**Review:** not reviewed") == 1
