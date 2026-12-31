# Execution Input Template

Use this template when creating sprint-scoped Execution Input files during scaffolding.

**When to use:** For EACH sprint during scaffolding, extract relevant content from Consolidated Context parts into a sprint-scoped file.

---

```markdown
# Sprint {XX} Execution Input: {Sprint Name}

**Sprint:** {ABBREV}-S{XX}
**Status:** EXTRACTED
**Review:** not reviewed
<!-- from: links -->
**Sprint Plan:** [{file name}]({path})
<!-- /from: links -->
<!-- from: sprint.sources -->
**Extracted from:** Spec #{N} ({exact-source-filename.md}), Spec #{M} ({exact-source-filename.md})
**Source lines:** {total from source parts} → Extracted: {lines in this file}
**Retention:** {RETENTION_PCT}%
<!-- /from: sprint.sources -->

---

## How to Use This File <!-- REQUIRED when: spec version is 2 -->

This file contains ALL the specification content needed for Sprint {XX}.
Task files reference specific sections below by number. Agents executing tasks should:
1. Read this file (scoped to your sprint — replaces the original Consolidated Context parts)
2. Focus on sections listed in your task's Required Context table
3. Do NOT load the original Consolidated Context parts — this file supersedes them

---

## Section 1: {Topic} (Tasks {comma-separated task numbers}) <!-- REQUIRED when: spec version is 2 -->

{Extracted content from relevant Consolidated Context part section(s).
Include FULL DETAIL — tables, code blocks, field definitions, constraints.
This is NOT a summary. It is a reorganized extraction of the source content.}

---

## Section 2: {Topic} (Tasks {comma-separated task numbers}) <!-- OPTIONAL -->

{Extracted content from another relevant section.
Each section should be self-contained enough for its listed tasks.}

---

## Section N: Cross-Sprint Conventions (All Tasks) <!-- OPTIONAL -->

{Content extracted from cross-sprint reference parts (e.g., DesignDecisions).
Only include decisions/conventions relevant to THIS sprint's scope.}

---

## Items of This Sprint <!-- REQUIRED when: items has sprint -->

Each row is one item of the plan's design that this sprint covers.

<!-- from: items -->
| Id | Kind | Statement | Source |
|----|------|-----------|--------|
<!-- /from: items -->

---

## Cross-References <!-- REQUIRED when: spec version is 2 -->

<!-- from: cross_references -->
| Section | Source | Source Section(s) |
|---------|--------|-------------------|
| 1 | Spec #{N} ({exact-source-filename.md}) | {Section name(s)} |
| 2 | Spec #{N} ({exact-source-filename.md}) | {Section name(s)} |
| N | Spec #{N} ({exact-source-filename.md}) | {Decision N, Convention M} |
<!-- /from: cross_references -->

---

*Extracted during scaffolding from Meta-{ABBREV} Consolidated Context parts.*
*Source parts archived at `Meta-{ABBREV}/Outputs/` for reference if needed.*
```

---

## Rules

1. **Extract, don't summarize.** Copy substantive content verbatim from each source. Reorganize by sprint scope, but do NOT compress or paraphrase
2. **Section-to-Task mapping.** Each section header lists which tasks use it in parentheses — this tells agents exactly where to look
3. **Self-contained.** Executing agents should NOT need the original sources. The Execution Input replaces them for that sprint's scope
4. **Cross-references table.** Trace every section back to its source and the section of that source — enables auditing and recovery
5. **One-read token limit.** Keep each file under 22,000 measured tokens (verify with `measure_files.py`). State the target in bytes beside the token figure, and add a split index when the estimate is within 20% of the ceiling. If a sprint needs more, split into parts:
   - `{Abbrev}-S{XX}-Execution-Input-Part-1-{Topic}.md`
   - `{Abbrev}-S{XX}-Execution-Input-Part-2-{Topic}.md`
6. **Cross-sprint content.** Only extract the portions of cross-sprint reference parts that are relevant to THIS sprint. Don't include all design decisions if only 2 of 8 apply
7. **Citation validity.** Every file cited in Cross-References MUST appear in the `Extracted from:` header. If you extract content from a source not originally assigned to this sprint, add it to `Extracted from:` with its global number
8. **Exact filenames.** Cross-References use `Spec #{N} ({exact-filename.md})` format — global number for cross-EI traceability plus filename for unambiguous verification. Never use bare numbers like "Spec #2" without the filename
9. **Cross-sprint imports.** If extracting content from another sprint's primary source (not a cross-sprint reference part), list that source in `Extracted from:` like any other source. The Global Source Map in the Master Plan tracks which sources are shared across sprints

---

## Naming Convention

| Variant | Pattern | When |
|---------|---------|------|
| Single file | `{Abbrev}-S{XX}-Execution-Input.md` | Sprint input under the one-read token budget (< 22K measured tokens; see step 5 for the byte target) |
| Multi-part | `{Abbrev}-S{XX}-Execution-Input-Part-{N}-{Topic}.md` | Sprint input over the one-read token budget |

---

## Location

Lives in the sprint folder, alongside the sprint plan:

```
Sprint-{XX}-{Name}/
├── {Abbrev}-S{XX}-Execution-Input.md     <-- HERE
├── {Abbrev}-S{XX}-Sprint-Plan.md
└── Session-{YY}-{Name}/
    ├── {Abbrev}-S{XX}-{YY}-Orchestration.md
    ├── {Abbrev}-S{XX}-{YY}-Recovery.md
    ├── Task files...
    └── Outputs/
```

---

## Extraction Process

During scaffolding, for each sprint:

1. **Identify the sources.** Which sources of the three tiers feed this sprint? The tiers are the raw task outputs, the Consolidated Context parts (from the Sprint-to-Part mapping), and the triage or cross-reference file when Discovery produced one
2. **Read the sources.** Read each identified source fully: the raw task outputs, the Consolidated Context parts, and the triage or cross-reference file
3. **Extract by task scope.** For each task in the sprint, identify which sections of which parts it needs
4. **Group into sections.** Organize extracted content into logical sections, noting which tasks use each
5. **Filter cross-sprint parts.** From cross-sprint reference parts, extract ONLY the decisions/conventions this sprint needs
6. **Build cross-references table.** Map each section back to its source and the section of that source. A source is one of the raw task outputs, one of the Consolidated Context parts, or the triage or cross-reference file
7. **Measure the file.** Run `measure_files.py`; if at/over 22K measured tokens (or any other Read gate), split into topic-focused parts. State the target in bytes beside the token figure, and add a split index when the estimate is within 20% of the ceiling.

---

## How Task Files Reference Execution Inputs

**Before (referencing Consolidated Context parts directly):**
```markdown
## Required Context

| Priority | File | Purpose |
|----------|------|---------|
| 1 | `Meta-GCW/Outputs/GCW-Consolidated-Context-Part-2-SchemaDesign.md` | Schema fields (Sections 1-4) |
| 2 | `Meta-GCW/Outputs/GCW-Consolidated-Context-Part-5-DesignDecisions.md` | Design rationale |
```

**After (referencing sprint Execution Input):**
```markdown
## Required Context

| Priority | File | Purpose |
|----------|------|---------|
| 1 | `GCW-S01-Execution-Input.md` — Section 1 | Base schema fields (17 common metadata) |
| 2 | `GCW-S01-Execution-Input.md` — Section 2 | Extension schemas (5 type-specific) |
| 3 | `GCW-S01-Execution-Input.md` — Section 3 | YAML templates (copy-paste ready) |
| 4 | `GCW-S01-Execution-Input.md` — Section 4 | Design conventions (ID format, versioning) |
```

**Section reference rule:** Enumerate INDIVIDUAL sections with purpose — never ranges like `(Sections 1-3)`.

**Benefits:**
- Agent reads ONE file instead of multiple parts
- Content is already scoped — no irrelevant sections to skip
- File is in the same sprint folder — simple relative path
- Section numbers in the task file map directly to Execution Input headers
