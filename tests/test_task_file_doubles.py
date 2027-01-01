"""Tests for the state with two folders or two files for one number: each command refuses it, and works again when the old one is gone."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import token_saver_scan as tss
from test_plan_fields_command import Fields
from test_task_file_names import CAPS, built_plan, first_file, scan_of

COUNT = "ReadTheWholeLedgerAndCountItsRowsForReaders"


def _first_task(plan):
    return plan.spec["sprints"][0]["sessions"][0]["tasks"][0]


CHANGES = {
    "sprint": lambda plan: plan.spec["sprints"][0].update(name="Abacus"),
    "session": lambda plan: plan.spec["sprints"][0]["sessions"][0].update(name="Abacus"),
    "task": lambda plan: _first_task(plan).update(name="Abacus"),
    "agent": lambda plan: _first_task(plan).update(agent="Haiku"),
    "cap": lambda plan: plan.config_path.write_text(plan.config_path.read_text(encoding="utf-8").replace("file_max: 60", "file_max: 36"), encoding="utf-8"),
}


def answered_plan(folder, capsys, *, change=None):
    """A built plan whose questions are answered. `change` applies before the first build."""
    folder.mkdir()
    plan = Fields(folder, capsys)
    plan.config_path.write_text(plan.config_path.read_text(encoding="utf-8") + f"context:\n  token_saver: true\n{CAPS}  file_max: 60\n", encoding="utf-8")
    for session in plan.spec["sprints"][0]["sessions"]:
        session.update(mode="DELEGATED", mode_reason="The user wants runners")
    _first_task(plan)["name"] = COUNT
    if change:
        CHANGES[change](plan)
    plan.answer_all()
    plan.fill()
    plan.run("build")
    return plan


def commands(plan, file, capsys):
    """{the name of a command: a call that gives its exit code and its text} for the task of a file."""
    import dispatch_preflight
    import plan_checks
    import scaffold_deviations
    import spawn_prompt
    recovery = next(file.parent.glob("*-Recovery.md"))
    spawn = ("--task", file, "--project-root", plan.root, "--recovery", recovery, "--with", "none")

    def call(script, *words):
        def run():
            capsys.readouterr()
            code = script.main([str(word) for word in words])
            said = capsys.readouterr()
            return code, said.out + said.err
        return run

    scan = ("--scan", "--plan", plan.out, "--config", plan.config_path)
    return {
        "scan": call(tss, *scan), "write-estimates": call(tss, *scan, "--write-estimates", "--task", file),
        **{f"checks {moment}": call(plan_checks, "--plan", plan.out, "--bodies-dir", plan.bodies, "--at", moment) for moment in plan_checks.MOMENTS},
        **{f"fields {level}": (lambda level=level: plan.fields(level)) for level in ("S01-01", "S01-02", "S01", "PLAN")},
        "prompt": call(spawn_prompt, *spawn), "lists": call(spawn_prompt, *spawn, "--lists"), "dry run": call(spawn_prompt, *spawn, "--dry-run"),
        "overlap": call(dispatch_preflight, "overlap", "--candidate", file, "--running", next(file.parent.glob("*-S01-01-02-*.md"))),
        "deviations": call(scaffold_deviations, "check", plan.out),
    }


def unmeasured(plan):
    """The files that still hold a slot of the write-back."""
    return [path.name for path in plan.out.rglob("*.md") if "{writeback:" in path.read_text(encoding="utf-8")]


def set_base(file):
    """The values that a run writes into the Recovery file before the first prompt."""
    path = next(file.parent.glob("*-Recovery.md"))
    text = re.sub(r"(?m)^- `QZX_S01_BASE` = [^\r\n]*", "- `QZX_S01_BASE` = " + "0123456789" * 4, path.read_text(encoding="utf-8"))
    path.write_text(text.replace("<!-- from: census -->", "<!-- from: census -->\n- CENSUS `row_size` = 30 (scaffold 40; the notes at abc; 2030-01-15)"), encoding="utf-8")


@pytest.mark.parametrize("change", list(CHANGES))
def test_no_command_works_beside_an_old_folder_or_file_and_each_one_does_without_it(tmp_path, capsys, change):
    plan = answered_plan(tmp_path / "late", capsys)
    old = first_file(plan)
    CHANGES[change](plan)
    code, lines = plan.run("build")  # the run that makes the state writes, and tells the old one
    [told] = [line for line in lines if line.startswith("FINDING: ")]
    new = next(path for path in plan.out.rglob("QZX-S01-01-01-*.md") if path != old)
    both = [{"sprint": path.parent.parent, "session": path.parent}.get(change, path) for path in (new, old)]
    way = f"{both[1]} is not in the manifest. Move what you need out of it, and take it out of the plan folder"
    assert code == 1 and all(str(path) in told for path in both) and told.endswith(way)
    assert unmeasured(plan) == []
    set_base(new)
    before = plan.tree()
    for file in (new, old):
        for name, run in commands(plan, file, capsys).items():
            code, said = run()
            assert code == 2 and all(str(path) in said.replace("\\\\", "\\") for path in both), (name, code, said[:600])
            assert plan.tree() == before, name
    for extra in ((), ("--force",)):  # the build behind it finds the state and writes nothing
        code, lines = plan.run("build", *extra)
        assert code == 2 and f"{way}. No file was written." in lines[-1] and lines[-1].startswith("REFUSED: ")
        assert plan.tree() == before
    both[1].rename(tmp_path / "taken")
    fresh = answered_plan(tmp_path / "early", capsys, change=change)
    twin = first_file(fresh)
    assert twin.relative_to(fresh.out) == new.relative_to(plan.out)
    set_base(twin)
    asked = commands(fresh, twin, capsys)
    for name, run in commands(plan, new, capsys).items():
        code, said = run()
        other, words = asked[name]()
        assert (code, "REFUSED: the" in said) == (other, False), (name, said[:600])
        if name in ("scan", "prompt", "lists", "dry run", "overlap", "deviations"):
            shown = [re.sub(r"\b[0-9a-f]{12,40}\b", "", text.replace("\\", "/").replace((tmp_path / part).as_posix(), "")) for text, part in ((said, "late"), (words, "early"))]
            assert shown[0] == shown[1], name


def auto_run_of(plan, capsys):
    """An auto run over the plan: the line of its next session, and the Orchestration that it enters."""
    import auto_run

    def call(*words):
        capsys.readouterr()
        code = auto_run.main(["--config", str(plan.config_path), *map(str, words)])
        lines = capsys.readouterr().out.strip().splitlines()
        return code, lines[:-1], json.loads(lines[-1])

    (plan.root / "planwise" / "Backlog").mkdir(exist_ok=True)
    code, lines, payload = call("--init", "--plan", next(plan.out.glob("*-Master-Plan.md")), "--max-sessions", "1")
    if code:
        return code, lines[0]
    code, _lines, payload = call("--enter", "--run", payload["run"])
    return code, payload["orchestration"]


LOG_RE = re.compile(r"(?m)^(?:\*Last Updated:.*|\| \d{4}-\d\d-\d\d \|.*)$\n?")


@pytest.mark.parametrize("change", ["sprint", "session", "task"])
def test_a_plan_goes_from_a_rename_to_its_run_by_the_words_of_the_messages(tmp_path, capsys, change):
    """The end is the plan that had the new name from the start. Only the log of the change, and the sizes of the files that hold it, differ."""
    plan = answered_plan(tmp_path / "late", capsys)
    old = first_file(plan)
    CHANGES[change](plan)
    _code, lines = plan.run("build")
    told = next(line for line in lines if line.startswith("FINDING: "))
    gone = Path(re.search(r"(?:beside both: .*\. )(.*?) is not in the manifest\. Move what you need out of it, and take it out of the plan folder$", told)[1])
    assert gone == {"sprint": old.parent.parent, "session": old.parent}.get(change, old)
    code, said = auto_run_of(plan, capsys)
    assert code == 1 and said.startswith("plan-awaiting-user-action: ") and str(gone) in said
    assert plan.fields("S01-01")[0] == plan.run("build")[0] == 2
    gone.rename(tmp_path / "taken")
    fresh = answered_plan(tmp_path / "early", capsys, change=change)
    ends = []
    for one in (plan, fresh):
        for _time in range(2):  # the figures of the closing rows settle in the second build
            assert one.run("build")[0] in (0, 1)
        for level in ("S01-01", "S01-02", "S01"):
            code, said = one.fields(level)
            assert code == 0, said
        assert unmeasured(one) == [] and scan_of(one)[0] == 0
        texts = {path.relative_to(one.out).as_posix(): path.read_text(encoding="utf-8") for path in one.out.rglob("*") if path.is_file()}
        ends.append({rel: re.sub(r"\d[\d.,]*", "#", LOG_RE.sub("", re.sub(r"\b[0-9a-f]{12,40}\b", "", text))) for rel, text in texts.items()})
        ends.append(auto_run_of(one, capsys))
    assert ends[0] == ends[2]
    assert ends[1] == ends[3] and ends[1][0] == 0 and ends[1][1].endswith("QZX-S01-01-Orchestration.md")


def test_a_second_task_file_of_a_person_stops_the_build_before_it_writes(tmp_path, capsys):
    plan = answered_plan(tmp_path / "plan", capsys)
    first = first_file(plan)
    second = Path(shutil.copy2(first, first.with_name(first.name.replace("-Sonnet-", "-Opus-"))))
    plan.change()
    plan.store()
    before = plan.tree()
    for extra in ((), ("--force",)):
        code, lines = plan.run("build", *extra)
        assert code == 2 and lines[-1].startswith("REFUSED: ") and str(first) in lines[-1] and str(second) in lines[-1]
        assert plan.tree() == before
    second.unlink()
    assert plan.run("build")[0] in (0, 1) and unmeasured(plan) == []


def test_a_new_abbreviation_leaves_measured_files_and_names_each_old_one(tmp_path, capsys):
    plan = built_plan(tmp_path, capsys)
    bodies = plan.bodies.with_name("bodies-new")
    bodies.mkdir()
    for path in plan.bodies.iterdir():
        if path.is_file() and "manifest" not in path.name:
            (bodies / path.name.replace("QZX", "QZY")).write_text(path.read_text(encoding="utf-8").replace("QZX", "QZY"), encoding="utf-8")

    def build():
        import plan_build
        capsys.readouterr()
        code = plan_build.main(["build", "--spec", str(bodies / plan.spec_path.name), "--bodies-dir", str(bodies), "--out", str(plan.out),
                                "--config", str(plan.config_path), "--skip-index", "--force"])
        return code, capsys.readouterr().out.splitlines()

    old = [path for path in plan.out.rglob("QZX-*") if path.is_file()]
    code, lines = build()
    told = next(line for line in lines if line.startswith("FINDING: "))
    assert code == 1 and unmeasured(plan) == [] and all(f"{path} is not in the manifest" in told for path in old)
    before = plan.tree()
    assert build()[0] == 2 and plan.tree() == before
    assert scan_of(plan)[0] == 2
    for path in old:
        path.unlink()
    assert build()[0] in (0, 1) and scan_of(plan)[0] == 0 and unmeasured(plan) == []


# ---- each further command of the list in `test_plan_copies.py`

def _further(plan, file):
    """{script: its words} for the task of a file. Each one reads the plan folder by a search."""
    session, out = file.parent, plan.out
    sprint, recovery, orchestration = session.parent, next(session.glob("*-Recovery.md")), next(session.glob("*-Orchestration.md"))
    sprint_plan = next(sprint.glob("*-Sprint-Plan.md"))
    return {
        "accept_runner_return": [("--task", file, "--recovery", recovery, "--repo-root", plan.root)],
        "check_session_fill": [(session,), (file,)], "discovery_repairs": [("--meta-dir", out, "--closing", "QZX-S01-01-02", "status")],
        "dispatch_preflight": [("prereq", "--sprint-plan", sprint_plan), ("upstream", "--candidate", file, "--plan-root", out), ("depends", "--candidate", file, "--plan-root", out),
                               ("blind", "--candidate", file, "--recovery", recovery)],
        "estimate_reconcile": [("check", out)], "flag_subject_diff": [("--sprint-plan", sprint_plan, "--orchestration", orchestration, "--session", "QZX-S01-01")],
        "lint_context_part": [("--meta-dir", out), (file,)], "lint_execution_input": [("--sprint", sprint, "--master-plan", next(out.glob("*-Master-Plan.md")))],
        "lint_plan_strategy": [(orchestration,)], "lint_task_file_structure": [(out,), (file,)], "outputs_coverage": [("named", "--outputs", session / "Outputs", "--tasks", file, "--side", "producer")],
        "release_review": [("packet", "--plan", out, "--config", plan.config_path)], "scaffold_plan": [("check-headings", out), ("check-scope-line", session), ("writeback", "--dir", out)],
        "lint_verification_gates": [(out, "--no-execute")],
    }


@pytest.mark.parametrize("change", ["session", "task"])
def test_each_further_command_refuses_beside_an_old_folder_or_task_file(tmp_path, capsys, change):
    plan = built_plan(tmp_path, capsys)
    new = first_file(plan)
    first = new.parent if change == "session" else new
    old = first.with_name("Session-01-Zebra" if change == "session" else new.name.replace("-Sonnet-", "-Haiku-"))
    shutil.copytree(first, old) if change == "session" else shutil.copy2(first, old)
    before = plan.tree()

    def call(name, words):
        done = subprocess.run([sys.executable, "-B", str(Path(tss.__file__).with_name(f"{name}.py")), *map(str, words)], capture_output=True, cwd=plan.root, check=False)
        return done.returncode, (done.stdout + done.stderr).decode("utf-8", errors="replace")

    asked = [(name, words) for name, calls in _further(plan, new).items() for words in calls]
    for name, words in asked:
        code, said = call(name, words)
        assert code in (2, 3) and "no command works beside both" in said and str(first) in said and str(old) in said, (name, words, code, said[-800:])
        assert plan.tree() == before, name
    old.rename(tmp_path / "taken")
    for name, words in asked:
        assert "no command works beside both" not in call(name, words)[1], name


def test_a_cap_that_goes_back_opens_neither_the_old_file_nor_the_new_one(tmp_path, capsys):
    import spawn_lists as lists
    plan = answered_plan(tmp_path / "plan", capsys)
    old = first_file(plan)
    plan.task["steps"][0]["text"] = "Write the parser behind the new cap."
    CHANGES["cap"](plan)
    plan.run("build")
    plan.config_path.write_text(plan.config_path.read_text(encoding="utf-8").replace("file_max: 36", "file_max: 60"), encoding="utf-8")
    new = next(path for path in plan.out.rglob("QZX-S01-01-01-*.md") if path != old)
    for file in (old, new):
        with pytest.raises(lists.DoubleFolder, match="has 2 files"):
            lists.open_task(file, plan.root)
    old.rename(tmp_path / "taken")
    assert "behind the new cap" in json.dumps(lists.open_task(new, plan.root).typed)


def test_no_size_comes_from_an_old_fields_copy(tmp_path, capsys):
    """A renamed session, whose new name stands in front of the old one, so the last folder by name is the old one."""
    plan = answered_plan(tmp_path / "plan", capsys)
    old = first_file(plan).parent
    CHANGES["session"](plan)
    plan.files["S01-01"]["tasks"][0]["outputs"][1].update(adds_bytes="400 lines")
    plan.run("build")
    plan.files["S01-02"]["tasks"][0]["outputs"][0].update(adds_bytes="6000 lines")
    for level in ("S01-01", "S01-02"):
        code, said = plan.fields(level)
        assert code == 2 and str(old) in said
    old.rename(tmp_path / "taken")
    sprint = next(plan.out.rglob("*-Sprint-Plan.md"))
    before = sprint.read_text(encoding="utf-8")
    code, said = plan.fields("S01-02")
    assert code == 0, said
    total = [re.search(r"(?m)^\*\*Estimated Tokens:\*\* ~([\d.]+)K", text)[1] for text in (before, sprint.read_text(encoding="utf-8"))]
    assert float(total[1]) > float(total[0]) + 15


# ---- a file with the text of a task that the fields do not hold
