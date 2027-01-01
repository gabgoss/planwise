---
description: Auto run of /planwise run — the shared definitions, the disposition of each finding, the candidate block, the run state file, the marker line and the stop conditions
consult-when: A session runs under `/planwise run --auto-run` — classify a finding, write a candidate block, read the run state or the marker, or name the writer that enforces a stop
---

# Auto Run

**Purpose:** Hold what the run handler, the orchestrator and every task-runner share during an auto run. An auto run is started by `/planwise run @<file> --auto-run`. It runs a plan session after session with no person present. The script `scripts/auto_run.py` writes the run state, and the hooks module compacts and starts each next turn.

A normal `/planwise run` does not change. Read this file on demand, when a session runs in an auto run.

---

## Definitions

- **Bug:** wrong behavior in the project's code that the session found or caused. Examples are a failing test, wrong output and a crash.
- **Error:** a failure of the session's own process. Examples are a script or gate that exits non-zero, a refused tool call, an environment fault and a task that returns BLOCKED.
- **Lesson:** a reusable insight about how to work. A bug or an error is never a lesson. A bug may also produce a lesson, but the backlog item carries the fix.
- **Auto run:** Auto Mode plus session chaining. Every convenience default of [auto-mode-policy.md](auto-mode-policy.md) applies, including its auto-run rows in the Inference Defaults table. A critical question stops the run.

---

## Dispositions

Each class of finding has one disposition.

| Class | Example | Disposition |
|---|---|---|
| Bug | failing test, crash, wrong output | File a candidate |
| Deterministic error | script exit non-zero after one retry, import error, BLOCKED task | File a candidate |
| Transient error | network failure, timeout, file lock, stalled runner | Retry by the existing rules, then report only |
| Transient error that survives its retry | second timeout on the same call | Treat as a deterministic error |
| Refused tool call | permission denial on a write | File a candidate that carries an open question |
| Session cannot start | unfilled session, structural finding, foreign owner token | Stop the run and report only |
| User-action gate | `GATE_PENDING`, `/code-review ultra` owed | Stop the run and report only |
| Release review that its script skips | the Master Plan names no requirements file | Write the reason into the Summary and report only |
| Advisory question | lessons prompt, session-script classification | Take the documented default |

A candidate with an open question is filed with `refined: false`. By default the backlog loop excludes such an item. With `context.auto_run_questions` set to `assume`, the script answers each question that names a recommended option, except for the ids that `--boundary --refused` names. A refused tool call is never assumed, so no loop item ever grants itself a permission.

---

## Candidate Block

The orchestrator appends candidate blocks to `Outputs/{Abbrev}-S{XX}-{YY}-Candidates-{n}.md` in the session folder, where `{n}` is the attempt number that `--enter` prints. A task-runner returns one `CANDIDATE:` bullet that names its own per-task candidates file. Each block holds seven fields, and the `label:` line opens it:

```
- label: {short label}
  class: {bug|error}
  claim: {one sentence: what is wrong}
  paths: {the cited paths}
  acceptance: {the acceptance criteria}
  source: {Orchestration file} {task id}
  blocks-session: {yes|no}
```

> [!constraint] The `label:` line opens every block
> `auto_run.py --boundary` counts the candidates as the lines that open with `label:`. An optional `- ` or `* ` bullet and `**` around the key are allowed, and case does not matter. No other line of the file may open that way.
>
> WRONG — the label sits in a heading, so the script counts no candidate:
> ```
> ### Candidate: {short label}
> class: bug
> ```
> CORRECT — the block opens with its `label:` line:
> ```
> - label: {short label}
>   class: bug
> ```

The script reads three input shapes at the session boundary, exactly as follows:

| Input | Flag | Shape the script reads |
|---|---|---|
| Candidates file | `--candidates-file` | The count of lines that open with `label:`. It must equal the filed ids plus the retired labels |
| Preflight fact sheet | `--factsheet` | Blocks of `KEY: value` lines, each opened by a `### {label}` heading, the form the preflight agent writes, or by a `LABEL:` line. The script reads `DISPOSITION:` and `EVIDENCE:` from each block. A `RESOLVED` or `DUPLICATE` disposition retires the label |
| Blocking ids | `--blocking` | Comma-separated filed ids whose candidate carried `blocks-session: yes` |

The script does not read the `blocks-session:` line from the candidates file. The run handler maps each `yes` candidate to its filed id and passes the ids with `--boundary --blocking <ids>`.

**Filing.** One closeout step files every candidate once, after Step 4.2 and before Step 4.3 of the run handler. It runs the filing path of [backlog-creation-process.md](backlog-creation-process.md), heading "Filing path", with the unattended branch of its heading "The QUESTIONS round-trip". `auto_run.py --admit --count <n>` checks the item caps before the author dispatch. The step skips when `--enter` printed `Filing: done`, so a resume after a stop never files twice. Each filed item names the session id that found it, and `--boundary` refuses a filed item that does not.

**Release review.** The session that closes the last open session of the plan also files the gaps of the release review. `release_review.py check` prints them as candidate blocks, with the labels `release-review-requirement-{n}` and `release-review-remaining-{k}`. Their `source:` line holds the Orchestration file and the session id, because no task found them. [release-review.md](release-review.md), heading "In an Auto Run", counts the free slots, so that the review never reaches an item cap. A gap with a `release-review-` label that an open item of the run already covers stops nothing: it counts as retired, because no fix of that item failed. A gap is never a lesson, and it never changes the outcome of the session.

**Backlog phase.** The backlog loop of an auto run files nothing. It records each candidate it finds with `auto_run.py --loop-candidate`.

---

## Script Interface

Call the script as `python -B {plugin_root}/scripts/auto_run.py [--config PATH] <one subcommand> [flags]`. Each call prints short lines, then one final single-line JSON object.

| Subcommand | Job | Exit codes |
|---|---|---|
| `--init` | Create the run, resolve the first session, print the preflight warnings and the marker | 0; 1 on an open run for the plan, a plan with no open session or an unscaffolded first session |
| `--enter` | Reconcile a finished loop, check the caps, resume the current session's open attempt or open a new attempt with a backlog snapshot, issue the owner token, print `Filing: done` or `Filing: pending` | 0, also on a finished run with phase `done`; 1 with a marker on a stop; 1 with no marker on an error such as an unfinished loop; 2; 4 on uncommitted paths after a backlog phase |
| `--admit` | Check the item caps before the author dispatch | 0; 1 on a stop |
| `--boundary` | Close a session with `--outcome <outcome>`, check counts and provenance, start the loop, print the marker | 0 with phase `run`, `backlog` or `done`; 1 on a stop |
| `--loop-candidate` | Record a candidate found during the backlog phase | 0; 1 outside phase `backlog` |
| `--stop` | Record a stop reason and print the stop summary and the marker | 0; 1 on an ended run |
| `--status` | Print one run, or list every run, in plain lines | 0; 2 |
| `--land` | The manual route. At phase `done`, push the working directory's branch onto the default branch of `origin`, fast-forward only, and print the marker. It ignores `context.auto_run_land` | 0 on every outcome; 1 before phase `done`, with nothing written; 2 |

Exit 2 means the state file is missing, cannot be read, is not valid JSON, has the wrong `schema_version`, lacks a required key or holds an unknown phase. The script writes nothing on exit 2. A refused write, or an unreadable file other than the state file, exits 1 with an `error` line. A refused save leaves the state file's bytes as they were.

The outcome of a session is `COMPLETE`, `INCOMPLETE` or `CHECKPOINT`. An attempt of a session is open when the history holds an `--enter` row of the session after the last `--boundary` row that closed it with `COMPLETE` or `INCOMPLETE`. A stop and a checkpoint never close it.

- **The open attempt before the resolver.** `--enter` checks the open attempt of the current session before it resolves a next session. An open attempt resumes with no resolver call and no plan-complete check, so a closeout that marked the plan row COMPLETE before a refused push still files the attempt's items.
- **What a resume keeps.** A re-entry after a stop keeps the attempt while no `--boundary` has closed it: the same number, backlog snapshot and admitted count. The history row reads `<session> resume attempt <n>`. A checkpoint takes back the attempt that `--enter` counted and files nothing, and the resume after it adds that attempt back.
- **The Filing line.** `--enter` prints `Filing: done` when an `--admit` row of the session follows the attempt's opening row, and `Filing: pending` otherwise. The JSON line carries `filing`. The run handler skips its filing step on `Filing: done`.
- **A close counted once.** A `--boundary` that stops on `loop-start-failed`, or on a later stop such as `plan-awaiting-user-action`, has already added the close to `sessions_closed` or `incomplete`. A retry with the same outcome adds 0, also after an `--enter` that resumed the attempt. One case adds 1: an `INCOMPLETE` behind a counted `INCOMPLETE` whose stop was not `loop-start-failed`, because the session ran again. A retry with the other outcome takes the earlier count back and adds 1 to its own counter. The stop row's detail ends `(counted <outcome>)`, and a row without that ending counts once and moves nothing. The script reads this from the attempt's history, not from the stop record that `--enter` clears.
- **A finished run and an error.** `--enter` on a finished run exits 0, prints the marker with phase `done` and writes nothing. Exit 1 with a marker is a stop. Exit 1 with no marker is an error that recorded no stop, and the hooks module's resume line covers the hand resume.

`--enter` issues the owner token `auto-run:<run-id>` for the Recovery `**Orchestrator:**` line.

---

## State File

`scripts/auto_run.py` is the only writer of `{plans_dir}/Plan-Runs/<run-id>.json`. The folder holds `.json` files only. The run id is the file stem, `YYYYMMDD-HHMMSS`, claimed by an exclusive create. The script writes a temporary file beside it and then replaces the file.

| Key | Shape |
|---|---|
| `schema_version` | 1 |
| `run_id`, `plan`, `created`, `ended` | strings. `plan` is project-relative. `ended` is null while the run is live |
| `phase` | `run`, `backlog`, `done` or `stopped` |
| `seq` | an integer equal to the length of `history` |
| `caps` | `source`: `--max-sessions`, or `config` while the run follows the config keys. `max_sessions`: the number that the flag gave, or the cap at the start, which counts only for an older version. `max_items` (default 20) |
| `counters` | `sessions_closed`, `items_filed`, `items_closed` |
| `current` | `session`, `orchestration`, `owner_token`, `backlog_snapshot` (an id list), `loop_run`, `next` |
| `sessions` by id | `attempts`, `incomplete`, `outcome`, `candidates`, `admitted`, `filed`, `retired`, `loop_run`, and `verdict` once a `--boundary --verdict` gave one |
| `items` by id | `session`, `blocks_session`, `loop_outcome`, `loop_run`, `closed`, `repeats`, and `assumed` (the labels of the answers the script assumed) when it assumed any |
| `loop_candidates` | rows of `at`, `label`, `class`, `claim`, `source`, `loop_run` |
| `stop` | null, or `reason`, `detail`, `subcommand`, `at`. A plan-complete end adds `open_items` and `last_verdict` |
| `last_verdict` | `PASS` or `FAIL`, the last verdict a `--boundary` recorded. Absent before the first one |
| `plan_size` | null, or the plan size record of the build manifest, such as `sessions`, `tasks` and `route` |
| `git_baseline` | each dirty path with the digest of its bytes, as the tree stood at `--init` or when the last backlog loop started |
| `config_baseline` | the digest of `config.yaml` without its session-cap keys, taken with `git_baseline` |
| `history` | rows of `at`, `event`, `detail`, one row per writing subcommand |

Every key is required with its type, except `ended`, `stop`, `last_verdict`, `plan_size`, `git_baseline` and `config_baseline`. A state file without a `git_baseline` counts every dirty path as new.

---

## Marker Line

Only the script prints the marker. It is the last text line before the JSON line:

```
PLANWISE AUTO RUN: run=<run-id> seq=<n> phase=<run|backlog|done|stopped> state=<absolute path>
```

- `--init`, `--boundary`, `--stop` and `--land` print it. Every refusal on a live run prints it too, and so does `--enter` on a plan-complete end or a finished run.
- `seq` is the length of `history` after this call's row.
- `state` is the absolute path of the state file, with forward slashes.
- `--status` never prints a marker line.

The hooks module reads the marker from the final line of a turn only. Phase `run` or `backlog` schedules the next turn. Phase `done` or `stopped` ends the run. Never print the marker by hand, and never quote it as the last line of a turn.

---

## Stop Conditions

Each stop prints `STOPPED: <literal>: <detail>`, the state file, `Resume: /planwise run --auto-resume <run-id>` and the marker. The JSON line carries `stop`, `error` and `resume`.

| Stop | Literal | Enforced by |
|---|---|---|
| Plan COMPLETE | `plan-complete` | `--boundary` and `--enter`, exit 0 with phase `done` |
| Plan COMPLETE with open items or a FAIL verdict | `plan-complete-open-items` | `--boundary` and `--enter`, exit 0 with phase `done` |
| Plan awaiting a user action | `plan-awaiting-user-action` | `--boundary`, exit 1 |
| Next session not scaffolded | `next-session-unscaffolded` | `--boundary`, exit 1 |
| Session cap reached | `session-cap-reached` | `--enter`, exit 1 |
| Item cap reached | `item-cap-reached` | `--enter` and `--admit`, exit 1 |
| More than 8 items in one session | `session-item-cap-reached` | `--admit`, exit 1 |
| Same session INCOMPLETE twice | `session-incomplete-twice` | `--boundary`, exit 1 |
| Same item failing twice: a DUPLICATE of an open item this run filed, except a gap with a `release-review-` label | `item-failed-twice` | `--boundary`, exit 1 |
| Blocking item left open by the loop | `blocking-item-open` | `--enter`, exit 1 |
| Filed item holds an unanswered question, with `context.auto_run_questions` set to `stop` | `unanswered-question` | `--boundary`, exit 1 |
| Critical question | `critical-question` | the hooks module's deny, then `--stop`, exit 0 |
| Push refused | `push-refused` | `--stop` from Step 4.5, exit 0 |
| Turn ends without a marker | none | the hooks module's resume line |

**The plan-complete end is not a refusal.** It is the normal end of a run. Both `--boundary` and `--enter` record a `plan-complete` stop, set phase `done`, print the marker and exit 0. The end reads the run's own record. A filed item that is still open, or a last verdict of FAIL, records `plan-complete-open-items` instead. Both ends store the open item ids and the last verdict in the stop record, and the stop summary names each open item and the verdict.

The script also refuses five cases that are not stops of the run:

| Refusal | Literal | Subcommand and exit |
|---|---|---|
| Candidates differ from filed plus retired | `candidate-count-mismatch` | `--boundary`, exit 1 |
| A filed item does not name its session | `filed-item-names-no-session` | `--boundary`, exit 1 |
| The loop child failed for another reason | `loop-start-failed` | `--boundary`, exit 1 |
| An open run exists for the plan | `open-run-exists` | `--init`, exit 1, no state written |
| Uncommitted paths after a backlog phase. The `config.yaml` that the run reads its cap from is not one when only the two session-cap keys changed, and `--enter` prints a line that names it | `backlog-phase-uncommitted` | `--enter`, exit 4, no state written |

`--boundary` may run again after `candidate-count-mismatch`, `filed-item-names-no-session` or `loop-start-failed`. A halted loop item takes the default Skip, and the run continues.

### Guards in an Auto-Run Turn

Start an unattended auto run with this launch line. `<settings file>` names a JSON file that holds `{"permissions": {"denyInsteadOfPrompting": true}}`:

```
claude --bg --permission-mode auto --model <launch_model> --effort <launch_effort> --settings <settings file> "/planwise run @<file> --auto-run"
```

- **Model and effort** come from the config keys `context.launch_model` (default `opus`) and `context.launch_effort` (default `high`). The effort is one of `low`, `medium`, `high`, `xhigh` or `max`. `--init` prints this line with both values filled in, and `/planwise doctor` reports a value the line cannot use.
- **Landing** is set by the config key `context.auto_run_land` (default `on`). With the key on, starting the run is the authorization to land. The script lands the branch when the run reaches phase `done`. With the key off, or with a value that is neither `on` nor `off`, it pushes nothing. `--init` prints the key's value.
- **The session cap** is set by two config keys. `context.auto_run_session_cap` (default `on`) switches it, and `off` removes the limit. Any other value reads as `on`. `context.auto_run_max_sessions` (default 10) is the cap as a whole number. A value that is no number or is below 1 reads as 10. `--init` prints the cap and its source.
- **A run that stopped at the session cap** goes on after a change of these keys, because `--enter` reads them again. The run reads the `config.yaml` of the checkout that holds its state file, also while its sessions work in a git worktree, and the stop detail names that file. For a plans folder outside the checkouts it reads the `config.yaml` of the main checkout. When it cannot read that file, `--enter` exits 1 with no marker and changes nothing. A state file of an older version that holds the default of 10 follows the keys too, and `--enter` prints a line when the keys give another cap. `--max-sessions <n>` on `--init` or `--enter` sets the cap of that run instead, and the config then no longer applies to it. To raise such a cap, resume with `/planwise run --auto-resume <run-id> --max-sessions <n>`.
- **Unattended questions** are set by the config key `context.auto_run_questions` (default `leave-open`). The value `leave-open` files the item with its question open, and the loop excludes it. The value `stop` ends the run at `--boundary` with the stop `unanswered-question`, and names each item. The value `assume` writes the recommended option of each question that names one as an answer that starts with `Assumed:`. It leaves any other question open and prints a `Not assumed:` line. Any other value reads as `leave-open`. `--init` prints the key's value.

- **Auto mode** approves the work, the calls of a workflow's agents included. It also decides a workflow launch. The hooks module answers only the launch of the plugin's own plan-bodies workflow, and that answer does not count where the built-in guard `cc-plugin-sec-default` loads. Pass `--permission-mode auto` where the project's settings set another default mode. Without auto mode, the allow rule `Workflow(planwise:plan-bodies)` in `permissions.allow` lets that launch through there. The rule needs the plugin-qualified name.
- **The key `permissions.denyInsteadOfPrompting`** makes the host deny whatever would still open a prompt, so no call waits for an answer. Only user settings, managed settings and `--settings` can set it. A project settings file cannot.
- **With the key on**, the host offers no question tool and no plan-mode tools. A step that would ask takes its documented default.
- **Under `claude --bg`**, the host makes the session work in a git worktree. The run calls `EnterWorktree` before its first edit, because the host refuses an edit in the shared checkout. The run commits and pushes that worktree's branch, not the default branch. When the run moves to phase `done`, the script lands the branch with `context.auto_run_land` on: it pushes the branch onto the default branch of `origin` when that is a fast-forward. It pushes nothing when the key is off, when the run ended for another reason than a complete plan, when the working directory's `origin` differs from the project's, or when an earlier land of the run landed. It never forces a push and never touches the local default-branch checkout. A refused push leaves the default branch where it was, and the script prints the branch and the `git merge <branch>` command to run next. Every outcome, `disabled` included, is a `land` row in the state file's history. The person runs `--land` to land by hand.

Measured once on Claude Code 2.1.340: with this line, no prompt waited, from the main loop or from a background subagent that outlived its turn. A full two-session run with one backlog phase then ran to its end with every tool call answered.

Measured once on Claude Code 2.1.358, with Claude Code's built-in guard `cc-plugin-sec-default` loaded and again without it. The host's debug log says that the guard loads with managed settings or under a Team or Enterprise login. The measured sessions loaded it through managed settings passed at launch. A probe plugin with the same hook shapes gave the results, and planwise itself gave those of its `classic.SubagentStop`, `classic.Stop` and `classic.SessionEnd` hooks and of the allow rule for its workflow. With the guard loaded:

- **A workflow launch.** The hook's approval ran, and the guard set it aside. In default mode the permission prompt waited. In auto mode the launch went through.
- **An allow rule by name.** In default mode with the key `permissions.denyInsteadOfPrompting` set, planwise's plan-bodies workflow launched with the rule `Workflow(planwise:plan-bodies)`, with `Workflow(*)`, and with a bare `Workflow`. The host denied the launch with `Workflow(planwise:*)`, and with no rule.
- **The key `permissions.denyInsteadOfPrompting`.** It held. Under `claude --bg` a call that needs approval waited at its prompt without the key. With the key the host denied it, and the denial names the setting.
- **A hook on `classic.PermissionRequest` or `classic.SubagentStop`.** The host skipped it, so its deny or its block did not happen.
- **The module's hooks on `classic.Stop` and `classic.SessionEnd`.** The host skipped both. The module then has no list of the running background commands at a turn end. A plan chain may print its resume line while one still runs. The module's cleanup at the session end does not run. Its hook on `classic.PostToolUse` was not measured.
- **A deny from a hook on `tool.call`.** It held.

The transcript of an interactive session shows the first two lines of this block. The debug log holds the third for a skipped hook:

```
cc-plugin-sec-default: The permission prompt stands over <plugin>'s answer on this Workflow call (allowModsToOverrideDenyRules)
<plugin>: its classic.PermissionRequest hook was skipped. "cc-plugin-sec-default" runs first and sent the event on past it.
<plugin>: classic.SubagentStop bypassed by cc-plugin-sec-default (tier user); beneath runs
```

So where the guard loads, the agent guard does not check a task-runner that stops unfinished, at either value of `agent_guard`. With `deny`, its refusals of a Bash verb and of a background spawn use `tool.call`, so they hold.

These guard branches are live under `claude --bg`, and the hooks module uses each one:

- **Session boundary.** The loop boundary compacts and starts the next turn under `claude --bg`, as it does in the terminal.
- **Question deny.** In an auto-run turn, the hook on the question tool returns a deny with the gate text. The model receives it as an error, and the critical question stops the run through `--stop`.
- **Permission deny.** In an auto-run turn, the permission-request hook denies a tool call that the plan did not allow. The denial reaches the session as a refused tool call, which files a candidate. The hook's deny holds only inside that turn. The key on the launch line covers a subagent that outlives the turn. Where the guard `cc-plugin-sec-default` loads, the host skips this hook, and only the key denies a prompt.
- **Typed takeover.** A message the person types, or sends by Remote Control, in an auto-run turn takes that turn over. Its question, permission prompts and plan dialogs then reach the person, and the module logs the resume line.
- **Unmatched permission hook.** The plugin validator accepts the permission-request hook with no matcher.

`--init` warns when no allow rule for `mcp__planwise__build_plan` exists in the user, project or local settings. With `context.plan_authoring` at `workflow`, it also warns when none of them holds the allow rule `Workflow(planwise:plan-bodies)` or one that allows every workflow. That rule matters only where the guard `cc-plugin-sec-default` loads and the run does not start in auto mode. When `permissions.deny` or `permissions.ask` of one of these files holds such an entry, `--init` names the file and the entry instead, because no allow rule overrides either one. With the deny rule the plan's sessions take the per-session dispatches. In a `claude --bg` worktree, a rule counts from the user settings, from the local settings, which the host copies there, or from a committed project settings file. It also warns, naming the file, when the user settings file does not set `permissions.denyInsteadOfPrompting` to `true`. That file sits under `CLAUDE_CONFIG_DIR` when it is set. The handler passes `--prompts-denied` when the session offers no plan-mode tools, as a `--settings` launch with the key does. `--init` then prints a NOTE line in place of the warning. The NOTE names the same file and keeps the launch line, because the flag rests on the model's reading of its own tool list. It also warns when the project's path holds a `.claude` folder: the host protects that folder, no allow rule pre-approves an edit there, and an unattended run may stop at its first plan-file edit. A `.claude/worktrees` folder, where the host puts a `claude --bg` worktree, does not count. The script reads these files and never writes them.

**A plan chain start.** An unattended plan chain starts from `/planwise plan`, not from this line. Its launch line is `claude --bg --permission-mode auto --model <launch_model> --effort <launch_effort> --settings <settings file> "/planwise plan <input>"`, and its settings file holds the key `permissions.denyInsteadOfPrompting` only where the guard `cc-plugin-sec-default` loads. That key removes the question tool and the plan-mode tools from the session's tool list, and the chain's design turn uses the plan-mode tools when it has them. The chain hands off to this run through `--init`, and passes `--prompts-denied` only when the session offers no plan-mode tools. With the plan-mode tools present, the deny-key warning prints and stops nothing. With the key set, the chain designs without plan mode, and no prompt waits. The chain launches the plan-bodies workflow before that hand-off, so `plan_chain.py --init` prints the warning about the workflow rule too. The chain's own guards are in [plan-chain.md](plan-chain.md), under the heading "Guards in a Chain Turn".
