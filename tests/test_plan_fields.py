"""Tests for scripts/plan_fields.py: a correct plan with one fields file per session, and the public functions.

The tests of the two rule modules import the sample from here. The path rules read the disk and ask git, so the sample stands in a temporary repository with real files.
"""

import copy
import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import impact_search
import plan_derive_rules
import plan_fields as pf
import plan_resolve_rules
import scaffold_plan as sp
from check_identifier_leaks import git_env
from test_scaffold_plan import TEMPLATES, make_spec, make_spec_2

PLANNER_KEYS = {
    "task": {"number", "name", "title", "agent", "agent_reason", "blind_to", "runs_in", "depends_on", "outputs", "optional_sections"},
    "output": {"path", "action", "endings", "moved_from", "section", "split", "when", "names_from"},
}
FILE_1, FILE_2 = "QZX-fields-S01-01.json", "QZX-fields-S01-02.json"
AT = "sprint[0].session[0].task[0]"
# The files of the sample with each part that its fields name. The rules of `resolve` look the parts up.
PARTS = {"docs/orchard-guide.md": "# Notes\n\n## Ledger\n\nA crate takes a line.\n",
         "docs/index-notes.md": "# Notes\n\n## Keys\n\nKeys are sorted.\n",
         "src/orchard/index.py": "def index_rows(text):\n    return sorted(parse_rows(text))\n",
         "tests/test_parse.py": "def test_row():\n    pass\n\n\ndef test_short():\n    pass\n"}
REPORT = {
    "number": 1, "name": "ReportRows", "title": "Report how many rows the ledger holds", "agent": "Sonnet",
    "agent_reason": "One document from two sources",
    "outputs": [{"path": "Outputs/report.md", "action": "create", "adds_bytes": "20 lines",
                 "holds": [{"name": "## Rows", "from": "step 1"}]}],
    "steps": [{"number": 1, "text": "Write the report with {fact:row_limit} rows at most.", "covers": ["N1"],
               "reads": [{"path": "docs/parse-notes.md", "part": "## Row Format", "for": "The format"}]}],
    "criteria": [{"text": "The report names the row format.",
                  "checks": [{"command": "grep -c '^## Rows' Outputs/report.md", "expect": ["= 1"],
                              "expect_from": "docs/orchard-guide.md ## Ledger", "fails_on": "today"}]}],
    "answers": [{"ask": "who-reads", "about": "outputs[0]", "answer": "The owner of the ledger"}],
}


def _git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, env=git_env())


def _write(root, *paths):
    for path in paths:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("# Notes\n", encoding="utf-8")


def _split(merged):
    """The shared spec and the fields file of each session, taken apart by the planner's keys."""
    spec, files = copy.deepcopy(merged), {}
    for sprint in spec["sprints"]:
        for session in sprint["sessions"]:
            entries = []
            for task in session["tasks"]:
                entry = {"number": task["number"], **{key: task.pop(key) for key in list(task) if key not in PLANNER_KEYS["task"]}}
                entry["outputs"] = [{"path": out["path"], **{key: out.pop(key) for key in list(out) if key not in PLANNER_KEYS["output"]}}
                                    for out in task["outputs"]]
                entries.append(entry)
            files[f"S{sprint['number']:02d}-{session['number']:02d}"] = {"tasks": entries}
    return spec, files


class Sample:
    """A correct plan of version 2 in a repository of its own: the shared spec, and `files` with the fields of each session."""

    def __init__(self, folder):
        self.root, self.bodies = folder / "orchard", folder / "orchard" / "planwise" / "bodies"
        self.config = {"_plans_dir": self.root / "planwise" / "Plans", "_planwise_root": self.root / "planwise"}
        self.bodies.mkdir(parents=True)
        _git(self.root, "init", "-q")
        _write(self.root, *PARTS)
        (self.root / ".gitignore").write_text("build/\n", encoding="utf-8")
        merged = make_spec_2()
        merged["sprints"][0]["sessions"].append({"number": 2, "name": "WriteReport", "objective": "Report the ledger",
                                                 "tasks": [copy.deepcopy(REPORT)]})
        for task, name in zip(merged["sprints"][0]["sessions"][0]["tasks"], ("D1", "N1"), strict=True):
            task["steps"][0]["covers"] = [name]
        self.spec, self.files = _split(merged)
        self.files["S01-01"]["items"] = [{"id": "N1", "kind": "flag", "statement": "The notes state the key order.", "tasks": ["QZX-S01-01-02"]}]
        self.files["S01-02"].update(
            facts=[{"id": "row_limit", "kind": "value", "value": 40, "from": "assumption"}],
            items=[{"id": "N1", "kind": "requirement", "statement": "The report stays short.", "tasks": ["QZX-S01-02-01"]}])
        self.task, self.index = self.files["S01-01"]["tasks"]
        self.report = self.files["S01-02"]["tasks"][0]

    def load(self, **more):
        for name, data in self.files.items():
            text = data if isinstance(data, str) else json.dumps(data)
            (self.bodies / f"QZX-fields-{name}.json").write_text(text, encoding="utf-8")
        return pf.load(self.spec, self.bodies, **more)

    def merged(self):
        spec, errors = self.load()
        assert errors == []
        return spec

    def derived(self, notes=None, config=None, last=None):
        """(the spec behind `derive`, its errors)."""
        spec = self.merged()
        return spec, pf.derive(spec, self.root, last, notes=notes, config={**self.config, **(config or {})})

    def hold_parts(self):
        """Write the parts into each file that no test has changed."""
        for path, text in PARTS.items():
            if (self.root / path).is_file() and (self.root / path).read_text(encoding="utf-8") == "# Notes\n":
                (self.root / path).write_text(text, encoding="utf-8")

    def errors(self, notes=None, config=None):
        self.hold_parts()
        spec, errors = self.derived(notes, config)
        return errors + pf.resolve(spec, {**self.config, **(config or {})}, self.root, notes=notes)

    def tasks(self, **more):
        """The tasks of the plan behind a `derive` without an error."""
        spec, errors = self.derived(**more)
        assert errors == []
        return sp._plan_tasks(spec)


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def _one(errors, *parts):
    assert len(errors) == 1, errors
    for part in parts:
        assert part in errors[0], errors[0]


@pytest.fixture
def vendored(sample):
    """The sample with a repository of its own below `vendor/press`, which the first task writes into."""
    press = sample.root / "vendor" / "press"
    press.mkdir(parents=True)
    _git(press, "init", "-q")
    path = "vendor/press/docs/parse-notes.md"
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]["path"] = path
    sample.task["outputs"][1]["path"] = path
    sample.report["steps"][0]["reads"][0]["path"] = path
    sample.task["criteria"][1]["checks"][0]["command"] = f"grep -c '^## Row Format' {path}"
    return sample


def _commit(sample):
    """Commit each file of the sample, so that the files have a state at a commit."""
    _git(sample.root, "add", "-A")
    _git(sample.root, "-c", "user.name=Orchard", "-c", "user.email=orchard@example.org", "commit", "-q", "-m", "Rows")


def _recovery(sample, *statuses):
    """The Recovery file of the first session, with one status for each task."""
    folder = sample.config["_plans_dir"] / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-01-ReadPath"
    folder.mkdir(parents=True, exist_ok=True)
    rows = "".join(f"| {k} | Rows | Sonnet | {status} | - |\n" for k, status in enumerate(statuses, 1))
    (folder / "QZX-S01-01-Recovery.md").write_text(f"## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n{rows}",
                                                   encoding="utf-8")


def _press(sample, monkeypatch, apart=False):
    """A repository beside the project, below the home folder. `apart`: as on another drive, where no relative path leads to it."""
    press, real = sample.root.parent / "press", os.path.relpath
    _write(press, "docs/press-notes.md")
    _git(press, "init", "-q")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(sample.root.parent))

    def relpath(path, start=os.curdir):
        if Path(path).is_relative_to(press) and not Path(start).is_relative_to(press):
            raise ValueError("path is on mount 'D:', start on mount 'C:'")
        return real(path, start)
    if apart:
        monkeypatch.setattr(os.path, "relpath", relpath)
    return press


def _lints(sample, config=None):
    """The errors of `derive` and then of the lint."""
    config = {**sample.config, **(config or {})}
    spec, errors = sample.derived(config=config)
    return errors + sp.lint_spec(spec, sp.DEFAULT_TEMPLATES, sample.root, config=config)


def _read(path, **more):
    return {"path": path, "for": "The rows", **more}


# ---- the correct plan, and what `load` returns

def test_the_correct_plan_gives_no_error_in_any_reader(sample):
    merged = sample.merged()
    assert sample.errors() == []
    for spec in (merged, sample.derived()[0]):
        assert sp.lint_spec(spec, sp.DEFAULT_TEMPLATES, sample.root, config=sample.config) == []


def test_load_puts_each_field_back_into_its_task_and_leaves_the_shared_spec_alone(sample):
    before = copy.deepcopy(sample.spec)
    del sample.task["steps"][0]["covers"], sample.index["steps"][0]["covers"]
    merged = sample.merged()
    assert merged["sprints"][0]["sessions"][0] == make_spec_2()["sprints"][0]["sessions"][0]
    assert sample.spec == before


def test_the_session_stands_in_front_of_its_own_ids_and_in_each_place_that_cites_one(sample):
    sample.report["verdicts"] = [{"name": "Rows", "words": "row_limit", "evidence": ["{fact:row_size}", "{{fact:row_limit}}"], "recompute": "x"}]
    merged = sample.merged()
    task = merged["sprints"][0]["sessions"][1]["tasks"][0]
    assert [fact["id"] for fact in merged["facts"]] == ["row_size", "S01-02.row_limit"]
    assert merged["items"][-1]["id"] == "S01-02.N1"
    assert task["steps"][0]["covers"] == ["S01-02.N1"]
    assert "{fact:S01-02.row_limit} rows" in task["steps"][0]["text"]
    assert task["verdicts"][0]["words"] == "S01-02.row_limit"
    assert task["verdicts"][0]["evidence"] == ["{fact:row_size}", "{{fact:row_limit}}"]


def test_two_sessions_can_give_one_short_id(sample):
    sample.files["S01-01"]["facts"] = [{"id": "row_limit", "kind": "value", "value": 7, "from": "assumption"}]
    assert sample.errors() == []


def test_a_blank_beside_a_cited_id_changes_nothing(sample):
    sample.report["steps"][0]["covers"] = ["N1 ", " N1"]
    assert sample.merged()["sprints"][0]["sessions"][1]["tasks"][0]["steps"][0]["covers"] == ["S01-02.N1"] * 2
    assert sample.errors() == []
    sample.files["S01-02"]["items"][0]["id"] = "N1 "
    assert sample.errors() == []
    sample.report["steps"][0]["covers"] = ["N1", "N2 "]
    _one(sample.errors(), "'covers' names N2, and no item has this id")


def test_each_key_of_a_task_and_an_output_has_one_owner():
    for kind, keys in PLANNER_KEYS.items():
        assert keys.isdisjoint(pf.AUTHOR_KEYS[kind])
        assert keys | set(pf.AUTHOR_KEYS[kind]) == set(sp.SCHEMA_2[kind])


@pytest.mark.parametrize("numbered", [True, False])
def test_a_version_1_spec_comes_back_unchanged(tmp_path, numbered):
    spec = dict(make_spec(), spec_version=1) if numbered else make_spec()
    before = copy.deepcopy(spec)
    merged, errors = pf.load(spec, tmp_path)
    assert merged is spec and spec == before and errors == []
    assert pf.resolve(spec, {}, tmp_path) == []


def test_a_new_session_of_an_old_plan_reads_its_own_file_only(sample):
    late = {**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2}
    late["tasks"][0]["depends_on"] = []
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    sample.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    _write(sample.root, "docs/parse-notes.md", "src/orchard/ledger.py")
    (sample.root / "docs" / "parse-notes.md").write_text("## Row Format\n", encoding="utf-8")
    merged, errors = sample.load()
    assert errors == []
    assert merged["sprints"][0]["sessions"][:2] == make_spec()["sprints"][0]["sessions"]
    assert [fact["id"] for fact in merged["facts"]] == ["S01-03.row_limit"]
    assert pf.resolve(merged, sample.config, sample.root) == []
    del late["spec_version"]
    _one(sample.load()[1], "QZX-fields-S01-03.json", "version 1", '"spec_version": 2')


@pytest.mark.parametrize(("plan", "session", "version"), [
    (None, None, 1), (1, None, 1), (2, None, 2), (1, 2, 2), (2, 1, 1), (2, "none given", 2), (True, None, 1)])
def test_the_version_of_a_session_wins_over_the_version_of_the_plan(plan, session, version):
    spec = {} if plan is None else {"spec_version": plan}
    own = None if session is None else {} if session == "none given" else {"spec_version": session}
    assert pf.version_of(spec, own) == version


# ---- each error of `load`

@pytest.mark.parametrize(("key", "value"), [("title", "Another title"), ("agent", "Opus"), ("depends_on", [])])
def test_a_key_of_the_planner_in_a_fields_file_is_refused(sample, key, value):
    sample.task[key] = value
    _one(sample.load()[1], f"{FILE_1}: tasks[0]: key '{key}' belongs to the planner")


def test_a_key_of_the_planner_in_an_output_entry_is_refused(sample):
    sample.task["outputs"][1]["action"] = "create"
    _one(sample.load()[1], f"{FILE_1}: tasks[0].outputs[1]: key 'action' belongs to the planner")


def test_a_key_of_the_author_in_the_shared_spec_is_refused(sample):
    task = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]
    task["steps"] = []
    task["outputs"][0]["cap"] = "90 lines"
    errors = sample.load()[1]
    assert [error.split(". ")[0] for error in errors] == [
        f"{AT}: key 'steps' belongs to the author of the session", f"{AT}.outputs[0]: key 'cap' belongs to the author of the session"]
    assert all(FILE_1 in error for error in errors)


def test_a_key_that_the_build_computes_is_refused(sample):
    sample.task["criteria"][0]["checks"][0]["kind"] = "work"
    _one(sample.load()[1], f"{FILE_1}: tasks[0].criteria[0].checks[0]: the build computes the key 'kind'")


def test_the_cause_of_a_shared_thing_is_no_key_of_the_author(sample):
    sample.task["takes"] = [{"kind": "port", "name": "8080", "freed_in": 1, "cause": "paid"}]
    _one(sample.load()[1], f"{FILE_1}: tasks[0].takes[0]: the build computes the key 'cause'")


def test_a_key_that_the_build_computes_is_refused_in_the_shared_spec_too(sample):
    sample.spec["items"][0]["because"] = {"scope": "x"}
    _one(sample.load()[1], "plan.items[0]: the build computes the key 'because'")


@pytest.mark.parametrize("change", [
    lambda s: s.task.update(notes="x"), lambda s: s.task["steps"][0].update(notes="x"), lambda s: s.files["S01-01"].update(notes=[])])
def test_an_unknown_key_of_a_fields_file_is_refused(sample, change):
    change(sample)
    _one(sample.load()[1], FILE_1, "unknown key 'notes'")


@pytest.mark.parametrize(("old", "new", "at"), [
    ('"tasks": [{', '"tasks": [], "tasks": [{', "tasks"),
    ('"for": "The row format"', '"for": "x", "for": "The row format"', "tasks[0].steps[0].reads[0].for"),
])
def test_a_key_that_stands_twice_in_one_object_is_refused_with_its_path(sample, old, new, at):
    text = json.dumps(sample.files["S01-01"])
    assert text.count(old) == 1
    sample.files["S01-01"] = text.replace(old, new)
    _one(sample.load()[1], f"{FILE_1}: {at}: this key stands twice")


def test_one_key_in_two_objects_is_no_double(tmp_path):
    (tmp_path / "x.json").write_text('[{"a": 1, "b": {"a": 2}}, {"a": 3}]', encoding="utf-8")
    assert pf.read_json(tmp_path / "x.json") == ([{"a": 1, "b": {"a": 2}}, {"a": 3}], [])


def test_an_entry_for_an_output_that_the_planner_does_not_list_is_refused(sample):
    sample.task["outputs"][0]["path"] = "src/orchard/parser.py"
    _one(sample.load()[1], f"{FILE_1}: tasks[0].outputs[0]: 'path' is src/orchard/parser.py", "src/orchard/parse.py, docs/parse-notes.md")


def test_an_entry_for_a_task_that_the_planner_does_not_list_is_refused(sample):
    sample.index["number"] = 3
    _one(sample.load()[1], f"{FILE_1}: tasks[1]: 'number' is 3", "It lists: 1, 2")


def test_two_entries_for_one_task_or_one_output_are_refused(sample):
    sample.files["S01-01"]["tasks"].append({"number": 1})
    sample.task["outputs"].append({"path": "docs/parse-notes.md"})
    errors = sample.load()[1]
    assert [error.split(", ")[0] for error in errors] == [
        f"{FILE_1}: tasks[0].outputs[2]: 'path' is docs/parse-notes.md", f"{FILE_1}: tasks[2]: 'number' is 1"]


@pytest.mark.parametrize(("data", "said"), [
    ("{", "cannot read this file"), ([], "expected an object"), ({"tasks": {}}, "'tasks' must be a list"),
    ({"tasks": ["x"]}, "tasks[0]: expected an object"), ({"tasks": [], "facts": ["x"]}, "facts[0]: expected an object"),
    ({"tasks": [{"number": 1, "outputs": {}}]}, "'outputs' must be a list")])
def test_a_fields_file_of_a_wrong_shape_is_refused(sample, data, said):
    sample.files["S01-01"] = data
    _one(sample.load()[1], FILE_1, said)


def test_an_author_reads_the_own_file_while_another_one_is_missing_or_broken(sample):
    del sample.files["S01-01"]
    _one(sample.load()[1], f"{FILE_1}: this file is missing")
    assert sample.load(sessions=["S01-02"])[1] == []
    sample.files["S01-01"] = "{"
    assert sample.load(sessions=["S01-02"])[1] == []
    _one(sample.load(sessions=["S01-02", "S01-09"])[1], "no session S01-09")


def test_a_fields_file_of_a_session_that_the_spec_lacks_is_refused(sample):
    sample.files["S01-07"] = {"tasks": []}
    _one(sample.load()[1], "QZX-fields-S01-07.json", "no session S01-07")


@pytest.mark.parametrize(("name", "said"), [("row_size", "the shared spec holds too"), ("S01-02.limit", "must be the short id")])
def test_an_id_that_two_readings_fit_is_refused(sample, name, said):
    sample.files["S01-02"]["facts"][0]["id"] = name
    _one([e for e in sample.load()[1] if "facts[0]" in e], f"{FILE_2}: facts[0]: 'id'", said)


def test_the_reasons_that_derive_keeps_are_no_key_of_the_author(sample):
    sample.index["changes"][0]["because"] = {"step": "x"}
    _one(sample.load()[1], f"{FILE_1}: tasks[1].changes[0]: the build computes the key 'because'")


# ---- the fields copy

def test_the_fields_copy_has_sorted_keys_and_line_feeds_and_can_be_read_back(sample, tmp_path):
    merged = sample.merged()
    text = pf.session_copy(merged, merged["sprints"][0]["sessions"][1], root=sample.root)
    data = json.loads(text)
    assert text.endswith("}\n") and "\r" not in text and list(data) == ["plan", "session", "sprint"]
    assert list(data["session"]) == sorted(data["session"])
    for task in data["session"]["tasks"]:
        assert all(out.pop("readers") == [] for out in task["outputs"])
    assert data["session"] == merged["sprints"][0]["sessions"][1]
    assert "sprints" not in data["plan"] and "sessions" not in data["sprint"]
    assert pf.read_copy(tmp_path) is None and pf.read_copy(tmp_path / "absent") is None
    (tmp_path / "QZX-S01-02-Fields.json").write_text(text, encoding="utf-8", newline="\n")
    assert pf.read_copy(tmp_path) == json.loads(text)


def test_the_fields_copy_holds_a_fact_of_another_session_only_when_it_is_cited(sample):
    merged = sample.merged()
    first = merged["sprints"][0]["sessions"][0]

    def facts():
        return [fact["id"] for fact in json.loads(pf.session_copy(merged, first, root=sample.root))["plan"]["facts"]]
    assert facts() == ["row_size"]
    first["tasks"][0]["steps"][1]["text"] = "Keep {fact:S01-02.row_limit_old}."
    assert facts() == ["row_size"]
    first["tasks"][0]["steps"][1]["text"] = "Keep {fact:S01-02.row_limit}."
    assert facts() == ["row_size", "S01-02.row_limit"]


def test_the_fields_copy_holds_the_readers_of_each_output_and_builds_one_index(sample, monkeypatch):
    (sample.root / "tests" / "test_notes.py").write_text("PAGE = 'docs/index-notes.md'\n", encoding="utf-8")
    spec, _errors = sample.derived()
    before, built, real = copy.deepcopy(spec), [], impact_search._Index
    monkeypatch.setattr(impact_search, "_Index", lambda *args: built.append(args) or real(*args))
    session = json.loads(pf.session_copy(spec, spec["sprints"][0]["sessions"][0], root=sample.root))["session"]
    assert spec == before and len(built) == 1
    assert session["tasks"][1]["outputs"][0]["readers"] == [{"path": "tests/test_notes.py", "how": "names", "reason": "PAGE = 'docs/index-notes.md'"}]
    assert [out["readers"] for out in session["tasks"][0]["outputs"]] == [[], []]


def test_the_readers_of_a_moved_file_are_those_of_its_old_path_too(sample):
    (sample.root / "tests" / "test_notes.py").write_text("PAGE = 'docs/index-notes.md'\n", encoding="utf-8")
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][0]
    session["tasks"][1]["outputs"][0].update(path="docs/new-notes.md", action="move", moved_from="docs/index-notes.md")
    out = json.loads(pf.session_copy(spec, session, root=sample.root))["session"]["tasks"][1]["outputs"][0]
    assert [row["path"] for row in out["readers"]] == ["tests/test_notes.py"]


def test_the_copy_of_a_session_of_version_1_has_no_readers(tmp_path):
    spec = make_spec()
    session = spec["sprints"][0]["sessions"][0]
    assert json.loads(pf.session_copy(spec, session, root=tmp_path))["session"] == session


# ---- what the public functions do beside the rules

def test_repository_of_takes_a_path_that_does_not_exist_yet(vendored, tmp_path):
    root = vendored.root
    assert pf.repository_of(root / "vendor/press/new/x.md") == root / "vendor" / "press"
    assert pf.repository_of(root / "vendor/presses/x.md") == root
    assert pf.repository_of(str(root)) == root
    (tmp_path / "loose").mkdir()
    assert pf.repository_of(tmp_path / "loose" / "x.md") in (None, *tmp_path.parents)


@pytest.mark.parametrize(("text", "task", "path", "symbol"), [
    ("src/a.py load", None, "src/a.py", "load"), ("src/a.py::load", None, "src/a.py", "load"), ("src/a.py#load", None, "src/a.py", "load"), ("src/a.py: load", None, "src/a.py", "load"),
    ("a.py: load rows", None, "a.py", "load rows"), ("src/a.py", None, "src/a.py", ""), ("src/a.py:", None, "src/a.py", ""), ("src/a.py::A::load", None, "src/a.py", "A::load"),
    ("docs/a.md ## Rows", None, "docs/a.md", "## Rows"), ("docs/a.md##Rows", None, "docs/a.md", "Rows"), ("`src/a.py` `load`", None, "src/a.py", "`load`"),
    ("C:/x/a.py load", None, "C:/x/a.py", "load"), ("C:/x/a.py: load", None, "C:/x/a.py", "load"), ("C:\\x\\a.py::load", None, "C:\\x\\a.py", "load"),
    ("Makefile check", None, "Makefile", "check"), ("index_rows", None, "index_rows", ""),
    ("QZX-S01-01-02", "QZX-S01-01-02", "", ""), ("QZX-S01-01-02 wires it", "QZX-S01-01-02", "", "wires it"), ("QZX-S01-01-02, which wires it", "QZX-S01-01-02", "", "which wires it"),
    ("QZX-S01-01-02 src/a.py load", "QZX-S01-01-02", "src/a.py", "load"), ("QZX-S01-01-02: a.py::load", "QZX-S01-01-02", "a.py", "load"),
    ("QZX-META-S01-01-02 Makefile check", "QZX-META-S01-01-02", "Makefile", "check"), ("none.py load", None, "none.py", "load")])
def test_an_entry_of_a_caller_is_taken_apart(text, task, path, symbol):
    assert pf.caller_of(text) == (task, path, symbol)


@pytest.mark.parametrize(("text", "task", "path", "symbol"), [
    ("`QZX-S01-01-02`", "QZX-S01-01-02", "", ""), ("'QZX-S01-01-02'", "QZX-S01-01-02", "", ""), ("(QZX-S01-01-02)", "QZX-S01-01-02", "", ""), ("`QZX-S01-01-02` wires it", "QZX-S01-01-02", "", "wires it"),
    ("`QZX-S01-01-02`: `src/a.py` load", "QZX-S01-01-02", "src/a.py", "load"), ("`QZX-S01-01-02 src/a.py load`", "QZX-S01-01-02", "src/a.py", "load"),
    ("QZX-S01-01-02 (src/a.py load)", "QZX-S01-01-02", "src/a.py", "load"), ("QZX-S01-01-02 (src/a.py)", "QZX-S01-01-02", "src/a.py", ""), ("QZX-S01-01-02 (`src/a.py` `load`)", "QZX-S01-01-02", "src/a.py", "`load`"),
    ("(src/a.py::load(rows))", None, "src/a.py", "load(rows)"), ("(src/a.py) load", None, "src/a.py", "load"), ("`src/a.py load`", None, "src/a.py", "load"), ("src/a.py load(rows)", None, "src/a.py", "load(rows)"),
    ("`C:/x/a.py` load", None, "C:/x/a.py", "load"), ("QZX-S01-01-02 (C:/x/a.py: load)", "QZX-S01-01-02", "C:/x/a.py", "load"),
    ("src/(app)/a.py load", None, "src/(app)/a.py", "load"), ("(app)/a.py load", None, "(app)/a.py", "load"), ("`QZX-S01-01-02.md` Rows", None, "QZX-S01-01-02.md", "Rows")])
def test_the_marks_around_a_task_and_a_path_do_not_count(text, task, path, symbol):
    assert pf.caller_of(text) == (task, path, symbol)


def test_a_caller_with_a_known_path_keeps_the_blank_and_the_sign_in_it():
    known = {"docs/a b.md", "docs/c#.md"}.__contains__
    assert pf.caller_of("docs/a b.md Rows", known) == (None, "docs/a b.md", "Rows")
    assert pf.caller_of("QZX-S01-01-02 docs/a b.md: Rows", known) == ("QZX-S01-01-02", "docs/a b.md", "Rows")
    assert pf.caller_of("docs/c#.md#Rows", known) == (None, "docs/c#.md", "Rows")
    assert [pf.caller_of(text) for text in ("none, the tests call it", "none", "None: later")] == [None] * 3


def test_a_broken_spec_gives_no_traceback(sample):
    for broken in (None, [], {}, {"spec_version": 2}, {"spec_version": 2, "sprints": [3, {"sessions": [{"tasks": [{"outputs": 1}]}]}], "items": [7]}):
        pf.load(broken, sample.bodies)
        assert pf.resolve(broken, None, None) == []
        assert pf.derive(broken, sample.root) == []
        pf.to_core(broken)


def _fields_of(value, at=()):
    """The place of each value below an object."""
    for key, below in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield (*at, key)
        yield from _fields_of(below, (*at, key))


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None], ids=["number", "text", "list", "object", "null"])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(sample, monkeypatch, wrong):
    sample.spec["items"].append({"id": "X9", "kind": "requirement", "statement": "The rows go on.", "tasks": ["QZX-S01-01-01"], "owed_to": "S01"})
    sample.task["changes"][0]["wired_at"] = ["QZX-S01-01-02", "index.py::index_rows"]
    spec, git = sample.merged(), functools.lru_cache(maxsize=None)(lambda folder, args, text, run=pf._git: run(folder, *args, text=text))
    for module in (pf, plan_derive_rules, plan_resolve_rules):  # the disk stays as it is, so git answers each question once
        monkeypatch.setattr(module, "_git", lambda folder, *args, text="": git(str(folder), args, text))
    places = {tuple("" if isinstance(key, int) else key for key in at): at for at in _fields_of(spec)}
    assert len(places) > 90
    broken = []
    for at in places.values():
        one = copy.deepcopy(spec)
        above = functools.reduce(lambda value, key: value[key], at[:-1], one)
        above[at[-1]] = wrong
        for run in (lambda one=one: pf.derive(one, sample.root, config=sample.config), lambda one=one: pf.resolve(one, sample.config, sample.root),
                    lambda one=one: sp.lint_spec(one, TEMPLATES, sample.root, config=sample.config)):
            try:
                run()
            except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
                broken.append((at, repr(exc)))
    assert broken == []


def test_a_second_derive_changes_nothing_and_finds_nothing(sample):
    sample.task["takes"] = [{"kind": "scratch", "name": "work/rows"}]
    sample.task["steps"][1]["runs"] = [{"command": "rm -rf work/rows"}]
    sample.task["changes"][0]["step"] = "2 because the checks make it"
    sample.task["steps"][0]["reads"].append(_read("src/orchard/parse.py"))
    spec, errors = sample.derived()
    before, notes = copy.deepcopy(spec), []
    assert errors == []
    assert pf.derive(spec, sample.root, None, notes=notes, config=sample.config) == []
    assert spec == before


def test_a_version_1_spec_is_not_derived(tmp_path):
    spec = make_spec()
    assert pf.derive(spec, tmp_path) == [] and spec == make_spec()


# ---- `to_core`

def test_the_renderer_gets_the_shape_that_it_knows(sample):
    sample.index["steps"][0]["reads"].append(_read("docs/index-notes.md", use="search"))
    spec, _errors = sample.derived()
    before = copy.deepcopy(spec)
    core = pf.to_core(spec, sample.root)
    assert spec == before
    assert sp.lint_spec(core, sp.DEFAULT_TEMPLATES, sample.root) == []
    first, index, report = sp._plan_tasks(core)
    assert first["outputs"] == ["src/orchard/parse.py", "docs/parse-notes.md"]
    assert index["depends_on"] == [1] and report["depends_on"] == []
    assert [(row.get("kind"), row["path"], row.get("span"), row["purpose"]) for row in index["required_context"]] == [
        ("span", "docs/index-notes.md", "## Keys", "The place of the new part"), (None, "docs/index-notes.md", None, "The rows")]
    assert index["required_context"][1]["tokens_k"] == round((sample.root / "docs/index-notes.md").stat().st_size / 2600, 1)
    assert core["decisions"] == [{"id": "D1", "decision": "The ledger stays flat.", "rationale": "One writer"}]
    files, _rec = sp.render_all(core, sp.DEFAULT_TEMPLATES)
    assert any("ReportRows" in name for name in files)


def test_an_edge_to_another_session_or_sprint_keeps_its_full_id(sample):
    task = sample.spec["sprints"][0]["sessions"][1]["tasks"][0]
    task["depends_on"] = [{"task": "QZX-S01-01-02", "why": "The notes"}, {"task": "S01-01", "why": "The parser"}]
    core = pf.to_core(sample.merged(), sample.root)
    assert core["sprints"][0]["sessions"][1]["tasks"][0]["depends_on"] == ["cross-session: QZX-S01-01-02", "cross-session: QZX-S01-01"]
    assert core["sprints"][0]["sessions"][1]["prerequisite"] == "QZX-S01-01"


def test_a_plan_of_version_1_with_a_session_of_version_2_becomes_version_1(sample):
    late = {**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2}
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    sample.files["S01-03"]["items"][0].update(kind="decision", reason="One reader", reason_from="own judgment", tasks=["QZX-S01-03-01"])
    _write(sample.root, "docs/parse-notes.md", "src/orchard/ledger.py")
    (sample.root / "docs" / "parse-notes.md").write_text("## Row Format\n", encoding="utf-8")
    spec, errors = sample.derived()
    assert errors == []
    core = pf.to_core(spec, sample.root)
    assert sp.lint_spec(core, sp.DEFAULT_TEMPLATES, sample.root) == []
    assert core["sprints"][0]["sessions"][:2] == make_spec()["sprints"][0]["sessions"]
    assert core["decisions"] == make_spec()["decisions"] and "facts" not in core
    assert sp.lint_spec(spec, sp.DEFAULT_TEMPLATES, sample.root, config=sample.config) == []


def test_a_version_1_spec_keeps_its_shape(tmp_path):
    assert pf.to_core(make_spec(), tmp_path) == make_spec()


# ---- citations

@pytest.fixture
def cited(sample):
    """(the spec behind `derive`, its first task), with a fact or a claim for each state of a value."""
    sample.spec["facts"] += [
        {"id": "guide", "kind": "name", "value": "docs/orchard-guide.md", "from": "assumption"},
        {"id": "limit", "kind": "value", "value": 40, "from": "assumption"}, {"id": "zero", "kind": "value", "value": 0, "from": "assumption"},
        {"id": "rows", "kind": "set", "value": ["pear", "plum"], "from": "assumption"},
        {"id": "form", "kind": "pattern", "value": "x{2} {fact:limit}", "from": "assumption", "matches": "xx", "matches_not": "x"},
        {"id": "tool", "kind": "text", "value": "sort {fact:guide}", "from": "assumption"},
        {"id": "marks", "kind": "words", "from": "assumption", "outcomes": [{"value": "PASS: exit 0", "then": "go"}, {"value": "FAIL", "then": "stop"}]},
        {"id": "moving", "kind": "measured", "value": 7, "command": "ls", "counted": "x", "on_drift": "halt"},
        {"id": "made", "kind": "handoff", "made_by": "QZX-S01-01-01 step 2", "command": "ls", "counted": "text: x"},
        {"id": "late", "kind": "handoff", "made_by": "QZX-S01-01-01", "command": "ls", "counted": "text: x"},
        {"id": "known", "kind": "name", "value": "parse_rows", "from": "assumption", "made_by": "QZX-S01-01-01 step 1"}]
    sample.task["claims"] = [
        dict(sample.task["claims"][0], value=3), dict(sample.task["claims"][0]),
        {"kind": "behavior", "statement": "The host waits.", "unverified": "no host here"},
        {"kind": "quote", "statement": "Keys are sorted.", "source": {"path": "docs/index-notes.md"}}]
    spec, errors = sample.derived()
    assert errors == []
    return spec, sp._plan_tasks(spec)[0]


@pytest.mark.parametrize(("name", "text"), [
    ("fact:guide", "docs/orchard-guide.md"), ("fact:limit", "40"), ("fact:zero", "0"), ("fact:rows", "pear, plum"), ("fact:form", "x{2} {fact:limit}"),
    ("fact:tool", "sort docs/orchard-guide.md"), ("fact:marks", "PASS, FAIL"), ("fact:known", "parse_rows"),
    ("fact:moving", "{census:moving}"), ("fact:row_size", "{census:row_size}"),
    ("fact:made", "the value made of step 2"), ("fact:late", "the value late of this task"),
    ("claim:K1", "3"), ("claim:K2", "{census:K2}"), ("claim:K3", "UNVERIFIED (no host here)"), ("claim:K4", "Keys are sorted.")])
def test_the_state_of_a_value_chooses_the_text_in_its_place(cited, name, text):
    spec, task = cited
    assert pf.substitute(f"Keep {{{name}}}.", spec, task) == (f"Keep {text}.", [])


def test_the_pattern_of_the_private_ids_stands_in_its_place_behind_derive_only(sample, cited):
    spec, task = cited
    assert pf.substitute("{fact:own_ids}", spec, task) == (next(fact["value"] for fact in spec["facts"] if fact["id"] == "own_ids"), [])
    assert pf.substitute("{fact:own_ids}", sample.merged()) == ("{fact:own_ids}", [])


def test_a_value_that_another_task_makes_is_read_at_the_census(cited):
    spec, _task = cited
    assert pf.substitute("{fact:made}", spec, sp._plan_tasks(spec)[1]) == ("{census:made}", [])
    assert pf.substitute("{fact:made}", spec) == ("{census:made}", [])


def test_a_command_gets_the_members_of_a_list_as_words(cited):
    assert pf.substitute("ls {fact:rows}", *cited, command=True) == ("ls pear plum", [])


def test_a_command_that_cites_a_missing_fact_is_refused_with_the_allowed_names(cited):
    text, errors = pf.substitute("grep -c x {fact:guard_file}", *cited, command=True)
    assert text == "grep -c x {fact:guard_file}"
    _one(errors, "{fact:guard_file} names nothing", "{base}", "{plugin_root}", "{census:<name>}", "{run:<name>}", "{fact:guide}", "{claim:K4}")


@pytest.mark.parametrize("text", ["{claim:K9}", "{fact:}", "{fact: guide}", "{claim:guide}", "{fact:Guide}"])
def test_a_citation_that_names_nothing_is_refused_in_a_text_too(cited, text):
    _one(pf.substitute(f"Read {text}.", *cited)[1], f"{text} names nothing")


@pytest.mark.parametrize(("text", "ok"), [
    ("git diff {base} -- {plugin_root}/x {census:rows} {run:next_task}", True), ("ls {guard_file}", False), ("ls {bases}", False), ("ls {census:}", False),
    ("echo ${HOME} ${A:-${B}}", True), ("find . -exec rm {} ;", True), ("ls {a,b} {1..3}", True), ("grep -E 'x{2}' a", True),
    ("awk '{print $1}' a", True), ("curl -w '%{http_code}' x", False)])
def test_only_a_known_name_stands_in_the_braces_of_a_command(cited, text, ok):
    written, errors = pf.substitute(text, *cited, command=True)
    assert written == text and len(errors) == (not ok)
    assert pf.substitute(text, *cited) == (text, [])


@pytest.mark.parametrize(("text", "written"), [
    ("curl -w '%{{http_code}}' x", "curl -w '%{http_code}' x"), ("echo '{{fact:guide}}'", "echo '{fact:guide}'"),
    ("awk '{{print {fact:limit} }}' a", "awk '{print 40 }' a"), ("jq '{{a: {{b: {fact:limit}}}}}'", "jq '{a: {b: 40}}'"), ("echo ${A:-${B}}", "echo ${A:-${B}}")])
def test_doubled_braces_stand_for_literal_ones(cited, text, written):
    assert pf.substitute(text, *cited, command=True) == (written, [])


def test_a_new_value_reaches_each_text_that_cites_it(sample):
    sample.spec["facts"].append({"id": "guide", "kind": "name", "value": "docs/orchard-guide.md", "from": "assumption"})
    sample.task["steps"][0]["text"] = sample.index["steps"][0]["text"] = "Read {fact:guide}."
    for value in ("docs/orchard-guide.md", "docs/index-notes.md"):
        sample.spec["facts"][-1]["value"] = value
        spec, _errors = sample.derived()
        assert [pf.substitute(task["steps"][0]["text"], spec, task)[0] for task in sp._plan_tasks(spec)[:2]] == [f"Read {value}."] * 2


# ---- the size of a file behind a task, and its limit

NOTES = "docs/index-notes.md"


def _sized(sample, size=10_000, line=50, **out):
    """The sample whose second task edits a file of `size` bytes, behind `derive`: (spec, its output, errors)."""
    (sample.root / NOTES).write_bytes((b"x" * (line - 1) + b"\n") * (size // line))
    own = sample.index["outputs"][0]
    own.update(out)
    for key in [key for key, value in own.items() if value is None]:
        del own[key]
    spec, errors = sample.derived()
    return spec, sp._plan_tasks(spec)[1]["outputs"][0], errors


def _limit(sample, spec, out):
    return pf.ceiling(spec, out, sample.root, sample.config)


def test_the_size_after_a_task_holds_the_growth_of_each_writer_up_to_it(sample):
    later = sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"]
    later.append({"path": NOTES, "action": "edit"})
    sample.report["outputs"].append({"path": NOTES, "adds_bytes": 700})
    spec, _out, _errors = _sized(sample)
    first, second, third = sp._plan_tasks(spec)
    assert [pf.size_after(spec, NOTES, task, sample.root, sample.config) for task in (first, second, third)] == [10_000, 10_400, 11_100]
    assert pf.size_after(spec, NOTES, "QZX-S01-02-01", sample.root, sample.config) == 11_100
    assert pf.size_after(spec, NOTES, {}, sample.root) is None
    assert pf.size_after(spec, "docs/none.md", third, sample.root) == 0


def test_a_completed_writer_adds_nothing(sample):
    folder = sample.config["_plans_dir"] / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-01-ReadPath"
    folder.mkdir(parents=True)
    (folder / "QZX-S01-01-Recovery.md").write_text("## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n"
                                                   "| 1 | ParseRows | Sonnet | PENDING | - |\n| 2 | IndexRows | Opus | COMPLETE | - |\n", encoding="utf-8")
    spec, _out, _errors = _sized(sample)
    assert pf.size_after(spec, NOTES, sp._plan_tasks(spec)[1], sample.root, sample.config) == 10_000


@pytest.mark.parametrize(("out", "limit"), [
    ({"cap": "12000 bytes"}, (12_000, "bytes")), ({"cap": "300 lines"}, (300, "lines")), ({}, (22_000, "tokens")), ({"adds_bytes": 40_000}, (22_000, "tokens"))])
def test_a_cap_wins_and_a_small_file_has_the_limit_of_one_read(sample, out, limit):
    spec, own, errors = _sized(sample, **out)
    assert errors == [] and _limit(sample, spec, own) == limit


def test_a_file_that_was_too_long_before_the_work_gets_its_growth_and_a_quarter(sample):
    spec, own, _errors = _sized(sample, size=200_000)
    assert _limit(sample, spec, own) == (200_500, "bytes")
    spec, own, _errors = _sized(sample, size=200_000, adds_bytes=-400)
    assert _limit(sample, spec, own) == (199_700, "bytes")
    own["split"] = ["docs/index-rows.md"]
    assert _limit(sample, spec, own) == (22_000, "tokens")


def test_an_output_without_a_read_has_no_limit(sample):
    spec, own, _errors = _sized(sample)
    assert _limit(sample, spec, {**own}) is None  # no output of the plan
    own["path"] = "docs/rows.png"
    assert _limit(sample, spec, own) is None


@pytest.mark.parametrize(("wide", "after"), [(500, 400), (41, 400), (30, 500)])
def test_a_file_that_loses_more_than_it_holds_is_empty(sample, wide, after):
    (sample.root / "docs" / "wide.md").write_bytes((b"y" * (wide - 1) + b"\n") * 3)
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": NOTES, "action": "edit"})
    sample.report["outputs"].append({"path": NOTES, "adds_bytes": 400, "size_from": "{fact:row_size}", "cap": "500 bytes"})
    spec, _out, errors = _sized(sample, size=400, line=4, adds_bytes="-10 lines like docs/wide.md", size_from=None)
    assert errors == [] and pf.size_after(spec, NOTES, "QZX-S01-02-01", sample.root, sample.config) == after


@pytest.mark.parametrize(("close", "whole"), [("```\n", True), ("", False)])
def test_a_comment_in_a_code_block_does_not_end_the_section_that_a_step_reads(sample, close, whole):
    front = "## Setup\n\n```bash\n"
    section = f"{front}# install\n{close}" + "One line of text.\n" * 100
    (sample.root / "docs" / "big.md").write_bytes(f"# Big\n\n{section}## Next\n\nMore\n".encode())
    sample.index["steps"][0]["reads"] = [_read("docs/big.md", part="## Setup")]
    _spec, out, _errors = _sized(sample, adds_bytes="1 x reads", size_from=None)
    assert out["adds_bytes"] == len(section if whole else front)


def test_the_files_with_one_ending_are_measured_once_in_a_walk(sample, monkeypatch):
    listed, measured = [], []
    files, size = pf._files, pf._disk_size
    monkeypatch.setattr(pf, "_files", lambda *given: listed.append(given) or files(*given))
    monkeypatch.setattr(pf, "_disk_size", lambda path: measured.append(path) or size(path))
    guide, other = sample.root / "docs" / "orchard-guide.md", sample.root / "tests" / "test_parse.py"
    guide.write_bytes(b"y" * 19 + b"\n")
    del sample.report["outputs"][0]["adds_bytes"]
    sample.report["outputs"][0]["adds_bytes"] = "20 lines"
    (sample.root / NOTES).write_bytes(b"y" * 19 + b"\n")
    first, _index, report = sample.tasks()
    assert [out["size_from"].partition(", such")[0] for out in (first["outputs"][1], report["outputs"][0])] == [
        "30 lines x 20 bytes, the mean line of the 2 files with the ending .md", "20 lines x 20 bytes, the mean line of the 2 files with the ending .md"]
    assert (len(listed), measured.count(guide), measured.count(other)) == (1, 1, 1)
    # The next call reads the files again.
    guide.write_bytes(b"y" * 39 + b"\n")
    assert sample.tasks()[0]["outputs"][1]["size_from"].startswith("30 lines x 30 bytes")


def test_the_mean_line_of_the_other_files_leaves_out_the_file_itself(sample):
    (sample.root / "docs" / "orchard-guide.md").write_bytes(b"y" * 19 + b"\n")
    (sample.root / NOTES).write_bytes(b"y" * 39 + b"\n")
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": NOTES, "action": "create"})
    sample.report["outputs"].append({"path": NOTES, "adds_bytes": "2 lines"})
    first, _index, report = sample.derived()[0]["sprints"][0]["sessions"][0]["tasks"] + sample.derived()[0]["sprints"][0]["sessions"][1]["tasks"]
    assert first["outputs"][1]["size_from"].startswith("30 lines x 30 bytes, the mean line of the 2 files")
    assert report["outputs"][1]["size_from"].startswith("2 lines x 20 bytes, the mean line of the 1 files")


@pytest.mark.parametrize("apart", [False, True])
@pytest.mark.parametrize("home", [False, True])
def test_the_files_of_a_repository_outside_the_project_are_found(sample, monkeypatch, apart, home):
    press = _press(sample, monkeypatch, apart)
    config = {"repos": [{"path": "~/press" if home else press.as_posix()}]}
    sample.task["steps"][0]["reads"].append(_read("press-notes.md"))
    path = sample.tasks(config=config)[0]["steps"][0]["reads"][1]["path"]
    assert path == (f"{press.as_posix()}/docs/press-notes.md" if apart else "../press/docs/press-notes.md")
