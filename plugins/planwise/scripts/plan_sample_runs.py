#!/usr/bin/env python3
"""Run both samples of each check and of each question, and name each one that does not do what it must.

* `self_test(checks=None, questions=None, config=None)`: the lines to print. The first one reads `checks=<n> questions=<n>`, and one line per failed
  sample follows, so one line alone is a pass. Without the two lists it takes `CHECKS` of `plan_checks.py` and `QUESTIONS` of `plan_questions.py`.
  `config` is a loaded project config. Its block `plan_checks` adds checks and questions, whose samples `load_project_checks` runs.
* `check_failures(entry)`: the failed samples of one entry of `CHECKS`, as lines. A check must report `bad` and pass `good`,
  and it must do its whole work there: the silence of a check that called `plan.incomplete` proves nothing.
* `question_failures(question)`: the same for a `Question`. Its condition must hold for `owes` and not for `owes_not`.

Each sample runs in a temporary project of its own, at the first moment of its check. The settings of the user and of git are empty for that time.

A sample of a check is a dict. Only `tree` is a duty:

* `tree`: {path in the plan folder: text}, as `sample` of `plan_texts.py` makes it
* `at`: the moment to run, in place of the first one of the check
* `files`: {path in the project: text}. In a `repository` they are new files, which nobody committed.

      "files": {"docs/rows.md": "| Id |\\n"}
* `repository`: {path in the project: text}. The project is a git repository, and one commit holds these files.

      "repository": {"docs/build.md": "The gates are `lint` and `types`.\\n", "tools/gates.py": "GATES = ('lint', 'types')\\n"}
* `manifest`: the object of `<abbrev>-build-manifest.json` in the bodies folder. `files` and `stale` are empty when the sample leaves them out.

      "manifest": {"stale": {f"{SAMPLE_FOLDER}/ABC-S01-01-02-Sonnet-Two.md": "0" * 64}, "plan_size": {"sessions": 1, "tasks": 2}}
* `record`: the lines of `<abbrev>-value-changes.jsonl` in the bodies folder, each one an object

      "record": [{"field": "facts[rows].value", "old": 14, "new": 15}]

`<abbrev>` is that of the first fields copy of the tree, or ABC. The check gets the bodies folder when it has `reads_notes` or the sample holds one of
these two parts.

What it cannot see: a fault that no sample shows, and a check of a project whose program changed since `load_project_checks` ran it.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import contextlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from plan_settle import CRASHED

PARTS = ("tree", "at", "files", "repository", "manifest", "record")


# ---- the project of a sample

@contextlib.contextmanager
def _place():
    """An empty project folder. No setting of the user, of git or of a calling hook reaches it, and no config above it is read."""
    before = dict(os.environ)
    with tempfile.TemporaryDirectory(prefix="planwise-sample-", ignore_cleanup_errors=True) as held:
        above = Path(held).resolve()
        (above / ".git").mkdir()  # the search for a config stops here
        (above / "project").mkdir()
        for name in [name for name in os.environ if name.upper().startswith("GIT_")]:
            del os.environ[name]
        os.environ.update(CLAUDE_CONFIG_DIR=str(above / "user"), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        try:
            yield above
        finally:
            os.environ.clear()
            os.environ.update(before)


def _write(folder, files):
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def _git(root, *args):
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if done.returncode:
        raise OSError(f"git {args[0]} ended with exit {done.returncode}: {' '.join(done.stderr.split())}")


def _commit(root, files):
    _git(root, "init", "-q")
    for key, value in (("user.name", "Sample"), ("user.email", "sample@example.invalid"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        _git(root, "config", key, value)
    _write(root, files)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--allow-empty", "-m", "The files of the sample")


def _abbrev(tree):
    for name, text in sorted(tree.items()):
        if name.endswith("-Fields.json"):
            with contextlib.suppress(ValueError, KeyError, TypeError):
                return str(json.loads(text)["plan"]["abbrev"])
    return "ABC"


def _built(above, sample, reads_notes):
    """Write the parts of a sample. The result is its bodies folder, or None."""
    root = above / "project"
    if "repository" in sample:
        _commit(root, sample["repository"])
    _write(root, sample.get("files", {}))
    if not reads_notes and not {"manifest", "record"} & set(sample):
        return None
    bodies, abbrev = above / "bodies", _abbrev(sample["tree"])
    bodies.mkdir()
    if "manifest" in sample:
        _write(bodies, {f"{abbrev}-build-manifest.json": json.dumps({"files": {}, "stale": {}, **sample["manifest"]}, indent=1)})
    if "record" in sample:
        _write(bodies, {f"{abbrev}-value-changes.jsonl": "".join(f"{json.dumps(row, ensure_ascii=False)}\n" for row in sample["record"])})
    return bodies


# ---- the runs

def _reported(entry, sample):
    """(the findings of one check on one sample, None or why the check did not do its whole work)."""
    from plan_checks import run_checks
    with _place() as above:
        bodies = _built(above, sample, entry.get("reads_notes"))
        moment, notes, ran = sample.get("at", entry["moments"][0]), [], {}
        rows = run_checks(sample["tree"], project_root=above / "project", bodies_dir=bodies, at=moment, notes=notes, ran=ran, checks=(entry,))
        return rows, None if entry["id"] in ran else "; ".join(notes) or f"it does not run on this plan at {moment}"


def _said(exc):
    return f"{type(exc).__name__}: {' '.join(str(exc).split())}"


def check_failures(entry):
    name, found = entry.get("id"), []
    for kind in ("bad", "good"):
        sample = entry.get(kind)
        if not isinstance(sample, dict) or not sample.get("tree"):
            found.append(f"{name}: the check has no sample `{kind}`")
            continue
        if unknown := [str(key) for key in sample if key not in PARTS]:
            found.append(f"{name}: the sample `{kind}` has the unknown part {', '.join(unknown)}. Its parts are {', '.join(PARTS)}")
            continue
        try:
            rows, open_work = _reported(entry, sample)
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            found.append(f"{name}: the sample `{kind}` cannot run: {_said(exc)}")
            continue
        crashed = next((row["message"] for row in rows if row["message"].startswith(CRASHED)), None)
        if crashed:
            found.append(f"{name}: on `{kind}` {' '.join(crashed.split())}")
        elif kind == "bad" and not rows:
            found.append(f"{name}: the check is silent on `bad`" + (f": {open_work}" if open_work else ""))
        elif kind == "good" and rows:
            found.append(f"{name}: the check speaks on `good`: {' '.join(rows[0]['message'].split())}")
        elif kind == "good" and open_work:
            found.append(f"{name}: the check did not do its whole work on `good`: {open_work}")
    return found


def question_failures(question):
    found = []
    for kind in ("owes", "owes_not"):
        sample = getattr(question, kind)
        if sample is None:
            found.append(f"{question.id}: the question has no sample `{kind}`")
            continue
        try:
            hits = question.condition(sample)
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            found.append(f"{question.id}: the condition crashed on `{kind}`: {_said(exc)}")
            continue
        if kind == "owes" and not hits:
            found.append(f"{question.id}: nobody is asked on `owes`")
        elif kind == "owes_not" and hits:
            found.append(f"{question.id}: the question is asked on `owes_not`, about {hits[0].about}")
    return found


def self_test(checks=None, questions=None, config=None):
    import plan_checks
    import plan_questions
    from plan_project_checks import load_project_checks
    from scaffold_plan import _work_folder
    checks = plan_checks.CHECKS if checks is None else checks
    questions = plan_questions.QUESTIONS if questions is None else questions
    own = load_project_checks(config)
    found = [line for entry in checks for line in check_failures(entry)]
    with _place() as above, _work_folder(above / "project"):  # a question reads each path from the working folder
        found += [line for question in questions for line in question_failures(question)]
    found += [f"{field}: {message}" for field, message in own.errors]
    return [f"checks={len(checks) + len(own.checks)} questions={len(questions) + len(own.questions)}", *found]
