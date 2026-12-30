"""Tests for scripts/plan_part_rules.py: the place of a named part, and the parts that a file lacks or holds more than once."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_part_rules as rules
import test_plan_fields as base
from plan_part_rules import find_part, part_span
from test_plan_fields import AT, _one, _read, _recovery, _write, make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
INDEX, LATE = "sprint[0].session[0].task[1]", "sprint[0].session[1].task[0]"
GUIDE = "docs/orchard-guide.md"


def _file(sample, path, text, newline="\n"):
    _write(sample.root, path)
    (sample.root / path).write_bytes(text.replace("\n", newline).encode("utf-8"))


def _reads(sample, path, part, step=0, **more):
    sample.task["steps"][step].setdefault("reads", []).append(_read(path, part=part, **more))


# ---- the places of a part

PAGE = """# Page

## Rows ##

One row for
each crate. A crate holds rows.

```
## Fenced
```

### Step 4: Commit

| Id | `Owner` |
|---|---|
| 1 | Ada |

## Rows by Year

> The oldest row
> comes first.

## Twice
## Twice
"""


@pytest.mark.parametrize(("part", "places"), [
    ("## Rows", [(3, 17)]), ("## Rows ##", [(3, 17)]), ("### Rows", []), ("Rows", [(3, 17)]), ("the Rows section", [(3, 17)]), ("## Fenced", []), ("## Row", []),
    ("## Twice", [(23, 23), (24, 24)]), ("Step 4", [(12, 17)]), ("Step", [(12, 12)]), ('"One row for each crate."', [(5, 6)]), ('"for  each"', [(5, 6)]), ('"One rows"', []), ('"crate"', [(6, 6), (6, 6)]),
    ('"The oldest row comes first."', [(20, 21)]), ("Owner", [(14, 14)]), ("the column `Owner`", [(14, 14)]), ("the `Own` column", []), ('"row"', [(5, 5), (20, 20)]), ("## rows", [])])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_the_place_of_a_part_of_a_page(tmp_path, part, places, newline):
    path = tmp_path / "page.md"
    path.write_bytes(PAGE.replace("\n", newline).encode("utf-8"))
    assert find_part(path, part) == places


CODE = """LIMIT = 40
LIMITS = [LIMIT]


class Table:
    def load(self, path):
        return load(path, LIMIT)

    async def close(self):
        limit = LIMIT


class Index(Table):
    def load(self, path):
        return self.close()


def load(path):
    return path


# the loader calls load
"""


@pytest.mark.parametrize(("part", "lines"), [
    ("LIMIT", [1]), ("load(path)", [18]), ("tables.load", [18]), ("load", [18]), ("Table.load", [6]), ("Index::load", [14]), ("Index.load(path)", [14]), ("Table.close", [9]), ("def load(path):", [18]), ("close()", [9]), ("Table", [5]),
    ("tables.close", [9]), ("Index.close", []), ("other.close", []), ("loader", [22]), ("loade", []), ("Tabl", []), ("class Index", [13]), ("# the loader calls load", [22]), ("`LIMITS`", [2])])
def test_the_place_of_a_symbol(tmp_path, part, lines):
    path = tmp_path / "tables.py"
    path.write_text(CODE, encoding="utf-8")
    assert [first for first, _last in find_part(path, part)] == lines


@pytest.mark.parametrize(("name", "text", "part", "lines"), [
    ("a.js", "export const load = (a) => a;\nload(1);\nload(2);\n", "load", [1]), ("a.ts", "class A {\n  load(path: string): void {\n  }\n}\nnew A().load('x');\n", "A.load", [2]),
    ("A.java", "class A {\n  public int load(String a) {\n  }\n  void go() { load(1); }\n}\n", "load", [2]), ("a.go", "func (a *A) Load() int {\n}\nx.Load()\n", "Load", [1]),
    ("a.yaml", "jobs:\n  lint:\n    steps: [lint]\n  test:\n    needs: lint\n", "lint", [2]), ("a.yaml", "a:\n  b: 1\nc:\n  b: 2\n", "c.b", [4]), ("a.json", '{\n "scripts": {"test": "x"},\n "x": "scripts"\n}\n', "scripts", [2]),
    ("a.csv", "Id,Owner\n1,Owner\n", "Owner", [1]), ("a.sh", "load() {\n  x\n}\nload\n", "load", [1]), ("Makefile", "rows: a.md\n\tmake-rows\n", "rows", [1])])
def test_a_definition_wins_over_a_use(tmp_path, name, text, part, lines):
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert [first for first, _last in find_part(tmp_path / name, part)] == lines


@pytest.mark.parametrize("data", [b"\xff\x00\x81 rows \xe9t\xe9\n", b"", b"\x00\x01\x02", "\ufeff## Rows\n".encode("utf-16"), b"\xfe\xff\xd8", b"(" * 5000])
def test_a_file_that_is_no_text_ends_in_no_error(tmp_path, data):
    (tmp_path / "a.md").write_bytes(data)
    for part in ("## Rows", '"rows"', "rows", "the rows of", "(", "[a", "\\", '"', "#", "`"):
        assert isinstance(find_part(tmp_path / "a.md", part), list)


def test_a_file_that_nobody_can_read_holds_nothing(tmp_path):
    assert find_part(tmp_path / "none.md", "## Rows") == [] and find_part(tmp_path, "rows") == []
    (tmp_path / "old.txt").write_bytes("Die B\u00e4ume\n".encode("cp1252"))
    assert find_part(tmp_path / "old.txt", '"Die B\u00e4ume"') == [(1, 1)]


@pytest.mark.parametrize(("part", "hits"), [
    ("## Rows", [1]), ("Rows", [1]), ("Id", [2]), ("the column `Owner`", []), ("the Id column", [2]), ("Identity", []), ("parse_rows", [3]), ("parse_row", []), ('"file order"', [4]), ("## Row", []), ("## Id", [])])
def test_a_list_of_promised_parts_is_searched_too(part, hits):
    assert [k for k, _last in find_part(["## Rows", "Id", "parse_rows(text)", "Keys keep the file order."], part)] == hits


# ---- the rule

def test_the_correct_plan_names_each_part_once(sample):
    assert sample.errors() == []


def test_an_edit_of_a_section_that_stands_twice_is_refused_with_both_lines(sample):
    _file(sample, "docs/index-notes.md", "# Notes\n\n## Keys\n\nKeys are sorted.\n\n## Gates\n\nx\n\n## Gates\n")
    out = sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]
    out["section"] = "## Gates"
    _one(sample.errors(), f"{INDEX}.outputs[0]: 'section' names ## Gates, which stands 2 times in docs/index-notes.md, in lines 7 and 11")
    for section in ("## Keys", "## Key Order"):  # the second one is a part that the task itself adds
        out["section"] = section
        assert sample.errors() == []


@pytest.mark.parametrize(("part", "said"), [
    ("## Ledgers", None), ("### Ledger", None), ('"A crate takes a lin"', None), ("## Fenced", "in a fenced block, in line 8"), ('"a crate takes a line"', "other marks or letters in line 5"),
    ('"line"', "stands 2 times in docs/orchard-guide.md, in lines 5 and 12"), ("## Ledger", ""), ('"A crate takes a line."', ""), ('"takes a line. The rows"', "")])
def test_a_part_of_a_read_stands_once_in_its_file(sample, part, said):
    _file(sample, GUIDE, "# Notes\n\n## Ledger\n\nA crate takes a line.\nThe rows.\n```\n## Fenced\n```\n\n\nThe last line\n", newline="\r\n")
    _reads(sample, GUIDE, part)
    errors = sample.errors()
    if said == "":
        assert errors == []
    else:
        _one(errors, f"{AT}.steps[0].reads[1]: 'part' names {part}, which ", said or "docs/orchard-guide.md does not hold")


@pytest.mark.parametrize(("change", "where"), [
    (lambda s: s.index["changes"][0].update(old="Keys are sort"), f"{INDEX}.changes[0]: 'old'"),
    (lambda s: s.task["changes"][0].update(wired_at=["src/orchard/index.py index_row"]), f"{AT}.changes[0]: 'wired_at'"),
    (lambda s: s.task["claims"][0].update(source={"path": "src/orchard/index.py", "part": "index_row"}), f"{AT}.claims[0].source: 'part'"),
    (lambda s: s.spec["items"][0].update(source={"path": GUIDE, "part": '"A crate"s'}), "plan.items[0].source: 'part'"),
    (lambda s: s.spec["sprints"][0].update(sources=[{"path": GUIDE, "part": "## Crates"}]), "sprint[0].sources[0]: 'part'"),
    (lambda s: s.spec["facts"].append({"id": "name", "kind": "name", "value": "x", "from": "convention: src/orchard/index.py index_row"}), "plan.facts[1]: 'from'"),
    (lambda s: s.task["changes"][0]["cases"][0].update(test="test_parse.py::test_ro"), f"{AT}.changes[0].cases[0]: 'test'"),
    (lambda s: s.task["changes"][0]["cases"][1].update(test="tests/test_parse.py::TestRows::test_row[a b]"), f"{AT}.changes[0].cases[1]: 'test'"),
], ids=["old", "wired_at", "claim", "item", "source", "convention", "test", "test_of_a_class"])
def test_each_field_that_names_a_part_is_tested(sample, change, where):
    change(sample)
    _one(sample.errors(), f"{where} names ", "does not hold")


def test_the_message_names_the_file_that_holds_the_caller(sample):
    _file(sample, "src/orchard/rows.py", "def print_rows():\n    pass\n")
    _file(sample, "docs/uses.md", "`print_row` is old.\n")
    sample.task["changes"][0]["wired_at"] = ["src/orchard/index.py print_rows"]
    _one(sample.errors(), "'wired_at' names print_rows, which src/orchard/index.py does not hold. These files hold it: src/orchard/rows.py.")


@pytest.mark.parametrize(("part", "ok"), [("## Row Format", True), ("the Row Format section", True), ("## Row Formats", False), ('"Row Format of a crate"', False)])
def test_a_file_that_an_earlier_task_writes_holds_what_this_task_promises(sample, part, ok):
    sample.report["steps"][0]["reads"][0]["part"] = part
    errors = sample.errors()
    if ok:
        assert errors == []
    else:
        _one(errors, f"{LATE}.steps[0].reads[0]: 'part' names", "QZX-S01-01-01 writes the file and promises `## Row Format`")


def test_an_edited_file_holds_its_text_of_today_and_the_promised_one(sample):
    reads = sample.report["steps"][0]["reads"]
    reads += [_read("docs/index-notes.md", part=part) for part in ("## Keys", "## Key Order", '"Keys keep the file order."')]
    assert sample.errors() == []
    reads.append(_read("docs/index-notes.md", part="## Key Orders"))
    _one(sample.errors(), f"{LATE}.steps[0].reads[4]", "QZX-S01-01-02 writes the file and promises `## Key Order`, `Keys keep the file order.`")


def test_a_place_that_an_earlier_task_takes_away_does_not_count_twice(sample):
    _file(sample, "docs/index-notes.md", "# Notes\n\n## Keys\n\nKeys are sorted.\n\n## Keys\n")
    sample.index["steps"][0]["reads"] = [_read("docs/index-notes.md")]
    sample.report["steps"][0]["reads"].append(_read("docs/index-notes.md", part="## Keys"))
    _one(sample.errors(), f"{LATE}.steps[0].reads[1]", "stands 2 times")
    sample.index["changes"][0].update(kind="remove", old="## Keys\n\nKeys are sorted.", keeps=["## Keys"], keeps_from="docs/index-notes.md at base")
    del sample.index["changes"][0]["new"]
    assert not [error for error in sample.errors() if LATE in error]


def _moves(sample):
    """The second task moves its notes instead of an edit."""
    task = sample.spec["sprints"][0]["sessions"][0]["tasks"][1]
    task["outputs"][0].update(path="docs/key-notes.md", action="move", moved_from="docs/index-notes.md")
    sample.index["outputs"][0]["path"] = "docs/key-notes.md"
    sample.index["criteria"][0]["checks"][0]["reads"] = ["docs/key-notes.md"]
    return task["outputs"][0]


def test_a_moved_file_is_read_at_its_old_path(sample):
    out = _moves(sample)
    out["section"] = "## Keys"
    reads = sample.report["steps"][0]["reads"]
    reads.append(_read("docs/key-notes.md", part="## Keys"))
    assert sample.errors() == []
    reads[-1]["part"] = "## Locks"
    _one(sample.errors(), f"{LATE}.steps[0].reads[1]: 'part' names ## Locks, which docs/key-notes.md (today docs/index-notes.md) does not hold")
    sample.index["changes"][0]["old"] = "Keys are lost."
    assert len(sample.errors()) == 2


@pytest.mark.parametrize(("kind", "old", "ok"), [
    ("rename", "index_rows", True), ("rename", "index_row", False), ("change text", "return", False), ("change text", "return sorted(rows)", True), ("change text", "return sorted(row)", False),
    ("change text", "return  sorted(rows)\n\n\ndef rows():", True), ("remove", "the whole file", True), ("remove", "src/orchard/index.py", True), ("remove", "index_rows, rows", True), ("remove", "index_rows, cells", False)])
def test_the_old_text_of_a_change(sample, kind, old, ok):
    _file(sample, "src/orchard/index.py", "def index_rows(rows):\n    return sorted(rows)\n\n\ndef rows():\n    return index_rows([])\n")
    task = sample.spec["sprints"][0]["sessions"][0]["tasks"][1]
    task["outputs"][0]["path"] = sample.index["outputs"][0]["path"] = "src/orchard/index.py"
    sample.index["changes"][0].update(kind=kind, old=old)
    found = [error for error in sample.errors() if "'old' names" in error]
    assert (found == []) is ok, found


def test_a_change_in_two_files_finds_its_old_text_in_one_of_them(sample):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": GUIDE, "action": "edit"})
    sample.index["outputs"].append({"path": GUIDE, "adds_bytes": 0, "holds": [{"name": "## Order", "from": "step 1"}]})
    sample.index["steps"][0]["reads"].append(_read(GUIDE))
    sample.index["changes"][0]["home"] = ["docs/index-notes.md", GUIDE]
    assert not [error for error in sample.errors() if "'old'" in error]


def test_a_test_that_the_task_itself_writes_is_new(sample):
    sample.task["changes"][0]["cases"][0]["test"] = "tests/test_parse.py::test_new"
    _one(sample.errors(), "'test' names test_new, which tests/test_parse.py does not hold")
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": "tests/test_parse.py", "action": "edit"})
    sample.task["outputs"].append({"path": "tests/test_parse.py", "adds_bytes": "5 lines"})
    assert not [error for error in sample.errors() if "'test'" in error]
    sample.task["changes"][0]["cases"][0]["test"] = "C1.1"
    assert not [error for error in sample.errors() if "'test'" in error]


@pytest.fixture
def plugin(sample, monkeypatch):
    """An installed plugin, and a copy of it in the project."""
    installed = sample.root.parent / "cache" / "press"
    for root in (installed, sample.root / "vendor" / "press"):
        for path, text in ((".claude-plugin/plugin.json", '{"name": "press"}'), ("docs/rows.md", "## Rows\n"), ("docs/new.md", "## New\n")):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, encoding="utf-8")
    monkeypatch.setattr(rules, "PLUGIN", installed)
    return installed


def test_a_part_below_the_plugin_stands_in_the_installed_copy(sample, plugin):
    _reads(sample, "{plugin_root}/docs/rows.md", "## Rows")
    assert sample.errors() == []
    (sample.root / "vendor" / "press" / "docs" / "rows.md").write_text("## Cells\n", encoding="utf-8")
    assert sample.errors() == [], "the task edits no file of the copy"
    (plugin / "docs" / "rows.md").write_text("## Cells\n", encoding="utf-8")
    _one(sample.errors(), f"{AT}.steps[0].reads[1]: 'part' names ## Rows, which {{plugin_root}}/docs/rows.md of the installed plugin does not hold")
    (plugin / "docs" / "rows.md").unlink()
    _one(sample.errors(), "{plugin_root}/docs/rows.md, and the installed plugin has no such file")


def test_a_task_that_edits_the_plugin_needs_the_part_in_both_copies(sample, plugin):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1]["path"] = sample.task["outputs"][1]["path"] = "vendor/press/docs/parse-notes.md"
    sample.report["steps"][0]["reads"][0]["path"] = "vendor/press/docs/parse-notes.md"
    sample.task["criteria"][1]["checks"][0]["command"] = "grep -c '^## Row Format' vendor/press/docs/parse-notes.md"
    _reads(sample, "{plugin_root}/docs/rows.md", "## Rows")
    assert sample.errors() == []
    (sample.root / "vendor" / "press" / "docs" / "rows.md").write_text("## Cells\n", encoding="utf-8")
    _one(sample.errors(), f"{AT}.steps[0].reads[1]: 'part' names ## Rows, which vendor/press/docs/rows.md does not hold")


@pytest.mark.parametrize("read", [("docs/", "## Rows"), ("docs/none.png", "x"), ("docs/*.md", "## Rows"), ("{fact:any}", "## Rows")])
def test_a_path_that_is_no_text_file_has_no_part_to_test(sample, read):
    _reads(sample, *read)
    assert not [error for error in sample.errors() if "'part'" in error]


def test_a_task_that_has_started_is_not_tested(sample):
    _reads(sample, GUIDE, "## Crates")
    assert len(sample.errors()) == 1
    _recovery(sample, "IN_PROGRESS", "PENDING")
    assert not [error for error in sample.errors() if "## Crates" in error]


def test_a_plan_of_version_1_has_no_part_to_test(sample, tmp_path):
    spec = make_spec()
    assert rules.lost_parts(spec, {}, tmp_path, list(base.pf._walk(spec, {}, tmp_path))) == []
    assert base.pf.resolve(spec, {}, tmp_path) == []


def test_without_a_project_root_nobody_looks_a_part_up(sample):
    spec, _errors = sample.derived()
    assert rules.lost_parts(spec, sample.config, None, list(base.pf._walk(spec, sample.config, None))) == []


# ---- what the producer of a file promises

NOTES = "docs/parse-notes.md"


def _table(sample):
    """The first task promises two columns, and the report reads its file."""
    sample.task["outputs"][1]["holds"] += [{"name": name, "kind": "column", "from": "step 1", "criterion": "C2"} for name in ("Id", "State")]
    return sample.report["steps"][0]["reads"][0]


def _made(sample, task=0, out=1):
    """The output as the planner types it."""
    return sample.spec["sprints"][0]["sessions"][0]["tasks"][task]["outputs"][out]


@pytest.mark.parametrize(("part", "ok"), [("Id", True), ("the column `State`", True), ("Owner", False), ("the column `Owner`", False), ("Stat", False)])
def test_a_read_of_a_column_that_its_producer_does_not_promise_is_refused(sample, part, ok):
    _table(sample)["part"] = part
    if ok:
        assert sample.errors() == []
    else:
        _one(sample.errors(), f"{LATE}.steps[0].reads[0]: 'part' names", "promises `## Row Format`, `Id`, `State`")


def test_a_read_of_a_file_that_an_earlier_task_creates_owes_a_part(sample):
    read = _table(sample)
    del read["part"]
    _one(sample.errors(), f"{LATE}.steps[0].reads[0]: missing 'part', because QZX-S01-01-01 creates {NOTES}", "`## Row Format`, `Id`, `State`")
    read["use"] = "search"
    assert sample.errors() == [], "the runner takes no part of the file into its context"
    del read["use"]
    read["path"] = "docs/index-notes.md"  # an edited file, which the disk shows
    assert not [error for error in sample.errors() if "missing 'part'" in error]


@pytest.mark.parametrize(("more", "said"), [({"when": "only when the ledger has rows"}, "only when the ledger has rows"), ({"split": ["parse-rows.md", "parse-keys.md"]}, "`split`")])
def test_a_read_of_a_file_that_may_not_exist_owes_if_absent(sample, more, said):
    _made(sample).update(more)
    for criterion in sample.task["criteria"]:
        criterion["outcomes"] = [{"value": "met", "then": "stop"}, {"value": "not applicable", "then": "stop"}]
    _one(sample.errors(), f"{LATE}.steps[0].reads[0]: missing 'if_absent'", "QZX-S01-01-01", said)
    sample.report["steps"][0]["reads"][0]["if_absent"] = "The report says that no format is known"
    assert sample.errors() == []


def test_a_part_of_a_split_may_not_exist_and_an_edited_file_with_a_condition_does(sample):
    _made(sample)["split"] = ["parse-rows.md", "parse-keys.md"]
    sample.report["steps"][0]["reads"].append(_read("docs/parse-rows.md", part="## Row Format"))
    assert [error.partition(":")[0] for error in sample.errors() if "'if_absent'" in error] == [f"{LATE}.steps[0].reads[{k}]" for k in (0, 1)]
    del _made(sample)["split"]
    _made(sample, 1, 0)["when"] = "only when the order is open"
    sample.report["steps"][0]["reads"][1] = _read("docs/index-notes.md", part="## Keys")
    assert not [error for error in sample.errors() if "'if_absent'" in error]


@pytest.mark.parametrize(("before", "then", "owed"), [
    ("QZX-S01-01-01", "QZX-S01-02-01: report it", True), ("QZX-S01-01-01", "stop", False), ("QZX-S01-01-02", "QZX-S01-02-01: report it", False)])
def test_an_answer_of_a_gate_that_skips_the_producer_owes_if_absent(sample, before, then, owed):
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [{"id": "A1", "before": before, "hands": NOTES, "outcomes": [
        {"value": "good", "allows": "yes", "then": "this task: start"}, {"value": "bad", "allows": "no", "then": then}]}]
    assert [("the gate A1" in error) for error in sample.errors() if "'if_absent'" in error] == ([True] if owed else [])


@pytest.mark.parametrize(("value", "owed"), [("blocked", True), ("not written", True), ("refuted", False)])
def test_an_outcome_of_the_producer_that_leaves_no_file_owes_if_absent(sample, value, owed):
    sample.task["criteria"][1]["outcomes"] = [{"value": "met", "then": "stop"}, {"value": value, "then": "QZX-S01-02-01: report it"}]
    assert [(value in error) for error in sample.errors() if "'if_absent'" in error] == ([True] if owed else [])


def test_an_output_that_another_task_reads_names_a_part_of_itself(sample):
    del sample.task["outputs"][1]["holds"]
    sample.report["steps"][0]["reads"][0]["use"] = "search"
    del sample.report["steps"][0]["reads"][0]["part"]
    said = [error for error in sample.errors() if "names no part" in error]
    _one(said, f"{AT}.outputs[1]: QZX-S01-02-01 reads {NOTES}, and this task names no part of it")
    sample.report["steps"][0]["reads"][0]["path"] = "docs/orchard-guide.md"
    assert not [error for error in sample.errors() if "names no part" in error], "nobody reads the file"
    sample.report["steps"][0]["reads"][0]["path"] = "src/orchard/parse.py"
    assert not [error for error in sample.errors() if "names no part" in error], "a change names a part of a code file"


def test_a_plan_of_version_1_promises_nothing(tmp_path):
    spec = make_spec()
    assert rules.unpromised(spec, list(pf._walk(spec, {}, tmp_path))) == []


def test_a_new_session_reads_the_file_of_an_old_task_without_a_promise(sample):
    spec = sample.merged()
    spec["spec_version"], spec["sprints"][0]["sessions"][1]["spec_version"] = 1, 2
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"] = [NOTES]
    del spec["sprints"][0]["sessions"][1]["tasks"][0]["steps"][0]["reads"][0]["part"]
    assert rules.unpromised(spec, list(pf._walk(spec, sample.config, sample.root))) == []


# ---- the definition that a name means

METHODS = """class A:
    def run(self):
        def inner():
            pass

    def stop(self):
        def inner():
            pass


class B(A):
    def run(self):
        pass


def run():
    pass
"""


@pytest.mark.parametrize(("part", "lines"), [("run", [16]), ("run()", [16]), ("a.run", [16]), ("A.run", [2]), ("B.run", [12]), ("stop", [6]), ("inner", [3, 7]), ("A.inner", [3, 7])])
def test_an_outer_definition_wins_over_a_nested_one(tmp_path, part, lines):
    (tmp_path / "a.py").write_text(METHODS, encoding="utf-8")
    assert [first for first, _last in find_part(tmp_path / "a.py", part)] == lines


@pytest.mark.parametrize(("part", "said"), [("run", None), ("stop", None), ("inner", "stands 2 times")])
def test_a_read_of_an_outer_function_passes_beside_methods_of_its_name(sample, part, said):
    _file(sample, "src/orchard/rows.py", METHODS)
    _reads(sample, "src/orchard/rows.py", part)
    errors = [error for error in sample.errors() if "'part' names" in error]
    assert errors == [] if said is None else said in errors[0]


GO = """package rows

type T struct {
\ta int
}

func (t *T) Load(a int) error {
\treturn nil
}

func (T) Size() int {
\treturn 1
}

func (l *List[K, V]) Load() error {
\treturn nil
}

func Load() error {
\treturn nil
}

func (u *Tree) Grow() {
}
"""
RUST = """pub struct Table { a: i32 }

impl Table {
    pub fn load(a: i32) -> i32 {
        a
    }
}

impl<T> Rows<T>
where
    T: Clone,
{
    fn load(&self) {
    }
}

impl Load for Table {
    fn load(&self) {
    }
    fn name(&self) {
    }
}

impl Table for Crate {
    fn grow(&self) {
    }
}

fn load() {
}
"""


@pytest.mark.parametrize(("name", "text", "part", "lines"), [
    ("rows.go", GO, "T.Load", [7]), ("rows.go", GO, "T.Size", [11]), ("rows.go", GO, "List.Load", [15]), ("rows.go", GO, "Load", [19]), ("rows.go", GO, "T.Grow", []), ("rows.go", GO, "T.Loa", []), ("rows.go", GO, "Size", [11]),
    ("rows.go", GO, "rows.T.Load", [7]), ("rows.rs", RUST, "Table::load", [4]), ("rows.rs", RUST, "Table::load(a)", [4]), ("rows.rs", RUST, "Rows::load", [13]), ("rows.rs", RUST, "Table::name", [20]), ("rows.rs", RUST, "Table::grow", []),
    ("rows.rs", RUST, "load", [29]), ("rows.rs", RUST, "Tab::load", [])])
def test_a_method_that_stands_outside_of_its_type(tmp_path, name, text, part, lines):
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert [first for first, _last in find_part(tmp_path / name, part)] == lines


# ---- a spec with a missing value

@pytest.mark.parametrize("change", [
    lambda s: s.pop("abbrev"), lambda s: s["sprints"][0].pop("number"), lambda s: s["sprints"][0].update(number=[]), lambda s: s["sprints"][0]["sessions"][1].update(number="2"),
    lambda s: s["sprints"][0]["sessions"][1]["tasks"][0].update(number=None)], ids=["no_abbrev", "no_sprint", "sprint_list", "session_text", "task_none"])
def test_a_gate_in_front_of_a_task_without_an_id_ends_in_no_traceback(sample, change):
    sample.spec["sprints"][0]["sessions"][0]["gates"] = [{"id": "A1", "before": "QZX-S01-01-01", "hands": NOTES, "outcomes": [
        {"value": "good", "allows": "yes", "then": "this task: start"}, {"value": "bad", "allows": "no", "then": "QZX-S01-02-01: report it"}]}]
    spec, _errors = sample.derived()
    change(spec)
    assert isinstance(pf.resolve(spec, sample.config, sample.root), list)


@pytest.mark.parametrize("kind", ["gone", None, [], "sort"])
def test_a_change_without_a_kind_ends_in_no_traceback_and_its_old_text_is_tested(sample, kind):
    sample.index["changes"][0].update(old="Keys are lost.", kind=kind)
    if kind == "gone":
        del sample.index["changes"][0]["kind"]
    assert [error for error in sample.errors() if f"{INDEX}.changes[0]: 'old' names Keys are lost." in error]


# ---- the modifiers of Rust, and the depth of each kind of definition

@pytest.mark.parametrize("front", ["pub(crate) ", "pub(super) ", "pub(in crate::a) ", "pub const ", "const ", "async ", "unsafe ", "extern \"C\" ", "extern ", "pub(crate) const unsafe extern \"C\" ", "pub async "])
def test_a_function_of_rust_is_found_behind_each_modifier(tmp_path, front):
    text = f"mod tests {{\n    fn free() {{\n    }}\n}}\n\n{front}fn free() {{\n}}\n\nimpl<T: Clone> Table<T> {{\n    {front}fn size(&self) {{\n    }}\n}}\n\nimpl Loader for Table {{\n    fn size(&self) {{\n    }}\n}}\n"
    (tmp_path / "a.rs").write_text(text, encoding="utf-8")
    for part, line in (("free", 6), ("Table::size", 10), (f"{front}fn free()", 6)):
        assert [first for first, _last in find_part(tmp_path / "a.rs", part)] == [line], part


@pytest.mark.parametrize(("name", "text", "lines"), [
    ("a.js", "class A {\n  async load(x) {\n  }\n}\nexport const load = async (x) => {\n};\n", [5]), ("a.js", "class A {\n  load(x) {\n  }\n}\nclass B {\n  load(x) {\n  }\n}\nexport const load = (x) => {\n};\n", [9]),
    ("a.py", "import functools\n\n\nclass A:\n    def load(self):\n        pass\n\n\nload = functools.partial(A.load)\n", [9]), ("a.py", "class A:\n    def load(self):\n        pass\n\n\nload: object = A().load\n", [6]),
    ("a.py", "\"\"\"The rows.\n\nload: it reads the rows.\n\"\"\"\n\n\nclass A:\n    def load(self):\n        pass\n", [8]), ("a.py", "class A:\n    load = None\n\n    def load(self):\n        pass\n", [4]),
    ("a.py", "class A:\n    class B:\n        def load(self):\n            pass\n\n\nrun(\n    load=3,\n)\n", [3]), ("a.ts", "const load = 1;\nfunction load(a) {\n}\n", [2])])
def test_the_smallest_indent_wins_over_the_kind_of_a_definition(tmp_path, name, text, lines):
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert [first for first, _last in find_part(tmp_path / name, "load")] == lines


# ---- the lines that a part takes in

BLOCKS = """ORDER = [
    "pear",

    "plum",
]


class Table:
    '''One table.'''

    def load(
        self,
        path,
    ):
        return [path]

    def save(self):
        # the last row
        # stays open

        return load_rows(")", [1, (2)])


def load_rows(name, rows):
    return rows
"""
DATA = """{
  "kept": ["pear ]", "[ plum"],
  "lost": [
    "fig ]",
    ["quince"]
  ],
  "found": {
    "rows": 3
  }
}
"""


@pytest.mark.parametrize(("name", "text", "part", "span"), [
    ("a.py", BLOCKS, "ORDER", (1, 5)), ("a.py", BLOCKS, "class Table", (8, 21)), ("a.py", BLOCKS, "Table.load", (11, 15)), ("a.py", BLOCKS, "the method `save`", (17, 21)),
    ("a.py", BLOCKS, "load_rows(name, rows)", (24, 25)), ("a.py", BLOCKS, '"the last row"', (17, 19)),
    ("a.py", BLOCKS, "return load_rows(", (21, 21)), ("a.py", BLOCKS, "def load(", (11, 14)), ("a.py", BLOCKS, "def none", None),
    ("a.json", DATA, '"lost": [', (3, 6)), ("a.json", DATA, '"kept": [', (2, 2)), ("a.json", DATA, '"found": {', (7, 9)), ("a.json", DATA, '"lost"', (1, 10)), ("a.json", DATA, "lost", (3, 6)),
    ("a.md", PAGE, "## Rows", (3, 17)), ("a.md", PAGE, '"A crate holds"', (5, 6)), ("a.md", PAGE, "the Owner column", (14, 16)), ("a.md", PAGE, '"The oldest row comes"', (20, 21)),
    ("a.md", "Rows (and\n\nmore) stay\n\nEnd\n", "Rows (", (1, 3)), ("a.md", "Rows (and\nmore\n\nEnd\n", "Rows (", (1, 2)), ("a.csv", "Id,Owner\n1,Ada\n", "Owner", None),
    ("a.md", "# Page\n\n## 3. Limits\n\nTen rows.\n\n## End\n", "Limits", (3, 6)), ("a.md", "## Rows (one)\n\nTen rows.\n\n## End\n", "section Rows", (1, 4)), ("a.md", "## Keys\n\nTen keys.\n", '"Keys"', (1, 3)),
    ("a.cpp", "class Store {\npublic:\n  int rows;\n};\nint other;\n", "Store", (1, 4)), ("a.yml", "jobs:\n  one:\n    steps:\n    - run: a\n    - run: b\n      with: c\n    name: d\n", "steps", (3, 6)),
    ("a.yml", "steps:\n  - run: a\nname: d\n", "steps", (1, 2)), ("a.yml", "steps:\n  - build:\n      run: a\n  - deploy:\n      run: b\n  - report:\n      run: c\n", "deploy", (4, 5))])
def test_a_part_takes_in_its_section_its_block_or_its_paragraph(tmp_path, name, text, part, span):
    for newline in ("\n", "\r\n"):
        (tmp_path / name).write_bytes(text.replace("\n", newline).encode("utf-8"))
        assert part_span(tmp_path / name, part) == span
