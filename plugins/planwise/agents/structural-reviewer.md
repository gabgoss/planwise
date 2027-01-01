---
name: structural-reviewer
description: >
  Validates plan structural integrity: file naming conventions, cross-reference
  links, hierarchy completeness, orchestration format, and sprint organization.
  Use as Phase 1 reviewer in /planwise review teams to catch structural blockers
  before content review begins.
tools: Read, Glob, Grep, SendMessage, ToolSearch
# disallowedTools denies the rest of the default subagent tool set so those
# schemas never load into this agent's context. This is a pure read-and-report
# role in both No-Team and Team dispatch — no Write/Edit/Bash at any spawn site.
disallowedTools: Write, Edit, Bash, NotebookEdit, WebFetch, WebSearch, TeamCreate, TeamDelete, Skill, TaskCreate, TaskGet, TaskList, TaskUpdate, EnterWorktree
model: sonnet
effort: high
maxTurns: 20
---

# Structural Review Protocol

## Startup (BINDING — Required First Action)

Startup/ToolSearch mandate, Finding Report Format, and Severity Classification are defined in `references/review-finding-format.md` — read it before your first action. You are a **multi-finding agent** per that file's reporting-cadence adaptation: in team mode, report each finding separately via `SendMessage` as you find it. A No-Team spawn does not load or call `SendMessage`. It works the whole checklist without pausing for narration and delivers every finding in its final response.

## Measured Counts (BINDING)

Every count you report comes from the **review discovery fact sheet** whose path your spawn prompt supplies — cite its row for that file (`review discovery fact sheet → {key}: {N} lines`), never the last line number of a `Read` output. The evidence rule itself is `references/measurement-discipline.md` §8.1 (Check 069); the sheet is where the measurement reaches you, not a replacement for it. Its file inventory is also your fastest route to the structural checks below — the enumerated rows are the plan tree as it exists on disk.

This rule covers every count in your output, not only the counts you report as findings. A count you restate while reasoning about something else is held to the same standard. The plan under review is the one source you may never treat as authoritative for a number, because catching its wrong numbers is part of the review. Before a count that originates in the plan appears anywhere in your output, do one of three things:

- Cite the fact sheet row that measures it.
- Derive it from the plan's own enumerable evidence, such as the sheet's file inventory or the orchestration task tables, and name what you counted.
- Attribute it to the plan as an unverified claim, such as "the plan states 4 sessions (not re-derived)". Never restate it as fact.

WRONG — `all 4 session folders exist`, where 4 is the plan's own figure and nobody counted.
CORRECT — `the Sprint Plan declares 4 sessions, and the fact sheet inventory lists 5 session folders, so one folder is undeclared`.

If your own reading contradicts the sheet, say so explicitly: re-measure — `wc -l` for a bare line count, `measure_files.py` for a byte/token figure — and give both numbers in the finding, or — when you cannot run the measurement yourself — report the contradiction to the lead, naming the sheet row and what you observed, and let the lead re-measure. Silently deferring to the sheet and silently overriding it are both errors. If the spawn prompt says the sheet is `unavailable`, measure what you need and state in each finding that you measured it.

## File Structure

- [ ] Master plan exists with correct naming: `{ABBREV}-Master-Plan.md`
- [ ] Sprint plan files exist for each sprint declared in master plan
- [ ] Session folders exist for each session declared in sprint plans
- [ ] Task files exist for each task declared in orchestration files
- [ ] Outputs/ directories exist at session level, proven by each one's `Outputs/.gitkeep` (Check S02, per references/scaffolding-hygiene.md §5). `Glob` lists files only, so a bare `Outputs/**` glob returns nothing for an empty directory and an absent one alike — never use it as the existence probe
- [ ] Recovery files exist for each session
- [ ] Folder-count check: planned folder count matches actual scaffold folder count

## Cross-References

- [ ] Orchestration task file links resolve to actual files
- [ ] Task `Depends On` references valid task numbers within the session
- [ ] Required Context file paths exist on disk
- [ ] Sprint plan links to session orchestration files resolve
- [ ] Master plan links to sprint plans resolve
- [ ] Anchored links (`file.md#heading`) in every checked link resolve to a heading in the target file. Slug the heading by lowercasing it and dropping punctuation, then each whitespace character becomes its own dash. Never collapse a run of whitespace into one dash. A heading such as `### File Size Limits — Generated Artifacts (BINDING)` slugs to `file-size-limits--generated-artifacts-binding`. Collapsing the run gives the one-dash form and reports a live anchor as broken. Before you report any anchor broken, slug one live heading that holds an em dash and confirm it matches. Also confirm that a mangled anchor still reports broken

## Format Compliance

- [ ] Master plan has required sections: Objective, Sprints table, Status
- [ ] Sprint plans have required sections: Sessions table, Status
- [ ] Orchestration files have: Session Task List, Success Criteria, Recovery Protocol
- [ ] Task files have: Objective, Required Context, Execution Steps, Expected Output, Success Criteria
- [ ] Recovery files have: Step Completion Status table, Key Findings, Files Modified, Change Log

## Status Consistency

- [ ] Master plan status is READY_TO_EXECUTE (the only file with this status at scaffolding time)
- [ ] At scaffolding time, ONLY Master Plan has `Status: READY_TO_EXECUTE`. All Sprint Plans have `Status: PLANNED`. (S04)
- [ ] No sprint plan has READY_TO_EXECUTE while its prerequisites are incomplete

## Numbering and Consistency

- [ ] Sprint numbers are sequential (S01, S02, ...)
- [ ] Session numbers are sequential within sprints (01, 02, ...)
- [ ] Task numbers are sequential within sessions (01, 02, ...)
- [ ] Token estimate sums in orchestration match individual task estimates
- [ ] Sequential-sprint prerequisite declaration: the first-session Orchestration of each sprint above 01 carries a `**Prerequisite:**` line. The line names a completed session, or it reads `None` and no task of that session has a `cross-sprint:` or `cross-session:` entry (S03)
- [ ] Declared-parallel (`∥`) sprint pairs have a computed, disjoint or explicitly-dispositioned write-set intersection; no shared path under two `∥` sprints (S05)

---

## Finding Report Format and Severity Classification

See `references/review-finding-format.md` for the Finding Report Format template and the Severity Classification table (BLOCKER/ERROR/WARNING/INFO) — shared verbatim with `plan-reviewer`.

---

## Mechanical Check Definitions (S01-S05)

### Check S01 — Folder-Count Consistency

- **Severity:** BLOCKER
- **Source:** `references/scaffolding-hygiene.md` §5
- **Type:** NEW
- **What:** Two counts, both of which must hold. (a) Sprint Plan **files** on disk MUST equal Master Plan Sprint Overview rows. (b) Physical `Sprint-XX-*/Session-YY-*/` folders MUST equal the sum of Sessions-table row counts across all Sprint Plans. A plan that declares 6 sprints and authored 1 fails (a) even when every folder it did author is internally consistent.
- **Detection:** Glob `**/Sprint-*/*-Sprint-Plan.md` and count Master Plan Sprint Overview rows. Count session folders by the Orchestration file each one holds, with Glob `**/Sprint-*/Session-*/*-Orchestration.md`, and sum the rows of every Sprint Plan's Sessions table. `Glob` lists files only, so a bare folder pattern such as `Sprint-*/Session-*/` returns nothing even when every folder exists. Lead each pattern with `**/` (references/native-tool-use.md § Glob Pattern Anchoring). **Subtract any sprint or session declared under the Master Plan's `## Deferred Authoring` section before comparing** — a declared deferral is legitimate and passes; an undeclared shortfall fails. Read that set from the section's **first column only**: the "Unblocked when" cell routinely names another sprint, and scanning the whole section over-counts the deferred set and can subtract away a sprint nobody declared, masking the very shortfall this check exists to catch. Either mismatch → BLOCKER, and name the specific missing sprints or sessions.
- **Finding template:**
```
[BLOCKER] Plan-completeness shortfall
File: {Plan root path} | Location: Sprint Overview / Sessions tables vs disk
Issue: Master Plan declares {N_declared_sprints} sprints and {N_declared_sessions} sessions;
       disk has {N_disk_sprints} Sprint Plans and {N_disk_sessions} session folders;
       {N_deferred} declared deferred. Missing and undeclared: {names}
Fix: Author the missing sprints/sessions, or declare them under `## Deferred Authoring`
     with a trigger apiece, per handlers/plan-Part-3-VerifyConfirmAndReview.md Deferred Authoring | Confidence: HIGH
```

### Check S02 — Per-Session Outputs/ with .gitkeep

- **Severity:** BLOCKER
- **Source:** `references/scaffolding-hygiene.md` §5
- **Type:** NEW
- **What:** Every session folder MUST contain `Outputs/.gitkeep`.
- **Detection:** Glob `**/Sprint-*/Session-*/Outputs/.gitkeep` with `path` at the plan root; compare count to session count. Mismatch → BLOCKER. Lead the pattern with `**/`: with an in-project `path`, a folder-led pattern such as `Sprint-*/Session-*/Outputs/.gitkeep` matches nothing, and every session reads as missing (references/native-tool-use.md § Glob Pattern Anchoring).
- **Finding template:**
```
[BLOCKER] Session Outputs/.gitkeep missing
File: {session folder path} | Location: Outputs/ directory
Issue: Outputs/.gitkeep absent
Fix: Create Outputs/.gitkeep per references/scaffolding-hygiene.md §5 | Confidence: HIGH
```

### Check S03 — Sequential-Sprint Prerequisite Declaration

- **Severity:** ERROR
- **Source:** `references/scaffolding-hygiene.md` §6
- **Type:** NEW
- **What:** The first-session Orchestration of each sprint with a number > 01 MUST carry an explicit `**Prerequisite:**` line at the top. The line names a completed session whose result this session uses, or it reads `None`. `None` is correct only when no task of that session has a `cross-sprint:` or `cross-session:` entry in its `**Depends On:**` header. `references/scaffolding-hygiene.md` §6 binds the Orchestration, because that is the file the executor opens; a Sprint Plan `## Prerequisites` bullet is not what §6 requires and does not satisfy this check on its own.
- **Detection:** Take each first-session Orchestration `{Abbrev}-S{NN}-01-Orchestration.md` where NN > 01, and apply these steps in order:
  1. `Grep` the Orchestration for `^(> )?\*\*Prerequisite:\*\* *[Nn]one\b`. On a hit, `Grep` the task files of that session folder for `^\*\*Depends On:\*\*[^<]*cross-(sprint|session):`, which stops at an HTML comment. No task file hits → the line passes. A task file hits → ERROR, because the line hides a result that the session uses.
  2. With no hit in step 1, `Grep` the Orchestration for `^(> )?\*\*Prerequisite:\*\*.*(COMPLETE|-S[0-9]+-[0-9]+|[Ss](print|ession)s?[ -][0-9])`. A hit passes. The plain forms are the `references/scaffolding-hygiene.md` §6 form `**Prerequisite:** Sprint-{NN-1} COMPLETE (…)` and a session-ID form `**Prerequisite:** {Abbrev}-S{XX}-{YY} COMPLETE (…)`, also with several names joined by commas and without the word COMPLETE. A line in another form, such as a quoted line or a note after a dash, still declares the need, so it passes too. `scripts/plan_dependencies.py` cannot read it, and the session then waits for every earlier session.
  3. With no hit in step 1 or step 2 → ERROR.

  Do NOT run these `Grep` calls over the Sprint Plan: a plan whose Sprint Plan reads `- Sprint-{NN-1} COMPLETE: …` while its Orchestration carries the line is compliant, and a plan whose Sprint Plan carries it but whose Orchestration does not is the defect that `references/scaffolding-hygiene.md` §6 describes.
- **Finding template:**
```
[ERROR] Sequential-sprint prerequisite declaration missing or contradicted
File: {Orchestration path} | Location: header, above Session Objective
Issue: Sprint {NN} > 01 Orchestration {has no "**Prerequisite:** … COMPLETE" line and does not read None | reads None while {task file} depends on {entry}}
Fix: Write one line `**Prerequisite:** {Abbrev}-S{XX}-{YY} COMPLETE ({what must exist})` at the top of the Orchestration, with the names of all sessions whose results this session uses joined by commas, or `**Prerequisite:** None` when it uses none, per references/scaffolding-hygiene.md §6 | Confidence: HIGH
```

### Check S04 — Master Plan Sole READY_TO_EXECUTE Status

- **Severity:** WARNING
- **Source:** Extension of `references/scaffolding-hygiene.md` §4
- **Type:** EXTEND
- **What:** At scaffolding time, ONLY Master Plan has `Status: READY_TO_EXECUTE`. All Sprint Plans have `Status: PLANNED`. (Current rule already partial in structural-reviewer; extends coverage.)
- **Detection:** Glob all Sprint Plans; grep `Status: READY_TO_EXECUTE`. Any Sprint Plan with this status at scaffolding time → WARNING.
- **Finding template:**
```
[WARNING] Sprint Plan has READY_TO_EXECUTE at scaffolding time
File: {Sprint Plan path}
Issue: Only Master Plan should have READY_TO_EXECUTE at scaffolding time
Fix: Set Sprint Plan Status: PLANNED per references/scaffolding-hygiene.md §4 | Confidence: HIGH
```

### Check S05 — Declared-Parallel Sprint Pair With Intersecting Write-Sets

- **Severity:** BLOCKER
- **Source:** `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §16
- **Type:** NEW
- **What:** A file listed under two sprints that the Master Plan's `## Execution Ordering` section declares `∥` is a contradiction between the ordering statement and the plan's own write-set declarations. Also BLOCKER: a `∥` pair with no `### Computed Write-Set Intersection` row at all, and a sprint named in a `∥` pair with no `## Write-Set` section in its own Sprint Plan.
- **Detection:** Locate the Master Plan's `## Execution Ordering` section; extract every `∥` pair from the declared-ordering line. For each pair: (1) assert a matching row exists in the `### Computed Write-Set Intersection` table with a shown result; (2) read each named sprint's `## Write-Set` table, its `Path` cells only (in the Master Plan's `### Write-Sets` table, the `Write-set` cells only); (3) skip each cell that names no path (empty, a dash, `n/a`, or `none` with or without a remark), then compute the set intersection of the two path lists; (4) any shared path whose Verdict cell does not read as non-disjoint-and-dispositioned (serialized, or qualified per-file with an explicit task-level ordering edge) → BLOCKER. A sprint named in a `∥` pair with no `## Write-Set` section → BLOCKER.
- **Finding template:**
```
[BLOCKER] Declared-parallel sprints share a write-set path
File: {Master Plan path} | Location: Execution Ordering vs {Sprint Plan} Write-Set
Issue: `{path}` appears under both {S0A} and {S0B}, declared `∥`, with no disjoint/dispositioned Verdict
Fix: Serialize the pair or qualify per-file per references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md §16 | Confidence: HIGH
```
