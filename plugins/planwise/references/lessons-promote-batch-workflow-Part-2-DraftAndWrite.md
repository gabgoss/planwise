---
description: Four-phase batch promotion workflow (Part 2 — Draft BBs, write files, BB structure, self-containment, decomposition, constraints). Part 2 of 2, holding §5–§11. Part 1 of 2 is lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md. Loaded by /planwise lessons promote-batch.
consult-when: Running `/planwise lessons promote-batch` Phases 3-4 — drafting BBs, writing files, self-containment grep
---

# Lessons Promote-Batch Workflow — Part 2 (Draft and Write)

This part covers **Phases 3-4** of the batch-promotion workflow, the BB Structure Specification, the binding self-containment grep check, the decomposition mechanics, the constraint set, and example invocations. For Phases 1-2 (resolve scope and group lessons), see [Part-1](lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md).

---

## Table of Contents

- [5. Phase 3 — Draft Each BB](#5-phase-3--draft-each-bb)
- [6. Phase 4 — Write BB Files and Update the Backlog Index](#6-phase-4--write-bb-files-and-update-the-backlog-index)
- [7. BB Structure Specification](#7-bb-structure-specification)
- [8. Self-Containment Verification](#8-self-containment-verification)
- [9. Decomposition Mechanics](#9-decomposition-mechanics)
- [10. Constraints](#10-constraints)
- [11. Example Invocations](#11-example-invocations)

---

## 5. Phase 3 — Draft Each BB

### 5.1 Lesson bodies are already in context (from Phase 1)

Part-1 §3.4 read every in-scope lesson body in full. Do NOT re-read those files in Phase 3 — the content is already loaded. Re-reading wastes tokens and risks the file changing between Phase 1 and Phase 3 reads (the user may have edited a lesson mid-workflow-run).

If a Phase 1 read was missed (e.g., a lesson surfaced via decomposition only after grouping), do that read now — but treat it as an exception, not the routine path.

### 5.1a The delegated path (drafting dispatched to an authoring agent)

The prohibition above governs **this session** re-reading bodies it already holds. It does not govern a spawned agent, which inherits no conversation and therefore holds nothing. Read the rule by its two stated reasons — duplicated tokens, and a file changing mid-run — and the delegated path satisfies both better than the inline one:

| Reason §5.1 exists | Inline path | Delegated path |
|---|---|---|
| Re-reading wastes tokens | Bodies sit in this session's context from Phase 1 through Phase 4 | Bodies are read **once, in the agent's context**, and never enter this session's at drafting time |
| The file may change mid-run | Undetected — the Phase 1 reading is simply trusted | Detected — the agent returns a pin per file, and this session compares |

> [!constraint] Delegate by path, and compare the pins
> WRONG — pass lesson **bodies** into the spawn prompt to avoid an agent-side read. This duplicates every body into the dispatch, which is the token cost §5.1 exists to prevent, and caps the batch at whatever fits one prompt.
>
> WRONG — dispatch, and accept the drafted item without comparing what the agent read against what Phase 1 read. This inherits §5.1's mid-run-edit risk and drops the only mechanism that would catch it.
>
> CORRECT — dispatch **once per bucket**, passing lesson file **paths**; require the preflight, the creation process's first agent, to return `SOURCE_PINS` (path, line count, first and last line per file read); compare each pin against this session's Phase 1 reading before accepting the draft. A divergence means the file changed mid-run — re-read it and re-draft that item rather than shipping a draft built on a stale or moved body.

Part-1 §3.4's full-body read is **unchanged and still BINDING** — grouping genuinely needs it, and it precedes any dispatch. What changes is only that Phase 3's drafting may happen in a spawned context instead of this one.

Dispatch the backlog creation process ([`backlog-creation-process.md`](backlog-creation-process.md) §3) once per bucket: [`../agents/backlog-preflight.md`](../agents/backlog-preflight.md) over the bucket's lesson paths, [`../agents/backlog-planner.md`](../agents/backlog-planner.md) for the one item the bucket becomes, and [`../agents/backlog-author.md`](../agents/backlog-author.md) once per batch of at most 8 items. A set over 8 runs as several dispatches of at most 8, per [`backlog-creation-process.md`](backlog-creation-process.md) § 7 Constraints. Before each author dispatch, run the gate check of [`backlog-creation-process.md`](backlog-creation-process.md) § 8 on each design. After the author dispatch, or once after the last one of a set over 8, run the post-author index check, `generate_backlog_index.py --config {planwise_root}/config.yaml --check`, then `--write` on exit 1. Dispatch foreground-only — a background subagent's permission prompt waits for an answer, and in an unattended session nobody answers it. Under `--dry-run`, skip the dispatch entirely; do not dispatch with a no-write flag. Each bucket's candidate block carries the line `abbrev: DOC`, the fixed domain of §6.2, so the author files that abbreviation.

Lesson capture (§6.5) is **not** delegated: the status flip, the archive move, and the lessons-index update stay with this session, and the agent never touches a lesson file.

### 5.2 The self-containment principle (BINDING)

**Canonical reference:** [artifact-self-containment.md](artifact-self-containment.md) is the canonical doc for the self-containment rule. It states the asymmetry between content-bearing artifacts (rules, agents, handlers, CLAUDE.md callouts) and bookkeeping artifacts (indexes, promotion logs, BB Notes), and defines the mechanical grep gate. The examples below specialise that rule for the promote-batch workflow context.

> [!constraint] Promoted Artefacts Are Self-Contained
> WRONG — rule body cites the lesson it came from, leaving the lesson as a load-bearing reference:
> ```markdown
> ## §1. Schema Pin requirement
> Per LL-X, every task file must include a Schema Pin (see LL-X for the
> WRONG/CORRECT examples and the construction recipe).
> ```
> CORRECT — rule body inlines every WRONG/CORRECT example, recipe, and command from the source lessons. The lesson file becomes archival and is NOT cited:
> ```markdown
> ## §1. Schema Pin requirement
> Every task file whose Required Context references a DB table MUST include
> a Schema Pin section.
> WRONG: the brief asserts column shapes from the author's mental model.
>     {full WRONG SQL example inlined verbatim from the lesson body}
> CORRECT: the brief includes a Schema Pin section quoting actual columns.
>     {full CORRECT example inlined verbatim from the lesson body}
> ```

This applies in both directions:

1. **Rules never contain `see LL-XXX` references.** If LL-X's content is needed, it is inlined verbatim in the rule body (or a paraphrase that preserves all WRONG/CORRECT examples and verification commands). If not, the rule does NOT mention LL-X at all.
2. **CLAUDE.md callouts describe the trigger and consequence in plain language.** They point at rules, not lessons. They never reason like *"Reason: LL-X (timezone-mismatch...)"* — they state the reason directly.

> [!constraint] Out-of-Scope Lessons Are Not Cited
> WRONG — BB's rule design includes a "§N. Cross-references" section listing related lessons that were not promoted:
> ```markdown
> ## §5. Cross-references
> Related lessons: LL-X (field-name audit), LL-Y (orchestrator verify).
> ```
> CORRECT — out-of-scope lessons are mentioned ONLY in the BB's "Notes" section as a planning artefact (the BB itself, not the rule). The rule body does not include any cross-reference section pointing at lessons:
> ```markdown
> ## Notes (in the BB file)
> - **Out of scope (intentionally NOT promoted in this BB):** LL-X, LL-Y.
>   They share themes with this rule but describe a different layer; they
>   remain as standalone documented lessons. The rule does NOT cite them.
> ```

### 5.3 Decide rule scope (`paths:` field)

Per [rule-authoring.md](rule-authoring.md):

| Lesson domain | Suggested `paths:` |
|---------------|--------------------|
| Database / SQL / pyodbc | `src/pipeline/**, src/db/**, notebooks/**` |
| Python type-checking, doctest, scipy in `src/` | `src/**, tests/**` |
| Notebook execution ergonomics | `notebooks/**` |
| Planwise plan-authoring discipline | `{planwise_root}/Plans/**, {planwise_root}/Backlog/**` |

Use comma-separated multi-path format; never YAML arrays with 2+ items (per `rule-authoring.md` §1 — broken parser).

### 5.4 Draft the BB deliverables

Each BB has between 2 and 5 deliverables, in this order:

1. **Rule deliverable(s)** — one per target rule. Outline the §-sections, name each promoted lesson whose content is being inlined, state explicitly *"the rule does NOT cite LL-X"*.
2. **Check, code-fix and settings deliverable(s)** — one per named check, one per fixed file with its regression test, or one per settings edit. Part 1's Check deliverables subsection defines the must-fail control.
3. **CLAUDE.md update deliverable** — list each `> [!binding]` callout to add or replace, with the exact text of the callout (rule-pointer language, no lesson references). Include the new row(s) for the "Skills, Rules, and LSPs" Rules table.
4. **Lesson status flip deliverable** — the immediate capture-time flip is `documented → promoted` (done in Phase 4, §6.5, not deferred). The deliverable's table maps each in-scope lesson to its **eventual** landing status (`rule` | `applied`) and `applied-as` path — what curate flips it to once the owning item ships. Note the Rule Promotion Log row count for that eventual landing (curate writes the rows then, not at capture).
5. **Acceptance Criteria** — must include a self-containment grep check (see §8).

### 5.5 Write the Notes section last

The Notes section is the only place where lessons NOT promoted **by THIS specific BB** are mentioned. Two valid framings:

**(a) Lesson decomposed across BBs** — the lesson is fully accounted for, but other fragments live in sibling BBs:

```markdown
- **Decomposed across BBs:** LL-X fragments split across this BB ({fragment-1 description}) + BB-{P} ({fragment-2 description}) + BB-{Q} ({fragment-3 description}). At capture LL-X archives as `promoted` (all fragments are owned); its status flips to `rule` only when ALL three BBs ship.
```

**(b) Lesson owned by another active BB** — already excluded in Part-1 §3.2 step 5; mention only for traceability:

```markdown
- **Owned by other active BB (excluded from this batch run):** LL-X, LL-Y → BB-{Z} (IN_PROGRESS).
```

> [!constraint] No "Stays Documented" Without an Owner
> WRONG — Notes section says: *"LL-X stays documented; shares theme but describes a different layer."* This is the limbo failure mode (Part-1 §4.2).
> CORRECT — every in-scope `documented` lesson has either landed in this BB's deliverables, decomposed across sibling BBs (framing a), or been excluded as owned-by-other-BB (framing b). If a lesson survives Part-1 §3.2 and is not in any deliverable, the BB is incomplete — find its destination per Part-1 §4.2 before writing the file.

The Notes section also records a rule adjacency that Part-1 §4.5 found:

**(c) Rule adjacent to a claimed rule** — the claimed-path check found a rule that another backlog item has claimed and not yet authored. Framings (a) and (b) concern lessons, and (c) concerns rules. Use one of the two bullet shapes below:

```markdown
- **Adjacent to a claimed rule:** this BB's `.claude/rules/{path}.md` sits beside `.claude/rules/{other}.md`, claimed by BB-{Z} ({status}). {Why they stay separate.} Link owed at landing: {cross-reference}.
- **Extends a claimed rule:** BB-{Z} ({status}) creates `.claude/rules/{path}.md`. This BB's rule deliverable extends it and lands after BB-{Z}.
```

---

## 6. Phase 4 — Write BB Files, Then Regenerate the Index Once

### 6.1 The BB number comes from `--create`

`--create --id next` allocates each BB's id under a lock, so this phase computes no id.

### 6.2 Write each BB file

Path: `{backlog_dir}/BB-NNN-{SB}-DOC-PromoteLessons{BucketSlug}.md`

| Component | Source | Example |
|-----------|--------|---------|
| `NNN` | Literal token that `update_backlog.py` replaces with the allocated id (§6.1) | `001` |
| `{SB}` | 2-digit sub-backlog number, always `01`. `--create --id next` gives each file its own id, so a BB over the read-gate token budget becomes several BBs | `01` |
| `DOC` | Fixed domain abbreviation for promotion BBs (matches `config.yaml: abbreviations.DOC`) | `DOC` |
| `{BucketSlug}` | PascalCase of the bucket's `slug` field from `config.yaml: categorization.buckets[].slug` (e.g., `database` → `Database`, `task-files` → `TaskFiles`) | `Database` |

File each BB through the guarded writer:

```bash
python {plugin_root}/scripts/update_backlog.py --config {planwise_root}/config.yaml --create --id next --feature "{one-line title, 120 characters or fewer}" --priority "{High|Medium|Low}" --abbrev DOC --files "BB-NNN-{SB}-DOC-PromoteLessons{BucketSlug}.md"
```

`NNN` is the one literal token in this command. Type `NNN` as written, with no braces and no number. `update_backlog.py` replaces it with the allocated id. Read the new id from the `Created backlog item {id}` line, and use it for the item's file name in the `Edit` that follows.

`--create` writes only the item file. It appends no index row and does not regenerate the index. It rejects a `--feature` longer than 120 characters, writes nothing, and names the actual length and the cap — it never truncates. Shorten the title and move the overflow into the item body's `## Problem` section (§7). Never drop that detail. Then use `Edit` to fill the body with the §7 structure specification.

Use the structure specification in §7. Keep each file under 22,000 measured tokens (per the project file-size rule; verify with `measure_files.py`).

### 6.3 Regenerate the index once, after the last BB is filed

```bash
python {plugin_root}/scripts/generate_backlog_index.py --config {planwise_root}/config.yaml --write
```

The generator rebuilds the whole index from every item file's frontmatter and computes each Score cell itself. There is no separate re-score step, and nothing hand-writes a row. Run this once after the last BB in the batch, not per item.

### 6.4 Report summary to chat

Emit a markdown summary with three sections:

```markdown
## BBs drafted

| BB | Title | Lessons archived as promoted | Out-of-scope lessons (stay documented) |
|----|-------|------------------------------|-----------------------------------------|
| BB-{NNN} | ... | LL-X, LL-Y, LL-Z | LL-W |

## Files written

- `{backlog_dir}/BB-{NNN}-{SB}-DOC-PromoteLessons{BucketSlug}.md` ({L} lines)
- `{backlog_dir}/{backlog_index}` (regenerated by `generate_backlog_index.py --write`)
- `{lessons_dir}/Archive/` ({N} lessons flipped to `promoted` via `flip_lesson_status.py` and `git mv`d from `{lessons_dir}/`)
- `{lessons_dir}/{lessons_index}` (regenerated by `generate_lessons_index.py --write` once, after the {N} archived lessons' frontmatter flips)

## Anomalies

- {Lessons skipped because already promoted}
- {Lessons missing from categorisation file (if any)}
```

### 6.5 Capture the in-scope lessons (archive-on-capture)

Every in-scope lesson is now fully captured into a drafted backlog item, so it is captured immediately: it flips to `promoted` and moves to the archive. This is the **archive-on-capture** step — completeness of capture IS the gate; there is no per-file prompt.

For each in-scope lesson that landed in a BB deliverable:

1. **Flip the frontmatter.** Set `status: promoted` and populate `promoted-to:` with the owning backlog item id(s) — e.g. `promoted-to: BB-{NNN}`, listing every owner when the lesson decomposed across several BBs. Set `origin:` and `enforced-by:` from the Phase 2 answers when the lesson lacks either, with the `enforced-by:` value double-quoted.
2. **Move the file to the archive.** `git mv {lessons_dir}/LL-{NNN}-*.md {lessons_dir}/Archive/`. A fully-captured lesson belongs in `Archive/` (archived ≠ landed). A `Scripts/LL-{NNN}/` folder stays where it is; its paths are relative to `{lessons_dir}`.
3. **Flip the frontmatter.** Flip each lesson's own `status:` to `promoted` with the flip script, never by hand at batch scale: `python {plugin_root}/scripts/flip_lesson_status.py --config {config_path} {map_file} [--dry-run]`, where `{map_file}` lists one `LL-{NNN}: promoted` line per captured lesson. The script resolves each id straight to its own lesson file — it no longer opens the index at all — and refuses downgrades from landed statuses, skips rows already at target, and reports unmatched or ambiguous ids and unparseable rows with a non-zero exit — investigate before trusting the run.
4. **Regenerate the index once.** `python {plugin_root}/scripts/generate_lessons_index.py --config {config_path} --write` — run once for the whole batch, after every lesson in it has been `git mv`d (step 2) and flipped (step 3), not per lesson. The generator derives the File cell from wherever each file sits, so no manual link repoint is needed and there is no header to bump by hand.

**Do NOT write the Rule Promotion Log.** The Promotion Log records a *landing* event — the owning item shipped and its artifact now exists — but at capture the item has only been drafted. Those rows are written later by `/planwise lessons curate --phase=promote` (§4.3 there) with `promotion_log.py`, into whichever log file the lesson's id resolves to per [`references/lessons-schema.md` § Promotion-Log Contract](lessons-schema.md#promotion-log-contract), when the owning item lands and the status flips `promoted → rule|applied`.

Under `--dry-run`, skip this entire step: report the planned flips and archive moves without touching any lesson file, frontmatter, or index row — the flip script is not invoked (or, if a preview is wanted, invoked with its own `--dry-run` flag) under this mode.

---

## 7. BB Structure Specification

> [!taskspec] Promotion BB Structure
> Every promotion BB MUST follow this structure. Frontmatter follows [templates/backlog-item.md](../templates/backlog-item.md); body sections are binding and replace the default `Summary / Problem / Proposed Solution / Acceptance Criteria / Related` body template.
>
> ```markdown
> ---
> id: {NNN}
> title: "{One-line summary including which LL IDs are promoted, 120 characters or fewer}"
> priority: {High|Medium|Low}
> status: NOT_STARTED
> abbrev: DOC
> created: {YYYY-MM-DD}
> blocks: []
> ---
>
> # BB-{NNN}-DOC: {Title}
>
> **Priority:** {High|Medium|Low}
> **Domain:** DOC
> **Source:** /planwise lessons promote-batch — Bucket {X} ({BucketName})
>
> ---
>
> ## Problem
>
> {Why these lessons need promoting; recurrence count, evidence, blast radius. 1-3 paragraphs.}
>
> ## Evidence
>
> | Lesson | Status today | Origin | Enforced by | Recurrences | Already-applied artefact (if any) | Fragment scope |
> |--------|--------------|--------|-------------|-------------|------------------------------------|----------------|
> | LL-X | promoted | own-rules | test: `tests/{file}.py::{test}` | 3 | - | full lesson |
> | LL-Y | promoted | model-call | none: {one-line reason} | 2 | - | covers (a) only — (b) in BB-{P} |
>
> ## Proposal
>
> ### Deliverable 1 — Rule: {name} (LL-X + LL-Y content fully inlined)
>
> File: `.claude/rules/{path}.md` ({new} | {extend existing})
> Scope: `paths: {comma-separated paths}`
>
> The rule is self-contained. The rule does NOT cite LL-X or LL-Y.
>
> Content outline:
> 1. **§1. ...** — `> [!constraint]` with WRONG (...) vs CORRECT (...). Includes the full WRONG/CORRECT examples currently in LL-X's body.
> 2. ...
>
> ### Deliverable 2 — {check | code fix | applied-to-settings} (if any)
>
> {the check's kind and path, or the file to fix and its regression test; the must-fail control: the command, its result on the lesson's failing example and its result on the corrected example; content fully self-contained, no LL refs}
>
> ### Deliverable 3 — CLAUDE.md updates (rule-pointer only, no LL references)
>
> {exact `> [!binding]` callouts to add — content describes the WHEN-trigger and consequence in plain language; no lesson IDs cited}
>
> ### Deliverable 4 — Lesson status flips + Rule Promotion Log
>
> This table lists each lesson's **eventual** landing status — what it becomes when this item ships. At capture the lesson flips to `promoted` (the immediate status); the flip to `rule`/`applied` below happens later, at landing.
>
> | Lesson | Eventual status (at landing) | applied-as |
> |--------|------------------------------|------------|
> | LL-X | rule | `.claude/rules/{path}.md` §1 |
> | LL-Y | rule | `.claude/rules/{path}.md` §2 |
>
> Capture (this workflow, §6.5) flips each lesson `documented → promoted`, writes `promoted-to:`, and `git mv`s it to `Archive/` — but writes **no** Rule Promotion Log rows yet (the log records landing events). After the owning item lands, `/planwise lessons curate --phase=promote` verifies each `applied-as` path, flips `promoted → rule|applied` in the lesson's own frontmatter, regenerates the index, and appends the {N} Rule Promotion Log rows to whichever log file each lesson's id resolves to (per [`references/lessons-schema.md` § Promotion-Log Contract](lessons-schema.md#promotion-log-contract)).
>
> ## Acceptance Criteria
>
> - [ ] `{file}` exists with frontmatter `paths: {scope}` and §1-§N from Deliverable 1, all content self-contained
> - [ ] CLAUDE.md updated per Deliverable 3
> - [ ] {N} lesson frontmatters updated; {N} rows added to Rule Promotion Log
> - [ ] Each named check fails on its lesson's failing example and passes on the corrected one, and both runs are recorded
> - [ ] `grep -rnE '(LL-[0-9]{3}|BB-[0-9]{3})' .claude/rules/{path}.md .claude/agents/{paths-touched} .claude/skills/{paths-touched} .claude/commands/{paths-touched} CLAUDE.md` returns zero matches (artifact self-containment check — see `references/artifact-self-containment.md` §4)
> - [ ] `/planwise lessons curate` reports no anomalies after the run
>
> ## Notes
>
> - {execution order hints}
> - **Out of scope (intentionally NOT promoted in this BB):** {LL IDs with one-line reason each}. They remain as standalone documented lessons. They are NOT cited from any rule produced by this BB.
> ```

**Title cap:** `title` MUST be **120 characters or fewer**. `update_backlog.py --create` rejects a longer value, writes nothing, and names the actual length and the cap. Shorten the one-line summary to fit, and move any detail it carried into the `## Problem` section instead. Never drop that detail.

**Why this body replaces the default template:** Promotion BBs are descriptions of rule-authoring work, not generic feature work. The default `Summary / Problem / Proposed Solution / Acceptance Criteria / Related` body in `templates/backlog-item.md` is generic and lacks the Deliverables structure needed to encode the self-containment principle. The deliverable-based body above is the binding shape for promotion BBs and overrides the default template body. Frontmatter remains identical to other BBs so `score_backlog.py`, `parse_backlog.py`, and `update_backlog.py` continue to work unchanged.

---

## 8. Self-Containment Verification

**Canonical reference:** [artifact-self-containment.md §4 Mechanical Verification](artifact-self-containment.md#4-mechanical-verification) defines the canonical grep — it covers BOTH `LL-NNN` and `BB-NNN` patterns and scans rules, agents, skills, handlers/commands, AND `CLAUDE.md`. Every BB drafted by this workflow MUST include that grep as an Acceptance Criterion. The minimal acceptance row to insert into a BB drafted by this workflow:

> [!verify] Self-Containment Grep (BB Acceptance Row)
> ```bash
> # Bash / POSIX — replace {paths-touched} with the files this BB writes:
> grep -rnE '(LL-[0-9]{3}|BB-[0-9]{3})' \
>   .claude/rules/{paths-touched} \
>   .claude/agents/{paths-touched} \
>   .claude/skills/{paths-touched} \
>   .claude/commands/{paths-touched} \
>   CLAUDE.md
> # MUST return zero matches.
> ```
>
> ```powershell
> # PowerShell (Windows shells):
> Get-ChildItem -Path .claude/rules, .claude/agents, .claude/skills, .claude/commands, CLAUDE.md `
>   -Recurse -Include *.md `
>   | Select-String -Pattern '(LL-\d{3}|BB-\d{3})'
> # MUST return zero matches.
> ```

If grep returns matches, the BB executor MUST inline the cited content into the rule body or remove the reference. The check is binary — any `LL-NNN` or `BB-NNN` reference in any content-bearing artifact is a fail.

This check is what prevents the BB from drifting back into "see LL-XXX" or "per BB-XXX" cross-references during implementation. Do not omit it. See [artifact-self-containment.md §4.1](artifact-self-containment.md#41-what-the-grep-deliberately-does-not-cover) for the exempt zones (lessons/backlog dirs, README changelog, plugin-internal design labels) and [§7 Exemptions](artifact-self-containment.md#7-exemptions) for handling the rare legitimate sample/placeholder patterns.

---

## 9. Decomposition Mechanics

A single lesson MAY span multiple BBs when its body covers content for distinct rules (see Part-1 §4.4 for the decomposition trigger). This section specifies the mechanics: how each fragment is tracked, how `applied-as` accumulates, and when the lesson's lifecycle state flips.

### 9.1 Mechanics table

| Mechanic | Rule |
|----------|------|
| **Each BB cites LL-X in its Evidence row** | Add a *Fragment scope* column noting "covers (a) only", "covers (b)+(c)", etc. |
| **Lesson archives as `promoted` once every fragment is OWNED** | When each fragment is owned by a drafted backlog item, the lesson flips `documented → promoted` and archives at capture (archive-on-capture, §6.5) — regardless of how many BBs its fragments span. It does not linger in `documented`; a fully-owned lesson rests at `promoted` until its fragments land. |
| **`applied-as` accumulates as fragments land (a post-`promoted`, curate-driven mechanism)** | After the lesson rests at `promoted`, each fragment that ships adds its artifact path to `applied-as` (curate writes this at landing). Example: `applied-as: '.claude/rules/X.md §1, .claude/rules/Y.md §2, PENDING:BB-{NNN}'` while the third fragment is still owned-but-unshipped. Drop each `PENDING:` marker once its fragment lands. |
| **Promotion Log tracks each fragment** | One Rule Promotion Log row per fragment per BB, written by curate into whichever log file the lesson's id resolves to (per [`references/lessons-schema.md` § Promotion-Log Contract](lessons-schema.md#promotion-log-contract)) when that fragment lands (never at capture). The same LL-X appears in N rows when it decomposes across N BBs. |
| **Status flips `promoted → rule` (or `applied`) only when the last fragment lands (a post-`promoted`, curate-driven mechanism)** | The curate workflow's Phase-2 promotion check is the gate: it verifies every path in `applied-as` exists, then flips the Status column off `promoted`. A partially-landed lesson stays `promoted` (never back to `documented`) until the last fragment ships. |
| **Self-containment grep is per-BB** | Each BB's grep check (§8) covers ONLY the fragment files it produces. Cross-BB orchestration is the user's responsibility. |

### 9.2 Why `promoted` is a stable capture state

`promoted` is a **resting state**, not a transient one. It answers one durable question about a lesson: *is this lesson already owned by an actionable backlog item and merely awaiting that item to land, or is it not yet promoted?* A lesson fully captured into drafted backlog item(s) rests at `promoted` — indefinitely, if the owning item sits in the backlog for months — until that item ships. Nothing about `promoted` is mid-transition; it is the stable answer to "owned-and-awaiting-landing vs not-yet-promoted."

This is deliberately **distinct** from the transient partial-landing state an earlier version of this workflow introduced for decomposed lessons — a working state that existed only while *some* fragments had landed and others had not. That transient state was rejected: a lesson's lifecycle status must not flicker as individual fragments ship. The intra-transition bookkeeping — *which* fragments have landed while the lesson is mid-decomposition — is handled instead by the `applied-as` field accumulating real paths and `PENDING:BB-{NNN}` markers (§9.1). That accumulation is **kept**.

The two mechanisms **compose**; they are not alternatives:

- **`status: promoted`** (the resting lifecycle state) records that the lesson is fully owned and archived, awaiting landing. It does not change as fragments land — only the final landing (last fragment) flips it to `rule`/`applied`.
- **`applied-as` with `PENDING:` markers** (the bookkeeping field) records the fine-grained landing progress of each fragment *within* the `promoted → rule|applied` transition.

So a decomposed lesson can legitimately read `status: promoted` **and** `applied-as: '.claude/rules/X.md §1, PENDING:BB-{NNN}'` at once: owned and archived (resting `promoted`), with one fragment already landed and one still awaiting its BB. The lifecycle stays coarse and stable; the per-fragment detail lives in `applied-as`. Both the lesson template (`templates/lesson.md`) and the curate workflow's Phase-2 check understand this pairing.

---

## 10. Constraints

> [!constraint] Do Not Create Rule Files
> WRONG — this workflow writes `.claude/rules/{name}.md` directly.
> CORRECT — this workflow writes a BB that DESCRIBES the rule to be created. Rule creation happens at BB execution time (via `/planwise backlog`), not at BB drafting time.

> [!constraint] Modify Lesson Frontmatter at Capture
> WRONG — this workflow flips `status: documented → rule` (or `applied`) in the lesson file, claiming the artifact has landed when only a BB has been drafted.
> CORRECT — this workflow flips `status: documented → promoted` and writes `promoted-to:` at capture time (§6.5), because a fully-captured lesson is now owned by a live backlog item. It does NOT flip to `rule`/`applied` — that landing flip happens later, when the owning item ships, via `/planwise lessons curate --phase=promote` (or the single-lesson `/planwise lessons promote`). Archived ≠ landed.

> [!constraint] Do Not Run /planwise lessons promote
> WRONG — invoke `/planwise lessons promote LL-X` from inside this workflow.
> CORRECT — this workflow is the *batched, deferred* alternative. Promotions happen later when the BB is executed; the single-lesson `promote` mode is for ad-hoc work.

> [!constraint] Categorisation Must Be Up to Date
> WRONG — proceed with grouping when LL-X is in the master index but missing from `00-Categorization-By-Domain.md`.
> CORRECT — STOP and tell the user to run `/planwise lessons curate --phase=categorize` first. `handlers/lessons.md` Pre-condition **Gate 2** catches this corpus-wide, before the workflow is entered.

> [!constraint] Skip Lessons Already Owned By Any BB (Active or Archived)
> WRONG — a `documented` lesson is bundled into a new BB without checking whether an active or archived BB already cites it; result: duplicate promotion paths, conflicting rule edits, corrupted Promotion Log.
> CORRECT — Part-1 §3.2 step 5 greps `LL-{NNN}` against `{backlog_dir}/` (recursive, includes `Archive/`); exclude any hit. Active BB hits → exclude as "owned by BB-{NNN}"; archived COMPLETE BB hits → flag as `/planwise lessons curate --phase=promote` reconciliation needed.

> [!constraint] No `documented` Limbo for In-Scope Lessons
> WRONG — a lesson survives Part-1 §3.2's gate (passed all 5 checks) but ends up in a BB's *Out of scope* notes because it "lacks a clean WRONG/CORRECT pair" or "is just a platform constraint." It re-surfaces on every future `--all-documented` run.
> CORRECT — every lesson that passes Part-1 §3.2 lands in at least one BB deliverable and, once captured, rests at `promoted` (archived), not `documented`. Use the Part-1 §4.2 destination table to route advisory patterns to `> [!practice]` callouts and platform constraints to `> [!hazard]` callouts. The capture-time flip to `promoted` (§6.5) is what removes the lesson from `documented`.

> [!constraint] Archive Fully-Captured Lessons
> WRONG — this workflow leaves a fully-captured lesson in `{lessons_dir}/` and defers its archive to a later, per-file, user-approved step, even though the lesson is already owned by a drafted backlog item and has flipped to `promoted`.
> CORRECT — a lesson fully captured into backlog item(s) is `git mv`d to `{lessons_dir}/Archive/` automatically at capture (§6.5). Completeness of capture IS the gate — there is no per-file prompt. Archived ≠ landed: the move records that the lesson is owned and awaiting landing, not that its artifact has shipped; the later `promoted → rule|applied` landing flip is [lessons-curate-workflow.md](lessons-curate-workflow.md)'s Phase-2 responsibility. Skipped only under `--dry-run`.

> [!constraint] The Generator Computes Every Score Cell
> WRONG — this workflow computes the Score column manually using its own priority-to-points logic, or hand-writes a placeholder row for `score_backlog.py` to fill in later.
> CORRECT — `generate_backlog_index.py --write` (§6.3) rebuilds the whole index from item frontmatter and computes each Score cell itself. Nothing hand-writes a row or a score; `score_backlog.py` is report-only and never writes to the index.

---

## 11. Example Invocations

| User says | Workflow action |
|-----------|-----------------|
| `/planwise lessons promote-batch --category=A` | Drafts one BB per root-cause cluster among top-level bucket A's documented lessons ([Part-1 §4.1](lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md#41-default-grouping-rule)) |
| `/planwise lessons promote-batch --category=C1` | Drafts one BB per root-cause cluster among sub-bucket C1's documented lessons |
| `/planwise lessons promote-batch LL-001,LL-002,LL-003` | Drafts one BB containing exactly those three lessons (asks user how to group if they span buckets) |
| `/planwise lessons promote-batch --all-documented` | Clusters inside each top-level bucket separately and drafts one BB per cluster. Reports the total count to chat first for confirmation. |
| `/planwise lessons promote-batch --category=C3 --dry-run` | Phases 1+2 only — reports the grouping plan without writing BB files. Phase 1 full-body lesson reads still happen. |
| `/planwise lessons promote-batch` (no args) | Asks the user what scope to use via `AskUserQuestion`; does NOT assume a default |

---

*Cross-references: [Part-1](lessons-promote-batch-workflow-Part-1-ResolveAndGroup.md), [lessons-curate-workflow.md](lessons-curate-workflow.md), [rule-authoring.md](rule-authoring.md), [00-Index-LessonsLearned.md]({lessons_dir}/{lessons_index}), [00-Index-Backlog.md]({backlog_dir}/{backlog_index}), [templates/backlog-item.md](../templates/backlog-item.md).*
