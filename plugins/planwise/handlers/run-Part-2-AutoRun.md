# Run Handler — Part 2: Auto Run

**Purpose:** Hold the auto-run procedure of `/planwise run`. Read this file only when the run was started with `--auto-run` or re-entered with `--auto-resume <run-id>`. A normal run never reads it, and nothing here changes a normal run.

This file is Part 2 of `handlers/run.md`. Read it when a hook line of `handlers/run.md` that opens with "In an auto run" sends you here.

## Table of Contents

- [Purpose](#purpose)
- [Start Turn](#start-turn)
- [Entry](#entry)
- [Backlog-Phase Commit](#backlog-phase-commit)
- [Question and Stop Sites](#question-and-stop-sites)
- [Capture](#capture)
- [Filing](#filing)
- [Outcomes](#outcomes)
- [Boundary](#boundary)
- [Stop](#stop)
- [Without the Hooks Module](#without-the-hooks-module)

---

## Purpose

An auto run executes a plan session after session with no person present. Each session records the bugs and errors it finds as candidates and files them once at close. The hooks module then compacts and starts the next turn. The definitions, the dispositions, the candidate block, the state file, the marker line and the stop literals live in `references/auto-run.md`. Read it with this file.

Four rules hold in every auto-run turn:

1. **The script owns the state.** `scripts/auto_run.py` is the only writer of `{plans_dir}/Plan-Runs/<run-id>.json`. The handler never edits, creates or deletes the state file. It changes the run only through a subcommand.
2. **The marker is the script's own line.** Copy the `PLANWISE AUTO RUN: ...` line verbatim from the script's output, and make it the last line of the turn. Never type it, edit it or quote an older one. The hooks module reads only the final line of a turn.
3. **Dispatch and review take the normal path.** Every task dispatch goes through the task-runner, as Phase 3 of `handlers/run.md` directs. A main-session task is not a dispatch, and Phase 3 says how it runs. Every code review goes through the `/code-review` skill. Neither is optional in an auto run, and neither is replaced by inline work.
4. **No question waits for an answer.** A convenience question takes its documented default, per `references/auto-mode-policy.md`. Every other question is settled, is parked or stops the run, as heading "Question and Stop Sites" says. The rule also holds when the host offers no question tool, as in a session started with `permissions.denyInsteadOfPrompting` set: decide the same way, and never wait.

Call the script as `python -B {plugin_root}/scripts/auto_run.py [--config PATH] <one subcommand> [flags]`. Each call prints short lines, then one final JSON line. Write every close-word flag in the `=` form, for example `--outcome=COMPLETE`.

| Subcommand | Flags this handler passes | Exit codes |
|---|---|---|
| `--init` | `--plan <Master Plan>`, `--max-sessions <n>`, `--max-items <n>`, `--prompts-denied` | 0. 1 on an open run for the plan, a plan with no open session, a plan whose open sessions are all held (`parked-gates`) or an unscaffolded first session |
| `--enter` | `--run <run-id>`, `--max-sessions <n>` | 0, also on a finished run with phase `done`. 1 with a marker line on a stop, `parked-gates` included. 1 with no marker line on an error such as an unfinished loop, and on the refusals `work-in-other-checkout` and `gate-not-in-ledger`. 2 on a bad state file. 4 on uncommitted paths after a backlog phase |
| `--resume` | `--run <run-id>` | The manual route that puts a stopped run into a live phase. This handler never calls it: `--enter` clears a stop itself. 0 with a live marker line. 1 on a run not stopped, on one stopped on `parked-gates` while each open session is still held, and on `work-in-other-checkout` and `gate-not-in-ledger`. `--here` adds refusals, as for a held path: see `references/auto-run.md`. 2 on a bad state file |
| `--admit` | `--run <run-id>`, `--count <n>` | 0. 1 on a stop |
| `--boundary` | `--run <run-id>`, `--outcome=<COMPLETE, INCOMPLETE, PARKED or CHECKPOINT>`, `--candidates-file <path>`, `--factsheet <path>`, `--blocking <ids>`, `--refused <ids>`, `--verdict <PASS or FAIL>` | 0 with phase `run`, `backlog` or `done`. 1 on a stop. 1 with no marker line on `parked-work-can-run` and `gate-not-in-ledger`, when `--refused` leaves out a refused tool call, and when the current session has no open attempt |
| `--stop` | `--run <run-id>`, `--reason <critical-question, push-refused or other>`, `--detail <one line>`. The reason `critical-question` applies only with `Decisions: stop` | 0. 1 on an ended run |
| `--status` | `--run <run-id>`, or no flag to list every run | 0. 2 on a bad state file |
| `--land` | `--run <run-id>` | The manual route: the person runs it to land a run that the script did not. 0 on every outcome, a refused push included. 1 before phase `done`. 2 on a bad state file |

The backlog loop, not this handler, calls `--loop-candidate`. Exit 2 means that the script cannot read a file it needs, and it wrote nothing. That file is the state file, a copy of it in another checkout that stays unreadable, or the decision ledger of the plan. Treat exit 2 as a stop: report it with the state path and end the turn.

Call the ledger script as `python -B {plugin_root}/scripts/plan_decisions.py <subcommand> --plan <plan name> [flags]`. That script is the only writer of the ledger `{plans_dir}/Plan-Decisions/<plan name>.json`. `references/auto-run.md` heading "Decision Records" holds the shape of its record file. When one of its calls exits 2, stop with `--stop --reason other`. When one exits 1, it wrote nothing: read the message. When it names a fault of the record, repair the record and run the command once more. On a second refusal, or on one that names no fault of the record, stop with `--stop --reason other --detail <the message>`. No question goes on without its record.

---

## Start Turn

Step 0.1 of `handlers/run.md` sends a `--auto-run` start here, before Step 0.2.

1. Resolve the plan's Master Plan from the `@file` argument. An Orchestration argument resolves to the Master Plan of its plan.
2. Run `auto_run.py --init --plan <Master Plan>`, with `--max-sessions <n>` and `--max-items <n>` when the person passed them. Without `--max-sessions` the run follows `context.auto_run_session_cap` and `context.auto_run_max_sessions`. The default of `--max-items` is 20 filed items. Add `--prompts-denied` when the session's tool list holds no `EnterPlanMode`. A name in the deferred-tools list counts as present. A session started with `permissions.denyInsteadOfPrompting` set offers no plan-mode tools.
3. Print every warning line and every NOTE line the script printed, such as a missing allow rule for the plan-build tool or a missing `permissions.denyInsteadOfPrompting` key. The launch line that sets the key is under "Guards in an Auto-Run Turn" in `references/auto-run.md`.
4. End the turn. Its last line is the marker line, copied verbatim.

The start turn reads no session file, writes no Recovery file and dispatches nothing. On exit 1 with `open-run-exists`, print the resume command the script printed and end the turn. That refusal writes no state. On exit 1 with `parked-gates`, each open session waits for an answer: print the lines of the script and end the turn. That refusal writes no state either.

---

## Entry

The hooks module starts each working turn with `run --auto-resume <run-id>`. Step 0.1 of `handlers/run.md` sends it here.

1. Run `auto_run.py --enter --run <run-id>`, with `--max-sessions <n>` when the person passed it. In a worktree, give every `--run` the state path of the last marker line, so the run keeps one state file.
2. **Exit 0 with phase `run`.** The output names the Orchestration file, the owner token `auto-run:<run-id>`, a resume value, the attempt number, a Filing line, `Filing: done` or `Filing: pending`, and any loop candidates, which heading "Filing" takes. It also holds the line `Decisions: recommend` or `Decisions: stop`, and one block for each new answer, such as `New answer: D3 (gate, answered)`. An answer that the user gave by letter reads `New answer: D3 (gate, answered, choice B)`. One line `Held path, not committed: <path>` names each held path of an open or rejected gate that git status lists. When git fails, the one line `note: the held paths were not checked: <reason>` stands in place of the held-path lines. Run Phase 0 of `handlers/run.md` from Step 0.2, with that Orchestration file as the session argument, and then Phase 1, with these six changes:
   - **Worktree, before the first edit.** `claude --bg` refuses an edit in the shared checkout. Before the Step 1.1g write, run `python -B {plugin_root}/scripts/worktree_seed.py`. When it prints `not a linked git worktree`, call `EnterWorktree` and run it there again, with `--project-root` for a project in a subfolder. It copies an uncommitted planwise folder. On any other exit 1, or an exit 1 of the second run, print its line and stop with `--stop --reason other` and the main `--config`. Run every later command in the worktree, because the land pushes its branch.
   - **Step 1.1g.** An `**Orchestrator:**` line that holds this run's owner token takes over: write the token as your `**Orchestrator:**` line, with a Change Log row. A line that holds any other token is foreign. Stop the run with `--stop --reason other`.
   - **Step 1.2a.** A structural finding is a question site: treat it as heading "Question and Stop Sites" says.
   - **Step 1.3.** Exit 0 of `--enter` is the approval. Ask nothing. When the resume value is `yes` and the Recovery file holds a `## Session Boundary Note`, read it and continue from its Next Dispatch line. With no `## Session Boundary Note`, as after a plain stop, continue from the Recovery task table.
   - **New answers.** Before the first dispatch, treat each `New answer:` block as heading "After an Answer" says.
   - **Held paths.** Each `Held path, not committed:` line names work that waits for a gate, also work that an earlier session changed. A `note:` line in their place says that git could not list them. No line names a path of an answered gate, and the work of another session stays held after the answer. Read the key `held_paths` in the ledger file for both, and treat each held path as heading "Held Work Paths" says.
3. **Exit 4.** Follow heading "Backlog-Phase Commit" below.
4. **Exit 1.** With a marker line, the script recorded a stop: print its lines and end the turn on its marker line. With the refusal `work-in-other-checkout`, follow `references/auto-run.md` heading "The Checkout of a Run", and with `gate-not-in-ledger` its heading "A Lost Ledger". With no marker line and no such refusal, `--enter` met an error and recorded no stop: print its error line and the state path, and end the turn.
5. **Exit 0 with phase `done`.** The plan is complete. Print the script's lines, the land line included, and end the turn on its marker line. Starting the run with `context.auto_run_land` on is the authorization to land. With the key off, or on a `skipped` or `refused` land, the person lands the branch by hand with `--land`.
A re-entry after a stop keeps the attempt while "Boundary" has not closed it. `--enter` checks the open attempt of the current session before it resolves a next session, so a re-entry after the closeout marked the plan row COMPLETE resumes the attempt, not the next session. It prints the same attempt number and keeps the backlog snapshot and the admitted count. The attempt keeps its candidates file, and items filed before the stop are still filed at its boundary. A checkpoint resume keeps all of these too. Only a boundary with the outcome COMPLETE, INCOMPLETE or PARKED closes an attempt.

---

## Backlog-Phase Commit

`--enter` exits 4 when paths from a finished backlog phase are still uncommitted. It lists the paths and writes no state.

1. Run `/code-review` on the listed paths.
2. Commit exactly the listed paths with one by-path commit (`git commit -m <message> -- <paths>`), and push. The script leaves the held paths out of its list, so this commit never holds one.
3. Run `--enter` again, with the same flags.

The loop leaves an item open when its fix needs a held path: see `handlers/backlog-Part-2-LoopMode.md` heading "Per-iteration contract".

A push refusal here stops the run with `--stop --reason push-refused`. Never commit a path the script did not list.

---

## Question and Stop Sites

Every site below has one disposition in an auto run. Each row of `references/auto-run.md` heading "Dispositions" maps to one of them. The line `Decisions: recommend` or `Decisions: stop` that `--enter` prints decides the sites of the first table. Read the value there, never in `config.yaml`.

| Site in `handlers/run.md` | `recommend` | `stop` |
|---|---|---|
| Step 1.2a structural finding | Settle it, or park it with the tasks it touches | Stop (`--stop --reason other`) |
| Step 3.1 item 2, a declared gate that blocks the next task | Park it, one record for each question | Stop (`--stop --reason other`) |
| Step 3.1 item 4, `/code-review ultra` owed for a task | Park it with the class `person-act` and that task | Stop (`--stop --reason other`) |
| Phase 4 session-end gate | Park it with the block `session end` and the held work paths | Stop (`--stop --reason other`) |
| Step 4.5 Gate 2, `/code-review ultra` owed for the session's own diff | Park it before Step 4.0, like a session-end gate, with the class `person-act` | Stop (`--stop --reason other`) |
| Step 3.2a permission denial that stops a task | Park it with the class `permission` and that task. File no candidate for the same call | Candidate, then continue with independent tasks |
| Step 3.4 task BLOCKED by a question | Settle it and dispatch the task again, or park it with that task | Candidate, then continue with independent tasks. The session closes INCOMPLETE |
| Any other critical question | Settle it, or park it | Stop (`--stop --reason critical-question`) |

These sites have the same disposition with either value. Most of them report a broken state, and a broken state offers no choice:

| Site in `handlers/run.md` | Disposition in an auto run |
|---|---|
| Index shape gate, Step 0.2 producers gate, Step 0.3 plan status | Stop (`--stop --reason other`) |
| Step 1.1g live orchestrator | A matching owner token takes over. A foreign token stops |
| Step 1.3 ready to proceed | `--enter` exit 0 is the approval |
| Step 3.1 item 3, token mismatch | Stop (`--stop --reason other`) |
| Step 3.2a permission denial that stops no task | Candidate with an open question, then continue |
| Step 3.4 task BLOCKED by a failure | Candidate, then continue with independent tasks. The session closes INCOMPLETE |
| Step 3.5 checkpoint trip | Close with outcome CHECKPOINT |
| Step 4.0 prior-sprint guard exit 1 | Stop |
| Step 4.2 lessons question | Existing default: No |
| Step 4.2 session scripts | Capture by the "Session-script capture" row of `references/auto-mode-policy.md`. Ask nothing and file nothing |
| Step 4.2.1 release review denied or failed | Candidate, then continue |
| Step 4.3 closeout refusal after one repair | Stop (`--stop --reason other`). Filing has run, so it adds no candidate |
| Step 4.5 push refused | Stop (`--stop --reason push-refused`) |
| A refused call that the run itself needs, such as a run script | Stop (`--stop --reason other`). It adds no candidate |

`handlers/run.md` sends an auto run here from fourteen hook sites. Each hook is one line behind the condition "In an auto run":

| Hook site | Heading of this file |
|---|---|
| Step 0.1 Parse Arguments | "Start Turn" or "Entry" |
| Step 1.1g Live-Orchestrator Check | "Entry" |
| Step 1.2a Structural Finding | "Question and Stop Sites" |
| Step 1.3 ACT | "Entry" |
| Step 3.1 Pre-Task Setup | "Question and Stop Sites" |
| Step 3.2a Handle Permission Denial | "Question and Stop Sites" and "Capture" |
| Step 3.3 Post-Task Update | "Capture" |
| Step 3.4 Handle Task Failure | "Question and Stop Sites", "Capture" and "Outcomes" |
| Step 3.5 Session-Length Checkpoint | "Outcomes" |
| The session-end gate, before Step 4.0 | "Outcomes" |
| Step 4.2.1 Release Review | "Filing" |
| The filing step, after Step 4.2 and before Step 4.3 | "Filing" |
| Step 4.5 Git Commit, the include list | "Filing" |
| Step 4.6 Output Completion | "Boundary" |

**A refused tool call that is not parked is filed with an open question.** This paragraph covers a denial that stops neither a task nor the run itself, and with `Decisions: stop` also one that stops a task. A permission denial at Step 3.2a writes its applied-versus-denied list to Recovery, as Step 3.2a directs, and then files a candidate. The candidate's claim starts `Refused tool call:` and names the denied tool and target. The author files it with `refined: false` and an unanswered question, so the backlog loop never selects it, and no loop item grants itself a permission. The session continues with the tasks that do not depend on the denied write. A refused edit whose text names `EnterWorktree` is neither a stop nor a candidate: call `EnterWorktree`, and retry the edit once.

### Settle or Park

A question with a documented default takes that default and gets no record. With `Decisions: recommend`, classify every other question in this order:

1. Read `references/do-the-hard-things.md`.
2. Write the options and one recommendation by its motto.
3. Test the question against the closed list of `references/auto-mode-policy.md` heading "Real User Gates".
4. Split a question that mixes a gate with a part that the run can settle. Each part gets a record of its own.
5. Settle a part that is no gate: record it with `plan_decisions.py assume`, and act on the recommendation. Park a gate with `plan_decisions.py park`, and name the tasks or sessions that wait in `blocks`.

Only this turn writes a record. A task-runner returns its question. After each `park`, write the Change Log row `GATE_PENDING: D3` with the id that the script printed, and go on with other work.

- **A structural finding.** The settled option is the coherent one, Option A. Write the Recovery `Scope-Expansion Decisions` row with the decision id as its approval. The option never commits, restores or overwrites work that another session wrote. A finding that leaves nothing to choose, such as a consumed value that cannot be read, reports a broken state: stop with `--stop --reason other`.
- **A gate that the Orchestration declares.** It is always a gate. Search for its id first, in the Recovery `## User-Action Gate` table, in the `GATE_PENDING:` rows of the Change Log and in the output of `plan_decisions.py list --plan <plan name>`. A gate that has a record or an answer gets no second record. The two exceptions are item 4 of "Held Work Paths" and a reply that postpones the gate or refuses it, as "After an Answer" says. Start the `context` of a new record with the gate id. `source.where` holds the session id. A gate row that reads `REJECTED` while no open or rejected gate of the ledger holds its work, and no answer waits for its steps, stops the run with `--stop --reason other`, because the plan needs a change.
- **A refused tool call.** A run never assumes an answer to it. Its class is always `permission`, with `refused_tool_call` set to true.
- **A task BLOCKED by a question.** After `assume`, write the decision with its id into the task file, name the task in `used_by`, and dispatch the task again. After `park`, set the task back to `PENDING`.

### Before Each Dispatch

With either value of `Decisions:`, run `plan_decisions.py runnable --plan <plan name> --session <session id>` before each task, also before a main-session task. Take the next task from its `runnable` list.

**An answer that arrives during the turn.** It can release work at once, before any file holds its words. So run `plan_decisions.py list --plan <plan name>` when the call no longer holds a task that was held. Run it also at the start of Phase 4 and directly before "Filing", because `runnable` never names the session end. A line that starts with `answer of` and ends with `not applied:` marks an answer that no turn applied. Do the steps of "After an Answer" for each one, and run `runnable` again, before you dispatch a task or go on in Phase 4. Treat an overturned decision once in a turn: while it waits for its filing, the list still marks it as not applied. When Phase 4 has begun and such an answer belongs to a `session end` gate, start Phase 4 again.

- The list also names each task that Recovery marks BLOCKED, and it can name a task that writes a held path of another session. Skip each one that this attempt marked BLOCKED, and each one that writes a path that "Held Work Paths" holds for another session. When the list holds only such tasks, dispatch nothing more: go to Phase 4 and close the session INCOMPLETE. The run then enters the first open session that no gate holds. A session whose gate has its answer commits its approved work there. A later attempt of this session may dispatch the skipped task.
- A held task stays `PENDING` in Recovery, with one Change Log row `GATE_PENDING: D3` for each gate that holds it.
- With an empty `held` list, no gate holds a task of this session. When the `runnable` list is then empty too, the Session Task List of the Orchestration decides the next task, as in a normal run. Copy the warning lines of the script into Recovery Issues.
- When only held tasks are left, or only the session end is held, and this attempt marked no task BLOCKED and skipped none, go to Phase 4 and close the session PARKED.

### After an Answer

`--enter` prints a block such as `New answer: D3 (gate, answered)` for each answer that no turn applied. A gate that the user rejected gives `New answer: D3 (gate, rejected)`, once, until it is applied. The lines that start with `  | ` are the words of the user.

**A reply that postpones a gate or refuses it.** The ledger can read `answered`, a status that holds nothing, for a reply that allows nothing. Words such as "later" postpone the gate, and such a reply is no answer. A choice such as "do not allow it" refuses the act while the ledger reads `answered`. The Allowed Answers cell of the Orchestration row says which answers refuse a declared gate. For both replies, the numbered steps of this heading do not run. Take these instead:

- Park the gate again before the next `runnable` call: a new record with the same `blocks` and `held_paths`, whose `context` holds the words of the user. After a refusal, its question asks how the plan changes.
- Set the row of a declared gate: `OPEN` for a reply that postpones, and `REJECTED` with the words of the user for a refusal. For a gate with no declared row, a Change Log row names the refusal.
- Run `apply` for the old record, with the new id as the place.

For every other answer, take these steps:

1. For an overturned decision, read item 4 first: its groups and its `warning:` lines say which texts change. Write the answer where the work reads it. A declared gate takes it in its Recovery `## User-Action Gate` rows, word for word. Then set the Status cell of its gate row: `RATIFIED` when the answer allows the work, and `REJECTED` when the ledger reads `rejected`. The cell stays `OPEN` while another question of the gate has no answer, unless the user rejected one. A gate with no declared row, such as one of the class `person-act`, takes the answer word for word in a Change Log row that names the gate id and the act. Any other answer goes into the text of each task that it changes, and so does an answer of such a gate that changes a task. An answer that changes what the plan must do also goes into the requirements copy, by Step 1.4 of `handlers/run.md`.
2. Run `plan_decisions.py apply --plan <plan name> --id D3 --where "<that place>"`. Never run it before the text is written. For an overturned decision, do not run it here: item 4 says when to run it.
3. An overturned decision can make other decisions `stale`. `plan_decisions.py list --plan <plan name>` names them. Decide each one again with a new `assume` whose `based_on` names it, and then retire the old one with `plan_decisions.py withdraw --plan <plan name> --id D1 --reason "<why>"`. With `Decisions: stop`, the script takes no new decision, so stop with `--stop --reason critical-question`.
4. An overturned decision also has affected work. `plan_decisions.py list --plan <plan name>` prints it in three groups, computed at that moment:

   | Group | Treatment |
   |---|---|
   | not started | Write the decision with its id into the text of each task that it changes, before the task is dispatched |
   | in progress | The same. Then dispatch the task again with the decision, also when an output is on disk or this attempt marked the task BLOCKED. For a task of another session, set its row in the Recovery table `## Step Completion Status` to `PENDING` instead |
   | complete | Revert nothing. Add one candidate for the decision, as heading "Capture" says |

   Two `warning:` lines can follow the groups:

   - `a plan folder cannot be read`: finished work can then read as not started. Change nothing for this decision, and leave it unapplied. Stop with `--stop --reason other` and the folder as the detail. The line `affected work: unknown` in place of the groups takes the same stop. After the repair and the resume, `--enter` prints the answer again.
   - `used_by of D3 names work that no plan folder holds`: the groups miss that work, and no command repairs the record. Find the tasks that rest on the decision by its question, its effect and its source, and add each one to its group. When you find none, add one candidate as for complete work, and name the lost entries in its claim, so that the filed item finds the work.

   With no candidate for the decision, run `apply` after the texts are written. With a candidate, run it after the filing, as heading "Filing" says.

**A rejected gate.** It takes `apply` too, which records only that a turn read the words of the user. The gate stays `rejected` and keeps its work held until the plan changes. Never ask it again, and never park it again. The one exception is a `session end` gate whose session changed a work path since, by item 4 of "Held Work Paths".

---

## Capture

Capture runs only in an auto run. The candidate block, its seven fields and its `label:` first line are defined in `references/auto-run.md` heading "Candidate Block". Classify each finding by heading "Dispositions" of the same file: a bug or a deterministic error is a candidate, and a transient error is retried and reported only.

1. The orchestrator appends candidate blocks to `Outputs/{Abbrev}-S{XX}-{YY}-Candidates-{n}.md` in the session folder, where `{n}` is the attempt number that `--enter` printed. A checkpoint resume keeps its attempt number, so it keeps writing the same file. A question that was settled or parked adds no candidate. An overturned decision can add one when the turn treats its answer: see item 6. The orchestrator writes every other candidate at Step 3.2a, Step 3.3, Step 3.4, Step 4.2.1 and at a Phase 4 script that fails twice before Step 4.2a. A Phase 4 failure after Step 4.2a adds no candidate, because filing has run: stop the run with `--stop --reason other`. The one exception is a refused push at Step 4.5, which stops with `--stop --reason push-refused`.
2. A task-runner returns one `CANDIDATE:` bullet in its status block. The bullet names the runner's own per-task candidates file. At Step 3.3, append that file's blocks to this attempt's candidates file.
3. Set `blocks-session: yes` only in two cases: the finding stops a task of this session from completing, or the candidate names an overturned decision and an open session depends on that finished work.
4. Never open another line of the candidates file with `label:`. The script counts those lines as candidates.
5. In the backlog phase, the loop records each finding with `auto_run.py --loop-candidate` and these flags: `--run <run-id>`, `--label <label>`, `--class <bug or error>`, `--claim <claim>` and `--source <source item or file>`. The claim of a refused tool call starts `Refused tool call:` and names the tool and target. The orchestrator writes no candidates file in that phase.
6. An overturned decision with complete work adds one candidate block, with the values of `references/auto-run.md` heading "Candidate Block". The candidates file of this attempt decides:
   - It holds no block with that label: add the block, also when `--enter` printed `Filing: done`. The next filing of the attempt takes it, and after a first filing that is the second filing of heading "Filing".
   - It holds the label, and the filing of the block ended: the filed item stands in the backlog, with this session id and the decision in its text, or the fact sheet gives the label the disposition `RESOLVED` or `DUPLICATE`. Add nothing, and run the `apply` of heading "Filing" now.
   - It holds the label, and the fact sheet holds it too, with no such item and no such disposition: the filing did not end, because the preflight writes the sheet before the author files the item. Add nothing. The next filing runs the filing path for that block again, as "A filing that did not end" says, and `apply` waits for it.
   - It holds the label, and no fact sheet and no filed item holds it: add nothing. The next filing takes the block.

---

## Filing

One closeout step files every candidate of the session once. It runs after Step 4.2 and before Step 4.3. It skips on outcome CHECKPOINT, and it skips when this attempt's candidates file holds no block that waits for filing. The line `Filing: done` of `--enter` says that a filing of this attempt ran before a stop.

Except on outcome CHECKPOINT, run `plan_decisions.py runnable --plan <plan name> --session <session id>` once more directly before this step, and look for a new answer as "Before Each Dispatch" says. When `runnable` lists a task that "Before Each Dispatch" does not skip, go back to Phase 3 first.

**A second filing.** Work after the filing can add candidate blocks, such as work after the refusal `parked-work-can-run` or after a stop. When the candidates file holds blocks that no `--admit` of this attempt counted, file them, also when `--enter` printed `Filing: done`. They are the blocks whose label the fact sheet of the first filing does not hold. File only the new blocks: run `--admit` by item 1 and the filing path over them alone, with a new hand-over directory. Then append their blocks to the same fact sheet, the one of the first filing.

**A filing that did not end.** A stop can fall between the preflight and the author. The fact sheet then holds a label with no filed item and with neither `RESOLVED` nor `DUPLICATE`. Such a block still waits for filing, also when `--enter` printed `Filing: done`, and it is no new block. Run the filing path over it again with no new `--admit`, because its `--admit` counted it already. Take a new hand-over directory, so that the first fact sheet stays. Then replace the old block of the label in that first fact sheet with the new one.

A stop can also fall between `--admit` and the fact sheet. `--enter` then prints `Filing: done`, and no fact sheet of this attempt exists. Every block without a filed item still waits then, so run the filing path over all of these blocks. A stop at that place of a second filing leaves blocks that the first fact sheet does not hold: file them as new ones. In both cases item 1 says how many blocks `--admit` still has to count.

1. Count the candidate blocks of the file. In the first filing, when `--enter` printed loop candidates and the count is above the `free item slots` number, take printed loop blocks out of the file until it fits. Then take off the blocks that this attempt admitted already. `auto_run.py --status --run <run-id>` prints them under `record.history`: add up the counts of the `admit` rows `<session id> count <number>` after the last `enter` row that starts with `<session id> attempt `. With a rest of 0, run no `--admit`. Otherwise run `auto_run.py --admit --run <run-id> --count <n>` with the rest as `<n>`. Exit 1 with a marker line is a cap stop: end the turn on that marker line. Exit 1 with no marker line is an error: print its error line and the state path, and end the turn.
2. Run the filing path of `references/backlog-creation-process.md` heading "Filing path", with the candidates as its candidate blocks. Name a scratch hand-over directory outside the backlog folder. Before the path starts, name `{handover_dir}/preflight.md` and the attempt number in a Change Log row, so that a turn after a stop finds the file.
3. Take the unattended branch of `references/backlog-creation-process.md` heading "The QUESTIONS round-trip". Ask nothing. Each planner question reaches the item as an unanswered block, and the item stays `refined: false`.
4. Each filed item names the session id that found it. `--boundary` refuses an item that does not.
5. Keep `{handover_dir}/preflight.md` until "Boundary" has run. It is the fact sheet that `--boundary --factsheet` reads. When the Change Log names several for this attempt, the first one that exists on disk is the fact sheet of the attempt.
6. Record the filed ids for Step 4.5. The decision ledger of the plan joins the include list of the Step 4.5 commit when it lies in this checkout. A ledger beside a state file in another checkout stays there, as the state file does. The list also takes each plan file, of any session, that received an answer or a decision. Add this attempt's candidates file and each filed item file to the include list of the Step 4.5 commit.
7. Then run `plan_decisions.py apply` for each overturned decision that has a candidate here, also after a second filing. Its `--where` names the changed files and the filed id. When the preflight retired the candidate, it names the covering item or the commit from the fact sheet. On `DUPLICATE`, read the covering item before `apply`. When it does not state the answer of the user, add one line under its `## Notes`, with the date, the plan, the decision id and the words of the user, and add that item file to the include list of the Step 4.5 commit. Never run `apply` before the filing: a session that ends early leaves the answer unapplied, and no answer is lost.

The backlog phase of the run files nothing. The loop records its own findings with `--loop-candidate`, and the next session files them. `--enter` prints each one that no session filed as a block under its `Loop candidates:` line. Add each printed block to this attempt's candidates file after Step 1.3, before the first dispatch:

- Copy the `label:` line verbatim, because `--boundary` marks a loop candidate as filed by it. Add the `paths:` and `acceptance:` lines. Skip a block whose label the file already holds.
- A claim that starts `Refused tool call:` gets an open question and its filed id goes to `--refused`, as for a denial of this session.
- The next `--enter` prints a block that item 1 took out again. A run that ends first names each one in its stop summary.

---

## Outcomes

A session closes with one of four outcomes:

- **COMPLETE.** Steps 4.3 to 4.5 run as in a normal run. The resolver names the next session. An open or rejected `session end` gate rules this outcome out.
- **INCOMPLETE.** A task is BLOCKED by a failure, or it writes a held path of another session, also when gates hold other tasks. The session skips Step 4.2.1 and Step 4.3, and `closeout_session.py` never runs, also not at Step 4.5. It routes its coordination flags by hand, in the format of Step 4.4. It writes the Recovery `## Session Boundary Note`, commits at Step 4.5 and runs "Boundary" with `--outcome=INCOMPLETE`. While a `session end` gate is open or rejected, that commit follows "Held Work Paths" below. After the loop, the run enters the first open session that no gate holds, which is this one or an earlier one. A second INCOMPLETE of the same session stops the run.
- **PARKED.** Only held work is left: each open task, or the session end, waits for the answer to a gate, or stands behind a gate that the user rejected. A Recovery gate row that reads `REJECTED` does not stop the run while the ledger holds the work of that gate: the turn works what `runnable` allows, and then closes PARKED. The session runs Steps 4.0, 4.1, 4.2, 4.2a, 4.5 and 4.6, and it skips Step 4.2.1 and Step 4.3. `closeout_session.py` never runs, also not at Step 4.5. It writes the Recovery `## Session Boundary Note`. It routes its coordination flags by hand, in the format of Step 4.4, because a later session can run first. It commits its finished work at Step 4.5, and a `session end` gate holds the work paths there, as "Held Work Paths" below says. It runs "Boundary" with `--outcome=PARKED`. `Session Status` and the plan row stay as they are. The run goes on with the next session that no gate holds, and it enters this session again after the answer.
- **CHECKPOINT.** The session-length checkpoint of Step 3.5 tripped. The session writes the Boundary Note and runs "Boundary" with `--outcome=CHECKPOINT`. The module compacts and resumes the same session. A checkpoint is not an attempt, and it files nothing. The resume keeps the attempt, with its number, its backlog snapshot and its admitted count.

### Held Work Paths

A `session end` gate holds the closeout, and the commit and the push of the work of the session. Treat it at the start of Phase 4, before Step 4.0, whatever the outcome is. First look for a new answer, as "Before Each Dispatch" says. Park it also while other tasks are open, because the commit of Step 4.5 would otherwise take the finished work that the gate holds. With `Decisions: stop`, an open gate stops the run there.

1. List each path that the session changed as work: project-relative, with forward slashes. These bookkeeping paths are not work:
   - the Recovery file, the Summary, the candidates file and the decision ledger
   - the filed items and the regenerated backlog index
   - the lesson files, their `Scripts/LL-*/` folders, the regenerated lessons index files and the lessons changelog
   - each plan file that received a flag, an answer or a decision, and the requirements copy
2. Park the gate with the block `session end` and the list as `held_paths`. A path that is both work and bookkeeping is held.
3. At Step 4.5, commit and push the bookkeeping paths only. The held paths stay in the working tree, uncommitted.
4. When the gate has a record at the start of Phase 4, look for an uncommitted work path that the session changed after the newest record was written, a listed one included. A withdrawn record does not count. Leave out a change that the code review of Step 4.5 made to work whose gate is answered. With no such path, park nothing, also when the record is rejected. With one, take these steps in this order, so that the work is held at every moment:
   1. Park a new record for the same gate, with every uncommitted work path of the session as `held_paths`. Its `context` names the older record, with the words of the user when it has an answer.
   2. Retire the older record when it is open or rejected: `plan_decisions.py withdraw --plan <plan name> --id D3 --reason "replaced by D4"`. An answered record stays as it is.
   3. Set the Recovery gate row back to `OPEN`.

**The Post-Session Checklist.** The one of an Orchestration can say that an open gate holds every commit. In an auto run this section wins over it: the commit of the bookkeeping paths runs while the gate is open.

**Held paths of another session.** The held paths of a gate that belongs to another session stay held until that session has committed them: with the status `open` or `rejected` always, and with `answered` while `git status` lists the path or fails. Never edit, commit, restore or overwrite such a path. To find them, run `plan_decisions.py list --plan <plan name> --json`, and read each file that the key `ledger` of a question names. Take the key `held_paths` of each gate. Its `source.where` names the session. A held folder covers each file in it.

After the answer, the session of the gate enters Phase 4 again, reviews the held work at Step 4.5 and commits it.

---

## Boundary

Step 4.6 of `handlers/run.md` ends every working turn here.

1. Run `auto_run.py --boundary --run <run-id> --outcome=<outcome> --candidates-file <this attempt's candidates file>`. The outcome is one of the four of heading "Outcomes".
2. Add `--factsheet <preflight fact sheet>` only when heading "Filing" wrote the fact sheet. Filing skips when the candidates file holds no block, and the script refuses a fact-sheet path that does not exist.
3. Add `--blocking <ids>` when a candidate carried `blocks-session: yes`. Map each such candidate to the id the author filed for it, and pass those ids comma-separated. The script never reads `blocks-session:` from the candidates file. A `decision-overturned-` candidate that the preflight retired as `DUPLICATE` has no filed id. When this session filed the covering item, pass the id of that item. The script refuses the id of any other item. So while such a covering item is open, run no `--boundary`, because the next session would build on work that contradicts the user. Run `--stop --reason other`, and name the covering item and the decision in `--detail`. The attempt stays open. After the item is done and the run is resumed, run this heading with the same candidates file and fact sheet, and pass no id for that candidate.
4. Add `--verdict PASS` or `--verdict FAIL` when the session wrote a verification report. Copy the value of its `**Verdict:**` line.
5. Add `--refused <ids>` when a candidate came from a refused tool call. Map each one to the id the author filed for it, as for `--blocking`. A run that assumes answers never assumes these. When the error line says that `--refused` names too few ids, the script wrote nothing: add the ids of the candidates that it names, and run it again.
6. Print the closing Orchestration file and the filed ids.
7. When the script printed phase `done`, the last commit and its push are done. First print the ledger lines and each line `Assumed answers of item <id>: <labels>` that the script printed. Then print the land line the script printed. It pushed the branch onto the default branch of `origin` only as a fast-forward, with `context.auto_run_land` on. On a refusal it printed the branch and the merge command.
8. End the turn. Its last line is the marker line the last script call printed, copied verbatim.

The script checks that the candidates equal the filed ids plus the retired labels. A retired label is a fact-sheet block whose disposition is `RESOLVED` or `DUPLICATE`. With filed ids, the script starts the backlog loop and prints phase `backlog`. With none, it resolves the next session and prints phase `run`. A plan with no open session ends with exit 0 and phase `done`. A plan whose open sessions are all held stops with `parked-gates`, exit 1, and its branch does not land.

`--boundary` may run again after `candidate-count-mismatch`, `filed-item-names-no-session` or `loop-start-failed`. Repair the input the refusal names, then run it once more. A `loop-start-failed` refusal has already counted the session's close, so the retry counts it once, also after an `--enter` that resumed the attempt.

`gate-not-in-ledger` is no stop and prints no marker line. Follow `references/auto-run.md` heading "A Lost Ledger", and end the turn. Never park a question to get past it.

`parked-work-can-run` is a refusal of the outcome PARKED, and no stop. It prints no marker line and records nothing. Read its `runnable` tasks only. A `waiting` task needs a task that is not complete, so it is not dispatched while it waits. Dispatch each runnable task that this attempt did not mark BLOCKED and that "Before Each Dispatch" does not skip. When none is left, take the new outcome:

- COMPLETE, when every task is complete and no gate holds the session end
- PARKED, when each open task is held, or when only the session end is left and a gate holds it
- INCOMPLETE, in every other case

Then run Phase 4 again for that outcome, from the session-end gate to Step 4.5, with Steps 4.2.1 and 4.3 for COMPLETE. File new candidates as "Filing" says. After that, run `--boundary` again.

---

## Stop

The script enforces most stops. `references/auto-run.md` heading "Stop Conditions" lists each literal and its enforcing subcommand. The handler runs `--stop` itself in three cases:

1. **A critical question, only with `Decisions: stop`.** Run `--stop --reason critical-question --detail <the question in one line>`. Never ask it. With `Decisions: recommend`, settle or park it by `references/auto-mode-policy.md` heading "Real User Gates", and go on.
2. **A refused push** at Step 4.5. Run `--stop --reason push-refused --detail <the refusal line>`. After the resume, Step 4.5 pushes the commit that stands. It makes a new commit only for what changed since.
3. **Any other stop site** of the table in heading "Question and Stop Sites". Run `--stop --reason other --detail <the site and its finding>`.

When the call of `auto_run.py` itself is refused, do not try it again. Name it and the resume command in the final message, and end the turn with no marker.

Print the stop summary the script prints. It names the state file and `Resume: /planwise run --auto-resume <run-id>`. It also holds these lines, where they apply:

- the line `Checkout: <path>`, when the work lies in another checkout than the state file
- one line for each parked gate, for each decision that nobody reviewed and for each answer that is not applied
- the line `Answer: /planwise run --answer <plan name>`
- after these, one line `Assumed answers of item <id>: <labels>` for each filed backlog item with a question that the run answered by itself. The labels name those questions, such as `Q1, Q2`

Copy all of them into the final message. End the turn on the marker line. A halted loop item takes the default Skip, and the run continues.

---

## Without the Hooks Module

The hooks module compacts and starts each next turn. Without it, a turn ends on the marker line and nothing starts the next one. The run state stays valid.

- The person resumes the run by hand with `/planwise run --auto-resume <run-id>`. Type it in the folder that the `Checkout:` line of `--status --run <run-id>` names. The summary of each stop in phase `stopped` prints that command. The summary at the end of a finished plan does not, because nothing is left to resume. A refusal of `--init` prints it only with `open-run-exists`, because only that refusal found a run. The refusal `parked-gates` of `--init` has no run id, and its lines name `/planwise run --answer <plan name>` instead.
- `--status --run <run-id>` prints the run in plain lines and never prints a marker.
- Every rule of this file still holds. No question waits for an answer. Each one is settled, is parked or stops the run, as heading "Question and Stop Sites" says. Only the script changes the state file.
