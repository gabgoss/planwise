"""config.yaml generation and migration.

Owns InitConfig, the config.yaml.template rendering (generate_config), the
additive --migrate merge (migrate_config), and the small config.yaml
line-edit helpers (plugin_version pin, Token Saver on-flip) that write
through the same parse-checked writer.
"""

import dataclasses
import datetime
import json
import re
import shutil
import subprocess
from enum import Enum
from pathlib import Path

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False


try:
    from config_loader import (
        PROJECT_DIR_DEFAULTS,
        find_context_block,
        find_top_level_block,
        get_feedback_config,
        get_upgrade_config,
        resolve_feedback_dir,
        splice_context_block,
        write_config_checked,
    )
except ImportError:
    # Partial-install tolerance, mirroring the structural_compare guard in rule_divergence.py:
    # a half-synced scripts tree must not kill the whole CLI at import time.
    # Mirrors config_loader.get_upgrade_config()'s conservative defaults.
    def get_upgrade_config(config: dict) -> dict:
        return {
            "customization_handoff": "report",
            "github_issue": False,
            "descope_preserve_paths_edits": True,
        }

    # Mirrors config_loader.get_feedback_config()'s conservative defaults.
    def get_feedback_config(config: dict) -> dict:
        return {
            "enabled": False,
            "repo": "gabgoss/planwise",
            "include_environment": True,
            "drafts": "notify",
        }

    def resolve_feedback_dir(planwise_root, feedback_rel) -> Path:
        # Degraded fallback: no linked-worktree lookup, so a banner names the folder as written.
        return Path(planwise_root) / feedback_rel

    def write_config_checked(config_path, text: str) -> None:
        # Degraded fallback: the post-write parse check lives in config_loader,
        # so a half-synced scripts tree writes unverified rather than failing
        # to start. Same spirit as the no-PyYAML no-op in the real helper.
        Path(config_path).write_text(text, encoding="utf-8")

    def find_context_block(lines: list) -> "tuple[int, int, str] | None":
        # Unlike the two degraded-but-safe fallbacks above, this helper's own
        # job IS config.yaml write correctness. Duplicating (and risking drift
        # from) the block-extent logic here would let a half-synced scripts
        # tree silently rewrite a user's config.yaml with no signal something
        # is wrong. Fail loudly instead — config_loader is a required sibling.
        raise ImportError(
            "config_loader is required for config.yaml context-block editing; "
            "the scripts/ directory appears to be partially installed"
        )

    def splice_context_block(text: str, values: dict) -> str:
        # Same fail-loud rationale as find_context_block above.
        raise ImportError(
            "config_loader is required for config.yaml context-block editing; "
            "the scripts/ directory appears to be partially installed"
        )

    def find_top_level_block(lines: list, key: str) -> "tuple[int, int, str] | None":
        # Same fail-loud rationale as find_context_block above.
        raise ImportError(
            "config_loader is required for config.yaml block editing; "
            "the scripts/ directory appears to be partially installed"
        )

    # The defaults live only in config_loader. Empty here, and unused: every
    # reader of this table calls find_top_level_block first, which raises.
    PROJECT_DIR_DEFAULTS: dict = {}


PLAN_TIER_WINDOWS = {
    "pro": 200000,
    "max": 1000000,
}


# Top-level keys that `--migrate` will copy from config.yaml.template into an
# existing user config when absent. Existing keys are NEVER overwritten — the
# flow is purely additive. Order matches the on-disk layout of the template
# so merged output stays readable. One existing key also gains values:
# merge_lesson_statuses() adds each shipped value that an existing
# `lesson_statuses:` list lacks, because the lessons scripts refuse a status
# the list does not declare. It removes and rewrites nothing.
MIGRATABLE_TOP_LEVEL_KEYS = [
    "plugin_root",
    "plugin_version",   # paired with plugin_root: version pin set on init, bumped by upgrade
    "context",
    "categorization",
    "upgrade",          # HAS_UNIQUE handoff routing + de-scope paths-only-edit policy
    "feedback",         # upstream issue-create block; the template turns posting on
    "lesson_statuses",  # declarative lesson lifecycle vocabulary, paired with `statuses:`
    "plan_statuses",    # Master Plan status vocabulary the plans index generator reads
    "lesson_check_kinds",  # kinds a lesson's enforced-by answer may name; read at run time
    "lessons",          # session-script capture settings read at session close
    "style",            # global always-on style rules install toggles (plain_language, plain_presentation)
    "plan_names",       # length caps of generated plan folder, file and path names
    "review_tier",      # extra code globs for the /code-review tier script
]


# Sub-keys under `context:` that `--migrate` adds to an EXISTING context block.
# The top-level merge above skips `context` whenever the user's config already
# has it (every installed config does), so the sub-keys below would never
# reach an existing install without this nested merge. Each tuple is
# (sub_key, default_value_literal) where the literal is rendered verbatim
# into the YAML line. Existing sub-keys are NEVER overwritten — purely
# additive. Most entries are Token Saver keys; run_layer_stop, plan_authoring,
# plan_auto_run, skip_review and the launch keys are not, but they ride the
# same nested merge since they also live under context:.
MIGRATABLE_CONTEXT_SUBKEYS: list[tuple[str, str]] = [
    ("token_saver", "false"),
    ("token_saver_session_target", "150000"),
    ("token_saver_runner_overhead", "0"),
    ("token_saver_orchestrator_overhead", "0"),
    ("token_saver_context_breakdown", "{}"),
    ("token_saver_overhead_measured_on", '""'),
    # Token Saver extension keys: injection ceiling, calibration range +
    # estimate, orchestrator advisory, session checkpoint. See
    # config_loader.get_token_saver_extension_config for defaults/coercion.
    ("token_saver_injection_ceiling", "40000"),
    ("token_saver_session_start_range", "{min: 0, median: 0, max: 0}"),
    ("token_saver_injected_rules_estimate", "0"),
    ("token_saver_orchestrator_advisory", "measured"),
    ("token_saver_session_checkpoint", "{window: 400000, turns: 194}"),
    ("run_layer_stop", "off"),
    ("plan_authoring", "workflow"),
    ("plan_inline_max_sessions", "1"),
    # The unattended plan chain: both keys default to false.
    ("plan_auto_run", "false"),
    ("skip_review", "false"),
    # The model and effort level of the auto-run launch line.
    ("launch_model", "opus"),
    ("launch_effort", "high"),
    ("auto_run_land", "on"),
    ("auto_run_questions", "leave-open"),
    ("auto_run_decisions", "recommend"),
    ("auto_run_session_cap", "on"),
    ("auto_run_max_sessions", "10"),
    ("release_review", "on"),
    # Last CLI build planwise confirmed this project's harness against. This
    # is consumer-side, mutable state -- NOT a version pin baked into shipped
    # plugin source (see references/verify-against-shipped-artifact.md for why
    # a shipped file citing a specific CLI build goes stale every release).
    # Populated at init, refreshed on every /planwise upgrade; /planwise doctor
    # reports drift against the live CLI but never writes (doctor is
    # read-only throughout). "" is the uncalibrated sentinel.
    ("verified_cli_version", '""'),
    ("verified_cli_version_measured_on", '""'),
]


def _existing_context_subkeys(lines: list[str], start: int, end: int) -> set[str]:
    """Return the set of sub-key names already present in a context block."""
    keys: set[str] = set()
    for k in range(start, end):
        m = re.match(r"^\s+([a-zA-Z_]\w*):", lines[k])
        if m:
            keys.add(m.group(1))
    return keys


def _context_subkeys_delta(before: str, after: str) -> list[str]:
    """Return the context sub-keys present in `after` but not in `before`.

    Used for migrate reporting (which Token Saver sub-keys the nested merge
    added). Order follows MIGRATABLE_CONTEXT_SUBKEYS.
    """
    before_lines = before.split("\n")
    after_lines = after.split("\n")
    before_block = find_context_block(before_lines)
    after_block = find_context_block(after_lines)
    before_keys: set[str] = set()
    after_keys: set[str] = set()
    if before_block is not None:
        h, e, _ = before_block
        before_keys = _existing_context_subkeys(before_lines, h + 1, e)
    if after_block is not None:
        h, e, _ = after_block
        after_keys = _existing_context_subkeys(after_lines, h + 1, e)
    gained = after_keys - before_keys
    return [
        f"context.{k}" for k, _ in MIGRATABLE_CONTEXT_SUBKEYS if k in gained
    ]


def merge_context_subkeys(text: str, token_saver_value: str = "false") -> str:
    """Add any missing Token Saver sub-keys to an existing `context:` block.

    Targeted, comment-preserving, in-place text edit — NOT a yaml round-trip.
    Existing sub-keys are left byte-for-byte untouched (never overwritten), so
    re-running this is idempotent and non-destructive. Returns the text
    unchanged when there is no top-level `context:` block (the caller handles
    the whole-block-add path).

    Delegates locating the block to the shared config_loader editor
    (find_context_block) but keeps this function's own additive-only,
    skip-if-present policy local — the opposite of config_loader's
    splice_context_block, which ALWAYS replaces an existing key.
    token_saver._write_back() rides that replace-if-present policy instead;
    routing this function through it would silently overwrite a user's
    already-calibrated Token Saver values on every --migrate.

    `token_saver_value` overrides the literal written for the `token_saver`
    toggle (so generation can honour --token-saver while migration defaults to
    "false").
    """
    lines = text.split("\n")
    block = find_context_block(lines)
    if block is None:
        return text
    header_idx, end, subkey_indent = block
    existing = _existing_context_subkeys(lines, header_idx + 1, end)

    additions: list[str] = []
    for sub_key, default in MIGRATABLE_CONTEXT_SUBKEYS:
        if sub_key in existing:
            continue
        value = token_saver_value if sub_key == "token_saver" else default
        additions.append(f"{subkey_indent}{sub_key}: {value}")

    if not additions:
        return text

    new_lines = lines[:end] + additions + lines[end:]
    return "\n".join(new_lines)


def merge_lesson_statuses(text: str, shipped: list, declared: object) -> tuple[str, list[str]]:
    """Add each shipped lesson status that an existing `lesson_statuses:` list lacks.

    `shipped` is the template's list and `declared` is the user's parsed value.
    Returns (new_text, added), where `added` lists the names written as
    `lesson_statuses.<value>`, in shipped order. Targeted, comment-preserving,
    in-place text edit, like merge_context_subkeys: each missing value becomes
    one `- value` line after the last item, at that item's indent, and no other
    character changes. A value the project added itself stays. A second run adds
    nothing.

    The item lines are located here, not through find_top_level_block, because
    that helper ends a block at a list item in column 0, which is a valid form.

    Returns the text unchanged, with nothing added, for an absent key, an empty
    list, an inline `[a, b]` list, and any list whose lines do not match the
    parsed value one to one. backfill_lesson_statuses() names the values such a
    list still lacks.
    """
    if not isinstance(declared, list) or not declared:
        return text, []
    missing = [value for value in shipped if value not in declared]
    if not missing:
        return text, []

    lines = text.split("\n")
    header_idx = next(
        (i for i, line in enumerate(lines) if re.match(r"^lesson_statuses:\s*(?:#.*)?$", line)),
        None,
    )
    if header_idx is None:
        return text, []

    indent: str | None = None
    last_item = header_idx
    count = 0
    for i in range(header_idx + 1, len(lines)):
        line = lines[i]
        if line.strip() == "" or line.lstrip().startswith("#"):
            continue
        item = re.match(r"^(\s*)-\s+\S", line)
        if item is None:
            if line[0].isspace():
                return text, []  # a value that spans lines: no safe insertion point
            break
        if indent is None:
            indent = item.group(1)
        elif item.group(1) != indent:
            return text, []
        last_item = i
        count += 1
    if indent is None or count != len(declared):
        return text, []

    additions = [f"{indent}- {value}" for value in missing]
    merged = "\n".join(lines[: last_item + 1] + additions + lines[last_item + 1 :])
    return merged, [f"lesson_statuses.{value}" for value in missing]


def merge_project_subkeys(text: str, planwise_root: str) -> tuple[str, list[str]]:
    """Add any missing path keys to an existing `project:` block.

    Returns (new_text, added) where `added` lists the `project.<key>` names
    written, in the order planwise_root, plans_dir, backlog_dir. Targeted,
    comment-preserving, in-place text edit, like merge_context_subkeys: an
    existing key is never overwritten, and a second run adds nothing, so the
    text comes back byte-identical. A key counts as present when its line
    exists at the block's own sub-key indent, whatever its value.

    The values written are the ones the config loader already resolves for an
    absent key (PROJECT_DIR_DEFAULTS), plus the folder that holds this
    config.yaml for `planwise_root`, so the edit changes no behavior. Three
    keys are left out on purpose. `feedback_dir` has its own backfill that
    points at an existing legacy folder. `lessons_dir` has no default, and an
    absent key means the lessons stages are skipped. `archive_dir` is optional
    and derives from `backlog_dir`.

    Returns the text unchanged, with nothing added, when there is no
    top-level `project:` block in the multi-line form. Creating the block is
    outside this function.
    """
    lines = text.split("\n")
    block = find_top_level_block(lines, "project")
    if block is None:
        return text, []
    header_idx, end, subkey_indent = block

    wanted = {
        "planwise_root": planwise_root,
        "plans_dir": PROJECT_DIR_DEFAULTS["plans_dir"],
        "backlog_dir": PROJECT_DIR_DEFAULTS["backlog_dir"],
    }
    additions: list[str] = []
    added: list[str] = []
    for key, value in wanted.items():
        present = any(
            re.match(rf"^{re.escape(subkey_indent)}{re.escape(key)}:", lines[k])
            for k in range(header_idx + 1, end)
        )
        if present:
            continue
        additions.append(f'{subkey_indent}{key}: "{value}"')
        added.append(f"project.{key}")

    if not additions:
        return text, []
    return "\n".join(lines[:end] + additions + lines[end:]), added


def backfill_project_dirs(cfg: "InitConfig", config_path: Path) -> str | None:
    """Backfill missing `project` path keys into the config on disk.

    Runs on every upgrade path that reaches an existing config, and on
    `init --migrate`, because `project` is not one of MIGRATABLE_TOP_LEVEL_KEYS
    and migrate_config() never touches it. Writes through the parse-checked
    writer only when merge_project_subkeys() added something, so a config that
    already has the keys is left byte-identical. Returns one line to print
    naming the keys added, or None when nothing was added.
    """
    if not config_path.is_file():
        return None
    text = config_path.read_text(encoding="utf-8")
    merged, added = merge_project_subkeys(text, cfg.planwise_root)
    if not added:
        return None
    write_config_checked(config_path, merged)
    return (
        f"Project directories: added {', '.join(added)} to {config_path.name} "
        "(the folders this project already resolves to by default)."
    )


def missing_lesson_statuses(plugin_root: Path, config: dict) -> list:
    """The shipped lesson statuses that a declared `lesson_statuses:` list lacks.

    `config` is the parsed project config. Returns an empty list when nothing is
    missing, when the key is absent or holds no list (the lessons scripts then
    use the shipped set), and when the template cannot be read. The upgrade card
    calls this too, so its "Nothing to do" answer and the writer agree.
    """
    declared = config.get("lesson_statuses") if isinstance(config, dict) else None
    template_path = plugin_root / "config.yaml.template"
    if not HAS_YAML or not isinstance(declared, list) or not template_path.is_file():
        return []
    block = extract_top_level_block(template_path.read_text(encoding="utf-8"), "lesson_statuses")
    shipped = (yaml.safe_load(block) or {}).get("lesson_statuses") if block else None
    return [value for value in shipped or [] if value not in declared]


def backfill_lesson_statuses(cfg: "InitConfig", config_path: Path) -> str | None:
    """Add missing shipped lesson statuses to the config on disk, or name them.

    Runs on every upgrade path that reaches an existing config, and on
    `init --migrate`. migrate_config() already merged the list on the paths that
    run it, so there this call only reports. A re-run at a current version pin
    skips migrate_config(), so there this call does the merge.

    Returns one line to print, or None when nothing is missing. The line names
    the values added, or the values to add by hand when the list has a form that
    merge_lesson_statuses() does not edit, which includes an empty list.
    """
    if not HAS_YAML or not config_path.is_file():
        return None
    text = config_path.read_text(encoding="utf-8")
    config = yaml.safe_load(text)
    missing = missing_lesson_statuses(cfg.plugin_root, config)
    if not missing:
        return None
    merged, added = merge_lesson_statuses(text, missing, config["lesson_statuses"])
    if added:
        write_config_checked(config_path, merged)
        return f"Lesson statuses: added {', '.join(added)} to {config_path.name}."
    return (
        f"Lesson statuses: {config_path.name} lacks {', '.join(missing)}, and its "
        "`lesson_statuses:` list has a form this step does not edit. Add each value by hand."
    )


def extract_top_level_block(text: str, key: str) -> str | None:
    """Return the raw text of the top-level `key:` block in `text`, or None.

    Locates the unindented `{key}:` line and captures through to the line before
    the next top-level construct (any unindented non-blank line, comment lines
    included — a column-0 comment introduces the block BELOW it, so it belongs
    to the next key). Trailing blank lines are trimmed off the captured block.

    The contiguous run of comment lines immediately above the key is carried
    with the block so the template's hand-authored commentary travels with the
    key it documents. One exception: a run that reaches line 0 is the FILE
    header, not a block comment, and is dropped — the destination file already
    has its own header.

    Used by the migrate merge to splice a missing key into the user's config as
    text, so no part of the user's file is ever re-emitted through a YAML dumper.
    """
    lines = text.split("\n")
    start = None
    for i, line in enumerate(lines):
        if re.match(rf"^{re.escape(key)}:", line):
            start = i
            break
    if start is None:
        return None

    end = len(lines)
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if line.strip() == "":
            continue
        if re.match(r"^\s", line):
            continue
        end = j
        break

    # Trim trailing blank lines and any comment run that introduces the next key.
    while end - 1 > start:
        prev = lines[end - 1]
        if prev.strip() == "" or prev.lstrip().startswith("#"):
            end -= 1
        else:
            break

    head = start
    while head - 1 >= 0 and lines[head - 1].lstrip().startswith("#"):
        head -= 1
    if head == 0:
        # The comment run runs to the top of the file — that is the file header.
        head = start

    return "\n".join(lines[head:end])


class ConfigResult(Enum):
    CREATED = "created"
    SKIPPED_EXISTS = "skipped_exists"
    SKIPPED_NO_TEMPLATE = "skipped_no_template"
    SKIPPED_NO_YAML = "skipped_no_yaml"
    CREATED_FROM_DEFAULT = "created_from_default"
    SKIPPED_BAD_CONFIG = "skipped_bad_config"


@dataclasses.dataclass
class InitConfig:
    project_name: str
    project_root: Path
    plugin_root: Path
    planwise_root: str = "planwise"
    plans_dir: str = "Plans"
    backlog_dir: str = "Backlog"
    lessons_dir: str = "LessonsLearned"
    feedback_dir: str = "Feedback/Feedback-Drafts"
    install_scope: str = "project"
    plan_tier: str = "pro"
    plugin_version: str = "0.0.0"
    token_saver: bool = False
    feedback_drafts: str | None = None
    feedback_enabled: bool | None = None  # True writes true, False writes false, None keeps the file's value
    no_calibrate: bool = False
    allow_build_plan: bool = False  # True adds the plan build tool to permissions.allow in the settings file

    @property
    def context_window(self) -> int:
        return PLAN_TIER_WINDOWS[self.plan_tier]


def get_plugin_root() -> Path:
    """Return the plugin root (parent of scripts/)."""
    return Path(__file__).resolve().parent.parent


def read_plugin_version(plugin_root: Path) -> str:
    """Read the plugin version from .claude-plugin/plugin.json.

    Returns the version string. Falls back to "0.0.0" if the file is
    missing or malformed — callers use this as the "unknown / never pinned"
    sentinel so the upgrade flow treats the project as pre-versioning.
    """
    plugin_json = plugin_root / ".claude-plugin" / "plugin.json"
    try:
        data = json.loads(plugin_json.read_text(encoding="utf-8"))
        return str(data.get("version", "0.0.0"))
    except (FileNotFoundError, json.JSONDecodeError):
        return "0.0.0"


def probe_cli_version(timeout: float = 5.0) -> str:
    """Best-effort probe of the running Claude Code CLI's version via `claude --version`.

    Returns the parsed `MAJOR.MINOR.PATCH` string, or "" when the `claude`
    binary cannot be resolved/invoked or its output doesn't parse -- callers
    treat "" as the same uncalibrated sentinel the Token Saver measurement
    fields already use. Never raises: any probe failure (missing binary,
    timeout, non-zero exit, unparseable output) degrades to the sentinel
    rather than aborting the caller's init/upgrade run.

    Candidates are tried in order: the path `shutil.which` resolves for
    `claude`, then for `claude.cmd`, then for `claude.exe`, then the bare name
    `claude`. On Windows the CLI is often an npm `.cmd` shim that `subprocess`
    cannot start by its bare name, so each name is resolved to a full path
    first. A candidate that cannot be run, or whose output does not parse,
    moves on to the next one.
    """
    candidates: list[str] = []
    for name in ("claude", "claude.cmd", "claude.exe"):
        path = shutil.which(name)
        if path and path not in candidates:
            candidates.append(path)
    candidates.append("claude")
    for candidate in candidates:
        try:
            result = subprocess.run(
                [candidate, "--version"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        match = re.search(r"\b(\d+\.\d+\.\d+)\b", result.stdout or "")
        if match:
            return match.group(1)
    return ""


def refresh_verified_cli_version(config_path: Path) -> str:
    """Probe the live CLI version and write it into `context.verified_cli_version`.

    Targeted text splice via config_loader.splice_context_block (comment-
    preserving, never a YAML round-trip), written through the parse-checked
    writer. A no-op when the probe returns "" (claude binary not resolvable) —
    an unprobeable environment must never clobber an already-recorded value
    with the uncalibrated sentinel.

    Returns the probed version ("" on probe failure, or when there is no
    `context:` block to nest under) so callers can report what happened
    without re-probing.

    Called from /planwise init (fresh population) and /planwise upgrade
    (refresh on every run, mirroring _apply_feedback_dir's both-exits
    placement). /planwise doctor never calls this — doctor is read-only
    throughout and only reports drift against this value.

    A config with no top-level `context:` block (a minimal/legacy config that
    predates it, or a config generate_config()/migrate_config() has not yet
    seeded) is left untouched — this helper only REFRESHES an already-present
    block, it never creates one. splice_context_block's own "append when
    absent" fallback assumes an existing context: block to insert relative to
    and inserts at end-of-file otherwise, producing an unindented, unparented
    mapping that fails to parse. Mirrors _flip_token_saver_on's existing
    "key absent -> silent no-op" contract rather than that failure mode.
    """
    version = probe_cli_version()
    if not version:
        return ""
    text = config_path.read_text(encoding="utf-8")
    if find_context_block(text.split("\n")) is None:
        return ""
    text = splice_context_block(text, {
        "verified_cli_version": f'"{version}"',
        "verified_cli_version_measured_on": f'"{datetime.datetime.now().astimezone().date().isoformat()}"',
    })
    write_config_checked(config_path, text)
    return version


def generate_config(cfg: InitConfig) -> tuple[ConfigResult, str]:
    """Generate config.yaml from template. Returns (status, path)."""
    template_path = cfg.plugin_root / "config.yaml.template"
    config_rel = f"{cfg.planwise_root}/config.yaml"
    dst = cfg.project_root / cfg.planwise_root / "config.yaml"

    try:
        content = template_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ConfigResult.SKIPPED_NO_TEMPLATE, config_rel

    content = content.replace("{plugin-root}", str(get_plugin_root()).replace("\\", "/"))
    content = content.replace("{project-name}", cfg.project_name)
    content = content.replace("{install-scope}", cfg.install_scope)
    content = content.replace("{planwise-root}", cfg.planwise_root)
    content = content.replace("{plans-dir}", cfg.plans_dir)
    content = content.replace("{backlog-dir}", cfg.backlog_dir)
    content = content.replace("{lessons-dir}", cfg.lessons_dir)
    content = content.replace("{feedback-dir}", cfg.feedback_dir)
    content = content.replace("{plan-tier}", cfg.plan_tier)
    content = content.replace("{context-window}", str(cfg.context_window))
    content = content.replace("{plugin-version}", cfg.plugin_version)
    content = content.replace("{token-saver}", "true" if cfg.token_saver else "false")

    # Ensure the six Token Saver sub-keys are present even if the shipped
    # template predates them (older template, or a fixture without them) —
    # the nested merge is additive and respects the --token-saver toggle.
    content = merge_context_subkeys(
        content, token_saver_value="true" if cfg.token_saver else "false"
    )

    try:
        with open(dst, "x", encoding="utf-8") as f:
            f.write(content)
    except FileExistsError:
        return ConfigResult.SKIPPED_EXISTS, config_rel

    # Same invariant the editing writers hold: never leave an unparseable config
    # on disk. Exclusive-create mode means the file is ours and did not exist a
    # moment ago, so the rollback is simply to remove it — the caller sees a
    # loud failure instead of an init that "succeeded" into a broken file.
    if HAS_YAML:
        try:
            yaml.safe_load(dst.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            dst.unlink(missing_ok=True)
            raise RuntimeError(
                f"{dst}: rendered config does not parse as YAML — the file was removed. "
                f"Parser said: {exc}"
            ) from exc
    return ConfigResult.CREATED, config_rel


def migrate_config(cfg: InitConfig) -> tuple[str, list[str], list[str]]:
    """Merge missing top-level keys from config.yaml.template into the user's config.

    Idempotent. Existing top-level keys are NEVER overwritten. Two existing
    blocks are filled in place: `context:` gains missing sub-keys, and
    `lesson_statuses:` gains missing shipped values. Reports both the keys that
    were added and the keys that were already present so the caller can build a
    Step 10 banner section. An added status is reported as
    `lesson_statuses.<value>`.

    Returns (config_path_str, added_keys, present_keys).
    Raises FileNotFoundError when the user's config is absent (run /planwise
    init before --migrate).
    """
    if not HAS_YAML:
        raise RuntimeError(
            "PyYAML is required for --migrate. Install with `pip install pyyaml`."
        )

    config_path = cfg.project_root / cfg.planwise_root / "config.yaml"
    if not config_path.exists():
        raise FileNotFoundError(
            f"{config_path} does not exist — run /planwise init before --migrate."
        )

    template_path = cfg.plugin_root / "config.yaml.template"
    template_text = template_path.read_text(encoding="utf-8")

    # Render template placeholders before parsing so the merged values are
    # concrete (e.g., `context_window: 200000` instead of `{context-window}`).
    template_text = template_text.replace("{plugin-root}", str(cfg.plugin_root).replace("\\", "/"))
    template_text = template_text.replace("{project-name}", cfg.project_name)
    template_text = template_text.replace("{install-scope}", cfg.install_scope)
    template_text = template_text.replace("{planwise-root}", cfg.planwise_root)
    template_text = template_text.replace("{plans-dir}", cfg.plans_dir)
    template_text = template_text.replace("{backlog-dir}", cfg.backlog_dir)
    template_text = template_text.replace("{lessons-dir}", cfg.lessons_dir)
    template_text = template_text.replace("{feedback-dir}", cfg.feedback_dir)
    template_text = template_text.replace("{plan-tier}", cfg.plan_tier)
    template_text = template_text.replace("{context-window}", str(cfg.context_window))
    template_text = template_text.replace("{plugin-version}", cfg.plugin_version)
    # Migration is toggle-neutral: a whole-block add lands the engine OFF, matching
    # the nested-merge default below. The --token-saver flag is applied afterwards
    # by the separate flip step, so rendering it here would double-apply it.
    template_text = template_text.replace("{token-saver}", "false")

    template_data = yaml.safe_load(template_text) or {}
    user_text = config_path.read_text(encoding="utf-8")
    user_data = yaml.safe_load(user_text) or {}

    if not isinstance(user_data, dict) or not isinstance(template_data, dict):
        # RuntimeError, not TypeError: the artifact_upgrade CLI's migrate-phase
        # handler catches this call's failures as (FileNotFoundError, RuntimeError).
        raise RuntimeError(f"{config_path} is not a YAML mapping — cannot merge.")  # noqa: TRY004

    added: list[str] = []
    present: list[str] = []
    for key in MIGRATABLE_TOP_LEVEL_KEYS:
        if key in template_data and key not in user_data:
            added.append(key)
        elif key in user_data:
            present.append(key)

    # Runs before the branches below, so both write its result.
    base_text, statuses_added = merge_lesson_statuses(
        user_text,
        template_data.get("lesson_statuses") or [],
        user_data.get("lesson_statuses"),
    )

    if not added:
        # No top-level keys to add — but an existing `context:` block may still
        # be missing the Token Saver sub-keys. Do a targeted, comment-preserving
        # nested merge directly on the user's file text (NO yaml round-trip, so
        # comments/order survive and re-running stays byte-for-byte idempotent).
        merged_text = merge_context_subkeys(base_text)
        if merged_text != user_text:
            write_config_checked(config_path, merged_text)
            sub_added = _context_subkeys_delta(user_text, merged_text)
            added.extend(sub_added)
            added.extend(statuses_added)
        return str(config_path), added, present

    # Adding a key is the SAME targeted, comment-preserving text edit as the
    # branch above — each missing key's block is spliced onto the user's own
    # file text. The user's bytes are never round-tripped through a YAML dumper:
    # a whole-file re-emit rewrites every value in the dumper's default style
    # (collapsing inline flow mappings and inline lists into multi-line blocks)
    # and destroys every interior comment. That reflow is not merely cosmetic —
    # the targeted line editor that later writes the measured context values
    # matches a key's value on ONE line, so a value reflowed into a block
    # mapping is left with orphaned children and the file stops parsing.
    #
    # Each block is lifted from the rendered template as TEXT, so the template's
    # own layout and commentary come across intact. A key that cannot be located
    # as text falls back to a dump of THAT KEY'S BLOCK ONLY.
    merged_text = base_text
    for key in added:
        block = extract_top_level_block(template_text, key)
        if block is None:
            block = yaml.safe_dump(
                {key: template_data[key]},
                sort_keys=False,
                default_flow_style=False,
                indent=2,
                allow_unicode=True,
            ).rstrip("\n")
        merged_text = merged_text.rstrip("\n") + "\n\n" + block + "\n"

    # The whole-block-add path (context copied from the template) may still
    # lack the Token Saver sub-keys when the shipped template predates them —
    # backfill them into the freshly-appended block so every migrate target
    # ends up with the full surface.
    merged_text = merge_context_subkeys(merged_text)

    write_config_checked(config_path, merged_text)
    return str(config_path), added + statuses_added, present


def _bump_plugin_version(config_path: Path, new_version: str) -> None:
    """Update the plugin_version: line in config.yaml in-place, preserving formatting.

    Prefers a line-level edit over PyYAML round-trip so the user's comment
    layout is preserved. Falls back to appending the key as text if the line
    isn't found (e.g., legacy config that never got the migrate-added key) —
    never a whole-file re-emit, which would drop every interior comment and
    reflow every inline flow value. Both paths write through the parse-checked
    writer, so a bad edit is rolled back instead of bricking the config.
    """
    text = config_path.read_text(encoding="utf-8")
    pattern = re.compile(r'^(\s*plugin_version:\s*)("[^"]*"|\S+)\s*$', re.MULTILINE)
    if pattern.search(text):
        new_text = pattern.sub(rf'\1"{new_version}"', text)
        write_config_checked(config_path, new_text)
        return
    # Fallback — append the key as text after the existing top-level set.
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        # RuntimeError, not TypeError: consistent with this module's sibling
        # YAML-mapping guards above.
        raise RuntimeError(f"{config_path} is not a YAML mapping — cannot pin version.")  # noqa: TRY004
    write_config_checked(
        config_path,
        text.rstrip("\n") + f'\n\nplugin_version: "{new_version}"\n',
    )


def _flip_token_saver_on(config_path: Path) -> bool:
    """Flip `token_saver: false` to `true` in the config, comment-preserving.

    Targets the bare `token_saver:` key only — never touches `token_saver_*`
    measured lines (they have a different key suffix before the colon).
    Only flips false -> true; an existing `true` is a no-op and is never
    reverted to false. Idempotent: re-running on an already-true config
    returns False without writing the file.

    Returns True when the value was changed, False when it was already true
    or the key was absent (so the caller can decide whether to print a banner).
    """
    text = config_path.read_text(encoding="utf-8")
    # The pattern anchors on line boundaries (MULTILINE) and matches exactly
    # `token_saver:` followed by optional whitespace, the literal `false`, and
    # an optional trailing inline comment. `token_saver_session_target:` etc.
    # cannot match because the underscore separator comes before the colon.
    pattern = re.compile(
        r'^(\s*token_saver:[ \t]*)false([ \t]*(?:#[^\n]*)?)$',
        re.MULTILINE,
    )
    if not pattern.search(text):
        return False
    new_text = pattern.sub(r'\g<1>true\g<2>', text)
    write_config_checked(config_path, new_text)
    return True


def drafts_key_state(config: dict) -> str:
    """`no-block`, `absent` or `set` for the raw `feedback.drafts` key. Pure: reads the parsed mapping only.

    The loader's get_feedback_config defaults an absent key to notify, so it cannot answer this
    question. A YAML boolean (an unquoted `off` or `on`) counts as set. The upgrade card and the
    upgrade writer both call this one function on the mapping they already hold.
    """
    block = config.get("feedback") if isinstance(config, dict) else None
    if not isinstance(block, dict):
        return "no-block"
    return "set" if "drafts" in block else "absent"


# One sentence in both banner variants: it describes feedback.enabled, not the drafts switch.
_POSTING_LINE = ("  posting follows feedback.enabled: an interactive run asks first, and Auto Mode, backlog loop "
                 "and harvest runs post once a privacy check passes")


def _drafts_banner(value: str, answered: bool, enabled_set: str | None, *,
                   planwise_root: str, feedback_dir: str, plugin_root: Path,
                   main_folder: Path | None = None) -> str:
    """`enabled_set` is the `feedback.enabled` value this run wrote (`true` or `false`), or None.

    `main_folder` is the main checkout's drafts folder, passed only from a linked worktree.
    """
    source = "answered" if answered else "default, no answer given"
    flipped = f"{enabled_set} (set this run)" if enabled_set else "unchanged"
    config = f"{planwise_root}/config.yaml"
    where = f"{planwise_root}/{feedback_dir}/"
    if main_folder is not None:
        where += f" in the main checkout ({main_folder.as_posix()})"
    keys = f"  feedback.drafts: {value} ({source}); feedback.enabled: {flipped}\n"
    if value == "off":
        return (
            f"Feedback drafting: OFF — Claude will not save local feedback drafts under "
            f"{where}\n"
            f"{_POSTING_LINE}\n"
            + keys
            + f"  turn it on: set feedback.drafts: notify (or quiet) in {config}"
        )
    return (
        f"Feedback drafting: ON — Claude may now save local feedback drafts under "
        f"{where}\n"
        f"{_POSTING_LINE}\n"
        + keys
        + f"  turn it off: set feedback.drafts: off in {config}, or run\n"
        f'    python "{plugin_root.as_posix()}/scripts/feedback_drafts.py" disable-drafts '
        f'--config "{config}"'
    )


def _apply_feedback_keys(config_path: Path, state_before: str, drafts: str | None, enabled: bool | None, *,
                         planwise_root: str, feedback_dir: str, plugin_root: Path,
                         real_upgrade: bool = False) -> list[str]:
    """Splice the flagged `feedback.drafts` / `feedback.enabled` values and backfill a missing drafts key.

    `enabled` is True to write `true`, False to write `false`, and None to leave the key as it is.
    Reuses the feedback_drafts splice, so only the named lines change and comments survive.
    `state_before` is drafts_key_state of the config as it stood before this run. Returns the
    lines to print: one `feedback.{key}: {old} -> {new}` per changed key when the key was already
    set, or the one-entry banner when it was not and a key was written or `real_upgrade` is true.
    A refused edit, or a write the filesystem rejects, leaves the file as it was, prints one warning
    to stderr and returns no lines, so the caller's upgrade carries on.
    """
    import sys

    import feedback_drafts  # deferred: keeps this module free of an import-time edge into the feedback script

    text = config_path.read_text(encoding="utf-8")
    new_text = text
    changes: list[tuple[str, str, str]] = []

    def splice(key: str, value: str) -> None:
        nonlocal new_text
        updated, old = feedback_drafts._set_feedback_scalar(
            new_text, key, value, lambda raw: feedback_drafts._unquote(raw).lower() == value)
        if updated != new_text:
            changes.append((key, old, value))
            new_text = updated

    def refuse(exc: Exception) -> list[str]:
        print(f"Warning: feedback keys left unchanged: {' '.join(str(exc).split())}", file=sys.stderr)
        return []

    refusals = (ValueError, yaml.YAMLError) if HAS_YAML else (ValueError,)
    parsed = None
    try:
        if drafts is not None:
            splice("drafts", drafts)
        if enabled is not None:
            splice("enabled", "true" if enabled else "false")
        # Backfill notify into a block that has no drafts key: one that was already there, or one a
        # flagged splice just created. Leaving the key out would make the next run ask and announce again.
        if drafts is None and (state_before == "absent" or (state_before == "no-block" and changes)):
            splice("drafts", "notify")
        if HAS_YAML:
            parsed = yaml.safe_load(new_text)
    except refusals as exc:
        return refuse(exc)

    if changes:
        try:
            write_config_checked(config_path, new_text)
        except (OSError, RuntimeError) as exc:  # RuntimeError covers the checked writer's rollback error
            return refuse(exc)
    if state_before == "set":
        return [f"feedback.{key}: {old} -> {new}" for key, old, new in changes]
    if not changes and not real_upgrade:
        return []

    # Read the value back through the loader's normalization, so the banner agrees with what runs.
    value = get_feedback_config(parsed)["drafts"] if isinstance(parsed, dict) else (drafts or "notify")
    enabled_set = next((new for key, _, new in changes if key == "enabled"), None)
    # A linked worktree keeps its drafts in the main checkout, so name that folder there.
    folder = resolve_feedback_dir(config_path.parent, feedback_dir)
    return [_drafts_banner(value, drafts is not None, enabled_set,
                           planwise_root=planwise_root, feedback_dir=feedback_dir, plugin_root=plugin_root,
                           main_folder=folder if folder != config_path.parent / feedback_dir else None)]

