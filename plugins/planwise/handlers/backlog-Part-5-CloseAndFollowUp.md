# Handler: /planwise backlog — Close and Follow-Up (Part 5)

This file is Part 5 of `handlers/backlog.md`. Read it when Phase 5 has set the outcome. It holds Phase 6 (close), Phase 7 (follow-up capture) and Phase 8 (lesson capture).

---

## Phase 6: CLOSE

**Update backlog index status based on Phase 5 decision:**

| Outcome | Status Update |
|---------|---------------|
| Fix approved | `--status=COMPLETE` |
| Fix reverted | `--status NOT_STARTED` |
| Task list completed | `--status=COMPLETE` |
| Marked for a planning session | `--status NOT_STARTED`; marker already written |
| Skipped | No change |

```bash
python {plugin_root}/scripts/update_backlog.py --config {planwise_root}/config.yaml --id "{item_id}" --status="{new_status}"
```

**In loop mode,** after the `update_backlog.py --status` call, record the outcome with `backlog_loop.py --mark --outcome={COMPLETE|NOT_STARTED|SKIPPED|CLOSED} --run {run-id} --id {item_id}`. Approved or task list done maps to COMPLETE, reverted to NOT_STARTED, skipped to SKIPPED, an answered close to CLOSED (see Part 2 § Per-iteration contract). An item with a pending user check gets no `--status` call: record `--mark --outcome AWAITING_CHECK` as Part 2 § Hold for a user check says.

**Regenerate the index once after status changes** (skip if outcome was "Skipped" — nothing changed):

```bash
python {plugin_root}/scripts/generate_backlog_index.py --config {planwise_root}/config.yaml --write
```

`--write` rebuilds the whole index from every item file's frontmatter and computes the Score column itself — there is no separate re-score step. Exit `0` is clean. Exit `1` is unexpected — record it and keep going. Exit `2` means it refused and wrote nothing; the item's frontmatter is still correct, so fix what it names and re-run `--write` rather than repeating `--status`.

**Automatic archival:** When status is set to COMPLETE or CLOSED, `update_backlog.py` automatically moves the item file(s) to the Archive/ directory within `{backlog_dir}`. It no longer repoints the index link itself — the `--write` run above does that, because it renders each row from wherever the file actually lives.

**Record the fixing commits:** The close runs before the squash-merge commit exists. Once each fixing commit is on the default branch, record it with `update_backlog.py --id "{item_id}" --fixed-in {sha}`, and add `--completes {sha}` for the commit that completes the fix. The command runs alone on an item that is already COMPLETE, archived or not. `references/backlog-schema.md` lists the flags.

**Twin-plan reconciliation (run when the outcome is COMPLETE/CLOSED):** If this item shipped deliverables that a live plan was authored to produce, retire that twin plan in the **same** closeout. Only `/planwise run` closeout writes a plan's status fields, so the plan stays runnable and would re-run idempotency-unsafe steps ("append N rows") against satisfied state.

> [!constraint] Retire or link the twin plan at backlog closeout
> 1. **Detect the twin.** Grep the plans index (`{plans_dir}/{plans_index}`) and the Master Plans under `{plans_dir}/**` for a plan that names the same deliverables — or targets the same files — this item just shipped.
> 2. **Reconcile it in this closeout.** For each twin found, set its Master Plan / sprint / orchestration `Status: COMPLETE (superseded — shipped via BB-{item_id} {route} {date})` (and the Master Plan's footer date), then run `generate_plans_index.py --write` (exit 2 wrote nothing; print the `Error:` line verbatim: `hand-authored plans index` means the Phase 1 Index shape gate was bypassed, so run it; `neither a hand-authored nor a generated` means point the user at `migrate_plans_index.py --report`; an over-budget render is written with a warning and exits 0, so pass the warning on) — OR explicitly link the two so the plan is not independently runnable.
> 3. **If you cannot reconcile now, do not leave it silently runnable** — record the twin plan and the blocker so a later closeout retires it.
>
> WRONG — close the item, leave the twin plan alone → `/planwise run` starts it → a task step "append N rows" runs against rows that already exist → N duplicate rows, or a duplicate `## N` section colliding with the shipped one.
> CORRECT — retire/link the twin plan in the same closeout so it is no longer independently runnable.

**Print summary table:**

> [!template] Session Summary
> ```
> ID  | Feature                              | Action        | Status
> ----|--------------------------------------|---------------|--------
> 002 | Fix login redirect bug               | Direct Fix    | COMPLETE
> 001 | Setup project CI pipeline            | Marked for planning | NOT_STARTED
> 003 | Add user profile page                | Skipped       | IN_PROGRESS
> ```

In loop mode this prints the one row of the session. The cross-run table comes from `--end`, which Phase 9 triggers at the last item.

---

## Phase 7: FOLLOW-UP BLI CAPTURE

After closing the triaged items of this session (one, in loop mode), auto-surface actionable recommendations from resolution Outputs as candidate backlog items.

### Step 7.1: Grep Resolution Outputs

Use Grep to scan resolution Outputs in `{plans_dir}/**/Outputs/` for the declarative follow-up block convention:

```
pattern: > \[!followup\]
path: {plans_dir}
output_mode: content
-A: 20
```

Identify candidate recommendations. Also check task files of recently-closed items for inline `> [!followup]` callouts (per `references/task-file-and-tracking-requirements.md` Declarative Follow-Up Block Convention).

Each `file` and `design` review finding of Phase 5 is a candidate too (`references/backlog-review-tier.md`, heading "Settling findings").

Each script this session kept is a candidate too. Run `handlers/lessons.md` Capture Mode Step 1a over this session's scratchpad and project root first, and capture a lesson for every kept script (Steps 2-4 there). In loop mode, ask nothing: the row "Session-script capture" of `references/auto-mode-policy.md` decides. Print each script candidate in the iteration summary, and never record one with `auto_run.py --loop-candidate`, which takes bugs and errors only. Then add one candidate per kept script:

- Recommendation: `Investigate reuse or generalization of {basename}`.
- Body: the lesson's `## Session Script` section verbatim, and the attached copy `{lessons_dir}/Scripts/LL-{NNN}/{basename}`.
- Acceptance criteria: a decision, carried out. Ship it (the shipped file exists at the named destination, with parameters in place of the hardcoded inputs), keep it as project tooling (the file exists in the named folder), or discard it (record the decision in the item's `## Resolution`, set the lesson to `discarded` with `python "{plugin_root}/scripts/flip_lesson_status.py" --config "{planwise_root}/config.yaml" "{map_file}"`, where the map file holds the one line `LL-{NNN}: discarded`, then, when the flip exits 0, run `python "{plugin_root}/scripts/generate_lessons_index.py" --config "{planwise_root}/config.yaml" --write` and `python "{plugin_root}/scripts/lesson_scripts.py" --config "{planwise_root}/config.yaml" --lesson LL-{NNN} --detach --discard`).

**Field extraction:** Each `> [!followup]` body line has the form `- {Recommendation}: {description} (target: {file_path}; severity: {high|medium|low})`. Read the `target:` value (up to the next whitespace, `;` or `)`) into Target file, and the `severity:` value (case-insensitive) into Severity. When `target:` is absent or malformed, default Target file to the session's source file path. When `severity:` is absent or malformed, default Severity to `medium`.

### Step 7.2: Surface Candidates to User

Present each candidate to the user with the auto-recommendation heuristic:

> [!template] Follow-Up Candidate Block
> ```
> ─────────────────────────────────────────────
> CANDIDATE: from {Outputs/source-file.md}
> ─────────────────────────────────────────────
>
> Recommendation: {description}
> Target file: {file_path}
> Severity: {high|medium|low}
> Originating item: {BLI-NNN-..}
> ─────────────────────────────────────────────
> ```

**In loop mode:** ask nothing, file nothing, and print each candidate in the iteration summary. Skip the rest of Step 7.

<!-- AUTO-MODE: convenience -->
<!-- Default: per references/auto-mode-policy.md § Inference Defaults, row "Follow-up candidate filing (backlog-Part-5-CloseAndFollowUp.md Phase 7)". -->
Use `AskUserQuestion`: "Create backlog item from this candidate?"
- Option 1: Yes — create BLI
- Option 2: No — skip
- Option 3: Edit — modify before creating
- Option 4: Yes — create item + report upstream — creates the BLI as in Option 1, then routes into `references/feedback-submission.md`'s own `critical` gate, where outward consent is actually taken. This convenience-classified site takes no consent language of its own; the skip-all default above is untouched and can never post.

### Step 7.3: Auto-Create BLI Files

The author inlines the content each item depends on, per the "Inline the content the item depends on" callout in `agents/backlog-author.md` §2.

For the accepted candidate set — the gate below applies per candidate, the hand-over after it applies to the set as a whole:

> [!important] Pre-filing re-verification gate (before any file is written)
> For each candidate, re-prove the condition it asserts against the live repository, per `references/verify-backlog-citation-freshness.md` §10. Candidates sourced from a plan's out-of-scope table, an audit's findings, or a prior session's deferred-work section carry their source's authoring date, not today's state. A candidate whose condition no longer holds is not filed — it is reported with the evidence that retired it, and the source document is reconciled per §10.4.

**Hand-over to the creation process.** File the accepted set (any N ≥ 1) through the filing path of [`references/backlog-creation-process.md`](../references/backlog-creation-process.md) §3, which holds the spawn-prompt shapes. Pass only accepted candidates: no spawned agent has the question tool.

1. Dispatch `backlog-preflight` once in `file` mode, one block per candidate. It runs the pre-filing re-verification gate above, so a candidate that no longer holds returns as a retirement.
2. Dispatch `backlog-planner` once per `HOLDS` block, named `planner-{id-or-label}`.
3. On a `QUESTIONS` return, brief the user and ask each question per the Question briefing of `references/backlog-creation-process.md` §5, with the context that its File row names. Then send the answers with `SendMessage` to the planner's dispatch name (`references/backlog-creation-process.md` §5).
4. Run the gate check of `references/backlog-creation-process.md` § 8 on each design. Then dispatch `backlog-author` once in `file` mode after the last planner returns. It files the batch and regenerates the index. It sets no status: a status change runs through `update_backlog.py --status` here. Then run the post-author index check, `generate_backlog_index.py --check`, per `references/backlog-creation-process.md` § 7 Constraints.

> [!constraint] At most 8 per dispatch
> One foreground dispatch takes at most 8 candidates. A set over 8 runs as several, per `references/backlog-creation-process.md` § 7 Constraints, with one step 4 check at the end.

**Result handling:** render Step 7.4 from the author's status block. `ITEMS_FILED < CANDIDATES_IN` is a valid COMPLETE — name each retirement the author lists under `ITEMS_RETIRED`, with its evidence, in the summary. Reconcile each source document listed under `SOURCE_RECONCILE` per `references/verify-backlog-citation-freshness.md` §10.4; the author does not touch those files. If the preflight's `SOURCE_PINS` shows a source file whose line count differs from this session's own read, re-read it before trusting the item drafted from it. For each filed script item, capture the lesson into its owner: run steps 1 to 4 of section 6.5 of `references/lessons-promote-batch-workflow-Part-2-DraftAndWrite.md`, and leave the `Scripts/` folder where it is. Move a lesson that git does not track yet with a plain move, because `git mv` refuses an untracked file. A script candidate that was retired or not filed leaves its lesson `documented`.

### Step 7.4: Output Summary

```
PHASE 7 — FOLLOW-UP BLIs CAPTURED

Candidates surfaced: {N}
BLIs created: {M}
Skipped: {N - M}

New BLI IDs: BLI-{NNN}, BLI-{NNN+1}, ...
```

`BLIs created` is the author's `ITEMS_FILED`. Name each retired candidate as the result handling above says, because a silent count difference looks like a dropped candidate.

---

## Phase 8: LESSON CAPTURE

After closing the triaged items of this session (one, in loop mode), prompt for lessons learned.

**In loop mode:** ask nothing. Decide whether the iteration surfaced a lesson, file it when it did, and record the ids with `backlog_loop.py --mark --lessons`. Follow `handlers/backlog-Part-2-LoopMode.md` § Phase 8 in loop mode, then continue to Phase 9.

<!-- AUTO-MODE: convenience -->
<!-- Default: per references/auto-mode-policy.md § Inference Defaults, row "Lessons capture acknowledgment". -->
**Ask the user:** "Were any lessons learned during this triage session? (y/n)"

**If no:** Skip this phase; in loop mode continue to Phase 9, otherwise finish.

**If yes:** Derive the next ID with `python {plugin_root}/scripts/parse_lessons.py --config {planwise_root}/config.yaml --next-id`; take the lesson file template from `templates/lesson.md`. Create a lesson file at `{lessons_dir}/LL-{NNN}-{Domain}-{Name}.md`; run the generator; append the changelog entry.

### Backlog Lesson Categories

| Category | When to Capture | Example |
|----------|-----------------|---------|
| `triage-routing` | Routing decision was non-obvious | "Item appeared simple but required planning due to cross-cutting dependencies" |
| `scope-assessment` | Scope signals were misleading | "Bug keyword but actual issue was architectural" |
| `resolution-outcome` | Fix succeeded or failed in a noteworthy way | "Direct fix worked but revealed a related issue" |

