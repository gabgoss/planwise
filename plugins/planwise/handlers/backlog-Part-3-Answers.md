# Handler: /planwise backlog — Answer Step (Part 3)

This file is Part 3 of `handlers/backlog.md`. Read it when `--answer` is present. The step asks you each open question an item carries and records your answer in the item file.

---

## Purpose

**Purpose:** Answer the `### Q{n}.` blocks under `## Open Questions` without hand-editing item files. The step only writes `Answer:` lines. It never sets `refined`, never changes a status and never commits.

`--answer` takes an optional item id. With an id, the step covers that item. Without one, it covers every open item that has an unanswered block.

`scripts/backlog_questions.py` does every read and write. The handler never edits an item file by hand. Each subcommand prints short human lines, then one final single-line JSON object.

---

## Steps

### Step 1: List the open questions

```bash
python {plugin_root}/scripts/backlog_questions.py --config {planwise_root}/config.yaml --list [--id {item-id}]
```

The list reads only. For each item with an unanswered block it prints one header line (`{id}: {title} ({priority}, {abbrev}) {file}`), then each block: `{id} Q{n}: {question}`, its `Options:` line and its `Recommendation:` line when present. Run it a second time with `--json` to get the fields Step 2 is built from:

| Payload key | Carries |
|---|---|
| `items[id].title`, `.priority`, `.abbrev`, `.file` | the item's frontmatter and its file path, relative to the backlog folder |
| `items[id].summary`, `.problem` | the first paragraph of `## Summary` and of `## Problem` |
| `items[id].preamble` | the text between `## Open Questions` and its first `### Q` block, where the item records decisions already made |
| `questions[]` | one entry per unanswered block: the item `id` and the keys of `references/question-dialog.md` heading "The Question Payload" |
| `unshaped_items` | the ids whose `## Open Questions` holds text and no `### Q` block |

An id under `unshaped_items` has no block to ask. The loop's shape check reads that item as unanswered. Tell the user to move the text into a `### Q` block or into `## Proposed Solution`, then list again. Text above answered blocks is decided context and needs no move.

When the output ends with a legacy-section count and the line `run --fold --all first`, ask once whether to fold now. On yes, show the plan, then fold and regenerate the index:

```bash
python {plugin_root}/scripts/backlog_questions.py --config {planwise_root}/config.yaml --fold --all --dry-run
python {plugin_root}/scripts/backlog_questions.py --config {planwise_root}/config.yaml --fold --all
python {plugin_root}/scripts/generate_backlog_index.py --config {planwise_root}/config.yaml --write
```

Then list again. On no, continue with the blocks already listed. When nothing is unanswered, say so and stop.

### Step 2: Brief the user, then ask each question

<!-- AUTO-MODE: critical -->

Read `references/question-dialog.md`. It holds the rules of the briefing, the dialog, the options and the stored text. This step states only its own values. They come from the `--json` payload of Step 1.

**2a. Print one Question Briefing Block per item**, before that item's first question, with these values:

> [!template] Briefing Values
> ```
> first line:         ITEM: {id} — {items[id].title}
> facts:              Priority: {items[id].priority} | Domain: {items[id].abbrev} | File: {items[id].file}
> What This Is About: from items[id].summary, or from items[id].problem when summary is null
> Already Decided:    {items[id].preamble}
> question id:        Q{n}
> ```
>
> When `summary` and `problem` are both `null`, `Read` the item file once and write the 2-4 sentences from it. Otherwise do not open the item file.

**2b. Ask one `AskUserQuestion` per unanswered block**, with these values. A block with no `choices` opens no dialog: ask it in plain text with the same values, as the reference says:

| `AskUserQuestion` field | Value |
|---|---|
| `header` | `Q{n} {id}` |
| context sentences of `question` | `{id} — {title}.` Then one sentence from `summary`. `Why:` takes the first sentence of `problem` when `context` and `evidence` are both null |
| other option `description` | `Not the planner's choice.` in place of `Not the recommended choice.` |
| `Skip this question` `description` | `Leaves Answer: empty. The item stays excluded from the loop.` |

A skipped block stays unanswered and is not written.

Auto Mode cannot infer an answer. It lists the unanswered questions and asks nothing, per the "Answer open questions" row of `references/auto-mode-policy.md`.

### Step 3: Record each answer

Store the text that `references/question-dialog.md` heading "What an Answer Stores" gives:

```bash
python {plugin_root}/scripts/backlog_questions.py --config {planwise_root}/config.yaml --answer --id {item-id} --q {K} --text-file {scratch_file}
```

The script fills the empty `Answer:` line of `### Q{K}.` with `Answer: {YYYY-MM-DD}: {text}`. A multi-line text keeps its later lines indented by two spaces.

It refuses the texts that heading "What a Script Refuses" of the same reference lists. It also refuses a block that is already answered and a `Q{K}` that the item does not hold. That heading says what to do then.

### Step 4: Report the new state

Print one line per item: the id, the blocks answered and the blocks skipped.

- An unrefined item with every block answered is eligible on the next loop run. Or refine it now with `/planwise backlog --refine {id}`.
- An item whose only answered blocks are `User check` blocks is built already. Do not refine it, because the refine step removes the recorded result. The next loop run queues it as `close`. It proves the item's criteria and closes it on a pass, and a failed check goes to the refine step.
- Any other refined item with an answered block fails the shape gate until the refine path folds the answer into `## Resolution`. Run `/planwise backlog --refine {id}` to fold it now. On the next loop run, pick the item in Q2 specific mode (`--mode specific`), or start the run with `/planwise backlog --refine-max N`.

Do not set `refined`, change a status or commit. The user triages the item through the normal route.
