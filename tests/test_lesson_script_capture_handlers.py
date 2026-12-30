"""Text pins for the session-script capture sentences of the handlers and references.

Each pin holds one assertion in its own subTest. It slices the file by its
headings first, so a later edit that drops a capture site, or moves it out of
its step, fails here.

Run with:  python -m pytest tests/test_lesson_script_capture_handlers.py -q
"""

import re
import unittest
from pathlib import Path

_PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"

LESSONS = "handlers/lessons.md"
AUTO_RUN_PART = "handlers/run-Part-2-AutoRun.md"
CLOSE_PART = "handlers/backlog-Part-5-CloseAndFollowUp.md"
LOOP_PART = "handlers/backlog-Part-2-LoopMode.md"
HARVEST = "handlers/harvest.md"
AUTO_RUN = "references/auto-run.md"
POLICY = "references/auto-mode-policy.md"
PROTOCOL = "references/session-execution-protocol.md"
PROMOTE_BATCH = "references/lessons-promote-batch-workflow-Part-2-DraftAndWrite.md"
PROMOTE_SCOPE = "references/lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md"
CURATE = "references/lessons-curate-workflow.md"

CAPTURE_STEP_HEADING = "### Step 1a: Session scripts"
RUN_PARAGRAPH_LEAD = "**Session scripts first.**"
POLICY_ROW_NAME = "Session-script capture"

_RUN_STEP_RE = re.compile(r"^### Step 4\.2: Lesson Capture", re.MULTILINE)


def _span_between(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start)
    return text[start:end]


def _read(relative: str) -> str:
    return (_PLUGIN / relative).read_text(encoding="utf-8-sig")


def _span(relative: str, start_marker: str, end_marker: str) -> str:
    return _span_between(_read(relative), start_marker, end_marker)


def _capture_step() -> str:
    return _span(LESSONS, CAPTURE_STEP_HEADING, "### Step 2: Draft")


def _first_cell(row: str) -> str:
    return row.split("|")[1].strip()


def _table_rows(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("|")]


class _PinCase(unittest.TestCase):
    """Assertions that carry the pin id and never print a whole file."""

    def assert_names(self, pin: str, span: str, needle: str) -> None:
        self.assertTrue(needle in span, f"pin {pin}: missing {needle!r}")

    def assert_order(self, pin: str, span: str, *needles: str) -> None:
        positions = [span.find(needle) for needle in needles]
        self.assertTrue(
            -1 not in positions and positions == sorted(positions),
            f"pin {pin}: expected in this order {needles!r}, found at {positions}",
        )

    def only(self, pin: str, hits: list[str], what: str) -> str:
        self.assertEqual(len(hits), 1, f"pin {pin}: {len(hits)} hits for {what}")
        return hits[0]

    def policy_row(self, pin: str) -> str:
        hits = [
            row for row in _table_rows(_read(POLICY))
            if _first_cell(row).startswith(POLICY_ROW_NAME)
        ]
        return self.only(pin, hits, f"a row starting {POLICY_ROW_NAME!r}")

    def run_handler(self, pin: str) -> str:
        hits = []
        for path in sorted((_PLUGIN / "handlers").glob("run*.md")):
            if _RUN_STEP_RE.search(path.read_text(encoding="utf-8-sig")):
                hits.append(f"handlers/{path.name}")
        self.assertEqual(len(hits), 1, f"pin {pin}: run handler hits {hits}")
        return _read(hits[0])

    def run_lesson_step(self, pin: str) -> str:
        text = self.run_handler(pin)
        start = _RUN_STEP_RE.search(text).start()
        end = text.index("\n### Step 4.", start)
        return text[start:end]


class TestLessonsHandler(_PinCase):
    def test_capture_step_sits_between_identify_and_draft(self):
        with self.subTest(pin="1"):
            self.assert_order(
                "1", _read(LESSONS),
                "### Step 1: Identify", CAPTURE_STEP_HEADING, "### Step 2: Draft",
            )

    def test_capture_step_names_its_contract(self):
        needles = {
            "2": "session_scripts.py",
            "3": "THROWAWAY",
            "4": "REUSABLE",
            "5": "FEATURE-CANDIDATE",
            "6": "Attached",
            "7": "AUTO-MODE: convenience",
            "36": "go from Step 2 to Step 4",
        }
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                self.assert_names(pin, _capture_step(), needle)

    def test_capture_step_cites_the_policy_row(self):
        with self.subTest(pin="8"):
            cell = _first_cell(self.policy_row("8"))
            self.assert_names("8", _capture_step(), cell)

    def test_draft_step_names_the_scripts_key(self):
        with self.subTest(pin="9"):
            span = _span(LESSONS, "### Step 2: Draft", "### Step 3: Approve")
            self.assert_names("9", span, "# scripts:")

    def test_write_step_attaches_and_checks(self):
        needles = {"10": "lesson_scripts.py", "11": "--attach", "12": "--check"}
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                span = _span(LESSONS, "### Step 4: Write", "### Step 5: Skip")
                self.assert_names(pin, span, needle)

    def test_promotion_detaches(self):
        with self.subTest(pin="13"):
            span = _span(LESSONS, "### Stage 5: Update Frontmatter", "### Stage 6: Archive")
            self.assert_names("13", span, "--detach")

    def test_archive_leaves_the_scripts_folder(self):
        with self.subTest(pin="14"):
            span = _span(LESSONS, "### Stage 6: Archive", "### Stage 7: Log")
            self.assert_names("14", span, "does not move")


class TestRunHandler(_PinCase):
    def test_lesson_capture_step_takes_scripts_first(self):
        needles = {
            "15": RUN_PARAGRAPH_LEAD,
            "16": "Step 1a",
            "17": "Session scripts (unclassified)",
            "37": "only when no script lesson was captured",
        }
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                self.assert_names(pin, self.run_lesson_step(pin), needle)
        with self.subTest(pin="18"):
            self.assert_order(
                "18", self.run_lesson_step("18"), RUN_PARAGRAPH_LEAD, "Ask the user:",
            )

    def test_commit_step_includes_the_script_folders(self):
        with self.subTest(pin="19"):
            span = _span_between(
                self.run_handler("19"), "### Step 4.5: Git Commit", "### Step 4.6",
            )
            self.assert_names("19", span, "Scripts/LL-*/")


class TestAutoRun(_PinCase):
    def _site_row(self, pin: str) -> str:
        span = _span(AUTO_RUN_PART, "## Question and Stop Sites", "## Capture")
        hits = [
            row for row in _table_rows(span)
            if _first_cell(row) == "Step 4.2 session scripts"
        ]
        return self.only(pin, hits, "the session scripts site row")

    def test_sites_table_has_the_session_scripts_row(self):
        with self.subTest(pin="20"):
            self._site_row("20")
        with self.subTest(pin="21"):
            self.assert_names("21", self._site_row("21"), "file nothing")

    def test_advisory_question_covers_classification(self):
        with self.subTest(pin="22"):
            span = _span(AUTO_RUN, "## Dispositions", "## Candidate Block")
            hits = [
                row for row in _table_rows(span)
                if _first_cell(row) == "Advisory question"
            ]
            row = self.only("22", hits, "the Advisory question row")
            self.assert_names("22", row, "session-script classification")


class TestBacklogHandler(_PinCase):
    def test_grep_step_adds_a_script_candidate(self):
        needles = {"23": "Investigate reuse or generalization", "24": "Step 1a"}
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                span = _span(CLOSE_PART, "### Step 7.1", "### Step 7.2")
                self.assert_names(pin, span, needle)

    def test_filing_step_captures_the_lesson_into_its_item(self):
        needles = {"25": "Scripts/", "26": "section 6.5"}
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                span = _span(CLOSE_PART, "### Step 7.3", "### Step 7.4")
                self.assert_names(pin, span, needle)

    def test_loop_mode_records_the_script_lesson(self):
        with self.subTest(pin="27"):
            span = _span(LOOP_PART, "### Phase 8 in loop mode", "## The three questions")
            self.assert_names("27", span, "script lesson")


class TestReferences(_PinCase):
    def test_policy_row_states_the_default(self):
        needles = {"28": "auto_capture_scripts", "29": "never files a backlog item"}
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                self.assert_names(pin, self.policy_row(pin), needle)

    def test_protocol_enumerates_scripts_before_the_question(self):
        with self.subTest(pin="30"):
            span = _span(
                PROTOCOL,
                "### Session-End Lesson Capture",
                "### Post-Session Artifact Completeness",
            )
            self.assert_order("30", span, "Step 1a", "Were any lessons learned")

    def test_promote_batch_leaves_the_scripts_folder(self):
        with self.subTest(pin="31"):
            span = _span(PROMOTE_BATCH, "### 6.5", "## 7.")
            self.assert_names("31", span, "Scripts/LL-{NNN}/")

    def test_curate_detaches_on_landing_and_supersede(self):
        spans = {"32": ("### 4.3", "### 4.4"), "33": ("### 4.6", "## 5.")}
        for pin, (start, end) in spans.items():
            with self.subTest(pin=pin):
                self.assert_names(pin, _span(CURATE, start, end), "--detach")


class TestHarvestHandler(_PinCase):
    def test_land_stage_detaches_and_lists_the_write(self):
        bullets = {
            "34": ("- **Action:**", "--detach"),
            "35": ("- **Writes:**", "Scripts/LL-{NNN}/"),
        }
        for pin, (label, needle) in bullets.items():
            with self.subTest(pin=pin):
                span = _span(HARVEST, "#### Stage 4: Land", "### Step 5: Failure Classification")
                hits = [line for line in span.splitlines() if line.startswith(label)]
                self.assert_names(pin, self.only(pin, hits, label), needle)


class TestUnattendedCapture(_PinCase):
    """Sentences that bound what a run with no person captures and deletes."""

    def test_capture_step_guards_credentials_and_loops(self):
        needles = {"38": "`secret`", "39": "in a backlog loop"}
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                self.assert_names(pin, _capture_step(), needle)

    def test_promotion_confirms_the_destination(self):
        with self.subTest(pin="40"):
            span = _span(LESSONS, "### Stage 3: Confirm", "### Stage 4: Generate")
            self.assert_names("40", span, "exists at its destination")

    def test_policy_row_bounds_the_unattended_capture(self):
        needles = {"41": "from a scratch folder", "42": "`secret`"}
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                self.assert_names(pin, self.policy_row(pin), needle)

    def test_grep_step_states_the_loop_rule_and_the_outcome(self):
        needles = {"43": "In loop mode", "44": "a decision, carried out"}
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                span = _span(CLOSE_PART, "### Step 7.1", "### Step 7.2")
                self.assert_names(pin, span, needle)

    def test_discard_option_flips_the_status_before_the_delete(self):
        with self.subTest(pin="64"):
            span = _span(CLOSE_PART, "### Step 7.1", "### Step 7.2")
            hits = [line for line in span.splitlines() if line.startswith("- Acceptance criteria:")]
            row = self.only("64", hits, "the Acceptance criteria bullet")
            self.assert_order(
                "64", row, "or discard it", "flip_lesson_status.py", ": discarded",
                "when the flip exits 0", "generate_lessons_index.py", "--detach --discard",
            )

    def test_loop_mode_table_has_the_session_scripts_row(self):
        with self.subTest(pin="45"):
            span = _span(LOOP_PART, "## No questions after setup", "\n## Open Questions")
            hits = [
                row for row in _table_rows(span)
                if _first_cell(row) == "Phase 7 session scripts"
            ]
            row = self.only("45", hits, "the session scripts decision row")
            self.assert_names("45", row, "file nothing")

    def test_loop_mode_records_a_lone_script_lesson(self):
        with self.subTest(pin="46"):
            span = _span(LOOP_PART, "### Phase 8 in loop mode", "## The three questions")
            self.assert_names("46", span, "captured no script lesson")

    def test_curate_states_the_delete_conditions(self):
        spans = {
            "47": ("### 4.2", "### 4.3", "exists at its destination"),
            "48": ("### 4.6", "## 5.", "whose status is now `superseded`"),
        }
        for pin, (start, end, needle) in spans.items():
            with self.subTest(pin=pin):
                self.assert_names(pin, _span(CURATE, start, end), needle)

    def test_land_stage_confirms_the_destination(self):
        with self.subTest(pin="49"):
            span = _span(HARVEST, "#### Stage 4: Land", "### Step 5: Failure Classification")
            hits = [line for line in span.splitlines() if line.startswith("- **Action:**")]
            row = self.only("49", hits, "the Action bullet")
            self.assert_names("49", row, "exists at its destination")


class TestCaptureRecordKeeping(_PinCase):
    """Sentences that keep a new lesson committed and a kept script reachable."""

    def test_commit_step_includes_the_lessons_index(self):
        with self.subTest(pin="50"):
            span = _span_between(
                self.run_handler("50"), "### Step 4.5: Git Commit", "### Step 4.6",
            )
            self.assert_names("50", span, "the regenerated lessons index files")

    def test_grep_step_keeps_scripts_out_of_loop_candidates(self):
        with self.subTest(pin="51"):
            span = _span(CLOSE_PART, "### Step 7.1", "### Step 7.2")
            self.assert_names("51", span, "--loop-candidate")

    def test_supersede_step_covers_a_refused_attach(self):
        with self.subTest(pin="52"):
            span = _span(CURATE, "### 4.6", "## 5.")
            self.assert_names("52", span, "When that attach is refused")

    def test_land_stage_leaves_an_unconfirmed_lesson_promoted(self):
        with self.subTest(pin="53"):
            span = _span(HARVEST, "#### Stage 4: Land", "### Step 5: Failure Classification")
            hits = [line for line in span.splitlines() if line.startswith("- **Action:**")]
            row = self.only("53", hits, "the Action bullet")
            self.assert_names("53", row, "otherwise leave it `promoted`")

    def test_confirm_stage_stops_before_the_artifact(self):
        needles = {"54": "stop the promotion here", "55": "to drop that script"}
        for pin, needle in needles.items():
            with self.subTest(pin=pin):
                span = _span(LESSONS, "### Stage 3: Confirm", "### Stage 4: Generate")
                self.assert_names(pin, span, needle)

    def test_landing_checks_the_files_before_the_status(self):
        with self.subTest(pin="58"):
            span = _span(LESSONS, "### Stage 5: Update Frontmatter", "### Stage 6: Archive")
            self.assert_names("58", span, "the lesson keeps its status and its folder")
        with self.subTest(pin="59"):
            span = _span(LESSONS, "### Stage 5: Update Frontmatter", "### Stage 6: Archive")
            self.assert_order("59", span, "check the files before the edit", "| `status` |", "--detach")

    def test_write_step_undoes_a_refused_capture(self):
        with self.subTest(pin="56"):
            span = _span(LESSONS, "### Step 4: Write", "### Step 5: Skip")
            self.assert_names("56", span, "undo this capture")

    def test_a_changed_script_is_not_captured_unattended(self):
        spans = {"60": _capture_step(), "61": self.policy_row("61")}
        for pin, span in spans.items():
            with self.subTest(pin=pin):
                self.assert_names(pin, span, "`LL-NNN (changed)`")

    def test_an_unread_record_stops_the_unattended_capture(self):
        spans = {"62": (_capture_step(), "captures nothing then"), "63": (self.policy_row("63"), "is no proof: capture nothing")}
        for pin, (span, needle) in spans.items():
            with self.subTest(pin=pin):
                self.assert_order(pin, span, "`BAD RECORD:`", "`UNREADABLE:`", needle)

    def test_policy_row_reads_only_folders_of_this_session(self):
        with self.subTest(pin="57"):
            self.assert_names("57", self.policy_row("57"), "entry that holds `{session}`")


class TestDiscardedLessonPasses(_PinCase):
    """No pass writes an orphaned or a landed status on a lesson its owner rejected."""

    def _line(self, pin: str, span: str, lead: str) -> str:
        hits = [line for line in span.splitlines() if line.strip().startswith(lead)]
        return self.only(pin, hits, lead)

    def test_curate_gives_a_discarded_lesson_its_own_case(self):
        span = _span(CURATE, "### 4.2", "### 4.3")
        with self.subTest(pin="65"):
            case = self._line("65", span, "4. **The content is absent")
            self.assert_order(
                "65", case, "`## Resolution`", "`discarded`", "flip_lesson_status.py", "no `owner-anomaly:`",
                "exits 0", "generate_lessons_index.py", "--detach --discard",
            )
        with self.subTest(pin="66"):
            case = self._line("66", span, "3. **The content is absent")
            self.assert_order("66", case, "records no decision to discard", "`status: orphaned`")

    def test_promotion_pass_excludes_a_discarded_lesson(self):
        span = _span(PROMOTE_SCOPE, "### 3.2", "### 3.3")
        with self.subTest(pin="67"):
            step = self._line("67", span, "3. **Frontmatter status check.**")
            self.assert_order("67", step, "`status` is `discarded`, exclude", "discarded via {promoted-to}; skipping")
        with self.subTest(pin="68"):
            bullet = self._line("68", span, "- **Archived BB that records the decision to discard")
            self.assert_order(
                "68", bullet, "cover every fragment", "do not flip the lesson", "`status: discarded`",
                "flip_lesson_status.py", "exits 0", "`promoted-to:`", "rewrite stale links",
                "generate_lessons_index.py", "--detach --discard", "--dry-run",
            )
        with self.subTest(pin="69"):
            bullet = self._line("69", span, "- **Archived BB whose owning item is COMPLETE**")
            self.assert_order("69", bullet, "with no recorded decision to discard", "`status: orphaned`")

    def test_land_stage_never_lands_a_discarded_lesson(self):
        span = _span(HARVEST, "#### Stage 4: Land", "### Step 5: Failure Classification")
        with self.subTest(pin="70"):
            bullet = self._line("70", span, "- **Discard:**")
            self.assert_order(
                "70", bullet, "never takes `rule` or `applied`", "already reads `discarded`", "flip_lesson_status.py",
                "generate_lessons_index.py", "--detach --discard",
            )
        with self.subTest(pin="71"):
            bullet = self._line("71", span, "- **Action:**")
            self.assert_names("71", bullet, "except a lesson that the Discard bullet covers")


if __name__ == "__main__":
    unittest.main()
