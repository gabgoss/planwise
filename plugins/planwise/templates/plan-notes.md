# Plan Notes Template

Use this template when creating `{Abbrev}-PlanNotes.md`, the state file the `plan-author` agent reads first and updates after each bodies file it writes.

---

```markdown
# {Abbrev} Plan Notes

## Measured Facts <!-- REQUIRED when: spec version is 2 -->

- {fact, located by heading or symbol, with the instrument and the date measured}

## Decisions <!-- REQUIRED when: spec version is 2 -->

| Number | Decision | Reason | Item |
|--------|----------|--------|------|
| 1 | {authoring choice the metadata spec did not fix} | {reason} | {ids of the items that hold the answer, or `-` in a plan of version 1} |

## Open Questions <!-- REQUIRED when: spec version is 2 -->

none

## Authoring Progress <!-- REQUIRED when: spec version is 2 -->

| Session | Bodies file | Status |
|---------|------------|--------|
| {Abbrev}-S{XX}-{YY} | - | pending |

## Authoring Runs <!-- REQUIRED when: spec version is 2 -->

none

## Plan Boundary Note <!-- REQUIRED when: spec version is 2 -->

**Next Session:** {Abbrev}-S{XX}-{YY}
**Resume State:** incomplete
**Written At:** -

**Field reference:**

| Line | Content |
|------|---------|
| Next Session | the next session the metadata spec lists, or `none` |
| Resume State | `complete` only when the session's lint shows `keys_missing=0` and `errors=0` and Open Questions reads `none`; otherwise `incomplete` |
| Written At | timestamp of the last write, or `-` |

## Plan-Specific Sections <!-- OPTIONAL -->

Write any section that no heading above covers here, as an `###` H3. Never add it as a new `##` H2 elsewhere in this file, and draft one `idea` feedback draft for each new H3 heading (see `references/feedback-drafting.md`).

### {Section Heading} <!-- OPTIONAL -->

{content}
```

---

## Rules

- **Record a fact by heading or symbol, never by line number.** The agent writes task bodies between reads, so a line number recorded before a write no longer matches the file after it. Write `the task file's ## Execution Steps heading`, not `:28`.
- **Open Questions holds `none` or a list.** Any body other than `none` makes the `plan-author` agent return `BLOCKED` before it writes a bodies file. The caller asks the user, writes each answer under `## Decisions`, and resets the section to `none`.
- **One Authoring Progress row per session.** Status is `pending`, `partial` or `complete`. A `complete` row tells the agent the session is already authored.
- **Authoring Runs holds `none`, or the route and one line per run.** The caller writes it, never an agent: `- route {route}`, `- workflow {run id}: {agents} agents` for a plan-bodies workflow run, and `- dispatch S{XX}-{YY}` for a per-session `plan-author` dispatch. The plan's Output Confirmation counts these lines.
- **The Plan Boundary Note mirrors the Recovery file's Session Boundary Note** (`templates/recovery.md`): three bold-label lines, with `Resume State` reading `complete` only when its condition holds.
