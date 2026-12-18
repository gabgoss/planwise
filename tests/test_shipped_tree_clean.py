"""The shipped subtree holds no test file, cache, coverage output, loose bytecode, `probe_*` directory or CLI scaffolding.

A local-folder install copies the working tree, and a git install
copies committed files only, so a stray artifact under `plugins/planwise` ships
through the first route. The walk uses an absolute path resolved from this
file and asserts it saw files, so an unresolved path fails instead of passing.

`conftest.py` sets `sys.dont_write_bytecode`, so a pytest run does not dirty
the tree it checks. A cache directory left by a non-pytest import makes this
test fail, which is the intended signal: delete it and re-run.

`SHIPPED_TREE_ROOT` repoints the walk at another tree (used by the must-fail
control).
"""
import fnmatch
import os
from pathlib import Path

import pytest

ROOT = Path(
    os.environ.get("SHIPPED_TREE_ROOT")
    or Path(__file__).resolve().parent.parent / "plugins" / "planwise"
)

BAD_FILES = ("test_*.py", "*_test.py", "conftest.py", ".coverage", "*.pyc")
BAD_DIRS = ("__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "htmlcov", "probe_*")
# CLI scaffolding that a `--plugin-dir` launch writes into the source tree. Each entry is checked
# as `ROOT / rel`, never as a basename: the shipped tree holds a legitimate top-level `types/` folder.
BAD_ROOT_RELATIVE = (".claude-plugin/types", "tsconfig.json")


def walk(root):
    """Return (files_seen, offending paths)."""
    seen = 0
    offenders = []
    for dirpath, dirnames, filenames in os.walk(root):
        seen += len(filenames)
        for d in dirnames:
            if any(fnmatch.fnmatch(d, p) for p in BAD_DIRS):
                offenders.append(os.path.join(dirpath, d))
        for f in filenames:
            if any(fnmatch.fnmatch(f, p) for p in BAD_FILES):
                offenders.append(os.path.join(dirpath, f))
    for rel in BAD_ROOT_RELATIVE:
        target = Path(root) / rel
        if target.exists():
            offenders.append(str(target))
    return seen, offenders


def test_the_walk_sees_the_shipped_tree():
    seen, _ = walk(ROOT)
    assert seen > 0, f"walk saw no files under {ROOT}"


def test_shipped_tree_has_no_test_files_caches_or_probe_dirs():
    _, offenders = walk(ROOT)
    assert not offenders, "leak in shipped tree: " + ", ".join(sorted(offenders))


def _scratch_tree(tmp_path, *extra_files):
    """A shipped-shaped tree: one script, plus the given files (paths relative to the root)."""
    for rel in ("scripts/reconcile_backlog.py", *extra_files):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("artifact", "offender"),
    [
        ("scripts/test_reconcile_backlog.py", "scripts/test_reconcile_backlog.py"),
        (".coverage", ".coverage"),
        ("htmlcov/index.html", "htmlcov"),
        ("scripts/loose.pyc", "scripts/loose.pyc"),
    ],
)
def test_walk_lists_the_one_offender(tmp_path, artifact, offender):
    root = _scratch_tree(tmp_path, artifact)
    _, offenders = walk(root)
    assert offenders == [os.path.join(str(root), *offender.split("/"))]


@pytest.mark.parametrize("extra", [(), ("types/index.d.ts",)])
def test_walk_passes_a_clean_tree(tmp_path, extra):
    seen, offenders = walk(_scratch_tree(tmp_path, *extra))
    assert seen == 1 + len(extra)
    assert offenders == []
