"""Tests for scripts/lint_execution_input.py.

Each rule has a fixture EI with the rule broken that produces the rule's exit
contract, and the same fixture repaired that exits 0 with no finding of that
rule. Fixtures are built under tmp_path. The base fixture is clean on all rules.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_execution_input as lint

SCRIPT = SCRIPTS / "lint_execution_input.py"

PART_1 = """# Demo Execution Input — Part 1: Header

**Sprint:** DEMO-S09
**Extracted from:** Spec #1 (Alpha-Source.md) [Tier 2], Spec #2 (Beta-Source.md) [Tier 1 raw]
**Tier 3: none produced.**
**Retention: 97 %** over the Tier 1 and Tier 2 source.

---

## Severity Vocabulary

| Tag | Meaning |
|---|---|
| `[WARNING]` | a warning the source raised |

## Section 1: Findings

The parser reads the `cache_key` input. [WARNING] applies to the cache.

**Note (cross-tier duplicate preserved):** This finding is cited in Spec #1 (Alpha-Source.md)
and in Spec #2 (Beta-Source.md). All citations retained.

## Data Quality Caveats

Nothing is caveated yet.

## Cross-References

| Section | Source | Source Section(s) |
|---|---|---|
| §1 | Spec #1 (Alpha-Source.md) | § Findings |
| §1 | Spec #2 (Beta-Source.md) | § Findings |
"""

PART_2 = """# Demo Execution Input — Part 2: More

## Section 2: More Findings

The second Part carries body text only.
"""

MASTER_PLAN = """# Demo Master Plan

## Global Source Map

The map lives in Part 2.
"""

MAP_PART_2 = """# Demo Master Plan — Part 2: Global Source Map

## Global Source Map

| # | Tier | Source File | ~Tokens |
|---|---|---|---|
| 1 | T2 | `Alpha-Source.md` | 100 |
| 2 | T1 | `…Beta-Source.md` | 100 |
| 3 | T1 | `Gamma-Source.md` | 100 |
"""

SPRINT_PLAN = """# Demo Sprint Plan

## Objective

Ship the demo cache tooling.

## Sessions

None yet.
"""

ORCHESTRATION = """# Demo Orchestration

## Success Criteria

- [ ] The cache tooling ships.
"""

TASK_FILE = """# Task: Demo

## Required Context

| Priority | File |
|---|---|
| 1 | the EI |

## Execution Steps

1. Docstring requirement: the cache helper cites Spec #1 and Spec #2 verbatim.
2. Grep the module for the Spec #1 and Spec #2 tokens.
3. The test fixture comment restates Spec #1 and Spec #2.

## Success Criteria

- [ ] The tool runs.
"""

SIGNOFF = """# Demo Sprint Signoff

- [ ] The cross-tier citations Spec #1 and Spec #2 pass the signoff grep.
"""

SOURCE_ALPHA = """# Alpha Source

The cache evicts entries on a schedule the owner sets.
"""


def build(tmp_path: Path, **overrides: str) -> tuple[Path, Path]:
    """Write a sprint folder and a Master Plan; return (sprint, master plan)."""
    files = {
        "plan/DEMO-Master-Plan.md": MASTER_PLAN,
        "plan/DEMO-Master-Plan-Part-2-GlobalSourceMap.md": MAP_PART_2,
        "plan/sprint/DEMO-S09-Sprint-Plan.md": SPRINT_PLAN,
        "plan/sprint/DEMO-S09-Execution-Input-Part-1-Header.md": PART_1,
        "plan/sprint/DEMO-S09-Execution-Input-Part-2-More.md": PART_2,
        "plan/sprint/Session-01-Demo/DEMO-S09-01-Orchestration.md": ORCHESTRATION,
        "plan/sprint/Session-01-Demo/DEMO-S09-01-01-Sonnet-Demo.md": TASK_FILE,
        "plan/sprint/Sprint-Signoff.md": SIGNOFF,
        "plan/sources/Alpha-Source.md": SOURCE_ALPHA,
        "plan/sources/Beta-Source.md": "# Beta Source\n\nPlain text.\n",
    }
    files.update({key.replace("__", "/"): value for key, value in overrides.items()})
    for relative, text in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return tmp_path / "plan" / "sprint", tmp_path / "plan" / "DEMO-Master-Plan.md"


PART_1_KEY = "plan__sprint__DEMO-S09-Execution-Input-Part-1-Header.md"
PART_2_KEY = "plan__sprint__DEMO-S09-Execution-Input-Part-2-More.md"
TASK_KEY = "plan__sprint__Session-01-Demo__DEMO-S09-01-01-Sonnet-Demo.md"
ORCH_KEY = "plan__sprint__Session-01-Demo__DEMO-S09-01-Orchestration.md"
PLAN_KEY = "plan__sprint__DEMO-S09-Sprint-Plan.md"


def run(tmp_path: Path, capsys: pytest.CaptureFixture[str], *extra: str, **overrides: str) -> tuple[int, str]:
    sprint, master = build(tmp_path, **overrides)
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(master), *extra])
    return code, capsys.readouterr().out


def finding_lines(out: str, word: str) -> list[str]:
    return [line for line in out.splitlines() if f" {word} " in line and line.split(" ", 1)[0] in {"BLOCKER", "WARNING", "ADVISORY"}]


def all_findings(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.split(" ", 1)[0] in {"BLOCKER", "WARNING", "ADVISORY"}]


# --------------------------------------------------------------------------- base and counts


def test_base_fixture_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys)
    assert code == 0, out
    assert all_findings(out) == []


def test_first_line_names_the_part_count(tmp_path, capsys):
    _code, out = run(tmp_path, capsys)
    assert out.splitlines()[0] == f"2 EI Parts read, {len(lint.RULES)} rules run"
    for rule in lint.RULES:
        assert any(line.startswith(f"{rule.word}: ") and "subject(s)" in line for line in out.splitlines())


def test_rules_list_holds_the_eight_word_ids():
    assert [rule.word for rule in lint.RULES][:8] == [
        "severity-vocabulary",
        "retention-band-class",
        "four-site-caveat",
        "hedge-preservation",
        "cross-tier-note",
        "retention-threshold",
        "spec-citation-pair",
        "count-claim",
    ]


def test_ranges_titled_skips_the_level_one_title():
    lines = ["# Demo Sessions Plan", "", "## Sessions", "", "| a |", "|---|", "| 1 |"]
    assert lint.ranges_titled(lines, re.compile("Sessions")) == [range(2, 7)]


def test_ranges_titled_leaves_out_a_nested_match():
    lines = ["# Demo", "", "## Budget", "", "### Budget rows", "", "| a |", "|---|", "| 1 |", "", "## Other"]
    assert lint.ranges_titled(lines, re.compile("Budget")) == [range(2, 10)]


def test_cross_reference_rows_read_each_nested_table_once():
    lines = [
        "# Demo Part",
        "",
        "## Cross-References",
        "",
        "### Cross-References, Part 1",
        "",
        "| Section | Source |",
        "|---|---|",
        "| §1 | Spec #1 |",
        "",
        "### Cross-References, Part 2",
        "",
        "| Section | Source |",
        "|---|---|",
        "| §2 | Spec #2 |",
    ]
    rows = lint._cross_reference_rows(lint.Doc(Path("Demo-Part.md"), lines))
    assert [(index, section) for index, section, _source in rows] == [(8, "§1"), (14, "§2")]


def test_tables_titled_reads_later_tables_with_the_same_header_only():
    lines = [
        "## Cross-References",
        "",
        "### Scripts",
        "",
        "| Section | Source |",
        "|---|---|",
        "| §1 | Spec #1 |",
        "",
        "### Tests",
        "",
        "| Section | Source |",
        "|---|---|",
        "| §2 | Spec #2 |",
        "",
        "### Legend",
        "",
        "| Flag | Meaning |",
        "|---|---|",
        "| A | open |",
    ]
    tables = lint.tables_titled(lines, re.compile("Cross-References"))
    assert [index for _header, rows in tables for index, _cells in rows] == [6, 12]


# --------------------------------------------------------------------------- Part-set reader


def test_parts_two_onward_need_no_header(tmp_path, capsys):
    """Part 2 has no Extracted from or Retention line, and its tag is covered by Part 1's heading."""
    part_2 = PART_2 + "\nA [WARNING] tag sits in Part 2.\n\n**Retention: 10 %** is not a header here.\n"
    code, out = run(tmp_path, capsys, **{PART_2_KEY: part_2})
    assert code == 0, out
    assert all_findings(out) == []


def test_part_order_is_numeric(tmp_path):
    sprint, _master = build(
        tmp_path,
        **{"plan__sprint__DEMO-S09-Execution-Input-Part-10-Late.md": "# Late\n\nText.\n"},
    )
    parts = lint.discover_parts(sprint)["DEMO-S09"]
    assert [num for num, _path in sorted(parts)] == [1, 2, 10]


def test_single_file_ei_is_part_one(tmp_path, capsys):
    sprint, master = build(tmp_path)
    (sprint / "DEMO-S09-Execution-Input-Part-2-More.md").unlink()
    (sprint / "DEMO-S09-Execution-Input-Part-1-Header.md").rename(sprint / "DEMO-S09-Execution-Input.md")
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(master)])
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("1 EI Parts read")
    assert code == 0, out


# --------------------------------------------------------------------------- exit 3


def test_no_ei_part_found_exits_3(tmp_path, capsys):
    sprint, master = build(tmp_path)
    for path in sprint.glob("*-Execution-Input-*.md"):
        path.unlink()
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(master)])
    captured = capsys.readouterr()
    assert code == 3
    assert captured.out.splitlines()[0] == f"0 EI Parts read, {len(lint.RULES)} rules run"
    assert "no *-Execution-Input" in captured.err


def test_unreadable_master_plan_exits_3(tmp_path, capsys):
    sprint, _master = build(tmp_path)
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(tmp_path / "missing.md")])
    assert code == 3
    assert "cannot read" in capsys.readouterr().err


def test_undecodable_part_exits_3(tmp_path, capsys):
    sprint, master = build(tmp_path)
    (sprint / "DEMO-S09-Execution-Input-Part-2-More.md").write_bytes(b"# Part 2\n\n\xff\xfe bad bytes\n")
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(master)])
    assert code == 3
    assert "cannot read" in capsys.readouterr().err


def test_empty_source_map_exits_3(tmp_path, capsys):
    sprint, master = build(tmp_path, **{"plan__DEMO-Master-Plan-Part-2-GlobalSourceMap.md": "# Part 2\n"})
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(master)])
    assert code == 3
    assert "no Global Source Map entries" in capsys.readouterr().err


def test_missing_master_plan_argument_exits_3(tmp_path, capsys):
    sprint, _master = build(tmp_path)
    assert lint.main(["--sprint", str(sprint)]) == 3


# --------------------------------------------------------------------------- severity-vocabulary (exit 1)


def test_severity_vocabulary_fires_without_the_heading(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **{PART_1_KEY: PART_1.replace("## Severity Vocabulary", "## Tags")})
    assert code == 1
    assert len(finding_lines(out, "severity-vocabulary")) == 1
    assert all_findings(out) == finding_lines(out, "severity-vocabulary")


def test_severity_vocabulary_repaired_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys)
    assert code == 0
    assert finding_lines(out, "severity-vocabulary") == []


# --------------------------------------------------------------------------- retention-band-class (exit 1)

GENERIC_HEADER = PART_1.replace(
    "**Tier 3: none produced.**", "**Tier 3: none produced.**\n**Band:** the generic 80–120 % retention band."
)
ALGORITHM_HEADER = PART_1.replace(
    "**Tier 3: none produced.**", "**Tier 3: none produced.**\n**Band:** the 95–120 % algorithm band."
)
ALGORITHM_PLAN = SPRINT_PLAN.replace("Ship the demo cache tooling.", "Design the ranking algorithm.")


def test_retention_band_class_fires_on_generic_band(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **{PART_1_KEY: GENERIC_HEADER, PLAN_KEY: ALGORITHM_PLAN})
    assert code == 1
    assert len(finding_lines(out, "retention-band-class")) == 1
    assert all_findings(out) == finding_lines(out, "retention-band-class")


def test_retention_band_class_repaired_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **{PART_1_KEY: ALGORITHM_HEADER, PLAN_KEY: ALGORITHM_PLAN})
    assert code == 0, out
    assert all_findings(out) == []


def test_retention_band_class_ignores_generic_band_without_keyword(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **{PART_1_KEY: GENERIC_HEADER})
    assert code == 0, out


# --------------------------------------------------------------------------- four-site-caveat (exit 1)

CLAIM = "\nThe `api_flag` field is UNCONFIRMED — not in the response.\n"
PART_1_CLAIM = PART_1.replace("## Data Quality Caveats", CLAIM + "\n## Data Quality Caveats")
PART_1_CLAIM_REPAIRED = PART_1_CLAIM.replace(
    "Nothing is caveated yet.", "`api_flag` is UNCONFIRMED: do not ship it."
)
ORCH_SITE = ORCHESTRATION + "- [ ] The schema omits `api_flag`.\n"
TASK_SITE = TASK_FILE + "- [ ] `api_flag` stays out of the schema.\n"
FOUR_SITES = {PART_1_KEY: PART_1_CLAIM_REPAIRED, ORCH_KEY: ORCH_SITE, TASK_KEY: TASK_SITE}


@pytest.mark.parametrize(
    ("broken", "missing"),
    [
        ({PART_1_KEY: PART_1_CLAIM}, "EI Data Quality Caveats"),
        ({ORCH_KEY: ORCHESTRATION}, "Orchestration success criterion"),
        ({TASK_KEY: TASK_FILE}, "task file Required Context or Success Criteria"),
    ],
)
def test_four_site_caveat_fires_on_each_missing_site(tmp_path, capsys, broken, missing):
    code, out = run(tmp_path, capsys, **{**FOUR_SITES, **broken})
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and missing in lines[0] and "api_flag" in lines[0]
    assert all_findings(out) == lines


def test_four_site_caveat_repaired_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **FOUR_SITES)
    assert code == 0, out
    assert all_findings(out) == []
    assert "four-site-caveat: 2 subject(s), 0 finding(s)" in out


def test_four_site_caveat_missing_caveats_names_placement(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **{**FOUR_SITES, PART_1_KEY: PART_1_CLAIM})
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and "the part with the most room under the size ceiling" in lines[0]
    assert "existing Data Quality Caveats section" in lines[0]
    assert "'Data Quality Caveats' in each heading" in lines[0]


def test_four_site_caveat_other_site_omits_placement(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **{**FOUR_SITES, ORCH_KEY: ORCHESTRATION})
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and "most room" not in lines[0]


def test_four_site_caveat_split_caveats_in_another_part_is_clean(tmp_path, capsys):
    split = PART_2 + "\n### Data Quality Caveats (Parts 1-2)\n\n`api_flag` is UNCONFIRMED: do not ship it.\n"
    code, out = run(tmp_path, capsys, **{**FOUR_SITES, PART_1_KEY: PART_1_CLAIM, PART_2_KEY: split})
    assert code == 0, out
    assert all_findings(out) == []


def test_four_site_caveat_fires_on_practice_callout(tmp_path, capsys):
    callout = "\n> [!practice] Caveat\n> The `api_flag` field is UNCONFIRMED.\n"
    part = PART_1_CLAIM_REPAIRED.replace("## Data Quality Caveats", callout + "\n## Data Quality Caveats")
    code, out = run(tmp_path, capsys, **{**FOUR_SITES, PART_1_KEY: part})
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and "[!practice]" in lines[0]


def test_four_site_caveat_constraint_callout_is_clean(tmp_path, capsys):
    callout = "\n> [!constraint] Caveat\n> The `api_flag` field is UNCONFIRMED.\n"
    part = PART_1_CLAIM_REPAIRED.replace("## Data Quality Caveats", callout + "\n## Data Quality Caveats")
    code, out = run(tmp_path, capsys, **{**FOUR_SITES, PART_1_KEY: part})
    assert code == 0, out


# The real header shape: a bold label, a subject phrase with a quoted parenthetical
# holding a semicolon, and no code span. The sites restate the claim without the marker.
PROSE_CLAIM = (
    '**Caveat:** the pair-9 survivor ("the gate files hold the rule; the sweep keeps the table") '
    "is UNCONFIRMED at its source. See §19.\n"
)
PROSE_PART_1 = PART_1.replace("**Tier 3: none produced.**", "**Tier 3: none produced.**\n" + PROSE_CLAIM.rstrip("\n"))
PROSE_PART_1_BROKEN = PROSE_PART_1.replace(
    "Nothing is caveated yet.", "The `other_item` field is UNCONFIRMED: keep it out."
)
PROSE_PART_1_REPAIRED = PROSE_PART_1.replace(
    "Nothing is caveated yet.", "The pair-9 survivor waits on a body read. No compress cuts either side."
)
PROSE_ORCH = ORCHESTRATION + "- [ ] No task compresses the pair-9 survivor before its decision record.\n"
PROSE_TASK = TASK_FILE + "- [ ] The pair-9 survivor decision record exists on disk.\n"
PROSE_SITES = {PART_1_KEY: PROSE_PART_1_REPAIRED, ORCH_KEY: PROSE_ORCH, TASK_KEY: PROSE_TASK}


def test_claim_key_takes_the_subject_phrase():
    line = PROSE_CLAIM.rstrip("\n")
    assert lint.claim_key(line, lint.marker_position(line)) == "pair-9 survivor"
    coded = "The `api_flag` field is UNCONFIRMED — not in the response."
    assert lint.claim_key(coded, lint.marker_position(coded)) == "api_flag"
    assert lint.claim_key("UNCONFIRMED: no subject.", 0) is None


def test_claim_key_takes_a_code_span_after_the_marker():
    line = "UNCONFIRMED: `hooks/deny-cd.py` runs before the deny list"
    assert lint.claim_key(line, lint.marker_position(line)) == "hooks/deny-cd.py"


def test_claim_key_rejects_a_short_subject():
    line = "It is UNCONFIRMED at its source."
    assert lint.claim_key(line, lint.marker_position(line)) is None
    assert lint.key_is_specific("CF-09 survivor") and lint.key_is_specific("cache item")
    assert not lint.key_is_specific("It") and not lint.key_is_specific("the box")


def test_carries_matches_whole_words_only():
    assert not lint.carries("commit with item", "it")
    assert lint.carries("The CF-09\tSurvivor stands.", "CF-09 survivor")
    assert not lint.carries("the CF-09 survivors", "CF-09 survivor")


def _claim_fixture(claim: str, caveat: str, site: str) -> dict[str, str]:
    part = PART_1.replace("## Data Quality Caveats", f"\n{claim}\n\n## Data Quality Caveats").replace(
        "Nothing is caveated yet.", caveat
    )
    return {
        PART_1_KEY: part,
        ORCH_KEY: ORCHESTRATION + f"- [ ] {site}\n",
        TASK_KEY: TASK_FILE + f"- [ ] {site}\n",
    }


SPAN_AFTER = "UNCONFIRMED: `hooks/deny-cd.py` runs before the deny list."


def test_four_site_caveat_span_after_marker_fires_when_sites_lack_it(tmp_path, capsys):
    """A caveats line with the word 'unconfirmed' no longer satisfies a claim keyed on its path."""
    sites = _claim_fixture(SPAN_AFTER, "Everything here stays unconfirmed until measured.", "The deny list ships.")
    code, out = run(tmp_path, capsys, **sites)
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and "'hooks/deny-cd.py'" in lines[0] and "EI Data Quality Caveats" in lines[0]


def test_four_site_caveat_span_after_marker_repaired_is_clean(tmp_path, capsys):
    sites = _claim_fixture(
        SPAN_AFTER, "The order of `hooks/deny-cd.py` waits on a probe.", "`hooks/deny-cd.py` order is probed."
    )
    code, out = run(tmp_path, capsys, **sites)
    assert code == 0, out
    assert finding_lines(out, "four-site-caveat") == []


def test_four_site_caveat_short_subject_is_unkeyable(tmp_path, capsys):
    """'It' would match 'with', 'item' and 'commit' on every site; the rule reports it instead."""
    sites = _claim_fixture("It is UNCONFIRMED at its source.", "The item ships with the commit.", "Commit it with the item.")
    code, out = run(tmp_path, capsys, **sites)
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and "unkeyable" in lines[0]


def test_four_site_caveat_specific_subject_repaired_is_clean(tmp_path, capsys):
    sites = _claim_fixture(
        "The cache item is UNCONFIRMED at its source.",
        "The cache item waits on a probe.",
        "The cache item stays out of the schema.",
    )
    code, out = run(tmp_path, capsys, **sites)
    assert code == 0, out
    assert finding_lines(out, "four-site-caveat") == []


def test_four_site_caveat_prose_claim_fires_when_caveats_lack_the_claim(tmp_path, capsys):
    """The caveats section carries the marker for another item, never this claim: the site is missing."""
    code, out = run(tmp_path, capsys, **{**PROSE_SITES, PART_1_KEY: PROSE_PART_1_BROKEN})
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and "'pair-9 survivor'" in lines[0] and "EI Data Quality Caveats" in lines[0]
    assert "Orchestration" not in lines[0] and "task file" not in lines[0]


@pytest.mark.parametrize(
    ("broken", "missing"),
    [({ORCH_KEY: ORCHESTRATION}, "Orchestration success criterion"), ({TASK_KEY: TASK_FILE}, "task file")],
)
def test_four_site_caveat_prose_claim_fires_on_other_missing_sites(tmp_path, capsys, broken, missing):
    code, out = run(tmp_path, capsys, **{**PROSE_SITES, **broken})
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and missing in lines[0]


def test_four_site_caveat_prose_claim_repaired_is_clean(tmp_path, capsys):
    """Every site restates the claim and none repeats the marker word."""
    code, out = run(tmp_path, capsys, **PROSE_SITES)
    assert code == 0, out
    assert finding_lines(out, "four-site-caveat") == []
    assert "four-site-caveat: 1 subject(s), 0 finding(s)" in out


def test_four_site_caveat_skips_mentions(tmp_path, capsys):
    mention = "\nPlace each UNCONFIRMED caveat at four sites, and never cite `UNCONFIRMED` as a claim.\n"
    part = PART_1.replace("## Data Quality Caveats", mention + "\n## Data Quality Caveats")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 0, out
    assert "four-site-caveat: 0 subject(s)" in out


# A source register: each row carries a verification status label, not a claim a task acts on.
REGISTER_ROWS = (
    "| Source | Status |\n"
    "|---|---|\n"
    "| Alpha paper | VERIFIED |\n"
    "| Beta paper | UNCONFIRMED |\n"
    "| Gamma paper | UNCONFIRMED — source never opened |\n"
)


def _with_table(heading: str, extra: str = "") -> str:
    section = f"\n## {heading}\n\n{REGISTER_ROWS}{extra}\n"
    return PART_1.replace("## Data Quality Caveats", section + "## Data Quality Caveats")


def test_four_site_caveat_register_table_yields_one_advisory_and_no_blocker(tmp_path, capsys):
    """(a) VERIFIED and UNCONFIRMED status rows under a Source Register heading are provenance."""
    code, out = run(tmp_path, capsys, **{PART_1_KEY: _with_table("Source Register")})
    assert code == 0, out
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 1 and lines[0].startswith("ADVISORY ") and "2 UNCONFIRMED table row(s)" in lines[0]
    assert not any(line.startswith("BLOCKER ") for line in all_findings(out))
    assert "four-site-caveat: 2 subject(s), 1 finding(s)" in out


@pytest.mark.parametrize("heading", ["Citation Register", "Literature Register", "Reference Register"])
def test_four_site_caveat_register_heading_names(tmp_path, capsys, heading):
    code, out = run(tmp_path, capsys, **{PART_1_KEY: _with_table(heading)})
    assert code == 0, out
    assert len(finding_lines(out, "four-site-caveat")) == 1


def test_four_site_caveat_same_table_under_another_heading_still_blocks(tmp_path, capsys):
    """(b) The register exclusion is keyed on the heading, not on the table's shape."""
    code, out = run(tmp_path, capsys, **{PART_1_KEY: _with_table("Contract Inventory")})
    assert code == 1
    lines = finding_lines(out, "four-site-caveat")
    assert len(lines) == 2 and all(line.startswith("BLOCKER ") for line in lines)


def test_four_site_caveat_register_prose_claim_is_still_keyed(tmp_path, capsys):
    """(c) A prose UNCONFIRMED line under the register heading, outside the table, keeps the BLOCKER path."""
    prose = "\nThe `api_flag` field is UNCONFIRMED — not in the response.\n"
    code, out = run(tmp_path, capsys, **{PART_1_KEY: _with_table("Source Register", prose)})
    assert code == 1
    blockers = [line for line in finding_lines(out, "four-site-caveat") if line.startswith("BLOCKER ")]
    assert len(blockers) == 1 and "'api_flag'" in blockers[0] and "EI Data Quality Caveats" in blockers[0]
    assert len(finding_lines(out, "four-site-caveat")) == 2  # the blocker and the register advisory


def test_four_site_caveat_register_does_not_hide_a_genuine_claim(tmp_path, capsys):
    """(d) A register table beside a task-dependent UNCONFIRMED claim with its sites missing still exits 1."""
    part = PART_1_CLAIM.replace(
        "## Data Quality Caveats", f"## Source Register\n\n{REGISTER_ROWS}\n## Data Quality Caveats"
    )
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 1
    blockers = [line for line in finding_lines(out, "four-site-caveat") if line.startswith("BLOCKER ")]
    assert len(blockers) == 1 and "'api_flag'" in blockers[0]
    assert len(finding_lines(out, "four-site-caveat")) == 2


# --------------------------------------------------------------------------- hedge-preservation (advisory, exit 0)

HEDGED_SOURCE = "# Alpha Source\n\nThe cache most likely evicts stale entries after ninety seconds of idle time.\n"
FLAT_EI = PART_1.replace(
    "## Data Quality Caveats",
    "The cache evicts stale entries after ninety seconds of idle time.\n\n## Data Quality Caveats",
)
HEDGED_EI = PART_1.replace(
    "## Data Quality Caveats",
    "The cache most likely evicts stale entries after ninety seconds of idle time.\n\n## Data Quality Caveats",
)


def _plan_root(tmp_path: Path) -> str:
    return str(tmp_path / "plan" / "sources")


def test_hedge_preservation_prints_candidate_and_exits_0(tmp_path, capsys):
    sprint, master = build(tmp_path, **{"plan__sources__Alpha-Source.md": HEDGED_SOURCE, PART_1_KEY: FLAT_EI})
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(master), "--plan-root", _plan_root(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    lines = finding_lines(out, "hedge-preservation")
    assert len(lines) == 1 and lines[0].startswith("ADVISORY") and "most likely" in lines[0]


def test_hedge_preservation_repaired_has_no_candidate(tmp_path, capsys):
    sprint, master = build(tmp_path, **{"plan__sources__Alpha-Source.md": HEDGED_SOURCE, PART_1_KEY: HEDGED_EI})
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(master), "--plan-root", _plan_root(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert all_findings(out) == []
    assert "hedge-preservation: 1 subject(s), 0 finding(s)" in out


def test_hedge_preservation_dated_measurement_resolves(tmp_path, capsys):
    resolved = FLAT_EI.replace("idle time.", "idle time (measured 2026-01-05).")
    sprint, master = build(tmp_path, **{"plan__sources__Alpha-Source.md": HEDGED_SOURCE, PART_1_KEY: resolved})
    code = lint.main(["--sprint", str(sprint), "--master-plan", str(master), "--plan-root", _plan_root(tmp_path)])
    assert code == 0
    assert all_findings(capsys.readouterr().out) == []


def test_hedge_preservation_skips_without_root(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **{"plan__sources__Alpha-Source.md": HEDGED_SOURCE, PART_1_KEY: FLAT_EI})
    assert code == 0
    assert "hedge-preservation: skipped: no source root" in out


# --------------------------------------------------------------------------- cross-tier-note (exit 1)


def test_cross_tier_note_fires_without_the_note(tmp_path, capsys):
    part = PART_1.replace("**Note (cross-tier duplicate preserved):**", "**Note:**")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 1
    lines = finding_lines(out, "cross-tier-note")
    assert len(lines) == 1 and "Spec #1, Spec #2" in lines[0]
    assert all_findings(out) == lines


def test_cross_tier_note_fires_when_note_omits_a_source(tmp_path, capsys):
    part = PART_1.replace("\nand in Spec #2 (Beta-Source.md).", ".")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 1
    assert len(finding_lines(out, "cross-tier-note")) == 1


def test_cross_tier_note_repaired_is_clean(tmp_path, capsys):
    code, out = run(tmp_path, capsys)
    assert code == 0
    assert "cross-tier-note: 1 subject(s), 0 finding(s)" in out


# --------------------------------------------------------------------------- retention-threshold (0, 2, 1)


@pytest.mark.parametrize(
    ("figure", "code", "severity"),
    [("90 %", 2, "WARNING"), ("80 %", 2, "WARNING"), ("79 %", 1, "BLOCKER"), ("70 %", 1, "BLOCKER")],
)
def test_retention_threshold_bands(tmp_path, capsys, figure, code, severity):
    part = PART_1.replace("**Retention: 97 %**", f"**Retention: {figure}**")
    got, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert got == code
    lines = finding_lines(out, "retention-threshold")
    assert len(lines) == 1 and lines[0].startswith(severity)
    assert all_findings(out) == lines


@pytest.mark.parametrize("figure", ["95 %", "97 %", "120 %"])
def test_retention_threshold_repaired_is_clean(tmp_path, capsys, figure):
    part = PART_1.replace("**Retention: 97 %**", f"**Retention: {figure}**")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 0
    assert finding_lines(out, "retention-threshold") == []


def test_retention_threshold_above_band_is_advisory(tmp_path, capsys):
    part = PART_1.replace("**Retention: 97 %**", "**Retention: 147 %**")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 0
    lines = finding_lines(out, "retention-threshold")
    assert len(lines) == 1 and lines[0].startswith("ADVISORY")


def test_retention_threshold_missing_line_warns(tmp_path, capsys):
    part = PART_1.replace("**Retention: 97 %** over the Tier 1 and Tier 2 source.\n", "")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 2
    assert "no 'Retention:' line" in out


def retention_bands_section() -> str:
    """Section 3.1 of the reference that is the one home of the retention bands."""
    reference = SCRIPTS.parent / "references" / "ei-fidelity.md"
    text = reference.read_text(encoding="utf-8")
    return text.split("### 3.1 ", 1)[1].split("#### Reviewer Check 003", 1)[0]


def test_retention_thresholds_match_the_band_table():
    section = retention_bands_section()
    assert f"| below {lint.BLOCK_RATIO:.2f} | BLOCKER" in section
    assert f"| {lint.BLOCK_RATIO:.2f} to below {lint.PASS_RATIO:.2f} | WARNING" in section
    assert f"| {lint.PASS_RATIO:.2f} or more | PASS" in section
    assert f"| above {lint.INVESTIGATE_RATIO:.2f} | ADVISORY" in section


def test_both_band_tables_name_the_formula():
    headers = [line for line in retention_bands_section().splitlines() if "EI + Deferred over primary" in line]
    assert [line.split("|")[1].strip() for line in headers] == [
        "Retention (tokens, EI + Deferred over primary sources)",
        "Sprint type",
    ]


def test_no_sprint_type_band_starts_below_the_blocker_line():
    section = retention_bands_section()
    lows = [int(low) for low in re.findall(r"^> \| [^|]+\| (\d+)–\d+%", section, re.MULTILINE)]
    assert len(lows) == 4
    assert min(lows) >= round(lint.BLOCK_RATIO * 100)


# --------------------------------------------------------------------------- spec-citation-pair (exit 1)


@pytest.mark.parametrize(
    "broken",
    [
        "| §1 | Spec #2 (Alpha-Source.md) | § Findings |",  # number paired with the wrong file
        "| §1 | Spec #9 (Alpha-Source.md) | § Findings |",  # number absent from the map
        "| §1 | Spec #2 | § Findings |",  # bare token
    ],
)
def test_spec_citation_pair_fires(tmp_path, capsys, broken):
    part = PART_1.replace("| §1 | Spec #2 (Beta-Source.md) | § Findings |", broken)
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 1
    assert len(finding_lines(out, "spec-citation-pair")) == 1


def test_spec_citation_pair_fires_on_extracted_from_line(tmp_path, capsys):
    part = PART_1.replace("Spec #2 (Beta-Source.md) [Tier 1 raw]", "Spec #3 (Beta-Source.md) [Tier 1 raw]")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 1
    lines = finding_lines(out, "spec-citation-pair")
    assert len(lines) == 1 and ":4 " in lines[0]


def test_spec_citation_pair_repaired_is_clean(tmp_path, capsys):
    """The base resolves Spec #2 through the elided map name, read from the Part 2 sibling."""
    code, out = run(tmp_path, capsys)
    assert code == 0
    assert "spec-citation-pair: 4 subject(s), 0 finding(s)" in out


MAP_PART_2_KEY = "plan__DEMO-Master-Plan-Part-2-GlobalSourceMap.md"
MAP_PART_2_CAPTURE = MAP_PART_2 + "| 4 | T1 | `capture.json` | 100 |\n"


def _capture_overrides(citation: str) -> dict[str, str]:
    """A map holding a non-markdown Tier 1 source, and an EI whose Extracted from line cites `citation`."""
    part = PART_1.replace(
        "Spec #2 (Beta-Source.md) [Tier 1 raw]",
        f"Spec #2 (Beta-Source.md) [Tier 1 raw], {citation} [Tier 1 raw]",
    )
    return {MAP_PART_2_KEY: MAP_PART_2_CAPTURE, PART_1_KEY: part}


def test_spec_citation_pair_accepts_a_non_markdown_source(tmp_path, capsys):
    code, out = run(tmp_path, capsys, **_capture_overrides("Spec #4 (capture.json)"))
    assert code == 0
    assert "spec-citation-pair: 5 subject(s), 0 finding(s)" in out


@pytest.mark.parametrize(
    "citation",
    [
        "Spec #4 (other.json)",  # right number, wrong file
        "Spec #2 (capture.json)",  # right file, wrong number
    ],
)
def test_spec_citation_pair_non_markdown_mismatch_fires(tmp_path, capsys, citation):
    code, out = run(tmp_path, capsys, **_capture_overrides(citation))
    assert code == 1
    assert len(finding_lines(out, "spec-citation-pair")) == 1


def test_spec_citation_pair_bare_token_message_is_extension_neutral(tmp_path, capsys):
    broken = "| §1 | Spec #2 | § Findings |"
    part = PART_1.replace("| §1 | Spec #2 (Beta-Source.md) | § Findings |", broken)
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 1
    lines = finding_lines(out, "spec-citation-pair")
    assert len(lines) == 1 and "is not followed by '(filename)'" in lines[0]


# --------------------------------------------------------------------------- count-claim (advisory, exit 0)


def test_count_claim_prints_candidate_and_exits_0(tmp_path, capsys):
    task = TASK_FILE + "\nRead columns 5 to 9 of the table.\n"
    code, out = run(tmp_path, capsys, **{TASK_KEY: task})
    assert code == 0
    lines = finding_lines(out, "count-claim")
    assert len(lines) == 1 and lines[0].startswith("ADVISORY") and "columns 5" in lines[0]


def test_count_claim_repaired_has_no_candidate(tmp_path, capsys):
    task = TASK_FILE + "\nRead columns 5 to 9 of the table (EI §2).\n"
    code, out = run(tmp_path, capsys, **{TASK_KEY: task})
    assert code == 0
    assert all_findings(out) == []
    assert "count-claim: 1 subject(s), 0 finding(s)" in out


def test_count_claim_inside_the_ei_is_not_a_candidate(tmp_path, capsys):
    part = PART_2 + "\nThe table has columns 5 to 9.\n"
    code, out = run(tmp_path, capsys, **{PART_2_KEY: part})
    assert code == 0
    assert finding_lines(out, "count-claim") == []


# --------------------------------------------------------------------------- header-counters (exit 2)

PART_1_ANCHOR = "**Sprint:** DEMO-S09\n"
PART_2_ANCHOR = "# Demo Execution Input — Part 2: More\n\n"


def _with_source_lines(part: str, anchor: str, figure: str) -> str:
    """`part` with a 'Source lines:' header line stating `figure`, under its `anchor` line."""
    return part.replace(anchor, f"{anchor}**Source lines:** 1,000 → Extracted: {figure}\n", 1)


# The line counts of both Parts once Part 1 carries the header line.
PART_1_LINES = _with_source_lines(PART_1, PART_1_ANCHOR, "0").count("\n")
PART_2_LINES = PART_2.count("\n")


@pytest.mark.parametrize("extra", ["", "Text copied from a PDF keeps a form\x0cfeed and a line\u2028separator.\n"])
def test_header_counters_matching_figure_is_clean(tmp_path, capsys, extra):
    """The count is the newline count measure_files.py reports, whatever else a line holds."""
    body = PART_1 + extra
    lines = _with_source_lines(body, PART_1_ANCHOR, "0").count("\n")
    part = _with_source_lines(body, PART_1_ANCHOR, str(lines))
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 0, out
    assert all_findings(out) == []
    assert "header-counters: 1 subject(s), 0 finding(s)" in out


def test_header_counters_stale_figure_warns_with_measured_count(tmp_path, capsys):
    part = _with_source_lines(PART_1, PART_1_ANCHOR, "999")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 2, out
    lines = finding_lines(out, "header-counters")
    assert len(lines) == 1 and lines[0].startswith("WARNING"), out
    assert "999" in lines[0]
    assert f"this Part has {PART_1_LINES} lines" in lines[0]
    assert f"the whole EI has {PART_1_LINES + PART_2_LINES}" in lines[0]


def test_header_counters_accepts_the_whole_ei_total(tmp_path, capsys):
    part = _with_source_lines(PART_1, PART_1_ANCHOR, f"{PART_1_LINES + PART_2_LINES:,}")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 0, out
    assert "header-counters: 1 subject(s), 0 finding(s)" in out


def test_header_counters_reads_a_part_two_header(tmp_path, capsys):
    part = _with_source_lines(PART_2, PART_2_ANCHOR, "999")
    code, out = run(tmp_path, capsys, **{PART_2_KEY: part})
    assert code == 2, out
    lines = finding_lines(out, "header-counters")
    assert len(lines) == 1 and "Part-2-More.md:" in lines[0], out


def test_header_counters_no_line_is_no_subject(tmp_path, capsys):
    code, out = run(tmp_path, capsys)
    assert code == 0, out
    assert "header-counters: 0 subject(s), 0 finding(s)" in out


@pytest.mark.parametrize("figure", ["~1,900", "1.9K", "1900K", "280-300", "280 – 300", "63%"])
def test_header_counters_non_numeric_figure_is_a_note(tmp_path, capsys, figure):
    """An estimate, an abbreviation, a range or a percentage states no line count."""
    part = _with_source_lines(PART_1, PART_1_ANCHOR, figure)
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 0, out
    assert all_findings(out) == []
    note = next(line for line in out.splitlines() if line.startswith("header-counters: ") and "no figure" in line)
    assert "Part-1-Header.md" in note
    assert "header-counters: 0 subject(s), 0 finding(s)" in out


# --------------------------------------------------------------------------- aggregation and process


def test_blocker_outranks_warning(tmp_path, capsys):
    part = PART_1.replace("**Retention: 97 %**", "**Retention: 90 %**").replace("## Severity Vocabulary", "## Tags")
    code, out = run(tmp_path, capsys, **{PART_1_KEY: part})
    assert code == 1
    assert finding_lines(out, "retention-threshold") and finding_lines(out, "severity-vocabulary")


def test_fresh_interpreter_run_prints_count_first(tmp_path):
    sprint, master = build(tmp_path)
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--sprint", str(sprint), "--master-plan", str(master)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines()[0] == f"2 EI Parts read, {len(lint.RULES)} rules run"
    assert proc.stderr == ""
