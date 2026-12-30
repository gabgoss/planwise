"""Tests for scripts/plan_output_rules.py: who writes, checks and reads each output, and which commands write or spend."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import AT, REPORT, _lints, _one, _read, _write

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
INDEX, LATE = "sprint[0].session[0].task[1]", "sprint[0].session[1].task[0]"
IF_FAILS = "Keep the files and report the failing command"


def _adds(sample, path, k=0, action="create", **fields):
    """The sample in which a task of the first session has one more output."""
    sample.spec["sprints"][0]["sessions"][0]["tasks"][k]["outputs"].append({"path": path, "action": action})
    sample.files["S01-01"]["tasks"][k]["outputs"].append({"path": path, "adds_bytes": "9 lines", **fields})


def _runs(sample, *commands, step=0, **more):
    sample.report["steps"][step].update(runs=[{"command": command, **more} for command in commands], if_fails=IF_FAILS)
    sample.report["outputs"][0]["holds"][0]["from"] = "step 1: docs/parse-notes.md"


def _only(errors, word):
    return [error for error in errors if word in error]


def test_the_correct_plan_passes_each_rule(sample):
    assert sample.errors() == [] and _lints(sample) == []


# ---- the step that writes each output

def test_a_part_from_a_read_that_its_step_does_not_have_is_refused(sample):
    sample.task["outputs"][1]["holds"].append({"name": "## Risks", "from": "step 1: risks.md", "criterion": "C2"})
    _one(_only(_lints(sample), "'from'"), f"{AT}.outputs[1].holds[1]: 'from' must name the read or the command of step 1")
    assert sample.errors() == [], "the lint refuses it already, so there is no second error"


@pytest.mark.parametrize(("named", "held", "ok"), [
    ("ides.md", "docs/guides.md", False), ("docs/guide", "docs/guides.md", False), ("rows.md", "docs/all-rows.md", False),
    ("guides.md", "docs/guides.md", True), ("docs/guides.md ## Ledger", "docs/guides.md", True), ("`docs/guides.md`", "docs/guides.md", True), ("./docs/guides.md", "docs/guides.md", True)])
def test_the_name_of_a_read_is_a_whole_path(sample, named, held, ok):
    _write(sample.root, held)
    sample.task["steps"][0]["reads"].append(_read(held))
    sample.task["outputs"][1]["holds"][0]["from"] = f"step 1: {named}"
    if ok:
        assert sample.errors() == [] and _lints(sample) == []
    else:
        errors = [*sample.errors(), *_only(_lints(sample), "'from'")]
        assert errors and all(f"{AT}.outputs[1].holds[0]: 'from'" in error for error in errors)


@pytest.mark.parametrize(("named", "ok"), [
    ("wc -l docs/parse-notes.md", True), ("`wc -l docs/parse-notes.md`", True), ("wc -l", True), ("wc", True), ("c -l docs", False), ("wc -c docs/parse-notes.md", False)])
def test_the_name_of_a_command_is_made_of_its_whole_words(sample, named, ok):
    _runs(sample, "wc -l docs/parse-notes.md")
    sample.report["steps"][0]["reads"] = []
    sample.report["outputs"][0]["holds"][0]["from"] = f"step 1: {named}"
    errors = list(dict.fromkeys([*sample.errors(), *_only(_lints(sample), "'from'")]))
    assert errors == [] if ok else f"{LATE}.outputs[0].holds[0]: 'from'" in errors[0]


def test_a_part_without_a_source_beside_several_ones_and_one_of_an_unknown_step_are_refused_by_the_lint(sample):
    sample.task["steps"][0]["reads"].append(_read("docs/index-notes.md"))
    _one(_only(_lints(sample), "'from'"), "'from' must name the read or the command of step 1")
    sample.task["outputs"][1]["holds"][0]["from"] = "step 9"
    _one(_only(_lints(sample), "'from'"), "with a step from 1 to 2")


def test_an_output_with_no_step_is_refused(sample):
    _adds(sample, "docs/extra.md")
    sample.task["criteria"][1]["checks"][0]["proves"] = ["docs/extra.md"]
    _one(sample.errors(), f"{AT}.outputs[2]: no step writes docs/extra.md", "`made_by`")


@pytest.mark.parametrize(("made_by", "ok"), [
    ("python tools/list.py --out docs/rows.md", True), ("python  tools/list.py   --out docs/rows.md", True), ("python tools/list.py", False),
    ("python tools/list.py --out docs/other.md", False)])
def test_the_command_of_an_output_stands_in_the_runs_of_a_step(sample, made_by, ok):
    _write(sample.root, "tools/list.py")
    _adds(sample, "docs/rows.md", made_by=made_by, holds=[{"name": "## Rows", "from": "step 2", "criterion": "C2"}])
    sample.task["steps"][1]["runs"] = [{"command": "cd . && python tools/list.py --out docs/rows.md"}]
    sample.task["criteria"][1]["checks"][0]["proves"] = ["docs/rows.md"]
    if ok:
        assert sample.errors() == []
    else:
        _one(sample.errors(), f"{AT}.outputs[2]: 'made_by' is `{made_by}`, which stands in `runs` of no step")


def test_the_redirect_belongs_to_the_command_of_an_output(sample):
    _adds(sample, "docs/rows.md", made_by="sort docs/orchard-guide.md > docs/rows.md", holds=[{"name": "## Rows", "from": "step 2", "criterion": "C2"}])
    sample.task["criteria"][1]["checks"][0]["proves"] = ["docs/rows.md"]
    sample.task["steps"][1]["runs"] = [{"command": "sort docs/orchard-guide.md > docs/parse-notes.md"}]
    _one(sample.errors(), "'made_by' is")
    sample.task["steps"][1]["runs"] = [{"command": "sort docs/orchard-guide.md > docs/rows.md"}]
    assert sample.errors() == []


def test_a_step_that_reads_what_a_later_step_makes_is_refused(sample):
    sample.task["steps"][1]["reads"] = [_read("docs/parse-notes.md")]
    assert sample.errors() == []
    del sample.task["steps"][1]["reads"]
    sample.task["steps"].insert(0, {"number": 1, "text": "Look at the notes.", "reads": [_read("docs/parse-notes.md", part="## Row Format")]})
    sample.task["steps"][1]["number"] = sample.task["changes"][0]["step"] = 2
    sample.task["outputs"][1]["holds"][0]["from"] = "step 2"
    _one(sample.errors(), f"{AT}.steps[0].reads[0]: 'path' is docs/parse-notes.md, which step 2 makes later")


def test_a_step_can_read_the_part_that_stands_already_and_the_old_text_of_an_edit(sample):
    sample.task["steps"][1]["reads"] = [_read("docs/orchard-guide.md"), _read("docs/parse-notes.md", part="## Row Format")]
    sample.task["outputs"][1]["holds"].append({"name": "## Sizes", "from": "step 2: docs/orchard-guide.md", "criterion": "C2"})
    assert sample.errors() == []
    sample.task["steps"][0]["reads"].append(_read("docs/parse-notes.md", part="## Sizes"))
    sample.task["outputs"][1]["holds"][0]["from"] = "step 1: docs/orchard-guide.md"
    _one(sample.errors(), "which step 2 makes later")
    sample.task["steps"][0]["reads"].pop()
    sample.index["steps"].append({"number": 2, "text": "Add the order.", "reads": [_read("docs/index-notes.md")]})
    sample.index["outputs"][0]["holds"][0]["from"], sample.index["changes"][0]["step"] = "step 2", 2
    assert sample.errors() == [], "step 1 reads the text that the file has today"


# ---- the check that reads each output

def _second_note(sample, **check):
    """The last task writes two notes, and its only check searches the first one."""
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": "Outputs/sizes.md", "action": "create"})
    sample.report["outputs"].append({"path": "Outputs/sizes.md", "adds_bytes": "9 lines", "holds": [{"name": "## Sizes", "from": "step 1"}]})
    sample.report["answers"] = [{"ask": "who-reads", "about": f"outputs[{k}]", "answer": "The owner of the ledger"} for k in (0, 1)]
    sample.report["criteria"][0]["checks"][0].update(check)


def test_a_file_that_no_check_reads_is_refused_with_its_name_and_the_check(sample):
    _second_note(sample)
    _one(sample.errors(), f"{LATE}.outputs[1]: no check of C1 reads Outputs/sizes.md, which holds ## Sizes. C1.1 does not name it", '`proves`, such as ["Outputs/sizes.md"]')


@pytest.mark.parametrize(("check", "ok"), [
    ({"command": "grep -c '^## Rows' Outputs/report.md Outputs/sizes.md"}, True), ({"command": "grep -rc '^## Rows' Outputs"}, True),
    ({"command": "grep -c '^## Rows' Outputs/*.md"}, True), ({"proves": ["Outputs/sizes.md"]}, True), ({"proves": ["## Sizes"]}, True),
    ({"proves": ["Outputs/sizes.md ## Sizes"]}, True), ({"command": "cd Outputs && cat report.md sizes.md | grep -c '^## Rows'"}, True),
    ({"command": "rg -c '^## Rows'"}, True), ({"command": "git grep -c '^## Rows'"}, True), ({"command": "grep -c '^## Rows' < Outputs/sizes.md", "proves": ["Outputs/report.md"]}, True),
    ({"command": "test \"$(grep -c '^## Rows' Outputs/sizes.md)\" = 1", "proves": ["Outputs/report.md"]}, True),
    ({"command": "grep -c 'Outputs/sizes.md' Outputs/report.md"}, False), ({"command": "grep -c -e sizes.md Outputs/report.md"}, False),
    ({"command": "sed -n '/sizes.md/p' Outputs/report.md"}, False), ({"command": "cat Outputs/report.md | grep -c '^## Rows'"}, False),
    ({"command": "test \"$(grep -c 'sizes.md' Outputs/report.md)\" = 1"}, False), ({"command": "grep -c '^## Rows' Outputs/report.md Outputs/all-sizes.md"}, False),
    ({"command": "./Outputs/sizes.md", "proves": ["Outputs/report.md"]}, True), ({"command": "./other/sizes.md", "proves": ["Outputs/report.md"]}, False),
    ({"proves": ["Outputs/report.md ## Sizes"]}, False), ({"proves": ["Outputs/report.md"]}, False), ({"reads": ["Outputs/sizes.md"]}, False)])
def test_a_check_reads_what_its_command_names_or_what_proves_lists(sample, check, ok):
    _second_note(sample, **check)
    errors = _only(sample.errors(), ": no check of ")
    assert errors == [] if ok else len(errors) == 1 and "Outputs/sizes.md" in errors[0]


def test_a_method_reads_the_files_in_its_reads(sample):
    check = sample.index["criteria"][0]["checks"][0]
    check["reads"] = ["docs/orchard-guide.md"]
    _one(sample.errors(), f"{INDEX}.outputs[0]: no check of C1 reads docs/index-notes.md")
    check["reads"] = ["docs/index-notes.md"]
    assert sample.errors() == []


def test_a_check_that_proves_one_part_says_nothing_about_another_one(sample):
    out, check = sample.report["outputs"][0], sample.report["criteria"][0]["checks"][0]
    _write(sample.root, "tools/look.py")
    out["holds"] += [{"name": "## Rows by Year", "from": "step 1"}]
    check.update(command="python tools/look.py", proves=["Outputs/report.md ## Rows by Year"])
    _one(sample.errors(), "reads Outputs/report.md, which holds ## Rows.")
    check["proves"] = ["Outputs/report.md ## Rows"]
    _one(sample.errors(), "reads Outputs/report.md, which holds ## Rows by Year.")
    check["proves"] = ["Outputs/report.md"]
    assert sample.errors() == []


def test_the_check_belongs_to_the_criterion_of_the_part_and_of_the_change(sample):
    sample.task["outputs"][1]["holds"][0]["criterion"] = "C1"
    _one(sample.errors(), f"{AT}.outputs[1]: no check of C1 reads docs/parse-notes.md, which holds ## Row Format")
    sample.task["outputs"][1]["holds"][0]["criterion"] = "C2"
    sample.task["changes"][0]["criterion"] = "C2"
    errors = sample.errors()
    assert len(_only(errors, f"{AT}.outputs[0]: no check of C2 reads src/orchard/parse.py, which holds parse_rows. C2.1 does not name it")) == 1, errors


def test_each_path_in_the_items_of_a_criterion_is_read(sample):
    criterion = sample.report["criteria"][0]
    criterion["items"] = ["docs/orchard-guide.md", "module.load", "and/or", "Rows"]
    _one(sample.errors(), f"{LATE}.criteria[0]: 'items' holds docs/orchard-guide.md, and no check of the criterion reads it. C1.1 must name the file")
    criterion["checks"].append({"command": "ls docs", "expect": ["exit 0"], "fails_on": "today", "proves": ["Outputs/report.md"]})
    assert sample.errors() == []


def test_a_generated_file_is_read_by_the_check_of_its_entry(sample):
    _write(sample.root, "docs/table.md", "tools/table.py")
    entry = {"from": ["docs/parse-notes.md"], "writes": ["docs/table.md"], "command": "python tools/table.py", "check": "python tools/table.py --check"}
    assert sample.errors(config={"repos": [{"path": ".", "generated": [entry]}]}) == []
    del entry["check"]
    _one(sample.errors(config={"repos": [{"path": ".", "generated": [entry]}]}), f"{AT}.outputs[2]: no check reads docs/table.md. C1.1, C2.1 do not name it")


# ---- the proof of a code change

def _code_checks(sample, *commands, **criterion):
    sample.task["criteria"][0].update(criterion, checks=[
        {"command": command, "expect": ["exit 0"], "fails_on": "today", "proves": ["src/orchard/parse.py"]} for command in commands])


SEARCH = "grep -c 'def parse_rows' src/orchard/parse.py"


def test_a_function_that_only_a_search_proves_is_refused(sample):
    _code_checks(sample, SEARCH)
    _one(_only(_lints(sample), "static_because"), f"{AT}.outputs[0]: no check runs src/orchard/parse.py")
    assert _only(sample.errors(), "static_because") == [], "the lint refuses it already, so there is no second error"


def _other_run(sample):
    """Another criterion runs the module, so only the criterion of the change lacks a run."""
    sample.task["outputs"][1]["holds"][0]["criterion"] = "C2"
    sample.task["criteria"][1]["checks"].append({"command": "python -m pytest tests/test_parse.py", "expect": ["exit 0"], "fails_on": "today", "proves": ["src/orchard/parse.py"]})


@pytest.mark.parametrize(("commands", "ok"), [
    ([SEARCH], False), ([SEARCH, "cat src/orchard/parse.py | wc -l"], False), (["git grep -c parse_rows -- src/orchard/parse.py"], False), ([f"test \"$({SEARCH})\" = 1"], False),
    ([SEARCH, "python -m pytest tests/test_parse.py"], True), (["python -c 'import orchard.parse'"], True), ([f"{SEARCH} && python -m pytest tests/test_parse.py"], True),
    (["test ! -e src/orchard/parse.py"], True)])
def test_the_criterion_of_a_code_change_owes_a_check_that_is_no_search(sample, commands, ok):
    _code_checks(sample, *commands)
    _other_run(sample)
    errors = _only(sample.errors(), "static_because")
    if ok:
        assert errors == []
    else:
        _one(errors, f"{AT}.criteria[0]: this criterion proves `parse_rows` in src/orchard/parse.py")
    _code_checks(sample, *commands, static_because="No interpreter stands on this machine")
    assert _only(sample.errors(), "static_because") == []


def test_a_method_runs_no_code_and_a_text_needs_no_run(sample):
    _other_run(sample)
    sample.task["criteria"][0]["checks"] = [{"method": "Read the function", "reads": ["src/orchard/parse.py"], "expect": ["seen \"a loop\""], "fails_on": "today"}]
    _one(_only(sample.errors(), "static_because"), f"{AT}.criteria[0]")
    assert not _only(sample.errors(), INDEX), "the notes of the second task are no code"


def test_a_code_file_that_no_ending_marks_as_a_script_owes_a_run_too(sample):
    path = "src/orchard/rows.go"
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]["path"] = sample.task["outputs"][0]["path"] = path
    sample.task["changes"][0]["home"] = [path]
    sample.task["criteria"][0]["checks"][0].update(command=f"grep -c 'func parse' {path}", proves=[path])
    _one(_only(sample.errors(), "static_because"), f"{AT}.criteria[0]: this criterion proves `parse_rows` in {path}")


# ---- the commands that write or spend

def test_a_copy_to_a_path_that_no_field_names_is_refused(sample):
    _runs(sample, "cp Outputs/report.md ../other/report.md")
    _one(sample.errors(), f"{LATE}.steps[0].runs[0]: the command writes ../other/report.md, which stands in no `outputs`, `takes` or `effects`", "`scratch` in `takes`")
    sample.report["effects"] = [{"step": 1, "kind": "outside write", "target": "../other/report.md", "approval": "G1"}]
    assert not _only(sample.errors(), "the command writes")


@pytest.mark.parametrize(("command", "lost"), [
    ("wc -l docs/orchard-guide.md > docs/count.txt", "writes docs/count.txt"), ("wc -l docs/orchard-guide.md >> docs/count.txt", "writes docs/count.txt"),
    ("ls docs | tee docs/count.txt", "writes docs/count.txt"), ("rm docs/orchard-guide.md", "removes docs/orchard-guide.md"), ("rm -r docs", "removes docs"),
    ("git rm docs/orchard-guide.md", "removes docs/orchard-guide.md"), ("find docs -name '*.tmp' -delete", "removes docs"), ("find docs -name '*.tmp' -exec rm {} \\;", "removes docs"),
    ("find Outputs/report.md docs -name '*.tmp' -exec rm -f {} +", "removes docs"),
    ("mv docs/orchard-guide.md Outputs/report.md", "removes docs/orchard-guide.md"), ("cp Outputs/report.md docs/", "writes docs/report.md"), ("cp Outputs/report.md docs", "writes docs/report.md"),
    ("cp -t docs Outputs/report.md", "writes docs/report.md"), ("cp Outputs/report.md docs/orchard-guide.md docs", "writes docs/report.md, docs/orchard-guide.md"),
    ("cd docs && rm index-notes.md", "removes docs/index-notes.md"), ("rm Outputs/*.md", "removes Outputs/*.md"), ("bash -c 'rm docs/orchard-guide.md'", "removes docs/orchard-guide.md"),
    ("rm Outputs/report.md docs/orchard-guide.md", "removes docs/orchard-guide.md"), ("truncate -s 0 docs/orchard-guide.md", "removes docs/orchard-guide.md"),
    ("cp docs/orchard-guide.md Outputs/report.md", None), ("cp docs/orchard-guide.md Outputs", "writes Outputs/orchard-guide.md"), ("cp docs/x/report.md Outputs/", None),
    ("wc -l docs/orchard-guide.md > Outputs/report.md", None), ("wc -l docs/orchard-guide.md 2>&1", None), ("wc -l docs/orchard-guide.md > /dev/null 2>&1", None),
    ("grep -c 'rm docs/a.md' docs/orchard-guide.md", None), ("grep -c '>' docs/orchard-guide.md", None), ("find docs -name '*.md'", None), ("git rm --cached docs/orchard-guide.md", None),
    ("wc -l docs/orchard-guide.md | tee Outputs/report.md", None), ("wc -l docs/orchard-guide.md | tee /dev/stderr", None), ("sort < docs/orchard-guide.md", None)])
def test_each_write_of_a_command_needs_an_entry(sample, command, lost):
    _runs(sample, command)
    errors = [error for error in _only(sample.errors(), "the command ") if "the command reads" not in error]
    if lost:
        _one(errors, f"the command {lost}, which stands in no `outputs`")
    else:
        assert errors == []


@pytest.mark.parametrize(("command", "lost"), [
    ("python tools/gen.py > 'src/app/[id]/page.py'", None), ("cp docs/orchard-guide.md 'src/app/[id]/page.py'", None), ("rm 'src/app/[id]/page.py'", None),
    ("python tools/gen.py > 'src/app/[slug]/page.py'", "writes src/app/[slug]/page.py"), ("python tools/gen.py > 'src/app/[id]/rows.py'", "writes src/app/[id]/rows.py"),
    ("rm src/app/*/page.py", "removes src/app/*/page.py")])
def test_a_path_with_brackets_is_the_output_of_that_name(sample, command, lost):
    _write(sample.root, "tools/gen.py")
    _adds(sample, "src/app/[id]/page.py")
    sample.task["steps"][0].update(runs=[{"command": command}], if_fails=IF_FAILS)
    errors = _only(sample.errors(), "which stands in no `outputs`")
    if lost:
        _one(errors, f"{AT}.steps[0].runs[0]: the command {lost}, which stands in no `outputs`")
    else:
        assert errors == []


def test_powershell_writes_are_read_too(sample):
    _runs(sample, "Copy-Item -Path Outputs/report.md -Destination docs/copy.md -Force", shell="powershell")
    _one(sample.errors(), "the command writes docs/copy.md,")
    _runs(sample, "Remove-Item docs/orchard-guide.md -ErrorAction Stop", shell="powershell")
    _one(sample.errors(), "the command removes docs/orchard-guide.md,")
    _runs(sample, "Get-Content docs/orchard-guide.md | Set-Content -Encoding utf8 Outputs/report.md", shell="powershell")
    assert sample.errors() == []


def test_a_write_into_a_scratch_folder_of_the_task_passes(sample):
    _runs(sample, "cp Outputs/report.md work/rows/report.md", "rm -r work/rows")
    assert len(_only(sample.errors(), "the command ")) == 2
    sample.report["takes"] = [{"kind": "scratch", "name": "work/rows"}]
    assert sample.errors() == []
    _runs(sample, "cp Outputs/report.md work/rows-2/report.md", "rm -r work")
    assert len(_only(sample.errors(), "the command ")) == 2, "a longer name and the folder above are other folders"


def test_a_check_and_a_path_in_a_variable(sample):
    sample.report["criteria"][0]["checks"][0]["command"] = "grep -c '^## Rows' Outputs/report.md > docs/count.txt"
    _one(sample.errors(), f"{LATE}.criteria[0].checks[0]: the command writes docs/count.txt")
    sample.report["criteria"][0]["checks"][0]["command"] = "OUT=docs; grep -c '^## Rows' Outputs/report.md > \"$OUT/count.txt\""
    notes = []
    assert sample.errors(notes) == []
    assert len(_only(notes, "nobody can tell which path this is")) == 1
    _runs(sample, "find docs -name '*.tmp' | xargs rm -f")
    assert sample.errors(notes) == []
    assert len(_only(notes, f"{LATE}.steps[0].runs[0]: the command removes")) == 1


PAID = {"repos": [{"path": ".", "paid": ["tools/ask_rows.py", "askbot"]}]}
RUN = "python tools/ask_rows.py --all"


def _spends(sample, *before, kind="paid", rehearsal="python tools/ask_rows.py --dry-run"):
    """The last task rehearses in step 1 and spends in step 2."""
    _write(sample.root, "tools/ask_rows.py")
    sample.report["steps"] = [{**sample.report["steps"][0], "runs": [{"command": rehearsal}], "if_fails": IF_FAILS},
                              {"number": 2, "text": "Ask for the rows.", "runs": [{"command": RUN}], "if_fails": IF_FAILS}]
    sample.report["outputs"][0]["holds"][0]["from"] = "step 1: docs/parse-notes.md"
    sample.report["effects"] = [{"step": 2, "kind": kind, "target": "the service of the rows", "approval": "G1", "cost_expected": "2 USD", "before": list(before)}]
    return _only(sample.errors(config=PAID), "the command starts")


def test_a_paid_run_needs_an_effect_and_a_rehearsal_its_entry(sample):
    assert _spends(sample, "rehearsal: step 1, one row") == []
    _one(_spends(sample, "rehearsal: none, no free mode"), f"{LATE}.steps[0].runs[0]: the command starts tools/ask_rows.py", "step 1 has no effect of the kind paid or live")
    _one(_spends(sample, "rehearsal: step 1", kind="run once"), "steps[1].runs[0]", "step 2 has no effect of the kind paid or live")
    assert _spends(sample, "rehearsal: step 1", kind="live") == []


def test_a_rehearsal_with_the_text_of_the_run_is_refused(sample):
    _one(_spends(sample, "rehearsal: step 1", rehearsal="python  tools/ask_rows.py  '--all'"), "steps[0].runs[0]", "this rehearsal has the text of the paid run itself")


def test_a_rehearsal_can_stand_in_an_earlier_task(sample):
    _spends(sample, "rehearsal: QZX-S01-01-01, one row", rehearsal="wc -l docs/orchard-guide.md")
    sample.task["steps"][1]["runs"] = [{"command": "python tools/ask_rows.py --dry-run"}]
    assert _only(sample.errors(config=PAID), "the command starts") == []
    sample.report["effects"][0]["before"] = ["rehearsal: QZX-S01-01-02, one row"]
    _one(_only(sample.errors(config=PAID), "the command starts"), f"{AT}.steps[1].runs[0]")


@pytest.mark.parametrize(("command", "starts"), [
    ("python tools/ask_rows.py", True), ("python -B -W error tools/ask_rows.py --help", True), ("./tools/ask_rows.py", True), ("cd tools && python ask_rows.py", True), ("uv run tools/ask_rows.py", True),
    ("python -m tools.ask_rows", True), ("askbot -p rows", True), ("/usr/bin/askbot -p rows", True), ("askbot.exe -p rows", True), ("echo rows | askbot", True), ("env A=1 askbot", True),
    ("bash -c 'askbot -p rows'", True), ("timeout 60 askbot -p rows", True), ("wc -l \"$(askbot -p rows)\"", True),
    ("python -m ruff check tools/ask_rows.py", False), ("ruff check tools/ask_rows.py", False), ("grep -c askbot tools/ask_rows.py", False), ("sha256sum tools/ask_rows.py", False),
    ("python -m py_compile tools/ask_rows.py", False), ("python -m pytest tests/test_ask_rows.py", False), ("askbot-lint tools/ask_rows.py", False), ("python tools/ask_rows.py.old", False),
    ("python other/tools/ask_rows.py", False), ("other/tools/ask_rows.py", False), ("bash -n askbot", False), ("which askbot", False)])
def test_a_check_must_not_start_a_paid_program(sample, command, starts):
    _write(sample.root, "tools/ask_rows.py")
    sample.report["criteria"][0]["checks"].append({"command": command, "expect": ["exit 0"], "fails_on": "today", "proves": ["Outputs/report.md"]})
    errors = _only(sample.errors(config=PAID), "the command starts")
    if starts:
        _one(errors, f"{LATE}.criteria[0].checks[1]: the command starts ", "a check must not spend. Type the command in `runs` of a step")
    else:
        assert errors == []


def test_a_step_of_a_wrong_type_ends_in_no_traceback(sample):
    _runs(sample, RUN)
    sample.report["effects"] = [{"kind": "paid", "step": [1]}]
    _write(sample.root, "tools/ask_rows.py")
    _one(_only(sample.errors(config=PAID), "the command starts"), "step 1 has no effect of the kind paid or live")


def test_the_words_behind_a_paid_program_count_when_the_config_names_them(sample):
    config = {"repos": [{"path": ".", "paid": ["askbot send"]}]}
    _runs(sample, "askbot send rows")
    _one(_only(sample.errors(config=config), "the command starts"), "the command starts askbot send")
    _runs(sample, "askbot list")
    assert sample.errors(config=config) == []


@pytest.mark.parametrize(("paid", "command", "starts"), [
    ("askbot -p", "askbot -p x", True), ("askbot -p", "askbot --model x -p y", True), ("askbot -p", "askbot --output-format json -p x", True), ("askbot -p", "askbot x -p", True),
    ("askbot -p", "askbot -p=x", True), ("askbot -p", "askbot -cp x", True), ("askbot -p", "askbot --title -p", True),
    ("askbot -p", "askbot --version", False), ("askbot -p", "askbot --print-config", False), ("askbot -p", "askbot p", False),
    ("askbot --model big", "askbot -v --model big x", True), ("askbot --model big", "askbot --model=big x", True), ("askbot --model big", "askbot --model small big", False),
    ("askbot send", "askbot --profile a send rows", True), ("askbot send", "askbot --profile=a send rows", True), ("askbot send", "askbot list send", False),
    ("askbot send --live", "askbot send rows --live", True), ("askbot send --live", "askbot send rows", False),
    ("tools/ask_rows.py --all", "python -B tools/ask_rows.py --limit 3 --all", True), ("tools/ask_rows.py --all", "python tools/ask_rows.py --limit 3", False)])
def test_the_options_of_a_paid_entry_count_at_any_place(sample, paid, command, starts):
    _write(sample.root, "tools/ask_rows.py")
    _runs(sample, command)
    errors = _only(sample.errors(config={"repos": [{"path": ".", "paid": [paid]}]}), "the command starts")
    if starts:
        _one(errors, f"the command starts {paid}, which `paid` of the config names")
    else:
        assert errors == []


ASKS = {"repos": [{"path": ".", "paid": ["claude -p", "tools/ask_rows.py"]}]}


@pytest.mark.parametrize(("said", "shell", "command"), [
    *(("owed", "powershell", command) for command in (
        "$x = claude -p x", "$x=claude -p x", "[string]$x = claude -p x", "$a = $b = claude -p x", "$env:OUT = claude -p x", "& 'C:/x/claude.cmd' -p x",
        "Start-Process claude -ArgumentList '-p','x'", "Start-Process -FilePath claude.cmd -Wait -ArgumentList '-p x'", "saps claude '-p', 'x'",
        "$p = Start-Process claude -PassThru -ArgumentList '-p', 'x'", "Start-Process cmd -ArgumentList '/c claude -p x'",
        "Start-Process powershell -ArgumentList '-Command','claude -p x'", "Invoke-Expression \"claude -p x\"", "iex 'claude -p x'", "Invoke-Expression -Command 'claude -p x'",
        "$x = iex 'claude -p x'", "Start-Job { claude -p x }", "1..3 | % {claude -p $_}", "try { claude -p x } catch { }", "$x = python tools/ask_rows.py")),
    *(("owed", "bash", command) for command in (
        "claude -p x", "setsid claude -p x", "setsid -w claude -p x", "stdbuf -oL claude -p x", "stdbuf -o L claude -p x", "winpty claude -p x", "cmd /c claude -p x",
        "cmd //c \"claude -p x\"", "cmd.exe /d /c claude -p x", "claude.cmd -p x", "claude.exe -p x", "Claude.CMD -p x", "start claude -p x", "cmd /c start \"\" /wait claude -p x",
        "nohup setsid claude -p x &", "setsid python tools/ask_rows.py", "npx.cmd claude -p x",
        "yarn claude -p x", "pnpm claude -p x", "npm x claude -p x", "npm x --yes -p tools -- claude@latest -p x", "yarn run claude -p x", "yarn.cmd claude -p x", "yarn -s claude -p x",
        "pnpm --dir web claude -p x", "npm exec claude -p x")),
    *(("note", "powershell", command) for command in (
        "Start-Process claude -ArgumentList @('-p','x')", "$a = '-p','x'; claude @a", "'claude -p x' | iex", "$c = 'claude -p x'; iex $c")),
    *(("note", "bash", command) for command in (
        "ssh box claude -p x", "wsl claude -p x", "python -c \"import subprocess; subprocess.run(['claude', '-p', 'x'])\"", "X='claude -p x'; $X", "A='-p x'; claude $A",
        "echo 'claude -p x' | bash", "coverage run tools/ask_rows.py", "docker run box claude -p x", "taskset 1 claude -p x", "gh extension exec claude -p x", "npm run claude -- -p x", "yarn workspace web claude -p x",
        "brew bundle exec claude -p x", "tar -cf a.tar docs --to-command 'claude -p x'", "awk 'BEGIN { system(\"claude -p x\") }'")),
    *(("free", "powershell", command) for command in (
        "$x = Get-Content tools/ask_rows.py", "Get-Command claude", "Select-String -Pattern 'claude -p' -Path docs/orchard-guide.md", "Start-Process notepad", "iex 'ls docs'",
        "Write-Output 'claude -p x'")),
    *(("free", "bash", command) for command in (
        "ruff check tools/ask_rows.py", "python -m ruff check tools/ask_rows.py", "uv run ruff check tools/ask_rows.py", "setsid ruff check tools/ask_rows.py", "grep -c x tools/ask_rows.py",
        "grep -c 'claude -p' docs/orchard-guide.md", "echo 'claude -p x'", "which claude", "claude --version", "claude.cmd --version", "git log --grep 'claude -p'",
        "python -m py_compile tools/ask_rows.py", "bash -n tools/ask_rows.py", "sha256sum tools/ask_rows.py", "wc -l tools/ask_rows.py | cat", "setsid ls docs", "claude-lint -p x",
        "cat tools/ask_rows.py | bash -n", "pip install claude -p x", "npm install claude -p x", "yarn add claude -p x", "yarn global add claude -p x", "pnpm --dir web remove claude -p x", "npm view claude -p",
        "gh search code 'claude -p'", "gh extension install claude -p x", "brew info claude -p", "npm --version", "pnpm -F web add claude -p x", "npm -w web install claude -p x", "yarn outdated claude -p", "tar -cf docs.tar docs"))])
def test_a_start_of_a_paid_program_owes_an_effect_and_words_that_may_start_it_a_note(sample, said, shell, command):
    _write(sample.root, "tools/ask_rows.py")
    _runs(sample, command, shell=shell)
    notes = []
    errors, told = _only(sample.errors(notes, config=ASKS), "the command starts"), _only(notes, "nobody can tell whether it starts")
    assert (len(errors), len(dict.fromkeys(told))) == {"owed": (1, 0), "note": (0, 1), "free": (0, 0)}[said], (errors, told)


def test_an_entry_that_names_a_script_of_a_package_manager_keeps_its_words(sample):
    for command, count in (("yarn deploy --all", 1), ("yarn test", 0), ("deploy", 0)):
        _runs(sample, command)
        assert len(_only(sample.errors(config={"repos": [{"path": ".", "paid": ["yarn deploy"]}]}), "the command starts")) == count


def test_an_effect_of_the_step_answers_the_note_and_a_check_gets_one(sample):
    _runs(sample, "ssh box claude -p x")
    sample.report["effects"] = [{"step": 1, "kind": "live", "target": "the service of the rows", "approval": "G1"}]
    notes = []
    sample.errors(notes, config=ASKS)
    assert _only(notes, "nobody can tell whether it starts") == []
    sample.report["criteria"][0]["checks"][0]["command"] = "ssh box claude -p Outputs/report.md"
    sample.errors(notes, config=ASKS)
    assert f"{LATE}.criteria[0].checks[0]: the command holds the words of claude -p" in _only(notes, "nobody can tell whether it starts")[0]


@pytest.mark.parametrize(("paid", "command"), [("claude.cmd -p", "claude -p x"), ("claude.cmd -p", "C:/x/claude.cmd -p x"), ("source", "wc -l docs/orchard-guide.md")])
def test_an_entry_with_the_ending_of_a_windows_program_names_the_program(sample, paid, command):
    _runs(sample, command)
    errors = _only(sample.errors(config={"repos": [{"path": ".", "paid": [paid]}]}), "the command starts")
    assert len(errors) == (paid != "source")


# ---- the lists of names in one word

@pytest.mark.parametrize(("command", "lost"), [
    ("cp docs/orchard-guide.md{,.bak}", ["writes docs/orchard-guide.md.bak"]), ("mv docs/orchard-guide.{md,txt}", ["writes docs/orchard-guide.txt", "removes docs/orchard-guide.md"]),
    ("rm docs/{a,b}.md", ["removes docs/a.md", "removes docs/b.md"]), ("rm docs/{a,{b,c}}.md", ["removes docs/a.md", "removes docs/b.md", "removes docs/c.md"]),
    ("rm docs/{1..3}.md", ["removes docs/1.md", "removes docs/2.md", "removes docs/3.md"]), ("rm docs/{08..10}.md", ["removes docs/08.md", "removes docs/09.md", "removes docs/10.md"]),
    ("rm docs/{c..a..2}.md", ["removes docs/c.md", "removes docs/a.md"]), ("rm docs/{x}.md", ["removes docs/{x}.md"]), ("rm docs/{a{b,c}}.md", ["removes docs/{ab}.md", "removes docs/{ac}.md"]),
    ("rm 'docs/{a,b}.md'", ["removes docs/{a,b}.md"]), ("rm docs/\"{a,b}\".md", ["removes docs/{a,b}.md"]), ("rm docs/{'a,b',c}.md", ["removes docs/a,b.md", "removes docs/c.md"]),
    ("rm docs/\\{a,b\\}.md", ["removes docs/{a,b}.md"]), ("rm docs/a,b.md", ["removes docs/a,b.md"]), ("tee docs/{a,b}.md", ["writes docs/a.md", "writes docs/b.md"]),
    ("cp docs/orchard-guide.md{,}", []), ("cp Outputs/report.md{,}", []), ("bash -c 'rm docs/{a,b}.md'", ["removes docs/a.md", "removes docs/b.md"])])
def test_a_brace_list_of_bash_stands_for_each_of_its_names(sample, command, lost):
    _runs(sample, command)
    told = [error.split("the command ")[1].split(", which stands")[0] for error in _only(sample.errors(), "the command ")]
    if command == "cp docs/orchard-guide.md{,}":
        lost = ["writes docs/orchard-guide.md"]
    assert told == lost


def test_a_variable_in_braces_is_no_list(sample):
    _runs(sample, "OUT=docs; rm ${OUT}/a.md ${OUT:-a,b}")
    notes = []
    assert sample.errors(notes) == []
    assert _only(notes, "removes ${OUT}/a.md,") and _only(notes, "removes ${OUT:-a,b},")


def test_a_brace_list_in_a_check_reads_each_file(sample):
    _second_note(sample, command="wc -l Outputs/{report,sizes}.md")
    assert _only(sample.errors(), ": no check of ") == []
    sample.report["criteria"][0]["checks"][0]["command"] = "wc -l 'Outputs/{report,sizes}.md'"
    assert _only(sample.errors(), ": no check of ")


@pytest.mark.parametrize(("command", "shell", "lost"), [
    ("Remove-Item -Recurse out1, out2", "powershell", []), ("Remove-Item out1,out2 -Recurse", "powershell", []), ("Remove-Item 'out1' ,'out2'", "powershell", []),
    ("Remove-Item -Path out1 , out2", "powershell", []), ("Remove-Item -Exclude docs, src out1, out2", "powershell", []), ("Remove-Item out1, docs/x.md", "powershell", ["docs/x.md"]),
    ("Remove-Item 'out1,out2'", "powershell", ["out1,out2"]), ("Remove-Item out1/{a,b}.md", "powershell", ["b}.md"]), ("rm out1, out2", "bash", ["out1,"]), ("rm out1,out2", "bash", ["out1,out2"])])
def test_a_comma_of_powershell_parts_two_paths(sample, command, shell, lost):
    sample.report["takes"] = [{"kind": "scratch", "name": "out1"}, {"kind": "scratch", "name": "out2"}]
    _runs(sample, command, shell=shell)
    assert [error.split("removes ")[1].split(", which stands")[0] for error in _only(sample.errors(), "the command removes")] == lost


def test_the_lists_of_powershell_name_what_a_command_copies_writes_and_reads(sample):
    _runs(sample, "Copy-Item docs/orchard-guide.md, docs/index-notes.md -Destination docs/old/", "Set-Content -Path docs/a.md, Outputs/report.md -Value 'x','y'", shell="powershell")
    errors = _only(sample.errors(), "the command writes")
    assert len(errors) == 2 and "docs/old/orchard-guide.md, docs/old/index-notes.md," in errors[0] and "writes docs/a.md," in errors[1]


def test_a_powershell_check_reads_each_member_of_its_list(sample):
    _second_note(sample, shell="powershell")
    check = sample.report["criteria"][0]["checks"][0]
    for command in ("Get-Content Outputs/report.md, Outputs/sizes.md", "cd Outputs; Get-Content report.md,sizes.md", "Select-String -Path Outputs/report.md, Outputs/sizes.md -Pattern '^## Rows'"):
        check["command"] = command
        assert _only(sample.errors(), ": no check of ") == []


# ---- the reader of each output

def test_a_file_below_outputs_that_nobody_names_is_refused(sample):
    del sample.report["answers"]
    _one(sample.errors(), f"{LATE}.outputs[0]: nobody reads Outputs/report.md. Name it in `reads`", "`who-reads`")


def _later(sample, **fields):
    """One more task behind the one that writes the report, with an output that is no file of `Outputs/`."""
    task = {**REPORT, "number": 2, "name": "SendRows", "outputs": [{"path": "docs/sent.md", "action": "create"}]}
    entry = {"number": 2, "outputs": [{"path": "docs/sent.md", "adds_bytes": "9 lines", "holds": [{"name": "## Rows", "from": "step 1"}]}],
             "steps": [{"number": 1, "text": "Send the rows.", "reads": [_read("docs/orchard-guide.md")]}],
             "criteria": [{"text": "The rows are there.", "checks": [{"command": "grep -c Rows docs/sent.md", "expect": ["exit 0"], "fails_on": "today"}]}], **fields}
    sample.spec["sprints"][0]["sessions"][1]["tasks"].append({key: value for key, value in task.items() if key in base.PLANNER_KEYS["task"]})
    sample.files["S01-02"]["tasks"].append(entry)


GATE = {"id": "G1", "before": "session end", "outcomes": [{"value": "good", "allows": "yes", "then": "this task: go on"}, {"value": "bad", "allows": "no", "then": "stop"}]}


def _gated(session, hands):
    return lambda s: s.spec["sprints"][0]["sessions"][session].update(gates=[{**GATE, "hands": hands}])


@pytest.mark.parametrize(("change", "ok"), [
    (lambda s: _later(s, steps=[{"number": 1, "text": "Send.", "reads": [_read("Outputs/report.md", part="## Rows")]}]), True),
    (lambda s: _later(s, criteria=[{"text": "Both hold rows.", "checks": [{"command": "grep -c Rows docs/sent.md Outputs/report.md", "expect": ["exit 0"], "fails_on": "today"}]}]), True),
    (lambda s: s.spec["items"].append({"id": "D2", "kind": "deliverable", "statement": "The owner gets Outputs/report.md.", "tasks": ["QZX-S01-02-01"]}), True),
    (_gated(1, "The report Outputs/report.md"), True),
    (lambda s: s.report.update(answers=[{"ask": "who-reads", "about": "outputs[0]", "answer": "The plan OrchardPress"}]), True),
    (_later, False),
    (_gated(0, "The report Outputs/report.md"), False), (_gated(1, "The report Outputs/all-report.md"), False),
    (lambda s: s.spec["items"].append({"id": "D2", "kind": "decision", "statement": "Outputs/report.md is short.", "tasks": ["QZX-S01-02-01"], "reason": "x", "reason_from": "own judgment"}), False),
    (lambda s: s.report.update(answers=[{"ask": "who-reads", "about": "outputs[0]", "answer": "nobody"}]), False),
    (lambda s: s.report["steps"][0]["reads"].append(_read("Outputs/report.md")), False),
], ids=["read", "check", "deliverable", "gate", "answer", "silent_task", "gate_of_another_session", "longer_name", "decision", "nobody", "own_step"])
def test_each_kind_of_reader_counts_and_no_other_one(sample, change, ok):
    del sample.report["answers"]
    change(sample)
    errors = _only(sample.errors(), "nobody reads")
    assert errors == [] if ok else len(errors) == 1 and "Outputs/report.md" in errors[0]


def test_two_tasks_that_create_one_path_are_refused(sample):
    _later(sample)
    sample.spec["sprints"][0]["sessions"][1]["tasks"][1]["outputs"][0]["path"] = "./docs/parse-notes.md"
    sample.files["S01-02"]["tasks"][1]["outputs"][0]["path"] = "./docs/parse-notes.md"
    _one(_only(sample.errors(), "creates it too"), "sprint[0].session[1].task[1].outputs[0]: QZX-S01-02-02 creates ./docs/parse-notes.md, and QZX-S01-01-01 creates it too")
    sample.spec["sprints"][0]["sessions"][1]["tasks"][1]["outputs"][0]["action"] = "edit"
    assert _only(sample.errors(), "creates it too") == []


def test_one_outputs_name_in_two_sessions_means_two_files(sample):
    _adds(sample, "Outputs/report.md", holds=[{"name": "## Rows", "from": "step 1", "criterion": "C2"}])
    errors = sample.errors()
    assert _only(errors, "creates it too") == [] and len(_only(errors, f"{AT}.outputs[2]: nobody reads")) == 1


def test_a_second_derive_adds_no_error_of_these_rules(sample):
    sample.hold_parts()
    spec, errors = sample.derived()
    assert errors == []
    before = sp._plan_tasks(spec)
    assert sample.errors() == [] and sp._plan_tasks(sample.derived()[0]) == before


@pytest.mark.parametrize("value", ["Outputs/report.md", ["docs/orchard-guide.md", "Outputs/report.md"]], ids=["text", "list"])
def test_a_check_reads_an_output_that_a_fact_names(sample, value):
    sample.spec["facts"].append({"id": "listed", "kind": "set" if isinstance(value, list) else "name", "value": value, "from": "assumption"})
    sample.report["criteria"][0]["checks"][0]["command"] = "grep -hc '^## Rows' {fact:listed}"
    assert [error for error in sample.errors() if "no check of C1 reads" in error] == []
    sample.spec["facts"][-1]["value"] = "docs/orchard-guide.md" if isinstance(value, str) else ["docs/orchard-guide.md"]
    assert [error for error in sample.errors() if "no check of C1 reads" in error]


def test_a_step_supplies_the_command_whose_files_stand_in_a_list():
    import plan_output_rules as rules
    up = {"plan": {"facts": [{"id": "listed", "value": ["a.md", "b.md"]}]}, "task": {}, "config": None}
    step = {"runs": [{"command": "sort {fact:listed}"}]}
    assert [rules._supplies(named, step, up) for named in ("sort a.md b.md", "sort {fact:listed}", "sort a.md c.md")] == [True, True, False]


def test_a_check_only_searches_when_the_program_of_a_list_does():
    import plan_output_rules as rules
    up = {"plan": {"facts": [{"id": "runs", "value": ["python", "tools/rows.py"]}, {"id": "shows", "value": ["cat", "rows.md"]}]}, "task": {}, "config": None}
    assert [rules._only_searches({"command": f"{words} | grep -c rows"}, up) for words in ("python tools/rows.py", "{fact:runs}", "cat rows.md", "{fact:shows}")] == [
        False, False, True, True]
