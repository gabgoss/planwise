---
description: Four-phase batch promotion workflow (Part 1 — Resolve scope and group lessons). Part 1 of 2, holding §1–§4. Loaded by /planwise lessons promote-batch.
consult-when: Running `/planwise lessons promote-batch` Phases 1-2 — resolving scope, grouping lessons
---

# Lessons Promote-Batch Workflow — Part 1 (Resolve and Group)

## Purpose

Draft promotion **backlog items (BBs)** that bundle related `documented` lessons into self-contained promotion artifacts. Each BB plans the work of authoring one or more rules, checks, code fixes, or settings entries — but it does NOT create those artifacts directly. Rule creation happens later, when the BB is executed via `/planwise backlog` or by hand.

This part covers **Phases 1-2** (resolve scope and group lessons). Phases 3-4 (draft and write BB files), the BB structure specification, self-containment verification, decomposition mechanics, constraints, and examples live in [lessons-promote-batch-workflow-Part-2-DraftAndWrite.md](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md).

---

## Skill Scope vs `/planwise lessons promote`

> [!practice] When to Use Which Mode
> | Workflow | When to use |
> |----------|-------------|
> | `/planwise lessons promote LL-NNN` | Promote ONE lesson to ONE artifact, immediate execution. Generates the rule/skill/hook/agent inline, archives the lesson, writes the Rule Promotion Log row in one pass. |
> | `/planwise lessons promote-batch` | Plan promotion of MULTIPLE lessons grouped by domain bucket. Drafts BB files that describe the rule(s) to be created, the inlined content, scope, CLAUDE.md callouts, and acceptance criteria. Execution is deferred. |
>
> The two are not duplicates. Use the single-lesson `promote` for ad-hoc work; use `promote-batch` when consolidating a category, designing batched rules, or producing reviewable plans.

---

## Table of Contents

- [1. Inputs and Outputs](#1-inputs-and-outputs)
- [2. Workflow Overview](#2-workflow-overview)
- [3. Phase 1 — Resolve Scope](#3-phase-1--resolve-scope)
- [4. Phase 2 — Group Lessons into BBs](#4-phase-2--group-lessons-into-bbs)

For Phase 3-4, BB structure spec, self-containment grep, decomposition mechanics, constraints, and examples, see [Part-2](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md).

---

## 1. Inputs and Outputs

All paths resolve from `config.yaml` (`project.planwise_root`, `project.lessons_dir`, `project.backlog_dir`, `project.index_files.*`). The variables below denote the resolved values (commonly `planwise/LessonsLearned/` and `planwise/Backlog/`).

| File | Role | Read | Write |
|------|------|------|-------|
| `{lessons_dir}/00-Categorization-By-Domain.md` | Source of truth for which lesson belongs to which bucket | Yes | No (this workflow does not modify categorisation) |
| `{lessons_dir}/{lessons_index}` | Generated index; lesson statuses; cross-check against categorisation | Yes — via `parse_lessons.py` output | Phase 4 — no direct write; each captured lesson flips `status: promoted` in its own frontmatter and `generate_lessons_index.py --write` regenerates the index once for the whole batch ([Part-2 §6.5](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md#65-capture-the-in-scope-lessons-archive-on-capture) steps 3-4). NOT the Rule Promotion Log — those rows record a *landing* and are written later by [lessons-curate-workflow.md](lessons-curate-workflow.md) Phase 2, into whichever log file the lesson's id resolves to |
| `{lessons_dir}/LL-{NNN}-*.md` | Lesson body — promoted content is INLINED into BB rule designs from these files. **Read in full during Phase 1** for every non-archived in-scope lesson before any grouping decision (§3.4). | Yes (in full, Phase 1) | Phase 1 — §3.2 step 5 owner-anomaly only: `status: orphaned` and the `owner-anomaly:` key, skipped under `--dry-run`. Phase 1 — §3.2 step 5 discard only: `status: discarded` and `promoted-to:`, then `git mv` to `Archive/`, skipped under `--dry-run`. Phase 4 — archive-on-capture ([Part-2 §6.5](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md#65-capture-the-in-scope-lessons-archive-on-capture)): set `origin:` and `enforced-by:` when the lesson lacks either, set `status: promoted`, populate `promoted-to:` with every owning backlog item id, then `git mv` the file to `Archive/`. Skipped entirely under `--dry-run` |
| `{lessons_dir}/Archive/LL-{NNN}-*.md` | Archived (already-promoted) lesson bodies. Skip as candidates — these are not promotion candidates. Also the **destination** of the Phase-4 capture move and of the §3.2 step 5 discard move. | No | Phase 1 — receives each lesson that §3.2 step 5 discards, skipped under `--dry-run`. Phase 4 — receives each captured lesson via `git mv` ([Part-2 §6.5](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md#65-capture-the-in-scope-lessons-archive-on-capture) step 2) |
| `{backlog_dir}/{backlog_index}` | Backlog master table; **also the BB ownership index** for cross-checking whether a lesson is already named in any active BB's title or row (§3.2 step 5). | Yes | Phase 4 — regenerated once, after the last BB is filed, via `generate_backlog_index.py --write` (§6.3) |
| `{backlog_dir}/BB-*-*.md` | Active BB files. **Grep all of them for `LL-{NNN}` mentions** to detect lessons already owned by an active BB (regardless of status: `NOT_STARTED`, `IN_PROGRESS`, `BLOCKED`). Also searched once per run for claimed `.claude/rules/` paths (§4.5). | Yes (Grep, Phase 1) | No |
| `{backlog_dir}/Archive/BB-*-*.md` | Archived (COMPLETE/CLOSED) BB files. **Also greppable** — a lesson named in an archived COMPLETE BB is already promoted; do not re-bundle. Also searched once per run for claimed `.claude/rules/` paths (§4.5). | Yes (Grep, Phase 1) | No |
| `{backlog_dir}/BB-{ID}-{SB}-DOC-PromoteLessons{BucketSlug}.md` | New BB files | No | Yes (one per planned promotion grouping) |
| `.claude/rules/**` | Existing rules — check whether a target rule exists on disk (extend rather than create); §4.5 pairs it with the claimed-path check | Yes (`Glob` + read frontmatter) | No |
| `CLAUDE.md` | Force-read binding callouts pointing to the new rules | Yes | No (BB describes the CLAUDE.md edit; the BB executor performs it) |
| `config.yaml: categorization` | Bucket schema, slug list, sub-bucket structure | Yes | No |

**Pre-condition:** `00-Categorization-By-Domain.md` must be up to date. The halt condition is specified **once**, in [`handlers/lessons.md`](../handlers/lessons.md#pre-condition-gates) § Pre-condition Gates (under Batch-Promote Mode), **Gate 2**. It is corpus-wide — any lesson in the master index but in no bucket table halts the run — and it is evaluated before this workflow is entered. Do not restate it here or anywhere below; cite it. See [lessons-curate-workflow.md](lessons-curate-workflow.md) for the upstream sync mechanism.

---

## 2. Workflow Overview

> [!protocol] Four-Phase BB Drafting
> 1. **Phase 1 — Resolve scope AND read every in-scope lesson body in full.** Parse `$ARGUMENTS`. Read the categorisation file and the master index. Validate each lesson against the five-step gate in §3.2 (file exists, NOT archived, status is `documented`, categorised, NOT cited by any BB in `{backlog_dir}/` or `{backlog_dir}/Archive/`). Then **read every surviving in-scope lesson body in full** — Context, Lesson, Applies To. Grouping cannot be decided from index summaries alone; multi-part lessons (Part-2 §9) require body content to detect decomposition opportunities.
> 2. **Phase 2 — Group lesson fragments into BBs.** Group by destination artifact using the decision tree in §4. A single lesson MAY be decomposed across multiple BBs when its body covers content for multiple distinct rules (Part-2 §9). Each group becomes one BB. Default grouping = one BB per root-cause cluster inside the scoped bucket or sub-bucket (§4.1), which collapses to one BB for the whole bucket only when that bucket yields a single cluster. **No-limbo principle (§4.2):** every in-scope `documented` lesson MUST land in at least one BB deliverable — `documented` is not a valid resting state for a lesson the workflow has accepted into scope.
> 3. **Phase 3 — Draft each BB.** Use the lesson bodies already in context from Phase 1 (no re-read). Decide each lesson fragment's promotion strategy (rule / check / code fix / applied-to-settings / CLAUDE.md addition / decomposed across N BBs), and draft deliverables — including the rule's outline with content INLINED (no `see LL-XXX` references) and a CLAUDE.md binding callout when relevant.
> 4. **Phase 4 — Write files, then capture the lessons.** Write each BB to `{backlog_dir}/BB-{ID}-{SB}-DOC-PromoteLessons{BucketSlug}.md`, then regenerate the backlog index once with `generate_backlog_index.py --write`. Then **capture every in-scope lesson** (Part-2 §6.5): flip it to `status: promoted`, populate `promoted-to:`, `git mv` it to `{lessons_dir}/Archive/`, then regenerate the lessons index once with `generate_lessons_index.py --write`. Report summary to chat. Full write scope: §1.

If the user only wants Phase 1+2 (a grouping plan without draft BBs), accept `--dry-run` and skip Phase 3+4. Phases 1-2 write nothing under `--dry-run`: §3.2 step 5 reports its owner-anomaly and discard writes instead of making them. **Phase 1 lesson-body reads still happen under `--dry-run`** — without them, the grouping plan is just an index re-shuffle and misses decomposition opportunities.

---

## 3. Phase 1 — Resolve Scope

### 3.1 Parse arguments

| Argument form | Resolves to |
|---------------|-------------|
| `--category=X` (X is a top-level `bucket.id` from `config.yaml: categorization.buckets`) | All `documented` lessons currently listed under bucket X in the categorisation file |
| `--category=Cn` (a sub-bucket id from `bucket.sub_buckets[]`) | All `documented` lessons under that specific sub-bucket. Sub-buckets are first-class scope targets — they are addressed identically to top-level buckets. |
| `LL-001,LL-002,LL-003` (comma-separated) | Exactly those lessons |
| `--all-documented` | Every `documented` lesson across all buckets — likely produces multiple BBs. `orphaned` lessons are swept first, ahead of `documented`, as re-bundle candidates (§3.2 step 3) |
| (no arguments) | Ask the user what scope to use via `AskUserQuestion`; do NOT assume `--all-documented` |

The `--dry-run` flag is orthogonal to scope — it stops execution after Phase 2 regardless of which scope argument was used.

### 3.2 Validate the scope (5-step gate)

For each resolved lesson ID, run all five checks:

1. **File exists.** Confirm `{lessons_dir}/LL-{NNN}-*.md` exists. If missing, flag as anomaly and exclude from this run.
2. **NOT archived.** Confirm the file is in `{lessons_dir}/` (active) and NOT in `{lessons_dir}/Archive/`. Archived lessons are already promoted; exclude with the note *"already in {lessons_dir}/Archive/; skipping"*.
3. **Frontmatter status check.** Read the YAML frontmatter (body load is deferred to §3.4 after this gate). If `status` is already `applied` or `rule`, exclude with the note *"already promoted to {applied-as}; skipping"*. If `status` is already `promoted`, exclude with the note *"already captured via {promoted-to}; awaiting landing; skipping"* — the lesson is fully owned by a drafted backlog item and needs no further promotion work. If `status` is `discarded`, exclude with the note *"discarded via {promoted-to}; skipping"* — its owner decided not to land it, and that decision is final. If `status` is `orphaned`, **include it in scope** — its prior owner closed without landing it, so it is a re-bundle candidate; capture (§6.5 mirrors this on the Part-2 side) flips it `orphaned → promoted` under the new owning item.
4. **Categorised under the expected bucket.** Gate 2 has already proved the lesson appears in *some* bucket table, so presence is not in question here. This step checks the lesson sits under the bucket the scope resolution expects (or its sub-bucket). A lesson filed under an unexpected bucket is an anomaly, not a halt — flag it as *"LL-NNN is categorised under {actual_bucket} but was resolved as {expected_bucket}; verify the bucketing"* and continue.
5. **NOT owned by an existing BB (fragment-aware).** Run `Grep 'LL-{NNN}' {backlog_dir}/` (recursive — covers active + Archive). If any BB cites this lesson, determine ownership at the fragment level — a lesson may have some fragments owned and others not (see §4.4 decomposition):
   - **Fully-owned** (every fragment of the lesson is cited by an active BB): exclude with the note *"already owned by BB-{NNN} ({status}); will be promoted via that BB"*.
   - **Partially-owned** (an active BB cites only some fragment(s) of the lesson; other fragment(s) are un-cited): include the lesson in scope, but restrict Phase 2 grouping to the un-owned fragment(s) — the owned fragment stays with its existing BB. Note in the scope report (§3.3): *"LL-{NNN}: fragment {X} owned by BB-{NNN} ({status}); fragment {Y} in scope"*.
   - **Archived BB whose owning item is COMPLETE** (`COMPLETE` / `CLOSED`, in `{backlog_dir}/Archive/`), with no recorded decision to discard the lesson: if the lesson's frontmatter was never flipped to `rule`/`applied`/`promoted`, this is an **owner-anomaly**. Do not merely flag it in chat: set `status: orphaned`, write the `owner-anomaly:` frontmatter key with the evidence (owner id, absence evidence, date), and surface it in the scope report (§3.3) so it sorts as actionable work rather than hiding. Under `--dry-run`, write nothing: name in the §3.3 row the `status:` value and the `owner-anomaly:` evidence this step would write.
   - **Archived BB that records the decision to discard the lesson** (in its `## Resolution`, and every other owner of the lesson is archived and records the same): the rejection was decided, so this is NOT an owner-anomaly. Discard the lesson only when these owners together cover every fragment of it, because `discarded` is final. When a fragment has no owner, do not flip the lesson: keep it in scope for the un-owned fragment(s) only. Otherwise set `status: discarded` with `flip_lesson_status.py`, from a one-line map file: `LL-{NNN}: discarded`. When the flip exits 0, set `promoted-to:` to the id of each owner, `git mv` the file to `{lessons_dir}/Archive/`, rewrite stale links to it as [lessons-curate-workflow.md](lessons-curate-workflow.md) §4.5 says, run `generate_lessons_index.py --config {config_path} --write`, and, for a lesson that carries `scripts:`, run `python "{plugin_root}/scripts/lesson_scripts.py" --config "{planwise_root}/config.yaml" --lesson LL-{NNN} --detach --discard`. When it exits non-zero, change nothing else on the lesson and report the refusal. Exclude the lesson in both cases, with the step 3 note. Ask nothing before the move: the recorded decision is its approval, as complete capture is for the Phase 4 move. Under `--dry-run`, write nothing: name in the §3.3 row the `status:` and `promoted-to:` values this step would write.

> [!gate] Categorisation Gate
> The halt condition lives in [`handlers/lessons.md`](../handlers/lessons.md#pre-condition-gates) **Gate 2** and has already run before this workflow was entered. A run cannot reach §3.2 with an uncategorised lesson anywhere in the master index. Never attempt a grouping decision on a lesson whose bucket is unknown — silent default-bucketing distorts the clustering.
>
> **Do NOT restate this gate scope-relatively.** §3.1 resolves a bucket scope to the lessons *listed under that bucket in the categorisation file*, so an uncategorised lesson sits in no bucket and is excluded from scope by construction. A scope-relative test therefore reports clean on exactly the lessons it exists to catch: the run proceeds on a silently shrunken scope instead of stopping. Narrowing scope must never route around this gate.

> [!gate] BB Ownership Gate
> A lesson cited in any active or archived BB is already accounted for. Do NOT re-bundle. The grep in step 5 is mandatory — silent re-bundling produces conflicting promotion paths and corrupts the Rule Promotion Log.

### 3.3 Report scope to chat

Run the §4.5 claimed-path enumeration once, before the table. It supplies the claimed-path line that follows the table.

Before doing any further work, emit a short table to the chat:

```markdown
**Scope resolved:** {N_in_scope} lessons in scope; {N_excluded} excluded.

| ID | Bucket | Severity | Status | Title |
|----|--------|----------|--------|-------|
| LL-... | A | HIGH | in scope | ... |
| LL-... | B | MEDIUM | excluded — owned by BB-{Y} (IN_PROGRESS) | ... |
| LL-... | C | LOW | excluded — status `promoted` (already captured via BB-{Y}); awaiting landing | ... |
| LL-... | D | MEDIUM | partial — fragment owned by BB-{Y} ({status}); remaining fragment in scope | ... |
| LL-... | E | HIGH | orphaned — owner BB-{Z} (COMPLETE) closed without landing; in scope as re-bundle candidate | ... |
| LL-... | B | LOW | excluded — discarded via BB-{Z} (COMPLETE) | ... |
```

**Claimed by a completed item, never authored:** `.claude/rules/{path}.md` -- BB-{Z} (COMPLETE). Triage only; the run continues.

List each such path once, on its own line of this form.

### 3.4 Read every in-scope lesson body in full (BINDING)

After §3.2 produces the in-scope set, **read each surviving lesson's full body** (Context, Lesson, Applies To, code examples) with the `Read` tool. This MUST happen BEFORE §4 grouping decisions. Index summaries and the categorisation table's one-line descriptions are NOT sufficient grounds for grouping or decomposition decisions.

> [!constraint] Read Lesson Bodies Before Grouping (Not After)
> WRONG — defer lesson-body reads to Phase 3 to "save tokens on lessons that get dropped." Body reads after grouping miss decomposition opportunities and produce groupings grounded in one-line index summaries.
>
> CORRECT — §3.4 reads every surviving in-scope lesson body in full BEFORE Phase 2 grouping. Bodies inform decomposition, destination assignment, and BB clustering.

Two consequences if Phase 1 grouping happens without full body reads:

| Problem | What goes wrong |
|---------|-----------------|
| Multi-part lessons missed | A lesson with content for 3 distinct rules gets force-fit into one bucket; two-thirds of its content is dropped at promotion time |
| Wrong destination | A lesson categorised under "C3 — Task-file authoring" turns out, on full-body read, to be primarily about adapter purity (a B-bucket concern); grouping it in C3 wastes the C3 BB's coherence |

Under `--dry-run`, this read still happens — the dry-run output is meaningless without it.

---

## 4. Phase 2 — Group Lessons into BBs

### 4.1 Default grouping rule

The grouping unit is the **root-cause cluster**, not the bucket. Partition each bucket's in-scope lessons into clusters that share one root cause (§4.3), then draft one BB per cluster. A bucket that yields a single cluster produces a single BB. That outcome is the degenerate case of this rule, not the standing default.

> [!decide] Grouping Strategy
> | Scope | Default grouping |
> |-------|------------------|
> | One top-level bucket (e.g., `--category=A`) | One BB per root-cause cluster inside the bucket. A bucket yielding one cluster produces one BB. |
> | One sub-bucket (e.g., `--category=C1`) | One BB per root-cause cluster inside the sub-bucket. Sub-buckets cluster more loosely, so they yield fewer clusters, never one by default. |
> | Mixed buckets (`--all-documented`) | Cluster inside each top-level bucket separately. Never merge clusters across buckets, and never bundle a database lesson with a tooling lesson into one BB. |
> | A specific list of LL IDs | If the IDs span buckets, ask the user whether to merge or split via `AskUserQuestion`. Within one bucket, cluster as above. |

**Precedence.** Where this section and §4.3 give different groupings, **§4.3 wins** — a one-BB-per-bucket grouping carries no mechanism to satisfy the file-size rule in [Part-2 §6.2](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md#62-write-each-bb-file), so at scale it produces the failure §4.4 describes.

**Sizing.** A cluster of roughly 2-5 lessons is the working band. Project each cluster's BB against the [Part-2 §6.2](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md#62-write-each-bb-file) token budget before Phase 3 begins. Split any cluster whose BB is projected to exceed that budget, along its next-strongest shared cause. Merge two clusters only when their root causes turn out to be one cause. The projection is an estimate — §6.2's measured check at write time stays the binding gate.

**Reporting.** A run that produces more than one BB for a bucket states the clustering basis in its Phase 2 chat report: one line per cluster, naming that cluster's shared root cause and its lesson count. Report the resulting BB count to the user before Phase 3 rather than letting Phase 4 reveal it.

> [!constraint] Size the Groups Before Drafting, Not After
> WRONG — a bucket holding 30 lessons across several root causes is drafted as one BB, because the bucket was treated as the grouping unit:
> ```markdown
> ## Deliverables
> 1. Rule: {name}.md — content of all 30 in-scope lessons inlined
> ```
> The receiving BB either breaches the Part-2 §6.2 budget or silently summarises most of those lessons away. That is the §4.4 failure one level up, at bucket grain rather than lesson grain.
>
> CORRECT — the same bucket is partitioned by root cause first, and each cluster becomes its own BB, sized against the budget before drafting:
> ```markdown
> Cluster 1 (4 lessons) — shared cause: {cause}  → BB 1
> Cluster 2 (3 lessons) — shared cause: {cause}  → BB 2
> Cluster 3 (5 lessons) — shared cause: {cause}  → BB 3
> ```

### 4.2 Sub-grouping inside a BB — by destination artefact

**Ask the Resolution Matrix first.** For every in-scope lesson, after its full read in §3.4, ask the Resolution Matrix and the check question. Both are defined in [lessons-schema.md](lessons-schema.md), in the sections "Resolution Matrix" and "Enforcement Answer". The answers override a stored `origin:`, `promotion-target:` or `enforced-by:` value that disagrees with the lesson body. Report each overridden value in the Phase 2 chat report. The keys are written at Phase 4 capture, and never under `--dry-run`. Write the `enforced-by:` value double-quoted (`enforced-by: "test: tests/x.py::t"`), in the lesson and in any backlog item frontmatter. A strict YAML reader drops the whole frontmatter block on an unquoted `kind: value`. This workflow never creates a feedback draft. A planwise lesson's upstream report belongs to capture.

Within one BB, lessons can target multiple deliverables. Decide each lesson's destination using:

| Lesson character | Destination artefact | BB deliverable |
|------------------|----------------------|----------------|
| Prescriptive convention with WRONG/CORRECT examples (MUST/NEVER language) | A *rule* in `.claude/rules/**` (new file or extend existing) | "Rule: {name}.md (LLs X+Y content fully inlined)" |
| Advisory pattern (SHOULD/PREFER) without enforcement teeth | A `> [!practice]` callout inside an existing rule, OR a `> [!practice]` section in a new rule | "Add `> [!practice]` to `.claude/rules/{path}.md §N` covering LL-X" |
| A defect in a file the project executes (`origin: owned-tool` or `own-code`) | A *code fix* with its regression test | "Fix {file}; regression test {test} fails before the fix and passes after" |
| A failure a hook, test, lint rule or script can detect (`enforced-by:` names a kind) | A *check* deliverable (Check deliverables, the next subsection) | "Check: {kind} at {path}; fails on LL-X's failing example" |
| Two rules that contradict, or a rule that misled (`origin: own-rules`) | An *edit* to the rule that is wrong, and never a new rule | "Edit `.claude/rules/{path}.md`: {what changes}" |
| A failure of planwise or of a tool the project does not own (`origin: planwise` or `foreign-tool`) | A hook or guard when the trigger is matchable, otherwise the `> [!hazard]` callout of the last row | "Workaround for LL-X: {hook, guard or hazard callout}" |
| Behaviour that belongs in `.claude/settings.json` or `settings.local.json` | An *applied-to-settings* edit | "LL-X applied via {settings file} (already in place — bookkeeping flip)" |
| Project-wide invariant or Critical Rule | A `> [!binding]` callout in `CLAUDE.md` + a Critical Rule entry | "Add Critical Rule #N to CLAUDE.md citing the new rule (no LL reference)" |
| Claude Code platform constraint with no fix surface | A `> [!hazard]` callout in an existing rule (e.g., `agent-orchestration.md` Constraints section), OR a CLAUDE.md operational-guidance entry | "Document LL-X as `> [!hazard]` in `agent-orchestration.md`" |

> [!constraint] Every In-Scope Lesson Lands Somewhere
> WRONG — a lesson the workflow accepted into scope is left in `documented` status with the BB's Notes section saying "stays documented, no project-side fix":
> ```markdown
> ## Notes
> - LL-X (a Claude Code platform constraint, e.g., a tool the runtime auto-denies) stays documented:
>   Platform constraint with no project-side fix.
> ```
> This is the `documented`-as-limbo failure mode. The lesson re-surfaces in the next `/planwise lessons promote-batch --all-documented` run, and the next, indefinitely.
>
> CORRECT — even platform constraints land in a destination row of the table above. LL-X belongs as a `> [!hazard]` operational-guidance entry in `agent-orchestration.md` (a short statement of the constraint + its operational workaround). Status flips to `promoted` once captured.
>
> The only valid reason for an in-scope lesson to remain `documented` AFTER this workflow run is: another active BB in `{backlog_dir}/` already owns it (caught by §3.2 step 5; the lesson was already excluded). Anything else is the limbo failure.

**Resting state after a run.** The resting state for every lesson this workflow captures is `promoted` (archived) — not `documented`. A captured lesson is fully owned by a drafted backlog item; it is NOT yet `applied`/`rule` (that flip happens later, at landing — see [lessons-curate-workflow.md](lessons-curate-workflow.md)). Route each captured lesson by its `origin:`, `promotion-target:` and `enforced-by:` keys: the origin and a single target value route 1:1 to the matching destination row in the table above (rule / rule edit / check / code fix / applied-to-settings / CLAUDE.md / hazard callout), and an `enforced-by:` answer that names a kind adds a check deliverable; multiple target values mark the lesson a split candidate (§4.4 decomposition).

### 4.2a Check deliverables

A lesson whose `enforced-by:` answer names a kind gets a check deliverable in its backlog item. A `code` lesson gets a code-fix deliverable that names its provenance and its regression test. The provenance is the file that needs the fix.

A check deliverable names four things:

- the kind, from `lesson_check_kinds:` in `config.yaml`
- the path of the hook, test, lint configuration or script
- the lesson's failing example
- the must-fail control

**The must-fail control is binding.** Run the check against the lesson's failing example, and it must fail. Run it against the corrected example, and it must pass. Record both results in the item's acceptance criteria. A check that has never failed on the failing example proves nothing about the failure.

A rule with a named check is one lesson with two deliverables in one item. It is not a split candidate.

Before a `none:` answer is accepted, the session that groups the lessons tries to state a check in one line. The line names the input, the predicate and the lesson's failing example. A stated check replaces the `none:` answer. List each `none:` reason that three or more in-scope lessons share in the Phase 2 chat report.

> [!constraint] A Check Deliverable Names the Command and Both Results
> WRONG — the deliverable is a prose recipe that nobody has run against the failing example:
> ```markdown
> 2. **Check deliverable** — add a test that catches the unquoted value.
> ```
> CORRECT — the deliverable names the kind, the path, the command, and the result on each example:
> ```markdown
> 2. **Check deliverable** — test: `tests/test_item_frontmatter.py::test_quoted_enforced_by`.
>    Command: `python -m pytest -q tests/test_item_frontmatter.py::test_quoted_enforced_by`
>    On the lesson's failing example (an unquoted value): fails. On the corrected example: passes.
> ```

### 4.3 Bundling rule

> [!practice] Prefer One Rule per Cluster
> When 2+ lessons share a root cause (e.g., LL-X, LL-Y, LL-Z all surface from one root cause like "two independent lint/type gates"), bundle them into ONE rule rather than producing N near-duplicate rules. The rule body inlines all WRONG/CORRECT examples from each lesson, organised by sub-section.

### 4.4 Lesson decomposition — fallback for multi-target/coarse lessons

Most lessons are single-purpose and promote 1:1 (a single `promotion-target:` value — §A2 in the design vocabulary, or simply: one lesson, one destination). Decomposition is a **fallback**, not the primary mechanism — reach for it only when a lesson's `promotion-target:` carries multiple values (a coarse lesson, flagged a split candidate) or its body demonstrably covers content for distinct destination artefacts that a single BB deliverable cannot serve without dropping content or diluting the receiving artefact. Try routing the lesson whole via §4.2 first; fall back to decomposition only when that would either drop two-thirds of its content or pollute the receiving rule with off-topic material.

> [!constraint] Decompose Multi-Destination Lessons Only as a Fallback
> WRONG — LL-X has content covering four distinct fragments (a)/(b)/(c)/(d) that map to different destination rules. The workflow bundles all of LL-X into one BB (say, the C1 bucket BB). The receiving BB either inflates past the one-read token budget OR the (c)/(d) fragments get summarised away because they don't fit C1's narrative.
>
> CORRECT — LL-X is decomposed: the (a) fragment lands in the C1 BB; the (c) fragment lands in a tooling/agent-extension BB; the (d) fragment lands in a CLAUDE.md hooks BB. Each BB's Evidence table cites LL-X with the specific fragment it owns; each BB's rule design inlines ONLY the WRONG/CORRECT examples relevant to its destination. `promoted-to:` on the lesson accumulates ALL owning backlog item ids — one per fragment's BB — not just the first.

**Where this failure comes from.** The inflate-or-summarise outcome above is what §4.1's grouping produces whenever more than one root cause is forced into a single BB. At lesson grain that means a multi-destination lesson routed whole, as in the WRONG case above. At bucket grain it means a whole bucket drafted as one BB — which is why §4.1 makes the root-cause cluster the grouping unit rather than the bucket. The mechanism is identical at both grains: the receiving BB inflates past its token budget, or the content that does not fit its narrative is summarised away.

Decomposition signal: during Phase 1 full-body reads (§3.4), an LL whose Context section names ≥2 distinct rule files OR whose "Applies To" lists ≥2 distinct file domains is a decomposition candidate. Flag in the Phase 2 grouping output: *"LL-X decomposes across BBs P, Q, R — fragments listed below."*

**Archive condition.** A decomposed lesson archives as `promoted` once **every** fragment is OWNED by a drafted backlog item — OWNED means named in a BB deliverable, not landed or shipped. Do not wait for any fragment's BB to ship before archiving; `promoted` (awaiting landing) is the correct resting state for owned-but-unshipped work — see the resting-state note in §4.2 above.

See [Part-2 §9 — Decomposition Mechanics](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md#9-decomposition-mechanics) for the full mechanics (Evidence column shape, `applied-as` accumulation, Rule Promotion Log rows, lifecycle-state policy).

### 4.5 Existing-rule check

For each target rule path, run `Glob` to detect whether the rule already exists. If it does:

- **Extend** (preferred): the BB deliverable becomes "Extend `.claude/rules/{path}.md` with new §N covering LL-X content (fully inlined)" — no new file, just an `Edit` of the existing rule.
- **Replace** (rare): the BB deliverable explicitly states the existing rule is being replaced, with rationale.

The disk check cannot see a rule that a drafted backlog item claims but nobody has authored yet. Promote-batch only drafts items, so each earlier run leaves more claimed paths that are absent from disk. Run one more check, once per run, before drafting any rule deliverable:

```
Grep  pattern='\.claude/rules/[A-Za-z0-9_-][A-Za-z0-9_./-]*\.md'  path='{backlog_dir}'  output_mode='content'  -o=true
```

The search is recursive, so `{backlog_dir}/Archive/` is included. Then work through the hits in this order:

1. Dedupe the hits into a list of distinct claimed paths.
2. Run `Glob` on each claimed path and drop every path that exists on disk. The disk check above already covers those.
3. Match each target rule path exactly against the remaining paths.
4. Review the remaining paths for rules that sit beside a target rule, even when no path matches exactly.

Each hit names its source file. The source file's frontmatter `status:` and its folder (`{backlog_dir}/` or `{backlog_dir}/Archive/`) give the claimant's state. Then apply the outcome that fits:

- **(i) An open item claims the exact target.** The BB deliverable becomes "Extend the rule that BB-{Z} creates at `.claude/rules/{path}.md`". Record framing (c) in the Notes section ([Part-2 §5.5](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md#55-write-the-notes-section-last)). Do not edit BB-{Z}. The `blocks:` key lives only on the blocking item, so the Phase-4 chat report names BB-{Z} and asks the user to add the new item's id to BB-{Z}'s `blocks:`.
- **(ii) An open item claims an adjacent rule.** Record framing (c) in the Notes section. State why the two items stay separate and what link they owe each other at landing.
- **(iii) Only an archived COMPLETE item claims the path, and the rule is absent from disk.** The rule was never authored. Add one line to the §3.3 scope report and do nothing else. The line does not block the run.

An empty `Glob` alone does not mean a free path.

---

*Part 2 continues at [lessons-promote-batch-workflow-Part-2-DraftAndWrite.md](lessons-promote-batch-workflow-Part-2-DraftAndWrite.md). Cross-references: [lessons-curate-workflow.md](lessons-curate-workflow.md), [00-Index-LessonsLearned.md]({lessons_dir}/{lessons_index}), [00-Index-Backlog.md]({backlog_dir}/{backlog_index}), [rule-authoring.md](rule-authoring.md).*
