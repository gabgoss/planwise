"""Tests for scripts/plan_code_checks.py: code of a plan that cannot work."""

import sys
import textwrap
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_code_checks as cc
import test_plan_checks
from simulated_error import simulated_errors
from test_plan_checks import one, run, tree, write

root = test_plan_checks.root  # the fixture
FOLDER = "Sprint-01-Ledger/Session-01-Rows"
TASK = f"{FOLDER}/QZX-S01-01-01-Sonnet-Task1.md"
ROWS = 'import json\n\nLIMIT = 40\n\n\ndef load_rows(path):\n    text = path.read_text()\n    return json.loads(text)\n\n\ndef save_rows(path, config):\n    path.write_text(config.head)\n'


def step(code, path="tools/rows.py", action="create", language="python", above="Write the reader.", **more):
    block = textwrap.indent(f"```{language}\n{code}\n```", "   ")
    return {**tree([{"outputs": [{"path": path, "action": action}], "steps": [{"text": "Write the reader."}], **more}]),
            TASK: f"# Task\n\n## Execution Steps\n\n1. Write the reader.\n\n   {above}\n\n{block}\n\n## Notes for Agent\n\nNone.\n"}


def change(new, path="tools/rows.py", action="edit", **more):
    return tree([{"outputs": [{"path": path, "action": action}], "steps": [{"text": "Change the reader."}], "changes": [{"kind": "add", "new": new, **more}]}])


@pytest.fixture
def held(root):
    write(root, {"tools/rows.py": ROWS})
    return root


def reported(files, root, **more):
    return [row["message"] for row in run(files, root, "text-code", at=more.get("at", "lint"))]


def test_the_entry_is_in_the_list_with_its_moments():
    assert [(row["id"], row["versions"], row["moments"], row["severity"]) for row in cc.CHECKS] == [("text-code", (2,), ("lint", "build"), "WARNING")]
    assert "text-code" in {row["id"] for row in pc.CHECKS}


@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_the_entry_reports_its_faulty_sample_and_passes_its_good_one(root, moment):
    held = cc.CHECKS[0]
    assert len(run(held["bad"]["tree"], root, "text-code", at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, "text-code", at=moment) == []


def test_a_session_of_version_1_gives_no_hit(root):
    old = {**tree([{}], version=1), TASK: step("x = (")[TASK]}
    assert run(old, root, "text-code") == []


# ---- the first fault: a name that nothing defines

@pytest.mark.parametrize("after", ['"text = path.read_text()"', '"text   = path.read_text()"'])
def test_a_name_that_the_target_function_lacks_is_reported_with_the_block(held, after):
    row = one(run(change("if config.strict:\n    text = text.strip()", after=after), held, "text-code"), "WARNING", "`if config.strict:`", "`config`", "tools/rows.py")
    assert (row["command"], row["field"], row["session"]) == ("if config.strict:", "task[0].changes[0].new", "S01-01")
    assert reported(change("if LIMIT:\n    text = text.strip()", after=after), held) == []
    assert reported(change("if config.strict:\n    path.touch()", after='"path.write_text(config.head)"'), held) == []


def test_a_text_in_place_of_an_old_one_is_read_in_its_function(held):
    old = "return json.loads(text)"
    assert reported(change("return json.loads(text)[:LIMIT]", kind="change text", old=old), held) == []
    assert "`limit`" in one(run(change("return json.loads(text)[:limit]", kind="change text", old=old), held, "text-code"), "WARNING")["message"]


def test_a_shortened_text_that_merges_into_its_target_has_unknown_names(held):
    old = {"kind": "change text", "old": "return json.loads(text)"}
    assert reported(change("rows = load()\n# ...\nreturn use(rows, text)", **old), held) == []
    assert "`load`" in one(run(change("rows = load()\nreturn use(rows, text)", **old), held, "text-code"), "WARNING")["message"]


@pytest.mark.parametrize("more", [{"above": "Add this to `load_rows`:"}, {"changes": [{"kind": "repair", "new": "load_rows(path)", "step": 1}]},
                                  {"changes": [{"kind": "add", "new": "a strict mode", "after": '"text = path.read_text()"', "step": 1}]}], ids=["above", "new", "after"])
def test_a_block_of_a_step_belongs_to_the_function_that_the_change_or_the_text_names(held, more):
    files = step("if config.strict:\n    text = text.strip()", action="edit", **more)
    row = one(run(files, held, "text-code"), "WARNING", "`config`")
    assert (row["file"], row["line"], row["command"]) == (TASK, 10, "if config.strict:")
    # Without a function each name of the file counts.
    assert reported(step("if config.strict:\n    text = text.strip()", action="edit"), held) == []


@pytest.mark.parametrize("code", [
    "def f(rows):\n    return [row.key for row in rows if row.key]",
    "from pathlib import Path\n\n\ndef f(name):\n    with open(Path(name)) as file:\n        return file.read()",
    "class Row:\n    size = 3\n\n    def __init__(self):\n        self.name = __name__",
    "from tools.names import *\n\nprint(anything)",
    "def f(x):\n    global _seen\n    _seen = x\n\n\ndef g():\n    return _seen",
    "def f(path):\n    ...\n    return rows",
    "if args.strict:\n    rows.sort()"])
def test_defined_names_and_names_that_nobody_can_know_pass(root, code):
    assert reported(step(code), root) == []


def test_a_name_in_another_change_or_part_of_the_file_counts_as_defined(root):
    files = step("def f(rows):\n    return clean_rows(rows)", changes=[{"kind": "add", "new": "clean_rows(rows)"}])
    assert reported(files, root) == []
    assert "`clean_rows`" in one(run(step("def f(rows):\n    return clean_rows(rows)"), root, "text-code"), "WARNING")["message"]


def test_a_target_that_an_earlier_task_makes_has_unknown_names(root):
    assert reported(step("def f(rows):\n    return clean_rows(rows)", action="edit"), root) == []


# ---- the second fault: an import or a variable without a use

def test_an_unused_import_is_reported(root, held):
    row = one(run(step("import json\nimport re\n\n\ndef f(text):\n    return json.loads(text)", path="tools/new.py"), root, "text-code"), "WARNING", "the import `re`", "never uses")
    assert row["line"] == 11
    assert "the import `re`" in one(run(change("import re", after='"import json"'), held, "text-code"), "WARNING")["message"]


@pytest.mark.parametrize("code", ["import json\n\n__all__ = [\"json\"]", "import json  # noqa: F401\n\nx = 1", "from __future__ import annotations\n\nx = 1", "import json as json\n\nx = 1",
                                  "try:\n    import tomllib\nexcept ImportError:\n    print(1)", "from a import Row\n\n\ndef f(x: \"list[Row]\"):\n    return x", "import json"])
def test_an_import_with_a_purpose_passes(root, code):
    assert reported(step(code), root) == []


def test_an_unused_local_variable_is_reported(root):
    one(run(step("def f(text):\n    rows = text.split()\n    return text"), root, "text-code"), "WARNING", "the variable `rows`")
    for code in ("def f(text):\n    rows = text.split()\n    return rows", "def f(text):\n    _rows = text.split()\n    return text", "def f(text):\n    key, rows = text\n    return key",
                 "def f(text):\n    rows = 1\n\n    def g():\n        return rows\n    return g", "def f(text):\n    rows = 1\n    return locals()", "ROWS = 3"):
        assert reported(step(code), root) == [], code


# ---- the third fault: a parser refuses the text

def test_a_block_that_the_parser_refuses_is_reported_with_its_line(root):
    row = one(run(step("def f(text):\n    return (text"), root, "text-code"), "WARNING", "the Python parser refuses it")
    assert row["line"] == 11 and row["command"] == "return (text"


@pytest.mark.parametrize("code", ["else:\n    return 1", "return rows", "def f(\n    a: int, b: str) -> str:", "f(\n    a=<the root of the plan>,\n)", "await run()"])
def test_a_piece_of_code_passes(root, code):
    assert [text for text in reported(step(code), root) if "refuses" in text] == []


@pytest.mark.parametrize("new", ["load_rows(path)", "def load_rows(path):", "The reader takes a path.", "load_rows", "a strict mode, which\nkeeps each row"])
def test_a_name_and_a_sentence_in_new_are_no_code(held, new):
    assert reported(change(new), held) == []


def test_json_and_toml_have_a_parser(root):
    assert "JSON parser refuses" in reported(step('{"a": 1,}', path="tools/a.json", language="json"), root)[0]
    assert reported(step('{"a": 1}', path="tools/a.json", language="json"), root) == []
    write(root, {"tools/a.json": '{"a": 1, "b": 2}\n'})
    assert reported(change('"a": 3', path="tools/a.json", kind="change text", old='"a": 1'), root) == []
    assert "JSON parser refuses" in reported(change('"a": 3,', path="tools/a.json", kind="change text", old='"a": 1'), root)[0]
    if sys.version_info >= (3, 11):
        assert "TOML parser refuses" in reported(step("a = ", path="tools/a.toml", language="toml"), root)[0]


# ---- another language

def test_a_language_without_a_parser_compares_only_the_names_and_says_so(root):
    write(root, {"tools/rows.ts": "export function loadRows(path: string) {\n  const text = read(path);\n  return text;\n}\n"})
    files = step("if (config.strict) {\n  const rows = text.split(\"\\n\").map((row) => row.trim());\n  console.log(rows.length);\n}", path="tools/rows.ts", action="edit", language="ts")
    row = one(run(files, root, "text-code"), "WARNING", "uses `config`,", "no parser for TypeScript", "only the names were compared")
    assert row["command"] == "if (config.strict) {"
    files = step("function trim(row: string, { size = 1, ...rest }): string {\n  // the config\n  return row.slice(size, rest.end) + `config`;\n}", path="tools/rows.ts", action="edit", language="ts")
    assert reported(files, root) == []


@pytest.mark.parametrize("code", [
    "return s.replace(/foo+bar/g, '');", "return /^\\d+px$/.test(s);", "const re = /[/*'\"]lost\\/x/gi; // the marks", "if (s) /lost+/.exec(s);", "return s.split(/* by */ /lost|gone/u);", "const f = (x) => /lost`/.test(x);",
    "s.match(!s ? /a/ : /lost{2}/);", "s = [/lost/, /gone/y];"])
@pytest.mark.parametrize("language", ["JavaScript", "TypeScript"])
def test_the_parts_of_a_regular_expression_are_no_names(code, language):
    assert cc.other_names(code, "let s, f, x;", language) == []


@pytest.mark.parametrize(("code", "names"), [
    ("s = lost / gone / s;", ["lost", "gone"]), ("s = (s + 1) / lost / 2;", ["lost"]), ("s = s[0] / lost / 2 + '/';", ["lost"]), ("s++ / lost / 2;", ["lost"]), ("s = s! / lost / s! / 2;", ["lost"]), ("s = 10 / lost /* a */ / 2;", ["lost"]),
    ("s = s.return / lost / 2;", ["lost"]), ("s = <b>{s}</b> + <i>{lost}</i>;", ["lost"]), ("s = <Map {...s} /> + <Map a={lost} />;", ["lost"]), ("s = s.replace(/a+/g, lost) + `/`;", ["lost"]), ("s = s / 2; // lost / x\nlost();", ["lost"])])
def test_a_division_and_a_tag_stay_what_they_are(code, names):
    found = cc.other_names(code, "let s;", "TypeScript")
    assert [name for name in names if name not in found] == [] and set(found) <= {*names, "b", "i"}


def test_a_regular_expression_in_ruby_is_no_name_and_one_in_a_plan_gives_no_hit(root):
    assert cc.other_names("return s if s =~ /foo+bar/i\ns.sub(/[#\\/]baz/, \"\")", "s = 1", "Ruby") == []
    assert cc.other_names("s = lost / gone / 2", "s = 1", "Ruby") == ["lost", "gone"]
    write(root, {"tools/rows.js": "function clean(s) {\n  return s;\n}\n"})
    assert reported(step("return s.replace(/foo+bar/g, '');", path="tools/rows.js", action="edit", language="js"), root) == []
    assert "`lost`" in one(run(step("return s.replace(/foo+bar/g, lost);", path="tools/rows.js", action="edit", language="js"), root, "text-code"), "WARNING")["message"]


# ---- the blocks that count

def test_an_example_that_is_marked_as_faulty_is_left_out(root):
    bad = "def f(text):\n    return (text"
    for above in ("Case, fails:", "WRONG:", "The code of today reads:", "Never write this:"):
        assert reported(step(bad, above=above), root) == [], above
    assert reported(step(f"# WRONG\n{bad}"), root) == []
    assert len(reported(step(bad, above="Write this code:"), root)) == 1


def test_a_block_without_a_target_of_its_language_is_left_out(root):
    assert reported(step("x = (", path="docs/rows.md"), root) == reported(step("x = (", language="text"), root) == reported(step("x = (", language=""), root) == []
    files = step("x = 1")
    files[TASK] = files[TASK].replace("None.", "```python\nx = (\n```")
    assert reported(files, root) == []


def test_a_broken_target_and_odd_values_raise_nothing(root):
    write(root, {"tools/rows.py": "print 'old'\n"})
    assert reported(change("x = 1\ny = 2", after='"old"'), root) == []
    for odd in ({"new": 7}, {"new": None}, {"new": ["x"]}, {"new": "x = 1\ny = z", "after": 7, "old": ["x"], "home": "x", "step": "1"}):
        assert not [row for row in run(change("x", **{key: value for key, value in odd.items() if key != "new"}) if "new" not in odd else tree([{
            "outputs": [{"path": "tools/rows.py", "action": "edit"}, {"path": 7}, {}], "changes": [odd]}]), root) if "crash" in row["message"]], odd


def test_a_file_with_crlf_and_a_blank_in_its_name(root):
    write(root, {"tools/the rows.py": ROWS}, newline="\r\n")
    assert "`config`" in reported(change("if config.strict:\n    text = text.strip()", path="tools/the rows.py", after='"text = path.read_text()"'), root)[0]


def shut(monkeypatch, sim, *names):
    """Each reading of a file with one of these names fails, though the file exists."""
    real = Path.read_bytes

    def read(path):
        if path.name in names:
            raise sim.error(PermissionError(13, "denied"))
        return real(path)
    monkeypatch.setattr(Path, "read_bytes", read)


def outcome(files, root, name):
    """(the check did its whole work, its notes, its messages)."""
    done, notes = {}, []
    found = [row["message"] for row in run(files, root, name, at="lint", ran=done, notes=notes)]
    return name in done, [note for note in notes if note.startswith(name)], found


# ---- a text that starts behind the indent of its line

SIZE = "def size_of(path):\n    if path:\n        data = path.stat()\n        return data\n    return 0\n"
PAIR = "data = path.stat()\n        return data"


@pytest.mark.parametrize(("new", "more"), [
    ("data = path.stat()\n        size = data.st_size\n        return size", {"old": PAIR}),
    ("data = path.stat()\nsize = data.st_size\nreturn size", {"old": "data = path.stat()\nreturn data"}),
    ("        data = path.stat()\n        size = data.st_size\n        return size", {"old": f"        {PAIR}"}),
    ("data = path.stat()\n        if data:\n            return 1\n        return data", {"old": PAIR}),
    ("data = path.stat()\n        return data\n    size = 2\n    return size", {"old": f"{PAIR}\n    return 0"}),
    ("text = \"\"\"\nrow\n\"\"\"\n        return text", {"old": PAIR}),
    ("size = 0\nreturn size", {"old": "return 0"}),
    ("size = data.st_size\n        print(size)", {"after": '"data = path.stat()"'}),
    ("size = data.st_size\nprint(size)", {"after": '"data = path.stat()"'})])
def test_a_text_with_the_indent_of_the_file_on_its_later_lines_passes(root, new, more):
    write(root, {"tools/rows.py": SIZE})
    assert reported(change(new, kind="change text", **more), root) == []


@pytest.mark.parametrize(("new", "more", "part"), [
    ("data = path.stat()\n            size = 1\n        return size", {"old": PAIR}, "refuses"),
    ("data = path.stat()\n            size = 1\n            return size", {"old": PAIR}, "refuses"),
    ("data = path.stat()\n      return data", {"old": PAIR}, "refuses"),
    ("data = path.stat()\n        return sizes", {"old": PAIR}, "`sizes`"),
    ("size = data.st_size\n            print(size)", {"after": '"data = path.stat()"'}, "refuses")])
def test_a_wrong_indent_or_name_in_such_a_text_is_still_reported(root, new, more, part):
    write(root, {"tools/rows.py": SIZE})
    assert part in reported(change(new, kind="change text", **more), root)[0]


def test_such_a_text_without_a_known_place_passes(root):
    new = "data = path.stat()\n        size = data.st_size\n        return size"
    assert reported(change(new, kind="change text", old=PAIR), root) == []
    write(root, {"tools/rows.py": SIZE + SIZE.replace("size_of", "size_in")})
    assert reported(change(new, kind="change text", old=PAIR), root) == []
    assert "refuses" in reported(change(new.replace("size =", "    size ="), kind="change text", old=PAIR), root)[0]
    assert "refuses" in reported(change(new), root)[0]


# ---- an import that another file reads

@pytest.mark.parametrize(("path", "base", "new", "more"), [
    ("pkg/__init__.py", "from .a import one\n", "from .a import one\nfrom .b import two", {"old": "from .a import one"}),
    ("pkg/__init__.py", '"""Rows."""\nfrom .a import one\n\nVERSION = 1\n', "from .b import two", {"after": '"from .a import one"'}),
    ("tools/all.py", '"""Rows."""\nfrom a import one\n', "from b import two", {"after": '"from a import one"'}),
    ("tools/rows.py", ROWS, "from b import (\n    one,  # noqa: F401\n    two as two,\n)", {"after": '"import json"'}),
    ("tools/rows.py", ROWS, "from b import one  # NOQA", {"after": '"import json"'}),
    ("tools/rows.py", f"# ruff: noqa: F401\n{ROWS}", "from b import one", {"after": '"import json"'}),
    ("tools/rows.py", f"{ROWS}\n\n__all__ = [\"one\", \"load_rows\"]\n", "from b import one", {"after": '"import json"'}),
    ("tools/rows.py", ROWS, "    size = 1  # noqa: F841\n    text = path.read_text()", {"old": "text = path.read_text()"})])
def test_an_import_for_another_file_passes(root, path, base, new, more):
    write(root, {path: base})
    assert reported(change(new, path=path, **more), root) == []


def test_a_new_package_file_exports_its_imports(root):
    assert reported(step("from .a import one\n\nVERSION = 1", path="pkg/__init__.py"), root) == []


@pytest.mark.parametrize(("path", "base", "new", "more", "part"), [
    ("pkg/__init__.py", "from .a import one\n", "def f():\n    import re\n    return one", {"after": '"from .a import one"'}, "the import `re`"),
    ("pkg/__init__.py", "from .a import one\n", "def f():\n    size = 1\n    return one", {"after": '"from .a import one"'}, "the variable `size`"),
    ("pkg/__init__.py", "from .a import one\n", "VERSION = two", {"after": '"from .a import one"'}, "`two`"),
    ("tools/rows.py", ROWS, "from b import one", {"after": '"import json"'}, "the import `one`"),
    ("tools/rows.py", ROWS, "from b import one  # noqa: E501", {"after": '"import json"'}, "the import `one`"),
    ("tools/rows.py", f"{ROWS}\n\n__all__ = [\"load_rows\"]\n", "import noqa_tools", {"after": '"import json"'}, "the import `noqa_tools`")])
def test_an_import_or_a_variable_that_nobody_reads_is_still_reported(root, path, base, new, more, part):
    write(root, {path: base})
    assert part in reported(change(new, path=path, **more), root)[0]


# ---- a target that nobody can read

def test_a_target_that_cannot_be_read_leaves_the_check_incomplete(held, monkeypatch):
    files = change("if config.strict:\n    text = text.strip()", after='"text = path.read_text()"')
    assert outcome(files, held, "text-code")[0]
    assert outcome(change("x = 1", path="tools/lost.py"), held, "text-code")[:2] == (True, [])
    with simulated_errors() as sim:
        shut(monkeypatch, sim, "rows.py")
        done, notes, found = outcome(files, held, "text-code")
    assert not done and "tools/rows.py" in notes[0] and "PermissionError" in notes[0] and found == []


def test_each_check_that_asks_for_the_blocks_says_what_nobody_could_read(held, monkeypatch):
    plan = pc.Plan(change("LIMIT = 2", old="LIMIT = 40"), held)
    with simulated_errors() as sim:
        shut(monkeypatch, sim, "rows.py")
        for name in ("one", "two"):
            plan.check = {"id": name}
            assert len(cc.blocks_of(plan)) == 1
    assert plan.unfinished == {"one", "two"}
