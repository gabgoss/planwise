"""Tests for the typed Required Context rows and the derived Role column of a rendered plan."""

import copy
import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import scaffold_plan as sp
import scaffold_samples
import token_saver_derived as tsd
import token_saver_scan as tss
import token_saver_writeback as tsw
from scaffold_samples import (
    TASK_REL,
    TEMPLATES,
    _t0,
    _task,
    _two_sprint_spec,
    make_spec,
)

# pytest finds a fixture by its name in the module of the test.
rendered = scaffold_samples.rendered

# ---- typed Required Context rows

SPAN_ROW = {"kind": "span", "priority": 2, "path": "docs/orchard-guide.md", "span": "lines 10-40",
            "kib": 2.0, "tokens_k": 0.8, "purpose": "the ledger rules"}
COMMAND_ROW = {"kind": "command", "priority": 3, "command": "Grep 'ledger' over src/orchard", "lines": 12,
               "bytes": "~900", "kib": 0.9, "tokens_k": 0.4, "purpose": "call sites"}


def _spec_with_rows(*rows):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"][0]["required_context"].extend(copy.deepcopy(list(rows)))
    return spec


@pytest.mark.parametrize("row", [SPAN_ROW, COMMAND_ROW], ids=["span", "command"])
def test_typed_row_passes_lint_and_renders_in_template_form(row):
    spec = _spec_with_rows(row)
    assert sp.lint_spec(spec, TEMPLATES) == []
    files, _ = sp.render_all(spec, TEMPLATES)
    task = files[TASK_REL]
    assert sp.unmasked_braces(task) == []
    line = next(ln for ln in task.split("\n") if ln.startswith(f"| {row['priority']} |"))
    if row["kind"] == "span":
        assert "`docs/orchard-guide.md` lines 10-40" in line
        assert "— span row" in line
    else:
        assert "`Grep 'ledger' over src/orchard` — 12 lines / ~900 bytes returned" in line
        assert "— command-corpus row" in line


@pytest.mark.parametrize("row,field", [(SPAN_ROW, "span"), (COMMAND_ROW, "bytes")], ids=["span", "command"])
def test_typed_row_missing_a_field_fails_lint_quoted(row, field):
    bad = {k: v for k, v in row.items() if k != field}
    errors = sp.lint_spec(_spec_with_rows(bad), TEMPLATES)
    assert len(errors) == 1
    assert f"missing {field}" in errors[0]
    assert json.dumps(bad) in errors[0]


def test_typed_rows_get_a_resolution_record_and_its_removal_is_detected():
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW)
    task = spec["sprints"][0]["sessions"][0]["tasks"][0]
    text = sp.render_all(spec, TEMPLATES)[0][TASK_REL]
    records = [ln for ln in text.split("\n") if not ln.startswith("|") and "2030-01-15: `" in ln]
    assert len(records) == 2, records
    assert any("`docs/orchard-guide.md` lines 10-40" in ln for ln in records)
    assert any("`Grep 'ledger' over src/orchard`" in ln and "12" in ln and "~900" in ln for ln in records)
    assert sp.unmasked_braces(text) == []
    assert sp.resolution_gaps(text, task) == []
    stripped = "\n".join(ln for ln in text.split("\n") if ln not in records)
    assert len(sp.resolution_gaps(stripped, task)) == 2


def test_unknown_row_kind_fails_lint():
    errors = sp.lint_spec(_spec_with_rows(dict(SPAN_ROW, kind="glob")), TEMPLATES)
    assert len(errors) == 1 and "kind must be path, span or command" in errors[0]


# ---- the derived Role column

PIPE_COMMAND_ROW = dict(COMMAND_ROW, priority=4, command="Grep 'ledger|index' over src/orchard")
CREATE_CELL = "CREATE (plan-time estimate)"
READ_ESTIMATE_CELL = "READ (plan-time estimate)"
SESSION_REL = "Sprint-01-LedgerCore/Session-01-ReadPath"


def _path_row(priority, path):
    return {"priority": priority, "path": path, "kib": 4.0, "tokens_k": 1.5, "purpose": "a file"}


def _project(tmp_path):
    root = tmp_path / "project"
    (root / "src/orchard").mkdir(parents=True)
    (root / "src/orchard/ledger.py").write_text("ledger = {}\n" * 40, encoding="utf-8")
    (root / "docs").mkdir()
    (root / "docs/orchard-guide.md").write_text("A ledger rule.\n" * 60, encoding="utf-8")
    return root


def _context_rows(text):
    """(header cells, {File cell: row cells}) of the Required Context table, every row at the header's width."""
    section = text.split("## Required Context", 1)[1].split("\n**Context subtotal:**", 1)[0]
    table = [ln for ln in section.split("\n") if ln.startswith("|")]
    header = [c.strip() for c in sp.split_row_cells(table[0])]
    rows = [tsw._cells(ln, len(header)) for ln in table[1:]]
    assert {len(r) for r in rows} == {len(header)}, rows
    return header, {r[1].strip(): r for r in rows[1:]}


def _roles(spec, root):
    header, rows = _context_rows(sp.render_all(spec, TEMPLATES, project_root=root)[0][TASK_REL])
    at = header.index("Role")
    return {name: cells[at].strip() for name, cells in rows.items()}


def _write_back(root, text):
    task = root / "plans/QZX" / TASK_REL
    task.parent.mkdir(parents=True)
    task.write_text(text, encoding="utf-8", newline="\n")
    report = tsw.write_estimates([task], root / "plans/QZX", root)
    # The session folder holds no Orchestration, so only the task file's own entries count.
    report["unreadable"] = [u for u in report["unreadable"] if u["file"] == str(task)]
    return task.read_text(encoding="utf-8"), report


def test_every_required_context_row_has_the_header_cell_count(tmp_path):
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW, PIPE_COMMAND_ROW)
    header, rows = _context_rows(sp.render_all(spec, TEMPLATES, project_root=tmp_path)[0][TASK_REL])
    assert header == ["Priority", "File", "KiB", "~Tokens", "Role", "Purpose"]
    assert len(rows) == 5  # path, span, two commands, self
    # The template's own separator and five example rows hold the header's width too.
    example = [ln for ln in sp.extract_body(TEMPLATES / "task-file.md").split("\n## Required Context", 1)[1].split("\n")
               if ln.startswith("|")][:7]
    assert [len(sp.split_row_cells(ln)) for ln in example] == [6] * 7


def test_role_reads_from_outputs_and_the_disk(tmp_path):
    root = _project(tmp_path)
    absent = "src/orchard/parse.py"
    full_report = f"plans/QZX/{SESSION_REL}/Outputs/QZX-parse.md"
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW, _path_row(5, absent), _path_row(6, "src/other.py"),
                           _path_row(7, "Outputs/QZX-parse.md"), _path_row(8, "Outputs/QZX-peer.md"),
                           _path_row(9, full_report), _path_row(10, "src/orchard/"), _path_row(11, "src/made/"))
    task = _t0(spec)
    task["outputs"] = [absent, "Outputs/QZX-parse.md"]
    span = "`docs/orchard-guide.md` lines 10-40"
    command = "`Grep 'ledger' over src/orchard` — 12 lines / ~900 bytes returned"
    self_cell = f"`{Path(TASK_REL).name}`"
    expected = {"`src/orchard/ledger.py`": "READ", span: "READ", command: "READ", f"`{absent}`": CREATE_CELL,
                "`src/other.py`": READ_ESTIMATE_CELL, "`Outputs/QZX-parse.md`": CREATE_CELL,
                "`Outputs/QZX-peer.md`": READ_ESTIMATE_CELL, f"`{full_report}`": CREATE_CELL, "`src/orchard/`": "READ",
                "`src/made/`": READ_ESTIMATE_CELL, self_cell: "READ"}
    assert _roles(spec, root) == expected
    # Windows and `./` spellings, an existing and an absent directory, a file below one, a span of an output.
    task["outputs"] = [".\\src\\orchard\\ledger.py", "docs/orchard-guide.md", "./src/orchard", ".\\src\\made"]
    expected.update({"`src/orchard/ledger.py`": "EDIT", span: "EDIT", "`src/orchard/`": "EDIT",
                     "`src/made/`": CREATE_CELL, f"`{absent}`": CREATE_CELL,
                     "`Outputs/QZX-parse.md`": READ_ESTIMATE_CELL, f"`{full_report}`": READ_ESTIMATE_CELL})
    assert _roles(spec, root) == expected
    # The file's own name in `outputs` is the one case where the self row is not READ.
    task["outputs"] = [f"plans/QZX/{TASK_REL}"]
    assert _roles(spec, root)[self_cell] == CREATE_CELL


def test_a_session_output_is_one_file_in_either_spelling(tmp_path):
    root = _project(tmp_path)
    short, full = "Outputs/QZX-parse.md", f"plans/QZX/{SESSION_REL}/Outputs/QZX-parse.md"
    for output, path in ((short, full), (full, short)):
        spec = _spec_with_rows(_path_row(5, path), _path_row(6, "Outputs/QZX-peer.md"))
        _t0(spec)["outputs"] = [output]
        roles = _roles(spec, root)
        assert (roles[f"`{path}`"], roles["`Outputs/QZX-peer.md`"]) == (CREATE_CELL, READ_ESTIMATE_CELL), output


@pytest.mark.parametrize("path,expected", [
    ("src/orchard/ledger.py", "READ"),
    ("src/orchard/", "READ"),
    ("src/orchard/new.py", READ_ESTIMATE_CELL),
    ("src/made/", READ_ESTIMATE_CELL),
    # A trailing qualifier is not part of the name, so the file it qualifies decides.
    ("src/orchard/ledger.py:10", "READ"),
    ("src/orchard/ledger.py (helpers)", "READ"),
    ("src/orchard/new.py (helpers)", READ_ESTIMATE_CELL),
    ("{project_root}/src/orchard/ledger.py", "READ"),
    ("{project_root}/src/orchard/new.py", READ_ESTIMATE_CELL),
    # A session output is a file of the plan, which the render reads as absent.
    ("Outputs/QZX-peer.md", READ_ESTIMATE_CELL),
    # A pattern names a set and a command names its own output: neither is one absent file.
    ("src/orchard/*.py", "READ"),
    ("src/made/**/*.py", "READ"),
    ("src/made/**", "READ"),
    ("src/made/**/rows.py", "READ"),
    ("**/rows.py", "READ"),
    ("src/**.py", "READ"),
    ("src/made/** (new)", "READ"),
    ("src/made/** — all rows", "READ"),
    ("src\\made\\**", "READ"),
    ("src/**/made/**", "READ"),
    # A `?` or a `*` that the cell cleaner or the qualifier cut takes off is no wildcard.
    ("**src/orchard/new.py**", READ_ESTIMATE_CELL),
    ("src/orchard/new.py — still new?", READ_ESTIMATE_CELL),
    ("src/orchard/new.py (new?)", READ_ESTIMATE_CELL),
    ("Grep 'ledger' over src/orchard/made.py", "READ"),
])
def test_a_read_row_of_an_absent_file_carries_the_plan_time_flag(tmp_path, path, expected):
    sprint, root = make_spec()["sprints"][0], _project(tmp_path)
    env = SimpleNamespace(task={"outputs": ["src/elsewhere.py"]}, sprint=sprint, session=sprint["sessions"][0],
                          project_root=root)
    assert sp.row_role(_path_row(1, path), env) == expected


@pytest.mark.parametrize("rel,lands_at", [
    ("src/orchard/new.py", "src/orchard/new.py"),
    # The write-back also reads a path from the plan folder, which the render does not know.
    ("Exec-QZX/QZX-Execution-Input.md", "plans/QZX/Exec-QZX/QZX-Execution-Input.md"),
])
def test_a_flagged_read_row_keeps_its_seed_and_flag_until_the_file_is_measured(tmp_path, rel, lands_at):
    root = _project(tmp_path)
    spec = _spec_with_rows(_path_row(5, rel))
    task = sp.render_all(spec, TEMPLATES, project_root=root)[0][TASK_REL]
    seeded, report = _write_back(root, task.replace("<!-- FILL: {O} -->", "2").replace("<!-- FILL: {W} -->", "1"))
    assert (report["errors"], report["unreadable"], report["roles"]) == ([], [], [])
    cells = _context_rows(seeded)[1][f"`{rel}`"]
    assert cells[2:5] == ["4.0", "~1.5K", READ_ESTIMATE_CELL]
    (root / lands_at).parent.mkdir(parents=True, exist_ok=True)
    (root / lands_at).write_text("rows = []\n" * 300, encoding="utf-8")
    tsw.write_estimates([root / "plans/QZX" / TASK_REL], root / "plans/QZX", root)
    landed = _context_rows((root / "plans/QZX" / TASK_REL).read_text(encoding="utf-8"))[1][f"`{rel}`"]
    assert landed[2] != "4.0" and landed[4] == "READ"


@pytest.mark.parametrize("roles,expected", [
    ((READ_ESTIMATE_CELL, "READ"), "READ"),
    (("READ", READ_ESTIMATE_CELL), "READ"),
    ((READ_ESTIMATE_CELL, READ_ESTIMATE_CELL), READ_ESTIMATE_CELL),
])
def test_two_equal_figures_of_one_path_are_an_estimate_only_when_both_rows_are_flagged(tmp_path, roles, expected):
    root = _project(tmp_path)
    folder = root / "plans/QZX" / SESSION_REL
    header = "## Required Context\n\n| Priority | File | KiB | ~Tokens | Role |\n|---|---|---|---|---|\n"
    tasks = [(folder / f"QZX-S01-01-{n:02d}-Sonnet-Rows.md", f"{header}| 1 | `src/a.py` | 4.0 | ~1.5K | {role} |\n")
             for n, role in enumerate(roles, start=1)]
    entry = next(e for e in tsd.surface_entries(tasks, [], folder, root) if e["path"] == "src/a.py")
    assert sp.split_row_cells(tsd.surface_row(entry))[1] == expected


def test_a_tying_measured_row_gives_the_surface_its_kib(tmp_path):
    root = _project(tmp_path)
    folder = root / "plans/QZX" / SESSION_REL
    header = "## Required Context\n\n| Priority | File | KiB | ~Tokens | Role |\n|---|---|---|---|---|\n"
    rows = (("4.0", READ_ESTIMATE_CELL), ("5.2", "READ"), ("9.9", READ_ESTIMATE_CELL))
    tasks = [(folder / f"QZX-S01-01-{n:02d}-Sonnet-Rows.md", f"{header}| 1 | `src/a.py` | {kib} | ~1.5K | {role} |\n")
             for n, (kib, role) in enumerate(rows, start=1)]
    entry = next(e for e in tsd.surface_entries(tasks, [], folder, root) if e["path"] == "src/a.py")
    assert sp.split_row_cells(tsd.surface_row(entry))[1:3] == ["READ", "5.2"]


def test_the_session_surface_flags_a_read_path_that_is_not_on_disk(tmp_path):
    root = _project(tmp_path)
    spec = _spec_with_rows(_path_row(5, "src/orchard/new.py"), _path_row(6, "src/orchard/ledger.py"))
    orchestration = sp.render_all(spec, TEMPLATES, project_root=root)[0][f"{SESSION_REL}/QZX-S01-01-Orchestration.md"]
    surface = orchestration.split("\n## Session Surface", 1)[1].split("\n## ", 1)[0]
    roles = {cells[0]: cells[1] for cells in
             (sp.split_row_cells(ln) for ln in surface.split("\n") if ln.startswith("| `"))}
    assert (roles["`src/orchard/new.py`"], roles["`src/orchard/ledger.py`"]) == (READ_ESTIMATE_CELL, "READ")


@pytest.mark.parametrize("output", ["src/orchard/", "src/orchard", "./src/orchard", ".\\src\\orchard\\",
                                    "{project_root}/src/orchard/"])
def test_a_file_below_an_output_folder_takes_its_role_from_its_own_existence(tmp_path, output):
    root = _project(tmp_path)
    present = ("src/orchard/deep/rows.py", "src/orchard2/ledger.py", "docs/src/orchard/ledger.py")
    for rel in present:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("rows = []\n", encoding="utf-8")
    expected = {"src/orchard/ledger.py": "EDIT", "src/orchard/deep/rows.py": "EDIT", "src/orchard/": "EDIT",
                "src/orchard/new.py": CREATE_CELL, "src/orchard/made/deep/new.py": CREATE_CELL,
                "src/orchard2/ledger.py": "READ", "src/orchard2/new.py": READ_ESTIMATE_CELL,
                "docs/src/orchard/ledger.py": "READ", "src/": "READ"}
    # The spec's own row names the first path.
    spec = _spec_with_rows(*(_path_row(i, p) for i, p in enumerate(list(expected)[1:], 3)))
    _t0(spec)["outputs"] = [output]
    roles = _roles(spec, root)
    assert {p: roles[f"`{p}`"] for p in expected} == expected


FULL_OUTPUTS = f"plans/QZX/{SESSION_REL}/Outputs"


@pytest.mark.parametrize("output,path,expected", [
    ("src/made/", "src/made/a.py", "CREATE"),
    ("src/made", "src/made/a.py", "CREATE"),
    ("src/made", "src/made2/a.py", "READ"),
    ("src/orchard/ledger", "src/orchard/ledger.py", "READ"),
    ("src/orchard", "src/orchard/ledger.py (helpers)", "EDIT"),
    ("src/orchard", "src/orchard/new.py (helpers)", "CREATE"),
    ("Outputs/", "Outputs/QZX-parse.md", "CREATE"),
    ("Outputs", f"{FULL_OUTPUTS}/QZX-parse.md", "CREATE"),
    (FULL_OUTPUTS, "Outputs/QZX-parse.md", "CREATE"),
    ("Outputs/rows/", f"{FULL_OUTPUTS}/rows/QZX-parse.md", "CREATE"),
    ("Outputs/rows/", "Outputs/rows2/QZX-parse.md", "READ"),
    (f"plans/QZX/{SESSION_REL}/", "Outputs/QZX-parse.md", "CREATE"),
    (f"plans/QZX/{SESSION_REL}/", f"{FULL_OUTPUTS}/QZX-parse.md", "CREATE"),
    ("plans/ABC/Sprint-01-LedgerCore", "Outputs/QZX-parse.md", "READ"),
    ("src/orchard", "src/orchard/ledger.py:10 (helpers)", "EDIT"),
    ("src/orchard/ledger.py", "src/orchard/ledger.py (helpers)", "EDIT"),
    ("src/orchard/ledger.py", "src/orchard/ledger.py:10-20", "EDIT"),
    ("src/orchard/new.py", "src/orchard/new.py:10 (helpers)", "CREATE"),
    ("docs/orchard-guide.md", "docs/orchard-guide.md (old)", "READ"),  # a file of that name exists
    ("(helpers)", "(helpers)", "CREATE"),
    ("app/(shop)/", "app/page.tsx", "READ"),
    ("app/(shop)/ (new)", "app/page.tsx", "READ"),
    ("app/(shop)/", "app/(shop)/page.tsx", "CREATE"),
    ("app/:10", "app/page.tsx", "READ"),
    ("src/orchard/ledger.py(2)", "src/orchard/ledger.py", "EDIT"),
    ("src/orchard/ledger.py", "src/orchard/ledger.py:10(helpers)", "EDIT"),
    ("src/orchard/new.py(helpers)", "src/orchard/new.py", "CREATE"),
    ("docs/kept.md(old)", "docs/kept.md", "READ"),  # a file of that name exists
])
def test_a_folder_match_starts_at_a_path_component_boundary(tmp_path, output, path, expected):
    sprint, root = make_spec()["sprints"][0], _project(tmp_path)
    for name in ("orchard-guide.md (old)", "kept.md(old)"):
        (root / "docs" / name).write_text("An old rule.\n", encoding="utf-8")
    assert sp.role_for(path, {"outputs": [output]}, sprint, sprint["sessions"][0], root) == expected


@pytest.mark.parametrize("output,path,expected", [
    *((f"{name}{tail}", name, role)
      for name, role in (("src/orchard/ledger.py", "EDIT"), ("src/orchard/new.py", "CREATE"))
      for tail in (" (new)", ":10", ":10 (new)", " (new) (draft)")),
    ("src/orchard/ (new)", "src/orchard/ledger.py", "EDIT"),
    ("src/orchard (new)", "src/orchard/new.py", "CREATE"),
    ("Outputs/QZX-parse.md (new)", "Outputs/QZX-parse.md", "CREATE"),
    ("./Outputs/ (new)", "Outputs/QZX-parse.md", "CREATE"),
    ("src/orchard/ledger.py (new)", "src/orchard/other.py", "READ"),
    ("src/orchard (new)", "src/orchard2/ledger.py", "READ"),
    ("docs/orchard-guide.md (old)", "docs/orchard-guide.md", "READ"),  # the output is the file of that full name
])
def test_a_qualified_output_matches_a_plain_row(tmp_path, output, path, expected):
    sprint, root = make_spec()["sprints"][0], _project(tmp_path)
    (root / "docs/orchard-guide.md (old)").write_text("An old rule.\n", encoding="utf-8")
    env = SimpleNamespace(task={"outputs": [output]}, sprint=sprint, session=sprint["sessions"][0], project_root=root)
    assert sp.row_role(_path_row(1, path), env).split()[0] == expected
    if output.startswith(path) and expected != "READ":
        # The output text itself reads the same first word.
        assert sp.role_for(output, env.task, env.sprint, env.session, root) == expected


def test_a_qualified_own_file_gives_the_self_row_the_plain_role(tmp_path):
    root, spec = _project(tmp_path), make_spec()
    own = f"plans/QZX/{TASK_REL}"
    self_cell = f"`{Path(TASK_REL).name}`"
    for on_disk, expected in ((False, CREATE_CELL), (True, "EDIT")):
        if on_disk:
            (root / own).parent.mkdir(parents=True)
            (root / own).write_text("# Task\n", encoding="utf-8")
        for output in (own, f"{own} (new)"):
            _t0(spec)["outputs"] = [output]
            assert _roles(spec, root)[self_cell] == expected, output


@pytest.mark.parametrize("output", ["Outputs", "./Outputs/", "Outputs\\x.md", ".\\Outputs\\x.md", "`Outputs/x.md`",
                                    "Outputs (new)", "./Outputs/ (new)", "Outputs:10 (new)"])
def test_a_session_outputs_spelling_is_in_no_write_set(output):
    spec, plain = make_spec(), make_spec()
    _t0(spec)["outputs"] = [output, "docs/Outputs/x.md"]
    _t0(plain)["outputs"] = ["docs/Outputs/x.md"]
    paths = sp.write_paths(spec["sprints"][0])
    assert "docs/Outputs/x.md" in paths
    assert paths == sp.write_paths(plain["sprints"][0])
    rel = sp.sprint_plan_path(spec, spec["sprints"][0])
    got, want = (re.findall(r"^\| `.+ \| QZX-S01-\d\d-\d\d \|[^\n]*?(?=\r?$)",sp.render_all(s, TEMPLATES)[0][rel], re.MULTILINE)
                 for s in (spec, plain))
    assert any("docs/Outputs/x.md" in row for row in got)
    assert got == want


@pytest.mark.parametrize("path,expected", [("Outputs(new)", True),("Outputs/(x)", True), ("Outputs:10/ (new)", True)])
def test_a_session_outputs_path_drops_whole_qualifiers_only(path, expected):
    assert sp.is_outputs_path(path) is expected


@pytest.mark.parametrize("width", [2, 8], ids=["two", "shipped"])
def test_every_write_set_row_has_the_header_cell_count(tmp_path, width):
    templates = tmp_path / "t"
    shutil.copytree(TEMPLATES, templates)
    path = templates / "sprint-plan.md"
    lines = path.read_text(encoding="utf-8").split("\n")
    head = next(i for i, ln in enumerate(lines) if ln.startswith("| Path | Task |"))
    for i in range(head, head + 4):
        cells = [c.strip() for c in sp.split_row_cells(lines[i])]
        assert len(cells) == 8
        lines[i] = "| " + " | ".join(cells[:width]) + " |"
    path.write_text("\n".join(lines), encoding="utf-8")
    spec = make_spec()
    _t0(spec)["outputs"] = ["src/a|b.py", "src/orchard/", "src/orchard/parse.py (new)", "Outputs/x.md"]
    text = sp.render_all(spec, templates, project_root=_project(tmp_path))[0][
        sp.sprint_plan_path(spec, spec["sprints"][0])]
    section = text.split("\n## Write-Set", 1)[1].split("\n---\n", 1)[0]
    header, _sep, *rows = [sp.split_row_cells(ln) for ln in section.split("\n") if ln.startswith("|")]
    assert [c.strip() for c in header] == ["Path", "Task", "Role", "Action", "Section", "Growth", "KiB", "~Tokens"][:width]
    assert len(rows) == 5  # three of the first task, one each of the next two
    assert all(len(r) == width and all(c.strip() for c in r) for r in rows), rows
    assert rows[0][0].strip() == "`src/a|b.py`"


@pytest.mark.parametrize("width", [2, 5], ids=["two", "shipped"])
def test_every_master_write_sets_row_has_the_header_cell_count(tmp_path, width):
    templates = tmp_path / "t"
    shutil.copytree(TEMPLATES, templates)
    path = templates / "master-plan.md"
    lines = path.read_text(encoding="utf-8").split("\n")
    head = next(i for i, ln in enumerate(lines) if ln.startswith("| Sprint | Write-set |"))
    for i in range(head, head + 4):
        cells = [c.strip() for c in sp.split_row_cells(lines[i])]
        assert len(cells) == 5
        lines[i] = "| " + " | ".join(cells[:width]) + " |"
    path.write_text("\n".join(lines), encoding="utf-8")
    spec = _two_sprint_spec()
    _t0(spec)["outputs"] = ["src/a|b.py", "src/orchard/parse.py (new)"]
    for session in spec["sprints"][1]["sessions"]:
        for task in session["tasks"]:
            task["outputs"] = ["Outputs/x.md"]
    text = sp.render_all(spec, templates, project_root=_project(tmp_path))[0]["QZX-Master-Plan.md"]
    section = text.split("\n### Write-Sets", 1)[1].split("\n### ", 1)[0]
    header, _sep, *rows = [[c.strip() for c in sp.split_row_cells(ln)] for ln in section.split("\n")
                           if ln.startswith("|")]
    assert header == ["Sprint", "Write-set", "Count", "KiB", "~Tokens"][:width]
    assert len(rows) == 2
    assert all(len(r) == width and all(r) for r in rows), rows
    assert rows[0][1].startswith("`src/a|b.py`, ")
    assert rows[1] == ["Sprint-02", "none", "0", "0.0", "~0.0K"][:width]


def _intersection_table(text):
    """The header cells and the data rows of the Computed Write-Target Intersection table, as cell lists."""
    section = text.split("### Computed Write-Target Intersection", 1)[1]
    table = []
    for line in section.split("\n"):
        if line.startswith("|"):
            table.append(line)
        elif table:
            break
    header, _separator, *rows = [[c.strip() for c in sp.split_row_cells(ln)] for ln in table]
    return header, rows


def test_intersection_row_has_one_cell_per_header_column(tmp_path):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"] = [
        _task(1, "ParseRows", "Sonnet", [], ["src/orchard/parse.py"]),
        _task(2, "IndexRows", "Opus", [], ["src/orchard/index.py"]),
        _task(3, "CheckRows", "Sonnet", [1, 2], ["Outputs/QZX-check.md"])]
    files = sp.render_all(spec, TEMPLATES, project_root=tmp_path)[0]
    orch = {rel.rsplit("/", 1)[-1]: text for rel, text in files.items() if rel.endswith("-Orchestration.md")}
    header, rows = _intersection_table(orch["QZX-S01-01-Orchestration.md"])
    # The derived cells are keyed by these names. A renamed column would turn a computed cell into a FILL marker.
    assert header == ["Layer", "Members", "Member write-targets", "Intersection", "Reads from a layer-mate's Output",
                      "Allocates from", "Verdict"]
    reads, allocates =header.index("Reads from a layer-mate's Output"), header.index("Allocates from")
    assert [r[0] for r in rows] == ["L1", "L2"]
    assert all(len(r) == len(header) for r in rows), rows
    shared_layer, single_layer = rows
    for at, name in ((reads, "Reads from a layer-mate's Output"), (allocates, "Allocates from")):
        assert shared_layer[at] == f"<!-- FILL: {{{name}}} -->"
    assert single_layer[reads] == "n/a"
    assert single_layer[allocates] == "<!-- FILL: {Allocates from} -->"
    direct_header, direct_rows = _intersection_table(orch["QZX-S01-02-Orchestration.md"])
    assert direct_header == header
    assert direct_rows and all(len(r) == len(header) for r in direct_rows), direct_rows
    assert all(r[reads] == r[allocates] == "n/a" for r in direct_rows)
    assert not any("FILL" in cell for r in direct_rows for cell in r)


INDEX = "src/orchard/index.py"
OWN_OUTPUT = "Sprint-01-LedgerCore/Session-01-ReadPath/Outputs/QZX-a.md"


@pytest.mark.parametrize("first,second,shared", [
    ([INDEX], [f"{INDEX} (rows)"], [INDEX]),
    ([f"{INDEX}:1-9", "b.py"], ["c.py", f"./{INDEX}"], [f"{INDEX}:1-9"]),
    (["src\\orchard\\index.py"], [INDEX], ["src\\orchard\\index.py"]),
    (["Outputs/QZX-a.md"], [f"plans/QZX/{OWN_OUTPUT}"], ["Outputs/QZX-a.md"]),
    ([INDEX, "Outputs/QZX-a.md"], ["Outputs/QZX-a.md", INDEX], ["Outputs/QZX-a.md", INDEX]),  # plain: as before
    (["none"], ["none"], []),  # no path is named
    (["`none (reads only)`", "n/a"], ["none (reads only)", "n/a"], []),
    ([INDEX, f"{INDEX} (rows)"], ["src/orchard/parse.py"], []),  # one task, two spellings
    (["Outputs/QZX-a.md"], [f"plans/QZX/{OWN_OUTPUT.replace('-01-ReadPath', '-02-WritePath')}"], []),
    ([f"plans/QZX/{OWN_OUTPUT}"], [f"plans/ABC/{OWN_OUTPUT}"], []),  # two plans
    ([f"plans/QZX/{OWN_OUTPUT}"], [f"plans/QZX/{OWN_OUTPUT} (rows)"], [f"plans/QZX/{OWN_OUTPUT}"]),
    ([OWN_OUTPUT], [f"plans/QZX/{OWN_OUTPUT}"], [OWN_OUTPUT]),
    (["{planwise_root}/new.md"], ["planwise/new.md"], ["{planwise_root}/new.md"]),
    (["planwise/new.md (a)"], ["{project_root}/planwise/../planwise/new.md"], ["planwise/new.md (a)"]),
    ([f"{INDEX}(helpers)"], [f"{INDEX}:10(helpers)", INDEX], [f"{INDEX}(helpers)"]),
    (["app/(shop)"], ["app", "app/(cart)"], []),
])
def test_two_spellings_in_one_layer_are_not_disjoint(tmp_path, first, second, shared):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"] = [_task(1, "ParseRows", "Sonnet", [], first),
                                                  _task(2, "IndexRows", "Opus", [], second)]
    files = sp.render_all(spec, TEMPLATES, project_root=tmp_path)[0]
    text = next(t for rel, t in files.items() if rel.endswith("S01-01-Orchestration.md"))
    header, rows = _intersection_table(text)
    cells = next(r for r in rows if r[1] == "{1, 2}")
    assert cells[2] == " / ".join(", ".join(f"`{o}`" for o in outs) for outs in (first, second))
    assert cells[3] == (", ".join(f"`{s}`" for s in shared) or "∅")
    assert ("NOT" in cells[header.index("Verdict")]) == bool(shared)


def test_an_absolute_spelling_in_one_layer_is_not_disjoint(tmp_path):
    spec = make_spec()
    spec["sprints"][0]["sessions"][0]["tasks"] = [
        _task(1, "ParseRows", "Sonnet", [], [(tmp_path / "planwise/new.md").as_posix()]),
        _task(2, "IndexRows", "Opus", [], ["planwise/new.md"])]
    files = sp.render_all(spec, TEMPLATES, project_root=tmp_path)[0]
    text = next(t for rel, t in files.items() if rel.endswith("S01-01-Orchestration.md"))
    assert "NOT disjoint" in next(ln for ln in text.split("\n") if ln.startswith("| L1 | {1, 2} |"))


def test_the_overhead_note_holds_no_unfilled_figure(rendered):
    orchestrations = {rel: text for rel, text in rendered.items() if rel.endswith("-Orchestration.md")}
    assert orchestrations
    for rel, text in orchestrations.items():
        with_note = [ln for ln in text.split("\n") if "Subagent overhead" in ln]
        assert with_note, rel
        assert "~{R}K" not in text, rel
        assert "measured {YYYY-MM-DD}" not in text, rel


def test_role_expands_the_root_placeholders(tmp_path):
    root = _project(tmp_path)
    (root / "planwise").mkdir()
    (root / "planwise/notes.md").write_text("A note.\n", encoding="utf-8")
    spec = _spec_with_rows()
    sprint = spec["sprints"][0]
    session = sprint["sessions"][0]

    def role(output, path):
        return sp.role_for(path, {"outputs": [output]}, sprint, session, root)

    for braced, plain, expected in (("{planwise_root}/notes.md", "planwise/notes.md", "EDIT"),
                                    ("{project_root}/src/orchard/ledger.py", "src/orchard/ledger.py", "EDIT"),
                                    ("{planwise_root}/new.md", "planwise/new.md", "CREATE"),
                                    ("{plugin_root}/templates/task-file.md",
                                     (TEMPLATES / "task-file.md").as_posix(), "EDIT"),
                                    ("{plugin_root}/templates/absent.md",
                                     (TEMPLATES / "absent.md").as_posix(), "CREATE")):
        got = [role(a, b) for a in (braced, plain) for b in (braced, plain)]
        assert got == [expected] * 4, braced


@pytest.mark.parametrize("role_at", [None, 2, 4], ids=["five", "moved", "shipped"])
def test_the_role_cell_follows_the_template_header(tmp_path, role_at):
    templates = tmp_path / "t"
    shutil.copytree(TEMPLATES, templates)
    path = templates / "task-file.md"
    lines = path.read_text(encoding="utf-8").split("\n")
    head = next(i for i, ln in enumerate(lines) if ln.startswith("| Priority | File | KiB |"))
    for i in range(head, head + 7):
        cells = [c.strip() for c in sp.split_row_cells(lines[i])]
        role = cells.pop(4)
        if role_at is not None:
            cells.insert(role_at, role)
        lines[i] = "| " + " | ".join(cells) + " |"
    path.write_text("\n".join(lines), encoding="utf-8")
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW)
    text = sp.render_all(spec, templates, project_root=_project(tmp_path))[0][TASK_REL]
    table = [ln for ln in text.split("\n## Required Context", 1)[1].split("\n**Context subtotal:**", 1)[0].split("\n")
             if ln.startswith("|")]
    header, _sep, *rows = [[c.strip() for c in sp.split_row_cells(ln)] for ln in table]
    assert len(rows) == 4  # path, span, command, self
    assert {len(r) for r in rows} == {len(header)} == {5 if role_at is None else 6}
    assert [r[header.index("Role")] for r in rows] == ["READ"] * 4 if role_at is not None else "Role" not in header
    assert rows[-1][header.index("Purpose")].startswith("this task file")


def test_write_back_prices_every_row_of_a_rendered_task_and_keeps_role(tmp_path):
    root = _project(tmp_path)
    spec = _spec_with_rows(SPAN_ROW, COMMAND_ROW, PIPE_COMMAND_ROW)
    _t0(spec)["outputs"] = ["src/orchard/ledger.py"]
    text = sp.render_all(spec, TEMPLATES, project_root=root)[0][TASK_REL]
    after, report = _write_back(root, text.replace("<!-- FILL: {O} -->", "2").replace("<!-- FILL: {W} -->", "1"))
    assert (report["errors"], report["unreadable"]) == ([], [])
    assert [r["reason"] for r in report["left"]] == ["command corpus"] * 2  # each keeps its dry-run figure
    header, rows = _context_rows(after)
    ledger = rows["`src/orchard/ledger.py`"]
    assert ledger[header.index("KiB")].strip() == sp._fmt_kib((root / "src/orchard/ledger.py").stat().st_size)
    assert ledger[header.index("Role")].strip() == "EDIT"
    own = rows[f"`{Path(TASK_REL).name}`"]
    assert own[header.index("KiB")].strip() == sp._fmt_kib(len(after.encode("utf-8")))


# Rows copied from a task file the five-column renderer wrote, with the two subtotal fills answered.
OLD_SHAPE_TASK = """# Task: Sonnet-ParseRows

**Task ID:** QZX-S01-01-01
**Agent:** Sonnet
**Estimated Tokens:** ~21K

## Required Context <!-- REQUIRED -->

| Priority | File | KiB | ~Tokens | Purpose |
|----------|------|----:|--------:|---------|
| 1 | `src/orchard/ledger.py` | 4.0 | ~1.5K | the module |
| 2 | `docs/orchard-guide.md` lines 10-40 | 2.0 | ~0.8K | the ledger rules — span row, see the resolution comment below |
| 4 | `QZX-S01-01-01-Sonnet-ParseRows.md` | 28.5 | ~11.2K | this task file — self row, measured by the write-back after the last edit |

**Context subtotal:** ~13.5K (reads — the sum of the ~Tokens column) + ~2K (output) + ~1K (working) = **~21K total**
"""


def test_a_five_column_task_file_still_prices_every_row(tmp_path):
    root = _project(tmp_path)
    after, report = _write_back(root, OLD_SHAPE_TASK)
    assert (report["errors"], report["left"], report["unreadable"]) == ([], [], [])
    header, rows = _context_rows(after)
    assert header == ["Priority", "File", "KiB", "~Tokens", "Purpose"]  # the write-back adds no column
    span_bytes = sum(map(len, (root / "docs/orchard-guide.md").read_bytes().splitlines(keepends=True)[9:40]))
    sizes = {"`src/orchard/ledger.py`": (root / "src/orchard/ledger.py").stat().st_size,
             "`docs/orchard-guide.md` lines 10-40": span_bytes,
             f"`{Path(TASK_REL).name}`": len(after.encode("utf-8"))}
    assert {name: cells[2].strip() for name, cells in rows.items()} == {n: sp._fmt_kib(s) for n, s in sizes.items()}
    parsed = tss.parse_required_context(after)
    assert [r["file_cell"] for r in parsed] == list(sizes)
    plan, task = root / "plans/QZX", root / "plans/QZX" / TASK_REL
    assert all(tsw.price_row(r["file_cell"], task, plan, root, "sonnet")["priced"] for r in parsed)
