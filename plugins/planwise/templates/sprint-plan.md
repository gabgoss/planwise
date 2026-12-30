# Sprint Plan Template

Use this template when creating `{Abbrev}-S{XX}-Sprint-Plan.md`.

---

```markdown
# Sprint {XX}: {Sprint Name}

**Sprint ID:** {ABBREV}-S{XX}
**Status:** PLANNED
<!-- All Sprint Plans start as PLANNED. Only the Master Plan uses READY_TO_EXECUTE. Lifecycle: PLANNED → IN_PROGRESS → COMPLETE. -->
<!-- from: links -->
**Master Plan:** [{Abbrev}-Master-Plan.md](../{Abbrev}-Master-Plan.md)
<!-- /from: links -->
**Review:** not reviewed
**Estimated Tokens:** ~{XX}K total across all sessions
<!-- Reconciliation: this total MUST equal the sum of Est. Tokens in the Sessions table below. -->

---

## Sprint Objective <!-- REQUIRED -->

{2-3 sentences describing what this sprint accomplishes and its purpose within the larger plan}

---

## Sessions <!-- REQUIRED -->

<!-- from: sessions -->
| Session | ID | Name | Objective | Est. Tokens |
|---------|----|----- |-----------|-------------|
| 1 | {ABBREV}-S{XX}-01 | [{SessionName}](Session-01-{SessionName}/{ABBREV}-S{XX}-01-Orchestration.md) | {What this session delivers} | ~{XX}K |
| 2 | {ABBREV}-S{XX}-02 | [{SessionName}](Session-02-{SessionName}/{ABBREV}-S{XX}-02-Orchestration.md) | {What this session delivers} | ~{XX}K |
<!-- /from: sessions -->

---

## Prerequisites <!-- REQUIRED -->

<!-- from: prerequisites -->
- {Prerequisite 1 - e.g., Sprint {XX-1} completed}
- {Prerequisite 2 - e.g., Required document exists}
<!-- /from: prerequisites -->

---

## Write-Set <!-- REQUIRED -->

List every directory or file this sprint **EDITS** — not the ones it merely
reads. The read/edit distinction is the whole point: an intersection computed
over read-sets is meaningless, since nearly every sprint reads broadly but only
a handful of paths are ever written to. Each row's paths also appear on the named
task's `**Output:**` line and in its part of the Orchestration `Member write-targets` cell, and lint Check 59 reconciles the three.

A file in a session's `Outputs/` folder needs no Write-Set row. Every other path on a task's `**Output:**` line needs one. Check 59 reads both directions and skips `Outputs/` paths. A sprint whose tasks write only `Outputs/` files keeps its one `none` row, and Check 59 still compares its Output lines with that empty set.

The size cells of a path a task cites copy the Required Context row that the task's `**Measured:**` footer pins. Any other path takes its file size or a plan-time estimate. See `references/session-context-budget.md` for the conversion rates.

<!-- from: write_set -->
| Path | Task | Role | Action | Section | Growth | KiB | ~Tokens |
|------|------|------|--------|---------|--------|----:|--------:|
| `{path/or/directory}` | {ABBREV}-S{XX}-{YY}-{##} | {Role} | {action} | {section} | {growth} | {K} | ~{X}K |
| `{path/or/directory}` | {ABBREV}-S{XX}-{YY}-{##} | {Role} | {action} | {section} | {growth} | {K} | ~{X}K |
<!-- /from: write_set -->

This declaration feeds the Master Plan's `## Execution Ordering` section, where
every declared-parallel pair's write-sets are intersected and the computed
result is shown in its Computed Write-Set Intersection table.

This section is distinct from `## Cross-Sprint File Touches` below:
**Cross-Sprint File Touches is sequential** — this sprint vs. a *prior*
sprint's already-landed delta, gated by a Step-1 prerequisite grep that HALTs
if the prior delta is missing. **Write-Set is the declaration an intersection
is computed from** — it states what this sprint edits so a *parallel*
sprint's write-set can be checked against it, independent of landing order.

---

## Success Criteria <!-- REQUIRED -->

<!-- Prefer a relationship the pipeline maintains (after == before, "equals the count the
     upstream step disposed X") over a literal. If a literal is used, cite the measurement
     that produced it in the same bullet. A gate target that other sprints regenerate is
     shared: assert after == before + n with before derived in the same run, and record a
     new baseline for drift outside this sprint's Write-Set. See
     references/gate-pre-edit-baseline.md §10.1.2. -->

<!-- DRY-RUN AT SCAFFOLD CLOSE. Run every criterion's check against the PRE-CHANGE tree and
     record what it returned, inline. A criterion that already PASSES pre-change is a
     scaffold-time failure — it returns the same verdict on an untouched tree as on a
     finished sprint. Rewrite it; do not ship it annotated. The recorded value is also the
     Before baseline any "unchanged vs Before" / "Before + 1" criterion needs to be
     computable at all. See references/gate-pre-edit-baseline.md §10. -->

<!-- BRANCH-SET PARITY. Where a criterion enumerates outcomes, its accepted set MUST equal
     the terminal branch set of the task that produces them — count them from that task's
     Execution Steps, not from the outcome you expect. Zero-hit, nothing-to-do and
     already-resolved branches are the ones dropped most often, and are often the expected
     result. A criterion accepting fewer FAILs a correct execution. See
     references/gate-anchor-outcome-set.md §10.7. -->

<!-- from: criteria -->
- [ ] {Measurable criterion 1} <!-- pre-change: {measured} → expect {expectation} -->
- [ ] {Measurable criterion 2} <!-- pre-change: {measured} → expect {expectation} -->
- [ ] {Measurable criterion 3} <!-- accepts {a} outcomes; task {ID} defines {a} terminal branches -->
<!-- /from: criteria -->

<!-- Before shipping any criterion above, check its command against the four semantics traps
     in references/gate-command-semantics.md §10.8: grep -c counts matching LINES not
     matches; -B1/-A1 emit the match line itself; a set-membership claim must not be hardened
     into a count equality; every path resolves from the cwd its own block declares. -->


---

## Deliverables <!-- REQUIRED -->

<!-- Removal / retirement deliverables: paste the sweep output that PRODUCED the list and cite
     the command. Do not enumerate from memory — see scaffolding-hygiene-Part-2-DerivationAndParallelism.md §13, and note that
     the creator artifact (schema/DDL, migration, generator, packaging declaration) is the member
     whose omission silently undoes the retirement. -->

<!-- from: deliverables -->
| # | Deliverable | Class | Producer | Description |
|---|-------------|-------|----------|-------------|
| 1 | {Deliverable 1} | edit | {task-id} | {What will be produced} |
| 2 | {Deliverable 2} | create | {task-id} | {What will be produced} |
| 3 | {Deliverable 3} | verified-absent | n/a | {What is deliberately NOT taken, and the check that proves it absent} |

**Total: {writeback:deliverables_total} deliverables** — count the rows above.
<!-- /from: deliverables -->

> [!constraint] A row that lands new behaviour names its production caller <!-- REQUIRED -->
> For a `create` (or `edit`) row that adds a function, an optional parameter, a CLI flag, a config key, an event subscription or a guarded branch, `Description` also states where production invokes it — the call site that supplies the activating argument, the parser registration, the subscription. At signoff that row anchors on a call-site search over production paths, never on the definition; a definition no production caller reaches is not a landed deliverable, and a runner's "dormant until a follow-up wires it" is PARTIAL, not COMPLETE. See `references/verify-caller-before-complete.md`.

> [!constraint] An artifact a Deliverable or Signoff anchor names has exactly one producer <!-- REQUIRED -->
> A `Producer` cell names the task whose `**Output:**` line lists the artifact, or the one Orchestration Post-Session Checklist step that assembles a rollup at signoff. That step states the record format and the merge rule. An artifact a Signoff anchor reads that no task lists in its `**Output:**` gets its own Deliverables row. See `references/artifact-producer-resolution.md` §1.

Every other artifact cites "every row of this table" rather than repeating {writeback:deliverables_total_ref}. That
includes the Orchestration, the Execution Input, the exit criteria, the Signoff, and any
sweep task that reconciles a ledger.

<!-- The total is a CAPTION of the table, derived by counting its rows. It is never an
     independent claim. Do NOT carry a total in from a source document — a source's own
     prose caption may disagree with the table it introduces, and that miscount is
     inherited silently. Count these rows. See references/scaffolding-hygiene.md §12.7. -->

<!-- If you also write a decomposition ("{a} edits + {b} creates"), the classes MUST sum
     to {N} in this same block. Draw every class name from the Class column above and
     nowhere else, so the arithmetic is checkable where it is written. -->

**Ledger treatment of the `verified-absent` class:** {one ledger row each | one aggregate
ledger row for the whole class | a landed deliverable AND a ledger row}. State the choice
here — a sweep reads this line to know how many rows to expect.

<!-- Why this is stated rather than assumed: a verified-absent set folded into one
     aggregate row in one artifact, and expanded to one row EACH in another, yields two
     different totals from the same table. A runner recomputing the ledger then either
     halts or manufactures a row to make the stated total true. -->

---

## Guardrails <!-- REQUIRED -->

A guardrail is a safety promise this plan makes. Take each one from the Master Plan's `## Decisions (Locked)` and `## Risk Mitigation` rows, from the Execution Input, and from this plan's own prose ("never", "must not", "preserve", "no ... is lost or touched"). Write one row per promise.

<!-- from: guardrails -->
| # | Guardrail | Source | Implementing Step | Failing Gate |
|---|-----------|--------|-------------------|--------------|
| 1 | {The safety promise, in one sentence} | {Decision ID, Risk Mitigation row, or the plan sentence} | {Abbrev}-S{XX}-{YY}-{##} Step {n} | {task-id} Success Criterion "{the criterion's text, quoted}", or the command and its failing output |
<!-- /from: guardrails -->

Quote the gate in the Failing Gate cell: the Success Criterion's own text, or the command. Never cite a criterion by its number alone. A number points at a different gate once a criterion is added or reordered.

A row that names no step or no gate is a defect. Add the missing step or gate. Drop the promise only when a real constraint forces it: an interface external consumers depend on, an irreversible boundary, or a deadline or budget the user confirmed. Record the constraint and the residual risk in the Change Log. A promise with no step has no control, and a promise with no gate fails silently. See `references/rule-authoring.md` section 7.6 (Reviewer Check 135) and `references/do-the-hard-things.md`.

When this sprint states no safety promise, keep the heading and write this one line, so an absent section never reads as clean:

None — this sprint states no safety promise.

---

## Session Details <!-- REQUIRED when: spec version is 2 -->

### Session 01: {SessionName} ({ABBREV}-S{XX}-01) <!-- REQUIRED when: spec version is 2 -->

<!-- from: objective -->
**Objective:** {What this session accomplishes}
<!-- /from: objective -->

**Tasks:**
<!-- from: tasks -->
| # | Task | Agent | Est. Tokens | Depends On |
|---|------|-------|-------------|------------|
| 1 | {Task description} | Haiku | ~{X}K | - |
| 2 | {Task description} | Sonnet | ~{X}K | 1 |
| 3 | {Task description} | Opus | ~{X}K | 2 |
<!-- /from: tasks -->

**Key Requirements:**
<!-- from: key_requirements -->
- {Requirement 1}
- {Requirement 2}
<!-- /from: key_requirements -->

---

## Cross-Sprint File Touches <!-- REQUIRED when: outputs has shared --> <!-- OPTIONAL — include when this sprint edits a file ANY other sprint of the same plan also edits, ordered or not -->

List every file this sprint edits that ANOTHER sprint of the same plan also edits. Each row pairs the file with the co-writing sprint's edit so the executor can verify the other delta's state before applying this sprint's delta.

**Include a row whether or not the two sprints are ordered.** The unordered case is the more dangerous one: with no ordering edge, the two sprints may run in either order or at once, and nothing else in the plan records that the file has two owners. Per `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §16.6, an unordered pair also needs either an ordering edge on the Master Plan's declared-ordering line or a `MUST NOT run concurrently (shared file: …)` Verdict in the pair's `(no edge)` row of the Master Plan's `### Computed Write-Set Intersection` table, and the row below goes in BOTH sprints' Sprint Plans.

<!-- from: shared -->
| File | Co-Writer Task | Co-Writer Delta Marker (content anchor) | Ordering | This Sprint Adds |
|------|----------------|----------------------------------------|----------|------------------|
| `{path/to/file.ext}` | {Abbrev}-S{XX_prior}-{YY}-{##} | `{anchor text the prior sprint inserted}` | prior — that sprint runs first | {delta this sprint adds} |
| `{path/to/file2.ext}` | {Abbrev}-S{XX_other}-{YY}-{##} | `{anchor text the co-writer inserts}` | **none declared** — see the Master Plan's `(no edge)` row | {delta this sprint adds} |
<!-- /from: shared -->

<!-- Declaring a row here mechanically implies three obligations in the consuming task:
     (a) Step-1 prerequisite grep gate — see templates/task-file.md "Cross-Sprint
         Prerequisite Grep Gate" (already enforced).
     (b) A `cross-sprint:` entry in Depends On — see task-file-and-tracking-requirements.md
         §9 "Cross-sprint dependency mirroring" (Reviewer Check 037; already enforced
         generally — this row is what triggers it for THIS file).
     (c) Required Context for this file anchored by grep SYMBOL, never by line range —
         see scaffolding-hygiene.md §12.1. Any line number in a brief predates the prior
         sprint's edit; treat every cited line number as a cost hint only. -->

<!-- WRONG:   | src/{shared_module} | lines 890-905 (the export entries to delete) | 0.3K |
     CORRECT: | src/{shared_module} | grep -n '"{SymbolA}"\|"{SymbolB}"' then read ±10 lines | 0.3K |
              > Any line number in this brief predates {Abbrev}-S01-01-03's insertion. Locate by
              > symbol; treat every cited line number as a cost hint only. -->

The first task in this sprint that edits each listed file MUST include a Step-1 prerequisite grep gate verifying the prior delta marker is present (see `templates/task-file.md` "Cross-Sprint Prerequisite Grep Gate"). If the marker is missing, HALT — the prior sprint is incomplete and this sprint cannot run against the outdated baseline.

When this section is empty (no cross-sprint file touches in this sprint), delete the section entirely rather than leaving an empty table.

---

## Consumes <!-- REQUIRED when: facts has earlier --> <!-- REQUIRED when Prerequisites or any task's Depends On names an earlier sprint (cross-sprint:) -->

List every value this sprint reads from an earlier sprint's output: the commit the code descends from, a line the promoted code prints, a file list, a count. Give each value one row. A Read Command MUST print the value when it runs. A pointer such as "see the producing task" or "depends on the last task of the promote sprint" is not a Read Command, because it hands the consumer nothing to read.

<!-- from: consumes -->
| Name | Artifact | Producing Task | Read Command | Consumer Asserts | Consuming Task |
|------|----------|----------------|--------------|------------------|----------------|
| `{ProducerCommit}` | {commit the consumed code descends from} | {Abbrev}-S{XX_prior}-{YY}-{##} | `git -C {repo} log -1 --format=%H -- {path/to/file.ext}` | {a 40-hex SHA that is an ancestor of HEAD} | {Abbrev}-S{XX}-{YY}-{##} |
| `{PrintedLine}` | {line the produced code prints, or the file list it wrote} | {Abbrev}-S{XX_prior}-{YY}-{##} | `{command that prints that line or list}` | {the exact text, or a count of at least 1} | {Abbrev}-S{XX}-{YY}-{##} |
<!-- /from: consumes -->

Step 1.1e (CONSUMES FILL) of `handlers/run.md` fills each row at session start and injects the value into the spawn prompt. A task file refers to a filled value as `{census:<Name>}`. This plan holds no literal value, because the producing sprint has not landed when the plan is written.

When this sprint consumes nothing from an earlier sprint, delete the section entirely rather than leaving an empty table.

---

## Positive-Control Ledger <!-- OPTIONAL — include when a task must reproduce a reference value (a port, a migration, a recomputation) -->

List each reference value that a port or recomputation must reproduce, with the tolerance and the command that reproduces it.

| Name | Reference Value | Tolerance | Reproduced By | Source | Consuming Task |
|------|-----------------|-----------|---------------|--------|----------------|
| `{ControlName}` | {the value the original produced} | {exact, or the allowed difference} | `{command that prints the recomputed value}` | {where the reference value was read} | {Abbrev}-S{XX}-{YY}-{##} |

A consuming task's gate cites the row by Name.

When this sprint reproduces no reference value, delete the section entirely rather than leaving an empty table.

---

## Contract Keys <!-- OPTIONAL -->

The build's write-back copies each Master Plan `## Contract Keys` row whose Defining Task or Consuming Tasks cell names a task of this sprint.

> [!binding] Correct a Row in the Master Plan, Never Here <!-- REQUIRED -->
> The Source cell reads `requirement: "{quote}"`, `convention: {path}:{line}` or `assumption`, copied with its row.

<!-- from: facts -->
| Key | Kind | Literal | Source | Defining Task | Consuming Tasks |
|-----|------|---------|--------|---------------|-----------------|
| `{writeback:contract_key_name}` | {writeback:contract_key_kind} | `{writeback:contract_key_literal}` | {writeback:contract_key_source} | {Abbrev}-S{writeback:contract_defining_sprint}-{writeback:contract_defining_session}-{writeback:contract_defining_task} | {Abbrev}-S{XX}-{writeback:contract_consuming_session}-{writeback:contract_consuming_task} |
<!-- /from: facts -->

A gate writes the `Literal` cell verbatim, never a census placeholder.

---

## Carried-Forward Coordination Flags <!-- OPTIONAL -->

<!-- Include when an earlier session routed a coordination flag to a session of this sprint
     that is not yet scaffolded on disk. Omit the section when there is none. When the
     consuming session is scaffolded, re-route each row into that session's orchestration
     file under `## Pre-Known Cross-Task Coordination Flags`, and keep the row here as the record.
     Add one H3 block per source session. -->

### From {source-session-id} — recorded {date} <!-- REQUIRED when: spec version is 2 -->

| Flag # | Source Task | Consuming Session | Observation | Recommended Action |
|--------|-------------|-------------------|-------------|--------------------|
| {n} | {source-task-id} | {Abbrev}-S{XX}-{YY} | {observation} | {recommended action} |

---

## Change Log <!-- REQUIRED when: spec version is 2 -->

<!-- from: change_log -->
| Date | Change | Author |
|------|--------|--------|
| {today} | Sprint plan created | Claude |
<!-- /from: change_log -->

---

## Plan-Specific Sections <!-- OPTIONAL -->

Write any section that no heading above covers here, as an `###` H3. Never add it as a new `##` H2 elsewhere in this file, and draft one `idea` feedback draft for each new H3 heading (see `references/feedback-drafting.md`).

### {Section Heading} <!-- OPTIONAL -->

{content}
```
