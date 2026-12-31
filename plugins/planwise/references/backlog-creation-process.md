---
description: The backlog creation process: three agents (preflight, planner, author) that prove, design and file or refine backlog items, with the hand-over directory, the spawn-prompt shapes, the question round-trip and the disposition table
consult-when: Filing or refining a backlog item through the preflight, planner and author agents, or wiring a new caller to that process
---

# Backlog Creation Process

**Purpose:** One process files new backlog items and refines existing ones. Five callers cite it: the backlog handler's Phase 7 (filing), the backlog loop's refine step (refining), the backlog handler's standalone `--refine <ids>` mode (refining, then stop), harvest Stage 2, and the promote-batch workflow's filing step. Each caller dispatches the same three agents in the same order and reads the same status blocks. The agents hold the field-level contracts, and this file holds the order, the hand-over directory, the spawn prompts and the routing.

---

## 1. Roles

| Agent | Dispatches per batch | Input | Output file | Status block fields |
|---|---|---|---|---|
| `backlog-preflight` | 1 | Candidate blocks (`file` mode) or item ids (`refine` mode) | `{handover_dir}/preflight.md` | `TASK_STATUS`, `CANDIDATES_IN`, `FACT_SHEETS`, `DISPOSITIONS`, `OUTPUT_FILES`, `SOURCE_PINS`, `ISSUES` |
| `backlog-planner` | 1 per `HOLDS` item | One block of the fact sheet | `{handover_dir}/{id-or-label}-design.md` | `TASK_STATUS`, `TASK_ID`, `DESIGN`, `OUTPUT_FILES`, `LINES_PRODUCED`, `QUESTIONS_COUNT`, `SUB_ITEMS_COUNT`, `KEY_FINDINGS`, `ISSUES` |
| `backlog-author` | 1 | The fact sheet and every design file | Item files and the regenerated index | `TASK_STATUS`, `CANDIDATES_IN`, `ITEMS_FILED`, `ITEMS_REWRITTEN`, `ITEMS_ALREADY_MET`, `ITEMS_RETIRED`, `OUTPUT_FILES`, `INDEX_REGENERATED`, `SOURCE_RECONCILE`, `ISSUES` |

The preflight proves, the planner designs and the author writes. No agent does a neighbour's work. The orchestrator (the caller's main context) owns the user conversation, every status flip, the index write for a status change and the reconciliation of source documents. The agent files are the source of truth for field names. This table only names them.

---

## 2. Hand-over directory

The three agents pass work through files, never through their final messages. The caller creates one directory per batch and passes its absolute path as `handover_dir`.

- The fact sheet is `{handover_dir}/preflight.md`, one block per candidate.
- Each design file is `{handover_dir}/{id-or-label}-design.md`.
- Each planner also writes `{handover_dir}/{id-or-label}-design.pin.json`. The author writes `author-pin-return.json`, `author-pin-read.json` and `author-pin-end.json`. The `*-design.md` pattern lists none of them.
- The backlog loop uses `{backlog_dir}/Backlog-Runs/{run-id}-refine/{item-id}/`. The index readers never walk that path.
- The standalone `--refine` mode uses `{backlog_dir}/Backlog-Runs/{YYYYMMDD-HHMMSS}-refine/batch-{n}/`, one directory per batch. The index readers never walk that path either.
- A filing caller uses a scratch directory it names. It sits outside `backlog_dir` so that no item reader sees it.

Discard the directory after the author returns and the caller has read the status blocks.

---

## 3. Filing path

Use this path for candidates from a source document.

1. Write one candidate block per candidate: label, claim, cited paths, acceptance criteria and source document. Add a `title:`, `priority:` or `abbrev:` line for each value the user confirmed or the workflow fixes. The preflight copies each line into its fact sheet, and the author files it unchanged.
2. Dispatch `backlog-preflight` once in `file` mode with every candidate block.
3. Read the fact sheet. A `HOLDS` block goes on to a planner. Every other disposition skips the planner (see section 6).
4. Dispatch `backlog-planner` once per `HOLDS` block. Independent planners may run in parallel, each under its own dispatch name. A planner never messages another planner, even about an overlapping edit. A dispatch that returns no status block follows section 5.
5. On a `QUESTIONS` return, run the round-trip of section 5.
6. Run the gate check of section 8 on each design. Then dispatch `backlog-author` once in `file` mode, after every planner has returned its final design and no design file reads `DESIGN: PENDING`. The author's mapping table has no row for `PENDING`, so such a file makes it return `BLOCKED`. A design-file line in the author's `ISSUES` follows section 5. Then run the post-author index check (section 7).
7. Render the summary. Name each retirement in `ITEMS_RETIRED` with its evidence. Reconcile each source document in `SOURCE_RECONCILE`. Re-read a source whose `SOURCE_PINS` differ from your own read.

A short count is valid: `ITEMS_FILED` below `CANDIDATES_IN` is a `COMPLETE` return when `ITEMS_RETIRED` accounts for the difference.

---

## 4. Refine path

Use this path for existing items that are not yet refined.

1. Pass the item ids. Dispatch `backlog-preflight` once in `refine` mode.
2. A `HOLDS` block goes on to a planner. An `ALREADY_MET` block goes straight to the author. Other dispositions follow section 6.
3. Dispatch `backlog-planner` once per `HOLDS` item, and run the round-trip of section 5 for any `QUESTIONS` return. A dispatch that returns no status block follows section 5.
4. Run the gate check of section 8 on each design. Then dispatch `backlog-author` once in `refine` mode, only when no design file reads `DESIGN: PENDING`. It edits each item in place and keeps the item's `id`, `title`, `created` and `blocks`. A design-file line in the author's `ISSUES` follows section 5. Then run the post-author index check (section 7).

**The optional `unlanded_blockers` field.** The preflight and planner dispatches of steps 1 and 3 may carry it. It holds the ids of open blockers that carry `refined: true` but are not closed. Their design is written, and their changes are not in the tree. A dispatch without the field says nothing about blockers.

The shape gate reads an item as executable by this predicate, quoted from `references/backlog-schema.md`: `shape_ok`: true when `refined` is true, `## Resolution` has at least one numbered step, `## Verification` exists with a fence, and `open_questions` is `absent` or `empty`.

An answered `### Q{n}.` block still fails that predicate. So before the author writes `refined: true`, it folds each answered question into `## Resolution`, removes that `### Q{n}.` block, and removes `## Open Questions` or leaves it reading `None.`. A question that is still unanswered keeps its block, and the item keeps `refined: false`.

---

## 5. The QUESTIONS round-trip

A planner returns `DESIGN: QUESTIONS` when a choice belongs to the user. No spawned agent can ask the user, so the orchestrator relays.

Spawn the planner in the foreground with a `name:` of the form `planner-{id-or-label}`. The planner's final message is its status block. The planner's `disallowedTools` denies `SendMessage` and the task tools, but a named dispatch with agent teams enabled still held them on Claude Code 2.1.357, so no step rests on the planner's tool list. A design file does not change after its status block, except inside a resume the caller starts.

- **Interactive run:** read the questions from the design file. Ask the user one `AskUserQuestion` per question, per the Question briefing below. Then send all the answers with `SendMessage` to that dispatch name. The planner resumes from its own transcript, re-decides, overwrites the design file and returns a new status block. A second `QUESTIONS` return names only questions the answers did not cover. When the earlier dispatch cannot be reached, start a fresh planner dispatch with the same item and an `answers:` line holding the answers keyed by question number. The planner re-reads the design file on disk, re-decides, overwrites it and returns a new status block.
- **Unattended run (a loop or Auto Mode):** ask nothing. Pass the design file to the author. The author writes each question into the item as an unanswered `### Q{n}.` block under `## Open Questions`, and the item stays `refined: false` until a user answers it. In an auto run, the config key `context.auto_run_questions` decides what follows. The default `leave-open` keeps the item open as described. The value `stop` makes the session boundary stop the run with `unanswered-question` and name the item. The value `assume` makes the boundary write the recommended option of each question that names one as its answer, starting `Assumed:`, so the backlog loop can refine and run the item once no question is left open. A refused tool call is never assumed.

**A planner dispatch with no status block.** A launch acknowledgement is not that final message: section 7 says to wait for the hand-back. A final message with no `TASK_STATUS:` line is `PARTIAL`. Read `{handover_dir}/{id-or-label}-design.md` and act on its `DESIGN:` line:

- `REFINED`, `QUESTIONS`, `DECOMPOSE` or `NEEDS_PLAN`: accept the design from disk only when its `-design.pin.json` file exists. The caller recomputes the outcome from the fact sheet and the design file, so the missing block costs nothing. With no pin file, resume as for `PENDING`.
- `PENDING`, or no file: resume with `SendMessage` to `planner-{id-or-label}`. Ask the planner to finish sections 3 and 4 and return its status block.
- The dispatch cannot be reached, or the resume also returns no block: start a fresh planner dispatch with the same item. The planner reads a `DESIGN: PENDING` file as a starting point, not an answer.

**Design files after the status block.** Each planner pins its design file, and the author compares that pin with its own reading. The author's `ISSUES` lines name each design that failed the comparison.

- A caller resumes a planner only for the user's answers, a finish request, a revise request or a re-pin request. The revise request is allowed only to a planner whose status block the caller holds, before the author dispatch.
- After a `COMPLETE` author, a revision runs as a new refine pass in a new hand-over directory.
- On `design changed after its status block`, `design pin missing` or `design file missing`, send `planner-{id-or-label}` a re-pin request that names the line. Then dispatch the author with `only:` naming that item or candidate, and use the fresh planner dispatch when the planner cannot be reached. This replaces the plain resume of the author that a caller gives a `PARTIAL` or `BLOCKED` return. A design the main session wrote is read and pinned again by the main session. Allow one re-pin round for each design. A second finding leaves its item unfiled, so report it with the line.
- On `design changed after the author read it`, the filed item matches the pinned design. Report the line with the planner's dispatch name, and do not file the item again.
- On `design pin not run`, report the check as unrun, never as passed. When items were not filed, fix the cause the line names, and dispatch the author once more for those items only.

**Question briefing.** The user answers from what the dialog shows, so every question carries its item's context. The context comes from a different source on each path:

| Path | Item context | Question, options, recommendation and reason |
|---|---|---|
| Refine | The item file's frontmatter `title`, and its `## Summary`, or its `## Problem` when `## Summary` is empty | The design file's `QUESTIONS:` line |
| File | The candidate block's `title:` line, or its label when it has none, its claim, and the `EVIDENCE` line of its preflight block | The design file's `QUESTIONS:` line |

The reason is the text after the recommendation letter on the `QUESTIONS:` line.

Print one briefing per item, before that item's first question:

```
ITEM: {id or label} — {title}

{2-4 sentences of context from the item context source}

- Q{n}: {question} — recommended: {letter}
```

Then ask one `AskUserQuestion` per question, one question per call. This table maps each dialog field:

| `AskUserQuestion` field | Value |
|---|---|
| `header` | `Q{n} {id-or-label}`, 12 characters at most. Shorten the id or label, never the Q number |
| `question` | `{id or label} — {title}.` Then one context sentence. Then the question text. Then `Why: {the preflight EVIDENCE line}`, or `Why: {the first sentence of ## Problem}` when there is no such line. Four sentences at most |
| option `label` | `({letter}) {choice}`. When the choice runs past eight words, shorten it and open that option's `description` with the full choice text |
| option order | The recommended choice first with ` (Recommended)` appended to its label, then the other choices in letter order, then `Skip this question` |
| recommended option `description` | The planner's reason, after the full choice text when the label was shortened |
| other option `description` | The full choice text when the label was shortened. Otherwise `Not the planner's choice.` |
| `Skip this question` `description` | The question is written into the item as an unanswered `### Q{n}.` block, and the item stays `refined: false`. |
| `preview` | None. The context sits in the question and the descriptions |

A skipped question goes into the `SendMessage` answers as `skipped`. The planner does not ask it again on a second `QUESTIONS` return, and it reaches the author as an unanswered block.

The answer commands take their field table from [question-dialog.md](question-dialog.md) heading "The Dialog", because they map the JSON payload of a script, and their skip leaves the question open. Its option-label row, its option-order row and its recommended suffix match the table above, so change the two tables together. Heading "The Number of Options" of that file holds for these questions too.

---

## 6. Dispositions

Each preflight disposition names one action on each path. The preflight picks one disposition per candidate by this precedence: `DUPLICATE`, `RESOLVED`, `PREMISE_FAILS`, `ALREADY_MET`, `HOLDS`. In `file` mode a candidate whose criteria all re-check as met reads `RESOLVED`, because `ALREADY_MET` applies in `refine` mode only.

A duplicate-scan hit counts only when that item states the same condition as the candidate. An item that only cites the artifact is a related item: the preflight names it in `NOTES`, and the disposition does not change.

| Disposition | Meaning | Filing path | Refine path |
|---|---|---|---|
| `HOLDS` | The condition holds | Planner, then author files the item | Planner, then author rewrites the item |
| `RESOLVED` | A fix landed, or an archived item states the same condition and records a resolution, and no open item states it | No item file. One `ITEMS_RETIRED` line with the landing commit, and the source document in `SOURCE_RECONCILE` | The author writes one `### Q{n}.` block proposing CLOSED, quoting the evidence. The loop never closes an item unattended |
| `DUPLICATE` | An open item states the same condition | Same as `RESOLVED`, naming the covering item | Same as `RESOLVED` |
| `ALREADY_MET` | Every criterion is met | Not produced in this mode | The author writes a close record into `## Resolution`. The orchestrator flips the status |
| `PREMISE_FAILS` | The re-alignment target is absent | The author writes one open question with the options re-target, retire and keep | Same as the filing path |

A design file's `DESIGN` value maps to the item as the author's mapping table states: `REFINED` writes `refined: true`, `QUESTIONS` writes open questions, `DECOMPOSE` files sub-items that carry the parent in their `blocks:`, each filed `refined: true` when the `SUB_ITEMS` line yields a numbered step and a verification check and `refined: false` otherwise, while the parent keeps `refined: false`, and, for each sub-item whose `SUB_ITEMS` line names an `{after}` position, the author adds that sub-item's id to its prerequisite sibling's `blocks:`, and `NEEDS_PLAN` writes `needs_plan: true` for a later planning session. No agent authors a session plan.

---

## 7. Constraints

- Request the foreground with `run_in_background: false`, as the spawn prompts below do. The harness can still run a dispatch in the background, and the caller cannot override it (seen on Claude Code 2.1.312 and 2.1.331). A background agent keeps every write that the session's permission mode and allow rules grant. It loses a call that needs approval, and the caller's denial count does not show the loss (measured headless on 2.1.310). So the gate is the file on disk, not the dispatch mode. A launch acknowledgement is not a return: end the turn and wait for the hand-back, per [agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md](agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md) §1.30.2, before any file gate below runs. After the preflight, `{handover_dir}/preflight.md` must exist before any planner runs. After each planner, its design file must exist, and section 5 routes a missing one. After the author, run the post-author index check below. A missing fact sheet stops the run, and the orchestrator reports it.
- Dispatch each author with at most 8 candidates (file mode) or items (refine mode). `--next-id` and `--create --id next` both union the backlog of every linked git worktree of the same repository. They read its index files and each item file whose name this worktree does not hold. The creation lock covers one worktree's backlog folder. Two creates that run at the same moment in two worktrees can still take one id. Never run authors in two worktrees of one repository at the same time. Run them one after the other. It never reads a remote branch or a fetched ref.
- A set over 8 runs as several batches of at most 8. Each batch goes through the whole process with its own `handover_dir`. The batches need no order and may overlap in one worktree. For such a set, run the post-author index check once, after the last batch returns.
- Dispatch the preflight once per batch, never once per candidate.
- No spawned agent has a question tool. A user decision is a returned disposition or a `QUESTIONS` return, and the orchestrator asks.
- The orchestrator owns every status flip and every source-document reconciliation. The author sets neither.
- The author regenerates the index once per dispatch. Do not write index rows by hand.
- Post-author index check: after the author dispatch, or after the last one of a set over 8, with or without a status block, run `python {plugin_root}/scripts/generate_backlog_index.py --config {planwise_root}/config.yaml --check`. Exit 0 ends the check. Exit 1 means run the same command with `--write`. A `--write` exit 2 means fix the input it names, and never file the items again.
- Keep shipped text project-agnostic: a spawn prompt names paths and modes, never a plan, a session or a tracker identifier.

### Spawn prompt: preflight

```
Task {
  subagent_type: "planwise:backlog-preflight",
  run_in_background: false,
  description: "Prove backlog candidates",
  prompt: "mode: {file|refine}
handover_dir: {absolute path}
plugin_root: {absolute path}
planwise_root: {absolute path}
backlog_dir: {absolute path}
{file mode: one candidate block per candidate | refine mode: item ids}"
}
```

### Spawn prompt: planner

```
Task {
  subagent_type: "planwise:backlog-planner",
  run_in_background: false,
  name: "planner-{id-or-label}",
  description: "Design one backlog item",
  prompt: "item: {id or candidate label}
handover_dir: {absolute path}
plugin_root: {absolute path}
planwise_root: {absolute path}
backlog_dir: {absolute path}
fact_sheet: {handover_dir}/preflight.md
{refine mode: item_file: {absolute path}}"
}
```

### Spawn prompt: author

```
Task {
  subagent_type: "planwise:backlog-author",
  run_in_background: false,
  description: "File or refine backlog items",
  prompt: "mode: {file|refine}
handover_dir: {absolute path}
plugin_root: {absolute path}
planwise_root: {absolute path}
backlog_dir: {absolute path}
{refine mode: item ids}
{file mode, one line per candidate whose block names a source session: source: {label} — {source document} {task id}}
{a re-dispatch only: only: {ids or labels}}"
}
```

---

## 8. Gate check before the author dispatch

The planner runs this check on its own design (`agents/backlog-planner.md`, section 4). The caller runs it again after the last planner returns, because a planner can skip it or run out of turns.

1. For each design file whose `DESIGN` is `REFINED` or `DECOMPOSE`, run this from the project root:
   ```
   python "{plugin_root}/scripts/lint_item_gates.py" --config "{planwise_root}/config.yaml" --design "{handover_dir}/{id-or-label}-design.md"
   ```
2. Exit 0: the design passes.
3. Exit 1: send the `WARNING` lines to `planner-{id-or-label}` with `SendMessage` as a revise request (section 5), and run the command again when it returns.
4. After two such rounds, or when the dispatch cannot be reached, go on to the author. Name each design that still fails in the run summary, with its `WARNING` lines. `score_backlog.py --route --id` prints them as `gate_scope:` lines when the item is triaged, so its gates are rewritten then.
5. Exit 2 or 3: the check did not run. Go on, and say so in the run summary.
