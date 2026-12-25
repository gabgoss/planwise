# Handler: /planwise plan — Part 3: Verify, Confirm and Review

**Part 3 of 4.** See [`plan.md`](plan.md) for the full four-part pointer table, the Config Gate, the Required References, the index-shape gate and Step 0. [`plan-Part-2-GatherAndGenerate.md`](plan-Part-2-GatherAndGenerate.md) covers Steps 1-7, and [`plan-Part-4-TaskFilesAndEstimates.md`](plan-Part-4-TaskFilesAndEstimates.md) covers Steps 8-8c.

This file covers **Steps 8d-10**, the **Validation Checklist** and **Deferred Authoring**: update the plans index, populate the Verification Commands, confirm the output, emit the cross-sprint declarations, harmonize the pass, gate the plan review, and check the plan's completeness.

---

## Workflow (continued)

### Step 8d: Update Plans Index

**Runs once, after every sprint has been scaffolded** (not per-sprint like 8/8a-8c/8e).

The plans index is generated from each plan's Master Plan, so `/planwise list` reflects the new plan once the generator runs. The Master Plan written earlier in this handler already carries `**Status:** READY_TO_EXECUTE` and its dates. Nothing writes a row by hand, and no Path is composed.

Run the generator once, after every sprint is scaffolded:

```bash
python "{plugin_root}/scripts/generate_plans_index.py" --config "{planwise_root}/config.yaml" --write
```

Exit 2 is a shape refusal only, and it means nothing was written. Print the `Error:` line verbatim and route by cause. `hand-authored plans index`: the gate before Step 0 was bypassed, so run it. `neither a hand-authored nor a generated`: `/planwise upgrade` will not migrate it, so name `migrate_plans_index.py --report` and never `--replace-legacy`. An over-budget render is not an exit-2 cause. The generator writes it with a warning and exits 0, so relay the warning and advise the user to shard or shorten the index. The index stays readable by the read routes in the Token Saver box below.

To change a plan's row later, edit the Master Plan's `**Status:**` line (and its footer date), then run `generate_plans_index.py --write`. See [`references/plans-schema.md`](../references/plans-schema.md) § The One-Writer Rule.

When the Master Plan's `**Resolves:**` field names backlog items, set each one to PLANNING. Set an item only when its status is NOT_STARTED. Leave any other item as it is, and name it to the user. Run this once for each item id:

```bash
python "{plugin_root}/scripts/update_backlog.py" --config "{planwise_root}/config.yaml" --id "{item_id}" --status=PLANNING
```

Then regenerate the backlog index once:

```bash
python "{plugin_root}/scripts/generate_backlog_index.py" --config "{planwise_root}/config.yaml" --write
```

Skip both commands when the field is `none`. The backlog loop excludes a PLANNING item, and `/planwise run` closeout closes it.

### Step 8e: Populate Verification Commands (Per-File-Type Map)

For every task file generated in Step 8 whose task touches code, tests, or schemas, populate
the **Verification Commands** section using a per-file-type command map — never leave the
section's `{placeholder}` tokens unfilled. The plan-reviewer treats blank, vague, or single-type
Verification Commands as a finding (`references/task-file-and-tracking-requirements.md` §Verification
Commands Plan-Review Enforcement table; `templates/task-file.md` §Per-File-Type Commands).

**Procedure:**

1. **Inspect** the task's Expected Output and Execution Steps to identify the set of file
   extensions the task creates or modifies (e.g., `.py`, `.ipynb`, `.sql`, `.cs`, `.cshtml`,
   `.ts`, `.tsx`, `.md`).
2. **Look up** the verification command(s) for each extension in the per-file-type command
   map below (resolve `{lint-cmd}`, `{format-cmd}`, `{exec-cmd}`, `{notebook-exec-cmd}` from
   `config.yaml.build_commands` or project convention).
3. **Emit** a `Verification Commands` section in the task file using the
   `templates/task-file.md` `> [!verify] Before / After Commands` block + Per-File-Type
   Commands table — substitute every `{placeholder}` with a concrete shell invocation for a
   build, test, lint, or database check, or a named native tool call (`Read`, `Grep`, or
   `Glob`) for a file-read or content-search check. Declare the `**Working directory:**` line
   above the block, `.` unless the task states another base, and write every plan-internal path
   from it.
4. **Ensure all three command types appear** (connectivity / pre-condition, lint or format,
   exec or smoke test). A task missing one of these types uses the `<!-- NEEDS-COMMAND -->`
   marker carried in the `> [!verify]` skeleton (`templates/task-file.md`) in place of that
   type's command line, so the gap is visible at review time, NOT silently left blank.
5. **Measure at the gate's scope.** Run each per-task Before/After command against the task's
   own paths. Record that value as the gate's pre-edit annotation. Run a whole-population
   command once per plan, before the first task file. A whole-population command is the full
   suite or the whole-repo lint. Run it in the foreground with a timeout above its expected
   duration, and state that duration. Record the value with the repo's `HEAD` sha in the Master
   Plan § Decisions (Locked). Reuse it only in gates that run before any edit to that population.
   Re-check the tree identity at each dispatch. See `references/gate-pre-edit-baseline.md`
   §10.1.1 Scope the measurement to the gate's population.
6. **Run each new gate once.** Before the task is plan-complete, run each new Before
   `# expect:` or `baseline:` command and each new After gate once against the working tree.
   Check 66 compares the Before expectation, and Check 7 reads `baseline:`. When no producer on
   the `**Depends On:**` chain writes a file the gate reads, a Before value that differs is wrong:
   set `expect:` or `baseline:` to the observed value, and write an After gate's observed value
   after `pre-edit:`, which Checks 2 and 66 read. When one does, or an entry is no one task
   file, keep a value with its edits. Checks 7 and 66 then report a WARNING.
   On the default path the build's `pre-edit` gate runs these two checks, and its
   `dependencies` gate runs Check 60: a task's `Depends On` lists the tasks whose files it
   reads. For a plan the build did not write, run all three yourself and fix each `ERROR` line:
   `python -B "{plugin_root}/scripts/lint_verification_gates.py" {plans_dir}/{PlanName} --checks 7,60,66`
   Add the entry a Check 60 line names, or replace the wrong-form one it quotes, in the task
   header, the Orchestration `## Session Task List` cell and the Sprint Plan
   `## Session Details` cell. While a Check 60
   `ERROR` remains, set the Master Plan to `**Status:** PLANNING`. Set back the earlier value
   when the last one clears. Run the Step 8d generator after each change of that line.

On the default path, the Per-File-Type rows are bodies, so write and repair them in the session's
bodies file, then rebuild.

**Per-File-Type Command Map** (mirrors `templates/task-file.md` §Per-File-Type Commands):

| File Type | Lint / Format | Exec / Smoke | Notes |
|-----------|--------------|--------------|-------|
| `.{src-ext}` (compiled or scripted source) | `{lint-cmd} {path}` / `{format-cmd} {path}` | `{test-cmd} {path}` | Consumer fills `{lint-cmd}` / `{test-cmd}` from `config.yaml.build_commands` |
| `.{notebook-ext}` (runnable-notebook artifact) | `{lint-cmd} {path}` (if applicable) | `{exec-cmd} {path}` | `{exec-cmd}` is the consumer's notebook runner / execute-in-place command |
| `.sql` | `{sql-lint-cmd} {path}` (if applicable) | `{driver-cli} -f {path}` | DB writes also pin schema per `references/schema-pin-requirement.md` |
| `.{build-system-ext}` (e.g., compiled-language sources) | `{format-cmd} {project} --verify-no-changes` | `{build-cmd} {project}` then `{test-cmd} {project}` | Connectivity precheck if integration test |
| `.{view-template-ext}` | `{format-cmd} {project} --verify-no-changes` | `{build-cmd} {project}` | Smoke render if applicable |
| `.{ts-ext}` / `.{tsx-ext}` | `{lint-cmd} {path}` | `{build-cmd}` then `{test-cmd}` | Plus `{type-check-cmd}` if the language supports it |
| `.md` (reference / rule edits) | `{md-lint-cmd} {path}` (if configured) | `python "{plugin_root}/scripts/measure_files.py" {path}` (must land OK — < 22K tokens / < 240 KiB / < 2,000 lines) | Per `references/session-context-budget.md` File Size Limits |
| `.{ext}` (other) | `{lint-cmd} {path}` | `{exec-cmd}` | Consumer-project supplies the binding from `config.yaml.build_commands` |

Write a lint command that takes no file path, such as a build, without `{path}`.

A planner writes `{plugin_root}` into a task file as the literal token and never substitutes the configured path there. A planner resolves the token only for a command the planner itself runs while planning. A substituted path names one plugin version and keeps running that version after an upgrade.

> [!constraint] Verification Commands MUST Be Populated, Not Templated
> WRONG — task file ships with the literal `{cmd_before_1}` / `{cmd_after_1}` placeholders, or
> with vague prose like "run lint and tests":
> ```markdown
> ## Verification Commands
> > [!verify] Before / After Commands
> > **Before:** {cmd_before_1}
> > **After:**  {cmd_after_1}
> ```
> CORRECT — placeholders resolved to explicit shell invocations (build/test/lint/DB checks) or
> named native tool calls (file-read/search checks) from the per-file-type map, covering all
> three command types (precheck + lint/format + exec):
> ```markdown
> ## Verification Commands
> **Working directory:** `.`
>
> > [!verify] Before / After Commands
> > **Before:**
> > ```
> > {lint-cmd} src/{module}/        # lint baseline, this module only
> > {test-cmd} src/{module}/        # test baseline, this module only — never the whole suite per task
> > ```
> > **After:**
> > ```
> > {lint-cmd} src/{module}/
> > # pre-edit: 0 findings → invariant: 0
> > {test-cmd} src/{module}/
> > # pre-edit: 41 passed → expect 43 passed
> > ```
> ```
>
> A blank or vague Verification Commands section is a `/planwise review` finding (per the
> `Verification Commands Plan-Review Enforcement` table in `task-file-and-tracking-requirements.md`).

**If the task creates no code/test/schema files** (pure documentation, decision-only, or
research): the Verification Commands section MAY be omitted, but the task file MUST then
include a `<!-- VERIFICATION: not-applicable (reason) -->` HTML comment in its `## Notes for
Agent` section so the reviewer can confirm the omission was intentional.

---

### Step 9: Output Confirmation

After creating all files, output:

```
PLAN CREATED: {PlanName}

**Abbreviation:** {ABBREV}
**Location:** {plans_dir}/{PlanName}/

**Files Created:**
- {Abbrev}-Master-Plan.md
- Sprint-{XX}-{sprint_names[XX]}/{Abbrev}-S{XX}-Sprint-Plan.md            (x{sprint_count})
- Sprint-{XX}-.../Session-{YY}-.../{Abbrev}-S{XX}-{YY}-Orchestration.md   (one per session)
- Sprint-{XX}-.../Session-{YY}-.../{Abbrev}-S{XX}-{YY}-Recovery.md        (one per session)
- Sprint-{XX}-.../Session-{YY}-.../{Abbrev}-S{XX}-{YY}-{##}-{Agent}-{Task}.md (one per task)
- Sprint-{XX}-.../Session-{YY}-.../Outputs/.gitkeep                       (one per session)
- ... enumerate the real path of every file, for every sprint AND every session

**Sprints Authored:** {sprint_count}   **Sessions Authored:** {sum of session_count}
**Task Files Created:** {N} files total (one per task, per session)
**Authoring:** {route}; plan-bodies workflow runs: {n} (agents {a1} + {a2} ...); per-session plan-author dispatches: {d}
{In a plan chain only: **Plan Chain:** {chain id}, review {pending at the final boundary, or skipped by context.skip_review}. A fix pass, when one runs, is not reviewed again.}
{If any sprint or session was deliberately not authored, name it here and point at the Master Plan's `## Deferred Authoring` section.}

**Next Steps:**
1. Review and refine the Master Plan
2. Review task files for completeness
3. Run `/planwise review {Abbrev}` to validate the plan (recommended before execution)
4. Execute Sprint-01/Session-01 using `/planwise run` or manually following READ-CONFIRM-ACT
```

Take the `**Authoring:**` line from the notes file's `## Authoring Runs` lines, never from memory: `{route}` from the `route` line, `{n}` and each run's agents from the `workflow` lines, and `{d}` from the `dispatch` lines. With no notes file, this session wrote every body: print `inline` and 0 for both counts. With a `route` line, a count that has no line is 0. With a notes file but no `route` line, print `not recorded` for the route and for each count that has no line. Print the parenthesis only for 1 run or more. A scaffold pass leaves out the whole line.

### Step 9a: Emit the Cross-Sprint File-Touch Declarations

**Runs when this invocation authored 2+ Sprint Plan files.** It runs after every sprint's files exist — the matrix cannot be built before then — and before Step 9b.

Build the file-touch matrix across the sprints this pass authored: for every path named as an edit target, the set of `(sprint, task)` writers. Take it from each Sprint Plan's `## Write-Set` section. [`scaffolding-hygiene-Part-2-DerivationAndParallelism.md`](../references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md) §16 requires it (rule 16.1) and governs the emissions below (rule 16.6). **Intersect every sprint pair, not only the pairs the ordering line joins with `∥`.**

For each path with two or more writing sprints, emit all three of these — none is optional:

| Emit | Into | Content |
|------|------|---------|
| A `## Cross-Sprint File Touches` row | **each** involved Sprint Plan | the file, every writing task, and the region each one touches |
| A Step-1 prerequisite gate | the first writing task of the later sprint — or, where the pair has no declared ordering, of **both** sprints | read the live file and record its observed co-writer state before editing |
| An ordering edge, **or** a `MUST NOT run concurrently (shared file: {path})` row | the pair's `(no edge)` row of the Master Plan's `### Computed Write-Set Intersection` table; an edge also goes on the declared-ordering line | whichever disposition the pair takes; a blank cell is not a third option |

> [!constraint] An Unordered Shared File Is the Dangerous Case, Not the Exempt One
> The sequential rule speaks of "the *later* sprint". A pair with no declared ordering has no later sprint, so a matrix walked only for ordered pairs skips it — while that pair is precisely the one free to run in either order or at once. Emit into both sprints and close the ordering explicitly.
>
> Add the co-writer content assertion to each writing task's Verification Commands as well: a path-scoped diff count verifies the presence of that task's own edit and can never show the absence of another writer's loss, so it cannot be the control for a shared file no matter how rigorously it is applied.

On the default path of [Steps 4-7](plan-Part-2-GatherAndGenerate.md#steps-4-7-generate-files), put the emitted rows, gates and ordering edges in the bodies files or the spec, then rebuild. Never edit a built file, because the next `build` prints `CHANGED:` and exits 2. `--force` is not the route, because it discards that edit. On the fallback path and on a scaffold pass, no build manifest guards the files, so write the emissions into the plan files as the table says.

Record the matrix's outcome — the shared paths found and how each pair was closed, or `no shared paths` — in the Step 9 confirmation block.

### Step 9b: Post-Pass Harmonization

**Runs on every pass, including a single-sprint pass.** It runs after every sprint's files exist and **before** the Step-10 review gate. Handler text and template drift apart even in serial authoring. At `n_sprints_scaffolded_this_pass == 1`, Step 10 still offers "Skip to /planwise run", so a skipped sweep lets drift reach execution with no review.

The three deviation classes in [`references/scaffolding-hygiene.md`](../references/scaffolding-hygiene.md) §8 accumulate whenever plan files are authored from one template set, in parallel or in a single-sprint pass. The scaffolder is the cheapest place to catch them, because it still holds every file it just wrote: at authoring time a rename has no consumers, while after the fact the same rename is an edit sweep through every citing task file across every sprint.

Sweep this pass's own output for all three classes, then harmonize what surfaces:

| Class | Sweep | Harmonize to |
|-------|-------|--------------|
| **A — section-header drift** | The gate grades each `##` heading the orchestration, sprint plan and task-file templates mark with a bare `<!-- REQUIRED -->`. It also grades each `##` heading marked `REQUIRED for DELEGATED mode` in an Orchestration whose `**Mode:**` line reads DELEGATED, and each Recovery template `##` heading with no OPTIONAL marker. A missing Recovery section whose text is gone means a cut file. Write that file again whole from the template, never a bare heading. `Grep` the rest across every Orchestration, Sprint Plan and task file this pass authored: each other conditional `##` heading in the files where its condition holds (for example `## Session Start Census` in a file that asserts a live-tree figure), and each template `###` heading. A heading whose hit count is below that file count is missing from the remainder | The template's exact wording, restored in every file that dropped it |
| **B — template lines omitted** | The gate reports each missing template line, counted outside code fences: `**Total Estimated:**` and `**Mode:**` in an Orchestration, `**Total Sessions:**` in a Master Plan, each `- [ ] **{Label}**` item of the Orchestration template's `## Post-Session Checklist`, and each `##` line of a DELEGATED Orchestration's skeleton fence. A checked box still counts, and a reworded label counts as missing | The line restored wherever it is absent, with the template's wording. A skeleton line returns with its whole block |
| **C — `Scaffold-{Abbrev}/` absent** | `Glob` for `Exec-{Abbrev}/` first: absent ⇒ the plan is still at Discovery and this class does not apply. Present ⇒ `Glob` for `Scaffold-{Abbrev}/` | The folder created, per `scaffolding-hygiene.md` §8 Class C |

On the default path of [Steps 4-7](plan-Part-2-GatherAndGenerate.md#steps-4-7-generate-files), put each repair in the bodies files or the spec, then rebuild. Never edit a built file, and `--force` is not the route, for the reasons Step 9a gives. On the fallback path and on a scaffold pass, repair the files in place as the table says.

**A script runs the Class B and Class C sweeps and the graded part of Class A, on every pass.** On the fan-out path, the orchestrator dispatches `planwise:scaffold-harmonizer` (`handlers/plan-scaffolding-Part-2-FanOut.md`). The harmonizer runs the gate below and harmonizes what it reports. On the inline path, the orchestrator runs the same command itself:

```
python -B "{plugin_root}/scripts/scaffold_deviations.py" check {exec_dir}
```

`{exec_dir}` is the plan's `Exec-{Abbrev}/` folder for a scaffold pass. For a standard pass, which has no `Exec-` folder, it is the plan's own folder, `{plans_dir}/{PlanName}/`. The gate grades Class C only when the folder is named `Exec-{Abbrev}`, so a standard pass always reports `C=0`. The gate prints one `CLASS_A`, `CLASS_B` or `CLASS_C` line per deviation, then a final `deviations: A=<n> B=<n> C=<n>` line. Exit 0 means clean, and exit 1 means deviations were found. Exit 2 means the path is missing or not a folder, a template is unreadable (`ERROR: template unreadable`), or a plan file is unreadable or not UTF-8 (`ERROR: cannot read plan file <path>`). The gate grades the `REQUIRED for DELEGATED mode` `##` headings of a DELEGATED Orchestration. It does not grade the other conditional `##` headings or the `###` headings, so the orchestrator runs the Class A row's `Grep` sweep for them on both paths. Step 9's confirmation block records the gate's `deviations:` total line and the result of that `Grep` sweep.

**A second script reconciles the token estimates, on both paths.** After the deviation gate, the orchestrator runs:

```
python -B "{plugin_root}/scripts/estimate_reconcile.py" check {exec_dir}
```

It reads each level that `references/scaffolding-hygiene.md` §11 lists, and the derived `surface-*`, `writeset-*` and `master-*` cells. A `MISMATCH` line is a drift above 10%, above 3% at `task-self`, or any at the exact `surface-rows`, `surface-files`, `master-count` and `master-files`. The last line is `estimates: sessions=<n> mismatches=<m> unread=<u>`. Exit 1 means a mismatch, and exit 2 a usage or read error. Repair a mismatch where this step repairs a deviation, then run the check again. Outside the default path, `token_saver.py --scan --plan {plan_path} --write-estimates --task {task file}` re-rolls a task's figures. Step 9's confirmation block records the `estimates:` line and names each `UNREAD` line.

> [!constraint] The Output-Naming Scheme Is a Pass-Level Decision, Not a Per-Sprint One
> Task-output filenames may number by **task** ordinal or by **session** ordinal. Either is fine. Mixing the two across sprints in one pass is not.
>
> WRONG — each sprint picks its own scheme, and the single-session sprint hides which one it used:
> ```
> Sprint-01 (1 session):  {Abbrev}-S01-01-{Topic} … {Abbrev}-S01-05-{Topic}   ← numbered by TASK
> Sprint-02 (3 sessions): {Abbrev}-S02-02-{TopicA/B/C}                        ← numbered by SESSION
> ```
> Read across sprints, `{Abbrev}-S01-02-…` parses as sprint-session when it is in fact sprint-task. A single-session sprint never reveals which scheme it used, so the ambiguity stays invisible until a later multi-session sprint picks the other one — by which time every consuming task file cites the old names and harmonizing means editing every citation.
>
> CORRECT — one scheme, chosen for the pass and applied to every sprint in it:
> ```
> Sprint-01 … Sprint-{N}: all task outputs numbered by the SAME ordinal,
>                         with the topic disambiguating within a number
> ```
> Choose the scheme once, apply it uniformly including to single-session sprints, and state the choice in the Master Plan rather than leaving it implicit.

Record the outcome — the classes found and what was harmonized, or `clean` — in the Step 9 confirmation block. Step 10's review then **confirms** the sweep instead of discovering the drift. The review-side checks stay in force regardless: they are what still catches a hand-authored or resumed scaffold that skipped this step.

### Step 10: Plan Review Gate

After outputting the Step 9 confirmation and running Step 9b, offer plan review options.

In a chain turn, as [`plan.md`](plan.md) heading "Step 0: Detect Mode" defines it, the chain takes its review branch at the Final Boundary of [`plan-chaining.md`](plan-chaining.md), and runs this step only at stage `close`. Every other turn runs this step as written, the Mega-Scaffold review gate included, even with `context.plan_auto_run` true.

**`skip_review` branch.** With `context.skip_review` true, ask neither question below. Print `Plan ready. Run: /planwise run @{first Orchestration path}` and end the step. The key also skips the mandatory review of a plan with 2 or more sprints, so it overrides the Mega-Scaffold Gate below. With the key false or absent, the gate and the questions run as written.

**Mega-Scaffold Gate — count sprints authored this pass.**

Before presenting the review options, count `n_sprints_scaffolded_this_pass` — the number of distinct Sprint Plan files this `/planwise plan` invocation authored. For a standard single-sprint plan, this is 1. For an inline mega-scaffold (`/planwise plan --scaffold` against Meta-Plan output, or a multi-sprint `/planwise plan` session that authored 2+ Sprint Plan files in one pass), this can be 2 or more.

If `n_sprints_scaffolded_this_pass ≥ 2`, the "Skip to /planwise run" option is REMOVED from Question 1 below — `/planwise review` becomes mandatory. The rationale and full rule live at `references/scaffolding-hygiene.md` §11 (Mega-Scaffold Review-Gate); the short version is that inline mega-scaffolds trade per-sprint authoring-time self-review for speed, and the post-scaffold review gate is what catches the EI header⇄Cross-References hygiene defects that otherwise ride into execution.

<!-- AUTO-MODE: convenience -->
<!-- Default: auto-review in this session. -->
Use `AskUserQuestion` with:

**Question 1: Plan Review Approach**

*If `n_sprints_scaffolded_this_pass == 1` (standard single-sprint plan):*

- "Auto-review with /planwise review" (Recommended) -- Spawn a subagent to validate the plan and return findings
- "Review manually first" -- User will review plan files before executing
- "Skip to /planwise run" -- Proceed directly to execution

*If `n_sprints_scaffolded_this_pass ≥ 2` (mega-scaffold — review is MANDATORY per `references/scaffolding-hygiene.md` §11):*

- "Auto-review with /planwise review" (Recommended) -- Spawn a subagent to validate the plan and return findings
- "Review manually first" -- User will review plan files before executing

(The "Skip to /planwise run" option is intentionally omitted for multi-sprint scaffolds. If review must legitimately be deferred — e.g., a follow-up session is scheduled — record the deferral in the Master Plan's Status note rather than skipping the gate.)

<!-- AUTO-MODE: convenience -->
<!-- Default: this session; switch to new session if > 3 sprints or > 10 task files. -->
**Question 2: Review Context** (show only if Question 1 = auto-review)
- "Run in this session" (Recommended for standard plans) -- Subagent gets fresh context; no token budget concern
- "Run in a new session" -- Output the command for user to run separately; recommended if this was a large scaffolding session

**If auto-review + this session:**

Spawn the review as an Agent subagent:

```
Agent(
  subagent_type: "general-purpose",
  description: "Plan review for {Abbrev}",
  prompt: "Run /planwise review {plan-folder-path}. Return: verdict, finding counts
          by severity, systemic finding count, and report file path."
)
```

Present the subagent's results to the user:
- If **APPROVED** -- "Plan validated. Ready to execute with `/planwise run @{orch-path}`"
- If **NEEDS_FIXES** -- "Review found issues. Fix findings in the report, then re-run `/planwise review` or proceed to `/planwise run`"

**If auto-review + new session:**

Output:
```
To review this plan, run in a new session:
/planwise review {plan-path}
```

**If manual review or skip:** No additional action needed.

A comment or an answer here that changes what the plan must do goes into the requirements copy, by item 4 of the [Requirements Capture Step](plan.md#requirements-capture-step).

---

## Validation Checklist

Before completing `/planwise plan`, verify:

```
[ ] Abbreviation is 2-4 chars and unique
[ ] Master Plan has Vision and Sprint Overview
[ ] COMPLETENESS — Sprint Plan files on disk == Sprint Overview rows in the Master Plan
    (minus any sprint listed under `## Deferred Authoring`). Count both; a mismatch FAILS.
[ ] COMPLETENESS — Session folders on disk == Sessions-table rows summed across all Sprint
    Plans (minus any session listed under `## Deferred Authoring`). Count both; a mismatch FAILS.
    Both checks are counts that can fail, not prose to affirm. Run them by Glob-ing
    `Sprint-*/` and `Sprint-*/Session-*/` and comparing against the declared tables — a plan
    that declares 6 sprints and authored 1 must FAIL here and name the 5 it did not author.
[ ] Every Sprint Plan has Objective and Sessions table
[ ] Orchestration has Task List
[ ] Orchestration has Task Files table with links
[ ] Task files exist (one per task, numbered 01, 02, 03...)
[ ] Task files follow naming: {Abbrev}-S{XX}-{YY}-{##}-{Agent}-{Task}.md
[ ] Recovery file initialized
[ ] Outputs/ folder created
[ ] If the Master Plan cites {Abbrev}-Design-Document.md, that file exists beside the Master Plan
[ ] All files follow naming conventions
[ ] Plans index regenerated (generate_plans_index.py --write; no hand-written row)
[ ] Session token estimates validated (< `practical_session_limit` per session — 100K on Pro, 400K on Max; see `references/session-context-budget.md` §5)
[ ] Each task has a bottom-up estimate: (Required Context tokens) + (output tokens) <= task estimate
[ ] The build or the write-back wrote the derived cells (Session Surface block, Write-Set sizes, master Write-Sets and total), none by hand, and Step 9b's `estimate_reconcile.py check` reports no `surface-*`, `writeset-*` or `master-*` MISMATCH, with each `UNREAD` line at those levels named in the Step 9 confirmation block
[ ] Every file a task's Execution Steps or Notes for Agent read has a measured Required Context row. A Grep, an Edit and a prerequisite Recovery.md read count. A pinned block and a DELEGATED later task's base take no row (references/task-content-fidelity.md §9.A.17, Check 123)
[ ] Every plan-level id a task names (a D{n}, H{n} or similar that a Master Plan or a design file, `*-Design.md`, `*-Design-Document.md`, `*-Design-Spec.md`, `*-Design-Reference.md` or a `-Part-N-` file of one, defines) is defined in the task file, or its defining file's section is a Required Context row (references/task-content-fidelity.md §9.A.19, Check 136)
[ ] If DELEGATED: each task estimate + 54K overhead < `context_window` (200K on Pro, 1M on Max)
[ ] Execution Strategy declared in Orchestration (DIRECT or DELEGATED)
[ ] If any DELEGATED trigger fires, counting no task whose `**Runs In:**` line says main session -> Strategy is DELEGATED (references/session-plan-requirements.md § Execution Strategy (Set by Planner))
[ ] If DELEGATED: Orchestration Required Context = plan files only
[ ] If DELEGATED: the template's `> [!constraint] Mandatory Context Boundary` callout (Reviewer Check 012) lists what orchestrator never reads
[ ] If effective Token Saver on (plan Master-Plan `Token Saver:` field over the project `context.token_saver` default) — the Step 8c large-file scan was **run, not reproduced by hand**, and its exit code recorded: `python "{plugin_root}/scripts/token_saver.py" --scan --plan {plan_path} --config {config}`. **Exit 0 ticks this box.** A non-zero exit names the Warn+ files: each needs a backlog item, a cost-reason Critical needs its task flagged `1M-exception`, and a read-reason finding is advice, never `1M-exception`. A file over one default Read page has three read routes: read it whole with `allow_large: true` (Claude Code v2.1.296 or later), read it in `offset`/`limit` pages, or Grep for the section you need. Name `allow_large` only when the project's `context.verified_cli_version` is v2.1.296 or later. Below that version, or with no recorded version, the routes are pages and Grep only. For a core or to-be-edited file, consider a split or refactor. That is advice, not a gate: an over-cap file stays readable and blocks no work. Re-run until it exits 0, or record per remaining file why it stands. Keep generated artifacts a runner reads under the line/byte/token read gates where you can. This item is the tool's exit code, not a judgement — a ticked box with no run behind it is the failure the scan exists to prevent
[ ] If Discovery → Scaffolding: Multi-tier extraction tiers documented in EI header (Tier 1 + Tier 2 + Tier 3 where applicable)
[ ] If Discovery → Scaffolding: Deferred/Out-of-Scope Log present per sprint
[ ] If Discovery → Scaffolding: Retention threshold ≥ 80 % per EI section (auto-reject below)
[ ] If Discovery has user-action gates outside /planwise run: Master Plan Status is IN_PROGRESS with `awaiting {user action}` note (per `references/session-execution-protocol.md` Discovery / Meta-Plan Status section)
[ ] Scope favors the coherent treatment — no known-partial fix is planned without a recorded constraint and a named residual defect (see the callout below)
```

### Deferred Authoring

Authoring a later sprint is sometimes correctly postponed — a sprint whose design depends on what an earlier sprint finds cannot be written honestly up front. Deferral is legitimate. **Silent deferral is not**, because an unauthored sprint and a forgotten sprint look identical on disk.

Declare it in the Master Plan, so the two completeness checks above can pass against a declared subset instead of forcing every plan to author everything:

```markdown
## Deferred Authoring

| Sprint / Session | Not authored because | Unblocked when |
|------------------|----------------------|----------------|
| Sprint-{XX} ({Name}) | {why its design depends on an earlier sprint's finding} | {the concrete trigger} |
| Sprint-{XX} Session-{YY} | {reason} | {trigger} |
```

Each row names a concrete trigger, not "later" — the trigger is what a future session tests to know the deferral has expired.

> [!pitfall] Read the Deferral Set From the FIRST Column Only
> The "Unblocked when" cell routinely names another sprint (*"Sprint-01 Recovery shows COMPLETE"*). A check that scans the whole section for `Sprint-NN` counts those trigger mentions as deferrals, over-counts the deferred set, and can subtract away a sprint that was never declared deferred at all — masking the shortfall the check exists to catch. Parse the **Sprint / Session column** only.

> [!constraint] A Deferral Is Declared or It Is a Shortfall
> WRONG — the Master Plan declares 6 sprints, the pass authors 1, the checklist is affirmed as prose, and the plan reports success. Every later session has to be authored mid-execution, in a session whose context budget was sized for running tasks rather than writing them.
>
> CORRECT — either author all `{sprint_count}` sprints and all `sum({session_count[XX]})` sessions, or list the unauthored ones under `## Deferred Authoring` with a trigger apiece. The completeness checks subtract the declared rows and still fail on anything undeclared.

An absent instruction reads as a boundary: without this section, an authoring agent that produced one session of one sprint can pass the checklist and assert the shortfall was prescribed. The counts above are what make that claim testable.

> [!practice] Plan the Right Fix, Not the Easy Fix
> When scoping reveals two treatments — a complete one that touches more surface (a full renumber, a schema migration, propagating a change through every consumer) and a narrower patch that leaves known incoherence behind — scope the complete treatment and cost it honestly. Budget pressure is answered by SPLITTING the coherent fix across tasks or sessions (see `references/session-context-budget.md` § Task-Level Estimation, and the [Task Sizing Categories](plan-Part-4-TaskFilesAndEstimates.md#task-sizing-categories) table in Step 8c), never by shrinking it into a partial fix that is cheaper to execute. If a real constraint genuinely forces the partial path (an interface external consumers depend on, an irreversible boundary, a user-set deadline), record the constraint and the residual defect in the plan so the gap is a visible decision, not an accident. Overall project quality comes from doing the hard thing once, not the easy thing twice. Full principle, exception clause, and stage table: [do-the-hard-things.md](../references/do-the-hard-things.md).

---

