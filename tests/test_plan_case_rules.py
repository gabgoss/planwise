"""Tests for scripts/plan_case_rules.py: the examples of new behavior and the design part of a change."""

import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import plan_case_rules as rules
import plan_fields as pf
import scaffold_plan as sp
import test_scaffold_plan as base
from test_plan_change_rules import FAILS, FIRST, SECOND, WORKS, _lint, _with_change
from test_scaffold_plan import (
    DESIGN,
    GONE,
    OUTSIDE,
    REJECTED,
    TEMPLATES,
    _changed,
    _only,
    _with_design,
    _write_design,
    make_spec_2,
)

# pytest finds a fixture by its name in the module of the test.
orchard = base.orchard


# ---- the cases of a change

def _setting(new, *givens, old="mode"):
    cases = [{**(FAILS if k == 0 else WORKS), "given": given} for k, given in enumerate(givens)]
    return _with_change(kind="change setting", old=old, new=new, cases=cases)


THREE = "mode: off, warn or strict"


def test_a_setting_with_three_values_and_one_case_is_refused():
    errors = sp.lint_spec(_setting(THREE, "mode: warn"), TEMPLATES)
    assert [e.partition(". Add one")[0] for e in errors] == [
        f"{SECOND}: 'cases' holds no case of the kind works", f"{SECOND}: 'cases' of a setting holds no case for the value off",
        f"{SECOND}: 'cases' of a setting holds no case for the value strict", f"{SECOND}: 'cases' of a setting holds no case for the missing key"]
    assert sp.lint_spec(_setting(THREE, "mode: off", "mode: warn", "mode: strict", "a config without the key"), TEMPLATES) == []


@pytest.mark.parametrize(("givens", "lacking"), [
    (("mode: off", "mode: warn", "mode: strict"), "the missing key"), (("mode: off", "mode: strict", "no mode"), "the value warn"),
    (("off, warn or strict", "mode: warn", "no key"), "the value strict"), (("mode: off", "mode: warn", "mode: strictly", "no key"), "the value strict")])
def test_one_case_stands_for_one_value_of_a_setting(givens, lacking):
    _only(sp.lint_spec(_setting(THREE, *givens), TEMPLATES), f"{SECOND}: 'cases' of a setting holds no case for {lacking}")


@pytest.mark.parametrize(("new", "old", "givens", "lacking"), [
    ("nightly: on", "nightly: off", ("nightly: on", "no key"), "the value off"), ("nightly: on", "nightly", ("nightly: on", "no key"), "the value off"),
    ("nightly: on", "nightly: off", ("nightly: on", "the user set nightly to off", "no key"), None),
    ("limit: 30", "limit: 10", ("limit: 30", "no limit"), "the value 10"), ("limit: 30", "limit: 10", ("limit: 30", "limit: 10", "no limit"), None),
    ("limit: 30", "limit", ("limit: 30", "no limit"), "a user who chose the opposite value"),
    ("limit: 30", "limit", ("limit: 30", "the user set 5", "no limit"), None),
    ("the setting for the sheets", "the old one", ("a sheet", "no key"), "a user who chose the opposite value")])
def test_an_upgrade_of_a_switch_owes_the_user_who_chose_the_opposite(new, old, givens, lacking):
    errors = sp.lint_spec(_setting(new, *givens, old=old), TEMPLATES)
    if lacking:
        _only(errors, f"{SECOND}: 'cases' of a setting holds no case for {lacking}")
    else:
        assert errors == []


@pytest.mark.parametrize(("text", "values"), [
    ("mode: off | warn | strict", ["off", "warn", "strict"]), ("`mode`: `off`, `warn`, or `strict`", ["off", "warn", "strict"]), ("nightly = on/off", ["on", "off"]),
    ("mode (off, warn)", ["off", "warn"]), ("mode is one of off, warn", ["off", "warn"]), ('{"mode": "off"}', ["off"]), ("mode", []),
    ("folder: data/out", ["data/out"]), ("size: 1,000", ["1,000"]), ("mode: off, warn (the default)", ["off", "warn"]), ("mode: off or warn by default", ["off", "warn"]),
    ("mode: the level of detail", []), ("level: low, very high", ["low", "very high"]), ("log level: debug or info", ["debug", "info"]), ("mode takes off, warn", ["off", "warn"]),
    ("switch: on/off, default on", ["on", "off"]), ("switch: on or off, default on", ["on", "off"]), ("switch: on/off, on by default", ["on", "off"]), ("switch: true/false, defaults to true", ["true", "false"]),
    ("switch: on | off, the default is on", ["on", "off"]), ("the key `limit` (an integer, default 5)", []), ("limit: integer, default 5", []), ("limit: 30, an integer", ["30"]), ("limit: a number, 5 or 10", ["5", "10"]),
    ("flag: a boolean, true/false", ["true", "false"]), ("mode: off, warn or strict, default off", ["off", "warn", "strict"]), ("mode: off, default warn, strict", ["off", "warn", "strict"]),
    ("mode: off or warn, default strict", ["off", "warn", "strict"]), ("switch: on/off or auto, default auto", ["on", "off", "auto"]), ("format: json or text", ["json", "text"]),
    ("type: string, integer", ["string", "integer"]), ("theme: default, dark", ["default", "dark"]), ("path: on/offline", ["on/offline"])])
def test_the_values_of_a_setting_are_read_from_its_new_text(text, values):
    assert rules._setting(text)[1] == values


@pytest.mark.parametrize(("result", "kind"), [
    ("refused with its line number", "fails"), ("it returns an error", "fails"), ("exit 12", "fails"), ("ValueError", "fails"), ("exit 0", "works"), ("no row and no error", "works"),
    ("it does not fail", "works"), ("it ends without an error", "works"), ("one row", "works"),
    ("exit 0 with 0 errors", "works"), ("0 failed, 3 passed", "works"), ("zero errors", "works"), ("exit code 0", "works"),
    ("exit 1 with one error", "fails"), ("exit 1 with 0 rows", "fails"), ("10 errors", "fails"), ("exits with 2", "fails"), ("a non-zero exit code", "fails"),
    ("refused, and the row is not kept", "fails"), ("without a config it raises ValueError", "fails"), ("exit 1, and the old file is kept", "fails"),
    ("the row is kept and counted under failed", None), ("exit 0, and the row is refused", None), ("no such row fails", None), ("exit 0 or exit 1", None)])
def test_the_kind_of_a_design_case_without_a_label_follows_its_result(result, kind):
    assert rules.result_kind(result) == kind


@pytest.mark.parametrize(("result", "kind"), [
    ("raises no exception", "works"), ("doesn't fail", "works"), ("doesn\u2019t fail", "works"), ("errors: 0", "works"), ("error count is 0", "works"), ("the error count stays at 0", "works"),
    ("errors = 0, rows = 3", "works"), ('{"errors": 0}', "works"), ("errors: none", "works"), ("errors: []", "works"), ("no exceptions", "works"), ("never raises", "works"), ("won't be rejected", None),
    ("throws no error", "works"), ("reports no errors", "works"), ("it does not raise an exception", "works"), ("nothing fails", "works"), ("ends without raising", "works"), ("the error list is empty", "works"),
    ("an error-free run", "works"), ("prints the row", "works"), ("no warning and no error", "works"),
    ("raises an exception", "fails"), ("throws KeyError", "fails"), ("errors: 10", "fails"), ("error count is 3", "fails"), ("it ends in a traceback", "fails"), ("it crashes", "fails"), ("fails with no output", "fails"),
    ("errors: 0 and exit 1", "fails"), ("return code 1", "fails"), ("no error, and then the call is refused", "fails"), ("isn't accepted, the parser rejects it", "fails"),
    ("rejects no row", None), ("refused: 0 rows were given", None), ("the row is not accepted", None), ("the call isn't allowed", None), ("ok: false", None), ("the call is blocked", None), ("the call times out", None),
    ("raises the limit", None), ("the old error is gone", None), ("HTTP 404", None), ("the file cannot be read", None), ("0 of 3 rows failed", None), ("neither fails nor warns", "works"), ("invalid rows: 0", None),
    ("the row is lost", None), ("it hangs", None), ("the check returns False", None), ("the row is ignored", None)])
def test_a_result_in_the_words_that_people_use_has_its_kind_or_none(result, kind):
    assert rules.result_kind(result) == kind


def test_an_unclear_result_of_a_design_case_asks_the_author_for_its_kind(orchard):
    _write_design(orchard, "Windows and Linux", "Windows")
    path = orchard.root / DESIGN
    text = path.read_text(encoding="utf-8")
    assert "the second row is refused" in text
    path.write_text(text.replace("the second row is refused", "the row is kept and counted under failed"), encoding="utf-8")
    spec = _derived(orchard, _designed(0))
    cases = spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]["cases"]
    unclear = next(k for k, case in enumerate(cases) if case["given"] == "double")
    _only(_lint(orchard, spec), f"{FIRST}.cases[{unclear}]: missing required key 'kind'")
    cases[unclear]["kind"] = "works"
    assert _lint(orchard, _derived(orchard, spec)) == [], "the typed kind stands"


def test_a_code_change_beside_a_changed_settings_file_owes_the_opposite_choice():
    def change(task):
        task["effects"] = [{"step": 1, "kind": "settings", "target": "config/keys.json", **base.UNDO}]
        task["steps"][0]["if_fails"] = "stop"
    _only(sp.lint_spec(_changed(0, change), TEMPLATES), f"{FIRST}: 'cases' holds no case in which the user chose the opposite value")

    def with_case(task):
        change(task)
        task["changes"][0]["cases"].append({**WORKS, "given": "the user turned the key off"})
    assert sp.lint_spec(_changed(0, with_case), TEMPLATES) == []


@pytest.mark.parametrize("kind", ["works", "fails"])
def test_new_behaviour_owes_an_accepted_and_a_rejected_example(kind):
    cases = [case for case in make_spec_2()["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]["cases"] if case["kind"] != kind]
    _only(sp.lint_spec(_with_change(0, cases=cases), TEMPLATES), f"{FIRST}: 'cases' holds no case of the kind {kind}")
    _only(sp.lint_spec(_with_change(0, cases=GONE), TEMPLATES), f"{FIRST}: missing required key 'cases'")


@pytest.mark.parametrize(("test", "said"), [
    ("tests/test_parse.py::test_row", None), ("test_parse.py::test_row", None), ("python -m pytest tests/test_parse.py -k row", None), ("C2.1", None),
    ("tests/test_gone.py::test_row", "and tests/test_gone.py neither exists nor stands in the outputs"), ("xtest_parse.py::test_row", "neither exists"),
    ("parse.py::test_row", None), ("the new test", "which names no test file"), ("QZX-notes.md", "neither exists")])
def test_the_test_of_a_case_stands_in_a_file(orchard, test, said):
    errors = _lint(orchard, _with_change(0, cases=[{**WORKS, "test": test}, FAILS]))
    if said:
        _only(errors, f"{FIRST}.cases[0]: 'test' is ")
        assert said in errors[0]
    else:
        assert errors == []


@pytest.mark.parametrize("k", [0, 1], ids=["own_output", "output_of_another_task"])
def test_a_test_file_may_stand_in_the_outputs(orchard, k):
    def change(task):
        task["outputs"].append({"path": "tests/test_new.py", "action": "create", "adds_bytes": "9 lines"})
        task["changes"][0]["home"] = [task["outputs"][0]["path"], "tests/test_new.py"]
        task["changes"][0]["step"] = 1
    spec = _changed(k, change, _with_change(0, cases=[{**WORKS, "test": "tests/test_new.py::test_row"}, FAILS]))
    assert [e for e in _lint(orchard, spec) if "'test'" in e] == []


def test_a_case_without_an_input_needs_no_test_file(orchard):
    none = {"given": "none", "kind": "fails", "result": "no input can fail, because each text is a row", "test": "none"}
    assert _lint(orchard, _with_change(0, cases=[WORKS, none])) == []


def test_a_design_change_needs_no_test():
    cases = [{key: value for key, value in case.items() if key != "test"} for case in (WORKS, FAILS)]
    keys = {"kind": "design", "old": GONE, "search": GONE, "wired_at": ["none, a later plan decides"]}
    assert sp.lint_spec(_with_change(cases=cases, **keys), TEMPLATES) == []
    _only(sp.lint_spec(_with_change(cases=cases[:1], **keys), TEMPLATES), f"{SECOND}: 'cases' holds no case of the kind fails")


PART = "totals per customer"


def _designed(*changes, spec=None, outside=OUTSIDE):
    """The sample with a design whose part each of these tasks names in its first change. The code of task 0 owes a target outside its folder."""
    spec = _with_design(spec)
    for k in changes:
        change = spec["sprints"][0]["sessions"][0]["tasks"][k]["changes"][0]
        change["design"] = PART
        if k == 0 and outside:
            change["cases"].append(dict(outside))
    return spec


def _derived(orchard, spec):
    """The spec behind `derive`, where each copied case has a test."""
    assert pf.derive(spec, orchard.root, config=orchard.config) == []
    for task in sp._plan_tasks(spec):
        for case in task["changes"][0].get("cases", []):
            case.setdefault("test", "tests/test_parse.py::test_row")
    return spec


@pytest.mark.parametrize(("systems", "givens", "lacking"), [
    ("Windows", (), []), ("Windows and Linux", (), ["Windows", "Linux"]), ("Windows and Linux", ("a file on Windows",), ["Linux"]),
    ("Windows and Linux", ("a file on Windows and Linux",), ["Linux"]), ("Windows 11, Linux (Ubuntu) and macOS", ("on Windows", "on Linux", "on macOS"), [])])
def test_a_design_for_two_systems_owes_a_case_for_each(orchard, systems, givens, lacking):
    _write_design(orchard, "Windows and Linux", systems)
    spec = _designed(0)
    spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]["cases"] += [{**WORKS, "given": given} for given in givens]
    errors = _lint(orchard, _derived(orchard, spec))
    assert [e.partition(" and the design")[0] for e in errors] == [f"{FIRST}: 'cases' holds no case for {name}," for name in lacking]


def test_a_check_owes_a_test_that_fails_without_its_rule(orchard):
    _write_design(orchard, "Windows and Linux", "Windows")
    path = orchard.root / DESIGN
    path.write_text(path.read_text(encoding="utf-8").replace("**Kind:** code", "**Kind:** code, check").replace("#### call-fails", (
        "#### check-errors\n\n- rejects: a cash sale\n- command: `grep -c ';;' data/invoices.csv`\n- hits: 0\n- right: 0\n- passes: a wrong customer\n"
        "- never reads: the invoices on paper\n- found by: the yearly audit\n\n#### call-fails"), 1), encoding="utf-8")
    spec = _derived(orchard, _designed(0))
    _only(_lint(orchard, spec), f"{FIRST}: the design part `{PART}` is a check")
    cases = spec["sprints"][0]["sessions"][0]["tasks"][0]["changes"][0]["cases"]
    cases.append({**WORKS, "given": "a copy of the code without the rule"})
    assert len(_lint(orchard, spec)) == 1
    cases[-1]["kind"] = "fails"
    assert _lint(orchard, spec) == []


def test_a_design_case_that_no_change_takes_is_refused(orchard):
    _write_design(orchard, "Windows and Linux", "Windows")
    spec = _designed(0, 1)
    second = spec["sprints"][0]["sessions"][0]["tasks"][1]["changes"][0]
    second["cases"] = [{**WORKS, "given": "a row with a customer and an amount", "result": "the row counts"},
                       *({**FAILS, "given": given, "result": result} for given, result in (
                           ("absent", "refused, and the message names the file"), ("double", "the second row is refused"),
                           ("wrongly shaped", "refused with its line number"), ("a row with the amount ten", "refused with its line number")))]
    spec = _derived(orchard, spec)
    assert len(second["cases"]) == 5 and _lint(orchard, spec) == []
    _only(_lint(orchard, spec, design_parts=True), f"{FIRST}: no change takes the case \"empty\" of the design part `{PART}`, which 2 changes name")
    second["cases"].append({**WORKS, "given": "empty", "result": "no row and no error"})
    assert _lint(orchard, spec, design_parts=True) == []


def test_a_design_part_that_nobody_wrote_is_refused(orchard):
    _write_design(orchard)
    _only(_lint(orchard, _with_change(design="totals per year", spec=_with_design())), f"{SECOND}: 'design' names \"totals per year\", which is no design part")
    assert _lint(orchard, _with_change(design="totals per year")) == []  # a plan without a design file has nothing to compare


def test_a_design_with_a_wrong_form_is_reported_once(orchard):
    _write_design(orchard, REJECTED)
    assert all(e.startswith(("plan.design: ", f"{FIRST}: 'cases' holds no case for")) for e in _lint(orchard, _designed(0)))
    (orchard.root / DESIGN).write_text("## Design Parts\n\n### rows\n\nThey count.\n", encoding="utf-8")
    _only(_lint(orchard, _designed(0)), "plan.design: ")


@pytest.mark.parametrize(("result", "kind"), [
    ("exit -1", "fails"), ("exits with code -1", "fails"), ("exit code: -1", "fails"), ("return code == 2", "fails"), ("SystemExit(2)", "fails"), ("SystemExit(0)", "works"), ("raises SystemExit(2)", "fails"),
    ("sys.exit(3)", "fails"), ("SystemExit", None), ("exit 0 or 1", None),
    ("status 500", "fails"), ("status 404", "fails"), ("status code: 401", "fails"), ("responds with status 503", "fails"), ("status 200", "works"), ("status 204 and an empty body", "works"),
    ("status 200 with an error", None), ("no status 500", None), ("status 500 is ignored", None), ("exit status 255", "fails"), ("returns 404", None), ("404 Not Found", None), ("returns 500 rows", "works"), ("exit 1 or 0", None), ("exit-code 3", "fails"), ("rc 3", "fails"), ("exit code of 3", "fails"), ("rc=0", "works"), ("status 1", None), ("code 3", None),
    ("prints 1.5.0-rc1", "works"), ("the tag v2.0.0-rc2 exists", "works"), ("writes the version 2.0 rc 1", "works"), ("the build 2.0-rc 1 is sent", "works"), ("rc: 1", "fails"), ("rc is 2", "fails"),
    ("ends with rc 1", "fails"), ("writes the file exit1.txt", "works"), ("sends status500.json", None), ("rc 0", "works"),
    ("killed by signal 9", None), ("succeeds", "works"), ("the file exists", "works"), ("the default", None), ("HTTP 500", None), ("a 5xx answer", None),
    ("unauthorized", None), ("unknown", None), ("the key is missing", None), ("panics", None), ("segfault", None), ("the process terminates", None), ("it stops", None), ("forbidden", None),
    ("the wrong row is written", None), ("a conflict in 2 rows", None), ("nothing is written", None), ("prints a warning", None), ("unsupported", None), ("killed by SIGTERM", None),
    ("odd", None), ("the second path", None), ("the row is kept", "works"), ("two rows", "works"), ("3", "works"), ("`2024-01-31`", "works"), ("returns the same list", "works")])
def test_a_result_without_a_clear_word_has_no_kind(result, kind):
    assert rules.result_kind(result) == kind


@pytest.mark.parametrize(("given", "target"), [
    ("--out ../orders --force", "../orders"), ("../orders (outside the folder)", "../orders"), ("`../orders` as the output folder", "../orders"), ("--out=../orders --force", "../orders"),
    ("the user types ../orders/a.csv as the new place of the rows", "../orders/a.csv"), ("a copy of out/a.csv to ../orders, by hand", "../orders"), ("C:/temp/a.csv behind the option for the output", "C:/temp/a.csv"),
    ("~/orders is the folder that the user types", "~/orders"), ("..", ".."), ("--out data --force", "data"), ("data/a.csv (a link)", "data/a.csv"), ("--out data", "data"), ("the target ../orders.", "../orders"),
    ("a GET request to /api/orders without a token", None), ("the slash command /planwise run with no plan", None), ("GET /api/orders", "/api/orders"), ("/orders", "/orders"),
    ("the user types /srv/orders as the new place of the rows", "/srv/orders"), ("the user types /tmp as the new place of the rows", "/tmp"), ("a request to /users/3 that has no token at all", None),
    ("the path /orders/a.csv, which lies outside the folder of the code", "/orders/a.csv"), ("the user types //box/orders as the new place of the rows", "//box/orders"),
    ("a request to /api/orders that writes to ../orders by hand", "../orders"),
    ("a row of data/invoices.csv with no customer", None), ("one row of the file data/a.csv is empty", None), ("a row with no customer", None), ("--force", None), ("a / b", None), ("", None)])
def test_the_path_of_an_input_stands_at_any_place(given, target):
    assert rules._target(given) == target


# ---- a target outside the folder of new code

def _writer(orchard, folder=", because it lies outside the folder `out/`"):
    """A design for Windows whose code writes, and whose answer names this folder."""
    _write_design(orchard, "Windows and Linux", "Windows")
    text = (orchard.root / DESIGN).read_text(encoding="utf-8")
    assert "- refuses: `data/invoices.csv`" in text
    (orchard.root / DESIGN).write_text(text.replace("- refuses: `data/invoices.csv`", f"- refuses: `data/invoices.csv`{folder}"), encoding="utf-8")


@pytest.mark.parametrize(("given", "said"), [
    ("data/invoices.csv", None), ("the target `../orders/keys.json`", None), ("out/../data/invoices.csv", None), ("--out data", None), ("output/a.csv", None),
    ("a folder that lies outside its own root: `../orders`", None),
    ("out/a.csv", "lies inside out/"), ("./out", "lies inside out/"), ("data/../out/a.csv", "lies inside out/"),
    ("a GET request to /api/orders without a token", "holds no case of the kind fails"),
    ("a row of data/invoices.csv with no customer", "holds no case of the kind fails"), (None, "holds no case of the kind fails")])
def test_code_that_writes_owes_a_refused_target_outside_its_folder(orchard, given, said):
    _writer(orchard)
    errors = _lint(orchard, _derived(orchard, _designed(0, outside=given and {**OUTSIDE, "given": given})))
    if said:
        _only(errors, f"{FIRST}: ")
        assert said in errors[0]
    else:
        assert errors == []


def test_a_refused_target_is_a_case_that_fails(orchard):
    _writer(orchard)
    _only(_lint(orchard, _derived(orchard, _designed(0, outside={**OUTSIDE, "kind": "works"}))), f"{FIRST}: 'cases' holds no case of the kind fails")


def test_an_answer_without_a_folder_is_noted(orchard):
    _writer(orchard, "")
    notes = []
    assert _lint(orchard, _derived(orchard, _designed(0)), notes=notes) == []
    assert len([n for n in notes if n.startswith(f"{FIRST}: the answer `outside-target`")]) == 1
    _only(_lint(orchard, _derived(orchard, _designed(0, outside=None))), f"{FIRST}: 'cases' holds no case of the kind fails")


def test_a_change_of_a_text_owes_no_refused_target(orchard):
    _writer(orchard)
    spec = _designed(1)
    spec["sprints"][0]["sessions"][0]["tasks"][1]["changes"][0]["cases"] = [WORKS, FAILS]
    assert _lint(orchard, _derived(orchard, spec)) == []
