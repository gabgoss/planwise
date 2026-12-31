# Master Plan Template

Use this template when creating `{Abbrev}-Master-Plan.md`.

---

```markdown
# {PlanName} Master Plan

**Plan Abbreviation:** {ABBREV}
**Status:** READY_TO_EXECUTE
**Created:** {today's date}
**Token Saver:** inherit   <!-- optional; "inherit" (or omit) = use config.yaml context.token_saver; "on"/"off" overrides Token Saver for THIS plan only. Overhead numbers are always project-level. -->
**Resolves:** none   <!-- BLI-{NNN}, comma-separated, or "none": the backlog items this plan was authored to close. `/planwise run` closeout (Step 4.3) closes each one when Status reaches COMPLETE. An item left out of this field stays PLANNING after the plan ships. -->
**Requirements:** none   <!-- the path of the word-for-word copy of the original request, relative to this file's folder, or "none". `/planwise run` compares the copy with the finished change when the plan's last open session closes. With "none" that review is skipped, and the summary records the skip. -->
**Review:** not reviewed

---

## Vision <!-- REQUIRED -->
<!-- Counts stated here (handler files, references, agents, open backlog rows, test files)
     are the copies a later refresh forgets: they are prose, so a sweep written against the
     Sprint Overview or an inventory table's wording never matches them. When any count in
     this file is refreshed against a live source, re-derive EVERY other statement of that
     same fact in the same pass — keyed on the claim's shape (`[0-9]+ {noun}`), not on the
     phrasings already known to be stale. See scaffolding-hygiene.md §12.4. -->


{User's vision statement - 2-3 sentences describing what this plan accomplishes and why it matters}

---

## Execution Inputs <!-- OPTIONAL — Exec plans scaffolded from a Discovery phase -->

<!-- Include only in an Exec plan scaffolded from a Discovery phase's Consolidated Context
     parts. Omit the section, with its three H3s, in every other plan. -->

Sprint-scoped files extracted from the Consolidated Context parts during scaffolding. Task files cite their sprint's Execution Input by section number, never the original parts.

<!-- from: input_lines -->
| Sprint | Execution Input File | Lines | Extracted From |
|--------|----------------------|-------|----------------|
| {XX} | `Sprint-{XX}-{Name}/{ABBREV}-S{XX}-Execution-Input.md` | {N} | Part {N} + Part {N} |
<!-- /from: input_lines -->

### Consolidated Context Parts <!-- REQUIRED when: spec version is 2 -->

<!-- from: part_lines -->
| Part | File | Lines | Sprint Scope |
|------|------|-------|--------------|
| {N} | `{path to the Consolidated Context part}` | {N} | {sprint name, or "Cross-sprint reference"} |
<!-- /from: part_lines -->

### Sprint-to-Part Mapping <!-- REQUIRED when: spec version is 2 -->

| Sprint | Primary Part(s) | Reference Part(s) | Key Deliverables |
|--------|-----------------|-------------------|------------------|
| {XX} | Part {N} | Part {N} (cross-ref) | {deliverables} |

### Global Source Map <!-- REQUIRED when: spec version is 2 -->

Assigns a global number to each spec output. Execution Inputs cite a source as `Spec #{N} ({filename})`, with the number from this table.

| # | Source File | Primary Sprint | Also Used By |
|---|-------------|----------------|--------------|
| {N} | `{spec-output-filename.md}` | S{XX} | {other sprint(s), or "none"} |

---

## Discovery Inputs <!-- OPTIONAL — a Discovery (meta) plan that gathers sources and hands the user a gate -->

<!-- Include only in a Discovery plan, which reads a set of sources, writes Consolidated Context
     Parts and stops at two gates the user answers. Omit the section, with its four H3s, in every
     other plan. Keep this section at plan level, and keep a gate's detail in the gated session's
     Orchestration and Recovery files under `User-Action Gate`. -->

### Source Material <!-- REQUIRED when: spec version is 2 -->

Sources the Discovery plan reads. The table names each one by reference and never copies its content.

| # | Source | Location | Used By |
|---|--------|----------|---------|
| {N} | {source name} | `{path or URL}` | S{XX} |

### Expected Consolidated Context Parts <!-- REQUIRED when: spec version is 2 -->

| Part | Topic | Kind | Scope | Target Bytes | Target Tokens |
|------|-------|------|-------|--------------|---------------|
| {N} | {topic} | {sprint or reference} | {what the Part covers, and what it leaves out} | {N} | {N} |

### Hypotheses <!-- REQUIRED when: spec version is 2 -->

<!-- Confirmed By names the task that tests the claim. That task carries an execution step that
     tests the claim and a success criterion that returns CONFIRMED, REFUTED or UNVERIFIED. The
     orchestrator of the task's session writes that verdict into Status when it closes the session.
     Status reads OPEN until then. -->

| # | Hypothesis | Confirmed By | Status |
|---|------------|--------------|--------|
| {N} | {claim the Discovery plan tests} | {task-id} | OPEN |

### User-Action Gates <!-- REQUIRED when: spec version is 2 -->

A Discovery plan has two gates, one row each. The approaches gate hands the user the parts with their open questions and blocks the closing task, and the ratification gate hands the user the finished parts and blocks the session end.

| Gate | Trigger | What the User Receives | Allowed Answers |
|------|---------|------------------------|-----------------|
| {gate name} | {condition that stops the session} | {document or summary handed to the user} | {answer 1, answer 2} |

---

## Sprint Overview <!-- REQUIRED -->

<!-- The Name cell takes the link to the Sprint Plan of its row, with the sprint name as the text:
     `[{SprintName}](Sprint-01-{SprintName}/{Abbrev}-S01-Sprint-Plan.md)`. -->

<!-- from: sprints -->
| Sprint | Name | Purpose | Sessions | Status |
|--------|------|---------|----------|--------|
| 01 | {SprintName} | {What this sprint delivers} | {count} | ⏳ NOT STARTED |
<!-- /from: sprints -->

<!-- from: strategy -->
<!-- /from: strategy -->

**Total Sessions:** {sum of all sessions} <!-- REQUIRED -->
**Prerequisite For:** {next plan or "None - standalone project"}

### Paid Effects <!-- REQUIRED when: gates has any -->

<!-- from: effects -->
| Effect | Task | Cost | Approval |
|--------|------|------|----------|
<!-- /from: effects -->

---

## Deferred Authoring <!-- OPTIONAL — include ONLY when a declared sprint or session was deliberately not authored this pass -->

<!-- Omit this section entirely when every declared sprint and session was authored.
     When present, the plan-completeness checks subtract these rows before comparing
     declared counts against what is on disk, so an undeclared shortfall still fails.
     Each trigger must be concrete — something a future session can test — not "later". -->

<!-- from: deferral -->
| Sprint / Session | Not authored because | Unblocked when |
|------------------|----------------------|----------------|
| Sprint-{XX} ({SprintName}) | {why its design depends on an earlier sprint's finding} | {the concrete trigger} |
<!-- /from: deferral -->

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
| {Document or prior plan} | {Which sprint needs it} | ⏳ Pending |
<!-- /from: dependencies -->

---

## Decisions (Locked) <!-- REQUIRED when: spec version is 2 -->

<!-- from: decisions -->
| ID | Decision | Rationale | Covered By |
|----|----------|-----------|------------|
| D1 | {what was decided, in one sentence} | {why; what the alternative was} | - |
<!-- /from: decisions -->

---

## Session Completion Tracking <!-- REQUIRED -->

> **Update this table when each session completes.**

<!-- from: tracking -->
| Sprint | Session | Status | Summary File | Completed |
|--------|---------|--------|--------------|-----------|
| Sprint-01 | Session-01-{Name} | ⏳ NOT STARTED | - | - |
<!-- /from: tracking -->

**Status Legend:**
- ✅ COMPLETE - All tasks done, summary written, verification passed
- 🔄 IN PROGRESS - Currently executing
- ⏳ NOT STARTED - Ready to begin
- ⛔ BLOCKED - Cannot proceed (document reason)

---

## Success Criteria <!-- REQUIRED -->

<!-- from: criteria -->
### Sprint-01 Complete When: <!-- REQUIRED when: spec version is 2 -->
- [ ] {Measurable criterion 1} — Owner: {task-id}
- [ ] {Measurable criterion 2} — Owner: {task-id}

### Project Complete When: <!-- REQUIRED when: spec version is 2 -->
- [ ] All sprints complete — Owner: {sprint signoff or closeout task-id}
- [ ] {Final deliverable criterion} — Owner: {task-id}
- [ ] Every item in **Resolves:** is COMPLETE with a dated resolution note (or Resolves is "none") — Owner: {closeout task-id}
- [ ] {Every row of User-Action Gates is resolved, or delete this line when the plan has no gate} — Owner: {task-id}
<!-- /from: criteria -->

---

## Requirement Traceability <!-- REQUIRED when: spec version is 1 --> <!-- OPTIONAL — include when the plan's requirements arrive as a numbered list -->

A row maps one command, flag or module that a requirement names to the task that writes its file. The File must sit on the owning task's `**Output:**` line. A requirement that names several surfaces takes one row for each, and the Req cell may stay empty on a continuation row.

| Req | Requirement | Surface | Owning Task | File |
|-----|-------------|---------|-------------|------|
| {R-1} | {the requirement's own words} | {the command, flag or module it names} | {Abbrev}-S{XX}-{YY}-{ZZ} | `{path}` |

---

## Requirement Traceability <!-- REQUIRED when: items has any -->

A row is one item of the design that is no decision. `Covered By` names the tasks that carry the item out.

<!-- from: items -->
| Id | Kind | Statement | Source | Covered By |
|----|------|-----------|--------|------------|
<!-- /from: items -->

---

## Risk Mitigation <!-- REQUIRED when: spec version is 2 -->

| Risk | Impact | Mitigation |
|------|--------|------------|
| Context compaction loses progress | High | Recovery file updated after EVERY task |
| {Project-specific risk} | {Impact} | {Mitigation} |

---

## Out of Scope <!-- OPTIONAL -->

<!-- Include when the plan deliberately excludes work a reader could expect it to cover.
     Omit the section otherwise. -->

- {Excluded item} — {why it is excluded, and where it goes instead, or "not planned"}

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

## Carried-Forward Coordination Flags <!-- OPTIONAL -->

<!-- Include when a session routed a coordination flag to a follow-up plan that is not yet
     written. Omit the section when there is none. The follow-up plan's author reads these
     rows at scaffold time. Add one H3 block per source session. -->

### From {source-session-id} — recorded {date} <!-- REQUIRED when: spec version is 2 -->

| Flag # | Source Task | Destination | Observation | Recommended Action |
|--------|-------------|-------------|-------------|--------------------|
| {n} | {source-task-id} | {follow-up plan or backlog item} | {observation} | {recommended action} |

---

## References <!-- REQUIRED when: spec version is 2 -->

- [{Reference document}](path) - {What it provides}

---

## Plan-Specific Sections <!-- OPTIONAL -->

Write any section that no heading above covers here, as an `###` H3. Never add it as a new `##` H2 elsewhere in this file, and draft one `idea` feedback draft for each new H3 heading (see `references/feedback-drafting.md`).

### {Section Heading} <!-- OPTIONAL -->

{content}

---

<!-- from: change_log -->
*Last Updated: {today's date}*
<!-- /from: change_log -->
<!-- Bump to today's date with a short parenthetical (≤120 characters) naming what changed.
     **Replace the previous value — do not preserve it.** History belongs in a changelog
     file, not in this line. -->
```
