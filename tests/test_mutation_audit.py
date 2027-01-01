"""tools/mutation_audit.py names the clause that caught a simulated error, empties it, and gates by platform and by part."""

import ast
import json
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import mutation_audit as audit
import reach_probe

SCRIPT = textwrap.dedent('''\
    import contextlib  # é: a byte count of the lines above a clause differs from a character count


    def read(path):
        try:
            return open(path).read()
        except (FileNotFoundError, IsADirectoryError):
            return None
        except OSError as exc:
            return str(exc)


    def cleanup(path):
        with contextlib.suppress(KeyError):
            return read(path)
''').encode("utf-8")


def _root(tmp_path):
    scripts = tmp_path / "plugins" / "planwise" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "mod.py").write_bytes(SCRIPT)
    return tmp_path


def test_the_matching_clause_of_the_try_is_named_not_its_first(tmp_path):
    sources = audit.Sources(_root(tmp_path))
    rel = "plugins/planwise/scripts/mod.py"
    first = audit.Sources(tmp_path).clause(rel, 7, "FileNotFoundError")
    assert first.lineno == 7
    assert sources.clause(rel, 7, "PermissionError").lineno == 9  # the monitor reports line 7 for both
    assert sources.clause(rel, 15, "PermissionError") is None  # a `with` frame only cleans up


def test_catchers_walk_past_a_cleanup_frame_and_group_by_clause(tmp_path):
    root = _root(tmp_path)
    script = str(root / "plugins" / "planwise" / "scripts" / "mod.py")
    rows = [
        {"test": "tests/test_a.py::test_one[x]", "outcome": "passed", "raises": [
            {"kind": "site", "type": "PermissionError", "handlers": [f"{script}:15:cleanup", f"{script}:7:read"]}]},
        {"test": "tests/test_a.py::test_two", "outcome": "passed", "raises": [
            {"kind": "mock", "type": "PermissionError", "handlers": [f"{script}:7:read"]}]},
        {"test": "tests/test_a.py::test_failed", "outcome": "failed", "raises": [
            {"kind": "site", "type": "PermissionError", "handlers": [f"{script}:7:read"]}]},
        {"test": "tests/test_a.py::test_stdlib", "outcome": "passed", "raises": [
            {"kind": "site", "type": "OSError", "handlers": ["/usr/lib/python3.13/shutil.py:857:move"]}]},
    ]
    found, outside = audit.catchers(rows, root)
    assert list(found) == ["plugins/planwise/scripts/mod.py:9"]
    entry = found["plugins/planwise/scripts/mod.py:9"]
    assert entry["clause"] == "OSError"
    assert entry["tests"] == {"tests/test_a.py::test_one", "tests/test_a.py::test_two"}
    assert [o["test"] for o in outside] == ["tests/test_a.py::test_stdlib"]


def test_the_mutant_matches_nothing_and_keeps_every_other_byte():
    mutant = audit.mutated_source(SCRIPT, 9)
    assert b"except ()  as exc" not in mutant and b"except () as exc:" in mutant
    assert mutant.replace(b"except () as exc:", b"except OSError as exc:") == SCRIPT
    ast.parse(mutant)


def test_a_bare_except_is_emptied_too():
    source = b"try:\n    pass\nexcept:\n    pass\n"
    assert audit.mutated_source(source, 3) == b"try:\n    pass\nexcept ():\n    pass\n"


def test_an_uncounted_simulated_error_in_a_passing_test_is_named():
    rows = [
        {"test": "tests/test_a.py::test_counted", "outcome": "passed", "raises": [{"counted": True, "handlers": []}]},
        {"test": "tests/test_a.py::test_raw[p]", "outcome": "passed", "raises": [{"counted": False, "handlers": []}]},
        {"test": "tests/test_a.py::test_failing", "outcome": "failed", "raises": [{"counted": False, "handlers": []}]},
    ]
    assert audit.uncounted(rows) == ["tests/test_a.py::test_raw"]


def test_the_probe_reads_the_mark_the_helper_sets():
    sys.path.insert(0, str(REPO / "tests"))
    import simulated_error

    assert reach_probe.MARK == simulated_error.MARK
    sim = simulated_error.SimulatedErrors()
    assert getattr(sim.error(OSError("x")), reach_probe.MARK) is True


PROBE_CASES = textwrap.dedent('''\
    import contextlib

    def caught():
        try:
            raise OSError("x")
        except ValueError:
            pass
        except OSError:
            pass

    def finally_only():
        done = False
        try:
            raise OSError("x")
        finally:
            if not done:
                try:
                    contextlib.suppress()
                except OSError:
                    pass

    def with_only():
        with contextlib.nullcontext():
            raise OSError("x")
''')


def test_the_probe_names_the_except_line_and_calls_a_cleanup_frame_cleanup(tmp_path):
    """A `finally` that holds its own try must not be read as that inner `except`."""
    import dis
    import importlib.util

    source = tmp_path / "probe_cases.py"
    source.write_text(PROBE_CASES, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("probe_cases", source)
    cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cases)

    def handler_of_raise(name, line):
        """What the probe reports for the innermost handler that covers the raise at `line`."""
        code = getattr(cases, name).__code__
        raised = next(i for i in dis.get_instructions(code)
                      if i.opname == "RAISE_VARARGS" and i.positions.lineno == line)
        entries = [e for e in dis.Bytecode(code).exception_entries if e.start <= raised.offset < e.end]
        return reach_probe._handler_line(code, min(entries, key=lambda e: e.end - e.start).target)

    assert handler_of_raise("caught", 5) == 6  # the try's first clause, `except ValueError:`
    assert handler_of_raise("finally_only", 14) is None  # not the inner `except OSError:` at line 19
    assert handler_of_raise("with_only", 24) is None


def test_the_probe_reads_the_finally_of_a_real_script_as_cleanup():
    """`_write_atomic` holds a try inside its `finally`: the case the probe once read as line 441."""
    import dis
    import inspect

    import backlog_migration

    code = backlog_migration._write_atomic.__code__
    first = code.co_firstlineno
    source = inspect.getsource(backlog_migration._write_atomic).splitlines()
    finally_line = first + next(at for at, text in enumerate(source) if text.strip() == "finally:")
    inner_except = first + next(at for at, text in enumerate(source) if at > finally_line - first
                                and text.strip() == "except OSError:")
    listing = list(dis.get_instructions(code))

    def linear_scan(offset):
        """The pre-fix reader: the first CHECK_EXC_MATCH or RERAISE at or after `offset`."""
        for ins in listing:
            if ins.offset >= offset and ins.opname in ("CHECK_EXC_MATCH", "RERAISE"):
                return ins.positions.lineno if ins.opname == "CHECK_EXC_MATCH" else None
        return None

    targets = sorted({entry.target for entry in dis.Bytecode(code).exception_entries})
    misread = [t for t in targets if linear_scan(t) == inner_except and reach_probe._handler_line(code, t) is None]
    assert misread, "the fixture no longer holds the case the linear scan misread"
    own = [t for t in targets if reach_probe._handler_line(code, t) == inner_except]
    assert own, "the inner try's own handler must still read as its except line"


def test_a_handler_needed_on_one_platform_passes_the_merge():
    def result(platform, needed):
        return {"platform": platform, "handlers": [
            {"key": "scripts/a.py:10", "needed_by": ["t"] if needed else []},
            {"key": "scripts/b.py:20", "needed_by": []},
        ]}
    assert audit.unneeded([result("linux", False), result("win32", True)]) == ["scripts/b.py:20"]
    assert audit.unneeded([result("linux", False)]) == ["scripts/a.py:10", "scripts/b.py:20"]


# ------------------------------------------------------------------ parts

CI = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
FILES = ["tests/test_a.py", "tests/test_b.py"]


@pytest.mark.parametrize("parts", [1, 2, 3, 7])
def test_each_test_stands_in_exactly_one_part(parts):
    names = [f"tests/test_{file}.py::test_{number}" for file in "ab" for number in range(5)]
    held = [name for part in range(1, parts + 1) for name in reach_probe.part_of([*names, names[0]], part, parts)]
    assert sorted(held) == names


@pytest.fixture
def probed(tmp_path, monkeypatch):
    """The results of two real parts over a small repo: {part: result}. Its handler table is empty."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / FILES[0]).write_text(textwrap.dedent('''\
        import pytest

        @pytest.mark.parametrize("value", ["x", "y", "z"])
        def test_variants(value):
            pass

        def test_one():
            pass

        def test_skipped():
            pytest.skip("not here")
    '''), encoding="utf-8")
    (tmp_path / FILES[1]).write_text("class TestB:\n    def test_two(self):\n        pass\n", encoding="utf-8")
    monkeypatch.setattr(audit, "REPO", tmp_path)
    monkeypatch.setattr(audit, "WORK", tmp_path / "work")
    results = {}
    for part in (1, 2):
        rows, code = audit.run_probe(FILES, 1, (part, 2))
        assert code == 0
        results[part] = audit.report({}, [], "linux") | audit.part_record(rows, FILES, (part, 2))
        results[part]["rows"] = [row["test"] for row in rows]
    return results


def test_two_real_parts_run_every_test_once_and_name_a_lost_one(probed):
    first, second = probed[1], probed[2]
    every = ["tests/test_a.py::test_one", "tests/test_a.py::test_skipped", "tests/test_a.py::test_variants", "tests/test_b.py::TestB::test_two"]
    assert sorted(first["ran"] + second["ran"]) == every and first["collected"] == second["collected"] == 4
    variants = [f"tests/test_a.py::test_variants[{value}]" for value in "xyz"]
    assert [name for name in first["rows"] + second["rows"] if "[" in name] == variants  # all in one part

    assert audit.faults([first, second], ["linux"], FILES) == []
    assert audit.faults([first], ["linux"], FILES) == ["linux: part 2 of 2 left no result", "linux: the parts ran 2 of 4 tests"]
    assert audit.faults([first, second], ["linux", "win32"], FILES) == ["win32: no part left a result"]
    assert audit.faults([first, second], ["linux"], [*FILES, "tests/test_c.py"]) == ["linux: no part ran tests/test_c.py"]
    short = dict(second, ran=second["ran"][:1])  # a worker of this part died
    assert audit.faults([first, short], ["linux"], FILES) == ["linux: the parts ran 3 of 4 tests"]


def test_the_merge_judges_no_handler_when_a_part_is_lost(probed, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(audit, "simulated_files", lambda: FILES)
    paths = []
    for part, result in probed.items():  # both parts reach the handler, and only a test of part 2 needs it
        result["handlers"] = [{"key": "scripts/a.py:10", "needed_by": result["ran"][:1] if part == 2 else []}]
        paths.append(tmp_path / f"audit-{part}.json")
        paths[-1].write_text(json.dumps(result), encoding="utf-8")
    first, second = map(str, paths)

    assert audit.main(["--merge", first, second, "--expect", "linux"]) == 0
    assert "1 handler(s) on linux, 0 no test needs" in capsys.readouterr().out
    assert audit.main(["--merge", first, second, "--expect", "linux", "win32"]) == 1
    assert "::error::win32: no part left a result" in capsys.readouterr().out
    for lost in ([first], [first, str(tmp_path / "audit-3.json")]):
        assert audit.main(["--merge", *lost]) == 1
        out = capsys.readouterr().out
        assert "::error::linux: part 2 of 2 left no result" in out and "NOT NEEDED" not in out
    assert "audit-3.json: no readable result (FileNotFoundError)" in out


def test_the_linux_runs_of_two_parts_keep_both_results(tmp_path, monkeypatch, capsys):
    import shutil

    import suite

    outbox = tmp_path / "linux" / "out"
    monkeypatch.setattr(suite, "LINUX_CACHE", tmp_path / "linux")
    monkeypatch.setattr(audit, "WORK", tmp_path / "work")

    def run_linux(forward, wait, tool):
        """Clears the out folder first, as suite.run_linux does."""
        shutil.rmtree(outbox, ignore_errors=True)
        outbox.mkdir(parents=True)
        (outbox / Path(forward[forward.index("--out") + 1]).name).write_text(forward[forward.index("--part") + 1], encoding="utf-8")
        return 0

    monkeypatch.setattr(suite, "run_linux", run_linux)
    mine = tmp_path / "mine" / "two.json"
    assert [audit.main(["--linux", "--part", "1/2"]), audit.main(["--linux", "--part", "2/2", "--out", str(mine)])] == [0, 0]
    first = tmp_path / "work" / "mutation-audit-linux-1.json"
    assert (first.read_text(encoding="utf-8"), mine.read_text(encoding="utf-8")) == ("1/2", "2/2")
    out = capsys.readouterr().out
    assert f"result: {first}" in out and f"result: {mine}" in out

    monkeypatch.setattr(suite, "run_linux", lambda forward, wait, tool: suite.EXIT_NO_DOCKER)
    stale = tmp_path / "mine" / "stale.json"
    assert audit.main(["--linux", "--part", "2/2", "--out", str(stale)]) == suite.EXIT_NO_DOCKER
    assert not stale.exists() and "result:" not in capsys.readouterr().out  # the earlier result of part 2 is no new one


@pytest.mark.parametrize("argv, said", [
    (["--part", "1/2", "--gate"], "--gate judges a whole audit"),
    (["--part", "3/2"], "there is no part 3/2"),
    (["--part", "0/2"], "there is no part 0/2"),
    (["--part", "2"], "there is no part 2"),
])
def test_a_part_gates_nothing_alone_and_a_part_that_does_not_exist_is_refused(argv, said, monkeypatch, capsys):
    monkeypatch.setattr(audit, "run_probe", lambda *args: pytest.fail("the audit started"))
    with pytest.raises(SystemExit) as stop:
        audit.main(argv)
    assert stop.value.code == 2 and said in capsys.readouterr().err


def test_ci_audits_every_part_and_judges_them_also_when_one_failed():
    jobs = pytest.importorskip("yaml").safe_load(CI)["jobs"]
    part, gate = jobs["mutation-audit"], jobs["mutation-audit-gate"]
    matrix = part["strategy"]["matrix"]
    call = next(step["run"] for step in part["steps"] if "mutation_audit.py" in step.get("run", ""))
    assert matrix["part"] == list(range(1, len(matrix["part"]) + 1)) and f"/{len(matrix['part'])} --out " in call
    assert matrix["os"] == [entry["os"] for entry in matrix["include"]] == ["ubuntu-latest", "windows-latest"]
    upload = next(step["with"] for step in part["steps"] if "upload-artifact" in step.get("uses", ""))
    assert all("${{ matrix.os }}-${{ matrix.part }}" in text for text in (call, upload["name"], upload["path"]))
    assert gate["name"] == "Mutation audit" and gate["needs"] == "mutation-audit"
    # A skipped job counts as a passed check, so the gate runs whatever its parts did.
    assert gate["if"] == "always()"
    assert "--merge mutation-audit-*.json --expect linux win32" in gate["steps"][-1]["run"]
