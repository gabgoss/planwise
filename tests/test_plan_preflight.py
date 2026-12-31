#!/usr/bin/env python3
"""Tests for scripts/plan_preflight.py (the `/planwise plan` card behind the skill's injected line).

The router runs as a subprocess, as the skill runs it, with `cwd` set to a
fixture project under `tmp_path`. No test reads the live project.

Run from the project root:
    python -B -m pytest -q -c cloned-repos/planwise/pytest.ini cloned-repos/planwise/tests/test_plan_preflight.py
"""

import contextlib
import hashlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True

REPO_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_DIR / "plugins" / "planwise" / "scripts"
SCRIPT = SCRIPTS_DIR / "skill_preflight.py"

sys.path.insert(0, str(SCRIPTS_DIR))

import config_loader
import plan_preflight
import scaffold_plan
import skill_preflight
from generate_plans_index import TABLE_SEPARATOR, render_plans_index

PLAN_BEGIN = "<!-- planwise:plan:begin -->"
PLAN_END = "<!-- planwise:plan:end -->"
PLAN_FALLBACK = "PLANWISE_PLAN_FALLBACK:"
NEW_FIELDS = ("context.plan_authoring", "context.plan_inline_max_sessions", "token_saver", "index_shape", "abbreviations_in_use", "fill_inventory")
NEXT_SENTENCES = (
    ("the config, index gate and abbreviations above are already resolved: "
     "do not re-read config.yaml or the plans index"),
    "in the numbered steps above, do not Read a template",
    "in the numbered steps above, do not Write a task file; write bodies",
)
NEXT_AFTER_DESIGN = ("these steps start after the plan handler's Design Document Step, which may Read the "
                     "plan-mode file and Write {Abbrev}-Design-Document.md")
CONFIG_YAML = (
    "project:\n"
    '  name: "CardFixtureProject"\n'
    '  planwise_root: "planwise"\n'
    '  plans_dir: "Plans"\n'
    '  lessons_dir: "LessonsLearned"\n'
    "  index_files:\n"
    '    plans: "00-Index-Plans.md"\n'
    '    lessons: "00-Index-LessonsLearned.md"\n'
    f"plugin_root: '{(REPO_DIR / 'plugins' / 'planwise').as_posix()}'\n"
    "context:\n"
    "  token_saver: true\n"
    "  plan_authoring: inline\n"
)
LEGACY_PLANS_INDEX = (
    "# Plans Index\n\n"
    "Hand-written list of plans.\n\n"
    "| Abbrev | Name | Status |\n"
    "|---|---|---|\n"
    "| OLD | Older | COMPLETE |\n"
)
FILL_RE = re.compile(r"<!-- FILL: \{(.+?)\} -->")


def run_router(cwd):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "plan", "", ""],
        capture_output=True, text=True, encoding="utf-8", cwd=str(cwd), timeout=120, check=False)


def block(stdout):
    lines = [ln for ln in stdout.splitlines() if ln]
    start = lines.index(PLAN_BEGIN)
    return lines[start:]


def field(lines, key):
    hits = [ln.split(": ", 1)[1] for ln in lines if ln.startswith(f"{key}: ")]
    assert len(hits) == 1, (key, lines)
    return hits[0]


def write_generated_plans_index(planwise_dir, plans):
    config = config_loader.load_config(config_path=planwise_dir / "config.yaml")
    frame = render_plans_index(config).frame
    rows = "".join(f"| {a} | {n} | {s} | 2026-01-01 | 2026-01-01 | {n}/ |\n" for a, n, s in plans)
    text = frame.replace(TABLE_SEPARATOR + "\n", TABLE_SEPARATOR + "\n" + rows, 1)
    (planwise_dir / "Plans" / "00-Index-Plans.md").write_text(text, encoding="utf-8")
    for abbrev, name, status in plans:
        mp_dir = planwise_dir / "Plans" / name
        mp_dir.mkdir(parents=True, exist_ok=True)
        body = f"# {abbrev} Master Plan\n\n**Status:** {status}\n**Created:** 2026-01-01\n\n*Last Updated: 2026-01-01*\n"
        (mp_dir / f"{abbrev}-Master-Plan.md").write_text(body, encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    planwise_dir = tmp_path / "planwise"
    (planwise_dir / "Plans").mkdir(parents=True)
    (planwise_dir / "config.yaml").write_text(CONFIG_YAML, encoding="utf-8")
    write_generated_plans_index(planwise_dir, [("BBB", "Beta", "IN_PROGRESS"), ("AAA", "Alpha", "COMPLETE")])
    return tmp_path


def tree_sha256(root):
    """One sha256 over every file's relative path and bytes under `root`, skipping `.git`."""
    digest = hashlib.sha256()
    for path in sorted(p for p in Path(root).rglob("*") if ".git" not in p.relative_to(root).parts):
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8") + b"\0")
        if path.is_file():
            digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def numbered_steps(lines):
    """The numbered lines after `NEXT:`, with their numbers stripped."""
    start = next(i for i, ln in enumerate(lines) if ln.startswith("NEXT:"))
    return [ln.split(". ", 1)[1] for ln in lines[start + 1:] if re.match(r"^\d\. ", ln)]


def assert_size_gate(lines, step, threshold):
    """`step` is the inline route of the plan size gate at `threshold`, the value the card prints."""
    assert field(lines, "context.plan_inline_max_sessions") == str(threshold)
    assert f"plan_size line of keys: when sessions is at most {threshold}, write " in step
    assert "<bodies-dir>/{Abbrev}-bodies-plan.md" in step
    assert "<bodies-dir>/{Abbrev}-bodies-S{XX}-{YY}.md per session inline" in step
    assert "go to the lint step and skip the steps between" in step
    # the skipped steps hold the open-question step and the notes file, so the gate names both
    assert "Settle every open question before you write a body" in step
    assert "Only a plan chain writes the notes file here" in step
    # the planned cost prints on both routes, with the agent figure of the configured mode
    mode = field(lines, "context.plan_authoring")
    agents = {"delegated": "{agents_delegated}", "workflow": "{agents_workflow_max}"}[mode]
    assert f"On either route, first copy the Planned: line of keys into your reply. It reads {plan_preflight.PLANNED_LINE}, " in step
    assert f"with route inline and agents 0, or route {mode} and agents {agents}. " in step
    # the opt-in answer and the fallback can each change the route after the line printed
    assert step.endswith("Print it again with the new values when a later step changes the route")


@pytest.mark.parametrize("mode", ["inline", "delegated", "workflow"])
def test_card_commands_all_name_the_config(project, mode):
    """`keys` prints the Planned line only with --config, and the three commands then cut the same names."""
    config = project / "planwise" / "config.yaml"
    config.write_text(CONFIG_YAML.replace("plan_authoring: inline", f"plan_authoring: {mode}"), encoding="utf-8")
    steps = numbered_steps(block(run_router(project).stdout))
    commands = [step for step in steps if 'plan_build.py" ' in step]
    assert [step.split('plan_build.py" ')[1].split()[0] for step in commands] == ["keys", "lint", "build"]
    for step in commands:
        assert f'--config "{config.as_posix()}"' in step


def run_card_in_process(project, monkeypatch):
    """Run `skill_preflight.run(['plan'])` here with `project` as the working directory. Returns (stdout, stderr)."""
    monkeypatch.chdir(project)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        skill_preflight.run(["plan", "", ""])
    return block(out.getvalue()), err.getvalue()


def test_card_prints_the_five_new_fields_once_each(project):
    proc = run_router(project)
    assert (proc.returncode, proc.stderr) == (0, "")
    lines = block(proc.stdout)
    assert lines[-1] == PLAN_END
    assert PLAN_FALLBACK not in proc.stdout
    for key in NEW_FIELDS:
        assert sum(ln.startswith(f"{key}: ") for ln in lines) == 1, key
    assert field(lines, "context.plan_authoring") == "inline"
    assert field(lines, "token_saver") == "true"
    assert field(lines, "abbreviations_in_use") == "AAA, BBB"


def test_the_handler_lists_every_card_field():
    handler = (SCRIPTS_DIR.parent / "handlers" / "plan.md").read_text(encoding="utf-8")
    listed = handler.split("the card fields from the block (")[1].split(")")[0]
    assert re.findall(r"`([^`]+)`", listed) == list(NEW_FIELDS)


def test_card_keeps_the_eight_gate_lines_first_and_unchanged(project):
    lines = block(run_router(project).stdout)
    assert lines[1:9] == skill_preflight.plan_block_lines(project)
    assert lines[9].startswith("context.plan_authoring: ")


def test_card_index_verdict_on_a_generated_and_a_legacy_index(project):
    lines = block(run_router(project).stdout)
    assert field(lines, "index_shape").startswith("any_legacy=false ")
    assert "plans=generated" in field(lines, "index_shape")

    (project / "planwise" / "Plans" / "00-Index-Plans.md").write_text(LEGACY_PLANS_INDEX, encoding="utf-8")
    lines = block(run_router(project).stdout)
    assert field(lines, "index_shape").startswith("any_legacy=true ")
    assert "plans=legacy" in field(lines, "index_shape")


def test_card_legacy_index_prints_the_gate_line_and_no_next(project):
    (project / "planwise" / "Plans" / "00-Index-Plans.md").write_text(LEGACY_PLANS_INDEX, encoding="utf-8")
    lines = block(run_router(project).stdout)
    assert not any(ln.startswith("NEXT:") for ln in lines)
    gate = [ln for ln in lines if ln.startswith("INDEX GATE FIRST: ")]
    assert len(gate) == 1
    assert "plans index is hand-authored" in gate[0]
    assert "references/index-shape-gate.md" in gate[0]
    assert "Nothing above is resolved for building" in gate[0]
    assert field(lines, "abbreviations_in_use") == "(unavailable: legacy index)"


def test_card_inventory_counts_equal_the_renderer_distinct_names(project):
    files, rec = scaffold_plan.render_all(plan_preflight.INVENTORY_SPEC)
    expected = {}
    for rel, text in files.items():
        kind = scaffold_plan.file_kind(rel)
        if kind:
            expected.setdefault(kind, set()).update(FILL_RE.findall(text))
    # The inventory spec has one session, so it renders no Sprint Signoff, whose places hold no FILL marker either.
    assert set(expected) == set(scaffold_plan.TEMPLATE_FILES) - {"signoff"}
    # Recovery renders no FILL marker for the inventory spec, which has no optional sections.
    assert expected["recovery"] == set()
    for kind, names in expected.items():
        if kind != "recovery":
            assert names, kind  # every other kind renders a FILL marker, so its count is not vacuous
    for kind, names in expected.items():
        fills = {n for n, c in rec.classes(kind).items() if c == "fill"}
        assert fills <= names, kind  # every name the recorder classes as fill reaches the text as a marker
    lines = block(run_router(project).stdout)
    shown = dict(pair.split("=") for pair in field(lines, "fill_inventory").split())
    assert {k: int(v) for k, v in shown.items()} == {**{k: len(v) for k, v in expected.items()}, "signoff": 0}


def test_card_inline_next_mirrors_the_default_path(project):
    lines = block(run_router(project).stdout)
    assert sum(ln.startswith("NEXT:") for ln in lines) == 1
    assert "NEXT: inline" in lines
    assert lines[lines.index("NEXT: inline") + 1] == NEXT_AFTER_DESIGN  # the scope line follows the NEXT line
    assert "names sweep" in lines[lines.index("NEXT: inline") + 2]  # before the first numbered step
    steps = numbered_steps(lines)
    assert len(steps) == 5
    assert 'plan_build.py" keys --spec ' in steps[0]
    assert "copy the Planned: line of keys into your reply" in steps[1]
    assert f"{plan_preflight.PLANNED_LINE}, with route inline and agents 0" in steps[1]
    assert "Settle every open question before you write a body" in steps[1]
    assert "<bodies-dir>/{Abbrev}-bodies-plan.md" in steps[2]
    assert "<bodies-dir>/{Abbrev}-bodies-S{XX}-{YY}.md per session" in steps[2]
    assert 'plan_build.py" lint --spec <spec.json> --bodies-dir <bodies-dir>' in steps[3]
    assert "until exit 0" in steps[3]
    assert 'plan_build.py" build --spec ' in steps[4]
    assert f'--config "{(project / "planwise" / "config.yaml").as_posix()}"' in steps[4]
    for sentence in NEXT_SENTENCES:
        assert sentence in lines, sentence
    assert any(ln.startswith("when mcp__planwise__build_plan is listed, call it") for ln in lines)
    assert not any(ln.startswith("when the Workflow tool is listed") for ln in lines)  # delegated branch only
    assert not any("sessions is at most" in step for step in steps)  # the inline mode is already the inline route
    assert plan_preflight.NEXT_RUNS not in lines  # the inline route starts no agent


def test_card_delegated_next_follows_the_delegated_loop(project):
    config = project / "planwise" / "config.yaml"
    config.write_text(CONFIG_YAML.replace("plan_authoring: inline", "plan_authoring: delegated"), encoding="utf-8")
    lines = block(run_router(project).stdout)
    assert field(lines, "context.plan_authoring") == "delegated"
    assert "NEXT: delegated" in lines
    assert lines[lines.index("NEXT: delegated") + 1] == NEXT_AFTER_DESIGN
    assert "names sweep" in lines[lines.index("NEXT: delegated") + 2]  # before the first numbered step
    steps = numbered_steps(lines)
    assert len(steps) == 7
    assert 'plan_build.py" keys --spec ' in steps[0]
    assert_size_gate(lines, steps[1], 1)  # an absent key reads as 1
    assert "{Abbrev}-bodies-plan.md inline" in steps[2]
    assert "{Abbrev}-PlanNotes.md from templates/plan-notes.md" in steps[3]
    assert "planwise:plan-author" in steps[4] and "run_in_background: false" in steps[4]
    assert 'plan_build.py" lint --spec ' in steps[5]
    assert 'plan_build.py" build --spec ' in steps[6]
    assert NEXT_SENTENCES[0] in lines
    assert any(ln.startswith("when mcp__planwise__build_plan is listed, call it") for ln in lines)
    assert NEXT_SENTENCES[1] not in lines  # the delegated loop reads templates/plan-notes.md
    assert "in the numbered steps above, do not Read a template other than templates/plan-notes.md" in lines
    assert NEXT_SENTENCES[2] in lines
    workflow = [ln for ln in lines if ln.startswith("when the Workflow tool is listed")]
    assert len(workflow) == 1
    assert "call the Workflow tool with name planwise:plan-bodies (a workflow, not a skill)" in workflow[0]
    assert "/planwise:plan-bodies" not in workflow[0]  # the slash form sends a caller to the Skill tool
    # the opt-in question comes right before the dispatch step, and never for a plan the size gate routed inline
    dispatch = next(n for n, step in enumerate(steps, 1) if "dispatch planwise:plan-author" in step)
    assert f"before step {dispatch}, " in workflow[0]
    assert plan_preflight.NEXT_RUNS in lines  # one line for every path of the mode
    assert "the plan_size step did not route the plan inline" in workflow[0]


def test_card_workflow_next_launches_without_the_question(project):
    config = project / "planwise" / "config.yaml"
    config.write_text(CONFIG_YAML.replace("plan_authoring: inline", "plan_authoring: workflow"), encoding="utf-8")
    lines = block(run_router(project).stdout)
    assert field(lines, "context.plan_authoring") == "workflow"
    assert "NEXT: workflow" in lines
    steps = numbered_steps(lines)
    assert len(steps) == 9
    assert 'plan_build.py" keys --spec ' in steps[0]
    assert_size_gate(lines, steps[1], 1)  # an absent key reads as 1
    assert "{Abbrev}-bodies-plan.md inline" in steps[2]
    assert "{Abbrev}-PlanNotes.md from templates/plan-notes.md" in steps[3]
    assert "Open Question" in steps[4] and "## Decisions" in steps[4]
    assert "planwise:plan-bodies" in steps[5] and "(a workflow, not a skill)" in steps[5]
    assert "/planwise:plan-bodies" not in steps[5]
    assert "scriptPath" in steps[5] and "workflows/plan-bodies.js" in steps[5]
    # after the workflow returns, the card points to the plan handler's yes path
    assert "plan handler's yes path" in steps[6]
    for name in ("clean_sessions", "caller_actions", "open_questions", "Plan Boundary Note"):
        assert name in steps[6]
    assert 'plan_build.py" lint --spec ' in steps[7] and "until exit 0" in steps[7]
    assert 'plan_build.py" build --spec ' in steps[8]
    assert not any(ln.startswith("when the Workflow tool is listed") for ln in lines)  # the delegated opt-in line
    fallback = [ln for ln in lines if "planwise:plan-author" in ln and not ln[0].isdigit()]
    assert len(fallback) == 1
    assert fallback[0] == plan_preflight.NEXT_WORKFLOW_FALLBACK
    assert plan_preflight.NEXT_RUNS in lines  # one line for every path of the mode
    assert plan_preflight.NEXT_RUNS.startswith("when the plan has a notes file, ")  # a small plan writes none
    assert "the plan_size step did not route the plan inline" in fallback[0]
    assert any(ln.startswith("when mcp__planwise__build_plan is listed, call it") for ln in lines)
    assert "in the numbered steps above, do not Read a template other than templates/plan-notes.md" in lines
    assert lines[lines.index("NEXT: workflow") + 1] == NEXT_AFTER_DESIGN
    assert "names sweep" in lines[lines.index("NEXT: workflow") + 2]  # before the first numbered step
    assert NEXT_SENTENCES[0] in lines


@pytest.mark.parametrize("mode", ["delegated", "workflow"])
@pytest.mark.parametrize("value", [0, 3])
def test_card_size_gate_carries_the_configured_threshold(project, mode, value):
    config = project / "planwise" / "config.yaml"
    config.write_text(CONFIG_YAML.replace("plan_authoring: inline", f"plan_authoring: {mode}\n  plan_inline_max_sessions: {value}"),
                      encoding="utf-8")
    lines = block(run_router(project).stdout)
    assert_size_gate(lines, numbered_steps(lines)[1], value)


def test_card_absent_key_reads_workflow(project):
    config = project / "planwise" / "config.yaml"
    config.write_text(CONFIG_YAML.replace("  plan_authoring: inline\n", ""), encoding="utf-8")
    assert "plan_authoring" not in config.read_text(encoding="utf-8")
    lines = block(run_router(project).stdout)
    assert field(lines, "context.plan_authoring") == "workflow"
    assert "NEXT: workflow" in lines


def test_card_absent_index_prints_a_distinct_unavailable_value(project):
    (project / "planwise" / "Plans" / "00-Index-Plans.md").unlink()
    lines = block(run_router(project).stdout)
    assert field(lines, "abbreviations_in_use") == "(unavailable: absent index)"
    assert NEXT_SENTENCES[0] not in lines  # the abbreviations are not resolved
    assert any("abbreviations_in_use is unavailable" in ln for ln in lines)


def test_card_counts_an_abbreviation_with_only_a_master_plan(project):
    plans = project / "planwise" / "Plans"
    (plans / "Gamma").mkdir()
    (plans / "Gamma" / "CCC-Master-Plan.md").write_text("# CCC Master Plan\n", encoding="utf-8")
    (plans / "Delta" / "Meta-DDD").mkdir(parents=True)
    (plans / "Delta" / "Meta-DDD" / "DDD-META-Master-Plan.md").write_text("# DDD\n", encoding="utf-8")
    (plans / "Epsilon" / "Meta-EEE").mkdir(parents=True)
    lines = block(run_router(project).stdout)
    assert field(lines, "abbreviations_in_use") == "AAA, BBB, CCC, DDD, EEE"


def test_card_addon_failure_keeps_the_eight_lines(project, monkeypatch):
    def broken(config=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(plan_preflight, "fill_inventory", broken)
    lines, err = run_card_in_process(project, monkeypatch)
    assert err == ""
    assert lines[1:9] == skill_preflight.plan_block_lines(project)
    assert field(lines, "fill_inventory") == "(unavailable: RuntimeError)"
    assert field(lines, "context.plan_authoring") == "inline"
    assert not any(ln.startswith("NEXT:") for ln in lines)
    assert any(ln.startswith("CARD INCOMPLETE: ") for ln in lines)
    assert lines[-1] == PLAN_END


def test_card_stderr_from_a_field_never_reaches_the_card(project, monkeypatch):
    real = plan_preflight.fill_inventory

    def noisy(config=None):
        print("Warning: noisy field", file=sys.stderr)
        return real(config)

    monkeypatch.setattr(plan_preflight, "fill_inventory", noisy)
    lines, err = run_card_in_process(project, monkeypatch)
    assert err == ""
    assert any(ln.startswith("NEXT:") for ln in lines)


def test_card_router_loads_config_once_and_never_imports_itself(project):
    code = (
        "import json, runpy, sys\n"
        "sys.dont_write_bytecode = True\n"
        f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
        "import config_loader\n"
        "calls = []\n"
        "real = config_loader.load_config\n"
        "def counted(*a, **k):\n"
        "    calls.append(str(k.get('config_path')))\n"
        "    return real(*a, **k)\n"
        "config_loader.load_config = counted\n"
        "sys.modules['version_notice'] = None  # the notice resolves config on its own path\n"
        f"sys.argv = [{str(SCRIPT)!r}, 'plan', '', '']\n"
        "try:\n"
        f"    runpy.run_path({str(SCRIPT)!r}, run_name='__main__')\n"
        "except SystemExit:\n"
        "    pass\n"
        "print(json.dumps([len(calls), 'skill_preflight' in sys.modules]))\n"
    )
    proc = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True,
                          encoding="utf-8", cwd=str(project), timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "NEXT: inline" in proc.stdout  # positive control: the card ran in full
    loads, second_copy = json.loads(proc.stdout.strip().splitlines()[-1])
    assert loads == 1
    assert second_copy is False


def test_card_missing_config_prints_one_fallback_line(tmp_path):
    proc = run_router(tmp_path)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert block(proc.stdout) == [PLAN_BEGIN, f"{PLAN_FALLBACK} FileNotFoundError: config.yaml not found", PLAN_END]


def test_card_parse_error_is_the_one_fallback_line(project):
    (project / "planwise" / "config.yaml").write_text("project:\n  name: [unclosed\n", encoding="utf-8")
    lines = block(run_router(project).stdout)
    assert len(lines) == 3
    assert lines[1].startswith(PLAN_FALLBACK)


def test_card_writes_nothing_into_the_project(project):
    before = tree_sha256(project)
    proc = run_router(project)
    assert PLAN_END in proc.stdout and PLAN_FALLBACK not in proc.stdout
    assert tree_sha256(project) == before
    # Control: one written byte must change the hash, or the equality above proves nothing.
    with (project / "planwise" / "config.yaml").open("ab") as handle:
        handle.write(b"\n")
    assert tree_sha256(project) != before


# The plan chain key. The skill's shell line passes only the subcommand, so the block
# cannot see the prompt: with `context.plan_auto_run` true it prints a chain check that
# branches on the `ARGUMENTS:` line, in the words of the plan handler's Step 0.
BARE_PROMPT = ("Add a word-count helper to the pkg package. Write a function count_words(text) in a new "
               "module pkg/text.py that returns the number of whitespace-separated words.")


def set_auto_run(project, value):
    """Write `plan_auto_run: <value>` into the fixture's context block, as config_gen writes the key."""
    config = project / "planwise" / "config.yaml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("context:\n", f"context:\n  plan_auto_run: {value}\n", 1), encoding="utf-8")
    assert config_loader.get_plan_chain_config(config_loader.load_config(config_path=config))["plan_auto_run"] is (value == "true")


def chain_lines(lines):
    """The lines from `NEXT: chain check` up to the next `NEXT:` line."""
    start = lines.index("NEXT: chain check")
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("NEXT:"))
    return lines[start:end]


def branch(lines, head):
    hits = [ln for ln in chain_lines(lines) if ln.startswith(f"  - {head}")]
    assert len(hits) == 1, (head, lines)
    return hits[0]


def test_chain_key_true_prints_the_key_and_a_chain_check_before_the_part_two_commands(project):
    set_auto_run(project, "true")
    lines = block(run_router(project).stdout)
    assert field(lines, "context.plan_auto_run") == "true"
    assert lines.index("NEXT: chain check") < lines.index("NEXT: inline")
    assert "context.plan_auto_run" in chain_lines(lines)[1]
    assert "Check the `ARGUMENTS:` line" in chain_lines(lines)[2]


def test_chain_key_true_bare_prompt_routes_to_the_start_turn(project):
    set_auto_run(project, "true")
    text = branch(block(run_router(project).stdout), "any other argument")
    assert "Discovery and Scaffolding detection" in text
    assert "handlers/plan-chaining.md" in text and "Start Turn" in text
    assert "instead of the NEXT block below" in text


def test_chain_key_true_plan_name_keeps_the_part_two_next(project):
    set_auto_run(project, "true")
    lines = block(run_router(project).stdout)
    text = branch(lines, "a single token")
    assert "follow the NEXT block below" in text and "plan-chaining" not in text
    assert len(numbered_steps(lines[lines.index("NEXT: inline"):])) == 5


def test_chain_key_true_scaffold_flag_keeps_todays_route(project):
    set_auto_run(project, "true")
    text = branch(block(run_router(project).stdout), "any other argument")
    assert "the `--scaffold` flag included" in text
    assert "A Discovery or Scaffolding result: follow the plan handler as written" in text


def test_chain_key_true_auto_resume_routes_to_the_re_entry(project):
    set_auto_run(project, "true")
    text = branch(block(run_router(project).stdout), "`--auto-resume <chain id>`")
    assert "handlers/plan-chaining.md" in text and "the section that the chain's stage names" in text
    assert "Start no new chain" in text and "skip the NEXT block below" in text


def test_chain_key_false_and_absent_keep_the_block_byte_for_byte(project):
    absent = run_router(project).stdout
    assert "plan_auto_run" not in (project / "planwise" / "config.yaml").read_text(encoding="utf-8")
    assert "NEXT: chain check" not in absent and "context.plan_auto_run" not in absent
    set_auto_run(project, "false")
    assert run_router(project).stdout == absent


def test_chain_key_quoted_word_reads_false(project):
    absent = run_router(project).stdout
    set_auto_run(project, '"true"')
    assert run_router(project).stdout == absent


def test_chain_block_does_not_depend_on_extra_words(project):
    set_auto_run(project, "true")
    one = subprocess.run([sys.executable, "-B", str(SCRIPT), "plan"], capture_output=True, text=True,
                         encoding="utf-8", cwd=str(project), timeout=120, check=False).stdout
    many = subprocess.run([sys.executable, "-B", str(SCRIPT), "plan", BARE_PROMPT], capture_output=True, text=True,
                          encoding="utf-8", cwd=str(project), timeout=120, check=False).stdout
    assert one == many and "NEXT: chain check" in one


def test_chain_key_true_with_no_next_prints_the_key_only(project, monkeypatch):
    set_auto_run(project, "true")
    monkeypatch.setattr(plan_preflight, "fill_inventory", lambda config=None: (_ for _ in ()).throw(RuntimeError("boom")))
    lines, err = run_card_in_process(project, monkeypatch)
    assert err == "" and field(lines, "context.plan_auto_run") == "true"
    assert not any(ln.startswith("NEXT:") for ln in lines)


