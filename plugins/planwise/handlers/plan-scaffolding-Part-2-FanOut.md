# Handler: /planwise plan — Scaffolding Workflow, Fan-Out Path (Part 2)

This file is Part 2 of [`handlers/plan-scaffolding.md`](plan-scaffolding.md). Step 4 of that file reads it when Step 3.5 printed `fan-out`. A Step number here names a step of that file, unless the text calls it an agent's step.

## Fan-Out Path: Dispatch the Scaffolding Agents

Steps 4 and 5 run in this order. This session makes every dispatch, because a spawned agent has no Agent tool.

1. **Spec, lint, render.** Write the metadata spec with each task's EI citations as `kind` `"span"` rows: `path` is the sprint's `{Abbrev}-S{XX}-Execution-Input.md`, and `span` is the fixed id, for example `"§3"`. A task reading several sections carries one row per id, never a range. Run `lint-spec`, then `render`, as Step 5's spec paragraph describes. On this path the render comes before any Execution Input, because `render` refuses a non-empty `--out` and the extractors write into the rendered sprint folders.
2. **Extractor layer.** Dispatch one `planwise:ei-extractor` per sprint, all in one message. Then apply the extractor gate below.
3. **Scaffolder layer.** Dispatch one `planwise:sprint-scaffolder` per `scaffold_units` row, all in one message, after the WHOLE extractor layer passes its gate. An extractor can defer content to another sprint, so every deferral must be visible before any scaffolder cites a section. Hold each close unit back. Dispatch it in a second message, after every session unit of that sprint passes the gate. Then apply the scaffolder gate.
4. **Master Plan.** Replace the rendered Master Plan with ONE whole-file `Write` from the scaffolding master plan template, as Step 5 states. Into its `## Execution Ordering` section, write the declared-ordering line and the Computed Write-Set Intersection table: one row per `∥` pair, and one `(no edge)` row per unordered pair that shares a path, whose Verdict is an ordering edge or `MUST NOT run concurrently` naming the file. Write the decisions into `## Decisions (Locked)`. Then run `python -B "{plugin_root}/scripts/scaffold_plan.py" writeback --dir {the Exec folder}`. It writes each Sprint Plan's Deliverables total and copies its Master Plan Contract Keys rows. Confirm each Sprint Plan's Contract Keys rows equal the Master Plan rows that name its tasks. Exit 1 is a finding to repair before the harmonizer. Then run the pre-edit check of Step 5's **Pre-edit values** paragraph. It sees every task file and every `Depends On` entry, which one scaffolder unit does not.
5. **Harmonizer.** Dispatch one `planwise:scaffold-harmonizer` for the pass, after the Master Plan Write, so its gate grades the final `**Total Sessions:**` line. This dispatch is the fan-out path's Step 9b (see Step 7).

The scaffolders fill the rendered Sprint Plans, Orchestrations, Recovery files and task files. The extractor body carries every inline-path rule of Step 4: verbatim extraction, the four binding checks, the split rule, the Cross-References table and the Deferred / Out-of-Scope Log.

**Dispatch shape.** Every dispatch passes `run_in_background: false`. An omitted flag runs the agent in the background, where a prompt for its writes waits for an answer. Never set the flag to `true`. The `prompt` passes only the fields the agent's `## Inputs` table names: ids, absolute paths, the section-id map and the shared-file markers. It never passes a template heading or a rule, because the agent body carries both.

```
Agent(
  subagent_type: "planwise:ei-extractor",
  description: "Extract {Abbrev}-S{XX} Execution Input",
  run_in_background: false,
  prompt: "plugin_root: {plugin_root}
           abbrev: {Abbrev}
           sprint_id: S{XX}
           sprint_folder: {abs path}
           meta_root: {abs Meta-{Abbrev}/}
           source_map: {rows}
           ei_sections: {rows}
           deferred_targets: {rows}
           spec_path: {abs path}
           answers: {answers to an earlier BLOCKED return, or a later decision with its date and where it is recorded, or omit}"
)
Agent(
  subagent_type: "planwise:sprint-scaffolder",
  description: "Fill {Abbrev}-S{XX} plan files",
  run_in_background: false,
  prompt: "plugin_root: {plugin_root}
           planwise_root: {abs path}
           abbrev: {Abbrev}
           sprint_id: S{XX}
           sprint_folder: {abs path}
           spec_path: {abs path}
           ei_paths: {extractor OUTPUT_FILES minus the Deferred log}
           ei_section_map: {extractor EI_SECTION_MAP, verbatim}
           write_set: {rows}
           cross_sprint_markers: {rows}
           contract_keys: {rows}
           naming_scheme: {scheme}
           lessons_dir: {abs path}
           unit: {scaffold_units row}"
)
Agent(
  subagent_type: "planwise:scaffold-harmonizer",
  description: "Harmonize {Abbrev} scaffold",
  run_in_background: false,
  prompt: "plugin_root: {plugin_root}
           abbrev: {Abbrev}
           plan_root: {abs Exec-{Abbrev}/}
           sprint_ids: {S{XX} list}"
)
```

Act on each status block by the field names its agent file defines. Never ask an agent for another block shape. A re-dispatch re-runs only that sprint's extractor or that unit's scaffolder, and the layer barrier holds until it returns. A launch acknowledgement is not a return: end the turn and wait for the hand-back, per `references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.30.2. A layer's barrier waits for every hand-back of the layer.

**Extractor gate** (fields from `agents/ei-extractor.md`):

- `COMPLETE`: diff the `EI_SECTION_MAP` ids against the sprint's `ei_sections`, and dispatch again on a missing or extra id. Record a `RETENTION_PCT` from 80 to 95 as a warning, and each `EMPTY_SECTIONS` id as a gap, for the Step 7 block. Decide for each gap whether its task still needs the section. Record the dispatch's token figure from its completion notice against `practical_session_limit` in the Step 7 block, or `not reported` when the notice carries none. A figure over the limit is a Step 7 finding.
- `PARTIAL`: `RETENTION_PCT` is below 80, or an `EI-PENDING` marker remains. Dispatch again for the same sprint.
- A return with no status block: the dispatch returned with no `TASK_STATUS:` line, because the agent hit its turn limit before it reported. Count `EI-PENDING` over `sprint_folder` with `Grep` (`output_mode='count'`). At 0, resume the same agent and ask only for the agent's Step 3 and Step 4, because `EI_SECTION_MAP` and `RETENTION_PCT` come from them. Above 0, resume it and name the marked section ids, per `references/dispatch-boundary-evidence.md` §4. Dispatch fresh only when the agent cannot be resumed.
- `BLOCKED`: a missing path or a missing Tier 1 row means restore the input or correct `source_map`, then dispatch again. A revised authority or a scope choice goes to the user through `AskUserQuestion`, and the answer goes into the next dispatch as its `answers` field.

**Scaffolder gate** (fields from `agents/sprint-scaffolder.md`):

- `COMPLETE`: reject any block whose `FILL_REMAINING`, `STRAY_H2` or `PRE_EDIT_CONTRADICTIONS` is not 0, and dispatch that unit again. After every unit of a sprint is accepted, confirm that each `cross_sprint_markers` row appears in every involved Sprint Plan. Check the `contract_keys` rows after the write-back of fan-out step 4, which copies them. That step also adds the cross-unit `Depends On` entries. Record `SPAN_ROWS_REPOINTED` for the Step 7 block. Record the dispatch's token figure from its completion notice against `practical_session_limit` in the Step 7 block, or `not reported` when the notice carries none. A figure over the limit is a Step 7 finding.
- `PARTIAL`: dispatch again for the same unit. The scaffolder skips its filled files, so the next dispatch continues where this one stopped.
- A return with no status block: the dispatch returned with no `TASK_STATUS:` line, because the agent hit its turn limit before it reported. Count `<!-- FILL:` over the unit's files with `Grep` (`output_mode='count'`) and run `scripts/scaffold_plan.py check-headings` over those files. Run `python -B "{plugin_root}/scripts/lint_verification_gates.py" {folder} --checks 7,66` over each session folder the unit writes, or `sprint_folder` with no unit. When both counts read 0, and each `[ERROR]` line that prints carries an earlier task's edits, accept from disk and do not resume. Exit 3 means the linter crashed, so do not accept on it. On exit 4 no gate ran, so record the unit's pre-edit values as unmeasured in the Step 7 block. Otherwise resume the same agent with a message that names the files left and each remaining `[ERROR]` line with its task file, per `references/dispatch-boundary-evidence.md` §4. Dispatch fresh only when the agent cannot be resumed.
- `BLOCKED`: restore a missing input, then dispatch again. Write an absent rendered file from its template, because `render` never writes into a non-empty folder. An `ei_section_map` id that does not resolve means re-dispatch that sprint's extractor first. A user-only choice goes to the user, and the answer goes into the next dispatch's prompt.

**Harmonizer gate** (fields from `agents/scaffold-harmonizer.md`). The verdict comes from `scripts/scaffold_deviations.py`, so accept `COMPLETE` only when `DEVIATIONS_AFTER` reads `A=0 B=0 C=0`, `STRAY_H2` is 0 and `FILL_REMAINING` is 0.

- `COMPLETE`: copy `DEVIATIONS_BEFORE`, `DEVIATIONS_AFTER` and `EDITS_APPLIED` into the Step 7 block.
- `PARTIAL`: a deviation survived the harmonizer. Repair the content or re-dispatch that unit's scaffolder, then dispatch the harmonizer again. A cut Recovery file has no `<!-- FILL:` marker, so the scaffolder skips it. Write that file again whole from `templates/recovery.md` and the session's task list.
- A return with no status block: the dispatch returned with no `TASK_STATUS:` line, because the agent hit its turn limit before it reported. Run `scripts/scaffold_deviations.py`, run `scripts/scaffold_plan.py check-headings`, and count `<!-- FILL:` over `plan_root` with `Grep` (`output_mode='count'`). When they read `A=0 B=0 C=0`, 0 and 0, accept from disk and record `DEVIATIONS_BEFORE` and `EDITS_APPLIED` as `not reported` in the Step 7 block. Otherwise resume the agent, or dispatch fresh. A fresh dispatch restarts from the gate run.
- `BLOCKED`: a missing `plan_root`, an absent gate script or a gate exit 2 means correct the path, the install or the template, then dispatch again. A `CLASS_C` line means create `Scaffold-{Abbrev}/` (Step 2 owns it), then dispatch again.
- A mixed output-naming scheme in `ISSUES` is yours to decide. The harmonizer renames no file, so make the renames and their citation sweep yourself.

**Stalled re-dispatch.** If the on-disk `<!-- FILL:` count over the unit's files does not fall across a re-dispatch or a resume (for the extractor, the `EI-PENDING` count over the sprint folder), whether or not a block came back, stop re-dispatching that agent. Finish its remaining work inline under the inline path's rules, and note it in the Step 7 block. The rule covers a dispatch that started with markers left. It also covers a scaffolder unit dispatched again for `PRE_EDIT_CONTRADICTIONS` with no marker left: stop when its second count is no lower, or reads `unmeasured` again, and record that in the Step 7 block. Each count is the `[ERROR]` lines less those that carry an earlier task's edits. With no status block, take it from the linter run. An extractor dispatched again to amend a finished EI started with none, so grade it by its status block.
