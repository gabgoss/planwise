# Handler: /planwise plan — Discovery Workflow

**Loaded by:** [`handlers/plan.md`](plan.md) Step 0, when Discovery mode is detected.

**When:** Total context exceeds `meta_plan_threshold` (100K on Pro, 500K on Max — see `references/session-context-budget.md` §5 Threshold Formulas), or the user explicitly requests a Meta-Plan. The Discovery phase reads source material, cross-references it, and produces Consolidated Context Parts — structured, full-detail specification documents organized by execution scope.

**Output:** `Meta-{Abbrev}/Outputs/{Abbrev}-Consolidated-Context-Part-{N}-{Topic}.md` files

> [!constraint] Discovery ≠ Standard Planning
> WRONG: Create a standard execution plan inside `Meta-{Abbrev}/` with implementation tasks and a different abbreviation.
>
> CORRECT: Create a **discovery plan** inside `Meta-{Abbrev}/` with **reading and consolidation tasks** that produce Consolidated Context Parts. The abbreviation MUST match the parent project. The purpose is context discovery and consolidation — NOT implementation.

## Discovery Step 1: Gather Source Inventory

**Required Reference:** cross-reference `references/verify-discovery-consolidation.md` before authoring Consolidated Context — treat every `file:line` citation and third-party SDK premise in a task brief as a starting hypothesis, verify it against live source before folding it into the output Part, and surface any false premise as a prominent correction rather than a silent fix.

**CONFIRM block (per `references/scaffolding-hygiene.md` §1):**

Before gathering source inventory, output the Discovery context confirmation:

> [!template] Discovery Context Confirmation
> ```
> CONTEXT LOADED — DISCOVERY MODE
> Workflow: Discovery (Meta-Plan creation)
> Trigger: {indicator that triggered Discovery mode}
> Plugin references loaded: {list of loaded conditional refs}
> Next Action: Gather source inventory for {abbreviation}
> ```

<!-- AUTO-MODE: critical -->
Use `AskUserQuestion`: "Confirm Discovery mode for this plan?"
(Auto-default: proceed; user can switch to Standard or Scaffolding.)

Then proceed with the source inventory questions below.

<!-- AUTO-MODE: critical -->
<!-- All Discovery Step 1 questions (Project name, Abbreviation, Vision, Source files, Domains, Expected output) are CRITICAL per S03-03 audit table — no safe inference. -->
Use `AskUserQuestion` to collect:

**Question 1: Project Details**
- What is the project name? (e.g., "DataMigration", "UserAuthentication") — pre-fill from `$1` if provided
- What is the 2-4 character abbreviation? (e.g., "DM", "UA") — this abbreviation will be used across ALL three phases (Meta, Scaffold, Exec)
- Briefly describe the project vision (1-2 sentences)

**Question 2: Source Material**
- What source files/documents need to be read and consolidated? (paths, URLs, or descriptions)
- Are there specific domains or topics to organize findings by?
- What should the consolidated output contain? (e.g., schema definitions, API contracts, design decisions)

## Discovery Step 2: Validate and Design

1. **Validate abbreviation:** 2-4 characters, unique (check `{plans_dir}` for existing). Follow the [Abbreviation Validation Protocol](plan-Part-2-GatherAndGenerate.md#abbreviation-length-validation) — never silently truncate or adjust
2. **Inventory source files:** List all source files with measured KiB and token costs (`python "{plugin_root}/scripts/measure_files.py" {files...} --md`)
3. **Confirm context exceeds `meta_plan_threshold`:** Sum total source tokens and add the expected growth (`references/session-context-budget.md` § Context Accumulation Formula). Resolve the threshold from `context.context_window` in `config.yaml` (100K on Pro, 500K on Max). If that total is below it and an implicit indicator chose Discovery, recommend a Standard plan instead. If an explicit indicator chose Discovery, report the total and keep Discovery unless the user switches
4. **Group sources by domain/topic:** Each group becomes a discovery sprint or session focus area
5. **Define expected Consolidated Context Parts:** One part per execution scope (each part < 22K measured tokens), with anticipated `Scope:` values. State the target in bytes beside the token figure, and add a split index when the estimate is within 20% of the ceiling.
6. **Freeze the request, before the first write of the plan:** run the [Requirements Capture Step](plan.md#requirements-capture-step). It can still ask for another plan name. Its sources are what the person wants built: the vision, the requirements and each document that states requirements. Leave out every instruction on how to read or consolidate the sources. Leave the key `requirements` out of the meta spec, so the META Master Plan reads `**Requirements:** none`: a Discovery phase changes no code to review. Scaffolding Step 5 names the copy in the Execution Plan.
7. **Adopt the design:** run the [Design Document Step](plan.md#design-document-step). A Meta plan writes the copy now, before its first `build`. Create `{plans_dir}/{PlanName}/` for the write when it is absent.

## Discovery Step 3: Create Folder Structure

Create the Meta-Plan structure under `{plans_dir}`:

```
{plans_dir}/{PlanName}/
└── Meta-{Abbrev}/
    ├── {Abbrev}-META-Master-Plan.md
    ├── Sprint-01-Discovery/
    │   ├── {Abbrev}-META-S01-Sprint-Plan.md
    │   └── Session-01-{SessionName}/
    │       ├── {Abbrev}-S01-01-Orchestration.md
    │       ├── {Abbrev}-S01-01-Recovery.md
    │       ├── {Abbrev}-S01-01-{##}-{Agent}-{Task}.md
    │       └── Outputs/
    └── Outputs/                                # Consolidated Context Parts go here
```

**Naming rules** (see [Meta-Plan File Naming](plan.md#meta-plan-file-naming) for full reference):
- Master Plan: `{Abbrev}-META-Master-Plan.md` (META infix distinguishes from Execution Plan)
- Sprint Plans: `{Abbrev}-META-S{XX}-Sprint-Plan.md` (META infix)
- Orchestration/Recovery: standard naming, no META infix (structural files)
- Task outputs: `{Abbrev}-META-S{XX}-{YY}-{TaskOutput}.md` (in session `Outputs/`)
- Consolidated outputs: `{Abbrev}-Consolidated-Context-Part-{N}-{Topic}.md` (in `Meta-{Abbrev}/Outputs/`)

## Discovery Step 4: Generate Meta-Plan Files

Use standard templates with the following overrides:

**Master Plan overrides:**
- Vision: "Context discovery and consolidation for {PlanName}" — NOT implementation
- Purpose: "Read source material, cross-reference findings, and produce Consolidated Context Parts"
- Success Criteria: Define what each Consolidated Context Part must contain
- List all source files/documents to be read (by reference, not loaded into the Master Plan)
- Expected output: Number and topics of Consolidated Context Parts
- Headings: the metadata spec keeps `Discovery Inputs` in the master plan's `optional_sections`. Its `Source Material`, `Expected Consolidated Context Parts`, `Hypotheses` and `User-Action Gates` H3s then carry the source list, the Parts with their Scope, the hypotheses and the gates. Never add these as `Plan-Specific Sections` H3s
- Design copy: when Discovery Step 2 wrote a copy, it is row 1 of `Source Material`, with Location `../{Abbrev}-Design-Document.md`
- Hypotheses: write a row only for a claim a task in this plan tests. Name that task in Confirmed By. Give the task an execution step that tests the claim and a success criterion that returns CONFIRMED, REFUTED or UNVERIFIED. The session's orchestrator writes the verdict into Status when it closes the session. The scaffolder strips the template comment under Hypotheses, so this bullet is the copy a scaffolded plan's author reads

**Sprint Plan overrides:**
- Objective: "Gather and consolidate context for {domain/topic}" — NOT "implement"
- Sessions focused on reading and cross-referencing, not code generation

**Orchestration overrides:**
- Execution Strategy: **DELEGATED** (mandatory for META sessions — each agent needs fresh context to read sources)
- Context Boundary: keep the template's `> [!constraint] Mandatory Context Boundary` callout (Reviewer Check 012). It states that the orchestrator reads plan files only, and task agents read the source material
- User-Action Gate: when a session stops for the user's answer, the metadata spec keeps `User-Action Gate` in that session's Orchestration and Recovery `optional_sections`. The Orchestration section names where the session stops, what it hands the user and the allowed answers. Its Blocks Task cell names a task id, or `session end` for a gate that holds the closeout, the commit and the push. The Recovery section tracks each gate as `OPEN`, `RATIFIED` or `REJECTED`

**Task design rules:**
- Tasks are **reading and consolidation** tasks, not implementation tasks
- A meta spec sets `omit_code_sections: true` at plan level. The task template's code-only sections then drop in one setting, and Verification Commands stays. The key is build-only, so `plan_build.py` reads it and the core `lint-spec` does not
- Each task reads a subset of source files and produces organized findings
- The **final task** in a session (or a dedicated consolidation session) combines findings into Consolidated Context Parts
- Agent assignments: Use **Opus** for cross-referencing and consolidation tasks (complex analysis); use **Sonnet** for straightforward reading tasks

## Discovery Step 5: Define Consolidation Tasks

The most critical part of the Discovery plan. The final task(s) must produce Consolidated Context Parts with this structure:

**Each Consolidated Context Part MUST have:**
- A header with `Scope:` field identifying which execution sprint it feeds
- A `What This Enables` section describing what downstream work this context supports
- Cross-references to other parts where topics overlap
- Full substantive detail — consolidation means organize and deduplicate, NOT summarize
- A `## Files Touched` section in the `Path | Role | Size` shape of `templates/backlog-item.md`. It lists each file the part's findings would read, edit or create. Measure an existing file with `measure_files.py`. Flag the estimate for a file that does not exist yet.
- < 22K measured tokens per part (verify with `measure_files.py`); use multiple parts as needed. State the target in bytes beside the token figure, and add a split index when the estimate is within 20% of the ceiling.

**Roll-up:** the last consolidation task writes a `## Files Touched Roll-Up` section in the last Consolidated Context Part. The section lists each distinct path of the parts' `Files Touched` tables once, with the parts that name it. A single consolidation task is the last one. Scaffolding reads the roll-up with that part.

**Task file for a consolidation task should specify:**
- **Objective:** "Consolidate findings from {sources} into Consolidated Context Part(s) for {scope}"
- **Required Context:** The reading task outputs from earlier tasks in the session
- **Expected Output:** `Meta-{Abbrev}/Outputs/{Abbrev}-Consolidated-Context-Part-{N}-{Topic}.md`
- **Success Criteria:** All source material covered, no substantive content lost, organized by execution scope. Also: every part the task writes carries a `## Files Touched` section. The last consolidation task alone adds: the `## Files Touched Roll-Up` section's distinct path count equals the count of distinct paths across all parts' `Files Touched` tables

## Discovery Step 6: Validation

Standard checklist applies, plus:

```
[ ] Plan is inside Meta-{Abbrev}/ folder
[ ] Master Plan and Sprint Plans include META infix (e.g., {Abbrev}-META-Master-Plan.md)
[ ] Orchestration and Recovery files use standard naming (no META infix)
[ ] Abbreviation matches the project abbreviation (not a new one)
[ ] Master Plan purpose is "discovery and consolidation" (NOT implementation)
[ ] Tasks are reading/consolidation tasks (NOT implementation tasks)
[ ] Execution Strategy is DELEGATED
[ ] Final task(s) produce Consolidated Context Parts in Meta-{Abbrev}/Outputs/
[ ] Expected Consolidated Context Parts are defined with Scope values (the `Expected Consolidated Context Parts` H3 under `Discovery Inputs`)
[ ] Source files are listed by reference in Master Plan (the `Source Material` H3 under `Discovery Inputs`)
[ ] A plan with a user gate keeps `User-Action Gates` in the Master Plan and `User-Action Gate` in the gated session's Orchestration and Recovery files
[ ] Each Consolidated Context Part target is < 22K measured tokens (measure_files.py — OK on all three gates). State the target in bytes beside the token figure, and add a split index when the estimate is within 20% of the ceiling.
[ ] Every consolidation task's Success Criteria require a `## Files Touched` section in the `Path | Role | Size` shape in every part it writes
[ ] The last consolidation task's Success Criteria, and no other's, require a `## Files Touched Roll-Up` section in the last part, with a distinct path count equal to the count of distinct paths across all parts' `Files Touched` tables
[ ] Plans index regenerated (generate_plans_index.py --write; no hand-written row)
```

## Discovery Step 7: Output Confirmation

```
META-PLAN CREATED: {PlanName} (Discovery Phase)

**Abbreviation:** {ABBREV}
**Location:** {plans_dir}/{PlanName}/Meta-{Abbrev}/
**Phase:** 1 of 3 (Discovery → Scaffolding → Execution)

**Source Files:** {N} files (~{X}K total tokens)
**Expected Output:** {N} Consolidated Context Parts in Meta-{Abbrev}/Outputs/

**Files Created:**
- {Abbrev}-META-Master-Plan.md
- Sprint-01-Discovery/{Abbrev}-META-S01-Sprint-Plan.md
- Sprint-01-Discovery/Session-01-{Name}/{Abbrev}-S01-01-Orchestration.md
- Sprint-01-Discovery/Session-01-{Name}/{Abbrev}-S01-01-Recovery.md
- Sprint-01-Discovery/Session-01-{Name}/{Abbrev}-S01-01-{##}-{Agent}-{Task}.md (x{N} task files)
- Sprint-01-Discovery/Session-01-{Name}/Outputs/ (folder)
- Outputs/ (folder for Consolidated Context Parts)

**Next Steps:**
1. Review the Meta-Plan files
2. Execute Discovery sessions with `/planwise run`
3. After Discovery completes, scaffold the Execution Plan with `/planwise plan --scaffold`
```

After the confirmation, proceed to [handlers/plan-Part-3-VerifyConfirmAndReview.md Step 10: Plan Review Gate](plan-Part-3-VerifyConfirmAndReview.md#step-10-plan-review-gate).

---

**Back to:** [handlers/plan.md](plan.md)
