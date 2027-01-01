---
description: What expires between authoring a plan and dispatching it — the six surfaces a stale premise hides on, quantifier-to-enumeration drift in prerequisites, why a prerequisite-COMPLETE gate re-validates nothing, the Depends On / Required Context split, the sibling-sprint sweep, why a re-measure instruction needs a threshold and an action, and how a router classifies every literal in a routed flag as a decision or a measurement (re-measure the cheap, de-anchor the expensive), why a requirement derived from an unbuilt upstream artifact is tagged and grepped against the shipped artifact at dispatch, why a brief's class-defect count is re-measured over the adjacent directories the class can move to, and why a user-run probe sheet pins the expected build at its head, stops when a launch's banner differs, and treats the first run on a new build as a re-verification of the design, and why a doc section that narrates a pending decision is re-synced by the task that wrote it once the decision lands (swept with `Grep` for the escalation phrase over that task's own prior write-set), and why a claim true when recorded and false when consumed is re-measured by its recorder at the end of the recorder's own work (a section append updates every self-count in the file, swept by the spelled cardinality word, a session commits before setting Session Status COMPLETE, and an absence gate re-measures its own denominator at execution time), and why a writer outside the plan changes its inputs before dispatch (a sibling plan, a hook or deny entry added after scaffold, an upstream session closed with no commit), and why the repository's merge styles are read before a merge is pinned. Consult at Phase 1, before dispatching any session authored earlier or held behind a gate.
consult-when: Dispatching a plan authored earlier or held behind a gate — the six surfaces a stale premise hides on, and the reconciliations a resolving dependency graph cannot perform, and classify every literal in a routed flag as a decision or a measurement (re-measure the cheap, de-anchor the expensive), tag a requirement derived from an unbuilt upstream artifact and search the shipped one for it with `Grep`, and re-measure adjacent directories at CONFIRM, and pin the expected build at the head of a user-run probe sheet of an auto-updating tool (stop on a changed banner, re-verify the design on the first run of a new build), and re-sync a doc section that narrates a pending decision in the task that wrote it once the decision lands, and sweep a file's self-counts after a section append, commit before setting Session Status COMPLETE, and re-measure an absence gate's denominator at execution time, and re-read sibling-plan commits, hooks, deny entries and the upstream commit pin of a held plan, and resolve each upstream Output by task-id prefix (`dispatch_preflight.py upstream`)
paths: {planwise_root}/{plans_dir}/**
---
# Dispatch Preflight — Claim Expiry (What Aged Between Authoring and Dispatch)

**Purpose:** A gate validates a session against its *stated* premise, and the premise is upstream of every gate. Deferral accrues expiry, and **the waiting is invisible, because nothing re-runs when the gate finally clears.** This file governs what a session re-takes at Phase 1, before it dispatches anything.

**Read this when** a plan was authored before today's dispatch — held BLOCKED behind an external event, scaffolded many sprints in one pass, or waiting on an upstream that has since closed.

Two neighbouring rules own machinery this file builds on and does not restate. [`scaffolding-hygiene.md`](scaffolding-hygiene.md) §12.5 governs re-measuring **gate-bound figures** at preflight — the figures a gate's predicate compares against. §12.3 governs re-deriving a **state-asserting row** at scaffold close. This file covers what neither reaches: the premises that live on surfaces no gate reads, the reconciliations a resolving dependency graph cannot perform, and (§12) the claims that expire inside one run between their recording and their consumption. Section 13 covers the inputs a writer outside the plan changed. [`read-confirm-act-protocol.md`](read-confirm-act-protocol.md) §1.4 governs the inherited *flag* specifically.

## Table of Contents

- [1. A Held Plan Re-Takes Every Measurement It Asserts, at the Moment the Gate Clears](#1-a-held-plan-re-takes-every-measurement-it-asserts-at-the-moment-the-gate-clears)
- [2. Quote the Edge, Then Enumerate — Never Enumerate Instead of Quoting](#2-quote-the-edge-then-enumerate--never-enumerate-instead-of-quoting)
- [3. A Prerequisite-COMPLETE Gate Is a Completion Gate, Not a Re-Validation Gate](#3-a-prerequisite-complete-gate-is-a-completion-gate-not-a-re-validation-gate)
- [4. `Depends On` and `Required Context` Are Two Different Assertions](#4-depends-on-and-required-context-are-two-different-assertions)
- [5. Sweep Sibling Sprints That Closed On or After Your Scaffold Date](#5-sweep-sibling-sprints-that-closed-on-or-after-your-scaffold-date)
- [6. A "Re-Measure at Dispatch" Instruction Without a Divergence Action Is a No-Op](#6-a-re-measure-at-dispatch-instruction-without-a-divergence-action-is-a-no-op)
- [7. A Routed Flag Carries Decisions and Measurements: Classify Every Literal, Re-Measure the Cheap, De-Anchor the Expensive](#7-a-routed-flag-carries-decisions-and-measurements-classify-every-literal-re-measure-the-cheap-de-anchor-the-expensive)
- [8. A Requirement Derived From an Unbuilt Upstream Artifact Is Tagged, Then Grepped Against the Shipped One at Dispatch](#8-a-requirement-derived-from-an-unbuilt-upstream-artifact-is-tagged-then-grepped-against-the-shipped-one-at-dispatch)
- [9. A Class Defect Migrates Across a Brief's Scope Boundary: Re-Measure the Adjacent Directories at CONFIRM](#9-a-class-defect-migrates-across-a-briefs-scope-boundary-re-measure-the-adjacent-directories-at-confirm)
- [10. A User-Run Probe Sheet Pins the Build at Its Head, and the First Run on a New Build Re-Verifies the Design](#10-a-user-run-probe-sheet-pins-the-build-at-its-head-and-the-first-run-on-a-new-build-re-verifies-the-design)
- [11. A Doc Section That Narrates a Pending Decision Is Re-Synced by the Task That Wrote It](#11-a-doc-section-that-narrates-a-pending-decision-is-re-synced-by-the-task-that-wrote-it)
- [12. A Claim True When Recorded and False When Consumed: Self-Counts, Uncommitted Exits and Absence-Gate Denominators](#12-a-claim-true-when-recorded-and-false-when-consumed-self-counts-uncommitted-exits-and-absence-gate-denominators)
- [13. A Writer Outside the Plan Changes Its Inputs: Sibling Plans, Hooks, Repository Settings and Upstream Commit Pins](#13-a-writer-outside-the-plan-changes-its-inputs-sibling-plans-hooks-repository-settings-and-upstream-commit-pins)

---

## 1. A Held Plan Re-Takes Every Measurement It Asserts, at the Moment the Gate Clears

> [!constraint] This is a numbered step of the pre-dispatch gate, never a note
> A plan authored for immediate execution has near-zero expiry. One held behind an external event accrues expiry proportional to how long it waits. Nothing re-runs when the gate clears, so the re-take must be a step that executes.

Expired facts sit **outside** task execution steps, so a re-derive instruction in every brief does not reach them. Use this list of surfaces as the checklist: success criteria, Required Context rows and tables, a Prerequisites block and its gate callout, a Dependencies row, a task step's "expect at least" list, a Recovery flag table, and a Context Boundary note.

**A task file is not the only thing that expires.** A success criterion naming a file is a premise. A gate specification naming a source is a premise. A Required Context row describing what a section contains is a premise. A downstream-consumer list asserting a session is still in the future is a premise. None of them reads like a "brief", and each fails differently:

- A stale criterion is unsatisfiable at closeout.
- A stale Required Context row silently mis-scopes a read.
- A stale consumer list spends real effort drafting for sessions that already finished.

> [!constraint] The re-take is a gate step over every surface, not a sentence in the briefs
> WRONG — every brief says "re-derive", and the surfaces outside the steps keep their authoring-time values:
> ```
> briefs:            "re-derive before use"        # sweep for pre-committing phrasing: zero hits
> success criterion: a binding "quoted from the live handler"   # the binding had moved to a reference section
> ```
> CORRECT — a numbered pre-dispatch step re-takes each surface on the checklist:
> ```
> Step 0.N: re-take success criteria, Required Context rows, Prerequisites, Dependencies rows,
>           consumer lists and line counts; correct every copy before dispatch
> ```

**Adding another "re-derive this" sentence to the briefs changes nothing.** What is missing is a step that *runs*.

### Four obligations

Each carries its threshold and its action, per §6.

1. **Stamp every measured figure with its measurement date and name its source command.** Stamp it inline, and for a figure read from a git-tracked subject, add the commit sha it was read at. A Required Context table has three stamps of its own. The one `**Measured:**` footer under the table stamps each row the write-back prices. It names no commit sha, because the write-back prices the files as they are on disk. A command row takes its date from its `Dry-run` record. Any other row carries its own stamp. The refresh pass then finds the stamps by `Grep` rather than by reading. No threshold applies — this is an authoring rule, not a measurement. Check 44 in `scripts/lint_gate_checks_dispatch.py` flags a Required Context row that states a measured figure and has none of these stamps. In a session not yet started, it also reports a missing file on a row with no `(plan-time estimate)` flag, and a flagged row whose file now exists.
2. **Enumerate the expiring surfaces explicitly**, using the checklist above. **Threshold:** any surface whose re-take disagrees with the recorded value. **Action:** correct it in every copy together, record the cause rather than only the new value, and where the disagreement touches a success criterion or a gate specification, revise that criterion **before dispatch** — not at closeout, where it is unsatisfiable.
3. **Re-derive conclusions, not just counts.** A conclusion can survive by coincidence on different evidence, and a sibling claim can be refuted because the defect it named was fixed. **Threshold:** the re-derived conclusion differs from the recorded one, in any direction. **Action:** revise the plan before dispatch. Do not annotate the old conclusion and proceed.
4. **A downstream consumer's existence is a measurement too.** Before drafting a coordination flag, check its target is still a future session. **Threshold:** the named consumer has already completed. **Action:** do not draft the flag. Route the observation to the genuine consumer, or record it as discharged with the date the target closed.

> [!constraint] A figure carries its date and its source command
> WRONG — a bare corpus count in a Prerequisites block:
> ```
> 2 active lessons… 18 active items
> ```
> CORRECT — the count with the date and command that produced it, so the refresh pass finds it:
> ```
> 8 active lessons, 36 active items (measured <date>, <source command>)
> ```

---

## 2. Quote the Edge, Then Enumerate — Never Enumerate Instead of Quoting

> [!constraint] A prerequisite is a derived artifact, and restating a quantifier as an enumeration is a lossy derivation
> WRONG — the quantifier restated as the sprint set that existed at authoring time:
> ```
>   **Sprints 01–06 ALL COMPLETE** (edge X) — verify each Sprint Signoff verdict PASS.
>      ← the edge said "all". Sprints 08, 10 and 11 were dropped silently.
>      ← the citation certifies a narrowing the source does not contain.
> ```
> CORRECT — the derivation stays visible and re-checkable on the line itself:
> ```
>   X = all→ES7  ⇒  {ES1…ES6, ES8, ES10, ES11}
>      ← a reader can falsify the enumeration against the edge without leaving the line.
> ```

The citation is what makes it dangerous. Written as a bare list, `Sprints 01–06` invites the question *"why those?"*. Written with the edge name attached it reads as already reconciled, and a reader's natural verification — *does the plan say that edge exists?* — returns yes.

Three rules follow.

- **The two forms agree only at the instant of authoring.** A quantifier keeps tracking the set. An enumeration freezes it.
- **When an edge names a quantifier (`all`, `every`, `any`), treat the enumeration as expiring.** Re-derive the member set at Phase 1 whenever new members have been scaffolded since. `scripts/dispatch_preflight.py prereq --sprint-plan <file>` checks a quantified prerequisite against the Sprint-NN folders of the plan folder that holds the plan. It reads only the sprint-level lines under the plan's `## Prerequisites` heading, and no line elsewhere in the plan.
- **Add the reconciliation to plan review explicitly.** For every prerequisite citing a graph edge, re-derive the edge's member set and diff it against the stated list. This is mechanical and cheap, and no existing review check covers it — prerequisites are treated as premises rather than as derived claims.

### The same expiry lands on what the session publishes

- **A sprint that publishes "final" anything owes a freshness predicate, not a prerequisite.** "Runs last" is meaningful only relative to a set. State the validity condition so that reordering makes the staleness self-announcing.
- **When such a sprint is suspended mid-flight, re-label its outputs at suspension time, with the void scope enumerated** (which files, which counts). A delta report authored as *the gate* for the next session, and left labelled that way, hands that session an expired claim wearing a gate's name.

> [!constraint] A published "final" figure states the condition it holds under
> WRONG — the figure claims finality relative to a set nobody named:
> ```
> these counts are final (this sprint runs last)
> ```
> CORRECT — the validity condition travels with the figure:
> ```
> these counts are final iff no sprint lands after this session
> ```

---

## 3. A Prerequisite-COMPLETE Gate Is a Completion Gate, Not a Re-Validation Gate

> [!constraint] "Prerequisite COMPLETE" answers a question nobody was worried about
> It establishes that the upstream finished and its outputs exist. The actual risk — that what the upstream *found* invalidates the downstream plan — is untouched by it, and the green checkmark feels like clearance.

**Diligence alone will not fix this.** The context boundary forbids the orchestrator from reading upstream outputs, so it is the one actor guaranteed not to see that its own plan has gone stale.

> [!constraint] Re-read what the upstream found, not only that it finished
> WRONG — the gate checks completion and dispatches:
> ```
> upstream sprints: COMPLETE; discovery documents: all exist  -> dispatch as authored
> ```
> CORRECT — the gate re-reads the upstream findings against the plan and records the outcome:
> ```
> re-read the upstream routing table against this session's tasks -> hypotheses with no owning task?
>   -> revise before dispatch; write "confirmed unchanged" when nothing moved
> ```

### Five application rules

1. **Put the re-validation gate in the file the executor is required to read.** Under delegated execution that is the orchestration file, with an explicit statement that the context boundary is suspended for this one read. A warning placed anywhere else does not fire. Only the one positioned in the execution path does.
2. **Make "confirmed unchanged" an artifact.** Require the outcome written down either way. An empty record is indistinguishable from a re-read that never happened, and a resuming session cannot tell the difference.
3. **State the gate as an action with a named input.**
4. **Author upstream findings in checkable form.** A routing table with an owner column per hypothesis makes staleness countable. The same information as narrative advice is a judgement call under time pressure.
5. **Expect the revision to change the task count, not just the task contents.** Where an upstream finding says an entire class of question is unanswerable by the authored apparatus, widening existing tasks cannot fix it. A gate phrased as "expect scope to change" under-prepares for that.

**Preserve identifiers across the revision** wherever anything downstream cites them.

> [!constraint] A gate names its action and its input
> WRONG — the gate reads as context:
> ```
> This decomposition is provisional.
> ```
> CORRECT — the gate is executable:
> ```
> Re-read X against Y and revise before dispatch.
> ```

---

## 4. `Depends On` and `Required Context` Are Two Different Assertions

`Depends On` says a task cannot start until another finishes, and preserving task numbers keeps it true. `Required Context` says specific files hold the evidence a task needs, and a new sibling task that produces new evidence falsifies it, whatever the numbering. A dependency graph that still resolves therefore says nothing about Required Context. **When an upstream moves, re-derive both.**

[`dispatch-mandate-routing.md`](dispatch-mandate-routing.md) § "A Repair Is Not Delivered Until Its Consumer Can Reach It" holds the check spec: name each new upstream output in the consumer's Required Context by explicit path, and reconcile the `Outputs/` listing against the Required Context rows. On the receiving side, `scripts/outputs_coverage.py named --side receiver --outputs <upstream Outputs dir> --tasks <your task files>` runs that reconciliation.

The receiver check covers one direction. It lists files that no row names. The other direction is a row that names no file. The scaffolder wrote the row before the producing task chose its final file name, so the two can differ. `python -B <plugin>/scripts/dispatch_preflight.py upstream --candidate <task file> --plan-root <plan root>` reports that direction. It resolves each Required Context `Outputs/` path by its task-id prefix in the live listing. One hit prints `drift`: pass the live name in the spawn prompt and log the drift in Recovery. No hit prints `missing`: the dependency is unmet, so HALT and report. Two or more hits print `ambiguous`: report them and never pick one.

**For the sender.** Recording the revision in your own Recovery is necessary and not sufficient. Your closeout owes every downstream session a flag naming which **output files are new, by path**, and which downstream **deliverables or questions now depend on them**. "We went from 4 tasks to 6" is not that flag. If you preserved numbering to protect the dependency graph, say so *and* say that Required Context is the thing you did not protect.

> [!constraint] The step-zero gate re-derives both assertions
> WRONG — the receiver checks only the dependency graph:
> ```
> step zero: Depends On resolves; numbering 1–4 preserved  -> dispatch
> ```
> CORRECT — the receiver also reconciles the upstream output directory against its Required Context:
> ```
> step zero: Depends On resolves
>            every file in the upstream Outputs/ is named by a Required Context row?  -> no -> add the row before dispatch
> ```

### 4.1 Resolve an Upstream Output by Its Task-Id Prefix, Never by the Scaffolded Name

The scaffolder names Outputs that do not exist yet. The producing task picks the final name when it writes the file, and nothing reconciles the two names. Match on the task-id prefix, never on the full scaffolded name, because the full name is the part that drifts. The command prints one line per path and exits 1 on any line that is not `resolved`. It cannot see an Output named in prose or by a glob, a path outside Required Context, or changed content under an unchanged name.

WRONG — pass the scaffolded name through to the runner:
```
Required Context: Outputs/{ABBREV}-S04-02-09-DecisionRecordAndSweep.md   # does not exist
```
CORRECT — resolve each upstream Output by its task-id prefix before the dispatch:
```
python -B <plugin>/scripts/dispatch_preflight.py upstream --candidate <task file> --plan-root <plan root>
# drift: Outputs/{ABBREV}-S04-02-09-DecisionRecordAndSweep.md -> <session>/Outputs/{ABBREV}-S04-02-09-DecisionRecord.md
# pass the live name in the spawn prompt, and log the drift in Recovery
```

---

## 5. Sweep Sibling Sprints That Closed On or After Your Scaffold Date

This is a third Phase-1 preflight source, alongside the sprint plan's Carried-Forward section and the orchestration's own flag block.

> Sweep sibling sprints whose session closed ON OR AFTER this session's scaffold date. Read their Recovery `Files Modified` and `Key Findings`. For each file they touched that intersects this session's edit set OR any sweep surface a task declares, derive the fact and route it into the affected task files as an orchestrator-measured preflight entry — labelled as such, distinct from an upstream-routed flag.

**Threshold and action, per §6.** The threshold is any intersecting file. The action is to route the derived fact into every affected task file before dispatch, and — where the fact changes a gate's expected value — to restate that expected value in the task file itself, not merely to note the change. `scripts/dispatch_preflight.py siblings --since <scaffold date> --recoveries <sibling Recovery files> --edit-set <file>` compares the sibling `Files Modified` lists against the edit set you pass. Include the read and sweep surfaces in that set.

**The two-hop flag model cannot cover this.** A sprint that closes between your scaffold and your dispatch has changed your inputs without owing you a flag.

**The intersection test is not just "files we both edit".** It must include **files a task will only read or sweep**, because no Cross-Sprint File Touches table lists a file nobody declared as shared.

Two supporting practices:

- **State the expected value, not just the command, for a cross-sprint gate.**
- **Label orchestrator measurements distinctly from routed flags.** A runner treats an upstream flag as validated context not to re-derive, and a sweep that echoes the orchestrator's numbers is not independent.

> [!constraint] A cross-sprint gate states the value it expects
> WRONG — the gate merely records a value, so it cannot fail:
> ```
> 1 = not yet landed; 0 = landed
> ```
> CORRECT — the gate states the expected value:
> ```
> Expect 0, the sibling landed it
> ```

A sibling plan is outside this sweep. §13.1 covers it.

---

## 6. A "Re-Measure at Dispatch" Instruction Without a Divergence Action Is a No-Op

> [!constraint] It reliably produces a measurement and reliably changes nothing
> Without an action clause the runner has no licence to act, so it does the only thing it can: absorbs the divergence and mentions it at the end, too late to change any decision.

Every re-measure instruction needs all three parts:

| Part | Example |
|---|---|
| The measurement | `re-measure the pull count at dispatch` |
| The **threshold** | `if >10% off the projection` |
| The **action** | `re-roll the token estimate AND the output-file budget derived from it, and report the new figures in your status block before authoring` |

**When a divergence-action clause exists on some siblings and not others, that is a defect, not a style difference.** `Grep` the sibling set for the clause and normalize it. Check 45 in `scripts/lint_gate_checks_dispatch.py` flags a re-measure instruction that has no threshold clause and no action clause.

This section binds §1 and §5 of this file, and both carry their threshold and their action inline. A rule that prescribes re-measurement without them would ship the exact defect it records.

> [!constraint] The instruction names its measurement, its threshold and its action
> WRONG — the measurement alone:
> ```
> Task 2: <!-- Register rows (projected) — re-measure at dispatch. -->
> ```
> CORRECT — all three parts, on every sibling:
> ```
> Task 2: <!-- Register rows (projected) — re-measure at dispatch, re-roll if >10% off. -->
> ```

---

## 7. A Routed Flag Carries Decisions and Measurements: Classify Every Literal, Re-Measure the Cheap, De-Anchor the Expensive

> [!constraint] A flag's decisions route verbatim. A flag's measurements expire on their own
> The orchestrator's protocol routes a validated flag as context and does not re-derive it. That protection covers the flag's decisions. It does not cover a measurement the flag happens to carry. A count, a byte offset, a line number, a wall time and a file inventory expire through a change made in another file, in another session, by another agent.
>
> [read-confirm-act-protocol.md](read-confirm-act-protocol.md) §1.4.C is the receiver side: every inherited value is expired. This section is the router side. [scaffolding-hygiene.md](scaffolding-hygiene.md) §12.5 owns gate-bound figures and is not restated here.

**First example, a test count.** At the close of one session a flag said the proven invocation gave "29 passed / 5 skipped". The next session's preflight routed it verbatim into three briefs as "Step 3's expected tests line reads `tests (ok: 29 passed, 5 skipped)`". The first runner measured the pre-task default tier and got 38 passed / 5 skipped before any edit. The gap predated the session. Six test modules existed that the flag's author had not counted, and the author had quoted an earlier run, not the closing run. A runner that trusted the brief would have reported a defect against correct work, or shrunk the suite to 29.

**Second example, a corpus count.** A closing session measured a corpus on a morning: 238 item files, 50 active and 188 archived. The next session's evening preflight routed the figures as orchestrator-validated context marked "do NOT re-derive". The runner's dry run reported 376 items (183 open, 193 closed). The orchestrator first suspected the scanner. One file count settled it: 185 and 193 files in the two directories. `git log --since=<date> --diff-filter=A` then showed 140 files added by that day's commits. A batch harvest had landed between the two readings.

> [!constraint] Route the decision, and re-anchor or de-anchor the number
> WRONG — route the flag's number as the expected value, and route a morning measurement as validated context in the evening:
> ```
> Flag:  "proven invocation -> 29 passed / 5 skipped"
> Brief: "Step 3's expected tests line reads `tests (ok: 29 passed, 5 skipped)`"
> # Runner measures 38 before its first edit. The brief now asserts a false number.
>
> 1. Corpus facts the scanner will meet: 238 item files (50 active / 188 archived). Do NOT re-derive.
> ```
> CORRECT — route the decision and de-anchor the number, and re-measure at dispatch and route the number with its provenance:
> ```
> Flag:  "proven invocation -> path argument carries scope; $0 depends on X and Y"
> Brief: "Step 3 records the observed count and asserts on scope: zero node IDs
>         outside <tests-dir>/. The last recorded count was 29
>         (<session>, <date>); a different figure is data, not a defect."
>
> 1. Corpus measured at this session's dispatch (<date> evening, `ls <dir>/*.md | wc -l`,
>    `ls <dir>/Archive/*.md | wc -l`): 376 items (183 / 193). The earlier morning count was 238;
>    140 files landed in today's commits between the two readings.
> ```

### Five rules for the router

1. **Classify every literal in a flag as a decision or a measurement.** A decision routes verbatim: which invocation, which path argument, which `$0` condition. A measurement gets rule 2 or rule 3.
2. **Re-measure a cheap anchor at preflight.** Do it in the orchestrator's own window, when the command is read-only and finishes in under a minute (`--collect-only -q | wc -l`, `wc -l`, `grep -c`, `ls | wc -l`). Route the fresh figure with today's date and the earlier figure as history.
3. **De-anchor an expensive anchor.** When re-measuring costs a dispatch, route the number as history ("last recorded N on DATE"). Route the assertion as a property: scope, membership or presence. Never route the assertion as the number.
4. **Write every routed figure with its date and its source command.** "238 files (measured `<date>` morning, `ls <dir>/*.md`)" tells the reader how to refresh it. "238 files" tells the reader to trust it. The sender of a flag has the mirror duty: name the run the count came from, and its date.
5. **When a runner's number disagrees with a routed number, count before diagnosing.** One file count settles whether the scanner or the figure is wrong. Read the commit log afterwards to explain the movement.

**Applies to** any `Pre-Known Cross-Task Coordination Flags` block carrying a pass count, a file count, a line count, an offset, a wall time or a token estimate. Test-suite sizes are the common case, because a suite grows through every session that touches its tree. Corpus sizes are the second, because a concurrent session can add a batch in one commit.

> [!constraint] A routed figure carries its date and its source command
> WRONG — the figure alone tells the reader to trust it:
> ```
> 238 files
> ```
> CORRECT — the figure with its provenance tells the reader how to refresh it:
> ```
> 238 files (measured `<date>` morning, `ls <dir>/*.md`)
> ```

---

## 8. A Requirement Derived From an Unbuilt Upstream Artifact Is Tagged, Then Grepped Against the Shipped One at Dispatch

> [!constraint] A decision row is a claim about a future artifact. Once the artifact ships, the two records are independent
> A row in a Decisions table records what its author believed at planning time. When the implementing plan ships, the decision's wording and the artifact's behaviour are two separate records. Only one of them is what a downstream task's success criterion is measured against.
>
> A task whose acceptance is "matches the upstream tool's output" turns every other content requirement on the same artifact into a claim about that tool. Each such claim is one `Grep` of the tool away from being verified or refuted.

> [!constraint] Tag the requirement, then check it against the tool before dispatch
> WRONG — the task text is the decision verbatim, and the success criterion measures the tool:
> ```
> Step 2: derive the seed from the generator; diff MUST be empty       <- measures the tool
> Step 7: keep `## Dependencies`, marked as generated from `blocks:`   <- restates the decision
> SC:     `## Dependencies` present and generated                      <- the tool never emits it
> ```
> CORRECT — the requirement carries its provenance, and the orchestrator checks it against the tool before dispatch:
> ```
> Step 7 (per <decision> — verify against <generator> before dispatch): `## Dependencies` generated from `blocks:`
> Orchestrator, Phase-1 READ:  Grep 'Dependencies' <generator> -> no section emitted; blocks -> a column
>                              -> structural finding -> Option A: seed = generator output; decision wording routed for amendment
> ```

Three rules follow.

1. **Tag at scaffold time.** Tag every requirement that depends on an unbuilt upstream artifact with the decision it derives from ("per `<decision>`, generated"). The tag lets the dispatching orchestrator find the claims that need re-checking.
2. **Grep at dispatch time, before CONFIRM.** Search the shipped artifact for each tagged requirement. The cost is one search per requirement, and it turns a guaranteed FAIL into a scope decision before the first dispatch.
3. **Route a departure to every downstream session.** When the implementing plan departs from a locked decision, route the departure as a flag to every downstream session scaffolded from that decision, and amend the Decisions table. Routing it only to the session whose runtime would notice misses the session whose task text already assumed the decision.

**Applies to** any task scaffolded before the artifact it verifies exists. The decision was honest when written and the implementation moved afterwards. This differs from a decision that knowingly expires a downstream criterion. There, the check belongs at the decision. Here, it belongs at dispatch. §4 ("`Depends On` and `Required Context` Are Two Different Assertions") splits what a task needs from what it merely reads. A tagged requirement is a third kind: a claim about an artifact that did not exist when the task was written.

---

## 9. A Class Defect Migrates Across a Brief's Scope Boundary: Re-Measure the Adjacent Directories at CONFIRM

> [!constraint] A baseline count is taken inside a boundary at a date. The class does not respect the boundary
> When items move between directories, a defect moves with them. A re-measurement confined to the brief's own glob reports the class as shrinking while it has only relocated. A "re-enumerate at execution" instruction is correct and insufficient, because it re-runs the same scope.

A brief said 51 of 118 active backlog items lacked frontmatter, measured on `<date-1>`. It scoped the enumeration to `<backlog>/BB-*.md`. The brief was careful. It told the runner to re-enumerate and to treat a different count as a finding.

Twenty-four days later the same command returned 6. The 51 had not been repaired. Forty-five of them had been archived, and `<backlog>/Archive/` now held 53 frontmatter-less files in a directory the brief never named. The literal scope would have backfilled 6 files and reported a clean gate.

A later task strips the body `**Status:**` line corpus-wide. It assumed the first task had given every stripped file a `status:` key. On 53 archived files that strip would have deleted the only status record they had. The existing drift command (`frontmatter != body` over the archive) would then have read clean, because both sides were empty. The orchestrator caught it by running the enumeration over the adjacent directory during CONFIRM, before any dispatch. Three of the session's five scope-expansion decisions came from measurements taken outside the briefs' named directories.

> [!constraint] Re-measure every directory the class can occupy, then reconcile the movement
> WRONG — re-measure inside the brief's glob and accept the smaller count:
> ```
> for f in <backlog>/BB-*.md; do ...; done | wc -l     # 51 -> 6: "the class shrank"
> ```
> CORRECT — re-measure every directory the class can occupy, then reconcile:
> ```
> active:   6      archived: 53      total: 59 (brief said 51 — the set moved, and grew)
> -> Option A / Option B gate before the first dispatch; the later task's precondition re-derived from 59, not 51
> ```

Three rules follow.

1. **Widen the enumeration at CONFIRM.** Run the brief's enumeration over every directory the class can legally live in, not only the one the brief names. [read-confirm-act-protocol.md](read-confirm-act-protocol.md) §1.4.A ("enumerate the input set") states the duty. This rule says what the set includes. For a backlog corpus it is the active directory and its archive. If the count fell inside the boundary, the first question is where it went, not whether the work shrank.
2. **Check downstream assumptions against the widened count.** Do it before dispatching the first task. A later task whose scope is wider than an earlier task's, but whose brief assumes the earlier task covered it, is where a scope gap turns into data loss.
3. **Ask whether the after-state is reachable by deletion.** A gate whose two sides can both be empty passes on destruction. A drift command counts disagreements, and two absent values do not disagree. [gate-denominator-integrity.md](gate-denominator-integrity.md) covers the gate with an empty denominator. Before trusting a before-versus-after proof, ask whether the after-state could be reached by deleting the subject rather than repairing it.

**Applies to** any brief whose baseline count was taken on a tree that has since had items moved, archived, split or promoted between directories. That covers backlog and lessons corpora, plan trees with `Archive/` folders, and any migration whose "remaining" set is measured by a glob.

---

## 10. A User-Run Probe Sheet Pins the Build at Its Head, and the First Run on a New Build Re-Verifies the Design

> [!constraint] A version-era claim expires the instant the tool updates, and an auto-updating tool can do that between two lines of one sheet
> A design's declarations, refusal strings, surface counts and type assumptions are inherited claims, each keyed to one build. None of them carries a check that the build is still the one it describes. An auto-update in the middle of a sheet is a stop condition, not a footnote.

A probe sheet asked the user to launch an auto-updating CLI three times in a row. The banner of launch one read `v<N>`. The banner of launch two, minutes later, read `v<N+1>`. The design had been measured on the build before both.

The new build differed from the design's reference by 218 diff hunks. A first type-check against regenerated declarations found 8 mismatches, including a design assumption the new API no longer supports. The design's counted surface was 24/42/33 names on the design build and 32/45/33 on the new build. The sheet had recorded a version pin at grade time. That pin named the build on disk after the launches, not the build that answered launch one.

> [!constraint] Name the expected build, check it on every launch, and stop on a difference
> WRONG — the version is recorded once, at grade time, from whatever build happens to answer:
> ```
> <cli> --version    # pin value (run after the launches)
> ```
> CORRECT — the expected build is named, every launch's banner is checked against it, and a change stops the sheet:
> ```
> # Expected banner on EVERY launch: <cli> v<X.Y.Z>
> # A different version on any launch -> stop, report the two banners, do not run the next launch.
> # Before grading on a new build: re-extract declarations, re-run the type check,
> # re-count the surface, diff against the design.
> ```

Three consequences follow.

1. **Pin the build at probe start and make the sheet check it.** The sheet does not say "record the version at grade time". It names the expected value, prints the version on the first line of every launch, and stops the run before the next launch if the banner differs.
2. **Treat the first run after a version change as a re-verification of the design, not as the probe.** Re-extract the declarations, re-run the type check, re-count the surface, and diff each against the design's stated values before grading anything. In the measured case the 218-hunk diff and the 8 type-check mismatches were the real result. The answer the probe was written to collect was secondary.
3. **Freeze the binary for a lab that measures a tool's behaviour, or accept that every sheet re-pins.** A lab cannot share a binary with a workflow that updates it silently. Where the binary cannot be frozen, the first launch of every sheet is a version gate.

**Identity point.** A pin file read after the fact records the build at pin time, not the build that ran each launch. When a sheet has more than one launch, record the banner per launch. [measure-artifact-identity.md](measure-artifact-identity.md) § "Treat a Disputed File Reading as a Question About Which Artifact Was Read" governs the copy-and-instant side of the same problem.

**Applies to** any sheet, probe or lab run by a person against a tool that updates itself, and to any design whose counts or signatures were measured on one build and consumed on another. §1 ("A Held Plan Re-Takes Every Measurement It Asserts, at the Moment the Gate Clears") covers the same expiry for a held plan. This section covers the case where the expiry lands inside a single run. [verify-against-shipped-artifact.md](verify-against-shipped-artifact.md) § "A Declared API Drifts Between Builds: Regenerate the Declarations and Type-Check on Every Build Change" carries the type-check step.

---

## 11. A Doc Section That Narrates a Pending Decision Is Re-Synced by the Task That Wrote It

> [!constraint] A doc section drafted to describe an in-flight decision is a snapshot of a state expected to change
> Nothing marks the section for a re-visit once the state changes. The task that wrote the narration is the one that knows it is conditional. A downstream task has no way to tell "this reads as final" from "this was true when written".

A resume that applies the decision is often scoped to the file that encodes it. The doc sections the same task wrote keep narrating the pending state, and a closeout that quotes them carries the superseded value into the permanent record.

> [!constraint] When a decision lands, sweep every doc section the deciding task itself wrote that narrated the pending state
> WRONG — resolve the decision but scope the fix to only the file that encodes it:
> ```
> Resume scope: <test file> only (the constant + its comment)
> # <doc-a> section still says "escalated, not resolved" — a downstream reader,
> # or a downstream task quoting it, now has an internally inconsistent picture.
> ```
> CORRECT — sweep the narration in the same resume:
> ```
> Resume scope: <test file> (the constant + its comment)
> Resume scope (same round or an immediate follow-up): every doc section THIS task already wrote
>   that describes the decision as pending — Grep the task's own prior edits for the escalation language.
> ```

Two operative points follow.

- **The task that authors a decision-pending doc section owns re-syncing it once the decision lands.** That holds even when the resolution happens in a different resume round with a narrower write-set. Do not assume a downstream consumer will catch the staleness. It will quote the doc's prose as ground truth.
- **A downstream "quote, never run" task is the shape most exposed.** A closeout is the usual case. Its whole contract is trusting an upstream output file or doc section verbatim, so it has no mechanism to notice the source went stale between writing and quoting.

**The mechanical step.** When a resume resolves an escalation, the resume brief lists the escalation phrase. The orchestrator runs `Grep` for that phrase over the task's own prior write-set before it marks the resume complete. A hit is a narration to re-sync, not a quote to preserve.

**Applies to** any doc, report or recovery section written while a decision, escalation or ceiling was open. The section "The same expiry lands on what the session publishes" under §2 covers the freshness predicate a published "final" figure owes. This section covers the prose a task writes about a state it expects to change.

---

## 12. A Claim True When Recorded and False When Consumed: Self-Counts, Uncommitted Exits and Absence-Gate Denominators

Three classes follow, one per scale: a file's claim about itself (§12.1), a session's claim about the repository (§12.2), and a gate's claim about a tree (§12.3). §12.4 states the obligation they share. The earlier sections cover expiry across a held gate. These classes expire inside one run, with no gap to re-measure across.

### 12.1 A Section Append Is an Edit to Every Self-Referential Claim in the File, Not Only the ToC

An append task that names only the new section and its ToC entry can pass every After-gate while the file still counts itself wrong. The ToC is the zone everybody remembers, because it sits next to the change. The self-counts rot because they are prose, they sit far from the insertion point, and no heading-shaped gate can see them. Three zones need the sweep:

| Zone | Why it rots |
|---|---|
| YAML frontmatter `description:` | Tooling reads it and the author never does mid-edit. A rule-loading harness surfaces it when it decides whether to inject the file. It often lists topics too, and the new topic needs appending. |
| Purpose / intro paragraph | The author wrote it once at file creation and rarely revisits it. |
| Closing footer / cross-reference line | It sits furthest from an append point, which lands just above it. |

**Sweep for the cardinality word, not for the number.** The count is usually spelled out, so a numeric search misses it entirely. [dispatch-edit-surface-sweep.md](dispatch-edit-surface-sweep.md) § "The Locator Must Cover Both Registers, and Spelled-Out Counts May Need a Taxonomy" covers the same two-register locator for edit surfaces.

> [!constraint] A numeric search for a spelled-out count finds nothing
> WRONG — the count is spelled, not numeric, so this search finds nothing:
> ```
> Grep  pattern='\b11\b'  path='<file>'  output_mode='content'  -n=true
> ```
> CORRECT — search the spelled forms and the counted noun together:
> ```
> Grep  pattern='\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen)\b'  path='<file>'  output_mode='content'  -n=true  -i=true
> Grep  pattern='[0-9]+ (rules|cases|sub-rules|checks|sections|steps|practices)'  path='<file>'  output_mode='content'  -n=true  -i=true
> ```

**Verify the repair is total, not partial.** A half-applied count fix is worse than none. It makes the file look maintained while it still lies. Search for the old count word and confirm zero hits:

```
Grep  pattern='[Ee]leven'  path='<file>'  output_mode='count'
# MUST return 0 (substitute the old count word for this file)
```

Two closing rules follow.

- **The sweep is in scope for the appending task.** It is coherence forced by the task's own deliverable, inside the task's own declared output file. It needs no user gate. Log it as a scope note so a reviewer sees why unnamed lines moved.
- **The mirror case is worse.** Deleting a section decrements the same three zones. No new content draws the author's eye to the tail of the file.

**Reviewer rule:** an append-a-section task whose Expected Output lists only the section and its ToC entry is under-specified. Ask what else in the file counts itself.

### 12.2 A Session's Exit State Includes Its Commit, Because the Successor's Baseline Is Defined Relative to It

A session that sets `Session Status: COMPLETE` without committing leaves its successor a false baseline, with two consequences:

1. **The clean-scope gate HALTs.** The successor's `git status --porcelain -- <write paths>` is not empty, because the predecessor's own delta fills it.
2. **Waiving the gate is worse than the HALT.** With `HEAD` un-advanced, `{ABBREV}_SPRINT_BASE = rev-parse HEAD` equals the inherited `{ABBREV}_SERIES_BASE`. This is the base collapse. The successor's scope test then FAILS for work it never did.

Four rules follow.

1. **Commit before setting `Session Status: COMPLETE`.** Do not commit after, and do not commit "at the end of the day". The status field is a claim about a state on disk. In a multi-repo project, the outer repo's cleanliness is no evidence about a nested one. [session-execution-protocol.md](session-execution-protocol.md) §7 carries this as a precondition.
2. **At a successor's preflight, check the predecessor's `HEAD`, not only its status field.** `Session Status: COMPLETE` is a self-report. `git log --oneline <series-base>..HEAD` is the measurement. If the predecessor's delta is not in a commit, its COMPLETE is premature whatever its signoff says. Read its Recovery `Session Commit Pin` too (§13.3).
3. **Surface the finding as structural, with both consequences named.** Name the HALT and the base collapse. Do not silently waive the clean-scope gate to get moving. The waiver fails later, in another task, in the passing-looking direction.
4. **After the corrective commit, re-verify that the two bases are distinct SHAs.** Equality is the signature of the collapse. Distinctness is cheap to assert and is the property the two-base design rests on.

**The flag-tense rule generalises past commits.** A flag written at closeout narrates the state the author intends to leave, not necessarily the state on disk. Verify the state a flag presupposes before relying on it.

> [!constraint] Commit, then set the status, and the successor measures `HEAD`
> WRONG — the status is set and the repos are left uncommitted:
> ```
> Session Status: COMPLETE                                  # neither repo committed
> successor: git status --porcelain -- <write paths>        # not empty -> HALT, or waive -> base collapse
> ```
> CORRECT — the commit comes first, and the successor reads the measurement, not the self-report:
> ```
> commit each repo -> Session Status: COMPLETE
> successor: git log --oneline <series-base>..HEAD          # predecessor's delta present; bases distinct
> ```

### 12.3 An Absence Gate Re-Measures Its Own Denominator at Execution Time

An upstream session's approved work can add occurrences of a string a downstream gate asserts absent. The downstream edit list stays correct, and the gate becomes unsatisfiable by construction before anyone runs it.

An absence gate's input set is the whole tree. Any session that writes in that tree can move the count, including the session that recorded a "count unchanged" flag, after it recorded it.

> [!constraint] Measuring the denominator before your own edits land propagates a number your own edits then break
> WRONG — the upstream sprint measures its own denominator before doing its work, and propagates it as settled:
> ```
> Upstream task 1 (first action): count = 6 across 4 files -> record flag "count unchanged, edit list stands"
> Upstream tasks 2-4: land the migration, adding 4 new hits of the same string
> Upstream signoff: PASS (its own criteria never included the tree-wide count)
> Downstream sprint: inherits "still six", runs the gate -> 10 hits -> FAIL on correct work
> ```
> CORRECT — the gate re-measures at execution time, and the flag carries a scope caveat:
> ```
> Downstream preflight: re-measure the tree NOW -> 10 hits across 6 files, not 6 across 4
>                       -> classify each hit: 6 are targets, 4 are load-bearing and outside every write-set
>                       -> the gate as written is unsatisfiable; surface it before dispatch
> ```

Three rules follow.

1. **An absence gate re-measures its own denominator at execution time.** Inheriting a count for an absence assertion inherits the one number the assertion is made of.
2. **A session whose diff adds occurrences of a string a later session asserts absent owes that session a flag.** [read-confirm-act-protocol.md](read-confirm-act-protocol.md) § "Shared-File Flags Must Be Reciprocal" already covers shared files. This is the same hazard one level up, at a shared predicate. The upstream sprint never saw itself as a writer of the downstream sprint's gate, but it was.
3. **A signoff that passes on its own criteria is not evidence about a downstream session's criteria.** The upstream signoff was correct. It told nobody anything about the gate it had just broken.

**Detection rule:** at preflight, before dispatching anything, run the downstream gate's own command against the live tree. It costs one call. It is the only step that would have caught this. Run literally, the plan would have landed three tasks of correct work and then failed at the verification task. A runner would then have had a standing incentive to "fix" the gate by deleting the migration's detection literals.

**Design-tension rule:** a migration that must detect an old name will always reintroduce the old name. A "the old name is gone" gate and a "leave and re-point" migration decision are in direct tension by construction. Decide which one wins before writing the gate.

### 12.4 The Recording Party's Obligation

> [!practice] Ask who consumes the claim and what would make it false
> The party who can cheaply fix a claim is never the party who observes it breaking. The author's own gates still pass, because the expiry lives in a relationship no per-task gate is scoped to observe. Each of the three classes is invisible from the consuming side and cheap to fix from the recording side. Before recording a count, a cleanliness claim, or a self-description, ask: *who consumes this, and what would have to change between now and then to make it false?* Where the answer is "my own later edits", re-measure at the end of your own work, not at the start of it.

> [!constraint] Record the claim after your own edits land
> WRONG — the claim is recorded at the start of the recorder's own work:
> ```
> record "count unchanged" -> land your own edits -> close
> ```
> CORRECT — the claim is re-measured at the end of the recorder's own work:
> ```
> land your own edits -> re-measure -> record the claim -> close
> ```

---

## 13. A Writer Outside the Plan Changes Its Inputs: Sibling Plans, Hooks, Repository Settings and Upstream Commit Pins

A plan held before dispatch has inputs that a writer outside the plan can change. The writer is a sibling plan, a hook registered after scaffold, a repository setting, or an upstream session that closed with no commit. No per-task gate observes any of the four. Each subsection states its threshold and its action, per §6.

### 13.1 A Sibling Plan Wrote This Plan's Targets

§5 sweeps only the sibling sprints of the same plan. For a plan authored before today, run `git log --oneline <authoring commit>..HEAD -- <each write target and each verified path>`. Re-take every hash a task records with `sha256sum <target>`, and not only an existence check.

**Threshold:** a commit this plan's sessions did not make, or a hash that differs. **Action:** name the owning plan from the commit subject and the plans index. Read its Decisions, then raise a Step 1.2a structural finding before dispatch. A plan that adopts an artifact another active plan produces names that plan in its Dependencies table.

> WRONG: the Dependencies row "present and committed, N tracked paths" is trusted. The hash gate HALTs, and a later task overwrites the sibling's newer pin.
>
> CORRECT: the re-taken hash differs, `git log` names a foreign commit, and the user chooses at a structural-finding gate.

### 13.2 A Hook or Deny Entry Registered After Scaffold Refuses a Pinned Command

A pinned command is a claim about the harness. Read the `PreToolUse` hooks and the `permissions.deny` entries in every settings file the session loads. Read each hook's matcher and its deny condition in its source. Check every command the task files pin: Execution Steps, Verification blocks, build commands and spawn skeletons.

**Threshold:** a pinned command that a hook or a deny entry refuses, or a hook whose deny condition cannot be read. **Action:** raise a Step 1.2a structural finding. Option A is the hook's named substitute. Option B is the literal command. Write the answer into the task files, because spawn-prompt injection does not survive a resume.

> WRONG: the task pins a raw full-suite command, and a hook added an hour before the run denies it. The runner improvises or returns BLOCKED.
>
> CORRECT: CONFIRM reads the hooks and the user picks Option A. The build command and the first verification row are rewritten to the runner command, with a Scope-Expansion row.

### 13.3 An Upstream Session Closed COMPLETE With No Commit

A prerequisite that says "committed" is a claim about the tree. For each session the `Prerequisite:` field names, and for the session directly before this one in plan order, also when the field reads `None`, read its Recovery `Session Commit Pin` as well as its `Session Status`. §12.2 covers the producer side.

**Threshold:** a `-` pin under `COMPLETE`. **Action:** attribute the dirty paths through `handlers/run.md` Step 1.1b. Then raise a structural finding with three options:

1. The owner finishes the closeout.
2. This session verifies the work and commits it by pathspec under the upstream name.
3. This session treats the paths as a peer set and holds its own push until the upstream commit lands.

Pin the base only after the chosen option is carried out.

> WRONG: the status word passes the prerequisite, and the base is pinned over the upstream's uncommitted paths.
>
> CORRECT: the `-` pin and `git -C <nested repo> status --porcelain` show exactly the upstream's paths. The user decides, then the work is verified, swept, committed by pathspec and pinned.

### 13.4 A Repository Setting Read at Scaffold Changes Before the Merge

A merge command is a claim about the repository's settings, not only about git. Before a plan pins `gh pr merge`, a fast-forward pull after a merge, or a revert keyed to a merge commit, read the allowed merge styles with one call. Pin the style the repository allows, with the realignment that style needs. Write the reading and its date beside the pin. Re-run the read at CONFIRM, because another plan can change the settings between scaffold and run. This matters most when the plan, or a sibling plan, changes the repository's GitHub settings.

**Threshold:** a pinned merge command that the live settings refuse, or a pin with no recorded reading. **Action:** read the settings with the CORRECT call below, then raise a Step 1.2a structural finding. Pin the allowed style and its realignment, and write the answer into the task files, because spawn-prompt injection does not survive a resume.

Recorded case: a plan pinned a merge-commit merge and a fast-forward pull, and said not to squash. The design that same plan implemented had already set squash only on both repositories. At CONFIRM the read printed `merge: false, squash: true`, so the pinned command could not run. The session squash-merged and checked that the two trees were equal. It then moved the branch pointer with `git reset --soft origin/main`. That keeps the working tree and a peer's unstaged paths, and it needs no stash.

WRONG — pin a merge style from memory of the old settings:
```
gh pr merge <branch> --merge --delete-branch
git pull --ff-only origin main      # refused: the repo allows squash only
```
CORRECT — read the settings, then pin the allowed style and its realignment:
```
gh api repos/<owner>/<repo> --jq '{merge:.allow_merge_commit,squash:.allow_squash_merge}'
gh pr merge <branch> --squash --delete-branch
git fetch origin main
git diff --quiet main origin/main    # MUST exit 0: same tree
git reset --soft origin/main         # moves the branch pointer only
```

---

*Cross-references: [scaffolding-hygiene.md](scaffolding-hygiene.md) §12.3 (re-derive a state-asserting row at scaffold close) and §12.5 (re-measure every gate-bound figure at preflight) — this file covers the surfaces neither reaches; [read-confirm-act-protocol.md](read-confirm-act-protocol.md) §1.4 (reconciling an inherited flag, receiver side); [scaffolding-hygiene-Part-2-DerivationAndParallelism.md](scaffolding-hygiene-Part-2-DerivationAndParallelism.md) §16 (the computed write-set intersection §5's sweep extends to read-or-sweep surfaces); [session-execution-protocol.md](session-execution-protocol.md) §7 (the commit precondition on `Session Status: COMPLETE` that §12.2 motivates); [run.md](../handlers/run.md) Step 1.1f (the Phase-1 step that runs §13).*
