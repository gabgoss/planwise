"""Pin the Design Document Step of the plan handler and the build guard it depends on.

`handlers/plan.md` holds one `#### Design Document Step`. The Standard path
(`plan-Part-2-GatherAndGenerate.md`) and the Discovery path (`plan-discovery.md`)
call it and cite the copy it writes. The two timing sentences rest on
`plan_build.guard_refusal` and `plan_build.changed_files`, so the guard tests
below call the real functions on temporary folders.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
HANDLERS = PLUGIN / "handlers"
sys.path.insert(0, str(PLUGIN / "scripts"))

import plan_build as pb
from test_plan_build import (
    META,
    Build,
    add_keys,
    bodies_set,
    index_of,
    make_spec,
    meta_build,
    under,
)

HEADING = "#### Design Document Step"
FIND_RULE = "never take the newest file under `~/.claude/plans/`"
NO_PATH_RULE = "When no path names a plan-mode file, skip this step: write no copy and no reference."
PROVENANCE = "> Source: {source path}, copied {date}"
COPY_PATH = "{plans_dir}/{PlanName}/{Abbrev}-Design-Document.md"
META_TIMING = "A Meta plan writes the copy before its first `build`"
STANDARD_TIMING = "A Standard plan writes the copy after the first `build` that writes `{Abbrev}-build-manifest.json`"
CHAIN_TIMING = "In a plan chain, `plan_build.py register` writes the copy in the design turn, before any `build`"
CALL = "[Design Document Step](plan.md#design-document-step)"
MASTER_CITATION = "- [Design Document]({Abbrev}-Design-Document.md) - the approved design"
SOURCE_ROW_LOCATION = "`../{Abbrev}-Design-Document.md`"


def _read(name: str) -> str:
    return (HANDLERS / name).read_text(encoding="utf-8")


def _between(text: str, start: str, end: str) -> str:
    """Return the text from the first `start` to the first `end` after it."""
    i = text.index(start)
    return text[i : text.index(end, i)]


def _step_body() -> str:
    plan = _read("plan.md")
    return _between(plan, HEADING, "\n#### Discovery Mode")


class TestStepInPlanHandler(unittest.TestCase):
    def test_one_heading(self) -> None:
        self.assertEqual(_read("plan.md").count(f"\n{HEADING}\n"), 1)

    def test_step_follows_the_plan_mode_pass(self) -> None:
        text = _read("plan.md")
        self.assertLess(text.index("#### Plan-Mode Design Pass"), text.index(HEADING))
        self.assertLess(text.index(HEADING), text.index("#### Discovery Mode"))

    def test_literals(self) -> None:
        body = _step_body()
        for literal in (FIND_RULE, NO_PATH_RULE, PROVENANCE, COPY_PATH, META_TIMING, STANDARD_TIMING):
            with self.subTest(literal=literal):
                self.assertIn(literal, body)

    def test_each_timing_sentence_names_its_guard_reason(self) -> None:
        body = _step_body()
        meta_line = next(line for line in body.splitlines() if META_TIMING in line)
        standard_line = next(line for line in body.splitlines() if STANDARD_TIMING in line)
        self.assertIn("`Meta-{Abbrev}/`", meta_line)
        self.assertIn("refuses a folder that holds files and no manifest", standard_line)

    def test_chain_timing_sentence(self) -> None:
        body = _step_body()
        chain_line = next(line for line in body.splitlines() if CHAIN_TIMING in line)
        self.assertIn("so this step writes no copy", chain_line)

    def test_turn_two_adopts_the_plan_file_through_the_step(self) -> None:
        turn_two = next(line for line in _read("plan.md").splitlines() if line.startswith("2. **Turn 2.**"))
        self.assertIn("(#design-document-step)", turn_two)
        self.assertIn("adopts the plan file as the approved approach", turn_two)


class TestCallSitesAndCitations(unittest.TestCase):
    def test_standard_path_calls_the_step_at_the_end_of_step_2(self) -> None:
        part2 = _read("plan-Part-2-GatherAndGenerate.md")
        step2 = _between(part2, "### Step 2: Validate", "### Step 3: Create Folder Structure")
        self.assertIn(CALL, step2)

    def test_discovery_path_calls_the_step_in_discovery_step_2(self) -> None:
        discovery = _read("plan-discovery.md")
        step2 = _between(discovery, "## Discovery Step 2: Validate and Design", "## Discovery Step 3")
        self.assertIn(CALL, step2)

    def test_build_sentence_precedes_item_1_of_the_default_path(self) -> None:
        part2 = _read("plan-Part-2-GatherAndGenerate.md")
        sentence = (
            "The build steps below start after the Design Document Step; "
            "the preflight card's do-not lines cover these steps only."
        )
        self.assertEqual(part2.count(sentence), 1)
        self.assertLess(part2.index(sentence), part2.index("1. Run Step 8's lessons search first"))

    def test_item_5_writes_the_copy_after_the_first_build(self) -> None:
        part2 = _read("plan-Part-2-GatherAndGenerate.md")
        item5 = _between(part2, "5. Run `python -B", "6. Act on the report")
        self.assertIn("After the first build that writes the manifest, write the design copy", item5)

    def test_master_plan_cites_the_copy(self) -> None:
        self.assertEqual(_read("plan-Part-2-GatherAndGenerate.md").count(MASTER_CITATION), 1)

    def test_meta_plan_lists_the_copy_as_row_1_of_source_material(self) -> None:
        discovery = _read("plan-discovery.md")
        self.assertEqual(discovery.count(SOURCE_ROW_LOCATION), 1)
        line = next(line for line in discovery.splitlines() if SOURCE_ROW_LOCATION in line)
        self.assertIn("row 1 of `Source Material`", line)

    def test_only_the_four_handlers_name_the_step(self) -> None:
        named = sorted(p.name for p in HANDLERS.glob("*.md") if "Design Document Step" in p.read_text(encoding="utf-8"))
        self.assertEqual(
            named, ["plan-Part-2-GatherAndGenerate.md", "plan-chaining.md", "plan-discovery.md", "plan.md"]
        )


class TestBuildGuardMatchesTheTimingSentences(unittest.TestCase):
    """The two timing sentences hold only while `build` guards its folder as they say."""

    BUILT = "A-Master-Plan.md"
    COPY = "A-Design-Document.md"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bodies = self.root / "bodies"
        self.bodies.mkdir()
        self.manifest = self.bodies / "A-build-manifest.json"

    def _built_plan(self, out: Path) -> None:
        out.mkdir(parents=True)
        (out / self.BUILT).write_text("master plan\n", encoding="utf-8")
        pb.store_manifest(self.manifest, {self.BUILT: pb.file_hash(out / self.BUILT)}, {})

    def test_standard_copy_before_the_first_build_is_refused(self) -> None:
        out = self.root / "plan"
        out.mkdir()
        (out / self.COPY).write_text("> Source: x, copied d\n", encoding="utf-8")
        lines = pb.guard_refusal(out, self.manifest, [self.BUILT])
        self.assertEqual(len(lines), 1)
        self.assertIn("holds files and", lines[0])

    def test_standard_copy_beside_a_manifest_changes_no_path(self) -> None:
        out = self.root / "plan"
        self._built_plan(out)
        (out / self.COPY).write_text("> Source: x, copied d\n", encoding="utf-8")
        self.assertEqual(pb.changed_files(out, pb.read_manifest(self.manifest), [self.BUILT]), [])
        self.assertEqual(pb.guard_refusal(out, self.manifest, [self.BUILT]), [])

    def test_the_guard_can_see_the_copy_when_the_build_would_write_it(self) -> None:
        out = self.root / "plan"
        self._built_plan(out)
        (out / self.COPY).write_text("> Source: x, copied d\n", encoding="utf-8")
        changed = pb.changed_files(out, pb.read_manifest(self.manifest), [self.BUILT, self.COPY])
        self.assertEqual(changed, [self.COPY])

    def test_a_hand_edit_of_a_built_file_is_still_found(self) -> None:
        out = self.root / "plan"
        self._built_plan(out)
        (out / self.BUILT).write_text("edited\n", encoding="utf-8")
        self.assertEqual(pb.changed_files(out, pb.read_manifest(self.manifest), [self.BUILT]), [self.BUILT])

COPY_TEXT = "> Source: ~/.claude/plans/design.md, copied 2030-01-15\n\nThe approved design.\n"
STANDARD_COPY = "QZX-Design-Document.md"
META_COPY = f"{META}-Design-Document.md"


def _standard_bodies(tmp_path):
    """Real bodies for the sample plan, with the Master Plan References section holding the citation."""
    idx = index_of(tmp_path, make_spec())
    bodies = bodies_set(idx, skip=under(idx, "MASTER", "## References"))
    return add_keys(bodies, "MASTER", f"<!-- section: ## References -->\n{MASTER_CITATION.replace('{Abbrev}', 'QZX')}")


def test_standard_build_cites_the_copy_and_a_rebuild_accepts_the_copy(tmp_path, capsys):
    build = Build(tmp_path, capsys, _standard_bodies(tmp_path))
    code, out = build.run()
    assert code == 0, out
    master = next(build.out.rglob("QZX-Master-Plan.md")).read_text(encoding="utf-8")
    assert "- [Design Document](QZX-Design-Document.md) - the approved design" in master
    assert "{Reference document}" not in master
    (next(build.out.rglob("QZX-Master-Plan.md")).parent / STANDARD_COPY).write_text(COPY_TEXT, encoding="utf-8")
    code, out = build.run()
    assert code == 0, out
    assert "REFUSED" not in out
    assert "CHANGED" not in out


def test_standard_build_refuses_a_copy_written_before_the_first_build(tmp_path, capsys):
    build = Build(tmp_path, capsys, _standard_bodies(tmp_path))
    build.out.mkdir()
    (build.out / STANDARD_COPY).write_text(COPY_TEXT, encoding="utf-8")
    code, out = build.run()
    assert code == 2
    assert "REFUSED" in out


def test_meta_build_accepts_a_copy_written_in_the_parent_before_the_first_build(tmp_path, capsys):
    build = meta_build(tmp_path, capsys)
    build.out.mkdir(parents=True)
    (build.out / META_COPY).write_text(COPY_TEXT, encoding="utf-8")
    code, out = build.run()
    assert code == 0, out
    assert "REFUSED" not in out
    assert (build.out / f"Meta-{META}" / f"{META}-META-Master-Plan.md").is_file()
    assert (build.out / META_COPY).read_text(encoding="utf-8") == COPY_TEXT


def test_meta_build_refuses_a_copy_written_inside_the_meta_folder(tmp_path, capsys):
    build = meta_build(tmp_path, capsys)
    meta_folder = build.out / f"Meta-{META}"
    meta_folder.mkdir(parents=True)
    (meta_folder / META_COPY).write_text(COPY_TEXT, encoding="utf-8")
    code, out = build.run()
    assert code == 2
    assert "REFUSED" in out


if __name__ == "__main__":
    unittest.main()
