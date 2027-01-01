# Recovery Template

Use this template when creating `{Abbrev}-S{XX}-{YY}-Recovery.md`. A file written by hand from this template leaves out the `from` comments.

---

```markdown
# Recovery State - {ABBREV}-S{XX}-{YY}

**Last Updated:** {timestamp}
*Bump to today's date with a short parenthetical (≤120 characters) naming what changed. **Replace the previous value — do not preserve it.** History belongs in a changelog file, not in this line.*
**Current Step:** NOT STARTED
**Session Status:** NOT_STARTED
**Orchestrator:** - (last write -)
*The token is the timestamp of the orchestrator's own Phase 1 READ, minted once per conversation. The run handler rewrites the token and the time at every Recovery write. A takeover writes a Change Log row with Status `OWNER` and both tokens in Notes.*
<!-- from: links -->
**Orchestration:** [{Abbrev}-S{XX}-{YY}-Orchestration.md]({Abbrev}-S{XX}-{YY}-Orchestration.md)
<!-- /from: links -->
**Review:** not reviewed

---

## Step Completion Status <!-- REQUIRED when: spec version is 2 -->

<!-- from: steps -->
| Step | Task | Agent | Status | Completed | Dispatch ID | Tokens (self-reported, per-window) |
|------|------|-------|--------|-----------|-------------|-------------------------------------|
| 1 | {Task 1} | {Agent} | PENDING | - | - | - |
| 2 | {Task 2} | {Agent} | PENDING | - | - | - |
| 3 | {Task 3} | {Agent} | PENDING | - | - | - |
<!-- /from: steps -->

`Dispatch ID` and `Tokens (self-reported, per-window)` cite the Consumption Record field definitions in `templates/summary-template.md` § Consumption Record (`dispatch_ids` and the per-window token fields) — semantics are not restated here. The `per-window` label is deliberate: this cell is one dispatched agent's own window, never summed across rows into a session total.

---

## Session Boundary Note <!-- REQUIRED when: spec version is 2 -->

**Next Dispatch:** none
**Resume State:** incomplete
**Written At:** -

*Written by the run handler at each dependency-layer edge when `context.run_layer_stop` is `on`, and by the session-length checkpoint when it offers a boundary. `--resume` accepts a session only when `Resume State` reads `complete`.*

**Field reference:**

| Line | Content |
|------|---------|
| Next Dispatch | `task {run:next_task} ({run:next_agent}), layer L{run:next_layer}` — the exact next dispatch, or `none` |
| Resume State | `complete` only when every box of the Resume-State Completeness checklist holds (`references/session-execution-protocol.md` § Session-Length Checkpoint); otherwise `incomplete` |
| Written At | timestamp of the last write, or `-` |

---

## Key Findings <!-- REQUIRED when: spec version is 2 -->

*Populated as steps complete*

<!-- from: received -->
*A comparison of a task that names no base commit uses the base commit of this session. The slot `BASE` holds that commit, with one line per repository in which the session has an output.*
<!-- /from: received -->

<!-- from: base -->
<!-- /from: base -->

<!-- from: census -->
<!-- /from: census -->

<!-- from: consumes -->
<!-- /from: consumes -->

---

## Issues Identified <!-- REQUIRED when: spec version is 2 -->

| Issue | Severity | Impact | Resolution |
|-------|----------|--------|------------|
| None yet | - | - | - |

---

## Cross-Task Coordination Flags <!-- REQUIRED when: spec version is 2 -->

*Populated when a task surfaces an observation that constrains, sequences, or unlocks work in a DIFFERENT session, sprint, or plan. The orchestrator MUST record the row at surface time (not at closeout) and propagate each row into the downstream consumer's task or orchestration file at Phase 4 closeout. The orchestrator is the only writer of this table and the only allocator of `Flag #`. A task-runner returns a `FLAG:` bullet with no id. See `references/read-confirm-act-protocol.md` §1.3.*

| Flag # | Source Task | Downstream Consumer | Observation | Recommended Action |
|--------|-------------|---------------------|-------------|---------------------|
| - | - | - | - | - |

**Field reference:**

| Column | Content |
|--------|---------|
| Flag # | Allocated by the orchestrator only: the highest id in this section plus 1, carried rows included (1, 2, 3...). Never reuse an id |
| Source Task | Task ID that surfaced the flag (e.g., `{Abbrev}-S{XX}-{YY}-{##}`) |
| Downstream Consumer | The task / session / sprint / plan that must act on the flag (most specific identifier available) |
| Observation | One-paragraph description of the constraint, dependency, ambiguity, or opportunity |
| Recommended Action | What the downstream agent should do — sequence, route, resolve, evaluate |

---

## Scope-Expansion Decisions <!-- REQUIRED when: spec version is 2 -->

*Populated only when Phase-1 READ surfaces a structural finding and the user approves an expansion beyond the literal task scope, or when an orchestrator placement grant gives a runner one extra file mid-run. See `references/read-confirm-act-protocol.md` §1.2.*

| Step | Literal Scope | Expanded Scope | Structural Rationale | Impact | Phase-1 Approval Ref |
|------|---------------|----------------|----------------------|--------|----------------------|
| - | - | - | - | - | - |

**Field reference:**

| Column | Content |
|--------|---------|
| Step | Step number from Step Completion Status table |
| Literal Scope | The directive's literal words (e.g., "add §X to ToC") |
| Expanded Scope | What was actually touched (e.g., "promote §X → H2, relocate after §Y, add §X/§Y/§Z to ToC") |
| Structural Rationale | Why the literal scope produced a self-inconsistent artifact |
| Impact | Concrete delta (lines moved, heading levels changed, files touched beyond directive) |
| Phase-1 Approval Ref | AskUserQuestion turn / timestamp from CONFIRM block where user picked Option A, or `orchestrator placement grant {timestamp}` for a placement grant. In an auto run, the id of the settled decision, such as `D1`, is the approval |

---

## Premise Corrections <!-- REQUIRED when: spec version is 2 -->

*Populated when a measurement a plan file cites no longer holds when re-measured: a line count, a byte or token size, a file count, a symbol's line, a test count. Record the row at re-measure time, before acting on the moved value. A `pinned` census row takes no row here, because its scaffold value stays in force. See `references/verify-before-cite.md` §9.B.24 and §9.B.25.*

| Step | Cited Claim | Cited In | Measured | Measure Command | Effect |
|------|-------------|----------|----------|-----------------|--------|
| - | - | - | - | - | - |

**Field reference:**

| Column | Content |
|--------|---------|
| Step | Step number from Step Completion Status table, or `start` for a Session Start Census re-measure |
| Cited Claim | The figure or fact as the plan file states it (e.g., "`recovery.md` is 169 lines") |
| Cited In | The file and location that carries the claim |
| Measured | The value the re-measure returned |
| Measure Command | The exact command or tool call that produced the measured value |
| Effect | What changed because of the move (the task's output path, a gate threshold, an edit anchor), or "none" |

---

## Files Modified <!-- REQUIRED when: spec version is 2 -->

*Populated as steps complete*

---

## Session Commit Pin <!-- REQUIRED when: spec version is 2 -->

<!-- from: commit_pin -->
| Repository | Session commit | Push state | Recorded At |
|------------|----------------|------------|-------------|
| the repository of this plan | - | not pushed | - |
<!-- /from: commit_pin -->

*One row per repository in which the session has an output. The run handler writes a row immediately after the commit in its repository and again after the push. `-` means no commit has been recorded. On resume, a `-` here is not evidence that no commit exists: compare it with the git tree (`handlers/run.md` Step 1.1).*

---

## Change Log <!-- REQUIRED when: spec version is 2 -->

| Date | Step | Status | Notes |
|------|------|--------|-------|
| {today} | - | CREATED | Recovery file initialized |

*A runner's planned stop is recorded as a row with Status `GATE_PENDING` and the `ROUTE/FLAGS` value in Notes, before the user gate is asked. A gate the Orchestration declares records its answer in the `## User-Action Gate` table. Any other stop records the answer verbatim in a later row. An auto run writes the decision id of a parked gate, as in `GATE_PENDING: D3`. The task or the session end behind that gate stays open.*

---

## Task List Map <!-- REQUIRED when: spec version is 2 -->

*Track B only. Harness task ids minted by `TaskCreate` for this session's steps. Rewritten in full when the run handler re-hydrates the list after a `/clear`. Under Track A this section stays as shipped.*

| Step | Task ID |
|------|---------|
| - | - |

---

## User-Action Gate <!-- REQUIRED when: gates has any --> <!-- OPTIONAL — a session that stops for the user's answer -->

<!-- Include only when the session's Orchestration file carries a `User-Action Gate` section.
     Omit the section otherwise. The Gate cell holds the gate id from the Orchestration table.
     Record the user's answer verbatim in the Answer cell. -->

<!-- In a plan of version 2, `scripts/spawn_approval.py` reads the cells Answer, Rationale and Approved Caps whole.
     Each word that it cannot read stops the task, and its message gives the words to write.
     Answer: one allowed answer, and behind it only caps such as `yes, at most 3 USD per launch and 5 USD in total`.
     When the user says more, ask again until one allowed answer says it.
     Approved Caps: each step behind the gate, of every task, as the user saw it at the gate. An example is
     `ABC-S01-01-01 step 2, paid, the press service [check 4f2a9c]: 3 USD per launch, 5 USD in total`, with `; ` between two
     steps and `no cost` for a step that costs nothing. While the gate is open, `spawn_prompt.py` prints the whole cell.
     Copy it, and compute nothing by hand. It shows `_` for a character that a table cannot hold.
     The word behind `check` stands for the whole task file, the fields of the task and its recorded values. Only the marks of
     the boxes, the size figures of the write-back and the costs stay out of it. So each other change of the task file needs a
     new approval, and so does a new recorded value. A target without a recorded value cannot be approved.
     A `-` is refused while a step waits for the gate. A step or a target that the cell does not name has no approval.
     A typed cost above the cell stops the task, and so does a total of all tasks above the approved one.
     A new answer gets a new row below the last one, in the same table, and the last row of a gate decides.
     This section holds only this text and the rows of the two tables. Any other line stops the task: a comment, a note,
     a heading, a fence, a row whose cell Gate is no gate of the session, and a date with other words.
     No other table of this file names the gate. A row that only notes the wait holds `GATE_PENDING: {gate}` and no other word. -->

<!-- from: gates -->
| Gate | Status | Date Asked | Answer | Approved Caps |
|------|--------|------------|--------|---------------|
| {run:gate_row_id} | OPEN | {run:gate_opened_date} | {run:gate_answer_summary} | - |
<!-- /from: gates -->

One row per question the gate asks. Write each row to this file as soon as the user answers that question, before asking the next one. When one prompt asks several questions, write every row before acting on any answer.

| Gate | Question | Answer | Answered By | Date | Rationale |
|------|----------|--------|-------------|------|-----------|
| {run:gate_question_id} | {run:gate_question} | {the user's answer, verbatim, or `DEFERRED` or `no answer`} | {run:gate_answerer} | {run:gate_answered_date} | {run:gate_reason} |

The gate row's Answer reads `pending` until the user answers, or "see the question rows below" when the gate asks several questions. Answered By names the person who answered, never the agent, and reads `n/a` for a `no answer` row. Rationale reads "none given" when the user gave no reason. A gate that an auto run parked stays `OPEN`, and its Answer reads `pending, parked as D3` until the user answers. Whoever writes the answer then sets the Status, before the record is marked as applied. The Status is `RATIFIED` when the answer allows the work, and `REJECTED` when it refuses the gate. The Allowed Answers cell of the Orchestration row says which answers refuse it. A gate that the ledger holds as `rejected` always gives `REJECTED`.

- <!-- REQUIRED when: spec version is 2 --> Write `the user` in the cell Answered By, and no name. A script reads this cell, and each other word stops the task.

*Status is `OPEN` from the time the gate is asked until every question row holds a substantive answer from the user, so `OPEN` is also the status of a gate in progress. It then becomes `RATIFIED` or `REJECTED`. `DEFERRED` and `no answer` are not answers. A gate with a question that reads either one stays `OPEN` and never reads `RATIFIED`.*

---

## Plan-Specific Sections <!-- OPTIONAL -->

Write any section that no heading above covers here, as an `###` H3. Never add it as a new `##` H2 elsewhere in this file, and draft one `idea` feedback draft for each new H3 heading (see `references/feedback-drafting.md`).

### {Section Heading} <!-- OPTIONAL -->

{content}
```

---

## Status Values

| Status | Meaning |
|--------|---------|
| `NOT_STARTED` | Session hasn't begun |
| `IN_PROGRESS` | At least one task started |
| `COMPLETE` | All tasks finished |

## Task Status Values

| Status | Meaning |
|--------|---------|
| `PENDING` | Task not yet started |
| `IN_PROGRESS` | Currently working on task |
| `COMPLETE` | Task finished successfully |

## Change Log Status Values

`GATE_PENDING` is a Change Log status only. It marks a runner's planned stop at a user gate the orchestrator owns. It also marks a gate that an auto run parked. It is not a Step status and not a Session status. `Session Status` stays `NOT_STARTED | IN_PROGRESS | COMPLETE`.
