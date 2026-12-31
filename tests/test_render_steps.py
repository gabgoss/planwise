"""Tests for scripts/render_steps.py: the numbered steps of a task file."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import render_steps as st
import scaffold_plan as sp
from lint_plan_strategy import step_blocks
from test_plan_fields import Sample
from test_render_rows import INDEX, PARSE, PLAN, REPORT, pairs_of, render_2
from test_scaffold_plan import TEMPLATES, make_spec

TASK = "QZX-S01-01-01"
BRANCH = ("A step with no `If it fails:` line: try {} more times, then BLOCKED. Leave the edited files as they are, and name each one with what is done "
          "and what is missing.")


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def pair_in(text):
    return "\n".join(dict(pairs_of(text))["steps"])


def block_of(text, number):
    return step_blocks(text, str(number))[0].replace("<!-- /from: steps -->", "").rstrip()


def step_of(sample, number, file=PARSE):
    return block_of(render_2(sample)[1][file], number)


def under(block, label):
    """The text behind a label, or the entries below it, without their indents."""
    lines = block.split("\n")
    at = next((k for k, line in enumerate(lines) if line.strip().startswith(f"- **{label}:**")), None)
    if at is None:
        return None
    indent = len(lines[at]) - len(lines[at].lstrip())
    end = next((k for k in range(at + 1, len(lines)) if lines[k].strip() and len(lines[k]) - len(lines[k].lstrip()) <= indent), len(lines))
    own = lines[at].strip().removeprefix(f"- **{label}:**").strip()
    return own or [line.strip() for line in lines[at + 1:end] if line.strip()]


def with_body(sample, fills, name="S01-01-01"):
    spec, errors = sample.derived()
    assert errors == []
    bodies = {name: {"source": "bodies", "fills": {(key, None): text for key, text in fills.items()}, "sections": {}}}
    return sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec, bodies=bodies)[0]


# ---- the branch of a failed step

@pytest.mark.parametrize("mode, tries", [("DIRECT", 3), ("DELEGATED", 1)])
def test_the_line_before_step_1_gives_the_branch_of_a_step_without_its_own(sample, mode, tries):
    sample.spec["sprints"][0]["sessions"][0]["mode"] = mode
    lines = pair_in(render_2(sample)[1][PARSE]).split("\n")
    assert lines[:3] == [BRANCH.format(tries), "", "1. Write the parser and its notes."]
    assert under(step_of(sample, 1), "If it fails") is None
    assert under(step_of(sample, 2), "If it fails") == f"try {tries} more times, then BLOCKED. Keep the module and report the failing case"


def test_a_migration_step_prints_the_tries_the_status_and_the_recovery(sample):
    sample.task["steps"][1] = {"text": "Run the migration.", "runs": [{"command": "python tools/migrate.py --apply"}], "retries": 2, "fail_status": "PARTIAL",
                               "if_fails": "Leave the ledger as it is and report the last row."}
    block = step_of(sample, 2)
    assert under(block, "If it fails") == "try 2 more times, then PARTIAL. Leave the ledger as it is and report the last row."
    assert under(block, "Runs") == "`python tools/migrate.py --apply` → expect exit 0"


@pytest.mark.parametrize("own, wanted", [
    ({"retries": 0}, f"do not repeat the step, then BLOCKED. {st.LEAVE_FILES}"), ({"fail_status": "go on"}, f"try 3 more times, then go on. {st.LEAVE_FILES}"),
    ({"if_fails": "Stop\nand ask."}, "try 3 more times, then BLOCKED. Stop and ask."), ({"retries": True, "if_fails": "Stop."}, "try 3 more times, then BLOCKED. Stop."),
])
def test_a_branch_takes_each_missing_part_from_the_build(sample, own, wanted):
    sample.task["steps"][0].update(own)
    assert under(step_of(sample, 1), "If it fails") == wanted


# ---- the lines of the table

def test_a_step_prints_the_full_statement_of_each_covered_item(sample):
    sample.spec["items"].append({"id": "R7", "kind": "requirement", "statement": "A row | keeps\n\n## its order.", "tasks": [TASK]})
    sample.task["steps"][0]["covers"] = ["D1", "R7", "D1"]
    assert under(step_of(sample, 1), "Performs") == ["- D1: The ledger stays flat. Reason: One writer.", "- R7: A row | keeps ## its order."]


def test_a_step_prints_each_read_with_its_part_and_its_purpose(sample):
    assert under(step_of(sample, 1), "Reads") == "`docs/orchard-guide.md` ## Ledger: The row format"
    sample.task["steps"][0]["reads"].append({"path": "docs/index-notes.md", "for": "The keys"})
    assert under(step_of(sample, 1), "Reads")[1] == "- `docs/index-notes.md`: The keys"


def test_a_read_says_how_the_step_uses_it_and_what_holds_without_the_file(sample):
    sample.task["steps"][0]["reads"] = [{"path": "docs/index-notes.md", "use": "search", "for": "The keys"},
                                        {"path": "docs/orchard-guide.md", "part": "## Ledger", "for": "The row format", "if_absent": "take the format of the last ledger"}]
    assert under(step_of(sample, 1), "Reads") == ["- `docs/index-notes.md` (search it, do not read it whole): The keys",
                                                  "- `docs/orchard-guide.md` ## Ledger: The row format; when the file does not exist: take the format of the last ledger"]


@pytest.mark.parametrize("times, shown", [(3, ", 3 times"), (1, ""), (True, ""), (None, "")])
def test_a_run_prints_how_often_the_step_runs_it(sample, times, shown):
    sample.task["steps"][1].update(checks=[], runs=[{"command": "wc -l < docs/index-notes.md", "expect": [">= 3"], "times": times}])
    assert under(step_of(sample, 2), "Runs") == f"`wc -l < docs/index-notes.md`{shown} → expect >= 3"


@pytest.mark.parametrize("checks, wanted", [
    (["C1", "C2.1"], "checks C1.1, C2.1"), (["C2.1"], "check C2.1"), (["lint"], "each lint gate of the After block"),
    (["C1", "C1.1", "lint"], ["- check C1.1", "- each lint gate of the After block"]),
])
def test_the_id_of_a_criterion_stands_for_all_of_its_checks(sample, checks, wanted):
    sample.task["steps"][1]["checks"] = checks
    assert under(step_of(sample, 2), "Runs") == wanted


def test_a_run_prints_what_it_must_return_and_its_own_place(sample):
    sample.task["steps"][1]["runs"] = [{"command": "wc -l < docs/index-notes.md", "expect": [">= 3"], "folder": "tools", "shell": "powershell", "tool": "wc 9.1"}]
    assert under(step_of(sample, 2), "Runs") == ["- checks C1.1, C2.1", "- `wc -l < docs/index-notes.md`, in the folder `tools`, in the shell `powershell`, with wc 9.1 → expect >= 3"]


def test_a_run_and_a_fact_name_the_outputs_of_the_session_from_the_project_root(sample):
    folder = "{run:plan_root}/Sprint-01-LedgerCore/Session-01-ReadPath"
    sample.task["steps"][0]["runs"] = [{"command": "wc -l Outputs/report.md"}]
    sample.files["S01-01"]["facts"] = [{"id": "lines", "kind": "handoff", "made_by": f"{TASK} step 1", "command": "wc -l < Outputs/lines.txt", "counted": "The lines"}]
    block = step_of(sample, 1)
    assert f'wc -l "{folder}/Outputs/report.md"' in block and f'wc -l < "{folder}/Outputs/lines.txt"' in block


def test_a_command_of_several_lines_stands_in_a_fence(sample):
    sample.task["steps"][1]["checks"] = []
    sample.task["steps"][1]["runs"] = [{"command": "python - <<'END'\nprint('```')\n\nEND"}]
    block = step_of(sample, 2)
    assert block.split("\n")[1:9] == ["   - **Runs:**", "     - the command below → expect exit 0", "", "       ````", "       python - <<'END'", "       print('```')", "",
                                     "       END"]
    assert block.split("\n")[9] == "       ````"


def test_a_change_prints_its_home_and_its_worked_cases_with_their_tests(sample):
    assert under(step_of(sample, 1), "Defines") == [
        "- add `parse_rows(text)` in `src/orchard/parse.py`", "- Case, works: `a | b | c` gives one row (test `test_parse.py::test_row`)",
        "- Case, fails: `a | b` gives ValueError (test `test_parse.py::test_short`)"]
    assert under(step_of(sample, 2), "Defines") is None


def test_a_change_without_a_step_stands_in_the_only_step_that_reads_its_file(sample):
    sample.index["steps"].append({"text": "Read the notes again."})
    assert under(step_of(sample, 1, INDEX), "Defines") == "change text `Keys are sorted.` \u2192 `Keys keep the file order.` in `docs/index-notes.md`"
    assert under(step_of(sample, 2, INDEX), "Defines") is None


@pytest.mark.parametrize("search, is_shown", [(None, True), ("load_rows", False)])
def test_a_rename_prints_the_search_only_when_the_build_chose_it(sample, search, is_shown):
    sample.task["changes"][0].update(kind="rename", old="load_rows", **({"search": search} if search else {}))
    assert ("- Search: `load_rows` as a whole word" in under(step_of(sample, 1), "Defines")) == is_shown


def test_a_repair_runs_its_test_before_the_edit(sample):
    sample.task["changes"][0].update(kind="repair", defect="The parser drops the last row", old="rows[:-1]")
    sample.task["changes"][0]["cases"] += [{"given": "a", "kind": "fails", "result": "no row", "test": "C1.1"},
                                           {"given": "none", "kind": "fails", "result": "No input fails", "test": "test_parse.py::test_none"}]
    assert under(step_of(sample, 1), "Runs") == ["- before the edit, the test `test_parse.py::test_short`, which must fail", "- before the edit, the check C1.1, which must fail"]
    sample.task["changes"][0]["kind"] = "add"
    assert under(step_of(sample, 1), "Runs") is None


def judge(sample):
    sample.spec["facts"].append({"id": "fit", "kind": "words", "from": "assumption", "outcomes": [
        {"value": "refuted: exit 1", "then": "stop, and ask"}, {"value": "fits", "then": "this task goes on"}, {"value": "blocked", "then": "stop"}]})
    sample.report["outputs"][0]["holds"].append({"name": "Fit", "kind": "status", "from": "step 1"})
    sample.report["verdicts"] = [{"name": "Fit", "words": "fit", "evidence": ["Rows"], "recompute": "Compare the rows",
                                  "controls": [{"item": "row 7 of the guide", "answer": "blocked"}]}]
    sample.report["steps"].append({"text": "Read the report again."})


def test_a_step_with_a_verdict_prints_its_words_in_the_order_of_the_list_and_no_answer(sample):
    judge(sample)
    assert under(step_of(sample, 1, REPORT), "Records") == "the verdict Fit, one of: `refuted`, `fits`, `blocked`"
    assert under(step_of(sample, 2, REPORT), "Records") is None
    assert "row 7 of the guide" not in render_2(sample)[1][REPORT]


def test_a_verdict_without_a_part_stands_in_the_last_step(sample):
    judge(sample)
    sample.report["outputs"][0]["holds"].pop()
    assert under(step_of(sample, 2, REPORT), "Records").startswith("the verdict Fit")


@pytest.mark.parametrize("made_by, step", [(f"{TASK} step 1", 1), (f"{TASK} step 2", 2), (TASK, 2)])
def test_a_fact_stands_in_the_step_that_makes_it(sample, made_by, step):
    sample.spec["facts"].append({"id": "row_count", "kind": "measured", "command": "wc -l < docs/parse-notes.md", "counted": "The lines of the notes", "made_by": made_by})
    assert under(step_of(sample, step), "Records") == "the value `row_count`: The lines of the notes, from `wc -l < docs/parse-notes.md`"
    assert under(step_of(sample, 3 - step), "Records") is None
    assert under(step_of(sample, 1, INDEX), "Records") is None


def test_the_command_of_a_fact_names_the_project_root_when_the_task_runs_elsewhere(sample):
    sample.spec["facts"].append({"id": "row_count", "kind": "measured", "command": "wc -l < docs/parse-notes.md", "counted": "The lines", "made_by": f"{TASK} step 1"})
    sample.task.update(folder="docs", shell="powershell")
    assert under(step_of(sample, 1), "Records").endswith("from `wc -l < docs/parse-notes.md`, in the folder `.`, in the shell `bash`")


def test_another_script_adds_a_line_to_a_step(sample, monkeypatch):
    monkeypatch.setattr(st, "STEP_LINES", [*st.STEP_LINES, ("Records", lambda env, up, n, step: ["a handoff"] if n == 1 else [])])
    block = step_of(sample, 1)
    assert under(block, "Records") == "a handoff"
    assert under(step_of(sample, 2), "Records") is None


def spend(sample, mode="DIRECT", **effect):
    """An effect in the second step of the first task."""
    sample.spec["sprints"][0]["sessions"][0]["mode"] = mode
    del sample.task["steps"][1]["if_fails"]
    sample.task["effects"] = [{"step": 2, "target": "the press", **effect}]


def tries_in(sample):
    spec, _errors = sample.derived()
    files = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec)[0]
    return under(block_of(files[PARSE], 2), "If it fails")


@pytest.mark.parametrize("effect", [
    {"kind": "run once"}, {"kind": "paid", "cost_per_launch": "3 USD", "cost_total": "3 USD"}, {"kind": "paid", "cost_per_launch": "3 USD"},
    {"kind": "paid", "cost_per_launch": "about 3", "cost_total": "9 USD"}])
def test_a_step_that_nobody_may_repeat_says_so(sample, effect):
    spend(sample, **effect)
    assert tries_in(sample) == f"do not repeat the step, then BLOCKED. {st.LEAVE_FILES}"


def test_a_paid_step_has_the_launches_that_the_total_still_pays(sample):
    spend(sample, "DIRECT", kind="paid", cost_expected="3 USD", cost_per_launch="3 USD", cost_total="9.5 USD")
    assert tries_in(sample) == f"try 2 more times, then BLOCKED. {st.LEAVE_FILES}"
    sample.task["steps"][1]["retries"] = 5
    assert tries_in(sample).startswith("try 5 more times")


def test_an_effect_that_costs_nothing_keeps_the_branch_of_the_mode(sample):
    spend(sample, kind="delete")
    assert tries_in(sample) is None


# ---- all that a change says

def defined(sample, **change):
    """The lines of `Defines` for the only change of the second task."""
    sample.index["changes"][0].update(change)
    spec, _errors = sample.derived()
    files = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=spec)[0]
    return under(block_of(files[INDEX], 1), "Defines")


@pytest.mark.parametrize("kind", [kind for kind in sp.CHANGE_KINDS if kind not in ("add", "design", "remove")])
def test_a_change_prints_its_old_and_its_new_text(sample, kind):
    shown = defined(sample, kind=kind, old="load_rows", new="read_rows")
    assert (shown if isinstance(shown, str) else shown[0].removeprefix("- ")) == f"{kind} `load_rows` \u2192 `read_rows` in `docs/index-notes.md`"


@pytest.mark.parametrize("kind, key", [("add", "old"), ("design", "old"), ("remove", "new")])
def test_a_change_with_one_text_prints_no_arrow(sample, kind, key):
    del sample.index["changes"][0][key]
    text = sample.index["changes"][0]["new" if key == "old" else "old"]
    assert defined(sample, kind=kind) == f"{kind} `{text}` in `docs/index-notes.md`"


def test_a_change_prints_its_place_its_defect_and_what_it_keeps(sample):
    assert defined(sample, after="## Keys")[1] == "- Place: behind `## Keys`"
    del sample.index["changes"][0]["after"]
    assert defined(sample, kind="repair", defect="The notes name\nthe wrong order")[1] == "- Defect: The notes name the wrong order"
    del sample.index["changes"][0]["defect"]
    assert defined(sample, kind="split", keeps=["## Keys -> stays", "## Rows -> docs/rows.md"])[1] == "- What stays, and where: `## Keys -> stays`, `## Rows -> docs/rows.md`"


def test_a_text_of_several_lines_stands_in_a_fence_as_typed(sample):
    sample.index["changes"][0].update(new="Keys keep  the order.\n\n- one\n- ```two```\n", old="Keys are sorted.")
    block = step_of(sample, 1, INDEX).split("\n")
    at = next(k for k, line in enumerate(block) if "**Defines:**" in line)
    assert block[at + 1:at + 12] == [
        "     - change text in `docs/index-notes.md`", "       - Old text: `Keys are sorted.`", "       - New text: the text below", "", "         ````",
        "         Keys keep  the order.", "", "         - one", "         - ```two```", "         ````"]


def test_the_input_of_a_case_with_several_lines_stands_in_a_fence(sample):
    sample.task["changes"][0]["cases"][0]["given"] = "a | b\nc | d"
    assert under(step_of(sample, 1), "Defines")[1:6] == [
        "- Case, works: the input below gives one row (test `test_parse.py::test_row`)", "```", "a | b", "c | d", "```"]


@pytest.mark.parametrize("old, name", [("def index_rows(text)", "index_rows"), ("def index_rows(\n    text)", "index_rows"), ("Shelf.index_rows", "index_rows"), ("load_rows", "load_rows")])
def test_the_search_is_the_name_that_the_build_looks_for(sample, old, name):
    (sample.root / "src/orchard").mkdir(parents=True, exist_ok=True)
    (sample.root / "src/orchard/parse.py").write_text("class Shelf:\n    def index_rows(self, text):\n        return text\n", encoding="utf-8")
    sample.task["changes"][0].update(kind="change signature", old=old)
    assert f"- Search: `{name}` as a whole word" in under(step_of(sample, 1), "Defines")


def test_a_check_of_the_orchestrator_is_no_run_of_the_step(sample):
    sample.task["criteria"][0]["checks"][0]["owner"] = "orchestrator"
    assert under(step_of(sample, 2), "Runs") == ["- check C2.1", "- not here: check C1.1, because the orchestrator runs it"]
    sample.task["changes"][0].update(kind="repair", defect="The parser drops the last row", old="rows[:-1]")
    sample.task["changes"][0]["cases"][1]["test"] = "C1.1"
    assert under(step_of(sample, 1), "Runs") == "before the edit, the check C1.1, which must fail. The orchestrator runs it"


def test_the_paragraph_on_errors_leaves_the_number_of_tries_to_the_steps(sample):
    line = next(line for line in render_2(sample)[1][PARSE].split("\n") if line.startswith("**DELEGATED retry-limited error recovery:**"))
    assert "as often as its `If it fails:` line or the line in front of step 1 says" in line
    assert "When the file has no such line, repeat it up to 3 times" in line




# ---- the texts

def test_a_text_with_a_list_and_a_fence_stays_inside_its_step(sample):
    sample.task["steps"][0]["text"] = "Write the notes:\n\n2. the rows\n- the keys\n\n```\n## Rows\n\n9. row\n```"
    block = step_of(sample, 1)
    assert block.split("\n")[:12] == ["1. Write the notes:", "", "   2. the rows", "   - the keys", "", "   ```", "   ## Rows", "", "   9. row", "   ```", "",
                                      "   - **Performs:** D1: The ledger stays flat. Reason: One writer."]
    assert step_of(sample, 2).startswith("2. Run the checks.")


def test_a_text_that_opens_with_a_fence_gets_a_first_line(sample):
    sample.task["steps"][0]["text"] = "```\nrows\n```"
    assert step_of(sample, 1).split("\n")[:5] == ["1. Do what this block says:", "", "   ```", "   rows", "   ```"]


@pytest.mark.parametrize("text", ["Write:\n```\nrows", "Write:\n````\nrows\n```", "Write:\n~~~\nrows\n```"])
def test_a_fence_that_never_closes_is_refused(sample, text):
    sample.task["steps"][0]["text"] = text
    with pytest.raises(ValueError, match=rf"{TASK}, step 1, `text`: the fence `.+` never closes"):
        render_2(sample)


@pytest.mark.parametrize("text", ["Do:\n\n- ```bash\n  ls\n  ```\n- next", "Do:\n\n1. - ~~~\n     ls\n     ~~~", "```python -m x``` runs first.", "Do:\n```a``` and ```b```\nthen stop"])
def test_a_fence_in_a_list_and_a_code_span_are_no_open_fence(sample, text):
    sample.task["steps"][0]["text"] = text
    lines = step_of(sample, 1).split("\n")
    assert lines[0] == f"1. {text.split(chr(10))[0]}"
    assert [line.removeprefix("   ") for line in lines[1:text.count("\n") + 1]] == text.split("\n")[1:]


def test_a_step_without_a_text_is_refused(sample):
    del sample.task["steps"][1]["text"]
    with pytest.raises(ValueError, match=rf"{TASK}, step 2, `text`: the step says nothing"):
        render_2(sample)


def test_a_text_shows_the_value_of_a_fact(sample):
    assert step_of(sample, 1, REPORT).startswith("1. Write the report with 40 rows at most.")


def test_step_10_indents_its_lines_by_four(sample):
    sample.task["steps"] += [{"text": "Read on.\nThen stop.", "if_fails": "Stop."} for _n in range(8)]
    assert step_of(sample, 10).split("\n")[:4] == ["10. Read on.", "    Then stop.", "", "    - **If it fails:** try 3 more times, then BLOCKED. Stop."]


def test_the_long_text_of_step_3_stands_behind_its_lines(sample):
    sample.task["steps"].append({"text": "Clean up.", "if_fails": "Stop."})
    files = with_body(sample, {"step 3": "Remove these:\n\n1. one\n\n```\n## x\n```", "step 1": " "})
    assert block_of(files[PARSE], 3).split("\n") == [
        "3. Clean up.", "   - **If it fails:** try 3 more times, then BLOCKED. Stop.", "", "   Remove these:", "", "   1. one", "", "   ```", "   ## x", "   ```"]
    assert "Remove these" not in files[INDEX]


@pytest.mark.parametrize("name", ["step 3", "step 0", "step 01"])
def test_a_long_text_for_a_step_that_the_task_lacks_is_refused(sample, name):
    with pytest.raises(ValueError, match=rf"{TASK}: the bodies file holds a text for `{name}`"):
        with_body(sample, {name: "More."})


# ---- the documents that keep the markers of the author

def test_a_task_without_steps_keeps_the_markers_of_the_author(sample):
    del sample.index["steps"]
    assert "1. <!-- FILL: {Step 1 - specific action} -->" in pair_in(render_2(sample)[1][INDEX])


def test_a_plan_of_version_1_keeps_the_markers_of_the_author():
    files = sp.render_all(make_spec(), TEMPLATES, bodies={"S01-01-01": {"fills": {("step 9", None): "More."}, "sections": {}}})[0]
    assert files == sp.render_all(make_spec(), TEMPLATES)[0]
    assert not any("A step with no `If it fails:` line" in text for text in files.values())
