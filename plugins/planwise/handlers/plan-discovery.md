# Handler: /planwise plan — Discovery Workflow

**Loaded by:** [`handlers/plan.md`](plan.md) Step 0, when Discovery mode is detected.

**When:** Total context exceeds `meta_plan_threshold` (100K on Pro, 500K on Max — see `references/session-context-budget.md` §5 Threshold Formulas), or the user explicitly requests a Meta-Plan. The Discovery phase reads source material, cross-references it, and produces Consolidated Context Parts, each of the kind `sprint` or `reference`.

**Output:** `Meta-{Abbrev}/Outputs/{Abbrev}-Consolidated-Context-Part-{N}-{Topic}.md` files

> [!constraint] Discovery ≠ Standard Planning
> WRONG: Create a standard execution plan inside `Meta-{Abbrev}/` with implementation tasks and a different abbreviation.
>
> CORRECT: Create a **discovery plan** inside `Meta-{Abbrev}/` with **reading, consolidation and design tasks** that produce Consolidated Context Parts. The abbreviation MUST match the parent project. A design task designs the later work and carries out none of it.

## Discovery Step 1: Gather Source Inventory

**Required Reference:** cross-reference `references/verify-discovery-consolidation.md` before authoring Consolidated Context. It says how to check a citation and a premise against live source.

**CONFIRM block (per `references/scaffolding-hygiene.md` §1):**

Output this first:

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

<!-- AUTO-MODE: critical -->
<!-- All Discovery Step 1 questions (Project name, Abbreviation, Vision, Source files, Domains, Expected output) are CRITICAL: only the user knows the answers, so there is no safe inference. -->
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
5. **Define expected Consolidated Context Parts:** Give each expected part these three properties:
   - **Kind.** One `sprint` part stands for each execution sprint. A `reference` part holds the decisions and conventions that more than one sprint uses.
   - **Size.** Each part stays under 22K measured tokens. State the target in bytes beside the token figure. When the estimate is within 20% of the ceiling, plan two parts. Two `sprint` parts are two sprints. Number the N expected parts from 1, and reserve a series of overflow numbers for each one: Part k owns k+N, k+2N, k+3N and so on. With parts 1 and 2, Part 1 owns 3, 5, 7 and Part 2 owns 4, 6, 8.
   - **Dependencies.** Name the parts it depends on, or `none`. The dependencies of the design tasks come from this list, because the `**Depends On Parts:**` line of a part is written only when the plan runs. These dependencies hold no circle, because two design tasks would then wait for each other.
6. **Freeze the request, before the first write of the plan:** run the [Requirements Capture Step](plan.md#requirements-capture-step). It can still ask for another plan name. Its sources are what the person wants built: the vision, the requirements and each document that states requirements. Leave out every instruction on how to read or consolidate the sources. Leave the key `requirements` out of the meta spec, so the META Master Plan reads `**Requirements:** none`: a Discovery phase changes no code to review. Scaffolding Step 5 names the copy in the Execution Plan.
7. **Adopt the design:** run the [Design Document Step](plan.md#design-document-step). A Meta plan writes the copy now, before its first `build`. Create `{plans_dir}/{PlanName}/` for the write when it is absent.

## Discovery Step 3: Folder Structure

This is the tree that `build` writes under `{plans_dir}` in Step 4. Create nothing below `Meta-{Abbrev}/` by hand:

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

**Naming rules:** [Meta-Plan File Naming](plan.md#meta-plan-file-naming). A task output is `{Abbrev}-META-S{XX}-{YY}-{TaskOutput}.md`, in the session `Outputs/`.

## Discovery Step 4: Generate Meta-Plan Files

**How the files are built:** [Steps 4-7](plan-Part-2-GatherAndGenerate.md#steps-4-7-generate-files) of Part 2 build the files of a Discovery plan under the configured authoring mode. The size gate, the `Planned:` line and the modes `inline`, `delegated` and `workflow` stand there. A session without the Workflow tool takes the delegated dispatches.

**What the authoring agents get:** On the `delegated` and `workflow` routes, the `planwise:plan-author` agent writes the session bodies. It reads the notes file and never this handler. So before the first dispatch, the main session copies these texts into the notes file `{Abbrev}-PlanNotes.md`, in full, with the real paths and names filled in. Only `{plugin_root}` stays as written, because the run fills it:
- the expected parts of Step 2 item 5, each with its kind, its dependencies and its overflow series
- this step from `Master Plan overrides` to its end, with the two gate bodies
- the whole of Step 5
- the lint command of each task, with its real paths and with `{plugin_root}` as written

On the `inline` route, the main session writes the bodies itself.

Use the standard templates, and put these overrides into the spec and the bodies:

**Master Plan overrides:**
- Vision: "Context discovery and consolidation for {PlanName}" — NOT implementation
- Purpose: "Read source material, cross-reference findings, and produce Consolidated Context Parts"
- Success Criteria: each expected part lints clean at stage `ratified`, and the user ratified it
- List all source files/documents to be read (by reference, not loaded into the Master Plan)
- Headings: the metadata spec keeps `Discovery Inputs` in the master plan's `optional_sections`. Its `Source Material`, `Expected Consolidated Context Parts`, `Hypotheses` and `User-Action Gates` H3s then carry the source list, the parts, the hypotheses and the gates. Never add these as `Plan-Specific Sections` H3s. In the `Expected Consolidated Context Parts` table, the `Kind` column holds each part's kind. The `Scope` column holds its content and the parts it depends on. Its targets go into `Target Bytes` and `Target Tokens`. Each overflow series has one row. Its Part cell holds the series, such as `3, 5, 7 and so on`, its Scope reads `overflow of Part {N}`, and its other cells repeat those of its part. That row stays as written, and an unused number is no expected part. `User-Action Gates` holds one row for each of the two gates
- Design copy: when Discovery Step 2 wrote a copy, it is row 1 of `Source Material`, with Location `../{Abbrev}-Design-Document.md`
- Hypotheses: write a row only for a claim a task in this plan tests. Name that task in Confirmed By. Give the task an execution step that tests the claim and a success criterion that returns CONFIRMED, REFUTED or UNVERIFIED. The session's orchestrator writes the verdict into Status when it closes the session

**Sprint Plan overrides:**
- Objective: "Gather and consolidate context for {domain/topic}" — NOT "implement"

**Orchestration overrides:**
- Execution Strategy: **DELEGATED** (mandatory for META sessions — each agent needs fresh context to read sources)
- Context Boundary: keep the template's `> [!constraint] Mandatory Context Boundary` callout (Reviewer Check 012). State one exception beside it: the orchestrator reads the `## Open Questions` section of each part, and no other section of it
- User-Action Gate: every Discovery plan has the approaches gate, which blocks the closing task, and the ratification gate, which blocks session end. The metadata spec keeps `User-Action Gate` in the Orchestration and Recovery `optional_sections` of the closing task's session. The Recovery file holds one OPEN row for each gate from the start

**The gate bodies:** In the gated session, the body `<!-- section: ## User-Action Gate -->` replaces the whole section, in the Orchestration and in the Recovery file. A later run never reads this handler.

The Orchestration body, with the real id in place of `{closing task id}`, the real paths in place of {planwise_root} and {meta_dir}, and `{plugin_root}` as written:

````
| Gate | Blocks Task | Hands the User | Allowed Answers | After the Answer | No Answer |
|------|-------------|----------------|-----------------|------------------|-----------|
| approaches | {closing task id} | after steps 1 and 2: the path of each part, the `OPEN` lines, the coverage line with its count of whole-file deferrals, and the last line of the lint | approve, or a change | step 4 | the gate stays `OPEN`, and the closing task does not run |
| ratification | `session end` | after step 5: the path of each finished part, and the reading of step 5 | `ratify`, `reject` | steps 6 to 8 | the gate stays `OPEN`, and the session does not end |

**Repairs:** the table `Repairs` of the Recovery file is the only record of the work that a task still owes. Only this script writes it:

```
python -B "{plugin_root}/scripts/discovery_repairs.py" --meta-dir "{meta_dir}" --closing "{closing task id}" COMMAND
```

COMMAND is one of these four:

- `add --task ID --text-file FILE` adds a row for the task that must act. Before any dispatch, add one for each finding, each answer that needs work and each reject reason. Its full text goes into a scratch file, or to stdin with `-` as FILE. Never quote it in the command, because it can hold backticks and pipes.
- `start --task ID` comes once for each run of a task of this plan, a first run included, directly before its dispatch, and only when no run of that task is in flight. When the spawn itself is refused, no run began, so the repaired prompt keeps the same block and takes no second `start`. Paste the printed block into the prompt as it stands, on the lines after `Pinned blocks:` and before `Scratch prefix:`. That prompt holds both lines. When the task has no open row, the prompt gets no block. For the closing task, `start` exits 2 while a task that it depends on has an open row: run that row first.
- `finish --task ID --status=STATUS` comes directly after every return, with `COMPLETE`, `PARTIAL` or `BLOCKED`. A first run with no rows takes it only for `PARTIAL`, with no change report. The options come from the status block:
  - `--done N,N`: the finished rows.
  - `--left-file FILE`: all that a `PARTIAL` return left.
  - `--changed-file FILE`: the change report, which is every item that the status block names, for `BLOCKED` too. When it says `nothing changed`, use `--unchanged` instead. A run over `place` rows alone takes no `--left-file` and needs no change report.
- `status` prints the open rows, producers first. Exit 1 means that a row needs work. Run the task of the first row that can run. When none can run, run each task that the first waiting row names. Then ask again. Exit 0 means that no row is open, or that the approaches gate alone holds each one back. After a `/clear`, a row in flight is a run that was cut off, and `start` handles it.

Run one command at a time. Exit 2 means that nothing changed: read the message, repair the call, and never edit the table by hand. The task of a row may sit in another session, and a COMPLETE task keeps its status row. When a row cannot run, because its task or a task that it waits for returned BLOCKED, or a yes of the user is missing, this procedure stops: ask no gate, and tell the user what waits.

**Where a row goes:**

- While the approaches gate reads `OPEN`, a finding goes to the design task whose Output line names the part, or to the consolidation task of a `reference` part. `has no home in a part` goes to the consolidation task whose Expected Output names that task output.
- After it, a finding goes to the closing task. An open question belongs to the ratification gate, and gets no row before its answer. Ask the user that question alone, as in steps 2 to 4, with `ratification` in its Gate cell. The approaches gate keeps `RATIFIED`.
- At any time, an open code fence or a wrong folder of a task output goes to the reading task that wrote the file, with `--place` after `add`. For a wrong folder, the text names the old and the new path, and the write list of the prompt holds both.
- A repair under the `Outputs/` of another COMPLETE session first needs the user's yes, which covers both paths of a wrong folder. Record it for each path below `### Prior-Sprint Outputs Override`, in the table `| Path | Owning sprint | Change | Acknowledged by | Reason |`, such as `| the path | PN S01-01 | M (+1 -0) | user | the reason |`. Correct the change after the repair.

**An answer that needs a row** is a change, an answer after the approaches gate or a `reject`. It takes two writes in this order. First `add` the row for the closing task: its text names the gate, the question, the person and the date, and gives the answer in full. Then write the question row.

1. Before the approaches gate, run `python -B "{plugin_root}/scripts/lint_context_part.py" --config "{planwise_root}/config.yaml" --stage design --meta-dir "{meta_dir}"`. It must exit 0. Add a row for each finding without an open one, and run the rows until `status` exits 0. After a finding or a repair, run the command again.
2. Read the `## Open Questions` section of each part, and no other section of it. An overflow file is a part too.
3. Ask the user first to approve or change the approaches, so a run with no open question still asks. Each open question of a part is one more question, with its options and its recommendation.
4. Write each answer into the Recovery file, one question row each, in the user's own words. Its Question cell names the question's place. A change is an answer that needs a row. A deferral, or no reply at all, is no answer: its question row reads `DEFERRED` or `no answer` until an answer replaces it, and the gate in its Gate cell stays `OPEN`. When such a question row is left, tell the user what waits, and stop there. When every question of the approaches gate has an answer, repeat step 1 until its command and `status` both exit 0. Then that gate reads `RATIFIED`, and the closing task folds the answers. It never reads `REJECTED`.
5. When the closing task reads COMPLETE and `status` exits 0, run `python -B "{plugin_root}/scripts/lint_context_part.py" --config "{planwise_root}/config.yaml" --stage ratified --meta-dir "{meta_dir}"`. It must exit 0. Treat each finding as in step 1.
6. While this gate reads `OPEN`, ask for `ratify` or `reject` in every round. An answer of an earlier round does not count, and each round has its own question row. On `ratify`, write the answer. The gate reads `RATIFIED`, and this procedure ends here.
7. On `reject`, `add` the user's reason as a row for the closing task, and then write the reason beside the answer. The gate stays `OPEN`. It never reads `REJECTED`, because the run handler stops for good at such a row.
8. On `reject`, run that row. When `status` exits 0, go back to step 5 and ask the gate again.

After a `/clear`, first look in `Repairs` for an answer that no question row holds. Write its question row, and do not ask that question again. Then run, in dependency order, each task of the session that does not read COMPLETE and each row that can run, except the closing task while the approaches gate reads `OPEN`. Then go to step 1 when the approaches gate reads `OPEN`. Go to step 5 when it reads `RATIFIED`. Ask a question of step 3 only when it has no answer yet. Step 6 always asks. When the ratification gate reads `RATIFIED` too, this procedure has ended.

Claude never answers a gate for the user, and never records a recommendation as the user's answer. A gate with an unanswered question stays `OPEN`.
````

The Recovery body, as it stands:

```
| Gate | Status | Date Asked | Answer |
|------|--------|------------|--------|
| approaches | OPEN | - | see the question rows below |
| ratification | OPEN | - | see the question rows below |

One row per question. For a question of a part, the Question cell holds the part number and the heading of the question block as written. That number stands for the part with all its overflow files, which the Master Plan lists. Write each row before you ask the next question, and every row of one prompt before any dispatch. Answered By names the person, never the agent, and reads `n/a` for `no answer`. Rationale reads `none given` when the user gave no reason.

| Gate | Question | Answer | Answered By | Date | Rationale |
|------|----------|--------|-------------|------|-----------|

**Repairs:** only the script that the Orchestration names writes this table.

| # | Task | Kind | Repair | State |
|---|------|------|--------|-------|
```

**Task design rules:**
- After the reading tasks, the last sprint holds the **consolidation, design and closing** tasks, which Step 5 defines
- A meta spec sets `omit_code_sections: true` at plan level. The task template's code-only sections then drop, and Verification Commands stays
- Each reading task reads a subset of source files and produces organized findings. Its task file carries the next two rules, and the rules of every task kind in Step 5
- A reading task writes its output to `Meta-{Abbrev}/Sprint-*/Session-*/Outputs/`, as a `.md` file whose name starts with `{Abbrev}-META-`. The folder command reads no file with another name
- A task output starts each section with a `##` heading. It closes each code fence, and it holds no commented-out H2 and no comment in a heading. The lint can lose a section that stands between two stray fence lines
- Agent assignments: **Opus** runs the consolidation, design and closing tasks. **Sonnet** runs a plain reading task, and **Opus** one that cross-references sources

## Discovery Step 5: Define Consolidation and Design Tasks

Each part follows [`templates/consolidated-context-part.md`](../templates/consolidated-context-part.md). That template is the only list of its headings, fields and limits. The plan author copies the rules of each task kind into its task files. On the `inline` route, they come from this step. On the `delegated` and `workflow` routes, they come from the notes file.

**The task kinds:**

| Task | How many | Depends on | Writes | Lint command |
|---|---|---|---|---|
| consolidation | one for each part, of either kind | the reading tasks whose outputs the part uses. For a `reference` part, also the consolidation task of each part that Step 2 item 5 names for it | the facts of a sprint part, or the whole of a reference part | `--stage facts` for a sprint part, `--stage design` for a reference part |
| design | one for each sprint part | the consolidation task of its part, the consolidation task and the design task of each sprint part that Step 2 item 5 names for it, and the consolidation task of each reference part | the same file, completed | `--stage design` |
| closing | exactly one | every reading task, every consolidation task and every design task | the answers of the approaches gate, folded into the parts | `--stage ratified --meta-dir` |

A dependency on a task of another session or sprint takes the `cross-session:` or `cross-sprint:` form, with the full Task ID.

**The lint commands:**

```
python -B "{plugin_root}/scripts/lint_context_part.py" --config "{planwise_root}/config.yaml" --stage facts "{part}"
python -B "{plugin_root}/scripts/lint_context_part.py" --config "{planwise_root}/config.yaml" --stage design "{part}"
python -B "{plugin_root}/scripts/lint_context_part.py" --config "{planwise_root}/config.yaml" --stage design --meta-dir "{meta_dir}"
python -B "{plugin_root}/scripts/lint_context_part.py" --config "{planwise_root}/config.yaml" --stage ratified --meta-dir "{meta_dir}"
```

- The plan author copies the command of each task into its Verification Commands, with exit 0 as the expectation. Exit 1 reports a finding, and exit 2 an input that the lint could not read.
- The plan author replaces {planwise_root}, {meta_dir} and {part} by the real paths, because a run fills only `{plugin_root}`.
- No task but the closing task runs a folder command.

**The Output line of each task:**

- A consolidation task and a design task name their part and its overflow series.
- The closing task names every part and every overflow series.
- A series is one entry: its first path, and the rest in words. With two expected parts, Part 1 has these two entries, and a spawn prompt copies them whole as the write permission:

  ```
  {meta_dir}/Outputs/{Abbrev}-Consolidated-Context-Part-1-{Topic}.md
  {meta_dir}/Outputs/{Abbrev}-Consolidated-Context-Part-3-{Topic}.md (only after a split, then the same name with 5, 7 and so on, in steps of 2)
  ```
- The Expected Output of each of these tasks says that an overflow file exists only after a split, that an absent one is correct, and that the orchestrator leaves an absent one out of the output check.

**The Required Context of each task:**

- Consolidation: the template, `references/verify-discovery-consolidation.md`, the reading outputs that its part covers, and the source roots. For a `reference` part, also the parts it depends on.
- Design: the template, its part, the parts it depends on, every `reference` part, and the source roots.
- Each reading, consolidation and design task has one folder row, a scoped read: the `Outputs/` folder of its session for a reading task, the folder `Meta-{Abbrev}/Outputs/` for the other two. The runner opens there only the files of its own Output line that exist and, for a consolidation or design task, an overflow file of a listed part that exists.
- Closing: the template, `references/verify-discovery-consolidation.md`, the Recovery file and, as scoped reads, the folder `Meta-{Abbrev}/Outputs/` with every part, the `Outputs/` folder of each reading session, and the source roots.
- A scoped read is one row for a folder, because a runner reads each listed file in full. An execution step says what it opens there. In a source root, that is only the files that a finding or a Files Touched row names.
- No row names an overflow path, a reading task's own output or a consolidation task's own part, because a runner stops at a missing Required Context file. The folder row covers such a file.

**A part over the limit:** When the lint reports the size of a file, the same task moves whole work items into the overflow part, or whole decisions and conventions of a `reference` part. That file takes the next unused number of the series. The task runs its lint command on each file of the part, and it repeats the move until each file passes. Every task that writes a part carries this rule.

- A work item that is over the limit by itself becomes two items, as the template splits an item. Each one has its own facts, its Source lines and every field of the stage. A convention is split in the same way.
- Write the second half first, in the overflow part, with a new id or name. The first words of its Problem, or of the convention, name its origin, such as `Split from W02.` Then trim the first half, which keeps its id. Then remove that sentence.
- What moves keeps its id or its name, so a row and a Question cell still find it. A new id is one that no file of the part holds, so an overflow file may start at `W04`.
- An id or a name in two files of the part is an unfinished move, and `Split from` is an unfinished split. The task finishes both.
- A question block moves with its item, and keeps its heading as written. A new block takes a `Q` number that no file of the part holds.
- After a split, each question block names each half that it concerns. In a consolidation or design run with no `## Repairs` section, no question row names the block yet, so its heading takes the ids, such as `### Q1. W02, W04: {question}`. In any other run, the heading stays, and the `Recommendation:` line names them.
- The overflow part has its own header and dependencies. An overflow `sprint` part is one more sprint, with its own Sessions table from the design stage on.
- No item depends on an item of another part. A part that needs a moved item names the overflow part in its `**Depends On Parts:**` line.
- Each later task of the part works on every file of it. So the design task of the original part designs each one, and the closing task folds the answers of each one.

**The rules of every task kind**, the reading task included:

- Before it writes, it reads each file of its own Output line that exists. Such a file is a draft, and the task goes over the whole of it with all its rules. It keeps what is right, an earlier design and the headings of a task output included. Then it writes what is missing and repairs what is wrong. A reading task goes over its sources again too. The closing task searches its files instead, and its own rules name its work.
- A `## Repairs` section of the prompt says what the run covers, which files it opens and what its status block names. It wins over the rules of the task file and over the order to read every listed file.
- When a task runs out of room, it returns PARTIAL, and names all that is left, unread sources and unchecked items included. It asks that the next prompt name this work, say that the rest is checked, and say which listed files to open. A prompt that says so limits the run in the same way.

**The rules of a consolidation task:**

- It keeps full detail. It organizes and removes duplicates. It does not summarize.
- It re-checks each finding against the live tree on the day it runs, and gives it one disposition: still true, already fixed, or changed. A finding that is still true goes into a work item. One that is already fixed gets a Deferred row with the evidence. One that changed goes in with today's facts.
- It re-locates each `file:line` by its symbol or by a distinctive phrase, and writes the symbol, the line and the date.
- It counts again each count that a source states, and writes the command beside the figure.
- A claim that something is absent names every spelling searched and one search that did hit.
- A false premise of a source gets a Decisions row that states what the source says and what the tree shows. The correction stands in that row alone, with no heading of its own. `references/verify-discovery-consolidation.md` says how to check a premise.
- It writes the first pass of the template: the part header, the facts of each work item, the decisions, the questions and the deferred rows. It writes no design field, and it never empties a filled one.
- Every H2 section of every task output has a home in some part. The Expected Output of each consolidation task names the output files that its part must cover, so each file has one owner.
- The Purpose says what the sprint delivers, or which decisions a reference part holds. The Sources line lists every task output that the part cites, and no other file. A live file stands in the text of the finding that it proves, with its line and the date. The `**Depends On Parts:**` line names only expected parts and overflow parts on disk.
- Each table row starts with a pipe, with no blank line inside a table. Each code fence is closed.
- It writes no HTML comment into a part.
- Before it returns, it searches the part for `TBD`, for `unmeasured (`, for `Split from` and for template text in braces. The lint can pass all four.

**The rules of a design task:** the last two rules of a consolidation task bind it too.

- It checks each item against its rows, its part, the parts it depends on and every `reference` part.
- It compares the possible approaches of a work item and writes the one it chose, in sentences. It recommends the complete treatment, and it names the constraint when it takes a narrower one.
- Each numbered step names one file and one edit, and it opens with the path as the Files Touched row spells it. An item over the step cap of the template is split into two items.
- It fills the Sessions table, the header lines of each item, the Resolution, the Files Touched table and the Verification fence. It measures each existing file with `{plugin_root}/scripts/measure_files.py`, and it marks the size of a new file as an estimate.
- Each file has its own Files Touched row, never a folder or a pattern, and no Size cell reads `n/a`. A `READ` or `EDIT` path is on disk, or an earlier item creates it. A `CREATE` path is not on disk yet.
- An item depends only on items that run before it.
- Each command of a Verification fence ran once, except a `user-run` one. One comment line below it holds that reading with its date, and the output after the work item is done. The plan lint drops a second line.
  - An empty reading also holds a control, a run that did find a match. For a search, that is a run on a scratch copy with one matching line added: `# pre-edit: 0 (2026-12-01); control (sample 'save jar'): 1 → expect 3`.
  - Another command names a run that prints a number: ``control: `{command}` -> {n}`` in place of the sample.
  - A value that must not change reads `# pre-edit: 3 (2026-12-01) → expect 3, invariant: 3`.
  - A command whose subject does not exist yet reads `# pre-edit: file absent (2026-12-01); control (sample 'save jar'): 1 → expect 3`.
  - A command that changes live state, costs money or needs the user never runs in Discovery. It stands in one comment line of its own, with no reading: `# user-run: {command}, expect {result}`.
- Each command has its own result, never `as expected` or a note in an HTML comment.
- A work item that relies on a reference part states the decision inline.
- No path under the Meta folder stands in Files Touched, in a step or in a Verification command. A fact that sits in a task output is copied into the Problem. No sentence sends the reader to a Discovery file.
- It checks the Summary and the Acceptance Criteria against the chosen approach and finishes them. Each criterion is an unticked `- [ ]` line.
- A choice that belongs to the user goes into the part's `## Open Questions`, with options and a recommendation. The lint sees a question only there, in the block form of the template. The Resolution states the recommended option until the answer arrives. A fact that the task can measure is never a question.

**The rules of the closing task:** its task file carries the rules of a design task too. They bind the items that it changes. It also carries the consolidation rules on the live re-check and its disposition, the `file:line`, the counts, the claims of absence and the false premises. These bind each finding, decision and work item that it adds.

- Its work is each question block whose question row in the Recovery file holds an answer, and each row of its prompt. A `## Repairs` section adds to the question blocks and replaces none. The Question cell names the part, its overflow files included, and the heading of the block.
- It works by a search, and it reads no part in full. An execution step tells it to search every part file on disk, overflow files included, for the headings, the `**Depends On Parts:**` lines and the open questions. Then it opens only the sections that an answer, a repair or a lint finding names, and the items and parts that depend on them.
- It finishes one answer at a time. It folds the answer into the Resolution of each item that the block names, or into a Decisions row whose Source cell reads `user, {YYYY-MM-DD}`, the day of the answer. It corrects the other sections of that item, and each item and part that depends on it. Then it removes the question block, as the last edit of that answer. A block that is gone marks a finished answer, and no run checks it again. A question with no answer keeps its block.
- For a row, it checks the item and all that depends on it, and finishes what is missing.
- When an answer replaces an approach, it rewrites the Summary, the Resolution, the Files Touched table, the Verification fence and the Acceptance Criteria of that item.
- It repairs any part that a repair or a finding of the folder command names, and runs its command again. A section with no home gets one in the part whose `**Sources:**` line lists its file.
- It follows its own changes in every part that depends on them. Each `sprint` part depends on each `reference` part. For a finding of the folder command, it corrects each dependent item and part first, and the place that the finding names last.
- An open code fence or a wrong folder of a task output is not its work, and a new open question waits for the user. It reports both, and returns COMPLETE when no other finding is left.
- It writes no list of files over all parts. The folder command prints that list.

## Discovery Step 6: Validation

Standard checklist applies, plus:

```
[ ] Plan is inside Meta-{Abbrev}/ folder, under the project abbreviation (not a new one)
[ ] Master Plan and Sprint Plans include the META infix. Orchestration and Recovery files do not
[ ] The Master Plan purpose is "discovery and consolidation", and the tasks are reading, consolidation, design and closing tasks (NOT implementation)
[ ] Execution Strategy is DELEGATED
[ ] Each expected part has its `Kind`, `Scope`, `Target Bytes` and `Target Tokens` in the `Expected Consolidated Context Parts` table, by the size rule of Step 2 item 5
[ ] Under `Discovery Inputs`, the Master Plan lists the source files by reference in `Source Material`, and `User-Action Gates` holds one row for each of the two gates
[ ] Each expected part has one consolidation task, and each expected sprint part has one design task. An overflow part has no task of its own. The plan has exactly one closing task
[ ] Each overflow number is reserved once, after the last expected number
[ ] The Output line of each of those tasks follows `The Output line of each task` of Step 5, and its Expected Output says that an absent overflow file is correct
[ ] The Required Context of each task, a reading task included, holds the rows that Step 5 names, and no row names an overflow path
[ ] Each consolidation, design and closing task depends on the tasks that the table `The task kinds` of Step 5 names for it, in the form that Step 5 gives. The dependencies of the parts hold no circle
[ ] Each task carries every rule that Steps 4 and 5 give its kind, and its lint command, if any, with real paths and with `{plugin_root}` as written. No task but the closing task runs a folder command
[ ] In the session of the closing task, the approaches gate blocks that task, and the ratification gate blocks `session end`. The Orchestration holds the numbered steps of both gates and the commands for `Repairs`, with real paths and the real id in each command. The Recovery file holds one `OPEN` row for each gate, under the same gate id, and ends with the empty `Repairs` table
[ ] Plans index regenerated (generate_plans_index.py --write; no hand-written row)
```

## Discovery Step 7: Output Confirmation

```
META-PLAN CREATED: {PlanName} (Discovery Phase)

**Abbreviation:** {ABBREV}
**Location:** {plans_dir}/{PlanName}/Meta-{Abbrev}/
**Phase:** 1 of 3 (Discovery → Scaffolding → Execution)

**Source Files:** {N} files (~{X}K total tokens)
**Expected Output:** {N} sprint parts and {N} reference parts in Meta-{Abbrev}/Outputs/

**Files Created:**
- {Abbrev}-META-Master-Plan.md
- Sprint-{XX}-Discovery/{Abbrev}-META-S{XX}-Sprint-Plan.md
- Sprint-{XX}-Discovery/Session-{YY}-{Name}/ with {Abbrev}-S{XX}-{YY}-Orchestration.md, {Abbrev}-S{XX}-{YY}-Recovery.md, {N} task files and Outputs/
- Outputs/ (folder for Consolidated Context Parts)

**Next Steps:**
1. Review the Meta-Plan files
2. Execute Discovery sessions with `/planwise run`. It stops at two gates: you approve the approaches, then you ratify the parts
3. Then scaffold the Execution Plan with `/planwise plan --scaffold`
```

Then proceed to [handlers/plan-Part-3-VerifyConfirmAndReview.md Step 10: Plan Review Gate](plan-Part-3-VerifyConfirmAndReview.md#step-10-plan-review-gate).

---

**Back to:** [handlers/plan.md](plan.md)
