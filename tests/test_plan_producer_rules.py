"""Tests for scripts/plan_producer_rules.py: who writes each searched text, the sample of correct output, and the growth of each output."""

import copy
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_producer_rules as rules
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import _lints, _one, _recovery, _write

sample = base.sample
NOTES, TOOL = "docs/index-notes.md", "tools/rows.py"
AT_2 = "sprint[0].session[0].task[1]"


def _checked(sample, command, expect="exit 0", task=1, **more):
    """The check of a task behind `derive`, when its first criterion has this one check, and the errors."""
    entry = [sample.task, sample.index, sample.report][task]
    entry["criteria"][0]["checks"] = [{"command": command, "expect": [expect] if isinstance(expect, str) else expect, "fails_on": "today", **more}]
    spec, errors = sample.derived()
    return sp._plan_tasks(spec)[task]["criteria"][0]["checks"][0], errors


def _status(sample, old="**Status:** OPEN", new="**Status:** COMPLETE"):
    """The second task changes the status line of its file."""
    (sample.root / NOTES).write_text(f"# Notes\n\n{old} since May\n\n## Keys\n", encoding="utf-8")
    sample.index["changes"][0].update(old=old, new=new, search="Status")


# ---- the producer of a searched text

def test_a_text_that_its_only_writer_spells_in_another_way_is_refused(sample):
    _status(sample)
    check, errors = _checked(sample, f"grep -c 'Status: DONE' {NOTES}", ">= 1")
    _one(errors, f'{AT_2}.criteria[0].checks[0]: the check searches "Status: DONE"', "'literal_from'")
    assert "literal_from" not in check


@pytest.mark.parametrize("text", ["keys_missing", "keys_missing: 0"])
def test_a_line_that_the_program_never_prints_is_refused(sample, text):
    _write(sample.root, TOOL)
    (sample.root / TOOL).write_text("print('keys_lost: 0')\n", encoding="utf-8")
    _one(_checked(sample, f"python {TOOL}", f'has "{text}"')[1], f'the check searches "{text}"')
    _one(_checked(sample, f"python {TOOL} | grep -c '{text}'", "= 1")[1], f'the check searches "{text}"')


def test_the_change_that_writes_the_text_is_its_producer(sample):
    _status(sample)
    check, errors = _checked(sample, rf"grep -c '^\*\*Status:\*\* COMPLETE' {NOTES}", ">= 1")
    assert errors == [] and check["literal_from"] == ["step 1"]
    assert check["passes_on"] == "**Status:** COMPLETE since May"


def test_a_named_part_is_the_producer(sample):
    check, errors = _checked(sample, f"grep -cE '^## Key +Order$' {NOTES}", ">= 1")
    assert errors == [] and check["literal_from"] == [f"{NOTES} ## Key Order"] and "passes_on" not in check


@pytest.mark.parametrize(("pattern", "ok"), [("^### Key Order", False), ("^## Key Orders", False), ("^# Key", False), ("## Key Order", True), ("KEY ORDER", False)])
def test_a_part_must_hold_the_pattern_letter_for_letter(sample, pattern, ok):
    assert (_checked(sample, f"grep -c '{pattern}' {NOTES}", ">= 1")[1] == []) is ok


@pytest.mark.parametrize(("pattern", "ok"), [("| Verdict |", True), ("Verdict: PASS", False), ("Verdicts", False), ("| Verdict | Row |", False)])
def test_a_column_stands_between_marks_and_nothing_else(sample, pattern, ok):
    sample.index["outputs"][0].update(holds=[{"name": "Verdict", "kind": "column", "from": "step 1"}], rows=["Verdict: >= 1"])
    assert (_checked(sample, f"grep -c '{pattern}' {NOTES}", ">= 1")[1] == []) is ok


def test_the_name_of_new_code_stands_behind_its_definition(sample):
    check, errors = _checked(sample, "grep -c '^def parse_rows' src/orchard/parse.py", "= 1", task=0)
    assert errors == [] and check["literal_from"] == ["step 1"]
    _one(_checked(sample, "grep -c '^def parse_row(' src/orchard/parse.py", "= 1", task=0)[1], "the check searches")


def test_a_file_of_today_is_the_producer(sample):
    (sample.root / NOTES).write_text("# Notes\n\n## Keys\n", encoding="utf-8")
    assert _checked(sample, f"grep -c '^## Keys' {NOTES}", "= 1") [0]["literal_from"] == [f"today: {NOTES}"]
    assert _checked(sample, "grep -rc '^## Keys' docs", ">= 1")[0]["literal_from"] == [f"today: {NOTES}"]
    assert _checked(sample, f"cat {NOTES} | grep -c '^## Keys'", "= 1")[0]["literal_from"] == [f"today: {NOTES}"]
    assert _checked(sample, f"grep '^## Keys' {NOTES}", ["exit 0", 'has "## Keys"'])[0]["literal_from"] == [f"today: {NOTES}"] * 2
    _one(_checked(sample, "grep -c '^## Keys' docs/orchard-guide.md", "= 1")[1], "the check searches")


def test_an_earlier_task_that_writes_the_file_is_the_producer(sample):
    check, errors = _checked(sample, "grep -c '^## Row Format' docs/parse-notes.md", "= 1")
    assert errors == [] and check["literal_from"] == ["QZX-S01-01-01 docs/parse-notes.md ## Row Format"]


def _later(sample):
    """The report task searches the file that the second task changes."""
    _status(sample)
    return lambda **more: _checked(sample, f"grep -c 'Status:.. OPEN' {NOTES}", ">= 1", task=2, **more)


def test_a_text_that_an_earlier_task_removes_has_no_producer_today(sample):
    search = _later(sample)
    _one(search()[1], 'the check searches "Status:.. OPEN"')
    _one(search(literal_from=[f"today: {NOTES}"])[1], f"'literal_from' says that today: {NOTES} writes", "which an earlier task takes away")
    sample.index["changes"][0].update(old="## Keys", new="## Row Keys")
    assert search()[1] == [] and search(literal_from=[f"today: {NOTES}"])[1] == []


@pytest.mark.parametrize(("source", "ok"), [("print('keys_missing: 0')\n", True), ("from words import LINE\nprint(LINE)\n", True), ("print('keys')\n", False)])
def test_a_program_of_the_repository_counts_when_its_source_holds_the_text(sample, source, ok):
    _write(sample.root, TOOL)
    (sample.root / TOOL).write_text(source, encoding="utf-8")
    (sample.root / "tools" / "words.py").write_text("LINE = 'keys_missing: 0'\n", encoding="utf-8")
    check, errors = _checked(sample, f"python {TOOL}", 'has "keys_missing"')
    assert (errors == []) is ok and check.get("literal_from") == ([f"tool: {TOOL}"] if ok else None)
    assert (_checked(sample, f"python {TOOL}", 'has "keys_missing"', literal_from=[f"tool: {TOOL}"])[1] == []) is ok


def test_a_program_from_outside_the_repository_is_taken_at_its_name(sample):
    assert _checked(sample, "python -m pytest tests/test_parse.py", 'has "1 passed"')[0]["literal_from"] == ["tool: pytest"]
    assert _checked(sample, "git log --oneline | grep -c rows", ">= 1")[0]["literal_from"] == ["tool: git"]


@pytest.mark.parametrize("command", [f'grep -c "$NAME" {NOTES}', f"grep -c -f words.txt {NOTES}", f"grep -cE 'Key(' {NOTES}"])
def test_a_pattern_that_nobody_can_take_apart_owes_a_typed_writer(sample, command):
    _one(_checked(sample, command, ">= 1")[1], "the build cannot take this pattern apart")
    assert _checked(sample, command, ">= 1", literal_from=["step 1"])[1] == []


@pytest.mark.parametrize("command", [f"grep -c '^## ' {NOTES}", f"grep -vc '^Keys' {NOTES}", f"wc -l {NOTES}", f"grep -c '' {NOTES}"])
def test_a_command_that_waits_for_no_words_needs_no_producer(sample, command):
    check, errors = _checked(sample, command, ">= 1")
    assert errors == [] and "literal_from" not in check


@pytest.mark.parametrize(("typed", "said"), [
    ("step 1", None), (f"{NOTES} ## Key Order", None), ("## Key Order", None), ("tool: sort", None), ("step 1: the key order", None),
    ("step 9", "names no step"), ("the runner", "names no step, no part"), (f"today: {NOTES}", "does not hold it"), ("today: docs/none.md", "names no file of today"),
    ("tool: tools/none.py", "names no program"), ("QZX-S01-01-01 step 1", "do not hold it"), ("tool: src/orchard/index.py", "whose source does not hold it")])
def test_a_typed_writer_must_hold_the_text(sample, typed, said):
    errors = _checked(sample, f"grep -c '^## Key Order' {NOTES}", ">= 1", literal_from=[typed])[1]
    if said:
        _one(errors, f"'literal_from' says that {typed} writes", said)
    else:
        assert errors == []


@pytest.mark.parametrize("status", ["PENDING", "IN_PROGRESS", "COMPLETE"])
def test_a_typed_writer_of_a_started_task_is_not_measured_against_its_own_work(sample, status):
    _write(sample.root, TOOL)
    _recovery(sample, "COMPLETE", status)
    for typed, said in ((f"today: {NOTES}", "does not hold it"), ("today: docs/none.md", "names no file of today"), (f"tool: {TOOL}", "whose source does not hold it")):
        errors = _checked(sample, f"grep -c 'Keys are sorted' {NOTES}", "= 0", literal_from=[typed])[1]
        if status == "PENDING":
            _one(errors, f"'literal_from' says that {typed} writes", said)
        else:
            assert errors == []
    # What the plan itself says is tested in each state.
    for typed, said in (("step 9", "names no step"), ("tool:", "names no program"), ("the runner", "names no step, no part")):
        _one(_checked(sample, f"grep -c 'Keys are sorted' {NOTES}", "= 0", literal_from=[typed])[1], said)


@pytest.mark.parametrize(("pattern", "line", "ok"), [
    ("^* Keys", "* Keys", True), ("^* Keys", "Keys", False), (r"\(* Keys\)", "* Keys", True), (r"zz\|* Keys", "* Keys", True), (r"\(^* Keys\)", "- Keys", False),
    ("a* Keys", "aa Keys", True), ("a* Keys", "a* Keys", False), ("^** Keys", "** Keys", True), (r"^\+ Keys", "+ Keys", True), (r"a\+ Keys", "aa Keys", True),
    (r"^\{2\} Keys", "{2} Keys", True), ("a^* Keys", "a^^ Keys", True), ("a^* Keys", "a^* Keys", False), ("* Keys", "* Keys", True)])
def test_a_sign_without_a_thing_to_repeat_stands_for_itself(pattern, line, ok):
    assert (rules._compiled(f"^(?:{rules._python_re(pattern, set(), 'grep')})$").search(line) is not None) is ok


def test_a_search_for_a_bullet_finds_the_change_that_writes_it(sample):
    sample.index["changes"][0]["new"] = "* Keys keep the file order."
    check, errors = _checked(sample, f"grep -c '^* Keys keep' {NOTES}", ">= 1")
    assert errors == [] and check["literal_from"] == ["step 1"]
    _one(_checked(sample, f"grep -c '^* Rows keep' {NOTES}", ">= 1")[1], "no change, part, file of today or program of the command writes this text")
    _one(_checked(sample, f"grep -cP '^* Keys keep' {NOTES}", ">= 1")[1], "the build cannot take this pattern apart")


def test_the_typed_writers_are_as_many_as_the_texts_or_one(sample):
    command, expect = f"grep -e '^## Key Order' -e Key {NOTES}", ["exit 0", 'has "Order"']
    assert _checked(sample, command, expect, literal_from=["step 1"])[1] == []
    assert _checked(sample, command, expect, literal_from=["step 1"] * 3)[1] == []
    _one(_checked(sample, command, expect, literal_from=["step 1"] * 2)[1], "has 2 entries, and the check searches 3 texts")


def test_a_text_that_must_be_absent_stands_in_the_sample_or_in_a_file_of_today(sample):
    (sample.root / NOTES).write_text("# Notes\n\nKeys are sorted.\n", encoding="utf-8")
    assert _checked(sample, f"grep -c 'are sorted' {NOTES}", "= 0")[0]["literal_from"] == [f"today: {NOTES}"]
    more = {"fails_on": "a copy with the line `lost keys`", "fails_with": "1"}
    assert _checked(sample, f"grep -c 'lost keys' {NOTES}", "= 0", **more)[1] == []
    _one(_checked(sample, f"grep -c 'lost keys' {NOTES}", "= 0")[1], "the check searches")
    _one(_checked(sample, f"grep -c 'lost keys' {NOTES}", "= 1", **more)[1], "the check searches")


def test_a_log_that_a_step_writes_holds_the_output_of_its_program(sample):
    _write(sample.root, TOOL)
    (sample.root / TOOL).write_text("print('rows read')\n", encoding="utf-8")
    sample.index["steps"][0].update(runs=[{"command": f"python {TOOL} > build/run.log"}], if_fails="Report it")
    assert _checked(sample, "grep -c 'rows read' build/run.log", "= 1")[0]["literal_from"] == [f"tool: {TOOL}"]
    _one(_checked(sample, "grep -c 'rows lost' build/run.log", "= 1")[1], "the check searches")


@pytest.mark.parametrize(("command", "expect", "ok"), [
    ("cd docs && grep -c '^## Keys' index-notes.md", "= 1", True), (f"grep -c '^## Keys' < {NOTES}", "= 1", True), ("grep -c '^## Keys' docs/*.md", ">= 1", True),
    (f"! grep -q '## Keys' {NOTES}", "exit 0", True), (f"! grep -q 'lost' {NOTES}", "exit 0", False), (f"grep -cx '## Key' {NOTES}", "= 1", False),
    (f"grep -cF 'a.b rows' {NOTES}", "= 1", True), (f"grep -cF 'a.. rows' {NOTES}", "= 1", False), (rf"grep -c 'a.b\|zzz' {NOTES}", "= 1", True),
    (f"grep -cE 'zzz|yyy' {NOTES}", "= 1", False), (f"grep -ci '^## KEYS' {NOTES}", "= 1", True), (f"sed -n '/Keys/p' {NOTES}", 'has "## Keys"', True),
    ("python -c \"print('ok rows')\"", 'has "ok rows"', True), ("python -c \"print('ok')\"", 'has "ok rows"', False), ("tools/none.sh", 'has "3 rows"', False)])
def test_each_way_to_name_a_file_or_a_program_finds_the_text(sample, command, expect, ok):
    (sample.root / NOTES).write_text("# Notes\n\n## Keys\n\n- a.b rows\n", encoding="utf-8")
    check, errors = _checked(sample, command, expect)
    assert (errors == []) is ok and ("literal_from" in check) is ok


# ---- the lines that a place puts into a file

PLUGIN, GEN, MOVED = "plugin.json", "tools/gen.py", "docs/zkeys.md"
KEYS = "# Notes\n\nKeys are sorted.\n\n## Keys\n\nOne key for each row.\n\n### Sub\n\nThe sub text.\n\n## Order\n\nThe order text.\n"
ADDED = {"kind": "add", "old": None, "new": "## Rows\n\nThe rows of a file.\n\n### Limits\nmax: 40", "after": "## Keys"}
VERSION = {PLUGIN: '{\n  "name": "orchard",\n  "version": "1.4.0",\n  "main": "a.py"\n}\n'}
BUMP = {"outputs": [{"path": PLUGIN}], "changes": [{"old": "1.4.0", "new": "1.5.0"}]}
WORDS = ("PASS", "FAIL", "BLOCKED", "UNCERTAIN", "PARTIAL")
GRADED = {"outputs": [{"path": "docs/verdicts.md", "action": "create", "holds": [{"name": "Verdict", "kind": "column", "from": "step 1"}], "rows": ["Verdict: >= 1"]}],
          "changes": [], "verdicts": [{"name": "Verdict", "words": "{fact:grades}", "evidence": [NOTES], "recompute": "none"}]}
STATE = {**GRADED, "outputs": [{"path": "docs/verdicts.md", "action": "create", "holds": [{"name": "Status", "kind": "status", "from": "step 1"}]}],
         "verdicts": [{**GRADED["verdicts"][0], "name": "Status"}]}
MOVE = {"outputs": [{"path": MOVED, "action": "move", "moved_from": NOTES}], "changes": [{"kind": "move", "old": NOTES, "new": MOVED}]}
MERGE = {"outputs": [{"path": "docs/ab.md", "action": "create"}, {"path": "docs/a.md", "action": "delete"}, {"path": "docs/b.md", "action": "delete"}],
         "changes": [{"kind": "merge", "old": "docs/a.md and docs/b.md", "new": "docs/ab.md", "home": ["docs/ab.md", "docs/a.md", "docs/b.md"], "step": 1}]}
PAIR = {"docs/a.md": "# A\n\n## One\n\nText one.\n", "docs/b.md": "# B\n\n## Two\n\nText two.\n"}
COPY = {"outputs": [{"path": "docs/copy.md", "action": "create"}], "changes": [{"kind": "copy", "old": f"{NOTES} ## Keys", "new": "docs/copy.md"}]}
SPLIT = {"outputs": [{"path": "docs/keys.md", "action": "create"}, {"path": "docs/order.md", "action": "create"}, {"path": NOTES, "action": "delete"}],
         "changes": [{"kind": "split", "old": NOTES, "new": "docs/keys.md and docs/order.md", "home": ["docs/keys.md", "docs/order.md", NOTES], "step": 1,
                      "keeps": ["# Notes -> docs/keys.md", "## Keys -> docs/keys.md", "### Sub -> docs/order.md", "## Order -> docs/order.md"], "keeps_from": f"{NOTES} headings"}]}
OUT = "python tools/gen.py | "


def _program(text, name=GEN):
    return {"files": {name: text}}


# Each row: what the plan holds, the command, `expect`, and the typed writer or None.
RIGHT = {
    "a heading inside a long new text": ({"changes": [ADDED]}, f"grep -c '^### Limits' {NOTES}", "= 1", None),
    "the first line of a long new text": ({"changes": [ADDED]}, f"grep -c '^## Rows$' {NOTES}", "= 1", None),
    "the last line as a whole": ({"changes": [ADDED]}, f"grep -cx 'max: 40' {NOTES}", "= 1", None),
    "a typed step with an anchor": ({"changes": [ADDED]}, f"grep -cE '^#{{3}} Limits$' {NOTES}", "= 1", "step 1"),
    "a line in other case": ({"changes": [ADDED]}, f"grep -ci '^### LIMITS$' {NOTES}", "= 1", None),
    "a bumped version": ({**BUMP, "files": VERSION}, f"grep -c '\"version\": \"1.5.0\"' {PLUGIN}", "= 1", None),
    "a bumped version with a typed step": ({**BUMP, "files": VERSION}, f"grep -cF '\"version\": \"1.5.0\"' {PLUGIN}", "= 1", "step 1"),
    "a bumped version as a whole line": ({**BUMP, "files": VERSION}, rf"rg -c '^\s+\"version\": \"1\.5\.0\",$' {PLUGIN}", "= 1", None),
    "two changes of one line": ({"files": {NOTES: "a: 1, b: 2\n"}, "changes": [{"old": "a: 1", "new": "a: 3"}, {"old": "b: 2", "new": "b: 4"}]}, f"grep -c '^a: 3, b: 4$' {NOTES}", "= 1", None),
    "a line without a removed word": ({"files": {NOTES: "Title (draft)\n"}, "changes": [{"kind": "remove", "old": " (draft)", "new": None}]}, f"grep -c '^Title$' {NOTES}", "= 1", None),
    "the words of a verdict": (GRADED, rf"grep -cE '\| ({'|'.join(WORDS)}) \|' docs/verdicts.md", ">= 1", None),
    "the words of a verdict with a typed part": (GRADED, r"grep -c '| PASS |' docs/verdicts.md", ">= 1", "docs/verdicts.md Verdict"),
    "the words of a verdict with a typed step": (GRADED, r"rg -c '\| (PASS|FAIL) \|' docs/verdicts.md", ">= 1", "step 1"),
    "a status line": (STATE, "grep -cE '^(PASS|FAIL)$' docs/verdicts.md", "= 1", None),
    "a moved sentence": ({**MOVE, "files": {NOTES: KEYS}}, f"grep -c 'Keys are sorted' {MOVED}", "= 1", None),
    "a moved line with a typed step": ({**MOVE, "files": {NOTES: KEYS}}, rf"grep -c '^Keys are sorted\.$' {MOVED}", "= 1", "step 1"),
    "a changed line of a moved file": ({**MOVE, "files": {NOTES: KEYS}, "changes": [*MOVE["changes"], {"old": "sorted", "new": "counted"}]}, f"grep -c '^Keys are counted' {MOVED}", "= 1", None),
    "a merged heading": ({**MERGE, "files": PAIR}, "grep -c '^## Two' docs/ab.md", "= 1", None),
    "a merged heading of the other file": ({**MERGE, "files": PAIR}, "grep -cx '## One' docs/ab.md", "= 1", "step 1"),
    "a copied section": ({**COPY, "files": {NOTES: KEYS}}, "grep -c '^### Sub' docs/copy.md", "= 1", None),
    "a member that a split sends here": ({**SPLIT, "files": {NOTES: KEYS}}, "grep -c '^One key for each' docs/keys.md", "= 1", None),
    "a member below another one in a split": ({**SPLIT, "files": {NOTES: KEYS}}, "grep -c '^The sub text' docs/order.md", "= 1", None),
    "the start of a printed line": (_program("print('rows: 3')\n"), f"{OUT}grep -c '^rows: 3'", "= 1", None),
    "a printed line as a whole": (_program("print('rows: 3')\n"), f"{OUT}grep -cx 'rows: 3'", "= 1", f"tool: {GEN}"),
    "a printed value": (_program("import sys\nn = len(sys.argv)\nprint(f'rows: {n}')\n"), f"{OUT}grep -c '^rows: 3$'", "= 1", None),
    "a printed value in the old form": (_program("n = 3\nprint('rows: %d' % n)\n"), f"python {GEN}", 'has "rows: 3"', f"tool: {GEN}"),
    "a printed value by format": (_program("n = 3\nprint('rows: {}'.format(n))\n"), f"{OUT}grep -cE '^rows: [0-9]+$'", "= 1", None),
    "two printed values": (_program("n = 3\nprint('rows:', n)\n"), rf"{OUT}rg -c '^rows: \d+$'", "= 1", None),
    "a printed object": (_program("import json\nn = 3\nprint(json.dumps({'rows': n}, indent=1))\n"), f"{OUT}grep -cE '^ *\"rows\": [0-9]+'", "= 1", None),
    "a line of a shell script": (_program('n=3\necho "rows: $n"\n', "tools/gen.sh"), "bash tools/gen.sh | grep -c '^rows: 3$'", "= 1", None),
    "a line of a node script": (_program("const n = 3;\nconsole.log(`rows: ${n}`);\n", "tools/gen.js"), "node tools/gen.js | grep -c '^rows: 3$'", "= 1", None),
    "a line that the task adds to a program": ({"files": {GEN: "n = 3\n"}, "outputs": [{"path": GEN}], "changes": [{"kind": "add", "old": None, "new": "print(f'rows: {n}')", "after": "n = 3"}]},
                                                f"{OUT}grep -c '^rows: 3$'", "= 1", None),
    "a line of code on the command line": ({}, "python -c \"print('ok rows')\" | grep -c '^ok rows$'", "= 1", None),
    "a printed value behind a name of the source": (_program("counts = {'rows_read': 3}\nfor name, n in counts.items():\n    print(f'{name}: {n}')\n"), f"{OUT}grep -c '^rows_read: 3$'", "= 1", None),
    "a line of a here-document": (_program("cat <<EOF\nrows: 3\nEOF\n", "tools/gen.sh"), "bash tools/gen.sh | grep -cx 'rows: 3'", "= 1", None),
    "a script of the plugin": ({}, "python {plugin_root}/scripts/lint_markdown.py docs", 'has "0 findings"', None),
    "a script of the plugin with a typed path": ({}, "python {plugin_root}/scripts/lint_markdown.py docs", 'has "0 findings"', "tool: {plugin_root}/scripts/lint_markdown.py"),
    "a script of the plugin with a typed name": ({}, "python {plugin_root}/scripts/lint_markdown.py docs", 'has "0 findings"', "tool: lint_markdown.py"),
    "a script below the home folder": ({}, "python ~/bin/x.py | grep -c '^3 rows'", "= 1", None),
    "a program with an absolute path": ({}, "/opt/tools/count docs", 'has "3 rows"', "tool: /opt/tools/count"),
    "a program of a package folder": ({}, "./node_modules/.bin/eslint src", 'has "0 problems"', None),
}
CUT = {"files": {NOTES: KEYS}, "changes": [{"old": "Keys are sorted.", "new": "Keys keep the file order."}]}
STATUS = {"files": {NOTES: "# Notes\n\n**Status:** OPEN\n"}, "changes": [{"old": "**Status:** OPEN", "new": "**Status:** COMPLETE"}]}
OTHER = {"files": {NOTES: KEYS, "docs/b.md": "# B\n"}, "outputs": [{"path": NOTES}, {"path": "docs/b.md"}],
         "changes": [{**ADDED, "home": ["docs/b.md"], "step": 1}, {"old": "Keys are sorted.", "new": "Keys keep the file order.", "home": [NOTES], "step": 1}]}
WRONG = {
    "a status in another spelling": (STATUS, f"grep -c 'Status: DONE' {NOTES}", ">= 1", None),
    "a status in another spelling with a typed step": (STATUS, f"grep -cF 'Status: DONE' {NOTES}", ">= 1", "step 1"),
    "a version that nobody writes": ({**BUMP, "files": VERSION}, f"grep -c '\"version\": \"1.6.0\"' {PLUGIN}", "= 1", None),
    "a line that the program never prints": (_program("print('keys_lost: 0')\n"), f"python {GEN}", 'has "keys_missing"', None),
    "a line that the program never prints with a typed tool": (_program("print('keys_lost: 0')\n"), f"{OUT}grep -c '^keys_missing'", "= 1", f"tool: {GEN}"),
    "another word in front of a printed value": (_program("n = 3\nprint(f'rows: {n}')\n"), f"{OUT}grep -c '^keys_missing: 3'", "= 1", None),
    "a program that prints only a value": (_program("n = 3\nprint(n)\n"), f"{OUT}rg -c '^keys_missing'", "= 1", f"tool: {GEN}"),
    "a heading of another level": ({"changes": [ADDED]}, f"grep -c '^## Limits' {NOTES}", "= 1", None),
    "a mark that the line does not have": ({"changes": [ADDED]}, f"grep -c '^- max: 40' {NOTES}", "= 1", "step 1"),
    "an end that the line does not have": ({"changes": [ADDED]}, f"grep -cx 'The rows' {NOTES}", "= 1", None),
    "a changed line with another start": ({**BUMP, "files": VERSION}, f"rg -c '^\"version\": \"1.5.0\"' {PLUGIN}", "= 1", None),
    "a printed line with another start": (_program("print('rows: 3')\n"), f"{OUT}grep -c '^ows: 3'", "= 1", None),
    "a printed line with another end": (_program("n = 3\nprint(f'rows: {n} of 9')\n"), f"{OUT}grep -cE '^rows: [0-9]+ of$'", "= 1", f"tool: {GEN}"),
    "a printed line with a mark": (_program("print('rows: 3')\n"), f"{OUT}grep -cx -- '- rows: 3'", "= 1", None),
    "a column without its table": (GRADED, "grep -c '^Verdict$' docs/verdicts.md", "= 1", None),
    "a word that the verdict does not have": (GRADED, r"grep -c '| SKIPPED |' docs/verdicts.md", ">= 1", "docs/verdicts.md Verdict"),
    "a text that another file gets": (OTHER, f"grep -c '^### Limits' {NOTES}", "= 1", None),
    "a text that another file gets with a typed step": (OTHER, f"grep -c '^### Limits' {NOTES}", "= 1", "step 1"),
    "a member that a split sends elsewhere": ({**SPLIT, "files": {NOTES: KEYS}}, "grep -c '^## Order' docs/keys.md", "= 1", None),
    "a member that a split sends elsewhere with a typed step": ({**SPLIT, "files": {NOTES: KEYS}}, "grep -c 'The order text' docs/keys.md", "= 1", "step 1"),
    "a text in front of the members that a split sends away": (
        {**SPLIT, "files": {NOTES: KEYS}, "changes": [{**SPLIT["changes"][0], "keeps": ["# Notes -> stays", *SPLIT["changes"][0]["keeps"][1:]]}]}, "grep -c '^Keys are' docs/keys.md", "= 1", None),
    "a section that a copy leaves out": ({**COPY, "files": {NOTES: KEYS}}, "grep -c '^## Order' docs/copy.md", "= 1", "step 1"),
    "a text that an earlier task removes": ({**CUT, "task": 2}, f"grep -c '^Keys are sorted' {NOTES}", "= 1", None),
    "a text that an earlier task removes with a typed file": ({**CUT, "task": 2}, f"rg -c 'Keys are sorted' {NOTES}", "= 1", f"today: {NOTES}"),
    "a moved text that an earlier task removes": ({**CUT, "task": 2, "later": MOVE}, f"grep -c 'Keys are sorted' {MOVED}", "= 1", None),
    "a pattern that is no pattern": (STATUS, f"grep -cE 'Key(' {NOTES}", ">= 1", None),
    "a pattern of the shell": (STATUS, f'grep -c "$NAME" {NOTES}', ">= 1", None),
    "a missing program of the repository": ({}, "python tools/none.py", 'has "3 rows"', None),
    "a missing shell script of the repository": ({}, "bash tools/none.sh", 'has "3 rows"', None),
}


def _planned(sample, plan, command, expect, typed):
    """The check and the errors of a plan whose second or third task has these fields."""
    for name, text in plan.get("files", {}).items():
        (sample.root / name).parent.mkdir(parents=True, exist_ok=True)
        (sample.root / name).write_text(text, encoding="utf-8")
    if "verdicts" in plan:
        sample.files["S01-01"].setdefault("facts", []).append({"id": "grades", "kind": "words", "outcomes": [{"value": word} for word in WORDS]})
    place = sample.spec["sprints"][0]["sessions"]
    for task, own, fields in ((place[0]["tasks"][1], sample.index, plan), (place[1]["tasks"][0], sample.report, plan.get("later", {}))):
        if "outputs" in fields:
            task["outputs"] = [{"action": "edit", **{k: v for k, v in out.items() if k in ("path", "action", "moved_from")}} for out in fields["outputs"]]
            own["outputs"] = [{k: v for k, v in out.items() if k not in ("action", "moved_from")} for out in fields["outputs"]]
        if "changes" in fields:
            base = {"kind": "change text", "search": "x"}
            own["changes"] = [{k: v for k, v in {**base, **change}.items() if v is not None} for change in fields["changes"]]
        own.update({"verdicts": fields["verdicts"]} if "verdicts" in fields else {})
        if "changes" in fields and "step" not in str(fields["changes"]):
            for change in own["changes"]:
                change["step"] = 1
    return _checked(sample, command, expect, plan.get("task", 1), **({"literal_from": [typed]} if typed else {}))


@pytest.mark.parametrize("name", RIGHT)
def test_a_correct_check_finds_the_place_that_writes_its_line(sample, name):
    check, errors = _planned(sample, *RIGHT[name])
    assert errors == [] and len(check["literal_from"]) == 1
    # The place that the rule names passes when somebody types it.
    typed = check["literal_from"]
    assert _checked(sample, RIGHT[name][1], RIGHT[name][2], RIGHT[name][0].get("task", 1), literal_from=typed)[1] == []


@pytest.mark.parametrize("name", WRONG)
def test_a_check_for_a_line_that_nobody_writes_there_is_refused(sample, name):
    errors = _planned(sample, *WRONG[name])[1]
    assert len(errors) == 1 and ("the check searches" in errors[0] or "'literal_from' says" in errors[0]), errors


@pytest.mark.parametrize(("status", "ok"), [("PENDING", False), ("IN_PROGRESS", True), ("COMPLETE", True)])
def test_a_typed_step_of_a_started_task_is_not_measured_against_the_line_that_it_changed(sample, status, ok):
    _recovery(sample, "COMPLETE", status)
    plan = {**BUMP, "files": {PLUGIN: VERSION[PLUGIN].replace("1.4.0", "1.5.0")}}  # the disk behind the work
    assert (_planned(sample, plan, f"grep -c '\"version\": \"1.5.0\"' {PLUGIN}", "= 1", "step 1")[1] == []) is ok


@pytest.mark.parametrize(("name", "source", "ok"), [("docs/verdicts.md", "print('PASS')", True), ("build/run.log", "print('PASS')", True), (NOTES, "print('PASS')", False)])
def test_a_typed_step_may_write_a_file_that_a_command_makes(sample, name, source, ok):
    """The change stands in the program, and only a command writes the searched file."""
    outs = [{"path": GEN}] + ([{"path": name, "action": "create", "made_by": f"python {GEN}", "adds_bytes": 0}] if name.startswith("docs/v") else [])
    plan = {"files": {GEN: "n = 3\n"}, "outputs": outs, "changes": [{"kind": "add", "old": None, "new": source, "after": "n = 3", "home": [GEN], "step": 1}]}
    assert (_planned(sample, plan, f"grep -c PASS {name}", ">= 1", "step 1")[1] == []) is ok


@pytest.mark.parametrize(("pattern", "line", "ok"), [
    ("^rows: [0-9]+$", "rows: \0", True), ("^rows: [0-9]+ of", "rows: \0", True), ("^rows: x$", "rows: \0 of 9", False), ("^rows: x of 9$", "rows: \0 of 9", True),
    ("^(?:rows|cols): .{3}$", "cols: \0", True), ("^(?:rows|cols): .{3}$", "colt: \0", False), (r"\brows\b", "\0rows\0", True), (r"\brows\b", "brows 3", False),
    (r"(?<!\w)rows(?!\w)", "xrows 3", False), (r"(?<!\w)rows(?!\w)", "x rows \0", True), ("^a*b$", "aaab\0", True), ("^a{2}b$", "aaab\0", False), ("^[^:]+: x", "\0: x", True),
    (r"^\d+ rows$", "\0 rows", True), (r"^\D+ rows$", "3 rows\0", False), ("(?:a|b)*c$", "abab\0", True), ("^$", "\0", True), ("^$", "a\0", False), (r"(a)\1", "aa\0", True)])
def test_a_hole_of_a_printed_line_can_hold_each_value(pattern, line, ok):
    assert rules._fits(rules.re.compile(pattern), line) is ok


# ---- the texts that a new test compares

@pytest.mark.parametrize(("result", "ok"), [('prints "one row"', False), ('prints "parse_rows"', True), ('prints "a | b | c"', True), ("ValueError", True), ('returns "7"', True)])
def test_a_quoted_text_that_a_new_test_compares_needs_a_writer(sample, result, ok):
    sample.task["changes"][0]["cases"][0]["result"] = result
    errors = sample.derived()[1]
    if ok:
        assert errors == []
    else:
        _one(errors, "changes[0].cases[0]: 'result' compares \"one row\"", "state it in the text of the step")
        (sample.root / "tests" / "test_parse.py").write_text("def test_row():\n    pass\n", encoding="utf-8")
        assert sample.derived()[1] == []  # the test stands there today
        (sample.root / "tests" / "test_parse.py").write_text("def test_rows():\n    pass\n", encoding="utf-8")
        sample.task["steps"][0]["text"] = "Write the parser. It prints `one row`."
        assert sample.derived()[1] == []


@pytest.mark.parametrize(("new", "result", "ok"), [
    ("print(f'rows: {n}')", 'prints "rows: 3"', True), ("print('rows:', n)", 'prints "rows: 3"', True), ("print(f'rows: {n}')", 'prints "cols: 3"', False)])
def test_a_quoted_text_with_a_value_that_the_new_code_formats_has_a_writer(sample, new, result, ok):
    sample.task["changes"][0]["new"] = new
    sample.task["changes"][0]["cases"][0]["result"] = result
    errors = sample.derived()[1]
    assert errors == [] if ok else len(errors) == 1 and "'result' compares" in errors[0]


# ---- the sample of correct output

def test_a_change_whose_line_does_not_hold_the_text_is_refused(sample):
    _status(sample)
    _one(_checked(sample, rf"grep -c 'COMPLETE$' {NOTES}", ">= 1")[1], "the change writes the line \"**Status:** COMPLETE since May\", which does not hold it")


@pytest.mark.parametrize(("typed", "ok"), [("## Key Order", True), ("# Notes\n## Key Order\n", True), ("### Key Order", False), ("Key Order", False)])
def test_a_typed_sample_must_hold_the_text(sample, typed, ok):
    errors = _checked(sample, f"grep -c '^## Key Order' {NOTES}", ">= 1", passes_on=typed)[1]
    assert errors == [] if ok else len(errors) == 1 and "'passes_on' is" in errors[0]


# ---- the growth

def test_the_growth_in_lines_becomes_bytes_with_its_source(sample):
    for name in ("src/orchard/index.py", "tests/test_parse.py"):
        (sample.root / name).write_bytes(b"# Notes\n")
    (sample.root / NOTES).write_bytes((b"x" * 49 + b"\n") * 100)
    sample.index["outputs"][0]["adds_bytes"] = "20 lines"
    del sample.index["outputs"][0]["size_from"]
    parse, index, report = sample.tasks()
    assert (index["outputs"][0]["adds_bytes"], index["outputs"][0]["size_from"]) == (1000, f"20 lines x 50 bytes, the mean line of {NOTES}")
    assert (parse["outputs"][0]["adds_bytes"], parse["outputs"][0]["size_from"]) == (
        720, "90 lines x 8 bytes, the mean line of the 2 files with the ending .py, such as src/orchard/index.py")
    assert report["outputs"][0]["size_from"].startswith("20 lines x ")
    assert _lints(sample) == []


@pytest.mark.parametrize(("adds", "number", "source"), [
    ("0.5 x docs/orchard-guide.md", 200, "0.5 x 400 bytes, the size of docs/orchard-guide.md"), ("-0.25 x docs/index-notes.md", -250, "-0.25 x 1000 bytes"),
    ("0.4 x docs/index-notes.md", -600, "-0.6 x 1000 bytes"), ("10 lines like docs/orchard-guide.md", 200, "10 lines x 20 bytes, the mean line of docs/orchard-guide.md"),
    ("0.5 x reads", 500, "0.5 x 1000 bytes, the size of docs/index-notes.md"), (-30, -30, None), (0, 0, None), ("0 lines", 0, None)])
def test_each_form_of_growth_becomes_a_number(sample, adds, number, source):
    (sample.root / NOTES).write_bytes((b"x" * 49 + b"\n") * 20)
    (sample.root / "docs" / "orchard-guide.md").write_bytes((b"y" * 19 + b"\n") * 20)
    out = sample.index["outputs"][0]
    out["adds_bytes"] = adds
    del out["size_from"]
    found = sample.tasks()[1]["outputs"][0]
    assert found["adds_bytes"] == number and (found.get("size_from", "").startswith(source) if source else "size_from" not in found)


def test_the_lines_of_a_file_that_an_earlier_task_creates_have_the_mean_of_its_source(sample):
    (sample.root / "docs" / "orchard-guide.md").write_bytes((b"y" * 24 + b"\n") * 20)
    sample.task["outputs"][1].update(adds_bytes=5000, size_from="docs/orchard-guide.md")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]["path"] = "docs/parse-notes.md"
    sample.index["outputs"][0].update(path="docs/parse-notes.md", adds_bytes="10 lines")
    del sample.index["outputs"][0]["size_from"]
    out = sample.derived()[0]["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]
    assert (out["adds_bytes"], out["size_from"]) == (250, "10 lines x 25 bytes, the mean line of docs/parse-notes.md")


def _sized(sample, path, adds="20 lines", action="create", task=2):
    """The report task writes one file, and nobody types the source of its size. The result is that source and the errors of the lint about sizes."""
    place = sample.spec["sprints"][0]["sessions"]
    planned, own = ((place[0]["tasks"][1], sample.index) if task == 1 else (place[1]["tasks"][0], sample.report))
    planned["outputs"].append({"path": path, "action": action})
    own["outputs"].append({"path": path, "adds_bytes": adds, "holds": [{"name": "rows of the file", "kind": "item", "from": "step 1"}]})
    errors = [error for error in _lints(sample) if "size_from" in error or "adds_bytes" in error]
    return next(out["size_from"] for row in sp._plan_tasks(sample.derived()[0]) for out in row["outputs"] if out["path"] == path), errors


@pytest.mark.parametrize("action", ["delete", "move"])
def test_the_example_of_a_mean_line_is_a_file_that_no_earlier_task_removes(sample, action):
    (sample.root / "docs" / "aaa.md").write_text("Rows.\n", encoding="utf-8")
    planned = {"path": "docs/aaa.md", "action": "delete"} if action == "delete" else {"path": "docs/aab.md", "action": "move", "moved_from": "docs/aaa.md"}
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append(planned)
    sample.index["outputs"].append({"path": planned["path"]})
    source, errors = _sized(sample, "docs/rows.md")
    assert errors == [] and "the mean line of the 3 files with the ending .md, such as docs/index-notes.md" in source


def test_the_example_of_a_mean_line_has_a_name_that_the_lint_reads(sample):
    (sample.root / "docs" / "a b.md").write_text("Rows.\n", encoding="utf-8")
    (sample.root / "a.toml").write_text("a = 1\n", encoding="utf-8")
    (sample.root / "docs" / "a b.cfg").write_text("a = 1\n", encoding="utf-8")
    source, errors = _sized(sample, "docs/rows.md")
    assert errors == [] and "the 3 files with the ending .md, such as docs/index-notes.md" in source
    source, errors = _sized(sample, "docs/rows.cfg", task=1)  # only the file with the blank has this ending
    assert errors == [] and "the 1 files with the ending .cfg" in source


@pytest.mark.parametrize("path", ["Dockerfile", "Makefile", "docs/LICENSE", "docs/a b.xyz", "a b.xyz", "my docs/a b.xyz", "my docs/a, b", "docs/deep/a (b).md", "a;b"])
def test_the_source_of_a_new_file_of_each_name_passes_the_lint(sample, path):
    assert _sized(sample, path)[1] == []


@pytest.mark.parametrize("path", ["Makefile", "docs/a b.md", "a b.md", "my docs/a b.md", ".gitignore"])
@pytest.mark.parametrize("adds", ["20 lines", "0.5 x {}"])
def test_the_source_of_an_edited_file_of_each_name_passes_the_lint(sample, path, adds):
    (sample.root / path).parent.mkdir(exist_ok=True)
    (sample.root / path).write_text("all: rows\n" * 40, encoding="utf-8")
    source, errors = _sized(sample, path, adds.format(path), "edit")
    assert errors == [] and path in source


@pytest.mark.parametrize("path", ["Makefile", "docs/a b.md"])
def test_a_file_whose_lines_another_one_has_passes_the_lint(sample, path):
    (sample.root / path).write_text("all: rows\n" * 40, encoding="utf-8")
    assert _sized(sample, "docs/rows.md", f"20 lines like {path}")[1] == []
    sample.report["steps"][0]["reads"].append({"path": path, "for": "The rows"})
    assert _sized(sample, "docs/more.md", "0.5 x reads")[1] == []


@pytest.mark.parametrize(("cap", "said"), [("20000 bytes", "to 24000 bytes"), ("24000 bytes", None), ("23999 bytes", "to 24000 bytes"), ("479 lines", "to 480 lines"), ("480 lines", None)])
def test_a_cap_below_the_size_after_the_writers_is_refused_with_both_numbers(sample, cap, said):
    (sample.root / NOTES).write_bytes((b"x" * 49 + b"\n") * 400)
    sample.index["outputs"][0].update(cap=cap, adds_bytes=4000, size_from=NOTES)
    errors = sample.derived()[1]
    if said:
        _one(errors, f"{AT_2}.outputs[0]: 'cap' is {cap}", said)
    else:
        assert errors == []


@pytest.mark.parametrize(("status", "ok"), [("PENDING", False), ("IN_PROGRESS", True), ("COMPLETE", True)])
def test_the_work_of_a_started_task_counts_once_beside_its_cap(sample, status, ok):
    (sample.root / NOTES).write_bytes((b"x" * 49 + b"\n") * 120)
    sample.index["outputs"][0].update(cap="130 lines", adds_bytes="20 lines")
    del sample.index["outputs"][0]["size_from"]
    _recovery(sample, "COMPLETE", status)
    errors = sample.derived()[1]
    assert errors == [] if ok else len(errors) == 1 and "to 140 lines" in errors[0]


@pytest.mark.parametrize(("status", "said"), [("PENDING", "to 150 lines"), ("IN_PROGRESS", None), ("COMPLETE", "to 130 lines")])
def test_a_cap_waits_while_an_earlier_writer_is_at_work(sample, status, said):
    (sample.root / NOTES).write_bytes((b"x" * 49 + b"\n") * 120)
    sample.index["outputs"][0]["adds_bytes"] = "20 lines"
    del sample.index["outputs"][0]["size_from"]
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": NOTES, "action": "edit"})
    sample.report["outputs"].append({"path": NOTES, "adds_bytes": "10 lines", "cap": "129 lines"})
    _recovery(sample, "IN_PROGRESS", status)  # the first task writes other files, so its state says nothing here
    errors = sample.derived()[1]
    if said:
        _one(errors, "'cap' is 129 lines", said)
    else:
        assert errors == []


def test_a_split_keeps_its_share(sample):
    sample.index["outputs"][0]["adds_bytes"] = "-0.5 x docs/index-notes.md"
    del sample.index["outputs"][0]["size_from"]
    sample.index["changes"][0].update(kind="split", keeps=["Notes"], keeps_from=f"{NOTES} headings")
    assert sample.tasks()[1]["outputs"][0]["adds_bytes"] == "-0.5 x docs/index-notes.md"


def test_a_second_derive_changes_no_producer_sample_or_number(sample):
    _status(sample)
    sample.index["outputs"][0].update(adds_bytes="20 lines", cap="900 lines")
    sample.report["criteria"][0]["checks"][0].update(command=f"grep -e 'Row Format' -e '^## Keys' docs/parse-notes.md {NOTES}", expect=["exit 0", 'not "lost"'],
                                                     fails_on="a copy with `lost`", fails_with="lost")
    del sample.report["criteria"][0]["checks"][0]["expect_from"]
    _checked(sample, rf"grep -c '^\*\*Status:\*\* COMPLETE' {NOTES}", ">= 1")
    spec, errors = sample.derived()
    before = copy.deepcopy(spec)
    assert errors == [] and sp._plan_tasks(spec)[1]["criteria"][0]["checks"][0]["passes_on"]
    assert pf.derive(spec, sample.root, config=sample.config) == []
    assert spec == before
