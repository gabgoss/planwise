"""One run of a typed command in a copy: what it returns, what it refuses, what it starts, and the calls of the Grep and Glob tools."""

import http.server
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import run_copies
import run_programs
from run_commands import judge
from run_programs import run_native, run_one
from run_samples import (
    git,
    guard,  # noqa: F401  -- the fixture runs for every test here
    link_folder,
    reading,
    repository,
    write,
)
from simulated_error import simulated_errors

ON_WINDOWS = os.name == "nt"
PARENT = "import os, subprocess, sys, time\nsubprocess.Popen([sys.executable, 'tools/child.py'])\ntime.sleep(float(sys.argv[1]))\n"
CHILD = "import time\nfor k in range(600):\n    with open('beat.txt', 'a') as out:\n        out.write('x')\n    time.sleep(0.05)\n"
FILES = {"docs/a.md": "# A\nTODO one\n", "docs/b.md": "TODO two\nTODO three\n", "tests/test_a.py": "def test_a():\n    pass\n", "tools/paid.py": "client = Anthropic()\n",
         "tools/parent.py": PARENT, "tools/child.py": CHILD, "my docs/c d.md": "TODO\n", ".gitignore": "own/\n"}


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    """One repository for the cases that change nothing in it. A tool in an ignored folder stands in it."""
    repo = repository(tmp_path_factory.mktemp("made") / "project", FILES)
    write(repo, {"own/bin/hello": "#!/bin/sh\necho hello from $0\n"})
    (repo / "own/bin/hello").chmod(0o755)
    return repo


@pytest.fixture(scope="module")
def shared(project):
    """One copy for the cases whose command leaves it as it was."""
    with run_copies.open_copies([project], root=project) as copies:
        yield copies


@pytest.fixture
def started(monkeypatch):
    """The commands that `run_programs` starts, which has to stay empty."""
    seen = []
    with simulated_errors(expect=0) as sim:
        def start(words, **_more):
            seen.append(words)
            raise sim.error(OSError("no process starts in this test"))

        monkeypatch.setattr(run_programs, "_start", start)
        yield seen


def run(copies, command, folder=".", shell="bash", **more):
    return run_one(command, folder, shell, copies=copies, **more)


# ---- what one run returns

def test_a_run_returns_its_texts_its_exit_and_its_program(shared):
    done = run(shared, "git rev-parse --is-inside-work-tree; echo late >&2; exit 3")
    assert set(done) == {"output", "errors", "exit", "bytes", "seconds", "program", "version", "refusal"}
    assert (done["output"].strip(), done["errors"].strip(), done["exit"], done["refusal"]) == ("true", "late", 3, None)
    assert done["bytes"] == len(done["output"].encode())
    assert done["seconds"] > 0
    assert done["program"] == "git"
    assert done["version"].startswith("git version")


def test_a_command_runs_in_its_folder_of_the_copy_with_an_empty_input(shared, project):
    inside = str(shared[project] / "docs")
    for folder in ("docs", "./docs/", "docs\\" if ON_WINDOWS else "docs/", str(project / "docs")):
        done = run(shared, "python -c 'import os, sys; print(os.getcwd()); print(repr(sys.stdin.read()))'", folder)
        where, read = done["output"].splitlines()
        assert os.path.samefile(where, inside), folder
        assert read == "''"


@pytest.mark.parametrize("folder", ["absent", "..", "own"])
def test_a_folder_that_the_copy_lacks_starts_nothing(shared, started, folder):
    assert "folder" in run(shared, "ls", folder)["refusal"]
    assert not started


def test_signs_of_the_shell_and_letters_reach_the_program_as_typed(shared):
    done = run(shared, "printf '%s\\n' \"a  b\" 'c\"d' \\$x 'é' *.none \\\n  'last\\n'")
    assert done["output"].splitlines() == ["a  b", 'c"d', "$x", "é", "*.none", "last\\n"]
    assert run(shared, "echo a\r\necho b\r\n")["output"].split() == ["a", "b"]


@pytest.mark.skipif(not ON_WINDOWS, reason="Windows PowerShell stands on Windows only")
def test_powershell_gives_the_exit_code_of_its_last_program(shared):
    assert (run(shared, "git --version; cmd /c exit 4", shell="powershell")["exit"]) == 4
    assert "é" in run(shared, "Write-Output 'é'", shell="powershell")["output"]
    assert run(shared, "frobnicate x", shell="powershell")["refusal"].startswith("no program")
    assert run(shared, "Get-Content docs/absent.md", shell="powershell")["refusal"].startswith(run_programs.MISSING)
    assert run(shared, "(Get-Content docs/a.md).Count", shell="powershell")["program"] == "powershell"


def test_a_shell_that_is_absent_is_refused(shared, started, monkeypatch):
    monkeypatch.setattr(run_programs, "_shell_file", lambda _shell: None)
    assert "not on this machine" in run(shared, "ls")["refusal"]
    assert not started


# ---- what a run refuses

REFUSED = [
    ("python -m pytest -q tests/test_a.py", "tools", "file or directory not found: tests/test_a.py"),  # it stands below the root only
    ("frobnicate x", ".", "frobnicate"), ("frobnicate x | cat", ".", "frobnicate"), ("./docs/a.md", ".", "docs/a.md"),
    ("git diff --frobnicate", ".", "frobnicate"), ("grep --frobnicate x docs/a.md", ".", "frobnicate"),
    ("grep '[' docs/a.md", ".", "grep:"), ("cat docs/absent.md", ".", "docs/absent.md"), ("cat docs/absent.md | wc -l", ".", "docs/absent.md"), ("python tools/absent.py", ".", "absent.py"),
    ("python -c 'open(\"docs/absent.md\")'", ".", "docs/absent.md"), ("cat < docs/absent.md", ".", "docs/absent.md"),
    ('echo "$FROB"', ".", "FROB"), ('echo "$FROB" | cat', ".", "FROB"), ("if true; then echo x", ".", "syntax"),
]


@pytest.mark.parametrize(("command", "folder", "names"), REFUSED)
def test_a_command_that_cannot_run_there_is_refused_with_its_error(shared, command, folder, names):
    told = run(shared, command, folder)["refusal"]
    assert told, command
    assert names in told
    assert "\n" not in told


def test_each_cause_has_its_own_words(shared):
    assert run(shared, "exit 127")["refusal"].startswith("no program")
    assert run(shared, "exit 126")["refusal"].startswith("a program cannot start")
    assert run(shared, "cat docs/absent.md")["refusal"].startswith(run_programs.MISSING)
    assert run(shared, "git diff --frobnicate")["refusal"].startswith("wrong usage")
    assert run(shared, 'echo "$FROB"')["refusal"] == "nothing sets the variable `FROB`"


@pytest.mark.parametrize("command", ['[ "$(grep -c TODO docs/absent.md)" -eq 2 ]', 'if [ "$(grep -c TODO docs/absent.md)" -eq 2 ]; then echo y; fi'])
def test_a_missing_file_counts_before_the_words_of_the_shell(shared, command):
    told = run(shared, command)["refusal"]
    assert told.startswith(run_programs.MISSING)
    assert "docs/absent.md" in told
    assert run(shared, command.replace("absent", "b"))["refusal"] is None
    assert run(shared, '[ "x" -eq 2 ]')["refusal"].startswith("the shell stops at it")


@pytest.mark.parametrize("command", ["grep -c ABSENT docs/a.md", "test -f docs/absent.md", "false", "cat docs/absent.md 2>/dev/null",
                                     "echo 'usage: x' >&2", "echo 'x: No such file or directory' >&2", 'echo "${FROB:-x}"', "echo 'x: y: unbound variable' >&2"])
def test_a_plain_failure_and_a_plain_message_are_no_refusal(shared, command):
    assert run(shared, command)["refusal"] is None


@pytest.mark.parametrize(("command", "why"), [('claude -p "grade x"', "paid"), ("python tools/paid.py", "paid"), ("git push", "remote"), ("touch ../x", "outside"), ("", "no command"), (None, "no command")])
def test_a_command_that_never_runs_starts_nothing_here_too(shared, started, command, why):
    done = run(shared, command)
    assert why in done["refusal"]
    assert (done["exit"], done["output"], started) == (None, "", [])


def test_a_shell_that_does_not_start_is_a_refusal(shared, monkeypatch, simulated):
    monkeypatch.setattr(run_programs, "_start", simulated.side_effect(OSError("no process starts")))
    assert "no process starts" in run(shared, "ls")["refusal"]


# ---- the time

@pytest.mark.parametrize(("minutes", "long", "seconds"), [(None, False, 60), (0.1, False, 60), (2, False, 240), ("~2", False, 240), ("3 min", False, 360), (30, False, 480),
                                                          (float("inf"), False, 480), (float("nan"), False, 60), (-4, False, 60), (True, False, 60), ("soon", False, 60), (None, True, 3600), (60, True, 7200)])
def test_the_limit_is_twice_the_minutes_between_two_bounds(minutes, long, seconds):
    assert run_programs._limit(minutes, long) == seconds


def beats(folder):
    """Whether a program still writes its file."""
    path = Path(folder) / "beat.txt"
    before = path.stat().st_size
    time.sleep(0.6)
    return path.stat().st_size != before


def test_a_command_past_its_limit_leaves_no_process_behind(project, monkeypatch):
    monkeypatch.setattr(run_programs, "SHORTEST", 2)
    with run_copies.open_copies([project], root=project) as copies:
        began = time.monotonic()
        done = run(copies, "python tools/parent.py 60 | cat")
        assert done["refusal"].startswith(run_programs.OVER)
        assert done["exit"] is None
        assert time.monotonic() - began < 30
        assert not beats(copies[project])


def test_a_command_that_ends_leaves_no_process_behind_either(project):
    with run_copies.open_copies([project], root=project) as copies:
        done = run(copies, "python tools/parent.py 1.5")
        assert (done["exit"], done["refusal"]) == (0, None)
        assert not beats(copies[project])


def test_an_endless_output_is_stopped(shared, monkeypatch):
    monkeypatch.setattr(run_programs, "MOST_BYTES", 100_000)
    done = run(shared, "while true; do echo xxxxxxxxxxxxxxxxxxxx; done")
    assert "prints more than" in done["refusal"]


# ---- what a command sees of the real tree

def test_a_command_sees_no_variable_of_git_no_key_and_no_settings(shared, project, monkeypatch):
    for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_FROB", "CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY", "GH_TOKEN", "BASH_ENV"):
        monkeypatch.setenv(name, str(project / ".git"))
    done = run(shared, "env")
    names = {line.partition("=")[0].upper() for line in done["output"].splitlines()}
    assert not names & {"GIT_DIR", "GIT_INDEX_FILE", "GIT_FROB", "CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY", "GH_TOKEN", "BASH_ENV"}
    assert "HOME" in names


ASK = "import urllib.request\ndef ask():\n    try:\n        print(urllib.request.urlopen('http://example.invalid/x', timeout=5).read())\n    except OSError as exc:\n        print('closed', type(exc).__name__)\n"


def test_a_program_reaches_no_other_machine(tmp_path, monkeypatch):
    """The server of this test stands in for the proxy of the user, so a request that leaves the copy would arrive there."""
    asked = []

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args):
            pass

    repo = repository(tmp_path / "project", {"net.py": ASK, "ask.py": "import net\nnet.ask()\n", "own.py": "import sys\nimport urllib.request as web\ndef ask():\n    print(web.urlopen(sys.argv[1], timeout=5).status)\n", "local.py": "import own\nown.ask()\n"})
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Answer) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        here = f"http://127.0.0.1:{server.server_port}"
        for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "ALL_PROXY"):
            monkeypatch.setenv(name, here)
        with run_copies.open_copies([repo], root=repo) as copies:
            done = run(copies, "python ask.py")
            assert done["output"].startswith("closed"), done
            assert asked == []
            assert run(copies, f"python local.py {here}/own")["output"].strip() == "200"  # a server of this machine still answers
        server.shutdown()
    assert asked == ["/own"]


def test_common_programs_start_with_the_moved_folders(shared):
    for command in ("python -c 'print(1)'", "git status --porcelain", "python -m pytest -q -p no:cacheprovider tests/test_a.py"):
        done = run(shared, command)
        assert (done["exit"], done["refusal"]) == (0, None), done


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on this machine")
def test_node_starts_with_the_moved_folders(shared):
    assert run(shared, "node -e 'console.log(1)'")["output"].strip() == "1"


def test_git_has_no_login_and_no_way_to_a_server(shared):
    assert run(shared, "git config --get-all credential.helper | tail -n 1")["output"].strip() == ""
    assert run(shared, "git config core.sshCommand")["output"].strip() == "false"


def test_an_inherited_git_folder_keeps_the_index_of_the_real_repository(project, monkeypatch):
    before = reading(project)
    monkeypatch.setenv("GIT_DIR", str(project / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(project / ".git/index"))
    with run_copies.open_copies([project], root=project) as copies:
        done = run(copies, "echo x > new.md && git add -A && git commit -qm x && git status --porcelain")
        assert (done["output"], done["exit"]) == ("", 0)
    assert reading(project) == before


def spellings(path):
    posix = Path(path).as_posix()
    if not ON_WINDOWS:
        return [posix, f"'{posix}'"]
    bare = posix[0].lower() + posix[2:]
    return [posix, posix.lower(), f"'{path}'", '"' + str(path).replace("\\", "\\\\") + '"', f"/{bare}", f'"{posix}"']


def test_the_real_path_in_a_command_becomes_that_of_the_copy(project):
    before = reading(project)
    for k, typed in enumerate(spellings(project)):
        with run_copies.open_copies([project], root=project) as copies:
            closing = typed[-1] if typed[-1] in "'\"" else ""
            name = f"{typed.removesuffix(closing)}/new{k}.md{closing}"
            done = run(copies, f"echo x > {name} && cat {name}")
            assert (done["output"].strip(), done["refusal"]) == ("x", None), typed
            assert (copies[project] / f"new{k}.md").is_file(), typed
    assert reading(project) == before


def test_only_the_path_itself_is_replaced(shared, project):
    real, copy = project.as_posix(), shared[project].as_posix()
    swap = run_programs._in_copies
    assert swap(f"ls {real}/docs {real}", shared) == f"ls {copy}/docs {copy}"
    for other in (f"{real}-two/x", f"{real}2", f"{real}.git", f"x{real}/docs"):
        assert swap(f"ls {other}", shared) == f"ls {other}"


def test_a_copy_below_a_folder_with_a_space_is_quoted(project, tmp_path):
    copies = run_copies.Copies(project, tmp_path)
    copies[project] = tmp_path / "a b" / "project"
    swap, real = run_programs._in_copies, project.as_posix()
    assert "a\\ b" in swap(f"ls {real}/docs", copies)
    assert "a b" in swap(f'ls "{real}/docs"', copies)
    assert "a b" in swap(f"ls 'x y' '{real}/docs'", copies)
    assert "a` b" in swap(f"ls {real}/docs", copies, powershell=True)


def test_a_program_in_an_ignored_folder_runs_from_its_real_place(shared, project):
    assert not (shared[project] / "own").exists()
    for command, folder in (("own/bin/hello", "."), ("./own/bin/hello", "."), ("cd docs && ../own/bin/hello", "."), ("../own/bin/hello", "docs"), (f"{project.as_posix()}/own/bin/hello", ".")):
        done = run(shared, command, folder)
        assert done["refusal"] is None, command
        assert "hello from" in done["output"]
        assert "project/own/bin/hello" in done["output"].replace("\\", "/")


def test_an_ignored_file_that_is_no_program_of_the_command_stays_absent(project):
    with run_copies.open_copies([project], root=project) as copies:
        assert run(copies, "rm own/bin/hello")["exit"] != 0
        assert run(copies, "cat own/bin/hello")["refusal"].startswith(run_programs.MISSING)
    assert (project / "own/bin/hello").is_file()


def test_odd_names_nested_repositories_and_no_commit(tmp_path):
    outer = repository(tmp_path / "große Ablage" / "my project", {"docs/é ü.md": "TODO\r\n", ".gitignore": "inner/\n"}, commit=False)
    inner = repository(outer / "inner", {"x.md": "TODO\n", ".gitignore": "own/\n"})
    write(inner, {"own/hello": "#!/bin/sh\necho hello\n"})
    (inner / "own/hello").chmod(0o755)
    before = [reading(repo) for repo in (outer, inner)]
    with run_copies.open_copies([outer, inner], root=outer) as copies:
        assert run(copies, "cat 'é ü.md'", "docs")["output"] == "TODO\r\n"
        assert run(copies, f"cat '{inner.as_posix()}/x.md' > \"{outer.as_posix()}/y.md\"; cat y.md")["output"] == "TODO\n"
        assert run(copies, "./inner/own/hello")["output"] == run(copies, "own/hello", "inner")["output"] == "hello\n"
        assert run(copies, "Grep pattern='TODO' path='docs' output_mode='count'")["output"].endswith("docs/é ü.md:1\n")
        assert run(copies, "Grep pattern='TODO' path='x.md'", str(inner))["refusal"] is None
    assert [reading(repo) for repo in (outer, inner)] == before


@pytest.mark.parametrize("call", [(7, ".", "bash"), (["ls"], ".", "bash"), ("ls", None, "bash"), ("ls", "a\0b", "bash"), ("ls", ".", None), ("ls", ".", "fish"), ("ls\0", ".", "bash"), ("Grep pattern='x' path='a\0b'", ".", "bash")])
def test_a_value_of_a_wrong_type_ends_in_a_result(shared, call):
    done = run_one(*call, copies=shared)
    assert done["refusal"] or done["exit"] == 0


KILLED = """import sys
sys.path[:0] = sys.argv[1:3]
import run_copies, run_programs
with run_copies.open_copies([sys.argv[3]], root=sys.argv[3]) as copies:
    print(copies.scratch, flush=True)
    run_programs.run_one("echo x >> docs/a.md; git add -A; echo ready > ready.txt; sleep 8", ".", "bash", copies=copies)
"""


def test_after_a_kill_the_real_tree_is_as_it_was(project, tmp_path):
    before = reading(project)
    write(tmp_path, {"killed.py": KILLED, "tmp/keep.txt": ""})
    env = {**os.environ, **dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(tmp_path / "tmp"))}
    here = Path(run_programs.__file__).parent
    with subprocess.Popen([sys.executable, "-B", str(tmp_path / "killed.py"), str(here), str(Path(__file__).parent), str(project)], env=env, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True) as child:
        scratch = Path(child.stdout.readline().strip())
        ready = scratch / "tree" / "project" / "ready.txt"
        end = time.monotonic() + 30
        while not (found := list(scratch.glob("tree/**/ready.txt"))) and time.monotonic() < end:
            time.sleep(0.05)
        child.kill()
    assert found, ready
    assert reading(project) == before
    with run_copies.open_copies([project], root=project):
        assert scratch.is_dir()
    assert scratch.is_dir()


# ---- a pipe that hides an exit code

def test_pipefail_shows_the_exit_code_that_a_pipe_hides(shared):
    assert judge(["exit 0"], run(shared, "false | cat")) == []
    assert judge(["exit 0"], run(shared, "false | cat", pipefail=True))
    assert judge(["exit 0"], run(shared, "true | cat", pipefail=True)) == []


# ---- the calls of the native tools

def test_a_native_call_gives_the_same_form_and_starts_no_shell(shared, started):
    done = run(shared, "Grep pattern='TODO' path='docs' output_mode='count'")
    assert set(done) == {"output", "errors", "exit", "bytes", "seconds", "program", "version", "refusal"}
    assert [line.rpartition("/")[2] for line in done["output"].splitlines()] == ["a.md:1", "b.md:2"]
    assert (done["program"], done["exit"], done["refusal"]) == ("Grep", 0, None)
    done = run(shared, "Glob pattern='*.md' path='docs'")
    assert (len(done["output"].splitlines()), done["refusal"]) == (2, None)
    assert run(shared, "Grep pattern='ABSENT' path='docs'")["exit"] == 1
    assert not [words for words in started if Path(str(words[0])).stem != "git"]


def test_a_native_path_counts_from_the_folder_and_takes_the_real_path(shared, project):
    assert run(shared, "Grep pattern='TODO' path='a.md' output_mode='content'", "docs")["output"] == "2:TODO one\n"
    assert run(shared, "Grep pattern='TODO' path='../my docs' output_mode='content'", "docs")["refusal"] is None
    done = run(shared, f"Glob pattern='*.md' path='{project.as_posix()}/docs'")
    assert shared[project].as_posix() in done["output"]


def test_a_native_path_in_a_parent_folder_only_is_refused(shared, project):
    write(shared.scratch, {"tree/beside/x.md": "TODO\n"})
    for tool, path in (("Grep", "beside"), ("Glob", "beside"), ("Grep", "../beside"), ("Glob", "docs/../../beside"), ("Grep", "docs/absent.md"), ("Glob", "own"),
                       ("Grep", project.parent.as_posix()), ("Grep", (shared.scratch / "tree/beside").as_posix())):
        done = run_native(f"{tool} pattern='*' path='{path}'" if tool == "Glob" else f"{tool} pattern='TODO' path='{path}'", folder=".", copies=shared)
        assert "path" in done["refusal"], path
        assert done["output"] == ""


def test_a_native_path_through_a_link_is_refused(project, tmp_path):
    write(tmp_path, {"far/x.md": "TODO\n"})
    with run_copies.open_copies([project], root=project) as copies:
        link_folder(copies[project] / "linked", tmp_path / "far")
        assert "link" in run(copies, "Grep pattern='TODO' path='linked'")["refusal"]


@pytest.fixture(scope="module")
def many(tmp_path_factory):
    repo = repository(tmp_path_factory.mktemp("many") / "project", {"rows.md": "row\n" * 251, "few.md": "row\n" * 250, **{f"list/f{k}.txt": "x\n" for k in range(340)},
                                                                    **{f"hundred/f{k}.txt": "x\n" for k in range(100)}})
    with run_copies.open_copies([repo], root=repo) as copies:
        yield copies


@pytest.mark.parametrize(("limit", "file", "cut"), [("", "rows", True), ("", "few", False), (" head_limit=300", "rows", False), (" head_limit=251", "rows", False), (" head_limit='250'", "rows", True),
                                                    (" head_limit=0", "rows", False)])
def test_a_grep_list_that_the_tool_would_cut_is_refused(many, limit, file, cut):
    done = run(many, f"Grep pattern='row' path='{file}.md' output_mode='content'{limit}")
    assert bool(done["refusal"]) == cut
    if cut:
        assert done["refusal"].startswith(run_programs.CUT)
        assert "251" in done["refusal"]
    assert len(done["output"].splitlines()) == (251 if file == "rows" else 250)


def test_a_glob_list_that_the_tool_would_cut_is_refused_with_its_full_number(many):
    done = run(many, "Glob pattern='*.txt' path='list'")
    assert done["refusal"].startswith(run_programs.CUT)
    assert "340" in done["refusal"]
    assert run(many, "Glob pattern='*.txt' path='hundred'")["refusal"] is None


@pytest.mark.parametrize(("call", "names"), [("Grep pattern='x' path='docs' type='py'", "type"), ("Grep pattern='x' path='docs' -A=3", "-A"), ("Glob pattern='*.md' path='docs' head_limit=5", "head_limit"),
                                             ("Grep(pattern='x', path='docs')", "name=value"), ("Grep x docs", "name=value"), ("Grep", "pattern"), ("Grep -i=true path='docs'", "pattern"),
                                             ("Grep pattern='x path=docs", "quote"), ("Glob pattern='*.md'", "path"), ("Grep pattern='x' path='docs' head_limit=-1", "head_limit"),
                                             ("Grep pattern='x' path='docs' head_limit=many", "head_limit"), ("Grep pattern='x' path='docs' head_limit=1 head_limit=2", "head_limit"),
                                             ("Grep pattern='(' path='docs'", "pattern")])
def test_a_call_form_that_no_reader_knows_is_refused_by_name(shared, call, names):
    assert names in run(shared, call)["refusal"]


def test_a_native_search_that_read_no_file_is_refused(shared):
    assert "no file" in run(shared, "Grep pattern='x' path='docs' glob='*.py'")["refusal"]


def test_the_cases_left_the_shared_repository_as_it_was(project):
    assert git(project, "status", "--porcelain") == ""
