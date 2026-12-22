"""Tests for the gate-command lint checks in ``lint_gate_checks_commands``.

Each check gets one known-bad fixture that must produce exactly one finding
naming it, and one positive fixture that must produce none for it. Every bad
fixture is written from the rule the check enforces, not from the check's own
docstring. The fixtures are built in temporary directories, so no existing
fixture under ``tests/fixtures/verification_gates`` changes.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import lint_gate_checks_commands as commands_module
import lint_verification_gates as lint_module
from lint_verification_gates import lint_plan


def _write_task(plan_root, fence_lines, extra="", name="TASK-01-Fixture.md", newline="\n"):
    """Write one task file whose After block holds ``fence_lines``."""
    body = "".join(f"> {line}\n" for line in fence_lines)
    text = (
        "# Task: Fixture\n\n"
        + extra
        + "## Verification Commands\n\n"
        "> [!verify] Before / After Commands\n"
        "> **After:** *(runner)*\n"
        "> ```bash\n" + body + "> ```\n"
    )
    with open(Path(plan_root) / name, "w", encoding="utf-8", newline="") as handle:
        handle.write(text.replace("\n", newline))


def _findings_for(plan_root, check, execute=False):
    return [f for f in lint_plan(Path(plan_root), execute=execute) if f["check"] == check]


def _lint_lines(check, fence_lines, extra="", execute=False, newline="\n"):
    with tempfile.TemporaryDirectory() as tmp:
        _write_task(tmp, fence_lines, extra=extra, newline=newline)
        return _findings_for(tmp, check, execute=execute)


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class TestCheck18DiffPropertyOverUntrackedPath(unittest.TestCase):
    GATE = "git diff -- {path} | grep -c '^+'   # expect 3"

    def _lint_repo(self, path, lines_before=()):
        with tempfile.TemporaryDirectory() as tmp:
            _git(tmp, "init", "-q")
            (Path(tmp) / "tracked.txt").write_text("one\n", encoding="utf-8")
            (Path(tmp) / "fresh.txt").write_text("one\n", encoding="utf-8")
            _git(tmp, "add", "tracked.txt")
            _write_task(tmp, [*lines_before, self.GATE.format(path=path)])
            return _findings_for(tmp, 18, execute=True)

    def test_bad_untracked_path_is_error(self):
        findings = self._lint_repo("fresh.txt")
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(18, "ERROR")])

    def test_good_tracked_path_is_silent(self):
        self.assertEqual(self._lint_repo("tracked.txt"), [])

    def test_good_path_registered_by_an_earlier_add_is_silent(self):
        self.assertEqual(self._lint_repo("fresh.txt", ["git add -N fresh.txt"]), [])

    def test_git_exit_128_outside_a_repository_is_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "fresh.txt").write_text("one\n", encoding="utf-8")
            _write_task(tmp, [self.GATE.format(path="fresh.txt")])
            findings = _findings_for(tmp, 18, execute=True)
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(18, "UNCERTAIN")])

    def test_tracked_file_outside_the_plan_folder_resolves_through_a_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            _git(tmp, "init", "-q")
            (Path(tmp) / "outer.txt").write_text("one\n", encoding="utf-8")
            _git(tmp, "add", "outer.txt")
            plan = Path(tmp) / "plan"
            plan.mkdir()
            _write_task(plan, [self.GATE.format(path="outer.txt")])
            findings = _findings_for(plan, 18, execute=True)
        self.assertEqual(findings, [])

    def test_untracked_file_outside_the_plan_folder_is_still_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            _git(tmp, "init", "-q")
            (Path(tmp) / "outer.txt").write_text("one\n", encoding="utf-8")
            plan = Path(tmp) / "plan"
            plan.mkdir()
            _write_task(plan, [self.GATE.format(path="outer.txt")])
            findings = _findings_for(plan, 18, execute=True)
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(18, "ERROR")])

    def test_uncheckable_pathspec_tokens_give_no_finding(self):
        # An empty index, so an exclude-only pathspec matches nothing and git
        # would report it untracked if the check asked.
        for token in ("$FILES", "{path}", ":(exclude)x"):
            with self.subTest(token=token), tempfile.TemporaryDirectory() as tmp:
                _git(tmp, "init", "-q")
                _write_task(tmp, [self.GATE.format(path=token)])
                self.assertEqual(_findings_for(tmp, 18, execute=True), [])

    def test_execution_off_reports_uncertain(self):
        findings = _lint_lines(18, [self.GATE.format(path="fresh.txt")])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(18, "UNCERTAIN")])


class TestCheck18RepositoryDirectoryScope(unittest.TestCase):
    """A ``-C`` directory is asked about only when it lies inside the work tree
    of the nearest repository that holds the plan root."""

    GATE = "git -C {repo} diff --numstat -- f.txt   # expect 1"

    @staticmethod
    def _ls_files_calls(run, repo):
        # Filter on the ls-files query that only Check 18 makes, so a
        # subprocess call from any other part of the linter cannot decide this.
        calls = []
        for call in run.call_args_list:
            argv = list(call.args[0]) if call.args else []
            if (
                "ls-files" in argv and "-C" in argv
                and Path(argv[argv.index("-C") + 1]).resolve() == repo.resolve()
            ):
                calls.append(argv)
        return calls

    def test_directory_outside_the_plan_repositories_is_uncertain_without_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer, elsewhere = Path(tmp) / "outer", Path(tmp) / "elsewhere"
            plan = outer / "plan"
            plan.mkdir(parents=True)
            elsewhere.mkdir()
            _git(outer, "init", "-q")
            _git(elsewhere, "init", "-q")
            (elsewhere / "f.txt").write_text("one\n", encoding="utf-8")
            _write_task(plan, [self.GATE.format(repo=elsewhere.as_posix())])
            with mock.patch("subprocess.run", wraps=subprocess.run) as run:
                findings = _findings_for(plan, 18, execute=True)
            self.assertEqual(self._ls_files_calls(run, elsewhere), [])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(18, "UNCERTAIN")])
        self.assertIn("does not resolve inside the plan's repository", findings[0]["message"])

    def test_nested_repository_inside_the_plan_repository_is_still_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer = Path(tmp) / "outer"
            plan, nested = outer / "plan", outer / "nested"
            plan.mkdir(parents=True)
            nested.mkdir()
            _git(outer, "init", "-q")
            _git(nested, "init", "-q")
            (nested / "f.txt").write_text("one\n", encoding="utf-8")
            _write_task(plan, [self.GATE.format(repo="nested")])
            findings = _findings_for(plan, 18, execute=True)
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(18, "ERROR")])

    def test_main_checkout_above_a_linked_worktree_plan_is_uncertain_without_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "main"
            main.mkdir()
            _git(main, "init", "-q")
            _git(
                main, "-c", "user.name=t", "-c", "user.email=t@example.com",
                "commit", "-q", "--allow-empty", "-m", "init",
            )
            worktree = main / ".claude" / "worktrees" / "w1"
            _git(main, "worktree", "add", "-q", str(worktree), "-b", "w1")
            (main / "f.txt").write_text("one\n", encoding="utf-8")
            plan = worktree / "plan"
            plan.mkdir()
            _write_task(plan, [self.GATE.format(repo=main.as_posix())])
            with mock.patch("subprocess.run", wraps=subprocess.run) as run:
                findings = _findings_for(plan, 18, execute=True)
            self.assertEqual(self._ls_files_calls(run, main), [])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(18, "UNCERTAIN")])

    def test_parent_relative_escape_is_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer, elsewhere = Path(tmp) / "outer", Path(tmp) / "elsewhere"
            plan = outer / "plan"
            plan.mkdir(parents=True)
            elsewhere.mkdir()
            _git(outer, "init", "-q")
            _git(elsewhere, "init", "-q")
            _write_task(plan, [self.GATE.format(repo="../../elsewhere")])
            findings = _findings_for(plan, 18, execute=True)
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(18, "UNCERTAIN")])


class TestCheck19IntentToAddBeforeCommentOnlyAssertion(unittest.TestCase):
    def test_bad_add_n_then_comment_only_count(self):
        findings = _lint_lines(19, [
            "git add -N hook.ps1",
            "git diff -- hook.ps1 | grep -E '^\\+[^+]' | grep -vcE '^\\+\\s*#'   # expect 0",
        ])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(19, "ERROR")])

    def test_good_add_n_then_pattern_presence(self):
        findings = _lint_lines(19, [
            "git add -N hook.ps1",
            "git diff -- hook.ps1 | grep -E 'LEAK-[0-9]'   # expect empty",
        ])
        self.assertEqual(findings, [])

    def test_bad_add_n_then_added_line_count(self):
        # After intent-to-add every pre-existing line is an addition, so an
        # exact added-line count measures the file, whatever N the gate states.
        gates = [
            "git diff -- hook.ps1 | grep -c '^+'   # expect 3",
            "git diff -- hook.ps1 | grep '^+' | grep -v '^+++' | wc -l   # expect 3",
            "git diff --numstat -- hook.ps1   # expect 3",
            "git diff -- hook.ps1 | grep -cE '^\\+[^+]'   # expect 12",
            "git diff --shortstat -- hook.ps1   # expect 1 file changed, 3 insertions",
            "git diff --numstat -- hook.ps1 | cut -f1   # expect 3",
            "git diff --stat=80 -- hook.ps1   # expect 3 insertions",
        ]
        for gate in gates:
            with self.subTest(gate=gate):
                findings = _lint_lines(19, ["git add -N hook.ps1", gate])
                self.assertEqual([(f["check"], f["severity"]) for f in findings], [(19, "ERROR")])
                self.assertIn("added-line count", findings[0]["message"])

    def test_good_add_n_then_forbidden_token_count(self):
        findings = _lint_lines(19, [
            "git add -N hook.ps1",
            "git diff -- hook.ps1 | grep -cE '^\\+.*LEAK-[0-9]'   # expect 0",
        ])
        self.assertEqual(findings, [])

    def test_good_add_n_then_file_count_or_file_presence(self):
        # These gates count or find files, or count every diff line with no
        # added-line anchor. None of them is an added-line count.
        gates = [
            "git diff --name-only -- hook.ps1 | wc -l   # MUST equal 1",
            "git diff --name-status -- hook.ps1 | wc -l   # expect 1",
            "git diff -- hook.ps1 | wc -l   # expect 5",
            "git diff --stat -- hook.ps1 | grep -c 'hook.ps1'   # expect 1",
            "git diff --numstat -- hook.ps1 | wc -l   # expect 1",
            "git diff --dirstat -- hook.ps1   # expect 100.0% ./",
            "git diff --quiet -- hook.ps1   # expect exit 1",
            "git diff -- hook.ps1 | grep -c '^+++'   # expect 1",
            "git diff -- hook.ps1 | grep -c '^\\+\\+\\+'   # expect 1",
        ]
        for gate in gates:
            with self.subTest(gate=gate):
                self.assertEqual(_lint_lines(19, ["git add -N hook.ps1", gate]), [])

    def test_good_added_line_count_on_a_path_not_registered_with_add_n(self):
        findings = _lint_lines(19, [
            "git add -N other.ps1",
            "git diff -- hook.ps1 | grep -c '^+'   # expect 3",
        ])
        self.assertEqual(findings, [])

    def test_good_add_n_then_count_after_a_non_count_stage(self):
        # A pipeline that sorts or trims the lines is not a bare added-line count.
        findings = _lint_lines(19, [
            "git add -N hook.ps1",
            "git diff -- hook.ps1 | grep '^+' | sort -u | wc -l   # expect 3",
        ])
        self.assertEqual(findings, [])

    def test_good_added_line_count_on_a_file_the_note_says_is_new(self):
        # For a file the task creates, every line really is the task's addition.
        for gate in (
            "git diff --numstat -- hook.ps1   # expect 32 (new file)",
            "git diff -- hook.ps1 | grep -c '^+'   # new file: expect 32",
        ):
            with self.subTest(gate=gate):
                self.assertEqual(_lint_lines(19, ["git add -N hook.ps1", gate]), [])

    def test_added_line_count_message_names_the_new_file_note(self):
        findings = _lint_lines(19, ["git add -N hook.ps1", "git diff --numstat -- hook.ps1   # expect 32"])
        self.assertEqual(len(findings), 1)
        self.assertIn("new file", findings[0]["message"])

    def test_comment_only_count_keeps_its_own_message(self):
        findings = _lint_lines(19, [
            "git add -N hook.ps1",
            "git diff -- hook.ps1 | grep -E '^\\+[^+]' | grep -vcE '^\\+\\s*#'   # expect 0",
        ])
        self.assertEqual(len(findings), 1)
        self.assertIn("comment-only or no-logic", findings[0]["message"])


class TestCheck20CountGrepChainedWithAnd(unittest.TestCase):
    def test_bad_grep_count_then_and(self):
        findings = _lint_lines(20, ["grep -c 'TODO' notes.md && grep -c 'FIXME' notes.md   # expect 0"])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(20, "WARNING")])

    def test_good_two_separate_commands(self):
        findings = _lint_lines(20, [
            "grep -c 'TODO' notes.md   # expect 0",
            "grep -c 'FIXME' notes.md   # expect 0",
        ])
        self.assertEqual(findings, [])

    def test_bad_operator_glued_to_the_words(self):
        findings = _lint_lines(20, ["grep -c TODO notes.md&&grep -c FIXME notes.md   # expect 0"])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(20, "WARNING")])

    def test_good_quoted_and_operator_is_a_pattern(self):
        findings = _lint_lines(20, ["grep -c '&&' notes.md   # expect 0"])
        self.assertEqual(findings, [])


class TestCheck21DiffGateNotBaselinePinned(unittest.TestCase):
    def test_bad_unpinned_output_filter(self):
        findings = _lint_lines(21, ["git diff --name-only | grep 'scripts/'   # expect empty"])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(21, "ERROR")])
        self.assertIn("output filter", findings[0]["message"])

    def test_bad_head_operand(self):
        findings = _lint_lines(21, ["git diff HEAD -- scripts/   # expect empty"])
        self.assertEqual(len(findings), 1)
        self.assertIn("HEAD", findings[0]["message"])

    def test_bad_success_criteria_span(self):
        extra = "## Success Criteria\n\n- [ ] `git diff --name-only | wc -l` prints 2\n\n"
        findings = _lint_lines(21, ["wc -l notes.md   # expect 3"], extra=extra)
        self.assertEqual([(f["check"], f["line"]) for f in findings], [(21, 5)])

    UNION = (
        "{ git diff --name-only $ABC_S01_BASE -- scripts/; "
        "git ls-files --others --exclude-standard -- scripts/; } | sort -u"
    )

    def test_good_pinned_and_path_scoped(self):
        findings = _lint_lines(21, [
            f"{self.UNION} | grep -vE '^scripts/ok/'   # expect empty",
        ])
        self.assertEqual(findings, [])

    def test_bad_name_only_count_without_untracked_union(self):
        findings = _lint_lines(21, [
            "git diff --name-only $ABC_S01_BASE -- scripts/ | wc -l   # expect 1",
        ])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(21, "ERROR")])
        self.assertIn("git ls-files --others", findings[0]["message"])
        self.assertIn("tracked paths only", findings[0]["message"])

    def test_good_union_form_count(self):
        findings = _lint_lines(21, [f"{self.UNION} | wc -l   # expect 1"])
        self.assertEqual(findings, [])

    def test_good_earlier_intent_to_add_registers_the_path(self):
        findings = _lint_lines(21, [
            "git add -N scripts/new.py",
            "git diff --name-only $ABC_S01_BASE -- scripts/ | wc -l   # expect 1",
        ])
        self.assertEqual(findings, [])

    def test_bad_union_form_without_base_still_errors(self):
        gate = (
            "{ git diff --name-only -- scripts/; "
            "git ls-files --others --exclude-standard -- scripts/; } | sort -u   # expect 1"
        )
        findings = _lint_lines(21, [gate])
        self.assertEqual(len(findings), 1)
        self.assertIn("no recorded base operand", findings[0]["message"])

    def test_good_lower_case_base_placeholders(self):
        for operand in ("<base-sha>", "{base_sha}", "$base_sha", "abc1234"):
            with self.subTest(operand=operand):
                findings = _lint_lines(21, [f"git diff {operand} -- scripts/   # expect empty"])
                self.assertEqual(findings, [])

    def test_bad_ref_holding_base_is_not_a_base(self):
        findings = _lint_lines(21, ["git diff rebase-topic -- scripts/   # expect empty"])
        self.assertEqual(len(findings), 1)
        self.assertIn("no recorded base operand", findings[0]["message"])

    def test_bad_name_holding_base_inside_a_word_is_not_a_base(self):
        for operand in ("$rebase", "<database>", "{codebase}", "${rebase_point}"):
            with self.subTest(operand=operand):
                findings = _lint_lines(21, [f"git diff {operand} -- scripts/   # expect empty"])
                self.assertEqual(len(findings), 1)
                self.assertIn("no recorded base operand", findings[0]["message"])

    def test_good_lower_case_guarded_variable(self):
        findings = _lint_lines(21, ['git diff "${base:?unset}" -- scripts/   # expect empty'])
        self.assertEqual(findings, [])


class TestCheck22PathListReadBeforeCounted(unittest.TestCase):
    READER = "xargs -a paths.txt git status --porcelain --   # expect empty"

    def test_bad_list_read_with_no_count(self):
        findings = _lint_lines(22, [self.READER])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(22, "WARNING")])

    COUNT = "xargs -a paths.txt git ls-files -c -o --exclude-standard -- | wc -l   # expect 3"

    def test_good_list_counted_first(self):
        findings = _lint_lines(22, [self.COUNT, self.READER])
        self.assertEqual(findings, [])

    def _assert_one_paired_warning(self, count_line, status_line):
        """The status line, the one after the count, carries the only finding,
        and its message names the count's line and the ls-files fix."""
        findings = _lint_lines(22, [count_line, status_line])
        self.assertEqual(
            [(f["check"], f["severity"], f["command"]) for f in findings],
            [(22, "WARNING", status_line.split("   #")[0])],
        )
        message = findings[0]["message"]
        self.assertIn(f"line {findings[0]['line'] - 1}", message)
        self.assertIn("git ls-files -c -o --exclude-standard -- | wc -l", message)

    def test_bad_changed_file_count_before_empty_status(self):
        self._assert_one_paired_warning(
            "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 3", self.READER,
        )

    def test_bad_name_only_count_before_empty_status(self):
        self._assert_one_paired_warning(
            "xargs -a paths.txt git diff --name-only -- | wc -l   # expect 3", self.READER,
        )

    def test_bad_changed_file_count_before_zero_status(self):
        self._assert_one_paired_warning(
            "xargs -a paths.txt git -C repo diff --numstat -- | wc -l   # expect 3",
            "xargs -a paths.txt git -C repo status --porcelain -- | wc -l   # expect 0",
        )

    def test_bad_pathspec_file_forms_are_paired(self):
        self._assert_one_paired_warning(
            "git diff --name-only --pathspec-from-file=paths.txt | wc -l   # expect 3",
            "git status --porcelain --pathspec-from-file=paths.txt   # MUST print nothing",
        )

    def test_bad_every_short_status_form_is_an_empty_status(self):
        for form in ("-s", "--short", "-sb", "--porcelain=v2"):
            with self.subTest(form=form):
                self._assert_one_paired_warning(
                    "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 3",
                    f"xargs -a paths.txt git status {form} --   # expect empty",
                )

    def test_good_zero_diff_count_beside_empty_status(self):
        # A diff count of 0 and an empty status agree, so this form stays silent.
        findings = _lint_lines(22, [
            "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 0",
            self.READER,
        ])
        self.assertEqual(findings, [])

    def test_good_changed_file_count_with_no_empty_status_after(self):
        findings = _lint_lines(22, [
            "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 3",
            "xargs -a paths.txt git status --porcelain --   # expect 3 lines",
        ])
        self.assertEqual(findings, [])

    def test_good_status_that_must_not_be_empty(self):
        findings = _lint_lines(22, [
            "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 3",
            "xargs -a paths.txt git status --porcelain --   # MUST NOT be empty",
        ])
        self.assertEqual(findings, [])

    def test_good_commit_between_the_count_and_the_empty_status(self):
        for step in (
            "git commit -m msg -- a.py b.py c.py",
            "git -C repo commit -q -m msg",
            "git stash push -m keep",
            "git checkout -- a.py b.py c.py",
            "git restore a.py b.py c.py",
            "git reset --hard",
        ):
            with self.subTest(step=step):
                findings = _lint_lines(22, [
                    "xargs -a paths.txt git diff --name-only -- | wc -l   # expect 3",
                    step,
                    self.READER,
                ])
                self.assertEqual(findings, [])

    def test_bad_a_stash_read_between_clears_nothing(self):
        for step in ("git stash list", "git stash show -p"):
            with self.subTest(step=step):
                self._assert_one_paired_warning_across(step)

    def _assert_one_paired_warning_across(self, step):
        findings = _lint_lines(22, [
            "xargs -a paths.txt git diff --name-only -- | wc -l   # expect 3",
            step,
            self.READER,
        ])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(22, "WARNING")])

    def test_bad_a_count_after_the_commit_pairs_again(self):
        findings = _lint_lines(22, [
            "xargs -a paths.txt git diff --name-only -- | wc -l   # expect 3",
            "git commit -m msg -- a.py b.py c.py",
            "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 3",
            self.READER,
        ])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(22, "WARNING")])
        self.assertIn(f"line {findings[0]['line'] - 1}", findings[0]["message"])

    def test_good_other_reader_expecting_empty_after_the_diff_count(self):
        # A grep over the listed files can find nothing on a changed list.
        findings = _lint_lines(22, [
            "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 3",
            "xargs -a paths.txt grep -l 'TODO' --   # expect empty",
        ])
        self.assertEqual(findings, [])

    def test_good_empty_status_over_another_list(self):
        findings = _lint_lines(22, [
            "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 3",
            "xargs -a other.txt git ls-files -c -o --exclude-standard -- | wc -l   # expect 2",
            "xargs -a other.txt git status --porcelain --   # expect empty",
        ])
        self.assertEqual(findings, [])

    def test_good_empty_status_before_the_changed_file_count(self):
        findings = _lint_lines(22, [
            self.COUNT,
            self.READER,
            "xargs -a paths.txt git diff --numstat -- | wc -l   # expect 3",
        ])
        self.assertEqual(findings, [])

    def test_bad_every_working_tree_diff_form_is_a_changed_file_count(self):
        for form in ("--stat", "--name-status", "", "HEAD --numstat", "--cached --name-only"):
            with self.subTest(form=form):
                self._assert_one_paired_warning(
                    f"xargs -a paths.txt git diff {form} -- | wc -l   # expect 3", self.READER,
                )

    def test_good_diff_against_a_recorded_base_beside_empty_status(self):
        # Files committed since the base count above 0 while the status is empty.
        for base in ("$ABC_S01_BASE", "abc1234", "HEAD~1"):
            with self.subTest(base=base):
                findings = _lint_lines(22, [
                    f"xargs -a paths.txt git diff --numstat {base} -- | wc -l   # expect 3",
                    self.READER,
                ])
                self.assertEqual(findings, [])


class TestCheck23KeywordCountCoverageDenominator(unittest.TestCase):
    def test_bad_keyword_count_compared_as_total(self):
        findings = _lint_lines(23, [
            "total=$(grep -c 'dispatch' plan.md)",
            "[ \"$tagged\" -ge \"$total\" ]   # expect true",
        ])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(23, "ERROR")])

    def test_bad_keyword_count_beside_proximity_pipeline(self):
        findings = _lint_lines(23, [
            "grep -B1 'dispatch' plan.md | grep -c 'model:'   # expect 4",
            "grep -c 'dispatch' plan.md   # expect 4",
        ])
        self.assertEqual(len(findings), 1)

    def test_good_keyword_count_alone(self):
        findings = _lint_lines(23, ["grep -c 'dispatch' plan.md   # expect 4, a count, not a coverage ratio"])
        self.assertEqual(findings, [])


class TestCheck24BasicGrepEscapedPlusHeaderFilter(unittest.TestCase):
    PREFIX = "git diff $ABC_S01_BASE -- x.py | grep '^+' | "

    def test_bad_basic_escaped_plus_header_filter(self):
        findings = _lint_lines(24, [self.PREFIX + "grep -v '^\\+\\+\\+'   # expect 2"])
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(24, "WARNING")])

    def test_good_extended_header_filter(self):
        findings = _lint_lines(24, [self.PREFIX + "grep -Ev '^\\+\\+\\+'   # expect 2"])
        self.assertEqual(findings, [])


class TestCheck78GrepDigitEscapeWithoutPerl(unittest.TestCase):
    def test_fires_without_perl(self):
        for cmd in (
            "grep -c '\\d+' notes.md",
            "grep -cE 'v\\d' notes.md",
            "egrep -c '\\D' notes.md",
            "git diff -- x.py | grep -c '^+.*\\d'",
        ):
            with self.subTest(cmd=cmd):
                findings = _lint_lines(78, [cmd + "   # expect 1"])
                self.assertEqual([(f["check"], f["severity"]) for f in findings], [(78, "WARNING")])

    def test_silent_with_perl_fixed_or_bracket(self):
        for cmd in (
            "grep -cP '\\d' notes.md",
            "grep -cF '\\d' notes.md",
            "grep -c '[0-9]' notes.md",
            "grep -c '[\\d]' notes.md",
            "grep -c 'a\\\\d' notes.md",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(_lint_lines(78, [cmd + "   # expect 1"]), [])

    def test_one_copy_of_the_rewrite(self):
        self.assertIs(
            lint_module._grep_digit_escape_as_letter,
            commands_module._grep_digit_escape_as_letter,
        )


class TestCheck25ToleranceWordWithoutBand(unittest.TestCase):
    BAD = "The verifier passes a count that is approximately right.\n\n"
    GOOD = "Counts within tolerance (±2 of 40) pass.\n\n"

    def test_bad_tolerance_word_without_band(self):
        findings = _lint_lines(25, ["wc -l notes.md   # expect 3"], extra=self.BAD)
        self.assertEqual([(f["check"], f["severity"], f["line"]) for f in findings], [(25, "WARNING", 3)])

    def test_bad_on_a_crlf_file(self):
        findings = _lint_lines(25, ["wc -l notes.md   # expect 3"], extra=self.BAD, newline="\r\n")
        self.assertEqual(len(findings), 1)

    def test_good_tolerance_with_band(self):
        findings = _lint_lines(25, ["wc -l notes.md   # expect 3"], extra=self.GOOD)
        self.assertEqual(findings, [])

    def test_good_quoted_mention(self):
        extra = 'Flag a spec that says "approximate" with no band.\n\n'
        self.assertEqual(_lint_lines(25, ["wc -l notes.md   # expect 3"], extra=extra), [])


class TestCheck83ExemptionWithoutCountClause(unittest.TestCase):
    """Each row is a real producer line, copied unedited from a plan task file
    or from the exemplar of the two-clause exemption rule."""

    # A plan task file's sweep row: two --exempt zones, neither with :<n>.
    SWEEP = (
        "python -B cloned-repos/planwise/plugins/planwise/scripts/check_identifier_leaks.py "
        "cloned-repos/planwise/plugins/planwise --plans-index planwise/Plans/00-Index-Plans.md "
        "--exempt cloned-repos/planwise/plugins/planwise/templates "
        "--exempt cloned-repos/planwise/plugins/planwise/examples; echo \"exit=$?\""
    )
    # A plan task file's Grep row that excludes a glob and has no count row.
    GREP_EXCLUSION = (
        "Grep  pattern='run\\.md\\)?`?\\s*\\(?(§ DELEGATED|Step [34]\\.|Phase [34]|Self-Correction|Model-Floor)'"
        "  path='cloned-repos/planwise/plugins/planwise'  glob='!**/handlers/run*.md'  output_mode='count'"
    )
    # A plan task file's Grep row whose exclusion is a peer's write set.
    PEER_EXCLUSION = (
        "Grep  pattern='\\[\\{parent\\}\\]|carry the parent'  path='cloned-repos/planwise/plugins/planwise'"
        "  glob='!**/agents/**'  output_mode='count'   # owner: runner. pre-edit: 2 files, 2 lines "
        "(2026-11-14). The glob leaves out agents/, which task 02 owns"
    )
    # The clause (a) and clause (b) exemplar rows of the two-clause rule.
    EXEMPLAR = (
        "# (a) residue outside the exemption MUST be empty:",
        "Grep  pattern='(LL|BB)-[0-9]{3}'  path='{plugin_root}/{paths-touched}'",
        "      glob='!**/seed/00-Index-LessonsLearned.md'  output_mode='content'  -n=true",
        "# (b) exempt set MUST be intact. MUST print 1:",
        "Grep  pattern='(LL|BB)-[0-9]{3}'  path='{plugin_root}/seed/00-Index-LessonsLearned.md'  output_mode='count'",
    )

    def test_bad_sweep_exempt_without_count(self):
        findings = _lint_lines(83, [self.SWEEP])
        self.assertEqual([(f["check"], f["severity"], f["line"]) for f in findings], [(83, "ERROR", 8)])
        self.assertIn("cloned-repos/planwise/plugins/planwise/templates", findings[0]["message"])
        self.assertIn("cloned-repos/planwise/plugins/planwise/examples", findings[0]["message"])

    def test_bad_grep_exclusion_without_count_row(self):
        findings = _lint_lines(83, [self.GREP_EXCLUSION])
        self.assertEqual([(f["check"], f["severity"], f["line"]) for f in findings], [(83, "ERROR", 8)])

    def test_bad_grep_exclusion_on_a_crlf_file(self):
        self.assertEqual(len(_lint_lines(83, [self.GREP_EXCLUSION], newline="\r\n")), 1)

    def test_bad_marker_does_not_waive_sweep_row(self):
        self.assertEqual(len(_lint_lines(83, [self.SWEEP + "   # not an exemption: x"])), 1)

    def test_good_sweep_with_zone_counts(self):
        line = self.SWEEP.replace("/templates ", "/templates=structure-name:12 ").replace(
            "/examples;", "/examples=structure-name:28;"
        )
        self.assertEqual(_lint_lines(83, [line]), [])

    def test_good_diff_mode(self):
        line = (
            "python -B cloned-repos/planwise/plugins/planwise/scripts/check_identifier_leaks.py --diff main "
            "cloned-repos/planwise/plugins/planwise --exempt cloned-repos/planwise/plugins/planwise/templates"
        )
        self.assertEqual(_lint_lines(83, [line]), [])

    def test_good_grep_with_count_row(self):
        self.assertEqual(_lint_lines(83, self.EXEMPLAR), [])

    def test_good_marker(self):
        self.assertEqual(_lint_lines(83, [self.PEER_EXCLUSION + " # not an exemption: task 02 owns agents/"]), [])

    def test_good_wrong_line_skipped(self):
        self.assertEqual(_lint_lines(83, [self.GREP_EXCLUSION + " # WRONG"]), [])

    def test_bad_two_line_grep_row_without_count_row(self):
        # The clause (a) row alone: its glob sits on a continuation line.
        findings = _lint_lines(83, self.EXEMPLAR[1:3])
        self.assertEqual([(f["check"], f["line"]) for f in findings], [(83, 8)])

    def test_bad_sweep_names_only_the_zone_without_count(self):
        line = self.SWEEP.replace("/templates ", "/templates=structure-name:12 ")
        findings = _lint_lines(83, [line])
        self.assertEqual(len(findings), 1)
        self.assertIn("cloned-repos/planwise/plugins/planwise/examples", findings[0]["message"])
        self.assertNotIn("templates", findings[0]["message"])

    def test_bad_sweep_exempt_equals_form(self):
        line = self.SWEEP.replace("--exempt ", "--exempt=")
        self.assertEqual(len(_lint_lines(83, [line])), 1)

    def test_good_count_row_over_a_directory_zone(self):
        count_row = (
            "Grep  pattern='\\[\\{parent\\}\\]|carry the parent'"
            "  path='cloned-repos/planwise/plugins/planwise/agents'  output_mode='count'"
        )
        self.assertEqual(_lint_lines(83, [self.PEER_EXCLUSION, count_row]), [])

    def test_bad_count_row_with_its_own_exclusion_is_no_count_row(self):
        # A count row that itself excludes a glob counts a residue, not the zone.
        row = (
            "Grep  pattern='x'  path='cloned-repos/planwise/plugins/planwise/handlers/run.md'"
            "  glob='!**/other.md'  output_mode='count'"
        )
        self.assertEqual(len(_lint_lines(83, [self.GREP_EXCLUSION, row])), 2)

    # A brace exclusion over two zones, and a count row for each zone.
    BRACE_EXCLUSION = (
        "Grep  pattern='Sprint-[0-9]'  path='cloned-repos/planwise/plugins/planwise'"
        "  glob='!**/{templates,examples}/**'  output_mode='content'"
    )
    BRACE_COUNTS = (
        "Grep  pattern='Sprint-[0-9]'  path='cloned-repos/planwise/plugins/planwise/templates'  output_mode='count'",
        "Grep  pattern='Sprint-[0-9]'  path='cloned-repos/planwise/plugins/planwise/examples'  output_mode='count'",
    )

    def test_good_brace_exclusion_with_a_count_row_for_each_zone(self):
        self.assertEqual(_lint_lines(83, [self.BRACE_EXCLUSION, *self.BRACE_COUNTS]), [])

    def test_bad_brace_exclusion_with_one_zone_uncounted(self):
        self.assertEqual(len(_lint_lines(83, [self.BRACE_EXCLUSION, self.BRACE_COUNTS[0]])), 1)

    def test_bad_sweep_split_with_backslash(self):
        lines = [
            "python -B cloned-repos/planwise/plugins/planwise/scripts/check_identifier_leaks.py \\",
            "  cloned-repos/planwise/plugins/planwise --exempt cloned-repos/planwise/plugins/planwise/templates",
        ]
        findings = _lint_lines(83, lines)
        self.assertEqual([(f["check"], f["line"]) for f in findings], [(83, 8)])

    def test_good_counted_zone_in_a_code_span(self):
        for closer in ("`", ")", "`)", "`.", "."):
            with self.subTest(closer=closer):
                extra = (
                    "- [ ] `python -B s/check_identifier_leaks.py p --exempt t=structure-name:12"
                    + closer + " exits 0\n\n"
                )
                self.assertEqual(_lint_lines(83, ["wc -l notes.md   # expect 3"], extra=extra), [])

    def test_bad_uncounted_zone_in_a_code_span_names_the_bare_zone(self):
        extra = "- [ ] `python -B s/check_identifier_leaks.py p --exempt t/zone` exits 0\n\n"
        findings = _lint_lines(83, ["wc -l notes.md   # expect 3"], extra=extra)
        self.assertEqual(len(findings), 1)
        self.assertIn("exempts t/zone with", findings[0]["message"])

    def test_good_prose_mention_without_python(self):
        extra = "Each check_identifier_leaks.py --exempt zone states its count.\n\n"
        self.assertEqual(_lint_lines(83, ["wc -l notes.md   # expect 3"], extra=extra), [])


class TestCheck39PytestQuietWithVerbose(unittest.TestCase):
    def _lint(self, command):
        return _lint_lines(39, [command + "   # expect 1"])

    def test_bad_separate_flags(self):
        findings = self._lint("python -m pytest tests/test_x.py -q -k known_bad -v | grep -c PASSED")
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(39, "WARNING")])

    def test_bad_cluster_and_long_forms(self):
        for command in ("pytest tests -qv", "pytest tests --quiet --verbose", "pytest tests -q --verbose"):
            with self.subTest(command=command):
                self.assertEqual(len(self._lint(command)), 1)

    def test_good_verbose_alone(self):
        self.assertEqual(self._lint("python -m pytest tests/test_x.py -k known_bad -v | grep -c PASSED"), [])

    def test_good_quiet_alone(self):
        self.assertEqual(self._lint("python -m pytest -q tests/test_x.py"), [])

    def test_good_selector_value_is_not_a_flag(self):
        self.assertEqual(self._lint("pytest tests -q -k verbose_mode"), [])
        self.assertEqual(self._lint("pytest tests -v -k quiet_mode"), [])

    def test_good_other_tool_with_both_flags(self):
        self.assertEqual(self._lint("make test -q -v"), [])


class TestCheck40SelectorPairedWithPassCount(unittest.TestCase):
    NAMES = (
        "Tests this task adds: test_team_game_one, test_team_game_two, test_solo_a, "
        "test_solo_b, test_solo_c, test_solo_d, test_solo_e.\n\n"
    )

    def _lint(self, command, extra=NAMES):
        return _lint_lines(40, [command], extra=extra)

    def test_bad_count_differs_from_matching_names_is_error(self):
        findings = self._lint("pytest tests/test_x.py -k team_game   # 7 passed")
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(40, "ERROR")])
        self.assertIn("number of listed test names, but only 2 of them hold", findings[0]["message"])

    def test_partial_list_with_a_different_count_is_uncertain(self):
        findings = self._lint("pytest tests/test_x.py -k team_game   # 4 passed")
        self.assertEqual([f["severity"] for f in findings], ["UNCERTAIN"])

    def test_class_selector_matching_no_listed_name_is_uncertain(self):
        findings = self._lint("pytest tests/test_x.py -k TestTeamGame   # 7 passed")
        self.assertEqual([f["severity"] for f in findings], ["UNCERTAIN"])

    def test_name_prefix_mention_is_not_a_listed_name(self):
        extra = "Add every test_team_game_ case, then test_team_game_one.\n\n"
        findings = self._lint("pytest tests/test_x.py -k team_game   # 1 passed", extra=extra)
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])

    def test_bad_glued_selector_form(self):
        findings = self._lint("pytest tests/test_x.py -kteam_game   # 7 passed")
        self.assertEqual([f["severity"] for f in findings], ["ERROR"])

    def test_matching_count_is_a_warning(self):
        findings = self._lint("pytest tests/test_x.py -k team_game   # 2 passed")
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])

    def test_no_listed_names_is_uncertain(self):
        findings = self._lint("pytest tests/test_x.py -k team_game   # 7 passed", extra="")
        self.assertEqual([f["severity"] for f in findings], ["UNCERTAIN"])

    def test_compound_selector_is_uncertain(self):
        findings = self._lint("pytest tests/test_x.py -k 'team_game or solo'   # 7 passed")
        self.assertEqual([f["severity"] for f in findings], ["UNCERTAIN"])

    def test_file_name_is_not_a_test_name(self):
        extra = "Run tests/test_team_game.py and test_team_game_one.\n\n"
        findings = self._lint("pytest tests/test_x.py -k team_game   # 1 passed", extra=extra)
        self.assertEqual([f["severity"] for f in findings], ["WARNING"])

    def test_good_whole_module_gate(self):
        self.assertEqual(self._lint("pytest tests/test_x.py   # 7 passed"), [])

    def test_good_selector_without_a_count(self):
        self.assertEqual(self._lint("pytest tests/test_x.py -k team_game   # expect green"), [])

    def test_good_count_on_another_tool(self):
        self.assertEqual(self._lint("grep -c team_game tests/test_x.py   # 7 passed"), [])


class TestCheck41StarImportThenPrivateName(unittest.TestCase):
    def _lint(self, command):
        return _lint_lines(41, [command + "   # expect 0"])

    def test_bad_private_name_after_star_import(self):
        findings = self._lint("python -B -c \"from adapters import *; print(len(_FIELDS))\"")
        self.assertEqual([(f["check"], f["severity"]) for f in findings], [(41, "ERROR")])
        self.assertIn("_FIELDS", findings[0]["message"])

    def test_good_explicit_import_of_the_name(self):
        self.assertEqual(self._lint("python -B -c \"from adapters import _FIELDS; print(len(_FIELDS))\""), [])

    def test_good_star_import_with_public_names_only(self):
        self.assertEqual(self._lint("python -B -c \"from adapters import *; print(len(FIELDS))\""), [])

    def test_good_dunder_name_is_bound(self):
        self.assertEqual(self._lint("python -B -c \"from adapters import *; print(__name__)\""), [])

    def test_good_name_assigned_after_the_import(self):
        self.assertEqual(self._lint("python -B -c \"from a import *; _x = 1; print(_x)\""), [])

    def test_good_private_name_before_the_star_import(self):
        self.assertEqual(self._lint("python -B -c \"_x = 1; from a import *; print(len(FIELDS))\""), [])

    def test_good_quoted_text_is_not_a_reference(self):
        self.assertEqual(self._lint("python -B -c \"from a import *; print('_FIELDS')\""), [])


class TestTokensAndPipelines(unittest.TestCase):
    """The shared splitter behind Checks 18-24: an operator glued to a word is
    split out, and a quoted operator stays a plain word."""

    def _pipelines(self, text):
        return commands_module._pipelines(commands_module._tokens(text))

    def test_glued_operators_split(self):
        cases = {
            "a;b": [[["a"]], [["b"]]],
            "x&&y": [[["x"]], [["y"]]],
            "git diff -- p | wc -l; echo x": [[["git", "diff", "--", "p"], ["wc", "-l"]], [["echo", "x"]]],
            "a ; b": [[["a"]], [["b"]]],
            "x && y": [[["x"]], [["y"]]],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self._pipelines(text), expected)

    def test_quoted_operators_stay_in_their_stage(self):
        cases = {
            "grep -c '&&' f": [[["grep", "-c", "&&", "f"]]],
            "grep -c ';' f": [[["grep", "-c", ";", "f"]]],
            'grep -c "a|b" f': [[["grep", "-c", "a|b", "f"]]],
            "grep -c \\; f": [[["grep", "-c", ";", "f"]]],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self._pipelines(text), expected)

    def test_redirections_keep_their_existing_tokens(self):
        cases = {
            "cmd 2>&1 | wc -l": ["cmd", "2>&1", "|", "wc", "-l"],
            "cmd &>out.txt": ["cmd", "&>out.txt"],
            "cmd >| out.txt": ["cmd", ">|", "out.txt"],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(commands_module._tokens(text), expected)

    def test_pipe_with_stderr_splits_a_stage(self):
        self.assertEqual(self._pipelines("a |& b"), [[["a"], ["b"]]])

    def test_unterminated_quote_does_not_tokenise(self):
        self.assertIsNone(commands_module._tokens("grep -c 'x f"))


class TestIsTaskFile(unittest.TestCase):
    """The first real heading decides, so a ``# note`` inside frontmatter or a
    fenced block before it is not read as the heading."""

    def _is_task(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "task.md"
            path.write_text(text, encoding="utf-8")
            return commands_module._is_task_file(path)

    def test_plain_task_heading(self):
        self.assertTrue(self._is_task("# Task: Foo\n\nbody\n"))

    def test_frontmatter_comment_before_the_heading(self):
        self.assertTrue(self._is_task("---\n# note about the file\nagent: Sonnet\n---\n# Task: Foo\n"))

    def test_fenced_comment_before_the_heading(self):
        self.assertTrue(self._is_task("```bash\n# note\n```\n# Task: Foo\n"))

    def test_fence_closed_only_by_its_own_marker(self):
        self.assertTrue(self._is_task("````\n```\n# note\n````\n# Task: Foo\n"))

    def test_other_first_heading_is_not_a_task(self):
        self.assertFalse(self._is_task("---\nid: 1\n---\n# Signoff\n\n# Task: Foo\n"))


class TestRegistrationContract(unittest.TestCase):
    def test_every_check_is_registered_once(self):
        for check in commands_module.CHECKS:
            self.assertEqual(lint_module.CHECK_REGISTRY.count(check), 1, check.__name__)

    def test_severity_constants_match_the_linter(self):
        self.assertEqual(commands_module.SEVERITY_ERROR, lint_module.SEVERITY_ERROR)
        self.assertEqual(commands_module.SEVERITY_WARNING, lint_module.SEVERITY_WARNING)
        self.assertEqual(commands_module.SEVERITY_UNCERTAIN, lint_module.SEVERITY_UNCERTAIN)

    def test_finding_keys_match_make_finding(self):
        fields = {"check": 1, "severity": "ERROR", "file": "f", "line": 1, "command": "c", "message": "m"}
        self.assertEqual(commands_module._finding(**fields), lint_module.make_finding(**fields))

    def test_module_imports_nothing_from_the_linter(self):
        source = (SCRIPTS / "lint_gate_checks_commands.py").read_text(encoding="utf-8")
        self.assertNotIn("lint_verification_gates", source.split('"""', 2)[2])

    def test_cli_run_as_script_reports_a_new_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_task(tmp, ["grep -c 'TODO' notes.md && grep -c 'FIXME' notes.md   # expect 0"])
            completed = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS / "lint_verification_gates.py"), tmp, "--no-execute"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertIn("[WARNING] Check 20:", completed.stdout)


if __name__ == "__main__":
    unittest.main()
