"""Tests for scripts/render_acceptance.py: the steps that accept each finished task, and the execution strategy."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import render_acceptance as ra
import scaffold_plan as sp
from test_plan_fields import PLANNER_KEYS, Sample
from test_render_rows import (
    MASTER,
    ORCHESTRATION,
    PARSE,
    PLAN,
    REPORT,
    line_of,
    make_meta,
    pairs_of,
    render_2,
)
from test_scaffold_plan import TEMPLATES, make_spec

REPORT_ORCHESTRATION = REPORT.rpartition("/")[0] + "/QZX-S01-02-Orchestration.md"
VERDICT = {"name": "Crate Class", "words": "crate_words", "evidence": ["Weight", "Colour"], "recompute": "A crate over 9 kg is HEAVY",
           "controls": [{"item": "Crate 7041", "answer": "HEAVY"}, {"item": "Crate 7042", "answer": "LIGHT"}]}


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def session_of(sample, number=1):
    return sample.spec["sprints"][0]["sessions"][number - 1]


def judge(sample, mode="DELEGATED", **more):
    """The first task gives a verdict on each crate."""
    session_of(sample)["mode"] = mode
    session_of(sample)["mode_reason"] = "The user asked for it"
    sample.files["S01-01"]["facts"] = [{"id": "crate_words", "kind": "words", "from": "assumption", "outcomes": [
        {"value": "HEAVY", "then": "QZX-S01-01-02 indexes the crate"}, {"value": "LIGHT: exit 1", "then": "stop, and ask\nthe user"}]}]
    sample.task["verdicts"] = [{**VERDICT, **more}]
    notes = notes_of(sample)
    notes["holds"] += [{"name": name, "kind": "column", "from": "step 1", "criterion": "C2"} for name in ("Crate", "Weight", "Colour", "Crate Class")]
    notes["rows"] = ["Crate: >= 2"]


def notes_of(sample):
    return sample.task["outputs"][1]


def put(sample, task, out, **values):
    """Change an output of the first session: a key of the planner in the shared spec, and each other one in the fields."""
    planned = session_of(sample)["tasks"][task]["outputs"][out]
    typed = sample.files["S01-01"]["tasks"][task]["outputs"][out]
    for key, value in values.items():
        for row in (planned, typed) if key == "path" else (planned,) if key in PLANNER_KEYS["output"] else (typed,):
            row[key] = value


def render(sample, config=None):
    """The files of a sample whose fields need no correct plan."""
    spec, _errors = sample.derived()
    files, _rec = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec, config=config)
    return files


def steps(files, rel=ORCHESTRATION, name="acceptance"):
    """{task id: the steps of its group}."""
    found, group = {}, None
    for line in dict(pairs_of(files[rel]))[name]:
        if head := re.match(r"- \[ \] \*\*Accept (\S+)", line):
            group = found.setdefault(head[1], [])
        elif line.startswith("- [ ] **"):
            group = []  # another group, such as the rules behind a layer
        elif line.startswith("  - [ ] "):
            group.append(line[8:])
        else:
            assert not line or line.startswith("    ")
            group[-1] += f"\n{line[4:]}"
    return found


def step_of(files, start, task="QZX-S01-01-01", **more):
    return next(line for line in steps(files, **more)[task] if line.startswith(start))


# ---- where the steps stand

def test_each_task_of_a_delegated_session_has_its_group_behind_the_dispatch(sample):
    session_of(sample)["mode"] = "DELEGATED"
    files = render(sample)
    assert {name: len(rows) for name, rows in steps(files).items()} == {"QZX-S01-01-01": 2, "QZX-S01-01-02": 1}
    assert dict(pairs_of(files[ORCHESTRATION])).get("direct_acceptance", []) == []


def test_a_direct_session_has_its_groups_in_the_checklist_of_its_end(sample):
    session_of(sample, 2)["mode"] = "DIRECT"
    files = render(sample)
    assert list(steps(files, REPORT_ORCHESTRATION, "direct_acceptance")) == ["QZX-S01-02-01"]
    text = "\n".join(dict(pairs_of(files[REPORT_ORCHESTRATION]))["direct_acceptance"])
    assert "before the session closes" in text and "next" not in text
    assert dict(pairs_of(files[REPORT_ORCHESTRATION])).get("acceptance", []) == []


def test_a_plan_of_version_1_has_no_group():
    files = sp.render_all(make_spec(), TEMPLATES, fields=make_spec())[0]
    assert not any("**Accept " in text for text in files.values())


def test_a_later_source_adds_its_steps_to_each_group(sample, monkeypatch):
    session_of(sample)["mode"] = "DELEGATED"
    monkeypatch.setattr(ra, "ACCEPTANCE_SOURCES", [*ra.ACCEPTANCE_SOURCES, lambda env, up: [f"Look at {up['task']['name']}\nonce."]])
    assert [rows[-1] for rows in steps(render(sample)).values()] == ["Look at ParseRows once.", "Look at IndexRows once."]


# ---- a verdict

def test_a_verdict_has_a_recompute_step_with_a_branch_for_each_word(sample):
    judge(sample)
    step = step_of(render(sample), "Recompute the verdict `Crate Class`")
    assert "the columns `Weight` and `Colour` of `docs/parse-notes.md`" in step and "by this rule: A crate over 9 kg is HEAVY." in step
    assert "HEAVY: QZX-S01-01-02 indexes the crate; LIGHT: stop, and ask the user." in step
    assert "never PASS" in step and "log both" in step


def test_a_command_that_recomputes_a_verdict_stands_in_a_code_span(sample):
    judge(sample, recompute="python tools/weigh.py --base {base} docs/parse-notes.md")
    assert "by this command: `python tools/weigh.py --base {base} docs/parse-notes.md`." in step_of(render(sample), "Recompute the verdict")


def test_a_verdict_without_known_words_still_has_its_step(sample):
    judge(sample, words="nobody_knows")
    step = step_of(render(sample), "Recompute the verdict")
    assert "never PASS" in step and "Then follow" not in step


def test_a_verdict_of_a_meta_plan_names_the_task_as_its_file_does(sample):
    judge(sample)
    make_meta(sample)
    files = render(sample)
    rel = next(rel for rel in files if rel.endswith("S01-01-Orchestration.md"))
    text = "\n".join(dict(pairs_of(files[rel]))["acceptance"])
    assert "QZX-S01-01-02 indexes" in text and "-META-" not in text


# ---- a control

def test_each_control_has_a_step_that_reads_the_table_on_the_disk(sample):
    judge(sample)
    rows = [row for row in steps(render(sample))["QZX-S01-01-01"] if row.startswith("Control")]
    assert len(rows) == 2 and "`Crate 7041`" in rows[0] and "`HEAVY`" in rows[0] and "`Crate 7042`" in rows[1] and "`LIGHT`" in rows[1]
    assert all("`docs/parse-notes.md` on the disk" in row and "before the next task starts" in row for row in rows)


def test_no_file_of_a_runner_holds_the_answer_of_a_control(sample):
    judge(sample, controls=[{"item": "Crate 7041", "answer": "PLUM-HEAVY"}])
    files = render(sample)
    skeletons = re.findall(r"^```markdown\n.*?^```$", files[ORCHESTRATION], re.MULTILINE | re.DOTALL)
    assert skeletons and "PLUM-HEAVY" in files[ORCHESTRATION]
    for rel, text in [*((rel, text) for rel, text in files.items() if rel != ORCHESTRATION), *(("skeleton", text) for text in skeletons)]:
        assert "PLUM-HEAVY" not in text and "Crate 7041" not in text, rel


def test_a_direct_session_prints_no_control(sample):
    judge(sample, mode="DIRECT")
    files = render(sample)
    assert steps(files, name="direct_acceptance")["QZX-S01-01-01"][0].startswith("Recompute")
    assert not any("7041" in text for text in files.values())


# ---- an output

def test_an_output_step_compares_the_size_the_parts_and_the_rows(sample):
    judge(sample)
    step = step_of(render(sample), "Output `docs/parse-notes.md`")
    assert re.search(r"about [\d,]+ bytes, because the task creates it, and at most 22,000 tokens", step)
    assert "`## Row Format`" in step and "the column `Crate Class`" in step
    assert "Count the rows of each table: `Crate: >= 2`." in step
    assert "no text below it, or only the text of its template" in step and "smaller" not in step


def test_an_edited_text_grows_from_its_size_before_the_task(sample):
    session_of(sample)["mode"] = "DELEGATED"
    step = step_of(render(sample), "Output `docs/index-notes.md`", task="QZX-S01-01-02")
    assert "its size before the task plus 400 bytes" in step
    assert "It is not smaller than before the task" in step


@pytest.mark.parametrize("change", [
    lambda task: task["changes"][0].update(kind="shorten"), lambda task: task["outputs"][0].update(adds_bytes=-200)])
def test_a_planned_cut_is_no_finding(sample, change):
    session_of(sample)["mode"] = "DELEGATED"
    change(sample.index)
    step = step_of(render(sample), "Output `docs/index-notes.md`", task="QZX-S01-01-02")
    assert "It is not smaller" not in step


def test_a_code_file_holds_each_new_name_of_its_changes(sample):
    session_of(sample)["mode"] = "DELEGATED"
    step = step_of(render(sample), "Output `src/orchard/parse.py`")
    assert "`parse_rows(text)`" in step and "heading" not in step


def test_a_cap_is_the_limit_of_its_output(sample):
    session_of(sample)["mode"] = "DELEGATED"
    notes_of(sample)["cap"] = "40 lines"
    assert "at most 40 lines" in step_of(render(sample), "Output `docs/parse-notes.md`")


def test_a_folder_holds_its_parts_in_each_file(sample):
    session_of(sample)["mode"] = "DELEGATED"
    put(sample, 0, 1, path="docs/crates/", endings=[".md"])
    step = step_of(render(sample), "Output `docs/crates/`")
    assert "Each file in it holds `## Row Format`" in step and "at most" not in step


def test_a_picture_names_the_check_that_looks_at_it(sample):
    session_of(sample)["mode"] = "DELEGATED"
    put(sample, 0, 1, path="docs/crate.png", holds=[{"name": "The crate", "kind": "item", "from": "step 1", "criterion": "C2"}])
    sample.task["criteria"][1]["checks"] = [{"method": "Look at the picture", "reads": ["docs/crate.png"], "expect": ['seen "a crate"'], "fails_on": "today"}]
    assert "The check C2.1 looked at the file" in step_of(render(sample), "Output `docs/crate.png`")
    sample.task["criteria"][1]["checks"][0]["reads"] = ["docs/other.png"]
    assert "No check of the task looks at the file, so look at it now" in step_of(render(sample), "Output `docs/crate.png`")


def test_a_deleted_and_a_moved_file_leave_their_old_place(sample):
    session_of(sample)["mode"] = "DELEGATED"
    put(sample, 1, 0, action="delete")
    assert "It no longer stands on the disk." in step_of(render(sample), "Output `docs/index-notes.md`", task="QZX-S01-01-02")
    put(sample, 1, 0, path="docs/keys.md", action="move", moved_from="docs/index-notes.md")
    assert "`docs/index-notes.md` no longer stands on the disk." in step_of(render(sample), "Output `docs/keys.md`", task="QZX-S01-01-02")


def test_a_condition_stands_in_front_of_its_output(sample):
    session_of(sample)["mode"] = "DELEGATED"
    put(sample, 0, 1, when="a row has\nthree | cells")
    step = step_of(render(sample), "Output `docs/parse-notes.md`")
    assert step.startswith("Output `docs/parse-notes.md`, only when a row has three | cells: ")


@pytest.mark.parametrize("wrong", [7, None, "", "text", [7, None, "x"], {"a": 1}])
@pytest.mark.parametrize("key", ["holds", "rows", "verdicts", "changes", "adds_bytes"])
def test_a_value_of_a_wrong_form_ends_in_no_traceback(sample, monkeypatch, key, wrong):
    judge(sample)
    spec, _errors = sample.derived()
    core = pf.to_core(spec, sample.root)
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    (task if key in ("verdicts", "changes") else task["outputs"][1])[key] = wrong
    import scaffold_render as sr
    monkeypatch.setitem(sr.KIND_HANDLERS, "task", ([],))
    files, _rec = sp.render_all(core, TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec)
    assert "QZX-S01-01-01" in steps(files)


CODE = ("src/orchard/index.py", "src/orchard/io2.py")


def relocate(sample, **change):
    """The step of each code file behind one change that has both files in `home`."""
    session_of(sample)["mode"] = "DELEGATED"
    planned, typed = session_of(sample)["tasks"][1], sample.index
    planned["outputs"] = [{"path": CODE[0], "action": "edit"}, {"path": CODE[1], "action": "create"}]
    typed["outputs"] = [{"path": path, "adds_bytes": 100} for path in CODE]
    typed["changes"] = [{"home": list(CODE), "step": 1, **change}]
    files = render(sample)
    return [step_of(files, f"Output `{path}`", task="QZX-S01-01-02") for path in CODE]


def held(step):
    found = re.search(r"It holds ([^\n]*?)\. ", step)
    return found[1] if found else None


@pytest.mark.parametrize("change, first, second", [
    ({"kind": "move", "old": "index_rows", "new": CODE[1]}, None, "`index_rows`"),
    ({"kind": "move", "old": "src/orchard/index.py index_rows", "new": CODE[1], "keeps": ["index_rows"], "keeps_from": "src/orchard/index.py functions"}, None, "`index_rows`"),
    ({"kind": "split", "old": CODE[0], "new": f"{CODE[0]} and {CODE[1]}", "keeps": ["load -> stays", f"save -> {CODE[1]}"], "keeps_from": f"{CODE[0]} functions"}, "`load`", "`save`"),
    ({"kind": "merge", "old": CODE[0], "new": CODE[1], "keeps": [f"load -> {CODE[1]}"], "keeps_from": f"{CODE[0]} functions"}, None, "`load`"),
    ({"kind": "move", "old": "src/orchard/index.py index_rows", "new": "def find_rows(text)"}, None, "`def find_rows(text)`"),
    ({"kind": "copy", "old": "src/orchard/io.py read_lf", "new": CODE[1], "home": [CODE[1]], "keeps": ["each line end is LF"]}, None, "`read_lf`"),
    ({"kind": "rename", "old": CODE[0], "new": CODE[1]}, None, None),
    ({"kind": "rename", "old": "load", "new": "Shelf.read"}, "`Shelf.read`", "`Shelf.read`"),
])
def test_a_relocation_asks_each_file_for_the_members_that_it_takes(sample, change, first, second):
    assert [held(step) for step in relocate(sample, **change)] == [first, second]


@pytest.mark.parametrize("new, wanted", [
    ("def parse_rows(text):\n    return text.split('|')\n", "`parse_rows`"), ("LIMIT = 3\n\n\nclass Row:\n    size = 1\n", "`LIMIT` and `Row`"), ("\n# The rows\n# of a file", "`# The rows`")])
def test_a_new_text_of_several_lines_is_named_by_what_it_defines(sample, new, wanted):
    session_of(sample)["mode"] = "DELEGATED"
    sample.task["changes"][0]["new"] = new
    assert held(step_of(render(sample), "Output `src/orchard/parse.py`")) == wanted


def test_a_split_file_is_accepted_with_each_of_its_parts(sample):
    session_of(sample)["mode"] = "DELEGATED"
    put(sample, 0, 1, split=["parse-notes-2.md", "docs/parse-notes-3.md"])
    step = step_of(render(sample), "Output `docs/parse-notes.md`")
    assert ("When the task splits it, each part stands on the disk too: `docs/parse-notes-2.md` and `docs/parse-notes-3.md`. Size, headings and rows then count over all "
            "parts, and a limit holds for each file alone.") in step


def test_a_command_of_several_lines_that_recomputes_a_verdict_stands_in_a_fence(sample):
    judge(sample, recompute="python - <<'END'\nprint(1)\nEND")
    step = step_of(render(sample), "Recompute the verdict")
    assert "by the command below. When the recompute contradicts" in step
    assert step.endswith("\n\n```\npython - <<'END'\nprint(1)\nEND\n```")



def test_a_command_that_recomputes_a_verdict_names_the_outputs_from_the_project_root(sample):
    judge(sample, recompute="python tools/weigh.py Outputs/crates.md")
    assert '`python tools/weigh.py "{run:plan_root}/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/crates.md"`' in step_of(render(sample), "Recompute the verdict")


@pytest.mark.parametrize("command", ["python ../tools/fit.py parse-notes.md", "python - <<'END'\nprint(1)\nEND"])
def test_a_command_that_recomputes_a_verdict_names_the_folder_and_the_shell_of_its_task(sample, command):
    judge(sample, recompute=command)
    sample.task.update(folder="docs", shell="powershell")
    step = step_of(render(sample), "Recompute the verdict")
    shown = "the command below" if "\n" in command else f"this command: `{command}`"
    assert f", by {shown}, in the folder `docs`, in the shell `powershell`. When the recompute contradicts" in step


def test_a_rule_that_recomputes_a_verdict_names_no_folder(sample):
    judge(sample)
    sample.task.update(folder="docs")
    assert "in the folder" not in step_of(render(sample), "Recompute the verdict")


# ---- the rules of the plan

RULE = "grep -rc 'open(.*w' src"


def rule_of(sample, **more):
    rule = next(item for item in sample.spec["items"] if item["id"] == "R1")
    rule.update(more)
    return rule


def groups(files, rel=ORCHESTRATION, name="acceptance"):
    """[(title, the lines of the group)] of each group in a pair."""
    found = []
    for line in dict(pairs_of(files[rel])).get(name, []):
        if head := re.match(r"- \[ \] \*\*(.+?)\*\*", line):
            found.append((head[1], [line]))
        else:
            found[-1][1].append(line)
    return found


def rule_groups(files, **more):
    return [(title, "\n".join(lines)) for title, lines in groups(files, **more) if title.startswith("Check the rules")]


def commits(files, rel=ORCHESTRATION):
    return "\n".join(dict(pairs_of(files[rel]))["commits"])


def test_a_rule_is_checked_behind_each_layer_that_writes_in_its_scope_and_before_the_commit(sample):
    session_of(sample)["mode"] = "DELEGATED"
    rule_of(sample, tasks=["writes: docs/"], check={"command": "grep -rl QZX docs", "expect": ["empty"], "fails_on": "QZX", "fails_with": "a path"})
    files = render(sample)
    found = rule_groups(files)
    assert [title for title, _text in found] == ["Check the rules of the plan behind layer L1", "Check the rules of the plan behind layer L2"]
    assert all("`grep -rl QZX docs` → expect empty" in text and "No module writes the ledger" in text for _title, text in found)
    assert "before the next layer starts" in found[0][1] and "before the session closes" in found[1][1]
    assert commits(files).count("`grep -rl QZX docs`") == 1
    order = [title for title, _lines in groups(files)]
    assert [title.split()[-1] if title.startswith("Check") else title.split()[1] for title in order] == ["QZX-S01-01-01", "L1", "QZX-S01-01-02", "L2"]


def test_a_check_without_a_folder_runs_behind_the_layer_that_writes_what_it_reads(sample):
    session_of(sample)["mode"] = "DELEGATED"
    files = render(sample)
    assert [title[-2:] for title, _text in rule_groups(files)] == ["L1"]
    assert "Run no" not in commits(files) and f"`{RULE}` → expect == 0" in commits(files)


@pytest.mark.parametrize("change", [
    {"scope": "S01-02"}, {"scope": "S02"}, {"tasks": ["writes: lib/"]}, {"tasks": ["writes: lib/**"]}, {"tasks": ["writes: docs/*.txt"]}, {"check": "none because nobody can test it"},
    {"check": {"command": "grep -rc x lib", "expect": ["= 0"], "fails_on": "x"}}])
def test_a_rule_without_a_writer_in_the_session_adds_no_step(sample, change):
    session_of(sample)["mode"] = "DELEGATED"
    rule_of(sample, **change)
    files = render(sample)
    assert rule_groups(files) == [] and "No module writes the ledger" not in commits(files)
    numbers = [int(n) for n in re.findall(r"^  (\d+)\. ", commits(files), re.MULTILINE)]
    assert numbers == list(range(1, 8)) and "sweep_commands" not in commits(files)


@pytest.mark.parametrize("folder", ["docs/*.md", "docs/**", "docs", "./docs/", "."])
def test_the_scope_of_a_rule_may_be_a_folder_or_a_glob(sample, folder):
    session_of(sample)["mode"] = "DELEGATED"
    rule_of(sample, tasks=[f"writes: {folder}"])
    assert [title[-2:] for title, _text in rule_groups(render(sample))] == ["L1", "L2"]


def test_a_check_that_names_no_file_runs_behind_each_layer(sample):
    session_of(sample)["mode"] = "DELEGATED"
    rule_of(sample, check={"command": "python tools/names.py", "expect": ["exit 0"], "fails_on": "x"})
    assert len(rule_groups(render(sample))) == 2


def test_a_rule_command_of_several_lines_stands_in_a_fence(sample):
    session_of(sample)["mode"] = "DELEGATED"
    rule_of(sample, check={"command": "python - <<'END'\nprint(1)\nEND", "expect": ["= 1"], "fails_on": "x"})
    files = render(sample)
    assert "\n    ```\n    python - <<'END'\n    print(1)\n    END\n    ```" in rule_groups(files)[0][1]
    assert "\n       ```\n       python - <<'END'\n" in commits(files)


def test_a_direct_session_names_the_tasks_behind_which_a_rule_is_checked(sample):
    files = render(sample)
    (_title, text), = rule_groups(files, name="direct_acceptance")
    assert "as soon as task 01 has ended" in text


def test_the_sweeps_stand_last_in_the_commit_item_each_one_once(sample):
    config = {"repos": [{"path": ".", "sweep": "python tools/sweep.py docs"}, {"path": "src", "sweep": "python tools/sweep.py docs"}, {"path": "lib", "sweep": "python tools/lib.py"}]}
    text = commits(render(sample, config))
    assert text.count("python tools/sweep.py docs") == 1 and "tools/lib.py" not in text
    assert text.index(RULE) < text.index("tools/sweep.py") < text.index("Commit the first two classes")


def test_the_commit_item_lists_the_paths_of_the_session(sample):
    put(sample, 1, 0, path="docs/keys.md", action="move", moved_from="docs/index-notes.md")
    text = commits(render(sample))
    for path in ("src/orchard/parse.py", "docs/keys.md", "docs/index-notes.md", f"{PLAN.as_posix()}/{ORCHESTRATION}"):
        assert f"`{path}`" in text, path
    assert "`tests/test_parse.py`" not in text and PARSE not in text


def test_an_output_in_another_repository_stands_apart_in_the_commit_item(sample):
    press = sample.root / "vendor" / "press"
    press.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(press)], check=True, capture_output=True)
    put(sample, 0, 1, path="vendor/press/docs/parse-notes.md")
    text = commits(render(sample, {"repos": [{"path": "vendor/press", "sweep": "python tools/sweep.py"}]}))
    assert re.search(r"`vendor/press`: `docs/parse-notes.md`$", text, re.MULTILINE)
    assert "Before the commit in `vendor/press`: `python tools/sweep.py`" in text


def second_repository(sample):
    """The first task also writes into a repository of its own."""
    press = sample.root / "vendor" / "press"
    press.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(press)], check=True, capture_output=True)
    put(sample, 0, 1, path="vendor/press/docs/parse-notes.md")


BOTH = "Before the commit in `vendor/press` and the repository of the plan: "


def test_one_sweep_of_two_repositories_is_one_line_that_names_both(sample):
    second_repository(sample)
    config = {"repos": [{"path": "vendor/press", "sweep": "python s.py"}, {"path": ".", "sweep": " python s.py\n"}]}
    text = commits(render(sample, config))
    assert text.count("`python s.py`") == 1 and f"- {BOTH}`python s.py` → expect exit 0" in text


def two_rules(sample, command="grep -rc x .", **second):
    rule = rule_of(sample, tasks=["writes: vendor/press/"], check={"command": command, "expect": ["= 0"], "fails_on": "x"})
    sample.spec["items"].append({**rule, "id": "R9", "statement": "No note holds an x.", "tasks": ["writes: src/"], "check": {**rule["check"], **second}})


def test_two_rules_with_one_command_and_one_expectation_are_one_line(sample):
    second_repository(sample)
    two_rules(sample, fails_on="y")
    text = commits(render(sample))
    line, = [line for line in text.split("\n") if "`grep -rc x .`" in line]
    assert BOTH in line and re.search(r"Rules R1 \(.+\) and R9 \(No note holds an x\): ", line)
    assert line.endswith("→ expect == 0. It fails on `x` and `y`")


def test_two_rules_with_one_command_and_two_expectations_are_two_lines(sample):
    second_repository(sample)
    two_rules(sample, expect=["<= 4"])
    lines = [line for line in commits(render(sample)).split("\n") if "`grep -rc x .`" in line]
    assert len(lines) == 2 and "`vendor/press`: Rule R1 (" in lines[0] and "the repository of the plan: Rule R9 (" in lines[1]
    assert "→ expect == 0" in lines[0] and "→ expect <= 4" in lines[1]


def test_a_sweep_with_the_command_of_a_rule_adds_its_repository(sample):
    second_repository(sample)
    two_rules(sample, "python s.py", expect=["exit 0"], tasks=[])
    text = commits(render(sample, {"repos": [{"path": "vendor/press", "sweep": "python s.py"}]}))
    lines = [line for line in text.split("\n") if "`python s.py`" in line]
    assert len(lines) == 2 and "Rule R1 (" in lines[0] and "== 0" in lines[0]
    assert "the repository of the plan and `vendor/press`: Rule R9 (" in lines[1] and "expect exit 0" in lines[1]


@pytest.mark.parametrize(("key", "scope", "endings", "wanted"), [
    ("src/pkg", "src/**/*.py", [], True), ("src/pkg", "src/**/*.py", [".py"], True), ("src/pkg", "src/**/*.py", [".md", "none"], False),
    ("src/pkg", "src/**/*.py", None, False), ("src/pkg/a.py", "src/**/*.py", None, True), ("src/a/b", "src/**.py", [".py"], True),
    ("src", "src/**/*.py", [".py"], True), ("src", "src/**/*.py", [".md"], False), ("src", "src/**/*.py", [], True), (".", "**/*.py", [".md"], False),
    ("lib/pkg", "src/**/*.py", [], False), ("docs/rows", "docs/*.md", [".md"], False), ("docs/rows", "docs/*/*.md", [".md"], True), ("docs/rows", "docs/*", [".md"], True),
    ("src/pkg", "src/**/a.test.js", [".js"], True), ("src/pkg", "src/**/a.js", [".test.js"], False), ("src/pkg", "src/**/*.js", [".test.js"], True),
    ("src/pkg", "**/pkg/x?.py", [".py"], True), ("src/pkg", "src/**/Makefile", ["none"], True), ("src/pkg", "src/**/.env", ["none"], True),
    ("src/pkg", "src/**", [".md"], True), ("src/pkg", "src", [".md"], True), ("docs", "docs/deep", [".md"], True)])
def test_a_written_folder_meets_a_glob_that_a_file_below_it_can_match(key, scope, endings, wanted):
    assert ra._meets(key, scope, endings) is wanted


@pytest.mark.parametrize(("path", "endings", "layers"), [("src/pkg/", [".py"], ["L1"]), ("src/pkg", [".py"], ["L1"]), ("src/pkg/", [".md"], []), ("src/pkg/a.txt", None, [])])
def test_a_rule_with_a_glob_counts_a_task_that_writes_a_folder_below_it(sample, path, endings, layers):
    session_of(sample)["mode"] = "DELEGATED"
    rule_of(sample, tasks=["writes: src/**/*.py"])
    put(sample, 0, 0, path="docs/other.txt")
    put(sample, 0, 1, path=path, **({"endings": endings} if endings else {}))
    assert [title[-2:] for title, _text in rule_groups(render(sample))] == layers


# ---- the exit criteria in the last session

EXIT = {"id": "E1", "kind": "exit criterion", "statement": "The full | import runs.", "tasks": ["QZX-S01-01-01"]}


def exits(files, rel=REPORT_ORCHESTRATION):
    return dict(pairs_of(files[rel]))["exit_criteria"]


def promise(sample, **more):
    sample.spec["items"].append({**EXIT, **more})
    sample.task["criteria"][0]["covers"] = [EXIT["id"]]


@pytest.mark.parametrize("scope", ["S01", "S01-01", "plan"])
def test_the_last_session_of_a_sprint_tests_each_exit_criterion(sample, scope):
    promise(sample, scope=scope)
    files = render(sample)
    lines = exits(files)
    at = lines.index("- [ ] E1: The full | import runs.")
    assert lines[at + 1] == "  - must: QZX-S01-01-01 C1, check C1.1: `python -m pytest tests/test_parse.py` → expect exit 0"
    assert "project root" in lines[0]
    assert exits(files, ORCHESTRATION) == []


def second_sprint(sample):
    import copy
    sample.spec["sprints"].append({"number": 2, "name": "Later", "purpose": "Later work", "sessions": [{**copy.deepcopy(session_of(sample, 2)), "number": 1}]})
    sample.files["S02-01"] = copy.deepcopy(sample.files["S01-02"])
    sample.files["S02-01"]["items"][0]["tasks"] = ["QZX-S02-01-01"]
    return "Sprint-02-Later/Session-01-WriteReport/QZX-S02-01-Orchestration.md"


@pytest.mark.parametrize("scope, first, last", [("S01", 1, 0), ("S02", 0, 1), ("plan", 1, 1), (None, 1, 1)])
def test_the_last_session_of_the_plan_tests_the_criteria_of_the_plan_too(sample, scope, first, last):
    rel = second_sprint(sample)
    promise(sample, **({"scope": scope} if scope else {}))
    if scope == "S02":
        del sample.task["criteria"][0]["covers"]
        sample.spec["items"][-1]["tasks"] = ["QZX-S02-01-01"]
    files = render(sample)
    counts = [exits(files, one).count("- [ ] E1: The full | import runs.") for one in (REPORT_ORCHESTRATION, rel)]
    assert counts == [first, last]


SOURCE = "docs/orchard-guide.md"


def depart(sample, **more):
    sample.hold_parts()
    sample.spec["items"].append({"id": "D7", "kind": "decision", "statement": "A crate takes two | lines.", "reason": "The label is long", "reason_from": "own judgment",
                                 "source": {"path": SOURCE, "part": '"A crate takes a line."'}, "tasks": ["QZX-S01-01-01"], **more})


def test_the_last_session_of_the_plan_names_each_item_that_departs_from_its_source(sample):
    depart(sample)
    depart(sample, id="D8", statement="A crate takes no line.")
    files = render(sample)
    text = "\n".join(exits(files))
    assert "closing evidence" in text
    assert f'- [ ] D7 departs from `{SOURCE}`. The source says: "A crate takes a line." The plan says: "A crate takes two | lines." Reason: The label is long' in text
    assert "- [ ] D8 departs" in text and exits(files, ORCHESTRATION) == []
    rel = second_sprint(sample)
    files = render(sample)
    assert "departs" not in "\n".join(exits(files)) and "D7 departs" in "\n".join(exits(files, rel))


@pytest.mark.parametrize("more", [
    {"statement": "A crate\ntakes a line."}, {"statement": None}, {"reason": None}, {"source": None}, {"source": {"path": SOURCE, "part": "## Ledger"}}, {"source": 7}])
def test_an_item_that_says_what_its_source_says_is_no_departure(sample, more):
    depart(sample)
    item = sample.spec["items"][-1]
    for key, value in more.items():
        item.pop(key) if value is None else item.update({key: value})
    assert not any("departs" in line for line in exits(render(sample)))


# ---- the execution strategy

def strategy(files, rel=ORCHESTRATION):
    return dict(pairs_of(files[rel]))["strategy"]


def test_the_strategy_names_the_mode_the_trigger_the_reason_and_each_agent(sample):
    session_of(sample).update(mode="DIRECT", mode_reason="The user\nwatches each step")
    session_of(sample)["tasks"][0]["agent"] = "Opus"
    lines = strategy(render(sample))
    assert lines[0].startswith("**Mode:** DIRECT")
    assert lines[1] == "**Reason:** The user watches each step"
    assert lines[2] == "**Triggers:** 2 Opus tasks: QZX-S01-01-01 and QZX-S01-01-02"
    assert lines[4:] == ["- Task 01, ParseRows: Opus. One new module with a fixed design", "- Task 02, IndexRows: Opus. The key order is still open"]


def test_a_session_without_a_trigger_says_so(sample):
    lines = strategy(render(sample), REPORT_ORCHESTRATION)
    assert lines[0].startswith("**Mode:** DIRECT")
    assert lines[1] == "**Reason:** No trigger holds" and lines[2].startswith("**Triggers:** none of ")


def test_the_strategy_of_version_1_stays_with_the_author():
    files = sp.render_all(make_spec(), TEMPLATES, fields=make_spec())[0]
    text = next(text for rel, text in files.items() if rel.endswith("-Orchestration.md"))
    assert "<!-- FILL:" in line_of(text, "**Reason:**") and "- Task 01" not in text


def test_the_lints_of_an_orchestration_accept_the_generated_text(sample):
    judge(sample)
    session_of(sample)["tasks"][0]["agent"] = "Opus"
    out = sample.root / "built"
    sp.write_tree(render(sample), out)
    done = subprocess.run([sys.executable, "-B", str(SCRIPTS / "lint_plan_strategy.py"), str(out / ORCHESTRATION)], capture_output=True, text=True, encoding="utf-8", check=False)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_other_files_hold_no_strategy_of_a_session(sample):
    files = render_2(sample)[1]
    assert not any("- Task 01, ParseRows:" in files[rel] for rel in (MASTER, PARSE))
