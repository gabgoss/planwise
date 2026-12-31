"""Tests for scripts/plan_sizes.py: the size of a file behind a task, what a task adds to it, and its limit."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_fields as pf
import plan_sizes
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import _read

# pytest finds a fixture by its name in the module of the test.
sample = base.sample
NOTES = "docs/index-notes.md"


def _sized(sample, size=10_000, line=50, **out):
    """The sample whose second task edits a file of `size` bytes, behind `derive`: (spec, its output, errors)."""
    (sample.root / NOTES).write_bytes((b"x" * (line - 1) + b"\n") * (size // line))
    own = sample.index["outputs"][0]
    own.update(out)
    for key in [key for key, value in own.items() if value is None]:
        del own[key]
    spec, errors = sample.derived()
    return spec, sp._plan_tasks(spec)[1]["outputs"][0], errors


def _limit(sample, spec, out):
    return pf.ceiling(spec, out, sample.root, sample.config)


def test_the_rules_measure_each_file_of_a_walk_once_and_find_the_same_sizes(sample, monkeypatch):
    sample.spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"] += [
        {"path": "docs/moved.md", "action": "move", "moved_from": "docs/parse-notes.md"}, {"path": "docs/orchard-guide.md", "action": "delete"}]
    spec = sample.derived()[0]
    plain, kept = (list(pf._walk(spec, sample.config, sample.root)) for _round in range(2))
    plan_sizes.keep_sizes(kept)
    paths = ["docs/parse-notes.md", "docs/index-notes.md", "docs/moved.md", "docs/orchard-guide.md", "src/orchard/parse.py", "Outputs/report.md", "gone.md"]
    asked = [(path, up["task"], before) for _kind, _at, up in plain if "task" in up for path in paths for before in (False, True)]
    wanted = [plan_sizes._sizes(plain, path, task, sample.root, sample.config, before=before) for path, task, before in asked]
    read, real = [], plan_sizes._disk_size
    monkeypatch.setattr(plan_sizes, "_disk_size", lambda path: read.append(path) or real(path))
    assert [plan_sizes._sizes(kept, path, task, sample.root, sample.config, before=before) for path, task, before in asked] == wanted
    names = [path for path in read if path.name in {name.rpartition("/")[2] for name in paths[:5]}]
    assert len(set(wanted)) > 3 and names and len(names) == len(set(names))
    assert plan_sizes._sizes(kept, "docs/moved.md", "QZX-S09-01-01", sample.root, sample.config) is None


def test_the_size_after_a_task_holds_the_growth_of_each_writer_up_to_it(sample):
    later = sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"]
    later.append({"path": NOTES, "action": "edit"})
    sample.report["outputs"].append({"path": NOTES, "adds_bytes": 700})
    spec, _out, _errors = _sized(sample)
    first, second, third = sp._plan_tasks(spec)
    assert [pf.size_after(spec, NOTES, task, sample.root, sample.config) for task in (first, second, third)] == [10_000, 10_400, 11_100]
    assert pf.size_after(spec, NOTES, "QZX-S01-02-01", sample.root, sample.config) == 11_100
    assert pf.size_after(spec, NOTES, {}, sample.root) is None
    assert pf.size_after(spec, "docs/none.md", third, sample.root) == 0


def test_a_completed_writer_adds_nothing(sample):
    folder = sample.config["_plans_dir"] / "OrchardLedger" / "Sprint-01-LedgerCore" / "Session-01-ReadPath"
    folder.mkdir(parents=True)
    (folder / "QZX-S01-01-Recovery.md").write_text("## Step Completion Status\n\n| Step | Task | Agent | Status | Completed |\n|---|---|---|---|---|\n"
                                                   "| 1 | ParseRows | Sonnet | PENDING | - |\n| 2 | IndexRows | Opus | COMPLETE | - |\n", encoding="utf-8")
    spec, _out, _errors = _sized(sample)
    assert pf.size_after(spec, NOTES, sp._plan_tasks(spec)[1], sample.root, sample.config) == 10_000


@pytest.mark.parametrize(("out", "limit"), [
    ({"cap": "12000 bytes"}, (12_000, "bytes")), ({"cap": "300 lines"}, (300, "lines")), ({}, (22_000, "tokens")), ({"adds_bytes": 40_000}, (22_000, "tokens"))])
def test_a_cap_wins_and_a_small_file_has_the_limit_of_one_read(sample, out, limit):
    spec, own, errors = _sized(sample, **out)
    assert errors == [] and _limit(sample, spec, own) == limit


def test_a_file_that_was_too_long_before_the_work_gets_its_growth_and_a_quarter(sample):
    spec, own, _errors = _sized(sample, size=200_000)
    assert _limit(sample, spec, own) == (200_500, "bytes")
    spec, own, _errors = _sized(sample, size=200_000, adds_bytes=-400)
    assert _limit(sample, spec, own) == (199_700, "bytes")
    own["split"] = ["docs/index-rows.md"]
    assert _limit(sample, spec, own) == (22_000, "tokens")


def test_an_output_without_a_read_has_no_limit(sample):
    spec, own, _errors = _sized(sample)
    assert _limit(sample, spec, {**own}) is None  # no output of the plan
    own["path"] = "docs/rows.png"
    assert _limit(sample, spec, own) is None


@pytest.mark.parametrize(("wide", "after"), [(500, 400), (41, 400), (30, 500)])
def test_a_file_that_loses_more_than_it_holds_is_empty(sample, wide, after):
    (sample.root / "docs" / "wide.md").write_bytes((b"y" * (wide - 1) + b"\n") * 3)
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": NOTES, "action": "edit"})
    sample.report["outputs"].append({"path": NOTES, "adds_bytes": 400, "size_from": "{fact:row_size}", "cap": "500 bytes"})
    spec, _out, errors = _sized(sample, size=400, line=4, adds_bytes="-10 lines like docs/wide.md", size_from=None)
    assert errors == [] and pf.size_after(spec, NOTES, "QZX-S01-02-01", sample.root, sample.config) == after


@pytest.mark.parametrize(("close", "whole"), [("```\n", True), ("", False)])
def test_a_comment_in_a_code_block_does_not_end_the_section_that_a_step_reads(sample, close, whole):
    front = "## Setup\n\n```bash\n"
    section = f"{front}# install\n{close}" + "One line of text.\n" * 100
    (sample.root / "docs" / "big.md").write_bytes(f"# Big\n\n{section}## Next\n\nMore\n".encode())
    sample.index["steps"][0]["reads"] = [_read("docs/big.md", part="## Setup")]
    _spec, out, _errors = _sized(sample, adds_bytes="1 x reads", size_from=None)
    assert out["adds_bytes"] == len(section if whole else front)


def test_the_files_with_one_ending_are_measured_once_in_a_walk(sample, monkeypatch):
    listed, measured = [], []
    files, size = plan_sizes._files, plan_sizes._disk_size
    monkeypatch.setattr(plan_sizes, "_files", lambda *given: listed.append(given) or files(*given))
    monkeypatch.setattr(plan_sizes, "_disk_size", lambda path: measured.append(path) or size(path))
    guide, other = sample.root / "docs" / "orchard-guide.md", sample.root / "tests" / "test_parse.py"
    guide.write_bytes(b"y" * 19 + b"\n")
    del sample.report["outputs"][0]["adds_bytes"]
    sample.report["outputs"][0]["adds_bytes"] = "20 lines"
    for session in sample.spec["sprints"][0]["sessions"]:
        session["mode"] = "DIRECT"  # a typed mode needs no estimate, which measures the files too
    (sample.root / NOTES).write_bytes(b"y" * 19 + b"\n")
    first, _index, report = sample.tasks()
    assert [out["size_from"].partition(", such")[0] for out in (first["outputs"][1], report["outputs"][0])] == [
        "30 lines x 20 bytes, the mean line of the 2 files with the ending .md", "20 lines x 20 bytes, the mean line of the 2 files with the ending .md"]
    assert (len(listed), measured.count(guide), measured.count(other)) == (1, 1, 1)
    # The next call reads the files again.
    guide.write_bytes(b"y" * 39 + b"\n")
    assert sample.tasks()[0]["outputs"][1]["size_from"].startswith("30 lines x 30 bytes")


def test_the_mean_line_of_the_other_files_leaves_out_the_file_itself(sample):
    (sample.root / "docs" / "orchard-guide.md").write_bytes(b"y" * 19 + b"\n")
    (sample.root / NOTES).write_bytes(b"y" * 39 + b"\n")
    sample.spec["sprints"][0]["sessions"][1]["tasks"][0]["outputs"].append({"path": NOTES, "action": "create"})
    sample.report["outputs"].append({"path": NOTES, "adds_bytes": "2 lines"})
    first, _index, report = sample.derived()[0]["sprints"][0]["sessions"][0]["tasks"] + sample.derived()[0]["sprints"][0]["sessions"][1]["tasks"]
    assert first["outputs"][1]["size_from"].startswith("30 lines x 30 bytes, the mean line of the 2 files")
    assert report["outputs"][1]["size_from"].startswith("2 lines x 20 bytes, the mean line of the 1 files")


def test_the_mean_line_leaves_out_the_files_that_the_plan_itself_writes(sample):
    before = sample.tasks()[0]["outputs"][1]["size_from"]
    folder = sample.root / "planwise/Plans/OrchardLedger/Sprint-01-LedgerCore"
    folder.mkdir(parents=True)
    (folder / f"{sample.spec['abbrev']}-S01-Sprint-Plan.md").write_bytes(b"y" * 499 + b"\n")
    assert sample.tasks()[0]["outputs"][1]["size_from"] == before
    (folder / "notes.md").write_bytes(b"y" * 499 + b"\n")
    assert sample.tasks()[0]["outputs"][1]["size_from"] != before


def test_a_share_of_the_reads_counts_each_file_of_a_list_fact(sample):
    paths = ["docs/big.md", "docs/orchard-guide.md"]
    for path, size in zip(paths, (3_000, 500), strict=True):
        (sample.root / path).write_bytes(b"x" * (size - 1) + b"\n")
    sample.spec["facts"].append({"id": "files", "kind": "set", "value": paths, "from": "assumption"})
    sample.index["steps"][0]["reads"] = [_read("{fact:files}")]
    _spec, out, _errors = _sized(sample, adds_bytes="1 x reads", size_from=None)
    assert out["adds_bytes"] == 3_500 and all(path in out["size_from"] for path in paths)


CODE = "import json\n\n\ndef load(path):\n    text = path.read_text()\n\n    return json.loads(text)\n\n\ndef save(path):\n    path.write_text('')\n"
LOAD = "def load(path):\n    text = path.read_text()\n\n    return json.loads(text)\n"


@pytest.mark.parametrize(("part", "read"), [
    ("load", LOAD), ('"text = path.read_text()"', "def load(path):\n    text = path.read_text()\n"), ('"import json"', "import json\n"), ("json.loads(", "    return json.loads(text)\n"),
    ("remove", CODE), ('"no such words"', CODE), ("", CODE)])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_read_of_a_part_has_the_size_of_its_own_lines(sample, part, read, newline):
    (sample.root / "src" / "orchard" / "store.py").write_bytes(CODE.replace("\n", newline).encode())
    sample.index["steps"][0]["reads"] = [_read("src/orchard/store.py", **({"part": part} if part else {}))]
    _spec, out, _errors = _sized(sample, adds_bytes="1 x reads", size_from=None)
    assert out["adds_bytes"] == len(read.replace("\n", newline))


def test_a_part_of_a_file_that_an_earlier_task_changes_has_the_size_of_today(sample):
    path = "src/orchard/parse.py"
    (sample.root / path).write_bytes(CODE.encode())
    assert any(out["path"] == path for out in sample.spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"])
    sample.index["steps"][0]["reads"] = [_read(path, part="load")]
    _spec, out, _errors = _sized(sample, adds_bytes="1 x reads", size_from=None)
    assert out["adds_bytes"] == len(LOAD)
