"""The bad input of a check: what `prove` refuses, what `stand_in` writes, what `read_files` lists, and when a stored run still holds."""

import os
import shutil
import time

import pytest
import run_jobs
import run_programs
import run_proofs
import run_trees
from check_runs import read_runs
from run_copies import CopyError, _put, open_copies, restore_copies
from run_proofs import prove, read_files, stand_in
from run_samples import (
    check,
    git,
    guard,  # noqa: F401  -- the fixture runs for every test here
    link_folder,
    only,
    plan,
    planned_session,
    repository,
    runs,
    task,
    write,
)

DUMP = "import json\nprint(json.dumps({'rows': 3}, separators=(',', ':')))\nprint(f'total: {3} rows')\n"
JUDGE = "import sys\ntext = open(sys.argv[1]).read()\nprint('HEAVY' if 'nine' in text else 'LIGHT')\n"
FILES = {"docs/a.md": "# A\n\n## Rows\n\none\n", "docs/b.md": "two\nthree\n", "docs/crlf.md": "one\r\ntwo\r\n", "docs/\u00e9 x.md": "four\n", "src/a.py": "x = 1\n", "tools/dump.py": DUMP,
         "tools/judge.py": JUDGE, "tests/test_a.py": "def test_a():\n    assert True\n", "keys.txt": "first\n", ".gitignore": "*.log\n"}


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    """A repository that no case changes."""
    return repository(tmp_path_factory.mktemp("proofs") / "project", FILES)


@pytest.fixture
def repo(tmp_path):
    return repository(tmp_path / "project", FILES)


@pytest.fixture
def bodies(tmp_path):
    (tmp_path / "bodies").mkdir()
    return tmp_path / "bodies"


@pytest.fixture
def ran(monkeypatch):
    """The commands that start in a copy. They run."""
    seen, real = [], run_programs.run_one

    def run_one(command, *args, **more):
        seen.append(command)
        return real(command, *args, **more)
    for module in (run_jobs, run_trees, run_proofs):
        monkeypatch.setattr(module, "run_one", run_one)
    return seen


def proved(repo, command, *expect, fails_on, own=None, **more):
    """([(the id, the message)], the notes) of one check of a task, with the copies back in their first state behind it."""
    row, notes = check(command, *expect, fails_on=fails_on, **more), []
    spec = plan(task(criteria=[row], **(own or {})))
    with open_copies([repo], root=repo) as copies:
        found = prove(row["checks"][0], spec=spec, copies=copies, notes=notes)
    return [(one["check"], one["message"], one["command"]) for one in found], notes


# ---- the bad input

@pytest.mark.parametrize(("command", "expect", "fails_on", "fails_with"), [
    ("grep -c 'FAIL' docs/a.md", "= 0", "Verdict: FAILED", "1"),  # a sample text
    ("grep -rn 'FAIL' docs", "empty", "Verdict: FAILED", "Verdict: FAILED"),
    ("grep -c '^## Rows' docs/a.md", "= 1", "a copy without `## Rows`", "0"),  # a changed copy
    ("grep -c '^## Rows' docs/a.md", "= 1", "a copy with `## Cells` in place of `## Rows`", "= 0"),
    ("grep -c 'bad' docs/a.md", "= 0", "a copy with the line `bad row`", "1"),
    ("ls docs/a.md", "exit 0", "a copy without the file `docs/a.md`", "No such file"),
    ("grep -c . docs/b.md", ">= 1", "an empty file", "0"),
    ("grep -c 'bad' docs/a.md", "= 0", "`echo bad >> docs/a.md`", "1"),  # a command that makes one
    ("grep -c 'bad' docs/a.md", "= 0", "echo bad >> docs/a.md", "1"),
    ("python -m pytest -q tests/test_a.py", "exit 0", "def test_a():\n    assert False", "1 failed"),
    ("Grep pattern='FAIL' path='docs' output_mode='content'", "empty", "Verdict: FAILED", "FAILED"),
    ("Glob pattern='*.tmp' path='docs'", "empty", "docs/left.tmp", "left.tmp"),
    ("cat docs/b.md | grep -c 'FAIL'", "= 0", "FAIL", "an exit code of 0 and `1`"),
    ("grep -c 'FAIL' 'docs/\u00e9 x.md'", "= 0", "FAIL", "1"),
    ("! grep -q 'FAIL' docs/crlf.md", "exit 0", "FAIL", "exit 1")])
def test_a_check_that_fails_on_its_bad_input_passes(shared, command, expect, fails_on, fails_with):
    assert proved(shared, command, expect, fails_on=fails_on, fails_with=fails_with) == ([], [])


@pytest.mark.parametrize(("command", "expect", "fails_on"), [
    ("grep -c '^FAIL$' docs/a.md", "= 0", "Verdict: FAILED"), ("grep -rn '^FAIL$' docs", "empty", "Verdict: FAILED"),
    ("Grep pattern='^FAIL$' path='docs' output_mode='content'", "empty", "Verdict: FAILED"), ("grep -c 'Rows' docs/a.md", ">= 0", "# Cells"),
    ("grep -c 'good' docs/a.md", "= 0", "`echo bad >> docs/a.md`"), ("grep -c 'one' docs/a.md", "= 1", "a copy without `## Rows`")])
def test_a_check_that_passes_on_its_bad_input_is_refused(shared, command, expect, fails_on):
    only(proved(shared, command, expect, fails_on=fails_on, fails_with="a hit")[0], "bad-input", "it also passes on its own bad input", fails_on.split("\n")[0].strip("`")[:10])


def test_a_bad_run_with_other_words_than_fails_with_is_refused(shared):
    found, _notes = proved(shared, "grep -rn 'FAIL' docs", "empty", fails_on="Verdict: FAILED", fails_with="2 rows are wrong")
    only(found, "bad-input", "and not `2 rows are wrong`", "Verdict: FAILED")


def test_an_invariant_that_fails_on_the_unchanged_tree_is_refused(shared):
    only(proved(shared, "grep -c 'Rows' docs/a.md", "= 0", fails_on="Rows", fails_with="1")[0], "bad-input", "it fails on the unchanged tree")


def test_a_work_check_fails_today_and_holds_on_the_planned_tree(shared):
    own = {"outputs": [{"path": "docs/a.md", "action": "edit"}], "changes": [{"kind": "rename", "old": "## Rows", "new": "## Cells", "home": ["docs/a.md"]}]}
    assert proved(shared, "grep -c '^## Cells' docs/a.md", "= 1", fails_on="today", own=own)[0] == []
    only(proved(shared, "grep -c '^## Sums' docs/a.md", "= 1", fails_on="today", own=own)[0], "bad-input", "it fails on the planned tree")
    only(proved(shared, "grep -c 'one' docs/a.md", "= 1", fails_on="today", own=own)[0], "bad-input", "it also passes on its own bad input")


@pytest.mark.parametrize(("command", "fails_on", "why"), [
    ("grep -c bad docs/a.md", "a copy with a double row", "nobody can make this copy"), ("grep -c bad docs/a.md", "a copy with `x` in place of `absent words`", "holds `absent words`"),
    ("grep -c bad docs/a.md", "`curl -o docs/a.md https://example.invalid`", "does not run here"), ("grep -c bad docs/a.md", "`cp docs/absent.md docs/a.md`", "does not make the input"),
    ("python tools/dump.py | grep -c bad", "bad", "nobody can see which file")])
def test_an_input_that_nobody_can_make_gives_a_note(shared, command, fails_on, why):
    found, notes = proved(shared, command, "= 0", fails_on=fails_on, fails_with="1")
    assert found == []
    assert any(why in note and "nobody saw this check fail" in note for note in notes), notes


def test_a_pipe_that_hides_the_exit_code_is_refused(shared):
    command = "grep '^## Rows' docs/a.md | cat"
    only(proved(shared, command, "exit 0", fails_on="a copy without `## Rows`", fails_with="exit 1")[0], "bad-input", "the pipe hides the exit code")
    assert proved(shared, f"set -o pipefail; {command}", "exit 0", fails_on="a copy without `## Rows`", fails_with="exit 1")[0] == []
    assert proved(shared, "grep FAIL docs/a.md | wc -l", "= 0", fails_on="FAIL", fails_with="1") == ([], [])  # its good run ends with exit 1 under pipefail


def test_a_sample_goes_into_the_searched_file_and_not_into_the_list_of_patterns(shared):
    only(proved(shared, "grep -xF -f keys.txt docs/b.md", "empty", fails_on="nine", fails_with="nine")[0], "bad-input", "it also passes on its own bad input")
    assert proved(shared, "grep -xF -f keys.txt docs/b.md", "empty", fails_on="first", fails_with="first") == ([], [])


def test_a_check_of_the_plan_stands_in_no_task(shared):
    with open_copies([shared], root=shared) as copies:
        right, wrong = ({"command": f"grep -rn '{text}' docs", "expect": ["empty"], "fails_on": "Verdict: FAILED"} for text in ("FAIL", "^FAIL$"))
        assert prove(right, spec=plan(task()), copies=copies) == []
        restore_copies(copies)
        found = prove(wrong, spec=plan(task()), copies=copies)
        assert [set(row) >= {"check", "message", "command", "field"} for row in found] == [True]
        assert prove({"command": "curl https://example.invalid", "expect": ["empty"], "fails_on": "x"}, spec=plan(task()), copies=copies) == []


# ---- the file in place of an output

REPORT = {"path": "docs/report.md", "action": "create", "holds": [{"name": "## Files"}, {"name": "File", "kind": "column"}, {"name": "Lines", "kind": "column"}, {"name": "limit", "kind": "key"}]}


def test_a_stand_in_holds_each_part_and_each_sample(shared):
    spec = plan(task(outputs=[REPORT], criteria=[check("grep -c '^Sum' docs/report.md", "= 1", passes_on="Sum: 4")]))
    with open_copies([shared], root=shared) as copies:
        texts = []
        for _again in range(2):
            path = stand_in(REPORT, spec=spec, copies=copies)
            assert path == copies[shared] / "docs" / "report.md"
            texts.append(path.read_text(encoding="utf-8"))
    assert texts[0] == texts[1]
    lines = texts[0].split("\n")
    assert lines[:8] == ["## Files", "", "", "| File | Lines |", "| --- | --- |", "| alpha | 7 |", "| beta | 12 |", "| gamma | 404 |"]
    assert {"limit: alpha", "Sum: 4"} <= set(lines)
    assert not (shared / "docs" / "report.md").exists()


def test_a_search_for_a_code_that_hits_a_line_count_is_refused(shared):
    own = {"outputs": [REPORT]}
    found, _notes = proved(shared, "grep -c 404 docs/report.md", "= 0", fails_on="HTTP 404", fails_with="1", own=own)
    only(found, "bad-input", "ordinary number of a correct output", "docs/report.md")
    assert proved(shared, "grep -c 'HTTP 404' docs/report.md", "= 0", fails_on="HTTP 404", fails_with="1", own=own)[0] == []


@pytest.mark.parametrize("path", ["../outside.md", "docs/../../outside.md", ".git/config", "docs/*.md"])
def test_a_stand_in_whose_path_leads_out_writes_nothing(shared, path):
    output = {"path": path, "action": "create"}
    with open_copies([shared], root=shared) as copies:
        before = sorted(str(one) for one in copies.scratch.rglob("*") if ".git" not in one.parts)
        config = (copies[shared] / ".git" / "config").read_bytes()
        with pytest.raises(CopyError, match="nothing is written"):
            stand_in(output, spec=plan(task(outputs=[output])), copies=copies)
        assert sorted(str(one) for one in copies.scratch.rglob("*") if ".git" not in one.parts) == before
        assert (copies[shared] / ".git" / "config").read_bytes() == config


def test_a_stand_in_below_a_real_link_writes_nothing(shared, tmp_path):
    behind = tmp_path / "behind"
    write(behind, {"report.md": "mine\n"})
    with open_copies([shared], root=shared) as copies:
        shutil.rmtree(copies[shared] / "docs")
        link_folder(copies[shared] / "docs", behind)
        with pytest.raises(CopyError, match="is a link"):
            stand_in(REPORT, spec=plan(task(outputs=[REPORT])), copies=copies)
        assert {path.name: path.read_bytes() for path in behind.iterdir()} == {"report.md": b"mine\n"}
        restore_copies(copies)
        assert {path.name: path.read_bytes() for path in behind.iterdir()} == {"report.md": b"mine\n"}


@pytest.mark.skipif(os.name == "nt", reason="a symbolic link to a file needs a right on Windows")
def test_a_stand_in_over_a_linked_file_writes_nothing(shared, tmp_path):
    write(tmp_path, {"mine.md": "mine\n"})
    with open_copies([shared], root=shared) as copies:
        os.symlink(tmp_path / "mine.md", copies[shared] / "docs" / "report.md")
        with pytest.raises(CopyError, match="is a link"):
            stand_in(REPORT, spec=plan(task(outputs=[REPORT])), copies=copies)
        assert (tmp_path / "mine.md").read_text(encoding="utf-8") == "mine\n"


def test_a_second_name_of_a_real_file_keeps_its_bytes(shared, tmp_path):
    write(tmp_path, {"mine.md": "mine\n", "gone.md": "mine too\n"})
    with open_copies([shared], root=shared) as copies:
        docs = copies[shared] / "docs"
        for name, real in (("a.md", "mine.md"), ("b.md", "gone.md")):
            (docs / name).unlink()
            os.link(tmp_path / real, docs / name)
        _put(copies, {"docs/a.md": b"new\n", "docs/b.md": None}, "here")
        assert (docs / "a.md").read_bytes() == b"new\n"
        assert not (docs / "b.md").exists()
    assert [(tmp_path / name).read_bytes() for name in ("mine.md", "gone.md")] == [b"mine\n", b"mine too\n"]


# ---- the time of the call

def test_the_rest_of_the_call_stops_each_command(shared, monkeypatch):
    """A command that takes longer than the last time ends with the call in each state. That is no finding, and nothing of it is kept."""
    run = planned_session(shared, check("sleep 6", "exit 0"), check("grep -c one docs/a.md", "= 1"))
    monkeypatch.setattr(run_jobs, "_limit", lambda *_args: 0.2)
    front, job = run.jobs
    front.record, job.chain = {"seconds": 0.1}, (front,)
    with open_copies([shared], root=shared) as copies:
        def at_the_end(call):
            began = time.monotonic()
            run.began, run.copies = began - run_jobs.CALL_SECONDS + 2, copies
            done = call()
            assert time.monotonic() - began < 5
            return done
        assert at_the_end(lambda: run.execute(job)) is False
        assert ([job], None) == (run.late, job.record)
        block = run_trees._Block(run, run_trees._Tree(*run.tasks[0], copies, []))
        assert at_the_end(lambda: block.row(job, job.chain)) is None
        assert block.left == [job]
        ground = run_proofs._Ground(job, copies, spec=run.spec, config={}, notes=[], run=run)
        assert at_the_end(lambda: ground.result(job.text, run_proofs._Input())) is None
        assert ground.is_over
        for left in (2, -1):  # without any time nothing starts
            run.began, run.copies = time.monotonic() - run_jobs.CALL_SECONDS + left, copies
            with pytest.raises(run_programs.CallOver):
                run_programs.run_one("sleep 6", ".", "bash", copies=copies)
        run.began, run.copies = time.monotonic(), copies
        monkeypatch.setattr(run_programs, "_limit", lambda *_args: 1.0)
        assert run_programs.run_one("sleep 6", ".", "bash", copies=copies)["refusal"].startswith(run_programs.OVER)  # its own limit
        run.long, run.began, run.copies = True, run.began - 1000, copies
        assert run_programs.run_one("echo x", ".", "bash", copies=copies)["refusal"] is None
    assert (run.findings, run.old) == ([], {})


# ---- the files that a command reads

ALL_DOCS = ["docs/a.md", "docs/b.md", "docs/crlf.md", "docs/\u00e9 x.md"]


@pytest.mark.parametrize(("command", "files"), [
    ("grep -rn one docs", ALL_DOCS), ("grep -rn one ./docs/ 2>/dev/null", ALL_DOCS), ("grep -c one docs/a.md docs/b.md", ["docs/a.md", "docs/b.md"]), ("grep -rn one --include='*.py' docs src", ["src/a.py"]),
    ("grep -n one docs/a.md | wc -l", ["docs/a.md"]), ("wc -l < docs/b.md", ["docs/b.md"]), ("wc -l docs/b.md | cut -c1", ["docs/b.md"]), ("grep -c '^one$' docs/[ab].md", ["docs/a.md", "docs/b.md"]),
    ("grep -rn old src/legacy", ["src/legacy"]), ("grep -rn old src/legacy | wc -l", ["src/legacy"]), ("grep -rn one docs --include='*.zzz'", []), ("! grep -q one 'docs/\u00e9 x.md'", ["docs/\u00e9 x.md"]),
    ("Grep pattern='one' path='docs' glob='[ab].md'", ["docs/a.md", "docs/b.md"]), ("Grep pattern='one' path='src/legacy'", ["src/legacy"]), ("Glob pattern='a.*' path='docs'", ["docs/a.md"]),
    # a quoted sign is no redirect
    ("grep -c '<br>' docs/a.md", ["docs/a.md"]), ("grep -rn '<<<<<<<' docs", ALL_DOCS), ('grep -c "a > b" docs/a.md 2>&1 >/dev/null', ["docs/a.md"]), ("grep -c one < 'docs/\u00e9 x.md'", ["docs/\u00e9 x.md"]),
    ("grep -c one docs/a.md>out.txt", None), ("grep -c one <<< one", None), ("grep -c one docs/a.md \"$(ls)\"", None),
    # two backslashes are a sign, and a third one escapes
    (r'grep -c "\\$(cat docs/b.md)" docs/a.md', None), (r'grep -c "\\`cat docs/b.md`" docs/a.md', None), (r'grep -c "\$(cat)" docs/a.md', ["docs/a.md"]), (r'grep -c "\\\$NAME" docs/a.md', ["docs/a.md"]),
    # nobody can list these
    ("python tools/dump.py", None), ("cat docs/a.md", None), ("grep -c one $NAME", None), ("grep -c one $(ls docs)", None), ("cd docs && grep -c one a.md", None), ("git grep one", None),
    ("grep -rn one docs --exclude='a.md'", None), ("grep one docs", None), ("grep 'one docs/a.md", None), ("sort docs/a.md", None), ("Glob pattern='*.zzz' path='docs'", None), ("grep one", None)])
def test_the_files_that_a_command_reads(shared, command, files):
    with open_copies([shared], root=shared) as copies:
        assert read_files(command, copies=copies) == (files if files is None else sorted(files))


def test_a_folder_and_the_git_folder_count_right(shared):
    with open_copies([shared], root=shared) as copies:
        assert read_files("grep -c one a.md", copies=copies, folder="docs") == ["docs/a.md"]
        assert read_files("grep -c one a.md", copies=copies, folder="absent") is None
        everything = read_files("grep -rn one .", copies=copies)
        assert "docs/a.md" in everything
        assert not any(name.startswith(".git/") for name in everything)


@pytest.mark.parametrize(("command", "expect"), [
    ("grep -rn old_name src/legacy", "empty"), ("grep -rn old_name src/legacy 2>/dev/null", "empty"), ("grep -rn old_name src/legacy 2>/dev/null | wc -l", "= 0"),
    ("grep -rqn old_name docs --include='*.zzz'", "exit 1"), ("Grep pattern='old_name' path='src/legacy'", "empty")])
def test_an_empty_result_that_read_nothing_is_refused(shared, command, expect):
    found, _notes = proved(shared, command, expect, fails_on="old_name", fails_with="old_name")
    only(found, "read-nothing", "The list of its files is empty" if "zzz" in command else "It reads: src/legacy", "proves nothing")


def test_an_empty_result_over_an_ignored_file_is_refused(repo):
    write(repo, {"docs/run.log": "old_name\n"})
    only(proved(repo, "grep -c old_name docs/run.log 2>/dev/null | wc -l", "= 0", fails_on="old_name", fails_with="1")[0], "read-nothing", "docs/run.log is ignored by git")


def test_an_empty_result_from_another_repository_is_refused(tmp_path):
    outer = repository(tmp_path / "project", {"docs/a.md": "one\n", ".gitignore": "plug/\n"})
    inner = repository(outer / "plug", {"docs/a.md": "old_name\n", "docs/b.md": "one\n"})

    def found(folder, **more):
        row = check("grep -c old_name docs/b.md" if folder else "grep -c old_name docs/a.md", "= 0", fails_on="old_name", fails_with="1", folder=folder or ".", **more)
        with open_copies([outer, inner], root=outer) as copies:
            return [(one["check"], one["message"]) for one in prove(row["checks"][0], spec=plan(task(criteria=[row])), copies=copies)]
    only(found("", proves=["plug/docs/a.md"]), "read-nothing", "another repository", "It reads: docs/a.md")
    assert found("plug", proves=["plug/docs/b.md"]) == []
    assert found("") == []


def test_a_program_whose_files_nobody_can_list_needs_a_hit(repo):
    write(repo, {"tools/scan.py": "import sys\ntext = open('docs/b.md').read()\nif 'crash' in text:\n    sys.exit(3)\nif 'bad' in text:\n    print('docs/b.md: bad')\n"})
    command, more = "python tools/scan.py", {"reads": ["docs/b.md"]}
    assert proved(repo, command, "empty", "exit 0", fails_on="bad", fails_with="docs/b.md: bad", **more) == ([], [])
    only(proved(repo, command, "empty", "exit 0", fails_on="crash", fails_with="exit 3", **more)[0], "read-nothing", "prints no hit")


def test_a_correct_empty_result_is_no_fault(shared):
    for command, expect in (("grep -rn old_name docs", "empty"), ("grep -rn old_name docs | wc -l", "= 0"), ("grep -rqn old_name docs", "exit 1")):
        assert proved(shared, command, expect, fails_on="old_name", fails_with="exit 0" if expect == "exit 1" else "") == ([], [])


def test_a_search_for_a_sign_of_a_redirect_reads_its_files(shared):
    for sign in ("<<<<<<<", "<br>", ">>>"):
        assert proved(shared, f"grep -rn '{sign}' docs", "empty", fails_on=f"{sign} x", fails_with=sign) == ([], [])
        only(proved(shared, f"grep -rn '{sign}' src/legacy", "empty", fails_on=f"{sign} x", fails_with=sign)[0], "read-nothing", "It reads: src/legacy")


# ---- the state in a session

def test_one_session_refuses_each_faulty_check_and_passes_each_correct_one(repo, bodies):
    lines = [("grep -rn '^FAIL$' docs", "empty", "Verdict: FAILED", "FAILED", "bad-input"), ("grep -rn 'FAIL' docs", "empty", "Verdict: FAILED", "FAILED", None),
             ("grep -rn old src/legacy 2>/dev/null", "empty", "old", "old", "read-nothing"), ("grep -c 404 docs/report.md", "= 0", "HTTP 404", "1", "bad-input"),
             ("grep -c 'HTTP 404' docs/report.md", "= 0", "HTTP 404", "1", None)]
    spec = plan(task(outputs=[REPORT], criteria=[check(command, expect, fails_on=bad, fails_with=told) for command, expect, bad, told, _id in lines]))
    found, _notes = runs(repo, spec, bodies_dir=bodies)
    assert [(name, field) for name, _message, field in found] == [(name, f"task[0].criteria[{k}].checks[0].command") for k, (*_row, name) in enumerate(lines) if name]
    states = [row["states"]["proof"].partition(":")[0] for row in read_runs(bodies, "ABC", "S01-01")["records"]]
    assert states == ["failed", "passed", "failed", "failed", "passed"]


def test_the_sample_of_a_program_is_a_line_that_it_prints(repo):
    def spec(pattern, sample, **more):
        return plan(task(criteria=[check(f"python tools/dump.py | grep -c '{pattern}'", "= 1", fails_on="a copy without the file `tools/none.py`", fails_with="0", passes_on=sample, **more)]))
    for pattern, sample in (('"rows":3', '{"rows":3}'), ('"rows":', '{"rows":9}'), ("total: ", "total: 12 rows")):
        assert [row for row in runs(repo, spec(pattern, sample))[0] if "passes_on" in row[1]] == []
    found = runs(repo, spec('"rows"', '{"rows": 3}'))[0]  # the module writes no space
    only(found, "bad-input", "`passes_on` is", '{"rows": 3}', "nor a statement of this program prints it")


def test_a_search_of_a_change_has_to_find_its_old(repo):
    def spec(search):
        return plan(task(outputs=[{"path": "docs/a.md", "action": "edit"}], changes=[{"kind": "rename", "old": "## Rows", "new": "## Cells", "home": ["docs/a.md"], "search": search}]))
    only(runs(repo, spec("^# Rows"))[0], "bad-input", "does not find its own `old`", "task[0].changes[0].search")
    assert runs(repo, spec("^## Rows"))[0] == []


def test_the_pattern_of_a_fact_hits_one_sample_and_misses_the_other(repo):
    def found(pattern, matches="AB-12", matches_not="AB-x"):
        return runs(repo, plan(task(), facts=[{"id": "form", "kind": "pattern", "value": pattern, "matches": matches, "matches_not": matches_not}]))[0]
    assert found(r"^AB-\d+$") == []
    only(found(r"^AB-\d$"), "bad-input", "misses its `matches`", "facts[form].matches")
    only(found("^AB-"), "bad-input", "hits its `matches_not`", "facts[form].matches_not")


def test_an_alternative_that_hits_nothing_gives_a_note(shared):
    for command in ("grep -rnE 'FAIL|(ERR|x)OR' docs", "grep -rn 'FAIL\\|ERROR' docs", "Grep pattern='FAIL|[|]ERROR' path='docs' output_mode='content'"):
        found, notes = runs(shared, plan(task(criteria=[check(command, "empty", fails_on="FAIL", fails_with="FAIL")])))
        assert found == []
        assert sum("the alternative" in note and "ERR" in note for note in notes) == 1, notes
    notes = runs(shared, plan(task(criteria=[check("grep -rnE 'FAIL|one' src", "empty", fails_on="FAIL one", fails_with="FAIL")])))[1]
    assert notes == []


def test_an_undo_has_to_bring_its_file_back(repo):
    def found(undo, control="", kind="settings", target="keys.txt"):
        effect = {"step": 1, "kind": kind, "target": target, "undo": undo, **({"control": control} if control else {})}
        return runs(repo, plan(task(effects=[effect])))
    for right in ("Copy the file, then `cp keys.bak keys.txt`", "`cp keys.txt keys.bak`, and then `cp keys.bak keys.txt`", "`git checkout -- keys.txt`"):
        assert found(right, "grep -c first keys.txt") == ([], [])
    assert found("`cp keys.bak keys.txt`", "cmp keys.bak keys.txt", "delete") == ([], [])
    only(found("`touch keys.txt`")[0], "bad-input", "does not bring keys.txt back", "task[0].effects[0].undo")
    only(found("`cp keys.bak keys.txt`", "grep -c second keys.txt")[0], "bad-input", "its `control`")
    for undo, target in (("Copy it back by hand", "keys.txt"), ("`curl -o keys.txt https://example.invalid`", "keys.txt"), ("`cp a b`", "../outside.txt")):
        none, notes = found(undo, target=target)
        assert none == []
        assert any(note.startswith("NOT RUN task[0].effects[0].undo") for note in notes)
    assert (repo / "keys.txt").read_text(encoding="utf-8") == "first\n"


def test_a_recompute_that_gives_a_wrong_answer_for_a_control_is_refused(repo):
    def found(light):
        verdict = {"name": "Weight", "recompute": "python tools/judge.py docs/b.md", "controls": [{"item": "a crate of nine kg", "answer": "HEAVY"}, {"item": light, "answer": "LIGHT"}]}
        return runs(repo, plan(task(verdicts=[verdict])))[0]
    assert found("a crate of one kg") == []
    only(found("a box of nine kg"), "bad-input", "the right answer is `LIGHT`", "task[0].verdicts[0].recompute")


# ---- when a stored run still holds

def sound(**more):
    """A plan whose checks pass each state."""
    return plan(task(criteria=[check("grep -rn FAIL docs", "empty", fails_on="FAIL", fails_with="FAIL", **more), check("python -m pytest -q tests/test_a.py", "exit 0", fails_on="def test_a():\n    assert False",
                                                                                                             fails_with="1 failed")]))


def test_a_stored_run_holds_while_its_files_are_the_same(repo, bodies, ran):
    grep = "grep -rn FAIL docs"
    assert runs(repo, sound(), bodies_dir=bodies) == ([], [])
    first, second = read_runs(bodies, "ABC", "S01-01")["records"]
    assert [row[0] for row in first["files"]] == sorted(ALL_DOCS)
    assert "tree" not in first
    assert "files" not in second
    assert second["tree"]
    assert ran.count(grep) >= 2
    ran.clear()
    assert runs(repo, sound(), bodies_dir=bodies) == ([], [])
    assert ran == []
    git(repo, "commit", "--quiet", "--allow-empty", "-m", "more")  # a commit alone
    write(repo, {"docs/run.log": "FAIL\n"})  # git ignores it, so no copy holds it
    assert runs(repo, sound(), bodies_dir=bodies) == ([], [])
    assert grep not in ran
    assert "python -m pytest -q tests/test_a.py" in ran
    ran.clear()
    write(repo, {"src/b.py": "y = 1\n"})  # no file that the search reads
    assert runs(repo, sound(), bodies_dir=bodies) == ([], [])
    assert grep not in ran
    write(repo, {"docs/new.md": "five\n"})  # a new file in the searched folder
    assert runs(repo, sound(), bodies_dir=bodies) == ([], [])
    assert grep in ran
