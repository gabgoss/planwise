---
description: Destructive-path and config-gated change requirements — interaction-matrix spec, independent test authorship, gated-branch pin discipline, pre-commit adversarial review, a lexical scorer's absent verdict is not evidence of absence (adjudicate before the writer runs), a similarity heuristic may only escalate in refuse-by-default tooling, and review convergence gated on consequence classes rather than severity labels, what the adversarial review must be told (seven case classes, the fix-diff review and the stopping rule), and an exemption modelled on a reference check copies the whole refusal condition, a destructive-step guard is verified through the producer of its condition, not by a read or an injected input, and a rollback-protected test cites a search of the callee's commit calls, the fix of a destructive finding is reviewed again on its own diff, and a fix that replaces a library primitive lists the error, platform and predicate semantics the primitive gave, and a plan whose design adds or widens a destructive disposition schedules the review task, fix round and re-review and prices them
consult-when: A branch can DELETE, OVERWRITE, MIGRATE, PRUNE or SWEEP user data — interaction-matrix spec, independent tests, adjudicating a lexical scorer's absent verdict before the writer runs, an escalate-only similarity heuristic, adversarial review gated on consequence classes, and an exemption that copies the whole refusal condition, a guard before a destructive step whose evidence is a read, a "reasoned" label or an injected input, and the producer of a guard's condition, a test that writes to or deletes from a real data store and relies on rollback for cleanup
---

# Destructive-Path and Config-Gated Change Requirements

**Purpose:** Requirements for any task that adds or extends a branch that can DELETE, OVERWRITE, MIGRATE, PRUNE, or SWEEP user data or user customizations.
**Extends session-plan-requirements.md §8; extracted to keep both comfortably within a single Read call.**

---

## 10. Destructive-Path & Config-Gated Change Requirements

*Applies to any task that adds or extends a branch which can DELETE, OVERWRITE, MIGRATE, PRUNE, or SWEEP user data or user customizations. For such code the ordinary per-task gates — lint clean, unit suite green, smoke passing, self-containment greps empty — certify nothing about the inputs and adjacent states nobody named. These requirements are a chain, not duplicates: §10.1 makes the spec cover the whole interaction matrix; §10.2 has an independent test task re-derive the contract; §10.3 pins the gated branch without disturbing default-path evidence; §10.4 backstops all three with an adversarial review before the commit, or, when the gate is DEFERRED, before the first live execution. §10.5 to §10.7 cover a destructive path that a similarity score or a severity label steers: §10.5 says a lexical scorer's "absent" verdict is not evidence of absence, so a semantic adjudicator runs before the writer; §10.6 says a similarity heuristic may only escalate toward refusal; §10.7 gates a review loop's convergence on consequence classes, not on severity labels. §10.8 and §10.9 cover what a review and a guard author each miss when the author of the feature also wrote its fixtures: §10.8 names the case classes the review brief must carry, requires a review of a fix diff, and sets the stopping rule. §10.9 says an exemption modelled on a reference check copies that check's whole refusal condition. §10.10 covers the guard itself: a guard before a destructive step is verified through the producer of its condition, not by a read of the guard or a test that injects the condition's value. §10.11 covers a test whose safety rests on a rollback: it cites a search of the callee's commit calls, because a rollback protects only a callee that does not commit. §10.12 covers the fix itself: each fix round's diff is reviewed again before commit, and a fix that replaces a library primitive first lists the semantics the primitive gave. §10.13 covers the plan: a design that adds or widens a destructive disposition schedules a review task, a fix round and a re-review, each priced.*

### 10.1 Enumerate the config-interaction matrix in the spec

> [!constraint] For any change that can DELETE user data, the spec enumerates the interaction matrix and assigns every cell an outcome — it does not transcribe the directive
>
> WRONG — the spec treats the failure modes the directive happened to name as the whole safety surface:
> "the user listed transfer-failure and backup-failure, so those are the safety cases."
>
> CORRECT — the spec decides every combination the target code region can produce:
> "the user listed two cases; the code region has four gates; the spec decides all combinations and says which the user's ruling covers."
>
> Four-step method:
> 1. **Enumerate at spec time.** Grep the target region for every config gate, opt-out, and degraded/fallback state that already influences the sibling branches (e.g. `get_upgrade_config()` keys, `not_analyzed`-style verdict stand-ins, absent-key fallbacks). Each one × the new behavior = a cell the spec must decide: proceed, preserve, or report.
> 2. **Precedence rule of thumb.** An existing protective opt-out must bind the NEW destructive branch at least as strongly as it binds existing branches — a more-customized file must never get weaker protection than a less-customized one. Any cell where the new branch is more aggressive than a sibling is a spec bug until explicitly ruled otherwise.
> 3. **Tests mirror the matrix, not the directive.** The regression class should have one case per cell, including the adjacent-gate cells — not just the failure modes the directive happened to name.
> 4. **Guard the mid-session path.** A spec authored from a chat directive under time pressure is exactly where adjacent-gate enumeration gets skipped. Make the grep-for-gates step mandatory before the spec is dispatched.

#### Reviewer Check 072 — Destructive-Path Spec Missing Interaction Matrix

- **Severity / Role / Type:** ERROR | Plan/Task Reviewer | NEW
- **What:** A task that adds or extends a branch which can DELETE, OVERWRITE, or MIGRATE user data MUST have a spec section enumerating the config-gate / opt-out / degraded-state interaction matrix, with a decided outcome per cell (proceed / preserve / report). A spec that names ONLY the failure modes the directive happened to mention, when the target code region has additional gates the sibling branches honor, is an ERROR — an adjacent opt-out the new destructive branch fails to consult is the likeliest silent-loss vector (a more-customized file getting weaker protection than a less-customized one).
- **Detection:**
  1. Identify tasks whose Objective / Execution Steps add or widen a delete/overwrite/migrate/prune/sweep branch.
  2. For each, check the task spec (or its Execution Input section) for an enumeration of the target region's config gates / opt-outs / degraded states with a per-cell outcome. Absence, or coverage of only the directive-named failure modes → ERROR.
  3. Apply the precedence rule: any cell where the new destructive branch is more aggressive than a sibling preserve/skip branch, without an explicit ruling, is a spec bug.
- **Finding template:**
```
[ERROR] Destructive-path spec missing config-interaction matrix
File: {task file path} | Location: spec / Execution Steps
Issue: Spec covers only directive-named failure modes; target region has additional gates ({list}) with no decided outcome — adjacent-opt-out silent-loss risk
Fix: Enumerate every config gate/opt-out/degraded state × the new behavior, decide each cell (proceed/preserve/report), and mirror the matrix in tests per references/destructive-change-requirements.md §10.1 | Confidence: HIGH
```

### 10.2 Schedule tests as an independent same-sprint task with a surface-don't-patch brief

> [!constraint] For a new primitive/module with a written contract, schedule its test suite as its own same-sprint task (fresh runner context, spec-first), before any consumer sprint wires it in
>
> Two disciplines make a spec-vs-implementation divergence productive instead of destabilizing:
> 1. **Independent test authorship in the same sprint.** A separate task (fresh context, spec-first reading) writing tests against the shipped artifact is a cheap adversarial re-derivation of the contract. Same-author self-verification tends to inherit the implementation's reading of the spec, so it misses the alternate readings the spec actually permits.
> 2. **"Surface, don't silently patch" in the test task's brief.** The test task is forbidden from editing the artifact under test (unless the fix is trivially correct and noted). A spec-vs-impl discrepancy therefore becomes a Recovery Issue + Cross-Task Coordination Flag routed to the consumer sprint, instead of the test author quietly changing the primitive or the assertion to force green — which would destroy the signal.
>
> **Route by failure direction, and classify before deferring:** a conservative divergence (the implementation over-preserves relative to the spec) → coordination flag to the consumer sprint, safe to defer; a divergence in the deleting direction (the implementation removes what the spec would keep) → blocker in-sprint.

### 10.3 Non-default-gated changes add gated-branch pins; keep absent-key pins as default-path evidence

> [!constraint] When new behavior is gated on a non-default config value and the default/absent-key path is deliberately unchanged, budget a NEW pinned test class — never a rewrite of the absent-key pins
>
> - Existing absent-key pins keep passing **by construction** — do not budget task scope to rewrite them. Budget a new pinned test class that sets the gating value explicitly and covers the gated branch plus its failure paths.
> - **Invert the signal.** If an existing absent-key pin DOES break during such a change, that is not "expected pin churn" — it means the default path changed, a spec violation to investigate, not an assertion to update.
> - At plan/spec time, phrase the requirement as "verify existing pins still pass unchanged (default path untouched) + add gated-branch pins," never "update the pinning tests" — the latter invites a runner to modify load-bearing default-path evidence.
>
> For review synthesis: a diff that rewrites absent-key pin assertions during a non-default-gated change is a red flag, not diligence.

#### Reviewer Check 073 — Absent-Key Pin Rewrite During Non-Default-Gated Change

- **Severity / Role / Type:** WARNING | Task Reviewer | NEW
- **What:** When a task's spec gates new behavior on a NON-default config value AND deliberately keeps the default/absent-key path unchanged, the test plan MUST add a new gated-branch pin class — NOT rewrite existing absent-key pin assertions. A task plan that budgets "update the pinning tests" (rather than "verify existing pins still pass unchanged + add gated-branch pins") is a red flag: absent-key pins are load-bearing evidence of default-path stability, and rewriting them during a change that keeps the default path fixed hides a possible default-path regression.
- **Detection:**
  1. Identify tasks whose spec gates new behavior on a non-default config value while stating the default/absent-key path is unchanged.
  2. Inspect the task's test plan / Success Criteria. If it directs rewriting existing absent-key pin assertions rather than adding a new pinned class that sets the gating value → WARNING.
  3. Invert the signal: if the plan expects existing absent-key pins to break, flag it — a broken absent-key pin means the default path changed (a spec violation to investigate), not routine pin churn.
- **Finding template:**
```
[WARNING] Absent-key pins rewritten during non-default-gated change
File: {task file path} | Location: test plan / Success Criteria
Issue: Spec keeps default path fixed but plan rewrites absent-key pin assertions instead of adding a gated-branch pin class — default-path evidence disturbed
Fix: Phrase as "verify existing pins still pass unchanged (default path untouched) + add gated-branch pins"; investigate any absent-key pin that breaks as a default-path regression | Confidence: MEDIUM
```

### 10.4 A green suite is not a review: pre-commit adversarial review for destructive diffs

> [!constraint] For any diff that adds or widens a destructive disposition (delete / overwrite / migrate), run an adversarial multi-agent review BEFORE the commit, or, when DEFERRED, before the first live execution, then fix-and-regression-test in the same session
>
> WRONG — treat per-task verification (lint + suite green + smoke) as sufficient to commit a new destructive path.
>
> CORRECT — run the adversarial review pre-commit; a fresh feature's tests are written by the same mind that wrote its bugs, so a green suite says nothing about the inputs nobody imagined (BOMs, block-style YAML, non-dict JSON cache entries, retry-after-crash staleness, filename collisions).
>
> "Run script verification" and "run code review" are DIFFERENT gates; the second is mandatory when the diff touches destructive dispositions, even when the first is fully green.
>
> The `DEFERRED` exception below governs every "before the commit" and "pre-commit" in this file, §10.12 included.

#### The disposition and its instrument

Only the user's `/code-review ultra` run counts as the gate's review. The user triggers it explicitly and it is billed, so a runner does not launch it on its own. When Claude tries to launch it, the CLI runs a local review instead (measured on Claude Code 2.1.332). A local `/code-review`, at any effort, does not satisfy the gate, even when its findings are fixed. "Adversarial review" in this file means that `/code-review ultra` run, never a review Claude ran.

Each review round has its own instrument:

- **The first review** is `/code-review ultra`, run by the user. The runner writes the §10.8 brief, naming the destructive surfaces, for the user to pass to that run.
- **Each later §10.12 fix-round review** may be a local `/code-review`, scoped to that fix diff's changed write paths. Those rounds re-check fixes, and they are not the gate's first adversarial pass.

The run handler's Step 4.5 records one state per diff, every session. The diffs are this session's own diff and each upstream diff a consumed flag names. The Summary's Verification Results row and the Step 4.6 line list them keyed by source, for example `this diff: N/A; upstream {session} diff: SATISFIED`.

| State | Meaning | Evidence |
|---|---|---|
| `SATISFIED` | The user ran `/code-review ultra` on this diff. Its findings are fixed, regression tests were added in the same session, and each fix round was reviewed again as §10.12 requires | The review's findings and the fix diff: its paths and the regression test names. The commit SHA comes from the Session Commit Pin after the push |
| `DEFERRED (user action required)` | The review has not run, and a downstream session owns the first live execution. The runner writes why it cannot run it in the flag row's Observation and the Summary Notes cell, and names the exact command for the user | The reason, the command, and the routed flag |
| `N/A` | The diff adds or widens no destructive disposition | The diff itself |

Recording a state the runner cannot show evidence for is a false report. A local review recorded as `SATISFIED` is one.

**The first live execution** of a destructive path is the first task whose Execution Steps deploy the build and run the host application, or otherwise run the path against real files or data. A task that only wires, builds or tests the path against fixtures is not one.

Route a `DEFERRED` state in this order, before staging:

1. Add a Recovery `Cross-Task Coordination Flags` row. Its Downstream Consumer is the session that owns the first live execution of the destructive path. Its Observation names the changed destructive paths and carries the §10.8 brief, the destructive surfaces by name. Before you name the Downstream Consumer, Grep the downstream task files' Execution Steps for a deploy, launch or real-data run step. Read each hit, and name the session and task of the first live execution in the row. When the downstream session is not scaffolded, take the session from the sprint plan. Then write `first live execution unverified at send` in the Observation.
2. Re-run the closeout writer, `closeout_session.py`, as a dry run and then with `--apply` (the run handler's Step 4.3 item 1 only), so it routes the new flag to that session's front door. A second run adds only the rows a block lacks.
3. Run Step 4.4 items 5 and 6, so the Summary names the flag's destination.
4. Write each diff's state into the Summary's Verification Results row, then stage.

When no downstream session owns the first live execution, the session cannot defer. It reaches `SATISFIED` before the commit. A `DEFERRED` state also counts as a pending user-action gate at the run handler's Step 4.3, so the plan stays `IN_PROGRESS — awaiting /code-review ultra` and its Resolves items stay PLANNING.

The gate fires when the diff adds or widens the disposition, not when the path first runs. A `DEFERRED` state is the one way a destructive diff commits before its review. It moves the review's deadline to the first live execution of the destructive path.

The receiving session consumes the flag with no new field or section:

1. Its normal flag routing (the run handler's Step 1.1a) carries the flag into the task that first runs the path. The flag's Observation names the paths and the brief. The receiver reads the commit from the upstream session's Recovery Session Commit Pin, as Step 1.1f already does. When no task in the session holds the first live execution, the flag is misrouted. Step 1.1a reports it as a Step 1.2a structural finding. The coherent option forwards the flag to the session that runs the path. Add a new Recovery `Cross-Task Coordination Flags` row for that session, and this session's closeout routes it.
2. Before the task that first runs the path dispatches, Step 3.1 logs `GATE_PENDING` and stops until the user has run `/code-review ultra` on that upstream diff. It logs the run in the Change Log before dispatch. The same check stops a task that runs a destructive path its own session's diff added, so that session cannot defer.
3. That session's Step 4.5 records `SATISFIED` for the upstream diff the flag names, with the review's findings and the fix diff.

### 10.5 A lexical scorer's absent verdict is not evidence of absence: adjudicate before the writer runs

> [!constraint] A containment score measures shared strings. Let a writer act only on adjudicated absence, never on a low score
> A cell written from a body section rarely shares strings with it when the body spreads the same facts across a lead-in plus a table, a fenced block, a numbered outline or a hard-wrapped paragraph. On such a corpus the scorer's high class is trustworthy in one direction only: a single body line at 0.75 or more is present. A low score says nothing. Treating "no string overlap" as "absent" and letting the writer act on it is the failure. The gate that follows cannot catch it, because a duplicate passes every size check.
>
> One session moved the prose in 193 index cells (640 sentence units, 151,189 characters) into the item files those cells describe, without duplicating what the files already said. The plan built a character-shingle containment scorer and classified every unit ALREADY-PRESENT, MISSING or AMBIGUOUS. It appended the MISSING set verbatim, sent only the AMBIGUOUS band to a semantic reviewer, and gated on byte arithmetic plus a duplication re-score. Three findings changed the run:
> - A hand-check of the three lowest-scoring units found one (score 0.15) whose content was present across a lead-in sentence and a table.
> - A probe scored every unit against 2-line windows. 46 of 121 scorer-MISSING units rose into the AMBIGUOUS band.
> - After the scorer was patched with that window, the reviewer screened the residual 77 MISSING units together with the 331 AMBIGUOUS ones. **70 of the 77 were present in substance.** The final append set was 3 units plus 8 split halves, 749 characters in 11 files. The plan as written would have appended 43,033 characters across about 57 files, and the byte gate would have passed.
>
> WRONG — the writer trusts the low tail:
> ```
> score ≤ low           →  MISSING    →  append verbatim        # 70 of 77 were present; byte gate PASSES
> score in (low, high)  →  AMBIGUOUS  →  semantic reviewer
> ```
> CORRECT — the writer acts only on adjudicated absence:
> ```
> score ≥ high on one body line   →  ALREADY-PRESENT (evidence: line + quote)
> otherwise                       →  semantic reviewer screens: present / missing / split
> reviewer MISSING ∪ split halves →  append once per file
> gate spot-reads the lowest-score ALREADY-PRESENT rulings, not the largest appends
> ```

Four operative points:

- **Classify the scorer's verdicts by what they can evidence, not by symmetry.** ALREADY-PRESENT needs one evidence line the auditor can read. MISSING is an absence claim a lexical instrument cannot make. Widen the band the semantic reviewer sees rather than trusting the low tail.
- **Sequence the semantic adjudicator before the writer.** The plan ran the writer on the MISSING set and the adjudicator on the AMBIGUOUS set in parallel. Reversing them removed the duplication risk and the "merge into the section the writer created" step in one move.
- **Hand-check the extremes, and treat a disagreement at the low end as a class finding.** One disagreement in three low-tail samples was the signal. The runner correctly declined to re-tune thresholds to fit it. The orchestrator's job was to measure how big the class was (one probe, 46 flips) and re-plan.
- **Move the gate's spot-check to where the asymmetric risk now sits.** With 749 characters appended, duplication was trivial to check. The residual risk was a wrong ALREADY-PRESENT ruling, which a later session would turn into permanent loss. The ten spot-reads went to the ten lowest-score ALREADY-PRESENT rulings instead of the ten largest appends.

**Applies to** any migration or dedup session where a mechanical similarity score decides what a writer copies: index-to-item harvests, documentation consolidation, changelog or note merges. It also applies to any plan whose hazard callout names a failure mode that the plan's own gate cannot measure. There the sequencing of writer and reviewer is the control, not the gate.

### 10.6 In refuse-by-default tooling a similarity heuristic may only escalate

> [!constraint] A heuristic may only move a case toward refusal, never toward "safe to drop"
> In a tool whose safety property is "refuse when unsure", similarity can flag AMBIGUOUS. Only an exact match after normalisation may declare content already present. This is the mirror of §10.5. There a lexical scorer's "absent" verdict was not evidence of absence. Here its "present" verdict is not evidence of presence either. In a destructive path the false "present" is the one that loses data.
>
> A migration tool rewrites a consumer's index and appends its prose to item files. Its contract was recognise-or-refuse: move every byte somewhere, or stop. It decided whether prose was "already present" in an item body with 5-character shingle containment of 0.75 or more. The runner and the tests treated that as dedup. A third adversarial review ran two real sentences through it:
> - The body says "should be removed" and the row says "should NOT be removed". Score: 0.87, so ALREADY-PRESENT.
> - The body says "Deferred to Q2" and the row says "Q4". Score: 0.85, so ALREADY-PRESENT.
>
> Both units would be skipped, the ledger would count them as deduplicated, and regeneration would delete the only copy of the differing fact. A near-duplicate is exactly the case where the difference is the information.
>
> WRONG:
> ```
> shingle_containment >= 0.75 → ALREADY-PRESENT → skip append          # negation scores 0.87
> ```
> CORRECT:
> ```
> exact normalised match → ALREADY-PRESENT
> similarity → AMBIGUOUS → refuse unless <flag> (the explicit append-ambiguous opt-in)
> ```
>
> Dry run on short stand-ins for the two pairs. A 5-character shingle containment scorer reported 0.77 for the negation pair and 0.90 for the changed-quarter pair, both at or above 0.75. An exact comparison after lower-casing and whitespace collapse reported no match on both. The longer real sentences scored 0.87 and 0.85.

**Test the rule with the near-miss pair.** The regression test feeds the negation pair and the changed-value pair. It asserts both come out AMBIGUOUS and that neither is skipped. A fixture of exact duplicates and clear misses never reaches the threshold band.

**Applies to** any migration, dedup, merge or prune tool that decides by similarity whether content is safe to discard.

### 10.7 Gate review convergence on consequence classes, not on severity labels

> [!constraint] Write the blocking consequence classes into the stopping rule, then classify each finding yourself
> Block on data loss, silent corruption and false success reports. Style and cost do not block. A rule keyed to the reviewer's labels can be satisfied by a label. Severity does not ratchet on agreement either: see [`verify-verdict-source.md`](verify-verdict-source.md) §3 (Severity Does Not Ratchet on Agreement). A stopping rule keyed on severity has the mirror gap.
>
> Each review round of one destructive diff found new defects: 10, then 10, then 10. To stop the loop the orchestrator set a convergence rule: "the third round blocks only on HIGH findings". Round three returned 0 HIGH and 4 MEDIUM, two of them confirmed silent data loss. Applied mechanically, the rule would have shipped them. The reviewer's severity label measured its confidence and scope, not the consequence to a consumer.
>
> WRONG:
> ```
> convergence: "block on HIGH only" → 0 HIGH → ship          # 4 MEDIUM were data loss
> ```
> CORRECT:
> ```
> convergence: block on {data loss, silent corruption, false success}, classified by the orchestrator
> ```

**Applies to** any iterative review loop that needs a stopping rule, and any destructive diff reviewed pre-commit under §10.4.

### 10.8 What the adversarial review must be told, and when it stops

> [!constraint] The runner that wrote each feature also wrote its fixtures. A review finds defects in the cases nobody fixtured
> The per-task gates check that the code does what its author tested. For a destructive disposition, run the adversarial review of §10.4 before commit, or, when DEFERRED, before the first live execution, as a gate distinct from the suite. A green suite, a clean lint and a PASS sweep are not evidence against the case classes below.
>
> One session added repair flags and budgeted changelog parts to a migrator that overwrites item files, rewrites the index and re-splits changelogs. Each of five tasks passed its own gates: tests, lint, the identifier battery and module size. The orchestrator recomputed each gate independently. The verification task reported all six closing gates PASS on 1,207 passed and 0 failed.
>
> A separate adversarial code review returned 10 correctness findings and 1 identifier leak. A fix pass checked each finding against the code. **13 of 14 were confirmed and none was refuted.** The remaining one was a genuine contradiction in the design, which the user decided. The confirmed defects included:
> - **Silent data loss:** `--reconcile index-wins` overwrote `blocks:` after the edge union and deleted an edge that only the dependencies table recorded.
> - **Stale state:** a re-split into fewer changelog parts left the old higher-numbered parts on disk.
> - **A false budget claim:** a part could exceed the budget while the run printed "within budget".
> - **An unguarded destructive path:** `--split-changelog --write` skipped the git dirty-tree gate.
> - **A broken resume:** after an interrupted `--write`, the rerun refused the files it had already repaired.
> - **A leak no gate could see:** two docstrings named a session folder, and neither leak predicate listed a session token.

Name these case classes in the review brief. Each one produced defects that nobody wrote a fixture for:

| Case class | Shape of the defect |
|------------|---------------------|
| Interaction | Two flags, each correct alone, conflict in combination |
| Shrink | The layout gets smaller rather than larger |
| Interruption | A rerun after a partial write, or a failure after the first replace |
| Rerun | A second run in the same state backs up half-migrated files over the true pre-images, or appends every note again because the "already present" test used the pre-image's newline |
| Alternate path | The same operation through a second entry point that skips a guard, or through CRLF input |
| Unfixtured input | A BOM on part 1, an unclosed comment, a symlinked copy that writes through to the shipped file, a `paths:`-only edit treated as unedited, CRLF on one copy, a flag whose value is `off` |
| Scope | A project-scope run copies a deep, path-scoped project file over the global copy that every project loads |

An alternate path includes a dry run that hits the dirty-tree gate before its own branch, a standalone CLI, an already-migrated branch that regenerates with no backup, and two casings of one path.

Six rules follow:

- **Give the review the destructive surfaces by name.** List each overwrite, delete and re-split path, byte preservation, refuse-or-guess behaviour, and any known edge case. A focused brief found a part-over-budget defect that the task had written off as unreachable ("toy budget only"). In four recurrences the brief named suspected defects, the review confirmed them, and it found more in the same neighbourhood.
- **Verify every finding before fixing it, and route design contradictions to the user.** The fix runner confirms or refutes each claim against the code. It fixes only the confirmed ones and writes a regression test for each that fails on a pre-fix copy. It does not change behaviour where the design contradicts itself.
- **A conservation proof, a golden proof, a release dry run and a mutation score do not replace the review.** A golden proof against a hand migration showed 77 deltas and 0 unexplained. It missed a CRLF/LF mix and an unclosed comment because its base tree had neither. A ledger line `Unaccounted: 0` was a tautology, because it summed only what had been collected. A mutation score of 8 of 8 classes caught measured the tests against breaks the author could think of. The runner chose each mutation, and the mutations probed behaviours its own fixtures already covered. A review then returned 10 findings, and the fix runner reproduced all 10 with a test that failed first. Re-run a release dry run after fixes that touch the upgrade path.
- **Review the fix diff of every destructive finding.** A fix that changes what one function answers moves every other function that answers the same question. The first review cannot see that, because the fix did not exist yet. In one session a first review returned 9 findings, one a data-loss path in the previous session's code. A review of the fix diff then found 10 more, including two inconsistencies the first fix itself created: a `paths:`-aware verdict disagreed with the refresh condition and with the copy classifier. The second round cost one dispatch. A changed shared predicate is one way a fix moves code the first review saw. §10.12 (The Fix of a Destructive Finding Is Itself a Destructive Change) scopes the follow-up round and covers a fix that replaces a library primitive.
- **Stop when a round finds nothing destructive.** Round two had no data-loss finding, so the session fixed it and committed without a third review. Bound the loop by consequence class, not by an empty findings list. §10.7 (Gate review convergence on consequence classes, not on severity labels) names the blocking classes.
- **Widen a leak predicate from a term list toward a shape.** When the review finds a leak the predicate missed, add the shape to every downstream copy of the battery. A session token is one such shape.

**Applies to** any session whose diff adds or widens a delete, overwrite, migrate, prune or sweep disposition. It matters most when one runner wrote both the feature and its tests. It applies to any planned session that ends in a "verification" task. That task re-runs the same questions, so its PASS does not replace the review.

### 10.9 An exemption modelled on a reference check copies its whole refusal condition

> [!constraint] A fix that makes one failing test pass is shaped by that test's fixture. The reference check it imitates refuses on more than one condition, and the other conditions carry the safety property
> When an exemption is modelled on a reference check, copy its whole refusal condition, not the clause that matches the failing fixture. §10.1 (Enumerate the config-interaction matrix in the spec) lists the gates a new branch must consult. This section covers the exemption a new branch copies from one of them.
>
> A backlog index generator gained a guard: `--write` refuses an index that still has the hand-authored (legacy) table shape, so the generator cannot overwrite prose that was never migrated. The first version broke a protected migrator test. After a migration, an index with a custom name keeps a legacy-shaped table whose footer is a pointer to the changelog, and the guard refused it.
>
> The runner exempted any table whose footer matched the migrator's pointer regex (`POINTER_RE`). The fix reused the migrator's own idiom, so it looked principled, and the protected test passed. The review found the flaw. The migrator accepts a pointer footer only when three more conditions hold:
> - The pointer names this index's own changelog.
> - That changelog exists and is populated, not missing or header-only.
> - No row prose is still pending migration.
>
> The exemption checked none of them. After a `write_failed`, or after a hand edit, the next `--write` would pass the guard and overwrite prose that existed only in the table, with no backup.
>
> ```
> WRONG — exempt on the one clause the failing fixture satisfies:
> if POINTER_RE.search(footer): return OK            # foreign pointer, missing changelog, pending prose all pass
>
> CORRECT — call the reference predicate and require its accepted state:
> if changelog_state(index, footer) == "populated" and no_pending_prose(index): return OK
> # tests: foreign pointer → refuse; missing changelog → refuse; header-only changelog → refuse
> ```

Four rules:

- **Read the reference predicate end to end.** List every state it refuses. Mirror each one, or state in writing why it does not apply.
- **Prefer calling the reference predicate over re-implementing it.** The final fix moved the migrator's `_changelog_state` into the shared support module. The migrator delegates to it unchanged, and its 27 protected tests prove that. The guard then requires `populated`, so the two checks cannot drift apart.
- **Write one test per refused state, not one test for the accepted state.** The first fix had a positive test only (the pointer footer passes). The review fix added negative tests for a foreign pointer, a missing changelog and a header-only changelog. Each one fails when its clause is reverted.
- **Name what the exemption cannot check.** Pending row prose needed the migrator's full plan, and the generator could not import it without a cycle. Record that check as a named backlog candidate instead of silently leaving it out.

**Applies to** any guard, refusal or safety check that gains an exemption to unblock a failing test, especially a protected or pinned one. It applies to any code that imitates a sibling module's predicate through a shared regex or constant rather than calling the predicate.

### 10.10 A Guard Has Two Halves: Its Condition and the Producer It Reads

> [!constraint] Verifying a destructive guard means verifying the producer of its condition
> A guard has two halves. The condition tests a value. The producer is the code that writes that value. A read of the guard, or a test that sets the value directly, verifies the condition alone. It does not show that the producer can ever emit the triggering value.
>
> In one reported run, a guard raised an error when a failure list was non-empty, before a destructive step. Only exception handlers appended to the list. The library reported failure through return values, so no exception fired and the list stayed empty. The guard was dead, and a failed fetch counted as success. Three certifications read green:
> - A verification report labelled the branch "reasoned, guard code read and confirmed present".
> - Ten tests set the failure list directly and asserted the guard raised.
> - A live run had every fetch succeed, so the guard never had a reason to fire.
>
> Before the fix, the failure count was 0 and the fetched count was 2. After the fix, the failure count was 1 and the fetched count was 1, and the guard fired.
>
> WRONG — the guard is certified from its own half only:
> ```text
> Verification: reasoned - guard code read, confirmed present.
> Tests: 10 tests set failures = ["x"] and assert the guard raises.
> Live run: every fetch succeeded.
> ```
> CORRECT — the producer is named, and one test drives it end to end:
> ```text
> Guard: raise if failures is non-empty, before the delete step.
> Producer: the fetch wrapper appends to failures, and only inside its except block.
> Reachability: the library returns an error object and raises nothing, so the wrapper never appends.
> Test: a stub fetch returns the library's real failure value. The test runs the real wrapper and
>       asserts the guard raises and the delete step does not run.
> Both directions: the test fails on the pre-fix artifact and passes on the fixed artifact.
> ```

Five rules:

- **Make the task brief name the producer.** A brief that adds or relies on a guard names the producer of the guard's condition. It also carries a verification step that proves the producer can emit the triggering value.
- **Treat "reasoned" as existence, not reachability.** A "reasoned" or "confirmed present" label means the guard code exists. It says nothing about whether the guard can fire. Word the report so the two are separate, such as "present: confirmed. Reachable: not exercised".
- **Keep an unexercised destructive guard unverified.** That status holds until a test drives the guard end to end through the real producer. An injected input shows that the guard reacts to a value. It does not show that the value can occur.
- **Name the producer of its condition at review time.** For every guard, search for each writer of the value the guard reads. Confirm that one of them can emit the triggering value through the failure channel the dependency really uses. This takes one search, and it belongs before the destructive step ships.
- **Prove the fix in both directions.** Run the new test against the pre-fix artifact and confirm it fails. Then run it against the fixed artifact and confirm it passes. `gate-instrument-proof-obligations.md` §10 obligation A states the full method. A guard test that never ran against known-bad input is itself unverified.

#### Reviewer Check 122 — Destructive Guard Evidenced Only by a Read or an Injected Input

- **Severity / Role / Type:** ERROR | Destructive-Path Reviewer | NEW
- **What:** A task that adds or relies on a guard before a delete, overwrite, migrate, prune or sweep step MUST name the producer of the guard's condition. It MUST evidence the guard with a test that drives the real producer. A code read, a "reasoned" label or a test that injects the condition's value is existence evidence only.
- **Detection:**
  1. List each guard, refusal or abort condition that stands before a destructive step in the task, its Execution Inputs or its verification report.
  2. For each, find the producer of the value the condition reads. Flag a guard whose brief or report names no producer.
  3. Flag a guard whose only evidence is a code read, a "reasoned" or "confirmed present" label, a test that sets the condition's value directly, or a live run in which the triggering value never occurred.
  4. Flag a guard fix whose test was never run against the pre-fix artifact.
  5. A guard that names its producer, has a test that drives the real producer to the triggering value, and shows that test failing on the pre-fix artifact and passing on the fixed one is not a finding. A step that destroys nothing is not a finding.
- **Finding template:**
```
[ERROR] Destructive guard evidenced only by a read or an injected input
File: {task or report file path} | Location: {the guard or the verification line}
Issue: The guard "{quoted guard}" stands before "{destructive step}" and its only evidence is {a code read | a reasoned label | an injected input | a live run that never hit the trigger}. {No producer of its condition is named | The producer was never driven to the triggering value}
Fix: Name the producer, add a test that drives it end to end to the triggering value, and show the test failing on the pre-fix artifact and passing on the fixed one, per references/destructive-change-requirements.md §10.10 | Confidence: HIGH
```

### 10.11 A Rollback Protects Only a Callee That Does Not Commit

> [!constraint] A test whose safety rests on `rollback()` or on "no commit" cites a search of the callee's commit calls
> A rollback undoes only the writes the callee leaves uncommitted. When the code under test calls `commit()` itself, the first call commits every row the test inserted before it. The same call commits any change a known-bad control makes afterward. The test then leaves its fixture rows in the store, and the control can delete real rows for the keys it targets.
>
> The claim "the test rolls back" and the claim "every writer commits" each read as correct alone. They sit in different sections of a plan or its Execution Input, so extraction, scaffolding and structural review pass both. Only a search of the callee's commit calls puts the two side by side.
>
> One scaffolded sprint specified integration tests for eight database writers. Each test inserted one live row, called the writer with `origin='backfill'`, asserted the live row survived, then called `rollback()` in a `finally`. A known-bad control called the same writer with `origin='live'` and asserted the row was gone. The same Execution Input stated that every writer commits explicitly with `conn.commit()` in its `try`. A task reviewer found the conflict by searching the writer modules for `.commit()` and counting nine call sites. As written, the first writer call would have committed the pre-inserted row. The control's DELETE would have removed real production rows. The sprint's own gate counted `backfill` rows after the test, so it could not see damage to `live` rows.
>
> WRONG — the safety claim rests on the rollback, and nothing checks the callee:
> ```text
> Test: insert one live row; call writer(origin='backfill'); assert the live row survives; rollback() in a finally.
> Control: call writer(origin='live'); assert the row is gone.
> Gate: backfill row count = 0 after the test.
> EI, 40 lines earlier: "every writer commits explicitly (conn.commit() in its try)".
> ```
> CORRECT — the callee's commit calls are searched, the mechanism is named, and the gate counts what the control could destroy:
> ```text
> Callee search: 9 commit() call sites in the writer modules, so the writers commit and a rollback protects nothing.
> Mechanism: the test connection is a commit-swallowing proxy (commit() is a no-op), and the control targets a scratch key that holds no real row.
> Gate: a second connection counts the rows the control could destroy before and after the run. The counts match.
> ```

Four rules:

- **Search the callee before trusting a rollback.** The plan or task cites a search of the code under test for `commit()` calls, with the count. A cited count of zero lets the rollback stand. Any other count means the callee commits.
- **Name a neutralising mechanism when the callee commits.** Two work: a commit-swallowing connection proxy, and a scratch key that holds no real row. State which one the test uses. Reading "the writers commit" in one place and "the test rolls back" in another is not a mechanism.
- **Count on a second connection, before and after.** The test's own connection sees its own uncommitted writes, so it cannot show what reached the store. A second connection reads only committed rows.
- **Count the rows the known-bad control could destroy.** A gate that counts only the rows the test wrote misses damage to rows the test never touched.

**Applies to** any test that writes to or deletes from a real data store and relies on rollback, or on the absence of a commit, for cleanup. It also applies to any Execution Input that states both a rollback-based cleanup and a callee that commits.

#### Reviewer Check 133 — Rollback-Protected Test Against a Committing Callee

- **Severity / Role / Type:** ERROR | Task Reviewer | NEW
- **What:** A test whose safety or cleanup rests on `rollback()`, on "no commit" or on "the transaction is never committed" MUST cite a search of the callee's commit calls. When the callee commits, the test MUST name a neutralising mechanism and a before-and-after row count read on a second connection. Without them the rollback protects nothing, and a known-bad control can destroy real rows.
- **Detection:**
  1. List each test in the task, its Execution Input and its verification plan whose cleanup or safety claim is a rollback, "no commit" or "the transaction is never committed".
  2. Flag a test that cites no search of the callee's commit calls.
  3. Flag a test whose callee commits, per the cited search or per any Execution Input or plan sentence such as "every writer commits", and that names no neutralising mechanism.
  4. Flag a named mechanism that has no before-and-after count on a second connection.
  5. A cited search showing zero commit calls is not a finding. A named mechanism with a second-connection count is not a finding. A test that touches no real data store is not a finding.
- **Finding template:**
```
[ERROR] Rollback-protected test against a committing callee
File: {task or Execution Input file path} | Location: {the test or the sentence stating the callee commits}
Issue: The test "{quoted test}" relies on {rollback | no commit} for safety, and {it cites no search of the callee's commit calls | the callee commits ({quoted sentence or cited count}) and no neutralising mechanism is named | the mechanism has no second-connection before-and-after count}
Fix: Cite a search of the callee's commit calls. If it commits, name a commit-swallowing proxy or a scratch key that holds no real row, and add a before-and-after count on a second connection, per references/destructive-change-requirements.md §10.11 | Confidence: HIGH
```

### 10.12 The Fix of a Destructive Finding Is Itself a Destructive Change

> [!constraint] Review each fix round's diff before the commit, and list what a replaced primitive gave before replacing it
> A green suite plus one regression test per finding proves the findings are closed. It cannot show that the fix has no new path to data loss, because no test exists for a path nobody has found yet. §10.4 requires the first review. This section covers every round after it.
>
> One session added a writer that deletes and replaces sections in item files. The pre-commit review returned 10 findings. A fix runner fixed seven, each with a test that failed before the fix and passed after it, and the suite was green. A focused review of the fix diff then confirmed 6 new data-loss or stuck cases that the fix introduced or left reachable. A third review of the next fix confirmed 2 more defects and a design-level stuck path. The suite was green each time, and each regression test proved only the case it was written for.
>
> WRONG — fix the findings, see green, commit:
> ```text
> review -> 10 findings -> fix + 8 regression tests -> 521 passed -> commit
> ```
> CORRECT — review the fix diff before the commit, and stop when a round confirms nothing destructive:
> ```text
> review -> fix + tests -> review the FIX diff (write paths only) -> 6 confirmed -> fix + tests
>        -> review again -> 2 confirmed + 1 design gap -> fix + tests -> commit
> ```

Four rules govern each follow-up round:

- **Scope each follow-up review to the changed write paths.** Ask only for confirmed cases with a concrete input. A focused round cost about a third of a full one.
- **Ask the reviewer to reproduce each case.** A probe against the working tree turns each finding into a decision rather than a debate.
- **Change the design when successive rounds share one root cause.** Stop patching cases. In the session above, the root cause was a section boundary that the writer inferred from text it did not own.
- **Stop when a round confirms no finding in a blocking class.** §10.7 (Gate review convergence on consequence classes, not on severity labels) names the classes: data loss, silent corruption and false success.

#### A fix that replaces a library primitive inherits everything the primitive did

A fix that swaps a standard-library primitive for hand-written code loses every behaviour the primitive gave for free. A review found that a backup prune could follow a symlink or junction out of the project. The fix replaced `Path.rglob` with a hand-written walk that refused links, and it detected junctions with `Path.is_junction`. Every new test passed, and the full suite was green. The next review round found three defects in that fix:

- `rglob` silently skips an unreadable directory. The walk raised `PermissionError` there, so one locked folder aborted the upgrade after the artifact refresh and before the version pin.
- `Path.is_junction` exists only on Python 3.12 and later. On 3.10 and 3.11 a junction read as a plain directory, so the prune still deleted files in the junction's target, which was the defect the fix was for.
- The cleanup that called the walk ran outside any `try`, after the deletions and before the prune log was written.

The round after that found that the replacement junction check treated every reparse point as a link. Cloud-sync placeholders are reparse points too, so a synced project mis-reported every pair. CPython's own `ntpath.isjunction` and `shutil.rmtree` check `st_reparse_tag` for this reason. The rounds returned 10, then 10 (4 of them introduced by the first fixes), then 9 findings, the last with no unguarded delete.

Before writing the replacement, list what the primitive gave:

| The primitive gave | Ask of the replacement |
|---|---|
| Error handling (`rglob` skips an unreadable directory) | What does mine do on `PermissionError` or `OSError`? A sweep that promises not to abort never raises here |
| Platform coverage (`Path.is_junction` is 3.12 and later) | Does mine work on every Python and platform the project supports? |
| A precise predicate (`st_reparse_tag` names the link tags, not "any reparse point") | Does mine match the primitive's definition, or a looser proxy? |

WRONG — the replacement drops the primitive's error handling and leans on a version-gated predicate:
```python
def _walk(root):                                   # replaces root.rglob("*")
    for p in root.iterdir():                       # raises on an unreadable dir; rglob skipped it
        if p.is_symlink() or p.is_junction():      # is_junction: absent before 3.12
            continue
```
CORRECT — an unreadable directory is surfaced, and the link test reads the reparse tag on every version:
```python
def _walk(root):
    try:
        entries = list(root.iterdir())
    except OSError:
        return [], [root]                          # surface as unreadable; never treat as empty or clearable
    ...

def is_link(p):                                    # symlink and mount-point tags only, on every Python
    if os.path.islink(p):
        return True
    st = os.lstat(p)
    if not getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    return getattr(st, "st_reparse_tag", 0) in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT)
```

**Applies to** every fix round for a finding on a delete, overwrite, migrate, prune or sweep path. It also applies to any change that replaces `rglob`, `os.walk`, `shutil.rmtree` or a `Path.is_*` predicate with hand-written traversal, most of all Windows link handling (symlinks, junctions and cloud reparse points).

### 10.13 Plan the Review Layer When a Design Adds a Destructive Disposition

> [!constraint] A design that adds or widens a delete, overwrite, migrate, prune or sweep branch schedules its review rounds as tasks
> §10.4 and §10.12 act at run time and at review. A plan that schedules no task for them meets them at closeout. The rounds are then unplanned and unpriced, and the estimate grows after the user approved it.
>
> WRONG — the plan ends at the suite, and the review arrives at closeout:
> ```text
> T1 write the path -> T2 tests -> T3 verification sweep and live run
> ```
> CORRECT — the review layer sits between the last destructive write and the first proof:
> ```text
> T1 write the path -> T2 tests -> T3 REVIEW-D -> T4 fix round -> T5 re-review -> T6 verification sweep and live run
> ```

The layer has three tasks:

| Task | Runs in | Work |
|---|---|---|
| REVIEW-D | main session, asks the user | Write the §10.8 brief that names each destructive surface, then wait for the user's `/code-review ultra` run |
| Fix round | the session's Execution Strategy | Verify each finding, fix the confirmed ones, and write each regression test to fail on a pre-fix copy first |
| Re-review | main session, runs a skill | Run a local `/code-review` on the fix diff's changed write paths, and stop per §10.7 |

Seven rules place, price and mark the layer:

- **Cite.** Each task that adds or widens such a branch lists this file in its Required Context, on a row scoped to the sections that apply, §10.1 at least.
- **Gate.** The Orchestration and Recovery files keep the `User-Action Gate` section. Its row names the brief and the `/code-review ultra` command under Hands the User, and the fix-round task under Blocks Task.
- **Order.** REVIEW-D depends on the last task that writes a destructive path. Every measure, proof, verification-sweep or first-live-execution task of the layer's session depends on the re-review task.
- **Later session.** The layer may sit in the session that owns the first live execution. The session that writes the path then records `DEFERRED (user action required)` and routes the flag as §10.4 states. It may run its own tests and sweep, and it never runs the path live.
- **Price.** Each of the three tasks is a Session Task List row inside Total Estimated. Price the fix round from the destructive files and their tests.
- **One pair.** The plan schedules one fix round and one re-review. The layer's own fix round needs no second layer.
- **Further rounds.** A re-review that confirms a finding in a §10.7 blocking class makes another fix and review round mandatory (§10.12). Record and price that round as a Scope-Expansion Decision ([`read-confirm-act-protocol.md`](read-confirm-act-protocol.md) §1.2). The decision never waives the round.

Enforced by: plan-lint Check 94 (`scripts/lint_gate_checks_destructive.py`). It warns when a session's task file cites this file, and no `User-Action Gate` row of that session, or of a later session of the plan, names `/code-review ultra` under Hands the User. It reads neither the layer's order, its price nor the paths a later review covers, and it misses a destructive task that cites no reference.

#### Reviewer Check 144 — Destructive Disposition With No Planned Review Layer

- **Severity / Role / Type:** ERROR | Task Reviewer and Destructive-Path Reviewer | NEW
- **What:** A plan with a task that adds or widens a delete, overwrite, migrate, prune or sweep branch MUST schedule the three tasks of §10.13. They come before the first live execution and before every proof of their own session, and the session estimate prices them.
- **Detection:**
  1. List the tasks whose Objective or Execution Steps add or widen such a branch. A task that only tests the path against fixtures is not one. A plan with no such task has no finding.
  2. Find the REVIEW-D, fix-round and re-review tasks, in the same session or in the session that owns the first live execution. Flag each task that is absent.
  3. Flag a measure, proof, verification-sweep or first-live-execution task of the layer's session that does not depend on the re-review task. Flag a live run of the path in an earlier session. Flag a REVIEW-D task that can run before the last destructive write.
  4. Flag a layer with no `User-Action Gate` row that blocks the fix-round task.
  5. Flag a layer task that has no Session Task List row inside Total Estimated.
  6. Flag a plan that puts a local `/code-review` in the place of the user's `/code-review ultra` (§10.4).
  7. Flag a task from step 1 whose Required Context holds no row for this file.
- **Finding template:**
```
[ERROR] Destructive disposition with no planned review layer
File: {Orchestration or task file path} | Location: {the task that adds or widens the disposition}
Issue: {task id} adds or widens {disposition} and the plan {schedules no review layer | omits {REVIEW-D | fix round | re-review} | runs {task id} before the re-review | has no User-Action Gate row | does not price {task} | substitutes a local review for /code-review ultra | names no Required Context row for the reference}
Fix: Schedule the three tasks, order every proof and first live execution after the re-review, price each task, and list the reference in each such task's Required Context, per references/destructive-change-requirements.md §10.13 | Confidence: HIGH
```

---

*Anchor: [session-plan-requirements.md](session-plan-requirements.md) §8 Required Files Per Level, Execution Strategy (the DELEGATED-trigger canonical). Companion: [task-file-and-tracking-requirements.md](task-file-and-tracking-requirements.md).*
