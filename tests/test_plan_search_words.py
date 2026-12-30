"""Tests for scripts/plan_search_words.py: which text a check searches, and whether the check wants it there.

The cases of whole plans stand in test_plan_producer_rules.py.
"""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_search_words as rules
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import _one
from test_plan_producer_rules import NOTES, _checked, _planned

sample = base.sample


@pytest.mark.parametrize("command", [f'grep -c "$NAME" {NOTES}', f"grep -c -f words.txt {NOTES}", f"grep -cE 'Key(' {NOTES}"])
def test_a_pattern_that_nobody_can_take_apart_owes_a_typed_writer(sample, command):
    _one(_checked(sample, command, ">= 1")[1], "the build cannot take this pattern apart")
    assert _checked(sample, command, ">= 1", literal_from=["step 1"])[1] == []


@pytest.mark.parametrize("command", [f"grep -c '^## ' {NOTES}", f"grep -vc '^Keys' {NOTES}", f"wc -l {NOTES}", f"grep -c '' {NOTES}"])
def test_a_command_that_waits_for_no_words_needs_no_producer(sample, command):
    check, errors = _checked(sample, command, ">= 1")
    assert errors == [] and "literal_from" not in check


@pytest.mark.parametrize(("pattern", "line", "ok"), [
    ("^* Keys", "* Keys", True), ("^* Keys", "Keys", False), (r"\(* Keys\)", "* Keys", True), (r"zz\|* Keys", "* Keys", True), (r"\(^* Keys\)", "- Keys", False),
    ("a* Keys", "aa Keys", True), ("a* Keys", "a* Keys", False), ("^** Keys", "** Keys", True), (r"^\+ Keys", "+ Keys", True), (r"a\+ Keys", "aa Keys", True),
    (r"^\{2\} Keys", "{2} Keys", True), ("a^* Keys", "a^^ Keys", True), ("a^* Keys", "a^* Keys", False), ("* Keys", "* Keys", True)])
def test_a_sign_without_a_thing_to_repeat_stands_for_itself(pattern, line, ok):
    assert (rules._compiled(f"^(?:{rules._python_re(pattern, set(), 'grep')})$").search(line) is not None) is ok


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


@pytest.mark.parametrize(("command", "expect", "refused"), [
    *((command, expect, True) for command, expect in (
        (f"grep -c TODO {NOTES}", "= 0"), (f"! grep -q TODO {NOTES}", "exit 0"), (f"grep -q TODO {NOTES}", "exit 1"), (f"grep TODO {NOTES}", "empty"), ("grep -rc TODO docs", "= 0"),
        (f"cat {NOTES}", 'not "TODO"'), ("cd docs && grep -c TODO index-notes.md", "= 0"), (f"grep -c TODO < {NOTES}", "= 0"), ("rg TODO docs", "empty"),
        (f"grep -n --color=never TODO {NOTES} 2>/dev/null", "empty"), ("grep -c TODO docs/*.md", "= 0"), (f"grep -c -m 1 '^TODO rows ok$' {NOTES}", "= 0"))),
    *((command, expect, False) for command, expect in (
        (f"grep TODO {NOTES} | grep -v ok", "empty"), (f"head -1 {NOTES} | grep -c TODO", "= 0"), (f"tail -n 1 {NOTES} | grep -c TODO", "= 0"), (f"sed -n '1,1p' {NOTES}", 'not "TODO"'),
        (f"head -1 {NOTES}", 'not "TODO"'), (f"cat {NOTES} | head -1", 'not "TODO"'), ("grep -rn TODO --include='*.py' docs", "empty"), ("grep -rc TODO --exclude=index-notes.md docs", "= 0"),
        ("rg TODO -g '*.py' docs", "empty"), (f"grep -q TODO {NOTES}", ["exit 0", "empty"]), (f"grep TODO {NOTES} > build/x.txt", "empty"), ("grep -c TODO docs", "= 0"),
        (f"grep -c TODO {NOTES} | tail -1", "= 0"), (f"if true; then grep -c TODO {NOTES}; fi", "= 0"), (f"grep TODO {NOTES}", 'not "TODO"')))])
def test_only_a_search_that_alone_reads_the_whole_file_proves_that_a_text_is_absent(sample, command, expect, refused):
    plan = {"files": {NOTES: "# Notes\n\nKeys\n"}, "changes": [{"kind": "add", "old": None, "new": "TODO rows ok", "after": "# Notes"}]}
    errors = _planned(sample, plan, command, expect, None)[1]
    assert [("wants it absent, and step 1 writes it" in error) for error in errors] == [True] * refused, errors


@pytest.mark.parametrize("command", [f"rg -Uc '^Key$\\nOrder' {NOTES}", f"grep -Pzo 'Key\\nOrder' {NOTES}"])
def test_a_search_over_several_lines_reads_the_whole_text(sample, command):
    (sample.root / NOTES).write_text("# Notes\n\nKey\nOrder\n", encoding="utf-8")
    check, errors = _checked(sample, command, "exit 0", passes_on="Key\nOrder")
    assert errors == [] and check["literal_from"] == [f"today: {NOTES}"]
    _one(_checked(sample, command, "exit 0", passes_on="Order\nKey")[1], "'passes_on' is")
    assert _checked(sample, command.replace("-Uc", "-c").replace("-Pzo", "-Po"), "exit 0", passes_on="Key\nOrder")[1]


# ---- who gives the exit code, and what `expect` demands

SAMPLE = {"literal_from": ["step 1"], "fails_on": "Key", "fails_with": "1"}


def _told(sample, command, expect, passes_on="Rows only"):
    """The check refuses this sample."""
    return any("'passes_on' is" in error for error in _checked(sample, command, expect, passes_on=passes_on, **SAMPLE)[1])


@pytest.mark.parametrize("command", [
    "grep -q Key {} && { echo bad; exit 1; }; exit 0", "grep -q Key {}; test $? -eq 1", "grep -c Key {} | grep -qx 0", "grep -q Key {} && false", "grep -q Key {} && exit 1 || exit 0",
    "grep -q Key {}; [ $? -ne 0 ]", "grep -q Key {}; rc=$?; [ $rc -eq 1 ]", "rc=0; grep -q Key {} && rc=1; exit $rc", "grep -c Key {} | awk '{exit $1}'", "grep Key {} | wc -l | grep -qx 0",
    "grep -c Key {} | xargs test 0 -eq", "grep -q Key {} && (echo bad; exit 2); exit $?", "grep -q Key {}; exit $((1 - $?))", "grep -q Key {}; exit 0", "if grep -q Key {}; then exit 1; fi"])
def test_a_search_whose_exit_code_another_command_sets_owes_no_sample(sample, command):
    assert not _told(sample, command.replace("{}", NOTES), "exit 0")


@pytest.mark.parametrize("command", [
    "grep -q Key {} || exit 1", "grep -q Key {} || { echo lost; exit 1; }; exit 0", "grep -q Key {} && echo ok", "grep -q Key {} && ! grep -q Lost {}", "grep -q Key {}; test $? -eq 0", "grep -q Key {}; exit $?", "grep -q Key {} && test -f README.md",
    "rc=0; grep -q Key {} || rc=1; exit $rc", "set -e; grep -q Key {}; echo ok", "grep Key {} | head -1", "cd . && grep -q Key {}", "for k in 1 2; do grep -q Key {} || exit 1; done", "(grep -q Key {} || exit 1) && echo ok"])
def test_a_search_that_must_hit_for_the_exit_code_still_owes_a_sample(sample, command):
    assert _told(sample, command.replace("{}", NOTES), "exit 0") and not _told(sample, command.replace("{}", NOTES), "exit 0", "Key")


@pytest.mark.parametrize(("command", "expect", "owed"), [
    ("grep -c Key {}", [">= 1", "<= 3"], True), ("grep -c Key {}", ["<= 3", "exit 0"], True), ("grep -c Key {}", ["<= 3", "= 2"], True), ("grep Key {}", ['has "Key"', "same as {fact:row_size}"], True),
    ("grep Key {} | wc -l", ["<= 3", "> 0"], True), ("grep -c Key {}", ["<= 3"], False), ("grep Key {} | wc -l", ["<= 3", "exit 0"], False), ("grep -c Key {}", ["<= 3", ">= 0"], False)])
def test_an_upper_limit_leaves_a_search_open_only_when_no_entry_demands_a_hit(sample, command, expect, owed):
    assert _told(sample, command.format(NOTES), expect) is owed
    lacks = _checked(sample, command.format(NOTES).replace("Key", "Lost"), [entry.replace("Key", "Lost") for entry in expect])[1]
    assert any("the check searches \"Lost\"" in error for error in lacks) is owed


@pytest.mark.parametrize(("command", "text", "ok"), [
    ("grep -c '^## Key Order$' {}", "## Key Order\r\nRows", True), ("grep -c '^## Key Order$' {}", "## Key Orders\r\nRows", False), ("rg -Uc 'Key\\nOrder' {}", "Key\r\nOrder", True),
    ("rg -U --multiline-dotall -c 'Key.*Order' {}", "Key\nx\nOrder", True), ("rg -U -c 'Key.*Order' {}", "Key\nx\nOrder", False), ("rg --multiline-dotall -c 'Key.*Order' {}", "Key\nx\nOrder", False),
    ("rg -U --multiline-dotall --no-multiline-dotall -c 'Key.*Order' {}", "Key\nx\nOrder", False), ("rg -U --multiline-dotall -c 'Key.*Order' {}", "Order\nKey", False)])
def test_a_sample_is_read_with_its_line_ends_and_the_dot_of_the_command(sample, command, text, ok):
    assert _told(sample, command.format(NOTES), "exit 0", text) is not ok


def test_a_list_of_files_by_rg_searches_no_text(sample):
    assert rules._searches({"command": "rg --files docs | wc -l", "expect": ["= 2"]}, {"plan": {}, "task": {}}, "") == []


@pytest.mark.parametrize("command", [
    "python tools/key.py --bad; test $? -eq 2 && grep -q Key {}", "python tools/key.py --bad; rc=$?; [ $rc -eq 3 ] && grep -q Key {}", "python tools/key.py; test $? -eq 0 && grep -q Key {}",
    "python tools/key.py --bad; [ $? -ne 2 ] && exit 1; grep -q Key {}", "python tools/key.py --bad; if [ $? -ne 2 ]; then exit 1; fi; grep -q Key {}", "python tools/key.py --bad; if [ $? -eq 2 ]; then grep -q Key {}; else exit 1; fi",
    "(python tools/key.py --bad); test $? -eq 2 && grep -q Key {}", "out=$(python tools/key.py --bad); test $? -eq 2 && grep -q Key {}", "python tools/key.py --bad; rc=$((1 - $?)); [[ $rc -lt 0 ]] && grep -q Key {}",
    "grep -q Lost README.md; test $? -eq 1 && grep -q Key {}"])
def test_a_search_behind_the_exit_code_of_another_command_still_owes_a_sample(sample, command):
    assert _told(sample, command.replace("{}", NOTES), "exit 0") and not _told(sample, command.replace("{}", NOTES), "exit 0", "Key")


@pytest.mark.parametrize("command", [
    "grep -q Key {}; rc=$?; python tools/key.py --bad; test $? -eq 2 && [ $rc -eq 1 ]", "python tools/key.py --bad; grep -q Key {}; test $? -eq 1", "grep -q Key {} && echo bad; test $? -eq 1",
    "python tools/key.py --bad; rc=$?; grep -q Key {}; exit $rc"])
def test_the_exit_code_of_the_search_itself_stays_known_beside_another_command(sample, command):
    assert not _told(sample, command.replace("{}", NOTES), "exit 0")


@pytest.mark.parametrize(("command", "listing"), [
    ("find docs -mindepth 1 -printf '%f' -name '*.md'", (["*.md"], [], None)), ("find . -path './docs/*'", (["./docs/*"], [], None)), ("find . -path 'docs/*'", None), ("rg --files -g '**/*.md'", (["*.md"], [], None)),
    ("rg --files -g 'docs/*.md'", (["docs/*.md"], [("path", "docs/*/*.md")], None)), ("rg --files -g 'docs/*.md' -g 'src/*.md'", None), ("rg --files -g 'docs/'", None), ("rg --files -g 'docs/**' -g 'src/**'", (["docs/**", "src/**"], [], None)),
    ("ls -l docs", ([], [], None)), ("ls -ld docs/*.md", ([], [], 0)), ("tree -L 2 docs", None), ("ls -I x docs", None)])
def test_the_filters_of_a_list(command, listing):
    part, = sp._scan(command, False).parts
    assert rules._listing(part) == listing


@pytest.mark.parametrize(("name", "starts", "keys"), [
    ("*.md", {"docs"}, {"docs/*.md"}), ("a.md", {"."}, {"a.md", "*/a.md"}), ("a.md", {"docs"}, {"docs/a.md", "docs/*/a.md"}), ("docs/**/*.md", {"."}, {"docs/**/*.md", "docs/*.md"}), ("docs/**", {"src"}, set()), ("./docs/*", {"docs"}, {"docs/*"}), ("*/docs/*", {"."}, {"*/docs/*", "docs/*"})])
def test_the_files_of_a_list_have_the_glob_of_their_path(sample, name, starts, keys):
    up = list(pf._walk(sample.derived()[0], sample.config, sample.root))[1][2]
    assert rules._listed_keys([name], starts, "", up) == keys


@pytest.mark.parametrize(("command", "line", "ok"), [
    ("grep -c 'the {fact:late} rows'", "the {fact:late} rows", True), ("grep -cE 'the {fact:late} (rows|keys)'", "the {fact:late} keys", True), ("rg -c 'the {claim:K1} rows'", "the {claim:K1} rows", True),
    ("grep -cF 'the {census:C1} rows'", "the {census:C1} rows", True), (r"grep -cE '\bthe {fact:late}\b'", "of the {fact:late} rows", True), (r"grep -c '\<{fact:late}\>'", "the {fact:late} rows", True),
    (r"grep -cE '{fact:late}\b'", "the {fact:late}th row", False), ("grep -cw '{fact:late} rows'", "the {fact:late} rows", True), ("grep -c 'the {fact:late} rows'", "the {fact:last} rows", False),
    ("grep -c 'the {fact:late} rows'", "the 20 rows", False), ("grep -cE 'the {fact:a.b} rows'", "the {fact:axb} rows", False)])
def test_a_citation_without_a_value_stands_for_its_own_signs(sample, command, line, ok):
    up = next(up for kind, _at, up in pf._walk(sample.merged(), sample.config, sample.root) if kind == "task")
    [search] = rules._searches({"command": f"{command} {NOTES}", "expect": ["= 1"]}, up, "")
    assert (search.form.search(line) is not None) is ok and "{" in search.shown


def test_a_citation_beside_a_variable_of_the_shell_stays_open(sample):
    _one(_checked(sample, f'grep -c "{{fact:late}} $NAME" {NOTES}', ">= 1")[1], "the build cannot take this pattern apart")
