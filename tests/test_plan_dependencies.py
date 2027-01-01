"""Tests for scripts/plan_dependencies.py: the graph of a plan, and what an open gate holds.

Every tree is the one the renderer writes for a sample spec of three sprints, with two sessions
of two tasks each. A case then changes one line of a rendered file.
"""

import copy
import itertools
import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_dependencies as pd
import scaffold_plan as sp
from test_scaffold_plan import make_spec

TASKS = [f"PNT-S{a:02d}-{b:02d}-{c:02d}" for a in (1, 2, 3) for b in (1, 2) for c in (1, 2)]
ENDS = [f"PNT-S{a:02d}-{b:02d}-END" for a in (1, 2, 3) for b in (1, 2)]


def pantry_spec() -> dict:
    """`make_spec` with the abbreviation PNT and two more sprints. No two tasks share a path."""
    spec = make_spec()
    spec.update(abbrev="PNT", plan_name="Pantry", ordering="Sprint one, then two, then three",
                optional_sections=["Contract Keys"])
    first = spec["sprints"][0]
    spec["sprints"] = [copy.deepcopy(first) for _ in range(3)]
    for number, sprint in enumerate(spec["sprints"], 1):
        sprint.update(number=number, name=f"Shelf{'ABC'[number - 1]}")
        for session in sprint["sessions"]:
            session["prerequisite"] = "None"
            for task in session["tasks"]:
                task["depends_on"] = []
                place = f"{number}{session['number']}{task['number']}"
                task["outputs"] = [f"src/pantry/made_{place}.py"]
                task["required_context"][0]["path"] = f"src/pantry/read_{place}.py"
    return spec


@pytest.fixture(scope="module")
def rendered():
    files, _rec = sp.render_all(pantry_spec(), sp.DEFAULT_TEMPLATES)
    return files


class Plan:
    """One rendered plan on disk, with one edit per method."""

    def __init__(self, root: Path):
        self.root = root

    def find(self, pattern: str) -> Path:
        (path,) = self.root.glob(f"Sprint-*/Session-*/{pattern}")
        return path

    def task(self, tid: str) -> Path:
        return self.find(f"{tid}-*.md")

    def recovery(self, session: str) -> Path:
        return self.find(f"{session}-Recovery.md")

    def orchestration(self, session: str) -> Path:
        return self.find(f"{session}-Orchestration.md")

    @property
    def master(self) -> Path:
        (path,) = self.root.glob("*-Master-Plan.md")
        return path

    def sprint_plan(self, number: int) -> Path:
        (path,) = self.root.glob(f"Sprint-{number:02d}-*/*-Sprint-Plan.md")
        return path

    @staticmethod
    def rewrite(path: Path, pattern: str, replacement: str) -> None:
        text, count = re.subn(pattern, lambda _m: replacement, path.read_text(encoding="utf-8"), count=1)
        assert count == 1, (path.name, pattern)
        path.write_text(text, encoding="utf-8")

    def depends(self, tid: str, value: str) -> None:
        self.rewrite(self.task(tid), r"\*\*Depends On:\*\*[^\n]*", f"**Depends On:** {value}".rstrip())

    def output(self, tid: str, value: str) -> None:
        self.rewrite(self.task(tid), r"\*\*Output:\*\*[^\n]*", f"**Output:** {value}")

    def reads(self, tid: str, cell: str) -> None:
        self.rewrite(self.task(tid), r"\| 1 \| `src/pantry/read_\d+\.py` \|", f"| 1 | {cell} |")

    def prerequisite(self, session: str, value: str) -> None:
        self.rewrite(self.orchestration(session), r"\*\*Prerequisite:\*\*[^\n]*",
                     f"**Prerequisite:** {value}".rstrip())

    def status(self, tid: str, status: str) -> None:
        session, step = tid.rsplit("-", 1)
        path = self.recovery(session)
        row = re.search(rf"(?m)^(\| {int(step)} \|[^|]*\|[^|]*\|) PENDING \|", path.read_text(encoding="utf-8"))
        assert row, tid
        self.rewrite(path, re.escape(row.group(0)), f"{row.group(1)} {status} |")

    def tracking(self, session: str, status: str) -> None:
        sprint, number = re.search(r"S(\d+)-(\d+)", session).groups()
        row = re.search(rf"(?m)^(\| Sprint-{sprint} \| Session-{number}-\w+ \|)[^|]*\|",
                        self.master.read_text(encoding="utf-8"))
        self.rewrite(self.master, re.escape(row.group(0)), f"{row.group(1)} {status} |")

    def finish(self, session: str) -> None:
        for step in ("01", "02"):
            self.status(f"{session}-{step}", "COMPLETE")
        self.tracking(session, "✅ COMPLETE")

    def key_rows(self, *rows: tuple[str, str]) -> None:
        """Replace the Contract Keys row the template left open. A row is (producer, consumer)."""
        lines = [f"| `shelf_{i}` | function | `shelf_{i}()` | assumption | {made} | {used} |"
                 for i, (made, used) in enumerate(rows)]
        self.rewrite(self.master, r"\| `<!-- FILL: \{KeyName\}[^\n]*", "\n".join(lines))

    def key_rows_text(self, row: str) -> None:
        self.rewrite(self.master, r"\| `shelf_0`[^\n]*", row)

    def consumes_row(self, sprint: int, producer: str, consumer: str) -> None:
        self.rewrite(self.sprint_plan(sprint), r"\| `<!-- FILL: \{ProducerCommit\}[^\n]*",
                     f"| `ShelfCommit` | the commit | {producer} | `git log -1` | it descends | {consumer} |")

    def load(self) -> pd.PlanGraph:
        return pd.load_graph(self.root)

    def needs(self, nid: str) -> set[str]:
        return set(self.load().nodes[nid].needs)


@pytest.fixture
def plan(rendered, tmp_path):
    root = tmp_path / "Pantry"
    sp.write_tree(rendered, root)
    return Plan(root)


def before(nid: str) -> set[str]:
    """Every task earlier than the node, in plan order."""
    return {tid for tid in TASKS if tid < nid}


def ends_before(session: str) -> set[str]:
    return {end for end in ENDS if end < session}


def held_everything(plan: Plan, tid: str, *words: str) -> None:
    """The task needs every earlier task, the graph has one warning, and the warning holds `words`."""
    graph = plan.load()
    assert set(graph.nodes[tid].needs) == before(tid)
    assert len(graph.warnings) == 1, graph.warnings
    for word in (tid, *words):
        assert word in graph.warnings[0]
    assert tid not in pd.runnable_tasks(graph, tid.rsplit("-", 1)[0], set()).runnable


def test_the_rendered_plan_reads_clean(plan):
    graph = plan.load()
    assert graph.warnings == []
    assert list(graph.nodes) == sorted(TASKS + ENDS)
    node = graph.nodes["PNT-S01-02-01"]
    assert (node.session, node.kind, node.status, node.complete, node.needs) == (
        "PNT-S01-02", "task", "PENDING", False, {})
    assert node.path == plan.task(node.id).resolve()
    assert (node.reads, node.writes) == ({"src/pantry/read_121.py"}, {"src/pantry/made_121.py"})
    end = graph.nodes["PNT-S01-02-END"]
    assert (end.kind, end.path) == ("end", plan.orchestration("PNT-S01-02").resolve())
    assert set(end.needs) == {"PNT-S01-02-01", "PNT-S01-02-02"}


def test_only_an_unreadable_plan_folder_raises(tmp_path):
    with pytest.raises(OSError, match="absent"):
        pd.load_graph(tmp_path / "absent")
    assert pd.load_graph(tmp_path).nodes == {}


# --- the spellings ----------------------------------------------------------


@pytest.mark.parametrize("value", ["1", "01", "Task 01", "task 1", "`01`", "**01**", "01 (the row ledger)"])
def test_depends_own_session_number(plan, value):
    plan.depends("PNT-S01-02-02", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S01-02-02"].needs) == {"PNT-S01-02-01"}
    assert graph.warnings == []


@pytest.mark.parametrize("value", ["1-2", "01–02", "Tasks 1 to 2"])
def test_depends_range_covers_a_lettered_step(plan, value):
    lettered = plan.task("PNT-S01-01-01")
    text = lettered.read_text(encoding="utf-8").replace("PNT-S01-01-01", "PNT-S01-01-01b")
    lettered.with_name("PNT-S01-01-01b-Sonnet-Extra.md").write_text(text, encoding="utf-8")
    last = plan.task("PNT-S01-01-02")
    text = last.read_text(encoding="utf-8").replace("PNT-S01-01-02", "PNT-S01-01-03")
    last.with_name("PNT-S01-01-03-Opus-Last.md").write_text(text, encoding="utf-8")
    plan.rewrite(plan.recovery("PNT-S01-01"), r"(?m)^\| 2 \|", "| 1b | Extra | Sonnet | PENDING | - | - | - |\n| 2 |")
    plan.rewrite(plan.recovery("PNT-S01-01"), r"(?m)^\| 2 \|", "| 3 | Last | Opus | PENDING | - | - | - |\n| 2 |")
    plan.depends("PNT-S01-01-03", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S01-01-03"].needs) == {"PNT-S01-01-01", "PNT-S01-01-01b", "PNT-S01-01-02"}
    assert graph.warnings == []


@pytest.mark.parametrize("value", ["cross-session: PNT-S01-01-02", "cross-sprint: `PNT-S01-01-02`", "PNT-S01-01-02"])
def test_depends_remote_entries(plan, value):
    plan.depends("PNT-S02-01-01", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == {"PNT-S01-01-02"}
    assert graph.warnings == []


S01_01 = {"PNT-S01-01-01", "PNT-S01-01-02", "PNT-S01-01-END"}


@pytest.mark.parametrize("value", ["cross-session: PNT-S01-01", "cross-sprint: `PNT-S01-01`", "PNT-S01-01"])
def test_depends_on_a_whole_session(plan, value):
    """The write-back of a typed plan names each session of a sprint in this form."""
    plan.depends("PNT-S02-01-01", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == S01_01
    assert graph.warnings == []
    held = pd.held_closure(graph, ["PNT-S01-02-01"])
    assert "PNT-S02-01-01" not in held
    assert "PNT-S02-01-01" in pd.held_closure(graph, ["PNT-S01-01-01"])


def test_depends_on_a_whole_session_beside_other_full_ids(plan):
    plan.depends("PNT-S02-02-01", "cross-sprint: PNT-S01-01, cross-session: PNT-S02-01-02 and cross-sprint: PNT-S01-02")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-02-01"].needs) == {
        *S01_01, "PNT-S02-01-02", "PNT-S01-02-01", "PNT-S01-02-02", "PNT-S01-02-END"}
    assert graph.warnings == []


def test_depends_on_a_complete_session_with_a_gate_on_an_open_step(plan):
    """The row of the session reads complete, and nobody answered the gate on its second step."""
    plan.status("PNT-S01-01-01", "COMPLETE")
    plan.tracking("PNT-S01-01", "✅ COMPLETE")
    plan.depends("PNT-S02-01-01", "cross-sprint: PNT-S01-01")
    graph = plan.load()
    held = pd.held_closure(graph, ["PNT-S01-01-02"])
    assert "PNT-S02-01-01" in pd.runnable_tasks(graph, "PNT-S02-01", held).held
    assert "PNT-S02-01-01" in pd.runnable_tasks(graph, "PNT-S02-01", set()).runnable


def test_query_own_tasks_of_a_complete_session_keep_their_order(plan):
    plan.tracking("PNT-S01-01", "✅ COMPLETE")
    plan.depends("PNT-S01-01-02", "01")
    lists = pd.runnable_tasks(plan.load(), "PNT-S01-01", set())
    assert (lists.runnable, lists.waiting) == (["PNT-S01-01-01"], ["PNT-S01-01-02"])


@pytest.mark.parametrize("value", ["- (cross-sprint: PNT-S01-01)", "cross-sprint: PNT-S01-01 (and PNT-S01-02)",
                                   "cross-sprint: PNT-S01-01 (to PNT-S01-02)", "cross-sprint: PNT-S01-01 (also Session-02)",
                                   "cross-sprint: PNT-S01-01, 02", "cross-sprint: PNT-S01-01 and 02",
                                   "cross-sprint: PNT-S01-01, the audit",
                                   "- (cross-sprint: PNT-S01-01 and PNT-S01-02)", "- (cross-sprint: PNT-S01-01 to PNT-S01-02)",
                                   "- (cross-sprint: PNT-S01-01, PNT-S01-02)", "- (cross-sprint: PNT-S01-01 and 02)",
                                   "cross-sprint: PNT-S01-01 (cross-sprint: PNT-S01-01 to PNT-S01-02)"])
def test_unread_whole_session_beside_other_text(plan, value):
    """Other text can name a second session, so a whole session is read only beside other full ids."""
    plan.depends("PNT-S02-01-02", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-02"].needs) >= before("PNT-S02-01-02")
    assert [text for text in graph.warnings if "cannot read the **Depends On:** header" in text]


@pytest.mark.parametrize("value", ["cross-session: PNT-S01-09", "cross-session: JAR-S01-01", "PNT-S02-01",
                                   "cross-session: PNT-S02-02", "cross-sprint: PNT-S03-01"])
def test_unread_session_that_is_not_an_earlier_one_of_the_plan(plan, value):
    plan.depends("PNT-S02-01-02", value)
    held_everything(plan, "PNT-S02-01-02", value)


@pytest.mark.parametrize("value", ["- (cross-sprint: PNT-S01-01-02 -- the index)", "- (see (also PNT-S01-01-02))",
                                   "(reads PNT-S01-01-02)"])
def test_depends_id_inside_an_annotation(plan, value):
    plan.depends("PNT-S02-01-01", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == {"PNT-S01-01-02"}
    assert graph.warnings == []


@pytest.mark.parametrize("value", ["-", "None", "- (parallel group)", "n/a"])
def test_depends_no_need(plan, value):
    plan.depends("PNT-S02-01-01", value)
    graph = plan.load()
    assert graph.nodes["PNT-S02-01-01"].needs == {}
    assert graph.warnings == []


def test_depends_register_rows_add_a_need(plan):
    plan.key_rows(("PNT-S01-01-01", "PNT-S01-02-02, PNT-S02-01-01"))
    plan.consumes_row(3, "PNT-S02-02-01", "PNT-S03-01-02")
    graph = plan.load()
    assert set(graph.nodes["PNT-S01-02-02"].needs) == {"PNT-S01-01-01"}
    assert set(graph.nodes["PNT-S02-01-01"].needs) == {"PNT-S01-01-01"}
    assert set(graph.nodes["PNT-S03-01-02"].needs) == {"PNT-S02-02-01"}
    assert "Contract Keys" in graph.nodes["PNT-S02-01-01"].needs["PNT-S01-01-01"]
    assert graph.warnings == []


@pytest.mark.parametrize("consumer", ["PNT-S02-01-02, external", "PNT-S02-01-02, as the shelf row",
                                      "PNT-S02-01-02, 2 columns", "PNT-S02-01-02 - 3 rows"])
def test_depends_register_consumer_beside_other_text(plan, consumer):
    plan.key_rows(("PNT-S01-01-01", consumer))
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-02"].needs) == {"PNT-S01-01-01"}
    assert graph.warnings == []


def _as_meta(rendered: dict, root: Path) -> Plan:
    """The rendered plan as a Meta plan: every id and file name takes the -META- part."""
    def meta(text: str) -> str:
        return text.replace("PNT-S0", "PNT-META-S0").replace("PNT-Master-Plan", "PNT-META-Master-Plan")

    sp.write_tree({meta(str(name)): meta(text) for name, text in rendered.items()}, root)
    return Plan(root)


def test_depends_meta_plan(rendered, tmp_path):
    meta = _as_meta(rendered, tmp_path / "Meta-PNT")
    meta.depends("PNT-META-S01-02-01", "cross-session: PNT-META-S01-01-02")
    meta.key_rows(("PNT-META-S01-01-01", "PNT-META-S02-01-01"))
    meta.consumes_row(3, "PNT-META-S02-02-01", "PNT-META-S03-01-02")
    meta.prerequisite("PNT-META-S02-02", "PNT-META-S01-01 COMPLETE")
    graph = meta.load()
    assert set(graph.nodes["PNT-META-S01-02-01"].needs) == {"PNT-META-S01-01-02"}
    assert set(graph.nodes["PNT-META-S02-01-01"].needs) == {"PNT-META-S01-01-01"}
    assert set(graph.nodes["PNT-META-S03-01-02"].needs) == {"PNT-META-S02-02-01"}
    assert set(graph.nodes["PNT-META-S02-02-01"].needs) == {"PNT-META-S01-01-END"}
    assert graph.warnings == []


def test_depends_nested_meta_folder_adds_no_node(plan, rendered):
    _as_meta(rendered, plan.root / "Meta-PNT")
    graph = plan.load()
    assert list(graph.nodes) == sorted(TASKS + ENDS)
    assert graph.warnings == []


# --- what holds -------------------------------------------------------------


def test_unread_no_depends_line(plan):
    plan.rewrite(plan.task("PNT-S02-01-02"), r"\*\*Depends On:\*\*[^\n]*\n", "")
    held_everything(plan, "PNT-S02-01-02", "Depends On")


def test_unread_empty_value_before_the_output_line(plan):
    plan.depends("PNT-S02-01-02", "")
    assert "**Depends On:**\n**Output:**" in plan.task("PNT-S02-01-02").read_text(encoding="utf-8")
    held_everything(plan, "PNT-S02-01-02", "Depends On", "**Output:**")


@pytest.mark.parametrize("value", ["(after task 02)", "(after (the) audit)"])
def test_unread_only_a_bracketed_note(plan, value):
    plan.depends("PNT-S02-01-02", value)
    held_everything(plan, "PNT-S02-01-02", value)


@pytest.mark.parametrize("value", ["the ledger audit", "01, the ledger audit", "cross-sprint: Sprint-01", "3-1"])
def test_unread_free_text(plan, value):
    plan.depends("PNT-S02-01-02", value)
    held_everything(plan, "PNT-S02-01-02", value.split(", ")[-1])


@pytest.mark.parametrize("value", ["07", "cross-session: PNT-S01-09-01", "cross-session: JAR-S01-01-01", "1-3"])
def test_unread_id_that_names_no_task(plan, value):
    plan.depends("PNT-S02-01-02", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-02"].needs) >= before("PNT-S02-01-02")
    # The range 1-3 also names the task itself, and that circle of one has a warning of its own.
    (warning,) = [text for text in graph.warnings if "circle" not in text]
    assert value in warning
    assert "PNT-S02-01-02" in warning


@pytest.mark.parametrize("value", ["01,\n02", "\n- 01\n- 02"])
def test_unread_value_on_the_next_line(plan, value):
    plan.depends("PNT-S02-01-02", value)
    held_everything(plan, "PNT-S02-01-02", "Depends On")


@pytest.mark.parametrize("state", ["folder", "bytes"])
def test_unread_task_file(plan, state):
    path = plan.task("PNT-S02-01-02")
    if state == "folder":
        path.unlink()
        path.mkdir()
    else:
        path.write_bytes(b"\xff\xfe\xff")
    held_everything(plan, "PNT-S02-01-02", path.name)
    node = plan.load().nodes["PNT-S02-01-02"]
    assert (node.reads, node.writes, node.status) == (None, None, "PENDING")


def test_unread_step_row_with_no_task_file(plan):
    plan.task("PNT-S02-01-02").unlink()
    held_everything(plan, "PNT-S02-01-02", "no task file")
    assert plan.load().nodes["PNT-S02-01-02"].path is None


def test_unread_session_with_no_folder(plan):
    folder = plan.orchestration("PNT-S02-01").parent
    for path in sorted(folder.rglob("*"), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()
    folder.rmdir()
    graph = plan.load()
    assert [nid for nid in graph.nodes if nid.startswith("PNT-S02-01")] == ["PNT-S02-01-END"]
    node = graph.nodes["PNT-S02-01-END"]
    assert set(node.needs) == {"PNT-S01-01-END", "PNT-S01-02-END"}
    assert (node.path, node.complete) == (None, False)
    assert len(graph.warnings) == 1
    assert "PNT-S02-01" in graph.warnings[0]
    # A task that needs every earlier task needs the end of the session with no task file too.
    plan.depends("PNT-S02-02-01", "the audit")
    assert "PNT-S02-01-END" in plan.needs("PNT-S02-02-01")


def test_unread_register_rows_with_other_ids(plan):
    plan.key_rows(("PNT-S01-01-05a", "PNT-S01-02-02"), ("PNT-S01-01-05a", "external"),
                  ("PNT-S01-01", "the user"))
    plan.consumes_row(3, "PNT-S01-02-01", "PNT-S03-01")
    graph = plan.load()
    assert set(graph.nodes["PNT-S01-02-02"].needs) == before("PNT-S01-02-02")
    for tid in ("PNT-S03-01-01", "PNT-S03-01-02"):
        assert set(graph.nodes[tid].needs) == before(tid)
    held = {"PNT-S01-02-02", "PNT-S03-01-01", "PNT-S03-01-02"}
    assert all(not graph.nodes[tid].needs for tid in TASKS if tid not in held)
    assert len(graph.warnings) == 2, graph.warnings
    assert "PNT-S01-01-05a" in graph.warnings[0]
    assert "PNT-S03-01" in graph.warnings[1]


def test_unread_sprint_plan_holds_its_sprint(plan):
    path = plan.sprint_plan(2)
    path.write_bytes(b"\xff")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-02-01"].needs) == before("PNT-S02-02-01")
    assert graph.nodes["PNT-S03-01-01"].needs == {}
    assert len(graph.warnings) == 1


def test_unread_master_plan_holds_every_task_and_completes_no_session(plan):
    plan.finish("PNT-S01-01")
    assert plan.load().nodes["PNT-S01-01-END"].complete
    plan.master.write_bytes(b"\xff")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == before("PNT-S02-01-01")
    assert not any(graph.nodes[end].complete for end in ENDS)
    assert len(graph.warnings) == 1


@pytest.mark.parametrize("status", ["PARTIAL (2 of 3 tasks COMPLETE)", "🔄 IN PROGRESS, task 01 COMPLETE",
                                    "BLOCKED: complete the audit first", "partially complete"])
@pytest.mark.parametrize("table", [True, False])
def test_unread_session_status_that_only_holds_the_word_complete(plan, status, table):
    if table:
        plan.tracking("PNT-S01-01", status)
    else:
        text = plan.master.read_text(encoding="utf-8")
        plan.master.write_text(re.sub(r"(?m)^\| Sprint-\d+ \| Session-[^\n]*\n", "", text).replace(
            "Session Completion Tracking", "Sessions"), encoding="utf-8")
        plan.rewrite(plan.orchestration("PNT-S01-01"), r"\*\*Status:\*\*[^\n]*", f"**Status:** {status}")
    plan.prerequisite("PNT-S01-02", "PNT-S01-01 COMPLETE")
    graph = plan.load()
    assert not graph.nodes["PNT-S01-01-END"].complete
    assert pd.runnable_tasks(graph, "PNT-S01-02", set()).runnable == []
    (warning,) = [text for text in graph.warnings if "PNT-S01-01" in text]
    assert status in warning


@pytest.mark.parametrize("status", ["✅ COMPLETE (2030-01-15)", "**COMPLETE**", "Complete", "⚠️ COMPLETE (PARTIAL 1-2)",
                                    "Completed 2030-01-15"])
def test_query_session_status_that_reads_complete(plan, status):
    plan.finish("PNT-S01-01")
    plan.rewrite(plan.master, r"✅ COMPLETE", status)
    graph = plan.load()
    assert graph.nodes["PNT-S01-01-END"].complete
    assert graph.warnings == []


def test_unread_open_task_in_a_complete_session(plan):
    """The tracking row decides, as the spec of a session says, and the contradiction is named."""
    plan.tracking("PNT-S01-01", "✅ COMPLETE")
    plan.status("PNT-S01-01-01", "COMPLETE")
    graph = plan.load()
    assert graph.nodes["PNT-S01-01-END"].complete
    assert len(graph.warnings) == 1
    assert "PNT-S01-01-02" in graph.warnings[0]


@pytest.mark.parametrize("status", ["SKIPPED", None])
def test_query_need_on_an_odd_step_of_a_complete_session(plan, status):
    """The row of the session decides, so a task does not wait for good on one step of it."""
    plan.finish("PNT-S01-01")
    plan.rewrite(plan.recovery("PNT-S01-01"), r"(?m)^\| 2 \|[^\n]*\n", f"| 2 | Read | Opus | {status} | - | - | - |\n" if status else "")
    plan.depends("PNT-S01-02-01", "cross-session: PNT-S01-01-02")
    graph = plan.load()
    assert pd.runnable_tasks(graph, "PNT-S01-02", set()).runnable == ["PNT-S01-02-01", "PNT-S01-02-02"]
    # A gate on the step itself still holds it and what needs it, because nobody answered the gate yet.
    held = pd.held_closure(graph, ["PNT-S01-01-02"])
    assert {"PNT-S01-01-02", "PNT-S01-02-01"} <= held
    assert "PNT-S01-02-01" in pd.runnable_tasks(graph, "PNT-S01-02", held).held


@pytest.mark.parametrize("producer", ["the reader tasks of the first sprint", "", "PNT-S01-01-01, the audit",
                                      "PNT-S01-01-01 to PNT-S01-02-01", "PNT-S01-01-01, 02", "PNT-S01-01-01, -02", "JAR-S01-01-01",
                                      "Sprint-01"])
def test_unread_register_producer(plan, producer):
    plan.key_rows((producer, "PNT-S02-01-02"))
    held_everything(plan, "PNT-S02-01-02", "shelf_0", producer)


@pytest.mark.parametrize("producer", ["external", "External (the shelf vendor)", "`external`"])
def test_depends_external_register_producer_is_no_need(plan, producer):
    plan.key_rows((producer, "PNT-S02-01-02"))
    graph = plan.load()
    assert graph.nodes["PNT-S02-01-02"].needs == {}
    assert graph.warnings == []


@pytest.mark.parametrize("consumer,held", [
    ("PNT-S01-02-01 to PNT-S02-01-02", ["PNT-S01-02-01", "PNT-S01-02-02", "PNT-S02-01-01", "PNT-S02-01-02"]),
    ("PNT-S02-01-01, 02", ["PNT-S02-01-01", "PNT-S02-01-02"]),
    ("PNT-S02-01-01 and S03-01-02", ["PNT-S02-01-01", "PNT-S02-01-02", "PNT-S03-01-01", "PNT-S03-01-02"]),
    ("PNT-S02-01-01, -02-02", ["PNT-S02-01-01", "PNT-S02-01-02", "PNT-S02-02-01", "PNT-S02-02-02"]),
    ("each task of Sprint-02", ["PNT-S02-01-01", "PNT-S02-01-02", "PNT-S02-02-01", "PNT-S02-02-02"]),
    ("Sprint-01 to Sprint-03", TASKS[1:]),
    ("Sprints 01, 02, and 03", TASKS[1:]),
    ("PNT-S02-01-01 and task 2", ["PNT-S02-01-01", "PNT-S02-01-02"]),
    ("01, PNT-S02-01-02", ["PNT-S02-01-01", "PNT-S02-01-02"]),
    ("PNT-S02-01-01 … PNT-S02-02-01", ["PNT-S02-01-01", "PNT-S02-01-02", "PNT-S02-02-01"]),
    ("PNT-S02-01-01 <!-- a --> to PNT-S02-02-01", ["PNT-S02-01-01", "PNT-S02-01-02", "PNT-S02-02-01"]),
    ("PNT-S02-01-01-PNT-S02-02-01", ["PNT-S02-01-01", "PNT-S02-01-02", "PNT-S02-02-01"]),
    ("PNT-S02-01-01 to pnt-s02-02-01", ["PNT-S02-01-01", "PNT-S02-01-02"]),
    ("PNT-S02-01-01 to 2 as the shelf row", ["PNT-S02-01-01", "PNT-S02-01-02"]),
    ("PNT-S02-01-01, 2 as the shelf row", ["PNT-S02-01-01", "PNT-S02-01-02"]),
    ("PNT-S02-01-01, 2 COMPLETE", ["PNT-S02-01-01", "PNT-S02-01-02"]),
    ("PNT-S02-01-01, …, PNT-S02-02-01", ["PNT-S02-01-01", "PNT-S02-01-02", "PNT-S02-02-01"]),
    ("PNT-S01-02-01, ..., PNT-S02-02-01",
     ["PNT-S01-02-01", "PNT-S01-02-02", "PNT-S02-01-01", "PNT-S02-01-02", "PNT-S02-02-01"]),
])
def test_unread_register_consumers_in_a_range_or_a_list(plan, consumer, held):
    plan.key_rows(("PNT-S01-01-01", consumer))
    graph = plan.load()
    assert len(graph.warnings) == 1, graph.warnings
    for tid in held:
        assert set(graph.nodes[tid].needs) == before(tid)
    assert [tid for tid in TASKS if graph.nodes[tid].needs] == held


def test_unread_register_consumer_with_a_bare_task_number(plan):
    plan.key_rows(("PNT-S01-01-01", "Task 02"))
    graph = plan.load()
    assert len(graph.warnings) == 1
    assert "Task 02" in graph.warnings[0]


@pytest.mark.parametrize("shape", ["second table", "loose row", "other heading", "other columns"])
def test_unread_register_row_outside_the_first_table(plan, shape):
    plan.key_rows(("external", "external"))
    row = "| `jar` | function | `jar()` | assumption | PNT-S01-01-01 | PNT-S02-01-02 |"
    head = "| Key | Kind | Value | Source | Defining Task | Consuming Tasks |"
    if shape == "second table":
        plan.rewrite(plan.master, r"\| `shelf_0`[^\n]*\n", f"\n{head}\n|---|---|---|---|---|---|\n{row}\n")
    elif shape == "loose row":
        plan.rewrite(plan.master, r"(?<=external \| external \|)\n", f"\n\nMore keys:\n\n{row}\n")
    else:
        plan.key_rows_text(row)
        old, new = (("## Contract Keys", "## Contract Keys (frozen)") if shape == "other heading"
                    else ("Consuming Tasks |", "Read by |"))
        plan.rewrite(plan.master, rf"(?m)^{old}" if old[0] == "#" else re.escape(old), new)
    graph = plan.load()
    assert "PNT-S01-01-01" in graph.nodes["PNT-S02-01-02"].needs
    assert len(graph.warnings) == 1, graph.warnings
    assert "jar" in graph.warnings[0]


def test_depends_another_table_in_the_register_section(plan):
    plan.key_rows(("external", "external"))
    plan.rewrite(plan.master, r"(?<=external \| external \|)\n",
                 "\n\n| Row | Branch |\n|---|---|\n| `jar` | PNT-S02-01-02 picks it |\n")
    graph = plan.load()
    assert graph.nodes["PNT-S02-01-02"].needs == {}
    assert graph.warnings == []


def test_unread_task_file_whose_id_is_no_task_id(plan):
    path = plan.task("PNT-S01-01-02")
    text = path.read_text(encoding="utf-8").replace("PNT-S01-01-02", "PNT-S01-01-FIX")
    path.with_name("PNT-S01-01-FIX-Opus-Mend.md").write_text(text, encoding="utf-8")
    graph = plan.load()
    assert len(graph.warnings) == 1
    assert "PNT-S01-01-FIX" in graph.warnings[0]


def test_unread_second_master_plan(plan):
    plan.master.with_name("JAR-Master-Plan.md").write_text("# Jar\n", encoding="utf-8")
    graph = plan.load()
    assert len(graph.warnings) == 1
    assert "JAR-Master-Plan.md" in graph.warnings[0]


def test_unread_tracking_table(plan):
    plan.rewrite(plan.master, r"(\| Sprint \| Session \|[^\n]*\n)\|[^\n]*", "| Sprint | Session | Status |")
    graph = plan.load()
    assert any("tracking table" in text for text in graph.warnings), graph.warnings


def _reachable(graph: pd.PlanGraph, start: str) -> set[str]:
    """Every node that the start waits for, directly or through others."""
    found, todo = set(), list(graph.nodes[start].needs)
    while todo:
        nid = todo.pop()
        if nid not in found:
            found.add(nid)
            todo += graph.nodes[nid].needs
    return found


UNREADABLE = "PNT-S01-01 COMPLETE (`PNT-META-S01-01-Parity.md` exists)"


def test_unread_prerequisite_does_not_wait_for_a_session_that_waits_for_it(plan):
    """An earlier session states a need on a later one, whose Prerequisite line cannot be read."""
    for tid in ("PNT-S01-02-01", "PNT-S01-02-02"):
        plan.depends(tid, "cross-sprint: PNT-S02-02-02")
    plan.depends("PNT-S02-02-02", "1; cross-session: PNT-S02-01-02")
    plan.prerequisite("PNT-S02-02", "PNT-S02-01 COMPLETE")
    plan.prerequisite("PNT-S02-01", UNREADABLE)
    plan.finish("PNT-S01-01")
    graph = plan.load()
    for tid in ("PNT-S02-01-01", "PNT-S02-01-02"):
        assert set(graph.nodes[tid].needs) == {"PNT-S01-01-END"}
    assert pd.runnable_tasks(graph, "PNT-S02-01", set()).runnable == ["PNT-S02-01-01", "PNT-S02-01-02"]
    assert pd.runnable_tasks(graph, "PNT-S01-02", set()).runnable == []
    assert len(graph.warnings) == 2, graph.warnings
    (left_out,) = [text for text in graph.warnings if "already waits" in text]
    for word in ("PNT-S02-01-01", "PNT-S02-01-02", "PNT-S01-02-END", "Prerequisite"):
        assert word in left_out


def test_unread_header_does_not_wait_for_a_task_that_waits_for_it(plan):
    plan.depends("PNT-S01-02-01", "cross-sprint: PNT-S02-01-01")
    plan.depends("PNT-S02-01-01", "the ledger audit")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == before("PNT-S02-01-01") - {"PNT-S01-02-01"}
    assert len(graph.warnings) == 2, graph.warnings
    (left_out,) = [text for text in graph.warnings if "already waits" in text]
    assert "PNT-S01-02-01" in left_out
    assert "PNT-S02-01-01" in left_out


def test_unread_register_row_does_not_close_a_circle(plan):
    """The register is read after every header and line, and its needs count too."""
    plan.key_rows(("PNT-S02-01-01", "PNT-S01-01-01"))
    plan.prerequisite("PNT-S02-01", "the audit")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == {"PNT-S01-02-END"}
    assert set(graph.nodes["PNT-S02-01-02"].needs) == ends_before("PNT-S02-01")


def test_unread_two_sessions_do_not_lock_each_other(plan):
    """Neither unreadable line closes a circle alone. The two of them would close one together."""
    plan.depends("PNT-S01-01-01", "cross-sprint: PNT-S03-01-01")
    plan.depends("PNT-S01-02-01", "cross-sprint: PNT-S02-02-01")
    plan.prerequisite("PNT-S02-02", "the audit")
    plan.prerequisite("PNT-S03-01", "the review")
    graph = plan.load()
    assert not [nid for nid in graph.nodes if nid in _reachable(graph, nid)]
    assert not [text for text in graph.warnings if "circle" in text]
    # The first line in plan order keeps its need, and the second one gives way.
    assert "PNT-S01-01-END" in graph.nodes["PNT-S02-02-01"].needs
    assert set(graph.nodes["PNT-S03-01-01"].needs) == {"PNT-S02-01-END"}
    assert pd.runnable_tasks(graph, "PNT-S02-01", set()).runnable == ["PNT-S02-01-01", "PNT-S02-01-02"]


@pytest.mark.parametrize("stated", [True, False])
def test_unread_session_with_no_folder_and_a_session_that_names_it(plan, stated):
    """A task header wins against the missing folder. A mention in prose does not."""
    folder = plan.orchestration("PNT-S02-01").parent
    for path in sorted(folder.rglob("*"), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()
    folder.rmdir()
    if stated:
        plan.depends("PNT-S01-02-01", "cross-sprint: PNT-S02-02-01")
        plan.prerequisite("PNT-S02-02", "PNT-S02-01 COMPLETE")
    else:
        plan.prerequisite("PNT-S01-02", "run it before PNT-S02-01")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-END"].needs) == (
        {"PNT-S01-01-END"} if stated else {"PNT-S01-01-END", "PNT-S01-02-END"})
    assert set(graph.nodes["PNT-S01-02-01"].needs) == (
        {"PNT-S02-02-01"} if stated else {"PNT-S01-01-END"})
    assert len([text for text in graph.warnings if "already waits" in text]) == 1


# --- the prerequisites ------------------------------------------------------


@pytest.mark.parametrize("value", ["none", "None", "None (first session of the plan)",
                                   "None — first session of the plan"])
def test_prerequisite_none(plan, value):
    plan.prerequisite("PNT-S02-02", value)
    graph = plan.load()
    assert graph.nodes["PNT-S02-02-01"].needs == {}
    assert graph.warnings == []


def test_prerequisite_session_of_the_own_sprint(plan):
    plan.prerequisite("PNT-S02-02", "Session-01 COMPLETE")
    graph = plan.load()
    for tid in ("PNT-S02-02-01", "PNT-S02-02-02"):
        assert set(graph.nodes[tid].needs) == {"PNT-S02-01-END"}
    assert graph.warnings == []


@pytest.mark.parametrize("value", [
    "None (after PNT-S01-01)", "none until S01-01 is merged", "None, Session-01 is optional", "None before Sprint-02",
    "None of the sessions before this one", "None (first session 02)",
])
def test_prerequisite_none_that_goes_on_to_name_a_session(plan, value):
    plan.prerequisite("PNT-S02-02", value)
    graph = plan.load()
    assert graph.nodes["PNT-S02-02-01"].needs == {}
    (warning,) = graph.warnings
    assert "starts with none" in warning
    assert value in warning


@pytest.mark.parametrize("value", ["PNT-S01-01 COMPLETE (the ledger exists)", "`PNT-S01-01` **COMPLETE**",
                                   "PNT-S01-01"])
def test_prerequisite_full_session_id(plan, value):
    plan.prerequisite("PNT-S02-02", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-02-01"].needs) == {"PNT-S01-01-END"}
    assert graph.warnings == []


def _more_sprints(tmp_path, count: int) -> Plan:
    spec = pantry_spec()
    for number in range(4, count + 1):
        sprint = copy.deepcopy(spec["sprints"][0])
        sprint.update(number=number, name=f"Shelf{'ABCDEFG'[number - 1]}")
        spec["sprints"].append(sprint)
    files, _rec = sp.render_all(spec, sp.DEFAULT_TEMPLATES)
    sp.write_tree(files, tmp_path / "Wide")
    return Plan(tmp_path / "Wide")


@pytest.mark.parametrize("value,sprints", [
    ("Sprints 02 and 03 COMPLETE", (2, 3)),
    ("Sprints 01-04 COMPLETE", (1, 2, 3, 4)),
    ("Sprints 01–06 ALL COMPLETE", (1, 2, 3, 4, 5, 6)),
    ("Sprints 01, 02, and 04 COMPLETE", (1, 2, 4)),
    ("Sprint-05 COMPLETE", (5,)),
])
def test_prerequisite_sprints(tmp_path, value, sprints):
    wide = _more_sprints(tmp_path, 7)
    wide.prerequisite("PNT-S07-01", value)
    graph = wide.load()
    expected = {f"PNT-S{a:02d}-{b:02d}-END" for a in sprints for b in (1, 2)}
    assert set(graph.nodes["PNT-S07-01-01"].needs) == expected
    assert graph.warnings == []


@pytest.mark.parametrize("value", [
    "Sprint-01, and 04 COMPLETE", "Sprint-01 to Sprint-03 COMPLETE", "Sprints 01/02 COMPLETE",
    "S01 through S03 COMPLETE", "PNT-S01-01 to PNT-S02-01 COMPLETE", "PNT-S01-01 and 02 COMPLETE",
    "PNT-S01-01 and S01-02 COMPLETE", "Sessions 01 and 02 COMPLETE",
])
def test_prerequisite_list_read_in_part_holds_everything(tmp_path, value):
    wide = _more_sprints(tmp_path, 7)
    wide.prerequisite("PNT-S07-01", value)
    graph = wide.load()
    assert set(graph.nodes["PNT-S07-01-01"].needs) == {
        f"PNT-S{a:02d}-{b:02d}-END" for a in range(1, 7) for b in (1, 2)}
    assert len(graph.warnings) == 1
    assert value in graph.warnings[0]


def test_prerequisite_sprint_and_session(plan):
    plan.prerequisite("PNT-S03-01", "Sprint-02 Session-01 COMPLETE")
    graph = plan.load()
    assert set(graph.nodes["PNT-S03-01-01"].needs) == {"PNT-S02-01-END", "PNT-S02-02-END"}
    (warning,) = graph.warnings
    besides = warning.split("other sessions of that sprint")[1]
    assert "PNT-S02-02" in besides
    assert "PNT-S02-01" not in besides
    assert "Sprint-02 Session-01 COMPLETE" in besides


def test_prerequisite_sprint_and_session_beside_a_session_that_waits_for_this_one(plan):
    """The named session is a stated need. The other session of its sprint is a fallback, so it gives way."""
    plan.prerequisite("PNT-S03-01", "Sprint-02 Session-01 COMPLETE")
    plan.depends("PNT-S02-02-01", "cross-sprint: PNT-S03-01-01")
    plan.finish("PNT-S02-01")
    graph = plan.load()
    assert set(graph.nodes["PNT-S03-01-01"].needs) == {"PNT-S02-01-END"}
    assert pd.runnable_tasks(graph, "PNT-S03-01", set()).runnable == ["PNT-S03-01-01"]
    assert not [text for text in graph.warnings if "circle" in text]
    assert len(_left_out(graph)) == 1


@pytest.mark.parametrize("value,needs,extra", [
    ("Sprint-02-ShelfB Session-01 COMPLETE", ["PNT-S02-01", "PNT-S02-02"], ["PNT-S02-02"]),
    ("Sprint-01 and Sprint-02 Session-01 COMPLETE",
     ["PNT-S01-01", "PNT-S01-02", "PNT-S02-01", "PNT-S02-02"], ["PNT-S02-02"]),
    ("Sprint-02 Session-01 and Sprint-02 Session-02 COMPLETE", ["PNT-S02-01", "PNT-S02-02"], []),
    ("Sprint-02 Session-01 and PNT-S02-02 COMPLETE", ["PNT-S02-01", "PNT-S02-02"], []),
    ("Sprint-02 Session-01 COMPLETE, Sprint-02 COMPLETE", ["PNT-S02-01", "PNT-S02-02"], []),
])
def test_prerequisite_session_held_besides_the_named_one(plan, value, needs, extra):
    plan.prerequisite("PNT-S03-01", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S03-01-01"].needs) == {f"{sid}-END" for sid in needs}
    assert len(graph.warnings) == bool(extra), graph.warnings
    if extra:
        besides = graph.warnings[0].split("other sessions of that sprint")[1]
        assert [sid for sid in needs if sid in besides] == extra


def test_prerequisite_session_held_besides_the_named_one_in_the_own_sprint(tmp_path):
    spec = pantry_spec()
    third = copy.deepcopy(spec["sprints"][1]["sessions"][1])
    third.update(number=3, name="Third")
    spec["sprints"][1]["sessions"].append(third)
    files, _rec = sp.render_all(spec, sp.DEFAULT_TEMPLATES)
    sp.write_tree(files, tmp_path / "Tall")
    tall = Plan(tmp_path / "Tall")
    tall.prerequisite("PNT-S02-03", "Sprint-02 Session-01 COMPLETE")
    graph = tall.load()
    assert set(graph.nodes["PNT-S02-03-01"].needs) == {"PNT-S02-01-END", "PNT-S02-02-END"}
    (warning,) = graph.warnings
    assert "PNT-S02-02" in warning.split("other sessions of that sprint")[1]


def test_prerequisite_sprint_and_a_session_it_does_not_have(plan):
    plan.prerequisite("PNT-S03-01", "Sprint-02 Session-09 COMPLETE")
    graph = plan.load()
    assert set(graph.nodes["PNT-S03-01-01"].needs) == ends_before("PNT-S03-01")
    (warning,) = graph.warnings
    assert "Sprint-02 Session-09" in warning


@pytest.mark.parametrize("value,needs", [
    ("Session-02 of Sprint-01 COMPLETE", ["PNT-S01-02"]),
    ("`Session-02` of **Sprint-01** COMPLETE", ["PNT-S01-02"]),
    ("Session-02-Beta of Sprint-01-ShelfA COMPLETE", ["PNT-S01-02"]),
    ("Session-01 of Sprint-02 COMPLETE", ["PNT-S02-01"]),
    ("Session-01 of Sprint-01 and Session-01 of Sprint-02 COMPLETE", ["PNT-S01-01", "PNT-S02-01"]),
    ("Session-01 of Sprint-02 and Sprint-01 COMPLETE", ["PNT-S01-01", "PNT-S01-02", "PNT-S02-01"]),
    ("PNT-S01-02 and Session-01 COMPLETE", ["PNT-S01-02", "PNT-S02-01"]),
])
def test_prerequisite_session_of_a_named_sprint(plan, value, needs):
    plan.prerequisite("PNT-S02-02", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-02-01"].needs) == {f"{sid}-END" for sid in needs}
    assert graph.warnings == []


@pytest.mark.parametrize("value", [
    "Sprint-01, Session-02 COMPLETE", "Sprint-01: Session-02 COMPLETE", "Sprint-01 (Session-02) COMPLETE",
    "Sprint-01's Session-02 COMPLETE", "Session-02 (Sprint-01) COMPLETE", "Session-02, Sprint-01 COMPLETE",
    "Session-01 and Session-02 of Sprint-01 COMPLETE", "Sprint-01 Session-01 and Session-02 COMPLETE",
    "Session-02 of Sprint-01 and 03 COMPLETE", "Session-02 of Sprint-01-03 COMPLETE",
    "Session-02 of Sprints 01 COMPLETE", "Session-02 of Sprint-09 COMPLETE", "Session-02 in Sprint-01 COMPLETE",
    "Sprint-01/Session-02 COMPLETE",
    "Sprint-01 to Session-02 of Sprint-01 COMPLETE", "Sessions 01 and 02 of Sprint-01 COMPLETE",
])
def test_prerequisite_session_whose_sprint_is_unclear(plan, value):
    """The own sprint has a Session-02 too. The line gives no need on it."""
    plan.prerequisite("PNT-S02-01", value)
    graph = plan.load()
    for tid in ("PNT-S02-01-01", "PNT-S02-01-02"):
        assert set(graph.nodes[tid].needs) == ends_before("PNT-S02-01")
    (warning,) = graph.warnings
    assert "cannot read" in warning
    assert value in warning


FOLDERS = ["Alpha", "Beta", "Gamma", "Delta"]
FOUR = [(sprint, number) for sprint in (1, 2, 3) for number in (1, 2, 3, 4)]


@pytest.fixture(scope="module")
def four(tmp_path_factory):
    """Three sprints of four sessions. Each case rewrites the line of PNT-S02-04 only."""
    spec = pantry_spec()
    for sprint in spec["sprints"]:
        sprint["sessions"] = [copy.deepcopy(sprint["sessions"][0]) for _ in FOLDERS]
        for number, session in enumerate(sprint["sessions"], 1):
            session.update(number=number, name=FOLDERS[number - 1])
    files, _rec = sp.render_all(spec, sp.DEFAULT_TEMPLATES)
    root = tmp_path_factory.mktemp("four") / "Four"
    sp.write_tree(files, root)
    return Plan(root)


@pytest.mark.parametrize("value", [
    "Session-02 (PNT-S1)", "Sprint_01 Session-02", "Sprint.01 Session-02", "Session-02 of Sprint_01",
    "Session-02 of Sprint #1", "Session-02 of SP01", "Session-02 of S01 COMPLETE", "PNT-S01: Session-02 COMPLETE",
    "Session-02 of the parser sprint COMPLETE", "Session-02 of the previous sprint COMPLETE",
    "the parser sprint's Session-02 COMPLETE", "Session-01 and every earlier session COMPLETE",
    "Session-01 COMPLETE (the sessions of the parser too)", "Session-01 and the second session COMPLETE",
    "Session-01 COMPLETE (Alpha), 02 COMPLETE (Beta)", "Session-01 COMPLETE (2030-01-15), 02 COMPLETE (2030-01-16)",
    "Session-01-Alpha, 02 and 03 COMPLETE", "Session-01-Alpha through 03 COMPLETE",
    "Session-01-Alpha to Session-03-Gamma COMPLETE", "Sprint-01-ShelfA through Sprint-03-X Session-01 COMPLETE",
    "Session-01 to PNT-S02-03 COMPLETE", "Sprint-01 to PNT-S03-01 COMPLETE",
    "Session-01-to-03 COMPLETE", "Session-01-and-earlier COMPLETE", "Session-01–03 COMPLETE",
    "Session-01 → Session-03", "PNT-S01-01 (Session-02) COMPLETE", "PNT-S01-01-02 COMPLETE",
    "Sprint-01-Session-02 COMPLETE", "Session-01 and `S01-02.md` COMPLETE", "Session-01 COMPLETE, 3 tasks",
    "Session-01 of this sprint COMPLETE", "Session-01 COMPLETE and committed", "Session-01 COMPLETE — the ledger exists",
    "Session-01 COMPLETE (decision D8)", "Session-01 COMPLETE with `shelf_2.py` on disk",
    # Lines that name more than their first name, in words, in short forms or by a sign.
    "Everything before Sprint-03 COMPLETE", "Session-03 and earlier COMPLETE", "Session-01 onward COMPLETE",
    "Session-03 and everything before it COMPLETE", "Session-01 and the rest COMPLETE",
    "Sprint-01 COMPLETE and the rest of this sprint COMPLETE",
    "Sprint-01 COMPLETE and the session before this one COMPLETE", "PNT-S00-01 and S00-02 COMPLETE",
    "Sprint-01, and 00 COMPLETE", "Session-01 merged, 02 merged",
    "Session-01 COMPLETE on 2030-01-15, 02 COMPLETE on 2030-01-16", "Session-01 done → Session-03 done",
    "Session-01 COMPLETE ⇒ Session-03 COMPLETE", "PNT-S02-01 COMPLETE (Alpha (parser)), 02 COMPLETE",
    "Session-02 (ShelfA sprint) COMPLETE", "Session-02 of ShelfA COMPLETE", "PNT-S01-01 and PNT-02-02 COMPLETE",
    "[PNT-S02-01](../Session-01-Alpha/PNT-S02-01-Orchestration.md) and 02 COMPLETE",
    # The singular word takes one number: `Sprint-01-02` often means session 2 of sprint 1.
    "Sprint-01-02 COMPLETE", "Sprint 01-02 COMPLETE", "Sprint-01–02", "Sprint 01 to 02 COMPLETE",
    "Sprint 01 and 02 COMPLETE", "Sprint-01, 02 COMPLETE", "Sprint-01 & 02 COMPLETE", "Sprint-01-02-ShelfB COMPLETE",
    "PNT-S01-01 and Sprint-01-02 COMPLETE",
])
def test_prerequisite_line_that_is_not_plain_waits(four, value):
    four.prerequisite("PNT-S02-04", value)
    graph = four.load()
    earlier = {f"PNT-S{a:02d}-{b:02d}-END" for a, b in FOUR if (a, b) < (2, 4)}
    for tid in ("PNT-S02-04-01", "PNT-S02-04-02"):
        assert set(graph.nodes[tid].needs) >= earlier
        assert "names it" not in " ".join(graph.nodes[tid].needs[end] for end in earlier)
    (warning,) = [text for text in graph.warnings if "cannot read" in text]
    assert value in warning
    assert "plain form" in warning


@pytest.mark.parametrize("rest", [
    "(2030-01-15)", "on 2030-01-15.", "(the jar is full)", "(Alpha) (its table exists).",
    "(the ledger exists)", "(the jar and its lid, with a label)", "(android build)", "(someone signed the anyway list)", "is COMPLETE", "both done",
])
def test_prerequisite_plain_rest(four, rest):
    four.prerequisite("PNT-S02-04", f"Session-01 COMPLETE {rest}")
    graph = four.load()
    assert set(graph.nodes["PNT-S02-04-01"].needs) == {"PNT-S02-01-END"}
    assert graph.warnings == []


def _sprint(number):
    """The sessions of a sprint that PNT-S02-04 can wait for."""
    return {place for place in FOUR if place[0] == number and place != (2, 4)}


# The parts of the plain form: a name, the sessions it states, and the ones that hold besides them.
NAMES = [
    ("PNT-S01-02", {(1, 2)}, set()), ("PNT-S02-02", {(2, 2)}, set()), ("PNT-S03-01", {(3, 1)}, set()),
    ("Session-01", {(2, 1)}, set()), ("Session-03-Gamma", {(2, 3)}, set()),
    ("Session-02 of Sprint-01", {(1, 2)}, set()), ("Session-04-Delta of Sprint-03-ShelfC", {(3, 4)}, set()),
    ("Sprint-01 Session-02", {(1, 2)}, _sprint(1)), ("Sprint-03-ShelfC Session-01-Alpha", {(3, 1)}, _sprint(3)),
    ("Sprint-01", _sprint(1), set()), ("Sprint-03-ShelfC", _sprint(3), set()),
    ("Sprints 01 and 03", _sprint(1) | _sprint(3), set()), ("Sprints 01-03", {*FOUR} - {(2, 4)}, set()),
    ("Sprints 01, 02, and 03", {*FOUR} - {(2, 4)}, set()),
]
LIST_SIGNS = [", ", " and ", " & ", " + ", "; ", ", and "]
AFTER = ["", " COMPLETE", " COMPLETED", " done", " closed", " committed", " all COMPLETE", " both done", " is COMPLETE",
         " are closed", " COMPLETE on 2030-01-15", " COMPLETE (2030-01-15)", " COMPLETE (the ledger exists)",
         " (Alpha) COMPLETE (its table, too)"]


def _read_line(loader, value):
    """What one line gives to PNT-S02-04: the stated needs, the fallbacks, the later needs and the warnings."""
    holder = loader.sessions[2, 4]
    node = loader.graph.nodes["PNT-S02-04-01"]
    node.needs = {}
    loader.fallbacks, loader.later, loader.graph.warnings = {}, {}, []
    loader.read_line(holder, value, "")

    def places(needs):
        return {(int(end[5:7]), int(end[8:10])) for end in needs}

    return (places(node.needs), places(loader.fallbacks.get(node.id, ())), places(loader.later.get(node.id, ())),
            loader.graph.warnings)


@pytest.fixture(scope="module")
def loader(four):
    found = pd._Loader(four.root, four.root)
    found.load()
    return found


def _names_beside(names):
    """Whether a bare `Session-NN` stands beside the name of another sprint."""
    bare = any(re.fullmatch(r"Session-\d+(-\w+)?", name) for name in names)
    return bare and any("Sprint" in name for name in names)


def test_prerequisite_plain_line_gives_exactly_its_names(loader):
    """The property: a line of the plain form gives the sessions that its names stand for, and no others."""
    after = itertools.cycle(AFTER)
    wrong, plain, unclear = [], 0, 0
    lists = [*itertools.product(NAMES, repeat=1), *itertools.product(NAMES, repeat=2), *itertools.product(NAMES[::3], repeat=3)]
    for parts, sign, stop in itertools.product(lists, LIST_SIGNS, ("", ".")):
        value = sign.join(name + next(after) for name, _states, _besides in parts) + stop
        needs, held, later, warnings = _read_line(loader, value)
        states = set().union(*(part[1] for part in parts))
        besides = set().union(*(part[2] for part in parts)) - states
        if _names_beside([name for name, _states, _besides in parts]):
            unclear += 1
            right = needs == set() and held == {place for place in FOUR if place < (2, 4)} and len(warnings) == 1
        else:
            plain += 1
            own = any("02" in re.findall(r"\d+", name) or "01-03" in name for name, *_ in parts if name.startswith("Sprints"))
            right = (needs, held, later) == (states, besides, set()) and len(warnings) == (
                own + any(place > (2, 4) for place in states) + bool(besides))
        if not right:
            wrong.append((value, needs, held, warnings))
    assert wrong == []
    assert plain > 1500
    assert unclear > 500


FOREIGN = [
    "02", "03", "2", "two", "second", "S01", "S02-03", "PNT-02-02", "Sprint_01", "SP01", "ShelfA", "Beta",
    "everything", "earlier", "before", "previous", "prior", "rest", "others", "onward", "through", "to", "until", "till",
    "between", "or", "then", "merged", "landed", "with", "in", "of", "this", "the", "not", "except", "session", "sessions",
    "sprint", "blocking", "→", "⇒", "->", "–", "—", "-", "..", "…", "/", ":", "#", "?", "(", ")", "[", "]", "(02)", "(S01)",
    "(the rest too)", "(ShelfA sprint)", "(Alpha (parser))", "(all of them)", "2030-01-15",
    "plus", "also", "including", "together", "remaining", "whole", "entire", "any", "predecessors", "above", "below",
    "following", "signoff", "ones", "twelve", "(and the remaining ones)", "(with its predecessors)",
    "(and the whole plan so far)", "(and the two above)", "(plus the signoff)", "(Plus the lid)",
]
PLAIN_LINES = [
    "PNT-S02-01 COMPLETE", "Session-01, Session-03 COMPLETE", "Sprint-01 COMPLETE and PNT-S02-02 COMPLETE.",
    "Session-02 of Sprint-01 done; PNT-S02-03 done", "Sprint-01 Session-02 & PNT-S02-01 are closed",
    "Sprints 01 and 03 all COMPLETE", "Sprints 01, 02, and 03 COMPLETE (the ledger exists)", "Sprints 01-03 COMPLETE",
    "Session-01-Alpha COMPLETE on 2030-01-15, and Session-02-Beta COMPLETE (2030-01-16)",
    "PNT-S01-01 (Alpha) COMPLETE + PNT-S01-02",
]


def test_prerequisite_one_foreign_part_makes_a_plain_line_wait(loader):
    """The property: one foreign word, number or sign, at any place outside a note, makes the line wait."""
    earlier = {place for place in FOUR if place < (2, 4)}
    wrong, count = [], 0
    for line in PLAIN_LINES:
        assert "cannot read" not in " ".join(_read_line(loader, line)[3]), line
        places = [0, *(m.start() for m in re.finditer(r" (?![^(]*\))", line)), len(line)]
        for place, foreign in itertools.product(places, FOREIGN):
            for around in ("{} {} {}", "{}{}{}"):
                value = around.format(line[:place], foreign, line[place:]).strip()
                if around == "{}{}{}" and re.search(r"\w", foreign):
                    continue  # a word that touches a word makes another word
                if foreign == "sprint" and re.match(r" \d", line[place:]):
                    continue  # `Sprints 01 and sprint 03` writes each name in full
                if foreign.isdigit() and re.search(r"Sprints [\d, ]+,\Z", line[:place]):
                    continue  # one more number of a sprint list is no foreign part
                needs, held, _later, warnings = _read_line(loader, value)
                count += 1
                if needs or held != earlier or len(warnings) != 1 or value not in warnings[0]:
                    wrong.append((value, needs, held, warnings))
    assert wrong == []
    assert len(set(FOREIGN)) >= 40
    assert count > 3000


@pytest.mark.parametrize("word", [
    "2", "S01", "PNT-S01-01", "session", "sprints", "before", "earlier", "previous", "prior", "preceding", "rest", "others",
    "other", "everything", "all", "each", "every", "except", "until", "after", "[", "{", "(so)",
    "remaining", "whole", "entire", "any", "both", "predecessor", "predecessors", "above", "below", "following",
    "signoff", "ones", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
])
def test_prerequisite_foreign_part_in_a_note_makes_the_line_wait(loader, word):
    for note in (f"({word} the ledger)", f"(the {word} ledger)", f"(the ledger {word})", f"({word.upper()})"):
        value = f"Session-01 COMPLETE {note}"
        needs, held, _later, warnings = _read_line(loader, value)
        assert (needs, len(held), len(warnings)) == (set(), 7, 1), value


@pytest.mark.parametrize("word", ["and", "plus", "with", "also", "including", "together", "as", "or", "but", "if",
                                  "unless", "when", "once"])
def test_prerequisite_note_that_starts_with_a_word_that_adds(loader, word):
    """The word adds at the start only. Inside a note it joins the words of the note."""
    for note in (f"({word} the ledger)", f"( {word.upper()} the ledger)", f"(, {word} the ledger)", f"({word})"):
        needs, held, _later, warnings = _read_line(loader, f"Session-01 COMPLETE {note}")
        assert (needs, len(held), len(warnings)) == (set(), 7, 1), note
    assert _read_line(loader, f"Session-01 COMPLETE (the ledger {word} a lid)") == ({(2, 1)}, set(), set(), [])


def test_prerequisite_sprint_lists_are_the_ones_the_sprint_reader_reads_whole():
    """The numbers of each list, with ranges filled, against the reader that every plan check uses."""
    parts = ["01", "03", "01-03", "02 to 05", "01–02"]
    for signs in itertools.product([", ", " and ", " & "], repeat=2):
        for numbers in itertools.product(parts, repeat=3):
            text = f"Sprints {numbers[0]}{signs[0]}{numbers[1]}{signs[1]}{numbers[2]}"
            match = pd._NAME_RE.fullmatch(text)
            assert match, text
            ends = [[int(number) for number in re.findall(r"\d+", part)] for part in numbers]
            assert pd.enumerated_sprints(match["sprints"]) == {n for part in ends for n in range(part[0], part[-1] + 1)}


@pytest.mark.parametrize("value", ["Session-02 of Sprints 01 and 03 COMPLETE", "Sprint-03: Session-02 COMPLETE"])
def test_prerequisite_unclear_session_beside_a_later_sprint(plan, value):
    """The later sprint keeps its need, and no need on the own sprint's Session-02 stands beside it."""
    plan.prerequisite("PNT-S02-01", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == ends_before("PNT-S02-01") | {"PNT-S03-01-END", "PNT-S03-02-END"}
    assert [("cannot read" in text, "later session" in text) for text in graph.warnings] == [(True, False), (False, True)]


@pytest.mark.parametrize("value", ["The read path session", "S01-01 COMPLETE", "", None, "01-01 COMPLETE,\nand more"])
def test_prerequisite_unreadable_text(plan, value):
    if value is None:
        plan.rewrite(plan.orchestration("PNT-S02-02"), r"\*\*Prerequisite:\*\*[^\n]*\n", "")
    else:
        plan.prerequisite("PNT-S02-02", value)
    graph = plan.load()
    for tid in ("PNT-S02-02-01", "PNT-S02-02-02"):
        assert set(graph.nodes[tid].needs) == ends_before("PNT-S02-02")
    assert len(graph.warnings) == 1
    assert "PNT-S02-02" in graph.warnings[0]


@pytest.mark.parametrize("value", ["PNT-S01-01 COMPLETE", "none"])
@pytest.mark.parametrize("added", [
    "\n**Prerequisite:** PNT-S02-02 COMPLETE", "\n\n**Prerequisite**: PNT-S02-02 COMPLETE",
    "\n**Status:** PENDING\n**Prerequisite:** PNT-S02-02 COMPLETE", " | **Prerequisite:** PNT-S02-02 COMPLETE",
    "\n\n> **Prerequisite:** PNT-S02-02 COMPLETE", "\n**and PNT-S02-02 COMPLETE**", "\n\n**and PNT-S02-02 COMPLETE**",
    "\n**PNT-S02-02** COMPLETE", "\n**Note: PNT-S02-02 too**",
])
def test_prerequisite_second_line_makes_the_line_wait(plan, value, added):
    """Each line can state a need, so the session waits for all earlier ones, and the warning quotes both."""
    plan.prerequisite("PNT-S03-01", value + added)
    graph = plan.load()
    for tid in ("PNT-S03-01-01", "PNT-S03-01-02"):
        assert set(graph.nodes[tid].needs) == ends_before("PNT-S03-01")
    (warning,) = graph.warnings
    assert "cannot read" in warning
    assert value in warning
    assert added.split("\n")[-1].strip(" |") in warning


def test_prerequisite_later_session_on_a_second_line_holds(plan):
    plan.prerequisite("PNT-S02-01", "PNT-S01-01 COMPLETE\n**Prerequisite:** PNT-S03-01 COMPLETE")
    assert plan.needs("PNT-S02-01-01") == ends_before("PNT-S02-01") | {"PNT-S03-01-END"}


@pytest.mark.parametrize("added", [
    "\n**Status:** PENDING", "\n\n**Estimated Tokens**: ~40K", "\n\n## Notes\n\n**Prerequisite:** PNT-S02-02 COMPLETE",
    "\n\n```\n**Prerequisite:** PNT-S02-02 COMPLETE\n```", " | **Status:** PENDING",
])
def test_prerequisite_other_header_beside_the_line_changes_nothing(plan, added):
    plan.prerequisite("PNT-S03-01", f"PNT-S01-01 COMPLETE{added}")
    graph = plan.load()
    assert set(graph.nodes["PNT-S03-01-01"].needs) == {"PNT-S01-01-END"}
    assert graph.warnings == []


@pytest.mark.parametrize("value", ["PNT-S02-01 COMPLETE", "Session-01 COMPLETE", "Sprint-02 COMPLETE",
                                   "Sprint-02 Session-01 COMPLETE"])
def test_prerequisite_own_session_gives_no_need(plan, value):
    plan.prerequisite("PNT-S02-01", value)
    graph = plan.load()
    assert graph.nodes["PNT-S02-01-01"].needs == {}
    assert len(graph.warnings) == 1
    assert value in graph.warnings[0]


@pytest.mark.parametrize("value,named", [
    ("PNT-S03-01 COMPLETE", ["PNT-S03-01-END"]),
    ("Session-02 COMPLETE", ["PNT-S02-02-END"]),
    ("Sprint-02 Session-02 COMPLETE", ["PNT-S02-02-END"]),
    ("Sprint-03 COMPLETE", ["PNT-S03-01-END", "PNT-S03-02-END"]),
    ("PNT-S01-01 and PNT-S03-02 COMPLETE", ["PNT-S01-01-END", "PNT-S03-02-END"]),
])
def test_prerequisite_later_session_holds(plan, value, named):
    plan.prerequisite("PNT-S02-01", value)
    graph = plan.load()
    for tid in ("PNT-S02-01-01", "PNT-S02-01-02"):
        assert set(graph.nodes[tid].needs) == set(named)
    assert len(graph.warnings) == 1, graph.warnings
    assert value in graph.warnings[0]
    assert "later" in graph.warnings[0]
    assert pd.runnable_tasks(graph, "PNT-S02-01", set()).waiting == ["PNT-S02-01-01", "PNT-S02-01-02"]
    # A hold on the later session reaches the earlier one, and the walk ends.
    held = pd.held_closure(graph, [f"{named[-1].removesuffix('END')}01"])
    assert {"PNT-S02-01-01", "PNT-S02-01-02", "PNT-S02-01-END"} <= held
    assert (2, 1) in pd.held_sessions(graph, held)
    for end in named:
        plan.finish(end.removesuffix("-END"))
    assert pd.runnable_tasks(plan.load(), "PNT-S02-01", set()).runnable == ["PNT-S02-01-01", "PNT-S02-01-02"]


def test_prerequisite_own_sprint_beside_a_named_session(plan):
    plan.prerequisite("PNT-S02-02", "Sprint-02 Session-01 COMPLETE")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-02-01"].needs) == {"PNT-S02-01-END"}
    assert graph.warnings == []


def _left_out(graph: pd.PlanGraph) -> list[str]:
    return [text for text in graph.warnings if "already waits" in text]


@pytest.mark.parametrize("value", ["Sprint-02 Session-01 COMPLETE. Blocking Sprint-03? no",
                                   'PNT-S02-01 COMPLETE — its "Blocking Sprint-03? no" answer',
                                   "PNT-S02-01 COMPLETE (run it before Sprint-03, which reads its table)"])
def test_prerequisite_mention_of_a_later_sprint_that_waits_for_this_one(plan, value):
    """The later sessions name this one themselves, so the plan order decides and the plan can run."""
    plan.prerequisite("PNT-S02-02", value)
    plan.prerequisite("PNT-S03-01", "Sprint-02 COMPLETE")
    plan.prerequisite("PNT-S03-02", "PNT-S03-01 COMPLETE")  # it waits for this one through the other
    for session in ("PNT-S01-01", "PNT-S01-02", "PNT-S02-01"):
        plan.finish(session)
    graph = plan.load()
    for tid in ("PNT-S02-02-01", "PNT-S02-02-02"):
        assert set(graph.nodes[tid].needs) == ends_before("PNT-S02-02")
    assert pd.runnable_tasks(graph, "PNT-S02-02", set()).runnable == ["PNT-S02-02-01", "PNT-S02-02-02"]
    assert pd.runnable_tasks(graph, "PNT-S03-01", set()).waiting == ["PNT-S03-01-01", "PNT-S03-01-02"]
    (warning,) = _left_out(graph)
    assert len(graph.warnings) == 2
    for word in ("PNT-S02-02", "PNT-S03-01", "PNT-S03-02", value):
        assert word in warning


def test_prerequisite_earlier_session_that_prose_names_and_that_waits_for_this_one(plan):
    """Prose gives no stated need, so the sentence about the other session closes no circle."""
    plan.prerequisite("PNT-S02-01", "PNT-S01-01 COMPLETE. PNT-S01-02 waits on this session.")
    for tid in ("PNT-S01-02-01", "PNT-S01-02-02"):
        plan.depends(tid, "cross-sprint: PNT-S02-01-02")
    plan.depends("PNT-S02-01-02", "01")
    plan.finish("PNT-S01-01")
    graph = plan.load()
    assert not [text for text in graph.warnings if "circle" in text]
    assert set(graph.nodes["PNT-S02-01-01"].needs) == {"PNT-S01-01-END"}
    assert pd.runnable_tasks(graph, "PNT-S02-01", set()).runnable == ["PNT-S02-01-01"]


def test_prerequisite_stated_later_session_wins_against_a_line_that_waits(plan):
    plan.prerequisite("PNT-S02-01", "Session-02 COMPLETE")
    plan.prerequisite("PNT-S02-02", "S01 COMPLETE")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == {"PNT-S02-02-END"}
    assert set(graph.nodes["PNT-S02-02-01"].needs) == ends_before("PNT-S02-01")
    assert not [text for text in graph.warnings if "circle" in text]


def test_prerequisite_later_session_that_does_not_wait_stays_beside_one_that_does(plan):
    plan.prerequisite("PNT-S02-02", "Blocking Sprint-03? no")
    plan.prerequisite("PNT-S03-01", "PNT-S02-02 COMPLETE")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-02-01"].needs) == ends_before("PNT-S02-02") | {"PNT-S03-02-END"}
    assert pd.runnable_tasks(graph, "PNT-S02-02", set()).runnable == []
    (left_out,) = _left_out(graph)
    assert "PNT-S03-01" in left_out
    assert "PNT-S03-02" not in left_out
    (kept,) = [text for text in graph.warnings if "later session" in text and text != left_out]
    assert "PNT-S03-02" in kept
    assert "PNT-S03-01" not in kept


MENTION = "run it before PNT-S02-02"


@pytest.mark.parametrize("source", ["header", "register", "signoff"])
def test_prerequisite_mention_gives_way_to_each_stated_need_of_the_later_session(plan, source):
    """These needs are read in different steps, and some after the line. The result is the same."""
    plan.prerequisite("PNT-S02-01", MENTION)
    if source == "header":
        plan.depends("PNT-S02-02-01", "cross-session: PNT-S02-01-02")
        plan.depends("PNT-S02-01-02", "01")
    elif source == "register":
        plan.key_rows(("PNT-S02-01-02", "PNT-S02-02-01"))
        plan.depends("PNT-S02-01-02", "01")
    else:
        plan.output("PNT-S02-02-02", "`Outputs/PNT-S02-Sprint-Signoff.md`")
    plan.finish("PNT-S01-01")
    plan.finish("PNT-S01-02")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == ends_before("PNT-S02-01")
    assert "PNT-S02-02-END" not in graph.nodes["PNT-S02-01-02"].needs
    assert pd.runnable_tasks(graph, "PNT-S02-01", set()).runnable[0] == "PNT-S02-01-01"
    assert len(_left_out(graph)) == 1
    assert len(graph.warnings) == 2


def test_prerequisite_stated_later_session_closes_a_circle_that_is_named(plan):
    plan.prerequisite("PNT-S02-01", "PNT-S02-02 COMPLETE")
    plan.depends("PNT-S02-02-01", "cross-session: PNT-S02-01-01")
    graph = plan.load()
    for tid in ("PNT-S02-01-01", "PNT-S02-01-02"):
        assert set(graph.nodes[tid].needs) == {"PNT-S02-02-END"}
    (circle,) = [text for text in graph.warnings if "circle" in text]
    assert "PNT-S02-01-01, PNT-S02-02-01, PNT-S02-02-END" in circle
    assert len(graph.warnings) == 2


def test_prerequisite_task_that_the_later_session_does_not_wait_for_keeps_the_need(plan):
    plan.prerequisite("PNT-S02-01", MENTION)
    plan.depends("PNT-S02-02-01", "cross-session: PNT-S02-01-01")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-01-01"].needs) == ends_before("PNT-S02-01")
    assert set(graph.nodes["PNT-S02-01-02"].needs) == ends_before("PNT-S02-01") | {"PNT-S02-02-END"}
    assert not [text for text in graph.warnings if "circle" in text]
    (left_out,) = _left_out(graph)
    assert "PNT-S02-01-01" in left_out
    assert "PNT-S02-01-02" not in left_out


def test_prerequisite_two_later_needs_that_close_a_circle_together(plan):
    """Each of the two mentions closes no circle alone. The first one in plan order keeps its need."""
    plan.prerequisite("PNT-S01-01", "see PNT-S02-01")
    plan.prerequisite("PNT-S02-01", "PNT-S01-02 COMPLETE")
    plan.prerequisite("PNT-S01-02", "see PNT-S02-02")
    plan.prerequisite("PNT-S02-02", "PNT-S01-01 COMPLETE")
    graph = plan.load()
    # The fallback of the second session on the first one stands before both mentions.
    assert set(graph.nodes["PNT-S01-02-01"].needs) == {"PNT-S01-01-END", "PNT-S02-02-END"}
    assert graph.nodes["PNT-S01-01-01"].needs == {}
    assert len(_left_out(graph)) == 1
    assert not [nid for nid in graph.nodes if nid in _reachable(graph, nid)]


@pytest.mark.parametrize("source", ["line", "header"])
def test_prerequisite_mention_gives_way_to_unreadable_text_of_the_later_session(plan, source):
    """Unreadable text holds the later session, so the mention adds no need and the plan order wins."""
    plan.finish("PNT-S01-01")
    value = "PNT-S01-01 COMPLETE (run it before PNT-S02-01)"
    plan.prerequisite("PNT-S01-02", value)
    if source == "line":
        plan.prerequisite("PNT-S02-01", "S01-02 COMPLETE")
    else:
        plan.depends("PNT-S02-01-01", "the audit")
    graph = plan.load()
    for tid in ("PNT-S01-02-01", "PNT-S01-02-02"):
        assert set(graph.nodes[tid].needs) == {"PNT-S01-01-END"}
    assert pd.runnable_tasks(graph, "PNT-S01-02", set()).runnable == ["PNT-S01-02-01", "PNT-S01-02-02"]
    assert "PNT-S02-01-01" in pd.runnable_tasks(graph, "PNT-S02-01", set()).waiting
    if source == "line":
        assert set(graph.nodes["PNT-S02-01-01"].needs) == ends_before("PNT-S02-01")
    else:
        assert set(graph.nodes["PNT-S02-01-01"].needs) == before("PNT-S02-01-01")
    (left_out,) = _left_out(graph)
    assert value in left_out
    assert len(graph.warnings) == 3


def test_prerequisite_circle_through_a_task_header_stays(plan):
    """No Prerequisite line names a later session here, so no need gives way."""
    plan.depends("PNT-S01-02-01", "cross-sprint: PNT-S02-01-02")
    plan.prerequisite("PNT-S02-01", "PNT-S01-02 COMPLETE")
    graph = plan.load()
    (circle,) = graph.warnings
    assert "circle" in circle
    assert "PNT-S01-02-01, PNT-S01-02-END, PNT-S02-01-02" in circle
    assert "PNT-S01-02-02" not in circle  # the end of its session needs it, and it needs nothing
    assert set(graph.nodes["PNT-S01-02-01"].needs) == {"PNT-S02-01-02"}
    assert set(graph.nodes["PNT-S02-01-02"].needs) == {"PNT-S01-02-END"}
    assert "PNT-S01-02-01" in pd.runnable_tasks(graph, "PNT-S01-02", set()).waiting
    assert pd.runnable_tasks(graph, "PNT-S02-01", set()).runnable == []


@pytest.mark.parametrize("value", ["JAR-S01-01 COMPLETE", "Sprint-09 COMPLETE", "Session-09 COMPLETE"])
def test_prerequisite_id_of_another_plan(plan, value):
    plan.prerequisite("PNT-S02-02", value)
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-02-01"].needs) == ends_before("PNT-S02-02")
    assert len(graph.warnings) == 1
    assert value in graph.warnings[0]


# --- the queries ------------------------------------------------------------


def test_query_direct_and_indirect_dependents(plan):
    plan.depends("PNT-S01-01-02", "01")
    plan.depends("PNT-S01-02-01", "cross-session: PNT-S01-01-02")
    assert pd.held_closure(plan.load(), ["PNT-S01-01-01"]) == {
        "PNT-S01-01-01", "PNT-S01-01-02", "PNT-S01-01-END", "PNT-S01-02-01", "PNT-S01-02-END"}


def test_query_a_held_path_holds_later_tasks_only(plan):
    plan.output("PNT-S01-02-01", "`src/pantry/shelf.py`")
    plan.reads("PNT-S01-01-01", "`src/pantry/shelf.py`")
    plan.reads("PNT-S02-01-01", "`src/pantry/shelf.py`")
    plan.output("PNT-S02-02-02", "`src/pantry/shelf.py`")
    held = pd.held_closure(plan.load(), ["PNT-S01-02-01"])
    assert held & set(TASKS) == {"PNT-S01-02-01", "PNT-S02-01-01", "PNT-S02-02-02"}


@pytest.mark.parametrize("cell", ["`src/pantry/made_111.py`", "`src/pantry/made_111.py` the shelf section",
                                  "`src/pantry/made_111.py the shelf section`", "src/pantry/made_111.py section 2",
                                  "`src/pantry/other.py` and `src/pantry/made_111.py`",
                                  "[the shelf](src/pantry/made_111.py)"])
def test_query_reader_of_a_file_that_does_not_exist_yet(plan, cell):
    plan.reads("PNT-S02-01-01", cell)
    graph = plan.load()
    assert "src/pantry/made_111.py" in graph.nodes["PNT-S02-01-01"].reads
    assert "PNT-S02-01-01" in pd.held_closure(graph, ["PNT-S01-01-01"])


def test_query_reader_of_a_file_that_exists(plan):
    made = plan.root / "src" / "pantry" / "made_111.py"
    made.parent.mkdir(parents=True)
    made.write_text("SHELF = 1\n", encoding="utf-8")
    plan.reads("PNT-S02-01-01", "`src/pantry/made_111.py` the shelf section")
    graph = plan.load()
    assert graph.nodes["PNT-S02-01-01"].reads == {"src/pantry/made_111.py"}
    assert "PNT-S02-01-01" in pd.held_closure(graph, ["PNT-S01-01-01"])


@pytest.mark.parametrize("written,read,meets", [
    ("Outputs/*.md", "Outputs/x.md", True),
    ("Outputs/x.md", "Outputs/*.md", True),
    ("src/pantry/*.py", "src/pantry/jar.py", True),
    ("src/pantry/*.py", "src/cellar/jar.py", False),
    ("src/pantry/*.py", "src/pantry/jar.md", False),
    ("src/pantry/**", "src/pantry/a/b.py", True),
    ("src/**/jar.py", "src/jar.py", True),
    ("src/pantry/jar-{Name}.md", "src/pantry/jar-Lid.md", True),
    ("src/pantry/jar-<run-id>.json", "src/pantry/jar-*.json", True),
    ("src/pantry/{lid,rim}.py", "src/pantry/rim.py", True),
    ("src/pantry/{lid,rim}.py", "src/pantry/jar.py", False),
    ("src/pantry/jar-*.py", "src/pantry/lid-*.py", False),
    ("src/pantry/jar-*.py", "pantry/*.py", True),
    ("src/pantry/jar.py", "{ROOT}/pantry/jar.py", True),
    ("src/pantry/", "src/pantry/*.py", True),
    ("src/pantry/jar.py", "src/pantry", True),
    ("../../Outputs/Jar.md", "plan/Outputs/Jar.md", True),
    ("../../Outputs/Jar.md", "../Outputs/Jar.md", True),
    ("src/pantry/jar.py", "src/pantry/jar.py:10-20", True),
    ("src/pantry/jar.md", "src/pantry/jar.md#the-lid", True),
    ("src/pantry/jar.py", "src/pantry/Jar.py", True),
    ("Outputs/", "Outputs/x.md", False),
])
def test_query_a_path_meets_each_spelling_of_itself(plan, written, read, meets):
    plan.output("PNT-S01-02-01", f"`{written}`")
    plan.output("PNT-S02-01-01", "`docs/shelf.txt`")
    plan.reads("PNT-S02-01-01", f"`{read}`")
    graph = plan.load()
    assert ("PNT-S02-01-01" in pd.held_closure(graph, ["PNT-S01-02-01"])) is meets
    if written != "Outputs/":
        held = pd.held_closure(graph, ["PNT-S01-02-END"], paths=[written])
        assert ("PNT-S02-01-01" in held) is meets


@pytest.mark.parametrize("cell", ["src/pantry/made_111.py `main`", "`src/pantry/lid.py src/pantry/made_111.py`",
                                  "src/pantry/lid.py, src/pantry/made_111.py", "see src/pantry/made_111.py"])
def test_query_reader_finds_each_path_of_a_cell(plan, cell):
    plan.reads("PNT-S02-01-01", cell)
    assert "PNT-S02-01-01" in pd.held_closure(plan.load(), ["PNT-S01-01-01"])


def test_query_a_held_session_with_no_task_file_holds_every_later_task(plan):
    folder = plan.orchestration("PNT-S02-01").parent
    for path in sorted(folder.rglob("*"), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()
    folder.rmdir()
    held = pd.held_closure(plan.load(), ["PNT-S02-01-END"])
    assert held & set(TASKS) == {tid for tid in TASKS if tid > "PNT-S02-02"}


@pytest.mark.parametrize("value", ["the shelf report", None])
def test_query_unknown_paths(plan, value):
    if value is None:
        plan.rewrite(plan.task("PNT-S01-02-01"), r"\*\*Output:\*\*[^\n]*\n", "")
    else:
        plan.output("PNT-S01-02-01", value)
    # The self row and the example table of the section stay in the file, and neither names a path.
    unknown = plan.task("PNT-S02-02-01")
    plan.rewrite(unknown, r"\| 1 \| `src/pantry/read_221\.py`[^\n]*\n", "")
    text = unknown.read_text(encoding="utf-8")
    assert f"`{unknown.name}`" in text
    assert "| Pattern | Acceptable? |" in text
    graph = plan.load()
    assert graph.nodes["PNT-S01-02-01"].writes is None
    assert graph.nodes["PNT-S02-02-01"].reads is None
    assert graph.warnings == []
    held = pd.held_closure(graph, ["PNT-S01-02-01"])
    assert held & set(TASKS) == set(TASKS) - before("PNT-S01-02-01")
    held = pd.held_closure(graph, ["PNT-S02-01-01"])
    assert held & set(TASKS) == {"PNT-S02-01-01", "PNT-S02-02-01"}


def test_query_a_declared_empty_output_holds_nothing(plan):
    plan.output("PNT-S01-02-01", "none (read-only gates)")
    graph = plan.load()
    assert graph.nodes["PNT-S01-02-01"].writes == set()
    assert pd.held_closure(graph, ["PNT-S01-02-01"]) == {"PNT-S01-02-01", "PNT-S01-02-END"}


def _chain(plan: Plan) -> pd.PlanGraph:
    """01 -> 02 -> the first task of the next session, with 02 complete."""
    plan.depends("PNT-S01-01-02", "01")
    plan.depends("PNT-S01-02-01", "cross-session: PNT-S01-01-02")
    plan.status("PNT-S01-01-02", "✅ COMPLETE")
    return plan.load()


def test_query_a_complete_task_stops_the_hold(plan):
    graph = _chain(plan)
    assert pd.held_closure(graph, ["PNT-S01-01-01"]) == {"PNT-S01-01-01", "PNT-S01-01-END"}
    assert pd.held_closure(graph, ["PNT-S01-01-02"]) == set()


def test_query_through_complete(plan):
    held = pd.held_closure(_chain(plan), ["PNT-S01-01-01"], through_complete=True)
    assert held == {"PNT-S01-01-01", "PNT-S01-01-02", "PNT-S01-01-END", "PNT-S01-02-01", "PNT-S01-02-END"}


def test_query_held_paths_of_a_session_end_gate(plan):
    plan.reads("PNT-S02-02-01", "`src/pantry/made_121.py`")
    plan.reads("PNT-S01-02-02", "`src/pantry/made_121.py`")
    graph = plan.load()
    held = pd.held_closure(graph, ["PNT-S01-02-END"], paths=["src/pantry/made_121.py"])
    assert held == {"PNT-S01-02-END", "PNT-S02-02-01", "PNT-S02-02-END"}
    assert pd.held_closure(graph, ["PNT-S01-02-END"]) == {"PNT-S01-02-END"}


def test_query_runnable_lists_hold_each_task_once(plan):
    plan.output("PNT-S01-01-01", "`src/pantry/shelf.py`")
    plan.reads("PNT-S01-01-02", "`src/pantry/shelf.py`")
    graph = plan.load()
    assert pd.runnable_tasks(graph, "PNT-S01-01", set()) == (["PNT-S01-01-01", "PNT-S01-01-02"], [], [], [])
    plan.depends("PNT-S01-01-02", "01")
    graph = plan.load()
    assert pd.runnable_tasks(graph, "PNT-S01-01", set()) == (["PNT-S01-01-01"], ["PNT-S01-01-02"], [], [])
    assert pd.runnable_tasks(graph, "PNT-S01-01", {"PNT-S01-01-02"}) == (
        ["PNT-S01-01-01"], [], ["PNT-S01-01-02"], [])
    plan.status("PNT-S01-01-01", "COMPLETE")
    assert pd.runnable_tasks(plan.load(), "PNT-S01-01", set()) == (["PNT-S01-01-02"], [], [], ["PNT-S01-01-01"])


@pytest.mark.parametrize("status", ["PARTIAL", "BLOCKED", "⏭ SKIPPED", "IN_PROGRESS", "NOT COMPLETE"])
def test_query_a_worked_task_does_not_satisfy_a_need(plan, status):
    plan.depends("PNT-S01-01-02", "01")
    plan.status("PNT-S01-01-01", status)
    graph = plan.load()
    assert graph.nodes["PNT-S01-01-01"].status == status
    assert pd.runnable_tasks(graph, "PNT-S01-01", set()).waiting == ["PNT-S01-01-02"]


def test_query_a_signoff_waits_for_its_sprint(plan):
    plan.output("PNT-S02-02-02", "`Outputs/PNT-S02-Sprint-Signoff.md`")
    graph = plan.load()
    assert set(graph.nodes["PNT-S02-02-02"].needs) == {"PNT-S02-01-END"}
    assert pd.runnable_tasks(graph, "PNT-S02-02", set()).waiting == ["PNT-S02-02-02"]
    plan.finish("PNT-S02-01")
    assert pd.runnable_tasks(plan.load(), "PNT-S02-02", set()).runnable == ["PNT-S02-02-01", "PNT-S02-02-02"]


def test_query_held_sessions(plan):
    plan.finish("PNT-S01-01")
    graph = plan.load()
    tasks = {"PNT-S01-02-01", "PNT-S01-02-02"}
    assert pd.held_sessions(graph, tasks) == []
    assert pd.held_sessions(graph, tasks | {"PNT-S01-02-END"}) == [(1, 2)]
    assert (1, 1) not in pd.held_sessions(graph, set(graph.nodes))
    assert len(pd.held_sessions(graph, set(graph.nodes))) == 5


def test_query_two_tasks_that_need_each_other(plan):
    plan.depends("PNT-S01-01-01", "02")
    plan.depends("PNT-S01-01-02", "01")
    graph = plan.load()
    assert pd.held_closure(graph, ["PNT-S01-01-01"]) == {"PNT-S01-01-01", "PNT-S01-01-02", "PNT-S01-01-END"}
    assert pd.runnable_tasks(graph, "PNT-S01-01", set()).waiting == ["PNT-S01-01-01", "PNT-S01-01-02"]
    (warning,) = graph.warnings
    assert "circle" in warning
    assert "PNT-S01-01-01, PNT-S01-01-02" in warning
    assert "PNT-S01-01-END" not in warning  # it stands behind the circle, not in it


def test_query_each_circle_has_one_warning(plan):
    plan.depends("PNT-S01-01-01", "01")
    plan.depends("PNT-S02-01-01", "02")
    plan.depends("PNT-S02-01-02", "01")
    warnings = plan.load().warnings
    assert len(warnings) == 2
    assert all("circle" in text for text in warnings)
    assert "PNT-S01-01-01" in warnings[0]
    assert "PNT-S02-01-01, PNT-S02-01-02" in warnings[1]


def test_query_an_unknown_id_raises(plan):
    graph = plan.load()
    with pytest.raises(KeyError, match="PNT-S09-01"):
        pd.held_closure(graph, ["PNT-S09-01-01"])
    with pytest.raises(KeyError, match="PNT-S09-01"):
        pd.runnable_tasks(graph, "PNT-S09-01", set())


@pytest.mark.parametrize("entry, path", [
    ("docs/a.md", "docs/a.md"),
    ("docs/a", "docs/a/b.md"), ("docs/a/", "docs/a/b.md"), ("docs/a", "docs/a"), ("docs/a/", "docs/a"),
    ("docs/v1.2", "docs/v1.2/b.md"), (".", "docs/a.md"), ("./docs/a.md", "docs/a.md"),
    ("src/*.py", "src/a.py"), ("src/**", "src/x/a.py"), ("src/**/a.py", "src/a.py"), ("src/*/", "src/x/a.py"),
    ("docs/{a,b}.md", "docs/b.md"), ("docs/{a,b}", "docs/b/c.md"), ("docs/<name>.md", "docs/a.md"),
    ("Docs/A.md", "docs/a.MD"), ("Outputs/", "outputs/a.md"), ("docs/a.md:12", "docs/a.md"),
    ("docs/{a,b}.md", "docs/{a,b}.md"), ("docs/a[1].md", "docs/a[1].md"),
    ("../shared", "../shared/a.md"), ("..", "docs/a.md"),
])
def test_covers_the_path_and_what_lies_below_it(entry, path):
    assert pd.covers(entry, path)


@pytest.mark.parametrize("entry, path", [
    ("src/*.py", "src/x/a.py"), ("src/*", "src/x/a.py"), ("docs/a", "docs/ab.md"), ("docs/a.md", "other/docs/a.md"),
    ("docs/a/b.md", "docs/a"), ("docs/a.md", "docs/axmd"), ("*.md", "docs/a.md"), ("", "docs/a.md"),
    ("../docs/a.md", "docs/a.md"), ("docs/a.md", "../docs/a.md"), (".", "../a.md"), ("~/docs/a.md", "docs/a.md"),
])
def test_covers_no_path_outside_the_entry(entry, path):
    assert not pd.covers(entry, path)


@pytest.mark.parametrize("entry, folder", [
    ("docs/a.md", "docs/a.md"), ("docs/", "docs/"), ("*.md", "."), ("docs/a*/b.md", "docs"), ("docs/**/b.md", "docs"),
    ("src/{a,b}.py", "src"), ("../docs/x*", "../docs"),
])
def test_fixed_folder_ends_before_the_first_wildcard(entry, folder):
    assert pd.fixed_folder(entry) == folder


PATTERNS = ("*.md", "*", "*/", "a/*.md", "a/*/c.md", "*/b/*.md", "**/c.md", "a/**", "a/**/c.md", "{a,x}/b/c.md",
            "a/{b/c,d}.md", "<any>/c.md", "A/B*/c.md", "a?/b/c.md", "a*/b", "[a]/b/c.md", "a/b/c*", "*/Outputs/",
            "a/outputs/", "a/b/c.md", "A/B", "a/b/", ".", "..", "../a/*.md", "../a/b/", "a/v1.2")
FILES = ("c.md", "a/c.md", "a/b/c.md", "ab/b/c.md", "x/b/c.md", "a/b/d/c.md", "A/B/C.MD", "a/d.md", "x/y/z/c.md",
         "a/Outputs/x/c.md", "../a/c.md", "../a/b/c.md", "a/v1.2/x/c.md")


@pytest.mark.parametrize("pattern", PATTERNS)
def test_reaches_each_folder_above_a_covered_file(pattern):
    covered = [path for path in FILES if pd.covers(pattern, path)]
    assert covered, "the pattern covers no file of the list, so the test proves nothing"
    for path in covered:
        for end in (i for i, sign in enumerate(path) if sign == "/"):
            assert pd.reaches(pattern, path[:end]), path[:end]
        assert pd.reaches(pattern, ".." if path.startswith("../") else ".")


@pytest.mark.parametrize("pattern, folder", [
    ("*.md", "a"), ("*", "a"), ("a/*.md", "a/b"), ("a/*/c.md", "b"), ("a/*/c.md", "a/b/c"), ("a/**/c.md", "b/a"),
    ("{a,x}/b/c.md", "y"), ("a*/b/*.md", "ab/c"), ("notes.md", "a"), ("a/b.md", "b"), ("a/", "../a"), ("../a/", "a"),
    ("../a/b.md", "."), ("", "a"),
])
def test_reaches_no_folder_that_holds_nothing_for_the_pattern(pattern, folder):
    assert not pd.reaches(pattern, folder)
