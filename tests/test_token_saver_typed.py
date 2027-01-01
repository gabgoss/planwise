"""Tests for scripts/token_saver_typed.py: the sizes, the growth and the dispatches that the token scripts take from the fields copies."""

import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import estimate_reconcile as er
import plan_fields as pf
import token_saver_scan as tss
import token_saver_typed as tst
import token_saver_writeback as tsw
from render_window import FURTHER_LABEL, WINDOW_LABEL
from test_plan_fields import Sample, _read, _recovery, _write
from test_render_rows import (
    INDEX,
    ORCHESTRATION,
    PARSE,
    PLAN,
    REPORT,
    make_meta,
    render_2,
)
from test_typed_build import CONFIG, Plan, late_session

ON = {"context": {"token_saver": True}}
NOTES, NEW = "docs/parse-notes.md", "docs/new-notes.md"
HEADER_RE = re.compile(r"^\*\*Estimated Tokens:\*\* ~([\d.]+)K", re.MULTILINE)


class Stand:
    """The sample plan on the disk: its rendered files, and beside them the fields copy of each session."""

    def __init__(self, sample, files=PLAN):
        self.sample, self.root, self.plan = sample, sample.root, sample.root / files
        (self.root / "planwise" / "config.yaml").write_text(CONFIG, encoding="utf-8")
        sample.hold_parts()
        self.build()

    def build(self, change=None):
        spec, files = render_2(self.sample, change, self.sample.config)
        for rel, text in files.items():
            (self.plan / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.plan / rel).write_text(text, encoding="utf-8", newline="\n")
        for session, rel in zip(spec["sprints"][0]["sessions"], (PARSE, REPORT), strict=True):
            path = (self.plan / rel).parent / f"QZX-S01-{session['number']:02d}-Fields.json"
            path.write_text(pf.session_copy(spec, session, root=self.root), encoding="utf-8", newline="\n")
        self.tasks = [self.plan / rel for rel in (PARSE, INDEX, REPORT)]

    def drop_copies(self):
        for path in self.plan.rglob("*-Fields.json"):
            path.unlink()

    def write_back(self, *tasks):
        return tsw.write_estimates([self.plan / rel for rel in tasks] or self.tasks, self.plan, self.root)

    def scan(self, projected=None, **more):
        return tss.scan_plan(self.plan, {**ON, **more}, self.root, projected)

    def row(self, rel, cell):
        """(KiB, ~Tokens) of the one row whose File cell opens with these words."""
        lines = (self.plan / rel).read_text(encoding="utf-8").split("## Required Context")[1].split("\n## ")[0].splitlines()
        found = [tss.split_row_cells(line) for line in lines if line.startswith("|") and f"| {cell}" in line]
        assert len(found) == 1, (cell, found)
        return found[0][2], found[0][3]

    def bytes(self):
        return {path.relative_to(self.plan): path.read_bytes() for path in sorted(self.plan.rglob("*.md"))}


@pytest.fixture
def sample(tmp_path):
    return Sample(tmp_path)


def grown(sample, adds=6144, size=6144):
    """The first task edits a file of 6 KiB and the second one reads it."""
    (sample.root / "docs").mkdir(exist_ok=True)
    (sample.root / NOTES).write_text(("x" * 63 + "\n") * (size // 64), encoding="utf-8", newline="\n")
    out = {"path": NOTES, "action": "edit", "adds_bytes": adds, "size_from": "assumption",
           "holds": [{"name": "## Row Format", "from": "step 1", "criterion": "C2"}]}
    if not isinstance(adds, int):
        del out["size_from"]
    sample.task["outputs"][1] = {key: out[key] for key in out if key != "action"}
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][1] = {"path": NOTES, "action": "edit"}
    sample.index["steps"][0]["reads"].append(_read(NOTES))
    return sample


def rows_of(report):
    """The changed cells of the reading lists, without the row of the task file itself, whose size the render only guesses."""
    def own(change):
        path = Path(change["file"])
        return f"`{path.name}`" in path.read_text(encoding="utf-8").splitlines()[change["line"] - 1]
    return [change for change in report["changes"] if change["what"].startswith("row ") and not own(change)]


def settled(stand):
    """A second run changes nothing. The line of the further files is left out: it takes the size of the Sprint Plan from the disk, and one run behind it settles."""
    report = stand.write_back()
    assert [change for change in report["changes"] if change["what"] not in (WINDOW_LABEL, FURTHER_LABEL)] == []
    before = stand.bytes()
    assert stand.write_back()["written"] == [] and stand.bytes() == before


def coherent(stand, rel):
    """The header and the subtotal of a task file show one sum, and so does the table as far as its rounded rows can."""
    text = (stand.plan / rel).read_text(encoding="utf-8")
    tokens = [tsw._parse_token_cell(tss.split_row_cells(line)[3]) for line in text.split("## Required Context")[1].split("\n## ")[0].splitlines()
              if re.match(r"\| \d", line)]
    subtotal = next(line for line in text.splitlines() if line.startswith("**Context subtotal:**"))
    total = float(re.search(r"\*\*~([\d.]+)K total", subtotal)[1])
    assert float(HEADER_RE.search(text)[1]) == total
    other = sum(float(k) for k in re.findall(r"\+ ~([\d.]+)K", subtotal))
    # The total comes from the bytes, and each printed row and addend is rounded alone.
    assert float(sum(tokens)) / 1000 + other == pytest.approx(total, abs=0.05 * (len(tokens) + 1) + 0.001)


# ---- the size of a row

@pytest.mark.parametrize("adds, kib", [(6144, "12.0"), ("96 lines", "12.0"), (f"2 x {NOTES}", "12.0"), (-3072, "3.0")])
def test_a_file_that_an_earlier_task_changes_keeps_its_planned_size(sample, adds, kib):
    stand = Stand(grown(sample, adds))
    assert stand.row(INDEX, f"`{NOTES}`")[0] == kib
    report = stand.write_back()
    assert not rows_of(report) and not report["errors"]
    assert stand.row(INDEX, f"`{NOTES}`")[0] == kib


def test_the_same_row_without_a_copy_takes_the_size_on_the_disk(sample):
    stand = Stand(grown(sample))
    stand.drop_copies()
    stand.write_back()
    assert stand.row(INDEX, f"`{NOTES}`")[0] == "6.0"


def test_the_work_of_a_completed_task_counts_once(sample):
    stand = Stand(grown(sample))
    (stand.root / NOTES).write_bytes(b"x" * 12800)
    _recovery(sample, "COMPLETE", "PENDING")
    stand.write_back(INDEX)
    assert stand.row(INDEX, f"`{NOTES}`")[0] == "12.5"


def test_two_earlier_tasks_and_a_later_session_add_up(sample):
    grown(sample)
    out = {"path": NOTES, "adds_bytes": 1024, "size_from": "assumption"}
    sample.index["outputs"].append({**out, "holds": [{"name": "## More", "from": "step 1"}]})
    sample.index["changes"][0]["home"] = ["docs/index-notes.md"]
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"].append({"path": NOTES, "action": "edit"})
    sample.report["steps"][0]["reads"] = [_read(NOTES)]
    stand = Stand(sample)
    assert stand.row(INDEX, f"`{NOTES}`")[0] == "12.0"  # a task that reads and grows a file reads it as the task before leaves it
    assert stand.row(REPORT, f"`{NOTES}`")[0] == "13.0"
    assert not rows_of(stand.write_back())
    added = {entry["task"].rpartition("-")[2]: entry["projected_added_bytes"] for task in stand.scan()["tasks"] for entry in task["files"] if entry["cell"] == NOTES}
    assert added["IndexRows.md"] == added["ReportRows.md"] == 7168


def test_a_file_that_an_earlier_task_creates_has_its_planned_size(sample):
    stand = Stand(sample)
    before = stand.row(REPORT, f"`{NOTES}`")
    assert before[0] != "0.0" and not (stand.root / NOTES).exists()
    assert not rows_of(stand.write_back())
    assert stand.row(REPORT, f"`{NOTES}`") == before


PART_ROWS = {"docs/orchard-guide.md": "## Ledger", "src/orchard/index.py": "index_rows", "docs/index-notes.md": '"Keys are sorted."'}


@pytest.fixture
def parts(sample):
    sample.index["steps"][0]["reads"] = [_read(path, part=part) for path, part in PART_ROWS.items()]
    return Stand(sample)


def test_a_part_has_the_size_of_its_lines(parts):
    assert not rows_of(parts.write_back())
    (parts.root / "docs/orchard-guide.md").write_text("# Notes\n\n## Ledger\n\n" + "A crate takes a line.\n" * 200 + "\n## End\n" + "z\n" * 4000, encoding="utf-8", newline="\n")
    (parts.root / "src/orchard/index.py").write_text("def index_rows(text):\n" + "    text = text + '1'\n" * 100 + "\n\ndef other():\n" + "    pass\n" * 900,
                                                     encoding="utf-8", newline="\n")
    (parts.root / "docs/index-notes.md").write_text("# Notes\n\n" + "Before.\n" * 300 + "\nKeys are sorted.\n" + "And so on.\n" * 150 + "\n" + "z\n" * 4000,
                                                    encoding="utf-8", newline="\n")
    report = parts.write_back()
    assert [parts.row(INDEX, f"`{path}` \u2014")[0] for path in PART_ROWS] == ["4.3", "2.2", "1.6"]
    assert len([span for span in report["spans"] if INDEX.rpartition("/")[2] in span["file"]]) == 3
    coherent(parts, INDEX)
    settled(parts)
    shown = [parts.row(INDEX, f"`{path}` \u2014") for path in PART_ROWS]
    parts.build()
    assert [parts.row(INDEX, f"`{path}` \u2014") for path in PART_ROWS] == shown  # the render writes the same cells


def test_a_part_that_is_gone_leaves_its_row(parts):
    before = parts.row(INDEX, "`docs/orchard-guide.md`")
    (parts.root / "docs/orchard-guide.md").write_text("# Notes\n\nNothing.\n" * 90, encoding="utf-8")
    report = parts.write_back()
    assert parts.row(INDEX, "`docs/orchard-guide.md`") == before
    assert any("holds no part '## Ledger'" in left["reason"] for left in report["left"])


def test_a_part_without_a_copy_stays_as_the_author_wrote_it(parts):
    parts.drop_copies()
    (parts.root / "docs/orchard-guide.md").write_text("# Notes\n\n## Ledger\n\n" + "A crate.\n" * 900, encoding="utf-8")
    before = parts.row(INDEX, "`docs/orchard-guide.md`")
    report = parts.write_back()
    assert parts.row(INDEX, "`docs/orchard-guide.md`") == before
    assert any(left["reason"] == tsw._QUALIFIED_ROW for left in report["left"])


def test_a_part_that_stands_twice_and_one_with_windows_line_ends(sample):
    text = "# Notes\r\n\r\n## Ledger\r\n\r\n" + "A crate.\r\n" * 200 + "\r\n## Other\r\n\r\n## Ledger\r\n\r\nShort.\r\n"
    (sample.root / "docs/orchard-guide.md").write_bytes(text.encode("utf-8"))
    stand = Stand(sample)
    before = stand.row(PARSE, "`docs/orchard-guide.md` \u2014")
    assert before[0] == "2.0"
    assert not rows_of(stand.write_back())


def test_a_cell_in_another_form_is_priced_as_before(sample):
    stand = Stand(sample)
    task, guide = stand.plan / INDEX, "docs/orchard-guide.md"
    price = {cell: tsw.price_row(cell, task, stand.plan, stand.root, "opus") for cell in (
        f"`{guide}` (the first block)", f"`{guide}` lines 1-3", f"`{guide}` \u2014 lines 1-3", f"`{guide}` \u2014 run", "`docs/*.md`", "`docs/`", "`docs/none.md`", "", "`grep x docs`")}
    size = len(b"".join((stand.root / guide).read_bytes().splitlines(keepends=True)[:3]))
    assert [found.get("bytes") for found in price.values()] == [None, size, size, *[None] * 6]
    assert price[f"`{guide}` (the first block)"]["reason"] == price[f"`{guide}` \u2014 run"]["reason"] == tsw._QUALIFIED_ROW
    for cell in (f"`./{guide}`", f"`{guide}`", guide, "`docs\\orchard-guide.md`"):
        assert tsw.price_row(cell, task, stand.plan, stand.root, "opus")["bytes"] == (stand.root / guide).stat().st_size, cell


def test_a_task_file_with_windows_line_ends_keeps_them(sample):
    stand = Stand(grown(sample))
    path = stand.plan / INDEX
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    (stand.root / "docs/index-notes.md").write_text("# Notes\n\n## Keys\n\n" + "Keys are sorted.\n" * 300, encoding="utf-8", newline="\n")
    assert rows_of(stand.write_back())
    data = path.read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n") > 50
    coherent(stand, INDEX)
    settled(stand)
    assert path.read_bytes() == data


def test_a_plan_file_that_the_run_and_an_earlier_task_write(sample):
    """The planned size starts from the text that the run writes, so one run is enough."""
    path = f"planwise/Plans/OrchardLedger/{ORCHESTRATION}"
    sample.task["outputs"].append({"path": path, "adds_bytes": 5000, "size_from": "assumption", "holds": [{"name": "## Added", "from": "step 1"}]})
    sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"].append({"path": path, "action": "edit"})
    sample.index["steps"][0]["reads"].append(_read(path))
    stand = Stand(sample)
    (stand.root / "docs/index-notes.md").write_text("# Notes\n\n## Keys\n\n" + "Keys are sorted.\n" * 9000, encoding="utf-8", newline="\n")
    stand.write_back()
    size = (stand.root / path).stat().st_size + 5000
    assert stand.row(INDEX, f"`{path}`")[0] == tsw._fmt_kib(size)
    settled(stand)
    assert stand.row(INDEX, f"`{path}`")[0] == tsw._fmt_kib((stand.root / path).stat().st_size + 5000)


@pytest.mark.parametrize("meta", [False, True])
def test_a_built_plan_keeps_each_size_cell(tmp_path, capsys, meta):
    plan = Plan(tmp_path, capsys)
    if meta:
        make_meta(plan)
    plan.report["steps"][0]["reads"].append(_read("src/orchard/index.py"))
    plan.report["outputs"][0]["holds"][0]["from"] = "step 1: docs/parse-notes.md"
    plan.fill()
    plan.run("build")
    out = plan.out / "Meta-QZX" if meta else plan.out
    built = out / REPORT
    if meta:
        assert built.is_file()
    rendered = render_2(plan, config=plan.config)[1][REPORT]
    tasks = [path for path in out.rglob("QZX-S01-0?-0?-*.md")]
    assert len(tasks) == 3

    def sizes(text):
        return [tss.split_row_cells(line)[1:4] for line in text.split("## Required Context")[1].split("\n## ")[0].splitlines()
                if re.match(r"\| \d", line) and REPORT.rpartition("/")[2] not in line]
    assert sizes(built.read_text(encoding="utf-8")) == sizes(rendered)
    before = {path: path.read_bytes() for path in out.rglob("*.md")}
    assert tsw.write_estimates(tasks, plan.out, plan.root)["written"] == []
    assert {path: path.read_bytes() for path in out.rglob("*.md")} == before


def test_the_reconciler_compares_a_typed_row_of_the_write_set(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    plan.fill()
    plan.run("build")

    def told():
        return [line for line in er.reconcile(plan.out, plan.root).lines if "MISMATCH writeset-" in line]
    assert told() == []
    (sprint,) = plan.out.rglob("*-Sprint-Plan.md")
    text = sprint.read_text(encoding="utf-8")
    row = next(line for line in text.split("\n") if line.startswith("| `docs/index-notes.md`"))
    cells = row.split(" | ")
    sprint.write_text(text.replace(row, " | ".join([*cells[:-2], "93.0", "~36.6K |"])), encoding="utf-8", newline="\n")
    assert [line.split()[1] for line in told()] == ["writeset-tokens", "writeset-kib"]


def test_a_plan_with_sessions_of_both_versions(tmp_path, capsys):
    plan = Plan(tmp_path, capsys)
    late_session(plan)
    plan.fill({("S01-01-01", name) for name in "OW"})
    plan.run("build")
    old, typed = plan.out / PARSE, next(plan.out.rglob("QZX-S01-03-01-*.md"))
    sizes = tst.TypedSizes(plan.root)
    assert sizes.growth(old, "docs/orchard-guide.md") is None and sizes.growth(typed, "docs/orchard-guide.md") == 0
    assert tsw.write_estimates([old, typed], plan.out, plan.root)["written"] == []


# ---- a copy that cannot be read

BROKEN = {"no JSON": "{", "no object": "[]", "a list of numbers": '{"plan": {}, "sprint": {"number": 1}, "session": {"number": 1, "tasks": [1, {"number": 2, "outputs": 3, "steps": [4]}]}}'}


def test_a_copy_that_cannot_be_parsed_stops_the_write_back_and_not_the_scan(sample, capsys):
    stand = Stand(sample)
    copy = next(stand.plan.rglob("QZX-S01-01-Fields.json"))
    for name in ("no JSON", "no object"):
        copy.write_text(BROKEN[name], encoding="utf-8")
        before = stand.bytes()
        argv = ["--scan", "--plan", str(stand.plan), "--config", str(stand.root / "planwise/config.yaml")]
        assert tss.main([*argv, "--write-estimates", "--task", str(stand.plan / INDEX)]) == 3
        assert "QZX-S01-01-Fields.json" in capsys.readouterr().out and stand.bytes() == before
        result = stand.scan()
        assert len(result["unreadable_copies"]) == 1 and "QZX-S01-01-Fields.json" in result["unreadable_copies"][0]
        assert "\n  - " in tss.format_report(result).split("Fields copies that cannot be read")[1]
    price = tsw.price_row("`docs/orchard-guide.md`", stand.plan / INDEX, stand.plan, stand.root, "opus")
    assert not price["priced"] and "QZX-S01-01-Fields.json" in price["reason"]


def test_a_copy_that_lacks_keys_raises_nothing(sample):
    stand = Stand(sample)
    copy = next(stand.plan.rglob("QZX-S01-01-Fields.json"))
    copy.write_text(BROKEN["a list of numbers"], encoding="utf-8")
    stand.scan()
    stand.write_back(INDEX)
    data = {"plan": {}, "sprint": {}, "session": {}}
    copy.write_text(json.dumps(data), encoding="utf-8")
    assert "unreadable_copies" not in stand.scan()


# ---- the growth of a file

def files_of(result, name):
    return {entry["cell"]: entry for task in result["tasks"] if name in task["task"] for entry in task["files"]}


def test_the_scan_counts_the_growth_of_the_fields(sample):
    stand = Stand(grown(sample, 40_000))
    entry = files_of(stand.scan(), "IndexRows")[NOTES]
    assert entry["projected_added_bytes"] == 40_000 and entry["tokens"] > 46_144 / 2.8
    assert "(+40,000 projected)" in tss.format_report({**stand.scan(), "findings": [entry]})
    assert files_of(stand.scan({NOTES: 7}), "IndexRows")[NOTES]["projected_added_bytes"] == 7
    _recovery(sample, "COMPLETE", "PENDING")
    assert files_of(stand.scan(), "IndexRows")[NOTES]["projected_added_bytes"] == 0


@pytest.mark.parametrize("adds, more", [(f"3 x {NOTES}", 12_288), ("0.5 x docs/orchard-guide.md", 22), ("0.5 x reads", 14), (-1024, 0)])
def test_the_growth_of_the_task_itself(sample, adds, more):
    """A share is measured. A cut does not count, because the runner reads the file before it."""
    grown(sample, adds)
    sample.task["steps"][0]["reads"].append(_read(NOTES, use="search"))
    stand = Stand(sample)
    size = (stand.root / "docs/orchard-guide.md").stat().st_size
    ledger = len((stand.root / "docs/orchard-guide.md").read_bytes().partition(b"## Ledger")[2]) + len("## Ledger")
    more = {"0.5 x docs/orchard-guide.md": round(size / 2), "0.5 x reads": round(ledger / 2)}.get(adds, more)
    assert tss.projected_bytes((stand.plan / PARSE).parent, NOTES, "+9 bytes", task=Path(PARSE).name) == more


def test_a_cut_of_an_earlier_task_counts(sample):
    stand = Stand(grown(sample, -1024))
    assert tss.projected_bytes((stand.plan / INDEX).parent, str(stand.root / NOTES), "+9 bytes") == -1024
    result = stand.scan()
    assert files_of(result, "IndexRows")[NOTES]["projected_added_bytes"] == -1024
    result["findings"] = [files_of(result, "IndexRows")[NOTES]]
    assert "(-1,024 projected)" in tss.format_report(result)


def test_a_note_in_the_purpose_counts_only_without_a_copy(sample):
    stand = Stand(grown(sample, 40_000))
    path = stand.plan / INDEX
    path.write_text(path.read_text(encoding="utf-8").replace("written by QZX-S01-01-01", "+900 bytes, written by QZX-S01-01-01"), encoding="utf-8")
    assert files_of(stand.scan(), "IndexRows")[NOTES]["projected_added_bytes"] == 40_000
    stand.drop_copies()
    assert files_of(stand.scan(), "IndexRows")[NOTES]["projected_added_bytes"] == 900


def test_a_file_that_is_not_there_yet_is_classified_by_its_planned_size(sample):
    sample.task["outputs"][1]["adds_bytes"] = "9000 lines"
    stand = Stand(sample)
    entry = files_of(stand.scan(), "ReportRows")[NOTES]
    # A line has the mean size of a line of the sample, whose files take the line end of the system.
    assert entry["bytes"] == 0 and entry["projected_added_bytes"] == 9 * (7700 + 1000 * (len(os.linesep) - 1))
    assert entry["level"] != "Green"
    stand.drop_copies()
    result = stand.scan()
    assert NOTES not in files_of(result, "ReportRows") and any(row["cell"] == NOTES for row in result["unresolved"])


# ---- the load of one dispatch

def many(sample, stops, sizes=(20, 20, 20)):
    """The first task reads one group of small files in each step, and its check runs behind the last one."""
    steps, k = [], 0
    for n, number in enumerate(sizes, 1):
        paths = [f"docs/leaf-{k + j}.md" for j in range(number)]
        _write(sample.root, *paths)
        for path in paths:
            (sample.root / path).write_text("Leaf.\n" * 900, encoding="utf-8", newline="\n")
        steps.append({"number": n, "text": f"Read group {n}.", "reads": [_read(path) for path in paths]})
        k += number
    last = sample.task["steps"][1]
    sample.task["steps"] = [*steps, last]
    if stops is not None:
        sample.task["stops"] = [{"after_step": step, "leaves": "The notes"} for step in stops]
    return Stand(sample)


def over(stand, target=100_000):
    return stand.scan(context={"token_saver": True, "token_saver_session_target": target, "token_saver_runner_overhead": 10_000})


def of_parse(result):
    return [entry for entry in result["over_ceiling"] if "ParseRows" in entry["task"]]


def test_a_task_in_three_dispatches_is_compared_by_its_largest_one(sample):
    stand = many(sample, [1, 2])
    whole = float(HEADER_RE.search((stand.plan / PARSE).read_text(encoding="utf-8"))[1]) * 1000
    assert whole > 120_000 and of_parse(over(stand)) == []
    entry, = of_parse(over(stand, 40_000))
    assert entry["share"] in ("dispatch 1 of 3, step 1", "dispatch 2 of 3, step 2", "dispatch 3 of 3, steps 3 to 4")
    assert whole / 3 < entry["estimate"] < whole / 2 and entry["task_estimate"] == whole
    stand.drop_copies()
    assert of_parse(over(stand))[0]["estimate"] == whole


def test_one_large_dispatch_is_reported_with_its_steps(sample):
    result = over(many(sample, [1, 3], (5, 30, 30)))
    entry, = of_parse(result)
    assert entry["share"] == "dispatch 2 of 3, steps 2 to 3" and entry["estimate"] > 120_000
    assert re.search(r"  - \S*ParseRows\.md  \(dispatch 2 of 3, steps 2 to 3: ~[\d,]+ tok \+ 10,000 overhead > 100,000 target\)", tss.format_report(result))


@pytest.mark.parametrize("stops", [None, [], [4], [9]])
def test_a_task_without_a_stop_in_front_of_its_last_step_is_one_share(sample, stops):
    stand = many(sample, None)
    if stops is not None:
        copy = next(stand.plan.rglob("QZX-S01-01-Fields.json"))
        data = json.loads(copy.read_text(encoding="utf-8"))
        data["session"]["tasks"][0]["stops"] = [{"after_step": step, "leaves": "The notes"} for step in stops]
        copy.write_text(json.dumps(data), encoding="utf-8")
    entry, = of_parse(over(stand))
    assert "share" not in entry and entry["estimate"] == float(HEADER_RE.search((stand.plan / PARSE).read_text(encoding="utf-8"))[1]) * 1000 > 120_000
    assert re.search(r"ParseRows\.md  \(~[\d,]+ tok", tss.format_report(over(stand)))


def test_two_stops_at_one_step_make_one_cut(sample):
    stand = many(sample, [1, 1, 2])
    assert " of 3, " in tst.TypedSizes(stand.root).largest_share(stand.plan / PARSE)[1]


def test_what_names_no_step_counts_in_each_share(sample):
    sample.task["criteria"][1]["checks"][0]["reads"] = ["docs/large.md"]
    stand = many(sample, [1, 2])
    base = tst.TypedSizes(stand.root).largest_share(stand.plan / PARSE)[0]
    (stand.root / "docs/large.md").write_bytes(b"x" * 26_000)
    sample.task["criteria"].append({"text": "The notes agree.", "checks": [{"method": "Compare", "reads": ["docs/large.md"], "expect": ["seen \"a match\""], "fails_on": "today"}]})
    sample.task["criteria"][1]["checks"][0].pop("reads")
    stand.build()
    _view, up = tst.TypedSizes(stand.root)._task(stand.plan / PARSE)
    parts = [tst._part_of(up, first, last) for first, last in ((1, 1), (2, 2), (3, 4))]
    assert [len(part["criteria"]) for part in parts] == [1, 1, 3]  # the steps of the other two run in the last dispatch
    assert [len(part["outputs"]) for part in parts] == [2, 0, 0]  # step 1 writes both files
    assert [len(part["changes"]) for part in parts] == [1, 0, 0]
    assert tst.TypedSizes(stand.root).largest_share(stand.plan / PARSE)[0] >= base + 9_900


# ---- the task files that the scripts ask about

def test_a_file_that_is_no_task_of_a_copy_has_no_typed_figure(sample):
    stand = Stand(sample)
    sizes = tst.TypedSizes(stand.root)
    for path in (stand.plan / ORCHESTRATION, (stand.plan / PARSE).with_name("QZX-S01-01-09-Opus-None.md"), stand.root / "docs/QZX-S01-01-01-Opus-A.md"):
        assert sizes.growth(path, NOTES) is None and sizes.largest_share(path) is None and sizes.price(f"`{NOTES}`", path, "opus", None) is None


def test_a_changed_copy_and_a_changed_status_show_in_the_next_call(sample):
    stand = Stand(grown(sample))
    folder, name = (stand.plan / INDEX).parent, Path(INDEX).name
    assert tss.projected_bytes(folder, NOTES, "", task=name) == 6144
    sample.task["outputs"][1]["adds_bytes"] = 1000
    stand.build()
    assert tss.projected_bytes(folder, NOTES, "", task=name) == 1000
    _recovery(sample, "COMPLETE", "PENDING")
    assert tss.projected_bytes(folder, NOTES, "", task=name) == 0
