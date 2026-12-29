# Handler: /planwise plan — Part 2: Gather and Generate

**Part 2 of 4.** See [`plan.md`](plan.md) for the full four-part pointer table, the Config Gate, the Required References, the index-shape gate and Step 0. [`plan-Part-4-TaskFilesAndEstimates.md`](plan-Part-4-TaskFilesAndEstimates.md) covers Steps 8-8c, and is read next. [`plan-Part-3-VerifyConfirmAndReview.md`](plan-Part-3-VerifyConfirmAndReview.md) covers Steps 8d-10, the Validation Checklist and Deferred Authoring.

This file covers **Steps 1-7**: gather and validate the plan details, create the folder structure, and generate the plan files.

---

## Workflow (continued)

### Step 1: Gather Information

Parse `$1` for the plan name. If `$1` is empty, use `AskUserQuestion` to collect it.

In a chain turn, as [`plan.md`](plan.md) heading "Step 0: Detect Mode" defines it, bind every value below except `{requirements}` from the chain's Design Document and ask nothing, as [`plan-chaining.md`](plan-chaining.md) heading "Author Turn" says.

<!-- AUTO-MODE: critical -->
Use `AskUserQuestion` to collect:

**Question 1: Plan Details**
- What is the name of your plan? (e.g., "UserAuthentication", "DataMigration") — pre-fill from `$1` if provided
- What is the 2-4 character abbreviation? (e.g., "UA", "DM")
- Briefly describe the vision (1-2 sentences)
- Which backlog item(s) does this plan resolve, if any? (item ids, or "none")

**Question 2: Scope**
- How many sprints do you anticipate? (1-5)
- For EACH sprint in that count, what is its name and purpose? (e.g., "Sprint 1: CoreAuth — login and registration; Sprint 2: AdvancedAuth — SSO and MFA")
- For EACH sprint, how many sessions does it need, and what is each session's name? (default: 1 session per sprint)

**Bind the answers before leaving this step.** Later steps consume them by name, so record them explicitly rather than leaving the count in the conversation:

| Bound value | From | Consumed by |
|-------------|------|-------------|
| `{sprint_count}` | the sprint count above | Step 3 (folder tree), Steps 5-7 (per-sprint cardinality), the Validation Checklist |
| `{sprint_names[XX]}` | each sprint's name | Step 3, Step 4's Sprint Overview table |
| `{session_count[XX]}` | sessions in sprint `{XX}` | Step 3, Steps 6-8 (per-session cardinality), the Validation Checklist |
| `{session_names[XX][YY]}` | each session's name | Step 3, Step 9's confirmation block |
| `{resolves}` | the backlog item ids above, or `none` | Step 4's Master Plan `**Resolves:**` header field and its Project Complete When criterion — `/planwise run` closeout closes these items when the plan reaches COMPLETE |
| `{requirements}` | the Requirements Capture Step of Step 2. In a chain turn, the `**Requirements:**` line of the stub Master Plan | item 2 of Steps 4-7: the spec key `requirements`. The per-template fallback writes the Master Plan's `**Requirements:**` line itself |

Under Auto Mode, or when the answer is empty, bind `{resolves}` to `none` unless the invoking context names an item. A `/planwise backlog` Route C dispatch always names one.

**Every sprint AND every session named here gets fully scaffolded in this pass** (Steps 3-9 below) — this handler does not stop after Sprint 1, and it does not stop after each sprint's Session-01. `sum({session_count[XX]})` over all sprints is the number of Orchestration files this pass must produce.

If some sprints are deliberately left unauthored, that is legitimate but MUST be declared — see [Deferred Authoring](plan-Part-3-VerifyConfirmAndReview.md#deferred-authoring) before proceeding.

### Step 2: Validate

Before creating files, verify:

```
[ ] Abbreviation is 2-4 characters (see validation protocol below)
[ ] Abbreviation is unique (check {plans_dir} for existing)
[ ] Vision is clear and actionable
[ ] At least one sprint is defined
```

If validation fails, ask user to correct.

#### Abbreviation Length Validation

> [!constraint] Never Silently Truncate Abbreviations
> WRONG: User provides `HBS-VBD` → handler silently truncates to `VBD` and proceeds.
>
> CORRECT: User provides `HBS-VBD` → handler prompts with `AskUserQuestion` showing the constraint, what they provided, and alternatives.

<!-- AUTO-MODE: critical -->
> [!protocol] Abbreviation Validation Protocol
> 1. Check if the user-provided abbreviation is 2-4 characters
> 2. If valid (2-4 chars) → proceed to uniqueness check
> 3. If invalid (< 2 or > 4 chars) → use `AskUserQuestion` with the following:
>
>    **Prompt the user with:**
>    - The constraint: "Planwise abbreviations must be 2-4 characters"
>    - What they provided: "`{user_abbrev}` is {N} characters"
>    - Alternatives (present all that apply):
>
>    | # | Alternative | When to Show |
>    |---|-------------|--------------|
>    | 1 | "`{matching_abbrev}` (matches existing `Meta-{matching_abbrev}/` — recommended)" | A `Meta-{portion}/` folder exists in `{plans_dir}` for a substring of the provided abbreviation |
>    | 2 | "`{truncated}` (first 4 characters)" | Always (as fallback) |
>    | 3 | "Other — type your preferred 2-4 character abbreviation" | Always |
>
> 4. Validate the user's choice is 2-4 characters — if not, repeat from step 3

Once the name and the abbreviation are settled, run the [Requirements Capture Step](plan.md#requirements-capture-step). In a chain turn, skip it: `register` wrote the copy.

Then run the [Design Document Step](plan.md#design-document-step) to bind the source path. On a Standard plan it writes no copy yet. On the default path, item 5 writes it after the first build. On the fallback path, write it with the Master Plan.

### Step 3: Create Folder Structure

On the default path of [Steps 4-7](#steps-4-7-generate-files), `plan_build.py build` creates this whole tree, so create no folder here and go to Steps 4-7. On the fallback path, create the following structure under the configured `{plans_dir}`. **Two nested loops, both bound in Step 1:** repeat the `Sprint-{XX}-{SprintName}/` block for every sprint (`{XX}` = `01` … `{sprint_count}`), and inside each one repeat the `Session-{YY}-{SessionName}/` block for every session of that sprint (`{YY}` = `01` … `{session_count[XX]}`). Do not stop after the first sprint, and do not stop after each sprint's first session.

```
{plans_dir}/{PlanName}/
├── {Abbrev}-Master-Plan.md
└── Sprint-{XX}-{sprint_names[XX]}/                    # for XX = 01 … {sprint_count}
    ├── {Abbrev}-S{XX}-Sprint-Plan.md                  # one per sprint
    └── Session-{YY}-{session_names[XX][YY]}/          # for YY = 01 … {session_count[XX]}
        ├── {Abbrev}-S{XX}-{YY}-Orchestration.md       # one per SESSION
        ├── {Abbrev}-S{XX}-{YY}-Recovery.md            # one per SESSION
        ├── {Abbrev}-S{XX}-{YY}-{##}-{Agent}-{Task}.md # one per task in that session
        └── Outputs/
            └── .gitkeep                               # Required so Outputs/ is tracked by git
```

Worked example — 2 sprints, the second with 2 sessions (`{sprint_count}` = 2, `{session_count}` = `[1, 2]`, so 3 Orchestrations):

```
{plans_dir}/{PlanName}/
├── {Abbrev}-Master-Plan.md
├── Sprint-01-{Sprint1Name}/
│   ├── {Abbrev}-S01-Sprint-Plan.md
│   └── Session-01-{Name}/  → {Abbrev}-S01-01-Orchestration.md, -Recovery.md, task files, Outputs/.gitkeep
└── Sprint-02-{Sprint2Name}/
    ├── {Abbrev}-S02-Sprint-Plan.md
    ├── Session-01-{Name}/  → {Abbrev}-S02-01-Orchestration.md, -Recovery.md, task files, Outputs/.gitkeep
    └── Session-02-{Name}/  → {Abbrev}-S02-02-Orchestration.md, -Recovery.md, task files, Outputs/.gitkeep
```

**Task File Naming:** `{##}` = two-digit task number (01, 02, 03...) matching the task list.

> [!constraint] Emit `Outputs/.gitkeep` for Every Session Folder
> WRONG — Outputs/ folder created empty; git does not track empty directories, so the folder disappears on clone:
> ```
> mkdir Session-01-{Name}/Outputs    # ← empty dir, not committed
> ```
> CORRECT — write an `Outputs/.gitkeep` placeholder file inside every session's Outputs/ folder so the directory is preserved in version control:
> ```
> Write {plans_dir}/{PlanName}/Sprint-01-{Name}/Session-01-{Name}/Outputs/.gitkeep
> ```
> Apply this to EVERY session folder created during planning (standard mode here, Scaffolding Step 5 for scaffolded plans).

### Steps 4-7: Generate Files

#### Plan Authoring Mode — `context.plan_authoring` (`workflow` by default)

Read `context.plan_authoring` once, before any file is generated, through `scripts/config_loader.py::get_token_saver_extension_config()` — never hardcode it. The accessor returns `inline`, `delegated` or `workflow`, and any other value reads as `workflow`.

**Size gate, on the default path, for every mode.** After item 3's `keys`, read its `plan_size` line. When `sessions` is at most `context.plan_inline_max_sessions`, the route is `inline`, whatever `context.plan_authoring` says. Otherwise the route is the configured mode. The threshold is on the preflight card, and the same accessor returns it. Before you write any body, copy the `Planned:` line of the `keys` output into your reply:

`Planned: {sessions} sessions, {tasks} tasks, route {route}, agents {agents}`

`keys` prints it only with `--config`. When it is missing, fill it from the `plan_size` line. `{agents}` is 0 for `inline`, `agents_delegated` for `delegated` and `agents_workflow_max` for `workflow`. When the opt-in answer or the Fallback sentence changes the route, print the line again with the new route and its agents. On the `inline` route, put every open question to the user before you write a body, and write no notes file. On every route, an answer that changes what the plan must do also goes into the requirements copy, by item 4 of the Requirements Capture Step.

In a chain turn, as [`plan.md`](plan.md) heading "Step 0: Detect Mode" defines it, the `inline` route differs in two ways. An open question follows [`plan-chaining.md`](plan-chaining.md) heading "Stops". The turn still writes the notes file of item 1 below, because the chain records its default answers there.

Whenever the plan has a notes file, record what runs under its `## Authoring Runs`, because a compaction can drop it from your context. Add the section when the file lacks it. Write each line when its event happens:

- `- route {route}`: when you write the notes file, also for the `inline` route of a chain. Replace it each time the route changes, whatever the cause.
- `- workflow {run id}: unknown agents`: right after a launch that the host accepts. When its result arrives, replace `unknown` by 1 plus the result's `agents_started_after_preflight`, or by 1 when the result holds `error`. Remove the line when `error` reads `invalid args`, because no agent ran. A resume keeps its run id, so it updates its own line.
- `- dispatch S{XX}-{YY}`: at each per-session dispatch. A `SendMessage` resume of that agent adds no line.

Then follow the bullet of the route:

- **`workflow`** (the default, and the value when the key is absent): applies on the default path only. On the fallback path, run inline. The order is `keys`, then `{Abbrev}-bodies-plan.md` inline as the `delegated` bullet says, then item 1 of the loop below for the notes file. The workflow replaces item 4's session bodies. Then put every recorded Open Question to the user, write each answer under `## Decisions`, and reset `## Open Questions` to `none`. Then run the Preflight, Launch and Wait steps of the workflow opt-in below, with no opt-in question. The config value is the opt-in, also under Auto Mode. In each case the opt-in's Fallback sentence lists, fall back to the delegated dispatches. After the workflow returns, continue exactly as the opt-in's yes path does.
- **`inline`**: the steps below run as written, and this session writes every body.
- **`delegated`**: applies on the default path only, because the agent writes a bodies file that `plan_build.py build` consumes. On the fallback path, run inline. The order is `keys`, then the agent per session, then `build`. After item 3's `keys`, this session writes `{Abbrev}-bodies-plan.md` inline, with the `MASTER` and sprint documents. The agent writes one bodies file per session, `{Abbrev}-bodies-S{XX}-{YY}.md` in `{bodies_dir}`, for that session's Orchestration, Recovery and task documents. The agent writes each document block as it composes it: the first block goes to that file, and each later block goes to its own `{Abbrev}-bodies-S{XX}-{YY}-part{n}.md`, with `n` from 2. The agent never writes a task file or the Master Plan. This loop replaces item 4's session bodies:
  1. Write `{bodies_dir}/{Abbrev}-PlanNotes.md` from [`templates/plan-notes.md`](../templates/plan-notes.md). Keep it out of `{plans_dir}/{PlanName}/`, because `build` refuses a folder that holds files and no manifest. It holds the measured facts and decisions from Steps 1-2 and the lessons search, every question only the user can answer, one `## Authoring Progress` row per session reading `pending`, and a boundary note that names the first session.
     **Workflow opt-in, before item 2.** The `workflow` mode skips this question and runs the three steps below from its own bullet above. Offer the workflow only when the session's tool list includes `Workflow` and the notes file's `## Open Questions` reads `none`. A name in the deferred-tools list counts as present. The workflow's authors run at the same time and share that file. So first put each question item 1 recorded to the user, write each answer under `## Decisions`, and reset `## Open Questions` to `none`. Then ask the user once with `AskUserQuestion` whether to author the session bodies with the plan-bodies workflow. State in the question that the workflow spawns many agents at once and costs more tokens than the per-session dispatches below, and that the user's yes is the opt-in. Under Auto Mode the default answer is no. Fallback, for both modes: run items 2 and 3 as written when the session's tool list does not include `Workflow`, the tool is listed but disabled, the host refuses the call, or both the name and the `scriptPath` launch fail, and in this mode on a no. On a yes, do these three steps in order.

     - **Preflight, free.** Run `python -B "{plugin_root}/scripts/plan_build.py" keys --spec {spec_path}` as one command, with nothing chained after it. If its output holds a `REFUSED:` line, STOP. Fix the spec and run the command again. Never launch the workflow on a refused spec: the workflow can only return the same refusal, after it has spent agent tokens. Then confirm with one `Glob` that `{bodies_dir}/{Abbrev}-bodies-plan.md` and the notes file exist.
     - **Launch.** Call the `Workflow` tool yourself: `Workflow({ name: "planwise:plan-bodies", args: { ... } })`. `plan-bodies` is a workflow, not a skill. Do not call `Skill` for it, and do not type it as a slash command. Pass `args` as a JSON object, never as a string. Its fields are `planwise_root`, `plan_name`, `abbrev`, `spec_path`, `notes_path`, `timestamp` and `sessions` (an array of `S{XX}-{YY}` ids), plus the optional `bodies_dir`, `plans_dir` and `clusters`. Pass no plugin path: the workflow finds the loaded plugin itself. If the name does not resolve, call the tool with `scriptPath` `{plugin_root}/workflows/plan-bodies.js`.
     - **Wait.** The call returns at once and the workflow runs in the background. Its result arrives as a task-notification. Record the run id under `## Authoring Runs`, then do nothing until it arrives. Do not call `ScheduleWakeup`, do not poll, and do not call `Workflow` again while it runs.

     The workflow checks the spec and the inputs first, then authors and reviews each session's bodies files at the same time. The authors leave the Plan Boundary Note alone, and the workflow never runs `build`. When every session returns with `stage` `preflight`, no author started: fix each cause in `caller_actions`, then launch a new run. Never resume the old run, because a resume replays the cached result.

     Otherwise, after the workflow returns, treat every session in `clean_sessions` as `COMPLETE`. Every session not in `clean_sessions` returns with `status` `BLOCKED` or `PARTIAL`. Handle each one by item 3's `BLOCKED` and `PARTIAL` rules, through item 2's per-session `planwise:plan-author` dispatch. A session whose lint is already clean gets its dispatch too, when an action or an answered question is all that is left: name the change in the prompt, and never edit its bodies files yourself. Route each `caller_actions` entry by item 3's rules for a missing input, a cited heading or symbol that no longer resolves, and a section that needs `## Plan-Specific Sections`. Never put a `caller_actions` entry to the user. Put only the `open_questions` entries to the user, by item 3's `BLOCKED` rule. Read each `issues` entry before the re-dispatch it belongs to. When every session is `COMPLETE` or finished inline, write the Plan Boundary Note yourself. Then continue as the delegated path does when its loop ends: run item 4's whole-plan `lint`, then items 5 and 6, then Step 8b, then Step 8c.

  2. For each session in order, dispatch `planwise:plan-author` once through the Agent tool, in the foreground. Pass `run_in_background: false`, because an omitted flag runs the agent in the background. Never set it to `true`. The prompt passes `plugin_root`, `planwise_root`, the session id in the `S{XX}-{YY}` form, the spec path, the `keys` output or the command `python -B "{plugin_root}/scripts/plan_build.py" keys --spec {spec_path} --session S{XX}-{YY}`, `{bodies_dir}`, the notes path and the plan bodies file, `{bodies_dir}/{Abbrev}-bodies-plan.md`, which the agent reads for context only. The prompt also passes the current timestamp for the notes file's `**Written At:**` line, because the agent has no clock. It states that the agent reads **and writes** the notes file: the agent updates it with `Edit` after each lint run. Read the launch result. A launch acknowledgement is not a return: end the turn and wait for the hand-back, per `references/agent-orchestration-delegated-Part-4-DeliveryLivenessAndRemediation.md` §1.30.2. Dispatch the next session only after item 3 has acted on this session's hand-back.
  3. Act on the agent's status block, using the fields `agents/plan-author.md` defines (`TASK_STATUS`, `OUTPUT_FILES`, `KEYS_MISSING`, `ISSUES`, `NOTES_PATH`, `OPEN_QUESTIONS`). Never ask the agent for another block shape.
     - `BLOCKED`: put each open question from `ISSUES` to the user. Write each answer under the notes file's `## Decisions`, a change of the request also in the requirements copy, and reset `## Open Questions` to `none`. Only then dispatch again for the same session. When `ISSUES` names a missing input instead, restore the input, then dispatch again. When `ISSUES` names a cited heading or symbol that no longer resolves, correct the spec or the Execution Input, then dispatch again. When `ISSUES` names a section that needs `## Plan-Specific Sections`, add `"Plan-Specific Sections"` to that document's `optional_sections` in the spec, run `keys` again, then dispatch again. Do not put any of these three causes to the user as an open question.
       In a chain turn, as [`plan.md`](plan.md) heading "Step 0: Detect Mode" defines it, an open question takes its default or stops the chain by [`plan-chaining.md`](plan-chaining.md) heading "Stops", and never goes to the user.
     - `COMPLETE`: the session's lint shows `keys_missing=0` and `errors=0`, so go to the next session.
     - `PARTIAL`: dispatch again for the same session. The agent resumes from the notes file's `## Authoring Progress` row. If a re-dispatch returns `PARTIAL` and its `KEYS_MISSING` is not lower than the previous dispatch's, finish that session's bodies file inline, set its progress row to `complete`, and go to the next session. Read `KEYS_MISSING: unknown` as not lower.
     - A return with no `TASK_STATUS:` line: The return is the hand-back or the foreground result, never a launch acknowledgement. Treat the dispatch as `PARTIAL`, because the agent stopped at its turn limit before it reported. Its bodies files are on disk, since it writes each block as it composes it. Run `python -B "{plugin_root}/scripts/plan_build.py" lint --spec {spec} --bodies-dir {bodies_dir} --session S{XX}-{YY}` first. When it prints `keys_missing=0 errors=0`, resume the same agent with `SendMessage` to its agent id, and ask only for Step 3 and Step 4. Otherwise resume it with a write-first instruction that names the document blocks still missing, because its context still holds the verified sources. See `references/dispatch-boundary-evidence.md` §4. Dispatch a fresh agent only when `SendMessage` is not listed or the resume also ends with no status block. A name in the deferred-tools list counts as present. Then apply the `PARTIAL` rule above to that dispatch, including its `KEYS_MISSING` fallback. For a return with no block, take `KEYS_MISSING` from the lint line you ran.

  When the loop ends, with every session `COMPLETE` or finished inline, continue exactly as the inline path does: run item 4's whole-plan `lint`, then items 5 and 6, then Step 8b, then Step 8c.

**Default path: one spec Write, `plan_build.py keys`, bodies Writes, `plan_build.py build`.** The index-shape gate in the router's `## Workflow` has already run, so every write below sits behind it. The build steps below start after the Design Document Step; the preflight card's do-not lines cover these steps only. One metadata-only spec and the bodies files produce every file of Steps 3-8. The model writes only the prose bodies, and the script writes every plan file:

1. Run Step 8's lessons search first, so its hits reach the spec's Required Context rows or the bodies. Then run the names sweep, before you write the spec. List every public name the plan introduces: each function, class, module path, CLI flag, config key or constant that a later task, a test or code outside the plan uses. Give each name one Source. Write `requirement: "{quote}"` when the request or the design states the name, with each `|` in the quote escaped as `\|`. Otherwise `Grep` the project for sibling definitions of the same kind, and write `convention: {path}:{line}` when a sibling's pattern fixes the name, as `load_csv` and `load_json` fix `load_xml`. A shared style, such as snake case, fixes no name. Every other name is an `assumption`. Write one row per name under the Master Plan's `## Contract Keys`, with the columns `Key | Kind | Literal | Source | Defining Task | Consuming Tasks`. Consuming Tasks lists the later tasks that use the name, and reads `external` when none does.
2. `Write` ONE spec JSON, outside `{plans_dir}/{PlanName}/`, holding the plan, sprint, session and task metadata bound in Steps 1-2. Its folder is `{bodies_dir}`. That folder is durable and committed, because every plan file rebuilds from it. It holds the spec, the bodies files, the build manifest and the notes file. It stays outside the plan folder, because `build` refuses a folder that holds files and no manifest. Each time the spec gains task outputs, run item 4 of the Requirements Capture Step, also in a chain turn. The spec names no heading, because the templates carry every heading. Its core fields are defined once, in the module docstring of `scaffold_plan.py` (section "Spec format"). The keys `meta`, `omit_sections`, `omit_code_sections`, `output_k` and `working_k` are defined once, in the module docstring of `plan_build.py` (section "Build spec format"). A plan-level `meta` is a JSON boolean. A task with a step that only the main session can run takes `runs_in`, written `main session, because step {n} {cause}` (`references/session-plan-requirements.md` § Execution Strategy (Set by Planner)). Write it before you choose the session's mode, and write step `{n}` of that task's Execution Steps so it names the agent, the Skill or backticked slash command, or the user.

   Write each Required Context row as a typed row. `kind` `"path"` (the default) takes `priority`, `path`, `kib`, `tokens_k` and `purpose`. `kind` `"span"` takes the same fields plus `span` (for example `"lines 1-80"`). `kind` `"command"` takes `priority`, `command`, `lines`, `bytes`, `kib`, `tokens_k` and `purpose`, and no `path`. Write a command-corpus row or a span row in its typed form in the spec. Never hand-fill one into the rendered table afterwards. The renderer writes a resolution record line beneath the table for each span or command row.
3. Run `python -B "{plugin_root}/scripts/plan_build.py" keys --spec {spec} --config "{planwise_root}/config.yaml"`. It prints each document's markers and headings, which are the keys the bodies must cover. Exit 2 prints `LINT:` or `REFUSED:` lines, quoting the row or key: fix the spec and re-run. A prose `path`, an unknown key and a malformed typed row are lint errors. When `mcp__planwise__build_plan` is in the session's tool list, call it instead with `action` `keys`, `spec` (the spec object) and `out` (`{plans_dir}/{PlanName}`). A name in the deferred-tools list counts as present. The tool returns text. Its first line reads `exitCode: N`, the report follows, and stderr follows a `--- stderr ---` line. The tool writes the spec and the bodies files to the `{bodies_dir}` of the Requirements Capture Step, and `build` writes the manifest there too, so the tool and the Bash form share one manifest. A plan the tool built before that folder rule keeps its spec, bodies and manifest in `{plans_dir}`, so move those files into `{bodies_dir}` before its first rebuild.
4. `Write` `{bodies_dir}/{Abbrev}-bodies-plan.md` and one `{bodies_dir}/{Abbrev}-bodies-S{XX}-{YY}.md` per session, from the `keys` output. The plan file holds the `MASTER` and sprint documents. Each session file holds that session's Orchestration, Recovery and task documents. A task that defines a `## Contract Keys` name states its Literal and its Source in the Execution Step that creates it. The directives are defined once, in the module docstring of `plan_build.py` (section "Bodies format"). A body must not repeat a marker a spec key fills, because that is a lint error. Then run `python -B "{plugin_root}/scripts/plan_build.py" lint --spec {spec} --bodies-dir {bodies_dir} --config "{planwise_root}/config.yaml"`, with no `--session`. Lint exits 1 on a missing key and 2 on an error. Repair the bodies until `lint` exits 0, which means every summary line shows 0 missing and 0 errors. Run `build` only after that. When `mcp__planwise__build_plan` is listed, call it for `lint` with `action` `lint`, `spec`, `out` and `bodies` (an object of file name to text), and read the `exitCode: N` line of its result. This handler owns the `plan missing=` line, because that line covers the `MASTER` and sprint documents and `plan-author` writes session bodies only. When Step 2 bound a source path, the `MASTER` body for the `## References` section holds the line `- [Design Document]({Abbrev}-Design-Document.md) - the approved design`.
5. Run `python -B "{plugin_root}/scripts/plan_build.py" build --spec {spec} --bodies-dir {bodies_dir} --out {plans_dir}/{PlanName} --config "{planwise_root}/config.yaml"`. For a Meta plan, `--out` still names the parent folder: `build` appends `Meta-{Abbrev}/`, and an `--out` already ending in that folder exits 2. A folder that holds files and no manifest refuses too, so do not pre-create the Step 3 tree. When `mcp__planwise__build_plan` is listed, call it for `build` with `action` `build`, `spec`, `out` and `bodies`, and add `force` `true` only to re-run after `CHANGED:` lines. Read the report after the `exitCode: N` line. `build` writes the Master Plan, every Sprint Plan, every Orchestration and Recovery pair, every task file with its Task Files table row, and every `Outputs/.gitkeep`. It writes `{Abbrev}-build-manifest.json` beside the spec, or `{Abbrev}-META-build-manifest.json` for a Meta plan. It then runs its eight gates and prints the report. After the first build that writes the manifest, write the design copy as the Design Document Step says.
6. Act on the report by editing the bodies or the spec, then run `build` again. The script writes metadata and derived tables only, and every body stays model-written. A build with `fill_remaining` above 0, or with a `gate=dependencies` finding, writes `**Status:** PLANNING` in the Master Plan. A rebuild at `fill_remaining=0` with no such finding writes `**Status:** READY_TO_EXECUTE` again. The plan is built at `fill_remaining=0` with `exit=0`. It is also built at `fill_remaining=0` with `exit=1` when `gate=scan` is the only finding, no `SURVIVING:` line printed, and each remaining file is recorded as Step 8c and Part 3's Validation Checklist require. A `gate=scan` line reading `exit=2` or `exit=3` is a refusal, so that plan is not built. A `gate=scan` detail that names an over-ceiling task is never recorded: the task lacks its 1M flag, so that plan is not built. Add `1M (cost)` to the task's `**Token Budget:**` exception field, or split the task, then run `build` again. Read these report lines:
   - `fill_remaining=<n>`: `n` markers have no body, so add each body.
   - `SURVIVING: <path>: <names>`: `build` reads this line from the skeleton before the bodies go in, so no body clears it. Each name is a template placeholder with no value. Correct the spec value that feeds it, then rebuild. If the spec cannot supply the value, take the per-template fallback.
   - `gate=headings`: `stray=` counts an H2 outside the template set. Move each one under the catch-all as an H3.
   - `gate=deviations`: `A=`, `B=` and `C=` count the template deviations, and the detail lines name them. Repair each one.
   - `gate=aliases`: each detail names a gate path whose first segment is an alias no shell expands. Write the path from the working directory, then rebuild. A shell gate may instead declare `NAME=<path>` in a bash fence of the task file and write `$NAME`. A native `Grep` or `Glob` call expands nothing. For a folder that a task of the plan creates, write `./NAME/...`.
   - `gate=pre-edit`: an `ERROR` line names a `pre-edit:`, `invariant:`, `baseline:` or Before `expect:` value that a run on the live tree contradicts. Write the measured value in the bodies, then rebuild. Re-derive any expectation built on it, or narrow the pattern to what the task adds. Keep a `WARNING` value that carries a producer's edits.
   - `gate=dependencies`: an `ERROR` line names a task that reads a file an earlier task writes, or that a register row pairs with that task, and whose Depends On lacks the producer's entry. Add the entry the line names to the task's `depends_on` in the spec, or replace the wrong-form one it quotes, then rebuild. Warnings are only counted, in `warning=<n>`, and no line lists them.
   - `crashed=1` on a gate line: that gate raised and did not run. Clear the cause its `the gate raised` line names, then rebuild. Report the line to the user when you cannot.
   - `gate=estimates` and `gate=scan`: Step 8c reads these two lines.
   - `gate=index`: this gate is Step 8d's generator run, so skip Step 8d when it reads `ok`. A `finding` includes a written index with no row for the built plan's folder. Route a `finding` by Step 8d's causes.
   - `delta task=<SXX-YY-ZZ> spec=<n> measured=<n>`: this line is information and never a failure. A pair that differs is the signal to read.
   - `STALE: <path>`: the spec no longer renders this file, and a rebuild never deletes it. Remove the file when the spec dropped it on purpose.

   Exit 1 built the tree with a marker left, a placeholder surviving or a gate finding, so route each cause by its report line. Exit 2 wrote nothing. Its `LINT:` lines name a spec or bodies error. Its `CHANGED:` lines name a built file that differs from the manifest: move that edit into the bodies or the spec, then re-run with `--force`. Exit 3 means a write failed, and the `FAILED:` line gives the reason: clear the cause and re-run.

Fallback: the Bash form of plan_build.py when mcp__planwise__build_plan is not listed or refuses the call. Run the `python -B "{plugin_root}/scripts/plan_build.py"` commands of items 3-5 exactly as written there.

**Fallback: the per-template steps.** When `plan_build.py` or `scaffold_plan.py` is absent, when `keys`, `lint` or `build` still exits 2 after the repairs in items 3-6, or when a `SURVIVING:` line stays because the spec cannot supply its value, generate the files with the table below and Step 8's task-file steps, after item 1's lessons search and names sweep. An exit 2 wrote nothing, and a `SURVIVING:` build left a tree, so write each fallback file over any copy an earlier build left. After the files are written, run `python -B "{plugin_root}/scripts/scaffold_plan.py" writeback --dir {plans_dir}/{PlanName}` to write each Sprint Plan's Deliverables total and Contract Keys rows.

Use templates from `{plugin_root}/templates/`:

| Step | Template | Output File | Cardinality |
|------|----------|-------------|-------------|
| 4 | [master-plan.md](../templates/master-plan.md) | `{Abbrev}-Master-Plan.md` | Once — Sprint Overview lists **all** `{sprint_count}` sprints; **Total Sessions** equals `sum({session_count[XX]})` |
| 5 | [sprint-plan.md](../templates/sprint-plan.md) | `{Abbrev}-S{XX}-Sprint-Plan.md` | **Once per sprint** (`{XX}` = `01` … `{sprint_count}`) — its Sessions table lists all `{session_count[XX]}` sessions |
| 6 | [orchestration.md](../templates/orchestration.md) | `{Abbrev}-S{XX}-{YY}-Orchestration.md` | **Once per SESSION** (`{YY}` = `01` … `{session_count[XX]}`, for every sprint) |
| 7 | [recovery.md](../templates/recovery.md) | `{Abbrev}-S{XX}-{YY}-Recovery.md` | **Once per SESSION** |
| 4-7 | [plan-notes.md](../templates/plan-notes.md) | `{Abbrev}-PlanNotes.md` | **Once per plan**, only when the size gate's route is `workflow` or `delegated`, or in a plan chain, written after `keys` ([Plan Authoring Mode](#plan-authoring-mode--contextplan_authoring-workflow-by-default)) |

Step 5 repeats for every sprint; Steps 6-7 repeat for every session of every sprint. Their cardinality is **not** the sprint count — a 3-sprint plan whose second sprint has 3 sessions produces 3 Sprint Plans and **5** Orchestration/Recovery pairs.

**A section no template heading covers goes under `## Plan-Specific Sections`, as an `###` H3.** Never add it as a new H2. The catch-all is the last H2 of every plan template, and the render omits it unless the document's `optional_sections` list in the spec names `"Plan-Specific Sections"`. When the need appears after the build, name it in that list and rebuild. On the fallback path, add the heading from the template by hand. For each new H3 heading text, draft one `idea` through `mcp__planwise__draft_feedback`, as [`references/feedback-drafting.md`](../references/feedback-drafting.md) § Triggers describes. With `feedback.drafts` set to `off`, write no draft.

**A session that stops for the user's answer keeps `"User-Action Gate"` in its Orchestration and Recovery `optional_sections`.** This holds for any plan, not only a Discovery plan. The render drops the heading when the list omits it, so a gate that is not named in the list never reaches the files. The gate is never an H3 under Plan-Specific Sections. The Orchestration table lists one row per gate with the task it blocks, or `session end` for a gate that holds the closeout, the commit and the push, and the Recovery table tracks each gate by the same id.

**A task that adds or widens a branch that can delete, overwrite, migrate, prune or sweep user data or user customizations gets a planned review layer.** Add the three tasks of `references/destructive-change-requirements.md` §10.13 (REVIEW-D, fix round, re-review) to the spec, or to the session's task list on the fallback path, with their Depends On edges and estimates. They go in that task's session, or in the session that owns the first live execution, and that session keeps `"User-Action Gate"` in its Orchestration and Recovery `optional_sections`. REVIEW-D and the re-review each take `runs_in`, because only the main session can run them.

**A sprint whose task must reproduce a reference value keeps `"Positive-Control Ledger"` in its Sprint Plan `optional_sections`. A session with a plan-time finding that the orchestrator must act on before dispatch keeps `"Scaffold Findings"` in its Orchestration `optional_sections`. A plan that introduces a public name, or whose task defines a name that a task of another sprint searches for, keeps `"Contract Keys"` in the plan-level `optional_sections` and in those of each Sprint Plan the row involves. A plan whose requirements arrive as a numbered list keeps "Requirement Traceability" in the plan-level `optional_sections`, and writes one row per command, flag or module that the requirement's own text names.** The render drops each heading that the list omits. None of these four sections is an H3 under Plan-Specific Sections.

On the default path, `build` has run this check as `gate=headings`. After the fallback writes, run `python -B "{plugin_root}/scripts/scaffold_plan.py" check-headings {plans_dir}/{PlanName}`. Exit 1 lists each stray H2. Move each one under the catch-all as an H3 before Step 9.

Then run `python -B "{plugin_root}/scripts/scaffold_plan.py" check-scope-line {plans_dir}/{PlanName}`. The command counts the `Execute ONLY` clause in every DELEGATED Orchestration. Each file must hold it exactly once. Exit 1 lists each file with a count of 0 or 2. On the default path, restore the template's HARD CONSTRAINTS sentence in the bodies file and rebuild. On the fallback path, restore it in each listed file with a whole-file `Write`. Run the check again before Step 9.

Go on with [Step 8](plan-Part-4-TaskFilesAndEstimates.md#step-8-generate-task-files) in Part 4.
