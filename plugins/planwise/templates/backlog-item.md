# Backlog Item Template

Use this template when creating new backlog items.

---

## YAML Frontmatter (REQUIRED)

Every backlog item file MUST start with YAML frontmatter:

```yaml
---
id: {XXX}
title: "{Feature Name}"
priority: {High|Medium|Low}
status: NOT_STARTED
abbrev: {ABBREV}
created: {YYYY-MM-DD}
blocks: []
---
```

### Field Definitions

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `id` | integer | Yes | 3-digit backlog index number (e.g., 003) |
| `title` | string | Yes | Feature name, **at most 120 characters**, quoted if it contains special chars. The narrative belongs in the body (`## Summary`, `## Problem`, and `**Evidence:**` lines), never in the title |
| `priority` | enum | Yes | `High`, `Medium`, or `Low` |
| `status` | enum | Yes | `NOT_STARTED` for new items |
| `abbrev` | string | Yes | Domain code (see config.yaml) |
| `created` | date | Yes | ISO 8601 date (YYYY-MM-DD) |
| `blocks` | list | Yes | IDs of items this blocks (empty `[]` if none). The single source of truth for blocking — see Gating Mechanism below. `B waits for A` is written as `blocks: [B]` in A's file, where B stands for B's id, and B's own file never lists A |
| `route_hint` | enum | No | `A`, `B`, or `C` — the filing author's provisional triage route (Direct Fix / Task List / Session Planning) |
| `route_evidence` | string | No | One line: why that route, from what the author verified live at filing time |
| `route_dated` | date | No | ISO 8601 date the route was judged. A stored route is a dated claim about the repository and rots like any other claim; the date makes that staleness visible at triage |
| `refined` | bool | No | `true` when the item carries a chosen `## Resolution` with numbered steps, a `## Verification` recipe and no open question. Written only by `backlog-author`. Absent reads `false` |
| `needs_plan` | bool | No | `true` marks the item as needing a planning session. The loop never triages it |

The three `route_*` fields are optional: an item without them is valid and scores normally, and triage derives its route from the live files exactly as it does for any item. When present they are a **recommendation, never a binding decision** — triage runs every one of its own gates regardless, and a hint that disagrees with the live signals, or whose `route_dated` predates the item's newest evidence, is data about drift, not an override.

### Status Values

| Status | When |
|--------|------|
| `NOT_STARTED` | Default for new items |
| `PLANNING` | Requirements gathering in progress |
| `IN_PROGRESS` | Active development |
| `BLOCKED` | Waiting on dependency |
| `COMPLETE` | Implemented and verified |
| `CLOSED` | Resolved without implementation |

---

## Body Structure

````markdown
# BB-{ID}-{Domain}: {Title}

**Priority:** {High|Medium|Low}
**Domain:** {ABBREV}

---

## Summary

{1-2 paragraph overview of what this item addresses}

## Problem

{Description of the problem or gap}

## Proposed Solution

{Description of the approach}

## Acceptance Criteria

- [ ] {Criterion 1}
- [ ] {Criterion 2}

## Resolution

{Approach: 2 to 4 sentences naming the one chosen solution.}

1. `{path}` -- {the edit, in one sentence}
2. `{path}` -- {the edit}

## Verification

```
{command}
# expect: {expected output}
# user-run: {step} -> {expected}
# user-run if {condition}: {step} -> {expected}
```

The `# user-run:` line is optional. Write it for a step only the user can run, such as a live probe, an interactive slash command or a credentialed install. It carries the step and its expected result on one line, and it takes no `# expect:` line.

The `# user-run if {condition}: {step} -> {expected}` line is a fallback, and it is optional. The session works the item and uses this step only when the condition holds, such as a denied launch. When the condition holds, the session does not close the item until the user has run the step. The condition holds no colon. The line takes no `# expect:` line, and the loop does not exclude the item for it. Use the plain `# user-run:` form only for a step no session can run.

Write every path in a command relative to the project root, because the session runs each command from there. Name a plugin script by its project-relative path when it lies under the project root. Write the literal `{plugin_root}` token for a plugin script outside the project tree. Never write an absolute path or a versioned plugin-cache path.

Record each count from a run on the unedited tree as `pre-edit: {n}` on the `# expect:` line. Give an expect-zero check a runnable control when it reads 0 now, or when the item creates its file: `control (pattern='…' path='…'): {n}` or `control (sample '{line}'): {n}`. `scripts/lint_item_gates.py` runs both, and `--id {N}` prints what each gate reads.

## Open Questions

None.

## Related

- [{Related item}]({filename}.md) - {relationship description}

---

*Created: {YYYY-MM-DD}*
````

### Evidence Lines

Any claim in the body — in `## Problem`, `## Proposed Solution`, or elsewhere — that asserts a condition about the current repository carries an evidence line:

```
**Evidence:** {claim} — verified {YYYY-MM-DD} by `{command_or_query}`
```

The date makes staleness visible at triage; the command makes re-verification a copy-paste rather than a re-derivation. A date with no command is the shape that gets trusted instead of re-run.

### Gating Mechanism (Triage Pivots)

Pivot/triage blocking is declared in the umbrella item's `blocks:` frontmatter, and that field is the **single source of truth** for blocking. The index row's `Blocks` column is its generated projection, never a place to declare blocking: the index is a build artifact regenerated from item files, and a build artifact cannot be a source of truth. An umbrella item represents the pivot; its `blocks:` list records which items it blocks, and the index row's `Blocks` column shows the same list after the next regeneration. See `references/backlog-triage-pivot-detection.md` §2.1.

Sibling order uses the same field. The prerequisite sibling lists the dependent, and the dependent lists only the parent:

```yaml
# A's file: A is the prerequisite, so A lists B
blocks: [{parent}, B]
# B's file: B waits for A, so B lists only the parent
blocks: [{parent}]
```

Writing A into B's own list makes A wait on B, and the loop then selects neither item.

### Files Touched (Optional)

When an item's scope is understood well enough at filing time, list the files it expects to read, edit, or create:

```markdown
## Files Touched

| Path | Role | Size |
|------|------|------|
| `path/to/existing_file.py` | EDIT | 4.2 KiB / ~1.1K tok |
| `path/to/new_file.py` | CREATE | ~2K tok (estimate) |
```

List the primary target in the first row. `Role` is one of `READ` (context only), `EDIT` (modified), or `CREATE` (does not exist yet). Measure an existing file's size with `scripts/measure_files.py`; a `CREATE` row carries a flagged estimate, never a blank cell. This is a filing-time estimate, not a generated roll-up, and may be revised as scope firms up.

### Executable shape

An item is executable when `refined: true` stands in its frontmatter. That value requires four things:

- A `## Resolution` section: an approach paragraph naming the one chosen solution, then column-0 numbered steps. Each step names the file and the edit.
- A `## Verification` section: fenced commands, each followed by an `# expect:` line. A step only the user can run is one `# user-run: {step} -> {expected}` line inside the fence, with no `# expect:` line. A fallback that applies only when a session step fails is one `# user-run if {condition}: {step} -> {expected}` line.
- No `## Open Questions` section, or one that reads `None.` or is blank. An answered `### Q` block still fails the gate (`shape gate: FAIL -- missing: ## Open Questions must be empty`). `backlog-author` folds each answer into `## Resolution` and removes the block before it sets `refined: true`.
- No other open question anywhere in the item.

An unresolved question takes this block shape inside `## Open Questions`:

```markdown
### Q1. {question}

Options: (A) {first} (B) {second}
Recommendation: {letter}. {why, one sentence}
Answer:
```

A question counts as answered when its `Answer:` line carries text. `backlog-author` is the only writer of `refined`. No other agent, script or person sets it. The gate that rejects the wrong shape is `score_backlog.py --route --id`. It prints `shape gate: FAIL -- missing:` followed by the absent parts, and the loop does not treat the item as refined until the gate passes.

### Loop-written sections

The backlog loop writes one block under `## Open Questions` into an item it skips, and never more than one per run:

```markdown
### Q{n}. Loop decision (run YYYYMMDD-HHMMSS)
<!-- loop-decision run=YYYYMMDD-HHMMSS -->
Question: {one question}
Options: (A) {first} (B) {second}
Evidence: {at most 3 lines}

Answer:
```

`backlog_loop.py --mark --decision` is the only writer; the text is capped at 1,200 characters, and `{n}` is one more than the highest `### Q` number in the section. The router reads no `## Open Questions` text when it counts headings, steps and lines, so a skip never changes the item's route. Answer with `/planwise backlog --answer {item-id}`, or write text after the `Answer:` line.

A legacy `## Loop Decision Needed` section is folded by `backlog_questions.py --fold`. Its heading is:

```markdown
## Loop Decision Needed
```

---

## Notes

- **YAML frontmatter is the machine-readable source** used by `score_backlog.py` for scoring
- **Frontmatter wins on all three metadata fields.** `priority`, `status`, and `abbrev` are read from YAML only. The body's `**Priority:**` and `**Domain:**` lines are decorative copies kept for human readability; no script maintains them, so whoever hand-edits `priority:` or `abbrev:` updates the matching body line in the same edit
- The `status` field lives in YAML frontmatter only. The body carries no separate status line, so there is nothing to fall out of sync
- `blocks` in YAML lists numeric IDs: `blocks: [004, 007]`
- Bug items carry `abbrev: BUG`. The scoring bonus keys on that field (rendered as the index `Domain` column), never on the title's wording
- Optional sections: `## Dependencies` (free-form prose only — this section does not drive blocked-ness; the machine-parsed blocking relationship is the `blocks:` frontmatter field, see Gating Mechanism above), `## Implementation Notes`, `## Constraints`, `## Files Touched` (the item's own read/edit/create surface — see Files Touched above), `## Resolution`, `## Verification`, `## Open Questions` (the executable shape — see Executable shape above; the scoring script excludes all three from the sub-item count)
- Footer `*Created: {date}*` should match the YAML `created` field
