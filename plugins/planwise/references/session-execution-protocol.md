---
description: Mandatory execution protocol - READ-CONFIRM-ACT, recovery, git workflow, recording a runner's planned stop and the session commit in Recovery before a user gate, and committing before setting Session Status COMPLETE
consult-when: Running a planwise session — the mandatory execution protocol (READ-CONFIRM-ACT, recovery, git workflow), and recording a runner's planned stop (`GATE_PENDING`) and the session commit and push in Recovery before any user gate, and committing before setting Session Status COMPLETE
---

# Session Execution Protocol

> [!binding] Enforcement
> These are not guidelines. Violations cause context loss and incomplete work.

## Table of Contents

- [1. READ-CONFIRM-ACT Pattern](read-confirm-act-protocol.md) (§1.1 Confirmation Block, §1.2 Structural Findings Beyond Literal Scope, §1.3 Cross-Task Coordination Flags) — extracted to [read-confirm-act-protocol.md](read-confirm-act-protocol.md)
- [2. MUST READ References](#2-must-read-references)
- [3. Settings Modification Protocol](#3-settings-modification-protocol)
- [4. Session Rules](#4-session-rules)
- [4.5 Discovery / Meta-Plan Status with User-Action Gates](#45-discovery--meta-plan-status-with-user-action-gates)
- [5. Task Tracking](#5-task-tracking)
- [6. Refactoring Safety](#6-refactoring-safety)
- [7. Git Workflow](#7-git-workflow)

---

## 2. Reference Documents

Detailed reference material for this project. Documents with a **Must Read** condition MUST be read before the corresponding task type.

| Category | Document | Purpose | Must Read | Last Verified |
|----------|----------|---------|-----------|---------------|
| n/a | n/a | Add your project's reference documents here. Use paths from config.yaml. | n/a | n/a |

**Staleness Thresholds:**

| Status | Age | Action |
|--------|-----|--------|
| Current | < 60 days | No action needed |
| Caution | 60-90 days | Review recommended |
| Stale | > 90 days | MUST review before use |

**Maintenance:** Update `Last Verified` when a document is modified (update its `Last Updated:` header) or reviewed without changes (update this table only).

---

## 3. Settings Modification Protocol

> [!protocol] Settings Modification
> **Before modifying ANY settings file:**
> 1. **READ** the Settings-Reference document for your project
> 2. **IDENTIFY** the correct file using the ownership matrix
> 3. **SCAN** code/docs for dependencies on the setting
> 4. **MODIFY** only what's necessary
> 5. **TEST** the change works
> 6. **DOCUMENT** if the setting is referenced elsewhere

**File Ownership Quick Reference:**

| Want To... | Modify This File |
|------------|------------------|
| Add application config | Your project's configuration files |
| Add Claude permission | `.claude/settings.json` |
| Add behavioral rule | `.claude/rules/{name}.md` |
| Add user-invocable skill | `.claude/skills/{name}/SKILL.md` |

### Claude Self-Modification Authorization

> [!binding] Self-Modification Scope
> Claude is AUTHORIZED to modify `.claude/settings.json` to add new Bash permissions when:
> - A command is needed for a project-related task
> - The command relates to technologies used in this project
> - The permission follows the existing pattern format
>
> **Process:** Add the permission, test it works, commit with the task. No pre-approval needed.

**Authorized Categories:**

| Category | Examples |
|----------|----------|
| Project build tools | Your project's build tools, CLI utilities |
| Git / GitHub | `git`, `gh` |
| Cloud services | Your cloud platform CLI tools |
| Package managers | Your project's package managers |
| File Operations | Standard Unix/Windows commands |
| Build/Test Tools | Project-relevant tooling |

---

## 4. Session Rules

> [!binding] Session Invariants
> - **Recovery file:** Update AFTER EVERY TASK (not batched)
> - **File structure:** ONE file per task per agent (e.g., `CI-S01-01-Haiku-TableCounts.md`)
> - **Output file:** REQUIRED at session end (`Outputs/{Abbrev}-Summary.md`)
> - **Agent delegation:** Haiku (lookups), Sonnet (code), Opus (decisions)

### After Each Step

> [!checklist] Post-Step Verification
> - [ ] Update Recovery file immediately
> - [ ] Save outputs to Outputs/ folder
> - [ ] Verify step success criteria
> - [ ] Check for blocking issues
> - [ ] Estimate remaining token budget

> [!constraint] Recovery File — Minimum Required Fields
> WRONG — missing timestamp, missing Current Step, Step Completion table absent, Key Findings empty:
> ```
> # Recovery: PRJ-S01-01
>
> Session started. Working on tasks.
>
> ## Files Modified
> - src/models/User.ts - updated
> ```
> CORRECT — all required fields present, step table populated, findings preserved across compaction:
> ```
> # Recovery: PRJ-S01-01
>
> **Last Updated:** 2026-02-17 14:32
> **Current Step:** 3 (Task 03 - Sonnet-ImplementFeature)
> **Session Status:** IN_PROGRESS
>
> ## Step Completion Status
> | Step | Task                        | Status   | Completed        |
> |------|-----------------------------|----------|------------------|
> | 1    | Haiku-ListInputs            | COMPLETE | 2026-02-17 13:45 |
> | 2    | Haiku-GatherContext         | COMPLETE | 2026-02-17 14:10 |
> | 3    | Sonnet-ImplementFeature     | PENDING  |                  |
>
> ## Key Findings
> - All input schemas listed; 2 missing fields identified and added
> - Authentication flow confirmed working across all endpoints
>
> ## Files Modified
> - src/models/User.ts - added missing fields
> ```

### Session-Length Checkpoint

> [!binding] Resume State Must Be Complete Before a Boundary Is Offered
> A session-length boundary is a net win only when the next session can resume without re-deriving anything. An incomplete handoff costs more than the tokens the split saved. The checkpoint therefore **recommends and records** — it never force-terminates a session, and the only writes it mandates are the resume-state writes required above. `handlers/run.md` Step 3.5 evaluates it at each task boundary.

The thresholds are read from config, never hardcoded: `context.token_saver_session_checkpoint.window` (shipped default 400,000 projected window) and `context.token_saver_session_checkpoint.turns` (shipped default 194 turns), both through `scripts/config_loader.py::get_token_saver_extension_config()`. Whichever is reached first trips the checkpoint, and `context.token_saver_orchestrator_advisory: off` disables the evaluation entirely.

Those two defaults are chosen operating points derived from measured accumulation bands, not statistical boundaries. 194 is the measured minimum turn count of the above-500,000 band (22 of the 99 measured sessions). 400,000 is a level the heaviest sessions *cross* rather than their onset — the measured 90th percentile is 565,189 across all sessions — and it is chosen because the delegated median of roughly 455,000 is already too late to act on.

> [!checklist] Resume-State Completeness — every box before a boundary is offered
> - [ ] The in-flight task is COMPLETE — a boundary never interrupts a dispatch
> - [ ] Recovery is current through that last completed task: status, timestamp, Key Findings, Files Modified, Change Log row
> - [ ] `Current Step` names the NEXT task, not the one just finished
> - [ ] Every coordination flag surfaced so far is recorded and routed to its destination
> - [ ] A session-boundary note names the **exact next dispatch** — task id, its agent, and the dependency layer it belongs to
> - [ ] Every output Recovery claims exists on disk at the path claimed for it
> - [ ] The carrying-cost arithmetic is logged — projected window, the threshold that tripped, the break-even — on both branches, since a declined split is evidence too
> - [ ] Every planned stop a runner returned is a Change Log row (`GATE_PENDING` plus its `ROUTE/FLAGS` value), and the open question is named
> - [ ] Every commit and push this session made is in the session commit pin, with its SHA and push state
>
> An unchecked box means the resume state is not yet complete: finish it, then offer the boundary. If a box cannot be checked at all, do not offer the boundary — continue the session and record why.

### Session-End Lesson Capture

> [!protocol] Lesson Capture
> Before the question, enumerate the session's scripts: `handlers/lessons.md` Capture Mode Step 1a. Capture a lesson for each kept script with the file attached.
>
> At the end of each session, ask: **"Were any lessons learned during this session?"**
>
> If yes:
> 1. Get the next id from `parse_lessons.py --next-id`, and the template from `templates/lesson.md`
> 2. Create lesson file: `LessonsLearned/LL-{NNN}-{Domain}-{Name}.md`
> 3. Run the generator: `generate_lessons_index.py --write`
> 4. Commit lesson file and the regenerated index

### Post-Session Artifact Completeness

> [!checklist] Post-Session Artifact Completeness
> - [ ] The session Summary's Consumption Record is filled with the `measured|estimated` tag on every measured field
> - [ ] `orchestrator_window_total` and `summed_dispatch_budgets` are recorded as distinct values, never summed into one figure
>
> See the `## Consumption Record` block of [templates/summary-template.md](../templates/summary-template.md) for field semantics — this checklist verifies completeness, it does not restate the field list.

### Record State Changes in Recovery Before a User Gate

> [!binding] Write every state change that precedes a user gate into Recovery before asking the question
> A user gate is a pause of unknown length. The orchestrator window can end, compact, or be cleared while the question is open. A state change made before the gate and absent from Recovery is invisible to the resumed orchestrator. It finds the change only by inference from `git log` and report headings. Nothing raises an error, and the inferred reading looks plausible.
>
> WRONG — act, then ask, and record later:
> ```
> runner returns user-gate-<name> -> commit -> push -> AskUserQuestion -> (window ends)
>   -> Recovery still says "IN_PROGRESS, commit -"
> ```
> CORRECT — record each step as it lands:
> ```
> runner returns user-gate-<name> -> Change Log row "GATE_PENDING: user-gate-<name>"
> commit -> push -> pin "Session commit = <SHA>, pushed"
> -> AskUserQuestion -> record the answer verbatim
> ```
>
> Three rules:
> 1. **A runner's planned stop is a Recovery event.** Record `GATE_PENDING` with the runner's `ROUTE/FLAGS` value in the Change Log as soon as the return is accepted. Do not wait for the gate's answer.
> 2. **A commit or push is a Recovery event.** Write the SHA and the push state into the Session Commit Pin immediately after the push succeeds. It is the one fact a resume cannot get from the plan files.
> 3. **On resume, distrust a pin that reads `-` when the tree says otherwise.** A clean tree with an un-pinned session commit means the record is behind the repo. Read `git log` and the runner's report, and fix the record first, before acting.
>
> **Applies to** every delegated session whose orchestrator owns a user gate after a commit (a release decision, an issue close, a destructive approval). It also applies to every orchestrator step that changes repo state (commit, push, tag, worktree removal) while a question to the user is pending. The Session Commit Pin and the `GATE_PENDING` Change Log status are defined in [templates/recovery.md](../templates/recovery.md).

### A Re-Entry Finds Out Who Is Acting Before It Dispatches

> [!binding] An `IN_PROGRESS` session is owned until shown otherwise
> A second run of one Orchestration can start while the first orchestrator is still working. Both then dispatch over the same files, and nothing raises an error. A re-entry that finds `Session Status: IN_PROGRESS` without an accepted `--resume` treats the session as owned.
>
> WRONG — read `IN_PROGRESS` as "interrupted" and go on:
> ```
> re-entry -> "Current State: IN_PROGRESS" -> "Ready to proceed?" -> dispatch Task 3
>   (the first orchestrator is still running Task 3)
> ```
> CORRECT — find the owner first:
> ```
> re-entry -> print the Orchestrator line and the last Change Log row -> ask who owns the session
>   -> user: take over -> write own Orchestrator line and an OWNER row -> dispatch
> ```
>
> Two guards apply:
>
> 1. **At re-entry.** `handlers/run.md` Step 1.1g asks before anything is dispatched.
> 2. **At each dispatch.** `handlers/run.md` Step 3.1 re-reads the `**Orchestrator:**` line and the last Change Log row, and stops on one this orchestrator did not write.
>
> An accepted `--resume` is the user's ownership answer. A compacted window that cannot recall its own token asks.

### Iteration Loop

> [!checklist] Iteration Safety
> - [ ] Completion criteria defined
> - [ ] Max iterations set (default: 50)
> - [ ] Fallback instructions documented
> - [ ] Self-correction pattern enabled
> - [ ] Build verification after changes

---

## 4.5 Discovery / Meta-Plan Status with User-Action Gates

> [!binding] Discovery Status with User-Action Gates
> When a Discovery or Meta-Plan has user-action gates outside `/planwise run` scope (e.g., "user reviews Consolidated Context before scaffolding begins"), Master Plan Status is `IN_PROGRESS` with an explicit `awaiting {user action}` note — NOT `COMPLETE`, even when all sprints have completed their tasks.

### State Table

| All Sprints Complete? | User-Action Gate Pending? | Master Plan Status |
|-----------------------|---------------------------|--------------------|
| Yes | No | COMPLETE |
| Yes | Yes | IN_PROGRESS — awaiting {user action} |
| No | — | IN_PROGRESS |

### WRONG/CORRECT

> [!constraint] Master Plan Status — All-Sprints-Complete + User-Gate-Pending
> WRONG — status set to COMPLETE even though user must act before scaffolding can begin:
> ```
> Status: COMPLETE
> # All 3 Discovery sprints landed, but user has not yet reviewed Consolidated Context
> # to confirm scaffolding scope — scaffolding cannot begin without that confirmation.
> ```
> CORRECT — status reflects pending user action:
> ```
> Status: IN_PROGRESS — awaiting user confirmation on scaffolding scope
> # (Consolidated Context Part {N} is ready for review; scaffolding starts after approval)
> ```

> [!practice] Sprint Overview Row vs Master Plan Status Distinction
> Even when Master Plan Status is `IN_PROGRESS` (awaiting user action), individual Sprint Overview rows SHOULD flip to ✅ COMPLETE if their sprints have finished. The Master Plan Status field encodes "all sprints landed but downstream scaffolding awaits user input" — Sprint Overview rows reflect per-sprint progress, not the overall gate status.

> [!practice] /planwise run Phase 4.3 Handler — User-Action-Gate Check
> When `/planwise run` Phase 4.3 detects all sprints COMPLETE, the handler MUST check the Master Plan's "Project Complete When" section for user-action gates. If user-action gates remain open, set Master Plan Status to `IN_PROGRESS — awaiting {user action}` rather than COMPLETE. See `handlers/run.md` Phase 4.3 for implementation. The items in the Master Plan's `**Resolves:**` field stay `PLANNING` while that hold is in force; closeout closes them only on the transition to COMPLETE.

---

## 5. Task Tracking

Two tool families share a word. The **Agent tool** spawns a subagent. The **Task tools** (`TaskCreate`, `TaskUpdate`, `TaskGet`, `TaskList`) are the session checklist shown by `Ctrl+T`, and they replaced the legacy `TodoWrite`. This section governs the Task tools only.

> [!gate] Presence Gate
> The Task tools are present only when `TaskCreate` appears in the session's tool list. A name in the deferred-tools list counts as present. Since Claude Code 2.1.233 they are absent on Opus 4.8, Sonnet 5, Fable 5, Mythos 5 and newer models unless the project opts in. The opt-in is `"CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"` in the `env` block of `.claude/settings.json`. Check the tool list. Never infer presence from the model name or the client.

> [!decide] Track Selection
> | If... | Then... |
> |-------|---------|
> | `TaskCreate` is absent from the tool list | **Track A:** Use the task table in Orchestration.md; update the Recovery file AFTER EACH task; mark tasks PENDING → IN_PROGRESS → COMPLETE in Recovery; do NOT call any of the Task tools |
> | `TaskCreate` is present | **Track B:** Use the Task tools for visual tracking (`Ctrl+T`); update BOTH the task list AND the Recovery file after each task; the Recovery file remains the authoritative source |

**When to create task entries (Track B):**

| Condition | Create entries? |
|-----------|-----------------|
| 3+ distinct steps | Yes |
| Multi-file changes | Yes |
| Session/sprint execution | Always |
| Single trivial fix | No |

> [!binding] Recovery Primacy
> The Recovery file is ALWAYS mandatory. The task list is a visual convenience layer under Track B.

> [!hazard] Persistence — what survives which boundary
> The list lives in a per-session directory under `~/.claude/tasks/`. It survives a context compaction, and it survives `--resume`. A `/clear` starts a new session id, so the list starts empty unless `CLAUDE_CODE_TASK_LIST_ID` named a shared directory when Claude Code launched. The Recovery file is the on-disk record. `handlers/run.md` Phase 2 re-hydrates the list from Recovery after a `/clear` and records the new ids in Recovery's `## Task List Map`.

> [!constraint] Task List Isolation
> The list is per Claude session by default. Tasks from other work appear only when a shared list id was set at launch, or when an earlier planwise run happened in the same Claude session. Treat every such task as foreign.
>
> **WRONG:** Delete or overwrite existing tasks to make room for yours
> ```
> ❌ TaskUpdate(taskId: "81", status: "deleted")  # Task belongs to another session!
> ❌ Clear all tasks, then create mine
> ```
>
> **CORRECT:** Add your tasks alongside existing ones
> ```
> ✅ TaskList → see existing tasks → TaskCreate (append yours)
> ✅ Use subject prefixes to distinguish sessions: [KMR-01], [MSQ-03]
> ```
>
> **Rules:**
> - **NEVER** delete, complete, or modify tasks you did not create
> - **ALWAYS** run `TaskList` before creating tasks to see what already exists
> - **USE** subject prefixes (e.g., `[ABBREV-##]`) to identify which session owns each task
> - **ONLY** update tasks whose prefix matches your current session

---

## 6. Refactoring Safety

Backup discipline first, then §6.1 — the four ways a refactor's change surface reaches past its edit set while every declared gate stays green.

> [!constraint] Refactoring Backup (Files 300+ lines)
> | Phase | Action |
> |-------|--------|
> | **BEFORE** refactoring | Create `{filename}.backup-{YYYY-MM-DD}.txt` in same folder |
> | **AFTER** refactoring | Run `/code-review` on refactored files to verify quality |
> | **AFTER** verified working | Move backup to `RefactoringArchive/` |

### 6.1 A Refactor's Blast Radius Exceeds Its Edit Set

The four sub-rules below share one property: in every originating case **the edit set was correct and complete on its own terms, and every declared gate passed.** What was wrong was the change *surface* — wider than the edit set, and invisible to anything mechanical the task had declared. They are ordered by edit type — collapse, consolidate, move, gate the move — so a reader doing one of those operations finds theirs first.

> [!constraint] Sub-rule A — deduplication is a merge with an explicit set difference
> Deduplication is framed as *removing redundancy*, which presumes the copy being deleted is a **subset** of the one being kept. That presumption is almost never checked and routinely false: two descriptions of one behaviour drift *apart*, each accreting details the other lacks.
>
> ```
> for each claim in B (the copy being deleted):
>     is it present in A (the survivor)?  -> yes: safe to drop
>                                         -> no:  MERGE INTO A FIRST, then delete
> ```
>
> In the originating case the "duplicate" table described one write documented **only** there. Deleting it outright would have left that behaviour documented in exactly zero places, with every gate reporting success.
>
> Three consequences:
>
> 1. **Audit the promotion target, not just the deleted copy.** The moment A becomes the single source, A's omissions stop being harmless and become defects — they were masked by B's existence, not absent.
> 2. **Expect the audit to expand the edit set, and let it.** A collapse that touches only the file you set out to shrink has not been audited.
> 3. **Do not accept a pattern search as the verification.** When two documents disagree *without sharing vocabulary* — which is exactly why they were allowed to disagree in the first place — no pattern matches both, and an empty result means nothing. The gate is an **end-to-end read of both documents**, and it is stated as such in the acceptance criteria so it cannot be quietly downgraded to a mechanical check.
>
> The shape generalises past prose: merging rules, deduping references, collapsing config layers, replacing inline docs with a link.

> [!constraint] Sub-rule B — measure copy count before and after an extraction
> An extraction has done its job only if the number of implementations goes **DOWN**. One dedup task extracted duplicated config-block surgery into a shared home, reported COMPLETE with every declared gate green — both pin suites byte-unmodified, full suite green, a real discrimination proof — and filled both consumers' import-guard fallbacks with full-fidelity duplicates of the logic just extracted:
>
> | n/a | Implementations | Lines |
> |---|---|---|
> | Before | 2 | baseline |
> | After | **3** | **+124** |
>
> The task's own "zero duplicated logic remains" criterion was unmet on disk. **Green gates cannot establish this, because none of them measures copy count.**
>
> The probe: pick a distinctive token from the logic being consolidated — a local variable name, not a function name, which the extraction legitimately keeps — and count the files carrying it at both ends.
>
> ```
> Grep  pattern='{distinctive local token}'  path='{target tree}'  output_mode='files_with_matches'
> # BEFORE: N files.  AFTER: must be fewer. Equal or greater = the extraction added a copy.
> ```
>
> **When a fallback must exist, prefer failing loudly to degrading silently — above all for code that writes user data.** A trivial no-op-safe fallback is fine. A duplicated *algorithm* behind an import guard is a divergence bomb with no detonator: nothing tests it, nothing compares it to the original, and it activates precisely when the system is already in an unexpected state. In the originating case the copies were marked no-coverage (so drift was structurally invisible) and they mutate user config (so drift means silently writing differently-shaped data, not crashing).
>
> **Precedent caveat:** an existing precedent in the codebase is evidence about what was done before, not about what is correct now. Weigh it by whether its **consequences** transfer, never by whether its shape matches.

> [!constraint] Sub-rule C — a move invalidates every patch that steers the moved symbol
> A moved function resolves its globals in its **new** module, and a re-export binds a NAME rather than a live indirection. So a patch installed against the old home compares the real code path against itself, passes, and pins nothing. A 9-module decomposition kept the suite green at 376 throughout and kept every old import path resolving; neither protects a test that reaches *in* to steer behaviour. Twelve of the affected sites steered the destructive-path invariant arbiters.
>
> The timing is the trap: the old binding identity was true right up until the function moved, so every patch worked and every green suite was honest.
>
> ```
> WRONG — patch target follows the import the test file uses:
>   patch('old_home.helper')        # old_home now re-exports; the patch binds a
>                                   # name nothing calls. Test passes, pins nothing.
> CORRECT — patch target follows the DEFINING module:
>   patch('new_module.helper')      # where the function's globals now resolve
> ```
>
> Three rules make the repair safe:
>
> 1. **Repoint targets and imports only.** Zero assertions, expected values, call counts or fixture data may change. Prove it with a **normalization diff**: rewrite the new module tokens back to the old name and diff against the pre-change file. A correct repoint collapses to pure additions.
> 2. **Prove each repoint discriminates.** A repointed patch that still fails to steer *looks* fixed and pins nothing — the same failure one address later.
> 3. **Watch for one fixture feeding two modules** after a seam splits. Independent bindings need independent patches; collapsing them to one silently unpins whichever consumer lost its patch.
>
> Corollary: a symbol the moved code needs may itself have to follow it, because a function's free-variable lookup resolves in its **defining** module, not its calling one.

> [!constraint] Sub-rule D — name the lifecycle stage your gate observes
> **A gate and the failure it should catch can live at different lifecycle stages, and green is the default answer for anything a gate structurally cannot reach.** Splitting a 3,685-line test monolith was gated on collected-count conservation. Two real bugs raise errors **when a test runs**, not when it is collected; the count stayed exactly 376 → 376 and the gate read fully green while tests errored.
>
> ```
> WRONG — conservation alone:
>   <collect-only> | tail -1        # 376 -> 376, EQUAL -> "conserved" -> PASS
>   # says nothing about whether any of the 376 actually executed successfully
> CORRECT — all three, in this order:
>   <compile-check each output file>  # parse errors (a slicing script's newline bug lands here)
>   <collect-only> | tail -1          # nothing dropped or duplicated
>   <run the suite> | tail -1         # nothing broken at execution
> ```
>
> Two corollaries:
>
> - **Run a per-module undefined-name lint on each newly created file, before the suite.** It is the cheap *complete* cross-reference check; a careful manual read still missed 15 undefined names across four modules.
> - **During an extract-module refactor, "remove unused imports" is not a safe cleanup.** A module import may be a patch target that appears nowhere else in the file. Compute each file's import set from what its body references, and treat over-importing as the cheap failure.
>
> Generalise in one line: for any gate, state the stage it observes — parse, collect, execute, integrate — and confirm something else covers the stages after it. This is about the **stage** a gate reaches, not the **shape** a pattern can see; the two fail independently.

#### Reviewer Check 089 — Refactor Deliverable With No Blast-Radius Sweep

- **Severity / Role / Type:** WARNING | Task Reviewer | NEW
- **What:** When a plan's deliverables include a **move, extraction, consolidation, or collapse**, its criteria MUST carry at least one blast-radius gate — because the edit set can be correct and complete on its own terms while the change surface is wider, and nothing the task already declares will object. The four gates that reach past the edit set are: a **copy-count probe measured at both ends**; a **set-difference audit** of the deleted copy against the survivor; a **sweep of the test surface** for patches steering the moved symbols; and an **execution-stage gate** beyond collection or compilation. A plan carrying none of them has gated the edit, not the change.
- **Detection:**
  1. Identify deliverables whose objective contains a move, extraction, consolidation, collapse, dedup, or merge verb.
  2. For each, read the criteria and classify every gate by the question it answers. Count how many of the four blast-radius gates are present. Zero → WARNING.
  3. For a collapse or dedup specifically: check for a stated end-to-end read of both documents or bodies. A pattern-search gate offered as the conservation check → WARNING (two descriptions that disagree share no vocabulary, so no pattern matches both).
  4. For an extraction: check for a copy-count probe with a BEFORE value recorded. A criterion phrased "zero duplicated logic remains" with no measurement behind it → WARNING.
  5. For a module move: check for a sweep of the test surface for patch targets naming the old home, and for a normalization diff proving the repoint changed only targets and imports.
  6. For any gate policing a move: name the lifecycle stage it observes. Collection- or compile-stage only, with no execution-stage gate after it → WARNING.
- **Finding template:**
```
[WARNING] Refactor deliverable gated on its edit set, not its change surface
File: {plan or task file path} | Location: {Deliverables | Success Criteria}
Issue: Deliverable {id} is a {move|extraction|consolidation|collapse} and its criteria carry none of: a copy-count probe measured at both ends, a set-difference audit of the deleted copy against the survivor, a test-surface sweep for patches steering the moved symbols, an execution-stage gate beyond {collection|compilation}
Fix: Add the blast-radius gate matching the edit type per references/session-execution-protocol.md §6.1 — for a collapse, an end-to-end read of both bodies stated in the criteria; for an extraction, a BEFORE/AFTER copy count on a distinctive local token; for a move, a patch-target sweep plus a normalization diff; and name the lifecycle stage every gate observes | Confidence: MEDIUM
```

---

## 7. Git Workflow

> [!binding] Git Discipline
> - **Commit every repo the session wrote before setting `Session Status: COMPLETE`.** The status is a claim about state on disk, and a successor's base is defined relative to that commit. In a multi-repo project, one repo's clean status is no evidence about another. See [dispatch-preflight-claim-expiry.md](dispatch-preflight-claim-expiry.md) §12.2.
> - If session produced code changes and `/code-review` has not already been run on all changed files, run `/code-review` before committing
> - **Push** automatically (no confirmation needed). The one hold is a `session end` gate: an Orchestration `## User-Action Gate` row whose Blocks Task names `session end` holds the closeout, the commit and the push until its Recovery row reads `RATIFIED` (`handlers/run.md`, "Session-end gate" under Phase 4). In an auto run, a parked `session end` gate holds the work paths of its session, and the bookkeeping paths are still committed and pushed (`handlers/run-Part-2-AutoRun.md`, "Held Work Paths")
> - **git add** specific files (never `git add .` or `git add -A`)
> - **commit by pathspec**: `git commit -m <msg> -- <paths>`, for a file this session owns whole. `git add` by path alone does not protect the commit, because a bare commit takes the whole index. A file a peer also holds follows §7.1
> - **Record the commit** — write the SHA and push state into Recovery's session commit pin right after the push succeeds, before any question to the user
> - **attribute a guard finding by author** before choosing restore or override. See `handlers/run.md` Step 4.0
> - **Prior-sprint Outputs guard** (run handler Step 4.0) must have passed before the session-end commit, or carry a recorded Recovery override

### 7.1 A Write-Set File a Peer Also Holds

> [!constraint] Never edit under a live peer, and never commit a shared file by pathspec
> A pathspec commit takes the whole working file. A shared file therefore carries the peer's hunks into this session's commit. The peer's own size and diff gates then measure this session's lines. This session's diff against its base also credits the peer's hunks to this session. A file this session owns whole keeps the §7 pathspec rule. A shared file takes one of the two routes below. The owner of the peer's hunks picks the route.

**Route 1: a live peer is mid-work. Split the task around the file.**

1. Narrow the HALT to the task that writes the held file. The base-recording task tolerates exactly the peer's ` M <file>` line and HALTs on any other dirty path.
2. Every task that does not write the held file proceeds.
3. The task that writes the held file runs in two passes on ONE runner. Pass A does everything except the held file and returns PARTIAL.
4. Pass B resumes the same runner after the peer commits. It takes a second base literal, `<FILE>_BASE`, set to HEAD after that commit. It gates the file against that base.
5. The peer has committed when `git status --porcelain -- <file>` prints nothing. Test that condition each time the orchestrator regains control. Do not start a background polling loop.
6. If the session closes first, commit the rest by pathspec and report pass B as open work. Never commit, stage or revert the peer's hunks.

**Route 2: a dormant draft holds hunks that avoid the target lines. Stage only this session's hunk.** A dormant draft belongs to an item that no session is executing. A file this session regenerates at close, such as the plans index, also takes this route when the generator writes a row for a peer's uncommitted plan. That file enters at step 3, because it has no peer diff to pin at Phase 1.

1. At Phase 1, pin the sha256 of the peer's diff for the file. List its hunks with `git diff -U0 -- <file>`. Confirm that none touches this session's target lines.
2. The runner's gate accepts that one ` M <file>` line and re-checks the hash before its first edit.
3. At close, write the file header and this session's hunk, and nothing else, to a patch file. Write it LF-only, because a text-mode write on Windows ends every line in a carriage return. One hunk can also hold a peer's line, such as two adjacent new rows of a regenerated index. A patch of that hunk stages both lines. In that case, skip the patch and step 4, and stage the file's content. Write the `git show HEAD:<file>` text plus this session's lines to a scratch file. Run `git hash-object -w --path=<file> <scratch file>`. Then run `git update-index --cacheinfo <mode>,<sha>,<file>`, with the mode that `git ls-files -s -- <file>` prints.
4. Run `git apply --cached --unidiff-zero --check <patch>`. Then run the same command without `--check`.
5. Prove three facts. `git diff --cached -U0 -- <file>` shows only this session's hunk. `git diff -U0 -- <file>` still shows the peer's hunks. `git diff --cached --stat` shows nothing foreign.
6. Commit the index with a bare `git commit -m <msg>` and no pathspec. Never name the shared file after `--`. A pathspec commit reads the working file and undoes the stage.

Never use `git stash` to separate the two sets of edits. A stash round-trip under `core.autocrlf` rewrites line endings.

WRONG — a pathspec commit of a file a peer's uncommitted draft also holds:
```
git commit -m "<msg>" -- <file>
# commits the whole worktree file: this session's hunk AND every drafted peer hunk
```
CORRECT — stage the own hunk, prove both sides, then commit the index:
```
git apply --cached --unidiff-zero <own-hunk.patch>   # patch written LF-only
git diff --cached -U0 -- <file>                      # only the own hunk
git diff -U0 -- <file>                               # the peer hunks, unchanged
git commit -m "<msg>"                                # no pathspec: commits the index
```

---

*Full details: [session-planning-protocol.md](session-planning-protocol.md), [session-context-budget.md](session-context-budget.md), [session-plan-requirements.md](session-plan-requirements.md), [read-confirm-act-protocol.md](read-confirm-act-protocol.md) (§1 READ-CONFIRM-ACT Pattern)*
