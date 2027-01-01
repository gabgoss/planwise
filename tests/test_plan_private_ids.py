"""Tests for scripts/plan_private_ids.py: one search pattern for the private ids of a plan."""

import copy
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import config_loader
import generate_plans_index as gpi
import plan_fields as pf
import plan_private_ids as private
import scaffold_plan as sp
import test_plan_fields as base
from test_plan_fields import _lints, _one, _write, make_spec

# pytest finds a fixture by its name in the module of the test.
sample = base.sample


def _own(spec):
    return next(fact for fact in spec["facts"] if fact["id"].endswith("own_ids"))


def _pattern(sample, **config):
    spec, errors = sample.derived(config=config)
    assert errors == []
    return _own(spec)["value"]


def _index(sample, *rows):
    """A generated plans index with a row for each (abbreviation, name)."""
    path = sample.config["_plans_dir"] / "00-Index-Plans.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    (sample.root / "planwise" / "config.yaml").write_text(
        'project:\n  name: "Orchard"\n  planwise_root: "planwise"\n  plans_dir: "Plans"\n  index_files:\n    plans: "00-Index-Plans.md"\n', encoding="utf-8")
    config = config_loader.load_config(config_path=sample.root / "planwise" / "config.yaml")
    mark = f"{gpi.TABLE_HEADER}\n{gpi.TABLE_SEPARATOR}\n"
    text = "".join(f"| {abbrev} | {name} | PLANNING | 2030-01-15 | 2030-01-15 | [{name}/]({name}/) |\n" for abbrev, name in rows)
    path.write_text(gpi.render_plans_index(config).frame.replace(mark, mark + text, 1), encoding="utf-8")
    return config


def test_a_new_item_joins_the_pattern_at_the_next_derive(sample):
    spec, _errors = sample.derived()
    assert not re.search(_own(spec)["value"], "see D10") and re.search(_own(spec)["value"], "see D1.")
    spec["items"].append({"id": "D10", "kind": "requirement", "statement": "The rows go on.", "tasks": ["QZX-S01-01-01"]})
    assert pf.derive(spec, sample.root, config=sample.config) == []
    assert re.search(_own(spec)["value"], "see D10")
    assert [fact["id"] for fact in spec["facts"]].count("own_ids") == 1


def test_the_pattern_knows_the_abbreviation_of_each_plan_in_the_index(sample):
    text = "as in the plan CDR"
    assert not re.search(_pattern(sample), text)
    config = _index(sample, ("CDR", "CiderPress"), ("QZX", "OrchardLedger"))
    assert re.search(_pattern(sample, **config), text)


def test_the_plan_folders_count_without_an_index(sample):
    path = sample.config["_plans_dir"] / "CiderPress" / "CDR-Master-Plan.md"
    path.parent.mkdir(parents=True)
    path.write_text("# CiderPress\n", encoding="utf-8")
    assert re.search(_pattern(sample), "as in the plan CDR")


HITS = ["QZX", "qzx-s01-02", "QZX-S01-01-01", "S01-02-01", "s01-02", "D1", "d1", "(N1)", "S01-02.N1", "OrchardLedger/", "Sprint-01-LedgerCore", "Session-02-WriteReport", "cdr-s02-01"]
MISSES = ["QZXY", "AQZX", "D11", "AD1", "S1-2", "XS01-02", "ledgercore", "a cdr of rows", "MyCDRs", "", "--", "Qzx"]


def test_the_pattern_matches_the_ids_in_python_and_in_the_shell(sample, tmp_path):
    pattern = _pattern(sample, **_index(sample, ("CDR", "CiderPress")))
    assert [text for text in HITS if not re.search(pattern, text)] == [] and [text for text in MISSES if re.search(pattern, text)] == []
    (tmp_path / "lines.txt").write_text("\n".join([*HITS, *MISSES]) + "\n", encoding="utf-8", newline="\n")
    (tmp_path / "pattern.txt").write_text(pattern + "\n", encoding="utf-8", newline="\n")
    try:
        done = subprocess.run(["grep", "-E", "-f", "pattern.txt", "lines.txt"], cwd=tmp_path, capture_output=True, text=True, check=False)
    except OSError:
        pytest.skip("no grep on this machine")
    assert (done.stdout.splitlines(), done.stderr) == (HITS, "")


@pytest.mark.parametrize(("name", "held", "missed"), [
    ("Cider (v1.2)+", "the Cider (v1.2)+ plan", "Cider (v1x2)"), ("Press's $HOME", "Press's $HOME", "Press"), ("a|b[c]^{2}", "a|b[c]^{2}", "a")])
def test_the_marks_of_a_name_are_no_marks_of_the_pattern(name, held, missed):
    pattern = private.pattern_of([name], [])
    assert re.search(pattern, held) and not re.search(pattern, missed)
    assert not re.search(r"['\"`$\\](?!b)", pattern.replace("[$]", "")), "a quote of the shell can stand around the pattern"


@pytest.mark.parametrize("change", [
    lambda s: s.spec["facts"].append({"id": "own_ids", "kind": "value", "value": 3, "from": "assumption"}),
    lambda s: s.files["S01-02"]["facts"].append({"id": "own_ids", "kind": "pattern", "value": "x", "from": "assumption", "matches": "x", "matches_not": "y"})])
def test_a_plan_that_defines_the_fact_is_refused(sample, change):
    change(sample)
    spec, errors = sample.derived()
    _one(errors, "own_ids", "belongs to the build")
    before = copy.deepcopy(spec)
    assert len(pf.derive(spec, sample.root, config=sample.config)) == 1 and spec == before


def test_a_name_that_no_shipped_file_holds_is_private(sample):
    def fact(name, value, **more):
        sample.spec["facts"].append({"id": name, "kind": "name", "value": value, "from": "assumption", **more})
    fact("sorted", "index_rows")
    fact("secret", "blue_heron")
    fact("file", "src/orchard/index.py")
    fact("ships", "parse_rows")
    fact("part", "index_row")
    sample.hold_parts()
    (sample.root / "planwise" / "notes.md").write_text("blue_heron\n", encoding="utf-8")
    pattern = _pattern(sample)
    assert [word for word in ("index_rows", "blue_heron", "src/orchard/index.py", "parse_rows", "index_row") if re.search(pattern, word)] == ["blue_heron", "index_row"]


def test_a_command_cites_the_pattern_and_the_lint_takes_it(sample):
    sample.task["steps"][1]["runs"] = [{"command": "grep -rcE '{fact:own_ids}' src", "expect": ["= 0"], "expect_from": "arithmetic: none may stand there"}]
    assert not [error for error in _lints(sample) if "own_ids" in error]
    spec, _errors = sample.derived()
    task = sp._plan_tasks(spec)[0]
    assert pf.substitute("grep -rcE '{fact:own_ids}' src", spec, task, command=True) == (f"grep -rcE '{_own(spec)['value']}' src", [])


def test_a_second_derive_and_a_plan_of_version_1(sample, tmp_path):
    spec, _errors = sample.derived()
    before = copy.deepcopy(spec)
    assert pf.derive(spec, sample.root, config=sample.config) == [] and spec == before
    old = make_spec()
    assert pf.derive(old, tmp_path) == [] and old == make_spec()


def test_a_new_session_of_an_old_plan_gets_the_pattern(sample):
    late = {**sample.spec["sprints"][0]["sessions"][1], "number": 3, "spec_version": 2}
    late["tasks"][0]["depends_on"] = []
    sample.files["S01-02"]["items"][0]["tasks"] = ["QZX-S01-03-01"]
    old = make_spec()
    old["sprints"][0]["sessions"].append(late)
    sample.spec, sample.files = old, {"S01-03": sample.files["S01-02"]}
    _write(sample.root, "docs/parse-notes.md")
    pattern = _pattern(sample)
    assert re.search(pattern, "QZX-S01-03") and re.search(pattern, "N1")
    spec, _errors = sample.derived()
    assert [fact["id"] for fact in spec["facts"]] == ["S01-03.row_limit", "S01-03.own_ids"]
    assert pf.substitute("{fact:own_ids}", spec) == (pattern, [])
    assert not [error for error in _lints(sample) if "own_ids" in error]


def test_without_a_root_or_a_config_the_ids_of_the_plan_remain(sample):
    spec = sample.merged()
    assert pf.derive(spec, None) == []
    assert re.search(_own(spec)["value"], "QZX-S01-01")


@pytest.mark.parametrize("folder_max", [40, 20])
def test_the_pattern_matches_the_folder_names_as_typed_and_as_the_build_cuts_them(sample, folder_max):
    """A shipped text can name a folder of the disk, or the name that the author typed."""
    sprint = sample.spec["sprints"][0]
    sprint["name"], sprint["sessions"][0]["name"] = "LedgerCoreWithEachRowAndEachColumnOfTheOrchard", "ReadPathOfEachLedgerInTheOrchardWithItsNotes"
    config = {"plan_names": {"folder_max": folder_max}}
    cut = [sp._folder_name(word, obj, config) for word, obj in (("Sprint", sprint), ("Session", sprint["sessions"][0]))]
    typed = [f"{word}-{1:02d}-{obj['name']}" for word, obj in (("Sprint", sprint), ("Session", sprint["sessions"][0]))]
    assert all(len(name) <= folder_max for name in cut)
    pattern = _pattern(sample, **config)
    assert [name for name in (*cut, *typed) if not re.search(pattern, f"see {name}/ for it")] == []
    assert not re.search(pattern, f"see {cut[0][:-1]}/ for it")


def test_a_name_of_a_wrong_type_stops_no_rule(sample):
    spec = copy.deepcopy(sample.spec)
    spec["sprints"] = [{"number": "1", "name": "Core"}, {"number": 1, "name": 5}, {"number": 2, "name": "Rows", "sessions": [{"number": 1}, {"name": "Read"}, 7]}, "x"]
    assert [name for name in private._folders(spec, {}) if name] == [name for name in [spec.get("plan_name"), "Sprint-02-Rows", "Sprint-02-Rows"] if name]
