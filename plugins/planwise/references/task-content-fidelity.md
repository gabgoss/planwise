---
description: Required Context fidelity — measured estimates, freshness across file splits, bytes-per-token ratios, the Token Saver large-file ladder, and giving a copy or quote task every source it quotes from — for planwise task files. Part 1 of 2 — §9.A.20 to §9.A.23, the derived-figure rules and the cut-survivor rule, live in task-content-fidelity-Part-2-DerivedFigures.md
consult-when: Checking Required Context fidelity in a task file — measured estimates, freshness, large-file ladder, and a copy or quote task's brief lists every quote source in Required Context (§9.A.16), pricing table-shaped output by column count (§9.A.18), and a brief that names a plan-level id (a Master Plan decision or hypothesis) carries its definition (§9.A.19), derived figures (Part 2)
---

# Task Content Fidelity

**Purpose:** Required Context fidelity rules (§9.A) for task files — measured estimates that stay fresh across file splits, bytes-per-token ratios, and the Token Saver large-file classification ladder. Extends [task-file-and-tracking-requirements.md](task-file-and-tracking-requirements.md) §9 (Task File Template) with the §9.A subsection.

**Companion files:** [task-file-and-tracking-requirements.md](task-file-and-tracking-requirements.md) (task-file section rules, Orchestration linkage, completion tracking), [verify-before-cite.md](verify-before-cite.md) (§9.B Verify-Before-Cite — split sibling: lesson IDs, schema files, field names, facade re-exports, upsert helper design).

---

> [!hazard] This reference is split across two files — §9.A.20 to §9.A.23 live in Part 2
> This part carries §9.A.1 to §9.A.19. The derived-figure rules (a corrected figure re-derives the rules that cite it, a split count is checked per row, every count names its denominator), Reviewer Check 140, and the cut-survivor rule (a compress, collapse or dedupe task lists each lesson survivor in Required Context as a Grep-only read, lint Check 84) are held in [task-content-fidelity-Part-2-DerivedFigures.md](task-content-fidelity-Part-2-DerivedFigures.md).

## 9.A Required Context Fidelity (BINDING)

The Task File Template's Required Context table is a *contract* for the subagent's budget. Every cell MUST reflect a measured reality at the moment the plan is committed. Required Context cells are one class of numeric claim, and every numeric literal in Execution Steps and Notes falls under [verify-before-cite.md](verify-before-cite.md) §9.B.28.

### 9.A.1 Update Required Context when prior tasks change file structure

> [!constraint] Downstream task files MUST be updated when an upstream task changes the files they reference
> When a task's output changes file structure (splits, renames, moves, deletions),
> every downstream task file in the same plan that references those files MUST
> have its Required Context updated. This includes:
> - File paths
> - `KiB` cells (re-measure the new files)
> - `~Tokens` cells (re-run `measure_files.py` on the new files)
> - Context subtotal and the task header's `Estimated Tokens`
>
> WRONG — Task 1 splits `{schema-file}` into `{schema-file-A}` ({K_A} KiB)
> and `{schema-file-B}` ({K_B} KiB); Task 2's Required Context still
> references `{schema-file}` (~{old_K} KiB) and is unchanged. The Task 2
> subagent reads a file that no longer exists OR reads only one of the two
> splits and silently misses the second part.
>
> CORRECT — after Task 1 completes, the planner (or the Task 1 subagent in its
> post-task hand-off) updates Task 2's Required Context to:
> ```
> | 1 | {schema-file-A} | {K_A} | ~{T_A}K | {purpose A} |
> | 1 | {schema-file-B} | {K_B} | ~{T_B}K | {purpose B} |
> ```
> and re-derives the Context subtotal and task header `Estimated Tokens`. The
> `Last verified:` comment in the Required Context block (if used) is bumped to
> the current date.

Applies to any planwise plan with sequential task dependencies, output-chaining sessions, and plans that may trigger read-gate file splits during execution.

### 9.A.2 Token estimates use measured values — no `~?` placeholders

> [!constraint] Required Context numerical cells MUST be measured, not placeholder
> Every `KiB` cell MUST be a measured value, and every `~Tokens` cell MUST be
> derived from the measured byte size ÷ the assigned model's bytes-per-token
> ratio (see §9.A.3) — produce both at once with `measure_files.py --model
> {assigned model} --md` over the cited paths. Placeholders like `~?`, `~TBD`,
> or qualitative ranges without an arithmetic basis fail review.
>
> WRONG — placeholders that bypass measurement, breaking task-header
> reconciliation:
> ```markdown
> | Priority | File | KiB | ~Tokens | Role | Purpose |
> |----------|------|----:|--------:|------|---------|
> | 1 | {file_A} | ~? | ~{T}K | {Role} | {purpose} |
> | 1 | {file_B} | ~? | ~{T}K | {Role} | {purpose} |
>
> Context subtotal: ~{total}K reads + ~{out}K output = ~{total}K total
> ```
> Real-world cost: the actual files were far larger than estimated; the cascade
> invalidated session and sprint-level totals.
>
> CORRECT — measured sizes, derived token estimates, reconciled subtotal:
> ```markdown
> | Priority | File | KiB | ~Tokens | Role | Purpose |
> |----------|------|----:|--------:|------|---------|
> | 1 | {file_A} | {K_A} | ~{T_A}K | {Role} | {purpose} |
> | 1 | {file_B} | {K_B} | ~{T_B}K | {Role} | {purpose} |
>
> Context subtotal: ~{reads_total}K reads + ~{out}K output = ~{grand_total}K total
> ```

For files that may legitimately not exist (conditional reads via `Glob`), use `conditional` in the `~Tokens` column rather than a numerical placeholder.

A complementary `/planwise review` check rejects any plan whose task files contain `~?`, `~TBD`, or `~?K` literals in Required Context numerical cells.

#### Reviewer Check 016 — Task Required Context KiB / Tokens Numeric

- **Severity / Role / Type:** BLOCKER | Task Reviewer | NEW
- **What:** Required Context table MUST have NUMERIC values in the KiB / ~Tokens columns. No `~?`, no `TBD`, no blank cells.
- **Detection:** Open Required Context table; Grep for `\|\s*(~?\?|TBD|—)\s*\|` within the size columns. Any match → BLOCKER.
- **Finding template:**
```
[BLOCKER] Task Required Context KiB/Tokens non-numeric
File: {task file path} | Location: Required Context row {N}
Issue: Column {KiB|~Tokens} contains "{value}" instead of a measured value
Fix: Measure with measure_files.py and write the numeric value per references/task-content-fidelity.md §9.A.2 | Confidence: HIGH
```

### 9.A.3 Bytes-per-token ratio

> [!constraint] Tokens are derived from measured bytes ÷ the content-class ratio — never from a line count
> The canonical per-model ratio table lives in
> [session-context-budget.md](session-context-budget.md) § Read-Tool Hard
> Limits; `measure_files.py` applies it for you. Per-line token rates are
> unreliable (measured 7–365 tokens/line depending on content) and MUST NOT be
> used. When the reading model or content class is unknown, use the
> gate-conservative default (2.6 bytes/token) — it over-estimates rather than
> under-budgets.
>
> WRONG — a token estimate typed from a hunch, contradicting itself in Notes:
> ```markdown
> | 1 | {notebook-dir}/{notebook-file} | {K} | ~{T}K | Source for Analysis |
>
> ## Notes for Agent
> - Notebook is large (~{larger_T}K tokens). Read it fully...
> ```
>
> CORRECT — one measured figure, produced by the script, cited consistently:
> ```markdown
> | 1 | {notebook-dir}/{notebook-file} | {K} (cleared .ipynb) | ~{T}K | Source for Analysis — measured via measure_files.py (notebook class auto-detected, 2.3 B/tok on the Claude 5 family) |
>
> ## Notes for Agent
> - Notebook measured at {K} KiB → ~{T}K tokens (notebook ratio, cleared file).
>   Subagent budget: ~{task_T}K + {start_K}K start cost (54K until measured) = ~{total_T}K, well within 200K.
> ```
>
> Content-class ratio guide (Claude 5 family — Opus, Sonnet and Fable share
> one tokenizer; Haiku 4.5 alone is ~1.31–1.38× lighter, so it carries more
> bytes per token. The split is by model generation, not by model size):
>
> | Content class | Bytes/token | Heuristic |
> |---------------|-------------|-----------|
> | Dense markdown (tables, link-heavy rows) | ~2.6 | Gate-conservative default — use when unsure |
> | Prose / typical markdown | ~2.9 | none |
> | Docs with code blocks / source code | ~2.7 | Code tokenizes DENSER than prose, not lighter |
> | Wide-line reference docs | ~4.1+ | Light — measure, never assume |
> | Jupyter notebook (`.ipynb`, outputs cleared) | ~2.3 | Auto-detected by extension. The Read tool renders a notebook as cells and counts tokens on the rendering; an uncleared notebook's large outputs are elided, so measure the cleared file |
> | Raw JSON (`.json`, `.jsonl`, `.ndjson`) | ~2.0 | Auto-detected by extension; the densest measured class |
> | Minified JS / CSV | dense-md default | No measured class of their own; the conservative text default applies |
>
> The `KiB`/`~Tokens` values MUST come from `measure_files.py` (or `wc -c` ÷ ratio) on the actual file — NOT from eyeballing a `Read` tool output. A default `Read` returns one page (~25K-token cap, ~21K delivered, 2,000-line window); a partial read produces a lower number that underestimates the cost and silently misroutes the file in the §9.A.8 Large-File Ladder.

#### Reviewer Check 017 — Task Byte-Ratio Band Conformance

- **Severity / Role / Type:** WARNING | Task Reviewer | NEW
- **What:** Per-file ratio (measured bytes ÷ `~Tokens`) MUST fall within the measured band for the assigned model family — `[2.0, 3.5]` for the Claude 5 family (Opus, **Sonnet**, Fable), `[2.7, 5.0]` for Haiku 4.5 (conservative-default estimates land in the Claude 5 band). The lower bounds are the json cells (2.0 / 2.7); a `.json` or `.ipynb` row sits at the low end of its band by construction, not by error. Sonnet moved into the Claude 5 band on 2026-09-07; a correctly-measured Sonnet task rated against the Haiku band false-fires.
- **Detection:** For each Required Context row, compute `bytes ÷ tokens`. Outside the assigned family's band → WARNING.
- **Finding template:**
```
[WARNING] Task byte-ratio band violation
File: {task file path} | Location: Required Context row {N} (file: {cited_file})
Issue: Ratio {ratio} B/tok outside the {family} band
Fix: Re-measure with measure_files.py per references/task-content-fidelity.md §9.A.3 | Confidence: MEDIUM
```

### 9.A.4 Re-glob file-set counts at task-author time

> [!constraint] Glob-cited file-set counts MUST be re-globbed when the task file is authored, not copied from an upstream estimate
> When a task's Required Context cites a file-set by glob pattern (e.g.
> `references/*.md`, `src/**/*.ext`), the file count and the derived
> `KiB` / `~Tokens` cells MUST be produced by running the glob at
> task-author time. A count copied from an upstream plan, an earlier sprint's
> estimate, or the Master Plan's Sprint Overview is stale the moment any task
> adds, splits, or deletes a matching file.
>
> WRONG — task cites `{glob-pattern}` and reuses the "{N} files" figure from the
> sprint plan written several sessions earlier:
> ```markdown
> | 1 | {glob-pattern} | ~{N} files, ~{old_K} KiB | ~{old_T}K | {purpose} |
> ```
> Two intervening tasks added files matching `{glob-pattern}`; the subagent's
> real read is larger than budgeted and the session total is wrong.
>
> CORRECT — re-glob when the task file is authored and record the live count
> (feed the glob's expansion to `measure_files.py` for the totals):
> ```markdown
> <!-- Re-globbed {YYYY-MM-DD}: {glob-pattern} → {N} files, {K} KiB total -->
> | 1 | {glob-pattern} | {N} files, {K} KiB | ~{T}K | {purpose} |
> ```
> The `~Tokens` cell is re-derived from the live measurement per §9.A.3, and
> the Context subtotal and task header are reconciled per §9.A.2.

Applies to any task whose Required Context references files by glob rather than by individual path — especially plans where earlier tasks create or split files that the glob matches.

#### Reviewer Check 025 — Task Re-Glob Live Counts Before Authoring

- **Severity / Role / Type:** WARNING | Task Reviewer | NEW
- **What:** Required Context citing file-glob counts (e.g., "12 adapter modules") MUST reflect a recent re-glob within session — not copy from prior task.
- **Detection:** Grep Purpose column for `(\d+)\s+(modules?|files?|tasks?|sessions?)`; perform Glob; compare. Mismatch → WARNING.
- **Finding template:**
```
[WARNING] Task Required Context glob count stale
File: {task file path} | Location: Required Context row {N} Purpose column
Issue: Declared count "{N}" differs from live disk count "{actual_N}"
Fix: Re-glob per references/task-content-fidelity.md §9.A.4 | Confidence: HIGH
```

### 9.A.5 Budget consolidation reads above the naive sum

> [!constraint] A consolidation task reading N upstream outputs MUST price its reads above the naive token sum, with a stated factor
> When a task merges N upstream artifacts into one output, its reads term MUST carry
> an explicit factor above 1.0. The naive sum omits re-reads, held partial state and
> an output larger than any single input.
>
> A factor of 1.5-2× is advisory. No measurement produced it, and no check gates on it.
>
> WRONG — consolidation task budgeted at the bare read sum:
> ```markdown
> Context subtotal: ~{sum}K reads + ~{out}K output = ~{sum_plus_out}K total
> <!-- {sum}K = naive sum of the {N} input files -->
> ```
> Mid-task the subagent re-reads inputs 1-3 to reconcile a contradiction flagged
> in input 7. The context passes the estimate and the budget margin is gone.
>
> CORRECT — apply a consolidation factor and state it:
> ```markdown
> Context subtotal: ~{sum}K reads × 1.7 (consolidation overhead) + ~{out}K output = ~{total}K total
> <!-- {N} inputs cross-referenced; 1.7× chosen for moderate cross-reference density -->
> ```

Applies to Meta-Plan Discovery consolidation tasks, Execution-Input extraction tasks, and any task that merges multiple upstream outputs into one cross-referenced artifact.

#### Reviewer Check 026 — Task Consolidation Read-Overhead Factor

- **Severity / Role / Type:** WARNING | Task Reviewer | NEW
- **What:** A consolidation/synthesis task MUST state a factor above 1.0 on its reads term. The factor's size is not gated.
- **Detection:** For a task with a "consolidate" / "synthesize" Objective that merges two or more inputs, read the Context subtotal. No factor above 1.0 on the reads term → WARNING.
- **Finding template:**
```
[WARNING] Task consolidation under-budgeted
File: {task file path} | Location: Required Context subtotal
Issue: Reads term carries no consolidation factor above 1.0
Fix: State one per references/task-content-fidelity.md §9.A.5 | Confidence: MEDIUM
```

### 9.A.6 Cite the generator, not the walked file-set, for large generated inputs

> [!constraint] When a generator walks a file tree for a task, Required Context cites the generator and its input root, not the walked files
> Cite (a) the generator command or script and (b) its input root. A file only the
> generator reads gets no row. A file the task itself reads keeps its measured row.
>
> No count gates this rule. "100 files" and "10K lines" are advisory marks of a
> large tree, with no measurement behind them. 100 rows do not fill a 25,000-token
> Read page: in 14,714 rows from 1,998 task files (2026-11-27), the median row was
> 166 bytes, about 6,400 tokens per 100 rows at 2.6 bytes per token.
>
> WRONG — one row per walked file:
> ```markdown
> | 1 | {input-root}/file-001.ext | {K} | ~{T}K | walked |
> | 1 | {input-root}/file-002.ext | {K} | ~{T}K | walked |
> | 1 | ... 130 more rows ... | | | |
> ```
>
> CORRECT — cite the generator + input root + the generated artifact:
> ```markdown
> | 1 | {generator-cmd} over {input-root}/ ({N} files) | {K} | ~{T}K | input produced by the generator; do not enumerate the walked tree |
> | 1 | {generated-output-path} | {K2} | ~{T2}K | the generator's consolidated output — this is what the task reads |
> ```
> The `KiB` / `~Tokens` cells reflect the generator's *output* (what
> the subagent actually reads), not the sum of the walked tree.

Applies to tasks fed by codebase-scan scripts, doc-index generators, manifest builders, or any tool whose input is a directory walk.

#### Reviewer Check 027 — Task Generator-Script Pattern (Walked File Sets)

- **Severity / Role / Type:** WARNING | Task Reviewer | NEW
- **What:** A file the task only walks takes no Required Context row.
- **Detection:** Find each step that works on a root as a whole: it runs a generator over the root, or it scans, counts or indexes the root and names no generator. A Required Context row for a file under that root that no step opens → WARNING. A row count alone is not a finding; §9.A.8 covers an oversized task file.
- **Finding template:**
```
[WARNING] Task lists files it only walks
File: {task file path} | Location: Required Context
Issue: {N} rows under {input root} are walked by {generator or step}, and no step opens them
Fix: Cite the generator and its output per references/verify-before-cite.md §9.B.15 / references/task-content-fidelity.md §9.A.6 | Confidence: HIGH
```

### 9.A.7 Declare multi-artifact output splits at plan-author time

> [!constraint] When a task's output would exceed the one-read token budget, the split MUST be declared in the task file at plan-author time
> If a task's Expected Output is projected to exceed the Read-gate split target
> — **~22,000 tokens** (≈ 57 KiB of dense markdown at 2.6 B/tok; see
> [session-context-budget.md](session-context-budget.md) File Size Limits) — the
> planner MUST declare the multi-part split in the task file — naming each part
> and its topic — rather than leaving the executing subagent to discover the
> overflow and improvise a split mid-task.
>
> WRONG — single output path for an output that will not fit one Read:
> ```markdown
> **Output:** Outputs/{Abbrev}-{artifact}.md
> <!-- projected ~30K tokens -->
> ```
> The subagent writes ~30K tokens into one file (unreadable in a single Read
> downstream) or invents an ad-hoc split with names no downstream task
> references.
>
> CORRECT — pre-declare the split with the Multi-Part Output Convention:
> ```markdown
> **Output:** (projected ~30K tokens — pre-split per §9.A.7)
> - Outputs/{Abbrev}-{artifact}-Part-1-{Topic}.md  (~15K tokens)
> - Outputs/{Abbrev}-{artifact}-Part-2-{Topic}.md  (~15K tokens)
> ```
> Each part lands OK on all three Read gates (verify with `measure_files.py`
> after writing), carries a descriptive topic suffix, and is self-contained
> enough to feed a downstream task per the Multi-Part Output Convention.

Applies to any task — spec authoring, consolidation, large code generation — whose Expected Output is projected past the ~22K-token split target.

#### Reviewer Check 028 — Task Multi-Artifact Pre-Split Shape

- **Severity / Role / Type:** ERROR | Task Reviewer | NEW
- **What:** Tasks producing outputs projected past the one-read token budget MUST declare pre-split shape (which parts, content per part).
- **Detection:** Check Expected Output; if projected output tokens > ~22,000 AND no `-Part-{N}` declaration → ERROR.
- **Finding template:**
```
[ERROR] Task multi-artifact pre-split shape missing
File: {task file path} | Location: Expected Output
Issue: Output projected > ~22K tokens but no Part-{N} split declared
Fix: Declare split per references/task-content-fidelity.md §9.A.7 | Confidence: HIGH
```

### 9.A.8 Token Saver Large-File Ladder

This subsection is the **per-task-file enforcement anchor** the `handlers/plan-Part-4-TaskFilesAndEstimates.md` Step 8c scan (and its Scaffolding Step 5 mirror) implement and that `/planwise review` checks against. It documents the graduated warning ladder, the threshold-derivation formulas, the three FIXED Read-tool gates the ladder folds in, and the `reason=cost|read` distinction. Active only when `context.token_saver: true`; when false, the §9.A token-estimation rules above stand alone.

> [!constraint] Every Required Context file MUST be classified against the folded cost + read ladder when Token Saver is on
> When `context.token_saver: true`, each task's Required Context file MUST be classified by `token_saver.classify_file(path, model, projected_added_bytes, thresholds, cli_version=)`, which returns `{level, reason, read_gates, advice}` where `level = max(cost_level, read_level)`; `cli_version` is the project's `context.verified_cli_version`. A file the same task will modify MUST be classified on `current + projected delta` (pass `projected_added_bytes` — estimate it as projected added lines × that file's observed average bytes/line) so a file that *will* cross a gate post-edit is flagged pre-emptively — not after the runner overflows mid-task.
>
> WRONG — a ~54 KiB module is classified at its current size only; the task adds ~10 KiB, pushing it past the token page-cap, but the scan passes it Green and the runner gets a truncated Read mid-edit:
> ```
> classify_file(path, model="opus")                       # projected_added_bytes defaults to 0 → Green
> ```
> CORRECT — classify on current + projected delta so the will-exceed case is caught at plan-author time:
> ```
> classify_file(path, model="opus", projected_added_bytes=10_000, thresholds=th)   # → {level: Critical, reason: read}
> ```

**Canonical homes — do not restate.** The cost-threshold derivation formulas (`available_per_task`, `critical`, `warn`) are computed by `token_saver.derive_thresholds()`; see [token-saver-profile.md](token-saver-profile.md) § Token Saver Threshold Derivation for the formulas and the `40,000`-guaranteed-warn-ceiling explanation. The Read tool's three FIXED mechanical gates — `READ_PAGE_CAP_TOKENS` / `READ_FILE_BYTE_CAP` / `READ_LINE_CAP`, their values and warn bands, the per-model bytes-per-token ratios, and the `measure_files.py` measurement discipline — live in [session-context-budget.md](session-context-budget.md) § Read-Tool Hard Limits. All are module-level constants in `scripts/read_limits.py` (re-exported by `scripts/token_saver.py`), NOT `/context`-measured.

> [!constraint] Measure because the hard read gate depends on the number — not merely for budget accuracy
> Every `~Tokens` figure feeds two consumers, and they fail differently. As a **budget** input, an under-estimate costs margin: the task runs, tighter than planned. As a **gate** input, the hard read gate is computed from that same figure — it decides `read_level` — and an under-estimate routes a file that *cannot* be read in one Read into a row asserting that it can. The runner then follows an instruction impossible to execute: the Read returns a silently truncated first page, or hard-errors with zero content.
>
> That asymmetry is why §9.A.3's "derive from measured bytes, never a line count" is a MUST and not a preference, and why it MUST NOT be softened to "measure if uncertain" at the point where the figure reaches this ladder. An escape hatch phrased as a suggestion is read as optional by exactly the author whose file needs it. The row carries a plausible number, the gate conclusion is computed from that same number and agrees with it, and every step followed the rule as written.
>
> So state the dependency wherever the derivation is stated. A rule that says "measure" without saying **what breaks when you do not** is the one that gets skipped.
>
> WRONG — a dense reference doc priced from a per-line rate, with the gate conclusion drawn from that same figure:
> ```markdown
> | 1 | {dense-reference}.md | — | ~{N}K | {purpose} |
>
> ## Notes for Agent
> - One Read covers ~{L} lines at {r} tok/line ≈ ~{N}K — under one 25K page.
> ```
> The file measures 2–3× that figure, the Read refuses it, and the task has named no `offset`/`limit` fallback for its primary edit target.
>
> CORRECT — measured bytes ÷ the §9.A.3 content-class ratio, the gate conclusion drawn from the measurement, and the read tactic named in the row:
> ```markdown
> | 1 | {dense-reference}.md | {K} | ~{N}K | {purpose} — ⚠ PAGED ≥25K {model}-tok |
>
> ## Notes for Agent
> - Measured {B} bytes ÷ 2.6 ≈ ~{N}K — over one 25K page. Verified v2.1.296+: Read(allow_large: true). Else page it:
>   Read(offset=1, limit={L}) → check the `PARTIAL view` header → next page.
> ```

`level = max(cost_level, read_level)`; `reason` records the driver:

| Level | Cost threshold | Read threshold (per assigned model) | Action |
|-------|---------------|-------------------------------------|--------|
| Green | < `warn` | < 22K tok AND < 240 KiB AND < 2,000 lines | none |
| Warn | ≥ `warn` | ≥ 22K tok OR ≥ 240 KiB; ≥ 25K tok OR ≥ 256 KiB on verified v2.1.296+ | warn + read route + refactor advice + backlog item |
| Critical / `cost` | ≥ `critical` | — | warn + backlog + flag task **`1M-exception`** (Opus/1M); plan still completes |
| Critical / `read` | — | ≥ 25K model-tok OR ≥ 256 KiB below v2.1.296 or unverified; ≥ 2,000 lines always | warn + backlog + **pages/Grep**, refactor as advice; **NOT** `1M-exception` |

> [!constraint] A `read`-reason Critical Is NOT `1M-Exception`-Resolvable
> A **cost-reason** Critical earns the `1M-exception` flag — the file is simply too big for a lean per-task budget, and the 1M window absorbs it. A **read-reason** Critical does NOT: the per-Read page cap is unchanged by the window, and the Claude 5 tokenizer trips the token gate on *fewer bytes* than Haiku 4.5's. The remedy is a read route: `allow_large` (verified v2.1.296+, token/byte gate only), `offset`/`limit` pages, or Grep. For a core or to-be-edited dependency a refactor/split + backlog item is advice. A source-file Critical is never a hard stop.

**Single oversized file vs. per-task sum.** On a default/light install the cost bands sit *above* the 25K read cap (`warn` 40K), so a single file large enough to be cost-Warn/Critical has already crossed the read gate and classifies `reason=read`, **never** cost-`1M-exception`. Cost-`1M-exception` fires for one file only on a **heavy** install where derived `critical` drops below 25K; otherwise it fires on a **per-task sum** of mid-size files. That is the intended `max(cost, read)` + ties-go-to-`read` behavior, not a miss.

**Generated-artifact split (§9.A.7 trigger extension).** The split trigger for **generated artifacts a runner MUST read** (task files, Orchestration, Recovery, Consolidated Context parts, Execution Inputs, task Output files) is **token OR byte OR line gate — in that priority order**, regardless of `context.token_saver`. A missed split is a WARNING (sub-check 6): the file stays readable by a read route. External source files stay advisory (warn + backlog + read tactics). See `references/session-context-budget.md` [§ File Size Limits — Generated Artifacts](session-context-budget.md#file-size-limits--generated-artifacts-binding).

#### Reviewer Check 065 — Task Token Saver Large-File Ladder Applied

- **Severity / Role / Type:** ERROR / WARNING (tiered) | Task Reviewer | NEW
- **Gate:** Runs ONLY when `context.token_saver: true` in `config.yaml`. When Token Saver is off this check is a **no-op** — skip it (zero behavior change). Read §9.A.8 for level definitions, the `reason=cost|read` contract, and the FIXED Read-tool gates before authoring findings.
- **What:** When Token Saver is on, every task's Required Context MUST obey the folded cost + read ladder. Six failure modes, each tiered:
  1. **Over-ceiling without exception** (ERROR) — `task_estimate + context.token_saver_runner_overhead > context.token_saver_session_target` AND the task is not flagged `1M-exception`. A task in a session the Master Plan's Session Completion Tracking table marks COMPLETE is no finding, because the Token Saver scan lists it as already run.
  2. **Warn+ file with no backlog item** (WARNING) — a Required Context file classifies Warn or Critical (cost or read) but the task records no large-file recommendation / backlog item.
  3. **`1M-exception` on a 200K-window agent** (ERROR) — a `1M-exception` task is declared `Agent: Haiku 4.5` (the only 200K-window agent) without the run-time override note (the flag dispatches on Opus/1M).
  4. **Uncovered read-gate crossing** (WARNING) — a Required Context file crosses a FIXED read gate (measured bytes ≥ 256 KiB, OR `bytes ÷ {assigned-model B/tok}` ≥ 25K tokens, OR ≥ 2,000 lines) and the task records neither a read-route note (`allow_large` on verified v2.1.296+, `offset`/`limit`, Grep) nor a refactor+backlog item.
  5. **Read-reason Critical mis-flagged `1M-exception`** (ERROR) — a file classifying Critical with `reason=read` is flagged `1M-exception`. The 1M window does not raise the per-Read page cap / byte refusal — read-Critical takes a read route, never `1M-exception`. Only `reason=cost` Critical earns the flag.
  6. **Oversized generated artifact not split** (WARNING) — a plan-generated artifact a runner MUST read (task file, Orchestration, Recovery, Consolidated Context part, Execution Input, task Output file) exceeds one default Read page (≥ 25K tokens at the reading model's ratio, OR ≥ 256 KiB, OR ≥ 2,000 lines) without a Multi-Part split. The split is advice; a read route still reads it. External source files stay advisory (sub-checks 2 and 4).
- **Detection:**
  1. Read `context.token_saver` from `config.yaml`. If false → emit no findings (no-op).
  2. Derive ceilings (never hardcode): `available_per_task = token_saver_session_target − token_saver_runner_overhead − 6000`; `critical = available_per_task − 10000`; `warn = min(40000, round(0.5 × available_per_task))`. Read gates are FIXED: token page-cap ≥ 25,000 model-tok (warn 22,000), `tokens = bytes ÷ {assigned-model B/tok}`, the ratio in session-context-budget.md § Read-Tool Hard Limits (a .ipynb or .json row takes its notebook or json cell, and any other row takes the dense-markdown cell); byte ≥ 262,144 (warn 245,760); line ≥ 2,000 — measure with `measure_files.py --model {assigned} --json`.
  3. For each task: recompute the bottom-up estimate and apply sub-check 1.
  4. For each Required Context file: classify against the task's assigned-Agent tokenizer (`level = max(cost_level, read_level)`, with `reason`); apply sub-checks 2, 4, 5.
  5. Apply sub-check 3 to any task flagged `1M-exception`.
  6. For each generated artifact the plan authors and a runner reads: apply sub-check 6 against the HARD read ceiling.
- **Finding template:**
```
[{ERROR|WARNING}] Token Saver large-file ladder not applied
File: {task file path} | Location: Required Context row {N} / Notes for Agent / Estimated Tokens
Issue: {over-ceiling task lacks 1M-exception | Warn+ file {cited_file} has no backlog item | 1M-exception task on {Sonnet|Haiku} without override note | {cited_file} crosses read gate ({bytes}B / {tokens}tok) with no paged-read or refactor+backlog | read-reason Critical {cited_file} wrongly flagged 1M-exception | generated artifact {artifact} past HARD read gate without Multi-Part split}
Fix: Apply the §9.A.8 remedy — flag 1M-exception (cost-Critical) / file a backlog item (Warn+) / page or refactor (read-Critical) / Multi-Part split (generated artifact) per references/task-content-fidelity.md §9.A.8 | Confidence: HIGH
```

### 9.A.9 Count re-derivation for enumerated lists

> [!constraint] A count summarising an enumerated list MUST be re-derived at authoring time and stated exactly once
> A count that summarises an enumerated list MUST be re-derived by counting the list at authoring time, and MUST appear exactly once. Do not restate it in a heading and again in the body — a count stated twice is a count that will disagree with itself.
>
> WRONG: `MERGE column list — 26 columns:`
> CORRECT: `MERGE column list — must match the DDL order exactly:` (or, where the number is genuinely load-bearing: "…one `?` per column below; count them.")
>
> A count of sibling tables, adapters, or notebooks is a claim about the repository, not about the task — it belongs to the verify-against-shipped-artifact discipline, and a plan may not count an artifact that a different, unshipped plan is going to create.
>
> Review check: `grep -rnE '\b[0-9]+ (columns?|fields?|placeholders?|symbols?|tables?|rows?)\b'` over task files; for each hit, locate the list it refers to and count it — they must agree. Catalog row: "Prose count disagrees with the list it summarises" → WARNING (ERROR when the count feeds a parameter binding or a schema decision).

> [!practice] The list is the source of truth — prefer no cached count
> The list is the source of truth; the number is a cache with no invalidation. Every count typed next to a list is correct at the instant it is written and decays on the next edit to either side. Prefer no cache.

Applies to: the narrower glob-cited file-set case is §9.A.4 — this rule generalises it to any prose count adjacent to an enumerated list. A split count whose halves sum to the list's length is checked per row against its membership rule, per [task-content-fidelity-Part-2-DerivedFigures.md](task-content-fidelity-Part-2-DerivedFigures.md) §9.A.21.

### 9.A.10 Cross-file enumeration sweep on item-set change

> [!constraint] A plan item-set change is a cross-file sweep, not a single-file edit
> When a plan's item set changes after task files, Orchestrations or Master-Plan rows already enumerate it, the change is a cross-file sweep — not a single-file edit. Two things must be swept: the old cardinality words, and the old enumerated ID list. The preceding count rule alone cannot reach this failure, for two reasons: it is scoped within one document (here the count is restated across several self-consistent files, and the drift is between them), and an enumerated ID list is not a count — there is no adjacent list to check a short enumeration against; the authoritative set lives in a different file.
>
> WRONG — an Expected Output template that caches the item set the runner will author from:
> ```
> ## Verified Known-Issue State   (per-claim ledger, three items)
> ## Verified Work Items   (the three filed defects: verdicts, fix recipes, landing surfaces)
> ```
> CORRECT — the template refers to the set by contract; the Objective remains the single source of truth:
> ```
> ## Verified Known-Issue State   (per-claim ledger — one row per atomic claim of every filed defect named in the Objective)
> ## Verified Work Items   (one per filed defect named in the Objective: verdict, fix recipe, landing surface)
> ```
>
> The sweep recipe:
> ```bash
> # 1. Old cardinality words, anywhere in the plan tree
> grep -rniE '\b(one|two|three|four|five|six|seven|eight|nine|ten|[0-9]+)\b' \
>   {plan_dir}/ | grep -iE '(item|defect|task|part|cluster|famil)'
>
> # 2. The OLD enumerated ID list — the half a count rule cannot catch
> grep -rn '<superseded enumeration>' {plan_dir}/
> grep -rn '<superseded boundary set>' {plan_dir}/
>
> # 3. Reconcile every hit against the Objective's set, and against any
> #    sibling file that states the same set (Master Plan rows, Sprint Plan
> #    Success Criteria, other tasks' Required Context).
> ```
>
> Two supporting practices: **Expected Output templates are the highest-risk site** — a runner authors its deliverable's section structure from the template verbatim, so a narrower set there silently beats a broader Objective on the same page; sweep templates first. And **enumerations restated across files need one owner** — when the same set appears in a task file, a Sprint Plan and a Master-Plan row, name the owning file and have the others refer to it by contract rather than re-listing: the same no-cache-without-invalidation argument, extended from counts to membership.

### 9.A.11 Derived status cells are generated, not restated

> [!constraint] A status cell derived from an evidence section MUST be generated from it, never hand-typed
> This rule generalises the preceding count-re-derivation rule from numerals to status cells. An artifact with an evidence section and an action/findings/prescription section has two tiers, not two documents. Every status cell in the second tier (`VERIFIED`, `UNVERIFIED`, `CONFIRMED`, `ABSENT`, `PRESENT`) is a function of an observation recorded in the first. When an author re-types the tag instead of deriving it, the two tiers drift — and the action tier is the one everyone downstream actually executes.
>
> Generate each action row's status from the evidence section's observation count for that item; do not hand-type it:
>
> | Observations recorded in the evidence tier | Status the action tier MUST carry |
> |---|---|
> | 0 across all probed seeds / samples / sources | `UNVERIFIED — absent at source` |
> | ≥1 | `VERIFIED` |
> | not probed at all | `UNVERIFIED — not observed` (distinct from *absent*; do not collapse the two) |
>
> An item the evidence section records as absent cannot carry a bare confirmation in the action list — that is an internal contradiction, detectable from the file alone, with no external access. The CORRECT form cites its derivation in the cell: `UNVERIFIED — absent at source (0/4 seeds, §3). Expect continued NULL after wiring; that is not a failed fix.`
>
> Before dispatching an artifact with an action tier, scan for rows on equal evidentiary footing that carry different statuses. When sibling rows on equal footing disagree, one of them is wrong — you do not need to know which one to know that.
>
> A task that produces an evidence-plus-action artifact MUST, as its final step, cross-check every action row's status against the evidence section's observation for that item, and record the check in its Recovery. Any row asserting presence for an item the evidence records as absent or unobserved is a **blocking** contradiction — resolve it before the artifact is written.
>
> Catalog row: "Action tier contradicts its own evidence tier" → BLOCKER.

Cross-reference: `measurement-discipline.md` §8.6 covers cross-route APPEND safety against a live target that moved — an adjacent but distinct concern. This rule governs intra-document tier consistency at authoring time, with no external state involved; cite §8.6, do not merge it into this rule.

### 9.A.12 Size comparison tasks by reference coverage

> [!constraint] Size and shape a comparison task by the reference side's coverage, not the subject side's population
> When a task's deliverable is a comparison — enumerate discrepancies, reconcile A against B, find drift between a spec and an implementation — its size and shape are set by the coverage of the **reference** side, not by the population of the subject side. Measure that coverage before writing the brief: `coverage = (items the reference makes a claim about) / N sampled subject items`.
>
> | Reference coverage | What the task actually is | How the brief must read |
> |---|---|---|
> | High | A genuine reconciliation; discrepancies are the output | "Enumerate the discrepancies between A and B" |
> | Low (e.g. <1%) | A census with a small actionable tail | "Enumerate the N classes of actionable finding, and tally coverage" |
>
> Three obligations when coverage is low: (1) budget for the listing volume, not the analysis volume — the token cost is dominated by emitting uncovered rows, not classifying covered ones; (2) lead the output with the actionable section and put the census in a separate part; (3) name the coverage in the brief — its absence is why the default framing survives.
>
> Applicability boundary: this does NOT apply where the reference genuinely covers the subject (a well-documented vendor API, a spec-governed service, a schema with an authoritative published type source) — there, the ordinary framing is correct. The rule fires on measured low coverage, never on a hunch.
>
> Corollary: when a reference makes no claim, the observation is the authority — downstream tasks should consume the observed inventory rather than re-consulting a reference already measured at near-zero coverage.
>
> Cross-reference: distinct from the cohort token-uplift discipline (divergence-triggered budgeting overhead between two artifacts that both exist) — this rule fires on a different measurement and re-shapes the deliverable rather than its overhead.
>
> Catalog row: "Comparison task sized without reference coverage" → WARNING.

### 9.A.13 Assertion labels and validation cells need a 1:1 table

> [!constraint] Every validation cell a task file enumerates MUST resolve to exactly one assertion label, including cells deliberately left unlabelled
> When a plan names its validation assertions at one tier (Master Plan / Sprint Plan / Orchestration: `A1`…`AN`) but the cells implementing them are enumerated later at task level, the two registers can drift. If there are more cells than labels, the unlabelled cell attracts a reused label — and the reuse can silently flip a gate's semantics, hardening a report-only cell into an assert or the reverse.
>
> Any task file enumerating validation cells (assertion labels, gate IDs, check cells) MUST carry a 1:1 assertion-label ↔ cell-ID table, listing every cell — including deliberately unlabelled ones, which are marked `*(none — deliberately un-numbered)*` so a blank reads as a statement, not an invitation to fill in.
>
> WRONG — a validation-cell list with one cell left blank and the disposition carried only in prose, three lines from the citation that gets it wrong:
> ```
> | Cell | Purpose | Label |
> |------|---------|-------|
> | 8a   | row count | A2 |
> | 8b   | spine completeness | A1 |
> | 8c   | column / rename integrity | *(none)* |
> | 8d   | duplicated-flag agreement | A3 — report-only, must NOT assert |
> | 8e   | preseason NULL classification | A4 |
> ```
> The blank at `8c` invites reuse. `8d`'s report-only disposition lives only in a prose aside, and a later Success Criterion cites "**A3 (8c)** passes" — contradicting the Master Plan, the Sprint Plan, the Orchestration, and the task's own Notes-for-Agent, all of which say A3 reports and must not assert.
>
> CORRECT — a dedicated Disposition column, and the deliberately-unlabelled marking instead of a blank:
> ```
> | Cell | Purpose | Label | Disposition |
> |------|---------|-------|-------------|
> | 8a   | row count | A2 | assert |
> | 8c   | column integrity | *(none — deliberately un-numbered)* | assert |
> | 8d   | flag agreement | A3 | **report only — do NOT assert** |
> ```
>
> Review check: within a task file, every assertion label appears exactly once; and every label named in the Master Plan / Sprint Plan / Orchestration resolves to exactly one cell. Duplicate label → ERROR.
>
> Review check: a label whose assert-vs-report disposition differs between two files → ERROR — the failure mode with real execution consequences, since one file treats the label as asserted and a sibling treats it as merely reported.

> [!practice] A deliberately unlabelled cell must say so
> The gap that invites reuse is a cell with an empty Label column. An author scanning the table reads the blank as "not yet filled in" and fills it. Mark it `*(none — deliberately un-numbered)*` so the blank is a statement rather than an invitation.

Catalog row: "Duplicate assertion label within a task file" → ERROR.
Catalog row: "Assert-vs-report disposition mismatch for one label across two files" → ERROR.

### 9.A.14 Measure every Required Context row at scaffold close

> [!constraint] Measurement is applied at ROW grain, in a sweep at scaffold close — never per file at authoring time
> A measurement convention applied per *file*, at the moment its author is thinking about that file, reaches the surfaces in view and defaults silently everywhere else. The default is invisible: the unmeasured rows carry the same cell shape as the measured ones. It recurs within a single task, and across tasks of one sprint written by one author in one sitting.
>
> The convention is therefore applied as a **sweep over every row**, run at scaffold close — after every task file exists, before the plan is committed. Each row's `KiB` / `~Tokens` cells come from `measure_files.py` (or `wc -c` ÷ the §9.A.3 content-class ratio) run against **the span that row actually cites**. Not from a rate applied to a guessed size. Not from a figure carried across from a sibling row.
>
> Nothing in this sweep is a judgement call. Every figure is one measurement away, and the sweep is complete when every row has one.

**Rows citing a section span are measured as a span, not as a section-sized guess.** A row reading `§X + §Y` names a byte range, not a file. Resolve both headings against the live file and measure the range they bound. The case that produces the largest misses is a span whose last section **runs to EOF**: an author assumes it ends at the next heading, no next heading exists, and the row is priced at a fraction of the real span.

The error runs in both directions, so the check is symmetric. A span measured at most of its file is a full-file read under another name — and on a plan whose discipline is scoped reading, a row that says "scoped" while costing a full read defeats the discipline it appears to honour. Say so in the row instead.

> [!constraint] Span rows carry their resolution
> WRONG — a two-section span priced from an assumed section length, with nothing recording how the figure was reached:
> ```markdown
> | 1 | {reference-file} §8.7 + §8.8 | ~4 | ~1.6K | {purpose} |
> ```
> CORRECT — both headings resolved against the live file, the span measured, and the EOF case named so a reviewer can repeat the resolution:
> ```markdown
> <!-- Span resolved {YYYY-MM-DD}: §8.7 at :{start} → §8.8 runs to EOF = {N} lines / {B} bytes -->
> | 1 | {reference-file} §8.7–§8.8 (§8.8 runs to EOF) | {K} | ~{T}K | {purpose} |
> ```
> When the resolved span covers most of the file, the row says **full read** and is budgeted as one — an "~{N} of {N+16} lines scoped" row is a full read with a scoped label.

**A section row is read by its heading, not by its line span.** The `:{start}` in a resolution record is a cost hint. Other sprints edit the file after the record is written, and a runner that reads the old span misses content without knowing it. The runner locates `§X` with Grep and reads a window bounded by the next heading (`references/scaffolding-hygiene.md` §12.1). The row cites `§X–§Y` headings, never a bare `lines N-M` span.

**A command corpus is its own row type, and the only way to price it is to run it.** A row whose subject is a command's *output* — a `Grep` family, a loop over a file set, a script's report — is not a file, and no file measurement prices it. It MUST be dry-run once at scaffold close and priced from the volume that run actually returned.

This row type has no size intuition to fall back on, which is why it is the one most often left unmeasured. A classification pass over a mid-size tree routinely returns several times what an author would guess, and such rows habitually bundle several command families behind a single figure — so the under-estimate is multiplied by the number of families hidden in the row. A row of this shape lands most often on the highest-risk task in a sprint, where the budget margin matters most.

> [!constraint] Command-corpus rows are dry-run and decomposed
> WRONG — one figure covering five command families, none of them run:
> ```markdown
> | 1 | Grep-family outputs (F1 + F2 + F3 + F4 + F5) | — | ~6K | {purpose} |
> ```
> CORRECT — each family dry-run at its own declared scope, priced from the returned volume, with the run recorded so a reviewer can repeat it:
> ```markdown
> <!-- Dry-run {YYYY-MM-DD}: F1 over {scope} → {N} matched lines / {B} bytes -->
> | 1 | Grep F1 over {scope} — {N} lines / {B} bytes returned | {K} | ~{T}K | {purpose} |
> | 1 | Grep F2 over {scope} — {N} lines / {B} bytes returned | {K} | ~{T}K | {purpose} |
> ```
> Where one figure genuinely covers several families, the row states the per-family breakdown. A bundled total a reviewer cannot decompose is not a measurement.

**An unmeasured size adjective is a scaffold-close failure.** `small`, `full (small)`, `read in full`, `scoped`, `brief`, `large` — standing in a `KiB` / `~Tokens` cell, a Purpose column, or a Notes-for-Agent line **in place of** a number — are the recurring tell that the row was never measured. Each MUST carry its measured figure beside it, or be replaced by it. The adjective is not forbidden; the adjective without the number is.

The label decays independently of the file, which is what makes it worse than a stale number: a stale number can be compared against a fresh measurement and found wrong, while "small" stays plausible at any size. Two files carrying the same "full (small)" label routinely differ by 3×.

#### A row citing a same-session output carries the plan-time estimate flag

A row can cite a file that an earlier task of the same session produces. The file does not exist at scaffold close, so no measurement can price it. The row carries an estimate.

Give that row the Role cell `READ (plan-time estimate)`. Older plans mark such a row with the word `projected`, the legacy spelling that readers still accept. Never write a split or HALT threshold against its figure. A runner that halts to ask has already spent its dispatch. The orchestrator re-measures before dispatch (`agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.19) and decides from three measured numbers:

- the input bytes of the cited files
- the dispatched model's window, less the `--doctor` rule surface and the start cost (about 54K until measured)
- the expected size of the output

> [!constraint] A threshold against an estimated size is a guess
> WRONG — a HALT threshold written against an estimated figure:
> ```markdown
> | 1 | {same-session output} | ~48 | ~19K | READ (plan-time estimate) | {purpose}. If the total exceeds ~55 KB, HALT and ask for a split. |
> ```
> CORRECT — the row carries the flag and no threshold, and the orchestrator decides at dispatch:
> ```markdown
> | 1 | {same-session output} | ~48 | ~19K | READ (plan-time estimate) | {purpose} |
> ```

#### Every Required Context table carries a Measured footer

A size cell holds a figure and nothing says when, how or at what ratio it was measured. A reader cannot re-check the row, and a figure that has aged stays plausible. Each Required Context table therefore carries one footer line directly under it: the measurement date, the command and the bytes-per-token ratio. The build write-back (`token_saver.py --scan --write-estimates`) writes the footer and moves its date only when a row cell or the ratio changes. A hand measurement fills the same line from the `measure_files.py --model {Agent}` output, which prints the ratio.

> [!constraint] A size row names its measurement
> WRONG — a priced table with no record of how the figures were reached:
> ```markdown
> | 1 | {reference-file} | {K} | ~{T}K | {purpose} |
> | 2 | {task-file} | {K} | ~{T}K | this task file — self row |
> ```
> CORRECT — the footer names the date, the command and the ratio, so a reviewer can repeat the measurement:
> ```markdown
> | 1 | {reference-file} | {K} | ~{T}K | {purpose} |
> | 2 | {task-file} | {K} | ~{T}K | this task file — self row |
>
> **Measured:** {YYYY-MM-DD} by {command} · {model} · {ratio} B/tok
> ```

#### Reviewer Check 084 — Required Context Rows Measured at Row Grain

- **Severity / Role / Type:** WARNING (ERROR when the task's bottom-up estimate crosses a dispatch ceiling once corrected) | Task Reviewer | NEW
- **What:** Every Required Context row MUST carry a measured figure for the span it cites. Five failure modes:
  1. **Unmeasured row** — a row's `KiB` / `~Tokens` disagrees with a live `measure_files.py` measurement of the cited span by more than ±10%, while a sibling row in the same task is measured accurately (the half-applied-convention signature).
  2. **Unresolved span** — a row citing `§X`/`§X + §Y` carries no span-resolution comment, or its figure matches a section-sized guess rather than the measured heading-to-heading range.
  3. **Un-run command corpus** — a row whose subject is command output carries no dry-run record, or bundles multiple command families behind one undecomposed figure.
  4. **Unmeasured size adjective** — a size adjective appears in a size cell, Purpose column, or Notes-for-Agent line with no measured figure beside it.
  5. **Undated measurement** — the Required Context table has no `**Measured:**` footer, or the footer lacks the date, the command or the ratio.
- **Detection:**
  1. For each row naming a file path: run `measure_files.py --model {assigned Agent}` on it and compare against the row's cells. A row whose Role cell is `READ (plan-time estimate)`, or a row marked with the legacy word `projected`, is checked for that mark and is not compared against a live measurement. A row that cites a same-session output without either is failure mode 1.
  2. For each row naming a `§` anchor: resolve the heading(s) in the live file, measure the bounded range (to EOF where no next heading exists), and compare.
  3. For each row whose subject is command output: check for a dry-run comment recording scope, returned line count and byte count.
  4. Grep the task file for `\b(small|large|brief|scoped|full)\b` within Required Context rows and Notes-for-Agent; each hit must have a numeric figure on the same line.
  5. Grep `^\*\*Measured:\*\*` within the Required Context section. Exactly one line must match, and it must name a `YYYY-MM-DD` date, a command and a `B/tok` ratio.
- **Finding template:**
```
[{WARNING|ERROR}] Required Context row not measured at row grain
File: {task file path} | Location: Required Context row {N}
Issue: {row cites {file} at {stated} against a measured {actual} (±{pct}%) while row {M} is measured | span {§X–§Y} unresolved — measured {N} lines to EOF against a stated ~{stated} | command-corpus row bundles {K} families with no dry-run | size adjective "{adj}" carries no measured figure | Required Context table has no dated `**Measured:**` footer}
Fix: Re-run the row-grain sweep per references/task-content-fidelity.md §9.A.14 | Confidence: HIGH
```

### 9.A.15 The large-file scan is run, not reproduced by hand

The per-file ladder above has a shipped driver. `handlers/plan-Part-4-TaskFilesAndEstimates.md` Step 8c invokes it:

```bash
python "{plugin_root}/scripts/token_saver.py" --scan --plan {plan_path} --config {config}
```

It classifies every Required Context row in every task against that task's assigned model and **exits non-zero while any file lands Warn or Critical without a handled row**. A `read`-reason Critical row is handled only when its task records `exception: paged-read (read)` and the row carries `⚠ PAGED` (over one default page, not "must page"). Reproducing its judgement by hand is a defect even when the judgement is right.

> [!constraint] A hand-written annotation and a computed one are indistinguishable
> WRONG — the author reads the ladder, decides a file is oversized, and types the marker into the row:
> ```
> | 1 | `{some/large/index.md}` | 233 | ~88K | ⚠ PAGED ≥25K sonnet-tok   ← typed from judgement
> ```
> A **correct** annotation reached this way is the worst case, not the acceptable one. It produces no symptom, so nothing prompts a second look; no thresholds were derived, no sibling file was classified, and no Warn+ backlog item was filed. Every checklist box still ticks, because the item was a checkbox over prose.
>
> CORRECT — the marker is the tool's output and the exit code is the evidence the scan ran:
> ```bash
> python "{plugin_root}/scripts/token_saver.py" --scan --plan {plan_path} --config {config}
> # → per-file blocks + backlog filing worklist; exit 1 while any Warn+ file is unaddressed
> ```

Two of the scan's outputs are decisions rather than documentation, which is why skipping it is not merely untidy. A cost-reason Critical that is never computed is never flagged `1M-exception`, so the task dispatches under-budgeted. Warn+ backlog items are how oversized context files enter the queue at all, so a skipped scan silently absorbs files that should have generated follow-up work.

**Token figures come from bytes, never from lines.** The scan defines no band of its own; it delegates to `classify_file`, which computes `bytes ÷ the reading model's bytes-per-token ratio` and levels a token or byte crossing Warn at a verified v2.1.296+. Measured per-line rates range 7–365 tokens/line depending on content, so a per-line model under-reports worst on exactly the dense index files the scan exists to catch.

### 9.A.16 Give the copier every source a quote comes from

A task that asks a runner to copy, quote or transcribe recorded content has a second contract besides its Required Context budget. Every quote must come from a source the runner can read. The gap between "quote this" and "you may not read where it is recorded" is where a fluent approximation appears.

> [!constraint] Reconcile the list of quote sources against Required Context before dispatch
> **Rule.** A task that asks for a verbatim copy must carry the source of every quote in its Required Context. Widen Required Context at scaffold or dispatch time when a quote's source is known to sit outside it.
>
> A documentation task told its runner to quote a hook's mutated-direction output and the installed settings block. Both were recorded in an earlier task's Output file. The documentation task's Required Context did not list that file. The runner could not read the source it was told to copy from. It composed a plausible block from the message template in the brief. The invention passed every structural gate: all required headings, a clean file-measure gate and a two-line index diff.
>
> Three operative points:
>
> 1. **Record the source file next to each quote the brief names.** Reconcile that list against Required Context before dispatch. A source missing from Required Context is a defect in the task, not in the runner.
> 2. **Write the per-quote acceptance criterion into the brief itself.** For example: "Every quote traces to a line in `<output-file>`. A command with no recorded output is not pinned. A missing output is written as `(not recorded in <output-file> — run it and paste the output)`." The orchestrator checks it with the per-quote search in [verify-verdict-source.md](verify-verdict-source.md) §10.
> 3. **When the quote's source cannot be added, direct the runner to write the stock gap line.** Do not leave it to reconstruct the content.
>
> WRONG — the brief demands verbatim quotes and hides their source:
> ```
> Required Context: <template>, <spec>
> Brief: "Quote every command's output verbatim from <output-file>."
> → the runner cannot read <output-file>, so it composes the quote
> ```
> CORRECT — every quote source is readable, and the gap line is named:
> ```
> Required Context: <template>, <spec>, <output-file>
> Brief: "Every quote traces to a line in <output-file>. A missing output is written as
> `(not recorded in <output-file> — run it and paste the output)`."
> ```

**Applies to** any task that quotes, copies or transcribes recorded content: READMEs, runbooks, reports and changelogs. §9.A.1 covers updating Required Context when a prior task changes file structure. This subsection covers the case where the structure is unchanged and the source was never listed.

### 9.A.17 Every file a step or a Notes line reads has a Required Context row

Each file that a step or a Notes for Agent line tells the runner to read, Grep or Edit needs a measured Required Context row. A rule section, a Master Plan span and a prior Recovery file are such reads. A block needs no row when the session Orchestration names it and the dispatch pastes it on the `Pinned blocks:` line ([agent-orchestration-delegated.md](agent-orchestration-delegated.md) §1.6.1).

> [!constraint] Give every such read a measured row
> WRONG — a step reads a Recovery file that has no row:
> ```markdown
> 3. Read Key Findings in `{plan_path}/.../{ABBREV}-S{NN}-{NN}-Recovery.md` for the prerequisite marker.
> | 1 | `{template}` | {K} | ~{X}K | {purpose} |
> ```
> CORRECT — a measured row, with subtotal and `Estimated Tokens` re-derived:
> ```markdown
> | 2 | `{plan_path}/Sprint-{NN}-{Name}/Session-{NN}-{Name}/{ABBREV}-S{NN}-{NN}-Recovery.md` Key Findings | {K} | ~{X}K | Prerequisite marker read in step 3 |
> ```

**A baseline pin is the exception.** A DELEGATED later task takes its base from its spawn prompt's `Base commit:` line, so it needs no Recovery row for `{ABBREV}_S{NN}_BASE`. Write that literal, per [gate-diff-baseline-pinning.md](gate-diff-baseline-pinning.md) §8.1. A prerequisite check, or a series-base adoption Grep over Recovery files per §8.4 of that file, is a real read and needs a file row or a command-corpus row (§9.A.14).

Lint Check 54 sees code-span paths in steps, Notes paths a few words after a read verb, and code-span pinned-block names. It skips `_BASE` lines and negated reads. It cannot see a prose read, a placeholder path, or a Notes path after an unjoined code span.

#### Reviewer Check 123 — Step or Notes Read With No Required Context Row

- **Severity / Role / Type:** WARNING (ERROR when the omitted row's measured cost carries the task estimate past its dispatch ceiling) | Task Reviewer | NEW
- **What:** An unlisted step or Notes read, or a pinned block the dispatch cannot paste (lint Check 54).
- **Detection:** List each file and pinned block that a step or a Notes line tells the runner to read, prose reads included. Leave out created paths and spawn-prompt values. Compare files with the File column, blocks with the Orchestration and the listed files. A `_BASE` Recovery read in a DELEGATED later task is a finding.
- **Finding template:**
```
[{WARNING|ERROR}] Unlisted step or Notes read
File: {task file path} | Location: {section}, line {L}
Issue: reads {path} (~{measured}K) with no row | names pinned block {name}, held by neither | reads Recovery for {ABBREV}_S{NN}_BASE
Fix: Add the row and re-derive the estimate | pin the block or list its file | use the Base commit: literal | Confidence: HIGH
```

### 9.A.18 Price table-shaped output by column count

A deliverable that lists a table's columns is sized `columns × lines-per-column + fixed`, not `functions × lines-per-function`. It covers an INSERT column list, a `?` placeholder list, a field tuple, a per-field fixture and a `MERGE ... USING (SELECT ? AS ...)` clause. Take N from a recount of the Schema Pin's widest table. Convert lines to tokens by measured bytes (§9.A.3), never by a per-line rate. Price one-row-per-{entity} output as measured entity count × measured bytes per row (`discovery-and-exit-criteria.md` §15.4).

These figures are an observation from two tasks, not a fitted model: an INSERT string about N + 6 lines, a field tuple N + 3, a per-field fixture N + 10, a per-row test case 15 to 25.

#### Reviewer Check 126 — Table-Shaped Output Estimate With No Column Term

- **Severity / Role / Type:** WARNING | Task Reviewer | NEW
- **Detection:** Recount the columns of the widest table in the Schema Pin. Raise the finding when the recount is 20 or more, the task writes a column-enumerating deliverable, and neither Expected Output nor the Context subtotal output addend carries a column term such as `48 columns × 1 + 6`. The fix states that arithmetic.

### 9.A.19 Carry every plan-level identifier the brief names

A task brief can name an id that only the Master Plan or a plan design file defines, such as a hypothesis `H4`, a decision `D2` or a premise `PR7`. A runner under a DELEGATED context boundary cannot read those files. It must guess what the id means, and a wrong guess ships as a confident result. Give the runner the definition. Inline the id's row in the task file, or add a measured Required Context row for the section of the Master Plan or design file that defines it (§9.A.14).

> [!constraint] Carry the definition of every plan-level id a brief names
> WRONG — a step names ids that only the Master Plan's tables define, and Required Context has no Master Plan row:
> ```markdown
> 3. Confirm the hypothesis ID (H4, H6, H7 or H9) before editing the index.
> ```
> CORRECT — the same step with the definition rows inlined under it:
> ```markdown
> 3. Confirm the hypothesis ID (H4, H6, H7 or H9) before editing the index.
>
> | # | Hypothesis | Status |
> |---|------------|--------|
> | H4 | {claim H4 tests} | OPEN |
> | H6 | {claim H6 tests} | OPEN |
> | H7 | {claim H7 tests} | OPEN |
> | H9 | {claim H9 tests} | OPEN |
> ```

**Applies to** any task that names a Master Plan decision `D{n}` or a plan-specific table id, including one defined in a plan design file (`*-Design.md`, `*-Design-Document.md`, `*-Design-Spec.md`, `*-Design-Reference.md` or a `-Part-N-` file of one; a review or findings log named `*-Design-Review*.md` records ids and does not define them). Lint Check 56 warns on a task that names such an id with neither form of definition. It reads ids of one or two capital letters followed by digits, in tables whose header's first cell is `ID` or `#`. It cannot see an id a plan file defines only in prose, an id table with another header, or a `Required Context:` line outside a `## Required Context` section.

#### Reviewer Check 136 — Plan-Level Id Named With No Definition the Runner Can Read

- **Severity / Role / Type:** WARNING | Task Reviewer | NEW
- **What:** A task names an id that only a Master Plan or plan design file table defines, and the task neither defines it nor lists a file that defines it in Required Context (lint Check 56).
- **Detection:** List each `D{n}` or table id the task names. Look each one up in the `ID` and `#` tables of the Master Plan and the design files, from the task's folder up to the plan root. For each id defined there, confirm the task file carries its definition row or its Required Context names a file that defines it. A coincidence, such as `H2` meaning a heading level, is not a finding.
- **Finding template:**
```
[WARNING] Task names a plan-level id with no definition the runner can read
File: {task file path} | Location: {section}, line {N}
Issue: the task names {id}, which only {Master Plan or design file} defines, and Required Context has no row for it
Fix: Inline the id's definition row in the task | add a measured Required Context row for the section of the Master Plan or design file that defines it | Confidence: MEDIUM
```

---

## Plan-Review Enforcement Summary

The structural and content reviewers in `/planwise review` MUST surface BLOCKING findings for the following violations:

| # | Check | Trigger | Source rule |
|---|-------|---------|-------------|
| 1 | Required Context size drift | A `KiB`/`~Tokens` cell disagrees with a live `measure_files.py` measurement of the cited file by more than ±10% | §9.A.1, §9.A.2 |
| 2 | Placeholder in numerical cell | Any Required Context cell contains `~?`, `~TBD`, or `~?K` | §9.A.2 |
| 3 | Dense-content upper-bound budget | A dense-content Required Context entry (notebook JSON, minified/compressed) uses a looser-than-conservative ratio and the resulting subtotal places the subagent budget within 60K of the 200K ceiling | §9.A.3 |
| 4 | Token Saver large-file ladder not applied | `context.token_saver: true` AND a Required Context file classifies Warn+ (cost or read) but the task carries no recommendation/backlog item; OR a read-reason Critical task is wrongly flagged `1M-exception`; OR a runner-read generated artifact trips the token/byte/line gate without a Multi-Part split | §9.A.8 |
| 5 | Prose count disagrees with the list it summarises | A prose count adjacent to an enumerated list does not match a recount of that list | §9.A.9 |
| 6 | Cross-file enumeration not swept | A plan's item-set change leaves stale cardinality words or a superseded enumerated ID list in a sibling file (Orchestration, Master-Plan row, task file) | §9.A.10 |
| 7 | Action tier contradicts its own evidence tier | A derived status cell in the action tier disagrees with the evidence section's recorded observation for the same item | §9.A.11 |
| 8 | Comparison task sized without reference coverage | A comparison/reconciliation task brief omits the reference-side coverage measurement that should set its size and shape | §9.A.12 |
| 9 | Assertion label and validation cell not 1:1 | A task file enumerating validation cells carries no assertion-label ↔ cell-ID table; or a label appears twice within one task file; or one label's assert-vs-report disposition differs between two files | §9.A.13 |
| 10 | Required Context row not measured at row grain | A row disagrees with a live measurement of the span it cites while a sibling row is measured; or a `§` span row carries no resolution; or a command-corpus row was never dry-run; or a size adjective stands in place of a number; or the table has no dated `**Measured:**` footer | §9.A.14 |
| 11 | Large-file scan hand-reproduced | `context.token_saver: true` AND a task carries a `⚠ PAGED` / `⚠ REFACTOR` annotation with no recorded scan run behind it; or the Step 8c checklist item is ticked with no exit code recorded | §9.A.15 |
| 12 | Quote source outside Required Context | A task brief demands a verbatim copy or quote of recorded content, and a source file the brief names for any quote is absent from the task's Required Context | §9.A.16 |
| 13 | Step or Notes read with no Required Context row | An unlisted step or Notes read, or an unpastable pinned block | §9.A.17 |
| 14 | Table-shaped output with no column term | Schema Pin recount of 20 or more columns, a column-enumerating deliverable, and no column term in Expected Output or the subtotal | §9.A.18 |
| 15 | Plan-level id with no definition the runner can read | A task names a decision or table id that a Master Plan or plan design file defines, and neither defines it nor lists a file that defines it in Required Context | §9.A.19 |
| 16 | Conclusion not re-derived from a corrected figure | A brief corrects a figure that a rule, gate or prohibition cites, and the conclusion is neither withdrawn nor kept by a superseding callout | [task-content-fidelity-Part-2-DerivedFigures.md](task-content-fidelity-Part-2-DerivedFigures.md) §9.A.20 |
| 17 | Split count not checked per row | A split count over a table disagrees with a per-row application of its stated membership rule, or is satisfied by a no-op entry | [task-content-fidelity-Part-2-DerivedFigures.md](task-content-fidelity-Part-2-DerivedFigures.md) §9.A.21 |
| 18 | Count with no denominator | A count in a brief names no denominator, or two related counts over different sets carry no inline relation | [task-content-fidelity-Part-2-DerivedFigures.md](task-content-fidelity-Part-2-DerivedFigures.md) §9.A.22 |
| 19 | Cut survivor outside Required Context | A compress, collapse or dedupe task's Execution Input maps a lesson id that no Required Context row names, or names without Grep only | [task-content-fidelity-Part-2-DerivedFigures.md](task-content-fidelity-Part-2-DerivedFigures.md) §9.A.23 |

For the Verify-Before-Cite checks (§9.B: cited-artifact verification, field-name drift, facade re-export, upsert column-presence, Schema Pin / Pre-SQL verification), see [verify-before-cite.md](verify-before-cite.md)'s Plan-Review Enforcement Summary.

---

*Companion files: [task-content-fidelity-Part-2-DerivedFigures.md](task-content-fidelity-Part-2-DerivedFigures.md) §9.A.20–§9.A.23 (derived figures in a brief, Reviewer Check 140, and a cut task's survivors, lint Check 84), [session-plan-requirements.md](session-plan-requirements.md), [verify-before-cite.md](verify-before-cite.md), [agent-orchestration-delegated.md](agent-orchestration-delegated.md) §1.1–§1.3 (DELEGATED triggers, task-file error recovery, orchestration context boundary) and §1.4–§1.13 (dispatch-prompt construction), [agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md](agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md) §1.14–§1.22 (dispatch mechanics and returns).*
