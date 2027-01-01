"""Tests for scripts/plan_reach.py: the files that a command starts.

No test runs a command of a sample. The samples are files with text, and the script only reads them.
"""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_reach as pr
import test_plan_checks
from test_plan_checks import write

root = test_plan_checks.root  # the fixture


# --- reachable ---

def test_reachable_follows_scripts_imports_and_script_names(root):
    write(root, {
        "tools/run.py": "import helper\nfrom pkg import rows\n\n\ndef main():\n    \"\"\"See tools/unused.py.\"\"\"\n    call([sys.executable, 'tools/child.py'])  # tools/noted.py\n",
        "tools/helper.py": "import run\nX = 'bash tools/last.sh --all'\n", "pkg/rows.py": "", "pkg/__init__.py": "", "tools/child.py": "", "tools/unused.py": "",
        "tools/noted.py": "", "tools/last.sh": "#!/bin/sh\n# node tools/off.js\nnode tools/page.js\n", "tools/page.js": "const x = require('./part')\n", "tools/part.js": "", "tools/off.js": ""})
    wanted = {"tools/run.py", "tools/helper.py", "pkg/rows.py", "pkg/__init__.py", "tools/child.py", "tools/last.sh", "tools/page.js", "tools/part.js"}
    assert set(pr.reachable("python tools/run.py --all", root=root)) == wanted
    assert set(pr.reachable("cd tools && python run.py", root=root)) == wanted
    assert set(pr.reachable("python run.py", root=root, folder="tools")) == wanted
    assert set(pr.reachable("python tools\\run.py", root=root, powershell=True)) == wanted
    assert set(pr.reachable(f'python "{(root / "tools" / "run.py").as_posix()}"', root=root)) == wanted
    assert pr.reachable("cat tools/run.py", root=root) == [] == pr.reachable("python tools/absent.py", root=root)


@pytest.mark.parametrize(("text", "wanted"), [
    ("pytest tests/a", {"tests/a/test_one.py", "tests/a/b/two_test.py", "tests/conftest.py", "tests/a/conftest.py"}),
    ("pytest tests/a/", {"tests/a/test_one.py", "tests/a/b/two_test.py", "tests/conftest.py", "tests/a/conftest.py"}),
    ("python -m pytest -q -c tests/pytest.ini tests/a/test_one.py::test_x", {"tests/a/test_one.py", "tests/conftest.py", "tests/a/conftest.py"}),
    ("uv run pytest -k tests/a tests/test_top.py", {"tests/test_top.py", "tests/conftest.py"}),
    ("coverage run -m pytest tests/test_top.py", {"tests/test_top.py", "tests/conftest.py"}),
    ("pytest tests/test_*.py", {"tests/test_top.py", "tests/conftest.py"}),
    ("python -m unittest tests.test_top.Case.test_x", {"tests/test_top.py", "tests/conftest.py"}),
    ("pytest", {"tests/a/test_one.py", "tests/a/b/two_test.py", "tests/test_top.py", "tests/conftest.py", "tests/a/conftest.py"})])
def test_reachable_takes_the_test_files_and_the_setup_files_above_them(root, text, wanted):
    write(root, dict.fromkeys(["tests/a/test_one.py", "tests/a/b/two_test.py", "tests/a/helper.py", "tests/test_top.py", "tests/conftest.py", "tests/a/conftest.py",
                               "tests/other/conftest.py", "tests/pytest.ini"], ""))
    assert set(pr.reachable(text, root=root)) == wanted


def test_an_import_that_a_path_setting_resolves_is_found_by_its_one_name(root):
    write(root, {"tests/test_page.py": "import page\nimport json\n", "deep/down/page.py": "", "deep/down/json.py": ""})
    assert set(pr.reachable("pytest tests", root=root)) == {"tests/test_page.py", "deep/down/page.py"}
    write(root, {"other/page.py": ""})
    assert set(pr.reachable("pytest tests", root=root)) == {"tests/test_page.py"}, "two files have the name, so nobody can tell"


@pytest.mark.parametrize(("text", "wanted"), [
    ("claude -p '/note-maker --dry-run'", [".claude/skills/note-maker/SKILL.md", ".claude/skills/note-maker/scripts/make.py"]),
    ("claude -p '/note-makers now'", []), ("claude -p 'read docs/note-maker'", []), ("claude --agent page-judge -p hi", [".claude/agents/page-judge.md"]),
    ("Skill(skill: \"note-maker\")", [".claude/skills/note-maker/SKILL.md", ".claude/skills/note-maker/scripts/make.py"]),
    ("Workflow(name: \"page-flow\", args: {})", [".claude/workflows/page-flow.js"]), ("echo '/note-maker'", [])])
def test_reachable_follows_an_installed_skill_agent_or_workflow(root, text, wanted):
    write(root, {".claude/skills/note-maker/SKILL.md": "# Notes\n\nRun `python scripts/make.py`.\n", ".claude/skills/note-maker/scripts/make.py": "",
                 ".claude/agents/page-judge.md": "# Judge\n", ".claude/workflows/page-flow.js": "log('x')\n"})
    assert sorted(pr.reachable(text, root=root)) == wanted


def test_a_skill_of_an_installed_plugin_is_read_in_its_last_version(root, tmp_path):
    for version in ("1.9.0", "1.10.0"):
        write(tmp_path / "user/plugins/cache/shop/press" / version, {"skills/print/SKILL.md": f"# {version}\n"})
    [found] = pr.reachable("claude -p /press:print", root=root)
    assert found.endswith("press/1.10.0/skills/print/SKILL.md")


def test_a_text_that_only_names_a_test_runner_starts_no_test(root):
    write(root, {"tools/run.py": 'X = "pytest finds the rows"\nY = ("pytest", "rows")\nZ = ["pytest", "tests/test_b.py"]\n', "tests/test_a.py": "", "tests/test_b.py": ""})
    assert set(pr.reachable("python tools/run.py", root=root)) == {"tools/run.py", "tests/test_b.py"}


# --- the walk stays in the project ---

def listed(monkeypatch):
    """The folders that the script lists while a test runs."""
    seen, walk, find = [], pr.os.walk, pr.glob.glob
    monkeypatch.setattr(pr.os, "walk", lambda folder, *args, **more: seen.append(folder) or walk(folder, *args, **more))
    monkeypatch.setattr(pr.glob, "glob", lambda text, *args, **more: seen.append(text) or find(text, *args, **more))
    return seen


@pytest.mark.parametrize("text", ["pytest ..", "pytest ../other", "pytest ../*/test_*.py", "pytest '../**/test_*.py'", "pytest 'tests/../../other/test_*.py'", "python -m unittest '../other/*.py'", "pytest /"])
def test_a_folder_or_a_glob_outside_the_project_is_not_walked(root, monkeypatch, text):
    write(root, {".git/HEAD": "", "tests/test_a.py": ""})
    write(root.parent / "other", {"test_far.py": "", "conftest.py": ""})
    seen = listed(monkeypatch)
    assert pr.reachable(text, root=root) == [] == seen


def test_a_file_outside_the_project_that_a_command_names_counts(root):
    write(root.parent / "other", {"test_far.py": "", "conftest.py": "", "run.py": "import beside\n", "beside.py": ""})
    far = root.parent.as_posix()
    assert pr.reachable("pytest ../other/test_far.py", root=root) == [f"{far}/other/test_far.py"]
    assert pr.reachable("python ../other/run.py", root=root) == [f"{far}/other/run.py", f"{far}/other/beside.py"]


def test_a_script_name_is_not_searched_in_a_repository_outside_the_project(root, monkeypatch):
    write(root, {".git/HEAD": ""})
    write(root.parent / "other", {".git/HEAD": "", "run.py": "import faraway\n", "deep/down/faraway.py": ""})
    seen = listed(monkeypatch)
    assert pr.reachable("python ../other/run.py", root=root) == [f"{root.parent.as_posix()}/other/run.py"] and seen == []


def test_a_project_below_the_top_of_its_repository_reaches_the_whole_repository(root):
    write(root, {".git/HEAD": "", "tests/test_a.py": "", "tests/test_b.py": "", "app/main.py": ""})
    for text in ("pytest ../tests", "pytest ../tests/test_*.py", "pytest .."):
        assert [Path(name).name for name in pr.reachable(text, root=root / "app")] == ["test_a.py", "test_b.py"], text
    assert pr.reachable("pytest ../..", root=root / "app") == []


# --- code on the command line, and the packages of a module ---

RATE = {"rate.py": "import more\n", "more.py": "", "tools/page.py": "", "tools/pkg/__init__.py": "", "tools/pkg/rows.py": "", "tools/other.py": "import more\n"}


@pytest.mark.parametrize(("text", "wanted"), [
    ("python -c 'import rate; rate.main()'", {"rate.py", "more.py"}), ("python3 -B -W ignore -c 'import rate'", {"rate.py", "more.py"}), ("python -Bc 'import rate'", {"rate.py", "more.py"}),
    ("python -c'import rate'", {"rate.py", "more.py"}), ("uv run python -c 'import rate'", {"rate.py", "more.py"}), ("bash -c \"python -c 'import rate'\"", {"rate.py", "more.py"}),
    ("python - <<'E'\nimport rate\nrate.main()\nE", {"rate.py", "more.py"}), ("python <<E\nimport rate\nE", {"rate.py", "more.py"}), ("python <<-E\n\timport rate\n\tE", {"rate.py", "more.py"}),
    ("python - <<< 'import rate'", {"rate.py", "more.py"}), ("cd tools && python -c 'from pkg import rows'", {"tools/pkg/__init__.py", "tools/pkg/rows.py"}),
    ("python -c \"import subprocess; subprocess.run(['python', 'tools/page.py'])\"", {"tools/page.py"}),
    ("python -c 'print(1)' rate.py", set()), ("python -c 'import json, absent'", set()), ("python -c 'import rate; (' ", set()), ("grep -c 'import rate' docs/page.md", set()), ("echo 'import rate'", set()),
    ("cat <<'E'\nimport rate\nE", set()), ("python tools/other.py <<'E'\nimport rate\nE", {"tools/other.py", "more.py"}), ("node -c 'import rate'", set())])
def test_python_code_on_the_command_line_brings_what_it_imports(root, text, wanted):
    write(root, RATE)
    assert set(pr.reachable(text, root=root)) == wanted


@pytest.mark.parametrize(("text", "wanted"), [
    ("python -m pkg.deep.a", {"pkg/__init__.py", "pkg/deep/__init__.py", "pkg/deep/a.py", "seen.py"}), ("python -m pkg", {"pkg/__init__.py", "pkg/__main__.py", "seen.py"}),
    ("python -m bare.a", {"bare/a.py"}), ("python pkg/deep/a.py", {"pkg/deep/a.py"}), ("python -m pkg.absent", set())])
def test_a_module_brings_the_packages_above_it(root, text, wanted):
    write(root, {"pkg/__init__.py": "import seen\n", "pkg/__main__.py": "", "pkg/deep/__init__.py": "", "pkg/deep/a.py": "", "bare/a.py": "", "seen.py": ""})
    assert set(pr.reachable(text, root=root)) == wanted


def test_a_command_in_a_fence_with_tildes_counts_too(root):
    write(root, {".claude/agents/one.md": "Run:\n\n~~~bash\npython tools/a.py\n~~~\n\n```bash\npython tools/b.py\n```\n", "tools/a.py": "", "tools/b.py": ""})
    assert set(pr.Reach(root).behind(".claude/agents/one.md")) == {"tools/a.py", "tools/b.py"}
