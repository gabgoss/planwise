---
description: Every Before/After gate records its measured pre-edit value inline beside its post-edit expectation, written from a run against the live pre-edit tree (§10.1); a gate whose pre-edit value already satisfies its expectation is vacuous by construction and is rewritten, never shipped with a caveat (§10.2); a gate target is classified session-owned or shared, and a shared target asserts a delta from a Before derived in the same invocation, a roster count is a shared target, and a planning-time ceiling on a write-set file that a peer commit moved is re-measured at each CONFIRM, traced per commit and put to the user, and a gate that counts rows by a stored task id measures the live table and adds a second key (§10.1.2); a Before reading finishes in the foreground before the first edit and a snapshot file lands on its own side of the snapshot (§10.1.3); a preservation gate is marked `invariant:` on the annotation line (§10.3); why the annotation and not only the discipline, and the WARNING/ERROR split (§10.4); Reviewer Check 082.
consult-when: Writing or reviewing an After-block gate, an exit-criterion gate or a Success Criteria row that states an expectation — every gate records its measured pre-edit value (§10.1), an absence gate whose pre-edit reading is already empty records a `control:` run in which a match was present (§10.1), a gate target is classified session-owned or shared and a shared target asserts a delta from a Before derived in the same run, a roster count is a shared target, and a planning-time ceiling on a write-set file a peer commit moved is re-measured at each CONFIRM, traced per commit and put to the user, a gate that counts rows by a stored task id measures the live table and adds a second key (§10.1.2), a Before reading finishes in the foreground before the first edit and a snapshot file lands on its own side of the snapshot (§10.1.3), a value that already satisfies the expectation is vacuous and is rewritten (§10.2), a preservation gate is marked `invariant:` (§10.3), Check 082
paths: {planwise_root}/{plans_dir}/**
---

# Gate Pre-Edit Baseline (Every Gate Records Its Measured Pre-Edit Value)

**Purpose:** A verification gate answers one question, did the work happen, and it can only answer it if its value differs before and after the work. This file holds the annotation grammar, the vacuity test, the preservation exemption and the reviewer check. Split from `verification-task-authoring.md` on 2026-10-08. Section numbers are kept from that reference, so an existing `verification-task-authoring.md §N` citation translates by filename alone. The family index is `verification-task-authoring.md`.

**Read this when** you write an After-block gate or a Success Criteria expectation over a measured value, you review one, or `scripts/lint_verification_gates.py` reports Check 1 or Check 2.

## Table of Contents

- [10. Every Gate Records Its Measured Pre-Edit Value](#10-every-gate-records-its-measured-pre-edit-value)
  - [10.1 The annotation](#101-the-annotation)
    - [10.1.1 Scope the measurement to the gate's population](#1011-scope-the-measurement-to-the-gates-population)
    - [10.1.2 Classify each gate target session-owned or shared](#1012-classify-each-gate-target-session-owned-or-shared)
    - [10.1.3 A Before reading finishes on the unedited tree before the first edit](#1013-a-before-reading-finishes-on-the-unedited-tree-before-the-first-edit)
  - [10.2 A gate whose pre-edit value already satisfies its expectation is vacuous by construction](#102-a-gate-whose-pre-edit-value-already-satisfies-its-expectation-is-vacuous-by-construction)
  - [10.3 Invariant and preservation gates are exempt — and must be marked](#103-invariant-and-preservation-gates-are-exempt--and-must-be-marked)
  - [10.4 Why the annotation, and not just the discipline](#104-why-the-annotation-and-not-just-the-discipline)

---

## 10. Every Gate Records Its Measured Pre-Edit Value

A verification gate exists to answer one question: *did the work happen?* It answers that question only if its value **differs** before and after the work. A gate whose pre-edit value already satisfies its post-edit expectation returns the same verdict against an untouched tree as against a finished one — green before the task starts, and nothing the task does or fails to do can change it. That is not a weak gate; it is not a gate at all.

The defect is invisible on the page. The command is well-formed, the expectation is reasonable, and the gate reports green — which is exactly what a correct gate reports. The one fact separating the two is the value the command returned *before* the edit, and that fact is cheap to obtain only while the pre-edit tree still exists. Afterwards it is gone.

**Distinct from baseline-commit scoping.** [gate-diff-baseline-pinning.md](gate-diff-baseline-pinning.md) §8 requires a diff-derived gate to name a recorded baseline **commit** — it governs *which tree state* the gate reads. This section requires a recorded pre-edit **value** — it governs *whether the gate can discriminate at all*, whatever tree it reads. The two are independent: a perfectly baseline-scoped diff gate is still vacuous if its pre-edit value already met its expectation, and a gate carrying a correct pre-edit annotation still misattributes work if it diffs an unpinned tree. Apply both; neither restates the other.

### 10.1 The annotation

> [!constraint] Every Before/After gate records its measured pre-edit value inline beside its post-edit expectation
> WRONG — the expectation stands alone. Nothing in the artifact records what the value was before the edit, so neither the author, a reviewer, nor a later checker can tell whether this gate could ever have failed:
> ```bash
> grep -c '{token}' {file}   # expect >=1
> ```
> CORRECT — the measured pre-edit value sits inline, immediately beside the expectation it is supposed to contradict:
> ```bash
> grep -c '{token}' {file}
> # pre-edit: 0; control (sample '{token}'): 1 → expect >=1
> ```
> The annotation is written **from a run against the live pre-edit tree**, never from intent. A value recalled from memory, inferred from the task's own objective, or copied from a sibling gate is not a measurement and does not satisfy this rule.

The annotation's grammar is the command's trailing comment or the comment line directly below it, and the linter reads the two together as one annotation:

```
# pre-edit: {measured value} → expect {post-edit expectation}
```

The literal token `pre-edit:` is the load-bearing part — a reviewer or a mechanical checker keys on it — so keep it verbatim and keep the measured value immediately after it. The arrow and the surrounding wording are readability, not syntax. `scripts/lint_verification_gates.py` Check 2 (`_check2_missing_pre_edit_baseline`) flags a gate with no `pre-edit:` annotation beside its expectation, and one whose value is a deferral. It reads three kinds of gate:

- each After-block gate
- each exit-criterion gate
- each Success Criteria row that states an expectation beside a command or a native `Grep` or `Glob` call

It skips an Execution Steps row, because a step may state a value that the run itself observes. It reads a Success Criteria row as one gate, so one `pre-edit:` value on the row or on the `#` line below it covers the row.

Record the command's observed output shape in the parenthesised note the grammar already accepts, as in `# pre-edit (matching lines): 0; control (sample '{token}'): 1 → expect >=1`. A bare number leaves open whether the command counts lines, occurrences or files. The shape comes from reading one real run of the command, never from memory of how the tool usually prints.

An absence gate whose pre-edit reading already equals its expected empty result has never shown that it can see a match. This holds for a `Grep` or `Glob` call, a single command and a pipeline alike. A wrong path, a wrong pattern or a wrong engine prints the same empty result as a clean tree. Record one more run, in which the gate finds a match that was present, as a control beside `pre-edit:`. Write it in one of three forms, which a script can run again:

- **Override,** `control (pattern='…' path='…'): {n}`. The gate runs again with the named parameters replaced. A `Grep` call also takes `glob='…'`.
- **Call,** ``control: `{command}` -> {n}``. The command runs as written.
- **Sample,** `control (sample '{line}' in '{path}'): {n}`. A `Grep` or `grep` gate runs again over a scratch copy of the file with the line added. Leave out `in '{path}'` when the gate names one file.

A bare `control: {n}` records a value that no tool can rerun, so write one of the three forms. Check 2 runs the control of each gate that needs one. It runs none once a session that the file covers has started. It warns on a bare control, on a control that reads 0 and on a reading that differs from the stated value.

`scripts/lint_gate_notes.py --controls {file} --base {folder}` prints one line for each control it runs. It reads a task file's Verification Commands and Exit Criteria, or a backlog item. It reads no Success Criteria row. `{folder}` is the folder the gates run from.

Check 2 and that command run a control through the plan linter's read-only executor. It reads a number from a `Grep` or `Glob` call and from `grep`, `wc` and `ls`, with no pipe. `git` and `test` run too, but they print no number that it reads, so write no control with them. A gate that runs `git`, `test`, a test runner or a linter takes a call control: a `grep` over a subject that holds a match. An override needs a `Grep`, `Glob` or `grep` gate. A sample needs a `Grep` or `grep` gate and one literal relative path. Check 2 reports a control it cannot run as UNCERTAIN, and a person runs that control by hand. The SQL count control in the section "A gate that counts rows by a stored task id carries a second key" is one.

```
# pre-edit: 0 → expect 0; control (sample '{call site}'): 1
```

Check 2 warns when such a gate records no control, and when the control reads 0, because a control that saw nothing proves nothing. Check 1 flags an `expect 0` gate whose pre-edit reading is already 0 as vacuous (§10.2) unless the gate is marked `invariant:` (§10.3). The control run is what shows that an invariant absence gate can fail. A gate whose pre-edit reading is not empty needs no control, because that reading already came from a run with a match in place. A presence gate whose pre-edit reading is empty, such as `expect >=1`, `expect 1` or `expect non-empty` beside an empty reading, has the same gap: the 0 is also the reading a pattern that can never match gives, so it shows only that the gate fails before the edit, never that it can pass after it. Write a sample control, which runs the gate on a scratch copy of the target with the intended line added. Check 2 warns on a missing control and on a control that fails as described, and a gate marked `invariant:` is exempt.

A gate over a file the task creates reads `no such file` before the edit, and no copy of the target exists. Write a sample control that holds one intended line, taken from the task's Execution Steps or Expected Output. The run writes that line into a new file in a scratch folder, and runs the gate there with the same pattern and the same engine. A sample runs only on a `Grep` or `grep` gate, so gate a new file on a line it must hold, not only on its existence:

```
# pre-edit: no such file → expect 1; control (sample '{the intended line}'): 1
```

Check 2 reads an absent-target or `n/a` reading as empty. It treats a gate that names an Output path that does not exist, in a session not yet started, the same way, when a folder above the task file shows where that path is rooted. A test runner or a linter is exempt from both. A measured value belongs in the token, never in prose. For a content block that the task file pins, follow `gate-pinned-from-real-content.md` §11.2.

A deferral is not a value. "Measure at execution", "TBD", "at run time", "not measured", "unknown until run" and "recorded at dispatch" record nothing, and each one hides a gate that may already be satisfied or may be unable to fail. One 41-task plan carried about ten gates deferred this way, and a stated baseline of 1 measured 0. Measure at scaffold time, while the pre-edit tree still exists.

#### 10.1.1 Scope the measurement to the gate's population

A gate's population is the set of files its command reads. Measure the pre-edit value against that population and no wider one. A per-task gate names the task's own test module and lint paths. A whole-suite command costs minutes and moves for reasons outside the task.

Measure a whole-population baseline once per plan, before the first task file. Record it with its tree identity: the repo's `HEAD` sha and an empty `git status --porcelain` over the population's paths. A recorded value with a checked identity is a measurement, so it satisfies §10.1. Reuse it only in gates that run before any edit to that population. Re-check the identity at each dispatch and re-measure when it fails.

> [!constraint] One whole-population baseline per plan, one scoped measurement per task
> WRONG — every task runs the whole suite for its own baseline:
> ```bash
> {test-cmd}                           # minutes, repeated per task
> # pre-edit: 2590 passed → expect >= 2591 passed
> ```
> CORRECT — the task gate is scoped, and the whole-suite value is recorded once per plan:
> ```bash
> {test-cmd} tests/test_{module}.py
> # pre-edit: 41 passed → expect 43 passed
> ```

`scripts/lint_verification_gates.py` Check 16 (`_check16_unscoped_suite_gate`) flags a task file's Before or After `pytest` gate that names no path. A whole-population baseline belongs in the Master Plan, measured once with its tree identity recorded.

#### 10.1.2 Classify each gate target session-owned or shared

A gate target is the artifact a gate measures. Classify each one at authoring time. A **session-owned** target changes only through this sprint's write-set, so its end state is the claim. A **shared** target is also written or regenerated by other sprints' work. A tool index, a capability matrix, a registry and a generated README are shared by construction. So is a roster count of a folder other plans add members to (agents, templates, handlers, rules), and every prose sentence that spells it.

A plan-time magnitude on a shared target goes stale with no change to this sprint. Another plan regenerates the artifact, the pinned number is wrong at run time, and a literal edit built on it writes a header that contradicts its own rows.

> [!constraint] A shared target asserts a delta from a Before derived in the same invocation
> WRONG — an absolute magnitude pinned at plan time, with a literal edit that depends on it:
> ```bash
> {count-cmd} {index}
> # pre-edit: 43 → expect 44            # four unrelated commits had moved the index to 52
> ```
> CORRECT — BEFORE is measured in the run that edits, and the expectation is a delta from it:
> ```bash
> BEFORE=$({count-cmd} {index})         # derived now, never carried forward from plan time
> {edit step}
> AFTER=$({count-cmd} {index})
> test "$AFTER" -eq "$((BEFORE + 1))"
> # pre-edit: derived in this run → expect BEFORE + 1
> ```
> Rewrite a downstream literal edit the same way. "Change `(43)` to `(44)`" becomes "write the derived count plus one".

The pre-flight halt tests the sprint's declared Write-Set (the `## Write-Set` section of `templates/sprint-plan.md`):

- **Dirt inside the write-set halts.** The halt message names the dirty path and the write-set entry that owns it.
- **Drift outside the write-set does not halt.** Record the new baseline, derive BEFORE from it, and continue.

Never write "another session touched this surface" for drift on a shared artifact. That message frames benign drift as a scope collision and stops a correct run.

The two rules do not conflict. A session-owned target whose end state is the claim keeps its state assertion, such as `expect 12`. Only a shared target takes a delta.

A shared-target gate carries the `pre-edit:` reading of §10.1 and no fixed `baseline: N` literal. A fixed literal would let Check 7 (`_check7_contradicted_before_baseline`) flag benign drift as a contradicted baseline.

#### A roster count and its prose spellings restate as a delta from the Phase 1 measurement

A roster count appears as a file count and as a number written in prose. Another plan can add a member first. The prose gate for the new number then already passes before the edit, and the file-count gate for the planned number fails correct work.

> [!constraint] Restate a roster edit from the measured count, and keep the old wording beside each pin
> WRONG — the step says "'eight specialized agents' becomes 'nine'". A peer plan already added the ninth agent, so `Grep 'nine specialized agents' -> expect 1` reads 1 before the edit. The gate `Glob '*.md' agents/ -> expect 9` then fails correct work, which yields 10.
>
> CORRECT — measure at Phase 1: 9 files, and the prose reads "nine". Restate the edit as "nine becomes ten". Restate the gates as "ten" 1, "nine" 0 and 10 files. Keep the old wording beside each restated pin.

#### A planning-time ceiling on a write-set file is re-measured at each CONFIRM

A size ceiling or start figure pinned at planning, on a file in this session's write-set, can move through a peer commit. It is neither dirt nor benign drift, so the rule "record the new baseline and continue" does not apply. An earlier session's re-pins cover only the files that session wrote. So each session's CONFIRM re-measures every figure its own gates compare against, including figures for files no earlier session touched. A decision stated against a start figure takes the figure at this session's start, not the planning number.

On a disagreement, trace the cause per commit with `git log -- <path>`. Take each size from the blob plus its line count, as the `measurement-discipline-Part-3-RecordedDeltaAndPinnedCount.md` section "A byte pin names its instrument" says. Put the gap to the user as a structural finding with options. Never let a runner absorb it.

> [!constraint] Put a moved ceiling to the user with the trace, never into a failing gate
> WRONG — the earlier CONFIRM re-measured only its own files. Task 2 keeps the criterion `<file> <= 22,278` from planning. The file reads 22,583 before any edit, so the gate fails correct work.
>
> CORRECT — `measure_files <file>` reads 22,583 against a plan figure of 22,278. The blob trace, bytes plus lines, gives 22,278 at planning and 22,583 from `<sha>`. CONFIRM offers Option A, re-pin to the start figure, and Option B, keep the criterion and absorb the 305 bytes.

#### A gate that counts rows by a stored task id carries a second key

A Meta plan and its Exec plan share one abbreviation and one task-id format, `{Abbrev}-S{XX}-{YY}-{NN}`. The Meta build renames only the plan files, with the `-META-` infix. Task ids stay plain. A table that both trees write under a `task_id` column is therefore a shared target (§10.1.2).

In the measured case, a Before gate scaffolded as 0 read 26 at run time. The Meta plan had already written rows under the same task id. The After expectation could never pass.

Two rules follow:

- **Measure the Before on the live table at scaffold time.** Never assume 0 for a new task.
- **Add a second key that this task's own rows carry.** Use a session-date bound or a session-unique key prefix.

> [!constraint] A row count by task id needs a second key and a measured Before
> WRONG — the gate counts by the task id alone and assumes the table holds no rows for it:
> ```bash
> {count-cmd} "SELECT COUNT(*) FROM {table} WHERE task_id = '{task_id}'"
> # pre-edit: 0 (assumed) → expect 1       # the Meta plan's rows make it read 26
> ```
> CORRECT — the gate adds a second key, and the Before is the live reading:
> ```bash
> {count-cmd} "SELECT COUNT(*) FROM {table} WHERE task_id = '{task_id}' AND created_at >= '{session_start}'"
> # pre-edit: 0 (live table, both keys); control: `{count-cmd} "SELECT COUNT(*) FROM {scratch_table} WHERE task_id = '{task_id}' AND created_at >= '{session_start}'"` -> 1 → expect 1
> ```

#### 10.1.3 A Before reading finishes on the unedited tree before the first edit

A Before reading is valid only if it completes before the first edit lands. Run it in the foreground, read its result, then edit. A run still in flight when the first edit lands measures a tree that is changing under it. A run that does finish may have collected some of the edited files, so its value is not the pre-edit value.

Scope the command per §10.1.1 so it fits under the shell ceiling. The Part 3 cross-cutting dispatch reference, `agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md`, section 1.27.2, covers a command that cannot fit under the ceiling. The harness can reap a background shell. In the measured case a three-minute test-tier baseline was sent to the background. The harness stopped it for low memory and it printed nothing. The edits had already landed, so the Before reading was gone.

> [!constraint] Take the Before reading in the foreground, and edit only after its result is recorded
> WRONG — the Before run is still in the background when the first edit lands:
> ```bash
> pytest {tests} -q -rf      # started in the background
> Edit {file}                # lands while the run is in flight, and the run is killed with no output
> ```
> CORRECT — the Before run finishes first, and its value is recorded before any edit:
> ```bash
> pytest {tests} -q -rf      # foreground, reads: 209 passed, 14 skipped
> # pre-edit: 209 passed, 14 skipped → expect 215 passed, 8 skipped
> Edit {file}
> pytest {tests} -q -rf      # the After run reads: 215 passed, 8 skipped
> ```

If a Before reading is lost anyway, record it as `pre-edit: NOT TAKEN`. Name the substitute and the facts that make it equivalent, such as the same commit and a clean tree at session start. Never present the substitute as the measurement.

#### A snapshot file lands on its own side of the snapshot

The shell opens and truncates a redirect target before the command starts. A snapshot redirected into the repo therefore lists its own path. A file created by the snapshot's own redirect belongs to the baseline. A file written by any later command belongs to the delta.

> [!constraint] A snapshot written inside the repo is in its own baseline
> WRONG — the snapshot is redirected into the repo, and the count is predicted from the plan alone:
> ```bash
> git status --porcelain -uall > {repo}/{dir}/baseline.txt    # the file lists its own path
> # the plan predicted 8 new files, and the delta showed 7: the baseline file was already in the baseline
> ```
> CORRECT — the snapshot sits outside the repo, and the gate names each expected path:
> ```bash
> git status --porcelain -uall > {scratch-dir}/baseline.txt   # outside the repo, so no snapshot lists itself
> # list each expected new path and assert that no others appear
> ```

Prefer a named-path gate over a bare count. List each expected new path and assert that no other path appears. Or write the snapshot to a scratch directory outside the repo, so no snapshot lists itself. If the snapshot file must sit inside the repo, count it in the baseline and never in the delta.

### 10.2 A gate whose pre-edit value already satisfies its expectation is vacuous by construction

Once both numbers sit side by side, the test is arithmetic. If the recorded pre-edit value **already satisfies** the stated expectation, the gate is vacuous by construction: it passes with zero work done, so it cannot answer the only question a gate exists to answer. Such a gate MUST be rewritten before it ships — not relaxed, not shipped with a caveat, and not retained "as a sanity check". `scripts/lint_verification_gates.py` Check 1 (`_check1_vacuous_after_gate`) flags a gate whose live pre-edit measurement already meets its expectation.

> [!constraint] Rewrite a vacuous gate — never ship one with a caveat
> WRONG — a count gate measured against an untouched file that already met its threshold. The token the edit is meant to introduce is already present elsewhere in the file: in a section this task does not modify, or in text this task preserves verbatim. The count clears the threshold before the task begins:
> ```bash
> grep -c '{token}' {file}
> # pre-edit: 2 → expect >=1        # 2 already satisfies >=1 — green on an untouched tree
> ```
> CORRECT — rewrite so the pre-edit value **fails** the expectation. Either raise the threshold past the measured baseline, or narrow the pattern to the construct the edit actually introduces so the baseline is zero:
> ```bash
> grep -c '{token}' {file}
> # pre-edit: 2 → expect 3          # the 2 pre-existing matching lines plus the 1 this task adds
> grep -c '{anchor-the-edit-introduces}' {file}
> # pre-edit: 0; control (sample '{anchor-the-edit-introduces}'): 1 → expect 1
> ```
> Both rewrites share the property the original lacked: the pre-edit value contradicts the expectation. That property — not the presence of an annotation — is what makes a gate discriminate. The annotation is what makes the property checkable by someone other than the author.

The same arithmetic governs the mirror shapes:

| Gate shape | Vacuous when | Rewrite |
|------------|--------------|---------|
| `expect >=N` presence gate | the pre-edit value is already `>=N` | Raise the threshold past the measured baseline, or narrow the pattern to what the edit adds |
| `expect 0` absence gate | the pre-edit value is already `0` | The token being scrubbed was never in this population; assert against the population that actually carries it. Drop the gate only when no population carries the token |
| `expect {exact}` equality gate | the pre-edit value already equals `{exact}` | Either the edit genuinely does not move this value — mark it invariant per §10.3 — or the expectation is wrong |

The second row deserves particular attention: an absence gate measuring `0` before the edit is the shape most often mistaken for a passing check, because "expect 0, got 0" reads as success in every report format.

### 10.3 Invariant and preservation gates are exempt — and must be marked

Some gates exist precisely to assert that a value does **not** move: a count the edit must preserve, a block that must survive a refactor untouched, a section a split must leave in place. For these, `pre == post` is the correct and intended outcome, and §10.2's test would flag every one of them.

They are exempt — but only when the author marks them, because a marked preservation gate and an unmarked vacuous gate are textually identical. Both record a pre-edit value that satisfies the expectation. The marking is the only thing separating an author who measured the value and intends it to hold from an author who never measured at all. Check 1 (`_check1_vacuous_after_gate`) exempts a gate marked `invariant:`.

The marker is the word `invariant` with its colon, in any letter case. It may trail the command or sit on a comment line below it. A comment line that opens with the marker sits above its command when no command precedes it in the fence, or when the command above already carries its own annotation. It then marks the command below, and the comment lines under it go to that command too. Under an unannotated command it marks that command. With no command below it in the fence, it marks the command above.

A note or bold block label that calls a gate an invariant in any other spelling does not exempt it. `invariant,`, `preservation invariant` and `**After (invariant):**` are examples. Check 1 reports such a gate as a WARNING, and the fix is the marker.

> [!constraint] Mark a preservation gate with `invariant:` in place of `expect` on the annotation line
> CORRECT — the marker sits on the annotation line and names what must not move:
> ```bash
> grep -c '{token}' {file}
> # pre-edit: 3 → invariant: 3 (this count must NOT move — a revert drops it, a duplicate raises it)
> ```
> A gate carrying `invariant:` is exempt from the vacuity finding and MUST NOT be flagged for it. A gate whose pre-edit value satisfies an `expect` is **not** exempt, whatever the surrounding prose asserts: the marker lives on the annotation line or it does not exist, because the annotation line is the only place a checker can read it.
>
> WRONG — adding the marker to silence a finding on a gate that was written to detect a change. `invariant:` is a claim that the author measured the value and intends it unchanged; used to quiet a true finding, it converts a detectable defect into an undetectable one — strictly worse than the vacuous gate it replaced.

### 10.4 Why the annotation, and not just the discipline

Without the recorded value, vacuity is **unknowable** from the artifact, so the measurement has to be written down at the only moment it is cheap — before the edit, by the author who is running the command anyway to decide what to expect. `scripts/lint_verification_gates.py` Check 7 (`_check7_contradicted_before_baseline`) flags a Before-block gate whose stated baseline disagrees with the live pre-edit measurement. Reviewer Check 082 carries the severity split: no annotation is a WARNING, an annotation already satisfied is an ERROR.

#### Reviewer Check 082 — Verification Gate Without a Measured Pre-Edit Baseline

- **Severity / Role / Type:** ERROR (HIGH confidence) | Verification-Gate Reviewer | NEW
- **What:** Every After-block gate MUST record its measured pre-edit value inline beside its post-edit expectation. A gate whose recorded pre-edit value already satisfies its expectation is vacuous by construction — it passes with zero work done, so it cannot answer whether the work happened — and MUST be rewritten before it ships. An After-gate carrying no pre-edit annotation is a WARNING: the value was never recorded, so vacuity is unknowable from the artifact.
- **Detection:**
  1. Open the task file's Verification Commands After block, plus every Success Criteria item stating an expectation over a measured value.
  2. For each command, look for an inline pre-edit annotation in the command's trailing comment or on the comment line below it (`# pre-edit: {N} → expect …`, or an equivalent recording of the measured pre-edit value). Absent → WARNING.
  3. Annotation present: evaluate the recorded pre-edit value against the stated expectation using the gate's own comparator. If the pre-edit value already satisfies it → ERROR (vacuous by construction).
  4. An author-marked invariant/preservation gate — the annotation reads `invariant:`, in any letter case and at any position §10.3 names, rather than `expect`, and `pre == post` is the intended outcome — is exempt from the vacuity finding of step 3 and MUST NOT be flagged for it. The marker records no measured value, so step 2 still asks for one. A gate called an invariant in another spelling is not exempt: a value that satisfies its expectation → WARNING, with the marker as the fix.
  5. Where the pre-edit tree state is still reachable, re-measure and compare against the recorded value; a recorded baseline that disagrees with the measured one → ERROR (the annotation was authored from intent, not from a run).
  6. A gate whose subject is a report the same work produces: if it greps a bare token the report's own template emits, rather than the machine-readable verdict line or the status-cell row pattern → WARNING.
  7. A gate target other sprints' work regenerates (a shared target, §10.1.2) that pins an absolute magnitude from plan time, or a halt message that names another session instead of the write-set test → ERROR. Fix: derive BEFORE in the same invocation and assert `AFTER == BEFORE + {n}`.
  8. A gate that counts rows by a stored task id with no second key, or whose Before was not measured on the live table → ERROR. Fix: add a session-date bound or a session-unique key prefix, and re-measure the Before (§10.1.2).
- **Enforced by script:** steps 2, 3 and 5 are tested by Checks 2, 1 and 7 of `scripts/lint_verification_gates.py`. Step 5 is also tested by Check 66, which compares an After gate's `invariant:` and `pre-edit:` integers and a Before gate's expectation with the live measurement. Check 1 and Check 66 run only in a session the Master Plan marks NOT STARTED or does not track, because a begun session's tree may already hold its edits. Steps 7 and 8 have no script check. The reviewer reads them. The script runs each gate of a task file from the folder that the block's `**Working directory:**` line declares. There `.` is the repository root. The script reads the gate's target from the same folder. It uses the plan root when the block declares no folder or the folder does not resolve.
- **Finding template:**
```
[ERROR] Verification gate is vacuous — pre-edit value already satisfies its expectation
File: {task file path} | Location: Verification Commands After block / Success Criteria step {n}
Issue: Gate `{command}` states `expect {comparator}{N}`; recorded/measured pre-edit value is {M}, which already satisfies it — the gate passes with zero work done and cannot detect whether the work happened
Fix: Rewrite so the pre-edit value contradicts the expectation per references/gate-pre-edit-baseline.md §10 (raise the threshold past the measured baseline, or narrow the pattern to the construct the edit introduces), or mark the gate `invariant:` if pre == post is the intended outcome | Confidence: HIGH
```

---

*Cross-references: [gate-diff-baseline-pinning.md](gate-diff-baseline-pinning.md) (§8, the recorded baseline **commit** a diff gate reads — this file governs the recorded pre-edit **value**) · [gate-input-set-and-compared-window.md](gate-input-set-and-compared-window.md) §10.6 (the input-set counts a diff-pinned criterion records beside its verdict) · [gate-pinned-from-real-content.md](gate-pinned-from-real-content.md) §10.5 (a gate over a report the work itself produces has no pre-edit tree; it reads the verdict line) · [gate-anchor-outcome-set.md](gate-anchor-outcome-set.md) §10.7 (the mirror defect: a gate that cannot pass) · [gate-command-semantics.md](gate-command-semantics.md) §10.8-§10.9 (a well-formed gate that measures something else) · [verification-task-authoring.md](verification-task-authoring.md) (the family index).*
