"""Tests for scripts/plan_path_checks.py: the checks on a path, a task or an owner in text that no field holds."""

import json
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_checks as pc
import plan_path_checks as ppc
import plan_texts
import test_plan_checks
from test_plan_checks import one, run, tree, write

root = test_plan_checks.root  # the fixture
NAMES = ("text-read", "text-write", "text-path", "pointer", "task-mention", "typed-owner")
TASK = "Sprint-01-Ledger/Session-01-Rows/QZX-S01-01-01-Sonnet-Task1.md"
SPRINT = "Sprint-01-Ledger/QZX-S01-Sprint-Plan.md"
ROWS = {"path": "docs/rows.md", "action": "create"}
SECOND = {"outputs": [ROWS]}


def step(text, *others, mode="DELEGATED", **more):
    """A task with one step, and the other tasks of its session."""
    return tree([{"steps": [{"text": text, **more.pop("step", {})}], **more}, *others], mode=mode)


def reads(*paths):
    return {"step": {"reads": [{"path": path, "for": "The rows"} for path in paths]}}


def note(text, *others, mode="DELEGATED", **more):
    return {**tree([more, *others], mode=mode), TASK: f"# Task\n\n## Notes for Agent\n\n{text}\n"}


def reported(files, root, name):
    return [row["command"] for row in run(files, root, name, at="lint")]


def test_the_entries_are_in_the_list_with_their_moments():
    assert tuple(row["id"] for row in ppc.CHECKS) == NAMES and set(NAMES) < {row["id"] for row in pc.CHECKS}
    for row in ppc.CHECKS:
        assert (row["versions"], row["moments"], row["severity"]) == ((2,), ("lint", "build", "review"), "WARNING")


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("moment", ["lint", "build", "review", "dispatch", "close"])
def test_each_entry_reports_its_faulty_sample_and_passes_its_good_one(root, name, moment):
    held = next(row for row in ppc.CHECKS if row["id"] == name)
    assert len(run(held["bad"]["tree"], root, name, at=moment)) == (moment in held["moments"])
    assert run(held["good"]["tree"], root, name, at=moment) == []


def test_a_path_and_a_task_in_one_sentence_give_one_hit_each(root):
    text = "Compare with scripts/a.py, as in task S01-01-02."
    files = step(text, SECOND)
    for name, word in (("text-read", "`scripts/a.py`"), ("pointer", "task QZX-S01-01-02")):
        row = one(run(files, root, name), "WARNING", word)
        assert (row["command"], row["field"], row["session"]) == (text, "task[0].steps[0].text", "S01-01")
        assert text in files[row["file"]].split("\n")[row["line"] - 1]
    assert reported(files, root, "task-mention") == []


def test_a_session_of_version_1_gives_no_hit(root):
    old = {**tree([{}], version=1), TASK: "# Task: One\n\n## Execution Steps\n\n1. Write `docs/lost.md` as in task S01-01-02.\n"}
    assert [row for row in run(old, root) if row["check"] in NAMES] == []


def test_odd_values_end_in_no_crash(root):
    for text in ("", "| a | `docs/x.md` |", "`", "[a](", "``docs/a.md``", "[a]()", "~nobody/x.md", "`" + "a/" * 400 + "x.md`"):
        for files in (step(text), note(f"- One.\n{text}\n- Two.")):
            assert [row for row in run(files, root) if "crashed" in row["message"]] == []
    odd = tree([{"steps": [{"text": "Write `docs/a.md`, see task 2 and 4 rows."}], "outputs": [{"path": 4}, "x"], "takes": ["x", {"name": 3}], "untouched": [{"path": 5}, 6], "effects": [{"target": 7}]}])
    assert [row for row in run(odd, root) if "crashed" in row["message"]] == []
    assert [row for row in run({**tree([{}]), TASK: ""}, root) if row["check"] in NAMES] == []


def test_a_mark_stands_for_each_path_of_a_sentence():
    text = "Compare `docs/a.md:12` with .\\tools\\b.py and \"docs/c.json\", not `S01-01-02` or Node.js."
    clean, paths = ppc.masked(text)
    assert sorted(paths) == ["docs/a.md", "docs/c.json", "tools/b.py"] and [ppc.MARK.format(k) in clean for k in range(3)] == [True] * 3 and "S01-01-02" in clean
    for plain in ("Read `{slot}/a.md` and `docs/*.md`.", "See https://example.com/a/b.html now.", "The ending `.md` counts.", "It is e.g. version 1.2 and/or later.", ""):
        assert ppc.masked(plain)[1] == []


# ---- text-read

@pytest.mark.parametrize("text", ["Compare the rows with `tools/parse.py`.", "Count the rows in tools/parse.py first.", "Compare the rows with `.\\tools\\parse.py`.", "The step uses `./tools/parse.py`."])
def test_a_path_that_no_field_holds_is_reported(root, text):
    assert reported(step(text), root, "text-read") == [text]
    for held in ("tools/parse.py", "./tools/parse.py", "tools\\parse.py", "tools/", "tools"):
        assert reported(step(text, **reads(held)), root, "text-read") == []


def test_a_run_an_output_and_an_untouched_path_hold_it_too(root):
    text = "Compare the rows with `tools/parse.py`."
    assert reported(step(text, step={"runs": [{"command": "grep -c x tools/parse.py"}]}), root, "text-read") == []
    assert reported(step(text, outputs=[{"path": "tools/parse.py", "action": "edit"}]), root, "text-read") == []
    assert reported(step(text, untouched=[{"path": "tools/parse.py", "why": "x"}]), root, "text-read") == []


@pytest.mark.parametrize("text", ["Never open `tools/parse.py`.", "Run `tools/parse.py` once.", "The ending `.py` counts.", "Read `{plugin_root}/tools/parse.py`.", "Use Node.js here.", "Measure the rows with the real `parse.py`."])
def test_a_sentence_that_asks_for_no_read_passes(root, text):
    assert reported(step(text), root, "text-read") == []


def test_a_criterion_a_note_and_the_text_below_a_step_are_read(root):
    text = "Each row of `tools/parse.py` has a key."
    row = one(run(tree([{"criteria": [{"id": "C1", "text": text, "checks": []}]}]), root, "text-read"), "WARNING")
    assert row["field"] == "task[0].criteria[0].text"
    row = one(run(note("Go on.\n\nRead `tools/parse.py` first."), root, "text-read"), "WARNING")
    assert (row["file"], row["line"], row["field"], row["command"]) == (TASK, 7, "S01-01-01 Notes for Agent", "Read `tools/parse.py` first.")
    assert reported(note("The file `tools/parse.py` is old."), root, "text-read") == []


@pytest.mark.parametrize("first", ["Update `docs/list.md` first.", "See `docs/list.md`."])
def test_a_read_behind_a_sentence_of_another_check_is_reported_once(root, first):
    second = "Compare the rows with `docs/list.md`."
    steps = {"steps": [{"text": text} for text in (first, second, "Count the rows of `docs/list.md`.")]}
    assert reported(tree([steps, steps]), root, "text-read") == [second, second]
    assert reported(tree([{"steps": steps["steps"][1:]}]), root, "text-read") == [second]
    assert reported(tree([{"steps": [{**steps["steps"][0], "reads": [{"path": "docs/list.md", "for": "The rows"}]}, *steps["steps"][1:]]}]), root, "text-read") == []


# ---- text-write

@pytest.mark.parametrize("text", [
    "Write the rows into `docs/list.md`.", "Then add a row to docs/list.md.", "Edit `docs/list.md`.", "Count the rows, and update the table `docs/list.md`.", "Fix the heading of `docs/list.md`.",
    "Amend the note in `docs/list.md`.", "The runner must append one line to `docs/list.md`.", "Delete `docs/rows.md` and `docs/list.md`."])
def test_a_write_that_no_output_holds_is_reported(root, text):
    row = one(run(step(text, outputs=[ROWS]), root, "text-write"), "WARNING", "`docs/list.md`", "Add the output")
    assert row["command"] == text and "`docs/rows.md`" not in row["message"]
    assert reported(step(text, outputs=[ROWS]), root, "text-read") == []
    for path in ("docs/list.md", "docs/", ".\\docs\\list.md"):
        assert reported(step(text, outputs=[ROWS, {"path": path, "action": "edit"}]), root, "text-write") == []


@pytest.mark.parametrize("text", [
    "Do not edit `docs/list.md`.", "Never write to `docs/list.md`.", "Write the rows as in `docs/list.md`.", "Add the rows of `docs/list.md` to `docs/rows.md`.", "Compare the write in `docs/list.md`.",
    "Write a summary of `docs/list.md`.", "Record what stands in `docs/list.md`.", "Write \"edit `docs/list.md`\" into the log.", "Task 2 runs later and writes `docs/list.md`.", "This task repairs nothing and does not edit `docs/list.md`.", "Do not read, edit or write `docs/list.md`.", "Check the rule, as amended, in `docs/list.md`.", "Read `docs/list.md`."])
def test_a_sentence_that_orders_no_such_write_passes(root, text):
    assert reported(step(text, outputs=[ROWS]), root, "text-write") == []


def test_a_split_part_and_a_scratch_folder_are_no_foreign_write(root):
    assert reported(step("Write `docs/rows-1.md`.", outputs=[{**ROWS, "split": ["rows-1.md", "rows-2.md"]}]), root, "text-write") == []
    assert reported(step("Write the copy into `scratch/a/x.md`.", takes=[{"kind": "scratch", "name": "scratch/a"}]), root, "text-write") == []


@pytest.mark.parametrize(("text", "name"), [
    ("Record each miss in Recovery.", "the Recovery file"), ("Update the Recovery file.", "the Recovery file"), ("Mark the row in the recovery row.", "the Recovery file"),
    ("Then update the Orchestration.", "the Orchestration"), ("Add a row to the Sprint Plan.", "the Sprint Plan"), ("Edit the Master Plan.", "the Master Plan"),
    ("Update `QZX-S01-01-Recovery.md`.", "`QZX-S01-01-Recovery.md`")])
def test_a_note_that_tells_a_runner_to_write_a_plan_file_depends_on_the_mode(root, text, name):
    assert one(run(note(text), root, "text-write"), "WARNING", name)["command"] == text
    assert reported(note(text, mode="DIRECT"), root, "text-write") == []
    assert reported(note(text, runs_in="main"), root, "text-write") == []


@pytest.mark.parametrize("text", ["Never update Recovery.", "Do not read, edit or write Recovery.", "Copy the facts from the Recovery file.", "The orchestrator writes the Recovery file.", "Write the recovery procedure.", "Return the row for Recovery.", "Read the Sprint Plan."])
def test_a_plan_file_that_the_runner_does_not_write_passes(root, text):
    assert reported(note(text), root, "text-write") == []


# ---- text-path

@pytest.mark.parametrize("text", ["Count `docs/lost.md`.", "Count the rows of docs/lost.md now.", "Follow [the list](docs/lost.md#rows).", "Count `docs\\lost.md:12`.", "Read the folder `lost/rows/`."])
def test_a_path_that_nothing_holds_is_reported(root, text):
    assert reported(step(text), root, "text-path") == [text]


def test_the_disk_an_output_of_any_task_and_a_plan_file_hold_a_path(root):
    text = "Count `docs/lost.md`."
    for output in ({"path": "./docs/lost.md", "action": "create"}, {"path": "docs/", "action": "edit", "endings": [".md"]}, {"path": "docs/new.md", "action": "move", "moved_from": "docs/lost.md"}):
        assert reported(tree([{"steps": [{"text": text}]}], [{"outputs": [output]}]), root, "text-path") == []
    assert reported(step("Read [the state](QZX-S01-01-Orchestration.md) and `Session-01-Rows/QZX-S01-01-Orchestration.md`."), root, "text-path") == []
    (root / "docs" / "lost.md").write_text("x", encoding="utf-8")
    assert reported(step(text), root, "text-path") == []


@pytest.mark.parametrize("text", [
    "The file `docs/lost.md` does not exist.", "Write `docs/{slot}.md`.", "Count `docs/*.md`.", "See https://example.com/docs/lost.md now.", "Open [the page](https://example.com/x.md).", "Go to [the part](#rows).",
    "Read `lost.md`.", "Use a read/write lock.", "Look at example.com/docs/a.html first.", "Copy it into `OUT/rows.md`.", "The folder `Archive/` counts.", "Search for `[a](docs/lost.md)`."])
def test_a_text_without_one_file_passes(root, text):
    assert reported(step(text), root, "text-path") == []


def test_every_plan_file_is_read_in_both_forms_of_a_plan(root):
    files = {**tree([{}]), SPRINT: "# Sprint\n\n## Overview\n\nRead [it](docs/lost.md) and `docs/lost.md`.\n"}
    row = one(run(files, root, "text-path"), "WARNING", "`docs/lost.md`")
    assert (row["file"], row["line"], row["session"]) == (SPRINT, 5, "")
    folder = write(root / "planwise" / "Plans" / "A plan \u00e9", files, newline="\r\n")
    row = one(run(folder, root, "text-path"), "WARNING", "`docs/lost.md`")
    assert row["file"].endswith(SPRINT) and row["line"] == 5


def test_a_path_from_a_folder_above_an_output_is_there(root):
    (root / "inner" / "tests").mkdir(parents=True)
    (root / "inner" / "tests" / "test_a.py").write_text("x", encoding="utf-8")
    text = "Count `tests/test_a.py`."
    assert reported(step(text, outputs=[{"path": "inner/src/a.py", "action": "create"}]), root, "text-path") == [] and reported(step(text), root, "text-path") == [text]


def test_a_write_without_an_output_is_no_dead_path_too(root):
    files = step("Write `docs/lost.md`.")
    assert (len(reported(files, root, "text-write")), reported(files, root, "text-path")) == (1, [])


# ---- pointer

@pytest.mark.parametrize("text", ["Sort the rows as in task S01-01-02.", "See QZX-S01-01-02 for the order.", "Use the same order as task 2.", "Sort the rows per `S01-01-02`."])
def test_a_pointer_to_a_task_that_nobody_reads_is_reported(root, text):
    assert one(run(step(text, SECOND), root, "pointer"), "WARNING", "task QZX-S01-01-02")["command"] == text
    assert reported(step(text, SECOND, **reads("docs/rows.md")), root, "pointer") == []


def test_a_cited_fact_links_the_two_tasks(root):
    text = "Sort {fact:rows} rows as in task S01-01-02, which gave 4."
    for maker, expected in (("QZX-S01-01-02", []), ("QZX-S01-01-03", [text])):
        files = tree([{"steps": [{"text": text}]}, SECOND, {}], facts=[{"id": "rows", "kind": "handoff", "made_by": maker}])
        assert reported(files, root, "pointer") == expected


@pytest.mark.parametrize("text", ["See `docs/order.md`.", "Sort the rows as described in docs/order.md.", "Sort them per `docs/order.md`."])
def test_a_pointer_to_a_file_is_reported_once(root, text):
    assert one(run(step(text), root, "pointer"), "WARNING", "`docs/order.md`")["command"] == text
    assert reported(step(text), root, "text-read") == [] and reported(step(text, **reads("docs/order.md")), root, "pointer") == []


@pytest.mark.parametrize("text", ["Sort the rows as the survey says.", "The report lists the keys.", "Take the keys from the audit.", "Sort them according to the design."])
def test_a_document_that_a_word_alone_names_is_reported(root, text):
    one(run(step(text), root, "pointer"), "WARNING", "'the ", "by its path")
    word = next(name for name in ("survey", "report", "audit", "design") if name in text)
    assert reported(step(text, **reads(f"docs/Key-{word.title()}.md")), root, "pointer") == []


@pytest.mark.parametrize("text", [
    "Write the report.", "See step 3.", "Take one row per file.", "Count the rows as in S09-01-02.", "Go on as in task S01-01-01.", "Search for \"see `docs/order.md`\".", "The report prints the keys.",
    "Survey the rows of the design tokens.", "Write the count in the report.", "The report says whether a key was lost."])
def test_a_sentence_that_points_nowhere_passes(root, text):
    assert reported(step(text, SECOND), root, "pointer") == []


# ---- task-mention

@pytest.mark.parametrize("text", ["Task S01-01-02 gives 14 rows.", "The name `parse_rows` comes from QZX-S01-01-02.", "Expect 40% more than task 2 found."])
def test_a_value_beside_an_unlinked_task_is_reported(root, text):
    assert one(run(step(text, SECOND), root, "task-mention"), "WARNING", "QZX-S01-01-02", "made_by")["command"] == text
    assert reported(step(text, SECOND, **reads("docs/rows.md")), root, "task-mention") == []


def test_a_later_task_that_reads_this_one_is_linked_too(root):
    later = {"steps": [{"text": "Go.", "reads": [{"path": "docs/own.md", "for": "x"}]}]}
    text = "Write 14 rows for task S01-01-02."
    assert reported(step(text, later, outputs=[{"path": "docs/own.md", "action": "create"}]), root, "task-mention") == []
    assert reported(step(text, later), root, "task-mention") == [text]


@pytest.mark.parametrize("text", ["Task S01-01-02 runs first.", "Start behind task 2, in step 3.", "Task S01-01-01 gives 14 rows.", "Task S07-01-02 gives 14 rows.", "ABC-S01-01-02 gives 14 rows.", "Write it into `## Open points` that task 2 reads.", "The name `rows` counts; task 2 runs later.", "Use `rows` if task 2 fails.", "Keep \u00a75.1 as task 2 left it.", "Change 4 waits for task 2.", "Session-03 Task 2 gives 14 rows."])
def test_a_task_without_a_value_or_of_no_plan_passes(root, text):
    assert reported(step(text, SECOND), root, "task-mention") == []


# ---- typed-owner

@pytest.mark.parametrize(("text", "part"), [
    ("This task writes `docs/rows.md`.", "QZX-S01-01-02 writes it"), ("Task S01-01-02 owns docs/list.md.", "does not hold"), ("`docs/rows.md` is written by task 1.", "QZX-S01-01-02 writes it"),
    ("No other task edits `docs/rows.md`.", "QZX-S01-01-02 writes"), ("Task 2 never writes `docs/rows.md`.", "QZX-S01-01-02 writes"), ("Task S01-01-02 reads `docs/keys.md`.", "reads `docs/keys.md`"),
    ("`docs/rows.md` stays untouched.", "unchanged, and QZX-S01-01-02"), 
    ("The file `docs/rows.md` is not edited.", "unchanged")])
def test_a_sentence_that_differs_from_the_fields_is_reported(root, text, part):
    assert one(run(step(text, SECOND), root, "typed-owner"), "WARNING", part, "Correct the sentence")["command"] == text


@pytest.mark.parametrize("text", [
    "Task S01-01-02 writes `docs/rows.md`.", "`docs/rows.md` is created by task 2.", "Only task 2 writes docs/rows.md.", "`docs/keys.md` stays untouched.", "The heading of `docs/rows.md` is unchanged.",
    "Count the unchanged rows of `docs/rows.md`.", "Task S07-01-01 writes `docs/rows.md`.", "The parser writes `docs/rows.md`.", "`docs/rows.md` is not unchanged.", "No task writes `docs/keys.md`.", "The test in docs/rows.md passes unchanged.", "The pin `docs/rows.md` still passes unchanged."])
def test_a_sentence_that_fits_the_fields_passes(root, text):
    assert reported(step(text, SECOND), root, "typed-owner") == []


def test_only_one_owner_and_a_typed_untouched_path(root):
    both = step("Only task 2 writes `docs/rows.md`.", SECOND, SECOND)
    one(run(both, root, "typed-owner"), "WARNING", "QZX-S01-01-03 writes `docs/rows.md` too")
    assert reported(step("`docs/rows.md` stays unchanged.", SECOND, untouched=[{"path": "docs/rows.md", "why": "x"}]), root, "typed-owner") == []


@pytest.mark.parametrize("text", ["Leave docs/rows.md unchanged.", "Untouched: `docs/keys.md`, `docs/rows.md`.", "Keep `docs/rows.md` untouched."])
def test_an_order_to_leave_a_file_speaks_of_its_own_task(root, text):
    assert reported(step(text, SECOND), root, "typed-owner") == [] and reported(step(text, **SECOND), root, "typed-owner") == [text]
    files = {**tree([SECOND]), SPRINT: f"# Sprint\n\n## Overview\n\n{text}\n"}
    assert reported(files, root, "typed-owner") == [text]


WRITERS = [{"outputs": [{**ROWS, "section": "## Crates"}]}, {"effects": [{"kind": "database", "target": "database: orchard: crates, keys"}]}]


@pytest.mark.parametrize("writer", WRITERS)
def test_a_sprint_plan_that_calls_a_written_table_untouched_is_reported(root, writer):
    text = "The table `crates` stays untouched."
    files = {**tree([writer]), SPRINT: f"# Sprint\n\n## Overview\n\n{text} The table `pears` stays untouched.\n"}
    row = one(run(files, root, "typed-owner"), "WARNING", "the table `crates`", "QZX-S01-01-01")
    assert (row["command"], row["file"], row["line"]) == (text, SPRINT, 5)


def test_a_file_that_a_task_of_the_sprint_before_edits_is_not_untouched(root):
    files = tree([{"outputs": [ROWS]}])
    later = {name.replace("Sprint-01", "Sprint-02").replace("QZX-S01", "QZX-S02"): text for name, text in tree([{"steps": [{"text": "`docs/rows.md` stays untouched."}]}]).items() if "Session-" in name}
    name = next(name for name in later if name.endswith("-Fields.json"))
    data = json.loads(later[name])
    data["sprint"]["number"] = 2
    row = one(run({**files, **later, name: json.dumps(data, indent=1)}, root, "typed-owner"), "WARNING", "QZX-S01-01-01 writes it")
    assert row["session"] == "S02-01"


@pytest.mark.parametrize("writer", WRITERS)
def test_a_sprint_plan_that_calls_a_table_of_the_sprint_before_untouched_is_reported(root, writer):
    text = "The table `crates` stays untouched."
    files = tree([writer])
    later = {name.replace("Sprint-01", "Sprint-02").replace("QZX-S01", "QZX-S02"): body for name, body in tree([{}]).items() if "Session-" in name}
    name = next(name for name in later if name.endswith("-Fields.json"))
    data = json.loads(later[name])
    data["sprint"]["number"] = 2
    plan = SPRINT.replace("Sprint-01", "Sprint-02").replace("QZX-S01", "QZX-S02")
    own = {**files, **later, name: json.dumps(data, indent=1), plan: f"# Sprint\n\n## Overview\n\n{text} The table `pears` stays untouched.\n"}
    row = one(run(own, root, "typed-owner"), "WARNING", "the table `crates`", "QZX-S01-01-01")
    assert (row["command"], row["file"], row["line"]) == (text, plan, 5)


def test_a_writer_in_a_session_of_version_1_counts(root):
    files = tree([{}], [{"steps": [{"text": "`docs/rows.md` stays untouched."}]}])
    name = next(name for name in files if name.endswith("S01-02-Fields.json"))
    data = json.loads(files[name])
    data["plan"]["spec_version"], data["session"]["spec_version"] = 1, 2
    old = {TASK: "# Task: One\n\n**Task ID:** QZX-S01-01-01\n**Output:** `docs/rows.md`\n"}
    mixed = {**{key: text for key, text in files.items() if not key.endswith("S01-01-Fields.json")}, **old, name: json.dumps(data, indent=1)}
    one(run(mixed, root, "typed-owner"), "WARNING", "QZX-S01-01-01 writes it")


def test_the_function_reads_a_design_file(root):
    plan = pc.Plan(tree([{}, SECOND]), root)
    plan.check = next(row for row in ppc.CHECKS if row["id"] == "typed-owner")
    text = "# Design\n\n## Files\n\nTask S01-01-01 writes `docs/rows.md`. This task writes `docs/keys.md`.\n"
    (record, message), = ppc.typed_owner_in(plan, plan_texts.texts_of("docs/design.md", text))
    assert (record.file, record.line, record.text) == ("docs/design.md", 5, "Task S01-01-01 writes `docs/rows.md`.") and "QZX-S01-01-02 writes it" in message
    assert list(ppc.typed_owner_in(plan, [])) == []


# ---- a folder with the sign of the home folder

@pytest.fixture
def home(root, tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    write(tmp_path / "home" / "orchard-app", {"src/rows.py": "x\n", "docs/list.md": "x\n"})
    return root


def test_a_repository_below_the_home_folder_holds_a_path(home):
    texts = ("Count `src/rows.py`.", "Read [the list](docs/list.md).", "Count the rows of docs/list.md now.")
    assert [reported(step(text), home, "text-path") for text in texts] == [[text] for text in texts]
    write(home, {"planwise/config.yaml": "project:\n  name: Orchard\nrepos:\n  - path: ~/orchard-app\n"})
    assert [reported(step(text), home, "text-path") for text in texts] == [[], [], []]
    for text in ("Count `src/lost.py`.", "Read [the list](docs/lost.md).", "Count `orchard-app/src/rows.py`."):
        assert reported(step(text), home, "text-path") == [text]


def test_a_task_folder_and_an_output_below_the_home_folder_hold_a_path(home):
    text = "Count `src/rows.py`."
    assert reported(step(text, folder="~/orchard-app"), home, "text-path") == []
    assert reported(step(text, outputs=[{"path": "~/orchard-app/docs/new.md", "action": "create"}]), home, "text-path") == []
    assert reported(step(text, folder="~/orchard-app/docs"), home, "text-path") == [text]
    assert reported(step(text, folder="~nobody-here/app"), home, "text-path") == [text]
