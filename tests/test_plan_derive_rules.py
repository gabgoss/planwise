"""Tests for scripts/plan_derive_rules.py: each value that the build computes, and the typed one that it tests."""

import copy
import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_derive_rules
import plan_fields as pf
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import (
    AT,
    _commit,
    _git,
    _lints,
    _one,
    _press,
    _read,
    _recovery,
    _write,
)

# pytest finds a fixture by its name in the module of the test.
sample, vendored = base.sample, base.vendored


# ---- `derive`: the order, short names, numbers, references and the scope of a deliverable

def test_each_later_step_has_a_place_in_the_order():
    names = [name for name, _rule in plan_derive_rules.DERIVE]
    assert len(names) == len(set(names))
    order = ["repeated text", "short names", "design cases", "dependency tasks", "generated files", "numbers", "references", "check kinds", "producers", "samples", "growth"]
    assert [name for name in names if name in order] == order
    assert [name for name, rule in plan_derive_rules.DERIVE if rule] == ["repeated text", "copied statements", "deliverable scope", "resolved items", "short names", "design cases", "dependency tasks", "split documents", "generated files", "numbers", "references", "kept members", "check kinds",
                                                                                "shared things", "drift words", "git bases", "producers", "samples", "growth", "own ids"]


def test_a_file_name_alone_becomes_the_path_of_the_one_file_with_this_name(sample):
    sample.task["steps"][0]["reads"][0]["path"] = "orchard-guide.md"
    sample.index["criteria"][0]["checks"][0]["reads"] = ["index-notes.md"]
    sample.task["changes"][0]["wired_at"] = ["index.py index_rows", "QZX-S01-02-01: report.md rows", "none, the tests call it"]
    first, index, _report = sample.tasks()
    assert first["steps"][0]["reads"][0]["path"] == "docs/orchard-guide.md"
    assert first["changes"][0]["home"] == ["src/orchard/parse.py"]
    assert first["changes"][0]["wired_at"] == ["src/orchard/index.py index_rows", "QZX-S01-02-01: Outputs/report.md rows", "none, the tests call it"]
    assert index["criteria"][0]["checks"][0]["reads"] == ["docs/index-notes.md"]


@pytest.mark.parametrize(("entry", "full"), [
    ("index.py::index_rows", "src/orchard/index.py::index_rows"), ("index.py#index_rows", "src/orchard/index.py#index_rows"), ("index.py: index_rows", "src/orchard/index.py: index_rows"),
    ("QZX-S01-02-01: report.md::Rows", "QZX-S01-02-01: Outputs/report.md::Rows"), ("a b.md Notes", "docs/a b.md Notes"),
    ("QZX-S01-01-02", "QZX-S01-01-02"), ("QZX-S01-01-02 wires it", "QZX-S01-01-02 wires it")])
def test_each_form_of_a_caller_gets_its_full_path(sample, entry, full):
    _write(sample.root, "docs/a b.md")
    (sample.root / "docs" / "a b.md").write_text("# Notes\n\nCall parse_rows.\n", encoding="utf-8")
    sample.task["changes"][0]["wired_at"] = [entry]
    assert sample.tasks()[0]["changes"][0]["wired_at"] == [full]
    assert sample.errors() == []


def test_a_file_name_that_a_fact_holds_is_expanded_too(sample):
    sample.spec["facts"].append({"id": "guide", "kind": "name", "value": "orchard-guide.md", "from": "assumption"})
    sample.task["steps"][0]["reads"][0]["path"] = "{fact:guide}"
    assert sample.tasks()[0]["steps"][0]["reads"][0]["path"] == "docs/orchard-guide.md"


@pytest.mark.parametrize(("files", "name", "said"), [
    ((), "register.md", "names register.md, and no output of the task and no file of the repository has this name"),
    (("register.md", "docs/register.md"), "register.md", "which 2 files hold: docs/register.md, register.md"),
    (("docs/a/register.md", "docs/b/register.md"), "register.md", "which 2 files hold"),
    (("docs/parse-notes.md", "src/parse-notes.md"), "parse-notes.md", "docs/parse-notes.md, src/parse-notes.md"),
], ids=["none", "one_at_the_root", "two_folders", "an_output_and_a_file"])
def test_a_file_name_without_exactly_one_file_is_refused(sample, files, name, said):
    _write(sample.root, *files)
    sample.task["steps"][0]["reads"].append(_read(name))
    errors = sample.derived()[1]
    _one(errors, f"{AT}.steps[0].reads[1]: 'path'", said, "Type the full path, or `./` in front of a file at the root")


def _of_three(sample, *files, **output):
    """The third task reads `parse-notes.md`, which the first task creates, and the second task has one more output."""
    _write(sample.root, *files)
    if output:
        sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append(output)
        sample.index["outputs"].append({"path": output["path"]})
    sample.report["steps"][0]["reads"][0]["path"] = "parse-notes.md"
    spec, errors = sample.derived()
    return spec["sprints"][0]["sessions"][1]["tasks"][0]["steps"][0]["reads"][0]["path"], errors


def test_a_file_name_alone_finds_the_output_of_an_earlier_task(sample):
    assert _of_three(sample) == ("docs/parse-notes.md", [])
    assert sample.errors() == []


def test_a_file_name_alone_names_the_new_place_of_a_moved_file(sample):
    path, errors = _of_three(sample, path="docs/old/parse-notes.md", action="move", moved_from="docs/parse-notes.md")
    assert (path, errors) == ("docs/old/parse-notes.md", [])


@pytest.mark.parametrize(("files", "output"), [
    (("src/parse-notes.md",), {}), ((), {"path": "src/parse-notes.md", "action": "create"})], ids=["on_the_disk", "of_two_tasks"])
def test_a_file_name_of_an_earlier_output_and_another_file_is_refused(sample, files, output):
    _one(_of_three(sample, *files, **output)[1], "names parse-notes.md, which 2 files hold: docs/parse-notes.md, src/parse-notes.md")


def _reports(sample, *files):
    """The first task creates `Outputs/report.md` too, and the task of the second session names its own one by the file name alone."""
    _write(sample.root, *files)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "Outputs/report.md", "action": "create"})
    sample.task["outputs"].append({"path": "Outputs/report.md"})
    sample.report["changes"] = [{"kind": "add", "new": "rows", "home": ["report.md"], "step": 1}]
    sample.report["criteria"][0]["checks"].append({"method": "Read it", "reads": ["report.md"]})
    spec, errors = sample.derived()
    task = spec["sprints"][0]["sessions"][1]["tasks"][0]
    return task["changes"][0]["home"], task["criteria"][0]["checks"][-1]["reads"], [error for error in errors if "names report.md" in error]


def test_a_file_name_alone_names_the_output_of_the_own_session_first(sample):
    assert _reports(sample) == (["Outputs/report.md"], ["Outputs/report.md"], [])


def test_a_caller_in_another_session_is_not_taken_for_the_own_output(sample):
    _reports(sample)
    sample.report["changes"][0]["wired_at"] = ["QZX-S01-01-01: report.md rows"]
    _one([error for error in sample.derived()[1] if "names report.md" in error], "'wired_at' names report.md, which 2 files hold")


def test_the_home_of_a_change_is_the_own_output_and_a_read_with_another_file_is_refused(sample):
    home, _reads, errors = _reports(sample, "docs/report.md")
    assert home == ["Outputs/report.md"]
    _one(errors, "'reads' names report.md, which 2 files hold: Outputs/report.md, docs/report.md")


def test_two_outputs_of_other_sessions_with_one_name_are_refused(sample):
    _reports(sample)
    session = sample.spec["sprints"][0]["sessions"][1]
    session["tasks"][0]["outputs"][0]["path"] = "Outputs/rows.md"
    sample.report["outputs"][0]["path"] = "Outputs/rows.md"
    sample.report["changes"] = []
    _write(sample.root, "docs/report.md")
    _one([error for error in sample.derived()[1] if "names report.md" in error], "which 2 files hold")


@pytest.mark.parametrize(("again", "ok"), [((), True), (("docs/old/words.md",), False)])
def test_a_file_below_a_folder_that_an_earlier_task_deletes_is_gone(sample, again, ok):
    _write(sample.root, "docs/old/words.md", "docs/words.md")
    first, second = sample.spec["sprints"][0]["sessions"][0]["tasks"]
    first["outputs"].append({"path": "docs/old/", "action": "delete"})
    sample.task["outputs"].append({"path": "docs/old/"})
    for path in again:
        second["outputs"].append({"path": path, "action": "create"})
        sample.index["outputs"].append({"path": path})
    sample.report["steps"][0]["reads"][0]["path"] = "words.md"
    spec, errors = sample.derived()
    if ok:
        assert spec["sprints"][0]["sessions"][1]["tasks"][0]["steps"][0]["reads"][0]["path"] == "docs/words.md" and "names words.md" not in str(errors)
    else:
        assert "which 2 files hold: docs/old/words.md, docs/words.md" in str(errors)


def test_a_file_name_alone_does_not_find_the_output_of_a_later_task(sample):
    sample.task["steps"][0]["reads"].append(_read("report.md"))
    _one(sample.derived()[1], "names report.md, and no output of the task")


@pytest.mark.parametrize(("path", "files"), [
    ("./register.md", ("register.md", "docs/register.md")), ("register.md", ("register.md",)), ("docs/register.md", ("docs/register.md",)),
    ("register.md", ("register.md", "docs/old-register.md")), ("docs", ()), ("{plugin_root}", ())])
def test_a_path_that_names_one_file_or_a_folder_stays_as_it_is(sample, path, files):
    _write(sample.root, *files)
    sample.task["steps"][0]["reads"].append(_read(path))
    assert sample.tasks()[0]["steps"][0]["reads"][1]["path"] == path


def test_a_file_of_a_configured_repository_counts_as_a_second_match(vendored):
    _write(vendored.root, "vendor/press/docs/orchard-guide.md")
    (vendored.root / ".gitignore").write_text("vendor/\n", encoding="utf-8")
    vendored.task["steps"][0]["reads"][0]["path"] = "orchard-guide.md"
    _one(vendored.derived(config={"repos": [{"path": "vendor/press"}]})[1], "docs/orchard-guide.md, vendor/press/docs/orchard-guide.md")


def test_a_part_of_a_path_is_no_short_name(sample):
    sample.task["changes"][0]["home"] = ["orchard/parse.py"]
    _one(sample.errors(), "'home' names orchard/parse.py", "src/orchard/parse.py, which QZX-S01-01-01 writes")


def _ids_of(task):
    criteria = task["criteria"]
    return [row["id"] for row in criteria], [check["id"] for row in criteria for check in row["checks"]], [row["id"] for row in task.get("claims", [])]


def test_each_entry_without_a_number_gets_the_next_free_one(sample):
    first, index, _report = sample.tasks()
    assert [step["number"] for step in first["steps"]] == [1, 2]
    assert _ids_of(first) == (["C1", "C2"], ["C1.1", "C2.1"], ["K1"])
    assert _ids_of(index) == (["C1"], ["C1.1"], [])
    more = sample.index["criteria"]
    more[0]["id"] = "C2"
    more[:0] = [copy.deepcopy(more[0]) for _ in range(2)]
    del more[0]["id"], more[1]["id"]
    more[1]["checks"] = [dict(more[1]["checks"][0]), dict(more[1]["checks"][0], id="C3.1")]
    assert _ids_of(sample.tasks()[1])[:2] == (["C1", "C3", "C2"], ["C1.1", "C3.2", "C3.1", "C2.1"])


def test_a_claim_takes_no_number_that_an_item_holds(sample):
    sample.spec["items"][0]["id"] = "K1"
    assert _ids_of(sample.tasks()[0])[2] == ["K2"]


def test_an_entry_of_the_last_fields_copy_keeps_its_number(sample):
    more = sample.index["criteria"]
    more.append({"text": "The notes name the file.", "checks": [{"command": "grep -c file docs/index-notes.md", "expect": ["= 1"], "fails_on": "today"},
                                                               {"method": "Read it", "reads": ["none"], "expect": ['seen "it"'], "fails_on": "today"}]})
    sample.index["claims"] = [dict(sample.task["claims"][0]), dict(sample.task["claims"][0], statement="Two modules read it.")]
    spec, _errors = sample.derived()
    last = json.loads(pf.session_copy(spec, spec["sprints"][0]["sessions"][0], root=sample.root))
    more.insert(0, dict(copy.deepcopy(more[1]), text="A new criterion."))
    more[2]["checks"].reverse()
    sample.index["claims"].insert(0, dict(sample.task["claims"][0], statement="A new claim."))
    index = sample.tasks(last=[None, last])[1]
    assert _ids_of(index) == (["C3", "C1", "C2"], ["C3.1", "C3.2", "C1.1", "C2.2", "C2.1"], ["K3", "K1", "K2"])
    del more[0]
    more[0]["text"] = "The notes state the order of the keys."
    assert _ids_of(sample.tasks(last=[last])[1])[0] == ["C1", "C2"]


def test_an_entry_that_a_field_names_still_owes_its_typed_number(sample):
    del sample.task["criteria"][0]["id"], sample.task["criteria"][1]["checks"][0]["id"]
    sample.task["claims"].append(dict(sample.task["claims"][0], statement="Keep {claim:K1}."))
    first = sample.tasks()[0]
    assert "id" not in first["criteria"][0] and "id" not in first["criteria"][1]["checks"][0] and "id" not in first["claims"][0]
    assert first["claims"][1]["id"] == "K2"


def test_a_reference_with_one_possible_target_is_written(sample):
    sample.index["steps"].append({"text": "Read the guide.", "reads": [_read("docs/orchard-guide.md")]})
    sample.index["takes"] = [{"kind": "scratch", "name": "work/rows/"}]
    sample.index["steps"][1]["runs"] = [{"command": "rm -rf ./work/rows"}]
    index = sample.tasks()[1]
    assert (index["changes"][0]["home"], index["changes"][0]["step"], index["changes"][0]["criterion"]) == (["docs/index-notes.md"], 1, "C1")
    assert index["outputs"][0]["holds"][0]["criterion"] == "C1"
    assert index["takes"][0]["freed_in"] == 2


@pytest.mark.parametrize(("path", "step"), [("src/orchard/parse.py", 2), ("src/orchard/index.py", None)])
def test_a_change_finds_its_output_behind_a_cited_folder(sample, path, step):
    sample.spec["facts"].append({"id": "src", "kind": "name", "value": "src/orchard", "from": "assumption"})
    for task in (sample.spec["sprints"][0]["sessions"][0]["tasks"][0], sample.task):
        task["outputs"][0]["path"] = "{fact:src}/parse.py"
    del sample.task["changes"][0]["step"]
    sample.task["steps"][1]["reads"] = [_read(path)]
    change = sample.tasks()[0]["changes"][0]
    assert change["home"] == ["src/orchard/parse.py"] and change.get("step") == step


def test_a_reference_with_no_target_or_several_stays_missing(sample):
    del sample.task["changes"][0]["step"], sample.task["changes"][0]["criterion"]
    first = sample.tasks()[0]
    assert "step" not in first["changes"][0] and "criterion" not in first["changes"][0]
    sample.index["steps"].append(dict(sample.index["steps"][0], number=2))
    assert "step" not in sample.tasks()[1]["changes"][0]


@pytest.mark.parametrize(("commands", "step"), [
    (["ls", "rm -rf work/rows"], 2), (["ls", "rm -rf work"], 2), (["rm -rf work/rows && ls", "ls"], 1), (["ls", "Remove-Item -Recurse work/rows"], 2),
    (["ls", "cd work && rm -rf rows"], 2), (["ls", "python -c \"import shutil; shutil.rmtree('work/rows')\""], 2), (["ls", "bash -c 'rm -rf work/rows'"], 2),
    (["rm -rf work/rows", "rm -rf work/rows"], None), (["ls", "rm -rf work/rows-old"], None), (["ls", "rm -f work/rows/a.md"], None),
    (["ls", "rm -rf work/{rows,old}"], 2), (["ls", "rm -rf 'work/{rows,old}'"], None),
    (["ls work/rows", "rm -rf other"], None), (["ls", "python -c \"import shutil; shutil.rmtree('work/rows/old')\""], None)])
def test_only_a_command_that_removes_the_folder_itself_frees_it(sample, commands, step):
    sample.index["takes"] = [{"kind": "scratch", "name": "work/rows"}, {"kind": "port", "name": "8080", "freed_in": 1}]
    sample.index["steps"] = [{"text": f"Do part {k}.", "runs": [{"command": command}], "if_fails": "Stop"} for k, command in enumerate(commands)]
    takes = sample.tasks()[1]["takes"]
    assert takes[0].get("freed_in") == step and takes[1]["freed_in"] == 1


def test_a_typed_value_beside_another_computed_one_needs_its_reason(sample):
    change = sample.index["changes"][0]
    sample.index["steps"].append({"text": "Say so.", "reads": [_read("docs/orchard-guide.md")]})
    change["step"] = 2
    _one(sample.derived()[1], "task[1].changes[0]: 'step' is 2, and the build computes 1", "`2 because <reason>`")
    for typed in ("2 because", "2 because <reason>"):
        change["step"] = typed
        _one(sample.derived()[1], "and the build computes 1")
    change["step"] = "2 because step 1 only drafts"
    index = sample.tasks()[1]
    assert index["changes"][0]["step"] == 2 and index["changes"][0]["because"] == {"step": "step 1 only drafts"}
    change["step"] = 1
    assert "because" not in sample.tasks()[1]["changes"][0]


@pytest.mark.parametrize(("tasks", "scope"), [
    (["QZX-S01-01-01"], "S01-01"), (["QZX-S01-01-01", "QZX-S01-01-02"], "S01-01"), (["QZX-S01-01-01", "QZX-S01-02-01"], "S01"),
    (["QZX-S01-01-01", "QZX-S02-01-01"], "plan"), (["writes: docs/"], "S01-01"), (["writes: docs/", "QZX-S01-02-01"], "S01"), (["writes: doc"], None)])
def test_the_scope_of_a_deliverable_is_the_smallest_part_that_holds_its_tasks(sample, tasks, scope):
    sample.spec["items"] += [{"id": "V1", "kind": "deliverable", "statement": "The notes", "tasks": tasks},
                             {"id": "V2", "kind": "requirement", "statement": "The notes", "tasks": tasks}]
    spec, errors = sample.derived()
    assert errors == []
    items = {item["id"]: item for item in spec["items"]}
    assert items["V1"].get("scope") == scope and "scope" not in items["V2"]


@pytest.mark.parametrize(("scope", "ok"), [("S01-01", True), ("QZX-S1-1", True), ("S01", False), ("plan", False), ("plan because each reader needs it", True)])
def test_a_typed_scope_beside_another_computed_one_needs_its_reason(sample, scope, ok):
    sample.spec["items"].append({"id": "V1", "kind": "deliverable", "statement": "The notes", "tasks": ["QZX-S01-01-01"], "scope": scope})
    errors = sample.derived()[1]
    assert errors == [] if ok else len(errors) == 1 and f"'scope' is {scope}, and the build computes S01-01" in errors[0]


# ---- the tasks that need the state of another plan

SHELF = {"plan": "ABC", "artifact": "docs/shelf-map.md", "needs": "the map lists each shelf", "command": "grep -c '^- ' docs/shelf-map.md", "expect": [">= 1"]}
REPORT_ID = "QZX-S01-02-01"


def _needed_by(sample, artifact="docs/shelf-map.md", **more):
    """(the tasks of a dependency on this artifact behind `derive`, the errors)."""
    _write(sample.root, "docs/shelf-map.md", "tools/shelf.py")
    sample.spec["dependencies"] = [dict(SHELF, artifact=artifact, **more)]
    spec, errors = sample.derived()
    return spec["dependencies"][0].get("tasks"), errors


def test_a_dependency_gets_the_task_that_alone_reads_the_artifact(sample):
    sample.report["steps"][0]["reads"].append(_read("docs/shelf-map.md"))
    assert _needed_by(sample) == ([REPORT_ID], [])
    assert sample.errors() == []


@pytest.mark.parametrize(("change", "found"), [
    (lambda t: t["steps"][0]["reads"].append(_read("shelf-map.md")), True),
    (lambda t: t["steps"][0]["reads"].append(_read("docs/")), True),
    (lambda t: t["steps"][0]["reads"].append(_read("{fact:map}")), True),
    (lambda t: t["steps"][0].update(runs=[{"command": "wc -l ./docs/shelf-map.md"}]), True),
    (lambda t: t["steps"][0].update(text="Follow `docs/shelf-map.md`, then stop."), True),
    (lambda t: t["steps"][0].update(text="Follow the map in docs/shelf-map.md."), True),
    (lambda t: t["steps"][0].update(text="Use {fact:shelves} rows."), True),
    (lambda t: t["criteria"][0]["checks"][0].update(expect_from="docs/shelf-map.md ## Rows"), True),
    (lambda t: t["steps"][0]["reads"].append(_read("docs/shelf-map.md.bak")), False),
    (lambda t: t["steps"][0]["reads"].append(_read("old/docs/shelf-map.md")), False),
    (lambda t: t["steps"][0]["reads"].append(_read("src")), False),
    (lambda t: t["steps"][0].update(text="Follow the shelf map.", runs=[{"command": "ls ."}]), False),
    (lambda t: None, False),
])
def test_a_task_needs_an_artifact_that_it_reads_runs_or_cites(sample, change, found):
    _write(sample.root, "docs/shelf-map.md.bak", "old/docs/shelf-map.md")
    sample.spec["facts"] += [{"id": "map", "kind": "name", "value": "docs/shelf-map.md", "from": "assumption"},
                             {"id": "shelves", "kind": "measured", "command": "grep -c '^- ' docs/shelf-map.md", "counted": "The shelves"}]
    change(sample.report)
    tasks = [{**SHELF, "artifact": "docs/shelf-map.md"}]
    _write(sample.root, "docs/shelf-map.md")
    sample.spec["dependencies"] = tasks
    spec, errors = sample.derived()
    assert [e for e in errors if "shelf-map.md, which" not in e] == []
    assert spec["dependencies"][0].get("tasks") == ([REPORT_ID] if found else None)


@pytest.mark.parametrize(("artifact", "text", "found"), [
    ("The shelf service", "Call the shelf\nservice once.", True), ("the `shelf` service", "Call the shelf service.", True),
    ("the shelf service", "Call the shelf services.", False), ("tools/shelf.py list_rows", "Import tools/shelf.py.", True), ("tools/", "Run tools/shelf.py.", True)])
def test_an_artifact_that_is_no_path_is_found_by_its_words(sample, artifact, text, found):
    sample.report["steps"][0]["text"] = text
    assert _needed_by(sample, artifact) == ([REPORT_ID] if found else None, [])


@pytest.mark.parametrize(("typed", "ok"), [
    ([REPORT_ID, "QZX-S01-01-01"], True), (["QZX-S01-01-01", REPORT_ID], True), ([REPORT_ID], False),
    (["QZX-S01-01-01", f"{REPORT_ID} because the parser only links it"], True), ([f"{REPORT_ID} because the parser only links it"], True)])
def test_a_typed_list_of_tasks_beside_another_computed_one_needs_its_reason(sample, typed, ok):
    for task in (sample.task, sample.report):
        task["steps"].append({"text": "Compare.", "reads": [_read("docs/shelf-map.md")]})
    tasks, errors = _needed_by(sample, tasks=list(typed))
    if ok:
        assert errors == [] and tasks == [name.partition(" because")[0] for name in typed]
        assert sp.lint_spec(sample.derived()[0], sp.DEFAULT_TEMPLATES, sample.root, config=sample.config) == []
    elif len(typed) == 1:
        _one(errors, "plan.dependencies[0]: 'tasks' is", "Remove the typed value, or give its reason behind the last entry", f"`{REPORT_ID} because <reason>`")


def test_a_typed_task_that_does_not_use_the_artifact_needs_its_reason(sample):
    _one(_needed_by(sample, tasks=[REPORT_ID])[1], "plan.dependencies[0]: 'tasks' is")
    assert _needed_by(sample, tasks=[f"{REPORT_ID} because its server needs the map"]) == ([REPORT_ID], [])


# ---- one written form for a repeated piece of a command

CACHE = "C:/Users/ann/.claude/plugins/cache/orchard-market/planwise/1.2.0"


def _text_fact(value, name="count"):
    return {"id": name, "kind": "text", "value": value, "from": "assumption"}


def _runs(sample, *commands):
    """Let each command stand in a step of its own of the second task, and return those behind `derive` and its notes."""
    sample.index["steps"][1:] = [{"text": f"Do part {k}.", "runs": [{"command": command}], "if_fails": "Stop"} for k, command in enumerate(commands)]
    notes = []
    spec, errors = sample.derived(notes)
    assert errors == []
    return [step["runs"][0]["command"] for step in sp._plan_tasks(spec)[1]["steps"][1:]], [note for note in notes if "'command'" in note]


@pytest.mark.parametrize(("typed", "written"), [
    (f"python -B {CACHE}/scripts/x.py --all", "python -B {plugin_root}/scripts/x.py --all"),
    ("python {plugin_root}/scripts/x.py", "python {plugin_root}/scripts/x.py"),
    (f"grep -c x {CACHE.replace('1.2.0', '1.3.0-rc.1')}", "grep -c x {plugin_root}"),
    (CACHE.replace("/", "\\") + "\\scripts\\x.py", "{plugin_root}\\scripts\\x.py"),
    ("python ~/.claude/plugins/cache/any/planwise/2.0.1/scripts/x.py", "python {plugin_root}/scripts/x.py"),
    ('python "$HOME/.claude/plugins/cache/any/planwise/2.0.1/scripts/x.py"', 'python "{plugin_root}/scripts/x.py"'),
    ('python "$HOME"/.claude/plugins/cache/any/planwise/2.0.1/scripts/x.py', "python {plugin_root}/scripts/x.py"),
    (f'python "{CACHE.replace("ann", "Ann Lee")}/scripts/x.py"', 'python "{plugin_root}/scripts/x.py"'),
    (f"python x.py --root={CACHE} --tool={CACHE}/scripts", "python x.py --root={plugin_root} --tool={plugin_root}/scripts"),
    (f'bash -c "python {CACHE}/scripts/x.py"', 'bash -c "python {plugin_root}/scripts/x.py"'),
    (f'bash -c "/usr/bin/python {CACHE}/scripts/x.py"', 'bash -c "/usr/bin/python {plugin_root}/scripts/x.py"'),
])
def test_an_installed_path_of_the_plugin_gets_its_short_form(sample, typed, written):
    assert _runs(sample, typed)[0] == [written]


@pytest.mark.parametrize("command", [
    f"python {CACHE.replace('/planwise/', '/planwise-more/')}/scripts/x.py", f"python {CACHE.replace('/1.2.0', '')}/scripts/x.py",
    "python vendor/planwise/plugins/planwise/scripts/x.py", "ls ~/.claude/plugins/cache/any/other/1.2.0"])
def test_another_path_than_that_of_the_installed_plugin_stays(sample, command):
    assert _runs(sample, command)[0] == [command]


def test_the_text_of_a_fact_stands_in_each_command_and_each_shared_name(sample):
    sample.spec["facts"] += [_text_fact("LIMIT=4 {fact:tool} --strict"), _text_fact(f"python {CACHE}/scripts/x.py", "tool"), _text_fact("work/rows", "folder"),
                             {"id": "limit", "kind": "value", "value": 4, "from": "assumption"}]
    sample.index["takes"] = [{"kind": "scratch", "name": "{fact:folder}"}]
    sample.index["outputs"][0]["holds"][0]["from"] = "step 2: {fact:count} docs"
    sample.index["steps"][0]["text"] = "Run {fact:count}."
    assert _runs(sample, "{fact:count} docs --top {fact:limit}", "rm -rf {fact:folder}", "echo '{{fact:count}}'")[0] == [
        "LIMIT=4 python {plugin_root}/scripts/x.py --strict docs --top {fact:limit}", "rm -rf work/rows", "echo '{{fact:count}}'"]
    index = sample.tasks()[1]
    assert (index["takes"][0]["name"], index["takes"][0]["freed_in"]) == ("work/rows", 3)
    assert index["outputs"][0]["holds"][0]["from"] == "step 2: LIMIT=4 python {plugin_root}/scripts/x.py --strict docs"
    assert index["steps"][0]["text"] == "Run {fact:count}."


def test_a_text_fact_that_cites_itself_is_refused(sample):
    sample.spec["facts"] += [_text_fact("a {fact:b}"), _text_fact("b {fact:count}", "b"), _text_fact("c {fact:count}", "c")]
    spec, errors = sample.derived()
    assert len(errors) == 2 and all("'value' cites itself" in error for error in errors)
    before = copy.deepcopy(spec)
    assert len(pf.derive(spec, sample.root, config=sample.config)) == 2 and spec == before


@pytest.fixture
def counted(sample):
    _write(sample.root, "tools/count.py", "tools/list.py")
    return sample


@pytest.mark.parametrize(("commands", "said"), [
    (["LIMIT=4 python tools/count.py", "python tools/count.py", "python tools/count.py"], "the variable LIMIT"),
    (["env LIMIT=4 python tools/count.py", "python tools/count.py"], "the variable LIMIT"),
    (["export LIMIT=4 && python tools/count.py", "python tools/count.py"], "the variable LIMIT"),
    (["python -B tools/count.py", "python tools/count.py"], "the flag -B"),
    (["python tools/count.py --strict", "python ./tools/count.py docs"], "the flag --strict"),
    (["python tools/count.py --strict docs", "python tools/count.py docs"], "the flag --strict"),
    (["cd tools && python count.py --strict", "python tools/count.py"], "the flag --strict"),
    (["tools/count.py --strict", "uv run tools/count.py"], "the flag --strict"),
])
def test_two_forms_of_one_program_give_a_note(counted, commands, said):
    written, notes = _runs(counted, *commands)
    assert written == commands
    assert len(notes) == 1 and "tools/count.py" in notes[0] and said in notes[0] and "fact of the kind `text`" in notes[0]
    assert "task[1].steps[1].runs[0]" in notes[0] and "task[1].steps[2].runs[0]" in notes[0]


@pytest.mark.parametrize("commands", [
    ["LIMIT=4 python tools/count.py", "LIMIT=5 python tools/count.py"],
    ["python tools/count.py --out a.md", "python tools/count.py"],
    ["python tools/count.py --top=4", "python tools/count.py"],
    ["python tools/count.py docs --top 4", "python tools/count.py docs"],
    ["python tools/count.py --strict", "python tools/list.py"],
    ["grep -c x docs/index-notes.md", "grep x docs/index-notes.md"],
    ["python tools/none.py --strict", "python tools/none.py"],
    ["python tools/count.py show --strict", "python tools/count.py list"],
], ids=["a_value", "a_flag_with_a_value", "a_flag_with_its_value", "a_flag_behind_a_path", "two_programs", "no_program_of_the_repository",
        "a_missing_program", "two_verbs"])
def test_commands_that_differ_in_a_value_or_a_program_give_no_note(counted, commands):
    assert _runs(counted, *commands)[1] == []


def test_a_text_fact_with_the_common_form_ends_the_note(counted):
    counted.spec["facts"].append(_text_fact("LIMIT=4 python tools/count.py"))
    assert _runs(counted, "{fact:count} --strict", "LIMIT=4 python tools/count.py docs")[1] == []
    notes = _runs(counted, "{fact:count} --strict", "python tools/count.py docs")[1]
    assert len(notes) == 1 and "the variable LIMIT" in notes[0]
    assert len(_runs(counted, "{fact:count}", "LIMIT=40 python tools/count.py --strict")[1]) == 1


# ---- the number and the kind of a check

def test_a_check_on_an_unchanged_file_gets_its_number_and_the_kind_invariant(sample):
    (sample.root / "docs" / "orchard-guide.md").write_text("# Guide\n\n## Ledger\n", encoding="utf-8")
    sample.task["criteria"].append({"id": "C3", "text": "The guide stays.", "checks": [
        {"command": "grep -c '^## Ledger' docs/orchard-guide.md", "expect": ["= 1"], "expect_from": "docs/orchard-guide.md ## Ledger",
         "fails_on": "a copy without the heading", "fails_with": "0"}]})
    check = sample.tasks()[0]["criteria"][2]["checks"][0]
    assert (check["id"], check["kind"]) == ("C3.1", "invariant")


@pytest.mark.parametrize(("fails_on", "kind"), [("today", "work"), ("today's tree without the part", "invariant"), ("a copy of today", "invariant")])
def test_only_the_tree_of_today_makes_a_check_work(sample, fails_on, kind):
    sample.index["criteria"][0]["checks"][0]["fails_on"] = fails_on
    assert sample.tasks()[1]["criteria"][0]["checks"][0]["kind"] == kind


def _claimed(sample, **check):
    """The check of the second task behind `derive`, when it has these keys beside a claim with a command and a tool."""
    sample.index["claims"] = [{"id": "K1", "kind": "quote", "statement": "Keys are sorted.", "source": {"path": "docs/index-notes.md"}},
                              {"id": "K2", "kind": "absence", "statement": "No row is double.", "command": "sort -c docs/index-notes.md",
                               "counted": "12 rows of the notes", "tool": "sort 9.1"}]
    sample.index["criteria"][0]["checks"] = [{"fails_on": "a copy with a double row", "fails_with": "double", **check}]
    spec, errors = sample.derived()
    return sp._plan_tasks(spec)[1]["criteria"][0]["checks"][0], errors


def test_a_check_with_the_result_of_a_claim_and_no_command_takes_those_of_the_claim(sample):
    check, errors = _claimed(sample, expect=["same as {claim:K2}"])
    assert errors == [] and (check["command"], check["tool"], check["exempt"]) == ("sort -c docs/index-notes.md", "sort 9.1", "{claim:K2}")
    assert sample.errors() == []


def test_a_check_with_the_command_of_the_claim_takes_its_exempted_findings_only(sample):
    check, errors = _claimed(sample, expect=["same as {claim:K2}"], command="sort  -c docs/index-notes.md")
    assert errors == [] and check["exempt"] == "{claim:K2}" and "tool" not in check


@pytest.mark.parametrize("more", [{"expect": ["same as {claim:K2}"], "command": "uniq -d docs/index-notes.md"},
                                  {"expect": ["same as {claim:K2}"], "method": "Compare both lists", "reads": ["docs/index-notes.md"]},
                                  {"expect": ["same as {claim:K1}"]}, {"expect": ["same as {{claim:K2}}"]}, {"expect": ["same as items"]}])
def test_another_check_takes_nothing_from_a_claim(sample, more):
    check, errors = _claimed(sample, **more)
    assert errors == [] and "exempt" not in check and "tool" not in check and check.get("command") == more.get("command")


def test_a_number_of_a_claim_gives_the_command_and_exempts_nothing(sample):
    check, errors = _claimed(sample, expect=["= {claim:K2}"])
    assert errors == [] and check["command"] == "sort -c docs/index-notes.md" and "exempt" not in check


def test_a_typed_tool_beside_that_of_the_claim_needs_its_reason(sample):
    _one(_claimed(sample, expect=["same as {claim:K2}"], tool="sort 8")[1], "'tool' is sort 8, and the build computes sort 9.1")
    assert _claimed(sample, expect=["same as {claim:K2}"], tool="sort 8 because the image has it")[1] == []


# ---- the cases of a design part

DESIGNED = """# Design

## Design Parts

### row reader

**Kind:** code

It reads one row.

#### cases

| Input | From | Result |
|---|---|---|
| accepted: a row of `three` cells | `docs/rows.md` | one row |
| rejected: a row of two cells | made up because no file has one | refused because a cell is missing |
| empty | made up because each file has rows | no row and no error |
| absent | made up because the file exists | exit 2 |
| left-over | made up because no run stops | cannot happen because each run writes a new file |
"""
READER = [{"given": "a row of `three` cells", "kind": "works", "result": "one row"},
          {"given": "a row of two cells", "kind": "fails", "result": "refused because a cell is missing"},
          {"given": "empty", "kind": "works", "result": "no row and no error"}, {"given": "absent", "kind": "fails", "result": "exit 2"}]


@pytest.fixture
def designed(sample):
    """The sample whose first change builds the part of a design file, without a case of its own."""
    (sample.root / "docs" / "rows-design.md").write_text(DESIGNED, encoding="utf-8")
    sample.spec["design"] = ["docs/rows-design.md"]
    sample.change = sample.task["changes"][0]
    sample.change.update(design="row reader")
    del sample.change["cases"]
    return sample


def test_a_change_gets_the_cases_of_the_design_part_that_it_names(designed):
    assert designed.tasks()[0]["changes"][0]["cases"] == READER
    for name in ("### row reader", "docs/rows-design.md#row reader"):
        designed.change["design"] = name
        assert designed.tasks()[0]["changes"][0]["cases"] == READER
    designed.change["design"] = "column reader"
    assert "cases" not in designed.tasks()[0]["changes"][0]


def test_a_typed_case_that_repeats_the_input_keeps_its_test(designed):
    own = {"given": "Rejected: a row of two cells.", "test": "test_parse.py::test_short"}
    extra = {"given": "a row of four cells", "kind": "fails", "result": "refused because a cell is over", "test": "test_parse.py::test_long"}
    designed.change["cases"] = [dict(own), dict(extra)]
    cases = designed.tasks()[0]["changes"][0]["cases"]
    assert cases == [{**READER[1], **own}, extra, READER[0], *READER[2:]]
    spec, errors = designed.derived()
    assert errors == [] and pf.derive(spec, designed.root, config=designed.config) == []
    assert sp._plan_tasks(spec)[0]["changes"][0]["cases"] == cases


@pytest.mark.parametrize(("key", "value", "bare"), [("kind", "works", "works"), ("result", "two rows", "two rows")])
def test_a_typed_value_of_a_design_case_that_differs_needs_its_reason(designed, key, value, bare):
    designed.change["cases"] = [{"given": "a row of two cells", key: value}]
    _one(designed.derived()[1], f"{AT}.changes[0].cases[0]: '{key}' is {value}, and the build computes {READER[1][key]}")
    designed.change["cases"][0][key] = f"{value} because the owner asked for it"
    case = designed.tasks()[0]["changes"][0]["cases"][0]
    assert case[key] == bare and case["because"] == {key: "the owner asked for it"}
    designed.change["cases"][0].update(READER[1])
    assert "because" not in designed.tasks()[0]["changes"][0]["cases"][0]


def test_two_changes_of_one_design_part_keep_only_the_cases_that_they_type(designed):
    designed.index["changes"][0].update(design="row reader", cases=[{"given": "empty"}])
    first, index, _report = designed.tasks()
    assert "cases" not in first["changes"][0] and index["changes"][0]["cases"] == [READER[2]]


# ---- the files that a command of the config writes

INDEX, GENERATE = "docs/parts-index.md", "python tools/gen_index.py"
ENTRY = {"from": ["docs/index-*.md"], "writes": [INDEX], "command": GENERATE, "check": f"{GENERATE} --check"}


def _indexed(sample, path=".", **entry):
    (sample.root / path / "docs").mkdir(parents=True, exist_ok=True)
    (sample.root / path / INDEX).write_text("# Parts\n\n- index-notes.md\n", encoding="utf-8")
    _write(sample.root / path, "tools/gen_index.py")
    return {"repos": [{"path": path, "generated": [{**ENTRY, **entry}]}]}


def test_an_edited_source_gives_the_task_its_generated_file_the_command_and_the_check(sample):
    config = _indexed(sample)
    task = sample.tasks(config=config)[1]
    out, step, criterion = task["outputs"][-1], task["steps"][-1], task["criteria"][-1]
    assert (out["path"], out["action"], out["made_by"], out["adds_bytes"]) == (INDEX, "edit", GENERATE, 0)
    assert out["holds"] == [{"name": "# Parts", "from": f"step 2: {GENERATE}", "criterion": "C2"}]
    assert (step["number"], step["runs"]) == (2, [{"command": GENERATE}])
    assert (criterion["id"], criterion["checks"][0]["command"], criterion["checks"][0]["proves"]) == ("C2", f"{GENERATE} --check", [INDEX])
    # The task had one criterion, and each of its parts and changes still means that one.
    assert task["criteria"][0]["id"] == task["changes"][0]["criterion"] == task["outputs"][0]["holds"][0]["criterion"] == "C1"
    assert _lints(sample, config) == []


def test_a_task_that_edits_no_source_gets_no_generated_file(sample):
    config = _indexed(sample)
    assert INDEX not in json.dumps(sample.tasks(config=config)[0])
    assert INDEX not in json.dumps(sample.tasks(config=_indexed(sample, **{"from": ["docs/*/index-notes.md", "index-notes.md"]})))


@pytest.mark.parametrize("pattern", ["docs/**", "**/*.md", "docs", "docs/index-notes.md", "docs/index-note?.md"])
def test_each_form_of_a_glob_finds_the_source(sample, pattern):
    assert sample.tasks(config=_indexed(sample, **{"from": [pattern]}))[1]["outputs"][-1]["path"] == INDEX


def test_a_generated_entry_that_the_author_typed_is_not_added_again(sample):
    config = _indexed(sample)
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": INDEX, "action": "edit"})
    sample.index["outputs"].append({"path": INDEX, "adds_bytes": 0, "holds": [{"name": "# Parts", "from": f"step 2: {GENERATE}", "criterion": "C2"}]})
    sample.index["steps"].append({"text": "Write the index.", "reads": [_read(INDEX)], "runs": [{"command": GENERATE}], "if_fails": "Report it"})
    sample.index["criteria"].append({"id": "C2", "text": "The index is new.", "checks": [
        {"command": f"{GENERATE} --check", "expect": ["exit 0"], "fails_on": "a copy without a row", "fails_with": "old", "proves": [INDEX]}]})
    sample.index["criteria"][0]["id"] = sample.index["changes"][0]["criterion"] = sample.index["outputs"][0]["holds"][0]["criterion"] = "C1"
    sample.index["changes"][0]["home"] = ["docs/index-notes.md"]
    task = sample.tasks(config=config)[1]
    assert [len(task[key]) for key in ("outputs", "steps", "criteria")] == [2, 2, 2]
    assert task["outputs"][1]["made_by"] == GENERATE
    assert _lints(sample, config) == []


@pytest.mark.parametrize(("command", "found"), [
    (GENERATE, True), (f"cd . && {GENERATE}", True), (f"{GENERATE} --check", False), (f"echo {GENERATE}", False)])
def test_a_step_that_runs_the_command_gives_the_task_the_files(sample, command, found):
    config = _indexed(sample, **{"from": ["docs/shelves/*.md"]})
    sample.report["steps"][0].update(runs=[{"command": command}], if_fails="Report it")
    task = sample.tasks(config=config)[2]
    assert ([out["path"] for out in task["outputs"]][1:] == [INDEX]) is found
    assert len(task["steps"]) == 1


def test_the_command_of_another_repository_runs_there(vendored):
    config = _indexed(vendored, "vendor/press", **{"from": ["docs/parse-*.md"]})
    task = vendored.tasks(config=config)[0]
    assert task["outputs"][-1]["path"] == f"vendor/press/{INDEX}"
    assert task["steps"][-1]["runs"] == [{"command": GENERATE, "folder": "vendor/press"}]
    assert task["criteria"][-1]["checks"][0]["folder"] == "vendor/press"
    assert f"vendor/press/{INDEX}" not in json.dumps(vendored.tasks(config=_indexed(vendored, "vendor/press", **{"from": ["vendor/press/docs/*.md"]})))


def test_a_generated_code_file_owes_no_claim_on_its_behavior(sample):
    code = "src/parts_index.py"
    config = _indexed(sample, writes=[code])
    (sample.root / code).write_text("PARTS = ['index-notes.md']\n", encoding="utf-8")
    assert sample.tasks(config=config)[1]["steps"][1]["reads"][0]["use"] == "run"
    assert _lints(sample, config) == []
    # A step that uses the file and does not write it calls a helper like any other one.
    sample.index["steps"][0]["reads"].append(_read(code, use="run"))
    _one([error for error in _lints(sample, config) if "behavior" in error], f"task[1].steps[0].reads[{len(sample.index['steps'][0]['reads']) - 1}]: no claim of the kind behavior runs {code}")


def test_a_generated_file_can_be_the_source_of_another_one(sample):
    config = _indexed(sample)
    _write(sample.root, "docs/shelf.md")
    config["repos"][0]["generated"].insert(0, {"from": [INDEX], "writes": ["docs/shelf.md"], "command": "python tools/gen_shelf.py"})
    task = sample.tasks(config=config)[1]
    assert [out["path"] for out in task["outputs"]] == ["docs/index-notes.md", INDEX, "docs/shelf.md"]
    assert [step["runs"][0]["command"] for step in task["steps"][1:]] == [GENERATE, "python tools/gen_shelf.py"]
    assert _lints(sample, config) == []


def test_a_generated_file_is_no_source_of_itself(sample):
    config = _indexed(sample, **{"from": ["docs/*.md"], "writes": ["docs/index-notes.md"]})
    assert len(sample.tasks(config=config)[1]["steps"]) == 1


def test_a_generated_file_that_does_not_exist_yet_must_be_typed(sample):
    config = _indexed(sample)
    (sample.root / INDEX).unlink()
    _one(sample.derived(config=config)[1], "sprint[0].session[0].task[1]: ", INDEX, "Add the file to `outputs`")


@pytest.mark.parametrize(("status", "ok"), [("COMPLETE", True), ("IN_PROGRESS", True), ("PENDING", False)])
def test_a_started_task_does_not_owe_the_generated_file_of_today(sample, status, ok):
    config = _indexed(sample)
    (sample.root / INDEX).unlink()
    _recovery(sample, "COMPLETE", status)
    errors = sample.derived(config=config)[1]
    assert errors == [] if ok else len(errors) == 1 and "which does not exist yet" in errors[0]


def test_a_comment_in_a_code_block_is_not_the_first_part_of_a_generated_file(sample):
    config = _indexed(sample)
    (sample.root / INDEX).write_text("```bash\n# build\n```\n\n# Parts\n", encoding="utf-8")
    assert sample.tasks(config=config)[1]["outputs"][-1]["holds"][0]["name"] == "# Parts"


@pytest.mark.parametrize(("name", "data"), [
    ("docs/rows.svg", b"<svg><text>rows</text></svg>\n"), ("docs/rows.png", b"\x89PNG\r\n\x1a\n\0\0"), ("src/pkg/__init__.py", b""), ("docs/line.md", b"\n---\n"), ("docs/rows.bin", b"rows\0\1\n")])
def test_a_generated_file_without_a_line_of_text_has_its_name_as_its_part(sample, name, data):
    config = _indexed(sample, writes=[name])
    (sample.root / name).parent.mkdir(parents=True, exist_ok=True)
    (sample.root / name).write_bytes(data)
    task = sample.tasks(config=config)[1]
    assert [(part["name"], part["kind"]) for part in task["outputs"][-1]["holds"]] == [(name.rpartition("/")[2], "item")]
    assert task["criteria"][-1]["checks"][0]["proves"] == [name]
    assert _lints(sample, config) == []
    (sample.root / name).unlink()
    _one(sample.derived(config=config)[1], f"writes {name}, which does not exist yet")


@pytest.mark.parametrize("repos", [[{}], [{"path": None}], [{"path": "  "}], [{"path": 4}], ["a"], "a", 5, {"path": "."}])
def test_an_entry_of_the_config_without_its_path_is_left_to_the_lint(sample, repos):
    entry = {"generated": [ENTRY], "sweep": GENERATE, "gates": [{"kind": "test", "command": GENERATE}]}
    sample.report["steps"][0].update(runs=[{"command": GENERATE}], if_fails="Report it")
    rows = [{**entry, **row} if isinstance(row, dict) else row for row in repos] if isinstance(repos, list) else repos
    task = sample.tasks(config={"repos": rows})[2]
    assert [out["path"] for out in task["outputs"]] == ["Outputs/report.md"] and "takes" not in task


def test_two_tasks_that_write_one_generated_file_name_their_part_of_it(sample):
    config = _indexed(sample, **{"from": ["docs/index-*.md", "Outputs/*", "docs/parse-*.md"]})
    first, second = sample.tasks(config=config)[:2]
    assert [out.get("section") for out in (first["outputs"][-1], second["outputs"][-1])] == ["# Parts", "# Parts"]
    assert _lints(sample, config) == []


# ---- what a move or a cut keeps

RULES = """# Shelf Rules

## 7. Rows

### 7.1 Order

Keep the order. See \u00a79.2.

> [!constraint] A \u2014 One row for each tree

## Limits

One user writes it. It holds 600 rows.

## Words

```
## No Heading
```

## Sources
"""
TITLES = ["# Shelf Rules", "## 7. Rows", "### 7.1 Order", "## Limits", "## Words", "## Sources"]
LABEL = "A \u2014 One row for each tree"


def _cuts(sample, commit=True, path="docs/index-notes.md", text=RULES, **change):
    """The sample whose second task changes the rule file, behind `derive`: its change and the errors."""
    (sample.root / path).write_text(text, encoding="utf-8")
    if commit:
        _commit(sample)
    sample.index["changes"][0] = {"kind": "shorten", "old": "It holds 600 rows.", "new": "It is short.", "search": "600", **change}
    spec, errors = sample.derived()
    return sp._plan_tasks(spec)[1]["changes"][0], errors


def test_a_cut_keeps_each_heading_label_and_number_outside_its_text(sample):
    change, errors = _cuts(sample, keeps=["## Limits", "Words"], keeps_from="docs/index-notes.md headings at base")
    assert errors == []
    assert change["keeps"] == ["## Limits", "Words", *(title for title in TITLES if title not in ("## Limits", "## Words")), LABEL, "\u00a79.2"]
    assert not [error for error in _lints(sample) if "'keeps' " in error or "keeps_from" in error]


def test_a_cut_without_a_list_gets_the_whole_one_and_its_source(sample):
    change, errors = _cuts(sample)
    assert errors == [] and change["keeps"] == [*TITLES, LABEL, "\u00a79.2"]
    assert change["keeps_from"] == "docs/index-notes.md headings at base"


@pytest.mark.parametrize(("change", "gone"), [
    ({"old": "## Limits One user writes it. It holds 600 rows.", "new": "Short."}, {"## Limits"}),
    ({"kind": "remove", "old": "## 7. Rows"}, {"## 7. Rows", "### 7.1 Order", LABEL, "\u00a79.2"}),
    ({"old": "## 7. Rows"}, {"## 7. Rows"}),
    ({"old": "See \u00a79.2."}, {"\u00a79.2"}),
    ({"old": "Limits of the rows"}, set())])
def test_what_stands_inside_the_old_text_is_not_kept(sample, change, gone):
    found, errors = _cuts(sample, **change)
    assert errors == [] and found["keeps"] == [name for name in [*TITLES, LABEL, "\u00a79.2"] if name not in gone]


def test_a_dropped_entry_needs_its_reason(sample):
    _one(_cuts(sample, keeps=["## Words dropped"])[1], "'keeps' drops ## Words without a reason", "`## Words dropped because <reason>`")
    change, errors = _cuts(sample, commit=False, keeps=["## Words dropped because the guide holds them"])
    assert errors == [] and "## Words" not in change["keeps"] and "## Sources" in change["keeps"]
    assert change["because"] == {"keeps ## Words": "the guide holds them"}


COUNTED = ["## How dropped rows are counted", "## Rows dropped", "## What was dropped because of size"]


@pytest.mark.parametrize("keeps", [[], COUNTED, ["How dropped rows are counted", *COUNTED[1:]]], ids=["computed", "typed", "typed_without_marks"])
def test_a_heading_with_the_word_dropped_is_a_member(sample, keeps):
    more = {"keeps": keeps} if keeps else {}
    change, errors = _cuts(sample, text=RULES + "".join(f"\n{title}\n" for title in COUNTED), **more)
    assert errors == [] and "because" not in change
    assert sorted(change["keeps"]) == sorted([*TITLES, *(keeps or COUNTED), LABEL, "\u00a79.2"])
    spec, _errors = sample.derived()
    before = copy.deepcopy(spec)
    assert pf.derive(spec, sample.root, config=sample.config) == [] and spec == before
    # The same list stands in the last fields copy once the task has started.
    last = json.loads(pf.session_copy(spec, spec["sprints"][0]["sessions"][0], root=sample.root))
    _recovery(sample, "COMPLETE", "COMPLETE")
    spec, errors = sample.derived(last=[last])
    before = copy.deepcopy(spec)
    assert errors == [] and sorted(sp._plan_tasks(spec)[1]["changes"][0]["keeps"]) == sorted(change["keeps"])
    assert pf.derive(spec, sample.root, [last], config=sample.config) == [] and spec == before


@pytest.mark.parametrize(("status", "ok"), [("PENDING", False), ("COMPLETE", True)])
def test_a_started_task_without_a_fields_copy_may_name_a_heading_that_is_gone(sample, status, ok):
    _recovery(sample, "COMPLETE", status)
    change, errors = _cuts(sample, keeps=[COUNTED[1]])
    assert (errors == [] and change["keeps"] == [COUNTED[1]]) if ok else "without a reason" in errors[0]


@pytest.mark.parametrize(("entry", "gone", "reason"), [
    (f"{COUNTED[0]} dropped because the guide counts them", COUNTED[0], "the guide counts them"),
    (f"{COUNTED[1]} dropped because rows were dropped", COUNTED[1], "rows were dropped"), (f"{COUNTED[1]} dropped", COUNTED[1], None),
    (f"{COUNTED[0]} dropped because", COUNTED[0], None), (f"{COUNTED[0]} dropped because <reason>", COUNTED[0], None)])
def test_a_heading_with_the_word_dropped_can_be_dropped(sample, entry, gone, reason):
    change, errors = _cuts(sample, text=RULES + "".join(f"\n{title}\n" for title in COUNTED), keeps=[entry])
    assert set(COUNTED) - set(change["keeps"]) == {gone}
    if reason:
        assert errors == [] and change["because"] == {f"keeps {gone}": reason}
    else:
        _one(errors, f"'keeps' drops {gone} without a reason")


def test_a_cut_in_a_repository_below_the_home_folder_finds_its_members(sample, monkeypatch):
    press = _press(sample, monkeypatch)
    (press / "docs" / "press-notes.md").write_text(RULES, encoding="utf-8")
    _git(press, "add", "-A")
    _git(press, "-c", "user.name=Orchard", "-c", "user.email=orchard@example.org", "commit", "-q", "-m", "Rows")
    path = "~/press/docs/press-notes.md"
    for task in (sample.spec["sprints"][0]["sessions"][0]["tasks"][1], sample.index):
        task["outputs"][0]["path"] = path
    change, errors = _cuts(sample)
    assert errors == [] and change["keeps"] == [*TITLES, LABEL, "\u00a79.2"] and change["keeps_from"].startswith(path)


def test_a_file_without_a_state_at_the_base_commit_gives_no_entry(sample):
    change, errors = _cuts(sample, commit=False)
    assert errors == [] and "keeps" not in change


def test_a_completed_task_keeps_the_list_of_the_last_fields_copy(sample):
    change, _errors = _cuts(sample, keeps=["## Limits"])
    spec, _errors = sample.derived()
    last = json.loads(pf.session_copy(spec, spec["sprints"][0]["sessions"][0], root=sample.root))
    del sample.index["changes"][0]["keeps"]
    (sample.root / "docs" / "index-notes.md").write_text("# Shelf Rules\n", encoding="utf-8")
    _commit(sample)
    folder = sample.config["_plans_dir"] / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-01-ReadPath"
    folder.mkdir(parents=True)
    (folder / "QZX-S01-01-Recovery.md").write_text("## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n"
                                                   "| 2 | IndexRows | Opus | COMPLETE | - |\n", encoding="utf-8")
    spec, _errors = sample.derived(last=[last])
    found = sp._plan_tasks(spec)[1]["changes"][0]
    assert found["keeps"] == change["keeps"] and found["keeps_from"] == change["keeps_from"]


def test_another_kind_of_change_gets_no_list(sample):
    assert "keeps" not in _cuts(sample, kind="change text")[0]


def _halves(sample, *keeps, **change):
    """The sample whose second task splits the rule file into itself and a second file."""
    path = "docs/shelf-words.md"
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": path, "action": "create"})
    sample.index["outputs"][0]["adds_bytes"] = "-0.5 x docs/index-notes.md"
    sample.index["outputs"].append({"path": path, "adds_bytes": "0.5 x docs/index-notes.md", "holds": [{"name": "## Words", "from": "step 1"}]})
    sample.index["steps"][0]["reads"].append(_read("docs/shelf-words.md"))
    sample.index["outputs"][0]["holds"][0]["from"] = sample.index["outputs"][1]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    del sample.index["outputs"][0]["size_from"]
    return _cuts(sample, **{"kind": "split", "old": "docs/index-notes.md", "new": path, "home": ["docs/index-notes.md", path], "step": 1, "keeps": list(keeps),
                            "search": "index-notes", **change})


def test_two_headings_that_share_the_words_in_front_of_an_arrow_are_two_members(sample):
    arrows = ["## Old -> New names", "## Old -> Other names", "## Old"]
    text = RULES + "".join(f"\n{title}\n" for title in arrows)
    for typed in ([], [arrows[0]], [f"{arrows[1]} -> stays"]):
        change, errors = _cuts(sample, text=text, **({"keeps": typed} if typed else {}))
        assert errors == [] and sorted(entry.removesuffix(" -> stays") for entry in change["keeps"]) == sorted([*TITLES, *arrows, LABEL, "\u00a79.2"])


def test_a_typed_entry_with_an_arrow_counts_as_its_member(sample):
    keeps = [f"{title} -> {'stays' if k < 4 else 'docs/shelf-words.md'}" for k, title in enumerate(TITLES)] + [f"{LABEL} -> stays", "\u00a79.2 -> stays"]
    change, errors = _halves(sample, *keeps)
    assert errors == [] and change["keeps"] == keeps
    assert _lints(sample) == []


def test_a_member_of_a_split_that_the_author_forgot_owes_its_file(sample):
    keeps = [f"{title} -> stays" for title in TITLES[:-1]] + [f"{LABEL} -> stays", "\u00a79.2 -> stays"]
    change, _errors = _halves(sample, *keeps)
    assert change["keeps"] == [*keeps, "## Sources"]
    _one(_lints(sample), "'keeps' holds \"## Sources\", which names no file")


def test_what_stands_beside_a_moved_section_stays(sample):
    change, errors = _halves(sample, f"{LABEL} -> docs/shelf-words.md", kind="move", old="## 7. Rows", new="## 7. Rows")
    assert errors == []
    assert change["keeps"] == [f"{LABEL} -> docs/shelf-words.md", "# Shelf Rules -> stays", "### 7.1 Order",
                               *(f"{title} -> stays" for title in TITLES[3:]), "\u00a79.2"]


# ---- the shared things in the commands of a task

@pytest.mark.parametrize(("files", "change", "said"), [
    ({"src/orchard/index.py": "def load_rows():\n    pass\n"}, {"kind": "move", "old": "load_rows", "new": "src/orchard/io2.py"}, "missing required key 'keeps'"),
    ({}, {"kind": "copy", "old": "docs/none.md ## Order", "new": "src/orchard/io2.py"}, "docs/none.md"),
    ({"docs/empty.md": ""}, {"kind": "copy", "old": "docs/empty.md ## Order", "new": "src/orchard/io2.py"}, "docs/empty.md")], ids=["no_source", "a_missing_source", "an_empty_source"])
def test_a_named_part_of_a_file_without_text_is_an_error_and_no_crash(sample, files, change, said):
    for name, text in files.items():
        (sample.root / name).write_text(text, encoding="utf-8")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"] = [{"path": "src/orchard/io2.py", "action": "create"}]
    sample.index["outputs"] = [{"path": "src/orchard/io2.py", "adds_bytes": 400, "size_from": "assumption"}]
    sample.index["changes"] = [{**change, "step": 1}]
    sample.index["criteria"][0]["checks"] = [{"command": "grep -c '^def load_rows' src/orchard/io2.py", "expect": ["= 1"], "fails_on": "today"}]
    errors = _lints(sample)
    assert any(said in error for error in errors), errors


@pytest.mark.parametrize("kind", ["move", "remove"])
def test_no_line_holds_a_named_part(kind):
    assert plan_derive_rules._span([], "## Order", kind) == (set(), set(), [])


def _takes(sample, *commands, config=None, **task):
    sample.index.update(task)
    sample.index["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    sample.index["steps"][0].update(runs=[command if isinstance(command, dict) else {"command": command} for command in commands], if_fails="Report it")
    return [(take["kind"], take["name"], take["cause"]) for take in sample.tasks(config=config)[1].get("takes", [])]


def test_each_task_that_adds_to_the_index_takes_it(sample):
    commands = [f"git add -N {path} && git diff {{base}} -- {path}" for path in ("docs/index-notes.md", "Outputs/report.md")]
    for task, command in zip((sample.index, sample.report), commands, strict=True):
        task["criteria"][0]["checks"].append({"command": command, "expect": ["exit 0"], "fails_on": "a copy without the file", "fails_with": "exit 128"})
    assert [task["takes"] for task in sample.tasks()[1:]] == [[{"kind": "git index", "name": "the git index", "cause": command}] for command in commands]
    assert _lints(sample) == []


@pytest.mark.parametrize(("command", "kinds"), [
    ("git -C vendor/press add docs/a.md", [("git index", "the git index of vendor/press")]),
    ("cd vendor/press && git add docs/a.md", [("git index", "the git index of vendor/press")]),
    ("git commit -n -m rows", [("git index", "the git index")]), ("git commit --dry-run -m rows", []), ("git add -N docs/a.md", [("git index", "the git index")]),
    ("git rm -n docs/a.md", []), ("git rm -rn docs", []), ("git mv -n docs/a.md docs/b.md", []), ("git rm -r docs", [("git index", "the git index")]),
    ("git add -n docs/a.md", []), ("git status --porcelain", []), ("echo git add", []), ("git log {base} --grep add", []),
    ("python -m pytest -q", [("whole tree run", "the whole tree")]), ("pytest", [("whole tree run", "the whole tree")]),
    ("python -m pytest -q -c pytest.ini -k rows", [("whole tree run", "the whole tree")]), ("python -m pytest .", [("whole tree run", "the whole tree")]),
    ("python -m pytest -q tests/test_parse.py", []), ("python -m pytest tests", []), ("cd tests && pytest -q", []), ("pytest --version", []),
    ("uv run pytest -n 6", [("whole tree run", "the whole tree")]), ("ruff check", [("whole tree run", "the whole tree")]), ("ruff check src/orchard/index.py", []),
    ("ruff --help", []), ("cd vendor/press && pytest", [("whole tree run", "the whole tree of vendor/press")]), ("go test ./...", [("whole tree run", "the whole tree")]),
    ("npm run build", []), ("npm run lint", [("whole tree run", "the whole tree")]), ("grep -c pytest docs/index-notes.md", [])])
def test_a_command_takes_the_shared_things_that_it_shows(vendored, command, kinds):
    assert _takes(vendored, command) == [(*kind, command) for kind in kinds]


def test_the_index_of_a_repository_on_another_drive_has_its_full_path(sample, monkeypatch):
    press = _press(sample, monkeypatch, apart=True)
    command = f"git -C {press.as_posix()} add a.md"
    assert _takes(sample, command) == [("git index", f"the git index of {press.as_posix()}", command)]


@pytest.mark.parametrize("statuses", [("COMPLETE", "IN_PROGRESS"), ("COMPLETE", "PENDING"), ("COMPLETE", "COMPLETE")])
def test_a_scratch_folder_that_a_run_made_is_still_taken(sample, statuses):
    _write(sample.root, "src/temp/rows.py")
    _commit(sample)
    _write(sample.root, "scratch/rows/a.md")
    _recovery(sample, *statuses)
    assert [take[:2] for take in _takes(sample, "cp docs/index-notes.md scratch/rows/a.md", "cat src/temp/rows.py")] == [("scratch", "scratch/rows")]


def test_the_sweep_of_the_config_is_a_run_over_the_whole_tree(sample):
    config = {"repos": [{"path": ".", "sweep": "python tools/sweep.py --all", "gates": [{"kind": "test", "command": "python tools/suite.py"}]}]}
    for command, found in (("python tools/sweep.py --all", 1), ("python tools/sweep.py", 0), ("python tools/suite.py", 1), ("python tools/suite.py docs/a.md", 0)):
        assert len(_takes(sample, command, config=config)) == found, command


@pytest.mark.parametrize(("command", "name"), [
    ("cp docs/index-notes.md /tmp/rows/a.md", ("temp name", "/tmp/rows")), ("sort docs/index-notes.md > $TMPDIR/rows.txt", ("temp name", "$TMPDIR/rows.txt")),
    ("mkdir -p scratch/rows/deep", ("scratch", "scratch/rows")), ("python gen.py --out=work/tmp/rows", ("temp name", "work/tmp/rows")),
    ("ls /tmp", None), ("cat docs/temperature.md", None), ("grep -c '/tmp/rows' docs/index-notes.md", None), ("cat src/temp/rows.py", None),
    ("curl https://orchard.example/tmp/rows", None)])
def test_a_temp_or_scratch_name_is_taken(sample, command, name):
    _write(sample.root, "src/temp/rows.py")
    assert _takes(sample, command) == ([(*name, command)] if name else [])


@pytest.mark.parametrize(("command", "shell", "step"), [
    ("Remove-Item -Recurse out1, out2", "powershell", 2), ("Remove-Item out1,out2", "powershell", 2), ("Remove-Item 'out1,out2'", "powershell", None), ("rm -r out1, out2,", "bash", None)])
def test_a_list_of_powershell_frees_each_of_its_folders(sample, command, shell, step):
    sample.index["takes"] = [{"kind": "scratch", "name": "out1"}, {"kind": "scratch", "name": "out2"}]
    sample.index["steps"] = [{"text": "Do part 1.", "runs": [{"command": "ls"}], "if_fails": "Stop"},
                             {"text": "Do part 2.", "runs": [{"command": command, "shell": shell}], "if_fails": "Stop"}]
    assert [take.get("freed_in") for take in sample.tasks()[1]["takes"]] == [step, step]


def test_a_temp_name_gets_the_step_that_removes_it(sample):
    _takes(sample, "cp docs/index-notes.md scratch/rows/a.md", "cp docs/index-notes.md /tmp/rows", "rm -rf scratch/rows /tmp/rows")
    assert [take["freed_in"] for take in sample.tasks()[1]["takes"]] == [1, 1]
    assert _lints(sample) == []


def test_a_typed_entry_gets_the_cause_and_no_twin(sample):
    takes = [{"kind": "scratch", "name": "scratch/rows", "freed_in": 1}, {"kind": "git index", "name": "the index of the plan"}, {"kind": "number", "name": "rule ids"}]
    commands = ["git add docs/index-notes.md", "git add -u", "cp docs/index-notes.md scratch/rows/deep/a.md", "rm -rf scratch/rows"]
    _takes(sample, *commands[:1])
    sample.index["steps"][0]["runs"] = [{"command": command} for command in commands]
    sample.index["takes"] = takes
    found = sample.tasks()[1]["takes"]
    assert [take.get("cause") for take in found] == [commands[2], commands[0], None]


# ---- the second call

def test_a_second_derive_finds_what_the_first_one_added(sample):
    config = {**sample.config, **_indexed(sample)}
    sample.report["steps"][0].update(runs=[{"command": "git add -N Outputs/report.md"}, {"command": "python -m pytest"}, {"command": "cp a.md /tmp/rows"},
                                           {"command": "rm /tmp/rows"}, {"command": "mkdir scratch/rows"}, {"command": "rm -r scratch/rows"}], if_fails="Report it")
    _cuts(sample)
    spec, errors = sample.derived(config=config)
    assert errors == [] and len(sp._plan_tasks(spec)[2]["takes"]) == 4 and sp._plan_tasks(spec)[1]["changes"][0]["keeps"]
    before = copy.deepcopy(spec)
    assert pf.derive(spec, sample.root, config=config) == []
    assert spec == before
