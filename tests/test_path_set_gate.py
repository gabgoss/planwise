"""Tests for path_set_gate.py."""
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import path_set_gate as psg

TEMPLATE = Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "templates" / "orchestration.md"


def _lists(tmp_path, changed, allowed, expected):
    paths = []
    for name, rows in (("c", changed), ("a", allowed), ("e", expected)):
        p = tmp_path / f"{name}.txt"
        p.write_bytes(("\r\n".join(rows) + "\r\n").encode())  # CRLF on purpose
        paths.append(str(p))
    return paths


def test_empty_difference_exits_zero(tmp_path):
    args = _lists(tmp_path, ["x/a.md", "x/b.md"], ["x/a.md"], ["x/b.md"])
    assert psg.main(args) == 0


def test_unexpected_path_exits_one(tmp_path, capsys):
    args = _lists(tmp_path, ["x/a.md", "x/stray.md"], ["x/a.md"], [])
    assert psg.main(args) == 1
    assert "UNEXPECTED: x/stray.md" in capsys.readouterr().out


def test_stdin_changed_list(tmp_path, monkeypatch):
    _, a, e = _lists(tmp_path, [], ["x/a.md"], [])
    monkeypatch.setattr(sys, "stdin", io.StringIO("x/a.md\n"))
    assert psg.main(["-", a, e]) == 0


def test_utf16_list_exits_two(tmp_path, capsys):
    changed, allowed, expected = _lists(tmp_path, ["x/a.md"], ["x/a.md"], [])
    Path(changed).write_bytes("x/a.md\r\n".encode("utf-16"))  # PowerShell > output
    assert psg.main([changed, allowed, expected]) == 2
    assert capsys.readouterr().err.startswith("Error:")


def test_counts_of_every_input_are_printed(tmp_path, capsys):
    args = _lists(tmp_path, [], [], [])
    assert psg.main(args) == 0
    assert "changed=0 allowed=0 expected=0" in capsys.readouterr().out


def test_usage_exit_two(tmp_path):
    assert psg.main([]) == 2
    assert psg.main(["nope.txt", "nope2.txt", "nope3.txt"]) == 2


def _run_script(argv):
    return subprocess.run(
        [sys.executable, "-B", psg.__file__, *argv], capture_output=True, text=True, encoding="utf-8", check=False
    )


@pytest.mark.parametrize("argv", [["--help"], ["-h"], ["list", "--help"], ["list", "-h"]], ids=" ".join)
def test_help_exits_zero_with_the_usage_on_stdout(argv):
    done = _run_script(argv)
    assert (done.returncode, done.stderr) == (0, "")
    assert "usage:" in done.stdout.lower()


@pytest.mark.parametrize("argv", [[], ["bogus"]], ids=["no argument", "unknown command"])
def test_a_wrong_call_exits_two_with_the_usage_on_stderr(argv):
    done = _run_script(argv)
    assert (done.returncode, done.stdout) == (2, "")
    assert "Usage:" in done.stderr


def test_compare_form_accepts_a_changed_list_named_list(tmp_path, monkeypatch):
    _, allowed, expected = _lists(tmp_path, [], ["x/a.md"], [])
    (tmp_path / "list").write_bytes(b"x/a.md\n")
    monkeypatch.chdir(tmp_path)
    assert psg.main(["list", allowed, expected]) == 0


# --- Real-git arms: the scaffolded "wrote nothing under X" listing with a commit leg ---

_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def _git(repo, *args):
    done = subprocess.run(
        [*_GIT, *args], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8"
    )
    return done.stdout


def _commit_file(repo, rel, text="x\n"):
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode())
    _git(repo, "add", "--", rel)
    _git(repo, "commit", "-q", "-m", f"add {rel}")


def _listing(repo, sha, commit_leg=True):
    """Run the listing legs as argv lists and return their sorted union."""
    out = _git(repo, "diff", "--name-only", "HEAD", "--", "x")
    out += _git(repo, "ls-files", "--others", "--exclude-standard", "--", "x")
    if commit_leg:
        out += _git(repo, "log", "--name-only", "--format=", f"{sha}..HEAD", "--", "x")
    return sorted({ln.strip() for ln in out.splitlines() if ln.strip()})


def _write_list(path, rows):
    path.write_bytes(("".join(f"{r}\n" for r in rows)).encode())  # LF-only
    return str(path)


def _gate(tmp_path, after, before, peer):
    args = [
        _write_list(tmp_path / "after.txt", after),
        _write_list(tmp_path / "before.txt", before),
        _write_list(tmp_path / "peer.txt", peer),
    ]
    return psg.main(args)


def _correct_listing_line(text):
    """Return the CORRECT-block line that writes the before list, or None."""
    for line in text.splitlines():
        if 'path_set_gate.py" list --since {dispatch sha}' in line and "{before list}" in line:
            return line
    return None


def _list(repo, sha, work, *paths, repo_dir=None):
    """Run the `list` subcommand into a file and return its rows."""
    out = work / "list.txt"
    argv = ["list", "--since", sha, "--repo", str(repo_dir or repo), "--out", str(out), "--"]
    assert psg.main([*argv, *(paths or ("x",))]) == 0
    data = out.read_bytes()
    assert b"\r" not in data
    assert data == b"" or data.endswith(b"\n")
    return data.decode("utf-8").splitlines()


def _head(repo):
    return _git(repo, "rev-parse", "HEAD").strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
class TestCommitLegWithRealGit:
    @pytest.fixture
    def repo(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        _git(repo, "init", "-q")
        _commit_file(repo, "x/seed.md")
        sha = _git(repo, "rev-parse", "HEAD").strip()
        work = tmp_path / "lists"
        work.mkdir()
        return repo, sha, work

    def test_a_no_change_exits_zero(self, repo):
        root, sha, work = repo
        before = _listing(root, sha)
        assert before == []
        assert _gate(work, _listing(root, sha), before, []) == 0

    def test_b_own_commit_exits_one(self, repo, capsys):
        root, sha, work = repo
        before = _listing(root, sha)
        _commit_file(root, "x/own.md")
        after = _listing(root, sha)
        assert after == ["x/own.md"]
        assert _gate(work, after, before, []) == 1
        assert "UNEXPECTED: x/own.md" in capsys.readouterr().out

    def test_c_classed_peer_commit_exits_zero(self, repo):
        root, sha, work = repo
        before = _listing(root, sha)
        _commit_file(root, "x/peer.md")
        peer_sha = _git(root, "rev-parse", "HEAD").strip()
        peer_paths = [p for p in _git(root, "show", "--name-only", "--format=", peer_sha).splitlines() if p]
        assert peer_paths == ["x/peer.md"]
        assert _gate(work, _listing(root, sha), before, peer_paths) == 0

    def test_d_old_two_leg_listing_is_blind_to_own_commit(self, repo):
        root, sha, work = repo
        before = _listing(root, sha, commit_leg=False)
        _commit_file(root, "x/own.md")
        after = _listing(root, sha, commit_leg=False)
        assert after == []  # the commit removed its path from the dirty set
        assert _gate(work, after, before, []) == 0  # known-bad: the old form passes an own commit

    def test_f_list_matches_the_three_leg_union(self, repo):
        root, sha, work = repo
        assert _list(root, sha, work) == _listing(root, sha) == []
        _commit_file(root, "x/own.md")
        assert _list(root, sha, work) == _listing(root, sha) == ["x/own.md"]
        (root / "x" / "new.md").write_bytes(b"n\n")
        assert _list(root, sha, work) == _listing(root, sha) == ["x/new.md", "x/own.md"]
        (root / "x" / "seed.md").write_bytes(b"edited\n")
        assert _list(root, sha, work) == _listing(root, sha)
        assert "x/seed.md" in _listing(root, sha)

    def test_f_list_count_goes_to_stderr(self, repo, capsys):
        root, sha, work = repo
        _commit_file(root, "x/own.md")
        capsys.readouterr()
        _list(root, sha, work)
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.startswith("listed=1\n")

    def test_f_stdout_bytes_are_lf_only(self, repo):
        root, sha, _ = repo
        _commit_file(root, "x/own.md")
        _commit_file(root, "x/sp ace-é.md")
        done = subprocess.run(
            [sys.executable, "-B", psg.__file__, "list", "--since", sha, "--repo", str(root), "--", "x"],
            capture_output=True, check=False,
        )
        assert done.returncode == 0, done.stderr
        assert done.stdout == "x/own.md\nx/sp ace-é.md\n".encode()
        assert done.stderr.startswith(b"listed=2")

    def test_g_subdirectory_repo_lists_paths_from_the_root(self, repo):
        root, _, work = repo
        _commit_file(root, "x/sub/dirty.md")
        sha = _head(root)
        _git(root, "config", "diff.relative", "true")
        _commit_file(root, "x/sub/committed.md")
        (root / "x" / "sub" / "dirty.md").write_bytes(b"edited\n")
        (root / "x" / "sub" / "untracked.md").write_bytes(b"n\n")
        rows = _list(root, sha, work, ".", repo_dir=root / "x" / "sub")
        assert rows == ["x/sub/committed.md", "x/sub/dirty.md", "x/sub/untracked.md"]

    def test_h_committed_rename_lists_both_paths(self, repo):
        root, _, work = repo
        _git(root, "config", "diff.renames", "true")
        _commit_file(root, "x/old.md", "one\ntwo\nthree\n")
        sha = _head(root)
        _git(root, "mv", "x/old.md", "x/new.md")
        _git(root, "commit", "-q", "-m", "rename")
        assert _list(root, sha, work) == ["x/new.md", "x/old.md"]

    def test_h_staged_rename_lists_both_paths(self, repo):
        root, _, work = repo
        _git(root, "config", "diff.renames", "true")
        _commit_file(root, "x/old.md", "one\ntwo\nthree\n")
        sha = _head(root)
        _git(root, "mv", "x/old.md", "x/new.md")
        assert _list(root, sha, work) == ["x/new.md", "x/old.md"]

    def test_h_log_follow_does_not_widen_a_one_file_path(self, repo):
        root, _, work = repo
        _commit_file(root, "x/old.md", "one\ntwo\nthree\n")
        sha = _head(root)
        _commit_file(root, "x/old.md", "one\ntwo\nthree\nfour\n")
        _git(root, "mv", "x/old.md", "x/new.md")
        _git(root, "commit", "-q", "-m", "rename")
        _git(root, "config", "log.follow", "true")
        assert _list(root, sha, work, "x/new.md") == ["x/new.md"]

    def test_i_side_commit_with_no_net_change_is_listed(self, repo):
        root, sha, work = repo
        main = _git(root, "symbolic-ref", "--short", "HEAD").strip()
        _git(root, "checkout", "-q", "-b", "side")
        _commit_file(root, "x/brief.md")
        _git(root, "rm", "-q", "x/brief.md")
        _git(root, "commit", "-q", "-m", "remove it again")
        _git(root, "checkout", "-q", main)
        _commit_file(root, "y/main.md")
        _git(root, "merge", "-q", "--no-edit", "side")
        assert _list(root, sha, work) == ["x/brief.md"]

    def test_i_discarded_side_commit_is_listed(self, repo):
        root, sha, work = repo
        main = _git(root, "symbolic-ref", "--short", "HEAD").strip()
        _git(root, "checkout", "-q", "-b", "side")
        _commit_file(root, "x/side.md")
        _git(root, "checkout", "-q", main)
        _commit_file(root, "y/main.md")
        _git(root, "merge", "-q", "-s", "ours", "-m", "discard side", "side")
        assert not (root / "x" / "side.md").exists()
        assert _list(root, sha, work) == ["x/side.md"]

    def test_i_octopus_merge_adds_no_message_line(self, repo):
        root, sha, work = repo
        main = _git(root, "symbolic-ref", "--short", "HEAD").strip()
        for name in ("one", "two"):
            _git(root, "checkout", "-q", "-b", name, sha)
            _commit_file(root, f"x/{name}.md")
        _git(root, "checkout", "-q", main)
        _commit_file(root, "x/main.md")
        _git(root, "merge", "-q", "--no-edit", "one", "two")
        assert len(_git(root, "log", "-1", "--format=%P").split()) == 3
        assert _list(root, sha, work) == ["x/main.md", "x/one.md", "x/two.md"]


def _merge_that_conflicts(root, ref):
    done = subprocess.run([*_GIT, "merge", "-q", ref], cwd=root, check=False, capture_output=True)
    assert done.returncode == 1, "the merge must stop on a real conflict"
    assert _git(root, "ls-files", "--unmerged")


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
class TestMergeCommitsWithRealGit:
    @pytest.fixture
    def merged(self, tmp_path):
        """A conflict merge. `virtual` holds both sides, so only the merge commit is after it."""
        root = tmp_path / "repo"
        root.mkdir()
        _git(root, "init", "-q")
        _git(root, "config", "core.autocrlf", "false")
        for rel in ("x/both.md", "x/extra.md", "x/restore.md"):
            _commit_file(root, rel, "seed\n")
        seed = _head(root)
        main = _git(root, "symbolic-ref", "--short", "HEAD").strip()
        _git(root, "checkout", "-q", "-b", "side")
        _commit_file(root, "x/only_side.md")
        _commit_file(root, "x/both.md", "side\n")
        side = _head(root)
        _git(root, "checkout", "-q", main)
        _commit_file(root, "x/only_main.md")
        _commit_file(root, "x/restore.md", "main\n")
        _commit_file(root, "x/both.md", "main\n")
        ours = _head(root)
        _merge_that_conflicts(root, "side")
        (root / "x" / "both.md").write_bytes(b"resolved\n")
        (root / "x" / "extra.md").write_bytes(b"edited while resolving\n")
        _git(root, "add", "--", "x")
        _git(root, "commit", "-q", "-m", "merge side")
        virtual = _git(
            root, "commit-tree", f"{ours}^{{tree}}", "-p", ours, "-p", side, "-m", "both sides"
        ).strip()
        work = tmp_path / "lists"
        work.mkdir()
        return root, seed, ours, virtual, work

    def test_resolution_files_are_listed_and_one_sided_files_are_not(self, merged):
        root, _, _, virtual, work = merged
        assert _list(root, virtual, work) == ["x/both.md", "x/extra.md"]

    def test_listing_since_the_seed_holds_every_side(self, merged):
        root, seed, _, _, work = merged
        assert _list(root, seed, work) == [
            "x/both.md", "x/extra.md", "x/only_main.md", "x/only_side.md", "x/restore.md",
        ]

    def test_resolution_that_reverts_one_side_is_listed(self, tmp_path, merged):
        root, _, ours, _, work = merged
        _git(root, "reset", "-q", "--hard", ours)
        _merge_that_conflicts(root, "side")
        _git(root, "checkout", "side", "--", "x")  # takes the side's whole folder
        (root / "x" / "only_main.md").write_bytes(b"x\n")
        _git(root, "add", "--", "x")
        _git(root, "commit", "-q", "-m", "merge side, take its x")
        assert (root / "x" / "restore.md").read_bytes() == b"seed\n"
        rows = _list(root, ours, work)
        assert "x/restore.md" in rows  # no commit after `ours` but the merge wrote it
        assert "x/only_main.md" not in rows

    def test_git_without_remerge_diff_warns_and_still_lists(self, merged, monkeypatch, capsys):
        root, _, _, virtual, work = merged
        monkeypatch.setattr(psg, "REMERGE", "--diff-merges=not-a-format")
        capsys.readouterr()
        assert _list(root, virtual, work) == ["x/both.md", "x/extra.md"]
        err = capsys.readouterr().err
        assert err.startswith("listed=2\n")
        assert "Warning:" in err


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
class TestListErrorsExitTwo:
    @pytest.fixture
    def repo(self, tmp_path):
        root = tmp_path / "repo"
        root.mkdir()
        _git(root, "init", "-q")
        _commit_file(root, "x/seed.md")
        return root, _head(root)

    def _fails(self, capsys, argv):
        capsys.readouterr()
        assert psg.main(argv) == 2
        captured = capsys.readouterr()
        assert captured.err.startswith("Error:"), captured.err
        assert captured.out == ""
        return captured.err

    def test_bad_base(self, repo, capsys, tmp_path):
        root, _ = repo
        out = tmp_path / "out.txt"
        for base in ("0" * 40, "no-such-ref", "", "--all", "HEAD..HEAD"):
            argv = ["list", f"--since={base}", "--repo", str(root), "--out", str(out), "--", "x"]
            self._fails(capsys, argv)
        assert not out.exists()

    def test_no_path(self, repo, capsys):
        root, sha = repo
        base = ["list", "--since", sha, "--repo", str(root)]
        for argv in (base, [*base, "--"], [*base, "x"]):
            self._fails(capsys, argv)

    def test_no_since(self, repo, capsys):
        self._fails(capsys, ["list", "--repo", str(repo[0]), "--", "x"])

    def test_not_a_repository(self, repo, capsys, tmp_path, monkeypatch):
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
        plain = tmp_path / "plain"
        plain.mkdir()
        self._fails(capsys, ["list", "--since", repo[1], "--repo", str(plain), "--", "x"])

    def test_unwritable_out(self, repo, capsys, tmp_path):
        root, sha = repo
        for out in (tmp_path, tmp_path / "no-such-folder" / "out.txt"):
            argv = ["list", "--since", sha, "--repo", str(root), "--out", str(out), "--", "x"]
            self._fails(capsys, argv)

    def test_missing_git(self, repo, tmp_path):
        root, sha = repo
        empty = tmp_path / "empty-path"
        empty.mkdir()
        done = subprocess.run(
            [sys.executable, "-B", psg.__file__, "list", "--since", sha, "--repo", str(root), "--", "x"],
            capture_output=True, check=False, env={**os.environ, "PATH": str(empty)},
        )
        assert done.returncode == 2, done.stderr
        assert done.stderr.startswith(b"Error:"), done.stderr
        assert b"Traceback" not in done.stderr
        assert done.stdout == b""


def _peer_list(repo, work, *commits, paths=("x",)):
    """Run `list --commit` into a file and return its rows."""
    out = work / "peer.txt"
    argv = ["list", "--repo", str(repo), "--out", str(out)]
    for sha in commits:
        argv += ["--commit", sha]
    assert psg.main([*argv, "--", *paths]) == 0
    data = out.read_bytes()
    assert b"\r" not in data
    return data.decode("utf-8").splitlines()


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
class TestCommitModeWithRealGit:
    @pytest.fixture
    def repo(self, tmp_path):
        root = tmp_path / "repo"
        root.mkdir()
        _git(root, "init", "-q")
        _git(root, "config", "core.autocrlf", "false")
        _git(root, "config", "core.quotePath", "true")
        _commit_file(root, "x/seed.md")
        work = tmp_path / "lists"
        work.mkdir()
        return root, _head(root), work

    def test_named_commits_only_spelled_like_the_since_list(self, repo):
        root, sha, work = repo
        _commit_file(root, "x/sp ace-é.md")
        first = _head(root)
        _commit_file(root, "x/own.md")
        _commit_file(root, "x/second.md")
        second = _head(root)
        _commit_file(root, "y/outside.md")
        outside = _head(root)
        rows = _peer_list(root, work, first, second, outside)
        assert rows == ["x/second.md", "x/sp ace-é.md"]
        assert set(rows) <= set(_list(root, sha, work))

    def test_a_peer_list_passes_the_gate(self, repo):
        root, sha, work = repo
        _list(root, sha, work)
        before = work / "before.txt"
        (work / "list.txt").replace(before)
        _commit_file(root, "x/é.md")
        peer = _head(root)
        _peer_list(root, work, peer)
        _list(root, sha, work)
        assert psg.main([str(work / "list.txt"), str(before), str(work / "peer.txt")]) == 0

    def test_peer_merge_lists_a_file_set_back_to_one_side(self, repo):
        root, _, work = repo
        _commit_file(root, "x/r.md", "seed\n")
        main = _git(root, "symbolic-ref", "--short", "HEAD").strip()
        _git(root, "checkout", "-q", "-b", "side")
        _commit_file(root, "y/side.md")
        _git(root, "checkout", "-q", main)
        _commit_file(root, "x/r.md", "main\n")
        _git(root, "merge", "-q", "--no-commit", "--no-ff", "side")
        _git(root, "checkout", "side", "--", "x/r.md")
        _git(root, "commit", "-q", "-m", "merge side, restore r")
        assert (root / "x" / "r.md").read_bytes() == b"seed\n"
        assert _peer_list(root, work, _head(root)) == ["x/r.md"]

    def test_since_and_commit_together_exit_two(self, repo, capsys):
        root, sha, _ = repo
        argv = ["list", "--repo", str(root), "--since", sha, "--commit", sha, "--", "x"]
        assert psg.main(argv) == 2
        assert capsys.readouterr().err.startswith("Error:")

    def test_bad_commit_exits_two(self, repo, capsys):
        root, _, _ = repo
        for commit in ("0" * 40, "--all", "HEAD..HEAD"):
            argv = ["list", "--repo", str(root), f"--commit={commit}", "--", "x"]
            assert psg.main(argv) == 2
            assert capsys.readouterr().err.startswith("Error:")


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
class TestBlindPathsWithRealGit:
    @pytest.fixture
    def repo(self, tmp_path):
        root = tmp_path / "repo"
        root.mkdir()
        _git(root, "init", "-q")
        (root / ".gitignore").write_bytes(b"ignored/\nnested/\n")
        _git(root, "add", "--", ".gitignore")
        _commit_file(root, "x/seed.md")
        (root / "ignored").mkdir()
        (root / "ignored" / "a.md").write_bytes(b"a\n")
        for name in ("nested", "embedded"):
            (root / name).mkdir()
            _git(root / name, "init", "-q")
            _commit_file(root / name, "x/in.md")
        return root, _head(root)

    def _run(self, capsys, root, sha, path):
        capsys.readouterr()
        code = psg.main(["list", "--since", sha, "--repo", str(root), "--", path])
        return code, capsys.readouterr().err

    @pytest.mark.parametrize("path", ["ignored", "ignored/a.md", "nested", "nested/x", "embedded"])
    def test_a_path_git_cannot_see_into_exits_two(self, repo, capsys, path):
        code, err = self._run(capsys, *repo, path)
        assert code == 2, err
        assert err.startswith("Error:")

    def test_the_nested_repository_lists_with_its_own_repo_option(self, repo, capsys):
        root = repo[0]
        code, err = self._run(capsys, root / "nested", _head(root / "nested"), "x")
        assert code == 0, err

    def test_a_path_that_matches_nothing_warns_and_passes(self, repo, capsys):
        code, err = self._run(capsys, *repo, "x/not-there")
        assert code == 0
        assert err.startswith("listed=0\n")
        assert "Warning: x/not-there matches no file" in err

    def test_a_readable_path_prints_no_warning(self, repo, capsys):
        for path in ("x", "x/seed.md", ".", "x/*.md"):
            code, err = self._run(capsys, *repo, path)
            assert code == 0, err
            assert "Warning:" not in err


def test_e_template_builds_the_peer_list_with_the_script():
    text = TEMPLATE.read_text(encoding="utf-8")
    peer = [line for line in text.splitlines() if "For a commit that a peer session made" in line]
    assert len(peer) == 1
    assert "list --commit <sha>" in peer[0]
    assert "git show" not in peer[0]


def test_e_template_carries_the_commit_leg():
    line = _correct_listing_line(TEMPLATE.read_text(encoding="utf-8"))
    assert line is not None, "CORRECT-block listing line not found"
    assert "-- {X}" in line
    assert "git " not in line  # a worktree session refuses a git command of this shape


def test_e_control_old_brace_group_listing_does_not_qualify():
    text = (
        "> { git diff --name-only HEAD -- {X}; git ls-files --others --exclude-standard -- {X}; "
        "git log --name-only --format= {dispatch sha}..HEAD -- {X}; } | sort -u > {before list}\n"
    )
    assert _correct_listing_line(text) is None
