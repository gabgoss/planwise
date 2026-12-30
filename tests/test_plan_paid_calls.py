"""Tests for scripts/plan_paid_calls.py: the paid call that a test can reach.

No test runs a command of a sample. The samples are files with text, and the script only reads them.
"""

import ast
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_paid_calls as ppc
import plan_reach
import test_plan_checks
from test_plan_checks import write

root = test_plan_checks.root  # the fixture

RUNS = "    subprocess.run(['claude', '-p', 'hi'])\n"
ASK = f"import subprocess\n\n\ndef ask():\n{RUNS}\n\ndef load():\n    return 1\n"
CALL = "import page\n\n\ndef test_a({}):\n    {}\n"


def pays(root, test, page=ASK, **files):
    """Where `tests/test_a.py` reaches a paid call, with `lib/page.py` beside it."""
    write(root, {"tests/test_a.py": test, "lib/page.py": page, **files})
    return ppc.paid_call("tests/test_a.py", root=root)


@pytest.mark.parametrize(("line", "paid"), [
    ("page.ask()", True), ("page.load()", False), ("page.asks()", False), ("mock.patch('page.ask').start()", True), ("mock.patch('page.asking').start()", False),
    ("print('ask me')", False), ("getattr(page, 'ask')()", True), ("getattr(page, 'load')()", False), ("getattr(page, name)()", True), ("getattr(os, name)()", True),
    ("'''ask'''", False), ("pass  # page.ask()", False), ("ask = 1", False), ("importlib.import_module(name).x()", True), ("importlib.import_module('page').load()", False),
    ("subprocess.run([sys.executable, '-c', 'import page; page.ask()'])", True), ("subprocess.run([sys.executable, '-c', 'import page; page.load()'])", False), ("vars(page)[name]()", True)])
def test_a_function_counts_when_code_that_runs_names_it(root, line, paid):
    assert pays(root, CALL.format("", line)) == ("lib/page.py:5" if paid else None)


@pytest.mark.parametrize(("page", "line", "paid"), [
    (f"def load():\n    return ask()\n\n\ndef ask():\n{RUNS}", "page.load()", True), (f"def load():\n    '''See ask.'''\n\n\ndef ask():\n{RUNS}", "page.load()", False),
    ("OUT = subprocess.run(['claude', '-p', 'hi'])\n", "pass", True), ("CMD = ['claude', '-p', 'hi']\n", "pass", False), ("CMD = ['claude', '-p', 'hi']\n", "run(page.CMD)", True),
    ("CMD = ['claude', '-p', 'hi']\n\n\ndef go():\n    run(CMD)\n", "page.go()", True), ("CMD = ['claude', '-p', 'hi']\n\n\ndef go():\n    run(CMD)\n", "page.load()", False),
    ("FORM = re.compile('--max-budget-usd')\n", "pass", False), ("GO = lambda: run(['claude', '-p', 'hi'])\n", "pass", True), ("client = Anthropic()\n", "pass", True),
    (f"class Runner:\n    def go(self):\n    {RUNS}", "page.Runner()", True), (f"class Runner:\n    def go(self):\n    {RUNS}", "thing.go()", True), (f"class Runner:\n    def go(self):\n    {RUNS}", "thing.stop()", False),
    (f"class Runner:\n    def __enter__(self):\n    {RUNS}\n\ndef make():\n    return Runner()\n", "page.make()", True), ("class Runner:\n    CMD = ['claude', '-p', 'hi']\n", "page.load()", False),
    ("class Runner:\n    CMD = ['claude', '-p', 'hi']\n", "run(thing.CMD)", True), (f"@register\ndef ask():\n{RUNS}", "pass", True), (f"@functools.lru_cache(maxsize=1)\ndef ask():\n{RUNS}", "pass", False),
    (f"def ask():\n{RUNS}\n\nif __name__ == '__main__':\n    ask()\n", "pass", False), (f"def ask():\n{RUNS}\n\nif __name__ == '__main__':\n    ask()\n", "run([sys.executable, 'lib/page.py'])", True),
    (f"def ask():\n{RUNS}\n\nif __name__ == '__main__':\n    pass\n", "run([sys.executable, 'lib/page.py'])", False), (f"if ready:\n    def ask():\n    {RUNS}", "pass", False), (f"if ready:\n{RUNS}", "pass", True),
    (f"def __getattr__(name):\n{RUNS}", "pass", True), ("NOTE = 'see how claude -p works'\n", "page.NOTE", False), (f"def ask(:\n{RUNS}", "pass", True),
    (f"@register\nclass Runner:\n    def go(self):\n    {RUNS}", "pass", True), (f"try:\n    fast()\nexcept OSError:\n{RUNS}", "pass", True), (f"X = {{'go': ask}}\n\n\ndef ask():\n{RUNS}", "pass", True)])
def test_only_code_that_can_run_counts(root, page, line, paid):
    found = pays(root, CALL.format("", line), page)
    assert (found is not None) == paid and (not paid or found.startswith("lib/page.py:"))


def test_a_file_that_only_an_idle_function_imports_or_starts_is_left_out(root):
    more = {"lib/deep.py": "subprocess.run(['claude', '-p', 'hi'])\n", "lib/go.sh": "claude -p hi\n"}
    page = "def load():\n    return 1\n\n\ndef late():\n    import deep\n\n\ndef start():\n    run('bash lib/go.sh')\n"
    for line, spot in (("page.load()", None), ("page.late()", "lib/deep.py:1"), ("page.start()", "lib/go.sh:1")):
        assert pays(root, CALL.format("", line), page, **more) == spot, line


@pytest.mark.parametrize(("conftest", "asked", "paid"), [
    ("@pytest.fixture\ndef answer():\n{}", "answer", True), ("@pytest.fixture\ndef answer():\n{}", "store", False), ("@pytest.fixture(autouse=True)\ndef answer():\n{}", "", True),
    ("@pytest.fixture(name='reply')\ndef answer():\n{}", "reply", True), ("def pytest_configure(config):\n{}", "", True), ("def helper():\n{}", "", False),
    ("def helper():\n{}\n\n@pytest.fixture\ndef deep():\n    helper()\n\n\n@pytest.fixture\ndef answer(deep):\n    pass\n", "answer", True)])
def test_a_fixture_and_a_hook_of_conftest_count(root, conftest, asked, paid):
    found = pays(root, CALL.format(asked, "pass"), **{"tests/conftest.py": "import pytest\n\n\n" + conftest.format(RUNS)})
    assert (found is not None) == paid and (not paid or found.startswith("tests/conftest.py:"))


def test_code_of_the_test_file_itself_counts_without_a_name(root):
    assert pays(root, f"def helper():\n{RUNS}") == "tests/test_a.py:2"
    assert pays(root, "import page\n\n\ndef test_a():\n    pass\n\n\nif __name__ == '__main__':\n    page.ask()\n") is None, "a test runner does not run this block"
    assert pays(root, "from page import *\n") == "lib/page.py:5", "the runner takes each test that the star brings"


def test_an_import_of_a_function_is_no_call(root):
    test = "import front\n\n\ndef test_a():\n    front.{}()\n"
    for text, name, paid in (("from page import ask, load\n", "load", False), ("from page import ask, load\n", "ask", True), ("from page import ask as put\n", "put", True), ("from page import *\n", "load", True)):
        assert (pays(root, test.format(name), **{"lib/front.py": text}) is not None) == paid, (text, name)
    assert pays(root, "from page import ask\n") == "lib/page.py:5", "a test runner takes an imported test"


def test_a_plugin_that_a_conftest_names_is_loaded(root):
    page = f"import pytest\n\n\n@pytest.fixture(autouse=True)\ndef each():\n{RUNS}"
    for word, paid in (("page", True), ("pages", False)):
        assert (pays(root, CALL.format("", "pass").replace("import page\n", ""), page, **{"tests/conftest.py": f"pytest_plugins = ['{word}']\n"}) is not None) == paid


def test_a_script_test_reads_no_conftest(root):
    write(root, {"tests/conftest.py": "ask = Anthropic()\n", "tests/page.test.js": "ask()\n", "tests/test_a.py": ""})
    assert ppc.paid_call("tests/page.test.js", root=root) is None and ppc.paid_call("tests/test_a.py", root=root) == "tests/conftest.py:1"


# --- a name means what Python binds it to ---

FREE = "def ask():\n    pass\n\n\ndef load():\n    pass\n"
MAIN = f"def main():\n{RUNS}"
TWO = "import free\nimport page\n{}\n\ndef test_a():\n    {}\n"


@pytest.mark.parametrize(("top", "line", "paid"), [
    ("", "free.main()", False), ("", "page.main()", True), ("import page as other", "other.main()", True), ("import front", "front.main()", True), ("import front", "front.begin()", True),
    ("from page import main as begin", "free.main()", True), ("from front import begin", "begin()", True), ("from free import main", "main()", False), ("from front import page as deep", "deep.main()", True),
    ("import front", "front.page.main()", True), ("", "thing.main()", True), ("import front", "thing.begin()", True), ("", "mock.patch('free.main').start()", False), ("", "mock.patch('page.main').start()", True),
    ("", "mock.patch.object(free, 'main').start()", False), ("", "mock.patch.object(page, 'main').start()", True), ("", "getattr(free, 'main')()", False), ("", "getattr(thing, 'main')()", True),
    ("", "free.make().main()", True), ("", "''.main()", False), ("go = free.main", "go()", False), ("go = page.main", "go()", True), ("def main():\n    pass\n", "main()", False),
    ("main = 1\nmain = free.main", "main()", True), ("from absent import *", "main()", True), ("from os import *", "main()", True)])
def test_a_name_counts_in_the_module_that_binds_it(root, top, line, paid):
    more = {"lib/free.py": "def main():\n    pass\n\n\ndef make():\n    pass\n", "lib/front.py": "import page\nfrom page import main\nfrom page import main as begin\n"}
    assert pays(root, TWO.format(top, line), MAIN, **more) == ("lib/page.py:2" if paid else None)


def test_a_free_function_with_the_name_of_a_paid_method_does_not_hide_the_method(root):
    page = f"class Runner:\n    def ask(self):\n    {RUNS}"
    for line, paid in (("made.ask()", True), ("free.ask()", False)):
        assert (pays(root, TWO.format("", line).replace("test_a()", "test_a(made)"), page, **{"lib/free.py": FREE}) is not None) == paid, line


def test_a_call_of_a_library_does_not_run_a_function_with_the_same_name(root):
    test = "{}\nimport page\n\n\ndef test_a():\n    {}\n"
    page = f"import subprocess\n\n\ndef run():\n{RUNS}"
    for top, line, paid in (("import subprocess", "subprocess.run(['git'])", False), ("from subprocess import run", "run(['git'])", False), ("import outer", "outer.run()", False), ("import subprocess", "subprocess.run(['git']).run()", True),
                            ("import subprocess", "print(run)", True), ("import subprocess", "page.subprocess.run(['git'])", False), ("import twice", "twice.run()", True)):
        assert (pays(root, test.format(top, line), page, **{"a/twice.py": "", "b/twice.py": ""}) is not None) == paid, line


@pytest.mark.parametrize(("body", "paid"), [
    ("def test_a():\n    ask = 1\n    print(ask)\n", False), ("def test_a():\n    ask = page.ask\n    ask()\n", True), ("def helper(ask):\n    ask()\n", False), ("def test_a():\n    print([ask for ask in 'ab'])\n    ask()\n", True),
    ("def test_a():\n    def ask():\n        pass\n    ask()\n", False), ("def test_a():\n    from page import ask as go\n    go()\n", True), ("def test_a():\n    from page import load as ask\n    ask()\n", False),
    ("def test_a():\n    global ask\n    ask()\n", True), ("def test_a():\n    ask = 1\n\n\ndef test_b():\n    ask()\n", True), ("def test_a():\n    if (ask := 1):\n        print(ask)\n", False),
    ("def test_a():\n    print(lambda ask: ask)\n", False), ("def test_a():\n    ask = 1\n    ask.ask()\n", True)])
def test_a_local_name_is_no_function(root, body, paid):
    assert (pays(root, f"import page\n\n\n{body}") is not None) == paid


@pytest.mark.parametrize(("child", "line", "paid"), [
    ("from base import Base\n\n\nclass Child(Base):\n    def go(self):\n        self.start()\n", "made.go()", True), ("import base\n\n\nclass Child(base.Base):\n    def go(self):\n        self.start()\n", "made.go()", True),
    ("class Child:\n    def start(self):\n        pass\n\n    def go(self):\n        self.start()\n", "made.go()", False), ("class Child:\n    def __init__(self, start):\n        self.start = start\n\n    def go(self):\n        self.start()\n", "made.go()", False),
    ("class Child:\n    @classmethod\n    def start(cls):\n        pass\n\n    @classmethod\n    def go(cls):\n        cls.start()\n", "child.Child.go()", False), ("class Child(unknown()):\n    def go(self):\n        self.start()\n", "made.go()", True),
    ("class Child:\n    def go(self, other):\n        other.start()\n", "made.go()", True), ("def start():\n    pass\n\n\nclass Child:\n    def go(self):\n        start()\n", "made.go()", False)])
def test_a_method_of_the_own_object_is_one_of_its_class_or_a_base(root, child, line, paid):
    base = f"import subprocess\n\n\nclass Base:\n    def start(self):\n    {RUNS}"
    assert pays(root, f"import base\nimport child\n\n\ndef test_a(made):\n    {line}\n", "", **{"lib/base.py": base, "lib/child.py": child}) == ("lib/base.py:6" if paid else None)


def test_an_expression_too_deep_to_follow_counts_each_of_its_names(root):
    deep = " + ".join(["1"] * 1500)
    for name, paid in (("page.ask()", True), ("page.load()", False)):
        assert (pays(root, f"import page\n\n\ndef test_a():\n    x = {name} + {deep}\n") is not None) == paid


def test_a_text_of_a_constant_counts_with_the_name_of_the_constant(root):
    front = "import page\n\nWORDS = {'ask'}\n\n\ndef names():\n    return WORDS\n\n\ndef idle():\n    pass\n"
    for line, paid in (("front.idle()", False), ("front.names()", True), ("print(front.WORDS)", True)):
        assert (pays(root, TWO.format("import front", line), **{"lib/front.py": front, "lib/free.py": ""}) is not None) == paid, line


def test_a_parameter_names_a_fixture_and_no_other_function(root):
    conftest = "import pytest\nfrom page import ask\n\n\n@pytest.fixture\ndef answer():\n    return ask()\n"
    for asked, paid in (("answer", True), ("ask", False)):
        assert (pays(root, CALL.format(asked, "pass"), **{"tests/conftest.py": conftest}) is not None) == paid, asked


def test_a_started_program_of_another_language_counts_as_a_whole(root):
    more = {"tools/go.sh": "# claude -p no\nif false; then\n  claude -p hi\nfi\n", "tests/page.test.js": "run('bash tools/go.sh')\n"}
    assert pays(root, "run('bash tools/go.sh')\n", **more) == "tools/go.sh:3"
    assert ppc.paid_call("tests/page.test.js", root=root) == "tools/go.sh:3"


# --- a text that is only shown starts nothing ---

TEXTS = ("claude -p hi", "page.ask", "ask", "bash tools/go.sh", "import page; page.ask()")  # a hit, two names, a command and code


def shows(root, line, top="import sys"):
    """The texts that count when this line of a test holds them in the place of `TEXT`, or its place in `{TEXT}`."""
    return [text for text in TEXTS if pays(root, f"import page\n{top}\n\n\ndef test_a():\n    {line.replace('TEXT', text)}\n", **{"tools/go.sh": "claude -p hi\n"})]


@pytest.mark.parametrize("line", [
    "print('TEXT')", "print(1, 'TEXT', sep=' ')", "print('claude', '-p', 'TEXT')", "print('TEXT', file=sys.stdout)", "print('TEXT', file=sys.stderr)",
    "sys.stdout.write('TEXT')", "sys.stderr.write('TEXT')",
    "raise ValueError('TEXT')", "raise errors.PageError(1, 'TEXT') from None", "sys.exit('TEXT')",
    "parser.add_argument('--all', help='TEXT')", "ArgumentParser(description='TEXT')", "ArgumentParser(epilog='TEXT')", "ArgumentParser(usage='TEXT')", "parser.add_argument('--all', metavar='TEXT')",
    "print(f'TEXT{1}')", "print(f'{1};TEXT')", "print('TEXT' + str(1))", "print('see ' + (str(1) + 'TEXT'))"])
def test_a_text_that_is_only_shown_starts_nothing(root, line):
    assert shows(root, line) == []


@pytest.mark.parametrize(("line", "top"), [
    ("print('TEXT', file=handle)", ""), ("print('TEXT', **options)", ""), ("print('TEXT', file=sys.stdout)", "from front import sys"), ("print('TEXT', file=sys.stdin)", "import sys"),
    ("print('TEXT')", "def print(text):\n    run(text)"), ("print('TEXT')", "from front import start as print"), ("print('TEXT')", "from front import *"), ("print('TEXT')", "print = run"),
    ("print = run; print('TEXT')", ""), ("sys.stdout.write('TEXT')", "sys = shell"), ("sys.exit('TEXT')", "import front as sys"), ("shell.stdout.write('TEXT')", ""), ("shell.exit('TEXT')", ""),
    ("raise start('TEXT')", ""), ("raise ValueError(start('TEXT'))", ""), ("raise ValueError(1) from start('TEXT')", ""), ("run('--all', input='TEXT')", ""),
    ("print(f\"{start('TEXT')}\")", ""), ("print(1 + start('TEXT'))", ""), ("text = 'TEXT'; print(text); subprocess.run(text, shell=True)", ""), ("print(text := 'TEXT')", "")])
def test_a_text_that_code_can_use_counts(root, line, top):
    assert shows(root, line, top) == list(TEXTS)


def test_a_value_in_the_braces_of_a_shown_text_is_code(root):
    page = f"def start():\n{RUNS}\n\ndef load():\n    print(f'{{start()}}')\n"
    assert pays(root, CALL.format("", "page.load()"), page) == "lib/page.py:2"
    assert pays(root, CALL.format("", "print(f'{page.ask()}')")) == "lib/page.py:5" == pays(root, CALL.format("", "print('a' + page.ask())"))


def test_a_print_in_a_text_of_code_shows_its_text_too(root):
    for line, paid in (("print(1); print('page.ask')", False), ("print = page.load; print('page.ask')", True)):
        assert (pays(root, CALL.format("", f"run([sys.executable, '-c', \"import page; {line}\"])")) is not None) == paid, line


def test_the_attributes_of_a_class_are_read_once_and_hold_each_name():
    node = ast.parse("class Press:\n    size = 3\n\n    def start(self):\n        self.rows = other.rows_of = 1\n").body[0]
    found = ppc._attributes_of(node)
    assert found == {"size", "start", "rows"} and ppc._attributes_of(node) is found


# --- the patterns of a paid call are no command ---

def test_the_list_of_the_patterns_itself_starts_nothing(root):
    source = Path(plan_reach.__file__).read_text(encoding="utf-8")
    forms = next(ast.get_source_segment(source, node) for node in ast.parse(source).body if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "PAID_COMMANDS")
    use = "\n\n\ndef load(text):\n    return any(re.search(form, text) for form in PAID_COMMANDS)\n"
    more = f"PAID_COMMANDS = {(*plan_reach.PAID_COMMANDS, 'claude -p hi')!r}"
    fewer = f"PAID_COMMANDS = {plan_reach.PAID_COMMANDS[:-1]!r}"
    for page, line, paid in ((forms + use, "page.load('')", False), (forms + use, "run(page.PAID_COMMANDS)", False), (f"PAID_COMMANDS = {list(plan_reach.PAID_COMMANDS)!r}" + use, "page.load('')", False),
                             (more + use, "page.load('')", True), (fewer + use, "page.load('')", True), (forms + use + RUNS, "page.load('')", True), (forms + use, "run('claude ' + '--max-budget-usd 1')", True)):
        assert (pays(root, CALL.format("", line), page) is not None) == paid, (page, line)


# --- a constant that another constant holds ---

@pytest.mark.parametrize(("page", "line", "paid"), [
    ("NOTE = 'run ' + LINE", "page.load()", False), ("NOTE = f'run {LINE}'", "page.load()", False), ("NOTE = [LINE]\nMORE = {'a': NOTE}", "page.load()", False),
    ("NOTE = 'run ' + LINE", "run(page.NOTE)", True), ("NOTE = [LINE]\nMORE = {'a': NOTE}", "run(page.MORE)", True), ("NOTE = 'run ' + LINE", "run(thing.NOTE)", True), ("NOTE = 'run ' + LINE", "run(vars(page)[name])", True),
    ("NOTE = 'run ' + LINE\nrun(NOTE)", "page.load()", True), ("NOTE = run(LINE)", "page.load()", True), ("os.environ['NOTE'] = LINE", "page.load()", True), ("tool.note = LINE", "page.load()", True), ("NOTE = tool['note'] = LINE", "page.load()", True),
    ("pytest_plugins = LINE", "page.load()", True), ("NOTE = {'go': ask}", "page.load()", True), ("NOTE = [HELD]\nHELD = {'go': ask}", "page.load()", True), ("NOTE = [Runner]\n\n\nclass Runner:\n    CMD = 'claude -p hi'", "page.load()", True),
    ("ask = 1\nNOTE = [ask]", "page.load()", True), ("LINE += ' more'\nNOTE = [LINE]", "page.load()", True)])
def test_a_constant_in_another_constant_counts_with_the_name_of_the_other(root, page, line, paid):
    text = f"import os\n\nLINE = 'claude -p hi'\n{page}\n\n\ndef load():\n    return 1\n\n\ndef ask():\n{RUNS}"
    assert (pays(root, CALL.format("", line), text) is not None) == paid


# --- a text that only finds an entry of a dictionary ---

@pytest.mark.parametrize(("body", "paid"), [
    ("rows = {}\nrows.pop('ask', None)", False), ("rows = {'a': 1}\nprint(rows.get('ask'))", False), ("rows = {}\ndef inner():\n    rows.pop('ask', None)\ninner()", False),
    ("rows = {}\nrows.pop('a', 'ask')", True), ("rows = {}\nrows.setdefault('ask')", True), ("rows = {}\nrows.pop(page.ask)", True), ("rows = {'a': page.ask}\nrows.pop('a')()", True), ("rows = {}\nrows.ask('ask')", True),
    ("rows = make()\nrows.pop('ask', None)", True), ("rows = {}\nrows = make()\nrows.pop('ask', None)", True), ("made.pop('ask', None)", True), ("rows.pop('ask', None)", True),
    ("rows = {}\ndef inner():\n    nonlocal rows\n    rows = make()\ninner()\nrows.pop('ask', None)", True), ("global rows\nrows = {}\nrows.pop('ask', None)", True),
    ("for rows in made:\n    rows.pop('ask', None)\ndef inner():\n    rows = {}", True), ("rows = {}\ndef inner(rows):\n    rows.pop('ask', None)\ninner(made)", True)])
def test_a_text_that_only_finds_an_entry_of_a_dictionary_is_no_name(root, body, paid):
    lines = body.replace("\n", "\n    ")
    assert (pays(root, f"import page\n\n\ndef test_a(made):\n    {lines}\n") is not None) == paid


def test_a_dictionary_at_the_level_of_a_code_text_can_be_bound_anew(root):
    code = "import page\nrows = {}\ndef fill():\n    global rows\n    rows = page\nfill()\nrows.pop('ask', None)\n"
    assert pays(root, CALL.format("", f"run([sys.executable, '-c', {code!r}])")) == "lib/page.py:5"
