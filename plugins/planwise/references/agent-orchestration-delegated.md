---
description: DELEGATED dispatch discipline, Part 1 of 4 — declaration, foundations, and dispatch-prompt construction (§1.1–§1.13) for spawning task-runner subagents; extracted from agent-orchestration.md §11-§12
consult-when: Running a DELEGATED session — the orchestrator protocol for spawning task-runners, from declaration through dispatch-prompt construction, with dispatch mechanics and returns in the Part-2 sibling, cross-cutting prompt discipline in the Part-3 sibling, and delivery channel, liveness and remediation briefs in the Part-4 sibling
---

# DELEGATED Dispatch Discipline — Part 1: Foundations and Dispatch-Prompt Construction

**Purpose:** Operational dispatch protocols for an orchestrator running a DELEGATED session (spawning task-runner subagents). These subsections (§1.1–§1.32) were extracted from [`agent-orchestration.md`](agent-orchestration.md) §11–§12 to keep the core orchestration reference compact on every invocation; they load conditionally when DELEGATED mode is declared.

The discipline spans **four files**, split by topic because the combined text exceeds the Read-tool page cap. Section numbers are continuous and unique across all four. The table below is the one part table of the family. A section keeps its `§1.N` identifier wherever it lands, so an existing `§`-anchor still names exactly one section — only the filename that holds it changes.

| Part | File | Sections | Topic |
|---|---|---|---|
| 1 (this file) | `agent-orchestration-delegated.md` | §1.1–§1.13 | Declaration, foundations, and dispatch-prompt construction |
| 2 | [`agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md`](agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md) | §1.14–§1.22 | Dispatch mechanics and post-return handling |
| 3 | [`agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md`](agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md) | §1.23–§1.28 | Cross-cutting dispatch-prompt and orchestrator discipline |
| 4 | [`agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md`](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) | §1.29–§1.32 | Delivery channel, liveness, shared preconditions and remediation briefs |

This file holds the foundation and everything that shapes a spawn before it goes out. §1.1 Mandatory Triggers, §1.2 Task-File Error Recovery and §1.3 Orchestration Context Boundary establish the ground rules. §1.4–§1.13 then cover dispatch-prompt construction: diagnostics verification, tool-use budget reservation, path-scoped rule injection, the wake-up protocol, the HARD CONSTRAINTS skeleton, fix tier-ranking, forward-looking-verb detection, ceiling disclaimers, the N>25 resume protocol, and the shared-edit-target strategy matrix.

## Table of Contents

- [1.1 Mandatory Triggers](#11-mandatory-triggers)
- [1.2 Task-File Error Recovery](#12-task-file-error-recovery)
- [1.3 Orchestration Context Boundary](#13-orchestration-context-boundary)
- [1.4 Inter-Dispatch Diagnostics Verification](#14-inter-dispatch-diagnostics-verification)
- [1.5 Live-HTTP-Probing Tool-Use Budget Reservation](#15-live-http-probing-tool-use-budget-reservation)
- [1.6 Path-Scoped Rule Injection in Spawn Prompts](#16-path-scoped-rule-injection-in-spawn-prompts)
- [1.7 Idle-Mid-Step Wake-Up via SendMessage](#17-idle-mid-step-wake-up-via-sendmessage)
- [1.8 HARD CONSTRAINTS Spawn-Prompt Skeleton + SCOPE BOUNDARY Clause](#18-hard-constraints-spawn-prompt-skeleton--scope-boundary-clause)
- [1.9 Tier-Rank Fixes by Invasiveness](#19-tier-rank-fixes-by-invasiveness)
- [1.10 Forward-Looking-Verb Detection + SendMessage Resume Protocol](#110-forward-looking-verb-detection--sendmessage-resume-protocol)
- [1.11 Operational-Ceiling Disclaimers in Spawn Prompts](#111-operational-ceiling-disclaimers-in-spawn-prompts)
- [1.12 N>25 Edit-Task and Turn-Cap Resume Protocol with Tool-Use Budget Estimation](#112-n25-edit-task-and-turn-cap-resume-protocol-with-tool-use-budget-estimation)
- [1.13 Shared-Edit-Target Strategy Matrix](#113-shared-edit-target-strategy-matrix)

**Continued in Part 2** (§1.14–§1.22) and **Part 3** (§1.23–§1.32) — see the pointer table above.

---

## 1.1 Mandatory Triggers

DELEGATED mode is REQUIRED when any of the four mandatory triggers is present in a session. The triggers — 2 or more Opus tasks, participation in a META Discovery phase, any single task estimating >50K token context load, or output-chaining between sequential tasks — are normatively defined at [`session-plan-requirements.md`](session-plan-requirements.md) § Execution Strategy (Set by Planner); this section cites that list rather than restating it. The same section defines main-session tasks, which run in the orchestrator and do not count toward the triggers that count, size or chain tasks.

**The Master Plan's Execution Strategy section MUST name the trigger that fired for every DELEGATED session, and `/planwise review` MUST surface as a BLOCKING finding any DELEGATED declaration without a named trigger.**

Declaring DELEGATED is a PLANNING decision (made in the Orchestration file), not an execution-time inference. "Consistency" across a multi-session plan is not a trigger: every DELEGATED session must name one of the four mandatory triggers above. In one plan, all 8 sessions declared DELEGATED "for consistency", and only Sprint 01 met a trigger (95K Opus task + output-chaining). Sprints 02-08 each had a single 23-41K task within the 100K DIRECT budget, so ~378K of subagent-spawn overhead bought nothing. Sprint 01 declares DELEGATED (#1 + #4), and Sprints 02-08 declare DIRECT.

`scripts/lint_plan_strategy.py` checks an Orchestration file against this rule. Its `[§1.1 strategy]` finding names a fired trigger under DIRECT, a DELEGATED declaration that names no trigger, or a bad `**Runs In:**` line.

> [!constraint] DELEGATED Declaration — Planning Time Only
> WRONG — orchestrator infers DELEGATED at runtime after reading context, or the plan declares it "for consistency" with no trigger:
> ```
> # Orchestration file: Execution Strategy: DIRECT
> # (then orchestrator discovers tasks are too large and pivots at runtime)
> ```
> CORRECT — planner declares DELEGATED trigger in Orchestration before execution:
> ```
> ## Execution Strategy
> Mode: DELEGATED
> Trigger: Task 03 estimates >50K context load (output-chaining to Task 04)
> ```

### Reviewer Check 010 — Task DELEGATED Mandatory Triggers Honored

- **Severity / Role / Type:** BLOCKER | Task Reviewer | NEW
- **What:** When task meets DELEGATED trigger (2+ Opus tasks per session, META Discovery phase, single task >50K context, output-chaining), parent Orchestration MUST declare Execution Strategy = DELEGATED. Count only tasks without a valid `**Runs In:** main session` line. No marker removes the META Discovery trigger.
- **Detection:** Grep Orchestration `^(\*\*Mode:\*\*|Execution Strategy:)\s*(DIRECT|DELEGATED)\b`; count Opus tasks and check largest task tokens, skipping each task with a valid `**Runs In:** main session` line. ≥2 Opus AND DIRECT → BLOCKER. Any task >50K AND DIRECT → BLOCKER. Read the step each marker cites. A step that a dispatched task-runner could run → BLOCKER: remove the line, then count the task.
- **Finding template:**
```
[BLOCKER] DELEGATED mandatory trigger violated
File: {Orchestration file path} | Location: Execution Strategy section
Issue: {count} Opus tasks / {max_tokens}K largest, but strategy = DIRECT
Fix: Set Execution Strategy = DELEGATED per references/agent-orchestration-delegated.md §1.1 | Confidence: HIGH
```

## 1.2 Task-File Error Recovery

When a DELEGATED subagent fails or produces incomplete output, the orchestrator applies this recovery shape:

1. Read the subagent's partial output (from its output file or Recovery file)
2. Assess whether partial output is usable as-is or requires retry
3. If retry needed: spawn a new subagent with explicit "resume from step N" instructions
4. Cap retries at 3 attempts per task; after 3 failures mark task BLOCKED in Recovery

> [!constraint] Retry Cap — DELEGATED Task Failure
> WRONG — orchestrator retries indefinitely, consuming budget:
> ```
> (Task fails) → retry → (fails again) → retry → (fails again) → retry...
> ```
> CORRECT — retry cap of 3; after 3 mark BLOCKED and report:
> ```
> Attempt 1: FAILED (output file missing)
> Attempt 2: FAILED (partial output, <50% coverage)
> Attempt 3: FAILED (subagent stopped mid-execution)
> → Mark task BLOCKED in Recovery; report to orchestrator
> ```

### The HALT Cluster Is an Upstream-Scope Signal

The retry cap and BLOCKED contract above stop a runner from cascading a fix it is not authorized to make. The HALTs they produce are also **data about the task that ran before this one.**

When a batch of work classified as *mechanical* produces **3 or more HALTs of the same failure mode**, across one batch or consecutive batches, the orchestrator MUST stop treating them as individual exceptions and surface the cluster to the user:

```
{N} of {M} items in this family HALTed with the same upstream-incomplete pattern.
This is a scope measurement of {upstream-task}, not a batch failure.
Recommend a follow-up item scoped to the HALT inventory rather than re-opening {upstream-task}.
```

Three rules follow:

1. **Do not tactical-fix between batches.** Mid-session normalization is the cascade-fix anti-pattern wearing a different hat — *"I'll just patch this one caller before the next batch."* It bypasses whatever architectural review the upstream task performed (was that task's decision the same for this item?) and bleeds upstream scope into a batch that was never scoped for it. The cluster is an **upstream-scope signal, not a patch-through**: each HALT stays HALTed until the follow-up executes.
2. **Size the follow-up from the HALT inventory verbatim — do not re-derive it.** The HALTs collectively *define* the follow-up's scope; the cluster's existence proves the cluster. Each HALTed item's specific non-canonical form becomes one row in the follow-up's brief. Re-opening the upstream task to "find more" re-runs the criterion that already missed them.
3. **The count is the signal even when every individual HALT was handled correctly.** In the measured case the contract held on all six batches and no fix cascaded — and the cluster still revealed that the upstream task had covered 7 of 16. A clean batch is not evidence of complete upstream scope.

#### Reviewer Check 011 — Task-File Error Recovery Semantics Declared

- **Severity / Role / Type:** BLOCKER | Task Reviewer | NEW
- **What:** Task files in DELEGATED mode MUST declare error-recovery behavior in Notes for Agent (partial-failure handling, max retries, fallback).
- **Detection:** Open each DELEGATED task; grep `(?i)error\s+recovery|partial\s+failure|max\s+retries` in Notes for Agent. Absent → BLOCKER.
- **Finding template:**
```
[BLOCKER] Task-file error recovery semantics missing
File: {task file path} | Location: Notes for Agent
Issue: DELEGATED-mode task lacks error-recovery declaration
Fix: Add error-recovery block per references/agent-orchestration-delegated.md §1.2 | Confidence: HIGH
```

## 1.3 Orchestration Context Boundary

When Execution Strategy is DELEGATED:
- Orchestration's Required Context MUST list ONLY plan files (Orchestration.md, Recovery.md, task files)
- Heavy context files (reference docs, codebase modules, large output files) MUST appear ONLY in individual task file Required Context sections
- The orchestrator reads plan files only; subagents read their full task-specific context with fresh ~100K budget
- The orchestrator also reads the Required Context of a main-session task (§1.1) when it runs that task itself

`scripts/lint_plan_strategy.py` reports a breach of this boundary as `[§1.3 context-boundary]`: a DELEGATED Orchestration whose Required Context names a file other than the Orchestration, Recovery, Sprint Plan, Master Plan or the session's task files.

> [!constraint] DELEGATED Context Boundary
> WRONG — Orchestration Required Context loads heavy files (orchestrator context fills before dispatching):
> ```
> ## Required Context
> | 1 | references/agent-orchestration.md | ~440 | ~6K | Rule reference |
> | 2 | src/models/schema.sql | ~1200 | ~15K | Schema for tasks |
> | 3 | Outputs/research-part-1.md | ~480 | ~6K | Research for tasks |
> ```
> CORRECT — Orchestration Required Context contains only plan files; heavy context in task files:
> ```
> ## Required Context
> | 1 | {Abbrev}-S{XX}-{YY}-Orchestration.md | ~80 | ~1K | Task list |
> | 2 | {Abbrev}-S{XX}-{YY}-Recovery.md | ~40 | ~0.5K | Progress state |
>
> (Task 03 Required Context loads schema.sql + research-part-1.md in its own section)
> ```

### Reviewer Check 012 — Orchestration Context Boundary Callout Present

- **Severity / Role / Type:** BLOCKER | Task Reviewer | NEW
- **What:** DELEGATED Orchestration MUST contain `> [!constraint] Context Boundary` callout naming which files appear in Orchestration vs Task file Required Context.
- **Detection:** Grep Orchestration `> \[!constraint\][^\n]*Context Boundary` (multiline). DELEGATED AND callout absent → BLOCKER.
- **Finding template:**
```
[BLOCKER] Orchestration Context Boundary callout missing
File: {Orchestration file path} | Location: Execution Strategy section
Issue: DELEGATED mode requires Context Boundary callout
Fix: Add > [!constraint] Context Boundary per references/agent-orchestration-delegated.md §1.3 | Confidence: HIGH
```

### Reviewer Check 023 — Task DELEGATED Context Boundary Leak

- **Severity / Role / Type:** BLOCKER | Task Reviewer | NEW
- **What:** In DELEGATED mode, Orchestration Required Context MUST contain ONLY plan files. Heavy context (sources, EIs, references) lives in task file Required Context only.
- **Detection:** Classify each Orchestration Required Context file as plan-file vs heavy-context. Any heavy-context in Orchestration Required Context → BLOCKER.
- **Finding template:**
```
[BLOCKER] DELEGATED Orchestration Required Context boundary leak
File: {Orchestration file path} | Location: Required Context table
Issue: Heavy-context file "{file_path}" present in Orchestration; belongs in task file
Fix: Move per references/agent-orchestration-delegated.md §1.3 | Confidence: HIGH
```

## 1.4 Inter-Dispatch Diagnostics Verification

When DELEGATED dispatches modify shared files (e.g., a shared algorithm module or schema file), the orchestrator MUST independently run the project's primary diagnostic command between dispatches to verify no regression:

- Run `{lint-cmd}` (or equivalent) on the shared file after each dispatch that modifies it. A command that takes no file path, such as a build, runs as written
- Run `{precheck-cmd}` if the shared file is a data-layer contract (schema, config)
- If diagnostics fail: halt subsequent dispatches; surface the failure in Recovery before retrying

**Orchestrator output-size verification:**

Before each dispatch that produces output files, the orchestrator MUST run `python "{plugin_root}/scripts/check_expected_output.py" --task {task file} --output {every output file} --snapshot`, which saves each output's lines. For a folder, name the files it held before the first dispatch, also on a re-dispatch: a file that the first runner made would count as old. When that leaves no file to name, take no snapshot. Exit 2 here saved nothing: correct the command and run it again before the dispatch. After the dispatch the orchestrator MUST run the same command without the flag, and add each file the task created in a folder. That compare counts the whole of a new file and the new lines of an edited one. The script sums the Outputs' measured tokens. It compares the sum with the `~N.NK (output)` addend of the task file's `**Context subtotal:**` line at the 20 % threshold. It also prints each file's Read-gate level. Exit 1 means a deviation above 20 %, a signal to review before the next dispatch. Exit 2 means the script compared nothing: the task file declares no figure, an output is missing or a folder, `HEAD` already holds one that the snapshot does not name, or git cannot say whether it does. A whole edited file does not show what the task wrote. On exit 2, record that no figure was compared. Where the script printed no file lines, run `measure_files.py` on the output files. Leave out a file the task deleted. With no snapshot, the script treats a file `HEAD` does not hold as new. When an output file existed before the task ran and no snapshot names it, record that no figure was compared, whatever the exit code.

**Foreign-dirt classification:**

After each dispatch, the orchestrator runs `git -C <repo> status --porcelain` and subtracts the runner's declared `OUTPUT_FILES`. It classifies every remaining path:

- **The remainder intersects the plan's write-set:** HALT. Surface the path before the next dispatch.
- **The remainder is disjoint:** add a Recovery Issues row. Write path-scoped anchors into the downstream task files, with the measured numbers inline.

Later spawn prompts say that an import error from a foreign module mid-edit is retried, not fixed. `references/harness-instrument-integrity.md` §3 explains why attribution outranks count. `handlers/run.md` Step 1.1b is the session-start counterpart.

> [!constraint] Inter-Dispatch Diagnostic Check
> WRONG — orchestrator dispatches all tasks in sequence without diagnostics between:
> ```
> Dispatch Task 01 → (completes) → Dispatch Task 02 → (completes) → Dispatch Task 03
> (no diagnostic check; regression from Task 01 propagates silently to Task 03)
> ```
> CORRECT — orchestrator runs diagnostics on shared files between dispatches:
> ```
> Dispatch Task 01 → run {lint-cmd} {src/module/file.ext} → CLEAN → Dispatch Task 02
> Dispatch Task 02 → run {lint-cmd} {src/module/file.ext} → 2 errors → HALT → fix before Task 03
> ```

## 1.5 Live-HTTP-Probing Tool-Use Budget Reservation

When a DELEGATED subagent performs live HTTP probing (WebFetch/WebSearch calls in a loop), the orchestrator MUST reserve tool-use budget for this activity:

- Cap: 30 WebFetch/WebSearch calls per dispatch (not per session)
- Recovery point: archive fetched bodies to disk (output file) after each successful fetch; if dispatch fails mid-probe, the archive allows resuming without re-fetching
- Spawn prompt MUST declare the probe ceiling explicitly: "Your WebFetch budget for this dispatch is 30 calls."

> [!practice] HTTP Probe Budget Declaration
> Include in every dispatch prompt that involves HTTP probing:
> ```
> **Tool-Use Budget:** Maximum 30 WebFetch/WebSearch calls in this dispatch.
> Archive each successful fetch response to `Outputs/{Abbrev}-{task-id}-Probe-Archive.md`
> before proceeding to the next URL. If you hit the budget ceiling, stop and report
> what was fetched and what remains.
> ```

## 1.6 Path-Scoped Rule Injection in Spawn Prompts

Path-specific rules (rules with `paths:` frontmatter patterns) do NOT automatically load for spawned subagents — spawned contexts start with zero file activity and inherit no path triggers from the parent. When a DELEGATED task requires path-specific rules, the orchestrator MUST inject those rule contents explicitly into the spawn prompt.

A spawn prompt that says "the relevant rules will load automatically" leaves the runner without them. The orchestrator injects the path-rule content or file reference explicitly:

```
Agent(
  subagent_type: "general-purpose",
  prompt: "Execute {Abbrev}-S01-02-01-Haiku-ScanModels.md.
  IMPORTANT: The following path-scoped rule applies to {src/module/file.ext} files:
  [paste rule content or file reference here]"
)
```

**The same injection discipline governs any shared pin, not only rules.** A baseline SHA — or any equivalent value every task in the session must agree on — is injected by the orchestrator as a **literal** into every task file and every spawn prompt. Instructing a runner to read it back from a shared file (Recovery, the Orchestration file, a scratch note) costs a read the §1.3 context boundary exists to avoid, and breaks outright under parallel dispatch, where that shared file is being written by a sibling runner at the moment the reader opens it. A pin the runner had to fetch is a pin that can arrive empty — and a gate pinned to an empty variable degrades **silently** rather than failing, so nothing downstream announces the loss. See [`measurement-discipline.md`](measurement-discipline.md) §8.7 sub-rule E for the liveness proof that makes such a pin falsifiable.

The baseline SHA is defined in [`gate-diff-baseline-pinning.md`](gate-diff-baseline-pinning.md) §8.1. Its Recovery Key Findings record is the orchestrator's injection source and never a runner input. The orchestrator carries the value in the `Base commit:` line of the Spawn-Prompt Skeleton in `templates/orchestration.md`.

> [!constraint] Inject the Literal, Do Not Indirect Through a File
> WRONG — the spawn prompt names where the value lives, making every runner fetch it:
> ```
> prompt: "Execute {task file}. Pin every diff gate to the baseline SHA recorded in {Recovery file}."
> ```
> CORRECT — the orchestrator resolves it once and injects the resolved value:
> ```
> prompt: "Execute {task file}. Pin every diff gate to BASE={resolved SHA literal}.
>   Do NOT read this value from any other file — it is authoritative as given here."
> ```

### 1.6.1 Carry Every Pinned Block a Step Names

> [!constraint] Carry Every Pinned Block a Step Names, Unless the Runner May Read Its File
> HARD CONSTRAINT 2 bars a runner from reading a file outside its Required Context. A step or a Notes line may name a block that lives in such a file. Examples are a sweep pattern, a census command and a fixture block. The runner cannot open the block. It guesses the content and reports a result built on the guess.
>
> Close the gap in one of two ways. Add the block's file to the task's Required Context. Or paste the block verbatim into the spawn prompt, on the `Pinned blocks:` line of the Spawn-Prompt Skeleton in `templates/orchestration.md`.
>
> WRONG — the step names a block, and the prompt supplies neither the block nor its file:
> ```
> Step 3: Run the census sweep pattern from the Orchestration's pinned block.
> prompt: "Execute {task file}."
> # the Orchestration is not in Required Context, and the pattern is not in the prompt
> # runner returns: "I could not read the pattern, so I assumed one"
> ```
> CORRECT — the orchestrator pastes the block, and says the pasted copy is authoritative:
> ```
> prompt: "Execute {task file}.
>   Pinned blocks: census sweep pattern =
>     {census-sweep pattern, verbatim}
>   Do NOT read this block from any other file — it is authoritative as given here."
> ```
>
> Before each dispatch, search the task's steps and Notes for the phrases "the ... block", "the ... pattern" and "copied verbatim". Confirm that each hit has its file in Required Context or its block in the prompt. A runner that reports "I could not read X, so I assumed Y" has met a prompt gap. Check its output against the real X before you accept it.

## 1.7 Idle-Mid-Step Wake-Up via SendMessage

Named runners go idle after every turn. This is NORMAL — idle does not mean stopped. When a named runner is idle mid-step (has more work to do but has not been prompted for the next step), the orchestrator sends a wake-up message:

```
SendMessage(
  type: "message",
  to: "{runner-name}",
  message: "Continue from where you stopped. Your remaining work: {bullet list of remaining items from task file}.",
  summary: "Wake-up: continue task execution"
)
```

> [!pitfall] Idle Named Runner Mid-Task
> **Problem:** A named runner completes step N and goes idle, waiting for acknowledgment before proceeding to step N+1. Lead session treats idle as "done" and marks task complete.
> **Solution:** After receiving partial results from a named runner, check whether the task file has more steps. If yes, send a continuation message. Only treat idle as "done" when the task file's final step is confirmed complete.

### 1.7.1 An Idle Notification Does Not Close the Ownership Window

The paragraphs above tell a reader not to conclude that an idle agent has stopped. This one tells the orchestrator what it may not do while that ambiguity stands: **write**.

[Part 3](agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md) §1.26 makes every file in a task's `Output:` line the runner's own from the moment of dispatch until the runner reports and the orchestrator accepts. An idle notification is neither of those. It is a signal about the runner's *turn*, not about its *work*, so the ownership window is still open when one arrives.

> [!constraint] Do Not Write on an Idle Notification That Carries No Completion Report
> WRONG — the orchestrator reads idle as "finished but did not report", finds the bookkeeping stale against disk, and writes the reconciliation itself:
> ```
> runner (mid-edit) → writing {shared bookkeeping file}
> orchestrator      → idle notification → writes {shared bookkeeping file}
> # Two "file modified since read" conflicts, both raised on the RUNNER's side.
> # The orchestrator sees no error at all. Both sets of edits land.
> ```
> CORRECT — resolve the ambiguity read-only, then act:
> ```
> orchestrator → Read {deliverable}                    # read-only evidence check
> orchestrator → SendMessage(runner, "{wake-up}")      # or ask whether it is done
> orchestrator → write only once the runner has reported or demonstrably terminated
> ```
> The actor whose whole job is preventing concurrent-writer races becomes the second concurrent writer. The failure is silent on the writing side: nothing errors for the orchestrator, and the only evidence is the conflict the *runner* sees.

**The resolution ladder.** On an idle notification carrying no structured completion report:

1. **Check on-disk deliverable evidence, read-only.** Did the work land?
2. **Work absent** — this is idle-mid-step. Send the wake-up above, enumerating only the remaining work and fencing off what is already done. Do not write, and do not re-dispatch.
3. **Work present but bookkeeping stale** — ask the agent whether it is done before reconciling. Do not assume it abandoned the write.
4. **Reconcile unilaterally only** once the agent has reported or demonstrably terminated.

**Signal strength.** A `completed` status, an idle notification, and a clean-looking final message are all **weak** signals. The strong signal is deliverable evidence on disk. This is [Part 2](agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md) §1.17.4's acceptance gate applied one step earlier — to whether the agent is *done*, not to whether it *succeeded*. Sustained silence with no idle signal at all is a different question again, and [Part 4](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) §1.30 answers that one: establish death before dispatching a replacement.

> [!practice] Record the observation; attribute a cause only when you can support it
> When writing up *why* something went wrong, separate what you **observed** from what you **inferred**. "{Bookkeeping file} was stale at {timestamp}" is an observation. "The runner stalled" is an inference, and a runner that was raced looks the same. An unverified causal claim written into a permanent audit trail is corrected only if the other actor happens to push back, so write the observation and leave the cause unstated until it is established.

### 1.7.2 A Reply Can Land After the Runner Returns

A message sent to a runner is read at the runner's next tool round. A runner that has already returned never reads it in that turn. The reply can also land after a resume has started a new turn. So a reply to a question, or a wake-up, is not a reliable channel.

The runner therefore asks in its return, never by `SendMessage`. It finishes every item that does not depend on the answer, returns PARTIAL, and puts one `QUESTION:` line in ISSUES (HARD CONSTRAINT 4 of the skeleton in `templates/orchestration.md`). The orchestrator answers by resuming the SAME runner. Every resume is self-contained and idempotent:

- Restate the decision in full. The resumed runner may not hold the earlier reply.
- State the target count, such as the number of rows or files the finished work holds.
- Say "if already applied, ignore this", so a second delivery changes nothing.
- List the remaining work only, and fence off what is already done.

Any measurement taken before the runner's final report is void. The runner may still be writing, so the orchestrator measures the landed state after the report.

An idle `result` that predates a resume is an earlier turn's report. It does not describe the work in flight. Read the file it names and the modification times of the write area. Act on the disk only. Never interrupt a runner in the middle of a paid step.

> [!constraint] Answer a Held Question by Resuming, and Restate Everything
> WRONG — reply with a bare "yes, use B", and treat the idle notice that follows as the finished work:
> ```
> runner       → returns PARTIAL, QUESTION: A or B for row 7?
> orchestrator → SendMessage(runner, "Use B.")      # lands at a later tool round, or never
> runner       → idle notice carrying the earlier turn's report → orchestrator accepts it
> ```
> CORRECT — resume the same runner with a self-contained message, then read the disk:
> ```
> orchestrator → resume(runner, "Decision: row 7 uses B, because {reason}. Target: 12 rows
>                 in {file}. If already applied, ignore this. Remaining: rows 7, 9, 10 only.")
> orchestrator → on the final report, Read {file} and the write-area modification times
> ```

## 1.8 HARD CONSTRAINTS Spawn-Prompt Skeleton + SCOPE BOUNDARY Clause

Every DELEGATED spawn prompt carries the `## HARD CONSTRAINTS` and `## SCOPE BOUNDARY` blocks of the `## Spawn-Prompt Skeleton` in `templates/orchestration.md`. That skeleton is the one canonical copy, and this section restates none of its items.

A runner that returns a `QUESTION:` line holds one item, not the whole task. The orchestrator answers by resuming the SAME runner, as §1.7.2 describes, and never starts a replacement for the held item.

Check each prohibition and each narrowed write permission against every step of the brief before dispatch. See `dispatch-brief-neutrality.md` for the enumeration rule ("A Prohibition Claims That No Step Needs the Prohibited Thing") and the both-branches rule ("A Scope Boundary That Narrows a Write Permission Names Every Branch of the Task's Own Decision Rule").

The spawn prompt owns the scratch namespace. Every runner in a session writes to the one scratch folder, so disjoint Output paths do not make scratch paths disjoint. Two parallel runners that each write one generic scratch name collide, and one can read back the other's rows. Give each prompt a `Scratch prefix:` header line, set to the task id. The runner starts every scratch file name with that prefix and never reads a scratch file it did not write in this run. A prefix taken from the task id is immutable state, so the exemption in `parallel-layer-shared-objects.md` section 1 applies and the layer needs no serialization.

> [!constraint] Scratch Prefix Presence
> WRONG — two parallel runners write one generic scratch name, and the second reads back the first runner's rows:
> ```
> runner A (task S01-01-01): writes {scratch}/rows.txt, then reads {scratch}/rows.txt
> runner B (task S01-01-02): writes {scratch}/rows.txt, then reads {scratch}/rows.txt
> # each read can return the other runner's rows, and the result changes with timing
> ```
> CORRECT — each spawn prompt names a per-task prefix, and each runner reads only what it wrote:
> ```
> Scratch prefix:   S01-01-01-      (runner A: writes and reads {scratch}/S01-01-01-rows.txt)
> Scratch prefix:   S01-01-02-      (runner B: writes and reads {scratch}/S01-01-02-rows.txt)
> ```

### 1.8.1 HARD CONSTRAINTS Presence

> [!constraint] HARD CONSTRAINTS Presence
> WRONG — spawn prompt omits HARD CONSTRAINTS; subagent reads adjacent files and expands scope:
> ```
> "Execute task file {Abbrev}-S02-01-03-Sonnet-GenEntities.md. Good luck!"
> ```
> CORRECT — spawn prompt includes HARD CONSTRAINTS and SCOPE BOUNDARY:
> ```
> "Execute task file {Abbrev}-S02-01-03-Sonnet-GenEntities.md.
>
> ## HARD CONSTRAINTS (non-negotiable)
> 1. Modify ONLY the files named on this task's Output line...
> [full HARD CONSTRAINTS + SCOPE BOUNDARY block]"
> ```

### 1.8.2 A Read Boundary Is Not a Capability List — Name the Route to Every Declared Output

A Required Context table lists files to read. Nothing in a typical dispatch lists commands the runner may run. The runner reads a Context Boundary as a read restriction and then takes it as a description of its capabilities. Those are different things. The inference table shows where the reading goes wrong:

| The boundary says | The runner infers | Correct? |
|---|---|---|
| "read these files" | these are my inputs | yes |
| "do not read X" | X's content is unavailable to me | yes |
| *(silence about scripts)* | **no other route to that data exists** | **no** |

> [!constraint] A declared output with no source among the readable files needs a named route
> WRONG — the boundary lists readable files, and an output field has no source among them:
> ```
> Required Context: adjudicated verdicts | {Abbrev} master plan | this task file
> Do NOT read any backlog item file or the backlog index.
> Expected Output: ... | Combined Score | ...        ← no listed input carries a score
> ```
> CORRECT — the derivation route sits beside the read restriction:
> ```
> Required Context: adjudicated verdicts | {Abbrev} master plan | this task file
> Do NOT read any backlog item file or the backlog index.
> PERMITTED COMMANDS (do not breach the boundary — compute and print, write nothing):
>   python -B {plugin_root}/scripts/score_backlog.py --dry-run --config {planwise_root}/config.yaml
>     → emits `ID nnn | NN pts | High/Medium/Low | title` for every open item
> Expected Output: ... | Combined Score = sum of member scores, shown as `sum (n items)` | ...
> ```

1. **Walk the Expected Output field by field.** Point at the Required Context row that supplies each field. A field with no row is underivable, so fix the task. Or a tool the runner was not told about reaches it, so name the tool.
2. **Add a Permitted Commands line beside the Context Boundary** when a derivation needs one. Give the full invocation and the reason it does not breach the boundary.
3. **Treat "the runner says X is underivable" as a claim about the dispatch, not the runner.** Look for a sanctioned script before accepting the limit or relaxing the boundary. Relaxing the boundary is the expensive wrong fix. A 90K-token index read would have cost the window the boundary protects, to get a value a script prints for free.
4. **A runner that refuses to fabricate a value and reports the gap behaves correctly.** The missing route is the error, not the `n/a`.

Good boundary compliance selects for this failure. A runner that stays inside its declared inputs concludes "no other route exists" every time. The failure will not appear in the runners you trust least.

### 1.8.3 The Dispatch Author's Silence Audit

> [!practice] Before dispatching, ask what a compliant runner concludes from what the prompt does not say
> Three conclusions have caused failures. Each repair states the positive fact and does not trust the inference.
> - **No route exists to a declared output.** Name the route, as §1.8.2 requires.
> - **A brief's step still stands when a contract overrides it.** Name the superseded step, as the §1.13 subsection "Name the Task-File Step the Parallel Contract Supersedes" requires.
> - **A quiet runner is a dead runner.** This one is the orchestrator's own error. Establish death from the runner's transcript before dispatching a replacement, as [`agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md`](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) §1.30 requires.

## 1.9 Tier-Rank Fixes by Invasiveness

When a DELEGATED task produces results requiring fixes, rank the fixes by invasiveness before dispatching a follow-up:

| Tier | Fix Type | Invasiveness | Dispatch Approach |
|------|----------|--------------|-------------------|
| Tier 1 | Comment / doc update | Low | Inline in continuation message |
| Tier 2 | Single-file logic fix | Medium | New targeted dispatch |
| Tier 3 | Multi-file refactor | High | New session with full context |

Start with Tier 1 fixes before escalating; do not over-dispatch high-invasiveness fixes when lower-tier corrections suffice.

When the follow-up is a remediation brief, derive its write set from where each fix lands, not from what each file is for. See [Part 4](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) §1.32 ("Derive a Remediation Brief's Write Set From Where Each Fix Lands").

## 1.10 Forward-Looking-Verb Detection + SendMessage Resume Protocol

When reviewing a dispatch's output, scan for forward-looking verbs in the last paragraph ("will", "next I will", "the following step will", "planned"). These signal the subagent stopped mid-task and intends to continue but has gone idle.

**Resume protocol:**
```
SendMessage(
  type: "message",
  recipient: "{task-runner}",
  content: "You said you would {forward-looking action}. Please continue now. Resume from your last completed step.",
  summary: "Resume: forward-looking task continuation"
)
```

> [!pitfall] Forward-Looking-Verb Tail
> **Problem:** Subagent ends its turn with "I will next write the schema pin" but goes idle. Orchestrator reads output and marks task complete without checking for completion.
> **Solution:** Grep the last 3 paragraphs of every dispatch output for `\b(will|next I will|the following step will|planned to)\b`. If found, send a resume message rather than marking COMPLETE.

## 1.11 Operational-Ceiling Disclaimers in Spawn Prompts

Spawn prompts for tasks approaching operational ceilings (>25 file edits, >30 HTTP probes, >100K expected context, an estimated task size above about 80K tokens, or more than about eight verification commands) MUST include an operational ceiling disclaimer. The harness caps a runner by turns, so the notice names the turn limit and the turn-economy rules. Its one home is `## Operational Ceiling Notice` in the Spawn-Prompt Skeleton of [`templates/orchestration.md`](../templates/orchestration.md), and no other file copies the block.

The block costs about 80 tokens per dispatch. The 80K-token and eight-command thresholds come from two sessions. They are observations, not fitted limits.

**Every DELEGATED dispatch carries the write-by line.** `handlers/run.md` adds it on top of the filled skeleton, whether or not a threshold trips and whatever the skeleton's age. The runner cannot see the turn cap, so the line names the tool call by which its files must be on disk. In one measured case, a task estimated at 37 tool calls widened to about 45. Its runner stopped at the 50-turn limit after 72 tool uses, with no output file. Five later tasks of 42 to 54 tool uses were told to write before their 45th tool call, and each finished in one round. `{W}` in the line is by default the `80 percent` figure that `scripts/turn_estimate.py` prints, the line §1.12 splits at.

A turn-economy notice invites a runner to save turns, and a runner may save one by replacing a pinned gate with its own script. When a status block says a gate was "folded", "combined" or "checked with one pass", it reports a gate that did not run as pinned. Re-run the pinned command before acceptance.

## 1.12 N>25 Edit-Task and Turn-Cap Resume Protocol with Tool-Use Budget Estimation

When a task requires >25 file edits, an estimated task size above about 80K tokens, or more than about eight verification commands, and cannot be split further, use the N>25 Edit-Task Resume Protocol. The edit count alone under-covers the harness turn cap, because reads, scripts and verification runs spend turns too:

1. Estimate tool-use budget with `python -B "{plugin_root}/scripts/turn_estimate.py" {task file}`, not by hand. The formula is `({N} edits × 2 tool calls/edit) + {M} reads + {V} verification commands + {K} overhead = {total} tool calls`. The script takes `{N}` from the task's distinct Output paths, `{M}` from its Required Context rows and `{V}` from its Verification Commands. It takes `{K}` from the extra calls on the `**Turn estimate:**` line, so put further edits to one file there. It prints the total, the per-dispatch figure, and OK or OVER against 80 percent of the task-runner's turn limit
2. Declare the script's total and per-dispatch figures in the spawn prompt under Operational Ceiling Notice, on its turn-ceiling line
3. After dispatch, if subagent reports incomplete: spawn continuation dispatch with "Resume from file {N+1}" instruction
4. Cap continuation dispatches at 3; if still incomplete after 3 dispatches, escalate to orchestrator for redesign

> [!practice] Tool-Use Budget Estimation for Edit-Heavy Tasks
> Before dispatching any DELEGATED task, run the step 1 script on its task file. When it prints OVER, split the task at a natural seam (`session-context-budget.md` § Task Sizing Categories), or plan the dispatches on the `**Turn estimate:**` line. Example: 30 edits = 60 edit calls + 20 reads + 6 verification commands + 10 overhead = 96 tool calls — review against the turn limit before dispatching.

## 1.13 Shared-Edit-Target Strategy Matrix

When N DELEGATED dispatches in a single session must write the same target (a shared content file, or the shared Recovery file all task-runners update), three strategies are available. Choose by the count of concurrent dispatches sharing the target; **Option C (orchestrator-reconciled delta) is the preferred default** because it remains safe at every band and aligns with the recorded parallel-task-runner Recovery practice.

| Concurrent dispatches sharing the target | Strategy | Mechanism |
|------------------------------------------|----------|-----------|
| ≤ 4 | **Option A — Parallelism cap at 4** | Allow up to 4 parallel dispatches on the same target. Empirically, 4-way parallelism converges when edits are to disjoint regions. Beyond 4, escalate to Option B or C. |
| 5 – 6 | **Option B — Recovery / target shards** | Each dispatch writes to its own per-dispatch shard (e.g., `…-Recovery-shard-{N}.md` or a per-dispatch output file). Orchestrator merges shards after all dispatches return. Avoids last-write-wins clobbering at the cost of a merge step. |
| 7 + | **Option C — Orchestrator-reconciled delta (PREFERRED)** | Each dispatch returns its changes as a status block / delta in its final message instead of writing the shared target directly. The orchestrator applies the deltas centrally — single writer, no clobbering, fully auditable. Also valid (and recommended) at lower bands. |

> [!decide] Choose a Shared-Edit-Target Strategy
> | Situation | Strategy |
> |-----------|----------|
> | N ≤ 4 dispatches editing disjoint regions of a content file | Option A — cap at 4 parallel dispatches |
> | 5–6 dispatches sharing a Recovery or content file | Option B — per-dispatch shards, orchestrator merges |
> | 7+ dispatches sharing any target, **or** when in doubt | Option C — dispatches return deltas, orchestrator reconciles centrally |

**A layer annotated "disjoint" must carry the computed evidence.** The matrix above applies whenever N dispatches share a target — which means something has to decide whether they do. That decision is a set intersection over the layer members' own `**Output:**` lines, and it is shown or it did not happen. A bare annotation (`L2 = {2, 3} (disjoint target files)`) reads identically whether the property holds or not, so it can never fail review. Declare the intersection per layer: `∅` means the parallelism stands and the matrix is inert; a non-empty result means the layer must name one of the three strategies above, or serialize. [`scaffolding-hygiene-Part-2-DerivationAndParallelism.md`](scaffolding-hygiene-Part-2-DerivationAndParallelism.md) §17 owns the scaffold-close computation and its reviewer check; this section owns what to do once the result is non-empty. `scripts/lint_layer_disjointness.py` computes that intersection from each layer member's `**Output:**` line and reports members that share a path as `[§1.13 intersection]`.

**The shared target may be a counter rather than a file.** Disjoint `**Output:**` paths still collide on a next-free allocation; [`parallel-layer-shared-objects.md`](parallel-layer-shared-objects.md) §1 holds the mechanism, the namespaces and the deferral for when pre-resolution is not available. Treat a next-free allocation as a shared target and apply this matrix to it. The cheapest strategy is usually not on the matrix at all: the orchestrator resolves each dispatch's number before dispatch and injects it as a literal, per §1.6.

**A read of a layer-mate's Output is a dependency, not a shared target.** The "Reads from a layer-mate's Output" column of the layer table must be empty for a parallel layer. A non-empty cell means the matrix does not apply. Move the reader to a later layer, or list the layer-mate in `Depends On`. A recorded base is the common case, such as later tasks that take their base commit from Task 01's Output file. Two fixes work. (a) The orchestrator records the shared base before layer 1 and injects it as a literal in each spawn prompt, per the callout "Inject the Literal, Do Not Indirect Through a File" (§1.6) and the `Base commit:` line of the Spawn-Prompt Skeleton in `templates/orchestration.md`. (b) Each task records its own base behind its own clean check. Never take a base from a layer-mate's Output file.

**A report that several dispatches feed takes the main session as its planned writer.** A summary or report file that several dispatches feed names the main session as its writer in the plan. Runners return their rows as text, or as a small Outputs file of their own. The orchestrator applies one Edit and runs the shape gate. This is Option C applied at planning, so no runner is ever the writer. Claude Code may refuse a subagent's Write of a report-shaped file. One runner's Write was refused with "Subagents should return findings as text, not write report files", and another runner's Write was allowed. The cause and scope are not established, so plan for the refusal and do not rely on either outcome.

> [!constraint] Never Run Uncoordinated Parallel Writes to the Same Target
> WRONG — N parallel dispatches write the same shared file with no cap, no shards, no delta reconciliation:
> ```
> Dispatch Task 02 (writes {shared-file}) ─┐
> Dispatch Task 03 (writes {shared-file}) ─┼ parallel, no coordination
> Dispatch Task 04 (writes {shared-file}) ─┘
> # last write wins; earlier dispatches' changes are silently overwritten
> ```
> CORRECT — pick A, B, or C from the matrix above; if uncertain, default to Option C:
> ```
> # Option C example — task-runners return deltas, orchestrator reconciles:
> Dispatch Task 02 → returns "delta: +rows 5-9"   → orchestrator writes
> Dispatch Task 03 → returns "delta: +rows 10-14" → orchestrator writes
> Dispatch Task 04 → returns "delta: +rows 15-19" → orchestrator writes
> ```

### Recovery File in Parallel DELEGATED Dispatch

The §1.13 cap (≤4 parallel for shared targets) addresses **task output files**, not the Recovery file. The Recovery file is a structurally shared edit target for every DELEGATED task-runner in a session — applying the cap to it would wrongly serialize all parallelizable independent tasks.

For Recovery specifically, **Option C is the binding default whenever 3 or more task-runners dispatch in parallel.** Task-runners do NOT touch the Recovery file in this mode; the orchestrator reconciles Recovery centrally after all parallel runners return. This applies regardless of whether each runner's *output* files are disjoint.

> [!constraint] Parallel-Dispatch Recovery Reconciliation
> When dispatching 3+ task-runners in parallel within a single DELEGATED session:
>
> **Task-runner contract (MUST appear in every spawn prompt):**
> ```markdown
> ## PARALLEL DISPATCH — Recovery Handling
> Do NOT read, edit, or write the Recovery file during this task.
> Return your completion as the structured status block defined in the prompt's Status Block section, in your FINAL message.
> The orchestrator reconciles Recovery centrally after all parallel runners return.
>
> ## Status Block delivery (REQUIRED)
> If your harness returns your final message to the orchestrator (a subagent
> hand-back), make the status block that final message and do not also call SendMessage.
> Otherwise deliver it by calling the SendMessage tool with to="main".
> Plain-text output then does NOT reach the orchestrator.
> ```
>
> Paste the status-block field names and the 18-line ceiling from [`agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md`](agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md) § "1.28 Status-Block Return Contract" into the Status Block section of every spawn prompt.
>
> **Orchestrator contract (single writer):**
> 1. Dispatch all parallel-eligible task-runners (no inter-dependencies among them)
> 2. Wait for ALL to return their status blocks
> 3. Parse each status block; verify referenced OUTPUT_FILES exist on disk
> 4. Write Recovery ONCE: add one Step Completion row per task, append KEY_FINDINGS, append OUTPUT_FILES to the Files Modified section, append a Change Log row per task with a single timestamp window
> 5. Only then advance Current Step and dispatch the next dependency layer
>
> **WRONG — task-runners race on Recovery:**
> ```
> Dispatch Task 03 (parallel) ─┐
> Dispatch Task 04 (parallel) ─┼ each calls Edit on Recovery file
> Dispatch Task 05 (parallel) ─┘
> # last write wins; Task 03 and 04 completion rows are silently lost
> ```
>
> **CORRECT — task-runners return status blocks; orchestrator writes once:**
> ```
> Dispatch Task 03 (parallel) → status block (no Recovery write) ─┐
> Dispatch Task 04 (parallel) → status block (no Recovery write) ─┼─► orchestrator reconciles Recovery once
> Dispatch Task 05 (parallel) → status block (no Recovery write) ─┘
> ```

> [!pitfall] Sequential-Phase Tail After Parallel Dispatch
> **Problem:** A session that runs 3+ parallel runners followed by a single sequential verification task. If the verifier follows the standard Recovery-write protocol (`agents/task-runner.md` §5.A), Recovery gets written twice — once by the orchestrator's reconciliation, once by the verifier — and the second write may clobber the first if the verifier read Recovery before reconciliation completed.
> **Solution:** Reconcile Recovery centrally BEFORE dispatching the sequential tail. The tail task may then write Recovery directly per the normal `agents/task-runner.md` §5.A protocol — it runs alone, so no race exists.

### Name the Task-File Step the Parallel Contract Supersedes

A task file written for the sequential default may tell the runner to read Recovery. The parallel contract for 3+ concurrent runners forbids that read. Both statements are correct alone. The conflict exists only in the pairing, and no single file holds both halves. The brief sits in the task file, and the contract sits in a reference the task file never cites. Plan review misses it for that reason. This section covers the superseded step. Literal injection of the value follows §1.6. Orchestrator ownership of a shared precondition follows [`agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md`](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) §1.31.

> [!constraint] The spawn prompt names the step the contract supersedes
> WRONG — pass the brief through unchanged and let each runner resolve it ad hoc:
> ```
> spawn prompt: "Execute the task file. Follow its Execution Steps in order."
> # Runner hits Step 1, reads Recovery anyway (reads look harmless), or
> # improvises a re-derivation, or halts. Three runners, three resolutions,
> # none recorded.
> ```
> CORRECT — the orchestrator supersedes the conflicting step explicitly and says so:
> ```
> spawn prompt:
>   ## PARALLEL DISPATCH — Recovery Handling
>   Do NOT read, edit, or write the Recovery file during this task. Its Step 1
>   says to read the baseline from Recovery; that value is injected below
>   instead, so you do not need the file at all.
>
>   {ABBREV}_S{NN}_BASE = <verified value>
>   Do NOT re-derive it with `rev-parse HEAD`.
> ```

- **Audit the whole layer.** When a session declares a parallel layer, check every task file in it for instructions that assume sequential dispatch. The Recovery read is the common one. The class is broader. It covers any read of state a sibling runner produces at the same time, and any assumption that a predecessor's bookkeeping write has landed.
- **A blind dispatch supersedes the step the same way.** The `## BLIND DISPATCH` block of `handlers/run.md` supersedes each task step that reads Recovery or a withheld path. The block says so itself, so a blind prompt needs no second line that names the step.
- **Resolve it at dispatch, never by relaxing either rule.** Injecting the value satisfies both constraints. It beats permitting the read, because the orchestrator has already verified the value on disk.
- **Name the superseded step.** A runner that reads "do not touch Recovery" beside a brief that says "read Recovery" cannot know which wins unless the prompt says so. Silence produces the three ad-hoc resolutions.

Reviewer rule: a parallel layer whose task files each instruct a Recovery read is a finding, even though each file is correct alone. Check the layer, not the file.

#### Reviewer Check 052 — DELEGATED Round-2 Compliance

- **Severity / Role / Type:** BLOCKER (bundled 8 sub-checks) | Design-Extension Reviewer | NEW
- **Detection:** For each DELEGATED Orchestration spawn prompt verify: (a) orchestrator output-size measurement (`check_expected_output.py` or `measure_files.py`) between dispatches; (b) HARD CONSTRAINTS skeleton + SCOPE BOUNDARY clause; (c) tier-rank-by-invasiveness ordering; (d) forward-looking-verb detection; (e) operational-ceiling disclaimers; (f) N>25 Edit-task resume protocol with tool-use budget estimation; (g) shared-edit-target parallelism cap; (h) inter-dispatch diagnostics verification.
- **Finding template:** `[BLOCKER] DELEGATED dispatch round-2 sub-rule {N} violated | Fix per references/agent-orchestration-delegated.md §1.{N}`

---

**Sections §1.14–§1.32 are held in:** [Part 2 — Dispatch Mechanics and Returns](agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md) (§1.14–§1.22) · [Part 3 — Cross-Cutting Dispatch Discipline](agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md) (§1.23–§1.28) · [Part 4 — Delivery, Liveness and Remediation](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) (§1.29–§1.32)

*Originally extracted from [`agent-orchestration.md`](agent-orchestration.md) §11-§12 (DELEGATED Dispatch Discipline + Verify-Before-Acting on LSP Diagnostics); §1.19–§1.22 folded from `handlers/run.md`'s Delegated Execution Protocol (2026-08-10). `agent-orchestration.md` now carries only a short §11 pointer stub back to this file. Split into three topical parts (2026-09-06) because the combined text exceeded the Read-tool page cap; section numbers were frozen across the split.*
*Cross-reference: [agent-orchestration.md](agent-orchestration.md), [agent-authoring.md](agent-authoring.md), [skill-authoring.md](skill-authoring.md)*
