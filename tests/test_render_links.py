"""Tests for scripts/render_links.py: the links between plan files, the links in free text, and the date and the change log of a plan file."""

import copy
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import plan_fields as pf
import render_links as rl
import scaffold_plan as sp
import scaffold_render as sr
from parse_plans import read_master_plan_fields
from test_plan_fields import Sample, _write
from test_render_rows import (
    MASTER,
    ORCHESTRATION,
    PARSE,
    PLAN,
    REPORT,
    SPRINT_PLAN,
    make_meta,
    pairs_of,
    table_under,
)
from test_scaffold_plan import TEMPLATES, make_spec

RECOVERY = ORCHESTRATION.replace("Orchestration", "Recovery")
LINK_RE = re.compile(r"\[[^\]]*\]\((<[^<>]*>|[^()\s]*)\)")


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def build(sample, changes=None, date="2030-01-15", write=False):
    """(the merged spec, the files). `write` puts them below the plan folder, as a build does."""
    spec, errors = sample.derived()
    assert errors == []
    files, _rec = sp.render_all(pf.to_core(spec, sample.root), TEMPLATES, date=date, project_root=sample.root, plan_dir=sample.root / PLAN,
                                fields=spec, changes=changes)
    if write:
        for rel, text in files.items():
            (sample.root / PLAN / rel).parent.mkdir(parents=True, exist_ok=True)
            (sample.root / PLAN / rel).write_bytes(text.encode("utf-8"))
    return spec, files


# ---- the links between plan files

def test_each_link_leads_to_a_file_or_says_that_nobody_wrote_it(sample):
    sample.spec["sprints"][0]["purpose"] = "Read {link:docs/orchard-guide.md#ledger} and {link:docs/later.md}."
    sample.task["steps"][0]["reads"][0]["for"] = "The format of [the guide](docs/orchard-guide.md)"
    sample.spec["sprints"][0]["sources"] = [{"number": 1, "path": "docs/index-notes.md", "use": "primary"}]
    _spec, files = build(sample, write=True)
    seen = 0
    for rel, text in files.items():
        for line in text.split("\n"):
            for target in LINK_RE.findall(line):
                if target == "path" and "FILL" in line:
                    continue
                path = (sample.root / PLAN / rel).parent / target.strip("<>").partition("#")[0]
                assert path.exists() or rl.NOT_WRITTEN in line, (rel, line)
                seen += 1
    assert seen > 12
    assert not any("{link:" in text for text in files.values())


def test_the_parents_and_the_children_have_links(sample):
    _spec, files = build(sample)
    assert table_under(files[MASTER], "| Sprint | Name |")[1][:2] == ["01", f"[LedgerCore]({SPRINT_PLAN})"]
    rows = table_under(files[SPRINT_PLAN], "| Session | ID |")
    assert rows[1][:4] == ["1", "QZX-S01-01", "[ReadPath](Session-01-ReadPath/QZX-S01-01-Orchestration.md)", "Read the ledger"]
    assert dict(pairs_of(files[SPRINT_PLAN]))["links"] == ["**Master Plan:** [QZX-Master-Plan.md](../QZX-Master-Plan.md)"]
    parent = "**Orchestration:** [QZX-S01-01-Orchestration.md](QZX-S01-01-Orchestration.md)"
    assert dict(pairs_of(files[RECOVERY]))["links"] == [parent]
    assert dict(pairs_of(files[PARSE]))["links"] == [
        parent, "**Status:** see step 1 in [QZX-S01-01-Recovery.md](QZX-S01-01-Recovery.md#step-completion-status)"]
    assert all("**Review:** not reviewed" in text for rel, text in files.items() if rel.endswith(".md"))


def test_the_execution_input_waits_for_its_file(sample):
    sample.spec["sprints"][0]["sources"] = [{"number": 1, "path": "docs/index-notes.md", "use": "primary"}]
    _spec, files = build(sample)
    assert dict(pairs_of(files[SPRINT_PLAN]))["links"][1] == "**Execution Input:** `QZX-S01-Execution-Input.md` (not written yet)"
    _write(sample.root, PLAN / "Sprint-01-LedgerCore/QZX-S01-Execution-Input.md")
    _spec, files = build(sample)
    assert dict(pairs_of(files[SPRINT_PLAN]))["links"][1] == "**Execution Input:** [QZX-S01-Execution-Input.md](QZX-S01-Execution-Input.md)"


def test_a_meta_plan_links_its_files(sample):
    make_meta(sample)
    _spec, files = build(sample)
    targets = [target.partition("#")[0] for rel, text in files.items() for target in LINK_RE.findall("\n".join(dict(pairs_of(text)).get("links", [])))]
    assert targets and {Path(target).name for target in targets} <= {Path(rel).name for rel in files}


# ---- the links in free text

@pytest.fixture
def around(sample):
    """(the merged spec, the path of a task file of the plan)."""
    return sample.merged(), sample.root / PLAN / REPORT


def test_a_link_starts_at_the_folder_of_the_written_file(sample, around):
    spec, written = around
    up = "../" * 5

    def text(typed, **more):
        return pf.substitute(typed, spec, root=sample.root, written=written, **more)

    assert text("Read {link:docs/orchard-guide.md}.") == (f"Read [docs/orchard-guide.md]({up}docs/orchard-guide.md).", [])
    assert text("Read [the guide](docs/orchard-guide.md#ledger).")[0] == f"Read [the guide]({up}docs/orchard-guide.md#ledger)."
    assert text("Read {link:docs/orchard-guide.md#ledger}.")[0] == f"Read [docs/orchard-guide.md#ledger]({up}docs/orchard-guide.md#ledger)."
    assert text("{link:docs}")[0] == f"[docs]({up}docs)"
    assert text(r"{link:docs\orchard-guide.md}")[0] == f"[docs/orchard-guide.md]({up}docs/orchard-guide.md)"
    assert text(f"{{link:{(sample.root / 'docs/index-notes.md').as_posix()}}}")[0] == f"[docs/index-notes.md]({up}docs/index-notes.md)"


def test_a_folder_with_a_blank_keeps_its_link_whole(sample, around):
    spec, written = around
    _write(sample.root, "old docs/row (1).md")
    target = f"<{'../' * 5}old docs/row (1).md>"
    for typed, name in (("{link:old docs/row (1).md}", "old docs/row (1).md"), ("[a](<old docs/row (1).md>)", "a")):
        assert pf.substitute(typed, spec, root=sample.root, written=written) == (f"[{name}]({target})", [])
    _write(sample.root, "old docs/plain.md")
    assert pf.substitute("[a](old%20docs/plain.md)", spec, root=sample.root, written=written)[0] == f"[a](<{'../' * 5}old docs/plain.md>)"


def test_a_file_that_nobody_wrote_says_so(sample, around):
    spec, written = around

    def text(typed):
        return pf.substitute(typed, spec, root=sample.root, written=written)[0]

    assert text("{link:docs/gone.md}") == "`docs/gone.md` (not written yet)"
    assert text("[the notes](docs/gone.md)") == "the notes, `docs/gone.md` (not written yet)"
    # An output of the plan has its place already, and so does a plan file.
    assert text("{link:docs/parse-notes.md}") == f"[docs/parse-notes.md]({'../' * 5}docs/parse-notes.md) (not written yet)"
    assert text("{link:Outputs/report.md}") == "[Outputs/report.md](Outputs/report.md) (not written yet)"
    assert text(f"[the plan]({(PLAN / MASTER).as_posix()})") == "[the plan](../../QZX-Master-Plan.md)"


@pytest.mark.parametrize("text", [
    "See [the page](https://example.org/a.md).", "See [below](#rows).", "Take rows[0](x) of it.", "Write `{link:docs/index-notes.md}` there.",
    "Write `[a](docs/index-notes.md)` there.", "Mail [us](mailto:a@example.org)."])
def test_what_is_no_link_to_a_local_file_stays(sample, around, text):
    spec, written = around
    assert pf.substitute(text, spec, root=sample.root, written=written) == (text, [])
    assert pf.substitute(text, spec, root=sample.root) == (text, [])


def test_without_the_written_file_the_link_waits_for_it(sample, around):
    spec, written = around
    waiting = pf.substitute("See {link:docs/index-notes.md} and [it](docs/index-notes.md).", spec, root=sample.root)
    assert waiting == ("See {link:docs/index-notes.md} and [it]({link:docs/index-notes.md}).", [])
    assert pf.substitute(waiting[0], spec, root=sample.root) == waiting
    assert pf.substitute(waiting[0], spec, root=sample.root, written=written)[0].count("../docs/index-notes.md)") == 2


def test_a_command_holds_no_link(sample, around):
    spec, written = around
    _text, errors = pf.substitute("cat {link:docs/index-notes.md}", spec, command=True, root=sample.root, written=written)
    assert len(errors) == 1 and "names nothing" in errors[0]
    text = "grep '[a](docs/index-notes.md)' x.md"
    assert pf.substitute(text, spec, command=True, root=sample.root, written=written) == (text, [])


def test_a_link_in_a_table_cell_and_the_value_of_a_fact(sample):
    sample.spec["facts"].append({"id": "guide", "kind": "value", "value": "docs/orchard-guide.md", "from": "assumption"})
    sample.spec["items"][0]["statement"] = "Follow {link:{fact:guide}}."
    _spec, files = build(sample)
    assert table_under(files[MASTER], "| ID | Decision |")[1][1] == "Follow [docs/orchard-guide.md](../../../docs/orchard-guide.md)."


@pytest.mark.parametrize(("typed", "written_text"), [
    ("Read [`index.py`](src/orchard/index.py) first.", "Read [`index.py`](UPsrc/orchard/index.py) first."),
    ("[the `index.py` file](src/orchard/index.py)", "[the `index.py` file](UPsrc/orchard/index.py)"),
    ('[a](docs/index-notes.md "the (one)")', '[a](UPdocs/index-notes.md "the (one)")'),
    (r"[a\]](docs/index-notes.md)", r"[a\]](UPdocs/index-notes.md)"), (r"[a\](docs/index-notes.md)", r"[a\](docs/index-notes.md)"),
    ("[![p](docs/index-notes.md)](docs/orchard-guide.md)", "[![p](UPdocs/index-notes.md)](UPdocs/orchard-guide.md)"),
    ("[a [b] `]`](docs/index-notes.md)", "[a [b] `]`](UPdocs/index-notes.md)"),
    ("[see {link:docs/index-notes.md}](docs/orchard-guide.md)", "[see docs/index-notes.md](UPdocs/orchard-guide.md)"),
    ("[a]({link:docs/orchard-guide.md}#ledger)", "[a](UPdocs/orchard-guide.md#ledger)"),
    ("[a name\nin two lines](docs/index-notes.md)", "[a name\nin two lines](UPdocs/index-notes.md)"),
    ("`[a` and [b](docs/index-notes.md) and `c]`", "`[a` and [b](UPdocs/index-notes.md) and `c]`"),
])
def test_the_name_and_the_title_of_a_link_can_hold_any_mark(sample, around, typed, written_text):
    spec, written = around
    waiting = pf.substitute(typed, spec, root=sample.root)[0]
    for text in (typed, waiting):
        assert pf.substitute(text, spec, root=sample.root, written=written) == (written_text.replace("UP", "../" * 5), [])


def test_a_link_can_name_a_line_of_its_file(sample, around):
    spec, written = around
    up = "../" * 5
    for typed, wanted in (("[a](src/orchard/index.py:12)", f"[a]({up}src/orchard/index.py#L12)"), ("[a](src/orchard/index.py:3-9)", f"[a]({up}src/orchard/index.py#L3-L9)"),
                          ("{link:src/orchard/index.py:12}", f"[src/orchard/index.py:12]({up}src/orchard/index.py#L12)"),
                          ("[a](src/gone.py:12)", "a, `src/gone.py:12` (not written yet)"), ("[a](notes.md:12)", f"[a]({up}notes.md#L12)")):
        _write(sample.root, "notes.md")
        assert pf.substitute(typed, spec, root=sample.root, written=written)[0] == wanted


def test_a_target_without_an_ending_that_stands_below_the_root_is_a_link(sample):
    _write(sample.root, "LICENSE")
    sample.spec["items"][0]["statement"] = "Keep [the terms](LICENSE) and [the notes](docs), not rows[0](x)."
    _spec, files = build(sample)
    assert table_under(files[MASTER], "| ID | Decision |")[1][1] == "Keep [the terms](../../../LICENSE) and [the notes](../../../docs), not rows[0](x)."


@pytest.mark.parametrize("text", [
    "- A step:\n\n  ```text\n  LINK\n  ```", "> Quoted:\n> ```\n> LINK\n> ```", "> > ```\n> > LINK\n> > ```", "- ```text\n  LINK\n  ```", "1. A\n\n   > ```\n   > LINK\n   > ```",
    "````\n```\nLINK\n````"])
def test_a_fence_in_a_quote_or_a_list_holds_no_link(sample, around, text):
    spec, written = around
    for link in ("[a](docs/index-notes.md)", "{link:docs/index-notes.md}"):
        whole = text.replace("LINK", link)
        assert pf.substitute(whole, spec, root=sample.root, written=written) == (whole, [])
        assert pf.substitute(f"{whole}\n\n{{link:docs/index-notes.md}}", spec, root=sample.root, written=written)[0].endswith("../docs/index-notes.md)")


def test_a_fence_that_its_quote_ends_hides_no_later_link(sample, around):
    spec, written = around
    text = pf.substitute("> ```\n> code\n\n{link:docs/index-notes.md}\n\n> ```\n> code", spec, root=sample.root, written=written)[0]
    assert "../docs/index-notes.md)" in text


def test_the_files_of_an_old_plan_with_a_new_session_hold_no_waiting_link(sample):
    late = {**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2, "objective": "See [guide](docs/orchard-guide.md) and {link:docs/index-notes.md}."}
    late["tasks"][0]["title"] = "Read {link:docs/index-notes.md}"
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    sample.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    _write(sample.root, "src/orchard/ledger.py")
    (sample.root / "docs/parse-notes.md").write_text("## Row Format\n", encoding="utf-8")
    _spec, files = build(sample)
    assert not [rel for rel, text in files.items() if "{link:" in text]
    up = "../" * 4
    assert files[SPRINT_PLAN].count(f"See [guide]({up}docs/orchard-guide.md) and [docs/index-notes.md]({up}docs/index-notes.md).") == 2


# ---- the date and the change log

def added(*names, tasks=()):
    return [{"field": f"plan.items[{name}]", "old": None, "new": {"id": name}, "tasks": list(tasks)} for name in names]


def change_rows(files):
    return table_under(files[SPRINT_PLAN], "| Date | Change |")[1:]


def footer(files):
    return next(line for line in reversed(files[MASTER].split("\n")) if line.startswith("*Last Updated:"))


def add_decisions(sample, *numbers):
    sample.spec["items"] += [{"id": f"D{n}", "kind": "decision", "statement": f"Rule {n}.", "reason": "One writer", "reason_from": "own judgment",
                              "tasks": ["QZX-S01-01-01"]} for n in numbers]


FIRST = ["2030-01-15", "Sprint plan created", "Claude"]


def test_a_build_that_adds_ten_decisions_writes_one_row(sample):
    build(sample, write=True)
    add_decisions(sample, *range(26, 36))
    sample.index["outputs"][0]["adds_bytes"] = 500
    _spec, files = build(sample, added(*(f"D{n}" for n in range(35, 25, -1))), date="2030-02-01", write=True)
    assert footer(files) == "*Last Updated: 2030-02-01 (D26 to D35 added)*"
    assert change_rows(files) == [FIRST, ["2030-02-01", "D26 to D35 added", "build"]]
    # The next build changes nothing, on another day and with the old record.
    _spec, again = build(sample, added("D26"), date="2030-03-01")
    assert (footer(again), change_rows(again)) == (footer(files), change_rows(files))
    _spec, again = build(sample, [], date="2030-02-01")
    assert (footer(again), change_rows(again)) == (footer(files), change_rows(files))


def test_a_file_whose_text_stays_keeps_its_log(sample):
    build(sample, write=True)
    add_decisions(sample, 2)
    _spec, files = build(sample, added("D2"), date="2030-02-01")
    assert footer(files) == "*Last Updated: 2030-02-01 (D2 added)*"
    assert change_rows(files) == [FIRST]


def test_the_older_rows_stay_also_with_the_line_ends_of_windows(sample):
    build(sample, write=True)
    path = sample.root / PLAN / SPRINT_PLAN
    path.write_bytes(path.read_bytes().replace(b"| Claude |\n", b"| Claude |\n| 2030-01-20 | By hand \\| twice | Ann |\n").replace(b"\n", b"\r\n"))
    _spec, files = build(sample, [], date="2030-02-01")
    assert "\r" not in files[SPRINT_PLAN]
    kept = [FIRST, ["2030-01-20", "By hand | twice", "Ann"]]
    assert [[cell.replace("\\|", "|") for cell in row] for row in change_rows(files)] == kept
    sample.index["outputs"][0]["adds_bytes"] = 500
    field = "S01-01.tasks[2].outputs[docs/index-notes.md].adds_bytes"
    _spec, files = build(sample, [{"field": field, "old": 400, "new": 500, "tasks": []}], date="2030-02-01")
    assert len(change_rows(files)) == 3
    assert change_rows(files)[2] == ["2030-02-01", "S01-01 task 2 output docs/index-notes.md: `adds_bytes` changed", "build"]


def test_a_file_that_does_not_exist_yet_has_the_row_of_the_template(sample):
    _spec, files = build(sample, added("D1"), date="2030-02-01")
    assert change_rows(files) == [["2030-02-01", "Sprint plan created", "Claude"]]
    assert footer(files) == "*Last Updated: 2030-02-01*"


def test_the_index_reads_the_new_date(sample):
    build(sample, write=True)
    add_decisions(sample, 2)
    build(sample, added("D2"), date="2030-02-01", write=True)
    assert read_master_plan_fields(sample.root / PLAN / MASTER).last_updated == "2030-02-01"


@pytest.mark.parametrize(("names", "told"), [
    (["D26", "D27", "D28", "D30", "D31"], "D26 to D28, D30, D31 added"), (["D9", "D10", "D11"], "D9 to D11 added"), (["D1"], "D1 added"),
    (["R1", "D1", "D1"], "D1, R1 added"), (["S01-01.N1", "S01-01.N2", "S01-01.N3"], "S01-01.N1 to S01-01.N3 added"), (["D09", "D10", "D11"], "D09 to D11 added"),
    (["D9", "D010"], "D9, D010 added"), (["Rows"], "Rows added")])
def test_a_range_names_only_what_the_record_holds(names, told):
    assert rl.told_changes(added(*names)) == told


def test_the_changed_keys_of_one_object_stand_together():
    rows = [{"field": f"plan.items[D{n}].{key}", "old": "a", "new": "b", "tasks": []} for n in (3, 4, 5) for key in ("statement", "reason")]
    assert rl.told_changes([*added("D7"), *rows]) == "D7 added; D3 to D5: `statement`, `reason` changed"
    assert rl.told_changes([{"field": "plan.vision", "old": "a", "new": "b"}]) == "the plan: `vision` changed"
    assert rl.told_changes([{"field": "plan.items[D3].source.part", "old": "a", "new": "b"}]) == "D3: `source.part` changed"
    assert rl.told_changes([{"field": "S01-01.tasks[1].steps[3]", "old": None, "new": {}}]) == "S01-01 task 1 step 3 added"


def test_a_sprint_names_only_its_own_changes():
    rows = [*added("D1", tasks=["QZX-S01-01-01"]), *added("D2", tasks=["QZX-S02-01-01"]), *added("D3"),
            {"field": "S02.purpose", "old": "a", "new": "b", "tasks": []}, {"field": "S01-02.objective", "old": "a", "new": "b", "tasks": []}]
    assert rl.told_changes(rows, 1) == "D1, D3 added; S01-02: `objective` changed"
    assert rl.told_changes(rows, 2) == "D2, D3 added; S02: `purpose` changed"


def test_a_measured_figure_is_no_change_and_a_typed_one_is():
    head = "<!-- from: write_set -->\n| Path | Role | Growth | KiB | ~Tokens |\n|---|---|---|---|---|\n"
    mean = "`a.md` (create, adds {0} bytes, from 30 lines x {1} bytes, the mean line of the {2} files with the ending “.md”, such as “b.md”)"
    text = "**Estimated Tokens:** ~{3}K total\n" + head + f"| {mean} | CREATE{{4}} | {{0}} bytes | {{1}} | ~{{3}}K |\n| `b.md` (edit, adds 40 bytes) | EDIT | 40 bytes | 1.0 | ~1K |\n<!-- /from: write_set -->\n\n*Last Updated: 2030-01-15*"
    old, new = text.format(270, 9, 2, 95, " (plan-time estimate)"), text.format(1561, 52, 11, "1,203.5", "")
    assert rl.logged(new, old, [], "2030-02-01").endswith("\n*Last Updated: 2030-01-15*")
    assert rl.logged(new.replace("40 bytes", "50 bytes"), old, [], "2030-02-01").endswith("2030-02-01 (text changed, and the record names no field)*")


def _text_change(sample, change, date="2030-02-01"):
    """(the date line, the rows of the log) behind a first build, `change` and a second build whose record names no field."""
    build(sample, write=True)
    change()
    _spec, files = build(sample, [], date=date)
    return footer(files), change_rows(files)


UNCHANGED = ("*Last Updated: 2030-01-15*", [FIRST])
SAID = "text changed, and the record names no field"
NEW_FOOTER, NEW_ROW = f"*Last Updated: 2030-02-01 ({SAID})*", ["2030-02-01", SAID, "build"]


@pytest.mark.parametrize(("old", "new"), [("30 lines", "300 lines"), ("0.5 x docs/orchard-guide.md", "0.6 x docs/orchard-guide.md"), (400, 500),
                                          ("30 lines like docs/orchard-guide.md", "30 lines like docs/index-notes.md")])
def test_a_changed_typed_growth_gets_its_row(sample, old, new):
    for name in ("docs/orchard-guide.md", "docs/index-notes.md"):
        (sample.root / name).write_text("## Ledger\n\nA crate takes two lines\n" * 9, encoding="utf-8")
    out = sample.task["outputs"][1]
    out.update(adds_bytes=old, **({"size_from": "arithmetic"} if isinstance(old, int) else {}))
    assert _text_change(sample, lambda: out.update(adds_bytes=new)) == (NEW_FOOTER, [FIRST, NEW_ROW])


@pytest.mark.parametrize(("grown", "where"), [
    ("20 lines", "index"), ("20 lines like docs/orchard-guide.md", "index"), ("20 lines", "task"), ("20 lines like docs/orchard-guide.md", "task"), ("0.5 x docs/orchard-guide.md", "task"),
    ("1.5 x docs/index-notes.md", "index")])
def test_a_file_that_grew_on_the_disk_is_no_change(sample, grown, where):
    guide, notes = sample.root / "docs/orchard-guide.md", sample.root / "docs/index-notes.md"
    out = sample.index["outputs"][0] if where == "index" else sample.task["outputs"][1]
    out.pop("size_from", None)
    out["adds_bytes"] = grown

    def grow():
        for file in (guide, notes):
            file.write_text(file.read_text(encoding="utf-8") + "A line that is longer than each line above it, and longer again.\n" * 400, encoding="utf-8")

    sizes = [table_under(build(sample)[1][SPRINT_PLAN], "| Path | Task |")]
    assert _text_change(sample, grow) == UNCHANGED
    sizes.append(table_under(build(sample)[1][SPRINT_PLAN], "| Path | Task |"))
    assert sizes[0] != sizes[1]


@pytest.mark.parametrize(("old", "new"), [
    ("Keep the ledger below ~40K tokens.", "Keep the ledger below ~60K tokens."), ("Freeze on 2030-01-20 at the latest.", "Freeze on 2030-02-01."),
    ("It adds 9 bytes, from 3 lines x 3 bytes, the mean line of a.", "It adds 8 bytes, from 3 lines x 3 bytes, the mean line of a."), ("A (plan-time estimate)", "A")])
def test_a_typed_text_that_looks_measured_is_a_change(sample, old, new):
    sample.spec["items"][0]["statement"] = old
    assert _text_change(sample, lambda: sample.spec["items"][0].update(statement=new)) == (NEW_FOOTER, [FIRST, NEW_ROW])


def test_a_typed_figure_of_an_objective_is_a_change(sample):
    session = sample.spec["sprints"][0]["sessions"][0]
    session["objective"] = "Read ~40K"
    assert _text_change(sample, lambda: session.update(objective="Read ~60K"))[1] == [FIRST, NEW_ROW]


def test_each_measured_line_of_a_sprint_plan_is_no_change(sample):
    """The tokens of the header, of the sessions, of the tasks and of the windows move with the files that a task reads."""
    text = build(sample)[1][SPRINT_PLAN]
    moved = re.sub(r"~0K(?= total|\)| \|| \()", "~7K", text).replace("the largest ~7K (main session of QZX-S01-01)", "the largest ~7K (main session of QZX-S01-02)")
    assert moved.count("~7K") >= 6
    assert rl.logged(moved, text, [], "2030-02-01", 1) == moved
    assert rl.logged(moved.replace("over 2 windows", "over 3 windows"), text, [], "2030-02-01", 1).count(SAID) == 1


def test_the_date_of_the_creation_and_that_of_the_build_differ(sample, monkeypatch):
    def dates(files):
        lines = [line for rel in (MASTER, RECOVERY) for line in files[rel].split("\n")]
        return [next(line for line in lines if mark in line) for mark in ("**Created:**", "| CREATED |", "recomputed: ", "**Last Updated:**")]

    def dates_of(files):
        return {rel: re.findall(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text) for rel, text in files.items()}

    created = ["**Created:** 2030-01-15", "| 2030-01-15 | - | CREATED | Recovery file initialized |"]
    _spec, files = build(sample, date="2030-01-20", write=True)
    assert dates(files) == [*created, "recomputed: 2030-01-20.", "**Last Updated:** 2030-01-20"]
    # An unchanged plan moves no date in any file.
    _spec, again = build(sample, date="2030-03-01")
    assert dates_of(again) == dates_of(files)
    monkeypatch.setattr(sr, "_today", lambda: "2030-04-01")
    assert dates_of(build(sample, date=None)[1]) == dates_of(files)
    add_decisions(sample, 2)
    _spec, files = build(sample, added("D2"), date=None)
    assert footer(files) == "*Last Updated: 2030-04-01 (D2 added)*"
    assert dates(files)[:3] == [*created, "recomputed: 2030-04-01."]
    # A Recovery file whose own text changed gets the new date.
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["name"] = "ReadRows"
    assert dates(build(sample, date=None)[1])[1:] == [created[1], "recomputed: 2030-04-01.", "**Last Updated:** 2030-04-01"]


def test_a_typed_date_of_a_task_file_is_kept(sample):
    sample.task["steps"][0]["text"] = "Freeze on 2030-01-20."
    build(sample, write=True)
    sample.task["steps"][0]["text"] = "Freeze on 2030-02-01."
    assert "Freeze on 2030-02-01." in build(sample, date="2030-02-01")[1][PARSE]


@pytest.mark.parametrize("rows", ["\n| 2030-01-20 | By hand | Ann |\n", " | 2030-01-20 | By hand | Ann |\n", "\n  | 2030-01-20 | By hand | Ann |\n\n"])
def test_a_row_by_hand_stays_wherever_it_stands(sample, rows):
    build(sample, write=True)
    path = sample.root / PLAN / SPRINT_PLAN
    path.write_bytes(path.read_bytes().replace(b"| Claude |\n", b"| Claude |\n" + rows.encode()))
    kept = [FIRST, ["2030-01-20", "By hand", "Ann"]]
    _spec, files = build(sample, [], date="2030-02-01")
    assert change_rows(files) == kept
    sample.index["outputs"][0]["adds_bytes"] = 500
    assert change_rows(build(sample, [], date="2030-02-01")[1]) == [*kept, NEW_ROW]


@pytest.mark.parametrize(("field", "told"), [
    ("plan.dependencies[QZX2]", "dependency QZX2 added"), ("plan.replies[1]", "reply 1 added"), ("S01-01.tasks[1].criteria[C1].checks[2]", "S01-01 task 1 criterion C1 check 2 added"),
    ("S01-01.tasks[1].depends_on[2]", "S01-01 task 1 dependency 2 added"), ("S01-01.tasks[1].outputs[a.md].holds[## Rows]", "S01-01 task 1 output a.md part ## Rows added"),
    ("S01-01.tasks[1].omit_sections[Claims]", "S01-01 task 1 omission Claims added"), ("S01-01.gates[G1]", "S01-01 gate G1 added")])
def test_the_name_of_an_object_is_a_singular(field, told):
    assert rl.told_changes([{"field": field, "old": None, "new": {}}]) == told


@pytest.mark.parametrize("changes", [None, [], "text", [None, 7, {}, {"field": None}, {"field": 7}]])
def test_a_record_without_a_field_says_so(changes):
    assert rl.told_changes(changes) == "text changed, and the record names no field"


def test_a_long_list_stays_short_in_the_line_of_the_master_plan(sample):
    build(sample, write=True)
    add_decisions(sample, 2)
    rows = [{"field": f"plan.items[Item{'x' * n}].reason", "old": "a", "new": "b"} for n in range(1, 30)]
    _spec, files = build(sample, rows, date="2030-02-01")
    note = re.fullmatch(r"\*Last Updated: 2030-02-01 \((.*)\)\*", footer(files))[1]
    assert len(note) <= 120 and note.startswith("Itemx: `reason` changed; ") and re.search(r" and \d+ more$", note)
    assert rl.told_changes(added("x" * 200, "y"), limit=120) == "2 changes"


def test_the_last_text_of_a_build_decides(sample):
    """A caller that places bodies calls `logged` again with the text that it writes."""
    _spec, files = build(sample, write=True)
    old = files[SPRINT_PLAN].replace("<!-- FILL: {2-3 sentences describing what this sprint accomplishes and its purpose within the larger plan} -->", "The core.")
    assert old != files[SPRINT_PLAN]
    assert rl.logged(files[SPRINT_PLAN], old, [], "2030-02-01", 1) == files[SPRINT_PLAN]  # an open marker can stand for any body
    new = rl.logged(old.replace("The core.", "The new core."), old, [], "2030-02-01", 1)
    assert "| 2030-02-01 | text changed, and the record names no field | build |" in new
    assert rl.logged(new, old, [], "2030-02-01", 1) == new
    assert rl.logged(new.replace("The new core.", "The core."), old, [], "2030-02-01", 1) == old
    assert rl.logged(new, None, [], "2030-02-01", 1) == new


def test_a_name_with_a_pipe_breaks_no_row(sample):
    files = build(sample, write=True)[1]
    new = rl.logged(files[SPRINT_PLAN].replace("PLANNED", "OPEN"), files[SPRINT_PLAN], added("a|b\nc"), "2030-02-01", 1)
    assert table_under(new, "| Date | Change |")[2][0] == "2030-02-01"
    assert len(table_under(new, "| Date | Change |")[2]) == 3


def test_a_plan_of_version_1_has_no_new_line(sample):
    spec = make_spec()
    files, _rec = sp.render_all(spec, TEMPLATES, plan_dir=sample.root / PLAN)
    kept = copy.deepcopy(files)
    sr.write_tree(files, sample.root / PLAN)
    again, _rec = sp.render_all(spec, TEMPLATES, date="2030-09-09", plan_dir=sample.root / PLAN, changes=added("D1"))
    assert not any("D1 added" in text for text in again.values())
    env = SimpleNamespace(version=1)
    assert all(rl.finished(text, env) == text for text in kept.values())
