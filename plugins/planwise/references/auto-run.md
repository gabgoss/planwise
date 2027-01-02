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
- **Auto run:** Auto Mode plus session chaining. Every convenience default of [auto-mode-policy.md](auto-mode-policy.md) applies, including its auto-run rows in the Inference Defaults table. While `context.auto_run_decisions` reads `recommend`, a critical question is settled or parked, by the heading "Real User Gates" of the same file. While the key reads `stop`, it stops the run.
- **Assumed decision:** a question that the run settled by its own recommendation, and that the user can overturn.
- **Parked gate:** a question that only the user can settle, recorded with the work that waits for it.

---

## Dispositions

Each class of finding has one disposition.

| Class | Example | Disposition |
|---|---|---|
| Bug | failing test, crash, wrong output | File a candidate |
| Deterministic error | script exit non-zero after one retry, import error, BLOCKED task | File a candidate |
| Transient error | network failure, timeout, file lock, stalled runner | Retry by the existing rules, then report only |
| Transient error that survives its retry | second timeout on the same call | Treat as a deterministic error |
| Refused tool call | permission denial on a write | Park it when it stops a task, else file a candidate that carries an open question. With `stop`, always file that candidate. A call that the run itself needs stops the run |
| Session cannot start | unfilled session, foreign owner token | Stop the run and report only |
| Question | structural finding, task BLOCKED by a question | Settle it, or park it with the work that waits for it. With `stop`, stop the run. A task BLOCKED by a question then files a candidate instead, and the session closes INCOMPLETE |
| User-action gate | `GATE_PENDING`, `/code-review ultra` owed | Park it with the work it blocks. With `stop`, stop the run and report only |
| Overturned decision that finished work rests on | the user chose B, and a complete task built A | File one candidate for the decision, and revert nothing |
| Release review that its script skips | the Master Plan names no requirements file | Write the reason into the Summary and report only |
| Advisory question | lessons prompt, session-script classification | Take the documented default |

In this table, `stop` is the value of `context.auto_run_decisions`. The three rows that name it show the disposition for `recommend` first.

A candidate with an open question is filed with `refined: false`. By default the backlog loop excludes such an item. With `context.auto_run_questions` set to `assume`, the script answers each question that names a recommended option, except for the ids that `--boundary --refused` names. A refused tool call is never assumed, so no loop item ever grants itself a permission. That sentence also binds each record of the decision ledger: a refused tool call is parked there, and no run records it as an assumed decision.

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

The script reads five input shapes at the session boundary, exactly as follows:

| Input | Flag | Shape the script reads |
|---|---|---|
| Candidates file | `--candidates-file` | The count of lines that open with `label:`. It must equal the filed ids plus the retired labels |
| Preflight fact sheet | `--factsheet` | Blocks of `KEY: value` lines, each opened by a `### {label}` heading, the form the preflight agent writes, or by a `LABEL:` line. The script reads `DISPOSITION:` and `EVIDENCE:` from each block. A `RESOLVED` or `DUPLICATE` disposition retires the label |
| Blocking ids | `--blocking` | Comma-separated filed ids whose candidate carried `blocks-session: yes` |
| Refused ids | `--refused` | Comma-separated filed ids whose candidate is a refused tool call |
| Claim of a refused tool call | `--candidates-file` | A `claim:` line whose text starts `Refused tool call:`. Case does not matter |

The script does not read the `blocks-session:` line from the candidates file. The run handler maps each `yes` candidate to its filed id and passes the ids with `--boundary --blocking <ids>`.

**Refused tool call.** With `context.auto_run_questions` set to `assume`, `--boundary` counts the claims of refused tool calls before it assumes an answer. A loop candidate also counts by the claim that the loop recorded, and a retired label does not count. When `--refused` names fewer filed ids than that, the script exits 1 with no marker line, names the labels and writes nothing. It cannot map a label to its filed id, so it does not see a wrong id in the right number.

**Filing.** One closeout step files every candidate once, after Step 4.2 and before Step 4.3 of the run handler. It runs the filing path of [backlog-creation-process.md](backlog-creation-process.md), heading "Filing path", with the unattended branch of its heading "The QUESTIONS round-trip". `auto_run.py --admit --count <n>` checks the item caps before the author dispatch. After `Filing: done`, the step files only two kinds of blocks: one that no `--admit` of the attempt counted, and one whose filing a stop cut off before its item existed. So a resume after a stop never files a candidate twice. Each filed item names the session id that found it, and `--boundary` refuses a filed item that does not.

**Release review.** The session that closes the last open session of the plan also files the gaps of the release review. `release_review.py check` prints them as candidate blocks, with the labels `release-review-requirement-{n}` and `release-review-remaining-{k}`. Their `source:` line holds the Orchestration file and the session id, because no task found them. [release-review.md](release-review.md), heading "In an Auto Run", counts the free slots, so that the review never reaches an item cap. A gap with a `release-review-` label that an open item of the run already covers stops nothing: it counts as retired, because no fix of that item failed. A gap is never a lesson, and it never changes the outcome of the session.

**Overturned decision.** The user can overturn a decision after work that rests on it is complete. The turn that treats the answer then adds one candidate block for the decision, and no work is reverted. The label is `decision-overturned-<D id>`, such as `decision-overturned-D3`, and the class is `bug`. The claim holds the words of the user on one line. `paths` names the output files of the affected complete tasks, and `source` holds the Orchestration file and the session id. `blocks-session` reads `yes` when an open session depends on that work. The run marks the decision with `plan_decisions.py apply` only after the filing, so no answer is lost between two sessions.

**Backlog phase.** The backlog loop of an auto run files nothing. It records each candidate it finds with `auto_run.py --loop-candidate`. The next `--enter` with `Filing: pending` prints each untaken row as a candidate block without its `paths:` and `acceptance:` lines, within the free item slots. The printed label is `loop-candidate-{n}-{slug}`, where `{n}` is the number of the row and `{slug}` is its label as letters, digits and hyphens, cut to 30 characters. The free item slots are 4 less the items this session filed, so half of its limit stays free for its own findings. They also keep 8 items free below `max_items` for the next session. The session adds the blocks to its candidates file and files them with its own. `--boundary` writes `taken_by` on each row whose number that file holds, so a row the session left out is printed again. A loop candidate that an open item of the run already covers counts as retired and stops nothing. A finding that repeats an untaken row in its label, class, claim and source is recorded once. The stop summary names each row that no session took.

---

## Decision Records

A plan has one decision ledger, `{plans_dir}/Plan-Decisions/<plan name>.json`. `scripts/plan_decisions.py` is its only writer, and only the turn that drives the run calls it. The order of classification is in `handlers/run-Part-2-AutoRun.md` heading "Settle or Park", and the closed list of gates is in [auto-mode-policy.md](auto-mode-policy.md) heading "Real User Gates".

`assume` and `park` read one JSON object from `--record-file <file>`, or from standard input with `--record-file -`. Write the file outside the plan folder. An unknown key is refused:

```json
{
  "question": "{the question, in one sentence}",
  "choices": [{"letter": "A", "text": "{option}"}, {"letter": "B", "text": "{option}"}],
  "recommended": "A",
  "reason": "{why this option, in one sentence}",
  "evidence": "{the file, command or reading behind the reason}",
  "context": "{what the user must know to decide}",
  "effect": "{one line: what the decision changes}",
  "source": {"run": "<run-id>", "where": "{Abbrev}-S{XX}-{YY}", "task": "{Abbrev}-S{XX}-{YY}-{##}"},
  "used_by": ["{Abbrev}-S{XX}-{YY}-{##}"],
  "based_on": []
}
```

For a question with no choices, leave out `choices` and `recommended`. Only `park` takes such a question, because `assume` needs a recommended letter.

`park` takes four more keys. It needs `gate_class` and `blocks`:

| Key | Value |
|---|---|
| `gate_class` | one class of the closed list |
| `blocks` | a list of task ids, session ids, `session end` or `plan`. Name the direct ones only, because the script adds the work that depends on them. An empty list holds nothing |
| `held_paths` | the work paths of the session, with the block `session end` only |
| `refused_tool_call` | `true` for a refused tool call. `assume` refuses such a record |

Exit 1 is a refusal, and nothing was written. When the message names a fault of the record, repair it and run the command once more. On a second refusal, or on any other message, stop the run. While `context.auto_run_decisions` reads `stop`, `assume` and `park` refuse every record. Exit 2 means that the ledger cannot be read, so its gates are unknown: stop the run.

---

## Script Interface

Call the script as `python -B {plugin_root}/scripts/auto_run.py [--config PATH] <one subcommand> [flags]`. Each call prints short lines, then one final single-line JSON object.

| Subcommand | Job | Exit codes |
|---|---|---|
| `--init` | Create the run, resolve the first session, print the preflight warnings, the line `Decisions: <value>` with the JSON key `decisions`, and the marker | 0; 1 on an open run for the plan, a plan with no open session, a plan whose open sessions are all held (`parked-gates`) or an unscaffolded first session; 2 |
| `--enter` | Reconcile a finished loop, check the caps, resume the current session's open attempt or open a new attempt with a backlog snapshot, issue the owner token, and print the lines that "What `--enter` prints" names, with the JSON keys `filing`, `decisions` and `answers` | 0, also on a finished run with phase `done`; 1 with a marker on a stop, `parked-gates` included; 1 with no marker on an error such as an unfinished loop, and on the refusals `work-in-other-checkout` and `gate-not-in-ledger`; 2; 4 on uncommitted paths after a backlog phase |
| `--resume` | The manual route that puts a stopped run back into a live phase and prints the live marker. `--enter` clears a stop itself, so no turn needs it. With `--here`, it makes this checkout the one of the run | 0; 1 on a run that is not stopped, on a run stopped on `parked-gates` while each open session is still held, and on `work-in-other-checkout` and `gate-not-in-ledger`; with `--here`, 1 while this checkout lacks the Master Plan of the run, while no checkout holds the run file of its loop, or when two copies of the state file, of that run file or of the decision ledger contradict each other, so that neither history is the start of the other, or while the checkout of the work has an uncommitted held path whose file here is missing or differs; 2 |
| `--admit` | Check the item caps before the author dispatch | 0; 1 on a stop |
| `--boundary` | Close a session with `--outcome <outcome>`, check counts and provenance, start the loop, print the marker | 0 with phase `run`, `backlog` or `done`; 1 on a stop; 1 with no marker on `parked-work-can-run` and `gate-not-in-ledger`, when `--refused` leaves out a refused tool call, and when the current session has no open attempt; 2 |
| `--loop-candidate` | Record a candidate found during the backlog phase, an equal untaken one only once | 0; 1 outside phase `backlog` |
| `--stop` | Record a stop reason and print the stop summary and the marker | 0; 1 on an ended run |
| `--status` | Print one run, or list every run, in plain lines. One run always prints the line `Checkout: <path>`, with the JSON key `checkout`. The raw recorded value is the key `record.checkout` of that JSON line. When it is set and differs from `checkout`, the recorded folder is gone or no longer holds the Master Plan | 0; 2 |
| `--land` | The manual route. At phase `done`, push the working directory's branch onto the default branch of `origin`, fast-forward only, and print the marker. It ignores `context.auto_run_land` | 0 on every outcome; 1 before phase `done`, with nothing written; 2 |

**What `--enter` prints.** On exit 0 with phase `run`, it prints these lines beside the session, the owner token and the attempt:

- `Filing: done` or `Filing: pending`, and with `pending` the loop candidates that no session filed.
- `Decisions: <value>`, the value of `context.auto_run_decisions`.
- One block for each answer of the user that no turn has applied yet, those of a rejected gate included. It opens with a line such as `New answer: D3 (gate, answered)`, and an answer that the user gave by letter reads `New answer: D3 (gate, answered, choice B)`. The JSON key `answers` lists the same answers, each with `id`, `kind`, `status`, `answer`, `effect` and `used_by`.
- `Held path, not committed: <path>`, one line for each held path of an open or rejected gate that git status lists, also a path that did not change since the baseline. Exit 4 prints these lines too. When git fails, the one line `note: the held paths were not checked: <reason>` stands in their place, and the exit code stays. A file of a nested repository or a submodule has its own line when the git of that repository lists it, also when the project ignores the repository. When that git fails, the line `note: the held paths in <repository> were not checked: <reason>` stands beside the other lines. The same line stands for a repository whose own git configuration sets a key that could start a command, such as a filter. The run does not ask that git itself, and the line names the key. The `git status` of the project still enters a submodule of the project, as it does in every other call. A linked worktree of a nested repository is left out when the held path reaches the main checkout of that repository too and names no place in the worktree. A held path in an ignored folder that is no repository stays unseen, because no git lists it. Exit 4 does not list a nested repository whose only change is held work.

Exit 2 means the state file is missing, cannot be read, is not valid JSON, has the wrong `schema_version`, lacks a required key or holds an unknown phase. It also means that a copy of the state file in another checkout stays unreadable, or that the decision ledger of the plan cannot be read. The script writes nothing on exit 2. A refused write, or an unreadable file other than the state file and the ledger, exits 1 with an `error` line. A refused save leaves the state file's bytes as they were.

The outcome of a session is `COMPLETE`, `INCOMPLETE`, `PARKED` or `CHECKPOINT`. `PARKED` closes the attempt as `COMPLETE` and `INCOMPLETE` do, and it adds to no counter. An attempt of a session is open when the history holds an `--enter` row of the session after the last `--boundary` row that closed it with `COMPLETE`, `INCOMPLETE` or `PARKED`. A stop and a checkpoint never close it. `--boundary` needs an open attempt of the current session. Without one it refuses, with no marker line and no write, so a closed session is never counted twice.

- **The open attempt before the resolver.** `--enter` checks the open attempt of the current session before it resolves a next session. An open attempt resumes with no resolver call and no plan-complete check, so a closeout that marked the plan row COMPLETE before a refused push still files the attempt's items.
- **What a resume keeps.** A re-entry after a stop keeps the attempt while no `--boundary` has closed it: the same number, backlog snapshot and admitted count. The history row reads `<session> resume attempt <n>`. A checkpoint takes back the attempt that `--enter` counted and files nothing, and the resume after it adds that attempt back.
- **The Filing line.** `--enter` prints `Filing: done` when an `--admit` row of the session follows the attempt's opening row, and `Filing: pending` otherwise. The JSON line carries `filing`. On `Filing: done`, the run handler files only the blocks that no `--admit` of the attempt counted, and a block whose filing did not end.
- **A close counted once.** A `--boundary` that stops on `loop-start-failed` has already added the close to `sessions_closed` or `incomplete`. A retry with the same outcome adds 0, also after an `--enter` that resumed the attempt. A retry with another outcome takes the earlier count back and adds 1 to its own counter. `PARKED` has no counter, so a retry takes nothing back for it. The stop row's detail ends `(counted <outcome>)`, and a row without that ending counts once and moves nothing. The script reads this from the attempt's history, not from the stop record that `--enter` clears.
- **A finished run and an error.** `--enter` on a finished run exits 0, prints the marker with phase `done` and writes nothing. Exit 1 with a marker is a stop. Exit 1 with no marker is an error or one of the refusals `work-in-other-checkout` and `gate-not-in-ledger`. None of them records a stop, and the hooks module's resume line covers the hand resume.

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
| `loop_candidates` | rows of `at`, `label`, `class`, `claim`, `source`, `loop_run`, and `taken_by` (the session id) once a `--boundary` found the label in the candidates file |
| `stop` | null, or `reason`, `detail`, `subcommand`, `at`. A plan-complete end adds `open_items` and `last_verdict`, and `open_gates` (the gate ids) when a gate is still open or rejected |
| `last_verdict` | `PASS` or `FAIL`, the last verdict a `--boundary` recorded. Absent before the first one |
| `plan_size` | null, or the plan size record of the build manifest, such as `sessions`, `tasks` and `route` |
| `git_baseline` | each dirty path with the digest of its bytes, as the tree stood at `--init` or when the last backlog loop started |
| `config_baseline` | the digest of `config.yaml` without its session-cap keys, taken with `git_baseline` |
| `history` | rows of `at`, `event`, `detail`, one row per writing subcommand |

Every key is required with its type, except `ended`, `stop`, `last_verdict`, `plan_size`, `git_baseline` and `config_baseline`. A state file without a `git_baseline` counts every dirty path as new. A run whose work lies in a linked worktree, or that `--resume --here` put into this checkout, holds one more key, `checkout`, and can hold `baseline_checkout`: see "The Checkout of a Run". A run with a gate that waits holds the optional key `gates`: see "A Lost Ledger".

### A Lost Ledger

A ledger never deletes a record. So a gate that the run recorded and that no copy of the ledger holds means that the ledger is lost, or is another or an older one. Nobody can then tell whether the user answered.

- **The record.** Each stop, each `--enter` that enters a session and each `--boundary`, one with `PARKED` or `CHECKPOINT` included, writes the gates that wait into the optional state key `gates`: each open or rejected one, and each one whose answer no turn applied. An entry holds the id, the question, the blocks, the time at which the gate was parked and, for the block `session end`, the session. The key is absent while there is none. A gate parked after the last of these calls is not in it yet. A stop never fails on the ledger: when it cannot be read, the key stays as it is.
- **The refusal.** `--enter`, `--resume` and each `--boundary` except a `CHECKPOINT` exit 1 with the literal `gate-not-in-ledger` while no checkout holds a gate with the recorded question and blocks. The id alone does not decide, because a new ledger counts from `D1` again and can give the id to another question. Under its own id, the gate counts with any status. Under another id, it counts while it still waits: open, rejected, or answered and not applied. It counts with any status when it was parked after the recorded one. A withdrawn or an applied one that was not parked later can be an earlier gate in an older copy of the lost ledger, so it does not count. The three calls name each lost gate with its question and its blocks, print no marker and write nothing, so the run stays as it was.
- **The turn.** Print the refusal and the state path, and end the turn. Never go on without the ledger, and never edit the key by hand. Only a person can bring the file back, or ask each question again with `plan_decisions.py park`, with the same question and the same blocks. The new id can be another one. The new gate was parked later, so it still counts after its answer was applied or after it was withdrawn. After that, `/planwise run --auto-resume <run-id>` goes on with the same attempt.
- **A plan that changed.** `park` refuses a block that the plan no longer holds. A person then adds `--lost-gate` to that call, and answers the new gate with `/planwise run --answer <plan name>`. The open gate holds the whole plan, so the flag alone releases nothing. The answer releases it, and the ledger keeps the question, the blocks and the words. While it is open and no open work is left, it holds nothing. The run then ends with `plan-complete-open-items` and lands nothing. A rejection still holds the whole plan, until a person withdraws the gate. When a block that is still in the plan must wait, park a second gate for it first. A turn can have to park such a gate again, after a reply that postpones or refuses it. It then names the block `plan` in place of its blocks, and leaves `held_paths` out. That needs no flag, and the question still holds the whole plan. No turn of an unattended run or chain adds the flag or records the answer.
- **An older run.** A state with no `gates` key names no gate. A missing ledger then reads as empty. An entry with no time counts a gate under another id only while that gate waits. So there, do not withdraw the new gate, and do not apply its answer, before an `--enter` has recorded it. Otherwise the question must be asked once more.

---

## The Checkout of a Run

The state file stays in the checkout where `--init` created it, until `--resume --here` moves it out of a linked worktree. The work can lie elsewhere. Under `claude --bg` the session enters a linked worktree, and it commits the plan rows there. The Master Plan of the main checkout then shows a finished session as open. So the script records the project folder that holds the work, and `--enter` and `--resume` refuse in every other one.

- **The record.** The state key `checkout` holds the absolute path of that project folder, with forward slashes. A linked worktree is always named, also when the run was created in it. After `--resume --here` the key names the checkout of that call. A run whose work lies in an ordinary checkout, beside its state file, has no such key.
- **The baseline.** The state key `baseline_checkout` names the project folder in which `git_baseline` was taken. It is absent where that is an ordinary checkout that holds the state file.
- **The copy that counts.** A commit and a merge can leave copies of the state file in several checkouts. Its `history` only grows, so of two copies the one whose history goes on from the other one is the further copy. Each subcommand with `--run` opens the furthest copy, also when the value names an older one. A copy that stays unreadable ends the call with exit code 2, because it may be the furthest one.
- **The printed line.** `--status --run <run-id>` always prints `Checkout: <path>`. A final message prints it only when the work lies in another checkout than the state file, and that folder still holds the Master Plan of the run.
- **The refusal.** It exits 1 with the literal `work-in-other-checkout`, names the folder that holds the work and prints no marker. With no key in the state, that folder is the linked worktree in which the state file lies. The state file does not change. A finished run is not refused.

What a turn does on the refusal depends on the session:

- **It offers `EnterWorktree` and stands in no linked worktree.** Call `EnterWorktree` with `path` set to the named folder. For a project in a subfolder of its repository, set `path` to the worktree that holds the folder. Then repeat the command once there, with the `config.yaml` of the named folder.
- **Every other case, a second refusal included.** Print the refusal and the named folder, and end the turn. The person types the command again in that folder.

`--resume --here` is for a person who has merged the branch of the worktree into this checkout. It resumes a stopped run here:

- **The state file.** One that lies in another linked worktree moves to the same place in this checkout, with the line `State file moved to <path>`. So does one in a worktree whose `.git` file is gone, while the main checkout still lists that worktree. One in an ordinary checkout stays there. Every later `--run` value is the state path of the new marker line.
- **The loop run file.** No merge brings the run file of a backlog loop. When the run holds a loop, the call copies that file from the checkout of the work, with the line `Loop run file copied to <path>`, unless the copy here went further.
- **The decision ledger.** When the furthest copy of the ledger lies in another linked worktree, it is copied to this checkout before the state file moves, with the line `Decision ledger copied to <path>`. The old copy stays. A furthest copy in an ordinary checkout stays there and is not copied, because every linked worktree finds it there. Two copies that contradict each other are refused, and nothing is written.
- **Its refusals.** It exits 1 and writes nothing while this checkout lacks the Master Plan of the run, because the branch is not merged then. It also refuses when no checkout holds the run file of the loop, and when two copies of a file contradict each other, so that neither history is the start of the other one. It refuses too while the checkout of the work has an uncommitted held path whose file here is missing or differs, and it names each path. The held paths of an answered gate count too while their files are uncommitted there, because an answer commits nothing. Only a withdrawn gate counts no more. An uncommitted held file of a nested repository counts too, also when the project ignores the repository, and a committed one does not. When a held path covers a whole nested repository that the project does not ignore, each of its files counts. So does each held file of a repository that git cannot read, or whose own git configuration sets a key that could start a command. In a worktree whose `.git` file is gone, each held file counts as uncommitted. A held path in an ignored folder that is no repository stays unseen, so copy it by hand. No merge brings held work, because the run never commits it. Copy each named file to the same place in this checkout, or delete it here when it was deleted there. Where this checkout has a newer version of the same file, a copy would undo the newer change. Then merge the two by hand, and put the result into both places. Run the command again after that.

No turn adds `--here` by itself.

A recorded folder that is gone, or that no longer holds the Master Plan of the run, refuses nothing. The run then goes on in the checkout of its state file. Before you remove a worktree, merge its branch, and copy its held paths and its decision ledger to the checkout that goes on. `--resume --here` copies the ledger, and it copies no held path. Without the merge, that checkout still shows finished sessions as open. Without the copies, the only copy of the held work and of the answers goes with the worktree.

This section holds for a plan chain too: `scripts/plan_chain.py` has the same key, line and refusal, and its flags `--resume` and `--here` follow the same rules.

---

## Marker Line

Only the script prints the marker. It is the last text line before the JSON line:

```
PLANWISE AUTO RUN: run=<run-id> seq=<n> phase=<run|backlog|done|stopped> state=<absolute path>
```

- `--init`, `--boundary`, `--stop`, `--resume` and `--land` print it. Every stop of a live run prints it too, and so does `--enter` on a plan-complete end or a finished run.
- The refusals `parked-work-can-run`, `work-in-other-checkout` and `gate-not-in-ledger` print none, and neither does a refusal of `--init` or of `--resume`.
- `seq` is the length of `history` after this call's row.
- `state` is the absolute path of the state file, with forward slashes.
- `--status` never prints a marker line.

The hooks module reads the marker from the final line of a turn only. Phase `run` or `backlog` schedules the next turn. Phase `done` or `stopped` ends the run. Never print the marker by hand, and never quote it as the last line of a turn.

---

## Stop Conditions

Each stop in phase `stopped` prints `STOPPED: <literal>: <detail>`, the state file, `Resume: /planwise run --auto-resume <run-id>` and the marker. The end of a finished plan prints the same summary with no `Resume:` line. The line `Checkout: <path>` follows `Resume:`, or the state file line where no `Resume:` is printed. It appears only when the recorded folder is not the one of the state file and still holds the Master Plan of the run.

The JSON line of a stop in phase `stopped` carries `stop`, `error` and `resume`, except that `--stop` itself carries no `error`. The JSON line of a finished plan carries neither `error` nor `resume`. Each final message also carries these keys, and each list or map is empty when it has nothing to name:

- `parked`: the records of the open and the rejected gates.
- `assumed_decisions`: the records of the settled decisions that the user has not reviewed.
- `assumed_items`: a map of filed item id to the labels of the answers that the run assumed.
- `ledger_error`: the reason, only when the ledger could not be read. The stop then stands, and the empty lists do not mean that no gate is open.

After the stop summary come the ledger lines. They name each parked gate and each unreviewed decision, and one line such as `Answer not applied: D3 (answered, choice B): <first line>` names each answer that no turn applied. The letter stands there only when the user answered by letter. Then comes one line `Assumed answers of item <id>: <labels>` for each item of `assumed_items`.

The same ledger lines, item lines and keys stand in four more messages:

- the end of a finished plan
- `--enter` on a finished run
- the refusal of `--init` when each open session is held. It has no run, so its `assumed_items` is empty
- the refusal of `--resume` on a run stopped on `parked-gates` while each open session is still held

| Stop | Literal | Enforced by |
|---|---|---|
| Plan COMPLETE | `plan-complete` | `--boundary` and `--enter`, exit 0 with phase `done` |
| Plan COMPLETE with open items, a FAIL verdict, or an open or rejected gate that holds nothing | `plan-complete-open-items` | `--boundary` and `--enter`, exit 0 with phase `done` |
| Each open session waits for a gate | `parked-gates` | `--boundary` and `--enter`, exit 1 |
| Master Plan file is gone | `master-plan-missing` | `--enter` and `--boundary`, exit 1 |
| Plan awaiting a user action | `plan-awaiting-user-action` | `--boundary` and `--enter`, exit 1 |
| Next session not scaffolded | `next-session-unscaffolded` | `--boundary` and `--enter`, exit 1 |
| Session cap reached | `session-cap-reached` | `--enter`, exit 1 |
| Item cap reached | `item-cap-reached` | `--enter` and `--admit`, exit 1 |
| More than 8 items in one session | `session-item-cap-reached` | `--admit`, exit 1 |
| Same session INCOMPLETE twice | `session-incomplete-twice` | `--boundary`, exit 1 |
| Same item failing twice: a DUPLICATE of an open item this run filed, except a gap with a `release-review-` label, a `loop-candidate-` label or a `decision-overturned-` label | `item-failed-twice` | `--boundary`, exit 1 |
| Blocking item left open by the loop | `blocking-item-open` | `--enter`, exit 1 |
| Filed item holds an unanswered question, with `context.auto_run_questions` set to `stop` | `unanswered-question` | `--boundary`, exit 1 |
| Critical question, while `context.auto_run_decisions` reads `stop` | `critical-question` | the hooks module's deny, then `--stop`, exit 0 |
| Push refused | `push-refused` | `--stop` from Step 4.5, exit 0 |
| Any other stop site of the run handler | `other` | `--stop`, exit 0 |
| A file cannot be read or written after the close was counted | `other` | `--boundary`, exit 1 |
| Turn ends without a marker | none | the hooks module's resume line |

A plan with two folders or two files for one sprint, session or task stops with `plan-awaiting-user-action` too, and `--init`, or `--resume` after `parked-gates`, refuses it with the same literal until a person takes the old one out of the plan folder.

**The plan-complete end is not a refusal.** It is the normal end of a run. Both `--boundary` and `--enter` record a `plan-complete` stop, set phase `done`, print the marker and exit 0. The end reads the run's own record. A filed item that is still open, a last verdict of FAIL, or an open or rejected gate records `plan-complete-open-items` instead. Both ends store the open item ids and the last verdict in the stop record, and the stop summary names each open item, the verdict and each loop candidate that no session filed. A parked gate withholds the land of the branch. An assumed decision never does.

The script also refuses nine cases that are not stops of the run. The row `--resume` of the table in "Script Interface" names the other refusals of that subcommand:

| Refusal | Literal | Subcommand and exit |
|---|---|---|
| Candidates differ from filed plus retired | `candidate-count-mismatch` | `--boundary`, exit 1 |
| A filed item does not name its session | `filed-item-names-no-session` | `--boundary`, exit 1 |
| The loop child failed for another reason | `loop-start-failed` | `--boundary`, exit 1 |
| An open run exists for the plan | `open-run-exists` | `--init`, exit 1, no state written |
| Uncommitted paths after a backlog phase. The `config.yaml` that the run reads its cap from is not one when only the two session-cap keys changed, and `--enter` prints a line that names it | `backlog-phase-uncommitted` | `--enter`, exit 4, no state written |
| The outcome PARKED while a task of the session can run | `parked-work-can-run` | `--boundary`, exit 1, no state written |
| Each open session of the plan is held | `parked-gates` | `--init`, exit 1, no state written |
| The work of the run lies in another checkout | `work-in-other-checkout` | `--enter` and `--resume`, exit 1, no state written |
| A recorded gate stands in no copy of the ledger | `gate-not-in-ledger` | `--enter`, `--resume` and `--boundary`, exit 1, no state written |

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
- **Unattended decisions** are set by the config key `context.auto_run_decisions`, with the values `recommend` and `stop`. With `recommend`, the run settles a critical question or parks it, by [auto-mode-policy.md](auto-mode-policy.md) heading "Real User Gates". With `stop`, a critical question stops the run. An absent key reads as `recommend`. Any other value reads as `stop`, so a typo never decides anything. `--init` and `--enter` print the value.

- **Auto mode** approves the work, the calls of a workflow's agents included. It also decides a workflow launch. The hooks module answers only the launch of the plugin's own plan-bodies workflow, and that answer does not count where the built-in guard `cc-plugin-sec-default` loads. Pass `--permission-mode auto` where the project's settings set another default mode. Without auto mode, the allow rule `Workflow(planwise:plan-bodies)` in `permissions.allow` lets that launch through there. The rule needs the plugin-qualified name.
- **The key `permissions.denyInsteadOfPrompting`** makes the host deny whatever would still open a prompt, so no call waits for an answer. Only user settings, managed settings and `--settings` can set it. A project settings file cannot.
- **With the key on**, the host offers no question tool and no plan-mode tools. A step that would ask takes its documented default, or its question is settled, is parked or stops the run, as `context.auto_run_decisions` says.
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
- **Question deny.** In an auto-run turn, the hook on the question tool returns a deny with the gate text. The model receives the deny as an error. It then takes the documented default, settles the question or parks it, by [auto-mode-policy.md](auto-mode-policy.md) heading "Real User Gates". While `context.auto_run_decisions` reads `stop`, a critical question stops the run through `--stop`.
- **Permission deny.** In an auto-run turn, the permission-request hook denies a tool call that the plan did not allow. The denial reaches the session as a refused tool call, which is parked or files a candidate, as "Dispositions" says. The hook's deny holds only inside that turn. The key on the launch line covers a subagent that outlives the turn. Where the guard `cc-plugin-sec-default` loads, the host skips this hook, and only the key denies a prompt.
- **Typed takeover.** A message the person types, or sends by Remote Control, in an auto-run turn takes that turn over. Its question, permission prompts and plan dialogs then reach the person, and the module logs the resume line.
- **Unmatched permission hook.** The plugin validator accepts the permission-request hook with no matcher.

`--init` warns when no allow rule for `mcp__planwise__build_plan` exists in the user, project or local settings. With `context.plan_authoring` at `workflow`, it also warns when none of them holds the allow rule `Workflow(planwise:plan-bodies)` or one that allows every workflow. That rule matters only where the guard `cc-plugin-sec-default` loads and the run does not start in auto mode. When `permissions.deny` or `permissions.ask` of one of these files holds such an entry, `--init` names the file and the entry instead, because no allow rule overrides either one. With the deny rule the plan's sessions take the per-session dispatches. In a `claude --bg` worktree, a rule counts from the user settings, from the local settings, which the host copies there, or from a committed project settings file. It also warns, naming the file, when the user settings file does not set `permissions.denyInsteadOfPrompting` to `true`. That file sits under `CLAUDE_CONFIG_DIR` when it is set. The handler passes `--prompts-denied` when the session offers no plan-mode tools, as a `--settings` launch with the key does. `--init` then prints a NOTE line in place of the warning. The NOTE names the same file and keeps the launch line, because the flag rests on the model's reading of its own tool list. It also warns when the project's path holds a `.claude` folder: the host protects that folder, no allow rule pre-approves an edit there, and an unattended run may stop at its first plan-file edit. A `.claude/worktrees` folder, where the host puts a `claude --bg` worktree, does not count. The script reads these files and never writes them.

**A plan chain start.** An unattended plan chain starts from `/planwise plan`, not from this line. Its launch line is `claude --bg --permission-mode auto --model <launch_model> --effort <launch_effort> --settings <settings file> "/planwise plan <input>"`, and its settings file holds the key `permissions.denyInsteadOfPrompting` only where the guard `cc-plugin-sec-default` loads. That key removes the question tool and the plan-mode tools from the session's tool list, and the chain's design turn uses the plan-mode tools when it has them. The chain hands off to this run through `--init`, and passes `--prompts-denied` only when the session offers no plan-mode tools. With the plan-mode tools present, the deny-key warning prints and stops nothing. With the key set, the chain designs without plan mode, and no prompt waits. The chain launches the plan-bodies workflow before that hand-off, so `plan_chain.py --init` prints the warning about the workflow rule too. The chain's own guards are in [plan-chain.md](plan-chain.md), under the heading "Guards in a Chain Turn".
