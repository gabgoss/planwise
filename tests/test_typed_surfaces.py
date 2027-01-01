"""Tests for scripts/typed_surfaces.py: Checks 54, 59 and 90 of a session with a fields copy, and the reader of the copy.

A real build writes the plan once. Each case copies its folder and changes a field, a generated line or a text.
"""

import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import lint_gate_checks_layers as layers
import plan_fields
import turn_estimate
import typed_surfaces as ts
from lint_verification_gates import LintContext, lint_plan
from render_rows import output_phrase, output_text
from test_render_rows import make_meta
from test_typed_build import Plan

SESSION = "Sprint-01-LedgerCore/Session-01-ReadPath"
TASK = f"{SESSION}/QZX-S01-01-01-Sonnet-ParseRows.md"
COPY = f"{SESSION}/QZX-S01-01-Fields.json"
ORCHESTRATION = f"{SESSION}/QZX-S01-01-Orchestration.md"
SPRINT = "Sprint-01-LedgerCore/QZX-S01-Sprint-Plan.md"
TASK_ID = "QZX-S01-01-01"
SURFACES = {"output": (TASK, ts._OUTPUT_SURFACE), "write set": (SPRINT, ts._WRITE_SET_SURFACE), "member": (ORCHESTRATION, ts._MEMBER_SURFACE)}


def _build(folder, change=None):
    plan = Plan(folder, SimpleNamespace(readouterr=lambda: SimpleNamespace(out="")))
    # A delegated session has the table of the write targets.
    plan.spec["sprints"][0]["sessions"][0].update(mode="DELEGATED", mode_reason="The parser needs a window of its own")
    if change:
        change(plan)
    plan.fill()
    plan.run("build")
    return plan.root


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return _build(tmp_path_factory.mktemp("typed"))


class Case:
    """A copy of the built plan, with the changes of one test."""

    def __init__(self, root):
        self.project, self.root = root, root / "planwise" / "Plans" / "OrchardLedger"

    def read(self, rel):
        return (self.root / rel).read_bytes().decode("utf-8")

    def write(self, rel, text):
        (self.root / rel).write_bytes(text.encode("utf-8"))

    def swap(self, rel, old, new):
        text = self.read(rel)
        assert old in text, old
        self.write(rel, text.replace(old, new, 1))

    def line(self, rel, start):
        return next(line for line in self.read(rel).split("\n") if line.startswith(start))

    def fields(self, change):
        copy = json.loads(self.read(COPY))
        change(copy["session"]["tasks"][0])
        self.write(COPY, json.dumps(copy))

    def step(self, text):
        """Put a line into the text of step 1, as a bodies text stands there."""
        self.swap(TASK, "1. Write the parser and its notes.\n", f"1. Write the parser and its notes.\n\n   {text}\n")

    def outputs(self, *outs):
        """Give the first task these outputs in the copy, and print them on the three surfaces as the build does."""
        self.fields(lambda task: task.update(outputs=list(outs)))
        self.swap(TASK, self.line(TASK, "**Output:**"), f"**Output:** {output_phrase(outs)}")
        for part in ("| `src/orchard/parse.py` | `parse_rows(text)`", "| `docs/parse-notes.md` | `## Row Format`"):
            self.swap(TASK, self.line(TASK, part) + "\n", "")  # the table of the parts names the outputs too
        rows = [line for line in self.read(SPRINT).split("\n") if f"| {TASK_ID} | CREATE" in line]
        cells = [f"| {output_text(out)} | {TASK_ID} | EDIT | {out['action']} | {out.get('section', '-')} | - | 0.1 | ~0.1K |" for out in outs
                 if not out["path"].startswith("Outputs/")]
        self.swap(SPRINT, "\n".join(rows), "\n".join(cells))
        member = next(line for line in self.read(ORCHESTRATION).split("\n") if line.startswith("| L1 |"))
        told = member.split(" | ")
        told[2] = ", ".join(map(output_text, outs))
        self.swap(ORCHESTRATION, member, " | ".join(told))

    def lint(self, check):
        """The findings of a check, called as itself and not through the whole linter."""
        return check(LintContext(plan_root=self.root, execute=False))

    def reads(self):
        return self.lint(layers._check54_step_reads_path_without_required_context_row)

    def surfaces(self):
        return self.lint(layers._check59_write_set_output_expected_output_agree)


@pytest.fixture
def case(built, tmp_path):
    shutil.copytree(built / "planwise", tmp_path / "orchard" / "planwise")
    return Case(tmp_path / "orchard")


def told(findings):
    return "\n".join(finding["message"] for finding in findings)


# ---------------------------------------------------------------- the copy

def test_the_built_plan_draws_no_finding(case):
    assert case.reads() == [] and case.surfaces() == []
    assert not [f for f in lint_plan(case.root, execute=False) if f["check"] in (54, 59, 90)]


def test_a_copy_is_read_once_and_the_answer_none_too(case, monkeypatch):
    calls, real = [], plan_fields.read_copy
    monkeypatch.setattr(plan_fields, "read_copy", lambda folder: calls.append(folder) or real(folder))
    context, bare = LintContext(plan_root=case.root, execute=False), case.root / "Sprint-01-LedgerCore"
    first = ts.copy_of(context, case.root / SESSION)
    assert first["session"]["number"] == 1 and ts.copy_of(context, str(case.root / SESSION)) is first
    assert ts.copy_of(context, bare) is None and ts.copy_of(context, bare) is None and ts.copy_fault(context, bare) is None
    assert len(calls) == 2


@pytest.mark.parametrize(("text", "line", "said"), [
    ('{\n"plan": {},\n', 3, "cannot be read as JSON"), ("[]", 1, "holds no object"), ('{"plan": {}, "sprint": {}}', 1, "`session`"),
    ('{"plan": {"spec_version": 2}, "sprint": {}, "session": {"tasks": 3}}', 1, "`tasks`"),
])
def test_a_broken_copy_is_one_finding_and_the_text_is_read_as_today(case, text, line, said):
    case.write(COPY, text)
    case.step("Read `docs/other.md` too.")
    broken = [f for f in case.surfaces() if f["severity"] == "ERROR"]
    assert [(f["file"], f["line"]) for f in broken] == [(COPY, line)] and said in broken[0]["message"]
    assert "no Required Context row covers it" in told(case.reads())
    context = LintContext(plan_root=case.root, execute=False)
    assert ts.copy_of(context, case.root / SESSION) is None and ts.copy_fault(context, case.root / SESSION)[1] == line


def test_a_copy_that_is_no_utf_8_gives_no_traceback(case):
    (case.root / COPY).write_bytes(b'{"plan": "\xff"}')
    assert [f["file"] for f in case.surfaces() if f["severity"] == "ERROR"] == [COPY]


def _drop_version(case):
    copy = json.loads(case.read(COPY))
    copy["plan"]["spec_version"] = 1
    case.write(COPY, json.dumps(copy))


def _drop_task(case):
    copy = json.loads(case.read(COPY))
    del copy["session"]["tasks"][0]
    case.write(COPY, json.dumps(copy))


@pytest.mark.parametrize("change", [lambda case: (case.root / COPY).unlink(), _drop_version, _drop_task])
def test_without_the_task_in_a_copy_each_check_reads_the_text(case, change):
    change(case)
    case.step("Read `docs/other.md` too.")
    found = case.reads()
    assert len(found) == 1 and "no Required Context row covers it" in found[0]["message"]
    case.swap(TASK, "`docs/parse-notes.md` (create", "`docs/lost.md` (create")
    assert "Add the path to the Output line" in told(case.surfaces()) and "`outputs[" not in told(case.surfaces())


def test_the_task_id_of_the_file_picks_the_task(case):
    context, path = LintContext(plan_root=case.root, execute=False), case.root / TASK
    lines = case.read(TASK).split("\n")
    assert ts.typed_task(context, path, lines).task_id == TASK_ID
    other = [line.replace("**Task ID:** QZX-S01-01-01", "**Task ID:** `QZX-S01-01-02`") for line in lines]
    assert ts.typed_task(context, path, other).up["task"]["number"] == 2
    away = [line.replace("**Task ID:** QZX-S01-01-01", "**Task ID:** QZX-S02-01-01") for line in lines]
    assert ts.typed_task(context, path, away) is None
    unnamed = [line for line in lines if not line.startswith("**Task ID:**")]
    assert ts.typed_task(context, path, unnamed).task_id == TASK_ID


# ---------------------------------------------------------------- Check 54

def test_a_file_in_a_bodies_text_without_a_typed_read_is_reported(case):
    case.step("Compare the rows with `references/x.md` first.")
    (found,) = case.reads()
    assert (found["severity"], found["file"]) == ("WARNING", TASK)
    assert "'references/x.md'" in found["message"] and "`reads`" in found["message"]
    assert case.read(TASK).split("\n")[found["line"] - 1].strip().startswith("Compare the rows")


HELD = {
    "a read": lambda t: t["steps"][0]["reads"].append({"path": "references/x.md", "for": "The rows"}),
    "a read with a dot in front": lambda t: t["steps"][0]["reads"].append({"path": "./references/x.md", "for": "The rows"}),
    "a read with a backslash": lambda t: t["steps"][0]["reads"].append({"path": "references\\x.md", "for": "The rows"}),
    "a read of the folder": lambda t: t["steps"][0]["reads"].append({"path": "references", "for": "The rows"}),
    "a read of a check": lambda t: t["criteria"][0]["checks"][0].update(reads=["references/x.md ## Rows"]),
    "a source of a claim": lambda t: t["claims"].append({"id": "K2", "source": {"path": "references/x.md", "part": "## Rows"}}),
    "an output": lambda t: t["outputs"].append({"path": "references/x.md", "action": "edit"}),
    "a deleted output": lambda t: t["outputs"].append({"path": "references/x.md", "action": "delete"}),
    "a moved output": lambda t: t["outputs"].append({"path": "docs/y.md", "moved_from": "references/x.md", "action": "move"}),
    "a part of a split": lambda t: t["outputs"].append({"path": "references/all.md", "split": ["x.md", "y.md"], "action": "edit"}),
    "a take": lambda t: t.update(takes=[{"kind": "scratch", "name": "references/"}]),
    "a command": lambda t: t["steps"][1].update(runs=[{"command": "wc -l references/x.md"}]),
    "a command with quotes": lambda t: t["steps"][1].update(runs=[{"command": "wc -l \"references/x.md\""}]),
    "a command with a set variable": lambda t: t["steps"][1].update(runs=[{"command": "D=references; wc -l \"$D/x.md\""}]),
    "a command with a foreign variable": lambda t: t["steps"][1].update(runs=[{"command": "wc -l \"${ROOT}/references/x.md\""}]),
    "a command with a pattern": lambda t: t["steps"][1].update(runs=[{"command": "wc -l references/*.md"}]),
    "an option of a command": lambda t: t["steps"][1].update(runs=[{"command": "tool --file=references/x.md"}]),
    "a file at a commit": lambda t: t["steps"][1].update(runs=[{"command": "git show {base}:references/x.md"}]),
    "the command of a check": lambda t: t["criteria"][0]["checks"][0].update(command="grep -c Row references/x.md"),
}


@pytest.mark.parametrize("name", HELD)
def test_a_file_that_a_field_holds_draws_no_finding(case, name):
    case.step("Compare the rows with `references/x.md` first.")
    case.fields(HELD[name])
    assert case.reads() == []


NOT_HELD = {
    "another file of the folder": lambda t: t["steps"][0]["reads"].append({"path": "references/xx.md", "for": "The rows"}),
    "a folder with the same start": lambda t: t["steps"][0]["reads"].append({"path": "reference", "for": "The rows"}),
    "a file that must stay": lambda t: t.update(untouched=[{"path": "references/x.md"}]),
    "a pattern for another ending": lambda t: t["steps"][1].update(runs=[{"command": "wc -l references/*.py"}]),
    "a bare word that is no folder": lambda t: t["steps"][1].update(runs=[{"command": "grep references notes"}]),
}


@pytest.mark.parametrize("name", NOT_HELD)
def test_a_file_beside_the_fields_is_reported(case, name):
    case.step("Compare the rows with `references/x.md` first.")
    case.fields(NOT_HELD[name])
    assert len(case.reads()) == 1


def test_a_bare_folder_of_a_command_holds_its_files(case):
    case.step("Compare the rows with `references/x.md` first.")
    case.fields(lambda t: t["steps"][1].update(runs=[{"command": "grep -r rows references"}]))
    assert len(case.reads()) == 1
    (case.project / "references").mkdir()
    # Without a config the project root is the plan folder.
    (case.root / "references").mkdir()
    assert case.reads() == []


def test_a_list_fact_holds_each_of_its_files(case):
    case.step("Compare the rows with `references/x.md` first.")
    copy = json.loads(case.read(COPY))
    copy["plan"]["facts"] = [*copy["plan"].get("facts", []), {"id": "pages", "value": ["references/w.md", "references/x.md"]}]
    copy["session"]["tasks"][0]["steps"][0]["reads"].append({"path": "{fact:pages}", "for": "The rows"})
    case.write(COPY, json.dumps(copy))
    assert case.reads() == []


def test_the_notes_are_read_and_a_row_of_the_table_does_not_count(case):
    case.swap(TASK, "## Notes for Agent <!-- REQUIRED when: spec version is 2 -->\n", "## Notes for Agent\n\nRead `docs/lost.md` first.\n")
    case.swap(TASK, "| 1 | `docs/orchard-guide.md`", "| 1 | `docs/lost.md` | 1.0 | ~0.3K | READ | typed by hand |\n| 1 | `docs/orchard-guide.md`")
    (found,) = case.reads()
    assert "Notes for Agent" in found["message"] and "docs/lost.md" in found["message"]


def test_a_task_file_with_windows_line_ends_reads_the_same(case):
    case.step("Compare the rows with `references/x.md` first.")
    case.swap(TASK, "**Output:** `src/orchard/parse.py` (create", "**Output:** `src/orchard/parse.py` (edit")
    before = (case.reads(), case.surfaces())
    for rel in (TASK, SPRINT, ORCHESTRATION):
        case.write(rel, case.read(rel).replace("\n", "\r\n"))
    assert (case.reads(), case.surfaces()) == before and all(before)


# ---------------------------------------------------------------- Check 59

IGNORE = {"path": ".gitignore", "action": "edit", "section": "the block of build files"}
PAGES = {"path": "docs/pages/", "action": "create", "endings": [".md", ".json"]}
LIST = {"path": "docs/list.md", "action": "edit", "split": ["list-1.md", "list-2.md"], "when": "the list passes its limit (400 lines)"}
GONE = {"path": "docs/old list.md", "action": "delete"}
BUILD = {"path": "Makefile", "action": "edit"}
REPORT = {"path": "Outputs/report.md", "action": "create"}
ALL = (IGNORE, PAGES, LIST, GONE, BUILD, REPORT)


def test_the_printed_outputs_of_each_form_agree_with_the_fields(case):
    case.outputs(*ALL)
    assert case.surfaces() == []


@pytest.mark.parametrize("surface", SURFACES)
def test_a_surface_without_gitignore_is_refused_with_the_field(case, surface):
    case.outputs(*ALL)
    rel, name = SURFACES[surface]
    if surface == "write set":
        case.swap(rel, next(line for line in case.read(rel).split("\n") if line.startswith("| `.gitignore`")) + "\n", "")
    else:
        case.swap(rel, f"{output_text(IGNORE)}, ", "")
    (found,) = case.surfaces()
    assert (found["severity"], found["file"]) == ("ERROR", rel)
    assert name in found["message"][0].lower() + found["message"][1:] and "'.gitignore'" in found["message"]
    assert "`outputs[0].path`" in found["message"] and "run the build again" in found["message"]


EDITS = {
    "path": ("`Makefile` (edit)", "`Makefile.am` (edit)", ["outputs[4].path", "`outputs` holds it"]),
    "action": ("`Makefile` (edit)", "`Makefile` (create)", ["outputs[4].action"]),
    "section": ("section: the block of build files", "section: the first block", ["outputs[0].section"]),
    "section outside the brackets": ("(edit, section: the block of build files)", "(edit, section: the block of build files) line 3 only", ["outputs[0].section"]),
    "split": ("`docs/list-2.md`", "`docs/list-3.md`", ["outputs[2].split"]),
    "endings": ("files: .md, .json", "files: .md", ["outputs[1].endings"]),
    "all brackets": ("`Makefile` (edit)", "`Makefile`", ["outputs[4].action"]),
}


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("part", EDITS)
def test_an_edited_part_names_its_field(case, part, surface):
    case.outputs(*ALL)
    old, new, fields = EDITS[part]
    rel, _name = SURFACES[surface]
    text = case.read(rel)
    line = next(k for k, row in enumerate(text.split("\n")) if old in row and (surface != "member" or row.startswith("| L1")))
    case.swap(rel, old, new)
    found = case.surfaces()
    said = told(found)
    assert found and all(field in said for field in fields), said
    assert len(found) == len(fields) and {f["file"] for f in found} == {rel}, said
    if part != "path":
        assert found[0]["line"] == line + 1


@pytest.mark.parametrize(("old", "new"), [
    ("`docs/pages/` (create", "`./docs/pages` (create"), ("`docs/list-1.md`, `docs/list-2.md`", "`docs/list-2.md`, `docs/list-1.md`"),
    ("files: .md, .json", "files: .json, .md"), ("`Makefile` (edit)", "`Makefile`  (Edit)"),
])
def test_another_spelling_of_the_same_value_is_no_difference(case, old, new):
    case.outputs(*ALL)
    case.swap(TASK, old, new)
    assert case.surfaces() == []


def test_two_outputs_of_one_file_keep_their_own_sections(case):
    one, two = ({"path": "docs/keys.md", "action": "edit", "section": name} for name in ("## Rows", "## Keys"))
    case.outputs(one, two)
    assert case.surfaces() == []
    case.swap(TASK, "section: ## Keys", "section: ## Names")
    (found,) = case.surfaces()
    assert "`outputs[1].section`" in found["message"] and "'## Keys'" in found["message"]
    case.swap(TASK, ", and `docs/keys.md` (edit, section: ## Names)", "")
    (found,) = case.surfaces()
    assert "`outputs[1].path`" in found["message"]


def test_the_columns_of_the_write_set_are_compared(case):
    case.outputs(*ALL)
    case.swap(SPRINT, "| edit | the block of build files |", "| create | the block of build files |")
    (found,) = case.surfaces()
    assert "column action" in found["message"] and "`outputs[0].action`" in found["message"]
    assert case.read(SPRINT).split("\n")[found["line"] - 1].startswith("| `.gitignore`")


def test_a_row_of_another_task_for_the_same_file_is_not_read(case):
    case.outputs(*ALL)
    case.swap(SPRINT, "| `Makefile`", f"| `.gitignore` (edit, section: another block) | QZX-S01-01-02 | EDIT | edit | another block | - | 0.1 | ~0.1K |\n| `Makefile` (edit) | {TASK_ID}b | EDIT | edit | - | - | 0.1 | ~0.1K |\n| `Makefile`")
    assert [f for f in case.surfaces() if TASK_ID in f["message"]] == []
    assert "QZX-S01-01-02" in told(case.surfaces())  # the other task does not hold that output


def test_a_missing_surface_is_no_difference(case):
    case.outputs(*ALL)
    case.swap(TASK, case.line(TASK, "**Output:**") + "\n", "")
    (case.root / SPRINT).unlink()
    (case.root / ORCHESTRATION).unlink()
    assert case.surfaces() == []


def test_an_empty_output_line_lacks_each_output_and_a_list_below_it_is_read(case):
    case.outputs(IGNORE, BUILD)
    line = case.line(TASK, "**Output:**")
    case.swap(TASK, line, "**Output:**")
    assert len(case.surfaces()) == 2
    case.swap(TASK, "**Output:**\n", f"**Output:**\n- {output_text(IGNORE)}\n- {output_text(BUILD)}\n")
    assert case.surfaces() == []


def test_a_value_that_a_run_makes_is_open(case):
    one = {"path": "docs/rows/", "action": "edit", "section": "the rows of {fact:row_size}", "endings": [".md"], "names_from": "{fact:pages}"}
    case.outputs({**one, "section": "the rows of {census:row_size}"})
    case.fields(lambda task: task.update(outputs=[one]))
    assert case.surfaces() == []


def test_the_section_with_a_fact_shows_its_value(case):
    copy = json.loads(case.read(COPY))
    copy["plan"]["facts"] = [*copy["plan"].get("facts", []), {"id": "block", "kind": "value", "value": "the first block", "from": "assumption"}]
    case.write(COPY, json.dumps(copy))
    case.outputs({**BUILD, "section": "the first block"})
    case.fields(lambda task: task["outputs"][0].update(section="{fact:block}"))
    assert case.surfaces() == []
    case.swap(TASK, "section: the first block", "section: the last block")
    assert "'the first block'" in told(case.surfaces())


def test_a_meta_plan_is_read_by_its_printed_ids(tmp_path):
    case = Case(_build(tmp_path, make_meta))
    assert [path.name for path in case.root.iterdir() if path.is_dir()] == ["Meta-QZX"]
    assert case.reads() == [] and case.surfaces() == []
    rel = f"Meta-QZX/{TASK}"
    case.swap(rel, "`docs/parse-notes.md` (create", "`docs/parse-notes.md` (edit")
    (found,) = case.surfaces()
    assert found["file"] == rel and "`outputs[1].action`" in found["message"]


# ---------------------------------------------------------------- Check 90

def _long(task):
    task["steps"][0]["reads"] += [{"path": f"docs/page-{k}.md", "for": "The rows"} for k in range(60)]


def test_a_long_typed_task_is_over_the_limit_and_its_text_is_not(case, monkeypatch):
    monkeypatch.setattr(turn_estimate, "turn_limit", lambda _root: 50)
    case.fields(_long)
    (found,) = case.lint(layers._check90_turn_estimate_over_turn_limit)
    assert found["file"] == TASK and "fields copy" in found["message"] and "`stops`" in found["message"]
    assert found["command"].startswith("**Turn estimate:**")
    case.fields(lambda task: task.update(stops=[{"after_step": 1}]))
    assert case.lint(layers._check90_turn_estimate_over_turn_limit) == []
    case.fields(lambda task: task.pop("stops"))
    case.swap(ORCHESTRATION, "**Mode:** DELEGATED", "**Mode:** DIRECT")
    assert case.lint(layers._check90_turn_estimate_over_turn_limit) == []
    case.swap(ORCHESTRATION, "**Mode:** DIRECT", "**Mode:** DELEGATED")
    (case.root / COPY).unlink()
    assert case.lint(layers._check90_turn_estimate_over_turn_limit) == []


def test_an_unreadable_header_line_counts_only_without_a_copy(case):
    case.swap(TASK, case.line(TASK, "**Turn estimate:**"), "**Turn estimate:** some calls")
    assert case.lint(layers._check90_turn_estimate_over_turn_limit) == []
    (case.root / COPY).unlink()
    assert "not readable" in told(case.lint(layers._check90_turn_estimate_over_turn_limit))


# ---------------------------------------------------------------- broken values

def _places(value, at=()):
    for key, below in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield (*at, key)
        yield from _places(below, (*at, key))


def test_a_value_of_the_wrong_type_ends_in_no_traceback(case):
    case.outputs(*ALL)
    case.fields(lambda task: task.update(takes=[{"kind": "port", "name": "8080"}], stops=[{"after_step": 1}], blind_to=["x"]))
    case.step("Compare the rows with `references/x.md` first.")
    copy = json.loads(case.read(COPY))
    places = {tuple("" if isinstance(key, int) else key for key in at): at for at in _places(copy)}
    checks = (layers._check54_step_reads_path_without_required_context_row, layers._check59_write_set_output_expected_output_agree,
              layers._check90_turn_estimate_over_turn_limit)
    faults = []
    for at in places.values():
        for wrong in (None, 7, "", [], {}, [3], {"id": 3}):
            changed = json.loads(json.dumps(copy))
            spot = changed
            for key in at[:-1]:
                spot = spot[key]
            spot[at[-1]] = wrong
            context = LintContext(plan_root=case.root, execute=False)
            context.markdown_files = lambda files=[case.root / TASK]: files
            vars(context)["_fields_copies"] = {}
            case.write(COPY, json.dumps(changed))
            try:
                for check in checks:
                    check(context)
            except (ArithmeticError, AttributeError, LookupError, OSError, RecursionError, TypeError, ValueError) as exc:
                faults.append(f"{at} = {wrong!r}: {type(exc).__name__}: {exc}")
    assert len(places) > 40 and faults == [], "\n".join(faults[:20])


def test_the_module_imports_nothing_from_the_linter():
    source = Path(ts.__file__).read_text(encoding="utf-8")
    assert not re.search(r"^\s*(?:from|import) (?:lint_verification_gates|lint_gate_checks_layers)\b", source, re.MULTILINE)
