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
- **Unattended plan chain:** Auto Mode plus stage chaining. Every convenience default of [auto-mode-policy.md](auto-mode-policy.md) applies, including its plan-chain rows in the Inference Defaults table. Every other question is settled or parked while `context.auto_run_decisions` reads `recommend`. While the key reads `stop`, each such question stops the chain.
- **Stop literal:** the reason word a stop records. The five literals are `build-failed`, `critical-question`, `review-needs-user`, `parked-gates` and `other`.
- **Assumed decision** and **parked gate:** a question that the chain settled by its recommendation, and a question that only the user can settle, as [auto-run.md](auto-run.md) heading "Definitions" defines both.

---

## Dispositions

Each event of an unattended chain has one disposition.

| Event | Disposition |
|---|---|
| Build exit 2 or 3, or gate findings left after 3 repair rounds | Stop with `build-failed` |
| A last-sprint boundary check fails | The script stops the chain with `build-failed` |
| `build_plan` refuses for want of an allow rule | Run the build through its Bash form |
| Open question with a documented default | Take the default, and record it under `## Decisions` in PlanNotes |
| Any other open question | Settle it or park it, by [auto-mode-policy.md](auto-mode-policy.md) heading "Real User Gates". While `context.auto_run_decisions` reads `stop`, stop with `critical-question` |
| A refused tool call with no other route, which the current stage needs | Stop with `other`, and name the call and the allow rule that it needs in `--detail`. Before `--init` no chain exists, so only end the turn |
| A refused tool call with no other route, which only a task of the plan needs | Park it with that task. While `context.auto_run_decisions` reads `stop`, stop with `other` |
| A parked gate leaves nothing of the current stage to do, or holds each open session of the built plan | Stop with `parked-gates`. At the hand-off the script records it |
| The ledger script refuses a record a second time or for no fault of the record, or the decision ledger cannot be read | Stop with `other`, and name the message in `--detail` |
| Session BLOCKED or PARTIAL after one re-dispatch, for a cause other than a question | Stop with `other`, and name the cause in `--detail` |
| Review finding that needs a decision | Settle it for the fix pass, or park it and pass its id with `--parked`. While the key reads `stop`, record the verdict `needs-user`. The script stops the chain with `review-needs-user` |
| `auto_run.py --init` refuses the hand-off for another cause | The script stops the chain with `other`, and records the child's message in `stop.detail` |

---

## Script Interface

Call the script as `python -B {plugin_root}/scripts/plan_chain.py [--config PATH] <one action> [flags]`. Each call prints short lines, then one final single-line JSON object. The JSON line of a chain carries `run`, `seq`, `stage`, `state` and `resume`.

| Action | Flags | Job | Exit codes |
|---|---|---|---|
| `--init` | `--input <prompt\|design-file\|design-text>`, `--mode <attended\|unattended>`, and `--plan-name <name>` with `--abbrev <ABBREV>`, the two values `plan_build.py register` takes | Create the chain, record the input class, the mode, the plan name, the abbreviation, the two chain keys and the first gate, and print the `Decisions:` line and the marker with stage `design`. With `--mode unattended` and `context.plan_authoring` at `workflow`, also warn when no settings file allows the plan-bodies workflow, or when one denies it or asks for it | 0; 1 on a missing `--input` or `--mode`, on `--plan-name` without `--abbrev` or the reverse, on a name or abbreviation that `register` refuses (the same `REFUSED:` line, with the `plan_names` caps of the loaded config), on a plan folder that holds files or a build manifest that exists, or on a failed write. Both name flags absent records null for both |
| `--boundary` | `--run`, `--stage`, and the stage's own flags below | Record the end of the chain's current stage, write the next gate and print the next marker. `--stage` must equal the chain's stage | 0; 1 on a usage error, a stop, a wrong `--parked` id, another `--plan-name` than the recorded one, or one of the refusals `gate-names-no-task`, `gate-not-in-ledger` and `work-in-other-checkout`; 2 |
| `--stop` | `--run`, `--reason <literal>`, `--detail <one line>`, `--parked <D ids>`, which `parked-gates` needs and no other reason takes, and `--plan-name <name>` for a chain that records no plan name | Record a stop and the stage it stopped from, set stage `stopped` and print the marker | 0; 1 on a chain that has already ended, on a wrong `--parked` id, or on another `--plan-name` than the recorded one; 2 |
| `--resume` | `--run`, and `--here`, which makes this checkout the one that holds the work | Move a stopped chain back to the stage in `stop.from`, write that stage's gate, clear `stop` and print the marker | 0; 1 on a chain that is not at stage `stopped`, a `done` chain included, on a chain that stopped on `parked-gates` while each gate in `stop.gates` is still open, on one of the refusals `gate-not-in-ledger` and `work-in-other-checkout`, or on `--here` in a checkout that lacks the recorded Master Plan or whose copy of the state file or of the decision ledger contradicts the other one, so that neither history is the start of the other; 2 |
| `--status` | `--run`, or none to list every chain | Print one chain, or every chain, in plain lines. With `--run` it also prints one `registration:` line. `done` needs the Master Plan, the Design Document and the build manifest of the recorded plan name and abbreviation, and no Design Document chain line that names another chain. `--init` refused an existing folder or manifest, so these files were written after the chain claimed the name. It prints the project-relative `plan` and `design` paths, ready for `--boundary --stage design`. `not run` means none of the three exists, `incomplete` names what is missing, `foreign` names the other chain, and `unknown` means the state records no name. With `--run` it always prints the line `Checkout: <path>`, with the JSON key `checkout`. It then prints `Decisions: recommend` or `Decisions: stop`, the ledger lines and one block for each new answer, with the JSON keys `decisions` and `answers`. Never prints a marker and writes nothing | 0; 2, also on a ledger that cannot be read |

`--run` takes the chain id or a path to the state file. In a git linked worktree, a chain id that the worktree does not hold leads to the state file in the main checkout, and `--status` without `--run` lists the chains of both. The path form needs no readable config for `--stop` with a reason other than `parked-gates`, and for `--boundary --stage review --verdict needs-user`, so the chain stops even when `config.yaml` is missing or malformed. The state file path is the `state=` value of the marker. Any other call whose config cannot load prints one error line and exits 1. A relative `--plan` or `--design` path is read from the project root, never from the working directory.

The stage flags of `--boundary`:

| `--stage` | Flags | Next stage |
|---|---|---|
| `design` | `--plan <Master Plan>`, `--design <Design Document>`, both required and both existing files. With a recorded name, both must be that plan's files: `<abbrev>-Master-Plan.md` and `<abbrev>-Design-Document.md` in the plan folder. `--plan-name <name>`, for a chain that records no plan name, must be the name of that folder | `author` |
| `author` | `--sprint <n>` (at least 1). `--last-sprint` with `--lint-exit <code>` on the plan's last sprint | `author`; after the last sprint `close`, `review` or the hand-off |
| `review` | `--verdict <clean\|findings\|needs-user>`, `--detail` for `needs-user`, and `--parked <D ids>` for `clean` and `findings` | `fix` on `findings`; the hand-off on `clean`; a stop on `needs-user` |
| `fix` | none | the hand-off |
| `close` | none | `done`, with no marker |

`--prompts-denied` passes through to `auto_run.py --init` on a boundary that hands off. Any other boundary ignores it. The chain never infers the flag from its mode.

Exit 2 means the state file is missing, cannot be read, is not valid JSON, has the wrong `schema_version`, lacks a required key, or holds an unknown stage, mode or input class. It also means that the decision ledger cannot be read, or that a copy of the state file in another checkout stays unreadable. The script writes nothing on exit 2. A usage error exits 1 and writes nothing. A refused write, or an unreadable file other than the state file and the ledger, also exits 1 with an `error` line. A refused save leaves the state file's bytes as they were.

### Parked Gates and the Decision Ledger

The questions of a chain stand in the decision ledger of its plan, `{plans_dir}/Plan-Decisions/<plan name>.json`. `scripts/plan_decisions.py` is its only writer, and [auto-run.md](auto-run.md) heading "Decision Records" holds the record file. `plan_chain.py` changes no record of the ledger. The plan of a chain is its recorded Master Plan, or the recorded plan name before the design boundary. A chain with neither has no ledger.

- **`--plan-name <name>`** gives such a chain its name. The design boundary and `--stop` take it when the state file of an older `--init` records no plan name. The script records the name before it reads the ledger. It refuses another name than the recorded one, and a name that no plan can have: exit 1, and it writes nothing. A name that ends in `.md` or `.json`, or that has the form of a run id, is such a name, because `plan_decisions.py --plan` reads it as a path or an id. `--init` refuses these forms too.
- **The ledger lines.** Every stop, the hand-off, the close boundary, `--status --run` and a refused `--resume` print one line for each open or rejected gate and for each decision that nobody reviewed, then the lines `Answer:` and `Ledger:` when there is such a record, and then one line for each answer that is not applied. The JSON line carries `parked` and `assumed_decisions`, both empty without a ledger. At a stop the lines stand between the stop line and the marker. At the hand-off they stand before the lines of the auto run.
- **What a gate holds.** The line of an open gate ends in `holds: <ids>`, the work that waits for it. A gate that was parked before the build has no computed work yet, so its line names the entries of `blocks`, such as `holds: plan`. It reads `holds: nothing` only when both are empty.
- **A rejected gate** has a `Rejected gate` line until `withdraw` retires it. `--status --run` also prints it as `New answer: D4 (gate, rejected)`, until it is applied or withdrawn.
- **`--parked <D ids>`** takes a comma list, such as `D2,D5`. Each id must be an open or rejected gate of the ledger. The review boundary records the gates in `review.parked`, and a stop records them in `stop.gates`. Each entry holds the id, the question, the blocks and the park time, as a run records a gate. Another id is refused: exit 1, and the script writes nothing.
- **The refusal `gate-names-no-task`.** After the build, an open or rejected gate must name work of the plan. The last-sprint boundary, the review boundary with verdict `clean` and the fix boundary exit 1 when a gate names no task and no session. The text names each gate with its blocks, and the JSON line carries `refusal` and `gates`. The state file keeps its bytes, apart from the new id of a gate that was asked again, and no marker is printed. The block `plan` always names work. The review boundary with verdict `findings` skips the check, because the fix turn can still place the gate.
- **The refusal `gate-not-in-ledger`.** The ledger never deletes a record, so a recorded gate that stands in no copy means that the ledger file is lost or is another one. `--resume` after `parked-gates` checks `stop.gates`, and the fix boundary checks `review.parked`. The question and the blocks decide, by the rule of [auto-run.md](auto-run.md) heading "A Lost Ledger". So another gate under the recorded id does not count. The call exits 1, the state file keeps its bytes, and no marker is printed. The JSON line carries `refusal` and the missing ids in `gates`. The way out is to put the ledger file back, or to ask each question again with `plan_decisions.py park`, with the same question and the same blocks. The new id can be another one, and the next `--stop` writes it into the state. So does the next `--resume` or fix boundary that misses no gate, also when it then refuses because a gate is open or names no task. The new gate was parked later, so it still counts after its answer was applied or after it was withdrawn. Do not put the old ledger file back after the question was asked again, because the new id is missing there. When the plan no longer holds a block of the gate, a person adds `--lost-gate` to that call and answers the gate, as [auto-run.md](auto-run.md) heading "A Lost Ledger" says. An older script recorded ids only. Then the id decides, so first record again, in its old order, what stood before the gate.
- **An unreadable ledger.** Some calls need the ledger before they write: the three boundaries that check the gates, each call with `--parked`, a `--resume` after `parked-gates`, and each `--resume --here`. They exit 2 and write nothing. `--status --run` prints the lines of the chain and exits 2. Every other stop, and the close boundary, is recorded all the same. It prints one line `Decision ledger not read: <cause>`, and the JSON line carries `ledger_error`.

### The Checkout of a Chain

A chain can enter its worktree after `--init`. Its state file then stays in the main checkout, and its plan lies in the worktree. [auto-run.md](auto-run.md) heading "The Checkout of a Run" holds the rule and says what a turn does on the refusal. It binds a chain too, with these points of its own:

- **The record.** `--init`, `--boundary`, `--stop` and `--resume` write the state key `checkout`. A linked worktree is always named, also when the chain ran `--init` inside it. A chain whose work lies in an ordinary checkout, beside its state file, has no such key.
- **The copy that counts.** Each call with `--run` opens the furthest copy of the state file. When two further copies contradict each other, so that neither history is the start of the other, the call exits 1 and names both files. A person then removes the wrong one. A call with no config opens the file that `--run` names.
- **The printed line.** `--status --run <chain id>` always prints `Checkout: <path>`. Until the first saving call runs in the worktree, the line names the checkout of the state file.
- **The refusal.** `--resume` and `--boundary` exit 1 with `work-in-other-checkout` in every other checkout, and they write nothing. That refusal never meets `--stop` or the verdict `needs-user`, because a stop must not be lost. After `--resume --here`, a boundary from a linked worktree is not refused, because the work went on there. The key then names that worktree. `--resume` from there is still refused.
- **`--resume --here`** makes this checkout the one of the chain. It needs the recorded Master Plan in this checkout and exits 1 without it, because the branch is not merged then. A state file of another linked worktree moves here, with the line `State file moved to <path>`. When the furthest copy of the decision ledger lies in another linked worktree, it is copied here first, with the line `Decision ledger copied to <path>`. The old copy stays where it is. A furthest copy in an ordinary checkout stays there and is not copied. Two diverged copies of the ledger refuse the call, and the text names both files. A chain has no loop run file and no held work paths, so the rules on both do not apply.
- **The auto run.** The hand-off creates the run state in the checkout that holds the plan, so the run starts beside its work.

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
| `plan_name`, `abbrev` | the plan name and the abbreviation `--init` recorded, or null when `--init` had none. `--plan-name` on the design boundary or on `--stop` fills a null `plan_name`. A state file without the two keys still loads |
| `session` | the id of the session that ran `--init`, or null when the host gave none. A state file without the key still loads |
| `checkout` | the project folder that holds the work, absolute and with forward slashes, only when the work lies in a linked worktree or after `--resume --here` |
| `plan`, `design` | project-relative paths of the Master Plan and the Design Document, null until the design boundary |
| `gate` | `kind` (`tokens` or `always`) and `limit` (the token limit, or null for `always`), or null once the chain ends |
| `sprints` by sprint number | `at`, `last`, `lint_exit`, written only once the sprint's boundary succeeds |
| `review` | null, or `verdict`, `at`, `fix` (null, or `at` once the fix boundary runs), and `parked`, the entries of the gates, only when the review passed gate ids |
| `handoff` | null, or `run`, `state`, `marker` and `at` of the auto run |
| `stop` | null, or `reason`, `detail`, `action` (`boundary` or `stop`), `from` (the stage that `--resume` goes back to) and `at`, and `gates`, the entries of the gates, only with `parked-gates` |
| `history` | rows of `at`, `event`, `detail`, one row per writing action |

Every key is required with its type, except `checkout`, `review.parked` and `stop.gates`. An older state file without them still loads, and so does one whose two gate lists hold ids only. The hooks module reads the `gate` record and the marker. It reads no config file.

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

A hand-off that succeeds sets stage `done` and records `handoff`. A hand-off that fails stops the chain with `other`. When each open session of the plan waits for a gate, it stops the chain with `parked-gates` instead. `stop.from` is then `author` after the last sprint, and `fix` after the review or the fix pass, because the review is done and the fix turn applies the answer. A hand-off that succeeds while the chain file cannot be written exits 1. The auto run exists, and its marker is still the last line.

A sprint record is written only after its boundary's checks pass and any hand-off succeeds, so a stopped last-sprint boundary leaves that sprint unrecorded and the resumed Author Turn runs it again.

`--resume` moves a `stopped` chain back to the stage recorded in `stop.from`, with that stage's gate: `tokens` for `design` and `author`, `always` for `review`, `fix` and `close`. It refuses every other stage, `done` included. It also refuses a chain that stopped on `parked-gates` while each gate in `stop.gates` is still open. One gate with another status is enough. A rejected gate counts as such, because the resumed turn can still change the plan. A gate that stands in no ledger refuses the call too, with `gate-not-in-ledger`.

The re-entry command of a turn is `/planwise plan --auto-resume <chain id>`. At stage `review` the script's form is `/planwise review --chain <chain id>`, and the script prints it in the JSON line as `resume`. The hooks module passes the state file path instead, as `/planwise review --chain <state file path>`, with the chain id as the fallback for a path that holds whitespace or a quote. The review turn passes either form to `--run`. With a bare id and no readable config, the review turn prints the script's error line and ends.

---

## Stop Conditions

Each stop prints `Plan chain <chain id> stopped: <literal>: <detail>`, then the marker with stage `stopped`. The ledger lines stand between the two. The JSON line carries `stop`, `resume`, `parked` and `assumed_decisions`. A stopped chain takes no further boundary until `--resume` moves it back to the stage in `stop.from`.

| Literal | Trigger | Recorded by | The session prints | Resume command |
|---|---|---|---|---|
| `build-failed` | a build exit 2 or 3, gate findings after 3 repair rounds, or a failed last-sprint check | `--stop --reason build-failed`, exit 0; or the last-sprint `--boundary`, exit 1 | the stop line, each failed check in the detail, the marker | `/planwise plan --auto-resume <chain id>` |
| `critical-question` | an open question with no documented default, while `context.auto_run_decisions` reads `stop` | `--stop --reason critical-question`, exit 0 | the stop line with the question, the marker | `/planwise plan --auto-resume <chain id>` |
| `parked-gates` | a gate leaves nothing of the current stage to do, or holds each open session of the built plan | `--stop --reason parked-gates --parked <D ids>`, exit 0; or the hand-off `--boundary`, exit 1 | the stop line, the ledger lines with `Answer:`, the marker | `/planwise plan --auto-resume <chain id>`, once a gate is answered or rejected |
| `review-needs-user` | a review finding that needs a user decision, while `context.auto_run_decisions` reads `stop`, or a config that the review turn cannot load | `--boundary --stage review --verdict needs-user`, exit 1 | the stop line with the finding, the marker | `/planwise plan --auto-resume <chain id>` |
| `other` | a session BLOCKED or PARTIAL after one re-dispatch, a decision that the ledger script does not take, a ledger that cannot be read, a refused tool call as "Dispositions" says, two folders or two files for one number beside a parked gate, or a hand-off refused for a cause other than parked gates | `--stop --reason other --detail <cause>`, exit 0; or the `--boundary` that places the gates or hands off, exit 1 | the stop line with the cause or the child's message, the marker | `/planwise plan --auto-resume <chain id>` |

The resume command is the plan form at every stop, because a stopped chain is never at stage `review`. Its re-entry runs `--resume`, which prints the marker of the stage the chain stopped from. A chain stopped at stage `review` then resumes there, except after a `parked-gates` hand-off, which resumes at `fix`. `--stop` on a chain that has already ended refuses with exit 1 and writes nothing.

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

- **A question.** A convenience question takes its default from the Inference Defaults table of [auto-mode-policy.md](auto-mode-policy.md). Every other question is settled or parked, by the heading "Real User Gates" of the same file. While `context.auto_run_decisions` reads `stop`, such a question stops the chain with `critical-question` through `--stop`. The hooks module refuses a question the model still asks, from the launch prompt of a background session on.
- **A permission prompt.** Auto mode approves the work. The hooks module answers each prompt that still opens, including the plan-mode exit dialog. A `build_plan` refusal takes the build's Bash form. Where the built-in guard loads, only the deny key answers one. A message you type in a chain turn hands its plan dialogs back to you. A message you send by Remote Control does so only in an attended chain.
- **The hand-off.** `auto_run.py --init` warns that the user settings file does not set the deny key. With no key in the chain's settings file, the session offers plan-mode tools, so the chain passes no `--prompts-denied`. The warning stops nothing. Where the built-in guard loads, a prompt of that auto run waits, so set the key before you launch the chain. The auto run in the same session keeps it.
- **A worktree.** Under `claude --bg` the session works in a git worktree. The marker's absolute `state=` path stays readable there. When the session entered the worktree after `--init`, heading "The Checkout of a Chain" applies.

The auto run's own guards then apply, as [auto-run.md](auto-run.md) states under the heading "Guards in an Auto-Run Turn".
