#!/usr/bin/env python3
"""Run-state writer for `/planwise backlog` loop mode.

The loop triages one backlog item per session. This script owns the run file
that carries the loop across sessions: `{backlog_dir}/Backlog-Runs/{YYYYMMDD-HHMMSS}.json`,
one file per run, never overwritten. It is the only writer of that file. The
contract (questions, per-iteration steps, the marker line) lives in
`handlers/backlog-Part-2-LoopMode.md`.

Subcommands, each printing short human lines and then ONE final line that is a
single-line JSON object:

  --init     build the queue from the open backlog and write a new run file;
             with --dry-run, print the same report and write nothing
  --next     pop the next still-selectable item and make it `current`
  --mark     record a phase, or the closing outcome, for an item. A SKIPPED
             outcome restores the item's pre-loop status; with --decision it
             also writes one `### Q{n}.` block under `## Open Questions` in
             the item file (`backlog_questions.append_question`); a retry in
             the same run writes nothing. With
             --needs-plan it marks the item `needs_plan: true`. A COMPLETE
             outcome with --resolution-file appends the close record to the
             item file, and records an unattended close only when the run
             never marked the item acting or verifying. A CLOSED outcome records a close the
             user decided in an answered question; the handler sets the item's status first.
             An item with a `# user-run:` check that no answer records cannot be marked
             COMPLETE. AWAITING_CHECK holds it: the mark writes each check as its own
             `### Q` block and leaves the item's status as it is. A phase mark lists
             such checks under `pending_checks`. The script sees only that a result was
             recorded. The handler reads whether the check passed.
             --refined, alone, records the refine outcome;
             --check with --exit, alone, records one verify command's result
  --boundary print the marker line the hooks module watches for
  --end      close the run and print the cross-run summary
  --status   print one run's record, or list every run

Exit codes: 0 ok, 1 usage or config error, 2 run file missing or unparseable
(the file is never touched on this path), 3 ambiguous resume (`current` is in
phase `acting` or `verifying` with no outcome; nothing is written).

`Backlog-Runs/` holds `.json` only. Every backlog reader globs `*.md` at the
top level, so the folder is never read as an item.
"""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

# Import shared helpers from the sibling scripts
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from backlog_questions import (
    QUESTION_APPENDED,
    QuestionError,
    append_question,
    check_question_target,
    validate_question_text,
)
from config_loader import load_config
from constants import CLOSED_STATUSES, HOLD_STATUSES, OPEN_STATUSES
from item_shape import USER_CHECK_LABEL, _reads_true
from markdown_parser import normalize_id
from parse_backlog import (
    FilterCriteria,
    _enumerate_generated_files,
    _index_naming,
    _read_backlog_items,
    blocking_rows_map,
    collect_archived_closed_ids,
    duplicate_row_ids,
    duplicate_row_ids_message,
    filter_items,
    open_blocker_map,
    order_with_blockers,
)
from reconcile_common import read_text_preserving_newlines
from scoped_rules import (
    RULE_SCOPES_KEY,
    VERDICT_PLACEMENT,
    fence_left_open,
    load_rule_scopes,
    loop_sections,
)
from score_backlog import (
    _read_hub_family_items,
    compute_item_shape,
    compute_route_signals,
    get_first_file_path,
    load_scored_items,
    read_item_frontmatter,
    ready_to_close_block,
)
from update_backlog import (
    RESOLUTION_HEADING,
    ResolutionFileError,
    _find_items_by_id,
    append_resolution_section,
    read_resolution_file,
    set_frontmatter_key,
    sync_yaml_status,
)

MARKER_FORMAT = "BACKLOG LOOP: run={run} done={done} remaining={remaining} state={state}"

SCHEMA_VERSION = 1
RUNS_DIRNAME = "Backlog-Runs"
EXIT_OK = 0
EXIT_USAGE = 1
EXIT_RUN_FILE = 2
EXIT_AMBIGUOUS = 3

PHASES = ("selected", "acting", "verifying")
# A built item whose `# user-run:` check has no recorded result. It stays open.
AWAITING_CHECK = "AWAITING_CHECK"
OUTCOMES = ("COMPLETE", "NOT_STARTED", "SKIPPED", "CLOSED", AWAITING_CHECK)
# Heads the held checks in the end summary.
AWAITING_HEADING = "Built, waiting for your check"
EXCLUDED_REASON = "plans deferred in loop mode"
NO_LONGER_SELECTABLE = "no-longer-selectable"
# At its turn the item still waits for a blocker that has not closed.
BLOCKER_OPEN_NOTE = "blocker-open"
# Heads the blocked items a mode `all` or `n` run leaves out, at init and at end.
WAITING_HEADING = "Waiting (a blocker is not in this run):"
NO_ELIGIBLE = "No eligible items for the loop."
DECISION_HEADING = "## Loop Decision Needed"
REFINE_OUTCOMES = ("REFINED", "QUESTIONS", "ALREADY_MET", "DECOMPOSE", "NEEDS_PLAN")
# An unrefined default-branch Route C item past the --refine-max cap.
NEEDS_REFINE_REASON = "needs refine"
NEEDS_PLAN_NOTE = "marked for a planning session"
NEEDS_PLAN_REASON = NEEDS_PLAN_NOTE
# A ready plan names the item in its Resolves field, and `/planwise run` closeout closes it.
PLANNING_STATUS = "PLANNING"
PLANNING_REASON = "owned by a plan (status PLANNING)"
OPEN_QUESTIONS_REASON = "open questions unanswered"
OPEN_QUESTIONS_NOTE = "open-questions-unanswered"
# The item still carries a legacy `## Loop Decision Needed` section.
DECISION_PENDING_REASON = "decision pending"
DECISION_PENDING_HINT = "decision pending: run scripts/backlog_questions.py --fold, then --answer each question"
# The item's scoped-rule verdict is `placement`: a human decides where a file goes,
# and its hint names both ways to approve the path.
PLACEMENT_REASON = "placement"
PLACEMENT_HINT = (
    "placement: confirm the destination in an interactive /planwise backlog <id> run, or run "
    "scripts/update_backlog.py --id <id> --approve-placement PATH (scripts/score_backlog.py --route --id <id> "
    "lists PATH). Either approval writes placement_approved. An answer under ## Open Questions does not clear "
    "placement, and a loop-decision question there still needs its own answer."
)
# A run built the item and wrote its `# user-run:` check as a question that has no answer yet.
AWAITING_CHECK_REASON = "built, waiting for your check"
# The disposition of a decomposed parent whose sub-items are all closed, and of a built item
# whose user checks are all recorded: the handler proves the item's own criteria, then closes
# it or skips it. Nothing is built.
CLOSE_DISPOSITION = "close"
# What a person does to clear each exclusion, one `{reason}: {action}` line per reason
# constant. The report, the JSON line and the run file carry each line once, by reason.
CLEARING_ACTIONS = {
    EXCLUDED_REASON: (
        f"{EXCLUDED_REASON}: triage the item in an interactive /planwise backlog <id> run, which designs it in "
        "plan mode or marks it for a planning session"
    ),
    NEEDS_REFINE_REASON: (
        f"{NEEDS_REFINE_REASON}: run /planwise backlog --refine <id>, or start the loop with a higher --refine-max"
    ),
    NEEDS_PLAN_REASON: (
        f"{NEEDS_PLAN_REASON}: run /planwise plan for the item, and name the item in the plan's Resolves field"
    ),
    PLANNING_REASON: f"{PLANNING_REASON}: run that plan with /planwise run, whose closeout closes the item",
    OPEN_QUESTIONS_REASON: f"{OPEN_QUESTIONS_REASON}: run /planwise backlog --answer <id>",
    DECISION_PENDING_REASON: DECISION_PENDING_HINT,
    PLACEMENT_REASON: PLACEMENT_HINT,
    AWAITING_CHECK_REASON: (
        f"{AWAITING_CHECK_REASON}: run the check named in the item's User check question, then record the result "
        "with /planwise backlog --answer <id>"
    ),
}
CLEARING_HEADING = "To clear an exclusion:"
USER_INPUT_NOTE = "USER INPUT NEEDED: see ## Open Questions in the item file"
ACTIONS = ("init", "next", "mark", "boundary", "end")


class LoopExit(Exception):
    """A command-level failure: the exit code, the message, extra JSON keys."""

    def __init__(self, code: int, message: str, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


# ---------------------------------------------------------------------------
# Output and time helpers
# ---------------------------------------------------------------------------


def emit(lines: list[str], payload: dict) -> None:
    """Print the human lines, then the one final single-line JSON object."""
    for line in lines:
        print(line)
    print(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def run_id_now() -> str:
    """The run id for a run starting now: local time, `YYYYMMDD-HHMMSS`."""
    return datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")


def allocate_run_path(runs_dir: Path) -> tuple[str, Path]:
    """Return `(run_id, path)` for a new run file that does not exist yet.

    A second run in the same second gets `-2`, a third `-3`, so no run file is
    ever overwritten. The name is claimed by creating an empty file
    exclusively, so two concurrent `--init` calls cannot take the same name.
    `save_run` then replaces the empty file with the run record.
    """
    base = run_id_now()
    run_id = base
    counter = 1
    while True:
        path = runs_dir / f"{run_id}.json"
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            counter += 1
            run_id = f"{base}-{counter}"
            continue
        return run_id, path


def state_text(path: Path) -> str:
    """The absolute run-file path with forward slashes on every platform."""
    return str(path.resolve()).replace("\\", "/")


# ---------------------------------------------------------------------------
# Run file I/O
# ---------------------------------------------------------------------------


def runs_dir_of(config: dict) -> Path:
    return config["_backlog_dir"] / RUNS_DIRNAME


def resolve_run_path(config: dict, run: str | None) -> Path:
    """A `--run` value is a file stem or an absolute path to the run file."""
    if not run:
        raise LoopExit(EXIT_USAGE, "--run is required for this subcommand")
    if os.path.isabs(run) or "/" in run or "\\" in run:
        return Path(run)
    name = run if run.endswith(".json") else f"{run}.json"
    return runs_dir_of(config) / name


def load_run(path: Path) -> dict:
    """Read and validate a run file. Any failure is exit 2, before any write."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        raise LoopExit(EXIT_RUN_FILE, f"run file missing or unreadable: {state_text(path)}")
    try:
        data = json.loads(text)
    except ValueError:
        raise LoopExit(EXIT_RUN_FILE, f"run file is not valid JSON: {state_text(path)}")
    valid = (
        isinstance(data, dict)
        and data.get("schema_version") == SCHEMA_VERSION
        and isinstance(data.get("queue"), list)
        and isinstance(data.get("items"), dict)
        and isinstance(data.get("history"), list)
        and isinstance(data.get("excluded"), list)
    )
    if not valid:
        raise LoopExit(EXIT_RUN_FILE, f"run file has an unexpected shape: {state_text(path)}")
    return data


def save_run(path: Path, data: dict) -> None:
    """Write atomically: `<path>.tmp` first, then `os.replace`."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, path)


def add_history(run: dict, event: str, item_id: str | None, detail: str) -> None:
    run["history"].append({"at": now_iso(), "event": event, "id": item_id, "detail": detail})


def resolve_item_key(run: dict, raw_id: str) -> str:
    """The stored key of a popped item, matched on its normalized id."""
    target = normalize_id(raw_id)
    for key in run["items"]:
        if key == raw_id or normalize_id(key) == target:
            return key
    raise LoopExit(EXIT_USAGE, f"unknown item id: {raw_id}")


# ---------------------------------------------------------------------------
# Selection helpers shared by --init and --next
# ---------------------------------------------------------------------------


def hub_family_rows(config: dict) -> list[dict]:
    """The hub plus overflow leaves, read by `parse_backlog`'s own reader.

    Unlike the scored rows, these carry `blocks` from the 9-column row.
    """
    naming = _index_naming(config["_index_path"])
    rows: list[dict] = []
    for path in _enumerate_generated_files(config["_backlog_dir"], naming):
        rows.extend(_read_backlog_items(path))
    return rows


def refuse_repeated_row_ids(rows: list[dict]) -> None:
    """Refuse an index that repeats a row id, the way `parse_backlog.py` does.

    Call it before anything keys `rows` by id. A repeated id would otherwise
    queue twice and let the last copy's Blocks cell replace the first's.
    """
    duplicates = duplicate_row_ids(rows)
    if duplicates:
        raise LoopExit(EXIT_USAGE, duplicate_row_ids_message(duplicates))


def still_selectable(config: dict, rows_by_norm: dict, item_id: str) -> bool:
    """Re-read the item file now; True while it is open and not on hold."""
    row = rows_by_norm.get(normalize_id(item_id))
    if row is None:
        return False
    path = get_first_file_path(row, config["_backlog_dir"])
    if path is None:
        return False
    if not path.exists():
        return False
    # A file with no readable frontmatter says nothing about a status flip, so
    # the hub row's status stands.
    frontmatter = read_item_frontmatter(path)
    status = str(frontmatter.get("status") or row["status"]).strip().upper()
    # A PLANNING item belongs to a ready plan, so a plan that claimed it after --init wins.
    return status in OPEN_STATUSES and status not in HOLD_STATUSES and status != PLANNING_STATUS


def item_status_of(config: dict, rows_by_norm: dict, item_id: str) -> tuple[Path | None, str]:
    """The item file and its status now: frontmatter first, the hub row second."""
    row = rows_by_norm.get(normalize_id(item_id))
    if row is None:
        return None, ""
    path = get_first_file_path(row, config["_backlog_dir"])
    if path is None or not path.exists():
        return None, str(row["status"]).strip().upper()
    frontmatter = read_item_frontmatter(path)
    return path, str(frontmatter.get("status") or row["status"]).strip().upper()


def blocker_closed_now(config: dict, rows_by_norm: dict, blocker: str, cache: dict) -> bool:
    """True when the blocker's own file says closed, or the file is in the archive.

    The hub row alone is not trusted, because the index may not be
    regenerated yet after a close. A blocker found nowhere stays open.
    """
    row = rows_by_norm.get(blocker)
    path = get_first_file_path(row, config["_backlog_dir"]) if row else None
    if path is not None and path.exists():
        frontmatter = read_item_frontmatter(path)
        status = str(frontmatter.get("status") or row["status"]).strip().upper()
        return status in CLOSED_STATUSES
    if path is not None and (config["_archive_dir"] / path.name).exists():
        return True
    if cache.get("archived") is None:
        cache["archived"] = collect_archived_closed_ids(config)
    return blocker in cache["archived"]


def open_blockers_now(config: dict, rows_by_norm: dict, item_id: str, cache: dict) -> list[str]:
    """The ids that still block `item_id`, read from the index and the item files now.

    `cache` carries the blocked-by map across the items one `--next` call pops.
    The edges come from `hub_family_rows`, because the scored rows carry no `blocks`.
    """
    if "map" not in cache:
        cache["map"] = open_blocker_map(config, rows=hub_family_rows(config))
    still_open: list[str] = []
    for blocker in cache["map"].get(normalize_id(item_id), []):
        if not blocker_closed_now(config, rows_by_norm, blocker, cache):
            row = rows_by_norm.get(blocker)
            still_open.append(row["id"] if row else blocker)
    return still_open


def ready_to_close_now(config: dict, rows_by_norm: dict, item_id: str, frontmatter: dict, cache: dict) -> bool:
    """True when `item_id` is a decomposed parent whose every blocking row is closed now.

    The row list comes from `blocking_rows_map`, read once into `cache`. Each
    row's status is then re-read through `blocker_closed_now`, because a
    sub-item may have closed during the run before the index was regenerated.
    `frontmatter` is the parent's live item file.
    """
    if _reads_true(frontmatter.get("refined")):
        # A refined item is never a decomposed parent, so skip the index read.
        return False
    if "blocking" not in cache:
        cache["blocking"] = blocking_rows_map(config)
    rows = [
        (row_id, "COMPLETE" if blocker_closed_now(config, rows_by_norm, normalize_id(row_id), cache) else "NOT_STARTED")
        for row_id, _status in cache["blocking"].get(normalize_id(item_id), [])
    ]
    return bool((ready_to_close_block(frontmatter, rows) or {}).get("ready"))


def closes_now(ready_parent: bool, shape: dict) -> bool:
    """True when nothing is left to build, so the loop may prove the item and close it.

    Two items qualify. One is a ready parent with no question left. An
    unanswered question holds the parent. An answered one goes to the refine
    step first, which also carries out an answer that chose close. The other is
    an item whose every user check is recorded: the run that held it for the
    check had built it already. An answered question of another kind sends that
    item to the refine step as well. The handler reads whether the check passed.
    """
    if shape["user_check"] == "recorded":
        return shape["open_questions"] == "answered" and not shape["other_questions"]
    return ready_parent and shape["open_questions"] in ("absent", "empty")


def live_shape(config: dict, rows_by_norm: dict, item_id: str) -> dict:
    """The shape of the item's file as it is now. A file that is not found reads unrefined."""
    path, _status = item_status_of(config, rows_by_norm, item_id)
    return compute_item_shape(read_item_frontmatter(path) if path else {})


def upstream_blockers(config: dict, rows_by_norm: dict, waits_for: list[str], cache: dict) -> list[str]:
    """The open blockers in `waits_for`, then every open blocker further up their chains."""
    found = list(waits_for)
    index = 0
    while index < len(found):
        for deeper in open_blockers_now(config, rows_by_norm, found[index], cache):
            if deeper not in found:
                found.append(deeper)
        index += 1
    return found


def may_design_ahead(
    config: dict, run: dict, rows_by_norm: dict, item_id: str, info: dict, upstream: list[str]
) -> bool:
    """True when a blocked item may be designed before its blockers land.

    The item was queued to be refined and carries no design yet. A numbered
    `## Resolution` without `refined` is a design too, such as a decomposed
    parent's. Every open blocker up the chain has a design that passes the
    shape gate. None was worked by this run, which can leave half its changes.
    """
    if info.get("disposition_at_init") != "refine":
        return False
    own = live_shape(config, rows_by_norm, item_id)
    if own["refined"] or own["resolution_steps"]:
        return False
    if any(item_was_worked(run, blocker) for blocker in upstream):
        return False
    return all(live_shape(config, rows_by_norm, blocker)["shape_ok"] for blocker in upstream)


def marked_needs_plan(frontmatter: dict) -> bool:
    """True when the item's frontmatter carries `needs_plan` true.

    The shared truthy reader decides, so `yes`, `on` and `y` read as true
    here exactly as they do in the route; a quoted value is unquoted first.
    """
    value = frontmatter.get("needs_plan")
    if isinstance(value, str):
        value = value.strip().strip("\"'")
    return _reads_true(value)


def score_of(scores: dict, item_id: str) -> int:
    breakdown = scores.get(item_id)
    return breakdown.total if breakdown is not None else 0


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


def filed_during_run(run: dict, config: dict) -> list[dict]:
    """Hub rows whose id was not known at init: items filed during the run."""
    known = {normalize_id(i) for i in run.get("known_ids_at_init", [])}
    return [
        row for row in _read_hub_family_items(config["_index_path"], config["_backlog_dir"])
        if normalize_id(row["id"]) not in known
    ]


def waiting_lines(waiting: list[dict]) -> list[str]:
    """The Waiting section for the init report and the end summary; empty for none."""
    if not waiting:
        return []
    return [WAITING_HEADING] + [
        f"  {entry['id']}  (waits for {', '.join(entry['blocked_by'])})" for entry in waiting
    ]


def summary_lines(run: dict, config: dict) -> list[str]:
    meta = run.get("queue_meta", {})
    order = list(meta)
    for key in run["items"]:
        if key not in meta:
            order.append(key)
    lines = [
        f"Loop summary for run {run.get('run_id')}",
        "| ID | Feature | Route | Outcome | Refine |",
        "|----|---------|-------|---------|--------|",
    ]
    for item_id in order:
        rec = run["items"].get(item_id)
        info = meta.get(item_id, {})
        feature = info.get("feature") or ""
        refine = ((rec or {}).get("refine") or {}).get("outcome") or "-"
        if rec is None:
            route, outcome = info.get("route_at_init") or "-", "NOT_REACHED"
        else:
            # An item marked for a planning session has no loop route, so its
            # null route shows instead of the route it was queued under.
            fallback = "-" if rec.get("needs_plan") else rec.get("route_at_init") or "-"
            route = rec.get("route") or fallback
            outcome = rec.get("outcome") or "OPEN"
        lines.append(f"| {item_id} | {feature} | {route} | {outcome} | {refine} |")
    skipped: dict[str, list[str]] = {}
    for item_id in order:
        rec = run["items"].get(item_id) or {}
        if rec.get("outcome") == "SKIPPED":
            skipped.setdefault(rec.get("note") or "no note", []).append(item_id)
    if skipped:
        lines.append("Skipped (by reason):")
        for note, ids in skipped.items():
            lines.append(f"  {note}:")
            for item_id in ids:
                waits_for = (run["items"].get(item_id) or {}).get("blocked_by")
                lines.append(f"    {item_id}  (waits for {', '.join(waits_for)})" if waits_for else f"    {item_id}")
    # Only a hold that is still the item's outcome waits. A later mark replaces it.
    waiting_checks = [
        f"  {key}: {check}" for key, rec in run["items"].items() if rec.get("outcome") == AWAITING_CHECK
        for check in rec.get("user_checks") or []
    ]
    if waiting_checks:
        lines.append(f"{AWAITING_HEADING} (run it, then record the result with /planwise backlog --answer <id>):")
        lines.extend(waiting_checks)
    checked = [(key, rec["checks"]) for key, rec in run["items"].items() if rec.get("checks")]
    if checked:
        lines.append("Checks:")
        for key, checks in checked:
            failed = [check for check in checks if check["exit"] != 0]
            lines.append(f"  {key}: {len(checks) - len(failed)}/{len(checks)} passed")
            lines.extend(f"    exit {check['exit']}: {check['command']}" for check in failed)
    # One header per exclusion reason, in first-seen order. A run file from
    # before reasons were split carries the strong-signal reason on every entry.
    groups: dict[str, list[dict]] = {}
    for entry in run["excluded"]:
        groups.setdefault(entry.get("reason") or EXCLUDED_REASON, []).append(entry)
    for reason, entries in groups.items():
        lines.append(f"Excluded ({reason}):")
        for entry in entries:
            lines.append(f"  {entry['id']} route {entry['route'] or '-'}  {entry.get('feature') or ''}".rstrip())
        # A run file from before this key has no actions to show.
        action = (run.get("clearing_actions") or {}).get(reason)
        if action:
            lines.append(f"  To clear: {action}")
    # A run file from before the key was written has no init warnings to show.
    init_warnings = run.get("warnings") or []
    if init_warnings:
        lines.append("Warnings at init:")
        lines.extend(f"  {line}" for line in init_warnings)
    # A run file from before this key has no waiting items to show.
    lines.extend(waiting_lines(run.get("waiting") or []))
    needs_plan =[key for key, rec in run["items"].items() if rec.get("needs_plan")]
    if needs_plan:
        lines.append("Marked for a planning session:")
        lines.extend(f"  {key}" for key in needs_plan)
    unattended = [key for key, rec in run["items"].items() if rec.get("unattended_close")]
    if unattended:
        lines.append(f"Closed unattended (criteria already met; see {RESOLUTION_HEADING}):")
        lines.extend(f"  {key}" for key in unattended)
    refined: dict[str, list[str]] = {}
    for key, rec in run["items"].items():
        if rec.get("refine"):
            refined.setdefault(rec["refine"]["outcome"], []).append(key)
    if refined:
        lines.append("Refine outcomes:")
        lines.extend(
            f"  {outcome}: {', '.join(refined[outcome])}" for outcome in REFINE_OUTCOMES if outcome in refined
        )
    if refined.get("QUESTIONS"):
        lines.append("Open questions written (answer in each item's ## Open Questions):")
        lines.extend(f"  {key}" for key in refined["QUESTIONS"])
    needs_input = [key for key, rec in run["items"].items() if rec.get("user_input_needed")]
    if needs_input:
        lines.append("User input needed (see the ### Q block under ## Open Questions in each item file):")
        lines.extend(f"  {key}" for key in needs_input)
    lessons = [(key, rec["lessons"]) for key, rec in run["items"].items() if rec.get("lessons")]
    if lessons:
        lines.append("Lessons filed during this run:")
        lines.extend(f"  {key}: {', '.join(ids)}" for key, ids in lessons)
    filed = filed_during_run(run, config)
    if filed:
        lines.append("Filed during this run (not in the queue):")
        for row in filed:
            lines.append(f"  {row['id']}  {row['feature']}")
    return lines


def apply_end(run: dict) -> None:
    run["ended"] = now_iso()
    closed = sum(1 for rec in run["items"].values() if rec.get("outcome"))
    add_history(run, "end", None, f"closed={closed} queued_at_end={len(run['queue'])}")


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def cmd_init(args, config: dict) -> int:
    if args.mode is None:
        raise LoopExit(EXIT_USAGE, "--init requires --mode all|specific|n")
    if args.mode == "n" and (args.n is None or args.n < 1):
        raise LoopExit(EXIT_USAGE, "--mode n requires --n with a number of 1 or more")
    if args.mode == "specific" and not (args.items or "").strip():
        raise LoopExit(EXIT_USAGE, "--mode specific requires --items")
    if args.refine_max < 0:
        raise LoopExit(EXIT_USAGE, "--refine-max takes a number of 0 or more")

    # Refuse a repeated row id before the rows are scored or keyed by id, and
    # before any run file is written.
    hub_rows = hub_family_rows(config)
    refuse_repeated_row_ids(hub_rows)

    items, frontmatters, scores, _open_ids = load_scored_items(config)
    if not items:
        raise LoopExit(EXIT_USAGE, "No items found in backlog index.")
    refuse_repeated_row_ids(items)

    # The scored rows carry no `blocks`, so the hub rows from parse_backlog's own
    # reader feed the shared open-blocker map.
    blocked_by = open_blocker_map(config, rows=hub_rows)
    # Closed rows stay in this map, so a parent whose sub-items all closed is still seen.
    blocking_rows = blocking_rows_map(config, rows=hub_rows)

    criteria = FilterCriteria(
        status=args.status or None, priority=args.priority, abbrev=args.abbrev
    )
    selectable, held = filter_items(items, criteria, blocked_by)
    # Mode `specific`: each named id, normalized, with the text the user typed, in the
    # user's order. Only these items are judged and reported.
    raw_of: dict[str, str] = {}
    if args.mode == "specific":
        for raw in args.items.split(","):
            raw = raw.strip()
            if raw and normalize_id(raw) not in raw_of:
                raw_of[normalize_id(raw)] = raw
        selectable = [item for item in selectable if normalize_id(item["id"]) in raw_of]
    # An item on hold never joins a run. An item that only waits for an open
    # blocker is a candidate: it joins when every blocker is in the same run.
    candidates = {
        normalize_id(item["id"]): item for item in held if item["status"].upper() not in HOLD_STATUSES
    }

    def by_score(pair: tuple) -> tuple:
        return (-score_of(scores, pair[0]["id"]), pair[0]["id"])

    # Load the rule scopes once for the whole run; every item's route reads them.
    config = {**config, RULE_SCOPES_KEY: load_rule_scopes(config["_project_root"])}

    def is_ready_parent(signals: dict) -> bool:
        return bool((signals["ready_to_close"] or {}).get("ready"))

    def verdict_of(item: dict) -> tuple[dict | None, str | None]:
        """The item's route signals, and the reason that holds it whatever the cap."""
        frontmatter = frontmatters.get(item["id"], {})
        # The item file's status first, then the hub row, as still_selectable reads it,
        # so --init and --next agree when the index has not been regenerated yet.
        status = str(frontmatter.get("status") or item["status"]).strip().upper()
        if status == PLANNING_STATUS:
            # A ready plan owns the item and /planwise run closeout closes it, so no
            # route is computed and the loop never delivers it a second time.
            return None, PLANNING_REASON
        if marked_needs_plan(frontmatter):
            # An item marked for a planning session is never queued, so the
            # loop does not pick it up again on every run. No route is computed.
            return None, NEEDS_PLAN_REASON
        # Read-only pre-flight, in this order: a legacy decision section still
        # waiting for an answer, then a placement verdict. Neither is written.
        if loop_sections(frontmatter.get("_body") or ""):
            return None, DECISION_PENDING_REASON
        signals = compute_route_signals(
            item, frontmatter, config, blocking_rows=blocking_rows.get(normalize_id(item["id"]), [])
        )
        shape = signals["shape"]
        # One held check is enough: only a run that built the item asks for a check. So the
        # check comes before any question about a new file.
        check_states = set(shape["user_check_states"].values())
        if "held" in check_states:
            return signals, AWAITING_CHECK_REASON
        # A ready parent builds nothing, and an item with a recorded check is built, so no
        # file of either one needs a placement decision.
        builds = not is_ready_parent(signals) and "recorded" not in check_states
        if builds and (signals["scoped_rules"] or {}).get("verdict") == VERDICT_PLACEMENT:
            return signals, PLACEMENT_REASON
        if shape["open_questions"] == "unanswered":
            return signals, OPEN_QUESTIONS_REASON
        if signals["route"] == "C" and shape["shape_ok"]:
            # A refined item that fails the shape gate is refined again below.
            return signals, EXCLUDED_REASON
        return signals, None

    def excluded_entry(item: dict, signals: dict | None, reason: str) -> dict:
        return {
            "id": item["id"],
            "route": signals["route"] if signals else None,
            "large_scope": bool(signals and signals["large_scope"]),
            "reason": reason,
            "feature": item["feature"],
            "refined": bool(signals and signals["shape"]["refined"]),
        }

    # First pass, in index order: the reasons that hold whatever the cap.
    verdicts: list[tuple[dict, dict | None, str | None]] = [(item, *verdict_of(item)) for item in selectable]

    # Refining is opt-in: --mode specific refines every named unrefined item,
    # otherwise the --refine-max highest-scored unrefined items are refined.
    # A refined item whose shape gate fails counts as unrefined here. One
    # case sits outside the cap: an item whose open questions are all
    # answered is always refined, so the answers are folded into
    # `## Resolution` before anything runs it. A ready parent is closed, not refined.
    close_ids = {
        item["id"] for item, signals, reason in verdicts
        if reason is None and closes_now(is_ready_parent(signals), signals["shape"])
    }
    unrefined = sorted(
        ((item, signals) for item, signals, reason in verdicts
         if reason is None and not signals["shape"]["shape_ok"] and item["id"] not in close_ids),
        key=by_score,
    )
    if args.mode == "specific":
        refine_ids = {item["id"] for item, _signals in unrefined}
        refine_left = 0
    else:
        answered_ids = {
            item["id"] for item, signals in unrefined
            if signals["shape"]["open_questions"] == "answered"
        }
        remaining = [item for item, _signals in unrefined if item["id"] not in answered_ids]
        refine_ids = answered_ids | {item["id"] for item in remaining[: args.refine_max]}
        # The cap goes to unblocked items first. A candidate takes what is left.
        refine_left = max(0, args.refine_max - len(remaining))

    eligible: list[tuple[dict, dict, str]] = []
    excluded: list[dict] = []
    for item, signals, reason in verdicts:
        if reason is None:
            if item["id"] in close_ids:
                eligible.append((item, signals, CLOSE_DISPOSITION))
                continue
            if item["id"] in refine_ids:
                eligible.append((item, signals, "refine"))
                continue
            if signals["route"] in ("A", "B"):
                eligible.append((item, signals, "run"))
                continue
            if args.plan_exit and signals["route"] == "C" and not signals["large_scope"]:
                eligible.append((item, signals, "plan"))
                continue
            # Past the cap, an unrefined Route C item keeps its old exclusion:
            # a strong scope signal defers it to a planning session, and the
            # conservative default branch means it needs refining first.
            reason = EXCLUDED_REASON if signals["large_scope"] else NEEDS_REFINE_REASON
        excluded.append(excluded_entry(item, signals, reason))
    eligible.sort(key=by_score)

    pair_of = {normalize_id(pair[0]["id"]): pair for pair in eligible}
    shown_id = {normalize_id(i["id"]): i["id"] for i in items}

    def accept(key: str) -> bool:
        """Decide one candidate, once every blocker of it is in the run.

        A candidate whose blockers never join the run is never examined, so
        it reaches neither `excluded` nor the refine cap.
        """
        nonlocal refine_left
        item = candidates[key]
        signals, reason = verdict_of(item)
        if reason is None:
            shape = signals["shape"]
            if closes_now(is_ready_parent(signals), shape):
                # Only a legacy `## Dependencies` row can still block a ready parent.
                pair_of[key] = (item, signals, CLOSE_DISPOSITION)
                return True
            if not shape["shape_ok"]:
                answered = shape["open_questions"] == "answered"
                if args.mode == "specific" or answered or refine_left > 0:
                    if args.mode != "specific" and not answered:
                        refine_left -= 1
                    pair_of[key] = (item, signals, "refine")
                    return True
            if signals["route"] in ("A", "B"):
                pair_of[key] = (item, signals, "run")
                return True
            if args.plan_exit and signals["route"] == "C" and not signals["large_scope"]:
                pair_of[key] = (item, signals, "plan")
                return True
            reason = EXCLUDED_REASON if signals["large_scope"] else NEEDS_REFINE_REASON
        excluded.append(excluded_entry(item, signals, reason))
        return False

    warnings: list[str] = []
    # Mode `specific` names its dropped items in the warnings instead.
    waiting: list[dict] = []
    if args.mode == "specific":
        held_by_norm = {normalize_id(h["id"]): h for h in held}
        known_norm = {normalize_id(i["id"]) for i in items}
        # The user's order, over the named ids that can queue at all.
        base = [key for key in raw_of if key in pair_of or key in candidates]
        queue_keys, _left_out = order_with_blockers(base, blocked_by, accept)
        listed = {key: index for index, key in enumerate(base)}
        queued = set(queue_keys)
        excluded_reason = {normalize_id(e["id"]): e["reason"] for e in excluded}
        for key, raw in raw_of.items():
            if key in queued:
                later = sorted(
                    (b for b in set(blocked_by.get(key, [])) if listed[b] > listed[key]), key=listed.__getitem__
                )
                if later:
                    # A blocker named after the item it blocks is the shape an inverted
                    # blocks: edge produces, so point the reader at the direction.
                    warnings.append(
                        f"note: {raw} is queued after {', '.join(shown_id.get(b, b) for b in later)}, "
                        "which you named later. "
                        f"If {raw} must land first, check the blocks: direction."
                    )
                continue
            if key in excluded_reason:
                # A named unrefined item is always refined, so only a reason
                # that holds whatever the cap can drop it here.
                if excluded_reason[key] in (
                    PLANNING_REASON, NEEDS_PLAN_REASON, DECISION_PENDING_REASON, PLACEMENT_REASON,
                    AWAITING_CHECK_REASON, OPEN_QUESTIONS_REASON,
                ):
                    why = excluded_reason[key]
                else:
                    why = "route C is deferred in loop mode"
            elif key in held_by_norm:
                held_item = held_by_norm[key]
                if held_item["status"].upper() in HOLD_STATUSES:
                    why = f"on hold (status {held_item['status']})"
                else:
                    # A blocker is not in this run: it was not named, or it was dropped.
                    blockers = [shown_id.get(b, b) for b in blocked_by.get(key, [])]
                    why = f"blocked by {', '.join(blockers)} (open)"
            elif key in known_norm:
                why = "filtered out or not open"
            else:
                why = "not in the backlog index"
            warnings.append(f"warning: item {raw} dropped: {why}")
    else:
        # Score order, with each candidate at the place its own score gives it.
        # The sort puts `plan` items after run items, so a `plan` item leads only when
        # nothing else queues before it or it blocks the first item. The warning below covers that.
        ranked = sorted(
            [*eligible, *((item, None, "") for item in candidates.values())],
            key=lambda pair: (pair[2] == "plan", *by_score(pair)),
        )
        base = [normalize_id(pair[0]["id"]) for pair in ranked]
        queue_keys, left_out = order_with_blockers(
            base, blocked_by, accept, limit=args.n if args.mode == "n" else None
        )
        # An item its own gate refused is already listed under `Excluded:`.
        refused = {normalize_id(entry["id"]) for entry in excluded}
        waiting = [
            {"id": shown_id.get(k, k), "blocked_by": [shown_id.get(b, b) for b in blocked_by.get(k, [])]}
            for k in left_out
            if k not in refused
        ]
    queue_pairs = [pair_of[key] for key in queue_keys]
    if args.plan_exit and not args.auto_run and queue_pairs and queue_pairs[0][2] == "plan":
        warnings.append(
            f"plan item {queue_pairs[0][0]['id']} is first in the queue: "
            "the first iteration is not armed, so the loop skips it"
        )

    queue = [pair[0]["id"] for pair in queue_pairs]
    queue_meta = {}
    for pair in queue_pairs:
        meta = {
            "route_at_init": pair[1]["route"],
            "score": score_of(scores, pair[0]["id"]),
            "feature": pair[0]["feature"],
            "refined_at_init": pair[1]["shape"]["refined"],
            "disposition_at_init": pair[2],
        }
        # Only an item queued behind a blocker carries the key.
        waits_for = [shown_id.get(b, b) for b in blocked_by.get(normalize_id(pair[0]["id"]), [])]
        if waits_for:
            meta["blocked_by_at_init"] = waits_for
        queue_meta[pair[0]["id"]] = meta
    report = ["Queue:"]
    for position, item_id in enumerate(queue, start=1):
        info = queue_meta[item_id]
        after = f"  after {', '.join(info['blocked_by_at_init'])}" if info.get("blocked_by_at_init") else ""
        report.append(
            f"  {position}. {item_id}  score {info['score']}  route {info['route_at_init']}  "
            f"{info['disposition_at_init']}  {info['feature']}{after}"
        )
    # One action per reason in the list, in first-seen order. An entry names only its
    # reason, so a long list does not repeat the action text in the JSON line.
    clearing_actions = {entry["reason"]: CLEARING_ACTIONS[entry["reason"]] for entry in excluded}
    if excluded:
        report.append("Excluded:")
        for entry in excluded:
            scope = " (large scope)" if entry["large_scope"] else ""
            report.append(f"  {entry['id']}  route {entry['route'] or '-'}  {entry['reason']}{scope}")
        report.append(CLEARING_HEADING)
        report.extend(f"  {action}" for action in clearing_actions.values())
    report.extend(waiting_lines(waiting))
    report.extend(warnings)
    result = {
        "queue": [
            {
                "id": i,
                "score": queue_meta[i]["score"],
                "route_at_init": queue_meta[i]["route_at_init"],
                "disposition": queue_meta[i]["disposition_at_init"],
                **(
                    {"blocked_by": queue_meta[i]["blocked_by_at_init"]}
                    if queue_meta[i].get("blocked_by_at_init") else {}
                ),
            }
            for i in queue
        ],
        "excluded": excluded,
        "clearing_actions": clearing_actions,
        "warnings": warnings,
        **({"waiting": waiting} if waiting else {}),
    }
    counts = f"mode={args.mode} queue={len(queue)} excluded={len(excluded)}"
    if not queue:
        if not args.dry_run:
            raise LoopExit(
                EXIT_USAGE, NO_ELIGIBLE, excluded=excluded, clearing_actions=clearing_actions, warnings=warnings,
                **({"waiting": waiting} if waiting else {})
            )
        # A dry run still shows why nothing queued, then exits as the real run would.
        emit(
            [f"Loop dry run: {counts} (no run file written)", *report, NO_ELIGIBLE],
            {"dry_run": True, "error": NO_ELIGIBLE, **result},
        )
        return EXIT_USAGE
    if args.dry_run:
        # The guard sits before the runs directory and the run file are made.
        emit([f"Loop dry run: {counts} (no run file written)", *report], {"dry_run": True, **result})
        return EXIT_OK

    created = now_iso()
    runs_dir = runs_dir_of(config)
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_id, path = allocate_run_path(runs_dir)
    run = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "created": created,
        "ended": None,
        "mode": args.mode,
        "n": args.n if args.mode == "n" else None,
        "filters": {
            "priority": args.priority or None,
            "abbrev": args.abbrev or None,
            "status": args.status or None,
        },
        "no_check": bool(args.no_check),
        "refine_max": args.refine_max,
        "excluded": excluded,
        "clearing_actions": clearing_actions,
        "warnings": warnings,
        "waiting": waiting,
        "queue": queue,
        "queue_meta": queue_meta,
        "known_ids_at_init": [item["id"] for item in items],
        "current": None,
        "items": {},
        "history": [{
            "at": created,
            "event": "init",
            "id": None,
            "detail": f"mode={args.mode} n={run_n_text(args)} queue={len(queue)} excluded={len(excluded)}",
        }],
    }
    if args.auto_run is not None:
        run["auto_run"] = args.auto_run
    try:
        save_run(path, run)
    except BaseException:
        path.unlink(missing_ok=True)
        raise

    emit([f"Loop run {run_id}: {counts}", *report], {"run": run_id, "state": state_text(path), **result})
    return EXIT_OK


def refuse_if_ended(run: dict, payload: dict) -> None:
    """A run closed by `--end` accepts no more pops or marks (exit 1)."""
    if run.get("ended"):
        raise LoopExit(EXIT_USAGE, "run already ended", ended=run["ended"], **payload)


def run_n_text(args) -> str:
    return str(args.n) if args.mode == "n" else "-"


def unlanded_payload(record: dict) -> dict:
    """The JSON key for a popped item that is designed before its blockers land."""
    waiting = record.get("unlanded_blockers")
    return {"unlanded_blockers": waiting} if waiting else {}


def cmd_next(args, config: dict) -> int:
    path = resolve_run_path(config, args.run)
    run = load_run(path)
    run_id = path.stem
    base_payload = {"run": run_id, "state": state_text(path)}

    refuse_if_ended(run, base_payload)

    # Any current item without an outcome is ambiguous, whatever its phase: a
    # session that died right after the pop (phase none or `selected`) left the
    # item IN_PROGRESS in the backlog, and popping on would drop it silently.
    current = run.get("current")
    if current:
        record = run["items"].get(current) or {}
        phase = record.get("phase")
        if record.get("outcome") is None:
            lines = [f"HALT: item {current} has no outcome (phase {phase or 'none'}). Nothing was written."]
            # A run file of an older version holds no disposition on the record.
            popped_as = {"disposition": record["disposition"]} if record.get("disposition") else {}
            emit(lines, {
                "halt": True, "item": current, "phase": phase, **popped_as, **unlanded_payload(record), **base_payload,
            })
            return EXIT_AMBIGUOUS

    rows_by_norm: dict | None = None
    live_blockers: dict = {}
    skipped: list[str] = []
    skip_notes: list[str] = []
    changed = False
    popped: str | None = None
    refined = False
    disposition = "run"

    def skip(item_id: str, record: dict, note: str) -> None:
        record.update(phase="closed", outcome="SKIPPED", started=None, closed=now_iso(), note=note)
        run["items"][item_id] = record
        # Keep `current` on a closed item, so `--boundary` can still end a
        # run whose queue was skipped to exhaustion.
        run["current"] = item_id
        add_history(run, "mark", item_id, f"outcome=SKIPPED {note}")
        skipped.append(item_id)
        skip_notes.append(f"Skipped {item_id}: {note}")

    while run["queue"]:
        item_id = run["queue"].pop(0)
        changed = True
        if rows_by_norm is None:
            rows = _read_hub_family_items(config["_index_path"], config["_backlog_dir"])
            refuse_repeated_row_ids(rows)
            rows_by_norm = {normalize_id(row["id"]): row for row in rows}
        info = run.get("queue_meta", {}).get(item_id, {})
        now = now_iso()
        record = {
            "route_at_init": info.get("route_at_init"),
            "score": info.get("score"),
            "phase": None,
            "outcome": None,
            "route": None,
            "started": now,
            "closed": None,
            "note": None,
        }
        if not still_selectable(config, rows_by_norm, item_id):
            skip(item_id, record, NO_LONGER_SELECTABLE)
            continue
        # An item queued behind a blocker runs only once every blocker is
        # closed. It may still be designed while every open blocker is refined.
        # A skipped item is not touched yet, so nothing is restored.
        waits_for = open_blockers_now(config, rows_by_norm, item_id, live_blockers)
        if waits_for:
            upstream = upstream_blockers(config, rows_by_norm, waits_for, live_blockers)
            if not may_design_ahead(config, run, rows_by_norm, item_id, info, upstream):
                record["blocked_by"] = waits_for
                skip(item_id, record, BLOCKER_OPEN_NOTE)
                continue
            record["unlanded_blockers"] = upstream
        # The status before this loop touched the item, so a documented skip can
        # hand the item back the way it was found.
        item_path, status_now = item_status_of(config, rows_by_norm, item_id)
        live_frontmatter = read_item_frontmatter(item_path) if item_path else {}
        # The refine state is read from the live file, not from init.
        shape = compute_item_shape(live_frontmatter)
        queued_as = info.get("disposition_at_init") or "run"
        # A parent also gets ready when its last sub-item closes during the run.
        ready_parent = ready_to_close_now(config, rows_by_norm, item_id, live_frontmatter, live_blockers)
        check_recorded = shape["user_check"] == "recorded"
        if queued_as == CLOSE_DISPOSITION and not (ready_parent or check_recorded):
            skip(item_id, record, NO_LONGER_SELECTABLE)
            continue
        if shape["open_questions"] == "unanswered":
            skip(item_id, record, OPEN_QUESTIONS_NOTE)
            continue
        refined = shape["refined"]
        if closes_now(ready_parent, shape):
            disposition = CLOSE_DISPOSITION
        elif shape["shape_ok"]:
            disposition = "run"
        else:
            # A refined item whose shape gate fails keeps its init disposition. A ready parent, or
            # an item with a recorded check, that reaches this line holds an answered question,
            # which the refine step reads.
            disposition = "refine" if ready_parent or check_recorded else queued_as
        record["pre_status"] = status_now or None
        record["disposition"] = disposition
        run["items"][item_id] = record
        run["current"] = item_id
        add_history(run, "next", item_id, f"remaining={len(run['queue'])}")
        popped = item_id
        break

    if changed:
        save_run(path, run)
    remaining = len(run["queue"])
    lines = list(skip_notes)
    if popped is None:
        lines.append("No items left in the queue.")
        emit(lines, {"next": None, "remaining": 0, **base_payload, "skipped": skipped})
        return EXIT_OK
    info = run.get("queue_meta", {}).get(popped, {})
    lines.append(
        f"Next: {popped}  {info.get('feature') or ''}  (route {info.get('route_at_init')}, "
        f"score {info.get('score')}, {disposition}); {remaining} remaining"
    )
    emit(lines, {
        "next": popped,
        "remaining": remaining,
        **base_payload,
        "route_at_init": info.get("route_at_init"),
        "score": info.get("score"),
        "refined": refined,
        "disposition": disposition,
        "pre_status": run["items"][popped].get("pre_status"),
        "skipped": skipped,
        **unlanded_payload(run["items"][popped]),
    })
    return EXIT_OK


def mark_lessons(args, config: dict) -> int:
    """Record the lesson ids Phase 8 filed for an item; merges, never duplicates.

    Written under its own history event, so it never changes which event
    `--boundary` reads as the newest mark for the item.
    """
    if args.phase or args.outcome or args.route or args.note or args.decision is not None:
        raise LoopExit(EXIT_USAGE, "--lessons stands alone: give no --phase, --outcome, --route, --note or --decision")
    ids = [part.strip() for part in args.lessons.split(",") if part.strip()]
    if not ids:
        raise LoopExit(EXIT_USAGE, "--lessons needs at least one lesson id")
    path = resolve_run_path(config, args.run)
    run = load_run(path)
    refuse_if_ended(run, {"run": path.stem, "state": state_text(path)})
    key = resolve_item_key(run, args.id)
    record = run["items"][key]
    merged = list(record.get("lessons") or [])
    merged.extend(lesson for lesson in ids if lesson not in merged)
    record["lessons"] = merged
    add_history(run, "lessons", key, ",".join(ids))
    save_run(path, run)
    emit([f"Recorded lessons for {key}: {', '.join(merged)}"], {
        "run": path.stem,
        "id": key,
        "lessons": merged,
        "state": state_text(path),
    })
    return EXIT_OK


def mark_check(args, config: dict) -> int:
    """Record one verify command's exit code for an item into its `checks` list.

    Stands alone like `--lessons`, so no other mark flag is silently dropped.
    Written under its own `check` history event, so it never changes which
    event `--boundary` reads as the newest mark for the item.
    """
    others = (args.phase, args.outcome, args.lessons, args.refined, args.decision, args.note,
              args.route, args.sub_items, args.resolution_file)
    if any(value is not None for value in others) or args.needs_plan:
        raise LoopExit(EXIT_USAGE, "--check stands alone: give no --phase, --outcome, --lessons, --refined, "
                                   "--decision, --note, --route, --needs-plan, --sub-items or --resolution-file")
    if args.exit is None:
        raise LoopExit(EXIT_USAGE, "--check needs --exit with the command's exit code")
    path = resolve_run_path(config, args.run)
    run = load_run(path)
    refuse_if_ended(run, {"run": path.stem, "state": state_text(path)})
    key = resolve_item_key(run, args.id)
    check = {"command": args.check, "exit": args.exit, "at": now_iso()}
    run["items"][key].setdefault("checks", []).append(check)
    add_history(run, "check", key, f"exit={args.exit}")
    save_run(path, run)
    emit([f"Recorded check for {key}: exit {args.exit}"], {
        "run": path.stem,
        "id": key,
        "check": check,
        "state": state_text(path),
    })
    return EXIT_OK


def mark_refined(args, config: dict) -> int:
    """Record the refine step's outcome for an item, with its sub-items for DECOMPOSE.

    Written under its own history event, so it never changes which event
    `--boundary` reads as the newest mark for the item.
    """
    if args.phase or args.outcome or args.route or args.note or args.decision is not None:
        raise LoopExit(EXIT_USAGE, "--refined stands alone: give no --phase, --outcome, --route, --note or --decision")
    sub_items = [part.strip() for part in (args.sub_items or "").split(",") if part.strip()]
    if args.refined == "DECOMPOSE" and not sub_items:
        raise LoopExit(EXIT_USAGE, "--refined DECOMPOSE needs --sub-items with at least one item id")
    if args.refined != "DECOMPOSE" and args.sub_items is not None:
        raise LoopExit(EXIT_USAGE, "--sub-items applies to --refined DECOMPOSE only")
    path = resolve_run_path(config, args.run)
    run = load_run(path)
    refuse_if_ended(run, {"run": path.stem, "state": state_text(path)})
    key = resolve_item_key(run, args.id)
    record = run["items"][key]
    record["refine"] = {"outcome": args.refined, "at": now_iso(), "sub_items": sub_items}
    detail = args.refined + (f" sub_items={','.join(sub_items)}" if sub_items else "")
    add_history(run, "refine", key, detail)
    save_run(path, run)
    emit([f"Recorded refine outcome for {key}: {detail}"], {
        "run": path.stem,
        "id": key,
        "refine": record["refine"],
        "state": state_text(path),
    })
    return EXIT_OK


def unrecorded_checks(item_path: Path) -> dict[str, str]:
    """`{check text: "pending" | "held"}` for the item's `# user-run:` lines with no recorded answer."""
    states = compute_item_shape(read_item_frontmatter(item_path))["user_check_states"]
    return {check: state for check, state in states.items() if state != "recorded"}


def reopen_text(item_id: str) -> str:
    """The call that takes back a close the handler made before the outcome was refused."""
    return (
        f"If its status already reads COMPLETE, set it back with update_backlog.py --id {item_id} "
        "--status IN_PROGRESS and regenerate the backlog index."
    )


def refuse_hold(item_id: str, matches: list[tuple[Path, str]], unrecorded: dict[str, str]) -> None:
    """Refuse an AWAITING_CHECK mark that would hold nothing, or hold a closed item. Writes nothing."""
    label = f"--outcome={AWAITING_CHECK}"
    if len(matches) != 1:
        raise LoopExit(EXIT_USAGE, f"{label} needs exactly one item file for {item_id}; found {len(matches)}")
    if not unrecorded:
        raise LoopExit(EXIT_USAGE, f"{label} refused: {item_id} has no unrecorded user check")
    item_path, status = matches[0]
    if status.upper() in CLOSED_STATUSES:
        raise LoopExit(
            EXIT_USAGE, f"{label} refused: {item_id} is closed, and an item stays open until its check is recorded. "
                        f"{reopen_text(item_id)} Then run this mark again.",
        )
    # Every refusal of append_question, for every check, before the first block is written.
    try:
        check_question_target(item_path)
        for check in unrecorded:
            validate_question_text(f"{USER_CHECK_LABEL}{check}", "the user check", None)
    except QuestionError as exc:
        raise LoopExit(EXIT_USAGE, f"{label} refused: {exc}")


def cmd_mark(args, config: dict) -> int:
    if not args.id:
        raise LoopExit(EXIT_USAGE, "--mark requires --id")
    if args.check is not None:
        return mark_check(args, config)
    if args.exit is not None:
        raise LoopExit(EXIT_USAGE, "--exit applies to --check only")
    # These guards run before the --refined and --lessons branches, so no
    # flag combined with either is ever silently dropped.
    if args.refined is not None and (
        args.lessons is not None or args.needs_plan or args.resolution_file is not None
    ):
        raise LoopExit(EXIT_USAGE, "--refined stands alone: give no --lessons, --needs-plan or --resolution-file")
    if args.sub_items is not None and args.refined is None:
        raise LoopExit(EXIT_USAGE, "--sub-items applies to --refined DECOMPOSE only")
    if args.lessons is not None and (args.needs_plan or args.resolution_file is not None):
        raise LoopExit(EXIT_USAGE, "--lessons stands alone: give no --needs-plan or --resolution-file")
    if args.decision is not None:
        try:
            validate_question_text(args.decision)
        except QuestionError as exc:
            raise LoopExit(EXIT_USAGE, str(exc))
    if args.needs_plan and args.outcome != "SKIPPED":
        raise LoopExit(EXIT_USAGE, "--needs-plan applies to --outcome SKIPPED only")
    if args.resolution_file is not None and args.outcome != "COMPLETE":
        raise LoopExit(EXIT_USAGE, "--resolution-file applies to --outcome=COMPLETE only")
    resolution_text = None
    if args.resolution_file is not None:
        # The one shared reader; a missing, unreadable or empty file is a usage error.
        try:
            resolution_text = read_resolution_file(args.resolution_file)
        except ResolutionFileError as exc:
            raise LoopExit(EXIT_USAGE, str(exc))
    if args.refined is not None:
        return mark_refined(args, config)
    if args.lessons is not None:
        return mark_lessons(args, config)
    if bool(args.phase) == bool(args.outcome):
        raise LoopExit(EXIT_USAGE, "--mark requires exactly one of --phase, --outcome, --lessons or --refined")
    if args.phase and (args.route or args.note or args.decision):
        raise LoopExit(EXIT_USAGE, "--route, --note and --decision apply to --outcome only")
    if args.decision is not None and args.outcome != "SKIPPED":
        raise LoopExit(EXIT_USAGE, "--decision applies to --outcome SKIPPED only")
    path = resolve_run_path(config, args.run)
    run = load_run(path)
    refuse_if_ended(run, {"run": path.stem, "state": state_text(path)})
    key = resolve_item_key(run, args.id)
    record = run["items"][key]
    # Both directories: the handler flips the status first, so the item file of a
    # COMPLETE mark usually sits in Archive/ by now.
    matches: list[tuple[Path, str]] = []
    if args.phase or args.outcome in ("COMPLETE", AWAITING_CHECK):
        matches = _find_items_by_id(
            config["_backlog_dir"], config["_archive_dir"], config["_index_path"], key
        )
    # The item's user checks that no answer records yet, each with its state.
    unrecorded = {check: state for path_now, _status in matches for check, state in unrecorded_checks(path_now).items()}
    if args.outcome == "COMPLETE" and unrecorded:
        raise LoopExit(
            EXIT_USAGE,
            f"--outcome=COMPLETE refused: {key} has {len(unrecorded)} user check(s) with no recorded result. "
            f"{reopen_text(key)} Then run --mark --outcome={AWAITING_CHECK} to hold the item for the check.",
            pending_checks=list(unrecorded),
        )
    if args.outcome == AWAITING_CHECK:
        refuse_hold(key, matches, unrecorded)
    resolution_path: Path | None = None
    if resolution_text is not None:
        if len(matches) != 1:
            raise LoopExit(
                EXIT_USAGE,
                f"--resolution-file needs exactly one item file for {key}; found {len(matches)}",
            )
        resolution_path = matches[0][0]
    restored: str | None = None
    decision_outcome: str | None = None
    needs_plan_written = False
    resolution_written = False
    resolution_outcome: str | None = None
    checks_written = 0
    if args.phase:
        record["phase"] = args.phase
        add_history(run, "mark", key, f"phase={args.phase}")
    else:
        if args.outcome == "SKIPPED":
            # A skip hands the item back the way the loop found it. A documented
            # skip also writes the question into the item file, so the next
            # interactive run finds it.
            skip_rows = _read_hub_family_items(config["_index_path"], config["_backlog_dir"])
            refuse_repeated_row_ids(skip_rows)
            rows_by_norm = {normalize_id(row["id"]): row for row in skip_rows}
            item_path, status_now = item_status_of(config, rows_by_norm, key)
            if args.decision is not None and item_path is None:
                raise LoopExit(EXIT_USAGE, f"--decision could not find the item file for {key}")
            if args.needs_plan and item_path is None:
                raise LoopExit(EXIT_USAGE, f"--needs-plan could not find the item file for {key}")
            if args.decision is not None and fence_left_open(
                read_text_preserving_newlines(item_path).replace("\r\n", "\n")
            ):
                # A block written after an unclosed fence would sit inside
                # it, where no reader sees it. Refuse before any write.
                raise LoopExit(
                    EXIT_USAGE,
                    f"--decision refused: the item file for {key} opens a fenced block it never "
                    "closes, so a new block would be hidden inside it. Close the fence first.",
                )
            if args.decision is not None:
                # Every file-level refusal of append_question, before any write.
                try:
                    check_question_target(item_path)
                except QuestionError as exc:
                    raise LoopExit(EXIT_USAGE, f"--decision refused: {exc}")
            if item_path is not None:
                pre_status = record.get("pre_status")
                loop_set_it = bool(pre_status) and pre_status != "IN_PROGRESS" and status_now == "IN_PROGRESS"
                if loop_set_it and sync_yaml_status(item_path, pre_status).outcome == "changed":
                    restored = pre_status
                if args.needs_plan:
                    outcome = set_frontmatter_key(item_path, "needs_plan", "true").outcome
                    if outcome in ("absent_file", "no_frontmatter"):
                        raise LoopExit(
                            EXIT_USAGE,
                            f"--needs-plan could not write needs_plan into the item file for {key} ({outcome})",
                        )
                    needs_plan_written = outcome in ("changed", "unchanged")
                if args.decision is not None:
                    try:
                        decision_outcome = append_question(item_path, path.stem, args.decision)
                    except QuestionError as exc:
                        raise LoopExit(EXIT_USAGE, f"--decision refused: {exc}")
            if args.decision is not None:
                record["user_input_needed"] = True
            if args.needs_plan:
                record["needs_plan"] = True
        if resolution_path is not None:
            resolution_outcome = append_resolution_section(resolution_path, resolution_text).outcome
            if resolution_outcome == "absent_file":
                raise LoopExit(EXIT_USAGE, f"--resolution-file could not find the item file for {key}")
            # The run's history decides the label, not the flag: an item this
            # run marked acting or verifying was worked, so it is a fix.
            if not item_was_worked(run, key):
                record["unattended_close"] = True
            resolution_written = resolution_outcome in ("appended", "closed_block")
            record["resolution_written"] = resolution_written
        if args.outcome == AWAITING_CHECK:
            # One block per check, so one answer never records two checks. A check
            # that an earlier hold wrote already waits in its own block.
            for check, state in unrecorded.items():
                if state == "pending":
                    append_question(matches[0][0], path.stem, f"{USER_CHECK_LABEL}{check}", check=True)
                    checks_written += 1
            record["user_checks"] = list(unrecorded)
        now = now_iso()
        record["phase"] = "closed"
        record["outcome"] = args.outcome
        record["closed"] = now
        if args.route:
            record["route"] = args.route
        elif args.needs_plan:
            # An item re-assessed for a planning session has no loop route;
            # any route an earlier mark recorded is cleared.
            record["route"] = None
        else:
            # The route the item was queued under.
            record["route"] = record.get("route_at_init")
        if args.note:
            record["note"] = args.note
        elif args.decision is not None:
            record["note"] = USER_INPUT_NOTE
        elif args.needs_plan:
            record["note"] = NEEDS_PLAN_NOTE
        add_history(run, "mark", key, f"outcome={args.outcome}")
    save_run(path, run)
    what = f"phase={args.phase}" if args.phase else f"outcome={args.outcome}"
    lines = [f"Marked {key}: {what}"]
    if restored:
        lines.append(f"Restored {key} status to {restored}. Regenerate the backlog index.")
    # A same-run retry wrote nothing, so it reports false.
    decision_written = decision_outcome == QUESTION_APPENDED
    if decision_written:
        lines.append("Wrote a ### Q block under ## Open Questions in the item file.")
    if needs_plan_written:
        lines.append(f"Marked {key} needs_plan: true in the item file. Regenerate the backlog index.")
    if resolution_outcome is not None:
        lines.append({
            "appended": "Resolution: appended",
            "closed_block": "Resolution: section present, dated close block appended",
        }.get(resolution_outcome, "Resolution: section already present, left unchanged"))
    if checks_written:
        lines.append(f"Wrote {checks_written} user check block(s) under ## Open Questions in the item file.")
    # Every phase mark and a hold name the checks that keep the item from closing.
    shows_checks = bool(args.phase) or args.outcome == AWAITING_CHECK
    if shows_checks:
        lines.extend(f"User check with no recorded result: {check}" for check in unrecorded)
    emit(lines, {
        "run": path.stem,
        "id": key,
        "phase": record["phase"],
        "outcome": record["outcome"],
        "restored_status": restored,
        "decision_written": decision_written,
        "needs_plan_written": needs_plan_written,
        "resolution_written": resolution_written,
        **({"pending_checks": list(unrecorded)} if shows_checks else {}),
        "state": state_text(path),
    })
    return EXIT_OK


def item_was_worked(run: dict, item_id: str) -> bool:
    """True when this run marked the item acting or verifying."""
    worked = {f"phase={phase}" for phase in ("acting", "verifying")}
    return any(
        event.get("id") == item_id and event.get("event") == "mark" and event.get("detail") in worked
        for event in run["history"]
    )


def boundary_recorded(run: dict, item_id: str) -> bool:
    """True when the newest mark or boundary event for the item is a boundary."""
    for event in reversed(run["history"]):
        if event.get("id") == item_id and event.get("event") in ("mark", "boundary"):
            return event["event"] == "boundary"
    return False


def cmd_boundary(args, config: dict) -> int:
    path = resolve_run_path(config, args.run)
    run = load_run(path)
    current = run.get("current")
    record = run["items"].get(current) if current else None
    if not record or not record.get("outcome"):
        lines = ["Boundary refused: the current item carries no outcome. Nothing was written."]
        emit(lines, {"error": "current item has no outcome", "run": path.stem, "state": state_text(path)})
        return EXIT_AMBIGUOUS
    remaining = len(run["queue"])
    changed = False
    if remaining == 0 and not run.get("ended"):
        apply_end(run)
        changed = True
    if not boundary_recorded(run, current):
        add_history(run, "boundary", current, f"remaining={remaining}")
        changed = True
    if changed:
        save_run(path, run)
    marker = MARKER_FORMAT.format(
        run=path.stem, done=current, remaining=remaining, state=state_text(path)
    )
    lines = summary_lines(run, config) if remaining == 0 else []
    lines.append(marker)
    emit(lines, {
        "run": path.stem,
        "done": current,
        "remaining": remaining,
        "state": state_text(path),
        "ended": run.get("ended"),
        "auto_run": run.get("auto_run"),
        "marker": marker,
    })
    return EXIT_OK


def cmd_end(args, config: dict) -> int:
    path = resolve_run_path(config, args.run)
    run = load_run(path)
    already = bool(run.get("ended"))
    if not already:
        apply_end(run)
        save_run(path, run)
    emit(summary_lines(run, config), {
        "run": path.stem,
        "ended": run["ended"],
        "already_ended": already,
        "state": state_text(path),
    })
    return EXIT_OK


def run_overview(run: dict) -> dict:
    closed = sum(1 for rec in run["items"].values() if rec.get("outcome"))
    return {
        "run": run.get("run_id"),
        "mode": run.get("mode"),
        "queued": len(run["queue"]),
        "popped": len(run["items"]),
        "closed": closed,
        "ended": run.get("ended"),
    }


def cmd_status(args, config: dict) -> int:
    if args.run:
        path = resolve_run_path(config, args.run)
        run = load_run(path)
        overview = run_overview(run)
        head = (
            f"Run {path.stem}: mode={overview['mode']} queued={overview['queued']} "
            f"popped={overview['popped']} closed={overview['closed']} ended={overview['ended']}"
        )
        lines = [head, f"current: {run.get('current')}"]
        emit(lines, {"run": path.stem, "state": state_text(path), "record": run})
        return EXIT_OK
    runs_dir = runs_dir_of(config)
    overviews: list[dict] = []
    lines = []
    for path in sorted(runs_dir.glob("*.json")) if runs_dir.is_dir() else []:
        try:
            overview = run_overview(load_run(path))
        except LoopExit as exc:
            overview = {"run": path.stem, "error": exc.message}
            lines.append(f"{path.stem}: unreadable")
        else:
            lines.append(
                f"{path.stem}: mode={overview['mode']} queued={overview['queued']} "
                f"closed={overview['closed']} ended={overview['ended']}"
            )
        overviews.append(overview)
    if not overviews:
        lines.append("No loop runs.")
    emit(lines, {"runs": overviews})
    return EXIT_OK


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class LoopParser(argparse.ArgumentParser):
    """argparse exits 2 on a usage error; here 2 means a bad run file, so use 1."""

    def error(self, message):
        raise LoopExit(EXIT_USAGE, f"usage error: {message}")


def build_parser() -> argparse.ArgumentParser:
    parser = LoopParser(
        description="Run-state writer for /planwise backlog loop mode.", allow_abbrev=False
    )
    parser.add_argument("--config", type=Path, default=None, help="Path to config.yaml.")
    for name in ACTIONS:
        parser.add_argument(f"--{name}", action="store_true", help=f"The {name} subcommand.")
    parser.add_argument("--run", default=None, help="Run id (file stem) or absolute path to the run file.")
    parser.add_argument("--mode", choices=["all", "specific", "n"], default=None)
    parser.add_argument("--n", type=int, default=None)
    parser.add_argument("--items", default=None, help="Comma-separated ids for --mode specific.")
    parser.add_argument("--priority", default=None)
    parser.add_argument("--abbrev", default=None)
    parser.add_argument(
        "--status", nargs="?", const="", default=None,
        help="Alone: show run status. With --init: a status filter.",
    )
    parser.add_argument("--no-check", action="store_true", dest="no_check")
    parser.add_argument("--id", default=None)
    parser.add_argument("--phase", choices=list(PHASES), default=None)
    parser.add_argument("--outcome", choices=list(OUTCOMES), default=None)
    parser.add_argument(
        "--route", choices=["A", "B"], default=None,
        help="With --mark --outcome: the route worked. Defaults to the item's route_at_init; "
             "with --needs-plan there is no default and the route stays null.",
    )
    parser.add_argument("--note", default=None)
    parser.add_argument(
        "--lessons", default=None,
        help="With --mark: comma-separated lesson ids Phase 8 filed for the item.",
    )
    parser.add_argument(
        "--decision", default=None,
        help="With --mark --outcome SKIPPED: the question, options and evidence to write "
             "into the item file as a ### Q block under ## Open Questions.",
    )
    parser.add_argument(
        "--needs-plan", action="store_true", dest="needs_plan",
        help="With --mark --outcome SKIPPED: write needs_plan: true into the item file "
             "and record the item for a planning session.",
    )
    parser.add_argument(
        "--resolution-file", type=Path, default=None, dest="resolution_file",
        help=f"With --mark --outcome=COMPLETE: a file whose text is appended under {RESOLUTION_HEADING} "
             "in the item file; when the section exists, a dated '### Closed {date}' block is "
             "appended below it. The close counts as unattended only when the run never marked "
             "the item acting or verifying",
    )
    parser.add_argument(
        "--refine-max", type=int, default=0, dest="refine_max",
        help="With --init: refine at most N unrefined items, highest score first (default 0). "
             "--mode specific refines every named unrefined item.",
    )
    parser.add_argument(
        "--refined", choices=list(REFINE_OUTCOMES), default=None,
        help="With --mark, alone: record the refine step's outcome for the item.",
    )
    parser.add_argument(
        "--sub-items", default=None, dest="sub_items",
        help="With --mark --refined DECOMPOSE: comma-separated ids of the sub-items filed.",
    )
    parser.add_argument(
        "--plan-exit", action="store_true", dest="plan_exit",
        help="With --init: queue an unrefined Route C item with no large-scope signal as "
             "disposition `plan`. Pass it only when the hooks module is loaded.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", dest="dry_run",
        help="With --init: print the queue and the exclusions; write no run file.",
    )
    parser.add_argument(
        "--auto-run", default=None, dest="auto_run",
        help="With --init: store this auto run id in the run file as auto_run.",
    )
    parser.add_argument("--check", default=None, help="With --mark, alone: a verify command that ran.")
    parser.add_argument("--exit", type=int, default=None, help="With --mark --check: its exit code.")
    return parser


def _fix_stdout() -> None:
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding and encoding.lower() != "utf-8" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    _fix_stdout()
    try:
        args = build_parser().parse_args(argv)
        actions = [name for name in ACTIONS if getattr(args, name)]
        if args.status is not None and not args.init:
            if args.status != "":
                raise LoopExit(EXIT_USAGE, "--status takes a value only with --init")
            actions.append("status")
        if len(actions) != 1:
            raise LoopExit(
                EXIT_USAGE,
                "give exactly one of --init, --next, --mark, --boundary, --end, --status",
            )
        if args.dry_run and actions[0] != "init":
            raise LoopExit(EXIT_USAGE, "--dry-run applies to --init only")
        if args.plan_exit and not args.init:
            raise LoopExit(EXIT_USAGE, "--plan-exit applies to --init only")
        if args.auto_run is not None and not args.init:
            raise LoopExit(EXIT_USAGE, "--auto-run applies to --init only")
        try:
            config = load_config(Path(__file__), config_path=args.config)
        except FileNotFoundError as exc:
            raise LoopExit(EXIT_USAGE, str(exc))
        handler = {
            "init": cmd_init, "next": cmd_next, "mark": cmd_mark,
            "boundary": cmd_boundary, "end": cmd_end, "status": cmd_status,
        }[actions[0]]
        return handler(args, config)
    except LoopExit as exc:
        emit([exc.message], {"error": exc.message, **exc.extra})
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
