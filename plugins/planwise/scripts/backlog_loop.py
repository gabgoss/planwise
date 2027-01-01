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
  --next     pop the next still-selectable item and make it `current`; a
             decomposed parent whose sub-items all closed pops as `close`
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
             --refined, alone, records the refine outcome, and DECOMPOSE also
             queues the sub-items next with the parent behind them;
             An item with a `# user-run:` check that no answer records cannot be marked
             COMPLETE. AWAITING_CHECK holds it: the mark writes each check as its own
             `### Q` block and leaves the item's status as it is. A phase mark lists
             such checks under `pending_checks`. The script sees only that a result was
             recorded. The handler reads whether the check passed.
             --check with --exit, alone, records one verify command's result
  --boundary print the marker line the hooks module watches for
  --end      close the run and print the cross-run summary
  --insert   put items filed during the run at the head of an open run's queue,
             in blocker order, with each open blocker they need; --items names
             them, or --decomposed takes every sub-item a DECOMPOSE record of
             the run lists. With --dry-run,
             print the same report and write nothing
  --status   print one run's record, or list every run

Exit codes: 0 ok, 1 usage or config error, 2 run file missing or unparseable
(the file is never touched on this path), 3 ambiguous resume (`current` is in
phase `acting` or `verifying` with no outcome; nothing is written), 4 the run
file could not be saved (run the same command again). A --mark that exits 4
names the item-file writes it made, and the rerun reports them.

`Backlog-Runs/` holds `.json` only. Every backlog reader globs `*.md` at the
top level, so the folder is never read as an item.
"""

import argparse
import contextlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

# Import shared helpers from the sibling scripts
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__
from atomic_replace import remove_retrying, write_text_atomic
from backlog_questions import (
    QUESTION_APPENDED,
    QUESTION_SAME_RUN,
    QuestionError,
    append_question,
    check_question_target,
    decision_block_stands,
    validate_question_text,
)
from config_loader import load_config
from constants import (
    AWAITING_CHECK_REASON,
    CLOSED_STATUSES,
    HOLD_STATUSES,
    IN_A_CYCLE,
    NOT_IN_INDEX_REASON,
    OPEN_STATUSES,
    PLANNING_REASON,
    PLANNING_STATUS,
    UNREADABLE_BODY_REASON,
)
from install_check import state_file, state_files
from item_shape import USER_CHECK_LABEL, _reads_true
from markdown_parser import normalize_id
from parse_backlog import (
    FilterCriteria,
    _enumerate_generated_files,
    _index_naming,
    _read_backlog_items,
    blocker_closure,
    blocking_rows_map,
    collect_archived_closed_ids,
    cycle_members,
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
    read_item_for_report,
    read_item_frontmatter,
    ready_to_close_block,
)
from update_backlog import (
    RESOLUTION_HEADING,
    ResolutionFileError,
    _find_items_by_id,
    append_resolution_section,
    has_closed_frontmatter,
    read_resolution_file,
    resolution_recorded,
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
EXIT_SAVE_FAILED = 4
# The record key an outcome mark holds while it writes the item file.
PENDING_MARK_KEY = "pending_mark"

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
OPEN_QUESTIONS_REASON = "open questions unanswered"
OPEN_QUESTIONS_NOTE = "open-questions-unanswered"
# A parent queued to be closed whose sub-items do not all read closed and linked to it.
NOT_READY_NOTE = "not ready to close"
# The item file gives no body: no file, no frontmatter block, or not UTF-8. A
# route from empty signals would read as a real one.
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
# The disposition of a decomposed parent whose sub-items are all closed, and of a built item
# whose user checks are all recorded: the handler proves the item's own criteria, then closes
# it or skips it. Nothing is built.
CLOSE_DISPOSITION = "close"
# What a person does to clear each exclusion, one `{reason}: {action}` line per reason
# constant. The report, the JSON line and the run file carry each line once, by reason.
CLEARING_ACTIONS = {
    NOT_IN_INDEX_REASON: (
        f"{NOT_IN_INDEX_REASON}: regenerate the index with generate_backlog_index.py --write, then name the item again"
    ),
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
    UNREADABLE_BODY_REASON: (
        f"{UNREADABLE_BODY_REASON}: scripts/score_backlog.py --route --id <id> names the cause; fix the file, "
        "or run /planwise upgrade for an item with no frontmatter block"
    ),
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
ACTIONS = ("init", "next", "mark", "boundary", "end", "insert")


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
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    # JSON leaves these three characters as they are, and `splitlines()` of a caller splits at them.
    for char in "\x85\u2028\u2029":
        text = text.replace(char, f"\\u{ord(char):04x}")
    print(text)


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
            # 0o666 is the mode of a normal new file. `save_run` keeps the mode it finds here.
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666))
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
    """A `--run` value is a file stem or an absolute path to the run file. In a linked worktree, a
    stem with no file there resolves to the main checkout's run file."""
    if not run:
        raise LoopExit(EXIT_USAGE, "--run is required for this subcommand")
    if os.path.isabs(run) or "/" in run or "\\" in run:
        return Path(run)
    name = run if run.endswith(".json") else f"{run}.json"
    return state_file(runs_dir_of(config), name)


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
    """Write atomically. A save that still fails is exit 4, and the run file keeps
    its bytes."""
    try:
        write_text_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    except OSError as exc:
        raise LoopExit(
            EXIT_SAVE_FAILED,
            f"could not save the run file {state_text(path)}: {exc}. "
            "This save did not change it. Run the same command again.",
        )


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
    frontmatter = read_item_for_report(path)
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
    try:
        frontmatter = read_item_frontmatter(path)
    except UnicodeDecodeError:
        # No write can reach this file, so report the row's status and no path.
        return None, str(row["status"]).strip().upper()
    return path, str(frontmatter.get("status") or row["status"]).strip().upper()


def blocker_closed_now(config: dict, rows_by_norm: dict, blocker: str, cache: dict) -> bool:
    """True when the blocker's own file says closed, or the file is in the archive.

    The hub row alone is not trusted, because the index may not be
    regenerated yet after a close. A blocker found nowhere stays open.
    """
    row = rows_by_norm.get(blocker)
    path = get_first_file_path(row, config["_backlog_dir"]) if row else None
    if path is not None and path.exists():
        frontmatter = read_item_for_report(path)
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


def live_rows(config: dict, rows_by_norm: dict, rows: list, cache: dict) -> list[tuple[str, str]]:
    """Blocking rows with each status read from the item files.

    The hub row may not be regenerated yet after a close, so `--init`,
    `--insert` and `--next` all decide a ready parent from this.
    """
    return [
        (row_id, "COMPLETE" if blocker_closed_now(config, rows_by_norm, normalize_id(row_id), cache) else "NOT_STARTED")
        for row_id, _status in rows
    ]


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
    rows = live_rows(config, rows_by_norm, cache["blocking"].get(normalize_id(item_id), []), cache)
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
# Eligibility shared by --init and --insert
# ---------------------------------------------------------------------------


def is_ready_parent(signals: dict) -> bool:
    """A decomposed parent whose sub-items all closed. Only its close is left."""
    return bool((signals["ready_to_close"] or {}).get("ready"))


def verdict_of(config: dict, item: dict, frontmatter: dict, blocking: dict) -> tuple[dict | None, str | None]:
    """The item's route signals, and the reason that holds it whatever the cap."""
    if not frontmatter:
        # `load_scored_items` reads open-status rows only. A row in another
        # status is read here, so it is judged by its own file.
        frontmatter = read_item_for_report(get_first_file_path(item, config["_backlog_dir"]))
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
    if "_body" not in frontmatter:
        return None, UNREADABLE_BODY_REASON
    # Read-only pre-flight, in this order: a legacy decision section still
    # waiting for an answer, then a placement verdict. Neither is written.
    if loop_sections(frontmatter.get("_body") or ""):
        return None, DECISION_PENDING_REASON
    signals = compute_route_signals(
        item, frontmatter, config, blocking_rows=blocking.get(normalize_id(item["id"]), [])
    )
    shape = signals["shape"]
    # One held check is enough: only a run that built the item asks for a check. So the
    # check comes before any question about a new file.
    check_states = set(shape["user_check_states"].values())
    if "held" in check_states:
        return signals, AWAITING_CHECK_REASON
    # A ready parent builds nothing, and an item with a recorded check is built, so no
    # file of either one needs a placement decision, and no route holds it.
    builds = not is_ready_parent(signals) and "recorded" not in check_states
    if builds and (signals["scoped_rules"] or {}).get("verdict") == VERDICT_PLACEMENT:
        return signals, PLACEMENT_REASON
    if shape["open_questions"] == "unanswered":
        return signals, OPEN_QUESTIONS_REASON
    if builds and signals["route"] == "C" and shape["shape_ok"]:
        # A refined item that fails the shape gate is refined again below.
        return signals, EXCLUDED_REASON
    return signals, None


def disposition_of(signals: dict, wants_refine: bool, plan_exit: bool) -> tuple[str | None, str | None]:
    """The disposition of an item no gate holds, or the reason it is left out.

    An item with nothing left to build is queued to be closed, never refined. Past
    the refine cap, an unrefined Route C item keeps its old exclusion: a strong
    scope signal defers it to a planning session, and the conservative default
    branch means it needs refining first.
    """
    if closes_now(is_ready_parent(signals), signals["shape"]):
        return CLOSE_DISPOSITION, None
    if wants_refine:
        return "refine", None
    if signals["route"] in ("A", "B"):
        return "run", None
    if plan_exit and signals["route"] == "C" and not signals["large_scope"]:
        return "plan", None
    return None, EXCLUDED_REASON if signals["large_scope"] else NEEDS_REFINE_REASON


def excluded_entry(item: dict, signals: dict | None, reason: str) -> dict:
    return {
        "id": item["id"],
        "route": signals["route"] if signals else None,
        "large_scope": bool(signals and signals["large_scope"]),
        "reason": reason,
        "feature": item["feature"],
        "refined": bool(signals and signals["shape"]["refined"]),
    }


def queue_meta_entry(item: dict, signals: dict, disposition: str, score: int) -> dict:
    return {
        "route_at_init": signals["route"],
        "score": score,
        "feature": item["feature"],
        "refined_at_init": signals["shape"]["refined"],
        "disposition_at_init": disposition,
    }


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


def filed_during_run(run: dict, config: dict) -> list[dict]:
    """Hub rows whose id was not known at init: items filed during the run."""
    known = {normalize_id(i) for i in run.get("known_ids_at_init", [])}
    # An item --insert queued is part of the run, so it is not listed as left out.
    known |= {normalize_id(i) for i in run.get("queue_meta", {})}
    return [
        row for row in _read_hub_family_items(config["_index_path"], config["_backlog_dir"])
        if normalize_id(row["id"]) not in known
    ]


def passes_of(record: dict) -> list[dict]:
    """Every record of one item, oldest first. `--next` keeps the earlier ones under `passes`."""
    return [*record.get("passes", []), record]


def refine_of(record: dict) -> dict | None:
    """The refine outcome of the newest pass that has one."""
    return next((one["refine"] for one in reversed(passes_of(record)) if one.get("refine")), None)


def split_records(run: dict) -> list[tuple[str, str]]:
    """`(sub-item, parent)` for every sub-item a DECOMPOSE record of the run lists."""
    pairs: list[tuple[str, str]] = []
    for parent, record in run["items"].items():
        refine = refine_of(record) or {}
        if refine.get("outcome") == "DECOMPOSE":
            pairs.extend((sub_item, parent) for sub_item in refine.get("sub_items") or [])
    return pairs


def reason_text(reasons: dict[str, str]) -> str:
    """`{blocker} ({reason}), ...` for the blockers that could not queue."""
    return ", ".join(f"{blocker} ({reason})" for blocker, reason in reasons.items())


def waiting_lines(waiting: list[dict]) -> list[str]:
    """The Waiting section for the init report and the end summary; empty for none."""
    if not waiting:
        return []
    return [WAITING_HEADING] + [
        # An entry without `reasons` comes from `--insert` or an older run file.
        f"  {entry['id']}  waits for {reason_text(entry['reasons'])}" if entry.get("reasons")
        else f"  {entry['id']}  (waits for {', '.join(entry['blocked_by'])})"
        for entry in waiting
    ]


def summary_lines(run: dict, config: dict) -> list[str]:
    meta = run.get("queue_meta", {})
    # Popped items in the order they ran, then the queue, then any entry left.
    # --insert queues ahead of items that were listed first.
    order = list(dict.fromkeys([*run["items"], *run["queue"], *meta]))
    lines = [
        f"Loop summary for run {run.get('run_id')}",
        "| ID | Feature | Route | Outcome | Refine |",
        "|----|---------|-------|---------|--------|",
    ]
    for item_id in order:
        rec = run["items"].get(item_id)
        info = meta.get(item_id, {})
        feature = info.get("feature") or ""
        refine = (refine_of(rec or {}) or {}).get("outcome") or "-"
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
    # A re-popped item keeps its checks and lessons on the earlier pass.
    checked = [
        (key, checks) for key, rec in run["items"].items()
        if (checks := [check for one in passes_of(rec) for check in one.get("checks") or []])
    ]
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
        refine = refine_of(rec)
        if refine:
            refined.setdefault(refine["outcome"], []).append(key)
    if refined:
        lines.append("Refine outcomes:")
        lines.extend(
            f"  {outcome}: {', '.join(refined[outcome])}" for outcome in REFINE_OUTCOMES if outcome in refined
        )
    if refined.get("QUESTIONS"):
        lines.append("Open questions written (answer in each item's ## Open Questions):")
        lines.extend(f"  {key}" for key in refined["QUESTIONS"])
    needs_input = [
        key for key, rec in run["items"].items() if any(one.get("user_input_needed") for one in passes_of(rec))
    ]
    if needs_input:
        lines.append("User input needed (see the ### Q block under ## Open Questions in each item file):")
        lines.extend(f"  {key}" for key in needs_input)
    lessons = [
        (key, ids) for key, rec in run["items"].items()
        if (ids := list(dict.fromkeys(i for one in passes_of(rec) for i in one.get("lessons") or [])))
    ]
    if lessons:
        lines.append("Lessons filed during this run:")
        lines.extend(f"  {key}: {', '.join(ids)}" for key, ids in lessons)
    inserted = [(key, info["enqueued_from"]) for key, info in meta.items() if "enqueued_from" in info]
    if inserted:
        lines.append("Queued during this run:")
        lines.extend(f"  {key}  (from {source})" if source else f"  {key}" for key, source in inserted)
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
    # A blocker closed in its own file is not open, though a stale hub row may
    # say so. `--next` and `--insert` read it the same way.
    rows_by_norm = {
        normalize_id(row["id"]): row
        for row in _read_hub_family_items(config["_index_path"], config["_backlog_dir"])
    }
    cache: dict = {}
    blocked_by = {
        key: [b for b in blockers if not blocker_closed_now(config, rows_by_norm, b, cache)]
        for key, blockers in open_blocker_map(config, rows=hub_rows).items()
    }
    # Closed rows stay in this map, so a parent whose sub-items all closed is still seen.
    blocking_rows = {
        key: live_rows(config, rows_by_norm, rows, cache)
        for key, rows in blocking_rows_map(config, rows=hub_rows).items()
    }

    criteria = FilterCriteria(
        status=args.status or None, priority=args.priority, abbrev=args.abbrev
    )
    selectable, held = filter_items(items, criteria, blocked_by)

    # The chosen items: the named ids in mode `specific`, else the filtered set.
    # An item on hold is never chosen, so nothing is added for it. In mode
    # `specific` only the named items are judged and reported.
    named: dict[str, str] = {}
    if args.mode == "specific":
        for raw in args.items.split(","):
            raw = raw.strip()
            if raw and normalize_id(raw) not in named:
                named[normalize_id(raw)] = raw
        selectable = [item for item in selectable if normalize_id(item["id"]) in named]
    chosen = [
        normalize_id(item["id"]) for item in [*selectable, *held]
        if item["status"].upper() not in HOLD_STATUSES
    ]
    if args.mode == "specific":
        filtered = set(chosen)
        chosen = [key for key in named if key in filtered]
    # Every open blocker up their chains joins the pool, whatever the filters
    # say. `pulled` holds the ids the run adds.
    pulled = blocker_closure(chosen, blocked_by)[len(chosen):]
    in_pool = {normalize_id(item["id"]) for item in [*selectable, *held]}
    every_selectable, every_held = filter_items(items, FilterCriteria(), blocked_by)
    missing_keys = set(pulled) - in_pool
    selectable += [item for item in every_selectable if normalize_id(item["id"]) in missing_keys]
    held += [item for item in every_held if normalize_id(item["id"]) in missing_keys]

    # An item on hold never joins a run. An item that only waits for an open
    # blocker is a candidate: it joins when every blocker is in the same run.
    candidates = {
        normalize_id(item["id"]): item for item in held if item["status"].upper() not in HOLD_STATUSES
    }

    def by_score(pair: tuple) -> tuple:
        return (-score_of(scores, pair[0]["id"]), pair[0]["id"])

    # Load the rule scopes once for the whole run; every item's route reads them.
    config = {**config, RULE_SCOPES_KEY: load_rule_scopes(config["_project_root"])}

    verdict_cache: dict[str, tuple[dict | None, str | None]] = {}

    def verdict(item: dict) -> tuple[dict | None, str | None]:
        if item["id"] not in verdict_cache:
            verdict_cache[item["id"]] = verdict_of(config, item, frontmatters.get(item["id"], {}), blocking_rows)
        return verdict_cache[item["id"]]

    # First pass, in index order: the reasons that hold whatever the cap.
    verdicts: list[tuple[dict, dict | None, str | None]] = [(item, *verdict(item)) for item in selectable]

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
    # An added blocker is used only when it sits up the chain of a chosen item
    # that every gate lets queue. A spare one is dropped below, so it takes no
    # refine slot.
    pool = {normalize_id(i["id"]): i for i in [*selectable, *held]}
    free = [
        key for key in [*chosen, *pulled]
        if key in pool and pool[key]["status"].upper() not in HOLD_STATUSES and verdict(pool[key])[1] is None
    ]
    able = set(order_with_blockers(free, blocked_by)[0])
    used = set(blocker_closure([key for key in chosen if key in able], blocked_by))
    spare = set(pulled) - used

    if args.mode == "specific":
        refine_ids = {item["id"] for item, _signals in unrefined}
        refine_left = 0
    else:
        answered_ids = {
            item["id"] for item, signals in unrefined
            if signals["shape"]["open_questions"] == "answered"
        }
        spare_ids = {item["id"] for item, _signals in unrefined if normalize_id(item["id"]) in spare}
        remaining = [item for item, _signals in unrefined if item["id"] not in answered_ids | spare_ids]
        refine_ids = answered_ids | spare_ids | {item["id"] for item in remaining[: args.refine_max]}
        # The cap goes to unblocked items first. A candidate takes what is left.
        refine_left = max(0, args.refine_max - len(remaining))

    eligible: list[tuple[dict, dict, str]] = []
    excluded: list[dict] = []
    for item, signals, reason in verdicts:
        if reason is None:
            disposition, reason = disposition_of(signals, item["id"] in refine_ids, args.plan_exit)
            if disposition:
                eligible.append((item, signals, disposition))
                continue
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
        signals, reason = verdict(item)
        if reason is None:
            shape = signals["shape"]
            wants_refine = False
            if not shape["shape_ok"] and not closes_now(is_ready_parent(signals), shape):
                answered = shape["open_questions"] == "answered"
                free_slot = args.mode == "specific" or answered or key in spare
                if free_slot or refine_left > 0:
                    if not free_slot:
                        refine_left -= 1
                    wants_refine = True
            disposition, reason = disposition_of(signals, wants_refine, args.plan_exit)
            if disposition:
                pair_of[key] = (item, signals, disposition)
                return True
        excluded.append(excluded_entry(item, signals, reason))
        return False

    warnings: list[str] = []
    # Mode `specific` names its dropped items in the warnings instead.
    waiting: list[dict] = []
    held_by_norm = {normalize_id(h["id"]): h for h in held}
    known_norm = {normalize_id(i["id"]) for i in items}

    def why_not_queued(key: str, admitted: set[str]) -> str:
        """Why one open blocker cannot join this run."""
        if cycle_members([key], blocked_by):
            return IN_A_CYCLE
        excluded_reason = {normalize_id(e["id"]): e["reason"] for e in excluded}
        if key in excluded_reason:
            return excluded_reason[key]
        if key in held_by_norm and held_by_norm[key]["status"].upper() in HOLD_STATUSES:
            return f"on hold, status {held_by_norm[key]['status']}"
        if key not in known_norm:
            return NOT_IN_INDEX_REASON
        further = [shown_id.get(b, b) for b in blocked_by.get(key, []) if b not in admitted]
        return f"waits for {', '.join(further)}" if further else "not queued"

    def missing_blockers(key: str, admitted: set[str]) -> dict[str, str]:
        """Every blocker up the chain of `key` that cannot join the run, with its reason."""
        direct = blocked_by.get(key, [])
        return {
            shown_id.get(b, b): why_not_queued(b, admitted)
            # An item that blocks itself names itself.
            for b in blocker_closure(direct, blocked_by) if b not in admitted and (b != key or key in direct)
        }

    if args.mode == "specific":
        # The user's order, over the named ids that can queue at all, then the
        # blockers the run adds.
        base = [key for key in [*named, *pulled] if key in pair_of or key in candidates]
        queue_keys, left_out = order_with_blockers(base, blocked_by, accept)
    else:
        # Score order, with each candidate at the place its own score gives it.
        # An added blocker sorts last, so it is placed only where the item it
        # blocks needs it.
        # The sort puts `plan` items after run items, so a `plan` item leads only when
        # nothing else queues before it or it blocks the first item. The warning below covers that.
        added_keys = set(pulled)
        ranked = sorted(
            [*eligible, *((item, None, "") for item in candidates.values())],
            key=lambda pair: (normalize_id(pair[0]["id"]) in added_keys, pair[2] == "plan", *by_score(pair)),
        )
        base = [normalize_id(pair[0]["id"]) for pair in ranked]
        queue_keys, left_out = order_with_blockers(
            base, blocked_by, accept, limit=args.n if args.mode == "n" else None
        )
    admitted = set(base) - set(left_out)

    # An added blocker stays only while a queued item waits for it.
    needed: set[str] = set()
    kept: list[str] = []
    for key in reversed(queue_keys):
        if key not in pulled or key in needed:
            kept.append(key)
            needed.update(blocked_by.get(key, []))
    queue_keys = kept[::-1]

    reported: set[str] = set()
    if args.mode == "specific":
        listed = {key: index for index, key in enumerate(base)}
        queued = set(queue_keys)
        excluded_reason = {normalize_id(e["id"]): e["reason"] for e in excluded}
        for key, raw in named.items():
            if key in queued:
                later = sorted(
                    (b for b in set(blocked_by.get(key, [])) if b not in pulled and listed[b] > listed[key]),
                    key=listed.__getitem__,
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
                reported.add(excluded_reason[key])
                if excluded_reason[key] in (
                    PLANNING_REASON, NEEDS_PLAN_REASON, DECISION_PENDING_REASON, PLACEMENT_REASON,
                    AWAITING_CHECK_REASON, OPEN_QUESTIONS_REASON, UNREADABLE_BODY_REASON,
                ):
                    why = excluded_reason[key]
                else:
                    why = "route C is deferred in loop mode"
            elif key in held_by_norm and held_by_norm[key]["status"].upper() in HOLD_STATUSES:
                why = f"on hold (status {held_by_norm[key]['status']})"
            elif key in held_by_norm and key not in pulled:
                reasons = missing_blockers(key, admitted)
                reported.update(reasons.values())
                why = f"blocked by {reason_text(reasons)}"
            elif key in known_norm:
                why = "filtered out or not open"
            else:
                why = NOT_IN_INDEX_REASON
            warnings.append(f"warning: item {raw} dropped: {why}")
    else:
        # An item its own gate refused is already listed under `Excluded:`.
        refused = {normalize_id(entry["id"]) for entry in excluded}
        waiting = [
            {
                "id": shown_id.get(k, k),
                "blocked_by": [shown_id.get(b, b) for b in blocked_by.get(k, [])],
                "reasons": missing_blockers(k, admitted),
            }
            for k in left_out
            if k not in refused
        ]
    # A blocker the filters hid is listed nowhere on its own. The line of the
    # item that waits for it names it.
    excluded = [entry for entry in excluded if normalize_id(entry["id"]) not in missing_keys]
    waiting = [entry for entry in waiting if normalize_id(entry["id"]) not in missing_keys]
    for key in queue_keys:
        if key in pulled:
            behind = [shown_id.get(k, k) for k in queue_keys if key in blocked_by.get(k, [])]
            warnings.append(f"note: added blocker {shown_id.get(key, key)} ahead of {', '.join(behind)}.")
    queue_pairs = [pair_of[key] for key in queue_keys]
    if args.plan_exit and not args.auto_run and queue_pairs and queue_pairs[0][2] == "plan":
        warnings.append(
            f"plan item {queue_pairs[0][0]['id']} is first in the queue: "
            "the first iteration is not armed, so the loop skips it"
        )

    queue = [pair[0]["id"] for pair in queue_pairs]
    queue_meta = {}
    for pair in queue_pairs:
        meta = queue_meta_entry(pair[0], pair[1], pair[2], score_of(scores, pair[0]["id"]))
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
    # reason, so a long list does not repeat the action text in the JSON line. A blocker
    # that no list shows still holds what waits for it, so its reason has its action too.
    held_back = reported | {reason for entry in waiting for reason in entry["reasons"].values()}
    clearing_actions = {
        reason: CLEARING_ACTIONS[reason]
        for reason in [*(entry["reason"] for entry in excluded), *sorted(held_back)]
        if reason in CLEARING_ACTIONS
    }
    if excluded:
        report.append("Excluded:")
        for entry in excluded:
            scope = " (large scope)" if entry["large_scope"] else ""
            report.append(f"  {entry['id']}  route {entry['route'] or '-'}  {entry['reason']}{scope}")
    if clearing_actions:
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
        "plan_exit": bool(args.plan_exit),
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
        # Remove the claimed name. What refused the save may refuse this too, and the
        # first error is the one to report.
        with contextlib.suppress(OSError):
            remove_retrying(path)
        raise

    emit([f"Loop run {run_id}: {counts}", *report], {"run": run_id, "state": state_text(path), **result})
    return EXIT_OK


def insert_items(config: dict, run: dict, named: list[str], source: str | None) -> dict:
    """Queue `named` at the head of the run, in blocker order, and record what stayed out.

    Every open blocker up their chains that the run does not hold is added, as
    `--init` adds it, and queues only while a named item waits for it. The
    queued items keep their order behind the head. Only a queued blocker of an
    added item moves ahead. An item is named, as in `--mode specific`, so an
    unrefined one is refined whatever `--refine-max` said. Each id gets the
    verdict `--init` would give it. Changes `run`; the caller saves it.
    """
    hub_rows = hub_family_rows(config)
    refuse_repeated_row_ids(hub_rows)
    items, frontmatters, scores, _open_ids = load_scored_items(config)
    refuse_repeated_row_ids(items)
    rows = _read_hub_family_items(config["_index_path"], config["_backlog_dir"])
    rows_by_norm = {normalize_id(row["id"]): row for row in rows}
    by_norm = {normalize_id(item["id"]): item for item in items}
    blocked_by = open_blocker_map(config, rows=hub_rows)
    cache: dict = {}
    blocking_rows = {
        key: live_rows(config, rows_by_norm, rows, cache)
        for key, rows in blocking_rows_map(config, rows=hub_rows).items()
    }
    config = {**config, RULE_SCOPES_KEY: load_rule_scopes(config["_project_root"])}

    queued = {normalize_id(item_id): item_id for item_id in run["queue"]}
    # Every id the run ever popped is worked, and is not queued again from here.
    worked = {normalize_id(key) for key in run["items"]}
    parent_of = {normalize_id(sub_item): parent for sub_item, parent in split_records(run)}

    def shown(key: str) -> str:
        item = by_norm.get(key)
        return item["id"] if item else key

    def open_now(key: str) -> list[str]:
        return [b for b in blocked_by.get(key, []) if not blocker_closed_now(config, rows_by_norm, b, cache)]

    def status_of(key: str) -> str:
        item = by_norm[key]
        return str(frontmatters.get(item["id"], {}).get("status") or item["status"]).strip().upper()

    admitted: dict[str, tuple[dict, dict, str]] = {}
    refused: list[dict] = []
    excluded: list[dict] = []

    def judge(key: str) -> None:
        item = by_norm[key]
        signals, reason = verdict_of(config, item, frontmatters.get(item["id"], {}), blocking_rows)
        if reason is None:
            # A named item is refined whenever its shape gate fails, and a Route C
            # item that passes it was excluded above, so `plan` has no case here.
            disposition, reason = disposition_of(signals, not signals["shape"]["shape_ok"], plan_exit=False)
            if disposition:
                admitted[key] = (item, signals, disposition)
                return
        excluded.append(excluded_entry(item, signals, reason))

    seen: set[str] = set()
    chosen: list[str] = []
    for raw in named:
        key = normalize_id(raw)
        if key in seen:
            continue
        seen.add(key)
        item = by_norm.get(key)
        status = status_of(key) if item else ""
        why = None
        if key in worked:
            why = "already worked in this run"
        elif key in queued:
            why = "already queued"
        elif status in CLOSED_STATUSES or (item is None and blocker_closed_now(config, rows_by_norm, key, cache)):
            why = "closed"
        elif item is None:
            why = NOT_IN_INDEX_REASON
        elif status in HOLD_STATUSES:
            why = f"on hold (status {status})"
        if why:
            refused.append({"id": shown(key) if item else raw, "reason": why})
            continue
        chosen.append(key)

    # An item joins only when each open blocker is queued, joins with it, or is
    # the item being worked now. A blocker this run already closed out and left
    # open will not be worked again, so nothing above it is added.
    current = run.get("current")
    if current and (run["items"].get(current) or {}).get("outcome") is None:
        in_hand = {normalize_id(current)}
    else:
        in_hand = set()
    live = {key: open_now(key) for key in blocked_by if key not in worked}
    pulled = [
        key for key in blocker_closure(chosen, live)[len(chosen):]
        if key not in seen and key not in queued and key not in worked and key not in in_hand
    ]
    for key in chosen:
        judge(key)
    for key in pulled:
        if key in by_norm and status_of(key) not in HOLD_STATUSES:
            judge(key)

    # Dropping one item can leave another waiting, so repeat until stable.
    waiting: list[dict] = []
    dropped = True
    while dropped:
        dropped = False
        for key in list(admitted):
            missing = [b for b in open_now(key) if b not in queued and b not in in_hand and b not in admitted]
            if missing:
                del admitted[key]
                waiting.append({"id": shown(key), "blocked_by": [shown(b) for b in missing]})
                dropped = True

    # An added blocker stays only while a named item waits for it.
    needed = set(blocker_closure([key for key in chosen if key in admitted], live))
    for key in pulled:
        if key not in needed:
            admitted.pop(key, None)

    # The head is the added items and every queued item they wait for. An item
    # in a cycle never joins, so build the head again without it, or a queued
    # item it named would move for nothing.
    while True:
        head = list(admitted)
        for key in head:
            head.extend(b for b in open_now(key) if b in queued and b not in head)
        order, in_cycle = order_with_blockers(head, {k: [b for b in open_now(k) if b in head] for k in head})
        stuck = [key for key in in_cycle if key in admitted]
        if not stuck:
            break
        for key in stuck:
            waiting.append({"id": shown(key), "blocked_by": [shown(b) for b in open_now(key)]})
            del admitted[key]

    queued_now: list[tuple[str, str, str | None]] = []
    for key in order:
        if key not in admitted:
            continue
        item, signals, disposition = admitted[key]
        meta = queue_meta_entry(item, signals, disposition, score_of(scores, item["id"]))
        waits_for = [shown(b) for b in open_now(key)]
        if waits_for:
            meta["blocked_by_at_init"] = waits_for
        # An added blocker did not come from `source`.
        origin = (source if key not in pulled else None) or parent_of.get(key)
        meta["enqueued_from"] = origin
        run.setdefault("queue_meta", {})[item["id"]] = meta
        queued_now.append((item["id"], disposition, origin))

    moved = set(order)
    run["queue"] = [queued.get(key) or shown(key) for key in order] + [
        item_id for item_id in run["queue"] if normalize_id(item_id) not in moved
    ]
    notes = []
    for key in order:
        if key in pulled and key in admitted:
            behind = [item_id for item_id in run["queue"] if key in open_now(normalize_id(item_id))]
            notes.append(f"note: added blocker {shown(key)} ahead of {', '.join(behind)}.")
    # One entry per id: a later insert replaces what an earlier one recorded.
    decided = {normalize_id(item_id) for item_id, _d, _s in queued_now}
    decided |= {normalize_id(entry["id"]) for entry in excluded + waiting}
    run["excluded"] = [e for e in run["excluded"] if normalize_id(e["id"]) not in decided] + excluded
    run["waiting"] = [e for e in run.get("waiting") or [] if normalize_id(e["id"]) not in decided] + waiting
    return {
        "queued": queued_now,
        "excluded": excluded,
        "waiting": waiting,
        "refused": refused,
        "notes": notes,
        "decided": bool(decided),
    }


def insert_lines(result: dict) -> list[str]:
    lines = [
        f"Queued {item_id} ({disposition})" + (f" from {source}" if source else "")
        for item_id, disposition, source in result["queued"]
    ]
    lines.extend(f"Excluded {entry['id']}: {entry['reason']}" for entry in result["excluded"])
    lines.extend(f"Waiting {entry['id']} (waits for {', '.join(entry['blocked_by'])})" for entry in result["waiting"])
    lines.extend(f"Not queued {entry['id']}: {entry['reason']}" for entry in result["refused"])
    return lines + result["notes"]


def insert_payload(run: dict, result: dict) -> dict:
    return {
        "queued": [item_id for item_id, _d, _s in result["queued"]],
        "excluded": [{"id": e["id"], "reason": e["reason"]} for e in result["excluded"]],
        "waiting": result["waiting"],
        "refused": result["refused"],
        "remaining": len(run["queue"]),
    }


def add_insert_history(run: dict, item_id: str | None, result: dict) -> None:
    ids = ",".join(queued for queued, _d, _s in result["queued"])
    add_history(
        run, "insert", item_id,
        f"queued={ids or '-'} excluded={len(result['excluded'])} waiting={len(result['waiting'])}",
    )


def queue_split(config: dict, run: dict, parent: str, sub_items: list[str]) -> tuple[list[str], dict]:
    """Queue a split item's sub-items next, and the parent behind them to be closed.

    The parent goes directly behind the last of its sub-items in the queue. With
    none there it goes to the head, where `--next` skips it as `blocker-open`
    while a sub-item stays open.
    """
    # A repeated record places the parent again, never twice.
    run["queue"] = [item_id for item_id in run["queue"] if normalize_id(item_id) != normalize_id(parent)]
    result = insert_items(config, run, sub_items, parent)
    lines = insert_lines(result)
    unknown = {normalize_id(e["id"]) for e in result["refused"] if e["reason"] == NOT_IN_INDEX_REASON}
    split = {normalize_id(sub_item) for sub_item in sub_items}
    if split <= unknown:
        lines.append(f"{parent} is not queued again: the backlog index holds none of its sub-items")
    else:
        at = max((i + 1 for i, item_id in enumerate(run["queue"]) if normalize_id(item_id) in split), default=0)
        run["queue"].insert(at, parent)
        run["queue_meta"][parent]["disposition_at_init"] = "close"
        where = f"behind {run['queue'][at - 1]}" if at else "at the head"
        lines.append(f"Queued {parent} (close) {where}")
    if result["decided"]:
        add_insert_history(run, parent, result)
    return lines, insert_payload(run, result)


def cmd_insert(args, config: dict) -> int:
    """Put items filed during the run at the head of the queue, blockers first."""
    named = [part.strip() for part in (args.items or "").split(",") if part.strip()]
    if bool(named) == bool(args.decomposed):
        raise LoopExit(EXIT_USAGE, "--insert needs exactly one of --items or --decomposed")
    path = resolve_run_path(config, args.run)
    run = load_run(path)
    refuse_if_ended(run, {"run": path.stem, "state": state_text(path)})
    if args.decomposed:
        held = {normalize_id(item_id) for item_id in [*run["queue"], *run["items"]]}
        named = [sub_item for sub_item, _parent in split_records(run) if normalize_id(sub_item) not in held]

    result = insert_items(config, run, named, args.source)
    lines = insert_lines(result)
    lines.append(
        f"Insert: queued={len(result['queued'])} excluded={len(result['excluded'])} "
        f"waiting={len(result['waiting'])} refused={len(result['refused'])} queue={len(run['queue'])}"
        + (" (dry run, nothing written)" if args.dry_run else "")
    )
    if not args.dry_run and result["decided"]:
        add_insert_history(run, None, result)
        save_run(path, run)
    emit(lines, {
        "run": path.stem,
        **insert_payload(run, result),
        "dry_run": args.dry_run,
        "state": state_text(path),
    })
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

    def store(item_id: str, record: dict) -> None:
        # A parent popped again keeps each earlier record under `passes`.
        earlier = run["items"].get(item_id)
        if earlier is not None:
            record["passes"] = [*earlier.pop("passes", []), earlier]
        run["items"][item_id] = record

    def skip(item_id: str, record: dict, note: str) -> None:
        record.update(phase="closed", outcome="SKIPPED", started=None, closed=now_iso(), note=note)
        store(item_id, record)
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
        # A file that lost its frontmatter after it was queued has no route.
        if "_body" not in live_frontmatter:
            skip(item_id, record, UNREADABLE_BODY_REASON)
            continue
        # The refine state is read from the live file, not from init.
        shape = compute_item_shape(live_frontmatter)
        queued_as = info.get("disposition_at_init") or "run"
        # A parent also gets ready when its last sub-item closes during the run.
        ready_parent = ready_to_close_now(config, rows_by_norm, item_id, live_frontmatter, live_blockers)
        check_recorded = shape["user_check"] == "recorded"
        if queued_as == CLOSE_DISPOSITION and not (ready_parent or check_recorded):
            # An unrefined parent here has a part still open, or one it does not name.
            skip(item_id, record, NO_LONGER_SELECTABLE if shape["refined"] else NOT_READY_NOTE)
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
        store(item_id, record)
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

    A DECOMPOSE record also queues the sub-items next and the item behind them.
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
    lines = [f"Recorded refine outcome for {key}: {detail}"]
    queued_split: dict = {}
    if args.refined == "DECOMPOSE":
        split_lines, queued_split = queue_split(config, run, key, sub_items)
        lines.extend(split_lines)
    save_run(path, run)
    emit(lines, {
        "run": path.stem,
        "id": key,
        "refine": record["refine"],
        **queued_split,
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
    # What an earlier try of this mark saved that it would write, and never finished.
    begun: dict = {}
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
            if args.needs_plan and not has_closed_frontmatter(item_path):
                # Refuse before the question block and the status are written.
                raise LoopExit(
                    EXIT_USAGE,
                    f"--needs-plan could not write needs_plan into the item file for {key} (no_frontmatter)",
                )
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
                restorable = bool(pre_status) and pre_status != "IN_PROGRESS"
                held_before = record.get(PENDING_MARK_KEY)
                begun = begin_mark(path, run, record, args.outcome, {
                    "restore": restorable and status_now == "IN_PROGRESS",
                    "question": args.decision is not None and not decision_block_stands(item_path, path.stem),
                })
                # The question goes first, so a refusal here leaves the item file
                # as it was, and the run file goes back too.
                if args.decision is not None:
                    try:
                        decision_outcome = append_question(item_path, path.stem, args.decision)
                    except QuestionError as exc:
                        if record.get(PENDING_MARK_KEY) != held_before:
                            record.pop(PENDING_MARK_KEY, None)
                            if held_before is not None:
                                record[PENDING_MARK_KEY] = held_before
                            # The refusal is the error to report. A marker that stays
                            # claims nothing the rerun does not find in the item file.
                            with contextlib.suppress(LoopExit):
                                save_run(path, run)
                        raise LoopExit(EXIT_USAGE, f"--decision refused: {exc}")
                if restorable and status_now == "IN_PROGRESS":
                    if sync_yaml_status(item_path, pre_status).outcome == "changed":
                        restored = pre_status
                elif restorable and begun.get("restore") and status_now == pre_status.upper():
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
                record["user_input_needed"] = True
            if args.needs_plan:
                record["needs_plan"] = True
        if resolution_path is not None:
            begun = begin_mark(path, run, record, args.outcome, {
                "resolution": not resolution_recorded(resolution_path, resolution_text),
            })
            resolution_outcome = append_resolution_section(resolution_path, resolution_text).outcome
            if resolution_outcome == "absent_file":
                raise LoopExit(EXIT_USAGE, f"--resolution-file could not find the item file for {key}")
            # The run's history decides the label, not the flag: an item this
            # run marked acting or verifying was worked, so it is a fix.
            if not item_was_worked(run, key):
                record["unattended_close"] = True
            resolution_written = resolution_outcome in ("appended", "closed_block") or bool(
                begun.get("resolution") and resolution_outcome == "exists"
            )
            record["resolution_written"] = resolution_written
        if args.outcome == AWAITING_CHECK:
            # One block per check, so one answer never records two checks. A check
            # that an earlier hold wrote already waits in its own block.
            pending = [check for check, state in unrecorded.items() if state == "pending"]
            begun = begin_mark(path, run, record, args.outcome, {"checks": pending})
            for check, state in unrecorded.items():
                if state == "pending":
                    append_question(matches[0][0], path.stem, f"{USER_CHECK_LABEL}{check}", check=True)
                    checks_written += 1
                elif check in begun.get("checks", []):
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
    decision_written = decision_outcome == QUESTION_APPENDED or bool(
        begun.get("question") and decision_outcome == QUESTION_SAME_RUN
    )
    item_writes = [
        name for name, written in (
            (f"status restored to {restored}", restored),
            ("needs_plan: true", needs_plan_written),
            ("a question block", decision_written),
            (f"{checks_written} user check block(s)", checks_written),
            ("the Resolution", resolution_written),
        ) if written
    ]
    if args.outcome:
        record.pop(PENDING_MARK_KEY, None)
    try:
        save_run(path, run)
    except LoopExit as exc:
        held = f" The item file already holds: {', '.join(item_writes)}." if item_writes else ""
        raise LoopExit(exc.code, exc.message + held, item_file_written=item_writes)
    what = f"phase={args.phase}" if args.phase else f"outcome={args.outcome}"
    lines = [f"Marked {key}: {what}"]
    if restored:
        lines.append(f"Restored {key} status to {restored}. Regenerate the backlog index.")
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


def begin_mark(path: Path, run: dict, record: dict, outcome: str, planned: dict) -> dict:
    """Save what an outcome mark is about to write into the item file, before it writes.

    A save that fails after those writes leaves them unreported, and nothing in
    the item file says which call made them. So the run record says it first.
    Returns what an earlier try of the same outcome saved and never finished.
    Raises the save's LoopExit, with no item file written by this call.
    """
    earlier = record.get(PENDING_MARK_KEY) or {}
    if earlier.get("outcome") != outcome:
        earlier = {}
    merged = {**earlier, **{name: value for name, value in planned.items() if value}}
    if "checks" in merged:
        merged["checks"] = sorted({*earlier.get("checks", []), *planned.get("checks", [])})
    if merged == earlier:
        return earlier
    record[PENDING_MARK_KEY] = {**merged, "outcome": outcome}
    try:
        save_run(path, run)
    except LoopExit as exc:
        raise LoopExit(exc.code, exc.message, item_file_written=[])
    return earlier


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
    overviews: list[dict] = []
    lines = []
    for path in state_files(runs_dir_of(config)):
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
    parser.add_argument("--items", default=None, help="Comma-separated ids for --mode specific or --insert.")
    parser.add_argument(
        "--decomposed", action="store_true",
        help="With --insert: take every sub-item a DECOMPOSE record of the run lists and that is not queued or worked.",
    )
    parser.add_argument("--source", default=None, help="With --insert: the item that made the inserted ids.")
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
        help="With --init or --insert: print the queue and the exclusions; write no run file.",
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
                "give exactly one of --init, --next, --mark, --boundary, --end, --insert, --status",
            )
        if args.dry_run and actions[0] not in ("init", "insert"):
            raise LoopExit(EXIT_USAGE, "--dry-run applies to --init and --insert only")
        if (args.decomposed or args.source is not None) and not args.insert:
            raise LoopExit(EXIT_USAGE, "--decomposed and --source apply to --insert only")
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
            "boundary": cmd_boundary, "end": cmd_end, "insert": cmd_insert, "status": cmd_status,
        }[actions[0]]
        return handler(args, config)
    except LoopExit as exc:
        emit([exc.message], {"error": exc.message, **exc.extra})
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
