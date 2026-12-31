"""Tests for scripts/plan_resolve_rules.py: one input per refusal, and the near misses that no rule refuses."""

import copy
import sys
import tempfile
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import AT, _git, _one, _read, _write
from test_scaffold_plan import TEMPLATES

# pytest finds a fixture by its name in the module of the test.
sample, vendored = base.sample, base.vendored


# ---- ids

GATE = {"id": "D9", "before": "QZX-S01-01-01", "hands": "The guide", "outcomes": [
    {"value": "go", "allows": "yes", "then": "this task: start"}, {"value": "wait", "allows": "no", "then": "stop"}]}


def test_an_item_and_a_gate_with_one_id_are_refused_and_a_step_that_covers_it_adds_nothing(sample):
    sample.spec["items"][0]["id"] = "D9"
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [GATE]
    sample.task["steps"][0]["covers"], sample.task["steps"][1]["covers"] = ["D9"], ["D8"]
    sample.spec["items"][1]["id"] = "D8"
    _one(sample.errors(), "'id' is D9", "the item at plan.items[0]", "the gate at sprint[0].session[0].gates[0]")
    sample.spec["items"][0]["id"], sample.spec["items"][1]["id"] = "D8", "R1"
    _one(sample.errors(), f"{AT}.steps[0]: 'covers' names D9, which is a gate, and it must name an item")


@pytest.mark.parametrize("change", [
    lambda s: s.spec["facts"][0].update(id="D1"),
    lambda s: s.task["claims"][0].update(id="D1"),
    lambda s: s.spec["items"][1].update(id="D1"),
])
def test_two_entries_with_one_id_are_refused(sample, change):
    sample.index["outputs"][0].update(size_from="docs/index-notes.md")
    change(sample)
    _one(sample.errors(), "'id' is D1, and 2 entries hold this id")


def test_the_claims_of_two_tasks_can_have_one_id_and_those_of_one_task_cannot(sample):
    claim = dict(sample.task["claims"][0], id="K1")
    sample.task["claims"], sample.index["claims"] = [claim], [dict(claim)]
    assert sample.errors() == []
    sample.task["claims"] = [claim, dict(claim)]
    _one(sample.errors(), "'id' is K1", f"{AT}.claims[1]")


@pytest.mark.parametrize(("change", "said"), [
    (lambda s: s.task["steps"][0].update(covers=["D1", "D7"]), "'covers' names D7, and no item has this id"),
    (lambda s: s.task["steps"][0].update(covers=["D1", "row_size"]), "'covers' names row_size, which is a fact"),
    (lambda s: s.task["criteria"][0].update(covers=["C2"]), "'covers' names C2, which is a criterion"),
    (lambda s: s.task["steps"][1].update(checks=["C1.2"]), "'checks' names C1.2, and no check or criterion"),
    (lambda s: s.task["changes"][0].update(step=3), "'step' names 3, and no step has this number"),
    (lambda s: s.task["changes"][0].update(criterion="C3"), "'criterion' names C3"),
    (lambda s: s.task["steps"][0].update(text="Keep {fact:row_sizes}."), "'text' names row_sizes, and no fact"),
    (lambda s: s.task["steps"][0].update(text="Keep {claim:K2}."), "'text' names K2, and no claim"),
    (lambda s: s.spec["items"][0].update(statement="Keep {claim:K1}."), "'statement' names K1, and no claim"),
    (lambda s: s.spec["items"][0].update(tasks=["QZX-S01-01-01", "QZX-S01-01-03"]), "'tasks' names QZX-S01-01-03, and no task"),
    (lambda s: s.spec["items"][0].update(tasks=["QZX-S01-01-01", "QZY-S01-01-01"]), "'tasks' names QZY-S01-01-01, and no task"),
    (lambda s: s.spec["items"][0].update(tasks=["QZX-S01-01-01", "QZX-S01-01"]), "'tasks' names QZX-S01-01, which is a session"),
    (lambda s: s.spec["facts"][0].update(made_by="QZX-S01-01-01 step 3"), "'made_by' names 3, and no step"),
])
def test_a_cited_id_or_step_without_one_entry_of_the_right_kind_is_refused(sample, change, said):
    change(sample)
    _one(sample.errors(), said)


@pytest.mark.parametrize("change", [
    lambda s: s.task["steps"][0].update(covers=["D1", "R1"]),
    lambda s: s.task["steps"][1].update(checks=["C1.1", "C2", "lint"]),
    lambda s: s.task["steps"][0].update(text="Keep {claim:K1}, {fact:own_ids} and {{fact:any}}."),
    lambda s: (s.spec["items"][0].update(tasks=["writes: docs/"]), s.index["steps"][0].update(covers=["D1", "N1"])),
    lambda s: s.spec["facts"][0].update(made_by="QZX-S01-01-01 step 2"),
    lambda s: s.spec["sprints"][0]["sessions"][1]["tasks"][0].update(depends_on=[{"task": "S01-01", "why": "The notes"}]),
])
def test_a_cited_id_of_the_right_kind_is_accepted(sample, change):
    change(sample)
    assert sample.errors() == []


def test_the_title_behind_each_cited_number_is_a_note(sample):
    sample.task["steps"][0]["covers"] = ["D1"]
    notes = []
    assert sample.errors(notes) == []
    assert f"{AT}.steps[0]: 'covers' names the item D1: The ledger stays flat." in notes
    assert f"{AT}.changes[0]: 'step' names the step 1: Write the parser and its notes." in notes
    assert "plan.items[0]: 'tasks' names the task QZX-S01-01-01: Read the ledger file into rows" in notes
    assert len(notes) == len(set(notes))


# ---- an output in another repository

@pytest.mark.parametrize("repos", [None, [], [{"path": "."}], [{"path": "vendor"}], [{"path": "vendor/pres"}], [{"path": "vendor/press/src"}]],
                         ids=["no_key", "no_entry", "the_root", "a_folder_above", "a_near_name", "another_folder_of_it"])
def test_an_output_in_another_repository_without_an_entry_is_refused_with_the_entry_to_add(vendored, repos):
    _one(vendored.errors(config={"repos": repos}), f"{AT}.outputs[1]: 'path' is vendor/press/docs/parse-notes.md",
         'Add this entry to `repos`: {"path": "vendor/press"}')


@pytest.mark.parametrize("path", ["vendor/press", "vendor/press/", "./vendor/press/docs"])
def test_an_entry_for_the_repository_of_the_output_is_accepted(vendored, path):
    assert vendored.errors(config={"repos": [{"path": "."}, {"path": path}]}) == []


def test_a_repository_on_another_drive_is_named_by_its_full_path(sample, monkeypatch):
    press = base._press(sample, monkeypatch, apart=True)
    path = f"{press.as_posix()}/docs/press-notes.md"
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": path, "action": "edit"})
    sample.task["outputs"].append({"path": path, "adds_bytes": 9})
    errors = pf.resolve(sample.merged(), sample.config, sample.root)
    _one([error for error in errors if "another repository" in error], f'Add this entry to `repos`: {{"path": "{press.as_posix()}"}}')


# ---- paths

MISSING = "neither the disk nor an output of this or an earlier task holds it"


def test_a_step_that_reads_a_file_which_no_task_writes_is_refused_with_the_nearest_one(sample):
    sample.task["steps"][0]["reads"].append(_read("Outputs/register.md"))
    _one(sample.errors(), f"{AT}.steps[0].reads[1]: 'path' names Outputs/register.md, and {MISSING}. No file has this name")
    _write(sample.root, "docs/old/register.md", "docs/register.md")
    _one(sample.errors(), "The nearest file of that name is docs/register.md")


def test_the_nearest_file_shares_the_longest_start(sample):
    _write(sample.root, "register.md", "docs/old/ledger/register.md")
    sample.task["steps"][0]["reads"].append(_read("docs/old/register.md"))
    _one(sample.errors(), "The nearest file of that name is docs/old/ledger/register.md")


def test_an_output_of_an_earlier_task_is_accepted_and_one_of_a_later_task_is_refused(sample):
    assert sample.index["steps"][0]["reads"].append(_read("docs/parse-notes.md", part="## Row Format")) is None
    assert sample.errors() == []
    sample.task["steps"][0]["reads"].append(_read("docs/plan.md"))
    later = sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"]
    later.append({"path": "docs/plan.md", "action": "create"})
    sample.index["outputs"].append({"path": "docs/plan.md", "holds": [{"name": "## Plan", "from": "step 1"}]})
    sample.index["changes"][0]["home"] = ["docs/index-notes.md"]
    sample.index["criteria"][0]["checks"][0]["proves"] = ["docs/plan.md"]
    _one(sample.errors(), f"docs/plan.md, and {MISSING}. The later task QZX-S01-01-02 writes it")


def test_an_outputs_path_belongs_to_its_own_session(sample):
    sample.index["steps"][0]["reads"].append(_read("Outputs/report.md"))
    _one(sample.errors(), "'path' names Outputs/report.md", "Session-02-WriteReport/Outputs/report.md, which QZX-S01-02-01 writes")


def test_a_file_that_an_earlier_task_deletes_is_refused_and_the_task_itself_can_read_it(sample):
    _write(sample.root, "docs/old.md")
    (sample.root / "docs" / "old.md").write_text("The old notes\n", encoding="utf-8")
    outputs = sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"]
    outputs.append({"path": "docs/old.md", "action": "delete"})
    sample.task["changes"].append({"kind": "remove", "old": "The old notes", "search": "old notes", "home": ["docs/old.md"], "step": 1, "criterion": "C1"})
    sample.task["criteria"][0]["checks"].append({"command": "test ! -e docs/old.md", "expect": ["exit 0"], "fails_on": "today"})
    sample.task["steps"][0]["reads"].append(_read("docs/old.md"))
    assert sample.errors() == []
    sample.report["steps"][0]["reads"].append(_read("docs/old.md"))
    _one(sample.errors(), "sprint[0].session[1].task[0].steps[0].reads[1]", "a task removes it before")


@pytest.mark.parametrize(("change", "where"), [
    (lambda s, p: s.index["criteria"][0]["checks"][0].update(reads=[p], proves=["docs/index-notes.md"]), "task[1].criteria[0].checks[0]: 'reads'"),
    (lambda s, p: s.index["criteria"][0]["checks"][0].update(proves=[f"{p} ## Keys"]), "task[1].criteria[0].checks[0]: 'proves'"),
    (lambda s, p: s.task["claims"][0].update(source={"path": p, "part": "x"}), "task[0].claims[0].source: 'path'"),
    (lambda s, p: s.spec["items"][0].update(source={"path": p, "part": "x"}), "plan.items[0].source: 'path'"),
    (lambda s, p: s.spec["sprints"][0].update(sources=[{"path": p}]), "sprint[0].sources[0]: 'path'"),
    (lambda s, p: s.task["changes"][0].update(home=["parse.py", p]), "task[0].changes[0]: 'home'"),
    (lambda s, p: s.task["changes"][0].update(wired_at=[f"{p} index_rows"]), "task[0].changes[0]: 'wired_at'"),
    (lambda s, p: s.index["changes"][0].update(dismiss=[{"path": p, "why": "x"}]), "task[1].changes[0].dismiss[0]: 'path'"),
    (lambda s, p: s.task["steps"][0].update(text=f"Obey `{p}`."), "task[0].steps[0]: 'text'"),
], ids=["check_reads", "proves", "claim_source", "item_source", "sources", "home", "wired_at", "dismiss", "rule_file"])
def test_each_field_that_names_a_file_is_tested(sample, change, where):
    path = ".claude/rules/ledger.md"
    change(sample, path)
    _one(sample.errors(), f"{where} names {path}, and {MISSING}")
    _write(sample.root, path)
    (sample.root / path).write_text("## Keys\n\nx\n\nindex_rows calls parse_rows\n", encoding="utf-8")
    assert sample.errors() == []


@pytest.mark.parametrize("change", [
    lambda s: s.task["changes"][0].update(wired_at=["none, the tests call it"]),
    lambda s: s.task["changes"][0].update(wired_at=["QZX-S01-02-01: Outputs/late.py index_rows"]),
    lambda s: s.index["changes"][0].update(kind="design", wired_at=["PressPlan src/later.py print_rows"]),
    lambda s: s.task["criteria"][0]["checks"][0].update(proves=["## Row Format", "parse.py", "Ledger.read"]),
    lambda s: s.index["criteria"][0]["checks"][0].update(reads=["none"], proves=["docs/index-notes.md"]),
    lambda s: s.task["steps"][0].update(text="Obey .claude/rules/*.md and docs/any.md."),
    lambda s: s.task["steps"][0]["reads"].append(_read("{plugin_root}/references/any.md")),
], ids=["no_wiring", "a_later_task_wires", "a_later_plan_wires", "parts", "none", "no_rule_file", "a_run_time_name"])
def test_a_text_that_names_no_missing_file_is_accepted(sample, change):
    outputs = sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"]
    outputs.append({"path": "Outputs/late.py", "action": "create"})
    sample.task["changes"][0]["wired_at"] = ["src/orchard/index.py index_rows"]
    change(sample)
    errors = [error for error in sample.errors() if "late.py" not in error]
    assert errors == []


def test_a_task_that_wires_a_name_must_write_the_file(sample):
    sample.task["changes"][0]["wired_at"] = ["QZX-S01-02-01 src/orchard/late.py index_rows"]
    _one(sample.errors(), "'wired_at' names src/orchard/late.py", MISSING)


@pytest.mark.parametrize("entry", ["src/orchard/index.py::index_rows", "src/orchard/index.py#index_rows", "src/orchard/index.py: index_rows", "index.py: index_rows", "QZX-S01-01-02",
                                   "QZX-S01-01-02 wires it", "QZX-S01-02-01 Outputs/report.md::Rows", "`QZX-S01-01-02`", "`QZX-S01-01-02`: `index.py` index_rows",
                                   "QZX-S01-01-02 (src/orchard/index.py index_rows)", "(src/orchard/index.py) index_rows", "{fact:wirer}"])
def test_each_form_of_a_caller_that_exists_is_accepted(sample, entry):
    sample.spec["facts"].append({"id": "wirer", "kind": "name", "value": "QZX-S01-01-02", "from": "assumption"})
    sample.task["changes"][0]["wired_at"] = [entry]
    assert sample.errors() == []


@pytest.mark.parametrize(("entry", "said"), [
    ("src/orchard/late.py::index_rows", f"'wired_at' names src/orchard/late.py, and {MISSING}"), ("src/orchard/late.py: index_rows", f"'wired_at' names src/orchard/late.py, and {MISSING}"),
    ("QZX-S01-01-09", "'wired_at' names QZX-S01-01-09, and the plan has no such task"), ("QZX-S01-01-09 wires it", "'wired_at' names QZX-S01-01-09, and the plan has no such task"),
    ("QZX-S01-01-09 src/orchard/index.py index_rows", "'wired_at' names QZX-S01-01-09, and the plan has no such task")])
def test_a_caller_that_does_not_exist_is_refused(sample, entry, said):
    sample.task["changes"][0]["wired_at"] = [entry]
    _one(sample.errors(), f"{AT}.changes[0]: {said}")


def test_a_design_can_name_a_task_of_a_later_plan(sample):
    sample.index["changes"][0].update(kind="design", wired_at=["ABC-S01-01-01"])
    assert sample.errors() == []
    sample.index["changes"][0]["wired_at"] = ["QZX-S01-01-09"]
    _one(sample.errors(), "'wired_at' names QZX-S01-01-09, and the plan has no such task")


@pytest.mark.parametrize("abbrev", ["qzx", "Q", "Q Z", "\u00c4B", 7, ["QZX"], {"x": 1}, None])
def test_an_abbreviation_of_a_wrong_form_ends_in_no_traceback(sample, abbrev):
    _defer(sample, "S01")
    spec = sample.merged()
    spec["abbrev"] = abbrev
    pf.derive(spec, sample.root, config=sample.config)
    pf.resolve(spec, sample.config, sample.root)
    assert any(error.startswith("plan") and "'abbrev'" in error for error in sp.lint_spec(spec, TEMPLATES, sample.root, config=sample.config))


def test_a_fact_in_a_path_is_read_as_its_value(sample):
    sample.spec["facts"].append({"id": "guide", "kind": "name", "value": "docs/orchard-guide.md", "from": "assumption"})
    sample.task["steps"][0]["reads"][0]["path"] = "{fact:guide}"
    assert sample.errors() == []
    sample.spec["facts"][1]["value"] = "docs/orchard-guides.md"
    _one(sample.errors(), "'path' names docs/orchard-guides.md")


def test_a_file_that_git_ignores_is_refused_and_a_tracked_one_is_not(sample):
    _write(sample.root, "build/rows.md", "builds/rows.md")
    sample.task["steps"][0]["reads"].append(_read("builds/rows.md"))
    assert sample.errors() == []
    sample.task["steps"][0]["reads"][1]["path"] = "build/rows.md"
    _one(sample.errors(), f"{AT}.steps[0].reads[1]: 'path' names build/rows.md, which git ignores")
    _git(sample.root, "add", "-f", "build/rows.md")
    assert sample.errors() == []


def test_a_file_of_a_repository_that_the_outer_one_ignores_is_accepted(vendored):
    (vendored.root / ".gitignore").write_text("vendor/\n", encoding="utf-8")
    _write(vendored.root, "vendor/press/docs/guide.md")
    vendored.task["steps"][0]["reads"].append(_read("vendor/press/docs/guide.md"))
    config = {"repos": [{"path": "vendor/press"}]}
    assert vendored.errors(config=config) == []
    vendored.task["steps"][0]["reads"][1]["path"] = "vendor/press/guide.md"
    _one(vendored.errors(config=config), "The nearest file of that name is vendor/press/docs/guide.md")


def test_a_project_that_ignores_its_planwise_folder_can_still_read_from_it(sample):
    _write(sample.root, "planwise/Design.md", "planwise/tmp/x.md")
    sample.task["steps"][0]["reads"].append(_read("planwise/Design.md"))
    (sample.root / ".gitignore").write_text("planwise/\n", encoding="utf-8")
    assert sample.errors() == []
    (sample.root / ".gitignore").write_text("planwise/tmp/\n", encoding="utf-8")
    sample.task["steps"][0]["reads"][1]["path"] = "planwise/tmp/x.md"
    _one(sample.errors(), "planwise/tmp/x.md, which git ignores")


@pytest.mark.parametrize("path", ["{outside}/rows.md", "/tmp/rows.md", "$TMPDIR/rows.md", "%TEMP%/rows.md", "$LOCALAPPDATA/Temp/rows.md"])
def test_a_file_in_a_temp_folder_is_refused(sample, path, monkeypatch):
    outside = sample.root.parent / "elsewhere"
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(sample.root.parent))
    _write(outside, "rows.md")
    sample.task["steps"][0]["reads"].append(_read(path.replace("{outside}", outside.as_posix())))
    _one(sample.errors(), "which lies in a temp folder")


@pytest.mark.parametrize(("name", "path", "ok"), [
    ("build/scratch/", "build/scratch/rows.md", True), ("$TMPDIR/orchard", "$TMPDIR/orchard/rows.md", True),
    ("build/scratch", "build/scratch-old/rows.md", False), ("build/scratch", "build/rows.md", False)])
def test_a_scratch_folder_of_the_task_covers_its_own_files_only(sample, name, path, ok):
    _write(sample.root, "build/scratch-old/rows.md", "build/rows.md")
    sample.task["takes"] = [{"kind": "scratch", "name": name, "freed_in": 2}]
    sample.task["steps"][0]["reads"].append(_read(path))
    errors = sample.errors()
    assert errors == [] if ok else len(errors) == 1 and "which git ignores" in errors[0]


def test_the_scratch_folder_of_another_task_covers_nothing(sample):
    sample.task["takes"] = [{"kind": "scratch", "name": "work/", "freed_in": 2}]
    sample.index["steps"][0]["reads"].append(_read("work/rows.md"))
    _one(sample.errors(), "task[1].steps[0].reads[1]: 'path' names work/rows.md")


@pytest.mark.parametrize(("value", "ok"), [("PASS", True), ("`PARTIAL`", True), ("pass", False), ("PASSED", False), ("PASS or FAIL", False)])
def test_an_only_if_value_that_the_earlier_task_cannot_write_is_refused(sample, value, ok):
    words = ("PASS: exit 0", "FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")
    sample.spec["facts"].append({"id": "marks", "kind": "words", "from": "assumption",
                                 "outcomes": [{"value": word, "then": "stop"} for word in words]})
    sample.task["outputs"][1]["holds"].append({"name": "Row Verdict", "kind": "status", "from": "step 1", "criterion": "C2"})
    sample.task["verdicts"] = [{"name": "Row Verdict", "words": "marks", "evidence": ["Row"], "recompute": "Read the row"}]
    sample.index["steps"][0]["reads"].append(_read("docs/parse-notes.md", part="the Row Verdict line", only_if=["PASS", value]))
    sample.index["criteria"][0]["outcomes"] = [{"value": "ordered", "then": "stop"}, {"value": "blocked", "then": "stop"}]
    sample.report["steps"][0]["reads"][0]["only_if"] = ["PASS", "FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL"]
    errors = sample.errors()
    if ok:
        assert errors == []
    else:
        _one(errors, f"'only_if' holds \"{value}\", which QZX-S01-01-01 cannot write", "PASS, FAIL, BLOCKED, UNCERTAIN, PARTIAL")


def test_a_task_that_has_started_is_not_tested_against_the_disk(sample):
    sample.task["steps"][0]["reads"].append(_read("docs/gone.md"))
    folder = sample.config["_plans_dir"] / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-01-ReadPath"
    folder.mkdir(parents=True)
    head = "# Recovery\n\n## Step Completion Status\n\n| Step | Task | Agent | Status |\n|---|---|---|---|\n"
    recovery = folder / "QZX-S01-01-Recovery.md"
    recovery.write_text(head + "| 1 | ParseRows | Sonnet | PENDING |\n", encoding="utf-8")
    _one(sample.errors(), "docs/gone.md")
    recovery.write_text(head + "| 1 | ParseRows | Sonnet | COMPLETE |\n", encoding="utf-8")
    assert sample.errors() == []
    sample.task["steps"][0]["reads"][1]["path"] = "gone.md"
    assert sample.errors() == []
    recovery.write_text(head + "| 1 | ParseRows | Sonnet | PENDING |\n", encoding="utf-8")
    assert "no file of the repository has this name" in sample.errors()[0]


# ---- verdicts

WORDS = ("PASS", "FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")


@pytest.fixture
def judged(sample):
    """The first task gives a verdict into its notes. `judged.marks` is the list of its words, and `judged.verdict` the entry."""
    sample.marks = {"id": "marks", "kind": "words", "from": "assumption", "outcomes": [{"value": word, "then": "stop"} for word in WORDS]}
    sample.spec["facts"].append(sample.marks)
    sample.task["outputs"][1]["holds"].append({"name": "Row Verdict", "kind": "status", "from": "step 1", "criterion": "C2"})
    sample.verdict = {"name": "Row Verdict", "words": "marks", "evidence": ["Row"], "recompute": "Count the bad rows again"}
    sample.task["verdicts"] = [sample.verdict]
    sample.task["criteria"][1]["outcomes"] = [{"value": word, "then": "stop"} for word in WORDS]
    sample.report["steps"][0]["reads"][0]["only_if"] = list(WORDS)
    return sample


def _lint(sample):
    return sp.lint_spec(sample.derived()[0], sp.DEFAULT_TEMPLATES, sample.root, config=sample.config)


def test_a_verdict_list_with_only_pass_and_fail_is_refused(judged):
    assert _lint(judged) == [] and judged.errors() == []
    judged.marks["outcomes"] = judged.marks["outcomes"][:2]
    errors = _lint(judged)
    assert len(errors) == 3 and all(f"'outcomes' lacks {word}, which each verdict owes" in e for word, e in zip(WORDS[2:], errors, strict=True))


@pytest.mark.parametrize("key", ["evidence", "recompute"])
def test_a_verdict_without_its_evidence_or_its_rule_is_refused(judged, key):
    del judged.verdict[key]
    _one(_lint(judged), f"'{key}'")


@pytest.mark.parametrize(("then", "ok"), [
    ("stop", True), ("stop, and ask the user", True), ("this task: repeat step 1", True), ("QZX-S01-01-01: repeat step 1", True),
    ("continue", False), ("stopping is right", False), ("this tasks", False), ("task QZX-S01-01-01", False), ("S01-01-01: repeat", False),
    ("QZX-S01-01: repeat", False), ("QZX-S01-01-01b: repeat", False)])
def test_what_happens_for_a_word_of_a_verdict_opens_with_who_acts(judged, then, ok):
    judged.marks["outcomes"][1]["then"] = then
    errors = [error for error in judged.errors() if "must open with" in error]
    if ok:
        assert errors == [] and judged.errors() == []
    else:
        _one(errors, "plan.facts[1].outcomes[1]: 'then' must open with a task id, `this task` or `stop`")


def test_a_word_list_that_no_verdict_uses_says_who_acts_too(judged):
    judged.marks["outcomes"][1]["then"] = "continue"
    del judged.task["verdicts"]
    judged.task["outputs"][1]["holds"].pop()
    del judged.report["steps"][0]["reads"][0]["only_if"]
    _one(judged.errors(), "plan.facts[1].outcomes[1]: 'then' must open with a task id, `this task` or `stop`", '"continue"')
    judged.marks["outcomes"][1]["then"] = "this task: continue"
    assert judged.errors() == []


@pytest.mark.parametrize(("recompute", "ok"), [
    ("python tools/count.py docs/parse-notes.md", True), ("grep -c 'the bad row' docs/parse-notes.md", True), ("make verify-rows", True),
    ("`awk '/bad/' docs/parse-notes.md`", True), ("LIMIT=2 ./count.sh", True), ("verify-rows docs", True), ("diff a b", True), ("count bad rows", False), ("recount", False), ("Count the bad rows again", False),
    ("count the bad rows of docs/parse-notes.md", False), ("recount bad rows once more", False), ("`FAIL` when a row is bad", False)])
def test_an_outcome_that_names_another_task_needs_a_command_or_a_second_judge(judged, recompute, ok):
    judged.marks["outcomes"][1]["then"] = "QZX-S01-02-01: report the bad rows"
    judged.verdict["recompute"] = recompute
    if ok:
        assert judged.errors() == []
    else:
        _one(judged.errors(), f"{AT}.verdicts[0]: an outcome sends the work to QZX-S01-02-01", "'recompute'", "'second'")
        judged.verdict["second"] = "QZX-S01-01-02"
        assert judged.errors() == [] and _lint(judged) == []


def test_an_outcome_of_the_criterion_that_judges_the_verdict_counts_too(judged):
    judged.task["criteria"][1]["outcomes"][1]["then"] = "QZX-S01-02-01: repair it"
    _one(judged.errors(), "sends the work to QZX-S01-02-01")


def _judging(judged):
    """The errors on what a second judge reads. A part that nobody promised is a fault of its own."""
    return [error for error in judged.errors() if "judges the same evidence" in error]


@pytest.mark.parametrize(("part", "ok"), [
    ("the Row Verdict line", False), (None, False), ("the Row Verdicts line", True), ("## Rows", True),
    ("all lines except the Row Verdict line", True), ("## Row Format", False), ("the Row column of ## Row Format", True)])
def test_the_second_judge_does_not_read_the_first_verdict(judged, part, ok):
    judged.verdict["second"] = "QZX-S01-01-02"
    judged.index["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "for": "The rows", **({"part": part} if part else {})})
    if ok:
        assert _judging(judged) == []
    else:
        _one(_judging(judged), "task[1].steps[0].reads[1]", "the verdict Row Verdict of QZX-S01-01-01", "judges the same evidence")
    judged.verdict["second"] = "QZX-S01-02-01"
    _one(_judging(judged), "session[1].task[0].steps[0].reads[0]")  # the report reads the section of the verdict
    judged.report["steps"][0]["reads"][0]["part"] = "## Cells"
    assert _judging(judged) == []


def test_the_part_of_a_verdict_can_have_another_name(judged):
    judged.task["outputs"][1]["holds"][1]["name"] = "Result"
    judged.verdict["second"] = "QZX-S01-01-02"
    read = {"path": "docs/parse-notes.md", "part": "the Result line", "for": "The rows"}
    judged.index["steps"][0]["reads"].append(read)
    _one(_judging(judged), "task[1].steps[0].reads[1]")
    read["part"] = "the Results of ## Cells"
    assert _judging(judged) == []


# ---- the lowest model of a repository

@pytest.mark.parametrize(("lowest", "agent", "ok"), [
    ("Sonnet", "Haiku", False), ("Opus", "Sonnet", False), ("Opus", "Haiku", False),
    ("Sonnet", "Sonnet", True), ("Sonnet", "Opus", True), ("Haiku", "Haiku", True), (None, "Haiku", True)])
def test_a_model_below_the_lowest_one_of_a_repository_is_refused_with_the_entry(vendored, lowest, agent, ok):
    vendored.spec["sprints"][0]["sessions"][0]["tasks"][0]["agent"] = agent
    entry = {"path": "vendor/press", **({"min_agent": lowest} if lowest else {})}
    errors = vendored.errors(config={"repos": [entry]})
    if ok:
        assert errors == []
    else:
        _one(errors, f"{AT}: 'agent' is {agent}", "docs/parse-notes.md", f"vendor/press asks for {lowest} or higher")


def test_an_entry_of_the_project_root_holds_for_each_task_that_writes_there(vendored):
    config = {"repos": [{"path": ".", "min_agent": "Sonnet"}, {"path": "vendor/press"}]}
    first, index = vendored.spec["sprints"][0]["sessions"][0]["tasks"]
    report = vendored.spec["sprints"][0]["sessions"][1]["tasks"][0]
    assert vendored.errors(config=config) == []
    report["agent"] = "Haiku"
    _one(vendored.errors(config=config), "sprint[0].session[1].task[0]: 'agent' is Haiku", "Outputs/report.md")
    report["agent"] = "Sonnet"
    first["agent"] = "Haiku"
    _one(vendored.errors(config=config), f"{AT}: 'agent' is Haiku", "src/orchard/parse.py")
    first["outputs"].pop(0)
    vendored.task["outputs"].pop(0)
    errors = vendored.errors(config=config)
    assert not [error for error in errors if "'agent'" in error]
    index["agent"] = "Haiku"
    assert [error.split(" is ")[0] for error in vendored.errors(config=config) if "'agent'" in error] == ["sprint[0].session[0].task[1]: 'agent'"]


def test_a_file_that_leaves_a_repository_counts_as_an_edit_there(vendored):
    outputs = vendored.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"]
    _write(vendored.root, "vendor/press/docs/old.md")
    vendored.spec["sprints"][0]["sessions"][0]["tasks"][1]["agent"] = "Haiku"
    outputs.append({"path": "docs/new.md", "action": "move", "moved_from": "vendor/press/docs/old.md"})
    errors = vendored.errors(config={"repos": [{"path": "vendor/press", "min_agent": "Sonnet"}]})
    _one([error for error in errors if "'agent'" in error], "task[1]: 'agent' is Haiku", "vendor/press/docs/old.md")


# ---- closed and missing receivers

ITEM = "---\nid: {number}\ntitle: Sort the rows\nstatus: {status}\n---\n\n# Sort the rows\n\n## Resolution\n\n{steps}\n"
HEAD = "| ID | Title | Priority | Status | Domain | Created | Blocks | Score | File |\n|---|---|---|---|---|---|---|---|---|\n"


class Backlog:
    """An invented backlog folder with one file per item, and the index with a row for each one."""

    def __init__(self, sample):
        folder = sample.root / "planwise" / "Backlog"
        (folder / "Archive").mkdir(parents=True)
        sample.config.update(_backlog_dir=folder, _archive_dir=folder / "Archive", _index_path=folder / "00-Index-Backlog.md")
        self.folder, self.rows = folder, []

    def add(self, number, status, *, archived=False, blocks="", steps="1. Sort them."):
        name = f"BB-{number:03d}-SortRows.md"
        text = ITEM.format(number=number, status=status, steps=steps)
        ((self.folder / "Archive" if archived else self.folder) / name).write_text(text, encoding="utf-8")
        self.rows = [row for row in self.rows if not row.startswith(f"| BB-{number:03d} ")]
        self.rows.append(f"| BB-{number:03d} | Sort the rows | P2 | {status} | docs | 2030-01-15 | {blocks} | 50 | [item]({name}) |\n")
        (self.folder / "00-Index-Backlog.md").write_text("# Backlog\n\n## Backlog Items\n\n" + HEAD + "".join(self.rows), encoding="utf-8")


@pytest.fixture
def backlog(sample):
    return Backlog(sample)


def _defer(sample, receiver):
    sample.spec["items"].append({"id": f"V{len(sample.spec['items'])}", "kind": "deferral", "statement": "Sort the rows", "owed_to": receiver, "owed_when": "exists docs/x.md"})


@pytest.mark.parametrize(("status", "archived", "ok"), [
    ("COMPLETE", False, False), ("COMPLETE", True, False), ("CLOSED", True, False), ("NOT_STARTED", False, True), ("IN_PROGRESS", False, True)])
def test_a_deferral_that_is_owed_to_a_closed_item_is_refused(sample, backlog, status, archived, ok):
    backlog.add(12, status, archived=archived)
    _defer(sample, "BB-012")
    if ok:
        assert sample.errors() == []
    else:
        _one(sample.errors(), "plan.items[2]: 'owed_to' names BB-012", f"has the status {status}")


def test_a_receiver_can_carry_the_name_of_its_file_or_a_remark(sample, backlog):
    backlog.add(12, "NOT_STARTED")
    for text in ("BB-012-SortRows", "BB-012: the sort", "BB-012, after the harvest"):
        _defer(sample, text)
    assert sample.errors() == []


@pytest.mark.parametrize("place", ["session", "task"])
def test_a_number_of_a_wrong_type_ends_in_no_traceback(sample, place):
    _defer(sample, "S01")
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][0]
    (session if place == "session" else session["tasks"][0])["number"] = [1]
    assert not [error for error in pf.resolve(spec, sample.config, sample.root) if "'owed_to'" in error], "a place without a number is not complete"


def test_a_name_of_another_kind_in_an_outcome_is_no_receiver(judged):
    judged.marks["outcomes"][1]["then"] = "stop, and empty the bucket AWS-S3"
    assert judged.errors() == []


@pytest.mark.parametrize("change", [
    lambda s: _defer(s, "BB-013"),
    lambda s: s.spec.update(resolves="BB-013 because its rows come with the parser"),
    lambda s: s.spec["facts"].append({"id": "marks", "kind": "words", "from": "assumption", "outcomes": [{"value": "bad", "then": "stop, and BB-013 takes it"}]}),
    lambda s: s.task["criteria"][0].update(outcomes=[{"value": "bad", "then": "stop, because BB-013 takes it"}]),
], ids=["owed_to", "resolves", "a_word", "a_criterion"])
def test_an_item_without_a_file_is_refused_in_each_field(sample, backlog, change):
    backlog.add(130, "NOT_STARTED")
    change(sample)
    _one(sample.errors(), "names BB-013", "no file")
    backlog.add(13, "NOT_STARTED")
    assert sample.errors() == []


def _resolved(sample):
    """The errors of `resolve` alone, because `derive` asks why the plan closes an item that no plan item names."""
    sample.hold_parts()
    return pf.resolve(sample.derived()[0], sample.config, sample.root)


@pytest.mark.parametrize(("text", "said"), [
    ("none", None), ("none, the user asked for it", None), ("BB-012, BB-014", "BB-014"), ("BB-012 (2 files)", None), ("BB-012 to BB-014", "each item"), ("BB-012 to 14", "each item"),
    ("BB-012, 14", "each item"), ("BB-012 - 2 files", None),
    ("the sort item", "no backlog item"), ("BB-0120", "BB-0120"), (["BB-012", "BB-014"], "BB-014")])
def test_the_items_that_a_plan_resolves_are_read_from_its_text(sample, backlog, text, said):
    backlog.add(12, "NOT_STARTED")
    backlog.add(14, "COMPLETE")
    sample.spec["resolves"] = text
    errors = _resolved(sample)
    assert errors == [] if said is None else errors and "'resolves'" in errors[0] and said in errors[0]


def test_a_decomposed_parent_with_an_open_sub_item_that_the_plan_leaves_out_is_refused(sample, backlog):
    backlog.add(10, "NOT_STARTED", steps="1. Close BB-011.\n2. Close BB-012.")
    backlog.add(11, "COMPLETE", archived=True, blocks="BB-010")
    backlog.add(12, "NOT_STARTED", blocks="BB-010")
    backlog.add(13, "NOT_STARTED", blocks="BB-010")  # no step of the parent names this one
    sample.spec["resolves"] = "BB-010"
    _one(_resolved(sample), "plan: 'resolves' names BB-010", "sub-item BB-012")
    sample.spec["resolves"] = "BB-010, BB-012"
    assert _resolved(sample) == []
    sample.spec["resolves"] = "BB-010"
    backlog.add(12, "COMPLETE", blocks="BB-010")
    assert _resolved(sample) == []


def _recovery(sample, plan, session, *statuses, abbrev="QZX", sprint="Sprint-01-LedgerCore"):
    folder = sample.config["_plans_dir"] / plan / sprint / session
    folder.mkdir(parents=True, exist_ok=True)
    head = "# Recovery\n\n## Step Completion Status\n\n| Step | Task | Agent | Status |\n|---|---|---|---|\n"
    rows = "".join(f"| {k} | Rows | Sonnet | {status} |\n" for k, status in enumerate(statuses, 1))
    (folder / f"{abbrev}-S01-01-Recovery.md").write_text(head + rows, encoding="utf-8")
    for k in range(1, len(statuses) + 1):
        (folder / f"{abbrev}-S01-01-{k:02d}-Sonnet-Rows.md").write_text("# Task\n", encoding="utf-8")


def _master(sample, plan, status, abbrev="CDP"):
    folder = sample.config["_plans_dir"] / plan
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{abbrev}-Master-Plan.md").write_text(f"# Plan\n\n**Status:** {status}\n", encoding="utf-8")


@pytest.mark.parametrize("name", ["CiderPress", "CDP", "CiderPress: its second sprint"])
def test_a_deferral_that_is_owed_to_a_plan_needs_one_that_is_open(sample, name):
    _defer(sample, name)
    _one(sample.errors(), "'owed_to' names CiderPress" if name != "CDP" else "'owed_to' names CDP", "no plan")
    _master(sample, "CiderPresses", "PLANNING", "CDQ")
    assert len(sample.errors()) == 1
    _master(sample, "CiderPress", "IN_PROGRESS")
    assert sample.errors() == []
    _master(sample, "CiderPress", "COMPLETE (2030-02-01)")
    _one(sample.errors(), "has the status COMPLETE")


def test_a_plan_with_one_open_half_is_open(sample):
    _master(sample, "CiderPress/Meta-CDP", "COMPLETE", "CDP-META")
    _master(sample, "CiderPress/Exec-CDP", "PLANNING")
    _defer(sample, "CDP")
    assert sample.errors() == []
    sample.spec["items"][-1]["owed_to"] = "CDP-META"
    _one(sample.errors(), "'owed_to' names CDP-META", "COMPLETE")


def test_a_sprint_or_a_task_of_another_plan_is_looked_up_in_its_folder(sample):
    _master(sample, "CiderPress", "IN_PROGRESS")
    _recovery(sample, "CiderPress", "Session-01-Press", "COMPLETE", "PENDING", abbrev="CDP", sprint="Sprint-01-Press")
    for name, said in (("CDP-S01", None), ("CDP-S01-01", None), ("CDP-S01-01-02", None), ("CDP-S01-01-01", "complete"), ("CDP-S02", "no such")):
        sample.spec["items"] = sample.spec["items"][:2]
        _defer(sample, name)
        errors = sample.errors()
        assert errors == [] if said is None else len(errors) == 1 and said in errors[0], (name, errors)


def test_a_sprint_or_a_session_of_the_plan_receives_work_until_its_tasks_are_complete(sample):
    for name in ("S01-02", "QZX-S01-02", "S01"):
        _defer(sample, name)
    assert sample.errors() == []
    _defer(sample, "S02")
    _one(sample.errors(), "'owed_to' names S02", "no such sprint")
    sample.spec["items"].pop()
    _recovery(sample, "OrchardLedger", "Session-02-WriteReport", "COMPLETE")
    errors = sample.errors()
    assert len(errors) == 2 and "S01-02, and each of its tasks is complete" in errors[0] and "QZX-S01-02, and" in errors[1]


def test_the_recovery_files_that_a_renamed_sprint_left_behind_do_not_count(sample):
    _defer(sample, "S01-02")
    _recovery(sample, "OrchardLedger", "Session-02-WriteReport", "COMPLETE", sprint="Sprint-01-OldName")
    _one(sample.errors(), "S01-02, and each of its tasks is complete")
    _recovery(sample, "OrchardLedger", "Session-02-WriteReport", "PENDING")  # the folder with the name of today
    assert sample.errors() == []


def test_the_outputs_of_a_renamed_session_must_move_with_it(sample):
    plan = sample.config["_plans_dir"] / "OrchardLedger"
    old, new = (plan / sprint / "Session-01-ReadPath" / "Outputs" for sprint in ("Sprint-01-OldName", "Sprint-01-LedgerCore"))
    for folder in (old, new):
        folder.mkdir(parents=True)
        (folder / ".gitkeep").write_text("", encoding="utf-8")
    assert sample.errors() == []
    (old / "rows").mkdir()
    (old / "rows" / "a.md").write_text("a\n", encoding="utf-8")
    _one(sample.errors(), "sprint[0].session[0]: 1 output(s) of this session, such as rows/a.md", "Sprint-01-OldName/Session-01-ReadPath/Outputs/", "Sprint-01-LedgerCore/Session-01-ReadPath/ now")
    (new / "rows").mkdir()
    (new / "rows" / "a.md").write_text("a, and more\n", encoding="utf-8")
    assert sample.errors() == []


@pytest.mark.parametrize(("status", "changed"), [("PENDING", False), ("IN_PROGRESS", True), ("COMPLETE", True)])
def test_an_answer_about_a_text_that_the_plan_took_away_stays(sample, status, changed):
    """Task 2 edits the notes, so the section of an answer can be gone once the task has started."""
    _recovery(sample, "OrchardLedger", "Session-01-ReadPath", "COMPLETE", status)
    spec, _errors = sample.derived()
    assert sp._plan_changed("docs/index-notes.md ## Gone", spec, sample.config, sample.root) is changed
    assert not sp._plan_changed("docs/orchard-guide.md ## Gone", spec, sample.config, sample.root)
    assert not sp._plan_changed("steps[4]", spec, sample.config, sample.root)


def test_an_outcome_sends_no_work_to_a_missing_or_a_completed_task(judged):
    judged.verdict["recompute"] = "python tools/count.py"
    judged.marks["outcomes"][1]["then"] = "QZX-S01-01-04: repair it"
    _one(judged.errors(), "plan.facts[1].outcomes[1]: 'then' names QZX-S01-01-04", "no such task")
    judged.marks["outcomes"][1]["then"] = "QZX-S01-02-01: report it"
    assert judged.errors() == []
    _recovery(judged, "OrchardLedger", "Session-02-WriteReport", "COMPLETE")
    _one(judged.errors(), "'then' names QZX-S01-02-01, and it is complete")
    _recovery(judged, "OrchardLedger", "Session-01-ReadPath", "COMPLETE", "PENDING")
    assert judged.errors() == []  # the task that gives the verdict is complete, so its outcomes sent their work


def test_without_a_backlog_folder_the_rule_tests_no_item_and_says_so(sample):
    _defer(sample, "BB-012")
    notes = []
    assert sample.errors(notes) == []
    assert any("BB-012" in note and "backlog folder" in note for note in notes)


def test_the_list_of_an_old_plan_with_a_new_session_is_not_tested(sample, backlog):
    backlog.add(12, "COMPLETE")
    spec = sample.merged()
    session = spec["sprints"][0]["sessions"][1]
    spec["resolves"] = "BB-012"
    spec["spec_version"], session["spec_version"] = 1, 2
    errors = pf.derive(spec, sample.root, config=sample.config) + pf.resolve(spec, sample.config, sample.root)
    assert not [error for error in errors if "resolves" in error]
    spec["spec_version"] = 2
    assert [error for error in pf.resolve(spec, sample.config, sample.root) if "'resolves' names BB-012" in error]


# ---- a spec with a missing or a wrong value

def _places(value, at=()):
    """The path of each key that opens an id, a kind, a command or a number."""
    if isinstance(value, dict):
        yield from ((*at, key) for key in value if key in ("abbrev", "number", "kind", "command"))
    for key, below in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield from _places(below, (*at, key))


def test_no_rule_ends_in_a_traceback_on_a_missing_or_a_wrong_value(sample):
    """The author sees the errors of the rules together with those of the lint, so no rule may stop on a value that the lint refuses."""
    sample.task["criteria"][1]["outcomes"] = [{"value": "met", "then": "stop"}, {"value": "blocked", "then": "QZX-S01-02-01: report it"}]
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [{"id": "A1", "before": "QZX-S01-01-01", "hands": "docs/parse-notes.md", "outcomes": [
        {"value": "good", "allows": "yes", "then": "this task: start"}, {"value": "bad", "allows": "no", "then": "QZX-S01-02-01: report it"}]}]
    sample.report["effects"] = [{"step": 1, "kind": "paid", "target": "the rows", "approval": "A1", "before": ["rehearsal: step 1"]}]
    sample.report["steps"][0]["runs"] = [{"command": "cp Outputs/report.md docs/rows.md"}]
    sample.hold_parts()
    clean = sample.merged()
    places = list(_places(clean))
    assert {place[-1] for place in places} == {"abbrev", "number", "kind", "command"} and len(places) > 25
    for *above, key in places:
        for value in ("gone", []):
            spec = copy.deepcopy(clean)
            row = spec
            for name in above:
                row = row[name]
            row[key] = value
            if value == "gone":
                del row[key]
            try:
                pf.derive(spec, sample.root, config=sample.config)
                pf.resolve(spec, sample.config, sample.root)
            except Exception as exc:
                raise AssertionError(f"{'.'.join(map(str, above))}.{key} is {value}") from exc
