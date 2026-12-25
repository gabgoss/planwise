---
description: Task file template and structure, completion tracking rules, cross-sprint deferred-finding ownership, a user gate that leads with a plain-language brief and carries a "something else" answer, and walking a brief's worked example through its contract prose before dispatch
consult-when: Authoring a task file — template, structure, completion tracking, deferred-finding ownership, and a user gate that leads with a plain-language brief and carries a "something else" answer, and a worked example walked through the contract prose before dispatch
---

# Task Files and Completion Tracking

**Purpose:** Task file template and structure, completion tracking rules, and cross-sprint deferred-finding ownership.
**Extends session-plan-requirements.md §8; extracted to keep both comfortably within a single Read call.**

---

## 9. Task Files and Completion Tracking

### Task File Template

Every Task file MUST follow this structure:

```markdown
# Task: {Agent}-{TaskName}

**Task ID:** {Abbrev}-S{XX}-{YY}-{##}
**Agent:** {Haiku|Sonnet|Opus}
**Estimated Tokens:** ~{X}K
**Depends On:** {task numbers for same-session producers; "cross-session: {Abbrev}-S{XX}-{YY}-{##}" for a file from an earlier session of the SAME sprint; "cross-sprint: {Abbrev}-S{XX}-{YY}-{##}" for a file from an earlier sprint; or "-"}
**Output:** `{path where deliverable should be saved, e.g., Outputs/{Abbrev}-{description}.md}`

---

## Objective

{What this task must accomplish - clear, specific goal}

---

## Required Context

| Priority | File | KiB | ~Tokens | Role | Purpose |
|----------|------|----:|--------:|------|---------|
| 1 | {file path} | {K} | ~{X}K | {Role} | {why needed} |

**Context subtotal:** ~{X}K tokens (reads) + ~{X}K (output) = ~{X}K total
<!-- Reconciliation: this total MUST match the Estimated Tokens in this task's header. -->
<!-- Populate KiB/~Tokens via measure_files.py (bytes ÷ the assigned model's bytes-per-token ratio). See planwise plugin reference.md for per-operation costs. -->

**Section Reference Rule (scaffolded plans):** When referencing Execution Inputs, enumerate INDIVIDUAL section numbers with purpose — never ranges.

| Pattern | Acceptable? |
|---------|-------------|
| `EI.md (Sections 2-5)` | **NO** — agent doesn't know which section provides what |
| `EI.md — Section 2 (event types), Section 3 (patterns)` | **YES** — each section annotated with purpose |

---

## Execution Steps

1. {Step 1}
2. {Step 2}
3. {Step 3}

**Mapping Disambiguation:** When a task creates X→Y mapping logic (enum→domain, type→template, event→category), include either:
- A complete mapping table in the task file, OR
- Explicit decision rules with fallback (e.g., "if X matches pattern A → Y1; else → default")

Never leave many-to-many mappings for the agent to infer.

**Interface Consumption:** When a task's input is another module's data model (e.g., reads `ClassifiedChunk` or `HookDetectionResult`), include a field mapping showing which fields are consumed and how:

```
| Input Field | Used For |
|-------------|----------|
| hook_type | Template selection |
| event_name | Output filename |
```

---

## Expected Output

{What the subagent should produce - be specific}

**Field Source Rule:** Every declared Expected Output field names the Required Context row that supplies it. A field with no such row needs one of two repairs. Either the task carries a Permitted Commands line with the full derivation invocation, or the Required Context is corrected. See `agent-orchestration-delegated.md` §1.8.2 for the mechanism.

---

## Success Criteria

- [ ] {Measurable criterion 1}
- [ ] {Measurable criterion 2}

---

## Verification Commands

> [!verify] Pre- and Post-Task Verification
> Run these commands before and after this task to confirm no regression:
>
> | Command | Type | When |
> |---------|------|------|
> | `{precheck-cmd}` | Connectivity / pre-condition | Before task begins |
> | `{lint-cmd} {src/module/file.ext}` | Lint check | After each modified file |
> | `{format-cmd} {src/module/file.ext}` | Format check | After each modified file |
> | `{exec-cmd}` | Execute / smoke test | After all files modified |
>
> Consumer fills in commands from project config or convention.

---

## Notes for Agent

{Special instructions, edge cases, or context the agent needs}
```

> [!constraint] Verification Commands MUST Be Explicit Shell Invocations
> WRONG — verification commands are vague or absent:
> ```markdown
> ## Verification Commands
> Run your project's tests and lint.
> ```
> CORRECT — verification commands are explicit, parameterized shell invocations:
> ```markdown
> ## Verification Commands
>
> | Command | Type | When |
> |---------|------|------|
> | `{precheck-cmd}` | Connectivity / pre-condition | Before task begins |
> | `{lint-cmd} {src/module/file.ext}` | Lint | After each modified file |
> | `{exec-cmd}` | Execute / smoke test | After all files modified |
> ```
>
> Vague verification commands are treated as absent by `/planwise review`.

**Verification Commands Plan-Review Enforcement:**

| Check | Severity | Reviewer Action |
|-------|----------|-----------------|
| Task file has `## Verification Commands` section | **BLOCKING** if absent for any task with Write steps that touch code, tests, or schemas (runnable-artifact tasks) | Block plan approval until populated, OR until a `<!-- VERIFICATION: not-applicable (reason) -->` HTML comment in the task's `## Notes for Agent` explicitly justifies the omission |
| Commands are explicit shell invocations (not vague prose) | **BLOCKING** if vague (e.g., "run lint and tests") on a runnable-artifact task | Block plan approval; require the planner to resolve `{lint-cmd}` / `{test-cmd}` / `{exec-cmd}` placeholders from `config.yaml.build_commands` or project convention |
| All command types present (connectivity / pre-condition + lint or format + exec or smoke test) | **BLOCKING** if only 1 type present on a runnable-artifact task | Block plan approval; require the planner to emit all three command types per `templates/task-file.md` §Per-File-Type Commands |
| Verification Commands omitted (pure-doc / decision-only / research task) | INFO if `<!-- VERIFICATION: not-applicable (reason) -->` comment present in Notes for Agent | Pass (intentional omission); flag as ERROR if comment absent but task produces no runnable artifact (planner forgot the escape hatch) |

**One allowed unresolved token:** `{plugin_root}` is the one token a task file may leave unresolved in a Verification Command. The orchestrator resolves it at dispatch from `config.yaml`. Every other `{placeholder}` in a Verification Command stays a finding.

**Scope of BLOCKING enforcement:** The BLOCKING severity applies ONLY to tasks that touch code, tests, or schemas (i.e., tasks whose Expected Output or Execution Steps create or modify files with extensions in the `templates/task-file.md` §Per-File-Type Commands table — `.py` / `.ipynb` / `.sql` / `.cs` / `.cshtml` / `.ts` / `.tsx` / `.{ext}` and equivalents). For purely documentary tasks (markdown edits, decision-only Opus tasks, research-and-report Sonnet tasks), Verification Commands MAY be omitted entirely — but the omission MUST be marked with a `<!-- VERIFICATION: not-applicable (reason) -->` HTML comment so the reviewer can confirm the choice was intentional rather than an oversight. The `handlers/plan-Part-3-VerifyConfirmAndReview.md` Step 8e (Populate Verification Commands) populates the section for runnable-artifact tasks; the `references/error-pattern-catalog.md` Error Pattern Catalog rows 34/35/36 enforce this at review time.

> [!constraint] BLOCKING Severity Discipline
> WRONG — Verification Commands enforcement left at WARNING, allowing plans to ship with blank `{cmd_before_1}` / `{cmd_after_1}` placeholders:
> ```
> | Severity | Reviewer Action       |
> | WARNING  | Flag as missing       |
> ```
> CORRECT — BLOCKING for runnable-artifact tasks, with explicit `<!-- VERIFICATION: not-applicable -->` escape hatch for documentation/decision-only tasks:
> ```
> | Severity   | Reviewer Action                                           |
> | BLOCKING   | Block plan approval until populated or explicitly exempted |
> ```
> The escape hatch keeps the rule humane (pure-doc tasks aren't penalized) without weakening enforcement on tasks that actually produce runnable artifacts. This check is BLOCKING rather than a warning: BLOCKING enforcement is warranted here, the task-file template has per-file-type infrastructure, the plan-handler Step 8e populates it, and the escape hatch covers legitimate exemptions.

> [!constraint] One Task File Per Task — Never Combined
> WRONG — multiple tasks combined into one file, tasks numbered inline rather than as separate files:
> ```
> CNSA-S02-01-Sonnet-AllTasks.md          ← one file for tasks 01, 02, and 03
>
> Contents of AllTasks.md:
>   ## Task 1: Scan Controllers
>   ## Task 2: Map Routes
>   ## Task 3: Generate Report
> ```
> CORRECT — one file per task, task number in filename matches Orchestration table:
> ```
> CNSA-S02-01-01-Haiku-ScanControllers.md
> CNSA-S02-01-02-Haiku-MapRoutes.md
> CNSA-S02-01-03-Sonnet-GenerateReport.md
>
> Orchestration Task Files table:
>   | # | Task File                              | Agent  |
>   |---|----------------------------------------|--------|
>   | 1 | CNSA-S02-01-01-Haiku-ScanControllers.md | Haiku  |
>   | 2 | CNSA-S02-01-02-Haiku-MapRoutes.md       | Haiku  |
>   | 3 | CNSA-S02-01-03-Sonnet-GenerateReport.md | Sonnet |
> ```

### Orchestration Must Link Task Files

The Orchestration file MUST include a Task Files table:

```markdown
## Task Files

| # | Task File | Agent |
|---|-----------|-------|
| 1 | [{Abbrev}-S{XX}-{YY}-01-Haiku-{Task}.md]({filename}) | Haiku |
| 2 | [{Abbrev}-S{XX}-{YY}-02-Sonnet-{Task}.md]({filename}) | Sonnet |
```

### Walk the Worked Example Through the Contract Prose Before Dispatch

A contract stated as prose and a worked example stated as a table are two instruments for one behaviour. When both sit in the same brief, the author has the material to run one against the other by hand, and nothing else in the pipeline will.

**Example.** A task specified a claim predicate in a contract table: `claims(file, key)` is true when the file is sorted and `first <= key <= last` under plain string order, or when the file is unsorted-by-range but every key shares one family and the key shares it. The same brief's test table fixed the fixtures and the expected result. One fixture held `AMBER_ONE`, `GAMMA_A`, `GAMMA_C`, `OMEGA_LOG_A` (sorted, mixed families). The test required `DELTA_ECHO` to land in a different file with exactly one claimant. Under the contract prose the mixed-family file is sorted and `AMBER_ONE <= DELTA_ECHO <= OMEGA_LOG_A` holds, so it claims the key too. Two claimants means undetermined. The brief's own test could not pass under the brief's own rule. The plan review passed the task, because each section was well-formed alone. The runner found the contradiction when the test failed, refined the rule (a mixed-family sorted file claims by family only, not by range), documented it in the docstring and reported it. The orchestrator adjudicated after the fact.

> [!constraint] Walk every example row through the rule before the brief is done
> WRONG — write the rule, write the example, ship both:
> ```
> | claims(file, key) | True when sorted and first <= key <= last ... |
> ...
> | test_placement_against_known_sort_convention | DELTA_ECHO in the single-family file between DELTA_ALPHA and DELTA_KILO |
> # AMBER_ONE <= DELTA_ECHO <= OMEGA_LOG_A also holds -> two claimants -> the test cannot pass
> ```
> CORRECT — walk every example row through the rule before the brief is done:
> ```
> single-family file: sorted -> range claim -> DELTA_ECHO in [DELTA_ALPHA, DELTA_KILO] -> claims
> other file:         sorted, MIXED families -> range [AMBER_ONE, OMEGA_LOG_A] -> also claims DELTA_ECHO   <- contradiction
> -> the rule needs a mixed-family branch: sorted + one family -> range; sorted + mixed -> family membership
> ```

- **The author runs the example, not the runner.** Walking four keys through a three-branch rule is a two-minute desk check. The runner otherwise discovers the same fact after writing the implementation and owns a spec decision it was not dispatched to make.
- **A reviewer reads each section for internal consistency. The cross-section check is a separate pass.** The review confirmed the contract was well-formed and the test table was well-formed. Neither reading asks whether the second is reachable under the first.
- **A runner-reported "refined beyond the literal prose" is a spec defect recorded against the brief,** not initiative to praise or scope to gate. Adjudicate it per `agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` §1.25, accept the minimum fix, and file the lesson against the authoring step.

**Applies to** any task brief that carries both a contract (API table, predicate definition, schema pin) and a worked example (test table, fixture set, expected output) for the same symbol. It covers placement, classification and routing predicates where a range rule and a membership rule can both be true of one input, and plan reviews of DELEGATED task files.

### Task Content Fidelity (cross-reference)

Task file Required Context sections and Execution Steps are subject to the rules in [`task-content-fidelity.md`](task-content-fidelity.md). The critical fidelity rules for task file authoring are:

**§9.A Required Context Fidelity (summary — see full rules in task-content-fidelity.md):**
- `task-content-fidelity.md` §9.A.1: Update Required Context when project file structure changes
- `task-content-fidelity.md` §9.A.2: No `~?` placeholders — token estimates MUST be concrete integers
- `task-content-fidelity.md` §9.A.3: Derive tokens from measured bytes ÷ the content-class bytes-per-token ratio (Claude 5 family: dense markdown ~2.6, prose ~2.9, code ~2.7, cleared notebook ~2.3, raw JSON ~2.0; conservative text default 2.6 when unsure, notebook/json auto-detected by extension) — never from a line count
- `task-content-fidelity.md` §9.A.4: Re-glob live file counts before authoring (counts >1 hour old are stale)
- `task-content-fidelity.md` §9.A.5: State a read-overhead factor above 1.0 for multi-source consolidation tasks (1.5-2× is advisory)
- `task-content-fidelity.md` §9.A.6: Cite the generator, not the walked files, when a generator walks a file tree
- `task-content-fidelity.md` §9.A.7: Declare per-artifact shape (token budget, topic) for multi-artifact outputs

**§9.B Verify-Before-Cite (summary — see full rules in verify-before-cite.md):**
- `verify-before-cite.md` §9.B.2: Reconcile field/column/parameter names against live source (DDL, function signatures) — use `{long_form_identifier}` vs `{abbreviated_identifier}` pair to illustrate drift
- `verify-before-cite.md` §9.B.5: SQL column names MUST be verified against pinned schema before encoding in task brief
- `verify-before-cite.md` §9.B.7: USED-helper enumeration: when copying helpers, enumerate USED and NOT-USED explicitly
- Schema Pin: at planning time MUST be reconciled against deployed-tier schema at execution time (see `schema-pin-requirement.md` §3)
- §9.B.2 (extended): Env vars, function signatures, and config keys verified against live source (extends `verify-before-cite.md` §9.B.2 identifier reconciliation)
- `verify-before-cite.md` §9.B.8: MERGE/upsert task briefs MUST include Field Mapping subsection (Source Field | DDL Column | Type Cast | Default)

**Cross-sprint dependency mirroring:**

When a task's Required Context cites files that a task in another sprint or session writes, the task's `Depends On` field MUST mirror those reads with `cross-sprint:` or `cross-session:` prefixes:

| Required Context references... | Depends On entry |
|--------------------------------|------------------|
| File in same session | Task number only (e.g., `01`) |
| File from earlier session in same sprint | `cross-session: {Abbrev}-S{XX}-{YY}-{##}` |
| File from earlier sprint | `cross-sprint: {Abbrev}-S{XX}-{YY}-{##}` |

> [!constraint] Cross-Sprint Dependency Mirroring
> WRONG — `Depends On` shows `-` but Required Context cites a cross-sprint file:
> ```markdown
> **Depends On:** -
> ## Required Context
> | 2 | Plans/{PlanName}/Sprint-{XX}/Session-{YY}/Outputs/{Abbrev}-S{XX}-{YY}-ResearchOutput.md | ... |
> ```
> CORRECT — `Depends On` mirrors the cross-sprint read:
> ```markdown
> **Depends On:** cross-sprint: {Abbrev}-S{XX}-{YY}-{##}
> ## Required Context
> | 2 | Plans/{PlanName}/Sprint-{XX}/Session-{YY}/Outputs/{Abbrev}-S{XX}-{YY}-ResearchOutput.md | ... |
> ```

#### Reviewer Check 037 — Cross-Sprint Required Context Mirrored in Depends On

- **Severity / Role / Type:** BLOCKER | Dependency Reviewer | NEW
- **What:** A Required Context citation to a file that a task in ANOTHER sprint writes MUST be mirrored in `Depends On` with the `cross-sprint:` prefix.
- **Detection:** Classify Required Context by sprint. For each file that an earlier task names on its `**Output:**` line, search `Depends On` for `cross-sprint:\s*\{Abbrev\}-S\d+-\d+-\d+`, the producer's full Task ID. A cross-sprint read of such a file with no entry, or with only a sprint or session id → BLOCKER. A file that no task names needs no entry.
- **Finding template:**
```
[BLOCKER] Cross-sprint dependency not mirrored
File: {task file path} | Location: Depends On field
Issue: Required Context cites {cross_sprint_file} but Depends On lacks a cross-sprint: entry with the producer's full Task ID
Fix: Add "cross-sprint: {Abbrev}-S{XX}-{YY}-{##}" per references/task-file-and-tracking-requirements.md §9 | Confidence: HIGH
```

#### Reviewer Check 038 — Cross-Session Required Context Mirrored in Depends On

- **Severity / Role / Type:** BLOCKER | Dependency Reviewer | NEW
- **What:** A Required Context citation to a file that a task in another session of the same sprint writes MUST use the `cross-session:` prefix in `Depends On`.
- **Detection:** Classify Required Context by session. For each file that an earlier task names on its `**Output:**` line, search `Depends On` for `cross-session:\s*\{Abbrev\}-S\d+-\d+-\d+`, the producer's full Task ID. A cross-session read of such a file with no entry, or with only a session id → BLOCKER. A file that no task names needs no entry.
- **Finding template:**
```
[BLOCKER] Cross-session dependency not mirrored
File: {task file path} | Location: Depends On field
Issue: Required Context cites {cross_session_file} but Depends On lacks a cross-session: entry with the producer's full Task ID
Fix: Add "cross-session: {Abbrev}-S{XX}-{YY}-{##}" per references/task-file-and-tracking-requirements.md §9 | Confidence: HIGH
```

The plan linter runs Reviewer Checks 037 and 038, and the same-session row of the mirroring table, as lint Check 60. A task is a producer when its `**Output:**` line names a file that Required Context reads. A bare root-level file name such as `CLAUDE.md` counts, and it matches only the same bare name. Paths are compared from the project root. A `{plugin_root}` path names the installed plugin, so no task produces it. The `## Contract Keys` rows of the Master Plan and the `## Consumes` rows of a Sprint Plan name required producers too. The build write-back writes their cross-session and cross-sprint entries.

Check 60 reports an ERROR when `Depends On` omits a producer, or names it in the wrong form. A note in brackets, such as `01 (parser)`, is no entry of its own. It reports a WARNING for a `Depends On` entry that nothing backs. A register row backs an entry. So does a file that the named task writes and this task reads, names in an Execution Step or also writes. A `Cross-Sprint Refs` listing does not satisfy the check (`templates/task-file.md`).

**Cross-layer Depends On reconciliation:**

Four layers state a task's dependency: the task-file header, its Required Context, the Orchestration `**Prerequisite:**` header and the Sprint Plan cell. The task-file layer is the one written with the task's Required Context in front of the author, so it is the source. The Orchestration `Session Task List` cell and the Sprint Plan `Session Details` cell only restate it. A restated cell drifts when the header changes and nobody re-copies it.

The authoring step closes the loop at write time:

1. Finish the task headers first.
2. Copy each header's `Depends On` value verbatim into that task's Orchestration `Session Task List` cell and its Sprint Plan `Session Details` cell. Do not re-derive the value from the Required Context a second time.
3. Re-read each Orchestration `**Prerequisite:**` line. Compare it with the `cross-session:` and `cross-sprint:` entries of the session's tasks, and with the Orchestration one session earlier. The line is free text with no parseable set, so no script can check it. It stays a hand check.

`Cross-Sprint Refs` is not an alternate convention for the `Depends On` prefixes. The task-file template makes the `**Cross-Sprint Refs:**` field conditional on a Required Context row that cites a file in another sprint. The field names the files. `plan_build.py build` derives it from those rows, and the spec key `cross_sprint_refs` adds a file another sprint owns outside a `Sprint-NN` folder. The producer's Task ID still goes in `Depends On` with the `cross-sprint:` prefix. A plan that records cross-sprint reads only in `Cross-Sprint Refs` is a Check 037 and Check 038 finding on every such task.

#### Reviewer Check 137 — Depends On Layers Disagree

- **Severity / Role / Type:** ERROR | Dependency Reviewer | NEW
- **What:** One task's `Depends On` differs across the task-file header, the Orchestration `Session Task List` cell and the Sprint Plan `Session Details` cell (lint Check 57).
- **Detection:** For each task, read the three values and compare them as sets. Drop backticks and bold. Read `-`, `None` and an empty cell as the empty set. Read `01` and `1` as the same number. Compare a prefixed entry as the pair of its prefix and its full Task ID. Any difference is a finding. A layer that is missing, or has no row for the task, is not compared.
- **Finding template:**
```
[ERROR] Depends On differs across layers
File: {task file path} | Location: Depends On field
Issue: the task header says {value}; the Orchestration cell says {value}; the Sprint Plan cell says {value}
Fix: Copy the task header's value into the other layers, or correct the header, per references/task-file-and-tracking-requirements.md §9 | Confidence: HIGH
```

#### Reviewer Check 138 — Cross-Sprint Read With No Cross-Sprint Refs Field

- **Severity / Role / Type:** WARNING | Dependency Reviewer | NEW
- **What:** A Required Context row names a file under another sprint's folder, and the task header's `**Cross-Sprint Refs:**` field is missing or does not list that file (lint Check 58).
- **Detection:** For each task, take the `Sprint-NN` folder of its own path. Flag each Required Context path whose `Sprint-NN` folder carries another number when the header has no `**Cross-Sprint Refs:**` line or the field does not list the path. The field is that line and the list lines under it, without HTML comments. A listed path with a `Sprint-NN` folder counts when it is a path of this plan and reads the same from that folder on. A shorter spelling, such as a file name or an `Outputs/` path, counts when it ends the row's path. A value that starts with `None`, a Task ID or prose lists no path. Read the words of a command row that look like a path, each without a leading `name=`. Keep the spaces of a path that is quoted or fills its code span. A path whose folder before `Sprint-NN` is another plan's, or a `../` path that leaves this plan's sprint folders, is no cross-sprint read. Skip a path with a placeholder or a glob.
- **Finding template:**
```
[WARNING] Cross-sprint read not listed in Cross-Sprint Refs
File: {task file path} | Location: task header
Issue: Required Context cites {cross_sprint_file} and the header's Cross-Sprint Refs field is missing or does not list it
Fix: Add the field listing the file, and keep the producer's Task ID in Depends On, per references/task-file-and-tracking-requirements.md §9 | Confidence: HIGH
```

**Cross-sprint consumed values:**

A value a later sprint consumes from an earlier sprint is a row in the sprint plan's `## Consumes` table with a runnable Read Command. The run handler fills the row at session start (Step 1.1e) and injects the value as a literal. A pointer to the producing task is not a value, and a literal written at scaffold time predates the producer. A plan with a promote sprint followed by a verify sprint shows the gap. The verify sprint needed the commit the promoted code descends from, the exact line the code prints on a missing config, a side effect the promoted writer gained, and the transcript facts its grader reads. Each of these exists only after the promote sprint lands, so a pointer gives the verify sprint nothing to read.

> [!constraint] A consumed value is a row with a read command, never a pointer or a scaffold-time literal
> WRONG — a pointer, with no value to read:
> ```markdown
> **Depends On:** cross-sprint: {Abbrev}-S01-03-01
> Scratch copy: the commit the promote sprint's last task left.
> ```
> CORRECT — a Consumes row whose Read Command prints the value:
> ```markdown
> | `{ProducerCommit}` | commit the consumed code descends from | {Abbrev}-S01-03-01 | `git -C <repo> log -1 --format=%H -- <path>` | 40-hex SHA, ancestor of HEAD | {Abbrev}-S02-01-01 |
> ```

#### Reviewer Check 101 — Cross-Sprint Consumed Value Without a Read Command

- **Severity / Role / Type:** BLOCKER | Dependency Reviewer | NEW
- **What:** A sprint that reads a value from an earlier sprint MUST carry a `## Consumes` table, and every row MUST have a Read Command that prints the value.
- **Detection:** Find each sprint whose Prerequisites or any task `Depends On` names an earlier sprint (`cross-sprint:`). Flag the sprint when its Sprint Plan has no `## Consumes` table. Flag each Consumes row whose Read Command cell is empty, a pointer ("see the producing task"), or prose that is not a runnable command. → BLOCKER.
- **Finding template:**
```
[BLOCKER] Cross-sprint consumed value without a read command
File: {sprint plan path} | Location: ## Consumes
Issue: {Sprint depends on an earlier sprint but has no Consumes table | Consumes row "{Name}" has no runnable Read Command}
Fix: Add a Consumes row whose Read Command prints the value, per references/task-file-and-tracking-requirements.md §9 | Confidence: HIGH
```

**Post-scaffold back-propagation rule:**

When a task file is edited AFTER scaffolding (adding a Required Context entry, extending Execution Steps, or changing Expected Output), the corresponding EI section MUST be back-propagated:

1. Update task file
2. Update the EI section that maps to this task
3. Update the EI's Cross-References table if a new source is added
4. Update the EI's `Extracted from:` header if a new file is cited

Skipping any of these 4 sites is ERROR with HIGH confidence at `/planwise review` Phase 2.

**Declarative follow-up block convention:**

Task files MAY include a Declarative Follow-Up block enumerating actionable recommendations that auto-surface during backlog Phase 7 (FOLLOW-UP BLI CAPTURE):

```markdown
## Follow-Up Recommendations

> [!followup] Actionable Recommendations (auto-surfaced during backlog Phase 7)
> - Recommendation A: {description} (target: {file_path}; severity: {high|medium|low})
> - Recommendation B: {description} (target: {file_path}; severity: {high|medium|low})
```

The `> [!followup]` callout type signals to `handlers/backlog.md` Phase 7 that these recommendations should be surfaced for auto-creation as backlog items.

### A User Gate Leads With a Plain-Language Brief

A plan-authored user gate has two readers. The orchestrator reads it to know what to present and where the answer goes. The user reads it to decide. Recommendation columns, surface names and row counts are orchestrator vocabulary. They compress the decision for an agent that holds the design, and they hide it from a person who does not. [`skill-authoring.md`](skill-authoring.md) §4b ("Auto Mode Policy (summary)") covers how a gate behaves in auto mode. This subsection covers what the gate says.

> [!constraint] The task that produces a gate's review artifact also produces a plain-language brief, and the answer set carries a "something else" frame
> **Example.** An orchestration placed a user gate between two tasks. The orchestrator presented the first task's review table (surface, path, evidence, row count, accept or reject, reason) and asked which suggested registrations to approve. The user answered "I don't understand what you are asking" twice. The table and the question assumed the reader knew what the registry file is, what registering an entry changes, and what it does not change. It took a third explanation, with one concrete file, one quoted line, and what the tool would say on the next run if the file were on the list versus off it, before the user could decide. The user then answered from a different frame entirely, which the gate had no slot for.
>
> Three operative points:
>
> - **Produce the brief in the task that produces the review artifact.** The brief is one paragraph: what the decision changes, what it does not change, and what happens on each answer. It reads without the design doc. The orchestrator presents the brief first and the table second.
> - **Include an "I want something else" answer.** A user who declines every option may be rejecting the premise, not the rows. Record that as a coordination flag toward the plan level, and still take a concrete answer for the row-level question so the session can close.
> - **Test the gate text against a reader who has not read the plan.** If the question cannot be answered from the brief alone, the brief is incomplete. This is the same discipline as a success criterion that cannot be checked from the task file alone.
>
> WRONG — the gate presents the artifact's own vocabulary:
> ```
> Which suggested <registry> registrations do you approve for <task>?
>   - The 3 ACCEPT rows (<row-a>, <row-b>, <row-c>)
>   - None
>   - All 15
> # "I don't understand what you are asking."
> ```
> CORRECT — the gate leads with what the decision does, in the reader's terms, then asks:
> ```
> The tool keeps a list of files to re-check when a build changes text they quote.
> Adding a file to the list edits one JSON line. It does not edit the file or file an item.
> The scanner found 15 files that quote changed text and are not on the list:
>   3 are documentation you maintain, so watching them is useful.
>   12 are the tool's own test data, so warnings would be noise.
> Which should go on the list?  [the 3 docs / none / all 15 / something else is unclear]
> ```

**Applies to** any orchestration or task file that declares a user gate: approve or reject tables, dry-run summaries before a live write, scope confirmations. It matters most where the presented artifact was specified in the vocabulary of the tool or the plan rather than of the person answering.

### Selective Helper Enumeration in Spawn Prompts

When a task brief instructs a subagent to copy helpers from a reference or template module, "verbatim from reference" is ambiguous — the subagent typically copies ALL helpers, triggering unused-symbol diagnostics and pushing borderline files past the line limit. The fix is in the spawn prompt, not the lint rule. This subsection is the canonical anchor for reviewer Check 030 (USED-helper enumeration); it elaborates the spawn-prompt discipline summarized as `verify-before-cite.md §9.B.7`.

> [!constraint] Spawn prompts MUST enumerate USED helpers explicitly rather than instruct "verbatim from reference"
> WRONG — "Helpers — copy verbatim from {reference module}." The subagent copies
> ALL helpers; unused ones trigger LSP `unused-function`-class diagnostics and
> inflate file size past project limits.
>
> CORRECT — enumerate the USED and NOT-used sets explicitly:
>
> ```
> Helpers — copy ONLY what your module uses, not all N. For Task X:
>   USED     = _to_int, _to_decimal, _to_date, _split_localized
>   NOT used = _to_bigint, _to_str, _to_str_64, _to_datetime, _to_raw_text
> Do NOT embed unused helpers.
> ```

> [!practice] Indirect-dependency audit
> Some helpers call other helpers internally (e.g., `_split_localized` may call
> `_to_str` or `_to_raw_text`). When trimming, grep for each candidate-deletion
> helper inside the file body. Indirectly-called helpers MUST be retained even
> when not used directly. Verification:
>
> ```bash
> # For each helper considered for removal:
> grep -nE "<helper>\(" <file>
> # If matches > 0 inside another retained helper's body → keep.
> ```

A related code-generation discipline applies when the LSP reports a diagnostic the agent suspects is stale:

> [!practice] Do not silence a stale linter diagnostic with an inline suppression
> Suppressing a diagnostic instead of resolving it is an anti-pattern: a stale
> diagnostic clears on the next LSP refresh, and the suppression then becomes
> permanent dead weight that also hides any future real defect on the same line.
> When a diagnostic is stale, wait for the refresh; when it is real, fix the
> underlying cause. Inline suppression directives — illustratively, an
> ignore-comment or an allow-attribute in whatever language is in use — are not a
> substitute for either. (Verify stale-vs-real per the verify-before-acting LSP
> discipline in `agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md`
> §1.18.)

### Completion Tracking (BINDING)

**After each Session completes:**
1. Update Session status to COMPLETE in Orchestration
2. Update Sprint Plan's Sessions table to mark session COMPLETE
3. Create Summary file in Outputs/
4. Complete the Orchestration's **Capture lessons** checklist item, worded as in `templates/orchestration.md`. The next id, the lesson file template and the frontmatter come from `handlers/run.md` § Step 4.2: Lesson Capture
5. Regenerate `LessonsLearned/00-Index-LessonsLearned.md` with `generate_lessons_index.py --write`
6. If lesson severity is HIGH or lesson recurs 2+ times, consider promoting to `.claude/rules/` (update lesson status to `rule` and set `applied-as` path)

**After each Sprint completes:**
1. Update Sprint Plan status to COMPLETE
2. Update Master Plan's Sprint Overview table to mark sprint COMPLETE
3. Update Master Plan's Session Completion Tracking table
4. Fill the Sprint Signoff verdict in this same step — never leave it "pending review" — and advance the Sprint Plan `Status:`, the signoff verdict, and every index or rollup row together. Where two of them already disagree, resolve against the verification report and the Recovery, never against the more convenient record (`exit-criteria-fidelity.md` §16.11)

**After entire Plan completes:**
1. Update Master Plan status to COMPLETE
2. Close every backlog item in the Master Plan's `**Resolves:**` header field: a dated resolution note in the item file, then `update_backlog.py --status=COMPLETE`, then regenerate the backlog index (run handler Step 4.3)
3. Final git commit with "Complete {PlanName} project"
4. *If Meta-Plan was used:* Meta, Scaffold, and Exec Master Plans marked COMPLETE

### Module Split Threshold

> [!practice] Module Split for Wide Dataclasses
> Adapter/client modules whose row dataclass exceeds 75-80 fields SHOULD be split into:
> - **Public module:** thin facade exposing only the fields downstream tasks consume
> - **Private companion module (`_{module}_full.{ext}`):** complete dataclass with all 75-80+ fields

When task briefs reference adapter modules, verify the field count before authoring. Modules exceeding the threshold that have NOT been split yet should be noted as candidates for splitting before the task encodes field-access patterns.

> [!hazard] Format-Restore Overhead Warning
> When splitting a wide dataclass module, verify the consumer count is >1 before splitting. Format-restore overhead (reconstituting the full dataclass for serialization from the companion module) can exceed the token savings from the split in single-consumer cases.

**Cross-reference:** [Large-File Read Tactics](session-context-budget.md#large-file-read-tactics) in `references/session-context-budget.md` — apply large-file tactics when reading the wide companion module at task execution time.

### Cross-Sprint Deferred-Finding Ownership

> [!constraint] A deferred finding MUST have a forward owning action in the gate-opening sprint, not a backward cross-reference to a CLOSED task
>
> When a sprint defers a finding because its gate (a prerequisite task in another sprint) has not yet opened, the deferring sprint's closeout MUST create a **forward owning action** in the gate-opening sprint — a success-criterion checkbox or a backlog item — so the finding has a live owner regardless of execution order.
>
> WRONG — backward-only cross-reference; the deferred finding has no live owner after the deferring sprint closes:
> ```
> Sprint-B Task 1 note: "land this BEFORE Sprint-A Task 2's finding update."
> Master Plan dependency: Sprint-B Task 1 → Sprint-A Task 2 (finding) | ⏳ Pending
> # Sprint-A ran first, deferred the finding, and CLOSED. Nothing now applies it.
> ```
>
> CORRECT — the deferring sprint records the deferral AND assigns a forward owning action in the gate-opening sprint's closeout (a success-criterion checkbox or a backlog item), so the finding has a live owner regardless of execution order:
> ```
> Sprint-A Summary: "Finding DEFERRED — gate is Sprint-B Task 1. Owner: Sprint-B closeout."
> Sprint-B Sprint-Plan Success Criteria: "[ ] After Task 1 lands, apply the deferred finding."
> Master Plan dependency row: Sprint-B Task 1 → deferred finding follow-up (owned by Sprint-B closeout).
> ```
>
> Two reinforcing safeguards: (1) a deferral note that names a CLOSED task as the future owner is a red flag — reassign to a live, not-yet-run sprint/session; (2) verify the artifact's live state before trusting "deferred" bookkeeping (a grep that returns 0 confirms the finding is genuinely unapplied, not just mis-tracked).

#### Reviewer Check 068 — Deferred Finding Owner Is a CLOSED Task

- **Severity / Role / Type:** BLOCKER | Dependency Reviewer | NEW
- **What:** A dependency or sequencing row that names a COMPLETE/CLOSED task as the owner of still-pending deferred work is stale and MUST be flagged.
- **Detection:** In the Master Plan and Sprint Plans, find rows whose status is ⏳ Pending and whose owner task is marked COMPLETE/CLOSED. Any such row → BLOCKER.
- **Finding template:**
```
[BLOCKER] Deferred-finding owner is CLOSED
File: {plan file path} | Location: {dependency/sequencing row}
Issue: Dependency row names {closed_task_id} (CLOSED) as owner of still-pending work
Fix: Reassign ownership to a live not-yet-run sprint/session per references/task-file-and-tracking-requirements.md §9 | Confidence: HIGH
```

---

*Anchor: [session-plan-requirements.md](session-plan-requirements.md) §8 Required Files Per Level, Execution Strategy (the DELEGATED-trigger canonical). Companion: [destructive-change-requirements.md](destructive-change-requirements.md).*
