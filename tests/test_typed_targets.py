"""Tests for scripts/typed_targets.py: the write targets of a task from the fields copy of its session, and the sizes of the files that a sprint writes."""

import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import dispatch_preflight as dp
import lint_layer_disjointness as lld
import plan_fields as pf
import token_saver_derived as tsd
import token_saver_writeback as tsw
import typed_targets as tt
from render_rows import output_phrase
from test_plan_copies import FIRST, SECOND, SPRINT, Built, tasks_of
from test_plan_fields import _recovery
from test_render_rows import make_meta, table_under
from test_typed_build import CONFIG, Plan, built_line

SESSION = f"{SPRINT}/Session-01-ReadPath"
PLAN_FILE = f"{SPRINT}/QZX-S01-Sprint-Plan.md"


class Pair(Built):
    """The built sample with a task file for each of the two tasks of its first session."""

    def __init__(self, folder, meta=False):
        super().__init__(folder, meta)
        (self.root / "planwise" / "config.yaml").write_text(CONFIG, encoding="utf-8")
        self.id = "QZX-META" if meta else "QZX"
        self.files = [self.file(1), self.file(2)]

    def file(self, number, output="`docs/typed-elsewhere.md`", folder=None):
        path = (folder or self.half / SESSION) / f"{self.id}-S01-01-0{number}-Opus-Rows.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# Task\n\n**Task ID:** {self.id}-S01-01-0{number}\n**Output:** {output}\n\n## Objective\n", encoding="utf-8")
        return path

    def write(self, first, second, facts=()):
        """Give the two tasks these outputs, and the Output lines that a build writes for them. A text stands for the edit of a file."""
        def change(data):
            for task, given in zip(data["session"]["tasks"], (first, second), strict=True):
                task["outputs"] = [{"path": one, "action": "edit"} if isinstance(one, str) else {"action": "edit", **one} for one in given]
                task.pop("takes", None)
            data["plan"]["facts"] = [*data["plan"].get("facts", []), *facts]
        self.change(FIRST, change)
        for number, given in enumerate((first, second), 1):
            shown = [{"path": one, "action": "edit"} if isinstance(one, str) else {"action": "edit", **one} for one in given]
            self.file(number, output_phrase(shown) if shown else "none")

    def take(self, first, second):
        def change(data):
            for task, given in zip(data["session"]["tasks"], (first, second), strict=True):
                task["takes"] = [{"kind": kind, "name": name} for kind, name in given]
        self.change(FIRST, change)

    def targets(self, number=1):
        path = self.files[number - 1]
        return dp.write_targets(path.read_text(encoding="utf-8"), task_file=path)


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


def check(capsys, candidate, *running):
    code = dp.main(["overlap", "--candidate", str(candidate), "--running", *map(str, running)])
    return code, capsys.readouterr().out


def section(name, path="docs/guide.md"):
    return {"path": path, "section": name}


# ---- the targets of one task

def test_a_typed_target_holds_its_path_section_split_names_and_folder(pair):
    pair.write([{"path": "docs/guide.md", "section": "## Rows"}, {"path": "docs/long.md", "action": "create", "split": ["long-1.md", "docs/parts/long-2.md"]},
                {"path": "docs/cards/", "action": "create", "names_from": "cards", "endings": [".md"]}, {"path": "Outputs/report.md", "action": "create"}], [])
    names = ("docs/long-1.md", "docs/parts/long-2.md")
    outputs = f"planwise/Plans/OrchardLedger/{SESSION}/Outputs/report.md"
    assert pair.targets() == {tt.Entry("docs/guide.md", "## Rows"), tt.Entry("docs/long.md", split=names), *map(tt.Entry, names),
                              tt.Entry("docs/cards/", names_from="cards", endings=(".md",)), tt.Entry(outputs)}
    assert tt.target_paths(pair.targets()) >= {"docs/guide.md", outputs}


def test_the_takes_stand_beside_the_paths(pair):
    pair.write(["a.md"], [])
    pair.take([("number", "decision  numbers"), ("port", "8080")], [])
    assert pair.targets() == {tt.Entry("a.md"), tt.Take("number", "decision numbers"), tt.Take("port", "8080")}
    assert tt.target_paths(pair.targets()) == {"a.md"}


def test_without_the_task_file_the_text_decides(pair):
    text = pair.files[0].read_text(encoding="utf-8")
    assert dp.write_targets(text) == {"docs/typed-elsewhere.md"}
    assert dp.write_targets(text, True) == dp.write_targets(text, keep_locators=True) == {"docs/typed-elsewhere.md"}


def test_a_task_file_without_its_task_in_a_copy_keeps_the_paths_of_its_text(pair, tmp_path):
    outside = pair.file(1, folder=tmp_path / "elsewhere")
    text = outside.read_text(encoding="utf-8")
    assert dp.write_targets(text, task_file=outside) == {"docs/typed-elsewhere.md"}
    pair.change(FIRST, lambda data: data["session"]["tasks"].pop(0))
    assert pair.targets(1) == {"docs/typed-elsewhere.md"} and any(isinstance(target, tt.Entry) for target in pair.targets(2))


def test_a_copy_of_version_1_keeps_the_paths_of_the_text(pair):
    pair.change(FIRST, lambda data: data["session"].update(spec_version=1))
    assert pair.targets() == {"docs/typed-elsewhere.md"}


def test_the_tasks_of_a_meta_plan_are_typed(tmp_path, capsys):
    pair = Pair(tmp_path, meta=True)
    pair.write([section("Rows")], [section("Keys")])
    assert pair.targets() == {tt.Entry("docs/guide.md", "Rows")}
    assert check(capsys, *pair.files)[0] == 0


@pytest.mark.parametrize("broken", [
    {"outputs": None}, {"outputs": {}}, {"outputs": ["a.md", 3, None]}, {"outputs": [{"action": "edit"}, {"path": 4}, {"path": ""}]},
    {"outputs": [{"path": "a.md", "section": 3, "split": "b.md", "endings": 4, "names_from": 5, "action": []}]}, {"takes": "ids", "outputs": []},
    {"takes": [{"kind": 1, "name": 2}, {"kind": "port"}, None], "outputs": []}])
def test_a_field_of_a_wrong_type_ends_in_no_traceback(pair, capsys, broken):
    pair.write([], ["b.md"])
    pair.change(FIRST, lambda data: data["session"]["tasks"][0].update(broken))
    assert {path.rstrip("/") for path in tt.target_paths(pair.targets())} <= {"a.md"} and check(capsys, *pair.files)[0] == 0
    assert figures(pair, [("b.md", 2)])[0][2] == "typed"


# ---- two typed tasks

def test_two_tasks_that_write_one_section_overlap(pair, capsys):
    pair.write([section("## Rows"), "docs/a.md"], [section("## Rows")])
    code, out = check(capsys, *pair.files)
    assert code == 1 and "candidate output paths: 2" in out
    assert out.split("\n")[2:4] == [f"shared with {pair.files[1]}: 1", "  docs/guide.md (section: ## Rows)"]


@pytest.mark.parametrize("one, other, met", [
    (section("## Rows"), section("## Keys"), False),
    (section("## Rows"), section("`rows` "), True),
    (section("Row  Format"), section("### **row format**"), True),
    (section('"the rows"'), section("The rows"), True),
    (section("## Rows"), "docs/guide.md", True),
    (section("## Rows"), section(" "), True),
    (section("## Rows", "./docs/guide.md"), section("## Rows", "docs\\guide.md"), True),
    (section("## Rows", "Docs/Guide.md"), section("## Keys"), False),
    ("Docs/Guide.md", "docs/guide.md", True),
    ("docs/guide.md", "docs/sub/guide.md", False),
    ("guide.md", "docs/guide.md", False),
    ("docs/guide.md", "docs/guide.mdx", False),
    ({"path": "docs/guide.md", "action": "delete"}, {"path": "docs/guide.md", "action": "create"}, True),
    ({**section("## Rows"), "action": "delete"}, section("## Keys"), True),
    ({"path": "docs/new.md", "action": "move", "moved_from": "docs/guide.md"}, section("## Keys"), True),
    ({"path": "docs/guide.md", "split": ["part-1.md"]}, "docs/part-1.md", True),
    ({"path": "docs/guide.md", "split": ["part-1.md"]}, "docs/part-2.md", False),
    ("Outputs/a.md", "Outputs/a.md", True),
    ("Outputs/a.md", f"planwise/Plans/OrchardLedger/{SESSION}/Outputs/a.md", True),
    ("docs/bücher und mehr.md", "docs/bücher und mehr.md", True)])
def test_what_makes_two_typed_outputs_overlap(pair, capsys, one, other, met):
    pair.write([one], [other])
    assert check(capsys, *pair.files)[0] == check(capsys, *pair.files[::-1])[0] == int(met)


FOLDER = {"path": "docs/cards/", "action": "create", "names_from": "cards"}


@pytest.mark.parametrize("folder, other, met", [
    (FOLDER, "docs/cards/a.md", True),
    (FOLDER, "docs/cards/new/deep/a.md", True),
    (FOLDER, "docs/cards", True),
    (FOLDER, "docs/cards.md", False),
    (FOLDER, "docs/cards-old/a.md", False),
    ({**FOLDER, "path": "docs\\cards"}, "docs/cards/a.md", True),
    ({"path": "docs/cards", "action": "delete"}, "docs/cards/new/a.md", True),
    ({**FOLDER, "endings": [".md"]}, "docs/cards/a.py", False),
    ({**FOLDER, "endings": [".md"]}, "docs/cards/a.md", True),
    ({**FOLDER, "endings": [".md"]}, {**FOLDER, "endings": [".py"]}, False),
    ({**FOLDER, "endings": [".md"]}, {**FOLDER, "endings": [".py", ".md"]}, True),
    ({**FOLDER, "endings": [".md"]}, FOLDER, True),
    ({**FOLDER, "path": "Outputs/"}, "Outputs/a.md", True)])
def test_a_folder_without_known_names_covers_the_files_below_it(pair, capsys, folder, other, met):
    pair.write([folder], [other], facts=[{"id": "cards", "kind": "value", "statement": "The names"}])
    assert check(capsys, *pair.files)[0] == check(capsys, *pair.files[::-1])[0] == int(met)


@pytest.mark.parametrize("value", [["a.md", "docs/cards/b.md"], "a.md and b.md"])
@pytest.mark.parametrize("cited", ["cards", "{fact:cards}", " cards "])
def test_a_folder_covers_only_the_names_that_its_fact_holds(pair, capsys, value, cited):
    folder = {**FOLDER, "names_from": cited}
    for other, met in (("docs/cards/a.md", 1), ("docs/cards/b.md", 1), ("docs/cards/c.md", 0)):
        pair.write([folder], [other], facts=[{"id": "cards", "kind": "value", "value": value}] if met and other.endswith("a.md") else ())
        assert check(capsys, *pair.files)[0] == met


@pytest.mark.parametrize("value", [[], 4, None, "4 files", [1, 2]])
def test_a_fact_without_names_leaves_the_whole_folder(pair, capsys, value):
    pair.write([FOLDER], ["docs/cards/a.md"], facts=[{"id": "cards", "kind": "value", "value": value}])
    assert check(capsys, *pair.files)[0] == 1


def test_a_split_name_without_a_value_takes_its_folder(pair, capsys):
    pair.write([{"path": "docs/long.md", "split": ["{fact:part}"]}], ["docs/any.md"])
    assert check(capsys, *pair.files)[0] == 1
    pair.write([{"path": "docs/long.md", "split": ["{fact:part}"]}], ["src/any.md"], facts=[{"id": "part", "kind": "value", "value": "p.md"}])
    assert tt.Entry("docs/p.md") in pair.targets() and check(capsys, *pair.files)[0] == 0


def test_a_path_takes_each_member_of_its_fact(pair, capsys):
    pair.write(["docs/{fact:two}.md"], ["docs/b.md"], facts=[{"id": "two", "kind": "value", "value": ["a", "b"]}])
    assert pair.targets() == {tt.Entry("docs/a.md"), tt.Entry("docs/b.md")} and check(capsys, *pair.files)[0] == 1


@pytest.mark.parametrize("one, other, met", [
    (("number", "decision numbers"), ("number", "Decision Numbers"), True),
    (("number", "decision ids"), ("number", "the table of decisions"), True),
    (("number", "decision ids"), ("number", "row ids"), False),
    (("number", "ids"), ("number", "ids"), True),
    (("port", "8080"), ("number", "8080"), False),
    (("scratch", "work/rows/"), ("scratch", "work\\rows"), True),
    (("git index", "the git index"), ("git index", "the git index"), True),
    (("whole tree run", "the whole tree of src"), ("whole tree run", "the whole tree of src"), False),
    (("scratch", "work/rows"), ("temp name", "work/rows/a.txt"), True),
    (("temp name", "work/rows/a.txt"), ("scratch", "./work/rows/"), True),
    (("scratch", "work/rows"), ("temp name", "work/rows-old/a.txt"), False),
    (("scratch", "Outputs/tmp"), ("temp name", "Outputs/tmp/a.txt"), True),
    (("scratch", "Outputs/tmp"), ("temp name", "tmp/a.txt"), False),
    (("scratch", "8080"), ("port", "8080"), False)])
def test_two_tasks_that_take_one_thing_overlap(pair, capsys, one, other, met):
    pair.write(["docs/a.md"], ["docs/b.md"])
    pair.take([one], [other])
    code, out = check(capsys, *pair.files)
    assert code == int(met) and (f"  {one[0]}: {one[1]}\n" in out) == met and "candidate output paths: 1" in out


@pytest.mark.parametrize("tree, path, met", [
    ("the whole tree", "docs/b.md", True),
    ("the whole tree", "Outputs/b.md", True),
    ("the whole tree", "../press/b.md", False),
    ("the whole tree of vendor/press", "vendor/press/b.md", True),
    ("the whole tree of ./vendor/press/", {"path": "vendor/", "action": "create"}, True),
    ("the whole tree of {fact:press}", "vendor/press/b.md", True),
    ("the whole tree of vendor/press", "vendor/press-old/b.md", False),
    ("the whole tree of vendor/press", "docs/b.md", False)])
def test_a_write_into_the_tree_that_the_other_task_runs_over_overlaps(pair, capsys, tree, path, met):
    pair.write([], [path], facts=[{"id": "press", "kind": "value", "value": "vendor/press"}])
    pair.take([("whole tree run", tree)], [])
    assert [check(capsys, *files)[0] for files in (pair.files, pair.files[::-1])] == [int(met)] * 2


def test_the_overlap_with_a_whole_tree_run_names_the_target_of_the_candidate(pair, capsys):
    pair.write([], ["docs/b.md"])
    pair.take([("whole tree run", "the whole tree")], [])
    assert "  whole tree run: the whole tree\n" in check(capsys, *pair.files)[1]
    assert "  docs/b.md\n" in check(capsys, *pair.files[::-1])[1]


def test_a_file_that_the_task_of_the_run_writes_too_goes_by_its_sections(pair, capsys):
    for name, met in (("## Keys", 0), ("## Rows", 1)):
        pair.write([section("## Rows")], [section(name)])
        pair.take([("whole tree run", "the whole tree")], [])
        assert [check(capsys, *files)[0] for files in (pair.files, pair.files[::-1])] == [met] * 2


@pytest.mark.parametrize("tree, plain, met", [
    ("the whole tree", "`docs/b.md`", True), ("the whole tree", "`Outputs/`", False), ("the whole tree", "`../press/b.md`", False),
    ("the whole tree of vendor/press", "`press/b.md`", True), ("the whole tree of vendor/press", "`docs/b.md`", False)])
def test_a_whole_tree_run_beside_a_task_without_a_copy(pair, capsys, tmp_path, tree, plain, met):
    pair.write([], [])
    pair.take([("whole tree run", tree)], [])
    old = pair.file(2, plain, tmp_path / "old")
    assert check(capsys, pair.files[0], old)[0] == check(capsys, old, pair.files[0])[0] == int(met)


def test_a_file_that_the_other_task_only_reads_is_no_overlap(pair, capsys):
    pair.write(["docs/a.md"], ["docs/b.md"])
    pair.change(FIRST, lambda data: data["session"]["tasks"][1]["steps"][0].update(reads=[{"path": "docs/a.md", "for": "The rows"}]))
    assert check(capsys, *pair.files)[0] == 0


def test_a_typed_task_without_an_output_is_read(pair, capsys):
    pair.write([], ["docs/b.md"])
    code, out = check(capsys, *pair.files)
    assert code == 0 and "candidate output paths: 0" in out


@pytest.mark.parametrize("name, code", [("## Keys", 0), ("## Rows", 1)])
def test_the_command_runs_as_a_program(pair, name, code):
    pair.write([section("## Rows")], [section(name)])
    argv = [sys.executable, "-B", dp.__file__, "overlap", "--candidate", str(pair.files[0]), "--running", str(pair.files[1])]
    done = subprocess.run(argv, capture_output=True, text=True, check=False, encoding="utf-8")
    assert (done.returncode, done.stderr) == (code, ""), done.stdout


# ---- a typed task beside a task without a copy

@pytest.mark.parametrize("typed, plain, met", [
    (section("## Rows"), "`docs/guide.md`", True),
    (section("## Rows"), "`docs/guide.md` (edit, section: ## Keys)", True),
    (section("## Rows"), "`orchard/docs/Guide.md`", True),
    (section("## Rows"), "`other.md`", False),
    ("docs/cards/new/a.md", "`docs/cards/`", True),
    ("docs/cards/a.md", "`docs\\cards\\`", True),
    (FOLDER, "`docs/cards/new/a.md`", True),
    (FOLDER, "`cards/a.md`", True),
    (FOLDER, "`docs/other/a.md`", False),
    ({**FOLDER, "endings": [".md"]}, "`docs/cards/a.py`", False),
    ("Outputs/a.md", "`Outputs/`", False),
    ("Outputs/a.md", "`Outputs/a.md`", True)])
def test_a_plain_path_overlaps_each_entry_of_its_path(pair, capsys, tmp_path, typed, plain, met):
    pair.write([typed], [])
    old = pair.file(2, plain, tmp_path / "old")
    assert check(capsys, pair.files[0], old)[0] == check(capsys, old, pair.files[0])[0] == int(met)


# ---- the Output line beside the copy

def line(pair, number, *paths):
    """A run gives a task further paths on its Output line."""
    text = pair.files[number - 1].read_text(encoding="utf-8")
    shown = next(row for row in text.split("\n") if row.startswith("**Output:**"))
    pair.files[number - 1].write_text(text.replace(shown, ", ".join([shown, *paths])), encoding="utf-8")


@pytest.mark.parametrize("added, met", [
    ("`docs/late.md` (create)", True), ("`docs\\Late.md`", True), ("docs/late.md", True), ("`docs/`", True), ("`Outputs/`", False), ("`src/late.md`", False)])
def test_a_path_that_a_run_adds_to_the_output_line_counts(pair, capsys, added, met):
    pair.write(["docs/a.md"], ["docs/late.md"])
    assert check(capsys, *pair.files)[0] == 0
    line(pair, 1, added)
    assert [check(capsys, *files)[0] for files in (pair.files, pair.files[::-1])] == [int(met)] * 2


def test_two_tasks_whose_output_lines_got_one_file_overlap(pair, capsys):
    pair.write(["docs/a.md"], ["docs/b.md"])
    for number in (1, 2):
        line(pair, number, "`Outputs/late.md`")
    code, out = check(capsys, *pair.files)
    late = f"planwise/Plans/OrchardLedger/{SESSION}/Outputs/late.md"
    assert code == 1 and f"  {late}\n" in out and "disjoint" not in out
    assert [row for row in out.split("\n") if row.startswith("note: ")] == [
        f"note: only the **Output:** line of {path} names {late}. Both sides count here. Make them agree" for path in pair.files]


def test_a_path_that_only_the_copy_names_is_told_and_counts(pair, capsys):
    pair.write(["docs/a.md", section("## Rows")], [section("## Rows")])
    pair.file(1, "`docs/a.md` (edit)")
    code, out = check(capsys, *pair.files)
    assert code == 1 and out.count("note: ") == 1 and "note: only the fields copy of " in out and " names docs/guide.md. " in out


@pytest.mark.parametrize("output", [
    "docs/a.md", "Outputs/a.md", "docs/b\u00fccher und mehr.md", section("the rows of `docs/x.md` and y.md"), {**FOLDER, "endings": [".md"]}, {**FOLDER, "path": "docs\\cards"},
    {"path": "docs/long.md", "split": ["long-1.md", "docs/parts/long-2.md"], "when": "the page passes 2.5K"}, {"path": "docs/new.md", "action": "move", "moved_from": "docs/old.md"},
    {"path": "docs/a.md", "adds_bytes": 400, "size_from": "one row of docs/x.md"}, "docs/{fact:part}.md"])
def test_the_line_that_a_build_writes_names_the_paths_of_the_copy(pair, capsys, output):
    pair.write([output], [])
    code, out = check(capsys, *pair.files)
    assert code == 0 and "note: " not in out, out
    assert all(isinstance(target, tt.Entry) for target in pair.targets())


def test_a_section_stays_a_limit_beside_its_output_line(pair, capsys):
    pair.write([section("## Rows")], [section("## Keys")])
    assert check(capsys, *pair.files)[0] == 0


def test_a_built_plan_has_no_path_on_one_side_only(tmp_path, capsys):
    whole = Whole(tmp_path, capsys)
    for task in whole.tasks:
        assert "note: " not in check(capsys, task)[1]


def test_a_layer_whose_member_got_the_file_of_its_mate_is_reported(pair, capsys):
    pair.write(["docs/a.md"], ["docs/b.md"])
    line(pair, 1, "`docs/b.md`")
    code, out = layer(pair, capsys)
    assert code == 1 and "docs/b.md" in out


# ---- a copy that cannot be used

@pytest.mark.parametrize("text", ["{", "[]", '{"plan": {}}', "\x00"])
def test_a_broken_copy_is_never_clean(pair, capsys, tmp_path, text):
    (pair.half / FIRST).write_text(text, encoding="utf-8")
    old = pair.file(2, "`src/b.md`", tmp_path / "old")
    for candidate, running in ((pair.files[0], old), (old, pair.files[0])):
        code, out = check(capsys, candidate, running)
        assert code == 2 and Path(FIRST).name in out and "disjoint" not in out


def test_a_task_file_that_is_no_text_is_an_input_error(pair, capsys):
    pair.files[1].write_bytes(b"\xff\xfe\x00")
    assert check(capsys, *pair.files)[0] == 2


# ---- the layers of an Orchestration

def layer(pair, capsys, row="| L1 | {1, 2} | parallel |"):
    links = "".join(f"| {k} | [{path.name}]({path.name}) | Opus |\n" for k, path in enumerate(pair.files, 1))
    orch = pair.half / SESSION / "QZX-S01-01-Orchestration.md"
    orch.write_text(f"# Orchestration\n\n**Declared layers:** L1 = {{1, 2}}\n\n| Layer | Members | Verdict |\n|---|---|---|\n{row}\n\n"
                    f"## Task Files\n\n| # | Task File | Agent |\n|---|---|---|\n{links}", encoding="utf-8")
    return lld.main([str(orch)]), capsys.readouterr().out


def test_a_layer_with_two_sections_of_one_file_is_clean(pair, capsys):
    pair.write([section("## Rows")], [section("## Keys")])
    assert layer(pair, capsys)[0] == 0
    pair.write([section("## Rows")], [section("rows")])
    code, out = layer(pair, capsys)
    assert code == 1 and "L1 members share docs/guide.md (section: ## Rows)" in out


def test_a_layer_whose_members_take_one_number_series_is_reported(pair, capsys):
    pair.write(["docs/a.md"], ["docs/b.md"])
    pair.take([("number", "decisions")], [("number", "decisions")])
    code, out = layer(pair, capsys)
    assert code == 1 and "L1 members share number: decisions and" in out


def test_a_layer_whose_members_run_over_one_tree_is_clean(pair, capsys):
    pair.write(["docs/a.md"], ["docs/b.md"])
    pair.take(*[[("whole tree run", "the whole tree of src")]] * 2)
    assert layer(pair, capsys)[0] == 0
    pair.write(["src/a.py"], ["docs/b.md"])
    pair.take(*[[("whole tree run", "the whole tree of src")]] * 2)
    code, out = layer(pair, capsys)
    assert code == 1 and "L1 members share src/a.py and" in out


def test_a_layer_mate_that_reads_a_typed_output_is_reported(pair, capsys):
    pair.write(["Outputs/a.md"], ["docs/b.md"])
    with pair.files[1].open("a", encoding="utf-8") as file:
        file.write("\n## Required Context\n\n| File | Purpose |\n|---|---|\n| `Outputs/a.md` | the rows |\n")
    code, out = layer(pair, capsys)
    assert code == 1 and "[§1.31 consumes-mate-output]" in out


def test_a_layer_beside_a_broken_copy_is_an_input_error(pair, capsys):
    (pair.half / FIRST).write_text("{", encoding="utf-8")
    code, out = layer(pair, capsys)
    assert code == 2 and Path(FIRST).name in out


# ---- the size of a write target

def figures(pair, rows, texts=None, **more):
    """The figures of (path, task number) rows of the first session."""
    texts = texts or [(path, path.read_text(encoding="utf-8")) for path in pair.files]
    cells = [(f"`{path}`", f"{pair.id}-S01-01-0{number}") for path, number in rows]
    return tsd.writeset_figures(cells, texts, {task: Decimal(16000) for _path, task in cells}, pair.half, pair.root, **more)


def grown(path, amount, action="create", **more):
    return {"path": path, "action": action, "adds_bytes": amount, "size_from": "one row", **more}


def test_each_new_file_has_its_own_size(pair):
    pair.write([grown("src/small.py", 2048), grown("src/large.py", 30720)], [])
    small, large = figures(pair, [("src/small.py", 1), ("src/large.py", 1)])
    assert (small[0], small[2], large[0], large[2]) == ("2.0", "typed", "30.0", "typed")
    assert small[1] == tsw._fmt_k(tsw.estimate_tokens(2048, "opus", "code"))
    (pair.half / FIRST).unlink()  # the control: without a copy the output share is split
    (pair.half / SECOND).unlink()
    assert [row[2] for row in figures(pair, [("src/small.py", 1), ("src/large.py", 1)])] == ["share", "share"]


def test_a_file_has_the_size_behind_its_last_writer(pair):
    (pair.root / "docs/guide.md").write_bytes(b"x" * 1024)
    pair.write([grown("docs/guide.md", 1024, "edit", section="## A")], [grown("./docs/guide.md", 2048, "edit", section="## B")])
    rows = [("docs/guide.md", 1), ("docs/guide.md` (edit, section: ## B)`", 2)]
    assert [row[0] for row in figures(pair, rows)] == ["4.0", "4.0"]
    spec = pf.spec_from_copies(pair.half)
    assert pf.size_after(spec, "docs/guide.md", tasks_of(spec)[1][2], root=pair.root) == 4096
    _recovery(pair.sample, "COMPLETE", "PENDING")  # the disk shows the work of the first task
    assert figures(pair, rows)[0][0] == "3.0"


@pytest.mark.parametrize("output, size", [
    ({"path": "docs/guide.md", "action": "edit", "adds_bytes": "2 x docs/guide.md"}, "4.0"),
    (grown("docs/guide.md", "50% of docs/guide.md", "edit"), None),
    ({"path": "docs/guide.md", "action": "edit", "adds_bytes": "-16 lines"}, "1.0"),
    (grown("docs/guide.md", -1024, "edit"), "1.0"),
    ({"path": "docs/guide.md", "action": "delete"}, "0.0"),
    ({"path": "docs/new.md", "action": "move", "moved_from": "docs/guide.md", "adds_bytes": 0}, "0.0")])
def test_each_form_of_a_growth_gives_the_size_of_size_after(pair, output, size):
    (pair.root / "docs/guide.md").write_bytes((b"x" * 63 + b"\n") * 32)
    pair.write([output], [])
    spec = pf.spec_from_copies(pair.half)
    told = pf.size_after(spec, "docs/guide.md", tasks_of(spec)[0][2], root=pair.root)
    kib, _tokens, source = figures(pair, [("docs/guide.md", 1)])[0]
    assert (kib, source) == (tsw._fmt_kib(told), "typed") and size in (None, kib)


def test_a_row_of_a_version_1_task_shares_the_typed_figure_of_its_file(pair):
    pair.write([grown("src/new.py", 2048)], [])
    old = (pair.half / SPRINT / "Session-03-Old" / "QZX-S01-03-01-Opus-Old.md", "**Task ID:** QZX-S01-03-01\n**Agent:** Opus\n")
    texts = [(path, path.read_text(encoding="utf-8")) for path in pair.files] + [old]
    cells = [("`src/new.py`", "QZX-S01-01-01"), ("`src/new.py`", "QZX-S01-03-01"), ("`src/old.py`", "QZX-S01-03-01")]
    found = tsd.writeset_figures(cells, texts, {"QZX-S01-03-01": Decimal(2000)}, pair.half, pair.root)
    assert found[0] == found[1] and [row[2] for row in found] == ["typed", "typed", "share"] and found[2][1] == "~2.0K"
    rows = [(*cell, *row[:2]) for cell, row in zip(cells, found, strict=True)]
    paths = tsd.write_set_paths(rows, texts, pair.half, pair.root)
    assert set(paths) == {"src/new.py", "src/old.py"} and tsd.write_set_sums(paths)[0] == "2"


def test_a_broken_copy_gives_no_figure(pair):
    pair.write([grown("src/new.py", 2048)], [])
    (pair.half / SECOND).write_text("{", encoding="utf-8")
    assert figures(pair, [("src/new.py", 1), ("none", 1)]) == [(None, None, None), (None, None, "no path")]


# ---- the Write-Set of a whole plan

class Whole:
    """The sample as a real build writes it, with sizes of its own for two new files."""

    def __init__(self, folder, capsys, meta=False):
        plan = Plan(folder, capsys)
        if meta:
            make_meta(plan)
        plan.fill()
        assert built_line(plan.run("build")[1]).startswith("built ")
        self.root, self.half = plan.root, plan.out / "Meta-QZX" if meta else plan.out
        self.copy = next(self.half.glob("*/Session-01-*/*-Fields.json"))
        data = json.loads(self.copy.read_text(encoding="utf-8"))
        for out, size in zip(data["session"]["tasks"][0]["outputs"], (2048, 30720), strict=True):
            out.update(adds_bytes=size, size_from="one row")
        self.copy.write_text(json.dumps(data), encoding="utf-8")
        self.plan_file = next(self.half.glob("*/*-Sprint-Plan.md"))
        self.tasks = [path for path in sorted(self.half.glob("*/*/*.md")) if path.read_text(encoding="utf-8").startswith("# Task")]

    def write_back(self):
        return tsw.write_estimates(self.tasks, self.half, self.root)

    def rows(self):
        header, *rows = table_under(self.plan_file.read_text(encoding="utf-8"), "| Path |")
        return {row[0].split("`")[1]: dict(zip(header, row, strict=True)) for row in rows}


@pytest.mark.parametrize("meta", [False, True])
def test_the_write_back_gives_each_row_its_typed_size(tmp_path, capsys, meta):
    whole = Whole(tmp_path, capsys, meta)
    assert len(whole.tasks) == 3
    before = whole.rows()
    text = whole.plan_file.read_text(encoding="utf-8")
    for old in (before["src/orchard/parse.py"], before["docs/parse-notes.md"]):  # a figure that somebody spoiled
        text = text.replace(f"| {old['KiB']} | {old['~Tokens']} |", "| 16.0 | ~6.2K |")
    whole.plan_file.write_text(text, encoding="utf-8")
    report = whole.write_back()
    rows = whole.rows()
    assert (rows["src/orchard/parse.py"]["KiB"], rows["docs/parse-notes.md"]["KiB"]) == ("2.0", "30.0") and report["shares"] == []
    for path, row in rows.items():
        assert all(row[key] == before[path][key] for key in ("Path", "Task", "Action", "Section", "Growth"))
    kept = whole.plan_file.read_bytes()
    assert whole.write_back()["changes"] == [] and whole.plan_file.read_bytes() == kept


def test_a_broken_copy_leaves_the_write_set_and_is_reported(tmp_path, capsys):
    whole = Whole(tmp_path, capsys)
    (whole.half / SECOND).write_text("{", encoding="utf-8")
    kept = whole.rows()
    assert Path(SECOND).name in str(whole.write_back()["errors"]) and whole.rows() == kept
    report = {"unreadable": [], "changes": [], "left": [], "shares": []}
    tsd._write_writeset(tsw._Buffers(), report, whole.plan_file, whole.half, whole.root, tsw._FileCache())
    assert report["unreadable"][0]["what"] == "Write-Set" and Path(SECOND).name in report["unreadable"][0]["reason"] and report["changes"] == []


def test_a_value_of_a_wrong_type_is_an_error_that_names_the_place(pair, capsys, monkeypatch):
    def boom(*_args):
        raise TypeError("no text")
    pair.write(["a.md"], ["b.md"])
    monkeypatch.setattr(tt, "_typed_targets", boom)
    monkeypatch.setattr(tt, "_sizes_behind", boom)
    code, out = check(capsys, *pair.files)
    assert code == 2 and str(pair.files[0]) in out
    assert figures(pair, [("a.md", 1)]) == [(None, None, None)]


def test_the_sprint_plan_as_an_output_settles(tmp_path, capsys):
    whole = Whole(tmp_path, capsys)
    data = json.loads(whole.copy.read_text(encoding="utf-8"))
    name = whole.plan_file.relative_to(whole.root).as_posix()
    data["session"]["tasks"][0]["outputs"][0].update(path=name, action="edit")
    whole.copy.write_text(json.dumps(data), encoding="utf-8")
    text = whole.plan_file.read_text(encoding="utf-8")
    whole.plan_file.write_text(text.replace("`src/orchard/parse.py`", f"`{name}`"), encoding="utf-8")
    whole.write_back()
    assert whole.write_back()["changes"] == []
