"""Pair-contract lint: at most one labelled WRONG per section of every reference.

Every ``##`` to ``####`` section of every ``references/*.md`` file holds at
most one labelled WRONG outside fenced code. A section listed in
``PAIR_EXEMPTIONS`` may hold no more than its recorded count, and an entry
whose section measures one or fewer fails as stale until it is removed.

Fence rule (literal): a line whose first non-whitespace characters are three
backticks toggles the fence, so a ``> `` callout fence does not hide a label.
Sections come from ``markdown_parser.extract_headings``, which applies the same
rule. A four-backtick block holding a three-backtick block flips the state, and
``~~~`` is never a fence.

A label line matches ``^\\s*>?\\s*(\\*\\*)?WRONG\\b`` or ``\\bWRONG\\s*[—:-]``.
A label counts once per line, and heading lines are not scanned. The text
before the first heading is the ``(preamble)`` section.

The references directory comes from ``PAIR_CONTRACT_REFS_DIR`` when it is set,
else ``plugins/planwise/references`` resolved from this file. The stale check
for an exempted file that is missing runs only when the variable is unset.

Two planted arms (a failing form and a passing form) feed ``measure`` a literal
text. Each holds two labels, and each label fits one pattern only. The arms do
not cover a ``#####`` heading or the lead-in sentence.
"""

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from markdown_parser import extract_headings

_OVERRIDE = os.environ.get("PAIR_CONTRACT_REFS_DIR")
REFS_DIR = (
    Path(_OVERRIDE)
    if _OVERRIDE
    else Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "references"
)

PREAMBLE = "(preamble)"
_LABEL_RES = (
    re.compile(r"^\s*>?\s*(\*\*)?WRONG\b"),
    re.compile(r"\bWRONG\s*[—:-]"),
)

# Sections that held more than one WRONG label outside fences when measured.
# A compress task removes its entries in its own write-set. An entry whose
# section now measures at most 1 fails as STALE until removed. A new section
# with two labels is the author's regression, never an entry added without a
# recorded reason.
PAIR_EXEMPTIONS = {
    ("execution-time-binding-rules.md", "## 19. Narrow Fix Reveals a Systemic Gap — Bounded Temp Fix That Seeds the Deferred Discovery (BINDING)"): 2,  # @ becccfe (2026-10-20)
    ("exit-criteria-fidelity.md", "#### 16.3 Extension — BLI-Cited Audit-Anchor Re-Verification"): 2,  # @ becccfe (2026-10-20)
    ("lessons-curate-workflow.md", "## 7. Constraints"): 3,  # @ becccfe (2026-10-20)
    ("lessons-promote-batch-workflow-Part-2-DraftAndWrite.md", "### 5.1a The delegated path (drafting dispatched to an authoring agent)"): 2,  # @ becccfe (2026-10-20)
    ("lessons-promote-batch-workflow-Part-2-DraftAndWrite.md", "### 5.2 The self-containment principle (BINDING)"): 4,  # @ becccfe (2026-10-20)
    ("lessons-promote-batch-workflow-Part-2-DraftAndWrite.md", "## 10. Constraints"): 8,  # @ becccfe (2026-10-20)
    ("read-confirm-act-protocol.md", "### 1.2 Structural Findings Beyond Literal Scope"): 2,  # @ becccfe (2026-10-20)
    ("read-confirm-act-protocol.md", "#### Audit-Trail Requirement"): 2,  # @ becccfe (2026-10-20)
    ("review-classification.md", "## The Three Claims in a Finding"): 3,  # @ becccfe (2026-10-20)
    ("scaffolding-hygiene-Part-2-DerivationAndParallelism.md", "## 16. Declared Parallelism Requires a Computed Write-Set Intersection"): 3,  # @ becccfe (2026-10-20)
    ("session-execution-protocol.md", "### 6.1 A Refactor's Blast Radius Exceeds Its Edit Set"): 2,  # @ becccfe (2026-10-20)
    ("session-plan-requirements.md", "### Scaffolding Phase Requirements (Plan Writing)"): 3,  # @ becccfe (2026-10-20)
    ("task-content-fidelity.md", "### 9.A.8 Token Saver Large-File Ladder"): 2,  # @ becccfe (2026-10-20)
    ("task-content-fidelity.md", "### 9.A.14 Measure every Required Context row at scaffold close"): 2,  # @ becccfe (2026-10-20)
    ("task-file-and-tracking-requirements.md", "### Task File Template"): 3,  # @ becccfe (2026-10-20)
}


def measure(content: str) -> list[tuple[str, int]]:
    """Return ``(heading text, WRONG label count)`` per section, in file order."""
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    starts = {h.line: h.raw for h in extract_headings(content) if 2 <= h.level <= 4}
    sections = [[PREAMBLE, 0]]
    in_fence = False
    for idx, line in enumerate(lines, start=1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if idx in starts:
            sections.append([starts[idx], 0])
            continue
        if any(rx.search(line) for rx in _LABEL_RES):
            sections[-1][1] += 1
    return [(heading, count) for heading, count in sections]


def _corpus() -> dict[str, list[tuple[str, int]]]:
    return {p.name: measure(p.read_bytes().decode("utf-8")) for p in sorted(REFS_DIR.glob("*.md"))}


CORPUS = _corpus() if REFS_DIR.is_dir() else {}


def test_refs_dir_holds_markdown():
    print(f"PAIR_CONTRACT_REFS_DIR -> {REFS_DIR}")
    assert REFS_DIR.is_dir(), f"references directory not found: {REFS_DIR}"
    assert CORPUS, f"no *.md files in {REFS_DIR}"


def test_unexempted_sections_hold_at_most_one_wrong_label():
    failures = [
        f"FAIL {name} § {heading}: {count} WRONG labels, limit 1"
        for name, sections in CORPUS.items()
        for heading, count in sections
        if count > 1 and (name, heading) not in PAIR_EXEMPTIONS
    ]
    if failures:
        pytest.fail("\n".join(failures), pytrace=False)


def test_exempted_sections_do_not_exceed_recorded_count():
    failures = [
        f"EXCEEDS EXEMPTION {name} § {heading}: {count} > {PAIR_EXEMPTIONS[(name, heading)]}"
        for name, sections in CORPUS.items()
        for heading, count in sections
        if (name, heading) in PAIR_EXEMPTIONS and count > PAIR_EXEMPTIONS[(name, heading)]
    ]
    if failures:
        pytest.fail("\n".join(failures), pytrace=False)


def test_no_stale_exemptions():
    failures = []
    for name, heading in PAIR_EXEMPTIONS:
        if name not in CORPUS:
            if _OVERRIDE:
                continue
            measured = 0
        else:
            measured = max((c for h, c in CORPUS[name] if h == heading), default=0)
        if measured <= 1:
            failures.append(f"STALE EXEMPTION {name} § {heading}: measures {measured}, remove the entry")
    if failures:
        pytest.fail("\n".join(failures), pytrace=False)


# Planted arms: a literal text, with no callout mark and no outer fence around it.
# Each holds two labels, and each label fits one pattern only: the first
# (`> **WRONG** (x):`) fits the line-start pattern, the second (`> text WRONG: y`)
# fits the dash-or-colon pattern.
FAILING_ARM = """\
## Shell Commands an Artifact Emits
...
> [!constraint] A Substitution-class instruction in a task template
> **WRONG** (x):
> [!constraint] A Template-class exemplar carrying a shell verb
> text WRONG: y
"""
PASSING_ARM = """\
## Shell Commands an Artifact Emits
...
### A Substitution-Class Instruction
The runner is told to search files now, and a dedicated tool covers the act.
> [!constraint] ...
> **WRONG** (x):
### A Template-Class Exemplar
The string is emitted into an artifact, and every artifact built from it copies the shape.
> [!constraint] ...
> text WRONG: y
"""
ARMS = {
    "failing": (
        FAILING_ARM,
        [(PREAMBLE, 0), ("## Shell Commands an Artifact Emits", 2)],
    ),
    "passing": (
        PASSING_ARM,
        [
            (PREAMBLE, 0),
            ("## Shell Commands an Artifact Emits", 0),
            ("### A Substitution-Class Instruction", 1),
            ("### A Template-Class Exemplar", 1),
        ],
    ),
}


@pytest.mark.parametrize("arm", sorted(ARMS))
def test_measure_counts_planted_labels(arm):
    text, expected = ARMS[arm]
    assert measure(text) == expected


@pytest.mark.parametrize("index", range(len(_LABEL_RES)))
@pytest.mark.parametrize("arm", sorted(ARMS))
def test_each_arm_needs_every_label_pattern(arm, index, monkeypatch):
    text, expected = ARMS[arm]
    kept = tuple(rx for n, rx in enumerate(_LABEL_RES) if n != index)
    monkeypatch.setitem(measure.__globals__, "_LABEL_RES", kept)
    assert measure(text) != expected
