"""pytest plugin of tools/mutation_audit.py: record each simulated OSError and the code that caught it.

Load with `-p reach_probe` and REACH_OUT=<folder>. Each worker appends one JSON line per test to
<folder>/events-<pid>.jsonl: {"test", "outcome", "collected", "raises": [{"kind", "type", "handlers"}]}.

REACH_PART=<part>/<parts> (default 1/1) runs one part of the tests: each n-th name of the sorted list,
so every test stands in exactly one part. The variants of a parametrized test share one name and stay
together. `collected` is the number of test names before that cut, so a reader of all parts sees a lost test.

- kind "site": a `raise` statement in a file under tests/ (sys.monitoring RAISE). An error that a
  call made from a test raised, such as a real `os.listdir` refusal, is no simulation and is left out.
- kind "mock": a Mock whose side_effect raised (unittest.mock CallableMixin._execute_mock_call)
- counted: True when tests/simulated_error.py counted the error (its MARK attribute is set)
- handlers: "<file>:<line>:<qualname>" of each frame that caught the exception, in order
  (sys.monitoring EXCEPTION_HANDLED). The line is that of the try's first `except` clause, read
  from its CHECK_EXC_MATCH instruction, or the word `cleanup` for a `with` or `finally` frame.
"""

import dis
import json
import os
import sys
from unittest import mock

import pytest

TOOL = 4  # a sys.monitoring tool id no other tool of this suite uses
TESTS_MARK = os.sep + "tests" + os.sep
THIS = os.path.abspath(__file__)
MOCK_FILE = os.path.abspath(mock.__file__)

_state = {"test": None, "collected": 0}
_raises = []
_by_id = {}  # id(exception) -> (exception, record); the strong reference keeps the id unique
_lines = {}


def _line(code, offset):
    table = _lines.get(code)
    if table is None:
        table = _lines[code] = list(code.co_lines())
    for at, (start, end, line) in enumerate(table):
        if start <= offset < end:
            if line is not None:
                return line
            # A handler's first instructions carry no line: take the next one that does.
            return next((later for _, _, later in table[at + 1:] if later is not None), code.co_firstlineno)
    return code.co_firstlineno


MARK = "__planwise_simulated__"  # the attribute tests/simulated_error.py sets on a counted error
_RAISE_OPS = {dis.opmap[name] for name in ("RAISE_VARARGS", "RERAISE") if name in dis.opmap}


def _record(kind, exc):
    if id(exc) in _by_id:
        return
    rec = {"kind": kind, "type": type(exc).__name__, "counted": bool(getattr(exc, MARK, False)), "handlers": []}
    _by_id[id(exc)] = (exc, rec)
    _raises.append(rec)


def _on_raise(code, offset, exc):
    if _state["test"] is None or not isinstance(exc, OSError):
        return
    if TESTS_MARK in code.co_filename and code.co_code[offset] in _RAISE_OPS:
        _record("site", exc)


_instructions = {}


def _handler_line(code, offset):
    """The `except` line of the try whose handler code starts at `offset`, or None for cleanup.

    An `except` handler starts with PUSH_EXC_INFO, loads the clause's type and tests the error
    with CHECK_EXC_MATCH, at the line of its first clause. Any other instruction first means a
    `with` or `finally` frame, which only cleans up. A linear scan that looked further would step
    into a nested try inside a `finally` block and name its clause. A bare `except:` has no test,
    so it reads as cleanup too.
    """
    listing = _instructions.get(code)
    if listing is None:
        listing = _instructions[code] = list(dis.get_instructions(code))
    for ins in listing:
        if ins.offset < offset or ins.opname in ("PUSH_EXC_INFO", "CACHE", "NOP", "EXTENDED_ARG"):
            continue
        if ins.opname == "CHECK_EXC_MATCH":
            return ins.positions.lineno if ins.positions and ins.positions.lineno else _line(code, ins.offset)
        if ins.opname.startswith("LOAD_") or ins.opname in ("BUILD_TUPLE", "PUSH_NULL", "COPY"):
            continue
        return None
    return None


def _on_handled(code, offset, exc):
    hit = _by_id.get(id(exc)) if _state["test"] is not None else None
    if hit is None or hit[0] is not exc:
        return
    if os.path.abspath(code.co_filename) in (THIS, MOCK_FILE):
        return
    line = _handler_line(code, offset)
    hit[1]["handlers"].append(f"{code.co_filename}:{'cleanup' if line is None else line}:{code.co_qualname}")


_execute_mock_call = mock.CallableMixin._execute_mock_call  # type: ignore[attr-defined]


def _execute(self, *args, **kwargs):
    try:
        return _execute_mock_call(self, *args, **kwargs)
    except OSError as exc:
        # Only an error the side_effect itself names is simulated. A callable side_effect raises
        # in its own frame, which _on_raise sees, and the real call it wraps may fail for real.
        effect = self.side_effect
        if _state["test"] is not None and (not callable(effect) or isinstance(effect, type)):
            _record("mock", exc)
        raise


def part_of(names, part, parts):
    """Each n-th name of the sorted unique `names`. `part` counts from 1."""
    return sorted(set(names))[part - 1::parts]


@pytest.hookimpl(trylast=True)  # after conftest.py dropped the tests outside tests/
def pytest_collection_modifyitems(config, items):
    names = [item.nodeid.split("[")[0] for item in items]
    _state["collected"] = len(set(names))
    part, parts = (int(number) for number in os.environ.get("REACH_PART", "1/1").split("/"))
    mine = set(part_of(names, part, parts))
    others = [item for item, name in zip(items, names, strict=True) if name not in mine]
    if others:
        config.hook.pytest_deselected(items=others)
        items[:] = [item for item, name in zip(items, names, strict=True) if name in mine]


def pytest_configure(config):
    monitoring = sys.monitoring
    monitoring.use_tool_id(TOOL, "reach_probe")
    monitoring.register_callback(TOOL, monitoring.events.RAISE, _on_raise)
    monitoring.register_callback(TOOL, monitoring.events.EXCEPTION_HANDLED, _on_handled)
    monitoring.set_events(TOOL, monitoring.events.RAISE | monitoring.events.EXCEPTION_HANDLED)
    mock.CallableMixin._execute_mock_call = _execute  # type: ignore[attr-defined]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    _state["test"] = item.nodeid
    _raises.clear()
    _by_id.clear()
    item._reach_outcomes = []
    yield
    outcomes = item._reach_outcomes
    outcome = "failed" if "failed" in outcomes else "skipped" if "skipped" in outcomes else "passed"
    row = {"test": item.nodeid, "outcome": outcome, "collected": _state["collected"], "raises": list(_raises)}
    _state["test"] = None
    _raises.clear()
    _by_id.clear()
    with open(os.path.join(os.environ["REACH_OUT"], f"events-{os.getpid()}.jsonl"), "a", encoding="utf-8") as out:
        out.write(json.dumps(row) + "\n")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    if report.outcome != "passed" or report.when == "call":
        getattr(item, "_reach_outcomes", []).append(report.outcome)
