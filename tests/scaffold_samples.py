"""The samples that the tests of the build spec share: the two correct specs, the project of the second one, and the helpers that change one value of it."""

import copy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_questions as pq
import scaffold_plan as sp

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


def _completed(spec, root=None, **more):
    """The errors of `derive` and then of the lint, the order in which the build calls them. The spec holds the computed values after it."""
    return pf.derive(spec, root) + sp.lint_spec(spec, TEMPLATES, root, **more)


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


def _paths_of(value, path=()):
    for key, below in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield (*path, key)
        yield from _paths_of(below, (*path, key))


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

DEFERRAL = {"id": "F1", "kind": "deferral", "statement": "The export of the ledger waits.", "reason": "No reader yet",
            "reason_from": "own judgment", "owed_to": "CiderPress", "owed_when": "exists src/orchard/reader.py"}


def _item_errors(item, spec=None):
    """The errors of the sample with one more plan item."""
    spec = spec or make_spec_2()
    spec["items"].append(item)
    return sp.lint_spec(spec, TEMPLATES)


def _without(item, *keys):
    return {k: v for k, v in item.items() if k not in keys}


POSTPONED = dict(DEFERRAL, finding="N7", shown_by="row_size", remedy_changes=["src/orchard/export.py"])

GATE = {"id": "G1", "before": "QZX-S01-01-02", "hands": "The notes in docs/parse-notes.md",
        "outcomes": [{"value": "approve", "allows": "yes", "then": "QZX-S01-01-02 starts"},
                     {"value": "refuse", "allows": "no", "then": "stop, and close the session"}]}
QUESTION = {"id": "Q3", "kind": "question", "statement": "Which key orders the rows?", "decider": "user",
            "default": "The file order", "tasks": ["QZX-S01-01-02"], "settled_by": "G1"}


def _with_gate(**changes):
    spec = make_spec_2()
    spec["sprints"][0]["sessions"][0]["gates"] = [copy.deepcopy({**GATE, **changes})]
    return spec


def _decision(source):
    return {"id": "D4", "kind": "decision", "statement": "The rows stay in one file.", "reason": "The owner asked for it",
            "reason_from": source, "tasks": ["QZX-S01-01-01"]}


VERDICT = {"name": "Result", "words": "grades", "evidence": ["Row"], "recompute": "Count the failed rows"}


def _outcomes(*values):
    return [{"value": value, "then": "stop"} for value in values]


BAD_WORDS = ("FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")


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


KEPT = {"what": "docs/index-notes.md", "choice": "paged read", "why": "One table, and no split is planned"}

OWNER = {"name": "Owner", "kind": "column", "from": "step 1"}


def _with_part(part, rows=("Owner: >= 1",), **more):
    def change(task):
        task["outputs"][0]["holds"].append(part)
        if rows:
            task["outputs"][0]["rows"] = list(rows)
        task["steps"][0].update(more)
    return change


CHECK_AT = ".criteria[1].checks[0]"


def _check_errors(command, expect=("= 1",), **keys):
    def change(task):
        task["criteria"][1]["checks"][0].update(command=command, expect=list(expect), proves=["docs/parse-notes.md"], **keys)
    return _task_errors(0, change)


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


def _unrun():
    """The sample whose first task says why nothing runs its module, so that a case may give C1 any command."""
    spec = make_spec_2()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["criteria"][0]["static_because"] = "No interpreter stands here"
    return spec


# A second check, which says that the notes are there.
PRESENT = {"command": "python tools/key.py docs/index-notes.md", "expect": ["exit 0"], "fails_on": "today"}
SOURCED = {"kind": "behavior", "statement": "The loader has two callers.",
           "source": {"path": "src/orchard/load.py", "part": "load_rows"}, "commit": "0a1b2c3d", "date": "2030-01-14"}

CONTROLS = [{"item": "Rule 4", "answer": "PASS"}, {"item": "Rule 9", "answer": "FAIL"}]

STATUS = {"name": "Class", "kind": "status", "from": "step 1", "criterion": "C2"}
TASK_REL = "Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-01-Sonnet-ParseRows.md"
ORCH_DELEGATED = "Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-Orchestration.md"
ORCH_DIRECT = "Sprint-01-LedgerCore/Session-02-WritePath/QZX-S01-02-Orchestration.md"


def _two_sprint_spec():
    spec = make_spec()
    second = copy.deepcopy(spec["sprints"][0])
    second.update(number=2, name="LedgerExtras")
    spec["sprints"].append(second)
    return spec


def _t0(spec):
    return spec["sprints"][0]["sessions"][0]["tasks"][0]
