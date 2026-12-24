"""Every simulated OSError in tests/ goes through tests/simulated_error.py.

A raw `raise OSError(...)` in a fake, or `side_effect=PermissionError(...)` on a patch, passes when
the code under test never makes the patched call. The helper counts each simulated error and fails
the test that raised none. tools/simulated_sites.py finds the sites, and this test fails on a raw one.
"""

import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "tests"))

import simulated_sites
from simulated_error import NEVER_RAISED, SimulatedErrors, simulated_errors


def _raw(source):
    return [(s["form"], s["line"]) for s in simulated_sites.scan_source(textwrap.dedent(source), "t.py") if not s["counted"]]


def test_no_test_file_simulates_an_oserror_without_the_helper():
    sites, files = simulated_sites.scan()
    assert files > 100, f"the scan saw {files} file(s), so it cannot vouch for tests/"
    assert sites, "the scan found no simulated error, so it cannot see the sites"
    raw = [f"{s['file']}:{s['line']} ({s['form']})" for s in sites if not s["counted"]]
    assert not raw, "simulated OSErrors that skip tests/simulated_error.py:\n" + "\n".join(raw)


@pytest.mark.parametrize("source, expected", [
    ("def f():\n    raise OSError('x')\n", [("raise", 2)]),
    ("def f():\n    raise PermissionError\n", [("raise", 2)]),
    ("mock.patch.object(m, 'run', side_effect=FileNotFoundError('x'))\n", [("kwarg", 1)]),
    ("m.side_effect = [None, IsADirectoryError()]\n", [("assign", 1)]),
    ("class Boom(OSError):\n    pass\n\ndef f():\n    raise Boom()\n", [("raise", 5)]),
])
def test_a_raw_site_is_found(source, expected):
    assert _raw(source) == expected


@pytest.mark.parametrize("source", [
    "def f(sim):\n    raise sim.error(OSError('x'))\n",
    "mock.patch.object(m, 'run', side_effect=sim.side_effect(PermissionError('x')))\n",
    "m.side_effect = simulated.side_effect(OSError)\n",
    "def f():\n    raise ValueError('not an OSError')\n",
    "def f(exc):\n    raise exc\n",
])
def test_a_counted_site_or_another_error_passes(source):
    assert _raw(source) == []


def test_the_helper_fails_when_no_simulated_error_fired():
    with pytest.raises(AssertionError, match="never raised"), simulated_errors():
        pass
    assert SimulatedErrors().problem() == NEVER_RAISED


def test_the_helper_passes_once_an_error_fired():
    with simulated_errors() as sim:
        effect = sim.side_effect(PermissionError("denied"))
        with pytest.raises(PermissionError):
            effect("any", key="args")
    assert sim.raised == 1


def test_a_tripwire_fails_when_it_fires():
    with pytest.raises(AssertionError, match="expected 0"), simulated_errors(expect=0) as sim:
        sim.error(OSError("fired"))


def test_an_exception_in_the_block_is_not_hidden_by_the_count():
    with pytest.raises(KeyError), simulated_errors():
        raise KeyError("the real failure")


def test_the_fixture_counts_like_the_context_manager(simulated):
    with pytest.raises(OSError):
        simulated.side_effect(OSError)()
    assert simulated.raised == 1
