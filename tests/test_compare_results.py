"""tools/compare_results.py compares two runs by test name, so equal totals cannot hide a swap."""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import compare_results


def _junit(path, cases):
    body = "".join(
        f'<testcase classname="{cls}" name="{name}">{inner}</testcase>' for cls, name, inner in cases
    )
    path.write_text(f'<?xml version="1.0"?><testsuites><testsuite>{body}</testsuite></testsuites>', encoding="utf-8")
    return path


PASS, SKIP, FAIL = "", '<skipped message="x"/>', '<failure message="x"/>'


def test_equal_totals_with_a_swapped_outcome_are_two_differences(tmp_path):
    a = _junit(tmp_path / "a.xml", [("tests.test_x.TestA", "test_one", PASS), ("tests.test_x.TestA", "test_two", SKIP)])
    b = _junit(tmp_path / "b.xml", [("tests.test_x.TestA", "test_one", SKIP), ("tests.test_x.TestA", "test_two", PASS)])
    rows = compare_results.differences([compare_results.outcomes(a), compare_results.outcomes(b)])
    assert rows == [
        ("tests/test_x.py::TestA::test_one", ["passed", "skipped"]),
        ("tests/test_x.py::TestA::test_two", ["skipped", "passed"]),
    ]
    assert compare_results.main([str(a), str(b)]) == 1


def test_identical_runs_compare_clean(tmp_path, capsys):
    cases = [("tests.test_x", "test_free_function[case-1]", PASS), ("tests.test_y.T", "test_z", FAIL)]
    a, b = _junit(tmp_path / "a.xml", cases), _junit(tmp_path / "b.xml", cases)
    assert compare_results.main([str(a), str(b)]) == 0
    assert "0 test(s) differ" in capsys.readouterr().out


def test_a_test_one_run_lacks_counts_unless_only_common(tmp_path):
    a = _junit(tmp_path / "a.xml", [("tests.test_x", "test_one", PASS), ("tests.test_x", "test_extra", PASS)])
    b = _junit(tmp_path / "b.xml", [("tests.test_x", "test_one", PASS)])
    runs = [compare_results.outcomes(a), compare_results.outcomes(b)]
    assert compare_results.differences(runs) == [("tests/test_x.py::test_extra", ["passed", "absent"])]
    assert compare_results.differences(runs, only_common=True) == []


def test_a_teardown_error_after_a_pass_keeps_the_error(tmp_path):
    a = _junit(tmp_path / "a.xml", [("tests.test_x", "test_one", PASS), ("tests.test_x", "test_one", '<error message="x"/>')])
    assert compare_results.outcomes(a) == {"tests/test_x.py::test_one": "error"}


def test_an_unreadable_file_exits_2(tmp_path):
    bad = tmp_path / "bad.xml"
    bad.write_text("<not closed", encoding="utf-8")
    good = _junit(tmp_path / "good.xml", [("tests.test_x", "test_one", PASS)])
    assert compare_results.main([str(bad), str(good)]) == 2
