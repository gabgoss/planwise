"""Tests for the `add-sessions` command of scripts/plan_build.py.

The built plan comes from a real `build` of a one-session spec. The added session is the
second session of the sample spec, with its bodies file from the same bodies producer.
"""

import copy
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_add_sessions
import plan_build as pb
import plan_checks
import plan_owed
import plan_typed_build as typed_build
import scaffold_depends as sd
import scaffold_plan as sp
from test_plan_build import (
    GATE_LINE_RE,
    META,
    Build,
    bodies_set,
    index_of,
    make_spec,
    meta_build,
    meta_spec,
)
from test_plan_fields import _git
from test_render_rows import make_meta
from test_script_fill_session_docs import KEYS_HEAD, plan_bodies, two_sprint_spec
from test_typed_build import (
    ANSWERS,
    COPIES,
    RECORD,
    SIGNOFF,
    Plan,
    built_line,
    late_session,
    lints,
)

MASTER = "QZX-Master-Plan.md"
SPRINT = "Sprint-01-LedgerCore/QZX-S01-Sprint-Plan.md"
NEW_FOLDER = "Sprint-01-LedgerCore/Session-02-WritePath"
NEW_BODIES = "QZX-bodies-S01-02.md"
HAND_EDIT = b"\nA line the author added by hand.\n"
RENDERED_PLAN_DOCS = ("MASTER", "S01")  # the Master Plan and the Sprint Plan of the added session


def one_session_spec():
    spec = make_spec()
    spec["sprints"][0]["sessions"] = spec["sprints"][0]["sessions"][:1]
    return spec


class Grown:
    """A built one-session plan, a hand edit in two plan files, and a spec that gained a second session."""

    def __init__(self, tmp_path, capsys):
        every = bodies_set(index_of(tmp_path, make_spec()))
        first = {name: text for name, text in every.items() if name != NEW_BODIES}
        first["QZX-bodies-plan.md"] = bodies_set(index_of(tmp_path, one_session_spec()))["QZX-bodies-plan.md"]
        self.build = Build(tmp_path, capsys, first, one_session_spec())
        code, out = self.build.run()
        assert code in (0, 1), out
        self.edited = {}
        for rel in (SPRINT, MASTER):
            target = self.build.out / rel
            target.write_bytes(target.read_bytes() + HAND_EDIT)
            self.edited[rel] = target.read_bytes()
        self.build.spec.write_text(json.dumps(make_spec()), encoding="utf-8")
        (self.build.bodies / "QZX-bodies-plan.md").write_bytes(every["QZX-bodies-plan.md"].encode("utf-8"))
        (self.build.bodies / NEW_BODIES).write_bytes(every[NEW_BODIES].encode("utf-8"))

    def argv(self, *sessions):
        flags = [part for s in sessions for part in ("--session", s)]
        return ["add-sessions", "--spec", str(self.build.spec), "--bodies-dir", str(self.build.bodies),
                "--out", str(self.build.out), "--config", str(self.build.config), "--skip-index", *flags]

    def run(self, *sessions):
        code = pb.main(self.argv(*sessions))
        return code, self.build.capsys.readouterr().out

    def tree(self):
        return {p.relative_to(self.build.out).as_posix(): p.read_bytes()
                for p in self.build.out.rglob("*") if p.is_file()}

    def manifest(self):
        return json.loads(self.build.manifest.read_text(encoding="utf-8"))["files"]


@pytest.fixture
def grown(tmp_path, capsys):
    return Grown(tmp_path, capsys)


def test_add_sessions_writes_the_new_session_and_changes_no_existing_file(grown):
    before, hashes = grown.tree(), grown.manifest()
    code, out = grown.run("S01-02")
    assert code in (0, 1), out
    after = grown.tree()
    added = sorted(set(after) - set(before))
    assert added and all(rel.startswith(f"{NEW_FOLDER}/") for rel in added), added
    assert f"{NEW_FOLDER}/Outputs/.gitkeep" in added
    assert {rel: after[rel] for rel in before} == before
    assert {rel: after[rel] for rel in grown.edited} == grown.edited
    assert f"added {len(added)} files to " in out
    assert "the status reads READY_TO_EXECUTE" not in out, out  # no dependencies finding, so no status NOTE
    assert [name for name, *_ in GATE_LINE_RE.findall(out)] == list(pb.GATES)
    assert re.search(r"^outside=\d+$", out, re.MULTILINE), out
    assert set(grown.manifest()) == set(hashes) | set(added)


def test_add_sessions_prints_the_plan_rows(grown):
    _code, out = grown.run("S01-02")
    rows = [line for line in out.splitlines() if line.startswith("ADD-ROW: ")]
    assert any(line.startswith(f"ADD-ROW: {SPRINT}: | 2 | QZX-S01-02 | WritePath |") for line in rows), rows
    assert any(line.startswith(f"ADD-ROW: {SPRINT}: ### Session 02: WritePath (QZX-S01-02)") for line in rows), rows
    assert any(line.startswith(f"ADD-ROW: {MASTER}: | Sprint-01 | Session-02-WritePath |") for line in rows), rows
    assert not any("S01-01" in line or "Session-01-" in line for line in rows), rows
    assert "SESSIONS: sprint=2 plan=2" in out.splitlines()


def set_columns(path, heading, columns):
    """Give the first table below `heading` these columns, and return the header it had. A new column holds `x`."""
    lines = path.read_text(encoding="utf-8").split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith(heading))
    start = next(i for i in range(start, len(lines)) if lines[i].startswith("|"))
    end = next(i for i in range(start, len(lines)) if not lines[i].startswith("|"))
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[start:end]]
    old = rows[0]
    for i, row in enumerate(rows):
        cells = dict(zip(old, row, strict=True))
        new = columns if i == 0 else [cells.get(name, "---" if i == 1 else "x") for name in columns]
        lines[start + i] = f"| {' | '.join(new)} |"
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return old


def added_rows(out, rel, start):
    lead = f"ADD-ROW: {rel}: "
    return [[cell.strip() for cell in line.removeprefix(lead).strip("|").split("|")]
            for line in out.splitlines() if line.startswith(f"{lead}{start}")]


def test_a_printed_row_takes_the_columns_of_the_table_on_disk(grown):
    sprint, master = grown.build.out / SPRINT, grown.build.out / MASTER
    older = ["Path", "Task", "Role", "KiB", "~Tokens"]
    header = set_columns(sprint, "## Write-Set", older)
    assert set(older) < set(header)
    sessions = set_columns(sprint, "## Sessions", ["Name", "Session", "Owner"])
    assert {"Name", "Session"} < set(sessions)
    tracking = set_columns(master, "## Session Completion Tracking", ["Sprint", "Session", "Status"])
    assert {"Sprint", "Session", "Status"} < set(tracking)
    _code, out = grown.run("S01-02")
    rows = added_rows(out, SPRINT, "| `")
    assert rows and {len(row) for row in rows} == {5}, out
    assert all(re.fullmatch(r"[\d.]+", row[3]) and re.fullmatch(r"~[\d.]+K", row[4]) for row in rows), rows
    # This table lacks the `ID` column, the one that names the session, and its row still prints.
    assert added_rows(out, SPRINT, "| WritePath") == [["WritePath", "2", "n/a"]]
    assert [row[:2] for row in added_rows(out, MASTER, "| Sprint-01")] == [["Sprint-01", "Session-02-WritePath"]]
    assert {len(row) for row in added_rows(out, MASTER, "| Sprint-01")} == {3}


def test_a_printed_row_stays_whole_beside_the_same_header(grown):
    _code, out = grown.run("S01-02")
    rows = added_rows(out, SPRINT, "| `")
    assert rows and {len(row) for row in rows} == {8}, out


def test_a_moved_row_keeps_a_pipe_in_its_cell_and_reads_no_table_in_a_fence():
    text = "## A <!-- REQUIRED -->\n\n| N | Old | T |\n|---|---|---|\n| 1 | o | `a \\| b` |\n"
    held = "```\n## A\n| N |\n```\n## A\n\n| Other |\n|---|\n\n| T | n |\r\n|---|---|\r\n"
    assert plan_add_sessions.rows_as_held(text, held)[4] == "| `a \\| b` | 1 |"
    assert plan_add_sessions.rows_as_held(text, "## B\n\n| T | N |\n") == text.splitlines()


def test_a_later_build_still_sees_the_hand_edits(grown):
    hashes = grown.manifest()
    grown.run("S01-02")
    assert {rel: grown.manifest()[rel] for rel in hashes} == hashes
    code, out = grown.build.run()
    assert code == 2, out
    changed = [line.removeprefix("CHANGED: ") for line in out.splitlines() if line.startswith("CHANGED: ")]
    assert sorted(changed) == sorted(grown.edited), out


def test_an_existing_file_a_gate_rewrites_gets_its_bytes_put_back(grown, tmp_path):
    source = tmp_path / "src" / "orchard" / "parse.py"  # a Write-Set row of the built Sprint Plan, now on disk
    source.parent.mkdir(parents=True)
    source.write_bytes(b"x = 1\n" * 900)
    _code, out = grown.run("S01-02")
    assert f"KEPT: {SPRINT}: " in out, out
    assert {rel: grown.tree()[rel] for rel in grown.edited} == grown.edited


def test_a_meta_plan_adds_under_its_meta_folder(tmp_path, capsys):
    full = meta_spec()
    one = meta_spec()
    one["sprints"][0]["sessions"] = one["sprints"][0]["sessions"][:1]
    every = bodies_set(index_of(tmp_path, full))
    first = dict(every)
    del first[NEW_BODIES]
    first["QZX-bodies-plan.md"] = bodies_set(index_of(tmp_path, one))["QZX-bodies-plan.md"]
    build = meta_build(tmp_path, capsys, one, first)
    code, out = build.run()
    assert code in (0, 1), out
    before = {p: p.read_bytes() for p in build.root.rglob("*") if p.is_file()}
    build.spec.write_text(json.dumps(full), encoding="utf-8")
    for name, text in every.items():
        (build.bodies / name.replace("QZX-", f"{META}-")).write_bytes(text.encode("utf-8"))
    code = pb.main(["add-sessions", "--spec", str(build.spec), "--bodies-dir", str(build.bodies), "--out",
                    str(build.out), "--config", str(build.config), "--skip-index", "--session", "S01-02"])
    out = capsys.readouterr().out
    assert code in (0, 1), out
    assert {p: p.read_bytes() for p in before} == before
    assert list((build.root / "Sprint-01-X" / "Session-02-WritePath").glob(f"{META}-S01-02-01-*.md"))
    assert f"ADD-ROW: {META}-META-Master-Plan.md: | Sprint-01 | Session-02-WritePath |" in out, out


def test_the_new_sessions_detail_block_is_printed_whole(grown):
    _code, out = grown.run("S01-02")
    block = [line.removeprefix(f"BLOCK: {SPRINT}: ") for line in out.splitlines() if line.startswith("BLOCK: ")]
    assert block[0].startswith("### Session 02: WritePath (QZX-S01-02) <!-- "), block
    assert "**Objective:** Write the ledger" in block
    assert any(line.startswith("| 2 | VerifyRows") for line in block), block
    assert "**Key Requirements:**" in block
    assert not any("Session 01" in line or line == "---" for line in block), block


def test_a_session_the_plan_holds_under_another_name_is_refused(grown):
    grown.run("S01-02")
    spec = make_spec()
    spec["sprints"][0]["sessions"][1]["name"] = "StorePath"
    grown.build.spec.write_text(json.dumps(spec), encoding="utf-8")
    before = grown.tree()
    code, out = grown.run("S01-02")
    assert code == 2, out
    assert "REFUSED: session S01-02 is already in the plan under " in out, out
    assert grown.tree() == before


def test_a_spec_that_renames_a_built_session_is_refused(grown):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["name"] = "LoadPath"
    grown.build.spec.write_text(json.dumps(spec), encoding="utf-8")
    before = grown.tree()
    code, out = grown.run("S01-02")
    assert code == 2, out
    assert "MOVED: Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-Orchestration.md" in out.splitlines()
    assert "REFUSED: the spec renames, renumbers or drops 1 built session(s). Fix: " in out
    assert grown.tree() == before


def test_a_lint_error_in_the_plan_bodies_refuses(grown):
    path = grown.build.bodies / "QZX-bodies-plan.md"
    path.write_bytes(path.read_bytes() + b"\n<!-- doc: S09 -->\n\n<!-- fill: Nothing -->\n\nText.\n")
    before = grown.tree()
    code, out = grown.run("S01-02")
    assert code == 2, out
    assert "LINT: doc=S09 " in out and "REFUSED: " in out, out
    assert grown.tree() == before


def test_a_printed_row_with_no_body_is_reported(grown):
    path = grown.build.bodies / "QZX-bodies-plan.md"
    text = path.read_text(encoding="utf-8").replace("<!-- fill: Requirement 1 -->", f"<!-- section: {FIRST_DETAIL} -->")
    path.write_bytes(text.encode("utf-8"))  # only the first block keeps its body, so the new block holds the marker
    code, out = grown.run("S01-02")
    assert code == 1, out
    assert "NOTE: 1 printed line(s) still hold a FILL marker." in out, out


FIRST_DETAIL = "### Session 01: ReadPath (QZX-S01-01)"


def test_an_indexed_plan_fill_whose_count_grows_with_the_added_session_refuses(grown):
    path = grown.build.bodies / "QZX-bodies-plan.md"
    text = path.read_text(encoding="utf-8").replace("<!-- fill: Requirement 1", "<!-- fill: Requirement 1 [1]")
    path.write_bytes(text.encode("utf-8"))
    before = grown.tree()
    code, out = grown.run("S01-02")
    assert code == 2, out
    shift = ("LINT: doc=S01 key=fill: Requirement 1 [1]: the marker count changed from 1 at the last build to 2, so "
             "occurrence 1 may name another place. Fix: rewrite the fill as a section body, or as a bare fill when "
             "every occurrence takes the same text.")
    assert [ln for ln in out.splitlines() if ln.startswith("LINT: ")] == [shift], out
    assert grown.tree() == before


def test_a_cited_warn_file_keeps_the_scan_finding(grown, tmp_path):
    grown.build.config.write_text("plans: plans\ncontext:\n  token_saver: true\n", encoding="utf-8")  # scan on
    cited = tmp_path / "src" / "orchard" / "ledger.py"  # the Required Context of every task
    cited.parent.mkdir(parents=True)
    cited.write_bytes(b"x = 1  # a line of the ledger\n" * 6000)
    code, out = grown.run("S01-02")
    assert code == 1, out
    assert re.search(r"^gate=scan status=finding ", out, re.MULTILINE), out


def test_add_sessions_updates_the_recorded_plan_size(grown):
    before = pb.read_plan_size(grown.build.manifest)
    _code, out = grown.run("S01-02")
    after = pb.read_plan_size(grown.build.manifest)
    assert (before["sessions"], before["route"]) == (1, "inline"), out
    assert (after["sessions"], after["route"]) == (2, "workflow"), out
    assert after["tasks"] > before["tasks"]


def test_a_manifest_with_no_marker_record_gains_none(grown):
    data = json.loads(grown.build.manifest.read_text(encoding="utf-8"))
    del data["markers"]
    grown.build.manifest.write_text(json.dumps(data), encoding="utf-8")
    _code, out = grown.run("S01-02")
    assert "markers" not in json.loads(grown.build.manifest.read_text(encoding="utf-8")), out


def test_add_sessions_keeps_the_recorded_counts_and_writes_counts_for_the_added_documents(grown, tmp_path):
    before = json.loads(grown.build.manifest.read_text(encoding="utf-8"))["markers"]
    assert before and all(isinstance(names, dict) for names in before.values())  # the build wrote counts
    code, out = grown.run("S01-02")
    assert code in (0, 1), out
    after = json.loads(grown.build.manifest.read_text(encoding="utf-8"))["markers"]
    untouched = [doc for doc in before if doc not in RENDERED_PLAN_DOCS]  # add-sessions re-renders the plan docs
    assert {doc: after[doc] for doc in untouched} == {doc: before[doc] for doc in untouched}, out
    added = set(after) - set(before)
    assert added and {pb.session_of(doc) for doc in added} == {"S01-02"}, out
    index = index_of(tmp_path, make_spec())
    for doc in added:
        names = [m[0] for m in index[doc]["markers"]]
        assert after[doc] == {name: names.count(name) for name in sorted(set(names))}, doc


def test_add_sessions_writes_the_current_counts_of_the_plan_docs_it_re_renders(grown, tmp_path):
    before = json.loads(grown.build.manifest.read_text(encoding="utf-8"))["markers"]
    index = index_of(tmp_path, make_spec())
    current = {doc: {name: [m[0] for m in index[doc]["markers"]].count(name)
                     for name in sorted({m[0] for m in index[doc]["markers"]})} for doc in RENDERED_PLAN_DOCS}
    assert before["S01"] != current["S01"]  # the added session grows the Sprint Plan's markers
    code, out = grown.run("S01-02")
    assert code in (0, 1), out
    after = json.loads(grown.build.manifest.read_text(encoding="utf-8"))["markers"]
    assert {doc: after[doc] for doc in RENDERED_PLAN_DOCS} == current, out


def test_the_gate_lines_that_name_no_new_file_are_counted_unless_the_gate_could_not_run():
    files = ["a/b/QZX-S01-02-01-Sonnet-WriteRows.md"]
    report = [
        ("estimates", "finding", "failed=1", ["session=S01-02 exit=0: ERROR: no config",
                                              "session=S01-02 exit=0: Sprint Plan: session row"]),
        ("deviations", "finding", "A=0 B=0 C=0", ["cannot grade the tree: PlanReadError: bad bytes"]),
        ("headings", "finding", "h2=1 stray=1", ["old/File.md: ## Extra"]),
        ("pre-edit", "finding", "error=2 warning=0", ["old/Task.md:9: Check 66 ERROR: measures 1",
                                                      f"{files[0]}:9: Check 66 ERROR: measures 1"]),
        ("scan", "finding", "exit=1", ["src/orchard/ledger.py  (Warn/size)"]),
    ]
    kept, outside = plan_add_sessions.only_new(report, files)
    assert outside == 3
    assert [(name, status, len(details)) for name, status, _figures, details in kept] == [
        ("estimates", "finding", 1), ("deviations", "finding", 1), ("headings", "ok", 0),
        ("pre-edit", "finding", 1), ("scan", "finding", 1)]


def test_an_alias_line_about_an_old_file_is_cut_and_the_gate_reads_ok():
    files = ["a/b/QZX-S01-02-01-Sonnet-WriteRows.md"]
    lines = ["old/Task.md:9: A path starts with an alias that no shell expands"]
    kept, outside = plan_add_sessions.only_new([("aliases", "finding", "aliases=1", lines)], files)
    assert (outside, kept[0][1], kept[0][3]) == (1, "ok", [])


def test_a_pre_edit_warning_on_a_new_file_is_kept_and_reads_ok():
    files = ["a/b/QZX-S01-02-01-Sonnet-WriteRows.md"]
    lines = [f"{files[0]}:9: Check 66 WARNING: measures 1", "old/Task.md:9: Check 66 ERROR: measures 1"]
    kept, outside = plan_add_sessions.only_new([("pre-edit", "finding", "error=1 warning=1", lines)], files)
    assert (outside, kept[0][1], kept[0][3]) == (1, "ok", lines[:1])


@pytest.mark.parametrize("on_new,status", [(True, "finding"), (False, "ok")])
def test_a_dependencies_error_is_a_finding_only_when_it_names_a_new_file(on_new, status):
    files = ["a/b/QZX-S01-02-01-Sonnet-WriteRows.md"]
    lines = [f"{files[0] if on_new else 'old/Task.md'}:9: Check 60 ERROR: no entry"]
    report = [("dependencies", "finding", "error=1 warning=0", lines)]
    kept, outside = plan_add_sessions.only_new(report, files)
    assert (outside, kept[0][1], kept[0][3]) == ((0, status, lines) if on_new else (1, status, []))


def test_add_sessions_keeps_the_dependencies_error_on_a_built_task_that_reads_an_added_output(tmp_path, capsys):
    full = make_spec()
    full["sprints"][0]["sessions"][1]["tasks"][0]["required_context"].append(
        {"priority": 2, "path": "src/orchard/parse.py", "kib": 4.0, "tokens_k": 1.5, "purpose": "the parser"})
    later = copy.deepcopy(full)
    later["sprints"][0]["sessions"] = later["sprints"][0]["sessions"][1:]
    every = bodies_set(index_of(tmp_path, full))
    first = {name: text for name, text in every.items() if name != "QZX-bodies-S01-01.md"}
    first["QZX-bodies-plan.md"] = bodies_set(index_of(tmp_path, later))["QZX-bodies-plan.md"]
    build = Build(tmp_path, capsys, first, later)
    code, out = build.run()
    assert code == 0, out
    build.spec.write_text(json.dumps(full), encoding="utf-8")
    for name in ("QZX-bodies-plan.md", "QZX-bodies-S01-01.md"):
        (build.bodies / name).write_bytes(every[name].encode("utf-8"))
    code = pb.main(["add-sessions", "--spec", str(build.spec), "--bodies-dir", str(build.bodies), "--out", str(build.out),
                    "--config", str(build.config), "--skip-index", "--session", "S01-01"])
    out = build.capsys.readouterr().out
    assert re.search(r"^gate=dependencies status=finding ", out, re.MULTILINE), out
    assert re.search(r"QZX-S01-02-01-[^\n]*: Check 60 ERROR: [^\n]*task QZX-S01-01-01 ", out), out
    assert re.search(rf"^NOTE: {MASTER}: the status reads READY_TO_EXECUTE", out, re.MULTILINE), out
    assert code == 1, out


@pytest.mark.parametrize("found, named", [({"checks"}, "checks"), ({"dependencies", "checks"}, "dependencies and checks"), ({"estimates"}, None)])
def test_a_finding_of_the_checks_names_the_status_to_change_too(tmp_path, found, named):
    (tmp_path / MASTER).write_text("**Status:** READY_TO_EXECUTE\n", encoding="utf-8")
    report = [(name, "finding" if name in found else "ok", "", []) for name in ("dependencies", "checks", "estimates")]
    told = plan_add_sessions.status_notes(report, tmp_path, [MASTER])
    assert len(told) == bool(named) and all(f"until the {named} finding is fixed." in line for line in told)


def test_a_second_run_refuses_with_exists_and_writes_nothing(grown):
    grown.run("S01-02")
    before, manifest = grown.tree(), grown.build.manifest.read_bytes()
    code, out = grown.run("S01-02")
    assert code == 2
    assert f"EXISTS: {NEW_FOLDER}/Outputs/.gitkeep" in out.splitlines()
    assert "REFUSED: " in out and " Fix: " in out
    assert (grown.tree(), grown.build.manifest.read_bytes()) == (before, manifest)


def test_an_unknown_session_is_refused(grown):
    before = grown.tree()
    code, out = grown.run("S01-02", "S01-09")
    assert code == 2
    assert "REFUSED: session S01-09 is not in the spec. Fix: " in out
    assert grown.tree() == before


def test_a_missing_session_flag_is_refused(grown, capsys):
    with pytest.raises(SystemExit) as caught:
        pb.main(grown.argv())
    assert caught.value.code == 2
    assert "--session" in capsys.readouterr().err


def test_a_folder_no_build_wrote_is_refused(grown, tmp_path):
    empty = tmp_path / "Exec-Empty"
    empty.mkdir()
    grown.build.out = empty
    code, out = grown.run("S01-02")
    assert code == 2
    assert "holds no file that QZX-build-manifest.json lists. Fix: " in out
    assert list(empty.iterdir()) == []


S02_SPRINT = "Sprint-02-LedgerTail/QZX-S02-Sprint-Plan.md"
S02_HELD = "Sprint-02-LedgerTail/Session-01-ReadPath"
S02_NEW = "Sprint-02-LedgerTail/Session-02-WritePath"
NEW_CONSUMER_ROW = "| `alpha` | function | `alpha_fn` | assumption | QZX-S01-01-01 | QZX-S02-02-01 |"
NEW_PRODUCER_ROW = "| `beta` | column | `beta_col` | assumption | QZX-S01-02-01 | QZX-S02-01-01 |"


class GrownTwoSprints(Grown):
    """A built two-sprint plan with one session per sprint, and a spec and bodies that hold two each.

    `later` are the Contract Keys rows the author adds to the Master Plan after the build.
    """

    def __init__(self, tmp_path, capsys, later=(), built_sprints=2):
        self.full, small = two_sprint_spec(), two_sprint_spec()
        small["sprints"] = small["sprints"][:built_sprints]
        for sprint in small["sprints"]:
            sprint["sessions"] = sprint["sessions"][:1]
        self.build = Build(tmp_path, capsys, self.bodies(small, [NEW_CONSUMER_ROW]), small)
        code, out = self.build.run()
        assert code in (0, 1), out
        self.build.spec.write_text(json.dumps(self.full), encoding="utf-8")
        self.write_bodies([NEW_CONSUMER_ROW, *later])

    @staticmethod
    def bodies(spec, rows):
        keys = "\n".join(KEYS_HEAD + rows) + "\n"
        return plan_bodies(spec, master_keys=False, sections={"MASTER": ("## Contract Keys", keys)})

    def write_bodies(self, rows):
        for name, body in self.bodies(self.full, rows).items():
            (self.build.bodies / name).write_bytes(body.encode("utf-8"))

    def read(self, rel):
        return (self.build.out / rel).read_text(encoding="utf-8")


def test_add_sessions_derives_cross_sprint_depends_on(tmp_path, capsys):
    grown = GrownTwoSprints(tmp_path, capsys)
    code, out = grown.run("S02-02")
    assert code in (0, 1), out
    entry = "cross-sprint: QZX-S01-01-01"
    task = next((grown.build.out / S02_NEW).glob("QZX-S02-02-01-*.md"))
    assert f"**Depends On:** {entry}" in task.read_text(encoding="utf-8")
    rows = [line for line in grown.read(f"{S02_NEW}/QZX-S02-02-Orchestration.md").splitlines()
            if line.startswith("| 1 |")]
    assert any(entry in line for line in rows), rows
    block = [line for line in out.splitlines() if line.startswith(f"BLOCK: {S02_SPRINT}: | 1 | WriteRows")]
    assert len(block) == 1 and entry in block[0], out
    assert "depends-on" not in out, out
    written = {rel: data for rel, data in grown.tree().items() if rel.startswith(f"{S02_NEW}/")}
    sp.main(["writeback", "--dir", str(grown.build.out)])  # a second derivation over the written tree
    second = capsys.readouterr().out
    assert "depends-on" not in second, second
    assert {rel: data for rel, data in grown.tree().items() if rel.startswith(f"{S02_NEW}/")} == written


def test_add_sessions_names_an_existing_task_that_an_added_task_produces_for(tmp_path, capsys):
    grown = GrownTwoSprints(tmp_path, capsys, later=[NEW_PRODUCER_ROW])
    stray = grown.build.out / S02_SPRINT.replace("/QZX-", "/Old-QZX-")  # a copy the author left beside the plan
    stray.write_bytes((grown.build.out / S02_SPRINT).read_bytes())
    before = grown.tree()
    code, out = grown.run("S01-02")
    assert code == 1, out
    after = grown.tree()
    assert {rel: after[rel] for rel in before} == before
    entry = "cross-sprint: QZX-S01-02-01"
    notes = [line for line in out.splitlines() if line.startswith("NOTE: ") and entry in line]
    named = {line.split(": ", 2)[1] for line in notes}
    held = next((grown.build.out / S02_HELD).glob("QZX-S02-01-01-*.md")).name
    assert {f"{S02_HELD}/{held}", f"{S02_HELD}/QZX-S02-01-Orchestration.md", S02_SPRINT} <= named, out
    assert all("scaffold_plan.py writeback --dir" in line for line in notes), notes


def test_add_sessions_prints_no_task_row_as_a_plan_row_for_its_derived_entry(tmp_path, capsys):
    both = "| `eta` | column | `eta_col` | assumption | QZX-S01-02-01 | QZX-S02-02-01 |"  # both tasks are added by one run
    grown = GrownTwoSprints(tmp_path, capsys, later=[both])
    code, out = grown.run("S01-02", "S02-02")
    assert code in (0, 1), out
    entry = "cross-sprint: QZX-S01-02-01"
    assert [line for line in out.splitlines() if line.startswith(f"BLOCK: {S02_SPRINT}: ") and entry in line], out
    rows = [line for line in out.splitlines() if line.startswith("ADD-ROW: ")]
    assert not [line for line in rows if "cross-sprint:" in line or "cross-session:" in line], rows
    for plan, session in ((SPRINT, "QZX-S01-02"), (S02_SPRINT, "QZX-S02-02")):  # the authored rows still print
        assert [line for line in rows if line.startswith(f"ADD-ROW: {plan}: | 2 | {session} |")], rows


def test_add_sessions_names_a_sprint_plan_the_author_added_by_hand(tmp_path, capsys):
    grown = GrownTwoSprints(tmp_path, capsys, built_sprints=1)
    code, out = grown.run("S02-01")
    assert code in (0, 1), out
    prefix = f"BLOCK: {S02_SPRINT}: "
    block = [line.removeprefix(prefix) for line in out.splitlines() if line.startswith(prefix)]
    assert block, out
    (grown.build.out / S02_SPRINT).write_bytes(("\n".join(block) + "\n").encode("utf-8"))
    grown.write_bodies([NEW_CONSUMER_ROW, NEW_PRODUCER_ROW])
    code, out = grown.run("S01-02")
    assert code == 1, out
    entry = "cross-sprint: QZX-S01-02-01"
    named = {line.split(": ", 2)[1] for line in out.splitlines() if line.startswith("NOTE: ") and entry in line}
    assert S02_SPRINT in named, out


# ---- a plan of version 2

def remove_a_section(plan):
    """A second change of the index task, whose `keeps` the build computes from the committed file."""
    notes = plan.root / "docs/index-notes.md"
    notes.write_text(notes.read_text(encoding="utf-8") + "\n## Old Keys\n\nThe `old_key` stands here.\n", encoding="utf-8")
    for args in (("add", "-A"), ("-c", "user.name=a", "-c", "user.email=a@b.invalid", "commit", "-q", "-m", "one")):
        _git(plan.root, *args)
    plan.index["changes"].append({"kind": "remove", "old": "## Old Keys", "search": "old_key"})
    plan.files["S01-01"]["items"][0]["kind"] = "requirement"  # a cut needs an item that asks for it


class Typed(Plan):
    """A built plan of version 2 with one session, and a spec and bodies that hold the second one."""

    def __init__(self, tmp_path, capsys, meta=False, before=None):
        super().__init__(tmp_path, capsys)
        if before:
            before(self)
        if meta:
            make_meta(self)
        held, fields = self.spec["sprints"][0]["sessions"].pop(), self.files.pop("S01-02")
        self.fill()
        _code, lines = self.run("build")
        assert built_line(lines).startswith("built "), "\n".join(lines)
        self.spec["sprints"][0]["sessions"].append(held)
        self.files["S01-02"] = fields
        self.fill()
        self.top = self.out / "Meta-QZX" if meta else self.out

    def add(self, *more):
        self.store()
        self.capsys.readouterr()
        code = pb.main(["add-sessions", "--spec", str(self.spec_path), "--bodies-dir", str(self.bodies), "--out", str(self.out), "--config",
                        str(self.config_path), "--skip-index", "--session", "S01-02", *more])
        return code, self.capsys.readouterr().out.splitlines()

    def below(self):
        return {path.relative_to(self.top).as_posix(): path.read_bytes() for path in self.top.rglob("*") if path.is_file()}


@pytest.mark.parametrize("meta", [False, True])
def test_a_session_of_version_2_comes_with_its_copy_and_the_signoff_of_its_sprint(tmp_path, capsys, meta):
    plan = Typed(tmp_path, capsys, meta)
    signoff = SIGNOFF.replace("QZX-", "QZX-META-") if meta else SIGNOFF
    before = plan.below()
    assert signoff not in before and COPIES[1] not in before
    code, lines = plan.add()
    assert code in (0, 1) and any(line.startswith("added ") and line.endswith("fill_remaining=0; surviving_placeholders=0") for line in lines), "\n".join(lines)
    after = plan.below()
    assert {rel: after[rel] for rel in before} == before
    added = set(after) - set(before)
    assert {signoff, COPIES[1]} <= added
    assert added == {rel for rel in added if rel == signoff or rel.startswith("Sprint-01-LedgerCore/Session-02-WriteReport/")}
    listed = pb.read_manifest(plan.bodies / "QZX-META-build-manifest.json" if meta else plan.manifest)
    assert added <= set(listed)
    assert json.loads(after[COPIES[1]])["session"]["name"] == "WriteReport"
    assert "QZX-S01-02" in after[signoff].decode("utf-8")
    _code, lines = plan.run("build", "--force")
    assert built_line(lines).startswith("built ")


REPORT_TASK = "Sprint-01-LedgerCore/Session-02-WriteReport/QZX-S01-02-01-Sonnet-ReportRows.md"


def test_add_sessions_writes_no_register_entry_into_a_session_of_version_2(tmp_path, capsys, monkeypatch):
    plan = Typed(tmp_path, capsys)
    monkeypatch.setattr(sd, "register_pairs", lambda *_args: [("QZX-S01-01-02", "QZX-S01-02-01", "row 1"), ("QZX-S01-02-01", "QZX-S01-01-01", "row 2")])
    _code, lines = plan.add()
    assert any(line.startswith("added ") for line in lines), "\n".join(lines)
    assert not [line for line in lines if "key=depends-on" in line or "an added task produces" in line], "\n".join(lines)
    [added] = [line for line in plan.text(REPORT_TASK).split("\n") if line.startswith("**Depends On:**")]
    _code, lines = plan.run("build", "--force")
    assert built_line(lines).startswith("built ") and added in plan.text(REPORT_TASK).split("\n") and "S01-01-02" not in added


def test_each_command_accepts_a_plan_whose_task_has_started(tmp_path, capsys):
    """The started task removed a section, so only the last copy still knows what the file keeps."""
    plan = Typed(tmp_path, capsys, before=remove_a_section)
    recovery = plan.out / COPIES[0].replace("-Fields.json", "-Recovery.md")
    recovery.write_text(recovery.read_text(encoding="utf-8").replace("PENDING", "IN_PROGRESS"), encoding="utf-8")
    assert json.loads(plan.text(COPIES[0]))["session"]["tasks"][1]["changes"][-1]["keeps"] == ["# Notes", "## Keys"]
    notes = plan.root / "docs/index-notes.md"
    notes.write_text("# Notes\n\n## Keys\n\nKeys keep the file order.\n", encoding="utf-8")
    for run in (lambda: plan.run("keys"), lambda: plan.run("lint"), plan.add, lambda: plan.run("build", "--force")):
        _code, lines = run()
        assert not [line for line in lines if line.startswith("REFUSED")] and lints(lines) == [], "\n".join(lines)
        assert not (plan.bodies / "QZX-value-changes.jsonl").exists()


def test_add_sessions_keeps_the_plan_folder_in_the_manifest(tmp_path, capsys):
    plan = Typed(tmp_path, capsys)
    data = json.loads(plan.manifest.read_text(encoding="utf-8"))
    place = data.pop("plan_dir")
    plan.manifest.write_text(json.dumps(data), encoding="utf-8")
    plan.add()
    assert json.loads(plan.manifest.read_text(encoding="utf-8"))["plan_dir"] == place == "planwise/Plans/OrchardLedger"


def test_a_signoff_on_the_disk_stays_and_its_new_row_is_printed(tmp_path, capsys):
    plan = Typed(tmp_path, capsys)
    (plan.out / SIGNOFF).write_text("# Mine\n", encoding="utf-8")
    _code, lines = plan.add()
    assert (plan.out / SIGNOFF).read_text(encoding="utf-8") == "# Mine\n"
    assert any(line.startswith(f"ADD-ROW: {SIGNOFF}: ") and "QZX-S01-02" in line for line in lines), "\n".join(lines)
    assert SIGNOFF not in pb.read_manifest(plan.manifest)


def test_an_added_session_of_version_2_owes_an_item_for_each_extra_heading(tmp_path, capsys):
    plan = Typed(tmp_path, capsys)
    plan.spec["sprints"][0]["sessions"][1]["tasks"][0]["optional_sections"] = ["Plan-Specific Sections"]
    plan.fill()
    before = plan.below()
    code, lines = plan.add()
    assert code == 2 and any("item" in line for line in lints(lines)), "\n".join(lines)
    assert plan.below() == before


def of_mode(mode):
    def change(plan):
        for session in plan.spec["sprints"][0]["sessions"]:
            session.update({"mode": mode, "mode_reason": "The owner of the ledger asked for it"} if mode == "DELEGATED" else {"mode": mode})
    return change


def checks_row(lines):
    [row] = [line for line in lines if line.startswith("gate=checks ")]
    return row


def with_check(monkeypatch, moment, run, severity="ERROR"):
    one = {"id": "probe", "versions": (1, 2), "moments": (moment,), "severity": severity, "run": run, "bad": {}, "good": {}}
    monkeypatch.setattr(plan_checks, "CHECKS", (*plan_checks.CHECKS, one))


def old_plan(tmp_path, capsys, *late):
    """A built plan of version 1, and a spec and bodies with one more session of version 2 for each number of `late`."""
    plan = Plan(tmp_path, capsys)
    late_session(plan)
    session, fields = plan.spec["sprints"][0]["sessions"].pop(), plan.files.pop("S01-03")
    fields["tasks"][0].setdefault("answers", []).extend({"ask": ask, "about": "sprint[0].session[2].task[0]", "answer": answer}
                                                        for ask, answer in (("left-open", "none"), ("absent-fields", "none holds")))
    grown, plan.spec = plan.spec, make_spec()
    plan.fill()
    assert built_line(plan.run("build")[1]).startswith("built ")
    plan.spec = grown
    for number in late:
        text = json.dumps(fields).replace("S01-03", f"S01-0{number}").replace("session[2]", f"session[{number - 1}]")
        plan.files[f"S01-0{number}"] = json.loads(text)
        plan.spec["sprints"][0]["sessions"].append({**session, "number": number, "name": f"WriteReport{number}"})
    plan.fill({("S01-01-01", name) for name in "OW"})
    return plan


def add_to_old(plan, *names):
    plan.store()
    plan.capsys.readouterr()
    flags = [part for name in names for part in ("--session", name)]
    code = pb.main(["add-sessions", "--spec", str(plan.spec_path), "--bodies-dir", str(plan.bodies), "--out", str(plan.out),
                    "--config", str(plan.config_path), "--skip-index", *flags])
    return code, plan.capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("kind", ["DIRECT", "DELEGATED", "meta"])
def test_the_gate_reads_the_plan_documents_with_the_printed_rows(tmp_path, capsys, monkeypatch, kind):
    plan = Typed(tmp_path, capsys, kind == "meta", None if kind == "meta" else of_mode(kind))
    plan.answer()
    before = plan.below()
    code, lines = plan.add()
    after = plan.below()
    assert " status=ok " in checks_row(lines) and code == 1, "\n".join(lines)  # the total of the Sprint Plan on the disk is old
    assert {rel: after[rel] for rel in before} == before
    assert not [line for line in lines if "PLANNING" in line]


def test_an_old_plan_takes_a_session_of_version_2_without_a_finding(tmp_path, capsys):
    plan = old_plan(tmp_path, capsys, 3)
    code, lines = add_to_old(plan, "S01-03")
    assert code == 0 and checks_row(lines).endswith("error=0 warning=0 left_out=2"), "\n".join(lines)
    [answer] = [json.loads(line)["answer"] for line in (plan.bodies / ANSWERS).read_text(encoding="utf-8").splitlines() if "left-open" in line]
    assert answer == "none"


def test_a_session_that_the_call_does_not_name_opens_nothing(tmp_path, capsys):
    plan = old_plan(tmp_path, capsys, 3, 4)
    del plan.files["S01-04"]["tasks"][0]["answers"][-2:]
    (plan.bodies / "QZX-bodies-S01-04.md").unlink()
    code, lines = add_to_old(plan, "S01-03")
    assert code == 0 and not [line for line in lines if line.startswith("ASK: ")], "\n".join(lines)
    assert checks_row(lines).endswith("error=0 warning=0 left_out=2")
    assert not list(plan.out.glob("*/Session-04-*"))


def test_an_open_question_of_a_named_session_is_printed_and_holds_the_exit_code(tmp_path, capsys):
    plan = old_plan(tmp_path, capsys, 3)
    plan.files["S01-03"]["tasks"][0]["answers"].pop()
    code, lines = add_to_old(plan, "S01-03")
    [ask] = [line for line in lines if line.startswith("ASK: ")]
    assert code == 1 and ask.startswith("ASK: QZX-S01-03-01 absent-fields: ") and " status=ok " in checks_row(lines)
    [note] = [line for line in lines if "the status reads READY_TO_EXECUTE" in line]
    assert note.endswith("Fix: set it to PLANNING until each question of an ASK line has its answer.")


def test_an_open_question_of_the_plan_is_printed_and_is_no_error(tmp_path, capsys, monkeypatch):
    plan = old_plan(tmp_path, capsys, 3)
    real = plan_owed.open_questions
    monkeypatch.setattr(plan_owed, "open_questions", lambda *args: [plan_owed.Open("PLAN", "PLAN", "ASK: PLAN probe: Why?", True), *real(*args)])
    code, lines = add_to_old(plan, "S01-03")
    assert code == 1 and "ASK: PLAN probe: Why?" in lines and lints(lines) == []


def test_an_error_of_the_new_session_shows_at_its_place(tmp_path, capsys, monkeypatch):
    def run(own):
        for one in own.sessions:
            yield own.finding(f"broken {one.id}", session=one.id, file=own.tree.shown(one.copy), line=1)

    with_check(monkeypatch, "build", run)
    plan = Typed(tmp_path, capsys)
    _code, lines = plan.add()
    [error] = [line for line in lines if line.startswith("  ERROR ")]
    assert error.startswith(f"  ERROR probe S01-02 planwise/Plans/OrchardLedger/{COPIES[1]}:1") and error.endswith("broken S01-02")
    assert any("until the checks finding is fixed" in line for line in lines) == ("**Status:** READY_TO_EXECUTE" in plan.text(MASTER))


@pytest.mark.parametrize("name, refused", [("S01-02", True), ("", True), ("S01-01", False)])
def test_an_error_at_lint_stops_the_command_before_a_write(tmp_path, capsys, monkeypatch, name, refused):
    plan = Typed(tmp_path, capsys)
    plan.answer()
    plan.store()
    with_check(monkeypatch, "lint", lambda own: iter([own.finding("broken", session=name)]))
    before = plan.tree()
    code, lines = plan.add()
    if refused:
        assert code == 2 and len(lints(lines)) == 1 and lines[-1].startswith("REFUSED: 1 check error(s)") and plan.tree() == before
    else:
        assert lints(lines) == [] and any(line.startswith("added ") for line in lines), "\n".join(lines)


def test_an_answer_whose_text_changed_stops_the_command(tmp_path, capsys):
    plan = Typed(tmp_path, capsys)
    plan.answer()
    assert plan.run("lint")[0] == 0
    plan.files["S01-02"]["tasks"][0]["steps"][0]["text"] += " Keep it short."
    plan.store()
    before = plan.tree()
    code, lines = plan.add()
    assert code == 2 and any("changed since the answer to" in line for line in lints(lines)) and plan.tree() == before, "\n".join(lines)


def test_a_changed_value_of_a_built_session_is_recorded_once(tmp_path, capsys):
    plan = Typed(tmp_path, capsys)
    plan.spec["sprints"][0]["sessions"][0]["objective"] = "Read each row of the ledger"
    _code, lines = plan.add()
    assert any(line.startswith("added ") for line in lines), "\n".join(lines)
    rows = (plan.bodies / RECORD).read_text(encoding="utf-8").splitlines()
    assert ["S01-01.objective"] == [json.loads(row)["field"] for row in rows]
    plan.run("build", "--force")
    assert (plan.bodies / RECORD).read_text(encoding="utf-8").splitlines() == rows


def test_a_record_that_cannot_be_written_stops_the_command(tmp_path, capsys, monkeypatch):
    plan = Typed(tmp_path, capsys)
    monkeypatch.setattr(typed_build, "record_changes", lambda *_args: ["no record"])
    before = plan.below()
    code, lines = plan.add()
    assert code == 2 and lints(lines) == ["LINT: no record"] and plan.below() == before


def test_an_added_session_without_a_version_is_refused_once_the_refusal_is_on(grown, monkeypatch):
    monkeypatch.setattr(pb, "REFUSE_MISSING_VERSION", True)
    code, out = grown.run("S01-02")
    assert code == 2 and "the session S01-02 is new in this plan" in out


@pytest.mark.parametrize("meta", [False, True])
@pytest.mark.parametrize("kind", ["session", "task"])
def test_add_sessions_beside_an_old_folder_or_task_file_writes_nothing(tmp_path, capsys, kind, meta):
    plan = Typed(tmp_path, capsys, meta)
    session = (plan.top / COPIES[0]).parent
    first = session if kind == "session" else next(session.glob("QZX-S01-01-01-*.md"))
    old = first.with_name("Session-01-Zebra" if kind == "session" else first.name.replace("-Sonnet-", "-Opus-"))
    shutil.copytree(first, old) if kind == "session" else shutil.copy2(first, old)
    before = plan.below()
    code, lines = plan.add()
    assert code == 2 and lines[-1].startswith("REFUSED: ") and str(first) in lines[-1] and str(old) in lines[-1], "\n".join(lines)
    assert f"{old} is not in the manifest" in lines[-1]
    assert plan.below() == before and not (plan.bodies / RECORD).exists()
    old.rename(tmp_path / "taken")
    code, lines = plan.add()
    assert any(line.startswith("added ") for line in lines), "\n".join(lines)
    assert not [path for path in plan.top.rglob("*.md") if "{writeback:" in path.read_text(encoding="utf-8")]
