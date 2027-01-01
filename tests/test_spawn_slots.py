"""Tests for scripts/spawn_slots.py: the value of each slot of the spawn prompt, and the reader of the Recovery values."""

import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(ROOT / "scripts"))

import dispatch_preflight
import spawn_clauses
import spawn_lists
import spawn_slots
from dispatch_preflight import skeleton_fence
from render_slots import r_census
from test_render_rows import INDEX
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    FIRST,
    SECOND,
    SHA,
    built_fixture,
    line_of,
    run_fixture,
)


def test_the_dict_holds_each_slot_of_the_shipped_skeleton():
    text = (ROOT / "templates" / "orchestration.md").read_text(encoding="utf-8")
    slots = set(re.findall(r"\{prompt:([^{}]+)\}", "\n".join(skeleton_fence(text))))
    assert set(spawn_slots.SLOTS) == slots
    assert set(spawn_clauses.CLAUSES) <= slots


# ---------------------------------------------------------------- the header

def test_the_paths_of_the_header(run):
    text = run.prompt()
    root = run.root.as_posix()
    assert line_of(text, "Task file:") == f"Task file:        {run.task.as_posix()}"
    assert line_of(text, "Project root:") == f"Project root:     {root}"
    assert line_of(text, "Output directory:") == f"Output directory: {run.task.parent.as_posix()}/Outputs"


def test_the_plugin_root_names_its_source(run):
    assert line_of(run.prompt(), "Plugin root:") == f"Plugin root:      {ROOT.as_posix()}  (the folder of this script, because the config names no folder that exists)"
    plugin, config = run.root / "plug in", run.root / "planwise" / "config.yaml"
    plugin.mkdir()
    windows = str(plugin).replace("/", "\\") if sys.platform == "win32" else str(plugin)
    config.write_text(f"{config.read_text(encoding='utf-8')}plugin_root: '{windows}'\n", encoding="utf-8")
    assert line_of(run.prompt(), "Plugin root:") == f"Plugin root:      {plugin.as_posix()}  (from planwise/config.yaml)"


# ---------------------------------------------------------------- the base

def cite_base(run):
    run.edit(lambda data: data["session"]["tasks"][0]["steps"][0].update(runs=[{"command": "git diff {base} -- src"}]))


@pytest.mark.parametrize("value", [SHA, f"`{SHA}` (the repository of this plan)", f"{SHA} (the repository of this plan; 2030-01-15)"])
def test_the_base_of_a_task_that_compares_with_it(run, value):
    cite_base(run)
    run.base("(the repository of this plan; pending)")
    code, _out, err = run.call()
    assert code == 1 and "EMPTY base: " in err
    assert run.call("--dry-run")[0] == 0
    run.base(value)
    assert line_of(run.prompt(), "Base commit:") == f"Base commit:      QZX_S01_BASE={SHA}"


@pytest.mark.parametrize(("written", "value"), [
    ("src/**/*.py", "src/**/*.py"), ("`src/**`", "src/**"), ("**/*.py", "**/*.py"), ("**44**", "44"), ("**44** rows", "44 rows"), ("44 rows**", "44 rows"), ("src/** and lib/**", "src/** and lib/**"), ("`**/foo` and `bar/**`", "**/foo and bar/**")])
def test_a_glob_in_a_recorded_value_keeps_its_stars(run, written, value):
    text = f"## Key Findings\n\n- CENSUS `globs` = {written} (scaffold a; x at abc; 2030-01-15)\n"
    assert spawn_slots.recovery_values(text) == [("globs", "", value)]
    assert dispatch_preflight._recovery_values(text) == {"globs": [value]}


@pytest.mark.parametrize("note", ["rebased", "2030-01-15", "2030/01/15", "after the merge", "re-pinned; 2030-01-15", "origin/main", "docs"])
def test_a_note_behind_the_base_names_no_repository(run, note):
    cite_base(run)
    run.base(f"{'d' * 40}\n- `QZX_S01_BASE` = {SHA} ({note})")
    assert line_of(run.prompt(), "Base commit:") == f"Base commit:      QZX_S01_BASE={SHA}"


def test_a_base_of_a_repository_that_the_task_does_not_need_changes_nothing(run):
    cite_base(run)
    (run.root / "press" / ".git").mkdir(parents=True)
    config = run.root / "planwise" / "config.yaml"  # the folder of the second repository does not stand on this disk
    config.write_text(f"{config.read_text(encoding='utf-8')}repos:\n  - path: tools/press\n", encoding="utf-8")
    for name in ("press", "tools/press"):
        run.base(f"{SHA}\n- `QZX_S01_BASE` = {'d' * 40} ({name}; 2030-01-15)")
        assert line_of(run.prompt(), "Base commit:") == f"Base commit:      QZX_S01_BASE={SHA}"


def test_a_base_in_two_repositories(run):
    run.base(f"{SHA} (the repository of this plan)\n- `QZX_S01_BASE` = (`press`; pending)")
    values = spawn_slots.base_values(run.recovery.read_text(encoding="utf-8"), "QZX_S01_BASE")
    assert values == {"the repository of this plan": SHA, "press": spawn_slots.PENDING}


def test_a_task_that_names_no_base_gets_no_line(run):
    run.task.write_text(re.sub(r"\{(?:base|census:QZX_S01_BASE)\}", "HEAD", run.task.read_text(encoding="utf-8")), encoding="utf-8")
    run.base("(the repository of this plan; pending)")
    assert line_of(run.prompt(), "Base commit:") is None


# ---------------------------------------------------------------- the census

def claim(run, number=1, **more):
    run.set(number, claims=[{"statement": "The guide holds one crate.", "command": "grep -c crate docs/orchard-guide.md", "value": 1, "on_drift": "stop", **more}])


def real_slots(run):
    """The lines that the render writes for the census of this session."""
    env = spawn_lists.open_task(run.task, run.root).env
    found = r_census(["<!-- from: census -->", "<!-- /from: census -->"], 0, env)
    return [line for line in found[0] if line.startswith("- CENSUS")]


def test_two_tasks_with_one_claim_name_get_their_own_value(run):
    claim(run)
    claim(run, 2)
    lines = real_slots(run)
    assert len(lines) == 2 and "row `S01-01-02 K1`" in lines[1]
    run.record(*lines)
    assert run.call()[0] == 1
    run.recovery.write_text(run.recovery.read_text(encoding="utf-8").replace(lines[0], lines[0].replace("= (", "= 7 (").replace("; pending", ""))
                            .replace(lines[1], lines[1].replace("= (", "= 9 (").replace("; pending", "")), encoding="utf-8")
    assert line_of(run.prompt(), "Census:") == "Census:           K1=7"
    assert line_of(run.prompt(task=run.plan / INDEX), "Census:") == "Census:           row_size=30; K1=9"


def test_a_claim_line_without_its_row_counts_only_for_one_claim(run):
    claim(run)
    run.record("- CENSUS `K1` = 7 (scaffold 1; the guide at abc; 2030-01-15)")
    assert line_of(run.prompt(), "Census:") == "Census:           K1=7"
    claim(run, 2)
    code, _out, err = run.call()
    assert code == 1 and "S01-01-01 K1" in err


def test_a_claim_without_on_drift_and_a_fact_of_the_text_stay_out(run):
    claim(run, on_drift=None)
    run.fact(id="crates", kind="value", value=40, **{"from": "assumption"})
    assert line_of(run.prompt(), "Census:") is None


def test_a_consumed_value_a_known_value_and_an_own_value(run):
    run.fact(id="crates", kind="value", made_by="QZX-S01-01-02 step 1")
    run.fact(id="own", kind="value", made_by=f"{FIRST} step 1")
    run.fact(id="known", kind="value", value=["a", "b"], command="ls docs")
    run.record("- CONSUMES `crates` = 12 rows (producer QZX-S01-01-02)")
    assert line_of(run.prompt(), "Census:") == "Census:           crates=12 rows; known=a, b"


@pytest.mark.parametrize("value", ["a {b} c", "{prompt:task_id}", "one\n  two"])
def test_a_value_is_no_template(run, value):
    run.fact(id="crates", kind="value", value=value, command="ls docs")
    assert line_of(run.prompt(), "Census:") == f"Census:           crates={' '.join(value.split())}"


def test_the_last_line_of_a_value_counts_and_a_pinned_one_passes_its_value():
    text = "## Key Findings\n\n- CENSUS a = 1 (scaffold 1; x)\n- CENSUS a = 2 (scaffold 1; x)\n- CENSUS `b` = (pinned 40; x)\n- CENSUS `c` = (scaffold (3); pending)\n\n## Next\n- CENSUS d = 4\n"
    values = spawn_slots.recovery_values(text)
    assert {row.name: row.value for row in values} == {"a": "2", "b": "40", "c": spawn_slots.PENDING}


# ---------------------------------------------------------------- the rest

def test_the_kept_files_of_a_task_are_out_of_scope(run):
    run.set(untouched=[{"path": "docs\\index-notes.md", "why": "The other task writes it"}, {"path": "tests/", "why": "They stay"}])
    text = line_of(run.prompt(), "- **Out of scope:**")
    assert "`docs/index-notes.md`" in text and "`tests/`" in text


@pytest.mark.parametrize("words", [" step 2", ", step 2", ": step 2"])
def test_a_fact_that_the_task_makes_itself_needs_no_line(run, words):
    run.fact(id="own", kind="value", made_by=f"QZX-S01-01-01{words}")
    assert "own=" not in run.prompt()


def test_a_rule_that_the_task_file_lacks_is_pinned(run):
    rule = run.root / ".claude" / "rules" / "rows.md"
    rule.parent.mkdir(parents=True)
    rule.write_text("---\npaths:\n  - src/**\n---\n# Rows\n\nKeep {each} row.\n", encoding="utf-8")
    text = run.prompt()
    assert "Pinned blocks:    .claude/rules/rows.md: # Rows" in text and "Keep {each} row." in text
    task = run.task.read_text(encoding="utf-8")
    run.task.write_text(f"{task}\n<!-- from: rules -->\n**Rule:** `.claude/rules/rows.md`\n<!-- /from: rules -->\n", encoding="utf-8")
    assert "Pinned blocks:   " not in run.prompt()
    for other in ("**Rule:** `.claude/rules/rows.md` ## Rows 1", "**Rule:** `.claude/rules/rows.md`s"):
        run.task.write_text(f"{task}\n<!-- from: rules -->\n{other}\n<!-- /from: rules -->\n", encoding="utf-8")
        assert "Keep {each} row." in run.prompt()


def test_the_parallel_text_is_the_one_of_the_reference(run):
    shipped = (ROOT / "references" / "agent-orchestration-delegated.md").read_text(encoding="utf-8")
    text = run.prompt(with_ids=SECOND)
    for line in spawn_slots.PARALLEL.split("\n"):
        assert f"> {line}\n" in shipped and line in text
