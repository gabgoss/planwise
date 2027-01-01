# Handler: /planwise run

**Purpose:** Execute a planned session using READ-CONFIRM-ACT protocol. Orchestrates task execution (DIRECT or DELEGATED), manages recovery state, generates session summary, captures lessons, and commits results.

**Invocation examples:**
```
/planwise run @APM-S01-01-Orchestration.md
/planwise run @Plans/MyPlan/Sprint-01/APM-S01-01-Orchestration.md
```

---

## Table of Contents

- [Config Gate](#config-gate-auto-init-fallback)
- [Phase 0: Pre-Execution Setup](#phase-0-pre-execution-setup)
- [Phase 1: Execution Gate (READ-CONFIRM-ACT)](#phase-1-execution-gate-read-confirm-act)
- [Phase 2: Task List Setup (Track B)](#phase-2-task-list-setup-track-b)
- [Phase 3: Task Execution Loop](#phase-3-task-execution-loop)
- [Phase 4: Post-Session Integration](#phase-4-post-session-integration)
- [Recovery Protocol](#recovery-protocol)
- [Error Handling](#error-handling)
- [Context Recovery](#context-recovery)

---

## Config Gate (Auto-Init Fallback)

1. Resolve config.yaml: a) `planwise/config.yaml`; b) `*/config.yaml` one level down from project root.
2. If found → continue. Extract `plugin_root`, `project.planwise_root`, `project.plans_dir`, `project.index_files.plans` (as `{plans_index}`), `project.lessons_dir`, and `project.index_files.lessons` (as `{lessons_index}`).
3. If NOT found: announce, resolve `{plugin_root}` from handler location, invoke `init_project.py` with `--auto-from "run"`, RE-RESOLVE, fail loud if still missing.

> [!gate] Config Malformed → FAIL LOUD
> If `config.yaml` is present but malformed, DO NOT auto-init. FAIL LOUD and STOP.

All directory paths resolve as `{planwise_root}/{dir_name}`.

---

> [!practice] Session-Level Effort for Large Runs
> This handler executes inline in the calling session, so the session's `/effort` setting governs the orchestrator. For a large DELEGATED session or a multi-sprint run, consider `/effort high` before invoking this command. It does NOT reach `planwise:task-runner`, which pins `effort: medium` in its frontmatter. See `references/agent-authoring.md` § Shipped Effort Levels. This recommendation is advisory only.

---

## Required References

Before proceeding, read these reference files from `{plugin_root}/references/`:

**Base references** (`markdown-conventions.md`, `callout-conventions.md`, `agent-orchestration.md`, `do-the-hard-things.md`, `native-tool-use.md`, `feedback-drafting.md`) are linked from SKILL.md, not loaded by it. Read one only when a step below cites it.

**Run-specific references (always load):**
1. Read `references/session-execution-protocol.md`
2. Read `references/read-confirm-act-protocol.md` — source for READ-CONFIRM-ACT, structural findings, and Cross-Task Coordination Flags: §1.3 the sender side (recording, authoring, propagating), §1.4 the receiver side (the four-source input set, and why every value an inherited flag carries is expired). Cited throughout this handler

**Conditional references:**
- If a task creates or modifies agents: Read `references/agent-authoring.md`
- If a task creates or modifies skills: Read `references/skill-authoring.md`
- If a task creates or modifies rules: Read `references/rule-authoring.md`
- If the run is an auto run (`--auto-run` or `--auto-resume`): Read `references/auto-run.md` — the definitions, dispositions, candidate block, state file, marker and stop conditions
- If a task involves DB writes or MERGE/upsert briefs: Read `references/task-content-fidelity.md`, `references/schema-pin-requirement.md`
- If a session is IPC/protocol/codec or runs a `git diff` gate: Read `references/verification-gates.md` and the `gate-*` files it names
- If executing in DELEGATED mode (orchestrator dispatches `planwise:task-runner` subagents): Read all four parts of the DELEGATED dispatch discipline — `references/agent-orchestration-delegated.md` (§1.1–§1.13, foundations and spawn-prompt construction), `references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` (§1.14–§1.22, dispatch mechanics and returns), `references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` (§1.23–§1.28, cross-cutting discipline), and `references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` (§1.29–§1.32, delivery, liveness and remediation). An orchestrator needs all four: Part 1 to build a spawn prompt, Part 2 to handle what comes back, Parts 3 and 4 for the constraints that bind every dispatch.
- If the plan was authored before today — held behind an external gate, scaffolded many sprints in one pass, or waiting on an upstream that has since closed: Read `references/dispatch-preflight-claim-expiry.md` — re-take the premises on the surfaces no gate reads before dispatch
- If a session runs verification tasks (match-pattern + pass/fail gate): Read `references/verification-task-authoring.md` and the `gate-*` files it names
- If a session authors a gate (guard, hook, linter, validation pass) or is about to report a gate's result as evidence: Read `references/verification-gate-evidence.md` and the `gate-*` files it names — run the positive control before citing the pass; when correct work and a gate's annotated value disagree, the artifact wins
- If a session cites a gate result as proof: Read `references/gate-discriminating-case.md` (could the input set contain the failing case?)
- If a session runs or reports a gate asserting a property of a diff — comment-only, no-logic-change, N-files-touched: Read `references/gate-baseline-independence.md` (§2-§3)
- If a session is about to cite a match pattern, a count, or a diff filter as proof — in a status block, a briefing figure, or a closeout: Read `references/gate-predicate-discrimination.md` — pair every anchor against its known-bad state from git
- If a session writes or accepts a count, a coverage ratio, a `no X survives` criterion, or an `N in = N out` balance gate: Read `references/gate-denominator-integrity.md` — take the denominator from outside the artifact being gated
- If a task authors or modifies a content-bearing artifact (a rule, agent, skill, or handler): Read `references/artifact-self-containment.md` — content-bearing artifacts must inline content from their source rather than cite it; see Step 3.3's self-containment grep gate
- If a session reports a total, a labelled aggregate, or a count stated in prose — in a Recovery file, a summary, or a handler doc: Read `references/measure-aggregate-provenance.md` — verify the addends and state the population beside the figure
- If a task measures model or harness behaviour, tests a hypothesis whose magnitude could differ in a consuming project, or reports that the record does not capture something: Read `references/measure-scope-and-sample.md` — declare n per cell before looking at any result
- If a task runs a did-the-figure-fall re-measure or dispatches probes under a budget guard: Read `references/measure-instrument-placement.md` — assert the traffic precondition before measuring

---

## AUTO-MODE Annotations

`<!-- AUTO-MODE: critical|convenience -->` HTML comments classify the `AskUserQuestion` call site that immediately follows them, per `references/auto-mode-policy.md` (canonical) and `references/skill-authoring.md` §4b (summary):

- **`critical`** — the gate MUST always prompt the user; never auto-infer (e.g., scope decisions, destructive actions, a missing required argument).
- **`convenience`** — in Auto Mode the handler MAY skip the prompt and proceed with the documented default; in normal interactive use it still prompts as written.

The annotations are inert during ordinary interactive runs — they guide Auto Mode behavior only.

---

## Phase 0: Pre-Execution Setup

### Step 0.1: Parse Arguments

Parse `$ARGUMENTS` to identify the orchestration file:
- `$1` or `@file` syntax -- path to an orchestration file, a Master Plan, or one task file (a file with a `**Task ID:**` line). A task file runs that one task, and Step 0.2 item 6 says which orchestration the other items read.
- `--resume` -- optional flag. Recorded for Step 1.3; it changes nothing in Phase 0.
- In an auto run (`--auto-run`, or `--auto-resume <run-id>`; with either, optional `--max-sessions <n>`; with `--auto-run`, optional `--max-items <n>`): before Step 0.2, follow `handlers/run-Part-2-AutoRun.md` heading "Start Turn" for `--auto-run` or heading "Entry" for `--auto-resume`.

<!-- AUTO-MODE: critical -->
If no argument provided, ask the user:
```
Which session should I execute? Provide the orchestration file path.
Example: /planwise run @Plans/MyPlan/Sprint-01/APM-S01-01-Orchestration.md
```

### Step 0.2: Locate Session Files

> [!gate] Before any Recovery or Outputs write, run `index_shape_preflight.py` as [`index-shape-gate.md`](../references/index-shape-gate.md) directs. <!-- AUTO-MODE: critical -->

1. Read the orchestration file
2. Extract from orchestration:
   - **Session ID** (e.g., `APM-S01-01`)
   - **Abbreviation** (e.g., `APM`)
   - **Sprint** folder path
   - **Execution Strategy mode** (DIRECT or DELEGATED)
   - **Session Task List** (all tasks with agents and dependencies)
   - **Task Files** table (paths to individual task files)
3. Locate the recovery file in the same directory: `{Abbrev}-S{XX}-{YY}-Recovery.md`
4. If recovery file does not exist, create it from [templates/recovery.md](../templates/recovery.md) using the orchestration's task list
5. Locate or create `Outputs/` directory in the sprint folder
6. **Task-file argument.** When `$1` is a task file, read this item before item 1. Check its producers, and stop before CONFIRM when one is not proven COMPLETE.
   - Items 1 to 5 read the one `*-Orchestration.md` in the task file's folder. If that folder holds none or several, say so and stop.
   - After item 5, run `python -B "{plugin_root}/scripts/dispatch_preflight.py" depends --candidate "{task file}" --plan-root "{plan folder}"`. `{plan folder}` holds the Master Plan.
   - Exit 0: continue.
   - Exit 1 with a `depends-on entries:` line: print every `not-complete:`, `unresolved:` and `ambiguous:` line verbatim. Do not go to CONFIRM.
   - Any other non-zero exit means the check did not run. Print its output and stop.
   - After exit 1, ask with `AskUserQuestion`, offering only the options below that apply. <!-- AUTO-MODE: critical -->
     - **Run the whole session.** Offer it only when no `not-complete:` line names a full task id, because this session does not produce another session's task. It drops the task-file scope. Say that it does not check any `unresolved:` or `ambiguous:` line.
     - **Run a producer first.** Offer it for `not-complete:` lines only. Restart at Step 0.1 with that producer's task file, lowest number first. Name the command that runs this task file again afterwards.
     - **End the run.** Always offer it.
7. **Task-file scope.** With a task-file argument, CONFIRM names that one task, and Phase 3 dispatches it alone.
   - If its own Step Completion Status row already reads COMPLETE, CONFIRM says that approval runs it again. `--resume` does not skip that approval.
   - Run Phase 4 only when every Step Completion Status row reads COMPLETE after the task's Step 3.3 update.
   - Otherwise take no further task, whatever Step 3.3 item 8 or Step 3.4 offers. Route the task's coordination flags per Step 4.4. Report its result, the open rows and any uncommitted changes. Then end the run.

### Step 0.3: Check Master Plan Status

Read the Master Plan. Check the `Status:` field.
- If `READY_TO_EXECUTE`, `REVIEWED`, `APPROVED` or `PLANNING` -- proceed. A `PLANNING` plan may hold unfilled sessions, and Step 1.1 refuses an unfilled session.
<!-- AUTO-MODE: critical -->
- Otherwise -- warn the user: "Master Plan status is `{status}`. Run `/planwise plan` or `/planwise review` first. Proceed anyway?" Use `AskUserQuestion`.

---

## Phase 1: Execution Gate (READ-CONFIRM-ACT)

> [!binding] READ-CONFIRM-ACT is MANDATORY
> No task execution begins until the user explicitly approves.

### Step 1.1: READ

Read these files completely (not skim):
1. Orchestration file (already read in Phase 0)
2. Recovery file -- check for resumption state. Distrust a `-` commit pin or missing `GATE_PENDING` row: check `git log`, fix Recovery first ([protocol](../references/session-execution-protocol.md))
3. All task files listed in the Task Files table (read file headers, objectives, agents). Then run `python -B "{plugin_root}/scripts/check_session_fill.py" "{session_dir}"`, where `{session_dir}` is the Orchestration's folder. Exit 1 with a `REFUSED:` line is a refusal, not a structural finding. Print every `UNFILLED:` line and the `REFUSED:` line verbatim. Tell the user to apply the fix that line names. Then stop before CONFIRM: end the run and run no later step. Any other non-zero exit means the check did not run: print its output and stop
4. The measurements those task files assert. Re-run each task file's Before commands at the session base, at least one Before block per distinct command shape, before CONFIRM, then compare each reading with the task's `# pre-edit:` annotation and its "does not exist yet" claims. A changed reading is a Step 1.2a structural finding. See [gate-diff-baseline-pinning.md §8.6](../references/gate-diff-baseline-pinning.md#86-a-base-is-a-statement-about-one-moment-commits-after-it-inside-the-gates-paths-break-every-delta-gate)
5. Run `Grep` for `^\*\*Split index:\*\*` over every Required Context file the task files list. When a task lists an index file and none of the sub-parts its `**Split index:**` line names, that is a Step 1.2a structural finding. The fix adds the sub-parts that hold the task's sections to its Required Context, before CONFIRM

While reading, watch for structural findings beyond the literal task scope -- latent defects in adjacent sections, anchors, or enumerations that the directive did not name but that the minimum coherent fix requires touching. See [read-confirm-act-protocol.md §1.2](../references/read-confirm-act-protocol.md#12-structural-findings-beyond-literal-scope) for the full rule.

### Step 1.1a: RECONCILE (Flag-Reconciliation Preflight)

> [!binding] Route binding cross-sprint flags into task files BEFORE confirming
> A binding coordination flag recorded in a sprint plan's `Carried-Forward Coordination Flags` section only reaches sessions scaffolded AFTER it lands. When THIS session was already scaffolded when the flag was recorded, the "re-propagate at scaffold time" step never fired — the session orchestrator reads only the orchestration / Recovery / task files, the flag is invisible, and tasks execute their stale EI-verbatim specs. In the incident this rule exists to prevent, a destructive prune operation shipped able to delete user content the contract existed to protect, and only a closeout cross-check caught it. Reconcile flags into the task files at session start, before the CONFIRM block.

> [!checklist] Flag-Reconciliation Preflight (Phase 1, between READ and CONFIRM)
> - [ ] **Enumerate all four flag sources first, then read every one.** Reading one source, finding nothing missing, and reporting success proves nothing — the failure is silent in the passing direction:
>   - [ ] This session's orchestration file, `## Pre-Known Cross-Task Coordination Flags`
>   - [ ] **Every immediately-upstream session's Recovery `Cross-Task Coordination Flags` table** — each session that this session's `Prerequisite:` field names, and the session directly before this one in plan order, also when the field reads `None`. This is the source most often skipped, and it is the ONLY path for a flag raised during execution rather than at plan time (see `references/read-confirm-act-protocol.md` §1.4.B: an already-scaffolded session never re-reads the sprint plan)
>   - [ ] The sprint plan's `## Carried-Forward Coordination Flags` section (if present)
>   - [ ] The Master Plan's `## Carried-Forward Coordination Flags` section (if present)
> - [ ] Diff the union of those four against what actually appears in the task files. A flag with no task-file hit is unrouted, however many plan files mention it
> - [ ] **Check every destination, not only the session.** For each flag, list every task whose deliverable the flag's text names, plus every task its front-door entry names. Each listed task file must carry the flag itself. A hit in a sibling task file does not count
> - [ ] **Route a deferred destructive review to the first live execution.** This item covers a flag that carries a `DEFERRED (user action required)` destructive-diff review. Find the task in this session whose Execution Steps make the first live execution of the path. See destructive-change-requirements.md §10.4 for the definition. Route the flag into that task file. When no task holds one, surface a Step 1.2a structural finding. Do not route the flag to a task that only wires or builds the path
> - [ ] **Match on the flag's SUBJECT, never on its id alone**, at every step of that diff. Ids are sender-scoped and collide freely, so a destination already carrying that id makes a missing flag look present — and a sender's own "delivered" record is written in the same pass that performs or fails the write, so it is never evidence. Recover a zero-hit flag, renumber it if its id is occupied rather than overwriting the occupant, and record the propagation gap as a finding rather than a silent patch. See [dispatch-boundary-evidence.md §5](../references/dispatch-boundary-evidence.md#5-a-flag-the-sender-says-it-delivered-is-a-claim-only-the-destination-file-is-evidence)
> - [ ] Run `python -B "{plugin_root}/scripts/flag_subject_diff.py" --sprint-plan {sprint plan} --master-plan {master plan} --orchestration {orchestration} --session {session id}`. It checks both hops by subject, not only by id: carried rows (from the sprint plan and from the Master Plan and its Part files) against the orchestration, then each orchestration row against every task file it names. An absent optional section prints a `note:` line and counts as empty, and exit 2 means a file cannot be read. A destination whose subject is reworded but which carries the flag's `Flag {n} from {source-task-id}` reference is listed as a reworded hit and counts as routed. Check its content by hand. `{source-task-id}` is the task id in the row's Source cell, and a cell with no task id is used whole. Each unrouted task row prints the reference it accepts. A row with an empty Source cell has none. Rows naming no task still need the per-deliverable routing above.
> - [ ] Route each missing flag: write it into the affected task file(s) under `## Pre-Known Cross-Task Coordination Flags`, and carry it into that task's spawn prompt at dispatch
> - [ ] **Re-derive every value the flag supplies before acting on it** — its counts, its scope forecast, its classification, and its prescribed remedy. The location is usually still good; the values are expired. A flag's own supplied verify gate is the most dangerous artifact it carries, because a stale gate fails correct work and reads as "your fix is broken". See [read-confirm-act-protocol.md §1.4.C–§1.4.D](../references/read-confirm-act-protocol.md#14-reconciling-an-inherited-flag-receiver-side)
> - [ ] **Count every absence check against the whole target before routing it.** A routed flag or an orchestrator-authored delta may carry a check such as "this pattern MUST match 0 times". Record the before-count in the delta. Map each hit to an in-scope edit, a recorded Scope-Expansion Decisions row, or a check narrowed to the in-scope region. A hit outside the scope is a sibling finding. See [gate-satisfiability.md §6](../references/gate-satisfiability.md#6-an-absence-check-must-match-the-edit-scope-of-its-own-brief)
> - [ ] **When a commit lands between CONFIRM and the first dispatch** (including the commit CONFIRM asked for), re-verify each routed flag's factual claim at the new HEAD: backlog status, named-symbol existence, figures. Record the correction beside the sender's text per [§1.4.E](../references/read-confirm-act-protocol.md#14e-preserve-the-senders-text-record-the-correction-beside-it), and only then let a spawn prompt carry it. See [§1.4.C](../references/read-confirm-act-protocol.md#14c-treat-the-location-as-reliable-and-every-value-as-expired)
> - [ ] Record the routing as a **table** in Recovery — one row per flag: `Flag | Source file | Destination task | Disposition` — so the count is auditable rather than asserted. The `Destination task` cell lists every task the flag names, each with its own disposition. Add the Change Log row alongside it ("flag preflight — N flags routed to tasks X, Y")
> - [ ] Keep the sender's original wording; record any correction beside it with the measurement that settled it. A conditional flag whose condition was measured and NOT met is routed as *resolved, with its measurement* — never dropped, never left open
> - [ ] If a routed flag CONTRADICTS an **Execution Step**, **Success Criterion**, **Schema Pin**, `Output:` line, or orchestration write-target row → structural finding: surface it in the CONFIRM block via the Step 1.2a Option A / Option B gate; do not dispatch first. An applied name correction is the exception: confirm that the code defines the new name, then apply step 4 of "A Name Correction Is Applied Before the Next Dispatch" ([flag authoring surfaces](../references/read-confirm-act-protocol-Part-2-FlagAuthoringSurfaces.md)) to this session. Worked example: [read-confirm-act-protocol.md §1.4.K](../references/read-confirm-act-protocol.md#14k-a-flag-that-contradicts-a-task-file-step-is-a-structural-finding-not-a-delivery)
> - [ ] A file / write / create flag is a write-set delta: count its produce-verbs against the `Output:` artifact count, and a mismatch is the finding. Read an ordering flag ("X before Y") against X's pinned command. See [flag authoring surfaces](../references/read-confirm-act-protocol-Part-2-FlagAuthoringSurfaces.md)
> - [ ] A CONFIRM restatement or approved flag that changes a task's write set updates the path list and the expected literal of every count gate over that set in the same edit. A literal above the path count is a structural finding (`gate-denominator-integrity.md` §2.1)
> - [ ] A flag whose text is an unresolved fork must be pinned before dispatch — leaving a "pick one and say so" open means each runner resolves it ad hoc, with no recorded decision for downstream sessions to inherit

**The two-hop propagation model (why the receiver routes the last hop):**

A coordination flag reaches an executing task in two hops, each with one owner:

- **Hop 1 — upstream closeout (sender).** Delivers every flag to the downstream session's front door: its orchestration file's `Pre-Known Cross-Task Coordination Flags` section when already scaffolded, else the sprint plan's `Carried-Forward Coordination Flags` section. The sender NEVER reaches into another session's task files.
- **Hop 2 — downstream session start (receiver, THIS preflight).** Routes each flag into its own task files, as their single writer.

Corollary — when an upstream contract SUPERSEDES an EI-verbatim block, the flag MUST say so explicitly (e.g. "the LIVE implementation supersedes EI §N"). Spawn-prompt injection alone is acceptable ONLY for informational flags. A binding contract belongs in the task file so it survives resumption and is visible to reviewers.

### Step 1.1b: PEER-WORK READ

> [!binding] Read every repo's status before CONFIRM, and attribute each dirty path
> Run `git status --porcelain` in every repo the session touches, nested repos included (`git -C <nested repo> status --porcelain`). A dirty path the plan did not write is **foreign** until this session's Files Modified list claims it. Find its owner before dispatch. HALT, revert, and override are remedies for this session's own changes only.
>
> Surface a foreign path in the CONFIRM block as a structural finding (Step 1.2a). Options: commit the peer's finished work here after verification, the owner commits it, dispatch literally and HALT, or split around a live peer or hunk-stage beside a dormant draft (`references/session-execution-protocol.md` §7.1). Committing a peer's work is the user's decision, never the session's. Log the approval as a Scope-Expansion Decisions row. The foreign paths attributed here are the peer-owned list of the path-set form of a "wrote nothing under X" gate (`references/verify-before-cite.md` §9.B.24 item 4). Re-read status at each return to attribute any path that appeared mid-task before that gate runs. See [read-confirm-act-protocol.md §1.5](../references/read-confirm-act-protocol.md#15-attribute-a-dirty-path-before-choosing-a-remedy) for the verify-stage-commit order. On a resume, run the resume compare of `references/gate-diff-baseline-pinning.md` §8.6 before the first dispatch. A wanted user edit to an in-scope file adds a per-file base option to the Step 1.2a gate.
>
> On the first start of a plan with a requirements copy, an attended run offers to commit such files before the approval: the release review counts them as the plan's work.

### Step 1.1c: PLUGIN-PATH CURRENCY CHECK

> [!binding] Check every versioned plugin path in the plan before CONFIRM
> A stale versioned cache path makes a gate run the old tool and report OK. Run the check over the Plan root that holds the Master Plan, not the session folder, because Sprint Plans and sibling sessions carry gates too:
> ```bash
> python -B "{plugin_root}/scripts/check_plan_plugin_paths.py" --config {planwise_root}/config.yaml {Plan root}
> ```
> - **Exit 0:** continue.
> - **Exit 1:** do not dispatch. Print every `[STALE]` line and every `[RATIO]` line verbatim in the CONFIRM block as a structural finding (Step 1.2a). The user chooses one option: route a binding gate line with the installed path beside each stale gate (record the routing in Recovery), re-scaffold the stale task files, or proceed knowingly (record the acknowledgment in Recovery).
> - **Exit 2:** print the `NOT CHECKED:` line verbatim, say so in the CONFIRM block, and continue. Exit 2 is never a pass.

### Step 1.1d: SESSION START CENSUS

> [!binding] Re-measure every census row at the session base before CONFIRM
> When the orchestration file holds a Session Start Census, re-run each row's command at the session base. Write `CENSUS {name} = {value} (scaffold {value}; {artifact} at {commit}; {date})` to Recovery Key Findings for each row.
>
> A `halt` row whose value moved is a structural finding (Step 1.2a). A `substitute` row's session-base value goes into the `Census:` line of each spawn prompt whose task gate names it, and a runner never reads Recovery. A row that a task's `**Blind To:**` names stays out of that task's Census line. A gate of that task that names the row is a Step 1.2a structural finding. A `pinned` row's scaffold value goes there instead. Its Recovery line carries that value after the `=` and reads `pinned; re-measure` in place of `scaffold`. A moved `pinned` value is no finding.
>
> Under DIRECT or INLINE execution the session keeps the values in context and reads Recovery only on a resume. See `references/verify-before-cite.md` §9.B.24.

### Step 1.1e: CONSUMES FILL

> [!binding] Read every cross-sprint consumed value from the producing session before CONFIRM
> For each sprint-plan `## Consumes` row whose Consuming Task is in this session, read the producing session's Recovery `## Session Commit Pin` and `## Files Modified`. Run the row's Read Command against that commit. Write `CONSUMES {Name} = {value} (producer {task} at {commit}; {date})` to Recovery Key Findings.
> Then put `{Name}={value}` in the `Census:` line of each spawn prompt whose task names `{census:<Name>}`. A value that a task's `**Blind To:**` names stays out of that task's Census line. A gate of that task that names it is a Step 1.2a structural finding.
> A `-` pin, a producing task that is not COMPLETE, a read that errors or prints nothing, or a failed Consumer Asserts check is a Step 1.2a structural finding. Do not dispatch and do not default the value. See `references/task-file-and-tracking-requirements.md` §9.

### Step 1.1f: OUTSIDE-WRITER RE-TAKE

> [!binding] Re-take the inputs a writer outside the plan can change, before CONFIRM
> Four claims in a plan held before dispatch expire with no gate to read them. See [dispatch-preflight-claim-expiry.md §13](../references/dispatch-preflight-claim-expiry.md#13-a-writer-outside-the-plan-changes-its-inputs-sibling-plans-hooks-repository-settings-and-upstream-commit-pins).
> - **Hooks and deny entries.** Read the `PreToolUse` hooks and the `permissions.deny` entries of every settings file the session loads. Check every pinned command against them. A refusal is a Step 1.2a finding, and the answer goes into the task files.
> - **Sibling plans.** For a plan authored before today, run `git log --oneline <authoring commit>..HEAD` over each write target and re-take each recorded hash. A foreign commit or a changed hash is a Step 1.2a finding.
> - **Upstream commit pin.** For each session that `Prerequisite:` names, and for the session directly before this one in plan order, also when the field reads `None`, read its Recovery `Session Commit Pin`. A `-` pin under COMPLETE is an unmet "committed" prerequisite. Attribute the dirty paths through Step 1.1b, offer the three options, and pin the base after the decision.
> - **Repository settings.** For a plan that pins a merge command, run `gh api repos/<owner>/<repo> --jq '{merge:.allow_merge_commit,squash:.allow_squash_merge}'`. A pin the settings refuse, or a pin with no recorded reading, is a Step 1.2a finding.

### Step 1.1g: LIVE-ORCHESTRATOR CHECK

> [!binding] Find out who is acting before a re-entry dispatches
> Run this step when the Recovery file reads `**Session Status:** IN_PROGRESS`. Print its `**Orchestrator:**` line and the last Change Log row (status and date) as a Step 1.2a structural finding. Ask the user who owns the session, and dispatch nothing until the user answers. On a takeover, write your own `**Orchestrator:**` line and a Change Log row with Status `OWNER` and both tokens in Notes. Skip this step only when `--resume` was passed and the three Step 1.3 conditions hold. See [session-execution-protocol.md §4, "A Re-Entry Finds Out Who Is Acting Before It Dispatches"](../references/session-execution-protocol.md#a-re-entry-finds-out-who-is-acting-before-it-dispatches).

In an auto run, an `**Orchestrator:**` line that holds this run's owner token takes over, and a foreign token stops the run: see `handlers/run-Part-2-AutoRun.md` heading "Entry".

### Step 1.2: CONFIRM

Before this block, run the `blind` check for every task (Step 3.2, addendum 1). Then output the confirmation block. See [examples/confirmation-block.md](../examples/confirmation-block.md) for correctly formatted examples (standard, multiple files, fresh session, recovery, and structural-finding variants).

> [!template] Context Confirmation
> ```
> CONTEXT LOADED
> File: {orchestration filename}, {recovery filename}
> Current State: {Session Status from Recovery -- NOT_STARTED | IN_PROGRESS | COMPLETE}
> Last Completed: {last COMPLETE task from Recovery, or "None" if NOT_STARTED}
> Next Action: {first PENDING task description, or "Resume from Task {N}" if resuming}
> Structural Finding: {none, or one-line summary — see §1.2}
> ```

#### Step 1.2a: Structural Finding (when READ reveals one)

If Step 1.1 surfaced a structural defect that makes the literal task scope produce a self-inconsistent artifact, the CONFIRM block MUST include a `Structural finding` paragraph AND an explicit Option A (Coherent) / Option B (Literal) block before proceeding. The executor MUST NOT pick a path before the user answers -- see [read-confirm-act-protocol.md §1.2](../references/read-confirm-act-protocol.md#12-structural-findings-beyond-literal-scope) for the template and rationale.

If the user approves Option A (or any expansion beyond the literal scope), the Phase-1 approval reference (the AskUserQuestion turn or timestamp) MUST be recorded in:
- Recovery's `Scope-Expansion Decisions` section (see [templates/recovery.md](../templates/recovery.md))
- Summary's `Scope-Expansion Decisions` block in Context Notes (see [templates/summary-template.md](../templates/summary-template.md))

In an auto run, no person answers this block. The finding is settled, parked or stops the run: see `handlers/run-Part-2-AutoRun.md` heading "Question and Stop Sites".

> [!practice] Recommend the Coherent Option — Effort Is Not a Tiebreaker
> When surfacing Option A (Coherent) / Option B (Literal) — or any fix-versus-patch choice that arises during execution — the "(Recommended)" label goes to the coherent, complete treatment by default. Diff size, renumbering churn, or ripple through dependent files is never by itself a reason to recommend the partial path: dependent references are exactly what closeout reconciliation exists to update. Recommend the partial path only when a real constraint forces it (an interface external consumers already depend on, an irreversible-migration boundary, an explicit user deadline) and name that constraint in the recommendation. The user still chooses — this rule governs which option the executor endorses. Project quality compounds; deferred coherence rarely gets cheaper than it is today. Full principle, exception clause, and stage table: [do-the-hard-things.md](../references/do-the-hard-things.md).

### Step 1.3: ACT

<!-- AUTO-MODE: critical -->
Use `AskUserQuestion`: "Ready to proceed with {next action}?"

Only proceed after user approval. If Step 1.2a surfaced a structural finding, the AskUserQuestion options are the A (Coherent) / B (Literal) pair, not a generic "proceed?" -- the user's choice IS the Phase-1 approval reference recorded in Recovery and Summary.

> [!gate] `--resume` — skip the approval only for a proven mid-session resume
> When `--resume` was passed at Step 0.1, skip the `AskUserQuestion` above ONLY when ALL three hold, read from the Recovery file Step 1.1 loaded:
> 1. `**Session Status:** IN_PROGRESS`
> 2. the `## Session Boundary Note` section is present (see `templates/recovery.md`)
> 3. `**Resume State:** complete`
>
> When all three hold: append `Resume: --resume accepted — {the Next Dispatch line}` to the Step 1.2 `CONTEXT LOADED` block, log a Recovery Change Log row `RESUMED (--resume)` and write this orchestrator's `**Orchestrator:**` line in the same Recovery write, and proceed to Phase 2 with no question asked. Phase 0, Step 1.1, Step 1.1a, and Step 1.2 are NOT skipped — their reads are what a re-entry needs.
> When any condition fails: ignore the flag, append `Resume: --resume ignored — {the failing condition}` to the block, and ask as usual. A structural finding at Step 1.2a always asks, flag or no flag.

In an auto run, `auto_run.py --enter` exit 0 is the approval, also after a Step 1.2a finding that the run settled or parked: see `handlers/run-Part-2-AutoRun.md` heading "Entry".

### Step 1.4: Requirements Copy

- **First start of the plan.** Only when the Master Plan's `**Requirements:**` line names a copy, no row of its `## Session Completion Tracking` has started, and this Recovery reads `NOT_STARTED`. `{copy}` is that path resolved from the Master Plan's folder. After the approval and before any status changes, run the call below, so that earlier commits do not count as the plan's work. On `another command works on` or `could not lock`, repeat it twice at most. Print a `refused:` or `error:` line that stays, and go on. Copy each `note:` line into Recovery Issues. Then, in one Recovery write, set `**Session Status:** IN_PROGRESS` and your `**Orchestrator:**` token and the time (in an auto run, the run's owner token).
  ```bash
  python -B "{plugin_root}/scripts/release_review.py" add-repo --config "{planwise_root}/config.yaml" --copy "{copy}" --refresh
  ```
- **Later answers.** An answer of the person that changes what the plan must do goes into the requirements copy by item 4 of "Requirements Capture Step" in `handlers/plan.md`, which says when a plan has one.

---

## Phase 2: Task List Setup (Track B)

> [!gate] Run this phase only when the Task tools are present
> Check your tool list. A name in the deferred-tools list counts as present. If `TaskCreate` is present, run Phase 2 and every later step marked **(Track B)**. If it is absent, skip Phase 2 and every **(Track B)** step, and never call a tool you do not have. The Recovery file is the tracker on both tracks. `references/session-execution-protocol.md` §5 carries the gate, the two tracks, and what survives a compaction or a `/clear`.

### Step 2.1: Check Existing Tasks

Run `TaskList` to see what the list already holds. The list is per Claude session by default. Foreign entries appear only when a shared list id was set at launch, or when an earlier planwise run happened in this same Claude session.

> [!constraint] Task List Isolation
> WRONG: Delete or overwrite existing tasks from other sessions.
> CORRECT: Add your tasks alongside existing ones using `[{ABBREV}-##]` subject prefixes.

### Step 2.2: Create Task Entries

For EACH task in the orchestration's Session Task List:

```
TaskCreate(
  subject: "[{ABBREV}-{task-num}] {task-name}",
  description: "{task objective from task file}",
  activeForm: "Executing {task-name}",
  metadata: { taskFile: "{task-file-absolute-path}", recovery: "{recovery-file-absolute-path}" }
)
```

After each call, write the returned task id into the Recovery file's `## Task List Map` table, one row per step (`templates/recovery.md`).

**Resume or re-hydrate.** Run this branch when some tasks are already COMPLETE in Recovery, or when `TaskList` shows no `[{ABBREV}-` entry because a `/clear` started a new list:
- Create entries for ALL tasks
- Immediately mark completed tasks via `TaskUpdate(status: "completed")`
- Mark the current in-progress task via `TaskUpdate(status: "in_progress")`
- Rewrite the `## Task List Map` in full, because every id is new

After a context compaction the list is intact. Do not re-create entries. Refresh statuses to match Recovery.

### Step 2.3: Set Dependencies

For tasks with declared dependencies in the orchestration:

```
TaskUpdate(
  taskId: "{task-id}",
  addBlockedBy: ["{dependency-task-id}"]
)
```

---

## Phase 3: Task Execution Loop

For each task in the orchestration's Session Task List (respecting dependency order):

### Step 3.1: Pre-Task Setup

1. Read the task file completely
2. If the Orchestration carries `## User-Action Gate`, find each row whose Blocks Task names this task. If that gate's row in the Recovery `## User-Action Gate` table reads `OPEN`, log `GATE_PENDING: {gate}` in the Change Log and stop for the user's answer. A row that reads `REJECTED` stops the session and reports the gate.
3. Re-read the Recovery `**Orchestrator:**` line and the last Change Log row. A token or row this orchestrator did not write means STOP: dispatch nothing and ask the user who owns the session. A `-` token over a Change Log that holds only `CREATED`, or this orchestrator's own token, means write its own token and the time. A window that cannot recall its own token asks.
4. If this task runs a destructive path live, find a routed flag that names a `DEFERRED (user action required)` destructive-diff review of that path, or this session's own diff adding it. While the user has not run `/code-review ultra` on that diff, log `GATE_PENDING: /code-review ultra` in the Change Log and stop for the user's answer. Once the user has run it, log that in the Change Log before dispatch (destructive-change-requirements.md §10.4).
5. Mark task IN_PROGRESS in recovery file
6. Settle a name correction in Key Findings that no Change Log row records as applied or rejected (Step 3.3, item 1). Then run the Step 1.1 split-index check again over this task's Required Context files that an earlier task of this session wrote, because those files did not exist at Step 1.1. A task that lists an index file and none of the sub-parts its `**Split index:**` line names stops dispatch and goes to the Step 1.2a gate
7. **(Track B)** Update the task list: `TaskUpdate(taskId: "{id}", status: "in_progress")`

**A gate with a decision id.** An auto run can park a gate and go on. The gate row of Recovery, or a Change Log row such as `GATE_PENDING: D3`, then names the decision id. In a normal run, a task with such a row and no later answer waits. First run `plan_decisions.py list --plan "{plan name}"`, because the user can answer in the ledger alone. Under the id, a line that starts with `answer of` and ends with `not applied:` marks an answer that no turn applied. Then ask nothing and call no `answer`: go on with the write and with `apply`. An answer with the status `answered` whose words postpone the gate or refuse the act releases nothing: ask the user how to go on, and write no `RATIFIED` and run no `apply` until new words of the user allow the work. With no such line, ask the user before the dispatch. A reply that postpones the gate, such as "later", is no answer. Never store it, because a stored answer releases the work. The gate stays open, and the task waits. Write the user's answer word for word to a text file, and store it. An answer that refuses the gate takes `--reject`. For a gate that the Orchestration declares, the Allowed Answers cell of its row says which answers refuse it:

```bash
python -B "{plugin_root}/scripts/plan_decisions.py" --config "{planwise_root}/config.yaml" answer --plan "{plan name}" --id D3 --text-file "{file}"
```

Then write the answer, word for word, into the Recovery `## User-Action Gate` rows or into the task it changes. A gate with no declared row takes it in a Change Log row that names the decision id and the act. Set the Status cell of a declared gate's row: `RATIFIED` when the answer allows the work, and `REJECTED` when it refuses the gate. A gate with the status `rejected` in the ledger always gives `REJECTED`. The cell stays `OPEN` while another question of the gate has no answer, unless the user rejected one.

Only then mark the record with the same script, also for a rejected gate: `apply --plan "{plan name}" --id D3 --where "{that place}"`. A rejected gate still holds its work after `apply`, until the plan changes. Without the stored answer, the next auto run still holds the work behind the gate.

In an auto run, a gate of item 2 or item 4 is parked or stops the run, by the value of `Decisions:`. A `REJECTED` row of a gate that the ledger holds does not stop the run, and the ledger decides which task can run next: see `handlers/run-Part-2-AutoRun.md` heading "Question and Stop Sites".

### Step 3.2: Dispatch by Execution Mode

Read the orchestration's `## Execution Strategy` section.

> [!decide] Execution Mode Dispatch
> | Declared Mode | Behavior |
> |---------------|----------|
> | **Blind task, any mode** | A task whose `**Blind To:**` header lists an entry, or whose `BLIND {task} = {entries}` line CONFIRM wrote to Recovery, runs in a fresh `planwise:task-runner` as a sequential DELEGATED dispatch with the BLIND DISPATCH block, also under DIRECT or a missing Execution Strategy. Never execute it in this window: Step 1.1d has already put the census values here. A task with a `**Blind To:**` entry and a `**Runs In:** main session` line cannot run blind: the `blind` check prints `conflict:` for it, a Step 1.2a structural finding, and the user removes one of the two lines. Until then, dispatch nothing for that task. |
> | **DIRECT** | Execute the task yourself. Read all Required Context listed in the task file. Follow the task's Execution Steps. |
> | **DELEGATED** | You are the ORCHESTRATOR. Launch `planwise:task-runner` agent. Do NOT read task Required Context yourself, except a task whose `**Runs In:**` line says main session: Execute that task yourself, as in DIRECT Mode. |
> | **Missing** | Treat as DIRECT. Warn user: "Execution Strategy not declared -- defaulting to DIRECT mode." |

Before a task runs, in any mode, snapshot its declared outputs: `python "{plugin_root}/scripts/check_expected_output.py" --task {task file} --output {declared output files} --snapshot`. Step 3.3 then counts only what the task wrote. Add `--reset` only when the user approves a re-run of a task marked COMPLETE.

#### DIRECT Mode

1. Read all files listed in the task's Required Context table
2. Follow the task's Execution Steps in order. A step that creates a name whose Source reads `assumption` follows the fourth case in section 3 of `agents/task-runner.md`
3. Write output files as specified in Expected Output
4. Verify Success Criteria are met

#### DELEGATED Mode

You are the ORCHESTRATOR. Choose dispatch mode for the current dependency layer (tasks whose `Depends On` are all COMPLETE): **Sequential** for 1-2 tasks, or when any task in the layer targets a file another layer task also targets (output-file collision); **Parallel** for 3+ tasks with no inter-dependencies and disjoint output files.

A task whose `**Runs In:**` line says main session is never dispatched: you run it, after the other tasks of its layer return (`references/session-plan-requirements.md` § Execution Strategy (Set by Planner)). Dispatch every other task to `planwise:task-runner`. The choice between Sequential and Parallel counts only the dispatched tasks. A blind task never joins a parallel batch: dispatch it alone, and leave it out of that count.

Before dispatching, read the DELEGATED dispatch discipline for the sections each part holds:

- `references/agent-orchestration-delegated.md` — §1.3 (context boundary), §1.6 (path-rule injection), §1.8 (HARD CONSTRAINTS skeleton), §1.13 (shared-edit-target strategy; parallel-dispatch Recovery contract).
- `references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` — §1.17 (classify every return before consuming it), §1.19 (Model-Floor Bridge), §1.20 (1M-Exception Dispatch), §1.21 (Background vs Foreground Gate), §1.22 (Anti-Patterns checklist).
- `references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` — §1.29 (a subagent's world is its definition plus its prompt — name the delivery channel).
- `references/parallel-layer-shared-objects.md` — before composing the layer: anything two members share but neither writes, file or not.
- `references/dispatch-batch-gate.md` — after the batch returns green and before consolidating: the cross-checks only the orchestrator can run.
- `references/verify-verdict-source.md` — §12 at acceptance, sequential or parallel: gate a runner's method, consolidation or coverage claim with an instrument that can fail on it, not on output shape.
- `references/dispatch-boundary-evidence.md` — while writing the prompt and reading the return: confirm each inbound flag arrived (§5) before resolving its consumer (§2).
- `references/measure-from-the-record.md` — when a recovered reply is synthesised or a permission result is graded: the synthesis is provisional, and a denial is scored on `permission_denials`, never on `is_error` alone.
- `references/measure-artifact-identity.md` — when a runner and the orchestrator disagree about what a file says, or a read-only layer runs while another session may write the tree: triangulate line numbers, pin content hashes, and at close commit only what this session wrote.

The spawn prompt is the Orchestration's `## Spawn-Prompt Skeleton`, filled once per task. Replace each `{placeholder}` with the task's value and keep every other line, including the numbered HARD CONSTRAINTS and the SCOPE BOUNDARY. The exception is what the skeleton says to omit: each line whose note says to omit it when that note applies, the Notice's filler line, the Resume clause on a first dispatch, and the whole Operational Ceiling Notice when no threshold applies. Fill `Permitted per Execution Step` and `Decision branches` from the task file's Execution Steps. On the `Base commit:` line, name the base as the task's gates name it, which is `{Abbrev}_S{XX}_BASE` in a plan scaffolded from the current template. Give it the value in force for the session, per `references/gate-diff-baseline-pinning.md` section 8.6. The agent guard refuses a prompt that keeps a placeholder or lacks a canonical HARD CONSTRAINT, so follow its refusal text and dispatch again. The skeleton states the single-task scope in three positions, so the scope holds against a session-scoped identity that would outrank a single mention. When the Orchestration has no skeleton (a plan scaffolded before the rule), fill the skeleton in `{plugin_root}/templates/orchestration.md` instead. When the Orchestration's numbered HARD CONSTRAINTS are older than that template's, use the template's numbered items, filled for the task. Pass the filled text as `prompt`:

```
Agent(
  subagent_type: "planwise:task-runner",
  run_in_background: false,
  description: "Execute task {task-num}: {task-name}",
  model: "{model-override-from-task-file-Agent-field}",
  prompt: "{the filled Spawn-Prompt Skeleton, plus the addenda below}"
)
```

Four addenda go on top of the filled skeleton:

1. **Recovery file.** On sequential dispatch only, add `Recovery file: {recovery-file-absolute-path}` under `Output directory:`. A blind task never gets the line. Give it the BLIND DISPATCH block below in its place, and write its task row IN_PROGRESS before the dispatch. Its prompt relays no earlier task's finding, flag row or Recovery text, and leaves out every value its entries name. Before CONFIRM, run `python -B "{plugin_root}/scripts/dispatch_preflight.py" blind --candidate {task file} --recovery {recovery file}` for every task, after Steps 1.1d and 1.1e. Each `undeclared:`, `withheld:`, `holds:`, `unresolved:` or `conflict:` line is a Step 1.2a structural finding. The user declares the entries (write `BLIND {task} = {entries}` to Recovery), changes the row or the task file, or accepts a row, or one `holds:` line by its `{file}:{line}` (write `BLIND-ACCEPT {task} {row or file:line}` to Recovery Scope-Expansion Decisions). `{task}` is the task id, and the check reads both lines from `--recovery`. Before each blind spawn, write the filled prompt to `{session Outputs}/{task-id}-blind-prompt.md` and run the check again with `--prompt`. Pass `--env-source {file}` when the ENVIRONMENT DISCIPLINE paths came from a file other than `{project root}/CLAUDE.md`, and name the same file on the block's `Environment source:` line. A blind prompt takes no other line: a path rule the task needs and a drifted `Outputs/` name go into the task file as a Required Context row, not into the prompt. Exit 1 means do not dispatch. Exit 2 means the check did not run, so do not dispatch either.
2. **Environment discipline.** When the project declares an isolated environment (Config Gate), add the block below. Emit the interpreter, linter and runner paths in the platform-matched form (POSIX `./.venv/bin/{tool}` or Windows `.\.venv\Scripts\{tool}.exe`), never both.
3. **First-spawn diagnostic.** On the session's FIRST dispatch only, add the probe lines below.
4. **Write-by line.** On every dispatch, add the line below. `{W}` is the `80 percent` figure that `python -B "{plugin_root}/scripts/turn_estimate.py" {task file}` prints, or the limit minus the write phase's cost when that is lower, for a transcript-reading or proof-loop task (`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.5). The script prints the figure on its error line too, when it cannot read the task's estimate line.

```
## ENVIRONMENT DISCIPLINE
Do not change directory — pass absolute paths for file arguments, or
`git -C {repo-path}` for git, so a bare tool name resolves against the
paths given, not a changed working directory. Use these tool paths
exactly as written — a bare tool name resolves to the platform
default, not this project's environment:
  interpreter:  {env-interpreter-path}
  linter:       {env-linter-path}
  test/notebook runner: {env-runner-path}
  (each project-relative, in a form an allow entry grants)
Confirm connectivity/setup with {env-interpreter-path} {project-precheck}
BEFORE doing dependent work.

First-spawn diagnostic — run one probe per tool class this task invokes.
HALT if a probe is denied, or if the interpreter output does not resolve
inside the project environment:
  {env-interpreter-path} -c "import sys; print(sys.executable)"
  {env-linter-path} --version
  {env-runner-path} --version
```

```
Write by tool call {W}: write every file on this task's Output line, and in
sequential mode this task's Recovery row, by your {W}th tool call, even if
steps remain. Write a figure you have not found yet as `unmeasured (reason)`.
Then finish the remaining steps and update those files.
```

The BLIND DISPATCH block:

```
## BLIND DISPATCH — Recovery Handling
This task must stay blind to: {entries}.
Withheld paths: {the withheld paths the blind check prints, or none}
Environment source: {the file the ENVIRONMENT DISCIPLINE paths came from, or none}
Do NOT read, edit, or write the Recovery file or a withheld path, even where a
task step tells you to: this block supersedes that step.
The orchestrator writes this task's Recovery entries from your status block.
No earlier task's finding is relayed to you, and no later message will relay one.
Return your completion as the structured status block in your FINAL message.

## Status Block delivery (REQUIRED)
If your harness returns your final message to the orchestrator (a subagent
hand-back), make the status block that final message and do not also call SendMessage.
Otherwise deliver it by calling the SendMessage tool with to="main".
Plain-text output then does NOT reach the orchestrator.
```

**Plugin root:** Read `plugin_root` from `config.yaml` at dispatch and write it as the `Plugin root:` line of every spawn prompt. The value never comes from a path inside a task file.

**Project root:** The project root is the directory that holds the folder Step 1 resolved `config.yaml` from. Write its absolute path as the `Project root:` line of every spawn prompt. A runner given no interpreter uses it to find a project `.venv`.

**Model override:** The `model:` parameter in the Agent tool call MUST match the Agent field declared in the task file (e.g., if task file says `Agent: Haiku`, use `model: "haiku"`) — except when `references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.19 (Model-Floor Bridge) or §1.20 (1M-Exception Dispatch) raises it for this dispatch only; log the raise per those sections, never silent.

**Parallel dispatch (3+ tasks):** launch all task-runners in the layer in a single message (multiple Agent tool calls in one assistant turn — they run concurrently). Include the PARALLEL DISPATCH addendum and Status Block format from `references/agent-orchestration-delegated.md` §1.13 in each spawn prompt, and omit the `Recovery file:` parameter — parallel runners must not touch Recovery. Before dispatch, repeat the called-symbol grep on each brief, routed flags included (`references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §17.4): a layer-mate's symbol makes the layer sequential, and so does a read of a layer-mate's Output path (same §17.4). After all runners return, classify each per `references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17, then reconcile Recovery centrally per §1.13's orchestrator contract and Step 3.3's "After a parallel batch" instructions below.

Every parallel spawn prompt keeps the skeleton's `## Status Block delivery (REQUIRED)` block above the Status Block format, so the prompt names the delivery channel as well as the block's format (`references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.29.1).

> [!pitfall] Mixed-Mode Layer
> **Problem:** A dependency layer where two tasks share an output file. Dispatching the whole layer in parallel races on that shared file (separate from the Recovery-file question).
> **Solution:** Apply `references/agent-orchestration-delegated.md` §1.13 to the *output files*: if any two tasks in the layer share an output target, the layer is NOT parallel-eligible — fall back to Sequential dispatch for the whole layer, or split the offending pair into a separate sub-layer.

### Step 3.2a: Handle Permission Denial

If a tool-permission prompt denies a write during dispatch or execution (DIRECT or DELEGATED) -- most commonly a `.claude/**` target, which the harness permission classifier gates independently of planwise authorization -- follow this protocol, in order:

1. Write the applied-vs-denied edit list to Recovery BEFORE anything else.
2. STOP and surface the precise file plus the remaining edits to the user.
3. Never re-issue the identical batch in the same mode.
4. On resumption, apply only the remainder, recording any unclearable edit as a non-blocking residual in the Summary.

In an auto run, a denied write that stops a task is parked as a gate or files a candidate, by the value of `Decisions:`. Any other denied write files a candidate that carries an open question. The session continues with independent tasks: see `handlers/run-Part-2-AutoRun.md` heading "Question and Stop Sites".

### Step 3.3: Post-Task Update

> [!binding] Recovery Update After EVERY Task
> Update the recovery file AFTER EACH TASK completes -- never batch updates.
>
> **Parallel-dispatch exception:** With 3+ task-runners in parallel in a DELEGATED session, the runners do NOT write Recovery. The orchestrator (you) reconciles it centrally once after the batch returns, before dispatching the next dependency layer. See Step 3.2's DELEGATED Mode (Parallel dispatch) and `references/agent-orchestration-delegated.md` §1.13 Recovery-file subsection.

In an auto run, append each finding and each runner's `CANDIDATE:` file to this attempt's candidates file, `Candidates-{n}.md`, after a single task or a batch: see `handlers/run-Part-2-AutoRun.md` heading "Capture".

After each task completes (DIRECT or DELEGATED, sequential):

1. **Recovery file** -- update immediately:
   - Mark task COMPLETE with timestamp
   - For a blind task, take its key findings from `KEY_FINDINGS` and its files modified from `OUTPUT_FILES` in its status block
   - Add key findings to "Key Findings" section (re-file a bullet naming another session's file as a `Cross-Task Coordination Flags` row before the next dispatch, and before propagating a finding test its stated mechanism against its count and tag a failing one `CONTESTED`, per `references/read-confirm-act-protocol-Part-2-FlagAuthoringSurfaces.md` "A Flag's Stated Mechanism Is Tested Against Its Count")
   - Apply each `NAME CORRECTION:` bullet, and each new name approved through a `BRIEF COLLISION`, to the register row, its Sprint Plan copies and every task file of this session, before the acceptance gates and the next dispatch (same file, "A Name Correction Is Applied Before the Next Dispatch")
   - Add files modified to "Files Modified" section
   - Add Change Log entry: date, step number, status, notes, and the runner id and round kind (`agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.7)
   - Update "Current Step" to next task number
   - User-gate `ROUTE/FLAGS`: log `GATE_PENDING: {value}` before any commit, push, or question
2. **(Track B) Task list** -- update status: `TaskUpdate(taskId: "{id}", status: "completed")`
3. **Verify output** -- confirm expected output files were written (if applicable), then run `python "{plugin_root}/scripts/check_expected_output.py" --task {task file} --output {output files...}`, leaving out a file the task deleted -- exit 1 means their summed tokens miss the task's Context subtotal `(output)` figure by over 20% (a review signal per `references/agent-orchestration-delegated.md` §1.4). Exit 2 means nothing was compared: record that, never a pass, and where no file lines printed, run `measure_files.py` on the files. With no snapshot, a file that existed before the task ran is not compared: record that, whatever the exit code. Any runner-read generated artifact reporting WARN/OVER is split per the Multi-Part convention before the task is accepted
4. **Verify structure** -- if the task's Expected Output declared required headings or table-column headers, grep the produced file for every one of them; on a miss, resume the same runner with a single corrective instruction rather than accepting and reconciling downstream, unless it is past the size ceiling in `agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.7 (then dispatch a fresh runner per that section) (for a blind runner, send only the fixed messages of Step 3.4)
5. **Resolve gated conditional branches** -- when a gating task completes, resolve every conditional branch it was gating. Runs at post-task reconciliation, not at scaffold time -- the measurement does not exist at scaffold time, which is why the branch was written conditionally. Procedure: (1) re-read the completed task's output against every downstream task file that declared it as a dependency; (2) grep those task files for conditional language:
   ```bash
   grep -nEi "if the probe|expect .* if|unless|otherwise|print rather than assert|if .* found" {session_dir}/*-Task-*.md
   ```
   (3) resolve each hit from the landed measurement and write the resolved branch in as a binding contract, with the evidence inline. The routed branch survives a session halt. Write no branch and no evidence into a task file whose `**Blind To:**` names the completed task: a branch that task needs is a Step 1.2a structural finding.
6. **Self-containment grep gate (BINDING when the task authored or modified a content-bearing artifact):** if the task's declared output touches a rule, agent, skill, or handler file, run the grep from [`references/artifact-self-containment.md` §4](../references/artifact-self-containment.md#4-mechanical-verification) on the produced files. It MUST return zero matches. On a match, do NOT mark the task complete: re-dispatch the runner with the grep output requesting the cited content be inlined, or open a follow-up task. A task whose output touches ONLY bookkeeping artifacts skips this gate (exempt zones: [§4.1](../references/artifact-self-containment.md#41-what-the-grep-deliberately-does-not-cover)).
7. **Session-length checkpoint** -- evaluate the configured thresholds now that Recovery is current, and on a trip recommend a session boundary. See [Step 3.5](#step-35-session-length-checkpoint). It observes and recommends; it never halts the loop on its own.
8. **THEN** proceed to next task — after the layer-edge stop gate below, when it applies.

After a **parallel batch** of 3+ task-runners returns:

1. Parse the status block each runner delivered, by its hand-back or by `SendMessage` (schema: the field table of `references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` §1.28)
2. **On a missing block, name the tool AND the recipient in the re-request.** This resumes the same runner for the same unit of work, so check it against the size ceiling in `agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.7 first. A generic re-request — "reply with your status block" — reproduces the original failure, because it leaves the channel unnamed a second time. Send the runner: `Deliver your status block now by calling the SendMessage tool with to="main". Plain-text output does not reach me.` Acceptance does not wait on this: run the on-disk deliverable gate (`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.4) meanwhile, which confirms COMPLETE independently of the block. The recovered block then supplies KEY_FINDINGS for the reconciliation below (`references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.29.1).
3. Verify referenced OUTPUT_FILES exist on disk for every COMPLETE row
4. **Recovery file** -- write ONCE for the entire batch:
   - One Step Completion row per task in the batch, all with the reconciliation timestamp
   - Append every runner's KEY_FINDINGS to the "Key Findings" section (same re-file screen; a `FLAG:` bullet is a flag row; apply each `NAME CORRECTION:` bullet as above)
   - Append every runner's OUTPUT_FILES to the "Files Modified" section
   - One Change Log row per task (or one batch row noting the parallel group), each naming the runner id and round kind (`agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.7)
   - Update "Current Step" to the next dependency layer
   - Log `GATE_PENDING` for any planned stop (as above)
5. **(Track B) Task list** -- mark every batch task `completed`
6. **Session-length checkpoint** -- evaluate ONCE for the whole batch, after the central Recovery reconciliation above. See [Step 3.5](#step-35-session-length-checkpoint). A batch boundary is the safest place in a delegated session to take a split, because no runner is in flight.
7. **THEN** dispatch the next dependency layer (sequential task, or next parallel batch) — after the layer-edge stop gate below, when it applies.

> [!gate] Layer-edge stop — `context.run_layer_stop` (`off` by default)
> Read `run_layer_stop` through `scripts/config_loader.py::get_token_saver_extension_config()` — never hardcode it. When it is `off`, this gate does nothing. When it is `on`, and the task just reconciled closes a dependency layer — every task whose `Depends On` were satisfied at the same point is now COMPLETE or BLOCKED; number the layers from L1 in dispatch order, or take the orchestration's `**Declared layers:**` line when it has one — do these three things BEFORE the next dispatch:
>
> 1. **Write Recovery `## Session Boundary Note`** (the section is in `templates/recovery.md`): `**Next Dispatch:** task {n} ({Agent}), layer L{k+1}` — or `none` when no PENDING task remains; `**Resume State:** complete` only when every box of the Resume-State Completeness checklist holds (`references/session-execution-protocol.md` § Session-Length Checkpoint), otherwise `incomplete`; `**Written At:** {timestamp}`.
> 2. **Print exactly this line and END YOUR TURN** — no further tool call, no next dispatch, nothing after it:
>    ```
>    LAYER BOUNDARY: L{k} complete. Next dispatch: task {n} ({Agent}), layer L{k+1}. Say "continue" to proceed.
>    ```
>    When no task remains the line reads `LAYER BOUNDARY: L{k} complete. Next dispatch: none. Say "continue" to proceed to Phase 4.`
> 3. **On the next user prompt**, resume at the Next Dispatch line without re-running Phase 0 or Phase 1 — Recovery is current, and this is the same session. If the session was cleared in between, `/planwise run <orchestration> --resume` re-enters through Phase 0 (Step 0.1).
>
> The stop is a fixed point a supervisor can act on: a person types `continue`, or a hook module reads the Recovery note and decides between continuing, compacting, or clearing. The gate itself never compacts and never clears.

### Step 3.4: Handle Task Failure

**Reported failure** — the task fails or returns BLOCKED. Both arrive in a status block:

1. Update recovery: mark task BLOCKED with description
2. **(Track B)** Task list: leave as in_progress (do not mark completed)
3. Decide: if remaining tasks depend on the blocked task, halt execution. If independent tasks remain, continue with those.
4. Report to user: "Task {N} is BLOCKED: {reason}. Continue with remaining tasks?"

In an auto run, a task that a question blocks is settled and dispatched again, is parked or files a candidate, by the value of `Decisions:`. A task that a failure blocks files a candidate in place of item 4, independent tasks continue, and the session closes INCOMPLETE: see `handlers/run-Part-2-AutoRun.md` headings "Question and Stop Sites", "Capture" and "Outcomes".

**Unreported silence** — nothing arrives at all. This is a different branch, and it is the one where you must act on inference rather than on a report. A runner produces no observable output between dispatch and its final status block, so silence alone does not distinguish *working* from *dead* from *stalled*.

1. **Do NOT re-dispatch yet.** Re-dispatching onto a live runner puts two writers on one task's declared output set (rationale: `agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.30, cited in step 2).
2. **Run the liveness check** in `references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.30: sample the runner's own transcript twice, a minute apart. A last-entry timestamp seconds old means alive. Minutes old **with no line growth across both samples** is a genuine stall. Do not substitute an agent listing or a disk inventory: neither shows whether a writer is still attached (§1.30 gives the measurement).
3. **Alive** → wait, or steer the existing runner with a message (`agent-orchestration-delegated.md` §1.7, §1.10). Do not replace it, and do not write to anything it owns (`agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` §1.26).
4. **Stalled** → resume the SAME agent per `agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17, never a fresh one, while the runner is inside the size ceiling in §1.17.7. Past the ceiling, or for a new round of work, dispatch a fresh runner per §1.17.7.
5. **Genuinely dead** → re-dispatch, and put two things in the replacement's brief: an inventory of what the dead runner left on disk marked **UNVERIFIED**, and the frozen-snapshot self-check from `agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.30 (compare the inventory against live modification times before the first write, and HOLD if anything moved).

For a blind runner, send only one of three fixed messages: the status-block re-request of Step 3.3; the resume directive `You stopped before your task finished: no status block, and your last message reads as unfinished. Resume the task yourself, with your own tool calls. Do not dispatch another agent.`; or `Your output lacks the required heading {heading}. Add it, then return your status block.` with a heading from the task file's Required headings. Never steer a blind runner with free text: dispatch a fresh one with the checked prompt instead. The UNVERIFIED inventory lists only paths on its Output line, and goes into the task file's Notes for Agent.

6. Record which branch fired in Recovery, with the measurement that settled it — not the conclusion alone.

### Step 3.5: Session-Length Checkpoint

The orchestrator's context window grows monotonically across a session — nothing in the task loop resets it, and compaction is rare (observed once in 99 measured sessions). The driver is session **length in turns**, not task count: the task-count correlation is weak, while every measured session above 500,000 tokens ran at least 194 turns and every session below 150,000 ran at most 89.

**Evaluate at each task boundary** — sequential Step 3.3 item 7, or once per parallel batch at the batch list's item 6 — and trip on whichever threshold is reached first:

| Threshold | Config sub-key | Shipped default |
|-----------|----------------|-----------------|
| Projected window size | `context.token_saver_session_checkpoint.window` | 400,000 |
| Turn count | `context.token_saver_session_checkpoint.turns` | 194 |

Read both values through `scripts/config_loader.py::get_token_saver_extension_config()` — never hardcode them. The projected window is the same figure the orchestrator-window advisory reports (see [token-saver-profile.md](../references/token-saver-profile.md) "Orchestrator-Window Expectation"). When `context.token_saver_orchestrator_advisory` is `off`, skip the evaluation entirely.

> [!constraint] State the defaults' provenance accurately — they are chosen operating points, not a statistical boundary
> Never describe 194 or 400,000 as a decile or an onset. The measured basis is in [session-execution-protocol.md](../references/session-execution-protocol.md#session-length-checkpoint) and [token-saver-profile.md](../references/token-saver-profile.md) "Orchestrator-Window Expectation".

**On a trip, in order:**

1. **Complete the in-flight task.** Never interrupt a dispatch — a half-finished runner is precisely the incomplete handoff this checkpoint exists to avoid.
2. **Write complete resume state.** Recovery current through the last completed task; every Cross-Task Coordination Flag routed per Step 4.4; and a session-boundary note naming the **exact next dispatch** (task id, its agent, and the dependency layer it belongs to) — written into Recovery's `## Session Boundary Note` section, the same lines the layer-edge stop gate writes. This write is the load-bearing half of the feature — the completeness checklist is in [session-execution-protocol.md](../references/session-execution-protocol.md#session-length-checkpoint) §4 Session-Length Checkpoint.
3. **Recommend a boundary — never force one.**
   <!-- AUTO-MODE: convenience -->
   <!-- Default: Continue (log the advisory and proceed). A split is disruptive, and an unattended run must not self-truncate on an advisory. -->
   Use `AskUserQuestion`: "Projected window is {current} against a {threshold} checkpoint ({which} tripped). Continue this session, or split here?" — options **Continue** and **Split here**.
4. **Log the carrying-cost arithmetic either way** — the projected window, the threshold that tripped, and the break-even below — in Recovery's Key Findings, on both branches.

In an auto run, a trip writes the resume state of item 2, skips item 3 and closes the session with outcome CHECKPOINT: see `handlers/run-Part-2-AutoRun.md` heading "Outcomes".

**Break-even.** A split is not free: the next session pays a fresh session-start load, measured at medians of 43,724 and 68,224 tokens in two corpora. One split per session therefore breaks even at roughly 200,000 tokens, so splitting a light session is a net loss. A boundary taken where the heaviest sessions crossed 400,000 would roughly halve their peaks.

**Risk.** The checkpoint **recommends and records** — it never force-terminates. A boundary is safe only when resume state is complete (see [session-execution-protocol.md](../references/session-execution-protocol.md#session-length-checkpoint)).

---

## Phase 4: Post-Session Integration

After all tasks complete (or all tasks that are neither blocked nor held by a gate complete), settle an open name correction first (Step 3.1, item 6). Then:

**Session-end gate.** If the Orchestration carries `## User-Action Gate`, find each row whose Blocks Task names `session end`. That gate holds all of Phase 4: the closeout, the commit and the push. While its row in the Recovery `## User-Action Gate` table reads `OPEN`, or that table holds no row for it, log `GATE_PENDING: {gate}` in the Change Log, hand the user the row's Hands the User document, and stop for the answer before Step 4.0. With no answer, do what the row's No Answer cell says. A row that reads `REJECTED` stops the session and reports the gate. Session Status stays `IN_PROGRESS`, so a later run of this Orchestration enters Phase 4 again.

A `session end` gate that has a decision id takes the steps of Step 3.1: look in the ledger before the question, store a new answer, set the Status cell of its row, and run `apply`.

In an auto run, this gate is parked or stops the run before Step 4.0, by the value of `Decisions:`. A `/code-review ultra` that Gate 2 of Step 4.5 owes is treated in the same way. A parked gate takes the work paths of the session as held paths, and the session closes without a commit of them: see `handlers/run-Part-2-AutoRun.md` heading "Outcomes".

### Step 4.0: Prior-Sprint Outputs Guard

A session must not leave a **completed prior sprint's** `Outputs/` artifact modified or deleted. Those files are the artifact of record that later sprints adjudicate against and that signoffs quote; mutating one rewrites the evidence a past decision was made on, after the fact. Any re-executed producer — a notebook, a generator script, an `--inplace` formatter, a doc emitter — can do this and still exit 0, and per-task verification never catches it because every task checks only its own outputs.

Run the guard BEFORE generating the summary, so a violation halts closeout while the session state is still intact:

```bash
python {plugin_root}/scripts/check_prior_sprint_outputs.py \
  --config {planwise_root}/config.yaml \
  --current-session {session-folder-path}
```

The script exits 0 when clean and 1 when it finds a BLOCKING violation, printing one block per finding:

```
BLOCKING: modified file under a COMPLETE sprint's Outputs/
  path:          {plans_dir}/{Plan}/{Exec-Abbrev}/Sprint-{XX}-{Name}/Session-{YY}-{Name}/Outputs/{file}
  owning sprint: {Abbrev} Sprint-{XX} Session-{YY}  (Status: COMPLETE)
  change:        M   (+{ins} -{del})
```

**On a clean result** — continue to Step 4.1.

**On a BLOCKING result** — do NOT proceed to Step 4.1. Present the findings to the user and resolve one of three ways. Restore and override are correct only for a mutation this session made. The guard reads the whole tree and the index and cannot tell which session produced a change.

| Resolution | Action |
|---|---|
| The mutation was unintended | Restore the file (`git checkout -- {path}`), fix the producer so it no longer writes to that path, and re-run the guard. Closeout resumes only after a clean run. |
| The mutation is a genuine correction to a past artifact | Record the override in the Recovery file (format below), then proceed. The override is never silent and never inferred — it requires explicit user acknowledgement. |
| The mutation is foreign: staged or modified by a concurrent session | Record it in Recovery as foreign. Leave the file untouched. Surface it to the user. Do not restore. Do not override. Evidence: the session's own Files Modified list against the flagged path. |

Recovery file override entry:

```markdown
### Prior-Sprint Outputs Override

| Path | Owning sprint | Change | Acknowledged by | Reason |
|------|---------------|--------|-----------------|--------|
| {path} | {Abbrev} S{XX}-{YY} | M (+{ins} -{del}) | user | {why this correction is intended} |
```

> [!verify] Prior-sprint Outputs are unmodified at closeout
> ```bash
> python {plugin_root}/scripts/check_prior_sprint_outputs.py --config {planwise_root}/config.yaml
> # MUST exit 0, OR every reported path MUST have a corresponding
> # "Prior-Sprint Outputs Override" row in this session's Recovery file.
> ```

**Untracked new files are not findings.** Adding a new file to a completed sprint's `Outputs/` is not the hazard this guard exists for; only mutation or deletion of an existing tracked artifact is.

**Not a git repo / no Master Plan tracking table** — the guard reports what it could not cover and exits 0. It never fails closed on an absent input, but it never stays silent about reduced coverage either (see the script's coverage line).

### Step 4.1: Generate Session Summary

Read recovery file and orchestration file. Generate the summary document using [templates/summary-template.md](../templates/summary-template.md).

**Content sources, one row per template section (in template order):**

| # | Section | Content Source |
|---|---------|----------------|
| 1 | Tasks Completed | Recovery file step table |
| 2 | Key Deliverables | Files Modified in Recovery |
| 3 | Issues Encountered | Issues table in Recovery |
| 4 | Verification Results | Build/test results from execution. Step 4.5 writes the destructive-diff row |
| 5 | Success Criteria Status | Orchestration success criteria, and the Step 4.2.1 line |
| 6 | Context Notes | Key Findings in Recovery |
| 7 | Consumption Record | Orchestrator window accounting for this session, plus the per-task consumption rows in Recovery. Field semantics are defined once in the template's own Consumption Record section — do not restate them here |
| 8 | Next Session | The resolver output below, as the `**Next run:**` line |
| 9 | Lessons Learned | Lesson files created this session (populated after Step 4.2) |
| 10 | Plan-Specific Sections | The H3 sections this session needed that no template heading covers (omit when there are none) |

Resolve the next session once, here, before Step 4.3 marks this one COMPLETE. The script reads the Master Plan tracking table, crosses sprint boundaries, and never writes:

```bash
python {plugin_root}/scripts/resolve_next_session.py --config {planwise_root}/config.yaml --orchestration "{orchestration path}"
```

It prints `NEXT: /planwise:planwise run @{path}`, `NEXT_UNSCAFFOLDED: {Sprint} {Session}`, or `NEXT: none`. Copy the value after the colon into the Summary's `**Next run:**` line. When an `Unfinished earlier:` line follows, copy it below that line and add it to the Step 4.6 completion block.

Write to: `Outputs/{Abbrev}-S{XX}-{YY}-Summary.md` in the sprint folder.

### Step 4.2: Lesson Capture

**Session scripts first.** Run `handlers/lessons.md` Capture Mode Step 1a: enumerate the scripts this session wrote, classify each, and capture a lesson for every kept row (Steps 2-4 there). Then continue with the question below for lessons that are not scripts. In the summary's Lessons Learned section, list each script lesson by id and, under `lessons.auto_capture_scripts: false`, paste the enumeration table under `Session scripts (unclassified): {N}`. Write the no-lessons line of this step only when no script lesson was captured either.

<!-- AUTO-MODE: convenience -->
<!-- Default: No (proceed without confirmation; user can invoke /planwise lessons capture separately). -->
Ask the user: "Were any lessons learned during this session?"

**If yes, for each lesson:**

1. Derive the next ID with `python {plugin_root}/scripts/parse_lessons.py --config {planwise_root}/config.yaml --next-id`; take the lesson file template from `templates/lesson.md`
2. Determine from session context:
   - What was learned
   - Domain (infer from files worked on, or ask user)
   - Technology and language involved
   - Severity (high / medium / low)
3. Draft the lesson with the frontmatter of `templates/lesson.md`, filled from item 2. Set `origin:`, `promotion-target:` and `enforced-by:` by asking the Resolution Matrix in `references/lessons-schema.md`.
4. Present draft to user: "Capture this lesson? (approve / edit / skip)"
5. If approved:
   - Write file: `{lessons_dir}/LL-{NNN}-{Domain}-{Name}.md`
   - Run the generator; append the changelog entry
   - Update the summary's Lessons Learned section with the lesson reference

**If no lessons:** Write "No lessons captured this session." in the summary's Lessons Learned section.

### Step 4.2.1: Release Review

Run it when Step 4.1 printed `NEXT: none` with no `Unfinished earlier:` line, also when a task is BLOCKED, but not when an auto run closes INCOMPLETE or CHECKPOINT, and not when it closes PARKED. Read `references/release-review.md` and follow it: the code review of Step 4.5 comes first, `release_review.py` builds a packet, and an agent that never saw the plan judges it. With an `Unfinished earlier:` line, the Summary's `**Release review:**` line reads `waits for {labels}`. Every skip is recorded there as `skipped: {reason}`.

In an auto run, its blocks are filed by `handlers/run-Part-2-AutoRun.md` heading "Filing".

### Step 4.2a: Candidate Filing (auto run only)

A normal run skips this step. In an auto run, file every candidate of the session once, before Step 4.3: see `handlers/run-Part-2-AutoRun.md` heading "Filing". The step skips on outcome CHECKPOINT and when the candidates file holds no block.

### Step 4.3: Update Plan Status

1. Run the closeout writer as a dry run, read its report, then run it again with `--apply`. Take `--master-status` from item 4. Pass `--sprint-status` with `COMPLETE` when every other session of the sprint reads COMPLETE in the Master Plan tracking table, and `IN_PROGRESS` otherwise. The session that closes last need not have the last number, because a parked session can close after it. Omit `--sprint-status` when no sprint plan exists.

   ```bash
   python {plugin_root}/scripts/closeout_session.py --config {planwise_root}/config.yaml --orchestration "{orchestration path}" --sprint-status {value} --master-status {value}
   ```

2. The writer sets the Recovery `Session Status` and the orchestration `Status` to COMPLETE. It sets the sprint plan and Master Plan `Status` tokens to the given values. It writes this session's Master Plan `## Session Completion Tracking` row. It updates a Sprint Overview `N / M` count from those rows, and re-bases each `../` path in a routed flag to the destination file. A second `--apply` changes nothing.
3. Exit 1 means the writer refused and wrote nothing. Read each `REFUSED` line, fix the file it names by hand, and run the writer again.
4. Decide the Master Plan status for `--master-status`. When the writer sets COMPLETE, it drops an `awaiting` note from the Status line and names the dropped text in its report. For any other value the writer flips the token only, so append ` — awaiting {user action}` to the Status line by hand when a gate is pending. A gate that the decision ledger holds never adds the note, because an auto run stops on it: such a status reads `IN_PROGRESS` with no note, and the ledger and the final message name the gate. Decide the Step 4.5 destructive-diff state first. A `DEFERRED (user action required)` state is a pending user-action gate (` — awaiting /code-review ultra`), so step 6 leaves the Resolves items PLANNING:
   - If all sprints COMPLETE AND no user-action gates pending → `Status: COMPLETE`
   - If all sprints COMPLETE BUT user-action gates pending (per Master Plan "Project Complete When" section) → `Status: IN_PROGRESS — awaiting {user action}` (per `references/session-execution-protocol.md` Discovery / Meta-Plan Status section)
   - If not all sprints COMPLETE → `Status: IN_PROGRESS`

   > [!practice] User-Action-Gate Check
   > When all sprints COMPLETE, check Master Plan's "Project Complete When" section for user-action gates. If user-action gates remain, set IN_PROGRESS with note — NOT COMPLETE.
5. Set the Master Plan `*Last Updated:*` footer to today. Run `python {plugin_root}/scripts/generate_plans_index.py --config {planwise_root}/config.yaml --write`. On exit 2 nothing was written. Print the `Error:` line verbatim and route by cause. `hand-authored plans index`: the Phase 0 Index shape gate was bypassed, so run it. `neither a hand-authored nor a generated`: `/planwise upgrade` will not migrate it, so point the user at `migrate_plans_index.py --report`. An over-budget render is written with a warning and exits 0: pass the warning on and suggest the user shorten the index. Exit 2 names a shape refusal only.
6. **Close the backlog items this plan resolves** — only when step 4 just set the Master Plan to `Status: COMPLETE`:
   1. `Read` the Master Plan header `**Resolves:**` field. Absent, or `none`: skip this step. A Master Plan authored before the field existed names the item under `## References` instead — treat that citation as the field.
   2. For each item id listed, `Edit` the item file **first**: append a dated line under its `## Notes` section (create the section if absent) — `{today}: resolved by plan {Abbrev}; closed at session {session-id}`. Edit before the status write, because the status write archives the file.
   3. Then, per item:
      ```bash
      python {plugin_root}/scripts/update_backlog.py --config {planwise_root}/config.yaml --id "{item_id}" --status=COMPLETE
      ```
      and once after the last item:
      ```bash
      python {plugin_root}/scripts/generate_backlog_index.py --config {planwise_root}/config.yaml --write
      ```
   4. If step 4 set `IN_PROGRESS — awaiting {user action}` instead, leave every listed item `PLANNING` and name them in the Step 4.6 output so the user sees what is still open.
   5. Record the closed ids in the Summary's Context Notes.

> [!constraint] Twin-BB reconciliation — if a backlog route already shipped this plan's deliverables, reconcile instead of duplicating
> A plan and a backlog item that name the same deliverables are twins. If this session found its deliverables **already satisfied** at the first dispatch layer (you grepped each deliverable against the live target and it already existed), a backlog route (`/planwise backlog` Route A/B, a direct commit) shipped them and never retired this twin plan. Do NOT re-author or re-run idempotency-unsafe steps ("append N rows", "insert at max+1") against already-satisfied state. Reconcile instead: set this plan's Master Plan / sprint / orchestration `Status: COMPLETE (superseded — shipped via BB-{NNN} {route} {date})` (and its footer date), run `generate_plans_index.py --write`, and record the linkage in the Summary. The reverse defect is the same class: a Master Plan that reaches COMPLETE while the items in its `**Resolves:**` field are still `PLANNING`. Step 6 above closes them.

### Step 4.4: Propagate Cross-Task Coordination Flags

> [!binding] Downstream-Propagation Gate
> Every row in the Recovery file's `Cross-Task Coordination Flags` section MUST be propagated into the downstream consumer's plan file BEFORE the Git Commit step. A flag recorded only in upstream Recovery and never propagated is functionally a dropped constraint. See [references/read-confirm-act-protocol.md §1.3](../references/read-confirm-act-protocol.md#13-cross-task-coordination-flags) for the full lifecycle and destination matrix.

1. Run `Grep` for `^\*\*Split index:\*\*` over this session's task Output files first. For each file with a `**Split index:**` line, run `Grep` for its name over the task files of every not-yet-run session. Add one Recovery `Cross-Task Coordination Flags` row per downstream session that names the index, its sub-parts, and the sections each consuming task reads. Step 2's destination matrix then routes those rows. Read the Recovery file's `Cross-Task Coordination Flags` section. If the section is empty or absent, skip to Step 4.5.

   The Step 4.3 writer (`closeout_session.py`) has already routed each flag. It refuses a repeated Flag # and writes nothing. Renumber the later-written row to the highest id plus 1, add a Change Log row, mirror the id in the Summary, and run the writer again.
2. The writer routes each flag to one front door by the destination matrix in `references/read-confirm-act-protocol.md` §1.3. A consumer whose session is scaffolded on disk gets that session's orchestration file. An unscaffolded session gets its sprint plan. A consumer that names a follow-up plan and no id gets the Master Plan. A consumer that resolves to none of these, or to a sprint whose sessions are scaffolded, makes it refuse. Name the session in the Downstream Consumer cell and run it again.

   > [!constraint] "Future sprint" → `Carried-Forward` applies ONLY while the downstream session is unscaffolded
   > The sprint-plan `Carried-Forward Coordination Flags` destination reaches a downstream session ONLY at that session's scaffold time. Once the downstream session already exists on disk, it never re-reads the sprint plan's `Carried-Forward` section at its own start — so a flag dropped there after scaffolding is invisible to it. When the downstream session is already scaffolded, deliver the flag to that session's orchestration file front door instead (keep the sprint-plan entry as the record). The sending side NEVER edits another session's task files: it does not own that decomposition and risks racing a concurrent session. The receiving session routes the flag the last hop into its own task files at its Phase-1 Flag-Reconciliation Preflight (Step 1.1a).

3. The writer uses the Propagated Flag Block format from `references/read-confirm-act-protocol.md` §1.3. It writes one `### From {source-session-id} — recorded {date}` block per source session and adds only the rows that block lacks. It creates a missing section. It refuses an existing block for the session that holds no table, so add that flag by hand.
4. Name every consuming task in the flag's Downstream Consumer cell whenever any is known. The writer copies each into the entry's Consuming Task cell, so the receiving orchestrator routes it at Step 1.1a without re-deriving the consumers. The receiver stamps the entry `✅ ROUTED {date} into {task file}` once routed.
5. Update the Summary file's `Cross-Task Coordination Flags` block (in Context Notes) to fill the `Propagated To` column. Use the destination each `flag N -> {path}` line of the writer's report names.
6. Verify: every Recovery flag row now has a non-empty `Propagated To` entry in the Summary. A flag with no destination is a closeout error — return to step 2 and route it. Also check that every task named in a flag's text appears in that flag's entry.

### Step 4.5: Git Commit

**Gate 1, code review.** Instrument: `/code-review`. If the session produced code changes and `/code-review` has not already been run on all changed files, run `/code-review` before staging. Per `references/session-execution-protocol.md` §7 Git Workflow. Name each file that changes after the review of Step 4.2.1 in its Summary line.

**Gate 2, destructive-diff review.** Instrument: `/code-review ultra`. The user triggers it explicitly and it is billed, so a runner does not launch it on its own. A local `/code-review`, at any effort, does not satisfy this gate.

> [!binding] Destructive-Diff Review Gate
> For every session, record one state per diff: this session's diff, and each upstream diff a consumed flag names. `SATISFIED` or `DEFERRED` applies when the diff adds or widens a destructive disposition (delete / overwrite / migrate / prune / sweep):
> - `SATISFIED`: the user ran `/code-review ultra` on this diff, its findings are fixed, and regression tests were added in the same session. Each fix round's diff was then reviewed again, scoped to its changed write paths, until a round confirmed no data-loss, silent-corruption or false-success finding (destructive-change-requirements.md §10.12). A Change Log row that holds the user's answer to a parked gate, and says that the user ran the review on this diff, also records that run.
> - `DEFERRED (user action required)`: the review has not run. Write why the runner cannot run it in the flag row's Observation and the Summary Notes cell, name the exact command for the user, and route it as below. Only a diff whose first live execution a downstream session owns may defer. Any other diff reaches `SATISFIED` before the commit.
> - `N/A`: the diff adds or widens no destructive disposition.
>
> A green suite + clean lint + passing smoke does NOT satisfy this gate. A state without its evidence is a false report. Definitions, the instrument of each review round and the first-live-execution precondition: destructive-change-requirements.md §10.4.
>
> "Run script verification" and "run code review" are DIFFERENT gates; the second is mandatory when the diff touches destructive dispositions, even when the first is fully green.

Route a DEFERRED state in this order:

1. Add a Recovery `Cross-Task Coordination Flags` row whose Downstream Consumer is the session that owns the first live execution of the destructive path. Find that session from the downstream task steps, as destructive-change-requirements.md §10.4 defines the first live execution. The row's Observation names the changed destructive paths and carries the review brief (destructive-change-requirements.md §10.8).
2. Re-run Step 4.3 item 1 only: `closeout_session.py` as a dry run, then `--apply`, so the writer routes the new flag. A second run adds only the rows a block lacks. In an auto run that closes INCOMPLETE or PARKED, the writer never runs, because it sets the session COMPLETE. Route the flag by hand then, in the format of Step 4.4.
3. Run Step 4.4 items 5 and 6.

Write each diff's state into the Summary's Verification Results row, then stage. Step 3.1 item 4 blocks a live run of an unreviewed destructive path.

**Held work paths.** In an auto run, a parked `session end` gate holds the work paths of its session. While the gate is open or rejected, `{this session's paths}` are the bookkeeping paths only:

- the Recovery file, the Summary, the candidates file and the decision ledger
- the filed items and the regenerated backlog index
- the lesson files, their `Scripts/LL-*/` folders, the regenerated lessons index files and the lessons changelog
- each plan file that received a flag, an answer or a decision, and the requirements copy

A held path never enters a commit or a push of any session, whichever gate of the plan holds it. A held path of another session stays held after the answer, until that session has committed it: see the heading "Held Work Paths" of the auto-run Part.

```bash
git add -- {this session's whole-owned paths}
git diff --name-only -- {this session's paths}              # lists the partly staged paths: empty -> pathspec commit
git commit -m "{type}: {description}" -- {the same paths}   # only the named paths enter the commit
git show --stat HEAD                                         # zero foreign paths: verify, do not assume
git push
```

**A partly staged file.** A path in this session's list can also hold a hunk this session did not write, such as the regenerated plans index row of a peer's plan. Stage only this session's lines, per `references/session-execution-protocol.md` §7.1 Route 2 steps 3 to 5. The `git diff --name-only` line then lists that path. Replace the pathspec commit with a bare `git commit -m "{type}: {description}"`, which commits the index. Never name a partly staged file after `--`: a pathspec commit reads the working file, so it commits the foreign hunk and undoes the stage. Before the bare commit, `git diff --cached --name-only` must list only this session's paths. A foreign path there stops the commit. The runner reports it, because a bare commit would take it too.

**Rules:**
- Stage specific files -- never use `git add .` or `git add -A`
- After the push, record SHA and push state in the Session Commit Pin, before any user gate that follows the commit. A `session end` gate comes before Phase 4: see "Session-end gate"
- `git add` by path alone does not protect the commit. A bare `git commit` commits the whole index, including entries another session staged. `git commit -- {paths}` costs nothing on a clean index and prevents the sweep on a dirty one. A partly staged file is the one exception: see the paragraph "A partly staged file" in this step
- Re-verify any allocated id (lesson or backlog) is still free at write time. A concurrent session can take the next id between this session's read and its write
- Include: task output files, recovery file, orchestration file, summary file, lesson files (if created), their `Scripts/LL-*/` folders, the regenerated lessons index files and the changelog (if a lesson was created), the regenerated plans index, each release review report or skip record and each item it filed (if any), the requirements copy (if changed), the backlog item files closed in Step 4.3 and the regenerated backlog index (if any), the downstream front-door file that the Step 4.5 closeout re-run wrote, each plan file a name correction changed, **any downstream plan files that received propagated coordination flags in Step 4.4**
- In an auto run, also include this attempt's candidates file, `Candidates-{n}.md`, the decision ledger of the plan, `Plan-Decisions/{plan name}.json`, when it lies in this checkout, each plan file, of any session, that received an answer or a decision, and each item file Step 4.2a filed. A refused push stops the run: see `handlers/run-Part-2-AutoRun.md` headings "Filing" and "Stop"
- Commit types: `feat:`, `fix:`, `refactor:`, `docs:`, `chore:`
- Step 4.0's prior-sprint Outputs guard MUST have passed (or carry a recorded Recovery override) before staging — a commit is what makes a silent overwrite of a completed sprint's artifact of record permanent

### Step 4.6: Output Completion

Output a summary to the user:

```
/planwise run -- Complete

Session: {session-id}
Status: COMPLETE
Tasks: {completed}/{total} completed

Summary: Outputs/{Abbrev}-S{XX}-{YY}-Summary.md
Lessons: {N} captured (or "None")
Backlog closed: {item ids closed in Step 4.3, or "none"; items held PLANNING behind a user-action gate are named here}
Plan status: {the Master Plan Status: line that Step 4.3 wrote}
Release review: {the Summary's line; omit when it has none}
Unfinished earlier: {the resolver's labels; omit this line when it printed none}
Destructive-diff review: {one state per diff, e.g. "this diff: N/A; upstream {session} diff: SATISFIED"; DEFERRED (user action required) adds: run {command}, routed to {session}}
```

In an auto run, skip the branch below: print the closing Orchestration file and the filed ids, and end the turn on the marker line, as `handlers/run-Part-2-AutoRun.md` heading "Boundary" directs.

Then branch on the Summary's `**Next run:**` line:

- **A `/planwise:planwise run @{path}` command.** Print `Next session:` and then the command alone in its own fenced block. That block is the last thing printed:
  ```
  /planwise:planwise run @{path}
  ```
- **`none`, or an unscaffolded `{Sprint} {Session}`.** Print no command. The `Plan status:` line states where the plan stands. For an unscaffolded session, add one line naming it and saying it needs scaffolding before it can run.

**(Track B)** Leave the session's task entries `completed`. Do not delete them. The list is per Claude session and ends with it.

---

## Recovery Protocol

### Update Frequency

| Event | Must Update? | What to Update |
|-------|--------------|----------------|
| Task started | YES | Mark IN_PROGRESS, update Current Step |
| Task completed | YES | Mark COMPLETE, add timestamp, add findings |
| Error encountered | YES | Add to Issues section with severity |
| Partial progress | YES | Add to Key Findings what was done |
| **Cross-task coordination flag surfaced** | **YES** | **Add row to `Cross-Task Coordination Flags` section IMMEDIATELY (not at closeout) — see [references/read-confirm-act-protocol.md §1.3](../references/read-confirm-act-protocol.md#13-cross-task-coordination-flags)** |
| Planned stop returned | YES | `GATE_PENDING` Change Log row |
| Commit or push | YES | Session Commit Pin |
| Session complete | YES | Final status, completion timestamp |
| Before any break | YES | Ensure current state is saved |

### Recovery File Minimum Content

The recovery file follows [templates/recovery.md](../templates/recovery.md). Required fields:

- `Last Updated:` -- timestamp
- `Current Step:` -- task number or COMPLETE
- `Session Status:` -- NOT_STARTED / IN_PROGRESS / COMPLETE
- `Orchestrator:` -- the owner's run token and last-write time, rewritten at every Recovery write (Step 3.1 reads it)
- Step Completion Status table with all tasks
- Key Findings section
- Files Modified section
- Change Log

---

## Error Handling

### Severity Levels

| Category | Severity | Description | Action |
|----------|----------|-------------|--------|
| **A** | Blocker | Cannot proceed, integrity at risk | Must fix before continuing |
| **B** | Error | Incorrect behavior, workaround exists | Fix in current session |
| **C** | Warning | Suboptimal but functional | Document, fix in future |
| **D** | Info | Observation, no action needed | Document for reference |

### Self-Correction Pattern

When errors occur:
1. Capture full error output
2. Analyze error type (compilation, test failure, runtime)
3. Make targeted fix
4. Retry operation
5. If same error 3x -- escalate to user for manual review

---

## Context Recovery

### When Context Compacts Mid-Session

If you lose context mid-session:

1. **READ** recovery file FIRST -- find "Current Step" and last COMPLETE task. A `-` commit pin against a committed tree: fix it first
2. **READ** Outputs/ folder contents -- load completed task results and Key Findings
3. **(Track B) RE-HYDRATE** the task list -- run `TaskList`. If no `[{ABBREV}-` entry exists, a `/clear` started a new list: run Phase 2 Step 2.2's resume-or-re-hydrate branch. If entries exist, the boundary was a compaction: mark each status to match Recovery.
4. **RESUME** from next incomplete task -- mark it IN_PROGRESS immediately
5. **UPDATE** recovery after completing resumed task
6. **RE-ENTER** with `/planwise run <orchestration> --resume` when the session was cleared and the Recovery note reads `Resume State: complete`; the flag skips only the Step 1.1g ownership question and the Step 1.3 approval.

### Agent Escalation

| From | To | When |
|------|-----|------|
| Haiku | Sonnet | Haiku produces poor results or task needs code generation |
| Sonnet | Opus | Architectural decision needed or requirements ambiguous |
| Opus | Sonnet | After decision made, delegate implementation |

> [!antipattern] Agent Misuse
> - Using Opus for file searches (wastes tokens)
> - Using Haiku for code generation (poor quality)
> - Keeping Opus active after decision is made
> - Never escalating stuck Haiku (infinite retry loops)
