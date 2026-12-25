---
description: Plan chain of /planwise plan — the shared definitions, the disposition of each stop, the chain script's interface, the chain state file, the marker line, the stage machine, the stop literals and the launch guards
consult-when: A `/planwise plan` call runs as a plan chain — read the chain state or the marker, call `plan_chain.py`, pick the next stage, record a stop, or start an unattended chain
---

# Plan Chain

**Purpose:** Hold what the plan handler, the review handler and the hooks module share during a plan chain. A plan chain carries one `/planwise plan` call from the design through the authoring sprints, an optional review and one fix pass, into the auto run of [auto-run.md](auto-run.md). The script `scripts/plan_chain.py` writes the chain state, and the hooks module compacts and starts each next turn.

A plan without the chain does not change. Read this file on demand, when a `/planwise plan` call runs as a chain.

---

## Definitions

- **Plan chain:** one `/planwise plan` call that continues, turn after turn, from the design to the start of the auto run. The config key `context.plan_auto_run` turns it on. No command-line flag does.
- **Chain id:** the stem of the chain state file, `YYYYMMDD-HHMMSS`. Every script call names the chain with `--run <chain id>`.
- **Stage:** the work of the next turn. The stages are `design`, `author`, `review`, `fix`, `close`, `done` and `stopped`. `done` ends the chain. `stopped` ends it until `--resume` moves it back to the stage it stopped from.
- **Boundary:** the end of one stage. A boundary call records it, writes the next gate and prints the next marker.
- **Gate:** the compaction rule of the next turn. A gate of kind `tokens` compacts when the session's token count is at or above its limit. A gate of kind `always` compacts every time.
- **Hand-off:** the boundary that starts the auto run. The script runs `auto_run.py --init` for the chain's Master Plan and prints the auto-run marker as its own last line.
- **Unattended chain:** a chain with mode `unattended`, started with no person present. An attended chain runs in a terminal with a person present.
- **Unattended plan chain:** Auto Mode plus stage chaining. Every convenience default of [auto-mode-policy.md](auto-mode-policy.md) applies, including its plan-chain rows in the Inference Defaults table. A critical question stops the chain.
- **Stop literal:** the reason word a stop records. The four literals are `build-failed`, `critical-question`, `review-needs-user` and `other`.

---

## Dispositions

Each event of an unattended chain has one disposition.

| Event | Disposition |
|---|---|
| Build exit 2 or 3, or gate findings left after 3 repair rounds | Stop with `build-failed` |
| A last-sprint boundary check fails | The script stops the chain with `build-failed` |
| `build_plan` refuses for want of an allow rule | Run the build through its Bash form |
| Open question with a documented default | Take the default, and record it under `## Decisions` in PlanNotes |
| Open question on scope, architecture or an invariant | Stop with `critical-question` |
| Session BLOCKED or PARTIAL after one re-dispatch | Stop with `other`, and name the cause in `--detail` |
| Review finding that needs a user decision | Record the verdict `needs-user`. The script stops the chain with `review-needs-user` |
| `auto_run.py --init` refuses the hand-off | The script stops the chain with `other`, and records the child's message in `stop.detail` |

---

## Script Interface

Call the script as `python -B {plugin_root}/scripts/plan_chain.py [--config PATH] <one action> [flags]`. Each call prints short lines, then one final single-line JSON object. The JSON line of a chain carries `run`, `seq`, `stage`, `state` and `resume`.

| Action | Flags | Job | Exit codes |
|---|---|---|---|
| `--init` | `--input <prompt\|design-file\|design-text>`, `--mode <attended\|unattended>`, and `--plan-name <name>` with `--abbrev <ABBREV>`, the two values `plan_build.py register` takes | Create the chain, record the input class, the mode, the plan name, the abbreviation, the two chain keys and the first gate, and print the marker with stage `design`. With `--mode unattended` and `context.plan_authoring` at `workflow`, also warn when no settings file allows the plan-bodies workflow, or when one denies it or asks for it | 0; 1 on a missing `--input` or `--mode`, on `--plan-name` without `--abbrev` or the reverse, on a name or abbreviation that `register` refuses (the same `REFUSED:` line, with the `plan_names` caps of the loaded config), on a plan folder that holds files or a build manifest that exists, or on a failed write. Both name flags absent records null for both |
| `--boundary` | `--run`, `--stage`, and the stage's own flags below | Record the end of the chain's current stage, write the next gate and print the next marker. `--stage` must equal the chain's stage | 0; 1 on a usage error or a stop; 2 |
| `--stop` | `--run`, `--reason <literal>`, `--detail <one line>` | Record a stop and the stage it stopped from, set stage `stopped` and print the marker | 0; 1 on a chain that has already ended; 2 |
| `--resume` | `--run` | Move a stopped chain back to the stage in `stop.from`, write that stage's gate, clear `stop` and print the marker | 0; 1 on a chain that is not at stage `stopped`, a `done` chain included; 2 |
| `--status` | `--run`, or none to list every chain | Print one chain, or every chain, in plain lines. With `--run` it also prints one `registration:` line. `done` needs the Master Plan, the Design Document and the build manifest of the recorded plan name and abbreviation, and no Design Document chain line that names another chain. `--init` refused an existing folder or manifest, so these files were written after the chain claimed the name. It prints the project-relative `plan` and `design` paths, ready for `--boundary --stage design`. `not run` means none of the three exists, `incomplete` names what is missing, `foreign` names the other chain, and `unknown` means the state records no name. Never prints a marker and writes nothing | 0; 2 |

`--run` takes the chain id or a path to the state file. In a git linked worktree, a chain id that the worktree does not hold leads to the state file in the main checkout, and `--status` without `--run` lists the chains of both. The path form needs no readable config for `--stop` and for `--boundary --stage review --verdict needs-user`, so the chain stops even when `config.yaml` is missing or malformed. The state file path is the `state=` value of the marker. Any other call whose config cannot load prints one error line and exits 1. A relative `--plan` or `--design` path is read from the project root, never from the working directory.

The stage flags of `--boundary`:

| `--stage` | Flags | Next stage |
|---|---|---|
| `design` | `--plan <Master Plan>`, `--design <Design Document>`, both required and both existing files. With a recorded name, both must be that plan's files: `<abbrev>-Master-Plan.md` and `<abbrev>-Design-Document.md` in the plan folder | `author` |
| `author` | `--sprint <n>` (at least 1). `--last-sprint` with `--lint-exit <code>` on the plan's last sprint | `author`; after the last sprint `close`, `review` or the hand-off |
| `review` | `--verdict <clean\|findings\|needs-user>`, and `--detail` for `needs-user` | `fix` on `findings`; the hand-off on `clean`; a stop on `needs-user` |
| `fix` | none | the hand-off |
| `close` | none | `done`, with no marker |

`--prompts-denied` passes through to `auto_run.py --init` on a boundary that hands off. Any other boundary ignores it. The chain never infers the flag from its mode.

Exit 2 means the state file is missing, cannot be read, is not valid JSON, has the wrong `schema_version`, lacks a required key, or holds an unknown stage, mode or input class. The script writes nothing on exit 2. A usage error exits 1 and writes nothing. A refused write, or an unreadable file other than the state file, also exits 1 with an `error` line. A refused save leaves the state file's bytes as they were.

---

## State File

`scripts/plan_chain.py` is the only writer of `{plans_dir}/Plan-Chains/<chain id>.json`. The folder holds `.json` files only, so no reader of plan files reads it. The chain id is claimed by an exclusive create. The script writes a temporary file beside it and then replaces the file. No handler and no hooks module writes the file.

| Key | Shape |
|---|---|
| `schema_version` | 1 |
| `run_id`, `created` | strings |
| `seq` | an integer equal to the length of `history` |
| `stage` | one of the seven stages |
| `mode` | `attended` or `unattended` |
| `chain` | `run` (the value of `context.plan_auto_run`) and `review` (the opposite of `context.skip_review`), both booleans |
| `input` | `prompt`, `design-file` or `design-text` |
| `plan_name`, `abbrev` | the plan name and the abbreviation `--init` recorded, or null when `--init` had none. A state file without the two keys still loads |
| `session` | the id of the session that ran `--init`, or null when the host gave none. A state file without the key still loads |
| `plan`, `design` | project-relative paths of the Master Plan and the Design Document, null until the design boundary |
| `gate` | `kind` (`tokens` or `always`) and `limit` (the token limit, or null for `always`), or null once the chain ends |
| `sprints` by sprint number | `at`, `last`, `lint_exit`, written only once the sprint's boundary succeeds |
| `review` | null, or `verdict`, `at`, `fix` (null, or `at` once the fix boundary runs) |
| `handoff` | null, or `run`, `state`, `marker` and `at` of the auto run |
| `stop` | null, or `reason`, `detail`, `action` (`boundary` or `stop`), `from` (the stage the stop ended) and `at` |
| `history` | rows of `at`, `event`, `detail`, one row per writing action |

Every key is required with its type. The hooks module reads the `gate` record and the marker. It reads no config file.

---

## Marker Line

Only the script prints the marker. It is the last text line before the JSON line of `--init`, `--boundary`, `--stop` and `--resume`:

```
PLANWISE PLAN CHAIN: run=<chain id> seq=<n> stage=<stage> state=<absolute path>
```

- `seq` is the length of `history` after this call's rows.
- `state` is the absolute path of the state file, with forward slashes. The path stays readable after the session enters a worktree.
- The stage names the next turn's work. A chain marker never carries stage `done`. A hand-off prints the auto-run marker of [auto-run.md](auto-run.md), heading "Marker Line", as its last line. The close boundary prints no marker.
- `--status` never prints a marker line, and a usage error prints none.

The hooks module reads the marker from the last line of the turn's final message, not from the tool output. Stage `design`, `author`, `review`, `fix` or `close` schedules the next turn. Stage `stopped` ends the chain.

> [!constraint] The marker is the last line of the final message
> WRONG — a paraphrased marker, or any text after it:
> ```
> The design is registered, and the chain is now at stage `author`.
> ```
> CORRECT — the script's marker line, copied verbatim, last:
> ```
> PLANWISE PLAN CHAIN: run=20261223-140116 seq=2 stage=author state=C:/proj/planwise/Plans/Plan-Chains/20261223-140116.json
> ```

Never compose the marker, and never quote an older one.

**When the marker is missing.** The hooks module then reads the chain's state file. When the file moved on in that turn and no background work runs, the module starts the next stage from it. This covers a turn that the module started, the start turn of a new chain, and a background resume. A start turn goes on only with a chain whose `session` is this session. It is a safety net, not a second way to end a turn.

---

## Stage Machine

`--init` writes stage `design` with a gate of kind `tokens`. Each boundary then moves the chain as this table shows.

| Boundary | Condition | Next stage | Gate |
|---|---|---|---|
| `design` | always | `author` | `tokens` |
| `author` | not the last sprint | `author` | `tokens` |
| `author`, last sprint | a check fails | `stopped` (`build-failed`) | none |
| `author`, last sprint | `chain.run` is false | `close` | `always` |
| `author`, last sprint | `chain.run` and `chain.review` are true | `review` | `always` |
| `author`, last sprint | `chain.run` is true and `chain.review` is false | the hand-off | none |
| `review` | verdict `findings` | `fix` | `always` |
| `review` | verdict `clean` | the hand-off | none |
| `review` | verdict `needs-user` | `stopped` (`review-needs-user`) | none |
| `fix` | always | the hand-off | none |
| `close` | always | `done`, no marker | none |

The last-sprint boundary checks four facts, and each failure joins the stop detail:

- the build manifest `{plans_dir}/Plan-Build/<plan folder>/<Abbrev>-build-manifest.json` exists;
- the Master Plan's `**Status:**` is `READY_TO_EXECUTE`;
- the plan's first open session resolves to a next-session command;
- `--lint-exit` is 0.

A hand-off that succeeds sets stage `done` and records `handoff`. A hand-off that fails stops the chain with `other`. A hand-off that succeeds while the chain file cannot be written exits 1. The auto run exists, and its marker is still the last line.

A sprint record is written only after its boundary's checks pass and any hand-off succeeds, so a stopped last-sprint boundary leaves that sprint unrecorded and the resumed Author Turn runs it again.

`--resume` moves a `stopped` chain back to the stage recorded in `stop.from`, with that stage's gate: `tokens` for `design` and `author`, `always` for `review`, `fix` and `close`. It refuses every other stage, `done` included.

The re-entry command of a turn is `/planwise plan --auto-resume <chain id>`. At stage `review` the script's form is `/planwise review --chain <chain id>`, and the script prints it in the JSON line as `resume`. The hooks module passes the state file path instead, as `/planwise review --chain <state file path>`, with the chain id as the fallback for a path that holds whitespace or a quote. The review turn passes either form to `--run`. With a bare id and no readable config, the review turn prints the script's error line and ends.

---

## Stop Conditions

Each stop prints `Plan chain <chain id> stopped: <literal>: <detail>`, then the marker with stage `stopped`. The JSON line carries `stop` and `resume`. A stopped chain takes no further boundary until `--resume` moves it back to the stage in `stop.from`.

| Literal | Trigger | Recorded by | The session prints | Resume command |
|---|---|---|---|---|
| `build-failed` | a build exit 2 or 3, gate findings after 3 repair rounds, or a failed last-sprint check | `--stop --reason build-failed`, exit 0; or the last-sprint `--boundary`, exit 1 | the stop line, each failed check in the detail, the marker | `/planwise plan --auto-resume <chain id>` |
| `critical-question` | an open question on scope, architecture or an invariant | `--stop --reason critical-question`, exit 0 | the stop line with the question, the marker | `/planwise plan --auto-resume <chain id>` |
| `review-needs-user` | a review finding that needs a user decision | `--boundary --stage review --verdict needs-user`, exit 1 | the stop line with the finding, the marker | `/planwise plan --auto-resume <chain id>` |
| `other` | a session BLOCKED or PARTIAL after one re-dispatch, or a refused hand-off | `--stop --reason other --detail <cause>`, exit 0; or the hand-off `--boundary`, exit 1 | the stop line with the cause or the child's message, the marker | `/planwise plan --auto-resume <chain id>` |

The resume command is the plan form at every stop, because a stopped chain is never at stage `review`. Its re-entry runs `--resume`, which prints the marker of the stage the chain stopped from. A chain stopped at stage `review` then resumes there. `--stop` on a chain that has already ended refuses with exit 1 and writes nothing.

---

## Guards in a Chain Turn

Start an unattended chain with this launch line:

```
claude --bg --permission-mode auto --model <launch_model> --effort <launch_effort> --settings <settings file> "/planwise plan <input>"
```

- **`<input>`** is `@<design file>` for a design file, or the prompt text for a bare prompt.
- **The settings file** holds no `permissions.denyInsteadOfPrompting` key, except where the built-in guard loads. With that key on, the host offers no plan-mode tools, and the design turn of a bare prompt uses them.
- **The built-in guard.** Where Claude Code loads its guard `cc-plugin-sec-default`, put the key in the settings file. The guard loads with managed settings, or under a Team or Enterprise login. The host then skips the hook that answers the prompts, and without the key a prompt waits for a person. With the key on, the chain designs a bare prompt without plan mode. [auto-run.md](auto-run.md) gives the measurement under the heading "Guards in an Auto-Run Turn".
- **The workflow rule.** `--init` warns when `permissions.allow` of the user, project and local settings holds neither `Workflow(planwise:plan-bodies)` nor a rule that allows every workflow. With the launch line above, auto mode decides the launch, so the rule is not needed. In default mode, where the built-in guard loads, the launch needs the rule. `--init` also names a deny or an ask rule that blocks the workflow. The warning stops nothing.
- **Config keys.** `context.plan_auto_run` is `true`. `context.skip_review` is `true` or `false`. `<launch_model>` and `<launch_effort>` come from `context.launch_model` and `context.launch_effort`.
- **Attended start.** Type `/planwise plan <input>` in a terminal, with the same keys.

An unattended chain turn never waits on a person, unless the built-in guard loads and the deny key is not set:

- **A question.** A convenience question takes its default from the Inference Defaults table of [auto-mode-policy.md](auto-mode-policy.md). A critical question stops the chain with `critical-question` through `--stop`. The hooks module refuses a question the model still asks, from the launch prompt of a background session on.
- **A permission prompt.** Auto mode approves the work. The hooks module answers each prompt that still opens, including the plan-mode exit dialog. A `build_plan` refusal takes the build's Bash form. Where the built-in guard loads, only the deny key answers one. A message you type in a chain turn hands its plan dialogs back to you. A message you send by Remote Control does so only in an attended chain.
- **The hand-off.** `auto_run.py --init` warns that the user settings file does not set the deny key. With no key in the chain's settings file, the session offers plan-mode tools, so the chain passes no `--prompts-denied`. The warning stops nothing. Where the built-in guard loads, a prompt of that auto run waits, so set the key before you launch the chain. The auto run in the same session keeps it.
- **A worktree.** Under `claude --bg` the session works in a git worktree. The marker's absolute `state=` path stays readable there.

The auto run's own guards then apply, as [auto-run.md](auto-run.md) states under the heading "Guards in an Auto-Run Turn".
