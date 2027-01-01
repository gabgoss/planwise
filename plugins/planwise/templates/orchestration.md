# Orchestration Template

Use this template when creating `{Abbrev}-S{XX}-{YY}-Orchestration.md`.

---

```markdown
# Session Orchestration - {ABBREV}-S{XX}-{YY}: {Session Name}

**Session ID:** {ABBREV}-S{XX}-{YY}
**Sprint:** {XX} - {SprintName}
**Status:** PLANNED
**Sprint Plan:** [{Abbrev}-S{XX}-Sprint-Plan.md](../{Abbrev}-S{XX}-Sprint-Plan.md)
**Recovery:** [{Abbrev}-S{XX}-{YY}-Recovery.md]({Abbrev}-S{XX}-{YY}-Recovery.md)
**Review:** not reviewed
<!-- from: prerequisite -->
**Prerequisite:** {previous sessions whose results this session uses, each as its full session ID and the word COMPLETE, or "None" when no task of this session uses an earlier result}
<!-- /from: prerequisite -->

<!-- Scaffolding CONFIRM block placeholder:
     When this orchestration is part of a scaffolded plan, ensure the handler emits the CONFIRM block
     before reading Consolidated Context parts. See handlers/plan-scaffolding.md Scaffolding Step 1
     and references/scaffolding-hygiene.md §1. -->

---

## Session Objective <!-- REQUIRED -->

<!-- from: objective -->
{2-3 sentences describing what this session accomplishes}
<!-- /from: objective -->

---

## Required Context Files <!-- REQUIRED -->

<!-- DIRECT mode: list all context files needed for the session -->
<!-- DELEGATED mode: list ONLY plan files (Orchestration, Recovery, task files); scaffold_render.py drops the three reference-doc rows below -->
<!-- Heavy context files go in individual task file Required Context sections -->

<!-- from: reads -->
| Priority | File | Purpose |
|----------|------|---------|
| 1 | `session-planning-protocol.md` | Planning hierarchy, delegation, checklists |
| 1 | `session-context-budget.md` | Token budget, context loading |
| 1 | `session-plan-requirements.md` | Required files, task templates |
| 2 | `{Abbrev}-Master-Plan.md` | Project overview |
| 3 | `{Abbrev}-S{XX}-{YY}-Recovery.md` | Resume point |
<!-- /from: reads -->

---

## Execution Strategy <!-- REQUIRED -->

<!-- from: strategy -->
**Mode:** {DIRECT | DELEGATED} <!-- REQUIRED -->
**Reason:** {Why this mode — e.g., "3 sequential Opus tasks each needing fresh context"}
**Triggers:** `Mode: DELEGATED` is mandatory when a trigger of `references/session-plan-requirements.md` § Execution Strategy (Set by Planner) applies
<!-- /from: strategy -->

### Context Boundary <!-- REQUIRED when: mode is DELEGATED --> <!-- CONDITIONAL — DELEGATED mode only -->

> [!constraint] Mandatory Context Boundary <!-- REQUIRED -->
> In DELEGATED mode, the orchestrator reads ONLY plan files (Orchestration, Recovery, task files). Heavy context files (Consolidated Context parts, reference docs, source code) are read by subagents only. The one exception: the orchestrator also reads the Required Context of a task whose `**Runs In:**` line says main session, when it runs that task itself.
>
> WRONG (orchestrator reads heavy context):
> ```
> Orchestrator reads:
> - Orchestration, Recovery, task files
> - Consolidated Context Part 4 (large file)   ← blows budget; defeats DELEGATED
> ```
> CORRECT (orchestrator reads only plan files):
> ```
> Orchestrator reads:
> - Orchestration, Recovery, task files
> Orchestrator NEVER reads:
> - Consolidated Context parts, reference docs, source code
> ```

<!-- from: boundary -->
**Orchestrator reads:** Orchestration, Recovery, task files (plan files only), and the Required Context of a main-session task it runs itself
**Orchestrator NEVER reads:** {list the heavy files — Consolidated Context parts, reference docs, source code} (except as the Required Context of a main-session task it runs itself)
**Subagents read:** Per-task Required Context (each subagent gets a fresh window sized by the **dispatched model** — 200K for Haiku 4.5, 1M for every other current model — regardless of the parent tier; see `references/session-context-budget.md` § Subagent Context Window). The window size does not replace the flag: the window says what the dispatched model can hold, while the flag says the task is over the per-task ceiling and was routed on purpose. A task whose estimate plus the runner overhead exceeds the session target still carries `1M (cost)` in its `**Token Budget:**` exception field, and the plan-time scan fails a task that lacks it
<!-- /from: boundary -->

<!-- from: overhead -->
**Subagent overhead:** Each subagent's window holds about {run:overhead_window} tokens before any task work begins, and the per-task ceiling counts {run:overhead_ceiling} tokens of runner overhead. A task's estimate plus the window figure stays below the window of the **dispatched model** (Haiku 4.5 200K, every other current model 1M), never the parent `context_window`. See `references/session-context-budget.md` § Subagent Context Window for the start cost to assume while none is measured, and its § Task-Level Estimation for the estimation formula
<!-- /from: overhead -->

<!-- Uncomment when any task's declared Output is under `.claude/**` — declares the
     expected permission round-trip (see references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md §14):
> [!note] Task {NN} edits `.claude/**`
> The harness permission classifier gates these writes independently of planwise
> authorization. `/planwise run` invocation does not pre-clear it: expect a user
> permission prompt mid-task, expect per-call (not all-or-nothing) denials, and
> expect that some denials may not be clearable at all. Recovery records the
> applied-vs-denied list on first denial. -->

---

## Session Task List <!-- REQUIRED -->

<!-- from: tasks -->
| # | Task | Agent | Est. Tokens | Depends On |
|---|------|-------|-------------|------------|
| 1 | {Task 1} | Haiku | ~{X}K | - |
| 2 | {Task 2} | Sonnet | ~{X}K | 1 |
| 3 | {Task 3} | Opus | ~{X}K | 2 |

**Total Estimated:** ~{XX}K tokens <!-- REQUIRED -->
<!-- /from: tasks -->
<!-- Reconciliation: this total MUST equal the sum of Est. Tokens above.
     This session's total MUST match the Est. Tokens in the Sprint Plan Sessions table. -->

<!-- from: window -->
<!-- /from: window -->

---

## Session Surface <!-- REQUIRED --> <!-- CONDITIONAL — absent in a plan built before this block -->

This block lists the session's plan files and the files its tasks' Required Context rows name, each priced once. This is not the orchestrator's read list.

The size cells of a file a task cites copy the Required Context row that the task's `**Measured:**` footer pins. See `references/session-context-budget.md` for the conversion rates.

<!-- from: surface -->
| Path | Role | KiB | ~Tokens | Cited By |
|------|------|----:|--------:|----------|
| `{path}` | {Role} | {K} | ~{X}K | {Cited By} |

**Session surface:** ~{S}K tokens over {F} files (information only)
<!-- /from: surface -->

---

## Dispatch Layers <!-- REQUIRED when: mode is DELEGATED --> <!-- REQUIRED for DELEGATED mode -->

<!-- from: layers -->
**Declared layers:** L1 = {1, 2} · L2 = {3} · L3 = {4, 5} · L4 = {6, 7}
<!-- /from: layers -->

<!-- A layer is the set of tasks whose `Depends On` are all satisfied at the same
     point. Multi-member layers dispatch in parallel, so each one needs its
     write-target intersection COMPUTED — never annotated "disjoint target files"
     and left unshown. See references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md §17. -->

### Computed Write-Target Intersection <!-- REQUIRED when: mode is DELEGATED --> <!-- REQUIRED for DELEGATED mode -->

Collect every member task's `**Output:**` paths; intersect them pairwise. Also collect each member's Required Context and step text, and list every layer-mate `**Output:**` path it reads. Show the result for every layer, including the empty ones — an `∅` is as much a computation as a conflict, and leaving it implicit is what makes the claim unfalsifiable. Lint Check 59 compares each member's part of the `Member write-targets` cell with that task's `**Output:**` line. Separate one member's part from the next with a slash that has a space on each side, in the order of the `Members` cell. The lint skips a row whose part count differs from its member count.

In `Allocates from`, name each shared next-free namespace a member takes a value from (a reviewer-check number, a catalog row, a section number), or write `∅`. Two members that name one namespace collide even when their write-targets are disjoint.

<!-- from: collisions -->
| Layer | Members | Member write-targets | Intersection | Reads from a layer-mate's Output | Allocates from | Verdict |
|-------|---------|----------------------|--------------|----------------------------------|----------------|---------|
| L1 | {1, 2} | `{path-a}` / `{path-b}` | ∅ | ∅ | ∅ | ✅ disjoint — parallel stands |
| L2 | {3} | `{path-c}` | ∅ | n/a | `{namespace}` | ✅ single member |
| L3 | {4, 5} | `{path-d}`, `{path-e}` / `{path-e}` | `{path-e}` | ∅ | ∅ | ❌ NOT disjoint — serialized: 5 after 4 on `{path-e}` |
| L4 | {6, 7} | `{path-f}` / `{path-g}` | ∅ | 7 reads `{path-f}` (Task 6's Output) | ∅ | ❌ NOT parallel — 7 moved to a later layer, Depends On: 6 |
<!-- /from: collisions -->

<!-- A non-empty intersection has exactly four dispositions, per
     references/agent-orchestration-delegated.md §1.13: serialize the pair,
     shard the target, route deltas to a single writer, or cap parallelism with
     genuinely disjoint regions inside the file. Name the one chosen — a bare
     "disjoint" annotation is not a disposition.

     A shared next-free IDENTIFIER (reviewer-check number, catalog row, section
     number) is a write target too, even when the tasks write different files:
     both members read the same live maximum and allocate the same value. The
     `Allocates from` column above records it. Either resolve each member's number
     pre-dispatch and inject it as a literal (references/agent-orchestration-delegated.md §1.6),
     or serialize the allocating tasks.

     A summary or report file that several tasks feed takes the main session as
     its writer, named here at planning. Runners return rows as text or as a
     small Outputs file, and the orchestrator applies one Edit. Claude Code may
     refuse a subagent's Write of a report-shaped file, and the cause is not
     established (references/agent-orchestration-delegated.md §1.13). -->

> [!constraint] Per-task gates are scoped to that task's own outputs <!-- REQUIRED -->
> The working tree accumulates every layer member's edits with no commit between dispatches. A count asserted repo-wide by a task that edited some of them false-fails — and inside a parallel layer the reading depends on completion order, so it false-fails non-deterministically, which reads as flakiness rather than as a defect.
>
> WRONG — repo-wide count, asserted by a task that edited one file:
> ```
> {vcs} diff --name-only {shared/dir}/ | wc -l   # MUST equal edited-file count
> ```
> CORRECT — scoped to this task's own declared Output paths:
> ```
> {vcs} diff --name-only -- {this task's declared output paths} | wc -l   # 1
> ```
> Keep the repo-wide form only in a **session-closing sweep task**, where the whole-session delta genuinely is the subject. Write `session sweep` in the comment of each such gate, as in `# session sweep: MUST equal 3`; lint Check 28 skips a gate with that note only in the last task file of the session folder.

---

## Success Criteria <!-- REQUIRED -->

<!-- from: criteria -->
- [ ] {Measurable criterion 1}
- [ ] {Measurable criterion 2}
- [ ] {Measurable criterion 3}
<!-- /from: criteria -->

---

## Session Start Census <!-- REQUIRED when: facts has drift --> <!-- REQUIRED when any task gate or step asserts a live-tree figure -->

Every figure a task gate or step asserts about the live tree (a file count, a split boundary, a scan-set size, a line-ending tally) is one row here, never a bare literal in the task file. The task file names the row as `{census:<name>}`.

<!-- from: census -->
| Name | Scaffold value | Artifact | Commit | Date | Re-measure command | On drift |
|------|----------------|----------|--------|------|--------------------|----------|
| `{ref_count}` | {104} | {references/*.md} | {short SHA} | {census_ref_date} | {runnable command that prints the count} | substitute |
| `{split_boundary}` | {last file of the first half} | {sorted file list} | {short SHA} | {census_split_date} | {runnable command that prints the boundary name} | halt |
| `{crlf_tally}` | {CRLF files / LF-only files} | {references/*.md} | {short SHA} | {census_crlf_date} | {runnable command that prints the tally} | substitute |
<!-- /from: census -->

Before the first dispatch the orchestrator runs every row's command at the session base and writes `CENSUS {name} = {session-base value} (scaffold {value}; {artifact} at {commit}; {run:census_written_date})` to Recovery Key Findings.

A `substitute` row takes the session-base value. A `pinned` row keeps its scaffold value, because the figure records the tree before an upstream change lands, such as a file's last commit at scaffold time. Its Recovery line carries the scaffold value after the `=` and reads `pinned; re-measure` where the other rows read `scaffold`, so a resume reads the value in force. A moved re-measure on a `pinned` row is no finding. A `halt` row whose value moved is a structural finding at CONFIRM, because the figure decides a task's Output paths or a layer's write-target intersection. Two tasks that split one list read the same row.

A "this task wrote no path under X" gate takes no census row, because a dirty-path count moves whenever another session edits on a shared tree. At dispatch the orchestrator records `git rev-parse HEAD` as `{dispatch sha}`. It writes the before list of paths under X at dispatch and the after list at return. It builds the peer-owned list from the Step 1.1b attribution and the peer commits, minus every path inside the task's possible write set. It then runs `python -B "{plugin_root}/scripts/path_set_gate.py" {after list} {before list} {peer-owned list}`. See `references/verify-before-cite.md` §9.B.24 item 4.
Exit codes: 0 every path has an owner. 1 lists each unexplained path as `UNEXPECTED`, and that is the only failing case. 2 means the gate did not run, so correct the lists and run it again.

Write each list with the `list` form below. It runs the three listings and writes their sorted union, LF-only. It names no git, so a worktree session runs it. The union holds the dirty paths, the untracked paths and the paths of every commit since `{dispatch sha}`. Each path is relative to the repository root, and a rename lists both names. The commit leg is empty at dispatch, so one command shape serves both lists. An ignored file is not listed. A repository under `{X}` takes its own run with `--repo`. Write every list outside `{X}`, so no list names another. A path already dirty before dispatch and edited again is in both lists, so the check cannot see it. The old count could not see it either.

The orchestrator classes each commit in `git log --format=%H {dispatch sha}..HEAD`. For a commit that a peer session made, it starts the peer-owned list with `python -B "{plugin_root}/scripts/path_set_gate.py" list --commit <sha> --out {peer-owned list} -- {X}`, with one `--commit` for each such commit. It then appends each dirty path that a peer owns, copied from the after list so its spelling matches, and removes every path inside the task's possible write set. An unclassed commit counts as this plan's, so its paths fail the gate. A `git diff {base}` listing reads every commit after the base, a peer's included, so it is never this gate's input.
Exit codes: 0 the list is written. 2 means it is not: read the `Error:` line, and compare nothing until the list is written.

> [!constraint] A "wrote nothing under X" gate compares path sets, not a count <!-- REQUIRED -->
> WRONG — a dirty-path count against a census value. Another session's edit moves the count, and every task reports a failed gate:
> ```bash
> git status --porcelain -- {X} | wc -l   # expect {census:code_dirty_base}
> ```
> CORRECT — the script's listing at dispatch and again at return, then the path-set gate:
> ```bash
> python -B "{plugin_root}/scripts/path_set_gate.py" list --since {dispatch sha} --out {before list} -- {X}
> python -B "{plugin_root}/scripts/path_set_gate.py" {after list} {before list} {peer-owned list}   # expect exit 0
> ```

Before each dispatch the orchestrator runs the preflight set checks: `python -B "{plugin_root}/scripts/dispatch_preflight.py" overlap --candidate {run:overlap_task_file} --running {running task files, or none}` (Output paths shared with a running task; `none` is the empty set for this slot and for `--recoveries`, and the check then exits 0), `python -B "{plugin_root}/scripts/dispatch_preflight.py" prereq --sprint-plan {census_sprint_plan}` (enumerated prerequisites against the member set derived from the plan folder that holds this sprint's folder. Only the sprint-level prerequisite lines under the Sprint Plan's `## Prerequisites` heading are read, and no line elsewhere in the plan. `not checked` means no quantified line was compared), `python -B "{plugin_root}/scripts/dispatch_preflight.py" siblings --since {census_scaffold_date} --recoveries {closed sibling Recovery files, or none} --edit-set {file naming the edit and sweep paths}` (sibling Files Modified that meet the edit set), and `python -B "{plugin_root}/scripts/dispatch_preflight.py" decomposition --matrix {run:surface_matrix} --output {run:consolidated_output}` (matrix rows against output sections, both ways). `python -B "{plugin_root}/scripts/dispatch_preflight.py" upstream --candidate {run:upstream_task_file} --plan-root {run:plan_root}` resolves each Required Context `Outputs/` path against the live listing. On `drift` pass the live name in the spawn prompt and log it in Recovery. On `missing` HALT. On `ambiguous` report the hits and never pick one.
Exit codes: 0 the check is clean. 1 lists the difference, so settle each line before the dispatch. 2 means the check did not run, such as `not run` for a Sprint Plan with no `## Prerequisites` section, so record it as not run, never as a pass.

---

## Recovery Protocol <!-- REQUIRED -->

Update `{Abbrev}-S{XX}-{YY}-Recovery.md` after EACH task completion.

---

## Spawn-Prompt Skeleton <!-- REQUIRED when: mode is DELEGATED --> <!-- REQUIRED for DELEGATED mode -->

<!-- Fill this in. Do NOT replace it with a prose summary of what the spawn
     prompt will contain — a summary carries only the clauses its author
     happened to recall, and the procedural checks are the ones that vanish.
     Full rule: references/agent-orchestration-delegated.md §1.8. -->

Before each dispatch, run the output check of the Orchestrator Post-Dispatch Checklist with `--snapshot`, so its compare counts only what the task wrote. For a folder, name the files it held before the first dispatch, also on a re-dispatch. When that leaves no file to name, take no snapshot. Exit 2 saved nothing: correct the command and run it again before the dispatch.

<!-- from: prompt -->
```markdown
You are dispatched to execute ONE task: {prompt:task_id}. The session has other tasks;
you DO NOT execute them.

Execute the following task YOURSELF, directly, with your own tool calls. Do NOT
spawn, dispatch, or delegate to any other agent (no Agent tool calls) —
you ARE the task-runner.

Task file:        {prompt:task_file}
Session ID:       {Abbrev}-S{XX}-{YY}
Plugin root:      {prompt:plugin_root}
Project root:     {prompt:project_root}
Output directory: {prompt:output_dir}
Recovery file:    {prompt:recovery_file}  (omit when another task runs at the same time or the task is blind)
Dispatched with:  {prompt:dispatched_with}  (the ids of the tasks that run at the same time, or none)
Base commit:      {Abbrev}_S{XX}_BASE={prompt:base}  (the base in force for this session, per `references/gate-diff-baseline-pinning.md` section 8.6; omit when no task gate runs git diff)
Census:           {prompt:census}  (one name=value pair per census row, with its session-base value. A `pinned` row passes its scaffold value. Omit when no task gate names a census row)
Pinned blocks:    {prompt:pinned_blocks}  (each block as its name, a colon and its text, verbatim; omit when no step or note names a block outside Required Context)
Scratch prefix:   {prompt:task_id}-  (start every scratch file name with this prefix; never read a scratch file you did not write in this run)

## HARD CONSTRAINTS (non-negotiable)
Execute ONLY {prompt:task_id}. Do not start any other task in the session even if the
Recovery file lists it as PENDING. Files you may write: {prompt:write_list}.
Files you may read: {prompt:read_list}  (omit when the Required Context names every read)

1. Modify ONLY the files named on this task's Output line. Every other Required Context file is read-only. Exception: in sequential mode you may also write this task's own Recovery row, and add this task's Change Log, Key Findings and Files Modified entries and update Current Step in that file. Sequential mode means this prompt has a `Recovery file:` line. You may write that file even though the Output line and the file list leave it out. Read that Recovery file to do it. In parallel mode never touch Recovery.
2. Do NOT read files not listed in Required Context. The `Base commit:`, `Census:` and
   `Pinned blocks:` values above are authoritative as given: never read them from Recovery or any other file.
   A step or note that names a pinned block reads it here, never from its file.
   Read a block that the `Pinned blocks:` line does not carry from its file in Required Context.
3. Do NOT spawn sub-agents or create teams
4. If you encounter an ambiguity requiring a file not in Required Context, STOP
   and report it; do NOT expand scope. Finish every item that does not depend on it,
   write no placeholder for the held item, and return PARTIAL with one `QUESTION:` line
   in ISSUES. Never ask by SendMessage and keep working
5. Never run a git verb that rewrites the shared tree or index. The forbidden verbs:
   git stash, checkout, switch, reset, restore, clean, add and commit (exempt: stash
   list and show, clean -n, and a -N add that a Verification Command runs). To read a
   base revision, run `git show "{rev}:{path}" > {copy}`, with `-C {repo}` after `git`.
   A step that needs a forbidden verb returns BRIEF COLLISION. Staging and commits
   belong to the orchestrator
6. Permitted per Execution Step (no constraint above forbids these): {prompt:permitted}
7. Deferral: a shared identifier you defer (a check number, a catalog row, a
   section number) is returned as draft text with no number assigned. Parallel
   runners read the same live maximum, so a self-assigned number collides
8. Run every test suite, build or migration command in the FOREGROUND, with a
   timeout up to 600000 ms. Never background a command and wait for it. A command
   longer than that timeout: background it, poll its progress every 60 to 90 s,
   and halt and report after two polls with no advance
9. Install nothing: never install, update or uninstall a package, a plugin or a
   tool unless an Execution Step of this task names that exact install. Report a
   missing dependency as BLOCKED instead of installing it

## SCOPE BOUNDARY
This task operates within:
- **In scope:** {prompt:write_list}
- **Out of scope:** {prompt:out_of_scope}
- **Decision branches:** {prompt:branches}

## Operational Ceiling Notice
Filler line, delete it from the prompt: at dispatch, keep this block only when this task trips a `references/agent-orchestration-delegated.md` §1.11 threshold: more than 25 file edits, more than 30 HTTP probes, more than 100K expected context, an estimate above about 80K tokens, or more than about eight verification commands. Otherwise omit the whole block. The slot below takes the edit, the context and the turn figure, and `scripts/turn_estimate.py` prints the total and the per-dispatch figure of the turns. The block is void in DIRECT mode, where no runner is spawned. The scaffolder keeps this block and this line in the skeleton, and `scripts/scaffold_deviations.py` reports a missing skeleton `##` line as Class B.
This task approaches operational ceilings:
{prompt:ceiling}
Turn economy:
- Batch independent shell commands into one call.
- Run each pinned gate command exactly as pinned. Batching combines pinned commands and never replaces one with your own script or regex. Report a gate you could not run as pinned as not run, with the reason.
- Edit each notebook with one script, not one call per cell.
- Read a large file with Grep or offset/limit, not in full pages.
- Before a heavy step, a live execution or a run-once step, write the checkpoint. Sequential mode: set the task's Recovery row IN_PROGRESS and add a Change Log row naming the remaining steps. Parallel mode: write the pre-step evidence file only and do not touch Recovery (`references/agent-orchestration-delegated.md` §1.13).
If you reach the edit or context ceiling before completing all steps, STOP, write a partial output file documenting
what was completed and what remains, then signal completion via your final response.

## Status Block delivery (REQUIRED)
If your harness returns your final message to the orchestrator (a subagent
hand-back), make the status block that final message and do not also call SendMessage.
Otherwise deliver it by calling the SendMessage tool with to="main".
Plain-text output then does NOT reach the orchestrator.
Return the status block in the schema of section 5.B of your agent definition, in either dispatch mode.

{prompt:approval}  (omit when no gate stands before the task)

{prompt:environment}  (omit when the project declares no isolated environment)

{prompt:first_dispatch}  (omit when the session dispatched a task before)

{prompt:long_runs}  (omit when no command runs longer than five minutes)

{prompt:recovery}  (omit when the Recovery file line says enough or the task is blind)

{prompt:blind}  (omit when the task declares nothing to stay blind to)

{prompt:stop}  (omit when the task plans no stop)

Write by tool call {prompt:write_by}: write every file on this task's Output line, and in
sequential mode this task's Recovery row, by your {prompt:write_by}th tool call, even if
steps remain. Write a figure you have not found yet as `unmeasured (reason)`.
Then finish the remaining steps and update those files.

Return after writing every file on this task's Output line. Do NOT proceed to task
{prompt:next_task}.

Resume clause (a resume message to a returned runner only, never a first dispatch):
Findings to fix: {finding id} at `{file}:{line}` — {what is wrong}; one line per
finding. An Output path alone is not a finding list.
Gates to re-run: `{command}` -> {expected value}; one line per gate, pasted
inline. Never cite another task's gate by number: HARD CONSTRAINT 2 bars the
runner from reading that task file.
```
<!-- /from: prompt -->

Fill each `prompt:` slot with the value of the task, or drop its line where the note of the line says so. The slot `permitted` takes one entry per Execution Step: `Step N: launches ..., writes ..., fetches ...`. The slot `branches` takes one entry per branch of the decision rule of the task: the condition, an arrow, and the permitted write or `STOP and escalate`. The slot `ceiling` takes three lines: `- **Edit ceiling:** ~N file edits expected (ceiling: 25 per dispatch)`, `- **Context ceiling:** ~NK expected context load` and `- **Turn ceiling:** ~N tool calls expected (N per dispatch); harness limit N turns`.

Where a Verification Command in the task file holds the literal `{plugin_root}`, substitute the `Plugin root:` value above. Never copy a plugin path out of the task file. The harness limit in the slot `ceiling` is {maxTurns}, the `task-runner limit` figure that `python -B "{plugin_root}/scripts/turn_estimate.py" {task file}` prints. Where a gate holds `{census:<name>}`, substitute that name's value from the `Census:` line above.
Exit codes of `turn_estimate.py`: 0 the task fits the limit. 1 means a dispatch goes over it, so split the task into more dispatches. 2 means nothing was counted: read the `ERROR:` line, and repair the task file or the agent file that it names.

<!-- A transcript-reading or proof-loop task takes a lower figure in the slot `write_by`
     (references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md §1.17.5).
     The slot `environment` takes an ENVIRONMENT DISCIPLINE block with the interpreter, linter and
     runner paths in the platform-matched form
     (references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md §1.27).
     A runner given the `Project root:` line and no interpreter falls back to the project `.venv`
     when one exists. The slot `first_dispatch` takes the interpreter diagnostic of the session's
     first dispatch.
     The slot `pinned_blocks` takes the text of a path-scoped rule that binds an Output
     (references/agent-orchestration-delegated.md §1.6), because a spawned context inherits no
     path triggers.
     The slot `recovery` takes the PARALLEL DISPATCH block when the layer dispatches 3+ runners in
     parallel (references/agent-orchestration-delegated.md §1.13), so no runner touches the
     Recovery file. -->

---

## Orchestrator Post-Dispatch Checklist <!-- REQUIRED when: mode is DELEGATED --> <!-- REQUIRED for DELEGATED mode -->

Run this against **every** returned dispatch, before reconciling Recovery and before dispatching the next layer. A returned runner is not a completed task.

### Step 1 — Classify the return <!-- REQUIRED when: spec version is 2 -->

Per `references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.1. Classify by the final-message voice and the working-tree state, and note that four of the five states are failures:

| Signal | Diagnosis | Action |
|--------|-----------|--------|
| Fast return, dispatch-voice reply ("I've dispatched the task-runner… I'll report back"), clean tree | Self-delegation — it spawned a nested duplicate instead of executing | Resume the SAME agent with the execute-yourself directive |
| Mid-work narration ending in a colon or next-step phrase, dirty tree with genuine partial edits | Message-boundary stall — it executed part-way, then ended its message at a narration checkpoint | Resume the SAME agent with a continuation message enumerating only the remaining work |
| `completed` return whose final message ends mid-action ("Now let me…", "Next I'll…") or omits required report fields | Mid-action stall masquerading as completion | Run Step 2's gate, then resume the SAME agent to finish |
| No completion report and no named permission denial, a near-clean tree, no dispatch voice, Bash-only deliverables absent on disk | A spawn-prompt tool path matches no allow entry: the call waited on a prompt no one answered, or the host denied it because `permissions.denyInsteadOfPrompting` is on | Compare the prompt's tool paths against the project's allow entries BEFORE any resume, then resume the SAME agent with paths in a granted form |
| Structured completion report whose deliverables verify on disk | Real completion | Reconcile normally |
| No final message, deliverables verify on disk, Recovery row written where owned | Real completion, report lost | Reconcile normally, note the missing report, do NOT resume (`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.1) |

**On every failure state, resume the SAME agent — never dispatch a fresh one.** Its context already holds the task; a fresh runner re-reads everything and can race or duplicate the first one's partial work.

### Step 2 — Gate acceptance on on-disk evidence <!-- REQUIRED when: spec version is 2 -->

A harness `completed` status means the agent stopped with no live children. It is **not** a check that the deliverables were produced (`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.4). Before marking any task done:

- [ ] When the return holds a `NAME CORRECTION:` bullet, apply it before the items below, because it also corrects this task's After block (`references/read-confirm-act-protocol-Part-2-FlagAuthoringSurfaces.md` "A Name Correction Is Applied Before the Next Dispatch")
- [ ] Every path in `OUTPUT_FILES` exists on disk
- [ ] **The orchestrator** runs `python "{plugin_root}/scripts/check_expected_output.py" --task {run:task_file} --output {run:measure_output_files}` (the orchestrator reads `plugin_root` from `config.yaml` at run time). It sums the Output files' measured tokens and compares the sum with the `(output)` addend of the task file's `**Context subtotal:**` line. Where it printed no file lines, run `measure_files.py` on the output files. In `--output`, name each file the task created in a folder, and no file it deleted. With no snapshot, the script treats a file `HEAD` does not hold as new, so when an output file existed before this task ran, record that no figure was compared, whatever the exit code. The runner's self-reported count is not this check
  Exit codes: 0 the figures agree. 1, a deviation over 20%, is a signal to review before the next dispatch (`references/agent-orchestration-delegated.md` §1.4). 2 means it compared nothing: no declared figure, a missing output file, a folder, or an output outside the snapshot that `HEAD` already holds, or git cannot say whether it does. Record that no figure was compared, never a pass
- [ ] Grep the edit target for the symbol that was supposed to change — confirm it is present, and that residual references meant to be swept are gone
- [ ] `git status --short`, run in each repository that holds an Output of the task, shows the expected file set dirty and nothing unexpected
- [ ] Every required status-block field is present and non-empty (a blanked field is not a short one)
- [ ] If the Orchestration promised to re-verify a runner's own verdict, run the replay command named in the producing task's Output (for example `<gate_script>.py --self-test`). Do not rebuild the fixtures yourself (`references/scaffolding-hygiene-Part-2-DerivationAndParallelism.md` §19)
- [ ] Re-run the producing task's After-block commands on the final Output bytes. This is mandatory when the status block reports any edit made after its checks, and the default when the After-block checker is a self-contained script. Skip a command that mutates the artifact it checks. The orchestrator's result, not the runner's, is the acceptance verdict
- [ ] If the Expected Output declared required headings or table-column headers, Grep the produced file for every one of them
- [ ] If a later task also edits a file this dispatch edited, run `{layer_lint_cmd}` on that file before the next dispatch. A command that takes no file path, such as a build, runs as written. On a failure, halt and record it in Recovery (`references/agent-orchestration-delegated.md` §1.4)
- [ ] Recompute the runner's verdict label from its reported counts with the producing task's rule. On a mismatch, log it in Recovery and act on the recomputed label (`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.16.1) <!-- REQUIRED when: spec version is 1 -->
- [ ] Read every KEY_FINDINGS and ISSUES line against every success criterion. Recompute TASK_STATUS from the criteria and the contract the task cites, in both directions. On a mismatch, log both values in Recovery and act on the recomputed status (`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.16.7)
- [ ] Settle every ISSUES line that names an unverified claim inside the task's Output files before acceptance (`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.4)
- [ ] If a runner reported a defective gate: the defect is reproduced from the runner's verbatim output, and the same command shape is swept across the undispatched briefs before the next dispatch (`references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.16.6)
- [ ] Once every member of a layer has returned, run each form below that applies. The slots take file paths only. Skip a form that does not apply to the layer. At scaffold time, delete this item only when no form applies to any layer. It is void in DIRECT mode.
  1. For a layer of two or more members, run `python -B "{plugin_root}/scripts/batch_gate.py" labels {run:layer_output_files}`.
     Exit codes: 0 means one section-label set. 1 lists the labels per file. 2 means the gate did not run: record it as not run, never as a pass. One file exits 2 with "need at least 2 files to compare".
  2. When the layer's task files carry `**Required headings:**`, run `python -B "{plugin_root}/scripts/batch_gate.py" labels --expect {run:expect_task_file} {run:expect_output_file}` once per member at any layer size, in place of form 1. An extra heading is ignored.
     Exit codes: 0 means each output carries its own task's required headings. 1 lists the dropped ones. 2 means the gate did not run: record it as not run, never as a pass.
  3. When the outputs must cover a required id list, run `python -B "{plugin_root}/scripts/batch_gate.py" items --ids {run:required_id_file} {run:items_output_files}` at any layer size: each required id has exactly one owner, a first-cell table row or a heading in one file, and a repeat mention in the owning file is not a duplicate.
     Exit codes: 0 means each id has its one owner. 1 prints the `MISSING` and `DUPLICATE` ids. 2 means the gate did not run: record it as not run, never as a pass
- [ ] Once every member of a layer has returned, run `{layer_test_cmd}` over the whole suite or in the project's affected-tests form. Do this before the next layer dispatches. That run reaches the repo-wide guard tests that scan the layer's write directories. On a failure, resume the SAME runner that wrote the file, and dispatch nothing until the run passes (`references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.31.2)
- [ ] If a status block is lost or disputed, run `python -B "{plugin_root}/scripts/extract_status_block.py" --pattern '{run:status_field_regex}' {run:agent_transcript}`
  Exit codes: 0 prints the last status-block match. 1 means no line matched. 2 means the pattern or the transcript is not readable, so correct the argument and run it again
<!-- from: acceptance -->
<!-- /from: acceptance -->
<!-- from: coverage -->
- [ ] Run `python -B "{plugin_root}/scripts/outputs_coverage.py" named --side producer --outputs {session_outputs_dir} --tasks {downstream_task_files} --terminal {terminal_outputs}` and `python -B "{plugin_root}/scripts/outputs_coverage.py" named --side receiver --outputs {upstream_outputs_dir} --tasks {session_task_files}`: the producer run exits 0 when a Required Context row names every listed file that is not terminal, and exits 1 with the unnamed files otherwise. The receiver run always exits 0 and its `unnamed:` list is the finding to read, because it checks the upstream Outputs against this session's task files and is advisory. Separate the paths in each `--tasks` slot, and the names after `--terminal`, with spaces, never commas. Each file after `--terminal` is an Output that no later session consumes, and it prints as `terminal:` instead of `unnamed:`. Drop `--terminal` when every Output has a consumer, and name only files that are in the listing, because a name absent from it exits 2. When no consumer task file exists yet, skip the producer run and record it as not applicable in Recovery; never pass this session's own task files to `--side producer`. `count` with `python -B "{plugin_root}/scripts/outputs_coverage.py" count --outputs {session_outputs_dir_count} --tasks {downstream_task_files_count}` exits 1 when a count claim differs from the file count
  Exit codes: 0 the producer run and `count` find no gap. 1 names each gap, so correct the task file or the claim and run it again. 2 means the gate did not run: record it as not run, never as a pass
<!-- /from: coverage -->

### Step 3 — Scan the return for a stalled tail <!-- REQUIRED when: spec version is 2 -->

Read the last paragraph of the returned message for forward-looking verbs — `will`, `next I will`, `the following step will`, `planned to` (`references/agent-orchestration-delegated.md` §1.10). A hit means the runner intends to continue and has gone idle. Send a resume message quoting its own last line; do **not** mark the task COMPLETE.

**On any miss in Steps 1–3, resume the SAME agent, then re-run these checks before accepting.**

- [ ] <!-- REQUIRED when: spec version is 2 --> After two resumes with no new output, record BLOCKED. When two tasks of one layer halt for the same cause, stop the layer and report the cause. Before the next dispatch, confirm that each `FLAG:` bullet of the return has a row in Recovery, and that each flag for the next task reads `ROUTED`.
- [ ] <!-- REQUIRED when: spec version is 2 --> Before you dispatch a follow-up fix to work that passed Steps 1–3, rank it per `references/agent-orchestration-delegated.md` §1.9. A Tier 1 doc fix goes inline in the resume message. A Tier 2 single-file fix goes as a targeted dispatch. A Tier 3 multi-file refactor goes as a new session. A miss in Steps 1–3 resumes the SAME agent, whatever its tier. This line is void in DIRECT mode, where no task is dispatched.

---

## Status Block Return Contract <!-- REQUIRED when: mode is DELEGATED --> <!-- REQUIRED -->

> [!constraint] DELEGATED parallel-mode runners MUST bound their return <!-- REQUIRED -->
> Full contract, derivation, and the over-tight failure mode: `references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` §1.28. A dispatched runner's status block re-enters the orchestrator's own context window whole on return — bound it so that does not accumulate across N dispatches:
> - **No re-quoted file content** — cite `OUTPUT_FILES` by path + line count, never paste an edited file's body into the block.
> - **No restated task text** — `TASK_ID` is the reference; never re-explain the brief.
> - **18-line ceiling** on the whole block, derived from the field enumeration below — see `references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` §1.28 for the full per-field table and derivation. The ceiling never cuts a field reconciliation needs.
> - **Bulk output routed to files** — anything a field cannot carry within its allocation goes to the session `Outputs/` folder; name the path instead of inlining the content.

| Field | Max lines |
|---|---|
| `TASK_STATUS` | 1 |
| `TASK_ID` | 1 |
| `ROUTE/FLAGS` | 1 |
| `OUTPUT_FILES` | 1 |
| `LINES_PRODUCED` | 1 |
| `VERIFY_RESULTS` | 5 |
| `KEY_FINDINGS` | 5 |
| `ISSUES` | 3 |
| **Total** | **18** |

See `agents/task-runner.md` §5.B for the runnable schema.

---

## Task Files <!-- REQUIRED -->

<!-- from: task_files -->
| # | Task File | Agent |
|---|-----------|-------|
| 1 | [{Abbrev}-S{XX}-{YY}-01-{Agent}-{Task}.md]({Abbrev}-S{XX}-{YY}-01-{Agent}-{Task}.md) | {Agent} |
| 2 | [{Abbrev}-S{XX}-{YY}-02-{Agent}-{Task}.md]({Abbrev}-S{XX}-{YY}-02-{Agent}-{Task}.md) | {Agent} |
| 3 | [{Abbrev}-S{XX}-{YY}-03-{Agent}-{Task}.md]({Abbrev}-S{XX}-{YY}-03-{Agent}-{Task}.md) | {Agent} |
<!-- /from: task_files -->

---

## Pre-Known Cross-Task Coordination Flags <!-- OPTIONAL -->

<!-- Include when an upstream session's closeout routed coordination flags to this session.
     Omit the section when none arrived. Add one H3 block per source session, and append to
     an existing block rather than opening a second one. A block between two `from` comments is
     generated, and the next render writes it anew, so add no row there: open a block below the
     closing comment. Before dispatch the receiving orchestrator
     routes each flag into its consuming task file. In the same edit it replaces `pending` in that
     row's Routed cell with `✅ ROUTED {YYYY-MM-DD} into {task file}` (trailing text is allowed).
     A row whose Routed cell still reads `pending` at dispatch was never routed. -->

<!-- from: flags -->
### From {source-session-id} — recorded {date} <!-- REQUIRED when: spec version is 2 -->

| Flag # | Source Task | Consuming Task | Observation | Recommended Action | Routed |
|--------|-------------|----------------|-------------|--------------------|--------|
| {n} | {source-task-id} | {task-id, or "session" when the consumer is unclear} | {observation} | {recommended action} | {pending, or ✅ ROUTED {YYYY-MM-DD} into {task file}} |
<!-- /from: flags -->

---

## Scaffold Findings <!-- OPTIONAL — include when the scaffold pass found something the orchestrator must act on before dispatch -->

List each finding from the scaffold pass that the orchestrator must act on before it dispatches.

**Recorded:** {YYYY-MM-DD}

| # | Finding | Evidence | Affects | Action for the Orchestrator |
|---|---------|----------|---------|-----------------------------|
| {n} | {what the scaffold pass found} | {the command or file line that shows it} | {task id or file} | {what to do before dispatch} |

---

## Post-Session Checklist <!-- REQUIRED -->

> Corresponds to Phase 4 of the run handler. Complete these steps after all tasks finish, and after every `session end` row in `## User-Action Gate` reads `RATIFIED` in Recovery.

<!-- from: direct_acceptance -->
<!-- /from: direct_acceptance -->
<!-- from: exit_criteria -->
<!-- /from: exit_criteria -->
- [ ] **Verify outputs** — confirm all expected output files were written to `Outputs/`
- [ ] **Finalize recovery** — mark Session Status: COMPLETE, update all task statuses, add final Key Findings
- [ ] <!-- REQUIRED when: spec version is 2 --> **Guard the earlier outputs** — run `python -B "{plugin_root}/scripts/check_prior_sprint_outputs.py" --config {run:config} --current-session {run:session_folder}` before the summary
  Exit codes: 0 no completed sprint lost or changed an output. 1 lists each changed file: restore it, record the user's override in Recovery, or record it as foreign and ask the user. 2 means the guard did not run, so correct the arguments and run it again
- [ ] **Generate session summary** — write `Outputs/{Abbrev}-S{XX}-{YY}-Summary.md` using `templates/summary-template.md`
- [ ] **Capture lessons** — ask "Were any lessons learned?" If yes, create lesson file and run the generator
- [ ] <!-- REQUIRED when: spec version is 2 --> **Release review** — when this session closes the plan, follow `references/release-review.md`. Write the result, or the reason for a skip, on the `**Release review:**` line of the summary
<!-- from: close_status -->
- [ ] **Update plan status** — mark this orchestration COMPLETE; update sprint plan and master plan status fields
<!-- /from: close_status -->
<!-- from: owed -->
<!-- /from: owed -->
- [ ] <!-- REQUIRED when: spec version is 2 --> **Route the open flags** — confirm that each row of `## Cross-Task Coordination Flags` in Recovery stands in the plan file of its consumer, and fill the `Propagated To` column of the summary. A flag with no destination holds the commit
<!-- from: commits -->
- [ ] **Git commit and push** — stage specific files (`git add` by name, never `git add .`), commit, push. An open `session end` gate holds this item <!-- REQUIRED when: spec version is 1 -->
- [ ] <!-- REQUIRED when: spec version is 2 --> **Git commit and push, {run:repo}** — do these steps in order:
  1. Read `git -C {run:repo} status --porcelain --untracked-files=all`. Put each path into one class: an output of a task of this session, a bookkeeping file of this session, shared, or foreign. A path is shared when this session wrote it and another session had open edits in it.
  2. A foreign path: do not stage, restore or delete it. Record the path in Recovery and ask the user who owns it.
  3. A shared path: commit only the edits of this session. Write them as a patch against the copy that the session took before its first edit, and stage it with `git apply --cached`. Ask the user when nobody can tell the edits apart.
  4. Run {run:sweep_commands}. They are the last commands before the commit.
  5. Commit the first two classes by name: `git -C {run:repo} commit -m "<message>" -- {run:commit_paths}`. Run `git -C {run:repo} add -- <path>` first for a new file. Commit a staged patch in a commit of its own, with no path list. Before that commit, `git -C {run:repo} diff --cached --name-only` must list only the shared files of this session. A foreign path there stops the commit.
  6. Read `git -C {run:repo} log --oneline HEAD --not --remotes`. Ask the user when it shows a commit that this session did not make. Then push.
  7. For a repository other than the plan's own, write its commit id into Recovery. The run handler records the plan's own commit.
  8. When the user holds the commit, write a flag with the paths and the owner, and leave each backlog item of these paths open.

  Do this item once for each repository that holds an output of this session, and take the plan's own repository last. An open `session end` gate holds this item.
<!-- /from: commits -->

---

## User-Action Gate <!-- REQUIRED when: gates has any --> <!-- OPTIONAL — a session that stops for the user's answer -->

<!-- Include when a task of this session waits on the user's answer. Write one row per gate. A gate that
     ends the session writes `session end` in Blocks Task: the run handler asks it before Phase 4, so the
     closeout, the commit and the push wait for its answer. Omit the section otherwise.
     A Discovery plan's master plan names its gates in its User-Action Gates table. This section holds the
     session's side of each one. The Recovery file tracks each gate by the id in the Gate column.
     A gate the user leaves unanswered, or answers only with deferrals, stays `OPEN` and never reads `RATIFIED`.
     An agent's recommendation is never recorded as the user's answer. -->

<!-- from: gates -->
| Gate | Blocks Task | Hands the User | Allowed Answers | After the Answer | No Answer |
|------|-------------|----------------|-----------------|------------------|-----------|
| {gate id} | {task-id, or `session end` to hold the closeout, the commit and the push} | {document or summary the user reads, with its path} | {answer 1, answer 2} | {what the next session or the Recovery file does with each answer} | {what happens when the user gives no answer or defers every question: the gate stays `OPEN` and the blocked task, or the session end, does not proceed} |
<!-- /from: gates -->

---

## Plan-Specific Sections <!-- OPTIONAL -->

Write any section that no heading above covers here, as an `###` H3. Never add it as a new `##` H2 elsewhere in this file, and draft one `idea` feedback draft for each new H3 heading (see `references/feedback-drafting.md`).

### {Section Heading} <!-- OPTIONAL -->

{content}

---

**Next Step:** Execute Task 1
```
