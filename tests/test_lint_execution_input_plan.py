"""Tests for lint_execution_input_plan.py: the ten plan-file rules of the EI lint.

Every fixture is written under pytest's tmp_path. The base fixture is a plan
folder with two sprints, a Master Plan, an EI, a Sprint Plan, one session and a
Consolidated Context part under the plan root. It exits 0 with no finding. Each
rule then gets a known-bad copy that produces the rule's exit contract and the
repaired copy that exits 0 with no finding. The Cross-Sprint File Touches row
and the Spec cells copy the shape of real plan rows.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(TESTS))

import lint_execution_input as lint
import lint_execution_input_plan as plan_rules
from test_lint_context_part import REFERENCE_PART, SPRINT_PART, cut, swap

SPRINT = "plan/Exec-XYZ/Sprint-02-Demo"
SESSION = f"{SPRINT}/Session-01-Alpha"

MASTER_PLAN = """# XYZ Master Plan

## Global Source Map

| # | Tier | Source File | ~Tokens |
|---|---|---|---|
| 1 | T2 | `XYZ-Consolidated-Context-Part-1-Alpha.md` | 100 |
| 2 | T1 | `XYZ-META-S01-01-Family.md` | 100 |

## Sprint Dependencies

Sprint-02 follows Sprint-01.
"""

EARLIER_PLAN = """# XYZ Sprint 01 Plan

## Write-Set

| Path | Task |
|---|---|
| `tests/test_shared.py` | XYZ-S01-02-04 |
"""

PART_1 = """# XYZ Sprint 02 Execution Input — Part 1: Header

**Sprint:** XYZ-S02
**Extracted from:** Spec #1 (XYZ-Consolidated-Context-Part-1-Alpha.md) [Tier 2], Spec #2 (XYZ-META-S01-01-Family.md) [Tier 1 raw]
**Retention: 100 %** (EI Parts 1 to 1, 5,000 tokens ÷ 5,000 source tokens).

---

## Section 1: Token Budget

| Session | Budget |
|---|---|
| XYZ-S02-01 | ~100K |

## Section 2: Rules

The cache rule applies to every reader.

**Note (cross-tier duplicate preserved):** This rule is cited in Spec #1 (XYZ-Consolidated-Context-Part-1-Alpha.md)
and in Spec #2 (XYZ-META-S01-01-Family.md). All citations retained. Consumed by: `scripts/cache.py`.

## Section 3: Verbatim Block

Body Content runs from `First body line.` through `Last body line.`

First body line.
Second body line.
Third body line.
Last body line.

## Section 4: Repoint Map

| Line | Cluster | Target |
|---|---|---|
| line 10 | §4.2.1-4.2.3 | §4.2.1 |
| line 20 | §4.2.1-4.2.3 | §4.2.2 |
| line 30 | §4.2.1-4.2.3 | §4.2.3 |

## Section 5: Repair

Repoint the citations in `ref-a.md` and `ref-b.md`.

## Section 6: Verification Sweep

Confirm `ref-a.md` and `ref-b.md` hold no dangling citation.

## Cross-References

| Section | Source | Source Section(s) |
|---|---|---|
| §2 | Spec #1 (XYZ-Consolidated-Context-Part-1-Alpha.md) | § Rules |
| §2 | Spec #2 (XYZ-META-S01-01-Family.md) | § Rules |
"""

SPRINT_PLAN = """# XYZ Sprint 02 Plan

**Estimated Tokens:** ~100K total across all sessions

## Objective

Ship the demo cache tooling.

## Sessions

| Session | ID | Name | Objective | Est. Tokens |
|---|---|---|---|---|
| 1 | XYZ-S02-01 | Alpha | ship the cache tooling | ~100K |

The EI total is 5,000 tokens.

## Write-Set

| Path | Task |
|---|---|
| `tests/test_shared.py` | XYZ-S02-01-01 |

## Cross-Sprint File Touches

| File | Co-Writer Task | Co-Writer Delta Marker (content anchor) | Ordering | This Sprint Adds |
|---|---|---|---|---|
| `tests/test_shared.py` | XYZ-S01-02-04 | `SHARED = {` | prior | XYZ-S02-01-01 removes 1 entry |
"""

ORCHESTRATION = """# XYZ Session 01 Orchestration

**Total Estimated:** ~100K tokens (60 + 40)

## Success Criteria

- [ ] The cache tooling ships.
"""

TASK_ONE = """# Task: First

**Task ID:** XYZ-S02-01-01
**Estimated Tokens:** ~60K

## Execution Steps

1. Grep `tests/test_shared.py` for `SHARED = {` before the first edit.
2. Copy verbatim from EI §3 into the new file.
3. Docstring requirement: the helper cites Spec #1 and Spec #2 verbatim.
4. Grep the module for the Spec #1 and Spec #2 tokens.
5. The test fixture comment restates Spec #1 and Spec #2.

## Success Criteria

- [ ] The new file holds ~4-5 lines (5 total - 1 trailing blank line).
  The band is a signal, not a target.
"""

TASK_TWO = """# Task: Second

**Task ID:** XYZ-S02-01-02
**Estimated Tokens:** ~40K

## Expected Output

The anchor lands at ~338-340 lines (472 total - 134 extracted: lines 99-147 = 49, 186-270 = 85).
The band is a signal, not a target.
"""

SIGNOFF = """# XYZ Sprint 02 Signoff

- [ ] The cross-tier citations Spec #1 and Spec #2 pass the signoff grep.
"""

AUDIT = """# XYZ Sprint 02 Audit Record

## Audit Range Table

| Cluster | Cited lines |
|---|---|
| §4.2.1-4.2.3 | `ref.md:10`, `ref.md:20`, `ref.md:30` |

## Audit Grep Table

| File | Hits |
|---|---|
| `ref-a.md` | 2 |
| `ref-b.md` | 1 |
"""

CONSOLIDATED = """# XYZ Consolidated Context Part 1: Alpha

**Driving Findings:** Alpha-Finding, Beta-Finding

---

## Rules

Alpha-Finding: every reader checks the cache first.

Beta-Finding: a stale entry is dropped on read.

## Cross-References

| Section | Source |
|---|---|
| Rules | `Alpha-Finding` §1; `Gamma-Finding` §2 [source-doc-only — see src/gamma.md] |
"""

# The shape of a real Consolidated Context Cross-References row whose Source cell is prose.
PROSE_ROW = (
    "| [Part 3](XYZ-Consolidated-Context-Part-3-Beta.md), with 3b | The verify, dispatch and ei families' "
    "24 rows; the scaffolding rules' source; CF-01 to CF-14 |\n"
)
NAMED_ROW = "| Probes | The cache probe in `cache_probe` and its runner `probe_runner.py` |\n"

KEYS = {
    "master": "plan/Exec-XYZ/XYZ-Master-Plan.md",
    "earlier": "plan/Exec-XYZ/Sprint-01-Base/XYZ-S01-Sprint-Plan.md",
    "part1": f"{SPRINT}/XYZ-S02-Execution-Input-Part-1-Header.md",
    "plan": f"{SPRINT}/XYZ-S02-Sprint-Plan.md",
    "signoff": f"{SPRINT}/Sprint-Signoff.md",
    "audit": f"{SPRINT}/XYZ-S02-Audit.md",
    "orch": f"{SESSION}/XYZ-S02-01-Orchestration.md",
    "task1": f"{SESSION}/XYZ-S02-01-01-Opus-First.md",
    "task2": f"{SESSION}/XYZ-S02-01-02-Sonnet-Second.md",
    "consolidated": "plan/Meta-XYZ/Outputs/XYZ-Consolidated-Context-Part-1-Alpha.md",
}

BASE = {
    "master": MASTER_PLAN,
    "earlier": EARLIER_PLAN,
    "part1": PART_1,
    "plan": SPRINT_PLAN,
    "signoff": SIGNOFF,
    "audit": AUDIT,
    "orch": ORCHESTRATION,
    "task1": TASK_ONE,
    "task2": TASK_TWO,
    "consolidated": CONSOLIDATED,
}


def build(tmp_path: Path, files: dict[str, str | None]) -> None:
    for key, text in files.items():
        if text is None:
            continue
        path = tmp_path / KEYS[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def edited(**changes: tuple[str, str] | None) -> dict[str, str | None]:
    """The base files with each named file's (old, new) replacement applied, or the file dropped."""
    files: dict[str, str | None] = dict(BASE)
    for key, change in changes.items():
        if change is None:
            files[key] = None
            continue
        old, new = change
        assert old in files[key], f"{old!r} not in {key}"
        files[key] = files[key].replace(old, new)
    return files


def run(tmp_path: Path, capsys: pytest.CaptureFixture[str], files: dict[str, str | None], root: bool = True) -> tuple[int, str]:
    build(tmp_path, files)
    args = ["--sprint", str(tmp_path / SPRINT), "--master-plan", str(tmp_path / KEYS["master"])]
    if root:
        args += ["--plan-root", str(tmp_path / "plan")]
    code = lint.main(args)
    return code, capsys.readouterr().out


def findings(out: str, word: str | None = None) -> list[str]:
    lines = [line for line in out.splitlines() if line.split(" ", 1)[0] in {"BLOCKER", "WARNING"}]
    return [line for line in lines if word is None or line.split(" ")[1] == word]


def subject_line(out: str, word: str) -> str:
    return next(line for line in out.splitlines() if line.startswith(f"{word}: ") and "subject(s)" in line)


# --------------------------------------------------------------------------- registration and base


def test_registration_adds_the_ten_word_ids_after_the_core_rules():
    words = [rule.word for rule in lint.RULES]
    tail = words[-len(plan_rules.WORDS) :]
    assert tail == plan_rules.WORDS
    assert tail == [
        "threshold-alignment",
        "cross-tier-propagation",
        "token-reconciliation",
        "verbatim-line-range",
        "size-band-derivation",
        "cross-sprint-touch",
        "repoint-cluster",
        "repair-covers-verify",
        "body-citation-presence",
        "pre-extraction-step",
    ]


def test_base_fixture_is_clean_and_every_rule_sees_a_subject(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited())
    assert code == 0, out
    assert findings(out) == []
    assert out.splitlines()[0] == f"1 EI Parts read, {len(lint.RULES)} rules run"
    for word in plan_rules.WORDS:
        assert "0 subject(s)" not in subject_line(out, word), out


def test_fresh_interpreter_run_prints_the_rule_count_first(tmp_path):
    build(tmp_path, edited())
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(SCRIPTS / "lint_execution_input.py"),
            "--sprint",
            str(tmp_path / SPRINT),
            "--master-plan",
            str(tmp_path / KEYS["master"]),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.stdout.splitlines()[0] == f"1 EI Parts read, {len(lint.RULES)} rules run", proc.stderr
    assert proc.stderr == ""
    assert proc.returncode == 0, proc.stdout


def test_missing_plan_module_exits_3_at_run_time(tmp_path):
    """The core and its reader copied without the plan module: the import succeeds, the run exits 3."""
    build(tmp_path, edited())
    alone = tmp_path / "scripts-alone"
    alone.mkdir()
    for name in ("lint_execution_input.py", "markdown_parser.py", "plan_copies.py"):
        (alone / name).write_bytes((SCRIPTS / name).read_bytes())
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-I",
            str(alone / "lint_execution_input.py"),
            "--sprint",
            str(tmp_path / SPRINT),
            "--master-plan",
            str(tmp_path / KEYS["master"]),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 3, proc.stdout + proc.stderr
    # Without the plan module its rules are replaced by the one rule that reports the failed import.
    core = len(lint.RULES) - len(plan_rules.WORDS)
    assert proc.stdout.splitlines()[0] == f"1 EI Parts read, {core + 1} rules run"
    assert "cannot import a sibling module" in proc.stderr
    assert "Traceback" not in proc.stderr


@pytest.mark.parametrize(("part", "code"), [(SPRINT_PART, 3), (CONSOLIDATED, 0)], ids=["template", "older"])
def test_missing_part_lint_exits_3_only_for_a_part_that_needs_it(tmp_path, part, code):
    """The scripts copied without lint_context_part.py: an older part is still read."""
    build(tmp_path, {**BASE, "consolidated": part})
    alone = tmp_path / "scripts-alone"
    alone.mkdir()
    for name in ("lint_execution_input.py", "lint_execution_input_plan.py", "markdown_parser.py", "path_words.py", "plan_copies.py"):
        (alone / name).write_bytes((SCRIPTS / name).read_bytes())
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-I",
            str(alone / "lint_execution_input.py"),
            "--sprint",
            str(tmp_path / SPRINT),
            "--master-plan",
            str(tmp_path / KEYS["master"]),
            "--plan-root",
            str(tmp_path / "plan"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == code, proc.stdout + proc.stderr
    assert ("No module named 'lint_context_part'" in proc.stderr) == (code == 3)
    assert "Traceback" not in proc.stderr


GUARD = b"except ImportError as exc:"


def _run_alone(tmp_path, source: bytes):
    """Run ``source`` as the lint core, copied alone: no markdown_parser.py beside it."""
    alone = tmp_path / "core-alone"
    alone.mkdir()
    script = alone / "lint_execution_input.py"
    script.write_bytes(source)
    return subprocess.run(
        [
            sys.executable,
            "-B",
            "-I",
            str(script),
            "--sprint",
            str(tmp_path / SPRINT),
            "--master-plan",
            str(tmp_path / KEYS["master"]),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_missing_reader_module_exits_3_at_import(tmp_path):
    """The core copied without markdown_parser.py: the guarded import exits 3, not a traceback."""
    build(tmp_path, edited())
    proc = _run_alone(tmp_path, (SCRIPTS / "lint_execution_input.py").read_bytes())
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert proc.stdout == ""
    assert "cannot import a sibling module" in proc.stderr
    assert "No module named 'markdown_parser'" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_unguarded_reader_import_ends_in_a_traceback(tmp_path):
    """Known-bad arm: with the guard's except clause changed, the same run ends in a traceback."""
    build(tmp_path, edited())
    src = (SCRIPTS / "lint_execution_input.py").read_bytes()
    assert src.count(GUARD) == 1
    bad = src.replace(GUARD, b"except KeyError as exc:", 1)
    assert bad != src
    proc = _run_alone(tmp_path, bad)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Traceback" in proc.stderr


# --------------------------------------------------------------------------- threshold-alignment


def test_threshold_alignment_fires_above_ten_percent(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(part1=("| XYZ-S02-01 | ~100K |", "| XYZ-S02-01 | ~150K |")))
    assert code == 1
    assert len(findings(out, "threshold-alignment")) == 2  # the Sessions row and the Orchestration total


def test_threshold_alignment_within_ten_percent_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(part1=("| XYZ-S02-01 | ~100K |", "| XYZ-S02-01 | ~108K |")))
    assert code == 0, out
    assert findings(out, "threshold-alignment") == []
    assert "threshold-alignment: 1 subject(s), 0 finding(s)" in out


def test_threshold_alignment_counts_a_nested_budget_section_once(tmp_path, capsys):
    files = edited(part1=("## Section 1: Token Budget\n\n", "## Section 1: Token Budget\n\n### Budget rows\n\n"))
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    assert "threshold-alignment: 1 subject(s), 0 finding(s)" in out


# --------------------------------------------------------------------------- cross-tier-propagation


@pytest.mark.parametrize(
    ("key", "old", "new", "surface"),
    [
        ("task1", "3. Docstring requirement:", "3. Requirement:", "docstring requirement"),
        ("task1", "4. Grep the module", "4. Search the module", "citation-token grep"),
        ("task1", "test fixture comment", "test comment", "fixture comment"),
        ("signoff", "Spec #1 and Spec #2 pass", "pass", "signoff line"),
    ],
)
def test_cross_tier_propagation_fires_on_each_missing_surface(tmp_path, capsys, key, old, new, surface):
    code, out = run(tmp_path, capsys, edited(**{key: (old, new)}))
    assert code == 1
    lines = findings(out, "cross-tier-propagation")
    assert len(lines) == 1 and surface in lines[0], out


def test_cross_tier_propagation_repaired_is_clean(tmp_path, capsys):
    _code, out = run(tmp_path, capsys, edited())
    assert "cross-tier-propagation: 1 subject(s), 0 finding(s)" in out


# The real Note shape: the bold lead opens the paragraph and the sources wrap across lines, as in a
# shipped EI Part. The fixture Note's clause is dropped, so the Note declares no consumer.
UNDECLARED = ("All citations retained. Consumed by: `scripts/cache.py`.", "All citations retained.")
CODE_TASK_CITES_SECTION = ("5. The test fixture comment", "6. Read EI §2 before the first edit.\n5. The test fixture comment")


def advisories(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith("ADVISORY cross-tier-propagation ")]


def test_cross_tier_propagation_provenance_only_note_is_not_a_subject(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(part1=UNDECLARED))
    assert code == 0, out
    assert "cross-tier-propagation: 0 subject(s), 0 finding(s)" in out
    assert advisories(out) == []


def test_cross_tier_propagation_undeclared_note_cited_by_a_code_task_gives_one_advisory(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(part1=UNDECLARED, task1=CODE_TASK_CITES_SECTION))
    assert code == 0, out
    lines = advisories(out)
    assert len(lines) == 1 and "code-writing task XYZ-S02-01-01" in lines[0], out
    assert "cross-tier-propagation: 1 subject(s), 1 finding(s)" in out
    assert findings(out, "cross-tier-propagation") == []


def test_cross_tier_propagation_no_code_consumer_statement_clears_the_advisory(tmp_path, capsys):
    stated = ("All citations retained. Consumed by: `scripts/cache.py`.", "All citations retained. No code consumer.")
    _code, out = run(tmp_path, capsys, edited(part1=stated, task1=CODE_TASK_CITES_SECTION))
    assert "cross-tier-propagation: 0 subject(s), 0 finding(s)" in out
    assert advisories(out) == []


def test_cross_tier_propagation_documentation_task_citation_gives_no_advisory(tmp_path, capsys):
    # the task cites the Note's section, but the Write-Set assigns it a markdown path, not code
    doc_only = ("| `tests/test_shared.py` | XYZ-S02-01-01 |", "| `notes/shared.md` | XYZ-S02-01-01 |")
    _code, out = run(tmp_path, capsys, edited(part1=UNDECLARED, task1=CODE_TASK_CITES_SECTION, plan=doc_only))
    assert advisories(out) == []
    assert "cross-tier-propagation: 0 subject(s), 0 finding(s)" in out


# --------------------------------------------------------------------------- token-reconciliation


def test_token_reconciliation_fires_on_ei_total_deviation(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=("The EI total is 5,000 tokens.", "The EI total is 8,000 tokens.")))
    assert code == 1
    lines = findings(out, "token-reconciliation")
    assert len(lines) == 1 and "EI total 5K" in lines[0], out


def test_token_reconciliation_fires_on_task_sums_that_disagree(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(task1=("~60K", "~70K")))
    assert code == 1
    lines = findings(out, "token-reconciliation")
    assert len(lines) == 1 and "sum to 110K" in lines[0], out


def test_token_reconciliation_fires_on_sprint_total(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=("~100K total across", "~120K total across")))
    assert code == 1
    assert len(findings(out, "token-reconciliation")) == 1


def test_token_reconciliation_repaired_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=("The EI total is 5,000 tokens.", "The EI total is 5,400 tokens.")))
    assert code == 0, out
    assert "token-reconciliation: 3 subject(s), 0 finding(s)" in out


def test_token_reconciliation_without_a_plan_ei_total_is_no_subject(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=("The EI total is 5,000 tokens.", "")))
    assert code == 0, out
    assert "token-reconciliation: no subject for the EI total: the Sprint Plan states no EI token total" in out
    assert findings(out, "token-reconciliation") == []


def test_token_reconciliation_ignores_sessions_in_the_sprint_title(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=("# XYZ Sprint 02 Plan", "# Sprint 02: WriterAndSessions")))
    assert code == 0, out
    assert "token-reconciliation: 3 subject(s), 0 finding(s)" in out
    assert "threshold-alignment: 1 subject(s), 0 finding(s)" in out


def test_session_rows_read_only_the_level_two_sessions_heading(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=("## Sessions\n", "## Sessions\n\n### Sessions detail\n")))
    assert code == 0, out
    assert "token-reconciliation: 3 subject(s), 0 finding(s)" in out


@pytest.mark.parametrize(
    "heading", ["## 2. Sessions", "## **Sessions**", "## __Sessions__", "## Section 2: Sessions", "## §2 Sessions"]
)
def test_session_rows_read_a_numbered_or_bold_sessions_heading(tmp_path, capsys, heading):
    code, out = run(tmp_path, capsys, edited(plan=("## Sessions", heading)))
    assert code == 0, out
    assert "token-reconciliation: 3 subject(s), 0 finding(s)" in out


def test_a_sprint_plan_with_no_session_rows_is_noted(tmp_path, capsys):
    out = run(tmp_path, capsys, edited(plan=("## Sessions", "## Sprint Sessions")))[1]
    for word in ("threshold-alignment", "token-reconciliation"):
        assert any(line.startswith(word) and plan_rules.NO_SESSIONS_NOTE in line for line in out.splitlines()), out


def test_threshold_alignment_ignores_budget_in_the_ei_title(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(part1=("Part 1: Header", "Part 1: Header and Budget")))
    assert code == 0, out
    assert "threshold-alignment: 1 subject(s), 0 finding(s)" in out


def test_token_reconciliation_ignores_a_sprint_figure_of_another_kind(tmp_path, capsys):
    """A line naming the EI and a plan total is not an EI total (the real-run false match)."""
    other_kind = "EI Part 3 sections were measured, so the plan total reads ~100K."
    code, out = run(tmp_path, capsys, edited(plan=("The EI total is 5,000 tokens.", other_kind)))
    assert code == 0, out
    assert "the Sprint Plan states no EI token total" in out


# --------------------------------------------------------------------------- verbatim-line-range


def test_verbatim_line_range_fires_without_body_delimiters(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(part1=("Body Content runs from `First body line.` through `Last body line.`\n", "")))
    assert code == 1
    lines = findings(out, "verbatim-line-range")
    assert len(lines) == 1 and "no body delimiters" in lines[0], out


def test_verbatim_line_range_fires_on_a_section_length_range(tmp_path, capsys):
    section = next(
        (start, end) for _l, title, start, end in lint.sections(PART_1.splitlines()) if title.startswith("Section 3")
    )
    length = section[1] - section[0]
    code, out = run(tmp_path, capsys, edited(task1=("~4-5 lines", f"~{length}-{length} lines")))
    assert code == 1
    lines = findings(out, "verbatim-line-range")
    assert len(lines) == 1 and "not its 4-line body block" in lines[0], out


def test_verbatim_line_range_repaired_is_clean(tmp_path, capsys):
    _code, out = run(tmp_path, capsys, edited())
    assert "verbatim-line-range: 1 subject(s), 0 finding(s)" in out


# --------------------------------------------------------------------------- size-band-derivation


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("The band is a signal, not a target.", "Hit the band.", "no signal-not-target clause"),
        ("(472 total - 134 extracted: lines 99-147 = 49, 186-270 = 85)", "(measured)", "no inline derivation"),
        ("99-147 = 49", "99-147 = 50", "states 50, measures 49"),
        ("472 total - 134", "472 total - 140", "the spans sum to 134"),
    ],
)
def test_size_band_derivation_warns(tmp_path, capsys, old, new, problem):
    code, out = run(tmp_path, capsys, edited(task2=(old, new)))
    assert code == 2, out
    lines = findings(out, "size-band-derivation")
    assert len(lines) == 1 and lines[0].startswith("WARNING ") and problem in lines[0], out


def test_size_band_derivation_repaired_is_clean(tmp_path, capsys):
    _code, out = run(tmp_path, capsys, edited())
    assert "size-band-derivation: 2 subject(s), 0 finding(s)" in out  # task 2's band and task 1's range


def test_size_band_derivation_ignores_a_date_tail(tmp_path, capsys):
    # A date followed by ", lines" is not a band: the old pattern read "10-21, lines" out of "2026-10-21, lines".
    note = "The band is a signal, not a target.\n(2026-10-21, lines 62 and 64)"
    _code, out = run(tmp_path, capsys, edited(task2=("The band is a signal, not a target.", note)))
    assert "size-band-derivation: 2 subject(s), 0 finding(s)" in out, out


# --------------------------------------------------------------------------- cross-sprint-touch

TOUCH_ROW = "| `tests/test_shared.py` | XYZ-S01-02-04 | `SHARED = {` | prior | XYZ-S02-01-01 removes 1 entry |\n"


def test_cross_sprint_touch_fires_without_the_touch_row(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=(TOUCH_ROW, "")))
    assert code == 1
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and "no Cross-Sprint File Touches row" in lines[0], out


def test_cross_sprint_touch_fires_without_a_step_one_gate(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(task1=("1. Grep `tests/test_shared.py`", "1. Open `tests/test_shared.py`")))
    assert code == 1
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and "no Step-1 grep gate" in lines[0], out


def test_cross_sprint_touch_fires_on_an_unordered_pair_without_the_row(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=("| prior |", "| unordered |")))
    assert code == 1
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and "MUST NOT run concurrently" in lines[0], out


def test_cross_sprint_touch_reads_a_nested_touch_table_once(tmp_path, capsys):
    files = edited(plan=("| prior |", "| unordered |"))
    heading = "## Cross-Sprint File Touches\n\n"
    assert heading in files["plan"]
    files["plan"] = files["plan"].replace(heading, heading + "### Cross-Sprint File Touches, Sprint 01\n\n")
    code, out = run(tmp_path, capsys, files)
    assert code == 1
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and "MUST NOT run concurrently" in lines[0], out


def test_cross_sprint_touch_unordered_pair_with_the_row_is_clean(tmp_path, capsys):
    files = edited(
        plan=("| prior |", "| unordered |"),
        master=("Sprint-02 follows Sprint-01.", "| Sprint-01 | Sprint-02 | MUST NOT run concurrently (shared file: `tests/test_shared.py`) |"),
    )
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    assert "cross-sprint-touch: 1 subject(s), 0 finding(s)" in out


# The real shape: the Write-Set states an alias legend in prose and writes aliased paths,
# while the Cross-Sprint File Touches table writes full paths.
ALIASED = (
    "## Write-Set\n\n| Path | Task |\n|---|---|\n| `tests/test_shared.py` | XYZ-S02-01-01 |\n",
    (
        "## Write-Set\n\nEvery path this sprint EDITS. `S` = `plugins/planwise/scripts/`, `T` = `tests/`, "
        "all under `cloned-repos/planwise/`.\n\n| Path | Task |\n|---|---|\n"
        "| `T/test_shared.py` (one entry removed) | XYZ-S02-01-01 |\n"
    ),
)
NO_GATE = ("1. Grep `tests/test_shared.py`", "1. Open `tests/test_shared.py`")


def test_cross_sprint_touch_aliased_write_set_fires_only_on_the_missing_gate(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=ALIASED, task1=NO_GATE))
    assert code == 1
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and "no Step-1 grep gate" in lines[0], out
    assert "tests/test_shared.py: first writing task" in lines[0]


def test_cross_sprint_touch_aliased_write_set_repaired_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(plan=ALIASED))
    assert code == 0, out
    assert "cross-sprint-touch: 1 subject(s), 0 finding(s)" in out


def test_cross_sprint_touch_aliased_touch_row_matches_the_aliased_write_set(tmp_path, capsys):
    """Code review: a touch row written with the plan's alias is a declared row, not 'no row'."""
    aliased_row = (TOUCH_ROW, TOUCH_ROW.replace("`tests/test_shared.py`", "`T/test_shared.py`"))
    files = edited(plan=ALIASED)
    files["plan"] = files["plan"].replace(*aliased_row)
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    assert findings(out, "cross-sprint-touch") == []
    assert "cross-sprint-touch: 1 subject(s), 0 finding(s)" in out


def test_cross_sprint_touch_alias_without_a_legend_reads_as_undeclared(tmp_path, capsys):
    """The stated limit: with no legend, an aliased path matches no full-path row."""
    no_legend = (ALIASED[0], ALIASED[1].replace("`S` = `plugins/planwise/scripts/`, `T` = `tests/`, ", ""))
    earlier = (
        "| `tests/test_shared.py` | XYZ-S01-02-04 |",
        "| `T/test_shared.py` | XYZ-S01-02-04 |",
    )
    code, out = run(tmp_path, capsys, edited(plan=no_legend, earlier=earlier))
    assert code == 1
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and "no Cross-Sprint File Touches row" in lines[0], out


def test_cross_sprint_touch_repaired_is_clean(tmp_path, capsys):
    _code, out = run(tmp_path, capsys, edited())
    assert "cross-sprint-touch: 1 subject(s), 0 finding(s)" in out


# The heading and header lines copy templates/master-plan.md, the producer of the register.
REGISTER = """## Contract Keys <!-- OPTIONAL -->

| Key | Kind | Literal | Source | Defining Task | Consuming Tasks |
|-----|------|---------|--------|---------------|-----------------|
| `SharedTable` | table prefix | `SHARED = {` | assumption | XYZ-S01-02-04 | XYZ-S02-01-01 |
"""
WITH_REGISTER = ("## Sprint Dependencies", REGISTER + "\n## Sprint Dependencies")
NO_LITERAL = (
    "1. Grep `tests/test_shared.py` for `SHARED = {` before the first edit.",
    "1. Grep `tests/test_shared.py` before the first edit.",
)


def test_cross_sprint_touch_fires_on_a_step_one_that_omits_a_register_literal(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(master=WITH_REGISTER, task1=NO_LITERAL))
    assert code == 1, out
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and lines[0].startswith("BLOCKER "), out
    assert (
        "tests/test_shared.py: first writing task XYZ-S02-01-01 Step-1 gate omits "
        "the Contract Keys literal SHARED = { from XYZ-S01-02-04"
    ) in lines[0]


def test_cross_sprint_touch_step_one_naming_the_register_literal_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(master=WITH_REGISTER))
    assert code == 0, out
    assert "cross-sprint-touch: 1 subject(s), 0 finding(s)" in out


def test_cross_sprint_touch_register_row_of_another_task_is_no_finding(tmp_path, capsys):
    # the first writer's id sits inside a longer id here, so the case also pins the whole-id match
    other = REGISTER.replace("| XYZ-S02-01-01 |", "| XYZ-S02-01-02, ABC-XYZ-S02-01-01 |")
    # a template row nobody filled and a row with a blank Literal route nothing to the first writer
    other += "| `{KeyName}` | table prefix | `{exact name}` | assumption | XYZ-S01-02-04 | XYZ-S02-01-01 |\n"
    other += "| `BlankKey` | table prefix |  | assumption | XYZ-S01-02-04 | XYZ-S02-01-01 |\n"
    register = (WITH_REGISTER[0], other + "\n## Sprint Dependencies")
    code, out = run(tmp_path, capsys, edited(master=register, task1=NO_LITERAL))
    assert code == 0, out
    assert "cross-sprint-touch: 1 subject(s), 0 finding(s)" in out


ROW = "| `SharedTable` | table prefix | `SHARED = {` | assumption | XYZ-S01-02-04 | XYZ-S02-01-01 |\n"


def with_rows(*rows: str) -> tuple[str, str]:
    """The Master Plan change that adds a register holding exactly these rows."""
    return (WITH_REGISTER[0], REGISTER.replace(ROW, "".join(rows)) + "\n## Sprint Dependencies")


def key_row(literal: str, consuming: str = "XYZ-S02-01-01") -> str:
    return f"| `Key` | function | {literal} | assumption | XYZ-S01-02-04 | {consuming} |\n"


def step_naming(text: str) -> tuple[str, str]:
    return (NO_LITERAL[0], f"1. Grep `tests/test_shared.py` for `{text}` before the first edit.")


def register_notes(out: str) -> list[str]:
    return [line for line in out.splitlines() if "cross-sprint-touch: XYZ-Master-Plan.md:" in line]


@pytest.mark.parametrize(
    ("literal", "named", "expected"),
    [
        ("load_map", "load_map_v2", 1),
        ("load_map", "reload_map", 1),
        ("load_map", "load_map", 0),
        ("load_map", "load_map_v2 and load_map", 0),
        ("load.map", "loadxmap", 1),
        ("SHARED = {", "SHARED = {1", 0),
    ],
)
def test_cross_sprint_touch_register_literal_is_a_whole_name(tmp_path, capsys, literal, named, expected):
    files = edited(master=with_rows(key_row(f"`{literal}`")), task1=step_naming(named))
    code, out = run(tmp_path, capsys, files)
    assert code == (1 if expected else 0), out
    assert len(findings(out, "cross-sprint-touch")) == expected, out


@pytest.mark.parametrize(("defining", "expected"), [("XYZ-S02-01-02", 0), ("XYZ-S01-01-01", 0), ("XYZ-S01-02-04", 1)])
def test_cross_sprint_touch_owes_only_a_literal_that_a_writer_of_the_shared_file_defines(tmp_path, capsys, defining, expected):
    """The register lists every public name. XYZ-S01-02-04 alone writes the shared file in sprint 1."""
    row = f"| `parse_rows` | function | `parse_rows` | assumption | {defining} | XYZ-S02-01-01 |\n"
    code, out = run(tmp_path, capsys, edited(master=with_rows(ROW, row)))
    assert code == expected, out
    assert (f"parse_rows from {defining}" in out) == bool(expected), out


def test_cross_sprint_touch_reports_one_finding_per_task_and_literal(tmp_path, capsys):
    """Two shared files with one first writer: each omitted literal is reported once, on the first file."""
    second = "| `tests/test_other.py` | {} |\n"
    own = "| `tests/test_shared.py` | XYZ-S02-01-01 |\n"
    earlier = "| `tests/test_shared.py` | XYZ-S01-02-04 |\n"
    files = edited(
        master=with_rows(key_row("`load_map`"), key_row("`save_map`")),
        earlier=(earlier, earlier + second.format("XYZ-S01-02-04")),
        plan=(own, own + second.format("XYZ-S02-01-01")),
        task1=NO_LITERAL,
    )
    files["plan"] = files["plan"].replace(TOUCH_ROW, TOUCH_ROW + TOUCH_ROW.replace("test_shared", "test_other"))
    code, out = run(tmp_path, capsys, files)
    assert code == 1, out
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 2 and all("tests/test_shared.py: first writing task" in line for line in lines), out
    assert "literal load_map from" in lines[0] and "literal save_map from" in lines[1]


def test_cross_sprint_touch_reads_an_unescaped_pipe_in_a_backtick_literal(tmp_path, capsys):
    files = edited(master=with_rows(key_row("`left|right`")), task1=NO_LITERAL)
    code, out = run(tmp_path, capsys, files)
    assert code == 1, out
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and "literal left|right from XYZ-S01-02-04" in lines[0], out
    assert register_notes(out) == []


def test_cross_sprint_touch_notes_a_malformed_register_row(tmp_path, capsys):
    files = edited(master=with_rows(key_row("left|right")), task1=NO_LITERAL)
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    notes = register_notes(out)
    line = files["master"].splitlines().index(key_row("left|right").strip()) + 1
    assert len(notes) == 1 and f"XYZ-Master-Plan.md:{line} " in notes[0] and "malformed" in notes[0], out


def test_cross_sprint_touch_accumulates_every_register_table(tmp_path, capsys):
    """An empty first register hides nothing, and the rows of every Master Plan part are read."""
    files = edited(master=with_rows(key_row("`{exact name}`")), task1=NO_LITERAL)
    files["master"] += "\n" + REGISTER.replace(ROW, key_row("`load_map`"))
    part = tmp_path / "plan/Exec-XYZ/XYZ-Master-Plan-Part-2-More.md"
    part.parent.mkdir(parents=True)
    part.write_text("# XYZ Part 2\n\n" + REGISTER, encoding="utf-8", newline="\n")
    code, out = run(tmp_path, capsys, files)
    assert code == 1, out
    text = "\n".join(findings(out, "cross-sprint-touch"))
    assert "literal load_map from" in text and "literal SHARED = { from" in text, out


def test_cross_sprint_touch_single_brace_literal_is_checked(tmp_path, capsys):
    files = edited(master=with_rows(key_row("`{tenant_id}`")), task1=NO_LITERAL)
    code, out = run(tmp_path, capsys, files)
    assert code == 1, out
    lines = findings(out, "cross-sprint-touch")
    assert len(lines) == 1 and "literal {tenant_id} from" in lines[0], out


def test_cross_sprint_touch_unfilled_template_row_is_silent(tmp_path, capsys):
    # the second cell is the shape scaffold_plan.py renders for the template's braced token
    rendered = "`<!-- FILL: {exact name} -->`"
    rows = (key_row("`{exact name}`", "none"), key_row(rendered, "none"), key_row(rendered))
    code, out = run(tmp_path, capsys, edited(master=with_rows(*rows), task1=NO_LITERAL))
    assert code == 0, out
    assert findings(out, "cross-sprint-touch") == [] and register_notes(out) == []


def test_cross_sprint_touch_notes_a_filled_row_that_routes_to_no_task(tmp_path, capsys):
    files = edited(master=with_rows(key_row("`load_map`", "the second session")), task1=NO_LITERAL)
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    notes = register_notes(out)
    assert len(notes) == 1 and "load_map" in notes[0] and "no whole task id" in notes[0], out


@pytest.mark.parametrize(("consuming", "noted"), [("external", 0), ("`external`", 0), ("External", 0), ("", 1)])
def test_cross_sprint_touch_external_consumer_cell_gives_no_note(tmp_path, capsys, consuming, noted):
    """A name only code outside the plan consumes is legal, and a blank cell still notes."""
    files = edited(master=with_rows(key_row("`load_map`", consuming)), task1=NO_LITERAL)
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    assert findings(out, "cross-sprint-touch") == [], out
    notes = register_notes(out)
    assert len(notes) == noted, out
    assert all("load_map" in note and "no whole task id" in note for note in notes), out


# --------------------------------------------------------------------------- repoint-cluster


def test_repoint_cluster_fires_on_a_short_map(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(part1=("| line 30 | §4.2.1-4.2.3 | §4.2.3 |\n", "")))
    assert code == 1
    lines = findings(out, "repoint-cluster")
    assert len(lines) == 1 and "cites 3 line(s), the EI repoint map holds 2 row(s)" in lines[0], out


def test_repoint_cluster_repaired_is_clean(tmp_path, capsys):
    _code, out = run(tmp_path, capsys, edited())
    assert "repoint-cluster: 1 subject(s), 0 finding(s)" in out


def test_repoint_cluster_without_an_audit_table_is_no_subject(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(audit=None, part1=("| line 30 | §4.2.1-4.2.3 | §4.2.3 |\n", "")))
    assert code == 0, out
    assert "repoint-cluster: no subject: no audit range table in the sprint" in out
    assert "repoint-cluster: 0 subject(s), 0 finding(s)" in out


# --------------------------------------------------------------------------- repair-covers-verify


def test_repair_covers_verify_fires_on_a_verified_unrepaired_file(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(part1=("Repoint the citations in `ref-a.md` and `ref-b.md`.", "Repoint the citations in `ref-a.md`.")))
    assert code == 1
    lines = findings(out, "repair-covers-verify")
    assert len(lines) == 1 and "ref-b.md is in a verification section" in lines[0], out


def test_repair_covers_verify_repaired_is_clean(tmp_path, capsys):
    _code, out = run(tmp_path, capsys, edited())
    assert "repair-covers-verify: 4 subject(s), 0 finding(s)" in out


def test_repair_covers_verify_without_an_audit_table_is_no_subject(tmp_path, capsys):
    files = edited(audit=None, part1=("Repoint the citations in `ref-a.md` and `ref-b.md`.", "Repoint the citations in `ref-a.md`."))
    code, out = run(tmp_path, capsys, files)
    assert "repair-covers-verify: no subject: no audit grep table in the sprint" in out
    assert findings(out, "repair-covers-verify") == []
    assert code == 0, out


# --------------------------------------------------------------------------- body-citation-presence


def test_body_citation_presence_fires_on_an_unmarked_absence(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(consolidated=(" [source-doc-only — see src/gamma.md]", "")))
    assert code == 1
    lines = findings(out, "body-citation-presence")
    assert len(lines) == 1 and "'Gamma-Finding'" in lines[0], out


def test_body_citation_presence_fires_on_a_driving_finding_without_prose(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(consolidated=("Alpha-Finding, Beta-Finding", "Alpha-Finding, Delta-Finding")))
    assert code == 1
    lines = findings(out, "body-citation-presence")
    assert len(lines) == 1 and "'Delta-Finding'" in lines[0], out


def test_body_citation_presence_repaired_is_clean(tmp_path, capsys):
    _code, out = run(tmp_path, capsys, edited())
    assert "body-citation-presence: 4 subject(s), 0 finding(s)" in out


def test_body_citation_presence_ignores_a_prose_source_cell(tmp_path, capsys):
    """Prose fragments of a Source cell are not findings (the real-run defect: 27 on one sprint)."""
    last_row = "[source-doc-only — see src/gamma.md] |\n"
    code, out = run(tmp_path, capsys, edited(consolidated=(last_row, last_row + PROSE_ROW)))
    assert code == 0, out
    assert findings(out, "body-citation-presence") == []
    assert "body-citation-presence: 4 subject(s), 0 finding(s)" in out


def test_body_citation_presence_fires_on_a_named_item_absent_from_the_body(tmp_path, capsys):
    last_row = "[source-doc-only — see src/gamma.md] |\n"
    code, out = run(tmp_path, capsys, edited(consolidated=(last_row, last_row + NAMED_ROW)))
    assert code == 1
    lines = findings(out, "body-citation-presence")
    assert len(lines) == 2, out
    assert "'cache_probe'" in lines[0] and "'probe_runner.py'" in lines[1], out


def test_body_citation_presence_named_items_in_the_body_are_clean(tmp_path, capsys):
    last_row = "[source-doc-only — see src/gamma.md] |\n"
    body = "Beta-Finding: a stale entry is dropped on read.\n"
    files = edited(
        consolidated=(last_row, last_row + NAMED_ROW),
    )
    files["consolidated"] = files["consolidated"].replace(
        body, body + "\nThe `cache_probe` helper runs from `probe_runner.py`.\n"
    )
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    assert "body-citation-presence: 6 subject(s), 0 finding(s)" in out


def test_body_citation_presence_code_span_path_matches_by_basename(tmp_path, capsys):
    """Code review: a code-span path in a Source cell matches the body by basename, as a bare filename does."""
    last_row = "[source-doc-only — see src/gamma.md] |\n"
    span_row = "| Eviction | `references/cache-rules.md` §4 |\n"
    files = edited(consolidated=(last_row, last_row + span_row))
    files["consolidated"] = files["consolidated"].replace(
        "Beta-Finding: a stale entry is dropped on read.\n",
        "Beta-Finding: a stale entry is dropped on read, per cache-rules.md §4.\n",
    )
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    assert findings(out, "body-citation-presence") == []
    assert "body-citation-presence: 5 subject(s), 0 finding(s)" in out


def test_body_citation_presence_code_span_path_absent_still_fires(tmp_path, capsys):
    last_row = "[source-doc-only — see src/gamma.md] |\n"
    span_row = "| Eviction | `references/cache-rules.md` §4 |\n"
    code, out = run(tmp_path, capsys, edited(consolidated=(last_row, last_row + span_row)))
    assert code == 1
    lines = findings(out, "body-citation-presence")
    assert len(lines) == 1 and "'cache-rules.md'" in lines[0], out


def test_body_citation_presence_without_a_root_is_skipped(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(consolidated=(" [source-doc-only — see src/gamma.md]", "")), root=False)
    assert code == 0, out
    assert "body-citation-presence: skipped: no source root" in out
    assert "body-citation-presence: 0 subject(s), 0 finding(s)" in out


def with_part(text: str) -> dict[str, str | None]:
    """The base files with a part of the current template in place of the older part."""
    return {**BASE, "consolidated": text}


@pytest.mark.parametrize(("part", "count"), [(SPRINT_PART, 5), (REFERENCE_PART, 1)], ids=["sprint", "reference"])
def test_body_citation_presence_reads_a_part_of_the_template(tmp_path, capsys, part, count):
    """The user decision P2 of the sprint part names no source, so it is no subject."""
    code, out = run(tmp_path, capsys, with_part(part))
    assert code == 0, out
    assert f"body-citation-presence: {count} subject(s), 0 finding(s)" in out


@pytest.mark.parametrize(
    ("old", "new", "place", "cited"),
    [
        (
            "No loader exists. The ledger format stands in `pantry/format.txt`, line 4, read 2026-12-01.",
            "TBD",
            "the Problem section of W01",
            "**Source:** `PAN-META-S01-01-01-JarSurvey.md :: Ledger File Format`",
        ),
        ("| A diff stays small |", "|  |", "the Rationale of this Decisions row", "| P1 |"),
        ("| It is raw data |", "| TODO |", "the Reason of this Deferred row", "| `PAN-META-S01-01-01-JarSurvey.md :: *` |"),
    ],
    ids=["problem", "decision", "deferred"],
)
def test_body_citation_presence_fires_on_a_source_without_prose(tmp_path, capsys, old, new, place, cited):
    part = swap(SPRINT_PART, old, new)
    code, out = run(tmp_path, capsys, with_part(part))
    assert code == 1
    lines = findings(out, "body-citation-presence")
    assert len(lines) == 1 and place in lines[0], out
    number = next(n for n, line in enumerate(part.splitlines(), 1) if line.startswith(cited))
    assert f"{Path(KEYS['consolidated']).name}:{number}" in lines[0], out


@pytest.mark.parametrize("left", ["", "#### Problem\n\n", "#### Problem\n\n---\n\n"], ids=["missing", "empty", "break-only"])
def test_body_citation_presence_fires_once_for_each_source_line_of_an_item(tmp_path, capsys, left):
    part = swap(SPRINT_PART, "#### Problem\n\nNo writer exists.\n\n", left)
    code, out = run(tmp_path, capsys, with_part(part))
    assert code == 1
    lines = findings(out, "body-citation-presence")
    assert len(lines) == 2 and all("the Problem section of W02" in line for line in lines), out


def test_body_citation_presence_notes_a_part_that_names_no_source(tmp_path, capsys):
    part = swap(cut(REFERENCE_PART, "| ID | Decision |", "---\n\n## Conv"), "## Decisions\n\n", "## Decisions\n\nNone.\n\n")
    code, out = run(tmp_path, capsys, with_part(part))
    assert code == 0, out
    assert "body-citation-presence: no subject in XYZ-Consolidated-Context-Part-1-Alpha.md: the part names no source\n" in out


@pytest.mark.parametrize(
    "part",
    [
        "# XYZ Consolidated Context Part 1: Alpha\n\n## Rules\n\n**Scope:** sprint\n\nEvery reader checks the cache.\n",
        "# XYZ Consolidated Context Part 1: Alpha\n\n**Scope:** the cache rules only\n\n## Rules\n\nCheck the cache.\n",
    ],
    ids=["scope-below-the-header", "free-text-scope"],
)
def test_body_citation_presence_names_the_kind_of_an_older_part_with_no_source(tmp_path, capsys, part):
    code, out = run(tmp_path, capsys, with_part(part))
    assert code == 0, out
    assert "the part names no source. It was read as an older part" in out


def test_body_citation_presence_reads_the_scope_line_as_the_part_lint_does(tmp_path, capsys):
    """Code review: a comment behind the Scope value sent the part to the reader of an older part."""
    part = swap(SPRINT_PART, "**Scope:** sprint", "**Scope:** sprint <!-- ratified -->")
    code, out = run(tmp_path, capsys, with_part(swap(part, "No writer exists.", "TBD")))
    assert code == 1
    assert len(findings(out, "body-citation-presence")) == 2, out


def test_body_citation_presence_fires_beside_a_deferred_row_of_the_same_section(tmp_path, capsys):
    """Code review: a Deferred row takes the place of a citation. Beside one, it covers nothing."""
    part = swap(SPRINT_PART, "No writer exists.", "TBD")
    row = "| `PAN-META-S01-01-01-JarSurvey.md :: *` |"
    part = swap(part, row, "| `PAN-META-S01-01-01-JarSurvey.md :: The label Field` |")
    code, out = run(tmp_path, capsys, with_part(part))
    assert code == 1
    lines = findings(out, "body-citation-presence")
    assert len(lines) == 2 and "put a Deferred row in its place" in lines[0], out


# --------------------------------------------------------------------------- pre-extraction-step

ABSENT_STEP = ("2. Copy verbatim from EI §3 into the new file.", "2. Extract verbatim the rule text of §9 into the new file.")


def test_pre_extraction_step_fires_on_an_absent_section(tmp_path, capsys):
    code, out = run(tmp_path, capsys, edited(task1=ABSENT_STEP))
    assert code == 1
    lines = findings(out, "pre-extraction-step")
    assert len(lines) == 1 and lines[0].startswith("BLOCKER ") and "§9 is absent" in lines[0], out


def test_pre_extraction_step_warns_when_the_task_is_verification_aware(tmp_path, capsys):
    aware = (ABSENT_STEP[0], ABSENT_STEP[1] + " Run the pre-extraction check first.")
    code, out = run(tmp_path, capsys, edited(task1=aware))
    assert code == 2, out
    lines = findings(out, "pre-extraction-step")
    assert len(lines) == 1 and lines[0].startswith("WARNING ") and "verification-aware" in lines[0], out


def test_pre_extraction_step_repaired_is_clean(tmp_path, capsys):
    _code, out = run(tmp_path, capsys, edited())
    assert "pre-extraction-step: 1 subject(s), 0 finding(s)" in out


def test_pre_extraction_step_tests_existence_only(tmp_path, capsys):
    """A present section passes even when it carries none of the cited prose."""
    files = edited(task1=("2. Copy verbatim from EI §3 into", "2. Extract verbatim the eviction table of §2 into"))
    code, out = run(tmp_path, capsys, files)
    assert code == 0, out
    assert findings(out, "pre-extraction-step") == []
    assert "pre-extraction-step: 1 subject(s), 0 finding(s)" in out
