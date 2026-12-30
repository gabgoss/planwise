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
4. **No question waits for an answer.** A convenience question takes its documented default, per `references/auto-mode-policy.md`. A critical question stops the run (heading "Stop" below). The rule also holds when the host offers no question tool, as in a session started with `permissions.denyInsteadOfPrompting` set: decide the same way, and never wait.

Call the script as `python -B {plugin_root}/scripts/auto_run.py [--config PATH] <one subcommand> [flags]`. Each call prints short lines, then one final JSON line. Write every close-word flag in the `=` form, for example `--outcome=COMPLETE`.

| Subcommand | Flags this handler passes | Exit codes |
|---|---|---|
| `--init` | `--plan <Master Plan>`, `--max-sessions <n>`, `--max-items <n>`, `--prompts-denied` | 0. 1 on an open run for the plan, a plan with no open session or an unscaffolded first session |
| `--enter` | `--run <run-id>` | 0, also on a finished run with phase `done`. 1 with a marker line on a stop. 1 with no marker line on an error, such as an unfinished loop. 2 on a bad state file. 4 on uncommitted paths after a backlog phase |
| `--admit` | `--run <run-id>`, `--count <n>` | 0. 1 on a stop |
| `--boundary` | `--run <run-id>`, `--outcome=<COMPLETE, INCOMPLETE or CHECKPOINT>`, `--candidates-file <path>`, `--factsheet <path>`, `--blocking <ids>`, `--refused <ids>`, `--verdict <PASS or FAIL>` | 0 with phase `run`, `backlog` or `done`. 1 on a stop |
| `--stop` | `--run <run-id>`, `--reason <critical-question, push-refused or other>`, `--detail <one line>` | 0. 1 on an ended run |
| `--status` | `--run <run-id>`, or no flag to list every run | 0. 2 on a bad state file |
| `--land` | `--run <run-id>` | The manual route: the person runs it to land a run that the script did not. 0 on every outcome, a refused push included. 1 before phase `done`. 2 on a bad state file |

The backlog loop, not this handler, calls `--loop-candidate`. Exit 2 means the state file is missing or invalid, and the script wrote nothing. Treat exit 2 as a stop: report it with the state path and end the turn.

---

## Start Turn

Step 0.1 of `handlers/run.md` sends a `--auto-run` start here, before Step 0.2.

1. Resolve the plan's Master Plan from the `@file` argument. An Orchestration argument resolves to the Master Plan of its plan.
2. Run `auto_run.py --init --plan <Master Plan>`, with `--max-sessions <n>` and `--max-items <n>` when the person passed them. The defaults are 10 sessions and 20 filed items. Add `--prompts-denied` when the session's tool list holds no `EnterPlanMode`. A name in the deferred-tools list counts as present. A session started with `permissions.denyInsteadOfPrompting` set offers no plan-mode tools.
3. Print every warning line and every NOTE line the script printed, such as a missing allow rule for the plan-build tool or a missing `permissions.denyInsteadOfPrompting` key. The launch line that sets the key is under "Guards in an Auto-Run Turn" in `references/auto-run.md`.
4. End the turn. Its last line is the marker line, copied verbatim.

The start turn reads no session file, writes no Recovery file and dispatches nothing. On exit 1 with `open-run-exists`, print the resume command the script printed and end the turn. That refusal writes no state.

---

## Entry

The hooks module starts each working turn with `run --auto-resume <run-id>`. Step 0.1 of `handlers/run.md` sends it here.

1. Run `auto_run.py --enter --run <run-id>`. In a worktree, give every `--run` the state path of the last marker line, so the run keeps one state file.
2. **Exit 0 with phase `run`.** The output names the Orchestration file, the owner token `auto-run:<run-id>`, a resume value, the attempt number, a Filing line, `Filing: done` or `Filing: pending`, and any loop candidates, which heading "Filing" takes. Run Phase 0 of `handlers/run.md` from Step 0.2, with that Orchestration file as the session argument, and then Phase 1, with these four changes:
   - **Worktree, before the first edit.** `claude --bg` refuses an edit in the shared checkout. Before the Step 1.1g write, run `python -B {plugin_root}/scripts/worktree_seed.py`. When it prints `not a linked git worktree`, call `EnterWorktree` and run it there again, with `--project-root` for a project in a subfolder. It copies an uncommitted planwise folder. On any other exit 1, or an exit 1 of the second run, print its line and stop with `--stop --reason other` and the main `--config`. Run every later command in the worktree, because the land pushes its branch.
   - **Step 1.1g.** An `**Orchestrator:**` line that holds this run's owner token takes over: write the token as your `**Orchestrator:**` line, with a Change Log row. A line that holds any other token is foreign. Stop the run with `--stop --reason other`.
   - **Step 1.2a.** A structural finding stops the run with `--stop --reason other`. Never choose Option A or Option B alone.
   - **Step 1.3.** Exit 0 of `--enter` is the approval. Ask nothing. When the resume value is `yes` and the Recovery file holds a `## Session Boundary Note`, read it and continue from its Next Dispatch line. With no `## Session Boundary Note`, as after a plain stop, continue from the Recovery task table.
3. **Exit 4.** Follow heading "Backlog-Phase Commit" below.
4. **Exit 1.** With a marker line, the script recorded a stop: print its lines and end the turn on its marker line. With no marker line, `--enter` met an error and recorded no stop: print its error line and the state path, and end the turn.
5. **Exit 0 with phase `done`.** The plan is complete. Print the script's lines, the land line included, and end the turn on its marker line. Starting the run with `context.auto_run_land` on is the authorization to land. With the key off, or on a `skipped` or `refused` land, the person lands the branch by hand with `--land`.
A re-entry after a stop keeps the attempt while "Boundary" has not closed it. `--enter` checks the open attempt of the current session before it resolves a next session, so a re-entry after the closeout marked the plan row COMPLETE resumes the attempt, not the next session. It prints the same attempt number and keeps the backlog snapshot and the admitted count. The attempt keeps its candidates file, and items filed before the stop are still filed at its boundary. A checkpoint resume keeps all of these too. Only a boundary with outcome COMPLETE or INCOMPLETE closes an attempt.

---

## Backlog-Phase Commit

`--enter` exits 4 when paths from a finished backlog phase are still uncommitted. It lists the paths and writes no state.

1. Run `/code-review` on the listed paths.
2. Commit exactly the listed paths with one by-path commit (`git commit -m <message> -- <paths>`), and push.
3. Run `--enter` again.

A push refusal here stops the run with `--stop --reason push-refused`. Never commit a path the script did not list.

---

## Question and Stop Sites

Every site below has one disposition in an auto run. Each row of `references/auto-run.md` heading "Dispositions" maps to one of them.

| Site in `handlers/run.md` | Disposition in an auto run |
|---|---|
| Index shape gate, Step 0.2 producers gate, Step 0.3 plan status | Stop (`--stop --reason other`) |
| Step 1.1g live orchestrator | A matching owner token takes over. A foreign token stops |
| Step 1.2a structural finding | Stop |
| Step 1.3 ready to proceed | `--enter` exit 0 is the approval |
| Step 3.1 user-action gate, Phase 4 session-end gate, token mismatch, `/code-review ultra` owed | Stop |
| Step 3.2a permission denial | Candidate, then continue with independent tasks |
| Step 3.4 BLOCKED task | Candidate, then continue with independent tasks. The session closes INCOMPLETE |
| Step 3.5 checkpoint trip | Close with outcome CHECKPOINT |
| Step 4.0 prior-sprint guard exit 1 | Stop |
| Step 4.2 lessons question | Existing default: No |
| Step 4.2 session scripts | Capture by the "Session-script capture" row of `references/auto-mode-policy.md`. Ask nothing and file nothing |
| Step 4.2.1 release review denied or failed | Candidate, then continue |
| Step 4.3 closeout refusal after one repair | Stop (`--stop --reason other`). Filing has run, so it adds no candidate |
| Step 4.5 push refused | Stop (`--stop --reason push-refused`) |

`handlers/run.md` sends an auto run here from eleven hook sites. Each hook is one line behind the condition "In an auto run":

| Hook site | Heading of this file |
|---|---|
| Step 0.1 Parse Arguments | "Start Turn" or "Entry" |
| Step 1.1g Live-Orchestrator Check | "Entry" |
| Step 1.3 ACT | "Entry" |
| Step 3.2a Handle Permission Denial | "Question and Stop Sites" and "Capture" |
| Step 3.3 Post-Task Update | "Capture" |
| Step 3.4 Handle Task Failure | "Capture" and "Outcomes" |
| Step 3.5 Session-Length Checkpoint | "Outcomes" |
| Step 4.2.1 Release Review | "Filing" |
| The filing step, after Step 4.2 and before Step 4.3 | "Filing" |
| Step 4.5 Git Commit, the include list | "Filing" |
| Step 4.6 Output Completion | "Boundary" |

**A refused tool call is filed with an open question.** A permission denial at Step 3.2a writes its applied-versus-denied list to Recovery, as Step 3.2a directs, and then files a candidate. The candidate's claim names the denied tool and target. The author files it with `refined: false` and an unanswered question, so the backlog loop never selects it, and no loop item grants itself a permission. The session continues with the tasks that do not depend on the denied write. A refused edit whose text names `EnterWorktree` is neither a stop nor a candidate: call `EnterWorktree`, and retry the edit once.

---

## Capture

Capture runs only in an auto run. The candidate block, its seven fields and its `label:` first line are defined in `references/auto-run.md` heading "Candidate Block". Classify each finding by heading "Dispositions" of the same file: a bug or a deterministic error is a candidate, and a transient error is retried and reported only.

1. The orchestrator appends candidate blocks to `Outputs/{Abbrev}-S{XX}-{YY}-Candidates-{n}.md` in the session folder, where `{n}` is the attempt number that `--enter` printed. A checkpoint resume keeps its attempt number, so it keeps writing the same file. The orchestrator writes candidates at Step 3.2a, Step 3.3, Step 3.4, Step 4.2.1 and at a Phase 4 script that fails twice before Step 4.2a. A Phase 4 failure after Step 4.2a adds no candidate, because filing has run: stop the run with `--stop --reason other`. The one exception is a refused push at Step 4.5, which stops with `--stop --reason push-refused`.
2. A task-runner returns one `CANDIDATE:` bullet in its status block. The bullet names the runner's own per-task candidates file. At Step 3.3, append that file's blocks to this attempt's candidates file.
3. Set `blocks-session: yes` only when the finding stops a task of this session from completing.
4. Never open another line of the candidates file with `label:`. The script counts those lines as candidates.
5. In the backlog phase, the loop records each finding with `auto_run.py --loop-candidate` and these flags: `--run <run-id>`, `--label <label>`, `--class <bug or error>`, `--claim <claim>` and `--source <source item or file>`. The claim of a refused tool call starts `Refused tool call:` and names the tool and target. The orchestrator writes no candidates file in that phase.

---

## Filing

One closeout step files every candidate of the session once. It runs after Step 4.2 and before Step 4.3. It skips on outcome CHECKPOINT, and it skips when this attempt's candidates file holds no block. It also skips when `--enter` printed `Filing: done`: this attempt's filing ran before a stop, so it runs once only.

1. Count the candidate blocks. When `--enter` printed loop candidates and the count is above the `free item slots` number, take printed loop blocks out of the file until it fits. Run `auto_run.py --admit --run <run-id> --count <n>`. Exit 1 with a marker line is a cap stop: end the turn on that marker line. Exit 1 with no marker line is an error: print its error line and the state path, and end the turn.
2. Run the filing path of `references/backlog-creation-process.md` heading "Filing path", with the candidates as its candidate blocks. Name a scratch hand-over directory outside the backlog folder.
3. Take the unattended branch of `references/backlog-creation-process.md` heading "The QUESTIONS round-trip". Ask nothing. Each planner question reaches the item as an unanswered block, and the item stays `refined: false`.
4. Each filed item names the session id that found it. `--boundary` refuses an item that does not.
5. Keep `{handover_dir}/preflight.md` until "Boundary" has run. It is the fact sheet that `--boundary --factsheet` reads.
6. Record the filed ids for Step 4.5. Add this attempt's candidates file and each filed item file to the include list of the Step 4.5 commit.

The backlog phase of the run files nothing. The loop records its own findings with `--loop-candidate`, and the next session files them. `--enter` prints each one that no session filed as a block under its `Loop candidates:` line. Add each printed block to this attempt's candidates file after Step 1.3, before the first dispatch:

- Copy the `label:` line verbatim, because `--boundary` marks a loop candidate as filed by it. Add the `paths:` and `acceptance:` lines. Skip a block whose label the file already holds.
- A claim that starts `Refused tool call:` gets an open question and its filed id goes to `--refused`, as for a denial of this session.
- The next `--enter` prints a block that item 1 took out again. A run that ends first names each one in its stop summary.

---

## Outcomes

A session closes with one of three outcomes:

- **COMPLETE.** Steps 4.3 to 4.5 run as in a normal run. The resolver names the next session.
- **INCOMPLETE.** A task is BLOCKED. An open `session end` gate stops the run first, as "Question and Stop Sites" says. Otherwise the session skips Step 4.2.1 and Step 4.3. It writes the Recovery `## Session Boundary Note`, commits its work at Step 4.5 and runs "Boundary" with `--outcome=INCOMPLETE`. The run re-enters the same session after the loop. A second INCOMPLETE of the same session stops the run.
- **CHECKPOINT.** The session-length checkpoint of Step 3.5 tripped. The session writes the Boundary Note and runs "Boundary" with `--outcome=CHECKPOINT`. The module compacts and resumes the same session. A checkpoint is not an attempt, and it files nothing. The resume keeps the attempt, with its number, its backlog snapshot and its admitted count.

---

## Boundary

Step 4.6 of `handlers/run.md` ends every working turn here.

1. Run `auto_run.py --boundary --run <run-id> --outcome=<outcome> --candidates-file <this attempt's candidates file>`.
2. Add `--factsheet <preflight fact sheet>` only when heading "Filing" wrote the fact sheet. Filing skips when the candidates file holds no block, and the script refuses a fact-sheet path that does not exist.
3. Add `--blocking <ids>` when a candidate carried `blocks-session: yes`. Map each such candidate to the id the author filed for it, and pass those ids comma-separated. The script never reads `blocks-session:` from the candidates file.
4. Add `--verdict PASS` or `--verdict FAIL` when the session wrote a verification report. Copy the value of its `**Verdict:**` line.
5. Add `--refused <ids>` when a candidate came from a refused tool call. Map each one to the id the author filed for it, as for `--blocking`. A run that assumes answers never assumes these.
6. Print the closing Orchestration file and the filed ids.
7. When the script printed phase `done`, the last commit and its push are done. Print the land line the script printed. It pushed the branch onto the default branch of `origin` only as a fast-forward, with `context.auto_run_land` on. On a refusal it printed the branch and the merge command.
8. End the turn. Its last line is the marker line the last script call printed, copied verbatim.

The script checks that the candidates equal the filed ids plus the retired labels. A retired label is a fact-sheet block whose disposition is `RESOLVED` or `DUPLICATE`. With filed ids, the script starts the backlog loop and prints phase `backlog`. With none, it resolves the next session and prints phase `run`. A plan with no open session ends with exit 0 and phase `done`.

`--boundary` may run again after `candidate-count-mismatch`, `filed-item-names-no-session` or `loop-start-failed`. Repair the input the refusal names, then run it once more. A `loop-start-failed` refusal has already counted the session's close, so the retry counts it once, also after an `--enter` that resumed the attempt.

---

## Stop

The script enforces most stops. `references/auto-run.md` heading "Stop Conditions" lists each literal and its enforcing subcommand. The handler runs `--stop` itself in three cases:

1. **A critical question.** Run `--stop --reason critical-question --detail <the question in one line>`. Never ask it.
2. **A refused push** at Step 4.5. Run `--stop --reason push-refused --detail <the refusal line>`.
3. **Any other stop site** of the table in heading "Question and Stop Sites". Run `--stop --reason other --detail <the site and its finding>`.

Print the stop summary the script prints. It names the state file and `Resume: /planwise run --auto-resume <run-id>`. End the turn on the marker line. A halted loop item takes the default Skip, and the run continues.

---

## Without the Hooks Module

The hooks module compacts and starts each next turn. Without it, a turn ends on the marker line and nothing starts the next one. The run state stays valid.

- The person resumes the run by hand with `/planwise run --auto-resume <run-id>`. Every stop summary and every `--init` refusal prints that command.
- `--status --run <run-id>` prints the run in plain lines and never prints a marker.
- Every rule of this file still holds. No question waits for an answer, a critical question stops through `--stop`, and the state file is changed only through the script.
