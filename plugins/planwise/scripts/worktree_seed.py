#!/usr/bin/env python3
"""Seed a git linked worktree with the main checkout's planwise files.

A linked worktree holds only committed files. When nobody committed the planwise
folder, a session that enters a worktree finds no `config.yaml`, and init would
build a second, empty project there. This script copies the main checkout's
planwise folder and `.claude/rules/planwise/` into the worktree, file by file. It
never overwrites a file, and it writes nothing in the main checkout. Of two copies
into one worktree at the same time, the second waits, then finds the config.

A planwise folder that is a git repository of its own is refused, because the
commits of a copy would be lost with the worktree.

Some files stay behind. A `__pycache__` folder regenerates, and git data below the
planwise folder would make a second repository. The state files of
plan runs, plan chains and backlog loops, and the decision ledgers of unattended
runs, belong to live runs, and a second copy would go stale. A file that the
worktree's branch deleted or moved stays gone. A model-written feedback draft,
with the drafts lock beside it, is read from the main checkout, and a worktree that lacks the project's uncommitted
`.gitignore` line could commit a copy of it. A link whose target is gone has
nothing to copy.

`init_project.py` calls `seed()` before a fresh init. A handler that needs a
worktree runs the CLI, enters a worktree when the CLI prints `not a linked git
worktree`, and runs it again there.

CLI: python -B worktree_seed.py [--project-root PATH] [--root NAME]
With no `--project-root`, the project is the nearest folder, from the working
directory up to the checkout root, that holds a planwise config in either checkout.
Exit 0 when the worktree has a planwise config, copied or already there. Exit 1
with one line that names the reason when it has none, and 2 for a usage error.
"""

import argparse
import contextlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import config_loader
from atomic_replace import discard_temp, rename_retrying, replace_retrying
from config_loader import find_config_upward
from constants import PLAN_DECISIONS_DIRNAME
from file_lock import try_lock
from install_check import main_checkout_root

RULES_DIR = Path(".claude") / "rules" / "planwise"
COMMIT_NOTE = (
    "Commit the planwise folder and .claude/rules/planwise/ before you start a background or "
    "worktree session. A linked worktree holds only committed files."
)
MERGE_NOTE = (
    "Before the main checkout pulls or merges this worktree's branch, move its own untracked copies "
    "of these folders aside. Git refuses to overwrite untracked files."
)
NOT_A_WORKTREE = "not a linked git worktree"
CONFIG_PRESENT = "config present, nothing copied"
NO_MAIN_CHECKOUT = "this linked git worktree has no main checkout to copy a planwise config from"
NO_MAIN_CONFIG = "the main checkout holds no planwise config"
FLAT_LAYOUT = "the main checkout keeps its planwise config at the project root, nothing copied"
OWN_REPOSITORY = ("the main checkout keeps its planwise folder in a git repository of its own, nothing copied, because "
                  "the commits of a copy would go with the worktree")
REFUSED_LAYOUTS = (FLAT_LAYOUT, OWN_REPOSITORY)
BROKEN_CONFIG = "the worktree's config.yaml is no readable planwise config, nothing copied"
COPIED = "copied"
DEFAULT_ROOT = "planwise"
GIT_ENTRY = ".git"
SKIPPED_DIRS = (GIT_ENTRY, "__pycache__", "Plan-Runs", "Plan-Chains", PLAN_DECISIONS_DIRNAME)
LOOP_RUNS_DIR = "Backlog-Runs"  # its .json files are loop state, its folders are working notes
GIT_TIMEOUT = 30
LOCK_NAME = "planwise-seed.lock"
LOCK_WAIT = 100  # seconds that a seed waits for another one, below the 120 s limit of a shell call
LOCK_PAUSE = 0.05  # seconds between two tries
DRAFTS_LOCK = ".feedback-drafts.lock"

# `YYYY-MM-DD-draft-<kind>-<slug>.md`, the name gitignore_entry.MODEL_DRAFT_PATTERN ignores.
_MODEL_DRAFT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-draft-.*\.md")
# The name `_copy_file` gives an unfinished copy.
_PARTIAL = re.compile(r"\..+\.[0-9a-f]{12}\.seed\.tmp")


def _config_in(folder: Path) -> "Path | None":
    """The planwise config directly in `folder`. The shared search also looks one level down,
    where a backup folder can hold an old config, so a deeper hit does not count."""
    found = find_config_upward(folder, stop_at=folder)
    # The search resolves links. The caller needs the folder's own name in the checkout.
    return folder / "config.yaml" if found is not None and found.parent == folder.resolve() else None


def _find_config(checkout: Path, planwise_root) -> "Path | None":
    """The planwise config of one checkout. A given `planwise_root` names its folder. Without
    one, the default folder name wins over a sibling folder that also holds a config."""
    if planwise_root is not None:
        return _config_in(Path(os.path.normpath(checkout / planwise_root)))
    return _config_in(checkout / DEFAULT_ROOT) or find_config_upward(checkout, stop_at=checkout)


def _drafts_folder(planwise: Path) -> Path:
    """The folder under `planwise` that holds feedback drafts, by its config."""
    default = config_loader.PROJECT_DIR_DEFAULTS["feedback_dir"]
    try:
        rel = config_loader.load_config(config_path=planwise / "config.yaml").get("_feedback_rel")
    except config_loader.CONFIG_READ_ERRORS:  # an unreadable config falls back to the default folder
        rel = None
    return planwise / (rel or default)


def _linked_folders_above(top: Path, here: Path) -> "set[Path]":
    """The real path of `here`, of each folder on the way up to `top`, and of what holds them."""
    reals = set()
    for folder in (here, *here.parents):
        real = Path(os.path.realpath(folder))
        reals.update((real, *real.parents))
        if folder == top:
            break
    return reals


def _files(folder: Path) -> "list[Path]":
    """Every file to copy under `folder`, its top-level config.yaml last. A copy that stops
    halfway then leaves no config, so the next run does not take the worktree for seeded.

    A linked folder is copied like any other. A link back to a folder on the way down to it
    is a loop, and is left out."""
    drafts = _drafts_folder(folder)
    files = []
    for here, names, found in os.walk(folder, followlinks=True):
        above = _linked_folders_above(folder, Path(here))
        names[:] = [name for name in names if name not in SKIPPED_DIRS
                    and Path(os.path.realpath(os.path.join(here, name))) not in above]
        in_drafts = Path(here) == drafts
        files += [Path(here) / name for name in found
                  if name != GIT_ENTRY and os.path.exists(os.path.join(here, name))
                  and not (Path(here).name == LOOP_RUNS_DIR and name.endswith(".json"))
                  and not (in_drafts and (name == DRAFTS_LOCK or _MODEL_DRAFT.fullmatch(name)))]
    return sorted(files, key=lambda path: (path == folder / "config.yaml", path))


def _publish(partial: Path, dest: Path) -> None:
    """Give a finished copy its name. Raises FileExistsError when `dest` is there, because a session
    may have written its own file meanwhile, and a seed never overwrites one."""
    if os.name == "nt":
        rename_retrying(partial, dest)  # on Windows a rename refuses a name that is taken
        return
    try:
        os.link(partial, dest)  # and here only a link does
    except FileExistsError:
        raise
    except OSError as exc:  # a file system without hard links
        if os.path.lexists(dest):
            raise FileExistsError(str(dest)) from exc
        replace_retrying(partial, dest)
        return
    os.unlink(partial)


def _copy_file(source: Path, dest: Path) -> bool:
    """Copy one file under a temporary name, then rename it, so a stopped copy never leaves a
    partial file at `dest`. False when another process removed the source or wrote `dest` meanwhile."""
    # Each copy has its own name, because without a lock two seeds can run at the same time.
    partial = dest.with_name(f".{dest.name}.{os.urandom(6).hex()}.seed.tmp")
    try:
        shutil.copy2(source, partial)
        _publish(partial, dest)
    except OSError as exc:
        discard_temp(partial)
        if os.path.exists(source) and not isinstance(exc, FileExistsError):
            raise
        return False
    return True


def _clear_partials(root: Path, folder: Path, locked: bool) -> None:
    """Remove the unfinished copies of a seed that was killed. Only the holder of the lock may do
    this, because the same file of a seed that still runs looks no different."""
    for rel in (RULES_DIR, folder) if locked else ():
        for here, _folders, files in os.walk(root / rel):
            for name in filter(_PARTIAL.fullmatch, files):
                discard_temp(os.path.join(here, name))


def _git(cwd: Path, *args: str) -> "str | None":
    """The output of one read-only git call, or None when it fails."""
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _open_lock_file(root: Path) -> "int | None":
    """The open lock file of the worktree, or None when git names no folder or nobody may write in it."""
    # A project folder with no committed file does not exist in the worktree yet.
    near = next((folder for folder in (root, *root.parents) if folder.is_dir()), root)
    folder = _git(near, "rev-parse", "--absolute-git-dir")
    try:
        return os.open(Path(folder.rstrip("\r\n")) / LOCK_NAME, os.O_CREAT | os.O_RDWR, 0o666) if folder else None
    except OSError:
        return None


def _has_lock(handle: int) -> "bool | None":
    """False while another seed holds the lock, and None on a system without locks."""
    try:
        return try_lock(handle)
    except OSError:
        return None


@contextlib.contextmanager
def _seed_lock(root: Path, wait: "float | None" = None):
    """Let one seed at a time copy into this worktree. Yields whether this one has the lock.

    The lock is the system's lock on a file in the worktree's own git folder. So the file is no
    part of the project, it goes away with the worktree, and a seed that was killed holds nothing.
    Without a lock file or on a system without locks, the seed goes on without one. Raises OSError
    after `wait` seconds, LOCK_WAIT by default."""
    wait = LOCK_WAIT if wait is None else wait
    handle, deadline = _open_lock_file(root), time.monotonic() + wait
    if handle is None:
        yield False
        return
    try:
        while (locked := _has_lock(handle)) is False:
            if time.monotonic() >= deadline:
                raise OSError(f"another copy into this worktree did not end in {wait} s, so run again")
            time.sleep(LOCK_PAUSE)
        yield bool(locked)
    finally:
        os.close(handle)


def _shared_history(main: Path, root: Path) -> "set[str]":
    """The files, relative to `root`, of the last commit both checkouts hold. One that the
    worktree lacks was deleted or moved on its branch. Empty when git cannot tell."""
    main_head = _git(main, "rev-parse", "HEAD")
    base = _git(root, "merge-base", "HEAD", main_head.strip()) if main_head else None
    listed = _git(root, "ls-tree", "-r", "-z", "--name-only", base.strip()) if base else None
    return set(listed.split("\0")) if listed else set()


def _copy_missing(main: Path, root: Path, rel: Path, shared: "set[str]") -> bool:
    """Copy each file under `rel` that the worktree lacks and its branch did not delete. True
    when at least one was copied."""
    copied = False
    for path in _files(main / rel):
        name = path.relative_to(main)
        dest = root / name
        if os.path.lexists(dest) or name.as_posix() in shared:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        copied = _copy_file(path, dest) or copied
    return copied


def _in_linked_worktree(root: Path) -> bool:
    """True inside any linked worktree, also one of a bare repository, which has no main
    checkout. A submodule's `.git` file names a `modules` folder instead."""
    for folder in (root, *root.parents):
        dot_git = folder / ".git"
        if dot_git.is_dir():
            return False
        if dot_git.is_file():
            try:
                first = dot_git.read_text(encoding="utf-8", errors="replace").splitlines()[0]
            except (OSError, IndexError):
                return False
            return first.startswith("gitdir:") and Path(first[len("gitdir:"):].strip()).parent.name == "worktrees"
    return False


def _seed(project_root, planwise_root) -> "tuple[str, list[str]]":
    """(state, copied relative roots). The state is COPIED or one of the reason lines."""
    root = Path(project_root).resolve()
    main = main_checkout_root(root)
    if main is None:
        if not _in_linked_worktree(root):
            return NOT_A_WORKTREE, []
        present = _find_config(root, planwise_root) is not None
        return (CONFIG_PRESENT if present else NO_MAIN_CHECKOUT), []
    main = main.resolve()
    # The main checkout names the folder. Another committed folder of the worktree can hold a
    # planwise-style config too, such as a sample, and it does not make this project present.
    config = _find_config(main, planwise_root)
    if config is None or not config.is_relative_to(main):
        present = _find_config(root, planwise_root) is not None
        return (CONFIG_PRESENT if present else NO_MAIN_CONFIG), []
    folder = config.parent.relative_to(main)
    if _config_in(root / folder) is not None:
        # A seed that was killed can have left copies here, and no later seed gets past this line.
        with contextlib.suppress(OSError), _seed_lock(root, wait=0) as locked:
            _clear_partials(root, folder, locked)
        return CONFIG_PRESENT, []
    if os.path.lexists(root / folder / "config.yaml"):
        return BROKEN_CONFIG, []
    if config.parent == main:
        # The config's folder is the whole checkout, its other worktrees included.
        return FLAT_LAYOUT, []
    if os.path.lexists(config.parent / GIT_ENTRY):  # a folder, or the file of a submodule
        return OWN_REPOSITORY, []
    with _seed_lock(root) as locked:
        _clear_partials(root, folder, locked)
        if _config_in(root / folder) is not None:  # another seed ended while this one waited
            return CONFIG_PRESENT, []
        # The rules go first, because the config marks a finished copy.
        shared = _shared_history(main, root)
        # A config that the branch deleted is still what this copy is for.
        shared.discard((folder / "config.yaml").as_posix())
        roots = [rel for rel in (RULES_DIR, folder) if _copy_missing(main, root, rel, shared)]
        return COPIED, [rel.as_posix() for rel in reversed(roots)]


def nearest_project(start) -> Path:
    """The nearest folder from `start` up to the checkout root that holds a planwise config, in
    this worktree or at the same place in the main checkout, else `start`."""
    start = Path(start).resolve()
    for folder in (start, *start.parents):
        main = main_checkout_root(folder)
        if _find_config(folder, None) is not None or (
                main is not None and _find_config(main.resolve(), None) is not None):
            return folder
        if (folder / ".git").exists():
            break
    return start


def seed(project_root, planwise_root=None) -> "list[str]":
    """Copy the main checkout's planwise files into the linked worktree at `project_root`.

    Returns the relative roots it copied from, the planwise folder first. The list is empty
    outside a linked worktree, in a worktree that has a config, and when the main checkout
    has none to copy. Raises OSError when a copy fails, and when the main checkout has a
    config that this script does not copy, so the caller never builds a second project.
    """
    state, copied = _seed(project_root, planwise_root)
    if state in REFUSED_LAYOUTS:
        raise OSError(state)
    return copied


def present_folder(project_root) -> "str | None":
    """The planwise folder of the main checkout, relative to the project, when the linked worktree
    at `project_root` has its config already. Another process may have seeded it a moment ago."""
    root = Path(project_root).resolve()
    main = main_checkout_root(root)
    config = _find_config(main.resolve(), None) if main else None
    if config is None or not config.is_relative_to(main.resolve()) or config.parent == main.resolve():
        return None
    folder = config.parent.relative_to(main.resolve())
    return folder.as_posix() if _config_in(root / folder) is not None else None


def seeded_lines(copied) -> "list[str]":
    """The report for a seed that copied files."""
    return [*(f"Seeded from the main checkout: {rel}" for rel in copied), MERGE_NOTE]


def commit_note(project_root) -> "str | None":
    """The line that tells the user to commit the planwise files, or None outside git."""
    return COMMIT_NOTE if (Path(project_root) / ".git").exists() else None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Copy the main checkout's planwise files into a linked worktree that lacks them.")
    parser.add_argument("--project-root", type=Path, default=None, help="The project folder in the worktree (default: search up from the working directory).")
    parser.add_argument("--root", default=None, help="Planwise folder name (default: search for config.yaml).")
    args = parser.parse_args()

    try:
        project_root = args.project_root or nearest_project(Path.cwd())
        state, copied = _seed(project_root, args.root)
    except OSError as exc:
        print(f"the copy from the main checkout failed: {exc}")
        return 1
    if state != COPIED:
        print(state)
        return 0 if state == CONFIG_PRESENT else 1
    for line in seeded_lines(copied):
        print(line)
    note = commit_note(project_root)
    if note:
        print(note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
