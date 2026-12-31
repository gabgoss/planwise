# Handler: /planwise review

**Purpose:** Run structured multi-agent review of a plan before execution. Produces a dated review report with findings classified by severity and a NEEDS_FIXES / APPROVED verdict.

**Invocation examples:**
```
/planwise review MyPlan
/planwise review Plans/MyPlan
/planwise review MyPlan --sprint 02
```

---

## Table of Contents

- [Config Gate](#config-gate-auto-init-fallback)
- [Phase 0: Plan Discovery](#phase-0-plan-discovery)
- [Scale Detection](#scale-detection)
- [Measurement Phase: The Review Discovery Fact Sheet](#measurement-phase-the-review-discovery-fact-sheet)
- [Gate Lint Phase: Mechanical Verification-Gate Scan](#gate-lint-phase-mechanical-verification-gate-scan)
- [Strategy Phase: Resolve the DELEGATED Reviewer Block](#strategy-phase-resolve-the-delegated-reviewer-block)
- [No-Team Path (Trivial / Small)](#no-team-path-trivial--small)
- [Team Path (Medium / Large / Very Large)](#team-path-medium--large--very-large)
- [Reviewer Prompt Template](#reviewer-prompt-template)
- [Verdict and Report](#verdict-and-report)

---

## Config Gate (Auto-Init Fallback)

1. Resolve config.yaml:
   a. Check `planwise/config.yaml` (default planwise root)
   b. If not found, search one level down from project root for `*/config.yaml`

2. If found → continue to Required References (extract `plugin_root`, `project.planwise_root`, `project.plans_dir`, `project.backlog_dir`).

3. If NOT found:
   a. Announce: "Planwise not initialized in this project. Running /planwise init first…"
   b. Resolve `{plugin_root}` from the handler's own known location.
   c. Invoke init subroutine with `--auto-from "review"` (interactive or auto per Auto Mode).
   d. After init completes, RE-RESOLVE config.yaml (loop to step 1).
   e. If still NOT found: FAIL LOUD and STOP. With the argument `--chain <chain id>`, stop the chain with verdict `needs-user` by item 7 of Post-Report Actions. Give `--run` the `--chain` value when it is the state file path, because no config loads. When it is a bare chain id, the script prints one error line: print it and end the turn.

> [!gate] Config Malformed → FAIL LOUD
> If `config.yaml` is present but malformed (YAMLError), DO NOT auto-init. FAIL LOUD: "config.yaml parse error at {path}: {error}. Fix or delete the file before running /planwise review." STOP. With the argument `--chain <chain id>`, stop the chain with verdict `needs-user` by item 7 of Post-Report Actions. Give `--run` the `--chain` value when it is the state file path, because no config loads. When it is a bare chain id, the script prints one error line: print it and end the turn.

All directory paths resolve as `{planwise_root}/{dir_name}` (e.g., `planwise/Plans`).

---

## Required References

Before proceeding, read these reference files from `{plugin_root}/references/`:

**Base references** (`markdown-conventions.md`, `callout-conventions.md`, `agent-orchestration.md`, `do-the-hard-things.md`, `native-tool-use.md`, `feedback-drafting.md`) are linked from SKILL.md, not loaded by it. Read one only when a step below cites it.

**Review-specific references (always load):**
1. Read `references/session-planning-protocol.md`
2. Read `references/session-plan-requirements.md`
3. Read `references/review-classification.md` -- Reviewer Checklists, Known Patterns Whitelist, Severity Classification, Systemic Finding Classification, Token Saver Compliance Check (needed by the lead during synthesis)

**Conditional references:**
- If the plan creates or modifies agents: Read `references/agent-authoring.md`
- If the plan creates or modifies skills: Read `references/skill-authoring.md`
- If the plan creates or modifies rules: Read `references/rule-authoring.md`
- If reviewing a scaffolded multi-sprint plan: Read `references/ei-fidelity.md`, `references/task-content-fidelity.md` **and** `references/task-content-fidelity-Part-2-DerivedFigures.md` (the fidelity reference is split across two files, and Check 140 lives in Part 2), `references/discovery-and-exit-criteria.md`, `references/scaffolding-hygiene.md` (§1–§12) **and** `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` (§13–§19) — the hygiene reference is split across two files, and Checks 078, 083, 093 and 099 live in Part 2
- If a plan that is not a scaffolded multi-sprint plan has a brief that corrects a figure or states a split count: Read `references/task-content-fidelity-Part-2-DerivedFigures.md` (Check 140, a Task Reviewer check)
- If reviewing a plan with DB-write tasks, a task whose SQL filters a column with a literal, or a module that generates SQL: Read `references/schema-pin-requirement.md`
- If reviewing IPC/protocol/codec sessions, Sprint exit verdicts, `git diff` gates or a verification battery's shape: Read `references/verification-gates.md` (the family index), then `references/gate-runtime-boundary-evidence.md`, `references/gate-exit-verdict-and-smoke-reports.md` (Checks 013, 014, 015, 034, 035, 036), `references/gate-diff-baseline-pinning.md` (Check 077), `references/gate-instrument-proof-obligations.md` (Checks 087, 088), `references/gate-change-vs-state-detecting.md`, and `references/gate-run-sheet-and-grader-fields.md` for a run sheet or a grader
- If reviewing an absence gate, a cross-task prerequisite marker, a per-run check on a transcript or log, or a task that adds a declaration something else must render: Read `references/gate-satisfiability.md` — ask whether the cheapest pass deletes the protected thing, and whether a state exists where the property holds and the gate still fails
- If reviewing tasks with cross-sprint/cross-version symbol citations: Read `references/verify-against-shipped-artifact.md`
- If reviewing a gate anchor, a named landing zone, a lifted `§N` citation, a cross-plan status assertion, or a projected set size: Read `references/verify-anchor-against-artifact.md` — an anchor derived from the criterion it verifies inherits every false premise that criterion holds, and the two then corroborate each other
- If reviewing a plan with verification tasks (match-pattern + pass/fail gate): Read `references/verification-task-authoring.md` (the family index and its §7 checklist), then `references/gate-heuristic-verifier-patterns.md` (Checks 058 and 059), `references/gate-verdict-contract-and-adjudication.md` (Check 060) and `references/gate-absence-and-consistency.md`
- If reviewing a plan whose task files carry After-block gates or measured Success Criteria: Read `references/gate-pre-edit-baseline.md` (Check 082) and `references/gate-input-set-and-compared-window.md` — check every gate carries a measured pre-edit value that contradicts its expectation, and every diff-pinned criterion records its input-set counts. Check that a no-output-change refactor gates on emitted text (§17)
- If reviewing Signoff anchors, exit criteria or Execution Input gates that enumerate outcomes: Read `references/gate-anchor-outcome-set.md` (Check 095) — enumerate the task's terminal branches first
- If reviewing pinned `grep`, `diff`, `wc` or `awk` gates, the Verification Commands of any task, or a gate pinned before its subject exists: Read `references/gate-command-semantics.md` (the four semantics traps, the dialect, boundary and window rules, the seven count, selector and smoke anchors that misread correct output, which the linter's Checks 39 to 41 flag for a pytest `-q` with `-v`, a `-k` selector gated on a pass count and a star import then a private name, and whether each Verification Command runs in the target environment) and `references/gate-pinned-from-real-content.md` (was the gate run over the content it judges, and does a verdict grep copy the skeleton's bytes)
- If reviewing a gate that matches a literal another task writes, or a token audit: Read `references/gate-pinned-from-real-content.md` for Check 141, where every matched gate literal cites its producer line (§11.7) and a token audit bounds its ids (§11.8)
- If reviewing a plan whose deliverable is a gate (guard, hook, linter, validation pass), or whose acceptance criteria cite a gate run as proof: Read `references/verification-gate-evidence.md` (the family index), then `references/gate-positive-and-mutation-controls.md` and `references/gate-fixture-provenance.md` — check that the gate was exercised in the direction that fires and that the reported proof states what its fixture set does not cover — and `references/gate-artifact-over-instrument.md` where a task's content is a live gate's subject (the dispatch brief pre-classifies the collision, §13)
- If the Master Plan carries a `## Requirement Traceability` section: Read `references/exit-criteria-fidelity-Part-2-DecisionLeavesCriteriaStale.md` §16.20 (Check 142, a Task Reviewer check) — read each row's File against the requirement's own source text
- If reviewing a plan whose gates check an extraction boundary or anchor, a sweep that several runners share, a fixture set scored against a threshold, or a per-item gate fed a precomputed value: Read `references/gate-discriminating-case.md` — check that the input set could have contained the case that fails each gate
- If reviewing a citation sweep after a reference split, a gate over a generated path list or row count, a byte-preservation claim, a grader over a decision log or an exit code, or a proof run's scratch root or import order: Read `references/gate-old-home-citation-sweep.md`, `references/gate-generated-input-integrity.md`, `references/gate-script-output-assertions.md` and `references/gate-environment-inputs.md` as the plan's gates require
- If a plan's Verification Commands assert a property of a diff (comment-only, no-logic-change, N-files-touched): Read `references/gate-baseline-independence.md` — check each named target is tracked, that no `git add -N` precedes such a gate, and that any baseline was recorded before the first edit (§5 is the pre-dispatch checklist)
- If a plan's acceptance criteria, or a runner's status block, cite a match pattern, a count, or a diff filter as evidence: Read `references/gate-predicate-discrimination.md` — check the anchor was shown to move between a known-bad and the current state, that a negative claim rests on a query whose positive result would have been believed, and that no diff filter puts a character class immediately after `^[+-]`
- If a plan's gates assert a count, a coverage ratio, an absence criterion, or an `N in = N out` balance: Read `references/gate-denominator-integrity.md` — check each denominator comes from outside the artifact it gates, each `no X survives` has a paired presence criterion over the full set, and no balance gate is asserted against a standing artifact (§5)
- If reviewing a DELEGATED-orchestration plan: Read all four parts of the DELEGATED dispatch discipline — `references/agent-orchestration-delegated.md` (§1.1–§1.13), `references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` (§1.14–§1.22), `references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` (§1.23–§1.28), and `references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` (§1.29–§1.32). The orchestration checks draw on all four. Each part sits under the Read-tool page cap; the combined text does not, which is why it ships split.
- If the **effective** Token Saver value is `true` for the plan under review (its Master-Plan `Token Saver:` field over the project `context.token_saver` default — `get_effective_token_saver_config(config, plan_override)`): Read `references/task-content-fidelity.md` §9.A.8 (the Token Saver Large-File Ladder — source of truth for the [Token Saver Compliance Check](../references/review-classification.md#token-saver-compliance-check))
- When citing Error Pattern Catalog rows during synthesis or in a finding's Fix field: Read `references/error-pattern-catalog.md` (on demand -- not loaded up front)
- For Auto Mode behavior (how a step behaves when `AskUserQuestion` cannot be answered non-interactively): Read `references/auto-mode-policy.md`
- If the plan under review authors or promotes content into a rule, agent, skill, handler, or CLAUDE.md callout (promoting lesson/backlog content): Read `references/artifact-self-containment.md`
- If a plan or its outputs state a total, a labelled aggregate, or a count in prose as a finding or a criterion: Read `references/measure-aggregate-provenance.md` — an exact match on a derived aggregate is weak evidence, and a figure whose population is unstated cannot be audited
- If a plan's hypothesis, baseline, or evidence-gap statement rests on one dispatch, one project, or one swept corpus: Read `references/measure-scope-and-sample.md` — check that the sample size, the project boundary, and the corpus boundary are written into the sentence that states the finding
- If a plan grades probes or dry-runs, or its evidence names the control that produced a result: Read `references/measure-from-the-record.md` — a correct verdict is not evidence the attribution was correct, and a permission result scored on `is_error` alone cannot separate a denial from a downstream failure
- If a plan schedules a re-measure as its closing sprint, states only a method criterion for a headline figure, or bounds probe spend with a cumulative guard: Read `references/measure-instrument-placement.md` — a window opening at the install is empty by construction, a method criterion is satisfied by an empty window, and a between-calls guard cannot catch an overrun inside the first call
- If a plan builds or operates a measurement harness, or its evidence comes from a harness's own scoring, blinding or guard: Read `references/harness-instrument-integrity.md` — check that each instrument was shown to discriminate on live data and that every terminal state has a signal
- If reviewing task briefs, a spawn-prompt skeleton, a fix instruction that names a target figure, or a plan whose central question has several enumerated outcomes: Read `references/dispatch-brief-neutrality.md` — classify each brief sentence as context or premise, check that every anti-inference guardrail is symmetric, and confirm each outcome branch has a concrete route rather than an enum slot
- If a plan's verification tasks can return ABSENT, a finding arrives pre-confirmed by a second agent, or a batch of runner status blocks is the evidence for a whole-set property: Read `references/verify-verdict-source.md` — a negative rests on a symbol-level search of the code, a confirmation names the primary source it re-opened, severity does not rise on agreement, and cross-artifact invariants are recomputed from the artifacts on disk
- If a brief changes a count, a section number, a selector or an enum member bound to many sites, renumbers headings, a flag asserts an upstream change was applied in place, or a task corrects, reconciles or supersedes a state claim (a range, a status note, a self-description) that may be restated in another file: Read `references/dispatch-edit-surface-sweep.md` — the brief names the quantity and hands over the locator instead of naming a line, the runner reports how many occurrences it found, the renumbering gate carries its true expected count, an in-place edit is re-derived by one search for the old value, and a correction to a claim another file may restate searches the wider tree for the claim's shape before it counts as complete (§14, Check 129)
- If an orchestration's prose, flag block or Binding Constraints state a mandate, or a session produced an artifact outside its planned task list (a repair, a hotfix, a supplementary output): Read `references/dispatch-mandate-routing.md` — join each mandate to the numbered gate step that tests it, check the step can both fail and pass, and confirm the out-of-band artifact is in its consumer's Required Context by explicit path with the counts that named the old set updated
- If a plan names a cause from one observed instance, or its hypothesis proposes adding something to the system whose failure it explains: Read `references/verify-cause-before-remedy.md` — a contradiction between two copies of one fact is counted across the population before it is diagnosed, and a remedy is checked against the artifact's own source for whether the failure was already measured with it in force
- If a deliverable adds a function, an optional parameter, a CLI flag, a config key, an event subscription or a guarded branch, or edits an artifact a test pins, or a criterion's only anchor is a definition search or the deliverable's own unit test: Read `references/verify-caller-before-complete.md` — a definition is not a caller; the anchor is a call-site search over production paths naming the activating argument, the closing-sweep ledger quotes a call site per such deliverable, and "dormant until a follow-up wires it" is PARTIAL, never COMPLETE, and a test that pins an edited artifact's shape joins the same task's write-set
- If a task's job is to merge, dedupe, reconcile or cross-reference across a boundary, or a DELEGATED plan's dispatch layers are under review: Read `references/dispatch-decomposition-graph.md` — a task whose steps can identify an amendment must be able to apply it or name who will, a "may be absent" flag is checked before remediation is scheduled, and the declared layer is a floor on what can run, gated by verified-on-disk dependencies and disjoint outputs

---

## Phase 0: Plan Discovery

1. Parse `$ARGUMENTS` -- `$1` is the plan folder path or name; check for `--sprint NN`
   - With the argument `--chain <chain id>`, run `plan_chain.py --status --run <chain id>` first. The `--chain` value is the chain id or the state file path, the `state=` value of the chain marker, and `--run` takes either form. Run it as [`plan-chaining.md`](plan-chaining.md) heading "Rules of Every Chain Turn" says for a re-entry. A `stage` line other than `review` takes no turn: print the status lines and end the turn. Otherwise bind `$1` to the Master Plan the status lines name, and ask nothing, by the "Review approach (plan-Part-3-VerifyConfirmAndReview.md Step 10, plan chain)" row of `references/auto-mode-policy.md` and `references/plan-chain.md` heading "Dispositions".
2. Locate plan in `{plans_dir}` (resolve `$1` as subfolder name or direct path)
3. Read Master Plan -- extract abbreviation and plan type (Standard vs Meta-Plan)
   - Resolves check: skip it when the plan reads COMPLETE or `**Resolves:**` reads `none`. When the field is absent, use the item that `## References` names. Read each item file in `{planwise_root}/{backlog_dir}` or its `Archive/` folder. Name the item and the evidence in each finding:
     - BLOCKER: the item reads COMPLETE or CLOSED.
     - BLOCKER: the item was split, and the field omits a part that is still open. Find the parts by the ids the item names and by a Grep of both folders for `blocks:` lines that hold its id. An item that is only a prerequisite is no part. Fix: add the part when the plan does its work. Otherwise remove the split item, because closeout closes every listed id.
     - BLOCKER: a deliverable already exists on disk, and the task that creates it is not COMPLETE in its Recovery file. A file the plan edits is no case.
     - ERROR: no file matches the id.

     The review continues after a finding. The lead adds each one to the synthesis on the No-Team path and the Team path, and it counts in the verdict. In a plan chain, a closed item or an existing deliverable needs a user decision: record `needs-user`.
4. Detect plan type:
   - Meta-Plan: has `Meta-{Abbrev}/` subfolder and `Exec-{Abbrev}/` subfolder. For Meta-Plan reviews, write the report to the top-level plan folder (`{PlanPath}/Reviews/`), not inside `Exec-{Abbrev}/`.
   - Standard: neither subfolder present
5. Count: sprints, EIs (Glob `*-Execution-Input*.md`), task files, orchestration files
6. Bind `{PlanPath}` = `{plans_dir}/{name}/`. Use this anchored path for all subsequent file writes (report output, git add).

---

## Scale Detection

> [!decide] Path Selection
> | EIs | Sprints | Scale | Path |
> |-----|---------|-------|------|
> | 0 | 1 | TRIVIAL | No-Team Path |
> | 0 | 2+ | MEDIUM | Team Path (standard) |
> | 1 | 1-2 | SMALL | No-Team Path |
> | 2-3 | any | MEDIUM | Team Path (standard) |
> | 4-5 | any | LARGE | Team Path (full) |
> | 6+ | any | VERY LARGE | Team Path (batched) |

**Sprint-count crossover:** 2+ sprints alone triggers Team Path even with 0 EIs — per `agent-orchestration.md` §8, "Teams become worthwhile at 2+ EIs **or** 2+ sprints." Only a 0-EI single-sprint plan is TRIVIAL (No-Team Path).

---

## Measurement Phase: The Review Discovery Fact Sheet

Runs on **both** paths, after Scale Detection and **before any reviewer is spawned**. One agent, one pass; the sheet it writes is then cited by every reviewer in the review.

1. Bind `{FactSheetPath}` = `{PlanPath}/Reviews/{Abbrev}-Discovery-{YYYY-MM-DD}.md`. Create `{PlanPath}/Reviews/` if it does not exist.

2. Spawn the discovery pass and WAIT for it to return before continuing:

```
Agent(
  subagent_type: "planwise:review-discovery",
  run_in_background: false,
  description: "Review discovery for {Abbrev}",
  prompt: |
    You are the measurement pass for the review of plan {Abbrev}.

    plan_path: {PlanPath absolute path}
    abbrev: {Abbrev}
    plan_type: {Standard | Meta-Plan}
    fact_sheet_path: {FactSheetPath absolute path}

    Execute your discovery protocol and write the review discovery fact sheet
    to fact_sheet_path. Measure every file; report anything you could not
    measure rather than estimating it.
)
```

3. Spawn no reviewer until the agent has returned with a hand-back ending "Discovery complete". `{FactSheetPath}` and every part path its index lists must exist. A notice that the agent stopped with background work still running is not a return: wait, then re-check. A launch acknowledgement is not a return either, per `references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.30.2. If the hand-back arrived without them, re-spawn once; if it fails again, continue the review with `{FactSheetPath}` recorded as **unavailable** and say so in the report — reviewers then measure their own counts and state that they did. Surface a `LEFTOVER_PROCESS:` line other than `none` to the user in the report.

4. Pass `{FactSheetPath}` into every reviewer spawn prompt (see [Reviewer Prompt Template](#reviewer-prompt-template) element 8).

> [!practice] Measure once, cite everywhere
> A fan-out of four to six reviewers over one sprint otherwise has each reviewer independently enumerate the same files and re-derive the same counts, and nothing shares the result. Measuring once ahead of the fan-out is the standard route for a line count in a review: the count is produced by an agent whose job is measurement, and each reviewer's finding cites the row rather than re-deriving it.

> [!constraint] The sheet is the evidence source, not a substitute for measuring
> A reviewer's line-count finding cites the review discovery fact sheet's row for that file. If a reviewer's own reading contradicts the sheet, it MUST re-measure and say explicitly that it re-measured — a differing number offered without that statement is a silent override, and a number simply copied from the sheet when the reviewer knows it is wrong is a silent deference. Both are findings-level errors.
>
> Neither branch weakens the standard the count itself must meet: a line count is a measured `wc -l`, never the last line number of a `Read` output, and a byte or token figure is a measured `measure_files.py` result, never eyeballed from a Read (`references/measurement-discipline.md` §8.1). A reviewer that cannot run the measurement itself reports the contradiction to the lead — naming the sheet row and the conflicting observation — and the lead re-measures. It does not silently substitute an unmeasured number.

---

## Gate Lint Phase: Mechanical Verification-Gate Scan

Runs on **both** paths, after Scale Detection and **before any reviewer is spawned**. One mechanical pass over the plan tree; the findings it writes are then consumed by whichever reviewer owns verification gates on the path Scale Detection selected.

1. Bind `{GateLintPath}` = `{PlanPath}/Reviews/{Abbrev}-GateLint-{YYYY-MM-DD}.md`. Create `{PlanPath}/Reviews/` if it does not exist.

2. Run the linter over the plan tree, capturing its findings:

```bash
python "{plugin_root}/scripts/lint_verification_gates.py" "{PlanPath}" > "{GateLintPath}"
```

The plan tree is a single positional argument; there is no output-path flag, so stdout is redirected to `{GateLintPath}`. Add `--no-execute` to disable the read-only executor — that skips the three checks that decide by running a command (Checks 1, 7 and 66) and leaves the static checks — when the plan tree sits on a slow or untrusted mount. Check 66 runs the values that must already hold, an After gate's `invariant:` and `pre-edit:` integers and a Before gate's expectation, in a session the Master Plan marks NOT STARTED or does not track. Check 1 reports a vacuous After gate only in those same sessions. Check 66 reports a contradicted value as ERROR. It reports a WARNING only when a producer up the task's `**Depends On:**` chain writes a file the gate reads, or an entry resolves to no task file. Add `--checks 66` to report one check's findings, counts and exit code alone. Check 67 runs each After and exit-criterion gate of a task file over the block below that file's `paste-ready` marker in process, so it still runs under `--no-execute`. A marker inside one callout level counts, and a gate with no parseable expectation or a first `rg` stage gives no finding.

3. Read the exit code as a findings verdict, not a success flag:

| Exit | Meaning | Disposition |
|------|---------|-------------|
| 0 | No findings | Continue; the sheet records a clean scan |
| 1 | Findings present, none at ERROR severity | Continue; the findings are advisory |
| 2 | At least one ERROR-severity finding, **or** the plan tree path did not resolve | Continue; tell the two apart by whether any finding was written |
| 4 | No gate ran, or the plan holds none | Only the gates are unavailable (step 4) |

Exit `1` and exit `2` are the **normal findings-present outcomes**. Neither is a failure of this step and neither halts the review — a linter that exits non-zero because it found something is doing its job. A plan tree that does not resolve also exits `2` but writes nothing, so a `2` over an empty findings file is the unavailable case below, not an ERROR case.

The first line of the findings file is always a `Coverage:` line. `Coverage: checked N of M gates; K refused.` means N gates ran and K were turned away by the read-only allowlist. A line that ends `P placeholder gates not run.` counts P more gates whose command holds an authoring slot, such as `<scratchpad>`. The linter cannot fill the slot. A `[NOT RUN]` entry at the end of the file names each of those gates, so read them by hand. These gates never make the line read `NOT CHECKED`. A refused gate appears as an `[UNCERTAIN] Refusal` entry, not as a pass. Record the line in the report so a reader sees the denominator. `Coverage: NOT CHECKED` means that no gate ran. The exit code is then `4`, or `2` with an ERROR finding (step 4).

The second line, `Dispatch subjects (Checks 42-47):`, states how many task files, orchestration files and rows Checks 42-47 read. Record it beside the `Coverage:` line. Treat a line ending `-- nothing examined` as those checks having decided nothing, not as a clean result.

The third line is `Findings by check:` or `No findings.`. The first form lists one `Check N SEVERITY count` entry for each check and severity, ordered by check number, with refusals last. Record that line in the report. When the findings file is over the read cap, read that line first. Every finding still follows it, in full.

4. If the script could not be run at all, or exit `2` produced no findings, continue the review with `{GateLintPath}` recorded as **unavailable** and say so in the report — the owning reviewer then derives its verification-gate findings by hand and states that it did. On exit `4` or a first line `Coverage: NOT CHECKED`, only the gates are unavailable: the reviewer derives those by hand, and each finding in the file still counts. When only some gates were refused, the reviewer derives just those by hand.

5. Pass `{GateLintPath}` into the spawn prompt of the reviewer that owns verification gates on the selected path: the No-Team Path's combined content reviewer, or the Team Path's Verification-Gate Reviewer. On the Team Path also pass it to the Task Reviewer, which classifies the Check 75 findings.

6. Check plugin-path currency. The lead owns these findings, because this phase runs before any reviewer is spawned. Run the check and record its result in the review report:

```bash
python -B "{plugin_root}/scripts/check_plan_plugin_paths.py" --config {planwise_root}/config.yaml "{PlanPath}"
```

At synthesis the lead adds one ERROR finding per `[STALE]` line and one WARNING finding per `[RATIO]` line. Exit `2` prints a `NOT CHECKED:` line. Record it as unavailable, never as a pass. This step does not halt the review.

> [!practice] Lint once, classify rather than re-derive
> A verification gate is vacuous when its measured pre-edit value already satisfies its stated post-edit expectation — it then passes with zero work done, and no amount of reading detects that without measuring the gate against the live tree. That decision is mechanical work, so a reviewer's job here is to classify and report what the scan already found, not to re-derive the same findings by hand. Only the roles that own verification gates receive the path; handing it to every reviewer would be noise.

> [!constraint] Run a scratch gate self-test one scenario per Bash call
> The lead runs every scratch self-test of a gate, on both paths, because no reviewer holds Bash. The self-tests are the pre-edit FAIL, the planned PASS, each mutation FAIL and each closeout scenario. Each scenario gets its own Bash call.
>
> - **Progress.** Open each call with a `scenario k of n: <name>` progress line. Close it with a verdict line.
> - **One long scenario per call.** No call chains more than one long-running scenario.
> - **A scenario too long for a foreground call** runs as its own `run_in_background` call. The lead reports that verdict when the exit notice arrives, before it launches the next scenario.
>
> A batch prints nothing for minutes, so a working review looks hung. A rejected batch loses the output of every scenario in it.
>
> WRONG — one call loops over five closeout scenarios and prints nothing until the end:
> ```
> Bash: for s in s1 s2 s3 s4 s5; do reset-scratch; run-gate "$s"; done
> ```
> CORRECT — five calls, each with its own progress and verdict lines:
> ```
> Bash: echo "scenario 1 of 5: s1"; reset-scratch; run-gate s1; echo "verdict s1: FAIL as expected"
> Bash: echo "scenario 2 of 5: s2"; reset-scratch; run-gate s2; echo "verdict s2: PASS as expected"
> # ... one call per remaining scenario
> ```

---

## Strategy Phase: Resolve the DELEGATED Reviewer Block

Runs on **both** paths, after Scale Detection and **before any reviewer is spawned**. The Required References list above makes the three-part DELEGATED dispatch discipline (`references/agent-orchestration-delegated.md` and its Part-2 and Part-3 siblings) a **conditional** read for the lead. The lead does not run the delegated checks — spawned reviewers do, in fresh context windows that inherit nothing the lead resolved. This phase resolves the condition once and pushes the result into the prompts, so the rows that cite those references are actually evaluated rather than merely indexed (`references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.29.2).

1. Grep the Master Plan and every Orchestration file for `^(\*\*Mode:\*\*|Execution Strategy:)\s*DELEGATED\b`. The first alternative is the line `templates/orchestration.md` writes under its `## Execution Strategy` heading. The second is the one-line form a hand-written plan may use. The pattern anchors at the start of the line because the template's reminder text also contains `Mode: DELEGATED` mid-line, and that text sits in every DIRECT plan too. This is the same Grep Error Pattern Catalog row 66 already requires for the named-trigger check; run it once and reuse the result here.

   Print the outcome in the review output, so a miss is visible: `DELEGATED block: bound ({M} of {N} Orchestration files matched)` or `DELEGATED block: not bound (0 of {N} Orchestration files matched)`. `{N}` is the number of Orchestration files in the plan. A `not bound` line with `{N}` above 0 means the plan is DIRECT throughout. Confirm that by reading one Orchestration's `**Mode:**` line before moving on, because a pattern that no longer fits the template prints the same line.

2. Bind `{DelegatedReviewBlock}`:

   | Grep result | `{DelegatedReviewBlock}` |
   |---|---|
   | No match — the plan declares DIRECT throughout | Empty. Omit the line from every prompt. |
   | One or more matches | The literal block in step 3. |

3. On a match, the block is:

```markdown
This plan declares Execution Strategy: DELEGATED in {matching file paths}.
The DELEGATED dispatch discipline ships in four parts. Read each one and
verify every Orchestration file against the sections that part holds:
  - references/agent-orchestration-delegated.md
      -> §1.1-§1.4, §1.8-§1.13
  - references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md
      -> §1.16
  - references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md
      -> §1.23-§1.27
  - references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md
      -> §1.29-§1.31
Report each miss against its Error Pattern Catalog row, not as a free-form
observation.
```

4. Append `{DelegatedReviewBlock}` to the spawn prompt of every reviewer that receives Orchestration or task files: the No-Team Path's combined content reviewer, and the Team Path's Task Reviewer, Dependency Reviewer and Design-Extension Reviewer. Those four roles own every catalog row that cites the delegated reference. Phase 1's structural reviewer and the EI/Coverage reviewers do not receive it — they hold no Orchestration file, so the block would be an instruction they cannot act on.

> [!constraint] A catalog row whose reference no prompt names is never evaluated
> A conditional reference in the lead's Required References list loads the file into the *lead*. The reviewer that runs the check starts fresh and sees only its own definition plus its prompt. Nothing in between carries the condition across.
>
> WRONG — the condition is resolved in the lead and the check is delegated, with no prompt connecting them:
> ```
> Required References:  "If reviewing a DELEGATED-orchestration plan: Read
>                        references/agent-orchestration-delegated.md and its
>                        Part-2 and Part-3 siblings"
> Task Reviewer prompt: role, plan type, file paths — no execution strategy,
>                        no reference, no sections.
> # The rows are present, indexed, and never evaluated. Every review of every
> # DELEGATED plan misses the same class.
> ```
> CORRECT — the lead resolves the condition and pushes the resolved instruction into the prompt:
> ```
> Lead: Grep for `^(\*\*Mode:\*\*|Execution Strategy:)\s*DELEGATED\b` → matched
>       → bind {DelegatedReviewBlock} → append it to the four owning prompts
> ```
>
> **Audit by reading prompts, not by counting mentions.** To verify this stays true, take each catalog row citing a reference and confirm some spawn prompt causes it to be evaluated. A mention in a synthesis step or a lead-side conditional list is not a loader. Extending one prompt by hand for one review does not fix it either — the next review reverts to the shipped prompt and the blind spot returns.

---

## No-Team Path (Trivial / Small)

For plans with 0-1 EIs and 1-2 sprints, use sequential subagent spawns with no team overhead.

### Step 1: Structural Review

Spawn `structural-reviewer` agent via Agent tool:

```
Agent(
  subagent_type: "planwise:structural-reviewer",
  description: "Structural review for {Abbrev}",
  prompt: |
    You are reviewing plan {Abbrev} for structural integrity.

    Plan type: {Standard | Meta-Plan}
    Plan path: {PlanPath absolute path}
    Review discovery fact sheet: {FactSheetPath absolute path} -- measured line,
    byte, and token counts, heading map, and check anchors for every plan file. Cite its
    row for any count you report; if your own reading contradicts it, re-measure
    and say explicitly that you re-measured.

    Read the plan files and check every item in your structural review protocol.

    Global numbering note: Spec numbers are assigned globally across all sprints.
    Non-sequential numbers within a single EI are expected, not errors.

    Report findings using the finding format in your protocol.
    No-Team spawn: do not load or call SendMessage. Work the whole checklist without pausing, and deliver every finding in your final response.
    End with: "Phase 1 complete, {N} findings reported"
)
```

Read the subagent output. If BLOCKERs found, write report with blockers only and STOP.

### Step 2: Content Review

If no blockers, spawn `plan-reviewer` agent via Agent tool:

```
Agent(
  subagent_type: "planwise:plan-reviewer",
  description: "Content review for {Abbrev}",
  prompt: |
    You are reviewing plan {Abbrev} for content quality.
    Your assigned role: Combined (EI Reviewer + Task Reviewer)

    Plan type: {Standard | Meta-Plan}
    Plan path: {PlanPath absolute path}
    EI files: {list of EI file paths}
    Task files: {list of task file paths}
    Orchestration files: {list of orchestration file paths}
    Review discovery fact sheet: {FactSheetPath absolute path} -- measured line,
    byte, and token counts, heading map, and check anchors for every plan file. Cite its
    row for any count you report; if your own reading contradicts it, re-measure
    and say explicitly that you re-measured.
    Gate lint findings: {GateLintPath absolute path} -- mechanical verification-gate
    findings from scripts/lint_verification_gates.py, already measured against the live
    pre-edit tree. Read them and classify each one into your finding format rather than
    re-deriving the same gates by hand. The first line, `Coverage:`, says how many
    gates the linter ran. An `[UNCERTAIN] Refusal` or `[NOT RUN]` entry is a gate it did not run:
    derive that gate yourself and say explicitly that you did. If the path reads
    `unavailable`, derive them all yourself and say explicitly that you did.
    You hold no Bash. List each gate self-test you need, one scenario per line, for the lead
    to run one scenario per Bash call (see the Gate Lint Phase).
    {DelegatedReviewBlock}

    Global numbering note: Spec numbers are assigned globally across all sprints.
    Non-sequential numbers within a single EI are expected, not errors.

    Check Known Patterns Whitelist before reporting:
    - Global numbering appearing non-sequential within a single EI is intentional
    - Cross-sprint spec references that appear orphaned to a single-sprint scope are valid

    Execute BOTH the EI Reviewer and Task Reviewer checklists from your protocol.
    If the plan is a Meta-Plan, ALSO execute the Scaffolding Hygiene Reviewer
    checklist in addition to the EI Reviewer + Task Reviewer checks.

    Report findings using the finding format in your protocol.
    Prefix uncertain findings (MEDIUM/LOW confidence) with [UNCERTAIN].
    No-Team spawn: do not load or call SendMessage. Work the whole checklist without pausing, and deliver every finding in your final response.
    End with: "Phase 2 complete, {N} findings reported"
)
```

### Step 3: Synthesize

1. Collect findings from both subagent outputs
2. Deduplicate: same file + same issue = merge; keep higher severity
3. Recompute delegated verdicts: for each subagent that returned a verdict label (GREEN/YELLOW/RED, NEEDS_FIXES/APPROVED, READY/READY-WITH-NOTES, or equivalent), recompute the classification from the reported finding counts using the task's stated classification rule. If the recomputed verdict differs from the reported label, use the recomputed verdict and log a meta-finding -- do NOT accept a verdict label without verifying it against the agent's own evidence. For cross-file control-flow claims ("symbol X never used in this file -> feature Y is broken"), trace the full consumer call path before accepting OR rejecting the finding -- single-file grep proves local non-use, not global inertness (`agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.16)
4. Cross-check `[UNCERTAIN]` findings against Known Patterns Whitelist
5. Assign finding IDs: BLOCKERs -> [B1], [B2]...; ERRORs -> [E1], [E2]...; WARNINGs -> [W1]...; INFO -> [I1]...
6. Classify systemic findings, and carry forward the prior review's non-CLOSED systemic findings (see [Systemic Finding Classification](../references/review-classification.md#systemic-finding-classification) and [Class Closure and Carry-Forward](../references/review-classification.md#class-closure-and-carry-forward)). Set each one's Fix Owner, and draft feedback for each new `planwise`-owned one per [the review finding trigger](../references/feedback-drafting.md#the-review-finding-trigger)
7. Compute verdict (see [Verdict and Report](#verdict-and-report))
8. Write report to `{PlanPath}/Reviews/{Abbrev}-Review-{YYYY-MM-DD}.md`

---

## Team Path (Medium / Large / Very Large)

For plans with 2+ EIs, use full team with phase gating.

### Phase 1: Setup and Structural Gate

1. No team object exists. Each reviewer is a named agent that the main conversation spawns and addresses by `name`. Reviewers report to the orchestrator with `SendMessage` to `main`.

2. Spawn `structural-reviewer` as a named reviewer:

```
Agent(
  name: "structural-reviewer",
  subagent_type: "planwise:structural-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    You are reviewing plan {Abbrev} for structural integrity.

    Plan type: {Standard | Meta-Plan}
    Plan path: {PlanPath absolute path}
    All plan file paths: {list every file path in the plan}
    Review discovery fact sheet: {FactSheetPath absolute path} -- measured line,
    byte, and token counts, heading map, and check anchors for every plan file. Cite its
    row for any count you report; if your own reading contradicts it, re-measure
    and say explicitly that you re-measured.

    Read the plan files and check every item in your structural review protocol.

    Global numbering note: Spec numbers are assigned globally across all sprints.
    Non-sequential numbers within a single EI are expected, not errors.

    Report each finding as a separate SendMessage to "main" (the orchestrator).
    Use the finding format in your protocol.
    End with a SendMessage to "main": "Phase 1 complete, {N} findings reported"
    Plain-text output does NOT reach the orchestrator before its turn ends.
)
```

3. WAIT for the "Phase 1 complete" message from structural-reviewer. It arrives as a `SendMessage` to `main`. If structural-reviewer goes idle without it, read the `result` field of its idle notification: a named reviewer's plain-text reply arrives there, and only after your turn ends. Then send one status check: `SendMessage(to: "structural-reviewer", message: "Send your Phase 1 completion message to main now.")`. If still no response, proceed with any findings received so far.

4. If BLOCKERs received:
   - Write report with blockers only
   - STOP -- do not spawn Phase 2 reviewers. No team exists, so there is nothing to shut down or delete.

### Phase 2: Parallel Content Review

5. Determine reviewer composition by scale:

> [!decide] Team Composition
> | Scale | Plan Reviewers | Roles |
> |-------|---------------|-------|
> | MEDIUM (2-3 EIs) | 2 (+1 optional) | ei-reviewer, task-reviewer (+ scaffolding-hygiene-reviewer if Meta-Plan) |
> | LARGE (4-5 EIs) | 3 (+2 optional) | ei-reviewer, task-reviewer, dependency-reviewer (+ scaffolding-hygiene-reviewer, design-extension-reviewer) |
> | VERY LARGE (6+ EIs) | 4 (+2 optional) | ei-reviewer (batched), task-reviewer, dependency-reviewer, coverage-reviewer (+ both sub-role reviewers) |

6. Spawn ALL Phase 2 reviewers in parallel -- issue all Agent calls together in a single batch (do not wait between spawns):

**Role assignments for each reviewer:**

**EI Reviewer(s):**
```
Agent(
  name: "ei-reviewer-{N}",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    You are reviewing plan {Abbrev} for EI content integrity.
    Your assigned role: EI Reviewer

    Plan type: {Standard | Meta-Plan}
    Plan path: {PlanPath absolute path}
    EI files to review: {assigned EI file paths}
    ALL spec/source files: {all spec output paths -- full visibility required}
    Review discovery fact sheet: {FactSheetPath absolute path} -- measured line,
    byte, and token counts, heading map, and check anchors for every plan file. Cite its
    row for any count you report; if your own reading contradicts it, re-measure
    and say explicitly that you re-measured.

    Global numbering note: Spec numbers are assigned globally across all sprints.
    Non-sequential numbers within a single EI are expected, not errors.

    Check Known Patterns Whitelist before reporting:
    - Global numbering appearing non-sequential within a single EI is intentional
    - Cross-sprint spec references that appear orphaned to a single-sprint scope are valid

    Execute the EI Reviewer checklist from your protocol.

    Report each finding as a separate SendMessage to "main" (the orchestrator).
    Prefix uncertain findings (MEDIUM/LOW confidence) with [UNCERTAIN].
    End with a SendMessage to "main": "Phase 2 complete, {N} findings reported"
    Plain-text output does NOT reach the orchestrator before its turn ends.
)
```

For VERY LARGE plans, batch 2 EIs per ei-reviewer (max 3 ei-reviewers). If a reviewer would exceed ~80K context, split into separate reviewers.

**Task Reviewer:**
```
Agent(
  name: "task-reviewer",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    You are reviewing plan {Abbrev} for task quality.
    Your assigned role: Task Reviewer

    Plan type: {Standard | Meta-Plan}
    Plan path: {PlanPath absolute path}
    Task files: {list of task file paths}
    EI files (for reference): {list of EI file paths}
    Orchestration files: {list of orchestration file paths}
    Review discovery fact sheet: {FactSheetPath absolute path} -- measured line,
    byte, and token counts, heading map, and check anchors for every plan file. Cite its
    row for any count you report; if your own reading contradicts it, re-measure
    and say explicitly that you re-measured.
    Gate lint findings: {GateLintPath absolute path} -- mechanical findings from
    scripts/lint_verification_gates.py. Classify each Check 75 finding (a requirement
    surface with no owning task or no matching Output file) into your finding format.
    If the path reads `unavailable`, derive the requirement-to-task mapping yourself
    and say explicitly that you did.
    {DelegatedReviewBlock}

    Execute the Task Reviewer checklist from your protocol.

    Report each finding as a separate SendMessage to "main" (the orchestrator).
    Prefix uncertain findings (MEDIUM/LOW confidence) with [UNCERTAIN].
    End with a SendMessage to "main": "Phase 2 complete, {N} findings reported"
    Plain-text output does NOT reach the orchestrator before its turn ends.
)
```

**Dependency Reviewer** (LARGE / VERY LARGE only):
```
Agent(
  name: "dependency-reviewer",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    You are reviewing plan {Abbrev} for dependency accuracy.
    Your assigned role: Dependency Reviewer

    Plan path: {PlanPath absolute path}
    Task files: {list of task file paths}
    Orchestration files: {list of orchestration file paths}
    Review discovery fact sheet: {FactSheetPath absolute path} -- measured line,
    byte, and token counts, heading map, and check anchors for every plan file. Cite its
    row for any count you report; if your own reading contradicts it, re-measure
    and say explicitly that you re-measured.
    {DelegatedReviewBlock}

    Execute the Dependency Reviewer checklist from your protocol.

    Report each finding as a separate SendMessage to "main" (the orchestrator).
    Prefix uncertain findings (MEDIUM/LOW confidence) with [UNCERTAIN].
    End with a SendMessage to "main": "Phase 2 complete, {N} findings reported"
    Plain-text output does NOT reach the orchestrator before its turn ends.
)
```

**Coverage Reviewer** (VERY LARGE only):
```
Agent(
  name: "coverage-reviewer",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    You are reviewing plan {Abbrev} for requirement coverage.
    Your assigned role: Coverage Reviewer

    Plan path: {PlanPath absolute path}
    Master Plan: {master plan file path}
    Task files: {list of task file paths}
    Sprint plans: {list of sprint plan file paths}
    Review discovery fact sheet: {FactSheetPath absolute path} -- measured line,
    byte, and token counts, heading map, and check anchors for every plan file. Cite its
    row for any count you report; if your own reading contradicts it, re-measure
    and say explicitly that you re-measured.

    Execute the Coverage Reviewer checklist from your protocol.

    Report each finding as a separate SendMessage to "main" (the orchestrator).
    Prefix uncertain findings (MEDIUM/LOW confidence) with [UNCERTAIN].
    End with a SendMessage to "main": "Phase 2 complete, {N} findings reported"
    Plain-text output does NOT reach the orchestrator before its turn ends.
)
```

**Scaffolding Hygiene Reviewer** (MEDIUM/LARGE/VERY LARGE — Meta-Plan only):
```
Agent(
  name: "scaffolding-hygiene-reviewer",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    Your assigned role: Scaffolding Hygiene Reviewer
    Execute every Check listed under ## Sub-role: Scaffolding Hygiene Reviewer in your protocol.
    ...
)
```

**Design-Extension Reviewer** (LARGE/VERY LARGE — when audit/design-extension findings expected):
```
Agent(
  name: "design-extension-reviewer",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    Your assigned role: Design-Extension Reviewer
    {DelegatedReviewBlock}
    Execute every Check listed under ## Sub-role: Design-Extension Reviewer in your protocol.
    ...
)
```

**Destructive-Path Reviewer** (LARGE/VERY LARGE — when destructive-path or config-gated-change findings expected):
```
Agent(
  name: "destructive-path-reviewer",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    Your assigned role: Destructive-Path Reviewer
    Execute every Check listed under ## Sub-role: Destructive-Path Reviewer in your protocol.
    ...
)
```

**Verification-Gate Reviewer** (LARGE/VERY LARGE — when verification-gate findings expected):
```
Agent(
  name: "verification-gate-reviewer",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    Your assigned role: Verification-Gate Reviewer
    Execute every Check listed under ## Sub-role: Verification-Gate Reviewer in your protocol.
    Gate lint findings: {GateLintPath absolute path} -- mechanical verification-gate
    findings from scripts/lint_verification_gates.py, already measured against the live
    pre-edit tree. Read them and classify each one into your finding format rather than
    re-deriving the same gates by hand. The first line, `Coverage:`, says how many
    gates the linter ran. An `[UNCERTAIN] Refusal` or `[NOT RUN]` entry is a gate it did not run:
    derive that gate yourself and say explicitly that you did. If the path reads
    `unavailable`, derive them all yourself and say explicitly that you did.
    You hold no Bash. List each gate self-test you need, one scenario per line, for the lead
    to run one scenario per Bash call (see the Gate Lint Phase).
    ...
)
```

**Change-Surface Reviewer** (LARGE/VERY LARGE — when change-surface findings expected):
```
Agent(
  name: "change-surface-reviewer",
  subagent_type: "planwise:plan-reviewer",
  prompt: |
    First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.

    Your assigned role: Change-Surface Reviewer
    Execute every Check listed under ## Sub-role: Change-Surface Reviewer in your protocol.
    ...
)
```

7. Collect findings incrementally as each reviewer's SendMessage to main arrives.
8. Track completion: each reviewer sends "Phase 2 complete, {M} findings" to main before going idle. For a reviewer that goes idle without it, apply step 3's fallback and status check.

### Phase 3: Synthesis

9. **Deduplicate:** same file + same issue = merge; keep higher severity.
10. **Recompute delegated verdicts:** For each reviewer that returned a verdict label (GREEN/YELLOW/RED, NEEDS_FIXES/APPROVED, READY/READY-WITH-NOTES, or equivalent), recompute the classification from the reported finding counts using the task's stated classification rule. If the recomputed verdict differs from the reported label, use the recomputed verdict and log a meta-finding -- do NOT accept a verdict label without verifying it against the agent's own evidence. For cross-file control-flow claims ("symbol X never used in this file -> feature Y is broken"), trace the full consumer call path before accepting OR rejecting the finding -- single-file grep proves local non-use, not global inertness (`agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.16).
11. **Cross-check [UNCERTAIN] findings:**
    - Check against [Known Patterns Whitelist](../references/review-classification.md#known-patterns-whitelist)
    - Cross-check against other reviewers' findings
    - Confirmed -> promote to stated severity; contradicted -> discard as false positive
12. **Assign finding IDs:** BLOCKERs -> [B1], [B2]...; ERRORs -> [E1], [E2]...; WARNINGs -> [W1]...; INFO -> [I1]...
13. **Classify systemic findings:** For each confirmed finding (BLOCKER, ERROR, WARNING), determine one-off vs systemic (see [Systemic Finding Classification](../references/review-classification.md#systemic-finding-classification)). Then carry forward the prior review's non-CLOSED systemic findings (see [Class Closure and Carry-Forward](../references/review-classification.md#class-closure-and-carry-forward)). Set each systemic finding's Fix Owner, and draft feedback for each new `planwise`-owned one per [the review finding trigger](../references/feedback-drafting.md#the-review-finding-trigger).
14. **Compute verdict** (see [Verdict and Report](#verdict-and-report)).

### Phase 4: Report and Cleanup

15. Create `{PlanPath}/Reviews/` directory if it does not exist.
16. Write report to `{PlanPath}/Reviews/{Abbrev}-Review-{YYYY-MM-DD}.md` using [templates/review-report.md](../templates/review-report.md).
17. Leave finished reviewers idle. No team exists, so there is no shutdown handshake and nothing to delete.
18. If a reviewer never sent its completion message and is still running, stop it with `TaskStop`.
19. Output summary to user: verdict, finding counts by severity, systemic finding count, report path.

### Communication Protocol

> [!practice] Address the orchestrator as `main`
> Every reviewer sends each message with `SendMessage` to `main`. The orchestrator sends a status check to a reviewer by its `name`. A message to `main` arrives while the orchestrator is still working. See `references/agent-orchestration.md` §7 for the measured delivery behavior.

| Scenario | Channel |
|----------|---------|
| Report individual finding | `SendMessage` to `main` |
| Flag uncertain finding | `SendMessage` to `main` with `[UNCERTAIN]` prefix |
| Phase completion signal | `SendMessage` to `main` |
| Status check on an idle reviewer | `SendMessage` from the orchestrator to the reviewer's `name` |

### Idle Reviewer Behavior

> [!pitfall] Idle Reviewers
> **Problem:** A named reviewer goes idle after it sends its completion message. This looks like it stopped working.
> **Solution:** Idle is NORMAL and EXPECTED. Do NOT treat idle as an error, and do NOT wait for the reviewer to "come back". A named reviewer's plain-text output is not a report: it reaches the orchestrator only after the orchestrator's turn ends, in the `result` field of an idle notification. When a reviewer goes idle without its completion message, read that field, then send one status check.

---

## Reviewer Prompt Template

Every reviewer spawn prompt MUST include these eight elements:

1. **Plan context:** abbreviation, type (Standard / Meta-Plan), global numbering scheme note
2. **Scope:** explicit file paths to read (never assume inherited context)
3. **Checklist:** the phase-specific items (reviewers carry their own checklist via agent definition)
4. **Finding format:**
   ```
   [SEVERITY] Finding summary (one line)
   File: {relative path}
   Location: {section or line reference}
   Issue: {what is wrong}
   Fix: {concrete change -- file + what to modify}
   Confidence: HIGH | MEDIUM | LOW
   ```
5. **Uncertainty protocol:** flag `[UNCERTAIN]` for MEDIUM or LOW confidence; check Known Patterns Whitelist first before flagging
6. **Completion signal:** "Phase {N} complete, {M} findings reported"
7. **Delivery channel (BINDING for every spawn):** a named-reviewer spawn on the Team path MUST open with `First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.` `SendMessage` is a deferred tool; without the schema loaded, the reviewer's findings cannot be delivered. An unnamed No-Team spawn carries no pre-load. It instead says: do not load or call SendMessage, work the whole checklist without pausing, and deliver every finding in the final response. The reviewer's agent definition carries both rules in its own `## Startup` section — the spawn-prompt instruction is the belt-and-braces gate.
8. **Fact-sheet path (BINDING for every spawn, both paths):** the prompt MUST carry `Review discovery fact sheet: {FactSheetPath absolute path}` alongside the scope paths, with the consumption instruction — cite the row for any count reported; re-measure explicitly, and say so, when the reviewer's own reading contradicts it. Reviewers do not inherit the lead's context, so a reviewer that is not handed the path measures nothing and cites nothing, and the phase becomes a cost with no consumer. If the discovery pass failed and no sheet exists, pass `Review discovery fact sheet: unavailable` explicitly rather than omitting the line.

> [!constraint] Spawn prompts MUST front-load the SendMessage schema load
> WRONG — spawn prompt opens with `You are reviewing plan {Abbrev} ...` and the reviewer attempts `SendMessage(finding)` after its first read. The deferred-tool schema was never fetched; the call raises `InputValidationError` and the entire review (40-70K tokens of work for an EI reviewer) is silently lost — the orchestrator never receives the "Phase complete" message.
>
> CORRECT — spawn prompt opens with `First action: call ToolSearch(query: "select:SendMessage", max_results: 1) before reading any plan file.` followed by the role/scope/checklist content. Schema lands before any reporting attempt; the reviewer's messages to `main` are delivered.

> [!pitfall] Context Not Inherited
> **Problem:** Subagents and named reviewers start with fresh context -- they do NOT inherit the orchestrator's file reads, research, or analysis.
> **Solution:** Include all critical context in the reviewer's spawn prompt: plan abbreviation, structure type (Meta/Standard), numbering scheme, explicit file paths, and any relevant findings from earlier phases. Never assume shared state.

---

## Verdict and Report

| Condition | Verdict |
|-----------|---------|
| BLOCKER count > 0 | NEEDS_FIXES |
| ERROR count > 0 AND any ERROR lacks accept-risk justification | NEEDS_FIXES |
| All other cases | APPROVED |

### Report Persistence

- **Location:** `{PlanPath}/Reviews/` directory (create if not exists)
- **Naming:** `{Abbrev}-Review-{YYYY-MM-DD}.md`
- **Template:** [templates/review-report.md](../templates/review-report.md)
- **Multiple reviews:** Each review produces a new dated file; history is preserved

### Post-Report Actions

1. Update the plan's Master Plan with status `REVIEWED` (or `APPROVED` / `NEEDS_FIXES`)
2. Commit the report file by path: `git add -- "{PlanPath}/Reviews/{Abbrev}-Review-{YYYY-MM-DD}.md" && git commit -m "docs: Add plan review {Abbrev} {YYYY-MM-DD}" -- "{PlanPath}/Reviews/{Abbrev}-Review-{YYYY-MM-DD}.md"`. The path after `--` keeps entries that another session staged out of the commit, and the quotes keep a path with a space whole.
3. Output summary to user: verdict, finding counts by severity, systemic finding count, CLASS OPEN count, report path. When the user answers with words that change what the plan must do, whatever the verdict, add them to the requirements copy first, by item 4 of the [Requirements Capture Step](plan.md#requirements-capture-step)
4. For each systemic finding with a non-empty Other Known Instances row, the fix pass sweeps every listed path or records each unswept path in a backlog item. Write each disposition back into the row. A path left untouched keeps the finding at CLASS OPEN.
5. If **APPROVED**: "Plan validated. Execute with `/planwise run @{orch-path}`"
6. If **NEEDS_FIXES**: "Review found issues. Fix findings in the report, then re-run `/planwise review` or proceed to `/planwise run`". Name each CLASS OPEN finding with its untouched paths.
7. With the argument `--chain <chain id>`, items 5 and 6 print nothing, item 1 is skipped when the verdict is `findings` (the fix turn rebuilds, and the build writes the status), and every end of the review runs this item last, a blockers-only STOP included. Map the verdict: APPROVED is `clean`. NEEDS_FIXES is `findings` when every finding is fixable without the user, by the "Review fix pass (review.md `--chain`, plan chain)" row of `references/auto-mode-policy.md`. A finding that needs a user decision is `needs-user`, which stops the chain with `review-needs-user`. Run `plan_chain.py --boundary --run <chain id> --stage review --verdict <verdict>`, and add `--detail <the finding in one line>` for `needs-user`. A `clean` verdict hands off to the auto run, so add `--prompts-denied` when the session's tool list holds no `EnterPlanMode`. A name in the deferred-tools list counts as present. End the turn on the script's last line, as [`plan-chaining.md`](plan-chaining.md) heading "Rules of Every Chain Turn" and `references/plan-chain.md` heading "Marker Line" say.
