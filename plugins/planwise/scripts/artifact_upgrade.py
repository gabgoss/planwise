"""Artifact refresh + plugin-version upgrade orchestration.

Owns the `--upgrade` writer: refreshing shipped-tracked artifacts whose
upgrade_behavior is `refresh_or_sidecar`, repointing/committing the plugin
version pin, and driving the one-shot de-scope migration (rule_descope_migration)
as the final step of an upgrade pass.
"""

import os
import re
import sys
from pathlib import Path

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

try:
    import config_loader
except ImportError as exc:
    raise ImportError(
        "config_loader is required for artifact_upgrade's drafts-folder rule; "
        "the scripts/ directory appears to be partially installed"
    ) from exc

try:
    from atomic_replace import replace_retrying
except ImportError as exc:
    raise ImportError(
        "atomic_replace is required for artifact_upgrade's verdict-cache retire step; "
        "the scripts/ directory appears to be partially installed"
    ) from exc

try:
    from constants import OLD_BUILD_DEFAULT_PLACEHOLDER
except ImportError as exc:
    raise ImportError(
        "constants is required for artifact_upgrade's placeholder-retire step; "
        "the scripts/ directory appears to be partially installed"
    ) from exc

try:
    from config_gen import (
        InitConfig,
        _apply_feedback_keys,
        _flip_token_saver_on,
        backfill_lesson_statuses,
        backfill_project_dirs,
        drafts_key_state,
        get_upgrade_config,
        migrate_config,
        refresh_verified_cli_version,
        write_config_checked,
    )
except ImportError:
    raise ImportError(
        "config_gen is required for artifact_upgrade's config-write/migrate "
        "helpers; the scripts/ directory appears to be partially installed"
    )

try:
    from upgrade_io import (
        _append_disposition_log,
        _load_raw_config,
        _load_verdict_override,
        _load_verdicts_cache,
        _transfer_customization,
        _write_backup_preimage,
        relocate_preserved_agent_mirrors,
        verdicts_cache_path,
    )
except ImportError:
    raise ImportError(
        "upgrade_io is required for artifact_upgrade's backup/disposition/"
        "transfer primitives; the scripts/ directory appears to be partially "
        "installed"
    )

try:
    from recovery_surfaces import (
        INDEX_BANNER_TEXT,
        INDEX_SURFACE_SUFFIX,
        REFRESH_SURFACE_NOTE,
        classify_backup_pair,
    )
except ImportError:
    raise ImportError(
        "recovery_surfaces is required for artifact_upgrade's backup "
        "classification; the scripts/ directory appears to be partially "
        "installed"
    )

try:
    from rule_divergence import (
        _HISTORY_VERDICT_SOURCE,
        _classify_diverged,
        _extract_paths_value,
        _verdict_not_analyzed,
        is_subset,
        normalize_rule_for_diff,
    )
except ImportError:
    raise ImportError(
        "rule_divergence is required for artifact_upgrade's structural-verdict "
        "classification; the scripts/ directory appears to be partially "
        "installed"
    )

try:
    from lessons_bootstrap import (
        _emit_lessons_bootstrap_banner,
        bootstrap_lessons_artifacts,
    )
except ImportError:
    raise ImportError(
        "lessons_bootstrap is required for artifact_upgrade's post-refresh "
        "lessons-scaffolding backfill; the scripts/ directory appears to be "
        "partially installed"
    )

try:
    from backlog_migration import (
        _emit_backlog_migration_banner,
        migrate_backlog_if_legacy,
    )
except ImportError:
    raise ImportError(
        "backlog_migration is required for artifact_upgrade's post-refresh "
        "backlog-index retrofit; the scripts/ directory appears to be "
        "partially installed"
    )

try:
    from migrate_backlog_items import (
        _emit_backlog_items_banner,
        migrate_backlog_items,
    )
except ImportError:
    raise ImportError(
        "migrate_backlog_items is required for artifact_upgrade's backlog item "
        "shape repair; the scripts/ directory appears to be partially installed"
    )

try:
    from lessons_migration import (
        _emit_lessons_migration_banner,
        migrate_lessons_if_legacy,
    )
except ImportError:
    raise ImportError(
        "lessons_migration is required for artifact_upgrade's post-refresh "
        "lessons-index retrofit; the scripts/ directory appears to be "
        "partially installed"
    )

try:
    from plans_migration import (
        _emit_plans_migration_banner,
        migrate_plans_if_legacy,
    )
except ImportError:
    raise ImportError(
        "plans_migration is required for artifact_upgrade's plans-index "
        "retrofit; the scripts/ directory appears to be partially installed"
    )

try:
    from rule_registry import (
        INSTALLED_RULES,
        resolve_rule_paths_value,
        update_frontmatter,
    )
except ImportError as exc:
    raise ImportError(
        "rule_registry is required for artifact_upgrade's INSTALLED_RULES table "
        "and its rule-write helpers; the scripts/ directory appears to be "
        "partially installed"
    ) from exc

try:
    from rule_descope_migration import descoped_force_set, migrate_installed_rules
except ImportError as exc:
    raise ImportError(
        "rule_descope_migration is required for artifact_upgrade's post-refresh "
        "de-scope migration step; the scripts/ directory appears to be "
        "partially installed"
    ) from exc

try:
    from doctor_sweeps import lint_rule_overscope, sweep_orphaned_agent_mirrors
    from upgrade_mirror_report import emit_mirror_sweep, emit_overscope_advisory
except ImportError as exc:
    raise ImportError(
        "doctor_sweeps is required for artifact_upgrade's post-upgrade overscope "
        "advisory; the scripts/ directory appears to be partially installed"
    ) from exc


def load_artifact_manifest(plugin_root: Path) -> dict:
    """Load manifests/artifacts.yaml from the plugin root.

    The manifest enumerates every artifact the init script produces, the
    config keys it depends on, and the behaviour to take when a key is
    missing. Returns an empty schema if the file or PyYAML is absent so the
    script remains usable in degraded environments — the runtime fallback
    constants (DEFAULT_CATEGORIZATION, MIGRATABLE_TOP_LEVEL_KEYS) carry the
    same defaults the manifest documents.
    """
    if not HAS_YAML:
        return {"artifacts": [], "degraded_reason": (
            f"PyYAML is not importable by {sys.executable}; the artifact manifest could not be read")}
    manifest_path = plugin_root / "manifests" / "artifacts.yaml"
    try:
        text = manifest_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"artifacts": []}
    try:
        loaded = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return {"artifacts": []}
    if not isinstance(loaded, dict):
        return {"artifacts": []}
    return loaded


def _resolve_diverged_rule(
    cfg, from_version, to_version, filename, dst, shipped_raw, installed_raw,
    render, verdicts, conflict_dir, relocate_enabled, write_sidecar,
    refreshed, refreshed_subsets, transferred,
) -> None:
    """Dispose of one rule whose installed body differs from the shipped body.

    `render(shipped_raw, installed_raw)` returns the text written on adoption.
    The lists and `write_sidecar` are the caller's result holders; the
    dispositions are the ones `upgrade_artifacts` documents.
    """
    verdict = _classify_diverged(
        normalize_rule_for_diff(installed_raw),
        normalize_rule_for_diff(shipped_raw),
        override=_load_verdict_override(verdicts, filename, installed_raw, dst),
    )
    sidecar_dst = (
        conflict_dir / ".claude" / "rules" / "planwise" / f"{filename}.new")
    if is_subset(verdict) and not (getattr(verdict, "notes", "") or ""):
        # Stale subset — adopt shipped in place, preserve the project
        # paths:. Non-empty notes = the matcher tolerated installed-only
        # content (sub-noise-floor fragments) — that flips to the
        # customization-bearing branch below: an overwrite must not
        # destroy a short customization without moving it first.
        # Failed backup = no destructive write.
        if not _write_backup_preimage(cfg, from_version, to_version, dst):
            write_sidecar(dst, sidecar_dst, shipped_raw)
        else:
            dst.write_text(render(shipped_raw, installed_raw), encoding="utf-8")
            # A body that matched an earlier shipped body (verdict source
            # shipped-history) is no structural subset, so the reason names
            # the history match instead of a stale subset.
            if getattr(verdict, "source", "") == _HISTORY_VERDICT_SOURCE:
                adopt_reason = ("installed rule body matched an earlier shipped "
                                "body (rule-history manifest)")
            else:
                adopt_reason = ("installed rule body was a stale subset of the "
                                "grown shipped body")
            _append_disposition_log(
                cfg, from_version, to_version, dst, "auto-adopted shipped",
                adopt_reason)
            refreshed.append(str(dst))
            refreshed_subsets.append(str(dst))     # banner sub-count
            if sidecar_dst.exists():
                # A prior interrupted run flagged this file — the adoption
                # resolves that conflict; drop the obsoleted sidecar so a
                # stale INDEX row cannot invite merging outdated content back.
                sidecar_dst.unlink()
    elif _verdict_not_analyzed(verdict):
        # Degraded stand-in — the file was never analyzed, so the
        # automated transfer-then-adopt has no verdict evidence to
        # act on. Preserve in place + shipped sidecar (always safe).
        write_sidecar(dst, sidecar_dst, shipped_raw)
    elif not relocate_enabled:
        # customization_handoff is report/report+issue — conservative
        # mode: never auto-transfer or adopt over a customization-
        # bearing verdict. Preserve in place + shipped sidecar.
        write_sidecar(dst, sidecar_dst, shipped_raw)
    else:
        # HAS_UNIQUE or noise-flagged subset — customization-bearing.
        # Ordering: transfer + verify -> pre-image backup (abort on
        # failure) -> adoption write -> ONLY on success the
        # DISPOSITIONS row + transferred bookkeeping. A failed
        # transfer or backup must never destroy the only copy; a
        # failed adoption write must never leave a false log row.
        transfer_path = _transfer_customization(
            cfg, filename, "rule", installed_raw, verdict,
            from_version, to_version,
        )
        if transfer_path is None or not _write_backup_preimage(
                cfg, from_version, to_version, dst):
            write_sidecar(dst, sidecar_dst, shipped_raw)
        else:
            try:
                dst.write_text(render(shipped_raw, installed_raw), encoding="utf-8")
            except OSError as exc:
                print(
                    f"  Warning: could not adopt shipped at {dst}: {exc}; "
                    f"preserved in place (customization already transferred "
                    f"to {transfer_path})",
                    file=sys.stderr,
                )
                write_sidecar(dst, sidecar_dst, shipped_raw)
            else:
                _append_disposition_log(
                    cfg, from_version, to_version, dst,
                    "adopted shipped (customization transferred)",
                    f"customization transferred to {transfer_path}")
                refreshed.append(str(dst))
                transferred.append((str(dst), str(transfer_path)))
                if sidecar_dst.exists():
                    sidecar_dst.unlink()


def upgrade_artifacts(
    cfg: "InitConfig",
    manifest: dict,
    from_version: str,
    to_version: str,
    *,
    verdicts: "dict | None" = None,
) -> tuple[list[str], list[str], list[tuple[str, str]], list[str], list[str], list[tuple[str, str]]]:
    """Refresh artifacts whose upgrade_behavior is `refresh_or_sidecar`.

    `verdicts` is the already-loaded verdicts.json cache. A caller that also feeds the
    de-scope migration loads it once and passes it here; the default `None` loads it here.

    Returns a 6-tuple:
      refreshed: list of destination paths overwritten cleanly (includes every
        `transferred` entry below — its customization was moved out first)
      unchanged: list of destination paths whose installed body already matched the shipped body
      conflicts: list of (destination_path, sidecar_path) tuples — installed body diverged
        and was not adopted: the customization transfer-first write FAILED, the verdict was
        the degraded not-analyzed stand-in (structural_compare unavailable — no evidence to
        adopt on), a pre-image backup could not be written (failed backup = no destructive
        write), the adoption write itself failed after a verified transfer, or
        `upgrade.customization_handoff` is `report`/`report+issue` (conservative mode: a
        customization-bearing file is preserved in place, never auto-transferred). The file
        is left untouched and a shipped sidecar written for manual merge
      untracked: list of destination paths found in the install dirs but NOT in the manifest allowlist
      refreshed_subsets: subset of `refreshed` whose entries were auto-adopted because the
        installed body was a stale SUBSET of the (grown) shipped body (rules: any confidence;
        agents: exact/contained, or reorg-confidence via the frontmatter-preservation guard),
        or (rules) matched an earlier shipped body in the rule-history manifest —
        surfaced separately so the caller can print a "N were stale subsets or earlier shipped
        bodies, auto-adopted shipped" banner sub-line
      transferred: list of (destination_path, transfer_path) tuples — a customization-bearing
        verdict (HAS_UNIQUE or notes-flagged subset) whose content was VERIFIED-written to
        `transfer_path` (a dormant preservation file under
        `{planwise_root}/upgrade-transfers/{from}-to-{to}/`) before shipped was adopted at
        destination_path; see `_transfer_customization()`

    Config gate (`upgrade.customization_handoff`, read via `get_upgrade_config()`):
    `report+relocate` (the shipped template default) enables the automated
    transfer-then-adopt path below; `report` (the absent-key fallback) and
    `report+issue` (whose extra meaning — gh-issue routing — is handler-side only)
    are conservative for disposition purposes: customization-bearing files are
    preserved in place + sidecar'd, with NO transfer and NO adoption.

    Destructive gates: rules refresh on `is_subset` with empty verdict notes (the project
    paths: line is re-applied via update_frontmatter). Agents are overwritten whole-file:
    they auto-adopt on `is_safe_to_remove` (exact/contained, no notes) unchanged, OR on a
    pure reorg-confidence subset (no notes) via the frontmatter-preservation guard —
    detect-don't-guess: the guard splices a customized single-line model:/tools:/maxTurns:
    pin into shipped's frontmatter, and returns None (routing the file to the
    customization-bearing path instead) for ANY frontmatter delta it cannot provably
    preserve (non-guarded keys, block-style values, BOM'd/unparseable frontmatter). Any
    OTHER divergence (HAS_UNIQUE, or any confidence level whose notes flag tolerated
    installed-only content) is customization-bearing: under `report+relocate`,
    `_transfer_customization()` moves the content to the upgrade-transfers/ preservation
    file, verifies the write, and ONLY THEN adopts shipped in place. Carve-outs fall back
    to the conservative preserve + sidecar branch: a FAILED transfer (never adopt/remove
    without a verified transfer), the degraded not-analyzed stand-in verdict
    (`_verdict_not_analyzed()` — analysis never ran, so there is nothing to adopt on), a
    failed pre-image backup, and a failed adoption write.

    Destructive-write ordering at every adoption site: pre-image backup FIRST
    (`_write_backup_preimage()`; failure aborts the adoption), THEN the adoption write,
    and ONLY on its success the DISPOSITIONS.md row (`_append_disposition_log()`) and
    result bookkeeping — a failed write can never leave a false log row. An adoption
    removes the sidecar it obsoletes. A per-file OSError is contained (stderr warning,
    file left untouched) — the loops always complete.
    """
    refreshed: list[str] = []
    unchanged: list[str] = []
    conflicts: list[tuple[str, str]] = []
    untracked: list[str] = []
    refreshed_subsets: list[str] = []
    transferred: list[tuple[str, str]] = []

    conflict_dir = (
        cfg.project_root / cfg.planwise_root / "upgrade-conflicts"
        / f"{from_version}-to-{to_version}"
    )

    # verdicts.json (if the interactive fan-out produced one) supersedes the
    # inline primitive per-file — loaded once, looked up per diverged file.
    if verdicts is None:
        verdicts = _load_verdicts_cache(cfg, from_version, to_version)

    # `upgrade.customization_handoff` gates the automated transfer-then-adopt
    # path. Only the explicit `report+relocate` value (the shipped template
    # default) enables it; `report` (also the absent-key fallback) and
    # `report+issue` (extra gh-issue meaning is handler-side) stay
    # conservative: preserve in place + sidecar, no transfer, no adoption.
    handoff = get_upgrade_config(_load_raw_config(cfg))["customization_handoff"]
    relocate_enabled = handoff == "report+relocate"

    def _write_conflict_sidecar(dst: Path, sidecar_dst: Path, shipped_raw: str) -> None:
        sidecar_dst.parent.mkdir(parents=True, exist_ok=True)
        sidecar_dst.write_text(shipped_raw, encoding="utf-8")
        conflicts.append((str(dst), str(sidecar_dst)))

    # --- planwise_rules ---
    refs_dir = cfg.plugin_root / "references"
    rules_dst_dir = cfg.project_root / ".claude" / "rules" / "planwise"

    for filename, paths_template in INSTALLED_RULES:
        src = refs_dir / filename
        dst = rules_dst_dir / filename
        try:
            # utf-8-sig: a leading BOM must not defeat the frontmatter-anchored
            # comparison/guard helpers (see the comparator's non-substantive
            # framing rules — BOM is never a customization).
            shipped_raw = src.read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            print(f"  Warning: shipped reference not found: {src}", file=sys.stderr)
            continue

        try:
            installed_raw = dst.read_text(encoding="utf-8-sig") if dst.exists() else None

            if installed_raw is None:
                # Fresh install — write via update_frontmatter() to set paths:.
                paths_value = resolve_rule_paths_value(cfg, paths_template)
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(update_frontmatter(shipped_raw, paths_value), encoding="utf-8")
                refreshed.append(str(dst))
            elif normalize_rule_for_diff(shipped_raw) == normalize_rule_for_diff(installed_raw):
                # Bodies match after stripping per-project paths: — no rewrite needed.
                unchanged.append(str(dst))  # FAST PATH — primitive NOT called
            else:
                _resolve_diverged_rule(
                    cfg, from_version, to_version, filename, dst, shipped_raw, installed_raw,
                    lambda s, i, t=paths_template: update_frontmatter(
                        s, _extract_paths_value(i) or resolve_rule_paths_value(cfg, t)),
                    verdicts, conflict_dir, relocate_enabled, _write_conflict_sidecar,
                    refreshed, refreshed_subsets, transferred)
        except OSError as exc:
            # Per-file containment: a read-only/locked file must not abort the
            # whole refresh mid-loop with earlier dispositions unreported.
            print(
                f"  Warning: could not upgrade {dst}: {exc}; installed file left untouched",
                file=sys.stderr,
            )

    # --- style rules: an edited managed copy takes the same dispositions ---
    import style_rules  # lazy: style_rules is a leaf that must not load at import time
    for filename, _key in style_rules.enabled_style_rules(cfg):
        dst = style_rules.installed_path(cfg, filename)
        try:
            if style_rules.other_managed_path(cfg, filename).is_file() or not dst.is_file() or dst.is_symlink():
                continue
            shipped_raw = style_rules.shipped_path(cfg, filename).read_text(encoding="utf-8-sig")
            installed_raw = dst.read_text(encoding="utf-8-sig")
            if normalize_rule_for_diff(shipped_raw) != normalize_rule_for_diff(installed_raw):
                _resolve_diverged_rule(
                    cfg, from_version, to_version, filename, dst, shipped_raw, installed_raw,
                    lambda s, i: update_frontmatter(s, p) if (p := _extract_paths_value(i)) else s,
                    verdicts, conflict_dir, relocate_enabled,
                    _write_conflict_sidecar, refreshed, refreshed_subsets, transferred)
        except (OSError, ValueError) as exc:
            print(f"  Warning: could not upgrade {dst}: {exc}; installed file left untouched",
                  file=sys.stderr)

    # --- Untracked detection ---
    # Both style filenames are allowed whatever their keys read: an edited copy
    # kept under an `off` key must not be reported as untracked.
    rule_allowlist = {r[0] for r in INSTALLED_RULES} | {n for n, _key in style_rules.STYLE_RULES}

    for md_file in rules_dst_dir.glob("*.md"):
        if md_file.name not in rule_allowlist:
            untracked.append(str(md_file))

    # --- Conflict INDEX.md ---
    if conflicts:
        index_path = conflict_dir / "INDEX.md"
        lines = [
            f"# Plugin upgrade conflicts: {from_version} -> {to_version}",
            "",
            "| # | Installed file | Sidecar | Notes |",
            "|---|---------------|---------|-------|",
        ]
        for i, (dst_path, sidecar_path) in enumerate(conflicts, start=1):
            lines.append(f"| {i} | {dst_path} | {sidecar_path} | (diff and merge manually) |")
        index_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif conflict_dir.exists():
        # No conflicts this run: if a prior interrupted run's sidecars were all
        # resolved (adopted or hand-merged+deleted), retire the stale INDEX so it
        # cannot instruct merging content the adoption already superseded.
        index_path = conflict_dir / "INDEX.md"
        if index_path.exists() and not any(conflict_dir.rglob("*.new")):
            index_path.unlink()

    return refreshed, unchanged, conflicts, untracked, refreshed_subsets, transferred


def _repoint_plugin_root(config_path: Path, new_root: Path) -> None:
    """Update the plugin_root: line in config.yaml in-place, preserving formatting.

    Same shape as _bump_plugin_version(): a line-level edit over a PyYAML
    round-trip so the user's comment layout survives, falling back to
    appending the key as text when it is absent (never a whole-file re-emit,
    which would drop every interior comment and reflow every inline flow
    value). Routes through the parse-checked writer, so a bad edit is rolled
    back instead of bricking the config.

    `new_root` is rendered POSIX-style (forward slashes), matching
    generate_config()'s `{plugin-root}` substitution — the value this writes
    is styled identically to what a fresh init would have written.

    Standalone helper for a repoint with no accompanying version change (see
    the "already up to date" branch of _run_upgrade()). The version-bump
    commit point uses _commit_upgrade_pin() instead, which repoints AND bumps
    in a single write so the pair can never land half-committed.
    """
    text = config_path.read_text(encoding="utf-8")
    posix_root = str(new_root).replace("\\", "/")
    pattern = re.compile(r'^(\s*plugin_root:\s*)("[^"]*"|\S+)\s*$', re.MULTILINE)
    if pattern.search(text):
        new_text = pattern.sub(rf'\1"{posix_root}"', text)
        write_config_checked(config_path, new_text)
        return
    # Fallback — append the key as text after the existing top-level set.
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        # RuntimeError, not TypeError: kept consistent with config_gen's sibling
        # guards, which callers up the stack catch as RuntimeError specifically.
        raise RuntimeError(  # noqa: TRY004
            f"{config_path} is not a YAML mapping — cannot repoint plugin_root."
        )
    write_config_checked(
        config_path,
        text.rstrip("\n") + f'\n\nplugin_root: "{posix_root}"\n',
    )


def _commit_upgrade_pin(config_path: Path, new_version: str, new_root: Path) -> None:
    """Atomically pin BOTH plugin_version and plugin_root — the upgrade commit
    point — in a single parse-checked write, so the pair can never disagree.

    A prior version of this commit point bumped plugin_version alone, leaving
    plugin_root aimed at whatever cache directory the PREVIOUS version lived
    in. migrate_config() cannot repair that after the fact — it is purely
    additive and never touches a key that is already present — so every
    handler that resolves scripts through config's plugin_root would keep
    running the superseded version's scripts silently, and a handler that
    trusts plugin_root to locate .claude-plugin/plugin.json for drift
    detection would deadlock on "already up to date" forever (until the
    superseded cache directory is reaped, at which point plugin_root simply
    dangles instead).

    Both edits are applied to ONE in-memory text buffer, then written through
    write_config_checked() exactly ONCE. That single write is what makes this
    atomic: two separate write_config_checked() calls could leave the pair
    half-committed if the second call's parse check failed after the first
    had already landed on disk — precisely the drift this function exists to
    close. On failure the whole buffer is rolled back, so neither key changes.
    """
    text = config_path.read_text(encoding="utf-8")
    posix_root = str(new_root).replace("\\", "/")

    version_pattern = re.compile(r'^(\s*plugin_version:\s*)("[^"]*"|\S+)\s*$', re.MULTILINE)
    if version_pattern.search(text):
        text = version_pattern.sub(rf'\1"{new_version}"', text)
    else:
        text = text.rstrip("\n") + f'\n\nplugin_version: "{new_version}"\n'

    root_pattern = re.compile(r'^(\s*plugin_root:\s*)("[^"]*"|\S+)\s*$', re.MULTILINE)
    if root_pattern.search(text):
        text = root_pattern.sub(rf'\1"{posix_root}"', text)
    else:
        text = text.rstrip("\n") + f'\n\nplugin_root: "{posix_root}"\n'

    write_config_checked(config_path, text)


def _same_path(a: "str | Path", b: "str | Path") -> bool:
    """Case/separator-normalized path equality (Windows-safe comparison).

    Used to decide whether a configured plugin_root already matches the live
    plugin root without needing a write — a plain string/Path `==` would
    false-flag on a case-insensitive filesystem or on a `\\` vs `/` styling
    difference between a hand-edited value and the POSIX form this module
    writes.
    """
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def _version_tuple(version: str) -> "tuple[int, ...] | None":
    """Return a dotted version string as a tuple of ints, or None when it is
    not purely numeric per component.

    Used to compare a config's pinned `plugin_version` against the executing
    plugin's own version by DIRECTION, not merely for inequality. The
    comparison must be per-component and numeric: compared as strings,
    `"1.0.10" < "1.0.9"` is True, so a lexical test would read a genuine
    upgrade as a downgrade on the tenth patch release of any minor line.

    Component count varies in the wild (`0.0.0` is the never-pinned sentinel,
    and a hotfix ships as a four-component `1.0.5.1`), so callers compare the
    tuples after zero-padding the shorter one — `(1, 0, 5)` and `(1, 0, 5, 1)`
    must not compare equal, and the four-component form must sort ABOVE the
    three-component one.

    Returns None for a component that is not a plain non-negative integer (a
    pre-release suffix, a git describe string, an empty component). A caller
    that gets None cannot establish a direction and MUST NOT refuse on that
    basis: an unparseable version is an unknown direction, never a proven
    backwards one.
    """
    parts = str(version).split(".")
    if not parts or any(not p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def _compare_versions(pinned: str, target: str) -> "int | None":
    """Return -1 / 0 / 1 for pinned <, ==, > target, or None when either
    version is not numerically comparable.

    Zero-pads the shorter tuple so component counts may differ.
    """
    a, b = _version_tuple(pinned), _version_tuple(target)
    if a is None or b is None:
        return None
    width = max(len(a), len(b))
    a += (0,) * (width - len(a))
    b += (0,) * (width - len(b))
    return (a > b) - (a < b)


# Recovery-artifact disposition classes — see _scan_recovery_artifacts() /
# _emit_recovery_artifacts_banner() below. Pre-change backups and the consumed
# verdict cache had no stated end-of-life before; this taxonomy is it.
RECOVERY_ARTIFACT_CLASSES: dict[str, str] = {
    "action-required": "unresolved conflict sidecars",
    "review-then-discard": "transferred customizations awaiting re-homing",
    "safe-to-discard": "pre-change backups, once you are satisfied with the upgrade",
    "inert": "a consumed or unconsumable verdict cache",
}


def _scan_recovery_artifacts(cfg: "InitConfig") -> list[tuple[str, int, str]]:
    """Scan every on-disk recovery-artifact surface across every upgrade pair
    found — the current pair AND any prior pairs left over from earlier
    upgrades, since these leftovers accumulate per upgrade COUNT, not
    version distance, and nothing has swept them before now.

    Returns one (path, count, disposition_class) entry per surface that
    actually has content; a surface with zero matches is omitted entirely.
    Report-what-exists: pre-change backups fire on every overwrite, but
    transfers only fire on a genuine-customization verdict and conflict
    sidecars only on an unresolved divergence, so a typical run populates a
    subset — never assume all surfaces exist.
    """
    root = cfg.project_root / cfg.planwise_root
    surfaces: list[tuple[str, int, str]] = []

    backups_root = root / "upgrade-backups"
    backup_count = index_count = 0
    for pair_dir in backups_root.glob("*-to-*"):
        if pair_dir.is_dir():
            groups = classify_backup_pair(pair_dir)
            backup_count += len(groups["refresh"])
            index_count += len(groups["index"] + groups["held"])
    if backup_count:
        surfaces.append((f"{backups_root}/*/{REFRESH_SURFACE_NOTE}", backup_count, "safe-to-discard"))
    if index_count:
        surfaces.append(
            (f"{backups_root}/*{INDEX_SURFACE_SUFFIX}", index_count, "review-then-discard")
        )

    transfers_root = root / "upgrade-transfers"
    transfer_count = sum(
        1
        for pair_dir in transfers_root.glob("*-to-*")
        if pair_dir.is_dir()
        for f in pair_dir.rglob("*")
        if f.is_file()
    )
    if transfer_count:
        surfaces.append((f"{transfers_root}/*/", transfer_count, "review-then-discard"))

    # upgrade-conflicts/{pair}/ carries THREE distinct artifact kinds that
    # do not share a disposition class: unresolved sidecars (action-
    # required), a dormant issue-body draft subfolder (also action-required
    # — an unfiled draft still needs the user's review), and the retired
    # verdict cache (inert) — each reported as its own surface line rather
    # than one rolled-up "conflicts" count that could not carry one class.
    # A live verdicts.json also counts as inert here: this banner runs after
    # the upgrade's cache retirement step, so a cache still on disk is one
    # no later run can consume.
    conflicts_root = root / "upgrade-conflicts"
    sidecar_count = 0
    issue_draft_count = 0
    consumed_cache_count = 0
    live_cache_count = 0
    for pair_dir in conflicts_root.glob("*-to-*"):
        if not pair_dir.is_dir():
            continue
        sidecar_count += sum(1 for f in pair_dir.rglob("*.new") if f.is_file())
        issue_drafts_dir = pair_dir / "issue-drafts"
        if issue_drafts_dir.is_dir():
            issue_draft_count += sum(1 for f in issue_drafts_dir.rglob("*") if f.is_file())
        if (pair_dir / "verdicts.json.consumed").exists():
            consumed_cache_count += 1
        if (pair_dir / "verdicts.json").is_file():
            live_cache_count += 1

    if sidecar_count:
        surfaces.append((f"{conflicts_root}/*/", sidecar_count, "action-required"))
    if issue_draft_count:
        surfaces.append(
            (f"{conflicts_root}/*/issue-drafts/", issue_draft_count, "action-required")
        )
    if consumed_cache_count:
        surfaces.append(
            (f"{conflicts_root}/*/verdicts.json.consumed", consumed_cache_count, "inert")
        )
    if live_cache_count:
        surfaces.append(
            (f"{conflicts_root}/*/verdicts.json", live_cache_count, "inert")
        )

    return surfaces


def _emit_recovery_artifacts_banner(surfaces: list[tuple[str, int, str]]) -> None:
    """Print the `Recovery artifacts:` banner: report-what-exists, one line
    per surface with its count and disposition class, so leftovers that
    scale with upgrade COUNT never go unreported (see
    RECOVERY_ARTIFACT_CLASSES for what each class means and when it is safe
    to act).

    A populated banner closes with one reassurance line. The classes above
    say what each surface IS and when it is safe to act, but a user reading
    an unfamiliar directory list still has to rule out the worse
    possibility — that one of these is load-bearing and deleting it breaks
    the install. Nothing here is: the transfer documents live outside
    `.claude/rules/` by construction, and every other surface is a copy or a
    spent cache. Saying so once, in the banner, is what lets the whole
    question be answered without opening the handler.
    """
    print("Recovery artifacts:")
    if not surfaces:
        print("  None found.")
        print()
        return
    for path, count, klass in surfaces:
        if path.endswith(INDEX_SURFACE_SUFFIX):
            print(f"  {path} ({count} pre-image(s)) — {klass}: {INDEX_BANNER_TEXT}")
        else:
            print(f"  {path} ({count} file(s)) — {klass}: {RECOVERY_ARTIFACT_CLASSES[klass]}")
    print(
        "  Nothing above is loaded as a rule or needed for planwise to run — "
        "keeping or deleting is housekeeping only."
    )
    print()


def _split_formerly_managed(
    cfg: "InitConfig", untracked: list[str]
) -> tuple[list[str], list[str]]:
    """Partition an `untracked` list into (still-untracked, formerly-managed).

    A file counts as formerly managed only when a PRIOR upgrade's pre-change
    backup mirror exists for it under upgrade-backups/*-to-*/ — concrete
    evidence the plugin actively refreshed this exact path before it dropped
    out of the current shipped set. That backup mirror is the only durable
    prior-managed-set record this codebase persists: there is no snapshot of
    a past manifest or rule allowlist to diff against directly, so the
    detection stays evidence-based rather than guessing — a file with no
    matching backup mirror stays in the generic untracked bucket instead of
    being assumed formerly managed.
    """
    backups_root = cfg.project_root / cfg.planwise_root / "upgrade-backups"
    pair_dirs = [d for d in backups_root.glob("*-to-*") if d.is_dir()]
    still_untracked: list[str] = []
    formerly_managed: list[str] = []
    for path_str in untracked:
        dst = Path(path_str)
        try:
            rel = dst.relative_to(cfg.project_root)
        except ValueError:
            rel = Path(dst.name)
        was_managed = any((pair_dir / rel).exists() for pair_dir in pair_dirs)
        (formerly_managed if was_managed else still_untracked).append(path_str)
    return still_untracked, formerly_managed


def _apply_project_dirs(cfg: "InitConfig", config_path: Path) -> None:
    """Backfill missing `project.planwise_root`, `plans_dir` and `backlog_dir`.

    `project` is not one of MIGRATABLE_TOP_LEVEL_KEYS, so migrate_config()
    never adds a key inside it. Without this step a config that predates one of
    these keys keeps resolving the folder through the loader's silent default.
    The values written are those same defaults, so nothing changes at run time.
    Runs at both exits of `_run_upgrade`, beside `_apply_feedback_dir`, so a
    re-run at a current version pin still closes the gap. Silent, and the file
    stays byte-identical, when every key is already present.
    """
    notice = backfill_project_dirs(cfg, config_path)
    if notice:
        print(notice)


def _apply_lesson_statuses(cfg: "InitConfig", config_path: Path, migrated: "list[str] | None" = None) -> None:
    """Print one `Lesson statuses:` line for an existing `lesson_statuses:` list.

    `migrated` is the list of keys migrate_config() added in this run. The
    values it added are named here too, because the upgrade card's summary
    relays this line and not the `Config keys added:` block.

    Runs at both exits of `_run_upgrade`, beside `_apply_project_dirs`. The
    lessons scripts tell a user with a missing status to run the upgrade, so a
    re-run at a current version pin must add it too. Silent, and the file stays
    byte-identical, when no shipped value is missing. A config that cannot be
    written gives a warning line, and the run goes on.
    """
    names = [key for key in migrated or [] if key.startswith("lesson_statuses.")]
    if names:
        print(f"Lesson statuses: added {', '.join(names)} to {config_path.name}.")
    try:
        notice = backfill_lesson_statuses(cfg, config_path)
    except (OSError, RuntimeError) as exc:  # RuntimeError covers the checked writer's rollback error
        notice = f"Lesson statuses: warning - no value was added to {config_path.name} ({exc})"
    if notice:
        print(notice)


_BUILD_COMMANDS_LINE = re.compile(r"^build_commands:[ \t]*(#[^\r\n]*)?$")
_BUILD_DEFAULT_LINE = re.compile(
    r"^(?P<lead>[ \t]+default:[ \t]*)"
    r"(?P<value>\"[^\"\r\n]*\"|'(?:[^'\r\n]|'')*'|[^#\r\n]*?)"
    r"(?P<tail>[ \t]+#[^\r\n]*)?[ \t]*$"
)


def _retire_build_default_placeholder(config_path: Path) -> bool:
    """Rewrite an old placeholder `build_commands.default` to "", in place.

    An empty value means "not configured" for every reader, while the old echo
    placeholder ran as if it were the project's test command. Same shape as
    _repoint_plugin_root(): a line-level edit inside the `build_commands:`
    block, so every comment and every other line survives, written through the
    parse-checked writer. Only a value that parses to exactly the old
    placeholder is rewritten. A configured value, an empty value and an absent
    key are left byte-identical. Returns True when it wrote the file.
    """
    if not HAS_YAML or not config_path.is_file():
        return False
    text = config_path.read_text(encoding="utf-8")
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return False
    commands = data.get("build_commands") if isinstance(data, dict) else None
    if not isinstance(commands, dict) or commands.get("default") != OLD_BUILD_DEFAULT_PLACEHOLDER:
        return False
    lines = text.split("\n")
    start = next((i for i, line in enumerate(lines) if _BUILD_COMMANDS_LINE.match(line)), None)
    if start is None:
        return False
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line and not line[0].isspace() and not line.startswith("#"):
            break
        match = _BUILD_DEFAULT_LINE.match(line)
        if match is None:
            continue
        try:
            value = yaml.safe_load(match.group("value"))
        except yaml.YAMLError:
            continue
        if value != OLD_BUILD_DEFAULT_PLACEHOLDER:
            continue
        lines[i] = match.group("lead") + '""' + (match.group("tail") or "")
        write_config_checked(config_path, "\n".join(lines))
        return True
    return False


def _apply_build_default_retire(config_path: Path) -> None:
    """Run the placeholder repair and print its one line when it wrote. Both upgrade branches call it."""
    if _retire_build_default_placeholder(config_path):
        print('build_commands.default: replaced the old placeholder command with "" (not configured).')


def _apply_layout_migration(cfg: "InitConfig", config_path: Path) -> None:
    """Create or move the Plan-Build folder and the drafts folder into the current layout.

    An older install keeps `plan-build/` and `feedback-drafts/` at the top of the planwise
    folder. `layout_migrate` creates the new folders or moves the old ones and their files,
    never overwriting a file. It reads the folders on disk, not the version pin, so it runs
    correctly from any starting version. Both exits of `_run_upgrade` call it, before
    `_apply_feedback_dir`, which then reads the rewritten `project.feedback_dir`.

    Deferred import, for the same reason as `_apply_feedback_dir`.
    """
    from init_project import _apply_layout_migration as apply_layout
    from init_project import _print_layout_reports

    _print_layout_reports(apply_layout(cfg, config_path))


def _apply_feedback_dir(cfg: "InitConfig", config_path: Path) -> None:
    """Backfill `project.feedback_dir` and create the resolved directory.

    Delegates the key backfill to init_project's own `_backfill_feedback_dir`
    and then closes the second half of the contract that helper does not
    cover: creating the resolved directory when it is still absent, the same
    way `create_directories()` does for a fresh `/planwise init`. Moving the
    drafts of an older install is `_apply_layout_migration`'s job, which runs
    first. Runs on every
    `--upgrade` path that reaches an existing config, including the
    already-up-to-date early return, so a re-run at a current pin still
    closes the gap for an install that predates the key.

    Deferred import, not a module-level one: `_backfill_feedback_dir` is
    defined in init_project.py AFTER the line that imports THIS module
    (artifact_upgrade), so resolving it at module load time would raise
    ImportError against a partially-initialized module. By the time this
    function is actually called, init_project has finished loading.
    """
    from init_project import (
        _backfill_feedback_dir,
        _configured_feedback_rel,
        _ensure_draft_gitignore,
    )

    notice = _backfill_feedback_dir(cfg, config_path)
    if notice:
        print(notice)

    feedback_rel = _configured_feedback_rel(cfg, config_path)
    feedback_dir_path = config_loader.resolve_feedback_dir(
        cfg.project_root / cfg.planwise_root, feedback_rel)
    already_present = feedback_dir_path.is_dir()
    feedback_dir_path.mkdir(parents=True, exist_ok=True)
    state = "already present" if already_present else "created"
    print(f"Feedback directory: {state} ({feedback_dir_path})")

    _ensure_draft_gitignore(cfg, feedback_rel)


def _apply_feedback_keys_banner(cfg: "InitConfig", config_path: Path, state_before: str,
                                real_upgrade: bool) -> None:
    """Honour --feedback-drafts / --feedback-enabled, backfill a missing feedback.drafts, print the result.

    Both exits of `_run_upgrade` call this, after `_apply_feedback_dir`. `real_upgrade` is the
    only difference: False on the already-up-to-date branch keeps a config with no feedback block
    byte-identical and silent; True on a real upgrade, after migrate_config, prints the banner for
    the block the template wrote. Deferred import for the same reason as `_apply_feedback_dir`.
    """
    from init_project import _configured_feedback_rel

    for line in _apply_feedback_keys(
            config_path, state_before, cfg.feedback_drafts, cfg.feedback_enabled,
            planwise_root=cfg.planwise_root, feedback_dir=_configured_feedback_rel(cfg, config_path),
            plugin_root=cfg.plugin_root, real_upgrade=real_upgrade):
        print(line)


def _retire_verdicts_cache(verdicts_path: Path, note: str) -> None:
    """Rename a staged verdict cache to `verdicts.json.consumed`, and say so.

    Both exits of `_run_upgrade` call this: step 4b with the note `consumed`, and the
    same-version branch with `retired unused ...`. It does nothing when the file is absent,
    so a clean tree stays silent. A prior `.consumed` copy is replaced. An OSError prints a
    warning to stderr and never changes the exit code.
    """
    if not verdicts_path.exists():
        return
    try:
        consumed_path = verdicts_path.with_name("verdicts.json.consumed")
        replace_retrying(verdicts_path, consumed_path)
        print(f"Verdict cache {note}: renamed to {consumed_path.name}")
        print()
    except OSError as exc:
        print(
            f"  Warning: could not retire consumed verdict cache {verdicts_path}: {exc}",
            file=sys.stderr,
        )


def _run_upgrade(
    cfg: "InitConfig",
    expected_pair: "tuple[str, str] | None" = None,
    allow_downgrade: bool = False,
    backlog_reconcile: "str | None" = None,
    lessons_reconcile: "str | None" = None,
    answers: "dict | None" = None,
) -> int:
    """Execute the --upgrade flow and print a banner. Returns exit code.

    `answers` is the validated answers file (None when no file was given). It forwards to
    `migrate_backlog_if_legacy()`'s own `answers` kwarg on both exits.

    `backlog_reconcile` forwards to `migrate_backlog_if_legacy()`'s own
    `reconcile` kwarg (None defaults to "index-wins" there) -- the backlog-
    index retrofit runs on BOTH exits of this function (the already-up-to-
    date early return and the main upgrade path), shape-triggered rather
    than version-gated, so a refused migration re-fires on the next run.

    `lessons_reconcile` forwards to `migrate_lessons_if_legacy()`'s own
    `reconcile` kwarg the same way, on the same two exits, right after the
    backlog retrofit on each.

    The upgrade version pair (config.yaml's pinned plugin_version -> the
    installed plugin's plugin.json version) is resolved ONCE, right below,
    and every pair-scoped path this run touches derives from that single
    resolution: the verdict cache the artifact refresh and the de-scope
    migration read, its retirement after the run, and the backup / transfer
    / conflict directories.

    `expected_pair` is the pair the interactive handler pinned at the start
    of its own run (``--upgrade-pair FROM-to-TO``). When it is given and
    disagrees with the live resolution the run is REFUSED before any write
    (exit 2): the comparator fan-out analyzed the shipped bodies of the
    pinned pair and wrote its verdicts under that pair's path, so a plugin
    cache that moved mid-session would otherwise retarget both silently —
    the cache missed (degrading to the inline primitive), and a shipped body
    adopted that no comparator analyzed. Headless runs pass None: the pair
    is still resolved once and recorded in the banner.

    `allow_downgrade` opts a run into the BACKWARDS direction. Without it a
    run whose pinned version is NEWER than the executing plugin's is refused
    (exit 2) before any write. This script is a documented, directly-runnable
    entry point — every handler invokes it as a plain `python …/init_project.py
    … --upgrade` — so nothing stops a user, a wrapper script, or a session that
    resolved a superseded plugin root from handing it an older tree, and the
    interactive front door's own "did you downgrade?" gate protects only
    handler-mediated invocations. The script is non-interactive, so a
    backwards run cannot be resolved by asking; the honest shapes are refuse,
    or proceed on an explicit opt-in. Both are kept: the accidental case is
    never silent, and the deliberate case stays possible. A sanctioned
    downgrade takes the ordinary path and therefore reaches the same commit
    point, writing `plugin_version` and `plugin_root` together in one write —
    a half-written pair is the defect that pairing exists to prevent, and a
    downgrade is not an exception to it.
    """
    if not HAS_YAML:
        try:
            from pyyaml_remedy import pyyaml_install_command

            install_cmd = pyyaml_install_command(cfg.project_root)
        except Exception:  # noqa: BLE001 -- the refusal must print and exit 2 whatever happens here
            install_cmd = f'"{sys.executable}" -m pip install pyyaml'
        print(
            "Upgrade failed: PyYAML is required for --upgrade. "
            f"PyYAML is not importable by {sys.executable}. "
            f"Install it into that interpreter with `{install_cmd}`, then re-run.",
            file=sys.stderr,
        )
        return 2

    config_path = cfg.project_root / cfg.planwise_root / "config.yaml"
    if not config_path.exists():
        print(
            f"Upgrade failed: {config_path} does not exist — run /planwise init before --upgrade.",
            file=sys.stderr,
        )
        return 2

    # 1. Read pinned vs. target version.
    try:
        user_cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        print(f"Upgrade failed: cannot parse {config_path}: {exc}", file=sys.stderr)
        return 2
    pinned_version = str(user_cfg.get("plugin_version", "0.0.0"))
    target_version = cfg.plugin_version
    # Read before any write on either exit: the feedback-key writer needs the state the file was in.
    drafts_state_before = drafts_key_state(user_cfg)

    # Refusal gate — BEFORE the already-up-to-date branch, which writes too
    # (root repoint, Token Saver flip, feedback dir): a moved pair means no
    # write of any kind until the handler re-pins from its Step 1.
    if expected_pair is not None and (pinned_version, target_version) != tuple(expected_pair):
        print(
            "Upgrade refused: the handler pinned upgrade pair "
            f"{expected_pair[0]}-to-{expected_pair[1]} at the start of this run, but the "
            f"pair now resolves live as {pinned_version}-to-{target_version} "
            "(config.yaml plugin_version vs the installed plugin's plugin.json). The "
            "plugin cache or the version pin moved mid-session; nothing was written. "
            "Re-run /planwise upgrade from Step 1 so the comparator fan-out and this "
            "writer agree on one pair.",
            file=sys.stderr,
        )
        return 2

    # Direction gate — BEFORE the migrate phase and before the
    # already-up-to-date branch, so a backwards run writes NOTHING by
    # default. `pinned != target` was the script's only go-ahead condition
    # until now, which made an older cache's --upgrade run a full upgrade
    # backwards with no warning and no prompt. Unparseable versions yield
    # None: an unknown direction is not a proven backwards one, so the run
    # proceeds exactly as it did before rather than refusing on a guess.
    direction = _compare_versions(pinned_version, target_version)
    if direction == 1:
        if not allow_downgrade:
            print(
                f"Upgrade refused: config.yaml pins plugin_version {pinned_version}, "
                f"which is NEWER than the plugin executing this run ({target_version} "
                f"at {cfg.plugin_root}) — this would run the upgrade backwards, "
                "rewriting installed artifacts from the older tree and repointing "
                "the config at it. Nothing was written. Either invoke the newer "
                "plugin's own script, or pass --allow-downgrade to proceed "
                "deliberately.",
                file=sys.stderr,
            )
            return 2
        print(
            f"Downgrade authorized (--allow-downgrade): {pinned_version} -> "
            f"{target_version} from {cfg.plugin_root}. Installed artifacts are "
            "refreshed from the OLDER tree and the config is repointed at it."
        )

    if pinned_version == target_version:
        # The version pin is current, but a SEPARATE key — plugin_root — can
        # still be stale: a legacy upgrade run (predating the commit point
        # that now repoints both together below) bumped plugin_version
        # alone, or a hand-edited plugin_root still names a cache directory
        # that was later reaped. Repoint it now so every OTHER handler that
        # resolves scripts through config's plugin_root stays trustworthy —
        # nothing else here changed, so this is a standalone, single-key
        # write, not the paired commit below.
        configured_root = user_cfg.get("plugin_root")
        needs_repoint = bool(configured_root) and not _same_path(configured_root, cfg.plugin_root)
        # Honor --token-saver on this branch too. The flip below the version
        # gate never runs here, and a flag the caller passed explicitly must
        # not be silently dropped just because no version bump was needed.
        # Unlike that call site this one cannot rely on migrate_config()
        # having seeded the key: _flip_token_saver_on() returns False for an
        # absent key, which is the correct no-op — a config with no
        # token_saver key at a current version pin is already anomalous and
        # is repaired by the next real upgrade's merge.
        toggled = bool(cfg.token_saver) and _flip_token_saver_on(config_path)
        # A re-run at a current pin must still close the feedback-dir gap for
        # an install whose config predates the key — this is the ONLY
        # opportunity that population gets, since the version pin already
        # matches and the guarded block below never runs.
        #
        # verified_cli_version is deliberately NOT refreshed on this branch:
        # an "already up to date, nothing else to do" re-run must stay a true
        # no-op (see test_plugin_root_repoint.py's
        # TestTokenSaverHonoredOnCurrentVersionBranch) rather than write on
        # every invocation just because the live CLI build ticked forward.
        # The refresh happens on an ACTUAL upgrade below (2d) and once at
        # /planwise init — both real recalibration points.
        _apply_project_dirs(cfg, config_path)
        _apply_lesson_statuses(cfg, config_path)
        # The placeholder repair runs on this branch too, as its sibling repairs do.
        _apply_build_default_retire(config_path)
        _apply_layout_migration(cfg, config_path)
        _apply_feedback_dir(cfg, config_path)
        # Honor --feedback-drafts / --feedback-enabled here too, and backfill a missing
        # feedback.drafts key. real_upgrade=False keeps a config with no feedback block
        # byte-identical and silent on this branch.
        _apply_feedback_keys_banner(cfg, config_path, drafts_state_before, real_upgrade=False)
        report = migrate_backlog_if_legacy(
            cfg, pinned_version, target_version, reconcile=backlog_reconcile, answers=answers)
        _emit_backlog_migration_banner(report)
        # Item-file shape repair, right after the index retrofit: it needs the generated index, and
        # it never raises and never changes this branch's return code either.
        try:
            _emit_backlog_items_banner(migrate_backlog_items(cfg, pinned_version, target_version, answers))
        except Exception as exc:  # noqa: BLE001 -- never change the exit code
            print(f"  Warning: backlog item shape repair raised unexpectedly: {exc}", file=sys.stderr)
        # 2e. Lessons-index retrofit, same shape and same pair as the backlog
        # retrofit above -- never changes this branch's return code either.
        _lessons_report = migrate_lessons_if_legacy(
            cfg, pinned_version, target_version, reconcile=lessons_reconcile)
        _emit_lessons_migration_banner(_lessons_report)
        # 2f. Plans-index retrofit: re-fires on a hand-shaped index, silent on
        # a generated one, never changes this branch's return code.
        try:
            _emit_plans_migration_banner(
                migrate_plans_if_legacy(cfg, pinned_version, target_version))
        except Exception as exc:  # noqa: BLE001 -- never change the exit code
            print(f"  Warning: plans index migration step raised unexpectedly: {exc}",
                  file=sys.stderr)
        # Style rules: act on each switch and keep one copy across scopes. An
        # edited copy is reported and left alone, and config.yaml is not written.
        try:
            import style_rules
            style_rows = style_rules.reconcile_style_switches(cfg, pinned_version, target_version)
            style_rows += style_rules.sync_cross_scope(cfg, pinned_version, target_version)
            for line in style_rules.format_reconcile_lines(style_rows):
                print(line)
        except Exception as exc:  # noqa: BLE001 -- never change the exit code
            print(f"  Warning: style rule step raised unexpectedly: {exc}", file=sys.stderr)
        emit_mirror_sweep(
            cfg, sweep_orphaned_agent_mirrors,
            lambda c, findings: relocate_preserved_agent_mirrors(
                c, findings, pinned_version, target_version))
        # A same-version run refreshes no artifacts, so a cache staged for the
        # `{v}-to-{v}` pair is retired unused, never consumed.
        _retire_verdicts_cache(
            verdicts_cache_path(cfg, pinned_version, target_version),
            "retired unused (a same-version run refreshes no artifacts)",
        )
        if needs_repoint:
            _repoint_plugin_root(config_path, cfg.plugin_root)
            print(f"Plugin version: {pinned_version}")
            print(f"Plugin root repointed: {configured_root} -> {cfg.plugin_root}")
            if toggled:
                print("Token Saver enabled.")
            print("Already up to date (plugin_root repointed).")
            return 0
        print(f"Plugin version: {pinned_version}")
        if toggled:
            print("Token Saver enabled.")
        print("Already up to date.")
        return 0

    print(f"Plugin upgrade: {pinned_version} -> {target_version}")
    # The pair is resolved exactly once (above) and every pair-scoped path
    # below derives from it. `verdicts_path` is the SAME object the cache
    # readers resolve to and the retirement step (4b) renames — recorded in
    # the banner so the transcript shows which pair this run consumed under.
    verdicts_path = verdicts_cache_path(cfg, pinned_version, target_version)
    cache_state = "present" if verdicts_path.exists() else "absent"
    pin_note = " — matches --upgrade-pair" if expected_pair is not None else ""
    print(
        f"Upgrade pair: {pinned_version}-to-{target_version} "
        f"(resolved once for this run{pin_note}; verdict cache {cache_state}: {verdicts_path})"
    )
    print()

    # 2. Run additive config merge.
    try:
        _, added, _present = migrate_config(cfg)
    except (OSError, RuntimeError) as exc:  # OSError covers an absent, a read-only and a locked config
        print(f"Upgrade failed during migrate phase: {exc}", file=sys.stderr)
        return 2
    if added:
        print("Config keys added:")
        for key in added:
            print(f"  + {key}")
        print()

    # 3-6. Everything from here through the version-pin commit point is
    # guarded top-level. State-corruption risk is LOW by construction: the
    # artifact-refresh loop below catches OSError per file (an unreadable or
    # locked file is reported and skipped, never aborts the run), and the
    # pin commit is the LAST statement in this block, written in one atomic,
    # parse-checked call that rolls back whole on failure. So any exception
    # raised anywhere in this block still leaves already-refreshed files
    # idempotent and the version pin untouched — re-running is always safe.
    try:
        # 2a. Honor --token-saver: flip context.token_saver false->true when
        # the user opts in this run. Runs AFTER migrate so the key is
        # guaranteed to be present (migrate seeds it as "false" when absent).
        # Never flips true->false; idempotent when the config already reads
        # true.
        if cfg.token_saver and _flip_token_saver_on(config_path):
            print("Token Saver enabled.")
            print()

        # 2b. Backfill lessons scaffolding (index seed + categorization file).
        # Fresh init renders these, but the legacy fresh-init-only path meant
        # an upgrade-adopted project never got 00-Categorization-By-Domain.md
        # — the file that hard-gates /planwise lessons curate and
        # promote-batch. Runs AFTER migrate_config so a freshly-migrated
        # `categorization:` block is picked up; idempotent and
        # non-destructive — a no-op (silent) when both files already exist,
        # preserving any user-customised content verbatim.
        lessons_boot = bootstrap_lessons_artifacts(cfg)
        _emit_lessons_bootstrap_banner(lessons_boot)

        # 2c. Move an older install's plan-build and drafts folders into the
        # current layout, backfill project.feedback_dir, and create the resolved
        # directory if absent. `project` is not one
        # of MIGRATABLE_TOP_LEVEL_KEYS, so the migrate_config() call above
        # never touches it and never creates the directory either — this is
        # the only place in the --upgrade path that closes both gaps. The
        # path keys (planwise_root, plans_dir, backlog_dir) ride the same call.
        _apply_project_dirs(cfg, config_path)
        _apply_lesson_statuses(cfg, config_path, added)
        _apply_build_default_retire(config_path)
        _apply_layout_migration(cfg, config_path)
        _apply_feedback_dir(cfg, config_path)
        # Runs after migrate_config, so a config with no feedback block already carries the
        # template's block and the banner reports the value the template wrote.
        _apply_feedback_keys_banner(cfg, config_path, drafts_state_before, real_upgrade=True)

        # 2d. Refresh context.verified_cli_version against the CLI build this
        # run is actually executing under — an upgrade is a natural
        # recalibration point regardless of which plugin_version pair moved.
        # A probe failure ("" returned) leaves the existing value untouched.
        _refreshed_cli = refresh_verified_cli_version(config_path)
        if _refreshed_cli:
            print(f"Verified CLI version: {_refreshed_cli} (probed via `claude --version`)")
            print()

        # Backlog-index retrofit: migrate a hand-authored backlog index
        # (or re-split an over-budget changelog on an already-generated one)
        # before the artifact refresh below. migrate_backlog_if_legacy()
        # never raises and never changes this run's exit code by contract —
        # wrapped in its own try/except anyway, since a defect in it must
        # never abort an upgrade that has already started writing.
        try:
            _backlog_report = migrate_backlog_if_legacy(
                cfg, pinned_version, target_version, reconcile=backlog_reconcile, answers=answers)
            _emit_backlog_migration_banner(_backlog_report)
        except Exception as exc:  # noqa: BLE001 -- the retrofit must never abort an upgrade
            print(
                f"  Warning: backlog index migration step raised unexpectedly: {exc}",
                file=sys.stderr,
            )

        # Item-file shape repair, same contract: it needs the generated index the retrofit above
        # leaves, never raises and never changes this run's exit code.
        try:
            _emit_backlog_items_banner(migrate_backlog_items(cfg, pinned_version, target_version, answers))
        except Exception as exc:  # noqa: BLE001 -- the repair must never abort an upgrade
            print(
                f"  Warning: backlog item shape repair raised unexpectedly: {exc}",
                file=sys.stderr,
            )

        # 2e. Lessons-index retrofit, same contract as the backlog retrofit
        # above -- never raises, never changes this run's exit code -- run
        # right after it and before the artifact refresh below.
        try:
            _lessons_report = migrate_lessons_if_legacy(
                cfg, pinned_version, target_version, reconcile=lessons_reconcile)
            _emit_lessons_migration_banner(_lessons_report)
        except Exception as exc:  # noqa: BLE001 -- the retrofit must never abort an upgrade
            print(
                f"  Warning: lessons index migration step raised unexpectedly: {exc}",
                file=sys.stderr,
            )

        # 2f. Plans-index retrofit, same contract as 2e: re-fires on a
        # hand-shaped index, silent on a generated one, never changes the exit code.
        try:
            _emit_plans_migration_banner(
                migrate_plans_if_legacy(cfg, pinned_version, target_version))
        except Exception as exc:  # noqa: BLE001 -- never abort an upgrade
            print(f"  Warning: plans index migration step raised unexpectedly: {exc}",
                  file=sys.stderr)

        # 2g. Style rules: act on each config switch, then keep one copy of an
        # enabled rule across scopes. Runs before the refresh so an absent copy
        # is installed first.
        import style_rules
        try:
            style_rows = style_rules.reconcile_style_switches(cfg, pinned_version, target_version, True)
            style_rows += style_rules.sync_cross_scope(cfg, pinned_version, target_version)
            for line in style_rules.format_reconcile_lines(style_rows):
                print(line)
        except Exception as exc:  # noqa: BLE001 -- never abort an upgrade
            print(f"  Warning: style rule step raised unexpectedly: {exc}", file=sys.stderr)

        # 3. Refresh artifacts.
        manifest = load_artifact_manifest(cfg.plugin_root)
        # One load serves the refresh and the de-scope migration below.
        verdicts = _load_verdicts_cache(cfg, pinned_version, target_version)
        refreshed, unchanged, conflicts, untracked, refreshed_subsets, transferred = upgrade_artifacts(
            cfg, manifest, pinned_version, target_version, verdicts=verdicts
        )

        # De-scope migration: a de-scoped leftover with a cached verdict is
        # processed on every pair, then dropped from the untracked list.
        # `evaluated` carries each override the force set already judged, so a
        # rejected entry warns once.
        evaluated: dict = {}
        migration = migrate_installed_rules(
            cfg, pinned_version, target_version,
            force_filenames=descoped_force_set(cfg, verdicts, evaluated),
            verdicts=verdicts, evaluated=evaluated)
        acted = {name.casefold() for name in migration["acted_on"]}
        untracked = [u for u in untracked if Path(u).name.casefold() not in acted]

        if refreshed:
            print(f"Refreshed: {len(refreshed)}")
            if refreshed_subsets:
                print(
                    f"  ({len(refreshed_subsets)} were stale subsets or earlier shipped bodies, "
                    "auto-adopted shipped)"
                )
            for r in refreshed:
                print(f"  + {r}")
        if unchanged:
            print(f"Unchanged: {len(unchanged)} (installed body already matches shipped)")
        still_untracked, formerly_managed = _split_formerly_managed(cfg, untracked)
        if still_untracked:
            print(f"Untracked preserved: {len(still_untracked)}")
            for u in still_untracked:
                print(f"  = {u}")
        if formerly_managed:
            # Distinct from generic untracked: these files were once refreshed
            # by the plugin (a prior upgrade's backup mirror proves it) and
            # have since dropped out of the shipped set — a clarity gap, not
            # data loss.
            print(f"Formerly managed (dropped from the shipped set): {len(formerly_managed)}")
            for u in formerly_managed:
                print(f"  ~ {u}")
        print()

        if transferred:
            print(f"Customizations transferred before adoption: {len(transferred)}")
            for dst, transfer_path in transferred:
                print(f"  ~ {dst}")
                print(f"      moved to: {transfer_path}")
            print("  Review each transferred file and re-home it (project-local rule, "
                  "re-scope, or upstream the change).")
            print()

        if conflicts:
            print("Conflicts (preserved in place — action required):")
            for dst, sidecar in conflicts:
                print(f"  ! {dst}")
                print("      reason:      installed body diverged and was not auto-adopted "
                      "(conservative handoff mode, a transfer/backup/adoption write failed, "
                      "or the file could not be analyzed)")
                print(f"      sidecar:     {sidecar}")
                print("      remediation: diff the sidecar against the installed file, merge manually, then delete the .new")
            index_path = (
                cfg.project_root / cfg.planwise_root / "upgrade-conflicts"
                / f"{pinned_version}-to-{target_version}" / "INDEX.md"
            )
            print(f"  See {index_path} for the full conflict list.")
            print()

        # 4. De-scope migration report — the migration ran right after the
        # artifact refresh above and BEFORE the version bump.
        if migration["removed"]:
            print("De-scoped rules removed (now handler-loaded from references/):")
            for entry in migration["removed"]:
                print(f"  - {entry}")
            print()
        if migration["preserved"]:
            print("De-scoped rules preserved (customized — action recommended):")
            for entry in migration["preserved"]:
                print(f"  ! {entry}")
            print()

        # 4b. Retire the consumed verdict cache. A verdicts.json entry is
        # bound to the exact (upgrade pair, installed bytes) it was computed
        # against; once this run has consumed it, leaving it in place would
        # let a stale verdict fire on a later re-run or a different pair.
        # Renamed (not deleted) so the analysis remains inspectable next to
        # INDEX.md. `verdicts_path` is the single per-run resolution from the
        # banner above — the path the readers consumed, never re-derived.
        _retire_verdicts_cache(verdicts_path, "consumed")

        # 4c. Orphaned agent mirrors still under .claude/agents/. Under
        # `report+relocate` this moves each customized mirror that has a
        # shipped counterpart into upgrade-transfers/. It runs BEFORE the
        # recovery aggregation below, so that banner counts the transfer files
        # and backups this step writes.
        emit_mirror_sweep(
            cfg, sweep_orphaned_agent_mirrors,
            lambda c, findings: relocate_preserved_agent_mirrors(
                c, findings, pinned_version, target_version))

        # 4d. Recovery-artifact aggregation: report every leftover surface
        # still on disk across every upgrade pair found (not just this
        # run's), each with its disposition class. Placed AFTER the
        # verdict-cache retirement above so a cache this run just consumed is
        # picked up as inert rather than missed as still-active.
        _emit_recovery_artifacts_banner(_scan_recovery_artifacts(cfg))

        # 5. Post-upgrade advisory: flag any installed rule still scoped to
        # plan/backlog/lessons globs (read-only — never mutates).
        emit_overscope_advisory(cfg, lint_rule_overscope)

        # 5b. One notice when this run added the `style:` block. Silent otherwise.
        style_notice = style_rules.style_announcement(cfg, added)
        if style_notice:
            print("\n".join(style_notice) + "\n")

        # 6. Commit point: pin plugin_version AND repoint plugin_root
        # together, in ONE write, LAST — see _commit_upgrade_pin(). Never
        # split into two writes here: a config left with a bumped version but
        # a stale root (or vice versa) is exactly the defect this closes.
        _commit_upgrade_pin(config_path, target_version, cfg.plugin_root)
        print(f"Plugin version pinned: {target_version}")
        print(f"Plugin root repointed: {cfg.plugin_root}")
        print()
        # 7. Token Saver recalibration, after the pin is committed. Runs only when
        # the config reads Token Saver on and the caller did not pass --no-calibrate.
        # A calibration failure prints one line and never fails the upgrade.
        # A failed capture writes the fallback overheads; when the config held
        # measured overheads before the call, its pre-call bytes are put back,
        # so a failed capture never replaces a measurement with a default.
        if not cfg.no_calibrate:
            try:
                _config_bytes = config_path.read_bytes()
                _config_text = config_path.read_text(encoding="utf-8")
                if re.search(r"(?mi)^\s*token_saver:\s*true\b", _config_text):
                    import context_calibration
                    import token_saver

                    def _overhead(key: str) -> str:
                        _m = re.search(rf"(?m)^\s*{key}:\s*(\S+)", _config_text)
                        return _m.group(1) if _m else "(absent)"

                    _pre = (_overhead("token_saver_runner_overhead"),
                            _overhead("token_saver_orchestrator_overhead"))
                    # The legacy pair is a fallback from the pre-attribution
                    # basis, so it must not be kept as a measurement.
                    _fallbacks = {
                        (str(context_calibration.FALLBACK_RUNNER_OVERHEAD),
                         str(context_calibration.FALLBACK_ORCHESTRATOR_OVERHEAD)),
                        tuple(str(v) for v in context_calibration.LEGACY_FALLBACK_OVERHEADS),
                    }
                    _measured = (all(v.isdigit() and int(v) > 0 for v in _pre)
                                 and _pre not in _fallbacks)
                    _result = token_saver.calibrate(
                        config_path=config_path, plugin_root=cfg.plugin_root,
                        cwd=cfg.project_root)
                    if _result.get("uncalibrated") and _measured:
                        config_path.write_bytes(_config_bytes)
                        print("Token Saver calibration failed; kept the measured overheads.")
                    else:
                        print(
                            "Token Saver recalibrated: runner overhead "
                            f"{_overhead('token_saver_runner_overhead')} -> "
                            f"{_result['token_saver_runner_overhead']}, orchestrator overhead "
                            f"{_overhead('token_saver_orchestrator_overhead')} -> "
                            f"{_result['token_saver_orchestrator_overhead']}"
                        )
                    if _result.get("uncalibrated") and not _measured:
                        print("Token Saver calibration fell back to defaults; "
                              "run /planwise token-saver on to retry.")
            except Exception as exc:  # noqa: BLE001 -- never fail the upgrade
                print(f"Token Saver calibration skipped: {exc}")
        print("Upgrade complete.")
        return 0
    except Exception as exc:
        print(f"\nUpgrade failed: {exc}", file=sys.stderr)
        print(
            "partial upgrade — re-run to resume; already-refreshed files are "
            "idempotent and the version pin is unchanged.",
            file=sys.stderr,
        )
        raise


