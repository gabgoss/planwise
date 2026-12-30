#!/usr/bin/env python3
"""worktree_seed copies the main checkout's uncommitted planwise files into a linked worktree.

Each case builds a real repository and a real `git worktree add`, because the
script reads git's own `.git` file and admin folder. HOME and the Claude config
folder point at the scratch folder, so the init case writes no user setting.

Run from the project root:
    python -B -m pytest -q -c cloned-repos/planwise/pytest.ini cloned-repos/planwise/tests/test_worktree_seed.py
"""

import contextlib
import errno
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import auto_run
import install_check
import plan_chain
import worktree_seed
from simulated_error import simulated_errors

CONFIG = b'project:\r\n  name: "sample"\r\n  plans_dir: "Plans"\r\n'
SEEDED = "Seeded from the main checkout: "


def tree(root: Path) -> "dict[str, bytes]":
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts}


def link_folder(target: Path, link: Path) -> None:
    """A folder link this account may create: a junction on Windows, else a symlink."""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


@unittest.skipUnless(shutil.which("git"), "git is not on PATH")
class TestWorktreeSeed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="worktree_seed_test_")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.main = self.tmp / "main"
        self.main.mkdir()
        self.git("init", "-q")
        (self.main / "code.txt").write_bytes(b"code\n")
        self.git("add", "code.txt")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "first")
        self.w1 = self.main / ".claude" / "worktrees" / "w1"
        self.git("worktree", "add", "-q", str(self.w1))

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.main, check=True, capture_output=True, timeout=60)

    def write(self, base: Path, rel: str, data: bytes):
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def uncommitted_planwise(self, folder="planwise"):
        self.write(self.main, f"{folder}/config.yaml", CONFIG)
        self.write(self.main, f"{folder}/Plans/p.md", b"plan\n")
        self.write(self.main, ".claude/rules/planwise/r.md", b"rule\n")

    def run_script(self, name, *args, cwd=None):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", HOME=str(self.home), USERPROFILE=str(self.home),
                   CLAUDE_CONFIG_DIR=str(self.home / ".claude"))
        return subprocess.run([sys.executable, "-B", str(SCRIPTS_DIR / name), *args], cwd=cwd or self.w1,
                              env=env, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)

    def test_a_the_cli_copies_every_file_and_leaves_main_alone(self):
        self.uncommitted_planwise()
        before = tree(self.main / "planwise") | tree(self.main / ".claude" / "rules")
        result = self.run_script("worktree_seed.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(),
                         [SEEDED + "planwise", SEEDED + ".claude/rules/planwise",
                          worktree_seed.MERGE_NOTE, worktree_seed.COMMIT_NOTE])
        self.assertEqual(tree(self.w1), {
            "code.txt": (self.w1 / "code.txt").read_bytes(),
            "planwise/config.yaml": CONFIG,
            "planwise/Plans/p.md": b"plan\n",
            ".claude/rules/planwise/r.md": b"rule\n",
        })
        self.assertEqual(tree(self.main / "planwise") | tree(self.main / ".claude" / "rules"), before)

    def test_b_a_second_run_copies_nothing(self):
        self.uncommitted_planwise()
        self.run_script("worktree_seed.py")
        self.write(self.main, "planwise/Plans/later.md", b"later\n")
        before = tree(self.w1)
        result = self.run_script("worktree_seed.py")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, worktree_seed.CONFIG_PRESENT))
        self.assertEqual(tree(self.w1), before)

    def test_c_a_file_already_in_the_worktree_keeps_its_bytes(self):
        self.uncommitted_planwise()
        self.write(self.w1, "planwise/Plans/p.md", b"mine\n")
        self.assertEqual(worktree_seed.seed(self.w1), ["planwise", ".claude/rules/planwise"])
        self.assertEqual((self.w1 / "planwise/Plans/p.md").read_bytes(), b"mine\n")
        self.assertEqual((self.w1 / "planwise/config.yaml").read_bytes(), CONFIG)

    def test_d_a_plain_checkout_exits_1_and_writes_nothing(self):
        self.uncommitted_planwise()
        before = tree(self.main)
        result = self.run_script("worktree_seed.py", "--project-root", str(self.main), cwd=self.tmp)
        self.assertEqual((result.returncode, result.stdout.strip()), (1, worktree_seed.NOT_A_WORKTREE))
        self.assertEqual(tree(self.main), before)

    def test_e_a_main_checkout_without_a_config_exits_1(self):
        self.write(self.main, "other/config.yaml", b"tool: elsewhere\n")
        before = tree(self.w1)
        result = self.run_script("worktree_seed.py")
        self.assertEqual((result.returncode, result.stdout.strip()), (1, worktree_seed.NO_MAIN_CONFIG))
        self.assertEqual(tree(self.w1), before)

    def init(self, *args):
        return self.run_script("init_project.py", "--name", "t", "--scope", "project",
                               "--project-root", str(self.w1), *args)

    def test_f_init_seeds_the_worktree_instead_of_building_a_new_project(self):
        self.uncommitted_planwise()
        result = self.init("--root", "planwise", "--auto-from", "plan")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(SEEDED + "planwise", result.stdout)
        self.assertIn(worktree_seed.COMMIT_NOTE, result.stdout)
        self.assertEqual((self.w1 / "planwise/config.yaml").read_bytes(), CONFIG)

    def test_f1_a_seeding_init_still_applies_the_steps_outside_the_planwise_folder(self):
        self.uncommitted_planwise()
        result = self.init("--auto-from", "plan", "--allow-build-plan")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        settings = json.loads((self.w1 / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertIn("mcp__planwise__build_plan", settings["permissions"]["allow"])
        self.assertIn("-draft-", (self.w1 / ".gitignore").read_text(encoding="utf-8"))
        self.assertIn("No init answer was written to it.", result.stdout)
        self.assertIn("resuming /planwise plan", result.stdout)
        self.assertEqual((self.w1 / "planwise/config.yaml").read_bytes(), CONFIG)

    def test_f2_a_handler_init_finds_a_planwise_folder_with_another_name(self):
        self.uncommitted_planwise(folder="pm")
        result = self.init("--auto-from", "plan")
        self.assertIn(SEEDED + "pm", result.stdout, result.stderr)
        self.assertFalse((self.w1 / "planwise").exists())

    def test_f3_a_typed_init_with_its_own_root_builds_that_project(self):
        self.uncommitted_planwise(folder="pm")
        result = self.init("--root", "planwise")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(SEEDED, result.stdout)
        self.assertIn(worktree_seed.COMMIT_NOTE, result.stdout)
        self.assertTrue((self.w1 / "planwise/config.yaml").is_file())
        self.assertFalse((self.w1 / "pm").exists())

    def test_g_commit_note_needs_a_git_entry(self):
        self.assertEqual(worktree_seed.commit_note(self.main), worktree_seed.COMMIT_NOTE)
        self.assertEqual(worktree_seed.commit_note(self.w1), worktree_seed.COMMIT_NOTE)
        self.assertIsNone(worktree_seed.commit_note(self.home))

    def test_h_bytecode_and_model_drafts_stay_behind(self):
        self.uncommitted_planwise()
        drafts = "planwise/Feedback/Feedback-Drafts/"
        self.write(self.main, drafts + "2024-01-02-draft-bug-x.md", b"private\n")
        self.write(self.main, drafts + "2024-01-02-bug-x.md", b"mine\n")
        self.write(self.main, drafts + ".feedback-drafts.lock", b"")
        self.write(self.main, "planwise/tools/__pycache__/t.pyc", b"\x00")
        for folder in ("Plans/Plan-Runs", "Plans/Plan-Chains", "Plans/Plan-Decisions", "Backlog/Backlog-Runs"):
            self.write(self.main, f"planwise/{folder}/20260101-000000.json", b"{}")
        self.write(self.main, "planwise/Backlog/Backlog-Runs/refine/12.md", b"facts\n")
        # A user's own file with a similar name, outside the drafts folder, is copied.
        self.write(self.main, "planwise/Plans/2024-01-02-draft-api.md", b"notes\n")
        self.write(self.main, "planwise/Plans/poetry.lock", b"lock\n")
        worktree_seed.seed(self.w1)
        self.assertEqual(sorted(tree(self.w1 / "planwise")),
                         ["Backlog/Backlog-Runs/refine/12.md", "Feedback/Feedback-Drafts/2024-01-02-bug-x.md",
                          "Plans/2024-01-02-draft-api.md", "Plans/p.md", "Plans/poetry.lock", "config.yaml"])

    def test_h2_the_drafts_folder_follows_the_config(self):
        self.write(self.main, "planwise/config.yaml", CONFIG + b'  feedback_dir: "Notes"\r\n')
        self.write(self.main, "planwise/Notes/2024-01-02-draft-bug-x.md", b"private\n")
        worktree_seed.seed(self.w1)
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["config.yaml"])

    def test_i_a_config_at_the_project_root_copies_nothing(self):
        self.write(self.main, "config.yaml", CONFIG)
        before = tree(self.w1)
        result = self.run_script("worktree_seed.py")
        self.assertEqual((result.returncode, result.stdout.strip()), (1, worktree_seed.FLAT_LAYOUT))
        self.assertEqual(tree(self.w1), before)

    def test_j_an_interrupted_copy_leaves_no_config_and_a_rerun_finishes(self):
        self.uncommitted_planwise()
        real, calls = shutil.copy2, []
        sim = self.enterContext(simulated_errors())

        def fail_on_third(src, dst):
            calls.append(src)
            if len(calls) == 3:
                Path(dst).write_bytes(b"pro")  # a real copy stops after some bytes
                raise sim.error(OSError("disk full"))
            return real(src, dst)

        with mock.patch.object(worktree_seed.shutil, "copy2", fail_on_third), self.assertRaises(OSError):
            worktree_seed.seed(self.w1)
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["Plans/p.md"])
        self.assertEqual(worktree_seed.seed(self.w1), ["planwise"])
        self.assertEqual((self.w1 / "planwise/config.yaml").read_bytes(), CONFIG)

    def test_l_a_file_removed_during_the_copy_is_left_out(self):
        self.uncommitted_planwise()
        real = shutil.copy2

        def remove_first(src, dst):
            if Path(src).name == "p.md":
                Path(src).unlink()
            return real(src, dst)

        with mock.patch.object(worktree_seed.shutil, "copy2", remove_first):
            self.assertEqual(worktree_seed.seed(self.w1), ["planwise", ".claude/rules/planwise"])
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["config.yaml"])

    def test_m_another_config_in_the_worktree_does_not_count_as_this_project(self):
        self.write(self.main, "a-sample/config.yaml", CONFIG)
        self.git("add", "a-sample")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "sample")
        w2 = self.main / ".claude" / "worktrees" / "w2"
        self.git("worktree", "add", "-q", str(w2))
        self.uncommitted_planwise()
        self.assertEqual(worktree_seed.seed(w2), ["planwise", ".claude/rules/planwise"])

    def test_n_a_broken_config_in_the_worktree_is_reported(self):
        self.uncommitted_planwise()
        self.write(self.w1, "planwise/config.yaml", b"")
        result = self.run_script("worktree_seed.py")
        self.assertEqual((result.returncode, result.stdout.strip()), (1, worktree_seed.BROKEN_CONFIG))
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["config.yaml"])

    def test_o_a_project_in_a_subfolder(self):
        self.write(self.main, "services/app/planwise/config.yaml", CONFIG)
        app = self.w1 / "services" / "app"
        inner = app / "src"
        inner.mkdir(parents=True)
        for label, args, cwd in (("by path", ("--project-root", str(app)), self.w1), ("from below", (), inner)):
            with self.subTest(label):
                shutil.rmtree(app / "planwise", ignore_errors=True)
                result = self.run_script("worktree_seed.py", *args, cwd=cwd)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual((app / "planwise/config.yaml").read_bytes(), CONFIG)

    def test_p_a_linked_folder_is_copied_and_a_link_loop_ends(self):
        self.uncommitted_planwise()
        self.write(self.tmp, "shared/s.md", b"shared\n")
        link_folder(self.tmp / "shared", self.main / "planwise" / "Shared")
        link_folder(self.main / "planwise", self.main / "planwise" / "Loop")
        # Two folders that point into each other, and a link whose target is gone.
        self.write(self.main, "planwise/A/a.md", b"a\n")
        self.write(self.main, "planwise/B/b.md", b"b\n")
        link_folder(self.main / "planwise" / "B", self.main / "planwise" / "A" / "toB")
        link_folder(self.main / "planwise" / "A", self.main / "planwise" / "B" / "toA")
        (self.tmp / "gone").mkdir()
        link_folder(self.tmp / "gone", self.main / "planwise" / "Dangling")
        (self.tmp / "gone").rmdir()
        worktree_seed.seed(self.w1)
        self.assertEqual(sorted(tree(self.w1 / "planwise")),
                         ["A/a.md", "A/toB/b.md", "B/b.md", "B/toA/a.md", "Plans/p.md", "Shared/s.md", "config.yaml"])

    def test_p2_a_planwise_folder_that_is_a_link_keeps_its_name(self):
        self.write(self.tmp, "notes/config.yaml", CONFIG)
        link_folder(self.tmp / "notes", self.main / "planwise")
        self.assertEqual(worktree_seed.seed(self.w1), ["planwise"])
        self.assertEqual((self.w1 / "planwise/config.yaml").read_bytes(), CONFIG)

    def test_q_a_worktree_whose_main_checkout_lost_the_config_keeps_its_own(self):
        self.write(self.w1, "planwise/config.yaml", CONFIG)
        (self.w1 / "src").mkdir()
        for cwd in (self.w1, self.w1 / "src"):
            with self.subTest(cwd=cwd.name):
                result = self.run_script("worktree_seed.py", cwd=cwd)
                self.assertEqual((result.returncode, result.stdout.strip()), (0, worktree_seed.CONFIG_PRESENT))

    def test_r_a_worktree_of_a_bare_repository_is_a_worktree(self):
        bare = self.tmp / "bare.git"
        self.git("clone", "-q", "--bare", str(self.main), str(bare))
        wt = self.tmp / "wt"
        subprocess.run(["git", "worktree", "add", "-q", str(wt), "-b", "other"], cwd=bare, check=True,
                       capture_output=True, timeout=60)
        result = self.run_script("worktree_seed.py", cwd=wt)
        self.assertEqual((result.returncode, result.stdout.strip()), (1, worktree_seed.NO_MAIN_CHECKOUT))
        self.write(wt, "planwise/config.yaml", CONFIG)
        result = self.run_script("worktree_seed.py", cwd=wt)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, worktree_seed.CONFIG_PRESENT))

    def test_s_a_handler_init_below_the_project_seeds_the_project(self):
        self.uncommitted_planwise()
        (self.w1 / "src").mkdir()
        result = self.run_script("init_project.py", "--name", "t", "--auto-from", "plan", cwd=self.w1 / "src")
        self.assertIn(SEEDED + "planwise", result.stdout, result.stderr)
        self.assertEqual((self.w1 / "planwise/config.yaml").read_bytes(), CONFIG)
        self.assertEqual(tree(self.w1 / "src"), {})

    def test_t_a_handler_init_never_builds_beside_a_config_it_cannot_copy(self):
        self.write(self.main, "config.yaml", CONFIG)
        result = self.init("--auto-from", "plan")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(worktree_seed.FLAT_LAYOUT, result.stderr)
        self.assertFalse((self.w1 / "planwise").exists())

    def test_u_a_run_id_resolves_to_the_state_file_in_the_main_checkout(self):
        self.uncommitted_planwise()
        state = "planwise/Plans/Plan-Runs/20260101-000000.json"
        self.write(self.main, state, b"{}")
        worktree_seed.seed(self.w1)
        config = {"_plans_dir": str(self.w1 / "planwise" / "Plans")}
        self.assertEqual(auto_run.resolve_state_path(config, "20260101-000000"), self.main / state)
        self.assertEqual(auto_run.resolve_state_path(config, "20270101-000000").parent, (self.w1 / state).parent)
        runs = self.w1 / "planwise" / "Plans" / "Plan-Runs"
        self.assertEqual(install_check.state_files(runs), [self.main / state])
        self.write(self.w1, state, b"{}")
        self.assertEqual(auto_run.resolve_state_path(config, "20260101-000000"), self.w1 / state)
        self.assertEqual(install_check.state_files(runs), [self.w1 / state])

    def test_u2_status_and_the_open_run_check_see_a_run_of_the_main_checkout(self):
        self.uncommitted_planwise()
        self.write(self.main, "planwise/Plans/Plan-Runs/20260101-000000.json", b"not json")
        self.write(self.main, "planwise/Backlog/Backlog-Runs/20260102-000000.json", b"not json")
        worktree_seed.seed(self.w1)
        for script, run in (("auto_run.py", "20260101-000000"), ("backlog_loop.py", "20260102-000000")):
            with self.subTest(script):
                result = self.run_script(script, "--config", "planwise/config.yaml", "--status")
                self.assertIn(run, result.stdout, result.stderr)

    def test_u3_a_plan_chain_of_the_main_checkout_is_found_by_its_id(self):
        self.uncommitted_planwise()
        run = "20260103-000000"
        state = f"planwise/Plans/Plan-Chains/{run}.json"
        self.write(self.main, state, b"not json")
        worktree_seed.seed(self.w1)
        config = {"_plans_dir": str(self.w1 / "planwise" / "Plans")}
        self.assertEqual(plan_chain.resolve_state_path(config, run), self.main / state)
        self.assertEqual(plan_chain.resolve_state_path(config, "20270101-000000").parent, (self.w1 / state).parent)
        listed = self.run_script("plan_chain.py", "--config", "planwise/config.yaml", "--status")
        self.assertIn(run, listed.stdout, listed.stderr)
        self.write(self.w1, state, b"{}")
        self.assertEqual(plan_chain.resolve_state_path(config, run), self.w1 / state)

    def test_u4_a_loop_of_the_main_checkout_is_reconciled_from_the_worktree(self):
        self.uncommitted_planwise()
        loop = "20260102-000000"
        body = {"schema_version": 1, "run_id": loop, "ended": "2026-01-02", "items": {"003": {"outcome": "COMPLETE"}}}
        self.write(self.main, f"planwise/Backlog/Backlog-Runs/{loop}.json", b"{}")
        worktree_seed.seed(self.w1)
        state = {"current": {"loop_run": loop}, "counters": {"items_closed": 0},
                 "items": {"003": {"loop_run": loop, "closed": False}}}
        read = []
        with mock.patch.object(auto_run, "load_run", side_effect=lambda path: read.append(Path(path)) or body):
            notes = auto_run.reconcile_loop({"_backlog_dir": str(self.w1 / "planwise" / "Backlog")}, state)
        self.assertEqual(read, [self.main / "planwise" / "Backlog" / "Backlog-Runs" / f"{loop}.json"])
        self.assertEqual(notes, ["item 003: loop outcome COMPLETE"])
        self.assertTrue(state["items"]["003"]["closed"])

    def test_v2_a_planwise_folder_with_its_own_repository_is_not_copied(self):
        # A copy would be a second repository, and its commits would go with the worktree.
        for name, data in (("a repository", None), ("a submodule", b"gitdir: ../.git/modules/planwise\n")):
            with self.subTest(name):
                shutil.rmtree(self.main / "planwise", ignore_errors=True)
                self.uncommitted_planwise()
                if data is None:
                    self.write(self.main, "planwise/.git/HEAD", b"ref: refs/heads/main\n")
                else:
                    self.write(self.main, "planwise/.git", data)
                result = self.run_script("worktree_seed.py")
                self.assertEqual((result.returncode, result.stdout.strip()), (1, worktree_seed.OWN_REPOSITORY))
                self.assertFalse((self.w1 / "planwise").exists())
                self.assertFalse((self.w1 / ".claude").exists())
                with self.assertRaisesRegex(OSError, "repository of its own"):
                    worktree_seed.seed(self.w1)

    def test_v3_git_data_below_the_planwise_folder_stays_behind(self):
        self.uncommitted_planwise()
        self.write(self.main, "planwise/Notes/.git/HEAD", b"ref: refs/heads/main\n")
        self.write(self.main, "planwise/Notes/n.md", b"note\n")
        self.write(self.main, "planwise/Linked/.git", b"gitdir: elsewhere\n")
        self.assertEqual(worktree_seed.seed(self.w1), ["planwise", ".claude/rules/planwise"])
        self.assertTrue((self.w1 / "planwise/Notes/n.md").is_file())
        self.assertEqual([p for p in (self.w1 / "planwise").rglob("*") if p.name == ".git"], [])

    def test_v4_a_second_seed_waits_for_the_first_one(self):
        self.uncommitted_planwise()
        real, others = shutil.copy2, []

        def start_another(src, dst):
            if not others:  # the other process starts while this one copies
                others.append(subprocess.Popen(
                    [sys.executable, "-B", str(SCRIPTS_DIR / "worktree_seed.py")], cwd=self.w1, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8"))
                with contextlib.suppress(subprocess.TimeoutExpired):
                    others[0].wait(timeout=2)
            return real(src, dst)

        with mock.patch.object(worktree_seed.shutil, "copy2", start_another):
            self.assertEqual(worktree_seed.seed(self.w1), ["planwise", ".claude/rules/planwise"])
        out, _none = others[0].communicate(timeout=60)
        self.assertEqual((others[0].returncode, out.strip()), (0, worktree_seed.CONFIG_PRESENT))
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["Plans/p.md", "config.yaml"])
        self.assertEqual(sorted(tree(self.w1 / ".claude")), ["rules/planwise/r.md"])

    def killed_seed(self):
        """A process that ends between the copy of p.md and its rename, where no handler of its own runs."""
        code = ("import os, shutil, sys; sys.path.insert(0, sys.argv[1]); import worktree_seed; real = shutil.copy2\n"
                "def copy(src, dst):\n    real(src, dst)\n    if src.name == 'p.md': os._exit(7)\n"
                "worktree_seed.shutil.copy2 = copy\nworktree_seed.seed(sys.argv[2])\n")
        done = subprocess.run([sys.executable, "-B", "-c", code, str(SCRIPTS_DIR), str(self.w1)], check=False, timeout=60)
        self.assertEqual(done.returncode, 7)
        self.assertEqual(len([name for name in tree(self.w1 / "planwise") if name.endswith(".seed.tmp")]), 1)

    def test_v5_a_seed_that_was_killed_leaves_nothing_after_the_next_one(self):
        def nothing():
            pass

        def session_writes():
            self.write(self.w1, "planwise/Plans/p.md", b"mine\n")

        def main_drops():
            os.chmod(self.main / "planwise/Plans/p.md", 0o600)
            (self.main / "planwise/Plans/p.md").unlink()

        for name, mode, between, files in (
                ("the same file again", 0o600, nothing, ["Plans/p.md", "config.yaml"]),
                ("a read-only file", 0o400, nothing, ["Plans/p.md", "config.yaml"]),
                ("a file that a session wrote", 0o600, session_writes, ["Plans/p.md", "config.yaml"]),
                ("a file that main lost", 0o600, main_drops, ["config.yaml"])):
            with self.subTest(name):
                for path in (self.main / "planwise", self.w1 / "planwise"):
                    for file in [file for file in path.rglob("*") if file.is_file()]:
                        os.chmod(file, 0o600)  # Windows deletes no read-only file
                    shutil.rmtree(path, ignore_errors=True)
                self.uncommitted_planwise()
                os.chmod(self.main / "planwise/Plans/p.md", mode)
                self.killed_seed()
                between()
                result = self.run_script("worktree_seed.py")
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(sorted(tree(self.w1 / "planwise")), files)
        self.assertEqual(sorted(tree(self.w1 / ".claude")), ["rules/planwise/r.md"])

    def test_v5b_a_present_config_does_not_keep_the_unfinished_copies(self):
        self.uncommitted_planwise()
        self.killed_seed()
        self.write(self.w1, "planwise/config.yaml", CONFIG)
        with worktree_seed._seed_lock(self.w1):  # they can be those of a seed that still runs
            self.assertEqual(worktree_seed.seed(self.w1), [])
            self.assertEqual(len(tree(self.w1 / "planwise")), 2)
        self.assertEqual(worktree_seed.seed(self.w1), [])
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["config.yaml"])

    def test_v6_a_seed_stops_waiting_with_a_reason(self):
        self.uncommitted_planwise()
        with mock.patch.object(worktree_seed, "LOCK_WAIT", 0.1), worktree_seed._seed_lock(self.w1), \
                self.assertRaisesRegex(OSError, "another copy into this worktree did not end"):
            worktree_seed.seed(self.w1)
        self.assertFalse((self.w1 / "planwise").exists())
        self.assertEqual(worktree_seed.seed(self.w1), ["planwise", ".claude/rules/planwise"])

    def test_v7_a_system_without_locks_still_seeds(self):
        self.uncommitted_planwise()
        sim = self.enterContext(simulated_errors())
        with mock.patch.object(worktree_seed, "try_lock", side_effect=sim.side_effect(OSError(errno.ENOLCK, "no locks"))):
            self.assertEqual(worktree_seed.seed(self.w1), ["planwise", ".claude/rules/planwise"])

    def test_v7b_a_git_folder_that_takes_no_lock_file_stops_no_seed(self):
        self.uncommitted_planwise()
        with mock.patch.object(worktree_seed, "LOCK_NAME", "no-such-folder/seed.lock"):
            self.assertEqual(worktree_seed.seed(self.w1), ["planwise", ".claude/rules/planwise"])

    def test_v7c_a_project_folder_that_the_worktree_lacks_is_locked_too(self):
        self.write(self.main, "services/app/planwise/config.yaml", CONFIG)
        project = self.w1 / "services" / "app"
        with mock.patch.object(worktree_seed, "LOCK_WAIT", 0.1), worktree_seed._seed_lock(project) as locked:
            self.assertTrue(locked)
            with self.assertRaisesRegex(OSError, "did not end"):
                worktree_seed.seed(project)
        self.assertEqual(worktree_seed.seed(project), ["planwise"])

    def test_v7d_two_seeds_without_a_lock_do_not_share_a_temporary_file(self):
        self.uncommitted_planwise()
        real, names, inner = shutil.copy2, [], []

        def other_seed_first(src, dst):
            names.append(dst)
            done = real(src, dst)
            if not inner:
                inner.append(None)
                inner[0] = worktree_seed.seed(self.w1)
            return done

        with mock.patch.object(worktree_seed, "LOCK_NAME", "no-such-folder/seed.lock"), \
                mock.patch.object(worktree_seed.shutil, "copy2", other_seed_first):
            worktree_seed.seed(self.w1)
        self.assertEqual(inner, [["planwise", ".claude/rules/planwise"]])
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["Plans/p.md", "config.yaml"])

    def test_v8_a_file_that_appears_during_its_copy_keeps_its_bytes(self):
        self.uncommitted_planwise()
        real = worktree_seed._publish

        def a_session_writes(partial, dest):
            if dest.name == "p.md":  # after every look at `dest`, right before the rename
                self.write(self.w1, "planwise/Plans/p.md", b"mine\n")
            return real(partial, dest)

        with mock.patch.object(worktree_seed, "_publish", a_session_writes):
            worktree_seed.seed(self.w1)
        self.assertEqual(tree(self.w1 / "planwise"), {"Plans/p.md": b"mine\n", "config.yaml": CONFIG})

    def test_v9_a_file_system_without_hard_links_still_seeds(self):
        self.uncommitted_planwise()
        sim = self.enterContext(simulated_errors(expect=0 if os.name == "nt" else 3))  # Windows renames
        with mock.patch.object(worktree_seed.os, "link", side_effect=sim.side_effect(OSError(errno.EPERM, "no links"))):
            self.assertEqual(worktree_seed.seed(self.w1), ["planwise", ".claude/rules/planwise"])
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["Plans/p.md", "config.yaml"])

    def test_va_a_handler_init_that_another_seed_overtook_builds_no_second_project(self):
        """The other seed ends while init waits for it, or right before init looks."""
        for folder, start in (("planwise", "src"), ("pm", "."), ("planwise", ".")):
            for waits in (True, False):
                with self.subTest(folder=folder, start=start, waits=waits):
                    self.setUp()
                    self.uncommitted_planwise(folder=folder)
                    (self.w1 / "src").mkdir()
                    argv = [sys.executable, "-B", str(SCRIPTS_DIR / "init_project.py"), "--name", "t", "--scope", "project", "--auto-from", "plan"]
                    env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), CLAUDE_CONFIG_DIR=str(self.home / ".claude"))
                    init = None
                    if waits:
                        with worktree_seed._seed_lock(self.w1):
                            init = subprocess.Popen(argv, cwd=self.w1 / start, env=env, stdout=subprocess.PIPE,
                                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8")
                            with contextlib.suppress(subprocess.TimeoutExpired):
                                init.wait(timeout=2)
                            with mock.patch.object(worktree_seed, "_seed_lock", lambda _root: contextlib.nullcontext(False)):
                                worktree_seed.seed(self.w1)
                    else:
                        worktree_seed.seed(self.w1)
                        init = subprocess.Popen(argv, cwd=self.w1 / start, env=env, stdout=subprocess.PIPE,
                                                stderr=subprocess.STDOUT, text=True, encoding="utf-8")
                    out, _none = init.communicate(timeout=60)
                    self.assertEqual(init.returncode, 0, out)
                    self.assertIn("Init complete", out)
                    self.assertEqual(sorted(tree(self.w1 / folder)), ["Plans/p.md", "config.yaml"], out)
                    self.assertEqual([path.parent.name for path in self.w1.rglob("config.yaml")], [folder])

    def test_v_a_file_the_worktree_branch_moved_does_not_come_back(self):
        self.write(self.main, "planwise/Backlog/12.md", b"item\n")
        self.write(self.main, ".gitignore", b"planwise/config.yaml\n")
        self.git("add", ".gitignore", "planwise")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "items")
        w2 = self.main / ".claude" / "worktrees" / "w2"
        self.git("worktree", "add", "-q", str(w2))
        (w2 / "planwise/Backlog/Archive").mkdir()
        self.git("-C", str(w2), "mv", "planwise/Backlog/12.md", "planwise/Backlog/Archive/12.md")
        self.git("-C", str(w2), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "archive")
        self.uncommitted_planwise()
        worktree_seed.seed(w2)
        self.assertEqual(sorted(tree(w2 / "planwise")), ["Backlog/Archive/12.md", "Plans/p.md", "config.yaml"])

    def test_w_a_config_committed_after_the_worktree_was_made_is_copied(self):
        self.uncommitted_planwise()
        self.git("add", "planwise")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "planwise")
        worktree_seed.seed(self.w1)
        self.assertEqual(sorted(tree(self.w1 / "planwise")), ["Plans/p.md", "config.yaml"])

    def test_y_the_plan_preflight_seeds_before_it_prints_the_card(self):
        self.run_script("init_project.py", "--name", "t", cwd=self.main)
        listed = self.run_script("skill_preflight.py", "list", "", "")
        self.assertIn("PLANWISE_LIST_FALLBACK", listed.stdout)
        self.assertFalse((self.w1 / "planwise").exists())
        first = self.run_script("skill_preflight.py", "plan", "", "").stdout
        self.assertLess(first.index("planwise: " + SEEDED + "planwise"), first.index("<!-- planwise:plan:begin -->"))
        self.assertNotIn("PLANWISE_PLAN_FALLBACK", first)
        self.assertIn("NEXT:", first)
        self.assertIn((self.w1 / "planwise" / "config.yaml").as_posix(), first.replace("\\", "/"))
        self.assertNotIn(SEEDED, self.run_script("skill_preflight.py", "plan", "", "").stdout)

    def test_y2_a_refused_seed_leaves_one_notice_and_the_fallback_line(self):
        self.write(self.main, "config.yaml", CONFIG)
        result = self.run_script("skill_preflight.py", "plan", "", "")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"planwise: the copy from the main checkout failed: {worktree_seed.FLAT_LAYOUT}", result.stdout)
        self.assertIn("PLANWISE_PLAN_FALLBACK: FileNotFoundError: config.yaml not found", result.stdout)

    def test_x_the_manual_init_procedure_stops_on_a_refused_seed(self):
        text = (SCRIPTS_DIR.parent / "handlers" / "init-fallback.md").read_text(encoding="utf-8")
        prefix = "error: the copy from the main checkout failed"
        self.assertLess(text.index(prefix), text.index("### Step 3"))
        self.write(self.main, "config.yaml", CONFIG)
        self.assertTrue(self.init("--auto-from", "plan").stderr.startswith(prefix))

    def test_k_a_given_root_ignores_a_config_one_level_below_it(self):
        self.write(self.main, "planwise/backup/config.yaml", CONFIG)
        result = self.run_script("worktree_seed.py", "--root", "planwise")
        self.assertEqual((result.returncode, result.stdout.strip()), (1, worktree_seed.NO_MAIN_CONFIG))


class TestHandlersRunTheSeed(unittest.TestCase):
    """A session that enters a worktree after its config gate passed never reaches init."""

    def test_each_step_that_enters_a_worktree_runs_the_script_and_says_what_exit_1_does(self):
        handlers = SCRIPTS_DIR.parent / "handlers"
        for name, marker in (
            ("run-Part-2-AutoRun.md", "- **Worktree, before the first edit.**"),
            ("plan-chaining.md", "3. **Enter the worktree first when unattended.**"),
            ("plan-chaining.md", "1. When the mode is `unattended`"),
            ("plan.md", "| `--plan-mode` flag, a Standard result, in a background session"),
        ):
            with self.subTest(handler=name, step=marker):
                lines = (handlers / name).read_text(encoding="utf-8").splitlines()
                step = next(line for line in lines if line.strip().startswith(marker))
                self.assertIn("worktree_seed.py", step)
                self.assertIn("call `EnterWorktree`", step)
                if name == "plan-chaining.md" and step.startswith("3."):
                    text = "\n".join(lines)
                    start = text[text.index("## Start Turn"):text.index("## Design Turn")]
                    self.assertIn("On exit 1 of either script", start)
                else:
                    self.assertRegex(step, "exits? 1")
                if not step.startswith("1."):
                    self.assertIn(f"`{worktree_seed.NOT_A_WORKTREE}`", step)


if __name__ == "__main__":
    unittest.main()
