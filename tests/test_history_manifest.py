"""The two history manifests only grow, and their check does not depend on local branches.

tools/gen_agent_history.py and tools/gen_rule_history.py write a digest of every
body that a shipped file ever had. A squash merge leaves the earlier bodies of a
branch unreachable, so git history alone cannot rebuild their digests. These tests
drive the real settings of each generator, aimed at a temporary git repository.

They pin: a held digest that git cannot show survives a check and a rewrite; a
digest that an earlier committed manifest held comes back after a loss; an
unmerged branch changes nothing, and a merge in progress counts both sides; the
check fails on a missing body; a manifest that cannot be read is refused and left as
it is; and a run with nothing to add writes nothing.

Run with:  python -m pytest tests/test_history_manifest.py -q
"""

import contextlib
import dataclasses
import functools
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import gen_agent_history
import gen_rule_history
import history_manifest
from temp_tree import remove_tree

GENERATORS = {"agent": gen_agent_history, "rule": gen_rule_history}
FIRST = "# Fixture\n\nThe first body.\n"
SECOND = "# Fixture\n\nThe second body.\n"
THIRD = "# Fixture\n\nThe third body.\n"
UNREACHABLE = "# Fixture\n\nA body that a squash merge left behind.\n"


class Subject:
    """One generator's real settings, aimed at a repository with two committed bodies.

    The file is deleted between the two, so its history holds a commit without it.
    """

    def __init__(self, label: str, repo: Path):
        self.repo = repo
        real = GENERATORS[label].HISTORY
        self.name = real.names[0]
        self.spec = dataclasses.replace(
            real, repo=repo, names=(self.name,), path=repo / "manifests" / real.path.name)
        self.live = repo / real.folder / self.name
        self.live.parent.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.commit(FIRST)
        self.git("rm", "-q", "--", str(self.live))
        self.git("commit", "-q", "-m", "fixture")
        self.live.parent.mkdir(parents=True, exist_ok=True)
        self.commit(SECOND)

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", *args],
                       check=True, capture_output=True)

    def commit(self, body: str) -> None:
        self.live.write_text(body, encoding="utf-8")
        self.commit_file(self.live)

    def commit_file(self, path: Path) -> None:
        self.git("add", "--", str(path))
        self.git("commit", "-q", "-m", "fixture")

    def run(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = history_manifest.run(self.spec, "fixture", list(argv))
        return code, out.getvalue()

    def digests(self, *bodies: str) -> list[str]:
        return sorted(self.spec.digest(body) for body in bodies)

    def doc(self) -> dict:
        return json.loads(self.spec.path.read_text(encoding="utf-8"))

    def held(self) -> list[str]:
        return self.doc()[self.spec.block][self.name]

    def hold_text(self, text: str) -> None:
        self.spec.path.write_text(text, encoding="utf-8")

    def hold(self, digests: list[str], **changes) -> None:
        """Rewrite the manifest that the generator wrote, with other digests held."""
        doc = self.doc() | changes
        doc[self.spec.block][self.name] = sorted(digests)
        self.hold_text(json.dumps(doc, indent=2) + "\n")


def over_both_generators(test):
    """Run `test` once per generator with a fresh subject, each in its own subTest."""
    @functools.wraps(test)
    def wrapper(self):
        for label in GENERATORS:
            with self.subTest(generator=label):
                tmp = Path(tempfile.mkdtemp(prefix=f"{label}_history_"))
                self.addCleanup(remove_tree, tmp)
                subject = Subject(label, tmp)
                self.assertEqual(subject.run()[0], 0)
                self.assertEqual(subject.held(), subject.digests(FIRST, SECOND))
                test(self, subject)
    return wrapper


class TestHistoryManifest(unittest.TestCase):
    @over_both_generators
    def test_unreachable_digest_is_kept_and_passes_the_check(self, subject):
        subject.hold(subject.digests(FIRST, SECOND, UNREACHABLE))
        doc = subject.doc()
        doc[subject.spec.block]["no-longer-listed.md"] = subject.digests(UNREACHABLE)
        subject.hold_text(json.dumps(doc))
        self.assertEqual(subject.run("--check")[0], 0)

        subject.live.write_text(THIRD, encoding="utf-8")  # forces a rewrite
        self.assertEqual(subject.run("--check")[0], 1)
        code, out = subject.run()
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("wrote "), out)
        self.assertEqual(subject.held(), subject.digests(FIRST, SECOND, THIRD, UNREACHABLE))
        self.assertEqual(subject.doc()[subject.spec.block]["no-longer-listed.md"],
                         subject.digests(UNREACHABLE))
        self.assertEqual(subject.run("--check")[0], 0)

    @over_both_generators
    def test_digest_of_an_earlier_committed_manifest_comes_back(self, subject):
        complete = subject.digests(FIRST, SECOND, UNREACHABLE)
        subject.hold(complete)
        subject.commit_file(subject.spec.path)

        with self.subTest(loss="the file was deleted"):
            subject.spec.path.unlink()
            self.assertEqual(subject.run()[0], 0)
            self.assertEqual(subject.held(), complete)

        with self.subTest(loss="a merge kept one side"):
            subject.git("checkout", "-q", "-b", "topic", "HEAD~1")  # no manifest here yet
            self.assertEqual(subject.run()[0], 0)
            subject.commit_file(subject.spec.path)
            subject.git("merge", "-q", "-s", "ours", "-m", "fixture", "main")
            self.assertEqual(subject.held(), subject.digests(FIRST, SECOND))
            self.assertEqual(subject.run("--check")[0], 1)
            self.assertEqual(subject.run()[0], 0)
            self.assertEqual(subject.held(), complete)
            self.assertEqual(subject.run("--check")[0], 0)

        with self.subTest(loss="a broken version was committed"):
            subject.hold_text("<<<<<<< HEAD\n")
            subject.commit_file(subject.spec.path)
            subject.hold_text(json.dumps({subject.spec.block: {}}))
            self.assertEqual(subject.run()[0], 0)
            self.assertEqual(subject.held(), complete)

    @over_both_generators
    def test_merge_in_progress_counts_the_side_that_comes_in(self, subject):
        subject.hold(subject.digests(FIRST, SECOND, UNREACHABLE))
        subject.commit_file(subject.spec.path)
        subject.git("checkout", "-q", "-b", "topic", "HEAD~1")  # no manifest here yet
        subject.commit(THIRD)
        subject.git("merge", "-q", "--no-commit", "-s", "ours", "main")
        self.assertEqual(subject.run()[0], 0)
        self.assertEqual(subject.held(), subject.digests(FIRST, SECOND, THIRD, UNREACHABLE))
        subject.git("add", "--", str(subject.spec.path))
        subject.git("commit", "-q", "-m", "fixture")
        self.assertEqual(subject.run("--check")[0], 0)

    @over_both_generators
    def test_unmerged_branch_does_not_change_the_result(self, subject):
        subject.git("checkout", "-q", "-b", "topic")
        subject.commit(THIRD)
        subject.git("checkout", "-q", "main")
        before = subject.spec.path.read_bytes()
        self.assertEqual(subject.run("--check")[0], 0)
        self.assertEqual(subject.run()[0], 0)
        self.assertEqual(subject.spec.path.read_bytes(), before)

    @over_both_generators
    def test_check_fails_on_a_missing_current_or_earlier_body(self, subject):
        for missing, left in (("current", FIRST), ("earlier", SECOND)):
            with self.subTest(missing=missing):
                subject.hold(subject.digests(left))
                code, out = subject.run("--check")
                self.assertEqual(code, 1)
                self.assertIn(f"run tools/gen_{subject.spec.label}_history.py", out)

    @over_both_generators
    def test_unreadable_manifest_is_not_rebuilt(self, subject):
        block = subject.spec.block
        broken = {
            "merge conflict": "<<<<<<< HEAD\n" + subject.spec.path.read_text(encoding="utf-8"),
            "no block": '{"schema_version": 1}',
            "not an object": "[]",
            "digests not in lists": json.dumps({block: {subject.name: "abc"}}),
        }
        for case, text in broken.items():
            for argv in ((), ("--check",)):
                with self.subTest(case=case, argv=argv):
                    subject.hold_text(text)
                    before = subject.spec.path.read_bytes()
                    code, out = subject.run(*argv)
                    self.assertEqual(code, 1)
                    self.assertIn("keeping the digests of both sides", out)
                    self.assertEqual(subject.spec.path.read_bytes(), before)
        subject.spec.path.unlink()
        code, out = subject.run("--check")
        self.assertEqual(code, 1)
        self.assertIn("manifest missing or unreadable", out)
        self.assertFalse(subject.spec.path.exists())

    @over_both_generators
    def test_unchanged_manifest_is_not_rewritten(self, subject):
        subject.hold(subject.held(), generated_on="2000-01-01")
        before = subject.spec.path.read_bytes()
        code, out = subject.run()
        self.assertEqual(code, 0)
        self.assertIn("manifest is current — 1 ", out)
        self.assertIn("2 distinct bodies", out)
        self.assertEqual(subject.spec.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
