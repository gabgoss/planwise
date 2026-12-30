"""Tests for scripts/plan_definitions.py: the names that a text defines."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_definitions as pd


@pytest.mark.parametrize(("text", "tops", "members"), [
    ("def load(a):\n    b = 1\n\n    def inner():\n        pass\n", ["load"], []), ("async def load():\n    pass\n", ["load"], []), ("class Table:\n    size = 1\n\n    def load(self):\n        pass\n", ["Table"], ["Table.load", "Table.size"]),
    ("class A:\n    class B:\n        def c(self):\n            pass\n", ["A"], ["A.B", "A.B.c"]), ("LIMIT = 3\n", ["LIMIT"], []), ("a = b = 1\n", ["a", "b"], []), ("a, (b, *c) = x\n", ["a", "b", "c"], []), ("a: int = 1\nb: int\n", ["a"], []),
    ("try:\n    import json\nexcept ImportError:\n    json = None\nelse:\n    a = 1\n", ["json", "a"], []), ("if x:\n    a = 1\nelse:\n    b = 1\n", ["a", "b"], []), ("a[0] = 1\na.b = 2\na += 1\n", [], []),
    ("run(a=1)\nx = {'b': 1}\n", ["x"], []), ("from c import d\nfor e in d:\n    pass\n", [], []), ("def f(a: str, *, b=1):\n    c: int = 1\n", ["f"], []), ("def (:\nLIMIT = 3\n  a = 1\n  def load():\n", ["LIMIT", "load"], []),
    ("class A:\n    a: int = 1\n    b: int\n    c, d = 1, 2\n    if x:\n        e = 1\n", ["A"], ["A.a", "A.b", "A.c", "A.d", "A.e"]), ("class A:\n    def f(self):\n        a = 1\n        self.b = 2\n        self.c: int = 3\n", ["A"], ["A.f"])])
def test_what_python_code_defines(text, tops, members):
    names = pd.names_of(text, "a.py")
    assert (sorted(names.tops), sorted(names.members)) == (sorted(tops), sorted(members))


@pytest.mark.parametrize(("file", "text", "tops"), [
    ("a.js", "export default async function load(a) {\n  const b = 1\n}\n", ["load"]), ("a.ts", "export interface Row {\n  id: string\n}\ntype Id = string\nenum Kind { A }\nlet a = 1, b = 2\nvar c\n", ["Row", "Id", "Kind", "a", "c"]),
    ("a.js", "const a = {\n  load: 1,\n  save() {\n  }\n}\nload(1)\n", ["a"]), ("a.js", "return class {\n}\n", []), ("a.rs", "pub(crate) fn load() {\n}\npub struct Table;\nimpl Table {\n    pub const fn size() {\n    }\n}\n", ["load", "Table", "size"]),
    ("a.go", "func (t *T) Load() error {\n}\nfunc Save() {\n}\ntype T struct {\n}\nvar x = 1\n", ["Load", "Save", "T", "x"]), ("a.sh", "load_x() {\n  local a=1\n}\nfunction save-x {\n}\nrest ()\n{\n}\nB=1\nload_x\n", ["load_x", "save-x", "rest"]),
    ("tool", "#!/bin/bash\nload() {\n}\n", ["load"]), ("a.yml", "run: make\nclass: a\ntype: b\n", []), ("a.json", '{\n"type": 1\n}\n', []), ("a.md", "type of rows\nclass Table is old\nfunction load(a)\n", ["load"]), ("a.ps1", "function Get-Row {\n}\n$a = 1\n", ["Get-Row"])])
def test_what_code_of_another_language_defines(file, text, tops):
    assert sorted(pd.names_of(text, file).tops) == sorted(tops)


@pytest.mark.parametrize(("text", "old", "taken"), [
    ("LIMIT = 3\nB = LIMIT\n", "LIMIT", ["LIMIT"]), ("LIMIT = 3\nB = LIMIT\n", "LIMIT = 3", ["LIMIT"]), ("LIMIT = 3\nB = LIMIT\n", "B  =  LIMIT", ["B"]), ("def f():\n    b = 1\n\n\nb = 1\n", "    b = 1", []),
    ("class T:\n    def load(self):\n        pass\n", "T.load", ["T.load"]), ("class T:\n    def load(self):\n        pass\n", "load", ["T.load"]), ("class T:\n    def load(self):\n        pass\n\n\ndef load():\n    pass\n", "load", ["load"]),
    ("class T:\n    def load(self):\n        pass\n", "a.T.load", ["T.load"]), ("class T:\n    def load(self):\n        pass\n", "T.size", []), ("def f():\n    pass\n", "a.py", []), ("def f():\n    return g()\n", "return g()", []),
    ("class T:\n    def load(self):\n        pass\n", "class T:\n    def load(self):", ["T", "T.load"]), ("x = 1\n", "def gone():\n    pass", ["gone"]), ("x = 1\n", "", [])])
def test_the_definitions_that_an_old_text_takes(text, old, taken):
    assert sorted(pd.taken(text, "scripts/a.py", old)) == taken


PAGE = "# Page\n\n## Old rows\n\nOne two\nthree.\n\n## New rows\n\nOne two three.\n"


@pytest.mark.parametrize(("old", "new", "every", "text"), [
    ("One two three.", "", False, PAGE.replace("One two\nthree.", "")), ("One  two\nthree.", "Four.", True, PAGE.replace("One two\nthree.", "Four.").replace("One two three.", "Four.")), ("## Old rows", "", False, "# Page\n\n## New rows\n\nOne two three.\n"),
    ("the Old rows section", "", False, "# Page\n\n## New rows\n\nOne two three.\n"), ("## Old rows", "## Rows", False, PAGE.replace("Old rows", "Rows")), ('"One two"', "Six", False, PAGE.replace("One two\n", "Six\n")), ("## Page", "", False, PAGE), ("none here", "x", False, PAGE)])
def test_a_text_leaves_a_file(old, new, every, text):
    assert pd.taken_out(PAGE, "docs/page.md", old, new, every) == text


def test_a_heading_mark_in_code_is_a_comment():
    assert pd.taken_out("## Old rows\nx = 1\n", "a.py", "## Old rows") == "\nx = 1\n"
