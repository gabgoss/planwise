# Handler: /planwise plan — Scaffolding Workflow

**Loaded by:** [`handlers/plan.md`](plan.md) Step 0, when Scaffolding mode is detected.

**When:** A Meta-Plan Discovery phase produced Consolidated Context parts, and you need to create the Execution Plan from those parts.

**Input:** `Meta-{Abbrev}/Outputs/{Abbrev}-Consolidated-Context-Part-{N}-{Topic}.md` files

## Scaffolding Step 1: Read Consolidated Context Parts

**Empty-set branch:** Glob `{Abbrev}-Consolidated-Context-Part-*.md` in `Meta-{Abbrev}/Outputs/` first. If it finds zero parts, output no Scaffolding block. Return to the **Scaffolding precondition** in `handlers/plan.md` Step 0, which routes to Standard.

**CONFIRM block (per `references/scaffolding-hygiene.md` §1):**

Before reading Consolidated Context parts, output the Scaffolding context confirmation:

> [!template] Scaffolding Context Confirmation
> ```
> CONTEXT LOADED — SCAFFOLDING MODE
> Workflow: Scaffolding (Execution Plan from Discovery outputs)
> Route: Scaffolding ({n} Consolidated Context parts in Meta-{Abbrev}/Outputs/)
> Source Meta-Plan: Meta-{Abbrev}/
> Plugin references loaded: {list of loaded conditional refs}
> Consolidated Context Parts detected: {list of part filenames}
> Next Action: Read all parts and design sprints from Scope: fields
> ```

<!-- AUTO-MODE: critical -->
Use `AskUserQuestion`: "Confirm Scaffolding mode for this plan?"
(Auto-default: proceed.)

Then proceed with the original steps below.

1. Find all `{Abbrev}-Consolidated-Context-Part-*.md` files in `Meta-{Abbrev}/Outputs/`
2. **Ratification check.** Grep the `**Scope:**` line of every part before you read a part in full. The check applies when a value reads `sprint` or `reference`. An older part, with free text or `Cross-sprint reference` there, is exempt and scaffolds as before. Both conditions must hold:
   - `python -B "{plugin_root}/scripts/lint_context_part.py" --config "{planwise_root}/config.yaml" --stage ratified --meta-dir "{meta_dir}"` exits 0, where `{meta_dir}` is the path of `Meta-{Abbrev}/`
   - The ratification gate reads `RATIFIED` in the `## User-Action Gate` table of the Recovery file of the Discovery session that holds the closing task

   When either one fails, stop and build nothing. Print the lint's findings or the state of the gate, and tell the user the way out:
   - The gate does not read `RATIFIED`: finish the Discovery run with `/planwise run`
   - The gate reads `RATIFIED`, but the lint reports a finding: the parts or the lint changed after the ratification, so the user must ratify them again. Offer three edits of that Recovery file, and make them only when the user agrees: the `ratification` row back to `OPEN`, the closing task back to `PENDING`, and `**Session Status:**` back to `IN_PROGRESS`. Then the user runs that session's Orchestration with `/planwise run`
3. Read EVERY part completely -- each part has a `Scope:` line in its header and a `What This Enables` section. `Scope: sprint` feeds the one sprint that the part's `**Sprint:**` line names. `Scope: reference` feeds no sprint of its own. An older part names its sprint in the Scope value, or reads `Cross-sprint reference`
4. Note: Part headers contain cross-references between parts
5. Read Tier 1 raw task outputs from `Meta-{Abbrev}/Sprint-XX-Discovery/Session-YY-*/Outputs/` and Tier 3 final consolidated layer (if produced). Tier 2 Consolidated Context Parts (above) are the primary input; Tier 1 + Tier 3 supply detail that Tier 2 shed. See Step 4.5 for the binding extraction rules.

## Scaffolding Step 2: Determine Plan Details

From the user's prompt or by asking:
- **Abbreviation:** Same as the Meta-Plan's abbreviation (e.g., `GCW`)
- **Root:** `{plans_dir}/{PlanName}/Exec-{Abbrev}/` (resolved from config.yaml)
- **Scaffold folder:** Always create `{plans_dir}/{PlanName}/Scaffold-{Abbrev}/` to maintain the three-phase convention (`Meta-{Abbrev}/`, `Scaffold-{Abbrev}/`, `Exec-{Abbrev}/`), even when scaffolding is done inline in the same session as planning
- **Sprints:** One sprint for each part with `Scope: sprint`, and one for each older part whose Scope value names a sprint
- If stale `Exec-{Abbrev}/` files exist from a placeholder, **delete them first**

## Scaffolding Step 3: Design Sprints from Parts

Map each Consolidated Context part that feeds a sprint to that sprint. The part's `**Sprint:**` line, or the Scope value of an older part, and its `What This Enables` section define that sprint's work.

**Rules:**
- Parts with `Scope: reference`, or with `Scope: Cross-sprint reference` in an older part, are NOT sprints -- all sprints refer to them
- Parts with `Scope: sprint` become sprints, and so does an older part with a specific scope (e.g., "Schema Implementation Sprint")
- Sprint ordering follows dependency logic (schema before registration before queries)
- The user may suggest a sprint structure -- respect it but validate against part content
- A sprint whose part adds or widens a branch that can delete, overwrite, migrate, prune or sweep user data or user customizations gets the three tasks of `references/destructive-change-requirements.md` §10.13, with their Depends On edges, estimates and `User-Action Gate`, in the session §10.13 places them in. Add them here, before Step 3.5 fixes the fan-out inputs, so their task ids reach the spec and the scaffolders

**Global Source Map:** If using global numbering for source specs (recommended for multi-sprint plans), add a Global Source Map table to the Master Plan. This table assigns each spec output a global number and shows which sprints use it. Build the map in this step, before Step 4 and before any fan-out dispatch. Every sprint's EI cites a mapped source under the Global Source Map's number. See the [scaffolding master plan template](../templates/scaffolding-master-plan.md) for the table format.

## Scaffolding Step 3.5: Choose Inline or Fan-Out

This step decides whether Steps 4 and 5 run in this session (inline) or dispatch the three scaffolding agents (fan-out). Apply it once, after Step 3 settles the decomposition and before Step 4's Write CONFIRM.

**The rule.** Fan out when `inline_estimate > practical_session_limit`, where `inline_estimate = 2 × S_src`.

| Input | Value | Source |
|---|---|---|
| `S_src` | summed Tier 1-3 source tokens over every sprint | `python "{plugin_root}/scripts/measure_files.py" {every Tier 1-3 file}`, never a byte count or a guess |
| factor 2 | each source is read once and written back as Execution Input plus Deferred log | Step 4.5: retention ≥ 95 % passes, so reads plus writes are at least 1.95 × `S_src`, rounded to 2 |
| `practical_session_limit` | 400,000 on a 1M window, 100,000 on a 200K window | `references/session-context-budget.md` §5. Read the window from `config.yaml` `context.context_window`, never a hard-coded number |

**Compute it with the script.** Never work out the totals, a sprint's fit or the scaffold units by hand. Run `python "{plugin_root}/scripts/scaffold_confirm.py" --config {planwise_root}/config.yaml` with the decomposition on standard input, so no file is written before the CONFIRM. A sprint's `primary` and `reference` lists are its source paths by `source_map` scope, as defined below. `next` is the first plan file to write:

```
{"plan": "<name (ABBREV)>", "next": "<path>", "sprints": [{"id": "S01", "primary": ["<source>"], "reference": ["<source>"], "sessions": [{"id": "01", "tasks": 3}]}]}
```

It prints Step 4's block, with the `FAN_OUT:` line and, on a fan-out pass, the `AGENT_FIT:` and `SCAFFOLD_UNITS:` lines. After a `split` verdict, split that sprint and run it again. To take the fan-out path at or below the threshold, on the user's request, add `--force-fan-out`. The `FAN_OUT:` line then ends `fan-out (forced)`.

**The number.** On a 1M window the pass fans out when `S_src` exceeds **200,000 tokens** (400,000 / 2). On a 200K window it fans out when `S_src` exceeds **50,000 tokens** (100,000 / 2).

**The estimate is a floor.** `2 × S_src` omits the plan files the pass writes and the templates it reads. A pass just under the threshold can still exceed the limit, so record the floor, never a claim that the pass fits.

**Per-agent fit.** Each extractor must also fit one session: `2 × S_src(sprint) + overhead < practical_session_limit`. The overhead is the start cost measured in the config, or 54,000 and the word `assumed` when nobody measured one. `S_src(sprint)` is the measured sum of that sprint's primary and reference `source_map` rows. One sprint's sources stay under `(practical_session_limit - overhead) / 2` tokens. For the assumed value only, that is 173,000 on a 1M window and 23,000 on a 200K window. Split a sprint over that bound here, before any dispatch. A split cannot help when the reference rows alone reach the bound. Keep that sprint, print `over`, and let the user decide at Step 4's question. On a fan-out pass, require one line per sprint in Step 4's Scaffolding Write Confirmation block:

```
AGENT_FIT: {sprint id} S_src=<n> estimate=<2n+overhead> (overhead <overhead>[ assumed]) limit=<practical_session_limit> -> fits | split | over
```

**Print the verdict.** Write this line into Step 4's Scaffolding Write Confirmation block. The gate is that block's user confirmation, which shows the line beside the file count:

```
FAN_OUT: S_src=<n> inline_estimate=<2n> limit=<practical_session_limit> -> fan-out | fan-out (forced) | inline
```

**At or below the threshold, stay inline,** unless the user asked for the fan-out path (`--force-fan-out`). Inline scaffolding stays fully supported. Steps 4 and 5 run in this session as their inline paths state, and no agent is dispatched. An inline pass that authors 2 or more sprints still runs the deviation gate itself at Step 9b, after the Step 7 confirmation block (see Step 7).

**Above the threshold, fix the fan-out inputs here.** The agents copy these facts and never derive them, so the decomposition records them before Step 4:

- Each sprint's `ei_sections` rows `§{n} | {Topic} | {task ids} | {Spec #N list}`. Number `{n}` from 1 to `{N}` in the order the sprint's tasks first use them.
- Each sprint's `source_map` rows `Spec #{N} | {filename} | T{1,2,3} | {absolute path} | {scope}`. `{N}` is that file's Global Source Map number when the plan uses global numbering, never a per-sprint count. `{scope}` is `primary | reference`. Set `reference` when the part says `Scope: reference`, or `Scope: Cross-sprint reference` in an older part, or when the Global Source Map's Primary Sprint names another sprint. Set `primary` otherwise. Add its `deferred_targets` rows `{sprint id} | {sprint name}` for every other sprint.
- Each sprint's `write_set` rows `Path | Task`, and the `cross_sprint_markers` rows `Path | Writers | Region | Disposition`. Step 5's write-set rules govern both. Also the `contract_keys` rows `Key | Kind | Literal | Source | Defining Task | Consuming Tasks`, fixed at plan time, changed only by a name correction, and written into the Master Plan's `## Contract Keys`. Step 5's two `contract_keys` rules find the names and carry the rows into the spec, so apply both here.
- The pass-level task-output `naming_scheme`, for example `task ordinal`.
- Each sprint's `scaffold_units` rows `U{k} | session ids | sprint files | file count`. A sprint of at most 8 files is one unit. In a larger sprint, group whole sessions in order, so each session unit holds at most 8 files. A session counts its Orchestration, Recovery file and task files. A session over 8 files is its own unit, and it returns `PARTIAL` once. The Sprint Plan and the Sprint Signoff then form one close unit, because both cite steps and gates from the task files.

## Scaffolding Step 4: Create Execution Inputs

**Write CONFIRM (before the first plan file):** Before writing any plan file (Master Plan, Execution Input, Sprint Plan, Orchestration, Recovery, task file, `Outputs/`), run Step 3.5's script and write its output, the block below, as your reply text. Then wait for approval. No mode waives it, Auto Mode included.

> [!template] Scaffolding Write Confirmation
> ```
> CONTEXT LOADED
> Plan: {plan name + abbreviation}
> Expected outputs: 1 Master Plan + N Execution Inputs + M Sprint Plans
> Per-sprint session count: Sprint-{XX}: K1 sessions, Sprint-{YY}: K2 sessions, ...
> Total file count: F files (Σ session-folder × per-session file count + Master Plan + EIs + Deferred logs + Sprint Plans + Sprint Signoffs)
> FAN_OUT: S_src=<n> inline_estimate=<2n> limit=<practical_session_limit> -> fan-out | fan-out (forced) | inline
> AGENT_FIT: {sprint id} S_src=<n> estimate=<2n+overhead> (overhead <overhead>[ assumed]) limit=<practical_session_limit> -> fits | split | over   (fan-out only, one line per sprint)
> SCAFFOLD_UNITS: {sprint id} U{k} | {session ids, or close} | {sprint files, or none} | <n> files   (fan-out only, one line per unit)
> Next Action: Write {first file path}
> ```

<!-- AUTO-MODE: critical -->
Use `AskUserQuestion`. The question holds the block's `FAN_OUT:`, `AGENT_FIT:` and `SCAFFOLD_UNITS:` lines, copied from the script's output, then "Write these {F} plan files?". A person may see only the question, so a summary of those lines does not meet this gate.

Then follow the path Step 3.5 chose. This CONFIRM comes first on both paths, and no file is written before it.

### Inline Path: Extract in This Session

Runs when Step 3.5 printed `inline`. For EACH sprint, produce an **Execution Input** file -- a sprint-scoped extraction of the Consolidated Context parts. Use the [execution-input.md](../templates/execution-input.md) template.

**Process:**
1. Identify which Consolidated Context parts feed this sprint (from Step 3 mapping)
2. Read those parts and identify which sections each task in the sprint needs
3. **Extract** the relevant content into sections, noting which tasks use each section
4. From cross-sprint reference parts, extract ONLY the decisions/conventions this sprint needs
5. Add Cross-References table tracing each section back to its source
6. If at/over 22K measured tokens (`python "{plugin_root}/scripts/measure_files.py" {EI file}`), split into parts: `{Abbrev}-S{XX}-Execution-Input-Part-{N}-{Topic}.md`. State the target in bytes beside the token figure, and add a split index when the estimate is within 20% of the ceiling.
6a. **Write the `Retention:` line and the `Extracted:` figure.** Part 1 holds `**Retention:** {RETENTION_PCT}%` directly under the `**Source lines:**` line before you measure, so filling the figures adds no line. Measure the EI and the Deferred log, then compute `(EI tokens + Deferred log tokens) / primary source tokens × 100` to one decimal. Sources from a cross-sprint reference part, or whose Global Source Map Primary Sprint names another sprint, are reference sources, and their tokens are reported, never graded. Write it into that line. The lint rule `retention-threshold` reads the line and warns when it is absent. Write the `Extracted:` figure of the `**Source lines:**` line from the same measurement: the line count of the file or Part that carries it.
7. **Before finalizing each section (binding):** (a) for any row citing a project-side backlog item or prior review as authority for a conclusion, read that authority's corrections/acceptance-criteria before compressing — a cited authority that has revised the claim is a HALT, not a footnote (`references/ei-source-promise-integrity.md` §10.4); (b) preserve hedge language verbatim, or record what was measured to resolve it (`references/ei-fidelity.md` §4.5); (c) for any row asserting a state (not just citing a path), re-run the assertion against the live artifact and record the measured value + date inline (`references/scaffolding-hygiene.md` §12.3). (d) for any executable check the EI carries (a query, shell command, `Grep` call or assertion snippet) that a later task or signoff runs verbatim, execute it once against the deployed object and stamp the date, object and value, or mark it UNVERIFIED and name the task that deploys the object (`references/ei-fidelity.md` §4.6).
8. **Per-sprint consistency gate (binding).** Run it after this sprint's EI and its Deferred / Out-of-Scope Log are written, and before the next sprint's step 1. (a) Set-diff the `Extracted from:` sources against the Cross-References source cells in both directions. The `(informational-only)` exemption of `references/session-plan-requirements.md` applies. (b) Check every Deferred and Out-of-Scope row's redirect target against that file's Deferred/Out-of-Scope Log Requirement. On any finding, repair the file with a whole-file `Write` and re-run the gate. Never start the next sprint with an open finding.

**Output:** One `{Abbrev}-S{XX}-Execution-Input.md` per sprint, placed in the sprint folder.

**This is extraction, not summarization.** Copy substantive content verbatim -- only reorganize by sprint scope.

**Cross-sprint content handling:**
- **Cross-sprint reference parts** (e.g., DesignDecisions with `Scope: reference`, or with `Scope: Cross-sprint reference` in an older part): Extract relevant portions into each sprint's EI
- **Sprint-scoped sources with cross-relevant sections**: If Sprint 02 needs content from a source primarily assigned to Sprint 01, list that source in the EI's `Extracted from:` header like any other source. The Global Source Map in the Master Plan tracks which sources are shared

### When Step 3.5 Printed `fan-out`

Read [plan-scaffolding-Part-2-FanOut.md](plan-scaffolding-Part-2-FanOut.md) now and follow it. It runs Steps 4 and 5 with scaffolding agents, and it holds their dispatch steps, dispatch shapes and gates.

### A Later Decision Amends an Execution Input

**A decision after an Execution Input is written (binding, both paths).** A gap decision at the extractor gate, a user's answer to a `BLOCKED` return, or a later scaffold or review decision (Step 10 of `plan-Part-3-VerifyConfirmAndReview.md`) can supersede what a written EI states. When the person's own words change what the plan must do, also add them to the requirements copy, by item 4 of the [Requirements Capture Step](plan.md#requirements-capture-step). On the fan-out path, pass the decision to a re-dispatched extractor as its `answers` field, with its date and where it is recorded. Otherwise this session edits the EI. Either way, apply `references/ei-fidelity.md` §4.7. Then run the inline path's step 8 consistency gate and `scripts/lint_execution_input.py` on that sprint.

## Scaffolding Step 4.5: Multi-Tier Discovery Extraction

When extracting from Meta-Plan Discovery outputs, scaffolding agent MUST consume THREE tiers of source material — Tier 1 raw outputs carry detail that Tier 2/3 consolidated parts shed; skipping any tier is BLOCKER at `/planwise review`:

| Tier | Location | Content |
|------|----------|---------|
| **Tier 1** | `Meta-{Abbrev}/Sprint-XX-Discovery/Session-YY-*/Outputs/{Abbrev}-META-S{XX}-{YY}-{TaskOutput}*.md` | Raw task outputs (per-task detail) |
| **Tier 2** | `Meta-{Abbrev}/Outputs/{Abbrev}-Consolidated-Context-Part-{N}-{Topic}.md` | Per-sprint consolidated context parts |
| **Tier 3** | `Meta-{Abbrev}/Outputs/{Abbrev}-Triage-*.md` or `*-Cross-Reference-*.md` (if produced, in an older Meta plan) | Final consolidated layer |

**Extraction rules** (cross-reference `references/session-plan-requirements.md` §8 Multi-Tier extension):

1. The EI's `Extracted from:` header MUST list all three tiers when applicable.
2. Tier 1 raw outputs carry detail that Tier 2/3 consolidated parts shed; skipping Tier 1 is BLOCKER.
3. Every sprint's EI MUST include a **Deferred / Out-of-Scope Log** at `{Abbrev}-S{XX}-Deferred-OutOfScope-Log.md` enumerating:
   - Content from Tier 1/2/3 NOT extracted into this sprint's EI
   - Rationale for deferral (e.g., "covered by Sprint-{XX}", "out of scope per Master Plan §X")
   - Target sprint or "Out of scope"
4. **Where a source's prose states a count over a table, count the table before carrying the number forward.** A caption is a derived claim about the rows beneath it, and it can disagree with them. A caption reading "nine required edits, one new file" above a nine-row table whose fourth row IS the new file double-counts that row. The scaffold that trusts the caption inherits a total the table never supported, and every artifact built from it agrees with the wrong number. On disagreement the table wins: record the measured row count with its date, and note that the caption is superseded. See `references/scaffolding-hygiene.md` §12.7 for the full rule, both shapes, and Reviewer Check 094.

**Deferred / Out-of-Scope Log template:**

```markdown
# {Abbrev}-S{XX}-Deferred-OutOfScope-Log

**Sprint:** {XX} - {SprintName}
**Generated:** {ISO date during scaffolding}

## Deferred (covered elsewhere)

| Source | Tier | Content | Target |
|--------|------|---------|--------|
| {Spec #N (filename.md)} | T{1,2,3} | {1-line description} | {Sprint-YY \| Out of scope} |

## Out-of-Scope (no future coverage planned)

| Source | Tier | Content | Rationale |
|--------|------|---------|-----------|
| {Spec #N (filename.md)} | T{1,2,3} | {1-line description} | {why excluded} |
```

**Reviewer retention threshold** (enforced by `agents/plan-reviewer.md` EI Reviewer role):
- < 80 % retention → auto-reject
- 80 – 95 % retention → warn
- ≥ 95 % retention → pass

Retention = `(sum of EI section tokens + Deferred/OOS log tokens) / (sum of primary source tokens)`. The denominator sums the sprint's `primary` `source_map` rows. Reference-row tokens are reported, never graded.

## Scaffolding Step 5: Generate Plan Files

**Search the lessons index for the artifact classes this plan will touch, before authoring task files.**

A plan that will author schema definitions, verification greps, generated notebooks, module docstrings, or any other recurring artifact class should search the lessons index for each class before writing task files, and cite the hits inline in the Required Context or Verification Commands of the tasks that touch them:

```
Grep  pattern='{artifact_class_keyword}'  path='{lessons_dir}'  glob='**/LL-*.md'  -i=true  output_mode='files_with_matches'
```

Capture is a store, not a channel — a lesson reaches a runner only when it is cited in the artifact that runner actually reads (a task file's Required Context, its Verification Commands, or a coordination-flag block).

A lesson sitting correctly indexed and uncited is delivered to nobody.

The payoff scales with repetition: a plan that repeats one task chain across several sprints misses the same lesson once per repetition unless it is cited.

Use the [scaffolding master plan template](../templates/scaffolding-master-plan.md) for the Master Plan.

**Requirements line.** The work starts here, so the bases of the requirements copy that Discovery wrote move to the current commits. When item 4 of the [Requirements Capture Step](plan.md#requirements-capture-step) finds a copy, run this before you write the Master Plan's `**Requirements:**` line, with one `--folder` for each folder in the write-sets of the sprints:

```bash
python -B "{plugin_root}/scripts/release_review.py" add-repo --config "{planwise_root}/config.yaml" --copy "{planwise_root}/{plans_dir}/Plan-Build/{PlanName}/{Abbrev}-Requirements.md" --refresh --folder {path}
```

Then name the copy on the line. A `refused:` line that says the plan has started keeps the bases, so name the copy all the same, and run the command without `--refresh`. When the person typed text with the scaffold command that changes what the plan must do, add it with `add-request`, by item 4 of the [Requirements Capture Step](plan.md#requirements-capture-step). Leave out `--folder` when no write-set names a folder yet. When there is no copy, run neither command and write `none`. Never delete or edit the copy.

Use standard templates for all other files (sprint plans, orchestrations, recovery, task files).

**Which path applies each rule in this step.** Every rule below governs the plan files on both paths. On the inline path this session applies all of them. On the fan-out path the sprint scaffolder's body carries the lessons search, the Execution Input citations, the measure-once rule, the Sprint Plan status, the Write-Set table, the cross-sprint markers, the stray-H2 rule and the Sprint Signoff. This session keeps the rest: the spec and render, the write-set intersection, the Master Plan's Contract Keys register with the rows Step 3.5 fixed, the convention register, the roster-change surfaces, any `.gitkeep` a scaffolder reports missing, the Token Saver scan and both censuses. It runs the spec and render at Step 4's item 1, and applies the others after the scaffolder gate and before the Master Plan Write.

**Spec, render, fill (mirrors the spec rules of standard [Steps 4-7](plan-Part-2-GatherAndGenerate.md#steps-4-7-generate-files)) when `Exec-{Abbrev}/` holds no file yet.** The keys `meta`, `omit_sections`, `omit_code_sections`, `output_k`, `working_k` and `estimate_k: "auto"` are build-only, and `lint-spec` rejects each one, so leave them out of this spec. Write ONE metadata-only spec, run `python -B "{plugin_root}/scripts/scaffold_plan.py" lint-spec --spec {spec}`, then `python -B "{plugin_root}/scripts/scaffold_plan.py" render --spec {spec} --out {plans_dir}/{PlanName}/Exec-{Abbrev}`, and fill every FILL marker. Cite each Execution Input section as a `kind` `"span"` row (`path` = the EI file, `span` = one fixed `§{n}` id), never as a hand-filled row after the render. A task reading several sections carries one row per id, never a range. This holds on both paths, as the fan-out path's item 1 states. The renderer reads the standard templates only, so it renders a standard Master Plan. Replace that file with ONE whole-file `Write` from the scaffolding master plan template. Carry the rendered `## Execution Ordering` and `## Decisions (Locked)` sections into that Write, because the scaffolding template holds both. Keep their content, and add each row that this step's write-set rules require. `render` refuses an `--out` folder that is not empty (exit 2) and never overwrites a plan file, so a scaffold repair stays a whole-file `Write` and never a re-render. On the inline path, Step 4 normally writes the Execution Inputs into the sprint folders first, so on that order write each file from its template as above. Do the same when the script is absent or exits non-zero. On the fan-out path, Step 4's item 1 runs this render before any Execution Input exists, and the scaffolders fill the rendered files. The scaffolders need a rendered skeleton, so when the script is absent or the render fails there, fix the spec and render again, or run the pass on the inline path.

Whichever path writes the files, repairs follow standard [Step 8](plan-Part-4-TaskFilesAndEstimates.md#step-8-generate-task-files)'s whole-file Write rule. An unanticipated section follows the Steps 4-7 rule: an `###` H3 under `## Plan-Specific Sections`, never a new H2, with one `idea` drafted through `mcp__planwise__draft_feedback` per new H3 heading text (none with drafts `off`). Run `python -B "{plugin_root}/scripts/scaffold_plan.py" check-headings {plans_dir}/{PlanName}/Exec-{Abbrev}` before Step 6, and move each stray H2 it lists under the catch-all. Then run `python -B "{plugin_root}/scripts/scaffold_plan.py" check-scope-line {plans_dir}/{PlanName}/Exec-{Abbrev}` before Step 6. Exit 1 lists each DELEGATED Orchestration that holds the `Execute ONLY` clause zero times or twice. Restore the template's HARD CONSTRAINTS sentence in each listed file with a whole-file `Write`. The clause sits inside `## Spawn-Prompt Skeleton`, so a listed file that lacks that heading needs the whole section restored from the template, not the sentence alone.

**Critical difference from standard planning:** Every task file's `Required Context` table MUST reference the sprint's **Execution Input** file (with section numbers), NOT the original Consolidated Context parts. The Execution Input replaces the parts for execution purposes.

**Status rule:** Set ALL Sprint Plan files to `**Status:** PLANNED`. Only the Master Plan gets `READY_TO_EXECUTE`. Do NOT copy the Master Plan's status into Sprint Plans — each Sprint Plan starts as PLANNED and transitions to IN_PROGRESS → COMPLETE during execution.

**Write-set declaration and computed intersection (per `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §16):** A `∥` on the Master Plan's declared-ordering line is not a scheduling preference — it is a claim that two sprints never write the same file. The claim is about file sets, so only a file-set operation supports it. Compute it here, at sprint-design time, rather than leaving it for a reviewer to catch:

- **Collect each sprint's write-set as the Step 3 decomposition settles.** A write-set is the directories and files that sprint **EDITS** — never the ones it merely reads. Write it into that Sprint Plan's `## Write-Set` section as a `| Path | Task | Role | KiB | ~Tokens |` table naming the task that writes each path. The render writes the `Role` cell. Where no render ran, the author writes it from the task's outputs: `EDIT` for an output that exists, `CREATE` for an output that does not exist yet. The write-back fills the `KiB` and `~Tokens` cells, so nobody writes a size by hand. A sprint with no write path holds one `none` row with `n/a`, `0.0` and `~0.0K`. The write-back also fills the Master Plan's `Count`, `KiB` and `~Tokens` cells and its total line, when that table has them, and the rows of each Orchestration's Session Surface block.
- **Compute the pairwise intersection for every `∥` pair** the declared-ordering line joins, and write each result into the Master Plan's `## Execution Ordering` → `### Computed Write-Set Intersection` table (`| Declared pair | Intersection | Verdict |`). Show **the intersection itself** — the named shared paths, or `∅` — and not only a verdict. A shown `∅` is as much a computation as a non-empty row; a verdict standing alone, with no result beside it, is an assertion wearing a computation's clothes.
- **On a non-empty intersection, take exactly one of the two dispositions `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §16 (rule 16.2) permits** and record which one in the same row: (1) **serialize the pair, dropping `∥`**; or (2) **qualify the parallelism per-file, naming an explicit task-level ordering edge for each shared file** (`S0A-01-0x → S0B-01-0y`).
- **Never infer disjointness from sprint names, cluster names, or subsystem labels.** "Agents vs handlers, disjoint files" names two clusters, and a cluster is not a write-set; the distance between the two is exactly where two concurrent sessions overwrite each other. This inference is the originating failure the rule exists to prevent, and no degree of apparent obviousness licenses it.
- **Recompute the whole matrix whenever any sprint's write-set changes during scaffolding,** and stamp the `Last recomputed:` date beneath the table on every recomputation. A mid-plan coordination flag that admits one new file into a sprint's scope can turn a `∅` row false, and the row does not re-derive itself.
- **Fix the `contract_keys` rows at plan time, with the columns Step 3.5 names, and write them into the Master Plan's `## Contract Keys` only.** Only a name correction changes a row later. Run the names sweep of item 1 in standard [Steps 4-7](plan-Part-2-GatherAndGenerate.md#steps-4-7-generate-files) before you write the spec. When no spec is written, run it before the first Sprint Plan or task file. The sweep covers every public name the plan introduces, both the names the Consolidated Context parts state and the names this decomposition chooses. A part counts as the design, so a name it states takes `requirement: "{quote}"`. A name that a sibling definition's pattern in the project fixes takes `convention: {path}:{line}`. Every other name is an `assumption`. Consuming Tasks reads `external` when no later task uses the name.
- **Carry each `contract_keys` row into the spec and the task files.** Name `"Contract Keys"` in the `optional_sections` of each Sprint Plan a row involves, because the render drops the section otherwise. When the defining and the consuming task share a session, the consumer's `depends_on` holds the defining task's number. The write-back adds only cross-session and cross-sprint entries, and it writes no file while a same-session entry is missing. With no spec, write both by hand. The defining task states the Literal and the Source in the Execution Step that creates the name. The write-back step copies each row into every Sprint Plan it involves. Omit the section when no row exists.

See `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §16 for the full rule, both WRONG shapes, and the reviewer check that enforces it.

**Convention register (per `references/scaffolding-hygiene.md` §12.6):** A convention adopted at this pass reaches only the sprints authored after it. Sprints already on disk inherit nothing, and a note in the Master Plan is not a carrier — it reaches a sprint only when a human reads it and acts. Register the convention here, at adoption:

- **Write an entry the moment a convention is adopted,** and write one again for every review fix repaired at a single sprint's own sites. That second class has no carrier at all until it is registered, and it is the class that reappears three sprints later as an apparent new finding.
- **Give each entry five fields:** `id`, `adopted-at` (this pass, or the review that adopted it), `requires`, a runnable `predicate`, and the `basis` value measured when the entry was written plus its date.
- **Dry-run each predicate against a known-bad sprint and a known-good sprint before the entry ships.** The two runs MUST return different results. A predicate that reads the same either way is decoration, not a gate.
- **Do not discharge the register here.** Each sprint's pre-run review runs every open entry's predicate against that sprint and records what came back. Adoption owns writing the entry, and review owns running it.
- **A discharge never reads the `basis` field in place of re-running the predicate.** The basis is a scaffold-time snapshot and expires exactly like the state claims `references/scaffolding-hygiene.md` §12.3 governs — a stale entry misleads the reviewer in the very act of applying it.

See `references/scaffolding-hygiene.md` §12.6 for the full rule, the recorded ownership reasoning, and Reviewer Check 092.

**Roster-change enumeration surfaces (per `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §13.4):** A landing surface derived once, for the artifact type the sprint set out to add, goes stale the moment a create of a *second* type joins the deliverable list. The deliverable list is derived per artifact and the enumeration hunt per artifact type, and nothing connects the two:

- **Re-derive on the deliverable list changing, not at scaffold start.** A second create is normally discovered *after* the first surface was derived, so a check that runs at scaffold start runs before the fact it needs. Re-run the hunt whenever a deliverable of a type not already in scope enters or leaves the list, including when a review adds one.
- **Group the sprint's creates and deletes by parent directory.** Two or more distinct directories means the sprint spans more than one artifact type, and every type present owes its own derivation.
- **Sweep the doc tree per directory** with `Grep` on the directory name, on the digit-plus-noun count shape, on the spelled-out-number count shape, and on the roster's existing member names. Prose states a roster count in words more often than in digits, so the digit pattern alone under-reaches.
- **Expand every hit to its enclosing section before scoping the edit.** A roster table states membership with no count of its own, and an invocation list beside it names commands rather than members, so no pattern reaches either — but both sit beside a matched prose count and both go stale on the same change.
- **Classify each hit current-roster or historical-roster before editing it.** Only current-roster surfaces move. A frozen historical list — a "formerly X" set that some sweep walks — is correct precisely while it disagrees with the live roster, and updating it breaks the sweep it feeds. Record such a hit as verified-not-owed rather than skipping it silently.
- **Removal is the same rule as addition.** State the trigger as *the roster changed*, never as *an artifact was added*.

See `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §13.4 for the full derivation, the frozen-list counter-example, and Reviewer Check 093.

**`.gitkeep` emission (mirrors standard [Step 3](plan-Part-2-GatherAndGenerate.md#step-3-create-folder-structure)):** For EVERY session folder created during scaffolding, write an empty `Outputs/.gitkeep` placeholder file inside the session's `Outputs/` directory. Empty directories are not tracked by git, so a missing `.gitkeep` means the `Outputs/` folder disappears on clone and downstream `/planwise run` cannot write summary or task-output files into the expected path. Apply to every sprint × every session — same per-session `.gitkeep` rule as the standard Step 3 constraint. Also populate each task file's Verification Commands per the [Step 8e per-file-type command map](plan-Part-3-VerifyConfirmAndReview.md#step-8e-populate-verification-commands-per-file-type-map) — scaffolded plans must NOT ship with blank verification placeholders any more than standard plans do.

**Token Saver large-file scan (mirrors standard [Step 8c](plan-Part-4-TaskFilesAndEstimates.md#step-8c-validate-token-estimates-bottom-up)):** When the **effective** Token Saver value is `true` (resolve it via the plan's Master-Plan `Token Saver:` field over the project default — `get_effective_token_saver_config(config, plan_override)`, exactly as Step 8c does), run the same per-file warning ladder over every scaffolded task file's Required Context, with one scaffolding-specific addition — a scaffolded task's Required Context references the sprint's **Execution Input** (per the Critical-difference rule above), so scan the **EI-section sizes** the task cites (not the original Consolidated Context parts) plus any direct code references in the task. Derive thresholds via `token_saver.derive_thresholds(...)` and classify each cited file/section with `token_saver.classify_file(path, model=<task's Agent>, projected_added_bytes=<byte delta if the task edits it>, thresholds=...)`, then emit the graduated ladder (Warn/Critical), file a backlog item at Warn+, and flag the task `1M-exception` only for a **cost-reason** Critical — identical contract to Step 8c (a `reason=read` finding is advice, never `1M-exception`). Read routes for a file over one default Read page: read it whole with `allow_large: true` (Claude Code v2.1.296 or later), read it in `offset`/`limit` pages, or Grep for the section you need. Pass `cli_version=` from `read_verified_cli_version` so the verdict follows the project's verified version. Name `allow_large` only at v2.1.296 or later. Below that version, or with no recorded version, the routes are pages and Grep only. The Execution Input itself is a **generated artifact a runner reads**: if a sprint's EI trips the token, byte, OR line gate, prefer to split it into `{Abbrev}-S{XX}-Execution-Input-Part-{N}-{Topic}.md` parts at scaffold time. That is advice, not a gate. Write the measured cells: `python "{plugin_root}/scripts/token_saver.py" --scan --plan {plan_path} --write-estimates --task {task file} [--task ...]` prices each row it can resolve, leaves any other row as authored and reports it, and re-rolls the task, session and sprint totals. The per-task `measure_files.py` loop stays the fallback. After the write-back, run `python "{plugin_root}/scripts/token_saver.py" --scan --plan {plan_path} --config {config}` and repair every over-ceiling line before close: a task whose re-rolled estimate plus the runner overhead exceeds the session target takes `1M (cost)` in its `**Token Budget:**` exception field, or the task is split. The scan exits 1 while one remains.

**Shared-context single measurement (mirrors the standard [Step 8c](plan-Part-4-TaskFilesAndEstimates.md#step-8c-validate-token-estimates-bottom-up) pre-pass):** The measure-once/fan-out rule applies equally to scaffolded plans. A sprint's **Execution Input** is by construction cited in every task of the sprint — measure it (or each cited EI section) **ONCE** with `measure_files.py` on the live file, and write the **IDENTICAL** `KiB` / `~Tokens` into every citing task's Required Context row. The same applies to any cross-sprint shared doc (design pins, shared reference files). Never re-guess a shared file's size per task: one wrong guess otherwise replicates into every task subtotal, header, orchestration total, and the sprint total. If an EI or shared doc changes during scaffolding (e.g., a Multi-Part split), re-measure and re-fan the new value into all citing rows.

**Live-tree figure census:** Every live-tree figure the scaffold measures and a task gate or step then asserts (a file count, a split point between parallel tasks, a scan-set size, an asserted line number, a floor figure, a config line, a line-ending tally) is one row of the session orchestration file's Session Start Census. Record the row's artifact, commit and date, and a runnable re-measure command. Mark it `substitute` (the dispatch takes the new value), `pinned` (the figure records the tree before an upstream change lands, such as a file's last commit at scaffold time, so the dispatch keeps the scaffold value) or `halt` (the figure decides a task's Output paths or a layer's write-target intersection). Write each task gate with the `{census:<name>}` placeholder, never the bare literal. A figure two tasks share is one row, so a split point cannot be read two ways. A plugin cache path is never a figure: write `{plugin_root}`. See `references/verify-before-cite.md` §9.B.24 for the doctrine.

**Change-surface census:** For each task that adds a parameter, flag or field, or changes a shared function's side effect, run the four census searches against the live tree, never against the Execution Input's design. They find the definition site, the callers, the tests that reach it, and the documents and manifests that describe it. Write the task's Change-Surface Census section from them. Derive the `**Output:**` line from that section before computing the layer write-target intersection (§17.1 of `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md`). The Tests search also finds the pin tests that parse an edited artifact's shape. Put them on the `**Output:**` line, in Required Context and in the test gate, and record a run of them at the base commit before the first edit. When the task's new option, key or field has a default that differs from its no-op value, also fill the census's Default blast radius row: the existing test groups that need an explicit opt-out and the construction sites that ship the change. Never pair that default with an "existing tests pass unmodified" criterion. See `references/verify-caller-before-complete.md` §6 and §7 for the doctrine and Reviewer Checks 103, 116 and 130.

**Artifact producers:** When the decomposition settles, assign each Sprint Plan Deliverables row its producer in the `Producer` column. A producer is the task whose `**Output:**` line lists the artifact. A rollup assembled at signoff from many tasks' outputs gets one Post-Session Checklist step in the Orchestration instead. That step states the rollup's record format (column order and literal suffix spellings) and the merge rule for an id that yields more than one row. An artifact that a Signoff anchor reads and no task lists in its `**Output:**` gets its own Deliverables row. Two producers for one artifact is also a defect. See `references/artifact-producer-resolution.md` §1 and Reviewer Check 111. Do not add a `- [ ] **{Label}**` item to `templates/orchestration.md` for this step, because `scaffold_deviations.py` treats every template checklist label as required in every Orchestration.

**Sprint-signoff scaffold (multi-session sprints):** For each sprint with multi-session work, add a sprint-signoff scaffold using the [sprint-signoff.md](../templates/sprint-signoff.md) template per `references/exit-criteria-fidelity.md` §16.3. Place the signoff file at `{plans_dir}/{PlanName}/Sprint-{XX}-{Name}/Sprint-Signoff.md`. The signoff quotes the sprint's EI exit-criteria verbatim — one row per criterion, one mechanical anchor per row — giving a multi-session sprint a single closeout checkpoint before it is marked COMPLETE. Single-session sprints MAY omit it.

> [!constraint] Exact Headers Reach Every File-Generation Agent Through One Carrier
> Subagents start with fresh context (no inherited file reads). Saying "follow the template" forces a subagent to discover and read the template — an extra hop that may be skipped or interpreted loosely. So the exact headers reach the agent through exactly one carrier.
>
> **Fan-out path: the agent body is the carrier.** `agents/sprint-scaffolder.md` § Mandated Headers holds every mandated heading and formatting line for the Sprint Plan, Orchestration, Recovery and task files. `agents/ei-extractor.md` holds the Execution Input headers. A `planwise:` spawn prompt MUST NOT repeat them, because a second copy drifts from the body. It passes the agent's `## Inputs` fields only.
>
> WRONG (fan-out): `prompt: "sprint_id: S{XX} ... Use these exact section headers in order: ## Session Objective, ..."`
>
> CORRECT (fan-out): `prompt: "sprint_id: S{XX} ... ei_section_map: ... cross_sprint_markers: ..."`, with no heading in it.
>
> **Inline path, and any agent this plugin does not ship: the prompt is the carrier.** No agent body holds the headers, so the prompt MUST include them.
>
> WRONG: `"Follow the orchestration template to generate the orchestration file."`
>
> CORRECT: Include exact section headers and required formatting lines inline in the Task `prompt` parameter. For an Orchestration, copy the Orchestration heading list and its formatting lines verbatim from `agents/sprint-scaffolder.md` § Mandated Headers. Never write the list from memory.
>
> That list holds four headings that a short list drops: `## Dispatch Layers`, `## Spawn-Prompt Skeleton`, `## Orchestrator Post-Dispatch Checklist` and `## Status Block Return Contract`. The first three carry the marker `REQUIRED for DELEGATED mode`. A DIRECT Orchestration omits those three, and a DELEGATED one keeps all of them.
>
> On the inline path this applies to ALL file-generation agent prompts during scaffolding: sprint plans, orchestrations, task files.
>
> When a file keeps an OPTIONAL section, name it in its template position too. For an Orchestration that is `## Pre-Known Cross-Task Coordination Flags` after `## Task Files`, `## Scaffold Findings` after `## Pre-Known Cross-Task Coordination Flags`, `## User-Action Gate` after `## Post-Session Checklist`, and `## Plan-Specific Sections` as the last H2, which holds unanticipated sections as H3s. For a Sprint Plan that is `## Positive-Control Ledger` after `## Consumes`, and `## Contract Keys` after `## Positive-Control Ledger`. `## Contract Keys` sits before `## Carried-Forward Coordination Flags` in a Master Plan, and before `## References` in a scaffolding Master Plan. `## Scaffold Findings` and `## Positive-Control Ledger` replace the ad-hoc H3s that scaffolders used to add.

**Sprint Plan write-back (inline path).** After the Master Plan is written and every Sprint Plan is filled, run `python -B "{plugin_root}/scripts/scaffold_plan.py" writeback --dir {the Exec folder}`. It writes each Sprint Plan's Deliverables total and copies its Master Plan Contract Keys rows. It also adds the Contract Keys and Consumes producers to the three `Depends On` layers. Leave every line it writes as rendered. Confirm each Sprint Plan's Contract Keys rows equal the Master Plan rows that name its tasks. Exit 1 is a finding to repair before Step 6.

**Pre-edit values (both paths).** After the write-back, run `python -B "{plugin_root}/scripts/lint_verification_gates.py" {plans_dir}/{PlanName}/Exec-{Abbrev} --checks 7,60,66`. A Check 60 `[ERROR]` line names a producer that a task's `Depends On` lacks. Add the entry it names, or replace the wrong-form one it quotes, in the task's three `Depends On` layers: the task header, the Orchestration `## Session Task List` cell and the Sprint Plan `## Session Details` cell. For each Check 7 or 66 `[ERROR]` line, write the measured value or narrow the pattern, with a whole-file `Write`. Keep a value that carries an earlier task's edits, when that task's `**Output:**` line names the file the gate reads. Add that task to the gated task's three `Depends On` layers. The line then reads `[WARNING]`. Run the command again after the edits, at most twice. A line that still reads `[ERROR]` is a finding in the Step 7 block. When a Check 60 line still reads `[ERROR]`, also set the Master Plan to `**Status:** PLANNING`, and set back the earlier value once the line clears. Exit 3 means the linter crashed, and exit 4 means no gate ran. Neither is a pass, so record it as a finding in the Step 7 block.

## Scaffolding Step 6: Validation

Same checklist as standard mode, plus:

```
[ ] Every Consolidated Context part is covered by at least one sprint
[ ] Every sprint has an Execution Input file (or multi-part set)
[ ] Execution Inputs contain extracted content (not just references)
[ ] Execution Input sections map to specific tasks (noted in headers)
[ ] Every Execution Input has a Cross-References table
[ ] Every task file references its sprint's Execution Input (NOT the original parts)
[ ] Cross-sprint reference content is extracted into relevant sprint Execution Inputs
[ ] No Consolidated Context content is orphaned (uncovered by any Execution Input)
[ ] Cross-References use Spec #{N} (filename.md) format -- number + filename together
[ ] Every `Extracted from:` source appears in a Cross-References row, and every row's source appears in the header
[ ] Every Deferred / Out-of-Scope redirect target is a declared sprint or `Out of scope`, and every location a row cites resolves and holds the named content
[ ] Every Deferred row targeting `Sprint-{YY}` is covered by a section of that sprint's EI
[ ] Every Execution Input edited after it was written carries an Extractor note under each superseded sentence, and its header counters were re-stamped after the last edit
[ ] Task file Required Context enumerates individual section numbers with purpose (no ranges)
[ ] Cross-sprint task references use full Task ID format ({Abbrev}-S{XX}-{YY}-{##})
[ ] If global numbering used, Global Source Map exists in Master Plan
[ ] If Discovery → Scaffolding: Multi-tier extraction tiers documented in EI header (Tier 1 + Tier 2 + Tier 3 where applicable)
[ ] If Discovery → Scaffolding: Deferred/Out-of-Scope Log present per sprint
[ ] If Discovery → Scaffolding: Retention threshold ≥ 80 % per EI section (auto-reject below)
[ ] Every convention adopted at this pass, and every review fix repaired at one sprint's own sites, has a register entry carrying id / adopted-at / requires / predicate / basis (per `references/scaffolding-hygiene.md` §12.6)
[ ] Each register predicate dry-run against a known-bad and a known-good sprint — the two results differ
[ ] Sprint creates/deletes grouped by parent directory, and each artifact type's landing surface derived separately (per `references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §13.4)
[ ] Every current-roster enumeration surface is in some task's edit scope; every historical-roster hit recorded as verified-not-owed
[ ] If Discovery has user-action gates outside /planwise run: Master Plan Status is IN_PROGRESS with `awaiting {user action}` note (per `references/session-execution-protocol.md` Discovery / Meta-Plan Status section)
[ ] If effective Token Saver on (plan Master-Plan `Token Saver:` field over the project `context.token_saver` default) — Token Saver large-file scan run over each task's cited EI sections + code refs; Warn+ files have a backlog item; the post-write-back scan prints no over-ceiling task line; cost-reason Critical tasks flagged 1M-exception (read-reason → advisory read routes: `allow_large` at CLI v2.1.296 or later, pages, or Grep; never 1M-exception); each sprint EI under the line/byte/token read gates, or split into Parts as advice
```

Run `python -B "{plugin_root}/scripts/lint_execution_input.py" --sprint {sprint folder} --master-plan {Master Plan path}` on each sprint's Execution Input. Exit 1 is a BLOCKER finding, exit 2 is a WARNING, and exit 3 means the lint did not run.

## Scaffolding Step 7: Output Confirmation

Same as Step 9 in standard mode, plus include:

```
SCAFFOLDED FROM: Meta-{Abbrev} Discovery Phase
Parts consumed: {N} Consolidated Context parts
Execution Inputs created: {N} (one per sprint)
Sprints created: {N}
Scaffolding path: {inline | fan-out} ({FAN_OUT line from Step 3.5})
Retention warnings (80-95 %): {sprint and RETENTION_PCT list, or none}
Empty EI sections: {sprint and §{n} list, or none}
Span rows repointed: {count, or n/a on the inline path}
DISPATCH_TOKENS: {agent} {sprint id, unit or pass} <n | not reported> limit=<practical_session_limit>   (fan-out only)
Deviations: {fan-out: before A=<n> B=<n> C=<n> -> after A=<n> B=<n> C=<n> | inline: pending, Step 9b runs the gate}
```

Write one `DISPATCH_TOKENS:` line for every dispatch of the pass, from its completion notice. That includes a `PARTIAL` return, a return with no status block, a re-dispatch, a resume and the harmonizer. A figure over the limit is a finding.

On the fan-out path the harmonizer's `DEVIATIONS_BEFORE` and `DEVIATIONS_AFTER` exist before this block, so copy them. On the inline path the gate has not run yet, so print `pending` and never a total.

For a complete scaffolding example, see [sample-scaffolding-output.md](../examples/sample-scaffolding-output.md).

After the scaffolding confirmation, run [handlers/plan-Part-3-VerifyConfirmAndReview.md Step 9a: Emit the Cross-Sprint File-Touch Declarations](plan-Part-3-VerifyConfirmAndReview.md#step-9a-emit-the-cross-sprint-file-touch-declarations) and then [Step 9b: Post-Pass Harmonization](plan-Part-3-VerifyConfirmAndReview.md#step-9b-post-pass-harmonization) — a `--scaffold` pass authors 2+ sprints by construction, so both steps always apply here — and then proceed to [handlers/plan-Part-3-VerifyConfirmAndReview.md Step 10: Plan Review Gate](plan-Part-3-VerifyConfirmAndReview.md#step-10-plan-review-gate).

**Step 9b on each path.** On the fan-out path, Step 9b is the `planwise:scaffold-harmonizer` dispatch in Step 4's fan-out sequence, and its gate is `scripts/scaffold_deviations.py`. That dispatch already ran after the Master Plan Write, so here run the gate once and confirm its total line equals the harmonizer's `DEVIATIONS_AFTER`. The scaffolder gate already checked each cross-sprint marker row, and Step 9a still runs. On the inline path, run the same gate yourself at Step 9b, after the Step 7 block, and print its `deviations:` total line when it returns:

```
python -B "{plugin_root}/scripts/scaffold_deviations.py" check {plans_dir}/{PlanName}/Exec-{Abbrev}
```

The gate prints one `CLASS_A`, `CLASS_B` or `CLASS_C` line per deviation, then a final `deviations: A=<n> B=<n> C=<n>` line. Exit 0 means clean, and exit 1 means deviations were found. Exit 2 means the path is missing or not a folder, a template is unreadable (`ERROR: template unreadable`), or a plan file is unreadable or not UTF-8 (`ERROR: cannot read plan file <path>`). Class A grades the `##` headings that the orchestration, sprint plan and task-file templates mark with a bare `<!-- REQUIRED -->`. It also grades the `##` headings marked `REQUIRED for DELEGATED mode` in an Orchestration whose `**Mode:**` line reads DELEGATED. It never grades a Master Plan or a Recovery file. On both paths you sweep the headings it does not grade with `Grep`, as Step 9b's Class A row states.

---

**Back to:** [handlers/plan.md](plan.md)
