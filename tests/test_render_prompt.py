"""Tests for scripts/render_prompt.py: the session values of the spawn prompt, and the braces that a template may hold."""

import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import dispatch_preflight as dp
import plan_fields as pf
import render_prompt as rp
import render_rows as rr
import scaffold_plan as sp
from test_plan_fields import Sample
from test_render_rows import ORCHESTRATION, PLAN, READ_PATH, line_of, render_2
from test_scaffold_plan import TEMPLATES, make_spec

SLOT_RE = re.compile(r"\{prompt:\w+\}")
RECOVERY = f"{READ_PATH}/QZX-S01-01-Recovery.md"
OUTPUTS = f"{PLAN.as_posix()}/{READ_PATH}/Outputs"
CONSTRAINT_4 = "4. If you encounter an ambiguity requiring a file not in Required Context, STOP"
CONSTRAINT_5 = "5. Never run a git verb that rewrites the shared tree or index. The forbidden verbs:"
FILLER = "Filler line, delete it from the prompt:"
BASE_LINE = "*A comparison of a task that names no base commit"


@pytest.fixture
def sample(tmp_path):
    """The shared sample with a session that hands each task to a runner, because only such a session has a skeleton."""
    sample = Sample(tmp_path)
    sample.spec["sprints"][0]["sessions"][0]["mode"] = "DELEGATED"
    return sample


def skeleton(text):
    return "\n".join(dp.skeleton_fence(text))


def shipped():
    return skeleton(sp.read_lf(TEMPLATES / "orchestration.md"))


def templates_with(folder, old, new):
    """A copy of the shipped templates whose Orchestration holds `new` in place of `old`."""
    shutil.copytree(TEMPLATES, folder)
    path = folder / "orchestration.md"
    text = sp.read_lf(path)
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
    return folder


def render_with(sample, templates, version=2, **more):
    """The first Orchestration of the sample, or of a plan of version 1, from these templates."""
    if version == 1:
        files, _rec = sp.render_all(make_spec(), templates)
        return next(text for name, text in files.items() if name.endswith("-Orchestration.md"))
    spec, errors = sample.derived()
    assert errors == []
    more = {"plan_dir": sample.root / PLAN, **more}
    return sp.render_all(pf.to_core(spec, sample.root), templates, project_root=sample.root, fields=spec, **more)[0][ORCHESTRATION]


def prompt_of(sample):
    return skeleton(render_2(sample)[1][ORCHESTRATION])


def environment(prompt):
    """The lines between the block for the approval and the one for the first dispatch, or the slot."""
    return prompt.split("before the task)\n\n", 1)[1].split("\n\n{prompt:first_dispatch}", 1)[0].split("\n")


# ---- the braces that a template may hold

def test_a_name_without_a_value_in_a_constraint_is_refused(sample, tmp_path):
    folder = templates_with(tmp_path / "templates", CONSTRAINT_4, CONSTRAINT_4 + " at {interpreter path}")
    with pytest.raises(ValueError, match=r"orchestration\.md.*constraint 4.*\{interpreter path\}.*\{prompt:<name>\}"):
        render_with(sample, folder)


@pytest.mark.parametrize("planted", ["{path}", "`git show {rev}`", "{plugin_root}", "{census:rows}", "{SprintName}", "{prompt:}", "{}",
                                     "{a {prompt:task_id}}", "{one entry"])
def test_each_other_brace_of_the_skeleton_is_refused(sample, tmp_path, planted):
    folder = templates_with(tmp_path / "templates", CONSTRAINT_4, f"{CONSTRAINT_4} {planted}")
    with pytest.raises(ValueError, match="constraint 4"):
        render_with(sample, folder)


def test_version_1_refuses_no_brace_and_keeps_each_slot(sample, tmp_path):
    folder = templates_with(tmp_path / "templates", CONSTRAINT_4, CONSTRAINT_4 + " at {interpreter path} {one entry")
    prompt = skeleton(render_with(sample, folder, version=1))
    assert CONSTRAINT_4 + " at {interpreter path} {one entry" in prompt
    assert SLOT_RE.findall(prompt) == SLOT_RE.findall(shipped())


@pytest.mark.parametrize(("old", "planted"), [
    ("one line per\nfinding. An Output path", "one line per {path}\nfinding. An Output path"),
    (CONSTRAINT_5, CONSTRAINT_5 + " `git -C {folder} {prompt:base} {Abbrev}`"),
    (FILLER, FILLER + " ~{T} tool calls, {interpreter path}"),
])
def test_a_brace_in_an_exempt_place_comes_out_as_the_template_writes_it(sample, tmp_path, old, planted):
    folder = templates_with(tmp_path / "templates", old, planted)
    assert planted in skeleton(render_with(sample, folder))


@pytest.mark.parametrize(("old", "planted"), [
    (CONSTRAINT_5, CONSTRAINT_5 + " {rev}"),  # no code span
    (CONSTRAINT_5, CONSTRAINT_5 + " `git show` {rev} `x`"),  # between two code spans
    ("6. Permitted per", "6. `{rev}` Permitted per"),  # the next constraint
    ("Turn economy:", "Turn economy: {T}"),  # behind the filler line
    ("This task operates within:", FILLER + " {T}"),  # a filler line of another section
    ("This task operates within:", "5. `{rev}`"),  # an item 5 of another section
    ("{prompt:next_task}.", "{prompt:next_task}. {rev}"),  # the line above the resume clause
])
def test_a_brace_beside_an_exempt_place_is_refused(sample, tmp_path, old, planted):
    folder = templates_with(tmp_path / "templates", old, planted)
    with pytest.raises(ValueError, match=r"orchestration\.md"):
        render_with(sample, folder)


def test_the_shipped_skeleton_renders_and_keeps_the_braces_that_are_no_slot(sample):
    prompt, before = prompt_of(sample), shipped()
    assert prompt.split("Resume clause (", 1)[1] == before.split("Resume clause (", 1)[1]
    assert '`git show "{rev}:{path}" > {copy}`, with `-C {repo}` after `git`' in prompt
    assert line_of(prompt, FILLER) == line_of(before, FILLER)


def test_each_slot_of_the_shipped_skeleton_is_filled_or_kept(sample):
    prompt, before = prompt_of(sample), shipped()
    assert set(SLOT_RE.findall(before)) - set(SLOT_RE.findall(prompt)) == {"{prompt:output_dir}", "{prompt:environment}"}
    assert "Plugin root:      {prompt:plugin_root}" in prompt
    assert "FILL" not in prompt
    # Beside the exempt places only slots are left.
    first = prompt.split("\nResume clause", 1)[0].split("\n")
    assert [token for token in dp.brace_tokens(dp.drop_inline_code(first)) if not SLOT_RE.fullmatch(token)] == []


def test_the_run_time_names_hold_the_slots_of_the_prompt():
    assert rr.RUNTIME_NAME_RE.fullmatch("prompt:task_id")
    assert not rr.RUNTIME_NAME_RE.fullmatch("prompt:") and not rr.RUNTIME_NAME_RE.fullmatch("prompt:task id")


# ---- the values of the session

def test_the_header_holds_the_base_name_and_the_output_folder(sample):
    prompt = prompt_of(sample)
    assert "Session ID:       QZX-S01-01\n" in prompt
    assert line_of(prompt, "Base commit:").startswith("Base commit:      QZX_S01_BASE={prompt:base}  (")
    assert line_of(prompt, "Output directory:") == f"Output directory: {{prompt:project_root}}/{OUTPUTS}"


@pytest.mark.parametrize("place", ["none", "outside"])
def test_an_output_folder_without_a_place_below_the_root_keeps_its_slot(sample, tmp_path, place):
    text = render_with(sample, TEMPLATES, plan_dir=None if place == "none" else tmp_path / "elsewhere")
    assert "Output directory: {prompt:output_dir}\n" in text


def test_a_session_with_the_defaults_names_its_folder_its_shell_and_its_interpreter(sample):
    assert environment(prompt_of(sample)) == [
        "Environment:      run each command from the project root in `bash`",
        "Interpreter:      `python`, as the commands name it"]


@pytest.mark.parametrize("name", [".venv/Scripts/python.exe", ".venv/bin/python"])
def test_the_interpreter_of_the_project_wins_over_the_one_of_the_commands(sample, name):
    path = sample.root / name
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    assert environment(prompt_of(sample))[1] == f"Interpreter:      `{name}`, from the project root"


def test_tasks_that_agree_give_one_folder_shell_and_tool(sample):
    for task, folder in ((sample.task, "tools/"), (sample.index, "./tools")):
        task.update(folder=folder, shell="pwsh")
    sample.task["claims"][0]["tool"] = "grep 3.11"
    (sample.root / "tools").mkdir()
    assert environment(prompt_of(sample)) == [
        "Environment:      run each command from `tools`, relative to the project root, in `pwsh`",
        "Interpreter:      `python`, as the commands name it",
        "Tools:            `grep 3.11`"]


def check_of(sample):
    return sample.task["criteria"][0]["checks"][0]


@pytest.mark.parametrize(("command", "shown"), [
    ("env/bin/python -m pytest tests/test_parse.py", "env/bin/python"), ("C:/Python/python.exe -m pytest tests/test_parse.py", "C:/Python/python.exe"),
    ("{fact:py} -m pytest tests/test_parse.py", "python3.12"), ("~/env/bin/python tests/test_parse.py", "~/env/bin/python"),
])
def test_the_interpreter_is_named_with_its_folder(sample, command, shown):
    sample.spec["facts"].append({"id": "py", "kind": "value", "value": "python3.12", "from": "assumption"})
    check_of(sample)["command"] = command
    assert environment(prompt_of(sample))[1] == f"Interpreter:      `{shown}`, as the commands name it"


def test_an_interpreter_below_the_home_folder_names_no_user(sample):
    check_of(sample)["command"] = f"{Path.home().as_posix()}/env/bin/python tests/test_parse.py"
    assert environment(prompt_of(sample))[1] == "Interpreter:      `~/env/bin/python`, as the commands name it"


def change_folder(sample):
    sample.index["folder"] = "docs"


def change_shell(sample):
    sample.index["shell"] = "pwsh"


def change_check(sample):
    sample.task["criteria"][0]["checks"][0]["folder"] = "tests"


def change_tool(sample):
    sample.task["claims"][0]["tool"] = "grep 3.11"
    sample.index["criteria"][0]["checks"][0]["tool"] = "grep 3.8"


def change_interpreter(sample):
    sample.index["criteria"][0]["checks"].append({"command": "node tests/keys.js", "expect": ["exit 0"], "fails_on": "today"})


def program_folder(sample):
    check_of(sample)["command"] = "env/bin/python -m pytest tests/test_parse.py"
    sample.index["criteria"][0]["checks"].append({"command": "python tests/keys.py", "expect": ["exit 0"], "fails_on": "today"})


def program_fact(sample):
    sample.spec["facts"].append({"id": "py", "kind": "value", "value": "python3.12", "from": "assumption"})
    check_of(sample)["command"] = "{fact:py} -m pytest tests/test_parse.py"
    sample.index["criteria"][0]["checks"].append({"command": "python tests/keys.py", "expect": ["exit 0"], "fails_on": "today"})


def program_of_the_run(sample):
    sample.spec["facts"].append({"id": "py", "kind": "measured", "command": "ls env", "counted": "The program"})
    check_of(sample)["command"] = "{fact:py} -m pytest tests/test_parse.py"


@pytest.mark.parametrize("change", [program_folder, program_fact, program_of_the_run, change_folder, change_shell, change_check, change_tool, change_interpreter])
def test_an_environment_that_depends_on_the_task_keeps_its_slot(sample, change):
    change(sample)
    assert environment(prompt_of(sample)) == [line_of(shipped(), "{prompt:environment}")]


def test_the_tool_of_a_cited_fact_counts(sample):
    env = typed_env(sample)
    env.typed_plan["facts"].append({"id": "sort", "kind": "value", "value": 3, "tool": "sort 9.4"})
    assert not any("sort 9.4" in line for line in rp.environment_lines(env))
    env.typed_session["tasks"][0]["steps"][0]["text"] = "Write {fact:sort} rows."
    assert "Tools:            `sort 9.4`" in rp.environment_lines(env)


def typed_env(sample, **more):
    spec, errors = sample.derived()
    assert errors == []
    sprint = spec["sprints"][0]
    values = {"tmpl": "orchestration", "version": 2, "rec": rr.Rec(), "project_root": sample.root, "plan_dir": str((sample.root / PLAN).resolve()),
              "typed_plan": spec, "typed_sprint": sprint, "typed_session": sprint["sessions"][0], "spec": spec, "sprint": sprint,
              "session": sprint["sessions"][0], "vals": {"Abbrev": rr.M("QZX"), "XX": rr.M("01"), "YY": rr.M("01")}}
    return SimpleNamespace(**{**values, **more})


@pytest.mark.parametrize("value", [7, None, ["docs"], {"a": 1}, "  "])
def test_a_value_of_a_wrong_type_counts_as_no_value(sample, value):
    env = typed_env(sample)
    task = env.typed_session["tasks"][0]
    task.update(folder=value, shell=value)
    task["criteria"][0]["checks"][0].update(folder=value, tool=value)
    task["steps"][0]["runs"] = value
    assert rp.environment_lines(env) == ["Environment:      run each command from the project root in `bash`",
                                         "Interpreter:      `python`, as the commands name it"]


def test_a_folder_that_only_the_run_knows_keeps_the_slot(sample):
    env = typed_env(sample)
    for task in env.typed_session["tasks"]:
        task["folder"] = "{census:folder}"
    assert rp.environment_lines(env) is None


def test_a_session_without_a_task_keeps_the_slot(sample):
    env = typed_env(sample)
    env.typed_session["tasks"] = []
    assert rp.environment_lines(env) is None


# ---- the text of the Recovery file

def recovery_line(sample, version=2, **more):
    lines = [line_of(sp.read_lf(TEMPLATES / "recovery.md"), BASE_LINE)]
    return rp.r_prompt_values(lines, 0, typed_env(sample, tmpl="recovery", version=version, **more))


def test_the_recovery_file_says_what_a_runner_receives(sample):
    lines, count = recovery_line(sample)
    assert count == 1
    assert "The slot `QZX_S01_BASE` holds that commit" in lines[0]
    assert lines[1] == ""
    assert lines[2:] == [f"*Each runner receives these values in its prompt: the base commit as `QZX_S01_BASE`, the output folder `{OUTPUTS}` below "
                         + "the project root, and this environment: run each command from the project root in `bash`; interpreter `python`, "
                         + "as the commands name it.*"]


def test_the_rendered_recovery_file_and_the_prompt_hold_the_same_values(sample):
    spec, files = render_2(sample)
    assert pf.version_of(spec) == 2
    told = line_of(files[RECOVERY], "*Each runner receives")
    prompt = skeleton(files[ORCHESTRATION])
    assert f"`{line_of(prompt, 'Output directory:').split('}/', 1)[1]}`" in told
    for line in environment(prompt):
        assert line.split(":", 1)[1].strip() in told
    assert "QZX_S01_BASE=" in prompt and told.count("`QZX_S01_BASE`") == 1


@pytest.mark.parametrize(("folder", "place"), [("../press", "`../press`, relative to the project root,"), ("/srv/press", "`/srv/press`"),
                                               ("C:/press", "`C:/press`"), ("./", "the project root")])
def test_a_folder_is_named_from_where_it_starts(sample, folder, place):
    env = typed_env(sample)
    for task in env.typed_session["tasks"]:
        task["folder"] = folder
    assert rp.environment_lines(env)[0] == f"Environment:      run each command from {place} in `bash`"


def test_two_spellings_of_one_folder_agree(sample):
    env = typed_env(sample)
    for task, folder in zip(env.typed_session["tasks"], ("tools\\sub", f"{sample.root.as_posix()}/tools/sub/"), strict=True):
        task["folder"] = folder
    assert rp.environment_lines(env)[0] == "Environment:      run each command from `tools/sub`, relative to the project root, in `bash`"


@pytest.mark.parametrize(("folder", "place"), [(".\\", "the project root"), ("{root}", "the project root"), ("{home}", "`~`"), ("{home}/press", "`~/press`"),
                                               ("~/press/", "`~/press`"), ("$HOME/press", "`$HOME/press`")])
def test_a_folder_names_no_user(sample, folder, place):
    env = typed_env(sample)
    for task in env.typed_session["tasks"]:
        task["folder"] = folder.replace("{root}", str(sample.root)).replace("{home}", str(Path.home()))
    assert rp.environment_lines(env)[0] == f"Environment:      run each command from {place} in `bash`"


@pytest.mark.parametrize("mode", ["DIRECT", None])
def test_a_session_without_a_runner_names_only_its_base(sample, mode):
    session = sample.spec["sprints"][0]["sessions"][0]
    session.pop("mode")
    session.update({"mode": mode} if mode else {})
    lines, count = recovery_line(sample)
    assert count == 1 and len(lines) == 1 and "The slot `QZX_S01_BASE` holds that commit" in lines[0]
    assert "Each runner receives" not in render_2(sample)[1][RECOVERY]


def test_the_recovery_file_names_what_the_dispatch_fills(sample):
    sample.index["shell"] = "pwsh"
    lines, _count = recovery_line(sample, plan_dir=None)
    assert lines[2] == ("*Each runner receives these values in its prompt: the base commit as `QZX_S01_BASE`, the output folder that the "
                        "dispatch names, and the environment of its own task.*")


def test_the_recovery_file_of_version_1_stays(sample):
    assert recovery_line(sample, version=1) is None
