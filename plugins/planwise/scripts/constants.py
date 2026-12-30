#!/usr/bin/env python3
"""Shared constants for planwise scripts."""

from enum import Enum


class InstallScope(str, Enum):
    PROJECT = "project"
    USER = "user"
    LOCAL = "local"


OPEN_STATUSES = frozenset({"NOT_STARTED", "IN_PROGRESS", "PLANNING", "BLOCKED"})
CLOSED_STATUSES = frozenset({"COMPLETE", "CLOSED"})
# Own literal, not an alias of CLOSED_STATUSES: this set governs archive-on-close
# (update_backlog.py) and must be free to diverge from the triage-hide concept
# below without moving any item's file.
ARCHIVE_STATUSES = frozenset({"COMPLETE", "CLOSED"})
# Statuses that hide an item from selectable triage output without archiving it.
HOLD_STATUSES = frozenset({"BLOCKED"})
# A ready plan names the item in its Resolves field, and `/planwise run` closeout closes it.
PLANNING_STATUS = "PLANNING"
# Why an item cannot be queued or ordered. The loop and `parse_backlog.py --order` both print these.
PLANNING_REASON = "owned by a plan (status PLANNING)"
# A run built the item and wrote its `# user-run:` check as a question that has no answer yet.
AWAITING_CHECK_REASON = "built, waiting for your check"
NOT_IN_INDEX_REASON = "not in the backlog index"
IN_A_CYCLE = "in a blocks: cycle"
UNREADABLE_BODY_REASON = "unreadable item file"
VALID_STATUSES = OPEN_STATUSES | CLOSED_STATUSES

# The build folder for plan bodies sits inside the plans folder, beside the plan folders. A
# scanner that walks the plans folder skips it by this name. `config_loader` keeps its own
# literal because that module has no sibling imports, and a test holds the two equal.
PLAN_BUILD_DIRNAME = "Plan-Build"

# The decision ledgers of the unattended runs, one JSON file per plan, beside the plan folders.
PLAN_DECISIONS_DIRNAME = "Plan-Decisions"

# The no-op test command that older config templates shipped as `build_commands.default`. The
# upgrade rewrites it to "", and the scaffold render reads it as not configured. It is the only
# copy of the value in the shipped tree.
OLD_BUILD_DEFAULT_PLACEHOLDER = "echo 'Configure build_commands in config.yaml'"
