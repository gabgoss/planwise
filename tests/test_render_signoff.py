"""Tests for scripts/render_signoff.py: the Sprint Signoff that the build writes for a sprint with two or more sessions."""

import copy
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_build as pb
import plan_fields as pf
import plan_preflight
import scaffold_deviations as sd
import scaffold_plan as sp
import scaffold_render as sr
from lint_gate_checks_plan import _anchor_tables
from test_plan_fields import Sample
from test_render_rows import (
    ORCHESTRATION,
    PLAN,
    REPORT,
    SPRINT_PLAN,
    line_of,
    make_meta,
    pairs_of,
    render_2,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

SIGNOFF = SPRINT_PLAN.replace("Sprint-Plan", "Sprint-Signoff")
REPORT_ORCHESTRATION = REPORT.rpartition("/")[0] + "/QZX-S01-02-Orchestration.md"
TASK_1 = "QZX-S01-01-01"
EXIT = {"id": "E1", "kind": "exit criterion", "statement": "All tests pass | on each system.", "tasks": [TASK_1]}
ANCHORS = "| # | Exit Criterion"
LINK_RE = re.compile(r"\]\(([^()\s]+)\)")


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def signoffs(files):
    return [rel for rel in files if "Signoff" in rel]


def add_session(sample, number, sprint=1):
    """One more session with the work of the second one."""
    session = copy.deepcopy(sample.spec["sprints"][0]["sessions"][1])
    if sprint > len(sample.spec["sprints"]):
        sample.spec["sprints"].append({"number": sprint, "name": "Later", "purpose": "Later work", "sessions": []})
    sample.spec["sprints"][sprint - 1]["sessions"].append({**session, "number": number})
    name = f"S{sprint:02d}-{number:02d}"
    sample.files[name] = copy.deepcopy(sample.files["S01-02"])
    sample.files[name]["items"][0]["tasks"] = [f"QZX-{name}-01"]


def promise(sample, **more):
    sample.spec["items"].append({**EXIT, **more})
    sample.task["criteria"][0]["covers"] = [EXIT["id"]]


def anchors(files, rel=SIGNOFF):
    """The rows of the anchor table, each as {column: cell}."""
    header, *rows = table_under(files[rel], ANCHORS)
    return [dict(zip(header, row, strict=True)) for row in rows]


# ---- which sprint gets the file

def test_a_sprint_with_three_sessions_gets_its_signoff(sample):
    add_session(sample, 3)
    spec, files = render_2(sample)
    assert signoffs(files) == [SIGNOFF]
    assert [row[0] for row in table_under(files[SIGNOFF], "| Session ID |")] == ["Session ID", "QZX-S01-01", "QZX-S01-02", "QZX-S01-03"]
    assert list(files) == sp.plan_paths(spec)


def test_a_sprint_with_one_session_gets_none(sample):
    add_session(sample, 1, sprint=2)
    spec, files = render_2(sample)
    assert signoffs(files) == [SIGNOFF]
    assert "Sprint-02-Later/QZX-S02-Sprint-Plan.md" in files
    assert list(files) == sp.plan_paths(spec)


def test_a_session_of_a_later_build_brings_the_signoff(sample):
    session, fields = sample.spec["sprints"][0]["sessions"].pop(), sample.files.pop("S01-02")
    assert signoffs(render_2(sample)[1]) == []
    sample.spec["sprints"][0]["sessions"].append(session)
    sample.files["S01-02"] = fields
    assert signoffs(render_2(sample)[1]) == [SIGNOFF]


def test_a_plan_of_version_1_gets_none():
    spec = make_spec()
    assert len(spec["sprints"][0]["sessions"]) == 2
    for fields in (None, spec):
        assert signoffs(sp.render_all(spec, TEMPLATES, fields=fields)[0]) == []
    assert signoffs(sp.plan_paths(spec)) == []


def test_a_new_session_of_an_old_plan_brings_none(sample):
    sample.spec["spec_version"] = 1
    for session in sample.spec["sprints"][0]["sessions"]:
        session["spec_version"] = 2
    spec, _errors = sample.derived()
    core = pf.to_core(spec, sample.root)
    files, _rec = sp.render_all(core, TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec)
    assert files and signoffs(files) == [] and signoffs(sp.plan_paths(spec)) == []


# ---- the text

def test_the_head_and_the_sessions_come_from_the_plan(sample):
    text = render_2(sample)[1][SIGNOFF]
    assert text.startswith("# Sprint Signoff — QZX-S01: LedgerCore\n")
    assert line_of(text, "**Sprint ID:**") == "**Sprint ID:** QZX-S01"
    assert line_of(text, "**Sprint Name:**") == "**Sprint Name:** LedgerCore"
    assert line_of(text, "**Status:**") == "**Status:** NOT STARTED"
    pairs = dict(pairs_of(text))
    assert pairs["links"] == ["**Sprint Plan:** [QZX-S01-Sprint-Plan.md](QZX-S01-Sprint-Plan.md)"]
    assert pairs["objective"] == ["Build the ledger core"]
    assert table_under(text, "| Session ID |")[1:] == [
        ["QZX-S01-01", "[ReadPath](Session-01-ReadPath/QZX-S01-01-Orchestration.md)", "not run", "{1-line note}"],
        ["QZX-S01-02", "[WriteReport](Session-02-WriteReport/QZX-S01-02-Orchestration.md)", "not run", "{1-line note}"]]


def test_what_only_the_close_knows_stays_as_the_template_writes_it(sample):
    text = render_2(sample)[1][SIGNOFF]
    body = sp.extract_body(TEMPLATES / "sprint-signoff.md")
    assert "<!-- FILL:" not in text and "\x00" not in text
    for start in ("**Signoff Date:**", "**Signoff Agent:**", "**Verdict:**", "- Gate-defining step:", "- Step status:", "- **Form A", "{Free-form notes"):
        assert line_of(text, start) == line_of(body, start)
    assert text.endswith(body[body.index("{Free-form notes"):].rstrip("\n") + "\n")
    assert "Verbatim EI Exit Criteria" not in text


def test_each_link_leads_to_a_file_of_the_build(sample):
    promise(sample, statement="The [guide](docs/orchard-guide.md) names {link:docs/later.md} and {link:planwise/Plans/OrchardLedger/" + SIGNOFF + "}.")
    files = render_2(sample)[1]
    text, folder = files[SIGNOFF], (sample.root / PLAN / SIGNOFF).parent
    built = {(sample.root / PLAN / rel).resolve() for rel in files}
    targets = LINK_RE.findall(text)
    assert len(targets) >= 5
    for target in targets:
        file = (folder / target).resolve()
        assert file in built or file.exists(), target
    assert "`docs/later.md` (not written yet)" in text and "{link:" not in text
    # A link from another plan file to the Signoff leads there too.
    assert "[planwise/Plans/OrchardLedger/" + SIGNOFF + "](QZX-S01-Sprint-Signoff.md)" in files[SPRINT_PLAN]


def test_the_objective_is_the_one_of_the_sprint_plan(sample):
    spec, _errors = sample.derived()
    core = pf.to_core(spec, sample.root)

    def objective(body):
        files, _rec = sp.render_all(core, TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec, bodies={"S01": body})
        return dict(pairs_of(files[SIGNOFF]))["objective"]

    name = "2-3 sentences describing what this sprint accomplishes and its purpose within the larger plan"
    assert objective({"fills": {(name, None): "The ledger opens.\n\nIt has {fact:S01-02.row_limit} rows."}}) == ["The ledger opens.", "", "It has 40 rows."]
    assert objective({"sections": {"Sprint Objective": "The ledger opens."}}) == ["The ledger opens."]
    assert objective({"fills": {(name, None): ""}, "sections": {"Sessions": "Other text."}}) == ["Build the ledger core"]


def test_a_template_row_without_a_cell_names_the_column(sample, tmp_path):
    for name in sr.TEMPLATE_FILES.values():
        (tmp_path / name).write_text((TEMPLATES / name).read_text(encoding="utf-8").replace("| not run | {1-line note} |", "| not run |"), encoding="utf-8")
    spec, _errors = sample.derived()
    with pytest.raises(ValueError, match="Sessions Completed.*'Notes'"):
        sp.render_all(pf.to_core(spec, sample.root), tmp_path, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec)


def test_a_meta_plan_prints_its_ids_without_the_mark(sample):
    make_meta(sample)
    text = render_2(sample)[1][SIGNOFF]
    assert [row[0] for row in table_under(text, "| Session ID |")[1:]] == ["QZX-S01-01", "QZX-S01-02"]


# ---- the exit criteria and their anchors

@pytest.mark.parametrize("scope", ["S01", "S01-01", "plan"])
def test_the_criteria_are_those_that_the_last_session_tests(sample, scope):
    promise(sample, scope=scope)
    files = render_2(sample)[1]
    wanted = dict(pairs_of(files[SIGNOFF]))["criteria"]
    assert wanted[0] == "- [ ] E1: All tests pass | on each system."
    assert dict(pairs_of(files[REPORT_ORCHESTRATION]))["exit_criteria"][1:] == wanted
    assert dict(pairs_of(files[ORCHESTRATION]))["exit_criteria"] == []


def test_each_signoff_has_the_criteria_of_its_own_sprint(sample):
    add_session(sample, 1, sprint=2)
    add_session(sample, 2, sprint=2)
    promise(sample, scope="plan")
    later = "Sprint-02-Later/QZX-S02-Sprint-Signoff.md"
    files = render_2(sample)[1]
    assert signoffs(files) == [SIGNOFF, later]
    for rel in (SIGNOFF, later):  # the task that proves it stands in the first sprint, and the last sprint closes the plan
        assert [row["Exit Criterion (verbatim)"] for row in anchors(files, rel)] == ["E1: All tests pass | on each system."]
    sample.spec["items"][-1]["scope"] = "S01"
    files = render_2(sample)[1]
    assert dict(pairs_of(files[later]))["criteria"] == ["None: no exit criterion of the plan binds this sprint."]
    assert len(anchors(files)) == 1
    assert list(anchors(files, later)[0].values()) == ["-", "None: no exit criterion of the plan binds this sprint.", *["-"] * 7]


def test_an_anchor_row_holds_the_command_the_folder_and_the_expected_value(sample):
    promise(sample)
    files = render_2(sample)[1]
    assert anchors(files) == [{
        "#": "1", "Exit Criterion (verbatim)": "E1: All tests pass | on each system.",
        "Mechanical Anchor": f"`python -m pytest tests/test_parse.py` (must: {TASK_1} C1, check C1.1)", "Folder": "`.`", "Expect": "exit 0",
        "Phase": "task", "Pre-Change": "{measured}", "Branches": "1/1", "Result": "not run"}]
    # The linter of the anchors reads the same table.
    table, = _anchor_tables(files[SIGNOFF].split("\n"))
    assert len(table["rows"]) == 1 and len(table["rows"][0][1]) == len(table["header"])


def test_each_check_has_a_row_of_its_own(sample):
    promise(sample)
    first = sample.task["criteria"][0]
    first["outcomes"] = [{"value": "done", "then": "go on"}, {"value": "blocked", "then": "stop, and report it"}]
    first["strength"] = "report"
    first["checks"] += [
        {"command": "ls | wc -l", "expect": [">= 1"], "fails_on": "an empty folder", "fails_with": "0", "folder": "docs", "shell": "powershell"},
        {"command": "ls\ngit diff --stat {base} -- docs", "expect": ["exit 0"], "fails_on": "today"},
        {"method": "Read each row.", "reads": ["none"], "expect": ['seen "a | b"'], "fails_on": "today"}]
    rows = anchors(render_2(sample)[1])
    assert [row["#"] for row in rows] == ["1", "2", "3", "4"]
    assert {row["Branches"] for row in rows} == {"2/2"} and {row["Exit Criterion (verbatim)"] for row in rows} == {"E1: All tests pass | on each system."}
    assert [row["Mechanical Anchor"] for row in rows[1:]] == [
        f"`ls | wc -l`, in the shell `powershell` (report: {TASK_1} C1, check C1.2)",
        f"the command of check C1.3 in {TASK_1}, which stands below, with the base commit of QZX-S01-01 (report: {TASK_1} C1, check C1.3)",
        f"Read each row (report: {TASK_1} C1, check C1.4)"]
    assert [row["Folder"] for row in rows] == ["`.`", "`docs`", "`.`", "-"]
    assert [row["Expect"] for row in rows] == ["exit 0", ">= 1", "exit 0", 'seen "a | b"']
    assert [row["Pre-Change"] for row in rows] == ["{measured}", "invariant: {measured}", "{measured}", "{measured}"]


def test_a_command_of_several_lines_stands_once_below_the_table(sample):
    promise(sample)
    sample.spec["items"].append({**EXIT, "id": "E2"})
    sample.task["criteria"][0]["covers"] = ["E1", "E2"]
    sample.task["criteria"][0]["checks"] = [{"command": "ls\necho ```", "expect": ["exit 0"], "fails_on": "today"}]
    text = render_2(sample)[1][SIGNOFF]
    assert text.count("the command of check C1.1 in") == 2
    assert f" | not run |\n\n````\n# id: {TASK_1} C1, check C1.1\nls\necho ```\n````\n<!-- /from: anchors -->" in text


def test_a_criterion_that_nobody_proves_keeps_its_row(sample):
    sample.spec["items"].append({**EXIT, "owed_to": "the owner of the ledger", "owed_when": "the next release opens"})
    row, = anchors(render_2(sample)[1])
    assert row["Mechanical Anchor"] == "owed to the owner of the ledger, when: the next release opens"
    assert (row["Folder"], row["Expect"], row["Branches"], row["Result"]) == ("-", "-", "-", "not run")


# ---- the readers of the template list, and a second build

def test_each_walker_accepts_the_kind_without_a_file(sample):
    assert sr.TEMPLATE_FILES["signoff"] == "sprint-signoff.md"
    assert sp.optional_headings(TEMPLATES)["signoff"] == set()
    patterns, last = sp.template_heading_sets(TEMPLATES)["signoff"]
    assert "## Sessions Completed" in patterns and last == "## Sign-off Notes"
    assert plan_preflight.fill_inventory()["signoff"] == 0
    assert sp.file_kind(SIGNOFF) is None and pb.doc_id(SIGNOFF) is None
    files = render_2(sample)[1]
    sp.write_tree(files, sample.root / PLAN)
    found = sd.scan(sample.root / PLAN, sd.load_templates(TEMPLATES))
    assert [text for _class, text in found if "Signoff" in text] == []


def test_a_build_takes_nothing_from_a_signoff_that_a_person_filled_in(sample):
    files = render_2(sample)[1]
    sp.write_tree(files, sample.root / PLAN)
    file = sample.root / PLAN / SIGNOFF
    file.write_bytes(files[SIGNOFF].replace("not run", "PASS").replace("{YYYY-MM-DD}", "2030-02-01").encode("utf-8"))
    before = file.read_bytes()
    assert render_2(sample)[1][SIGNOFF] == files[SIGNOFF]
    assert file.read_bytes() == before
