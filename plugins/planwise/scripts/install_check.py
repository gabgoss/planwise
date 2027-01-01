#!/usr/bin/env python3
"""Read-only check: is the running planwise copy the project's marketplace install?

`/planwise init` runs this before it creates anything. Claude Code can run
planwise from any copy it loads: a project-scope marketplace install, a
user-scope install, an account-synced copy, or a `--plugin-dir` dev tree. Init
used to trust whichever copy ran it, so a stale copy could pin its own
`plugin_root` into a new project. This module compares the running copy with
the install record Claude Code keeps, and returns one verdict:

- `OK`: the running root is the install that applies to this project, and its
  version is not older than the marketplace clone's.
- `NOT_MARKETPLACE_INSTALL`: no `planwise@{marketplace}` install applies to this
  project, or the one that applies has a different `installPath`.
- `BEHIND_MARKETPLACE`: the running copy is the applicable install, but the
  marketplace clone carries a newer version.

The install that applies is the first match in this order: the `local` entry for
this `projectPath`, then the `project` entry for it, then the `user` entry.
Paths compare with case and separators normalised, as written and with links
resolved. Inside a git linked worktree, the `local` or `project` entry recorded
for the main checkout applies as well, after any entry recorded for the
worktree's own path: the worktree is the same project at another path.

`check()` reads files only. The CLI's `--refresh` flag first runs
`claude plugin marketplace update {marketplace}`. A failed refresh prints a
`refresh failed:` line and the check runs against the clone as it is.

CLI: python -B install_check.py [--project-root PATH] [--running-root PATH]
                                [--config-dir PATH] [--refresh] [--json]
Prints one `INSTALL_CHECK: {verdict} ...` line. Exit 0 for every verdict, and 1
for a usage error.
"""

import argparse
import json
import os
import posixpath
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

PLUGIN_NAME = "planwise"
OK = "OK"
NOT_MARKETPLACE_INSTALL = "NOT_MARKETPLACE_INSTALL"
BEHIND_MARKETPLACE = "BEHIND_MARKETPLACE"
SCOPE_ORDER = ("local", "project", "user")
REFRESH_TIMEOUT = 120


def norm(path) -> str:
    """Case- and separator-normalised form of a path, for comparison only."""
    text = str(path).replace("\\", "/")
    text = posixpath.normpath(text) if text else text
    return text.rstrip("/").lower()


def version_tuple(text) -> tuple:
    parts = [int(p) for p in "".join(c if c.isdigit() else " " for c in str(text or "")).split()]
    return tuple(parts)


def compare_versions(a: str, b: str) -> int:
    """-1, 0 or 1 per numeric component, zero-padded."""
    ta, tb = version_tuple(a), version_tuple(b)
    size = max(len(ta), len(tb))
    ta, tb = ta + (0,) * (size - len(ta)), tb + (0,) * (size - len(tb))
    return (ta > tb) - (ta < tb)


def default_config_dir() -> Path:
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env) if env else Path.home() / ".claude"


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def plugin_version(root) -> "str | None":
    data = _read_json(Path(root) / ".claude-plugin" / "plugin.json")
    if isinstance(data, dict) and data.get("version"):
        return str(data["version"])
    return None


def marketplace_name(running_root, installed: dict) -> "str | None":
    """The marketplace a cache path names, else the only `planwise@*` key."""
    parts = norm(running_root).split("/")
    for i in range(len(parts) - 3):
        if parts[i:i + 2] == ["plugins", "cache"] and parts[i + 3] == PLUGIN_NAME:
            # norm() lower-cases; recover the key's own spelling from the install record.
            lowered = parts[i + 2]
            for key in installed:
                if key.lower() == f"{PLUGIN_NAME}@{lowered}":
                    return key.split("@", 1)[1]
            return lowered
    keys = [k for k in installed if k.split("@", 1)[0] == PLUGIN_NAME and "@" in k]
    if len(keys) == 1:
        return keys[0].split("@", 1)[1]
    return None


def _is_bare(common: Path) -> bool:
    """True when the common git folder's config sets `core.bare` to true. An unreadable config
    reads as not bare."""
    try:
        lines = (common / "config").read_text(encoding="utf-8", errors="replace").splitlines()
    except (OSError, ValueError):
        return False
    section, bare = "", False
    for line in lines:
        text = line.strip()
        if text.startswith("["):
            section = text.strip("[]").strip().lower()
        elif section == "core" and "=" in text:
            key, value = (part.strip().lower() for part in text.split("=", 1))
            if key == "bare":
                bare = value in ("true", "yes", "on", "1")
    return bare


def _linked_worktree_main(base: Path) -> "Path | None":
    """The main checkout of the linked worktree rooted at `base`, or None.

    A linked worktree's `.git` is a file that reads `gitdir: <admin folder>`. The admin folder
    holds a `commondir` file that names the common git folder. The main checkout is the folder
    that holds that common folder, when the folder is named `.git` and is not bare.

    Three shapes return None. A submodule's `.git` file names a folder with no `commondir`. A
    bare repository has no main checkout, even when its folder is named `.git`. A `.git` file
    written by a POSIX-layer git on Windows names a path this process cannot open.
    """
    try:
        first = (base / ".git").read_text(encoding="utf-8", errors="replace").splitlines()[0]
        if not first.startswith("gitdir:"):
            return None
        admin = Path(first[len("gitdir:"):].strip())
        if not admin.is_absolute():
            admin = base / admin
        named = (admin / "commondir").read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, IndexError, ValueError):
        # ValueError: a corrupt `.git` file can hold a NUL byte, which no path may carry.
        return None
    if not named:
        return None
    common = Path(os.path.normpath(admin / named))
    if common.name != ".git" or _is_bare(common):
        return None
    return common.parent


def main_checkout_root(project_root) -> "Path | None":
    """The same project folder inside the main checkout, when `project_root` sits in a git
    linked worktree. None for an ordinary checkout and for a folder outside git.

    Claude Code records a `local` or `project` install under the path of the checkout that
    installed it. A linked worktree is the same project at another path. Reads files only,
    and runs no git process.
    """
    root = Path(os.path.abspath(str(project_root)))
    for base in (root, *root.parents):
        dot_git = base / ".git"
        if dot_git.is_dir():
            return None
        if dot_git.is_file():
            main = _linked_worktree_main(base)
            return None if main is None else main / root.relative_to(base)
    return None


def linked_worktrees(main) -> "list[Path]":
    """The folder of each linked worktree of the main checkout rooted at `main`.

    Each admin folder of the main checkout holds a `gitdir` file with the path of the worktree's
    `.git` file. A worktree that was deleted by hand leaves its admin folder behind, so only a
    folder that exists is returned. An entry that cannot be read is skipped. Reads files only, and
    runs no git process."""
    try:
        admins = sorted((Path(main) / ".git" / "worktrees").iterdir())
    except OSError:
        return []
    found = []
    for admin in admins:
        try:
            named = (admin / "gitdir").read_text(encoding="utf-8", errors="replace").strip()
            # An absolute path replaces the admin folder. A newer git can write a relative one.
            folder = Path(os.path.normpath(admin / named)).parent
            if named and folder.is_dir():
                found.append(folder)
        except (OSError, ValueError):  # ValueError: a NUL byte, which no path may carry
            continue
    return found


def checkout_twins(folder) -> "list[Path]":
    """`folder`, then the same folder of the main checkout when it sits in a linked worktree.

    A run that starts in the main checkout keeps its state file there after its session enters a
    worktree, so a reader of run state looks in both, the worktree's own folder first."""
    main = main_checkout_root(folder)
    return [Path(folder)] if main is None else [Path(folder), main]


def state_file(folder, name: str) -> Path:
    """The state file `name` in `folder` or in its main-checkout twin, else its path in `folder`."""
    paths = [twin / name for twin in checkout_twins(folder)]
    return next((path for path in paths if path.is_file()), paths[0])


def state_files(folder) -> "list[Path]":
    """Every `.json` state file of `folder` and its main-checkout twin, by name. The worktree's
    own file wins over a twin of the same name."""
    found: dict[str, Path] = {}
    for twin in checkout_twins(folder):
        for path in twin.glob("*.json") if twin.is_dir() else []:
            found.setdefault(path.name, path)
    return [found[name] for name in sorted(found)]


def _spellings(path) -> "set[str]":
    """The comparison forms of one path: as written, and with links, junctions and short names
    resolved. git records resolved paths, and an install record may hold another spelling."""
    text = str(path or "")
    if not text:
        return set()
    forms = {norm(text)}
    try:
        forms.add(norm(os.path.realpath(text)))
    except (OSError, ValueError):
        pass
    return forms


def applicable_entry(entries: list, project_root) -> "dict | None":
    """The install entry that applies to the project: local, then project, then user.

    A `local` or `project` entry applies when its `projectPath` is the project root. Inside a
    git linked worktree the entries recorded for the main checkout apply too. Every entry
    recorded for the worktree's own path comes first, so a worktree with an install of its own
    keeps it. A `user` entry carries no project path and comes last.
    """
    def newest(matches: list) -> dict:
        return max(matches, key=lambda e: str(e.get("lastUpdated", "")))

    roots = [project_root]
    main = main_checkout_root(project_root)
    if main is not None:
        roots.append(main)
    for root in roots:
        want = _spellings(root)
        for scope in (s for s in SCOPE_ORDER if s != "user"):
            matches = [
                e for e in entries
                if isinstance(e, dict) and e.get("scope") == scope and _spellings(e.get("projectPath")) & want
            ]
            if matches:
                return newest(matches)
    matches = [e for e in entries if isinstance(e, dict) and e.get("scope") == "user"]
    return newest(matches) if matches else None


def marketplace_clone(config_dir, marketplace) -> "tuple[str | None, str | None]":
    """The version the marketplace clone carries, and the clone's `lastUpdated`."""
    known = _read_json(Path(config_dir) / "plugins" / "known_marketplaces.json")
    if not isinstance(known, dict) or not isinstance(known.get(marketplace), dict):
        return None, None
    record = known[marketplace]
    last_updated = record.get("lastUpdated")
    location = record.get("installLocation")
    if not location:
        return None, last_updated
    clone = Path(location)
    manifest = _read_json(clone / ".claude-plugin" / "marketplace.json")
    source = None
    if isinstance(manifest, dict):
        for plugin in manifest.get("plugins") or []:
            if isinstance(plugin, dict) and plugin.get("name") == PLUGIN_NAME:
                source = plugin.get("source")
                break
    if isinstance(source, str):
        version = plugin_version(clone / source)
        if version:
            return version, last_updated
    return plugin_version(clone / "plugins" / PLUGIN_NAME), last_updated


def check(running_root, project_root, config_dir) -> dict:
    """Return the verdict for the running copy. Reads files only; never writes."""
    result = {
        "verdict": NOT_MARKETPLACE_INSTALL,
        "running_root": Path(str(running_root)).as_posix(),
        "running_version": plugin_version(running_root),
        "marketplace": None,
        "marketplace_version": None,
        "clone_last_updated": None,
        "scope": None,
        "install_path": None,
        "reason": "",
    }
    data = _read_json(Path(config_dir) / "plugins" / "installed_plugins.json")
    installed = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(installed, dict):
        result["reason"] = "installed_plugins.json is missing or unreadable"
        return result
    marketplace = marketplace_name(running_root, installed)
    result["marketplace"] = marketplace
    if marketplace is None:
        result["reason"] = "no planwise marketplace install is recorded"
        return result
    version, last_updated = marketplace_clone(config_dir, marketplace)
    result["marketplace_version"] = version
    result["clone_last_updated"] = last_updated
    entry = applicable_entry(installed.get(f"{PLUGIN_NAME}@{marketplace}") or [], project_root)
    if entry is None:
        result["reason"] = f"no {PLUGIN_NAME}@{marketplace} install applies to this project"
        return result
    result["scope"] = entry.get("scope")
    install_path = entry.get("installPath") or ""
    result["install_path"] = Path(install_path).as_posix() if install_path else None
    if norm(install_path) != norm(running_root):
        result["reason"] = "the running copy is not the install that applies to this project"
        return result
    running = result["running_version"]
    if version and running and compare_versions(running, version) < 0:
        result["verdict"] = BEHIND_MARKETPLACE
        result["reason"] = f"the marketplace carries {version}, newer than the running {running}"
        return result
    result["verdict"] = OK
    return result


def refresh(marketplace) -> "str | None":
    """Run `claude plugin marketplace update`. Return None on success, else the cause."""
    if not marketplace:
        return "no marketplace name to refresh"
    exe = shutil.which("claude")
    if exe is None:
        return "claude is not on PATH"
    try:
        proc = subprocess.run(
            [exe, "plugin", "marketplace", "update", marketplace],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=REFRESH_TIMEOUT, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return f"exit {proc.returncode}" + (f": {detail[-1]}" if detail else "")
    return None


def format_line(result: dict) -> str:
    def val(key):
        value = result.get(key)
        return "none" if value in (None, "") else str(value)

    return (
        f"INSTALL_CHECK: {result['verdict']} running={val('running_version')} "
        f"marketplace={val('marketplace_version')} marketplace_name={val('marketplace')} "
        f"scope={val('scope')} install_path={val('install_path')} running_root={val('running_root')}"
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check that the running planwise copy is the project's install.")
    parser.add_argument("--project-root", default=os.getcwd())
    parser.add_argument("--running-root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--config-dir", default=None)
    parser.add_argument("--refresh", action="store_true",
                        help="run `claude plugin marketplace update` before the check")
    parser.add_argument("--json", action="store_true", help="also print the result as one JSON line")
    args = parser.parse_args(argv)
    config_dir = Path(args.config_dir) if args.config_dir else default_config_dir()

    if args.refresh:
        data = _read_json(config_dir / "plugins" / "installed_plugins.json")
        installed = data.get("plugins") if isinstance(data, dict) else None
        name = marketplace_name(args.running_root, installed if isinstance(installed, dict) else {})
        cause = refresh(name)
        if cause is not None:
            _, last_updated = marketplace_clone(config_dir, name) if name else (None, None)
            print(f"refresh failed: {cause}")
            print(f"Using the marketplace clone as it is (lastUpdated={last_updated or 'unknown'}).")

    result = check(args.running_root, args.project_root, config_dir)
    print(format_line(result))
    if result["reason"]:
        print(f"reason: {result['reason']}")
    if args.json:
        print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
