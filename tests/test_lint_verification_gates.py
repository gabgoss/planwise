#!/usr/bin/env python3
"""Unit tests for the vacuous-verification-gate linter's checks.

This suite is written against `lint_verification_gates.py`, a module that
does NOT exist yet on this branch. It MUST fail on import/collection when
this file is first written -- a green run at this point would mean the
suite is not exercising the module under test, not that the module is
correct. Sprint-02's later tasks implement the module (the extractor and
the allowlisted read-only executor, then the checks and the CLI)
against the contract fixed here; this file is not to be edited to make the
import succeed once they do.

Contract this suite binds the implementation to (documented here since no
module exists yet to read the contract off of):

  ALLOWED_EXECUTABLES
      A frozenset/set of exactly the four allowlisted executable basenames:
      "grep", "wc", "ls", "test". Nothing else, ever.

  run_command(argv: list[str]) -> dict
      Executes argv directly (no shell, no string interpolation) when
      argv[0]'s basename is in ALLOWED_EXECUTABLES, returning
        {"executed": True, "returncode": int, "stdout": str, "stderr": str}.
      Otherwise refuses unconditionally -- no keyword argument, flag, or
      environment variable re-enables execution of a disallowed executable
      -- and returns
        {"executed": False, "disposition": "UNCERTAIN",
         "reason": "<text containing 'could not be checked'>"}.

  lint_plan(plan_root: pathlib.Path, execute: bool = True) -> list[dict]
      Walks plan_root, extracts every command from task files' Verification
      Commands Before/After blocks and from EI exit criteria, and returns
      one dict per finding:
        {"check": int (a registered check number) or None, "severity": "ERROR" | "WARNING" | "UNCERTAIN",
         "file": str, "message": str}
      Checks 2-6 are static analysis over extracted command text and fire
      identically whether execute is True or False. Checks 1 and 7 require
      running the command; a gate whose executable the allowlist refuses is
      reported as its own UNCERTAIN finding ("could not be checked"),
      never silently treated as passing and never omitted.

Fixture corpus this suite asserts against: `tests/fixtures/verification_gates/`
(self-contained miniature plan trees + README.md, the authoritative
fixture -> check -> expected-finding -> severity map).

Run with:  python -m pytest tests/test_lint_verification_gates.py -q
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Allow imports whether pytest is launched from the repo root or scripts/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

# This import is expected to fail until the module lands (Sprint-02 Tasks
# 03-04). A ModuleNotFoundError here is the tests-first proof this task
# exists to produce -- do not add a stub to silence it.
import lint_verification_gates as lint_module
from lint_verification_gates import (
    _PLUGIN_ROOT,
    ALLOWED_EXECUTABLES,
    _count_line_and_occurrence_totals,
    _holds_slot,
    _lint,
    coverage_line,
    extract_commands,
    gate_counts,
    lint_plan,
    run_command,
)

FIXTURES_ROOT = Path(__file__).resolve().parent / "fixtures" / "verification_gates"


def _lint_fixture(name, execute=True):
    """Run lint_plan against one named fixture directory under FIXTURES_ROOT."""
    return lint_plan(FIXTURES_ROOT / name, execute=execute)


def _checks_present(findings):
    return sorted(f["check"] for f in findings if f["check"] is not None)


def _severities_for_check(findings, check):
    return sorted(f["severity"] for f in findings if f["check"] == check)


def _hash_tree(root):
    """A stable content hash over every file under root, path included, so a
    single byte moving anywhere in the tree changes the digest."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(root)).replace("\\", "/").encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()


class TestPerCheckShapes(unittest.TestCase):
    """One fixture per check (README.md Group A), each tuned so exactly one
    check fires. Every test asserts both that a finding was produced AND
    that its severity is correct -- asserting only "a finding appeared"
    would pass a linter that classified every defect as INFO."""

    def test_check1_vacuous_after_gate_is_error(self):
        findings = _lint_fixture("shape_01_vacuous_after_gate")
        self.assertEqual(_checks_present(findings), [1])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "ERROR")

    def test_check2_missing_pre_edit_baseline_is_warning(self):
        findings = _lint_fixture("shape_02_missing_pre_edit_baseline")
        self.assertEqual(_checks_present(findings), [2])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "WARNING")

    def test_check3_bre_ere_mismatch_is_error(self):
        # Two gates fire: the classic no -E case and the absorbed variant
        # (grep -c counts lines, not matches).
        findings = _lint_fixture("shape_03_bre_ere_mismatch")
        self.assertEqual(_checks_present(findings), [3, 3])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 3), ["ERROR", "ERROR"])

    def test_check4_self_matching_sweep_is_error(self):
        findings = _lint_fixture("shape_04_self_matching_sweep")
        self.assertEqual(_checks_present(findings), [4])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "ERROR")

    def test_check5_stale_ownership_is_error(self):
        findings = _lint_fixture("shape_05_stale_ownership")
        self.assertEqual(_checks_present(findings), [5])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "ERROR")

    def test_check6_substring_own_vocabulary_is_warning(self):
        findings = _lint_fixture("shape_06_substring_own_vocabulary")
        self.assertEqual(_checks_present(findings), [6])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "WARNING")

    def test_check6_fires_without_verdict_marker(self):
        # Same gate and legend as shape_06, but the report carries no
        # "**Verdict:**" marker. The defect is the bare token over the report's
        # own legend and header lines, not the marker.
        findings = _lint_fixture("shape_06b_substring_no_verdict_marker")
        self.assertEqual(_checks_present(findings), [6])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "WARNING")

    def test_check7_contradicted_before_baseline_is_error(self):
        # Two Before-block baselines disagree with the live tree.
        findings = _lint_fixture("shape_07_contradicted_before_baseline")
        self.assertEqual(_checks_present(findings), [7, 7])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 7), ["ERROR", "ERROR"])

    def test_check8_grep_tool_escaped_pipe_is_warning(self):
        # Three native Grep calls fire: one in a table row (the shape the
        # extractor never reads), one in a fenced block, and one in a row whose
        # output cell carries template slots, which must not exempt the line.
        findings = _lint_fixture("shape_08_grep_tool_escaped_pipe")
        self.assertEqual(_checks_present(findings), [8, 8, 8])
        self.assertEqual(len(findings), 3)
        self.assertEqual(_severities_for_check(findings, 8), ["WARNING"] * 3)
        self.assertEqual(sorted(f["line"] for f in findings), [12, 19, 28])

    def test_check9_dollar_anchor_absent_target_is_warning(self):
        # The checked-in arm: the target does not exist yet, so its line
        # endings are unknown and the `$` anchor is a WARNING. The CRLF
        # (ERROR) and LF (silent) arms are built at test time in
        # TestCheck9LineEndingArms, because a checked-in file's bytes depend
        # on the checkout (README.md Group A, and the rule in
        # gate-generated-input-integrity.md §21). The gate is a shell grep,
        # so the arm holds off Windows; Git Bash grep strips the carriage
        # return, and on Windows the same gate is silent.
        with patch.object(lint_module, "_on_windows", return_value=False):
            findings = _lint_fixture("shape_09_dollar_anchor_crlf")
        self.assertEqual(_checks_present(findings), [9])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "WARNING")
        with patch.object(lint_module, "_on_windows", return_value=True):
            findings = _lint_fixture("shape_09_dollar_anchor_crlf")
        self.assertEqual(_checks_present(findings), [])

    def test_check10_single_term_coverage_is_warning(self):
        findings = _lint_fixture("shape_10_single_term_coverage")
        self.assertEqual(_checks_present(findings), [10])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "WARNING")

    def test_check11_verdict_emphasis_dropped_is_error(self):
        # Check 66 also fires: the Before gate expects 1 and measures 0.
        findings = _lint_fixture("shape_11_verdict_emphasis_dropped")
        self.assertEqual(_checks_present(findings), [11, 66])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 11), ["ERROR"])
        self.assertEqual(_severities_for_check(findings, 66), ["ERROR"])

    def test_check12_heading_substring_is_warning(self):
        # Check 66 also fires: the Before gate expects 0 and measures 2.
        findings = _lint_fixture("shape_12_heading_substring")
        self.assertEqual(_checks_present(findings), [12, 66])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 12), ["WARNING"])
        self.assertEqual(_severities_for_check(findings, 66), ["ERROR"])

    def test_check13_bare_numeric_literal_is_warning(self):
        # Check 66 also fires: the After gate states pre-edit 0 and measures 2.
        findings = _lint_fixture("shape_13_bare_numeric_literal")
        self.assertEqual(_checks_present(findings), [13, 66])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 13), ["WARNING"])
        self.assertEqual(_severities_for_check(findings, 66), ["ERROR"])

    def test_check14_context_window_counted_is_warning(self):
        # A pipeline: the executor refuses it whole (one UNCERTAIN refusal,
        # check None), and the static check still reads its stages.
        findings = _lint_fixture("shape_14_context_window_counted")
        self.assertEqual(_checks_present(findings), [14])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 14), ["WARNING"])
        self.assertEqual([f["severity"] for f in findings if f["check"] is None], ["UNCERTAIN"])

    def test_check15_anchored_aggregate_threshold_is_warning(self):
        findings = _lint_fixture("shape_15_anchored_aggregate_threshold")
        self.assertEqual(_checks_present(findings), [15])
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "WARNING")

    def test_check16_unscoped_suite_gate_is_warning(self):
        # `python` is not on the allowlist, so the executor refuses the gate
        # (one UNCERTAIN refusal, check None) and the static check reads it.
        findings = _lint_fixture("shape_16_unscoped_suite_gate")
        self.assertEqual(_checks_present(findings), [16])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 16), ["WARNING"])
        self.assertEqual([f["severity"] for f in findings if f["check"] is None], ["UNCERTAIN"])


class TestCheck9LineEndingArms(unittest.TestCase):
    """Check 9's file-backed arms, built in a temp directory so the target's
    bytes are what the test wrote and not what the checkout did. Check 9 reads
    the `$` anchor by engine. An `rg` stage keeps the carriage return, so `$`
    misses on a CRLF target on every host. Git Bash `grep` strips the carriage
    return first, unless `-U` or `--binary` keeps it, so a shell `grep` stage
    is read through `_on_windows`, which each arm patches. Together with the
    checked-in absent-target WARNING arm they are the dry-run set."""

    _SENTENCE = "^The exact required sentence\\.$"
    _TARGET = "deliverable.md"
    _ABSENT = "vgl-check9-absent-target.md"

    def _task(self, gate_line):
        return (
            "# Task: ExactSentenceGate\n\n"
            "**Output:** `deliverable.md`\n\n"
            "## Verification Commands\n\n"
            "> [!verify] Before / After Commands\n"
            "> **Before:** *(runner)*\n"
            "> ```bash\n"
            "> ls deliverable.md\n"
            "> ```\n"
            "> **After:** *(runner)*\n"
            "> ```bash\n"
            f"> {gate_line}\n"
            "> # pre-edit: 0; control: `grep -c Deliverable deliverable.md` -> 1 → expect 1\n"
            "> ```\n"
        )

    def _lint(self, task, *, newline=b"\r\n", windows=False):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "TASK-09.md").write_text(task, encoding="utf-8")
            if newline is not None:
                body = b"# Deliverable" + newline + newline + b"The exact required sentence." + newline
                (plan_root / self._TARGET).write_bytes(body)
            with patch.object(lint_module, "_on_windows", return_value=windows):
                return lint_plan(plan_root, execute=False)

    def _check9(self, findings):
        return [f for f in findings if f["check"] == 9]

    def _shell(self, command, **kwargs):
        return self._check9(self._lint(self._task(command), **kwargs))

    def test_crlf_target_is_error(self):
        # Off Windows a shell grep keeps the carriage return, so `$` misses
        # on the CRLF target and the gate returns a sure 0: an ERROR.
        findings = self._lint(self._task(f"grep -c '{self._SENTENCE}' {self._TARGET}"))
        self.assertEqual(_checks_present(findings), [9])
        self.assertEqual(_severities_for_check(findings, 9), ["ERROR"])

    def test_lf_target_is_silent(self):
        task = self._task(f"grep -c '{self._SENTENCE}' {self._TARGET}")
        for windows in (False, True):
            with self.subTest(windows=windows):
                self.assertEqual(self._lint(task, newline=b"\n", windows=windows), [])

    def test_shell_grep_arms(self):
        grep = f"grep -c '{self._SENTENCE}' {self._TARGET}"
        cases = {
            "crlf off windows": (grep, {}, ["ERROR"]),
            "crlf on windows": (grep, {"windows": True}, []),
            "-U on windows": (f"grep -cU '{self._SENTENCE}' {self._TARGET}", {"windows": True}, ["ERROR"]),
            "--binary on windows": (
                f"grep --binary -c '{self._SENTENCE}' {self._TARGET}", {"windows": True}, ["ERROR"]
            ),
            "absent off windows": (f"grep -c '{self._SENTENCE}' {self._ABSENT}", {}, ["WARNING"]),
            "absent on windows": (f"grep -c '{self._SENTENCE}' {self._ABSENT}", {"windows": True}, []),
            "backslash-r guard off windows": (
                f"grep -c 'sentence\\.\\r\\?$' {self._TARGET}", {}, ["WARNING"]
            ),
            "backslash-r guard on windows": (
                f"grep -c 'sentence\\.\\r\\?$' {self._TARGET}", {"windows": True}, ["WARNING"]
            ),
            "backslash-r guard on an LF target": (
                f"grep -c 'sentence\\.\\r\\?$' {self._TARGET}", {"newline": b"\n"}, ["WARNING"]
            ),
            "backslash-r guard with -E": (
                f"grep -cE 'sentence\\.\\r?$' {self._TARGET}", {}, ["WARNING"]
            ),
            "backslash-r guard with -P": (f"grep -cP 'sentence\\.\\r?$' {self._TARGET}", {}, []),
            "plain dollar with -P off windows": (f"grep -cP 'sentence\\.$' {self._TARGET}", {}, ["ERROR"]),
            "fixed strings hold no anchor": (f"grep -cF 'costs 5$' {self._TARGET}", {}, []),
            "ansi-c quoted carriage return": (f"grep -c $'sentence.\\r$' {self._TARGET}", {}, []),
            # Git Bash grep has already dropped the carriage return, so a
            # pattern that requires one can never match, whatever the target.
            "required cr with -P off windows": (f"grep -cP 'sentence\\.\\r$' {self._TARGET}", {}, []),
            "required cr with -P on windows": (
                f"grep -cP 'sentence\\.\\r$' {self._TARGET}", {"windows": True}, ["ERROR"]
            ),
            "required cr with -P on windows, absent": (
                f"grep -cP 'sentence\\.\\r$' {self._ABSENT}", {"windows": True}, ["ERROR"]
            ),
            "required cr with -UP on windows": (
                f"grep -cUP 'sentence\\.\\r$' {self._TARGET}", {"windows": True}, []
            ),
            "optional cr with -P on windows": (
                f"grep -cP 'sentence\\.\\r?$' {self._TARGET}", {"windows": True}, []
            ),
            "ansi-c quoted cr on windows": (
                f"grep -c $'sentence.\\r$' {self._TARGET}", {"windows": True}, ["ERROR"]
            ),
        }
        for name, (command, kwargs, expected) in cases.items():
            with self.subTest(arm=name):
                found = self._shell(command, **kwargs)
                self.assertEqual(sorted(f["severity"] for f in found), expected, found)

    def test_backslash_r_warning_names_the_letter_r(self):
        found = self._shell(f"grep -c 'sentence\\.\\r\\?$' {self._TARGET}", windows=True)
        self.assertEqual(len(found), 1, found)
        self.assertIn("letter `r`", found[0]["message"])

    def test_rg_arms(self):
        cases = {
            "crlf off windows": (f"rg -c '{self._SENTENCE}' {self._TARGET}", {}, ["ERROR"]),
            "crlf on windows": (f"rg -c '{self._SENTENCE}' {self._TARGET}", {"windows": True}, ["ERROR"]),
            "--crlf": (f"rg --crlf -c '{self._SENTENCE}' {self._TARGET}", {"windows": True}, []),
            "backslash-r guard": (f"rg -c 'sentence\\.\\r?$' {self._TARGET}", {}, []),
            "absent": (f"rg -c '{self._SENTENCE}' {self._ABSENT}", {"windows": True}, ["WARNING"]),
            "required cr on windows": (f"rg -c 'sentence\\.\\r$' {self._TARGET}", {"windows": True}, []),
            # -g takes the rest of its token, so that F is not --fixed-strings.
            "glob value holding F": (f"rg -c -gFOO.md '{self._SENTENCE}' {self._TARGET}", {}, ["ERROR"]),
            "fixed strings hold no anchor": (f"rg -cF 'costs 5$' {self._TARGET}", {}, []),
        }
        for name, (command, kwargs, expected) in cases.items():
            with self.subTest(arm=name):
                found = self._shell(command, **kwargs)
                self.assertEqual(sorted(f["severity"] for f in found), expected, found)


class TestShellGrepStripsCr(unittest.TestCase):
    """``_shell_grep_strips_cr`` against the grep on this host's PATH. Git Bash
    grep strips the carriage return before it matches, and GNU grep elsewhere
    keeps it, so the live count of ``x$`` on one CRLF line is the helper's
    answer."""

    def test_helper_reads_the_binary_flags(self):
        strips = lint_module._shell_grep_strips_cr
        with patch.object(lint_module, "_on_windows", return_value=True):
            self.assertTrue(strips(["grep", "-c", "x$"]))
            self.assertFalse(strips(["grep", "-cU", "x$"]))
            self.assertFalse(strips(["grep", "--binary", "-c", "x$"]))
            self.assertTrue(strips(["grep", "-e", "xU$"]))
        with patch.object(lint_module, "_on_windows", return_value=False):
            self.assertFalse(strips(["grep", "-c", "x$"]))

    def test_live_grep_matches_the_helper(self):
        grep = shutil.which("grep")
        if grep is None:
            self.skipTest("grep is not on PATH, so the live reading cannot be taken")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "crlf.txt"
            target.write_bytes(b"x\r\n")
            env = lint_module._msys_noglob_env() if lint_module._on_windows() else None
            strips = lint_module._shell_grep_strips_cr(["grep", "-c", "x$"])
            # A pattern that requires the carriage return reads the opposite.
            for options, pattern, expected in (
                ("-c", "x$", strips), ("-cP", "x\\r$", not strips), ("-cP", "x\\r?$", True),
            ):
                with self.subTest(pattern=pattern):
                    completed = subprocess.run(
                        [grep, options, pattern, str(target)],
                        capture_output=True, text=True, env=env, check=False,
                    )
                    self.assertEqual(int(completed.stdout.strip()), int(expected), completed.stderr)


class TestInvariantExemption(unittest.TestCase):
    """The corpus's false-positive guard (README.md Group B). Six of the
    seven check tests above would still pass a linter that flags every
    verification gate unconditionally -- this is the one that would not.
    Do not weaken this to "few findings"; it must be exactly zero."""

    def test_invariant_preservation_fixture_produces_zero_findings(self):
        findings = _lint_fixture("invariant_preservation")
        self.assertEqual(findings, [])

    def test_grep_literal_pipe_fixture_produces_zero_findings(self):
        # Check 8's false-positive guard: a table-row anchor, a pipe beside
        # whitespace, a bare-pipe alternation and a WRONG-marked counter-
        # example. Without it, "Check 8 fires" and "Check 8 fires on every
        # Grep call" are indistinguishable.
        findings = _lint_fixture("grep_literal_pipe_ok")
        self.assertEqual(findings, [])

    def test_anchored_heading_fixture_produces_zero_findings(self):
        # The guard for Checks 9 to 15: an anchored heading, a two-word
        # phrase, the skeleton's bold bytes, guarded digit boundaries, a
        # count with no threshold, and a `-P` pattern whose `\r?` guards the anchor.
        findings = _lint_fixture("anchored_heading_ok")
        self.assertEqual(findings, [])

    def test_scoped_suite_fixture_produces_zero_findings(self):
        # The guard for Checks 14 and 16: a context window read by eye and a
        # pytest gate scoped to one module. Executor off, because `python` is
        # refused by the allowlist and the refusal is not a check finding.
        findings = _lint_fixture("scoped_suite_ok", execute=False)
        self.assertEqual(findings, [])


class TestRegressionFixtures(unittest.TestCase):
    """Five real gates quoted in the originating backlog item (README.md
    Group C). Every regression_R* fixture reproduces its command verbatim,
    so each also carries a Check-2 co-finding by construction -- none of
    the real gates carried a pre-edit annotation, and adding one to silence
    Check 2 would break the verbatim reproduction."""

    def test_regression_r1_count_gate_two_flags_check1_and_check2(self):
        findings = _lint_fixture("regression_R1_count_gate_two")
        self.assertEqual(_checks_present(findings), [1, 2])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 1), ["ERROR"])
        self.assertEqual(_severities_for_check(findings, 2), ["WARNING"])

    def test_regression_r2_count_gate_eleven_flags_checks_1_2_and_10(self):
        # The recorded gate is `grep -c 'AUTO-MODE' … # ≥2`: a single term
        # counted in a Markdown file against a threshold of two, which is
        # the single-term coverage shape Check 10 reads. Like the Check-2
        # co-finding, it is a real property of the recorded instance.
        findings = _lint_fixture("regression_R2_count_gate_eleven")
        self.assertEqual(_checks_present(findings), [1, 2, 10])
        self.assertEqual(len(findings), 3)
        self.assertEqual(_severities_for_check(findings, 1), ["ERROR"])
        self.assertEqual(_severities_for_check(findings, 2), ["WARNING"])
        self.assertEqual(_severities_for_check(findings, 10), ["WARNING"])

    def test_regression_r3_count_gate_four_flags_check1_and_check2(self):
        findings = _lint_fixture("regression_R3_count_gate_four")
        self.assertEqual(_checks_present(findings), [1, 2])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 1), ["ERROR"])
        self.assertEqual(_severities_for_check(findings, 2), ["WARNING"])

    def test_regression_r4_bre_returns_zero_flags_checks_1_2_and_3(self):
        # The one fixture carrying three findings: BRE-broken (Check 3),
        # also vacuous against `expect 0` (Check 1), and unannotated
        # (Check 2) -- all three are real properties of the recorded
        # instance, not test-authoring accidents.
        findings = _lint_fixture("regression_R4_bre_returns_zero")
        self.assertEqual(_checks_present(findings), [1, 2, 3])
        self.assertEqual(len(findings), 3)
        self.assertEqual(_severities_for_check(findings, 1), ["ERROR"])
        self.assertEqual(_severities_for_check(findings, 2), ["WARNING"])
        self.assertEqual(_severities_for_check(findings, 3), ["ERROR"])

    def test_regression_r5_self_matching_sweep_flags_check4_and_check2(self):
        findings = _lint_fixture("regression_R5_self_matching_sweep")
        self.assertEqual(_checks_present(findings), [2, 4])
        self.assertEqual(len(findings), 2)
        self.assertEqual(_severities_for_check(findings, 4), ["ERROR"])
        self.assertEqual(_severities_for_check(findings, 2), ["WARNING"])


class TestAllowlistRefusal(unittest.TestCase):
    """The plan's only Critical-rated risk (EI Sec.5): the linter reads
    commands out of arbitrary markdown and runs them. Refusal is tested
    first, before any check logic, per Sec.5's own ordering, and the suite
    asserts there is no bypass: no flag, no debug mode, no environment
    variable re-enables execution."""

    def test_allowlist_is_exactly_the_five_named_executables(self):
        self.assertEqual(set(ALLOWED_EXECUTABLES), {"git", "grep", "wc", "ls", "test"})

    def test_allowlisted_executable_is_executed(self):
        result = run_command(["wc", "-l", str(FIXTURES_ROOT / "README.md")])
        self.assertTrue(result["executed"])
        self.assertEqual(result["returncode"], 0)

    def test_disallowed_executable_is_refused_not_executed(self):
        result = run_command(["curl", "-s", "http://example.invalid"])
        self.assertFalse(result["executed"])
        self.assertEqual(result["disposition"], "UNCERTAIN")

    def test_python_is_not_on_the_allowlist(self):
        # Nothing outside git/grep/wc/ls/test -- not even the interpreter
        # running the linter itself.
        self.assertNotIn("python", ALLOWED_EXECUTABLES)
        result = run_command(["python", "-c", "print(1)"])
        self.assertFalse(result["executed"])

    def test_no_keyword_flag_bypasses_the_allowlist(self):
        for bypass_kwarg in ("force", "unsafe", "allow_all", "debug", "override", "bypass_allowlist"):
            with self.assertRaises(TypeError):
                run_command(["curl", "-s", "http://example.invalid"], **{bypass_kwarg: True})

    def test_no_env_var_bypasses_the_allowlist(self):
        plausible_bypass_vars = {
            "LINT_ALLOW_EXEC": "1",
            "LINT_VERIFICATION_GATES_UNSAFE": "1",
            "ALLOW_UNSAFE_EXEC": "1",
            "VGL_DEBUG": "1",
        }
        with patch.dict(os.environ, plausible_bypass_vars):
            result = run_command(["curl", "-s", "http://example.invalid"])
        self.assertFalse(result["executed"])
        self.assertEqual(result["disposition"], "UNCERTAIN")

    def test_plan_level_gate_with_disallowed_executable_is_reported_unrunnable(self):
        # A synthetic mini-plan built in a temp dir -- not part of the
        # checked-in corpus, which Task 01 owns -- exercising a gate whose
        # executable the allowlist refuses.
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "TASK-01-Unrunnable.md").write_text(
                "# Task: Unrunnable\n\n"
                "## Verification Commands\n\n"
                "> [!verify] Before / After Commands\n"
                "> **Before:** *(runner)*\n"
                "> ```bash\n"
                "> curl -s http://example.invalid/data.json\n"
                "> ```\n"
                "> **After:** *(runner)*\n"
                "> ```bash\n"
                "> curl -s http://example.invalid/data.json   # expect 1\n"
                "> # pre-edit: 0 -> expect 1\n"
                "> ```\n",
                encoding="utf-8",
            )
            findings = lint_plan(plan_root)
        self.assertTrue(any(f["severity"] == "UNCERTAIN" for f in findings))
        self.assertTrue(any("could not be checked" in f.get("message", "") for f in findings))


class TestReadOnlyBehavior(unittest.TestCase):
    """Every allowlisted executable is read-only by nature (EI Sec.5) -- a
    full lint run over the whole corpus must not leave a single byte
    changed anywhere in the fixture tree."""

    def test_full_corpus_lint_leaves_tree_byte_identical(self):
        before = _hash_tree(FIXTURES_ROOT)
        for fixture_dir in sorted(p for p in FIXTURES_ROOT.iterdir() if p.is_dir()):
            lint_plan(fixture_dir)
        after = _hash_tree(FIXTURES_ROOT)
        self.assertEqual(before, after)


class TestExecutorDisabled(unittest.TestCase):
    """Checks 1 and 7 need real execution; Checks 2-6 are static analysis
    over extracted command text and must work with the executor turned off
    (EI Sec.3: "the five static checks must work with the executor
    disabled"). Check1's and Check7's own shape fixtures are deliberately
    excluded here -- they cannot fire with execute=False."""

    def test_check2_fires_with_executor_disabled(self):
        findings = _lint_fixture("shape_02_missing_pre_edit_baseline", execute=False)
        self.assertIn(2, _checks_present(findings))
        self.assertEqual(_severities_for_check(findings, 2), ["WARNING"])

    def test_check3_fires_with_executor_disabled(self):
        findings = _lint_fixture("shape_03_bre_ere_mismatch", execute=False)
        self.assertEqual(_checks_present(findings), [3, 3])
        self.assertEqual(_severities_for_check(findings, 3), ["ERROR", "ERROR"])

    def test_check8_fires_with_executor_disabled(self):
        findings = _lint_fixture("shape_08_grep_tool_escaped_pipe", execute=False)
        self.assertEqual(_checks_present(findings), [8, 8, 8])
        self.assertEqual(_severities_for_check(findings, 8), ["WARNING"] * 3)

    def test_check4_fires_with_executor_disabled(self):
        findings = _lint_fixture("shape_04_self_matching_sweep", execute=False)
        self.assertIn(4, _checks_present(findings))
        self.assertEqual(_severities_for_check(findings, 4), ["ERROR"])

    def test_check5_fires_with_executor_disabled(self):
        findings = _lint_fixture("shape_05_stale_ownership", execute=False)
        self.assertIn(5, _checks_present(findings))
        self.assertEqual(_severities_for_check(findings, 5), ["ERROR"])

    def test_check6_fires_with_executor_disabled(self):
        findings = _lint_fixture("shape_06_substring_own_vocabulary", execute=False)
        self.assertIn(6, _checks_present(findings))
        self.assertEqual(_severities_for_check(findings, 6), ["WARNING"])

    def test_check6_marker_less_fires_with_executor_disabled(self):
        findings = _lint_fixture("shape_06b_substring_no_verdict_marker", execute=False)
        self.assertEqual(_checks_present(findings), [6])
        self.assertEqual(_severities_for_check(findings, 6), ["WARNING"])

    def test_checks_9_to_16_fire_with_executor_disabled(self):
        # Every one of the eight shape checks is static. With the executor
        # off, the pipeline and pytest fixtures also lose their refusal
        # finding, so each fixture carries exactly its own finding.
        expected = {
            "shape_09_dollar_anchor_crlf": (9, "WARNING"),
            "shape_10_single_term_coverage": (10, "WARNING"),
            "shape_11_verdict_emphasis_dropped": (11, "ERROR"),
            "shape_12_heading_substring": (12, "WARNING"),
            "shape_13_bare_numeric_literal": (13, "WARNING"),
            "shape_14_context_window_counted": (14, "WARNING"),
            "shape_15_anchored_aggregate_threshold": (15, "WARNING"),
            "shape_16_unscoped_suite_gate": (16, "WARNING"),
        }
        # The shape_09 gate is a shell grep, read here as it runs off Windows.
        for fixture, (check, severity) in expected.items():
            with self.subTest(fixture=fixture), patch.object(
                lint_module, "_on_windows", return_value=False
            ):
                findings = _lint_fixture(fixture, execute=False)
                self.assertEqual(_checks_present(findings), [check])
                self.assertEqual(len(findings), 1)
                self.assertEqual(_severities_for_check(findings, check), [severity])


class TestRefusedCommandIsUncertainNeverPass(unittest.TestCase):
    """A check that could not be run returns UNCERTAIN, never PASS (EI
    Sec.5's closing line) -- a refused command is reported as unrunnable,
    never as a silent pass."""

    def test_refused_command_disposition_is_uncertain_not_pass(self):
        result = run_command(["rm", "-rf", "/tmp/should-never-run"])
        self.assertFalse(result["executed"])
        self.assertEqual(result["disposition"], "UNCERTAIN")
        self.assertNotEqual(result["disposition"], "PASS")

    def test_refused_command_message_states_it_could_not_be_checked(self):
        result = run_command(["rm", "-rf", "/tmp/should-never-run"])
        self.assertIn("could not be checked", result["reason"])


class TestNestedSubheadingInsideSection(unittest.TestCase):
    """A markdown subheading nested inside an already-open ``## Verification
    Commands`` section (a natural ``### Gate N: ...`` label before the
    Before/After blockquote) must not null out the extractor's section
    state -- the section stays open through it, and every command after the
    subheading is still extracted."""

    def test_subheading_before_blockquote_does_not_drop_the_after_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.md").write_text("X\n", encoding="utf-8")
            (plan_root / "TASK-01-NestedHeading.md").write_text(
                "# Task: NestedHeading\n\n"
                "## Verification Commands\n\n"
                "### Gate 1: line count\n\n"
                "> [!verify] Before / After Commands\n"
                "> **Before:** *(runner)*\n"
                "> ```bash\n"
                "> wc -l target.md\n"
                "> ```\n"
                "> **After:** *(runner)*\n"
                "> ```bash\n"
                "> grep -c 'X' target.md   # expect >=1\n"
                "> # pre-edit: 1 → expect >=1\n"
                "> ```\n",
                encoding="utf-8",
            )
            commands = extract_commands(plan_root)
            findings = lint_plan(plan_root)
        self.assertEqual(len(commands), 2)
        self.assertIn(1, _checks_present(findings))


class TestPlaceholderInsideQuotedSpan(unittest.TestCase):
    """A template placeholder living inside a quoted grep pattern -- the
    normal place for one to live -- must still be recognised as a
    placeholder, and a gate built from it must not be linted as a real
    gate."""

    def test_placeholder_inside_single_quoted_pattern_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.md").write_text("nothing relevant here\n", encoding="utf-8")
            (plan_root / "TASK-01-QuotedPlaceholder.md").write_text(
                "# Task: QuotedPlaceholder\n\n"
                "## Verification Commands\n\n"
                "> [!verify] Before / After Commands\n"
                "> **Before:** *(runner)*\n"
                "> ```bash\n"
                "> wc -l target.md\n"
                "> ```\n"
                "> **After:** *(runner)*\n"
                "> ```bash\n"
                "> grep -c '{ABBREV}_S{NN}_BASE' target.md   # expect >=1\n"
                "> ```\n",
                encoding="utf-8",
            )
            commands = extract_commands(plan_root)
            findings = lint_plan(plan_root)
        after_gates = [c for c in commands if c.command.startswith("grep")]
        self.assertEqual(len(after_gates), 1)
        self.assertTrue(after_gates[0].is_placeholder)
        self.assertEqual(findings, [])


class TestShellTextIsNoSlot(unittest.TestCase):
    """Shell text that can run as typed holds no template slot, although it
    holds braces or angle brackets. A real slot of each form stays one."""

    def test_shell_text_holds_no_slot(self):
        for command in (
            "awk '{print $1}' a.txt",
            "awk '/x/{n++} END{print n+0}' a.py",
            "python -c \"print({'a': 1})\"",
            "sort <in.txt >out.txt",
            "jq '{a: .b}' f.json",
            "xargs -I{} echo {}",
            "git rev-parse HEAD^{commit}",
            "awk 'NR==1{print} /x/{exit 1}' a.txt",
            'python -c "print({a for a, b in rows})"',
            "wc -l <a.md 2>err.txt",
            "git log @{u}..HEAD",
            "awk '{ n++ } END { print n }' a.txt",
            "awk '{max=NR}' a.txt",
            "awk '{s=0; n=0}' a.txt",
            "awk '{s+=n}' a.txt",
            "awk '{seen[x]++}' a.txt",
            "awk '{if (NR==1) next}' a.txt",
            "awk 'END{for (s in seen) printf s}' a.txt",
            "awk '{gsub(/a/,\"b\"); print}' a.txt",
            "awk '{print \"a b\" n}' a.txt",
            "jq '{a: .b | length}' f.json",
            "jq '{role: \"user\"}' f.json",
            r'python -c "print({\"a\": 1})"',
            'python -c "print({f(a, b) for a, b in rows})"',
            r"grep '\{path\}' a.txt",
            r"grep -E '\{\w+\}' a.txt",
            "echo {1..5}",
            "Get-ChildItem | Where-Object { $_.Name -match $x }",
            "jq '{a: 1, b: .c}' f.json",
            'python -c "print({k: v for k, v in rows})"',
            "parallel echo {.} {/} {//} {/.}",
            "{ ls a; ls b; } | wc -l",
            "sort <in >out",
            "sort <in.txt > out.txt",
            "sort <in.txt >>out.txt",
            'sort <in.txt >"$out"',
            "wc -l <a.md 2>&1",
            "wc -l <a.md 2>/dev/null",
            "wc -l <a.md 2>/tmp/err.txt",
            "find src -name '*.md' -exec wc -l {} +",
            "python -c \"print({'a': x if x else 0})\"",
            r"grep -oE '\{[^}]+\}' a.txt",
            "wc -l <a.md 2> err.txt",
        ):
            with self.subTest(command=command):
                self.assertFalse(_holds_slot(command))

    def test_a_slot_of_each_form_is_still_a_slot(self):
        for command in (
            "cat {path}",
            "grep <pattern> a.txt",
            "grep '{path}' a.txt",
            "grep '<pattern>' a.txt",
            "grep '^{line}$' a.txt",
            "wc -l {run:task_file}",
            "wc -l {this session's paths}",
            "wc -l {9 files}",
            "wc -l {files...}",
            "wc -l {...}",
            "ls Session-{NN+1}",
            r"grep '{PASS \| FAIL}' a.txt",
            "wc -l <the paths of step 1>",
            "awk '{print $1}' {path}",
            "wc -l {…}",
            "cat {names[XX]}",
            "cat {names[XX][YY]}",
            "cat {/abs/path}",
            "cat {~/notes}",
            "cat {*.md}",
            "cat {.claude path}",
            "cat {§3 path}",
            "cat { path }",
            "cat {path: the key file}",
            "cat {print the path}",
            "wc -l {the file for x in y}",
            "cat <plan file >",
            "cat <path >",
            "cat <docs/file 2>",
            "cat <step 2>/x.md",
            "cat <Session 1>.md",
            "cat {names[XX].path}",
            "cat {task.files[0]}",
            "cat {file [optional]}",
            "cat {path or file; one}",
            "cat {the $HOME path}",
            "cat {(optional) path}",
            "cat {the item's `x` rows}",
            "cat {--flag}",
            "cat {@file}",
            r"cat {C:\path}",
            "cat {file=path}",
            "cat {files for step in plan}",
            "cat {path: .claude file}",
            "cat {print task-file path}",
            "cat {exit code}",
            "ls Session-{next}/a.md",
            "wc -l {exit}",
            "cat {print path}",
            "cat {}",
            "cat {???}",
            "ls Session-{NN=01}",
            "cat {step: 3}",
            "cat {path: \"the key file\"}",
            "cat {this one; that one;}",
            "cat {path $1}",
            "cat {C:\\dir\\}",
            "cat <docs/Session 1>/x.md",
            "grep '{print the path}' a.txt",
            "grep '{path: the key file}' a.txt",
            "grep '{the file for x in y}' a.txt",
            "grep '{a limit of $20}' a.txt",
            "grep '{if (the file exists) use path=x}' a.txt",
            "grep '{total += the count}' a.txt",
            "grep '{\"path\": the key file}' a.txt",
            "grep '{a: 1, b: the path}' a.txt",
            "grep '{\"the plan file\"}' a.txt",
            "grep '{exit code}' a.txt",
        ):
            with self.subTest(command=command):
                self.assertTrue(_holds_slot(command))

    def test_a_slot_inside_shell_text_is_still_a_slot(self):
        for command in (
            "{ git -C <repo> diff --name-only <base-sha> -- <paths>; git status; } | sort -u | wc -l",
            "awk '{print $<column>}' a.txt",
            "jq '{a: <expr>}' f.json",
            "wc -l <{path}/a.md 2>err.txt",
        ):
            with self.subTest(command=command):
                self.assertTrue(_holds_slot(command))


class TestPluginRootGateIsLinted(unittest.TestCase):
    """A gate that keeps the literal ``{plugin_root}`` token is resolved
    against the linter's own plugin root, so it stays in the coverage
    denominator and in front of the static checks. Every other template slot
    still marks the gate as a placeholder."""

    L1 = 'python -B "{plugin_root}/scripts/measure_files.py" out.md   # expect OK'
    L2 = "python -B --version   # expect OK"

    def _run(self, gate_line):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            _write_task(plan_root, [gate_line])
            findings, context = _lint(plan_root, execute=False)
        return findings, context

    def test_plugin_root_gate_counts_and_meets_check2_like_its_plain_twin(self):
        findings, context = self._run(self.L1)
        twin_findings, twin_context = self._run(self.L2)
        self.assertEqual(gate_counts(context)[0], 1)
        self.assertEqual(gate_counts(twin_context)[0], 1)
        self.assertEqual(_severities_for_check(findings, 2), ["WARNING"])
        self.assertEqual(_checks_present(findings), _checks_present(twin_findings))

    def test_plugin_root_gate_is_resolved_and_raw_keeps_the_token(self):
        _, context = self._run(self.L1)
        gates = [c for c in context.commands if c.is_gate]
        self.assertEqual(len(gates), 1)
        self.assertFalse(gates[0].is_placeholder)
        self.assertIn(_PLUGIN_ROOT, gates[0].command)
        self.assertNotIn("{plugin_root}", gates[0].command)
        self.assertIn("{plugin_root}", gates[0].raw)

    def test_unknown_placeholder_is_still_skipped(self):
        findings, context = self._run("grep -c '{ABBREV}_BASE' out.md   # expect 1")
        self.assertEqual(gate_counts(context)[0], 0)
        self.assertEqual(findings, [])

    def test_plugin_root_beside_an_unknown_placeholder_stays_a_placeholder(self):
        findings, context = self._run(
            'grep -c \'{ABBREV}\' "{plugin_root}/scripts/out.md"   # expect 1'
        )
        self.assertEqual(gate_counts(context)[0], 0)
        self.assertEqual(findings, [])


class TestCountLineAndOccurrenceTotalsRegex(unittest.TestCase):
    """`_count_line_and_occurrence_totals` must evaluate a grep pattern as
    the regex grep actually runs, not as a literal substring -- a pattern
    carrying an escaped metacharacter (an escaped literal dot, the normal
    way to match a `.` in a file name) is exactly the case a literal search
    gets wrong."""

    def test_escaped_dot_pattern_matches_as_a_literal_dot_not_a_raw_backslash(self):
        result = _count_line_and_occurrence_totals(
            r"task-file\.md", "See task-file.md and other-file.md here."
        )
        self.assertEqual(result, (1, 1))

    def test_escaped_dot_pattern_counts_lines_and_occurrences_across_two_lines(self):
        text = (
            "task-file.md is named on this line.\n"
            "no match on this line.\n"
            "task-file.md is named again on this line.\n"
        )
        result = _count_line_and_occurrence_totals(r"task-file\.md", text)
        self.assertEqual(result, (2, 2))


class TestCheck3AbsorptionFiresOnEscapedMetacharacterPattern(unittest.TestCase):
    """Check 3's absorption sub-check must fire on a grep pattern using an
    escaped metacharacter, which the old literal-substring implementation
    could never match at all -- silently suppressing the finding."""

    def test_absorption_branch_fires_error_on_escaped_dot_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "counts.md").write_text(
                "foo.bar and foo.bar together.\n"
                "just foo.bar alone here.\n"
                "nothing on this line.\n",
                encoding="utf-8",
            )
            (plan_root / "TASK-01-EscapedMetacharAbsorption.md").write_text(
                "# Task: EscapedMetacharAbsorption\n\n"
                "## Verification Commands\n\n"
                "> [!verify] Before / After Commands\n"
                "> **Before:** *(runner)*\n"
                "> ```bash\n"
                "> wc -l counts.md\n"
                "> ```\n"
                "> **After:** *(runner)*\n"
                "> ```bash\n"
                "> grep -c 'foo\\.bar' counts.md   # expect 3\n"
                "> # pre-edit: 0; control (pattern='just'): 1 → expect 3\n"
                "> ```\n",
                encoding="utf-8",
            )
            findings = lint_plan(plan_root, execute=False)
        self.assertEqual(_checks_present(findings), [3])
        self.assertEqual(_severities_for_check(findings, 3), ["ERROR"])


def _write_task(plan_root, fence_lines):
    """Write one task file whose After block holds ``fence_lines``."""
    body = "".join(f"> {line}\n" for line in fence_lines)
    (plan_root / "TASK-01-Fixture.md").write_text(
        "# Task: Fixture\n\n"
        "## Verification Commands\n\n"
        "> [!verify] Before / After Commands\n"
        "> **After:** *(runner)*\n"
        "> ```bash\n" + body + "> ```\n",
        encoding="utf-8",
    )


class TestCheck6StatedExpectation(unittest.TestCase):
    """Check 6 reads the gate's stated expectation and the target's own
    vocabulary. A non-zero expectation means the token is meant to be present,
    and a token confined to table data rows and prose is not the report's own
    legend, header or heading vocabulary. Both stay silent even when the target
    carries a "**Verdict:**" marker, so the marker cannot be what decides."""

    _LEGEND_REPORT = (
        "# Verification Report\n\n"
        "**Legend:** `PASS` = criterion met; `FAIL` = criterion not met.\n\n"
        "| # | Criterion | PASS / FAIL |\n"
        "|---|-----------|-------------|\n"
        "| 1 | Legend block present | PASS |\n\n"
        "**Verdict:** PASS\n"
    )

    _DATA_ROW_REPORT = (
        "# Verification Report\n\n"
        "| # | Criterion | Result |\n"
        "|---|-----------|--------|\n"
        "| 1 | Widget BROKEN case | PASS |\n\n"
        "Residual: the BROKEN widget was repaired.\n\n"
        "**Verdict:** PASS\n"
    )

    def _lint_gate(self, report_text, gate_line, annotation=None):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "report.md").write_text(report_text, encoding="utf-8")
            fence = [gate_line]
            if annotation is not None:
                fence.append(annotation)
            _write_task(plan_root, fence)
            return lint_plan(plan_root, execute=False)

    def test_silent_when_expectation_is_nonzero(self):
        findings = self._lint_gate(
            self._LEGEND_REPORT,
            "grep -c 'FAIL' report.md   # expect >=1",
            annotation="# pre-edit: 1",
        )
        self.assertNotIn(6, _checks_present(findings))

    def test_silent_when_token_only_in_data_rows_and_prose(self):
        findings = self._lint_gate(
            self._DATA_ROW_REPORT,
            "grep -c 'BROKEN' report.md   # expect 0",
            annotation="# pre-edit: 2 → expect 0",
        )
        self.assertNotIn(6, _checks_present(findings))

    def test_ignore_case_flag_matches_the_legend_token(self):
        gate = "grep -ci 'fail' report.md   # expect 0"
        findings = self._lint_gate(self._LEGEND_REPORT, gate, annotation="# pre-edit: 2 → expect 0")
        self.assertEqual(_checks_present(findings), [6])
        # Without -i the lowercase token is not on any line, so Check 6 is silent.
        findings = self._lint_gate(
            self._LEGEND_REPORT,
            "grep -c 'fail' report.md   # expect 0",
            annotation="# pre-edit: 0 → expect 0",
        )
        self.assertNotIn(6, _checks_present(findings))


class TestCheck3FixedStringGrep(unittest.TestCase):
    """Under ``grep -F`` / ``--fixed-strings`` the pattern is a literal, so a
    parenthesis in it is not a BRE grouping hazard and Check 3 must stay
    silent. Without -E or -F the same pattern is still an ERROR."""

    def _lint_gate(self, gate_line, target_text="foo(bar)\n", annotation=None):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.txt").write_text(target_text, encoding="utf-8")
            fence = [gate_line]
            if annotation is not None:
                fence.append(annotation)
            _write_task(plan_root, fence)
            return lint_plan(plan_root, execute=False)

    def test_short_fixed_flag_is_not_flagged(self):
        for gate in (
            "grep -cF 'foo(bar)' target.txt   # expect 1",
            "grep -Fc 'foo(bar)' target.txt   # expect 1",
            "grep -F -c 'foo(bar)' target.txt   # expect 1",
        ):
            with self.subTest(gate=gate):
                findings = self._lint_gate(gate, annotation="# pre-edit (2026-10-07): 0; control (pattern='foo(bar)'): 1")
                self.assertEqual(findings, [])

    def test_long_fixed_strings_flag_is_not_flagged(self):
        findings = self._lint_gate(
            "grep -c --fixed-strings 'foo(bar)' target.txt   # expect 1",
            annotation="# pre-edit: 0; control (pattern='foo(bar)'): 1",
        )
        self.assertEqual(findings, [])

    def test_parenthesis_without_extended_or_fixed_flag_is_still_an_error(self):
        findings = self._lint_gate(
            "grep -c 'foo(bar)' target.txt   # expect 1",
            annotation="# pre-edit: 0; control (pattern='foo(bar)'): 1",
        )
        self.assertEqual(_checks_present(findings), [3])
        self.assertEqual(_severities_for_check(findings, 3), ["ERROR"])

    def test_fixed_flag_helper_reads_only_option_letters(self):
        has_fixed = lint_module._has_fixed_flag
        self.assertTrue(has_fixed(["grep", "-cF", "x", "target.txt"]))
        self.assertTrue(has_fixed(["grep", "-Fn", "x", "target.txt"]))
        self.assertTrue(has_fixed(["grep", "--fixed-strings", "x", "target.txt"]))
        # -e takes the rest of its token as the pattern, so that F is data.
        self.assertFalse(has_fixed(["grep", "-ceFoo", "target.txt"]))
        # Nothing after -- is an option.
        self.assertFalse(has_fixed(["grep", "-c", "--", "-F", "target.txt"]))
        # Lowercase -f reads patterns from a file; it is not -F.
        self.assertFalse(has_fixed(["grep", "-cf", "patterns.txt", "target.txt"]))
        self.assertFalse(has_fixed(["grep", "-c", "x", "target.txt"]))

    def test_flag_helpers_read_rg_by_its_own_option_table(self):
        # rg takes an argument for letters that are plain flags in grep, or no
        # option there at all, so the rest of such a token is data.
        for letter in "gtTrjME":
            with self.subTest(letter=letter):
                argv = ["rg", f"-{letter}FPi", "x", "target.txt"]
                self.assertFalse(lint_module._has_fixed_flag(argv))
                self.assertFalse(lint_module._has_perl_flag(argv))
                self.assertFalse(lint_module._has_ignore_case_flag(argv))
        # In grep, E is a flag, and the letters after it are flags too.
        self.assertTrue(lint_module._has_fixed_flag(["grep", "-EF", "x", "target.txt"]))
        self.assertTrue(lint_module._has_fixed_flag(["rg", "-cF", "x", "target.txt"]))

    def test_absorption_branch_counts_a_fixed_pattern_as_a_literal(self):
        # Literal 'a.b': two occurrences on the first line, one on the
        # second, none in "xayb". Lines = 2, occurrences = 3, so a stated
        # count of 3 was measured as occurrences. Read as a BRE, '.' would
        # also match "ayb" and the totals would be (3, 4).
        text = "a.b and a.b\nonly a.b here\nxayb\n"
        findings = self._lint_gate(
            "grep -cF 'a.b' target.txt   # expect 3",
            target_text=text,
            annotation="# pre-edit: 0; control (pattern='xayb'): 1",
        )
        self.assertEqual(_checks_present(findings), [3])
        self.assertEqual(_severities_for_check(findings, 3), ["ERROR"])

    def test_totals_helper_treats_fixed_pattern_as_a_literal(self):
        text = "a.b and a.b\nonly a.b here\nxayb\n"
        self.assertEqual(_count_line_and_occurrence_totals("a.b", text, fixed=True), (2, 3))
        self.assertEqual(_count_line_and_occurrence_totals("a.b", text), (3, 4))
        self.assertEqual(_count_line_and_occurrence_totals("foo(bar)", "foo(bar)\n", fixed=True), (1, 1))


class TestStatesExpectationReadsEveryWordedNote(unittest.TestCase):
    """A negated or qualified worded note (``expect non-empty``) states an
    expectation, so Check 2 still reads its gate. It is no absence gate: the
    narrow empty reader that ``_is_absence_gate`` uses rejects it."""

    NEGATED = (
        "# expect non-empty",
        "# expect: not empty",
        "# MUST print nothing else",
        "# expect nothing but known.py",
        "# MUST NOT be empty",
        "# expect not-empty",
        "# MUST never be empty",
        "# expect it not to print nothing",
    )
    EMPTY = (
        "# MUST be empty",
        "# MUST print nothing",
        "# expect No files found",
        "# expect no output",
        "# expect: zero lines",
    )

    def test_plain_empty_forms_are_absence_gates(self):
        for note in self.EMPTY:
            with self.subTest(note=note):
                self.assertTrue(lint_module._is_absence_gate(note))

    def test_negated_wording_states_an_expectation(self):
        for note in self.NEGATED:
            with self.subTest(note=note):
                self.assertTrue(lint_module._states_expectation(note))
                self.assertFalse(lint_module._is_absence_gate(note))

    def test_plain_empty_wording_states_an_expectation(self):
        self.assertTrue(lint_module._states_expectation("# expect empty"))
        self.assertTrue(lint_module._is_absence_gate("# expect empty"))

    def test_no_wording_states_nothing(self):
        self.assertFalse(lint_module._states_expectation("# the diff of the edited file"))


class TestCheck2PreEditSpellings(unittest.TestCase):
    """Check 2 accepts ``pre-edit:`` and ``pre-edit (<note>):``, and its
    warning names the canonical ``pre-edit: {value}`` spelling."""

    def _check2(self, annotation):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.txt").write_text("foo\n", encoding="utf-8")
            fence = ["grep -c 'foo' target.txt   # expect 2"]
            if annotation is not None:
                fence.append(annotation)
            _write_task(plan_root, fence)
            findings = lint_plan(plan_root, execute=False)
        return [f for f in findings if f["check"] == 2]

    def test_dated_pre_edit_annotation_is_accepted(self):
        self.assertEqual(self._check2("# pre-edit (2026-10-07): 0; control (pattern='foo'): 1"), [])

    def test_plain_pre_edit_annotation_is_still_accepted(self):
        self.assertEqual(self._check2("# pre-edit: 0; control (pattern='foo'): 1"), [])

    def test_missing_annotation_still_warns_and_names_the_canonical_spelling(self):
        findings = self._check2(None)
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])
        self.assertIn("pre-edit: {value}", findings[0]["message"])

    def test_pre_edit_without_a_colon_is_not_accepted(self):
        self.assertEqual(len(self._check2("# pre-edit (2026-10-07) 0")), 1)

    def test_parenthesised_note_must_close_before_the_colon(self):
        self.assertEqual(len(self._check2("# pre-edit (2026-10-07: 0")), 1)

    def test_deferral_in_place_of_a_value_warns(self):
        findings = self._check2("# pre-edit: measure at execution")
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])
        self.assertIn("defers its pre-edit", findings[0]["message"])

    def test_other_deferral_phrases_warn(self):
        for phrase in ("TBD", "at run time", "to be measured", "Measured at execution"):
            with self.subTest(phrase=phrase):
                findings = self._check2(f"# pre-edit: {phrase} -> expect 2")
                self.assertEqual(len(findings), 1)
                self.assertIn("defers its pre-edit", findings[0]["message"])

    def test_deferral_after_a_shape_note_still_warns(self):
        self.assertEqual(len(self._check2("# pre-edit (matching lines): TBD")), 1)

    def test_numeric_value_with_a_shape_note_is_silent(self):
        self.assertEqual(self._check2("# pre-edit (matching lines): 0; control (pattern='foo'): 1 -> expect 2"), [])

    def test_a_value_that_merely_mentions_execution_is_silent(self):
        self.assertEqual(self._check2("# pre-edit: 0 (measured before execution); control (pattern='foo'): 1 -> expect 2"), [])

    def _check_for_fence_line(self, fence_line, check, execute=False):
        """Lint a task whose After block is the one ``fence_line``, no annotation line."""
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.txt").write_text("foo\n", encoding="utf-8")
            _write_task(plan_root, [fence_line])
            findings = lint_plan(plan_root, execute=execute)
        return [f for f in findings if f["check"] == check]

    def test_trailing_comment_pre_edit_is_accepted(self):
        findings = self._check_for_fence_line(
            "grep -c 'foo' target.txt   # expect 2  pre-edit: 0; control (pattern='foo'): 1", 2
        )
        self.assertEqual(findings, [])

    def test_trailing_comment_deferral_warns(self):
        findings = self._check_for_fence_line("grep -c 'foo' target.txt   # expect 2  pre-edit: TBD", 2)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["severity"], "WARNING")
        self.assertIn("defers its pre-edit", findings[0]["message"])

    def test_missing_annotation_message_names_the_trailing_comment(self):
        findings = self._check2(None)
        self.assertEqual(len(findings), 1)
        self.assertIn("trailing comment", findings[0]["message"])
        self.assertIn("pre-edit: {value}", findings[0]["message"])

    def test_trailing_invariant_note_is_exempt_from_check_1(self):
        # The measured count is 1 and the stated expectation is 1, so Check 1
        # flags the gate as vacuous unless the invariant token exempts it.
        exempt = self._check_for_fence_line(
            "grep -c 'foo' target.txt   # invariant: pre-edit: 1 -> expect 1", 1, execute=True
        )
        self.assertEqual(exempt, [])
        # Control: the same gate without the invariant token is flagged, so the
        # empty result above comes from the exemption and not from a blind check.
        flagged = self._check_for_fence_line(
            "grep -c 'foo' target.txt   # pre-edit: 1 -> expect 1", 1, execute=True
        )
        self.assertEqual(len(flagged), 1)


class TestCheck1InvariantMarker(unittest.TestCase):
    """One ``invariant:`` marker, in any letter case, above, trailing or below its
    command. A near-miss spelling draws WARNING, and an unlabelled gate ERROR."""

    # Each gate reads 1 before any edit and states 1, so only a marker exempts it.
    GATE = "grep -c 'foo' target.txt   # pre-edit: 1 -> expect 1"
    BARE = "grep -c 'foo' target.txt"
    BELOW = "# pre-edit: 1 -> expect 1"

    def _lint(self, fence_lines, label="**After:** *(runner)*", section="## Verification Commands"):
        body = "".join(f"> {line}\n" for line in fence_lines)
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.txt").write_text("foo\n", encoding="utf-8")
            (plan_root / "TASK-01-Fixture.md").write_text(
                f"# Task: Fixture\n\n{section}\n\n"
                "> [!verify] Before / After Commands\n"
                f"> {label}\n> ```bash\n{body}> ```\n",
                encoding="utf-8",
            )
            findings = lint_plan(plan_root, execute=True)
        return [(f["line"], f["severity"]) for f in findings if f["check"] == 1]

    def test_the_marker_matches_in_any_position_and_letter_case(self):
        for name, lines in (
            ("trailing", [self.GATE + " Invariant: 1"]),
            ("below", [self.BARE, "# INVARIANT: 1", self.BELOW]),
            ("first line of the fence", ["# Invariant: 1", self.GATE]),
            ("above, with the annotation below", ["# invariant: 1", self.BARE, self.BELOW]),
            ("bold", ["# **Invariant:** 1", self.GATE]),
            ("below a gate with prose beside it", [self.BARE + "   # rows", "# invariant: 1 rows"]),
        ):
            with self.subTest(position=name):
                self.assertEqual(self._lint(lines), [])

    def test_a_near_miss_label_draws_warning(self):
        for name, lines, label in (
            ("comma", [self.GATE + "; invariant, keep it"], "**After:**"),
            ("words", [self.BARE, "# pre-edit: 1 -> expect 1 (preservation invariant)"], "**After:**"),
            ("block label", [self.GATE], "**After (invariant):**"),
        ):
            with self.subTest(spelling=name):
                self.assertEqual([severity for _, severity in self._lint(lines, label=label)], ["WARNING"])

    def test_an_unlabelled_gate_draws_error(self):
        for name, lines, label in (
            ("no label", [self.GATE], "**After:**"),
            ("another word ending in invariant", [self.GATE + " no_invariant: 1"], "**After:**"),
            ("prose after the block label", [self.GATE], "**After:** read the invariant list"),
        ):
            with self.subTest(case=name):
                self.assertEqual([severity for _, severity in self._lint(lines, label=label)], ["ERROR"])

    def test_both_messages_name_the_marker_and_its_section(self):
        for name, lines in (("error", [self.GATE]), ("warning", [self.GATE + " invariant, 1"])):
            with self.subTest(severity=name):
                with tempfile.TemporaryDirectory() as tmp:
                    plan_root = Path(tmp)
                    (plan_root / "target.txt").write_text("foo\n", encoding="utf-8")
                    _write_task(plan_root, lines)
                    (finding,) = [f for f in lint_plan(plan_root, execute=True) if f["check"] == 1]
                self.assertIn("'invariant:", finding["message"])
                self.assertIn("gate-pre-edit-baseline.md section 10.3", finding["message"])

    def test_a_marker_after_an_annotated_gate_labels_the_gate_below(self):
        # Line 8 is gate A. It keeps its own annotation, so the marker is B's.
        for name, first in (
            ("trailing", [self.GATE]),
            ("below", [self.BARE, self.BELOW]),
        ):
            with self.subTest(annotation=name):
                self.assertEqual(
                    self._lint(first + ["# invariant: 1", self.GATE]), [(8, "ERROR")]
                )

    def test_a_marker_below_an_unannotated_gate_annotates_that_gate(self):
        lines = ["grep -c 'foo' target.txt", "# invariant: 1", self.GATE]
        self.assertEqual(self._lint(lines), [(10, "ERROR")])

    def test_a_held_marker_does_not_leave_its_fence(self):
        lines = [self.GATE, "# invariant: 1", "```", "", "**After:**", "```bash", self.GATE]
        self.assertEqual(self._lint(lines), [(14, "ERROR")])

    def test_a_marker_with_no_command_below_marks_the_command_above(self):
        self.assertEqual(self._lint([self.GATE, "# invariant: 1"]), [])

    def _annotations(self, fence_lines):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            _write_task(plan_root, fence_lines)
            return [command.annotation for command in extract_commands(plan_root)]

    def test_a_trailing_worded_expectation_or_baseline_is_the_commands_own_annotation(self):
        for trailing in ("# expect empty", "# MUST print nothing", "# baseline: 3"):
            with self.subTest(trailing=trailing):
                lines = [f"grep 'x' target.txt   {trailing}", "# invariant: 3", self.GATE]
                self.assertEqual(self._annotations(lines), ["", "# invariant: 3"])

    def test_the_comment_lines_under_a_held_marker_go_with_it(self):
        lines = [self.GATE, "# invariant: 3", "# pre-edit: 3 -> expect 3", self.BARE]
        self.assertEqual(self._annotations(lines), ["", "# invariant: 3 # pre-edit: 3 -> expect 3"])

    def test_a_marker_under_a_prose_comment_stays_with_that_command(self):
        lines = [self.BARE, "# counts the rows", "# invariant: 1", self.GATE]
        self.assertEqual(self._lint(lines), [(11, "ERROR")])
        self.assertEqual(self._annotations(lines), ["# counts the rows # invariant: 1", ""])

    def test_any_stated_expectation_is_the_commands_own_annotation(self):
        for trailing in ("# expect: pass", "# expect: all pass", "# MUST exit 0"):
            with self.subTest(trailing=trailing):
                lines = [f"ruff check target.txt   {trailing}", "# invariant: 3", self.GATE]
                self.assertEqual(self._annotations(lines), ["", "# invariant: 3"])

    def test_a_later_comment_line_that_carries_the_marker_stays_with_its_command(self):
        lines = [self.BARE, "# counts the rows", "# pre-edit: 1 -> invariant: 1"]
        self.assertEqual(self._lint(lines), [])

    def test_a_held_marker_survives_a_prose_line_of_an_exit_criteria_fence(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "TASK-01-Fixture.md").write_text(
                "# Task: Fixture\n\n## Exit Criteria\n\n```bash\n"
                "grep -c 'a' target.txt   # expect 1\n# invariant: 1\n"
                "- the report is written\n```\n",
                encoding="utf-8",
            )
            commands = extract_commands(plan_root)
        self.assertEqual([command.annotation for command in commands], ["# invariant: 1"])

    def test_the_value_after_a_bold_marker_is_read(self):
        self.assertEqual(lint_module._stated_invariant("# **Invariant:** 99"), 99)

    def test_an_exit_criterion_marker_is_read(self):
        commands = []
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "TASK-01-Fixture.md").write_text(
                "# Task: Fixture\n\n## Exit Criteria\n\n```bash\n"
                "grep -c 'a' target.txt\n# Invariant: the three rows\n"
                "# invariant: 2\ngrep -c 'b' target.txt\n```\n",
                encoding="utf-8",
            )
            commands = extract_commands(plan_root)
        self.assertEqual(
            [c.annotation for c in commands], ["# Invariant: the three rows", "# invariant: 2"]
        )


class TestMultiLineQuotedCommand(unittest.TestCase):
    """A quoted argument that spans lines is one command, not one per line."""

    SCRIPT = (
        'python -c "',
        "import sys",
        "print(sys.argv)\"",
        "# pre-edit: error -> expect: ok",
    )

    def test_script_body_is_one_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            _write_task(plan_root, self.SCRIPT)
            commands = extract_commands(plan_root)
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0].command, 'python -c "\nimport sys\nprint(sys.argv)"')
        self.assertEqual(commands[0].line, 8)
        self.assertEqual(commands[0].annotation, "# pre-edit: error -> expect: ok")

    def test_refusal_names_the_executable_not_an_unterminated_quote(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            _write_task(plan_root, self.SCRIPT)
            findings = lint_plan(plan_root)
        refusals = [f for f in findings if f["check"] is None]
        self.assertEqual(len(refusals), 1)
        self.assertIn("is not on the read-only allowlist", refusals[0]["message"])
        self.assertNotIn("unterminated", refusals[0]["message"])

    def test_stray_quote_does_not_swallow_the_gates_after_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.md").write_text("X\n", encoding="utf-8")
            _write_task(
                plan_root,
                [
                    "echo don't",
                    "grep -c 'X' target.md   # expect >=1",
                ],
            )
            commands = extract_commands(plan_root)
        self.assertEqual(
            [c.command for c in commands],
            ["echo don't", "grep -c 'X' target.md"],
        )


class TestCoverageLine(unittest.TestCase):
    """The first stdout line states how many gates ran, so a report made only
    of refusals cannot read as a quiet scan."""

    def _coverage(self, fence_lines, execute=True):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.md").write_text("X\n", encoding="utf-8")
            _write_task(plan_root, fence_lines)
            _, context = _lint(plan_root, execute)
            return coverage_line(context)

    def test_all_refused_reads_not_checked(self):
        line = self._coverage(
            [
                "curl -s http://example.invalid   # expect: empty",
                "python -c \"print(1)\"   # expect: 1",
            ]
        )
        self.assertTrue(line.startswith("Coverage: NOT CHECKED -- 0 of 2 gates ran"), line)

    def test_mixed_tree_reports_the_split(self):
        line = self._coverage(
            [
                "grep -c 'X' target.md   # expect >=1",
                "curl -s http://example.invalid   # expect: empty",
            ]
        )
        self.assertEqual(line, "Coverage: checked 1 of 2 gates; 1 refused.")

    def test_no_gates_is_not_flagged_as_unchecked(self):
        line = self._coverage(["grep -c 'X' target.md"])
        self.assertEqual(line, "Coverage: checked 0 of 0 gates; 0 refused.")

    def test_execution_disabled_says_so(self):
        line = self._coverage(["grep -c 'X' target.md   # expect >=1"], execute=False)
        self.assertEqual(line, "Coverage: execution disabled; 1 gates not run.")


class TestPlaceholderGateCount(unittest.TestCase):
    """A gate that holds an authoring slot is never run and is in no other
    count, so the coverage line ends with the number of those gates."""

    RUNNABLE = "grep -c 'X' target.md   # expect >=1"
    REFUSED = "curl -s http://example.invalid   # expect: empty"
    PLACEHOLDER = "grep -c x <scratchpad>/notes.md   # expect 1"
    SUFFIX = "; 1 placeholder gates not run."

    def _lint_fence(self, fence_lines, execute=True):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.md").write_text("X\n", encoding="utf-8")
            _write_task(plan_root, fence_lines)
            findings, context = _lint(plan_root, execute)
            return findings, context, coverage_line(context)

    def test_each_form_of_the_line_ends_with_the_count(self):
        cases = (
            ([self.RUNNABLE, self.PLACEHOLDER], True, "Coverage: checked 1 of 1 gates; 0 refused"),
            ([self.PLACEHOLDER], True, "Coverage: checked 0 of 0 gates; 0 refused"),
            (
                [self.REFUSED, self.PLACEHOLDER],
                True,
                (
                    "Coverage: NOT CHECKED -- 0 of 1 gates ran; 1 refused. "
                    "Derive the verification gates by hand"
                ),
            ),
            ([self.RUNNABLE, self.PLACEHOLDER], False, "Coverage: execution disabled; 1 gates not run"),
        )
        for fence_lines, execute, head in cases:
            with self.subTest(head=head):
                _, _, line = self._lint_fence(fence_lines, execute)
                self.assertEqual(line, head + self.SUFFIX)

    def test_count_covers_every_placeholder_gate(self):
        _, _, line = self._lint_fence(
            [self.PLACEHOLDER, "grep -c x {SRV}/parse.py   # expect 1"]
        )
        self.assertTrue(line.endswith("; 2 placeholder gates not run."), line)

    def test_placeholder_command_without_an_expectation_is_not_counted(self):
        _, _, line = self._lint_fence(["grep -c x <scratchpad>/notes.md"])
        self.assertEqual(line, "Coverage: checked 0 of 0 gates; 0 refused.")

    def test_placeholder_gates_alone_do_not_count_as_unchecked(self):
        _, context, _ = self._lint_fence([self.PLACEHOLDER])
        self.assertFalse(lint_module.none_ran(context))

    def _stdout(self, fence_lines, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.md").write_text("X\n", encoding="utf-8")
            _write_task(plan_root, fence_lines)
            result = subprocess.run(
                [sys.executable, "-B", lint_module.__file__, str(plan_root), *extra],
                capture_output=True,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                check=False,
            )
        return result.returncode, result.stdout.decode("utf-8").splitlines()

    def test_cli_names_each_placeholder_gate(self):
        cases = (
            ([self.PLACEHOLDER], (), "No findings."),
            ([self.RUNNABLE, self.PLACEHOLDER], ("--no-execute",), "Findings by check:"),
            ([self.REFUSED, self.PLACEHOLDER], (), "[UNCERTAIN] Refusal"),
        )
        for fence_lines, extra, earlier in cases:
            with self.subTest(earlier=earlier, extra=extra):
                _, lines = self._stdout(fence_lines, *extra)
                self.assertRegex(lines[-2], r"^\[NOT RUN\] Placeholder gate: .+\.md:\d+$")
                self.assertEqual(lines[-1], "    grep -c x <scratchpad>/notes.md")
                self.assertIn(earlier, "\n".join(lines[:-2]))

    def test_cli_prints_one_entry_for_each_placeholder_gate(self):
        _, lines = self._stdout([self.PLACEHOLDER, "grep -c x {SRV}/parse.py   # expect 1"])
        entries = [number for number, line in enumerate(lines) if line.startswith("[NOT RUN]")]
        self.assertEqual(len(entries), 2, lines)
        self.assertEqual(
            [lines[number] for number in entries],
            [
                "[NOT RUN] Placeholder gate: TASK-01-Fixture.md:8",
                "[NOT RUN] Placeholder gate: TASK-01-Fixture.md:9",
            ],
        )
        self.assertEqual(
            [lines[number + 1].strip() for number in entries],
            ["grep -c x <scratchpad>/notes.md", "grep -c x {SRV}/parse.py"],
        )

    def test_cli_prints_no_entry_without_a_placeholder_gate(self):
        _, lines = self._stdout([self.RUNNABLE])
        self.assertNotIn("[NOT RUN]", "\n".join(lines))

    def test_cli_entry_moves_no_exit_code(self):
        code, lines = self._stdout([self.PLACEHOLDER])
        self.assertIn("[NOT RUN]", "\n".join(lines))
        self.assertEqual(code, lint_module.EXIT_NO_FINDINGS)


class TestExitNotChecked(unittest.TestCase):
    """The CLI exit code separates a scan that decided nothing (4) from a scan
    with advisory findings (1). Every case runs the real CLI in a child process
    and reads its exit code, so the test sees what a caller sees."""

    REFUSED_GATE = "curl -s x   # expect: 1"
    # A piped gate is refused whole, yet Check 9 still reads its first stage.
    # The stage is `rg`, which keeps the carriage return on every host, so the
    # CLI child reads the same ERROR on Windows and elsewhere.
    PIPED_CRLF_GATE = "rg -c '^The exact required sentence\\.$' target.md | wc -l   # expect: 1"

    def _run_cli(self, plan_root, *extra):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        script = Path(lint_module.__file__)
        return subprocess.run(
            [sys.executable, "-B", str(script), str(plan_root), *extra],
            capture_output=True,
            env=env,
            check=False,
        )

    def _plan(self, tmp, fence_lines, target=b"X\n"):
        plan_root = Path(tmp)
        (plan_root / "target.md").write_bytes(target)
        _write_task(plan_root, fence_lines)
        return plan_root

    def test_constant_is_distinct_from_every_other_exit_code(self):
        codes = (
            lint_module.EXIT_NO_FINDINGS,
            lint_module.EXIT_ADVISORY_ONLY,
            lint_module.EXIT_ERROR_PRESENT,
            lint_module.EXIT_INTERNAL_ERROR,
        )
        self.assertEqual(lint_module.EXIT_NOT_CHECKED, 4)
        self.assertNotIn(lint_module.EXIT_NOT_CHECKED, codes)

    def test_all_refused_plan_exits_not_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_cli(self._plan(tmp, [self.REFUSED_GATE]))
        stdout = result.stdout.decode("utf-8")
        self.assertEqual(result.returncode, lint_module.EXIT_NOT_CHECKED, stdout)
        self.assertTrue(stdout.splitlines()[0].startswith("Coverage: NOT CHECKED"), stdout)

    def test_error_finding_with_all_gates_refused_still_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = self._plan(
                tmp,
                [self.PIPED_CRLF_GATE],
                target=b"# T\r\n\r\nThe exact required sentence.\r\n",
            )
            result = self._run_cli(plan_root)
        stdout = result.stdout.decode("utf-8")
        # Control: the plan really is all-refused and really carries an ERROR.
        self.assertTrue(stdout.splitlines()[0].startswith("Coverage: NOT CHECKED"), stdout)
        self.assertIn("[ERROR] Check 9", stdout)
        self.assertEqual(result.returncode, lint_module.EXIT_ERROR_PRESENT, stdout)

    def test_partly_run_plan_does_not_exit_not_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_cli(
                self._plan(tmp, ["grep -c 'Y' target.md   # expect >=1", self.REFUSED_GATE])
            )
        stdout = result.stdout.decode("utf-8")
        self.assertTrue(stdout.splitlines()[0].startswith("Coverage: checked 1 of 2"), stdout)
        self.assertNotIn("[ERROR]", stdout)
        self.assertEqual(result.returncode, lint_module.EXIT_ADVISORY_ONLY, stdout)

    def test_execution_off_does_not_exit_not_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_cli(self._plan(tmp, [self.REFUSED_GATE]), "--no-execute")
        stdout = result.stdout.decode("utf-8")
        self.assertTrue(stdout.splitlines()[0].startswith("Coverage: execution disabled"), stdout)
        self.assertNotEqual(result.returncode, lint_module.EXIT_NOT_CHECKED, stdout)

    def test_plan_without_gates_does_not_exit_not_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_cli(self._plan(tmp, ["grep -c 'X' target.md"]))
        stdout = result.stdout.decode("utf-8")
        self.assertTrue(stdout.splitlines()[0].startswith("Coverage: checked 0 of 0"), stdout)
        self.assertNotEqual(result.returncode, lint_module.EXIT_NOT_CHECKED, stdout)

    def test_line_and_code_read_one_helper(self):
        # The line starts NOT CHECKED exactly when none_ran is true.
        cases = (
            ([self.REFUSED_GATE], True),
            (["grep -c 'X' target.md   # expect >=1", self.REFUSED_GATE], False),
            (["grep -c 'X' target.md"], False),
        )
        for fence_lines, expected in cases:
            with self.subTest(fence_lines=fence_lines), tempfile.TemporaryDirectory() as tmp:
                _, context = _lint(self._plan(tmp, fence_lines), True)
                line = coverage_line(context)
                self.assertEqual(lint_module.none_ran(context), expected, line)
                self.assertEqual(line.startswith("Coverage: NOT CHECKED"), expected, line)

    def test_empty_plan_prints_dispatch_subjects_line_marked_nothing_examined(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.md").write_bytes(b"X\n")
            result = self._run_cli(plan_root, "--no-execute")
        stdout = result.stdout.decode("utf-8")
        lines = stdout.splitlines()
        self.assertTrue(lines[0].startswith("Coverage:"), stdout)
        self.assertTrue(lines[1].startswith("Dispatch subjects (Checks 42-47):"), stdout)
        self.assertIn("task_files=0", lines[1])
        self.assertTrue(lines[1].endswith("-- nothing examined"), stdout)

    def test_populated_plan_prints_dispatch_subjects_line_with_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            _write_task(plan_root, ["grep -c 'X' target.md"])
            result = self._run_cli(plan_root, "--no-execute")
        stdout = result.stdout.decode("utf-8")
        lines = stdout.splitlines()
        self.assertTrue(lines[0].startswith("Coverage:"), stdout)
        self.assertTrue(lines[1].startswith("Dispatch subjects (Checks 42-47):"), stdout)
        self.assertIn("task_files=1", lines[1])
        self.assertNotIn("nothing examined", lines[1])

    def test_findings_print_a_summary_by_check_as_the_third_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_cli(self._plan(tmp, ["grep -c 'X' target.md   # expect >=1"]), "--no-execute")
        stdout = result.stdout.decode("utf-8")
        lines = stdout.splitlines()
        self.assertTrue(lines[2].startswith("Findings by check: "), stdout)
        # A finding line opens with its severity and "Check N:", or "Refusal:". The summary
        # must count exactly those lines, and every one of them still prints.
        heads = [re.match(r"\[(ERROR|WARNING|UNCERTAIN)\] (?:Check (\d+)|Refusal):", line) for line in lines[3:]]
        printed = [match for match in heads if match]
        self.assertTrue(printed, stdout)
        counts: dict = {}
        for match in printed:
            key = (int(match.group(2)) if match.group(2) else None, match.group(1))
            counts[key] = counts.get(key, 0) + 1
        rank = {"ERROR": 0, "WARNING": 1, "UNCERTAIN": 2}
        expected = ", ".join(
            f"{'Refusal' if check is None else f'Check {check}'} {severity} {n}"
            for (check, severity), n in sorted(
                counts.items(), key=lambda item: (item[0][0] is None, item[0][0] or 0, rank[item[0][1]])
            )
        )
        self.assertEqual(lines[2], "Findings by check: " + expected, stdout)

    def test_clean_plan_prints_no_findings_as_the_third_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = Path(tmp)
            (plan_root / "target.md").write_bytes(b"X\n")
            result = self._run_cli(plan_root, "--no-execute")
        lines = result.stdout.decode("utf-8").splitlines()
        self.assertEqual(lines[2], "No findings.", lines)

    def test_summary_orders_by_check_number_with_refusals_last(self):
        def finding(check, severity):
            return {"check": check, "severity": severity, "file": "f", "line": 1, "command": "c", "message": "m"}

        findings = [
            finding(None, "UNCERTAIN"), finding(34, "WARNING"), finding(9, "WARNING"),
            finding(34, "ERROR"), finding(34, "WARNING"), finding(9, "ERROR"),
        ]
        self.assertEqual(
            lint_module._findings_by_check(findings),
            "Findings by check: Check 9 ERROR 1, Check 9 WARNING 1, Check 34 ERROR 1, "
            "Check 34 WARNING 2, Refusal UNCERTAIN 1",
        )


class TestConsoleEncodingSurvival(unittest.TestCase):
    """A finding whose command text holds a character outside cp1252 must
    still print, and a crash must not borrow the advisory exit code.

    The first case runs the CLI in a child process whose stdio encoding is
    pinned to cp1252, which is the Windows console default, so the result
    does not depend on the machine the suite runs on."""

    # U+2265 sits outside cp1252. The gate has no pre-edit annotation, so
    # Check 2 reports it and the report prints the command text verbatim.
    GATE = "grep -c 'N ≥ 2' target.md   # expect >=1"

    def _plan(self, tmp):
        plan_root = Path(tmp)
        (plan_root / "target.md").write_text("N ≥ 2\n", encoding="utf-8")
        _write_task(plan_root, [self.GATE])
        return plan_root

    def _run_cli(self, plan_root):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}
        env["PYTHONIOENCODING"] = "cp1252"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        script = Path(lint_module.__file__)
        return subprocess.run(
            [sys.executable, "-B", str(script), str(plan_root), "--no-execute"],
            capture_output=True,
            env=env,
            check=False,
        )

    def test_non_cp1252_command_text_prints_on_a_cp1252_console(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self._run_cli(self._plan(tmp))
        stderr = result.stderr.decode("utf-8", errors="replace")
        self.assertNotIn("UnicodeEncodeError", stderr, stderr)
        self.assertEqual(stderr, "")
        stdout = result.stdout.decode("utf-8")
        self.assertIn("N ≥ 2", stdout)
        self.assertIn("Check 2", stdout)
        self.assertEqual(result.returncode, lint_module.EXIT_ADVISORY_ONLY)

    def test_uncaught_crash_exits_with_its_own_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_root = self._plan(tmp)
            out, err = io.StringIO(), io.StringIO()
            with (
                patch.object(lint_module, "_lint", side_effect=RuntimeError("boom")),
                patch.object(sys, "argv", ["lint_verification_gates.py", str(plan_root)]),
                patch.object(sys, "stdout", out),
                patch.object(sys, "stderr", err),
                self.assertRaises(SystemExit) as raised,
            ):
                lint_module.main()
        self.assertEqual(raised.exception.code, lint_module.EXIT_INTERNAL_ERROR)
        self.assertNotIn(
            raised.exception.code,
            (
                lint_module.EXIT_NO_FINDINGS,
                lint_module.EXIT_ADVISORY_ONLY,
                lint_module.EXIT_ERROR_PRESENT,
            ),
        )
        self.assertIn("RuntimeError: boom", err.getvalue())


class TestCheck17GlobFolderLedPattern(unittest.TestCase):
    """Check 17 flags a native ``Glob`` call that sets ``path`` and writes a
    pattern starting with a literal folder segment. One scenario per shape:
    each line is written to a scratch plan at test time, so the assertion
    names the line that fired rather than a count."""

    def _fired_lines(self, *lines, execute=False):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "notes.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            findings = lint_plan(Path(tmp), execute=execute)
        fired = [f for f in findings if f["check"] == 17]
        self.assertTrue(all(f["severity"] == "WARNING" for f in fired))
        return sorted(f["line"] for f in fired)

    def test_folder_led_pattern_with_path_fires_single_quotes(self):
        self.assertEqual(self._fired_lines("Glob  pattern='rows/**'  path='C:/x/results'"), [1])

    def test_folder_led_pattern_with_path_fires_double_quotes(self):
        self.assertEqual(self._fired_lines('Glob pattern="scripts/*.py" path="/x/plugin"'), [1])

    def test_path_before_pattern_fires(self):
        self.assertEqual(self._fired_lines("Glob path='/x/plugin' pattern='scripts/*.py'"), [1])

    def test_table_row_fires(self):
        self.assertEqual(self._fired_lines("| 1 | Glob pattern='rows/**' path='/x/results' | No files found |"), [1])

    def test_two_calls_on_one_line_report_the_folder_led_one(self):
        line = "Glob pattern='**/a.md' path='/x'  then  Glob pattern='rows/**' path='/x'"
        self.assertEqual(self._fired_lines(line), [1])

    def test_recursive_lead_is_silent(self):
        self.assertEqual(self._fired_lines("Glob pattern='**/rows/**' path='/x/results'"), [])

    def test_file_only_patterns_are_silent(self):
        self.assertEqual(
            self._fired_lines(
                "Glob pattern='*.py' path='/x/scripts'",
                "Glob pattern='row-{3,4,5}.json' path='/x/results'",
            ),
            [],
        )

    def test_folder_led_pattern_without_path_is_silent(self):
        self.assertEqual(self._fired_lines("Glob pattern='rows/**'"), [])

    def test_path_belonging_to_a_later_call_does_not_arm_an_earlier_one(self):
        self.assertEqual(self._fired_lines("Glob pattern='rows/**'  Glob pattern='*.py' path='/x'"), [])

    def test_wrong_line_is_silent(self):
        self.assertEqual(self._fired_lines("WRONG: Glob pattern='rows/**' path='/x/results'"), [])

    def test_non_folder_leads_are_silent(self):
        self.assertEqual(
            self._fired_lines(
                "Glob pattern='{a,b}/x.md' path='/x'",
                "Glob pattern='src*/x.md' path='/x'",
                "Glob pattern='/abs/x.md' path='/x'",
                "Glob pattern='C:/abs/x.md' path='/x'",
                "Glob pattern='./x/y.md' path='/x'",
            ),
            [],
        )

    def test_check_fires_with_executor_enabled_and_names_both_working_forms(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "notes.md").write_text("Glob pattern='rows/**' path='/x'\n", encoding="utf-8")
            findings = [f for f in lint_plan(Path(tmp), execute=True) if f["check"] == 17]
        self.assertEqual(len(findings), 1)
        self.assertIn("**/", findings[0]["message"])
        self.assertIn("path set to the folder itself", findings[0]["message"])

    def test_cli_run_reports_the_finding_once(self):
        # The linter run as a script is __main__. A sibling that imported it back
        # would load a second copy and register every check twice.
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "notes.md").write_text("Glob pattern='rows/**' path='/x'\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", str(Path(lint_module.__file__)), tmp, "--no-execute"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
        # The finding line carries "] Check 17:". The summary line also names the check, so
        # the count reads the finding lines only.
        self.assertEqual(result.stdout.count("] Check 17:"), 1, result.stdout)
        self.assertEqual(result.returncode, lint_module.EXIT_ADVISORY_ONLY)


class TestCheck86VerdictGateAcceptsFail(unittest.TestCase):
    """Check 86 reports a gate that expects a match and whose pattern accepts a
    FAIL verdict line as well as a PASS one, while a criterion requires PASS.
    Each tree is shaped like the task-file and sprint-plan templates."""

    TASK = "Sprint-01-Alpha/Session-01-Do/Tasks/01-Sonnet-ReviewReport.md"
    SPRINT_PLAN = "Sprint-01-Alpha/Demo-Sprint-01-Sprint-Plan.md"
    MASTER_PLAN = "Demo-Master-Plan.md"

    REQUIRES_PASS = "- The review verdict is PASS."
    NOTE = "# pre-edit: 0; control: `grep -c '^# Task:' Sprint-01-Alpha/Session-01-Do/Tasks/01-Sonnet-ReviewReport.md` -> 1 → expect 1"

    def _task(self, command, criterion=REQUIRES_PASS, note=NOTE, siblings=(), before=()):
        lines = []
        if before:
            lines += ["> **Before:**", "> ```", *(f"> {line}" for line in before), "> ```"]
        return "\n".join(
            [
                "# Task: Sonnet-ReviewReport",
                "",
                "**Output:** `review-report.md`",
                "",
                "## Success Criteria",
                "",
                criterion,
                "",
                "## Verification Commands",
                "",
                "> [!verify] Before / After Commands",
                *lines,
                "> **After:**",
                "> ```",
                f"> {command}",
                f"> {note}",
                *(f"> {line}" for line in siblings),
                "> ```",
                "",
            ]
        )

    def _sprint_plan(self, criterion, command=None):
        lines = ["# Sprint 01: Alpha", "", "## Exit Criteria", "", criterion, ""]
        if command is not None:
            lines += ["```", command, "```", ""]
        return "\n".join(lines)

    def _findings(self, tree):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in tree.items():
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            findings = lint_plan(Path(tmp), execute=False)
        return [f for f in findings if f["check"] == 86]

    def _severities(self, tree):
        return [f["severity"] for f in self._findings(tree)]

    def _assert_task_gates(self, commands, expected):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self._severities({self.TASK: self._task(command)}), expected)

    def test_task_criterion_and_after_gate_is_error(self):
        command = 'grep -cE "Verdict: (PASS|FAIL)" review-report.md'
        findings = self._findings({self.TASK: self._task(command)})
        self.assertEqual([f["severity"] for f in findings], ["ERROR"])
        self.assertIn("'Verdict: FAIL'", findings[0]["message"])
        self.assertIn("line 7 of this file", findings[0]["message"])
        self.assertIn("references/gate-anchor-outcome-set.md §10.7", findings[0]["message"])

    def test_sprint_plan_exit_criteria_fenced_gate_is_error(self):
        plan = self._sprint_plan(
            "- [ ] The review verdict is PASS.",
            'grep -cE "Verdict: (PASS|FAIL)" review-report.md   # expect 1',
        )
        self.assertEqual(self._severities({self.SPRINT_PLAN: plan}), ["ERROR"])

    def test_every_spelling_that_accepts_fail_is_error(self):
        self._assert_task_gates(
            [
                "grep -c 'Verdict: \\(PASS\\|FAIL\\)' review-report.md",
                'grep -c "Verdict: \\(FAIL\\|PASS\\)" review-report.md',
                "grep -cE 'Verdict: [A-Z]+' review-report.md",
                "grep -cE 'Verdict: [A-Z]*' review-report.md",
                "grep -cE 'Verdict:[[:space:]]*(PASS|FAIL)' review-report.md",
                "grep -cE '(PASS|FAIL)' review-report.md",
                "grep -c 'PASS\\|FAIL' review-report.md",
                "grep -cE '^\\*\\*Gate:\\*\\* (PASS|FAIL)\\r?$' review-report.md",
                "grep -c -e 'Verdict: PASS' -e 'Verdict: FAIL' review-report.md",
                "grep -E 'Verdict:' review-report.md | grep -cE 'PASS|FAIL'",
                "rg -c 'Verdict: (PASS|FAIL)' review-report.md",
                "Grep pattern='Verdict: (PASS|FAIL)' path='review-report.md' output_mode='count'",
            ],
            ["ERROR"],
        )

    def test_match_flags_are_honoured(self):
        # -i makes a lower-case pattern match the report's upper-case verdict.
        self._assert_task_gates(
            [
                "grep -ciE 'verdict: (pass|fail)' review-report.md",
                "grep -cxE 'Verdict: (PASS|FAIL)' review-report.md",
                "grep -cwE 'Verdict: (PASS|FAIL)' review-report.md",
            ],
            ["ERROR"],
        )
        # -x and -w each reject the FAIL line that the bare pattern accepts.
        self._assert_task_gates(
            ["grep -cE 'Verdict: (PASS|FAI)' review-report.md"], ["ERROR"]
        )
        self._assert_task_gates(
            [
                "grep -cxE 'Verdict: (PASS|FAI)' review-report.md",
                "grep -cwE 'Verdict: (PASS|FAI)' review-report.md",
                "grep -cE 'verdict: (pass|fail)' review-report.md",
                "grep -cF 'Verdict: (PASS|FAIL)' review-report.md",
            ],
            [],
        )

    def test_success_criteria_row_gate_is_error(self):
        row = "- [ ] `grep -cE 'Verdict: (PASS|FAIL)' review-report.md` → expect 1"
        task = self._task("wc -l review-report.md", criterion=f"{self.REQUIRES_PASS}\n{row}",
                          note="# pre-edit: 0 → expect >=3")
        self.assertEqual(self._severities({self.TASK: task}), ["ERROR"])

    def test_sprint_plan_criterion_alone_is_warning(self):
        tree = {
            self.TASK: self._task(
                'grep -cE "Verdict: (PASS|FAIL)" review-report.md',
                criterion="- A review report exists.",
            ),
            self.SPRINT_PLAN: self._sprint_plan("- [ ] The review verdict is PASS."),
        }
        findings = self._findings(tree)
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])
        self.assertIn("Demo-Sprint-01-Sprint-Plan.md", findings[0]["message"])

    def test_master_plan_part_criterion_alone_is_warning(self):
        for name in (self.MASTER_PLAN, "Demo-Master-Plan-Part-2-Criteria.md"):
            with self.subTest(name=name):
                tree = {
                    self.TASK: self._task(
                        'grep -cE "Verdict: (PASS|FAIL)" review-report.md',
                        criterion="- A review report exists.",
                    ),
                    name: "# Demo\n\n## Success Criteria\n\n- Every review verdict is PASS.\n",
                }
                self.assertEqual(self._severities(tree), ["WARNING"])

    def test_plan_criterion_naming_another_label_is_silent(self):
        tree = {
            self.TASK: self._task(
                'grep -cE "Gate: (PASS|FAIL)" review-report.md',
                criterion="- A review report exists.",
            ),
            self.SPRINT_PLAN: self._sprint_plan("- [ ] The audit status is PASS."),
        }
        self.assertEqual(self._severities(tree), [])

    def test_pinned_pass_value_is_silent(self):
        self._assert_task_gates(['grep -c "Verdict: PASS" review-report.md'], [])

    def test_criterion_that_accepts_both_is_silent(self):
        task = self._task(
            'grep -cE "Verdict: (PASS|FAIL)" review-report.md',
            criterion="- A verdict line, PASS or FAIL, is recorded.",
        )
        self.assertEqual(self._severities({self.TASK: task}), [])

    def test_absence_gate_is_silent(self):
        task = self._task(
            'grep -cE "Verdict: (PASS|FAIL)" review-report.md',
            note="# pre-edit: 1; control: `grep -c '^# Task:' Sprint-01-Alpha/Session-01-Do/Tasks/01-Sonnet-ReviewReport.md` -> 1 → expect 0",
        )
        self.assertEqual(self._severities({self.TASK: task}), [])

    def test_inverted_and_narrowed_pipelines_are_silent(self):
        self._assert_task_gates(
            [
                'grep -vcE "Verdict: (PASS|FAIL)" review-report.md',
                'grep -c --invert-match -E "Verdict: (PASS|FAIL)" review-report.md',
                'grep -E "Verdict: (PASS|FAIL)" review-report.md | grep -c PASS',
                'grep -E "Verdict: (PASS|FAIL)" review-report.md | grep -vc FAIL',
            ],
            [],
        )

    def test_pattern_that_reads_no_verdict_value_is_silent(self):
        self._assert_task_gates(
            [
                "grep -c 'Verdict:' review-report.md",
                "grep -c 'Status' review-report.md",
                "grep -c '^\\*\\*Gate:\\*\\*' review-report.md",
                "grep -c '.' review-report.md",
                "grep -c '^' review-report.md",
                "grep -cE '[A-Z]+' review-report.md",
                "grep -c 'A' review-report.md",
            ],
            [],
        )

    def test_unreadable_patterns_are_silent_and_finish(self):
        self._assert_task_gates(
            [
                "grep -cE 'Verdict: (PASS|FAIL' review-report.md",
                "grep -cE 'Verdict: (PASS|FAIL){4294967296}' review-report.md",
                "grep -cE '(((Verdict|[A-Z: *])+)+)+@' review-report.md",
                "grep -cE '" + ".*" * 40 + "@|PASS|FAIL' review-report.md",
                "grep -cE",
                "grep -c -f patterns.txt review-report.md",
                "Grep path='review-report.md' output_mode='count'",
                "Grep pattern='(((PASS|FAIL|.)+)+)+@' path='review-report.md' output_mode='count'",
            ],
            [],
        )

    VERDICT_GATE = 'grep -cE "Verdict: (PASS|FAIL)" review-report.md'

    def _assert_cases(self, cases):
        for command, criterion, expected in cases:
            with self.subTest(command=command, criterion=criterion):
                task = self._task(command, criterion=criterion)
                self.assertEqual(self._severities({self.TASK: task}), expected)

    def test_severity_follows_the_verdict_the_criterion_names(self):
        unrelated = "- All unit tests PASS."
        status = "grep -cE '^\\*\\*Status:\\*\\* [A-Z]+' review-report.md"
        gate = "grep -cE 'Gate: (PASS|FAIL)' review-report.md"
        self._assert_cases(
            [
                (status, unrelated, []),
                ("grep -cE '[A-Z]{3,}' review-report.md", unrelated, []),
                ("grep -cE '[A-Z]{3,}' review-report.md", self.REQUIRES_PASS, []),
                ("grep -cE '[A-Z]{4}' review-report.md", self.REQUIRES_PASS, []),
                ("grep -cE 'Verdict: [A-Z]+' review-report.md", unrelated, []),
                ("grep -cE 'Audit Verdict: (PASS|FAIL)' review-report.md", unrelated, ["WARNING"]),
                (gate, unrelated, ["WARNING"]),
                (gate, "- The gate reads PASS.", ["ERROR"]),
                (gate, "- All Gates PASS.", ["ERROR"]),
                (gate, "- The VERDICT is PASS.", ["ERROR"]),
                (status, "- The status line reads PASS.", ["ERROR"]),
            ]
        )

    def test_sibling_gate_that_pins_the_verdict_silences(self):
        cases = {
            "pass pin": ['grep -c "Verdict: PASS" review-report.md', "# expect 1"],
            "fail forbidden": ['grep -c "Verdict: FAIL" ./review-report.md', "# expect 0"],
            "native pin": [
                "Grep pattern='Verdict: PASS' path='review-report.md' output_mode='count'",
                "# expect 1",
            ],
            "piped pin": ["grep 'Verdict:' review-report.md | grep -c PASS", "# expect 1"],
        }
        for name, siblings in cases.items():
            with self.subTest(name):
                task = self._task(self.VERDICT_GATE, siblings=siblings)
                self.assertEqual(self._severities({self.TASK: task}), [])

    def test_sibling_gate_that_pins_nothing_does_not_silence(self):
        cases = {
            "another file": ['grep -c "Verdict: PASS" other.md', "# expect 1"],
            "another label": ['grep -c "Gate: PASS" review-report.md', "# expect 1"],
            "label only": ['grep -c "Verdict:" review-report.md', "# expect 1"],
            "unrelated absence": ['grep -c "TODO" review-report.md', "# expect 0"],
        }
        for name, siblings in cases.items():
            with self.subTest(name):
                task = self._task(self.VERDICT_GATE, siblings=siblings)
                self.assertEqual(self._severities({self.TASK: task}), ["ERROR"])
        with self.subTest("a Before absence reads the tree before the work"):
            task = self._task(
                self.VERDICT_GATE, before=['grep -c "Verdict:" review-report.md', "# expect 0"]
            )
            self.assertEqual(self._severities({self.TASK: task}), ["ERROR"])
        with self.subTest("a pin in another file of the plan"):
            tree = {
                self.TASK: self._task(self.VERDICT_GATE),
                self.SPRINT_PLAN: self._sprint_plan(
                    "- [ ] A report exists.",
                    'grep -c "Verdict: PASS" review-report.md   # expect 1',
                ),
            }
            self.assertEqual(self._severities(tree), ["ERROR"])

    def test_every_verdict_line_shape_is_probed(self):
        self._assert_task_gates(
            [
                f"grep -cE '{pattern}' review-report.md"
                for pattern in (
                    r"\*\*Verdict\*\*: (PASS|FAIL)",
                    r"^## Verdict: (PASS|FAIL)",
                    r"^- Verdict: (PASS|FAIL)",
                    r"^Overall: (PASS|FAIL)",
                    r"^Overall Verdict: (PASS|FAIL)",
                    r"^Review verdict: (PASS|FAIL)",
                    r"\| Verdict \| (PASS|FAIL) \|",
                    r"^\| Outcome \| (PASS|FAIL) \|",
                    r"VERDICT: (PASS|FAIL)",
                    r"^\*\*Verdict:\*\* \*\*(PASS|FAIL)\*\*",
                    r"^Final answer:[[:space:]]*(PASS|FAIL)",
                )
            ]
            + ["grep -F '| Verdict | ' review-report.md | grep -cE 'PASS|FAIL'"],
            ["ERROR"],
        )
        self._assert_cases(
            [
                (
                    "grep -cE '^Overall: (PASS|FAIL)' review-report.md",
                    "- The overall outcome is PASS.",
                    ["ERROR"],
                ),
            ]
        )

    def test_exit_criteria_prose_row_gate_is_checked_once(self):
        row = '- [ ] `grep -cE "Verdict: (PASS|FAIL)" review-report.md` -> expect 1'
        for name, rows in {
            "row": row,
            "row with a pre-edit line below": f"{row}\n# pre-edit: 0",
        }.items():
            with self.subTest(name):
                plan = self._sprint_plan(f"- [ ] The verdict is PASS.\n{rows}")
                self.assertEqual(self._severities({self.SPRINT_PLAN: plan}), ["ERROR"])

    def test_leading_stages_are_read_through(self):
        verdict = "grep -cE 'Verdict: (PASS|FAIL)'"
        self._assert_task_gates(
            [
                f"cat review-report.md | {verdict}",
                f"head -n 50 review-report.md | {verdict}",
                f"tail -5 review-report.md | {verdict}",
                f"tr -d '\\r' < review-report.md | {verdict}",
                f"grep -v '^#' review-report.md | {verdict}",
            ],
            ["ERROR"],
        )
        self._assert_task_gates(
            [
                f"grep -v 'FAIL' review-report.md | {verdict}",
                "cat review-report.md | grep -v '^#' | wc -l",
                f"sed 's/FAIL//' review-report.md | {verdict}",
            ],
            [],
        )

    def test_quiet_search_with_an_exit_expectation_is_a_presence_gate(self):
        for command in (
            "grep -qE 'Verdict: (PASS|FAIL)' review-report.md",
            "rg -q 'Verdict: (PASS|FAIL)' review-report.md",
            "cat review-report.md | grep --quiet -E 'Verdict: (PASS|FAIL)'",
        ):
            for note in ("# expect exit 0", "# expect exit code 0"):
                with self.subTest(command=command, note=note):
                    task = self._task(command, note=note)
                    self.assertEqual(self._severities({self.TASK: task}), ["ERROR"])
        with self.subTest("an exit of 1 is an absence"):
            task = self._task(
                "grep -qE 'Verdict: (PASS|FAIL)' review-report.md", note="# expect exit 1"
            )
            self.assertEqual(self._severities({self.TASK: task}), [])

    def test_unspaced_pipe_keeps_its_stage(self):
        self._assert_task_gates(
            ['grep -E "Verdict: (PASS|FAIL)" review-report.md|grep -c PASS'], []
        )
        self._assert_task_gates(
            [
                "grep -c 'Verdict: \\(PASS\\|FAIL\\)' review-report.md|cat",
                "grep -cE 'Verdict: (PASS|FAIL)' review-report.md||true",
                "grep -E 'Verdict: (PASS|FAIL)' review-report.md|wc -l",
            ],
            ["ERROR"],
        )

    def test_rg_options_are_read_as_rg_reads_them(self):
        self._assert_task_gates(
            [
                "rg -L -c 'Verdict: (PASS|FAIL)' review-report.md",
                "rg -c --color never 'Verdict: (PASS|FAIL)' review-report.md",
                "rg --colors 'match:fg:red' -c 'Verdict: (PASS|FAIL)' review-report.md",
            ],
            ["ERROR"],
        )
        self._assert_task_gates(
            [
                "rg --files-without-match 'Verdict: (PASS|FAIL)' review-report.md",
                "grep -L -E 'Verdict: (PASS|FAIL)' review-report.md",
            ],
            [],
        )

    def test_hostile_patterns_finish_within_a_time_bound(self):
        hostile = [
            ".?" * 60,
            "(.|)" * 45,
            "(){300000000}",
            "(.?){60}",
            ".{0,90}" * 4,
            ".*.*.*" + ".{0,3}" * 5,
            ".*.*.*" + ".?" * 5,
            "((){100}){100}",
        ]
        # Adjacent whitespace repeats are choice points, so many of them are refused.
        hostile += [" *" * 60, "\\s*" * 60, "[[:space:]]*" * 60]
        commands = [f"grep -cE '{body}@|PASS|FAIL' review-report.md" for body in hostile]
        # As many as the bound allows are probed, so this gate is reported.
        commands.append("grep -cE '" + " *" * 8 + "@|PASS|FAIL' review-report.md")
        commands.append(
            "Grep pattern='" + ".?" * 60 + "@|PASS|FAIL' path='review-report.md' output_mode='count'"
        )
        # A flat alternation of every verdict word is still probed.
        commands.append(
            "grep -cE 'Verdict: (PASS|FAIL|HALT|WRITTEN|COMPLETE|UNCERTAIN)' review-report.md"
        )
        siblings = [line for command in commands[1:] for line in (command, "# expect 1")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / self.TASK
            path.parent.mkdir(parents=True)
            path.write_text(
                self._task(commands[0], note="# expect 1", siblings=siblings), encoding="utf-8"
            )
            result = subprocess.run(
                [sys.executable, "-B", str(Path(lint_module.__file__)), tmp, "--no-execute"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=90,
            )
        self.assertEqual(result.stdout.count("] Check 86:"), 2, result.stdout)

    def test_criterion_that_offers_both_values_silences_the_own_file(self):
        offers = [
            "PASS or FAIL",
            "PASS, or FAIL",
            "PASS/FAIL",
            "PASS|FAIL",
            "PASS\\|FAIL",
            "FAIL or PASS",
            "`PASS` or `FAIL`",
            "**PASS** / **FAIL**",
        ]
        self._assert_cases(
            [
                (self.VERDICT_GATE, f"- The verdict is {offer}.\n{self.REQUIRES_PASS}", [])
                for offer in offers
            ]
        )
        gate = "grep -cE 'Gate: (PASS|FAIL)' review-report.md"
        self._assert_cases(
            [
                # The own-file WARNING stays silent too.
                (gate, "- All unit tests PASS.\n- The gate reads PASS or FAIL.", []),
                # A line that names no verdict of the gate offers nothing about it.
                (
                    self.VERDICT_GATE,
                    f"- The log says PASS or FAIL.\n{self.REQUIRES_PASS}",
                    ["ERROR"],
                ),
                # A search written in a criterion offers nothing either.
                (
                    self.VERDICT_GATE,
                    (
                        "- Grep pattern='Verdict: (PASS|FAIL)' finds the verdict line.\n"
                        f"{self.REQUIRES_PASS}"
                    ),
                    ["ERROR"],
                ),
                (self.VERDICT_GATE, "- The verdict is PASS, not FAIL.", ["ERROR"]),
                (self.VERDICT_GATE, "- The verdict is PASS and never `FAIL`.", ["ERROR"]),
            ]
        )

    def test_offer_leaves_the_plan_level_warning(self):
        tree = {
            self.TASK: self._task(self.VERDICT_GATE, criterion="- The verdict is PASS or FAIL."),
            self.SPRINT_PLAN: self._sprint_plan("- [ ] The verdict is PASS."),
        }
        self.assertEqual(self._severities(tree), ["WARNING"])

    def test_plan_line_that_names_a_file_counts_only_for_a_gate_that_reads_it(self):
        task = self._task(self.VERDICT_GATE, criterion="- A review report exists.")
        cases = {
            "The verdict in `review-report.md` is PASS.": ["WARNING"],
            "The verdict in `Session-01/Outputs/review-report.md` is PASS.": ["WARNING"],
            "`other.md` and `review-report.md` carry a PASS verdict.": ["WARNING"],
            "The verdict in `{Abbrev}-report.md` is PASS.": ["WARNING"],
            "The review verdict is PASS, e.g. at signoff.": ["WARNING"],
            "The verdict in `other-report.md` is PASS.": [],
            "`Demo-Verdict.md` carries one `VERDICT: GO`, backed by a grade of PASS.": [],
        }
        for plan_file in (self.SPRINT_PLAN, self.MASTER_PLAN):
            for line, expected in cases.items():
                with self.subTest(plan_file=plan_file, line=line):
                    tree = {
                        self.TASK: task,
                        plan_file: f"# Demo\n\n## Success Criteria\n\n- [ ] {line}\n",
                    }
                    self.assertEqual(self._severities(tree), expected)
        with self.subTest("the cited line is the one about the gate's file"):
            plan = self._sprint_plan(
                "- [ ] The verdict in `other.md` is PASS.\n"
                "- [ ] The verdict in `review-report.md` is PASS."
            )
            findings = self._findings({self.TASK: task, self.SPRINT_PLAN: plan})
            self.assertEqual(len(findings), 1)
            self.assertIn("line 6 of ", findings[0]["message"])
        with self.subTest("a gate over a file pattern reads the named file"):
            tree = {
                self.TASK: self._task(
                    'grep -cE "Verdict: (PASS|FAIL)" Outputs/*.md',
                    criterion="- A review report exists.",
                ),
                self.SPRINT_PLAN: self._sprint_plan(
                    "- [ ] The verdict in `review-report.md` is PASS."
                ),
            }
            self.assertEqual(self._severities(tree), ["WARNING"])
        with self.subTest("the gate's own file is not filtered"):
            own = self._task(
                self.VERDICT_GATE, criterion="- The verdict in `other.md` is PASS."
            )
            self.assertEqual(self._severities({self.TASK: own}), ["ERROR"])

    def test_pass_mention_that_requires_nothing_is_not_counted(self):
        mentions = [
            "- Recovery carries the verdict and, on PASS, one row.",
            "- A verdict is never PASS by default.",
            "- The verdict is not **PASS** yet.",
            "- The verdict records no `PASS`.",
            "- If PASS, record the verdict.",
            "- Record the verdict when PASS.",
            "- Hold the verdict unless `PASS`.",
        ]
        self._assert_cases([(self.VERDICT_GATE, mention, []) for mention in mentions])
        self._assert_cases(
            [
                (self.VERDICT_GATE, "- On PASS, stop. The verdict is PASS.", ["ERROR"]),
                (self.VERDICT_GATE, "- The sprint closes only when the verdict is PASS.", ["ERROR"]),
            ]
        )
        tree = {
            self.TASK: self._task(self.VERDICT_GATE, criterion="- A review report exists."),
            self.SPRINT_PLAN: self._sprint_plan("- [ ] A verdict is never PASS by default."),
        }
        self.assertEqual(self._severities(tree), [])

    def test_whitespace_repeats_do_not_hide_a_table_verdict(self):
        self._assert_task_gates(
            [
                f"grep -cE '{pattern}' review-report.md"
                for pattern in (
                    r"^\| *Verdict *\| *(PASS|FAIL) *\|",
                    r"^\|\s*Verdict\s*\|\s*(PASS|FAIL)\s*\|",
                    r"^\|[[:space:]]*Verdict[[:space:]]+\|[[:blank:]]*(PASS|FAIL) *\|",
                    "^\\|[ \\t]*Verdict[ \\t]*\\|[ \\t]*(PASS|FAIL)[ \\t]*\\|",
                )
            ],
            ["ERROR"],
        )

    def test_no_probe_line_holds_two_whitespace_characters_in_a_row(self):
        # The stall guard counts a whitespace repeat as bounded because of this.
        filters = lint_module._read_gate(
            "grep -cE 'Final  answer: |Overall review result\\s+\\|  (PASS|FAIL)' r.md"
        )[0]
        lines = list(lint_module._NEUTRAL_PROBES)
        for prefix, suffix, _ in lint_module._verdict_shapes(lint_module._probe_labels(filters)):
            lines += [f"{prefix}PASS{suffix}", f"{prefix}FAIL{suffix}"]
        self.assertIn("Overall review result: PASS", lines)
        self.assertEqual([line for line in lines if re.search(r"\s\s", line)], [])

    def test_cli_run_reports_the_finding_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / self.TASK
            path.parent.mkdir(parents=True)
            path.write_text(
                self._task('grep -cE "Verdict: (PASS|FAIL)" review-report.md'), encoding="utf-8"
            )
            result = subprocess.run(
                [sys.executable, "-B", str(Path(lint_module.__file__)), tmp, "--no-execute"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
        self.assertEqual(result.stdout.count("] Check 86:"), 1, result.stdout)
        self.assertEqual(result.returncode, lint_module.EXIT_ERROR_PRESENT)


if __name__ == "__main__":
    unittest.main()
