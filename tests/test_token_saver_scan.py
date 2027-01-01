#!/usr/bin/env python3
"""Unit tests for the Step 8c Token Saver large-file scan (token_saver_scan.py).

The scan walks a plan's task files, resolves each Required Context row to a
real path, classifies it against the task's assigned model via
`read_limits.classify_file`, and exits non-zero when any file lands Warn or
Critical without a handled row. These tests pin the behaviours that were silently absent before the
driver existed — a hand-written `PAGED` annotation and a computed one used to
be indistinguishable — plus the parsing hazards a naive walker gets wrong.

Run with:  python -m pytest tests/test_token_saver_scan.py
"""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

# Allow imports whether pytest is launched from the repo root or from inside
# tests/ — mirrors the sibling test modules' self-locating sys.path line.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import token_saver
import token_saver_scan as tss
import token_saver_writeback as tsw
from simulated_error import simulated_errors

# The current template's column set and the one earlier plans emit. A parser
# that reads by POSITION passes on one and silently reads the wrong cell on the
# other, so both appear in the tests.
TEMPLATE_COLUMNS = "| Priority | File | KiB | ~Tokens | Purpose |"
LEGACY_COLUMNS = "| Priority | File | Est. Lines | Est. Tokens | Purpose |"


def _task(columns: str, rows: str, agent: str = "Sonnet") -> str:
    return (
        f"# Task: {agent}-Probe\n\n"
        f"**Task ID:** XX-S01-01-01\n"
        f"**Agent:** {agent}\n"
        f"**Estimated Tokens:** ~10K\n\n"
        "---\n\n"
        "## Required Context <!-- REQUIRED -->\n\n"
        f"{columns}\n"
        "|----------|------|----:|--------:|---------|\n"
        f"{rows}\n\n"
        "---\n\n"
        "## Execution Steps\n\n1. Do the thing.\n"
    )


class TestParsing(unittest.TestCase):
    """Header/table parsing, including the two live column layouts."""

    def test_parse_agent(self):
        self.assertEqual(tss.parse_agent("**Agent:** Sonnet\n"), "sonnet")
        self.assertEqual(tss.parse_agent("**Agent:** Opus\n"), "opus")
        # A qualifier after the model name must not leak into the key.
        self.assertEqual(tss.parse_agent("**Agent:** Opus (1M)\n"), "opus")
        self.assertIsNone(tss.parse_agent("no agent field here\n"))

    def test_parse_required_context_both_column_layouts(self):
        rows = "| 1 | `a/b.md` | 10 | ~4K | why it is needed |"
        for columns in (TEMPLATE_COLUMNS, LEGACY_COLUMNS):
            parsed = tss.parse_required_context(_task(columns, rows))
            self.assertEqual(len(parsed), 1, columns)
            # The File cell, not the KiB / Est. Lines cell that sits beside it.
            self.assertEqual(parsed[0]["file_cell"], "`a/b.md`", columns)
            self.assertEqual(parsed[0]["purpose"], "why it is needed", columns)

    def test_parse_required_context_stops_at_next_section(self):
        text = _task(TEMPLATE_COLUMNS, "| 1 | `a/b.md` | 10 | ~4K | why |")
        text += "\n## Another Table\n\n| Priority | File |\n|---|---|\n| 1 | `z.md` |\n"
        parsed = tss.parse_required_context(text)
        self.assertEqual([r["file_cell"] for r in parsed], ["`a/b.md`"])

    def test_clean_file_cell_strips_decoration_and_span(self):
        self.assertEqual(tss._clean_file_cell("`a/b.md`"), "a/b.md")
        self.assertEqual(tss._clean_file_cell("**`a/b.md`**"), "a/b.md")
        # A span row cites `path §X–§Y (...)`; the path ends at the section mark.
        self.assertEqual(
            tss._clean_file_cell("`a/b.md` §3–§7 (§7 runs to EOF)"), "a/b.md"
        )

    def test_clean_file_cell_strips_dash_before_section_mark(self):
        # A dash before a section mark ends the path too; the section split
        # alone used to leave the dash on it, so the file scanned as missing.
        for cell in (
            "`some/path.md` — §19.1 (slice)",
            "`some/path.md` -- §19.1",
            "`some/path.md` §19.1",
            "`some/path.md` — note",
        ):
            with self.subTest(cell=cell):
                self.assertEqual(tss._clean_file_cell(cell), "some/path.md")

    def test_clean_file_cell_closes_the_brackets_that_a_mark_cuts(self):
        # The text behind the mark goes, and the group stays closed, so that a reader can drop it.
        for text, kept in (
            ("(edit)", " (edit)"),
            ("(edit, section: A — b)", " (edit, section: A)"),
            ("(edit, section: A -- b §4, lines 3-9)", " (edit, section: A)"),
            ("(edit §4)", " (edit)"),
            ("(edit, lines 3-9)", " (edit,)"),
            ("(edit, section: f(x) — y) — note", " (edit, section: f(x))"),
            ("(edit, section: f(x — y) z)", " (edit, section: f(x))"),
            ("(rules) (edit — b):12", " (rules) (edit)"),
            ("(rules) — note (edit)", " (rules)"),
            ("(edit — b) (rules) — note", " (edit)"),
            ("(tests etc. — all)", " (tests etc)"),
            ("(v1 — draft).md", " (v1"),
            ("(v1 — draft) final.md", " (v1"),
            ("(v1 — draft)/a.md", " (v1"),
            ("§4–§6 (rules)", ""),
            ("lines 4-23 (rules)", ""),
            ("(edit — open", " (edit"),
        ):
            with self.subTest(text=text):
                self.assertEqual(tss._clean_file_cell(f"`docs/a.md` {text}"), f"docs/a.md{kept}")

    def test_purpose_cell_with_escaped_pipe_does_not_shift_columns(self):
        # A Purpose cell may legitimately name a shell pipeline inline. A
        # naive `.split("|")` there would shift the row's own trailing
        # columns, but here Purpose is the last column, so the hazard is a
        # phantom extra cell rather than a shift -- either way the File
        # cell must still resolve to exactly the same value as a clean row.
        row = r"| 1 | `a/b.md` | 10 | ~4K | uses \| in a shell pipeline |"
        parsed = tss.parse_required_context(_task(TEMPLATE_COLUMNS, row))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["file_cell"], "`a/b.md`")
        self.assertEqual(parsed[0]["purpose"], "uses | in a shell pipeline")

    def test_command_corpus_rows_are_not_paths(self):
        self.assertTrue(tss.is_command_corpus("Grep family over scope"))
        self.assertTrue(tss.is_command_corpus("`python parse_backlog.py --all`"))
        self.assertFalse(tss.is_command_corpus("`planwise/config.yaml`"))


class TestClassificationHelpers(unittest.TestCase):
    """Content class, annotations, and the recommendation ladder."""

    def test_doc_gets_no_content_class_so_the_ratio_stays_conservative(self):
        label, content = tss.content_class_for(Path("x/index.md"))
        self.assertEqual(label, "doc")
        # None -> bytes_per_token falls back to the family's densest text
        # ratio. Guessing "prose" on a dense table index under-estimates.
        self.assertIsNone(content)
        self.assertEqual(tss.content_class_for(Path("x/a.py")), ("code", "code"))
        # JSON and notebook files carry their own measured classes, both
        # denser than dense-md; other dense structures stay on dense-md.
        self.assertEqual(tss.content_class_for(Path("x/a.json")), ("dense", "json"))
        self.assertEqual(tss.content_class_for(Path("x/a.ipynb")), ("dense", "notebook"))
        self.assertEqual(tss.content_class_for(Path("x/a.csv")), ("dense", "dense-md"))
        # `.min.js` is a double extension — Path.suffix is `.js`, so it must
        # be matched on the name, not the suffix.
        self.assertEqual(tss.content_class_for(Path("x/lib.min.js")), ("dense", "dense-md"))
        self.assertEqual(tss.content_class_for(Path("x/lib.js")), ("code", "code"))

    def test_annotations_are_computed_not_written(self):
        over_tokens = {"tokens": 30_000, "bytes": 1_000}
        self.assertEqual(
            tss.annotations_for(over_tokens, "sonnet"),
            ["⚠ PAGED ≥25K sonnet-tok"],
        )
        over_bytes = {"tokens": 100, "bytes": 300 * 1024}
        self.assertIn("⚠ REFACTOR ≥256 KiB",
                      tss.annotations_for(over_bytes, "opus"))
        self.assertEqual(tss.annotations_for({"tokens": 10, "bytes": 10}, "opus"), [])

    def test_refactor_annotation_follows_the_floor(self):
        refactor = "⚠ REFACTOR ≥256 KiB"
        verdict = {"tokens": 100, "bytes": 300 * 1024, "read_gates": ("token", "byte")}
        self.assertIn(refactor, tss.annotations_for(verdict, "opus", cli_version="2.1.295"))
        self.assertNotIn(refactor, tss.annotations_for(verdict, "opus", cli_version="2.1.296"))
        capped = {**verdict, "read_gates": ("token", "byte", "line")}
        self.assertIn(refactor, tss.annotations_for(capped, "opus", cli_version="2.1.296"))

    def test_read_critical_never_recommends_1m_exception(self):
        read_critical = {"level": "Critical", "reason": "read"}
        text = tss.recommend(read_critical, "doc")
        self.assertIn("paged read", text)
        self.assertIn("Do NOT flag 1M-exception", text)

    def test_cost_critical_is_the_only_1m_exception(self):
        cost_critical = {"level": "Critical", "reason": "cost"}
        self.assertIn("1M-exception", tss.recommend(cost_critical, "doc"))
        warn = {"level": "Warn", "reason": "read"}
        self.assertIn("backlog item", tss.recommend(warn, "code"))
        notice = {"level": "Notice", "reason": "cost"}
        self.assertIn("no backlog item", tss.recommend(notice, "doc"))

    def test_remedy_differentiates_by_file_type(self):
        warn = {"level": "Warn", "reason": "read"}
        self.assertIn("refactor into smaller modules", tss.recommend(warn, "code"))
        self.assertIn("Multi-Part split", tss.recommend(warn, "doc"))
        self.assertIn("extract only the needed", tss.recommend(warn, "dense"))


class TestGrouping(unittest.TestCase):
    def test_worst_verdict_wins_and_tasks_aggregate(self):
        findings = [
            {"path": "p", "level": "Warn", "reason": "read", "tokens": 22_500,
             "task": "t1", "model": "haiku"},
            {"path": "p", "level": "Critical", "reason": "read", "tokens": 30_000,
             "task": "t2", "model": "opus"},
        ]
        grouped = tss.group_findings(findings)
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["level"], "Critical")
        self.assertEqual(grouped[0]["model"], "opus")
        self.assertEqual(sorted(grouped[0]["tasks"]), ["t1", "t2"])


class TestUsedUnread(unittest.TestCase):
    """A row of a file that a command uses and nobody reads."""

    def test_only_the_words_of_a_use_behind_the_path_count(self):
        for cell in ("`a/b.d.ts` \u2014 run", "`a/b/` \u2014 copy, run", "`a.md` \u2014 search", "`a.md` \u2014 Rows, lines 4 to 9, search",
                     "`a.md` \u2014 ## Rows, and Keys, run, copy"):
            with self.subTest(cell=cell):
                self.assertTrue(tss.is_used_unread(cell))
        for cell in ("`a/b.d.ts`", "`a.md` \u2014 ## Run", "`a.py` \u2014 run, lines 4 to 9", "`a.py` \u2014 run_all", "`run`", "`a.md` \u2014 Rows, lines 4 to 9", "`a.md` \u2014 How to run"):
            with self.subTest(cell=cell):
                self.assertFalse(tss.is_used_unread(cell))


class TestPlanScan(unittest.TestCase):
    """End-to-end scan over a synthetic plan tree."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tss_plan_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.project = self.tmp
        self.plan = self.tmp / "Plans" / "Probe"
        (self.plan / "Session-01").mkdir(parents=True)
        self.config = {
            "context": {
                "token_saver": True,
                "token_saver_session_target": 150_000,
                "token_saver_runner_overhead": 1_000,
            }
        }

    def _write_context_file(self, name: str, n_bytes: int) -> str:
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 60 + b"\n" * 1 + b"y" * (max(0, n_bytes - 61)))
        return name

    def _write_task(self, name: str, rows: str, agent: str = "Sonnet"):
        (self.plan / "Session-01" / name).write_text(
            _task(TEMPLATE_COLUMNS, rows, agent), encoding="utf-8"
        )

    def test_small_plan_is_all_green(self):
        self._write_context_file("docs/small.md", 2_000)
        self._write_task("T-01.md", "| 1 | `docs/small.md` | 2 | ~1K | why |")
        result = tss.scan_plan(self.plan, self.config, self.project)
        self.assertEqual(result["summary"]["critical"], 0)
        self.assertEqual(result["summary"]["warn"], 0)
        self.assertEqual(result["summary"]["green"], 1)
        self.assertEqual(result["findings"], [])

    def test_oversized_file_is_read_critical_and_named(self):
        # 100 KB of markdown: ~38.5K tokens at the conservative 2.6 B/tok ratio,
        # past the 25,000-token page cap, so read-reason Critical.
        self._write_context_file("docs/big.md", 100_000)
        self._write_task("T-01.md", "| 1 | `docs/big.md` | 98 | ~38K | why |")
        result = tss.scan_plan(self.plan, self.config, self.project)
        self.assertEqual(result["summary"]["critical"], 1)
        finding = result["findings"][0]
        self.assertEqual(finding["level"], "Critical")
        self.assertEqual(finding["reason"], "read")
        self.assertIn("Do NOT flag 1M-exception", finding["recommendation"])
        self.assertTrue(any("PAGED" in a for a in finding["annotations"]))

    def test_a_file_that_a_command_of_a_built_task_runs_is_not_judged_as_a_read(self):
        self._write_context_file("docs/big.md", 100_000)
        run, read = "| 1 | `docs/big.md` \u2014 run | 98 | ~0.0K | why |", "| 1 | `docs/big.md` | 98 | ~38K | why |"
        # Only a build writes the comment. In a hand-written plan the row counts as before.
        for rows, built, critical in ((run, True, 0), (read, True, 1), (run, False, 1)):
            with self.subTest(rows=rows, built=built):
                self._write_task("T-01.md", rows)
                path = self.plan / "Session-01" / "T-01.md"
                path.write_text(path.read_text(encoding="utf-8") + ("\n<!-- from: reads -->\n" if built else ""), encoding="utf-8")
                self.assertEqual(tss.scan_plan(self.plan, self.config, self.project)["summary"]["critical"], critical)

    def test_token_saver_off_makes_the_scan_a_no_op(self):
        self._write_context_file("docs/big.md", 100_000)
        self._write_task("T-01.md", "| 1 | `docs/big.md` | 98 | ~38K | why |")
        off = {"context": dict(self.config["context"], token_saver=False)}
        result = tss.scan_plan(self.plan, off, self.project)
        self.assertFalse(result["token_saver_effective"])
        self.assertEqual(result["summary"]["files"], 0)
        self.assertIsNone(result["thresholds"])

    def test_master_plan_off_override_beats_project_on(self):
        (self.plan / "P-Master-Plan.md").write_text(
            "# Plan\n\n**Token Saver:** off\n", encoding="utf-8"
        )
        self._write_context_file("docs/big.md", 100_000)
        self._write_task("T-01.md", "| 1 | `docs/big.md` | 98 | ~38K | why |")
        result = tss.scan_plan(self.plan, self.config, self.project)
        self.assertFalse(result["token_saver_effective"])

    def test_model_comes_from_the_task_not_a_default(self):
        # ~70 KB: over the page cap on the Claude 5 tokenizer (2.6 B/tok),
        # under the warn on Haiku 4.5 (3.5 B/tok). Same file, two verdicts.
        self._write_context_file("docs/mid.md", 70_000)
        self._write_task("T-sonnet.md",
                         "| 1 | `docs/mid.md` | 68 | ~27K | why |", agent="Sonnet")
        self._write_task("T-haiku.md",
                         "| 1 | `docs/mid.md` | 68 | ~20K | why |", agent="Haiku")
        result = tss.scan_plan(self.plan, self.config, self.project)
        by_model = {t["model"]: t["files"][0]["level"] for t in result["tasks"]}
        self.assertEqual(by_model["sonnet"], "Critical")
        self.assertEqual(by_model["haiku"], "Green")

    def test_projected_growth_flags_a_file_pre_emptively(self):
        self._write_context_file("docs/growing.md", 50_000)
        self._write_task(
            "T-01.md",
            "| 1 | `docs/growing.md` | 49 | ~19K | rewritten here, +30000 bytes |",
        )
        result = tss.scan_plan(self.plan, self.config, self.project)
        finding = result["tasks"][0]["files"][0]
        self.assertEqual(finding["projected_added_bytes"], 30_000)
        # 50,000 alone is safe; 80,000 crosses the 25,000-token page cap.
        self.assertEqual(finding["level"], "Critical")

    def test_unresolved_rows_are_bucketed_not_dumped(self):
        self._write_task(
            "T-01.md",
            "| 1 | `Outputs/later.md` | 1 | ~1K | not written yet |\n"
            "| 2 | `docs/BB-*.md` | 1 | ~1K | a set, not a file |\n"
            "| 3 | `docs/gone.md` | 1 | ~1K | genuinely absent |",
        )
        result = tss.scan_plan(self.plan, self.config, self.project)
        reasons = {u["cell"]: u["reason"] for u in result["unresolved"]}
        self.assertEqual(reasons["Outputs/later.md"], "plan output (not yet created)")
        self.assertEqual(reasons["docs/BB-*.md"], "pattern")
        self.assertEqual(reasons["docs/gone.md"], "missing")

    def test_command_corpus_row_is_skipped_silently(self):
        self._write_task(
            "T-01.md",
            "| 1 | Grep the handler family over scripts/ | 1 | ~1K | corpus |",
        )
        result = tss.scan_plan(self.plan, self.config, self.project)
        self.assertEqual(result["summary"]["files"], 0)
        self.assertEqual(result["unresolved"], [])


class TestHandledPagedRead(unittest.TestCase):
    """A read-reason Critical row is handled only with BOTH markers.

    The markers are the task's `exception: paged-read (read)` and the row's own
    `⚠ PAGED` annotation. Each test scans a real fixture tree, and the exit-code
    tests run `main()` so the 0/1 contract is exercised end to end.
    """

    PAGED = "⚠ PAGED ≥25K opus-tok"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tss_handled_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.plan = self.tmp / "Plans" / "Probe"
        (self.plan / "Session-01").mkdir(parents=True)
        self.cfg = self.tmp / "planwise" / "config.yaml"
        self.cfg.parent.mkdir()
        self.cfg.write_text(
            "project:\n  name: Demo\n"
            "context:\n  token_saver: true\n"
            "  token_saver_session_target: 150000\n"
            "  token_saver_runner_overhead: 1000\n",
            encoding="utf-8",
        )
        (self.tmp / "docs").mkdir()
        # 100 KB of markdown is ~38.5K tokens: past the page cap, read-reason.
        (self.tmp / "docs" / "big.md").write_bytes(b"x" * 100_000)

    def _task(self, exception: str, annotated: bool, name: str = "T-01.md"):
        note = f" {self.PAGED}" if annotated else ""
        text = _task(
            TEMPLATE_COLUMNS,
            f"| 1 | `docs/big.md` | 98 | ~38K | read by script only{note} |",
        ).replace(
            "**Estimated Tokens:**",
            f"**Token Budget:** ~12K (exception: {exception})\n**Estimated Tokens:**",
        )
        (self.plan / "Session-01" / name).write_text(text, encoding="utf-8")

    def _scan(self):
        config = {"context": {"token_saver": True,
                              "token_saver_session_target": 150_000,
                              "token_saver_runner_overhead": 1_000}}
        return tss.scan_plan(self.plan, config, self.tmp)

    def _main(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = tss.main(["--scan", "--plan", str(self.plan),
                             "--config", str(self.cfg)])
        return code, buf.getvalue()

    def test_both_markers_scan_as_handled_and_exit_zero(self):
        self._task("paged-read (read)", annotated=True)
        result = self._scan()
        self.assertEqual(result["summary"]["critical"], 1)
        self.assertEqual(result["summary"]["critical_handled"], 1)
        self.assertTrue(result["findings"][0]["handled"])
        code, out = self._main()
        self.assertEqual(code, 0)
        self.assertIn("handled (paged-read)", out)
        self.assertIn("1 Critical (1 handled, 0 unhandled)", out)
        self.assertNotIn("Backlog filing worklist", out)

    def test_neither_marker_stays_critical_and_exits_one(self):
        self._task("none", annotated=False)
        result = self._scan()
        self.assertEqual(result["summary"]["critical_handled"], 0)
        self.assertFalse(result["findings"][0]["handled"])
        code, out = self._main()
        self.assertEqual(code, 1)
        self.assertNotIn("handled (paged-read)", out)
        self.assertIn("1 Critical (0 handled, 1 unhandled)", out)
        self.assertIn("Backlog filing worklist", out)

    def test_the_two_directions_print_different_reports(self):
        self._task("paged-read (read)", annotated=True)
        handled_code, handled_out = self._main()
        self._task("none", annotated=False)
        open_code, open_out = self._main()
        self.assertNotEqual(handled_out, open_out)
        self.assertEqual((handled_code, open_code), (0, 1))

    def test_task_exception_without_the_row_annotation_is_unhandled(self):
        self._task("paged-read (read)", annotated=False)
        self.assertFalse(self._scan()["findings"][0]["handled"])
        self.assertEqual(self._main()[0], 1)

    def test_row_annotation_without_the_task_exception_is_unhandled(self):
        self._task("none", annotated=True)
        self.assertFalse(self._scan()["findings"][0]["handled"])
        self.assertEqual(self._main()[0], 1)

    def test_cost_reason_critical_ignores_both_markers(self):
        # A cost-reason verdict never reads the markers. Pin that on the
        # recommendation text, which is the part a handled flag could change.
        cost = {"level": "Critical", "reason": "cost"}
        self.assertIn("1M-exception", tss.recommend(cost, "doc"))
        self.assertTrue(tss.parse_paged_read_exception(
            "**Token Budget:** ~12K (exception: paged-read (read))\n"))
        self.assertTrue(tss.row_is_paged(f"| 1 | `a.md` | 1 | ~1K | {self.PAGED} |"))
        # And the entry flag requires reason == "read": a Warn row with both
        # markers is not Critical, so it is not handled either.
        (self.tmp / "docs" / "mid.md").write_bytes(b"x" * 60_000)
        text = _task(
            TEMPLATE_COLUMNS,
            f"| 1 | `docs/mid.md` | 58 | ~23K | {self.PAGED} |",
        ).replace(
            "**Estimated Tokens:**",
            "**Token Budget:** ~12K (exception: paged-read (read))\n**Estimated Tokens:**",
        )
        (self.plan / "Session-01" / "T-02.md").write_text(text, encoding="utf-8")
        entry = next(f for f in self._scan()["findings"] if "mid.md" in f["path"])
        self.assertNotEqual(entry["level"], "Critical")
        self.assertFalse(entry["handled"])

    def test_one_unhandled_citation_keeps_the_file_on_the_worklist(self):
        self._task("paged-read (read)", annotated=True, name="T-01.md")
        self._task("none", annotated=False, name="T-02.md")
        grouped = tss.group_findings(self._scan()["findings"])
        self.assertEqual(len(grouped), 1)
        self.assertFalse(grouped[0]["handled"])
        code, out = self._main()
        self.assertEqual(code, 1)
        self.assertIn("Backlog filing worklist", out)
        self.assertIn("2 Critical (1 handled, 1 unhandled)", out)


class TestVersionGatedRoutes(unittest.TestCase):
    """The scan reads the verified CLI version from the config it loaded."""

    PAGED = "⚠ PAGED ≥25K opus-tok"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tss_routes_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.plan = self.tmp / "Plans" / "Probe"
        (self.plan / "Session-01").mkdir(parents=True)
        self.root = self.tmp / "planwise"
        self.root.mkdir()
        (self.tmp / "docs").mkdir()
        # 100 KB of markdown is ~38.5K tokens: past the page cap, read-reason.
        (self.tmp / "docs" / "big.md").write_bytes(b"x" * 100_000)

    def _task(self, annotated: bool, exception: str = "paged-read (read)"):
        note = f" {self.PAGED}" if annotated else ""
        text = _task(
            TEMPLATE_COLUMNS,
            f"| 1 | `docs/big.md` | 98 | ~38K | read by script only{note} |",
        ).replace(
            "**Estimated Tokens:**",
            f"**Token Budget:** ~12K (exception: {exception})\n**Estimated Tokens:**",
        )
        (self.plan / "Session-01" / "T-01.md").write_text(text, encoding="utf-8")

    def _scan(self, version: str | None):
        (self.root / "config.yaml").write_text(
            "context:\n  token_saver: true\n", encoding="utf-8")
        config = {"_planwise_root": self.root,
                  "context": {"token_saver": True,
                              "token_saver_session_target": 150_000,
                              "token_saver_runner_overhead": 1_000}}
        if version is not None:
            config["context"]["verified_cli_version"] = version
        return tss.scan_plan(self.plan, config, self.tmp)

    def test_scan_drops_refactor_at_the_floor(self):
        (self.tmp / "docs" / "big.md").write_bytes(b"x" * 300_000)
        self._task(annotated=False)
        self.assertEqual(self._scan("2.1.296")["findings"][0]["annotations"],
                         ["⚠ PAGED ≥25K sonnet-tok"])
        self.assertIn("⚠ REFACTOR ≥256 KiB",
                      self._scan("2.1.295")["findings"][0]["annotations"])

    def test_floor_version_warns_and_names_all_three_routes(self):
        self._task(annotated=False)
        entry = self._scan("2.1.296")["findings"][0]
        self.assertEqual(entry["level"], "Warn")
        for route in ("allow_large", "offset", "Grep"):
            self.assertIn(route, entry["recommendation"])

    def test_below_floor_keeps_the_old_critical_advice(self):
        self._task(annotated=False)
        entry = self._scan("2.1.295")["findings"][0]
        self.assertEqual(entry["level"], "Critical")
        self.assertIn("paged read (offset/limit/Grep)", entry["recommendation"])
        self.assertNotIn("allow_large", entry["recommendation"])

    def test_no_version_keeps_the_old_critical_advice(self):
        self._task(annotated=False)
        entry = self._scan(None)["findings"][0]
        self.assertEqual(entry["level"], "Critical")
        self.assertNotIn("allow_large", entry["recommendation"])

    def test_config_without_planwise_root_means_no_version(self):
        self.assertEqual(tss.config_cli_version({}), "")

    def test_annotation_spelling_is_unchanged_at_the_floor(self):
        self._task(annotated=False)
        entry = self._scan("2.1.296")["findings"][0]
        self.assertEqual(entry["annotations"], ["⚠ PAGED ≥25K sonnet-tok"])

    def test_paged_token_cap_warn_stays_handled_at_the_floor(self):
        self._task(annotated=True)
        result = self._scan("2.1.296")
        self.assertTrue(result["findings"][0]["handled"])
        self.assertEqual(result["summary"]["warn_handled"], 1)
        self.assertEqual(result["summary"]["critical_handled"], 0)

    def test_unannotated_token_cap_warn_is_not_handled_at_the_floor(self):
        self._task(annotated=False)
        self.assertFalse(self._scan("2.1.296")["findings"][0]["handled"])

    def test_cap_crossing_reads_the_verdict_gate_field(self):
        floor = "2.1.296"
        # The field decides, not a second test of the tokens and bytes keys.
        self.assertFalse(tss.is_token_cap_crossing(
            {"tokens": 30_000, "bytes": 300_000, "read_gates": ()}, floor))
        self.assertTrue(tss.is_token_cap_crossing(
            {"tokens": 0, "bytes": 0, "read_gates": ("byte",)}, floor))
        self.assertFalse(tss.is_token_cap_crossing(
            {"read_gates": ("token", "line")}, floor))
        self.assertFalse(tss.is_token_cap_crossing(
            {"read_gates": ("token",)}, "2.1.295"))

    def test_line_window_row_at_the_floor_stays_critical_without_allow_large(self):
        (self.tmp / "docs" / "big.md").write_bytes(b"x\n" * 2500)
        self._task(annotated=True)
        result = self._scan("2.1.296")
        entry = result["findings"][0]
        self.assertEqual(entry["level"], "Critical")
        self.assertEqual(entry["read_gates"], ("line",))
        self.assertNotIn("allow_large", entry["advice"])
        self.assertNotIn("allow_large", entry["recommendation"])
        self.assertTrue(entry["handled"])
        self.assertEqual(result["summary"]["critical_handled"], 1)
        self.assertEqual(result["summary"]["warn_handled"], 0)

    def test_paged_token_cap_row_is_handled_below_the_floor_too(self):
        self._task(annotated=True)
        result = self._scan("2.1.295")
        self.assertTrue(result["findings"][0]["handled"])
        self.assertEqual(result["summary"]["critical_handled"], 1)


class TestOverCeilingTask(unittest.TestCase):
    """A task over the per-task ceiling must carry the 1M flag.

    The ceiling is `Estimated Tokens + runner overhead > session target`. The 1M
    window never replaces the flag, so an unflagged over-ceiling task makes the
    scan exit 1 and print the task on a worklist line.
    """

    TARGET = 150_000
    OVERHEAD = 1_000

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tss_ceiling_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.plan = self.tmp / "Plans" / "Probe"
        (self.plan / "Session-01").mkdir(parents=True)
        (self.tmp / "docs").mkdir()
        (self.tmp / "docs" / "small.md").write_bytes(b"x" * 2_000)

    def _write_cfg(self, token_saver: bool = True) -> Path:
        cfg = self.tmp / "planwise" / "config.yaml"
        cfg.parent.mkdir(exist_ok=True)
        cfg.write_text(
            "project:\n  name: Demo\n"
            f"context:\n  token_saver: {'true' if token_saver else 'false'}\n"
            f"  token_saver_session_target: {self.TARGET}\n"
            f"  token_saver_runner_overhead: {self.OVERHEAD}\n",
            encoding="utf-8",
        )
        return cfg

    def _task(self, estimate: str, budget: str = "", agent: str = "Sonnet",
              name: str = "T-01.md", folder: str = "Session-01"):
        text = _task(
            TEMPLATE_COLUMNS, "| 1 | `docs/small.md` | 2 | ~1K | why |", agent,
        ).replace("**Estimated Tokens:** ~10K", f"**Estimated Tokens:** {estimate}")
        if budget:
            text = text.replace(
                "**Estimated Tokens:**",
                f"**Token Budget:** {budget}\n**Estimated Tokens:**",
            )
        target = self.plan / folder
        target.mkdir(parents=True, exist_ok=True)
        (target / name).write_text(text, encoding="utf-8")

    COMPLETE_FOLDER = "Sprint-01-Build/Session-01-Setup"
    PENDING_FOLDER = "Sprint-01-Build/Session-02-Ship"

    def _master_plan(self, tracking_rows: str | None):
        """Write the Master Plan. `None` writes no Session Completion Tracking table."""
        text = "# Probe Master Plan\n\n## Overview\n\nNo table here.\n"
        if tracking_rows is not None:
            text += (
                "\n## Session Completion Tracking\n\n"
                "| Sprint | Session | Status | Summary File |\n"
                "|--------|---------|--------|--------------|\n"
                f"{tracking_rows}\n"
            )
        (self.plan / "Probe-Master-Plan.md").write_text(text, encoding="utf-8")

    def _two_sessions(self, tracking_rows: str | None):
        """One over-ceiling task in each of two sessions under one Master Plan."""
        self._master_plan(tracking_rows)
        self._task("~182K", name="T-01.md", folder=self.COMPLETE_FOLDER)
        self._task("~182K", name="T-02.md", folder=self.PENDING_FOLDER)

    TRACKING_ONE_DONE = (
        "| Sprint-01 | Session-01 | COMPLETE | - |\n"
        "| Sprint-01 | Session-02 | NOT STARTED | - |"
    )
    TRACKING_ALL_DONE = (
        "| Sprint-01 | Session-01 | COMPLETE | - |\n"
        "| Sprint-01 | Session-02 | COMPLETE | - |"
    )

    def _main(self, token_saver: bool = True):
        cfg = self._write_cfg(token_saver)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = tss.main(["--scan", "--plan", str(self.plan),
                             "--config", str(cfg)])
        return code, buf.getvalue()

    def test_unflagged_over_ceiling_task_exits_one_and_prints_its_line(self):
        self._task("~182K")
        code, out = self._main()
        self.assertEqual(code, 1)
        self.assertIn("Over-ceiling tasks without a 1M flag", out)
        self.assertRegex(out, r"(?m)^  - .*T-01\.md")

    def test_one_m_cost_flag_clears_the_task(self):
        self._task("~182K", budget="~182K (exception: 1M (cost))")
        code, out = self._main()
        self.assertEqual(code, 0)
        self.assertNotIn("Over-ceiling", out)

    def test_one_m_exception_spelling_clears_the_task(self):
        self._task("~182K", budget="~182K (exception: 1M-exception)")
        code, out = self._main()
        self.assertEqual(code, 0)
        self.assertNotIn("Over-ceiling", out)

    def test_agent_qualifier_clears_the_task(self):
        self._task("~182K", agent="Opus (1M-exception)")
        code, _ = self._main()
        self.assertEqual(code, 0)

    def test_under_ceiling_task_prints_nothing(self):
        self._task("~148K")
        code, out = self._main()
        self.assertEqual(code, 0)
        self.assertNotIn("Over-ceiling", out)

    def test_ceiling_includes_the_runner_overhead(self):
        # 149K + 1K overhead is exactly the target, so not over; 149.5K is over.
        self._task("~149K")
        self.assertEqual(self._main()[0], 0)
        self._task("~149.5K")
        self.assertEqual(self._main()[0], 1)

    def test_token_saver_off_prints_nothing(self):
        self._task("~182K")
        code, out = self._main(token_saver=False)
        self.assertEqual(code, 0)
        self.assertNotIn("Over-ceiling", out)

    def test_levels_line_keeps_its_shape_for_plan_build(self):
        self._task("~182K")
        _, out = self._main()
        self.assertRegex(
            out, r"\d+ Green, \d+ Notice, \d+ Warn, \d+ Critical \(\d+ handled"
        )

    def test_summary_and_findings_carry_the_task(self):
        self._task("~182K")
        cfg = {"context": {"token_saver": True,
                           "token_saver_session_target": self.TARGET,
                           "token_saver_runner_overhead": self.OVERHEAD}}
        result = tss.scan_plan(self.plan, cfg, self.tmp)
        self.assertEqual(result["summary"]["over_ceiling_unflagged"], 1)
        self.assertEqual(result["over_ceiling"][0]["estimate"], 182_000)

    def test_header_without_a_figure_is_never_guessed(self):
        self.assertIsNone(tss.parse_estimated_tokens("**Estimated Tokens:** ~?K\n"))
        self.assertEqual(tss.parse_estimated_tokens("**Estimated Tokens:** ~34K\n"), 34_000)
        self.assertEqual(tss.parse_estimated_tokens("**Estimated Tokens:** ~1.5K\n"), 1_500)

    def _cfg_dict(self) -> dict:
        return {"context": {"token_saver": True,
                            "token_saver_session_target": self.TARGET,
                            "token_saver_runner_overhead": self.OVERHEAD}}

    def test_complete_session_task_is_listed_as_no_action_and_pending_stays_flagged(self):
        self._two_sessions(self.TRACKING_ONE_DONE)
        code, out = self._main()
        self.assertEqual(code, 1)
        # The worklist line names only the pending task.
        self.assertRegex(out, r"(?m)^  - .*T-02\.md")
        self.assertNotRegex(out, r"(?m)^  - .*T-01\.md")
        # The no-action block names the completed task, four-space indented.
        self.assertIn("Already run, no action", out)
        self.assertRegex(out, r"(?m)^    - .*T-01\.md")
        self.assertNotRegex(out, r"(?m)^    - .*T-02\.md")

    def test_only_complete_session_tasks_exit_zero(self):
        self._two_sessions(self.TRACKING_ALL_DONE)
        code, out = self._main()
        self.assertEqual(code, 0)
        self.assertNotIn("Over-ceiling tasks without a 1M flag", out)
        self.assertIn("Already run, no action", out)
        result = tss.scan_plan(self.plan, self._cfg_dict(), self.tmp)
        self.assertEqual(result["summary"]["over_ceiling_unflagged"], 0)
        self.assertEqual(result["summary"]["over_ceiling_complete"], 2)
        self.assertEqual(len(result["over_ceiling_complete"]), 2)
        self.assertEqual(result["over_ceiling"], [])

    def test_one_complete_one_pending_summary_counts(self):
        self._two_sessions(self.TRACKING_ONE_DONE)
        result = tss.scan_plan(self.plan, self._cfg_dict(), self.tmp)
        self.assertEqual(result["summary"]["over_ceiling_unflagged"], 1)
        self.assertEqual(result["summary"]["over_ceiling_complete"], 1)
        self.assertTrue(result["over_ceiling"][0]["task"].endswith("T-02.md"))
        self.assertTrue(result["over_ceiling_complete"][0]["task"].endswith("T-01.md"))

    def test_no_tracking_table_flags_both_tasks(self):
        self._two_sessions(None)
        code, out = self._main()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^  - .*T-01\.md")
        self.assertRegex(out, r"(?m)^  - .*T-02\.md")
        self.assertNotIn("Already run, no action", out)

    def test_no_master_plan_flags_the_task(self):
        self._task("~182K", name="T-01.md", folder=self.COMPLETE_FOLDER)
        code, out = self._main()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^  - .*T-01\.md")

    def test_task_outside_a_sprint_session_folder_fails_safe(self):
        # The Master Plan marks every session COMPLETE, but this task sits in a
        # folder with no Sprint-NN ancestor, so it cannot be mapped to a row.
        self._master_plan(self.TRACKING_ALL_DONE)
        self._task("~182K", name="T-01.md")
        code, out = self._main()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^  - .*T-01\.md")
        self.assertNotIn("Already run, no action", out)

    def test_complete_row_is_read_from_the_status_cell_only(self):
        # "INCOMPLETE" and "NOT COMPLETE" must not clear a task.
        self._two_sessions(
            "| Sprint-01 | Session-01 | INCOMPLETE | - |\n"
            "| Sprint-01 | Session-02 | NOT COMPLETE | - |"
        )
        code, out = self._main()
        self.assertEqual(code, 1)
        self.assertNotIn("Already run, no action", out)

    def test_no_action_lines_stay_out_of_the_plan_build_worklist(self):
        self._two_sessions(self.TRACKING_ALL_DONE)
        _, out = self._main()
        import plan_build
        hits = [ln for ln in out.splitlines() if plan_build.WORKLIST_ITEM_RE.match(ln)]
        self.assertEqual(hits, [])
        # Control: the pattern does match a worklist line, so an empty result
        # above means the no-action lines stayed out, not that the regex is blind.
        self.assertTrue(plan_build.WORKLIST_ITEM_RE.match("  - docs/x.md  (Warn/cost)"))


class TestCli(unittest.TestCase):
    """Exit codes and the facade entry point Step 8c cites."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tss_cli_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_facade_exposes_the_runnable_scan(self):
        # Step 8c cites `python token_saver.py --scan --plan ... --config ...`.
        self.assertTrue(callable(token_saver.main))

    def test_missing_plan_directory_is_a_usage_error(self):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            code = tss.main(["--scan", "--plan", str(self.tmp / "nope")])
        self.assertEqual(code, 2)
        self.assertIn("not a directory", buf.getvalue())

    def test_bad_projected_pair_is_a_usage_error(self):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            code = tss.main(
                ["--scan", "--plan", str(self.tmp), "--projected", "a/b.md=lots"]
            )
        self.assertEqual(code, 2)
        self.assertIn("PATH=BYTES", buf.getvalue())


class TestUnresolvedReason(unittest.TestCase):
    """A single token is always a path; only a multi-word cell can be prose."""

    def test_suffixless_and_output_paths_read_missing_not_prose(self):
        root = Path(tempfile.gettempdir())
        for cell in ("`Makefile`", "`src/output_writer.py`", "`src/orchard/`",
                     "`docs/output-format.md`"):
            self.assertEqual(tss.unresolved_reason(cell, root), "missing", cell)

    def test_placeholder_cells_read_not_a_path(self):
        root = Path(tempfile.gettempdir())
        for cell in ("n/a", "none", "-", "—", "TBD", "tbd", "N/A", "  N/A ", "`n/a`", "None"):
            self.assertEqual(tss.unresolved_reason(cell, root),
                             "not a path (prose or command output)", repr(cell))
        # A real single token beside them still reads missing.
        self.assertEqual(tss.unresolved_reason("`nonexistent.md`", root), "missing")

    def test_prose_cells_still_read_prose(self):
        root = Path(tempfile.gettempdir())
        for cell in ("the full suite summary output", "ruff output lines",
                     "Grep 'ledger' over src/orchard"):
            self.assertEqual(
                tss.unresolved_reason(cell, root),
                "not a path (prose or command output)", cell,
            )


GUIDE = (
    "# Guide\n"
    "intro line\n"
    "## 1. First\n"
    + "first body line\n" * 40
    + "## 2. Second\n"
    + "second body line\n" * 60
    + "```\n## 9. Not a heading inside a fence\n```\n"
    "### 2.1 Sub\n"
    + "sub body line\n" * 30
    + "## 3. Third\n"
    + "third body line\n" * 50
)

TASK_ROWS = (
    "| 1 | `kit/tool.py` | 9.9 | ~9.9K | whole file |\n"
    "| 2 | `kit/guide.md` lines 3-12 | 9.9 | ~9.9K | line span |\n"
    "| 3 | `kit/guide.md` §2–§3 (§3 runs to EOF) | 9.9 | ~9.9K | section span |\n"
    "| 4 | Grep handler family over scripts/ — 10 lines / 400 bytes returned"
    " | 0.4 | ~0.2K | corpus |\n"
    "| 5 | `Outputs/later.md` | 1.0 | ~0.4K | not written yet |"
)


def _wb_task(rows: str, subtotal: str, task_id: str = "DM-S01-01-01",
             estimated: str = "~10K", columns: str = TEMPLATE_COLUMNS) -> str:
    return (
        "# Task: Sonnet-Probe\n\n"
        f"**Task ID:** {task_id}\n"
        "**Agent:** Sonnet\n"
        f"**Estimated Tokens:** {estimated}\n\n"
        "---\n\n"
        "## Required Context\n\n"
        f"{columns}\n"
        "|----------|------|----:|--------:|---------|\n"
        f"{rows}\n\n"
        f"{subtotal}\n\n"
        "---\n\n"
        "## Execution Steps\n\n1. Do the thing.\n"
    )


SUBTOTAL = ("**Context subtotal:** ~40.0K (reads — the sum of the ~Tokens column)"
            " + ~5K (output) + ~3K (working) = **~48K total**")

# The real Session Task List shape: `#` holds the task's number, Task holds
# its name segment and a description, and Depends On cites OTHER tasks' IDs.
# No cell holds the row's own Task ID.
TASK_LIST_HEAD = (
    "| # | Task | Agent | Est. Tokens | Depends On |\n"
    "|---|------|-------|-------------|------------|\n"
)
ORCHESTRATION = (
    "# Orchestration\n\n"
    "## Required Reading\n\n"
    "| Priority | File | Purpose |\n"
    "|---|---|---|\n"
    "| 1 | `DM-S01-01-Orchestration.md` (this file) | Session plan |\n\n"
    "## Session Task List\n\n"
    + TASK_LIST_HEAD
    + "| 1 | Probe: price the kit files | Sonnet | ~10K | cross-sprint: DM-S00-02-01 |\n"
    "| 2 | Other: read what Probe wrote | Sonnet | ~20K | 1; DM-S01-01-01 |\n\n"
    "**Total Estimated:** ~30K tokens (10 + 20)\n\n"
    "## Task Files\n\n"
    "| # | Task File | Agent |\n"
    "|---|-----------|-------|\n"
    "| 1 | [DM-S01-01-01-Sonnet-Probe.md](DM-S01-01-01-Sonnet-Probe.md) | Sonnet |\n"
)

# The real Sprint Plan shape: the Sessions table carries the session ID in its
# own cell, and each session's own task table (with cross-session cells that
# cite `<session>-01`) sits under Session Details.
SPRINT_PLAN = (
    "# Sprint Plan\n\n"
    "**Estimated Tokens:** ~45K total across all sessions\n\n"
    "## Sessions\n\n"
    "| Session | ID | Name | Objective | Est. Tokens |\n"
    "|---------|----|------|-----------|-------------|\n"
    "| 1 | DM-S01-01 | Beta | Price the kit | ~30K |\n"
    "| 2 | DM-S01-02 | Gamma | Use the prices | ~15K |\n\n"
    "## Session Details\n\n"
    "### Session 01: Beta (DM-S01-01)\n\n"
    + TASK_LIST_HEAD
    + "| 1 | Probe: price the kit files | Sonnet | ~10K | - |\n"
    "| 2 | Other: read what Probe wrote | Sonnet | ~20K | 1 |\n\n"
    "**Total Estimated:** ~30K tokens (10 + 20)\n\n"
    "### Session 02: Gamma (DM-S01-02)\n\n"
    + TASK_LIST_HEAD
    + "| 1 | Use: apply the prices | Sonnet | ~15K | cross-session: DM-S01-01-01 |\n\n"
    "**Total Estimated:** ~15K tokens\n"
)


class TestWriteEstimates(unittest.TestCase):
    """`--write-estimates`: row pricing, totals, scope, idempotence, dry run."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tss_write_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.project = self.tmp
        self.plan = self.tmp / "Plans" / "Demo"
        self.sprint = self.plan / "Sprint-01-Alpha"
        self.session = self.sprint / "Session-01-Beta"
        self.session.mkdir(parents=True)
        kit = self.project / "kit"
        kit.mkdir()
        (kit / "tool.py").write_bytes(b"def f():\n    return 1\n" * 300)
        (kit / "guide.md").write_bytes(GUIDE.encode("utf-8"))
        self.task = self.session / "DM-S01-01-01-Sonnet-Probe.md"
        self.task.write_text(_wb_task(TASK_ROWS, SUBTOTAL), encoding="utf-8")
        (self.session / "DM-S01-01-Orchestration.md").write_text(
            ORCHESTRATION, encoding="utf-8")
        (self.sprint / "DM-S01-Sprint-Plan.md").write_text(SPRINT_PLAN, encoding="utf-8")
        # Without --config, load_config falls back to a walk up from the script's
        # own folder. Inside an authoring checkout that walk reaches the author's
        # real config.yaml, and in a standalone clone it finds nothing. Every
        # main() call here therefore names this fixture config instead.
        self.cfg = self.tmp / "planwise" / "config.yaml"
        self.cfg.parent.mkdir()
        self.cfg.write_text("project:\n  name: Demo\ncontext:\n  token_saver: true\n",
                            encoding="utf-8")

    def _with_config(self, extra) -> list:
        return list(extra) if "--config" in extra else [*extra, "--config", str(self.cfg)]

    def _run(self, *tasks, dry_run=False, today=None):
        return tsw.write_estimates(list(tasks) or [self.task], self.plan,
                                   self.project, dry_run=dry_run, today=today)

    def _row_cells(self, n: int) -> list[str]:
        text = self.task.read_text(encoding="utf-8")
        rows = [ln for ln in text.splitlines() if ln.startswith(f"| {n} |")]
        return tss.split_row_cells(rows[0])

    def _main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tss.main(["--scan", "--plan", str(self.plan), *self._with_config(extra)])
        return code, out.getvalue(), err.getvalue()

    def _loaded_after(self, *extra) -> bool:
        """Run `main` in a fresh interpreter; True when it loaded the write-back."""
        scripts = Path(tss.__file__).resolve().parent
        probe = (
            "import contextlib, io, sys\n"
            f"sys.path.insert(0, {str(scripts)!r})\n"
            "import token_saver_scan\n"
            "assert not {'token_saver_writeback', 'token_saver_derived'} & set(sys.modules)\n"
            "with contextlib.redirect_stdout(io.StringIO()):\n"
            "    token_saver_scan.main(sys.argv[1:])\n"
            "print('token_saver_writeback' in sys.modules)\n"
        )
        done = subprocess.run(
            [sys.executable, "-B", "-c", probe, "--scan", "--plan", str(self.plan),
             *self._with_config(extra)],
            capture_output=True, text=True, check=True)
        return done.stdout.strip() == "True"

    # -- lazy import ------------------------------------------------------
    def test_plain_scan_never_loads_the_writeback_module(self):
        self.assertFalse(self._loaded_after())

    def test_write_estimates_loads_the_writeback_module(self):
        self.assertTrue(self._loaded_after("--write-estimates", "--task", str(self.task),
                                           "--dry-run"))

    # -- scope -----------------------------------------------------------
    def test_refuses_without_task_scope(self):
        before = self.task.read_bytes()
        code, _out, err = self._main("--write-estimates")
        self.assertEqual(code, 2)
        self.assertIn("--task", err)
        self.assertEqual(self.task.read_bytes(), before)

    def test_scoped_run_writes_the_named_task(self):
        before = self.task.read_bytes()
        code, out, _err = self._main("--write-estimates", "--task", str(self.task))
        self.assertEqual(code, 0)
        self.assertNotEqual(self.task.read_bytes(), before)
        self.assertIn("Files written: 3", out)

    def test_task_and_dry_run_need_the_mode(self):
        code, _out, err = self._main("--task", str(self.task))
        self.assertEqual(code, 2)
        self.assertIn("only with --write-estimates", err)

    def test_unscoped_sibling_task_is_not_rewritten(self):
        sibling = self.session / "DM-S01-01-02-Sonnet-Other.md"
        sibling.write_text(_wb_task(TASK_ROWS, SUBTOTAL, task_id="DM-S01-01-02"),
                           encoding="utf-8")
        before = sibling.read_bytes()
        self._run(self.task)
        self.assertEqual(sibling.read_bytes(), before)

    # -- row pricing -----------------------------------------------------
    def test_whole_file_row_matches_the_class_matched_measurer(self):
        import measure_files
        self._run()
        path = str(self.project / "kit" / "tool.py")
        measured = measure_files.measure_file(path, "sonnet", "code")
        cells = self._row_cells(1)
        self.assertEqual(cells[2], f"{measured['kib']:,}")
        self.assertEqual(cells[3], tsw._fmt_k(measured["tokens"]))
        # The no-flag measurer form prices code at the text fallback, so it
        # disagrees with the cell: the code class is the scan's decision.
        plan_form = measure_files.measure_file(path, "sonnet")
        self.assertNotEqual(plan_form["tokens"], measured["tokens"])

    def test_lines_span_is_priced_on_its_span(self):
        self._run()
        lines = (self.project / "kit" / "guide.md").read_bytes().split(b"\n")
        span = sum(len(x) + 1 for x in lines[2:12])
        whole = (self.project / "kit" / "guide.md").stat().st_size
        cells = self._row_cells(2)
        self.assertEqual(cells[2], tsw._fmt_kib(span))
        self.assertNotEqual(cells[2], tsw._fmt_kib(whole))

    def test_lines_span_row_resolves_in_the_scan(self):
        # The row used to read `missing`: the resolver kept the ` lines a-b`
        # suffix as part of the path. A suffix that is not the span form
        # still reads missing.
        config = {"context": {"token_saver": True,
                              "token_saver_session_target": 150_000,
                              "token_saver_runner_overhead": 1_000}}
        self.task.write_text(_wb_task(
            "| 1 | `kit/guide.md` lines 3-12 | 1 | ~1K | span |\n"
            "| 2 | `kit/guide.md` lines three | 1 | ~1K | not a span |", SUBTOTAL),
            encoding="utf-8")
        result = tss.scan_plan(self.plan, config, self.project)
        self.assertEqual(result["summary"]["files"], 1)
        self.assertEqual([u["cell"] for u in result["unresolved"]],
                         ["kit/guide.md lines three"])

    def test_section_span_runs_to_eof(self):
        report = self._run()
        data = (self.project / "kit" / "guide.md").read_bytes()
        expected = len(data) - data.index(b"## 2. Second")
        cells = self._row_cells(3)
        self.assertEqual(cells[2], tsw._fmt_kib(expected))
        self.assertTrue(any("§2 at :" in s["resolved"] for s in report["spans"]))

    def test_section_span_bounded_stops_at_the_next_heading(self):
        data = (self.project / "kit" / "guide.md").read_bytes()
        first = data.index(b"## 1. First")
        bounded = data.index(b"## 2. Second") - first
        found = tsw._section_span(self.project / "kit" / "guide.md", "1", "1")
        self.assertEqual(found[2], bounded)
        # A heading inside a fence is not a heading; an absent one is reported.
        self.assertEqual(tsw._section_span(self.project / "kit" / "guide.md", "9", "9"),
                         "§9 heading not found")

    def test_section_span_reads_the_execution_input_heading_form(self):
        # The heading line comes from the template an Execution Input is built from.
        template = Path(tsw.__file__).resolve().parent.parent / "templates" / "execution-input.md"
        shape = next(line for line in template.read_text(encoding="utf-8").splitlines()
                     if line.startswith("## Section 1:"))
        two, twelve = (shape.replace("Section 1:", f"Section {n}:")
                       .replace("{Topic}", "Topic")
                       .replace("{comma-separated task numbers}", "1")
                       for n in (2, 12))
        first = f"{two}\n\nbody\n\n"
        second = f"{twelve}\n\nmore\n"
        ei = self.project / "kit" / "DM-S01-Execution-Input.md"
        ei.write_text(f"# EI\n\n{first}{second}", encoding="utf-8", newline="\n")
        spans = [tsw._section_span(ei, key, key) for key in ("2", "12")]
        self.assertEqual([span[2] for span in spans],
                         [len(first.encode()), len(second.encode())])
        _lines, report = self._price_guide_rows("`kit/DM-S01-Execution-Input.md` §2")
        self.assertEqual(report["left"], [])
        self.assertEqual(self._row_cells(1)[2], tsw._fmt_kib(len(first.encode())))

    def test_a_copied_heading_does_not_end_or_rename_an_input_section(self):
        # The extractor copies source text verbatim, headings and their levels too.
        first = ("## Section 1: Rules (Tasks 1)\n\n# 2. A Copied Data Model\n\n"
                 "## 2. A Copied Rule\n\n## Section Map\n\n## Cross-References\n\n"
                 "## Verification Commands\n\nrun\n\n")
        last = ("## Section 2: Targets (Tasks 1)\n\n# Copied Document Title\n\n"
                "## Data Quality Caveats\n\nmore\n\n## Verification Commands\n\nmore\n\n")
        refs = "## Cross-References\n\n| 1 | Spec #1 |\n"
        ei = self.project / "kit" / "DM-S01-Execution-Input-Part-1-Rules.md"
        for tail in (refs, "## Data Quality Caveats\n\nnone\n\n" + refs, ""):
            with self.subTest(tail=tail[:20]):
                ei.write_text(f"# EI\n\n{first}{last}{tail}", encoding="utf-8", newline="\n")
                self.assertEqual(
                    [tsw._section_span(ei, key, key)[2] for key in ("1", "2")],
                    [len(first.encode()), len(last.encode())])
                self.assertEqual(tsw._section_span(ei, "1", "2")[2],
                                 len((first + last).encode()))
        # Two headings of the word form with one number are still ambiguous.
        ei.write_text(f"# EI\n\n{last}{last}", encoding="utf-8", newline="\n")
        self.assertEqual(tsw._section_span(ei, "2", "2"), "§2 names 2 headings")

    def test_a_section_that_another_part_holds_is_not_read_from_a_copied_heading(self):
        ei = self.project / "kit" / "DM-S01-Execution-Input-Part-1-Rules.md"
        ei.write_text("# EI\n\n## Section 1: Rules\n\n## 2. A Copied Rule\n\n### 2.1 Detail\n\nb\n",
                      encoding="utf-8", newline="\n")
        self.assertEqual(tsw._section_span(ei, "2", "2"), "§2 heading not found")
        # A dotted key names a subsection inside a section, so it still resolves.
        self.assertIsInstance(tsw._section_span(ei, "2.1", "2.1"), tuple)

    def test_another_document_keeps_the_heading_level_rule(self):
        first = "## Section 1: Setup\n\na\n\n"
        doc = self.project / "kit" / "manual.md"
        doc.write_text(f"{first}## Appendix\n\nb\n\n## Section 2: Use\n\nc\n",
                       encoding="utf-8", newline="\n")
        self.assertEqual(tsw._section_span(doc, "1", "1")[2], len(first.encode()))

    def test_command_corpus_row_is_left_as_authored(self):
        report = self._run()
        self.assertEqual(self._row_cells(4)[2:4], ["0.4", "~0.2K"])
        self.assertTrue(any(item["reason"] == "command corpus" for item in report["left"]))
        # The file row with the same authored cells did change.
        self.assertNotEqual(self._row_cells(1)[2:4], ["9.9", "~9.9K"])

    def test_unresolved_and_qualified_rows_are_left_and_reported(self):
        self.task.write_text(_wb_task(
            "| 1 | `Outputs/later.md` | 1.0 | ~0.4K | not yet |\n"
            "| 2 | `kit/tool.py` — Section 1 | 2.0 | ~0.8K | narrower than the file |",
            SUBTOTAL), encoding="utf-8")
        report = self._run()
        reasons = sorted(item["reason"] for item in report["left"])
        self.assertEqual(reasons, [
            "plan output (not yet created)",
            "qualified row (text after the path is not a span form)",
        ])
        self.assertEqual(self._row_cells(2)[2:4], ["2.0", "~0.8K"])

    def _price_guide_rows(self, *cells):
        """Price one `kit/guide.md` row per cell. Returns (guide lines, report)."""
        self.task.write_text(_wb_task(
            "\n".join(f"| {n} | {cell} | 1.0 | ~0.3K | span list |"
                      for n, cell in enumerate(cells, 1)),
            SUBTOTAL), encoding="utf-8")
        lines = (self.project / "kit" / "guide.md").read_bytes().splitlines(keepends=True)
        return lines, self._run()

    def test_two_line_ranges_are_priced_on_both(self):
        lines, _report = self._price_guide_rows(
            "`kit/guide.md` lines 4-43 (first body) and lines 45-104 (second body)")
        both = tsw._fmt_kib(sum(map(len, lines[3:43] + lines[44:104])))
        self.assertEqual(self._row_cells(1)[2], both)
        self.assertNotEqual(both, tsw._fmt_kib(sum(map(len, lines[44:104]))))

    def test_line_range_list_is_priced_on_every_range(self):
        lines, _report = self._price_guide_rows("`kit/guide.md` lines 4-23, 45-84 and 140-169")
        spans = lines[3:23] + lines[44:84] + lines[139:169]
        self.assertEqual(self._row_cells(1)[2], tsw._fmt_kib(sum(map(len, spans))))

    def test_comma_list_without_a_space_is_not_one_large_number(self):
        # `23,100` has the shape of a thousands group, but a dash follows it.
        _lines, report = self._price_guide_rows("`kit/guide.md` lines 4-23,100-169")
        self.assertEqual(report["left"], [])
        self.assertIn("lines 4-23, 100-169 = 90 lines", report["spans"][0]["resolved"])

    def test_two_sections_are_priced_on_both(self):
        self._price_guide_rows("`kit/guide.md` §1 (first), §3 (third)",
                               "`kit/guide.md` — §1 (first), §3 (third)")
        path = self.project / "kit" / "guide.md"
        both = tsw._fmt_kib(tsw._section_span(path, "1", "1")[2]
                            + tsw._section_span(path, "3", "3")[2])
        self.assertEqual([self._row_cells(1)[2], self._row_cells(2)[2]], [both, both])

    def test_overlapping_ranges_are_priced_once(self):
        lines, _report = self._price_guide_rows("`kit/guide.md` lines 4-43 and 30-60")
        self.assertEqual(self._row_cells(1)[2], tsw._fmt_kib(sum(map(len, lines[3:60]))))

    def test_a_section_listed_with_its_subsection_is_priced_once(self):
        self._price_guide_rows("`kit/guide.md` §2, §2.1")
        path = self.project / "kit" / "guide.md"
        parent, sub = (tsw._section_span(path, key, key)[2] for key in ("2", "2.1"))
        self.assertEqual(self._row_cells(1)[2], tsw._fmt_kib(parent))
        self.assertNotEqual(tsw._fmt_kib(parent), tsw._fmt_kib(parent + sub))

    def test_overlapping_sections_past_the_last_line_are_reported(self):
        # A lone carriage return is a line break to the heading parser only.
        (self.project / "kit" / "cr.md").write_bytes(b"## 1. A\nx\ry\rz\rw\rv\n## 2. B\nbody\n")
        _lines, report = self._price_guide_rows("`kit/cr.md` §1, §1")
        self.assertEqual([item["reason"] for item in report["left"]],
                         ["span sections end past the last line of the file"])

    def test_prose_before_one_span_is_a_qualified_row(self):
        _lines, report = self._price_guide_rows("`kit/guide.md` — paged: lines 4-43",
                                                "`kit/guide.md` — paged: §1")
        self.assertEqual([item["reason"] for item in report["left"]],
                         ["qualified row (text after the path is not a span form)"] * 2)

    def test_span_list_with_other_text_is_left_and_reported(self):
        _lines, report = self._price_guide_rows("`kit/guide.md` — §1 D19 (x), §3 (y)",
                                                "`kit/guide.md` lines 4-43 and §3")
        self.assertEqual([item["reason"] for item in report["left"]],
                         ["qualified row (text between the spans is not a span list)"] * 2)
        for n in (1, 2):
            self.assertEqual(self._row_cells(n)[2:4], ["1.0", "~0.3K"])

    def test_span_list_range_out_of_range_is_reported(self):
        # The report names the authored range, even where a merge would hide it.
        _lines, report = self._price_guide_rows("`kit/guide.md` lines 4-43 and 300-310",
                                                "`kit/guide.md` lines 4-60 and 50-40",
                                                "`kit/guide.md` lines 4-43 and 30-900")
        self.assertEqual([item["reason"] for item in report["left"]],
                         ["span lines 300-310 out of range", "span lines 50-40 out of range",
                          "span lines 30-900 out of range"])
        for n in (1, 2, 3):
            self.assertEqual(self._row_cells(n)[2:4], ["1.0", "~0.3K"])

    def _price_part_rows(self, *rows):
        """Write a 45,000-byte `kit/part.md`, then price one task row per (cell, purpose)."""
        part = self.project / "kit" / "part.md"
        part.write_bytes(b"part body line\n" * 3000)
        self.task.write_text(_wb_task(
            "\n".join(f"| {n} | {cell} | 1.0 | ~0.3K | {purpose} |"
                      for n, (cell, purpose) in enumerate(rows, 1)),
            SUBTOTAL), encoding="utf-8")
        return part, self._run()

    def test_purpose_line_range_row_is_repriced_whole(self):
        part, _report = self._price_part_rows(("`kit/part.md`", "read lines 10-40 of the part"))
        self.assertEqual(self._row_cells(1)[2], tsw._fmt_kib(part.stat().st_size))

    def test_dash_separated_lines_span_is_priced(self):
        _part, report = self._price_part_rows(
            ("`kit/part.md` — lines 10-40", "span"),
            ("`kit/part.md` -- lines 10-40", "span"),
        )
        span = tsw._fmt_kib(31 * len(b"part body line\n"))
        self.assertEqual(self._row_cells(1)[2], span)
        self.assertEqual(self._row_cells(2)[2], span)
        self.assertEqual(sum("lines 10-40 = 31 lines" in s["resolved"] for s in report["spans"]), 2)

    def test_dash_separated_section_span_is_priced(self):
        _part, report = self._price_part_rows(("`kit/guide.md` — §2", "span"))
        data = (self.project / "kit" / "guide.md").read_bytes()
        section = data.index(b"## 3. Third") - data.index(b"## 2. Second")
        self.assertEqual(self._row_cells(1)[2], tsw._fmt_kib(section))
        self.assertTrue(any("§2 at :" in s["resolved"] for s in report["spans"]))

    def test_range_qualified_row_is_not_reported_missing(self):
        cells = (
            "`kit/part.md` (lines 10-40)",
            "`kit/part.md`:10-40",
            "`kit/part.md` L10-L40",
            "`kit/part.md`:L10-L40",
            "`kit/part.md`#L10-L40",
            "`kit/part.md`, lines 10-40",
            "`kit/part.md` - lines 10-40",
            "`kit/part.md` – §2",
        )
        _part, report = self._price_part_rows(*((cell, "narrower") for cell in cells))
        self.assertEqual([item["reason"] for item in report["left"]],
                         ["qualified row (text after the path is not a span form)"] * len(cells))
        for n in range(1, len(cells) + 1):
            self.assertEqual(self._row_cells(n)[2:4], ["1.0", "~0.3K"])

    def test_absent_spaced_path_is_not_read_as_a_qualified_shorter_file(self):
        (self.project / "kit" / "My").write_bytes(b"line\n" * 5)
        _part, report = self._price_part_rows(
            ("`kit/My Notes.md`", "absent, and `kit/My` exists"),
            ("`kit/My` (lines 1-2)", "a range on a file with no extension"),
        )
        self.assertEqual([item["reason"] for item in report["left"]],
                         ["missing", "qualified row (text after the path is not a span form)"])

    def test_range_qualifier_on_an_absent_file_still_reads_missing(self):
        _part, report = self._price_part_rows(
            ("`kit/absent.md` (lines 1-2)", "control"),
            ("`kit/absent.md` — lines 1-2", "control"),
        )
        self.assertEqual([item["reason"] for item in report["left"]], ["missing", "missing"])

    def test_table_without_kib_column_is_untouched(self):
        self.task.write_text(_wb_task(
            "| 1 | `kit/tool.py` | 300 | ~2K | legacy layout |", SUBTOTAL,
            columns=LEGACY_COLUMNS), encoding="utf-8")
        before = self.task.read_bytes()
        report = self._run()
        self.assertEqual(self.task.read_bytes(), before)
        self.assertIn("no File, KiB or ~Tokens column", report["left"][0]["reason"])

    # -- totals ----------------------------------------------------------
    def test_subtotal_header_orchestration_and_sprint_reroll(self):
        self._run()
        text = self.task.read_text(encoding="utf-8")
        reads = sum(tsw._parse_token_cell(self._row_cells(n)[3]) for n in range(1, 6))
        sub = next(ln for ln in text.splitlines() if ln.startswith("**Context subtotal:**"))
        self.assertIn(tsw._fmt_k(reads), sub)
        total = int((reads / 1000 + 8).quantize(tsw.Decimal("1"),
                                                 rounding=tsw.ROUND_HALF_UP))
        self.assertIn(f"**~{total}K total**", sub)
        self.assertIn(f"**Estimated Tokens:** ~{total}K", text)
        orch = (self.session / "DM-S01-01-Orchestration.md").read_text(encoding="utf-8")
        # Found by number and name, never by the ID a Depends On cell cites.
        self.assertIn(f"| 1 | Probe: price the kit files | Sonnet | ~{total}K |", orch)
        self.assertIn("| 2 | Other: read what Probe wrote | Sonnet | ~20K | 1; DM-S01-01-01 |",
                      orch)
        # The breakdown is re-rolled from the same addends as the sum.
        self.assertIn(f"**Total Estimated:** ~{total + 20}K tokens ({total} + 20)", orch)
        sprint = (self.sprint / "DM-S01-Sprint-Plan.md").read_text(encoding="utf-8")
        self.assertIn(f"| 1 | DM-S01-01 | Beta | Price the kit | ~{total + 20}K |", sprint)
        self.assertIn("| 2 | DM-S01-02 | Gamma | Use the prices | ~15K |", sprint)
        # The header equals the Sessions sum, as the template requires.
        self.assertIn(f"**Estimated Tokens:** ~{total + 35}K total across all sessions",
                      sprint)
        # The scoped session's Session Details cell and total move; the
        # other session's table, which cites DM-S01-01-01, does not.
        self.assertIn(f"| 1 | Probe: price the kit files | Sonnet | ~{total}K | - |", sprint)
        self.assertIn(f"**Total Estimated:** ~{total + 20}K tokens ({total} + 20)", sprint)
        self.assertNotIn("~30K tokens (10 + 20)", sprint)
        self.assertIn("| 1 | Use: apply the prices | Sonnet | ~15K | cross-session: DM-S01-01-01 |\n\n"
                      "**Total Estimated:** ~15K tokens", sprint)

    def test_session_details_without_the_id_leaves_the_sprint_plan(self):
        self._sprint_plan().write_text(SPRINT_PLAN.replace("Beta (DM-S01-01)", "Beta"),
                                       encoding="utf-8")
        before = self._sprint_plan().read_bytes()
        report = self._run()
        self.assertEqual(self._sprint_plan().read_bytes(), before)
        self.assertTrue(any(u["what"] == "Session Details" for u in report["unreadable"]))

    def _sprint_plan(self) -> Path:
        return self.sprint / "DM-S01-Sprint-Plan.md"

    def test_unreadable_subtotal_leaves_the_whole_task_file(self):
        # Known-good pair: the totals test above, where a template subtotal
        # lets the row cells move with it.
        odd = "**Context subtotal:** ~40.0K reads × 1.2 + ~5K output = **~53K total**"
        self.task.write_text(_wb_task(TASK_ROWS, odd), encoding="utf-8")
        before = self.task.read_bytes()
        report = self._run()
        # Known-bad before the fix: the row cells moved without their subtotal.
        self.assertEqual(self.task.read_bytes(), before)
        self.assertFalse(any(c["file"] == str(self.task) for c in report["changes"]))
        self.assertTrue(any("left as authored" in u["reason"] for u in report["unreadable"]))

    def test_unreadable_subtotal_is_reported_not_guessed(self):
        odd = "**Context subtotal:** ~40.0K reads × 1.2 + ~5K output = **~53K total**"
        self.task.write_text(_wb_task(TASK_ROWS, odd), encoding="utf-8")
        report = self._run()
        text = self.task.read_text(encoding="utf-8")
        self.assertIn(odd, text)
        self.assertIn("**Estimated Tokens:** ~10K", text)
        self.assertTrue(any(u["what"] == "Context subtotal" for u in report["unreadable"]))

    # -- idempotence and dry run ------------------------------------------
    def test_second_run_writes_nothing(self):
        first = self._run()
        self.assertGreater(len(first["changes"]), 0)
        snapshot = {p: p.read_bytes() for p in self.plan.rglob("*.md")}
        second = self._run()
        self.assertEqual(second["changes"], [])
        self.assertEqual(second["written"], [])
        self.assertEqual({p: p.read_bytes() for p in self.plan.rglob("*.md")}, snapshot)

    # -- the Measured footer ------------------------------------------------
    DAY_ONE = date(2026, 11, 18)
    DAY_TWO = date(2026, 12, 25)

    def _footers(self) -> list[str]:
        text = self.task.read_text(encoding="utf-8")
        return [ln for ln in text.splitlines() if ln.startswith("**Measured:**")]

    def _priced_ratios(self) -> str:
        """The ratio text the footer must carry: the distinct ratios of the priced rows."""
        cells = ("`kit/tool.py`", "`kit/guide.md`")
        ratios = {tsw.price_row(c, self.task, self.plan, self.project, "sonnet")["ratio"]
                  for c in cells}
        return " / ".join(f"{r:g}" for r in sorted(ratios))

    def test_footer_is_inserted_with_the_pinned_date_command_and_ratio(self):
        report = self._run(today=self.DAY_ONE)
        footers = self._footers()
        expected = ("**Measured:** 2026-11-18 by token_saver.py --scan --write-estimates"
                    f" · sonnet · {self._priced_ratios()} B/tok")
        self.assertEqual(footers, [expected])
        # The footer sits after a blank line, so a renderer does not read it as a table row.
        lines = self.task.read_text(encoding="utf-8").splitlines()
        at = lines.index(footers[0])
        self.assertEqual(lines[at - 1], "")
        self.assertTrue(lines[at - 2].startswith("| 5 |"))
        self.assertEqual(lines[at + 1], "")
        self.assertEqual([c["what"] for c in report["changes"]].count("Measured footer"), 1)

    def test_a_footer_already_present_is_replaced_never_duplicated(self):
        hand = "**Measured:** 2020-01-01 by hand · sonnet · 3 B/tok"
        self.task.write_text(_wb_task(TASK_ROWS + "\n\n" + hand, SUBTOTAL), encoding="utf-8")
        self._run(today=self.DAY_ONE)
        footers = self._footers()
        self.assertEqual(len(footers), 1)
        self.assertIn("2026-11-18 by token_saver.py --scan --write-estimates", footers[0])
        self.assertNotIn("by hand", self.task.read_text(encoding="utf-8"))

    def test_second_run_with_no_cell_change_keeps_the_date_and_the_bytes(self):
        self._run(today=self.DAY_ONE)
        snapshot = self.task.read_bytes()
        second = self._run(today=self.DAY_TWO)
        self.assertEqual(second["changes"], [])
        self.assertEqual(second["written"], [])
        self.assertEqual(self.task.read_bytes(), snapshot)
        self.assertIn("2026-11-18", self._footers()[0])

    def test_a_changed_source_file_refreshes_the_date(self):
        self._run(today=self.DAY_ONE)
        (self.project / "kit" / "tool.py").write_bytes(b"def f():\n    return 1\n" * 900)
        second = self._run(today=self.DAY_TWO)
        self.assertTrue(any(c["what"] == "row 1 KiB" for c in second["changes"]))
        self.assertIn("2026-12-25", self._footers()[0])
        self.assertEqual(len(self._footers()), 1)

    def test_dry_run_writes_nothing(self):
        snapshot = {p: p.read_bytes() for p in self.plan.rglob("*.md")}
        report = self._run(dry_run=True)
        self.assertGreater(len(report["changes"]), 0)
        self.assertEqual(report["written"], [])
        self.assertEqual({p: p.read_bytes() for p in self.plan.rglob("*.md")}, snapshot)

    def test_crlf_line_endings_survive(self):
        self.task.write_bytes(_wb_task(TASK_ROWS, SUBTOTAL).replace("\n", "\r\n")
                              .encode("utf-8"))
        self._run()
        data = self.task.read_bytes()
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))

    # -- the task file's own row --------------------------------------------
    SELF_CELL = "`DM-S01-01-01-Sonnet-Probe.md`"

    def _write_self_row_task(self) -> None:
        """A task whose rewrite shrinks it by more than 0.1 KiB, so the disk size is stale after pass one.

        The shrink is net of the `**Measured:**` footer the write adds (about 92 bytes).
        """
        junk = "9" * 100 + ".9"  # rows 1-3 are priced and lose this padding
        rows = TASK_ROWS.replace("| 9.9 |", f"| {junk} |")
        rows += f"\n| 6 | {self.SELF_CELL} | 0.1 | ~0.1K | this task file |"
        self.task.write_text(_wb_task(rows, SUBTOTAL), encoding="utf-8")

    def test_self_row_is_priced_from_the_final_bytes(self):
        self._write_self_row_task()
        disk_before = len(self.task.read_bytes())
        report = self._run()
        size = len(self.task.read_bytes())
        self.assertLess(size, disk_before - 102)  # the control: one pass over the disk size is stale
        cells = self._row_cells(6)
        self.assertEqual(cells[2].strip(), tsw._fmt_kib(size))
        tokens = tsw.estimate_tokens(size, "sonnet", tsw.content_class_for(self.task)[1])
        self.assertEqual(cells[3].strip(), tsw._fmt_k(tokens))
        # The subtotal and the header carry the self row's figure.
        text = self.task.read_text(encoding="utf-8")
        reads = sum(tsw._parse_token_cell(self._row_cells(n)[3]) for n in range(1, 7))
        sub = next(ln for ln in text.splitlines() if ln.startswith("**Context subtotal:**"))
        self.assertIn(tsw._fmt_k(reads), sub)
        total = int((reads / 1000 + 8).quantize(tsw.Decimal("1"), rounding=tsw.ROUND_HALF_UP))
        self.assertIn(f"**Estimated Tokens:** ~{total}K", text)
        # One record per changed cell: the value as read, then the value as written.
        kib = [c for c in report["changes"] if c["what"] == "row 6 KiB"]
        self.assertEqual([(c["old"], c["new"]) for c in kib], [("0.1", tsw._fmt_kib(size))])

    def test_second_run_over_a_self_row_writes_nothing(self):
        self._write_self_row_task()
        self._run()
        snapshot = self.task.read_bytes()
        second = self._run()
        self.assertEqual(second["changes"], [])
        self.assertEqual(second["written"], [])
        self.assertEqual(self.task.read_bytes(), snapshot)

    def test_self_row_in_a_crlf_file_counts_the_carriage_returns(self):
        self._write_self_row_task()
        self.task.write_bytes(self.task.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self._run()
        size = len(self.task.read_bytes())
        self.assertEqual(self._row_cells(6)[2].strip(), tsw._fmt_kib(size))

    def test_self_row_that_never_settles_leaves_the_task_as_authored(self):
        self._write_self_row_task()
        before = self.task.read_bytes()
        with mock.patch.object(tsw, "_SELF_ROW_PASSES", 1):
            report = self._run()  # the first pass moves the byte count, and no pass is left to settle it
        self.assertEqual(self.task.read_bytes(), before)
        self.assertEqual(report["written"], [])
        self.assertFalse(any(c["file"] == str(self.task) for c in report["changes"]))
        self.assertTrue(any(u["what"] == "task file size" for u in report["unreadable"]))

    def test_only_the_row_that_names_the_task_file_takes_its_in_memory_size(self):
        cell = "`kit/tool.py`"
        other = tsw.price_row(cell, self.task, self.plan, self.project, "sonnet", own_bytes=1)
        self.assertEqual(other["bytes"], (self.project / "kit" / "tool.py").stat().st_size)
        own = tsw.price_row(self.SELF_CELL, self.task, self.plan, self.project, "sonnet",
                            own_bytes=12345)
        self.assertEqual(own["bytes"], 12345)
        plain = tsw.price_row(self.SELF_CELL, self.task, self.plan, self.project, "sonnet")
        self.assertEqual(plain["bytes"], self.task.stat().st_size)


class TestWriteBackRealShapes(unittest.TestCase):
    """Review fixes: real Orchestration and Sprint Plan shapes, precision,
    breakdowns, atomic writes, footers, fences, --config, code-span pipes."""

    setUp = TestWriteEstimates.setUp
    _with_config = TestWriteEstimates._with_config
    _run = TestWriteEstimates._run
    _row_cells = TestWriteEstimates._row_cells
    _main = TestWriteEstimates._main

    def _orch(self) -> Path:
        return self.session / "DM-S01-01-Orchestration.md"

    def _sprint(self) -> Path:
        return self.sprint / "DM-S01-Sprint-Plan.md"

    def _snapshot(self) -> dict:
        return {p: p.read_bytes() for p in self.tmp.rglob("*") if p.is_file()}

    def _measured_rows(self) -> tuple[str, list]:
        """One whole-file row whose cells already equal the measurement."""
        price = tsw.price_row("`kit/tool.py`", self.task, self.plan, self.project, "sonnet")
        kib, tok = tsw._fmt_kib(price["bytes"]), tsw._fmt_k(price["tokens"])
        return f"| 1 | `kit/tool.py` | {kib} | {tok} | whole file |", [kib, tok]

    # -- finding 1: the task row is found by number and name ----------------
    def test_task_row_whose_name_differs_is_reported_and_orch_untouched(self):
        self._orch().write_text(ORCHESTRATION.replace("Probe: price", "Sample: price"),
                                encoding="utf-8")
        before = self._orch().read_bytes()
        report = self._run()
        self.assertEqual(self._orch().read_bytes(), before)
        self.assertTrue(any("does not name 'Probe'" in u["reason"]
                            for u in report["unreadable"]))

    def test_duplicate_task_number_is_reported_not_guessed(self):
        self._orch().write_text(ORCHESTRATION.replace("| 2 | Other", "| 1 | Other"),
                                encoding="utf-8")
        before = self._orch().read_bytes()
        report = self._run()
        self.assertEqual(self._orch().read_bytes(), before)
        self.assertTrue(any(u["reason"] == "2 task rows numbered 1"
                            for u in report["unreadable"]))

    # -- finding 2: the Sessions row is matched by the whole-cell ID --------
    def test_sessions_row_without_the_id_cell_is_reported(self):
        self._sprint().write_text(SPRINT_PLAN.replace("| DM-S01-01 | Beta", "| - | Beta"),
                                  encoding="utf-8")
        before = self._sprint().read_bytes()
        report = self._run()
        self.assertEqual(self._sprint().read_bytes(), before)
        self.assertTrue(any(u["reason"] == "0 Sessions rows hold the ID"
                            for u in report["unreadable"]))

    # -- finding 3: authored precision; a correct plan writes nothing -------
    def test_correct_plan_at_tenth_k_precision_writes_nothing(self):
        row, (_kib, tok) = self._measured_rows()
        reads = tsw._parse_token_cell(tok) / 1000
        total = reads + tsw.Decimal("4.5")
        sub = (f"**Context subtotal:** ~{reads}K (reads: {reads}) + ~4.5K (output)"
               f" = **~{total}K total**")
        ratio = tsw.price_row("`kit/tool.py`", self.task, self.plan, self.project,
                              "sonnet")["ratio"]
        footer = (f"**Measured:** 2020-01-01 by {tsw._FOOTER_COMMAND} · sonnet · {ratio:g} B/tok")
        self.task.write_text(_wb_task(row + "\n\n" + footer, sub, estimated=f"~{total}K"),
                             encoding="utf-8")
        self._orch().write_text(ORCHESTRATION.replace("~10K | cross", f"~{total}K | cross")
                                .replace("~30K tokens (10 + 20)",
                                         f"~{total + 20}K tokens ({total} + 20)"),
                                encoding="utf-8")
        self._sprint().write_text(
            SPRINT_PLAN.replace("Price the kit | ~30K", f"Price the kit | ~{total + 20}K")
            .replace("~45K total", f"~{total + 35}K total")
            .replace("files | Sonnet | ~10K | - |", f"files | Sonnet | ~{total}K | - |")
            .replace("~30K tokens (10 + 20)", f"~{total + 20}K tokens ({total} + 20)"),
            encoding="utf-8")
        before = self._snapshot()
        report = self._run()
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["unreadable"], [])
        self.assertEqual(self._snapshot(), before)

    def test_whole_k_total_stays_whole_k(self):
        line = "**Context subtotal:** ~1.5K + ~4K (output) = **~6K total**"
        new, reads_text, total_text = tsw._reroll_subtotal(
            line, tsw.Decimal(1500), [tsw.Decimal("1.5")])
        self.assertEqual((reads_text, total_text), ("~1.5K", "~6K"))
        self.assertEqual(new, line)
        tenth = "**Context subtotal:** ~1.5K + ~4K (output) = **~5.5K total**"
        self.assertEqual(tsw._reroll_subtotal(tenth, tsw.Decimal(1500),
                                              [tsw.Decimal("1.5")])[2], "~5.5K")

    # -- finding 4: a breakdown is re-rolled with its sum, or reported ------
    def test_reads_breakdown_is_rerolled_with_its_sum(self):
        sub = ("**Context subtotal:** ~49.5K (reads: 9.9 + 9.9 + 9.9 + 0.2 + 0.4)"
               " + ~5K (output) = **~55K total**")
        self.task.write_text(_wb_task(TASK_ROWS, sub), encoding="utf-8")
        self._run()
        line = next(ln for ln in self.task.read_text(encoding="utf-8").splitlines()
                    if ln.startswith("**Context subtotal:**"))
        addends = [tsw.Decimal(x) for x in
                   line.split("(reads: ")[1].split(")")[0].split(" + ")]
        expected = [tsw._parse_token_cell(self._row_cells(n)[3]) / 1000 for n in range(1, 6)]
        self.assertEqual(addends, expected)
        self.assertIn(tsw._fmt_k(sum(expected) * 1000), line)

    def test_breakdown_that_does_not_match_the_rows_is_left_and_reported(self):
        sub = ("**Context subtotal:** ~19.8K (reads: 9.9 + 9.9) + ~5K (output)"
               " = **~25K total**")
        self.task.write_text(_wb_task(TASK_ROWS, sub), encoding="utf-8")
        report = self._run()
        self.assertIn(sub, self.task.read_text(encoding="utf-8"))
        self.assertTrue(any("breakdown" in u["reason"] for u in report["unreadable"]))

    def test_orchestration_breakdown_mismatch_leaves_the_file(self):
        self._orch().write_text(ORCHESTRATION.replace("(10 + 20)", "(5 + 5 + 20)"),
                                encoding="utf-8")
        before = self._orch().read_bytes()
        report = self._run()
        self.assertEqual(self._orch().read_bytes(), before)
        self.assertTrue(any(u["what"] == "Total Estimated" and "breakdown" in u["reason"]
                            for u in report["unreadable"]))

    # -- finding 5: all-or-nothing writes, one decoding policy --------------
    def test_failed_temp_write_replaces_no_file(self):
        sim = self.enterContext(simulated_errors())
        before = self._snapshot()
        real, calls = tsw.tempfile.mkstemp, []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise sim.error(OSError("disk full"))
            return real(*args, **kwargs)

        tsw.tempfile.mkstemp = flaky
        self.addCleanup(setattr, tsw.tempfile, "mkstemp", real)
        report = self._run()
        self.assertEqual(report["written"], [])
        self.assertTrue(report["errors"])
        self.assertEqual(self._snapshot(), before)  # no file changed, no temp left

    def test_undecodable_orchestration_is_reported_not_a_traceback(self):
        self._orch().write_bytes(ORCHESTRATION.encode("utf-8") + b"\xff\xfe cp1252\n")
        before = self._snapshot()
        code, out, _err = self._main("--write-estimates", "--task", str(self.task))
        self.assertEqual(code, 3)
        self.assertIn("not UTF-8", out)
        self.assertEqual(self._snapshot(), before)

    def test_undecodable_task_is_a_usage_error(self):
        self.task.write_bytes(_wb_task(TASK_ROWS, SUBTOTAL).encode("utf-8") + b"\x81")
        code, _out, err = self._main("--write-estimates", "--task", str(self.task))
        self.assertEqual(code, 2)
        self.assertIn("not UTF-8", err)

    # -- finding 6: only numbered task rows are summed; bold parses ---------
    def test_footer_row_is_not_summed_and_bold_cell_parses(self):
        self._orch().write_text(
            ORCHESTRATION.replace("| ~20K | 1;", "| **~20K** | 1;")
            .replace("DM-S01-01-01 |\n\n", "DM-S01-01-01 |\n| | **Total** | | **~30K** | |\n\n"),
            encoding="utf-8")
        report = self._run()
        orch = self._orch().read_text(encoding="utf-8")
        cells = next(tss.split_row_cells(ln) for ln in orch.splitlines()
                     if ln.startswith("| 1 | Probe"))
        total = tsw._parse_token_cell(cells[3]) / 1000
        self.assertIn(f"**Total Estimated:** ~{total + 20}K tokens", orch)
        self.assertFalse(any(u["file"].endswith("Orchestration.md")
                             for u in report["unreadable"]))

    def test_unparseable_task_cell_is_reported(self):
        self._orch().write_text(ORCHESTRATION.replace("| ~20K | 1;", "| TBD | 1;"),
                                encoding="utf-8")
        before = self._orch().read_bytes()
        report = self._run()
        self.assertEqual(self._orch().read_bytes(), before)
        self.assertTrue(any(u["reason"] == "a task-list cell has no figure"
                            for u in report["unreadable"]))

    # -- fences: the span follows the citation checker's fence rule ---------
    # `markdown_parser.extract_headings` toggles a fence on any line that
    # starts with three backticks, whatever its length or info string. The
    # span adopts that rule so it and the citation checker agree on every
    # anchor; the earlier length-aware rule is retired with its tokenizer.
    def test_span_fence_rule_matches_the_citation_checker(self):
        import markdown_parser as mp
        doc = self.project / "kit" / "fenced.md"
        doc.write_text(
            "## 2. Two\nbody\n````markdown\n```python\n## 3. Inner\n```\n````\n"
            "tail\n## 4. Real\nfour\n", encoding="utf-8")
        index = mp.numbered_heading_index(mp.extract_headings(doc.read_text(encoding="utf-8")))
        for key in ("2", "3", "4"):
            found = tsw._section_span(doc, key, key)
            self.assertEqual(found[0], index[key][0].line, key)

    def test_heading_inside_a_plain_fence_is_not_a_heading(self):
        doc = self.project / "kit" / "fenced2.md"
        doc.write_text("## 1. One\n```text\n## 2. Fake\n```\n## 2. Real\nx\n",
                       encoding="utf-8")
        self.assertEqual(tsw._section_span(doc, "2", "2")[0], 5)

    # -- spans resolve through the parser's numbered index -----------------
    def test_shallowest_numbered_heading_wins(self):
        doc = self.project / "kit" / "nums.md"
        doc.write_text("## 1. One\n### 2 Notes\nn\n## 2. Body\nb\n## 3. Three\n",
                       encoding="utf-8")
        self.assertEqual(tsw._section_span(doc, "2", "2")[:2], (4, 5))
        doc.write_text("## 1. One\n### 2 Notes\nn\n## 3. Three\n", encoding="utf-8")
        self.assertEqual(tsw._section_span(doc, "2", "2")[:2], (2, 3))

    def test_two_headings_at_one_level_are_reported_not_guessed(self):
        doc = self.project / "kit" / "dup.md"
        doc.write_text("## 2. First\na\n## 2. Second\nb\n", encoding="utf-8")
        self.assertEqual(tsw._section_span(doc, "2", "2"), "§2 names 2 headings")

    def test_step_heading_needs_a_step_citation(self):
        doc = self.project / "kit" / "steps.md"
        doc.write_text("## Step 5: Do it\nx\n## Step 6 — Then\ny\n## 1.Introduction\nz\n",
                       encoding="utf-8")
        self.assertEqual(tsw._section_span(doc, "5", "5"), "§5 heading not found")
        self.assertEqual(tsw._section_span(doc, "Step 5", "Step 5")[:2], (1, 2))
        self.assertEqual(tsw._section_span(doc, "Step 6", "Step 6")[:2], (3, 4))
        # The parser reads `1.Introduction` as number 1, title Introduction.
        self.assertEqual(tsw._section_span(doc, "1", "1")[:2], (5, 6))
        m = tsw._SECTION_SPAN_RE.match("doc.md § Step 5–§ Step 6 (two steps)")
        self.assertEqual((m.group("x"), m.group("y")), ("Step 5", "Step 6"))

    def test_span_file_is_read_once_per_run(self):
        calls = []
        real = tsw.extract_headings

        def counting(text):
            calls.append(1)
            return real(text)

        tsw.extract_headings = counting
        self.addCleanup(setattr, tsw, "extract_headings", real)
        rows = ("| 1 | `kit/guide.md` §1 | 1 | ~1K | a |\n"
                "| 2 | `kit/guide.md` §2 | 1 | ~1K | b |\n"
                "| 3 | `kit/guide.md` §3 | 1 | ~1K | c |")
        self.task.write_text(_wb_task(rows, SUBTOTAL), encoding="utf-8")
        report = self._run(dry_run=True)
        self.assertEqual(len(report["spans"]), 3)
        self.assertEqual(len(calls), 1)
        # Each fresh run reads it again: the cache lives for one run only.
        self._run(dry_run=True)
        self.assertEqual(len(calls), 2)

    # -- atomic commit: a failed replace restores every replaced file -------
    def test_failed_second_replace_restores_every_file(self):
        sim = self.enterContext(simulated_errors())
        before = self._snapshot()
        real, calls = tsw.os.replace, []

        def flaky(src, dst):
            calls.append(dst)
            if len(calls) == 2:
                raise sim.error(OSError("locked"))
            return real(src, dst)

        tsw.os.replace = flaky
        self.addCleanup(setattr, tsw.os, "replace", real)
        code, out, _err = self._main("--write-estimates", "--task", str(self.task))
        self.assertEqual(code, 3)
        self.assertIn(f"ERROR: {calls[1]}: replace failed: locked", out)
        self.assertIn("Files written: 0", out)
        self.assertEqual(self._snapshot(), before)  # restored, and no temp or backup left

    # -- read errors are reported, never a traceback -------------------------
    def test_row_read_error_is_reported_and_the_row_left(self):
        sim = self.enterContext(simulated_errors())
        real = tsw.os.path.getsize

        def broken(path):
            raise sim.error(PermissionError(13, "denied", str(path)))

        tsw.os.path.getsize = broken
        self.addCleanup(setattr, tsw.os.path, "getsize", real)
        code, out, _err = self._main("--write-estimates", "--dry-run", "--task", str(self.task))
        self.assertEqual(code, 0)
        self.assertIn("read error:", out)
        self.assertNotIn("row 1 KiB", out)

    def test_unreadable_orchestration_is_exit_3_not_a_traceback(self):
        self._orch().unlink()
        (self.session / "DM-S01-01-Orchestration.md").mkdir()
        before = self._snapshot()
        code, out, _err = self._main("--write-estimates", "--task", str(self.task))
        self.assertEqual(code, 3)
        self.assertIn("ERROR:", out)
        self.assertEqual(self._snapshot(), before)

    # -- Task ID decoration and breakdown precision --------------------------
    def test_decorated_task_id_is_stripped(self):
        for raw in ("`DM-S01-01-01`", "**DM-S01-01-01**", "(DM-S01-01-01).", "DM-S01-01-01"):
            self.assertEqual(tsw._task_id([f"**Task ID:** {raw}"], self.task), "DM-S01-01-01")
        self.task.write_text(_wb_task(TASK_ROWS, SUBTOTAL, task_id="`DM-S01-01-01`"),
                             encoding="utf-8")
        report = self._run()
        self.assertFalse(report["unreadable"], report["unreadable"])
        self.assertTrue(any(c["what"] == "Session Task List DM-S01-01-01"
                            for c in report["changes"]))

    def test_task_id_without_a_number_is_still_reported(self):
        self.task.write_text(_wb_task(TASK_ROWS, SUBTOTAL, task_id="`DM`"), encoding="utf-8")
        report = self._run()
        self.assertTrue(any("no trailing -NN" in u["reason"] for u in report["unreadable"]))

    def test_breakdown_addends_keep_tenth_k(self):
        line = "x ~13.4K (reads: 9 + 3)"
        values = [tsw._parse_token_cell(c) / 1000 for c in ("~10.0K", "~3.4K")]
        self.assertEqual(tsw._reroll_breakdown(line, 8, values), "x ~13.4K (reads: 10.0 + 3.4)")
        whole = [tsw._parse_token_cell(c) / 1000 for c in ("~20K", "~3K")]
        self.assertEqual(tsw._reroll_breakdown(line, 8, whole), "x ~13.4K (reads: 20 + 3)")

    # -- finding 8: --config is passed to load_config -----------------------
    def test_config_flag_sets_the_project_root(self):
        cfg = self.project / "planwise" / "config.yaml"
        cfg.parent.mkdir(exist_ok=True)
        cfg.write_text("project:\n  name: Demo\n", encoding="utf-8")
        self.task.write_text(_wb_task("| 1 | `{project_root}/kit/tool.py` | 9.9 | ~9.9K | x |",
                                      SUBTOTAL), encoding="utf-8")
        code, out, _err = self._main("--write-estimates", "--dry-run", "--config", str(cfg),
                                     "--task", str(self.task))
        self.assertEqual(code, 0)
        self.assertIn("row 1 KiB: 9.9 ->", out)

    def test_config_for_another_root_leaves_the_placeholder_row_missing(self):
        cfg = self.tmp / "elsewhere" / "planwise" / "config.yaml"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("project:\n  name: Other\n", encoding="utf-8")
        self.task.write_text(_wb_task("| 1 | `{project_root}/kit/tool.py` | 9.9 | ~9.9K | x |",
                                      SUBTOTAL), encoding="utf-8")
        code, out, _err = self._main("--write-estimates", "--dry-run", "--config", str(cfg),
                                     "--task", str(self.task))
        self.assertEqual(code, 0)
        self.assertNotIn("row 1 KiB", out)
        self.assertIn("missing", out)

    def test_missing_config_file_is_a_usage_error(self):
        code, _out, err = self._main("--write-estimates", "--config",
                                     str(self.tmp / "none.yaml"), "--task", str(self.task))
        self.assertEqual(code, 2)
        self.assertIn("--config", err)

    # -- finding 9: a code span holding a pipe parses ------------------------
    def test_code_span_pipe_row_keeps_the_reroll(self):
        row, (kib, tok) = self._measured_rows()
        rows = (row.replace("| 1 |", "| `P|1` |") + "\n"
                "| 2 | `grep -c x | wc -l` output | 0.1 | ~0.1K | count |")
        self.task.write_text(_wb_task(rows.replace(kib, "9.9", 1), SUBTOTAL),
                             encoding="utf-8")
        report = self._run()
        text = self.task.read_text(encoding="utf-8")
        self.assertIn(f"| `P|1` | `kit/tool.py` | {kib} | {tok} | whole file |", text)
        self.assertIn("| 2 | `grep -c x | wc -l` output | 0.1 | ~0.1K | count |", text)
        self.assertFalse(any(u["what"] == "Context subtotal" for u in report["unreadable"]))

    def test_unbalanced_pipe_row_still_stops_the_reroll(self):
        rows = "| 1 | grep x | wc -l output | 0.1 | ~0.1K | count |"
        self.task.write_text(_wb_task(rows, SUBTOTAL), encoding="utf-8")
        report = self._run()
        self.assertTrue(any(item["reason"] == "cell count differs from the header"
                            for item in report["left"]))
        self.assertIn(SUBTOTAL, self.task.read_text(encoding="utf-8"))

    # -- finding 10: words are counted before root substitution -------------
    def test_root_with_a_space_keeps_a_single_token_missing(self):
        root = Path(tempfile.gettempdir()) / "Some User" / "proj"
        self.assertEqual(
            tss.unresolved_reason("`{project_root}/src/output_writer.py`", root), "missing")
        self.assertEqual(
            tss.unresolved_reason("`{project_root}/the full output`", root),
            "not a path (prose or command output)")


class TestPlannedTasksAreNeverLeftOut(unittest.TestCase):
    """A plan of version 2: beside its task files stand the fields copies."""

    def setUp(self):
        from test_render_rows import INDEX, PARSE, Sample
        from test_token_saver_typed import Stand
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.stand = Stand(Sample(root))
        self.parse, self.index = (self.stand.plan / rel for rel in (PARSE, INDEX))
        self.tasks = {task["task"] for task in self.stand.scan()["tasks"]}
        self.assertEqual(len(self.tasks), 3)

    def cut(self, *starts):
        text = self.parse.read_text(encoding="utf-8")
        lines = [line for line in text.split("\n") if not line.startswith(starts)]
        self.parse.write_text("\n".join(lines), encoding="utf-8", newline="\n")

    def main(self):
        config = self.stand.root / "planwise/config.yaml"
        text = config.read_text(encoding="utf-8")
        if "token_saver: true" not in text:
            self.assertNotIn("context:", text)
            config.write_text(f"{text.rstrip()}\ncontext:\n  token_saver: true\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = tss.main(["--scan", "--plan", str(self.stand.plan), "--config", str(self.stand.root / "planwise/config.yaml")])
        return code, out.getvalue()

    def test_a_task_without_its_agent_line_is_scanned_and_told(self):
        self.cut("**Agent:**")
        result = self.stand.scan()
        self.assertEqual({task["task"] for task in result["tasks"]}, self.tasks)
        [name] = result["incomplete_tasks"]
        self.assertTrue(name.endswith(self.parse.name))
        self.assertNotIn("lost_tasks", result)
        report = tss.format_report(result)
        self.assertIn("without a readable `**Agent:**` line", report)
        self.assertIn(f"\n  - {name}", report)

    def test_both_callers_have_one_answer(self):
        import token_saver_derived as tsd
        self.cut("**Agent:**")
        found = {path for path in tss.find_task_files(self.stand.plan) if path.parent == self.parse.parent}
        self.assertEqual(found, {path for path, _text in tsd._surface_tasks(tsw._Buffers(), self.parse.parent)})
        self.assertIn(self.parse, found)

    def test_a_planned_task_without_a_file_is_told_and_fails_the_scan(self):
        self.assertNotIn("Planned tasks that this scan", self.main()[1])
        self.parse.unlink()
        code, out = self.main()
        self.assertEqual(code, 1)
        self.assertIn("the fields copy plans the task 01, and no task file of this number", out)
        self.assertNotIn("the task 02", out)

    def test_a_session_without_a_fields_copy_keeps_its_result(self):
        self.stand.drop_copies()
        self.cut("**Agent:**")
        result = self.stand.scan()
        self.assertEqual(len(result["tasks"]), 2)
        self.assertFalse({"incomplete_tasks", "lost_tasks"} & set(result))

    def test_a_copy_that_nobody_can_read_is_told_once(self):
        copy = next(self.stand.plan.rglob("QZX-S01-01-Fields.json"))
        copy.write_text("{", encoding="utf-8")
        result = self.stand.scan()
        self.assertEqual((len(result["unreadable_copies"]), "lost_tasks" in result), (1, False))
        self.parse.unlink()
        self.index.unlink()
        self.assertTrue(self.stand.scan().get("lost_tasks") or self.stand.scan().get("unreadable_copies"))


if __name__ == "__main__":
    unittest.main()
