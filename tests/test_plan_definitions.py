"""Tests for scripts/plan_definitions.py: the names that a text defines."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_definitions as pd
import test_impact_search as base

# pytest finds a fixture by its name in the module of the test.
repo = base.repo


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


# --- the users of a renamed method, and of a method that a class of the same file has too ---

SHELF = "class Shelf:\n    def load(self, path):\n        return path\n\n    def load_rows(self):\n        return 1\n"
USERS = {"src/user.py": "from shelf import Shelf\n\nShelf().load(2)\n", "tests/test_shelf.py": "from shelf import Shelf\n\ns = Shelf()\nassert s.load(1)\n", "docs/guide.md": "We load the truck.\n",
         "docs/api.md": "Call Shelf.load first.\n", "src/other.py": "import json\n\n\ndef f(p):\n    return json.load(p)\n"}


def _found(repo, home, *changes):
    return base.files_of(base.search(repo, [{"outputs": [base.edit(home)], "changes": [dict({"home": [home]}, **change) for change in changes]}]))


@pytest.mark.parametrize("change", [
    {"kind": "rename", "old": "Shelf.load", "new": "Shelf.fetch"}, {"kind": "rename", "old": "load", "new": "fetch"}, {"kind": "rename", "old": "load", "new": "fetch", "search": r"\.load\("},
    {"kind": "rename", "old": "def load(self, path):", "new": "def fetch(self, path):"}, {"kind": "change signature", "old": "def load(self, path):", "new": "def load(self, path, strict):"},
    {"kind": "change signature", "old": "Shelf.load(path)", "new": "Shelf.load(path, strict)"}, {"kind": "change text", "old": "    def load(self, path):\n        return path", "new": "    def fetch(self, path):\n        return path"},
    {"kind": "remove", "old": "Shelf.load"}], ids=["class", "name", "search", "definition", "signature", "call", "text", "remove"])
def test_each_change_of_a_method_finds_its_users_and_no_other_word(repo, change):
    base.write(repo, {"src/shelf.py": SHELF, **USERS})
    assert _found(repo, "src/shelf.py", change) == ["docs/api.md", "src/user.py", "tests/test_shelf.py"]


@pytest.mark.parametrize(("home", "text", "old", "user"), [
    ("src/shelf.py", SHELF, "Shelf.load_rows", "from shelf import Shelf\n\nShelf().load_rows()\n"), ("src/a.py", "def load_x(p):\n    return p\n", "a.load_x", "from a import load_x\n\nload_x(1)\n")])
def test_a_renamed_name_with_its_class_or_its_module_finds_the_code(repo, home, text, old, user):
    base.write(repo, {home: text, "src/user.py": user})
    assert _found(repo, home, {"kind": "rename", "old": old, "new": "read_all"}) == ["src/user.py"]


def test_a_renamed_method_of_a_script_is_found_behind_a_dot(repo):
    base.write(repo, {"src/shelf.js": "class Shelf {\n  loadRows(a) {\n  }\n}\n", "src/user.js": "s.loadRows(1)\n"})
    assert _found(repo, "src/shelf.js", {"kind": "rename", "old": "Shelf.loadRows", "new": "Shelf.fetchRows"}) == ["src/user.js"]


@pytest.mark.parametrize("kind", ["rename", "change signature"])
def test_a_renamed_function_leaves_the_files_out_that_define_their_own(repo, kind):
    base.write(repo, {"src/a.py": "def load_x(p):\n    return p\n", "src/b.py": "def load_x():\n    pass\n\n\nload_x()\n", "tests/test_bb.py": "from b import load_x\n\nload_x()\n", "src/c.py": "from a import load_x\n\nload_x(1)\n"})
    assert _found(repo, "src/a.py", {"kind": kind, "old": "def load_x(p):", "new": "def read_x(p):" if kind == "rename" else "def load_x(p, q):"}) == ["src/c.py"]


def test_a_renamed_word_without_a_definition_is_still_searched(repo):
    base.write(repo, {"docs/page.md": "The crate-key opens.\n", "docs/list.md": "Take the crate-key.\n", "src/shelf.py": SHELF, "docs/api.md": "Call Shelf.size.\n"})
    assert _found(repo, "docs/page.md", {"kind": "rename", "old": "crate-key", "new": "box-key"}) == ["docs/list.md"]
    assert _found(repo, "src/shelf.py", {"kind": "rename", "old": "Shelf.size", "new": "Shelf.width"}) == ["docs/api.md"]


@pytest.mark.parametrize(("text", "hit"), [
    ("from shelf import Two\n\nTwo().make_one()\n", False), ("import shelf\n\nshelf.Two().make_one()\n", False), ("from shelf import Shelf, Two\n\nShelf().make_one()\n", True), ("from shelf import *\n\nTwo().make_one()\n", True),
    ("from shelf import Two, shelves\n\nshelves()[0].make_one()\n", True), ("def f(shelf):\n    return shelf.make_one()\n", True), ("from shelf import Three\n\nThree().make_one()\n", True), ("import shelf\n\nshelf.Shelf().make_one()\n", True)])
def test_a_method_of_another_class_of_the_edited_file_is_no_user(repo, text, hit):
    base.write(repo, {"src/shelf.py": "class Shelf:\n    def make_one(self):\n        return 1\n\n\nclass Two:\n    def make_one(self):\n        return 2\n\n\nclass Three(Shelf):\n    pass\n", "src/user.py": text})
    for change in ({"kind": "remove", "old": "Shelf.make_one"}, {"kind": "rename", "old": "Shelf.make_one", "new": "Shelf.make_two"}):
        assert _found(repo, "src/shelf.py", change) == (["src/user.py"] if hit else []), change


TWO = "from shelf import Two\n\n\n"


@pytest.mark.parametrize(("text", "hit"), [
    (TWO + "def f(shelf, t):\n    assert isinstance(t, Two)\n    return shelf.make_one()\n", True), (TWO + "from app import get_shelf\n\nget_shelf().make_one()\n", True), (TWO + "t = Two()\n\n\ndef f(t):\n    return t.make_one()\n", True),
    (TWO + "t = Two()\nt.make_one()\nt = pick()\n", True), (TWO + "for t in (Two(), pick()):\n    t.make_one()\n", True), (TWO + "Two().make_one()\n\n\ndef f(s):\n    return s.make_one()\n", True), (TWO + "Two = pick()\nTwo().make_one()\n", True),
    (TWO + "t = Two()\nt.make_one()\n", False), (TWO + "def f(t: Two):\n    return t.make_one()\n", False), (TWO + "def f(t: 'Two'):\n    s = t\n    return s.make_one()\n", False), (TWO + "Two.make_one(Two())\n", False),
    (TWO + "class A:\n    def f(self):\n        self.two = Two()\n        return self.two.make_one()\n", False), (TWO + "class A(Two):\n    def f(self):\n        return self.make_one()\n", False),
    ("import shelf as s\n\nt = s.Two()\nt.make_one()\n", False)])
def test_an_object_that_can_come_from_elsewhere_keeps_the_question_open(repo, text, hit):
    base.write(repo, {"src/shelf.py": "class Shelf:\n    def make_one(self):\n        return 1\n\n\nclass Two:\n    def make_one(self):\n        return 2\n", "src/user.py": text})
    for change in ({"kind": "remove", "old": "Shelf.make_one"}, {"kind": "rename", "old": "Shelf.make_one", "new": "Shelf.make_two"}):
        assert _found(repo, "src/shelf.py", change) == (["src/user.py"] if hit else []), change
