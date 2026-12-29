#!/usr/bin/env python3
"""Initialize planwise project structure — CLI entry point + composition root.

Owns fresh-init scaffolding (directories, seed files, rule install, settings)
and the argparse-driven main() dispatch. The heavier subsystems live in
sibling same-directory modules and are imported/re-exported here so
`import init_project` keeps working unchanged: rule_registry (the
INSTALLED_RULES/DESCOPED_RULES tables and the paths:/frontmatter helpers --
a leaf module, so the siblings below import it instead of this file),
upgrade_io (backup/disposition/transfer primitives), config_gen
(InitConfig + config.yaml generation/migration), rule_divergence (installed-
vs-shipped structural classification), rule_descope_migration (rule de-scope
migration), artifact_upgrade (the --upgrade writer), doctor_sweeps + doctor_cli
(the --doctor/--list-diverged/--prune-stale/--prune-upgrade-leftovers
diagnostics), and lessons_bootstrap
(the categorization schema + lessons-scaffolding routine).

Creates directories, copies seed files, generates config.yaml,
installs reference files as path-scoped rules, and installs two global style
rules.

Usage:
    python init_project.py --name "MyProject" [options]

Options:
    --name          Project name (required)
    --root          Planwise root directory (default: planwise)
    --plans-dir     Plans subdirectory name (default: Plans)
    --backlog-dir   Backlog subdirectory name (default: Backlog)
    --lessons-dir   Lessons subdirectory name (default: LessonsLearned)
    --feedback-dir  Feedback subdirectory name (default: Feedback)
    --scope         Install scope: project, user, or local (default: project)
    --plan-tier     Claude plan tier: pro (200K) or max (1M). Default: pro.
"""

import argparse
import copy
import dataclasses
import json
import os
import sys
from pathlib import Path

# When this file is run directly (`python init_project.py ...`), Python
# registers it as sys.modules["__main__"], NOT sys.modules["init_project"].
# No sibling imports from init_project at module level any more (the shared
# names live in rule_registry), but artifact_upgrade's feedback-dir backfill
# still does a call-time `from init_project import _backfill_feedback_dir, ...`.
# Without this alias, that statement would trigger a SECOND, independent
# import of this same file under the "init_project" key, re-executing it from
# the top. Aliasing first gives that import the already-loaded module object
# to resolve against, exactly as the normal `import init_project` case has.
if __name__ == "__main__":
    sys.modules.setdefault("init_project", sys.modules[__name__])

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import install_check
import layout_migrate
import worktree_seed
from constants import InstallScope
from migration_answers import AnswersError, load_answers
from pyyaml_remedy import pyyaml_install_command

try:
    from gitignore_entry import ensure_line, model_draft_line
except ImportError:
    raise ImportError(
        "gitignore_entry is required for init_project's .gitignore draft entry; "
        "the scripts/ directory appears to be partially installed"
    )

try:
    from rule_registry import (
        DESCOPED_RULES,  # noqa: F401 -- re-exported for callers of init_project
        INSTALLED_RULES,
        resolve_rule_paths_value,
        update_frontmatter,
    )
except ImportError:
    raise ImportError(
        "rule_registry is required for init_project's INSTALLED_RULES/"
        "DESCOPED_RULES tables and rule-write helpers; the scripts/ directory "
        "appears to be partially installed"
    )

try:
    from upgrade_io import (
        _append_disposition_log,  # noqa: F401 -- re-exported for callers of init_project
        _installed_hash,
        _load_raw_config,  # noqa: F401 -- re-exported for callers of init_project
        _load_verdict_override,  # noqa: F401 -- re-exported for callers of init_project
        _load_verdicts_cache,  # noqa: F401 -- re-exported for callers of init_project
        _record_disposition,  # noqa: F401 -- re-exported for callers of init_project
        _transfer_customization,  # noqa: F401 -- re-exported for callers of init_project
        _write_backup_preimage,  # noqa: F401 -- re-exported for callers of init_project
    )
except ImportError:
    raise ImportError(
        "upgrade_io is required for init_project's backup/disposition/transfer "
        "primitives; the scripts/ directory appears to be partially installed"
    )

try:
    from config_gen import (
        MIGRATABLE_CONTEXT_SUBKEYS,  # noqa: F401 -- re-exported for callers of init_project
        MIGRATABLE_TOP_LEVEL_KEYS,  # noqa: F401 -- re-exported for callers of init_project
        PLAN_TIER_WINDOWS,
        ConfigResult,
        InitConfig,
        _apply_feedback_keys,
        _bump_plugin_version,  # noqa: F401 -- re-exported for callers of init_project
        _context_subkeys_delta,  # noqa: F401 -- re-exported for callers of init_project
        _existing_context_subkeys,  # noqa: F401 -- re-exported for callers of init_project
        _flip_token_saver_on,  # noqa: F401 -- re-exported for callers of init_project
        backfill_lesson_statuses,
        backfill_project_dirs,
        extract_top_level_block,  # noqa: F401 -- re-exported for callers of init_project
        find_context_block,  # noqa: F401 -- re-exported for callers of init_project
        generate_config,
        get_plugin_root,
        get_upgrade_config,  # noqa: F401 -- re-exported for callers of init_project
        merge_context_subkeys,  # noqa: F401 -- re-exported for callers of init_project
        migrate_config,
        read_plugin_version,
        refresh_verified_cli_version,
        write_config_checked,
    )
except ImportError:
    raise ImportError(
        "config_gen is required for init_project's config.yaml generation/migration; "
        "the scripts/ directory appears to be partially installed"
    )

try:
    from rule_divergence import (
        _BOM_CHAR,  # noqa: F401 -- re-exported for callers of init_project
        _DEGRADED_VERDICT_SOURCE,  # noqa: F401 -- re-exported for callers of init_project
        _FALLBACK_PATHS_LINE_RE,  # noqa: F401 -- re-exported for callers of init_project
        _FM_KEY_LINE_RE,  # noqa: F401 -- re-exported for callers of init_project
        HAS_STRUCTURAL_COMPARE,  # noqa: F401 -- re-exported for callers of init_project
        StructuralVerdict,  # noqa: F401 -- re-exported for callers of init_project
        _classify_diverged,  # noqa: F401 -- re-exported for callers of init_project
        _destructively_removable,  # noqa: F401 -- re-exported for callers of init_project
        _extract_paths_value,  # noqa: F401 -- re-exported for callers of init_project
        _parse_frontmatter_map,  # noqa: F401 -- re-exported for callers of init_project
        _split_frontmatter_block,  # noqa: F401 -- re-exported for callers of init_project
        _split_frontmatter_fallback,  # noqa: F401 -- re-exported for callers of init_project
        _verdict_not_analyzed,  # noqa: F401 -- re-exported for callers of init_project
        classify_blocks,  # noqa: F401 -- re-exported for callers of init_project
        is_safe_to_remove,  # noqa: F401 -- re-exported for callers of init_project
        is_subset,  # noqa: F401 -- re-exported for callers of init_project
        normalize_rule_for_diff,  # noqa: F401 -- re-exported for callers of init_project
        structural_compare,  # noqa: F401 -- re-exported for callers of init_project
    )
except ImportError:
    raise ImportError(
        "rule_divergence is required for init_project's structural-verdict "
        "classification; the scripts/ directory appears to be partially installed"
    )

try:
    from lessons_bootstrap import (
        DEFAULT_CATEGORIZATION,  # noqa: F401 -- re-exported for callers of init_project
        LessonsBootstrap,  # noqa: F401 -- re-exported for callers of init_project
        _emit_lessons_bootstrap_banner,  # noqa: F401 -- re-exported for callers of init_project
        _lessons_seed_dst_names,
        _seed_lessons_index,  # noqa: F401 -- re-exported for callers of init_project
        bootstrap_lessons_artifacts,
        render_categorization_file,  # noqa: F401 -- re-exported for callers of init_project
    )
except ImportError:
    raise ImportError(
        "lessons_bootstrap is required for init_project's lessons-scaffolding "
        "bootstrap; the scripts/ directory appears to be partially installed"
    )

try:
    from backlog_migration import (
        _emit_backlog_migration_banner,
        migrate_backlog_if_legacy,
    )
except ImportError:
    raise ImportError(
        "backlog_migration is required for init_project's backlog-index "
        "retrofit on a fresh init; the scripts/ directory appears to be "
        "partially installed"
    )

try:
    from lessons_migration import (
        _emit_lessons_migration_banner,
        migrate_lessons_if_legacy,
    )
except ImportError:
    raise ImportError(
        "lessons_migration is required for init_project's lessons-index "
        "retrofit on a fresh init; the scripts/ directory appears to be "
        "partially installed"
    )

try:
    import config_loader
    import generate_plans_index
    from plans_migration import (
        _emit_plans_migration_banner,
        migrate_plans_if_legacy,
    )
except ImportError:
    raise ImportError(
        "plans_migration and generate_plans_index are required for "
        "init_project's plans-index retrofit and seed render on a fresh "
        "init; the scripts/ directory appears to be partially installed"
    )

try:
    from rule_descope_migration import (
        RESCOPE_MIGRATION_VERSION,  # noqa: F401 -- re-exported for callers of init_project
        _version_tuple,  # noqa: F401 -- re-exported for callers of init_project
        migrate_installed_rules,  # noqa: F401 -- re-exported for callers of init_project
    )
except ImportError:
    raise ImportError(
        "rule_descope_migration is required for init_project's de-scope "
        "migration re-exports; the scripts/ directory appears to be "
        "partially installed"
    )

try:
    from artifact_upgrade import (
        _commit_upgrade_pin,  # noqa: F401 -- re-exported for callers of init_project
        _repoint_plugin_root,  # noqa: F401 -- re-exported for callers of init_project
        _run_upgrade,
        _same_path,  # noqa: F401 -- re-exported for callers of init_project
        load_artifact_manifest,
        upgrade_artifacts,  # noqa: F401 -- re-exported for callers of init_project
    )
except ImportError:
    raise ImportError(
        "artifact_upgrade is required for init_project's artifact-refresh/"
        "upgrade re-exports; the scripts/ directory appears to be partially "
        "installed"
    )

try:
    from doctor_sweeps import (
        FORMERLY_MIRRORED_AGENTS,  # noqa: F401 -- re-exported for callers of init_project
        lint_installed_divergence,  # noqa: F401 -- re-exported for callers of init_project
        lint_rule_overscope,  # noqa: F401 -- re-exported for callers of init_project
        sweep_orphaned_agent_mirrors,  # noqa: F401 -- re-exported for callers of init_project
        sweep_stale_descoped_rules,  # noqa: F401 -- re-exported for callers of init_project
    )
except ImportError:
    raise ImportError(
        "doctor_sweeps is required for init_project's doctor-sweep re-exports; "
        "the scripts/ directory appears to be partially installed"
    )

try:
    from doctor_cli import (
        _detect_orphaned_block_signature,  # noqa: F401 -- re-exported for callers of init_project
        _doctor_config_parse_check,  # noqa: F401 -- re-exported for callers of init_project
        _doctor_version_gate,  # noqa: F401 -- re-exported for callers of init_project
        _list_diverged_rows,  # noqa: F401 -- re-exported for callers of init_project
        _read_configured_plugin_root,  # noqa: F401 -- re-exported for callers of init_project
        _read_pinned_plugin_version,  # noqa: F401 -- re-exported for callers of init_project
        _resolve_doctor_config_path,  # noqa: F401 -- re-exported for callers of init_project
        _run_doctor,
        _run_list_diverged,
        _run_prune_stale,
        _run_prune_upgrade_leftovers,
    )
except ImportError:
    raise ImportError(
        "doctor_cli is required for init_project's doctor-dispatcher "
        "re-exports; the scripts/ directory appears to be partially installed"
    )

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")


@dataclasses.dataclass
class SkippedArtifact:
    """A render the init script did not produce, with banner-ready context.

    Aggregated in main() so Step 10 surfaces every skip with reason + the
    consumer skill affected + the remediation hint, instead of letting a
    silent skip surface only when the downstream skill runs.
    """
    artifact: str           # human-readable artifact path
    reason: str             # short reason (e.g., "config.yaml: categorization block missing")
    consumer: str           # downstream skill or handler that needs this artifact
    remediation: str        # concrete next-step the user should take


def create_directories(cfg: InitConfig) -> list[str]:
    """Create planwise directories. Returns only the paths this call created;
    a directory that already existed is omitted.

    When config.yaml exists, its directory names win over the `cfg` values,
    resolved the way the seed copy and the upgrade feedback backfill resolve
    them. On a fresh init config.yaml does not exist yet, so the `cfg` values
    apply.

    In a linked git worktree the drafts folder is created in the main
    checkout, and it is returned as an absolute path.
    """
    created = []
    root = cfg.project_root
    feedback_rel = _configured_feedback_rel(cfg, root / cfg.planwise_root / "config.yaml")
    dirs = [
        *(root / config_loader.resolve_index_target(cfg, family)[0]
          for family in ("plans", "backlog", "lessons")),
        root / config_loader.resolve_index_target(cfg, "plans")[0] / config_loader.PLAN_BUILD_DIRNAME,
        config_loader.resolve_feedback_dir(root / cfg.planwise_root, feedback_rel),
        root / ".claude" / "rules" / "planwise",
    ]
    for d in dirs:
        existed = d.is_dir()
        d.mkdir(parents=True, exist_ok=True)
        if not existed:
            try:
                created.append(str(d.relative_to(root)))
            except ValueError:  # the drafts folder of a linked worktree
                created.append(d.as_posix())
    return created


def copy_seed_files(cfg: InitConfig) -> list[str]:
    """Copy seed index files. Skips if destination exists. Returns list of copied files.

    The lessons hub and its two companions are named from the project's
    configured `index_files.lessons` (defaulting to
    `00-Index-LessonsLearned.md` when config.yaml does not exist yet -- the
    normal fresh-init ordering, since this runs before generate_config())
    via `_lessons_seed_dst_names` -- the same naming helpers
    `generate_lessons_index.py`'s own footer links use -- never a second,
    hardcoded pair of companion names. The plans seed is named from
    `index_files.plans` the same way, via `config_loader.resolve_index_target`.
    When config.yaml already exists and names the lessons or plans directory,
    that directory wins over the `cfg` value, as in the upgrade backfill.
    """
    copied = []
    lessons_dir_rel, lessons_index_name = config_loader.resolve_index_target(cfg, "lessons")
    plans_dir_rel, plans_index_name = config_loader.resolve_index_target(cfg, "plans")
    lessons_hub_name, lessons_changelog_name, lessons_promotion_name = (
        _lessons_seed_dst_names(lessons_index_name)
    )
    seeds = [
        ("00-Index-Backlog.md", f"{cfg.planwise_root}/{cfg.backlog_dir}/00-Index-Backlog.md"),
        ("00-Changelog-Backlog.md", f"{cfg.planwise_root}/{cfg.backlog_dir}/00-Changelog-Backlog.md"),
        ("00-Index-LessonsLearned.md", f"{lessons_dir_rel}/{lessons_hub_name}"),
        ("00-Changelog-LessonsLearned.md", f"{lessons_dir_rel}/{lessons_changelog_name}"),
        ("00-PromotionLog-LessonsLearned.md", f"{lessons_dir_rel}/{lessons_promotion_name}"),
        ("00-Index-Plans.md", f"{plans_dir_rel}/{plans_index_name}"),
    ]
    seed_dir = cfg.plugin_root / "seed"
    for src_name, dst_rel in seeds:
        src = seed_dir / src_name
        dst = cfg.project_root / dst_rel
        try:
            src_content = src.read_bytes()
        except FileNotFoundError:
            print(f"  Warning: seed file not found: {src}", file=sys.stderr)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(dst, "xb") as f:
                f.write(src_content)
        except FileExistsError:
            continue
        copied.append(dst_rel)
    return copied


def render_new_plans_index(cfg: InitConfig, seeds: list[str]) -> str | None:
    """Re-render a plans index this run seeded, so its legend follows the
    configured `plan_statuses:`.

    The seed carries the default ten-value legend, so a config that sets a
    different `plan_statuses:` would fail `generate_plans_index.py --check` the
    moment init finished. This writes through the generator's own render, and
    only for an index `copy_seed_files()` created in this run: an index that
    already existed, in any shape, is never touched. A seed that already equals
    the render (the default statuses) keeps its seed bytes. Never raises.
    Returns a one-line note when it wrote, else None.
    """
    try:
        config_path = cfg.project_root / cfg.planwise_root / "config.yaml"
        if not config_path.is_file():
            return None
        config = config_loader.load_config(Path(__file__), config_path=config_path)
        index_path = Path(config["_plans_index"])
        seeded = {(cfg.project_root / rel).resolve() for rel in seeds}
        if index_path.resolve() not in seeded:
            return None
        disk = index_path.read_text(encoding="utf-8", newline="")
        render = generate_plans_index.render_plans_index(config)
        if generate_plans_index.index_matches_render(disk, render):
            return None
        result = generate_plans_index.write_plans_index(config)
        if not result.written:
            return None
        return f"Plans index: {index_path} rendered with the configured plan_statuses"
    except Exception as exc:  # noqa: BLE001 -- the seed copy stands if the render fails
        print(f"  Warning: plans index render skipped: {exc}", file=sys.stderr)
        return None


try:
    from transfer_review import run_review_transfers
except ImportError:
    raise ImportError(
        "transfer_review is required for init_project's --review-transfers "
        "diagnostic; the scripts/ directory appears to be partially installed"
    )


def install_rules(cfg: InitConfig) -> list[str]:
    """Copy reference files as rules with updated paths: frontmatter.
    Skips if destination exists. Returns list of installed rules."""
    installed = []
    refs_dir = cfg.plugin_root / "references"
    rules_dir = cfg.project_root / ".claude" / "rules" / "planwise"

    for filename, paths_template in INSTALLED_RULES:
        paths_value = resolve_rule_paths_value(cfg, paths_template)
        dst = rules_dir / filename
        src = refs_dir / filename
        try:
            content = src.read_text(encoding="utf-8")
        except FileNotFoundError:
            print(f"  Warning: reference not found: {src}", file=sys.stderr)
            continue

        content = update_frontmatter(content, paths_value)
        try:
            with open(dst, "x", encoding="utf-8") as f:
                f.write(content)
        except FileExistsError:
            continue
        installed.append(filename)

    from style_rules import format_duplicate_line, install_style_rules

    style_installed, style_skipped = install_style_rules(cfg)
    installed.extend(style_installed)
    for duplicate in style_skipped:
        print(format_duplicate_line(*duplicate))

    return installed


def get_settings_path(cfg: InitConfig) -> Path:
    """Return the settings.json path based on install scope.

    The user scope reads the user config folder: `$CLAUDE_CONFIG_DIR` when set, else `~/.claude`.
    """
    if cfg.install_scope == InstallScope.USER:
        return install_check.default_config_dir() / "settings.json"
    elif cfg.install_scope == InstallScope.LOCAL:
        return cfg.project_root / ".claude" / "settings.local.json"
    else:  # project
        return cfg.project_root / ".claude" / "settings.json"


_UTF8_BOM = b"\xef\xbb\xbf"


def _read_settings_bytes(path: Path) -> bytes | None:
    """The file's bytes, or None when it does not exist."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write_settings_json(path: Path, settings: dict, original: bytes | None) -> None:
    """Write `settings` keeping the original file's newline style, BOM and
    trailing newline. A new file gets LF endings and a trailing newline."""
    text = (original or b"").decode("utf-8-sig", errors="replace")
    newline = "\r\n" if "\r\n" in text else "\n"
    body = json.dumps(settings, indent=2, ensure_ascii=False).replace("\n", newline)
    if not original or text.endswith("\n"):
        body += newline
    bom = _UTF8_BOM if original and original.startswith(_UTF8_BOM) else b""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bom + body.encode("utf-8"))


BUILD_PLAN_ALLOW = "mcp__planwise__build_plan"
# configure_settings records here what it did with the allow entry, so main can print the right
# banner line without a new return value. The state is "added", "present" or "skipped".
ALLOW_STATE = {"state": None}
ALLOW_BANNER = {
    "added": ("+", ""),
    "present": ("=", " (already present)"),
    "skipped": ("!", " not added (permissions.allow is not a list)"),
}


def configure_settings(cfg: InitConfig) -> tuple[str | None, str | None, str | None]:
    """Apply all settings.json mutations in a single read-write cycle.

    Configures the Agent Teams env var, the Task checklist tools env var,
    and plugin read permissions. A file whose merged content equals what it
    already holds is not rewritten.
    Returns (settings_path, plugin_dir, status). status is "added" (no file
    before), "updated" or "unchanged". All three are None when the file holds
    invalid JSON; plugin_dir is None when the grant already existed.
    """
    settings_path = get_settings_path(cfg)
    settings_path.parent.mkdir(parents=True, exist_ok=True)

    original = _read_settings_bytes(settings_path)
    try:
        settings = {} if original is None else json.loads(original.decode("utf-8-sig"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        print(f"  Warning: {settings_path} contains invalid JSON — skipping settings configuration.", file=sys.stderr)
        print("  Fix the file manually and re-run /planwise init.", file=sys.stderr)
        return None, None, None
    before = copy.deepcopy(settings)

    # Agent Teams
    env = settings.setdefault("env", {})
    env["CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"] = "1"

    # Task checklist tools (Ctrl+T) — absent by default on Opus 4.8/Sonnet 5/
    # Fable 5/Mythos 5 and newer since Claude Code 2.1.233 unless a project
    # opts in.
    env["CLAUDE_CODE_ENABLE_TODO_TOOLS"] = "1"

    # Plugin permissions
    # Grant the version-agnostic plugin-family root (cfg.plugin_root.parent) rather
    # than the version-pinned leaf (cfg.plugin_root). The family root is stable across
    # upgrades, so _run_upgrade() intentionally stays settings-free — there is nothing
    # to refresh. Dedup is parent-aware and normalized for Windows separator/case
    # differences so a broader existing grant is recognized and honoured.
    permissions = settings.setdefault("permissions", {})
    additional_dirs = permissions.setdefault("additionalDirectories", [])
    grant_dir = str(cfg.plugin_root.parent)  # version-agnostic plugin-family root

    def _norm(p):
        return os.path.normcase(os.path.normpath(p))

    def _covers(existing, target):
        """True when existing equals target or is an ancestor directory of target."""
        e, t = _norm(existing), _norm(target)
        return e == t or t.startswith(e + os.sep)

    if any(_covers(d, grant_dir) for d in additional_dirs):
        plugin_dir = None  # already covered by an equal or broader entry → idempotent no-op
    else:
        # Prune version-pinned sibling entries now subsumed by the family-root grant.
        # Only removes entries that are strict descendants of grant_dir (i.e. stale
        # per-version pins for this plugin); unrelated user entries are never touched.
        additional_dirs[:] = [d for d in additional_dirs if not _covers(grant_dir, d)]
        additional_dirs.append(grant_dir)
        plugin_dir = grant_dir

    if cfg.allow_build_plan:
        allow = permissions.setdefault("allow", [])
        if not isinstance(allow, list):
            print(f"  Warning: permissions.allow in {settings_path} is not a list — leaving it unchanged.", file=sys.stderr)
            ALLOW_STATE["state"] = "skipped"
        elif BUILD_PLAN_ALLOW in allow:
            ALLOW_STATE["state"] = "present"
        else:
            allow.append(BUILD_PLAN_ALLOW)
            ALLOW_STATE["state"] = "added"

    if original is not None and settings == before:
        return str(settings_path), plugin_dir, "unchanged"
    _write_settings_json(settings_path, settings, original)
    return str(settings_path), plugin_dir, "added" if original is None else "updated"


THRIFTY_SONIC_KEY = "CLAUDE_CODE_THRIFTY_SONIC"
THRIFTY_SONIC_VALUE = "false"


def get_thrifty_sonic_paths(cfg: InitConfig) -> list[Path]:
    """Return the settings files that carry the standing session-behavior var.

    Always the project's .claude/settings.json and the user-global
    settings.json, whatever the install scope: the var is a session toggle
    meant to apply everywhere, not to one install. The user-global file sits
    in the user config folder, which is $CLAUDE_CONFIG_DIR when set, else
    ~/.claude. The settings.local.json file is never a target.
    """
    return [
        cfg.project_root / ".claude" / "settings.json",
        install_check.default_config_dir() / "settings.json",
    ]


def configure_thrifty_sonic(cfg: InitConfig) -> list[tuple[Path, str]]:
    """Set env.CLAUDE_CODE_THRIFTY_SONIC="false" in every target settings file.

    Each file is read, merged and written independently, so one malformed file
    never blocks the other. Every other key is preserved. Returns one
    (path, status) pair per target, status being "added", "corrected",
    "unchanged" or "skipped" (invalid JSON — a warning is printed).
    """
    results: list[tuple[Path, str]] = []
    for path in get_thrifty_sonic_paths(cfg):
        original = _read_settings_bytes(path)
        try:
            settings = {} if original is None else json.loads(original.decode("utf-8-sig"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            print(f"  Warning: {path} contains invalid JSON — skipping {THRIFTY_SONIC_KEY}.", file=sys.stderr)
            results.append((path, "skipped"))
            continue
        env = settings.setdefault("env", {})
        current = env.get(THRIFTY_SONIC_KEY)
        if current == THRIFTY_SONIC_VALUE:
            results.append((path, "unchanged"))
            continue
        env[THRIFTY_SONIC_KEY] = THRIFTY_SONIC_VALUE
        _write_settings_json(path, settings, original)
        results.append((path, "added" if current is None else "corrected"))
    return results


def _print_skipped_banner(skipped: list[SkippedArtifact]) -> None:
    """Emit the Step 10 SKIPPED section if any artifact was not produced.

    Surfaces every (artifact, reason, consumer, remediation) tuple so the
    user is informed at init-time instead of discovering the gap later when
    the downstream skill fails. Silent on empty input.
    """
    if not skipped:
        return
    print("Skipped (action required):")
    for s in skipped:
        print(f"  ! {s.artifact}")
        print(f"      reason:      {s.reason}")
        print(f"      affects:     {s.consumer}")
        # Indent a remediation's continuation lines to the "remediation: " value
        # column (19 chars: 6 leading spaces + "remediation:" + one space) so a
        # multi-line fix (e.g. a refused backlog migration's action + re-run line)
        # stays visually aligned instead of falling back to column 0.
        remediation = s.remediation.replace("\n", "\n" + " " * 19)
        print(f"      remediation: {remediation}")
    print()


def _backfill_feedback_dir(cfg: InitConfig, config_path: Path) -> str | None:
    """Backfill `project.feedback_dir` into a config that predates the key.

    Purely additive, mirroring migrate_config's own contract: runs only when
    the key is absent from the config already on disk, and never overwrites
    an existing value. The key gets the current default, `Feedback/Feedback-Drafts`.
    Drafts an older install keeps in `feedback-drafts/` or loose in `Feedback/`
    are moved there by `layout_migrate.migrate_feedback_drafts`, not here. The
    key is appended at the end of the multi-line `project:` block, so the insert
    does not depend on any other key (`lessons_dir` is an optional key).
    Returns None: nothing here needs a notice. The return type stays `str | None`
    for the callers that print a notice when one is returned. Nothing is written
    when the key was already present or the config has no multi-line `project:` block.
    """
    if not HAS_YAML or not config_path.exists():
        return None
    try:
        parsed = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return None
    project = parsed.get("project") if isinstance(parsed, dict) else None
    if not isinstance(project, dict) or "feedback_dir" in project:
        return None

    text = config_path.read_text(encoding="utf-8")
    lines = text.split("\n")
    block = config_loader.find_top_level_block(lines, "project")
    if block is None:
        return None
    _header_idx, block_end, subkey_indent = block

    lines.insert(block_end, f'{subkey_indent}feedback_dir: "{layout_migrate.NEW_FEEDBACK_DIR}"')
    write_config_checked(config_path, "\n".join(lines))
    return None


def _apply_layout_migration(cfg: InitConfig, config_path: Path,
                            create_plan_build: bool = True) -> list[layout_migrate.LayoutReport]:
    """Move an older install's `plan-build/` and drafts folders into the current layout.

    The one shared entry point for init, `--migrate` and `--upgrade`. The plans folder
    comes from `resolve_index_target`, so a custom `project.plans_dir` is honoured. With
    `create_plan_build` false, a missing `plan-build/` leaves the new folder to the caller.
    """
    planwise_dir = cfg.project_root / cfg.planwise_root
    plans_dir = cfg.project_root / config_loader.resolve_index_target(cfg, "plans")[0]
    reports = [layout_migrate.migrate_plan_build(planwise_dir, plans_dir, create_missing=create_plan_build)]
    feedback = layout_migrate.migrate_feedback_drafts(planwise_dir, config_path)
    if feedback is not None:
        reports.append(feedback)
    return reports


def _print_layout_reports(reports: list[layout_migrate.LayoutReport], quiet_states: tuple[str, ...] = ()) -> None:
    """Print each report that a caller has not already covered with its own line."""
    for report in reports:
        if report.state in quiet_states and not report.left and not report.note:
            continue
        for line in report.lines():
            print(line)


def _apply_init_feedback_answers(cfg: InitConfig, config_path: Path) -> str:
    """Write the init answers for `feedback.drafts` and `feedback.enabled` into a fresh config.

    The template already carries the block with `drafts: notify`, so the key state is `set`
    and the shared writer splices only the flagged values. The writer prints its own warning
    and leaves the file unchanged when it refuses an edit. Returns the one line to print, built
    from the values read back from the file. The `Feedback drafting:` banner is not printed:
    init asked the question, so the banner would only repeat the answer.
    """
    answered = cfg.feedback_drafts is not None or cfg.feedback_enabled is not None
    if answered:
        _apply_feedback_keys(config_path, "set", cfg.feedback_drafts, cfg.feedback_enabled,
                             planwise_root=cfg.planwise_root, feedback_dir=cfg.feedback_dir,
                             plugin_root=cfg.plugin_root)
    if not HAS_YAML:
        return "Feedback keys: not read back (PyYAML not installed)"
    try:
        values = config_loader.get_feedback_config(
            yaml.safe_load(config_path.read_text(encoding="utf-8")) or {})
    except (OSError, yaml.YAMLError) as exc:
        return f"Feedback keys: could not read back {config_path.name}: {' '.join(str(exc).split())}"
    shown = (f"feedback.drafts: {values['drafts']}, "
             f"feedback.enabled: {'true' if values['enabled'] else 'false'}")
    if not answered:
        return f"Feedback keys: {shown} (template defaults, no answer passed)"
    written = ((cfg.feedback_drafts is None or values["drafts"] == cfg.feedback_drafts)
               and (cfg.feedback_enabled is None or bool(values["enabled"]) == cfg.feedback_enabled))
    return f"Feedback keys: {shown} ({'answered' if written else 'answer NOT written, see the warning above'})"


# What `config_loader.load_config` can raise or exit with on a config it cannot read.
_CONFIG_READ_ERRORS: tuple = config_loader.CONFIG_READ_ERRORS


def _configured_feedback_rel(cfg: InitConfig, config_path: Path) -> str:
    """Return the feedback directory the drafts helper will use for this config.

    When `config_path` exists, the answer comes from `config_loader.load_config`
    itself, with the loader's own parser and the loader's own rule: a non-empty
    string `project.feedback_dir`, else the loader's default. That rule covers a missing
    key, a non-string value, and a `project:` block that is not a mapping. Only
    when the file does not exist yet, or the loader cannot read it, does the
    CLI value `cfg.feedback_dir` apply.
    """
    if config_path.is_file():
        try:
            config = config_loader.load_config(config_path=config_path)
        except _CONFIG_READ_ERRORS:  # an unreadable config falls back to the CLI value
            return str(cfg.feedback_dir)
        project = config_loader._project_block(config)
        return (config_loader._nonempty_str(project.get("feedback_dir"))
                or config_loader.PROJECT_DIR_DEFAULTS["feedback_dir"])
    return str(cfg.feedback_dir)


def _ensure_draft_gitignore(cfg: InitConfig, feedback_rel: str) -> None:
    """Add the model-draft ignore line to the project's `.gitignore` and report it.

    The `.gitignore` lives at the project root, the parent of `planwise_root`.
    A `.gitignore` that cannot be read or written (read-only, or a directory)
    prints one warning and lets the caller continue.
    """
    gitignore_path = cfg.project_root / ".gitignore"
    try:
        line = model_draft_line(cfg.planwise_root, feedback_rel)
    except ValueError as exc:
        print(f".gitignore: warning - draft entry not added; add an ignore line for model drafts by hand ({exc})")
        return
    try:
        added = ensure_line(gitignore_path, line)
    except OSError as exc:
        print(f".gitignore: warning - draft entry not added ({gitignore_path}): {exc}")
        return
    state = "added draft entry" if added else "draft entry already present"
    print(f".gitignore: {state} ({gitignore_path})")


def _run_migrate(cfg: InitConfig) -> int:
    """Execute the --migrate flow and print a focused report. Returns exit code."""
    try:
        path, added, present = migrate_config(cfg)
    except FileNotFoundError as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 2

    statuses_notice = backfill_lesson_statuses(cfg, Path(path))
    project_notice = backfill_project_dirs(cfg, Path(path))
    feedback_notice = _backfill_feedback_dir(cfg, Path(path))
    layout_reports = _apply_layout_migration(cfg, Path(path))

    _ensure_draft_gitignore(cfg, _configured_feedback_rel(cfg, Path(path)))

    print(f"Migration target: {path}")
    if added:
        print("Top-level keys added:")
        for key in added:
            print(f"  + {key}")
    else:
        print("Top-level keys added: (none — config already up to date)")
    if present:
        print("Top-level keys already present (preserved):")
        for key in present:
            print(f"  = {key}")
    if statuses_notice:
        print(statuses_notice)
    if project_notice:
        print(project_notice)
    if feedback_notice:
        print(feedback_notice)
    _print_layout_reports(layout_reports)
    print()
    print("Migration complete.")
    return 0


def _configure_session_settings(cfg: InitConfig) -> list[SkippedArtifact]:
    """Write the settings files and print the commit note. A fresh init and an init that
    seeded a linked worktree both end with this step. Returns the rows it could not apply."""
    skipped: list[SkippedArtifact] = []
    settings_path, plugin_dir, settings_status = configure_settings(cfg)
    if settings_path:
        print(f"Settings configured ({cfg.install_scope} scope):")
        print(f"  {settings_status}: Agent Teams + Task tools ({settings_path})")
        if plugin_dir:
            print(f"  + additionalDirectories: {plugin_dir}")
        if cfg.allow_build_plan:
            mark, note = ALLOW_BANNER[ALLOW_STATE["state"]]
            print(f"  {mark} allow: {BUILD_PLAN_ALLOW}{note}")
    else:
        print("Settings: skipped (see warning above)")
        skipped.append(SkippedArtifact(
            artifact=str(get_settings_path(cfg)),
            reason="settings.json contains invalid JSON",
            consumer="Agent Teams + plugin permissions (all handlers)",
            remediation=f"Fix the JSON in {get_settings_path(cfg)} and re-run /planwise init.",
        ))
    print()

    commit_note = worktree_seed.commit_note(cfg.project_root)
    if commit_note:
        print(commit_note)
        print()

    thrifty_results = configure_thrifty_sonic(cfg)
    print(f"Session env var {THRIFTY_SONIC_KEY}={THRIFTY_SONIC_VALUE} (user + project settings):")
    for thrifty_path, thrifty_status in thrifty_results:
        print(f"  {thrifty_status}: {thrifty_path}")
        if thrifty_status == "skipped":
            skipped.append(SkippedArtifact(
                artifact=str(thrifty_path),
                reason="settings.json contains invalid JSON",
                consumer=THRIFTY_SONIC_KEY,
                remediation=f"Fix the JSON in {thrifty_path} and re-run /planwise init.",
            ))
    print()
    return skipped


def _finish_seeded_init(cfg: InitConfig, seeded: list[str], auto_from: str | None, by_another: bool = False) -> None:
    """Report a worktree seeded from the main checkout, then apply the steps that write outside
    the planwise folder. The copied config.yaml keeps its values, so no init answer changes it.
    `by_another`: another process made the copy, and `seeded` names the planwise folder only."""
    for line in [f"{seeded[0]}: {worktree_seed.CONFIG_PRESENT}"] if by_another else worktree_seed.seeded_lines(seeded):
        print(line)
    print("The copied config.yaml keeps its own values. No init answer was written to it. "
          "Run /planwise upgrade, or edit the file by hand, to change one.")
    print()
    cfg = dataclasses.replace(cfg, planwise_root=seeded[0])
    _ensure_draft_gitignore(
        cfg, _configured_feedback_rel(cfg, cfg.project_root / cfg.planwise_root / "config.yaml"))
    print()
    _print_skipped_banner(_configure_session_settings(cfg))
    print(f"Init complete — resuming /planwise {auto_from}…" if auto_from else "Done!")


def main():
    parser = argparse.ArgumentParser(description="Initialize planwise project structure")
    parser.add_argument("--name", default=None,
                        help="Project name. Required for init/--migrate/--upgrade; "
                             "optional for the read-only --doctor diagnostic.")
    parser.add_argument("--root", default="planwise", help="Planwise root directory")
    parser.add_argument("--plans-dir", default="Plans", help="Plans subdirectory name")
    parser.add_argument("--backlog-dir", default="Backlog", help="Backlog subdirectory name")
    parser.add_argument("--lessons-dir", default="LessonsLearned", help="Lessons subdirectory name")
    parser.add_argument("--feedback-dir", default=layout_migrate.NEW_FEEDBACK_DIR,
                        help="Drafts folder, relative to the planwise root")
    parser.add_argument("--scope", default=InstallScope.PROJECT,
                        choices=[s.value for s in InstallScope],
                        help="Install scope: project, user, or local (default: project)")
    parser.add_argument("--plan-tier", default="pro",
                        choices=sorted(PLAN_TIER_WINDOWS.keys()),
                        help="Claude plan tier: pro (200K context) or max (1M context). Default: pro.")
    parser.add_argument("--token-saver", action="store_true",
                        help="Enable the Token Saver budget engine in the project config "
                             "(sets context.token_saver: true). Applies to both init and "
                             "upgrade. Default off — the engine ships dormant and is "
                             "calibrated via /planwise calibrate.")
    parser.add_argument("--feedback-drafts", choices=("notify", "quiet", "off"), default=None,
                        help="fresh init or --upgrade: set feedback.drafts to this value")
    parser.add_argument("--feedback-enabled", action=argparse.BooleanOptionalAction, default=None,
                        help="fresh init or --upgrade: --feedback-enabled sets feedback.enabled: true, "
                             "--no-feedback-enabled sets it to false; with neither, the template value stays")
    parser.add_argument("--no-calibrate", action="store_true",
                        help="With --upgrade: skip the Token Saver recalibration the "
                             "upgrade runs when Token Saver is on.")
    parser.add_argument("--allow-build-plan", action="store_true",
                        help="Add mcp__planwise__build_plan to permissions.allow in the settings file.")
    parser.add_argument("--project-root", default=None, help="Project root (default: cwd)")
    parser.add_argument("--auto-from", default=None,
                        help="Subroutine mode: caller handler name (e.g., 'plan', 'review'). "
                             "Suppresses team-sharing prompt (Step 9) and replaces Step 10 banner "
                             "with a single line. Used by handlers when invoking init via "
                             "Auto-Init Fallback.")
    parser.add_argument("--migrate", action="store_true",
                        help="Idempotent mode: merge missing top-level keys from "
                             "config.yaml.template into an existing planwise/config.yaml "
                             "without overwriting user customisations. Does not create "
                             "directories, seeds, rules, or settings — use plain /planwise "
                             "init for those. It may append the model-draft ignore "
                             "line to the project's .gitignore.")
    parser.add_argument("--upgrade", action="store_true",
                        help="Refresh installed rules and bump plugin_version: in "
                             "config.yaml after a plugin update.")
    parser.add_argument("--upgrade-pair", default=None, metavar="FROM-to-TO",
                        help="With --upgrade: the version pair the invoking handler "
                             "resolved and pinned at the start of its run (e.g. "
                             "1.0.4-to-1.0.5). The upgrade is refused (exit 2, nothing "
                             "written) when the pair it resolves live differs — a "
                             "plugin cache that moved mid-session must not silently "
                             "retarget the comparator fan-out's verdicts.json or adopt "
                             "a different shipped body than the one analyzed.")
    parser.add_argument("--allow-downgrade", action="store_true",
                        help="With --upgrade: proceed even when config.yaml pins a "
                             "NEWER plugin_version than the plugin executing this "
                             "run. Without it such a run is refused (exit 2, nothing "
                             "written) — invoking an older plugin cache's script "
                             "would otherwise run the upgrade backwards silently. A "
                             "sanctioned downgrade still writes plugin_version and "
                             "plugin_root together in one commit.")
    parser.add_argument("--backlog-reconcile", default=None,
                        choices=["index-wins", "frontmatter-wins"],
                        help="With --upgrade: how the backlog-index retrofit "
                             "resolves a row/frontmatter disagreement. Default "
                             "(omit the flag) is index-wins. frontmatter-wins "
                             "drops the mismatched index cell instead of "
                             "rewriting the item file.")
    parser.add_argument("--lessons-reconcile", default=None,
                        choices=["index-wins", "frontmatter-wins"],
                        help="With --upgrade: how the lessons-index retrofit "
                             "resolves a row/frontmatter disagreement. Default "
                             "(omit the flag) is index-wins. frontmatter-wins "
                             "drops the mismatched index cell instead of "
                             "rewriting the lesson file.")
    parser.add_argument("--migration-answers", default=None, metavar="FILE",
                        help="With --upgrade: a JSON file of answers to questions a "
                             "migration cannot settle alone. A malformed file is "
                             "refused before any write.")
    parser.add_argument("--doctor", action="store_true",
                        help="Read-only diagnostic: scan installed rules and report any "
                             "still scoped to plan/backlog/lessons globs (always-on context "
                             "overscope), with size and a re-scope hint. Does not modify "
                             "anything and does not require --upgrade.")
    parser.add_argument("--verbose", action="store_true",
                        help="With --doctor: list each overscope-acknowledged rule "
                             "(a rule whose frontmatter carries overscope-ack: <reason>) "
                             "with its path, size, matched glob and reason. Without it "
                             "the report shows one footer line for the acknowledged rules.")
    parser.add_argument("--list-diverged", action="store_true",
                        help="Read-only diagnostic: print a JSON array of installed rule "
                             "files whose body diverges from the plugin-shipped version "
                             "(filename, kind, set, installed path, shipped path, "
                             "installed_sha256). Prints [] when "
                             "none diverge. Does not modify anything and does not require --name.")
    parser.add_argument("--review-transfers", action="store_true",
                        help="Read-only diagnostic: print a JSON array with one row per "
                             "file under upgrade-transfers/*-to-*/, comparing each preserved "
                             "body with the current plugin-shipped file, and a rule body also with "
                             "its earlier shipped bodies (status now-upstream, "
                             "still-unique, no-counterpart, not-a-transfer or unreadable). "
                             "Pass --upgrade-pair FROM-to-TO to skip this run's own pair. "
                             "Prints [] when no transfer is on disk. Does not modify "
                             "anything and does not require --name.")
    parser.add_argument("--prune-stale", action="store_true",
                        help="WRITER (opt-in): delete the stale de-scoped rules and "
                             "orphaned agent mirrors that --doctor's read-only sweeps mark "
                             "REMOVABLE, logging every removal to "
                             "upgrade-backups/prune-<date>[-N]/PRUNED.md. Never deletes a "
                             "customized (PRESERVE) rule or agent.")
    parser.add_argument("--prune-upgrade-leftovers", action="store_true",
                        help="WRITER (opt-in): delete the leftover upgrade recovery "
                             "directories --doctor's read-only sweep classifies as "
                             "safe-to-discard or inert, logging every removal to "
                             "upgrade-prune-logs/upgrade-leftovers-<date>[-N]/"
                             "PRUNED-LEFTOVERS.md. Distinct from --prune-stale, which "
                             "targets de-scoped rules and orphaned agent mirrors: this "
                             "flag never touches rules or agents, and never deletes an "
                             "action-required or review-then-discard artifact.")
    parser.add_argument("--prune-classes", default=None, metavar="LIST",
                        help="Comma-separated disposition classes to prune, narrowing "
                             "--prune-upgrade-leftovers to the classes the caller "
                             "confirmed (e.g. 'inert' to drop only consumed verdict "
                             "caches while keeping backups). Omit to prune both "
                             "prunable classes. Can only narrow: action-required and "
                             "review-then-discard are never deletable, whatever is passed.")
    parser.add_argument("--hash-installed", default=None, metavar="PATH",
                        help="Read-only diagnostic: print the sha256 digest of PATH's "
                             "normalized-text pre-image (BOM stripped, line endings "
                             "normalized to \\n) and exit. This is the SAME pre-image "
                             "the verdict-override cache reader hashes against, so a "
                             "verdicts.json entry's installed_sha256 must be computed "
                             "with this flag to be trusted. Does not require --name.")
    args = parser.parse_args()

    # --upgrade-pair is validated up front so a malformed value is a parser
    # error, never a half-run: it is the handler's pinned pair, and the
    # writer's refusal gate depends on it being well-formed.
    expected_pair = None
    if args.upgrade_pair is not None:
        if not (args.upgrade or args.review_transfers):
            parser.error("--upgrade-pair only applies together with --upgrade "
                         "or --review-transfers")
        parts = args.upgrade_pair.split("-to-")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            parser.error("--upgrade-pair must be FROM-to-TO (e.g. 1.0.4-to-1.0.5), "
                         f"got {args.upgrade_pair!r}")
        expected_pair = (parts[0], parts[1])

    # Same up-front shape as --upgrade-pair: a flag that only means anything
    # on the --upgrade path is a parser error elsewhere, never a silent no-op
    # that leaves the caller believing a guard was waived.
    if args.allow_downgrade and not args.upgrade:
        parser.error("--allow-downgrade only applies together with --upgrade")

    if args.backlog_reconcile and not args.upgrade:
        parser.error("--backlog-reconcile requires --upgrade")

    if args.lessons_reconcile and not args.upgrade:
        parser.error("--lessons-reconcile requires --upgrade")

    if args.migration_answers and not args.upgrade:
        parser.error("--migration-answers requires --upgrade")

    # The feedback flags carry an init or upgrade answer. Every other mode would
    # drop them silently, so it refuses them instead.
    if args.feedback_drafts is not None or args.feedback_enabled is not None:
        _other = [flag for flag, on in (
            ("--migrate", args.migrate and not args.upgrade), ("--doctor", args.doctor),
            ("--list-diverged", args.list_diverged), ("--review-transfers", args.review_transfers),
            ("--prune-stale", args.prune_stale),
            ("--prune-upgrade-leftovers", args.prune_upgrade_leftovers),
            ("--hash-installed", args.hash_installed)) if on]
        if _other:
            parser.error(f"--feedback-drafts and --feedback-enabled apply only to a fresh init "
                         f"or --upgrade, not with {_other[0]}")

    if args.hash_installed:
        # The upgrade handler interpolates an absolute path here once per verdict
        # entry, so a typo'd or moved path must surface as a one-line error, not a
        # stack trace mid-fan-out. OSError covers missing/dir/permission cases;
        # UnicodeDecodeError covers a non-text file reaching a text-mode read.
        try:
            print(_installed_hash(Path(args.hash_installed)))
        except (OSError, UnicodeDecodeError) as exc:
            print(f"error: cannot hash {args.hash_installed}: {exc}", file=sys.stderr)
            sys.exit(2)
        sys.exit(0)

    # --doctor, --list-diverged, --review-transfers, and the two --prune-* writers
    # are self-scoped modes that do not use the project name; every other mode
    # (init / --migrate / --upgrade) requires it.
    if (not args.doctor and not args.prune_stale and not args.prune_upgrade_leftovers
            and not args.list_diverged and not args.review_transfers and not args.name):
        parser.error("--name is required (omit it only for the read-only --doctor, "
                     "--list-diverged or --review-transfers diagnostics, or "
                     "--prune-stale / --prune-upgrade-leftovers)")

    _plugin_root = get_plugin_root()
    cfg = InitConfig(
        project_name=args.name or "planwise",
        project_root=Path(args.project_root).resolve() if args.project_root else Path.cwd(),
        plugin_root=_plugin_root,
        planwise_root=args.root,
        plans_dir=args.plans_dir,
        backlog_dir=args.backlog_dir,
        lessons_dir=args.lessons_dir,
        feedback_dir=args.feedback_dir,
        install_scope=args.scope,
        plan_tier=args.plan_tier,
        plugin_version=read_plugin_version(_plugin_root),
        token_saver=args.token_saver,
        feedback_drafts=args.feedback_drafts,
        feedback_enabled=args.feedback_enabled,
        no_calibrate=args.no_calibrate,
        allow_build_plan=args.allow_build_plan,
    )

    if args.prune_stale:
        sys.exit(_run_prune_stale(cfg))

    if args.prune_upgrade_leftovers:
        _classes = ({c.strip() for c in args.prune_classes.split(",") if c.strip()}
                    if args.prune_classes else None)
        sys.exit(_run_prune_upgrade_leftovers(cfg, _classes))

    if args.doctor:
        sys.exit(_run_doctor(cfg, verbose=args.verbose))

    if args.list_diverged:
        sys.exit(_run_list_diverged(cfg))

    if args.review_transfers:
        sys.exit(run_review_transfers(cfg, args.upgrade_pair))

    if args.upgrade:
        if args.migrate:
            print("Note: --migrate is redundant when --upgrade is used (upgrade internally calls migrate).", file=sys.stderr)
        answers = None
        if args.migration_answers:
            try:
                answers = load_answers(Path(args.migration_answers))
            except AnswersError as exc:
                print(f"Upgrade refused: {exc.reason} -- {exc.fix}", file=sys.stderr)
                sys.exit(2)
        sys.exit(_run_upgrade(cfg, expected_pair=expected_pair,
                              allow_downgrade=args.allow_downgrade,
                              backlog_reconcile=args.backlog_reconcile,
                              lessons_reconcile=args.lessons_reconcile,
                              answers=answers))

    if args.migrate:
        sys.exit(_run_migrate(cfg))

    # A linked worktree holds committed files only, so a project whose planwise folder is
    # uncommitted looks new there. Seed it from the main checkout instead of building a
    # second project. A handler's own init call names no folder the user chose, so any
    # planwise folder of the main checkout counts there, also one above the working directory.
    seed_root, seed_name = cfg.project_root, cfg.planwise_root
    if args.auto_from:
        seed_root = cfg.project_root if args.project_root else worktree_seed.nearest_project(cfg.project_root)
        seed_name = None
    try:
        seeded = worktree_seed.seed(seed_root, seed_name)
    except OSError as exc:
        print(f"error: the copy from the main checkout failed: {exc}", file=sys.stderr)
        sys.exit(1)
    if seeded:
        _finish_seeded_init(dataclasses.replace(cfg, project_root=seed_root), seeded, args.auto_from)
        sys.exit(0)
    # A handler calls init only when it found no config. A config that is there by now came from
    # another process that seeded the worktree, and a fresh init would build a second project.
    present = worktree_seed.present_folder(seed_root) if args.auto_from else None
    if present:
        _finish_seeded_init(dataclasses.replace(cfg, project_root=seed_root), [present], args.auto_from, by_another=True)
        sys.exit(0)

    # Aggregated across producers; surfaced in the Step 10 banner.
    skipped: list[SkippedArtifact] = []

    print(f"Initializing planwise for '{cfg.project_name}'...")
    print()

    # An existing install is moved into the current layout before any folder is created,
    # so init never leaves an empty twin beside the old folder. The plan-build folder is
    # created by create_directories below, so a state of "already present" prints nothing here.
    _print_layout_reports(
        _apply_layout_migration(cfg, cfg.project_root / cfg.planwise_root / "config.yaml",
                                create_plan_build=False),
        quiet_states=("already present",),
    )

    dirs = create_directories(cfg)
    if dirs:
        print("Directories created:")
        for d in dirs:
            print(f"  + {d}")
    else:
        print("Directories: already exist, skipped")
    print()

    _ensure_draft_gitignore(
        cfg,
        _configured_feedback_rel(cfg, cfg.project_root / cfg.planwise_root / "config.yaml"),
    )
    print()

    seeds = copy_seed_files(cfg)
    if seeds:
        print("Seed files installed:")
        for s in seeds:
            print(f"  + {s}")
    else:
        print("Seed files: already exist, skipped")
    print()

    result, config_rel = generate_config(cfg)
    if result == ConfigResult.CREATED:
        print(f"Configuration: + {config_rel}")
        print(_apply_init_feedback_answers(cfg, cfg.project_root / cfg.planwise_root / "config.yaml"))
    elif result == ConfigResult.SKIPPED_EXISTS:
        print("Configuration: already exists, skipped")
        if cfg.feedback_drafts is not None or cfg.feedback_enabled is not None:
            print("Feedback keys: answers not applied, because config.yaml already exists. "
                  "Run /planwise upgrade, or set feedback.drafts and feedback.enabled by hand.")
    else:
        print("Configuration: warning - template not found")
        skipped.append(SkippedArtifact(
            artifact=config_rel,
            reason="config.yaml.template not found in plugin",
            consumer="all handlers (config gate)",
            remediation="Re-install the planwise plugin or run /planwise init from a clean plugin checkout.",
        ))
    if result == ConfigResult.CREATED:
        probed = refresh_verified_cli_version(
            cfg.project_root / cfg.planwise_root / "config.yaml"
        )
        if probed:
            print(f"Verified CLI version: {probed} (probed via `claude --version`)")
        else:
            print("Verified CLI version: not probed (claude binary not resolvable) — "
                  "left at the uncalibrated sentinel; /planwise upgrade will retry.")
    print()

    # A plans index seeded in this run is re-rendered once config.yaml exists,
    # so its legend follows `plan_statuses:`.
    _plans_render_note = render_new_plans_index(cfg, seeds)
    if _plans_render_note:
        print(_plans_render_note)
        print()

    # Lessons scaffolding (index + companions + categorization file) via the
    # shared idempotent routine — the SAME entry point _run_upgrade()
    # backfills from. copy_seed_files() above already seeded the lessons
    # index and its two companions, so that sub-step is a no-op here; the
    # categorization banner below is unchanged.
    _lessons = bootstrap_lessons_artifacts(cfg)
    cat_result, cat_rel = _lessons.cat_result, _lessons.cat_rel
    if cat_result == ConfigResult.CREATED:
        print(f"Categorization: + {cat_rel}")
    elif cat_result == ConfigResult.CREATED_FROM_DEFAULT:
        print(f"Categorization: + {cat_rel} (rendered with default buckets — config.yaml `categorization:` block missing)")
        print("                  Add the block to customise buckets, or run --migrate to seed it from the template.")
    elif cat_result == ConfigResult.SKIPPED_EXISTS:
        print("Categorization: already exists, skipped")
    elif cat_result == ConfigResult.SKIPPED_NO_YAML:
        print("Categorization: skipped (PyYAML not installed)")
        skipped.append(SkippedArtifact(
            artifact=cat_rel,
            reason="PyYAML not installed (cannot read config.yaml from the script path)",
            consumer="/planwise lessons curate, /planwise lessons promote-batch",
            remediation=f"Install PyYAML into {sys.executable} (`{pyyaml_install_command(cfg.project_root)}`), or run /planwise init and let the handler's Step 5.1 fallback render the file via Read+Write.",
        ))
    else:  # SKIPPED_NO_TEMPLATE or SKIPPED_BAD_CONFIG
        print("Categorization: skipped (config.yaml unparseable or its categorization: block is invalid)")
        skipped.append(SkippedArtifact(
            artifact=cat_rel,
            reason="config.yaml could not be parsed, or its categorization: block failed validation (a bucket without an id, a duplicate id, or an unresolved default_bucket/decision_tree_order entry)",
            consumer="/planwise lessons curate, /planwise lessons promote-batch",
            remediation=f"Fix {cfg.planwise_root}/config.yaml (`generate_lessons_index.py --companion --check` names the offending entry), then re-run /planwise init or `python init_project.py --migrate`.",
        ))
    if _lessons.notes_result == ConfigResult.CREATED:
        print(f"Categorization notes: + {_lessons.notes_rel}")
    print()

    # Backlog-index retrofit: migrate a hand-authored backlog index (or
    # re-split an over-budget changelog on an already-generated one) via the
    # SAME idempotent routine _run_upgrade() calls on both of its exits. A
    # hand-authored index is only DETECTED here (defer_legacy): the rewrite,
    # and the row/frontmatter reconcile choice, belong to /planwise upgrade,
    # which accepts --backlog-reconcile. A first init has no item frontmatter
    # to disagree with, and plain init never applies a reconcile mode the
    # caller could not choose. The deferred state lands in the Skipped section.
    _backlog = migrate_backlog_if_legacy(cfg, "init", cfg.plugin_version, defer_legacy=True)
    _emit_backlog_migration_banner(_backlog)
    if _backlog.state == "error" and _backlog.index_path is None:
        pass  # config.yaml's own Skipped row above already reports this fault
    elif _backlog.state in {"deferred", "refused", "unrecognized", "backup_failed", "write_failed", "error"}:
        index_path = _backlog.index_path or (
            cfg.project_root / cfg.planwise_root / cfg.backlog_dir / "00-Index-Backlog.md")
        skipped.append(SkippedArtifact(
            artifact=str(index_path),
            reason=_backlog.detail,
            consumer="/planwise backlog, /planwise harvest, backlog-preflight, backlog-planner, backlog-author",
            remediation=_backlog.fix or "re-run /planwise upgrade",
        ))

    # Lessons-index retrofit: migrate a hand-authored lessons index (or
    # re-split an over-budget changelog on an already-generated one) via the
    # SAME idempotent routine _run_upgrade() calls on both of its exits,
    # immediately after the backlog retrofit above. Like the backlog, a
    # hand-authored index is only detected here (defer_legacy) and migrates
    # on /planwise upgrade. Runs after bootstrap_lessons_artifacts() above, so
    # the migrator meets the openers the bootstrap already seeded rather than
    # their absence.
    _lessons_mig = migrate_lessons_if_legacy(cfg, "init", cfg.plugin_version, defer_legacy=True)
    _emit_lessons_migration_banner(_lessons_mig)
    if _lessons_mig.state == "error" and _lessons_mig.index_path is None:
        pass  # config.yaml's own Skipped row above already reports this fault
    elif _lessons_mig.state in {"deferred", "refused", "unrecognized", "backup_failed", "write_failed", "error"}:
        _lessons_dir_rel, _lessons_name = config_loader.resolve_index_target(cfg, "lessons")
        index_path = _lessons_mig.index_path or (
            cfg.project_root / _lessons_dir_rel / _lessons_name)
        skipped.append(SkippedArtifact(
            artifact=str(index_path),
            reason=_lessons_mig.detail,
            consumer="/planwise lessons, /planwise run Step 4.2, /planwise doctor Stage 13",
            remediation=_lessons_mig.fix or "re-run /planwise upgrade",
        ))

    # Plans-index retrofit: detect a hand-authored plans index via the SAME
    # idempotent routine _run_upgrade() calls on both of its exits, right after
    # the lessons retrofit above. A hand-authored index is only detected here
    # (defer_legacy) and migrates on /planwise upgrade. A fresh seed is already
    # generator-shaped, so the routine stays silent on it.
    _plans_mig = migrate_plans_if_legacy(cfg, "init", cfg.plugin_version, defer_legacy=True)
    _emit_plans_migration_banner(_plans_mig)
    if _plans_mig.state == "error" and _plans_mig.index_path is None:
        pass  # config.yaml's own Skipped row above already reports this fault
    elif _plans_mig.state in {"deferred", "refused", "unrecognized", "backup_failed", "write_failed", "error"}:
        _plans_dir_rel, _plans_name = config_loader.resolve_index_target(cfg, "plans")
        index_path = _plans_mig.index_path or (
            cfg.project_root / _plans_dir_rel / _plans_name)
        skipped.append(SkippedArtifact(
            artifact=str(index_path),
            reason=_plans_mig.detail,
            consumer="/planwise list, /planwise doctor Stage 11",
            remediation=_plans_mig.fix or "re-run /planwise upgrade",
        ))

    rules = install_rules(cfg)
    if rules:
        print("Rules installed to .claude/rules/planwise/:")
        for r in rules:
            print(f"  + {r}")
        if cfg.install_scope == InstallScope.USER:
            from style_rules import STYLE_RULES, style_rule_dir

            if any(name in rules for name, _key in STYLE_RULES):
                print(f"Style rules installed to {style_rule_dir(cfg)}.")
    else:
        print("Rules: already exist, skipped")
    print()

    skipped += _configure_session_settings(cfg)

    # Manifest-driven post-checks: load manifests/artifacts.yaml and surface
    # every artifact whose config key is absent and whose missing_key_behavior
    # is `migrate_only` or `warn_loud`. The manifest is the source of truth —
    # this loop reports whatever the manifest declares, so new artifact rows
    # become loud without any further changes to main().
    manifest = load_artifact_manifest(cfg.plugin_root)
    config_path = cfg.project_root / cfg.planwise_root / "config.yaml"
    user_cfg: dict = {}
    config_parse_error: str | None = None
    if not HAS_YAML:
        # A config that cannot be read is not an empty config: set the same
        # sentinel the YAMLError branch sets so no check below reads `{}`.
        config_parse_error = f"PyYAML not installed — config not read by {sys.executable}"
    elif config_path.exists():
        try:
            loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                user_cfg = loaded
        except yaml.YAMLError as exc:
            # An unparseable config is NOT an empty one. Falling through with
            # `{}` makes every presence check below read its key as absent, so
            # the banner fills with "missing block — run --migrate" rows that
            # cannot succeed (migrate parses the same file) and bury the actual
            # fault. Record the parser message and report THAT instead.
            user_cfg = {}
            first_line = str(exc).strip().splitlines()
            config_parse_error = first_line[0] if first_line else exc.__class__.__name__

    migrate_remediation = (
        f"Run `python {cfg.plugin_root.as_posix()}/scripts/init_project.py "
        f"--name \"{cfg.project_name}\" --migrate` to merge the block from the template."
    )

    if config_parse_error is not None:
        skipped.append(SkippedArtifact(
            artifact=f"{cfg.planwise_root}/config.yaml",
            reason=(
                f"gap detection degraded: PyYAML is not importable by {sys.executable}; "
                f"reason: {manifest.get('degraded_reason', config_parse_error)}"
                if not HAS_YAML else
                f"the file does not parse as YAML ({config_parse_error}) — key-presence "
                f"and version checks are suppressed because they cannot be trusted"
            ),
            consumer="every planwise handler — all of them load this file",
            remediation=(
                f"install PyYAML into {sys.executable}: {pyyaml_install_command(cfg.project_root)}; "
                f"then re-run /planwise init" if not HAS_YAML else
                f"Run `python {cfg.plugin_root.as_posix()}/scripts/init_project.py "
                f"--name \"{cfg.project_name}\" --doctor` to locate the fault (it names "
                f"the offending key when the cause is a recognised one), fix the reported "
                f"line, then re-run this command."
            ),
        ))

    # Both checks below are presence/comparison tests against the parsed config,
    # so neither means anything when the parse failed — skip them rather than
    # emit rows the user cannot act on.
    manifest_artifacts = [] if config_parse_error is not None else manifest.get("artifacts", [])

    for entry in manifest_artifacts:
        if not isinstance(entry, dict):
            continue
        behavior = entry.get("missing_key_behavior")
        if behavior not in {"migrate_only", "warn_loud"}:
            continue
        config_keys = entry.get("config_keys") or []
        if not config_keys:
            continue

        # An artifact is "missing its config" when any required top-level key
        # (the prefix before any `.`) is absent from the user's config.
        missing_top_keys = []
        for key_path in config_keys:
            if not isinstance(key_path, str):
                continue
            top_key = key_path.split(".", 1)[0]
            if top_key not in user_cfg and top_key not in missing_top_keys:
                missing_top_keys.append(top_key)

        if not missing_top_keys:
            continue

        consumers = entry.get("consumers") or []
        if isinstance(consumers, list):
            consumer_str = ", ".join(str(c) for c in consumers) or "downstream skills using this key"
        else:
            consumer_str = str(consumers)

        for top_key in missing_top_keys:
            artifact_label = entry.get("on_disk") or entry.get("id") or top_key
            artifact_label = (
                str(artifact_label)
                .replace("{planwise_root}", cfg.planwise_root)
                .replace("{plans_dir}", cfg.plans_dir)
                .replace("{backlog_dir}", cfg.backlog_dir)
                .replace("{lessons_dir}", cfg.lessons_dir)
                .replace("{settings_file}", str(get_settings_path(cfg)))
            )
            # If on_disk doesn't already mention the key, append it for clarity.
            if f"key: {top_key}" not in artifact_label:
                artifact_label = f"{cfg.planwise_root}/config.yaml (key: {top_key})"
            skipped.append(SkippedArtifact(
                artifact=str(artifact_label),
                reason=f"config.yaml has no `{top_key}:` block — likely a config that predates this key",
                consumer=consumer_str,
                remediation=migrate_remediation if behavior == "migrate_only" else
                            f"Add the `{top_key}:` block to {cfg.planwise_root}/config.yaml and re-run /planwise init.",
            ))

    # Plugin version drift detection — surfaces a SKIPPED row directing the
    # user at /planwise upgrade if their pinned plugin_version is older than
    # the currently-installed plugin. Independent of the manifest loop above
    # because the check is comparative (pinned vs. shipped), not a presence
    # check on a config key.
    pinned_version = str(user_cfg.get("plugin_version", "0.0.0"))
    if config_parse_error is None and pinned_version != cfg.plugin_version:
        skipped.append(SkippedArtifact(
            artifact=f"{cfg.planwise_root}/config.yaml (key: plugin_version)",
            reason=(
                f"pinned plugin_version `{pinned_version}` is older than the installed plugin "
                f"`{cfg.plugin_version}` — installed rules may be stale"
            ),
            consumer="all handlers (rule and agent freshness)",
            remediation=(
                f"Run `python {cfg.plugin_root.as_posix()}/scripts/init_project.py "
                f"--name \"{cfg.project_name}\" --upgrade` (or `/planwise upgrade`) to refresh artifacts."
            ),
        ))

    # The Skipped section prints in subroutine mode too: it is the only place a
    # deferred or refused migration names its remediation, and the calling
    # handler would otherwise resume with a legacy index and no fix line.
    _print_skipped_banner(skipped)
    if args.auto_from:
        print(f"Init complete — resuming /planwise {args.auto_from}…")
    else:
        print("Done!")


if __name__ == "__main__":
    main()

