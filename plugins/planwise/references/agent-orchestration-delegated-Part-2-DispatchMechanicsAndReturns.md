---
description: DELEGATED dispatch discipline, Part 2 of 4. This file holds §1.14–§1.22, dispatch mechanics and post-return handling, including gating a runner's sweep table on its control rows (§1.16.5), sweeping sibling briefs after a runner-reported gate defect (§1.16.6) and the idle-while-waiting-on-a-background-command stall (§1.17.1, §1.17.3). Part 1 of 4 is agent-orchestration-delegated.md.
consult-when: Dispatching a task-runner or handling its return in a DELEGATED session — orchestrator-only review commands, build ordering, recomputing a delegated verdict from primary evidence, dispatch failure modes, model-tier gating, gating a runner's sweep table on its control rows, and the idle wait on a background command
---

# DELEGATED Dispatch Discipline — Part 2: Dispatch Mechanics and Returns

**Purpose:** Part 2 of the DELEGATED dispatch discipline. It covers what the orchestrator does around a dispatch and after a task-runner returns: which review commands only the orchestrator may invoke, build ordering, recomputing a delegated verdict from primary evidence, classifying dispatch failure modes, verifying LSP diagnostics, model-tier and launch-mode gating, and the anti-patterns checklist.

Section numbers are continuous across all four parts. A section keeps its `§1.N` identifier wherever it lands, so an existing `§`-anchor still names exactly one section — only the filename that holds it changes.

This file holds §1.14–§1.22. The part table in [`agent-orchestration-delegated.md`](agent-orchestration-delegated.md) names the file that holds every other section.

Read Part 1 first when declaring a DELEGATED session — it holds the mandatory triggers and the context boundary this file assumes. Read Part 3 alongside this one when constructing a spawn prompt.

## Table of Contents

- [1.14 Orchestrator-Only Review Commands](#114-orchestrator-only-review-commands)
- [1.15 Delegated Code Task-Runners Build LAST](#115-delegated-code-task-runners-build-last)
- [1.16 Recompute Delegated Verdicts from Primary Evidence — Both Directions](#116-recompute-delegated-verdicts-from-primary-evidence--both-directions)
- [1.17 Task-Runner Dispatch Failure Modes and Resume Protocol](#117-task-runner-dispatch-failure-modes-and-resume-protocol)
- [1.18 Verify-Before-Acting on LSP Diagnostics](#118-verify-before-acting-on-lsp-diagnostics)
- [1.19 Model-Floor Bridge (DELEGATED) — Temporary](#119-model-floor-bridge-delegated--temporary)
- [1.20 1M-Exception Dispatch (DELEGATED) — Token Saver](#120-1m-exception-dispatch-delegated--token-saver)
- [1.21 Background vs Foreground Gate](#121-background-vs-foreground-gate)
- [1.22 Delegated Mode Anti-Patterns Checklist](#122-delegated-mode-anti-patterns-checklist)

---

## 1.14 Orchestrator-Only Review Commands

Slash-commands that themselves spawn review agents (`/simplify`, `/code-review`, and similar multi-agent review skills) CANNOT run inside a task-runner subagent. Per Constraint 1 (`agent-orchestration.md` §10), the planwise task-runner has no Agent tool, so a subagent has no way to spawn the review agents the command depends on; the call resolves to "Unknown subcommand" or fails silently.

A DELEGATED task-runner does an INLINE self-review — it applies the review lenses itself, with no agent spawn. The orchestrator (running in the main session) invokes the real review command on the diff after the task-runner returns, before commit.

> [!constraint] Do Not Instruct a Task-Runner to Invoke Orchestrator-Only Commands
> WRONG — spawn prompt instructs the task-runner to run a slash-command that itself spawns review agents:
> ```
> Agent(
>   subagent_type: "planwise:task-runner",
>   run_in_background: false,
>   prompt: "...implement X; build; then run /simplify"
> )
> # task-runner: "Unknown subcommand: simplify" — it cannot spawn the review agents.
> ```
> CORRECT — task-runner applies the review lenses inline; orchestrator runs the real review command on the diff after:
> ```
> Agent(
>   subagent_type: "planwise:task-runner",
>   run_in_background: false,
>   prompt: "...implement X; apply the review lenses INLINE yourself — do NOT invoke /simplify or /code-review, you cannot spawn the review agents"
> )
> # orchestrator, after task-runner returns: Skill(code-review) (or /simplify) on the diff.
> ```

## 1.15 Delegated Code Task-Runners Build LAST

In a DELEGATED code task, the build/verification command is the FINAL step — after any inline self-review edits. This guarantees the reported build result reflects what is actually on disk. A task-runner that builds, then edits, then reports "build clean" has published a stale verification: the build predates the final code, and any post-build edit could silently invalidate the gate.

If the task-runner edits after building (whether by accident or because the spawn prompt allowed it), the orchestrator MUST re-run `{build-cmd}` on the final on-disk code before trusting the gate and before commit.

> [!constraint] Build/Verification Is the Final Step in a Delegated Code Task
> WRONG — build, then refactor, then report (verified build no longer matches on-disk code):
> ```
> 1. write code  2. run {build-cmd} (CLEAN)  3. apply self-review edits  4. report "CLEAN"
> # The reported result is from step 2; step 3's edits are unverified.
> ```
> CORRECT — refactor first, build last, so the reported result matches what is on disk:
> ```
> 1. write code  2. apply self-review edits (inline review lenses)  3. run {build-cmd} LAST  4. report
> # If the agent edits after building despite the prompt, the orchestrator re-runs {build-cmd} on the
> # final on-disk code before trusting the gate.
> ```

## 1.16 Recompute Delegated Verdicts from Primary Evidence — Both Directions

Any session that delegates structured classification — a verdict label, a severity tag, a readiness state — to a sub-agent MUST recompute that classification from the agent's reported raw evidence before consuming the label. Two failure modes bound the gap symmetrically: **under-classification** (the sub-agent softens the verdict against its own enumerated counts) and **over-classification** (the sub-agent manufactures a finding on incomplete cross-file evidence). Capability does not prevent either — a smaller-tier agent (e.g. Sonnet) systematically under-classifies, and a frontier-tier agent (e.g. Opus) can over-classify on cross-file control-flow claims; the rule applies to ALL agent tiers and must not be scoped to one model. The orchestrator, holding the full evidence set, is the only reliable recompute site.

The recompute has a boundary. Recomputing a runner's verdict from its reported evidence does not validate that the evidence answers the criterion. Re-running the task's own gate reproduces the task's own blind spot. Reconciling the gate against the criterion it discharges belongs to review (Check 112, `references/gate-anchor-outcome-set.md` §10.11).

### 1.16.1 Under-classification — recompute verdict from finding counts

In one observed 13-way parallel dispatch, 8 of 13 sub-agents wrote a final verdict line that did not match the classification rule applied to their own enumerated counts; every error softened severity (e.g. BROKEN=2 reported as `YELLOW` instead of `RED`). The aggregate as-reported severity mix understated the canonical mix enough to mis-classify release-blocking findings as negotiable. The orchestrator must recompute the label from the counts, never read it off the agent's summary line.

> [!constraint] Recompute the Verdict from the Reported Counts
> WRONG — orchestrator trusts the verdict line:
> ```
> verdict = read_verdict_line(findings_file)  # may be wrong
> roll_up_to_release_blocker_table(verdict)
> ```
> CORRECT — orchestrator recomputes from counts:
> ```
> counts = read_finding_counts(findings_file)
> verdict = "RED" if counts.broken + counts.contradiction > 0 \
>      else "YELLOW" if counts.drift + counts.missing > 0 \
>      else "GREEN"
> roll_up_to_release_blocker_table(verdict)
> reported = read_verdict_line(findings_file)
> if reported != verdict:
>     log_meta_finding(f"sub-agent verdict mis-classification: reported={reported}, canonical={verdict}")
> ```

Scope note: this applies to any structured-classification dispatch — GREEN/YELLOW/RED verdicts, MUST_FIX/SHOULD_FIX/DEFER labels, BLOCKER/ERROR tags, or readiness states. `scripts/recompute_verdict.py` holds this recompute as a function, `recompute(counts)`, that returns the canonical label from the reported counts.

### 1.16.2 Over-classification — cross-file control-flow claims require full call-path trace

The mirror failure: a capable task-runner returned READY-WITH-NOTES on a new finding that a flag was a no-op because the script never referenced it. A helper in a sibling module re-parsed `sys.argv` and consumed the flag end-to-end through a second file. Capability did not prevent the error — the agent over-classified.

> [!constraint] Trace the Full Call Path Before Accepting a Cross-File Non-Use Claim
> WRONG — accept the agent's new-issue finding because local evidence looks conclusive:
> ```
> # Agent: "args.config never referenced in {script}.py → --{flag} is a no-op → READY-WITH-NOTES"
> # Orchestrator: records READY-WITH-NOTES, files the seed.   # propagates a false positive
> ```
> CORRECT — trace the full call path before accepting a cross-file non-use claim:
> ```
> # Agent: "args.config never referenced → --{flag} inert"
> # Orchestrator: reads {load_fn}() → finds {helper}() re-parses {argv-source}
> #               → confirms --{flag} IS consumed end-to-end → withdraws finding → verdict READY
> ```

The per-arm form of this failure is §1.16.4.

A claim of the form "symbol X is declared but never used in this file, therefore feature Y is broken" is only safe to accept after tracing every consumer of X — including consumers in other files that may read the same input independently (e.g. a second argparse over `sys.argv`). Single-file grep proves local non-use, not global inertness.

Highest false-positive risk patterns — any of these warrants an independent code-read before accepting the verdict: "declared-but-unused," "never called," "dead code," "flag has no effect," "interface mismatch," "unreferenced in this file."

Cost note: a false positive in a release-signoff verdict either blocks a shippable tag or spawns phantom backlog work; the verification is a few targeted reads of the disputed call path — NOT a full re-review.

#### Reviewer Check 067 — Orchestration Delegated Verdict Recompute Gate

- **Severity / Role / Type:** ERROR | Task Reviewer | NEW
- **What:** When a DELEGATED session's Orchestration file synthesizes sub-agent verdicts (GREEN/YELLOW/RED, MUST_FIX/SHOULD_FIX/DEFER, READY/READY-WITH-NOTES, or equivalent), the synthesis step or rollup table MUST declare a recompute-from-counts gate — i.e. explicitly state that the orchestrator will recompute each verdict from the agent's reported finding counts rather than consuming the verdict label verbatim. The gate covers both directions: under-classification (the agent softens the verdict against its own counts) and over-classification (a cross-file control-flow claim accepted without tracing the full consumer call path).
- **Detection:** In DELEGATED Orchestration files, grep the synthesis steps for `recompute|canonical.*verdict|verdict.*count|count.*verdict`. If absent AND the session dispatches sub-agents that produce verdict labels → ERROR.
- **Finding template:**
```
[ERROR] Orchestration delegated verdict recompute gate missing
File: {Orchestration file path} | Location: Synthesis / rollup section
Issue: DELEGATED session synthesizes sub-agent verdicts but lacks recompute-from-counts gate
Fix: Add recompute gate per references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md §1.16 | Confidence: MEDIUM
```

### 1.16.3 A runner's "dormant until a follow-up wires it" note is a BLOCKING classification

A third recompute, in the same spirit as §1.16.1: read the runner's evidence for a **production call site**, not its status label. A deliverable that adds a function, an optional parameter, a CLI flag, a config key or a guarded branch is terminal only when the runner quotes where production invokes it with the activating argument. A return that says the behaviour is complete but *"dormant until a follow-up task passes the argument / registers the flag"* is recomputed to **PARTIAL or BLOCKED — never COMPLETE** — and the wiring is routed inside the session, because the site and the value it needs are usually already in scope and the fix is one to four lines. Once the session closes, a deferred activation is indistinguishable from a dropped one: the handoff has no owner and no gate. The gate, its call-site search and the closing-sweep ledger requirement: [verify-caller-before-complete.md](verify-caller-before-complete.md).

### 1.16.4 A runner's comparative claim about arms it did not grade is recomputed

A per-arm runner's evidence ends at its own arm's archive. A sentence in its status block that compares its arm to others is a claim about evidence it did not read, offered in the voice of evidence it did. §1.16.2 names over-classification for cross-file control-flow claims. The same shape appears whenever a per-arm runner explains its result by reference to sibling arms.

> [!constraint] Recompute every comparative clause from evidence the orchestrator holds
> - **A sentence that names another arm, task, or session is a comparative claim.** The orchestrator recomputes it before it propagates. The runner's own arm is its evidence. Everything else is inference.
> - **Softening words are the trigger.** "Fixture-wide", "pre-existing", "same as `<arm>`", and "not caused by" each move a finding from the arm's column to nobody's. Use `Grep` for them in a grade return before accepting it.
> - **The orchestrator's own stdout is evidence.** It ran the sibling grade, and the verdict lines sit in its window. Recomputing a comparative claim usually costs one `Grep` or one re-read of a line it already holds. That is cheaper than the downstream correction across three files.
>
> WRONG — accept the comparative clause because the local finding is correct:
> ```
> runner: "P3 FAIL (3 outputs checksum=missing) — identical on <arm-a>/<arm-b>, fixture-wide"
> orchestrator: P3 FAIL is real -> accept the sentence -> write-up Notes: "fixture-wide"
> ```
> CORRECT — split the sentence into the graded claim and the comparative claim, and recompute the second from evidence the orchestrator holds:
> ```
> graded claim:      P3 FAIL, 3 outputs without checksum   <- the runner's archive; accept
> comparative claim: "identical on <arm-b>"                <- not the runner's archive
> orchestrator: Grep checksum <arm-b>/grade.json -> 0 hits; its P3 read "problems=none"
> -> the comparative claim is false -> corrective resume of the same agent
> ```

**Applies to** multi-arm measurement sessions where each runner grades one arm and the write-up compares them (a lab, a census, an A/B sweep). It also applies to DELEGATED acceptance generally.

### 1.16.5 A sweep table is gated on its control rows and its own summary before a downstream task consumes it

A task that sweeps patterns and classes each hit as `update` or `leave` returns a judgment table, and a clean status block is not evidence that the table is right. Mechanical steps (prerequisite searches, git bases, collect counts) and judgment steps (classifying each hit) fail differently. The mechanical steps can be fully correct while the judgment table is wrong in several plausible ways. This holds for any runner tier that sweeps and classifies.

> [!constraint] Gate the table on disk before the next task reads it
> - **Gate any sweep table on its control rows before a downstream task consumes it.** Pick at least two rows whose answer the task file already states. Run `Grep` on the file behind each control and compare it with the claimed value. A clean status block is not evidence.
> - **Reject a table whose summary disagrees with its rows.** A count that does not match the rows means at least one of them is wrong.
> - **Keep the verified mechanical steps when you reject the judgment steps.** Re-run only the rejected steps, and record the rejection in Recovery.
> - **Check a classification against the next task's own text.** A note marked `leave` that the next task's step names for editing is a contradiction. Fix the table before dispatching the next task.
>
> WRONG — accept a sweep table because the status block is clean:
> ```
> runner -> COMPLETE, "<SET> already includes both style rules"
> orchestrator -> dispatch the next task from that table
> ```
> CORRECT — gate the table on disk first:
> ```
> runner -> COMPLETE, control rows: <manifest>:572 update, <fixtures>:56 update
> orchestrator -> Grep <fixtures> 'rules/<dir>/' -> 4 members -> the claim "6" is false -> reject the table
>              -> re-run only the judgment steps, keep the verified mechanical steps
>              -> then dispatch the next task
> ```

Measured case. A sweep reported a write-set constant at six paths. On disk it held four, and the task file named that constant as the known `update` case. The same table marked a manifest note `leave` although the next task's own step named the note for editing. It marked a README line `leave` and then counted seven README update rows in its summary. It reported a table at six rules where a locked decision keeps it at four. It closed an out-of-repo enumerator as "no action" although the orchestration routed that decision to the user. A re-run of the judgment steps on a stronger tier produced a table that matched the files. The same session's cheap-tier cost-measurement task returned correct numbers, but its reuse sentences named a second project and backlog ids that a shipped README must not carry.

**Applies to** surface sweeps, enumeration sweeps, and any task that classes each hit as stale or current.

### 1.16.6 A runner-reported gate defect: hold "defect in the brief" as live, then sweep the sibling briefs

When a runner reports that a verification command fails, the orchestrator holds two hypotheses. "Defect in the work" is the runner's default. "Defect in the brief" stays live beside it, because a gate the runner reproduces can still be wrong. The orchestrator acts on neither until the evidence arrives.

> [!constraint] Prove a brief defect from the runner's own output, then sweep before the next dispatch
> - **Require the failing command and its verbatim output.** A runner that calls a gate broken pastes the command and what it printed. A paraphrase is a claim, not proof.
> - **Re-running the runner's assertions proves only that they reproduce.** Reproduction shows the gate fails. It does not show whether the gate or the work is at fault. Test the gate against an artifact known to be correct.
> - **On a confirmed brief defect, search every undispatched sibling brief for the same command shape.** Use `Grep` on the session's task files for the failing operator, comparison or query form. Fix every hit in the same pass, before the next dispatch.
> - **Rank the hits by the invariant each gate guards.** A gate that guards a purity or idempotency claim comes first. Its failure message tells a runner that correct work corrupted data, and the runner may revert that work.
>
> WRONG — fix the reported brief and dispatch the next task:
> ```
> runner (task 3): "assert r == (157, 347, 179) fails: Row.__eq__ against a tuple is always False"
> orchestrator: fix task 3's brief -> dispatch task 4
> task 4 brief, unswept: the same assert, guarding "row count unchanged, the move was pure"
> ```
> CORRECT — prove the defect, sweep the siblings, fix every hit, then dispatch:
> ```
> runner (task 3): pastes the failing command and its verbatim output
> orchestrator: confirm against a known-good row -> Grep the undispatched briefs for the row-to-tuple compare
>               -> task 4 is a hit, ranked first because it guards purity -> fix both briefs -> dispatch task 4
> ```

Worked case. A four-task session shipped three gates that failed against correct artifacts. The runner for task three reported a driver-row defect. The same assertion sat unfixed in task four's brief, where it guarded the purity of a refactor. Its message, "row count changed, the move was not pure", would have led a runner to conclude that a correct refactor had corrupted data.

**Applies to** any DELEGATED session where a runner reports a failing verification command, a gate that fails on an artifact it should accept, or a gate that passes on one it should reject.

### 1.16.7 A runner's TASK_STATUS is recomputed from the success criteria and the contract the task cites

A status label summarises only the gates the runner chose to run. Section 1.16.1 recomputes a verdict from finding counts, and 1.16.3 recomputes one dormant case. Neither reads the runner's findings against each success criterion, and neither checks the status in both directions.

> [!constraint] Read every finding against every criterion, then recompute the status from the contract
> - **Map each KEY_FINDINGS and ISSUES line onto each success criterion.** A finding that contradicts a criterion makes the task PARTIAL, whatever the gates say. The retiring phrases are "out of scope", "not changed", "derived from code" and "the test does not assert". Each one closes a criterion without meeting it.
> - **Recompute TASK_STATUS from the contract the task cites, in both directions.** A reported PARTIAL can be COMPLETE, and a reported COMPLETE can be PARTIAL. The recompute is not a one-way downgrade.
> - **Log both values and act on the recomputed one.** Write `Mis-classification: runner {reported}, recomputed {canonical} ({reason})` in Recovery. Dispatch the next task from the recomputed status.
>
> WRONG — accept both labels as reported:
> ```
> runner A: PARTIAL, "no caller yet". The cited contract allows an owed caller named under a Callers heading, and the task names one.
> runner B: COMPLETE, but one live-run row read an empty input.
> orchestrator: accept A as PARTIAL and B as COMPLETE
> ```
> CORRECT — recompute each label from the criteria and the contract, and log both values:
> ```
> A: Mis-classification: runner PARTIAL, recomputed COMPLETE (the owed caller is named under the Callers heading)
> B: Mis-classification: runner COMPLETE, recomputed PARTIAL (a live-run row is void: its input was empty)
> ```

**Applies to** every DELEGATED acceptance, and most of all a task with several success criteria or a live run among its gates.

## 1.17 Task-Runner Dispatch Failure Modes and Resume Protocol

A dispatched task-runner has five post-return states — four failure modes and one real completion. Before dispatching the next task — or before treating a "completed" notification as done — classify the return by the final-message voice and the working-tree state; and when the return *reads* as complete, gate acceptance on **on-disk deliverable evidence** before believing it — a stall can masquerade as completion (§1.17.4). For every failure state of the unit of work in hand the corrective is the same: **resume the SAME agent** (its context already holds the full task), never dispatch a fresh runner for that same unit of work. A fresh runner re-reads everything and can race or duplicate the first one's partial work. A new round of work is a different case and gets a fresh runner (§1.17.7).

### 1.17.1 Diagnosis table

Classify every returned runner against this table before acting on its result:

| Signal | Diagnosis | Action |
|--------|-----------|--------|
| Fast return (seconds, a handful of tool calls), dispatch-voice reply ("I've dispatched the task-runner… I'll report back"), clean tree (zero diff in the edit target, Recovery untouched) | Self-delegation — the runner spawned a nested duplicate instead of executing | Resume the same agent with the execute-yourself directive (§1.17.2) |
| Mid-work narration ending in a colon or next-step phrase ("Now let's rewrite each. First, `test_conflict…`:"), dirty tree with genuine partial edits on disk | Message-boundary stall — the runner executed part-way, then ended its message at a narration checkpoint | Resume the SAME agent with a continuation message (§1.17.3); its context holds the full task state |
| Idle, final message says the runner is "waiting on" a background job or command, dirty tree | Message-boundary stall — the job's completion reached the runner's harness and never woke the runner | Resume the SAME agent (§1.17.3), instruct a foreground re-run with a long timeout |
| `completed` return whose final message ends mid-action ("Now let me…", "Next I'll…") or omits required report fields — reads as done, but deliverables are not yet on disk | Mid-action stall masquerading as completion — the `completed` status is not a deliverable check | Run the on-disk acceptance gate, then resume the SAME agent to finish (§1.17.4) |
| No completion report and no named permission denial, a near-clean tree, no dispatch voice and no narration tail, Bash-only deliverables absent on disk | A tool call on a spawn-prompt tool path that matches no allow entry: it waited on a prompt no one answered, or the host denied it because `permissions.denyInsteadOfPrompting` is on (§1.21) | Compare the spawn prompt's tool paths against the project's allow entries BEFORE any resume, then resume the SAME agent with paths in a granted form. If no form is granted, surface the gap to the user, because a resume with the same paths reproduces the failure |
| Structured completion report (status + verification results) whose deliverables verify on disk | Real completion | Reconcile normally |
| No final message (idle with no status block, or an empty reply), every deliverable verifies on disk, and the task's Recovery row is written where the task owns one | Real completion whose report never arrived. Silence is not a failure signal | Reconcile normally from the on-disk evidence and note the missing report. Do NOT resume: a resume can re-apply edits or re-run a mutating verification against an accepted artifact. If Recovery needs the report's narrative fields, recover them read-only from the transcript (`dispatch-boundary-evidence.md` § "4. A Silent Resume Means the Reply Exists and Did Not Route") |

The four failure modes are distinct by tree and voice: a **clean** tree in **dispatch** voice is self-delegation, a **dirty** tree in **executor** voice that ends mid-work is a message-boundary stall, a return that **reads** as done with its deliverables not on disk is the masquerade (§1.17.4), and no report, no named denial and absent Bash-only deliverables is an unapproved tool path (§1.21). Deliverables verified on disk mark a real completion, even with no report. Each failure's corrective is "resume the same agent," but the resume *message* differs; see below.

Every resume message carries the gates it asks the runner to re-run. A gate from another task's file goes on the skeleton's `Gates to re-run:` line as its command and expected value, pasted inline. Never name it by number. HARD CONSTRAINT 2 bars the runner from reading that file, so it must return PARTIAL or break the constraint. A first dispatch or a co-writer brief carries such a gate on the `Pinned blocks:` line (`agent-orchestration-delegated.md` section 1.6.1).

Classify a silent runner by read-only evidence before acting on it. Use these calls: `git status --short`, `git diff --shortstat -- {output paths}`, a `Grep` of the edit target for the expected symbol, a `Grep` of the Recovery file for the task id, and a `Glob` of the output directory. Classification stays read-only until acceptance. Use `--check` forms only. Never run an in-place `{notebook-executor} --execute --inplace`, an output clear or a formatter, because the runner may already have landed the artifact (Part 3 §1.26). If any deliverable or the Recovery row is missing, the runner is not a real completion. Classify it against the stall rows and §1.17.4. If it may still be working, apply Part 3 §1.30 before any resume. The plugin hook module `hooks/agent-guard.ts` holds a runner-stop handler on the `SubagentStop` event that re-prompts a stopped runner that looks unfinished. It does not replace this classification.

### 1.17.2 Self-delegation resume

A task-runner whose spawn prompt merely says "Execute the following task:" can pattern-match itself into the ORCHESTRATOR role (the task file and handler prose it reads are full of dispatch language) and delegate the work onward instead of executing. On the self-delegation signature, do NOT re-dispatch a fresh runner — the first may have left a live nested duplicate that will race it. Resume the same agent with this directive (identical to the spawn-prompt role pin the dispatch loop opens with):

> Execute the following task YOURSELF, directly, with your own tool calls. Do NOT spawn, dispatch, or delegate to any other agent (no Agent tool calls) — you ARE the task-runner.

Then verify single-application afterward (`git status` / diff on the edit target; Recovery advanced).

**Secondary consequence to reconcile:** an orphaned nested duplicate can finish AFTER the corrected primary, so "file modified since read" Edit rejections or unexplained concurrent-editor observations in Recovery may be the duplicate — reconcile by verifying the working tree holds a single spec-exact application, rather than assuming an external session raced.

### 1.17.3 Message-boundary-stall resume

On a message-boundary stall the runner's partial edits are real and on disk. Do NOT treat the stall notification as completion (that silently loses the unfinished tail), and do NOT dispatch a fresh runner for the same unit of work (it re-reads everything and may re-edit or conflict with the partial work). Send the SAME agent a continuation message that:

1. quotes the runner's own last line so it anchors where it stopped;
2. forbids starting over or re-editing completed work;
3. enumerates ONLY the remaining work items; and
4. restates the required final-report format.

An idle notice that says the runner is "waiting on a background job" is a message-boundary stall, not progress. The job's completion reached the runner's harness and never woke the runner. Resume the SAME agent with a continuation that tells it to re-run the command in the foreground with a long timeout and lists only the remaining steps. Do not wait for the job yourself and do not dispatch a fresh runner. Add "idle while waiting on a background command" to the stall signals you check on every return.

> [!constraint] Classify "waiting on a background command" as a stall
> WRONG — read the idle notice as live work and wait:
> ```
> runner: "The full suite is still running, so I'm waiting on it. The sweep and the
>          summary numbers depend on its result."   -> orchestrator waits -> nothing wakes the runner
> ```
> CORRECT — classify as a stall and resume the same runner:
> ```
> dirty tree + executor voice + "waiting on a background command" -> message-boundary stall
> resume: "Re-run <suite> in the FOREGROUND with a timeout up to 600000 ms (about 4 minutes).
>          Remaining steps: the sweep, the final summary numbers, the Recovery row."
> ```
> Prevent it in the spawn prompt: [Part 3](agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md) §1.27.1 pins foreground execution for any long suite.

For long remediation prompts, instruct up front: "work through to the end without pausing for narration checkpoints."

**Residual risk to reconcile:** a stalled runner may have half-updated Recovery (e.g. the header + step table but not Files Modified / Change Log). The orchestrator owns reconciling that gap from verified facts — check Recovery section-by-section after any stalled-then-resumed task. Runs approaching the ~50-tool-use regime are the stall-prone range; budget 1–2 resume round-trips into session-time estimates.

### 1.17.4 Acceptance gate: a `completed` status is not a deliverable check

A runner can return with harness `status: completed` and a final message that reads clean, yet have stopped **mid-action** — before writing Recovery and before emitting its completion report. The harness `completed` status only means the agent stopped with no live children; it is NOT a check that the task's deliverables were produced. Accepting such a return at face value ships whatever the runner had not yet done — an unwritten Recovery step a later compaction would lose, or residual defects it had not yet addressed. Before marking a delegated task done, gate acceptance on **on-disk evidence**, not the agent's final message — especially when that message ends mid-action ("Now let me…", "Next I'll…") or omits the required report fields.

This is distinct from the two voice+tree failure modes above: those announce themselves (dispatch voice, or narration ending mid-work). A mid-action stall *reads* as completion, so only an on-disk check exposes it. The corrective is still to resume the SAME agent — but acceptance is gated on the check first.

> [!constraint] Gate acceptance on on-disk evidence, not the final message
> WRONG — the runner returns `status=completed` with the last line "Now let me update the Recovery file"; the orchestrator marks the task COMPLETE and dispatches the next. The Recovery step is never written, and the stale references the runner had not yet cleaned ship:
> ```
> runner → status=completed, final line: "Now let me update the Recovery file"
> orchestrator → mark COMPLETE, dispatch next task
> [Recovery step unwritten; residual stale references remain in the edit target.]
> ```
> CORRECT — the final line ends mid-action / report fields are missing, so the orchestrator does NOT accept on the status alone. It runs `Grep` on the edit target for the symbol that was supposed to change and reads Recovery, detects the unwritten step + residual references, and resumes the SAME agent (context intact) to finish — then re-verifies on disk before accepting:
> ```
> runner → status=completed, final line ends mid-action / report fields missing
> orchestrator → Grep edit target for the changed symbol + read Recovery
>              → unwritten step + residual refs detected
>              → resume SAME agent: "you stopped before finishing — do X, write
>                 Recovery, return the full report"
> agent (context intact) → completes
> orchestrator → re-verify on disk, THEN accept
> ```

**Cheap, high-signal acceptance checks for a code-edit task** (run before accepting a `completed` return; each is sub-second):

- `Grep` the target for the symbol that was supposed to change (added, removed, or renamed) — confirm the edit is actually present, and that residual references that were supposed to be swept are gone.
- `git status --short` — confirm the expected file set is dirty and nothing unexpected changed.
- A collection / parse check where applicable (the produced file parses; the test file collects).
- Confirm the Recovery step row for the task flipped to its completed state.
- Re-run the producing task's read-only After-block commands on the final Output bytes. A runner's checks describe the file as it stood when they ran, so a late edit can break a structural gate unseen. The template's Step 2 gives the mandatory and default cases.
- Recompute the expected member count from the task's own pattern or member table, never from the brief, the Success Criteria or the runner's report. Expand every placeholder in the pattern, count the members it reaches, and compare that figure with the evidence-row count. A pattern over 13 URLs in 2 redirect modes expects 26 rows, so a report of 18 rows fails even when it reads N/N. See `gate-input-set-and-compared-window.md` §16 and Reviewer Check 110.
- Treat an `ISSUES: out of scope` line about a file the task owns as a request for a ruling, not a note. Run the task's own verify criteria against that file. Then rule before accepting: widen the scope with a Scope-Expansion Decisions row, or narrow the criterion. See [gate-satisfiability.md §6](gate-satisfiability.md#6-an-absence-check-must-match-the-edit-scope-of-its-own-brief).
- Treat an ISSUES line that names an unverified claim as a finding when the claim sits in a file the task owns. The usual phrases are "not checked", "not verified", "outside Required Context" and "could not confirm". Settle it against the source of truth with `Grep` or `Read`. Then resume the SAME runner with file and line findings, or record why the claim holds, before accepting. Section 1.16.7 covers the status consequence.

On any miss, resume the SAME agent to finish (never re-dispatch a fresh one while the runner is inside the §1.17.7 size ceiling), then re-run the checks before accepting. `scripts/accept_runner_return.py` runs the on-disk acceptance checks against a returned task's `**Output:**` paths.

### 1.17.5 Name a write-by turn in the spawn prompt, and size the brief by its proof count

The harness caps a runner by turns, not by tokens. The cap is invisible to the runner until it fires. Writing is the last step in every brief, so a runner that reads until it is cut off leaves nothing on disk. The stall is a limit-and-brief problem, not a model-tier problem.

> [!constraint] Give the runner the shape of the run, and count the proofs the brief demands
> - **Every DELEGATED dispatch names a write-by turn.** `handlers/run.md` adds the line to every spawn prompt. The default is the `80 percent` figure of `scripts/turn_estimate.py`. A dispatch whose write phase costs more, such as a transcript sweep, takes the limit minus that cost (for example 50 minus about 15). It goes in the spawn prompt, not the task file, because the limit belongs to the harness the orchestrator chose. `hooks/agent-guard.ts` reports, without blocking, a task-runner spawn prompt that lacks the `Write by tool call ` line, or leaves its `{W}` unfilled.
> - **`unmeasured (reason)` and `pending (reason)` are licensed values.** A brief that only lists what must be measured leaves the runner no honest way to stop. Naming the fallback turns a stall into a gap the orchestrator can see and route.
> - **Count the required per-unit proofs at scaffold time.** A brief that demands N per-unit proofs spends at least N x (mutate + run + restore + verify) turns before any authoring. Above about 5 proofs, either split the proofs into their own task or require one script that runs every mutation in a single call. Have the runner write that script itself.
> - **Order the spawn prompt for the cap.** Write the output file and the Recovery row as soon as the verification data exists, before any polish. Batch independent calls. Write pre-step evidence to disk before any run-once step.
> - **Record the measured cost against the estimate.** A figure of 189K against 46.7K is evidence for the next estimate, not noise.

WRONG — a brief with steps and headings but no turn shape:

```
spawn prompt: task file + archive + 7 headings + status block
runner: Grep, Read(offset), Grep, Read ... x63 -> turn limit -> nothing on disk
```

CORRECT — the spawn prompt states the shape of the run:

```
TURN BUDGET: <= 25 turns of evidence (Grep first, paged Read second),
WRITE the output row in one Write call by turn 30, then the sheet, then Recovery.
A figure not found in budget is written `unmeasured (reason)` — never leave
the file unwritten to keep hunting.
Write by tool call 30: ...   (the handlers/run.md write-by line, {W} filled)
```

**Turns, not tokens, can bind first.** A 95K-token task spent 50 turns on 106 tool calls. Size a brief by tool calls (§1.12) and split it when the runner's estimate exceeds the cap (92 vs 50). In an A/B test (Sonnet, 3 per arm, 70 steps, 50 turns) the old notice delivered 3 of 3 and an added turn-42 hard stop delivered 3 of 3 but stopped about 7 steps earlier. Do not add a hard stop as the fix (unmeasured for Opus and for several tool calls per turn). A runner stopped at the cap stalled mid-action. Resume from its staged Output (§1.17.6).

**Applies to** grade, audit, census, and review dispatches whose Required Context is a transcript, a log, or any file read by paging. It also applies to any DELEGATED brief that pairs authoring with an iterative verify loop, such as test authoring with per-class mutation proofs. Every DELEGATED dispatch carries the `handlers/run.md` write-by line. One whose estimate trips a §1.11 threshold also carries the Notice.

### 1.17.6 Measure the landed state before resuming a capped runner, or accept it from disk

When a dispatched runner stops mid-task, establish the landed state before the next move. The orchestrator reads the tree read-only: which files changed, whether the changed set equals the intended set, and whether the write's invariants hold. Then it either resumes the same runner with that state or accepts the task on it.

> [!constraint] Two continuations are forbidden
> - **Resume blind.** The runner re-derives its position from its transcript and may re-enter a run-once step. A guard may refuse the second run, but only if one exists.
> - **Revert and restart.** A task file's recovery path that discards a directory throws away correct work and any concurrent session's uncommitted file.

The resume message states the measured facts, says "the write ran; do NOT run it again", and lists only the remaining steps.

WRONG — resume on the notification alone:

```text
Runner stopped at turn limit -> SendMessage "continue the task"
# The runner re-derives its position from its transcript and may re-enter the write step.
```

CORRECT — measure the landed state, then resume with it:

```text
git status --porcelain -- <write-set>           -> 46 files modified
changed set == files with the missing rulings   -> 46 == 46
one heading per file; numstat deletions         -> all 1; 0
SendMessage "the write ran; do NOT run it again; continue from POST measurements"
```

**Accept without a resume.** When every deliverable is on disk and only the status block is missing, do not resume. Check the edit target, the output headings, the Recovery row, and one re-run of the deliverable's own test. Resume only if something is missing. A window near 200K has no headroom for a resume, and a resume would spend a round trip only to produce a report. Recover a missing report's narrative fields from the transcript instead (`dispatch-boundary-evidence.md` § "4. A Silent Resume Means the Reply Exists and Did Not Route").

**Budget a run-once step at authoring time.** A task with an irreversible or run-once step writes its PRE evidence to disk before the step. It also keeps tool calls per phase low (one measurement script instead of ten shell probes), so the cap falls on either side of the write and not across it.

The same rule gave a different action in three real recurrences:

| Landed state | Action |
|---|---|
| Edits on disk, net growth over the limit, evidence note and Recovery update missing | Resume the same runner with the measured facts and only the remaining steps: trim, dry-run pair, verify, note, Recovery |
| Every deliverable on disk, Recovery row COMPLETE, only the status block missing | Do not resume. Recompute the gates and accept |
| A non-turn stop (an API failure, or a stream watchdog before anything was written) | Check the landed state, then resume the same agent from its last line |

**Applies to** any delegated task with a run-once side effect (an append, a migration, a cutover, a commit, a publish), and any runner whose notification reports a harness stop instead of a status block.

### 1.17.7 A new round of work gets a fresh runner; resume only for the same unit of work

"Resume the same agent" is right for one task that stalled or needs one corrective. It is wrong for a new round of work. A resumed runner pays for every earlier round's context on every later turn. The cost grows with each round, and the old context adds no value to the new round.

> [!constraint] Fresh runner per round, resume per unit of work
> - **A new round gets a fresh runner with a short brief.** The brief names the findings file, the ledgers of earlier rounds, the pinned hashes of the files in scope, and a frozen-snapshot self-check. The on-disk artifacts carry what the new runner needs. The old transcript does not.
> - **Resume only for the same unit of work.** That means a stall, a missing status block, or a single corrective instruction on the deliverable the runner just produced.
> - **Stop an over-grown runner.** If a runner is mid-edit and over-grown, stop it. Take an inventory of the tree: what is edited, what is untouched, and the current lint errors. Then dispatch a fresh runner with the partial work marked UNVERIFIED and a frozen-snapshot self-check.
> - **Check the runner's size before any resume.** Estimate its accumulated context: the original dispatch budget plus every round already resumed into it. Past the ceiling, dispatch a fresh runner with the lean brief above instead of resuming, even to finish the original task. The starting ceiling is the lower of 2x the task's declared budget and 200,000 tokens. It is a chosen operating default to measure and revise, not a derived value and not a statistical boundary.
> - **Record the runner for every round.** Each Recovery Change Log row for a task names the runner id that handled the round and the round's kind: original dispatch, stall resume, single corrective, new round, or replacement. A reader then sees runner reuse without reading the Recovery prose.

WRONG — one runner carried across rounds:

```
<task> runner -> resume for fix loop -> resume for caveats -> resume for review round
# ~750K tokens by round 4; stopped mid-edit
```

CORRECT — one runner per round, with the ledger as the handoff:

```
<task> runner (ledger) -> fresh fix-loop runner (reads ledger) -> fresh review-round runner (reads ledgers)
# a single corrective on a round's own deliverable -> resume that round's runner
```

**Applies to** DELEGATED sessions where review findings, dry-run failures, or gate caveats reopen work after a task was accepted. It also applies at any moment the orchestrator chooses between resuming a runner and dispatching a new one.

## 1.18 Verify-Before-Acting on LSP Diagnostics

> [!practice] LSP Diagnostic Verification
> LSP diagnostics ({type-checker}/`{linter}`/rust-analyzer/gopls) may go stale when the underlying source file is edited mid-session. Before acting on a diagnostic (e.g., adding an import, fixing a type), verify the diagnostic is still live.

### Stale vs Live Diagnostic Decision Matrix

| Signal | Likely Stale | Likely Live |
|--------|--------------|-------------|
| Diagnostic line number > file's actual line count | Yes | — |
| Diagnostic mentions identifier not present in file | Yes | — |
| Diagnostic timestamp predates last edit | Yes | — |
| Diagnostic re-fired after LSP refresh | — | Yes |
| Same diagnostic appears across multiple unrelated files | Yes (index drift) | — |
| Diagnostic references a type that was recently renamed | Yes | — |

**When a diagnostic is likely stale:**
1. Trigger an LSP refresh (close and reopen the file, or run `{lint-cmd}` from CLI)
2. If diagnostic is gone after refresh → it was stale; do NOT act on it
3. If diagnostic persists after refresh → it is live; act on it

**When to act without refreshing:**
- Diagnostic is confirmed live (matches current file content at the reported line)
- Diagnostic was emitted by a CLI tool run this session (not cached from prior session)

## 1.19 Model-Floor Bridge (DELEGATED) — Temporary

Applies to every DELEGATED task-runner launch, sequential or parallel.

> [!constraint] Raise a 200K-window model to 1M when the plan-path rule surface is large
> This guard governs EVERY DELEGATED dispatch — both sequential and parallel task-runner launches (see `handlers/run.md` § DELEGATED Mode; §1.13 and §1.17 above for dispatch-return handling). It is a **temporary bridge**, not a permanent override (see self-deactivation below). It never changes the model for a healthy (small) rule surface.
>
> **Before dispatching a DELEGATED task whose `Agent:` maps to a 200K-window model (Haiku 4.5; a bare `Agent: Haiku` is taken as Haiku 5.5, 1M):**
> 1. **Re-measure estimated inputs.** Run `measure_files.py --model {declared}` on every Required Context READ row whose Role cell carries `(plan-time estimate)`, and on every row marked with the legacy word `projected`. Those rows cite a file that an earlier task of this session produces. Rewrite a HALT-to-split contingency to "proceed" when the measured total fits the window.
> 2. **Measure the plan-path rule surface.** Reuse the engine's linter: run `python {plugin_root}/scripts/init_project.py --doctor --project-root {project_root}` and sum the `approx_tokens` of the flagged (over-scoped) rules — those `.claude/rules/**` whose `paths:` target `planwise/Plans/**` (or sibling plan/backlog/lessons paths). If `--doctor` is unavailable, fall back to summing those rule files' byte sizes ÷ the conservative bytes-per-token ratio (2.6) — `measure_files.py` does this per file.
> 3. **Project the subagent's worst-case load:** `measured input tokens + flagged-rule tokens + start cost + expected output tokens`. The start cost is the median of `token_saver_session_start_range` in the config, or `~54K (assumed)` when nobody measured one. If the **projected total is above ~165K** (it approaches the 200K window, leaving < ~35K of working headroom), the declared model will overflow ("Prompt is too long"). Either term can trip it. A flagged surface ≳ ~110K trips it alone, because the model overflows the instant it reads a plan brief that triggers those path rules. Large measured inputs trip it the same way.
>    - **Project a header estimate at about twice its figure.** Take the expected output and working terms from a task header only when no measurement exists. The header sums Required Context reads, output and working tokens. It leaves out retries, tool results and re-reads. Three runners self-reported 2.1 to 2.3 times their header estimates:
>
>      | Task | Header estimate | Self-reported | Ratio |
>      |------|----------------:|--------------:|------:|
>      | template edits (Opus) | ~102K | 239,536 | 2.3x |
>      | new script plus tests, 3 rounds (Opus) | ~157K | 328,570 | 2.1x |
>      | lab gates plus census re-run (raised to Opus) | ~119K | 246,930 | 2.1x |
>
>    - **The rule-surface trigger alone is not the tier decision.** A task declared for a 200K-window model had a header estimate of ~119K, a fixed overhead of ~54K and a plan-path rule surface of ~48K. The projection was about 221K before any drift, so it already exceeded the window. The ~110K surface trigger did not fire. The task was raised to the 1M tier and used about 247K. On the 200K tier it would have overflowed mid-task and left partial files on disk.
>
>      ```
>      WRONG — the tier follows the declared model and the surface trigger only:
>      task 3: Agent Haiku 4.5, header estimate 119K, rule surface 48K < 110K  ->  dispatch Haiku 4.5
>      actual ~247K  ->  "Prompt is too long" mid-task, partial lab files on disk
>
>      CORRECT — project the real load first, then decide the tier:
>      projection = 119K + 54K overhead + 48K rules = 221K  (> 165K before any drift)
>      observed drift 2.1x-2.3x on the header estimate  ->  raise to the 1M tier and log the raise
>      ```
>
>    - **Carry a turn budget in the spawn prompt of every task.** The first runner hit the 50-turn harness limit with its edits on disk and no Output written. The next two runners had a TURN BUDGET block in their spawn prompts. It said to read by turn ~12, write by turn ~25 and write the Output as soon as verification data exists. Neither hit the limit. §1.17.5 above carries the write-by-turn rule.
> 4. **Raise and log.** In that case, raise the dispatch `model` to the **1M tier** (Opus, or any 1M-window model) for THIS dispatch only, and emit a one-line log — never silent:
>    ```
>    MODEL FLOOR: raised {task-id} {declared}→1M (inputs ~{I}K + plan-path rules ~{R}K + overhead ~{S}K[ (assumed)] + output ~{O}K = ~{T}K > {declared} safe budget ~{B}K)
>    ```
> 5. **Otherwise dispatch verbatim.** If the threshold is NOT tripped, pass the declared `Agent:` model through unchanged — the floor is inert for a small surface.

`scripts/dispatch_model_override.py` decides steps 3 to 5 from the measured terms. It multiplies each figure it reads from the task header by 2. It takes a figure passed with `--input-k` or `--output-k` as measured and leaves it alone.

> [!practice] Self-Deactivating Bridge — Not Permanent
> This floor exists only to keep runners on a 200K-window model (Haiku 4.5; every other current model has 1M) alive while a project still carries a large author-time rule surface scoped to plan paths. Once the project is de-scoped — plugin author-time rules handler-loaded from `references/` (not installed), and any project-local domain rules re-scoped to code paths per `/planwise doctor` — the flagged surface shrinks toward ~0 and the rule-surface term stops tripping step 3. Retiring the bridge removes only that term. The input-size trigger stays, because large measured inputs can still overflow a 200K window. When `--doctor` reports no over-scoped rules, the rule-surface term is already inert.

## 1.20 1M-Exception Dispatch (DELEGATED) — Token Saver

Applies to every DELEGATED task-runner launch, sequential or parallel; uses the same override mechanism as §1.19 above. `scripts/dispatch_model_override.py` also decides the `1M-exception` raise and the `paged-read required` note.

> [!constraint] Raise a `1M-exception`-flagged task to Opus/1M — a COST remedy ONLY
> This guard governs EVERY DELEGATED dispatch — both sequential and parallel task-runner launches (see `handlers/run.md` § DELEGATED Mode) — exactly like the Model-Floor Bridge (§1.19 above) and using the **same override mechanism** — it raises the dispatch `model`, it does NOT rewrite the task file. It is triggered by the task's own flag, not by the plan-path rule surface.
>
> **Effective Token Saver gate.** The `1M-exception` flags were stamped at plan time under whatever Token Saver value was effective for THIS plan — the plan's Master-Plan `Token Saver:` field (`on`/`off`) over the project `context.token_saver` default, resolved via `config_loader.get_effective_token_saver_config(config, plan_override)`. At dispatch time, read that same effective value (the plan's Master-Plan field, falling back to `config.yaml`); when it resolves `false`, no task carries a Token-Saver `1M-exception` and this guard is inert. The runner does NOT re-resolve — it dispatches the flags the plan already baked in.
>
> **When a task is flagged `1M-exception`** (the warning engine sets this in the task header's `Token Budget:` exception field for a single oversized **indivisible** file whose `cost`-reason estimate exceeds a 200K-window runner's budget):
> 1. **Raise and log.** Raise the dispatch `model` to a **1M-window model** for THIS dispatch only when the declared model has a **200K** window (Haiku 4.5) — for such a runner the 1M-exception is the ONLY way an oversized single-file task fits *the window*. Every other current model already has 1M, so its task dispatches on the declared model and logs `1M EXCEPTION: inert for {task-id} {declared} (declared model already has a 1M window)`. Emit a one-line log, never silent:
>    ```
>    1M EXCEPTION: raised {task-id} {declared}→1M (oversized indivisible file — cost-reason Critical, cannot be split)
>    ```
> 2. **Non-flagged tasks dispatch verbatim** on their declared `Agent:` model. The exception is inert for every task the engine did not flag.

> [!constraint] Window ≠ Readability — 1M-Exception Does NOT Fix a `read`-reason Critical
> WRONG — a task's Required Context file is `read`-reason Critical (≥ 256 KiB byte gate, or above the per-Read 25K-token page cap) and the orchestrator routes the dispatch to Opus/1M assuming the larger window absorbs it:
> ```
> read-reason Critical context file  → raise dispatch to 1M  → "the bigger window reads it"  ← FALSE
> ```
> CORRECT — the Read tool's **25K-token page cap** and **256 KiB byte refusal** apply on EVERY model; the Claude 5 tokenizer (Opus, Sonnet and Fable alike) is ~1.31–1.38× heavier than Haiku 4.5's, so it trips the page cap on *fewer bytes* (~65 KB of dense markdown vs ~87 KB for Haiku). The 1M-exception covers **only** a `cost`-reason Critical (a context-window/carrying-cost overflow). It does NOT cover a `read`-reason Critical — the runner takes a read route on its declared model. On a project whose `context.verified_cli_version` is v2.1.296 or later, `allow_large: true` reads a token- or byte-gated file whole; it is not shown to lift the defensive 2,000-line window. Otherwise the runner reads `offset`/`limit` pages or Greps. A split or refactor is advice:
> ```
> read-reason Critical context file  → log `paged-read required` (NOT 1M-exception)  → runner reads it (allow_large on verified v2.1.296+, else offset/limit/Grep) on its declared model
> ```
> The warning engine (Token Saver) does NOT set `1M-exception` for a `read`-reason Critical, and `run.md` MUST NOT infer it. Log such a task with a `paged-read required` note and dispatch it on its declared model — keep the two reasons distinct in the dispatch log: `1M-exception` for `cost`-Critical, `paged-read required` for `read`-Critical.

The routing item goes in the consumer task's Pre-Known flags. A bare "page it" warning invites a partial read, so the item carries four parts:

```
paged-read required: {file}, {N}K tokens measured {YYYY-MM-DD}, over one default 25K Read page.
Heading line map: `## {A}` 1-120, `## {B}` 121-640 (read in slices of at most 400 lines: 121-520, 521-640).
Grep `^## ` first, because line numbers drift. Rebuild the map from that result.
Reference data: do not trim or split. Read every line.
```

## 1.21 Background vs Foreground Gate

Governs whether a DELEGATED task-runner launches in foreground or background. The plugin hook module `hooks/agent-guard.ts` checks every `Agent` call for `run_in_background: true` and tells the orchestrator to dispatch it in the foreground.

> [!constraint] Write-Producing Agents MUST Run in Foreground
> A background subagent's prompt for a permission not pre-approved at launch — including Write, Edit, and Bash — waits for an answer, and in an unattended session nobody answers it. A Bash call whose tool path matches no allow entry waits the same way, and [Part 3 §1.27](agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md) requires spawn-prompt tool paths in a granted form.
>
> WRONG: Launch task-runner in background when it writes output files:
> ```
> Agent(
>   subagent_type: "planwise:task-runner",
>   run_in_background: true,
>   prompt: "Execute task 01..."
> )
> ```
> CORRECT: Ask for the foreground by name — background is only safe for read-only agents:
> ```
> Agent(
>   subagent_type: "planwise:task-runner",
>   run_in_background: false,
>   prompt: "Execute task 01..."
> )
> ```

| Task Produces | Launch Mode | Rationale |
|---------------|-------------|-----------|
| File output (Write, Edit) | **Foreground** | Permissions resolved interactively |
| Shell commands (Bash) | **Foreground** | Bash permission needs interactive approval |
| Read-only research (Explore) | Background OK | No write permissions needed |

**Read the launch mode from the Agent tool result, not from the call.** An omitted `run_in_background` flag ran in the background on 15 of 15 measured spawns (`is_backgrounded: true`), as `agent-orchestration.md` records. The call shape therefore does not fix the mode. The launch result does. A result that reads "Async agent launched" or carries `is_backgrounded: true` means the runner is in the background, whatever the call said. Such a result is not a return: [Part 4](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) §1.30.2 says what to do until the hand-back arrives.

- Record the mode in a Recovery Change Log row at launch.
- Never describe the launch mode in the spawn prompt. The prompt cannot know it, and a wrong claim misroutes the runner.
- Name both return channels in the spawn prompt: the harness hand-back when the runtime offers one, and `SendMessage` to the main session otherwise. [Part 4](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) §1.29.1 binds the wording.
- Gate on disk before reading the status block: the Output headings, the Recovery rows, and `git status` on the write-set.

A runner that backgrounds its own long command stalls too; see the foreground-suite subsection in Part 3 (§1.27.1).

## 1.22 Delegated Mode Anti-Patterns Checklist

Quick-reference checklist for common DELEGATED-mode mistakes; several map to fuller rules elsewhere in this file.

> [!antipattern] Delegated Mode Anti-Patterns
> - **Orchestrator reads Consolidated Context:** Blows context budget; task-runners duplicate the read (full rule: §1.3)
> - **Skip Recovery between tasks (sequential dispatch):** Context compaction loses progress
> - **Skip Recovery reconciliation after a parallel batch:** Context compaction loses the entire batch; status blocks were returned but never persisted (full rule: §1.13)
> - **Combine tasks in one task-runner:** Defeats fresh-context purpose
> - **Launch sequential Task N+1 before Recovery updated:** Compaction loses Task N completion
> - **Allow parallel task-runners to write Recovery:** Last-write-wins races silently drop completion rows (full rule: §1.13)
> - **Orchestrator produces task outputs:** Context accumulates; no fresh budget benefit
> - **Infer DELEGATED at runtime:** Planning should have set this; warn user and re-plan if needed (full rule: §1.1)
> - **Dispatch a sibling with an unswept known-bad gate:** A runner reported a defective gate, and the same command shape sat in an undispatched brief. Sweep the siblings and fix every hit before the next dispatch (full rule: §1.16.6)

---

**Part of a four-file discipline:** [Part 1 — Foundations and Dispatch-Prompt Construction](agent-orchestration-delegated.md) (§1.1–§1.13) · [Part 3 — Cross-Cutting Dispatch Discipline](agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md) (§1.23–§1.28) · [Part 4 — Delivery, Liveness and Remediation](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) (§1.29–§1.32)

*Originally extracted from [`agent-orchestration.md`](agent-orchestration.md) §11-§12; §1.19–§1.22 folded from `handlers/run.md`'s Delegated Execution Protocol (2026-08-10). Split into three topical parts (2026-09-06) because the combined text exceeded the Read-tool page cap; section numbers were frozen across the split.*
*Cross-reference: [agent-orchestration.md](agent-orchestration.md), [agent-authoring.md](agent-authoring.md), [skill-authoring.md](skill-authoring.md)*
