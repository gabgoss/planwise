"""The parts of the suite that CI runs on several runners hold every test file once, and a lost part is no pass."""

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import compare_results
import suite
import suite_part

CI = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
FILES = ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]


@pytest.mark.parametrize("parts", [1, 2, 3, 7])
def test_each_test_file_stands_in_exactly_one_part(parts):
    files = suite._test_files()
    held = [name for part in range(1, parts + 1) for name in suite_part.files_of(part, parts, files)]
    assert len(files) > 300 and sorted(held) == files


def result(part, of=2, files=None, returncode=0):
    return {"part": part, "of": of, "files": suite_part.files_of(part, of, FILES) if files is None else files, "returncode": returncode}


@pytest.mark.parametrize("parts, said", [
    ([result(1), result(2)], []),
    ([], ["no part left a result"]),
    ([result(1)], ["part 2 of 2 left no result", "no part ran tests/test_b.py"]),
    ([result(1), result(1), result(2)], ["part 1 stands 2 times"]),
    ([result(1), result(2, returncode=1)], ["part 2 ended with exit code 1"]),
    ([result(1), result(2, of=3)], ["the parts belong to different splits: [2, 3]"]),
    ([result(1, files=["tests/test_a.py"]), result(2)], ["no part ran tests/test_c.py"]),
])
def test_only_a_whole_and_green_set_of_parts_passes(parts, said):
    assert suite_part.faults(parts, FILES) == said


@pytest.fixture
def small(tmp_path, monkeypatch):
    """A repo with three test files, whose suite runs for real."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    for name in FILES:
        (tmp_path / name).write_text("def test_it():\n    pass\n", encoding="utf-8")
    (tmp_path / FILES[1]).write_text("import pytest\n\n\ndef test_it():\n    pytest.skip('not here')\n", encoding="utf-8")
    monkeypatch.setattr(suite, "REPO", tmp_path)
    monkeypatch.setattr(suite, "TESTS", tmp_path / "tests")
    monkeypatch.setattr(suite, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(suite, "OUTER", None)
    monkeypatch.setattr(suite, "fingerprint", lambda: "0" * 64)
    monkeypatch.setattr(suite, "ci_versions", dict)
    monkeypatch.setattr(suite, "version_drift", lambda pins: [])
    return tmp_path


def test_two_real_parts_join_into_the_files_of_a_full_run(small, capsys):
    parts, whole = small / "parts", small / "whole"
    assert [suite_part.main(["run", str(n), "2", "--out", str(parts / f"p{n}")]) for n in (1, 2)] == [0, 0]
    assert suite_part.main(["join", str(parts), "--out", str(whole)]) == 0
    assert "2 part(s), 3 test(s), 0 fault(s)" in capsys.readouterr().out
    assert sorted(compare_results.outcomes(whole / "last-full.xml").values()) == ["passed", "passed", "skipped"]
    assert "not here" in (whole / "last-full.log").read_text(encoding="utf-8")


def test_a_failing_part_fails_and_a_part_without_its_result_file_is_named(small, capsys):
    (small / FILES[0]).write_text("def test_it():\n    assert False\n", encoding="utf-8")
    parts = small / "parts"
    assert [suite_part.main(["run", str(n), "2", "--out", str(parts / f"p{n}")]) for n in (1, 2)] == [1, 0]
    (parts / "p2" / "last-full.xml").unlink()
    assert suite_part.main(["join", str(parts), "--out", str(small / "whole")]) == 1
    out = capsys.readouterr().out
    assert "::error::part 1 ended with exit code 1" in out and "::error::p2: no readable JUnit file" in out


def test_a_part_that_does_not_exist_runs_nothing(tmp_path, capsys):
    assert suite_part.main(["run", "3", "2", "--out", str(tmp_path / "x")]) == 2
    assert "there is no part 3 of 2" in capsys.readouterr().out and not (tmp_path / "x").exists()


def test_ci_runs_every_part_and_judges_them_also_when_one_failed():
    jobs = pytest.importorskip("yaml").safe_load(CI)["jobs"]
    part, gate = jobs["test-parts"], jobs["tests"]
    numbers = part["strategy"]["matrix"]["part"]
    call = next(step["run"] for step in part["steps"] if "suite_part.py run" in step.get("run", ""))
    assert numbers == list(range(1, len(numbers) + 1)) and f" {len(numbers)} --out " in call
    assert gate["name"] == "Tests (${{ matrix.os }})" and gate["needs"] == "test-parts"
    # A skipped job counts as a passed check, so the gate runs whatever its parts did.
    assert gate["if"] == "always()"
    assert part["strategy"]["matrix"]["include"] == gate["strategy"]["matrix"]["include"]
    assert json.dumps(gate["steps"]).count("suite_part.py join") == 1
