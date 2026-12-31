"""Tests for scripts/plan_conflict_rules.py: fields of one task that exclude each other, a deliverable of two tasks, and the scope of a tree check."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_conflict_rules as rules
import plan_fields as pf
import test_plan_fields as base
from test_plan_fields import _one, _read, _recovery
from test_plan_order_rules import FIRST, INDEX, ONE, REPORT, TWO, _part_run, _run
from test_scaffold_plan import make_spec

sample = base.sample
RULES = (rules.untouched_outputs, rules.blind_reads, rules.shared_deliverables, rules.tree_checks)
NOTES = "docs/parse-notes.md"


def _planned(sample, k=0):
    return sample.spec["sprints"][0]["sessions"][0]["tasks"][k]


# ---- `untouched` and the outputs

@pytest.mark.parametrize("path", ["src/", "src/orchard", "src/orchard/parse.py", "./src/orchard/parse.py"])
def test_an_untouched_path_that_holds_an_output_is_refused(sample, path):
    sample.task["untouched"] = [{"path": path, "why": "It is frozen"}]
    _one(_run(sample, rules.untouched_outputs), f"{ONE}.untouched[0]", "'untouched'", "'outputs'", path, "src/orchard/parse.py")


@pytest.mark.parametrize("path", ["src/orchard/parse", "src/orchard/index.py", "tests/", "docs/parse-notes.md.bak"])
def test_an_untouched_path_beside_the_outputs_passes(sample, path):
    sample.task["untouched"] = [{"path": path, "why": "It is frozen"}]
    assert _run(sample, rules.untouched_outputs) == []


def test_an_untouched_file_in_a_folder_that_the_task_writes_is_refused(sample):
    _planned(sample)["outputs"].append({"path": "docs/rows/", "action": "create", "endings": [".md"]})
    sample.task["untouched"] = [{"path": "docs/rows/old.md", "why": "It is frozen"}, {"path": "docs/rows/old.csv", "why": "It is data"}]
    _one(_run(sample, rules.untouched_outputs), f"{ONE}.untouched[0]", "docs/rows/old.md", "docs/rows/")


def test_the_old_place_of_a_moved_file_is_no_untouched_file(sample):
    _planned(sample)["outputs"].append({"path": "docs/new.md", "action": "move", "moved_from": "docs/orchard-guide.md"})
    sample.task["untouched"] = [{"path": "docs/orchard-guide.md", "why": "It is frozen"}]
    _one(_run(sample, rules.untouched_outputs), "docs/orchard-guide.md")


# ---- `blind_to`

@pytest.mark.parametrize("blind", [
    "01", "1", "task 01", FIRST, "S01-01-01", "02, 01", "census:rows, 01", "tasks 01, 02", "Tasks 02 and 01", "01 (the notes)", "`01` (the notes, and the key)", "01: the notes",
    "task 01 - the notes", f"{FIRST} (the notes)", "s01-01-01", "02; 01."])
def test_a_read_of_a_withheld_file_is_refused(sample, blind):
    _planned(sample, 1)["blind_to"] = blind
    sample.index["steps"][0]["reads"].append(_read(NOTES, part="## Row Format"))
    _one(_run(sample, rules.blind_reads), f"{TWO}.steps[0].reads[1]: 'path'", "'blind_to'", NOTES, FIRST)


@pytest.mark.parametrize("arrange, place", [
    (lambda t: t["criteria"][0]["checks"][0]["reads"].append(NOTES), "criteria[0].checks[0]: 'reads'"),
    (lambda t: t["criteria"][0]["checks"][0].update(command=f"grep -c x {NOTES}"), "criteria[0].checks[0]: 'command'"),
    (lambda t: t["criteria"][0]["checks"][0].update(command="grep -rn x docs"), "criteria[0].checks[0]: 'command'"),
    (lambda t: t["criteria"][0]["checks"][0].update(expect=["= 1"], expect_from=f"{NOTES} ## Row Format"), "criteria[0].checks[0]: 'expect_from'"),
    (lambda t: t.update(claims=[{"kind": "status", "statement": "x", "command": f"cat {NOTES}"}]), "claims[0]: 'command'"),
    (lambda t: t.update(claims=[{"kind": "quote", "statement": "x", "source": {"path": NOTES, "part": "x"}}]), "claims[0].source: 'path'"),
    (lambda t: t["steps"][0].update(runs=[{"command": f"cat {NOTES}"}]), "steps[0].runs[0]: 'command'"),
], ids=["check reads", "check command", "folder", "expect_from", "claim command", "claim source", "run"])
def test_a_check_and_a_claim_of_a_withheld_file_are_refused(sample, arrange, place):
    _planned(sample, 1)["blind_to"] = "01"
    arrange(sample.index)
    _one(_run(sample, rules.blind_reads), f"{TWO}.{place}", "'blind_to'", NOTES, FIRST)


@pytest.mark.parametrize("arrange", [
    lambda t: t["steps"][0]["reads"].append(_read("docs/orchard-guide.md")),
    lambda t: t["steps"][0]["reads"].append(_read("docs/parse-notes.md.old")),
    lambda t: t["steps"][0].update(runs=[{"command": "ls docs"}]),
    lambda t: t["criteria"][0]["checks"][0].update(command="python -m pytest"),
], ids=["another file", "near name", "names only", "whole suite"])
def test_a_read_beside_the_withheld_files_passes(sample, arrange):
    _planned(sample, 1)["blind_to"] = "01"
    arrange(sample.index)
    assert _run(sample, rules.blind_reads) == []


@pytest.mark.parametrize("blind", ["03", "-", "none", "None.", "census:rows", "02", "census:rows (the count)", "consumes:key, census:rows", "", "02 (the own one)"])
def test_an_entry_that_withholds_no_file_refuses_nothing(sample, blind):
    _planned(sample, 1)["blind_to"] = blind
    sample.index["steps"][0]["reads"].append(_read(NOTES))
    assert _run(sample, rules.blind_reads) == []


@pytest.mark.parametrize("blind, lost", [("01-03", "01-03"), ("the notes", "the notes"), ("01 02", "01 02"), ("census:", "census:"), ("02, task one", "task one"), ("- 01", "- 01")])
def test_an_entry_that_nobody_can_read_is_reported(sample, blind, lost):
    _planned(sample, 1)["blind_to"] = blind
    _one(_run(sample, rules.blind_reads), f"{TWO}: 'blind_to' holds {lost},", "`census:<name>`")
    _recovery(sample, "PENDING", "COMPLETE")
    assert _run(sample, rules.blind_reads) == []


def _files(sample, *paths, **more):
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": list(paths), "from": "assumption", **more})


@pytest.mark.parametrize("more", [{}, {"on_drift": "substitute"}], ids=["fixed", "moving"])
def test_a_command_opens_each_file_of_a_list_fact(sample, more):
    _planned(sample, 1)["blind_to"] = "01"
    _files(sample, "docs/orchard-guide.md", NOTES, **more)
    sample.index["steps"][0]["runs"] = [{"command": "cat {fact:files}"}]
    _one(_run(sample, rules.blind_reads), f"{TWO}.steps[0].runs[0]: 'command'", NOTES, FIRST)
    sample.spec["facts"][-1]["value"].pop()
    assert _run(sample, rules.blind_reads) == []


def test_a_number_in_blind_to_means_a_task_of_the_own_session(sample):
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["blind_to"] = "01"
    assert _run(sample, rules.blind_reads) == []
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["blind_to"] = FIRST
    _one(_run(sample, rules.blind_reads), "sprint[0].session[1].task[0].steps[0].reads[0]", NOTES)


# ---- one deliverable of two tasks

def _deliverable(sample, *tasks, kind="deliverable"):
    sample.spec["items"].append({"id": "R9", "kind": kind, "statement": "The rows are listed.", "tasks": [FIRST, INDEX, REPORT]})
    for task in tasks:
        task["steps"][0]["covers"].append("R9")


def test_two_tasks_that_make_one_deliverable_without_an_order_are_refused(sample):
    _deliverable(sample, sample.task, sample.index)
    assert _run(sample, rules.shared_deliverables) == []  # the second one names the first one in `depends_on`
    _planned(sample, 1)["depends_on"] = []
    _one(_run(sample, rules.shared_deliverables), "plan.items[2]", "R9", FIRST, INDEX, "'depends_on'")
    sample.index["steps"][0]["reads"].append(_read(NOTES))
    assert _run(sample, rules.shared_deliverables) == []


def test_a_requirement_of_two_tasks_and_a_deliverable_of_one_need_no_order(sample):
    _planned(sample, 1)["depends_on"] = []
    _deliverable(sample, sample.task)
    assert _run(sample, rules.shared_deliverables) == []
    sample.index["steps"][0]["covers"].append("R9")
    sample.spec["items"][-1]["kind"] = "requirement"
    assert _run(sample, rules.shared_deliverables) == []


# ---- the scope of a tree check

def _check(sample, command, **more):
    sample.task["criteria"][0]["checks"][0].update(command=command, **more)


@pytest.mark.parametrize("command", [
    "git status --porcelain", "git diff --stat {base}", "git diff --stat origin/main", "git diff --stat a1b2c3d..HEAD", "git status --porcelain -- ':!docs'", "python -m pytest", "ruff check", "ruff check .",
    "git status --porcelain docs", "git status --porcelain -- docs/index-notes.md", "python -m pytest tests docs/", "ruff check src docs/index-notes.md", "cd docs && git status --porcelain",
    "git -C docs diff {base}", "git status --porcelain | wc -l", "yamllint docs/*.md", "make lint", "cd docs && yamllint", "git status --porcelain .", "git diff docs/index-notes.md", "cd src && git status --porcelain",
])
def test_a_check_that_reads_more_than_its_task_owns_is_refused(sample, command):
    _check(sample, command)
    _one(_run(sample, rules.tree_checks), f"{ONE}.criteria[0].checks[0]: 'command'", "'exempt'", "whole tree run")


@pytest.mark.parametrize("command", [
    "git status --porcelain src/orchard/parse.py docs/parse-notes.md", "git diff --stat {base} -- src", "git diff --stat HEAD~1 -- src/orchard", "python -m pytest -q tests/test_parse.py::test_row",
    "python -m pytest tests", "ruff check src/orchard/parse.py", "ruff --version", "git diff --no-index docs/index-notes.md copy.md", "git log -1 --format=%H", "grep -c x docs/index-notes.md",
    "diff docs/index-notes.md copy.md", "cd src/orchard && ruff check parse.py", "cd src && mypy", "git rev-parse HEAD",
])
def test_a_check_inside_the_files_of_its_task_passes(sample, command):
    _check(sample, command)
    assert _run(sample, rules.tree_checks) == []


def test_a_sweep_of_the_config_is_a_tree_check_too(sample):
    sample.config["repos"] = [{"path": ".", "sweep": "python tools/sweep.py", "gates": [{"kind": "lint", "command": "vale check"}]}]
    for command, count in (("python tools/sweep.py", 1), ("python tools/sweep.py docs", 1), ("vale check src", 0), ("vale check", 1), ("python tools/other.py", 0)):
        _check(sample, command)
        assert len(_run(sample, rules.tree_checks)) == count, command


@pytest.mark.parametrize("command, count", [
    ("python -m tools.sweep", 1), ("python -m tools.sweep docs", 1), ("python3 -B -m tools.sweep", 1), ("uv run python -m tools.sweep", 1), ("python -m tools.sweep src/orchard/parse.py", 0),
    ("python -m tools.other docs", 0), ("python tools/suite.py -m slow", 1), ("python tools/suite.py -m slow tests/test_parse.py", 0)])
def test_a_sweep_that_starts_a_module_is_a_tree_check_too(sample, command, count):
    sample.config["repos"] = [{"path": ".", "sweep": "python -m tools.sweep", "gates": [{"kind": "test", "command": "uv run python tools/suite.py"}]}]
    _check(sample, command)
    assert len(_run(sample, rules.tree_checks)) == count


@pytest.mark.parametrize("command, count", [
    ("ruff check src/orchard/parse.py", 0), ("ruff check docs/index-notes.md", 1), ("ruff check", 1), ("vale check src", 0), ("vale check docs", 1), ("vale check docs/index-notes.md", 1),
    ("python tools/sweep.py docs/index-notes.md", 1), ("python tools/sweep.py src/orchard/parse.py", 0), ("python tools/sweep.py", 1)])
def test_a_command_of_the_config_that_names_its_paths_reads_only_these(sample, command, count):
    sample.config["repos"] = [{"path": ".", "gates": [{"kind": "lint", "command": command}]}]
    _check(sample, command)
    errors = _run(sample, rules.tree_checks)
    assert len(errors) == count
    assert all(("reads the whole tree" in error) == (command.count(" ") == 1) for error in errors)


def test_a_file_that_the_task_writes_too_is_not_foreign(sample):
    _check(sample, "ruff check src/orchard")
    _planned(sample, 1)["outputs"].append({"path": "src/orchard/parse.py", "action": "edit"})
    assert _run(sample, rules.tree_checks) == []
    _planned(sample, 1)["outputs"].append({"path": "src/orchard/index.py", "action": "create"})
    _one(_run(sample, rules.tree_checks), "reads src/orchard, and another task writes src/orchard/index.py")


def test_a_folder_of_the_task_owns_only_the_files_with_its_endings(sample):
    _check(sample, "ruff check docs/all")
    _planned(sample)["outputs"].append({"path": "docs/all/rows/", "action": "create", "endings": [".md"]})
    _planned(sample, 1)["outputs"].append({"path": "docs/all/rows/a.md", "action": "create"})
    assert _run(sample, rules.tree_checks) == []
    _planned(sample, 1)["outputs"].append({"path": "docs/all/rows/a.csv", "action": "create"})
    _one(_run(sample, rules.tree_checks), "docs/all/rows/a.csv")
    _planned(sample, 1)["outputs"].pop()
    _planned(sample)["outputs"][-1]["endings"] = [".d.ts"]
    _planned(sample, 1)["outputs"][-1]["path"] = "docs/all/rows/a.d.ts"
    assert _run(sample, rules.tree_checks) == []


def test_a_tree_check_reads_each_file_of_a_list_fact(sample):
    _check(sample, "ruff check {fact:files}")
    _files(sample, "src/orchard/parse.py", "docs/index-notes.md")
    _one(_run(sample, rules.tree_checks), "reads docs/index-notes.md, which another task writes")
    sample.spec["facts"][-1]["value"].pop()
    assert _run(sample, rules.tree_checks) == []


def test_a_wide_check_with_its_list_and_its_order_passes(sample):
    _check(sample, "git status --porcelain", exempt="{claim:K1}")
    _one(_run(sample, rules.tree_checks), "whole tree run")
    sample.task["takes"] = [{"kind": "whole tree run", "name": "the whole tree"}]
    assert _run(sample, rules.tree_checks) == []
    del sample.task["criteria"][0]["checks"][0]["exempt"]
    _one(_run(sample, rules.tree_checks), "'exempt'")


def test_a_whole_tree_run_comes_after_each_task_that_writes(sample):
    sample.index["criteria"][0]["checks"][0].update(command="git status --porcelain", exempt="{claim:K1}")
    sample.index["takes"] = [{"kind": "whole tree run", "name": "the whole tree"}]
    _planned(sample, 1)["depends_on"] = []
    spec = sample.derived()[0]
    assert [row["task"] for row in pf.edges(spec, root=sample.root)[INDEX]] == [FIRST]
    assert INDEX in [row["task"] for row in pf.edges(spec, root=sample.root)[REPORT]]


def test_the_files_of_a_complete_task_do_not_move(sample):
    sample.index["criteria"][0]["checks"][0]["command"] = f"git status --porcelain {NOTES}"
    assert len(_run(sample, rules.tree_checks)) == 1
    _recovery(sample, "COMPLETE", "PENDING")
    assert _run(sample, rules.tree_checks) == []


# ---- every rule

def test_a_task_that_has_started_is_not_judged(sample):
    _check(sample, "git status --porcelain")
    sample.task["untouched"] = [{"path": "src/", "why": "x"}]
    assert [len(_run(sample, rule)) for rule in RULES] == [1, 0, 0, 1]
    _recovery(sample, "IN_PROGRESS", "PENDING")
    assert [len(_run(sample, rule)) for rule in RULES] == [0, 0, 0, 0]


def test_resolve_runs_the_rules_and_leaves_version_1_alone(sample, tmp_path):
    _check(sample, "git status --porcelain")
    _one(sample.errors(), "'exempt'")
    assert pf.resolve(make_spec(), {}, tmp_path) == []


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None, "absent"], ids=["number", "text", "list", "object", "null", "absent"])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(sample, wrong):
    _deliverable(sample, sample.task, sample.report)
    _check(sample, "git status --porcelain", exempt="{claim:K1}")
    sample.task["takes"] = [{"kind": "whole tree run", "name": "the whole tree"}]
    sample.task["untouched"] = [{"path": "docs/", "why": "x"}]
    _planned(sample, 1)["blind_to"] = "01"
    sample.index["steps"][0]["reads"].append(_read(NOTES))
    spec = sample.merged()
    places = {tuple("" if isinstance(key, int) else key for key in at): at for at in base._fields_of(spec)}
    for at in places.values():
        one = copy.deepcopy(spec)
        above = one
        for key in at[:-1]:
            above = above[key]
        if wrong == "absent":
            del above[at[-1]]
        else:
            above[at[-1]] = wrong
        tasks = list(pf._walk(one, sample.config, sample.root))
        for rule in RULES:
            rule(one, sample.config, sample.root, tasks, [], [])


@pytest.mark.parametrize("value", [NOTES, ["docs/orchard-guide.md", NOTES]], ids=["text", "list"])
def test_a_source_field_that_names_a_withheld_file_by_a_fact_is_refused(sample, value):
    _planned(sample, 1)["blind_to"] = FIRST
    sample.index["steps"][0]["reads"] = [_read("docs/index-notes.md")]
    sample.spec["facts"].append({"id": "listed", "kind": "set" if isinstance(value, list) else "name", "value": value, "from": "assumption"})
    sample.index["criteria"][0]["items_from"] = "{fact:listed}"
    assert any(error.startswith(f"{TWO}.criteria[0]: 'items_from' opens {NOTES}, ") for error in _run(sample, rules.blind_reads))
    sample.spec["facts"][-1]["value"] = "docs/orchard-guide.md" if isinstance(value, str) else ["docs/orchard-guide.md"]
    assert [error for error in _run(sample, rules.blind_reads) if "'items_from' opens" in error] == []


@pytest.mark.parametrize("blind", ["01: the notes, and the key", "01 - the notes and the key", "01: the notes; the key, the rows", "01: two notes, and 3 rows"])
def test_a_remark_with_a_comma_belongs_to_its_entry(sample, blind):
    _planned(sample, 1)["blind_to"] = blind
    sample.index["steps"][0]["reads"].append(_read(NOTES))
    _one(_run(sample, rules.blind_reads), f"{TWO}.steps[0].reads[1]: 'path'", FIRST)


def test_a_remark_of_a_withheld_value_can_hold_the_word_and(sample):
    _planned(sample, 1)["blind_to"] = "census:rows and columns"
    assert _run(sample, rules.blind_reads) == []


@pytest.mark.parametrize(("blind", "lost"), [("02: the notes, 01-03", "01-03"), ("02: the notes, task one", "task one"), ("02 (the notes), the key", "the key"), ("census:rows, census:", "census:"),
                                             ("02: the notes, the key of 01", "the key of 01")])
def test_a_piece_behind_a_remark_that_names_a_task_is_no_remark(sample, blind, lost):
    _planned(sample, 1)["blind_to"] = blind
    _one(_run(sample, rules.blind_reads), f"'blind_to' holds {lost},")


@pytest.mark.parametrize("arrange", [lambda t: t["steps"][0]["reads"].append(_read("{fact:files}")), lambda t: t["criteria"][0]["checks"][0]["reads"].append("{fact:files}")], ids=["path", "reads"])
def test_a_read_opens_each_file_of_a_list_fact(sample, arrange):
    _planned(sample, 1)["blind_to"] = "01"
    _files(sample, "docs/orchard-guide.md", NOTES)
    arrange(sample.index)
    _one(_run(sample, rules.blind_reads), f"opens {NOTES}, ", FIRST)
    sample.spec["facts"][-1]["value"].pop()
    assert _run(sample, rules.blind_reads) == []


def test_an_empty_list_of_files_is_no_run_over_the_whole_tree(sample):
    _files(sample)
    _check(sample, "ruff check {fact:files}")
    assert _run(sample, rules.tree_checks) == []


def test_a_shared_deliverable_waits_for_the_session_between_its_makers(sample):
    sessions = sample.spec["sprints"][0]["sessions"]
    sessions.append({**copy.deepcopy(sessions[1]), "number": 3, "name": "CheckReport"})
    sample.files["S01-03"] = {"tasks": [copy.deepcopy(sample.report)]}
    for number in (2, 3):
        path = f"docs/report{number}.md"
        sessions[number - 1]["tasks"][0]["outputs"][0]["path"] = sample.files[f"S01-0{number}"]["tasks"][0]["outputs"][0]["path"] = path
    late = sample.files["S01-03"]["tasks"][0]
    late["steps"][0].update(reads=[_read("docs/report2.md")], covers=["R9"], text="Check the report.")
    _deliverable(sample, sample.task)
    assert _run(sample, rules.shared_deliverables) == []
    assert _part_run(sample, rules.shared_deliverables, "S01-01", "S01-03") == []
    late["steps"][0]["reads"] = []
    _one(_run(sample, rules.shared_deliverables), "R9", FIRST, "QZX-S01-03-01")


@pytest.mark.parametrize(("command", "refused"), [
    ("go vet ./docs", True), ("go test ./docs/...", True), ("golangci-lint run docs/...", True), ("go test ./src/orchard/...", False), ("go test ./...", True)])
def test_a_go_pattern_reads_its_folder(sample, command, refused):
    _check(sample, command)
    assert bool(_run(sample, rules.tree_checks)) is refused


@pytest.mark.parametrize("command", [
    "npm test -- tests/test_parse.py", "npm run lint -- src/orchard/parse.py", "cargo test parse_rows", "python -m unittest discover -s tests -t .", "mypy -p orchard", "mypy -m orchard.parse"])
def test_a_narrow_check_in_each_spelling_passes(sample, command):
    _check(sample, command)
    assert _run(sample, rules.tree_checks) == []


def test_a_narrow_check_over_a_file_of_another_task_is_refused_in_each_spelling(sample):
    sample.config["repos"] = [{"path": ".", "sweep": "python tools/sweep.py src"}]
    for command in ("npm run lint -- docs/index-notes.md", "python tools/sweep.py docs/index-notes.md", "python -m unittest discover -s docs -t ."):
        _check(sample, command)
        _one(_run(sample, rules.tree_checks), "docs/index-notes.md")


@pytest.mark.parametrize(("command", "refused"), [
    ("git diff", True), ("git diff {base}", True), ("git diff HEAD~1 HEAD", True), ("git log -p -3", True), ("git show HEAD", True), ("cd docs && git diff", True), (f"git show HEAD:{NOTES}", True), ("git diff -- ':!README.md'", True),
    ("find docs -name '*.md' -exec cat {} +", True), ("find docs -name '*.md' | xargs cat", True), ("git ls-files docs | sort | xargs head -5", True), ("cat $(find docs -name '*.md')", True), ("git diff -- docs", True),
    ("git diff --stat", False), ("git diff --name-only {base}", False), ("git log -3", False), ("git log --oneline", False), ("git show --stat HEAD", False), ("git show HEAD:docs/orchard-guide.md", False), ("git diff -- docs/orchard-guide.md", False),
    (f"git diff -- ':!{NOTES}' ':!src' ':!tests'", False), ("git diff -- . ':(exclude)docs' ':(exclude)src/orchard' ':(exclude)tests'", False), ("git -C ../press diff", False), ("git status --porcelain", False),
    ("find docs -name '*.md'", False), ("find docs -name '*.md' | xargs ls -l", False), ("find docs -name '*.md' -exec basename {} +", False), ("find docs -name '*.csv' -exec cat {} +", False), ("find tools | xargs cat", False),
    ("find docs ! -name parse-notes.md -exec cat {} +", False), ("find docs | grep -v parse-notes | xargs cat", False), ("ls docs; find tools | xargs cat", False), ("echo $(ls docs)", False), ("cd docs && echo ok", False), ("pushd docs && ls && popd", False), ("cd docs && cat parse-notes.md", True)])
def test_a_command_that_shows_the_withheld_file_without_its_name_is_refused(sample, command, refused):
    _planned(sample, 1)["blind_to"] = "01"
    sample.index["steps"][0]["runs"] = [{"command": command}]
    errors = _run(sample, rules.blind_reads)
    assert len(errors) == refused and all(f"{TWO}.steps[0].runs[0]: 'command' opens " in error and FIRST in error for error in errors), errors


@pytest.mark.parametrize(("command", "refused"), [
    (f"find . -name '*.md' ! -path './{NOTES}' | xargs cat", False), (f"find docs -name '*.md' ! -path {NOTES} | xargs cat", False),
    (f"find . -name '*.md' ! -path './{NOTES}' -exec cat {{}} +", False), ("find . -path ./docs -prune -o -name '*.md' -exec cat {} +", False),
    ("find . -not -path '*/docs/*' -exec cat {} +", False), ("find . -path ./docs -prune -o -name '*.md' | xargs cat", False), ("find docs ! \\( -name 'parse*' \\) -exec cat {} +", False), ("find . ! -path \"$SKIP\" -exec cat {} +", False),
    (f"git ls-files docs ':!{NOTES}' | xargs cat", False), ("git ls-files ':(exclude)docs' | xargs cat", False), ("rg --files docs -g '!parse-notes.md' | xargs cat", False), ("rg --files -g '!docs/' | xargs cat", False),
    ("fd . docs -E parse-notes.md -x cat", False), ("find . -maxdepth 1 -name '*.md' -exec cat {} +", False), ("git diff ':!docs' ':!src' ':!tests'", False), (f"git diff {{base}} ':!./{NOTES}'", False),
    (f"git diff -- docs ':!{NOTES}'", False), (f"git grep -n Key -- docs ':!{NOTES}'", False), ("rg Key docs -g '!parse-notes.md'", False), ("grep -r --exclude=parse-notes.md Key docs", False),
    ("find . -name '*.md' ! -path './docs/orchard-guide.md' -exec cat {} +", True), ("find docs ! -type d -exec cat {} +", True), ("find docs -maxdepth 1 -name '*.md' -exec cat {} +", True), ("find docs \\( -name '*.csv' -o -name '*.md' \\) -exec cat {} +", True),
    ("git ls-files docs ':!docs/orchard-guide.md' | xargs cat", True), ("git ls-files ':!src' | xargs cat", True), ("rg --files docs -g '!*.csv' | xargs cat", True), ("fd . docs -x cat", True), ("git diff ':!src' ':!tests'", True),
    ("git diff -- docs ':!docs/orchard-guide.md'", True), (f"git diff -- src ':!{NOTES}'; cat {NOTES}", True), ("rg Key docs -g '!orchard-guide.md'", True)])
def test_a_list_that_leaves_the_withheld_file_out_does_not_open_it(sample, command, refused):
    for task in (sample.task, _planned(sample)):
        task["outputs"] = [out for out in task["outputs"] if out["path"] == NOTES]
    _planned(sample, 1)["blind_to"] = "01"
    sample.index["steps"][0]["runs"] = [{"command": command}]
    errors = _run(sample, rules.blind_reads)
    assert len(errors) == refused and all(f"'command' opens {NOTES}" in error for error in errors), errors


@pytest.mark.parametrize(("left", "refused"), [("./parse-notes.md", False), ("./orchard-guide.md", True)])
def test_a_list_spells_the_files_that_it_leaves_out_from_its_own_folder(sample, left, refused):
    _planned(sample, 1)["blind_to"] = "01"
    sample.index["steps"][0]["runs"] = [{"command": f"find . ! -path '{left}' | xargs cat", "folder": "docs"}]
    assert len(_run(sample, rules.blind_reads)) == refused


def test_a_test_run_by_an_option_with_the_file_of_the_task_passes(sample):
    _check(sample, "npm test -- --testPathPattern=tests/test_parse.py")
    assert _run(sample, rules.tree_checks) == []
    _check(sample, "npm test -- --testPathPattern=docs/index-notes.md")
    _one(_run(sample, rules.tree_checks), "reads docs/index-notes.md")


@pytest.mark.parametrize(("command", "refused"), [
    ("grep -rn --exclude-dir=.git Key .", True), ("grep -rn --exclude-dir=node_modules Key docs", True), ("grep -rn --exclude-dir={.git,node_modules} Key .", True), ("grep -rn --exclude '*.py' Key docs", True), ("grep -rn --exclude=docs Key .", True),
    ("grep -rn --exclude-dir=docs Key .", False), ("grep -rn --exclude-dir docs/ Key .", False), ("grep -rn --exclude='*.md' Key docs", False), ("grep -rn --exclude='parse-*' Key docs", False), ("grep -rn --exclude-dir=\"$SKIP\" Key .", False),
    ("grep -rn --exclude-from=work/skip Key docs", False),
    ("rg --files docs | wc -l; grep -r Key docs", True), ("fd . docs | wc -l && grep -r Key docs", True), ("rg Key docs -g '!parse-notes.md'; grep -r Key docs", True), (f"git diff {{base}} -- docs ':!{NOTES}'; git grep Key -- docs", True),
    ("rg --files docs | wc -l; grep -r --exclude=parse-notes.md Key docs", False), ("rg --files docs | wc -l; ls docs", False),
    ("rg --files -g '**/*.md' | xargs cat", True), ("rg --files -g 'docs/**' | xargs cat", True), ("find . -path './docs/*' -exec cat {} +", True), ("find docs -mindepth 1 -type f -exec cat {} +", True), ("ls -d docs/*.md | xargs cat", True),
    ("rg --files -g 'src/**/*.md' | xargs cat", False), ("find . -path './src/*' -exec cat {} +", False), ("find . -path '*/docs/*.csv' -exec cat {} +", False), ("ls -d docs | xargs echo", False),
    ("grep -rn --include='*.py' --exclude-dir=.git Key docs", False), ("grep -rn --include '*.py' --include=*.csv Key docs", False), ("rg Key docs -g '*.py'", False), ("rg Key docs -g '*.py' -g '!*.csv'", False), ("grep -rn --include=\"$KIND\" Key docs", False),
    ("grep -rn --include='*.md' --exclude-dir=.git Key docs", True), ("grep -rn --include='*.py' --include='parse-*' Key docs", True), ("rg Key -g 'docs/**/*.md'", True), ("rg Key -g '**/*.md'", True), ("rg Key docs -g '*.{md,py}'", True), ("rg Key docs -g '*.{csv,py}'", False), ("rg Key docs -g '!*.{md,py}'", False), ("grep -rn --include='*.py' Key src; grep -r Key docs", True),
    ("rg --files -g 'docs/*/*.md' | xargs cat", False), ("find . -path './docs/*/*.md' -exec cat {} +", False), ("git ls-files 'docs/*/*.md' | xargs cat", False),
    ("rg --files -g 'docs/*.md' | xargs cat", True), ("find . -path './*/*.md' -exec cat {} +", True), ("git ls-files 'docs/*.md' | xargs cat", True),
    ("rg --files -g '**/notes.md' | xargs cat", False), ("rg --files -g 'notes.md' docs | xargs cat", False), ("find docs -name notes.md | xargs cat", False), ("rg --files -g '**/parse-notes.md' | xargs cat", True), ("find . -name parse-notes.md -exec cat {} +", True)])
def test_what_one_command_leaves_out_says_nothing_about_another_file_or_command(sample, command, refused):
    for task in (sample.task, _planned(sample)):
        task["outputs"] = [out for out in task["outputs"] if out["path"] == NOTES]
    _planned(sample, 1)["blind_to"] = "01"
    sample.index["steps"][0]["runs"] = [{"command": command}]
    errors = _run(sample, rules.blind_reads)
    assert len(errors) == refused and all(f"'command' opens {NOTES}" in error for error in errors), errors


def test_the_folder_of_a_cd_opens_no_withheld_file(sample):
    _planned(sample, 1)["blind_to"] = "01"
    sample.index["steps"][0]["runs"] = [{"command": "cd docs && npm run build"}]
    assert _run(sample, rules.blind_reads) == []


def test_a_sweep_behind_an_option_of_its_interpreter_reads_the_whole_tree(sample):
    sample.config["repos"] = [{"path": ".", "sweep": "pwsh -NoProfile -File tools/sweep.ps1"}]
    _check(sample, "pwsh -NoProfile -File tools/sweep.ps1")
    _one(_run(sample, rules.tree_checks), "reads the whole tree")
