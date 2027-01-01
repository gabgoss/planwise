"""The Orchestration `**Prerequisite:**` line asks only for sessions whose result the session uses.

Pins the template marker, its fill by the build, and the four places that state the rule.
"""

import copy
import re
import shutil
from pathlib import Path

import dispatch_preflight
import plan_dependencies
import plan_preflight
import scaffold_plan

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
TEMPLATES = PLUGIN / "templates"
HEADER = "**Prerequisite:**"
FIRST_WORDS = "previous sessions whose results this session uses"


def _read(path):
    return path.read_text(encoding="utf-8")


def _between(text, start, end):
    first = text.index(start)
    return text[first:text.index(end, first + len(start))]


def _reference_item():
    text = _read(PLUGIN / "references" / "task-file-and-tracking-requirements.md")
    section = text[text.index("**Cross-layer Depends On reconciliation:**"):]
    return next(line for line in section.splitlines() if line.startswith("3. "))


def _check_s03():
    text = _read(PLUGIN / "agents" / "structural-reviewer.md")
    return _between(text, "### Check S03", "### Check S04")


def _hygiene_section_6():
    text = _read(PLUGIN / "references" / "scaffolding-hygiene.md")
    return _between(text, "\n## 6. ", "\n## 7. ")


def _rendered_line(templates):
    spec = copy.deepcopy(plan_preflight.INVENTORY_SPEC)
    spec["sprints"][0]["sessions"][0]["prerequisite"] = "INV-S01-01 COMPLETE"
    files = scaffold_plan.render_all(spec, templates)[0]
    (body,) = [text for path, text in files.items() if str(path).endswith("-Orchestration.md")]
    (line,) = [line for line in body.splitlines() if line.startswith(HEADER)]
    return line


def _verdict(orchestration, tasks):
    """Apply the three detection steps of Check S03, with the patterns the check ships."""
    patterns = re.findall(r"`(\^[^`]+)`", _check_s03())
    assert len(patterns) == 3, patterns
    none_line, cross_entry, complete_line = (re.compile(p, re.MULTILINE) for p in patterns)
    if none_line.search(orchestration):
        return "ERROR" if any(cross_entry.search(task) for task in tasks) else "pass"
    return "pass" if complete_line.search(orchestration) else "ERROR"


def _orchestration(line):
    head = "# Session Orchestration\n\n**Status:** PLANNED\n"
    return head + (f"{HEADER} {line}\n" if line is not None else "")


def _task(depends):
    return f"# Task\n\n**Depends On:** {depends}\n**Output:** `x.md`\n"


def test_template_line_asks_for_used_results():
    text = _read(TEMPLATES / "orchestration.md")
    (line,) = [line for line in text.splitlines() if line.startswith(HEADER)]
    assert line.startswith(f"{HEADER} {{{FIRST_WORDS}")
    assert "previous session or sprint" not in text


def test_build_fills_the_line():
    assert _rendered_line(TEMPLATES) == f"{HEADER} INV-S01-01 COMPLETE"


def test_reference_item_names_the_readable_forms():
    item = _reference_item()
    for needle in ("`None`", "`Session-NN`", "list of sprints", "`scripts/plan_dependencies.py`"):
        assert needle in item, needle
    assert "no parseable set" not in item


def test_render_test_can_fail(tmp_path):
    templates = tmp_path / "templates"
    shutil.copytree(TEMPLATES, templates)
    target = templates / "orchestration.md"
    data = target.read_bytes()
    old = b"{previous sessions whose"
    assert data.count(old) == 1
    target.write_bytes(data.replace(old, b"{earlier sessions whose"))
    assert "FILL" in _rendered_line(templates)


def test_check_s03_passes_a_correct_line():
    cases = (
        ("None", ("01, 02", "None")),
        ("none", ("01, 02", "None")),
        ("INV-S01-01 COMPLETE", ("cross-sprint: INV-S01-01-02",)),
        ("Sprint 01 session COMPLETE", ("cross-sprint: INV-S01-01-02",)),
    )
    for line, depends in cases:
        assert _verdict(_orchestration(line), [_task(d) for d in depends]) == "pass", line
    # The task template puts a comment on the Depends On line. It is no entry.
    commented = _task("-  <!-- use cross-session: or cross-sprint: here -->")
    assert _verdict(_orchestration("None"), [commented]) == "pass"
    # A typed plan writes bare session ids, without the word COMPLETE.
    assert _verdict(_orchestration("INV-S01-01, INV-S01-02"), [commented]) == "pass"
    # A sprint or session name needs no word COMPLETE either.
    for line in ("Sprints 01-03", "Sprint-01 done", "Session-02 of Sprint-01"):
        assert _verdict(_orchestration(line), [commented]) == "pass", line
    quoted ="# Session Orchestration\n\n> **Prerequisite:** Sprint-01 COMPLETE (the parser exists).\n"
    assert _verdict(quoted, [_task("cross-sprint: INV-S01-01-02")]) == "pass"


def test_check_s03_reports_a_wrong_line():
    cases = (
        ("None", "01, cross-sprint: INV-S01-01-02"),
        ("None", "cross-session: INV-S02-01-02"),
        ("the parser exists", "None"),
        (None, "None"),
    )
    for line, depends in cases:
        assert _verdict(_orchestration(line), [_task(depends)]) == "ERROR", (line, depends)


def test_four_places_agree_and_the_examples_are_readable():
    agent = _read(PLUGIN / "agents" / "structural-reviewer.md")
    (checklist,) = [line for line in agent.splitlines() if line.startswith("- [ ]") and line.endswith("(S03)")]
    catalog = _read(PLUGIN / "references" / "error-pattern-catalog.md")
    (row,) = [line for line in catalog.splitlines() if line.startswith("| 32 |")]
    for place in (checklist, _check_s03(), _hygiene_section_6(), row):
        for needle in ("None", "cross-sprint:", "cross-session:"):
            assert needle in place, (needle, place[:80])

    found = []
    for source in (_reference_item(), _check_s03(), _hygiene_section_6()):
        # The example runs from the header up to the closing backtick or the line end.
        texts = [t for t in re.findall(r"\*\*Prerequisite:\*\* ([^`\n]*)", source) if "COMPLETE (" in t]
        found.append(texts)
    assert [len(texts) for texts in found] == [1, 3, 1], found

    values = {"{Abbrev}": "PNT", "{XX}": "01", "{YY}": "01", "{NN-1}": "01", "{N-1}": "01",
              "{what must exist}": "the parser exists", "…": "the parser exists"}
    def fill(text):
        for name, value in values.items():
            text = text.replace(name, value)
        return text

    for text in [fill(t) for texts in found for t in texts]:
        assert plan_dependencies._PLAIN_RE.fullmatch(text), text
    for text in ("PNT-S01-02 COMPLETE (the ledger exists), PNT-S01-03 COMPLETE", "PNT-S01-01, PNT-S01-02"):
        assert plan_dependencies._PLAIN_RE.fullmatch(text), text
    for text in (
        "PNT-S01-01 COMPLETE — the parser exists",
        "PNT-S01-02 COMPLETE (all parser tests pass)",
        "PNT-S01-02 COMPLETE (the ledger and both readers exist)",
    ):
        assert not plan_dependencies._PLAIN_RE.fullmatch(text), text
    item = _reference_item()
    for needle in ("one line", "`all`", "`both`", "`each`", "`other`", "`before`"):
        assert needle in item, needle

    # A plan copies the fenced example as a whole, so the reader must read it as a whole.
    (fence,) = re.findall(r"^> ```markdown\n(.*?)^> ```$", _hygiene_section_6(), re.MULTILINE | re.DOTALL)
    example = fill("".join(re.sub(r"^> ?", "", line) for line in fence.splitlines(keepends=True)))
    (header,) = [line for line in example.splitlines() if line.startswith(HEADER)]
    value, following = dispatch_preflight.header_field(example, "Prerequisite")
    assert value == header[len(HEADER):].strip()
    assert not plan_dependencies.runs_on(following), following
