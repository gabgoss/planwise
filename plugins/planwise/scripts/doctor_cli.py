"""`/planwise doctor` CLI dispatchers: version-state gate, config parse
check, and the --doctor / --prune-stale / --list-diverged report printers.

Orchestrates doctor_sweeps's four read-only sweeps and doctor_audits's four
index audits (Stages 11, 12, 13, 19) into printed reports, and owns the
plugin version-state gate every dispatcher runs first.
"""

import datetime
import json
import os
import re
import shutil
from pathlib import Path

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

try:
    from config_gen import (
        InitConfig,
        probe_cli_version,
        read_plugin_version,
    )
except ImportError:
    raise ImportError(
        "config_gen is required for doctor_cli's read_plugin_version helper; "
        "the scripts/ directory appears to be partially installed"
    )

try:
    from read_limits import read_verified_cli_version
except ImportError:
    raise ImportError(
        "read_limits is required for doctor_cli's verified-CLI-version reader; "
        "the scripts/ directory appears to be partially installed"
    )

try:
    from rule_divergence import normalize_rule_for_diff
except ImportError:
    raise ImportError(
        "rule_divergence is required for doctor_cli's diverged-row comparison; "
        "the scripts/ directory appears to be partially installed"
    )

try:
    from upgrade_io import _copy_bytes_exact
except ImportError:
    raise ImportError(
        "upgrade_io is required for doctor_cli's prune pre-image copies "
        "(_copy_bytes_exact); the scripts/ directory appears to be partially "
        "installed"
    )

from config_loader import (
    AUTO_RUN_DECISIONS_VALUES,
    LAUNCH_EFFORT_LEVELS,
    LAUNCH_MODEL_RE,
)
from recovery_surfaces import (
    DEFAULT_ACTION,
    classify_backup_pair,
    clear_empty_parents,
    copy_files,
    pair_is_clearable,
    unlink_files,
)

try:
    from transfer_review import (
        STATUS_NOW_UPSTREAM,
        STATUS_STILL_UNIQUE,
        review_transfers,
    )
except ImportError:
    raise ImportError(
        "transfer_review is required for doctor_cli's transfer-file labels; "
        "the scripts/ directory appears to be partially installed"
    )

try:
    from doctor_sweeps import (
        compute_injection_families,
        format_bytes,
        format_overscope_ack_footer,
        lint_installed_divergence,
        lint_rule_overscope,
        split_acknowledged,
        sweep_orphaned_agent_mirrors,
        sweep_stale_descoped_rules,
        sweep_upgrade_leftovers,
    )
except ImportError as exc:
    raise ImportError(
        "doctor_sweeps is required for doctor_cli's report dispatchers; the "
        "scripts/ directory appears to be partially installed"
    ) from exc

try:
    from artifact_upgrade import RECOVERY_ARTIFACT_CLASSES
except ImportError as exc:
    raise ImportError(
        "artifact_upgrade is required for doctor_cli's leftover-sweep report "
        "and prune writer (RECOVERY_ARTIFACT_CLASSES); the scripts/ "
        "directory appears to be partially installed"
    ) from exc

try:
    from rule_registry import DESCOPED_RULES, INSTALLED_RULES
except ImportError as exc:
    raise ImportError(
        "rule_registry is required for doctor_cli's INSTALLED_RULES/"
        "DESCOPED_RULES tables; the scripts/ directory appears to be "
        "partially installed"
    ) from exc


def _run_prune_stale(cfg: "InitConfig") -> int:
    """WRITER (opt-in): delete ONLY the REMOVABLE stale de-scoped rules and
    orphaned agent mirrors, log to PRUNED.md.

    Explicit opt-in companion to the read-only --doctor sweeps (Stage 8 and
    the orphaned agent-mirror sweep). Runs the plugin version-state gate
    first (mirroring _run_doctor): an uninitialized or version-drifted
    install refuses to prune and returns 0 with the tree untouched. On a
    gate-ok install it runs BOTH sweep_stale_descoped_rules(cfg) and
    sweep_orphaned_agent_mirrors(cfg) in the same pass — one opt-in writer,
    two artifact kinds — unlinks every REMOVABLE finding from either sweep
    (never a PRESERVE / RELOCATE one), and writes the full disposition
    (removed + preserved + why) to a per-run, never-overwritten folder:
    {planwise_root}/upgrade-backups/prune-{YYYY-MM-DD}/PRUNED.md, or
    prune-{YYYY-MM-DD}-2/, -3/, ... when a folder for today already exists (a
    second run the same day never clobbers an earlier run's log). Before each
    deletion, a pre-image of the file is copied into that same prune folder
    alongside PRUNED.md, so a prune is recoverable; a failed backup copy means
    the file is left in place rather than deleted. A failed unlink after a
    successful backup is reported as REMOVE_FAILED (not REMOVABLE) and its
    orphan backup copy is removed. Exits 0.
    """
    gate = _doctor_version_gate(cfg)
    if gate["state"] != "ok":
        print(gate["report"])
        print()
        print("Nothing pruned — see the version-state gate above.")
        return 0

    findings = sweep_stale_descoped_rules(cfg) + sweep_orphaned_agent_mirrors(cfg)
    removable = [f for f in findings if f["verdict"] == "REMOVABLE"]
    kept = [f for f in findings if f["verdict"] != "REMOVABLE"]

    today = datetime.datetime.now().astimezone().date().isoformat()  # YYYY-MM-DD
    backups_root = cfg.project_root / cfg.planwise_root / "upgrade-backups"
    out_dir = backups_root / f"prune-{today}"
    suffix = 2
    while out_dir.exists():
        out_dir = backups_root / f"prune-{today}-{suffix}"
        suffix += 1
    out_dir.mkdir(parents=True, exist_ok=True)

    removed: list[dict] = []
    for f in removable:
        try:
            src = Path(f["path"])
            # Byte-exact pre-image (same primitive as the upgrade backup):
            # a text round-trip here rewrote CRLF files LF, so the "pre-image"
            # was not the bytes the prune removed.
            _copy_bytes_exact(src, out_dir / f["filename"])
            src.unlink()
            removed.append(f)
        except OSError as exc:
            f["verdict"] = "REMOVE_FAILED"
            f["reason"] = f"could not remove ({exc}) — left in place"
            kept.append(f)
            (out_dir / f["filename"]).unlink(missing_ok=True)

    lines = [f"# Stale de-scoped rule / orphaned agent-mirror prune — {today}", ""]
    lines.append(f"## Removed ({len(removed)})")
    for f in removed:
        lines.append(f"- `{f['filename']}` (~{f['approx_tokens']} tokens) — {f['reason']}")
    lines.append("")
    lines.append(f"## Preserved ({len(kept)})")
    for f in kept:
        lines.append(f"- `{f['filename']}` [{f['verdict']}] — {f['reason']}")
    if removed:
        lines.append("")
        lines.append("Pre-image copies of every removed file above sit alongside this "
                      "log in this same folder, named after their original filename.")
    (out_dir / "PRUNED.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"Pruned {len(removed)} stale de-scoped rule(s)/orphaned agent mirror(s); "
          f"preserved {len(kept)}. Log: {out_dir / 'PRUNED.md'}")
    return 0


PRUNABLE_CLASSES = {"inert", "safe-to-discard"}


def _run_prune_upgrade_leftovers(cfg: "InitConfig", classes: "set[str] | None" = None,
                                 exclude_pairs: "set[str] | None" = None) -> int:
    """WRITER (opt-in): delete ONLY the *inert* and *safe-to-discard* upgrade
    recovery-leftovers Stage 14's read-only sweep reports, log to a
    dedicated PRUNED-LEFTOVERS.md.

    DISTINCT from `_run_prune_stale` above (the `--prune-stale` writer):
    that flag targets a completely different artifact class — de-scoped
    rules and orphaned agent mirrors under `.claude/rules|agents/` — and
    already logs into `upgrade-backups/prune-{date}/`. Giving this writer
    the same flag name would make one flag mean two unrelated things; it
    targets version-pair recovery leftovers instead (`upgrade-backups/
    *-to-*/`, `upgrade-transfers/*-to-*/`, `upgrade-conflicts/*-to-*/`) and
    logs into its own `upgrade-prune-logs/upgrade-leftovers-{date}/` root,
    so the two prune logs never collide.

    That separate root is load-bearing, not cosmetic: this writer prunes
    surfaces that live INSIDE `upgrade-backups/`, so logging there would
    copy a pruned pair to `upgrade-backups/<log>/upgrade-backups/{pair}`
    and delete the original — reclaiming nothing, and hiding the copy from
    the sweep's `*-to-*` glob forever. Keeping the log root disjoint from
    every swept root is what makes "pruned" actually mean pruned.

    `classes` may NARROW the scope to the subset the caller confirmed (the
    doctor handler asks once per PRESENT prunable class and passes only the
    approved ones); it can never widen it — the intersection with the two
    prunable classes is taken, so an action-required or review-then-discard
    finding is unreachable regardless of what is passed.

    KNOWN INTERACTION, deliberately not silently resolved here: pruning the
    `safe-to-discard` backups also removes the pre-image mirrors that the
    refresh loop's formerly-managed detection uses as its ONLY durable
    prior-managed-set evidence. After a prune, a file the plugin stopped
    managing reports as generic untracked rather than formerly managed. The
    copies survive under this writer's log root, so nothing is destroyed —
    but the detector does not look there. Callers who rely on that
    detection should defer pruning the backups class.

    Scope is taxonomy-bound (RECOVERY_ARTIFACT_CLASSES, defined once in
    artifact_upgrade.py and reused here for a grep-identical vocabulary):
    only findings from `sweep_upgrade_leftovers()` classed "inert" (a
    consumed verdict cache) or "safe-to-discard" (pre-change backups) are
    ever eligible. An "action-required" finding (unresolved conflict
    sidecars, or the nested issue-drafts/ subfolder) or a
    "review-then-discard" one (transferred customizations awaiting
    re-homing) is NEVER deleted by this writer, regardless of what the
    caller passes — pruning either of those classes is exactly the mistake
    the taxonomy exists to prevent. The interactive per-class confirm
    (mirroring the upgrade handler's Step 4.3 contract: one AskUserQuestion
    per present prunable class, tagged AUTO-MODE: convenience, inferred
    default skip-all in unattended runs) happens in the /planwise doctor
    handler BEFORE this writer is invoked — this function performs the
    already-confirmed deletion, it does not itself prompt.

    Runs the plugin version-state gate first (mirroring _run_prune_stale):
    an uninitialized or version-drifted install refuses to prune and
    returns 0 with the tree untouched.

    Each pruned path (file or directory) is copied into the run's own log
    folder before removal, mirroring its original location relative to the
    planwise root (e.g. upgrade-backups/{pair}/... stays
    upgrade-backups/{pair}/... under the log folder) — so a prune is
    recoverable. A failed copy leaves the original in place
    (REMOVE_FAILED, not pruned) rather than risk deleting without a
    backup. If the REMOVAL then fails part-way — `shutil.rmtree` is not
    atomic and a locked or read-only file routinely stops it mid-tree — the
    copy is NOT rolled back: it is by then the only surviving record of
    whatever was already deleted, and the log names its path so the user
    restores from it instead of re-running. Exits 0.
    """
    gate = _doctor_version_gate(cfg)
    if gate["state"] != "ok":
        print(gate["report"])
        print()
        print("Nothing pruned — see the version-state gate above.")
        return 0

    findings = sweep_upgrade_leftovers(cfg)
    # `exclude_pairs` leaves those version pairs out entirely (the upgrade
    # card passes the pair its own run just wrote). None excludes nothing.
    if exclude_pairs:
        excluded = {p.lower() for p in exclude_pairs}
        findings = [f for f in findings if str(f["pair"]).lower() not in excluded]
    # Never widen beyond the two prunable classes, whatever the caller asks for:
    # `classes` may NARROW the scope (the handler's per-class confirm passes only
    # the classes the user approved), never extend it to action-required or
    # review-then-discard.
    prunable_classes = PRUNABLE_CLASSES if classes is None else (set(classes) & PRUNABLE_CLASSES)
    prunable = [f for f in findings if f["klass"] in prunable_classes]
    kept = [f for f in findings if f["klass"] not in prunable_classes]

    today = datetime.datetime.now().astimezone().date().isoformat()  # YYYY-MM-DD
    planwise_root = cfg.project_root / cfg.planwise_root

    if not prunable:
        # Return BEFORE creating anything. Creating the log folder up front made
        # every no-op run leave a numbered empty dir (`…-2`, `…-3`, …) behind,
        # accumulating clutter inside the very tree this feature exists to tidy.
        print("Nothing to prune — no inert or safe-to-discard recovery leftovers "
              f"in scope. Preserved {len(kept)} surface(s) (never pruned).")
        return 0

    # The log folder lives in its OWN root, NOT under `upgrade-backups/`. A
    # pruned `upgrade-backups/{pair}` copied to a destination inside
    # `upgrade-backups/` would reclaim nothing — it would relocate the pair to
    # `upgrade-backups/<log>/upgrade-backups/{pair}`, where the sweep's
    # `*-to-*` glob can never see it again, so the surface would be neither
    # gone nor reportable. A separate root keeps "pruned" and "swept" disjoint
    # and cannot collide with the de-scoped-rule prune log.
    logs_root = planwise_root / "upgrade-prune-logs"
    out_dir = logs_root / f"upgrade-leftovers-{today}"
    suffix = 2
    while out_dir.exists():
        out_dir = logs_root / f"upgrade-leftovers-{today}-{suffix}"
        suffix += 1
    out_dir.mkdir(parents=True, exist_ok=True)

    removed: list[dict] = []
    for f in prunable:
        src = Path(f["path"])
        # Mirror src's path relative to the planwise root (e.g.
        # upgrade-backups/{pair}/ or upgrade-conflicts/{pair}/
        # verdicts.json.consumed) rather than hand-building {pair}/{name} —
        # a whole-pair-directory surface's src.name IS the pair name, so
        # {pair}/{src.name} would double-nest it (…/{pair}/{pair}/file).
        try:
            rel = src.relative_to(planwise_root)
        except ValueError:
            rel = Path(f["pair"]) / src.name  # fallback if src ever lands outside planwise_root
        backup_dst = out_dir / rel
        # An index pre-image in the pair: prune refresh files only.
        groups = classify_backup_pair(src, quiet=True) if f["klass"] == "safe-to-discard" else {}
        partial = bool(groups) and not pair_is_clearable(groups)
        if partial:
            targets = groups["refresh"]
        else:
            targets = [p for p in src.rglob("*") if p.is_file()] if src.is_dir() else [src]

        # STEP 1 — copy. A failure here is safe to roll back: nothing has been
        # removed yet, so discarding a half-written copy loses nothing.
        try:
            backup_dst.parent.mkdir(parents=True, exist_ok=True)
            if partial:
                copy_files(targets, src, backup_dst, _copy_bytes_exact)
            elif src.is_dir():
                shutil.copytree(src, backup_dst, dirs_exist_ok=True)
            else:
                _copy_bytes_exact(src, backup_dst)
        except OSError as exc:
            kept.append({**f, "klass": "REMOVE_FAILED",
                         "reason": f"could not back up ({exc}) — left in place, not removed"})
            if backup_dst.is_dir():
                shutil.rmtree(backup_dst, ignore_errors=True)
            else:
                backup_dst.unlink(missing_ok=True)
            continue

        # STEP 2 — remove, in its OWN try. Once this starts, the copy is the
        # ONLY surviving record of anything already deleted, so the rollback
        # above MUST NOT run here: `shutil.rmtree` is not atomic and routinely
        # fails part-way on a locked or read-only file, which would leave the
        # source partially deleted. Deleting the backup in that state destroys
        # the sole copy of the files that are already gone.
        try:
            for t in targets:
                print(f"Removing {t}")
            if partial:
                unlink_files(targets, src)
            elif src.is_dir():
                shutil.rmtree(src)
            else:
                src.unlink()
            removed.append(f)
        except OSError as exc:
            kept.append({**f, "klass": "REMOVE_FAILED",
                         "reason": f"removal failed part-way ({exc}) — a complete "
                                   f"pre-removal copy is preserved at `{backup_dst}`; "
                                   "the original may be partially deleted, restore from "
                                   "that copy rather than re-running"})

    clear_empty_parents(planwise_root)

    lines = [f"# Upgrade recovery-leftover prune — {today}", ""]
    lines.append(f"## Removed ({len(removed)})")
    for f in removed:
        lines.append(f"- `{f['path']}` ({f['count']} file(s), {f['age_days']}d old) — "
                     f"{f['klass']}: {RECOVERY_ARTIFACT_CLASSES[f['klass']]}")
    lines.append("")
    lines.append(f"## Preserved ({len(kept)})")
    for f in kept:
        reason = f.get("reason", RECOVERY_ARTIFACT_CLASSES.get(f["klass"], "out of prune scope"))
        lines.append(f"- `{f['path']}` [{f['klass']}] — {reason}")
    if removed:
        lines.append("")
        lines.append("Pre-removal copies of every pruned path above sit alongside this "
                      "log in this same folder, mirroring each path's original location "
                      "relative to the planwise root.")
    (out_dir / "PRUNED-LEFTOVERS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"Pruned {len(removed)} recovery-leftover surface(s) (inert/safe-to-discard); "
          f"preserved {len(kept)} (action-required/review-then-discard, never pruned). "
          f"Log: {out_dir / 'PRUNED-LEFTOVERS.md'}")
    return 0


def _list_diverged_rows(cfg: "InitConfig") -> list[dict]:
    """Read-only: return the diverged rule minority as a list of dict rows.

    Walks INSTALLED_RULES, DESCOPED_RULES and the enabled style rules present
    on disk; compares installed vs shipped using the SAME normalization the
    writer uses (`normalize_rule_for_diff()`). A row is emitted only when the
    bodies differ — the byte/normalized-identical majority is skipped and never
    reaches the primitive. Each row's `installed_sha256` is the writer's own
    pre-image digest of the installed Path (`upgrade_io._installed_hash`), so a
    verdict that copies it passes the writer's freshness check. Each row's `set` (`installed`, `descoped` or `style`)
    names the disposition the writer applies to it. A style rule is skipped
    when the writer skips it: its installed copy is absent or a symlink, or the
    other scope holds a managed copy. Stable-sorted by (kind, filename) so a
    downstream fan-out batch is reproducible. Returns `[]` when nothing
    diverges. Never writes or deletes anything; a per-file OSError is skipped
    rather than raised so one unreadable file cannot hide the rest of the
    diverged set.
    """
    import style_rules  # lazy: style_rules is a leaf that must not load at import time
    from upgrade_io import _installed_hash  # lazy: the writer's own pre-image hash

    refs_dir = cfg.plugin_root / "references"
    rules_dst_dir = cfg.project_root / ".claude" / "rules" / "planwise"

    rows: list[dict] = []

    for set_name, table in (("installed", INSTALLED_RULES), ("descoped", DESCOPED_RULES)):
        for filename, _template in table:
            dst = rules_dst_dir / filename
            src = refs_dir / filename
            if not dst.is_file() or not src.is_file():
                continue
            try:
                installed_raw = dst.read_text(encoding="utf-8")
                shipped_raw = src.read_text(encoding="utf-8")
            except OSError:
                continue
            if normalize_rule_for_diff(installed_raw) != normalize_rule_for_diff(shipped_raw):
                try:
                    installed_sha256 = _installed_hash(dst)
                except (OSError, UnicodeDecodeError):
                    continue
                rows.append({
                    "filename": filename,
                    "kind": "rule",
                    "set": set_name,
                    "installed": dst.relative_to(cfg.project_root).as_posix(),
                    "shipped": src.relative_to(cfg.plugin_root).as_posix(),
                    "installed_sha256": installed_sha256,
                })

    for filename, _key in style_rules.enabled_style_rules(cfg):
        dst = style_rules.installed_path(cfg, filename)
        src = style_rules.shipped_path(cfg, filename)
        try:
            if (
                style_rules.other_managed_path(cfg, filename).is_file()
                or not dst.is_file()
                or dst.is_symlink()
                or not src.is_file()
            ):
                continue
            installed_raw = dst.read_text(encoding="utf-8-sig")
            shipped_raw = src.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            continue
        if normalize_rule_for_diff(installed_raw) != normalize_rule_for_diff(shipped_raw):
            # User scope installs under the home directory, outside the project root.
            try:
                installed_ref = dst.relative_to(cfg.project_root).as_posix()
            except ValueError:
                installed_ref = dst.as_posix()
            try:
                installed_sha256 = _installed_hash(dst)
            except (OSError, UnicodeDecodeError):
                continue
            rows.append({
                "filename": filename,
                "kind": "rule",
                "set": "style",
                "installed": installed_ref,
                "shipped": src.relative_to(cfg.plugin_root).as_posix(),
                "installed_sha256": installed_sha256,
            })

    rows.sort(key=lambda r: (r["kind"], r["filename"]))
    return rows


def _run_list_diverged(cfg: "InitConfig") -> int:
    """Execute the --list-diverged diagnostic. Prints json.dumps(rows) (an
    empty array when nothing diverges) and returns 0. Read-only — mutates
    nothing; the cheap gate that decides whether a fan-out is even worth
    spawning. See `_list_diverged_rows()` for the comparison logic.
    """
    print(json.dumps(_list_diverged_rows(cfg)))
    return 0


def _resolve_doctor_config_path(cfg: "InitConfig") -> "Path | None":
    """Locate config.yaml for the version-state gate, mirroring the doctor
    Config Gate resolution: the default planwise root first, then any
    `*/config.yaml` one level down from the project root. Returns None when no
    config is found (uninitialized install). Read-only."""
    primary = cfg.project_root / cfg.planwise_root / "config.yaml"
    if primary.exists():
        return primary
    for candidate in sorted(cfg.project_root.glob("*/config.yaml")):
        return candidate
    return None


def _read_pinned_plugin_version(config_path: "Path") -> str:
    """Read the pinned top-level plugin_version from config.yaml WITHOUT
    requiring PyYAML, so the read-only doctor gate works even when yaml is
    unavailable. Returns "0.0.0" (the never-pinned sentinel, matching
    read_plugin_version) when the key is absent or the file can't be read."""
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError:
        return "0.0.0"
    m = re.search(r'^\s*plugin_version:\s*("([^"]*)"|(\S+))\s*$', text, re.MULTILINE)
    if not m:
        return "0.0.0"
    return (m.group(2) if m.group(2) is not None else m.group(3)).strip()


def _read_configured_plugin_root(config_path: "Path") -> "Path | None":
    """Read the top-level plugin_root from config.yaml WITHOUT requiring
    PyYAML, mirroring _read_pinned_plugin_version() — so the read-only doctor
    gate works even when yaml is unavailable. Returns None when the key is
    absent, empty, or the file can't be read: a missing plugin_root is not
    itself a fault (a pre-migration config never had the key), so the
    version-state gate below simply skips the root checks in that case."""
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r'^\s*plugin_root:\s*("([^"]*)"|(\S+))\s*$', text, re.MULTILINE)
    if not m:
        return None
    value = (m.group(2) if m.group(2) is not None else m.group(3)).strip()
    return Path(value) if value else None


def _install_check_advisory(cfg: "InitConfig") -> str | None:
    """One advisory line when the running copy is not the project's marketplace install.

    Reads the install record offline through install_check.check(), with the
    config directory from install_check.default_config_dir(), so
    CLAUDE_CONFIG_DIR is honoured. Doctor never passes --refresh: the network
    call belongs to init. Returns None for any other verdict, and None when the
    module is missing or the check raises, so a failure drops the advisory and
    never the gate."""
    try:
        import install_check

        result = install_check.check(
            cfg.plugin_root, cfg.project_root, install_check.default_config_dir()
        )
    except Exception:  # noqa: BLE001 -- an advisory must never fail the gate
        return None
    if result.get("verdict") != "NOT_MARKETPLACE_INSTALL":
        return None
    install_path = result.get("install_path") or "none"
    return (
        "  ~ Advisory: running copy is not the project's marketplace install "
        f"({result.get('reason', '')}). Running {result.get('running_root')}; "
        f"applicable install {install_path}. This never stops the gate."
    )


def _doctor_version_gate(cfg: "InitConfig") -> dict:
    """Read-only plugin version-state preflight for /planwise doctor.

    Returns _doctor_version_state(cfg), with one advisory line appended to its
    report when the running copy is not the project's marketplace install
    (_install_check_advisory). The advisory never changes `state`, so every
    caller's stop-or-proceed decision and doctor's exit code are unchanged."""
    gate = _doctor_version_state(cfg)
    advisory = _install_check_advisory(cfg)
    if advisory:
        gate["report"] = gate["report"] + "\n" + advisory
    return gate


def _doctor_version_state(cfg: "InitConfig") -> dict:
    """The version-state body of the doctor preflight (see _doctor_version_gate).

    Compares the project's pinned plugin_version against the installed plugin
    (cfg.plugin_version, from read_plugin_version() against the LIVE plugin
    root — never the configured plugin_root — so this comparison alone is
    immune to a stale plugin_root). Only once that comparison is healthy does
    the gate check the SEPARATE plugin_root: key other handlers resolve
    scripts through: a legacy upgrade could have bumped plugin_version
    without repointing it (predating the commit point that now writes both
    together — see _commit_upgrade_pin()), or the directory it names could
    have been reaped since. Returns a dict with:
      state:  "uninitialized"  (no config.yaml)                        -> recommend /planwise init
              "drift"          (pinned != installed)                   -> recommend /planwise upgrade
              "root_dangling"  (pinned == installed, but the configured
                                plugin_root directory no longer exists) -> recommend /planwise upgrade
              "root_mismatch"  (pinned == installed, but the configured
                                plugin_root directory's own version !=
                                pinned)                                 -> recommend /planwise upgrade
              "ok"             (pinned == installed, and plugin_root,
                                when present, resolves and matches)      -> proceed with diagnostics
      report: the lines to print verbatim.
    Never mutates anything — doctor only recommends; init/upgrade are the only
    writers (they bump the pin and repoint plugin_root together)."""
    installed = cfg.plugin_version
    config_path = _resolve_doctor_config_path(cfg)

    lines = ["Plugin version-state gate"]
    if config_path is None:
        lines.append(f"  ! Not initialized — no config.yaml under {cfg.project_root}.")
        lines.append("    Recommend: /planwise init")
        return {"state": "uninitialized", "report": "\n".join(lines)}

    pinned = _read_pinned_plugin_version(config_path)
    if pinned != installed:
        lines.append(f"  ! Version drift — pinned {pinned} != installed {installed}.")
        lines.append("    Recommend: /planwise upgrade")
        return {"state": "drift", "report": "\n".join(lines)}

    configured_root = _read_configured_plugin_root(config_path)
    if configured_root is not None:
        if not configured_root.exists():
            lines.append(f"  ! plugin_root dangling — {configured_root} does not exist.")
            lines.append("    Recommend: /planwise upgrade (repoints plugin_root)")
            return {"state": "root_dangling", "report": "\n".join(lines)}
        root_version = read_plugin_version(configured_root)
        if root_version != pinned:
            lines.append(
                f"  ! plugin_root version mismatch — {configured_root} is "
                f"{root_version}, pinned is {pinned}."
            )
            lines.append("    Recommend: /planwise upgrade (repoints plugin_root)")
            return {"state": "root_mismatch", "report": "\n".join(lines)}

    lines.append(f"  plugin version {installed} — up to date")
    return {"state": "ok", "report": "\n".join(lines)}


def _detect_orphaned_block_signature(text: str) -> str | None:
    """Return the key name carrying an orphaned child block, or None.

    The signature: a key line whose value is a complete inline flow mapping
    (`key: {...}`) directly followed by deeper-indented bare `key: value` lines.
    That is what a single-line targeted writer leaves behind when it replaces
    the parent line of a block mapping without consuming the block — the old
    children survive under a value that is already complete, and the parser
    stops at the first of them.
    """
    lines = text.split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)([A-Za-z_][\w-]*):\s*\{.*\}\s*(?:#.*)?$", line)
        if not m:
            continue
        indent = len(m.group(1))
        for nxt in lines[i + 1:]:
            if not nxt.strip():
                break
            nxt_indent = len(nxt) - len(nxt.lstrip())
            if nxt_indent <= indent:
                break
            if nxt.lstrip().startswith("#"):
                continue
            if re.match(r"^\s*[A-Za-z_][\w-]*:", nxt):
                return m.group(2)
            break
    return None


# The `project` path keys a healthy config carries. `feedback_dir` is listed
# although its backfill lives in a separate helper: the loader falls back for
# it exactly as it does for the others. `lessons_dir` and `archive_dir` are
# not listed. An absent `lessons_dir` is a valid opt-out (the lessons stages are
# skipped), and `archive_dir` is optional and derives from `backlog_dir`.
_PROJECT_PATH_KEYS = ("planwise_root", "plans_dir", "backlog_dir", "feedback_dir")


def _missing_project_path_keys(parsed) -> list[str]:
    """Return the `project` path keys the config loader would replace with a default.

    A key counts as missing when it is absent, null, empty or not a string,
    which is the loader's own test for falling back. A config whose `project`
    value is not a mapping reports every key.
    """
    project = parsed.get("project") if isinstance(parsed, dict) else None
    if not isinstance(project, dict):
        return list(_PROJECT_PATH_KEYS)
    return [
        key
        for key in _PROJECT_PATH_KEYS
        if not (isinstance(project.get(key), str) and project[key].strip())
    ]


def _doctor_config_parse_check(cfg: "InitConfig") -> dict | None:
    """Read-only YAML parse check of the resolved project config.

    The version gate above reads the pinned version with a regex, so it stays
    green on a config that no longer parses — and every other command then dies
    on a raw parser traceback with no diagnosis. This stage loads the file with
    the real parser and reports the failure loudly, adding a specific hint when
    the orphaned-block signature is present.

    A config that parses is also checked for the `project` path keys. A missing
    key is an advisory in the report, never a failure: the state stays "ok"
    and the keys are listed under "missing_project_keys".

    Returns None when there is nothing to check (no config on disk, or no YAML
    parser available), otherwise {"state": "ok"|"unparseable", "report": str},
    plus "missing_project_keys" (a list) when the state is "ok". An unknown
    decisions value is listed under "bad_decision_keys" and is an advisory too.
    Never mutates anything — doctor only reports and recommends.
    """
    if not HAS_YAML:
        return None
    config_path = _resolve_doctor_config_path(cfg)
    if config_path is None:
        return None

    lines = ["Config parse check"]
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        lines.append(f"  ! {config_path} could not be read.")
        lines.append(f"      error:   {exc}")
        return {"state": "unparseable", "report": "\n".join(lines)}

    try:
        parsed = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        detail = str(exc).strip().splitlines()
        lines.append(f"  ! {config_path} does not parse as YAML.")
        lines.append(f"      parser:  {detail[0] if detail else exc}")
        orphan_key = _detect_orphaned_block_signature(text)
        if orphan_key:
            lines.append(
                f"      cause:   `{orphan_key}:` holds a complete single-line "
                f"{{...}} value with indented lines still beneath it."
            )
            lines.append(
                "      action:  delete the indented lines under that key — the "
                "single-line value already carries them."
            )
        else:
            lines.append(
                "      action:  fix the reported line, then re-run "
                "/planwise doctor to confirm."
            )
        lines.append("      note:    every planwise command fails until this parses.")
        return {"state": "unparseable", "report": "\n".join(lines)}

    lines.append(f"  {config_path.name} parses cleanly")
    missing = _missing_project_path_keys(parsed)
    if missing:
        lines.append(
            "  ! These project path keys are not set, so the config loader silently "
            "falls back to a default folder:"
        )
        lines.extend(f"      project.{key}" for key in missing)
        lines.append(
            "      action:  run /planwise upgrade. It writes the missing keys with the "
            "folders already in use, so no folder changes."
        )
    bad_launch = _bad_launch_keys(parsed)
    if bad_launch:
        lines.append("  ! These launch keys hold a value the auto-run launch line cannot use:")
        for key, value in bad_launch:
            rule = ("one of " + ", ".join(LAUNCH_EFFORT_LEVELS) if key == "launch_effort"
                    else "a model name of letters, digits, '.', '_', '-', '[' and ']'")
            lines.append(f"      context.{key}: {value!r} (use {rule})")
        lines.append(
            "      action:  set the key in config.yaml, or delete it to use the default."
        )
    bad_chain = _bad_chain_keys(parsed)
    if bad_chain:
        lines.append("  ! These plan chain keys hold a value that is not a boolean, so they read false:")
        for key, value in bad_chain:
            lines.append(f"      context.{key}: {value!r} (use true or false)")
        lines.append(
            "      action:  set the key in config.yaml to true or false, or delete it."
        )
    bad_decision = _bad_decision_keys(parsed)
    if bad_decision:
        lines.append("  ! This decisions key holds an unknown value, so it reads stop:")
        for key, value in bad_decision:
            lines.append(f"      context.{key}: {value!r} (use {' or '.join(AUTO_RUN_DECISIONS_VALUES)})")
        lines.append(
            "      action:  set the key in config.yaml to recommend or stop, or delete it."
        )
    return {"state": "ok", "report": "\n".join(lines), "missing_project_keys": missing,
            "bad_launch_keys": [key for key, _ in bad_launch],
            "bad_chain_keys": [key for key, _ in bad_chain],
            "bad_decision_keys": [key for key, _ in bad_decision]}


def _bad_launch_keys(parsed) -> list[tuple[str, object]]:
    """The `context` launch keys that are set to a value the launch line cannot use.

    An absent key is fine: the loader uses its default. `launch_model` must
    match LAUNCH_MODEL_RE. `launch_effort` must be one of LAUNCH_EFFORT_LEVELS.
    """
    context = parsed.get("context") if isinstance(parsed, dict) else None
    if not isinstance(context, dict):
        return []
    bad: list[tuple[str, object]] = []
    if "launch_model" in context:
        model = context["launch_model"]
        if not (isinstance(model, str) and LAUNCH_MODEL_RE.match(model.strip())):
            bad.append(("launch_model", model))
    if "launch_effort" in context:
        effort = context["launch_effort"]
        if not (isinstance(effort, str) and effort.strip().lower() in LAUNCH_EFFORT_LEVELS):
            bad.append(("launch_effort", effort))
    return bad


def _bad_chain_keys(parsed) -> list[tuple[str, object]]:
    """The `context` plan chain keys that are set to a value that is not a boolean.

    An absent key is fine: the loader reads false. A bare `on` or `off` is a
    YAML boolean, so it is fine too.
    """
    context = parsed.get("context") if isinstance(parsed, dict) else None
    if not isinstance(context, dict):
        return []
    return [(key, context[key]) for key in ("plan_auto_run", "skip_review")
            if key in context and not isinstance(context[key], bool)]


def _bad_decision_keys(parsed) -> list[tuple[str, object]]:
    """The `context` decisions key, when it is set to a value the loader does not know.

    An absent key is fine: the loader reads recommend. A string is compared without
    case or padding, as the loader compares it.
    """
    context = parsed.get("context") if isinstance(parsed, dict) else None
    if not isinstance(context, dict) or "auto_run_decisions" not in context:
        return []
    value = context["auto_run_decisions"]
    if isinstance(value, str) and value.strip().lower() in AUTO_RUN_DECISIONS_VALUES:
        return []
    return [("auto_run_decisions", value)]


def _norm_path(p: "str | Path") -> str:
    """Normalize a path string for comparison: canonicalize separators and
    case (Windows-insensitive), mirroring init_project.py's configure_settings()
    `_norm()` helper so the two stay comparable without importing a writer
    into a read-only diagnostic."""
    return os.path.normcase(os.path.normpath(str(p)))


def _grant_covers(existing: "str | Path", target: "str | Path") -> bool:
    """True when `existing` equals `target` or is an ancestor directory of it.
    Read-only twin of init_project.py's configure_settings() `_covers()` —
    identical normalization and semantics, kept as a separate copy here since
    doctor never imports the writer."""
    e, t = _norm_path(existing), _norm_path(target)
    return e == t or t.startswith(e + os.sep)


def _resolve_settings_paths(cfg: "InitConfig") -> list[Path]:
    """Return the project-scope settings files to sweep for plugin-cache
    grants: `.claude/settings.json` and `.claude/settings.local.json`, in
    that order, whichever exist on disk. Read-only — these are the same two
    files `handlers/upgrade-Part-3-BannerAndConflictResolution.md` Step 4.4
    reads for its normalization offer."""
    claude_dir = cfg.project_root / ".claude"
    candidates = (claude_dir / "settings.json", claude_dir / "settings.local.json")
    return [p for p in candidates if p.exists()]


def _sweep_settings_grants(cfg: "InitConfig") -> list[dict]:
    """Read-only sweep of `.claude/settings*.json` for plugin-cache
    `additionalDirectories` grants, classifying each into one of three
    classes (mirroring `handlers/upgrade-Part-3-BannerAndConflictResolution.md`
    Step 4.4 and the target-shape
    doctrine at `handlers/init-fallback.md`'s grant step — never restated
    here):
      "version-agnostic parent"                   — already the correct
                                                      target shape; NOT
                                                      returned (no finding).
      "version-pinned live"                        — names a version-pinned
                                                      child of the family
                                                      root that still exists
                                                      on disk.
      "version-pinned dangling or orphan-marked"    — names a version-pinned
                                                      child that no longer
                                                      exists, still exists but
                                                      carries an `.orphaned_at`
                                                      marker (the reaper will
                                                      collect it), or exists
                                                      and is superseded by the
                                                      currently-pinned version.
    Only the latter two are returned — findings needing normalization.
    Entries outside the plugin-cache path family (unrelated user grants) are
    never touched or reported. This is DISTINCT from the Preflight plugin
    version-state gate: that gate reads config.yaml's plugin_root: pin; this
    reads settings.json's directory grants. Never mutates — `/planwise
    upgrade` Step 4.4 is the only writer, and only on explicit interactive
    approval.
    """
    family_root = str(cfg.plugin_root.parent)
    live_root = str(cfg.plugin_root)
    findings = []
    for settings_path in _resolve_settings_paths(cfg):
        try:
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        entries = settings.get("permissions", {}).get("additionalDirectories", [])
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, str):
                continue
            if _grant_covers(entry, family_root):
                continue  # version-agnostic parent (or broader) — correct shape
            if not _grant_covers(family_root, entry):
                continue  # outside the plugin-cache path family — untouched
            entry_path = Path(entry)
            # Order matters. Existence first, then the orphan marker, then
            # liveness. The cache manager marks a superseded version with an
            # `.orphaned_at` file rather than deleting it at once, so a
            # marked directory is one the reaper will collect — reporting it
            # as merely "superseded", or worse as "live" when the config
            # still pins it, understates a grant that is about to dangle.
            if not entry_path.exists():
                klass = "version-pinned dangling or orphan-marked"
                detail = "path does not exist"
            elif (entry_path / ".orphaned_at").exists():
                klass = "version-pinned dangling or orphan-marked"
                detail = ("carries an .orphaned_at marker — the cache reaper will "
                          "collect this directory, and the grant dangles when it does")
            elif _norm_path(entry) == _norm_path(live_root):
                klass = "version-pinned live"
                detail = "still the currently-pinned version"
            else:
                klass = "version-pinned dangling or orphan-marked"
                detail = f"superseded by the currently-pinned {live_root}"
            findings.append({
                "settings_path": settings_path,
                "entry": entry,
                "klass": klass,
                "detail": detail,
            })
    return findings


def _sweep_thrifty_sonic(cfg: "InitConfig") -> list[dict]:
    """Read-only sweep of the two settings files that should carry
    `env.CLAUDE_CODE_THRIFTY_SONIC` set to "false": the project's
    `.claude/settings.json` and the user-global `settings.json`, whatever the
    install scope. The user-global file sits in the user config folder, which
    is `$CLAUDE_CONFIG_DIR` when set, else `~/.claude`. `settings.local.json`
    is never read.

    Returns one finding per file that is NOT correct, each a dict with
    `settings_path`, `klass` and `detail`. Classes:
      "missing"       — the file, the `env` block, or the key is absent.
      "wrong value"   — the key holds something other than "false".
      "invalid JSON"  — the file does not parse; reported, never repaired.
    A file already holding "false" yields no finding. Never mutates — `/planwise
    upgrade` Step 4.7 is the only writer, and only on explicit approval.
    Doctor never imports the writer, so the two target paths are restated here
    rather than shared with init_project.py.
    """
    import install_check

    targets = (
        cfg.project_root / ".claude" / "settings.json",
        install_check.default_config_dir() / "settings.json",
    )
    findings = []
    for settings_path in targets:
        if not settings_path.exists():
            findings.append({"settings_path": settings_path, "klass": "missing",
                             "detail": "file does not exist"})
            continue
        try:
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            findings.append({"settings_path": settings_path, "klass": "invalid JSON",
                             "detail": "file does not parse — fix the JSON by hand"})
            continue
        env = settings.get("env") if isinstance(settings, dict) else None
        value = env.get("CLAUDE_CODE_THRIFTY_SONIC") if isinstance(env, dict) else None
        if value is None:
            findings.append({"settings_path": settings_path, "klass": "missing",
                             "detail": "env.CLAUDE_CODE_THRIFTY_SONIC is absent"})
        elif value != "false":
            findings.append({"settings_path": settings_path, "klass": "wrong value",
                             "detail": f"env.CLAUDE_CODE_THRIFTY_SONIC is {value!r}, expected 'false'"})
    return findings


def _run_doctor(cfg: "InitConfig", verbose: bool = False) -> int:
    """Run the read-only overscope linter + stale-rule sweep and print a report.

    Standalone diagnostic — does not require or perform an upgrade. Walks the
    installed rules, flags any scoped to plan/backlog/lessons globs, and prints
    one row per flagged rule with its size, a re-scope hint, and a total
    always-on injected-budget line. A rule that carries an `overscope-ack:`
    frontmatter marker leaves the row list and appears in one footer line;
    `verbose=True` (the `--verbose` flag) lists each acknowledged rule with its
    reason. The total and the families below still count every flagged rule,
    because an acknowledged rule still injects. When any rule is flagged, also prints the
    per-glob-family worst-case injection rollup (compute_injection_families())
    — every rule sharing a glob co-injects on one path match — flagging any
    family over the configurable `context.token_saver_injection_ceiling`
    (default 40000 tokens). Then runs Stage 8, the post-boundary stale
    de-scoped rule sweep (sweep_stale_descoped_rules()), and prints its report
    too — always-on, independent of whether any rule was overscoped. Then runs
    Stage 9, the installed rule divergence lint (lint_installed_divergence()),
    and prints its report — also always-on. Then runs Stage 10, the orphaned
    agent-mirror sweep (sweep_orphaned_agent_mirrors()), and prints its report
    too — also always-on. Then runs Stage 14, the upgrade recovery-leftover
    sweep (sweep_upgrade_leftovers()), and prints its report — also
    always-on; a DISTINCT surface from Stages 8/10 (version-pair recovery
    directories, not installed rules/agents), pruned by a DISTINCT opt-in
    writer (`--prune-upgrade-leftovers`, never `--prune-stale`). Then runs
    Stage 15, the settings-grant sweep (_sweep_settings_grants()), and prints
    its report — also always-on; DISTINCT from the Preflight version-state
    gate below (that gate reads config.yaml's plugin_root: pin, this stage
    reads settings.json's additionalDirectories grants), and read-only —
    normalization is offered only by `/planwise upgrade` Step 4.4. Then runs
    Stage 15b, the thrifty-sonic env var sweep (_sweep_thrifty_sonic()) — also
    always-on and read-only; the remedy is `/planwise upgrade` Step 4.7. Then
    runs the verified-CLI-version drift advisory: probes the live
    `claude --version` and compares it against config.yaml's
    context.verified_cli_version (populated by init, refreshed by upgrade) —
    read-only, recommends `/planwise upgrade` on drift or on an uncalibrated
    ("") value, never writes. Then runs Stages 11, 12, 13 and 19, the index
    drift audits (run_index_audits()), then Stages 16 and 17 and Steps 7 and 8,
    the probes (run_probes()). The handler's stage numbers are labels, so
    printing them after the verified-CLI-version drift advisory and before
    Stage 23 is the documented order. Then runs Stage 23, the style-rule check
    (run_style_stage()): per rule, its config switch, installed copy, copies
    that also load, and token cost — also always-on and read-only. Then runs
    Stage 24, the consumer read-gate scan (run_read_gate_stage()), and Stage
    25, the consumer section-citation check (run_section_citation_stage()) —
    both always-on and read-only. Then runs Stage 26, the lesson resolution
    keys advisory (run_lesson_keys_stage()) — always-on, read-only, and never
    a change to the exit status. Then runs Stage 27, the backlog item shape
    advisory (run_item_shape_stage()), and Stage 28, the estimate drift
    advisory (run_estimate_drift_stage()), under the same rules. Then runs
    Stage 29, the lesson scripts advisory (run_lesson_scripts_stage()), under
    the same rules. Always exits 0 (diagnostic, not a gate).

    Runs the plugin version-state gate FIRST (always-on, independent of Token
    Saver): an uninitialized or version-drifted install is surfaced with a
    remediation (init / upgrade) and the function returns before linting — no
    point auditing a stale rule surface. The config parse check runs next, and
    deliberately BEFORE that early return: a config that no longer parses is
    the reason every other command is failing, and the version gate cannot see
    it (it reads the pin with a regex). Read-only throughout; init/upgrade
    (and the two separate opt-in writers, `--prune-stale` and
    `--prune-upgrade-leftovers`) are the only writers.
    """
    gate = _doctor_version_gate(cfg)
    print(gate["report"])
    print()

    parse_check = _doctor_config_parse_check(cfg)
    if parse_check is not None:
        print(parse_check["report"])
        print()

    if gate["state"] != "ok":
        return 0

    overscoped = lint_rule_overscope(cfg)
    print("planwise doctor — rule overscope report")
    print()
    if not overscoped:
        print("No overscoped rules found.")
        print("All installed path-scoped rules are scoped to code paths (.claude/** or narrower).")
    else:
        total_tokens = sum(item["approx_tokens"] for item in overscoped)
        unacked, acked = split_acknowledged(overscoped)
        print(f"Flagged {len(overscoped)} rule(s) scoped to plan/backlog/lessons globs:")
        print()
        for item in unacked:
            print(
                f"  ~ {item['path']} ({item['line_count']} lines, "
                f"~{item['approx_tokens']} tokens; matches {item['matched_glob']})"
            )
            print("      hint: re-scope to code paths or convert to a handler-loaded reference")
        if acked:
            print(f"  {format_overscope_ack_footer(acked)}")
            if verbose:
                for item in acked:
                    print(
                        f"    - {item['path']} ({item['line_count']} lines, "
                        f"~{item['approx_tokens']} tokens; matches {item['matched_glob']})"
                    )
                    print(f"        reason: {item['ack_reason']}")
        print()
        print(f"Total always-on injected budget from flagged rules: ~{total_tokens} tokens")

        families_result = compute_injection_families(cfg, overscoped)
        ceiling = families_result["ceiling"]
        print()
        print(
            f"Injection families (rules co-injected by a single path match; "
            f"ceiling ~{ceiling} tokens):"
        )
        for fam in families_result["families"]:
            mark = "!" if fam["over_ceiling"] else "~"
            status = "OVER CEILING" if fam["over_ceiling"] else "within ceiling"
            print(f"  {mark} {fam['glob']}")
            print(
                f"      rules: {fam['rule_count']}   size: {fam['total_lines']} lines "
                f"(~{fam['total_tokens']} tokens)   {status}"
            )

    # Stage 8: post-boundary stale de-scoped rule sweep — read-only, always-on.
    print()
    print("planwise doctor — stale de-scoped rule sweep (post-boundary)")
    print()
    stale = sweep_stale_descoped_rules(cfg)
    if not stale:
        print("No stale de-scoped rules found — install is past the boundary and clean.")
    else:
        print("Stale de-scoped rules still installed under .claude/rules/planwise/:")
        for f in stale:
            mark = "!" if f["verdict"] == "PRESERVE" else "~"
            verdict_label = f["verdict"]
            if verdict_label == "RELOCATE":
                verdict_label += " (prefix-rename fingerprint)"
            print(f"  {mark} {f['filename']}   {verdict_label}")
            print(f"      size:    {f.get('approx_bytes', 0)} B / {f['line_count']} lines (~{f['approx_tokens']} tokens)")
            print(f"      reason:  {f['reason']}")
            if f["verdict"] == "REMOVABLE":
                print("      action:  remove with /planwise doctor --prune-stale")
            elif f["verdict"] == "PRESERVE":
                print("      action:  re-home to .claude/rules/<project>/<name>.md — do NOT delete")
            else:  # RELOCATE
                print("      action:  migrate to .claude/rules/<project>/<name>.md")
        removable = [f for f in stale if f["verdict"] == "REMOVABLE"]
        print()
        print(f"Total REMOVABLE always-on budget: ~{sum(f['approx_tokens'] for f in removable)} "
              f"tokens across {len(removable)} rule(s).")

    # Stage 9: installed rule divergence lint — read-only, always-on.
    print()
    print("planwise doctor — installed rule divergence lint")
    print()
    diverged = lint_installed_divergence(cfg)
    if not diverged:
        print("All installed rules match shipped — no divergence found.")
    else:
        mark_by_classification = {
            "SUBSET": "~", "HAS_UNIQUE": "!", "NOT_ANALYZED": "?", "UNVERIFIABLE": "?",
        }
        for f in diverged:
            mark = mark_by_classification.get(f["classification"], "!")
            print(f"  {mark} {f['path']}   {f['classification']}")
            print(f"      size:    {f.get('approx_bytes', 0)} B / {f['line_count']} lines (~{f['approx_tokens']} tokens)")
            print(f"      action:  {f['recommendation']}")

    # Stage 10: orphaned agent-mirror sweep — read-only, always-on.
    print()
    print("planwise doctor — orphaned agent mirror sweep")
    print()
    orphaned_agents = sweep_orphaned_agent_mirrors(cfg)
    if not orphaned_agents:
        print("No orphaned agent mirrors found — install has none of the formerly "
              "mirrored agents left, or they already match shipped.")
    else:
        print("Orphaned agent mirrors still installed under .claude/agents/:")
        for f in orphaned_agents:
            mark = "!" if f["verdict"] == "PRESERVE" else "~"
            print(f"  {mark} {f['filename']}   {f['verdict']}")
            print(f"      size:    {f.get('approx_bytes', 0)} B / {f['line_count']} lines (~{f['approx_tokens']} tokens)")
            print(f"      reason:  {f['reason']}")
            if f["verdict"] == "REMOVABLE":
                print("      action:  remove with /planwise doctor --prune-stale")
            else:
                print("      action:  keep in place — customization detected, do NOT delete. "
                      "/planwise upgrade moves it to upgrade-transfers/ under "
                      "customization_handoff: report+relocate")
        removable_agents = [f for f in orphaned_agents if f["verdict"] == "REMOVABLE"]
        print()
        print(f"Total REMOVABLE orphaned agent mirror(s): {len(removable_agents)} of "
              f"{len(orphaned_agents)} found.")

    # Stage 14: upgrade recovery-leftover sweep — read-only, always-on.
    print()
    print("planwise doctor — upgrade recovery-leftover sweep")
    print()
    leftovers = sweep_upgrade_leftovers(cfg)
    if not leftovers:
        print("No leftover recovery directories found — no version-pair backups, "
              "transfers, or conflict artifacts on disk.")
    else:
        pairs = sorted({f["pair"] for f in leftovers})
        print(f"Leftover recovery artifacts across {len(pairs)} version pair(s):")
        # One read-only comparison of every transfer file with the current
        # shipped file, taken only when a transfer surface exists.
        transfer_rows = (review_transfers(cfg) if any(
            f["surface"] == "upgrade-transfers" for f in leftovers) else [])
        for f in leftovers:
            mark = "!" if f["klass"] == "action-required" else "~"
            print(f"  {mark} {f['pair']}   {f['surface']}   {f['klass']}")
            print(f"      path:    {f['path']}")
            print(f"      size:    {f['count']} file(s), {format_bytes(f['bytes'])}, "
                  f"{f['age_days']}d old")
            print(f"      meaning: {f.get('reason', RECOVERY_ARTIFACT_CLASSES[f['klass']])}")
            if f["surface"] == "upgrade-transfers":
                mine = [r for r in transfer_rows if r["pair"] == f["pair"]]
                upstream = sum(r["status"] == STATUS_NOW_UPSTREAM for r in mine)
                unique = sum(r["status"] == STATUS_STILL_UNIQUE for r in mine)
                print(f"      review:  {upstream} now upstream, {unique} still unique, "
                      f"{len(mine) - upstream - unique} other "
                      "(compared with the current shipped files, read-only)")
                print("      action:  resolve per handlers/upgrade-Part-3-BannerAndConflictResolution.md "
                      "Step 4.1 case C — never auto-pruned")
            elif f["klass"] in ("inert", "safe-to-discard"):
                print("      action:  remove with /planwise doctor --prune-upgrade-leftovers")
            else:
                print(f"      action:  {f.get('action', DEFAULT_ACTION)}")
        prunable = [f for f in leftovers if f["klass"] in ("inert", "safe-to-discard")]
        print()
        # The reclaimable total is reported over the PRUNABLE subset only.
        # A total over every finding would overstate what the prune writer
        # can actually recover: action-required and review-then-discard
        # surfaces are never deleted by it, however large they are.
        print(f"Total prunable (inert/safe-to-discard) leftover(s): {len(prunable)} of "
              f"{len(leftovers)} found, "
              f"{format_bytes(sum(f['bytes'] for f in prunable))} reclaimable.")

    # Stage 15: settings-grant sweep — read-only, always-on.
    print()
    print("planwise doctor — settings-grant sweep")
    print()
    grants = _sweep_settings_grants(cfg)
    if not grants:
        print("No plugin-cache grants found needing normalization — settings "
              "already grant the version-agnostic parent, or no plugin-cache "
              "grant exists yet.")
    else:
        files = sorted({str(f["settings_path"]) for f in grants})
        print(f"Plugin-cache grants needing normalization across {len(files)} settings file(s):")
        for f in grants:
            print(f"  ~ {f['settings_path']}   {f['entry']}")
            print(f"      class:     {f['klass']}")
            print(f"      detail:    {f['detail']}")
            print("      recommend: run /planwise upgrade (offers normalization to "
                  "the parent grant) — doctor is read-only and never rewrites settings")
        print()
        print(f"Total grant(s) needing normalization: {len(grants)} found.")

    # Stage 15b: thrifty-sonic env var sweep — read-only, always-on. Sits beside
    # the grant sweep because both read settings files; /planwise upgrade Step
    # 4.7 is the only writer.
    print()
    print("planwise doctor — thrifty-sonic env var sweep")
    print()
    thrifty = _sweep_thrifty_sonic(cfg)
    if not thrifty:
        print("CLAUDE_CODE_THRIFTY_SONIC=false is set in both the user and project settings files.")
    else:
        print(f"CLAUDE_CODE_THRIFTY_SONIC drift in {len(thrifty)} of 2 settings file(s):")
        for f in thrifty:
            print(f"  ~ {f['settings_path']}")
            print(f"      class:     {f['klass']}")
            print(f"      detail:    {f['detail']}")
            print("      recommend: run /planwise upgrade (Step 4.7 offers to set it) — "
                  "doctor is read-only and never rewrites settings")

    # The verified-CLI-version drift advisory — read-only, always-on.
    # Compares the live `claude --version` probe against context.verified_cli_version
    # (populated by /planwise init, refreshed by /planwise upgrade). Never writes —
    # /planwise upgrade is the only writer for this field, matching the settings-grant
    # sweep above's read-only/recommend-only shape.
    print()
    print("planwise doctor — verified CLI version drift")
    print()
    config_path = _resolve_doctor_config_path(cfg)
    recorded = read_verified_cli_version(config_path) if config_path else ""
    live = probe_cli_version()
    if not live:
        print("Could not probe the running CLI version (`claude --version` "
              "not resolvable) — skipping the drift comparison.")
    elif not recorded:
        print(f"Not yet calibrated (context.verified_cli_version is empty). Live CLI: {live}.")
        print("      recommend: run /planwise upgrade to populate it — doctor is "
              "read-only and never writes config.yaml")
    elif recorded != live:
        print(f"Drift — recorded {recorded} != live {live}.")
        print("      recommend: run /planwise upgrade to refresh it — doctor is "
              "read-only and never writes config.yaml")
    else:
        print(f"Up to date — recorded {recorded} matches the live CLI.")

    try:
        from doctor_audits import run_index_audits

        run_index_audits(cfg)
    except Exception as exc:  # noqa: BLE001 -- an audit never aborts the doctor run
        print(f"Index audits: the check failed: {exc}")

    try:
        from doctor_probes import run_probes

        run_probes(cfg)
    except Exception as exc:  # noqa: BLE001 -- a probe never aborts the doctor run
        print(f"Doctor probes: the check failed: {exc}")

    # Stage 23: style rules — read-only, always-on. Reports each always-on style
    # rule's switch, installed copy, other loading copies and token cost.
    print()
    print("planwise doctor — style rules")
    print()
    try:
        from style_rules import run_style_stage

        run_style_stage(cfg)
    except Exception as exc:  # noqa: BLE001 -- the style stage must never change doctor's exit status
        print(f"Style rules: the check failed: {exc}")

    # Stage 24: consumer read-gate scan — read-only, always-on. Reports each Warn or
    # Critical file under .claude/ and the active plans, and whether a backlog item names it.
    print()
    print("planwise doctor — consumer read-gate scan")
    print()
    try:
        from doctor_read_gate_stage import run_read_gate_stage

        run_read_gate_stage(cfg)
    except Exception as exc:  # noqa: BLE001 -- the read-gate stage must never change doctor's exit status
        print(f"Consumer read-gate scan: the check failed: {exc}")

    # Stage 25: consumer section-citation check — read-only, always-on. Reports each
    # dangling § citation in the consumer's .claude/rules/ against the installed references/.
    print()
    print("planwise doctor — consumer section-citation check")
    print()
    try:
        from doctor_citation_stage import run_section_citation_stage

        run_section_citation_stage(cfg)
    except Exception as exc:  # noqa: BLE001 -- the citation stage must never change doctor's exit status
        print(f"Consumer section-citation check: the check failed: {exc}")

    # Stage 26: lesson resolution keys — read-only, advisory. Reports the open lessons that
    # lack a valid origin: or enforced-by: key, prints origin and check-kind totals, a counts-only landed block, and says when config.yaml declares no check kinds.
    print()
    print("planwise doctor — lesson resolution keys")
    print()
    try:
        from doctor_lesson_keys_stage import run_lesson_keys_stage

        run_lesson_keys_stage(cfg)
    except Exception as exc:  # noqa: BLE001 -- the lesson-keys stage must never change doctor's exit status
        print(f"Lesson resolution keys: the check failed: {exc}")

    # Stage 27: backlog item shape — read-only, advisory. Reports the open item files that
    # drift from the item template: a status outside the valid set, a legacy decision section,
    # an over-cap title, a non-template heading, a missing core section, a Priority/Domain line
    # or footer that differs from the frontmatter, and a non-template frontmatter key.
    print()
    print("planwise doctor — backlog item shape")
    print()
    try:
        from backlog_item_shape import run_item_shape_stage

        run_item_shape_stage(cfg)
    except Exception as exc:  # noqa: BLE001 -- the item-shape stage must never change doctor's exit status
        print(f"Backlog item shape: the check failed: {exc}")

    # Stage 28: estimate drift — read-only, advisory. Reports each declared token figure of
    # the active plans that disagrees with the figure it is meant to equal.
    print()
    print("planwise doctor — estimate drift")
    print()
    try:
        from doctor_estimate_drift_stage import run_estimate_drift_stage

        run_estimate_drift_stage(cfg)
    except Exception as exc:  # noqa: BLE001 -- the estimate-drift stage must never change doctor's exit status
        print(f"Estimate drift: the check failed: {exc}")

    # Stage 29: lesson scripts — read-only, advisory. Reports each drift between a lesson's
    # `scripts:` list and its script folder.
    print()
    print("planwise doctor — lesson scripts")
    print()
    try:
        from doctor_lesson_scripts_stage import run_lesson_scripts_stage

        run_lesson_scripts_stage(cfg)
    except Exception as exc:  # noqa: BLE001 -- the lesson-scripts stage must never change doctor's exit status
        print(f"Lesson scripts: the check failed: {exc}")
    return 0


