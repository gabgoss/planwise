# Task File Template

Use this template when creating `{Abbrev}-S{XX}-{YY}-{##}-{Agent}-{TaskName}.md`.

---

```markdown
# Task: {Agent}-{TaskName}

**Task ID:** {Abbrev}-S{XX}-{YY}-{##}
**Agent:** {Haiku|Sonnet|Opus}
**Estimated Tokens:** ~{X}K
**Turn estimate:** derived count + about {turn extra calls} tool calls, in {turn dispatches} dispatch(es)  <!-- scripts/turn_estimate.py counts the derived count from this file: (Output paths × 2) + Required Context rows + verification commands, the countable terms of the formula in references/agent-orchestration-delegated.md §1.12. Extra calls are the tool calls the file cannot show: 2 for each edit past one per Output path, rereads, proof runs and fixed overhead. Dispatches is 1, or the number of dispatches a task that cannot be split is planned across. Write each as a plain number. -->
**Runs In:** main session, because step {n} {cause}  <!-- OPTIONAL — Add only when step {n} needs the main session: it starts agents, runs a skill, or asks the user. The causes read exactly "starts agents", "runs a skill" or "asks the user". The scaffolder writes this line from the spec's `runs_in` value and drops it when the spec gives none. The Opus, size and output-chaining triggers do not count a marked task (references/session-plan-requirements.md § Execution Strategy (Set by Planner)). -->
**Token Budget:** ~{X}K (exception: {none | 1M (cost) | paged-read (read) | refactor-pending})  <!-- OPTIONAL — Token Saver only. Add only when the warning engine flags this task. `1M (cost)` raises the dispatch to Opus/1M (cost-reason Critical, oversized indivisible file); `paged-read (read)` means a Required Context file trips a Read gate and the runner pages it (read-reason Critical — NOT 1M-resolvable); `refactor-pending` means a core/edited file must be split before this task is safe. -->
**Depends On:** {task numbers for same-session producers; "cross-session: {Abbrev}-S{XX}-{YY}-{##}" for a file from an earlier session of the SAME sprint; "cross-sprint: {Abbrev}-S{XX}-{YY}-{##}" for a file from an earlier sprint; or "-"}  <!-- Every Required Context row that cites another task's output is mirrored here with that producer's full Task ID and the prefix its class requires (task-file-and-tracking-requirements.md §9 mirroring table). A same-sprint prior-session read is `cross-session:`, never `cross-sprint:` — the reviewer's Check 038 matches on the literal prefix. Listing the file in Cross-Sprint Refs below does not replace the mirror. -->
**Cross-Sprint Refs:** {list of cross-sprint files in Required Context, or "None"}  <!-- Add only when Required Context cites cross-sprint files (per task-file-and-tracking-requirements.md cross-sprint dependency convention). This field names the FILES; the producer Task IDs still go in Depends On. -->
**Blind To:** {each same-session task number, and each census:<name> or consumes:<name>, whose value or findings this task must not see; or "-"}  <!-- OPTIONAL — a blind judging, spot-check or second-labeller task. Absent or "-" means not blind. The run handler runs a blind task in a fresh task-runner with no Recovery file line and no relayed finding, in every execution mode (handlers/run.md Step 3.2). -->
**Output:** `{path where deliverable should be saved, e.g., Outputs/{Abbrev}-{description}.md}`  <!-- Write each path in its own code span: the runner-return check reads only code-span paths as the declared set, and lint Check 59 reports a path written outside one. This line names every file the task edits plus its report, matching the task's rows in the Sprint Plan Write-Set and the task's part of the Orchestration "Member write-targets" cell; lint Check 59 reconciles the three surfaces, paths and the text attached to each path, because the overlap check reads this line as the task's write set. When the Change-Surface Census section below applies, this line is the union of the census paths the task edits, not the files the design says change. Put each new definition in its home module and name that module here. Never place a definition in another file because its home is off this line (references/verify-caller-before-complete.md §6.2). -->

---

## Objective <!-- REQUIRED -->

{Clear, specific goal for this task - what must be accomplished}

---

## Required Context <!-- REQUIRED -->

| Priority | File | KiB | ~Tokens | Role | Purpose |
|----------|------|----:|--------:|------|---------|
| 1 | {file path} | {K} | ~{X}K | {Role} | {why needed} {⚠ PAGED ≥25K {model}-tok / ⚠ REFACTOR ≥256 KiB — OPTIONAL read-handling annotation, Token Saver only} |
| 2 | {file path} | {K} | ~{X}K | {Role} | {why needed} |
| 3 | {file path} §{X}–§{Y} ({§Y} runs to EOF) | {K} | ~{X}K | {Role} | {why needed} — span row, see the resolution comment below |
| 4 | Grep {family} over {scope} — {N} lines / {B} bytes returned | {K} | ~{X}K | {Role} | {why needed} — command-corpus row, priced from the dry-run below |
| 5 | {this task file's name} | {K} | ~{X}K | {Role} | this task file — self row, measured by the write-back after the last edit |

**Measured:** {writeback:measured_date} by {writeback:measured_command} · {writeback:measured_model} · {writeback:measured_ratio} B/tok

<!-- The footer above names when, how and at what bytes-per-token ratio the rows were priced, so any row can be re-checked. The build write-back (`token_saver.py --scan --write-estimates`) writes it directly under the table and moves its date only when a row cell or the ratio changes. A hand measurement fills it from the `measure_files.py --model {Agent}` output, which prints the ratio. Keep exactly one footer, directly under the table. The footer dates every whole-file and span row the write-back prices. A command row takes its date from its `Dry-run` record. Any other row carries its own date and command. A row whose file does not exist yet carries `(plan-time estimate)` after its role. -->

<!-- Every row needs numbers, not only the Context subtotal (references/task-content-fidelity.md §9.A.2). An em-dash,
     `~?` or blank in a row's KiB or ~Tokens cell fails review, even when the subtotal below is correct.
     The only exception is §9.A.6: a file that only a generator walks gets no row. The generator and its output
     take the rows instead. Measure every file the task itself reads, at any count. -->
<!-- Row-grain measurement (per references/task-content-fidelity.md §9.A.14) — every row's figure is measured
     against the span THAT ROW cites, in a sweep at scaffold close, after all task files exist:
     - Span row (`§X`–`§Y`): resolve BOTH headings in the live file and measure the range they bound. Where the
       last cited section runs to EOF, the span runs to EOF — not to an assumed next heading. Record the
       resolution:   Span resolved {YYYY-MM-DD}: §{X} at :{start} → §{Y} runs to EOF = {N} lines / {B} bytes
       A span covering most of its file is a full read: say `full read` and budget it as one.
       A section row cites `§X–§Y` headings, never a bare `lines N-M` span. The runner locates `§X` with Grep and
       Reads a window bounded by the next heading. The `:{start}` in the record is a cost hint, never an address
       (`references/scaffolding-hygiene.md` §12.1).
     - Command-corpus row: a command's OUTPUT is not a file and no file measurement prices it. Dry-run it once
       at its declared scope and price the returned volume; price each command family as its own row. Record it:
       Dry-run {YYYY-MM-DD}: {family} over {scope} → {N} matched lines / {B} bytes
     - No unmeasured size adjective: `small`, `full (small)`, `read in full`, `scoped`, `brief`, `large` may not
       stand in place of a number in a size cell, a Purpose column, or a Notes for Agent line. The adjective is
       fine beside its measured figure; the adjective without it is a scaffold-close failure. -->
<!-- Every file the Execution Steps or Notes for Agent read, Grep or Edit gets a measured row above, including a prior task's or prior sprint's Recovery.md read for a prerequisite check.
     A block the session Orchestration names for the `Pinned blocks:` line needs no row
     (references/task-content-fidelity.md §9.A.17). A DELEGATED
     later task takes its base from the spawn prompt's `Base commit:` line and never reads Recovery for it
     (references/gate-diff-baseline-pinning.md §8.1). -->
<!-- Delete rows 3 and 4 above when the task cites no span and no command corpus. Keep the self row (row 5): the task file is read in full, so its own size is a read like any other.
     The self row names this task file by its bare file name. The build write-back (`token_saver.py --scan --write-estimates`) prices it from the file's in-memory text and repeats until the byte count stops moving,
     because each rewrite of the row, the subtotal and the header changes the file's own size. A figure written by hand before that run is a placeholder. -->



<!-- OPTIONAL read-handling annotation (Token Saver only): append to a row's Purpose for any file the doctor read-gate scan flagged.
     `⚠ PAGED ≥25K {model}-tok` — over one default Read page (~25K tokens): read with `allow_large` (CLI v2.1.296 or later), pages, or Grep. It does not mean "must be paged". The 2,000-line window is a defensive limit, not a measured harness stop, and `allow_large` is not shown to lift it.
     `⚠ REFACTOR ≥256 KiB` — file is at/over the 256 KiB byte gate; read with `allow_large` (CLI v2.1.296 or later), pages, or Grep, and consider a split or refactor + backlog if it is a core/edited dependency. That is advice, not a gate.
     Both are read-reason flags — NOT resolved by the 1M-exception (the Claude 5 tokenizer trips the page cap on fewer bytes than Haiku 4.5's). -->

**Context subtotal:** ~{R}K (reads — the sum of the ~Tokens column) + ~{O}K (output) + ~{W}K (working) = **~{T}K total**

> [!constraint] The Context subtotal is a strict identity, not a prose estimate
> `sum(Required Context ~Tokens) + output + working` **equals** the header's `**Estimated Tokens:**`, with the addends shown as above. No qualifier may close a gap between the two. When the sum moves, the **header follows** — and the session Orchestration total and the Sprint Plan figure re-roll with it.
>
> A genuine discount — a targeted read, a re-read allowance — is **its own addend carrying a value**, never prose attached to the total. A cohort uplift for a high-divergence cohort (`references/scaffolding-hygiene.md` §10) is an addend in the same way: `+ ~{U}K (cohort uplift: {cohort})`. Reviewer Check 050 searches the subtotal for that label. Proof runs the brief demands are an addend in the same way: `+ ~{P}K (proof runs: {n} {kind} x ~{price}K)`. `references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` §1.23.1 says how to count and price them. "Rounding" covers the ±0.5K a rounded header actually implies. It does not cover a 5% shortfall.
>
> WRONG — the gap is closed by a qualifier that performs no arithmetic:
> ```markdown
> **Estimated Tokens:** ~34K
> **Context subtotal:** ~33.3K reads + ~5.9K output = ~39.2K
> <!-- netted to ~34K by the targeted-read discipline (the open-row extraction is the ceiling, typically less) -->
> ```
> The qualifier reads as a justification while calculating nothing, and 39.2 ≠ 34.
>
> CORRECT — the discount is an addend with a value, so the header equals the sum:
> ```markdown
> **Estimated Tokens:** ~34K
> **Context subtotal:** ~33.3K reads − ~5.2K (targeted-read discount, rows 3 + 5: ~{X}K → ~{Y}K)
>                       + ~5.9K output = ~34.0K total
> ```
>
> **Where a consolidation multiplier applies**, it is an explicit factor on the reads term — `~{R}K reads × {M} (consolidation overhead)` per `references/task-content-fidelity.md` §9.A.5 — and the identity holds with the factor applied. Apply it **once**: a multiplier stated in the formula plus a second allowance folded into `working` double-counts the same overhead.
>
> **Where the output mirrors a table shape**, the output addend declares its column arithmetic, so a reviewer can check N against the Schema Pin: `+ ~{O}K (output: {N} columns × {L} lines + {C} fixed = {lines} lines; {b} bytes per entry measured from {same-shape file}, ÷ {ratio})` per `references/task-content-fidelity.md` §9.A.18.
>
> **Where the output is one row per {entity}**, the addend takes its count from a query run at scaffold time: `+ ~{O}K (output: {N} {entity} rows, counted {date} by {query}, × {b} bytes per row measured from {sample} ÷ {ratio} + {C} fixed)` per `references/discovery-and-exit-criteria.md` §15.4.
>
> **Budget the ceiling, not the hope.** Where a row's cost is a range, the row carries the ceiling. An under-budget task costs nothing; an over-budget one stalls mid-run.
>
> **One formula per task.** If two derivations appear in one file, the file has no single answer and a reader cannot tell which is authoritative. Two derivations can also disagree with each other while landing on the same total — so the totals agreeing is not evidence that either derivation is right.
<!-- Populate KiB/~Tokens with `python "{plugin_root}/scripts/measure_files.py" {files...} --model {assigned Agent} --md` — tokens are measured bytes ÷ the assigned model's bytes-per-token ratio, never lines × a rate. See reference.md Token Estimation Reference for output costs. -->
<!-- Shared-context rule: a file cited by MULTIPLE tasks MUST carry the same measured KiB/~Tokens (from measure_files.py on the live file) in every task — it is a single source of truth, not a per-task guess. -->

**Section Reference Rule (scaffolded plans):** When referencing Execution Inputs, enumerate INDIVIDUAL section numbers with purpose — never ranges.

| Pattern | Acceptable? |
|---------|-------------|
| `EI.md (Sections 2-5)` | **NO** — agent doesn't know which section provides what |
| `EI.md — Section 2 (event types), Section 3 (patterns)` | **YES** — each section annotated with purpose |

### Comparison-Task Coverage Row (Required when the task's deliverable is a comparison or reconciliation)

Where the task's deliverable is a comparison or reconciliation (enumerate discrepancies, reconcile A against B, find drift between a spec and an implementation), the Required Context table MUST carry the reference source's **measured coverage** as its own row — the sample size, the coverage fraction, and the date measured. The brief's framing follows the measurement (per `references/task-content-fidelity.md` §9.A.12 — Size comparison tasks by reference coverage): high coverage → a reconciliation; near-zero coverage → a census with an actionable tail, budgeted for listing volume.

### Change-Surface Census (Required when the task adds a parameter, flag or field, or changes a shared function's side effect)

Run the four searches against the live tree before writing the `**Output:**` line, and record each search with its hits. The Output line is the union of the paths the change edits. A census path left off the line carries a one-line reason. Pin tests also go into Required Context and the test gate, and the task records a base-commit run of them before the first edit. See `references/verify-caller-before-complete.md` §6. When a new option's default differs from its no-op value, also fill the Default blast radius row. See `references/verify-caller-before-complete.md` §7.

| Surface | Search run | Hits | Control | On Output line? |
|---------|------------|------|---------|-----------------|
| Definition site | S1 | {file:line list, or 0} | {hits above, or the control id and its count} | {yes / no — reason} |
| Callers | S2 | {file:line list, or 0} | {hits above, or the control id and its count} | {yes / no — reason} |
| Tests that reach it, including tests that pin the edited artifact's shape | S3 | {file:line list, or 0} | {hits above, or the control id and its count} | {yes / no — reason} |
| Documents and manifests that describe it | S4 | {file:line list, or 0} | {hits above, or the control id and its count} | {yes / no — reason} |
| Default blast radius (only when the new default differs from the no-op value) | S5 | {test groups needing an explicit opt-out; construction sites that ship the change} | {hits above, or the control id and its count} | {yes / no — reason} |

Write each search below the table as a native `Grep` call on its own list line. Never put a search in a table cell. Write alternation as a bare pipe. A row with 0 hits names a control: the same pattern run on one file known to match, with its count. Add one C line for each zero-hit row. A zero counts as an absence only after its control returns a hit. See `references/verify-caller-before-complete.md` §6.

- S1: `Grep pattern='{definition pattern}' path='{definition path}' output_mode='content'`
- S2: `Grep pattern='{call pattern}' path='{production path}' output_mode='content'`
- S3: `Grep pattern='{symbol}|{pin helper or pin test class}' path='{test path}' output_mode='content'`
- S4: `Grep pattern='{old behaviour wording}' path='{documents and manifests path}' output_mode='content'`
- S5: `Grep pattern='{type name}\(' path='{tests and production path}' output_mode='content'`
- C1: `Grep pattern='{pattern of the zero-hit row}' path='{one file known to match}' output_mode='count'`

### Schema Pin <!-- CONDITIONAL — required when the task touches DB writes -->

When this task emits SQL touching `{table_name}`, include a Schema Pin block per `references/schema-pin-requirement.md` §3:

```
**Schema Pin** — {schema_file}#{section}
{verbatim DDL slice — CREATE TABLE + relevant ALTER TABLEs, in its own fence marked sql}
Live as of: {YYYY-MM-DD}
```

Missing Schema Pin for SQL-emitting tasks = BLOCKER at `/planwise review`.

> [!constraint] No `~?` Placeholders in Token Estimates
> WRONG: `**Estimated Tokens:** ~?K` or `Est. Tokens: ~?`
> CORRECT: Compute bottom-up estimate per `references/task-content-fidelity.md` §9.A.2 + §9.A.3 token rate band. Final estimate MUST be a concrete integer.

> **In DELEGATED sessions:** These files are read by the **subagent**, not the orchestrator. The orchestrator reads only plan files and passes this task's content to the subagent prompt. See the Orchestration's Execution Strategy for the declared mode.

---

## Execution Steps <!-- REQUIRED -->

1. {Step 1 - specific action}
2. {Step 2 - specific action}
3. {Step 3 - specific action}

> [!constraint] A Brief That Prescribes a Deferred Tool States the Invariant and a Scoped Fallback
> A deferred tool may not load in the dispatched runner. A step that names such a tool, for example `NotebookEdit`, states the invariant the tool protects: this literal, in this location, nothing else changes. The step names the tool as preferred. It permits a scoped fallback script that asserts one occurrence before the edit and exactly one changed unit after it. A runner that takes the fallback returns the deviation as a `KEY_FINDINGS` bullet. A sequential runner also writes it in Recovery `## Key Findings`. In a parallel layer, the orchestrator copies it there. The run handler's closeout carries Key Findings into the session Summary's `Context Notes`. When the sprint has a Sprint Signoff, its author copies each such deviation into `## Sign-off Notes`. A Success Criterion quotes the invariant, never "N tool calls".
>
> WRONG — the brief names the tool and gives no sanctioned path when it does not load:
> ```
> Step 3: Use NotebookEdit to change the threshold in cell 7.
> Criterion: 1 NotebookEdit call made.
> ```
> CORRECT — the invariant, the preferred tool, and a scoped fallback with its two assertions:
> ```
> Step 3: Invariant: the literal 0.75 in cell id a1b2 becomes 0.80, and nothing else changes.
>         Preferred: NotebookEdit. Fallback: a script scoped to cell a1b2 that asserts one
>         occurrence of 0.75 before the edit and exactly one changed cell after it.
>         A fallback run returns a KEY_FINDINGS bullet, and Recovery Key Findings records it.
>         Closeout carries Key Findings to the Summary's Context Notes. A Sprint Signoff's
>         author copies the deviation into Sign-off Notes.
> Criterion: cell a1b2 reads 0.80 where it read 0.75, and no other cell changed.
> ```

### Cross-Sprint Prerequisite Grep Gate (Required when this task edits a file already edited by a prior sprint)

When this task edits a file that an earlier sprint of the same plan also edited (per the Sprint Plan's `## Cross-Sprint File Touches` section), Step 1 MUST be a grep gate that verifies the prior sprint's delta marker is present in the file. The gate makes the cross-sprint dependency mechanical: the executor cannot proceed against an outdated baseline.

```
# Step 1: Cross-sprint prerequisite — verify {prior-sprint-task-id} delta landed
Grep  pattern='{prior-delta-marker}'  path='{path/to/cross-sprint-file.ext}'  output_mode='count'
# Expected: ≥1 (marker inserted by {prior-sprint-task-id}). If 0 → HALT, prior sprint incomplete.
```

Authoring rules:

- `{prior-delta-marker}` MUST be specific enough to disambiguate the prior delta from unrelated content (e.g., a row anchor, a named callout, a unique identifier — not a generic word).
- The HALT message MUST name the specific prior-sprint task ID so the executor knows which sprint is incomplete.
- If multiple prior sprints touched this file, the gate runs once per prior delta — each with its own grep + HALT pair.
- The gate is Step 1 (before any read of the file's "Current state" anchor) — anchor reads against an outdated baseline produce false matches that mask the real defect.

Missing prerequisite grep gate when the Sprint Plan declares a Cross-Sprint File Touch for this file = BLOCKER at `/planwise review`.

**When the two sprints have NO declared ordering**, there is no "prior" delta to gate on, and the gate above cannot be authored as written. That case is more dangerous, not exempt: emit the gate into the first writing task of BOTH sprints, and write it to accept either observed state rather than to HALT on absence.

```
# Step 1: Co-writer state — {other-sprint-task-id} also edits this file, no ordering declared
Grep  pattern='{co-writer-delta-marker}'  path='{path/to/shared-file.ext}'  output_mode='count'
# 1 → the co-writer landed first. Edit ON TOP of its delta; do NOT re-baseline from the EI anchor.
# 0 → this task is first. Record that in Recovery, and do NOT whole-file Write this file.
```

**A shared file also needs a co-writer content assertion, not only a diff count.** A path-scoped diff verifies the presence of *this* task's edit and can never show the absence of *another* writer's loss — it is the right discipline aimed at the wrong question, so applying it more rigorously does not close the gap. Any task editing a file another task also writes therefore adds, to its Verification Commands, a content grep for a literal the co-writer authored (or that literal's documented absence when this task ran first), alongside its diff count.

```
# After: this task's own delta landed AND the co-writer's delta survived
Grep  pattern='{this-task-delta-marker}'  path='{path/to/shared-file.ext}'  output_mode='count'   # expect: 1
Grep  pattern='{co-writer-delta-marker}'  path='{path/to/shared-file.ext}'  output_mode='count'   # expect: the value Step 1 observed
```

Never whole-file `Write` a file listed under `## Cross-Sprint File Touches`. A targeted `Edit` applies against the file's current content, so a disjoint-region edit landing second preserves the first; a whole-file write silently discards it. Stage this file by explicit path at closeout, so a co-writer's uncommitted change is not swept into this sprint's commit and misattributed.

**Mapping Disambiguation:** When a task creates X→Y mapping logic (enum→domain, type→template, event→category), include either:
- A complete mapping table in the task file, OR
- Explicit decision rules with fallback (e.g., "if X matches pattern A → Y1; else → default")

Never leave many-to-many mappings for the agent to infer.

**Interface Consumption:** When a task's input is another module's data model (e.g., reads `ClassifiedChunk` or `HookDetectionResult`), include a field mapping showing which fields are consumed and how:

| Input Field | Used For |
|-------------|----------|
| {field_name} | {how it is used in this task} |

### Field Mapping (Required for MERGE/upsert tasks)

When this task emits MERGE or upsert SQL, include a Field Mapping subsection with Row↔DDL alignment per `references/verify-before-cite.md` §9.B.8:

| Source Field | DDL Column | Type Cast | Default | Notes |
|--------------|------------|-----------|---------|-------|
| `{source_field_name}` | `{ddl_column_name}` | `{type}` | `{default}` | {1-line note} |

Missing Field Mapping for MERGE/upsert tasks = BLOCKER at `/planwise review`.

### USED-Helper Enumeration <!-- CONDITIONAL — required when copying helpers from reference modules -->

When this task copies helpers from a reference module, explicitly enumerate USED helpers and NOT-USED helpers per `references/verify-before-cite.md` §9.B.7:

**USED helpers** (will be invoked in this task):
- `{helper_name_1}` — {1-line purpose}
- `{helper_name_2}` — {1-line purpose}

**NOT-USED helpers** (in the reference module but NOT invoked):
- `{helper_name_3}` — {why not used}

Ambiguous copy-paste of helpers without enumeration = BLOCKER at `/planwise review`.

---

## Expected Output <!-- REQUIRED -->

{What the subagent should produce - be specific about format and content}

**Field Source Rule:** Every declared Expected Output field names the Required Context row that supplies it. A field with no such row needs one of two repairs. Either the task carries a Permitted Commands line with the full derivation invocation, or the Required Context is corrected. See references/agent-orchestration-delegated.md §1.8.2 for the mechanism.

<!-- Column-enumerating output: a line figure states its column term, for example `{N} columns × {L} lines + {C}` (references/task-content-fidelity.md §9.A.18). A one-row-per-{entity} output states its measured count and pre-declares `-Part-{N}-` files when the addend crosses ~22,000 tokens (references/discovery-and-exit-criteria.md §15.4). -->

<!-- Structure-as-checklist + template pointer: when this task's output is consumed
     structurally by a named downstream task (an aggregator reading a named section, a
     script parsing headers, a table cell read by column position), point at a template file
     rather than inlining the shape, and list every required heading and table-column header
     here as an explicit checklist. State that the post-dispatch acceptance step greps the
     produced file for these headings/columns before accepting it. -->

**Required headings:** <!-- one literal label per line, copied byte for byte into the output. A fan-out task lists the labels, never only their count and meaning, so every output of one layer carries one label set. -->
- `{## Heading 1}`
- `{## Heading 2}`

**Sweep counts:** <!-- sweep tasks only: a task that finds and corrects every occurrence of a pattern -->
found {run:sweep_found} · corrected {run:sweep_corrected} · left {run:sweep_left}, each left occurrence as `{run:sweep_location} — {run:sweep_reason}`

### References Moved That May Now Be False (Required when the task moves or splits text)

Where the task moves, splits or relocates text (a module split, a file move, a section relocation), the output MUST carry a short slot named "references I moved that may now be false". List each comment, docstring or prose pointer the task moved but did not fix, in the form `{symbol or location} — "{quoted text}" — {why it may now be false}`. Write `none` when there are none. A blank slot reads as work not done.

The later stale-reference sweep task lists this slot in its `## Required Context` and seeds each entry as a candidate, in addition to its own search terms (per `references/dispatch-edit-surface-sweep.md` §11). Route the entries through the Recovery file's `## Cross-Task Coordination Flags` table, with the sweep task as the Downstream Consumer.

---

## Verification Commands <!-- CONDITIONAL — required if task touches code, tests, or schemas -->

**Working directory:** `.` (repo root; the default)

**Paste-ready blocks.** When a step gives the runner a fenced block to paste into a file as written, put the marker `<!-- paste-ready: <target path> -->` on its own line directly above that fence, with the file's path in the slot. A marker and its fence inside one callout level also count. The gate linter then runs every gate on that target against the block (Check 67). It pairs the block with each After and exit-criterion gate in the same task file whose first stage is `grep` and reads the path. A gate with no parseable expectation, a gate whose note carries WRONG, and a gate that starts with `rg` get no finding. A gate that the block alone already fails is an ERROR, because correct work then fails it. Before gates are not paired, because they describe the tree before the block lands. When the step inserts the block, a gate whose `pre-edit:` value plus the block fails its expectation is a WARNING. When the step writes the target whole, mark each gate on it with a non-integer `pre-edit:` value, such as `pre-edit: replaced`, and the WARNING is skipped.

> [!verify] Before / After Commands
> **Before:**
> ```
> {cmd_before_1}   # e.g., {lint-cmd} on changed files
> {cmd_before_2}   # e.g., wc -l on {plan_path}/{Session}/Outputs/{Report}.md
> ```
> **After:**
> ```
> {cmd_after_1}    # e.g., {lint-cmd} on files from { git diff --name-only <base-sha> -- <paths>; git ls-files --others --exclude-standard -- <paths>; } | sort -u (expect: pass)
> # pre-edit: {measured value} → expect {post-edit expectation}
> {cmd_after_2}    # e.g., {test-cmd} on this task's own test files plus the repo-wide guard tests that scan its write directory (Grep the test folder for the directory name) — never the whole suite per task
> # pre-edit: {measured value} → expect {post-edit expectation}
> {cmd_after_3}    # e.g., {test-cmd} on the touched module, or wc -l on {plan_path}/{Session}/Outputs/{Report}.md
> # pre-edit: {measured value} → invariant: {value}   (mark invariant only if this gate must NOT move)
> ```
> If one of the three command types (connectivity/precondition, lint/format, exec/smoke)
> does not apply to this task, replace that type's `{cmd_after_N}` line above with
> `<!-- NEEDS-COMMAND -->` so the gap stays visible at review time — never leave the line blank.
> Every `{cmd_after_N}` line carries the `# pre-edit: {value} → expect {expectation}` annotation
> immediately beneath it (or `→ invariant: {value}` for a preservation gate) — see the constraint
> below.
>
> Run each new command now, once, against the working tree. Check 66 compares a Before
> expectation, and Check 7 reads `baseline:`. A producer counts for a gate only when it, or one
> up its `**Depends On:**` chain, names a file the gate reads on its `**Output:**` line. With no
> such producer, a different observed value means the expectation is wrong: correct the
> `expect:` or `baseline:` value itself, and write an After gate's observed value after
> `pre-edit:` (Checks 2 and 66). With such a producer, keep a value that carries its edits
> forward as written. Checks 7 and 66 then report a contradiction as a WARNING, not an ERROR. It also
> does so when a `**Depends On:**` entry resolves to no task file.
> A gate over a file this task creates reads `no such file`, never `n/a`, so run it once on a scratch file that holds the intended line.
> Then write `control (sample '{the intended line}'): {value}` beside `pre-edit:`, as `references/gate-pre-edit-baseline.md` §10.1 and Check 2 require.
>
> Every After gate reports its Actual beside its `expect`, a plain count-equality gate included.
> When Actual contradicts `expect` per the operator, the verdict is FAIL or `[UNCERTAIN]`, never PASS.
> A gate that could not run is `[UNCERTAIN]` with the exact command and error.
> The reported Actual comes from a run after the last edit to any Output.
> See `references/gate-verdict-contract-and-adjudication.md` §5, §5.1 and §5.2.

### Per-File-Type Commands

| File Type | Verification Command (example) |
|-----------|--------------------------------|
| `.py` | `{per_type_lint_cmd} {run:py_path}` |
| `.ipynb` (notebooks) | `{run:notebook_exec_cmd} {run:ipynb_path}` |
| `.sql` | `psql -f {run:sql_path}` (or `{run:sql_driver_cli} -f {run:sql_driver_path}`) |
| `.{run:other_ext}` | `{run:other_cmd}` |

Run a lint command that takes no file path, such as a build, without the path on the `.py` row.

> [!practice] Connectivity Precheck Placement
> When the task requires network/DB connectivity, the connectivity precheck command MUST appear in the **Before** block (not inline in Execution Steps).

> [!practice] A Command Over the Foreground Ceiling Carries a Poll and a Stall Rule
> A command expected to run longer than the 600000 ms foreground ceiling carries two comment lines beneath it:
> ```
> {long_cmd}   # runs in the background
> # poll: {progress-probe} every 60-90 s
> # stall: halt and report after two consecutive polls with no advance
> ```
> The progress probe MUST NOT depend on the job. A row count and a latest timestamp over an audit table qualify, and a line in the job's own log does not. See `references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` §1.27.2.

> [!constraint] Every Verification Command Names Its Owner
> Each command in the Before/After blocks MUST name its owner — **runner** or **orchestrator** — the one who runs it. An unattributed command that mutates the artifact it checks is the specific shape that invites a double execution: both the runner and the orchestrator may run it, and a mutating check run against a file the runner still owns produces a two-writer measurement that is indistinguishable from a settled one.

> [!constraint] Every Verification Commands Block Declares Its Working Directory
> The `**Working directory:**` line above the block names the one directory every command runs from. It defaults to `.`, the repo root. Write every plan-internal path from that base, as `{plan_path}/{Session}/Outputs/{Report}.md`. A block that mixes a repo-root tool path with a bare `Outputs/` or `../` path has no base that satisfies both. Part of it fails on every run, and the failure reads as the work failing. Check 34 of the gate linter flags that mixed shape. It also flags a path that does not resolve from the declared base, which catches a `../../X` written for `../../../X`.
>
> WRONG — one block, two bases, and no declared directory:
> ```
> .venv/Scripts/python.exe -m ruff check src/app.py
> wc -l Outputs/{Report}.md
> test -f ../{Abbrev}-S{XX}-Sprint-Plan.md
> ```
> CORRECT — one declared base, and every path written from it:
> ```
> **Working directory:** `.`
> .venv/Scripts/python.exe -m ruff check src/app.py
> wc -l {plan_path}/{Session}/Outputs/{Report}.md
> test -f {plan_path}/{Abbrev}-S{XX}-Sprint-Plan.md
> ```

> [!checklist] Every Verification Command, Before It Ships
> - [ ] 1. The command quotes or references the criterion it implements.
> - [ ] 2. The command states its population scope whenever that scope is narrower than the file it reads.
> - [ ] 3. The command carries a concrete expected value or an explicit formula.
> - [ ] 4. The command's target exists when the block runs.
> - [ ] 5. Where a comment or criterion names N members, the match set provably covers all N, never a representative subset. Write the set as a one-row-per-member table that the command counts.
>
> Point 5 is the one that fails silently. A comment that says "nine URLs" beside a pattern with a `{type}` placeholder can expand to 13 URLs, and the runner then reports N/N against the wrong N. Expand every placeholder, count the members the expansion reaches, and compare that count with the number the comment names. See `references/gate-input-set-and-compared-window.md` §16 and Reviewer Check 110.

> [!constraint] Diff-Derived Verification Commands Are Baseline-Scoped
> Any command in the Before/After blocks whose input is `git diff` MUST be scoped to a
> recorded `{ABBREV}_S{NN}_BASE` — never a bare `git diff`, `git diff HEAD`, or
> `git diff --name-only` with no operand. Path-scope with `-- <paths>`, never
> `| grep <path>`: the piped form reads the whole tree, so a sibling sprint's concurrent
> work trips the gate as if it were this sprint's own edit. Every `--name-only` scope,
> list or count gate also joins the untracked files, because `git diff <commit>` lists
> tracked paths only and never shows a new file the task has not staged. The baseline itself is
> recorded once — by the sprint's first task that touches the repo, in Recovery Key
> Findings, before that task's first edit — behind a clean-scope precondition
> (`git status --porcelain -- <write paths>` empty, else HALT). A later task takes the
> base from its spawn prompt's `Base commit:` line, proves it with
> `git -C <repo> cat-file -e <sha>^{commit}` before its first diff gate, and never reads
> it back from Recovery. See
> `references/gate-diff-baseline-pinning.md` §8 for the full rule; this block states the
> requirement, the reference carries the doctrine.
>
> WRONG — no operand, so the command reads the entire working tree:
> ```bash
> git diff plugins/… | grep -E '<pattern>'   # expect empty
> ```
> CORRECT — scoped to the recorded base and to this sprint's own paths:
> ```bash
> git -C <repo> cat-file -e <base-sha>^{commit}   # exit 0: the base resolves
> git -C <repo> diff <base-sha> -- <paths> | grep -E '<pattern>'   # expect empty
> { git -C <repo> diff --name-only <base-sha> -- <paths>; git -C <repo> ls-files --others --exclude-standard -- <paths>; } | sort -u   # printed: the files the diff spans
> { git -C <repo> diff --name-only <base-sha> -- <paths>; git -C <repo> ls-files --others --exclude-standard -- <paths>; } | sort -u | wc -l   # expect exactly N
> ```
> Type `<base-sha>` as the recorded `{ABBREV}_S{NN}_BASE` value, never as a shell variable.
>
> See `references/gate-diff-baseline-pinning.md` §8.5 for the canonical diff-gate block.

> [!constraint] Anchors and Rewrites Name the Write-Set
> Other sessions and the user may write to the same repository. A whole-directory anchor then fails on files this plan never touched.
>
> - Name the plan's own files in every count anchor and diff gate. Never write `pytest {dir}` or `git diff $BASE -- {dir}` when the plan owns only some files in `{dir}`.
> - A task that rewrites or splits a file runs `git -C <repo> status --porcelain -- <those files>` as its first command. A non-empty result is a HALT to surface. The runner never merges it.
> - After a mid-session user commit, re-derive the expected `git status` lists of later gates, because they shrink.
> - Stage by name, so scratch output stays out of commits.
>
> The orchestrator classifies foreign dirt after each dispatch (`references/agent-orchestration-delegated.md` §1.4).
>
> WRONG — the anchor counts a whole directory:
> ```bash
> pytest tests/adapters -q   # expect 54 passed
> ```
> CORRECT — the anchor names the files this plan owns:
> ```bash
> pytest tests/adapters/test_<owned>.py -q   # expect the owned file's measured count
> ```

> [!constraint] A Live-Tree Figure Is a Census Placeholder
> A figure a gate or step asserts about the live tree (a file count, a split boundary, a scan-set size, a line number, a line-ending tally) MUST be a `{census:<name>}` placeholder that names a row of the session orchestration file's Session Start Census. A bare literal is a claim about one tree at one moment, and the tree can move between the scaffold and the dispatch. The `# pre-edit:` annotation keeps the scaffold reading with its artifact, commit and date. The runner substitutes the value from its spawn prompt's `Census:` line and never reads it from Recovery. Put the placeholder in the trailing annotation where possible: a `{...}` token inside the command text makes `scripts/lint_verification_gates.py` treat the line as a placeholder and skip its checks. The dirty-path count of a "writes no path under X" gate is not a live-tree figure for this rule, because another session moves it on a shared tree. Write that After item as an orchestrator return check that names X and the task's possible write set, and point it at `references/verify-before-cite.md` §9.B.24 item 4.
>
> WRONG — the scaffold-time count is a literal the gate asserts at dispatch:
> ```bash
> <count command over references/*.md>   # expect 104
> ```
> CORRECT — the scaffold reading is recorded, and the expectation is the census row:
> ```bash
> <count command over references/*.md>   # pre-edit: 104 (references/*.md at <sha>, <date>) -> expect {census:ref_count}
> ```

> [!constraint] Every Before/After Gate Records Its Measured Pre-Edit Value
> Each command in the Before/After blocks MUST carry an inline annotation recording the value
> it measured **against the live pre-edit tree**, immediately beside the expectation it is meant
> to contradict — never inferred from intent, memory, or a sibling gate. A gate whose recorded
> pre-edit value already satisfies its post-edit expectation is vacuous by construction: it
> passes with zero work done, so it cannot answer whether the work happened, and MUST be
> rewritten before it ships — not relaxed, not shipped with a caveat. A gate asserting a value
> must NOT move (a count a refactor must preserve, a block that must survive untouched) is
> exempt from this finding, but only when marked `invariant:` in place of `expect` on the
> annotation line — an unmarked gate whose pre-edit value already satisfies `expect` is not
> exempt, whatever the surrounding prose claims. See `references/gate-pre-edit-baseline.md`
> §10 for the full doctrine; this block states the requirement, the reference carries the rule.
> The same annotation sits beside an exit-criterion gate, and beside a Success Criteria row that
> states an expectation over a command or a native `Grep` or `Glob` call (lint Check 2).
> A per-task gate measures the files its task touches. Measure a whole-suite or whole-repo
> baseline once per plan and reuse it with its tree identity recorded. See
> `references/gate-pre-edit-baseline.md` §10.1.1.
>
> WRONG — the expectation stands alone; nothing records what the value was before the edit:
> ```bash
> grep -c '{token}' {file}   # expect >=1
> ```
> CORRECT — the measured pre-edit value sits inline, immediately beside the expectation:
> ```bash
> grep -c '{token}' {file}
> # pre-edit: 0; control (sample '{the line the task adds}'): 1 → expect >=1
> ```

---

## Success Criteria <!-- REQUIRED -->

- [ ] {Measurable criterion 1}
- [ ] {Measurable criterion 2}
- [ ] Discharges sprint criterion {n}: "{verbatim quote}" -- measured by {gate} <!-- OPTIONAL: add this line only when the task discharges a sprint criterion. The named gate measures the criterion's own comparand, population and operator. See references/gate-anchor-outcome-set.md §10.11 -->

### Verbatim-Copy Line-Count Range (Required when task copies verbatim content from an EI section)

When the task instruction is "copy verbatim from EI §X" (or equivalent), the `wc -l` smoke-check range MUST be computed against the EI's marked verbatim body block only — NOT the surrounding EI section, which typically embeds scaffolding metadata (Substitution Log, EI-only headers, EI-only Notes) the task instructions strip from the written file. Tolerance band ±3-5 lines for renderer differences; a 10%+ delta is NOT a smoke pass. See `references/ei-citation-and-token-reconciliation.md` §8.2.

Example success-criteria phrasing:

- [ ] File line count is ~{body-block-min}-{body-block-max} lines (marked body block only — excludes EI Substitution Log, EI-only Notes, EI-only headers)

EI-section-length estimates for verbatim-copy tasks (instead of body-block estimates) = BLOCKER at `/planwise review`.

### Measured Output-Size Gate (Required when the Output line names a markdown file)

- [ ] Each markdown file this task writes lands OK on all three Read gates: `python "{plugin_root}/scripts/measure_files.py" {size_gate_files}` exits 0 and prints `0 WARN, 0 OVER`. Measure an existing file before the first edit: one that already reads `WARN` or `OVER` passes when its level does not get worse. Leave a file the task deletes or renames away off the command. <!-- lint Check 32, references/verify-before-cite.md §9.B.8. The render writes the paths, and drops this section for a task that writes no markdown file. -->

---

## Notes for Agent

{Special instructions, edge cases, or context the agent needs}

<!-- Anticipated-breach prompt: if this task's work predictably collides with a binding
     rule — a file already near a size limit, a change that would push a module across a
     layering boundary — name the collision and the required halt-and-report instruction
     here explicitly. A brief that anticipates the breach routes it; a brief that is silent
     leaves the runner to decide. -->

**DELEGATED retry-limited error recovery:** When this task runs as a delegated task-runner subagent, retry a failed step up to 3 times before reporting BLOCKED in the Recovery file (per `handlers/run.md` Self-Correction Pattern — never loop indefinitely).

---

## Pre-Known Cross-Task Coordination Flags <!-- OPTIONAL -->

<!-- Include when an upstream session, or this session's flag preflight, routed a coordination
     flag to this task. Omit the section when no flag was routed. A flag that contradicts an
     Execution Step, a Success Criterion or the Output line above is a structural finding for
     the orchestrator to raise before dispatch, not an instruction for the runner to follow.
     Keep the `Flag {n} from {source-task-id}` lead of each bullet verbatim, because the flag
     preflight script matches it when the observation is reworded. -->

- **Flag {n} from {source-task-id}** (routed {YYYY-MM-DD}): {observation} → {recommended action}

---

## Plan-Specific Sections <!-- OPTIONAL -->

Write any section that no heading above covers here, as an `###` H3. Never add it as a new `##` H2 elsewhere in this file, and draft one `idea` feedback draft for each new H3 heading (see `references/feedback-drafting.md`).

### {Section Heading}

{content}
```

---

## Naming Convention

**Pattern:** `{Abbrev}-S{XX}-{YY}-{##}-{Agent}-{TaskName}.md`

| Part | Description | Example |
|------|-------------|---------|
| `{Abbrev}` | Plan abbreviation | `PI` |
| `S{XX}` | Sprint number | `S01` |
| `{YY}` | Session number | `01` |
| `{##}` | Task number (two digits) | `01`, `02`, `03` |
| `{Agent}` | Agent type | `Haiku`, `Sonnet`, `Opus` |
| `{TaskName}` | Short name (PascalCase) | `ValidateSchema`, `GenerateEntity` |

**Example:** `PI-S01-01-02-Sonnet-GenerateEntity.md`

---

## Agent Selection Guide

| Use | When Task Involves |
|-----|-------------------|
| **Haiku** | Lookups, counts, file search |
| **Sonnet** | Code generation, implementation, refactoring |
| **Opus** | Architecture decisions, trade-offs, complex analysis, grading work against its requirements |
