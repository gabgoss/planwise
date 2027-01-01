"""Tests for scripts/plan_sample_runs.py: both samples of each check and each question, and the project that a sample gets."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_checks as pc
import plan_questions as pq
import plan_sample_runs as pst
from plan_texts import sample

SCRIPT = Path(pc.__file__)
TODO, DONE = sample({"steps": [{"text": "TODO: write the rows."}]}), sample({"steps": [{"text": "Write the rows."}]})


def _todo(plan):
    for _where, _up, task in plan.tasks:
        for step in task["steps"]:
            if "TODO" in step["text"]:
                yield plan.finding("the step holds TODO")


def entry(run=_todo, **more):
    return {"id": "todo", "versions": (2,), "moments": ("lint", "build"), "severity": "WARNING", "run": run, "bad": TODO, "good": DONE, **more}


def without(key):
    return {name: value for name, value in entry().items() if name != key}


def seen_by(**parts):
    """What a check finds in the project of its sample."""
    found = {}

    def look(plan):
        if found:  # the good sample
            return []
        found.update(at=plan.at, root=plan.root, bodies=plan.bodies_dir and {path.name: path.read_text(encoding="utf-8") for path in plan.bodies_dir.iterdir()},
                     files={path.relative_to(plan.root).as_posix() for path in plan.root.rglob("*") if path.is_file() and ".git" not in path.parts}, config=plan.config,
                     user=os.environ.get("CLAUDE_CONFIG_DIR"))
        if (plan.root / ".git").exists():
            found["git"] = [subprocess.run(["git", *args], cwd=plan.root, capture_output=True, text=True, check=True).stdout.split("\n")[:-1]
                            for args in (("ls-files",), ("ls-files", "-o"), ("log", "--format=%an <%ae>"), ("config", "--show-origin", "--list"))]
        return []
    more = {key: parts.pop(key) for key in ("reads_notes",) if key in parts}
    assert pst.check_failures(entry(look, bad={**TODO, **parts}, **more)) == ["todo: the check is silent on `bad`"]
    return found


# --- the checks ---

def test_a_check_that_does_what_it_must_has_no_failure():
    assert pst.check_failures(entry()) == []


def test_a_check_that_reads_a_wrong_field_name_is_named(monkeypatch, capsys):
    def misread(plan):
        for _where, _up, task in plan.tasks:
            for step in task["steps"]:
                if "TODO" in str(step.get("txt")):
                    yield plan.finding("the step holds TODO")
    broken = (entry(), entry(misread, id="misread"))
    assert pst.self_test(checks=broken, questions=()) == ["checks=2 questions=0", "misread: the check is silent on `bad`"]
    monkeypatch.setattr(pc, "CHECKS", broken)
    monkeypatch.setattr(pq, "QUESTIONS", pq.QUESTIONS[:2])
    assert pc.main(["--self-test"]) == 1
    assert "misread: " in capsys.readouterr().out
    monkeypatch.setattr(pc, "CHECKS", broken[:1])
    assert pc.main(["--self-test"]) == 0 and capsys.readouterr().out.splitlines()[0] == "checks=1 questions=2"


def test_a_check_that_speaks_on_its_good_sample_is_named():
    assert pst.check_failures(entry(good=TODO)) == ["todo: the check speaks on `good`: the step holds TODO"]


@pytest.mark.parametrize("held", [without("bad"), entry(bad=None), entry(bad={}), entry(bad={"tree": {}}), entry(bad="TODO")])
def test_a_check_without_a_sample_is_named(held):
    assert pst.check_failures(held) == ["todo: the check has no sample `bad`"]


def test_a_check_that_crashes_and_a_sample_that_cannot_be_read_are_named():
    def crashes(plan):
        yield plan.finding("found before the crash")
        raise KeyError("rows")
    found = pst.check_failures(entry(crashes))
    assert len(found) == 2 and all("KeyError" in line and "\n" not in line for line in found)
    assert "PlanError" in pst.check_failures(entry(bad={"tree": {"a.md": "x"}}))[0]
    assert "`repo`" not in str(found) and "unknown part repo" in pst.check_failures(entry(good={**DONE, "repo": {}}))[0]


def test_a_check_that_could_not_do_its_work_on_a_sample_is_named():
    def blocked(plan):
        plan.incomplete("git cannot search")
        return []
    found = pst.check_failures(entry(blocked))
    assert len(found) == 2 and "silent on `bad`" in found[0] and all("git cannot search" in line for line in found) and "`good`" in found[1]
    assert "`good`" in pst.check_failures(entry(good={**DONE, "at": "close"}))[0], "the check does not run at this moment"


# --- the questions ---

def test_a_question_whose_samples_are_swapped_is_named():
    held = pq.QUESTIONS[0]
    assert pst.question_failures(held) == []
    swapped = pq.Question(held.id, held.moment, held.who, held.condition, held.words, held.goes_to, held.owes_not, held.owes)
    found = pst.question_failures(swapped)
    assert len(found) == 2 and found[0] == f"{held.id}: nobody is asked on `owes`" and "`owes_not`" in found[1]


def test_a_question_without_a_sample_or_with_a_condition_that_crashes_is_named():
    held = pq.QUESTIONS[0]
    empty = pq.Question(held.id, held.moment, held.who, held.condition, held.words, held.goes_to, None, held.owes_not)
    assert pst.question_failures(empty) == [f"{held.id}: the question has no sample `owes`"]
    broken = pq.Question(held.id, held.moment, held.who, lambda subject: subject.nothing, held.words, held.goes_to, held.owes, held.owes_not)
    assert len(pst.question_failures(broken)) == 2 and "AttributeError" in pst.question_failures(broken)[0]


# --- the project of a sample ---

def test_the_parts_of_a_sample_stand_in_a_project_of_its_own(monkeypatch):
    monkeypatch.setenv("GIT_DIR", "elsewhere")
    before, folder = dict(os.environ), os.getcwd()
    found = seen_by(files={"docs/new.md": "New \u00e9\n"}, repository={"docs/rows.md": "Rows\n", "tools/a b.py": "A = 1\n"},
                    manifest={"stale": {"a.md": "0"}, "plan_size": {"sessions": 3}}, record=[{"field": "facts[rows].value", "old": 14, "new": 15}])
    assert dict(os.environ) == before and os.getcwd() == folder and not found["root"].exists()
    tracked, others, authors, settings = found["git"]
    assert (tracked, others, authors) == (["docs/rows.md", "tools/a b.py"], ["docs/new.md"], ["Sample <sample@example.invalid>"])
    assert all(line.startswith("file:.git/config") for line in settings)
    assert json.loads(found["bodies"]["ABC-build-manifest.json"]) == {"files": {}, "stale": {"a.md": "0"}, "plan_size": {"sessions": 3}}
    assert found["bodies"]["ABC-value-changes.jsonl"] == '{"field": "facts[rows].value", "old": 14, "new": 15}\n'
    assert found["config"] is None and not Path(found["user"]).exists()


def test_a_sample_without_the_parts_has_no_repository_and_no_bodies_folder():
    found = seen_by()
    assert (found["at"], found["bodies"], found["files"]) == ("lint", None, set()) and "git" not in found
    assert seen_by(at="build", reads_notes=True)["at"] == "build" and seen_by(reads_notes=True)["bodies"] == {}


def test_the_names_of_the_two_files_follow_the_plan():
    tree = {name: text.replace('"ABC"', '"QZX"') for name, text in TODO["tree"].items()}
    assert set(seen_by(tree=tree, record=[], manifest={})["bodies"]) == {"QZX-build-manifest.json", "QZX-value-changes.jsonl"}


def test_a_repository_that_git_refuses_is_named(monkeypatch):
    monkeypatch.setattr(pst, "_commit", lambda root, files: pst._git(root, "no-such-verb"))
    assert "git no-such-verb" in pst.check_failures(entry(bad={**TODO, "repository": {}}))[0]


# --- the entries of a project ---

def test_the_samples_of_a_project_are_counted_and_a_wrong_entry_is_named(tmp_path):
    own = {"id": "open-word", "kind": "check", "command": "grep -w TBD {file}", "bad": "The owner is TBD.", "good": "The owner is Ann."}
    asked = {"id": "who-is-told", "kind": "question", "words": "Who is told?", "bad": "TBD", "good": "The support team."}
    config = {"_project_root": tmp_path, "_planwise_root": tmp_path / "planwise", "plan_checks": [own, asked]}
    assert pst.self_test(checks=(entry(),), questions=(), config=config) == ["checks=2 questions=1"]
    config["plan_checks"].append({**own, "id": "silent", "bad": "The owner is Ann."})
    found = pst.self_test(checks=(), questions=(), config=config)
    assert len(found) == 2 and found[1].startswith("plan_checks[2]: ") and "`bad`" in found[1]


# --- the command ---

def test_the_command_proves_each_sample_of_the_plugin(tmp_path):
    (tmp_path / ".git").mkdir()
    done = subprocess.run([sys.executable, "-B", str(SCRIPT), "--self-test"], capture_output=True, text=True, encoding="utf-8", cwd=tmp_path, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.splitlines() == [f"checks={len(pc.CHECKS)} questions={len(pq.QUESTIONS)}"]


def test_a_check_that_left_out_a_session_did_its_work_on_the_sample():
    assert pst.check_failures(entry(lambda plan: plan.left_out(["S01-01"]) or _todo(plan))) == []
