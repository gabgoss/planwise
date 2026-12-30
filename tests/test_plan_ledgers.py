"""Tests for scripts/plan_ledgers.py: which lines pin a file by a line number, a size or a hash.

The other cases that need a task stand in test_impact_search.py.
"""

import os
import sys
import time
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import impact_search as im
import plan_ledgers as pl
import test_impact_search as t

repo = t.repo  # the fixture with an empty repository
ROOT = Path(__file__).resolve().parent / "orchard"
SHA = "47979a1cef42168e2f600c759eb3f650bc33f515baa7a9674a632db16b2533e1"


def values(line, path="handlers/run.md", holder="tests/test_floor.py", names=()):
    return [value for value, _text in pl.values(line, path, holder=holder, names=names, root=ROOT)]


@pytest.mark.parametrize(("line", "value"), [
    ('    "run.md": 41210,', "41210"), ("PINS = {'handlers/run.md': 41_210}", "41_210"), ('{"run.md":41210}', "41210"), ('"run.md": [41210, 3]', "41210"),
    ("| `handlers/run.md` | 540 | same |", "540"), ("| run.md | EDIT | 84435 |", "84435"), ("run.md,edit,41210", "41210"), ("run.md\t41210", "41210"),
    ("`run.md` is 100,564 bytes, not more", "100,564"), ("See run.md (259 lines) for more.", "259"), ("run.md 24,681 WARN", "24,681"), ("a 540-line run.md", "540"),
    ("run.md holds 25,301 measured tokens.", "25,301"), ("41210 run.md", "41210"), ("  540  41210 handlers/run.md", "41210"), ("RUN_PIN = 41210  # run.md", "41210"),
    ("41210 bytes in run.md", "41210"), ('{"bytes": 41210, "path": "run.md"}', "41210"), ('{"path": "run.md", "max_bytes": 41210}', "41210"),
    ('assert size("run.md") == 41210', "41210"), ('assert len(read("run.md").splitlines()) <= 540', "540"), ("run.md: 41210 and rising", "41210"),
    ('"run.md": 2026,', "2026"), ("run.md holds 20261228 bytes", "20261228")])
def test_a_size_beside_the_name_is_a_pin(line, value):
    assert value in values(line)


@pytest.mark.parametrize(("line", "found"), [
    ("run.md:12", ["12"]), ("`handlers/run.md:141-169`", ["141-169"]), ("run.md:12:5: E501", ["12"]), ("docs#x run.md#L12", ["12"]), ("('run.md', 12)", ["12"]), ("run.md:12 holds it", ["12"]),
    ("run.md, line 7", ["7"]), ("run.md Step 1.1a (lines 141-169)", ["141-169"]), ("line 12 of `handlers/run.md`", ["12"]), ("run.md L439", ["439"]),
    ("`run.md:198`, `:561`", ["198", "561"]), ('{"file": "run.md", "line": 9}', ["9"]), ("https://example.com/o/r/blob/main/handlers/run.md#L12", ["12"])])
def test_a_line_number_beside_the_name_is_a_pin(line, found):
    assert values(line) == found


@pytest.mark.parametrize("line", [
    f"{SHA}  handlers/run.md", f'"run.md": "sha256:{SHA}"', f"| `run.md` | `{SHA}` |", f"{SHA.upper()} *run.md", f'{{"sha": "{SHA}", "path": "handlers/run.md"}}'])
def test_a_hash_beside_the_name_is_a_pin(line):
    assert [value.lower() for value in values(line)] == [SHA]


def test_a_hash_has_7_to_64_signs_with_a_digit_and_a_letter():
    assert values("run.md at 1a2b3c4") == ["1a2b3c4"]
    for text in ("1a2b3c", "a" + SHA, "abcdefa", "1234567-89ab", "1a2b3c4-e29b-41d4", "g1a2b3c4", "defaced"):
        assert values(f"run.md at {text}") == [], text


@pytest.mark.parametrize("line", [
    "run.md (2026-12-28)", "2026-12-28 run.md", "run.md: 20261228", "run.md (2026)", "run.md 2026-12-28 18:33", "| run.md | 2026-12-28 | done |", "20261228-163329 run.md",
    "run.md 1.0.5", '"run.md": "1.0.15"', "run.md v3", "run.md@1.0.2", "run.md: 3.2", "run.md version 12", "run.md:2026-12-28", "run.md:3.2",
    "run.md Step 4.5", "run.md section 12", "Step 12 run.md", "run.md §12", "run.md #412", "run.md | ABC-422 |", "run.md: 3 tests", "run.md (14 calls)", "run.md 12 times", "run.md | ~510 | ~7K |",
    "| 1 | run.md | EDIT |", "12) run.md", "1. run.md", "run.md, within its first 6 lines", "run.md takes 25K", "run.md is 80% done", 'run("run.md", timeout=600)', "run.md", "run.md twelve"])
def test_a_number_that_measures_nothing_is_no_pin(line):
    assert values(line) == []


@pytest.mark.parametrize("line", [
    '"auto-run.md": 41210', '"run.md.bak": 41210', '"rerun.md": 41210', '"run.mdx": 41210', '"run-md": 41210', '"docs/run.md": 41210', "old/handlers/run.md:12", "ROOT / 'docs' / 'run.md', 41210",
    "docs\\run.md:12", '"plan.md": 41210, "run.md": x', "run.md and plan.md: 41210", '[("run.md", x), (41210, "plan.md")]', f'{{"path": "run.md"}}, {{"sha": "{SHA}", "path": "plan.md"}}'])
def test_a_number_of_another_file_is_no_pin(line):
    assert values(line) == []


@pytest.mark.parametrize("line", [
    "handlers\\\\run.md:12", "./run.md:12", "../handlers/run.md:12", "{plugin_root}/handlers/run.md:12", "$ROOT/run.md:12", "<root>/handlers/run.md:12", "orchard/handlers/run.md:12", "ROOT / 'handlers' / 'run.md', 12",
    f"{(ROOT / 'handlers' / 'run.md').as_posix()}:12", f"{ROOT}\\handlers\\run.md:12", "[run.md](handlers/run.md): 12"])
def test_each_spelling_of_the_path_is_the_file(line):
    assert values(line) == ["12"]


def test_two_files_with_one_name_are_told_apart():
    names = {"handlers/run.md", "docs/run.md", "a/handlers/run.md"}
    assert values("run.md:12", holder="docs/index.md", names=names) == []  # the file beside the holder
    assert values("run.md:12", holder="docs/index.md") == ["12"]
    assert values("run.md:12", holder="tests/test_floor.py", names=names) == ["12"]  # nobody can tell, so it counts
    assert values("handlers/run.md:12", holder="tests/test_floor.py", names=names) == ["12"]
    assert values("handlers/run.md:12", path="a/handlers/run.md", names=names) == []
    assert values("handlers/run.md:12", path="a/handlers/run.md", holder="a/index.md", names=names) == ["12"]
    assert values("run.md:12", path="run.md", holder="a.md") == ["12"] and values("handlers/run.md:12", path="run.md", holder="a.md") == []


def test_a_path_with_a_space_or_without_an_ending_is_found():
    assert values('"my docs/my page.md": 41210', path="my docs/my page.md") == ["41210"]
    assert values("docs/my page.md:12", path="my docs/my page.md") == []
    assert values("Makefile:12", path="Makefile") == ["12"] and values("GNUMakefile:12", path="Makefile") == []
    assert values(".gitignore | 120 |", path=".gitignore") == ["120"]


def test_each_entry_of_one_line_keeps_its_own_number():
    line = f'[{{"sha": "{SHA}", "path": "plan.md"}}, {{"path": "run.md", "bytes": 41210}}, {{"path": "list.md", "bytes": 7}}]'
    assert values(line) == ["41210"]
    assert values('{"plan.md": 1, "run.md": 41210, "list.md": 7}') == ["41210"]


def test_the_end_of_a_line_inside_a_text_ends_the_pin():
    assert values(r"TEXT = 'plan.md:3\nrun.md:12\nlines: 40\n'") == ["12"]
    assert values(r'{"text":"Open run.md first.\n","input_tokens":2110}') == [] == values(r"'540\nrun.md'")


def test_a_long_line_shows_the_part_with_the_pin_and_costs_little_time():
    line = '{"x/plan.md": 12, ' * 40000 + '"run.md": 41210, ' + '"list.md": 7, ' * 40000
    begin = time.perf_counter()
    (value, text), = pl.values(line, "handlers/run.md", holder="a.json", root=ROOT)
    assert value == "41210" and '"run.md": 41210' in text and len(text) < 200
    assert values("run.md " + "1a" * 200000) == values("run.md" + " |" * 200000) == values("/" * 200000 + "run.md " + "9," * 200000) == []
    values('"run.md": 1, ' * 5000)
    assert time.perf_counter() - begin < 10


# --- the files of a repository ---

def test_ledgers_reads_each_kind_of_file_once_and_knows_no_task(repo, monkeypatch):
    t.write(repo, {"handlers/run.md": "run.md:1\n", ".gitignore": "build/\n", "build/out.md": "run.md:12\n", "docs/my page.md": "\r\nrun.md:12\r\n", "docs/old.txt": "gr\u00f6\u00dfe run.md:13\n".encode("latin-1"),
                 "docs/wide.txt": "run.md:14\n".encode("utf-16"), "docs/pixels.bin": b"\0\1run.md:15\n", "docs/run.md": "x\n", "docs/near.md": "docs/run.md:16\n", "handlers/plan.md": "\n"})
    read, real = [], im._Index.read
    monkeypatch.setattr(im._Index, "read", lambda self, name: read.append(name) or real(self, name))
    found = im.ledgers("handlers/run.md", "handlers\\plan.md", root=repo)
    assert found == [] and "docs/wide.txt" in read and len(read) == len(set(read))  # docs/run.md stands beside each of them
    os.remove(repo / "docs" / "run.md")
    assert [(row["file"], row["line"], row["value"]) for row in im.ledgers(str(repo / "handlers" / "run.md"), root=repo)] == [("docs/my page.md", 2, "12"), ("docs/old.txt", 1, "13"), ("docs/wide.txt", 1, "14")]
    assert im.ledgers("handlers/run.md", root=repo)[2] == {"path": "handlers/run.md", "file": "docs/wide.txt", "line": 1, "value": "14", "text": "run.md:14"}
    assert im.ledgers(root=repo) == [] == im.ledgers("no/such.md", root=repo)


def test_ledgers_outside_a_repository_walks_the_folder(tmp_path):
    folder = tmp_path / "plain"
    t.write(folder, {"handlers/run.md": "x\n", "docs/list.md": "run.md:12\n"})
    if im.pf.repository_of(folder):
        pytest.skip("the temp folder of this machine lies in a git repository")
    assert [row["file"] for row in im.ledgers("handlers/run.md", root=folder)] == ["docs/list.md"]


def test_a_repository_inside_another_one_is_searched_for_the_pins_of_its_own_files(repo):
    inner = repo / "vendor" / "tool"
    t.write(repo, {".gitignore": "vendor/\n", "guide.md": "x\n", "docs/list.md": "vendor/tool/run.md:12 and guide.md:3\n"})
    t.write(inner, {"run.md": "x\n", "floor.json": '{"run.md": 41210, "guide.md": 7}\n'})
    t.git(inner, "init", "-q")
    assert [(row["path"], row["file"]) for row in im.ledgers("vendor/tool/run.md", "guide.md", root=repo)] == [
        ("guide.md", "docs/list.md"), ("vendor/tool/run.md", "docs/list.md"), ("vendor/tool/run.md", "vendor/tool/floor.json")]


# --- the findings of a session ---

def warned(repo, *checks, **more):
    """The findings when one task edits handlers/run.md and has these checks."""
    return t.pinned(repo, {**t.GROWS, "criteria": [{"text": "It holds.", "checks": list(checks)}], **more})


def test_the_old_value_stands_in_front_of_a_long_line(repo):
    row = f"| {'The first words of a wide row. ' * 5}| handlers/run.md | 41210 | {'And the last ones. ' * 6}|"
    t.write(repo, {"handlers/run.md": "x\n", "docs/sizes.md": f"{row}\n"})
    found, = warned(repo)
    assert len(row) > 280 and "1: old value `41210` in ... " in found["message"] and "| 41210 |" in found["message"]


@pytest.mark.parametrize("command", [
    "git status --porcelain --untracked-files=all -- tests/test_floor.py", "git diff --exit-code 0a1b2c3 -- tests", "grep -c plan.md tests/test_floor.py", "cd tests && git status --porcelain -- .",
    "test -f tests/test_floor.py", "diff work/before.py tests/test_floor.py", "cat tests/test_floor.py | grep -c plan.md", "rg -c plan.md tests", "grep -vc run.md tests/test_floor.py"])
def test_a_check_that_cannot_fail_on_the_old_value_settles_no_pin(repo, command):
    t.write(repo, {"handlers/run.md": "x\n", "tests/test_floor.py": t.FLOOR})
    assert t.files_of(warned(repo, {"command": command, "reads": ["tests/test_floor.py"]})) == ["tests/test_floor.py"]


@pytest.mark.parametrize("command", [
    "python -m pytest -q tests/test_floor.py", "cd tests && python -m pytest -q", "bash tests/test_floor.py", "grep -c '\"run.md\": 41210' tests/test_floor.py",
    "! grep -rq 41210 tests", "git grep -c 'run.md' -- tests", "cat tests/test_floor.py | grep -c run.md", "grep -c \"$OLD\" tests/test_floor.py", "git diff --exit-code base -- tests && python tests/test_floor.py"])
def test_a_check_that_runs_the_file_or_can_hit_its_line_settles_the_pin(repo, command):
    t.write(repo, {"handlers/run.md": "x\n", "tests/test_floor.py": t.FLOOR})
    assert warned(repo, {"command": command, "expect": ["exit 0"]}) == []


@pytest.mark.parametrize("command", ["python -m pytest -q {fact:files}", "grep -c run.md {fact:files}"])
def test_a_check_whose_list_fact_names_the_ledger_settles_the_pin(repo, command):
    t.write(repo, {"handlers/run.md": "x\n", "tests/test_floor.py": t.FLOOR, "tests/test_rows.py": "x\n"})

    def found(*files):
        spec = t.plan([{**t.GROWS, "criteria": [{"text": "It holds.", "checks": [{"command": command, "expect": ["exit 0"]}]}]}])
        spec["facts"] = [{"id": "files", "kind": "set", "value": list(files), "from": "assumption"}]
        return [row["file"] for row in im.search_changes(spec, spec["sprints"][0]["sessions"][0], root=repo) if row["check"] == "ledger-pin"]
    assert found("tests/test_rows.py") == ["tests/test_floor.py"] and found("tests/test_rows.py", "tests/test_floor.py") == []


def test_a_search_settles_only_the_lines_that_it_can_hit(repo):
    t.write(repo, {"handlers/run.md": "x\n", "docs/list.md": "size: run.md, 41210 bytes\nplace: run.md:12\n"})
    found, = warned(repo, {"command": "grep -c 41210 docs/list.md", "expect": ["= 1"]})
    assert found["line"] == 2 and "41210" not in found["message"]


RECORDS = {"handlers/run.md": "x\n", "tests/test_floor.py": t.FLOOR, "docs/list.md": "run.md:12\n", "planwise/Plans/Old/Plan.md": "run.md:3\nrun.md:4\n", "planwise/Plans/Older/Log.md": "run.md:5\n",
           "planwise/Plans/Ledger/Own.md": "run.md:6\n", "planwise/Backlog/Archive/One.md": "run.md:7\n"}


def test_the_pins_in_records_form_one_finding_for_each_edited_file(repo):
    t.write(repo, {**RECORDS, "handlers/plan.md": "x\n", "planwise/config.yaml": "project:\n  plans_dir: Plans\n  backlog_dir: Backlog\n", "planwise/Plans/Old/Next.md": "plan.md:8\n"})
    found = warned(repo)
    assert t.files_of(found) == ["docs/list.md", "planwise/Backlog/Archive/One.md", "tests/test_floor.py"], found
    told = found[1]["message"]
    assert told.startswith("4 lines in 3 files of plans or backlog items pin handlers/run.md") and "Own.md" not in told and "Older" not in told
    assert "planwise/Backlog/Archive/One.md:1: old value `7` in run.md:7; planwise/Plans/Old/Plan.md:1: old value `3`" in told and "planwise/Plans/Old/Plan.md:2: " in told
    assert '{"path": "planwise/Plans", "why": "' in told and '{"path": "planwise/Backlog", "why": "' in told and found[1]["line"] == 1

    def dismissed(*paths):
        return warned(repo, changes=[{**t.GROWS["changes"][0], "dismiss": [{"path": path, "why": "It tells of the past"} for path in paths]}])
    assert t.files_of(dismissed("planwise")) == ["docs/list.md", "tests/test_floor.py"] == t.files_of(dismissed("planwise/Plans", "planwise/Backlog"))
    assert dismissed("planwise/Backlog", "planwise/Plans/Old")[1]["message"].startswith("1 line in 1 file of plans")
    both = t.pinned(repo, {"outputs": [t.edit("handlers/run.md"), t.edit("handlers/plan.md")]})
    assert len([row for row in both if "backlog items pin" in row["message"]]) == 2


def test_without_a_config_the_folder_that_holds_the_plan_holds_the_records(repo):
    t.write(repo, {**RECORDS, "work/Plans/Plan-Build/Ledger/spec.json": "{}\n", "work/Plans/Old.md": "run.md:9\n"})
    found = warned(repo)
    assert t.files_of(found) == ["docs/list.md", "planwise/Backlog/Archive/One.md", "planwise/Plans/Ledger/Own.md", "tests/test_floor.py"], found
    assert found[2]["message"].startswith("5 lines in 4 files of plans or backlog items")


@pytest.mark.parametrize("command", [
    "cat tests/test_floor.py", "head -5 tests/test_floor.py", "wc -l tests/test_floor.py", "wc -c < tests/test_floor.py", "sha256sum tests/test_floor.py", "stat tests/test_floor.py", "ls -l tests/test_floor.py",
    "ruff check tests/test_floor.py", "python -m ruff check tests/test_floor.py", "ruff check", "black --check tests", "mypy tests/test_floor.py", "python -m py_compile tests/test_floor.py", "bash -n tests/test_floor.py", "npm run lint -- tests/test_floor.py",
    "cat tests/test_floor.py | wc -l", "python -m unittest tests.test_rows", "python -m pytest tests/test_rows.py | grep passed", "awk 1 tests/test_floor.py | grep -c plan.md"])
def test_a_check_that_only_prints_counts_or_lints_the_file_settles_no_pin(repo, command):
    t.write(repo, {"handlers/run.md": "x\n", "tests/test_floor.py": t.FLOOR, "tests/test_rows.py": "x\n"})
    assert t.files_of(warned(repo, {"command": command, "expect": ["exit 0"], "reads": ["tests/test_rows.py"]})) == ["tests/test_floor.py"]


@pytest.mark.parametrize("command", [
    "python -m pytest tests/test_floor.py | grep passed", "python -m unittest tests.test_floor", "python -m unittest tests.test_floor.TestFloor.test_run", "npm test -- tests/test_floor.py", "python -m tests.test_floor",
    "python -m pytest tests/test_floor.py | tail -1", "cat tests/test_floor.py | python tools/judge.py", "python tools/judge.py < tests/test_floor.py", "python -m unittest discover -s tests -t . 2>&1 | grep OK"])
def test_a_check_that_runs_the_file_in_each_form_settles_the_pin(repo, command):
    t.write(repo, {"handlers/run.md": "x\n", "tests/test_floor.py": t.FLOOR})
    assert warned(repo, {"command": command, "expect": ["exit 0"]}) == []
