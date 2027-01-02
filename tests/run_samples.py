"""The guard and the small repositories that the tests of the run scripts share.

Each test file of `check_runs.py` and of the files that its docstring lists imports `guard`, so it runs for every test there. No test copies a
repository outside the temporary folder of pytest, and no test reads the settings of the user.
"""

import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import run_copies

OFFERS = ("run_copies", "check_runs")  # the modules that offer `make_copy`


def refuse_outside(repo, allowed):
    """Fail for a repository outside the temporary folder of the tests."""
    full = Path(os.path.realpath(repo))
    if not full.is_relative_to(os.path.realpath(allowed)):
        raise AssertionError(f"a test may not copy {full}, because it lies outside {allowed}")


@pytest.fixture(autouse=True)
def guard(tmp_path_factory, monkeypatch):
    """Point the settings of the user and the scratch folders into the temporary folder, and refuse a copy of any other repository."""
    allowed, real = tmp_path_factory.getbasetemp(), run_copies.make_copy
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path_factory.mktemp("settings")))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path_factory.mktemp("scratch")))

    def make_copy(repo, **more):
        refuse_outside(repo, allowed)
        return real(repo, **more)

    for name in OFFERS:
        if getattr(sys.modules.get(name), "make_copy", None) is real:
            monkeypatch.setattr(sys.modules[name], "make_copy", make_copy)


def git(folder, *args):
    """What a git call prints in a test repository. It fails the test when git does."""
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    done = subprocess.run(["git", "--no-optional-locks", "-c", "user.name=Ada", "-c", "user.email=ada@example.invalid", "-C", str(folder), *args],
                          capture_output=True, env=env, stdin=subprocess.DEVNULL, timeout=60, check=False)
    assert done.returncode == 0, done.stderr.decode("utf-8", errors="replace")
    return done.stdout.decode("utf-8", errors="replace")


def write(folder, files):
    """Write `{relative path: text or bytes}` below a folder."""
    for name, text in files.items():
        path = Path(folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


def repository(folder, files, commit=True):
    """A new repository with the branch `main` that holds these files."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    git(folder, "init", "--quiet", "-b", "main")
    write(folder, files)
    if commit:
        git(folder, "add", "-A")
        git(folder, "commit", "--quiet", "-m", "first")
    return Path(os.path.realpath(folder))


def reading(repo):
    """The hashes of the index, of the refs and of the config, the status, and the bytes of each file of a repository."""
    own, shared = (Path(repo, git(repo, "rev-parse", flag).strip()) for flag in ("--git-dir", "--git-common-dir"))
    names = [own / "index", own / "HEAD", shared / "config", shared / "packed-refs", *sorted((shared / "refs").rglob("*"))]
    held = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in names if path.is_file()}
    files = {}
    for above, below, found in os.walk(repo):
        below[:] = [name for name in below if name != ".git"]
        files.update({os.path.join(above, name): Path(above, name).read_bytes() for name in found if name != ".git"})
    return held, git(repo, "status", "--porcelain"), files


def task(number=1, **fields):
    """A task of a plan of version 2. It writes one report when no output is given."""
    return {"number": number, "name": f"Work{number}", "title": "Count the rows", "agent": "Sonnet", "agent_reason": "One file",
            "outputs": [{"path": "docs/report.md", "action": "create", "adds_bytes": 100}], "steps": [{"number": 1, "text": "Write the report."}], "criteria": [], **fields}


def check(command, *expect, **more):
    """A criterion with one check, which has to fail on the tree of today when `fails_on` is absent."""
    return {"text": "The rows are right.", "checks": [{"command": command, "expect": list(expect), "fails_on": "today", **more}]}


def plan(*tasks, sessions=None, **more):
    """A merged spec with one sprint. All tasks stand in its one session when `sessions` is absent."""
    return {"spec_version": 2, "plan_name": "RowLedger", "abbrev": "ABC", "created": "2030-01-15", "facts": [], "items": [],
            "sprints": [{"number": 1, "name": "Rows", "purpose": "Count rows", "sessions": [
                {"number": k, "name": f"Part{k}", "objective": "Count the rows", "tasks": list(own)} for k, own in enumerate(sessions or [tasks], 1)]}], **more}


def runs(repo, spec, *, config=None, number=0, **more):
    """(the findings as pairs of the id and the message, the notes). The real repository reads the same before and after."""
    import plan_fields as pf
    from check_runs import run_session
    config, notes, before = config or {}, [], reading(repo)
    pf.derive(spec, repo, config=config)
    found = run_session(spec, spec["sprints"][0]["sessions"][number], root=repo, config=config, notes=notes, **more)
    assert reading(repo)[0] == before[0]
    assert scratch_folders() == []
    return [(row["check"], row["message"], row["field"]) for row in found], notes


def planned_session(repo, *criteria, **more):
    """A `_Session` without copies, with the text of each command."""
    import plan_fields as pf
    from run_jobs import _Session
    spec = plan(task(criteria=list(criteria), **more))
    pf.derive(spec, repo, config={})
    run = _Session(spec, spec["sprints"][0]["sessions"][0], root=repo, config={}, long=False, notes=[])
    run.tree = "tree"
    for job in run.jobs:
        run.prepare(job)
    return run


def only(found, check_id, *parts):
    assert [row[0] for row in found] == [check_id], found
    for part in parts:
        assert part in " ".join(found[0]), found[0]


def link_folder(link, target):
    """A junction on Windows, which needs no right, and a symbolic link elsewhere."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
    else:
        os.symlink(target, link, target_is_directory=True)


def scratch_folders():
    """What stands in the temporary folder of this test now."""
    return sorted(Path(tempfile.gettempdir()).iterdir())
