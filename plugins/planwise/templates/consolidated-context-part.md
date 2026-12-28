# Consolidated Context Part Template

Use this template when a Discovery plan hands one sprint, or one set of shared decisions, to a later plan.

---

## Sprint Part

A sprint part holds the sessions of one sprint and the work items that become its task files.

````markdown
# {Abbrev} Consolidated Context Part {N}: {Topic}

**Scope:** sprint
**Sprint:** {SprintName}
**Purpose:** {what the sprint delivers, in one sentence}
**Depends On Parts:** {Part numbers, or none}
**Sources:** `{output-file.md}`, `{output-file.md}`

---

## What This Enables

{what the sprint delivers, and which later work reads it}

---

## Sessions

| # | Name | Objective | Mode | Work Items |
|---|------|-----------|------|------------|
| 01 | {SessionName} | {objective} | {DIRECT or DELEGATED} | W01, W02 |

---

## Work Items

### W01: {Title}

**Agent:** {Opus, Sonnet or Haiku}
**Session:** 01
**Depends On:** {work item ids of this part, or none}
**Output Estimate:** {N}K
**Working Estimate:** {N}K
**Source:** `{output-file.md} :: {section heading}`

#### Summary

{one paragraph}

#### Problem

{the facts, each with its evidence inline: file, line and date}

#### Resolution

{the one chosen approach, 2 to 4 sentences}

1. `{path}` -- {the edit, in one sentence}

#### Files Touched

| Path | Role | Size |
|------|------|------|
| `{path}` | {READ, EDIT or CREATE} | {KiB} / ~{N}K tok |

#### Verification

```
{command}
# expect: {expected output}
```

#### Acceptance Criteria

- [ ] {criterion}

---

## Decisions

| ID | Decision | Rationale | Source |
|----|----------|-----------|--------|
| P1 | {decision} | {why} | `{output-file.md} :: {section heading}` |

---

## Open Questions

None.

---

## Deferred and Out of Scope

| Source | Finding | Target | Reason |
|--------|---------|--------|--------|
| `{output-file.md} :: {section heading}` | {finding} | {a sprint, a backlog item, or Out of scope} | {why} |
````

---

## Reference Part

A reference part holds the decisions and conventions that more than one sprint part relies on.

````markdown
# {Abbrev} Consolidated Context Part {N}: {Topic}

**Scope:** reference
**Purpose:** {which decisions and conventions the part holds, in one sentence}
**Depends On Parts:** {Part numbers, or none}
**Sources:** `{output-file.md}`, `{output-file.md}`

---

## What This Enables

{which sprint parts rely on these decisions}

---

## Decisions

| ID | Decision | Rationale | Source |
|----|----------|-----------|--------|
| P1 | {decision} | {why} | `{output-file.md} :: {section heading}` |

---

## Conventions

### {Convention name}

{the convention, and where it applies}

---

## Open Questions

None.

---

## Deferred and Out of Scope

| Source | Finding | Target | Reason |
|--------|---------|--------|--------|
| `{output-file.md} :: {section heading}` | {finding} | {a sprint, a backlog item, or Out of scope} | {why} |
````

---

## Rules

- **Kinds.** A `sprint` part describes one sprint and holds its work items. A `reference` part holds decisions and conventions that more than one sprint uses. It holds no Sprint line, no Sessions section and no work item. A work item that relies on a reference part states the decision inline.
- **File.** Write the part to `Meta-{Abbrev}/Outputs/{Abbrev}-Consolidated-Context-Part-{N}-{Topic}.md`. In a reference part, `Conventions` is the one optional section. A sprint part holds no Conventions section.
- **One work item, one task.** Each work item becomes one task file. Ids run `W01`, `W02` and up, once each in the part. A Resolution has at most 5 numbered steps. Split a larger item into two items.
- **Self-contained.** The Problem carries its facts inline, with file, line and date. A reader needs no Discovery output to run the item. So no Files Touched row, Resolution step or Verification command names a path under the part's own `Meta-{Abbrev}` folder. Such a path stands on a Source line, in a Source cell or on the Sources line.
- **Steps.** Each numbered step of a Resolution names one file and one edit. The numbers start at column 0 and rise by one. Each file that a step opens with has a Files Touched row with the same path. A Path cell holds one path from the project root, with no line number, and a Role cell holds one of the three words alone. The Verification fence holds a command and states its expected result, on a line such as `# expect: {expected output}`.
- **Citation form.** A source is one code span: the file name of a task output, a space, two colons, a space, and the text of an H2 heading of that file. Cite a heading that holds a backtick without the backtick. In a table, write a pipe in a heading as `\|`.
- **Source lines.** Repeat the `**Source:**` line once for each output section that the item uses. Each line holds one citation.
- **A home for every section.** Every H2 section of every task output is named by a work item Source line, a Decisions row or a Deferred row, in one of the parts. A convention that comes from a task output also gets a Decisions row.
- **A whole file.** In a Deferred row, `*` in place of the heading names every section of the file: `{output-file.md} :: *`. Use it for a census log or for an output with no H2 heading. It is an error in any other place.
- **A decision of the user.** A Decisions row for a choice that the user made at the gate reads `user, {YYYY-MM-DD}` in its Source cell. Only that marker makes a row a decision of the user. Every other row is a finding, a convention or a correction, and a later reader does not treat it as locked.
- **Questions.** An open question stands in the part's `## Open Questions`, never inside a work item. It has the block shape of `templates/backlog-item.md`, which the fence after this list shows. Its text opens with the id of the work item it concerns. Fold the answer into that item's Resolution or into a Decisions row, and remove the block.
- **Size.** A part stays under the one-read limit that `scripts/measure_files.py` reports as `OK`. Split a sprint part over that limit into two sprint parts. Each one is its own sprint.
- **Empty sections.** A Decisions, Open Questions or Deferred section with no entry reads `None.` A table row has no empty cell.
- **Two passes.** The first pass writes the facts: header, Summary, Problem, Source and Acceptance Criteria. The second pass writes the design: Sessions, the other item header lines, Resolution, Files Touched and Verification. It then checks the Summary and the Acceptance Criteria against the chosen approach and finishes them. When an answer changes the approach later, change all five sections of the item that follow from it together: Summary, Resolution, Files Touched, Verification and Acceptance Criteria.

An open question has this block shape:

```markdown
### Q1. W01: {question}

Options: (A) {first} (B) {second}
Recommendation: {letter}. {why, one sentence}
Answer:
```

Each work item field becomes one part of the task file:

| Work item field | Task file section |
|---|---|
| header lines | the task header and the task's spec entry |
| Summary | `## Objective` |
| Problem | `## Background` |
| Resolution | `## Execution Steps` |
| Files Touched | `## Required Context` rows and `## Expected Output` |
| Verification | `## Verification Commands` |
| Acceptance Criteria | `## Success Criteria` |
