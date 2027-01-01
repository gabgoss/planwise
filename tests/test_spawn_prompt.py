"""Tests for scripts/spawn_prompt.py: the call, its options, its exit codes and the lines of a prompt, over a built plan of version 2."""

import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(ROOT / "scripts"))

import dispatch_preflight
import spawn_prompt
from test_render_rows import INDEX, ORCHESTRATION, PARSE, READ_PATH, make_meta
from test_typed_build import Plan

FIRST, SECOND = "QZX-S01-01-01", "QZX-S01-01-02"
RECOVERY = f"{READ_PATH}/QZX-S01-01-Recovery.md"
COPY = f"{READ_PATH}/QZX-S01-01-Fields.json"
# The commit that the run writes as the base of the session.
SHA = "0123456789abcdef0123456789abcdef01234567"


def build(folder, change=None):
    """The root of a project with the sample plan, built with its Orchestration, its copies and its Recovery files. Both sessions are DELEGATED."""
    plan = Plan(folder, SimpleNamespace(readouterr=lambda: SimpleNamespace(out="")))
    if change:
        change(plan)
    for session in plan.spec["sprints"][0]["sessions"]:
        session.update(mode="DELEGATED", mode_reason="The user wants runners")
    plan.fill()
    plan.run("build")
    assert plan.out.is_dir()
    return plan


class Run:
    """One built plan of a test, whose copy and Recovery file it can change, and the script over it."""

    def __init__(self, root, capsys, monkeypatch, half=""):
        self.root, self.capsys, self.patch = root, capsys, monkeypatch
        self.plan = root / "planwise" / "Plans" / "OrchardLedger" / half
        self.task, self.recovery, self.copy = self.plan / PARSE, self.plan / RECOVERY, self.plan / COPY

    def edit(self, change):
        """`change` gets the parsed copy of the first session."""
        data = json.loads(self.copy.read_text(encoding="utf-8"))
        change(data)
        self.copy.write_text(json.dumps(data), encoding="utf-8")

    def set(self, number=1, **fields):
        self.edit(lambda data: data["session"]["tasks"][number - 1].update(fields))

    def show_outputs(self):
        """The Output line of the first task names each output of the copy, as a build writes it."""
        rows = json.loads(self.copy.read_text(encoding="utf-8"))["session"]["tasks"][0]["outputs"]
        self.output_line(", ".join(f"`{path}`" for row in rows for path in (row["path"], *row.get("split", []))))

    def output_line(self, value, task=None):
        file = task or self.task
        text, count = re.subn(r"(?m)^\*\*Output:\*\*[^\r\n]*", lambda _line: f"**Output:** {value}", file.read_text(encoding="utf-8"))
        assert count == 1
        file.write_text(text, encoding="utf-8")

    def fact(self, **fact):
        """The plan gets a fact, and the first step of the first task cites it."""
        def change(data):
            data["plan"].setdefault("facts", []).append(fact)
            data["session"]["tasks"][0]["steps"][0]["text"] += f" Mind {{fact:{fact['id']}}}."
        self.edit(change)

    def record(self, *lines):
        """The lines stand under Key Findings of the Recovery file."""
        text = self.recovery.read_text(encoding="utf-8")
        self.recovery.write_text(text.replace("<!-- from: census -->", "\n".join(["<!-- from: census -->", *lines])), encoding="utf-8")

    def base(self, value):
        """The run has written this text into the slot of the base commit."""
        text = self.recovery.read_text(encoding="utf-8")
        self.recovery.write_text(re.sub(r"(?m)^- `QZX_S01_BASE` = [^\r\n]*", f"- `QZX_S01_BASE` = {value}", text), encoding="utf-8")

    def main(self, *argv):
        self.capsys.readouterr()
        code = spawn_prompt.main([str(word) for word in argv])
        out, err = self.capsys.readouterr()
        if code:
            assert out == ""
        return code, out, err

    def call(self, *extra, task=None, with_ids="none"):
        words = [] if with_ids is None else ["--with", with_ids]
        return self.main("--task", task or self.task, "--project-root", self.root, "--recovery", self.recovery, *words, *extra)

    def prompt(self, *extra, **more):
        code, out, err = self.call(*extra, **more)
        assert code == 0, err
        return out


@pytest.fixture(scope="session", name="built")
def built_fixture(tmp_path_factory):
    return build(tmp_path_factory.mktemp("spawn")).root


@pytest.fixture(name="run")
def run_fixture(built, tmp_path, capsys, monkeypatch):
    root = tmp_path / "an orchard"  # each path of the project holds a space
    shutil.copytree(built, root)
    run = Run(root, capsys, monkeypatch)
    run.base(SHA)
    run.record("- CENSUS `row_size` = 30 (scaffold 40; the notes at abc; 2030-01-15)")  # the second task cites this measured fact
    return run


def line_of(text, start):
    return next((line for line in text.split("\n") if line.startswith(start)), None)


# ---------------------------------------------------------------- a value that is absent

def test_a_fact_that_nothing_produces_stops_the_prompt(run):
    run.fact(id="crates", kind="value")
    for extra in ((), ("--dry-run",)):
        code, _out, err = run.call(*extra)
        assert code == 1
        assert "EMPTY census: " in err and "crates" in err


def test_a_dry_run_takes_a_value_that_the_run_brings(run):
    run.fact(id="crates", kind="value", command="wc -l docs/orchard-guide.md")
    assert run.call("--dry-run")[0] == 0
    assert run.call()[0] == 1
    run.record("- CENSUS `crates` = (scaffold 40; pending)")
    code, out, _err = run.call("--dry-run")
    assert code == 0 and "You are dispatched" not in out
    assert run.call()[0] == 1


def test_a_call_without_with_names_the_slot_recovery(run):
    for words in (None, "", " , "):
        code, _out, err = run.call(with_ids=words)
        assert code == 1 and "recovery" in err


def test_an_unknown_slot_of_the_skeleton_is_refused(run):
    path = run.plan / ORCHESTRATION
    path.write_text(path.read_text(encoding="utf-8").replace("{prompt:next_task}", "{prompt:harvest}"), encoding="utf-8")
    code, _out, err = run.call()
    assert code == 1 and "harvest" in err


# ---------------------------------------------------------------- the input

def test_a_session_without_a_copy_exits_2(run):
    run.copy.unlink()
    code, _out, err = run.call()
    assert code == 2 and "fields copy" in err


def test_a_session_of_version_1_exits_2(run):
    run.edit(lambda data: (data["session"].update(spec_version=1), data["plan"].update(spec_version=1)))
    assert run.call()[0] == 2


@pytest.mark.parametrize("text", ["{", "[]", "\x00", '{"plan": {}, "sprint": {}, "session": {"spec_version": 2, "tasks": 5}}'])
def test_a_broken_copy_exits_2_with_the_file(run, text):
    run.copy.write_text(text, encoding="utf-8")
    code, _out, err = run.call()
    assert code == 2 and run.copy.name in err


def test_a_value_of_a_wrong_type_ends_in_no_traceback(run):
    for fields in ({"steps": 5}, {"outputs": [5]}, {"effects": ["x"], "stops": 3, "takes": {}}):
        run.set(**fields)
        assert run.call()[0] in (0, 1, 2)


def test_an_orchestration_without_the_skeleton_exits_2(run):
    path = run.plan / ORCHESTRATION
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("## Spawn-Prompt Skeleton", "## Words"), encoding="utf-8")
    code, _out, err = run.call()
    assert code == 2 and path.name in err
    path.unlink()
    assert run.call()[0] == 2


@pytest.mark.parametrize("which", ["task", "recovery"])
def test_a_missing_file_exits_2(run, which):
    getattr(run, which).unlink()
    code, _out, err = run.call()
    assert code == 2 and getattr(run, which).name in err


def test_a_task_that_the_copy_lacks_exits_2(run):
    other = run.task.with_name("QZX-S01-01-09-Sonnet-Other.md")
    shutil.copy2(run.task, other)
    assert run.call(task=other)[0] == 2


def test_a_wrong_option_exits_1(run):
    for words in (["--basket"], ["--dispatch", "x"], ["--dispatch", "0"], ["--dispatch", "2"]):
        assert run.call(*words)[0] == 1, words
    assert run.main()[0] == 1


def test_help_exits_0(run):
    with pytest.raises(SystemExit) as stop:
        spawn_prompt.main(["--help"])
    assert not stop.value.code


def test_a_relative_task_path_starts_at_the_working_folder_or_the_project(run, monkeypatch):
    whole = run.prompt()
    relative = run.task.relative_to(run.root)
    assert run.prompt(task=relative) == whole
    monkeypatch.chdir(run.root)
    assert run.prompt(task=relative) == whole


# ---------------------------------------------------------------- the ids of --with

def test_none_gives_the_sequential_text_in_each_spelling(run):
    text = run.prompt()
    assert text == run.prompt(with_ids=" NONE ")
    assert "## SEQUENTIAL DISPATCH" in text and "## PARALLEL DISPATCH" not in text
    assert line_of(text, "Recovery file:").endswith("/QZX-S01-01-Recovery.md")
    assert line_of(text, "Dispatched with:") == "Dispatched with:  none"


def test_ids_give_the_parallel_text_and_their_outputs_out_of_scope(run):
    text = run.prompt(with_ids=f" {SECOND} , {SECOND}")
    assert "## PARALLEL DISPATCH" in text and "## SEQUENTIAL DISPATCH" not in text
    assert line_of(text, "Recovery file:") is None
    assert line_of(text, "Dispatched with:") == f"Dispatched with:  {SECOND}"
    assert "`docs/index-notes.md`" in line_of(text, "- **Out of scope:**")
    assert "docs/index-notes.md" not in line_of(run.prompt(), "- **Out of scope:**")


@pytest.mark.parametrize("ids", ["QZX-S01-01-09", "QZX-S01-02-01", FIRST, f"none,{SECOND}", "02"])
def test_a_wrong_id_exits_1(run, ids):
    code, _out, err = run.call(with_ids=ids)
    assert code == 1 and "--with" in err


# ---------------------------------------------------------------- the lines

def test_the_result_holds_no_slot_and_no_note(run):
    text = run.prompt()
    assert "{prompt:" not in text
    assert not re.search(r"\([^()\n]*omit when", text, re.IGNORECASE)
    assert "Filler line" not in text and "Resume clause" not in text and "Operational Ceiling Notice" not in text
    assert "\n\n\n" not in text
    assert line_of(text, "Census:") is None and line_of(text, "Pinned blocks:") is None
    assert line_of(text, "Scratch prefix:").startswith(f"Scratch prefix:   {FIRST}-  (start every")


def test_each_clause_of_the_hook_stands_in_the_result(run):
    hook = (ROOT / "hooks" / "agent-guard.ts").read_text(encoding="utf-8")
    clauses = re.findall(r"(?m)^  '(.+)',$", hook[hook.index("CLAUSES: readonly"):].partition("]\n")[0])
    assert len(clauses) >= 8
    for text in (run.prompt(), run.prompt(with_ids=SECOND)):
        assert [clause for clause in clauses if clause not in text] == []


def test_the_prompt_passes_the_prompt_check(run):
    path = run.root / "prompt.md"
    assert run.call("--out", path)[:2] == (0, "")
    code = dispatch_preflight.main(["prompt", "--prompt", str(path)])
    assert code == 0, run.capsys.readouterr().out


def test_out_leaves_the_prompt_in_utf_8_and_stays_as_it_was_on_an_error(run):
    path = run.root / "prompt.md"
    whole = run.prompt()
    run.call("--out", path)
    assert path.read_bytes().decode("utf-8") == whole and "—" in whole
    run.recovery.unlink()
    assert run.call("--out", path)[0] == 2
    assert path.read_bytes().decode("utf-8") == whole
    assert b"\r" not in path.read_bytes()


def test_an_out_file_that_cannot_be_written_exits_2(run):
    assert run.call("--out", run.root / "docs")[0] == 2


def test_lists_prints_both_lists_and_needs_no_slot(run):
    code, out, _err = run.call("--lists")
    assert code == 0
    lists = json.loads(out)
    assert set(lists) == {"write", "read"}
    assert "src/orchard/parse.py" in [entry["path"] for entry in lists["write"]]


def test_a_meta_plan_takes_both_spellings_of_an_id(tmp_path, capsys, monkeypatch):
    plan = build(tmp_path, make_meta)
    run = Run(plan.root, capsys, monkeypatch, "Meta-QZX")
    run.base(SHA)
    text = run.prompt(with_ids="QZX-META-S01-01-02")
    assert text == run.prompt(with_ids=SECOND)
    assert line_of(text, "You are dispatched").startswith(f"You are dispatched to execute ONE task: {FIRST}.")
    assert "/Meta-QZX/" in line_of(text, "Output directory:")


def test_a_recovery_file_with_crlf_gives_the_same_prompt(run):
    run.fact(id="crates", kind="value", command="wc -l docs/orchard-guide.md")
    run.record("- CENSUS `crates` = 44 (scaffold 40; the guide at abc; 2030-01-15)")
    whole = run.prompt()
    run.recovery.write_bytes(run.recovery.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert run.prompt() == whole and line_of(whole, "Census:") == "Census:           crates=44"


def test_the_last_task_names_no_next_one(run):
    assert run.prompt().rstrip().endswith(f"Do NOT proceed to task\n{SECOND}.")
    assert run.prompt(task=run.plan / INDEX).rstrip().endswith("Do NOT proceed to task\nof a later session.")


# ---------------------------------------------------------------- a constraint that the Orchestration lacks

def test_an_older_orchestration_gets_no_prompt_and_the_text_to_add(run):
    whole, path = run.prompt(), run.plan / ORCHESTRATION
    text = path.read_text(encoding="utf-8")
    start, end = text.index("9. Install nothing"), text.index("## SCOPE BOUNDARY")
    rule = text[start:end].strip()
    path.write_text(text[:start] + text[end:], encoding="utf-8")
    for extra in ((), ("--dry-run",), ("--out", run.root / "prompt.md")):
        code, _out, err = run.call(*extra)
        assert code == 1 and [line[:27] for line in err.splitlines() if line.startswith("MISSING ")] == ["MISSING 9. Install nothing:"]
        assert path.name in err and err.endswith(f"\n{rule}\n")
    assert not (run.root / "prompt.md").exists() and run.call("--lists")[0] == 0
    path.write_text(f"{text[:start]}{rule}\n\n{text[end:]}", encoding="utf-8")
    assert run.prompt() == whole


def test_an_orchestration_without_any_constraint_names_each_one(run):
    path = run.plan / ORCHESTRATION
    text = path.read_text(encoding="utf-8")
    path.write_text(text[:text.index("## HARD CONSTRAINTS")] + text[text.index("## SCOPE BOUNDARY"):], encoding="utf-8")
    code, _out, err = run.call()
    assert code == 1 and [line.split()[1] for line in err.splitlines() if line.startswith("MISSING ")] == [f"{number}." for number in range(1, 10)]
    assert "\n## HARD CONSTRAINTS" in err


def test_a_person_who_runs_a_task_needs_no_constraint(run):
    run.set(runs_in="main session")
    path = run.plan / ORCHESTRATION
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("9. Install nothing", "9. Buy nothing"), encoding="utf-8")
    assert run.prompt().startswith("No runner gets ")
