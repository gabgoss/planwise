"""Tests for scripts/plan_code_paths.py: the paths that Python code means, lists and searches.

No code of a sample runs. The samples are texts, and the script only parses them.
"""

import ast
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_code_paths as cp

NAME = "tests/test_a.py"
LIB = "from pathlib import Path\n\nDOCS = Path('docs')\n"


class Index:
    """The three calls that the code asks for, with one other file."""

    reach = property(lambda self: self)

    def _imported(self, module, _folder):
        return ["lib/paths.py"] if module == "paths" else [None]

    def module(self, name):
        return cp._Code(self, name, ast.parse(LIB))

    def spots(self, _name, value):
        return [value[2]]


def code(text, behind=None):
    return cp._Code(Index(), NAME, ast.parse(text), behind)


def last(text):
    """The paths of the value that the last line binds to X, where None stands for one that nobody knows."""
    own = code(text)
    node = own.tree.body[-1].value
    return {value and value[2] for value in own.value(node, (own.tree,))}


@pytest.mark.parametrize(("text", "wanted"), [
    ("X = 'docs/page.md'", {"docs/page.md"}), ("X = 'docs\\\\page.md'", {"docs/page.md"}), ("X = __file__", {NAME}), ("X = Path(__file__).resolve().parent / 'a.md'", {"tests/a.md"}),
    ("X = Path(__file__).parents[1] / 'docs'", {"docs"}), ("X = os.path.join(os.path.dirname(__file__), 'a.md')", {"tests/a.md"}), ("X = Path('docs').joinpath('a', 'b.md')", {"docs/a/b.md"}),
    ("X = Path.cwd() / 'docs'", {"docs"}), ("X = 'a' if ready else 'b'", {"a", "b"}), ("HERE = Path('docs')\nX = HERE / 'a.md'", {"docs/a.md"}), ("A, B = 'a', 'b'\nX = B", {"b"}),
    ("for one in ('a', 'b'):\n    pass\nX = Path('docs') / one", {"docs/a", "docs/b"}), ("def at(name):\n    return Path('docs') / name\n\n\nX = at('a.md')", {"docs/a.md"}),
    ("from paths import DOCS\nX = DOCS / 'a.md'", {"docs/a.md"}), ("import paths\nX = paths.DOCS", {"docs"}), ("X = tmp_path / 'a.md'", {None}), ("X = ask()", {None}), ("X = ' '.join('ab')", {None})])
def test_each_kind_of_path_is_resolved(text, wanted):
    assert last(text) == wanted


def test_a_value_says_whether_it_is_a_path_a_file_or_a_text():
    for text, kind in (("X = Path('a.md')", "path"), ("X = open('a.md')", "file"), ("X = open('a.md').read()", "text"), ("X = Path('a.md').read_bytes().decode('utf-8')", "text"), ("X = Path('a.md').read_text().replace('\\r\\n', '\\n')", "text")):
        own = code(text)
        assert own.value(own.tree.body[0].value, (own.tree,)) == {(kind, False, "a.md")}, text
    assert last("X = Path('a.md').read_text().replace('a', 'b')") == {None}, "another text than the file holds"


def test_a_field_of_a_case_and_a_fixture_are_resolved():
    own = code("import pytest\n\n\n@pytest.fixture\ndef page():\n    return Path('docs/page.md')\n\n\ndef test_a(page):\n    assert 'Old' in page.read_text()\n\n\n"
               "class Case(TestCase):\n    def setUp(self):\n        self.text = open('docs/page.md').read()\n\n    def test_b(self):\n        self.assertIn('New', self.text)\n")
    assert list(own.searches("docs/page.md")) == [("Old", 10), ("New", 18)] and list(own.searches("docs/other.md")) == []


@pytest.mark.parametrize(("call", "path", "wanted"), [
    ("Path('docs').glob('*.md')", "docs/a.md", (1, True)), ("Path('docs').glob('*.md')", "docs/deep/a.md", None), ("Path('docs').rglob('*.md')", "docs/deep/a.md", (1, True)),
    ("glob.glob('docs/*.md')", "docs/a.md", (1, True)), ("glob.glob('docs/*.md')", "docs/a.py", None), ("Path('docs').iterdir()", "docs/a.md", (1, False)), ("os.listdir('docs')", "docs/deep/a.md", None),
    ("os.walk('docs')", "docs/deep/a.md", (1, False)), ("os.walk('docs')", "docs2/a.md", None)])
def test_a_call_that_lists_a_folder_is_found(call, path, wanted):
    assert code(f"X = {call}").lists(path, path.rpartition("/")[0]) == wanted


def test_code_that_a_plan_adds_knows_the_names_of_its_file():
    behind = code("PAGE = Path('docs/page.md')\n\n\ndef load(name):\n    return Path(name).read_text()\n")
    assert list(code("def test_a():\n    assert 'Old' in PAGE.read_text()\n", behind).searches("docs/page.md")) == [("Old", 2)]


@pytest.mark.parametrize(("pattern", "path", "hit"), [
    ("docs/*.md", "docs/a.md", True), ("docs/*.md", "docs/b/a.md", False), ("docs/**/*.md", "docs/a.md", True), ("docs/**/*.md", "docs/b/c/a.md", True), ("docs/?.md", "docs/ab.md", False),
    ("docs/[!a].md", "docs/a.md", False), ("docs/[!a].md", "docs/b.md", True), ("docs/a.md", "docs/aXmd", False)])
def test_a_path_pattern_is_read_as_a_glob(pattern, path, hit):
    assert bool(cp.re.fullmatch(cp._glob_form(pattern), path)) == hit
