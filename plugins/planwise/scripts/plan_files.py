"""Find the files of a plan folder, and tell them from the files of a second plan inside of it.

* `files_below(folder, pattern, outputs)`: the files below a folder that match a pattern. Without `outputs` the folders `Outputs/` and each plan nested in another
  plan's folder are left out. With `outputs=True` the reports below `Outputs/` stay, and only a second plan is left out, such as a saved plan or a test fixture.
* `collect_plan_files(paths)`: each file as given, and the `*.md` files of each folder.
* `PLAN_MASTER_RE`, `SPRINT_FOLDER_RE`, `SESSION_FOLDER_RE`: the names that make a folder the one of a plan, of a sprint or of a session.

Each path is measured from the given folder, so a path into a saved plan gives the files of that plan. The module loads no part of the render engine, so a command
that only reads can import it at its top.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re
from pathlib import Path

from parse_plans import EXEC_DIR_PREFIX, META_DIR_PREFIX

# The names that make a folder a plan folder. `file_kind` matches any `-Master-Plan.md` ending.
PLAN_MASTER_RE = re.compile(r"^(?:Meta-)?[A-Z][A-Z0-9]{1,5}(?:-META)?-Master-Plan\.md$")
SPRINT_FOLDER_RE = re.compile(r"Sprint-(\d+)-")
SESSION_FOLDER_RE = re.compile(r"Session-(\d+)-")
_HALVES = (EXEC_DIR_PREFIX, META_DIR_PREFIX)


def files_below(folder, pattern="*.md", outputs=False):
    """The files below a folder that match `pattern`, in the order of their paths, without those of a second plan.

    Without `outputs`, nothing below `Outputs/` and no plan nested in another plan's folder. With `outputs=True`, see `_without_second_plans`.
    """
    found = set(folder.rglob(pattern))
    if pattern != "*.md":
        if not found or outputs and not any(_can_be_of_second_plan(f, folder) for f in found):
            return sorted(found)  # the search for one name needs no walk over the whole plan
        found.update(folder.rglob("*.md"))  # the Master Plans among them tell the plans apart
    found = sorted(found)
    if outputs:
        kept = _without_second_plans(found, folder)
    else:
        kept = _outside_nested_plans([f for f in found if "Outputs" not in f.relative_to(folder).parts])
    return [f for f in kept if f.match(pattern)]


def collect_plan_files(paths):
    """Each file path as given, and the `*.md` files of each folder.

    A folder's walk skips `Outputs/` and every plan nested in another plan's folder.
    """
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            files.extend(files_below(p))
        else:
            files.append(p)
    return files


def _nested_plans(files):
    """The folders of nested plans.

    A folder that holds an `{Abbrev}-Master-Plan.md` or an `{Abbrev}-META-Master-Plan.md`
    is a plan folder. A plan folder below another one is nested, as a fixture tree is.
    A plan's own `Exec-` or `Meta-` child is a half of it, not a nested plan. A folder
    with no Master Plan nests nothing. A file that only ends like a Master Plan does not
    count, so it cannot hide the session that holds it.
    """
    plans = {f.parent for f in files if PLAN_MASTER_RE.match(f.name)}
    return {folder for folder in plans
            if not plans.isdisjoint(folder.parents)
            and not (folder.parent in plans and folder.name.startswith(_HALVES))}


def _outside_nested_plans(files):
    """`files` without the trees of nested plans, by the rule of `_nested_plans`."""
    nested = _nested_plans(files)
    return [f for f in files if nested.isdisjoint(f.parents)]


def _can_be_of_second_plan(file, folder):
    """Whether a folder between `folder` and the file holds what makes a second plan: a Master Plan, or below an `Outputs/` a session folder in a sprint folder."""
    parts = file.relative_to(folder).parts[:-1]
    for k in range(1, len(parts) + 1):
        above, is_own_half = folder.joinpath(*parts[:k]), k == 1 and parts[0].startswith(_HALVES)
        forms = [*([] if is_own_half else ["*-Master-Plan.md"]), *(f"{half}Sprint-*/Session-*" for half in ("", "Exec-*/", "Meta-*/") if "Outputs" in parts[:k])]
        if any(next(above.glob(form), None) for form in forms):
            return True
    return False


def _without_second_plans(files, folder):
    """`files` without those of a second plan below `folder`. Each other file below `Outputs/` stays.

    A second plan is one of two folders:
    * a nested plan that holds a sprint folder, itself or in its `Exec-` or `Meta-` half. A lone copy of a Master Plan is a report.
    * below an `Outputs/`, a folder that holds a session folder in a sprint folder, itself or in its half. It needs no Master Plan.

    A plan can also be saved into `Outputs/` itself. Then its sprint folders, its half and its Master Plan are left out, and the reports beside them stay.
    """
    paths = {f: f.relative_to(folder).parts for f in files}
    homes, second = set(), set()  # the folders that hold a sprint folder, and the second plans
    for parts in paths.values():
        for k, name in enumerate(parts[:-1]):
            if SPRINT_FOLDER_RE.match(name):
                home = parts[:k]
                both = {home, home[:-1]} if home and home[-1].startswith(_HALVES) else {home}
                homes |= both
                if SESSION_FOLDER_RE.match(parts[k + 1]) and k + 2 < len(parts):
                    second |= {one for one in both if "Outputs" in one}
    second |= homes & {nested.relative_to(folder).parts for nested in _nested_plans(files)}

    def is_of_second_plan(parts):
        for k in range(1, len(parts)):
            if parts[:k] in second:
                name, is_file = parts[k], k + 1 == len(parts)
                if parts[k - 1] != "Outputs" or (PLAN_MASTER_RE.match(name) if is_file else SPRINT_FOLDER_RE.match(name) or name.startswith(_HALVES) and parts[:k + 1] in homes):
                    return True
        return False

    return [f for f, parts in paths.items() if not is_of_second_plan(parts)]
