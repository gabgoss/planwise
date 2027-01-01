"""Tests for scripts/scaffold_plan.py: one known-good and one known-bad case per gate."""

import copy
import json
import random
import re
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import config_loader
import generate_plans_index as gpi
import lint_plan_strategy as lps
import markdown_parser
import plan_fields as pf
import plan_questions as pq
import plan_register
import scaffold_plan as sp
import scaffold_render as sr
import token_saver_derived as tsd
import token_saver_scan as tss
import token_saver_writeback as tsw
from simulated_error import simulated_errors

TEMPLATES = sp.DEFAULT_TEMPLATES
VERSION_1_NOTE = "NOTE: the spec is read as version 1, so no rule of version 2 runs on its plan"


def _task(number, name, agent, deps, outputs, rc_path="src/orchard/ledger.py"):
    return {
        "number": number, "name": name, "title": f"Step {number} of the ledger", "agent": agent, "estimate_k": 20 + number,
        "depends_on": deps, "outputs": outputs,
        "required_context": [{"priority": 1, "path": rc_path, "kib": 4.0, "tokens_k": 1.5, "purpose": "the module"}],
    }


def make_spec():
    """Invented sample vocabulary: one sprint, two sessions, two tasks each."""
    return {
        "plan_name": "OrchardLedger", "abbrev": "QZX", "created": "2030-01-15",
        "ordering": "Sprint one only", "resolves": "none",
        "dependencies": [{"dependency": "Ledger schema", "required_for": "first session", "status": "Resolved"}],
        "decisions": [{"id": "D1", "decision": "Keep the ledger flat", "rationale": "One writer"}],
        "sprints": [{
            "number": 1, "name": "LedgerCore", "purpose": "Build the ledger core",
            "sessions": [
                {"number": 1, "name": "ReadPath", "objective": "Read the ledger", "mode": "DELEGATED",
                 "prerequisite": "None (first session)",
                 "tasks": [_task(1, "ParseRows", "Sonnet", [], ["src/orchard/parse.py", "Outputs/QZX-parse.md"]),
                           _task(2, "IndexRows", "Opus", [1], ["src/orchard/index.py"])]},
                {"number": 2, "name": "WritePath", "objective": "Write the ledger", "mode": "DIRECT",
                 "prerequisite": "The read path session",
                 "tasks": [_task(1, "WriteRows", "Sonnet", [], ["src/orchard/write.py"]),
                           _task(2, "VerifyRows", "Sonnet", [1], ["Outputs/QZX-verify.md"])]},
            ],
        }],
    }


def make_spec_2():
    """A correct spec of version 2 in the same invented vocabulary: one sprint, one session, two tasks."""
    parse = {
        "number": 1, "name": "ParseRows", "title": "Read the ledger file into rows", "agent": "Sonnet",
        "agent_reason": "One new module with a fixed design",
        "outputs": [
            {"path": "src/orchard/parse.py", "action": "create", "adds_bytes": "90 lines"},
            {"path": "docs/parse-notes.md", "action": "create", "adds_bytes": "30 lines",
             "holds": [{"name": "## Row Format", "from": "step 1", "criterion": "C2"}]}],
        "steps": [
            {"number": 1, "text": "Write the parser and its notes.",
             "reads": [{"path": "docs/orchard-guide.md", "part": "## Ledger", "for": "The row format"}]},
            {"text": "Run the checks.", "checks": ["C1", "C2.1"], "if_fails": "Keep the module and report the failing case"}],
        "criteria": [
            {"id": "C1", "text": "The parser reads a row of three cells.",
             "checks": [{"command": "python -m pytest tests/test_parse.py", "expect": ["exit 0"], "fails_on": "today",
                         "proves": ["src/orchard/parse.py"]}]},
            {"id": "C2", "text": "The notes explain the row format.",
             "checks": [{"id": "C2.1", "command": "grep -c '^## Row Format' docs/parse-notes.md", "expect": ["= 1"],
                         "literal_from": ["## Row Format"], "passes_on": "## Row Format",
                         "expect_from": "docs/orchard-guide.md ## Ledger", "fails_on": "today"}]}],
        "claims": [{"kind": "absence", "statement": "No module reads the ledger file today.",
                    "command": "grep -rlc ledger src", "counted": "12 modules below src"}],
        "changes": [{"kind": "add", "new": "parse_rows(text)", "home": ["parse.py"], "step": 1, "criterion": "C1",
                     "wired_at": ["src/orchard/index.py index_rows"],
                     "cases": [{"given": "a | b | c", "kind": "works", "result": "one row", "test": "test_parse.py::test_row"},
                               {"given": "a | b", "kind": "fails", "result": "ValueError", "test": "test_parse.py::test_short"}]}],
    }
    index = {
        "number": 2, "name": "IndexRows", "title": "Find a row by its key", "agent": "Opus",
        "agent_reason": "The key order is still open",
        "depends_on": [{"task": "QZX-S01-01-01", "why": "The parser must return rows"}],
        "outputs": [{"path": "docs/index-notes.md", "action": "edit", "adds_bytes": 400, "size_from": "{fact:row_size}",
                     "holds": [{"name": "## Key Order", "from": "step 1"}]}],
        "steps": [{"number": 1, "text": "Describe the key order.",
                   "reads": [{"path": "docs/index-notes.md", "part": "## Keys", "for": "The place of the new part"}]}],
        "criteria": [{"text": "The notes state the key order.",
                      "checks": [{"method": "Read the new part", "reads": ["docs/index-notes.md"],
                                  "expect": ["seen \"an order\""], "fails_on": "today"}]}],
        "changes": [{"kind": "change text", "old": "Keys are sorted.", "new": "Keys keep the file order.", "search": "sorted"}],
    }
    return {
        "spec_version": 2, "plan_name": "OrchardLedger", "abbrev": "QZX", "created": "2030-01-15",
        "ordering": "Sprint one only", "design": "none because the guide states each rule",
        "items": [
            {"id": "D1", "kind": "decision", "statement": "The ledger stays flat.", "reason": "One writer",
             "reason_from": "own judgment", "tasks": ["QZX-S01-01-01"]},
            {"id": "R1", "kind": "rule", "statement": "No module writes the ledger.",
             "check": {"command": "grep -rc 'open(.*w' src", "expect": ["= 0"], "fails_on": "open(p, 'w')", "fails_with": "1"}}],
        "facts": [{"id": "row_size", "kind": "measured", "command": "wc -c docs/index-notes.md",
                   "counted": "The bytes of the notes before the work"}],
        "sprints": [{
            "number": 1, "name": "LedgerCore", "purpose": "Build the ledger core",
            "sessions": [{"number": 1, "name": "ReadPath", "objective": "Read the ledger", "tasks": [parse, index]}]}],
    }


@pytest.fixture(scope="module")
def rendered():
    files, _rec = sp.render_all(make_spec(), TEMPLATES)
    return files


def _write(tmp_path, files, name="plan"):
    out = tmp_path / name
    sp.write_tree(files, out)
    return out


def _walk(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


# ---- FILL invariant

def test_fill_invariant_clean_render(rendered):
    for rel, text in rendered.items():
        if rel.endswith(".md"):
            assert sp.unmasked_braces(text) == [], rel


def test_run_time_placeholders_render_literal(rendered):
    """The run fills these names at dispatch, so the author gets no marker for them."""
    marker = re.compile(r"<!-- FILL: \{(census:[^}]*|plugin_root)\} -->")
    for rel, text in rendered.items():
        if rel.endswith(".md"):
            assert marker.findall(text) == [], rel
    sprint = [text for rel, text in rendered.items() if sp.file_kind(rel) == "sprint"]
    orchestrations = [text for rel, text in rendered.items() if sp.file_kind(rel) == "orchestration"]
    assert (len(sprint), len(orchestrations)) == (1, 2)
    assert "{census:<Name>}" in sprint[0]
    for text in orchestrations:
        assert "{plugin_root}" in text
        assert "{census:<name>}" in text
    assert sp.unmasked_braces("run `{plugin_root}/x` with {census:n}\n") == []


def test_task_cell_starts_with_the_name_the_write_back_reads(rendered):
    """Each Orchestration and Sprint Plan task row names the file's name segment before the title."""
    sprint = next(text for rel, text in rendered.items() if sp.file_kind(rel) == "sprint")
    checked = 0
    for rel in rendered:
        if sp.file_kind(rel) != "task":
            continue
        stem = Path(rel).stem
        number, name = int(stem.split("-")[3]), stem.split("-")[-1]
        orch = next(text for r, text in rendered.items()
                    if sp.file_kind(r) == "orchestration" and Path(r).parent == Path(rel).parent)
        row = f"| {number} | {name}: Step {number} of the ledger |"
        assert row in orch, (rel, row)
        assert row in sprint, (rel, row)
        checked += 1
    assert checked == 4


def test_every_task_file_carries_a_self_row_seeded_at_its_own_size(rendered):
    """The self row names the file by its bare name, takes the next priority, and states the file's bytes."""
    checked = 0
    for rel, text in rendered.items():
        if sp.file_kind(rel) != "task":
            continue
        row = re.search(rf"^\| 2 \| `{re.escape(Path(rel).name)}` \| ([\d,.]+) \| ~([\d.]+)K \| READ \| this task file", text, re.MULTILINE)
        assert row, rel
        size = len(text.encode("utf-8"))
        assert row.group(1) == sp._fmt_kib(size), (rel, size)
        tokens = sp.estimate_tokens(size, "opus" if "-Opus-" in rel else "sonnet", sp.content_class_for(Path("x.md"))[1])
        assert f"~{row.group(2)}K" == sp._fmt_k(tokens), (rel, size)
        # The subtotal's reads term counts the self row beside the spec row (1.5K).
        sub = next(ln for ln in text.split("\n") if ln.startswith("**Context subtotal:**"))
        assert f"~{1.5 + float(row.group(2)):.1f}K" in sub, (rel, sub)
        checked += 1
    assert checked == 4


def test_a_template_without_a_self_row_renders_none(tmp_path):
    shutil.copytree(TEMPLATES, tmp_path / "t")
    path = tmp_path / "t" / "task-file.md"
    text = path.read_text(encoding="utf-8")
    kept = [ln for ln in text.split("\n") if not (ln.startswith("|") and "self row" in ln)]
    assert len(kept) == len(text.split("\n")) - 1  # the control: one example row went
    path.write_text("\n".join(kept), encoding="utf-8")
    files, _ = sp.render_all(make_spec(), tmp_path / "t")
    task = next(t for rel, t in files.items() if sp.file_kind(rel) == "task")
    assert "this task file" not in task


def test_fill_invariant_fires_on_known_bad_line():
    assert sp.unmasked_braces("plain {leaked} text\n") == ["leaked"]
    assert sp.unmasked_braces("ok <!-- FILL: {fine} --> text\n") == []


def test_rendered_task_carries_the_verdict_contract(rendered):
    tasks = {rel: text for rel, text in rendered.items()
             if re.search(r"-S\d{2}-\d{2}-\d{2}-(Sonnet|Opus|Haiku)-", rel)}
    assert len(tasks) == 4
    for rel, text in tasks.items():
        section = text.split("## Verification Commands", 1)[1].split("\n## ", 1)[0]
        for needle in ("[UNCERTAIN]", "count-equality", "never PASS"):
            assert needle in section, (rel, needle)


# ---- lint-spec

def test_lint_good_spec_is_clean():
    assert sp.lint_spec(make_spec(), TEMPLATES) == []


def test_lint_quotes_a_prose_required_context_row():
    spec = make_spec()
    prose = "the ledger parser and its helpers"
    spec["sprints"][0]["sessions"][0]["tasks"][0]["required_context"][0]["path"] = prose
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "prose, not a path" in errors[0]
    assert json.dumps(spec["sprints"][0]["sessions"][0]["tasks"][0]["required_context"][0]) in errors[0]


def test_lint_rejects_missing_field_bad_agent_and_heading_keys():
    spec = make_spec()
    tasks = spec["sprints"][0]["sessions"][1]["tasks"]
    del tasks[0]["title"]
    tasks[1]["agent"] = "Mini"
    spec["extra_sections"] = ["Ledger Notes"]
    spec["optional_sections"] = ["Risk Mitigation"]
    errors = "\n".join(sp.lint_spec(spec, TEMPLATES))
    assert "missing required key 'title'" in errors
    assert "'agent' must be Opus, Sonnet or Haiku" in errors
    assert "unknown key 'extra_sections'" in errors
    assert '"Risk Mitigation" is not an OPTIONAL section' in errors


def test_lint_rejects_a_title_that_repeats_the_task_name():
    spec = make_spec()
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    assert task["name"] == "ParseRows"
    task["title"] = "ParseRows: Step 1 of the ledger"
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "'title' repeats the task name" in errors[0]
    for title in ("Parse the ParseRows input", "IndexRows: hand-off"):
        task["title"] = title
        assert sp.lint_spec(spec, TEMPLATES) == [], title


def test_cli_lint_exit_codes(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(make_spec()), encoding="utf-8")
    bad_spec = make_spec()
    bad_spec["sprints"][0]["sessions"][0]["tasks"][1]["required_context"][0]["path"] = "Grep output of the ledger"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(bad_spec), encoding="utf-8")
    assert sp.main(["lint-spec", "--spec", str(good)]) == 0
    assert sp.main(["lint-spec", "--spec", str(bad)]) == 1


# ---- the `repos` list of the project config

GOOD_REPO = {
    "path": "tools/press", "rules": ["docs/press.md#Naming"], "min_agent": "Sonnet", "public": False,
    "forbids": ["npm publish"], "paid": ["tools/press/quote.py"], "ships": ["tools/press/dist/**"], "sweep": "",
    "generated": [{"from": ["parts/*.md"], "writes": ["index.md"], "command": "python press.py", "check": "python press.py --check"}],
    "gates": [{"kind": "lint", "paths": ["**/*.py"], "command": "ruff check {path}", "expect": ["exit 0"],
               "fails_on": "import os,sys", "fails_with": "E401", "version": "ruff --version"}],
    "reload": [{"paths": ["agents/*.md"], "how": "start a new session"}],
}


def _repo_errors(entry):
    errors = []
    sp._lint_repos({"repos": [entry]}, errors)
    return errors


def _repo_with(key, part=None, **changes):
    """GOOD_REPO with one value changed, or one key dropped when `part` names it."""
    entry = copy.deepcopy(GOOD_REPO)
    row = entry[key][0]
    row.update(changes)
    row.pop(part, None)
    return entry


def test_repos_refuses_a_generated_entry_that_names_no_written_file():
    assert _repo_errors(_repo_with("generated", "writes")) == [
        "config.repos[0].generated[0]: missing required key 'writes'"]


def test_repos_refuses_a_reload_entry_that_says_not_how():
    assert _repo_errors(_repo_with("reload", "how")) == ["config.repos[0].reload[0]: missing required key 'how'"]


@pytest.mark.parametrize("key,part", [("generated", "from"), ("generated", "command"), ("reload", "paths"), ("gates", "kind")])
def test_repos_refuses_each_other_missing_part(key, part):
    assert _repo_errors(_repo_with(key, part)) == [f"config.repos[0].{key}[0]: missing required key '{part}'"]
    assert _repo_errors(_repo_with(key, **{part: None})) == [f"config.repos[0].{key}[0]: missing required key '{part}'"]


def test_repos_accepts_a_full_entry_a_short_one_and_no_list():
    assert _repo_errors(GOOD_REPO) == []
    assert _repo_errors({"path": "."}) == []
    for config in (None, {}, {"repos": None}, {"repos": []}):
        errors = []
        sp._lint_repos(config, errors)
        assert errors == [], config


@pytest.mark.parametrize("entry,where", [
    (dict(GOOD_REPO, owner="x"), "config.repos[0]: unknown key 'owner'"),
    (_repo_with("generated", output="x"), "config.repos[0].generated[0]: unknown key 'output'"),
    (_repo_with("gates", cmd="x"), "config.repos[0].gates[0]: unknown key 'cmd'"),
    (_repo_with("reload", when="x"), "config.repos[0].reload[0]: unknown key 'when'"),
], ids=["entry", "generated", "gates", "reload"])
def test_repos_refuses_an_unknown_key_at_each_level(entry, where):
    errors = _repo_errors(entry)
    assert len(errors) == 1 and errors[0].startswith(where), errors


@pytest.mark.parametrize("entry,where", [
    ({"rules": []}, "config.repos[0]: missing required key 'path'"),
    ("tools/press", "config.repos[0]: expected an object"),
    (dict(GOOD_REPO, path=""), "config.repos[0]: 'path' must be"),
    (dict(GOOD_REPO, min_agent="Mini"), "config.repos[0]: 'min_agent' must be Opus, Sonnet or Haiku"),
    (dict(GOOD_REPO, public="yes"), "config.repos[0]: 'public' must be true or false"),
    (dict(GOOD_REPO, forbids="npm publish"), "config.repos[0]: 'forbids' must be a list"),
    (dict(GOOD_REPO, gates={"kind": "lint"}), "config.repos[0]: 'gates' must be a list"),
    (_repo_with("gates", kind="style"), "config.repos[0].gates[0]: 'kind' must be lint, test or other"),
    (_repo_with("generated", writes=[]), "config.repos[0].generated[0]: 'writes' must be a non-empty list"),
    (_repo_with("reload", how=" "), "config.repos[0].reload[0]: 'how' must be"),
])
def test_repos_refuses_a_wrong_value_with_its_field(entry, where):
    errors = _repo_errors(entry)
    assert len(errors) == 1 and errors[0].startswith(where), errors


def test_repos_that_is_no_list_is_refused():
    errors = []
    sp._lint_repos({"repos": {"path": "."}}, errors)
    assert len(errors) == 1 and errors[0].startswith("config: 'repos' must be a list")


# ---- the version of a spec, and the schema of version 2

TASK_1 = ("sprints", 0, "sessions", 0, "tasks", 0)
TASK_2 = (*TASK_1[:-1], 1)
GONE = object()


def _sampled(line=GONE):
    """The two fields of a check that searches a text: its writer, and a line of correct output."""
    return {"literal_from": ["step 1"], **({} if line is GONE else {"passes_on": line})}


def _spec_2_with(path, value=GONE):
    """The correct sample with one value changed, or one key dropped."""
    spec = make_spec_2()
    *above, last = path
    owner = spec
    for part in above:
        owner = owner[part]
    if value is GONE:
        del owner[last]
    else:
        owner[last] = value
    return spec


def _task_error(k, text):
    return f"sprint[0].session[0].task[{k}]{text}"


def test_lint_good_spec_of_version_2_is_clean():
    notes = []
    assert sp.lint_spec(make_spec_2(), TEMPLATES, notes=notes) == []
    assert notes == []


def _completed(spec, root=None, **more):
    """The errors of `derive` and then of the lint, the order in which the build calls them. The spec holds the computed values after it."""
    return pf.derive(spec, root) + sp.lint_spec(spec, TEMPLATES, root, **more)


def test_the_correct_sample_gives_no_error_behind_derive():
    spec, notes = make_spec_2(), []
    assert _completed(spec, notes=notes) == [] and notes == []
    assert [check["kind"] for task in sp._plan_tasks(spec) for row in task["criteria"] for check in row["checks"]] == ["work"] * 3


@pytest.mark.parametrize(("path", "value"), [
    ((*TASK_1, "criteria", 0, "checks", 0, "kind"), "work"), ((*TASK_1, "criteria", 0, "checks", 0, "because"), {"tool": "x"}),
    ((*TASK_1, "changes", 0, "because"), {"step": "x"}), ((*TASK_1, "outputs", 1, "holds", 0, "because"), {"criterion": "x"}),
    ((*TASK_1, "takes", 0, "cause"), "paid"), ((*TASK_1, "takes", 0, "because"), {"freed_in": "x"}),
    (("items", 0, "because"), {"scope": "x"}), (("dependencies", 0, "because"), {"tasks": "x"}),
])
def test_a_key_that_only_the_build_writes_passes_in_its_own_kind_of_object(path, value):
    def spec_with(path, value):
        spec = make_spec_2()
        spec["sprints"][0]["sessions"][0]["tasks"][0]["takes"] = [{"kind": "port", "name": "8080", "freed_in": 1}]
        spec["dependencies"] = [dict(PRESS)]
        owner = spec
        for part in path[:-1]:
            owner = owner[part]
        owner[path[-1]] = value
        return spec
    assert sp.lint_spec(spec_with(path, value), TEMPLATES) == []
    for other in ((*TASK_1, "steps", 0, path[-1]), (*TASK_1, "criteria", 0, path[-1])):
        _only(sp.lint_spec(spec_with(other, value), TEMPLATES), _task_error(0, f".{other[6]}[0]: unknown key '{path[-1]}'"))


def test_the_list_of_computed_keys_names_no_key_of_the_table():
    for kind, keys in sp.COMPUTED.items():
        assert not set(keys) & set(sp.SCHEMA_2[kind]), kind


PRESS = {"plan": "ABC", "artifact": "docs/orchard-guide.md", "needs": "the guide states the row format",
         "command": "grep -c '^## Ledger' docs/orchard-guide.md", "expect": ["= 1"]}


def _depends(notes=None, spec=None, **keys):
    """The errors of the sample with one dependency on another plan, in which these keys changed. GONE drops a key."""
    spec = spec or make_spec_2()
    spec["dependencies"] = [{key: value for key, value in {**PRESS, **keys}.items() if value is not GONE}]
    return sp.lint_spec(spec, TEMPLATES, notes=notes)


def test_a_dependency_with_a_status_word_and_no_command_is_refused():
    assert _depends() == []
    errors = _depends(status="pending", needs=GONE, command=GONE, expect=GONE)
    assert [e.partition(": ")[0] for e in errors] == ["plan.dependencies[0]"] * 4
    assert "key 'status' belongs to version 1; version 2 takes `needs` with `command`" in errors[0]
    for key in ("plan", "artifact", "needs", "command", "expect"):
        _only(_depends(**{key: GONE}), f"plan.dependencies[0]: missing required key '{key}'")


@pytest.mark.parametrize(("expect", "ok"), [
    (["= 1"], True), (["exit 0", 'has "Ledger"'], True), (["empty"], True), (["pending"], False), (["= 1", "the guide is ready"], False), (['seen "a guide"'], False)])
def test_the_state_of_a_dependency_has_a_form_that_a_command_can_meet(expect, ok):
    errors = _depends(expect=expect)
    if ok:
        assert errors == []
    else:
        _only(errors, "plan.dependencies[0]: 'expect' must hold entries such as")


@pytest.mark.parametrize(("task", "ok"), [
    ("QZX-S01-01-01", True), ("QZX-S01-01-02", True), ("QZX-S01-01-03", False), ("QZX-S02-01-01", False), ("QZX-S01-01", False),
    ("ABC-S01-01-01", False), ("the parser task", False)])
def test_a_dependency_names_only_tasks_that_exist(task, ok):
    errors = _depends(tasks=["QZX-S01-01-01", task])
    if ok:
        assert errors == []
    else:
        _only(errors, f"plan.dependencies[0]: 'tasks' names {task}, which is no task of this plan")


def test_a_dependency_may_name_a_task_that_stands_on_the_disk_only(shelf):
    folder = shelf.plans / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-02-Old"
    folder.mkdir(parents=True)
    (folder / "QZX-S01-02-04-Sonnet-Old.md").write_text("x", encoding="utf-8")
    spec = make_spec_2()
    for name, ok in (("QZX-S01-02-04", True), ("QZX-S01-02-05", False)):
        spec["dependencies"] = [dict(PRESS, tasks=[name])]
        errors = [e for e in _lint_shelf(shelf, spec) if "'tasks' names" in e]
        assert (errors == []) is ok, errors


@pytest.mark.parametrize(("needs", "asks"), [
    ("the guide exists and holds the row format", True), ("the guide exists, the format is fixed", True), ("It is merged AND released", True),
    ("the guide states the row format", False), ("it holds 1,200 rows", False), ("the standard is in place", False),
    ("the heading `Rows and Keys` stands", False), ('it says "ready, set"', False)])
def test_two_joined_states_give_a_note_and_no_error(needs, asks):
    notes = []
    assert _depends(notes, needs=needs) == []
    assert (len(notes) == 1 and "plan.dependencies[0]: 'needs'" in notes[0] and "one entry for each state" in notes[0]) if asks else notes == [], notes


def _new_session(spec, *facts, items=()):
    """An old plan with a new session of version 2, as the build merges it: the facts and items of the session stand in the plan."""
    late = {**copy.deepcopy(spec["sprints"][0]["sessions"][0]), "number": 3, "spec_version": 2}
    late["tasks"][1]["depends_on"] = [{"task": "QZX-S01-03-01", "why": "The parser"}]
    late["tasks"][1]["outputs"][0]["size_from"] = "{fact:S01-03.row_size}"
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    old["facts"] = [dict(spec["facts"][0], id="S01-03.row_size"), *facts]
    old["items"] = [dict(spec["items"][0], id="S01-03.D1", tasks=["QZX-S01-03-01"]), *items]
    return old


def test_the_facts_and_items_of_a_new_session_stand_in_an_old_plan():
    assert _completed(_new_session(make_spec_2())) == []
    row = {"id": "S01-03.limit", "kind": "value", "value": 4, "from": "assumption"}
    assert _completed(_new_session(make_spec_2(), row)) == []
    slot = {"id": "S01-03.R1", "kind": "rule", "statement": "x", "check": {
        "command": "wc -l {name}", "expect": ["= 0"], "fails_on": "x", "fails_with": "1"}}
    for errors, said in (
        (_completed(_new_session(make_spec_2(), dict(row, colour="red"))), "plan.facts[1]: unknown key 'colour'"),
        (_completed(_new_session(make_spec_2(), dict(row, id="limit"))), "plan.facts[1]: 'id' is limit, and a plan of version 1 holds only"),
        (_completed(_new_session(make_spec_2(), items=[slot])), "plan.items[1].check: 'command' holds an open slot"),
        (_completed(_new_session(make_spec_2(), items=[dict(DEFERRAL, id="S01-03.F1", owed_when="later")])), "plan.items[1]: 'owed_when'"),
    ):
        _only(errors, said)
    cites = _new_session(make_spec_2())
    cites["sprints"][0]["sessions"][2]["tasks"][1]["steps"].append({"text": "List.", "runs": [{"command": "ls {fact:S01-03.none}"}], "if_fails": "Stop"})
    _only(_completed(cites), "sprint[0].session[2].task[1].steps[1].runs[0]: 'command' names {fact:S01-03.none}")


@pytest.mark.parametrize("key", ["facts", "items"])
def test_a_plan_of_version_1_alone_knows_no_facts_and_no_items(key):
    assert sp.lint_spec(dict(make_spec(), **{key: []}), TEMPLATES) == [
        f"plan: unknown key '{key}' (the spec is metadata only and declares no headings)"]


def test_version_2_task_without_an_agent_reason_is_refused():
    assert sp.lint_spec(_spec_2_with((*TASK_1, "agent_reason")), TEMPLATES) == [
        _task_error(0, ": missing required key 'agent_reason'")]


@pytest.mark.parametrize("path,value,expected", [
    ((*TASK_1, "outputs", 0, "action"), GONE, _task_error(0, ".outputs[0]: missing required key 'action'")),
    ((*TASK_1, "steps"), [], _task_error(0, ": missing required key 'steps'")),
    ((*TASK_1, "changes"), GONE, _task_error(0, ": missing required key 'changes' (owed when an output without `made_by`")),
    ((*TASK_1, "criteria", 1, "id"), GONE, _task_error(0, ".criteria[1]: missing required key 'id' (owed when another field names")),
    ((*TASK_1, "criteria", 1, "checks", 0, "id"), GONE, _task_error(0, ".criteria[1].checks[0]: missing required key 'id'")),
    ((*TASK_1, "steps", 0, "number"), GONE, _task_error(0, ".steps[0]: missing required key 'number'")),
    ((*TASK_1, "steps", 1, "if_fails"), GONE, _task_error(0, ".steps[1]: missing required key 'if_fails' (owed when `checks` is given)")),
    ((*TASK_1, "changes", 0, "wired_at"), GONE, _task_error(0, ".changes[0]: missing required key 'wired_at'")),
    ((*TASK_1, "changes", 0, "home"), GONE, _task_error(0, ".changes[0]: missing required key 'home'")),
    ((*TASK_1, "claims", 0, "counted"), GONE, _task_error(0, ".claims[0]: missing required key 'counted'")),
    ((*TASK_2, "outputs", 0, "holds"), GONE, _task_error(1, ".outputs[0]: missing required key 'holds'")),
    ((*TASK_2, "outputs", 0, "size_from"), GONE, _task_error(1, ".outputs[0]: missing required key 'size_from'")),
    ((*TASK_2, "criteria", 0, "checks", 0, "fails_on"), "a copy without the part", _task_error(1, ".criteria[0].checks[0]: missing required key 'fails_with'")),
    (("items", 0, "reason_from"), GONE, "plan.items[0]: missing required key 'reason_from' (owed when `reason` is given)"),
    (("items", 1, "check", "expect"), GONE, "plan.items[1].check: missing required key 'expect'"),
    (("facts", 0, "kind"), "handoff", "plan.facts[0]: missing required key 'made_by' (owed when `kind` is handoff)"),
])
def test_version_2_refuses_a_missing_key_that_a_clause_owes(path, value, expected):
    errors = sp.lint_spec(_spec_2_with(path, value), TEMPLATES)
    assert any(e.startswith(expected) for e in errors), errors


def test_a_clause_can_read_another_task_and_the_config():
    second = {"path": "src/orchard/parse.py", "action": "edit", "adds_bytes": "5 lines"}
    errors = sp.lint_spec(_spec_2_with((*TASK_2, "outputs", 0), second), TEMPLATES)
    owed = ": missing required key 'section' (owed when another task writes the same file)"
    assert _task_error(0, f".outputs[0]{owed}") in errors and _task_error(1, f".outputs[0]{owed}") in errors
    paid = {"repos": [{"path": ".", "paid": ["-m pytest"]}]}
    assert sp.lint_spec(make_spec_2(), TEMPLATES, config=paid) == [
        _task_error(0, ": missing required key 'effects' (owed when a command starts a program of `repos[].paid`)")]


@pytest.mark.parametrize(("command", "owed"), [
    ("python tools/ask_rows.py", True), ("python -B tools/ask_rows.py --dry-run", True), ("uv run tools/ask_rows.py", True), ("timeout 60 python tools/ask_rows.py", True),
    ("test -n \"$(python tools/ask_rows.py)\"", True), ("bash -c 'python tools/ask_rows.py'", True), ("cd tools && python ask_rows.py", True), ("python -m tools.ask_rows", True),
    ("ruff check tools/ask_rows.py", False), ("python -m py_compile tools/ask_rows.py", False), ("grep -c rows tools/ask_rows.py", False), ("python tools/ask_rows.py.old", False),
    ("python -m pytest tests/test_ask_rows.py", False)])
def test_only_a_command_that_starts_a_paid_program_owes_an_effect(command, owed):
    paid = {"repos": [{"path": ".", "paid": ["tools/ask_rows.py"]}]}
    for value in ((*TASK_1, "criteria", 0, "checks", 0, "command"), command), ((*TASK_1, "steps", 0, "runs"), [{"command": command}]):
        errors = sp.lint_spec(_spec_2_with(*value), TEMPLATES, config=paid)
        assert (_task_error(0, ": missing required key 'effects' (owed when a command starts a program of `repos[].paid`)") in errors) is owed, errors


@pytest.mark.parametrize("path,kind", [
    ("docs/", "folder"), ("docs/a.md", "text"), ("data/rows.JSON", "text"), ("docs/map.svg", "media"),
    ("src/a.py", "code"), ("Makefile", "code"), ("src/a.orchard", "code"),
])
def test_path_kind_names_the_type_of_a_written_path(path, kind):
    assert sp.path_kind(path) == kind


def test_a_clause_of_each_kind_is_refused_or_kept_for_its_owner():
    """`always` and a test refuse. A question and a check are stored, and the lint refuses nothing for them."""
    schema = sp.SCHEMA[2]
    assert schema["task"]["agent_reason"][1:] == (sp.ALWAYS,)
    assert isinstance(schema["item"]["reason_from"][1], sp.When)
    assert schema["task"]["blind_to"][1:] == ("asked:absent-fields",)
    assert schema["task"]["runs_in"][1:] == ("check:withheld-tool",)
    spec = make_spec_2()
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    assert "blind_to" not in task and "runs_in" not in task
    assert sp.lint_spec(spec, TEMPLATES) == []


def test_the_schema_of_version_2_is_closed():
    """Each clause has a known form, and each kind of object is named by a form or read by the lint itself."""
    named = {"plan", "sprint", "session", "task"}
    for kind, keys in sp.SCHEMA[2].items():
        for key, (form, *clauses) in keys.items():
            for clause in clauses:
                assert (isinstance(clause, sp.When) or clause in (sp.ALWAYS, sp.UNTESTED, sp.LINTED)
                        or re.fullmatch(r"(asked|check):[a-z-]+", clause)), (kind, key, clause)
            if isinstance(form, str) and form not in sp.FORMS:
                named.add(re.search(r"[\[{](.+)[\]}]", form)[1])
    assert named == set(sp.SCHEMA[2])


@pytest.mark.parametrize("path,value,expected", [
    ((*TASK_1, "estimate_k"), 20, _task_error(0, ": key 'estimate_k' belongs to version 1; version 2 takes the price")),
    ((*TASK_1, "required_context"), [], _task_error(0, ": key 'required_context' belongs to version 1; version 2 takes `steps[].reads`")),
    (("sprints", 0, "sessions", 0, "prerequisite"), "none", "sprint[0].session[0]: key 'prerequisite' belongs to version 1"),
    (("decisions",), [], "plan: key 'decisions' belongs to version 1; version 2 takes `items`"),
    ((*TASK_1, "colour"), "red", _task_error(0, ": unknown key 'colour' (the keys are number, ")),
    ((*TASK_1, "steps", 0, "colour"), "red", _task_error(0, ".steps[0]: unknown key 'colour'")),
])
def test_version_2_refuses_a_key_of_version_1_and_an_unknown_key(path, value, expected):
    errors = sp.lint_spec(_spec_2_with(path, value), TEMPLATES)
    assert len(errors) == 1 and errors[0].startswith(expected), errors


@pytest.mark.parametrize("path,value,expected", [
    (("items", 0, "kind"), "wish", "plan.items[0]: 'kind' must be one of requirement, deliverable, decision, rule,"),
    ((*TASK_1, "outputs", 0, "action"), "write", _task_error(0, ".outputs[0]: 'action' must be one of create, edit, delete, move,")),
    ((*TASK_1, "agent"), "Mini", _task_error(0, ": 'agent' must be one of Opus, Sonnet, Haiku, got")),
    (("sprints", 0, "sessions", 0, "mode"), "SOLO", "sprint[0].session[0]: 'mode' must be one of DIRECT, DELEGATED, got"),
    ((*TASK_1, "outputs", 0), "src/orchard/parse.py", _task_error(0, ".outputs[0]: expected an object, got")),
    ((*TASK_1, "criteria", 0, "checks", 0, "expect"), "exit 0", _task_error(0, ".criteria[0].checks[0]: 'expect' must be a list")),
    ((*TASK_1, "title"), "  ", _task_error(0, ": 'title' must be a non-empty string")),
    (("facts",), {"id": "x"}, "plan: 'facts' must be a list of objects"),
])
def test_version_2_refuses_a_wrong_value_with_the_path_of_its_field(path, value, expected):
    errors = sp.lint_spec(_spec_2_with(path, value), TEMPLATES)
    assert any(e.startswith(expected) for e in errors), errors


@pytest.mark.parametrize("value,ok", [
    ('requirement: "a flat ledger"', True), ("convention: src/orchard/parse.py parse_rows", True), ("assumption", True),
    ("requirement: a flat ledger", False), ("convention: src/orchard/parse.py", False), ("my guess", False),
])
def test_the_source_of_a_fact_has_a_closed_form(value, ok):
    fact = {"id": "module", "kind": "name", "value": "parse_rows", "from": value}
    errors = sp.lint_spec(_spec_2_with(("facts",), [fact, *make_spec_2()["facts"]]), TEMPLATES)
    assert (errors == []) if ok else (len(errors) == 1 and errors[0].startswith("plan.facts[0]: 'from' must be `requirement:")), errors


def _paths_of(value, path=()):
    for key, below in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield (*path, key)
        yield from _paths_of(below, (*path, key))


def test_no_wrong_value_of_version_2_ends_in_a_traceback():
    paths = list(_paths_of(make_spec_2()))
    assert len(paths) > 100
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            assert isinstance(sp.lint_spec(_spec_2_with(path, value), TEMPLATES), list), (path, value)


@pytest.mark.parametrize("value", [3, 0, "2", True, 2.0, None, [2]])
def test_an_unknown_version_number_is_refused_and_names_the_known_ones(value):
    expected = "'spec_version' must be one of 1, 2, the versions this plugin knows, got"
    errors = sp.lint_spec(dict(make_spec(), spec_version=value), TEMPLATES)
    assert len(errors) == 1 and errors[0].startswith(f"plan: {expected}"), errors
    spec = make_spec()
    spec["sprints"][0]["sessions"][1]["spec_version"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1 and errors[0].startswith(f"sprint[0].session[1]: {expected}"), errors


def test_a_session_of_version_2_in_a_version_1_plan_takes_its_own_schema():
    spec = make_spec()
    session = make_spec_2()["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(session, number=3, spec_version=2))
    assert sp.lint_spec(spec, TEMPLATES) == []
    del spec["sprints"][0]["sessions"][2]["tasks"][0]["agent_reason"]
    del spec["sprints"][0]["sessions"][0]["tasks"][0]["estimate_k"]
    assert sp.lint_spec(spec, TEMPLATES) == [
        "sprint[0].session[0].task[0]: missing required key 'estimate_k'",
        "sprint[0].session[2].task[0]: missing required key 'agent_reason'"]


@pytest.mark.parametrize("named", [False, True], ids=["no version", "version 1"])
def test_a_version_1_spec_prints_one_note_in_both_commands(tmp_path, capsys, named):
    spec = dict(make_spec(), spec_version=1) if named else make_spec()
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    for argv in (["lint-spec"], ["render", "--out", str(tmp_path / "plan")]):
        assert sp.main([*argv, "--spec", str(path)]) == 0
        lines = capsys.readouterr().out.splitlines()
        assert [ln for ln in lines if ln.startswith("NOTE: ")] == [VERSION_1_NOTE]


def test_a_version_2_spec_prints_no_version_note(tmp_path, capsys):
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(make_spec_2()), encoding="utf-8")
    assert sp.main(["lint-spec", "--spec", str(path)]) == 0
    assert capsys.readouterr().out.splitlines() == ["lint=clean"]


BAD_REPOS = {"repos": [{"rules": []}]}
BAD_REPOS_ERROR = "config.repos[0]: missing required key 'path'"


def test_the_repos_rules_run_for_version_2_only():
    assert sp.lint_spec(make_spec_2(), TEMPLATES, config=BAD_REPOS) == [BAD_REPOS_ERROR]
    assert sp.lint_spec(make_spec(), TEMPLATES, config=BAD_REPOS) == []


def test_lint_spec_finds_the_config_only_below_a_given_root(tmp_path, monkeypatch):
    (tmp_path / "planwise").mkdir()
    shutil.copyfile(sp.PLUGIN_ROOT / "config.yaml.template", tmp_path / "planwise" / "config.yaml")
    config = tmp_path / "planwise" / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8").replace("\nrepos: []\n", "\nrepos:\n  - rules: []\n"), encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index-notes.md").write_text("", encoding="utf-8")
    (tmp_path / "test_parse.py").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert sp.lint_spec(make_spec_2(), TEMPLATES, tmp_path) == [BAD_REPOS_ERROR]
    assert sp.lint_spec(make_spec_2(), TEMPLATES) == []
    assert sp.lint_spec(make_spec_2(), TEMPLATES, tmp_path, config={"repos": []}) == []
    inner = tmp_path / "inner"
    (inner / "docs").mkdir(parents=True)
    (inner / "docs" / "index-notes.md").write_text("", encoding="utf-8")
    (inner / "test_parse.py").write_text("", encoding="utf-8")
    assert sp.lint_spec(make_spec_2(), TEMPLATES, inner) == []


# ---- the write targets of version 2

@pytest.fixture
def orchard(tmp_path):
    """A project root with the files that the correct sample reads, and its config."""
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in ("orchard-guide.md", "index-notes.md"):
        (docs / name).write_text("# Notes\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_parse.py").write_text("def test_row(): ...\n", encoding="utf-8")
    return SimpleNamespace(root=tmp_path, config={"_plans_dir": tmp_path / "plans"},
                           plan=tmp_path / "plans" / "OrchardLedger")


def _lint_in(orchard, spec):
    return sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config)


def _output(path, action="create", **more):
    return {"path": path, "action": action, **more}


def _outputs_errors(output, **more):
    """The errors of `_lint_outputs` alone for a task with one output."""
    errors = []
    up = {"site": sp.Site(None, None, []), "plan": {}, "sprint": {}, "session": {}, "folder": None}
    sp._lint_outputs({"outputs": [output], **more}, "task", errors, up)
    return errors


def _only(errors, start):
    assert len(errors) == 1 and errors[0].startswith(start), errors


def _session_on_disk(orchard, statuses):
    """The session folder of the sample, with one Recovery row for each status."""
    folder = orchard.plan / "Sprint-01-LedgerCore" / "Session-01-ReadPath"
    folder.mkdir(parents=True)
    rows = "".join(f"| {k} | Task {k} | Opus | {status} | - | - | - |\n" for k, status in enumerate(statuses, 1))
    (folder / "QZX-S01-01-Recovery.md").write_text(
        "# Recovery State - QZX-S01-01\n\n## Step Completion Status\n\n"
        "| Step | Task | Agent | Status | Completed | Dispatch ID | Tokens |\n|---|---|---|---|---|---|---|\n" + rows,
        encoding="utf-8")
    return folder


def test_two_tasks_that_create_one_path_are_refused_with_both_ids():
    spec = make_spec_2()
    for task in spec["sprints"][0]["sessions"][0]["tasks"]:
        task["outputs"][0].update(path="src/report.py", action="create", section="the report")
        task["criteria"][0]["static_because"] = "No interpreter stands here"
        task["criteria"][0]["checks"][0]["proves"] = ["src/report.py"]
        task["changes"][0]["home"] = ["src/report.py"]
    errors = [e for e in sp.lint_spec(spec, TEMPLATES) if "src/report.py" in e]
    _only(errors, _task_error(1, ".outputs[0]: "))
    assert "QZX-S01-01-01" in errors[0] and "QZX-S01-01-02" in errors[0] and "'edit'" in errors[0]


@pytest.mark.parametrize("second", ["./src/report.py", "src\\report.py", "src/x/../report.py"])
def test_a_second_spelling_of_a_created_path_is_the_same_file(second):
    spec = make_spec_2()
    for task, path in zip(spec["sprints"][0]["sessions"][0]["tasks"], ("src/report.py", second), strict=True):
        task["outputs"][0].update(path=path, action="create")
    assert any("QZX-S01-01-01 already creates" in e for e in sp.lint_spec(spec, TEMPLATES))


def test_the_outputs_folder_of_each_session_is_its_own():
    spec = make_spec_2()
    first = spec["sprints"][0]["sessions"][0]
    first["tasks"][0]["outputs"][1]["path"] = "Outputs/notes.md"
    second = dict(copy.deepcopy(first), number=2, name="WritePath")
    second["tasks"] = second["tasks"][:1]
    second["tasks"][0]["outputs"] = second["tasks"][0]["outputs"][1:]
    spec["sprints"][0]["sessions"].append(second)
    assert not [e for e in sp.lint_spec(spec, TEMPLATES) if "already creates" in e or "'section'" in e]


@pytest.mark.parametrize("path,reason", [
    ("src/*.py", "a glob"), ("src/row?.py", "a glob"), ("src/{a,b}.py", "a glob"),
    ("the notes of the parser", "prose"), ("src/a.py, src/b.py", "more than one path"),
    ("src/a.py and src/b.py", "more than one path"),
])
def test_a_vague_path_is_refused_in_each_field_that_names_one(path, reason):
    for errors, field in (
        (_outputs_errors(_output(path)), "outputs[0]: 'path'"),
        (_outputs_errors(_output("src/c.py", "move", moved_from=path)), "outputs[0]: 'moved_from'"),
        (_outputs_errors(_output("src/c.py", split=["src/d.py", path])), "outputs[0]: 'split'"),
        (_outputs_errors(_output("src/c.py"), untouched=[{"path": path, "why": "a rule"}]), "untouched[0]: 'path'"),
        (_outputs_errors(_output("src/c.py"), takes=[{"kind": "scratch", "name": path}]), "takes[0]: 'name'"),
    ):
        _only(errors, f"task.{field} must be one path, and ")
        assert reason in errors[0]


@pytest.mark.parametrize("path", ["Makefile", "docs/", "docs/My Notes/a b.md", "src/[id].tsx", "{fact:scratch}/a.md"])
def test_one_path_is_accepted(path):
    more = {"endings": [".md"]} if path.endswith("/") else {}
    assert _outputs_errors(_output(path, **more)) == []


def test_a_number_series_is_no_path():
    assert _outputs_errors(_output("src/c.py"), takes=[{"kind": "number", "name": "the numbers of the decision records"}]) == []


@pytest.mark.parametrize("key", ["endings", "names_from"])
@pytest.mark.parametrize("action", ["create", "edit"])
def test_a_written_folder_owes_endings_and_names_from(key, action):
    folder = _output("docs/keys/", action, endings=[".md"], names_from="{fact:keys}", adds_bytes=0,
                     holds=[{"name": "## Key", "from": "step 1", "criterion": "C2"}])
    good = _spec_2_with((*TASK_1, "outputs", 1), folder)
    del folder[key]
    owed = _task_error(0, f".outputs[1]: missing required key '{key}' (owed when `path` is a folder")
    assert any(e.startswith(owed) for e in sp.lint_spec(good, TEMPLATES))


def test_endings_on_a_file_and_an_ending_without_a_dot_are_refused():
    _only(_outputs_errors(_output("docs/a.md", endings=[".md"])), "task.outputs[0]: 'endings' belongs to a folder")
    _only(_outputs_errors(_output("docs/", endings=["md"])), "task.outputs[0]: 'endings' must hold")
    assert _outputs_errors(_output("docs/", endings=[".md", "none"])) == []


@pytest.mark.parametrize("action,ok", [("edit", True), ("move", True), ("create", False), ("delete", False)])
def test_line_ends_belong_to_an_edit_or_a_move(action, ok):
    errors = _outputs_errors(_output("docs/a.md", action, line_ends="lf"))
    assert errors == [] if ok else errors[0].startswith("task.outputs[0]: 'line_ends' belongs to")


def test_line_ends_takes_two_words_and_a_move_owes_its_old_path():
    path = (*TASK_2, "outputs", 0)
    good = make_spec_2()["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]
    errors = sp.lint_spec(_spec_2_with(path, dict(good, line_ends="cr")), TEMPLATES)
    _only(errors, _task_error(1, ".outputs[0]: 'line_ends' must be one of crlf, lf"))
    errors = sp.lint_spec(_spec_2_with(path, _output("docs/b.md", "move")), TEMPLATES)
    assert any("missing required key 'moved_from'" in e for e in errors)


@pytest.mark.parametrize("take,ok", [
    ({"kind": "port", "name": "8080", "freed_in": 2}, True), ({"kind": "port", "name": "8080", "freed_in": "step 1"}, True),
    ({"kind": "port", "name": "8080", "freed_in": 3}, False), ({"kind": "port", "name": "8080", "freed_in": "step 0"}, False),
    ({"kind": "port", "name": "8080", "freed_in": "later"}, False),
])
def test_a_take_is_freed_in_a_step_of_its_task(take, ok):
    errors = _outputs_errors(_output("src/c.py"), steps=[{"text": "a"}, {"text": "b"}], takes=[take])
    assert errors == [] if ok else errors[0].startswith("task.takes[0]: 'freed_in' must name a step")


@pytest.mark.parametrize("row,error", [
    ({"what": "task", "choice": "1M"}, None), ({"what": "src/c.py", "choice": "split"}, None),
    ({"what": "docs/guide.md", "choice": "paged read"}, None), ({"what": "docs/guide.md", "choice": "ORC-012"}, None),
    ({"what": "docs/other.md", "choice": "split"}, "'what' must be `task` or a file that the task writes or reads"),
    ({"what": "task", "choice": "later"}, "'choice' must be 1M, paged read, split or a backlog id"),
])
def test_an_over_limit_entry_names_a_file_of_the_task_and_a_known_choice(row, error):
    errors = _outputs_errors(_output("src/c.py"), steps=[{"reads": [{"path": "guide.md"}]}], over_limit=[row])
    assert errors == [] if error is None else errors[0].startswith(f"task.over_limit[0]: {error}"), errors


@pytest.mark.parametrize("output,kinds", [
    (_output("src/a.py"), {"code"}), (_output("docs/a.md"), {"text"}), (_output("docs/a.svg"), {"media"}),
    (_output("docs/", endings=[".md", ".PNG", "none"]), {"text", "media", "code"}), (_output("docs/", "delete"), set()),
])
def test_file_kinds_reads_a_file_or_the_endings_of_a_folder(output, kinds):
    assert sp.file_kinds(output) == kinds


def test_the_sample_passes_in_its_project(orchard):
    assert _lint_in(orchard, make_spec_2()) == []


def test_an_edit_of_a_file_that_nothing_holds_is_refused(orchard):
    (orchard.root / "docs" / "index-notes.md").unlink()
    _only(_lint_in(orchard, make_spec_2()), _task_error(1, ".outputs[0]: 'edit' of docs/index-notes.md, which neither"))
    assert sp.lint_spec(make_spec_2(), TEMPLATES) == []


def test_an_earlier_task_can_hold_the_file_or_its_folder(orchard):
    (orchard.root / "docs" / "index-notes.md").unlink()
    first = (*TASK_1, "outputs", 1)
    note = make_spec_2()["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]
    for output in (dict(note, path="docs/index-notes.md"), dict(note, split=["docs/index-notes.md"]),
                   dict(note, path="docs/", endings=[".md"], names_from="{fact:notes}")):
        assert not [e for e in _lint_in(orchard, _spec_2_with(first, output)) if "neither" in e], output


def test_a_file_that_an_earlier_task_removes_is_held_no_more(orchard):
    for output in (_output("docs/index-notes.md", "delete"),
                   _output("docs/old-notes.md", "move", moved_from="docs/index-notes.md")):
        errors = _lint_in(orchard, _spec_2_with((*TASK_1, "outputs", 1), output))
        assert any(e.startswith(_task_error(1, ".outputs[0]: 'edit' of docs/index-notes.md")) for e in errors), errors


def test_a_create_of_a_file_on_disk_counts_only_while_the_task_is_pending(orchard):
    (orchard.root / "src" / "orchard").mkdir(parents=True)
    (orchard.root / "src" / "orchard" / "parse.py").write_text("", encoding="utf-8")
    refused = _task_error(0, ".outputs[0]: 'create' of src/orchard/parse.py, which exists")
    _only(_lint_in(orchard, make_spec_2()), refused)
    folder = _session_on_disk(orchard, ["PENDING", "PENDING"])
    _only(_lint_in(orchard, make_spec_2()), refused)
    shutil.rmtree(folder)
    _session_on_disk(orchard, ["COMPLETE", "PENDING"])
    assert _lint_in(orchard, make_spec_2()) == []


def test_an_untouched_path_must_be_there(orchard):
    kept = [{"path": "docs/orchard-guide.md", "why": "The review reads it"}]
    assert _lint_in(orchard, _spec_2_with((*TASK_1, "untouched"), kept)) == []
    kept[0]["path"] = "docs/orchard-gide.md"
    _only(_lint_in(orchard, _spec_2_with((*TASK_1, "untouched"), kept)),
          _task_error(0, ".untouched[0]: 'path' is docs/orchard-gide.md, which neither"))


def test_a_version_1_task_holds_its_outputs_for_a_version_2_session(orchard):
    (orchard.root / "docs" / "index-notes.md").unlink()
    spec = make_spec()
    spec["sprints"][0]["sessions"].append(dict(make_spec_2()["sprints"][0]["sessions"][0], number=3, spec_version=2))
    assert len([e for e in _lint_in(orchard, spec) if "neither" in e]) == 1
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append("docs/index-notes.md")
    assert not [e for e in _lint_in(orchard, spec) if "neither" in e]


# ---- the answers and the design of version 2

def _asks(monkeypatch, about, moment="tasks", holds=lambda spec: True):
    """Add one sample question of a moment that is asked about one place while its condition holds."""
    question = pq.Question("row-order", moment, "author", lambda subject: [pq.Hit(about, {"found": "two rows"})] if holds(subject.spec) else [],
                           "Which of {found} comes first?", "`task.answers`", None, None)
    monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS, question))


def _answered(*answers, on=TASK_1):
    """The correct sample with answers in its first task, or in the plan."""
    return _spec_2_with((*on, "answers"), list(answers))


SAMPLE_ID = "sample-question"


@pytest.fixture
def sample_id(monkeypatch):
    """An id that only a clause of the schema holds, so no condition decides whether somebody asked it."""
    monkeypatch.setattr(sp, "READER_IDS", sp.READER_IDS | {SAMPLE_ID})


def _answer(ask=SAMPLE_ID, about="steps[0]", **more):
    return {"ask": ask, "about": about, "answer": "The first one", **more}


ANSWER_AT = _task_error(0, ".answers[0]: ")


@pytest.mark.usefixtures("sample_id")
def test_an_answer_about_a_step_that_the_task_does_not_have_is_refused():
    spec = _answered(_answer(about="steps[4]"))
    spec["sprints"][0]["sessions"][0]["tasks"][0]["steps"].append({"text": "Write the last note."})
    errors = sp.lint_spec(spec, TEMPLATES)
    _only(errors, f"{ANSWER_AT}'about' ")
    assert "`steps[4]` names nothing" in errors[0]
    spec["sprints"][0]["sessions"][0]["tasks"][0]["answers"][0]["about"] = "steps[2]"
    assert sp.lint_spec(spec, TEMPLATES) == []


def test_an_answer_to_an_unknown_question_is_refused():
    errors = sp.lint_spec(_answered(_answer(ask="row-order")), TEMPLATES)
    _only(errors, f"{ANSWER_AT}'ask' must be the id of a question")
    assert "read-size" in errors[0] and "open-choice" in errors[0]
    _only(sp.lint_spec(_answered(_answer(ask="hidden-spend"), on=()), TEMPLATES), "plan.answers[0]: 'ask' must be the id of a question")


@pytest.mark.usefixtures("sample_id")
def test_an_answer_to_a_question_owes_its_place():
    spec = _answered(_without(_answer(), "about"))
    assert sp.lint_spec(spec, TEMPLATES) == [f"{ANSWER_AT}missing required key 'about' (owed when `ask` names a question)"]


@pytest.mark.parametrize("on,at", [(TASK_1, ANSWER_AT), ((), "plan.answers[0]: ")], ids=["task", "plan"])
@pytest.mark.parametrize("moment", ["spec", "tasks"])
def test_an_answer_passes_only_while_its_question_is_asked(monkeypatch, moment, on, at):
    step = "sprint[0].session[0].task[0].steps[0]"
    _asks(monkeypatch, step, moment, holds=lambda spec: spec["ordering"] != "None")
    spec = _answered(_answer("row-order", step), on=on)
    assert sp.lint_spec(spec, TEMPLATES) == []
    spec["ordering"] = "None"
    _only(sp.lint_spec(spec, TEMPLATES), f"{at}'ask' answers row-order, which nobody asked")


def test_an_answer_names_the_place_that_the_question_is_about(monkeypatch):
    _asks(monkeypatch, "sprint[0].session[0].task[0].steps[1]")
    for about in ("steps[1]", "task.steps[1]", "sprint[0].session[0].task[0].steps[1]", "plan.sprints[0].sessions[0].tasks[0].steps[1]"):
        assert sp.lint_spec(_answered(_answer("row-order", about)), TEMPLATES) == [], about
    errors = sp.lint_spec(_answered(_answer("row-order", "steps[0]")), TEMPLATES)
    _only(errors, f"{ANSWER_AT}'about' is steps[0], and row-order is asked about sprint[0].session[0].task[0].steps[1]")


@pytest.mark.usefixtures("sample_id")
@pytest.mark.parametrize("about,ok", [
    ("steps", True), ("steps[0].reads[0].part", True), ("steps[1].retries", True), ("outputs[1].holds[0]", True),
    ("untouched", True), ("task", True), ("session.mode_reason", True), ("plan.items[1].check.command", True),
    ("items[1].source.path", False), ("plan.items[1].source.path", True), ("steps[2]", False), ("steps.reads", False),
    ("steps[0].speed", False), ("plan.items[2]", False), ("speed", False), ("criteria[0].text.words", False),
    ("the second step", False), ("docs/orchard-guide.md", True), ("docs/orchard-guide.md # Notes", True),
    ("docs/orchard-guide.md#Notes", True), ("docs/orchard-guide.md ## Ledger", False),
    ('docs/orchard-guide.md "one file"', True), ('docs/orchard-guide.md "two files"', False), ("docs/gone.md", False),
])
def test_an_answer_is_about_a_field_or_a_part_of_a_file(orchard, about, ok):
    (orchard.root / "docs" / "orchard-guide.md").write_text("# Notes\n\nThe owner wants\none file.\n", encoding="utf-8")
    errors = _lint_in(orchard, _answered(_answer(about=about)))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{ANSWER_AT}'about' ")


def test_an_answer_to_a_question_about_the_design_needs_a_design_that_owes_it(orchard):
    about = _write_design(orchard)
    spec = _with_design(_answered(_answer("open-choice", about)))
    assert _lint_in(orchard, spec) == []
    spec["design"], spec["items"] = "none because the guide states each rule", spec["items"][:2]
    _only(_lint_in(orchard, spec), f"{ANSWER_AT}'ask' answers open-choice, which nobody asked")


@pytest.mark.usefixtures("sample_id")
def test_an_answer_in_a_version_2_session_of_an_old_plan_is_tested():
    spec = make_spec()
    session = _answered(_answer(about="steps[4]"))["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(session, number=3, spec_version=2))
    _only(sp.lint_spec(spec, TEMPLATES), "sprint[0].session[2].task[0].answers[0]: 'about' ")


@pytest.mark.usefixtures("sample_id")
def test_no_wrong_answer_ends_in_a_traceback(monkeypatch):
    _asks(monkeypatch, "steps[0]")
    for on in ((), TASK_1):
        for value in (None, 7, "", "x", [], [[]], {}, {"kind": []}):
            assert sp.lint_spec(_answered(_answer(ask=value), on=on), TEMPLATES)
            assert sp.lint_spec(_answered(_answer(about=value), on=on), TEMPLATES)


def test_the_questions_that_only_the_schema_holds():
    assert {"absent-fields", "branches", "endings", "full-list", "go-on-values", "left-open", "must-stay", "read-size", "shared-number",
            "uncovered-source", "unknown-command", "untyped-statement", "who-judges"} == sp.READER_IDS


@pytest.mark.usefixtures("sample_id")
@pytest.mark.parametrize("about", ["plan", "sprint", "session", "task"])
def test_an_answer_about_a_whole_object_is_read_and_stored(orchard, monkeypatch, about):
    assert _lint_in(orchard, _answered(_answer(about=about))) == []
    in_plan = _lint_in(orchard, _answered(_answer(about=about), on=()))
    assert in_plan == [] if about == "plan" else in_plan[0].startswith("plan.answers[0]: 'about' ")
    place = {"plan": "plan", "sprint": "sprint[0]", "session": "sprint[0].session[0]", "task": "sprint[0].session[0].task[0]"}[about]
    _asks(monkeypatch, place)
    spec = _answered(_answer("row-order", about))
    assert _lint_in(orchard, spec) == []
    first = _stored(orchard, spec)[0]
    assert first["question"] == "Which of two rows comes first?"
    spec["sprints"][0]["sessions"][0]["tasks"][0]["title"] = "Read the rows of the ledger"
    # An answer about several tasks holds until its question changes, because nearly each edit changes their text.
    assert (_stored(orchard, spec)[0]["hash"] != first["hash"]) == (about == "task")


def test_the_place_of_the_whole_plan_is_no_missing_place(monkeypatch):
    _asks(monkeypatch, "sprint[0]")
    _only(sp.lint_spec(_answered(_answer("row-order", "plan")), TEMPLATES), f"{ANSWER_AT}'about' is plan, and row-order is asked about sprint[0]")


def test_an_answer_is_not_judged_when_its_condition_looked_at_an_absent_project(monkeypatch):
    """The condition decides it for this spec, so the same question is judged when it looked at nothing."""
    def ask(looks):
        def condition(subject):
            assert not looks or subject.text("docs/gone.md") is None
            return []
        question = pq.Question("row-order", "tasks", "author", condition, "Which one comes first?", "`task.answers`", None, None)
        monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS[:-1], question))
        return sp.lint_spec(_answered(_answer("row-order")), TEMPLATES)
    monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS, None))
    assert ask(looks=True) == []
    _only(ask(looks=False), f"{ANSWER_AT}'ask' answers row-order, which nobody asked")


def test_an_answer_is_not_judged_when_the_condition_cannot_read_the_project(orchard, monkeypatch):
    with simulated_errors() as sim:
        question = pq.Question("row-order", "tasks", "author", sim.side_effect(OSError("the config is broken")), "Which one comes first?",
                               "`task.answers`", None, None)
        monkeypatch.setattr(pq, "QUESTIONS", (*pq.QUESTIONS, question))
        assert _lint_in(orchard, _answered(_answer("row-order"))) == []


def test_an_answer_to_a_question_about_a_file_is_not_judged_without_a_project_root(orchard, monkeypatch):
    guide = orchard.root / "docs" / "orchard-guide.md"
    guide.write_text("# Notes\n\n1. Print each invoice.\n", encoding="utf-8")
    parse = orchard.root / "src" / "orchard" / "parse.py"
    parse.parent.mkdir(parents=True)
    parse.write_text("os.unlink(path)\n", encoding="utf-8")
    step = "sprint[0].session[0].task[0]"

    def edited():
        spec = _changed(0, _set("outputs", 0, "action", value="edit"))
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["changes"][0]["after"] = '"os.unlink(path)"'
        task["outputs"][1]["holds"][0]["from"] = "step 1: docs/orchard-guide.md"
        task["steps"][0]["reads"].append({"path": "src/orchard/parse.py", "part": "whole file", "for": "The old text"})
        spec["requirements"] = "docs/orchard-guide.md"
        return spec

    def judged(root, *names):
        spec = edited()
        asked = [ask for ask in pq.owed(spec, "spec", answered=True, config=orchard.config) if ask.id in names]
        spec["answers"] = [_answer(ask.id, ask.about, answer="no because each row has a copy") for ask in asked]
        return asked, sp.lint_spec(spec, TEMPLATES, root, config=orchard.config)
    monkeypatch.chdir(orchard.root)
    names = ("uncovered-source", "destructive")
    asked, errors = judged(orchard.root, *names)
    assert {ask.id for ask in asked} == set(names) and errors == []
    elsewhere = orchard.root / "elsewhere"
    elsewhere.mkdir()
    spec = edited()
    spec["answers"] = [_answer("uncovered-source", "docs/orchard-guide.md # Notes"), _answer("destructive", step, answer="no because each row has a copy")]
    monkeypatch.chdir(elsewhere)
    assert sp.lint_spec(spec, TEMPLATES) == []
    parse.write_text("print(path)\n", encoding="utf-8")
    spec["answers"] = spec["answers"][1:]
    spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]["after"] = '"print(path)"'
    _only(_lint_in(orchard, spec), "plan.answers[0]: 'ask' answers destructive, which nobody asked")


def _stored(orchard, spec):
    folder = orchard.root / "bodies"
    folder.mkdir(exist_ok=True)
    assert sp.store_answers(spec, folder, orchard.root, orchard.config) == folder / "QZX-answers.jsonl"
    data = (folder / "QZX-answers.jsonl").read_bytes()
    assert b"\r" not in data
    return [json.loads(line) for line in data.decode("utf-8").splitlines()]


def test_the_answers_file_holds_one_line_per_answer(orchard, monkeypatch):
    _asks(monkeypatch, "sprint[0].session[0].task[0].steps[0]")
    spec = _answered(_answer("row-order", answer="Zuerst die \u00e4ltere", reason="It is older"))
    spec["answers"] = [_answer("uncovered-source", "docs/orchard-guide.md # Notes")]
    rows = _stored(orchard, spec)
    assert [row.pop("hash") for row in rows if re.fullmatch(r"[0-9a-f]{64}", row["hash"])] and not any("hash" in row for row in rows)
    assert rows == [
        {"at": "plan.answers[0]", "ask": "uncovered-source", "about": "docs/orchard-guide.md # Notes", "question": "", "evidence": "",
         "answer": "The first one", "reason": ""},
        {"at": "sprint[0].session[0].task[0].answers[0]", "ask": "row-order", "about": "steps[0]", "question": "Which of two rows comes first?",
         "evidence": "two rows", "answer": "Zuerst die \u00e4ltere", "reason": "It is older"}]


@pytest.mark.usefixtures("sample_id")
@pytest.mark.parametrize("about,edit", [
    ("steps[0]", lambda task, guide: task["steps"][0].update(text="Write the notes.")),
    ("steps[0].text", lambda task, guide: task["steps"][0].update(text="Write the notes.")),
    ("steps[0].retries", lambda task, guide: task["steps"][0].update(text="Write the notes.")),
    ("docs/orchard-guide.md # Notes", lambda task, guide: guide.write_text("# Notes\n\nMore.\n", encoding="utf-8")),
], ids=["object", "field", "absent field", "part of a file"])
def test_a_stored_answer_changes_its_hash_only_with_the_text_behind_it(orchard, about, edit):
    spec = _answered(_answer(about=about), _answer(about="criteria"))
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    first = _stored(orchard, spec)
    task["title"], task["answers"][0]["answer"] = "Read the rows of the ledger", "The second one"
    assert [row["hash"] for row in _stored(orchard, spec)] == [row["hash"] for row in first]
    edit(task, orchard.root / "docs" / "orchard-guide.md")
    second = _stored(orchard, spec)
    assert second[0]["hash"] != first[0]["hash"] and second[1]["hash"] == first[1]["hash"]


@pytest.mark.usefixtures("sample_id")
def test_a_plan_without_answers_stores_no_file_and_empties_an_old_one(orchard):
    assert sp.store_answers(make_spec_2(), orchard.root, orchard.root) is None
    assert sp.store_answers(make_spec(), orchard.root, orchard.root) is None
    assert not (orchard.root / "QZX-answers.jsonl").exists()
    sp.store_answers(_answered(_answer()), orchard.root, orchard.root)
    assert sp.store_answers(make_spec_2(), orchard.root, orchard.root).read_bytes() == b""


DESIGN = "docs/totals-design.md"
CITED = ("each total is a whole number of cents", "the rule about amounts, before the form of the old sheet", "the currency of a foreign invoice")


def _write_design(orchard, old="", new="", name=DESIGN):
    """A design with one part of the kind `code` and an answer to each question, and the files that it names."""
    text = f"# Totals\n\n## Design Parts\n\n{pq.form('code')}\n{pq.form_of_design()}"
    assert old in text
    (orchard.root / name).write_text(text.replace(old, new) if old else text, encoding="utf-8")
    (orchard.root / "data").mkdir(exist_ok=True)
    (orchard.root / "data" / "invoices.csv").write_text("a,3\n", encoding="utf-8")
    (orchard.root / "CLAUDE.md").write_text("# Rules\n\n## Amounts\n\nIn cents.\n", encoding="utf-8")
    return name


def _with_design(spec=None, cited=CITED, path=DESIGN):
    """The sample with this design and one decision for each line of it that must be cited."""
    spec = spec or make_spec_2()
    spec["design"] = [path]
    spec["items"] += [{"id": f"T{k}", "kind": "decision", "statement": "The totals follow it.", "reason": "The design says so", "reason_from": "own judgment",
                       "source": {"path": path, "part": words}, "tasks": ["QZX-S01-01-01"]} for k, words in enumerate(cited)]
    return spec


# The case that the answer `outside-target` of this design asks of the code.
OUTSIDE = {"given": "data/invoices.csv", "kind": "fails", "result": "exit 2", "test": "tests/test_parse.py::test_outside"}
REJECTED = "| rejected: a row with the amount `ten` | made up because no row holds a word | refused with its line number |\n"


def test_a_design_part_without_a_rejected_example_is_refused(orchard):
    _write_design(orchard, REJECTED)
    errors = _lint_in(orchard, _with_design())
    _only(errors, f"plan.design: ASK: cases | {DESIGN}#totals per customer ")
    words = next(question.words for question in pq.QUESTIONS if question.id == "cases")
    assert words in errors[0] and "rejected" in errors[0].partition("missing: ")[2]


def test_a_design_with_each_answer_passes(orchard):
    _write_design(orchard)
    assert _lint_in(orchard, _with_design()) == []
    spec = _with_design()
    spec["design"] = DESIGN
    assert _lint_in(orchard, spec) == []


def test_a_design_is_read_below_the_project_root_only(orchard):
    _write_design(orchard, REJECTED)
    before = Path.cwd()
    assert sp.lint_spec(_with_design(), TEMPLATES) == []
    assert _lint_in(orchard, _with_design()) and Path.cwd() == before


@pytest.mark.parametrize("value,ok", [
    ("none because the request states all", True), ("none", False), ("none because", False), ("none because {reason}", False),
    ("none, it is small", False), (["none because it is small"], False), (["docs/*.md"], False), (["docs/a.md and docs/b.md"], False)])
def test_a_plan_without_a_design_gives_the_reason(value, ok):
    errors = sp.lint_spec(_spec_2_with(("design",), value), TEMPLATES)
    if ok:
        assert errors == []
    else:
        _only(errors, "plan.design: ")


def test_a_design_file_that_cannot_be_read_is_refused(orchard):
    spec = _spec_2_with(("design",), ["docs/gone.md"])
    _only(_lint_in(orchard, spec), "plan.design: docs/gone.md is no file")
    (orchard.root / "docs" / "gone.md").write_bytes(b"\xff\xfe\x00")
    _only(_lint_in(orchard, spec), "plan.design: ")
    (orchard.root / "docs" / "gone.md").write_text("## Design Parts\n\n### rows\n\nThey count.\n", encoding="utf-8")
    errors = _lint_in(orchard, spec)
    _only(errors, "plan.design: docs/gone.md: the part `rows` has no kind")


@pytest.mark.parametrize("left_out,line", [(0, "binding-rules"), (1, "binding-rules"), (2, "open-choice")])
def test_a_line_of_the_design_that_no_item_cites_is_refused(orchard, left_out, line):
    _write_design(orchard)
    cited = [words for k, words in enumerate(CITED) if k != left_out]
    errors = _lint_in(orchard, _with_design(cited=cited))
    _only(errors, f"plan.design: {DESIGN}: no item cites ")
    assert f"`{line}`" in errors[0] and CITED[left_out] in errors[0]
    for part in ("### binding-rules", "the"):  # a heading is no line, and these words stand in more than one place
        assert len(_lint_in(orchard, _with_design(cited=[*cited, part]))) == 1
    assert _lint_in(orchard, _with_design(cited=[*cited, f'"{CITED[left_out]}"'])) == []
    elsewhere = _with_design(cited=[*cited, CITED[left_out]])
    elsewhere["items"][-1]["source"]["path"] = "docs/orchard-guide.md"
    assert len(_lint_in(orchard, elsewhere)) == 1


WINS = "- wins: the rule about amounts, before the form of the old sheet"


@pytest.mark.parametrize("words,winner", [
    ("no rule, they do not clash", False), ("none of them", False), ("neither", False), ("No rule wins over another", False), ("no conflict", False),
    ("n/a", False), ("there is no conflict between the rules", False), ("neither of the two rules wins", False), ("the two rules do not clash", False),
    ("no one, one rule applies", False), ("no rule beats the rule about amounts", True), ("no rule wins over the rule about amounts", True),
    ("neither beats the rule about amounts", True), ("the rule about amounts, no conflict stands", True), ("`a|b` before c", True),
    ("the rule about `str|None`", True), ("the rule about amounts\n  before `a|b`", True),
])
def test_a_line_that_names_a_winner_is_told_from_one_that_names_none(orchard, words, winner):
    found = sp._answer_lines(f"- wins: {words}")
    assert found == ([" ".join(f"- wins: {words}".split())] if winner else [])
    _write_design(orchard, WINS, f"- wins: {words}")
    errors = _lint_in(orchard, _with_design(cited=(CITED[0], CITED[2])))
    if winner:
        _only(errors, f"plan.design: {DESIGN}: no item cites this line of `binding-rules`: - wins: ")
        assert "`none because <reason>`" in errors[0]
    else:
        assert errors == []


def test_a_line_with_a_bar_hides_no_table_and_a_table_no_winner():
    table = "| Path | Heading | Limits |\n|---|---|---|\n| a.md | Rows | one unit |"
    row = "| a.md | Rows | one unit |"
    assert sp._answer_lines(f"A type `str|None` is a value.\n{table}\n\n- wins: `a|b`") == [row, "- wins: `a|b`"]
    assert sp._answer_lines(f"{table}\n- wins: `a|b`") == [row, "- wins: `a|b`"]
    assert sp._answer_lines(f"- wins: the first one\n{table}") == ["- wins: the first one", row]
    assert sp._answer_lines("Path | Heading | Limits\n--- | --- | ---\na.md | Rows | one unit") == ["a.md | Rows | one unit"]
    assert sp._answer_lines("The type is `a|b`.") == []


def test_the_config_of_the_caller_says_whether_the_project_has_rules(orchard):
    """A project without a rule file owes the answer to `binding-rules` only when its config names one."""
    _write_design(orchard)
    text = (orchard.root / DESIGN).read_text(encoding="utf-8")
    head, _name, tail = text.partition("### binding-rules")
    (orchard.root / DESIGN).write_text(head + tail[tail.index("\n### ") + 1:], encoding="utf-8")
    (orchard.root / "CLAUDE.md").unlink()
    spec = _with_design(cited=CITED[2:])
    assert _lint_in(orchard, spec) == []
    config = {**orchard.config, "repos": [{"path": ".", "rules": ["docs/orchard-guide.md"]}]}
    _only(sp.lint_spec(spec, TEMPLATES, orchard.root, config=config), "plan.design: ASK: binding-rules")


def test_an_answer_that_names_no_rule_and_no_choice_needs_no_item(orchard):
    whole = pq.form_of_design()
    text = f"# Totals\n\n## Design Parts\n\n{pq.form('code')}\n{whole.partition('### binding-rules')[0]}"
    _write_design(orchard)
    (orchard.root / DESIGN).write_text(f"{text}### binding-rules\n\nnone because no rule speaks of totals\n\n### open-choice\n\nnone\n", encoding="utf-8")
    assert _lint_in(orchard, _with_design(cited=())) == []
    _write_design(orchard, "- wins: the rule about amounts, before the form of the old sheet", "- wins: none, because one rule applies")
    assert _lint_in(orchard, _with_design(cited=(CITED[0], CITED[2]))) == []
    _write_design(orchard, "- wins: the rule about amounts, before", "- wins: nothing beats the rule about amounts, not even")
    _only(_lint_in(orchard, _with_design(cited=(CITED[0], CITED[2]))), f"plan.design: {DESIGN}: no item cites ")
    assert _lint_in(orchard, _with_design(cited=(CITED[0], CITED[2], "wins: nothing beats the rule"))) == []


def test_a_design_part_that_nothing_names_is_refused_only_on_demand(orchard):
    _write_design(orchard, "Windows and Linux", "Windows")

    def errors(spec, **more):
        return sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, **more)

    assert errors(_with_design()) == []
    _only(errors(_with_design(), design_parts=True), f"plan.design: {DESIGN}#totals per customer: no item names this part")
    for part in ("### totals per customer", "It reads `data/invoices.csv` and writes one total"):
        assert errors(_with_design(cited=[*CITED, part]), design_parts=True) == [], part
    for heading in ("totals per customer", "### totals per customer", f"{DESIGN}#totals per customer"):
        spec = _with_design()
        change = spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]
        change["design"] = heading
        change["cases"].append(OUTSIDE)
        assert errors(spec, design_parts=True) == [], heading
    spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]["design"] = "totals"
    assert [e.partition(": ")[0] for e in errors(spec, design_parts=True)] == ["plan.design", _task_error(0, ".changes[0]")]


def test_a_change_names_the_part_of_one_design_file_only(orchard):
    other = "docs/other-design.md"
    for name in (DESIGN, other):
        _write_design(orchard, "Windows and Linux", "Windows", name=name)

    def missing(*designs):
        spec = _with_design(_with_design(path=other))
        for k, item in enumerate(spec["items"]):
            item["id"] = f"N{k}"
        spec["design"] = [DESIGN, other]
        first, second = spec["sprints"][0]["sessions"][0]["tasks"]
        first["changes"][0]["cases"].append(OUTSIDE)
        for task, design in zip((first, second), designs, strict=False):
            task["changes"][0]["design"] = design
        errors = [e for e in sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, design_parts=True) if "which 2 design parts bear" not in e]
        assert all("no item names this part" in e for e in errors), errors
        return [e.partition("#")[0].removeprefix("plan.design: ") for e in errors]
    assert missing(f"{DESIGN}#totals per customer") == [other] and missing(f"{other} ### totals per customer") == [DESIGN]
    assert missing(f"./{DESIGN}#totals per customer", f"{other}#totals per customer") == []
    assert missing("totals per customer") == [DESIGN, other]  # the bare name says of neither file that a task builds it


def test_the_answers_file_of_a_design_without_parts_stands_beside_it(orchard):
    old, answers = "docs/old-design.md", _write_design(orchard)
    (orchard.root / old).write_text("# Old\n\nIt adds the invoices.\n", encoding="utf-8")
    text = (orchard.root / answers).read_text(encoding="utf-8")
    (orchard.root / answers).write_text(f"Design: {old}\n\n{text}", encoding="utf-8")
    spec = _with_design()
    spec["design"] = [old, answers]
    assert _lint_in(orchard, spec) == []
    spec["items"].append(dict(spec["items"][-1], id="T9", source={"path": old, "part": "### totals per customer"}))
    assert sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, design_parts=True) == []
    spec["design"] = [old]
    _only(_lint_in(orchard, spec), f"plan.design: {old}: no `## Design Parts` stands here")


# ---- the life of a file over the tasks of version 2

def _all_life(*tasks, orchard=None, statuses=None):
    """Each error of a session whose task `k` has the outputs `tasks[k]`."""
    spec = make_spec_2()
    session = spec["sprints"][0]["sessions"][0]
    index = dict(session["tasks"][1], depends_on=[])
    session["tasks"] = [dict(copy.deepcopy(index), number=k, name=f"Work{'ABCDE'[k - 1]}", outputs=copy.deepcopy(outputs))
                        for k, outputs in enumerate(tasks, 1)]
    if statuses:
        _session_on_disk(orchard, statuses)
    return _lint_in(orchard, spec) if orchard else sp.lint_spec(spec, TEMPLATES)


def _life(*tasks, orchard=None, statuses=None):
    """The errors on write targets, sizes and limits of such a session. A delete of a file that nothing holds is left out."""
    found = _all_life(*tasks, orchard=orchard, statuses=statuses)
    return [e for e in found if re.search(r"'create' of|'edit' of|already creates|'path' is|'moved_from' is|'(adds_bytes|size_from)' (must|names)|over_limit: |'move' to|'split' names", e)]


CREATE, EDIT, DELETE = (lambda path, action=action, **more: _output(path, action, **more) for action in ("create", "edit", "delete"))


def _move(old, new, **more):
    return _output(new, "move", moved_from=old, **more)


@pytest.fixture
def conf(orchard):
    """The project with the folder `conf/` of two files."""
    (orchard.root / "conf").mkdir()
    for name in ("a.md", "b.md"):
        (orchard.root / "conf" / name).write_text("# Conf\n", encoding="utf-8")
    return orchard


@pytest.mark.parametrize("ending", [DELETE("src/x.md"), _move("src/x.md", "src/y.md"), DELETE("./src/x.md"), DELETE("src/"), _move("src/", "lib/")])
def test_a_file_that_was_removed_can_be_created_again(ending):
    first, again = [CREATE("src/x.md")], [CREATE("src/x.md")]
    assert _life(first, [ending], again) == []
    _only(_life(first, [ending], [EDIT("src/x.md")]), _task_error(2, ".outputs[0]: 'edit' of src/x.md, which an earlier task removed"))
    _only(_life(first, [ending], again, again), _task_error(3, ".outputs[0]: QZX-S01-01-03 already creates src/x.md, so QZX-S01-01-04"))
    if ending != _output(ending["path"], "delete") or ending["path"].endswith("/"):  # a delete of the file itself is a doubled path
        assert _life(first, [ending, CREATE("src/x.md")]) == _life(first, [CREATE("src/x.md"), ending]) == []


def test_a_second_create_stays_refused_when_the_file_was_left_alone():
    for between in (EDIT("src/x.md"), DELETE("src/x.md.bak"), DELETE("src/x/"), _move("src/w.md", "src/x2.md"), EDIT("src/")):
        _only(_life([CREATE("src/x.md")], [between], [CREATE("src/x.md")]),
              _task_error(2, ".outputs[0]: QZX-S01-01-01 already creates src/x.md, so QZX-S01-01-03"))


@pytest.mark.parametrize("tasks,refused", [
    ([[DELETE("conf/")], [EDIT("conf/a.md")]], True),
    ([[_move("conf/", "setup/")], [EDIT("conf/a.md")]], True),
    ([[_move("conf/", "setup/")], [EDIT("setup/a.md")]], False),
    ([[CREATE("new/")], [DELETE("new/a.md")], [EDIT("new/a.md")]], True),
    ([[CREATE("new/")], [DELETE("new/a.md")], [EDIT("new/b.md")]], False),
    ([[DELETE("conf/")], [CREATE("conf/a.md")], [EDIT("conf/a.md")]], False),
    ([[DELETE("conf/")], [CREATE("conf/a.md")], [EDIT("conf/b.md")]], True),
    ([[DELETE("conf/")], [CREATE("conf/a.md")], [EDIT("conf/")]], False),  # the new file brings the folder back
    ([[DELETE("conf/")], [CREATE("conf/")], [EDIT("conf/b.md")]], False),
    ([[DELETE("conf/a.md")], [EDIT("conf/")], [EDIT("conf/a.md")]], False),
    ([[CREATE("new/a.md")], [DELETE("new/")], [EDIT("new/a.md")]], True),
    ([[DELETE("conf/")], [EDIT("conf2/a.md")]], True),  # another folder, which nothing holds
    ([[DELETE("conf/a.md")], [EDIT("conf/b.md")]], False),
    ([[DELETE("conf/a.md"), EDIT("conf/b.md")]], False),
])
def test_the_most_recent_action_on_a_path_or_a_folder_above_it_decides(conf, tasks, refused):
    errors = _life(*tasks, orchard=conf)
    assert len(errors) == refused and all(e.startswith(_task_error(len(tasks) - 1, ".outputs[0]: 'edit' of ")) for e in errors), errors


@pytest.mark.parametrize("tasks,refused", [
    ([[DELETE("conf/")], [CREATE("conf/a.md")]], False),
    ([[DELETE("conf/"), CREATE("conf/a.md")]], False),
    ([[CREATE("conf/a.md"), DELETE("conf/")]], False),
    ([[DELETE("conf/")], [CREATE("conf/")], [CREATE("conf/a.md")]], False),
    ([[DELETE("conf/a.md")], [EDIT("conf/")], [CREATE("conf/a.md")]], False),
    ([[DELETE("conf/b.md")], [CREATE("conf/a.md")]], True),
    ([[EDIT("conf/")], [CREATE("conf/a.md")]], True),
    ([[DELETE("conf/a.md")], [_move("conf/b.md", "conf/a.md")], [CREATE("conf/a.md")]], True),
])
def test_a_create_below_a_removed_folder_passes_while_the_disk_holds_the_file(conf, tasks, refused):
    errors = _life(*tasks, orchard=conf)
    assert len(errors) == refused and all("'create' of conf/a.md, which exists" in e for e in errors), errors


def test_an_untouched_file_below_a_removed_folder_is_refused(conf):
    spec = _spec_2_with((*TASK_1, "outputs", 1), DELETE("conf/"))
    spec["sprints"][0]["sessions"][0]["tasks"][1]["untouched"] = [{"path": "conf/a.md", "why": "A rule"}]
    assert any(e.startswith(_task_error(1, ".untouched[0]: 'path' is conf/a.md, which an earlier task removed")) for e in _lint_in(conf, spec))


def test_a_task_that_has_started_is_not_measured_against_the_disk(orchard):
    _grown(orchard)
    grown, share = [EDIT("docs/index-notes.md")], [CREATE("docs/new.md", adds_bytes="1 x docs/old.md"), DELETE("docs/old.md")]
    sized = [CREATE("docs/more.md", adds_bytes=9, size_from="docs/old.md")]
    assert [e.split(": ")[0][-10:] for e in _life(grown, share, sized, orchard=orchard)] == ["over_limit", "outputs[0]", "outputs[0]"]
    assert _life(grown, share, sized, orchard=orchard, statuses=["COMPLETE", "IN_PROGRESS", "BLOCKED"]) == []
    shutil.rmtree(orchard.plan)
    _only(_life(grown, share, orchard=orchard, statuses=["PENDING", "COMPLETE"]), _task_error(0, ".over_limit: docs/index-notes.md holds"))
    shutil.rmtree(orchard.plan)
    for change in ({"adds_bytes": "a few lines"}, {"adds_bytes": "1 x docs/*.md"}, {"size_from": "a guess"}):
        assert len(_life([CREATE("docs/new.md", **change)], orchard=orchard, statuses=["COMPLETE"])) == 1, change
        shutil.rmtree(orchard.plan)


def test_a_check_of_a_task_that_has_started_is_not_measured_against_the_disk(orchard):
    checks = [{"command": "python tools/key.py", "proves": ["docs/index-notes.md"], "reads": ["docs/keys.md"], "expect": ["= 0"], "fails_on": "today"}, PRESENT]
    spec = _changed(1, _set("criteria", 0, "checks", value=checks))
    absent = f"{INDEX_CHECK}: 'fails_on' is today, and docs/keys.md does not exist before the work"
    _only(_lint_in(orchard, copy.deepcopy(spec)), absent)
    folder = _session_on_disk(orchard, ["COMPLETE", "COMPLETE"])
    assert _lint_in(orchard, copy.deepcopy(spec)) == []
    shutil.rmtree(folder)
    (orchard.root / "docs" / "keys.md").write_text("", encoding="utf-8")
    assert _lint_in(orchard, copy.deepcopy(spec)) == []
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(DELETE("docs/keys.md"))
    assert absent in " ".join(_lint_in(orchard, spec))  # an earlier task removes it


def test_a_check_may_read_a_file_that_the_same_task_removes(orchard):
    checks = [{"command": "python tools/key.py", "proves": ["docs/index-notes.md"], "reads": ["docs/parse-notes.md"], "expect": ["= 0"], "fails_on": "today"}]

    def change(task):
        task["criteria"][0]["checks"] = checks
        task["outputs"].append(DELETE("docs/parse-notes.md"))
    assert not [e for e in _lint_in(orchard, _changed(1, change)) if "'fails_on'" in e]


@pytest.mark.parametrize("size", [{"adds_bytes": "1 x docs/parse-notes.md"}, {"adds_bytes": "9 lines like docs/parse-notes.md"},
                                  {"adds_bytes": 9, "size_from": "docs/parse-notes.md"}])
def test_a_size_may_come_from_a_file_that_the_same_task_removes(orchard, size):
    first, new = [CREATE("docs/parse-notes.md")], CREATE("docs/new.md", **size)
    old = DELETE("docs/parse-notes.md")
    for outputs in ([new, old], [old, new], [new, _move("docs/parse-notes.md", "docs/kept.md")], [new, DELETE("docs/")],
                    [_move("docs/parse-notes.md", "docs/new.md", **size)]):
        assert _life(first, outputs, orchard=orchard) == [], outputs
    (orchard.root / "docs" / "parse-notes.md").write_text("", encoding="utf-8")
    for ending in (old, _move("docs/parse-notes.md", "docs/kept.md"), DELETE("docs/")):
        for project in (orchard, None):
            errors = _life([ending], [new], orchard=project)
            assert len(errors) == 1 and errors[0].startswith(_task_error(1, ".outputs[0]: ")) and "an earlier task removed it" in errors[0], errors
    assert _life([old], [CREATE("docs/parse-notes.md"), new], orchard=orchard) == []


@pytest.mark.parametrize("output", ["docs/keys.md (new)", "`docs/keys.md`", "`docs/keys.md` (new)", "docs/keys.md:10", "**docs/keys.md**",
                                    "docs\\keys.md (new) (draft)", "docs/ (new)", "./docs/keys.md", "docs/keys.md \u2014 the keys"])
def test_a_version_1_output_is_held_under_its_clean_path(orchard, output):
    spec = make_spec()
    late = _changed(1, _set("outputs", 0, value=EDIT("docs/keys.md")))["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(late, number=3, spec_version=2))
    assert [e for e in _lint_in(orchard, spec) if "'edit' of docs/keys.md, which neither" in e]
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(output)
    assert not [e for e in _lint_in(orchard, spec) if "'edit' of" in e]


@pytest.mark.parametrize("output,path", [("docs/keys.md (old)", "docs/keys.md"), ("``", "docs/keys.md"), ("docs/keys.md (new)", "docs/other.md")])
def test_a_version_1_output_holds_no_other_file(orchard, output, path):
    (orchard.root / "docs" / "keys.md (old)").write_text("", encoding="utf-8")  # a file of that full name
    spec = make_spec()
    late = _changed(1, _set("outputs", 0, value=EDIT(path)))["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(late, number=3, spec_version=2))
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(output)
    assert [e for e in _lint_in(orchard, spec) if f"'edit' of {path}, which neither" in e]


def test_a_version_1_output_in_the_outputs_folder_is_held_in_its_session(orchard):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append("`Outputs/keys.md` (new)")
    session = {**make_spec_2()["sprints"][0]["sessions"][0], "number": 3, "spec_version": 2}
    session["tasks"][1]["outputs"][0] = EDIT("plans/OrchardLedger/Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/keys.md")
    spec["sprints"][0]["sessions"].append(session)
    assert not [e for e in _lint_in(orchard, spec) if "'edit' of" in e]


@pytest.mark.parametrize("second", ["src/x.md", "./src/x.md", "src\\x.md", "src/y/../x.md"])
@pytest.mark.parametrize("make", [CREATE, EDIT, DELETE, lambda path, **more: _move("src/w.md", path, **more)])
def test_one_path_in_two_outputs_of_a_task_is_refused(make, second):
    other = _move("src/v.md", second) if make("a")["action"] == "move" else make(second)
    errors = _life([make("src/x.md"), other])
    _only(errors, _task_error(0, f".outputs[1]: 'path' is {second}, which outputs[0] names too"))
    assert "one entry" in errors[0] and "`section`" in errors[0]


def test_two_actions_on_one_path_in_a_task_are_refused():
    for one, other in ((CREATE, EDIT), (EDIT, DELETE), (DELETE, CREATE)):
        _only(_life([one("src/x.md"), CREATE("src/z.md"), other("src/x.md")]), _task_error(0, ".outputs[2]: 'path' is src/x.md, which outputs[0] names too"))


def test_only_two_different_sections_part_one_path():
    for action in (CREATE, EDIT):
        assert _life([action("src/x.md", section="## Rows"), action("src/x.md", section="## Keys")]) == []
        for one, other in (({"section": "## Rows"}, {"section": " ## Rows"}), ({"section": "## Rows"}, {})):
            assert len(_life([action("src/x.md", **one), action("src/x.md", **other)])) == 1, (one, other)
    assert len(_life([EDIT("src/x.md", section=s) for s in ("## Rows", "## Keys", "## Rows")])) == 1


def test_a_move_away_from_a_path_stands_beside_a_new_file_there(orchard):
    away, new = _move("docs/index-notes.md", "docs/old-notes.md"), CREATE("docs/index-notes.md")
    assert _life([away, new], orchard=orchard) == _life([new, away], orchard=orchard) == []
    assert _life([away, new], [EDIT("docs/index-notes.md"), EDIT("docs/old-notes.md")], orchard=orchard) == []
    # Two files change places.
    assert _life([away, _move("docs/old-notes.md", "docs/index-notes.md")], [EDIT("docs/index-notes.md")], orchard=orchard) == []


@pytest.mark.parametrize("other", [EDIT("src/x.md"), DELETE("src/x.md"), _move("./src/x.md", "src/z.md")])
def test_a_moved_file_has_no_second_entry_for_its_old_path(other):
    for outputs in ([_move("src/x.md", "src/y.md"), other], [other, _move("src/x.md", "src/y.md")]):
        errors = _life(outputs)
        assert len(errors) == 1 and "'moved_from' is " in errors[0] and "outputs[0]" in errors[0] and "outputs[1]" in errors[0], errors


@pytest.mark.parametrize("first,again,by", [
    ([_move("conf/a.md", "src/x.md")], "src/x.md", "01"),
    ([CREATE("conf/new.md", split=["c.md", "d.md"])], "conf/c.md", "01"),
    ([EDIT("conf/a.md", split=["src/c.md"])], "src/c.md", "01"),
    ([EDIT("conf\\a.md", split=["c.md"])], "conf/c.md", "01"),
    ([EDIT("src/x.md")], "src/x.md", "01"),  # an edited file is there, whoever made it
    ([_move("src/", "lib/")], "lib/", "01"),
])
def test_a_create_of_a_file_that_an_earlier_task_wrote_names_that_task(first, again, by):
    for between in ([], [[EDIT("docs/index-notes.md")]], [[EDIT(again)]]):
        tasks = [first, *between, [CREATE(again)]]
        _only(_life(*tasks), _task_error(len(tasks) - 1, f".outputs[0]: 'create' of {again}, which exists, because QZX-S01-01-{by} writes it"))
    assert _life(first, [DELETE(again)], [CREATE(again)]) == []


def test_a_file_that_moves_with_its_folder_is_held_at_its_new_place(conf):
    moved = [_move("conf/", "setup/")]
    _only(_life(moved, [CREATE("setup/a.md")], orchard=conf), _task_error(1, ".outputs[0]: 'create' of setup/a.md, which exists, because QZX-S01-01-01"))
    assert _life(moved, [CREATE("setup/c.md")], orchard=conf) == []
    assert _life([DELETE("conf/a.md")], moved, [CREATE("setup/a.md")], orchard=conf) == []
    assert _life([CREATE("new/a.md")], [_move("new/", "lib/")], [_move("lib/", "src/")], [CREATE("src/a.md")])[0].startswith(
        _task_error(3, ".outputs[0]: 'create' of src/a.md, which exists, because QZX-S01-01-03"))
    # Two folders change places.
    swapped = [_move("conf/", "setup/"), _move("docs/", "conf/")]
    assert _life(swapped, [EDIT("conf/index-notes.md")], [EDIT("setup/a.md")], orchard=conf) == []
    _only(_life(swapped, [CREATE("conf/index-notes.md")], [CREATE("conf/a.md")], orchard=conf), _task_error(1, ".outputs[0]: 'create' of conf/index-notes.md"))


def test_an_output_of_version_1_says_not_whether_it_is_a_new_file(orchard):
    spec = make_spec()
    late = _changed(1, _set("outputs", 0, value=CREATE("docs/keys.md")))["sprints"][0]["sessions"][0]
    spec["sprints"][0]["sessions"].append(dict(late, number=3, spec_version=2))
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append("docs/keys.md")
    assert not [e for e in _lint_in(orchard, spec) if "docs/keys.md" in e and "'create' of" in e]
    (orchard.root / "docs" / "keys.md").write_text("", encoding="utf-8")
    assert [e for e in _lint_in(orchard, spec) if "'create' of docs/keys.md, which exists;" in e]


def test_an_action_on_a_folder_removes_no_file_below_it(conf):
    for between in (EDIT("conf/"), CREATE("conf/")):
        _only(_life([DELETE("conf/a.md")], [between], [CREATE("conf/b.md")], orchard=conf), _task_error(2, ".outputs[0]: 'create' of conf/b.md, which exists;"))
        assert _life([DELETE("conf/a.md")], [between], [CREATE("conf/a.md")], orchard=conf) == []


@pytest.mark.parametrize("removal", [DELETE("conf/"), _move("conf/", "setup/")])
def test_a_task_edits_no_file_below_a_folder_that_it_removes(conf, removal):
    for path in ("conf/a.md", "./conf/a.md", "conf/sub/"):
        for project in (conf, None):
            for k, outputs in enumerate(([removal, EDIT(path)], [EDIT(path), removal])):
                errors = _life(outputs, orchard=project)
                _only(errors, _task_error(0, f".outputs[{1 - k}]: 'path' is {path}, which lies below conf/, and outputs[{k}] removes that folder"))
    for beside in (CREATE("conf/a.md"), CREATE("conf/new.md"), _move("conf/a.md", "src/a.md"), _move("docs/index-notes.md", "conf/i.md"),
                   DELETE("conf/a.md"), EDIT("conf2.md")):
        assert _life([removal, beside]) == [], beside


def test_a_moved_folder_brings_its_files_to_the_same_task(conf):
    moved = _move("conf/", "setup/")
    assert not [e for e in _all_life([moved, EDIT("setup/a.md"), DELETE("setup/b.md")], orchard=conf) if "which neither" in e]
    assert [e for e in _all_life([moved, EDIT("setup/c.md")], orchard=conf) if "'edit' of setup/c.md, which neither" in e]


@pytest.mark.parametrize("ending,start", [
    (lambda path: DELETE(path), "'delete' of {}, which "), (lambda path: _move(path, "src/new.md"), "'moved_from' is {}, which ")])
def test_only_a_file_that_is_there_can_be_removed(conf, ending, start):
    def errors(*tasks, **more):
        return [e for e in _all_life(*tasks, **more) if re.search(r"'delete' of|'moved_from' is", e)]
    for path in ("docs/gone.md", "gone/", "conf/c.md"):
        _only(errors([ending(path)], orchard=conf), _task_error(0, ".outputs[0]: " + start.format(path) + "neither the disk nor an earlier task holds"))
        assert errors([ending(path)]) == errors([ending(path)], orchard=conf, statuses=["COMPLETE"]) == []
        shutil.rmtree(conf.plan)
        assert errors([CREATE(path)], [ending(path)], orchard=conf) == []
    for path in ("conf/a.md", "conf/", "{plugin_root}/x.md"):
        assert errors([ending(path)], orchard=conf) == [], path
    for project in (conf, None):
        for first in (DELETE("conf/a.md"), DELETE("conf/"), _move("conf/a.md", "src/a.md")):
            _only(errors([first], [ending("conf/a.md")], orchard=project), _task_error(1, ".outputs[0]: " + start.format("conf/a.md") + "an earlier task removed"))


@pytest.mark.parametrize("tasks,start", [
    ([[_move("conf/a.md", "conf/b.md")]], "'move' to conf/b.md, which exists;"),
    ([[CREATE("src/x.md")], [_move("conf/a.md", "src/x.md")]], "'move' to src/x.md, which exists, because QZX-S01-01-01 writes it;"),
    ([[EDIT("conf/a.md", split=["b.md", "c.md"])]], "'split' names conf/b.md, which exists;"),
    ([[CREATE("conf/new.md", split=["conf/a.md"])]], "'split' names conf/a.md, which exists;"),
    ([[EDIT("conf/a.md", split=["a.md", "c.md"])], [EDIT("conf/b.md", split=["c.md"])]], "'split' names conf/c.md, which exists, because QZX-S01-01-01"),
    ([[EDIT("conf/a.md", split=["a.md", "c.md"])]], None),  # the file itself stays a part
    ([[_move("conf/a.md", "conf/b.md"), _move("conf/b.md", "conf/a.md")]], None),
    ([[_move("conf/a.md", "conf/b.md"), _move("conf/b.md", "conf/c.md")]], None),
    ([[_move("conf/a.md", "conf/A.md")]], None),  # a disk without case holds the file under its new name
    ([[_move("conf/a.md", "conf/c.md", split=["c.md", "a.md"])]], None),
    ([[DELETE("conf/b.md")], [_move("conf/a.md", "conf/b.md")]], None), ([[DELETE("conf/")], [_move("docs/index-notes.md", "conf/b.md")]], None),
    ([[_move("conf/", "docs/")]], None),  # a folder may take the files of another one
])
def test_a_move_or_a_split_replaces_no_file(conf, tasks, start):
    errors = _life(*tasks, orchard=conf)
    if start:
        _only(errors, _task_error(len(tasks) - 1, f".outputs[0]: {start}"))
    else:
        assert errors == []


def test_a_move_or_a_split_of_a_started_task_is_not_measured_against_the_disk(conf):
    tasks = [_move("docs/orchard-guide.md", "conf/b.md")], [EDIT("conf/a.md", split=["a.md", "b.md"])]
    assert _life(*tasks, orchard=conf, statuses=["COMPLETE", "COMPLETE"]) == []


@pytest.mark.parametrize("output,kept,refused", [
    (EDIT("conf/a.md"), "conf/a.md", True), (CREATE("conf/new.md"), "conf/new.md", True), (DELETE("conf/a.md"), "./conf/a.md", True),
    (_move("conf/a.md", "src/a.md"), "conf/a.md", True), (_move("docs/index-notes.md", "conf/a.md"), "conf/a.md", True),
    (EDIT("conf/b.md", split=["b.md", "a.md"]), "conf/a.md", True), (EDIT("conf/a.md", split=["c.md"]), "conf/a.md", True),
    (DELETE("conf/"), "conf/a.md", True), (_move("conf/", "setup/"), "conf/a.md", True), (EDIT("conf/a.md"), "conf/", True),
    (EDIT("conf/b.md"), "conf/a.md", False), (EDIT("conf/"), "conf/a.md", False), (CREATE("conf/a.md.bak"), "conf/a.md", False),
    (DELETE("conf/b.md"), "conf/a.md", False), (_move("conf/b.md", "conf/c.md"), "conf/a.md", False),
])
def test_a_task_leaves_its_untouched_files_alone(conf, output, kept, refused):
    spec = _spec_2_with((*TASK_1, "outputs", 1), output)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["untouched"] = [{"path": kept, "why": "A rule"}]
    for errors in (_lint_in(conf, copy.deepcopy(spec)), sp.lint_spec(spec, TEMPLATES)):
        found = [e for e in errors if ".untouched[0]: " in e and "neither" not in e]
        assert len(found) == refused and all(f"'path' is {kept}, which outputs[1] " in e for e in found), errors


@pytest.fixture
def home(orchard, tmp_path, monkeypatch):
    """A home folder of its own, with one file."""
    folder = tmp_path / "own-home"
    (folder / "notes").mkdir(parents=True)
    (folder / "notes" / "key.md").write_text("# Key\n", encoding="utf-8")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(folder))
    return folder


def test_a_path_of_the_home_folder_is_looked_up_there(orchard, home):
    def errors(path):
        found = _all_life([EDIT(path)], [CREATE("docs/n.md", adds_bytes=f"1 x {path}")], [CREATE("docs/m.md", adds_bytes=9, size_from=path)], orchard=orchard)
        spec = _spec_2_with((*TASK_1, "untouched"), [{"path": path, "why": "A rule"}])
        return [e for e in found + _lint_in(orchard, spec) if re.search("which neither|and of .* neither|nobody can measure", e)]
    assert errors("~/notes/key.md") == errors("~\\notes\\key.md") == errors("~/notes/") == []
    assert len(errors("~/notes/gone.md")) == 2  # task 1 of the first spec edits it, so the later tasks find it
    for size in ({"adds_bytes": "1 x ~/notes/gone.md"}, {"adds_bytes": 9, "size_from": "~/notes/gone.md"}):
        assert len(_life([CREATE("docs/n.md", **size)], orchard=orchard)) == 1, size
    # Nobody knows the home folder of another user.
    assert errors("~somebody/notes/key.md") == []


def test_two_spellings_of_a_file_of_the_home_folder_are_one_file(orchard, home, monkeypatch):
    whole = (home / "notes" / "key.md").as_posix()
    _only(_life([DELETE("~/notes/key.md")], [EDIT(whole)], orchard=orchard), _task_error(1, f".outputs[0]: 'edit' of {whole}, which an earlier"))
    (home / "notes" / "key.md").write_text(BIG, encoding="utf-8")
    _only(_life([EDIT("~/notes/key.md")], orchard=orchard), _task_error(0, ".over_limit: ~/notes/key.md holds 24,000 tokens"))
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(orchard.root.parent))
    below = f"~/{orchard.root.name}/docs/index-notes.md"
    _only(_life([DELETE("docs/index-notes.md")], [EDIT(below)], orchard=orchard), _task_error(1, f".outputs[0]: 'edit' of {below}, which an earlier"))


# ---- the shared values of version 2

COUNT = {"id": "rows", "kind": "handoff", "made_by": "QZX-S01-01-01", "command": "wc -l docs/parse-notes.md",
         "counted": "number: the parsed rows, the tree after the parser task, lines"}


def _fact_errors(fact):
    return sp.lint_spec(_spec_2_with(("facts",), [fact, *make_spec_2()["facts"]]), TEMPLATES)


def test_a_handoff_that_says_not_which_tree_and_unit_it_counts_is_refused():
    assert _fact_errors(COUNT) == []
    _only(_fact_errors({k: v for k, v in COUNT.items() if k != "counted"}), "plan.facts[0]: missing required key 'counted'")
    _only(_fact_errors(dict(COUNT, counted="number: the row count")), "plan.facts[0]: 'counted' must name")
    _only(_fact_errors(dict(COUNT, counted="the row count")), "plan.facts[0]: 'counted' must open with")


def test_a_list_of_texts_that_no_output_holds_is_refused():
    fact = dict(COUNT, counted="list: the 40 removed texts", command="git show --stat HEAD")
    _only(_fact_errors(fact), "plan.facts[0]: 'command' must read a file that QZX-S01-01-01 writes")
    assert _fact_errors(dict(fact, command="cat docs/parse-notes.md")) == []
    assert _fact_errors(dict(fact, command="cat docs/parse-notes.md", made_by="QZX-S01-01-01 step 2")) == []
    _only(_fact_errors(dict(fact, command="cat docs/index-notes.md")), "plan.facts[0]: 'command' must read")
    _only(_fact_errors(dict(fact, made_by="QZX-S09-01-01")), "plan.facts[0]: 'made_by' names no task")


def test_the_producer_of_a_list_can_stand_in_the_plan_folder(orchard):
    fact = dict(COUNT, counted="list: the removed texts", command="cat docs/removed.md", made_by="QZX-S01-01-04")
    spec = _spec_2_with(("facts",), [fact, *make_spec_2()["facts"]])
    assert any("'made_by' names no task" in e for e in _lint_in(orchard, spec))
    folder = _session_on_disk(orchard, ["PENDING", "PENDING"])
    (folder / "QZX-S01-01-04-Opus-CutRows.md").write_text("# Task\n", encoding="utf-8")
    assert _lint_in(orchard, spec) == []


@pytest.mark.parametrize("kind,key", [
    ("measured", "command"), ("measured", "counted"), ("handoff", "command"), ("handoff", "made_by"),
    ("pattern", "matches"), ("pattern", "matches_not"),
])
def test_a_fact_owes_the_keys_of_its_kind(kind, key):
    good = {"measured": {"id": "size", "kind": "measured", "command": "wc -c a.md", "counted": "The bytes of a.md"},
            "handoff": COUNT,
            "pattern": {"id": "row", "kind": "pattern", "value": "^a", "from": "assumption", "matches": "ab", "matches_not": "ba"}}[kind]
    assert _fact_errors(good) == []
    _only(_fact_errors({k: v for k, v in good.items() if k != key}), f"plan.facts[0]: missing required key '{key}'")
    if kind == "pattern":
        _only(_fact_errors(dict(good, **{key: "ab\nba"})), f"plan.facts[0]: '{key}' must be one line")


# ---- the title and the numbers of version 2

@pytest.mark.parametrize("title,ok", [
    ("Load config", False), ("LoadConfig", False), ("load  CONFIG.", False), ("Load config - read the file", False),
    ("LoadConfig \u2014 read the file", False), ("Load config\u2013read it", False), ("Load config: read the file", False),
    ("Load config files once per run", True), ("Load config-driven rules", True), ("Read the settings", True),
])
def test_a_title_that_only_repeats_the_task_name_is_refused(title, ok):
    spec = _spec_2_with((*TASK_1, "name"), "LoadConfig")
    spec["sprints"][0]["sessions"][0]["tasks"][0]["title"] = title
    errors = sp.lint_spec(spec, TEMPLATES)
    if ok:
        assert errors == []
    else:
        _only(errors, _task_error(0, ": 'title' repeats the task name"))


def test_the_title_rule_of_version_1_is_unchanged():
    spec = make_spec()
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    task["title"] = "Parse rows"
    assert sp.lint_spec(spec, TEMPLATES) == []


def _numbered(level, numbers, spec=None):
    """The sample with one copy of its sprint, session or task for each number."""
    spec = spec or make_spec_2()
    owner, key = {"sprint": (spec, "sprints"), "session": (spec["sprints"][0], "sessions"),
                  "task": (spec["sprints"][0]["sessions"][0], "tasks")}[level]
    owner[key] = [dict(copy.deepcopy(owner[key][0]), number=n) for n in numbers]
    return spec


def _number_errors(errors):
    return [e for e in errors if "'number'" in e or "duplicate" in e]


def test_a_sprint_with_the_sessions_1_2_and_4_is_refused():
    errors = _number_errors(sp.lint_spec(_numbered("session", [1, 2, 4]), TEMPLATES))
    _only(errors, "sprint[0].session[2]: 'number' is 4 and must be 3")


@pytest.mark.parametrize("level", ["sprint", "session", "task"])
@pytest.mark.parametrize("numbers,wrong", [([1, 2, 3], 0), ([2, 3], 1), ([0, 1], 1), ([1, 3, 4], 1), ([2, 1], 2), ([1, 1, 2], 1)])
def test_each_list_counts_from_1_without_a_gap(level, numbers, wrong):
    assert len(_number_errors(sp.lint_spec(_numbered(level, numbers), TEMPLATES))) == wrong


def test_a_version_1_spec_may_keep_a_gap():
    spec = _numbered("session", [1, 2, 4], make_spec())
    assert sp.lint_spec(spec, TEMPLATES) == []


@pytest.mark.parametrize("half,extra", [("", {}), ("Exec-QZX", {}), ("Meta-QZX", {"meta": True})])
def test_a_spec_that_adds_a_sprint_passes_at_each_build(orchard, half, extra):
    spec = dict(_numbered("sprint", [3]), **extra)
    for n in (1, 2):
        (orchard.plan / half / f"Sprint-0{n}-Old").mkdir(parents=True)
    assert _lint_in(orchard, spec) == []
    (orchard.plan / half / "Sprint-03-LedgerCore").mkdir()
    assert _lint_in(orchard, spec) == []
    _only(_number_errors(_lint_in(orchard, dict(_numbered("sprint", [5]), **extra))), "sprint[0]: 'number' is 5 and must be 4")


def test_a_spec_that_adds_a_session_or_a_task_passes(orchard):
    folder = _session_on_disk(orchard, ["PENDING"])
    assert _number_errors(_lint_in(orchard, _numbered("session", [2]))) == []
    assert len(_number_errors(_lint_in(orchard, _numbered("task", [2])))) == 1
    (folder / "QZX-S01-01-01-Opus-ParseRows.md").write_text("# Task\n", encoding="utf-8")
    assert _number_errors(_lint_in(orchard, _numbered("task", [2]))) == []


def test_a_whole_spec_built_again_over_its_own_folder_passes(orchard):
    folder = _session_on_disk(orchard, ["PENDING", "PENDING"])
    for name in ("QZX-S01-01-01-Sonnet-ParseRows.md", "QZX-S01-01-02-Opus-IndexRows.md"):
        (folder / name).write_text("# Task\n", encoding="utf-8")
    assert _lint_in(orchard, make_spec_2()) == []


# ---- the abbreviation of version 2

@pytest.fixture
def shelf(orchard):
    """The sample's project with a config file on disk, which the lint finds itself, and an empty plans folder."""
    (orchard.root / "planwise" / "Plans").mkdir(parents=True)
    (orchard.root / "planwise" / "config.yaml").write_text(
        'project:\n  name: "Orchard"\n  planwise_root: "planwise"\n  plans_dir: "Plans"\n'
        '  index_files:\n    plans: "00-Index-Plans.md"\n', encoding="utf-8")
    return SimpleNamespace(root=orchard.root, plans=orchard.root / "planwise" / "Plans")


def _master(shelf, rel):
    path = shelf.plans / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Master Plan\n\n**Status:** PLANNED\n**Created:** 2030-01-01\n", encoding="utf-8")


def _index(shelf, *rows):
    """A generated plans index with one row for each (abbreviation, name, path)."""
    config = config_loader.load_config(config_path=shelf.root / "planwise" / "config.yaml")
    text = "".join(f"| {a} | {n} | PLANNED | 2030-01-01 | 2030-01-01 | {p} |\n" for a, n, p in rows)
    mark = gpi.TABLE_SEPARATOR + "\n"
    (shelf.plans / "00-Index-Plans.md").write_text(
        gpi.render_plans_index(config).frame.replace(mark, mark + text, 1), encoding="utf-8")


def _lint_shelf(shelf, spec=None):
    return sp.lint_spec(spec or make_spec_2(), TEMPLATES, shelf.root)


def test_an_abbreviation_that_another_plan_of_the_index_holds_is_refused(shelf):
    _index(shelf, ("ABC", "Pressing", "Pressing/"), ("QZX", "CiderPress", "CiderPress/"))
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")


@pytest.mark.parametrize("rel", ["CiderPress/QZX-Master-Plan.md", "CiderPress/Meta-QZX/QZX-META-Master-Plan.md",
                                 "CiderPress/Exec-QZX/QZX-Master-Plan.md", "Archive/CiderPress/QZX-Master-Plan.md"])
def test_an_abbreviation_that_a_plan_folder_holds_is_refused_without_an_index(shelf, rel):
    _master(shelf, rel)
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")


def test_a_meta_folder_without_a_master_plan_holds_its_abbreviation(shelf):
    (shelf.plans / "CiderPress" / "Meta-QZX").mkdir(parents=True)
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")


@pytest.mark.parametrize("rel,path", [
    ("OrchardLedger/QZX-Master-Plan.md", "OrchardLedger/"),
    ("OrchardLedger/Meta-QZX/QZX-META-Master-Plan.md", "OrchardLedger/Meta-QZX/"),
    ("OrchardLedger/Exec-QZX/QZX-Master-Plan.md", "OrchardLedger/Exec-QZX/"),
], ids=["own folder", "meta half", "exec half"])
def test_the_own_plan_may_hold_its_abbreviation(shelf, rel, path):
    _master(shelf, rel)
    assert _lint_shelf(shelf) == []
    _index(shelf, ("QZX", "OrchardLedger", path))
    assert _lint_shelf(shelf) == []


def test_the_registered_stub_of_the_own_plan_passes(shelf):
    path = shelf.plans / "OrchardLedger" / plan_register.stub_name("QZX")
    path.parent.mkdir()
    path.write_text(plan_register.stub_text("OrchardLedger", "QZX", "2030-01-15"), encoding="utf-8")
    assert _lint_shelf(shelf) == []


def test_a_second_folder_beside_the_own_one_is_refused(shelf):
    _master(shelf, "OrchardLedger/QZX-Master-Plan.md")
    _master(shelf, "CiderPress/QZX-Master-Plan.md")
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")
    _index(shelf, ("QZX", "OrchardLedger", "OrchardLedger/"))
    _only(_lint_shelf(shelf), "plan: the plan CiderPress already holds the abbreviation QZX")


def test_the_abbreviation_rule_holds_for_version_2_and_with_a_config_only(shelf):
    _master(shelf, "CiderPress/QZX-Master-Plan.md")
    assert sp.lint_spec(make_spec(), TEMPLATES, shelf.root) == []
    assert sp.lint_spec(make_spec_2(), TEMPLATES) == []


# ---- the plan items of version 2

DEFERRAL = {"id": "F1", "kind": "deferral", "statement": "The export of the ledger waits.", "reason": "No reader yet",
            "reason_from": "own judgment", "owed_to": "CiderPress", "owed_when": "exists src/orchard/reader.py"}


def _item_errors(item, spec=None):
    """The errors of the sample with one more plan item."""
    spec = spec or make_spec_2()
    spec["items"].append(item)
    return sp.lint_spec(spec, TEMPLATES)


def _without(item, *keys):
    return {k: v for k, v in item.items() if k not in keys}


@pytest.mark.parametrize("when", ["when there is time", "soon", "exists", "exists when there is time", "exists src/*.py",
                                  "exists src/a.py and src/b.py"])
def test_a_deferral_whose_condition_is_prose_is_refused(when):
    _only(_item_errors(dict(DEFERRAL, owed_when=when)), "plan.items[2]: 'owed_when' must be {command, expect} or `exists <path>`")


@pytest.mark.parametrize("when", ["exists src/orchard/reader.py", "exists docs/", {"command": "git tag -l v2", "expect": ["= 1"]}])
def test_a_deferral_with_a_condition_that_a_tool_can_test_passes(when, orchard):
    assert _item_errors(dict(DEFERRAL, owed_when=when)) == []
    spec = make_spec_2()
    spec["items"].append(dict(DEFERRAL, owed_when=when))
    assert _lint_in(orchard, spec) == []  # the path need not exist today


def test_the_condition_of_each_other_item_kind_has_the_same_form():
    item = {"id": "F1", "kind": "risk", "statement": "The file may grow.", "owed_to": "CiderPress",
            "answer": "It stays small", "owed_when": "later"}
    _only(_item_errors(item), "plan.items[2]: 'owed_when' must be")


@pytest.mark.parametrize("kind", ["requirement", "constraint", "flag"])
def test_an_item_with_neither_a_task_nor_a_receiver_is_refused(kind):
    errors = _item_errors({"id": "F1", "kind": kind, "statement": "The ledger has one owner."})
    assert len(errors) == 2, errors
    assert errors[0].startswith("plan.items[2]: missing required key 'tasks' (owed when `owed_to` is absent")
    assert errors[1].startswith("plan.items[2]: missing required key 'owed_to' (owed when `tasks` is absent")


@pytest.mark.parametrize("key", ["reason", "owed_to", "owed_when"])
def test_a_deferral_owes_its_reason_its_receiver_and_its_condition(key):
    errors = _item_errors(dict(_without(DEFERRAL, key), tasks=["QZX-S01-01-01"]) if key != "owed_when" else _without(DEFERRAL, key))
    if key == "owed_to":  # without a receiver nothing owes the condition, and the sample still holds one
        assert errors and all("'owed_to'" in e for e in errors), errors
    else:
        _only(errors, f"plan.items[2]: missing required key '{key}'")


def test_an_item_id_that_another_item_holds_is_refused():
    _only(_item_errors(dict(DEFERRAL, id="R1")), "plan.items[2]: 'id' is R1, which plan.items[1] already holds")


def _with_empty(level):
    """The sample with a second sprint that has no session, or a second session that has no task."""
    spec = make_spec_2()
    if level == "sprint":
        spec["sprints"].append({"number": 2, "name": "LedgerExport", "purpose": "Export the ledger", "sessions": []})
    else:
        spec["sprints"][0]["sessions"].append({"number": 2, "name": "WritePath", "objective": "Write the ledger", "tasks": []})
    return spec


@pytest.mark.parametrize("level,where,names,wrong", [
    ("sprint", "sprint[1]: 'sessions' is empty, and no deferral names S02 in `owed_to`", ["S02", "QZX-S02"],
     ["S01", "S02-01", "ABC-S02", "CiderPress"]),
    ("session", "sprint[0].session[1]: 'tasks' is empty, and no deferral names S01-02 in `owed_to`", ["S01-02", "QZX-S01-02"],
     ["S01", "S02", "S01-01", "ABC-S01-02"]),
])
def test_an_empty_sprint_or_session_needs_a_deferral(level, where, names, wrong):
    _only(sp.lint_spec(_with_empty(level), TEMPLATES), where)
    for name in names:
        assert _item_errors(dict(DEFERRAL, owed_to=name), _with_empty(level)) == [], name
    for name in wrong:
        _only(_item_errors(dict(DEFERRAL, owed_to=name), _with_empty(level)), where)
    flag = dict(_without(DEFERRAL, "reason", "reason_from"), kind="flag", owed_to=names[0])
    _only(_item_errors(flag, _with_empty(level)), where)


def test_a_version_1_spec_may_hold_an_empty_sprint_and_session():
    spec = make_spec()
    spec["sprints"][0]["sessions"][1]["tasks"] = []
    spec["sprints"].append(dict(spec["sprints"][0], number=2, sessions=[]))
    assert sp.lint_spec(spec, TEMPLATES) == []
    spec["sprints"][0]["sessions"][1] = {"number": 2, "name": "WritePath", "objective": "Write", "spec_version": 2, "tasks": []}
    _only(sp.lint_spec(spec, TEMPLATES), "sprint[0].session[1]: 'tasks' is empty")


POSTPONED = dict(DEFERRAL, finding="N7", shown_by="row_size", remedy_changes=["src/orchard/export.py"])
REVIEWED = {"path": "docs/Reviews/orchard.md", "part": "## Export"}


def test_a_postponed_finding_that_no_fact_shows_is_refused():
    assert _item_errors(POSTPONED) == []
    errors = _item_errors(_without(POSTPONED, "shown_by", "remedy_changes"))
    owed = "(owed when the item postpones a finding)"
    assert errors == [f"plan.items[2]: missing required key 'shown_by' {owed}",
                      f"plan.items[2]: missing required key 'remedy_changes' {owed}"]


def test_a_deferral_from_a_review_file_postpones_a_finding():
    item = dict(_without(POSTPONED, "finding"), source=REVIEWED)
    assert _item_errors(item) == []
    _only(_item_errors(_without(item, "shown_by")), "plan.items[2]: missing required key 'shown_by'")
    _only(_item_errors(_without(item, "remedy_changes")), "plan.items[2]: missing required key 'remedy_changes'")
    assert _item_errors(dict(DEFERRAL, source={"path": "docs/orchard-guide.md", "part": "## Export"})) == []


def test_a_finding_shown_by_no_fact_with_a_command_is_refused():
    module = {"id": "module", "kind": "name", "value": "parse_rows", "from": "assumption"}
    spec = make_spec_2()
    spec["facts"].append(module)
    _only(_item_errors(dict(POSTPONED, shown_by="module"), spec),
          "plan.items[2]: 'shown_by' must name a fact with a `command` that shows the fault, got \"module\"")
    _only(_item_errors(dict(POSTPONED, shown_by="nowhere")), "plan.items[2]: 'shown_by' must name a fact")


RULE = {"id": "R2", "kind": "rule", "statement": "Every script prints LF only."}


def test_a_rule_with_neither_a_check_nor_a_task_is_refused():
    errors = _item_errors(RULE)
    for key in ("check", "tasks"):
        assert sum(e.startswith(f"plan.items[2]: missing required key '{key}'") for e in errors) == 1, errors


def test_a_rule_without_a_check_command_gives_the_reason_and_its_tasks():
    untestable = dict(RULE, check="none because a person reads the output", tasks=["QZX-S01-01-01"])
    assert _item_errors(untestable) == []
    assert any(e.startswith("plan.items[2]: missing required key 'tasks'") for e in _item_errors(_without(untestable, "tasks")))
    receiver = dict(_without(untestable, "tasks"), owed_to="CiderPress", owed_when="exists docs/lf.md")
    _only(_item_errors(receiver), "plan.items[2]: missing required key 'tasks' (owed when `check` is no command)")
    for text in ("somebody looks at it", "none", "none because "):
        _only(_item_errors(dict(untestable, check=text)), "plan.items[2]: 'check' must be {command, expect, fails_on, fails_with} or")


GATE = {"id": "G1", "before": "QZX-S01-01-02", "hands": "The notes in docs/parse-notes.md",
        "outcomes": [{"value": "approve", "allows": "yes", "then": "QZX-S01-01-02 starts"},
                     {"value": "refuse", "allows": "no", "then": "stop, and close the session"}]}
QUESTION = {"id": "Q3", "kind": "question", "statement": "Which key orders the rows?", "decider": "user",
            "default": "The file order", "tasks": ["QZX-S01-01-02"], "settled_by": "G1"}


def _with_gate(**changes):
    spec = make_spec_2()
    spec["sprints"][0]["sessions"][0]["gates"] = [copy.deepcopy({**GATE, **changes})]
    return spec


def test_a_question_to_the_user_that_no_gate_asks_is_refused():
    assert _item_errors(QUESTION, _with_gate()) == []
    ways = ("plan.items[2]: nobody settles the question Q3. Its decider is the user, so type the 'answer', or add a gate "
            "before the first task that uses it and name the gate in 'settled_by', got")
    _only(_item_errors(QUESTION), f'{ways} "G1"')
    _only(_item_errors(dict(QUESTION, settled_by="QZX-S01-01-01"), _with_gate()), ways)
    assert any(e.startswith(f"{ways} null") for e in _item_errors(_without(QUESTION, "settled_by")))


def test_a_question_with_an_answer_or_another_decider_needs_no_gate():
    assert _item_errors(dict(_without(QUESTION, "settled_by"), answer="The key column")) == []
    assert _item_errors(dict(QUESTION, decider="the parser task", settled_by="QZX-S01-01-01")) == []


@pytest.mark.parametrize("key", ["decider", "default", "settled_by"])
def test_a_question_owes_its_decider_its_default_and_who_settles_it(key):
    item = dict(QUESTION, decider="the parser task")
    errors = _item_errors(_without(item, key), _with_gate())
    assert any(e.startswith(f"plan.items[2]: missing required key '{key}'") for e in errors), errors


def _decision(source):
    return {"id": "D4", "kind": "decision", "statement": "The rows stay in one file.", "reason": "The owner asked for it",
            "reason_from": source, "tasks": ["QZX-S01-01-01"]}


def _reason(orchard, source):
    spec, notes = make_spec_2(), []
    spec["items"].append(_decision(source))
    return sp.lint_spec(spec, TEMPLATES, orchard.root, config=orchard.config, notes=notes), notes


def test_a_reason_that_its_source_does_not_say_is_refused(orchard):
    guide = orchard.root / "docs" / "orchard-guide.md"
    guide.write_text("# Guide\n\nThe owner wants\none file.\n", encoding="utf-8")
    errors, notes = _reason(orchard, 'docs/orchard-guide.md "The owner refuses two files"')
    _only(errors, "plan.items[2]: 'reason_from' quotes words that docs/orchard-guide.md does not hold: "
                  '"The owner refuses two files"')
    assert notes == []
    errors, notes = _reason(orchard, 'docs/orchard-guide.md "The owner wants one file"')
    assert errors == []
    _only(notes, 'plan.items[2]: the reason "The owner asked for it" rests on these words of docs/orchard-guide.md: '
                 '"The owner wants one file"')
    errors, notes = _reason(orchard, 'docs/gone.md "The owner wants one file"')
    _only(errors, "plan.items[2]: 'reason_from' names docs/gone.md, which is no file")


def test_an_own_judgment_needs_no_source_and_each_other_form_is_refused(orchard):
    assert _reason(orchard, "own judgment") == ([], [])
    for source in ("the owner said so", "docs/orchard-guide.md", '"The owner wants one file"', 'docs/orchard-guide.md ""',
                   'the notes of the owner "one file"', 'docs/*.md "one file"'):
        errors, notes = _reason(orchard, source)
        _only(errors, "plan.items[2]: 'reason_from' must be a path with quoted words, or `own judgment`, got")
        assert notes == []


def test_without_a_project_root_no_reason_is_looked_up():
    notes, spec = [], make_spec_2()
    spec["items"].append(_decision('docs/gone.md "one file"'))
    assert sp.lint_spec(spec, TEMPLATES, notes=notes) == [] and notes == []


def test_lint_spec_prints_the_found_words_beside_the_reason(orchard, capsys):
    config = orchard.root / "planwise" / "config.yaml"
    config.parent.mkdir()
    shutil.copyfile(sp.PLUGIN_ROOT / "config.yaml.template", config)
    spec = make_spec_2()
    spec["items"].append(_decision('docs/orchard-guide.md "# Notes"'))
    path = orchard.root / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    assert sp.main(["lint-spec", "--spec", str(path), "--config", str(config)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        'NOTE: plan.items[2]: the reason "The owner asked for it" rests on these words of docs/orchard-guide.md: "# Notes"',
        "lint=clean"]


# ---- the verdict words and the gates of version 2

VERDICT = {"name": "Result", "words": "grades", "evidence": ["Row"], "recompute": "Count the failed rows"}


def _outcomes(*values):
    return [{"value": value, "then": "stop"} for value in values]


def _words_errors(*values, judged=True, named="grades"):
    spec = make_spec_2()
    spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes(*values)})
    if judged:
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["verdicts"] = [dict(VERDICT, words=named)]
        task["outputs"][1]["holds"].append({"name": "Result", "kind": "status", "from": "step 1", "criterion": "C2"})
        task["criteria"][1]["outcomes"] = _outcomes(*(re.sub(r": exit \d+$", "", value) for value in values))
    return sp.lint_spec(spec, TEMPLATES)


BAD_WORDS = ("FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")
CODES = ("PASS: exit 0", "FAIL: exit 1", "BLOCKED: exit 2", "UNCERTAIN: exit 3", "PARTIAL: exit 4", "wrong call: exit 5",
         "crash: exit 6")


@pytest.mark.parametrize("word", BAD_WORDS)
def test_the_words_of_a_verdict_hold_each_bad_outcome(word):
    assert _words_errors("PASS", *BAD_WORDS) == []
    rest = [w for w in BAD_WORDS if w != word]
    for named in ("grades", "{fact:grades}"):
        _only(_words_errors("PASS", *rest, named=named), f"plan.facts[1]: 'outcomes' lacks {word}, which each verdict owes")
    assert _words_errors("PASS", *rest, judged=False) == []


def test_one_exit_code_that_stands_for_two_outcomes_is_refused():
    assert _words_errors(*CODES) == []
    twice = [c.replace("wrong call: exit 5", "wrong call: exit 1") for c in CODES]
    _only(_words_errors(*twice), "plan.facts[1]: 'outcomes' gives exit 1 to FAIL and to wrong call")


@pytest.mark.parametrize("old,new,expected", [
    ("BLOCKED: exit 2", "BLOCKED", "gives an exit code to some words and none to BLOCKED"),
    ("BLOCKED: exit 2", "BLOCKED: 2", "must hold a word, or `<word>: exit <n>`, got \"BLOCKED: 2\""),
    ("BLOCKED: exit 2", "BLOCKED exit 2", "must hold a word, or `<word>: exit <n>`"),
    ("crash: exit 6", None, "lacks crash, which each list with exit codes owes"),
    ("wrong call: exit 5", None, "lacks wrong call, which each list with exit codes owes"),
])
def test_a_list_with_exit_codes_is_whole(old, new, expected):
    values = [new if c == old else c for c in CODES]
    for judged in (True, False):
        _only(_words_errors(*filter(None, values), judged=judged), f"plan.facts[1]: 'outcomes' {expected}")


GATE_AT = "sprint[0].session[0].gates[0]"


def _gate_errors(**changes):
    return sp.lint_spec(_with_gate(**changes), TEMPLATES)


def _answers(**thens):
    """One answer per word: `yes` in front of the text allows the work."""
    return [{"value": value, "allows": then.split()[0], "then": then.split(maxsplit=1)[1]} for value, then in thens.items()]


def test_a_gate_without_a_typed_no_or_yes_is_refused():
    assert _gate_errors() == []
    lacks = f"{GATE_AT}: 'outcomes' lacks a typed answer with `allows: "
    _only(_gate_errors(outcomes=_answers(approve="yes go on")), f"{lacks}no`")
    _only(_gate_errors(outcomes=_answers(refuse="no stop")), f"{lacks}yes`")


def _id_errors(name, approval=None, before="QZX-S01-01-02", at=1, kind="outside write", **changes):
    """The errors about the id of a gate. An effect stands in the task `at` of the session and names this gate, or the one of `approval`."""
    spec = _with_gate(id=name, before=before)
    session = spec["sprints"][0]["sessions"][0]
    if at is not None:
        session["tasks"][at]["effects"] = [{"step": 1, "kind": kind, "target": "the page", "approval": name if approval is None else approval, "cost_expected": "none"}]
    for path, value in changes.items():
        {"plan": spec, "sprint": spec["sprints"][0], "session": session, "task": session["tasks"][0]}[path].update(value)
    return [error for error in sp.lint_spec(spec, TEMPLATES) if "'id' is" in error]


WORDS_AS_IDS = ("commit", "push", "task", "approve-press", "approaches", "ratification", "the gate")


@pytest.mark.parametrize(("name", "is_right"), [*((name, True) for name in ("G1", "g1", "A10", "press-2", "Press_2b", "G-1", "x0_")),
                                                *((name, False) for name in (*WORDS_AS_IDS, "1G", "-G1", "_G1", "G 1", "G1|a", "G1.", "G\u0661", "\u00c91", "the 2"))])
def test_the_id_of_a_gate_in_front_of_an_effect_is_no_plain_word(name, is_right):
    """The effect names the gate, or it stands behind it: in the task of the gate, or in a later one."""
    for more in ({}, {"before": "session end"}, {"approval": "G7"}, {"approval": "G7", "before": "QZX-S01-01-01"}, {"approval": "G7", "before": "QZX-S01-01-01", "at": 0}, {"approval": "G7", "kind": "paid"}):
        found = _id_errors(name, **more)
        assert len(found) == (0 if is_right else 1), more
        assert all(error.startswith(f"{GATE_AT}: 'id' is {json.dumps(name, ensure_ascii=False)}") and "at least one digit" in error and "`G1`" in error for error in found)


@pytest.mark.parametrize("name", WORDS_AS_IDS)
def test_the_id_of_another_gate_can_be_a_plain_word(name):
    """No effect that needs an approval stands behind the gate: the session has none, only one of an earlier task, one that opens nothing, or the gate holds the end of the session."""
    for more in ({"at": None}, {"at": None, "before": "session end"}, {"approval": "G7", "at": 0}, {"approval": "G7", "kind": "settings"}, {"approval": "G7", "before": "session end"}):
        assert _id_errors(name, **more) == [], more


@pytest.mark.parametrize(("name", "changes"), [
    ("Press1", {"task": {"name": "Press1"}}), ("press-1", {"task": {"title": "Start Press1, and wait"}}), ("P2", {"session": {"name": "P2"}}), ("P2", {"session": {"name": "P-2"}}), ("L3", {"sprint": {"name": "L3"}}),
    ("B4", {"plan": {"plan_name": "B4"}}), ("S01", {}), ("QZX-S01", {})])
def test_the_id_of_a_gate_stands_in_no_name_of_the_plan(name, changes):
    """Also for a gate that no effect names, and in a session without an effect."""
    for more in ({}, {"approval": "G7"}, {"at": None}, {"at": None, "before": "session end"}):
        found = _id_errors(name, **more, **changes)
        assert len(found) == 1 and "holds this id as a word" in found[0] and "Rename the gate" in found[0], more
        way_out = re.search(r"to an id such as `([^`]+)`", found[0])[1]
        assert _id_errors(way_out, **more, **changes) == []


def test_a_typed_no_answer_is_no_refusal_and_changes_its_then_only():
    silent = {"value": "no answer", "allows": "no", "then": "stop, and ask again after a day"}
    assert _gate_errors(outcomes=[*GATE["outcomes"], silent]) == []
    _only(_gate_errors(outcomes=[*_answers(approve="yes go on"), silent]), f"{GATE_AT}: 'outcomes' lacks a typed answer with `allows: no`")
    _only(_gate_errors(outcomes=[*GATE["outcomes"], dict(silent, allows="yes")]), f"{GATE_AT}.outcomes[2]: 'no answer' always has `allows: no`")


NO_ANSWER = {"value": "no answer", "allows": "no", "then": "stop, and ask again"}


def test_the_lint_adds_the_outcome_no_answer_to_each_gate():
    spec = _with_gate()
    gate = spec["sprints"][0]["sessions"][0]["gates"][0]
    for _run in range(2):
        assert sp.lint_spec(spec, TEMPLATES) == []
        assert gate["outcomes"] == [*GATE["outcomes"], NO_ANSWER]
    silent = dict(NO_ANSWER, then="stop, and ask again after a day")
    spec = _with_gate(outcomes=[*GATE["outcomes"], silent])
    assert sp.lint_spec(spec, TEMPLATES) == []
    assert spec["sprints"][0]["sessions"][0]["gates"][0]["outcomes"] == [*GATE["outcomes"], silent]


def test_the_added_no_answer_hides_no_error_and_changes_no_other_gate():
    spec = _with_gate(outcomes=_answers(approve="yes go on"))
    first = sp.lint_spec(spec, TEMPLATES)
    _only(first, f"{GATE_AT}: 'outcomes' lacks a typed answer with `allows: no`")
    assert sp.lint_spec(spec, TEMPLATES) == first
    for value in (None, "approve", [], {}):
        spec = _with_gate(outcomes=value)
        sp.lint_spec(spec, TEMPLATES)
        assert spec["sprints"][0]["sessions"][0]["gates"][0]["outcomes"] == value
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["gates"] = [copy.deepcopy(GATE)]
    sp.lint_spec(spec, TEMPLATES)
    assert spec["sprints"][0]["sessions"][0]["gates"] == [GATE]


@pytest.mark.parametrize("key", ["hands", "before", "outcomes"])
def test_a_gate_owes_what_it_hands_what_it_blocks_and_its_answers(key):
    spec = _with_gate()
    del spec["sprints"][0]["sessions"][0]["gates"][0][key]
    _only(sp.lint_spec(spec, TEMPLATES), f"{GATE_AT}: missing required key '{key}'")


def test_a_gate_blocks_a_task_of_its_session_or_the_session_end():
    for before in ("QZX-S01-02-01", "QZX-S01-01-09", "the end"):
        _only(_gate_errors(before=before), f"{GATE_AT}: 'before' must be a task id of this session or `session end`, got")


@pytest.mark.parametrize("hands", ["docs/parse-notes.md", "The new notes, `docs/parse-notes.md`.", "parse-notes.md"])
@pytest.mark.parametrize("then,ok", [
    ("stop, and ask again", False), ("QZX-S01-02-01 writes the notes again", False), ("QZX-S01-01-01 writes the notes again", True),
    ("run `git revert HEAD`", True), ("read `docs/parse-notes.md`", False),
])
def test_a_gate_before_the_session_end_can_take_the_work_back(hands, then, ok):
    errors = _gate_errors(before="session end", hands=hands, outcomes=_answers(accept="yes close the session", refuse=f"no {then}"))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{GATE_AT}: 'outcomes' lacks an answer with `allows: no` that takes the work back")


@pytest.mark.parametrize("path,hands", [
    (".claude/rules/rows.md", "The rule (.claude/rules/rows.md)."), ("docs/rows/", "The pages, first docs/rows/one.md"),
    ("Outputs/QZX-rows.md", "`plans/QZX/Outputs/QZX-rows.md`"),
])
def test_a_gate_can_hand_an_output_in_each_spelling(path, hands):
    output = {"path": path, "action": "create", "adds_bytes": "9 lines", "holds": [{"name": "# Rows", "from": "step 1", "criterion": "C2"}]}
    if path.endswith("/"):
        output.update(endings=[".md"], names_from="row_size")
    spec = _with_gate(before="session end", hands=hands)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(output)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["steps"][0]["if_fails"] = "When the write is denied, hand the text to the user"
    _only(sp.lint_spec(spec, TEMPLATES), f"{GATE_AT}: 'outcomes' lacks an answer with `allows: no` that takes the work back")


def test_a_gate_that_judges_no_finished_work_owes_no_way_back():
    assert _gate_errors(before="session end", hands="The plan in docs/orchard-guide.md") == []
    assert _gate_errors() == []  # it hands an output, and it stands before a task


def test_a_gate_knows_a_task_that_only_the_session_folder_holds(orchard):
    folder = _session_on_disk(orchard, ["PENDING"])
    (folder / "QZX-S01-01-03-Opus-CutRows.md").write_text("# Task\n", encoding="utf-8")
    spec = _with_gate(before="QZX-S01-01-03")
    assert _lint_in(orchard, spec) == []


def test_no_wrong_value_of_a_gate_a_verdict_or_an_item_ends_in_a_traceback(orchard):
    def full():
        spec = _with_gate(before="session end")
        spec["items"] += [dict(QUESTION), dict(POSTPONED), _decision('docs/orchard-guide.md "# Notes"')]
        spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes(*CODES)})
        spec["sprints"][0]["sessions"][0]["tasks"][0]["verdicts"] = [dict(VERDICT)]
        return copy.deepcopy(spec)  # the loop below writes into the lists of the samples

    paths = [p for p in _paths_of(full()) if {"gates", "items", "facts", "verdicts"} & set(p)]
    assert len(paths) > 80
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(_lint_in(orchard, spec), list), (path, value)


# ---- the steps, sizes, parts, commands and effects of version 2

def _changed(k, change, spec=None):
    """The sample after `change` edited the task at place `k`."""
    spec = spec or make_spec_2()
    change(spec["sprints"][0]["sessions"][0]["tasks"][k])
    return spec


def _task_errors(k, change, spec=None):
    return sp.lint_spec(_changed(k, change, spec), TEMPLATES)


def _set(*path, value):
    def change(task):
        owner = task
        for part in path[:-1]:
            owner = owner[part]
        owner[path[-1]] = value
    return change


def test_an_edited_file_that_no_step_reads_is_refused():
    for reads in ([{"path": "docs/orchard-guide.md", "part": "## Ledger", "for": "The words"}],
                  [{"path": "docs/", "use": "search", "for": "The words"}]):
        def change(task, reads=reads):
            task["steps"][0]["reads"], task["changes"][0]["step"] = reads, 1
        _only(_task_errors(1, change), _task_error(1, ".outputs[0]: no step reads docs/index-notes.md, which the task edits"))

    def by_command(task):
        task["steps"][0].update(runs=[{"command": "sed -n 1,9p docs/index-notes.md"}], if_fails="Keep the notes")
        task["steps"][0]["reads"][0]["path"], task["changes"][0]["step"] = "docs/orchard-guide.md", 1
        task["outputs"][0]["holds"][0]["from"] = "step 1: docs/orchard-guide.md"

    _only(_task_errors(1, by_command), _task_error(1, ".outputs[0]: no step reads docs/index-notes.md"))


def test_a_step_number_that_is_not_its_place_is_refused():
    _only(_task_errors(0, _set("steps", 1, "number", value=3)), _task_error(0, ".steps[1]: 'number' is 3 and must be 2"))
    assert _task_errors(0, _set("steps", 1, "number", value=2)) == []


@pytest.mark.parametrize("path,reason", [
    ("docs/*.md", "a glob"), ("docs/a.md, docs/b.md", "more than one path"), ("the notes of the parser", "prose"),
    ("docs/orchard-guide.md:12", "a line number"), ("docs/orchard-guide.md:12-40", "a line number"),
])
def test_a_read_and_a_check_name_one_path(path, reason):
    errors = _task_errors(0, _set("steps", 0, "reads", 0, "path", value=path))
    _only(errors, _task_error(0, ".steps[0].reads[0]: 'path' must be one file or folder, such as docs/guide.md, and "))
    assert reason in errors[0]
    errors = _task_errors(1, _set("criteria", 0, "checks", 0, "reads", value=["docs/index-notes.md", path]))
    _only(errors, _task_error(1, ".criteria[0].checks[0]: 'reads' must hold one file or folder in each entry"))
    assert reason in errors[0]


def test_a_check_that_reads_no_file_says_none():
    assert _task_errors(1, _set("criteria", 0, "checks", 0, "reads", value=["none"])) == []


@pytest.mark.parametrize("part", ["12", "line 12", "lines 10-40", "L10-L40", ":10", "Lines 3 to 9"])
def test_a_bare_line_number_is_no_part(part):
    _only(_task_errors(0, _set("steps", 0, "reads", 0, "part", value=part)),
          _task_error(0, ".steps[0].reads[0]: 'part' must be a heading, a symbol or quoted words, such as ## Ledger"))


def test_a_read_holds_one_part():
    for part in ("## Ledger, ## Keys", "## Ledger and ## Keys"):
        _only(_task_errors(0, _set("steps", 0, "reads", 0, "part", value=part)),
              _task_error(0, ".steps[0].reads[0]: 'part' must be one part; give each further part an entry of its own"))
    for part in ("## Keys and Rows", "parse_rows", '"a row of 3 cells"', "## 12"):
        assert _task_errors(0, _set("steps", 0, "reads", 0, "part", value=part)) == []


def test_a_read_says_what_the_step_takes_from_it():
    def change(task):
        del task["steps"][0]["reads"][0]["for"]
    _only(_task_errors(0, change), _task_error(0, ".steps[0].reads[0]: missing required key 'for'"))


@pytest.mark.parametrize("more", [
    {"runs": [{"command": "python tools/key.py"}]}, {"checks": ["C1"]},
])
def test_a_step_with_a_run_or_a_check_owes_if_fails(more):
    def change(task):
        task["steps"][0].update(more)
        task["criteria"][0]["id"] = "C1"
        task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    _only(_task_errors(1, change), _task_error(1, ".steps[0]: missing required key 'if_fails' (owed when"))


HAND_OFF = "Leave the file as it is. When the write is denied, hand the text to the user"


@pytest.mark.parametrize("path,reason", [
    (".claude/rules/keys.md", "lies below .claude/"), ("config/settings.json", "is a settings file"),
    ("../cider/docs/keys.md", "lies in another repository"),
])
def test_a_step_that_writes_a_guarded_file_owes_a_hand_off(path, reason):
    def change(task, **more):
        task["outputs"][0]["path"] = task["steps"][0]["reads"][0]["path"] = path
        task["steps"][0].update(more)
    errors = _task_errors(1, change)
    _only(errors, _task_error(1, f".steps[0]: missing required key 'if_fails': the step writes {path}, which {reason}"))
    assert "for example" in errors[0]
    errors = _task_errors(1, lambda task: change(task, if_fails="Keep the old text"))
    _only(errors, _task_error(1, f".steps[0]: 'if_fails' must say who writes {path} when the write is denied"))
    assert _task_errors(1, lambda task: change(task, if_fails=HAND_OFF)) == []


def test_a_nested_repository_is_another_repository(orchard):
    (orchard.root / ".git").mkdir()
    (orchard.root / "press" / ".git").mkdir(parents=True)
    (orchard.root / "press" / "keys.md").write_text("# Keys\n", encoding="utf-8")

    def change(task):
        task["outputs"][0]["path"] = task["steps"][0]["reads"][0]["path"] = "press/keys.md"
    _only(_lint_in(orchard, _changed(1, change)), _task_error(1, ".steps[0]: missing required key 'if_fails': the step writes press/keys.md"))


def test_only_the_step_that_writes_a_guarded_file_owes_the_hand_off():
    def change(task):
        task["outputs"][0]["path"] = task["steps"][0]["reads"][0]["path"] = ".claude/rules/keys.md"
        task["steps"][0]["if_fails"] = HAND_OFF
        task["steps"].append({"text": "Read the rows.", "reads": [{"path": "src/rows.py", "for": "The names"}]})
    assert _task_errors(1, change) == []


def test_a_step_that_gives_a_verdict_names_the_part_that_it_reads():
    def change(task):
        task["outputs"][0]["holds"] = [{"name": "Result", "kind": "status", "from": "step 1"}]
        task["verdicts"] = [dict(VERDICT)]
        task["criteria"][0]["outcomes"] = _outcomes("PASS", *BAD_WORDS)
        del task["steps"][0]["reads"][0]["part"]
    spec = make_spec_2()
    spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
    errors = _task_errors(1, change, spec)
    _only(errors, _task_error(1, ".steps[0].reads[0]: missing required key 'part': the step gives a verdict"))
    spec["sprints"][0]["sessions"][0]["tasks"][1]["steps"][0]["reads"][0]["part"] = "## Keys"
    assert sp.lint_spec(spec, TEMPLATES) == []


def _reads_the_notes(**more):
    def change(task):
        task["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "for": "The format", **more})
        task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    return change


def test_a_read_of_an_earlier_task_names_its_part():
    _only(_task_errors(1, _reads_the_notes()),
          _task_error(1, ".steps[0].reads[1]: missing required key 'part': QZX-S01-01-01 writes docs/parse-notes.md"))
    assert _task_errors(1, _reads_the_notes(part="## Row Format")) == []
    assert _task_errors(1, _reads_the_notes(use="search")) == []


def test_a_read_of_a_verdict_names_the_values_that_go_on():
    spec = _changed(0, lambda task: task["outputs"][1]["holds"].append(
        {"name": "Result", "kind": "status", "from": "step 1", "criterion": "C2"}))
    spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
    judging = spec["sprints"][0]["sessions"][0]["tasks"][0]
    judging["verdicts"], judging["criteria"][1]["outcomes"] = [dict(VERDICT)], _outcomes("PASS", *BAD_WORDS)
    _only(_task_errors(1, _reads_the_notes(part="Result"), copy.deepcopy(spec)),
          _task_error(1, ".steps[0].reads[1]: missing required key 'only_if': QZX-S01-01-01 gives the verdict Result"))
    assert _task_errors(1, _reads_the_notes(part="Result", only_if=["PASS"]), copy.deepcopy(spec)) == []
    assert _task_errors(1, _reads_the_notes(part="## Row Format"), copy.deepcopy(spec)) == []


def test_a_read_of_a_conditional_output_owes_if_absent():
    spec = _changed(0, lambda task: task["outputs"][1].update(when="the parser is new"))
    errors = _task_errors(1, _reads_the_notes(part="## Row Format"), copy.deepcopy(spec))
    assert any(e.startswith(_task_error(1, ".steps[0].reads[1]: missing required key 'if_absent'")) for e in errors), errors
    errors = _task_errors(1, _reads_the_notes(part="## Row Format", if_absent="End the task as done"), copy.deepcopy(spec))
    assert not any("if_absent" in e for e in errors), errors


# 2.6 bytes of plain text count as one token.
BIG = "x" * 62_400
KEPT = {"what": "docs/index-notes.md", "choice": "paged read", "why": "One table, and no split is planned"}


def _grown(orchard, name="index-notes.md", text=BIG):
    (orchard.root / "docs" / name).write_text(text, encoding="utf-8")


def test_an_edit_of_a_large_file_owes_an_over_limit_entry(orchard):
    _grown(orchard)
    owed = _task_error(1, ".over_limit: docs/index-notes.md holds 24,000 tokens today")
    _only(_lint_in(orchard, make_spec_2()), owed)  # its read has a `part`, and `adds_bytes` is typed

    def neither(task):
        del task["outputs"][0]["adds_bytes"], task["outputs"][0]["size_from"]
    errors = _lint_in(orchard, _changed(1, neither))
    assert len(errors) == 2 and errors[0].startswith(_task_error(1, ".outputs[0]: missing required key 'adds_bytes'")), errors
    assert errors[1].startswith(owed)
    searched = _changed(1, _set("steps", 0, "reads", 0, "use", value="search"))
    _only(_lint_in(orchard, searched), owed)
    assert _lint_in(orchard, _changed(1, _set("over_limit", value=[KEPT]))) == []


def test_the_limit_has_a_margin_of_five_percent(orchard):
    _grown(orchard, text="x" * 54_340)  # 20,900 tokens
    _only(_lint_in(orchard, make_spec_2()), _task_error(1, ".over_limit: docs/index-notes.md holds 20,900 tokens"))
    _grown(orchard, text="x" * 54_300)
    assert _lint_in(orchard, make_spec_2()) == []


def test_a_large_file_that_is_only_read_owes_an_entry_when_it_is_read_whole(orchard):
    _grown(orchard, "orchard-guide.md")
    assert _lint_in(orchard, make_spec_2()) == []

    def whole(task):
        del task["steps"][0]["reads"][0]["part"]
    _only(_lint_in(orchard, _changed(0, whole)), _task_error(0, ".over_limit: docs/orchard-guide.md holds 24,000 tokens"))
    spec = _changed(0, whole)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["steps"][0]["reads"][0]["use"] = "copy"
    assert _lint_in(orchard, spec) == []


def test_a_cap_replaces_the_limit_of_its_file(orchard):
    _grown(orchard)
    assert _lint_in(orchard, _changed(1, _set("outputs", 0, "cap", value="90000 bytes"))) == []
    _grown(orchard, text="row\n" * 100)
    _only(_lint_in(orchard, _changed(1, _set("outputs", 0, "cap", value="100 lines"))),
          _task_error(1, ".over_limit: docs/index-notes.md holds 100 lines today"))


NOTES = "docs/index-notes.md"


@pytest.mark.parametrize("earlier", [
    [[DELETE(NOTES)], [CREATE(NOTES)]], [[_move(NOTES, "docs/old.md")], [CREATE(NOTES)]], [[_move(NOTES, "docs/old.md"), CREATE(NOTES)]],
    [[EDIT(NOTES, split=["docs/more.md"])]], [[EDIT(NOTES, split=[NOTES, "docs/more.md"])]], [[_move("docs/orchard-guide.md", NOTES)]],
    [[DELETE("docs/")], [CREATE(NOTES)]], [[DELETE("docs/")], [CREATE("docs/")]],
])
def test_the_size_of_today_says_nothing_after_an_earlier_task_replaced_the_file(orchard, earlier):
    _grown(orchard)
    assert not [e for e in _life(*earlier, [EDIT(NOTES)], orchard=orchard) if f"task[{len(earlier)}]" in e]


@pytest.mark.parametrize("earlier", [[EDIT(NOTES)], [EDIT("docs/")], [CREATE("docs/new/")], [DELETE("docs/orchard-guide.md")], [EDIT("docs/orchard-guide.md", split=["docs/g.md"])]])
def test_the_size_of_today_counts_when_nobody_replaced_the_file(orchard, earlier):
    _grown(orchard)
    assert [e for e in _life(earlier, [EDIT(NOTES)], orchard=orchard) if e.startswith(_task_error(1, f".over_limit: {NOTES} holds"))]


def test_the_disk_shows_the_work_of_a_completed_task(orchard):
    _grown(orchard)
    tasks = [CREATE(NOTES)], [EDIT(NOTES)]
    _only(_life(*tasks, orchard=orchard, statuses=["COMPLETE", "PENDING"]), _task_error(1, f".over_limit: {NOTES} holds"))
    shutil.rmtree(orchard.plan)
    assert _life(*tasks, orchard=orchard, statuses=["IN_PROGRESS", "PENDING"]) == []


def test_a_large_file_that_an_earlier_task_replaces_can_be_read_whole(orchard):
    _grown(orchard, "orchard-guide.md")
    spec = _changed(1, lambda task: task["steps"][0]["reads"].append({"path": "docs/orchard-guide.md", "for": "The rows"}))
    assert len([e for e in _lint_in(orchard, copy.deepcopy(spec)) if ".over_limit: docs/orchard-guide.md" in e]) == 1
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append(_move("docs/index-notes.md", "docs/orchard-guide.md"))
    assert not [e for e in _lint_in(orchard, spec) if ".over_limit: docs/orchard-guide.md" in e]


@pytest.mark.parametrize("cap,owed", [
    ("{fact:row_size} bytes", False), ("{claim:K1} lines", False), ("90000  bytes", False), ("90000 bytes", False), ("60000  bytes", True), (None, True)])
def test_a_cap_that_cites_its_number_replaces_the_limit(orchard, cap, owed):
    _grown(orchard)
    given = {"cap": cap} if cap else {}
    assert len(_life([EDIT(NOTES, **given)], orchard=orchard)) == owed
    assert len(_life([EDIT(NOTES, section="## Rows"), EDIT(NOTES, section="## Keys", **given)], orchard=orchard)) == owed


@pytest.mark.parametrize("adds,owed", [
    (-40_000, False), ("-200 lines", False), ("0.4 x docs/index-notes.md", False), ("-0.5 x ./docs/index-notes.md", False), ("-0.5 x reads", False),
    ("-0.5 x docs/large.md", False), ("-0.9 x docs/orchard-guide.md", True), (-100, True), ("0.99 x docs/index-notes.md", True),
    (400, True), ("20 lines", True), ("1 x docs/index-notes.md", True), ("0.5 x docs/orchard-guide.md", True), (0, True),
])
def test_a_file_that_an_earlier_task_shortens_has_no_longer_its_size_of_today(orchard, adds, owed):
    _grown(orchard)
    _grown(orchard, "large.md")
    errors = _life([EDIT(NOTES, adds_bytes=adds)], [EDIT(NOTES)], orchard=orchard)
    assert len([e for e in errors if e.startswith(_task_error(1, f".over_limit: {NOTES} holds"))]) == owed, errors
    shutil.rmtree(orchard.plan, ignore_errors=True)
    done = _life([EDIT(NOTES, adds_bytes=adds)], [EDIT(NOTES)], orchard=orchard, statuses=["COMPLETE", "PENDING"])
    assert [e for e in done if e.startswith(_task_error(1, f".over_limit: {NOTES} holds"))]


@pytest.mark.parametrize("lines,cap,adds,owed", [
    (False, "50000 bytes", -20_000, False), (False, "50000 bytes", -13_000, True), (False, "50000 bytes", 0, True), (False, "50000 bytes", "0.5 x docs/index-notes.md", False),
    (False, "50000 bytes", "-20 lines", True), (False, "70000 bytes", 0, False), (False, "70000 bytes", 6_000, True),
    (True, "80 lines", "-30 lines", False), (True, "80 lines", "-10 lines", True), (True, "80 lines", -100, True),
    (False, None, -40_000, True),  # a whole read takes the file as it is before the edit
])
def test_a_cap_is_compared_with_the_size_after_the_typed_change(orchard, lines, cap, adds, owed):
    _grown(orchard, text="row\n" * 100 if lines else BIG)
    given = {"cap": cap} if cap else {}
    assert len(_life([EDIT(NOTES, adds_bytes=adds, **given)], orchard=orchard)) == owed
    if cap and adds == -20_000:  # two entries of one file cut it together
        assert _life([EDIT(NOTES, section="## Rows", adds_bytes=-10_000, cap=cap), EDIT(NOTES, section="## Keys", adds_bytes=-10_000)], orchard=orchard) == []


def test_no_typed_change_ends_the_size_rule_in_a_traceback(orchard):
    for text in (BIG, ""):
        _grown(orchard, text=text)
        for adds in (10 ** 400, -10 ** 400, "9" * 5000 + " lines", "9" * 5000 + " x docs/index-notes.md", "-1 x docs/index-notes.md", "-1 x \0", "-1 x docs/*.md", "-1 x ", None, True, [1]):
            for cap in ("50000 bytes", "9" * 5000 + " bytes", "50 lines"):
                tasks = [EDIT(NOTES, adds_bytes=adds)], [EDIT(NOTES, adds_bytes=500)], [EDIT(NOTES, adds_bytes=adds, cap=cap)]
                assert isinstance(_life(*tasks, orchard=orchard), list)


def test_two_files_with_one_name_are_two_files(orchard):
    readme = orchard.root / "README.md"

    def reads(path, spec=None):
        def change(task):
            task["outputs"][0]["path"] = "docs/index-notes.md"
            task["steps"][0]["reads"][0]["path"] = path
        return _changed(1, change, spec)
    owed = _task_error(1, ".outputs[0]: no step reads docs/index-notes.md")
    assert _lint_in(orchard, reads("index-notes.md")) == []
    (orchard.root / "index-notes.md").write_text("# Other\n", encoding="utf-8")
    assert [e for e in _lint_in(orchard, reads("index-notes.md")) if e.startswith(owed)]
    assert _lint_in(orchard, reads("./docs/index-notes.md")) == []

    # The large file is read whole beside an edit of the other one, and each needs an entry of its own.
    readme.write_text(BIG, encoding="utf-8")
    (orchard.root / "docs" / "README.md").write_text(BIG, encoding="utf-8")

    def both(*what):
        def change(task):
            task["outputs"].append(EDIT("docs/README.md"))
            task["steps"][0]["reads"] += [{"path": "README.md", "for": "The rows"}, {"path": "docs/README.md", "part": "## Rows", "for": "The rows"}]
            task["over_limit"] = [dict(KEPT, what=name) for name in what]
        return [e.split(" holds")[0] for e in _lint_in(orchard, _changed(1, change)) if ".over_limit" in e]
    at = _task_error(1, ".over_limit: ")
    assert sorted(both()) == [f"{at}README.md", f"{at}docs/README.md"]
    assert both("README.md") == [f"{at}docs/README.md"]
    assert both("docs/README.md") == [f"{at}README.md"]
    assert both("README.md", "docs/README.md") == []
    readme.unlink()
    assert both("README.md") == []


def test_a_command_names_the_file_that_has_the_name(orchard):
    def errors():
        return [e for e in _lint_in(orchard, _check_command("grep -c '^## ' index-notes.md")) if "'proves'" in e]
    assert errors() == []
    (orchard.root / "index-notes.md").write_text("# Other\n", encoding="utf-8")
    assert len(errors()) == 1


def test_a_folder_covers_an_output_below_it_with_its_own_name(orchard):
    for folder in ("web", "docs/web"):
        (orchard.root / folder).mkdir()
    up = {"site": sp.Site(orchard.root, None, []), "plan": {}, "sprint": {}, "session": {}, "folder": None}
    for command, path, named in (
            ("grep -r x web", "web/web/", True), ("grep -r x web", "web/web", True), ("grep -r x web", "web/a.md", True), ("grep -r x web", "web/sub/web/", True),
            ("grep -r x docs/web", "docs/web/docs/web", True), ("grep -r x web", "docs/web/", False), ("grep -r x web", "docs/web/a.md", True), ("grep -r x web", "webs/web", False)):
        assert sp._names_file(command, path, up, above=True) == named, (command, path)
        assert not sp._names_file(command, path, up), (command, path)

    def change(task):
        task["outputs"][0]["path"] = "web/web/"
        task["criteria"][0]["checks"][0].pop("proves", None)
        task["criteria"][0]["checks"][0]["command"] = "grep -r x web"
    assert [e for e in _lint_in(orchard, _changed(1, change)) if "'proves'" in e] == []


def _check_command(command):
    """The sample whose second task has a check with this command and no `proves`."""
    def change(task):
        check = task["criteria"][0]["checks"][0]
        check.pop("proves", None)
        check["command"] = command
    return _changed(1, change)


def test_a_change_names_its_output_by_the_full_path_first():
    task = {"outputs": [EDIT("README.md"), EDIT("docs/README.md"), EDIT("docs/a.md")]}
    for home, paths in ((["README.md"], ["README.md"]), (["docs/README.md"], ["docs/README.md"]), (["a.md"], ["docs/a.md"]),
                        (["README.md", "docs/README.md"], ["README.md", "docs/README.md"])):
        assert [out["path"] for out in sp._home_outputs({"home": home}, task)] == paths


@pytest.mark.parametrize("source,named", [
    ("{plugin_root}/references/x.md", None), ("`wc -c {plugin_root}/references/x.md`", None), ("{fact:row_size} and docs/gone.md", None),
    ("60 bytes/row of docs/index-notes.md", None), ("`wc -c docs/index-notes.md`: its bytes", None), ("wc -c <docs/index-notes.md", None),
    ("Half of docs/index-notes.md.", None), ("docs/index-notes.md: 60 bytes and/or more", None), ("docs/gone.md or docs/index-notes.md", None),
    ("60 bytes/row of docs/gone.md", "docs/gone.md"), ("`wc -c docs/gone.md`: its bytes", "docs/gone.md"), ("docs/gone.md and docs/lost.md", "docs/gone.md"),
    ("60 bytes/row", "bytes/row"), ("{fact:nowhere}/x.md", "{fact:nowhere}"), ("docs/index-notes.md and {fact:nowhere}", "{fact:nowhere}"),
])
def test_a_source_of_a_size_names_one_thing_that_can_be_measured(orchard, source, named):
    errors = _lint_in(orchard, _changed(1, _set("outputs", 0, "size_from", value=source)))
    assert errors == [] if named is None else (
        len(errors) == 1 and errors[0].startswith(_task_error(1, f".outputs[0]: 'size_from' names {named}, which "))), errors


@pytest.mark.parametrize("value,ok", [
    (400, True), (-400, True), (0, True), ("15 lines", True), ("1 line", True), ("-15 lines", True),
    ("120 lines like docs/index-notes.md", True), ("0.6 x docs/index-notes.md", True), ("0.6 x reads", True),
    (4.5, False), ("a few lines", False), ("15", False), ("15 bytes", False), ("half of reads", False), ("0.6 x", False),
    ("0.6 x docs/*.md", False),
])
def test_adds_bytes_has_four_forms(orchard, value, ok):
    errors = [e for e in _lint_in(orchard, _changed(1, _set("outputs", 0, "adds_bytes", value=value))) if "gets smaller" not in e]
    if ok:
        assert errors == []
    else:
        _only(errors, _task_error(1, ".outputs[0]: 'adds_bytes' must be "))


@pytest.mark.parametrize("value,start", [
    ("40000 bytes", None), ("400 lines", None), ("{fact:row_size} bytes", None), ("40000", "'cap' has no unit"),
    ("40 kilobytes", "the unit of 'cap' must be bytes or lines"), ("large", "'cap' must be a number"),
])
def test_a_cap_has_a_number_and_a_known_unit(value, start):
    errors = _task_errors(1, _set("outputs", 0, "cap", value=value))
    assert errors == [] if start is None else (len(errors) == 1 and errors[0].startswith(_task_error(1, f".outputs[0]: {start}"))), errors


def test_a_cap_or_a_number_owes_its_source(orchard):
    def change(task):
        task["outputs"][0].update(adds_bytes="9 lines", cap="400 lines")
        del task["outputs"][0]["size_from"]
    _only(_task_errors(1, change), _task_error(1, ".outputs[0]: missing required key 'size_from' (owed when `cap` is given)"))
    for value, start in (("docs/orchard-guide.md", None), ("{fact:row_size} + 800", None), ("a guess", "must name a measured file, a fact or a claim"),
                         ("{fact:nowhere}", "names {fact:nowhere}, which"), ("docs/gone.md", "names docs/gone.md, which")):
        errors = _lint_in(orchard, _changed(1, _set("outputs", 0, "size_from", value=value)))
        assert errors == [] if start is None else (
            len(errors) == 1 and errors[0].startswith(_task_error(1, f".outputs[0]: 'size_from' {start}"))), errors


@pytest.mark.parametrize("kind", ["split", "merge"])
def test_a_split_or_a_merge_takes_a_share_of_its_input(kind):
    def change(task, size="0.5 x docs/index-notes.md"):
        task["changes"] = [{"kind": kind, "old": "## Keys", "new": "## Keys", "search": "Keys", "keeps": ["The rows"],
                            "keeps_from": "docs/index-notes.md ## Keys at base"}]
        task["outputs"][0]["adds_bytes"] = size
    assert _task_errors(1, change) == []
    for size in (400, "20 lines"):
        _only(_task_errors(1, lambda task, size=size: change(task, size)),
              _task_error(1, f".outputs[0]: 'adds_bytes' must be a share, such as 0.5 x <path>, because a change of the kind {kind}"))


OWNER = {"name": "Owner", "kind": "column", "from": "step 1"}


def _with_part(part, rows=("Owner: >= 1",), **more):
    def change(task):
        task["outputs"][0]["holds"].append(part)
        if rows:
            task["outputs"][0]["rows"] = list(rows)
        task["steps"][0].update(more)
    return change


def test_a_table_column_without_a_source_is_refused():
    assert _task_errors(1, _with_part(OWNER)) == []
    _only(_task_errors(1, _with_part(_without(OWNER, "from"))), _task_error(1, ".outputs[0].holds[1]: missing required key 'from'"))
    for source in ("the list of owners", "step 4", "step 0"):
        _only(_task_errors(1, _with_part(dict(OWNER, **{"from": source}))),
              _task_error(1, ".outputs[0].holds[1]: 'from' must be `step <n>` or `step <n>: <read or command>`, with a step from 1 to 1"))


def test_a_part_whose_step_reads_and_runs_nothing_has_no_source():
    def change(task):
        task["steps"].append({"number": 2, "text": "Think of the owners."})
        _with_part(dict(OWNER, **{"from": "step 2"}))(task)
    _only(_task_errors(1, change), _task_error(1, ".outputs[0].holds[1]: 'from' names step 2, which reads and runs nothing"))


def test_a_part_names_its_source_when_the_step_has_several():
    more = {"runs": [{"command": "git shortlog -s"}], "if_fails": "Keep the notes"}

    def change(source):
        def edit(task):
            _with_part(dict(OWNER, **{"from": source}), **more)(task)
            task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md ## Keys"
        return edit
    assert _task_errors(1, change("step 1: git shortlog -s")) == []
    _only(_task_errors(1, change("step 1")), _task_error(1, ".outputs[0].holds[1]: 'from' must name the read or the command of step 1"))
    _only(_task_errors(1, change("step 1: docs/owners.md")), _task_error(1, ".outputs[0].holds[1]: 'from' must name the read or the command of step 1"))


def test_a_column_owes_a_row_count():
    _only(_task_errors(1, _with_part(OWNER, rows=())), _task_error(1, ".outputs[0]: missing required key 'rows' (owed when `holds` has a `column`)"))


@pytest.mark.parametrize("row,start", [
    ("Owner: = {fact:row_size}", None), ("Owner: >= 1", None), ("Owner: items of C1", None),
    ("Owner: 12", "'rows' must read `<column>: <count>`"), ("Owner: = 12", "'rows' must read `<column>: <count>`"),
    ("Owner", "'rows' must read `<column>: <count>`"), ("Owner: = {fact:nowhere}", "'rows' must cite a measured fact"),
    ("Owner: = {fact:module}", "'rows' must cite a measured fact"), ("Owner: items of C7", "'rows' must cite a criterion with `items`"),
    ("Tree: >= 1", "'rows' names the column Tree, which `holds` does not have"),
])
def test_a_row_count_has_a_source(row, start):
    def change(task):
        _with_part(OWNER, rows=(row,))(task)
        task["criteria"][0].update(id="C1", items=["Ann", "Bo"])
        task["criteria"][0]["checks"][0]["method"] = "Find each owner in the notes"
    spec = make_spec_2()
    spec["facts"].append({"id": "module", "kind": "name", "value": "parse_rows", "from": "assumption"})
    errors = _task_errors(1, change, spec)
    errors = [e for e in errors if "'id'" not in e]
    assert errors == [] if start is None else (len(errors) == 1 and errors[0].startswith(_task_error(1, f".outputs[0]: {start}"))), errors


def test_a_row_count_without_a_column_is_refused():
    _only(_task_errors(1, _set("outputs", 0, "rows", value=["Owner: >= 1"])), _task_error(1, ".outputs[0]: 'rows' names the column Owner"))


def test_a_code_file_in_home_of_a_change_owes_no_part():
    assert "holds" not in make_spec_2()["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]
    errors = _task_errors(0, _set("changes", 0, "home", value=["parse-notes.md"]))
    assert any(e.startswith(_task_error(0, ".outputs[0]: missing required key 'holds'")) for e in errors), errors


CHECK_AT = ".criteria[1].checks[0]"


def _check_errors(command, expect=("= 1",), **keys):
    def change(task):
        task["criteria"][1]["checks"][0].update(command=command, expect=list(expect), proves=["docs/parse-notes.md"], **keys)
    return _task_errors(0, change)


@pytest.mark.parametrize("command,start", [
    ('grep -c "<pattern>" src/load.py', "holds an open slot"), ("python tools/key.py {name}", "holds an open slot"),
    ("python tools/key.py {fact:nowhere}", "names {fact:nowhere}, which no fact"), ("python tools/key.py {claim:K9}", "names {claim:K9}, which no"),
    ("python -m pytest ...", "holds a word that is only `...`"), ('python -m pytest "..."', "holds a word that is only `...`"),
    ("python $TOOL", "uses $TOOL, which neither"), ('python "${TOOL}/a.py"', "uses $TOOL, which neither"),
    ("Grep 'row' over src", "must open with a program or a script"), ("Count the rows", "must open with a program or a script"),
    ("docs/index-notes.md", "must open with a program or a script"), ("--check src", "must open with a program or a script"),
    ("# count the rows", "must open with a program or a script"),
])
def test_a_command_that_cannot_run_as_typed_is_refused(command, start):
    _only(_check_errors(command, passes_on="<pattern>"), _task_error(0, f"{CHECK_AT}: 'command' {start}"))


@pytest.mark.parametrize("command", [
    "TOOL=tools/key.py; python $TOOL", 'for f in src/*.py; do python "$f"; done', "ls src | while read -r f; do test -s $f; done",
    "python $HOME/key.py", "python tools/key.py {fact:row_size}", "python {plugin_root}/scripts/key.py", "python $row_size",
    "grep -E 'a{2}' src/load.py", "grep '$TOOL' src/load.py", "python tools/key.py \\$TOOL", "./tools/key.sh src", "[ -s src/load.py ]",
    "MODE=x python tools/key.py", "go test ./...", "ls src/{load,save}.py", "Get-Content src/load.py", "! test -e src/load.py",
    '"C:/Program Files/key.exe" src', "cat ${TOOL:-none}", "cat<src/load.py", "PATH=$PATH:tools key",
    "$rows = 3; python tools/key.py $rows",
    "awk '{print $1}' a.txt", "awk '/x/{n++} END{print n+0}' a.py", "python -c \"print({'a': 1})\"", "sort <in.txt >out.txt",
    "jq '{a: .b}' f.json", "ls src | xargs -I{} echo {}", "git rev-parse HEAD^{commit}",
])
def test_a_command_that_can_run_as_typed_passes(command):
    assert _check_errors(command, passes_on="aa $TOOL") == []


@pytest.mark.parametrize("command,name", [
    ("$env:FOO = '1'; python x.py", None), ("$env:FOO='1'; python x.py", None), ("$env:FOO = '1'; python x.py $env:FOO", None),
    ('$env:FOO = "a;$env:FOO"; python x.py', None), ("${env:FOO} = '1'; python x.py ${env:FOO}", None), ("$env:FOO += 'a'; python x.py", None),
    ("$env:Foo = '1'; python x.py $env:FOO", None), ('$env:Path = "tools;$env:Path"; python x.py', None),
    ("echo $env:FOO", "FOO"), ("echo $env:FOO; $env:FOO = '1'", "FOO"), ("$env:BAR = '1'; echo $env:FOO", "FOO"), ("echo ${env:FOO}", "FOO"),
    ("python x.py ($env:FOO == 1)", "FOO"),
])
def test_a_command_sets_a_variable_of_the_environment_before_it_reads_it(command, name):
    errors = [e for e in _check_errors(command) if " uses $" in e]
    if name:
        _only(errors, _task_error(0, f"{CHECK_AT}: 'command' uses ${name}, which neither"))
    else:
        assert errors == []


@pytest.mark.parametrize("command,program", [
    ("A=1;wc -l a.md", "wc"), ("X=1;grep foo a.md", "grep"), ("A=1&&wc a.md", "wc"), ("A=1||wc a.md", "wc"), ("A=1|wc a.md", "wc"),
    ("A=1 wc -l a.md", "wc"), ("A=1; B=2;wc a.md", "wc"), ("A='x;y';wc a.md", "wc"), ('A="x;y"z;wc a.md', "wc"), ("A=$(ls; pwd);wc a.md", "wc"),
    ("A=$(ls $(pwd); pwd);wc a.md", "wc"), ("A=`ls; pwd`;wc a.md", "wc"), ("A=x\\;y;wc a.md", "wc"), ("A=(x y);wc a.md", "wc"), ("A=;wc a.md", "wc"),
    ("A=$(grep -c '(' b.md);wc a.md", "wc"), ("A=1;(wc a.md)", "wc"), ("A=1; ! wc a.md", "wc"), ("A=1;", None), ("A=1", None),
])
def test_an_unquoted_value_ends_at_a_separator(command, program):
    assert sp._program(command) == program


@pytest.mark.parametrize("command,program", [
    ('n="$(grep -c "a b" docs/a.md)"; test "$n" = 3', "test"), ("x=${y:-a b}; ls", "ls"), ('x="${y:-"a b"}"; ls', "ls"), ("A=$((1 + 2)) wc a.md", "wc"),
    ("# the rows\nwc a.md", "wc"), ("A=1 \\\n  wc a.md", "wc"), ("A=$(cat <<E\n)\nE\n); wc a.md", "wc"), ("A=$'it\\'s; x' wc a.md", "wc"),
    ("& 'C:/key tool.exe' x", "C:/key tool.exe"), ("`which python` x.py", "$(which python)"), ("if ls; then wc a.md; fi", "if"),
])
def test_a_value_ends_where_the_shell_ends_it(command, program):
    assert sp._program(command) == program
    assert sp._is_program(program)
    assert not [e for e in _check_errors(command) if "must open with" in e]


@pytest.mark.parametrize("command,names", [
    ("cat <<'E'\n$name\nE", []), ('cat <<"E"\n$name\nE', []), ("cat <<\\E\n$name\nE", []), ("cat <<E\n$name\nE", ["name"]), ("cat <<E\n\\$name\nE", []),
    ("cat <<E\nit's $name\nE", ["name"]), ("ls # $name", []), ("ls # it's\necho $name", ["name"]), ("echo a#$name", ["name"]),
    ("echo '$name'", []), ('echo "$name"', ["name"]), ("echo \"'$name'\"", ["name"]), ("echo $(echo $name)", ["name"]), ("echo `echo $name`", ["name"]),
    ("echo ${a:-$name}", ["name"]), ("echo $((name + $name))", ["name"]), ("[[ $name = a ]]", ["name"]), ("test $name = 3", ["name"]),
    ("bash -c 'echo $name'", []), ("bash <<'E'\necho $name\nE", []), ("echo $'$name'", []), ("ls > $name", ["name"]),
    ('read -d "" -r x; echo $x', []), ("read -p text x; echo $x $text", ["text"]), ("while IFS= read -r x; do echo $x; done", []),
    ("read -ra x; echo $x", []), ("mapfile -t x; echo $x", []), ("printf -v x 3; echo $x", []), ("printf x; echo $x", ["x"]),
    ("declare -i x; echo $x", []), ("declare -i x=3 y; echo $x $y", []), ("local x; echo $x", []), ("typeset x; echo $x", []), ("export x; echo $x", []),
    ("readonly x; echo $x", []), ("while getopts ab x; do echo $x; done", []), ("getopts ab x; echo $ab", ["ab"]), ("select x in a b; do echo $x; done", []),
    ("(( x = 3 )); echo $x", []), ("for ((x=0; x<3; x++)); do echo $x; done", []), ("(( x == 3 )); echo $x", ["x"]), ("echo ${x:=3} $x", []),
    ("foreach ($x in $rows) { ls $x }", ["rows"]), ("$rows | ForEach-Object { $x = 1; ls $x }", ["rows"]), ("[int]$x = 3; ls $x", []),
])
def test_only_a_name_that_the_shell_reads_is_a_variable(command, names):
    found = [re.search(r" uses \$(\w+),", e)[1] for e in _check_errors(command) if " uses $" in e]
    assert found == names


@pytest.mark.parametrize("command,names", [
    ("python x.py; exit $LastExitCode", []), ("python x.py $True $False", []), ("if ($Null -eq 1) { ls }", []), ("$Rows = 3; python x.py $rows", []),
    ("$rows = 3; python x.py $ROWS", []), ("foreach ($File in 1..3) { ls $file }", []), ("[int]$N = 3; python x.py $n", []),
    ("Rows=3; echo $rows", ["rows"]), ("read -r Rows; echo $rows", ["rows"]), ("for F in a; do ls $f; done", ["f"]), ("echo $home", ["home"]), ("echo $Rows; $ows = 3", ["Rows"]),
])
def test_only_a_name_of_powershell_has_no_case(command, names):
    found = [re.search(r" uses \$(\w+),", e)[1] for e in _check_errors(command) if " uses $" in e]
    assert found == names


@pytest.mark.parametrize("command,names", [
    ("source tools/env.sh; echo $rows", []), (". tools/env.sh && echo $rows", []), ("set -a; . ./.env; set +a; echo ${rows}", []), ('. ./.env; echo "$rows"', []),
    ("if ls; then source a.sh; fi; echo $rows", []), (". ./env.ps1; echo $env:ROWS", []), ("source $file; echo $rows", ["file"]),
    ("echo $rows; source a.sh", ["rows"]), ("echo $rows; source a.sh; echo $keys", ["rows"]), ("(source a.sh); echo $rows", ["rows"]),
    ("echo $(. a.sh; echo $keys) $rows", ["rows"]), ("bash -c 'source a.sh'; echo $rows", ["rows"]), ("source a.sh & echo $rows", ["rows"]),
    ("bash a.sh; echo $rows", ["rows"]), ("echo source a.sh; echo $rows", ["rows"]), ("source a.sh | cat; echo $rows", ["rows"]),
    ('eval "$(ssh-agent)"; echo $rows', []), ("eval ls; echo $rows", ["rows"]),
])
def test_a_sourced_file_may_set_any_name_behind_it(command, names):
    found = [re.search(r" uses \$(\w+),", e)[1] for e in _check_errors(command) if " uses $" in e]
    assert found == names


@pytest.mark.parametrize("command,opens", [
    ('& "C:/Program Files (x86)/Tool/tool.exe" src', True), ("& 'C:/R&D/tool.exe' src", True), ("[int]$n = (Get-Content a.md).Count; python x.py $n", True),
    ("[IO.File]::ReadAllBytes('a.md').Length", True), ("1..5 | ForEach-Object { ls }", True), ("[string[]]$rows = 'a'; ls $rows", True),
    ("[System.Collections.Generic.List[string]]::new()", True), ("[xml](Get-Content a.xml)", True), ("@(Get-ChildItem src).Count", True),
    ("[ -s a.md ]", True), ("[command] src", False), ("[Rows] of the table", False), ("5 rows", False), ("1. Count the rows", False), ("Rows (all) of src", False),
    ("(x86) tool", True), ('"Rows (all)" of src', False), ("\\(rows\\) of src", False),
])
def test_an_expression_of_powershell_opens_with_a_program(command, opens):
    assert (not [e for e in _check_errors(command) if "must open with" in e]) is opens


@pytest.mark.parametrize("command,counts", [
    ("(Get-ChildItem src -Filter *.py).Count", True), ("(Get-Content a.md | Measure-Object -Line).Lines", True), ("[IO.File]::ReadAllBytes('a.md').Length", True),
    ("(Get-Item a.md).Length", True), ("(Get-Content a.md).count", True), ("$rows = Get-Content a.md; $rows.Count", True), ("@(Get-ChildItem src).Count", True),
    ("(Get-ChildItem src).Where({ $_ }).Count", True), ("$n = (Get-Content a.md).Count", False), ("[int]$n=(Get-Content a.md).Count", False),
    ("if ((Get-Content a.md).Count -gt 3) { exit 1 }", False), ("(Get-Content a.md).Count -eq 3", False), ("(Get-Content a.md).Count > n.txt", False),
    ("(Get-Item a.md).Name", False), ("Get-Content a.md | measure-object -Line", True),
    ("wc -l < docs/a.md | tr -d ' '", True), ("grep -c row docs/a.md || echo 0", True), ("wc -l < docs/a.md | tr -d ' ' || echo 0", True),
    ("wc -l docs/a.md | awk '{print $1}'", True), ("wc -l docs/a.md | cut -d ' ' -f 1", True), ("(ls; wc -l a.md) | tr -d ' '", True), ("wc -l a.md |\n tr -d ' '", True),
    ("ls src | wc -l | xargs", True), ("wc -l a.md | tee n.txt", True), ("grep -c row a.md || exit 1", True),
    ("wc -l docs/a.md | tr -d ' ' > n.txt", False), ("cat docs/a.md | tr -d ' '", False), ("wc -l docs/a.md; echo done", False), ("wc -l docs/a.md && echo ok", False),
    ("wc -l docs/a.md | grep -q 3", False), ("wc -l docs/a.md | awk '{exit $1 > 3}'", False), ("grep -q row docs/a.md || echo 0", False), ("ls | sort", False),
])
def test_a_count_behind_a_filter_or_in_a_property_is_a_count(command, counts):
    assert sp._prints_count(command) is counts


@pytest.mark.parametrize("command,counts", [
    ("grep -c row src/load.py", True), ("grep -rc row src", True), ("wc -l src/load.py", True), ("ls src | wc -l", True),
    ("git -C src grep --count row", True), ("git rev-list --count HEAD", True), ("grep -c row src/load.py || true", True),
    ("grep -c row src/load.py 2>/dev/null", True),
    ("grep -q row src/load.py", False), ("wc -l src/load.py > size.txt", False), ("test $(grep -c row a) -eq 3", False),
    ("grep -e count src/load.py", False), ("python tools/key.py -c", False), ("(wc -l src/load.py)", True), ("ls src | xargs grep -c row", True),
    ("grep -c 'a > b' src/load.py", True), ("grep -c \"a; b\" src/load.py", True), ("wc -l src/load.py >&2", True), ("n=$(wc -l < src/load.py)", False),
    ("wc -l src/load.py  # the rows; > 3", True), ("wc -l \\\n src/load.py", True), ("grep -e -c src/load.py", False),
])
def test_a_program_that_prints_a_count_owes_expect(command, counts):
    def change(expect):
        def edit(task):
            task["steps"][1]["runs"] = [{"command": command, **({"expect": expect} if expect else {})}]
        return edit
    owed = _task_error(0, ".steps[1].runs[0]: 'expect' must state the count")
    for expect in (None, ["exit 0"]):
        errors = _task_errors(0, change(expect))
        if counts:
            _only(errors, owed)
        else:
            assert errors == []
    assert _task_errors(0, change([">= 0"])) == []


def test_each_place_that_holds_a_command_is_tested():
    slot = "python tools/key.py {name}"
    for path, where in (
        ((*TASK_1, "criteria", 0, "checks", 0, "command"), _task_error(0, ".criteria[0].checks[0]")),
        ((*TASK_1, "claims", 0, "command"), _task_error(0, ".claims[0]")),
        ((*TASK_1, "steps", 1, "runs"), _task_error(0, ".steps[1].runs[0]")),
        (("facts", 0, "command"), "plan.facts[0]"), (("items", 1, "check", "command"), "plan.items[1].check"),
        (("dependencies",), "plan.dependencies[0]"),
    ):
        value = {"runs": [{"command": slot}], "dependencies": [{
            "plan": "CiderPress", "artifact": "The press", "needs": "It runs", "command": slot, "expect": ["exit 0"]}]}.get(path[-1], slot)
        _only(sp.lint_spec(_spec_2_with(path, value), TEMPLATES), f"{where}: 'command' holds an open slot")
    _only(_item_errors(dict(DEFERRAL, owed_when={"command": slot, "expect": ["exit 0"]})), "plan.items[2].owed_when: 'command' holds an open slot")


PAID = {"step": 2, "kind": "paid", "target": "the grading service", "approval": "G1", "cost_expected": "3 USD", "cost_per_launch": "4 USD",
        "cost_total": "8 USD", "before": ["review: step 1, the code review", "rehearsal: QZX-S01-01-01, the free run",
                                          "condition: `git diff --quiet` expect exit 0"]}
UNDO = {"undo": "Copy the file, then `cp keys.bak keys`", "log": "docs/changes.md", "control": "cmp keys.bak keys"}


def _effect_errors(effect, runs=1, gate="QZX-S01-01-01", lint=None, **step):
    """The errors of the sample whose first task has one effect in its second step."""
    def change(task):
        task["effects"] = [effect]
        if effect.get("kind") == "settings":
            task["changes"][0]["cases"].append({"given": "the user set the key to off", "kind": "works", "result": "it stays off", "test": "test_parse.py::test_off"})
        del task["steps"][1]["checks"]
        task["steps"][1].update({"number": 2, "runs": [{"command": f"python tools/grade.py --part {k}"} for k in range(runs)], **step})
        if not task["steps"][1]["runs"]:
            del task["steps"][1]["runs"]
    spec = _changed(0, change, _with_gate(before=gate))
    return lint(spec) if lint else sp.lint_spec(spec, TEMPLATES)


EFFECT_AT = _task_error(0, ".effects[0]")


def test_a_paid_step_that_tests_no_condition_is_refused():
    assert _effect_errors(PAID) == []
    _only(_effect_errors(dict(PAID, before=PAID["before"][:2])), f"{EFFECT_AT}: 'before' lacks an entry `condition:`")
    _only(_effect_errors(dict(PAID, before=PAID["before"][1:])), f"{EFFECT_AT}: 'before' lacks an entry `review:`")


@pytest.mark.parametrize("key", ["kind", "target", "approval", "cost_expected", "cost_per_launch", "cost_total", "before"])
def test_a_paid_effect_owes_each_field(key):
    errors = _effect_errors(_without(PAID, key))
    assert any(e.startswith(f"{EFFECT_AT}: missing required key '{key}'") for e in errors), errors


@pytest.mark.parametrize("kind", ["hook", "settings", "delete"])
@pytest.mark.parametrize("key", ["undo", "log", "control"])
def test_a_change_of_a_foreign_file_owes_its_undo(kind, key):
    effect = {"step": 2, "kind": kind, "target": "config/keys.json", **UNDO}
    assert _effect_errors(effect) == []
    _only(_effect_errors(_without(effect, key)), f"{EFFECT_AT}: missing required key '{key}' (owed when `kind` is hook or settings or delete)")


def test_an_effect_outside_the_repository_owes_approval_cost_and_undo():
    outside = {"step": 2, "kind": "settings", "target": "~/.keys/settings.json", "approval": "G1", "cost_expected": "none", **UNDO}
    assert _effect_errors(outside) == []
    for key in ("approval", "cost_expected"):
        _only(_effect_errors(_without(outside, key)), f"{EFFECT_AT}: missing required key '{key}': ~/.keys/settings.json lies outside the repository")
    write = dict(outside, kind="outside write", target="../cider/keys.md")
    assert _effect_errors(write) == []
    for key in ("undo", "log", "control"):
        _only(_effect_errors(_without(write, key)), f"{EFFECT_AT}: missing required key '{key}': ../cider/keys.md lies outside the repository")
    service = dict(_without(write, "undo", "log", "control"), target="https://cider.example/keys")
    assert _effect_errors(service) == []


@pytest.mark.parametrize("kind,runs,ok", [
    ("paid", 0, False), ("paid", 1, True), ("paid", 2, False), ("run once", 0, False), ("run once", 2, False),
    ("live", 0, True), ("live", 1, True), ("live", 2, False), ("outside write", 2, True), ("outside write", 0, True),
])
def test_the_step_of_an_effect_holds_its_one_run(kind, runs, ok):
    errors = _effect_errors(dict(PAID, kind=kind), runs)
    if ok:
        assert errors == []  # a live step without a run acts by a tool call
    else:
        _only(errors, f"{EFFECT_AT}: step 2 holds {runs} entries in `runs`")


def test_an_effect_names_a_step_of_the_task():
    for step in (0, 3):
        _only(_effect_errors(dict(PAID, step=step)), f"{EFFECT_AT}: 'step' must name a step of the task, 1 to 2, got {step}")


@pytest.mark.parametrize("kind", ["paid", "live"])
def test_a_paid_or_live_effect_costs_something(kind):
    free = dict(_without(PAID, "cost_per_launch", "cost_total"), cost_expected="none")
    _only(_effect_errors(dict(free, kind=kind)), f"{EFFECT_AT}: 'cost_expected' must be a cost, because the kind is {kind}")
    assert _effect_errors(dict(free, kind="run once")) == []


def _costs(*costs):
    """The errors of the sample whose two tasks each have one paid effect with these three costs."""
    spec = _with_gate(before="QZX-S01-01-01")
    for task, cost in zip(spec["sprints"][0]["sessions"][0]["tasks"], costs, strict=True):
        last = len(task["steps"])
        task["steps"][-1].pop("checks", None)
        task["steps"][-1].update(number=last, runs=[{"command": "python tools/grade.py"}], if_fails="Report it")
        task["effects"] = [dict(PAID, step=last, before=["review: none, one line", "rehearsal: none, no stub exists", PAID["before"][2]],
                                **dict(zip(("cost_expected", "cost_per_launch", "cost_total"), cost, strict=True)))]
    spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    return sp.lint_spec(spec, TEMPLATES)


def test_costs_that_cannot_be_added_up_are_refused():
    second = _task_error(1, ".effects[0]")
    start = "must read `<number> <unit>`, such as `3 USD`"
    errors = _costs(("2-5 USD", "6 USD", "9 USD"), ("300K tokens", "7 USD", "8 USD"))
    assert len(errors) == 2, errors
    assert errors[0].startswith(f"{EFFECT_AT}: 'cost_expected' {start}") and errors[1].startswith(f"{second}: 'cost_expected' {start}")
    errors = _costs(("3 USD", "4 USD", "8 USD"), ("300000 tokens", "4 USD", "8 USD"))
    _only(errors, f"{second}: 'cost_expected' is in tokens, and the plan counts its costs in USD")
    assert _costs(("3 USD", "4 USD", "8 USD"), ("0.5 USD", "1 USD", "2.25 USD")) == []
    assert _costs(("1 token", "4 tokens", "8 tokens"), ("5 tokens", "5 tokens", "5 tokens")) == []


@pytest.mark.parametrize("cost,ok", [
    ("3 USD", True), ("0.75 EUR", True), ("40 GPU-hours", True), ("about 3 USD", False), ("~3 USD", False), ("3 to 5 USD", False),
    ("3 USD per run", False), ("3", False), ("USD 3", False), ("up to 3 USD", False), ("3 USD, at most", False), ("3-5 USD", False),
    ("{fact:row_size} USD", False),
])
@pytest.mark.parametrize("key", ["cost_expected", "cost_per_launch", "cost_total"])
def test_a_cost_is_one_number_and_one_unit(key, cost, ok):
    unit = cost.split()[-1]
    full = {name: f"4 {unit}" for name in ("cost_expected", "cost_per_launch", "cost_total")} if ok else {}
    errors = _effect_errors({**PAID, **full, key: cost})
    if ok:
        assert errors == []
    else:
        _only(errors, f"{EFFECT_AT}: '{key}' must read `<number> <unit>`")


def test_a_cost_of_none_stands_only_where_the_kind_allows_it():
    free = dict(_without(PAID, "cost_per_launch", "cost_total"), kind="run once", cost_expected="none")
    assert _effect_errors(free) == []
    assert _effect_errors(dict(free, cost_per_launch="none", cost_total="none")) == []
    _only(_effect_errors(dict(PAID, kind="run once", cost_total="none")), f"{EFFECT_AT}: 'cost_total' must read `<number> <unit>`")


def test_an_effect_that_costs_none_carries_no_other_cost():
    for word in ("none", "None"):
        free = dict(PAID, kind="run once", cost_expected=word)
        errors = _effect_errors(free)
        assert [e.split(" is ")[0] for e in errors] == [f"{EFFECT_AT}: '{key}'" for key in ("cost_per_launch", "cost_total")], errors
        assert all("'cost_expected' is none" in e for e in errors)
        _only(_effect_errors(dict(free, cost_per_launch="none")), f"{EFFECT_AT}: 'cost_total' is 8 USD, and 'cost_expected' is none")
        assert _effect_errors(dict(free, cost_per_launch="none", cost_total="None")) == []
        assert _effect_errors(_without(free, "cost_per_launch", "cost_total")) == []


@pytest.mark.parametrize("place,entry,ok", [
    (0, "review: none, the script is one line", True), (0, "review: none", False), (0, "review: none,", False), (0, "review: somebody", False),
    (0, "review: step 1", True), (0, "review: step 2", False), (0, "review: step 9", False),
    (1, "rehearsal: step 1, with a stub", True), (1, "rehearsal: a dry run", False),
    (2, "condition: `git diff --quiet` expect clean", False), (2, "condition: git diff --quiet", False),
    (2, 'condition: `git status` expect has "clean"', True), (2, "condition: `ls src | wc -l` expect = {fact:row_size}", True),
    (2, "condition: `git log {name}` expect empty", False), (2, "condition: none, nothing can change", False),
])
def test_each_entry_of_before_has_its_form(place, entry, ok):
    before = [entry if k == place else e for k, e in enumerate(PAID["before"])]
    errors = _effect_errors(dict(PAID, before=before))
    assert errors == [] if ok else (len(errors) == 1 and errors[0].startswith(EFFECT_AT)), errors


def test_an_entry_of_before_opens_with_one_of_three_words():
    _only(_effect_errors(dict(PAID, before=[*PAID["before"], "approval: the user"])),
          f"{EFFECT_AT}: 'before' must hold entries that open with review:, rehearsal: or condition:, got")


def test_the_approval_is_a_gate_before_this_task_or_an_earlier_one():
    start = f"{EFFECT_AT}: 'approval' must name a gate of this session whose `before` is this task or an earlier one, got"
    _only(_effect_errors(PAID, gate="QZX-S01-01-02"), start)
    assert any(e.startswith(start) for e in _effect_errors(PAID, gate="session end"))
    _only(_effect_errors(dict(PAID, approval="G2")), start)


def test_an_approval_before_an_earlier_task_holds():
    def change(task):
        task["effects"] = [dict(PAID, step=1, before=["review: none, one line", *PAID["before"][1:]])]
        task["steps"][0].update(runs=[{"command": "python tools/grade.py"}], if_fails="Report it")
        task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    assert _task_errors(1, change, _with_gate(before="QZX-S01-01-01")) == []


@pytest.mark.parametrize("target,start", [
    ("{fact:row_size}; none: stop and report", None), ("{fact:row_size}", "'target' must read `{fact:<id>}; none: <what happens>`"),
    ("{fact:row_size}; none:", "'target' must read"), ("{fact:module}; none: stop", "'target' must cite a measured fact"),
    ("{fact:nowhere}; none: stop", "'target' must cite a measured fact"),
    ("$TREE/rows", "'target' holds a shell variable"), ("${TREE}", "'target' holds a shell variable"), ("%TREE%/rows", "'target' holds a shell variable"),
    ("data/*.csv", "'target' holds a glob"), ("data/{a,b}.csv", "'target' holds a glob"), ("https://cider.example/rows?key=1", None),
    ("database: orchard: rows, keys", None),
])
def test_the_target_of_an_effect_is_one_known_thing(target, start):
    def lint(spec):
        spec["facts"].append({"id": "module", "kind": "name", "value": "parse_rows", "from": "assumption"})
        return sp.lint_spec(spec, TEMPLATES)
    errors = _effect_errors(dict(PAID, target=target), lint=lint)
    assert errors == [] if start is None else (len(errors) == 1 and errors[0].startswith(f"{EFFECT_AT}: {start}")), errors


def test_a_write_to_a_scratch_folder_is_no_effect():
    def lint(spec):
        spec["sprints"][0]["sessions"][0]["tasks"][0]["takes"] = [{"kind": "scratch", "name": "tmp/press", "freed_in": 2}]
        return sp.lint_spec(spec, TEMPLATES)
    for target in ("tmp/press", "tmp/press/rows.csv"):
        _only(_effect_errors({"step": 2, "kind": "delete", "target": target, **UNDO}, lint=lint),
              f"{EFFECT_AT}: 'target' lies in the scratch folder tmp/press of `takes`, so this is no effect; drop the entry")
    assert _effect_errors({"step": 2, "kind": "delete", "target": "tmp/presses", **UNDO}, lint=lint) == []


@pytest.mark.parametrize(("name", "commands", "ok"), [
    ("work/rows", ["rm -rf work/rows"], True), ("work/rows/", ["rm -rf ./work/rows"], True), ("work/rows", ["rm -rf work"], True),
    ("work/rows", ["bash -c 'rm -rf work/rows'"], True), ("work/rows", ["python -c \"import shutil; shutil.rmtree('work/rows')\""], True),
    ("{fact:folder}", ["rm -rf work/rows"], True), ("work/rows", ["rm -rf {fact:folder}"], True), ("work/rows", ["rm -rf {fact:folders}"], True),
    ("work/lines", ["rm -rf {fact:folders}"], False), ("$TMPDIR/rows", ["rm -rf $TMPDIR/rows"], True),
    ("work/rows", ["rm -rf work/rows-old"], False), ("work/rows", ["rm -rf old/work/rows"], False), ("work/rows", ["rm -f work/rows/a.md"], False),
    ("work/rows", ["ls work/rows"], False), ("work/rows", ["echo rm work/rows"], False), ("work/rows", ["rm -rf work/rows", "rm -rf work/rows"], False),
    ("work/rows", ["rm -rf work/rows", "rm -rf work/rows-old"], True),
])
def test_only_a_command_that_removes_the_scratch_folder_itself_frees_it(name, commands, ok):
    spec = make_spec_2()
    spec["facts"] += [{"id": "folder", "kind": "name", "value": "work/rows", "from": "assumption"},
                      {"id": "folders", "kind": "set", "value": ["work/keys", "work/rows"], "from": "assumption"}]

    def change(task):
        task["takes"] = [{"kind": "scratch", "name": name}]
        task["steps"] += [{"text": "Clean.", "runs": [{"command": command}], "if_fails": "Stop"} for command in commands]
    errors = _task_errors(0, change, spec)
    if ok:
        assert errors == []
    else:
        _only(errors, _task_error(0, ".takes[0]: missing required key 'freed_in' (owed when not exactly one step removes the scratch folder"))


@pytest.mark.parametrize(("command", "words"), [
    ("ls a{,.bak}", ["a", "a.bak"]), ("ls {a,b}{1,2}", ["a1", "a2", "b1", "b2"]), ("ls {a,b", ["{a,b"]), ("ls {a,{b,c}", ["{a,b", "{a,c"]), ("ls {a,b}}", ["a}", "b}"]), ("ls {}", ["{}"]),
    ("ls {3..1}", ["3", "2", "1"]), ("ls {1..5..2}", ["1", "3", "5"]), ("ls {-1..1}", ["-1", "0", "1"]), ("ls {a..c}", ["a", "b", "c"]), ("ls {a..3}", ["{a..3}"]), ("ls {1..99999}", ["{1..99999}"]),
    ("ls $(pwd)/{a,b}", ["$(pwd)/a", "$(pwd)/b"]), ("ls ${A}{b,c}", ["${A}b", "${A}c"]), ("ls --x={a,b}", ["--x=a", "--x=b"]), ("ls " + "{a,b}" * 40, ["{a,b}" * 40]),
    ("ls f" + "{a,b}" * 11, ["f" + "{a,b}" * 11]), ("ls {x,y{1..600}{a,b}}", ["{x,y{1..600}{a,b}}"]), ("ls {1..99999}{a,b}", ["{1..99999}{a,b}"]),
    ("ls {a,b}{x}", ["a{x}", "b{x}"]),
    ("ls " + "{a," * 5000, ["{a," * 5000])], ids=lambda value: str(value)[:24])
def test_a_brace_list_is_expanded_as_bash_does(command, words):
    part = sp._scan(command).parts[0]
    assert part.bare[1:] == words
    assert [word.outer for word in part.bare[1:]] == [word.replace("$(pwd)", "$()") for word in words]


def test_only_a_brace_list_of_a_bash_command_is_expanded():
    assert sp._scan("ls {a,b}", True).parts[0].bare[1:] == ["{a,b}"]
    assert sp._scan("X={a,b} ls").parts[0].words == ["X={a,b}", "ls"]
    assert sp._scan("[[ {a,b} == x ]]").parts[0].words[1] == "{a,b}"
    assert sp._scan("ls {a,b}").parts[0].typed == ["ls", "{a,b}"], "`typed` holds the text of the author"


@pytest.mark.parametrize(("command", "powershell", "programs"), [
    ("setsid rm -rf work", False, ["rm"]), ("stdbuf -oL rm work", False, ["rm"]), ("cmd /c del work", False, ["cmd", "del"]), ("cmd /k", False, ["cmd"]), ("cmd /d //c \"del work\"", False, ["cmd", "del"]),
    ("iex 'Remove-Item work'", True, ["iex", "Remove-Item"]), ("Invoke-Expression -Command 'Remove-Item a, b'", True, ["Invoke-Expression", "Remove-Item"]), ("iex", True, ["iex"])])
def test_the_command_behind_a_wrapper_is_read(command, powershell, programs):
    assert [part.bare[0] for part in sp._scan(command, powershell).parts] == programs


def test_a_publish_tests_each_check_of_the_live_step_before_it():
    live = dict(PAID, step=2, kind="live")
    push = dict(_without(PAID, "before"), step=3, kind="outside write", target="https://cider.example/rows")

    def lint(command="git push origin rows", live_command="python tools/grade.py", **more):
        """The errors of the push alone. The checks of a live step owe a record rule, which other cases test."""
        def change(task):
            task["steps"][1].update(runs=[{"command": live_command}])
            task["steps"].append({"text": "Send it.", "runs": [{"command": command}], "if_fails": "Report it"})
            task["effects"] = [live, dict(push, **more)]
        return [e for e in _task_errors(0, change, _with_gate(before="QZX-S01-01-01")) if e.startswith(at)]

    at = _task_error(0, ".effects[1]")
    first = "condition: `python -m pytest tests/test_parse.py` expect exit 0"
    second = "condition: `grep -c '^## Row Format' docs/parse-notes.md` expect = 1"
    assert lint(before=[first, second]) == []
    _only(lint(before=[first]), f"{at}: 'before' lacks a `condition:` with the command of the check C2.1 of live step 2")
    assert len(lint()) == 2
    assert lint(command="python tools/send.py") == []
    # The live step names the module or the notes, and the push sends the notes. A longer path that holds the name of an output is none.
    notes = "git push origin docs/parse-notes.md"
    for named, owed in (("src/orchard/parse.py", 0), ("./src/orchard/parse.py", 0), ("docs/parse-notes.md", 2), ("HEAD:docs/parse-notes.md", 2),
                        ("xsrc/orchard/parse.py", 2), ("src/orchard/parse.py.bak", 2), ("old/src/orchard/parse.pyc", 2), ("old/src/orchard/parse.py docs/parse-notes.md", 2), ("old/docs/parse-notes.md src/orchard/parse.py", 0),
                        ("orchard/parse.py", 0), ("parse-notes.md", 2), ("--out=docs/parse-notes.md", 2), ("$PWD/docs/parse-notes.md src/orchard/parse.py", 2),
                        ("$PWD/src/orchard/parse.py", 2)):
        assert len(lint(notes, f"python tools/grade.py {named}")) == owed, named
    # A file outside the repository may only look like an output, so such a name alone leaves each output open.
    for config, owed in (("~/.tool/src/orchard/parse.py", 2), ("../tool/src/orchard/parse.py", 2), ("$HOME/src/orchard/parse.py", 2), ("src/orchard/parse.py", 0),
                         ("~/.tool/docs/parse-notes.md src/orchard/parse.py", 2)):
        assert len(lint(f"./publish.sh --config {config}", "python tools/grade.py docs/parse-notes.md")) == owed, config


def test_a_step_names_an_output_by_its_path_and_not_by_that_of_a_copy(tmp_path):
    task = {"outputs": [{"path": "docs/rows.md"}, {"path": "docs/b.md"}, {"path": "pages/"}, {"path": "Outputs/note.md"}]}
    up = {"site": sp.Site(tmp_path, None, []), "plan": {}, "sprint": {"number": 1, "name": "Rows"}, "session": {"number": 2, "name": "Sort"}, "folder": None, "task": task}
    paths = [out["path"] for out in task["outputs"]]
    for text, named in (("cat old/docs/rows.md docs/b.md", ["docs/b.md"]), (f"cat {tmp_path.as_posix()}/docs/rows.md", ["docs/rows.md"]), ("cat /srv/docs/rows.md", paths),
                        ("cat rows.md", ["docs/rows.md"]), (r"cat docs\rows.md", ["docs/rows.md"]), ("cat pages/a.md", ["pages/"]), ("cat old/pages/a.md", paths),
                        ("git show HEAD:docs/rows.md", ["docs/rows.md"]), ("cat Session-02-Sort/Outputs/note.md", ["Outputs/note.md"]), ("cat Session-01-Sort/Outputs/note.md", paths)):
        assert sp._step_files({**task, "steps": [{"runs": [{"command": text}]}]}, 1, up) == named, text
        read = text.split()[-1]
        if "HEAD" not in text:
            assert sp._step_files({**task, "steps": [{"reads": [{"path": read}]}]}, 1, up) == named, read


@pytest.mark.parametrize("word,named", [
    ("$PWD/src/p.py", "src/p.py"), ("${PWD}/src/p.py", "src/p.py"), ('"$PWD/src/p.py"', "src/p.py"), ('"$PWD"/src/p.py', "src/p.py"), ("$env:ROOT\\src\\p.py", "src/p.py"), ("%CD%\\src\\p.py", "src/p.py"),
    ("../repo/src/p.py", "src/p.py"), ("../src/p.py", "src/p.py"), ("./../repo/src/p.py", "src/p.py"), ("~/repo/src/p.py", "src/p.py"), ("$X/a/b/src/p.py", "src/p.py"), ("$(pwd)/src/p.py", "src/p.py"),
    ('"$(git rev-parse --show-toplevel)"/src/p.py', "src/p.py"), ("`pwd`/src/p.py", "src/p.py"), ("--in=$PWD/src/p.py", "src/p.py"), ("@$PWD/src/p.py", "src/p.py"), ("$PWD/src/p.py:12", "src/p.py"),
    ("$X-old/src/p.py", "src/p.py"), ("$PWD/pages/a.md", "pages/"), ("$PWD/pages", "pages/"), ('"$PWD/my docs/a.md"', "my docs/a.md"), ("$PWD/Outputs/note.md", "Outputs/note.md"),
    ("$P/Sprint-01-Rows/Session-02-Sort/Outputs/note.md", "Outputs/note.md"), ("$P/Sprint-01-Rows/Session-01-Sort/Outputs/note.md", None), ("$P/Sprint-02-Days/Session-02-Sort/Outputs/note.md", None),
    ('$(dirname "$(pwd)")/src/p.py', "src/p.py"), ("${{ github.workspace }}/src/p.py", "src/p.py"), ("${X:=a}/src/p.py", "src/p.py"), ("file://$PWD/src/p.py", "src/p.py"),
    ("old/src/p.py", None), ("/srv/src/p.py", None), ("$PWD/src/p.pyc", None), ("$PWD/xsrc/p.py", None), ("$PWD/src/p.py.bak", None), ("$PWD/p.py", None), ("$PWD/pages.md", None), ("a/../old/src/p.py", None),
    ("$PWD/src/p.py/x", None), ("$PWD", None),
])
def test_a_step_names_an_output_behind_a_variable_or_a_parent_folder(tmp_path, word, named):
    paths = ["src/p.py", "docs/b.md", "pages/", "Outputs/note.md", "my docs/a.md"]
    task = {"outputs": [{"path": path} for path in paths]}
    up = {"site": sp.Site(tmp_path, None, []), "plan": {}, "sprint": {"number": 1, "name": "Rows"}, "session": {"number": 2, "name": "Sort"}, "folder": None, "task": task}

    def files(**step):
        return sp._step_files({**task, "steps": [step]}, 1, up)

    expected = [path for path in paths if path in ("docs/b.md", named)]
    assert files(runs=[{"command": f"python g.py {word} docs/b.md"}]) == expected
    if word[0] in "$~." and not {*" (="} & {*word}:
        assert files(reads=[{"path": word}, {"path": "docs/b.md"}]) == expected


@pytest.mark.parametrize("piece", ["$a", "$a ", "%a%", "%a", "${{", "../", "~/", "$(", "$(a)", "`", "` ", "${", "'", "src/p.py", "$a/src/", "a", "/", " ", "=$a/"])
def test_a_long_command_is_searched_for_an_output_in_linear_time(tmp_path, piece):
    task = {"outputs": [{"path": "src/p.py"}, {"path": "docs/"}], "steps": [{"runs": [{"command": (piece * 20000)[:20000]}]}]}
    up = {"site": sp.Site(tmp_path, None, []), "plan": {}, "sprint": {"number": 1}, "session": {"number": 2}, "folder": None, "task": task}
    start = time.perf_counter()
    sp._step_files(task, 1, up)
    assert time.perf_counter() - start < 5


def test_no_wrong_value_of_a_step_or_an_effect_ends_in_a_traceback(orchard):
    def full():
        spec = _with_gate(before="QZX-S01-01-01")
        tasks = spec["sprints"][0]["sessions"][0]["tasks"]
        tasks[0]["effects"] = [copy.deepcopy(PAID), dict(PAID, kind="live"), dict(PAID, kind="outside write", **UNDO)]
        tasks[0]["takes"] = [{"kind": "scratch", "name": "tmp/press", "freed_in": 2}]
        tasks[0]["steps"][1]["runs"] = [{"command": "git push", "expect": ["exit 0"]}]
        _with_part(dict(OWNER), rows=("Owner: = {fact:row_size}",))(tasks[1])
        tasks[1]["outputs"][0]["cap"] = "900 lines"
        _reads_the_notes(part="## Row Format")(tasks[1])
        return copy.deepcopy(spec)

    paths = [p for p in _paths_of(full()) if {"steps", "effects", "outputs", "takes", "facts", "gates", "claims", "criteria"} & set(p)]
    assert len(paths) > 150
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(_lint_in(orchard, spec), list), (path, value)


# ---- the criteria of version 2 and their checks

def _check_with(k, c, spec=None, **keys):
    """The errors of the sample after the first check of criterion `c` of task `k` changed. GONE drops a key."""
    def change(task):
        check = task["criteria"][c]["checks"][0]
        check.update(keys)
        for key in [name for name, value in keys.items() if value is GONE]:
            del check[key]
    return _task_errors(k, change, spec)


def _criterion_with(k, c, checks=None, spec=None, **keys):
    """The errors of the sample after criterion `c` of task `k` took these keys and, when given, these checks."""
    def change(task):
        task["criteria"][c].update(keys)
        if checks is not None:
            task["criteria"][c]["checks"] = checks
    return _task_errors(k, change, spec)


NOTES_AT = _task_error(0, ".criteria[1]")
NOTES_CHECK = f"{NOTES_AT}.checks[0]"
INDEX_AT = _task_error(1, ".criteria[0]")
INDEX_CHECK = f"{INDEX_AT}.checks[0]"
LISTS = {"command": "ls src/orchard/handlers", "expect": ["same as items"], "fails_on": "today", "proves": ["docs/index-notes.md"]}
COUNTED = {"id": "headings", "kind": "measured", "command": "grep -c '^## ' docs/index-notes.md", "counted": "The headings before the work"}


def _with_fact(**fact):
    spec = make_spec_2()
    spec["facts"].append({**COUNTED, **fact})
    return spec


def _unrun():
    """The sample whose first task says why nothing runs its module, so that a case may give C1 any command."""
    spec = make_spec_2()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["criteria"][0]["static_because"] = "No interpreter stands here"
    return spec


def test_a_criterion_without_a_check_is_refused():
    _only(_task_errors(0, _set("criteria", 1, value={"id": "C2", "text": "The loader handles empty files."})),
          f"{NOTES_AT}: missing required key 'checks'")


def test_a_check_owes_a_command_or_a_method():
    errors = _check_with(0, 0, command=GONE)
    assert any(e.startswith(_task_error(0, ".criteria[0].checks[0]: missing required key 'command'")) for e in errors), errors
    _only(_check_with(1, 0, reads=GONE), f"{INDEX_CHECK}: missing required key 'reads' (owed when `method` is given)")
    _only(_check_with(0, 1, owner="reviewer"), f"{NOTES_CHECK}: 'owner' must be one of runner, orchestrator")


# A second check, which says that the notes are there.
PRESENT = {"command": "python tools/key.py docs/index-notes.md", "expect": ["exit 0"], "fails_on": "today"}
GREPS = {"command": "grep -c TODO docs/index-notes.md", "expect": ["empty"], "fails_on": "today", **_sampled()}
WORDY = {"command": "grep -c '^## Key Order' docs/index-notes.md", "expect": ["= 1"], "expect_from": "docs/orchard-guide.md ## Ledger", "fails_on": "today",
         **_sampled("## Key Order")}


def _derived_checks(*checks, **criterion):
    """The errors behind `derive` when the second task has these checks in its one criterion."""
    def change(task):
        task["criteria"][0].update(checks=[dict(check) for check in checks], **criterion)
    return _completed(_changed(1, change))


def _passes_today(check):
    return {**check, "fails_on": "a copy without the part", "fails_with": "0"}


def test_a_task_whose_checks_all_pass_before_the_work_is_refused():
    start = _task_error(1, ": each check of the task passes on the tree that the task receives")
    assert _derived_checks(WORDY) == [] and _derived_checks(_passes_today(WORDY), WORDY) == []
    _only(_derived_checks(_passes_today(WORDY)), start)
    _only(_derived_checks(_passes_today(WORDY), dict(_passes_today(WORDY), command="grep -c 'Key' docs/index-notes.md")), start)
    _only(_derived_checks(WORDY, strength="report"), start)


@pytest.mark.parametrize("action", ["create", "edit", "delete", "move"])
def test_each_change_of_a_file_owes_a_check_that_fails_before_the_work(action):
    def change(task):
        task["outputs"][0].update(action=action, **({"moved_from": "docs/old-notes.md"} if action == "move" else {}))
        task["criteria"][0]["checks"] = [_passes_today(WORDY)]
    errors = [e for e in _completed(_changed(1, change)) if "each check of the task passes" in e]
    assert len(errors) == 1, errors


def test_a_task_that_writes_no_file_owes_no_check_that_fails_before_the_work():
    def change(task):
        task.update(outputs=[], changes=[])
        task["criteria"][0]["checks"] = [_passes_today(dict(WORDY, proves=["The part"]))]
    assert not [e for e in _completed(_changed(1, change)) if "each check of the task passes" in e]


def test_a_spec_before_derive_is_not_asked_for_a_check_of_the_kind_work():
    assert _criterion_with(1, 0, checks=[_passes_today(WORDY)]) == []


@pytest.mark.parametrize(("expects", "ok"), [
    ([["empty"]], False), ([['not "TODO"']], False), ([["<= 90"]], False), ([["= 0"]], False), ([["exit 1", "empty"]], False),
    ([["exit 0", 'not "TODO"']], True), ([["exit 0", "<= 90"]], True), ([["exit 0", "empty"]], False), ([["exit 0", "= 0"]], False),
    ([["exit 1", 'not "TODO"']], False), ([["exit 0", "<= 0"]], False), ([["empty"], ['not "FIXME"'], ["<= 90"]], False), ([[">= 0"]], False),
    ([["empty"], ["= 1"]], True), ([["empty"], [">= 1"]], True), ([['not "TODO"', 'has "Rows"']], True), ([[">= 1", "<= 90"]], True),
    ([["empty"], ["exit 0"]], True), ([["exit 1"]], True), ([["same as base"]], True), ([["<= {fact:row_size}"]], False),
    ([["empty"], ["= {fact:row_size}"]], True),
])
def test_a_criterion_of_absences_owes_a_check_that_something_is_present(expects, ok):
    checks = [dict(GREPS, command=f"python tools/key.py {k} docs/index-notes.md", expect=expect, expect_from="docs/orchard-guide.md ## Ledger", tool="key.py 1")
              for k, expect in enumerate(expects)]
    start = f"{INDEX_AT}: each check expects `empty`, `not`, 0 or an upper limit"
    errors = [e for e in _derived_checks(*checks) if "each check" in e]
    assert errors == [] if ok else (len(errors) == 1 and errors[0].startswith(start)), errors


def test_a_criterion_of_two_empty_searches_is_refused_and_a_third_check_repairs_it():
    second = dict(GREPS, command="grep -c FIXME docs/index-notes.md")
    _only(_derived_checks(GREPS, second), f"{INDEX_AT}: each check expects")
    assert _derived_checks(GREPS, second, WORDY) == []


# ---- the searched text, the earlier state and the order. The cases of these rules stand in `test_plan_lint_rules.py`

def test_a_searched_text_that_nothing_prints_is_refused(orchard):
    check = {"command": "grep -c 'exit code 3' docs/index-notes.md", "expect": [">= 1"], "expect_from": "docs/orchard-guide.md ## Ledger", "fails_on": "today"}

    def change(task):
        task["steps"][0]["text"] = "Write that the tool exits 3 on a bad row."
        task["criteria"][0]["checks"] = [dict(check)]
    assert any("no change, part, file of today or program of the command writes this text" in error for error in pf.derive(_changed(1, change), orchard.root))
    _only(_task_errors(1, change), f"{INDEX_CHECK}: missing required key 'literal_from': the check searches \"exit code 3\", and nothing says who writes this text")
    check.update(literal_from=["step 1"], passes_on="The tool exits 3.")
    _only(_task_errors(1, change), f"{INDEX_CHECK}: 'passes_on' is \"The tool exits 3.\", which does not hold the searched text \"exit code 3\"")
    check["passes_on"] = "It ends with exit code 3."
    assert _task_errors(1, change) == []


def test_a_git_status_without_its_options_and_paths_is_refused():
    check = {"command": "git status", "expect": ["exit 0"], "fails_on": "today", "proves": ["docs/index-notes.md"]}
    errors = _criterion_with(1, 0, [check])
    _only(errors, f"{INDEX_CHECK}: 'command' runs `git status` without `--porcelain` and `--untracked-files=all` and typed paths")
    assert errors[0].endswith("Write `git status --porcelain --untracked-files=all -- docs/index-notes.md`")
    assert _criterion_with(1, 0, [dict(check, command=errors[0].rpartition("Write `")[2][:-1])]) == []


def test_a_comparison_with_the_last_commit_is_refused_by_derive_alone():
    spec = _changed(1, lambda task: task["criteria"][0]["checks"].append(
        {"command": "git diff --stat", "expect": ["empty"], "fails_on": "a changed file", "fails_with": "1 file changed", "proves": ["docs/index-notes.md"]}))
    _only(_completed(spec), f"{INDEX_AT}.checks[1]: 'command' runs `git diff` without a fixed base")


def test_a_hash_that_a_later_step_makes_wrong_is_refused_with_the_step():
    def change(task):
        task["steps"] += [{"text": "Store the hash.", "if_fails": "Report it", "runs": [{"command": "sha256sum docs/index-notes.md > work/sum", "expect": ["exit 0"]}]},
                          {"number": 3, "text": "Write the rest."}]
        task["changes"][0]["step"] = 3
    start = _task_error(1, ".steps[1].runs[0]: step 2 stores the hash of docs/index-notes.md, and step 3 writes this file again")
    _only(_task_errors(1, change), start)
    copied = _changed(1, change)
    sp._plan_tasks(copied)[1]["steps"][1]["number"] = 2
    sp._plan_tasks(copied)[1]["criteria"][0]["checks"][0]["base"] = "copy in step 2"
    assert sp.lint_spec(copied, TEMPLATES) == []


def test_an_order_without_a_cause_is_refused_and_one_that_the_fields_give_is_dropped():
    spec, notes = _spec_2_with((*TASK_2, "depends_on", 0, "why")), []
    _only(sp.lint_spec(spec, TEMPLATES, notes=notes), _task_error(1, ".depends_on[0]: missing required key 'why'"))
    task = sp._plan_tasks(spec)[1]
    assert notes == [] and len(task["depends_on"]) == 1
    task["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "part": "## Row Format", "for": "The format"})
    task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"
    assert sp.lint_spec(spec, TEMPLATES, notes=notes) == [] and "depends_on" not in task
    _only(notes, _task_error(1, ".depends_on[0]: dropped the entry QZX-S01-01-01, because the fields give this order: QZX-S01-01-02 uses docs/parse-notes.md"))


def test_a_command_that_names_no_output_owes_proves():
    _only(_check_with(0, 0, proves=GONE), _task_error(0, ".criteria[0].checks[0]: missing required key 'proves'"))
    for command in ("python tools/key.py src/orchard/parse.py", "python -m pytest src", "python tools/key.py src/orchard/*.py", "ruff check ."):
        assert _check_with(0, 0, spec=_unrun(), proves=GONE, command=command) == []


@pytest.mark.parametrize("entry", [
    "exit 0", "= {fact:row_size}", ">= 0", "<= 0", "empty", 'has "## Row Format"', 'not "TODO"', "same as base", "same as {fact:row_size}",
])
def test_each_closed_form_of_expect_passes(entry):
    command = "python tools/key.py docs/parse-notes.md" if "row_size" not in entry else "wc -c docs/index-notes.md"
    assert _check_with(0, 1, command=command, expect=[entry, 'has "cells"'], expect_from=GONE, proves=["docs/parse-notes.md"],
                       fails_on="a copy without the heading", fails_with="0", passes_on="## Row Format of cells") == []


@pytest.mark.parametrize("entry", ["It passes", "3", "0 hits", "== 3", "has a heading", "same as before", "exit zero", 'seen "a heading"'])
def test_an_entry_of_expect_outside_the_closed_forms_is_refused(entry):
    _only(_check_with(0, 1, expect=[entry], expect_from=GONE), f"{NOTES_CHECK}: 'expect' ")


def test_expect_is_a_list():
    errors = _check_with(0, 1, expect="= 1")
    _only(errors, f"{NOTES_CHECK}: 'expect' must be a list of non-empty strings")


def test_a_check_against_a_claim_takes_the_command_of_the_claim():
    def change(task, **claim):
        task["claims"][0].update(id="K1", **claim)
        task["criteria"][0]["checks"] = [{"expect": ["same as {claim:K1}"], "fails_on": "a second reader", "fails_with": "2"}]
    assert _task_errors(0, change, _unrun()) == []

    def sourced(task):
        change(task, kind="behavior", source={"path": "docs/orchard-guide.md", "part": "## Ledger"}, commit="0a1b2c3", date="2030-01-15")
        del task["claims"][0]["command"]
    errors = _task_errors(0, sourced)
    assert any(e.startswith(_task_error(0, ".criteria[0].checks[0]: missing required key 'command'")) for e in errors), errors


def test_a_check_that_nobody_saw_fail_is_refused():
    check = {"command": "grep -c TODO docs/parse-notes.md", "expect": ["= 0", 'has "0"'], "expect_from": GONE, "passes_on": "0"}
    _only(_check_with(0, 1, **check), f"{NOTES_CHECK}: 'fails_on' is today, and docs/parse-notes.md does not exist before the work")
    _only(_check_with(0, 1, **dict(check, command="grep TODO docs/parse-notes.md", expect=["empty", 'has "0"'])), f"{NOTES_CHECK}: 'fails_on' is today")
    assert _check_with(0, 1, **check, fails_on="TODO: explain the cells", fails_with="1") == []
    _only(_check_with(0, 1, **check, fails_on=GONE), f"{NOTES_CHECK}: missing required key 'fails_on'")
    _only(_check_with(0, 1, **check, fails_on="TODO: explain the cells"), f"{NOTES_CHECK}: missing required key 'fails_with'")


def test_an_empty_result_on_a_file_of_today_may_fail_today(orchard):
    checks = [{"command": "grep -c 'Keys are sorted' docs/index-notes.md", "expect": ["= 0"], "fails_on": "today", **_sampled()}, PRESENT]
    assert _criterion_with(1, 0, checks) == []
    checks[0].update(command="python tools/key.py", proves=["docs/index-notes.md"], reads=["docs/keys.md"])
    spec = _changed(1, _set("criteria", 0, "checks", value=checks))
    _only(_lint_in(orchard, spec), f"{INDEX_CHECK}: 'fails_on' is today, and docs/keys.md does not exist before the work")
    (orchard.root / "docs" / "keys.md").write_text("", encoding="utf-8")
    assert _lint_in(orchard, spec) == []


def test_a_file_that_an_earlier_task_creates_exists_when_the_task_starts():
    checks = [{"command": "grep -c TODO docs/parse-notes.md", "expect": ["= 0"], "fails_on": "today", "proves": ["docs/index-notes.md"], **_sampled()}, PRESENT]
    assert _criterion_with(1, 0, checks) == []


def test_a_number_without_a_source_is_refused():
    tests = {"command": "python -m pytest tests/test_parse.py", "expect": ["= 47"]}
    _only(_check_with(0, 0, **tests), _task_error(0, ".criteria[0].checks[0]: missing required key 'expect_from'"))
    for number in ("<= 47", ">= 2", "= 0.5", "= -3"):
        _only(_check_with(0, 1, expect=[number, 'has "rows"'], expect_from=GONE, passes_on="## Row Format of rows"), f"{NOTES_CHECK}: missing required key 'expect_from'")
    for source in ("47", "I counted them", "The tests of today", "40 + 7", "items", "wc -l docs/orchard-guide.md"):
        _only(_check_with(0, 0, **tests, expect_from=source), _task_error(0, ".criteria[0].checks[0]: 'expect_from' must be"))


def test_two_commands_that_count_different_sets_are_refused():
    collected = _with_fact(id="tests", command="python -m pytest --collect-only tests/test_parse.py", counted="The tests of the parser")
    check = {"command": "python -m pytest tests/test_parse.py tests/test_index.py", "expect": ["= {fact:tests}"]}
    errors = _check_with(0, 0, copy.deepcopy(collected), **check)
    _only(errors, _task_error(0, ".criteria[0].checks[0]: 'expect' takes its number from {fact:tests}"))
    assert collected["facts"][1]["command"] in errors[0] and check["command"] in errors[0]
    for source in ("{fact:tests} + 3", "{fact:tests} + 3, the tests of the index", "({fact:tests} + {fact:row_size}) - 2"):
        assert _check_with(0, 0, copy.deepcopy(collected), **check, expect_from=source) == []
    typed = dict(check, expect=["= 47"], expect_from="{fact:tests}")
    _only(_check_with(0, 0, copy.deepcopy(collected), **typed), _task_error(0, ".criteria[0].checks[0]: 'expect' takes its number from"))
    _only(_check_with(0, 0, **check), _task_error(0, ".criteria[0].checks[0]: 'expect' names {fact:tests}, which no fact or claim holds"))


@pytest.mark.parametrize("command,ok", [
    ("grep -c '^## ' docs/index-notes.md", True), ("grep -c '^# ' docs/index-notes.md 2>/dev/null", True), ("grep -c x < docs/index-notes.md", True),
    ("grep -c '^## ' docs/index-notes.md docs/parse-notes.md", False), ("grep -ci '^## ' docs/index-notes.md", False),
    ("rg -c '^## ' docs/index-notes.md", False), ("cat docs/index-notes.md | wc -l", False), ("grep -c '^## ' docs", False),
])
def test_the_program_the_flags_and_the_paths_decide_what_a_command_counts(command, ok):
    checks = [{"command": command, "expect": ["= {fact:headings}"], "fails_on": "a copy without a heading", "fails_with": "0", **_sampled("## x")}]
    errors = _criterion_with(1, 0, checks, _with_fact())
    assert errors == [] if ok else (len(errors) == 1 and "takes its number from {fact:headings}" in errors[0]), errors


def test_the_pattern_of_a_search_does_not_count():
    assert sp._counts_alike("git grep -c old -- src", "git grep -c new -- src", None)
    assert not sp._counts_alike("git grep -c old -- src", "git grep -c old -- docs", None)
    assert not sp._counts_alike("grep -c -e old src/a.py", "grep -c -e old src/b.py", None)


@pytest.mark.parametrize("command,other,alike", [
    ("grep -c 42 a.md", "grep -c 43 b.md", False), ("grep -c 42 a.md", "grep -c x a.md", True), ("grep -c x a.md", "grep -c x b.md", False),
    ("git grep -c 42 a.md", "git grep -c 43 b.md", False), ("git -C sub grep -c 42 a.md", "git -C sub grep -c x a.md", True),
    ("git grep -c x -- src", "git grep -c x src", True), ("grep -c -e 42 a.md", "grep -c -e 43 a.md", True), ("grep -c -e42 a.md", "grep -c -ex a.md", True),
    ("grep -c -- -x a.md", "grep -c -- -y b.md", False), ("rg -c -g '*.md' x docs", "rg -c -g '*.md' y src", False),
    ("rg -c -g '*.md' x docs", "rg -c -g '*.py' x docs", False), ("rg -c --glob '*.md' 42 docs", "rg -c --glob '*.md' x docs", True),
    ("grep -m 5 -c x a.md", "grep -m 5 -c 42 a.md", True), ("grep -c x 42", "grep -c x 43", False),
    ("grep -c x a.md  # 42 rows", "grep -c x a.md  # 43", True), ("grep -c '# a' a.md", "grep -c '# b' b.md", False),
])
def test_a_number_is_a_pattern_or_a_file_by_its_place(command, other, alike):
    assert sp._counts_alike(command, other, None) is alike


@pytest.mark.parametrize("command", ["grep -m 5 -c x a.md", "grep -A 3 -c 42 a.md", "grep -cm 5 x a.md", "grep -c x a.md -B 2", "grep --max-count 5 -c x a.md"])
def test_the_value_of_a_search_option_is_no_file(command):
    ((_program, _flags, files),) = sp._counted_by(command)
    assert files == ["a.md"]


@pytest.mark.parametrize("command,other,alike", [
    ("grep -rc x src", "grep -r -c x src", True), ("grep -rc x src", "grep -cr x src", True), ("grep -rc x src", "grep --count -r x src", True),
    ("grep -rc x src", "grep --recursive --count x src", True), ("grep -c -A3 x a.md", "grep -c -A 3 x a.md", True),
    ("grep -c -A 3 x a.md", "grep -c --after-context=3 x a.md", True), ("grep -cm5 x a.md", "grep -c --max-count 5 y a.md", True),
    ("grep -c --include='*.py' x src", "grep -c --include '*.py' x src", True), ("rg -ci x src", "rg --ignore-case --count x src", True),
    ("git grep -ic x src", "git grep -c -i x src", True), ("grep -cex a.md", "grep -c -e y a.md", True),
    ("grep -rc x src", "grep -c x src", False), ("grep -rc x src", "grep -ic x src", False), ("grep -c -A3 x a.md", "grep -c -B3 x a.md", False),
    ("grep -cm5 x a.md", "grep -cm6 x a.md", False), ("grep -c --include='*.py' x src", "grep -c --include='*.md' x src", False),
    ("find d -name '*.md' | xargs grep -c x", "find d -name '*.md' | xargs grep -c y", True), ("find d | xargs grep -c x", "find d | grep -c x", False),
    ("find d | xargs grep -c x e", "find d | xargs grep -c x f", False), ("env A=1 grep -c x a.md", "env A=1 grep -c y a.md", True),
    ("sudo grep -c x a.md", "sudo grep -c y a.md", True), ("! grep -c x a.md", "! grep -c y a.md", True), ("sudo grep -c x a.md", "grep -c x a.md", False),
    ("sudo -u bob grep -c x a.md", "sudo -u ann grep -c x a.md", False), ("git -C sub grep -c x a.md", "git -C src grep -c x a.md", False),
    ("grep -c 'x y > z' docs/a.md", "grep -c 'q' docs/a.md", True), ('grep -c "x; y" docs/a.md', "grep -c q docs/a.md", True),
    ("grep -c x docs/a.md > n.txt", "grep -c x docs/a.md", True), ("grep -c x \\\n docs/a.md", "grep -c x docs/a.md", True),
    ('n="$(grep -c x a.md)"', 'n="$(grep -c y a.md)"', True), ('test "$(grep -c x a.md)" = 3', 'test "$(grep -c x b.md)" = 3', False),
    ("python - <<'E'\nprint(1)\nE", "python - <<'E'\nprint(2)\nE", False), ("find d -exec grep -c x f +", "find d -exec grep -c y f +", True),
])
def test_two_spellings_of_one_count_are_alike(command, other, alike):
    assert sp._counts_alike(command, other, None) is alike
    assert sp._counts_alike(other, command, None) is alike


@pytest.mark.parametrize("command,other,powershell,alike", [
    ("rg -c row docs\\a.md", "rg -c row docs/a.md", True, True), ("rg -c row docs\\a.md", "rg -c row docs/a.md", False, False),
    ('rg -c row "docs\\a.md"', "rg -c row docs/a.md", True, True), ("rg -c row .\\docs\\a.md", "rg -c row docs\\a.md", True, True),
    ("rg -c row docs\\a.md", "rg -c row docs\\b.md", True, False), ("rg -c 'a\\.b' docs\\a.md", "rg -c x docs/a.md", True, True),
    ("Get-Content docs\\a.md", "Get-Content docs/a.md", True, True),
])
def test_a_backslash_of_powershell_separates_folders(command, other, powershell, alike):
    assert sp._counts_alike(command, other, None, powershell) is alike


def test_the_shell_of_a_check_decides_how_its_command_is_read():
    for shell, count in (({"shell": "powershell"}, 0), ({"shell": "pwsh 7"}, 0), ({"shell": "bash"}, 1), ({}, 1)):
        checks = [{"command": "grep -c '^## ' docs\\index-notes.md", "expect": ["= {fact:headings}"], "fails_on": "a copy", "fails_with": "0",
                   "proves": ["docs/index-notes.md"], **shell}]
        assert len(_criterion_with(1, 0, checks, _with_fact())) == count, shell


def test_a_check_in_its_own_folder_counts_the_same_files():
    checks = [{"command": "grep -c '^## ' index-notes.md", "folder": "docs", "expect": ["= {fact:headings}"], "fails_on": "a copy", "fails_with": "0"}]
    assert _criterion_with(1, 0, checks, _with_fact()) == []


def test_a_number_of_a_run_owes_a_source_too():
    def runs(**run):
        return _set("steps", 1, "runs", value=[{"command": "wc -l docs/orchard-guide.md", "expect": ["= 47"], **run}])
    at = _task_error(0, ".steps[1].runs[0]")
    _only(_task_errors(0, runs()), f"{at}: missing required key 'expect_from'")
    _only(_task_errors(0, runs(expect_from="I counted them")), f"{at}: 'expect_from' must be")
    _only(_task_errors(0, runs(expect_from="items")), f"{at}: 'expect_from' must be")
    _only(_task_errors(0, runs(expect_from="{fact:row_size}")), f"{at}: 'expect' takes its number from {{fact:row_size}}")
    assert _task_errors(0, runs(expect_from="docs/orchard-guide.md ## Ledger")) == []


@pytest.mark.parametrize("command", [
    "test 12 -eq 12", "[ 12 -eq 12 ]", "echo PASS", "true", "printf '%s' done", "N=12; test $N -eq 12", "test {fact:row_size} -eq 12",
    "echo $((6 + 6))", "true && echo ok", "echo -e PASS", "echo 'a; python b'",
])
def test_a_command_that_compares_two_typed_values_is_refused(command):
    errors = _check_with(0, 0, spec=_unrun(), command=command)
    _only(errors, _task_error(0, ".criteria[0].checks[0]: 'command' "))
    assert "two typed values" in errors[0]


@pytest.mark.parametrize("command", [
    "test -s src/orchard/parse.py", "test -e Makefile", "test $(grep -c row data) -eq 12", 'test "$(git rev-parse HEAD)" = x',
    "for f in src/orchard/*.py; do test -s $f; done", "python tools/key.py", "echo 12 | python -m key", "env", "echo $(<Makefile)",
    "if python -m key; then echo ok; fi", "[ -s Makefile ]", "test 12 -eq $(git rev-list --count HEAD)",
])
def test_a_command_that_reads_the_repository_is_evidence(command):
    assert _check_with(0, 0, spec=_unrun(), command=command, **_sampled("a row")) == []


def test_a_source_that_the_task_writes_is_no_evidence():
    check = {"command": "grep -c '^## ' docs/index-notes.md", "expect": ["= 2"], "fails_on": "a copy", "fails_with": "0"}
    made = _with_fact(id="made", kind="handoff", made_by="QZX-S01-01-02 step 1", counted="number: the headings, the tree, one heading")

    def errors(source):
        return _criterion_with(1, 0, [dict(check, expect_from=source)], copy.deepcopy(made))
    for source in ("docs/index-notes.md ## Keys", "## Key Order", "{fact:made} + 1", "docs/index-notes.md at base"):
        _only(errors(source), f"{INDEX_CHECK}: 'expect_from' names the work of the task itself")
    for source in ("docs/index-notes.md ## Keys at base", "docs/index-notes.md ## Keys at 0a1b2c3", "docs/parse-notes.md ## Row Format"):
        assert errors(source) == []
    for source, ok in (("docs/index-notes.md ## Keys", False), ("grep '^- ' docs/index-notes.md", False), ("{fact:made}", False),
                       ("docs/index-notes.md ## Keys at base", True), ("git show 0a1b2c3:docs/index-notes.md", True)):
        found = _criterion_with(1, 0, [copy.deepcopy(LISTS)], copy.deepcopy(made), items_from=source)
        assert found == [] if ok else (len(found) == 1 and found[0].startswith(f"{INDEX_AT}: 'items_from' names the work of the task")), found


def test_the_members_that_a_change_keeps_come_from_outside_the_task():
    def keeps(source):
        return _set("changes", 0, value={"kind": "shorten", "old": "Keys are sorted.", "new": "Sorted.", "search": "sorted",
                                         "keeps": ["Keys are sorted"], "keeps_from": source})
    _only(_task_errors(1, keeps("docs/index-notes.md ## Keys")), _task_error(1, ".changes[0]: 'keeps_from' names the work of the task itself"))
    assert _task_errors(1, keeps("docs/index-notes.md ## Keys at base")) == []


def test_an_end_of_a_path_is_no_output_when_another_file_has_that_name(orchard):
    (orchard.root / "README.md").write_text("# Notes\n", encoding="utf-8")
    spec = _changed(1, _set("criteria", 0, "items_from", value="README.md ## Keys"))
    task = spec["sprints"][0]["sessions"][0]["tasks"][1]
    task["criteria"][0]["checks"] = [copy.deepcopy(LISTS)]
    task["outputs"].append({"path": "docs/README.md", "action": "create", "adds_bytes": "9 lines", "holds": [{"name": "## Keys", "from": "step 1"}]})
    task["changes"][0]["home"] = ["index-notes.md"]
    assert _lint_in(orchard, spec) == []


FULL = {"text": "All 12 handlers are listed.", "items_from": "git ls-files src/orchard/handlers"}
FLOOR = {"command": "grep -c '^- ' docs/index-notes.md", "expect": [">= 12"], "expect_from": "docs/orchard-guide.md ## Handlers",
         "fails_on": "a copy without the list", "fails_with": "0"}


@pytest.mark.parametrize("text,exact", [
    ("a maximum of 3 open rows", False), ("a minimum of 3 rows", False), ("between 3 and 5 rows", False), ("3 or more rows", False),
    ("3 or fewer rows", False), ("up to 3 rows", False), ("no more than 3 rows", False), ("no fewer than 3 rows", False), ("from 3 to 5 rows", False),
    ("3 to 5 rows", False), ("between two rows and five rows", False), ("3 rows or more", False), ("3 rows at most", False), ("3+ rows", False),
    ("a maximum number of 3 rows", False), ("max. 3 rows", False), (">= 3 rows", False), ("around 3 rows", False), ("\u2264 3 rows", False), ("as many as 3 rows", False),
    ("3 rows", True), ("All twelve rows", True), ("3 rows and at most 2 notes", True), ("at least 2 notes and 3 rows", True),
    ("between 3 and 5 notes in 7 files", True), ("a link between 2 tables", True), ("3 rows from 5 files", True), ("3 of the 5 rows or 2 more", True),
    ("Section 3 holds the rules", False), ("steps 3 and 4 pass", False), ("Sections 3, 4 and 5 hold the rules", False), ("row 3", False), ("table 2", False),
    ("3\u20135 rows", False), ("3 \u2013 5 rows", False), ("steps 3\u20134 pass", False), ("10 KB or smaller", False), ("10 KB or larger", False),
    ("The blocks 1.1\u20131.5 stand", False), ("Steps 2.2\u20132.4 read well", False), ("Steps 2 and 2.4 read well", False),
    ("The script checks 3 rows", True), ("Section 3 holds 4 rules", True), ("steps 3 and 4 write 7 rows", True), ("The table holds 2 rows", True),
    ("The 12 handlers run at least once", True),
])
def test_a_limit_is_no_exact_number(text, exact):
    assert sp._states_count(text) is exact


def test_a_full_list_that_only_a_lower_limit_checks_is_refused():
    start = f"{INDEX_CHECK}: 'expect' holds only a limit"
    _only(_criterion_with(1, 0, [FLOOR], text=FULL["text"]), start)
    _only(_criterion_with(1, 0, [FLOOR], text="All twelve handlers are listed."), start)
    _only(_criterion_with(1, 0, [FLOOR, LISTS], **dict(FULL, text="The handlers are listed.")), start)
    assert _criterion_with(1, 0, [dict(FLOOR, expect=[">= 1"]), LISTS], **FULL) == []
    assert _criterion_with(1, 0, [dict(FLOOR, expect=["= 12"])], text=FULL["text"]) == []
    for text in ("At least 12 handlers are listed.", "The notes list the handlers.", "Step 3 lists the handlers.", "Check 79 passes.", "The list has no more than 12 rows."):
        assert _criterion_with(1, 0, [FLOOR], text=text) == []


def test_a_limit_from_a_cap_is_allowed():
    def change(cap):
        def edit(task):
            if cap:
                task["outputs"][0]["cap"] = "90 lines"
            task["criteria"][0].update(text="The 12 rows fit.", checks=[
                dict(FLOOR, command="wc -l docs/index-notes.md", expect=["exit 0", "<= 90"], expect_from="cap of docs/index-notes.md")])
        return edit
    assert _task_errors(1, change(True)) == []
    errors = _task_errors(1, change(False))
    assert any("'expect_from' must be" in e for e in errors), errors


def test_a_list_owes_a_comparison_of_its_members():
    _only(_criterion_with(1, 0, [dict(FLOOR, expect=["= 12"])], **FULL), f"{INDEX_AT}: 'items_from' owes a check with `same as items`")
    assert _criterion_with(1, 0, [LISTS], **FULL) == []
    method = make_spec_2()["sprints"][0]["sessions"][0]["tasks"][1]["criteria"][0]["checks"][0]
    _only(_criterion_with(1, 0, [method], **FULL), f"{INDEX_AT}: 'items_from' owes a check with `same as items`")
    assert _criterion_with(1, 0, [dict(method, method="Find each handler in the notes")], **FULL) == []


def test_an_item_that_no_check_names_is_refused():
    check = {"command": "grep -e load docs/index-notes.md", "expect": ['has "save"'], "fails_on": "a copy", "fails_with": "load", **_sampled("load and save")}
    _only(_criterion_with(1, 0, [check], items=["load", "save", "drop"]), f"{INDEX_AT}: 'items' holds drop, which no check compares")
    assert _criterion_with(1, 0, [check], items=["load", "save"]) == []
    assert _criterion_with(1, 0, [check, LISTS], items=["load", "save", "drop"]) == []


@pytest.mark.parametrize("source", [
    "the changes of this task", "the edits of the plan", "task.changes", "plan.items", "outputs", "QZX-S01-01-01", "{fact:handlers}",
    "All of them",
])
def test_a_list_that_the_plan_made_is_no_source(source):
    spec = _with_fact(id="handlers", kind="set", value=["load", "save"], **{"from": "assumption"})
    spec["facts"][-1] = {k: v for k, v in spec["facts"][-1].items() if k not in ("command", "counted")}
    _only(_criterion_with(1, 0, [dict(LISTS, command="git diff --name-only")], spec, items_from=source),
          f"{INDEX_AT}: 'items_from' must name a file part or a command of the repository")


@pytest.mark.parametrize("source", ["items.md ## Handlers", "docs/handlers.md", "`ls src/orchard/handlers`", "jq .handlers data/orchard.json"])
def test_a_file_part_or_a_command_gives_a_list(source):
    assert _criterion_with(1, 0, [LISTS], items_from=source) == []


@pytest.mark.parametrize("source", ["convention: src/orchard/registry.py HANDLERS", 'requirement: "load and save"'])
def test_a_set_with_a_source_outside_the_plan_gives_a_list(source):
    spec = make_spec_2()
    spec["facts"].append({"id": "handlers", "kind": "set", "value": ["load", "save"], "from": source})
    assert _criterion_with(1, 0, [LISTS], spec, items_from="{fact:handlers}") == []


ENDINGS = [{"value": "one file", "then": "this task ends"}, {"value": "two files", "then": "QZX-S01-01-02 reads both"}]


def test_a_criterion_of_an_output_with_split_owes_each_ending():
    def split(outcomes=None):
        def change(task):
            task["outputs"][0].update(split=["index-notes-a.md", "index-notes-b.md"])
            task["over_limit"] = [dict(KEPT, choice="split")]
            if outcomes:
                task["criteria"][0]["outcomes"] = outcomes
        return change
    _only(_task_errors(1, split()), f"{INDEX_AT}: missing required key 'outcomes' (owed when its output has `when` or `split`)")
    _only(_task_errors(1, split(ENDINGS[:1])), f"{INDEX_AT}: 'outcomes' holds one value")
    _only(_task_errors(1, split([ENDINGS[0], dict(ENDINGS[0])])), f"{INDEX_AT}: 'outcomes' holds one value")
    _only(_task_errors(1, split([ENDINGS[0], {"value": "two files"}])), f"{INDEX_AT}.outcomes[1]: missing required key 'then'")
    assert _task_errors(1, split(ENDINGS)) == []


def test_a_criterion_of_a_conditional_part_or_change_owes_outcomes():
    _only(_task_errors(0, _set("outputs", 1, "when", value="the format is new")),
          f"{NOTES_AT}: missing required key 'outcomes' (owed when its output has `when` or `split`)")
    _only(_task_errors(0, _set("outputs", 0, "when", value="no parser stands there")),
          _task_error(0, ".criteria[0]: missing required key 'outcomes' (owed when its output has `when` or `split`)"))


def test_a_criterion_that_judges_a_verdict_accepts_each_of_its_words():
    def judged(outcomes=None):
        spec = make_spec_2()
        spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["verdicts"] = [dict(VERDICT)]
        task["outputs"][1]["holds"].append({"name": "Result", "kind": "status", "from": "step 1", "criterion": "C2"})
        if outcomes:
            task["criteria"][1]["outcomes"] = _outcomes(*outcomes)
        return sp.lint_spec(spec, TEMPLATES)
    _only(judged(), f"{NOTES_AT}: missing required key 'outcomes' (owed when it judges a verdict)")
    _only(judged(["PASS", "FAIL", "BLOCKED", "PARTIAL"]), f"{NOTES_AT}: 'outcomes' lacks UNCERTAIN, a word of the verdict Result")
    assert judged(["PASS", *BAD_WORDS]) == []


@pytest.mark.parametrize("status,owed", [("PARTIAL", True), ("go on", True), ("BLOCKED", False)])
def test_a_criterion_whose_step_may_end_in_part_owes_outcomes(status, owed):
    errors = _task_errors(0, _set("steps", 0, "fail_status", value=status))
    if owed:
        _only(errors, _task_error(0, ".criteria[0]: missing required key 'outcomes' (owed when a step of its change may end PARTIAL or go on)"))
    else:
        assert errors == []


def test_no_wrong_value_of_a_criterion_ends_in_a_traceback(orchard):
    def full():
        spec = _with_fact()
        spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
        task = spec["sprints"][0]["sessions"][0]["tasks"][1]
        task["verdicts"] = [dict(VERDICT)]
        task["outputs"][0].update(split=["a.md", "b.md"], cap="90 lines")
        task["steps"][0]["fail_status"] = "PARTIAL"
        task["claims"] = [{"id": "K1", "kind": "figure", "statement": "Two", "command": "wc -l docs/a.md", "counted": "Lines"}]
        task["criteria"][0].update(FULL, items=["load"], outcomes=copy.deepcopy(ENDINGS), checks=[
            copy.deepcopy(LISTS), dict(FLOOR, expect_from="{fact:headings} + 2", folder="docs"),
            {"expect": ["same as {claim:K1}"], "fails_on": "today"}])
        task["changes"][0].update(keeps=["one"], keeps_from="docs/a.md ## B")
        return copy.deepcopy(spec)

    paths = [p for p in _paths_of(full()) if {"facts", "criteria", "changes", "outputs", "verdicts", "claims", "steps"} & set(p)]
    assert len(paths) > 100
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(_lint_in(orchard, spec), list), (path, value)


# ---- the runs of a version 2 task: executed outputs, measured outcomes and run records

LOADS = {"path": "db/load.sql", "action": "create", "adds_bytes": "40 lines"}
LOAD_AT = _task_error(1, ".outputs[1]: ")


def _executed(*checks, output=None, **criterion):
    """The errors of the sample whose second task also makes `db/load.sql`, with these checks behind its criterion C2."""
    def change(task):
        task["outputs"].append(copy.deepcopy(output or LOADS))
        task["outputs"][0]["holds"][0]["criterion"] = "C1"
        task["changes"][0].update(home=["docs/index-notes.md"], criterion="C1")
        path = task["outputs"][1]["path"]
        task["changes"].append({"kind": "add", "new": "load_rows", "home": [path], "step": 1, "criterion": "C2",
                                "wired_at": ["src/orchard/index.py index_rows"],
                                "cases": [{"given": "one row", "kind": "works", "result": "one row", "test": "test_load.py::test_row"},
                                          {"given": "none", "kind": "fails", "result": "no input can fail", "test": "none"}]})
        task["criteria"][0]["id"] = "C1"
        task["criteria"].append({"id": "C2", "text": "The query loads the rows.", "checks": [
            {"expect": ["exit 0"], "fails_on": "today", **check} for check in checks], **criterion})
    return _task_errors(1, change)


def test_a_query_that_only_a_text_search_checks_is_refused():
    search = {"command": "grep -c SELECT db/load.sql", "expect": [">= 1"], "expect_from": "docs/orchard-guide.md ## Ledger", **_sampled("SELECT a")}
    _only(_executed(search), f"{LOAD_AT}no check runs db/load.sql")
    assert _executed(search, static_because="No database stands on this machine") == []
    _only(_executed(search, static_because="none"), _task_error(1, ".criteria[1]: 'static_because' must say why nothing can run"))
    assert _executed(search, {"command": "psql -f db/load.sql orchard_test"}) == []


@pytest.mark.parametrize("command,runs", [
    ("sqlite3 rows.db < db/load.sql", True), ("cat db/load.sql | psql orchard_test", True), ("python -m pytest tests/test_load.py", True),
    ("bash -c 'psql -f db/load.sql'", True), ("uv run pytest tests/test_load.py", True), ("python db/load.sql rows.csv", True),
    ('test "$(psql -f db/load.sql)" = 3', True), ("find db -name load.sql -exec psql -f {} +", True), ("env -i psql -f db/load.sql", True),
    ("python tools/run.py -m ruff db/load.sql", True), ("python -W error -m pytest tests/test_load.py", True), ("bash db/load.sql -c rows.csv", True),
    ("bash -lc 'cat db/load.sql'", False), ("python -W error -m ruff check db/load.sql", False),
    ("cat db/load.sql", False), ("test -s db/load.sql && echo ok", False), ("git diff --quiet -- db/load.sql", False),
    ("head -3 db/load.sql", False), ("python -m ruff check db/load.sql", False), ("ruff check db/load.sql", False), ("bash -n db/load.sql", False),
    ("python -m py_compile db/load.sql", False), ("bash -c 'grep x db/load.sql'", False), ("jq . db/load.sql", False),
    ("npx eslint db/load.sql", False), ("python db/load.sql --help", False), ("python -m pytest --collect-only tests/test_load.py", False),
    ("find db -name load.sql -exec grep x {} +", False), ("jupyter nbconvert --to html db/load.sql", False),
    ("jupyter nbconvert --execute db/load.sql", True), ("node --check db/load.sql", False), ("node db/load.sql rows.csv", True),
])
def test_a_check_runs_an_output_when_its_program_does_more_than_read_text(command, runs):
    errors = _executed({"command": command, "proves": ["db/load.sql"], **_sampled("select x")})
    if runs:
        assert errors == []
    else:
        _only(errors, f"{LOAD_AT}no check runs db/load.sql")


@pytest.mark.parametrize("command,runs", [
    ("uv run --python 3.12 ruff check db/load.sql", False), ("uv --directory a run ruff check db/load.sql", False), ("uv run -p 3.12 --with rich ruff check db/load.sql", False),
    ("uvx --from ruff ruff check db/load.sql", False), ("uvx ruff@0.16 check db/load.sql", False), ("uv tool run ruff check db/load.sql", False),
    ("uv run -m ruff check db/load.sql", False), ("uv run -- ruff check db/load.sql", False), ("poetry -C a run ruff check db/load.sql", False),
    ("npx -p eslint eslint db/load.sql", False), ("npx --package=eslint eslint db/load.sql", False), ("pnpm --filter web exec eslint db/load.sql", False),
    ("npm exec eslint db/load.sql", False), ("uv run --python 3.12 python -m ruff check db/load.sql", False), ("bash -o pipefail -c 'grep x db/load.sql'", False),
    ("bash -o pipefail -n db/load.sql", False), ("uv run --python 3.12 pytest tests/test_load.py", True), ("uv --directory a run psql -f db/load.sql", True),
    ("uv run --with rich db/load.sql", True), ("uvx --from pytest pytest tests/test_load.py", True), ("bash -o pipefail -c 'psql -f db/load.sql'", True),
    ("npx -p tsx tsx db/load.sql", True), ("bash -o pipefail db/load.sql -n", True),
    ("python db/load.sql --version 2", True), ("python db/load.sql --co 3", True), ("python db/load.sql --collect-only rows", True),
    ("python db/load.sql --version", False), ("python --version db/load.sql", False), ("pytest --co tests/test_load.py", False),
    ("pytest tests/test_load.py --collect-only -q", False), ("uv run --python 3.12 pytest --co tests/test_load.py", False),
])
def test_an_option_and_its_value_say_nothing_about_the_program(command, runs):
    errors = _executed({"command": command, "proves": ["db/load.sql"], **_sampled("select x")})
    if runs:
        assert errors == []
    else:
        _only(errors, f"{LOAD_AT}no check runs db/load.sql")


@pytest.mark.parametrize("new,check,settled", [
    ("run(path)", {"command": "npm run build", "proves": ["docs/index-notes.md"]}, False),
    ("run(path)", {"command": "npm --silent run build", "proves": ["docs/index-notes.md"]}, False),
    ("load(path)", {"command": "python tools/reload.py", "proves": ["docs/index-notes.md"]}, False),
    ("load(path)", {"command": "python tools/build.py", "proves": ["the reloaded docs/index-notes.md"]}, False),
    ("main(path)", {"command": "python tools/build.py", "proves": ["docs/index-notes.md, the main table"]}, False),
    ("run(path)", {"command": "python -m pytest tests -k run", "proves": ["docs/index-notes.md"]}, True),
    ("run(path)", {"command": "python -m pytest tests/test_job.py::run", "proves": ["docs/index-notes.md"]}, True),
    ("run(path)", {"command": "python tools/build.py", "proves": ["run"]}, True),
    ("run(path)", {"command": "python tools/build.py", "proves": ["db/load.sql run"]}, True),
    ("run(path)", {"command": "python -c 'import load; load.run(1)'", "proves": ["docs/index-notes.md"]}, True),
    ("load_rows(path)", {"command": "cargo test load_rows", "proves": ["docs/index-notes.md"]}, True),
])
def test_the_name_of_a_part_is_a_word_of_its_own(new, check, settled):
    """The check stands behind the criterion of the other output, so only its words can tell that it runs the script."""
    def change(task):
        task["outputs"].append(copy.deepcopy(LOADS))
        task["changes"].append({"kind": "add", "new": new, "home": ["db/load.sql"], "step": 1, "criterion": "C1", "wired_at": ["src/orchard/index.py index_rows"],
                                "cases": [{"given": "one row", "kind": "works", "result": "one row", "test": "test_load.py::test_row"},
                                          {"given": "none", "kind": "fails", "result": "no input can fail", "test": "none"}]})
        task["changes"][0].update(home=["docs/index-notes.md"])
        task["criteria"][0]["id"] = "C1"
        task["criteria"].append({"id": "C2", "text": "The notes are built.", "checks": [{"expect": ["exit 0"], "fails_on": "today", **check}]})
    errors = [e for e in _task_errors(1, change) if "no check runs" in e]
    assert errors == [] if settled else len(errors) == 1, errors


@pytest.mark.parametrize("output,owed", [
    ({"path": "db/rows.ipynb"}, True), ({"path": "db/run.sh"}, True), ({"path": "db/rows.py", "action": "edit"}, True),
    ({"path": "db/rows.css"}, False), ({"path": "db/Makefile"}, False),
])
def test_an_executed_output_is_known_by_its_ending(output, owed):
    path = output["path"]
    more = {"holds": [{"name": "load_rows", "kind": "symbol", "from": "step 1", "criterion": "C2"}]} if output.get("action") else {}
    errors = [e for e in _executed({"command": f"grep -c load_rows {path}"}, output={**LOADS, **output, **more}) if "no check runs" in e]
    assert len(errors) == owed


def test_the_scripts_of_a_folder_owe_a_run_and_its_notes_none():
    def folder(*endings):
        output = {"path": "db/loads/", "action": "create", "endings": list(endings), "names_from": "{fact:row_size}", "adds_bytes": "40 lines",
                  "holds": [{"name": "load_rows", "kind": "symbol", "from": "step 1", "criterion": "C2"}]}
        return [e for e in _executed({"command": "grep -rc load_rows db/loads/"}, output=output) if "no check runs" in e]
    _only(folder(".sql"), f"{LOAD_AT}no check runs db/loads/")
    assert folder(".md") == []


def test_a_run_that_speaks_of_another_output_does_not_count():
    _only(_executed({"command": "python tools/notes.py docs/index-notes.md"}), f"{LOAD_AT}no check runs db/load.sql")
    _only(_executed({"command": "python tools/notes.py", "proves": ["docs/index-notes.md"]}), f"{LOAD_AT}no check runs db/load.sql")
    assert _executed({"command": "python tools/run.py", "proves": ["load_rows"]}) == []


def test_a_test_file_that_the_task_writes_runs_the_module_beside_it():
    def change(task):
        task["outputs"].append({"path": "tests/test_parse.py", "action": "create", "adds_bytes": "40 lines"})
        task["changes"][0]["home"].append("tests/test_parse.py")
        del task["criteria"][0]["checks"][0]["proves"]
    assert _task_errors(0, change) == []


RECORDS = {"tool": "grade.py 2.1", "repeats": 5, "record_rule": (
    "Missing: run it again. Empty: run it again. Double: keep the first one. Wrong version: drop it. Not exercised: drop it. "
    "The header shows a wrong switch, and such a record is dropped, while a failed run has the right header.")}
ONCE_AT = _task_error(0, ".criteria[0]")
ONCE_CHECK = f"{ONCE_AT}.checks[0]"


def _measured(kind="live", spec=None, criterion=None, **keys):
    """The errors of the sample whose check C1 runs in a step with an effect of this kind, or with `times: 5` for no kind."""
    def change(task):
        task["steps"][1].update(number=2, checks=["C1"], runs=[{"command": "python tools/grade.py", **({} if kind else {"times": 5})}])
        if kind:
            task["effects"] = [dict(PAID, kind=kind)]
        check = task["criteria"][0]["checks"][0]
        check.update({**RECORDS, **keys})
        for key in [name for name, value in keys.items() if value is GONE]:
            del check[key]
        task["criteria"][0].update({"text": "The run ends in time.", "outcomes": _outcomes("PASS", "not applicable"), **(criterion or {})})
    gate = {**GATE, "before": "QZX-S01-01-01"}
    spec = spec or make_spec_2()
    spec["sprints"][0]["sessions"][0]["gates"] = [copy.deepcopy(gate)]
    return _task_errors(0, change, spec)


def _with_items(*items):
    spec = make_spec_2()
    spec["items"] += items
    spec["facts"] += [{"id": "limit", "kind": "value", "value": 40, "from": "assumption"},
                      {"id": "rows_in", "kind": "measured", "command": "python -m pytest tests/test_parse.py", "counted": "The rows of the source"}]
    return spec


def _wish(name="R7", kind="requirement"):
    return {"id": name, "kind": kind, "statement": "A run ends below 40 seconds.", "tasks": ["QZX-S01-01-01"]}


def test_a_live_run_with_a_time_limit_that_nobody_asked_for_is_refused():
    start = f"{ONCE_CHECK}: 'expect' lets a figure of a measured run decide whether the work passes"
    limit = {"expect": ["exit 0", "<= 40"]}
    text = {"text": "The live run finishes below 40 seconds."}
    for source in ("{fact:limit}", "{fact:rows_in}", "docs/orchard-guide.md ## Ledger"):
        _only(_measured(spec=_with_items(_wish()), criterion=text, expect_from=source, **limit), start)
    _only(_measured(spec=_with_items(_wish("D7", "deliverable")), criterion=text, expect_from="D7", **limit), start)
    for kind in ("requirement", "exit criterion"):
        for source in ("R7", "R7, the time limit", "requirement R7"):
            assert _measured(spec=_with_items(_wish(kind=kind)), criterion=text, expect_from=source, **limit) == []
    assert _measured(spec=_with_items(), criterion={**text, "strength": "report"}, expect_from="{fact:limit}", **limit) == []


@pytest.mark.parametrize("kind", ["paid", "live", "run once", None])
def test_each_measured_check_is_found_by_its_step_or_its_record_rule(kind):
    errors = _measured(kind, spec=_with_items(), expect=["<= 40", 'has "rows"'], expect_from="{fact:limit}", **_sampled("40 rows"))
    _only(errors, f"{ONCE_CHECK}: 'expect' lets a figure")


@pytest.mark.parametrize("expect,ok", [
    (["exit 0"], True), (["= 0", 'has "rows"'], True), (["= {fact:rows_in}"], True), (['has "rows"'], True), (["<= {fact:limit}", 'has "rows"'], False),
])
def test_only_a_typed_figure_of_a_measured_run_is_refused(expect, ok):
    errors = _measured(spec=_with_items(), expect=expect, fails_on="a broken row", fails_with="1 failed", **_sampled("40 rows"))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{ONCE_CHECK}: 'expect' lets a figure")


@pytest.mark.parametrize("command,expect,source,ok", [
    ("grep -c '^## Result' docs/index-notes.md", "= 1", "docs/orchard-guide.md ## Ledger", True), ("wc -l docs/index-notes.md", "= 12", "docs/orchard-guide.md ## Ledger", True),
    ("uv run --python 3.12 ruff check docs/index-notes.md", "= 1", "docs/orchard-guide.md ## Ledger", True),
    ("grep -c PASS docs/index-notes.md", ">= 4", "docs/orchard-guide.md ## Ledger", False), ("grep -c PASS docs/index-notes.md", "= {fact:limit}", "{fact:limit}", False),
    ("python tools/time.py docs/index-notes.md", "= 40", "docs/orchard-guide.md ## Ledger", False),
])
def test_an_exact_count_in_a_text_is_no_figure_of_the_run(command, expect, source, ok):
    errors = _measured("paid", spec=_with_items(), command=command, expect=[expect], expect_from=source, proves=["docs/index-notes.md"])
    errors = [e for e in errors if "a figure of a measured run" in e]
    assert errors == [] if ok else len(errors) == 1, errors


def test_a_fact_that_holds_0_types_no_figure():
    spec = _with_items()
    spec["facts"] += [{"id": "zero", "kind": "value", "value": 0, "from": "assumption"}]
    assert _measured(spec=spec, expect=["= {fact:zero}", 'has "rows"'], expect_from="{fact:zero}", fails_on="a broken row", fails_with="1 failed",
                     **_sampled("0 rows")) == []


def test_a_check_of_a_plain_step_may_hold_a_figure_from_a_fact():
    def errors(source):
        return _criterion_with(0, 0, [{"command": "python tools/key.py src/orchard/parse.py", "expect": ["exit 0", "<= 40"], "expect_from": source,
                                       "fails_on": "today"}], _with_items(_wish()), text="The module stays small.")
    assert errors("{fact:limit}") == []
    _only(errors("R7"), f"{ONCE_CHECK}: 'expect_from' must be")


def test_five_runs_without_a_word_on_an_empty_record_are_refused():
    assert _measured(None) == []
    rule = RECORDS["record_rule"].replace(" Empty: run it again.", "")
    _only(_measured(None, record_rule=rule), f"{ONCE_CHECK}: 'record_rule' does not say what happens to a record that is empty")
    for word, gone in (("missing", "Missing: run it again. "), ("double", "Double: keep the first one. "), ("of a wrong version", "Wrong version: drop it. "),
                       ("not exercised", "Not exercised: drop it. ")):
        _only(_measured(record_rule=RECORDS["record_rule"].replace(gone, "")), f"{ONCE_CHECK}: 'record_rule' does not say what happens to a record that is {word}")


def test_a_run_with_the_wrong_switch_that_counts_as_a_fail_is_refused():
    head, _the, _tail = RECORDS["record_rule"].partition("The header")
    start = f"{ONCE_CHECK}: 'record_rule' counts a run with a wrong setting as a FAIL"
    for text in ("A run with the wrong switch counts as a FAIL.", "Wrong switch: FAIL.", "A wrong setting is noted, and counts as a failure.",
                 "A record with a wrong input, or an old one, reads as failed.", "A wrong switch means FAIL."):
        _only(_measured(record_rule=head + text), start)
    _only(_measured(record_rule=head), f"{ONCE_CHECK}: 'record_rule' does not say what happens to a record with a wrong setting or input")
    for text in ("A run with the wrong switch is no FAIL: drop it.", "A wrong setting never counts as a FAIL.", "Wrong input: drop it, exit 1: FAIL.",
                 "Wrong input: failure of the harness, so run it again.",
                 "A wrong setting is told from a failed run by the header, and is run again."):
        assert _measured(record_rule=head + text) == [], text


FAIR = ("Missing: run it again. Empty: run it again. Double: keep the first one. Wrong version: drop it. Not exercised: drop it. "
        "Wrong setting: drop it, the header shows it. ")


@pytest.mark.parametrize("text", [
    "A run with no output counts as 0", "empty: counts 0", "missing records score 0", "Missing records count for zero", "empty: the record gets 0 points",
    "Treat an empty record as 0", "Empty records are counted as 0", "Not exercised: 0", "A record that was not exercised counts as 0", "empty = 0",
    "When a record is empty, it counts as 0", "If empty then count it as 0", "empty: note it, and then use 0", "An empty record is 0", "| empty | 0 |",
    "empty -> its score is 0", "A run whose output is empty counts as 0", "A run without a result counts as 0 in the mean", "empty: set the value to 0",
    "A record with a wrong version counts as 0", "Empty: run it twice. It then counts as 0", "A missing record is noted, which reads as 0",
    "A run with a wrong setting counts as 0", "A record counts as 0 when it is empty", "a missing record becomes 0", "Missing or empty: 0",
    "empty: value 0", "empty: give it 0 points", "empty: as 0", "For a missing record, use 0", "An empty record gives a score of 0", "missing: treated as 0",
    "empty: 0 points", "missing -> zero points", "empty: 0%", "empty: 0 %", "empty: 0.0", "empty: 0.00 points", "An empty record counts as 0.0", "missing: a score of 0.0",
    "empty: 0 for the run", "empty: 0 percent in the mean", "empty: zero for this case", "empty: 0 for that record", "empty: 0 for the record", "empty: 0 in this mean",
    "empty: 0 to it", "An empty record counts 0 for this run", "empty: 0 for this session in the total",
])
def test_a_bad_record_whose_action_gives_0_is_refused(text):
    _only(_measured(record_rule=f"{FAIR}{text}."), f"{ONCE_CHECK}: 'record_rule' lets a record that does not count read as 0")


@pytest.mark.parametrize("text", [
    "A wrong setting fails the run", "a wrong input makes the run a FAIL", "a wrong setting, treat as a FAIL", "Wrong flag: mark it failed",
    "Wrong flag: it counts as a FAIL of the work", "A run whose flag is wrong counts as a FAIL", "If the setting is wrong, the run counts as a FAIL",
    "A wrong setting is a failed run", "Another input means a failure", "A record with a wrong model setting is graded as FAIL", "A run with a wrong switch fails",
    "Count a run with a wrong option as a FAIL", "wrong parameter -> FAIL", "A wrong setting makes the check fail", "The header shows a wrong switch. Such a run counts as a FAIL",
    "wrong setting: record a FAIL", "A run with a wrong setting has failed", "A mismatched flag counts as a FAIL", "wrong setting or input: FAIL",
    "wrong setting: FAIL for the run", "wrong setting: a failed run of the check", "wrong setting: FAIL for this run", "wrong setting: a FAIL of that case",
])
def test_a_wrong_setting_whose_action_is_a_fail_is_refused(text):
    _only(_measured(record_rule=f"{FAIR}{text}."), f"{ONCE_CHECK}: 'record_rule' counts a run with a wrong setting as a FAIL")


@pytest.mark.parametrize("text", [
    "empty: run it again when the size is 0", "empty: a file whose row count is 0, run it again", "empty: the size is 0, so run it again",
    "An empty record has 0 rows and is run again", "empty: the tool reports 0, run it again", "empty: drop it, never count it as 0", "Do not treat a missing record as 0",
    "empty: run it again instead of counting it as 0", "A missing record must not be read as 0", "No record that is empty counts as 0", "Nothing here counts as 0",
    "A missing record is neither dropped nor counted as 0", "empty: the exit code is 0, run it again", "An empty record that counts as 0 today is dropped",
    "A non-empty answer without the key counts as 0", "A wrong answer counts as 0", "empty: drop it. Another answer scores 0", "Double: keep the first one, a wrong answer gets 0",
    "a record with a wrong flag is dropped and other runs count as FAIL", "wrong setting: drop it. An answer other than the option A is a FAIL",
    "A wrong setting is dropped, an answer without the key is a FAIL", "A run with the right flag and a wrong answer is a FAIL", "wrong flag: the start fails, so run it again",
    "A wrong flag fails to parse, so drop the record", "A run with a wrong flag fails, so run it again", "An empty record counts as a FAIL", "wrong input: drop it, never mark it failed",
    "A wrong setting is no failure", "wrong setting: a FAIL of the harness, run it again", "A wrong setting is handled by hand", "The version is 0.4", "The input holds 0 rows",
    "A wrong setting: set the flag to 0 and run it again", "Unless the record is empty, it counts as 0 or 1",
    "An empty record is dropped, and only a wrong answer counts as 0", "empty: drop it, because a record with 0 rows is no result",
    "Missing, empty, double: none of them counts as 0", "wrong setting: drop it. FAIL: the total is wrong", "wrong setting: drop it, a FAIL has the right header",
    "A run with a wrong setting is told from a FAIL by its header, and dropped", "wrong setting: rerun it rather than mark it as a FAIL",
    "empty: 0.5 points", "empty: 0.05", "empty: 0 rows in the file, run it again", "empty: 0 points are never given", "A wrong answer: 0 points",
    "wrong setting: FAIL in the header means that it is dropped", "empty: 0 in this file means a crash, run it again", "wrong setting: FAIL in that log, run it again",
])
def test_a_rule_that_only_looks_like_a_wrong_pair_passes(text):
    assert _measured(record_rule=f"{FAIR}{text}.") == []


def test_the_message_on_a_record_rule_states_the_accepted_form():
    for text in ("empty: counts 0", "wrong setting: FAIL"):
        assert "`<case>: <action>`, such as `" in _measured(record_rule=f"{FAIR}{text}.")[0]


@pytest.mark.parametrize("old,new,ok", [
    ("Empty: run it again.", "An empty record reads as 0.", False), ("Missing: run it again.", "Missing: counts as zero.", False),
    ("Double: keep the first one.", "Double: 0.", False), ("Not exercised: drop it.", "Not exercised counts as 0.", False),
    ("Empty: run it again.", "An empty record never reads as 0.", True), ("Double: keep the first one.", "Double: keep one. None of them may read as 0.", True),
    ("Wrong version: drop it.", "The version is 0.4, and a wrong version is dropped.", True),
    ("Empty: run it again.", "A record counts when its exit code is 0. Empty: run it again.", True),
])
def test_no_record_that_does_not_count_reads_as_0(old, new, ok):
    errors = _measured(record_rule=RECORDS["record_rule"].replace(old, new))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{ONCE_CHECK}: 'record_rule' lets a record that does not count read as 0")


@pytest.mark.parametrize("kind,why", [
    ("paid", "the step of the check is paid, live or run once"), ("live", "the step of the check is paid, live or run once"),
    ("run once", "the step of the check is paid, live or run once"), (None, "the check or its step runs more than once"),
])
def test_a_check_over_run_records_owes_its_rule_its_tool_and_its_repeats(kind, why):
    for key in ("record_rule", "tool", "repeats"):
        errors = _measured(kind, **{key: GONE})
        assert len(errors) == 1 and errors[0].startswith(f"{ONCE_CHECK}: missing required key '{key}' (owed when "), errors
    assert why in _measured(kind, record_rule=GONE)[0]
    _only(_measured(kind, criterion={"outcomes": []}), f"{ONCE_AT}: missing required key 'outcomes' (owed when a check has a `record_rule`)")
    _only(_measured(kind, repeats=0), f"{ONCE_CHECK}: 'repeats' must be 1 or more")


def test_a_check_that_runs_once_in_a_plain_step_owes_no_record_rule():
    assert _check_with(0, 0, repeats=1) == [] and _task_errors(0, _set("steps", 1, "runs", value=[{"command": "git status", "times": 1}])) == []
    _only([e for e in _check_with(0, 0, repeats=5) if "'record_rule'" in e], f"{ONCE_CHECK}: missing required key 'record_rule' (owed when the check or its step")


def test_no_wrong_value_of_a_measured_check_ends_in_a_traceback(orchard):
    def full():
        spec = _with_items(_wish())
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["steps"][1].update(number=2, runs=[{"command": "python tools/grade.py", "times": 5}])
        task["effects"] = [copy.deepcopy(PAID)]
        task["criteria"][0].update(outcomes=_outcomes("PASS", "none"), static_because="No server stands here", strength="must")
        task["criteria"][0]["checks"][0].update(RECORDS, expect=["<= {fact:limit}"], expect_from="R7")
        task["claims"].append(copy.deepcopy(SOURCED))
        return copy.deepcopy(spec)

    paths = [p for p in _paths_of(full()) if {"facts", "items", "criteria", "changes", "outputs", "effects", "claims", "steps"} & set(p)]
    assert len(paths) > 100
    for path in paths:
        for value in (None, 7, True, "", "x", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(_lint_in(orchard, spec), list), (path, value)


# ---- the claims and the verdicts of version 2

CLAIM_AT = _task_error(0, ".claims[0]")
SOURCED = {"kind": "behavior", "statement": "The loader has two callers.",
           "source": {"path": "src/orchard/load.py", "part": "load_rows"}, "commit": "0a1b2c3d", "date": "2030-01-14"}


def _claim_errors(claim):
    return _task_errors(0, _set("claims", value=[claim]))


def test_a_claim_without_evidence_is_refused():
    errors = _claim_errors({"kind": "behavior", "statement": "The loader has two callers."})
    for key in ("command", "source", "unverified"):
        assert any(e.startswith(f"{CLAIM_AT}: missing required key '{key}'") for e in errors), (key, errors)
    assert _claim_errors({"kind": "behavior", "statement": "Two callers.", "command": "grep -rl load_rows src"}) == []
    _only(_claim_errors(dict(SOURCED, on_drift="halt")), f"{CLAIM_AT}: missing required key 'command' (owed when `on_drift` is given")


def test_a_claim_that_only_a_source_supports_owes_its_commit_and_date():
    assert _claim_errors(SOURCED) == []
    for key in ("commit", "date"):
        for more in ({}, {"unverified": "The host hides its log"}):
            _only(_claim_errors(_without(dict(SOURCED, **more), key)), f"{CLAIM_AT}: missing required key '{key}'")


@pytest.mark.parametrize("key,value,ok", [
    ("commit", "base", True), ("commit", "{fact:row_size}", True), ("commit", "the last one", False), ("commit", "HEAD", False),
    ("date", "yesterday", False), ("date", "14.01.2030", False),
])
def test_the_commit_and_the_date_of_a_claim_have_one_form(key, value, ok):
    errors = _claim_errors(dict(SOURCED, **{key: value}))
    if ok:
        assert errors == []
    else:
        _only(errors, f"{CLAIM_AT}: '{key}' must be ")


def test_an_unverified_claim_gives_its_reason():
    claim = {"kind": "behavior", "statement": "The host retries a call."}
    assert _claim_errors(dict(claim, unverified="The host hides its log")) == []
    for word in ("yes", "unverified", "none.", "unknown"):
        _only(_claim_errors(dict(claim, unverified=word)), f"{CLAIM_AT}: 'unverified' must say why")


def test_an_absence_whose_search_saw_no_file_is_refused():
    absent = {"kind": "absence", "statement": "No other script reads the key.", "command": "grep -rl key src"}
    start = f"{CLAIM_AT}: 'counted' must open with the number of members that the search saw"
    for counted in ("0 files below src", "00 files", "The scripts below src", "no files", "all 12 files"):
        _only(_claim_errors(dict(absent, counted=counted)), start)
    for counted in ("12 files below src", "1 file", "1,204 files at base", "10 files", "{fact:row_size} files below src"):
        assert _claim_errors(dict(absent, counted=counted)) == [], counted
    _only(_claim_errors(dict(absent, counted="{fact:nowhere} files")), start)
    figure = dict(absent, kind="figure", counted="The keys below src, one per line")
    assert _claim_errors(figure) == []


@pytest.mark.parametrize("value,ok", [(0, False), ("0", False), ("0 files", False), (0.0, False), (12, True), ("12 files", True), ("0.4", True), ("docs", True)])
def test_an_absence_reads_the_number_behind_a_citation(value, ok):
    spec = make_spec_2()
    spec["facts"].append({"id": "seen", "kind": "value", "value": value, "from": "assumption"})
    absent = {"kind": "absence", "statement": "No other script reads the key.", "command": "grep -rl key src", "counted": "{fact:seen} files below src"}
    errors = _task_errors(0, _set("claims", value=[absent]), spec)
    figure = {"id": "K9", "kind": "figure", "statement": "The files.", "command": "ls src", "value": value, "counted": "The files below src"}
    cited = _task_errors(0, _set("claims", value=[figure, dict(absent, id="K8", counted="{claim:K9} files below src")]))
    for found, at in ((errors, CLAIM_AT), (cited, _task_error(0, ".claims[1]"))):
        if ok:
            assert found == []
        else:
            _only(found, f"{at}: 'counted' must open with the number of members that the search saw")


def test_a_cited_0_on_a_new_file_proves_nothing_today():
    for value in (0, 3):
        spec = make_spec_2()
        spec["facts"].append({"id": "todos", "kind": "value", "value": value, "from": "assumption"})
        spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "tests/test_new.py", "action": "create", "adds_bytes": "40 lines"})
        errors = _check_with(0, 0, spec, command="grep -c TODO tests/test_new.py", expect=["= {fact:todos}"], expect_from="{fact:todos}", proves=["parse.py"])
        assert len([e for e in errors if "'fails_on' is today" in e]) == (value == 0), errors


@pytest.mark.parametrize("path,ok", [
    ("planwise/Plans/CiderPress/CDR-Master-Plan.md", False), ("Outputs/count.md", False), ("Outputs/count.py", False), ("docs/Reviews/round-1.md", False),
    ("labs/Outputs/count.csv", False), ("planwise/Backlog/BLI-012-Press.md", False), ("BLI-012", False), ("notes/CDR-S01-01-02-Opus-Press.md", False),
    ("notes/CDR-S01-01-Orchestration.md", False),
    ("src/orchard/load.py", True), ("src/Reviews/Index.cs", True), ("src/Plans/index.ts", True), ("docs/Disaster-Recovery.md", True), ("docs/plans.md", True),
])
def test_a_claim_that_rests_on_a_plan_document_is_refused(path, ok):
    claim = dict(SOURCED, source={"path": path, "part": "load_rows"})
    for kind in ("behavior", "figure"):
        errors = _claim_errors(dict(claim, kind=kind, counted="The callers"))
        if ok:
            assert errors == []
        else:
            _only(errors, f"{CLAIM_AT}: 'source' names {path}, ")
    assert _claim_errors(dict(claim, command="grep -rl load_rows src")) == []
    assert _claim_errors(dict(claim, unverified="The host hides its log")) == []
    assert _claim_errors({**claim, "kind": "quote", "source": {"path": path}}) == []


def test_the_config_says_where_the_plans_and_the_backlog_stand(orchard):
    root = orchard.root
    config = {**orchard.config, "_plans_dir": root / "work" / "roadmaps", "_backlog_dir": root / "work" / "todo"}

    def refused(path):
        claim = dict(SOURCED, source={"path": path, "part": "load_rows"})
        errors = sp.lint_spec(_changed(0, _set("claims", value=[claim])), TEMPLATES, orchard.root, config=config)
        return any("'source' names" in e for e in errors)
    assert refused("work/roadmaps/CiderPress/notes.md") and refused("work/todo/press.md") and refused(str(root / "work" / "todo" / "press.md"))
    assert not refused("work/guide.md") and not refused("src/todo/press.py")


def test_a_code_file_below_the_configured_plans_folder_is_evidence(orchard):
    config = {**orchard.config, "_plans_dir": orchard.root / "work" / "roadmaps", "_backlog_dir": orchard.root / "work" / "todo"}
    for path, ok in (("work/roadmaps/Lab/run.py", True), ("work/todo/press.py", True), ("work/roadmaps/Lab/run.md", False)):
        claim = dict(SOURCED, source={"path": path, "part": "load_rows"})
        errors = sp.lint_spec(_changed(0, _set("claims", value=[claim])), TEMPLATES, orchard.root, config=config)
        assert (not any("'source' names" in e for e in errors)) == ok, (path, errors)


def test_a_status_owes_a_command_that_reads_something():
    status = {"kind": "status", "statement": "The press item is open."}
    _only(_claim_errors(dict(SOURCED, **status)), f"{CLAIM_AT}: missing required key 'command'")
    _only(_claim_errors(dict(status, command="echo open")), f"{CLAIM_AT}: 'command' reads neither the item, the plan nor the repository")
    for command in ("grep -c open planwise/Backlog/BLI-012-Press.md", "git status --porcelain", "test -e docs/a.md"):
        assert _claim_errors(dict(status, command=command)) == []


CONTROLS = [{"item": "Rule 4", "answer": "PASS"}, {"item": "Rule 9", "answer": "FAIL"}]
NO_ROWS = object()


def _verdict_errors(part=None, rows="Rule: >= 1", mode=None, then="stop", edit=None, **verdict):
    """The errors of the sample whose first task gives one verdict for each row of a table, or `part` in place of the table."""
    spec = make_spec_2()
    words = _outcomes("PASS", *BAD_WORDS)
    words[0]["then"] = then
    spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": words})
    session = spec["sprints"][0]["sessions"][0]
    if mode:
        session["mode"] = mode
    task = session["tasks"][0]
    column = {"name": "Class", "kind": "column", "from": "step 1", "criterion": "C2"}
    task["outputs"][1]["holds"] += [dict(column, name="Rule"), column] if part is None else [part] if part else []
    if part is None:
        task["outputs"][1]["rows"] = [rows]
    task["verdicts"] = [{**VERDICT, "name": "Class", **verdict}]
    if part != {}:
        task["criteria"][1]["outcomes"] = _outcomes("PASS", *BAD_WORDS)
    if edit:
        edit(task)
    return sp.lint_spec(spec, TEMPLATES)


STATUS = {"name": "Class", "kind": "status", "from": "step 1", "criterion": "C2"}
VERDICT_AT = _task_error(0, ".verdicts[0]")


def test_a_verdict_table_without_known_answers_is_refused():
    _only(_verdict_errors(), f"{VERDICT_AT}: a verdict table with more than one row owes two or more `controls`")
    _only(_verdict_errors(controls=CONTROLS[:1]), f"{VERDICT_AT}: a verdict table with more than one row owes")
    _only(_verdict_errors(controls=[CONTROLS[0], dict(CONTROLS[1], answer="PASS")]), f"{VERDICT_AT}: a verdict table with more than one row owes")
    _only(_verdict_errors(controls=[CONTROLS[0], dict(CONTROLS[1], item="Rule 4")]), f"{VERDICT_AT}: a verdict table with more than one row owes")
    assert _verdict_errors(controls=CONTROLS) == []


def test_a_known_answer_is_a_word_of_the_verdict():
    _only(_verdict_errors(controls=[CONTROLS[0], dict(CONTROLS[1], answer="maybe")]),
          f"{VERDICT_AT}.controls[1]: 'answer' must be a word of the verdict")


def test_a_verdict_table_with_one_row_owes_no_known_answer():
    def items(*names):
        def change(task):
            task["criteria"][1]["items"] = list(names)
            task["criteria"][1]["checks"].append({"method": "Read each row", "reads": ["docs/parse-notes.md"], "expect": ['seen "a row"'],
                                                  "fails_on": "a copy without the row", "fails_with": "no row"})
        return change
    assert _verdict_errors(rows="Rule: items of C2", edit=items("Rule 4")) == []
    _only(_verdict_errors(rows="Rule: items of C2", edit=items("Rule 4", "Rule 9")), f"{VERDICT_AT}: a verdict table with more than one row owes")


def test_a_direct_session_takes_no_known_answer():
    start = f"{VERDICT_AT}: a DIRECT session would read the known answers"
    for controls in ([], CONTROLS):
        errors = _verdict_errors(mode="DIRECT", controls=controls)
        _only(errors, start)
        assert "`mode: DELEGATED`" in errors[0]
    _only(_verdict_errors(part=STATUS, mode="DIRECT", controls=CONTROLS), start)
    assert _verdict_errors(part=STATUS, mode="DIRECT") == []
    assert _verdict_errors(mode="DELEGATED", controls=CONTROLS) == []


def test_a_verdict_that_no_output_holds_is_refused():
    errors = _verdict_errors(part={})
    _only(errors, f"{VERDICT_AT}: no output holds the verdict Class")
    assert _verdict_errors(part=STATUS) == []


def test_each_part_that_gives_a_verdict_owes_an_entry():
    second = _task_errors(0, lambda task: task["outputs"][1]["holds"].append(STATUS))
    assert any(e.startswith(_task_error(0, ": missing required key 'verdicts'")) for e in second), second
    more = dict(STATUS, name="Route")
    _only(_verdict_errors(part=STATUS, edit=lambda task: task["outputs"][1]["holds"].append(more)),
          _task_error(0, ".outputs[1].holds[2]: the part Route gives a verdict, and no entry of `verdicts` describes it"))


@pytest.mark.parametrize("key", ["words", "evidence", "recompute"])
def test_a_verdict_owes_its_words_its_evidence_and_the_way_to_it(key):
    errors = _verdict_errors(part=STATUS, edit=lambda task: task["verdicts"][0].pop(key))
    assert any(e.startswith(f"{VERDICT_AT}: missing required key '{key}'") for e in errors), errors


def test_a_result_that_decides_later_work_owes_a_status():
    later = "QZX-S01-01-02"
    _only(_verdict_errors(then=later, controls=CONTROLS), _task_error(0, f": an outcome sends the work to {later}, and no output holds a part"))
    assert _verdict_errors(part=STATUS, then=later) == []
    assert _verdict_errors(then="QZX-S01-01-01 runs step 1 again", controls=CONTROLS) == []
    outcomes = [{"value": "one file", "then": f"{later} reads it"}, {"value": "two files", "then": "stop"}]
    _only(_task_errors(0, _set("criteria", 1, "outcomes", value=outcomes)), _task_error(0, f": an outcome sends the work to {later}"))


@pytest.mark.parametrize("second,ok", [
    ("QZX-S01-01-02", True), ("QZX-S01-01-01", False), ("QZX-S01-01-07", False), ("the next reader", False)])
def test_a_second_reader_is_a_later_task(second, ok):
    errors = _verdict_errors(part=STATUS, second=second)
    if ok:
        assert errors == []
    else:
        _only(errors, f"{VERDICT_AT}: 'second' must name a later task of the plan")


# ---- the commands that no runner may use, and the ones that a plan rule forbids

RUN_AT = _task_error(0, ".steps[1].runs[0]")


def _run_errors(command, text="Run the checks.", spec=None, config=None, **more):
    """The errors of the sample whose first task runs this command in its second step."""
    def change(task):
        task["steps"][1].update(text=text, runs=[{"command": command, **more}])
    return sp.lint_spec(_changed(0, change, spec), TEMPLATES, config=config)


COMMIT = "9f3c2ab41d7e8056c1b2a3948576e0fd1c2b3a49"


def _of_command(errors):
    return [error for error in errors if ": 'command' " in error]


@pytest.mark.parametrize("command", ["git diff {base} -- src/load.py", "git show {base}:src/load.py", 'git diff "{base}" -- src/load.py'])
def test_a_check_and_a_run_can_name_the_base_commit(command):
    assert _of_command(_check_errors(command, ["empty"])) == [] and _run_errors(command) == []


@pytest.mark.parametrize("slot", ["{bases}", "{base }", "{ base}", "{Base}", "<base>", "{run:base commit}"])
def test_only_the_exact_name_of_the_base_commit_fills_a_slot(slot):
    command = f"git diff {slot} -- src/load.py"
    _only(_of_command(_check_errors(command, ["empty"])), _task_error(0, f"{CHECK_AT}: 'command' holds an open slot"))
    _only(_run_errors(command), _task_error(0, ".steps[1].runs[0]: 'command' holds an open slot"))


@pytest.mark.parametrize(("path", "where"), [
    ((*TASK_1, "claims", 0, "command"), _task_error(0, ".claims[0]")), (("facts", 0, "command"), "plan.facts[0]"),
    (("items", 1, "check", "command"), "plan.items[1].check")])
def test_the_command_of_a_claim_a_fact_and_an_item_cannot_name_the_base_commit(path, where):
    _only(sp.lint_spec(_spec_2_with(path, "git diff {base} -- src/load.py"), TEMPLATES), f"{where}: 'command' holds an open slot")


def test_a_plan_of_version_1_cannot_name_the_base_commit():
    item = {"id": "S01-03.R1", "kind": "rule", "statement": "x", "check": {"command": "git diff {base} -- src", "expect": ["empty"], "fails_on": "x", "fails_with": "1"}}
    _only(_completed(_new_session(make_spec_2(), items=[item])), "plan.items[1].check: 'command' holds an open slot")


@pytest.mark.parametrize("change", [
    _set("outputs", 0, "cap", value="{base} lines"), _set("outputs", 0, "adds_bytes", value="{base} lines"), _set("outputs", 0, "size_from", value="{base}"),
    _set("criteria", 1, "checks", 0, "expect", value=["= {base}"]), _set("criteria", 1, "checks", 0, "expect_from", value="{base}")])
def test_a_field_that_is_no_command_cannot_take_a_value_from_the_base_commit(change):
    assert _task_errors(0, change) != []


@pytest.mark.parametrize("shell", ["bash", "powershell"])
@pytest.mark.parametrize("command", [
    "git diff @ -- src/load.py", "git show @:src/load.py > old.py", "git diff --name-only @ | wc -l", "git diff --quiet @ && rm old.py", "git reset --hard @", "git checkout @ -- src/load.py",
    "git stash; git diff @", "bash -c 'git diff @ | grep -c x'", 'echo "$(git diff @ -- $MISSING)"', "if git diff --quiet @; then git add src; fi",
    "git worktree add old @", "pip install rows@@", "git diff @..HEAD", "@ diff", "x=@; git diff $x", "for c in @ HEAD; do git show $c:a.py | grep -c x; done", "rm old.py; git log @", "git diff @ ..."])
def test_the_base_commit_changes_no_other_finding_of_a_command(command, shell):
    def told(name):
        typed = command.replace("@", name)
        return [error.replace(json.dumps(typed)[1:-1], "").replace(typed, "") for error in (*_check_errors(typed), *_run_errors(typed, shell=shell))]
    assert told("{base}") == told(COMMIT)


@pytest.mark.parametrize("command", [
    "git checkout -- src/load.py", "git -C tools/press checkout main", "git stash", "git stash pop", "git switch main", "git reset --hard",
    "git restore src/load.py", "git clean -fd", "git add src", "git add -N src/load.py", "git commit -m 'Keep the rows'",
    "python tools/key.py && git add src", "git -c core.pager=cat --no-pager commit", "VAR=1 git reset", "if git reset; then ls; fi",
    "bash -c 'git stash'", "echo \"$(git stash)\"", "ls src | xargs git add", "sudo git clean -f",
])
def test_a_git_verb_that_changes_the_shared_tree_is_refused(command):
    errors = _run_errors(command)
    _only(errors, f"{RUN_AT}: 'command' runs `git ")
    assert command in json.loads(errors[0][errors[0].rindex(': "') + 2:])


@pytest.mark.parametrize("command", [
    "git stash list", "git stash show -p", "git clean -n", "git clean -nd src", "git clean --dry-run", "git show HEAD:src/load.py",
    "git worktree add ../copy HEAD", "git log --grep 'git add'", "echo 'git stash'", "git diff --stat -- commit",
    "python - <<'EOF'\nprint('x')\ngit stash\nEOF", "ls src # git stash",
])
def test_a_git_command_that_changes_nothing_passes(command):
    assert _run_errors(command) == []


@pytest.mark.parametrize("command,refused", [
    ("cat <<<x\ngit commit -m a", True), ("cat <<< 'x'\ngit commit -m a", True), ("echo $((1<<n))\ngit reset", True),
    ("ls; ((n=1<<k))\ngit reset", True), ("echo $(((1+2)<<n))\ngit reset", True), ("echo $(( $(grep -c '(' f)<<n ))\ngit reset", True), ("echo '1 <<n'\ngit reset", True), ('echo "1 <<n"\ngit reset', True),
    ("ls # 1 <<n\ngit reset", True), ("cat <<E\nx\nE\ngit commit", True), ("cat <<E; git commit\nx\nE", True), ("cat <<E\nEnd\nE\ngit reset", True),
    ("cat <<E\ngit commit\nE\nls", False), ("cat <<-E\n\tgit commit\n\tE\nls", False), ("cat <<'E-1'\ngit commit\nE-1\nls", False),
    ("cat <<A <<B\ngit commit\nA\ngit reset\nB\nls", False), ("cat <<\\E\ngit commit\nE\nls", False),
    ("echo \"$(cat <<'E'\nsay \"x\ngit stash\nE\n)\"", False), ("echo \"$(cat <<'E'\nsay \"x\nE\n)\"; echo \"1 <<n\"\ngit reset", True),
])
def test_only_the_text_of_a_here_document_is_no_command(command, refused):
    errors = _run_errors(command)
    if refused:
        _only(errors, f"{RUN_AT}: 'command' runs `git ")
    else:
        assert errors == []


@pytest.mark.parametrize("command", [
    'x="$(grep "a b" f; git stash)"', "ls && \\\ngit stash", "git \\\n stash", "bash <<'EOF'\ngit stash\nEOF", "bash -s <<EOF\ngit stash\nEOF",
    "sudo bash -eo pipefail <<'EOF'\nls\ngit stash\nEOF", "bash <<< 'git stash'", "cat <<EOF\n$(git stash)\nEOF", "cat <<EOF\nit's `git stash`\nEOF",
    "git -C $(git rev-parse --show-toplevel) commit -m x", "git -C `git rev-parse --show-toplevel` commit -m x",
    'git -C "$(git rev-parse --show-toplevel)" commit -m x', "git -C $(pwd)/sub commit -m x", 'powershell -command "git stash"',
    'powershell -exec bypass -c "git stash"', "pwsh -Command git stash", 'pwsh -NoProfile -Command "git stash"', "powershell git stash",
    "pwsh -NoProfile -ExecutionPolicy Bypass -Command '& { git stash }'", "bash -o pipefail -c 'git stash'", "bash -cx 'git stash'",
    "echo ${x:-$(git stash)}", "echo $(( $(git stash) + 1 ))", "[[ -n $(git stash) ]]", "(( 1 < 2 )) && git stash", "diff <(git stash) a.md",
    "case x in a) git stash;; esac", "find src -exec git add @ +", "find src -execdir bash -c 'git stash' \\;", "echo \"`git stash`\"",
    "A=(x y) && git stash", "echo $((cd sub; ls) | cat; git stash)", "echo \"a \\\" b\"; git stash", "echo a\\'; git stash", "git > log.txt stash",
    "echo it\\\\; git stash", "eval \"git stash\"", "eval git stash",
])
def test_a_git_verb_is_found_wherever_the_shell_runs_it(command):
    errors = [e for e in _run_errors(command) if " runs `git " in e]
    assert len(errors) == 1, errors


HOSTED = [("$TMPDIR/rows", "", True), ("${LOCALAPPDATA}/Temp", "", True), ("$APPDATA", "", True), ("$USERPROFILE/x", "", True), ("$TEMP", "", True),
          ("$TMP/x", "", True), ("$env:LOCALAPPDATA/x", "powershell", True), ("$env:temp", "powershell", True), ("$TEMP", "powershell", False),
          ("$TMPDIRS", "", False), ("$tmpdir", "", False), ("$ORCHARD_TMPDIR", "", False), ("$BUILD_ROOT", "", False), ("$env:BUILD_ROOT", "powershell", False)]


@pytest.mark.parametrize(("word", "shell", "ok"), HOSTED)
def test_a_variable_that_the_host_sets_needs_no_fact(word, shell, ok):
    errors = [e for e in _run_errors(f"ls {word}", **({"shell": shell} if shell else {})) if "which neither the command nor a fact sets" in e]
    assert (errors == []) if ok else len(errors) == 1, errors


@pytest.mark.parametrize(("value", "ok"), [
    ("$BUILD_ROOT/rows", True), ("${BUILD_ROOT}/rows", True), ("python x.py --out $BUILD_ROOT", True), ("build/rows", False), ("BUILD_ROOT/rows", False),
    ("$BUILD_ROOTS/rows", False)])
def test_a_variable_in_the_text_of_a_fact_counts_as_set(value, ok):
    spec = make_spec_2()
    spec["facts"].append({"id": "folder", "kind": "text", "value": value, "from": "assumption"})
    errors = _run_errors("ls $BUILD_ROOT/a.md", spec=copy.deepcopy(spec))
    assert (errors == []) if ok else (len(errors) == 1 and "uses $BUILD_ROOT, which neither" in errors[0]), errors
    if ok:
        def change(task):
            task["steps"][1].update(text="List.", runs=[{"command": "ls {fact:folder}"}])
        assert _completed(_changed(0, change, spec)) == []


@pytest.mark.parametrize("command", [
    "cat <<'EOF'\n$(git stash)\nEOF", "python - <<'EOF'\ngit stash\nEOF", "bash tools/run.sh <<'EOF'\ngit stash\nEOF", "A=(git stash); ls",
    "[[ a < b && git > stash ]]", "echo a \\; git stash", "echo $'it\\'s; git stash'", "echo \"a; git stash\"", "ls # it's; git stash",
    "bash tools/run.sh -c 'git stash'", "pwsh -File tools/run.ps1 -c 'git stash'", "echo \\\ngit stash", "echo ${x:-; git stash}", "command -v git stash",
])
def test_a_git_verb_in_a_text_is_no_command(command):
    assert not [e for e in _run_errors(command) if " runs `git " in e]


@pytest.mark.parametrize("command", [
    "sudo -u bob git commit", "sudo --user bob git commit", "sudo --user=bob git commit", "sudo -ubob git commit", "sudo -Eu bob git commit",
    "sudo -E git commit", "sudo -- git commit", "env -u X git commit -m a", "env -i A=1 git commit", "env -C tools git commit", "env -S 'git commit'",
    "timeout -s KILL 5 git commit", "timeout -k 5 1.5m git commit", "timeout --signal=KILL 5 git commit", "timeout 5 git commit",
    "xargs -n 1 git add", "xargs -n1 git add", "xargs -0 git add", "xargs -I @ git add @", "xargs -I@ git add @", "xargs -d x -P 2 git add",
    "nice -n 5 git commit", "nice git commit", "exec -a name git commit", "nohup git commit", "time -p git commit",
    "sudo -u bob env -u X timeout -s KILL 5 git commit",
])
def test_a_wrapper_hides_no_program(command):
    _only(_run_errors(command), f"{RUN_AT}: 'command' runs `git ")


def test_an_option_of_one_wrapper_takes_no_value_behind_another():
    for command, program in (("sudo -n git status", "git"), ("nice -n 5 git status", "git"), ("xargs -s 9 git status", "git"), ("sudo -s git status", "git")):
        assert sp._shell_scripts(command)[0][0].bare[0] == program


def test_a_check_may_register_a_new_file():
    assert _check_with(0, 0, spec=_unrun(), command="git add -N src/orchard/parse.py") == []
    assert _check_with(0, 0, spec=_unrun(), command="git add --intent-to-add src/orchard/parse.py") == []
    _only(_check_with(0, 0, spec=_unrun(), command="git add src/orchard/parse.py"), _task_error(0, ".criteria[0].checks[0]: 'command' runs `git add`"))


def test_the_forbidden_verbs_are_those_of_the_prompt_skeleton():
    text = " ".join((TEMPLATES / "orchestration.md").read_text(encoding="utf-8").split())
    found = re.search(r"The forbidden verbs: git ([\w, ]+?) \(exempt: ([^)]+)\)", text)
    assert re.split(r", | and ", found[1]) == list(sp.FORBIDDEN_VERBS)
    exempt = {verb: words for verb, words in sp.FORBIDDEN_VERBS.items() if words}
    assert found[2] == "stash list and show, clean -n, and a -N add that a Verification Command runs"
    assert exempt == {"stash": ("list", "show"), "clean": ("-n",), "add": ("-N",)}


@pytest.mark.parametrize("command", [
    "rm -r build && test ! -e build", "test -e build || rm -r build", "rm a.txt; ls", "ls src\nrm a.txt", "rm -f a.txt || true",
    "mv a.txt b.txt && cat b.txt", "cp a.txt b.txt; cat b.txt", "python tools/key.py > out.txt && cat out.txt", "cat a.txt | tee b.txt; ls",
    "find src -name '*.tmp' -delete && ls src", "Remove-Item build; Test-Path build", "git rm a.txt && ls",
    "bash -c 'rm a.txt && ls'", "sed -i s/a/b/ a.txt && cat a.txt",
])
def test_a_delete_that_is_joined_with_another_command_is_refused(command):
    _only(_run_errors(command), f"{RUN_AT}: 'command' deletes or overwrites a path and is joined with another command")


@pytest.mark.parametrize("command,refused", [
    ("cd sub && \\\nrm x", True), ("n=$(wc -l < f); (( n > 3 )) && echo ok", False), ("[[ $HOME > b ]] && ls", False), ("echo $(( 3 > 2 )) && ls", False),
    ('ls > "/dev/null" && ls', False), ("ls >| /dev/null; ls", False), ("ls > '/dev/null'; ls", False), ("ls >| out.txt; ls", True), ('ls > "out.txt" && ls', True),
    ("ls 2> err.txt; ls", True), ("ls &> out.txt; ls", True), ("ls >& out.txt; ls", True), ("ls >&2; ls", False), ("ls 2>&1; ls", False), ("ls 2>&-; ls", False),
    ("ls &>> out.txt; ls", False), ("ls < in.txt; ls", False), ("echo 'a > b'; ls", False), ("echo a \\> b; ls", False), ("ls # > b\nls", False),
    ("ls > >(cat); ls", False), ("ls | Out-File log.txt; ls", True), ("Get-Content a.md > $null; ls", False),
    ("cp -rn a b && ls", False), ("cp -r a b && ls", True), ("mv -vn a b && ls", False), ("cp -t new a && ls", True), ("cp -Sn a b && ls", True),
    ("ls | tee -ai log; ls", False), ("ls | tee -ia log; ls", False), ("ls | tee -i log; ls", True), ("ls | tee data; ls", True),
    ("ls | Out-File log.txt -Append; ls", False), ("ls | out-file -append log.txt; ls", False),
    ("find src -exec sed -i s/a/b/ @ + && ls", True), ("find . -name del && ls", False), ("find . -name rm -print && ls", False),
    ("find . -exec rm @ \\; && ls", True), ("find . -ok rm @ \\; ; ls", True), ("find . -okdir rm @ \\; ; ls", True), ("find . -execdir ls @ + && ls", False),
    ("find . -exec ls @ \\; -delete && ls", True), ("find src -exec rm @ +", False),
    ("for f in a; do cat $f; done > out.txt && cat out.txt", True), ("if ls; then ls; fi > out.txt; cat out.txt", True),
    ("case x in a) ls;; esac > out.txt; cat out.txt", True), ("{ ls; ls; } > out.txt; cat out.txt", True), ("(ls; ls) > out.txt; cat out.txt", True),
    ("for f in a; do cat $f; done > out.txt", False), ("for f in a; do cat $f; done >> out.txt && ls", False), ("(ls; ls) > out.txt", False),
    ("command -v rm || echo no", False), ("command -V rm || echo no", False), ("command -pv rm || echo no", False), ("command rm a || echo no", True),
    ("bash <<'E'\nrm a\nls\nE", True), ("echo \"$(rm a; ls)\"", True), ("pwsh -c 'Remove-Item a; ls'", True),
])
def test_only_a_joined_command_that_replaces_a_file_is_refused(command, refused):
    errors = [e for e in _run_errors(command) if "deletes or overwrites" in e]
    assert len(errors) == refused, errors


@pytest.mark.parametrize("command,refused", [
    ("grep -h row docs/a.md |\nsort > out.txt", False), ("ls src |\nxargs rm", False), ("ls src |&\nxargs rm", False), ("ls src | # the files\n\nxargs rm", False),
    ("ls src &&\nrm a", True), ("ls src ||\nrm a", True), ("ls src\nrm a", True), ("ls src |\ncat\nrm a", True), ("cat <<E |\nrow\nE\nsort > out.txt", False),
    ('for f in docs/*.md; do wc -c "$f"; done | sort -n > sizes.txt', False), ("(ls a; ls b) | sort > out.txt", False), ("{ ls a; ls b; } | sort > out.txt", False),
    ('for f in docs/*.md; do wc -c "$f"; done | sort -n > sizes.txt && cat sizes.txt', True), ("(ls a; ls b) | sort > out.txt; cat out.txt", True),
    ("(ls a; ls b) | cat | sort > out.txt", False), ("ls; (ls a; ls b) | sort > out.txt", True), ("(ls a; ls b) | while read -r f; do echo $f; done > out.txt", False),
    ("for f in a b; do rm $f; done | cat", False), ("ls | (sort; ls) > out.txt", False), ("if ls a; then ls b; fi | tee out.txt", False),
    ("find build -name '*.tmp' | while read -r f; do rm \"$f\"; done", False), ("while read -r f; do rm \"$f\"; done < list.txt", False),
    ("while IFS= read -r f || [ -n \"$f\" ]; do rm \"$f\"; done < list.txt", False), ("while read -r f\ndo\n  rm $f\ndone < list.txt", False),
    ("until read -r f; do rm $f; done", False), ("while read -r f; do rm $f; ls; done < list.txt", True), ("for f in a; do rm $f; ls; done", True),
    ("while read -r f; do rm $f; done < list.txt; ls", True), ("while read -r f; do rm $f; done < list.txt > out.txt; ls", True), ("while test -e a; do rm a; done", True),
    ("for f in a; do read -r x; rm $f; done", True), ("if test -e a; then rm a; fi", True), ("for d in a b; do for f in $d; do rm $f; done; done", False),
    ("for d in a b; do ls; for f in $d; do rm $f; done; done", True), ("ls a; for f in b; do rm $f; done", True), ("(rm a); ls", True), ("(rm a)", False),
    ("cp $(cd src && pwd)/a.md b.md", False), ('cp "$(cd src && pwd)/a.md" b.md', False), ("cp `cd src && pwd`/a.md b.md", False),
    ("diff <(cd a && ls) <(cd b && ls) > d.txt", False), ("echo $(rm a && ls)", True), ("echo $(ls) $(rm a; ls)", True), ("cp $(cd src && pwd)/a.md b.md && ls", True),
    ("cp $(ls; ls) b; ls", True), ("echo $(for f in a; do rm $f; done)", False), ("ls > $Null; ls", False), ("ls > $NULL; ls", False), ("ls > Nul; ls", False), ("ls > $Nullable; ls", True),
])
def test_only_a_command_of_another_list_entry_is_a_neighbour(command, refused):
    errors = [e for e in _run_errors(command) if "deletes or overwrites" in e]
    assert len(errors) == refused, errors


@pytest.mark.parametrize("command,refused", [
    ("perl -Mstrict -e 1", False), ("perl -Ilib -e 1", False), ("perl -I lib -e 1", False), ("perl -e -i", False), ("perl tools/a.pl -i", False),
    ("perl -Mre -e 1", False), ("perl -ne 'print if /i/' f", False), ("sed -n -e '/i/p' f", False), ("sed -fscript.sed f", False), ("sed -e i f", False),
    ("perl -pi -e 1 f", True), ("perl -i.bak -e 1 f", True), ("perl -Mstrict -pi -e 1 f", True), ("perl -0777pi -e 1 f", True), ("perl -gpi -e 1 f", True), ("perl -e 1 -pi f", True),
    ("sed -i s/a/b/ f", True), ("sed -i.bak s/a/b/ f", True), ("sed -ni p f", True), ("sed -Ei s/a/b/ f", True), ("sed s/a/b/ f -i", True),
    ("sed -e s/a/b/ --in-place=.bak f", True), ("sudo -u bob rm a", True),
])
def test_only_the_switch_i_edits_in_place(command, refused):
    errors = _run_errors(f"ls && {command}")
    if refused:
        _only(errors, f"{RUN_AT}: 'command' deletes or overwrites a path and is joined with another command")
    else:
        assert errors == []


@pytest.mark.parametrize("command", [
    "rm -r build", "test ! -e build", "ls src | xargs rm", "rm $(cat list.txt)", "python tools/key.py > out.txt", "python tools/key.py 2>/dev/null && ls",
    "python tools/key.py >/dev/null 2>&1 && ls", "python tools/key.py >> out.txt && ls", "echo 'rm a' && ls", "cat a.txt | tee -a b.txt; ls",
    "cp -n a.txt b.txt && ls", "for f in a b; do rm $f; done", "ls src && python tools/key.py",
])
def test_a_delete_of_its_own_and_a_join_without_one_pass(command):
    assert _run_errors(command) == []


@pytest.mark.parametrize("command,text,ok", [
    ("pip install pandas", "Run the checks.", False), ("pip install pandas", "Install pandas.", True),
    ("pip install pandas", "Install the packages.", False), ("pip install pandas", "Use pandas.", False),
    ("python -m pip install --upgrade 'pandas>=2'", "Install pandas 2.", True), ("python -m pip install pandas", "Run it.", False),
    ("npm ci", "Install the locked packages.", True), ("npm ci", "Build it.", False), ("uv pip install rich", "Print it.", False),
    ("pip install -r tools/requirements.txt", "Install the packages of requirements.txt.", True),
    ("claude plugin install press", "Load it.", False), ("pip uninstall pandas", "Run it.", False), ("Install-Module Press", "Run it.", False),
    ("pip list", "Run it.", True), ("npm run install-hooks", "Run it.", True), ("grep install docs/a.md", "Run it.", True),
])
def test_an_install_stands_in_the_text_of_its_step(command, text, ok):
    errors = _run_errors(command, text)
    if ok:
        assert errors == []
    else:
        _only(errors, f"{RUN_AT}: 'command' installs, updates or removes a package")


@pytest.mark.parametrize("command,text,ok", [
    ("pip \\\ninstall x", "Run the checks.", False), ("pip install pandas > log.txt", "Install pandas.", True), ("pip install pandas 2>&1", "Install pandas.", True),
    ("bash <<'E'\npip install pandas\nE", "Run it.", False), ("echo \"pip install x\"", "Run it.", True), ("find . -exec pip install @ +", "Run it.", False),
])
def test_an_install_is_read_as_the_shell_reads_it(command, text, ok):
    errors = [e for e in _run_errors(command, text) if "installs, updates or removes" in e]
    assert len(errors) == (not ok), errors


@pytest.mark.parametrize("command,text,ok", [
    ("npm --prefix web ci", "Build it.", False), ("npm --prefix web ci", "Install the locked packages.", True), ("npm --prefix web install left-pad", "Install it.", False),
    ("npm --prefix web install left-pad", "Install left-pad.", True), ("yarn --cwd web add left-pad", "Build it.", False), ("uv --directory tools sync", "Build it.", False),
    ("pnpm -C web add left-pad", "Build it.", False), ("pnpm --dir web install", "Build it.", False), ("uv --project tools add rich", "Build it.", False),
    ("npm --prefix=web ci", "Build it.", False), ("make -C web install", "Build it.", False), ("make -n install", "Build it.", False), ("npm -w web install left-pad", "Build it.", False),
    ("pnpm -w add left-pad", "Build it.", False), ("python -m pip --proxy http://a install x", "Build it.", False), ("uv --project tools pip install rich", "Install rich.", True),
    ("yarn add --cwd web left-pad", "Install left-pad.", True), ("npm --prefix install run build", "Build it.", True), ("npm --prefix web run build", "Build it.", True),
    ("make -C web deploy", "Build it.", True),
])
def test_an_option_with_a_value_hides_no_install(command, text, ok):
    errors = [e for e in _run_errors(command, text) if "installs, updates or removes" in e]
    assert len(errors) == (not ok), errors


@pytest.mark.parametrize("command,refused", [
    ("uv add evil", True), ("uv add --workspace evil", True), ("pnpm add --workspace evil", True), ("pnpm --workspace add evil", True), ("npm install --workspace web left-pad", False),
    ("npm --workspace web install left-pad", False), ("npm install -w web left-pad", False), ("pnpm add -F web left-pad", False), ("npm install --workspace web evil", True),
    ("conda install -C evil", True), ("mamba install -C evil", True), ("conda install -n web -c forge left-pad", False), ("dnf install -C evil", True), ("dnf -C install evil", True), ("yum install -C evil", True),
    ("uv add -n evil", True), ("poetry add -n evil", True), ("npm install -n evil", True), ("cargo add -n evil", True), ("brew install -n evil", True), ("go install -n evil", True), ("dotnet add -n evil", True),
    ("choco install -n evil", True), ("choco install -i evil", True), ("apk add -i evil", True), ("brew install -i evil", True), ("winget install -i evil", True), ("winget install --name evil", True),
    ("pnpm update -i evil", True), ("yarn add -i evil", True), ("bun update -i evil", True), ("scoop install -i evil", True), ("make install -n evil", True), ("make install -i evil", True), ("make install -t evil", True),
    ("pip install -i http://a -c b.txt -t web left-pad", False), ("gem install -n web -i web left-pad", False), ("apk add -t web left-pad", False), ("apt-get install -t stable -c b.txt left-pad", False),
    ("uv pip install -i http://a -t web left-pad", False), ("uv add -c b.txt left-pad", False),
])
def test_an_option_without_a_value_hides_no_package(command, refused):
    errors = [e for e in _run_errors(command, "Install left-pad.") if "installs, updates or removes" in e]
    assert len(errors) == refused, errors


def test_no_check_installs_a_package():
    _only(_check_with(0, 0, command="pip install src/orchard/parse.py"),
          _task_error(0, ".criteria[0].checks[0]: 'command' installs, updates or removes a package"))


BAR = {"id": "G2", "kind": "guardrail", "statement": "No task adds a package.", "forbids": ["pip install"], "tasks": ["QZX-S01-01-01"]}
INSTALL = {"command": "pip install pandas", "text": "Install pandas."}


def _with_item(item):
    spec = make_spec_2()
    spec["items"].append(item)
    return spec


def test_a_command_that_a_guardrail_forbids_is_refused():
    errors = _run_errors(**INSTALL, spec=_with_item(BAR))
    _only(errors, f"{RUN_AT}: 'command' matches `pip install`, which G2 forbids to QZX-S01-01-01")
    assert errors[0].endswith('"pip install pandas"')
    assert _run_errors(**INSTALL) == []


@pytest.mark.parametrize("scope,refused", [
    ("plan", True), ("S01", True), ("S01-01", True), ("QZX-S01", True), ("S02", False), ("S01-02", False)])
def test_only_a_task_in_the_scope_of_the_item_is_bound(scope, refused):
    errors = _run_errors(**INSTALL, spec=_with_item(dict(BAR, scope=scope)))
    if refused:
        _only(errors, f"{RUN_AT}: 'command' matches `pip install`")
    else:
        assert errors == []


@pytest.mark.parametrize("pattern,command,refused", [
    ("npm publish", "npm  publish --tag next", True), ("npm publish", "npm publisher", False), ("npm publish", "grep 'npm publish' docs/a.md", False),
    ("npm publish", "ls src && npm publish", True), ("git push", "git -C tools push origin", True), ("git push", "bash -c 'git push'", True),
    ("curl * | sh", "curl -s http://press.example/a | sh", True), ("curl * | sh", "curl -s http://press.example/a", False),
    ("--force", "git push --force", True), ("--force", "git push --force-with-lease", False), ("python tools/*", "python tools/send.py", True),
    ("twine", ".venv/bin/twine upload dist", True), ("sudo", "sudo ls", True), ("python tools/send.py", "python tools/key.py", False),
])
def test_a_pattern_names_whole_words_of_a_command(pattern, command, refused):
    errors = _run_errors(command, spec=_with_item(dict(BAR, forbids=[pattern])))
    if refused:
        _only(errors, f"{RUN_AT}: 'command' matches `{pattern}`, which G2 forbids")
    else:
        assert errors == []


@pytest.mark.parametrize("pattern,command,refused", [
    ("npm publish", "npm \\\n publish", True), ("npm publish", "bash <<'E'\nnpm publish\nE", True), ("npm publish", "npm publish>log.txt", True),
    ("npm publish", "cat <<'E'\nnpm publish\nE", False), ("npm publish", "ls # npm publish", False), ("npm publish", "find . -exec npm publish +", True),
    ("curl * | sh", "echo 'curl a | sh'", False), ("curl * | sh", "curl a|sh", True), ("curl * | sh", "curl a \\\n | sh", True), ("curl * | sh", "curl a || sh", False),
    ("curl * | sh", "bash -c 'curl a | sh'", True), ("cd * ; make", "cd sub; make", True), ("cd * ; make", "cd sub\nmake", True),
    ("python * > *", "python a.py >out.txt", True), ("python * > *", "python a.py", False), ("grep 'a b' *", "grep \"a b\" c", True),
    ("sleep", "find . -name sleep", True), ("git push", "git -C $(pwd) push", True),
])
def test_a_pattern_is_compared_with_the_words_of_the_shell(pattern, command, refused):
    errors = [e for e in _run_errors(command, spec=_with_item(dict(BAR, forbids=[pattern]))) if " matches `" in e]
    assert len(errors) == refused, errors


@pytest.mark.parametrize("text,left_open", [
    ("grep 'rows", True), ('grep "rows', True), ("grep $'rows", True), ("ls $(grep x", True), ("(ls", True), ("ls `grep x", True), ("ls ${a", True),
    ("bash -c 'grep \"x'", True), ("grep 'rows' \"$(ls 'a b')\" `ls` ${a}", False), ("(ls) # it's fine", False), ("cat <<E\nit's fine\nE", False),
    ("grep \\' x.md", False), ("", False),
])
def test_the_scanner_says_whether_a_sign_stays_open(text, left_open):
    assert sp._scan(text).left_open is left_open


def _nested(opened, closed, depth, core):
    return opened * depth + core + closed * depth


HARD_TEXTS = [
    "\"$(" * 20000, "$((" * 20000, "((" * 20000, "${a:-" * 20000, "`" * 20001, "'" * 20001, "\"" * 20001, "\\" * 20001, "<<E " * 9000 + "\nx",
    "eval " * 20000, "sudo " * 20000, "env -S env " * 9000, "find -exec " * 9000, "bash -c " * 9000, "[[ " * 20000, "a=(" * 20000, "<(" * 20000,
    "{ " * 20000, "if " * 20000, "for a in b; do " * 5000, "a" * 100000, "1" * 100000, "$a" * 30000, "$a " + " " * 100000, "#" * 100000, "a > " * 20000,
    "\"$((\" " * 9000, "$((a) b) " * 9000, "(( ' " * 9000, "cat <<E\n$(\nE\n" * 5000, "x[" * 20000, "a=" * 20000, "\n" * 50000, "git -C a " * 9000, "$(cd a; " * 9000,
    "rm a; " * 9000, "rm a | " * 9000, "cd a; " * 9000, "pushd a; " * 9000, "\t" * 50000, "<<-E\n" + "\t" * 50000,
    _nested('eval "$(', ')"', 60, "ls"), _nested("$(", ")", 5000, "ls"), _nested("(", ")", 5000, "ls"), _nested("`", "`", 5000, "ls"),
    _nested("bash <<E\n$(", ")\nE\n", 60, "ls"),
]


def _time_to_read(text):
    """The seconds of the processor that the readers of a command need for a text, so that a busy machine adds little."""
    started = time.process_time()
    sp._scan(text)
    sp._shell_scripts(text)
    sp._counts_alike(text, text, None)
    sp._prints_count(text)
    sp._judges_nothing(text)
    sp._lint_shell(text, "run", "", [], {})
    sp._bars(text, {}, {"plan": {"items": [{"forbids": ["npm *", "curl * | sh"]}]}, "config": NO_MAKE})
    return time.process_time() - started


@pytest.mark.parametrize("text", HARD_TEXTS, ids=range(len(HARD_TEXTS)))
def test_a_long_text_of_open_signs_is_read_in_one_pass(text):
    # One pass takes twice as long for twice the text. A reader that starts again at each sign takes four times as long.
    spent = _time_to_read(text)
    assert spent < 4 or spent < 3 * _time_to_read(text[:len(text) // 2])


def test_no_text_ends_the_scanner_in_a_traceback():
    signs = ["'", '"', "\\", "\n", "$(", "$((", "((", "))", ")", "(", "`", "${", "}", "{", "[[", "]]", "<<E", "<<'E'", "<<-E", "E", "<<<", "<", ">", ">|", ">&", "&>",
             "|", "||", "&", "&&", ";", ";;", "#", "$", "$x", "$env:A", "=", "x=", "x=(", " ", " ", " ", "\t", "\r\n", "git", "stash", "-C", "cd", "popd", "bash", "-c", "pwsh", "-Command",
             "env", "-S", "timeout", "command", "-v", "find", "-exec", "+", "for", "do", "done", "read", "printf", "getopts", "eval", "sudo", "grep", "-m", "--", "$'", "\0", "\u2013"]
    chance = random.Random(20)
    for _ in range(4000):
        text = "".join(chance.choice(signs) for _ in range(chance.randrange(1, 25)))
        found = sp._scan(text)
        assert all(isinstance(word, str) for part in found.parts for word in part.typed), text
        for rule in (sp._program, sp._prints_count, sp._counted_by, sp._shell_scripts, sp._judges_nothing):
            rule(text)
        assert sp._counts_alike(text, text, None), text
        assert isinstance(_run_errors(text, config=NO_MAKE), list) if chance.random() < 0.02 else True


def test_each_command_of_a_task_and_a_fact_is_compared():
    spec = _with_item(dict(BAR, forbids=["grep -rlc", "wc -c", "python -m pytest"]))
    starts = ["plan.facts[0]", _task_error(0, ".criteria[0].checks[0]"), _task_error(0, ".claims[0]")]
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 3
    for start in starts:
        assert any(e.startswith(f"{start}: 'command' matches") for e in errors), (start, errors)
    outside = _with_item(dict(BAR, forbids=["wc -c"], scope="S01"))
    assert sp.lint_spec(outside, TEMPLATES) == []


def test_the_commands_of_an_effect_are_compared():
    def errors_of(pattern):
        def lint(spec):
            spec["items"].append(dict(BAR, forbids=[pattern]))
            return sp.lint_spec(spec, TEMPLATES)
        return _effect_errors(dict(PAID, **UNDO), lint=lint)
    _only(errors_of("git diff"), f"{EFFECT_AT}.before: 'command' matches `git diff`")
    _only(errors_of("cmp"), f"{EFFECT_AT}: 'control' matches `cmp`, which G2 forbids")
    _only(errors_of("cp"), f"{EFFECT_AT}: 'undo' matches `cp`, which G2 forbids")


def test_forbids_stands_on_a_rule_a_constraint_or_a_guardrail_with_a_known_scope():
    _only(_item_errors(dict(BAR, kind="risk", settled_by="nothing")), "plan.items[2]: 'forbids' belongs to an item of the kind")
    _only(_item_errors(dict(BAR, scope="the press")), "plan.items[2]: 'scope' must be `plan`, a sprint such as `S02`")
    assert _item_errors(dict(BAR, kind="constraint")) == []


def test_a_repository_of_the_config_forbids_a_command_there():
    config = {"repos": [{"path": ".", "forbids": ["npm publish"]}, {"path": "tools/press", "forbids": ["git push"]}]}
    _only(_run_errors("npm publish", config=config), f"{RUN_AT}: 'command' matches `npm publish`, which config.repos[0] forbids")
    for command, more in (("git push", {"folder": "tools/press"}), ("git -C tools/press push", {}), ("cd tools/press && git push", {}),
                          ("git push", {"folder": "tools/press/src"})):
        _only(_run_errors(command, config=config, **more), f"{RUN_AT}: 'command' matches `git push`, which config.repos[1] forbids")
    # The entry with the longest path decides, so the list of the root does not hold below it.
    for command, more in (("git push", {}), ("npm publish", {"folder": "tools/press"}), ("git push", {"folder": "tools/presses"})):
        assert _run_errors(command, config=config, **more) == []


NO_MAKE = {"repos": [{"path": ".", "forbids": ["make *"]}, {"path": "sub", "forbids": ["npm *"]}]}


@pytest.mark.parametrize("command", [
    "git -C C:/other make x", "cd C:/other && make x", "cd ~/other && make x", "cd .. && make x", "cd ../other && make x", "cd C:\\other && make x",
    "cd 'C:\\other' && make x", "cd ..\\other && make x", "cd ~ && make x", "cd && make x", "cd ~bob && make x", 'cd "$HOME/other" && make x',
    "cd ${HOME}/other && make x", "cd /other && make x", "cd sub/../.. && make x", "cd /other/a && cd .. && make x", "cd ~/a/.. && make x",
    "cd /other >/dev/null && make x", "Set-Location C:/other; make x", "cd C:/.. && make x",
])
def test_a_folder_outside_the_project_is_below_no_entry(orchard, command):
    assert _run_errors(command, config=NO_MAKE) == []
    assert sp.lint_spec(_changed(0, lambda task: task["steps"][1].update(text="Run it.", runs=[{"command": command}])), TEMPLATES, orchard.root,
                        config={**orchard.config, **NO_MAKE}) == []


@pytest.mark.parametrize("command", [
    "make x", "cd docs && make x", "cd docs/.. && make x", "cd ./docs >/dev/null && make x", "cd ../{name} && make x", "cd {root} && make x",
    "cd '{root}/docs' && make x", "git -C {root}/docs make x", "cd /other && cd {root} && make x", "cd /other && cd - && make x",
    "pushd /other && popd && make x", "make x && cd /other", "cd $(git rev-parse --show-toplevel) && make x",
])
def test_a_path_below_the_project_root_is_inside_in_each_spelling(orchard, command):
    command = command.replace("{root}", orchard.root.as_posix()).replace("{name}", orchard.root.name)
    spec = _changed(0, lambda task: task["steps"][1].update(text="Run it.", runs=[{"command": command}]))
    _only(sp.lint_spec(spec, TEMPLATES, orchard.root, config={**orchard.config, **NO_MAKE}), f"{RUN_AT}: 'command' matches `make *`, which config.repos[0]")


WEB = {"repos": [{"path": ".", "forbids": ["go test *"]}, {"path": "web", "forbids": ["make *", "npm *", "yarn publish", "uv publish", "tar *"]}]}


@pytest.mark.parametrize("command,refused", [
    ("make -C web deploy", True), ("npm --prefix web publish", True), ("make deploy -C web", True), ("make -Cweb deploy", True), ("make --directory=web deploy", True),
    ("npm --prefix=web publish", True), ("yarn --cwd web publish", True), ("uv --directory web publish", True), ("cd web && make -C sub x", True), ("cd sub && make -C ../web x", True),
    ("make -C . -C web x", True), ("env -C web make deploy", True), ("sudo -D web make deploy", True), ("make -C $(pwd) x", False),
    ("make deploy", False), ("make -C docs deploy", False), ("make -C webs deploy", False), ("make -C web/.. deploy", False), ("cd web && make -C .. x", False),
    ("npm run x -- --prefix web", False), ("grep -C web x", False), ("go -C docs test ./...", True), ("go -C web test ./...", False),
])
def test_a_folder_option_names_the_folder_of_the_program(command, refused):
    errors = [e for e in _run_errors(command, config=WEB) if " matches `" in e]
    assert len(errors) == refused, errors


OTHER = {"repos": [{"path": "other", "forbids": ["make *", "tar *", "just *", "npm *", "uv *", "uv publish", "poetry *", "cargo *", "cargo build"]}]}


def _bars_in_other(command):
    return len([e for e in _run_errors(command, config=OTHER) if " matches `" in e])


@pytest.mark.parametrize("command,refused", [
    ("make build > other/log", True), ("make -C libs build > other/log", True), ("make -C libs build 2>> other/log", True), ("make -C libs build < other/list", True),
    ("npm --prefix libs run build > other/log", True), ("env -C libs make build > other/log", True), ("cd other && make -C ../libs build > log", True), ("cd libs && make -C sub build > ../other/log", True),
    ("make -C libs build > log", False), ("make -C libs build > libs/other/log", False), ("cd other && make -C ../libs build 2>&1", False), ("cd other && make -C ../libs build >/dev/null 2>&1", False),
    ("cd other && make -C ../libs build > ../log", False), ("env -C libs bash -c 'make build > other/log'", False), ("env -C other bash -c 'make -C ../libs build > log'", True),
    ("make -C libs build > $(cat other/name)", False),
])
def test_the_shell_opens_a_redirect_in_its_own_folder(command, refused):
    assert _bars_in_other(command) == refused


@pytest.mark.parametrize("command,refused", [
    ("tar -xf other/a.tar", True), ("tar -xf other/a.tar -C libs", True), ("tar -C libs -xf other/a.tar", True), ("tar -xzfother/a.tar -C libs", True), ("tar -x --file=other/a.tar -C libs", True),
    ("tar -x -C libs --file other/a.tar", True), ("tar xf other/a.tar -C libs", True), ("tar xfC other/a.tar libs", True), ("cd other && tar -xf a.tar -C ../libs", True), ("cd other && tar xf a.tar -C ../libs", True),
    ("tar -cf x.tar other/src -C libs b", True), ("tar -cf x.tar -C libs a -C ../other b", True), ("tar -xzC other -f a.tar", True), ("tar xfC a.tar other", True), ("tar -cf x.tar -C other a -C ../libs b", True),
    ("tar -xf a.tar -C libs", False), ("tar -cf x.tar -C libs other/src", False), ("cd other && tar -xf ../a.tar -C ../libs", False), ("env -C libs tar -xf other/a.tar -C sub", False),
    ("cd other && tar -xf - -C ../libs", False), ("tar -xvfC other", False), ("tar", False),
    ("just -d libs -f other/justfile x", True), ("just --justfile=other/justfile --working-directory libs x", True), ("just -d libs -f justfile x", False), ("make -C libs -f other/Makefile x", False),
])
def test_a_program_opens_its_first_file_before_it_changes_the_folder(command, refused):
    assert _bars_in_other(command) == refused


@pytest.mark.parametrize("command,refused", [
    ("uv run x other/a.py", True), ("uv run --project tools x other/a.py", True), ("uv run --project other x", True), ("uv run --project=other x", True), ("uv --project other sync", True),
    ("uv --directory other run x", True), ("uv --directory libs --project ../other run x", True), ("poetry -P tools run x other/a.py", True), ("poetry --project other run x", True), ("poetry -Pother run x", True),
    ("poetry -C other run x", True), ("cargo --manifest-path=other/Cargo.toml test", True), ("cargo test --manifest-path other/Cargo.toml", True),
    ("uv run --project tools x a.py", False), ("uv --directory libs --project other run x", False), ("uv --directory libs run x other/a.py", False), ("uv --project $(pwd) run x", False),
    ("poetry -C libs run x other/a.py", False), ("cargo --manifest-path=libs/Cargo.toml test", False), ("npm --prefix other run x", True), ("npm --prefix libs run x other/a.js", False),
])
def test_an_option_that_selects_a_project_keeps_the_folder(command, refused):
    assert _bars_in_other(command) == refused


def test_a_pattern_sees_no_option_that_selects_a_project():
    for command in ("uv --project other publish", "cargo --manifest-path=other/Cargo.toml build"):
        assert _bars_in_other(command) == 2


@pytest.mark.parametrize("command,powershell,refused", [
    ("cd tools\\press; npm publish", {"shell": "powershell"}, True), ("cd tools\\press; npm publish", {}, False), ("cd 'tools\\press'; npm publish", {"shell": "pwsh"}, True),
    ('cd "tools\\press\\"; npm publish', {"shell": "PowerShell"}, True), ("Set-Location .\\tools\\press\\; npm publish", {"shell": "powershell"}, True),
    ("npm --prefix tools\\press publish", {"shell": "powershell"}, True), ("cd tools\\press; npm `\n publish", {"shell": "powershell"}, True),
    ("cd tools\\pressed; npm publish", {"shell": "powershell"}, False), ("bash -c 'cd tools\\press; npm publish'", {"shell": "powershell"}, False),
])
def test_a_backslash_parts_folders_when_the_shell_is_powershell(command, powershell, refused):
    config = {"repos": [{"path": "tools/press", "forbids": ["npm publish"]}]}
    for more, on_task in ((powershell, {}), ({}, powershell)):  # the shell of the task holds for its commands too
        spec = _changed(0, lambda task, on_task=on_task: task.update(on_task))
        errors = [e for e in _run_errors(command, spec=spec, config=config, **more) if " matches `" in e]
        assert len(errors) == refused, errors


def test_a_repository_beside_the_project_has_an_entry_of_its_own(orchard):
    config = {**orchard.config, "repos": [{"path": "../press", "forbids": ["make *"]}]}
    beside = (orchard.root.parent / "press").as_posix()
    for command, refused in ((f"cd {beside}/src && make x", True), ("cd ../press && make x", True), ("cd ../presses && make x", False), ("make x", False)):
        spec = _changed(0, lambda task, command=command: task["steps"][1].update(text="Run it.", runs=[{"command": command}]))
        errors = sp.lint_spec(spec, TEMPLATES, orchard.root, config=config)
        assert len(errors) == refused, (command, errors)


@pytest.mark.parametrize("command,folders", [
    ("(cd sub && x) && y", ["", "sub", ""]), ("(cd sub && x); x", ["", "sub", ""]), ("echo $(cd sub && ls); y", ["", "", "sub", ""]),
    ("cd sub && y", ["", "sub"]), ("(cd a && (cd b && x) && y) && z", ["", "a", "a/b", "a", ""]), ("echo `cd sub && ls`; y", ["", "", "sub", ""]),
    ("cd sub && (x) && y", ["", "sub", "sub"]), ("{ cd sub; x; }; y", ["", "sub", "sub"]), ("f() { cd sub; }; y", ["", "", "sub"]),
    ("(cd sub && echo $((2*(1+n))) && x); y", ["", "sub", "sub", ""]), ("cd sub | cat; y", ["", "", ""]), ("ls | cd sub; y", ["", "", ""]),
    ("cd sub && ls | cat; y", ["", "sub", "sub", "sub"]), ("cd sub & y", ["", ""]), ("cd a; cd b && ls & y", ["", "a", "a/b", "a"]),
    ("(cd sub; x", ["", "sub"]), ("cd sub; x) ; y", ["", "sub", "sub"]), ("pushd a; popd; y", ["", "a", ""]),
])
def test_the_folder_of_a_subshell_ends_with_it(command, folders):
    ((*parts,),) = sp._shell_scripts(command)
    assert [part.folder.rstrip("/") for part in parts] == folders


def test_a_subshell_between_double_quotes_keeps_its_folder_too():
    _line, script = sp._shell_scripts('echo "$(cd sub && ls) $(y)"')
    assert [(part.bare[0], part.folder.rstrip("/")) for part in script] == [("cd", ""), ("ls", "sub"), ("y", "")]


@pytest.mark.parametrize("command,pattern", [
    ("(cd sub && x) && make y", "make *"), ("(cd sub && npm test); npm test", "npm *"), ("echo $(cd sub && ls); make y", "make *"),
    ("echo `cd sub && ls`; make y", "make *"), ("cd sub && make y", None),
])
def test_a_command_behind_a_subshell_runs_in_the_folder_before_it(command, pattern):
    errors = _run_errors(command, config=NO_MAKE)
    if pattern:
        _only(errors, f"{RUN_AT}: 'command' matches `{pattern}`")
    else:
        assert errors == []


def test_no_wrong_value_of_a_verdict_or_a_forbidden_command_ends_in_a_traceback():
    def full():
        spec = _with_item(dict(BAR, scope="S01"))
        spec["facts"].append({"id": "grades", "kind": "words", "from": "assumption", "outcomes": _outcomes("PASS", *BAD_WORDS)})
        task = spec["sprints"][0]["sessions"][0]["tasks"][0]
        task["verdicts"] = [dict(VERDICT, name="Class", second="QZX-S01-01-02", controls=CONTROLS)]
        task["claims"] = [dict(SOURCED)]
        task["outputs"][1].update(rows=["Class: >= 1"])
        task["outputs"][1]["holds"].append(dict(STATUS, kind="column"))
        task["criteria"][1]["outcomes"] = _outcomes("PASS", *BAD_WORDS)
        task["steps"][1]["runs"] = [{"command": "cd tools && git push", "folder": "src"}]
        return copy.deepcopy(spec)

    config = {"repos": [{"path": "tools", "forbids": ["npm publish"]}]}
    assert sp.lint_spec(full(), TEMPLATES, config=config) == []
    paths = [p for p in _paths_of(full()) if {"items", "facts", "verdicts", "claims", "outputs", "steps", "criteria", "mode"} & set(p)]
    assert len(paths) > 80
    for path in paths:
        for value in (None, 7, True, "", "x", "'", "git -C", "\"$(", [], [[]], [{}], {}, {"kind": []}):
            spec = full()
            owner = spec
            for part in path[:-1]:
                owner = owner[part]
            owner[path[-1]] = value
            assert isinstance(sp.lint_spec(spec, TEMPLATES, config=config), list), (path, value)
    for entry in (None, 7, {"path": 7, "forbids": 7}, {"path": "", "forbids": ["", 3]}, {"forbids": ["x"]}, {"path": "/x", "forbids": ["*"]}):
        assert isinstance(sp.lint_spec(full(), TEMPLATES, config={"repos": [entry]}), list), entry


# ---- typed Required Context rows

SPAN_ROW = {"kind": "span", "priority": 2, "path": "docs/orchard-guide.md", "span": "lines 10-40",
            "kib": 2.0, "tokens_k": 0.8, "purpose": "the ledger rules"}
COMMAND_ROW = {"kind": "command", "priority": 3, "command": "Grep 'ledger' over src/orchard", "lines": 12,
               "bytes": "~900", "kib": 0.9, "tokens_k": 0.4, "purpose": "call sites"}
TASK_REL = "Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-01-Sonnet-ParseRows.md"


def _spec_with_rows(*rows):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["required_context"].extend(copy.deepcopy(list(rows)))
    return spec


@pytest.mark.parametrize("row", [SPAN_ROW, COMMAND_ROW], ids=["span", "command"])
def test_typed_row_passes_lint_and_renders_in_template_form(row):
    spec = _spec_with_rows(row)
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    task = files[TASK_REL]
    assert sp.unmasked_braces(task) == []
    line = next(ln for ln in task.split("\n") if ln.startswith(f"| {row['priority']} |"))
    if row["kind"] == "span":
        assert "`docs/orchard-guide.md` lines 10-40" in line
        assert "— span row" in line
    else:
        assert "`Grep 'ledger' over src/orchard` — 12 lines / ~900 bytes returned" in line
        assert "— command-corpus row" in line


@pytest.mark.parametrize("row,field", [(SPAN_ROW, "span"), (COMMAND_ROW, "bytes")], ids=["span", "command"])
def test_typed_row_missing_a_field_fails_lint_quoted(row, field):
    bad = {k: v for k, v in row.items() if k != field}
    errors = sp.lint_spec(_spec_with_rows(bad), TEMPLATES)
    assert len(errors) == 1
    assert f"missing {field}" in errors[0]
    assert json.dumps(bad) in errors[0]


def test_typed_rows_get_a_resolution_record_and_its_removal_is_detected():
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW)
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    text = sp.render_all(spec, TEMPLATES)[0][TASK_REL]
    records = [ln for ln in text.split("\n") if not ln.startswith("|") and "2030-01-15: `" in ln]
    assert len(records) == 2, records
    assert any("`docs/orchard-guide.md` lines 10-40" in ln for ln in records)
    assert any("`Grep 'ledger' over src/orchard`" in ln and "12" in ln and "~900" in ln for ln in records)
    assert sp.unmasked_braces(text) == []
    assert sp.resolution_gaps(text, task) == []
    stripped = "\n".join(ln for ln in text.split("\n") if ln not in records)
    assert len(sp.resolution_gaps(stripped, task)) == 2


def test_unknown_row_kind_fails_lint():
    errors = sp.lint_spec(_spec_with_rows(dict(SPAN_ROW, kind="glob")), TEMPLATES)
    assert len(errors) == 1 and "kind must be path, span or command" in errors[0]


# ---- the derived Role column

PIPE_COMMAND_ROW = dict(COMMAND_ROW, priority=4, command="Grep 'ledger|index' over src/orchard")
CREATE_CELL = "CREATE (plan-time estimate)"
READ_ESTIMATE_CELL = "READ (plan-time estimate)"
SESSION_REL = "Sprint-01-LedgerCore/Session-01-ReadPath"


def _path_row(priority, path):
    return {"priority": priority, "path": path, "kib": 4.0, "tokens_k": 1.5, "purpose": "a file"}


def _project(tmp_path):
    root = tmp_path / "project"
    (root / "src/orchard").mkdir(parents=True)
    (root / "src/orchard/ledger.py").write_text("ledger = {}\n" * 40, encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs/orchard-guide.md").write_text("A ledger rule.\n" * 60, encoding="utf-8")
    return root


def _context_rows(text):
    """(header cells, {File cell: row cells}) of the Required Context table, every row at the header's width."""
    section = text.split("## Required Context", 1)[1].split("\n**Context subtotal:**", 1)[0]
    table = [ln for ln in section.split("\n") if ln.startswith("|")]
    header = [c.strip() for c in sp.split_row_cells(table[0])]
    rows = [tsw._cells(ln, len(header)) for ln in table[1:]]
    assert {len(r) for r in rows} == {len(header)}, rows
    return header, {r[1].strip(): r for r in rows[1:]}


def _roles(spec, root):
    header, rows = _context_rows(sp.render_all(spec, TEMPLATES, project_root=root)[0][TASK_REL])
    at = header.index("Role")
    return {name: cells[at].strip() for name, cells in rows.items()}


def _write_back(root, text):
    task = root / "plans/QZX" / TASK_REL
    task.parent.mkdir(parents=True)
    task.write_text(text, encoding="utf-8", newline="\n")
    report = tsw.write_estimates([task], root / "plans/QZX", root)
    # The session folder holds no Orchestration, so only the task file's own entries count.
    report["unreadable"] = [u for u in report["unreadable"] if u["file"] == str(task)]
    return task.read_text(encoding="utf-8"), report


def test_every_required_context_row_has_the_header_cell_count(tmp_path):
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW, PIPE_COMMAND_ROW)
    header, rows = _context_rows(sp.render_all(spec, TEMPLATES, project_root=tmp_path)[0][TASK_REL])
    assert header == ["Priority", "File", "KiB", "~Tokens", "Role", "Purpose"]
    assert len(rows) == 5  # path, span, two commands, self
    # The template's own separator and five example rows hold the header's width too.
    example = [ln for ln in sp.extract_body(TEMPLATES / "task-file.md").split("\n## Required Context", 1)[1].split("\n")
               if ln.startswith("|")][:7]
    assert [len(sp.split_row_cells(ln)) for ln in example] == [6] * 7


def test_role_reads_from_outputs_and_the_disk(tmp_path):
    root = _project(tmp_path)
    absent = "src/orchard/parse.py"
    full_report = f"plans/QZX/{SESSION_REL}/Outputs/QZX-parse.md"
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW, _path_row(5, absent), _path_row(6, "src/other.py"),
                           _path_row(7, "Outputs/QZX-parse.md"), _path_row(8, "Outputs/QZX-peer.md"),
                           _path_row(9, full_report), _path_row(10, "src/orchard/"), _path_row(11, "src/made/"))
    task = _t0(spec)
    task["outputs"] = [absent, "Outputs/QZX-parse.md"]
    span = "`docs/orchard-guide.md` lines 10-40"
    command = "`Grep 'ledger' over src/orchard` — 12 lines / ~900 bytes returned"
    self_cell = f"`{Path(TASK_REL).name}`"
    expected = {"`src/orchard/ledger.py`": "READ", span: "READ", command: "READ", f"`{absent}`": CREATE_CELL,
                "`src/other.py`": READ_ESTIMATE_CELL, "`Outputs/QZX-parse.md`": CREATE_CELL,
                "`Outputs/QZX-peer.md`": READ_ESTIMATE_CELL, f"`{full_report}`": CREATE_CELL, "`src/orchard/`": "READ",
                "`src/made/`": READ_ESTIMATE_CELL, self_cell: "READ"}
    assert _roles(spec, root) == expected
    # Windows and `./` spellings, an existing and an absent directory, a file below one, a span of an output.
    task["outputs"] = [".\\src\\orchard\\ledger.py", "docs/orchard-guide.md", "./src/orchard", ".\\src\\made"]
    expected.update({"`src/orchard/ledger.py`": "EDIT", span: "EDIT", "`src/orchard/`": "EDIT",
                     "`src/made/`": CREATE_CELL, f"`{absent}`": CREATE_CELL,
                     "`Outputs/QZX-parse.md`": READ_ESTIMATE_CELL, f"`{full_report}`": READ_ESTIMATE_CELL})
    assert _roles(spec, root) == expected
    # The file's own name in `outputs` is the one case where the self row is not READ.
    task["outputs"] = [f"plans/QZX/{TASK_REL}"]
    assert _roles(spec, root)[self_cell] == CREATE_CELL


def test_a_session_output_is_one_file_in_either_spelling(tmp_path):
    root = _project(tmp_path)
    short, full = "Outputs/QZX-parse.md", f"plans/QZX/{SESSION_REL}/Outputs/QZX-parse.md"
    for output, path in ((short, full), (full, short)):
        spec = _spec_with_rows(_path_row(5, path), _path_row(6, "Outputs/QZX-peer.md"))
        _t0(spec)["outputs"] = [output]
        roles = _roles(spec, root)
        assert (roles[f"`{path}`"], roles["`Outputs/QZX-peer.md`"]) == (CREATE_CELL, READ_ESTIMATE_CELL), output


@pytest.mark.parametrize("path,expected", [
    ("src/orchard/ledger.py", "READ"),
    ("src/orchard/", "READ"),
    ("src/orchard/new.py", READ_ESTIMATE_CELL),
    ("src/made/", READ_ESTIMATE_CELL),
    # A trailing qualifier is not part of the name, so the file it qualifies decides.
    ("src/orchard/ledger.py:10", "READ"),
    ("src/orchard/ledger.py (helpers)", "READ"),
    ("src/orchard/new.py (helpers)", READ_ESTIMATE_CELL),
    ("{project_root}/src/orchard/ledger.py", "READ"),
    ("{project_root}/src/orchard/new.py", READ_ESTIMATE_CELL),
    # A session output is a file of the plan, which the render reads as absent.
    ("Outputs/QZX-peer.md", READ_ESTIMATE_CELL),
    # A pattern names a set and a command names its own output: neither is one absent file.
    ("src/orchard/*.py", "READ"),
    ("src/made/**/*.py", "READ"),
    ("src/made/**", "READ"),
    ("src/made/**/rows.py", "READ"),
    ("**/rows.py", "READ"),
    ("src/**.py", "READ"),
    ("src/made/** (new)", "READ"),
    ("src/made/** — all rows", "READ"),
    ("src\\made\\**", "READ"),
    ("src/**/made/**", "READ"),
    # A `?` or a `*` that the cell cleaner or the qualifier cut takes off is no wildcard.
    ("**src/orchard/new.py**", READ_ESTIMATE_CELL),
    ("src/orchard/new.py — still new?", READ_ESTIMATE_CELL),
    ("src/orchard/new.py (new?)", READ_ESTIMATE_CELL),
    ("Grep 'ledger' over src/orchard/made.py", "READ"),
])
def test_a_read_row_of_an_absent_file_carries_the_plan_time_flag(tmp_path, path, expected):
    sprint, root = make_spec()["sprints"][0], _project(tmp_path)
    env = SimpleNamespace(task={"outputs": ["src/elsewhere.py"]}, sprint=sprint, session=sprint["sessions"][0],
                          project_root=root)
    assert sp.row_role(_path_row(1, path), env) == expected


@pytest.mark.parametrize("rel,lands_at", [
    ("src/orchard/new.py", "src/orchard/new.py"),
    # The write-back also reads a path from the plan folder, which the render does not know.
    ("Exec-QZX/QZX-Execution-Input.md", "plans/QZX/Exec-QZX/QZX-Execution-Input.md"),
])
def test_a_flagged_read_row_keeps_its_seed_and_flag_until_the_file_is_measured(tmp_path, rel, lands_at):
    root = _project(tmp_path)
    spec = _spec_with_rows(_path_row(5, rel))
    task = sp.render_all(spec, TEMPLATES, project_root=root)[0][TASK_REL]
    seeded, report = _write_back(root, task.replace("<!-- FILL: {O} -->", "2").replace("<!-- FILL: {W} -->", "1"))
    assert (report["errors"], report["unreadable"], report["roles"]) == ([], [], [])
    cells = _context_rows(seeded)[1][f"`{rel}`"]
    assert cells[2:5] == ["4.0", "~1.5K", READ_ESTIMATE_CELL]
    (root / lands_at).parent.mkdir(parents=True, exist_ok=True)
    (root / lands_at).write_text("rows = []\n" * 300, encoding="utf-8")
    tsw.write_estimates([root / "plans/QZX" / TASK_REL], root / "plans/QZX", root)
    landed = _context_rows((root / "plans/QZX" / TASK_REL).read_text(encoding="utf-8"))[1][f"`{rel}`"]
    assert landed[2] != "4.0" and landed[4] == "READ"


@pytest.mark.parametrize("roles,expected", [
    ((READ_ESTIMATE_CELL, "READ"), "READ"),
    (("READ", READ_ESTIMATE_CELL), "READ"),
    ((READ_ESTIMATE_CELL, READ_ESTIMATE_CELL), READ_ESTIMATE_CELL),
])
def test_two_equal_figures_of_one_path_are_an_estimate_only_when_both_rows_are_flagged(tmp_path, roles, expected):
    root = _project(tmp_path)
    folder = root / "plans/QZX" / SESSION_REL
    header = "## Required Context\n\n| Priority | File | KiB | ~Tokens | Role |\n|---|---|---|---|---|\n"
    tasks = [(folder / f"QZX-S01-01-{n:02d}-Sonnet-Rows.md", f"{header}| 1 | `src/a.py` | 4.0 | ~1.5K | {role} |\n")
             for n, role in enumerate(roles, start=1)]
    entry = next(e for e in tsd.surface_entries(tasks, [], folder, root) if e["path"] == "src/a.py")
    assert sp.split_row_cells(tsd.surface_row(entry))[1] == expected


def test_a_tying_measured_row_gives_the_surface_its_kib(tmp_path):
    root = _project(tmp_path)
    folder = root / "plans/QZX" / SESSION_REL
    header = "## Required Context\n\n| Priority | File | KiB | ~Tokens | Role |\n|---|---|---|---|---|\n"
    rows = (("4.0", READ_ESTIMATE_CELL), ("5.2", "READ"), ("9.9", READ_ESTIMATE_CELL))
    tasks = [(folder / f"QZX-S01-01-{n:02d}-Sonnet-Rows.md", f"{header}| 1 | `src/a.py` | {kib} | ~1.5K | {role} |\n")
             for n, (kib, role) in enumerate(rows, start=1)]
    entry = next(e for e in tsd.surface_entries(tasks, [], folder, root) if e["path"] == "src/a.py")
    assert sp.split_row_cells(tsd.surface_row(entry))[1:3] == ["READ", "5.2"]


def test_the_session_surface_flags_a_read_path_that_is_not_on_disk(tmp_path):
    root = _project(tmp_path)
    spec = _spec_with_rows(_path_row(5, "src/orchard/new.py"), _path_row(6, "src/orchard/ledger.py"))
    orchestration = sp.render_all(spec, TEMPLATES, project_root=root)[0][f"{SESSION_REL}/QZX-S01-01-Orchestration.md"]
    surface = orchestration.split("\n## Session Surface", 1)[1].split("\n## ", 1)[0]
    roles = {cells[0]: cells[1] for cells in
             (sp.split_row_cells(ln) for ln in surface.split("\n") if ln.startswith("| `"))}
    assert (roles["`src/orchard/new.py`"], roles["`src/orchard/ledger.py`"]) == (READ_ESTIMATE_CELL, "READ")


@pytest.mark.parametrize("output", ["src/orchard/", "src/orchard", "./src/orchard", ".\\src\\orchard\\",
                                    "{project_root}/src/orchard/"])
def test_a_file_below_an_output_folder_takes_its_role_from_its_own_existence(tmp_path, output):
    root = _project(tmp_path)
    present = ("src/orchard/deep/rows.py", "src/orchard2/ledger.py", "docs/src/orchard/ledger.py")
    for rel in present:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("rows = []\n", encoding="utf-8")
    expected = {"src/orchard/ledger.py": "EDIT", "src/orchard/deep/rows.py": "EDIT", "src/orchard/": "EDIT",
                "src/orchard/new.py": CREATE_CELL, "src/orchard/made/deep/new.py": CREATE_CELL,
                "src/orchard2/ledger.py": "READ", "src/orchard2/new.py": READ_ESTIMATE_CELL,
                "docs/src/orchard/ledger.py": "READ", "src/": "READ"}
    # The spec's own row names the first path.
    spec = _spec_with_rows(*(_path_row(i, p) for i, p in enumerate(list(expected)[1:], 3)))
    _t0(spec)["outputs"] = [output]
    roles = _roles(spec, root)
    assert {p: roles[f"`{p}`"] for p in expected} == expected


FULL_OUTPUTS = f"plans/QZX/{SESSION_REL}/Outputs"


@pytest.mark.parametrize("output,path,expected", [
    ("src/made/", "src/made/a.py", "CREATE"),
    ("src/made", "src/made/a.py", "CREATE"),
    ("src/made", "src/made2/a.py", "READ"),
    ("src/orchard/ledger", "src/orchard/ledger.py", "READ"),
    ("src/orchard", "src/orchard/ledger.py (helpers)", "EDIT"),
    ("src/orchard", "src/orchard/new.py (helpers)", "CREATE"),
    ("Outputs/", "Outputs/QZX-parse.md", "CREATE"),
    ("Outputs", f"{FULL_OUTPUTS}/QZX-parse.md", "CREATE"),
    (FULL_OUTPUTS, "Outputs/QZX-parse.md", "CREATE"),
    ("Outputs/rows/", f"{FULL_OUTPUTS}/rows/QZX-parse.md", "CREATE"),
    ("Outputs/rows/", "Outputs/rows2/QZX-parse.md", "READ"),
    (f"plans/QZX/{SESSION_REL}/", "Outputs/QZX-parse.md", "CREATE"),
    (f"plans/QZX/{SESSION_REL}/", f"{FULL_OUTPUTS}/QZX-parse.md", "CREATE"),
    ("plans/ABC/Sprint-01-LedgerCore", "Outputs/QZX-parse.md", "READ"),
    ("src/orchard", "src/orchard/ledger.py:10 (helpers)", "EDIT"),
    ("src/orchard/ledger.py", "src/orchard/ledger.py (helpers)", "EDIT"),
    ("src/orchard/ledger.py", "src/orchard/ledger.py:10-20", "EDIT"),
    ("src/orchard/new.py", "src/orchard/new.py:10 (helpers)", "CREATE"),
    ("docs/orchard-guide.md", "docs/orchard-guide.md (old)", "READ"),  # a file of that name exists
    ("(helpers)", "(helpers)", "CREATE"),
    ("app/(shop)/", "app/page.tsx", "READ"),
    ("app/(shop)/ (new)", "app/page.tsx", "READ"),
    ("app/(shop)/", "app/(shop)/page.tsx", "CREATE"),
    ("app/:10", "app/page.tsx", "READ"),
    ("src/orchard/ledger.py(2)", "src/orchard/ledger.py", "EDIT"),
    ("src/orchard/ledger.py", "src/orchard/ledger.py:10(helpers)", "EDIT"),
    ("src/orchard/new.py(helpers)", "src/orchard/new.py", "CREATE"),
    ("docs/kept.md(old)", "docs/kept.md", "READ"),  # a file of that name exists
])
def test_a_folder_match_starts_at_a_path_component_boundary(tmp_path, output, path, expected):
    sprint, root = make_spec()["sprints"][0], _project(tmp_path)
    for name in ("orchard-guide.md (old)", "kept.md(old)"):
        (root / "docs" / name).write_text("An old rule.\n", encoding="utf-8")
    assert sp.role_for(path, {"outputs": [output]}, sprint, sprint["sessions"][0], root) == expected


@pytest.mark.parametrize("output,path,expected", [
    *((f"{name}{tail}", name, role)
      for name, role in (("src/orchard/ledger.py", "EDIT"), ("src/orchard/new.py", "CREATE"))
      for tail in (" (new)", ":10", ":10 (new)", " (new) (draft)")),
    ("src/orchard/ (new)", "src/orchard/ledger.py", "EDIT"),
    ("src/orchard (new)", "src/orchard/new.py", "CREATE"),
    ("Outputs/QZX-parse.md (new)", "Outputs/QZX-parse.md", "CREATE"),
    ("./Outputs/ (new)", "Outputs/QZX-parse.md", "CREATE"),
    ("src/orchard/ledger.py (new)", "src/orchard/other.py", "READ"),
    ("src/orchard (new)", "src/orchard2/ledger.py", "READ"),
    ("docs/orchard-guide.md (old)", "docs/orchard-guide.md", "READ"),  # the output is the file of that full name
])
def test_a_qualified_output_matches_a_plain_row(tmp_path, output, path, expected):
    sprint, root = make_spec()["sprints"][0], _project(tmp_path)
    (root / "docs/orchard-guide.md (old)").write_text("An old rule.\n", encoding="utf-8")
    env = SimpleNamespace(task={"outputs": [output]}, sprint=sprint, session=sprint["sessions"][0], project_root=root)
    assert sp.row_role(_path_row(1, path), env).split()[0] == expected
    if output.startswith(path) and expected != "READ":
        # The output text itself reads the same first word.
        assert sp.role_for(output, env.task, env.sprint, env.session, root) == expected


def test_a_qualified_own_file_gives_the_self_row_the_plain_role(tmp_path):
    root, spec = _project(tmp_path), make_spec()
    own = f"plans/QZX/{TASK_REL}"
    self_cell = f"`{Path(TASK_REL).name}`"
    for on_disk, expected in ((False, CREATE_CELL), (True, "EDIT")):
        if on_disk:
            (root / own).parent.mkdir(parents=True)
            (root / own).write_text("# Task\n", encoding="utf-8")
        for output in (own, f"{own} (new)"):
            _t0(spec)["outputs"] = [output]
            assert _roles(spec, root)[self_cell] == expected, output


@pytest.mark.parametrize("output", ["Outputs", "./Outputs/", "Outputs\\x.md", ".\\Outputs\\x.md", "`Outputs/x.md`",
                                    "Outputs (new)", "./Outputs/ (new)", "Outputs:10 (new)"])
def test_a_session_outputs_spelling_is_in_no_write_set(output):
    spec, plain = make_spec(), make_spec()
    _t0(spec)["outputs"] = [output, "docs/Outputs/x.md"]
    _t0(plain)["outputs"] = ["docs/Outputs/x.md"]
    paths = sp.write_paths(spec["sprints"][0])
    assert "docs/Outputs/x.md" in paths
    assert paths == sp.write_paths(plain["sprints"][0])
    rel = sp.sprint_plan_path(spec, spec["sprints"][0])
    got, want = (re.findall(r"^\| `.+ \| QZX-S01-\d\d-\d\d \|[^\n]*?(?=\r?$)",sp.render_all(s, TEMPLATES)[0][rel], re.MULTILINE)
                 for s in (spec, plain))
    assert any("docs/Outputs/x.md" in row for row in got)
    assert got == want


@pytest.mark.parametrize("path,expected", [("Outputs(new)", True),("Outputs/(x)", True), ("Outputs:10/ (new)", True)])
def test_a_session_outputs_path_drops_whole_qualifiers_only(path, expected):
    assert sp.is_outputs_path(path) is expected


@pytest.mark.parametrize("width", [2, 8], ids=["two", "shipped"])
def test_every_write_set_row_has_the_header_cell_count(tmp_path, width):
    templates = tmp_path / "t"
    shutil.copytree(TEMPLATES, templates)
    path = templates / "sprint-plan.md"
    lines = path.read_text(encoding="utf-8").split("\n")
    head = next(i for i, ln in enumerate(lines) if ln.startswith("| Path | Task |"))
    for i in range(head, head + 4):
        cells = [c.strip() for c in sp.split_row_cells(lines[i])]
        assert len(cells) == 8
        lines[i] = "| " + " | ".join(cells[:width]) + " |"
    path.write_text("\n".join(lines), encoding="utf-8")
    spec = make_spec()
    _t0(spec)["outputs"] = ["src/a|b.py", "src/orchard/", "src/orchard/parse.py (new)", "Outputs/x.md"]
    text = sp.render_all(spec, templates, project_root=_project(tmp_path))[0][
        sp.sprint_plan_path(spec, spec["sprints"][0])]
    section = text.split("\n## Write-Set", 1)[1].split("\n---\n", 1)[0]
    header, _sep, *rows = [sp.split_row_cells(ln) for ln in section.split("\n") if ln.startswith("|")]
    assert [c.strip() for c in header] == ["Path", "Task", "Role", "Action", "Section", "Growth", "KiB", "~Tokens"][:width]
    assert len(rows) == 5  # three of the first task, one each of the next two
    assert all(len(r) == width and all(c.strip() for c in r) for r in rows), rows
    assert rows[0][0].strip() == "`src/a|b.py`"


@pytest.mark.parametrize("width", [2, 5], ids=["two", "shipped"])
def test_every_master_write_sets_row_has_the_header_cell_count(tmp_path, width):
    templates = tmp_path / "t"
    shutil.copytree(TEMPLATES, templates)
    path = templates / "master-plan.md"
    lines = path.read_text(encoding="utf-8").split("\n")
    head = next(i for i, ln in enumerate(lines) if ln.startswith("| Sprint | Write-set |"))
    for i in range(head, head + 4):
        cells = [c.strip() for c in sp.split_row_cells(lines[i])]
        assert len(cells) == 5
        lines[i] = "| " + " | ".join(cells[:width]) + " |"
    path.write_text("\n".join(lines), encoding="utf-8")
    spec = _two_sprint_spec()
    _t0(spec)["outputs"] = ["src/a|b.py", "src/orchard/parse.py (new)"]
    for session in spec["sprints"][1]["sessions"]:
        for task in session["tasks"]:
            task["outputs"] = ["Outputs/x.md"]
    text = sp.render_all(spec, templates, project_root=_project(tmp_path))[0]["QZX-Master-Plan.md"]
    section = text.split("\n### Write-Sets", 1)[1].split("\n### ", 1)[0]
    header, _sep, *rows = [[c.strip() for c in sp.split_row_cells(ln)] for ln in section.split("\n")
                           if ln.startswith("|")]
    assert header == ["Sprint", "Write-set", "Count", "KiB", "~Tokens"][:width]
    assert len(rows) == 2
    assert all(len(r) == width and all(r) for r in rows), rows
    assert rows[0][1].startswith("`src/a|b.py`, ")
    assert rows[1] == ["Sprint-02", "none", "0", "0.0", "~0.0K"][:width]


def _intersection_table(text):
    """The header cells and the data rows of the Computed Write-Target Intersection table, as cell lists."""
    section = text.split("### Computed Write-Target Intersection", 1)[1]
    table = []
    for line in section.split("\n"):
        if line.startswith("|"):
            table.append(line)
        elif table:
            break
    header, _separator, *rows = [[c.strip() for c in sp.split_row_cells(ln)] for ln in table]
    return header, rows


def test_intersection_row_has_one_cell_per_header_column(tmp_path):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"] = [
        _task(1, "ParseRows", "Sonnet", [], ["src/orchard/parse.py"]),
        _task(2, "IndexRows", "Opus", [], ["src/orchard/index.py"]),
        _task(3, "CheckRows", "Sonnet", [1, 2], ["Outputs/QZX-check.md"])]
    files = sp.render_all(spec, TEMPLATES, project_root=tmp_path)[0]
    orch = {rel.rsplit("/", 1)[-1]: text for rel, text in files.items() if rel.endswith("-Orchestration.md")}
    header, rows = _intersection_table(orch["QZX-S01-01-Orchestration.md"])
    # The derived cells are keyed by these names. A renamed column would turn a computed cell into a FILL marker.
    assert header == ["Layer", "Members", "Member write-targets", "Intersection", "Reads from a layer-mate's Output",
                      "Allocates from", "Verdict"]
    reads, allocates =header.index("Reads from a layer-mate's Output"), header.index("Allocates from")
    assert [r[0] for r in rows] == ["L1", "L2"]
    assert all(len(r) == len(header) for r in rows), rows
    shared_layer, single_layer = rows
    for at, name in ((reads, "Reads from a layer-mate's Output"), (allocates, "Allocates from")):
        assert shared_layer[at] == f"<!-- FILL: {{{name}}} -->"
    assert single_layer[reads] == "n/a"
    assert single_layer[allocates] == "<!-- FILL: {Allocates from} -->"
    direct_header, direct_rows = _intersection_table(orch["QZX-S01-02-Orchestration.md"])
    assert direct_header == header
    assert direct_rows and all(len(r) == len(header) for r in direct_rows), direct_rows
    assert all(r[reads] == r[allocates] == "n/a" for r in direct_rows)
    assert not any("FILL" in cell for r in direct_rows for cell in r)


INDEX = "src/orchard/index.py"
OWN_OUTPUT = "Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/QZX-a.md"


@pytest.mark.parametrize("first,second,shared", [
    ([INDEX], [f"{INDEX} (rows)"], [INDEX]),
    ([f"{INDEX}:1-9", "b.py"], ["c.py", f"./{INDEX}"], [f"{INDEX}:1-9"]),
    (["src\\orchard\\index.py"], [INDEX], ["src\\orchard\\index.py"]),
    (["Outputs/QZX-a.md"], [f"plans/QZX/{OWN_OUTPUT}"], ["Outputs/QZX-a.md"]),
    ([INDEX, "Outputs/QZX-a.md"], ["Outputs/QZX-a.md", INDEX], ["Outputs/QZX-a.md", INDEX]),  # plain: as before
    (["none"], ["none"], []),  # no path is named
    (["`none (reads only)`", "n/a"], ["none (reads only)", "n/a"], []),
    ([INDEX, f"{INDEX} (rows)"], ["src/orchard/parse.py"], []),  # one task, two spellings
    (["Outputs/QZX-a.md"], [f"plans/QZX/{OWN_OUTPUT.replace('-01-ReadPath', '-02-WritePath')}"], []),
    ([f"plans/QZX/{OWN_OUTPUT}"], [f"plans/ABC/{OWN_OUTPUT}"], []),  # two plans
    ([f"plans/QZX/{OWN_OUTPUT}"], [f"plans/QZX/{OWN_OUTPUT} (rows)"], [f"plans/QZX/{OWN_OUTPUT}"]),
    ([OWN_OUTPUT], [f"plans/QZX/{OWN_OUTPUT}"], [OWN_OUTPUT]),
    (["{planwise_root}/new.md"], ["planwise/new.md"], ["{planwise_root}/new.md"]),
    (["planwise/new.md (a)"], ["{project_root}/planwise/../planwise/new.md"], ["planwise/new.md (a)"]),
    ([f"{INDEX}(helpers)"], [f"{INDEX}:10(helpers)", INDEX], [f"{INDEX}(helpers)"]),
    (["app/(shop)"], ["app", "app/(cart)"], []),
])
def test_two_spellings_in_one_layer_are_not_disjoint(tmp_path, first, second, shared):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"] = [_task(1, "ParseRows", "Sonnet", [], first),
                                                  _task(2, "IndexRows", "Opus", [], second)]
    files = sp.render_all(spec, TEMPLATES, project_root=tmp_path)[0]
    text = next(t for rel, t in files.items() if rel.endswith("S01-01-Orchestration.md"))
    header, rows = _intersection_table(text)
    cells = next(r for r in rows if r[1] == "{1, 2}")
    assert cells[2] == " / ".join(", ".join(f"`{o}`" for o in outs) for outs in (first, second))
    assert cells[3] == (", ".join(f"`{s}`" for s in shared) or "∅")
    assert ("NOT" in cells[header.index("Verdict")]) == bool(shared)


def test_an_absolute_spelling_in_one_layer_is_not_disjoint(tmp_path):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"] = [
        _task(1, "ParseRows", "Sonnet", [], [(tmp_path / "planwise/new.md").as_posix()]),
        _task(2, "IndexRows", "Opus", [], ["planwise/new.md"])]
    files = sp.render_all(spec, TEMPLATES, project_root=tmp_path)[0]
    text = next(t for rel, t in files.items() if rel.endswith("S01-01-Orchestration.md"))
    assert "NOT disjoint" in next(ln for ln in text.split("\n") if ln.startswith("| L1 | {1, 2} |"))


def test_the_overhead_note_holds_no_unfilled_figure(rendered):
    orchestrations = {rel: text for rel, text in rendered.items() if rel.endswith("-Orchestration.md")}
    assert orchestrations
    for rel, text in orchestrations.items():
        with_note = [ln for ln in text.split("\n") if "Subagent overhead" in ln]
        assert with_note, rel
        assert "~{R}K" not in text, rel
        assert "measured {YYYY-MM-DD}" not in text, rel


def test_role_expands_the_root_placeholders(tmp_path):
    root = _project(tmp_path)
    (root / "planwise").mkdir()
    (root / "planwise/notes.md").write_text("A note.\n", encoding="utf-8")
    spec = _spec_with_rows()
    sprint = spec["sprints"][0]
    session = sprint["sessions"][0]

    def role(output, path):
        return sp.role_for(path, {"outputs": [output]}, sprint, session, root)

    for braced, plain, expected in (("{planwise_root}/notes.md", "planwise/notes.md", "EDIT"),
                                    ("{project_root}/src/orchard/ledger.py", "src/orchard/ledger.py", "EDIT"),
                                    ("{planwise_root}/new.md", "planwise/new.md", "CREATE"),
                                    ("{plugin_root}/templates/task-file.md",
                                     (TEMPLATES / "task-file.md").as_posix(), "EDIT"),
                                    ("{plugin_root}/templates/absent.md",
                                     (TEMPLATES / "absent.md").as_posix(), "CREATE")):
        got = [role(a, b) for a in (braced, plain) for b in (braced, plain)]
        assert got == [expected] * 4, braced


@pytest.mark.parametrize("role_at", [None, 2, 4], ids=["five", "moved", "shipped"])
def test_the_role_cell_follows_the_template_header(tmp_path, role_at):
    templates = tmp_path / "t"
    shutil.copytree(TEMPLATES, templates)
    path = templates / "task-file.md"
    lines = path.read_text(encoding="utf-8").split("\n")
    head = next(i for i, ln in enumerate(lines) if ln.startswith("| Priority | File | KiB |"))
    for i in range(head, head + 7):
        cells = [c.strip() for c in sp.split_row_cells(lines[i])]
        role = cells.pop(4)
        if role_at is not None:
            cells.insert(role_at, role)
        lines[i] = "| " + " | ".join(cells) + " |"
    path.write_text("\n".join(lines), encoding="utf-8")
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW)
    text = sp.render_all(spec, templates, project_root=_project(tmp_path))[0][TASK_REL]
    table = [ln for ln in text.split("\n## Required Context", 1)[1].split("\n**Context subtotal:**", 1)[0].split("\n")
             if ln.startswith("|")]
    header, _sep, *rows = [[c.strip() for c in sp.split_row_cells(ln)] for ln in table]
    assert len(rows) == 4  # path, span, command, self
    assert {len(r) for r in rows} == {len(header)} == {5 if role_at is None else 6}
    assert [r[header.index("Role")] for r in rows] == ["READ"] * 4 if role_at is not None else "Role" not in header
    assert rows[-1][header.index("Purpose")].startswith("this task file")


def test_write_back_prices_every_row_of_a_rendered_task_and_keeps_role(tmp_path):
    root = _project(tmp_path)
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW, PIPE_COMMAND_ROW)
    _t0(spec)["outputs"] = ["src/orchard/ledger.py"]
    text = sp.render_all(spec, TEMPLATES, project_root=root)[0][TASK_REL]
    after, report = _write_back(root, text.replace("<!-- FILL: {O} -->", "2").replace("<!-- FILL: {W} -->", "1"))
    assert (report["errors"], report["unreadable"]) == ([], [])
    assert [r["reason"] for r in report["left"]] == ["command corpus"] * 2  # each keeps its dry-run figure
    header, rows = _context_rows(after)
    ledger = rows["`src/orchard/ledger.py`"]
    assert ledger[header.index("KiB")].strip() == sp._fmt_kib((root / "src/orchard/ledger.py").stat().st_size)
    assert ledger[header.index("Role")].strip() == "EDIT"
    own = rows[f"`{Path(TASK_REL).name}`"]
    assert own[header.index("KiB")].strip() == sp._fmt_kib(len(after.encode("utf-8")))


# Rows copied from a task file the five-column renderer wrote, with the two subtotal fills answered.
OLD_SHAPE_TASK = """# Task: Sonnet-ParseRows

**Task ID:** QZX-S01-01-01
**Agent:** Sonnet
**Estimated Tokens:** ~21K

## Required Context <!-- REQUIRED -->

| Priority | File | KiB | ~Tokens | Purpose |
|----------|------|----:|--------:|---------|
| 1 | `src/orchard/ledger.py` | 4.0 | ~1.5K | the module |
| 2 | `docs/orchard-guide.md` lines 10-40 | 2.0 | ~0.8K | the ledger rules — span row, see the resolution comment below |
| 4 | `QZX-S01-01-01-Sonnet-ParseRows.md` | 28.5 | ~11.2K | this task file — self row, measured by the write-back after the last edit |

**Context subtotal:** ~13.5K (reads — the sum of the ~Tokens column) + ~2K (output) + ~1K (working) = **~21K total**
"""


def test_a_five_column_task_file_still_prices_every_row(tmp_path):
    root = _project(tmp_path)
    after, report = _write_back(root, OLD_SHAPE_TASK)
    assert (report["errors"], report["left"], report["unreadable"]) == ([], [], [])
    header, rows = _context_rows(after)
    assert header == ["Priority", "File", "KiB", "~Tokens", "Purpose"]  # the write-back adds no column
    span_bytes = sum(map(len, (root / "docs/orchard-guide.md").read_bytes().splitlines(keepends=True)[9:40]))
    sizes = {"`src/orchard/ledger.py`": (root / "src/orchard/ledger.py").stat().st_size,
             "`docs/orchard-guide.md` lines 10-40": span_bytes,
             f"`{Path(TASK_REL).name}`": len(after.encode("utf-8"))}
    assert {name: cells[2].strip() for name, cells in rows.items()} == {n: sp._fmt_kib(s) for n, s in sizes.items()}
    parsed = tss.parse_required_context(after)
    assert [r["file_cell"] for r in parsed] == list(sizes)
    plan, task = root / "plans/QZX", root / "plans/QZX" / TASK_REL
    assert all(tsw.price_row(r["file_cell"], task, plan, root, "sonnet")["priced"] for r in parsed)


# ---- check-headings

def test_check_headings_fresh_render_has_no_stray(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    results = sp.check_headings([out], TEMPLATES)
    assert len([r for r in results if r["kind"]]) == 10
    assert [r for r in results if r["stray"]] == []
    assert sp.main(["check-headings", str(out)]) == 0


def test_check_headings_flags_a_hand_added_h2(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / "QZX-Master-Plan.md"
    target.write_bytes(target.read_bytes().replace(b"## Dependencies", b"## Ledger Notes\n\nx\n\n## Dependencies"))
    results = sp.check_headings([target], TEMPLATES)
    assert results[0]["stray"] == ["## Ledger Notes"]
    assert sp.main(["check-headings", str(out)]) == 1


def test_check_headings_plan_specific_h3_accepted_and_later_h2_stray(tmp_path):
    spec = make_spec()
    spec["optional_sections"] = ["Plan-Specific Sections"]
    files, _rec = sp.render_all(spec, TEMPLATES)
    text = files["QZX-Master-Plan.md"]
    assert "\n## Plan-Specific Sections" in text
    ok = text + "\n### Ledger Notes\n\nkept\n"
    assert sp.check_text(ok, *sp.template_heading_sets(TEMPLATES)["master"])[1] == []
    bad = ok + "\n## References\n"
    assert sp.check_text(bad, *sp.template_heading_sets(TEMPLATES)["master"])[1] == ["## References"]


def _scaffolding_master_text():
    """A Master Plan body filled from the scaffolding template's own fenced body."""
    return sp.read_lf(TEMPLATES / "scaffolding-master-plan.md").split("```markdown\n", 1)[1].split("\n```\n", 1)[0] + "\n"


def test_check_headings_grades_a_scaffolding_master_against_its_own_template(tmp_path, capsys):
    target = tmp_path / "QZX-Master-Plan.md"
    target.write_text(_scaffolding_master_text(), encoding="utf-8", newline="\n")
    results = sp.check_headings([target], TEMPLATES)
    assert (results[0]["kind"], results[0]["stray"]) == ("scaffolding-master", [])
    assert results[0]["h2"] == 16
    assert sp.main(["check-headings", str(target)]) == 0
    out = capsys.readouterr().out
    assert "kind=scaffolding-master" in out and "stray=0" in out and "stray_h2=0 files=1" in out


SHARED_MASTER_SECTIONS = ("## Execution Ordering", "## Decisions (Locked)")


def _master_sections_that_differ(master, scaffolding):
    """The shared headings that either template lacks, or whose two sections differ."""
    def sections(template):
        _pre, secs = sp.split_sections(sp.extract_body(template))
        return {sp.norm_heading(sec[0]): sec for sec in secs}

    a, b = sections(master), sections(scaffolding)
    return [h for h in SHARED_MASTER_SECTIONS if h not in a or h not in b or a[h] != b[h]]


def test_the_two_master_templates_hold_the_same_ordering_and_decisions_sections():
    assert _master_sections_that_differ(
        TEMPLATES / "master-plan.md", TEMPLATES / "scaffolding-master-plan.md") == []


@pytest.mark.parametrize("heading, old, new", [
    ("## Execution Ordering", b"**Declared ordering:**", b"**Declared Ordering:**"),
    ("## Decisions (Locked)", b"| D1 |", b"| D2 |"),
])
def test_the_master_section_parity_check_names_a_changed_section(tmp_path, heading, old, new):
    data = (TEMPLATES / "scaffolding-master-plan.md").read_bytes()
    assert data.count(old) == 1
    changed = tmp_path / "scaffolding-master-plan.md"
    changed.write_bytes(data.replace(old, new))
    assert _master_sections_that_differ(TEMPLATES / "master-plan.md", changed) == [heading]


def test_check_headings_keeps_grading_a_standard_master_as_master(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / "QZX-Master-Plan.md"
    target.write_bytes(target.read_bytes().replace(
        b"## Dependencies", b"## Sprint-to-Part Mapping\n\nx\n\n## Dependencies"))
    results = sp.check_headings([target], TEMPLATES)
    assert (results[0]["kind"], results[0]["stray"]) == ("master", ["## Sprint-to-Part Mapping"])


def test_check_headings_flags_an_h2_after_the_scaffolding_catch_all(tmp_path):
    target = tmp_path / "QZX-Master-Plan.md"
    target.write_text(_scaffolding_master_text() + "\n## Unknown Notes\n\nx\n", encoding="utf-8", newline="\n")
    results = sp.check_headings([target], TEMPLATES)
    assert (results[0]["kind"], results[0]["stray"]) == ("scaffolding-master", ["## Unknown Notes"])


def test_check_headings_ignores_h2_inside_a_fence():
    patterns, catch = sp.template_heading_sets(TEMPLATES)["task"]
    text = "## Objective\n\n```markdown\n## Not A Section\n```\n\n## Notes for Agent\n"
    assert sp.check_text(text, patterns, catch) == (2, [])


# ---- check-scope-line

SCOPE_CLAUSE = "Execute ONLY"
ORCH_DELEGATED = "Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-Orchestration.md"
ORCH_DIRECT = "Sprint-01-LedgerCore/Session-02-WritePath/QZX-S01-02-Orchestration.md"


def test_check_scope_line_fresh_render_passes_and_skips_direct(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    results = sp.check_scope_lines([out])
    assert [(Path(r["path"]).name, r["count"]) for r in results] == [("QZX-S01-01-Orchestration.md", 1)]
    assert sp.main(["check-scope-line", str(out)]) == 0


def test_check_scope_line_flags_a_removed_clause(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / ORCH_DELEGATED
    target.write_bytes(target.read_bytes().replace(SCOPE_CLAUSE.encode(), b"Run"))
    assert sp.check_scope_lines([target])[0]["count"] == 0
    assert sp.main(["check-scope-line", str(out)]) == 1


def test_check_scope_line_flags_a_duplicated_clause(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / ORCH_DELEGATED
    target.write_bytes(target.read_bytes() + b"\n" + SCOPE_CLAUSE.encode() + b" QZX-S01-01-01.\n")
    assert sp.check_scope_lines([target])[0]["count"] == 2
    assert sp.main(["check-scope-line", str(out)]) == 1


def test_check_scope_line_skips_a_direct_orchestration_and_reports_a_missing_path(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    direct = out / ORCH_DIRECT
    direct.write_bytes(direct.read_bytes().replace(SCOPE_CLAUSE.encode(), b"Run"))
    assert sp.check_scope_lines([direct]) == []
    assert sp.main(["check-scope-line", str(direct)]) == 0
    assert sp.main(["check-scope-line", str(tmp_path / "no-such-folder")]) == 2


# ---- orchestration Required Context by mode

REFERENCE_DOCS = ("session-planning-protocol.md", "session-context-budget.md", "session-plan-requirements.md")


def _required_context_files(text):
    section = text.split("## Required Context Files", 1)[1].split("\n---", 1)[0]
    return re.findall(r"^\| \d \| `([^`]+)` \|", section, flags=re.MULTILINE)


def test_delegated_orchestration_lints_clean_and_lists_plan_files_only(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    assert lps.main([str(out / ORCH_DELEGATED)]) == 0
    text = (out / ORCH_DELEGATED).read_text(encoding="utf-8")
    assert _required_context_files(text) == ["QZX-Master-Plan.md", "QZX-S01-01-Recovery.md"]
    assert not any(name in text.split("## Execution Strategy", 1)[0] for name in REFERENCE_DOCS)


def test_direct_orchestration_keeps_the_reference_doc_rows_and_lints_clean(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    assert lps.main([str(out / ORCH_DIRECT)]) == 0
    text = (out / ORCH_DIRECT).read_text(encoding="utf-8")
    assert _required_context_files(text) == [*REFERENCE_DOCS, "QZX-Master-Plan.md", "QZX-S01-02-Recovery.md"]


def test_delegated_known_bad_unfiltered_table_fails_the_linter(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    target = out / ORCH_DELEGATED
    direct = (out / ORCH_DIRECT).read_text(encoding="utf-8")
    table = direct.split("## Required Context Files", 1)[1].split("\n---", 1)[0]
    text = target.read_text(encoding="utf-8")
    old = text.split("## Required Context Files", 1)[1].split("\n---", 1)[0]
    target.write_text(text.replace(old, table), encoding="utf-8", newline="\n")
    assert lps.main([str(target)]) == 1


# ---- the main-session marker

MARKER = "main session, because step 1 starts agents"


def test_a_spec_with_no_runs_in_renders_no_runs_in_line(rendered):
    tasks = [text for rel, text in rendered.items() if sp.file_kind(rel) == "task"]
    assert len(tasks) == 4
    assert not any("Runs In" in text for text in tasks)


def test_a_runs_in_value_renders_and_the_strategy_lint_honours_it(tmp_path):
    spec = make_spec()
    tasks = spec["sprints"][0]["sessions"][1]["tasks"]
    for task in tasks:
        task["agent"] = "Opus"
    tasks[1]["runs_in"] = MARKER
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    out = _write(tmp_path, files)
    session = (out / ORCH_DIRECT).parent
    marked = next(session.glob("*-Opus-VerifyRows.md"))
    text = marked.read_text(encoding="utf-8")
    assert text.count(f"\n**Runs In:** {MARKER}\n") == 1
    # The author writes the cited step after the build.
    text, count = re.subn(r"(?m)^1\. [^\r\n]*","1. Dispatch one agent per row.", text.split("## Execution Steps", 1)[1], count=1)
    assert count == 1
    head = marked.read_text(encoding="utf-8").split("## Execution Steps", 1)[0]
    marked.write_text(f"{head}## Execution Steps{text}", encoding="utf-8", newline="\n")
    findings, _count, honoured = lps.lint(out / ORCH_DIRECT)
    assert findings == []
    assert [line.split(": ", 1)[1] for line in honoured] == ["main-session task 2 (starts agents, step 1)"]
    # Control: without the marker the same two Opus tasks require DELEGATED.
    marked.write_text(marked.read_text(encoding="utf-8").replace(f"**Runs In:** {MARKER}\n", ""),
                      encoding="utf-8", newline="\n")
    findings, _count, honoured = lps.lint(out / ORCH_DIRECT)
    assert honoured == []
    assert len(findings) == 1
    assert "require DELEGATED" in findings[0]


@pytest.mark.parametrize("value", [
    "main session",
    "main session, because step 1 feels right",
    "Main session, because step 1 asks the user",
    "",
    7,
    ["main session, because step 1 asks the user"],
])
def test_a_malformed_runs_in_fails_lint(value):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "'runs_in' must read \"main session, because step {n} {cause}\"" in errors[0]
    assert json.dumps(value) in errors[0]


def test_a_null_runs_in_is_the_same_as_an_absent_one():
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["runs_in"] = None
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    assert not any("Runs In" in text for rel, text in files.items() if sp.file_kind(rel) == "task")


# ---- the blind line

def test_a_spec_with_no_blind_to_renders_no_blind_to_line(rendered):
    tasks = [text for rel, text in rendered.items() if sp.file_kind(rel) == "task"]
    assert len(tasks) == 4
    assert not any("**Blind To:**" in text for text in tasks)


def test_a_blind_to_value_renders_its_line():
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][1]["blind_to"] = "01, census:answer_key"
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    lines = [line for rel, text in files.items() if sp.file_kind(rel) == "task"
             for line in text.splitlines() if line.startswith("**Blind To:**")]
    assert lines == ["**Blind To:** 01, census:answer_key"]


@pytest.mark.parametrize("value", ["", "  ", 1, ["01"], "01\n02", "\n01", "01\n"])
def test_a_malformed_blind_to_fails_lint(value):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["blind_to"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "'blind_to' must be a one-line string" in errors[0]
    assert json.dumps(value) in errors[0]


@pytest.mark.parametrize("value", ["", 40, ["1M (cost)"], "~40K\n(1M)"])
def test_a_malformed_token_budget_fails_lint(value):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["token_budget"] = value
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1
    assert "'token_budget' must be a one-line string" in errors[0]


def test_a_token_budget_string_renders_its_line():
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["token_budget"] = "~40K (exception: none)"
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    lines = [line for rel, text in files.items() if sp.file_kind(rel) == "task"
             for line in text.splitlines() if line.startswith("**Token Budget:**")]
    assert lines == ["**Token Budget:** ~40K (exception: none)"]


# ---- the template's own fences

def _commonmark_outside_fences(lines):
    """The lines a CommonMark reader takes as outside every fence. A fence closes on a bare marker of its
    own character, at least as long as the opener."""
    fence = None
    for line in lines:
        marker = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence) \
                    and not marker.group(2).strip():
                fence = None
        elif marker and not (marker.group(1)[0] == "`" and "`" in marker.group(2)):
            fence = marker.group(1)
        else:
            yield line


@pytest.mark.parametrize("template", ["task-file.md", "orchestration.md", "sprint-plan.md", "recovery.md"])
def test_every_body_heading_stands_outside_a_commonmark_fence(template):
    """A nested sample must not close the fence around it: a later bare fence would then swallow headings."""
    body = sr.extract_body(TEMPLATES / template).splitlines()
    stacked = markdown_parser.fenced_lines(body)
    wanted = [line for i, line in enumerate(body) if i not in stacked and line.startswith("## ")]
    seen = set(_commonmark_outside_fences(body))
    assert wanted and [line for line in wanted if line not in seen] == []


# ---- file set

def test_rendered_paths_equal_the_spec_derived_set(tmp_path, rendered):
    out = _write(tmp_path, rendered)
    expected = sorted(sp.plan_paths(make_spec()))
    assert _walk(out) == expected
    assert len(expected) == 12  # master + sprint + 2 sessions x (orchestration, recovery, 2 tasks, .gitkeep)
    task = next(out.rglob("QZX-S01-01-01-Sonnet-ParseRows.md"))
    task.rename(task.with_name("QZX-S01-01-01-Sonnet-ParseRowz.md"))
    assert _walk(out) != expected


# ---- line endings, post-fence sections, OPTIONAL sections

def test_crlf_template_input_gives_lf_output(tmp_path):
    lf_dir, crlf_dir = tmp_path / "lf", tmp_path / "crlf"
    lf_dir.mkdir()
    crlf_dir.mkdir()
    for name in sp.TEMPLATE_FILES.values():
        text = (TEMPLATES / name).read_bytes().replace(b"\r\n", b"\n")
        (lf_dir / name).write_bytes(text)
        (crlf_dir / name).write_bytes(text.replace(b"\n", b"\r\n"))
    lf_files, _ = sp.render_all(make_spec(), lf_dir)
    crlf_files, _ = sp.render_all(make_spec(), crlf_dir)
    assert crlf_files == lf_files
    assert all("\r" not in t for t in crlf_files.values())


def test_recovery_post_fence_sections_are_not_rendered(rendered):
    recovery = next(t for rel, t in rendered.items() if rel.endswith("-Recovery.md"))
    post_fence = [ln for ln in sp.read_lf(TEMPLATES / "recovery.md").split("\n")[
        max(i for i, ln in enumerate(sp.read_lf(TEMPLATES / "recovery.md").split("\n")) if ln.startswith("```")):]
        if ln.startswith("## ")]
    assert post_fence, "the recovery template carries no H2 after its closing fence"
    for heading in post_fence:
        assert heading not in recovery


def test_optional_section_omitted_unless_opted_in():
    spec = make_spec()
    plain, _ = sp.render_all(spec, TEMPLATES)
    assert "## Out of Scope" not in plain["QZX-Master-Plan.md"]
    opted = copy.deepcopy(spec)
    opted["optional_sections"] = ["Out of Scope"]
    files, _ = sp.render_all(opted, TEMPLATES)
    assert "## Out of Scope" in files["QZX-Master-Plan.md"]
    assert sp.unmasked_braces(files["QZX-Master-Plan.md"]) == []


META_H3S = ["Source Material", "Expected Consolidated Context Parts", "Hypotheses", "User-Action Gates"]
GATED_SESSION = "Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-"
OTHER_SESSION = "Sprint-01-LedgerCore/Session-02-WritePath/QZX-S01-02-"


def test_meta_plan_sections_render_only_when_opted_in():
    plain, _ = sp.render_all(make_spec(), TEMPLATES)
    assert "## Discovery Inputs" not in plain["QZX-Master-Plan.md"]
    # The heading line, not the phrase: the Recovery Change Log note names the section in prose.
    assert "\n## User-Action Gate" not in plain[GATED_SESSION + "Orchestration.md"]
    assert "\n## User-Action Gate" not in plain[GATED_SESSION + "Recovery.md"]

    opted = make_spec()
    opted["optional_sections"] = ["Discovery Inputs"]
    opted["sprints"][0]["sessions"][0]["optional_sections"] = ["User-Action Gate"]
    files, _ = sp.render_all(opted, TEMPLATES)

    master = files["QZX-Master-Plan.md"]
    assert master.count("\n## Discovery Inputs") == 1
    for heading in META_H3S:
        assert master.count(f"\n### {heading} <!-- REQUIRED when: spec version is 2 -->\n") == 1, heading
    assert sp.check_text(master, *sp.template_heading_sets(TEMPLATES)["master"])[1] == []

    # The Parts table names each Part's kind, and the gates table is preceded by the two gates of a Discovery plan.
    parts_header = "| Part | Topic | Kind | Scope | Target Bytes | Target Tokens |"
    assert master.count(parts_header) == 1
    assert master.count("<!-- FILL: {sprint or reference} -->") == 1
    data_row = master.split(parts_header)[1].split("\n")[2]
    assert data_row.count("<!-- FILL: {N} -->") == 3
    assert data_row.count("<!-- FILL: {topic} -->") == 1
    gates = master.split("\n### User-Action Gates <!-- REQUIRED when: spec version is 2 -->\n")[1].split("\n## ")[0]
    assert "approaches gate" in gates
    assert "ratification gate" in gates
    assert parts_header not in plain["QZX-Master-Plan.md"]
    assert "approaches gate" not in plain["QZX-Master-Plan.md"]
    assert "ratification gate" not in plain["QZX-Master-Plan.md"]

    for kind in ("Orchestration", "Recovery"):
        gated = files[GATED_SESSION + kind + ".md"]
        assert gated.count("\n## User-Action Gate") == 1, kind
        assert "\n## User-Action Gate" not in files[OTHER_SESSION + kind + ".md"], kind
        assert sp.check_text(gated, *sp.template_heading_sets(TEMPLATES)[kind.lower()])[1] == [], kind

    # The gate's no-answer branch and answers table. An unanswered or all-deferred gate never reads RATIFIED.
    gated_orch = files[GATED_SESSION + "Orchestration.md"]
    gated_rec = files[GATED_SESSION + "Recovery.md"]
    other_orch = files[OTHER_SESSION + "Orchestration.md"]
    other_rec = files[OTHER_SESSION + "Recovery.md"]
    answers_header = "| Gate | Question | Answer | Answered By | Date | Rationale |"
    # The render drops the template's guidance comment, so the Orchestration pins the column and its FILL.
    assert "| No Answer |" in gated_orch
    assert "the gate stays `OPEN` and the blocked task, or the session end, does not proceed" in gated_orch
    assert answers_header in gated_rec
    assert "never reads `RATIFIED`" in gated_rec
    assert "| No Answer |" not in other_orch
    assert answers_header not in other_rec

    # An open `session end` gate holds the closeout, the commit and the push. The template says so in the
    # gate row and the checklist, and the run handler reads the row by that name.
    assert "task-id, or `session end` to hold the closeout, the commit and the push" in gated_orch
    for orch in (gated_orch, other_orch):
        assert "An open `session end` gate holds this item" in orch
        assert "reads `RATIFIED` in Recovery" in orch
    run_handler = (TEMPLATES.parent / "handlers" / "run.md").read_text(encoding="utf-8")
    assert "find each row whose Blocks Task names `session end`" in run_handler


def test_schema_pin_fence_parity_is_bounded(rendered):
    depth = ()
    for line in ("```", "**Schema Pin**", "```sql", "DDL", "```", "Live as of", "```"):
        depth = sp.fence_step(line, depth)
    assert depth == ()
    task = rendered["Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-01-Sonnet-ParseRows.md"]
    assert "Live as of: {YYYY-MM-DD}" in task
    assert "> [!constraint] No `~?` Placeholders in Token Estimates" in task


# ---- refusal

def test_render_refuses_a_non_empty_out(tmp_path):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(make_spec()), encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.md").write_text("x", encoding="utf-8")
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(out)]) == 2
    assert _walk(out) == ["keep.md"]
    fresh = tmp_path / "fresh"
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(fresh)]) == 0
    assert _walk(fresh) == sorted(sp.plan_paths(make_spec()))
    shutil.rmtree(fresh)


# A spec that json.loads cannot turn into a value: an integer past the 4,300-digit conversion limit
# (ValueError), nesting deeper than the recursion limit (RecursionError), and plain malformed text.
UNPARSEABLE_SPECS = {"huge-int": "1" * 5000, "deep-nesting": "[" * 100000, "bad": "{bad"}


@pytest.mark.parametrize("payload", UNPARSEABLE_SPECS.values(), ids=UNPARSEABLE_SPECS.keys())
def test_render_and_lint_spec_refuse_an_unparseable_spec(tmp_path, capsys, payload):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(payload, encoding="utf-8")
    out = tmp_path / "out"
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(out)]) == 2
    assert "REFUSED: cannot read spec" in capsys.readouterr().out
    assert not out.exists()
    assert sp.main(["lint-spec", "--spec", str(spec_path)]) == 2
    assert "ERROR: cannot read spec" in capsys.readouterr().out


# ---- review fixes: one known-good and one known-bad case per correctness finding

def _bare_env():
    return SimpleNamespace(tmpl="t", rec=sp.Rec(), vals={}, spec={}, item={})


def test_comments_stripped_on_plain_lines_only():
    body = ("## Notes\n\nplain <!-- gone one -->\n<!-- gone two -->\n> <!-- callout kept -->\n"
            "```text\n<!-- fence kept -->\n```\n")
    text = sp.render_doc(body, _bare_env(), [])
    assert "gone" not in text
    assert "> <!-- callout kept -->" in text
    assert "<!-- fence kept -->" in text


def test_task_file_keeps_the_callout_exemplar_comment(rendered):
    task = rendered[TASK_REL]
    assert "> <!-- netted to ~34K by the targeted-read discipline" in task
    assert "Below the table, each of these rows" not in task  # a plain-line comment is still stripped


def _two_sprint_spec():
    spec = make_spec()
    second = copy.deepcopy(spec["sprints"][0])
    second.update(number=2, name="LedgerExtras")
    spec["sprints"].append(second)
    return spec


def _t0(spec):
    return spec["sprints"][0]["sessions"][0]["tasks"][0]


TYPE_CASES = {
    "outputs_empty": (lambda s: _t0(s).update(outputs=[]), "'outputs' must be a non-empty list"),
    "outputs_string": (lambda s: _t0(s).update(outputs="src/a.py"), "'outputs' must be a non-empty list"),
    "kib_string": (lambda s: _t0(s)["required_context"][0].update(kib="4"), "'kib' must be a number"),
    "tokens_k_string": (lambda s: _t0(s)["required_context"][0].update(tokens_k="1.5"),
                        "'tokens_k' must be a number"),
    "sprint_number_string": (lambda s: s["sprints"][0].update(number="1"), "'number' must be an integer"),
    "task_number_bool": (lambda s: _t0(s).update(number=True), "'number' must be an integer"),
    "depends_on_bool": (lambda s: s["sprints"][0]["sessions"][0]["tasks"][1].update(depends_on=[True]),
                        "'depends_on' must be a list of task numbers"),
    "pair_unhashable": (lambda s: s.update(parallel_pairs=[[[1], 1]]), "is not a pair of two different"),
    "pair_self": (lambda s: s.update(parallel_pairs=[[1, 1]]), "is not a pair of two different"),
}


def test_typed_fields_known_good_pair_and_types_lint_clean():
    spec = _two_sprint_spec()
    spec["parallel_pairs"] = [[1, 2]]
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    assert "| Sprint-01 ∥ Sprint-02 |" in files["QZX-Master-Plan.md"]


@pytest.mark.parametrize("case", sorted(TYPE_CASES))
def test_typed_field_errors_are_lint_lines_and_render_refuses(tmp_path, capsys, case):
    mutate, expected = TYPE_CASES[case]
    spec = make_spec()
    mutate(spec)
    errors = sp.lint_spec(spec, TEMPLATES)
    assert any(expected in e for e in errors), errors
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(tmp_path / "out")]) == 2
    assert not (tmp_path / "out").exists()
    assert any(ln.startswith("LINT: ") and expected in ln for ln in capsys.readouterr().out.splitlines())


DUPLICATE_CASES = {
    "sprint": (lambda s: s["sprints"][1].update(number=1), "duplicate sprint number 1"),
    "session": (lambda s: s["sprints"][0]["sessions"][1].update(number=1), "duplicate session number 1"),
    "task": (lambda s: s["sprints"][0]["sessions"][0]["tasks"][1].update(number=1), "duplicate task number 1"),
}


@pytest.mark.parametrize("case", sorted(DUPLICATE_CASES))
def test_duplicate_numbers_fail_lint(case):
    mutate, expected = DUPLICATE_CASES[case]
    spec = _two_sprint_spec()
    assert sp.lint_spec(spec, TEMPLATES) == []
    mutate(spec)
    assert any(expected in e for e in sp.lint_spec(spec, TEMPLATES))


def test_render_all_refuses_to_overwrite_a_path_it_produced():
    spec = make_spec()
    assert len(sp.render_all(spec, TEMPLATES)[0]) == 12
    spec["sprints"][0]["sessions"][1].update(number=1, name="ReadPath")
    with pytest.raises(AssertionError, match="already produced"):
        sp.render_all(spec, TEMPLATES)


@pytest.mark.parametrize("path", ["Makefile", "Dockerfile", "src/orchard/", "src/output_writer.py",
                                  "docs/output-format.md"])
def test_one_word_paths_are_not_prose(path):
    spec = make_spec()
    _t0(spec)["required_context"][0]["path"] = path
    assert sp.lint_spec(spec, TEMPLATES) == []


@pytest.mark.parametrize("path", ["the ledger parser and its helpers", "Grep 'ledger' over src/orchard"])
def test_multi_word_prose_paths_still_fail_lint(path):
    spec = make_spec()
    _t0(spec)["required_context"][0]["path"] = path
    errors = sp.lint_spec(spec, TEMPLATES)
    assert len(errors) == 1 and "prose, not a path" in errors[0]


def test_template_h2_inside_a_closed_fence_does_not_desync():
    patterns, catch = sp.template_heading_sets(TEMPLATES)["task"]
    pasted = "## Objective\n\n```markdown\n## Objective\n```\n\n## Ledger Notes\n"
    assert sp.check_text(pasted, patterns, catch) == (2, ["## Ledger Notes"])


def test_template_h2_inside_a_stuck_fence_still_resyncs():
    patterns, catch = sp.template_heading_sets(TEMPLATES)["task"]
    stuck = "## Objective\n\n```\nnever closed\n\n## Notes for Agent\n"
    assert sp.check_text(stuck, patterns, catch) == (2, [])


def _open_runs(lines):
    """The count of fence levels still open after `lines`, from an empty stack."""
    depth = ()
    for line in lines:
        depth = sp.fence_step(line, depth)
    return len(depth)


def test_fence_step_run_length():
    four, three = "`" * 4, "`" * 3
    assert _open_runs([four, "text", four]) == 0
    assert _open_runs([four + "markdown", three]) == 1
    assert _open_runs([four + "markdown", three, "x", three]) == 1
    assert _open_runs([four + "markdown", three, "x", three, four]) == 0
    assert _open_runs([four + "markdown", three + "bash", "x", three]) == 1
    assert _open_runs([four + "markdown", three + "bash", "x", three, four]) == 0
    assert _open_runs([three, "s", three + "sql", "d", three, "l"]) == 1
    assert _open_runs([three, "s", three + "sql", "d", three, "l", three]) == 0


def test_check_text_four_backtick_block_hides_inner_h2():
    patterns, catch = sp.template_heading_sets(TEMPLATES)["task"]
    inner = "## Objective\n\n" + "`" * 4 + "markdown\n" + "`" * 3 + "\n## Objective\n" + "`" * 3 + "\n" + "`" * 4 + "\n\n## Notes for Agent\n"
    assert sp.check_text(inner, patterns, catch) == (2, [])


def test_fence_stack_callers_treat_an_inner_three_backtick_run_as_content():
    import plan_build as pb
    import scaffold_deviations as sd

    four, three = "`" * 4, "`" * 3
    patterns, _ = sp.template_heading_sets(TEMPLATES)["task"]
    wrapped = [four + "markdown", three, "{}", three, four]
    levels = pb.heading_levels(["## Objective"] + [wrapped[0], wrapped[1], "### Inner", wrapped[3], wrapped[4], "### Real"], patterns)
    assert levels == {0: 2, 6: 3}
    lines = ["a", "---", "b", wrapped[0], wrapped[1], "---", wrapped[3], wrapped[4], "c"]
    assert pb.footer_separator(lines, 0, len(lines)) == 1
    text = "\n".join(["<!-- doc: D1 -->", "<!-- section: ## Objective -->", wrapped[0], wrapped[1],
                      "<!-- fill: x -->", wrapped[3], wrapped[4]])
    docs, errors = pb.parse_bodies(text)
    assert errors == [] and docs["D1"]["fills"] == {}
    heads, plain = sd.outside_fence("\n".join(["## Objective", wrapped[0], wrapped[1], "## Notes for Agent",
                                               wrapped[3], wrapped[4], "plain line"]), patterns)
    assert list(heads) == ["## Objective"] and plain == ["plain line"]


OUTPUT_LINE = "**Output:** `{path where deliverable should be saved, e.g., Outputs/{Abbrev}-{description}.md}`"


def test_handler_rewrites_a_wrapped_field_line_whole(tmp_path, rendered):
    expected = "**Output:** `src/orchard/parse.py`, and `Outputs/QZX-parse.md`"
    assert expected in rendered[TASK_REL].split("\n")
    for name in sp.TEMPLATE_FILES.values():
        text = sp.read_lf(TEMPLATES / name)
        if name == "task-file.md":
            assert OUTPUT_LINE in text
            text = text.replace(OUTPUT_LINE, OUTPUT_LINE.replace("saved, e.g.", "saved,\ne.g."))
        (tmp_path / name).write_bytes(text.encode("utf-8"))
    task = sp.render_all(make_spec(), tmp_path)[0][TASK_REL]
    assert expected in task.split("\n")
    assert "e.g., Outputs/" not in task


def test_render_reports_a_residual_failure_in_one_line(tmp_path, capsys, monkeypatch):
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(make_spec()), encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise ValueError("first\nsecond")

    monkeypatch.setattr(sp, "render_all", boom)
    assert sp.main(["render", "--spec", str(spec_path), "--out", str(tmp_path / "out")]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out == [VERSION_1_NOTE,
                   ("REFUSED: the render failed on a lint-clean spec (ValueError: first second). "
                    "Fix: correct the spec; lint-spec did not catch this case.")]


def _scaffold_render_names():
    """Every public module-level name scaffold_render.py defines: its functions, classes and assignments."""
    import ast

    import scaffold_render

    tree = ast.parse(Path(scaffold_render.__file__).read_text(encoding="utf-8"))
    names = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.Assign):
            names.extend(t.id for t in node.targets if isinstance(t, ast.Name))
    if not names:
        raise RuntimeError("scaffold_render.py defines no module-level name; the re-export test would see nothing")
    return sorted(n for n in names if not n.startswith("_"))


@pytest.mark.parametrize("name", _scaffold_render_names())
def test_split_keeps_every_render_name_on_scaffold_plan(name):
    """The render engine moved to scaffold_render.py; every name it defines still resolves on scaffold_plan."""
    import scaffold_render

    assert hasattr(sp, name), f"scaffold_plan no longer re-exports {name} from scaffold_render"
    assert getattr(sp, name) is getattr(scaffold_render, name)
