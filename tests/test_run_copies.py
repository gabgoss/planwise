"""The safe copy of `run_copies.py`: what it holds, and that neither the copy nor its removal changes a real file.

Every repository here is a small one in the temporary folder of pytest, and the fixture `guard` refuses a copy of any other. A case reads the
index, the refs, the config, the status and the files of the real repository before and after.
"""

import os
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import check_runs
import pytest
import run_copies
from run_copies import CopyError, _inside, _remove, listing, open_copies, restore_copies
from run_samples import (
    git,
    guard,  # noqa: F401  -- the fixture runs for every test here
    link_folder,
    reading,
    refuse_outside,
    repository,
    scratch_folders,
    write,
)
from simulated_error import simulated_errors

FILES = {"docs/a.md": "# A\n", "docs/b c.md": "b\n", "tools/run.py": "print(1)\n", "gone.md": "x\n", "changed.md": "old\n", ".gitignore": "*.log\nbuild/\n"}


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(run_copies, "PAUSE", 0)


@pytest.fixture
def repo(tmp_path):
    return repository(tmp_path / "project", FILES)


@contextmanager
def unchanged(*repos):
    """The real repositories read the same before and after, and no scratch folder stays."""
    before = [reading(repo) for repo in repos]
    yield
    assert [reading(repo) for repo in repos] == before
    assert scratch_folders() == []


def commit(repo, name="HEAD"):
    return git(repo, "rev-parse", name).strip()


def status(repo):
    return git(repo, "status", "--porcelain")


# ---- what a copy holds

def test_a_linked_worktree_gets_a_git_folder_of_its_own_and_its_index_stays(repo, tmp_path):
    git(repo, "worktree", "add", "--quiet", "-b", "side", str(tmp_path / "linked"))
    linked = Path(os.path.realpath(tmp_path / "linked"))
    write(linked, {"new.md": "n\n", "changed.md": "new\n"})
    assert (linked / ".git").is_file()
    with unchanged(repo, linked), open_copies([linked], root=linked) as copies:
        copy = copies[linked]
        assert (copy / ".git").is_dir()
        assert status(copy) == status(linked) != ""
        assert git(copy, "symbolic-ref", "HEAD") == git(linked, "symbolic-ref", "HEAD")
        index = (copy / ".git/index").read_bytes()
        git(copy, "add", "-A")
        git(copy, "commit", "--quiet", "-m", "second")
        assert (copy / ".git/index").read_bytes() != index
        assert commit(copy) != commit(linked)


def test_a_file_that_cannot_reach_the_copy_is_an_error_and_a_deleted_one_is_not(repo, monkeypatch):
    """Windows raises the same error for a target path that is too long as for an absent source."""
    name = next(path.name for path in sorted(repo.iterdir()) if path.is_file())
    real = run_copies.shutil.copy2

    def deleted(source, target, **more):
        if Path(source).name == name:
            Path(source).unlink()
        return real(source, target, **more)
    with simulated_errors() as sim, pytest.MonkeyPatch.context() as patch:
        def too_long(source, target, **more):
            if Path(source).name == name:
                raise sim.error(FileNotFoundError(2, "No such file or directory", str(target)))
            return real(source, target, **more)
        patch.setattr(run_copies.shutil, "copy2", too_long)
        with pytest.raises(CopyError, match=re.escape(name)), open_copies([repo], root=repo):
            pass
    monkeypatch.setattr(run_copies.shutil, "copy2", deleted)
    with open_copies([repo], root=repo) as copies:
        assert not (copies[repo] / name).exists()


def test_staged_changed_new_and_deleted_files_read_the_same(repo):
    write(repo, {"staged.md": "s\n", "both.md": "one\n"})
    git(repo, "add", "staged.md", "both.md")
    write(repo, {"both.md": "two\n", "changed.md": "new\n", "new é.md": "n\n"})
    (repo / "gone.md").unlink()
    git(repo, "mv", "docs/a.md", "docs/moved.md")
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        assert status(copies[repo]) == status(repo)
        assert len(status(repo).splitlines()) == 6
        assert git(copies[repo], "diff", "--cached") == git(repo, "diff", "--cached")
        assert (copies[repo] / "both.md").read_bytes() == b"two\n"
        assert (copies[repo] / "new é.md").read_bytes() == b"n\n"


def test_each_name_of_a_commit_resolves_and_no_remote_is_left(repo):
    git(repo, "tag", "v1")
    git(repo, "branch", "old")
    write(repo, {"next.md": "n\n"})
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "second")
    git(repo, "remote", "add", "origin", "https://example.invalid/x.git")
    git(repo, "update-ref", "refs/remotes/origin/main", "v1")
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        for name in ("HEAD", "main", "old", "v1", "origin/main"):
            assert commit(copies[repo], name) == commit(repo, name), name
        assert git(copies[repo], "remote") == ""
        assert commit(repo, "main") != commit(repo, "origin/main")
        # The local branches of the real repository are no branches of a remote.
        assert git(copies[repo], "for-each-ref", "--format=%(refname)", "refs/remotes") == "refs/remotes/origin/main\n"


def test_the_default_branch_of_a_remote_stays_a_name_for_it(repo):
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        assert git(copies[repo], "symbolic-ref", "refs/remotes/origin/HEAD") == "refs/remotes/origin/main\n"
        assert commit(copies[repo], "origin") == commit(repo)


def test_a_detached_head_and_a_repository_without_a_commit(repo, tmp_path):
    git(repo, "checkout", "--quiet", "--detach")
    empty = repository(tmp_path / "empty", {"a.md": "a\n"}, commit=False)
    with unchanged(repo, empty), open_copies([repo, empty], root=tmp_path) as copies:
        assert commit(copies[repo]) == commit(repo)
        assert git(copies[repo], "rev-parse", "--symbolic-full-name", "HEAD") == "HEAD\n"
        assert status(copies[empty]) == status(empty) == "?? a.md\n"


def test_a_repository_inside_another_keeps_its_place(repo, tmp_path):
    write(repo, {".gitignore": "inner/\n"})
    inner = repository(repo / "inner", {"b.md": "b\n"})
    beside = repository(tmp_path / "beside", {"c.md": "c\n"})
    with unchanged(repo, inner, beside), open_copies([inner, repo, beside], root=repo) as copies:
        assert copies[inner] == copies[repo] / "inner"
        assert copies[beside] == copies[repo].parent / "beside"
        assert (copies[inner] / "b.md").read_text() == "b\n"
        assert (copies[inner] / ".git").is_dir()
        assert copies.place(inner / "b.md") == copies[inner] / "b.md"
        assert copies.place(tmp_path / "other") is None


def test_an_ignored_file_is_absent(repo):
    write(repo, {"run.log": "l\n", "build/out.txt": "o\n"})
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        assert not (copies[repo] / "run.log").exists()
        assert not (copies[repo] / "build").exists()
        assert (copies[repo] / "docs/b c.md").read_bytes() == b"b\n"


def test_a_submodule_and_an_unknown_repository_are_left_out_with_a_note(repo, tmp_path):
    other = repository(tmp_path / "other", {"s.md": "s\n"})
    git(repo, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(other), "sub")
    repository(repo / "unknown", {"u.md": "u\n"})
    with unchanged(repo, other), open_copies([repo], root=repo) as copies:
        for name in ("sub", "unknown"):
            assert not (copies[repo] / name / f"{name[0]}.md").exists()
            assert sum(str(repo / name) in note for note in copies.notes) == 1, copies.notes


def test_line_ends_and_the_mode_of_a_file_stay(repo):
    git(repo, "config", "core.autocrlf", "true")
    write(repo, {"crlf.md": "one\r\ntwo\r\n", "tool.sh": "echo\n"})
    os.chmod(repo / "tool.sh", 0o755)
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "second")
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        assert status(copies[repo]) == status(repo) == ""
        assert git(copies[repo], "config", "--local", "core.autocrlf") == "true\n"  # the system may hold the same value
        assert (copies[repo] / "crlf.md").read_bytes() == b"one\r\ntwo\r\n"
        assert (copies[repo] / "tool.sh").stat().st_mode == (repo / "tool.sh").stat().st_mode


def test_no_link_is_copied(repo, tmp_path, monkeypatch):
    write(tmp_path, {"far/secret.md": "far\n", "one.md": "linked\n"})
    link_folder(repo / "far", tmp_path / "far")
    try:
        os.symlink(tmp_path / "one.md", repo / "one.md")
    except OSError:  # this account may make no link to a file, so a plain file plays one
        write(repo, {"one.md": "linked\n"})
        real = run_copies.is_link
        monkeypatch.setattr(run_copies, "is_link", lambda path: Path(path) == repo / "one.md" or real(path))
    with open_copies([repo], root=repo) as copies:
        copy = copies[repo]
        assert not (copy / "far").exists()
        assert (copy / "one.md").read_bytes() == b"linked\n"
        assert not (copy / "one.md").is_symlink()
        assert [name for name in ("far", "one.md") if not any(str(repo / name) in note for note in copies.notes)] == []
        (copy / "one.md").write_text("changed")
    assert (tmp_path / "one.md").read_text() == "linked\n"
    assert (tmp_path / "far/secret.md").read_text() == "far\n"
    assert scratch_folders() == []


# ---- git variables of this process

def test_an_inherited_git_variable_reaches_no_real_repository(repo, tmp_path, monkeypatch):
    other = repository(tmp_path / "other", {"o.md": "o\n"})
    git(other, "remote", "add", "origin", "https://example.invalid/x.git")
    write(repo, {"new.md": "n\n"})
    with unchanged(repo, other):
        monkeypatch.setenv("GIT_DIR", str(other / ".git"))
        monkeypatch.setenv("GIT_WORK_TREE", str(other))
        monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git/index"))
        with open_copies([repo], root=repo) as copies:
            assert status(copies[repo]) == "?? new.md\n"
            assert (copies[repo] / "docs/a.md").is_file()
            names = {name.upper() for name in run_copies.child_environment(copies)}
            assert not [name for name in names if name.startswith("GIT_")]
    assert git(other, "remote") == "origin\n"


def test_a_command_gets_no_login_of_the_user_and_a_closed_proxy(repo, monkeypatch):
    for name in (*(("APPDATA", "LOCALAPPDATA") if os.name == "nt" else ()), "GH_CONFIG_DIR", "DOCKER_CONFIG", "npm_config_userconfig", "https_proxy", "NO_PROXY", "SSH_AUTH_SOCK"):
        monkeypatch.setenv(name, "of the user")
    with open_copies([repo], root=repo) as copies:
        found = run_copies.child_environment(copies)
        assert "of the user" not in found.values()
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            assert found[name] == found[name.lower()] == run_copies.CLOSED
        assert "127.0.0.1" in found["NO_PROXY"]
        for name in ("GH_CONFIG_DIR", "DOCKER_CONFIG", "NPM_CONFIG_USERCONFIG", *(("APPDATA", "LOCALAPPDATA") if os.name == "nt" else ())):
            assert Path(found[name]).is_relative_to(copies.home), name


def test_playwright_finds_its_browsers_behind_the_moved_folders(repo, tmp_path, monkeypatch):
    above = {"nt": "LOCALAPPDATA"}.get(os.name, "XDG_CACHE_HOME")
    monkeypatch.setenv(above, str(tmp_path / "cache"))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    with open_copies([repo], root=repo) as copies:
        assert "PLAYWRIGHT_BROWSERS_PATH" not in run_copies.child_environment(copies)
        (tmp_path / "cache/ms-playwright").mkdir(parents=True)
        assert run_copies.child_environment(copies)["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "cache/ms-playwright")
        assert run_copies.child_environment(copies)["PLAYWRIGHT_SKIP_BROWSER_GC"] == "1"
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "0")
        assert run_copies.child_environment(copies)["PLAYWRIGHT_BROWSERS_PATH"] == "0"


# ---- the end of a run

@pytest.mark.parametrize("error", [None, ValueError, KeyboardInterrupt, SystemExit])
def test_the_copies_are_gone_at_the_end(repo, error):
    with unchanged(repo):
        try:
            with open_copies([repo], root=repo) as copies:
                assert scratch_folders() == [copies.scratch]
                write(copies[repo], {"deep/er/file.txt": "x"})
                if error:
                    raise error
        except (ValueError, KeyboardInterrupt, SystemExit) as exc:
            assert type(exc) is error
        assert not copies.scratch.exists()
        assert copies.scratch not in run_copies._MADE


def test_a_copy_that_cannot_be_made_is_an_error(repo, tmp_path, monkeypatch):
    (tmp_path / "plain").mkdir()
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken/.git").write_text("gitdir: nowhere\n")
    for path in (tmp_path / "plain", tmp_path / "broken"):
        with pytest.raises(CopyError), open_copies([repo, path], root=repo):
            pytest.fail("a command may run")
        assert scratch_folders() == []
    inner = repo / "temp"
    inner.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(inner))
    with pytest.raises(CopyError, match="TEMP"), open_copies([repo], root=repo):
        pytest.fail("a command may run")
    assert list(inner.iterdir()) == []
    assert (repo / "docs/a.md").is_file()


def test_a_file_that_is_still_open_is_tried_again(repo):
    unlink, opened = os.unlink, []
    with simulated_errors() as sim:
        def busy(path, *args, **more):
            if Path(path).name == "a.md" and len(opened) < 3:
                opened.append(path)
                raise sim.error(OSError(13, "it is open"))
            return unlink(path, *args, **more)

        with pytest.MonkeyPatch.context() as patch, unchanged(repo), open_copies([repo], root=repo) as copies:
            patch.setattr(os, "unlink", busy)
    assert len(opened) == 3
    assert not [note for note in copies.notes if "by hand" in note]


def test_a_file_that_stays_open_gives_a_note(repo):
    unlink = os.unlink
    with simulated_errors() as sim, pytest.MonkeyPatch.context() as patch:
        def busy(path, *args, **more):
            if Path(path).name == "a.md":
                raise sim.error(OSError(13, "it is open"))
            return unlink(path, *args, **more)

        with open_copies([repo], root=repo) as copies:
            patch.setattr(os, "unlink", busy)
    assert [str(copies.scratch) in note and "a.md" in note for note in copies.notes] == [True]
    assert copies.scratch in run_copies._MADE
    assert _remove(copies.scratch, copies.scratch)
    assert scratch_folders() == []


# ---- what the one removal refuses

def test_the_removal_refuses_each_path_outside_its_scratch_folder(repo, tmp_path):
    write(tmp_path, {"beside/b.md": "b\n"})
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        top = copies.scratch
        write(top.with_name(top.name + "-x"), {"n.md": "n\n"})  # a neighbour whose name begins the same
        for path in (repo, repo / "docs", repo / ".git", tmp_path / "beside", top.parent, top / "..", top / "tree/../../other", top.with_name(top.name + "-x")):
            with pytest.raises(CopyError, match="outside"):
                _remove(path, top)
        assert (top.with_name(top.name + "-x") / "n.md").is_file()
        (top.with_name(top.name + "-x") / "n.md").unlink()
        top.with_name(top.name + "-x").rmdir()
    assert (tmp_path / "beside/b.md").is_file()


def test_the_removal_refuses_a_scratch_folder_that_this_process_did_not_make(tmp_path):
    write(tmp_path, {"foreign/f.md": "f\n"})
    for path in (tmp_path / "foreign", tmp_path / "foreign/f.md"):
        with pytest.raises(CopyError, match="no scratch folder of this process"):
            _remove(path, tmp_path / "foreign")
    assert (tmp_path / "foreign/f.md").is_file()


def test_the_removal_refuses_a_folder_that_holds_a_real_repository(repo):
    with open_copies([repo], root=repo) as copies:
        real = repository(copies.scratch / "x/real", {"r.md": "r\n"})
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(run_copies, "_REAL", {real})
            for path in (real, real.parent, copies.scratch):
                with pytest.raises(CopyError, match="real repository"):
                    _remove(path, copies.scratch)
            assert (real / "r.md").is_file()
            assert copies[repo].is_dir()
    assert scratch_folders() == []


def test_the_removal_refuses_a_link_and_a_path_below_one(repo, tmp_path):
    write(tmp_path, {"target/below/t.md": "t\n"})
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        link = copies[repo] / "link"
        link_folder(link, tmp_path / "target")
        for path in (link, link / "below", link / "below/t.md", link / "absent"):
            with pytest.raises(CopyError, match="is a link"):
                _remove(path, copies.scratch)
    # The end of the run took the link away and followed it nowhere.
    assert (tmp_path / "target/below/t.md").read_text() == "t\n"


def test_a_link_in_place_of_the_scratch_folder_is_refused(tmp_path, monkeypatch):
    write(tmp_path, {"target/t.md": "t\n"})
    link_folder(tmp_path / "made", tmp_path / "target")
    monkeypatch.setattr(run_copies, "_MADE", {tmp_path / "made"})
    for path in (tmp_path / "made", tmp_path / "made/t.md"):
        with pytest.raises(CopyError, match="is a link"):
            _remove(path, tmp_path / "made")
    assert (tmp_path / "target/t.md").is_file()


def test_a_second_name_of_a_real_file_goes_and_the_file_stays(repo, tmp_path):
    write(tmp_path, {"kept.md": "k\n"})
    os.chmod(tmp_path / "kept.md", stat.S_IREAD)
    with open_copies([repo], root=repo) as copies:
        os.link(tmp_path / "kept.md", copies[repo] / "second.md")
    assert (tmp_path / "kept.md").read_text() == "k\n"
    assert not (tmp_path / "kept.md").stat().st_mode & stat.S_IWRITE
    os.chmod(tmp_path / "kept.md", stat.S_IREAD | stat.S_IWRITE)


# ---- the path of a write

def test_a_path_that_leads_out_of_the_copies_is_refused(repo, tmp_path):
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        copy, top = copies[repo], copies.scratch
        assert _inside(copy / "docs/../new/file.md", top) == copy / "new/file.md"
        up = "/".join([".."] * (len(copy.relative_to(top).parts) + 1))
        for path in (copy / up / "out.txt", copy / repo / "docs/a.md", tmp_path / "out.txt", top, copy / f"docs/../{up}/{repo.name}"):
            with pytest.raises(CopyError, match="outside"):
                _inside(path, top)


def test_a_link_at_or_above_a_path_is_refused(repo, tmp_path):
    write(tmp_path, {"target/t.md": "t\n"})
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        link_folder(copies[repo] / "link", tmp_path / "target")
        for path in ("link", "link/t.md", "link/new/deep.md", "docs/../link/t.md"):
            with pytest.raises(CopyError, match="is a link"):
                _inside(copies[repo] / path, copies.scratch)
    assert [path.name for path in (tmp_path / "target").iterdir()] == ["t.md"]


# ---- a copy comes back to its first state

def held(copies):
    """Each thing that a copy holds: the bytes, the folders and the files of git."""
    rows = {}
    for copy in copies.values():
        for above, below, names in os.walk(copy):
            rows.update({os.path.join(above, name): None for name in below})
            rows.update({os.path.join(above, name): (Path(above, name).read_bytes(), os.lstat(Path(above, name)).st_mode) for name in names})
    return rows


def drop(path):
    _remove(path, next(top for top in run_copies._MADE if path.is_relative_to(top)))


def commits(copy):
    write(copy, {"new.md": "n\n"})
    git(copy, "add", "-A")
    git(copy, "commit", "--quiet", "-m", "second")
    git(copy, "tag", "mark")


def stages(copy):
    write(copy, {"changed.md": "other\n"})
    git(copy, "add", "-A")


def same_size(copy):
    write(copy, {"changed.md": "odd\n"})


def deletes(copy):
    (copy / "docs/a.md").unlink()
    drop(copy / "tools")


def ignores(copy):
    write(copy, {"x.log": "l\n", "build/deep/out.txt": "o\n"})
    (copy / "empty/folder").mkdir(parents=True)


def swaps(copy):
    """A file in place of a folder, and a folder in place of a file."""
    drop(copy / "docs")
    (copy / "docs").write_text("d\n")
    (copy / "changed.md").unlink()
    write(copy, {"changed.md/in.txt": "i\n"})


def loses_git(copy):
    drop(copy / ".git")


def hooks(copy):
    write(copy, {".git/hooks/pre-commit": "#!/bin/sh\necho out > ran.txt\n"})
    git(copy, "config", "alias.status", "!echo no")


@pytest.mark.parametrize("change", [commits, stages, same_size, deletes, ignores, swaps, loses_git, hooks], ids=lambda change: change.__name__)
def test_a_copy_comes_back_to_its_first_state(repo, change):
    write(repo, {"new-today.md": "t\n", "changed.md": "new\n"})
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        before, first = held(copies), listing(copies)
        assert listing(copies, first=True) == first
        change(copies[repo])
        assert held(copies) != before
        restore_copies(copies)
        assert held(copies) == before
        assert status(copies[repo]) == status(repo)
        assert listing(copies) == listing(copies, first=True)
        change(copies[repo])  # and a second time
        restore_copies(copies)
        assert held(copies) == before


def test_a_link_in_the_place_of_a_folder_goes_and_its_target_stays(repo, tmp_path):
    write(tmp_path, {"target/a.md": "real\n", "target/t.md": "t\n"})
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        before, copy = held(copies), copies[repo]
        for place in ("docs", ".git", "."):
            _remove(copy / place, copies.scratch)
            link_folder(copy / place, tmp_path / "target")
            restore_copies(copies)
            assert held(copies) == before
        for place in (copies.home, copies.temp):
            _remove(place, copies.scratch)
            link_folder(place, tmp_path / "target")
        restore_copies(copies)
        assert [path.name for path in copies.home.iterdir()] == [".gitconfig"]
        assert list(copies.temp.iterdir()) == []
    assert {path.name: path.read_text() for path in (tmp_path / "target").iterdir()} == {"a.md": "real\n", "t.md": "t\n"}


def test_a_second_name_of_a_real_file_is_not_written_to(repo, tmp_path):
    write(tmp_path, {"kept.md": "kept\n"})
    with open_copies([repo], root=repo) as copies:
        (copies[repo] / "changed.md").unlink()
        os.link(tmp_path / "kept.md", copies[repo] / "changed.md")
        restore_copies(copies)
        assert (copies[repo] / "changed.md").read_text() == "old\n"
    assert (tmp_path / "kept.md").read_text() == "kept\n"


@pytest.mark.parametrize("way", ["core.worktree", "a .git file"])
def test_a_git_folder_that_leads_to_a_real_repository_is_put_back_before_any_git_runs(repo, tmp_path, way):
    other = repository(tmp_path / "other", {"o.md": "o\n"})
    write(other, {"open.md": "not staged\n"})
    with unchanged(repo, other), open_copies([repo], root=repo) as copies:
        before, copy = held(copies), copies[repo]
        if way == "core.worktree":
            git(copy, "config", "core.worktree", other.as_posix())
        else:
            _remove(copy / ".git", copies.scratch)
            (copy / ".git").write_text(f"gitdir: {(other / '.git').as_posix()}\n")
        restore_copies(copies)
        assert held(copies) == before
        git(copy, "add", "-A")  # it reaches the copy only
        assert git(copy, "rev-parse", "--absolute-git-dir").strip().lower() == (copy / ".git").as_posix().lower()


def test_an_inner_copy_comes_back_too_and_the_outer_one_keeps_it(repo):
    write(repo, {".gitignore": "vendor/\n"})
    inner = repository(repo / "vendor/press", {"p.md": "p\n"})
    with unchanged(repo, inner), open_copies([repo, inner], root=repo) as copies:
        before = held(copies)
        restore_copies(copies)
        assert held(copies) == before
        write(copies[inner], {"p.md": "other\n"})
        write(copies[repo], {"vendor/more.txt": "m\n"})
        restore_copies(copies)
        assert held(copies) == before
        _remove(copies[repo] / "vendor", copies.scratch)
        restore_copies(copies)
        assert held(copies) == before


def test_a_folder_that_this_process_did_not_make_is_refused(repo, tmp_path):
    write(tmp_path, {"foreign/f.md": "f\n"})
    with unchanged(repo), open_copies([repo], root=repo) as copies:
        write(copies[repo], {"new.md": "n\n"})
        for wrong in ({repo: tmp_path / "foreign"}, {repo: copies.scratch / "tree"}, {repo: repo}, {tmp_path / "foreign": copies[repo]}):
            other = run_copies.Copies(copies.root, copies.scratch)
            other.update(wrong)
            with pytest.raises(CopyError, match="no copy that this process made"):
                restore_copies(other)
        assert (copies[repo] / "new.md").is_file()  # nothing happened
    with pytest.raises(CopyError, match="no copy that this process made"):
        restore_copies(copies)
    assert (tmp_path / "foreign/f.md").read_text() == "f\n"


def test_a_file_that_changed_in_the_real_tree_meanwhile_is_an_error(repo):
    with open_copies([repo], root=repo) as copies:
        (copies[repo] / "changed.md").unlink()
        write(repo, {"changed.md": "a longer text\n"})
        with pytest.raises(CopyError, match="changed since its copy was made"):
            restore_copies(copies)
    assert scratch_folders() == []


def test_a_file_that_stays_open_is_an_error_and_no_silent_rest(repo, monkeypatch):
    with open_copies([repo], root=repo) as copies:
        write(copies[repo], {"new.md": "n\n"})
        with monkeypatch.context() as patch:
            patch.setattr(run_copies, "_clear", lambda path: path)
            with pytest.raises(CopyError, match="could not be removed"):
                restore_copies(copies)


# ---- the guard of these tests

def test_the_guard_lets_no_copy_of_another_repository_start(tmp_path, monkeypatch):
    outside = Path(run_copies.__file__).parent
    with pytest.raises(AssertionError, match="lies outside"):
        refuse_outside(outside, tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda *args, **more: pytest.fail("a process started"))
    for module in (run_copies, check_runs):
        with pytest.raises(AssertionError, match="lies outside"):
            module.make_copy(outside, scratch=tmp_path)
    monkeypatch.undo()
