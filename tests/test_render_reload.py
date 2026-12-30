"""Tests for scripts/render_reload.py: the step that loads a changed file again before a later step relies on it."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import render_reload as rr
import scaffold_plan as sp
from temp_tree import remove_tree
from test_plan_fields import Sample, _write
from test_render_claims import add_sprint
from test_render_rows import INDEX, PARSE, REPORT, make_meta, pairs_of, render_2
from test_scaffold_plan import TEMPLATES, make_spec

AGENT = ".claude/agents/row-reader.md"
RECOVERY, LATE_RECOVERY = "Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-Recovery.md", "Sprint-01-LedgerCore/Session-02-WriteReport/QZX-S01-02-Recovery.md"
AGAIN = "**Reload before step"


@pytest.fixture
def sample(tmp_path):
    yield Sample(tmp_path)
    remove_tree(tmp_path / "orchard")


def write(sample, path=AGENT, task=0, action="create", **more):
    """A task of the first session writes a file in its first step."""
    if action == "edit":
        _write(sample.root, path)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][task]["outputs"].append({"path": path, "action": action, **more})
    fields = (sample.task, sample.index)[task]
    if task:
        fields["changes"][0]["home"] = ["docs/index-notes.md"]
    fields["outputs"].append({"path": path, "adds_bytes": "3 lines", "holds": [{"name": "## Reader", "from": "step 1", "criterion": "C2"} if not task else {"name": "## Reader", "from": "step 1"}]})


def told(files, rel):
    """[(the line of a reload, the next numbered step)] of a task file."""
    lines = dict(pairs_of(files[rel]))["steps"]
    return [(line, next(row for row in lines[k:] if row[:1].isdigit())) for k, line in enumerate(lines) if line.startswith(AGAIN)]


def slots(files, rel=LATE_RECOVERY):
    return [line for line in files[rel].split("\n") if line.startswith("- RELOAD ")]


def slot(path, again=""):
    return f"- RELOAD `{path}`{again} = (start a new session; pending)"


def test_a_task_that_starts_a_changed_agent_reloads_it_first(sample):
    write(sample)
    sample.index["steps"].insert(0, {"number": 0, "text": "Look at the notes."})
    sample.index["steps"][1]["text"] = "Start the agent `row-reader` on the notes."
    for number, step in enumerate(sample.index["steps"], 1):
        step["number"] = number
    sample.index["outputs"][0]["holds"][0]["from"] = "step 2"
    _spec, files = render_2(sample)
    ((line, step),) = told(files, INDEX)
    assert step.startswith("2. Start the agent")
    assert line == (f"**Reload before step 2:** QZX-S01-01-01 changed `{AGENT}`, and the host still holds the old text. While the slot RELOAD `{AGENT}` of `QZX-S01-01-Recovery.md` holds "
                    "`pending`, HALT here: start a new session. Then write the time in place of `pending`, name QZX-S01-01-02, step 2, in the resume line, and go on with step 2. "
                    "A delegated runner returns PARTIAL at the HALT, and the orchestrator does this work.")
    assert slots(files, RECOVERY) == [slot(AGENT)]
    assert not told(files, REPORT) and not slots(files)


@pytest.mark.parametrize(("path", "step"), [
    (AGENT, {"reads": [{"path": f"./{AGENT}", "use": "run", "for": "x"}]}),
    (AGENT, {"runs": [{"command": f"claude --agents {AGENT}"}]}),
    (AGENT, {"runs": [{"command": "claude -p 'use `row-reader`'"}]}),
    (AGENT, {"runs": [{"command": f"cd docs && timeout 60 claude --agents ../{AGENT}"}]}),
    (AGENT, {"text": "Start `orchard:row-reader` now."}),
    (".claude/skills/print-rows/SKILL.md", {"text": "Run /print-rows on the ledger."}),
    (".claude/commands/shop/print.md", {"text": "Run `/print all`."})])
def test_each_step_that_relies_on_the_file_gets_the_reload(sample, path, step):
    write(sample, path)
    sample.report["steps"][0].update(step)
    _spec, files = render_2(sample)
    assert len(told(files, REPORT)) == 1
    assert slots(files) == [slot(path)]


@pytest.mark.parametrize(("path", "step"), [
    (AGENT, {}), (AGENT, {"text": "The row-reader and the `row-reader-2` stay."}), (AGENT, {"text": f"Name `{AGENT}` in the report."}),
    (AGENT, {"reads": [{"path": AGENT, "part": "## Reader", "for": "x"}]}), (AGENT, {"text": "See docs/row-reader and a/row-reader."}),
    (".claude/skills/print-rows/help.md", {"text": "Read `help` first."}), ("docs/agents/row-reader.md", {"text": "Start `row-reader`."}),
    (AGENT, {"runs": [{"command": 'python "{plugin_root}/scripts/x.py"'}]}), (AGENT, {"runs": [{"command": f"grep -c Reader {AGENT}"}]}),
    (AGENT, {"runs": [{"command": "grep -c '`row-reader`' docs/index-notes.md"}]}), (AGENT, {"runs": [{"command": f"grep -c Reader {AGENT} && claude -p 'say hello'"}]}),
    (AGENT, {"runs": [{"command": f"claude plugin validate {AGENT}"}]}), (AGENT, {"runs": [{"command": f"python tools/claude.py {AGENT}"}]}),
    (".claude/skills/p/scripts/run.py", {"runs": [{"command": "python .claude/skills/p/scripts/run.py"}]}),
    (".claude/skills/p/scripts/run.py", {"runs": [{"command": "python -m ruff check .claude/skills/p/scripts/run.py"}]}),
    (".claude/skills/p/scripts/run.py", {"reads": [{"path": ".claude/skills/p/scripts/run.py", "use": "run", "for": "x"}]}),
    (".claude/hooks/count.py", {"runs": [{"command": "python .claude/hooks/count.py --help"}]})])
def test_a_step_that_relies_on_nothing_gets_none(sample, path, step):
    write(sample, path)
    sample.report["steps"][0].update(step)
    _spec, files = render_2(sample)
    assert told(files, REPORT) == [] and slots(files) == []


def test_a_check_whose_text_starts_the_agent_needs_it_loaded(sample):
    write(sample)
    sample.report["criteria"][0]["checks"] = [{"id": "C1.1", "method": "Start `row-reader` on the report", "reads": ["Outputs/report.md"], "expect": ['seen "the rows"'], "fails_on": "today"}]
    sample.report["steps"][0]["checks"] = ["C1"]
    _spec, files = render_2(sample)
    assert len(told(files, REPORT)) == 1


def test_a_skill_that_the_host_starts_reaches_its_script(sample):
    write(sample, ".claude/skills/p/scripts/run.py", action="edit")
    _write(sample.root, ".claude/skills/p/SKILL.md")
    (sample.root / ".claude/skills/p/SKILL.md").write_text("Run `python .claude/skills/p/scripts/run.py`.\n", encoding="utf-8")
    sample.report["steps"][0]["runs"] = [{"command": "claude -p '/p all'"}]
    _spec, files = render_2(sample)
    assert len(told(files, REPORT)) == 1


def test_a_script_that_a_program_starts_comes_from_the_disk(sample):
    write(sample, ".claude/hooks/count.py", action="edit")
    _write(sample.root, "tests/test_count.py")
    (sample.root / "tests/test_count.py").write_text('import subprocess\nsubprocess.run(["python", ".claude/hooks/count.py"])\n', encoding="utf-8")
    sample.report["steps"][0]["runs"] = [{"command": "python tests/test_count.py"}]
    _spec, files = render_2(sample)
    assert told(files, REPORT) == [] and slots(files) == []


@pytest.mark.parametrize("named", [True, False])
def test_a_check_that_proves_a_hook_needs_it_loaded(sample, named):
    write(sample, ".claude/settings.json")
    check = sample.report["criteria"][0]["checks"][0]
    check["proves"] = [".claude/settings.json" if named else "docs/index-notes.md"]
    sample.report["steps"][0]["checks"] = ["C1"]
    _spec, files = render_2(sample)
    assert len(told(files, REPORT)) == named


@pytest.mark.parametrize("path", [".claude/hooks/count.py", ".claude/hooks/"])
def test_a_check_that_proves_a_hook_in_a_changed_folder_needs_it_loaded(sample, path):
    write(sample, ".claude/hooks/count.py", action="edit")
    for task in (sample.task, sample.spec["sprints"][0]["sessions"][0]["tasks"][0]):
        for out in task["outputs"]:
            if out["path"] == ".claude/hooks/count.py":
                out["path"] = path
    if path.endswith("/"):
        next(out for out in sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"] if out["path"] == path)["endings"] = [".py"]
    sample.report["criteria"][0]["checks"][0]["proves"] = [".claude/hooks/count.py"]
    sample.report["steps"][0]["checks"] = ["C1"]
    _spec, files = render_2(sample)
    assert len(told(files, REPORT)) == 1


def plugin(sample, path="tools/press/skills/print/SKILL.md", name="planwise"):
    _write(sample.root, "tools/press/.claude-plugin/plugin.json")
    (sample.root / "tools/press/.claude-plugin/plugin.json").write_text(f'{{"name": "{name}"}}\n', encoding="utf-8")
    write(sample, path)


def test_a_changed_plugin_is_installed_before_a_command_of_it_runs(sample):
    plugin(sample)
    sample.report["steps"][0]["runs"] = [{"command": 'python "{plugin_root}/scripts/x.py"'}]
    _spec, files = render_2(sample)
    ((line, _step),) = told(files, REPORT)
    assert "HALT here: install the plugin again, then start a new session." in line


def test_a_command_of_planwise_does_not_rely_on_another_plugin(sample):
    plugin(sample, name="press")
    sample.report["steps"][0]["runs"] = [{"command": 'python "{plugin_root}/scripts/x.py"'}]
    _spec, files = render_2(sample)
    assert told(files, REPORT) == [] and slots(files) == []
    sample.report["steps"][0]["text"] = "Run /print on the ledger."  # another test still finds the plugin
    _spec, files = render_2(sample)
    assert len(told(files, REPORT)) == 1


def test_a_plugin_inside_the_source_of_planwise_is_another_one(sample):
    plugin(sample, "tools/press/examples/shop/skills/print/SKILL.md")
    _write(sample.root, "tools/press/examples/shop/.claude-plugin/plugin.json")
    (sample.root / "tools/press/examples/shop/.claude-plugin/plugin.json").write_text('{"name": "shop"}', encoding="utf-8")
    sample.report["steps"][0]["runs"] = [{"command": 'python "{plugin_root}/scripts/x.py"'}]
    _spec, files = render_2(sample)
    assert told(files, REPORT) == []


def test_the_other_files_of_a_plugin_need_nothing(sample):
    plugin(sample, "tools/press/docs/print.md")
    sample.report["steps"][0]["runs"] = [{"command": 'python "{plugin_root}/scripts/x.py"'}]
    _spec, files = render_2(sample)
    assert told(files, REPORT) == []


def test_an_entry_of_the_config_adds_a_path_and_its_way(sample):
    write(sample, "tools/server/rows.toml")
    sample.report["steps"][0]["reads"] = [{"path": "tools/server/rows.toml", "use": "run", "for": "x"}]
    config = {**sample.config, "repos": [{"path": "tools", "reload": [{"paths": ["server/*.toml"], "how": "restart the row server."}]}]}
    _spec, files = render_2(sample, config=config)
    ((line, _step),) = told(files, REPORT)
    assert "HALT here: restart the row server. Then" in line
    _spec, files = render_2(sample)
    assert told(files, REPORT) == []


def test_two_files_share_a_reload_and_a_second_change_needs_another(sample):
    write(sample)
    write(sample, ".claude/agents/row-writer.md", task=1)
    sample.report["steps"][0]["text"] = "Start `row-reader`."
    sample.report["steps"].append({"number": 2, "text": "Start `row-writer`."})
    late = add_sprint(sample, "Start `row-reader`.")
    late["steps"].append({"number": 2, "text": "Start `row-reader` again."})
    _spec, files = render_2(sample)
    ((line, step),) = told(files, REPORT)
    assert step.startswith("1. ") and "QZX-S01-01-01 and QZX-S01-01-02 changed" in line and "While the slots" in line
    assert slots(files) == [slot(AGENT), slot(".claude/agents/row-writer.md")]
    (rel,) = [name for name in files if "QZX-S02-01-01" in name]
    assert told(files, rel) == []


@pytest.mark.parametrize(("stops", "count"), [(None, 0), ([{"after_step": 1, "leaves": "The agent"}], 1)])
def test_a_later_step_of_the_own_task_reloads_only_behind_a_stop(sample, stops, count):
    write(sample)
    sample.task["steps"][1]["text"] = "Start `row-reader`."
    sample.report["steps"][0]["text"] = "Start `row-reader`."
    if stops:
        sample.task["stops"] = stops
    _spec, files = render_2(sample)
    assert len(told(files, PARSE)) == count
    assert len(told(files, REPORT)) == 1 - count


def test_a_second_reload_of_a_file_in_one_session_has_a_slot_of_its_own(sample):
    write(sample)
    write(sample, AGENT, task=1, action="edit")
    sample.index["steps"][0]["text"] = "Start `row-reader`, then edit it."
    sample.index["steps"].append({"number": 2, "text": "Start `row-reader` again."})
    sample.index["stops"] = [{"after_step": 1, "leaves": "The agent"}]
    _spec, files = render_2(sample)
    assert slots(files, RECOVERY) == [slot(AGENT), slot(AGENT, " before QZX-S01-01-02 step 2")]
    first, second = (line for line, _step in told(files, INDEX))
    assert f"RELOAD `{AGENT}` of" in first and f"RELOAD `{AGENT}` before QZX-S01-01-02 step 2 of" in second


def test_a_folder_with_agents_counts_by_its_endings(sample):
    write(sample, ".claude/agents/", endings=[".md"])
    sample.report["steps"][0]["reads"].append({"path": AGENT, "use": "run", "for": "x"})
    _spec, files = render_2(sample)
    assert slots(files) == [slot(".claude/agents/")]


def test_a_file_of_the_home_folder_counts(sample, tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    write(sample, "~/.claude/agents/row-reader.md")
    sample.report["steps"][0]["text"] = "Start `row-reader`."
    _spec, files = render_2(sample)
    assert slots(files) == [slot("~/.claude/agents/row-reader.md")]


def test_a_meta_plan_prints_its_ids_as_its_files_do(sample):
    write(sample)
    sample.report["steps"][0]["text"] = "Start `row-reader`."
    make_meta(sample)
    _spec, files = render_2(sample)
    (rel,) = [name for name in files if name.endswith("S01-02-01-Sonnet-ReportRows.md")]
    ((line, _step),) = told(files, rel)
    assert "QZX-S01-01-01 changed" in line and "-META-S" not in line


def test_a_plan_of_version_1_has_no_slot():
    files, _rec = sp.render_all(make_spec(), TEMPLATES)
    assert not [name for name, text in files.items() if "RELOAD" in text or AGAIN in text]
    assert {how for _patterns, _place, how in rr.RELOAD_PATHS} == {"start a new session", "install the plugin again, then start a new session"}
