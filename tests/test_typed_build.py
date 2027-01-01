"""Tests for scripts/plan_typed_build.py: the commands of plan_build.py over a plan of version 2, from its spec and its fields files."""

import json
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_answer_rules
import plan_build as pb
import plan_fields as pf
import plan_questions as pq
import plan_typed_build as tb
import scaffold_plan as sp
import turn_estimate
from simulated_error import simulated_errors
from test_plan_build import bodies_set, make_spec
from test_plan_fields import Sample, _recovery, _write
from test_render_rows import (
    ORCHESTRATION,
    PAIR_RE,
    PARSE,
    SPRINT_PLAN,
    make_meta,
    table_under,
)

COPIES = ["Sprint-01-LedgerCore/Session-01-ReadPath/QZX-S01-01-Fields.json",
          "Sprint-01-LedgerCore/Session-02-WriteReport/QZX-S01-02-Fields.json"]
SIGNOFF = "Sprint-01-LedgerCore/QZX-S01-Sprint-Signoff.md"
CONFIG = "project:\n  plans_dir: Plans\nplans: Plans\n"  # the search upward takes only a file with the block `project`
RECORD = "QZX-value-changes.jsonl"
ANSWERS = "QZX-answers.jsonl"
MASTER = "QZX-Master-Plan.md"


class Plan(Sample):
    """The sample with its spec, its config and the bodies texts on the disk, and the three commands."""

    def __init__(self, folder, capsys):
        super().__init__(folder)
        self.capsys, self.spec_path = capsys, self.bodies / "spec.json"
        self.config_path = self.root / "planwise" / "config.yaml"
        self.config_path.write_text(CONFIG, encoding="utf-8")
        (self.root / ".claude").mkdir(exist_ok=True)
        (self.root / ".claude/settings.json").write_text(json.dumps({"permissions": {"allow": ["Bash(python -m pytest *)"]}}), encoding="utf-8")  # a delegated runner asks nobody
        self.out = self.root / "planwise" / "Plans" / "OrchardLedger"
        self.manifest = self.bodies / "QZX-build-manifest.json"
        self.hold_parts()

    def store(self):
        self.load()
        self.spec_path.write_text(json.dumps(self.spec), encoding="utf-8")

    def run(self, command, *extra):
        """(exit code, printed lines) of a command over the fields as they stand now."""
        self.store()
        argv = {"keys": [], "lint": ["--bodies-dir", str(self.bodies)],
                "build": ["--bodies-dir", str(self.bodies), "--out", str(self.out), "--config", str(self.config_path), "--skip-index"]}
        self.capsys.readouterr()
        code = pb.main([command, "--spec", str(self.spec_path), *argv[command], *extra])
        return code, self.capsys.readouterr().out.splitlines()

    def fill(self, skip=()):
        """Write a body for each marker that the render leaves to an author, less the (document, name) pairs of `skip`."""
        self.store()
        built = pb.render_core(self.spec_path, sp.DEFAULT_TEMPLATES, project_root=self.root, config=sp.load_render_config(self.config_path))
        for name, text in bodies_set(built[2], skip).items():
            (self.bodies / name).write_text(text, encoding="utf-8")
        self.capsys.readouterr()

    def answer(self):
        """Answer each open question of the plan: those of the planner in the spec, and the others in the fields file of their task."""
        words = {"absent-fields": "none holds", "described-where": "none", "left-open": "none", "unknown-command": "nothing"}
        for _round in range(3):  # an answer can open another question
            spec, errors = self.derived()
            assert errors == []
            with sp._work_folder(self.root):
                asks = [ask for moment in pq.MOMENTS for ask in pq.owed(spec, moment, config=sp.load_render_config(self.config_path))]
            if not asks:
                return
            for ask in asks:
                place = re.match(r"sprint\[0\]\.session\[(\d)\]\.task\[(\d)\]", ask.about)
                holder = self.files[f"S01-0{int(place[1]) + 1}"]["tasks"][int(place[2])] if place and ask.who != "planner" else self.spec
                holder.setdefault("answers", []).append({"ask": ask.id, "about": ask.about, "answer": words.get(
                    ask.id, "one thing because the owner of the ledger reads it and `docs/orchard-guide.md` names it")})
        raise AssertionError([(ask.id, ask.about, ask.missing) for ask in asks])

    def text(self, rel):
        return (self.out / rel).read_text(encoding="utf-8")

    def tree(self):
        return {path.relative_to(self.root).as_posix(): path.read_bytes() for path in self.root.rglob("*")
                if path.is_file() and ".git" not in path.relative_to(self.root).parts}


@pytest.fixture
def plan(tmp_path, capsys):
    return Plan(tmp_path, capsys)


def built_line(lines):
    return next((line for line in lines if line.startswith("built ")), "\n".join(lines))


def lints(lines):
    return [line for line in lines if line.startswith("LINT: ")]


# ---------------------------------------------------------------- the whole plan

def test_a_typed_plan_builds_whole(plan):
    plan.fill()
    _code, lines = plan.run("build")
    assert built_line(lines).endswith("fill_remaining=0; surviving_placeholders=0"), "\n".join(lines)
    listed = pb.read_manifest(plan.manifest)
    assert {*COPIES, SIGNOFF} <= set(listed)
    assert set(listed) == {path.relative_to(plan.out).as_posix() for path in plan.out.rglob("*") if path.is_file()}
    copy = json.loads(plan.text(COPIES[0]))
    assert copy["session"]["tasks"][0]["steps"][0]["text"] == "Write the parser and its notes."
    output = next(line for line in plan.text(PARSE).split("\n") if line.startswith("**Output:**"))
    assert "create" in output
    assert not [line for line in lines if tb.VERSION_1 in line]


def test_each_pair_outlives_the_fills_and_the_write_backs(plan):
    plan.fill()
    ready = pb.render_core(plan.spec_path, sp.DEFAULT_TEMPLATES, project_root=plan.root, plan_dir=plan.out,
                           config=sp.load_render_config(plan.config_path))
    plan.run("build")
    seen = 0
    for rel, text in ready[1].items():
        marks = [match for line in plan.text(rel).split("\n") if (match := PAIR_RE.fullmatch(line))]
        assert [bool(mark[1]) for mark in marks] == [False, True] * (len(marks) // 2), rel
        assert [mark[2] for mark in marks[::2]] == [mark[2] for mark in marks[1::2]], rel
        before = [match[2] for line in text.split("\n") if (match := PAIR_RE.fullmatch(line))]
        assert [mark[2] for mark in marks] == before, rel
        seen += len(marks)
    assert seen


def test_an_unchanged_plan_builds_the_same_and_records_nothing(plan):
    plan.fill()
    plan.run("build")
    before = plan.tree()
    plan.run("build")
    after = plan.tree()
    changed = [rel for rel in after if after[rel] != before.get(rel) and not rel.endswith("manifest.json")]
    assert [rel for rel in changed if rel.endswith("-Fields.json")] == []
    assert not (plan.bodies / RECORD).exists()


def test_a_second_build_after_one_changed_fact_records_it_once(plan):
    plan.fill()
    plan.run("build")
    plan.files["S01-02"]["facts"][0]["value"] = 50
    _code, lines = plan.run("build")
    assert built_line(lines).startswith("built ")
    rows = [json.loads(line) for line in (plan.bodies / RECORD).read_text(encoding="utf-8").splitlines()]
    assert [(row["field"], row["old"], row["new"]) for row in rows] == [("plan.facts[S01-02.row_limit].value", 40, 50)]
    plan.run("build")
    assert len((plan.bodies / RECORD).read_text(encoding="utf-8").splitlines()) == 1


def test_a_renamed_sprint_leaves_no_link_to_the_old_folder(plan):
    plan.fill()
    plan.run("build")
    plan.spec["sprints"][0]["name"] = "LedgerBase"
    _code, lines = plan.run("build")
    assert f"STALE: {COPIES[0]}" in lines
    listed = pb.read_manifest(plan.manifest)
    assert not [rel for rel in listed if "LedgerCore" in rel]
    targets = [target for rel in listed if rel.endswith(".md") for target in re.findall(r"\]\(([^)\s]*)\)", plan.text(rel))]
    assert any("Sprint-01-LedgerBase" in target for target in targets)
    assert not [rel for rel in listed if rel.endswith(".md") and "Sprint-01-LedgerCore" in plan.text(rel)]
    fields = [json.loads(line)["field"] for line in (plan.bodies / RECORD).read_text(encoding="utf-8").splitlines()]
    assert fields == ["S01.name"]
    plan.run("build")  # both folders hold a copy now, and the one of the last build counts
    assert len((plan.bodies / RECORD).read_text(encoding="utf-8").splitlines()) == 1
    assert not [rel for rel in listed if rel.endswith(".md") and "Sprint-01-LedgerCore" in plan.text(rel)]


def test_an_output_path_holds_the_name_of_the_folder_as_the_caps_cut_it(plan):
    plan.fill()
    plan.spec["sprints"][0]["name"] = "LedgerCoreWithEachRowAndEachColumnOfTheOrchard"
    plan.run("build")
    folder = next(rel.split("/")[0] for rel in pb.read_manifest(plan.manifest) if "/" in rel)
    named = {name for rel in pb.read_manifest(plan.manifest) if rel.endswith(".md") for name in re.findall(r"Sprint-01-Ledger\w+", plan.text(rel))}
    assert len(folder) <= 40 and named == {folder}


def test_a_hand_edit_of_a_fields_copy_is_refused(plan):
    plan.fill()
    plan.run("build")
    copy = plan.out / COPIES[0]
    copy.write_text("{", encoding="utf-8")
    plan.files["S01-02"]["facts"][0]["value"] = 50
    before = plan.tree()
    code, lines = plan.run("build")
    assert code == 2
    assert f"CHANGED: {COPIES[0]}" in lines
    assert any(line.startswith(f"NOTE: {COPIES[0]}: this fields copy cannot be read") for line in lines)
    assert {rel for rel, data in plan.tree().items() if before.get(rel) != data} == {"planwise/bodies/QZX-fields-S01-02.json"}
    code, lines = plan.run("build", "--force")
    assert built_line(lines).startswith("built ")
    assert json.loads(copy.read_text(encoding="utf-8"))["session"]["name"] == "ReadPath"


def test_a_name_over_its_cap_changes_no_value(plan):
    plan.config_path.write_text(f"{CONFIG}plan_names:\n  folder_max: 20\n", encoding="utf-8")
    plan.fill()
    _code, lines = plan.run("build")
    assert any("cut to" in line for line in lines), "\n".join(lines)
    copies = [rel for rel in pb.read_manifest(plan.manifest) if rel.endswith("-Fields.json")]
    assert len(copies) == 2
    assert {json.loads(plan.text(rel))["session"]["name"] for rel in copies} == {"ReadPath", "WriteReport"}
    assert "Session-02-WriteReport" not in plan.text(copies[1].rpartition("/")[0] + "/QZX-S01-02-Orchestration.md")
    plan.run("build")
    assert not (plan.bodies / RECORD).exists()


# ---------------------------------------------------------------- refusals

def _doubled(plan):
    text = json.dumps(plan.spec).replace('"plan_name": "OrchardLedger"', '"plan_name": "Other", "plan_name": "OrchardLedger"')
    plan.store = lambda: (Plan.load(plan), plan.spec_path.write_text(text, encoding="utf-8"))


BROKEN = {
    "load": (lambda plan: plan.files["S01-01"].update(notes=[]), "unknown key 'notes'"),
    "twice": (_doubled, "spec.json: plan_name: this key stands twice in one object"),
    "resolve": (lambda plan: plan.task["steps"][0].update(covers=["D9"]), "D9"),
    "lint_spec": (lambda plan: plan.spec.update(created="soon"), "'created' must be YYYY-MM-DD"),
}


@pytest.mark.parametrize("command", ["keys", "lint", "build"])
@pytest.mark.parametrize("name", BROKEN)
def test_an_error_of_each_reader_stops_every_command(plan, name, command):
    change, words = BROKEN[name]
    change(plan)
    plan.store()
    before = plan.tree()
    code, lines = plan.run(command)
    assert code == 2
    found = lints(lines)
    assert any(words in line for line in found), "\n".join(lines)
    assert len(found) == len(set(found))
    assert lines[-1].startswith(f"REFUSED: {len(found)} spec lint error(s)")
    assert plan.tree() == before


def test_every_reader_prints_its_errors_in_one_run(plan):
    BROKEN["load"][0](plan)
    BROKEN["resolve"][0](plan)
    BROKEN["lint_spec"][0](plan)
    _code, lines = plan.run("build")
    for name in ("load", "resolve", "lint_spec"):
        assert any(BROKEN[name][1] in line for line in lints(lines)), name


@pytest.mark.parametrize("command", ["keys", "lint", "build"])
def test_a_missing_fields_file_is_named(plan, command):
    plan.store()
    (plan.bodies / "QZX-fields-S01-02.json").unlink()
    del plan.files["S01-02"]
    code, lines = plan.run(command)
    assert code == (1 if command == "lint" else 2)  # `keys` waits for the questions of the spec
    words = "fields=QZX-fields-S01-02.json owed=outputs[0]" if command == "keys" else "QZX-fields-S01-02.json: this file is missing"
    assert any(words in line for line in lines) and bool(lints(lines)) == (command == "build")


@pytest.mark.parametrize("value", [None, 5, [], [5], {"a": 1}])
@pytest.mark.parametrize("key", ["sprints", "items", "abbrev", "meta"])
def test_a_value_of_the_wrong_type_is_refused_and_raises_nothing(plan, key, value):
    plan.spec[key] = value
    code, lines = plan.run("keys")
    if key == "items" and value == []:
        return
    assert code == 2
    assert lines[-1].startswith("REFUSED: ")


def test_a_typed_body_text_of_a_step_is_accepted_and_one_without_a_step_is_not(plan):
    plan.fill()
    plan.answer()
    path = plan.bodies / "QZX-bodies-S01-01.md"
    text = path.read_text(encoding="utf-8")
    head = "<!-- doc: S01-01-01 -->\n"
    path.write_text(text.replace(head, f"{head}<!-- fill: step 1 -->\nThe long text of the step.\n"), encoding="utf-8")
    code, lines = plan.run("lint")
    assert lints(lines) == [] and code == 0, "\n".join(lines)
    plan.run("build")
    assert "The long text of the step." in plan.text(PARSE)
    path.write_text(text.replace(head, f"{head}<!-- fill: step 1 [2] -->\nA lost text.\n"), encoding="utf-8")
    code, lines = plan.run("lint")
    assert code == 2 and "fill: step 1 [2]" in lints(lines)[0]
    path.write_text(text.replace(head, f"{head}<!-- fill: step 9 -->\nA lost text.\n"), encoding="utf-8")
    code, lines = plan.run("lint")
    assert code == 2 and "step 9" in lines[-1]


# ---------------------------------------------------------------- a Meta plan

def test_a_meta_plan_keeps_its_ids_and_a_gate_before_its_task(plan):
    make_meta(plan)
    plan.spec["sprints"][0]["sessions"][0]["gates"] = [{
        "id": "G1", "before": "QZX-META-S01-01-01", "hands": "docs/orchard-guide.md",
        "outcomes": [{"value": "go", "allows": "yes", "then": "QZX-META-S01-01-01 starts"}, {"value": "wait", "allows": "no", "then": "stop"}]}]
    plan.fill()
    _code, lines = plan.run("build")
    assert built_line(lines).startswith("built "), "\n".join(lines)
    root, listed = plan.out / "Meta-QZX", pb.read_manifest(plan.bodies / "QZX-META-build-manifest.json")
    assert set(COPIES) <= set(listed)
    copy = json.loads((root / COPIES[0]).read_text(encoding="utf-8"))
    assert copy["plan"]["meta"] is True and copy["session"]["gates"][0]["before"] == "QZX-META-S01-01-01"
    orchestration = (root / ORCHESTRATION).read_text(encoding="utf-8")
    assert "G1" in orchestration and "QZX-META-S01-01" not in orchestration  # each id reads as its task file does
    plan.run("build")
    assert not (plan.bodies / RECORD).exists()


def test_a_meta_plan_refuses_a_typed_output_without_the_prefix(plan):
    make_meta(plan)
    text = json.dumps([plan.spec, plan.files]).replace("Outputs/QZX-META-S01-02-report.md", "Outputs/report.md")
    plan.spec, plan.files = json.loads(text)
    code, lines = plan.run("keys")
    assert code == 2
    assert any('output "Outputs/report.md" must start with QZX-META-S01-02-' in line for line in lints(lines)), "\n".join(lines)


def test_the_plan_names_in_a_fields_copy_stay_as_typed():
    tree = pb.meta_tree({"a/QZX-S01-01-Fields.json": "QZX-Master-Plan.md", "QZX-Master-Plan.md": "QZX-Master-Plan.md"}, "QZX")
    assert tree["a/QZX-S01-01-Fields.json"] == "QZX-Master-Plan.md"
    assert tree["QZX-META-Master-Plan.md"] == "QZX-META-Master-Plan.md"


# ---------------------------------------------------------------- the versions

def version_1(plan):
    plan.spec, plan.files = make_spec(), {}


def notes_of_version(lines):
    return [k for k, line in enumerate(lines) if line.startswith("NOTE: ") and "version 1" in line]


@pytest.mark.parametrize("number", [None, 1])
def test_a_spec_of_version_1_builds_with_one_note(plan, number):
    version_1(plan)
    if number:
        plan.spec["spec_version"] = number
    assert notes_of_version(plan.run("keys")[1]) == notes_of_version(plan.run("lint")[1]) == []
    _code, lines = plan.run("build")
    at = notes_of_version(lines)
    assert len(at) == 1 and at[0] > lines.index(built_line(lines))
    assert not [rel for rel in pb.read_manifest(plan.manifest) if rel.endswith(".md") and "<!-- from:" in plan.text(rel)]


def test_the_note_is_the_line_of_the_lint():
    notes = []
    sp.lint_spec(make_spec(), notes=notes)
    assert notes == [tb.VERSION_1]


def test_the_refusal_of_a_missing_version_is_off():
    assert pb.REFUSE_MISSING_VERSION is False


@pytest.mark.parametrize("number,manifest,code", [(None, False, 2), (None, True, 0), (1, False, 0), (1, True, 0)])
def test_each_row_of_the_version_table_with_the_refusal_on(plan, monkeypatch, number, manifest, code):
    version_1(plan)
    if manifest:
        plan.run("build")
    if number:
        plan.spec["spec_version"] = number
    monkeypatch.setattr(pb, "REFUSE_MISSING_VERSION", True)
    before = plan.tree()
    got, lines = plan.run("build")
    if code:
        assert got == 2 and 'add "spec_version": 2, or 1 for a plan that was built before this rule' in lines[-1]
        assert not plan.out.exists() and plan.manifest.exists() is False
        assert set(plan.tree()) == {*before, "planwise/bodies/spec.json"}
    else:
        assert len(notes_of_version(lines)) == 1, "\n".join(lines)


@pytest.mark.parametrize("number", [None, 1])
def test_a_new_session_of_an_old_plan_needs_a_version_with_the_refusal_on(plan, monkeypatch, number):
    version_1(plan)
    plan.run("build")
    if number:
        plan.spec["spec_version"] = number
    late = json.loads(json.dumps(plan.spec["sprints"][0]["sessions"][0]).replace("S01-01", "S01-03"))
    plan.spec["sprints"][0]["sessions"].append({**late, "number": 3, "name": "LatePath"})
    monkeypatch.setattr(pb, "REFUSE_MISSING_VERSION", True)
    code, lines = plan.run("build")
    assert code == 2 and "the session S01-03 is new in this plan" in lints(lines)[0]
    monkeypatch.setattr(pb, "REFUSE_MISSING_VERSION", False)
    assert len(notes_of_version(plan.run("build")[1])) == 1


def test_a_registered_plan_that_was_never_built_counts_as_new(plan, monkeypatch):
    version_1(plan)
    plan.out.mkdir(parents=True)
    (plan.out / "QZX-Master-Plan.md").write_text("# Stub\n", encoding="utf-8")
    pb.write_manifest(plan.out, plan.spec_path, ["QZX-Master-Plan.md"], {}, plan.manifest)
    monkeypatch.setattr(pb, "REFUSE_MISSING_VERSION", True)
    code, lines = plan.run("build")
    assert code == 2 and len(lints(lines)) == len(plan.spec["sprints"][0]["sessions"])


def late_session(plan):
    """An old plan with one session of version 2, and the keys of the build in its old part."""
    late = {**plan.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2}
    old = make_spec()
    old["sprints"][0]["sessions"][0]["tasks"][0].update(estimate_k="auto", output_k=4, working_k=6)
    old["omit_code_sections"] = True
    old["sprints"][0]["sessions"].append(late)
    plan.spec, plan.files = old, {"S01-03": plan.files["S01-02"]}
    plan.files["S01-03"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    _write(plan.root, "src/orchard/ledger.py")
    (plan.root / "docs/parse-notes.md").write_text("## Row Format\n", encoding="utf-8")


def test_an_old_plan_with_one_typed_session(plan):
    late_session(plan)
    plan.fill({("S01-01-01", name) for name in "OW"})  # `output_k` and `working_k` fill these
    _code, lines = plan.run("build")
    assert built_line(lines).startswith("built "), "\n".join(lines)
    assert len(notes_of_version(lines)) == 1
    listed = pb.read_manifest(plan.manifest)
    assert [rel.rpartition("/")[2] for rel in listed if rel.endswith("-Fields.json")] == ["QZX-S01-03-Fields.json"]
    paired = {rel.rpartition("/")[2] for rel in listed if rel.endswith(".md") and "<!-- from:" in plan.text(rel)}
    assert paired == {"QZX-S01-03-Orchestration.md", "QZX-S01-03-Recovery.md", "QZX-S01-03-01-Sonnet-ReportRows.md"}
    assert "OMITTED: Schema Pin (spec omit_sections)" in plan.text(PARSE)
    typed = next(plan.text(rel) for rel in listed if rel.endswith("S01-03-01-Sonnet-ReportRows.md"))
    assert "(spec omit_sections)" not in typed
    assert not notes_of_version(plan.run("keys")[1])


def test_the_lint_copy_shares_only_the_typed_sessions(plan):
    late_session(plan)
    fields = plan.merged()
    out = tb.lintable(fields)
    old, _middle, late = zip(fields["sprints"][0]["sessions"], out["sprints"][0]["sessions"], strict=True)
    assert late[0] is late[1] and old[0] is not old[1]
    assert "output_k" not in old[1]["tasks"][0] and "omit_code_sections" not in out
    assert out["facts"] is fields["facts"]


# ---------------------------------------------------------------- the last copies

def test_the_copy_of_a_dropped_session_is_not_read(plan):
    plan.fill()
    plan.run("build")
    notes = []
    assert len(tb.last_copies(plan.out, plan.spec, plan.manifest, notes)) == 2
    del plan.spec["sprints"][0]["sessions"][1]
    assert [copy["session"]["number"] for copy in tb.last_copies(plan.out, plan.spec, plan.manifest, notes)] == [1]
    assert tb.last_copies(plan.out / "absent", plan.spec, plan.manifest, notes) == [] and notes == []


@pytest.mark.parametrize("fresh", ["LedgerAlpha", "LedgerZeta"])
def test_the_copy_of_the_last_build_wins_over_a_stale_one(plan, fresh):
    plan.fill()
    plan.run("build")
    shutil.copytree(plan.out / "Sprint-01-LedgerCore", plan.out / f"Sprint-01-{fresh}")
    other = plan.out / f"Sprint-01-{fresh}" / "Session-01-ReadPath" / "QZX-S01-01-Fields.json"
    other.write_text(re.sub("Read the ledger", "Stale", other.read_text(encoding="utf-8")), encoding="utf-8")
    first = tb.last_copies(plan.out, plan.spec, plan.manifest, [])[0]
    assert "Stale" not in json.dumps(first)


def test_only_build_turns_the_design_parts_on_and_each_command_reads_the_copies(plan, monkeypatch):
    plan.fill()
    seen, real, derive = [], sp.lint_spec, pf.derive
    monkeypatch.setattr(sp, "lint_spec", lambda *args, **more: seen.append(more["design_parts"]) or real(*args, **more))
    monkeypatch.setattr(pf, "derive", lambda spec, root, last_copy=None, **more: seen.append(len(last_copy)) or derive(spec, root, last_copy, **more))
    plan.run("build")
    for command in ("keys", "lint", "build"):
        plan.run(command)
    assert [entry for entry in seen if isinstance(entry, bool)] == [True, False, False, True]
    assert [entry for entry in seen if not isinstance(entry, bool)][:4] == [0, 2, 2, 2]


def test_the_copy_of_the_present_abbreviation_is_read(plan):
    plan.fill()
    plan.run("build")
    other = (plan.out / COPIES[0]).with_name("ABC-S01-01-Fields.json")  # a rebuild deletes no file of the old abbreviation
    other.write_text(plan.text(COPIES[0]).replace("Read the ledger", "Stale"), encoding="utf-8")
    notes = []
    assert "Stale" not in json.dumps(tb.last_copies(plan.out, plan.spec, plan.manifest, notes)[0]) and notes == []
    (plan.out / COPIES[0]).write_text("{", encoding="utf-8")
    assert [copy["session"]["number"] for copy in tb.last_copies(plan.out, plan.spec, plan.manifest, notes)] == [2] and COPIES[0] in notes[0]


@pytest.mark.parametrize("meta", [False, True])
def test_the_manifest_names_the_plan_folder_from_the_project_root(plan, meta):
    if meta:
        make_meta(plan)
    plan.fill()
    plan.answer()
    plan.run("build")
    manifest = plan.bodies / "QZX-META-build-manifest.json" if meta else plan.manifest
    assert tb.read_place(manifest) == "planwise/Plans/OrchardLedger" + ("/Meta-QZX" if meta else "")
    assert (plan.root / tb.read_place(manifest) / COPIES[0]).is_file()
    data = json.loads(manifest.read_text(encoding="utf-8"))
    for value in (None, 5, " ", "absent"):
        manifest.write_text(json.dumps({**data, "plan_dir": value}), encoding="utf-8")
        code, lines = plan.run("lint")
        assert code == 0, "\n".join(lines)


def test_a_plan_of_version_1_keeps_no_plan_folder(plan):
    version_1(plan)
    plan.run("build")
    assert "plan_dir" not in json.loads(plan.manifest.read_text(encoding="utf-8"))


def test_a_failed_write_leaves_the_old_manifest_whole(plan, monkeypatch):
    plan.fill()
    plan.run("build")
    before = plan.manifest.read_bytes()
    with simulated_errors() as sim:
        monkeypatch.setattr("os.replace", sim.side_effect(OSError("the disk is full")))
        assert plan.run("build")[0] == 3
    assert plan.manifest.read_bytes() == before and not list(plan.bodies.glob("*.tmp"))


def test_an_entry_that_the_lint_removes_is_no_changed_value(plan, monkeypatch):
    plan.fill()
    real = sp.lint_spec

    def lint(spec, *args, **more):
        errors = real(spec, *args, **more)
        spec["sprints"][0]["sessions"][0]["tasks"][1]["depends_on"] = []
        return errors

    monkeypatch.setattr(sp, "lint_spec", lint)
    plan.run("build")
    assert json.loads(plan.text(COPIES[0]))["session"]["tasks"][1]["depends_on"] == []
    plan.run("build")
    assert not (plan.bodies / RECORD).exists()


def test_the_changed_values_reach_the_render(plan):
    plan.fill()
    plan.run("build")
    plan.task["title"] = "Read the ledger file into plain rows"
    plan.spec["sprints"][0]["sessions"][0]["tasks"][0]["title"] = plan.task.pop("title")
    plan.run("build")
    log = [" ".join(row) for row in table_under(plan.text(SPRINT_PLAN), "| Date | Change")]
    assert any("title" in row for row in log[1:]), log


# ---------------------------------------------------------------- the dates and the log of the last texts

def new_objective(plan, text):
    """Put a section body over the objective of the Sprint Plan."""
    path = plan.bodies / "QZX-bodies-plan.md"
    lines = path.read_text(encoding="utf-8").split("\n")
    at = lines.index("<!-- doc: S01 -->")
    key = "<!-- section: ## Sprint Objective -->"
    if key in lines:
        lines[lines.index(key) + 1] = text
    else:
        at = next(k for k in range(at, len(lines)) if lines[k].startswith("<!-- fill: 2-3 sentences describing what this sprint"))
        end = next(k for k in range(at + 1, len(lines)) if lines[k].startswith("<!-- "))
        lines[at:end] = [key, text, ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def log_of(plan, rel=SPRINT_PLAN):
    return [row for row in table_under(plan.text(rel), "| Date | Change")[1:]]


def footer(plan, rel=MASTER):
    return [line for line in plan.text(rel).split("\n") if line.startswith("*Last Updated:")]


@pytest.mark.parametrize("meta", [False, True])
def test_a_build_without_a_change_leaves_each_file_as_it_is(plan, meta):
    if meta:
        make_meta(plan)
    plan.fill()
    new_objective(plan, "The sprint reads the ledger.")
    for day in ("2030-02-01", "2030-02-02"):  # the second build measures the files of the plan
        _code, lines = plan.run("build", "--date", day)
        assert built_line(lines).startswith("built "), "\n".join(lines)
    before = plan.tree()
    plan.run("build", "--date", "2030-02-03")
    assert {rel for rel, data in plan.tree().items() if before.get(rel) != data} == set()


def test_a_changed_body_text_gives_one_row_and_one_date(plan):
    plan.fill()
    new_objective(plan, "The sprint reads the ledger.")
    plan.run("build", "--date", "2030-02-01")
    rows, foot = log_of(plan), footer(plan)
    new_objective(plan, "The sprint reads each ledger.")
    for day in ("2030-02-02", "2030-02-03"):
        plan.run("build", "--date", day)
    assert log_of(plan)[:-1] == rows and log_of(plan)[-1][0] == "2030-02-02"
    assert footer(plan) == foot  # the Master Plan does not show the text


def test_a_status_that_a_gate_wrote_is_no_change(plan, monkeypatch):
    plan.fill()
    monkeypatch.setattr(pb, "gate_dependencies", lambda *_args, **_more: ("finding", "error=1 warning=0", ["one"]))
    plan.run("build", "--date", "2030-02-01")
    assert "**Status:** PLANNING" in plan.text(MASTER)
    plan.run("build", "--date", "2030-02-02")
    before = plan.text(MASTER)
    plan.run("build", "--date", "2030-02-03")
    assert plan.text(MASTER) == before and "2030-02-01" in footer(plan)[0]


def test_a_file_with_windows_line_ends_keeps_its_log(plan):
    plan.fill()
    plan.run("build", "--date", "2030-02-01")
    plan.run("build", "--date", "2030-02-02")
    path = plan.out / SPRINT_PLAN
    text = path.read_bytes()
    path.write_bytes(text.replace(b"\n", b"\r\n"))
    _code, lines = plan.run("build", "--date", "2030-02-03")
    assert built_line(lines).startswith("built ")
    rows = log_of(plan)
    assert len(rows) == 1 and rows[0][0] == "2030-02-01"


# ---------------------------------------------------------------- the estimates

def test_the_first_build_shows_one_figure_for_each_task(plan):
    def figure(files):
        found = re.search(r"^\*\*Estimated Tokens:\*\* (~[\d.]+K)", files[PARSE], re.MULTILINE)[1]
        for rel in (ORCHESTRATION, SPRINT_PLAN):
            assert table_under(files[rel], "| # | Task | Agent | Est. Tokens")[1][3] == found, rel
        return found

    plan.fill()
    built = pb.render_core(plan.spec_path, sp.DEFAULT_TEMPLATES, project_root=plan.root, config=sp.load_render_config(plan.config_path))
    figure(built[1])
    plan.run("build")
    figure({rel: plan.text(rel) for rel in (PARSE, ORCHESTRATION, SPRINT_PLAN)})  # behind the write-back
    _code, lines = plan.run("build")  # the task file stands on the disk now, so the price knows its size
    parse = figure({rel: plan.text(rel) for rel in (PARSE, ORCHESTRATION, SPRINT_PLAN)})
    assert f"delta task=S01-01-01 spec={parse[1:-1].removesuffix('.0')} measured={parse[1:-1]}" in [line for line in lines if line.startswith("delta ")]


def test_the_header_the_script_and_the_rule_give_one_count_of_turns(plan, monkeypatch):
    plan.spec["sprints"][0]["sessions"][0].update(mode="DELEGATED", mode_reason="The parser needs a window of its own")
    plan.fill()
    plan.run("build")
    files = [path for path in sorted(plan.out.rglob("*.md")) if re.search(r"-S\d+-\d+-\d+-", path.name)]
    headers = {path: turn_estimate.read_line(path.read_text(encoding="utf-8").splitlines()).value for path in files}
    assert headers[plan.out / PARSE] == 11 and len(files) == 3
    plan.capsys.readouterr()
    assert turn_estimate.main(list(map(str, files))) == 0
    counted = re.findall(r": about (\d+) tool calls \(", plan.capsys.readouterr().out)
    assert [int(number) for number in counted] == list(headers.values())
    monkeypatch.setattr(turn_estimate, "turn_limit", lambda _root: 1)
    _code, lines = plan.run("lint")
    refused = re.findall(r"the task needs about (\d+) tool calls", "\n".join(lines))
    assert [int(number) for number in refused] == [headers[path] for path in files if "-S01-01-" in path.name]


def test_one_walk_gives_the_price_of_each_task(plan):
    spec, _errors = plan.derived()
    session = spec["sprints"][0]["sessions"][0]
    walk = list(pf._walk(spec, plan.config, plan.root))
    for task in session["tasks"]:
        assert pf.price(spec, session, task, root=plan.root, config=plan.config, walk=walk) == pf.price(spec, session, task, root=plan.root)


# ---------------------------------------------------------------- the answers

def answers_of(plan):
    return [json.loads(line) for line in (plan.bodies / ANSWERS).read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("command", ["lint", "build"])
def test_a_command_keeps_the_answers_and_asks_again_after_a_changed_text(plan, command):
    plan.fill()
    plan.run("keys")
    assert not (plan.bodies / ANSWERS).exists()
    plan.run(command)
    [old] = answers_of(plan)
    assert (old["ask"], old["about"], old["answer"]) == ("who-reads", "outputs[0]", "The owner of the ledger")
    plan.report["outputs"][0]["adds_bytes"] = "21 lines"
    plan.store()
    before = plan.tree()
    code, lines = plan.run(command)
    [error] = lints(lines)
    assert code == 2 and "sprint[0].session[1].task[0].answers[0]" in error and "`outputs[0]`" in error and "who-reads" in error
    assert plan.tree() == before
    plan.report["answers"][0]["reason"] = "One more line changes no reader"
    _code, lines = plan.run(command)
    assert lints(lines) == []
    assert [row["reason"] for row in answers_of(plan)] == ["One more line changes no reader"]


@pytest.mark.parametrize("about", ["plan", "sprints", "sprints[0]", "sprints[0].sessions[0]"])
def test_an_answer_about_several_tasks_stays_until_its_evidence_changes(plan, monkeypatch, about):
    def lacking(words):
        ask = SimpleNamespace(id="no-gate", about=about, words="Which gate?", seen=words, moment="spec")
        monkeypatch.setattr(sp, "_lint_answers", lambda *_args: None)
        monkeypatch.setattr(plan_answer_rules, "_asked", lambda *_args: ([ask], set()))
        return tb._answers_of(spec, spec, plan.bodies, plan.root, plan.config)
    plan.fill()
    spec = plan.merged()
    spec["answers"] = [{"ask": "no-gate", "about": about, "answer": "dismiss", "reason": "The repo has no lint"}]
    data, errors = lacking("no lint command")
    assert errors == []
    (plan.bodies / ANSWERS).write_bytes(data)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]["adds_bytes"] = 77
    assert lacking("no lint command") == (data, [])
    [error] = lacking("no test command")[1]
    assert f"`{about}`" in error and "no-gate" in error


def test_a_question_of_the_project_is_asked_again_when_its_words_change(plan):
    plan.fill()
    plan.spec.setdefault("answers", []).append({"ask": "who-pays", "about": "plan", "answer": "The owner of the ledger"})

    def lint(words):
        plan.config_path.write_text(CONFIG + f"plan_checks:\n  - id: who-pays\n    kind: question\n    words: \"{words}\"\n    bad: \"TBD\"\n    good: \"The owner\"\n", encoding="utf-8")
        return lints(plan.run("lint")[1])

    assert lint("Who pays for the runs?") == []
    plan.report["steps"][0]["text"] += " Sort it."
    assert lint("Who pays for the runs?") == []
    [error] = lint("Who pays for the paid runs?")
    assert "who-pays" in error and "`plan`" in error


def test_a_value_that_the_build_computes_asks_nothing_again(plan):
    plan.fill()
    plan.answer()
    plan.run("lint")
    before = answers_of(plan)
    _write(plan.root, "docs/long-notes.md")
    (plan.root / "docs/long-notes.md").write_text("A line that is much longer than each other line of these notes.\n" * 50, encoding="utf-8")
    code, lines = plan.run("lint")
    assert code == 0 and lints(lines) == [] and answers_of(plan) == before


@pytest.mark.parametrize("line", ["{", "[1]", "7", '{"at": 5, "ask": "a", "about": "b", "answer": "c", "reason": "", "hash": ""}', '{"at": "plan.answers[0]"}', "[" * 9000])
def test_a_line_of_the_answers_file_that_nobody_can_read_is_named(plan, line):
    plan.fill()
    plan.answer()
    plan.run("lint")
    path, count = plan.bodies / ANSWERS, len(answers_of(plan))
    path.write_text(f"{path.read_text(encoding='utf-8')}{line}\n", encoding="utf-8")
    code, lines = plan.run("lint")
    assert code == 2 and lints(lines)[0].startswith(f"LINT: {ANSWERS}:{count + 1}: this line is no answer")
    path.unlink()
    assert plan.run("lint")[0] == 0 and len(answers_of(plan)) == count


def two_answers(plan, monkeypatch):
    """The two tasks of the first session answer one question in the same words, about different outputs. Nobody asked it of this small plan."""
    monkeypatch.setattr(sp, "_lint_answers", lambda *_args: None)
    for task in (plan.task, plan.index):
        task["answers"] = [{"ask": "who-reads", "about": "outputs[0]", "answer": "The owner of the ledger"}]
    plan.fill()


def test_the_dismissal_of_a_hit_is_not_asked_again_after_a_changed_field(plan, monkeypatch):
    monkeypatch.setattr(sp, "_lint_answers", lambda *_args: None)
    plan.report["answers"] += [{"ask": ask, "about": "criteria[0]", "answer": "dismiss", "reason": "The page is short"}
                               for ask in ("vague-word:0123456789ab", "vague-word:*")]
    plan.fill()
    plan.run("lint")
    old = answers_of(plan)
    plan.report["criteria"][0]["text"] = "The report names the format of a row."
    assert lints(plan.run("lint")[1]) == [] and answers_of(plan) == old and old[1]["hash"] == old[2]["hash"]


@pytest.mark.parametrize("command", ["lint", "build"])
def test_an_answer_follows_its_task_to_another_place(plan, monkeypatch, command):
    two_answers(plan, monkeypatch)
    plan.run(command)
    old = answers_of(plan)
    assert old[1]["names"] == ["LedgerCore", "ReadPath", plan.spec["sprints"][0]["sessions"][0]["tasks"][1]["name"]]
    for tasks in (plan.spec["sprints"][0]["sessions"][0]["tasks"], plan.files["S01-01"]["tasks"]):
        tasks.reverse()
    spec, typed = plan.merged(), plan.merged()
    data, errors = tb._answers_of(spec, typed, plan.bodies, plan.root, plan.config)
    assert errors == [] and [json.loads(line)["hash"] for line in data.decode().splitlines()] == [old[1]["hash"], old[0]["hash"], old[2]["hash"]]
    typed["sprints"][0]["sessions"][0]["tasks"][0]["outputs"][0]["adds_bytes"] = 401
    [error] = tb._answers_of(spec, typed, plan.bodies, plan.root, plan.config)[1]
    assert error.startswith("sprint[0].session[0].task[0].answers[0]: ")


def test_a_line_without_names_counts_only_while_the_last_build_had_the_names_there(plan, monkeypatch):
    two_answers(plan, monkeypatch)
    plan.run("build")
    rows = [{key: value for key, value in row.items() if key != "names"} | {"hash": "old"} for row in answers_of(plan)]
    (plan.bodies / ANSWERS).write_text("".join(f"{json.dumps(row)}\n" for row in rows), encoding="utf-8")
    copies = tb.last_copies(plan.out, plan.spec, plan.manifest, [])

    def errors():
        return tb._answers_of(plan.merged(), plan.merged(), plan.bodies, plan.root, plan.config, copies)[1]

    assert len(errors()) == 3
    for tasks in (plan.spec["sprints"][0]["sessions"][0]["tasks"], plan.files["S01-01"]["tasks"]):
        tasks.reverse()
    assert [error.split(":")[0] for error in errors()] == ["sprint[0].session[1].task[0].answers[0]"]


@pytest.mark.parametrize("path", ["docs/index-notes.md", "./docs/index-notes.md"])
@pytest.mark.parametrize("status", ["PENDING", "IN_PROGRESS", "COMPLETE"])
def test_the_work_of_the_plan_asks_no_answer_again(plan, monkeypatch, status, path):
    monkeypatch.setattr(sp, "_lint_answers", lambda *_args: None)  # nobody asked this question
    plan.index["answers"] = [{"ask": "who-reads", "about": f"{path} ## Keys", "answer": "The owner of the ledger"}]
    plan.fill()
    plan.run("lint")
    old = answers_of(plan)[0]
    _recovery(plan, "COMPLETE", status)
    file = plan.root / "docs/index-notes.md"
    file.write_text(file.read_text(encoding="utf-8").replace("Keys are sorted.", "Keys are sorted.\nEach key stands once."), encoding="utf-8")

    lines = plan.run("lint")[1]
    if status == "PENDING":
        assert len(lints(lines)) == 1 and "## Keys` changed since the answer" in lints(lines)[0]
        return
    assert lints(lines) == [] and answers_of(plan)[0]["hash"] == old["hash"]
    plan.index["answers"][0]["reason"] = "The order changed"
    assert lints(plan.run("lint")[1]) == [] and answers_of(plan)[0]["hash"] != old["hash"]


def test_a_failed_replace_leaves_the_old_answers_whole(plan, monkeypatch):
    plan.fill()
    plan.run("lint")
    plan.report["answers"][0]["reason"] = "Another reason"
    plan.store()
    before = plan.tree()
    with simulated_errors() as sim:
        monkeypatch.setattr("os.replace", sim.side_effect(OSError("the disk is full")))
        code, lines = plan.run("lint")
    assert code == 2 and any(f"{ANSWERS}: cannot keep the answers in this file: the disk is full" in line for line in lints(lines))
    assert plan.tree() == before


def test_a_plan_whose_last_answer_went_empties_the_file(plan):
    plan.fill()
    plan.run("lint")
    (plan.bodies / ANSWERS).write_text("{", encoding="utf-8")  # nothing is compared with it
    del plan.report["answers"]
    spec, _errors = plan.derived()
    data, errors = tb._answers_of(spec, plan.merged(), plan.bodies, plan.root, plan.config)
    assert (data, errors) == (b"", [])
    assert tb.keep_answers({"fields": spec, "answers": data}, plan.bodies) == [] and (plan.bodies / ANSWERS).read_bytes() == b""
    (plan.bodies / ANSWERS).unlink()
    assert tb._answers_of(spec, plan.merged(), plan.bodies, plan.root, plan.config) == (None, [])


def test_a_build_that_a_hand_edit_refuses_keeps_no_answer(plan):
    plan.fill()
    plan.run("build")
    (plan.bodies / ANSWERS).unlink()
    (plan.out / MASTER).write_text("mine", encoding="utf-8")
    assert plan.run("build")[0] == 2 and not (plan.bodies / ANSWERS).exists()


def test_a_plan_of_version_1_keeps_no_answers_file(plan):
    version_1(plan)
    plan.run("lint")
    plan.run("build")
    assert not (plan.bodies / ANSWERS).exists()


# ---------------------------------------------------------------- a task that has started

def started(plan, status="IN_PROGRESS"):
    """The copies of a first derive, behind which the first task works on its files."""
    spec, errors = plan.derived()
    assert errors == []
    copies = [json.loads(pf.session_copy(spec, session, root=plan.root)) for session in spec["sprints"][0]["sessions"]]
    _recovery(plan, status, "PENDING")
    _write(plan.root, "src/orchard/parse.py", "src/orchard/cells.py", "docs/parse-notes.md")
    (plan.root / "src/orchard/cells.py").write_text("x = 'a very long line of the new module, which moves the mean of its kind'\n" * 80, encoding="utf-8")
    return copies


def first_task(plan, copies):
    spec, errors = plan.derived(last=copies)
    assert errors == []
    return spec["sprints"][0]["sessions"][0]["tasks"][0]


@pytest.mark.parametrize("status", ["IN_PROGRESS", "COMPLETE"])
def test_a_started_task_keeps_its_growth_in_lines(plan, status):
    copies = started(plan, status)
    old = copies[0]["session"]["tasks"][0]["outputs"][0]
    assert first_task(plan, [])["outputs"][0]["adds_bytes"] != old["adds_bytes"]
    new = first_task(plan, copies)["outputs"][0]
    assert (new["adds_bytes"], new["size_from"]) == (old["adds_bytes"], old["size_from"])


@pytest.mark.parametrize("typed,held", [
    ("90 lines", True), ("91 lines", False), ("9 lines", False), ("90 lines like src/orchard/index.py", False), ("0.5 x docs/index-notes.md", False)])
def test_a_changed_growth_of_a_started_task_is_measured_again(plan, typed, held):
    copies = started(plan)
    plan.task["outputs"][0]["adds_bytes"] = typed
    old, new = copies[0]["session"]["tasks"][0]["outputs"][0], first_task(plan, copies)["outputs"][0]
    assert (new["adds_bytes"] == old["adds_bytes"]) is held


@pytest.mark.parametrize("share", ["2 x docs/index-notes.md", "0.5 x docs/index-notes.md", "0.5 x ./docs/index-notes.md", "1.5 x reads", "3 lines like docs/index-notes.md"])
@pytest.mark.parametrize("name", ["docs/parse-notes.md", "docs/index-notes.md"])
def test_a_started_task_keeps_its_share(plan, share, name):
    out = plan.index["outputs"][0] if name == "docs/index-notes.md" else plan.task["outputs"][1]
    out.pop("size_from", None)
    out["adds_bytes"] = share
    spec, _errors = plan.derived()
    copies = [json.loads(pf.session_copy(spec, session, root=plan.root)) for session in spec["sprints"][0]["sessions"]]
    old = next(row for task in copies[0]["session"]["tasks"] for row in task["outputs"] if row["path"] == name)
    assert isinstance(old["adds_bytes"], int)
    _recovery(plan, "IN_PROGRESS", "IN_PROGRESS")
    for path in ("docs/index-notes.md", "docs/orchard-guide.md"):
        (plan.root / path).write_text((plan.root / path).read_text(encoding="utf-8") + "One more line of the task.\n" * 9, encoding="utf-8")
    spec, _errors = plan.derived(last=copies)
    new = next(row for task in spec["sprints"][0]["sessions"][0]["tasks"] for row in task["outputs"] if row["path"] == name)
    assert (new["adds_bytes"], new["size_from"]) == (old["adds_bytes"], old["size_from"])


def test_a_pending_task_measures_its_growth_each_time(plan):
    copies = started(plan, "PENDING")
    assert first_task(plan, copies)["outputs"][0]["adds_bytes"] != copies[0]["session"]["tasks"][0]["outputs"][0]["adds_bytes"]


@pytest.mark.parametrize("key", ["literal_from", "passes_on"])
def test_a_started_task_keeps_the_producer_and_the_sample_of_a_check(plan, key):
    """The second task has the check here, because its change gives the sample."""
    plan.index["criteria"][0]["checks"].append({"command": "grep -c 'file order' docs/index-notes.md", "expect": ["= 1"], "fails_on": "today"})
    spec, errors = plan.derived()
    assert errors == []
    copies = [json.loads(pf.session_copy(spec, session, root=plan.root)) for session in spec["sprints"][0]["sessions"]]
    old = copies[0]["session"]["tasks"][1]["criteria"][0]["checks"][1]
    assert old[key]
    _recovery(plan, "COMPLETE", "IN_PROGRESS")
    path = plan.root / "docs/index-notes.md"
    path.write_text(path.read_text(encoding="utf-8").replace("Keys are sorted.", "Keys keep the file order."), encoding="utf-8")

    def value(last):
        check = plan.derived(last=last)[0]["sprints"][0]["sessions"][0]["tasks"][1]["criteria"][0]["checks"][1]
        return check.get(key)

    assert value(copies) == old[key]
    plan.index["criteria"][0]["checks"][1][key] = "typed" if key == "passes_on" else ["step 1"]
    assert value(copies) == plan.index["criteria"][0]["checks"][1][key]
    del plan.index["criteria"][0]["checks"][1][key]
    plan.index["criteria"][0]["checks"][1]["command"] = "grep -c 'the file' docs/index-notes.md"
    assert value(copies) == value([])


def limits(plan, builds=True):
    ready = tb.prepare(plan.spec, plan.spec_path, sp.DEFAULT_TEMPLATES, bodies_dir=plan.bodies, project_root=plan.root,
                       config=sp.load_render_config(plan.config_path), plan_dir=plan.out, state={} if builds else None)
    assert ready.errors == []
    spec = ready.fields
    return spec, {out["path"]: out["limit"] for task in spec["sprints"][0]["sessions"][0]["tasks"] for out in task["outputs"]}


def test_a_started_task_keeps_the_limits_of_its_files(plan):
    plan.index["outputs"][0].update(adds_bytes=400)
    plan.fill()
    plan.run("build")
    _spec, before = limits(plan)
    path = plan.root / "docs/index-notes.md"
    before_bytes = path.stat().st_size
    copy = json.loads(plan.text(COPIES[0]))
    assert {out["path"]: out["limit"] for task in copy["session"]["tasks"] for out in task["outputs"]} == before
    recovery = plan.out / COPIES[0].replace("-Fields.json", "-Recovery.md")
    text = recovery.read_text(encoding="utf-8")
    recovery.write_text(text.replace("PENDING", "IN_PROGRESS"), encoding="utf-8")
    path.write_text(path.read_text(encoding="utf-8") + "x" * 9000, encoding="utf-8")
    spec, after = limits(plan)
    assert after == before
    out = spec["sprints"][0]["sessions"][0]["tasks"][1]["outputs"][0]
    assert pf.ceiling(spec, out, plan.root, plan.config) == (before["docs/index-notes.md"]["size"], before["docs/index-notes.md"]["unit"])
    if "room" in out["limit"]:
        walk = list(pf._walk(spec, plan.config, plan.root))
        assert pf.ceiling(spec, out, plan.root, plan.config, tasks=walk)[0] == path.stat().st_size + out["limit"]["room"]
        assert out["limit"]["size"] == before_bytes + out["limit"]["room"]


# ---------------------------------------------------------------- the Sprint Signoff of a Meta plan

def test_the_signoff_of_a_meta_plan_has_the_name_of_its_siblings(plan):
    make_meta(plan)
    plan.fill()
    new_objective(plan, "The close writes QZX-S01-Sprint-Signoff.md.")
    plan.run("build")
    listed = pb.read_manifest(plan.bodies / "QZX-META-build-manifest.json")
    name = SIGNOFF.replace("QZX-", "QZX-META-")
    assert name in listed and SIGNOFF not in listed
    texts = [(plan.out / "Meta-QZX" / rel).read_text(encoding="utf-8") for rel in listed if rel.endswith(".md")]
    assert not [text for text in texts if "QZX-S01-Sprint-Signoff" in text] and any("QZX-META-S01-Sprint-Signoff.md" in text for text in texts)
    assert pb.meta_tree({"a.md": "QZX-S01-Sprint-Signoff.md"}, "QZX")["a.md"] == "QZX-S01-Sprint-Signoff.md"  # as in version 1
