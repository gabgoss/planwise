"""Tests for scripts/plan_checks.py: the list of checks, the reader of a built plan, the command, and the checks `doubles`, `session-mode`, `item-cover`, `lost-part`, `growth-cap`, `verify-callout` and `loose-command`."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_fields as pf
from plan_sample_runs import check_failures
from plan_settle import hit_id
from temp_tree import stop_config_walk

SCRIPT = Path(pc.__file__)
KEYS = {"check", "severity", "file", "line", "command", "message", "field", "session"}
COUNT = "grep -c '^| R' docs/ledger.md"
ORCHESTRATION = """# Session

## Execution Strategy

**Mode:** {mode}

## Required Context

| Priority | File | Purpose |
|---|---|---|
| 1 | `QZX-S01-01-Recovery.md` | State |
| 1 | `{listed}` | The next input |
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    """An empty project that reads no settings of this machine."""
    project = tmp_path / "orchard"
    (project / "docs").mkdir(parents=True)
    stop_config_walk(tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "user"))
    return project


@pytest.fixture(autouse=True)
def own_entries(request, monkeypatch):
    """The entries of the subject scripts have test files of their own. A test about the whole list or about one entry keeps them."""
    if "name" not in request.fixturenames and request.function not in (test_each_entry_has_the_agreed_form, test_the_list_holds_the_checks_of_each_script_once):
        others = {row["id"] for subject in pc.SUBJECTS for row in subject.CHECKS}
        monkeypatch.setattr(pc, "CHECKS", tuple(row for row in pc.CHECKS if row["id"] not in others))


def fact(name, command=COUNT, kind="measured", **more):
    return {"id": name, "kind": kind, **({"command": command} if command else {}), **more}


def gate(command, exempt=None, **more):
    """A criterion with one check."""
    return {"id": "C1", "text": "The template is clean.", "checks": [{"id": "C1.1", "command": command, "expect": ["exit 0"], **more, **({"exempt": exempt} if exempt else {})}]}


def claim(statement, name="K1", **more):
    return {"id": name, "kind": "status", "statement": statement, **more}


def tree(*sessions, facts=(), version=2, mode="DELEGATED", listed="QZX-S01-01-Recovery.md"):
    """A built plan in memory, with one entry of `sessions` for each session: the list of its tasks."""
    files = {"QZX-Master-Plan.md": "# Plan\n"}
    for number, tasks in enumerate(sessions, 1):
        folder = f"Sprint-01-Ledger/Session-{number:02d}-Rows"
        rows = [{"number": n, "name": f"Task{n}", "agent": "Sonnet", "outputs": [], **task} for n, task in enumerate(tasks, 1)]
        data = {"plan": {"spec_version": version, "plan_name": "Ledger", "abbrev": "QZX", "facts": list(facts)}, "sprint": {"number": 1, "name": "Ledger"},
                "session": {"number": number, "name": "Rows", "mode": mode, "tasks": rows}}
        files[f"{folder}/QZX-S01-{number:02d}-Orchestration.md"] = ORCHESTRATION.format(mode=mode, listed=listed)
        files[f"{folder}/QZX-S01-{number:02d}-01-Sonnet-Task1.md"] = "# Task\n"
        if version == 2:
            files[f"{folder}/QZX-S01-{number:02d}-Fields.json"] = json.dumps(data, indent=1)
    return files


def write(folder, files, newline="\n"):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8", newline=newline)
    return folder


def run(files, root, check=None, **more):
    found = pc.run_checks(files, project_root=root, **more)
    assert all(set(row) == KEYS for row in found), found
    return [row for row in found if check in (None, row["check"])]


def one(found, severity, *parts):
    assert len(found) == 1 and found[0]["severity"] == severity, found
    for part in parts:
        assert part in found[0]["message"], found[0]["message"]
    return found[0]


def entry(name="extra", run=lambda plan: [], **more):
    """An entry of the list, written without a name of the module, as another script writes one."""
    return {"id": name, "versions": (2,), "moments": ("lint", "build", "dispatch"), "severity": "ERROR", "run": run, "bad": {}, "good": {}, **more}


# --- doubles ---

def test_two_sessions_that_measure_one_fact_with_one_command_are_refused(root):
    files = tree([{}], [{}], facts=[fact("S01-01.rows"), fact("S01-02.row_count", "grep  -c  \"^| R\"  docs/ledger.md")])
    row = one(run(files, root, "doubles"), "ERROR", "S01-01.rows", "S01-02.row_count", "{fact:", "shared spec")
    assert row["session"] == "S01-02" and row["command"] and row["field"] == "facts[S01-02.row_count].command"
    assert row["file"].endswith("Session-02-Rows/QZX-S01-02-Fields.json") and '"command"' in files[row["file"]].splitlines()[row["line"] - 1]


@pytest.mark.parametrize("other", [
    fact("S01-02.rows", COUNT.replace("ledger", "ledgers")), fact("S01-02.rows", COUNT.replace("-c", "-ci")),
    fact("S01-02.rows", kind="handoff", made_by="QZX-S01-02-01")])
def test_a_fact_with_another_command_or_of_another_moment_is_no_double(root, other):
    assert run(tree([{}], [{}], facts=[fact("S01-01.rows"), other]), root) == []


def test_a_claim_that_runs_the_command_of_a_fact_is_refused_and_one_from_another_folder_passes(root):
    held = {"claims": [claim("The ledger has ten rows.", command=COUNT)]}
    row = one(run(tree([held], facts=[fact("rows")]), root, "doubles"), "ERROR", "the claim K1 of QZX-S01-01-01", "{fact:rows}")
    assert row["field"] == "task[0].claims[0].command"
    assert run(tree([{**held, "folder": "tools"}], facts=[fact("rows")]), root) == []


@pytest.mark.parametrize(("second", "warned"), [
    ({"kind": "value", "value": 40}, True), ({"kind": "value", "value": 41}, False), ({"kind": "value", "value": "40"}, False),
    ({"kind": "name", "value": 40}, False)])
def test_two_facts_with_one_kind_and_value_give_a_warning(root, second, warned):
    files = tree([{}], [{}], facts=[{"id": "S01-01.limit", "kind": "value", "value": 40}, {"id": "S01-02.cap", **second}])
    found = run(files, root, "doubles")
    if warned:
        one(found, "WARNING", "S01-01.limit", "S01-02.cap", "40")
    else:
        assert found == []


def test_a_set_has_no_order_and_two_empty_values_are_no_double(root):
    sets = [{"id": f"S01-0{k}.kinds", "kind": "set", "value": value} for k, value in ((1, ["a", "b"]), (2, ["b", "a"]))]
    one(run(tree([{}], [{}], facts=sets), root), "WARNING", "S01-01.kinds")
    assert run(tree([{}], [{}], facts=[{"id": "S01-01.a", "kind": "words"}, {"id": "S01-02.b", "kind": "words"}]), root) == []


GATE = "python tools/lint_page.py --strict docs/page.md"


def test_only_one_of_two_tasks_with_one_gate_and_path_names_the_exemption(root):
    excused = {"criteria": [gate(GATE, "{claim:K1}")], "claims": [claim("Line 4 is a sample.", unverified="old")]}
    row = one(run(tree([excused, {"criteria": [gate(GATE)]}]), root, "doubles"), "WARNING", "QZX-S01-01-01", "QZX-S01-01-02", "docs/page.md", "`exempt`", "Line 4 is a sample.")
    assert row["field"] == "task[1].criteria[0].checks[0].exempt"
    assert run(tree([excused, {"criteria": [gate(GATE.replace("page.md", "pages.md"))]}]), root, "doubles") == [], "another path"
    assert run(tree([excused, {"criteria": [gate(GATE.replace("lint_page", "lint_pages"))]}]), root, "doubles") == [], "another gate"
    assert run(tree([{"criteria": [gate(GATE)]}, {"criteria": [gate(GATE)]}]), root, "doubles") == [], "no task exempts anything"
    beside = {**excused, "criteria": [gate(GATE + " docs/other.md", "K1")]}
    assert len(run(tree([beside, {"criteria": [gate(GATE.replace("docs/page", "./docs/page"))]}]), root, "doubles")) == 1, "one of two paths of the gate"


def test_two_tasks_that_exempt_one_thing_with_different_reasons_give_a_warning(root):
    def excused(reason):
        return {"criteria": [gate(GATE, "{claim:K1}")], "claims": [claim(reason, unverified="old")]}
    one(run(tree([excused("Line 4 is a sample."), excused("Nobody reads line 4.")]), root, "doubles"), "WARNING", "Nobody reads line 4.", "Line 4 is a sample.")
    assert run(tree([excused("Line 4 is a sample."), excused("line 4 is  a sample")]), root, "doubles") == []


def test_a_dismissed_path_or_finding_with_two_reasons_gives_a_warning(root):
    def leaves(path, why):
        return {"changes": [{"kind": "rename", "old": "a", "new": "b", "dismiss": [{"path": path, "why": why}]}]}
    one(run(tree([leaves("docs/old.md", "History")], [leaves("./docs/old.md", "A sample")]), root), "WARNING", "docs/old.md", "History", "A sample")
    assert run(tree([leaves("docs/old.md", "History")], [leaves("docs/older.md", "A sample")]), root) == []

    def answers(reason, answer="dismiss"):
        return {"answers": [{"ask": "loose-command:7", "answer": answer, "reason": reason}]}
    one(run(tree([answers("A sample")], [answers("Not run")]), root), "WARNING", "loose-command:7")
    assert run(tree([answers("A sample")], [answers("Not run", "yes")]), root) == []


@pytest.mark.parametrize(("first", "second", "doubled"), [
    ("python - <<'E'\nprint(1)\nE", "python - <<'E'\nprint(2)\nE", False), ("python - <<'E'\nprint(1)\nE", "python  -  <<'E'\nprint(1)\nE", True),
    ("python - <<'E'\nif a:\n  b()\nc('$x')\nE", "python - <<'E'\nif a:\n  b()\n  c('$x')\nE", False), ("wc -c <<< 'a'", "wc -c <<< 'b'", False)])
def test_the_text_of_a_here_document_belongs_to_the_command(root, first, second, doubled):
    found = run(tree([{}], facts=[fact("rows", first), fact("size", second)]), root, "doubles")
    assert len(found) == doubled and (not doubled or "rows" in found[0]["message"])


def _leaves(why):
    return {"changes": [{"kind": "rename", "old": "a", "new": "b", "dismiss": [{"path": "docs/old.md", "why": why}]}]}


def _excused(*reason):
    return {"criteria": [gate(GATE, "{claim:K1}" if reason else None)], "claims": [claim(why, unverified="old") for why in reason]}


@pytest.mark.parametrize("files", [
    tree([{}], [{}], [{}], facts=[fact("S01-01.a", None, value=7), fact("S01-02.b", None, value=7)]), tree([{}], [{}], [{}], facts=[fact("S01-01.a"), fact("S01-02.b")]),
    tree([_leaves("History")], [_leaves("A sample")], [{}]), tree([_excused("Line 4 is a sample.")], [_excused()], [{}]), tree([_excused("Line 4 is a sample.")], [_excused("Nobody reads it.")], [{}])],
    ids=["values", "commands", "dismissals", "one exemption", "two exemptions"])
def test_a_finding_of_two_sessions_has_one_id_whatever_session_the_call_asks_for(root, files):
    (whole,) = run(files, root, "doubles")
    for asked in (["S01-01"], ["S01-02"], ["S01-01", "S01-02"], ["S01-03", "S01-01"]):
        assert run(files, root, "doubles", sessions=asked) == [whole], asked
    assert run(files, root, "doubles", sessions=["S01-03"]) == []


def test_a_dismissed_warning_of_two_sessions_stays_dismissed_with_one_session(root, capsys):
    bodies = root / "bodies"
    bodies.mkdir()
    files = tree([{}], [{}], facts=[fact("S01-01.a", None, value=7), fact("S01-02.b", None, value=7)])
    folder = write(root / "plans" / "Ledger", files)
    (row,) = run(folder, root.parent)
    call = ["--plan", str(folder), "--bodies-dir", str(bodies)]
    assert pc.main(call) == 1 == pc.main([*call, "--session", "S01-01"])
    write(folder, _answered(files, {"ask": hit_id(row), "answer": "dismiss", "reason": "Two things"}))
    assert [pc.main([*call, *more]) for more in ((), ("--session", "S01-01"), ("--session", "S01-02"), ())] == [0, 0, 0, 0]
    held = [json.loads(line) for line in (bodies / "QZX-outcomes.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(line["id"], line["state"]) for line in held] == [(hit_id(row), "open"), (hit_id(row), "dismissed")]
    assert "no hit of this call" not in capsys.readouterr().out


def copies(*rows, key="facts"):
    """A plan whose sessions were built one after another, each with its own rows in the copy."""
    files = tree(*([{}] for _row in rows))
    for (name, text), own in zip([(name, text) for name, text in files.items() if name.endswith("Fields.json")], rows, strict=True):
        data = json.loads(text)
        data["plan"][key] = own
        files[name] = json.dumps(data, indent=1)
    return files


def test_a_fact_that_two_copies_hold_with_two_values_is_one_fact_with_the_first_value(root):
    files = copies([fact("rows", value=3), fact("size", "wc -c docs/a.md", value=1)], [fact("rows", value=4)])
    assert run(files, root, "doubles") == []
    assert [(row["id"], row["value"]) for row in pc.Plan(files, root).spec["facts"]] == [("rows", 3), ("size", 1)]
    beside = copies([fact("rows", value=3)], [fact("rows", value=4), fact("size", value=4)])
    one(run(beside, root, "doubles"), "ERROR", "the fact rows, the fact size")


def test_an_item_with_two_versions_stands_once_and_one_without_an_id_stays(root):
    files = copies([{"id": "G1", "statement": "Old"}, {"statement": "One"}], [{"id": "G1", "statement": "New"}, {"statement": "One"}, {"statement": "Two"}], key="items")
    assert [row["statement"] for row in pc.Plan(files, root).spec["items"]] == ["Old", "One", "Two"]


def test_two_copies_that_differ_give_the_spec_of_the_build_and_a_note(root):
    """The gates of the build read `spec_from_copies`, so both readers follow one rule for the copy that counts."""
    from plan_copies import spec_from_copies
    files = copies([fact("rows", value=3), fact("size", value=1)], [fact("rows", value=4), fact("keys", value=2)])
    old = {name.replace("Session-02-Rows", "Session-02-A"): text for name, text in files.items() if "Session-02" in name}
    old["Sprint-01-Ledger/Session-02-A/QZX-S01-02-Fields.json"] = old["Sprint-01-Ledger/Session-02-A/QZX-S01-02-Fields.json"].replace('"value": 4', '"value": 9')
    files.update(old)
    folder, notes, told = write(root / "plans" / "Ledger", files), [], []
    in_memory = pc.Plan(files, root)
    with pytest.raises(pc.PlanError, match="Session-02-A and .*Session-02-Rows"):  # on the disk no command works beside both
        pc.Plan(folder, root)
    shutil.rmtree(folder / "Sprint-01-Ledger/Session-02-A")
    assert in_memory.spec == pc.Plan(folder, root).spec == spec_from_copies(folder, notes=notes)
    assert [session.folder for session in in_memory.sessions] == ["Sprint-01-Ledger/Session-01-Rows", "Sprint-01-Ledger/Session-02-Rows"]
    run(files, root, notes=told)
    assert told[1:] == notes and len(told) == 2 and "Session-02-Rows counts" in told[0] and "'facts', \"rows\"" in told[1] and "S01-01, which counts" in told[1]


def test_two_folders_without_a_copy_give_no_new_note(root):
    files = {f"Sprint-01-Ledger/Session-01-{name}/QZX-S01-01-01-Sonnet-A.md": "# A\n" for name in ("One", "Two")}
    notes = []
    run(files, root, notes=notes)
    assert notes == ["1 session of version 1 left out: S01-01"]


# --- session-mode ---

@pytest.mark.parametrize(("mode", "listed", "warned"), [
    ("DELEGATED", "docs/ledger.md", True), ("DIRECT", "docs/ledger.md", False), ("DELEGATED", "QZX-S01-01-01-Sonnet-Task1.md", False),
    ("DELEGATED", "../QZX-S01-Sprint-Plan.md", False), ("DELEGATED", "../QZX-S01-02-01-Sonnet-Task1.md", True)])
def test_the_list_of_a_delegated_orchestrator_holds_no_banned_file(root, mode, listed, warned):
    found = run(tree([{}], mode=mode, listed=listed), root, "session-mode")
    if warned:
        row = one(found, "WARNING", listed, "Required Context", "task file")
        assert (row["session"], row["line"]) == ("S01-01", 12) and row["file"].endswith("-Orchestration.md")
    else:
        assert found == []


# --- run_checks ---

def test_a_check_that_crashes_gives_a_finding_and_stops_no_other_check(root, monkeypatch):
    def broken(plan):
        yield plan.finding("found before the crash", session="S01-01")
        raise KeyError("rows")
    monkeypatch.setattr(pc, "CHECKS", (entry(run=broken, severity="WARNING"), *pc.CHECKS))
    found = run(tree([{}], listed="docs/ledger.md"), root)
    assert [(row["check"], row["severity"]) for row in found] == [("extra", "WARNING"), ("extra", "ERROR"), ("session-mode", "WARNING")]
    assert "KeyError" in found[1]["message"] and "rows" in found[1]["message"]


def test_a_check_runs_at_its_moments_only(root, monkeypatch):
    seen = []
    monkeypatch.setattr(pc, "CHECKS", (entry(run=lambda plan: seen.append(plan.at) or [], moments=("review",)),))
    for moment in pc.MOMENTS:
        run(tree([{}]), root, at=moment)
    assert seen == ["review"]
    with pytest.raises(ValueError, match="lint, build"):
        run(tree([{}]), root, at="builds")


def test_a_session_of_version_1_is_left_out_and_counted(root):
    files = {name.replace("Session-01", "Session-02").replace("S01-01", "S01-02"): text for name, text in tree([{}], version=1, listed="docs/ledger.md").items()}
    notes = []
    old = {**files, **tree([{}])}
    data = json.loads(old["Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-Fields.json"])
    data["plan"].pop("spec_version")
    data["session"]["spec_version"] = 2
    old["Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-Fields.json"] = json.dumps(data)
    assert run(old, root, notes=notes) == []
    assert notes == ["1 session of version 1 left out: S01-02"]


def test_a_session_that_lost_its_fields_copy_is_told_from_one_of_version_1_by_its_pairs(root):
    files, notes = tree([{}], [{}]), []
    del files["Sprint-01-Ledger/Session-02-Rows/QZX-S01-02-Fields.json"]
    assert run(files, root, notes=notes) == [] and notes == ["1 session of version 1 left out: S01-02"]
    files["Sprint-01-Ledger/Session-02-Rows/QZX-S01-02-01-Sonnet-Task1.md"] = "# Task\n\nIt cites `<!-- from: steps -->`.\n"
    assert run(files, root) == []
    files["Sprint-01-Ledger/Session-02-Rows/QZX-S01-02-01-Sonnet-Task1.md"] = "# Task\r\n\r\n<!-- from: steps -->\r\n1. Go.\r\n<!-- /from: steps -->\r\n"
    with pytest.raises(pc.PlanError, match="S01-02.*Fields.json"):
        run(files, root)


def test_a_call_without_the_bodies_folder_says_what_it_skips(root, monkeypatch):
    seen, notes = [], []
    monkeypatch.setattr(pc, "CHECKS", (*pc.CHECKS, entry("reads-notes", lambda plan: seen.append(plan.bodies_dir) or [], reads_notes=True)))
    run(tree([{}]), root, notes=notes)
    assert seen == [] and any("bodies folder" in note and "reads-notes" in note and "doubles" not in note for note in notes)
    notes.clear()
    run(tree([{}]), root, notes=notes, bodies_dir=root / "docs")
    assert seen == [root / "docs"] and not any("bodies folder" in note for note in notes)
    with pytest.raises(pc.PlanError, match="bodies"):
        run(tree([{}]), root, bodies_dir=root / "absent")


def test_one_session_is_checked_against_all_of_them(root):
    files = tree([{}], [{}], [{}], facts=[fact("S01-01.rows"), fact("S01-02.rows")])
    for name in ("S01-01", "S01-02"):
        assert one(run(files, root, sessions=[name]), "ERROR", "S01-01.rows", "S01-02.rows")["session"] == "S01-02"
    assert run(files, root, sessions=["S01-03"]) == []
    with pytest.raises(pc.PlanError, match=r"S01-09.*S01-01, S01-02, S01-03"):
        run(files, root, sessions=["S01-09"])


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_folder_gives_what_the_tree_in_memory_gives(root, newline):
    files = tree([{}], [{}], facts=[fact("S01-01.rows"), fact("S01-02.rows")], listed="docs/ledger.md")
    folder = write(root / "plans" / "Ledger", files, newline)
    in_memory, on_disk = run(files, root), run(folder, root)
    assert [{**row, "file": f"plans/Ledger/{row['file']}"} for row in in_memory] == on_disk and len(on_disk) == 3
    assert run({name.replace("/", "\\"): text for name, text in files.items()}, root) == in_memory


def test_the_copy_that_the_build_writes_is_read(root):
    spec = {"spec_version": 2, "plan_name": "Ledger", "abbrev": "QZX", "facts": [fact("S01-01.rows"), fact("S01-02.rows")],
            "sprints": [{"number": 1, "name": "Ledger", "sessions": [{"number": n, "name": "Rows", "tasks": [{"number": 1, "name": "A", "outputs": []}]} for n in (1, 2)]}]}
    files = {f"Sprint-01-Ledger/Session-0{n}-Rows/QZX-S01-0{n}-Fields.json": pf.session_copy(spec, session, root=root) for n, session in enumerate(spec["sprints"][0]["sessions"], 1)}
    one(run(files, root, "doubles"), "ERROR", "S01-01.rows", "S01-02.rows")


@pytest.mark.parametrize(("change", "words"), [
    (lambda files: files.clear(), "no session folder"),
    (lambda files: files.update({"Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-Fields.json": "{"}), "Fields.json"),
    (lambda files: files.update({"Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-Fields.json": "[]"}), "Fields.json")])
def test_a_plan_that_cannot_be_read_is_refused(root, change, words):
    files = tree([{}])
    change(files)
    with pytest.raises(pc.PlanError, match=words):
        run(files, root)


def test_a_folder_above_the_plan_is_refused_with_the_one_to_type(root):
    write(root / "plans" / "Ledger" / "Exec-QZX", tree([{}]))
    with pytest.raises(pc.PlanError, match="Exec-QZX"):
        run(root / "plans" / "Ledger", root)


# --- the list ---

def test_each_entry_has_the_agreed_form():
    names = [row["id"] for row in pc.CHECKS]
    assert names[:2] == ["doubles", "session-mode"] and len(set(names)) == len(names)
    for row in pc.CHECKS:
        assert set(row) - {"reads_notes"} == {"id", "versions", "moments", "severity", "run", "bad", "good"}, row["id"]
        assert set(row["moments"]) <= set(pc.MOMENTS) and row["moments"] and row["severity"] in ("ERROR", "WARNING")
        assert row["versions"] and set(row["versions"]) <= {1, 2} and callable(row["run"])


@pytest.mark.parametrize("name", [row["id"] for row in pc.CHECKS])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(name):
    assert check_failures(next(row for row in pc.CHECKS if row["id"] == name)) == []


# --- the command ---

def command(*args, cwd, **env):
    done = subprocess.run([sys.executable, "-B", str(SCRIPT), *map(str, args)], capture_output=True, text=True, encoding="utf-8", cwd=cwd,
                          env={**os.environ, **env}, check=False)
    return done.returncode, done.stdout, done.stderr


def test_the_exit_code_says_whether_an_error_or_a_warning_is_open(root):
    warned = write(root / "plans" / "Warned", tree([{}], listed="docs/ledger.md"))
    code, out, _err = command("--plan", warned, "--at", "lint", cwd=root)
    assert code == 1 and "WARNING session-mode S01-01" in out and "\n0 errors, " in out
    refused = write(root / "plans" / "Refused", tree([{}], [{}], facts=[fact("S01-01.rows"), fact("S01-02.rows")]))
    code, out, _err = command("--plan", refused, "--at", "lint", cwd=root)
    assert code == 1 and "ERROR doubles S01-02" in out and "\n1 error, " in out
    code, out, _err = command("--plan", refused, "--session", "S01-02", "--bodies-dir", root / "docs", cwd=root)
    assert code == 1
    old = write(root / "plans" / "Old", tree([{}], [{}], version=1, listed="docs/ledger.md"))
    code, out, _err = command("--plan", old, "--at", "lint", cwd=root)
    assert code == 0 and "NOTE: 2 sessions of version 1 left out: S01-01, S01-02" in out


@pytest.mark.parametrize(("args", "words"), [
    (("--plan", "absent"), "absent"), (("--plan", "docs"), "no session folder"), ((), "--plan"), (("--plan", "docs", "--session", "S1"), "S01-02"),
    (("--plan", "docs", "--at", "later"), "later"), (("--plan", "docs", "--task", "QZX-S01-01-01"), "--paid-patterns"),
    (("--paid-patterns", "--task", "QZX-S01-01-01"), "--plan"), (("--plan", "docs", "--plans", "docs"), "--score"), (("--score", "--plans", "absent"), "absent"),
    (("--score", "--plan", "docs"), "--plans"), (("--score", "--self-test"), "not allowed")])
def test_a_call_that_cannot_read_a_plan_exits_2_and_says_what_to_type(root, args, words):
    code, _out, err = command(*args, cwd=root)
    assert code == 2 and words in err and "Traceback" not in err


def _answered(files, *entries, where="plan"):
    """The same plan with these entries of `answers`, in the plan or in its first task."""
    for name, text in files.items():
        if name.endswith("-Fields.json"):
            data = json.loads(text)
            (data["plan"] if where == "plan" else data["session"]["tasks"][0])["answers"] = list(entries)
            files[name] = json.dumps(data, indent=1)
    return files


@pytest.mark.parametrize("where", ["plan", "task"])
def test_an_open_warning_gives_exit_1_and_its_dismissal_exit_0(root, where, capsys):
    def command(*args):
        return pc.main([*map(str, args)]), capsys.readouterr().out
    bodies = root / "bodies"
    bodies.mkdir()
    files = tree([{}], listed="docs/ledger.md")
    folder = write(root / "plans" / "Ledger", files)
    (row,) = run(folder, root.parent)
    call = ("--plan", folder, "--bodies-dir", bodies)
    code, out = command(*call)
    assert code == 1 and f"OPEN: {hit_id(row)} {row['file']}:{row['line']}: {row['message']}" in out.splitlines()
    write(folder, _answered(files, {"ask": hit_id(row), "answer": "dismiss", "reason": "The ledger is short"}, where=where))
    code, out = command(*call)
    assert code == 0 and "OPEN:" not in out and "0 errors, 0 warnings, 1 dismissed" in out
    states = [json.loads(line)["state"] for line in (bodies / "QZX-outcomes.jsonl").read_text(encoding="utf-8").splitlines()]
    assert states == ["open", "dismissed"]
    write(folder, _answered(files, {"ask": hit_id(row), "answer": "dismiss"}, where=where))
    assert command(*call)[0] == 1


def test_a_call_without_the_bodies_folder_keeps_no_outcome_and_says_so(root):
    folder = write(root / "plans" / "Ledger", tree([{}], listed="docs/ledger.md"))
    before = sorted(root.rglob("*"))
    code, out, _err = command("--plan", folder, cwd=root)
    assert code == 1 and "NOTE: no bodies folder was given, so no outcome" in out and sorted(root.rglob("*")) == before


def test_the_two_halves_of_a_plan_keep_their_outcomes_apart(root):
    files = tree([{}], listed="docs/ledger.md")
    for name, text in files.items():
        if name.endswith("-Fields.json"):
            data = json.loads(text)
            data["plan"]["meta"] = True
            files[name] = json.dumps(data, indent=1)
    command("--plan", write(root / "plans" / "Meta-QZX", files), "--bodies-dir", root / "docs", cwd=root)
    assert [path.name for path in (root / "docs").iterdir()] == ["QZX-META-outcomes.jsonl"]


def test_two_files_with_one_fault_are_two_hits(root):
    long = "# Plan\n\n## Rows\n\n" + "x" * 62_000
    files = {**tree([{}]), "QZX-Master-Plan.md": long, "Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-01-Sonnet-Task1.md": long}
    assert len({hit_id(row) for row in run(files, root, "growth-cap")}) == 2
    two = tree([{}], [{}], listed="docs/ledger.md")
    assert {row["command"] for row in run(two, root, "session-mode")} == {"| 1 | `docs/ledger.md` | The next input |"}


def test_the_note_of_a_check_is_kept(root, monkeypatch):
    monkeypatch.setattr(pc, "CHECKS", (entry(run=lambda plan: plan.notes.append("said by a check") or []),))
    notes = []
    run(tree([{}]), root, notes=notes)
    assert notes == ["said by a check"]


def test_a_run_names_the_checks_that_ran_to_their_end(root, monkeypatch):
    def broken(plan):
        raise KeyError("rows")
    monkeypatch.setattr(pc, "CHECKS", (entry("one"), entry("two", broken), entry("three", moments=("review",)), entry("four", reads_notes=True)))
    ran = {}
    run(tree([{}]), root, ran=ran)
    assert ran == {"one": set()}
    ran.clear()
    run(tree([{}]), root, ran=ran, checks=(entry("own"),))
    assert ran == {"own": set()}


def test_a_check_names_the_sessions_that_it_left_out(root, monkeypatch):
    def some(plan):
        plan.left_out(["S01-02", ""])
        plan.left_out(session.id for session in plan.sessions if session.id == "S01-01")
        return []
    monkeypatch.setattr(pc, "CHECKS", (entry("one", some), entry("two"), entry("three", lambda plan: plan.left_out(["S01-01"]) or plan.incomplete("no git") or [])))
    ran, notes = {}, []
    assert run(tree([{}], [{}]), root, ran=ran, notes=notes) == []
    assert ran == {"one": {"S01-01", "S01-02"}, "two": set()} and len(notes) == 1 and notes[0].startswith("three ")


def test_a_check_that_could_not_do_its_whole_work_did_not_run(root, monkeypatch):
    def half(plan):
        yield plan.finding("found in the first half", session="S01-01")
        plan.incomplete("git cannot search")
        plan.incomplete("git cannot search")
        yield plan.finding("found in the second half", session="S01-02")
    monkeypatch.setattr(pc, "CHECKS", (entry("one"), entry("two", half), entry("three")))
    ran, notes = {}, []
    assert len(run(tree([{}], [{}]), root, ran=ran, notes=notes)) == 2
    assert list(ran) == ["one", "three"] and len(notes) == 1 and notes[0].startswith("two ") and "git cannot search" in notes[0]
    ran.clear()
    assert len(run(tree([{}], [{}]), root, ran=ran, sessions=["S01-01"])) == 1 and list(ran) == ["one", "three"]


def test_the_open_hits_of_a_check_that_did_not_run_stay_open(root, monkeypatch, capsys):
    works = []

    def half(plan):
        if works:
            return [plan.finding("the row is lost", command="A row.", session="S01-01")]
        plan.incomplete("git cannot search")
        return []
    monkeypatch.setattr(pc, "CHECKS", (entry("half", half, severity="WARNING"),))
    files = tree([{}])
    folder = write(root / "plans" / "Ledger", files)
    call = ["--plan", str(folder), "--bodies-dir", str(root / "docs")]

    def states():
        return [json.loads(line)["state"] for line in (root / "docs" / "QZX-outcomes.jsonl").read_text(encoding="utf-8").splitlines()]
    works.append(1)
    (row,) = run(folder, root.parent)
    assert pc.main(call) == 1
    works.clear()
    assert pc.main(call) == 0 and states() == ["open"]
    write(folder, _answered(files, {"ask": hit_id(row), "answer": "dismiss", "reason": "A sample"}))
    capsys.readouterr()
    assert pc.main(call) == 0 and "no hit of this call" not in capsys.readouterr().out
    works.append(1)
    assert pc.main(call) == 0 and states() == ["open", "dismissed"]


def test_the_score_names_its_folder_or_reads_the_config(root):
    held = root / "planwise" / "Plans" / "Plan-Build" / "Ledger"
    line = {"id": "todo:0123456789ab", "check": "todo", "session": "", "field": "", "state": "fixed", "reason": "", "hash": ""}
    write(held, {"QZX-outcomes.jsonl": json.dumps(line) + "\n"})
    code, out, _err = command("--score", "--plans", held.parent.parent, cwd=root)
    assert code == 0 and out.splitlines()[0] == "files=1 checks=1" and "SCORE: todo right=1 wrong=0" in out
    code, _out, err = command("--score", cwd=root)
    assert code == 2 and "--plans" in err
    write(root / "planwise", {"config.yaml": "project:\n  name: Orchard\n  plans_dir: Plans\n"})
    assert command("--score", cwd=root)[1] == out


# --- item-cover ---

def _bound(files, *tasks, kind="guardrail"):
    """The same plan with one item for these tasks in each fields copy."""
    for name, text in files.items():
        if name.endswith("-Fields.json"):
            data = json.loads(text)
            data["plan"]["items"] = [{"id": "G2", "kind": kind, "statement": "No row is lost.", "tasks": list(tasks)}]
            files[name] = json.dumps(data, indent=1)
    return files


@pytest.mark.parametrize("moment", pc.MOMENTS)
def test_an_item_that_its_task_does_not_prove_is_an_error_at_each_moment(root, moment):
    files = _bound(tree([{"criteria": [gate(COUNT)]}], [{"criteria": [gate(COUNT)]}]), "QZX-S01-02-01")
    row = one(run(files, root, "item-cover", at=moment), "ERROR", "QZX-S01-02-01: no criterion of this task covers G2, a guardrail")
    assert row["session"] == "S01-02" and row["field"] == "task[0]" and row["file"].endswith("QZX-S01-02-Fields.json")
    assert run(files, root, "item-cover", at=moment, sessions=["S01-01"]) == []
    proven = _bound(tree([{"criteria": [gate(COUNT)]}], [{"criteria": [{**gate(COUNT), "covers": ["G2"]}]}]), "QZX-S01-02-01")
    assert run(proven, root, "item-cover", at=moment) == []


def test_the_check_and_the_build_find_the_same_fault():
    import plan_cover_rules
    source = Path(plan_cover_rules.__file__).read_text(encoding="utf-8")
    assert source.count("in uncovered(") == 1 and "import uncovered" in SCRIPT.read_text(encoding="utf-8")


# --- lost-part ---

def _handed(part, **more):
    """A task that writes a table, and one of the next session that reads a part of it."""
    holds = [{"name": name, "kind": "column", "from": "step 1"} for name in ("Id", "State")]
    writer = {"outputs": [{"path": "docs/rows.md", "action": "create", "adds_bytes": 40, "holds": holds, **more}], "steps": [{"text": "Write the rows."}]}
    return tree([writer], [{"steps": [{"text": "Count the rows.", "reads": [{"path": "docs/rows.md", "for": "The rows", **({"part": part} if part else {})}]}]}])


@pytest.mark.parametrize("moment", ["lint", "build", "dispatch"])
def test_a_read_that_no_producer_promises_is_an_error_on_a_built_plan(root, moment):
    row = one(run(_handed("Owner"), root, "lost-part", at=moment), "ERROR", "'part' names Owner", "promises `Id`, `State`")
    assert row["session"] == "S01-02" and row["field"] == "task[0].steps[0].reads[0]" and row["file"].endswith("QZX-S01-02-Fields.json")
    assert run(_handed("State"), root, "lost-part", at=moment) == []


def test_the_check_reports_a_missing_part_and_a_missing_if_absent(root):
    one(run(_handed(None), root, "lost-part"), "ERROR", "missing 'part'")
    one(run(_handed("Id", when="only when a row is new"), root, "lost-part"), "ERROR", "missing 'if_absent'")


def test_a_fault_outside_a_session_names_the_whole_field(root):
    files = tree([{}], facts=[{"id": "form", "kind": "value", "value": 1, "from": "convention: docs/guide.md ## Form"}])
    (root / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    row = one(run(files, root, "lost-part"), "ERROR", "'from' names ## Form")
    assert row["session"] == "" and row["field"] == "plan.facts[0]"


# --- growth-cap ---

def _long(tokens):
    text = "# Plan\n\n## Rows\n\nA row.\n\n## Keys\n\n"
    return text + "x" * (round(tokens * 2.6) - len(text))


@pytest.mark.parametrize(("tokens", "level"), [(20_800, None), (24_000, "warn"), (26_000, "hard")])
def test_a_built_plan_file_over_its_limit_is_reported_with_its_largest_section(root, tokens, level):
    files = {**tree([{}]), "QZX-Master-Plan.md": _long(tokens)}
    found = run(files, root, "growth-cap")
    if level:
        row = one(found, "WARNING" if level == "warn" else "ERROR", f"{level}: ", f"{tokens:,} tokens", "`## Keys`")
        assert (row["file"], row["session"]) == ("QZX-Master-Plan.md", "")
    else:
        assert found == []


def test_a_long_file_of_a_session_names_the_session_and_an_output_is_no_plan_file(root):
    files, folder = tree([{}], [{}]), "Sprint-01-Ledger/Session-02-Rows"
    files[f"{folder}/QZX-S01-02-01-Sonnet-Task1.md"] = _long(24_000)
    files[f"{folder}/Outputs/QZX-S01-02-01-Report.md"] = _long(40_000)
    assert one(run(files, root, "growth-cap"), "WARNING", "warn: ")["session"] == "S01-02"
    assert run(files, root, "growth-cap", sessions=["S01-01"]) == []


@pytest.mark.parametrize(("adds", "level"), [(300, None), (9_000, "warn"), (30_000, "hard")])
def test_a_file_that_a_task_grows_over_its_limit_is_reported_on_a_built_plan(root, adds, level):
    (root / "docs" / "rows.md").write_text("x" * 52_000, encoding="utf-8")
    files = tree([{}], [{"outputs": [{"path": "docs/rows.md", "action": "edit", "adds_bytes": adds}]}])
    found = run(files, root, "growth-cap")
    if level:
        assert one(found, "ERROR", f"{level}: docs/rows.md")["field"] == "task[0].over_limit"
    else:
        assert found == []


def test_a_large_file_without_an_entry_is_reported_on_a_built_plan_too(root):
    (root / "docs" / "rows.md").write_text("x" * 60_000, encoding="utf-8")
    one(run(tree([{"steps": [{"text": "Read.", "reads": [{"path": "docs/rows.md", "for": "The rows"}]}]}]), root, "growth-cap"), "ERROR", "warn: docs/rows.md")


def test_the_list_holds_the_checks_of_each_script_once():
    names = [row["id"] for row in pc.CHECKS]
    assert {"doubles", "session-mode", "item-cover", "lost-part", "growth-cap", "hidden-spend", "hidden-write", "withheld-tool", "denied-command", "verify-callout",
            "loose-command"} <= set(names) and len(set(names)) == len(names)
    subjects = {subject.__name__ for subject in pc.SUBJECTS}
    assert subjects == {f"plan_{name}_checks" for name in (
        "wording", "value", "name", "foreign", "path", "citation", "open", "blind", "built", "code", "drift", "list", "design", "block")}
    assert {row["id"] for subject in pc.SUBJECTS for row in subject.CHECKS} <= set(names)


# --- verify-callout ---

UNPROVEN = "# Task\n\n**Task ID:** QZX-S01-01-01\n**Output:** `tools/rows.py`\n\n## Verification Commands\n\nNone.\n"


def _untested(*versions):
    """A plan with one session for each version. The task of each one writes a script and types no command."""
    files = {}
    for number, version in enumerate(versions, 1):
        own = tree(*([{"outputs": [{"path": "tools/rows.py", "action": "create"}]}] for _ in range(number)), version=version)
        files.update({name: UNPROVEN if name.endswith("Task1.md") else text for name, text in own.items() if f"Session-{number:02d}" in name})
        copy = f"Sprint-01-Ledger/Session-{number:02d}-Rows/QZX-S01-{number:02d}-Fields.json"
        if version == 2:  # the plan itself has no version, so a session of version 1 can stand beside it
            data = json.loads(files[copy])
            data["session"]["spec_version"] = data["plan"].pop("spec_version")
            files[copy] = json.dumps(data)
    return files


@pytest.mark.parametrize("moment", pc.MOMENTS)
def test_a_task_of_version_1_without_a_command_is_warned_at_three_moments(root, moment):
    found = run(_untested(1), root, at=moment)
    if moment not in ("lint", "build", "review"):
        assert found == []
        return
    assert [(row["check"], row["severity"], row["session"]) for row in found] == [("verify-callout", "WARNING", "S01-01")] * 2
    assert "Reviewer Check 035" in found[0]["message"] and "Reviewer Check 015" in found[1]["message"]
    assert {row["line"] for row in found} == {6}


def test_only_the_sessions_of_version_1_are_warned(root):
    notes = []
    assert {row["session"] for row in run(_untested(2, 1), root, "verify-callout", notes=notes)} == {"S01-02"}
    assert notes == ["1 session of version 1 left out: S01-02"]
    assert run(_untested(2, 1), root, "verify-callout", sessions=["S01-01"]) == []
    assert len(run(_untested(1, 1), root, "verify-callout", sessions=["S01-02"])) == 2
    assert run(_untested(2), root, "verify-callout") == []


def test_a_warning_on_an_old_plan_leaves_the_exit_code_at_0(root):
    folder = write(root / "plans" / "Old", _untested(1), "\r\n")
    in_memory, on_disk = run(_untested(1), root), run(folder, root)
    assert [{**row, "file": f"plans/Old/{row['file']}"} for row in in_memory] == on_disk and on_disk
    code, out, _err = command("--plan", folder, "--at", "lint", cwd=root)
    assert code == 0 and "WARNING verify-callout S01-01" in out and "plans/Old/" in out and "0 errors, 2 warnings" in out
    next(folder.rglob("*Task1.md")).write_bytes(b"\xff")
    code, out, _err = command("--plan", folder, "--at", "lint", cwd=root)
    assert code == 0 and "cannot be read" in out and "crashed" not in out


def test_a_plan_of_version_2_with_a_file_that_is_no_utf_8_is_refused_once(root):
    folder = write(root / "plans" / "New", {**tree([{}]), "QZX-Master-Plan.md": "x"})
    (folder / "QZX-Master-Plan.md").write_bytes(b"# Caf\xe9\n")
    with pytest.raises(pc.PlanError, match="QZX-Master-Plan.md cannot be read"):
        pc.run_checks(folder, project_root=root)
    code, out, err = command("--plan", folder, cwd=root)
    assert code == 2 and "QZX-Master-Plan.md cannot be read" in err and "crashed" not in out + err


def test_a_command_over_a_list_and_the_same_command_with_its_files_run_one_command(root):
    files = {"id": "files", "kind": "set", "value": ["docs/ledger.md", "docs/notes.md"], "from": "assumption"}
    typed = fact("typed", "cat docs/ledger.md docs/notes.md | wc -l")
    told = one(run(tree([{}], facts=[files, typed, fact("listed", "cat {fact:files} | wc -l")]), root, "doubles"), "ERROR", "the fact typed, the fact listed run one command")
    assert told["command"] == "cat {fact:files} | wc -l"
    assert run(tree([{}], facts=[{**files, "value": ["docs/ledger.md"]}, typed, fact("listed", "cat {fact:files} | wc -l")]), root, "doubles") == []


def test_two_gates_over_the_files_of_a_list_share_their_exemption(root):
    files = {"id": "files", "kind": "set", "value": ["docs/ledger.md", "docs/notes.md"], "from": "assumption"}
    for path in ("docs/notes.md", "{fact:files}"):
        found = run(tree([{"criteria": [gate(f"python tools/check.py {path}", "The ledger holds no table.")]}, {"criteria": [gate("python tools/check.py docs/notes.md")]}],
                         facts=[files]), root)
        assert [row for row in found if "The ledger holds no table." in row["message"]]


# --- loose-command ---

GEN = "python tools/gen.py --check"
TASK_1 = "Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-01-Sonnet-Task1.md"


def _says(text, **more):
    """A plan with one step of this text."""
    step = {"text": text, **more.pop("step", {})}
    return tree([{"steps": [step], **more}])


def _filed(text, **more):
    """A plan whose task file holds this text."""
    return {**_says("Write the rows.", **more), TASK_1: text}


@pytest.mark.parametrize("moment", ["lint", "build", "review"])
def test_a_command_that_only_a_step_text_holds_is_warned_at_three_moments(root, moment):
    row = one(run(_says(f"Write the rows. Then run `{GEN}`."), root, "loose-command", at=moment), "WARNING", GEN, "QZX-S01-01-01", "`runs`")
    assert (row["command"], row["field"], row["session"]) == (GEN, "task[0].steps[0].text", "S01-01") and row["file"].endswith("Fields.json")
    assert run(_says(f"Run `{GEN}`."), root, "loose-command", at="dispatch") == []


@pytest.mark.parametrize("more", [
    {"step": {"runs": [{"command": "python  tools/gen.py   --check"}]}}, {"criteria": [gate(GEN)]},
    {"step": {"runs": [{"command": f"cd docs && {GEN}"}]}}, {"step": {"runs": [{"command": f"ls docs\n{GEN}\n"}]}},
    {"step": {"runs": [{"command": "python tools/gen.py \\\n  --check"}]}},
    {"claims": [claim("The rows stand.", command=GEN)], "criteria": [{"id": "C1", "text": "x", "checks": [{"expect": ["{claim:K1}"]}]}]}])
def test_a_command_that_a_run_or_a_check_holds_is_no_loose_one(root, more):
    assert run(_says(f"Run `{GEN}`.", **more), root, "loose-command") == []


@pytest.mark.parametrize("text", [
    "Run `python`.", "Read `docs/rows.md`.", "Read `docs/my rows.md`.", "All tests pass: `all tests pass`.", "Python runs " + GEN, "", "Type ``a `b` c``."])
def test_a_program_alone_a_path_and_a_plain_text_are_no_command(root, text):
    assert run(_says(text), root, "loose-command") == []


@pytest.mark.parametrize("text", [
    f"Run this:\n\n```bash\n# the rows\n$ {GEN}\n```\n", "Run `python tools/gen.py\n--check` now.", f"Run ``{GEN}``.",
    "Run this:\n\n```\npython tools/gen.py \\\n  --check\n```", f"- Run\n  `{GEN}`"])
def test_a_fence_and_a_span_over_two_lines_are_read(root, text):
    assert one(run(_says(text), root, "loose-command"), "WARNING")["command"] == GEN


def test_a_command_is_held_by_its_own_task_only(root):
    files = tree([{"steps": [{"text": f"Run `{GEN}`."}]}, {"steps": [{"text": "Go.", "runs": [{"command": GEN}]}]}])
    assert one(run(files, root, "loose-command"), "WARNING")["field"] == "task[0].steps[0].text"


def test_one_command_in_several_places_is_one_finding(root):
    files = {**_says(f"Run `{GEN}`, and `python tools/gen.py  --check` again."), TASK_1: f"# Task: Rows\n\n## Notes for Agent\n\nRun `{GEN}`.\n"}
    one(run(files, root, "loose-command"), "WARNING")


def test_the_line_of_a_command_in_the_task_file_is_told(root):
    row = one(run(_filed(f"# Task: Rows\n\n## Notes for Agent\n\nFirst\nrun `{GEN}`.\n"), root, "loose-command"), "WARNING", GEN)
    assert (row["file"], row["line"], row["field"], row["session"]) == (TASK_1, 6, "", "S01-01")


@pytest.mark.parametrize("text", [
    f"## Verification Commands\n\n`{GEN}`\n", f"## Success Criteria <!-- REQUIRED -->\n\n- [ ] `{GEN}` ends\n",
    f"## Notes\n\n<!-- from: links -->\n`{GEN}`\n<!-- /from: links -->\n", f"## Notes\n\n<!-- run\n`{GEN}` -->\n", f"## Expected Output\n\n```\n`{GEN}`\n{GEN}\n```\n",
    f"## Steps\n\n<!-- from: steps -->\nRun `{GEN}` first.\n\n1. Write.\n   - **Runs:** `{GEN}`\n     - `{GEN}`\n<!-- /from: steps -->\n",
    f"<!-- from: checks -->\n> ```\n> {GEN}\n> # sweep 1 · runner\n> ```\n<!-- /from: checks -->\n\n## Notes\n\n`{GEN}`\n"])
def test_what_the_build_writes_and_the_two_sections_are_not_read(root, text):
    assert run(_filed(f"# Task: Rows\n\n{text}"), root, "loose-command") == []


def test_a_body_text_of_a_step_is_read(root):
    steps = f"<!-- from: steps -->\n1. Write.\n   - **Performs:** D1\n\n   Then run:\n\n   ```\n   {GEN}\n   ```\n<!-- /from: steps -->\n"
    assert one(run(_filed(f"# Task: Rows\n\n## Execution Steps\n\n{steps}"), root, "loose-command"), "WARNING", GEN)["line"] == 12


def test_a_cited_fact_reads_alike_in_the_text_and_in_the_run(root):
    facts = [{"id": "tool", "kind": "path", "value": "tools/gen.py"}]
    files = tree([{"steps": [{"text": "Run `python {fact:tool} --check`.", "runs": [{"command": GEN}]}]}], facts=facts)
    assert run(files, root, "loose-command") == []


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_folder_gives_the_loose_commands_of_the_tree(root, newline):
    files = {**_filed(f"# Task: Rows\n\n## Notes for Agent\n\nRun `{GEN}`.\n"), "Sprint-01-Ledger/Session-02-Old/QZX-S01-02-01-Sonnet-Old.md": f"Run `{GEN}`.\n"}
    del files["Sprint-01-Ledger/Session-02-Old/QZX-S01-02-01-Sonnet-Old.md"]
    folder = write(root / "Plans" / "Ledger", files, newline)
    inside, outside = (one(run(given, root, "loose-command"), "WARNING") for given in (files, folder))
    assert (inside["line"], inside["message"]) == (outside["line"], outside["message"]) and outside["file"] == f"Plans/Ledger/{TASK_1}"


@pytest.mark.parametrize("task", [
    {"steps": "x"}, {"steps": [{"text": 4}, 7]}, {"steps": [7, {"text": f"`{GEN}`"}]}, {"steps": [{"text": f"`{GEN}`", "runs": {"command": 3}}], "criteria": 5, "claims": [2]}])
def test_a_wrong_type_ends_in_no_crash(root, task):
    assert not [row for row in run(tree([task]), root, "loose-command") if "crashed" in row["message"]]


def test_the_built_sample_draws_no_loose_command(tmp_path):
    from test_typed_surfaces import _build
    built = _build(tmp_path)
    assert run(built / "planwise" / "Plans" / "OrchardLedger", built, "loose-command") == []


def test_an_open_hit_of_a_code_block_does_not_turn_fixed_when_its_task_starts(root):
    from plan_sample_runs import check_failures
    held = next(row for subject in pc.SUBJECTS for row in subject.CHECKS if row["id"] == "text-code")
    assert check_failures(held) == []
    folder = write(root / "planwise" / "Plans" / "One", held["bad"]["tree"])
    write(root, {"planwise/config.yaml": "project:\n  name: Orchard\n  plans_dir: Plans\n"})
    states = []
    for status in ("PENDING", "IN_PROGRESS"):
        write(folder / pc.SAMPLE_FOLDER, {"ABC-S01-01-Recovery.md": f"# State\n\n## Step Completion Status\n\n| Step | Task | Status |\n|---|---|---|\n| 1 | One | {status} |\n"})
        ran = {}
        found = run(folder, root, checks=(held,), ran=ran)
        pc.settle(found, [], ran=ran, sessions=None, bodies_dir=root / "docs", abbrev="ABC")
        states.append((len(found) > 0, ran["text-code"], {json.loads(line)["state"] for line in (root / "docs" / "ABC-outcomes.jsonl").read_text(encoding="utf-8").splitlines()}))
    assert states == [(True, set(), {"open"}), (False, {"S01-01"}, {"open"})]


def test_a_list_for_ran_is_refused(root):
    """A list would stay empty, and then `settle` closes nothing without a word."""
    with pytest.raises(TypeError, match="dict"):
        pc.run_checks(tree([{}]), project_root=root, ran=[])
