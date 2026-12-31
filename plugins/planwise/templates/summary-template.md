# Session Summary Template

Use this template when generating the session summary at session closeout, written to `Outputs/{Abbrev}-S{XX}-{YY}-Summary.md` (per the Post-Session Checklist in `templates/orchestration.md`).

---

```markdown
# Session Summary: {Abbrev}-SXX-YY - {Session Name}

**Completed:** {YYYY-MM-DD HH:MM}
**Sprint:** Sprint-{XX}-{SprintName}
**Status:** COMPLETE

---

## Tasks Completed <!-- REQUIRED when: spec version is 2 -->

| # | Task | Agent | Status | Notes |
|---|------|-------|--------|-------|
| 1 | {Task name} | {Agent} | COMPLETE | {brief result} |
| 2 | {Task name} | {Agent} | COMPLETE | {brief result} |

---

## Key Deliverables <!-- REQUIRED when: spec version is 2 -->

| Type | File Path | Description |
|------|-----------|-------------|
| {type} | `{path}` | {description} |

---

## Issues Encountered <!-- REQUIRED when: spec version is 2 -->

| Issue | Severity | Resolution |
|-------|----------|------------|
| {issue description} | {A/B/C/D} | {how resolved} |
| None | - | - |

---

## Verification Results <!-- REQUIRED when: spec version is 2 -->

| Check | Result | Notes |
|-------|--------|-------|
| Build | Pass | No errors |
| Tests (if applicable) | Pass / N/A | {notes} |
| Manual verification | Pass | {what was tested} |
| Destructive-diff adversarial review | One state per diff, keyed by source: `this diff: {state}; upstream {session} diff: {state}`. Each state is SATISFIED / DEFERRED (user action required): run {command}, routed to {session} / N/A | States defined in `references/destructive-change-requirements.md` §10.4. The run handler's Step 4.5 writes this row. DEFERRED gives the reason, and needs a downstream session. SATISFIED cites the `/code-review ultra` findings and the fix diff. N/A if the diff adds or widens no delete/overwrite/migrate/prune/sweep disposition. |

---

## Success Criteria Status <!-- REQUIRED when: spec version is 2 -->

| Criterion | Status |
|-----------|--------|
| {criterion from Orchestration} | Met |

**Release review:** {the `counts:` line of the review} — report `{path}`. Plan's own count (closing session): {m} of {n} criteria Met. Candidates: {n} ({n} gaps), filed as {ids} / skipped: {reason} / waits for {the open earlier sessions}

<!-- `references/release-review.md` says how to write this line. Delete it in a session that is not the last open session of its plan. The counts come from an agent that never saw the plan, so they can differ from the table. After a semicolon, append each of these that applies: `not reviewed: {repos}`, `search incomplete: {repos}`, `start guessed: {repos}`, `added after the start: {n} of {m} requirements ({numbers})`, `not finished: {task ids}`, `uncommitted at the start: {labels}`, `changed after the review: {files}`. -->

---

## Context Notes <!-- REQUIRED when: spec version is 2 -->

- {Any important context that should carry forward}
- {Dependencies or blockers for next session}
- {Decisions made that affect future work}

### Scope-Expansion Decisions <!-- OPTIONAL -->

*Mirror every row from the Recovery file's `Scope-Expansion Decisions` section here, with a link back to the Phase-1 approval reference. Omit this subsection entirely if no expansions occurred. See `references/read-confirm-act-protocol.md` §1.2.*

| Step | Literal Scope | Expanded Scope | Why It Was Expanded | Phase-1 Approval Ref |
|------|---------------|----------------|---------------------|----------------------|
| - | - | - | - | - |

Each row MUST link to the corresponding Recovery row (same Step number) so later reviewers can reconcile the post-session diff against the user-approved scope without re-deriving the rationale.

### Cross-Task Coordination Flags <!-- OPTIONAL -->

*Mirror every row from the Recovery file's `Cross-Task Coordination Flags` section here, alongside the file path where the flag was propagated at closeout. Omit this subsection entirely if no flags were surfaced. See `references/read-confirm-act-protocol.md` §1.3.*

| Flag # | Source Task | Downstream Consumer | Observation | Propagated To |
|--------|-------------|---------------------|-------------|---------------|
| - | - | - | - | - |

The `Propagated To` column MUST name the destination file (task / orchestration / sprint plan / master plan) where the flag was added at closeout. A flag with no propagation destination is a closeout error — it means the constraint stayed buried in upstream Recovery.

---

## Consumption Record <!-- REQUIRED when: spec version is 2 -->

<!-- Field semantics defined ONCE here; every citing surface (the Recovery template's per-task rows,
     session-execution-protocol.md's post-session checklist, agents/plan-reviewer.md's Task Reviewer
     checklist, and its references/review-classification.md mirror) cites this section by name and
     never restates the field list.
     Every measured field carries the tag `measured|estimated` (spelled exactly this way) so a reader
     can tell a harness-reported number from a self-estimated one at a glance.
     `orchestrator_window_total` and `summed_dispatch_budgets` are STRUCTURALLY SEPARATE fields and are
     NEVER summed — one is the orchestrator's own window, the other is the sum of what was handed to
     dispatched agents; conflating them is the aggregate-vs-window confusion this record exists to end. -->

| Field | Value |
|-------|-------|
| `orchestrator_window_total` | {N} tokens ({measured\|estimated}) |
| `summed_dispatch_budgets` | {N} tokens ({measured\|estimated}) — kept distinct from `orchestrator_window_total`, never summed with it |
| `subcommand` | {plan / run / review / backlog / ...} |
| `execution_mode` | {DIRECT / DELEGATED} |
| `injected_rule_volume` | {N} tokens / Not observed |
| `turn_count` | {N} |
| `dispatch_ids` | {one id per dispatched agent, comma-separated — the join key the transcript side lacks / None (DIRECT mode)} |

---

## Next Session <!-- REQUIRED when: spec version is 2 -->

**Next run:** `/planwise:planwise run @{path}` / none (no later session open) / {Sprint} {Session} not scaffolded
**Unfinished earlier:** {the resolver's labels; delete this row when it printed none}
**Dependencies satisfied:** Yes / No (explain if No)
**Blocking issues:** None / {list if any}

---

## Lessons Learned <!-- REQUIRED when: spec version is 2 -->

{Bullet list of LL-{NNN} entries created this session, OR the literal text "No lessons captured this session." if none captured.}

---

## Plan-Specific Sections <!-- OPTIONAL -->

Write any section that no heading above covers here, as an `###` H3. Never add it as a new `##` H2 elsewhere in this file, and draft one `idea` feedback draft for each new H3 heading (see `references/feedback-drafting.md`).

### {Section Heading} <!-- OPTIONAL -->

{content}
```

---

## Naming Convention

**Pattern:** `{Abbrev}-S{XX}-{YY}-Summary.md`

**Location:** `Outputs/` (same session folder as the task files it summarizes).

**Example:** `PI-S01-01-Summary.md`
