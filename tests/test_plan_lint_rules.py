"""Tests for scripts/plan_lint_rules.py: the writer of a searched text, the earlier state of a comparison, and the cause of a task order."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_lint_rules as rules
import scaffold_plan as sp
from test_plan_fields import Sample
from test_scaffold_plan import (
    TEMPLATES,
    _changed,
    _only,
    _spec_2_with,
    make_spec,
    make_spec_2,
)

FIRST, SECOND = (f"sprint[0].session[0].task[{k}]" for k in (0, 1))
NOTES = "docs/index-notes.md"
CHECK = f"{SECOND}.criteria[0].checks[0]"
STATUS = "git status --porcelain --untracked-files=all"


@pytest.fixture
def sample(tmp_path):
    found = Sample(tmp_path)
    found.report["criteria"][0]["checks"][0].update(literal_from=["step 1"], passes_on="## Rows")
    return found


def _lint(sample, notes=None, derive=True):
    """The errors of `derive` and of the lint, in the order of a build."""
    sample.hold_parts()
    spec, errors = sample.derived() if derive else (sample.merged(), [])
    return errors + sp.lint_spec(spec, TEMPLATES, sample.root, config=sample.config, notes=notes)


# ---- the searched text

def _search(command=f"grep -c '^## Key Order' {NOTES}", expect=("= 1",), **keys):
    return {"command": command, "expect": list(expect), "expect_from": "docs/orchard-guide.md ## Ledger", "fails_on": "today", "proves": [NOTES], **keys}


def _searching(*args, **keys):
    """The errors of the lint alone when the second task has this check."""
    return sp.lint_spec(_changed(1, lambda task: task["criteria"][0].update(checks=[_search(*args, **keys)])), TEMPLATES)


def test_the_correct_plan_gives_no_error(sample):
    assert _lint(sample) == [] and _lint(sample, derive=False) == []


def test_a_text_that_nobody_writes_is_refused_once(sample):
    sample.index["steps"][0]["text"] = "Write that the tool exits 3 on a bad row."
    check = sample.index["criteria"][0]["checks"][0] = _search(f"grep -c 'exit code 3' {NOTES}")
    _only(_lint(sample), f"{CHECK}: the check searches \"exit code 3\", and no change, part, file of today or program")
    _only(_lint(sample, derive=False), f"{CHECK}: missing required key 'literal_from': the check searches \"exit code 3\"")
    check["literal_from"] = ["step 1"]
    assert any("whose text, changes and parts do not hold it" in error for error in _lint(sample))


def test_a_named_writer_and_a_sample_pass():
    assert _searching(literal_from=["step 1"], passes_on="## Key Order of the rows") == []
    _only(_searching(literal_from=["step 1"], passes_on="### Key Order"), f"{CHECK}: 'passes_on' is \"### Key Order\", which does not hold the searched text")


def test_a_part_gives_the_writer_and_the_author_gives_the_sample(sample):
    sample.index["criteria"][0]["checks"][0] = check = _search()
    _only(_lint(sample), f"{CHECK}: missing required key 'passes_on'")
    check["passes_on"] = "## Key Order"
    assert _lint(sample) == []


def test_a_change_with_old_and_new_gives_the_sample(sample):
    sample.index["criteria"][0]["checks"][0] = check = _search(f"grep -c 'keep the file order' {NOTES}")
    assert _lint(sample) == []
    assert not [error for error in _lint(sample, derive=False) if "passes_on" in error]
    check["literal_from"] = ["step 1"]
    assert _lint(sample, derive=False) == []


@pytest.mark.parametrize(("expect", "owed"), [
    (["= 1"], True), (["exit 0"], True), (['has "Key Order"'], True), (["= 0"], False), (["exit 1"], False), (["empty"], False), (["same as {fact:row_size}"], False)])
def test_only_a_present_text_owes_a_sample(expect, owed):
    errors = [error for error in _searching(expect=expect, literal_from=["step 1"], fails_on="## Key Order", fails_with="1") if "passes_on" in error]
    assert len(errors) == owed, errors


def test_an_absent_text_owes_its_writer_unless_a_sample_shows_it():
    command = f"grep -c 'TODO: rows' {NOTES}"
    _only([e for e in _searching(command, ["= 0"]) if "literal_from" in e], f"{CHECK}: missing required key 'literal_from'")
    assert not [e for e in _searching(command, ["= 0"], fails_on="TODO: rows", fails_with="1") if "literal_from" in e]


@pytest.mark.parametrize("command", [
    f"python tools/key.py {NOTES}", f"grep -c '^## ' {NOTES}", f"grep -vc 'Key' {NOTES}", f"wc -l {NOTES}"])
def test_a_check_that_searches_no_text_owes_nothing(command):
    assert not [e for e in _searching(command) if "literal_from" in e or "passes_on" in e]


THREE = {"command": f"grep -c 'Key Order' {NOTES} && cat {NOTES}", "expect": ['has "Key"', 'has "Order"']}


@pytest.mark.parametrize(("count", "ok"), [(1, True), (2, False), (3, True), (4, False)])
def test_the_entries_of_literal_from_stand_for_one_text_or_for_all(sample, count, ok):
    keys = {**THREE, "literal_from": ["## Key Order"] * count, "passes_on": "## Key Order"}
    sample.index["criteria"][0]["checks"][0] = _search(**keys)
    for errors in (_lint(sample), _lint(sample, derive=False)):
        if ok:
            assert errors == []
        else:
            _only(errors, f"{CHECK}: 'literal_from' has {count} entries, and the check searches 3 texts")


@pytest.mark.parametrize(("command", "line", "ok"), [
    (f"grep -c 'Key\\|Row' {NOTES}", "Row", True), (f"grep -c 'Key|Row' {NOTES}", "Row", False), (f"grep -Ec 'Key|Row' {NOTES}", "Row", True),
    (f"grep -Fc 'Key.' {NOTES}", "Keys", False), (f"grep -c 'Key.' {NOTES}", "Keys", True), (f"grep -c '+Key' {NOTES}", "+Key", True),
    (f"grep -c '+Key' {NOTES}", "Key", False), (f"grep -ic 'key' {NOTES}", "KEY", True), (f"grep -c -e Key -e Row {NOTES}", "Row", True),
    (f"grep -xc 'Key' {NOTES}", "a Key", False)])
def test_a_pattern_is_read_as_its_engine_reads_it(command, line, ok):
    errors = _searching(command, literal_from=["step 1"], passes_on=line)
    assert errors == [] if ok else (len(errors) == 1 and "'passes_on'" in errors[0]), errors


def test_a_pattern_that_nobody_can_take_apart_owes_its_writer():
    command = f"grep -c \"$PATTERN\" {NOTES}"
    assert any("'literal_from'" in error for error in _searching(command))
    assert not [e for e in _searching(command, literal_from=["step 1"]) if "literal_from" in e or "passes_on" in e]


def test_a_completed_task_owes_no_writer(sample):
    folder = sample.config["_plans_dir"] / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-01-ReadPath"
    folder.mkdir(parents=True)
    rows = "".join(f"| {k} | Rows | Sonnet | {word} | - |\n" for k, word in ((1, "PENDING"), (2, "COMPLETE")))
    (folder / "QZX-S01-01-Recovery.md").write_text(f"## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n{rows}", encoding="utf-8")
    sample.index["criteria"][0]["checks"][0] = _search(f"grep -c 'exit code 3' {NOTES}")
    assert not [e for e in _lint(sample) if "literal_from" in e or "passes_on" in e]


@pytest.mark.parametrize(("command", "expect"), [
    (f"test $(grep -c 'Keys are sorted' {NOTES}) -eq 0", "exit 0"), (f"if grep -q 'Keys are sorted' {NOTES}; then exit 1; fi", "exit 0"),
    (f"grep -q 'Keys are sorted' {NOTES} && exit 1 || exit 0", "exit 0"), (f"[ -z \"$(grep 'Keys are sorted' {NOTES})\" ]", "exit 0"),
    (f"grep -c 'Keys are sorted' {NOTES}", "< 1"), (f"grep -c 'Keys are sorted' {NOTES}", "<= 3")])
def test_a_search_whose_result_another_command_reads_owes_no_sample(sample, command, expect):
    keys = {"fails_on": "Keys are sorted", "fails_with": "1"}
    sample.index["criteria"][0]["checks"][0] = check = _search(command, [expect], **keys)
    assert not [error for error in _lint(sample) if "passes_on" in error or "literal_from" in error]
    check["passes_on"] = "Keys keep the file order."
    assert not [error for error in _lint(sample) if "passes_on" in error]


@pytest.mark.parametrize("command", [f"grep -q 'Key Order' {NOTES} || exit 1", f"grep -q 'Key Order' {NOTES} && exit 0", f"grep -q 'Key Order' {NOTES} && echo ok", "grep -rL 'Key Order' docs"])
def test_a_search_that_gives_the_result_itself_still_owes_a_sample(command):
    expect = ["empty"] if " -rL " in command else ["exit 0"]  # no file without the text: each file holds it

    def told(**keys):
        return [error for error in _searching(command, expect, literal_from=["step 1"], **keys) if "'passes_on'" in error]
    _only(told(), f"{CHECK}: missing required key 'passes_on'")
    assert told(passes_on="## Key Order") == []
    _only(told(passes_on="## Rows"), f"{CHECK}: 'passes_on' is \"## Rows\"")


@pytest.mark.parametrize("command", [f"rg -Uc 'Key\\nOrder' {NOTES}", f"grep -Pzo 'Key\\nOrder' {NOTES}", f"rg -Uc '^Key$\\n^Order$' {NOTES}"])
def test_a_search_over_several_lines_reads_the_whole_sample(command):
    assert _searching(command, literal_from=["step 1"], passes_on="Rows\nKey\nOrder") == []
    _only(_searching(command, literal_from=["step 1"], passes_on="Order\nKey"), f"{CHECK}: 'passes_on' is")
    _only(_searching(command.replace("-Uc", "-c").replace("-Pzo", "-Po"), literal_from=["step 1"], passes_on="Key\nOrder"), f"{CHECK}: 'passes_on' is")


# ---- git status

def _checking(command, change=None, **keys):
    """The errors of the lint when the second task has this check beside its own one."""
    def edit(task):
        task["criteria"][0]["checks"].append({"command": command, "expect": ["exit 0"], "fails_on": "today", "proves": [NOTES], **keys})
        if change:
            change(task)
    return sp.lint_spec(_changed(1, edit), TEMPLATES)


SECOND_CHECK = f"{SECOND}.criteria[0].checks[1]"


@pytest.mark.parametrize(("command", "lacks"), [
    ("git status", "`--porcelain` and `--untracked-files=all` and typed paths"), (f"git status -s -uall -- {NOTES}", "`--porcelain`"),
    (f"git status --porcelain -- {NOTES}", "`--untracked-files=all`"), (f"git status --porcelain -uno {NOTES}", "`--untracked-files=all`"),
    (f"git status --porcelain -uall -unormal {NOTES}", "`--untracked-files=all`"), (STATUS, "typed paths"), (f"{STATUS} --", "typed paths"),
    (f"{STATUS} -- .", "typed paths"), (f"{STATUS} -- ':!docs/old.md'", "typed paths"), (f"{STATUS} -- :/", "typed paths"), (f"{STATUS} -- '*'", "typed paths")])
def test_an_open_git_status_is_refused_with_the_correct_form(command, lacks):
    errors = _checking(command)
    _only(errors, f"{SECOND_CHECK}: 'command' runs `git status` without {lacks}, so")
    assert errors[0].endswith(f"Write `{STATUS} -- {NOTES}`")


@pytest.mark.parametrize("command", [
    f"{STATUS} -- {NOTES}", f"git status --porcelain=v2 -u {NOTES}", f"git status -z --untracked-files -- {NOTES}", f"cd docs && {STATUS} -- .",
    f"{STATUS} -- docs", f"xargs -a paths.txt {STATUS} --", f"{STATUS} -- ':(top){NOTES}'", f"{STATUS} -- {NOTES} ':!docs/old.md'", "git stash list", "echo git status"])
def test_a_git_status_over_typed_paths_passes(command):
    assert not [error for error in _checking(command) if "runs `git status`" in error]


def test_the_correct_form_names_each_output_as_the_folder_sees_it():
    def more(task):
        task["outputs"] += [{"path": "docs/my rows.md", "action": "create", "adds_bytes": 10}, {"path": "docs/new.md", "action": "move", "moved_from": "docs/old.md"}]
    told = [error for error in _checking("git status", more) if "git status" in error]
    assert told[0].endswith(f"Write `{STATUS} -- {NOTES} \"docs/my rows.md\" docs/old.md docs/new.md`")
    told = [error for error in _checking("git -C docs status") if "git status" in error]
    assert told[0].endswith("Write `git -C docs status --porcelain --untracked-files=all -- index-notes.md`")


@pytest.mark.parametrize(("command", "ok"), [
    (f"git -C ../press {STATUS[4:]} -- .", False), (f"cd ../press && {STATUS} -- .", False), (f"git -C ../press {STATUS[4:]} -- '*'", False), (f"{STATUS} -- vendor/tool", False),
    (f"git -C vendor/tool {STATUS[4:]} -- .", False), (f"git -C vendor/tool {STATUS[4:]} -- docs", True), (f"git -C ../press {STATUS[4:]} -- docs/a.md", True), (f"git -C docs {STATUS[4:]} -- .", True)])
@pytest.mark.parametrize("on_disk", [True, False])
def test_the_top_of_another_repository_is_no_typed_path(tmp_path, command, ok, on_disk):
    (tmp_path / "orchard" / "docs").mkdir(parents=True)
    for folder in ("press/.git", "orchard/.git", "orchard/vendor/tool/.git") if on_disk else ():
        (tmp_path / folder).mkdir(parents=True)
    site, config = sp.Site(tmp_path / "orchard" if on_disk else None, None, []), {"repos": [{"path": "vendor/tool"}]}
    errors = []
    rules._status(command, {}, "check", errors, {"site": site, "config": None if on_disk else config, "folder": None, "plan": {}, "sprint": {}, "session": {}, "task": {"outputs": [{"path": NOTES}]}})
    assert errors == [] if ok else (len(errors) == 1 and "without typed paths" in errors[0]), errors
    if not ok and "../press" in command:
        assert errors[0].endswith("-- <path>`")


# ---- the base of a comparison

def _two_steps(task):
    task["steps"].insert(0, {"text": "Copy the notes.", "runs": [{"command": f"cp {NOTES} work/before.md", "expect": ["exit 0"]}]})
    task["steps"].append({"text": "Compare.", "checks": ["C1"], "if_fails": "Report the lines"})


@pytest.mark.parametrize("base", ["copy in step 1", "copy in step 1, before the edit", "0a1b2c3d", "base", "{fact:row_size}"])
def test_a_named_earlier_state_passes(base):
    assert not [error for error in _checking(f"diff work/before.md {NOTES}", _two_steps, base=base) if "'base'" in error]


@pytest.mark.parametrize(("base", "told"), [
    ("the old file", "'base' must be a commit id"), ("HEAD~1", "'base' must be a commit id"), ("copy", "'base' must be a commit id"),
    ("a copy in step 1", "'base' must be a commit id"), ("copy in step 0", "'base' names step 0, and the task has 3 steps"), ("copy in step 4", "'base' names step 4")])
def test_another_base_is_refused(base, told):
    _only([error for error in _checking(f"diff work/before.md {NOTES}", _two_steps, base=base) if "'base'" in error], f"{SECOND_CHECK}: {told}")


def test_a_copy_behind_its_check_is_refused():
    def early(task):
        _two_steps(task)
        task["steps"].insert(0, {"text": "Compare too early.", "checks": ["C1"], "if_fails": "Report the lines"})
    _only([e for e in _checking(f"diff work/before.md {NOTES}", early, base="copy in step 2") if "'base'" in e],
          f"{SECOND_CHECK}: 'base' is a copy that step 2 takes, and step 1 runs the check before it")


@pytest.mark.parametrize(("reads", "ok"), [(NOTES, False), ("docs/fixed.md", True)])
def test_a_program_that_changes_between_the_two_readings_is_named_with_its_step(reads, ok):
    def change(task):
        task["outputs"].append({"path": "tools/count.py", "action": "edit", "adds_bytes": 40, "holds": [{"name": "rows", "from": "step 3"}]})
        task["steps"] = [{"text": "Count.", "runs": [{"command": f"python tools/count.py {reads} > work/before.txt", "expect": ["exit 0"]}]},
                         {"text": "Edit the notes."}, {"text": "Edit the tool."}]
        task["outputs"][0]["holds"][0]["from"] = "step 2"
    errors = [e for e in _checking(f"python tools/count.py {reads}", change, base="copy in step 1") if "both readings" in e]
    assert errors == [] if ok else (len(errors) == 1 and "run tools/count.py, and step 3 writes it between them" in errors[0]), errors


def _based(copy, check, edits, late=False, extra=()):
    """The errors on `base` when step 1 runs `copy`, step 2 edits these files, and the check runs behind it. `late`: the copy comes behind the edit."""
    def change(task):
        task["outputs"] = [{"path": path, "action": "edit", "adds_bytes": 40, "holds": [{"name": "rows", "from": f"step {2 - late}"}]} for path in edits]
        task["changes"] = []
        steps = [{"text": "Keep.", **({"runs": [{"command": copy, "expect": ["exit 0"]}]} if copy else {})}, {"text": "Edit."}]
        task["steps"] = [*(steps[::-1] if late else steps), *extra, {"text": "Compare.", "checks": ["C1"], "if_fails": "Report"}]
    return [error for error in _checking(check, change, base=f"copy in step {1 + late}") if "both readings" in error or "'base'" in error]


CODE = ("src/parse.py", NOTES)


@pytest.mark.parametrize(("copy", "check", "edits", "refused"), [
    (f"sha256sum src/parse.py {NOTES} > work/b", f"sha256sum src/parse.py {NOTES}", CODE, None), (f"wc -c src/parse.py {NOTES} > work/b", f"wc -c src/parse.py {NOTES}", CODE, None),
    (f"cp src/parse.py {NOTES} work/", f"diff -r src/parse.py {NOTES} work", CODE, None), (f"grep -c x Makefile {NOTES} > work/b", f"grep -c x Makefile {NOTES}", ("Makefile", NOTES), None),
    ("python tools/count.py src/parse.py > work/b", "python tools/count.py src/parse.py", ("src/parse.py", "tools/count.py"), "tools/count.py"),
    ("python tools/count.py docs > work/b", "python tools/count.py docs", ("tools/count.py", NOTES), "tools/count.py"),
    ("python -B tools/count.py docs/*.md > work/b", "python -W error tools/count.py docs/*.md", ("tools/count.py", NOTES), "tools/count.py"),
    ("tools/count.sh docs > work/b", "bash tools/count.sh docs", ("tools/count.sh", NOTES), "tools/count.sh"), ("python -m tools.count docs > work/b", "python -m tools.count docs", ("tools/count.py", NOTES), "tools/count.py"),
    ("python tools/count.py docs > work/b", "python tools/count.py docs", ("tools/count.py",), None), ("python tools/count.py src > work/b", "python tools/count.py src", ("tools/count.py", NOTES), None)])
def test_only_a_program_that_both_readings_execute_is_refused(copy, check, edits, refused):
    errors = _based(copy, f"{check} | diff work/b -" if copy.endswith("> work/b") else check, edits)
    assert errors == [] if refused is None else (len(errors) == 1 and f"run {refused}, and step 2 writes it" in errors[0]), errors


def test_a_copy_needs_a_command_and_work_behind_it():
    check = f"diff work/before.md {NOTES}"
    copy = f"cp {NOTES} work/before.md"
    assert _based(copy, check, [NOTES]) == []
    _only(_based(copy, check, [NOTES], late=True), f"{SECOND_CHECK}: 'base' is a copy that step 2 takes, and no step changes or runs anything between")
    assert _based(copy, check, [NOTES], late=True, extra=[{"text": "Format.", "runs": [{"command": "python tools/format.py"}]}]) == []
    for nothing in (None, f"wc -l {NOTES}", f"git diff {NOTES}", f"cat {NOTES} > /dev/null"):
        _only(_based(nothing, check, [NOTES]), f"{SECOND_CHECK}: 'base' is a copy that step 1 takes, and no command of this step keeps anything")
    for stores in ("python tools/snapshot.py", f"cat {NOTES} > work/before.md", f"cat {NOTES} | tee work/before.md"):
        assert _based(stores, check, [NOTES]) == [], stores
    assert _based("git worktree add work/old base", f"diff work/old/{NOTES} {NOTES}", [NOTES]) == []


# ---- a stored hash, size or count

def _storing(command, writes=(1, 3), at=2, **keys):
    """The errors on a value that step `at` of the second task stores, when these steps write the notes."""
    def change(task):
        task["steps"] = [{"text": f"Work {k}."} for k in range(1, 4)]
        task["steps"][at - 1]["runs"] = [{"command": command, "expect": ["exit 0"]}]
        task["outputs"][0]["holds"] = [{"name": f"## Part {k}", "from": f"step {k}"} for k in writes]
        task["outputs"].append({"path": "Outputs/manifest.txt", "action": "create", "adds_bytes": 80})
        task["changes"][0].update(step=writes[0], home=[NOTES])
        task["criteria"][0]["checks"][0].update(keys)
    return [error for error in sp.lint_spec(_changed(1, change), TEMPLATES) if " stores the " in error]


RUN = f"{SECOND}.steps[1].runs[0]"


@pytest.mark.parametrize(("command", "what"), [
    (f"sha256sum {NOTES} > Outputs/manifest.txt", "hash"), ("sha256sum docs/*.md | tee Outputs/manifest.txt", "hash"), (f"cat {NOTES} | md5sum >> work/sums", "hash"),
    (f"git hash-object {NOTES} > work/id", "hash"), (f"wc -c {NOTES} > work/size", "size"), (f"wc -l < {NOTES} > work/lines", "count"),
    (f"grep -c Key {NOTES} > work/hits", "count"), (f"echo \"$(sha256sum {NOTES})\" > work/sum", "hash"), ("cd docs && sha256sum index-notes.md > ../work/sum", "hash")])
def test_a_value_stored_before_the_last_write_is_refused_with_the_step(command, what):
    _only(_storing(command), f"{RUN}: step 2 stores the {what} of {NOTES}, and step 3 writes this file again")


@pytest.mark.parametrize(("command", "what"), [
    (f"git grep -c Key {NOTES} > work/n", "count"), (f"openssl sha256 {NOTES} > work/n", "hash"), ("rg -c Key > work/n", "count"), ("grep -rc Key > work/n", "count"), ("cd docs && git grep -c Key > ../work/n", "count"),
    ("find docs -name '*.md' | xargs wc -l > work/n", "count"), (f"echo {NOTES} | xargs sha256sum > work/n", "hash"), ("find docs -exec sha256sum {} + > work/n", "hash"), ("find docs -size +1k | wc -l > work/n", "count"),
    (f"n=$(wc -l < {NOTES}); echo \"$n\" > work/n", "count"), (f"export N=$(wc -l < {NOTES}) && printf '%s' $N | tee work/n", "count"), (f"{{ wc -l {NOTES}; }} > work/n", "count"), (f"echo \"$(sha256sum {NOTES})\" | tee work/n", "hash"),
    (f"grep -c Key {NOTES} 2>/dev/null > work/n", "count"), (f"wc -l {NOTES} > work/n 2>&1", "count")])
def test_other_ways_to_store_a_value_are_refused_too(command, what):
    _only(_storing(command), f"{RUN}: step 2 stores the {what} of {NOTES}, and step 3 writes this file again")


@pytest.mark.parametrize(("command", "what"), [
    (f"(Get-FileHash {NOTES}).Hash > work/n", "hash"), (f"Get-FileHash {NOTES} | Export-Csv work/n.csv", "hash"), (f"Get-Content {NOTES} | Measure-Object -Line | Out-File work/n", "count"),
    (f"(Get-Item {NOTES}).Length > work/n", "size"), (f"(Get-Content {NOTES}).Count > work/n", "count"), (f"(Get-Content {NOTES} | Measure-Object -Line).Lines > work/n", "count"),
    (f"Set-Content work/n (Get-FileHash {NOTES}).Hash", "hash"), (f"$h = (Get-FileHash {NOTES}).Hash; $h > work/n", "hash"),
    (f"Get-FileHash {NOTES} > $null", None), (f"if ((Get-FileHash {NOTES}).Hash -eq 'x') {{ 'ok' > work/ok }}", None), ("(Get-ChildItem docs).Count > work/n", None)])
def test_the_forms_of_powershell_store_a_value_too(command, what):
    up = {"task": {"shell": "pwsh"}, "site": sp.Site(None, None, []), "plan": {}, "sprint": {}, "session": {}, "folder": None}
    found = [(kind, keys) for kind, keys, _listed, into in rules._measured({"command": command, "shell": "pwsh"}, up) if into and NOTES in keys]
    assert [kind for kind, _keys in found] == ([what] if what else []), found


@pytest.mark.parametrize("command", [
    f"grep -rc {NOTES} src > work/hits", f"cat README.md | grep -v {NOTES} | wc -l > work/n", f"echo {NOTES} | wc -c > work/n",
    "find docs -name '*.md' | wc -l > work/count", "ls docs | wc -l > work/n", "git ls-files docs | wc -l > work/n", "find src -name '*.md' | xargs wc -l > work/n",
    f"grep -c Key {NOTES} >/dev/null 2>&1", f"grep -c Key {NOTES} 2> work/errors", f"wc -l {NOTES} > /dev/null", f"{{ wc -l {NOTES} > /dev/null; echo ok; }} > work/ok",
    f"test $(wc -l < {NOTES}) -gt 5 && echo ok > work/ok", f"if [ $(grep -c Key {NOTES}) -ge 1 ]; then echo ok > work/log; fi", f"n=$(wc -l < {NOTES}); test $n -gt 5 && echo ok > work/ok",
    "cd src && rg -c Key > ../work/n", "openssl version > work/n"])
def test_a_command_that_measures_or_stores_something_else_passes(command):
    assert _storing(command) == []


def _outputs(command, outputs):
    """The errors on a value that step 2 stores beside these outputs, each with the steps of its parts."""
    def change(task):
        task["steps"] = [{"text": f"Work {k}."} for k in range(1, 4)]
        task["steps"][1]["runs"] = [{"command": command, "expect": ["exit 0"]}]
        task["changes"] = []
        task["outputs"] = [{"adds_bytes": 80, **out, "holds": [{"name": f"## Part {k}", "from": f"step {k}"} for k in steps]} for out, *steps in outputs]
    return [error for error in sp.lint_spec(_changed(1, change), TEMPLATES) if " stores the " in error]


def test_the_number_of_files_goes_stale_when_one_comes_or_goes():
    made = [({"path": f"docs/{name}.md", "action": "create"}, k) for name, k in (("a", 1), ("b", 3))]
    for command in ("find docs -name '*.md' | wc -l > work/n", "ls docs | wc -l > work/n"):
        _only(_outputs(command, made), f"{RUN}: step 2 stores the count of a list of files, and step 3 creates docs/b.md")
    away = [made[0], ({"path": "old/b.md", "action": "move", "moved_from": "docs/b.md"}, 3)]
    _only(_outputs("git ls-files docs | wc -l > work/n", away), f"{RUN}: step 2 stores the count of a list of files, and step 3 moves old/b.md")
    assert _outputs("find docs -name '*.py' | wc -l > work/n", made) == [] == _outputs("find docs | wc -l > work/n", made[1:])  # another kind of file, and a value before the work
    _only(_outputs("find docs | wc -l > Outputs/n.txt", [made[1], ({"path": "Outputs/n.txt", "action": "create"}, 2)]), f"{RUN}: step 2 stores the count of a list of files")


def test_a_file_of_a_folder_output_and_a_part_of_a_split_file_are_measured_files():
    folder = [({"path": "docs/gen/", "action": "create"}, 1, 3)]
    _only(_outputs("sha256sum docs/gen/a.md > work/s", folder), f"{RUN}: step 2 stores the hash of docs/gen/, and step 3 writes this file again")
    assert _outputs("sha256sum docs/general.md docs/a.md > work/s", folder) == []
    split = [({"path": NOTES, "action": "edit", "split": ["index-a.md", "docs/index-b.md"]}, 1, 3)]
    _only(_outputs("sha256sum docs/index-a.md > work/s", split), f"{RUN}: step 2 stores the hash of docs/index-a.md, and step 3 writes this file again")
    assert _outputs("sha256sum docs/index-c.md > work/s", split) == []


@pytest.mark.parametrize(("source", "step", "ok"), [(f"step 1: {NOTES}", 2, True), ("step 1", 2, False), ("step 1: the new rows", 2, False), (f"step 1: {NOTES}", 1, False), (f"step 1: {NOTES}", None, False)])
def test_a_step_that_only_reads_the_source_of_a_part_writes_nothing(source, step, ok):
    def change(task):
        task["steps"] = [{"text": "Read.", "reads": [{"path": NOTES, "for": "The keys"}], "runs": [{"command": f"sha256sum {NOTES} > work/sum", "expect": ["exit 0"]}]}, {"text": "Edit."}]
        task["outputs"][0]["holds"] = [{"name": "## Keys", "from": source}, {"name": "## Rows", "from": "step 2"}]
        task["changes"][0].update(step=step, **({} if step else {"kind": "add"}))
        if step is None:
            del task["changes"][0]["step"]
    errors = [error for error in sp.lint_spec(_changed(1, change), TEMPLATES) if " stores the " in error]
    assert errors == [] if ok else len(errors) == 1 and "step 1 stores the hash" in errors[0], errors


@pytest.mark.parametrize("command", [
    f"sha256sum {NOTES}", "sha256sum docs/other.md > work/sum", "sha256sum -c work/sum > work/told", f"cp {NOTES} work/copy.md", f"sort {NOTES} > work/rows"])
def test_a_command_that_stores_no_value_of_the_file_passes(command):
    assert _storing(command) == []


def test_a_value_behind_the_last_write_or_before_the_work_passes():
    stored = f"sha256sum {NOTES} > "
    assert _storing(stored + "Outputs/manifest.txt", writes=(1, 2)) == []
    assert _storing(stored + "work/sum", writes=(3,)) == []
    _only(_storing(stored + "Outputs/manifest.txt", writes=(3,)), f"{RUN}: step 2 stores the hash of {NOTES}, and step 3 writes this file afterwards")
    assert _storing(stored + "Outputs/manifest.txt", writes=(3,), base="copy in step 2") == []
    assert len(_storing(stored + "Outputs/manifest.txt", writes=(3,), base="copy in step 1")) == 1


@pytest.mark.parametrize(("made_by", "base", "ok"), [
    ("QZX-S01-01-02 step 2", None, False), ("QZX-S01-01-02 step 3", None, True), ("QZX-S01-01-02", None, True), ("QZX-S01-01-01 step 2", None, True),
    ("QZX-S01-01-02 step 2", "{fact:notes_sum}", True)])
def test_a_fact_that_a_step_measures_is_a_stored_value_too(made_by, base, ok):
    spec = make_spec_2()
    spec["facts"].append({"id": "notes_sum", "kind": "handoff", "command": f"sha256sum {NOTES}", "counted": "The notes", "made_by": made_by})

    def change(task):
        task["steps"] = [{"text": f"Work {k}."} for k in range(1, 4)]
        task["outputs"][0]["holds"] = [{"name": f"## Part {k}", "from": f"step {k}"} for k in (1, 3)]
        task["changes"][0]["step"] = 1
        if base:
            task["criteria"][0]["checks"][0]["base"] = base
    errors = [error for error in sp.lint_spec(_changed(1, change, spec), TEMPLATES) if " stores the " in error]
    assert errors == [] if ok else (len(errors) == 1 and errors[0].startswith("plan.facts[1]: step 2 stores the hash")), errors


# ---- the order of two tasks

def _reads_the_parser(task):
    task["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "part": "## Row Format", "for": "The row format"})
    task["outputs"][0]["holds"][0]["from"] = "step 1: docs/index-notes.md"


def _order(change=None, spec=None, **entry):
    """(the errors, the notes, the entries that stay) when the second task names the first one."""
    def edit(task):
        task["depends_on"] = [{"task": "QZX-S01-01-01", **entry}]
        if change:
            change(task)
    spec, notes = _changed(1, edit, spec), []
    errors = sp.lint_spec(spec, TEMPLATES, notes=notes)
    return errors, notes, sp._plan_tasks(spec)[1].get("depends_on")


def test_an_order_without_a_cause_is_refused():
    errors, notes, kept = _order()
    _only(errors, f"{SECOND}.depends_on[0]: missing required key 'why'")
    assert notes == [] and len(kept) == 1
    assert _order(why="The parser must return rows") == ([], [], [{"task": "QZX-S01-01-01", "why": "The parser must return rows"}])


@pytest.mark.parametrize("entry", [{}, {"why": "The parser must return rows"}])
def test_an_order_that_the_fields_give_is_dropped_with_one_note(entry):
    errors, notes, kept = _order(_reads_the_parser, **entry)
    assert errors == [] and kept is None
    _only(notes, f"{SECOND}.depends_on[0]: dropped the entry QZX-S01-01-01, because the fields give this order: QZX-S01-01-02 uses docs/parse-notes.md")


def test_the_entries_that_stay_keep_their_place_in_an_error():
    def two(task):
        _reads_the_parser(task)
        task["depends_on"].append({"task": "QZX-S01"})
    errors, notes, kept = _order(two)
    _only(errors, f"{SECOND}.depends_on[1]: missing required key 'why'")
    assert len(notes) == 1 and kept == [{"task": "QZX-S01"}]


@pytest.mark.parametrize("name", ["QZX-S01-01", "S01"])
def test_an_entry_that_holds_the_task_itself_stays_for_the_rule_on_the_order(name):
    def own(task):
        _reads_the_parser(task)
        task["depends_on"] = [{"task": name, "why": "The rows"}]
    assert _order(own) == ([], [], [{"task": name, "why": "The rows"}])


@pytest.mark.parametrize("both", [True, False])
def test_an_entry_for_a_session_is_dropped_when_the_fields_give_each_task(both):
    spec = make_spec_2()
    session = spec["sprints"][0]["sessions"][0]
    late = copy.deepcopy(session["tasks"][1])
    late.update(number=1, name="ReportRows", title="Report what the notes say", depends_on=[{"task": "S01-01", "why": "The notes"}])
    late["outputs"][0].update(path="docs/report.md", size_from="docs/orchard-guide.md")
    late["criteria"][0]["checks"][0]["reads"] = ["docs/report.md"]
    late["steps"][0]["reads"] = [{"path": path, "for": "The rows"} for path in ("docs/parse-notes.md", NOTES)[:1 + both]]
    spec["sprints"][0]["sessions"].append({"number": 2, "name": "Report", "objective": "Report the rows", "tasks": [late]})
    notes = []
    sp.lint_spec(spec, TEMPLATES, notes=notes)
    assert ("depends_on" in late) != both
    assert [note for note in notes if "dropped the entry S01-01" in note and "QZX-S01-01-01: uses" in note and "QZX-S01-01-02: uses" in note] == notes[:1] * both


def _late_session(entry, change=None, name="Report"):
    """(the spec, the notes, the errors, the task) when a second session holds one task with this entry."""
    spec = make_spec_2()
    first, late = spec["sprints"][0]["sessions"][0]["tasks"][0], copy.deepcopy(spec["sprints"][0]["sessions"][0]["tasks"][1])
    late.update(number=1, name="ReportRows", title="Report what the notes say", depends_on=[entry])
    late["outputs"][0].update(path="docs/report.md", size_from="docs/orchard-guide.md")
    late["criteria"][0]["checks"][0]["reads"] = ["docs/report.md"]
    late["steps"][0]["reads"] = [{"path": "docs/orchard-guide.md", "for": "The rows"}]
    if change:
        change(first, late)
    spec["sprints"][0]["sessions"].append({"number": 2, "name": name, "objective": "Report the rows", "tasks": [late]})
    notes = []
    errors = sp.lint_spec(spec, TEMPLATES, notes=notes)
    return spec, notes, errors, late


PORT = {"kind": "port", "name": "8080", "why": "The server"}


def test_an_order_to_another_session_stays_when_only_a_shared_thing_gives_it():
    def port(first, late):
        for task in (first, late):
            task["takes"] = [dict(PORT)]
    typed = {"task": "QZX-S01-01-01", "why": "The parser must be merged"}
    spec, notes, _errors, late = _late_session(dict(typed), port)
    assert late["depends_on"] == [typed] and not [note for note in notes if "dropped" in note]
    causes = rules.causes_of(spec, list(pf._walk(spec, None, None)), None, imports=False)["QZX-S01-02-01"]
    assert ("QZX-S01-01-01", "name") in [(cause.task, cause.kind) for cause in causes]  # the fields do give the cause that must not count

    def both(first, late):
        port(first, late)
        late["steps"][0]["reads"] = [{"path": "docs/parse-notes.md", "for": "The rows"}]
    _spec, notes, _errors, late = _late_session(dict(typed), both)
    assert "depends_on" not in late and len([note for note in notes if "dropped" in note]) == 1


def test_a_shared_thing_explains_an_order_inside_a_session():
    spec = make_spec_2()
    first, second = spec["sprints"][0]["sessions"][0]["tasks"][:2]
    first["takes"], second["takes"] = [dict(PORT)], [dict(PORT)]
    second["depends_on"], notes = [{"task": "QZX-S01-01-01"}], []
    sp.lint_spec(spec, TEMPLATES, notes=notes)
    assert "depends_on" not in second and any("takes the port 8080 too" in note for note in notes)


def test_the_readers_of_an_edited_file_are_searched_once_and_only_for_an_open_entry(sample, monkeypatch):
    import impact_search
    asked, real = [], impact_search.readers
    monkeypatch.setattr(impact_search, "readers", lambda path, **more: asked.append(path) or real(path, **more))
    walks, walk = [], rules._behind_the_search
    monkeypatch.setattr(rules, "_behind_the_search", lambda *args: walks.append(1) or walk(*args))
    spec, notes = _with_code(sample), []
    sp.lint_spec(spec, TEMPLATES, sample.root, config=sample.config, notes=notes)
    assert len(walks) == 1 and asked == ["src/named.py"], asked  # the file of the task that the entry names, and not that of the third one
    dropped = [note for note in notes if "dropped the entry" in note]
    assert len(dropped) == 1 and "uses tests/test_named.py, which reads src/named.py" in dropped[0]
    spec = _with_code(sample)
    sp._plan_tasks(spec)[2]["steps"][0].pop("runs")
    sp.lint_spec(spec, TEMPLATES, sample.root, config=sample.config)
    assert len(walks) == 2 and len(asked) == 1 and "depends_on" in sp._plan_tasks(spec)[2]  # a task that uses no code of today has no such cause


def test_an_order_by_a_reader_that_the_other_task_uses_first_is_dropped_inside_a_session(sample):
    spec, notes = _with_code(sample), []
    first, second, _third = sp._plan_tasks(spec)
    first["outputs"] = [{"path": "docs/lone.md", "action": "create", "adds_bytes": 10}]
    first["steps"][0]["runs"] = [{"command": "python -m pytest -q tests/test_other.py", "expect": ["exit 0"]}]
    second["depends_on"] = [{"task": "QZX-S01-01-01", "why": "The rows"}]
    sp.lint_spec(spec, TEMPLATES, sample.root, config=sample.config, notes=notes)
    assert "depends_on" not in second and any("changes lib/other.py, which tests/test_other.py of the other task reads" in note for note in notes), notes


def _with_code(sample):
    """A spec: task 1 edits a module, the last task runs a test that imports it and names task 1, and the task between them edits another module."""
    for name, folder in (("named", "src"), ("other", "lib")):
        for path, text in ((f"{folder}/{name}.py", "ROWS = 1\n"), (f"tests/test_{name}.py", f"import {name}\n\n\ndef test_rows():\n    assert {name}.ROWS\n")):
            (sample.root / path).parent.mkdir(parents=True, exist_ok=True)
            (sample.root / path).write_text(text, encoding="utf-8")
    spec = sample.merged()
    task, index, report = sp._plan_tasks(spec)
    for row in (task, index, report):
        row.pop("depends_on", None)
    report["depends_on"] = [{"task": "QZX-S01-01-01", "why": "The rows"}]
    task.update(outputs=[{"path": "src/named.py", "action": "edit", "adds_bytes": 10}], changes=[])
    index["outputs"].append({"path": "lib/other.py", "action": "edit", "adds_bytes": 10})
    report["steps"][0]["runs"] = [{"command": "python -m pytest -q tests/test_named.py", "expect": ["exit 0"]}]
    return spec


@pytest.mark.parametrize("value", [7, "x", None, [7], [{"task": 7}], [{"task": "nowhere"}], [{"task": "QZX-S01-01-02"}], [None], {"task": "S01"}])
def test_an_entry_of_another_form_stays_and_raises_nothing(value):
    spec, notes = _spec_2_with(("sprints", 0, "sessions", 0, "tasks", 1, "depends_on"), value), []
    sp.lint_spec(spec, TEMPLATES, notes=notes)
    assert sp._plan_tasks(spec)[1]["depends_on"] == value and notes == []


# ---- both versions, and values of a wrong form

def test_a_spec_of_version_1_passes_through_unchanged(monkeypatch):
    for name in ("searched_texts", "earlier_state", "stored_values", "explained_order", "drop_order"):
        monkeypatch.setattr(rules, name, None)
    spec = make_spec()
    before = copy.deepcopy(spec)
    assert sp.lint_spec(spec, TEMPLATES) == [] and spec == before
    with pytest.raises(TypeError):
        sp.lint_spec(make_spec_2(), TEMPLATES)


@pytest.mark.parametrize("wrong", [7, "x", [7], {"x": 1}, None])
def test_no_value_of_a_wrong_form_raises(wrong):
    for key in ("literal_from", "passes_on", "base", "command", "expect", "folder", "shell", "kind", "fails_on"):
        sp.lint_spec(_changed(1, lambda task, key=key: task["criteria"][0].update(checks=[{**_search(), key: wrong}])), TEMPLATES)
    for key in ("steps", "outputs", "changes", "criteria", "folder"):
        sp.lint_spec(_changed(1, lambda task, key=key: task.update({key: wrong})), TEMPLATES)
    for key in ("runs", "checks"):
        sp.lint_spec(_changed(1, lambda task, key=key: task["steps"][0].update({key: wrong})), TEMPLATES)
    sp.lint_spec(_changed(1, lambda task: task["steps"][0].update(runs=[{"command": wrong}])), TEMPLATES)
    for key in ("made_by", "command", "id"):
        spec = make_spec_2()
        spec["facts"].append({"id": "sum", "kind": "handoff", "command": f"sha256sum {NOTES}", "made_by": "QZX-S01-01-02 step 1", key: wrong})
        sp.lint_spec(spec, TEMPLATES)


# ---- a list fact in a command

def _listed_up(*members, **task):
    return {"plan": {"facts": [{"id": "listed", "value": list(members)}]}, "task": task, "config": None, "site": sp.Site(None, None, [])}


def test_a_measure_reads_each_file_of_a_list():
    up = _listed_up("docs/a.md", "docs/b.md")
    typed, listed = (list(rules._measured({"command": f"wc -c {files}"}, up)) for files in ("docs/a.md docs/b.md", "{fact:listed}"))
    assert listed == typed and typed[0][1] == {"docs/a.md", "docs/b.md"}


def test_a_step_that_reads_a_file_of_a_list_explains_a_part():
    step, up = {"runs": [{"command": "sort {fact:listed}"}]}, _listed_up("docs/a.md", "docs/b.md")
    assert [rules._explains(step, text, up) for text in ("docs/b.md", "`sort {fact:listed}`", "`sort docs/a.md docs/b.md`", "docs/c.md")] == [True, True, True, False]


def test_a_step_that_writes_a_file_of_a_list_writes_the_output():
    out, steps = {"path": "docs/b.md", "action": "create"}, [{"runs": [{"command": "cat x.md | tee {fact:listed}"}]}]
    assert rules._writes(out, _listed_up("docs/a.md", "docs/b.md", outputs=[out], steps=steps)) == {1}
    assert rules._writes(out, _listed_up("docs/a.md", outputs=[out], steps=steps)) == set()


def test_a_status_over_the_files_of_a_list_names_its_paths():
    errors = []
    for members in (["docs/a.md", "docs/b.md"], ["."]):
        rules._status(f"{STATUS} -- {{fact:listed}}", {}, CHECK, errors, _listed_up(*members))
    assert len(errors) == 1 and "'command' runs `git status` without typed paths" in errors[0]


@pytest.mark.parametrize("pairs", [[], [[2, 1]], [[1, 3]]])
def test_an_entry_to_a_sprint_that_runs_at_the_same_time_stays_for_the_rule_on_the_order(pairs):
    def late(spec):
        sprint = copy.deepcopy(spec["sprints"][0])
        task = sprint["sessions"][0]["tasks"][1]
        task.update(number=1, depends_on=[{"task": "QZX-S01-01-01"}])
        task["steps"][0]["reads"].append({"path": "docs/parse-notes.md", "for": "The rows"})
        sprint.update(number=2, name="Rows2", sessions=[{**sprint["sessions"][0], "tasks": [task]}])
        spec["sprints"].append(sprint)
        spec["parallel_pairs"] = pairs
        return spec
    spec = late(make_spec_2())
    task = spec["sprints"][1]["sessions"][0]["tasks"][0]
    tasks, up = [task], {"plan": spec, "sprint": spec["sprints"][1], "session": spec["sprints"][1]["sessions"][0], "config": None, "site": sp.Site(None, None, [])}
    found = rules.explained_order(tasks, "sprint[1].session[0]", up)
    assert len(found) == (pairs != [[2, 1]]) and "uses docs/parse-notes.md" in task["depends_on"][0]["why"]


# ---- what a stored value reads, and what a copy keeps

@pytest.mark.parametrize("command", [
    f"git log --oneline -- {NOTES} | wc -l > work/n", f"git diff HEAD~1 HEAD -- {NOTES} | wc -l > work/n", f"git diff HEAD~1..HEAD -- {NOTES} | wc -l > work/n", f"git blame HEAD -- {NOTES} | wc -l > work/n",
    f"git ls-tree -r HEAD {NOTES} | wc -l > work/n", f"git show HEAD -- {NOTES} | wc -c > work/n", f"git grep -c Key HEAD -- {NOTES} > work/n", f"git rev-list HEAD -- {NOTES} | wc -l > work/n",
    "rg --files docs | wc -l > work/n", "fd . docs | wc -l > work/n", "fd -e md . docs | wc -l > work/n", "rg --files -g '*.md' | wc -l > work/n"])
def test_a_count_of_commits_or_of_files_outlives_an_edit(command):
    assert _storing(command) == []


@pytest.mark.parametrize("command", [
    f"git diff -- {NOTES} | wc -l > work/n", f"git diff HEAD~1 -- {NOTES} | wc -l > work/n", f"git diff HEAD {NOTES} | wc -l > work/n", f"git blame {NOTES} | wc -l > work/n", "grep -l Key docs/*.md | wc -l > work/n",
    "rg --files docs | xargs wc -l > work/n", "fd . docs -x wc -l > work/n", "fd . docs -S +1k | wc -l > work/n", "rg Key docs | wc -l > work/n"])
def test_a_count_of_what_the_file_holds_now_is_stale_behind_an_edit(command):
    _only(_storing(command), f"{RUN}: step 2 stores the count of {NOTES}, and step 3 writes this file again")


def test_a_new_file_changes_the_number_that_each_lister_gives():
    made = [({"path": f"docs/{name}.md", "action": "create"}, k) for name, k in (("a", 1), ("b", 3))]
    for command in ("rg --files docs", "fd . docs", "fd -e md . docs", "rg --files -g '*.md' docs"):
        _only(_outputs(f"{command} | wc -l > work/n", made), f"{RUN}: step 2 stores the count of a list of files, and step 3 creates docs/b.md")
    for command in ("fd -e py . docs", "rg --files -g '*.py' docs", "git ls-tree -r HEAD docs"):
        assert _outputs(f"{command} | wc -l > work/n", made) == [], command


@pytest.mark.parametrize(("copy", "ok"), [
    ("mkdir -p work", False), ("rm -f work/before.md", False), ("touch work/before.md", False), ("chmod +x work/before.md", False), ("sleep 1", False), ("date", False), ("git fetch", False), (f"ruff check {NOTES}", False),
    ("python -m mypy src", False), ("Get-Content docs/index-notes.md", False), (f"cp {NOTES} work/other.md", False), (f"cat {NOTES} > work/other.md", False), (f"cp {NOTES} work/", True), (f"mkdir -p work && cp {NOTES} work/before.md", True),
    (f"cp {NOTES} -t work", True), (f"git show HEAD:{NOTES} > work/before.md", True), ("python tools/snapshot.py", True), ("python tools/snapshot.py --out work/before.md", True), ("python tools/snapshot.py --out work/other.md", False),
    (f"sort -o work/before.md {NOTES}", True), (f"install -m 644 {NOTES} work/before.md", True), (f"cp {NOTES} \"$COPY\"", True)])
def test_a_copy_is_a_file_that_the_check_reads(copy, ok):
    errors = _based(copy, f"diff work/before.md {NOTES}", [NOTES])
    assert errors == [] if ok else (len(errors) == 1 and "no command of this step keeps anything" in errors[0]), errors


def test_a_copy_counts_when_nobody_can_tell_what_the_check_reads():
    assert _based(f"cp {NOTES} work/other.md", f"python tools/compare.py {NOTES}", [NOTES]) == []
    assert len(_based("mkdir -p work", f"python tools/compare.py {NOTES}", [NOTES])) == 1


def test_one_index_serves_the_lint_and_the_calls_behind_it(sample, monkeypatch):
    import impact_search
    spec, made, asked, index, readers = _with_code(sample), [], [], impact_search._Index, impact_search.readers
    (sample.root / "tests" / "test_plain.py").write_text("def test_rows():\n    assert True\n", encoding="utf-8")
    sp._plan_tasks(spec)[2]["steps"][0]["runs"] = [{"command": "python -m pytest -q tests/test_plain.py", "expect": ["exit 0"]}]
    monkeypatch.setattr(impact_search, "_Index", lambda *args: made.append(args) or index(*args))
    monkeypatch.setattr(impact_search, "readers", lambda path, **more: asked.append(path) or readers(path, **more))
    alone, shared = copy.deepcopy(spec), {}
    errors = sp.lint_spec(spec, TEMPLATES, sample.root, config=sample.config, shared=shared)
    assert len(made) == 1 and asked == ["src/named.py"] and "depends_on" in sp._plan_tasks(spec)[2]
    found = (pf.resolve(spec, sample.config, sample.root, shared=shared), pf.edges(spec, root=sample.root, shared=shared), pf.to_core(spec, sample.root, shared=shared))
    assert len(made) == 1 and "lib/other.py" in asked and len(asked) == len(set(asked))  # the file that the lint left out is searched behind it
    assert errors == sp.lint_spec(alone, TEMPLATES, sample.root, config=sample.config)
    assert found == (pf.resolve(alone, sample.config, sample.root), pf.edges(alone, root=sample.root), pf.to_core(alone, sample.root))


@pytest.mark.parametrize(("copy", "check", "ok"), [
    (f"cp {NOTES} work/index-notes.md", "for f in index-notes.md; do diff work/$f docs/$f; done", True), (f"cp {NOTES} work/before.md", f"OLD=work/before.md; diff $OLD {NOTES}", True),
    (f"cp {NOTES} work/before.md", f"diff \"$PWD/work/before.md\" {NOTES}", True), ("mkdir -p work", f"diff $OLD {NOTES}", False), (f"wc -l {NOTES}", f"diff $OLD {NOTES}", False),
    (f"cp {NOTES} work/other.md", f"diff work/before.md {NOTES}; test $? -eq 1", False),
    ("touch work/stamp", "find docs -newer work/stamp -name '*.md'", True), ("touch work/stamp", f"test {NOTES} -nt work/stamp", True), ("touch work/stamp", f"[ work/stamp -ot {NOTES} ]", True),
    ("mkdir -p work && touch work/stamp", f"test {NOTES} -nt \"$STAMP\"", True), ("date > work/stamp", "find docs -newer work/stamp -name '*.md'", True), ("touch work/stamp", "python tools/newer.py work/stamp docs", True),
    ("touch work/other", "find docs -newer work/stamp -name '*.md'", False), ("touch work/before.md", f"diff work/before.md {NOTES}", False), ("touch work/stamp", "python tools/newer.py docs", False)])
def test_a_check_that_names_the_earlier_state_in_another_way_finds_it(copy, check, ok):
    errors = _based(copy, check, [NOTES])
    assert errors == [] if ok else (len(errors) == 1 and "no command of this step keeps anything" in errors[0]), errors


@pytest.mark.parametrize(("copy", "ok"), [
    ("robocopy docs work/before /E", True), ("xcopy docs work\\before /E /I", True), ("robocopy docs work/before index-notes.md", True), ("robocopy docs work/before", True), ("Copy-Item docs work/before -Recurse -ErrorAction Stop", True),
    ("Copy-Item -ErrorAction Stop docs work/before", True), ("Copy-Item -Path docs work/before", True), ("Copy-Item -Path docs -Dest work/before -ErrorAction Stop", True), ("copy docs work/before /Y", True),
    ("robocopy docs work/other /E", False), ("xcopy docs work\\other /E /I", False), ("Copy-Item docs work/other", False), ("Copy-Item -Path docs -Destination work/other -ErrorAction Stop", False)])
def test_a_copy_by_a_windows_command_goes_to_its_target(copy, ok):
    def change(task):
        task.update(shell="powershell", changes=[], outputs=[{"path": NOTES, "action": "edit", "adds_bytes": 40, "holds": [{"name": "rows", "from": "step 2"}]}],
                    steps=[{"text": "Keep.", "runs": [{"command": copy, "expect": ["exit 0"]}]}, {"text": "Edit."}, {"text": "Compare.", "checks": ["C1"], "if_fails": "Report"}])
    errors = [error for error in _checking("git diff --no-index work/before docs", change, base="copy in step 1") if "'base'" in error]
    assert errors == [] if ok else (len(errors) == 1 and "no command of this step keeps anything" in errors[0]), errors


def test_a_copy_with_an_option_behind_its_target_counts():
    assert _based("rsync -a docs/ work/before --exclude .git", "diff -r work/before docs", [NOTES]) == []
    assert len(_based("rsync -a docs/ work/other", "diff -r work/before docs", [NOTES])) == 1


@pytest.mark.parametrize(("command", "stale"), [
    ("rg --files -t py docs", False), ("rg --files docs -g '!*.md'", False), ("rg --files docs --glob='*.py'", False), ("rg --files docs -g '*.{py,txt}'", False), ("fd '\\.py$' docs", False), ("fd parse docs", False), ("fd -e py -e txt . docs", False),
    ("fd . docs -E '*.md'", False), ("find docs -type d", False), ("find docs ! -name '*.md'", False), ("find docs -regex '.*py'", False), ("find docs -name '*.py' -o -name '*.txt'", False), ("find . -maxdepth 1 -name '*.md'", False),
    ("git ls-files docs ':!docs/b.md'", False), ("git ls-files docs ':!*.md'", False),
    ("rg --files docs -g '!*.py'", True), ("rg --files docs --glob='*.md'", True), ("rg --files --hidden --sort path docs", True), ("rg --files docs -g '*.py' -g '*.md'", True), ("fd '\\.md$' docs", True), ("fd -H -t f . docs", True), ("fd -e py -e md . docs", True),
    ("fd -e md", True), ("find docs -type f \\( -name '*.py' -o -name '*.md' \\)", True), ("find docs -maxdepth 1 -type f -print", True), ("find docs ! -name '*.py'", True), ("git ls-files docs ':!docs/c.md'", True), ("git ls-files ':!src'", True)])
def test_a_filter_decides_whether_a_new_file_changes_the_number(command, stale):
    made = [({"path": f"docs/{name}.md", "action": "create"}, k) for name, k in (("a", 1), ("b", 3))]
    errors = _outputs(f"{command} | wc -l > work/n", made)
    assert len(errors) == stale and all("step 3 creates docs/b.md" in error for error in errors), errors


def test_a_list_that_leaves_the_edited_file_out_hands_it_to_no_measure():
    assert _storing("rg --files docs -g '!*.md' | xargs wc -l > work/n") == [] == _storing("find docs ! -name '*.md' -exec wc -l {} + > work/n")
    assert len(_storing("rg --files docs -g '!*.py' | xargs wc -l > work/n")) == 1


@pytest.mark.parametrize(("command", "stale"), [
    ("ls -l docs", True), ("ls -p docs", True), ("ls -i docs", True), ("ls -1 docs", True), ("ls -d docs/*.md", True), ("ls -ld docs/*", True), ("tree -a docs", True), ("Get-ChildItem docs -File", True),
    ("ls -I '*.md' docs", False), ("ls -lI'*.md' docs", False), ("ls --ignore='*.md' docs", False), ("ls -d docs", False), ("ls -d docs/*/", False), ("tree -P '*.py' docs", False), ("tree -L 1 docs", False), ("tree -d docs", False), ("Get-ChildItem docs -Exclude *.md", False),
    ("Get-ChildItem docs -Directory", False), ("Get-ChildItem docs -Hidden", False),
    ("find docs -mindepth 1 -type f", True), ("find docs -name '*.md' -printf '%f\\n'", True), ("find . -path './docs/*'", True), ("find . -path '*/docs/*.md'", True), ("find docs -path 'docs/*.md' -type f", True),
    ("rg --files -g 'docs/**/*.md'", True), ("rg --files -g '**/*.md'", True), ("rg --files -g 'docs/**'", True), ("rg --files -g '/docs/*.md'", True), ("rg --files docs -g '**/docs/*.md'", True),
    ("find docs -mindepth 2 -type f", False), ("find . -path './src/*'", False), ("find . -path './docs/*' -prune -o -name '*.md'", False), ("find . -path './docs/*' -name '*.py'", False), ("find src -path '*/docs/*'", False),
    ("rg --files -g 'src/**/*.md'", False), ("rg --files -g '**/*.py'", False), ("rg --files src -g 'docs/**'", False), ("rg --files -g 'docs/**' -g '!docs/b.md'", False), ("rg --files -g '!docs/b.md' -g 'docs/**'", False),
    ("rg --files -g '**/.md'", False)])
def test_an_ordinary_option_of_a_list_hides_no_new_file(command, stale):
    made = [({"path": f"docs/{name}.md", "action": "create"}, k) for name, k in (("a", 1), ("b", 3))]
    errors = _outputs(f"{command} | wc -l > work/n", made)
    assert len(errors) == stale and all("step 3 creates docs/b.md" in error for error in errors), errors


@pytest.mark.parametrize("command", ["rg --files -g '**/a.md'", "rg --files -g 'a.md'", "find docs -name a.md"])
def test_a_name_in_a_list_is_no_ending_of_a_longer_name(command):
    for later, stale in (("docs/beta-a.md", False), ("docs/deep/a.md", True)):
        made = [({"path": path, "action": "create"}, k) for path, k in (("docs/a.md", 1), (later, 3))]
        assert len(_outputs(f"{command} | wc -l > work/n", made)) == stale, later


@pytest.mark.parametrize(("command", "stale"), [("rg --files -g 'docs/*.md'", False), ("rg --files -g 'docs/**/*.md'", True), ("find . -path './docs/*.md'", True)])
def test_a_star_of_rg_stays_in_its_folder(command, stale):
    made = [({"path": path, "action": "create"}, k) for path, k in (("docs/a.md", 1), ("docs/deep/b.md", 3))]
    assert len(_outputs(f"{command} | wc -l > work/n", made)) == stale
