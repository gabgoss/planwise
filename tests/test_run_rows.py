"""The rows and the files that a command really hits: what `count_unit` and the state `rows` refuse, and what `match_set` lists."""

import pytest
from check_runs import read_runs
from run_copies import open_copies
from run_rows import count_unit, match_set
from run_samples import (
    check,
    guard,  # noqa: F401  -- the fixture runs for every test here
    only,
    plan,
    repository,
    runs,
    task,
)

TWELVE = "# T\n\n| File | Lines |\n| --- | --- |\n" + "".join(f"| f{k}.py | {k} |\n" for k in range(12))
PIPES = "# P\n\n| Name | Form |\n| --- | --- |\n| one | `a|b` |\n| two | `c` |\n| three | `d` |\n"
FILES = {"docs/table.md": TWELVE, "docs/pipes.md": PIPES, "docs/list.md": "# List\n\n- first\n- second\n- other\n", "parts/a.md": "x\n", "parts/b.md": "x\n", "parts/index.txt": "x\n",
         "docs/twice.md": "# A\n\n## Rows\n\none\n\n# B\n\n## Rows\n\ntwo\n", "tests/test_a.py": "def test_one():\n    pass\n\n\ndef test_two():\n    pass\n", "src/a.py": "x = 1\n",
         "cells/n.md": "x x\nx\n", "cells/m.md": "x\n"}
EDIT = {"outputs": [{"path": "docs/table.md", "action": "edit", "holds": [{"name": "File", "kind": "column"}], "rows": ["File: >= 1"]}]}
PIPED = {"outputs": [{"path": "docs/pipes.md", "action": "edit", "holds": [{"name": "Name", "kind": "column"}], "rows": ["Name: >= 1"]}]}


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    """A repository that no case changes."""
    return repository(tmp_path_factory.mktemp("rows") / "project", FILES)


@pytest.fixture
def bodies(tmp_path):
    (tmp_path / "bodies").mkdir()
    return tmp_path / "bodies"


def counted(repo, command, expect, own, **criterion):
    row = {**check(command, expect, fails_on="no row"), **criterion}
    with open_copies([repo], root=repo) as copies:
        return [(one["check"], one["message"]) for one in count_unit(row["checks"][0], spec=plan(task(criteria=[row], **own)), copies=copies)]


# ---- the rows of a table

@pytest.mark.parametrize(("command", "expect"), [("grep -c '^|' docs/table.md", "= 14"), ("grep '^|' docs/table.md | wc -l", "= 14"), ("sed -n '/^|/p' docs/table.md | wc -l", "= 14"), ("grep -c '^|' docs/table.md", ">= 2")])
def test_a_count_with_the_header_is_refused_and_its_lines_are_named(shared, command, expect):
    only(counted(shared, command, expect, EDIT), "wrong-rows", "12 rows", "`| File | Lines |`", "`| --- | --- |`")


def test_an_output_without_rows_names_no_count(shared):
    own = {"outputs": [{"path": "docs/table.md", "action": "edit", "holds": [{"name": "File", "kind": "column"}]}]}
    assert counted(shared, "grep -c '^|' docs/table.md", "= 14", own) == []


@pytest.mark.parametrize(("command", "expect"), [
    ("grep -c '^| f' docs/table.md", "= 12"), ("grep -c '^|' docs/table.md", ">= 3"), ("grep -c '^| f1' docs/table.md", "= 3"), ("grep -c '^| File' docs/table.md", "= 1"),
    ("grep -c '^#' docs/table.md", "= 1"), ("grep -c 'zzz' docs/table.md", "= 0"), ("grep -c '^|' docs/table.md", "<= 99")])
def test_a_correct_count_passes(shared, command, expect):
    assert counted(shared, command, expect, EDIT) == []


def test_a_pipe_inside_a_code_span_is_no_cell(shared):
    only(counted(shared, "grep -cE '^([|] [^|]+){2}[|]$' docs/pipes.md", "= 4", PIPED), "wrong-rows", "`| one | `a|b` |`")
    assert counted(shared, "grep -cE '^[|] (one|two|three) ' docs/pipes.md", "= 3", PIPED) == []
    only(counted(shared, "grep -c '^|' docs/pipes.md", "= 5", PIPED), "wrong-rows", "3 rows")


def test_the_table_of_a_new_file_is_that_of_the_stand_in(shared):
    own = {"outputs": [{"path": "docs/new.md", "action": "create", "holds": [{"name": "## Files"}, {"name": "File", "kind": "column"}, {"name": "Lines", "kind": "column"}], "rows": ["File: >= 1"]}]}
    only(counted(shared, "grep -c '^|' docs/new.md", ">= 1", own), "wrong-rows", "`| File | Lines |`")
    assert counted(shared, "grep '^|' docs/new.md | grep -cvE '^[|] (File|---)'", ">= 1", own) == []


def test_the_lines_beside_the_items_are_named(shared):
    only(counted(shared, "grep -c '^- ' docs/list.md", "= 3", {}, items=["first", "second"]), "wrong-rows", "2 rows", "`- other`")
    assert counted(shared, "grep -c '^- ' docs/list.md", "= 3", {}, items=["first", "second", "other"]) == []
    assert counted(shared, "grep -cE 'first|second' docs/list.md", "= 2", {}, items=["first", "second"]) == []
    assert counted(shared, "grep -c '^- ' docs/list.md", "= 3", {}) == []


# ---- what a selector hits

@pytest.mark.parametrize(("command", "names"), [
    ("grep -c x parts/*.md", ["parts/a.md", "parts/b.md"]), ("ls parts/[ab].md | wc -l", ["parts/a.md", "parts/b.md"]), ("cat parts/*.zzz", []), ("Glob pattern='*.md' path='parts'", ["parts/a.md", "parts/b.md"]),
    ("Glob pattern='*.zzz' path='parts'", []), ("grep -rc x parts --include='*.txt'", ["parts/index.txt"]), ("Grep pattern='x' path='parts' glob='*.txt'", ["parts/index.txt"]),
    ("python -m pytest -q tests/test_a.py::test_one", ["tests/test_a.py::test_one"]), ("python -m pytest tests -k two -q", ["tests/test_a.py::test_two"]), ("python -m pytest -q tests -k zzz", []),
    ("rm -f docs/*.tmp; grep -c x parts/*.md", ["parts/a.md", "parts/b.md"]), ("rm -f docs/*.tmp; grep -c x parts/a.md", None), ("grep -c '>x' parts/*.md", ["parts/a.md", "parts/b.md"]),
    ("grep -c x parts/a.md", None), ("grep -c 'a*b' parts/a.md", None), ("grep -c a.*b parts/a.md", None), ("echo $X/*.md", None), ("grep 'x parts/*.md", None)])
def test_the_names_that_a_selector_hits(shared, command, names):
    with open_copies([shared], root=shared) as copies:
        assert match_set(command, copies=copies) == names


def session(repo, *criteria, **more):
    return runs(repo, plan(task(criteria=list(criteria), **more.pop("own", {})), **more.pop("plan", {})), **more)


def sound(command, *expect, **more):
    """A correct invariant over the files of `parts`."""
    return check(command, *expect, **{"fails_on": "a copy without `x`", "fails_with": "", **more})


def test_each_name_stands_in_the_run_record(shared, bodies):
    assert session(shared, sound("cat parts/*.md", 'has "x"'), sound("cat parts/a.md", 'has "x"'), bodies_dir=bodies)[0] == []
    assert [row.get("evidence", {}).get("hits") for row in read_runs(bodies, "ABC", "S01-01")["records"]] == [["parts/a.md", "parts/b.md"], None]


def test_a_hit_outside_the_reads_and_the_outputs_is_foreign(shared, bodies):
    own = {"outputs": [{"path": "parts/a.md", "action": "edit"}], "steps": [{"number": 1, "text": "Read it.", "reads": [{"path": "parts/index.txt"}]}]}
    listed = {**sound("cat parts/*.md", 'has "x"'), "items": ["the first case", "the second case"]}
    assert session(shared, sound("cat parts/*", 'has "x"'), listed, own=own, bodies_dir=bodies)[0] == []
    assert [row.get("evidence", {}).get("foreign") for row in read_runs(bodies, "ABC", "S01-01")["records"]] == [["parts/b.md"], None]


def test_the_lines_and_the_matches_of_a_search_stand_in_the_record(shared, bodies):
    commands = {"grep -c x cells/n.md": "= 2", "grep 'x' cells/n.md | wc -l": "= 2", "grep -on 'x' cells/n.md | wc -l": "= 3", "grep -c '^x' cells/n.md": "= 2", "grep -c x cells/n.md cells/m.md": 'has "n.md:2"'}
    assert session(shared, *(sound(command, expect) for command, expect in commands.items()), bodies_dir=bodies)[0] == []
    found = [row.get("evidence", {}) for row in read_runs(bodies, "ABC", "S01-01")["records"]]
    assert [(one.get("lines"), one.get("matches")) for one in found] == [(2, 3)] * 3 + [(None, None)] * 2


def test_a_selector_without_a_hit_is_refused(shared):
    only(session(shared, sound("cat parts/a.md parts/*.zzz 2>/dev/null", 'has "x"'))[0], "wrong-rows", "`parts/*.zzz` hits nothing")
    assert session(shared, check("ls parts/*.tmp 2>/dev/null | wc -l", "= 0", fails_on="parts/left.tmp", fails_with="1"))[0] == []


def test_only_the_selectors_of_the_judged_part_need_a_hit(shared):
    found = session(shared, sound("rm -f docs/*.tmp; grep -c x parts/a.md", "= 1"), sound("rm -f docs/*.tmp; cat parts/a.md parts/*.zzz 2>/dev/null", 'has "x"'))[0]
    only(found, "wrong-rows", "`parts/*.zzz` hits nothing", "criteria[1]")


def test_a_set_has_to_equal_the_items(shared):
    def found(command, *items, **more):
        return session(shared, {**sound(command, 'has "x"', **more), "items": list(items)})[0]
    assert found("cat parts/*.md", "parts/a.md", "parts/b.md") == []
    only(found("cat parts/*", "parts/a.md", "parts/b.md"), "wrong-rows", "too much", "parts/index.txt")
    only(found("cat parts/*.md", "parts/a.md", "parts/b.md", "parts/index.txt"), "wrong-rows", "lacks", "parts/index.txt")
    assert found("cat parts/*.md", "the first case", "the second case") == []  # no names of files


def test_a_set_has_to_equal_the_names_of_an_output(shared):
    def found(command, *names, folder="made/"):
        own = {"outputs": [{"path": folder, "action": "create", "names_from": "names"}]}
        facts = [{"id": "names", "kind": "value", "value": list(names), "from": "assumption"}]
        return session(shared, check(command, 'not "bad"', fails_on="today"), own=own, plan={"facts": facts})[0]
    assert [row for row in found("cat made/*.md", "a.md", "b.md") if row[0] == "wrong-rows"] == []
    only([row for row in found("cat made/*.md", "a.md", "b.txt") if row[0] == "wrong-rows"], "wrong-rows", "lacks", "made/b.txt")


def test_a_part_that_stands_in_two_places_is_refused(shared):
    def found(part):
        return [row for row in session(shared, check("grep -c '^## Rows' docs/twice.md", ">= 1", fails_on="a copy without `## Rows`", fails_with="0", proves=[f"docs/twice.md {part}"]))[0] if row[0] == "wrong-rows"]
    only(found("## Rows"), "wrong-rows", "2 places", "checks[0].proves")
    only(found("## Cells"), "wrong-rows", "hits nothing")
    assert found("# A") == []
    assert found("the rows of both parts") == []


@pytest.mark.parametrize("wrong", [None, 3, [], {}, "", "x\0y", ["a"], "{n}"])
def test_no_value_of_a_wrong_form_ends_in_a_traceback(shared, wrong):
    row = check("grep -c '^|' docs/table.md", "= 14", fails_on="no", proves=wrong)
    own = {"outputs": [{"path": "docs/table.md", "action": "edit", "rows": wrong, "holds": [{"name": wrong, "kind": "column"}], "names_from": wrong}]}
    found = runs(shared, plan(task(criteria=[{**row, "items": wrong}], **own)))[0]
    assert all(isinstance(one[1], str) for one in found)
