# Scaffolding Master Plan Template

Use this template when creating `{Abbrev}-Master-Plan.md` inside `Exec-{Abbrev}/` from Consolidated Context parts.

**When to use:** After a Meta-Plan Discovery phase produces Consolidated Context parts.

---

```markdown
# {PlanName} Execution Plan

**Plan Abbreviation:** {ABBREV}
**Status:** READY_TO_EXECUTE
**Created:** {today's date}
**Type:** Execution Plan (scaffolded from Discovery)
**Prerequisite:** Meta-{ABBREV} (Discovery Phase) — COMPLETE
**Resolves:** {BLI-{NNN}, comma-separated, or "none" — carried from the Meta-Plan; `/planwise run` closeout closes each item when Status reaches COMPLETE}
**Requirements:** {the path of the word-for-word copy of the original request, relative to this file's folder, or "none" — `../../Plan-Build/{PlanName}/{ABBREV}-Requirements.md` when that file exists; `/planwise run` compares it with the finished change when the plan's last open session closes}
**Review:** not reviewed

---

## Vision <!-- REQUIRED when: spec version is 2 -->

{Vision statement — what this plan builds and why it matters. Derived from the Meta-Plan's purpose.}

---

## Input: Consolidated Context Parts <!-- REQUIRED when: spec version is 2 -->

These parts are the PRIMARY INPUT from the Discovery Phase. Every sprint and task references them.

<!-- from: part_lines -->
| Part | File | Lines | Sprint Scope |
|------|------|-------|--------------|
| 1 | `Meta-{ABBREV}/Outputs/{ABBREV}-Consolidated-Context-Part-1-{Topic}.md` | {N} | {Sprint name} |
| 2 | `Meta-{ABBREV}/Outputs/{ABBREV}-Consolidated-Context-Part-2-{Topic}.md` | {N} | {Sprint name} |
| 3 | `Meta-{ABBREV}/Outputs/{ABBREV}-Consolidated-Context-Part-3-{Topic}.md` | {N} | {Sprint name} |
| {N} | ... | {N} | {Sprint name or "Cross-sprint reference"} |
<!-- /from: part_lines -->

**Cross-sprint reference parts** (if any) are not tied to a single sprint — relevant portions are extracted into each sprint's Execution Input.

---

## Execution Inputs <!-- REQUIRED when: spec version is 2 -->

Sprint-scoped files extracted from Consolidated Context parts during scaffolding. Each sprint's Execution Input contains ONLY the content relevant to that sprint's tasks.

<!-- from: input_lines -->
| Sprint | Execution Input File | Lines | Extracted From |
|--------|---------------------|-------|----------------|
| 01 | [`Sprint-01-{Name}/{ABBREV}-S01-Execution-Input.md`](Sprint-01-{Name}/{ABBREV}-S01-Execution-Input.md) | {N} | Part {N} + Part {N} |
| 02 | [`Sprint-02-{Name}/{ABBREV}-S02-Execution-Input.md`](Sprint-02-{Name}/{ABBREV}-S02-Execution-Input.md) | {N} | Part {N} + Part {N} |
<!-- /from: input_lines -->

Task files reference their sprint's Execution Input (with section numbers), NOT the original Consolidated Context parts.

---

## Sprint Overview <!-- REQUIRED when: spec version is 2 -->

<!-- from: sprints -->
| Sprint | Name | Purpose | Primary Input | Sessions | Status |
|--------|------|---------|---------------|----------|--------|
| 01 | [{SprintName}](Sprint-01-{SprintName}/{ABBREV}-S01-Sprint-Plan.md) | {What this sprint delivers} | Part {N} | {count} | ⏳ NOT STARTED |
| 02 | [{SprintName}](Sprint-02-{SprintName}/{ABBREV}-S02-Sprint-Plan.md) | {What this sprint delivers} | Part {N} | {count} | ⏳ NOT STARTED |
<!-- /from: sprints -->

**Total Sessions:** {sum}
**Prerequisite For:** {downstream project or "None"}

---

## Sprint-to-Part Mapping <!-- REQUIRED when: spec version is 2 -->

| Sprint | Primary Part(s) | Reference Part(s) | Key Deliverables |
|--------|----------------|-------------------|------------------|
| 01 | Part {N} | Part {N} (cross-ref) | {deliverables} |
| 02 | Part {N} | Part {N} (cross-ref) | {deliverables} |

---

## Global Source Map <!-- REQUIRED when: spec version is 2 -->

Assigns a global number to each spec output for cross-EI traceability. Execution Inputs cite sources using `Spec #{N} ({filename})` format — the number comes from this table.

| # | Source File | Primary Sprint | Also Used By |
|---|-------------|----------------|--------------|
| 1 | `{spec-output-filename-1.md}` | S{XX} | {other sprint(s) or "—"} |
| 2 | `{spec-output-filename-2.md}` | S{XX} | {other sprint(s) or "—"} |

**Shared sources:** When "Also Used By" lists additional sprints, those sprints' Execution Inputs include that source in their `Extracted from:` header.

---

## Session Completion Tracking <!-- REQUIRED when: spec version is 2 -->

> **Update this table when each session completes.**

<!-- from: tracking -->
| Sprint | Session | Status | Summary File | Completed |
|--------|---------|--------|--------------|-----------|
| Sprint-01 | Session-01-{Name} | ⏳ NOT STARTED | - | - |
<!-- /from: tracking -->

---

## Execution Ordering <!-- REQUIRED -->

<!-- from: ordering -->
**Declared ordering:** `Sprint-01 → { Sprint-02 ∥ Sprint-03 }`
<!-- /from: ordering -->

<!-- The `∥` symbol marks sprints declared to run in parallel. A parallel claim
     inferred from cluster names alone (e.g. "agents vs handlers, disjoint
     files") is not a computed fact — every `∥` pair declared here MUST have
     its write-sets intersected in the Computed Write-Set Intersection table
     below before the ordering is treated as binding. -->

### Write-Sets <!-- REQUIRED when: spec version is 2 -->

<!-- Collected from each sprint's own Sprint Plan `## Write-Set` section. A path counts once, at
     its highest figure. The total counts a path of several sprints once. -->

The size cells sum the Sprint Plans' Write-Set cells. A figure a task's Required Context row supplies is pinned by that task's `**Measured:**` footer. See `references/session-context-budget.md` for the conversion rates.

<!-- from: write_sets -->
| Sprint | Write-set | Count | KiB | ~Tokens |
|--------|-----------|------:|----:|--------:|
| Sprint-01 | `{path/or/directory}`, `{path/or/directory}` | {F} | {K} | ~{X}K |
| Sprint-02 | `{path/or/directory}`, `{path/or/directory}` | {F} | {K} | ~{X}K |

**Write-set total:** ~{T}K tokens over {F} distinct paths (information only)
<!-- /from: write_sets -->

### Computed Write-Set Intersection <!-- REQUIRED when: spec version is 2 -->

<!-- Every declared-parallel pair above MUST appear here with its computed
     result shown — never asserted, never inferred from cluster names. `∅`
     means the parallelism stands as declared. A non-empty intersection
     permits exactly two dispositions: (1) serialize the pair, dropping `∥`;
     or (2) qualify the parallelism per-file, naming an explicit task-level
     ordering edge for each shared file (`S0A-01-0x → S0B-01-0y`). A gate
     marker that is an assumption rather than a runnable command (e.g. "n/a —
     single-writer per sprint") is not a valid Verdict. A sprint pair that the
     declared-ordering line does not join, and that shares a path, also takes a
     row `Sprint-M, Sprint-N (no edge)`. Its Verdict is an ordering edge added
     to the declared-ordering line, or
     `MUST NOT run concurrently` naming the shared file, per rule 16.6 of
     `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md`. -->

<!-- from: pairs -->
| Declared pair | Intersection | Verdict |
|----------------|---------------|---------|
| Sprint-02 ∥ Sprint-03 | `{shared/path.ext}` or `∅` | {✅ disjoint — parallel stands / ❌ NOT disjoint — serialized / ⚠ NOT disjoint — qualified per-file: `S0A-01-0x → S0B-01-0y`} |
<!-- /from: pairs -->

**Recompute this matrix whenever any sprint's write-set changes.** Last
recomputed: {today's date}.

---

## Dependencies <!-- REQUIRED when: spec version is 2 -->

<!-- from: dependencies -->
| Dependency | Required For | Status |
|------------|--------------|--------|
| Meta-{ABBREV} Consolidated Context Parts | All sprints | ✅ COMPLETE |
| {Additional dependency} | {Which sprint} | {Status} |
<!-- /from: dependencies -->

---

## Decisions (Locked) <!-- REQUIRED when: spec version is 2 -->

<!-- from: decisions -->
| ID | Decision | Rationale | Covered By |
|----|----------|-----------|------------|
| D1 | {what was decided, in one sentence} | {why; what the alternative was} | - |
<!-- /from: decisions -->

---

## Requirement Traceability <!-- REQUIRED when: items has any -->

A row is one item of the design that is no decision. `Covered By` names the tasks that carry the item out.

<!-- from: items -->
| Id | Kind | Statement | Source | Covered By |
|----|------|-----------|--------|------------|
<!-- /from: items -->

---

## Success Criteria <!-- REQUIRED when: spec version is 2 -->

<!-- from: criteria -->
### Sprint-01 Complete When: <!-- REQUIRED when: spec version is 2 -->
- [ ] {Measurable criterion from Part's "What This Enables"} — Owner: {task-id}
- [ ] {Measurable criterion} — Owner: {task-id}

### Project Complete When: <!-- REQUIRED when: spec version is 2 -->
- [ ] All sprints complete — Owner: {sprint signoff or closeout task-id}
- [ ] {Final deliverable criterion} — Owner: {task-id}
- [ ] All Consolidated Context part content implemented — Owner: {closeout task-id}
- [ ] Every item in **Resolves:** is COMPLETE with a dated resolution note (or Resolves is "none") — Owner: {closeout task-id}
<!-- /from: criteria -->

---

## Risk Mitigation <!-- REQUIRED when: spec version is 2 -->

| Risk | Impact | Mitigation |
|------|--------|------------|
| Context compaction loses progress | High | Recovery file updated after EVERY task |
| Spec parts need revision during execution | Medium | Flag in recovery, note divergence, continue |
| {Project-specific risk} | {Impact} | {Mitigation} |

---

## Contract Keys <!-- OPTIONAL -->

A row is one public name the plan introduces: a function, class, module path, CLI flag, config key or constant that a later task, a test or code outside the plan uses. A column or table prefix that a task of another sprint searches for takes a row too. Each row is fixed at plan time, changed only by a name correction.

> [!binding] Every Row States Where Its Name Came From <!-- REQUIRED -->
> The Source cell reads `requirement: "{quote}"`, `convention: {path}:{line}` or `assumption`. A quote holds the words that state the name, with each `|` escaped as `\|`. A path and line cite a sibling definition whose pattern fixes the name. Every other name is an `assumption`.

<!-- from: facts -->
| Key | Kind | Literal | Source | Defining Task | Consuming Tasks |
|-----|------|---------|--------|---------------|-----------------|
| `{KeyName}` | {function, class, module path, CLI flag, config key, constant, or column or table prefix} | `{exact name}` | {requirement with its quote, convention with its path and line, or assumption} | {Abbrev}-S{XX}-{YY}-{ZZ} | {Abbrev}-S{XX}-{YY}-{ZZ} |
<!-- /from: facts -->

The Consuming Tasks cell lists the later tasks that use the name, and reads `external` when none does. A gate writes the `Literal` cell verbatim, never a census placeholder. The cross-sprint-touch lint reads this table and the Step-1 line of a consuming task that first writes a shared file.

---

## References <!-- REQUIRED when: spec version is 2 -->

| Document | Purpose |
|----------|---------|
| [Meta-{ABBREV}/Outputs/](../Meta-{ABBREV}/Outputs/) | Consolidated Context Parts (primary input) |
| [{ABBREV}-META-Master-Plan.md](../Meta-{ABBREV}/{ABBREV}-META-Master-Plan.md) | Discovery Phase overview |
| {Additional references} | {Purpose} |

---

## Plan-Specific Sections <!-- OPTIONAL -->

Write any section that no heading above covers here, as an `###` H3. Never add it as a new `##` H2 elsewhere in this file, and draft one `idea` feedback draft for each new H3 heading (see `references/feedback-drafting.md`).

### {Section Heading} <!-- OPTIONAL -->

{content}

---

*Scaffolded from: Meta-{ABBREV} Discovery Phase ({N} Consolidated Context parts)*
<!-- from: change_log -->
*Last Updated: {today's date}*
<!-- /from: change_log -->
<!-- Bump to today's date with a short parenthetical (≤120 characters) naming what changed.
     **Replace the previous value — do not preserve it.** History belongs in a changelog
     file, not in this line. -->
```

---

## Key Differences from Standard Master Plan

| Feature | Standard | Scaffolding |
|---------|----------|-------------|
| Vision source | User provides | Derived from Meta-Plan |
| Sprint structure | User defines | Derived from part `Scope:` fields |
| Input section | None | "Input: Consolidated Context Parts" table |
| Execution Inputs | None | One per sprint — extracted from parts |
| Sprint-to-Part mapping | None | Required — maps sprints to source parts |
| Dependencies | Various | Always includes "Meta parts COMPLETE" |
| Task Required Context | Various files | MUST reference sprint Execution Input (NOT original parts) |
