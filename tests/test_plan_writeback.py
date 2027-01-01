"""Tests for scripts/plan_writeback.py: the estimate, the places of a size and the lines of a part that the write-back takes from the fields copies."""

import datetime
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import estimate_reconcile as er
import plan_fields as pf
import plan_price_rules
import plan_writeback as pw
import scaffold_plan as sp
import token_saver_derived as derived
import token_saver_writeback as tsw
from test_plan_fields import Sample, _read, _recovery
from test_render_rows import (
    INDEX,
    MASTER,
    ORCHESTRATION,
    PARSE,
    PLAN,
    REPORT,
    SPRINT_PLAN,
    TEMPLATES,
    make_meta,
)
from test_token_saver_typed import HEADER_RE, NOTES, PART_ROWS, Stand, grown, rows_of
from test_typed_build import Plan, late_session

GUIDE = "docs/orchard-guide.md"
DAY = datetime.date(2031, 5, 6)


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def larger(stand, tokens=20_000):
    """Repair one field: the first task writes this many tokens more. Only its fields copy changes."""
    path = next(stand.plan.rglob("QZX-S01-01-Fields.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    out = data["session"]["tasks"][0]["outputs"][1]
    out.update(adds_bytes=int(tokens * 2.6), size_from="assumption")
    path.write_text(json.dumps(data), encoding="utf-8")


def only_the_first_task_grows(stand):
    """The third task reads what the first one writes. Let it read another file, so that its total stays."""
    stand.sample.report["steps"][0]["reads"] = [_read(GUIDE)]
    stand.build()


def header(stand, rel):
    return Decimal(HEADER_RE.search(text_of(stand, rel))[1])


def text_of(stand, rel):
    return (stand.plan / rel).read_text(encoding="utf-8")


def subtotal_of(stand, rel):
    return next(line for line in text_of(stand, rel).splitlines() if line.startswith("**Context subtotal:**"))


def prices(stand):
    spec = pf.spec_from_copies(stand.plan)
    return [pf.price(spec, session, task, root=stand.root) for sprint in spec["sprints"] for session in sprint["sessions"] for task in session["tasks"]]


def unchanged(stand, *tasks):
    before = stand.bytes()
    assert stand.write_back(*tasks)["written"] == [] and stand.bytes() == before


# ---- the merged spec from the copies

@pytest.mark.parametrize("meta", [False, True])
def test_the_joined_copies_render_the_same_plan_files(tmp_path, meta):
    sample = Sample(tmp_path)
    if meta:
        make_meta(sample)
    (sample.root / "planwise/config.yaml").write_text("project:\n  plans_dir: Plans\nplans: Plans\n", encoding="utf-8")
    sample.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01}"
    sample.hold_parts()
    spec, errors = sample.derived()
    assert errors == []
    folder = tmp_path / "copies"
    for session, rel in zip(spec["sprints"][0]["sessions"], (PARSE, REPORT), strict=True):
        place = folder / Path(rel).parent
        place.mkdir(parents=True)
        (place / f"QZX-S01-{session['number']:02d}-Fields.json").write_text(pf.session_copy(spec, session, root=sample.root), encoding="utf-8")

    def rendered(fields):
        files, _rec = sp.render_all(pf.to_core(fields, sample.root), TEMPLATES, project_root=sample.root, plan_dir=sample.root / PLAN, fields=fields, config=sample.config)
        return {rel: text for rel, text in files.items() if sp.file_kind(rel) in ("master", "sprint")}
    own = rendered(spec)
    assert {sp.file_kind(rel) for rel in own} == {"master", "sprint"} and rendered(pf.spec_from_copies(folder)) == own


# ---- the estimate of a task

def test_a_repair_of_an_output_moves_each_total(sample):
    stand = Stand(sample)
    only_the_first_task_grows(stand)
    stand.write_back()
    old, sprint = header(stand, PARSE), header(stand, SPRINT_PLAN)
    before = prices(stand)[0]["addends"]["output"]
    larger(stand)
    added = prices(stand)[0]["addends"]["output"] - before
    assert added > 18_000
    report = stand.write_back()
    assert report["errors"] == []
    assert abs(header(stand, PARSE) - old - Decimal(added) / 1000) <= Decimal("0.2")
    assert header(stand, SPRINT_PLAN) - sprint == header(stand, PARSE) - old
    assert f"~{header(stand, PARSE)}K" in text_of(stand, ORCHESTRATION)
    unchanged(stand)


def test_the_subtotal_shows_each_addend_and_their_sum_is_the_header(sample):
    stand = Stand(sample)
    larger(stand)
    stand.write_back()
    for rel, found in zip((PARSE, INDEX, REPORT), prices(stand), strict=True):
        line = subtotal_of(stand, rel)
        shown = re.findall(r"~([\d.]+)K \((\w+)", line)
        assert [word for _size, word in shown] == ["working" if name == "work" else name for name in found["addends"]]
        for (size, _word), tokens in zip(shown, found["addends"].values(), strict=True):
            assert abs(Decimal(size) * 1000 - tokens) <= 50
        total = sum(Decimal(size) for size, _word in shown)
        assert total == header(stand, rel) and f"= **~{total}K total**" in line


def test_the_typed_line_wins_over_a_figure_that_somebody_typed(sample):
    stand = Stand(sample)
    stand.write_back()
    right = subtotal_of(stand, INDEX)
    path = stand.plan / INDEX
    path.write_text(text_of(stand, INDEX).replace(right, "**Context subtotal:** ~1K (reads) + ~900K (output) = **~901K total**"), encoding="utf-8", newline="\n")
    stand.write_back()
    assert subtotal_of(stand, INDEX) == right


def test_the_rows_add_up_to_the_addend_of_the_reads(sample):
    stand = Stand(grown(sample))
    larger(stand)
    report = stand.write_back()
    assert [row for row in report["unreadable"] if row["what"] == "Required Context"] == []
    stand.sample.index["steps"][0]["reads"].append(_read("docs/index-notes.md", part='"Keys are sorted."'))
    stand.build()
    (stand.root / "docs/index-notes.md").write_text("Other words.\n" * 4000, encoding="utf-8")
    row, = [row for row in stand.write_back()["unreadable"] if row["what"] == "Required Context"]
    assert re.fullmatch(r"its rows add up to ~[\d.]+K, and the estimate counts ~[\d.]+K for them", row["reason"])


def test_the_reconciler_finds_no_mismatch_behind_a_repair(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    plan.fill()
    plan.run("build")
    plan.plan = plan.out
    larger(plan)
    tasks = [plan.out / rel for rel in (PARSE, INDEX, REPORT)]
    assert tsw.write_estimates(tasks, plan.out, plan.root)["written"]
    assert [line for line in er.reconcile(plan.out, plan.root).lines if "MISMATCH" in line] == []
    assert tsw.write_estimates(tasks, plan.out, plan.root)["written"] == []


OLD_LINE = "**Context subtotal:** ~1K (reads) + ~5K (output) = **~6K total**"


def test_a_folder_without_a_copy_keeps_its_text_byte_for_byte(sample, monkeypatch):
    sample.report["steps"][0]["text"] = "Read the notes within {size:S01} tokens now."
    stand = Stand(sample)
    stand.drop_copies()
    (stand.root / GUIDE).write_text("# Notes\n\n" + "A line.\n" * 9000, encoding="utf-8", newline="\n")
    path = stand.plan / REPORT
    path.write_text(text_of(stand, REPORT).replace(subtotal_of(stand, REPORT), OLD_LINE), encoding="utf-8", newline="\n")
    start = stand.bytes()
    stand.write_back()
    typed = stand.bytes()
    for rel, data in start.items():
        (stand.plan / rel).write_bytes(data)
    for name in ("move_lines", "subtotal", "write_own_sizes", "write_shared_sizes"):
        monkeypatch.setattr(tsw.plan_writeback, name, lambda *_given: None)
    stand.write_back()
    assert stand.bytes() == typed != start
    reads = re.search(r"~([\d.]+)K", subtotal_of(stand, REPORT))[1]
    assert subtotal_of(stand, REPORT).startswith(f"**Context subtotal:** ~{reads}K (reads) + ~5K (output) = ")


@pytest.mark.parametrize("text", ["{", "[]"])
def test_a_copy_that_cannot_be_read_is_an_error_and_no_file_changes(sample, text):
    stand = Stand(sample)
    larger(stand)
    next(stand.plan.rglob("QZX-S01-02-Fields.json")).write_text(text, encoding="utf-8")
    before = stand.bytes()
    report = stand.write_back()
    assert len(report["errors"]) == 1 and "QZX-S01-02-Fields.json" in report["errors"][0]["error"]
    assert report["written"] == [] and stand.bytes() == before


def test_a_price_that_stops_on_a_value_of_a_copy_is_an_error(sample, monkeypatch):
    stand = Stand(sample)
    larger(stand)

    def stops(*_given):
        raise TypeError("a list and no number")
    monkeypatch.setattr(plan_price_rules, "estimate", stops)
    before = stand.bytes()
    report = stand.write_back()
    assert len(report["errors"]) == 1 and "the fields copies of this plan cannot be used: TypeError: a list and no number" in report["errors"][0]["error"]
    assert report["written"] == [] and stand.bytes() == before


# ---- the places of a size

def paired(text):
    """A text of the render, between its two comments."""
    return f"\n<!-- from: extra -->\n{text}\n<!-- /from: extra -->\n"


def test_a_size_in_a_step_follows_the_new_total_in_the_same_run(sample):
    sample.index["steps"][0]["text"] = "Leave room for {size:S01-01-01} beside {size:S01-01-02} in the window."
    sample.report["steps"][0]["text"] = "The first session takes {size:S01-01}, so read less."
    stand = Stand(sample)
    larger(stand, 24_000)
    old = text_of(stand, INDEX)
    report = stand.write_back()
    first, second, _third = (found["total"] for found in prices(stand))

    def told(tokens):
        return f"~{tokens / 1000:.0f}K" if tokens >= 9_950 else f"~{tokens / 1000:.1f}K"
    line = f"Leave room for {told(first)} beside {told(second)} in the window."
    assert line not in old and line in text_of(stand, INDEX)
    assert f"The first session takes {told(first + second)}, so read less." in text_of(stand, REPORT)
    assert {"{size:S01-01-01}", "{size:S01-01}"} <= {change["what"] for change in report["changes"]}
    unchanged(stand)


def test_a_size_in_the_text_of_the_sprint_and_of_an_item_follows_too(sample):
    sample.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    sample.spec["facts"].append({"id": "room", "kind": "text", "value": "at most {size:S01-01} for\nthe | first session", "from": "assumption"})
    sample.task["steps"][0]["text"] = "Keep {fact:room} of the plan."
    stand = Stand(sample)
    larger(stand)
    stand.write_back()
    found = [found["total"] for found in prices(stand)]
    for rel in (MASTER, SPRINT_PLAN.replace("Sprint-Plan", "Sprint-Signoff")):
        assert f"with ~{sum(found) / 1000:.0f}K tokens" in text_of(stand, rel), rel
    assert f"at most ~{sum(found[:2]) / 1000:.0f}K for" in text_of(stand, PARSE)
    unchanged(stand)


def test_the_size_of_a_file_is_the_one_that_the_task_of_the_text_receives(sample):
    text = f"Keep the notes of {{size:{NOTES}}} and {{lines:{NOTES}}} lines short."
    grown(sample)
    sample.index["steps"][0]["text"] = sample.report["steps"][0]["text"] = text
    sample.index["outputs"].append({"path": NOTES, "adds_bytes": 26_000, "size_from": "assumption", "holds": [{"name": "## More", "from": "step 1"}]})
    sample.index["changes"][0]["home"] = ["docs/index-notes.md"]
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": NOTES, "action": "edit"})
    stand = Stand(sample)
    larger(stand, 10_000)
    stand.write_back()
    sizes = [re.search(r"Keep the notes of (~[\d.]+K)", text_of(stand, rel))[1] for rel in (INDEX, REPORT)]
    assert sizes == ["~12K", "~22K"]
    unchanged(stand)


def test_a_short_text_counts_only_when_it_fills_its_line(sample):
    sample.index["steps"][0]["text"] = "Use {size:S01-01-01}."
    stand = Stand(sample)
    path = stand.plan / INDEX
    path.write_text(text_of(stand, INDEX) + paired("Somebody says Use ~1K. Then more.\nUse ~1K.\n| Use ~1K. | x |"), encoding="utf-8", newline="\n")
    stand.write_back()
    size = f"~{prices(stand)[0]['total'] / 1000:.0f}K"
    if prices(stand)[0]["total"] < 9_950:
        size = f"~{prices(stand)[0]['total'] / 1000:.1f}K"
    assert text_of(stand, INDEX).endswith(paired(f"Somebody says Use ~1K. Then more.\nUse {size}.\n| Use {size}. | x |"))


def test_a_text_that_is_only_a_size_is_reported(sample):
    sample.index["steps"][0]["text"] = "{size:S01-01-01}"
    stand = Stand(sample)
    larger(stand)
    report = stand.write_back()
    assert [row["what"] for row in report["unreadable"]] == ["{size:S01-01-01}"]
    assert header(stand, INDEX) == sum(Decimal(size) for size in re.findall(r"~([\d.]+)K \(", subtotal_of(stand, INDEX)))


def test_one_text_with_two_sizes_is_reported_in_a_file_of_neither_task(sample):
    text = f"Keep the notes of {{size:{NOTES}}} short today."
    grown(sample)
    sample.index["steps"][0]["text"] = sample.task["steps"][0]["text"] = text
    stand = Stand(sample)
    orchestration = stand.plan / ORCHESTRATION
    orchestration.write_text(text_of(stand, ORCHESTRATION) + paired("Keep the notes of ~1K short today."), encoding="utf-8", newline="\n")
    report = stand.write_back()
    row, = [row for row in report["unreadable"] if row["what"].startswith("{size:")]
    assert "one text stands for ~" in row["reason"] and "Keep the notes of ~1K short today." in text_of(stand, ORCHESTRATION)


@pytest.mark.parametrize("started", [False, True])
def test_a_recovery_file_of_a_started_session_keeps_its_bytes(sample, started):
    sample.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    stand = Stand(sample)
    recovery = next(stand.plan.rglob("QZX-S01-01-Recovery.md"))
    text = recovery.read_text(encoding="utf-8")
    text = re.sub(r"(\*\*Session Status:\*\*).*", r"\1 " + ("IN_PROGRESS" if started else "NOT_STARTED"), text)
    recovery.write_text(text + paired("Build the core of the ledger with ~1K tokens"), encoding="utf-8", newline="\n")
    before = recovery.read_bytes()
    stand.write_back()
    assert (recovery.read_bytes() == before) is started


def test_a_task_file_that_the_run_does_not_name_stays(sample):
    sample.index["steps"][0]["text"] = "Leave room for {size:S01-01-01} in the window."
    stand = Stand(sample)
    larger(stand)
    before = (stand.plan / INDEX).read_bytes()
    stand.write_back(PARSE)
    assert (stand.plan / INDEX).read_bytes() == before


# ---- the lines of a part

@pytest.fixture
def parts(sample):
    sample.index["steps"][0]["reads"] = [_read(path, part=part) for path, part in PART_ROWS.items()]
    return Stand(sample)


def cells(stand, rel=INDEX):
    return [tsw._cells(line, 6)[1] for line in text_of(stand, rel).split("## Required Context")[1].split("\n## ")[0].splitlines() if re.match(r"\| \d", line)]


def test_the_lines_of_a_moved_part_follow_the_file(parts):
    old = cells(parts)
    (parts.root / GUIDE).write_text("# Notes\n\nOne more.\n\n## Ledger\n\n" + "A crate takes a line.\n" * 200 + "\n## End\n", encoding="utf-8", newline="\n")
    report = parts.write_back()
    now = cells(parts)
    assert f"`{GUIDE}` \u2014 ## Ledger, lines 5 to 207" in now and now != old
    assert any(change["what"].endswith(" File") for change in rows_of(report))
    unchanged(parts)
    parts.build()
    assert cells(parts) == now  # the render writes the same cells


def test_a_part_that_is_gone_keeps_its_cell(parts):
    old = cells(parts)
    (parts.root / GUIDE).write_text("# Notes\n\nNothing.\n", encoding="utf-8")
    parts.write_back()
    assert cells(parts) == old


def test_the_lines_of_a_part_that_nobody_reads_whole_follow_too(sample):
    sample.index["steps"][0]["reads"].append(_read(GUIDE, part="## Ledger", use="search"))
    stand = Stand(sample)
    old = next(cell for cell in cells(stand) if GUIDE in cell and "search" in cell)
    (stand.root / GUIDE).write_text("# Notes\n\nOne.\n\nTwo.\n\n## Ledger\n\nA crate takes two lines.\n", encoding="utf-8", newline="\n")
    stand.write_back()
    new = next(cell for cell in cells(stand) if GUIDE in cell and "search" in cell)
    assert new == f"`{GUIDE}` \u2014 ## Ledger, lines 7 to 9, search" != old
    unchanged(stand)


def test_a_part_that_an_earlier_task_writes_gets_its_lines_when_it_stands_there(sample):
    sample.report["steps"][0]["reads"] = [_read(NOTES, part="## Row Format")]
    stand = Stand(sample)
    assert [cell for cell in cells(stand, REPORT) if NOTES in cell] == [f"`{NOTES}` \u2014 ## Row Format"]
    stand.write_back()
    assert [cell for cell in cells(stand, REPORT) if NOTES in cell] == [f"`{NOTES}` \u2014 ## Row Format"]
    (stand.root / NOTES).write_text("# Notes\n\n## Row Format\n\nOne line.\n", encoding="utf-8", newline="\n")
    _recovery(sample, "COMPLETE", "PENDING")
    stand.write_back()
    assert [cell for cell in cells(stand, REPORT) if NOTES in cell] == [f"`{NOTES}` \u2014 ## Row Format, lines 3 to 5"]


def test_the_lines_of_a_row_with_windows_line_ends(parts):
    path = parts.plan / INDEX
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    (parts.root / GUIDE).write_text("# Notes\n\nOne.\n\n## Ledger\n\nA crate takes two lines.\n", encoding="utf-8", newline="\n")
    parts.write_back()
    data = path.read_bytes()
    assert b"## Ledger, lines 5 to 7" in data and data.count(b"\n") == data.count(b"\r\n") > 50


def test_a_new_line_moves_the_date_and_a_second_day_does_not(parts):
    def dates():
        return re.findall(r"\*\*Measured:\*\* (\S+)", text_of(parts, INDEX))
    (parts.root / GUIDE).write_text("# Notes\n\nOne.\n\n" + (parts.root / GUIDE).read_text(encoding="utf-8").split("\n\n", 1)[1], encoding="utf-8", newline="\n")
    tsw.write_estimates(parts.tasks, parts.plan, parts.root, today=DAY)
    assert dates() == [DAY.isoformat()]
    before = parts.bytes()
    tsw.write_estimates(parts.tasks, parts.plan, parts.root, today=DAY + datetime.timedelta(days=1))
    assert parts.bytes() == before


# ---- a size stands only where the field itself holds the `{size:}`

LIMIT = "Keep the index below {} tokens."
FIELD = LIMIT.format(f"{{size:{GUIDE}}}")


def typed_as(stand):
    """The size of the guide in the words of the build."""
    return re.search(r"Keep the index below (~[\d.]+K) tokens", text_of(stand, PARSE))[1]


def more_guide(stand):
    (stand.root / GUIDE).write_text("# Notes\n\n" + "A line of the guide.\n" * 4000, encoding="utf-8", newline="\n")


def test_a_number_that_an_author_typed_in_the_same_words_stays(sample):
    sample.task["steps"][0]["text"] = FIELD
    sample.index["steps"][0]["text"] = LIMIT.format("~40K")
    stand = Stand(sample)
    more_guide(stand)
    report = stand.write_back()
    assert typed_as(stand) == "~32K" and LIMIT.format("~40K") in text_of(stand, INDEX)
    assert [row for row in report["unreadable"] if "size:" in row["what"]] == []
    unchanged(stand)


def test_a_typed_number_that_the_file_does_not_show_yet_is_no_place_either(sample):
    sample.task["steps"][0]["text"] = FIELD
    sample.index["steps"][0]["text"] = LIMIT.format("~40K")
    stand = Stand(sample)
    path = stand.plan / INDEX
    path.write_text(text_of(stand, INDEX).replace("below ~40K tokens", "below ~60K tokens"), encoding="utf-8", newline="\n")
    stand.write_back()
    assert LIMIT.format("~60K") in text_of(stand, INDEX)


def test_a_number_typed_through_a_fact_stays(sample):
    sample.spec["facts"].append({"id": "roof", "kind": "value", "value": 40, "from": "assumption"})
    sample.task["steps"][0]["text"] = FIELD
    sample.index["steps"][0]["text"] = LIMIT.format("~{fact:roof}K")
    stand = Stand(sample)
    more_guide(stand)
    stand.write_back()
    assert typed_as(stand) == "~32K" and LIMIT.format("~40K") in text_of(stand, INDEX)


@pytest.mark.parametrize("equal", [False, True])
def test_a_measured_and_a_typed_number_in_one_file(sample, equal):
    """Both texts belong to one task. While they show two figures the code can tell them apart, and else it says so."""
    sample.task["steps"][0]["text"] = FIELD
    sample.task["steps"].append({"text": LIMIT.format("~40K")})
    stand = Stand(sample)
    if equal:
        path = stand.plan / PARSE
        path.write_text(text_of(stand, PARSE).replace(LIMIT.format(typed_as(stand)), LIMIT.format("~40K")), encoding="utf-8", newline="\n")
    more_guide(stand)
    report = stand.write_back()
    told = [row["reason"] for row in report["unreadable"] if "size:" in row["what"]]
    assert re.findall(r"Keep the index below (\S+) tokens", text_of(stand, PARSE)) == (["~40K", "~40K"] if equal else ["~32K", "~40K"])
    assert len(told) == equal and all("typed" in reason for reason in told)


def test_a_typed_limit_in_a_decision_of_the_plan_stays_in_the_master_plan(sample):
    sample.spec["items"] += [{"id": "D8", "kind": "decision", "statement": FIELD, "tasks": ["QZX-S01-01-01"]},
                             {"id": "D9", "kind": "decision", "statement": LIMIT.format("~40K"), "tasks": ["QZX-S01-01-01"]}]
    stand = Stand(sample)
    more_guide(stand)
    stand.write_back()
    found = re.findall(r"Keep the index below (\S+) tokens", text_of(stand, MASTER))
    assert "~32K" in found and "~40K" in found and set(found) == {"~32K", "~40K"}


# ---- the files and the places that the render writes

def test_a_file_that_the_render_does_not_write_keeps_its_bytes(sample):
    sample.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    stand = Stand(sample)
    said = "Build the core of the ledger with ~1K tokens"
    folder = (stand.plan / SPRINT_PLAN).parent
    others = [stand.plan / "QZX-Design.md", folder / "QZX-S01-Execution-Input.md", (stand.plan / PARSE).parent / "Notes.md", folder / "Old-S01-Sprint-Plan.md"]  # `OLD-` would be a second set of the plan
    for path in others:
        path.write_text(f"# Notes\n\nThe user said: {said}.\n\n<!-- from: sprints -->\n{said}\n<!-- /from: sprints -->\n", encoding="utf-8", newline="\n")
    before = [path.read_bytes() for path in others]
    larger(stand)
    stand.write_back()
    assert [path.read_bytes() for path in others] == before
    assert said not in text_of(stand, MASTER) and f"~{sum(found['total'] for found in prices(stand)) / 1000:.0f}K tokens" in text_of(stand, MASTER)


def test_the_words_of_a_person_outside_of_a_pair_stay(sample):
    sample.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    sample.index["steps"][0]["text"] = "Leave room for {size:S01-01-01} in the window."
    stand = Stand(sample)
    for rel, said in ((MASTER, "Build the core of the ledger with ~1K tokens"), (INDEX, "Leave room for ~1K in the window.")):
        (stand.plan / rel).write_text(f"{text_of(stand, rel)}\n{said}\n", encoding="utf-8", newline="\n")
    larger(stand)
    stand.write_back()
    assert text_of(stand, MASTER).endswith("\nBuild the core of the ledger with ~1K tokens\n")
    assert text_of(stand, INDEX).endswith("\nLeave room for ~1K in the window.\n") and text_of(stand, INDEX).count("Leave room for ~1K") == 1


# ---- a total over a session of version 1, and one of a Meta plan

def test_a_total_over_a_session_of_version_1_counts_the_headers_of_its_tasks(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    late_session(plan)
    plan.files["S01-03"]["tasks"][0]["steps"][0]["text"] += " The sprint takes {size:S01} in all, and the old session {size:S01-01}."
    plan.fill({("S01-01-01", name) for name in "OW"})
    plan.run("build")
    plan.plan = plan.out
    tasks = sorted(path for path in plan.out.rglob("*.md") if sp.NUMBERED_TASK_RE.match(path.name))

    def said():
        whole, old = re.search(r"The sprint takes ~(\d+)K in all, and the old session ~([\d.]+)K", text_of(plan, tasks[-1].relative_to(plan.out))).groups()
        return Decimal(whole), Decimal(old)

    def headers(paths):
        return sum(header(plan, path.relative_to(plan.out)) for path in paths)

    def agree():
        whole, old = said()
        assert abs(whole - headers(tasks)) <= 1
        assert abs(old - headers([path for path in tasks if "S01-01-" in path.name])) <= Decimal("0.5")
    assert len(tasks) > 2
    agree()
    first = tasks[0]
    first.write_text(re.sub(r"(\+ ~)[\d.]+(K \(output)", r"\g<1>50\2", first.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    for _again in range(2):
        assert tsw.write_estimates(tasks, plan.out, plan.root)["errors"] == []
        agree()
    assert header(plan, first.relative_to(plan.out)) > 50
    assert tsw.write_estimates(tasks, plan.out, plan.root)["written"] == []
    first.write_text(first.read_text(encoding="utf-8").replace("**Estimated Tokens:**", "**Estimate:**"), encoding="utf-8", newline="\n")
    before = said()
    report = tsw.write_estimates([tasks[-1]], plan.out, plan.root)
    assert said() == before and report["errors"] == []
    assert any(first.name in row["reason"] for row in report["unreadable"] if row["what"].startswith("{size:"))


def test_a_total_of_a_meta_plan_counts_the_real_task_files(sample):
    make_meta(sample)
    sample.spec["sprints"][0]["purpose"] = "Build the core of the ledger with {size:S01} tokens"
    stand = Stand(sample, f"{PLAN}/Meta-QZX")
    path = stand.plan / PARSE
    path.write_text(text_of(stand, PARSE) + "\n" + "A long text of the author.\n" * 3000, encoding="utf-8", newline="\n")
    stand.write_back()
    whole = sum(header(stand, rel) for rel in (PARSE, INDEX, REPORT))
    assert whole > 30 and f"ledger with ~{whole:.0f}K tokens" in text_of(stand, MASTER)


def test_a_task_that_reads_a_folder_with_plan_files_settles_in_one_call(sample):
    """The first call writes files of that folder, so it has to price them at their new size."""
    sample.task["steps"][0]["text"] = "Leave room for {size:S01-01-01} in the window."
    sample.report["steps"][0]["reads"].append(_read(f"{PLAN}/{Path(PARSE).parent.as_posix()}/"))
    stand = Stand(sample)
    larger(stand)
    path = stand.plan / PARSE
    path.write_text(text_of(stand, PARSE) + paired("\n".join(["Leave room for ~1K in the window."] * 1500)), encoding="utf-8", newline="\n")  # each size gets one more digit
    assert stand.write_back()["written"]
    unchanged(stand)


# ---- the footer, and a figure that the fields do not hold

def test_a_footer_that_somebody_deleted_comes_back_behind_the_pair(sample):
    stand = Stand(sample)
    stand.write_back()
    path, text = stand.plan / PARSE, text_of(stand, PARSE)
    footer = next(line for line in text.splitlines() if line.startswith("**Measured:**"))
    path.write_text(text.replace(f"{footer}\n\n", ""), encoding="utf-8", newline="\n")
    stand.write_back()
    lines = text_of(stand, PARSE).splitlines()
    at = next(k for k, line in enumerate(lines) if line.startswith("**Measured:**"))
    assert pw.pair_names(lines)[at] == "" and lines[at - 2] == "<!-- /from: reads -->" and lines[at - 1] == lines[at + 1] == ""
    assert text_of(stand, PARSE) == text


def test_an_addend_that_only_a_person_typed_is_named_when_it_goes(sample):
    stand = Stand(sample)
    stand.write_back()
    path = stand.plan / PARSE
    path.write_text(text_of(stand, PARSE).replace("K (output", "K (output) + ~7K (web pages", 1), encoding="utf-8", newline="\n")
    report = stand.write_back()
    assert "web pages" not in text_of(stand, PARSE)
    row, = [row for row in report["unreadable"] if row["what"] == "Context subtotal"]
    assert "~7K (web pages)" in row["reason"]
    assert [row for row in stand.write_back()["unreadable"] if row["what"] == "Context subtotal"] == []


# ---- another writer beside the run

def test_a_row_that_a_close_writes_during_the_run_stays(sample, monkeypatch):
    stand = Stand(sample)
    larger(stand)
    master, real, late = stand.plan / MASTER, tsw.shutil.copymode, ["\nA row of a close.\n"]

    def writes_in_between(source, target):
        real(source, target)
        if late and Path(source).name == Path(MASTER).name:
            master.write_bytes(master.read_bytes() + late.pop().encode())
    monkeypatch.setattr(tsw.shutil, "copymode", writes_in_between)
    report = stand.write_back()
    assert late == [] and report["errors"] == [] and str(master) in report["written"]
    assert text_of(stand, MASTER).endswith("\nA row of a close.\n")
    assert er.reconcile(stand.plan, stand.root).mismatches == []
    unchanged(stand)


def test_a_file_that_moves_each_time_ends_in_an_error_and_no_file_changes(sample, monkeypatch):
    stand = Stand(sample)
    larger(stand)
    before, master, real = stand.bytes(), stand.plan / MASTER, tsw.replace_retrying

    def writes_first(source, target):
        real(source, target)
        if Path(target).name == Path(PARSE).name:
            master.write_bytes(master.read_bytes() + b"x\n")
    monkeypatch.setattr(tsw, "replace_retrying", writes_first)
    report = stand.write_back()
    row, = report["errors"]
    assert row["file"] == str(master) and "3 times" in row["error"] and report["written"] == []
    after = stand.bytes()
    assert after.pop(Path(MASTER)).startswith(before.pop(Path(MASTER))) and after == before
    assert not list(stand.plan.rglob("*.tmp"))


@pytest.mark.parametrize("text", ["{", "[]", '{"plan": {}, "sprint": {}}'])
def test_a_broken_copy_is_an_error_of_the_reconciler_and_no_clean_result(sample, capsys, text):
    stand = Stand(sample)
    stand.write_back()
    config = ["--config", str(stand.root / "planwise" / "config.yaml")]
    assert er.main(["check", str(stand.plan), *config]) == 0
    copy = next(stand.plan.rglob("QZX-S01-02-Fields.json"))
    copy.write_text(text, encoding="utf-8")
    capsys.readouterr()
    assert er.main(["check", str(stand.plan), *config]) == 2
    out = capsys.readouterr().out
    assert out.startswith("ERROR: ") and "fields copy" in out and "mismatches=" not in out


# ---- two paths that differ only in case

def test_two_paths_that_differ_in_case_only_have_a_size_each(monkeypatch, tmp_path):
    rows = [("docs/Notes.md", "QZX-S01-01-01"), ("docs/notes.md", "QZX-S01-01-01"), ("docs/Guide.md", "QZX-S01-01-01")]

    def figures(typed, rows=rows):
        return [row[0] for row in derived.writeset_figures(rows, [], {}, tmp_path, tmp_path, typed=typed)]
    assert figures({"docs/Notes.md": 1024, "docs/notes.md": 4096, "docs/guide.md": 2048}) == ["1.0", "4.0", "2.0"]
    assert figures({"docs/notes.md": 4096}) == [None, "4.0", None]
    assert figures({"docs/NOTES.md": 1024, "docs/notes.md": 4096}, rows[:1]) == [None]
