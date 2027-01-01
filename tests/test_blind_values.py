"""Tests for scripts/blind_values.py: the one spelling of a withheld value, and the blind check that asks for it."""

import re
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import blind_values as bv
import dispatch_preflight as dp
from test_dispatch_preflight import Blind as Old
from test_spawn_clauses import Blind, accept, empty
from test_spawn_prompt import (  # noqa: F401  -- pytest takes the fixtures `built` and `run` from here
    FIRST,
    ORCHESTRATION,
    SECOND,
    built_fixture,
    run_fixture,
)


@pytest.mark.parametrize(("value", "text", "shown"), [
    ("37/40", "It found **37**/40 rows", True), ("37/40", "It found **37**/**40** rows", True), ("**37/40**", "37/40", True), ("37/40", "37/400", False),
    ("reject", "Reject it", True), ("Reject", "they rejected it", False), ("reject", "_reject_ or __Reject__.", True), ("main", 'if __name__ == "__main__":', False),
    ("512 MB", "512MB", True), ("512MB", "at most 512 mb here", True), ("512 MB", "**512** MB", True), ("512 MB", "**512**MB", True), ("512", "512MB", True), ("512 MB", "1512MB", False),
    ("37%", "37 % of it", True), ("4127", "4,127 rows", True), ("4,127 rows", "4127rows", True), ("4127", "41270 or 1.4127MB", False), ("23", "2*3", False),
    ("src/**/*.py", "see `src/**/*.py`", True), ("src/*.py", "docs/*.md and src/*.py", True), ("row_count", "row count", False), ("0a1b2c3", "0A1B2C3", True), ("", "none", False)])
def test_a_value_is_shown_in_each_spelling(value, text, shown):
    assert bv.is_shown(value, text) is shown


@pytest.mark.parametrize(("written", "value"), [
    ("**37**/40", "37/40"), ("37/**40**", "37/40"), ("**37/40** rows", "37/40 rows"), ("src/** and lib/**", "src/** and lib/**"), ("`**/foo` and `bar/**`", "**/foo and bar/**"), ("37**", "37")])
def test_a_recorded_value_loses_its_bold_marks_and_a_glob_keeps_its_stars(written, value):
    assert bv.recorded_value(f" {written} (scaffold 36; x at abc; 2030-01-15)") == value


@pytest.mark.parametrize(("value", "known"), [("none", False), ("**None**", False), ("n/a", False), ("-", False), ("**", False), ("0", True), ("no", True), ("none of 12", True)])
def test_a_value_that_any_text_holds_cannot_be_compared(value, known):
    assert bv.is_comparable(value) is known


def test_a_quote_has_six_words_in_their_order():
    finding = "- The parser drops the last row, and nobody sees it."
    assert bv.quotes("yes: the **parser** drops the last row", [finding])
    assert not bv.quotes("the parser drops the last page of the row", [finding]) and not bv.quotes("a b c d e f g", ["a b c d e f g"]) and not bv.quotes("", [finding])


# ---------------------------------------------------------------- the blind check over a session with a fields copy

def recorded(run, value, *lines):
    blind = Blind(run, "census:rows")
    run.record(f"- CENSUS `rows` = {value} (scaffold 2; x at abc; 2030-01-15)")
    for line in lines:
        blind.add(line)
    return blind


def report(blind, *extra):
    blind.run.capsys.readouterr()
    code = dp.main(["blind", "--candidate", str(blind.task), "--recovery", str(blind.run.recovery), *extra])
    return code, blind.run.capsys.readouterr().out.splitlines()


@pytest.mark.parametrize(("value", "line", "opening"), [
    ("**37**/40", "The rows: 37/40", "holds: "), ("37/40", "The rows: **37**/40", "holds: "), ("discard", "Discard this row", "holds: "), ("512 MB", "It needs 512MB", "holds: "),
    ("512 MB", "It needs 1512MB", None)])
def test_the_check_finds_a_value_in_each_spelling(run, value, line, opening):
    code, lines = report(recorded(run, value, line))
    held = [row for row in lines if row.startswith("holds: ")]
    assert (code, bool(held)) == (int(opening is not None), opening is not None), lines


def test_each_recorded_value_of_a_name_counts(run):
    blind = recorded(run, "4127", "Mind the 5813 rows, or 4127")
    run.record("- CENSUS `rows` = 5813 (scaffold 2; x at abd; 2030-01-16)")
    blind.task.write_text(blind.task.read_text(encoding="utf-8").replace(", or 4127", ""), encoding="utf-8")
    assert report(blind)[0] == 1


@pytest.mark.parametrize("value", ["none", "**None**", "n/a", "-"])
def test_a_value_that_nobody_can_compare_stops_the_check_until_it_is_accepted(run, value):
    blind = recorded(run, value)
    code, lines = report(blind)
    assert code == 1 and [line for line in lines if line.startswith("unresolved: census:rows (its recorded value")], lines
    assert [line for line in report(blind, "--accept", "census:rows")[1] if line.startswith("accepted: census:rows")]


def test_a_path_of_the_header_with_a_value_in_a_detour_is_refused(run):
    blind = recorded(run, "4127")
    assert blind.findings() == []
    prompt, name = blind.prompt(), blind.task.name
    for label in ("Task file:", "Project root:", "Output directory:", "Plugin root:"):
        line = next(row for row in prompt.splitlines() if row.startswith(label))
        path = line.partition(":")[2].strip()
        for detour, code in (("4127", 1), ("other", 0)):
            head, _slash, last = path.replace("\\", "/").rpartition("/")
            (Path(head) / detour).mkdir(exist_ok=True)
            shown = line.replace(path, f"{head}/{detour}/../{last}")
            file = blind.task.parent / "Outputs" / f"{name[:13]}-blind-prompt.md"
            file.write_text(prompt.replace(line, shown), encoding="utf-8")
            found, lines = report(blind, "--prompt", str(file))
            assert [row for row in lines if row.startswith("relay: ")] == [f"relay: {shown}"] * code and found == code, (label, detour)
            (Path(head) / detour).rmdir()


def test_a_project_folder_that_holds_the_value_is_no_detour(run):
    assert recorded(run, "an orchard").findings() == []


# ---------------------------------------------------------------- a session of version 1

@pytest.mark.parametrize(("value", "line"), [("reject", "Reject it"), ("512 MB", "It needs 512MB"), ("none", "none"), ("**37**/40", "The rows: 37/40")])
def test_a_session_without_a_copy_keeps_its_result(tmp_path, capsys, value, line):
    old = Old(tmp_path, capsys, "census:tiny")
    old.record(f"CENSUS tiny = {value} (scaffold 36; x at abc; 2030-01-16)")
    old.task.write_text(re.sub(r"## Notes for Agent", f"## Notes for Agent\n\n{line}", old.task.read_text(encoding="utf-8")), encoding="utf-8")
    assert old.check()[0] == 0


# ---------------------------------------------------------------- the prompt of the script

@pytest.mark.parametrize(("value", "field", "shown"), [
    ("reject", "Reject the crate", True), ("512 MB", "It needs 512MB", True), ("512MB", "It needs 512 mb", True), ("512MB", "It needs 512 crates", True), ("**37**/40", "Keep 37/40", True),
    ("37/40", "Keep **37**/40", True), ("reject", "The rejected crate", False), ("512 MB", "It needs 1512MB", False)])
def test_the_prompt_shows_a_value_in_no_spelling(run, value, field, shown):
    blind = recorded(run, value)
    blind.step(if_fails=field)
    if shown:
        reason = empty(run, "branches", task=blind.task)
        assert "census:rows" in reason and value not in reason
    else:
        assert field in blind.prompt()


def test_the_prompt_shows_no_earlier_value_of_a_name(run):
    blind = recorded(run, "4127")
    run.record("- CENSUS `rows` = 5813 (scaffold 2; x at abd; 2030-01-16)")
    for value, stops in (("4127", True), ("5813", True), ("6000", False)):
        blind.step(if_fails=f"Keep {value} rows")
        assert ("census:rows" in empty(run, "branches", task=blind.task)) if stops else f"Keep {value} rows" in blind.prompt()


def test_the_prompt_shows_no_earlier_value_that_a_withheld_task_made(run):
    blind = Blind(run, "01")
    run.edit(lambda data: data["plan"]["facts"].append({"id": "parsed", "kind": "value", "made_by": FIRST}))
    run.record("- CONSUMES `parsed` = 733 (producer 01)", "- CONSUMES `parsed` = 744 (producer 01)")
    for value in ("733", "744"):
        blind.step(if_fails=f"Keep {value} rows")
        assert "task 01" in empty(run, "branches", task=blind.task)


@pytest.mark.parametrize("answer", ["Rotten", "**rotten**"])
def test_the_answer_of_a_control_stands_in_no_spelling(run, answer):
    run.set(verdicts=[{"name": "the crate", "evidence": ["docs/orchard-guide.md"], "recompute": "Look again", "controls": [{"item": "crate 7", "answer": answer}]}])
    run.edit(lambda data: data["session"]["tasks"][0]["steps"][1].update(if_fails="Remember that crate 7 is rotten"))
    assert "control" in empty(run, "branches")


@pytest.mark.parametrize("lines", [[], ["- CENSUS `ref_count` = (scaffold 4100; pending)"]])
def test_an_entry_without_a_value_stops_the_prompt(run, lines):
    blind = Blind(run)
    text = run.recovery.read_text(encoding="utf-8")
    run.recovery.write_text(re.sub(r"(?m)^- CENSUS `ref_count`[^\r\n]*\r?\n", "", text), encoding="utf-8")
    run.record(*lines)
    assert "no line of the Recovery file gives a value for census:ref_count" in empty(run, "blind", task=blind.task)
    assert run.call("--dry-run", task=blind.task)[0] == 0  # the run still brings it
    accept(run, "census:ref_count")
    assert blind.prompt() and blind.findings() == []


@pytest.mark.parametrize("entry", ["census:ref_cuont", "09", "the first one"])
def test_an_entry_that_names_nothing_stops_the_prompt_and_the_dry_run(run, entry):
    blind = Blind(run, entry)
    for extra in ((), ("--dry-run",)):
        assert entry in empty(run, "blind", *extra, task=blind.task)
    skeleton = run.plan / ORCHESTRATION
    skeleton.write_text(re.sub(r"(?m)^\{prompt:blind\}[^\r\n]*", "", skeleton.read_text(encoding="utf-8")), encoding="utf-8")
    assert entry in empty(run, "blind", task=blind.task)


def test_a_value_of_a_withheld_task_that_nobody_can_compare_stops_the_prompt(run):
    blind = Blind(run, "01")
    run.edit(lambda data: data["plan"]["facts"].append({"id": "parsed", "kind": "value", "made_by": FIRST}))
    run.record("- CONSUMES `parsed` = - (producer 01)")
    assert f"`BLIND-ACCEPT {SECOND} census:parsed`" in empty(run, "blind", task=blind.task)
    accept(run, "census:parsed")
    assert blind.prompt() and blind.findings() == []


def test_a_withheld_task_whose_files_nobody_finds_stops_the_prompt(run):
    blind = Blind(run, "01")
    run.output_line("`docs/rows-{name}.md`")
    assert "the entry 01 withholds" in empty(run, "blind", task=blind.task)
    assert run.call("--dry-run", task=blind.task)[0] == 0
    (run.root / "docs" / "rows-one.md").write_text("# Rows\n", encoding="utf-8")
    assert "docs/rows-one.md" in blind.prompt()
