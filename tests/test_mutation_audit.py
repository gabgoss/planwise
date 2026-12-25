"""tools/mutation_audit.py names the clause that caught a simulated error, empties it, and gates by platform."""

import ast
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import mutation_audit as audit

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
    import reach_probe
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

    import reach_probe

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
    import reach_probe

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
