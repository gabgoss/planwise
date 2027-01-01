"""Tests for scripts/render_readers.py: who reads which file of a session, and the two tables that say it."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import render_readers as rr
import scaffold_plan as sp
from lint_plan_strategy import check_boundary
from test_plan_fields import Sample, _git, _write
from test_render_rows import (
    INDEX,
    ORCHESTRATION,
    PARSE,
    PLAN,
    line_of,
    make_meta,
    pairs_of,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

TASK_1, TASK_2 = "QZX-S01-01-01", "QZX-S01-01-02"
GUIDE, KEYS = "docs/orchard-guide.md", "docs/index-notes.md"
NEVER, HEAD = "**Orchestrator NEVER reads:**", "| Priority | File | Purpose |"


@pytest.fixture
def sample(tmp_path):
    made = Sample(tmp_path)
    session_of(made)["mode"] = "DELEGATED"
    return made


def session_of(sample):
    return sample.spec["sprints"][0]["sessions"][0]


def render(sample, config=None, plan_dir=PLAN):
    """The files of a sample whose fields need no correct plan."""
    spec, _errors = sample.derived()
    return sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / plan_dir if plan_dir else None, fields=spec, config=config)[0]


def boundary(files):
    return "\n".join(dict(pairs_of(files[ORCHESTRATION]))["boundary"])


def ban(sample, **more):
    """The paths that the Orchestration bans for the orchestrator."""
    text = line_of(boundary(render(sample, **more)), NEVER).removeprefix(NEVER)
    return [] if "no file is in this list" in text else [path.strip().strip("`") for path in text.split(",")]


def rows_of(files):
    return {row[1].strip("`"): row[2] for row in table_under(files[ORCHESTRATION], HEAD)[1:]}


def readers(sample, **more):
    spec, _errors = sample.derived()
    sprint = spec["sprints"][0]
    return rr.session_readers(rr.session_env(spec, sprint, sprint["sessions"][0], sample.root, **more))


def read(sample, path, **more):
    sample.task["steps"][0]["reads"].append({"path": path, "for": "The rows", **more})


def check(sample, command=None, **more):
    """A further check of the first task that the orchestrator runs."""
    row = {"id": "own", "owner": "orchestrator", "expect": ["exit 0"], "fails_on": "x", **more}
    sample.task["criteria"][0]["checks"].append({**row, "command": command} if command else row)


# ---- the ban

def test_a_file_that_only_a_runner_reads_stands_in_the_ban(sample):
    _write(sample.root, "docs/style.md")
    read(sample, "docs/style.md")
    assert ban(sample) == [GUIDE, "docs/style.md"]


def test_a_report_that_the_checklist_tells_the_orchestrator_to_read_stands_in_no_ban(sample):
    # The second task reads the notes of the first one, and the checklist measures the same file.
    sample.index["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "for": "The rows"})
    files = render(sample)
    assert "Output `docs/parse-notes.md`" in files[ORCHESTRATION]
    assert "docs/parse-notes.md" not in ban(sample)
    assert GUIDE in ban(sample)


@pytest.mark.parametrize("spelled", ["./docs/orchard-guide.md", "docs\\orchard-guide.md", "docs/../docs/orchard-guide.md"])
def test_another_spelling_of_a_file_is_the_same_file(sample, spelled):
    check(sample, method="Read the guide", reads=[spelled])
    assert ban(sample) == []


@pytest.mark.parametrize(("command", "free"), [
    ("grep -rn ledger docs", True), ("grep -rn ledger docs/", True), ("grep -rn ledger ./docs", True), ("grep -rn ledger .", True), ("rg ledger", True), ("git grep ledger", True),
    ("grep -n ledger docs/*.md", True), ("grep -n ledger docs/orchard-guide.md", True), ("cd docs && grep -rn ledger .", True), ("cat docs/orchard-guide.md | grep ledger", True),
    ("grep -rn ledger src", False), ("grep -rn ledger docs/old", False), ("grep -rn ledger doc", False)])
def test_a_folder_that_a_check_of_the_orchestrator_searches_frees_its_files(sample, command, free):
    _write(sample.root, "docs/old/a.md", "doc/a.md")
    check(sample, command)
    assert (GUIDE not in ban(sample)) is free


def test_a_check_of_the_runner_frees_no_file(sample):
    check(sample, "grep -rn ledger docs", owner="runner")
    assert GUIDE in ban(sample)


def test_a_folder_that_holds_a_file_of_the_orchestrator_stands_in_no_ban(sample):
    _write(sample.root, "docs/old/a.md", "lib/b.md")
    read(sample, "docs/old/")
    read(sample, "lib/")
    assert ban(sample) == [GUIDE, "docs/old/", "lib/"]
    check(sample, "grep -c x docs/old/a.md")
    assert ban(sample) == [GUIDE, "lib/"]


def test_the_document_of_a_gate_stands_in_no_ban(sample):
    session_of(sample)["gates"] = [{"id": "G1", "before": TASK_2, "hands": f"The guide {GUIDE}", "outcomes": [{"value": "go", "allows": "yes", "then": "go on"}]}]
    files = render(sample)
    assert GUIDE not in boundary(files)
    assert f"`{GUIDE}`: gate G1" in rows_of(files)["The files that the task files of this session name"]


def test_the_reads_of_a_main_session_task_stand_in_no_ban(sample):
    session_of(sample)["tasks"][0]["runs_in"] = "main session, because step 1 asks the user"
    text = boundary(render(sample))
    assert GUIDE not in text and "the main-session task 01, which it runs itself" in text


def test_a_step_of_another_script_frees_the_files_that_it_names(sample, monkeypatch):
    steps = [*rr.ACCEPTANCE_SOURCES, lambda env, up: ["Run `grep -rn ledger docs` again, with ``a ` mark``."]]
    monkeypatch.setattr(rr, "ACCEPTANCE_SOURCES", steps)
    assert ban(sample) == []


def test_a_file_that_a_command_only_runs_stands_in_no_ban(sample):
    assert "tests/test_parse.py" not in ban(sample)


# ---- a pasted rule

RULE = "---\npaths:\n  - \"src/**\"\n---\n\n# Parser\n\n{}\n"


def ordered(sample, text, *paths):
    _write(sample.root, *paths)
    (sample.root / ".claude/rules").mkdir(parents=True, exist_ok=True)
    (sample.root / ".claude/rules/parser.md").write_text(RULE.format(text), encoding="utf-8")
    return [row.path for row in readers(sample)[TASK_1] if row.kind == "rule"]


def test_a_file_that_a_pasted_rule_orders_to_read_is_a_read_of_that_task(sample):
    assert ordered(sample, "Read `docs/style.md` before the first edit.", "docs/style.md") == ["docs/style.md"]
    found = readers(sample)
    assert not any(row.kind == "rule" for row in found[TASK_2] + found["orchestrator"])
    assert "docs/style.md" in ban(sample)
    check(sample, "grep -c x docs/style.md")
    assert "docs/style.md" not in ban(sample)


@pytest.mark.parametrize(("text", "wanted"), [
    ("Open [the style](../../docs/style.md#names) first.", ["docs/style.md"]), ("See docs/style.md.", ["docs/style.md"]), ("Read the file\n`docs/style.md` in full.", ["docs/style.md"]),
    ("Read these files:\n\n- `docs/style.md`\n- docs/names.md, always", ["docs/style.md", "docs/names.md"]), ("> Read `docs\\style.md:12` now.", ["docs/style.md"]),
    ("Consult the guides, e.g. `docs/style.md`.", ["docs/style.md"]), ("Read `docs/`.", ["docs"]),
    ("Do not read `docs/style.md`.", []), ("Never open or read `docs/style.md`.", []), ("The script reads `docs/style.md`.", []), ("Read the guide. The list is `docs/style.md`.", []),
    ("Read `docs/absent.md`.", []), ("```\nRead docs/style.md\n```", []), ("Read [it](https://example.org/docs/style.md).", []), ("Read `docs/*.md` and `{plan}/style.md`.", []),
    ("Read the text.\n\n- `docs/style.md`", []), ("Read ` `.", []), (f"Read `{'x' * 600}.md`.", [])])
def test_which_words_of_a_rule_order_a_read(sample, text, wanted):
    assert ordered(sample, text, "docs/style.md", "docs/names.md") == wanted


def test_a_rule_that_nobody_could_paste_is_a_read(sample):
    config = {"repos": [{"path": ".", "rules": ["docs/late-rule.md"]}]}
    assert "docs/late-rule.md" in [row.path for row in readers(sample, config=config)[TASK_1] if row.kind == "rule"]


def test_a_rule_of_another_repository_names_a_file_of_its_own(sample):
    press = "vendor/press"
    _write(sample.root, f"{press}/docs/house.md", f"{press}/src/a.py")
    (sample.root / press / "rules").mkdir()
    (sample.root / press / "rules/r.md").write_text("Read `docs/house.md`.\n", encoding="utf-8")
    _git(sample.root / press, "init", "-q")
    config = {"repos": [{"path": ".", "rules": [f"{press}/rules/r.md"]}]}
    assert [row.path for row in readers(sample, config=config)[TASK_1] if row.kind == "rule"] == [f"{press}/docs/house.md"]


# ---- the constraints in force

def add_items(sample, *items):
    sample.spec["items"] += [{"tasks": [], **item} for item in items]


def forced(sample):
    lines = dict(pairs_of(render(sample)[ORCHESTRATION]))["boundary"]
    at = next(k for k, line in enumerate(lines) if line.startswith("**Constraints in force:**"))
    return lines[at], [line for line in lines[at + 1:lines.index("", at)]]


def test_each_constraint_and_guardrail_in_scope_shows_its_id_and_its_statement(sample):
    long = "No row is lost | not even an empty one, except a comment: `a\nb`. " + "It holds for each file. " * 20
    add_items(sample, {"id": "G10", "kind": "guardrail", "statement": long}, {"id": "G2", "kind": "constraint", "statement": "At most {fact:cap} rows.", "reason": "The disk"},
              {"id": "G3", "kind": "constraint", "statement": "Sprint one.", "scope": "S01"}, {"id": "G4", "kind": "constraint", "statement": "This session.", "scope": "S01-01"},
              {"id": "G5", "kind": "constraint", "statement": "Later.", "scope": "S01-02"}, {"id": "G6", "kind": "constraint", "statement": "Sprint two.", "scope": "S02"},
              {"id": "G7", "kind": "risk", "statement": "A risk."})
    sample.spec["facts"].append({"id": "cap", "kind": "value", "value": 40, "from": "assumption"})
    sample.files["S01-02"]["items"].append({"id": "N9", "kind": "constraint", "statement": "Of the report.", "tasks": []})
    sample.files["S01-01"]["items"].append({"id": "N9", "kind": "constraint", "statement": "Of the reader.", "tasks": []})
    head, rows = forced(sample)
    assert head == "**Constraints in force:**"
    assert [row.split(" ")[1] for row in rows] == ["G2", "G3", "G4", "G10", "S01-01.N9"]
    assert rows[0] == "- G2 (constraint): At most 40 rows. Reason: The disk."
    assert rows[3] == f"- G10 (guardrail): {' '.join(long.split())}"


def test_a_constraint_of_another_session_that_a_task_proves_is_in_force(sample):
    add_items(sample, {"id": "G5", "kind": "constraint", "statement": "Later.", "scope": "S01-02"})
    sample.task["criteria"][0]["covers"] = ["G5"]
    assert forced(sample)[1] == ["- G5 (constraint): Later."]


def test_a_session_without_a_constraint_says_so(sample):
    assert forced(sample) == ("**Constraints in force:** none", [])


# ---- the table of the Orchestration

def test_a_direct_session_has_one_row_for_each_file(sample):
    session_of(sample)["mode"] = "DIRECT"
    check(sample, f"grep -c x {GUIDE}")
    session_of(sample)["mode_reason"] = "Small"
    files = render(sample)
    rows = rows_of(files)
    assert rows[PARSE.rpartition("/")[2]] == "Task 01" and rows[INDEX.rpartition("/")[2]] == "Task 02"
    assert rows["QZX-S01-01-Recovery.md"] == "Resume point" and "session-planning-protocol.md" not in rows
    assert rows["src/orchard/parse.py"] == f"Named by the acceptance of {TASK_1}"
    assert rows[GUIDE] == f"Named by check own of {TASK_1}"
    assert KEYS in rows and "tests/test_parse.py" not in rows  # a read of a task stands in its task file
    assert "boundary" not in dict(pairs_of(files[ORCHESTRATION]))


def test_the_table_of_a_delegated_session_passes_the_boundary_check(sample, tmp_path):
    check(sample, "grep -rn ledger 'docs' | wc -l")
    files = render(sample)
    names = {k: Path(rel) for k, rel in enumerate(files) if "-01-0" in rel}
    assert check_boundary(Path("o.md"), files[ORCHESTRATION], names) == []
    told = rows_of(files)["The files that the task files of this session name"]
    assert f"`src/orchard/parse.py`: the acceptance of {TASK_1}" in told and f"`docs/`: check own of {TASK_1}" in told


def test_a_plan_of_version_1_gets_no_new_line():
    text = "\n".join(sp.render_all(make_spec(), TEMPLATES)[0].values())
    assert "Constraints in force:" not in text and "Named by" not in text and "session-planning-protocol.md" in text


# ---- the function

def test_the_function_gives_each_reader_its_files_with_the_reason(sample):
    check(sample, f"grep -c x {KEYS}")
    found = readers(sample)
    assert [*found] == ["orchestrator", TASK_1, TASK_2]
    ledger = next(row for row in found[TASK_1] if row.path == GUIDE and row.part)
    assert (ledger.part, ledger.use, ledger.kind, ledger.name, ledger.task) == ("## Ledger", None, "step", "The row format", TASK_1)
    assert any(row.path == GUIDE and (row.kind, row.name) == ("check", "C2.1") for row in found[TASK_1])
    assert any(row.path == "src/orchard/parse.py" and (row.kind, row.use) == ("output", "write") for row in found[TASK_1])
    assert any(row.path == KEYS and (row.kind, row.name, row.task) == ("own check", "own", TASK_1) for row in found["orchestrator"])
    assert not any(row.path == GUIDE for row in found["orchestrator"])
    assert not any("`" in str(value) or "\\" in str(value) for rows in found.values() for row in rows for value in (row.path, row.kind, row.task))


def test_the_commands_of_the_rules_the_sweeps_and_the_exit_criteria_count_for_the_orchestrator(sample):
    sample.spec["items"][1]["check"]["command"] = "grep -c x docs/orchard-guide.md src/orchard/parse.py"
    config = {"repos": [{"path": ".", "sweep": "grep -c y docs/sweep.md"}]}
    found = readers(sample, config=config)["orchestrator"]
    assert {(row.path, row.kind, row.name) for row in found if row.kind in ("rule check", "sweep")} >= {(GUIDE, "rule check", "R1"), ("docs/sweep.md", "sweep", ".")}
    assert not any(row.kind == "exit" for row in found)
    sample.spec["items"].append({"id": "E1", "kind": "exit criterion", "statement": "The guide holds.", "tasks": [TASK_1]})
    sample.task["criteria"][0].update(covers=["E1"], checks=[{"command": "grep -c z docs/exit.md", "expect": ["= 1"], "fails_on": "x"}])
    spec, _errors = sample.derived()
    sprint = spec["sprints"][0]
    last = rr.session_readers(rr.session_env(spec, sprint, sprint["sessions"][1], sample.root))["orchestrator"]
    assert ("docs/exit.md", "exit", "E1") in {(row.path, row.kind, row.name) for row in last}


def test_the_function_gives_the_same_files_without_a_render(sample, monkeypatch):
    seen, own = [], rr._session_readers
    monkeypatch.setattr(rr, "_session_readers", lambda env: seen.append(own(env)) or seen[-1])
    render(sample)
    rendered = {name: list(map(tuple, rows)) for name, rows in seen[0].items()}
    assert {name: list(map(tuple, rows)) for name, rows in readers(sample, plan_dir=sample.root / PLAN).items()} == rendered


@pytest.mark.parametrize("plan_dir", [None, PLAN])
def test_an_output_of_the_session_has_one_spelling(sample, plan_dir):
    name = "Outputs/crates.md"
    session_of(sample)["tasks"][0]["outputs"][1]["path"] = sample.task["outputs"][1]["path"] = name
    sample.index["steps"][0]["reads"].append({"path": f"./{name}", "for": "The rows"})
    assert not any("crates" in path for path in ban(sample, plan_dir=plan_dir))
    found = readers(sample, plan_dir=sample.root / plan_dir if plan_dir else None)
    paths = {row.path for rows in found.values() for row in rows if row.path.endswith("crates.md")}
    assert paths == {f"{f'{plan_dir.as_posix()}/' if plan_dir else ''}Sprint-01-LedgerCore/Session-01-ReadPath/{name}"}


@pytest.mark.parametrize("plan_dir", [None, PLAN])
def test_a_generated_command_names_a_file_of_the_plan_from_the_project_root(sample, plan_dir):
    # With a config the plans folder is known, and the command still names the file below the plan root of the run.
    found = readers(sample, config=sample.config, plan_dir=sample.root / plan_dir if plan_dir else None)
    copies = {row.path for rows in found.values() for row in rows if row.path.endswith("-Fields.json")}
    assert copies == {f"{PLAN.as_posix()}/Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-Fields.json"}


def test_a_meta_plan_names_its_tasks_as_its_files_do(sample):
    make_meta(sample)
    files = render(sample)
    rel = next(rel for rel in files if rel.endswith("S01-01-Orchestration.md"))
    assert GUIDE in line_of(files[rel], NEVER) and "-META-S01-01-01" not in "\n".join(dict(pairs_of(files[rel]))["reads"])


@pytest.mark.parametrize("value", [None, 3, "x", {}, [3], [None], [{}]])
@pytest.mark.parametrize("key", ["verdicts", "criteria", "claims", "takes", "gates"])
def test_a_field_of_a_wrong_type_stops_no_reader(sample, key, value):
    spec, _errors = sample.derived()
    session = spec["sprints"][0]["sessions"][0]
    (session if key == "gates" else session["tasks"][0])[key] = value
    found = rr.session_readers(rr.session_env(spec, spec["sprints"][0], session, sample.root))
    assert any(row.path == GUIDE for row in found[TASK_1])
