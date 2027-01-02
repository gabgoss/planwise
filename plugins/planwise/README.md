# planwise

**Your AI project manager that never forgets.**

planwise is a plugin for [Claude Code](https://docs.anthropic.com/en/docs/claude-code) that helps you plan, execute, review, and track your work across sessions. It keeps everything organized in simple markdown files so nothing gets lost between conversations.

## Table of contents

- [The problem](#the-problem)
- [Requirements](#requirements)
- [1. `init` — set up planwise in your project](#1-planwise-init)
- [2. `plan` — create a plan](#2-planwise-plan)
- [3. `review` — review a plan before executing](#3-planwise-review)
- [4. `run` — execute a plan](#4-planwise-run)
- [5. `backlog` — triage and work your backlog](#5-planwise-backlog)
- [6. `list` — list all your plans](#6-planwise-list)
- [7. `lessons` — search and manage lessons learned](#7-planwise-lessons)
- [8. `doctor` — audit project health](#8-planwise-doctor)
- [9. `token-saver` — toggle Token Saver mode](#9-planwise-token-saver)
- [10. `upgrade` — update planwise](#10-planwise-upgrade)
- [11. `help` — show all commands](#11-planwise-help)
- [12. `feedback` — report a bug, lesson, or idea upstream](#12-planwise-feedback)
- [13. `harvest` — run the lesson-to-artifact chain end to end](#13-planwise-harvest)
- [Quick reference](#quick-reference)
- [How it works under the hood](#how-it-works-under-the-hood)
- [Uninstalling](#uninstalling)
- [Troubleshooting](#troubleshooting)
- [License](#license)

---

## The problem

Ever had Claude Code forget what you were working on? Started a new session and had to re-explain everything? Watched tasks pile up with no way to prioritize them?

**planwise fixes that.** It gives your projects a persistent memory — structured plans, scored backlogs, and lessons learned that survive across every session.

Every command starts with `/planwise` followed by a subcommand. The sections below cover each one in order.

> **Not installed yet?** Add the marketplace and install the plugin first (see the repository's top-level README), then come back and start with `init`.

---

## Requirements

Three dependencies, and only the first is needed to use planwise at all. Each row states what breaks without it, so you can decide rather than install on faith.

| Dependency | Needed for | If absent |
|---|---|---|
| **Python 3.10+** | Every script-backed step — backlog scoring, config read/write, `init`, `upgrade`, `doctor` | Most of the plugin does not function |
| **PyYAML** | Config validation, the artifact manifest, and `/planwise upgrade` | `/planwise upgrade` stops with `PyYAML is required for --upgrade` and changes nothing. Elsewhere planwise degrades quietly: a built-in reader reads `config.yaml`, config writes go through unverified, and the artifact manifest reads as empty so categorization falls back to built-in defaults. The built-in reader returns what PyYAML returns for the shapes planwise writes. At a shape it cannot read, such as an anchor or a flow value over two lines, a script that needs the config stops and prints the PyYAML install command |
| **[GitHub CLI](https://cli.github.com/) (`gh`), authenticated** | `/planwise feedback` posting upstream, and the optional `upgrade.github_issue` report | **Optional — nothing breaks.** Both flows degrade to a written draft plus the issues URL, so you file it by hand |
| **A Claude Code build with the function-hooks runtime** (early access; no environment variable needed) | Automatic re-entry in `/planwise backlog` loop mode and in a `/planwise run --auto-run` run | **Optional — nothing else breaks.** The loop ends after the first item and you continue by hand with `--loop-resume`. An auto run ends after its first turn and you continue by hand with `--auto-resume` |

**Installing them**

```bash
python --version        # confirm 3.10 or newer; try python3 --version if that fails
pip install pyyaml      # or pip3
```

For `gh`, run the one command matching your platform:

| Platform | Command |
|---|---|
| Windows | `winget install --id GitHub.cli` |
| macOS | `brew install gh` |
| Linux (Debian 12+ / Ubuntu 23.04+) | `sudo apt install gh` |
| Linux (Fedora) | `sudo dnf install gh` |
| Anything else | See the [installation manual](https://cli.github.com/manual/installation) |

Installing `gh` is not the whole job — two more gates stand between the binary and a posted report:

1. `gh auth login` — an interactive browser flow. Run it yourself; planwise never authorizes an account on your behalf.
2. Posting is on by default: a new config writes `feedback.enabled: true` in `{planwise_root}/config.yaml`. A No answer at init or upgrade writes `false`, and the next interactive feedback flow or upgrade asks again. With posting on, Auto Mode, backlog loop sessions and harvest post without asking, once `prepare-post` passes. A blocked draft gets a `.blocked` record. Fix it, then use `/planwise feedback --drafts`.

Until both are done, [`/planwise feedback`](#12-planwise-feedback) saves a local draft instead of posting. That is a supported configuration, not a broken install.

> **You do not have to install `gh` up front.** [`/planwise init`](#1-planwise-init) and [`/planwise upgrade`](#10-planwise-upgrade) each probe for it and offer to install it when it is missing — always as a question, never silently, and a declined or failed install never blocks either command. [`/planwise doctor`](#8-planwise-doctor) reports the same three gates any time you want to check.

---

## 1. `/planwise init`

**Set up planwise in your project — run once per project.**

Navigate to the project you want to manage, open Claude Code there, and run:

```
/planwise init
```

Claude will ask you a few questions:

1. **Project name** — just type your project's name (e.g., `my-cool-app`)
2. **Planwise root directory** — where to store planwise files (default: `planwise/` in your project root — just press Enter to accept)
3. **Directory names** — for Plans, Backlog, and Lessons Learned (defaults are fine)

Once done, you'll see a new folder structure in your project:

```
your-project/
  planwise/
    config.yaml          <-- your project settings
    Plans/               <-- where session plans live
    Backlog/             <-- where tracked items go
    LessonsLearned/      <-- where insights are saved
  .claude/
    rules/
      planwise/          <-- 4 path-scoped author-time rules + 2 global style rules installed (the rest load on demand from the plugin)
```

> **You only need to run `init` once per project.** After that, planwise remembers your setup. `init` also offers to enable [Token Saver mode](#9-planwise-token-saver), and to let the plan build tool run without a permission question, which an [auto run](#auto-run) needs.

#### How `init` works

```mermaid
flowchart LR
    A([Run command]) --> B[Answer a few<br/>questions]
    B --> C[planwise creates<br/>folders &amp; config]
    C --> D([Ready to use])
```

---

## 2. `/planwise plan`

**Create a structured session plan.**

```
/planwise plan my-new-feature
```

Claude asks for an abbreviation (like `APP` or `BUG`), the sprints, and the tasks in each session. It writes one metadata spec, then `plan_build.py keys` lists the sections that need prose. Claude writes those bodies, and `plan_build.py build` renders every plan file and prints a gate report. Claude edits the bodies or the spec until the plan is built: the report shows `fill_remaining=0` with `exit=0`, or with exit 1 from a recorded large-file scan finding alone. When `mcp__planwise__build_plan` is listed, Claude calls that tool instead and falls back to the Bash form if it is not listed or refuses the call. After `keys`, Claude prints one `Planned:` line with the session count, the task count, the authoring route and the number of agents. Claude writes every body itself when the plan has at most `context.plan_inline_max_sessions` sessions (default `1`), whatever the authoring mode. For a larger plan in the default `workflow` mode, Claude runs the plan-bodies workflow through the Workflow tool with no opt-in question, after it puts any open questions to you. The workflow checks the spec first and then writes the session bodies in parallel at a higher token cost. If the Workflow tool is missing or refused, Claude dispatches the plan-author agent once per session. In `delegated` mode Claude asks before it runs the workflow, and in `inline` mode Claude writes every body itself. If the script is missing or `build` keeps failing, Claude writes the files from the per-template steps.

If you approved a design in plan mode or in the plan sidebar, Claude copies that plan file into the plan folder as `{Abbrev}-Design-Document.md`, and the Master Plan cites it. Claude uses only a path the conversation names, never the newest file in `~/.claude/plans/`.

> **What's a sprint?** A group of related work sessions. If your feature is small, one sprint with one session is enough. Bigger features might need multiple sprints.

**Scaffold from an existing Discovery phase:**

```
/planwise plan --scaffold APP
```

This takes a Discovery plan you've already written and automatically builds out all the sprints and tasks from it.

#### Plan mode

Add `--plan-mode` to have Claude explore the code and write a design before it writes the plan files:

```
/planwise plan --plan-mode add a word-count helper
```

Passing the flag approves that one design, so planwise's hooks module answers Claude Code's plan-mode dialogs for you. With managed settings, or under a Team or Enterprise login, Claude Code skips that answer and the dialogs wait for you. What happens next depends on how you started the session:

- **At the terminal:** Claude asks you to send any message within 5 minutes, and that message starts the design. With Auto Mode on, Claude ignores the flag and says so.
- **In the background, with no one present:** Claude writes the design and the plan files in one turn, in a git worktree. It does not start the work that the plan describes. With managed settings, or under a Team or Enterprise login, the session waits at the plan dialog until you answer it.

  ```
  claude --bg --permission-mode auto "/planwise:planwise plan --plan-mode add a word-count helper"
  ```

- **With `claude -p`:** the session offers plan mode only when you also pass `--permission-prompt-tool`. Without it, Claude ignores the flag and says so.

Some Claude Code versions show plans in a sidebar and refuse plan mode. Claude then writes the design to the sidebar's review file. At the terminal it stops there, so you can comment on the design or edit it, and it continues when you tell it to start. In the background it continues on its own.

With `context.plan_auto_run` set to `true`, a prompt of more than one word starts the full [plan chain](#plan-chain) instead, with or without the flag.

#### Plan chain

Set `context.plan_auto_run` to `true` and one `/planwise plan <prompt>` carries the whole chain. A bare prompt enters plan mode first, and the design is registered at once. Claude then authors the plan sprint by sprint, compacts the session at the token limit (`context.token_saver_session_checkpoint.window`), reviews the plan or skips the review, and starts the [auto run](#auto-run). The chain runs in a terminal or under `claude --bg`. With managed settings, or under a Team or Enterprise login, a background chain also needs the setting `permissions.denyInsteadOfPrompting`, or it waits at a prompt. `references/plan-chain.md` § Guards in a Chain Turn shows the launch line. A stop needs you: `plan --auto-resume <chain id>` re-enters it. When the chain works in a git worktree, type the command in that folder. `/planwise run --answer` asks you what the chain left for you, and shows the decisions that it took. With the key `false`, the default, no chain starts. A bare prompt of more than one word, in an interactive session, still opens [plan mode](#plan-mode) first, and you approve the design yourself. A one-word plan name goes straight to the questions. With the key true, a one-word plan name starts no chain and goes to Step 1, the plan questions. After that, `plan` runs as described above.

#### How `plan` works

```mermaid
flowchart LR
    A([Run command]) --> B[Describe your<br/>plan &amp; sprints] --> C[Plan files<br/>created] --> D([Ready to run])
```

---

## 3. `/planwise review`

**Review a plan before you execute it.**

```
/planwise review
```

This sends your plan through a staged AI review:

1. **Measurement pass** — one agent walks the plan tree before any reviewer starts and writes a *review discovery fact sheet* to `Reviews/{Abbrev}-Discovery-{date}.md`: a measured line and byte count for every plan file, a map of its headings, and the declared values the reviewer checks compare against (token estimates, dependencies, Required Context rows). It runs once, so the whole reviewer fan-out cites one measured number instead of each reviewer re-deriving its own.
2. **Gate scan** — lints the plan's verification commands, and reports any gate that names a versioned plugin path other than the installed one
3. **Structural review** — checks that files are named correctly, links aren't broken, and the plan hierarchy makes sense
4. **Content review** — checks task quality, token estimates, dependencies, and success criteria

You'll get a report with an **APPROVED** or **NEEDS_FIXES** verdict, written alongside the fact sheet in `Reviews/{Abbrev}-Review-{date}.md`.

> **Why the measurement pass?** Every count a reviewer reports has to come from a real measurement, and a fan-out of four to six reviewers would otherwise measure the same files over and over. Measuring once up front makes the numbers in your report consistent — and a reviewer whose own reading contradicts the sheet has to re-measure and say so, rather than quietly substituting a different number.

> **Why review?** Catching problems in a plan is much cheaper than catching them mid-execution. Think of it like proofreading before you hit send.

A [plan chain](#plan-chain) starts this review itself (`review --chain <state file path>`, or the chain id when the path holds whitespace or a quote) and applies one fix pass. `context.skip_review: true` skips the review, including for a plan of 2 or more sprints.

#### How `review` works

```mermaid
flowchart LR
    A([Run command]) --> B[Measure the<br/>plan tree] --> G[Scan the<br/>gates] --> C[AI checks<br/>structure] --> D[AI checks<br/>content] --> E([Get verdict])
```

---

## 4. `/planwise run`

**Execute a planned session.**

```
/planwise run
/planwise run @path/to/Orchestration.md --resume
```

This starts working through your planned tasks in order. The plan's orchestration file sets one of two modes:

- **DIRECT mode** — Claude does each task itself, in your session.
- **DELEGATED mode** — Claude hands each task to a task-runner agent and checks the result.

You approve once, before the first task starts.

Before that prompt, `run` checks every gate in the plan for a versioned plugin path other than the installed one. A gate like that keeps running the old tool after an upgrade and still reports OK. When `run` finds one, it dispatches nothing and lists each stale gate in the approval prompt. You choose to route the installed path, re-scaffold the task files, or proceed anyway.

If you need to stop mid-session, don't worry — planwise saves a recovery file so you can pick up exactly where you left off. `--resume` re-enters from that file when it shows a complete mid-session stop.

**The release review.** When the last open session of a plan closes, an agent that never saw the plan compares your original request with the finished change. It gives each requirement one verdict: DONE, PARTIAL, MISSING or N/A. The report `{Abbrev}-Release-Review.md` lands in the plan folder, and the session summary shows its counts beside the plan's own count. Each gap becomes a backlog item, and no verdict holds the plan back from COMPLETE. The agent reads a copy of the change in a temporary folder outside your project, so the default permission mode asks you before it does, and an unattended run in that mode skips the review. Add the system temporary folder to `permissions.additionalDirectories` once, or run in auto mode, and the review runs without a prompt. A review that cannot run says why in the summary. Commit your own open work before the first session starts, because the review counts uncommitted changes as the plan's work. To run a review again, delete the report and ask for a new one. Set `context.release_review` to `off` to switch it off.

A [plan chain](#plan-chain) ends by starting the [auto run](#auto-run), with no command typed.

#### Auto run

`/planwise run --auto-run` works through a plan session after session with no one at the keyboard. The start turn writes one run state file, `Plan-Runs/{run-id}.json`, in your plans folder and prints the run id. Then the plugin's hooks module compacts the context and starts each next turn.

```
/planwise run @path/to/Orchestration.md --auto-run [--max-sessions N] [--max-items N]
/planwise run --auto-resume <run-id> [--max-sessions N]
```

To run it unattended, launch it in the background. The settings file holds `{"permissions": {"denyInsteadOfPrompting": true}}`, so the host denies any prompt instead of waiting for an answer:

```
claude --bg --permission-mode auto --model <launch_model> --effort <launch_effort> --settings <settings file> "/planwise run @path/to/Orchestration.md --auto-run"
```

The start turn prints this line with `context.launch_model` and `context.launch_effort` filled in.

- **Caps.** The run stops after `context.auto_run_max_sessions` sessions, 10 by default. Set `context.auto_run_session_cap` to `off` to remove that limit. `--max-items` defaults to 20 filed items, and the run stops there too.
- **Going on after the session cap.** Change either key and resume the run, because the run reads both keys again at each session. The run reads the `config.yaml` of the checkout it started in, and the stop message names the file. `--max-sessions N` sets the cap of one run, at the start or on a resume, and overrides the keys for that run.
- **What a session files.** Each session records the bugs and deterministic errors it finds as candidates. At close it files them as backlog items. The last session of the plan also files the gaps of the release review. The backlog loop then works through the filed items before the next session starts. A transient error is retried and reported only.
- **No questions wait.** A question with a documented default takes that default. The run settles every other question by its own recommendation, or parks it when only you can settle it. It then goes on with the work that does not depend on the answer. `/planwise run --answer` asks you what is parked, and lets you overturn a decision. Set `context.auto_run_decisions` to `stop` to stop the run at such a question instead.
- **Stop and resume.** A stop prints the state file path and the resume command. Run `/planwise run --auto-resume <run-id>` to continue. When the stop also prints a `Checkout:` line, type the command in the folder that the line names, because the work of the run lies there. `references/auto-run.md` heading "The Checkout of a Run" says why.
- **Answer later.** `/planwise run --answer [plan]` asks you the questions that only you can settle, and shows each decision that the run took by its recommendation. You keep a decision or overturn it. It records your words in `Plan-Decisions/{plan}.json` in your plans folder and commits nothing. When the run stopped only because it waited for you, the command also starts it again. When its work lies in a git worktree, your session moves there first, or the command prints the folder and the command to type there. The final message of a run names what waits.
- **Worktree and landing.** Under `claude --bg` the run works in a git worktree. When the plan is complete, the run pushes the worktree branch onto `origin`'s default branch, as a fast-forward only. Starting the run is the authorization, and the config key `context.auto_run_land` (default `on`) turns it off. It never forces a push. A refused push prints the branch and the merge command, and `--land` lands the branch by hand.
- **Allow rule.** The run needs an allow rule for `mcp__planwise__build_plan` in your user, project or local settings. `/planwise init` offers to add it. The start turn warns when none exists, and it never writes your settings. It also warns when no rule allows the workflow launch, `Workflow(planwise:plan-bodies)`. You need that rule only with managed settings, or under a Team or Enterprise login, and only when the run does not start in auto mode.
- **Graceful degradation.** Without the hooks module the marker line prints and nothing else happens. Continue by hand with `/planwise run --auto-resume <run-id>`. Type it in the folder that the `Checkout:` line names. With no such line, type it in the folder where the run worked last.

#### How `run` works

```mermaid
flowchart LR
    A([Run command]) --> B[Confirm to start] --> C[Work through<br/>tasks] --> D[Get summary] --> E([Done])
```

---

## 5. `/planwise backlog`

**Triage and work your tracked items.**

```
/planwise backlog
```

Opens an interactive view of all your tracked items, scored and prioritized. For each item, you choose a route:

| Route | When to use | What happens |
|-------|-------------|--------------|
| **A — Direct Fix** | Small bugs, quick changes | An AI agent fixes it right away |
| **B — Task List** | Medium scope work | Breaks it into steps and works through them |
| **C — Session Planning** | Large features or overhauls | Designs the approach in plan mode, then builds a small item now or marks a large one `needs_plan: true` for `/planwise plan` |

**Filter your backlog:**

```
/planwise backlog --priority High
/planwise backlog --status IN_PROGRESS
/planwise backlog BUG-042
```

#### Refining named items

`/planwise backlog --refine <ids>` takes one item id or a comma-separated list. It runs the creation process's preflight, planner and author on the named items and asks any planner question in the same run. It then stops, so you read `git diff -- <item>` before triage. It commits nothing and sets no status except an already-met close. It is a different flag from the loop's `--refine-max N`.

#### Loop mode

Loop mode works through several items without you at the keyboard. Each session triages exactly one item. Then the plugin's hooks module compacts the context and re-enters `/planwise backlog` for the next item.

- **Q1** asks whether to loop. The default is No, a single session.
- **Q2** asks which items the loop covers: all eligible items, specific items you pick, or the top N by score.
- **The hooks module.** Looping needs a Claude Code build that loads the plugin's hooks module. No environment variable is needed.
- **Graceful degradation.** Without the module the marker line prints and nothing else happens. Continue by hand with `/planwise backlog --loop-resume <run-id>`.
- **Where state lives.** Each run keeps one file, `Backlog-Runs/{YYYYMMDD-HHMMSS}.json`, in your backlog folder. The run id is the file name without `.json`.
- **Answering skipped items.** `/planwise backlog --answer [item-id]` asks you each open question an item carries, with the item's context and the planner's recommendation, and records your answer in the item file. It changes no status and commits nothing.

After the setup questions, loop mode asks nothing. An item that needs a user decision is skipped. It gets a `### Q{n}. Loop decision (run …)` block under `## Open Questions` in its own item file, and its status returns to its pre-loop value. The end summary lists every such item, and `/planwise backlog --answer` answers it. Phase 8 files any lesson on its own. Refining is opt-in. An unrefined item is refined in place by the creation process only when you name it in specific mode, when the run's `--refine-max N` cap covers it (default 0), or when every open question it carries is answered. A refined item is built and verified in the same iteration, with no stop for design approval. An item whose blocker is still open is only designed. `--init --dry-run` previews the queue and its exclusions without writing a run file. Route C no longer authors a session plan, in an interactive run or a loop run: an item that needs one is marked `needs_plan: true` for a later planning session. One exception: with the hooks module, a loop run designs and implements an item that `--next` reported with disposition `plan` and that still routes to C, and starting the loop approves that plan. With the module, starting the loop also approves every other plan dialog in an iteration the module re-entered, until you type a message in it.

**Archival stays in sync.** Closing an item moves its file to `Archive/`, and re-runs are safe. The next `generate_backlog_index.py --write` renders the new link from the file's new location. If an item was closed by hand and its file left stranded, `backlog` detects the drift on open and offers to reconcile it — nothing is moved without your consent. It also detects a legacy `**Status:**` line that an older item writer left under an item's title, and offers to strip it, so frontmatter `status:` stays the only status field. `--no-check` skips both detect passes for fast triage.

#### How `backlog` works

```mermaid
flowchart LR
    A([Run command]) --> B[See prioritized<br/>items] --> C[Pick an item] --> D[AI works on it] --> E([Approve &amp; close])
```

---

## 6. `/planwise list`

**List all your plans and their status.**

```
/planwise list [--active] [--no-check]
```

Shows a table of every plan in your project. The table has five columns: Abbrev, Name, Status, Created and Last Updated.

A bare `/planwise list` renders the table when the skill loads, before Claude replies, so it uses no model tool calls. If your settings turn off skill shell commands, Claude runs one command to produce the same table. Each of `--active` and `--no-check` runs one command.

`--active` keeps only plans with the status `PLANNING`, `READY_TO_EXECUTE`, `REVIEWED`, `APPROVED`, `NEEDS_FIXES` or `IN_PROGRESS`.

Outside an initialised project, `list` says so and points you to `/planwise init`. It does not initialise the project.

`list` also cross-checks the index against a fresh render of every Master Plan and flags any drift before the table, offering to reconcile the index on the spot — nothing is written without your consent (`--no-check` skips the check). It prints "No drift detected" only after a full comparison. When the check could not compare every row, it says so instead. When the index is still hand-authored, it points you to [`/planwise upgrade`](#10-planwise-upgrade) and offers no write.

#### How `list` works

```mermaid
flowchart LR
    A([Run command]) --> B[Skill renders the table<br/>before Claude replies] --> C[See table of<br/>all your plans]
```

---

## 7. `/planwise lessons`

**Search and manage lessons learned.**

**Search your lessons:**
```
/planwise lessons database migration
```

**Capture a lesson mid-session:**
```
/planwise lessons capture
```

**Promote a lesson to a formal rule:**
```
/planwise lessons promote LL-003
```

Promotion lints what it generates before finalising it: content the new rule/skill/hook/agent cites instead of inlining is pulled in, and any instruction telling an agent to shell out for something a dedicated file tool already covers is repointed to that tool. The artifact that lands stands on its own.

**Curate lessons — categorise new ones and track promotions:**
```
/planwise lessons curate
/planwise lessons curate --phase=categorize
/planwise lessons curate --phase=promote
```

Curate runs two phases against your lesson set. Phase 1 sorts uncategorised lessons into the domain buckets defined in `config.yaml` (Database, Application Code, Process, Tooling — customisable), sets each lesson's origin, promotion target and check answer by asking the resolution matrix: whose artifact failed, and what fires when the failure recurs, and flags a lesson that spans several target types as a split candidate. Phase 2 lands `promoted` lessons whose owning backlog item has shipped — verifying the destination artifact exists and logging each one in the Rule Promotion Log, alongside your generated lessons index. Run `--phase=both` (the default) to do both at once, or scope to just one phase.

**Batch-draft promotion plans for a whole bucket:**
```
/planwise lessons promote-batch --category=A
/planwise lessons promote-batch LL-001,LL-002,LL-003
/planwise lessons promote-batch --all-documented
/planwise lessons promote-batch --category=A --dry-run
```

Where single-lesson promote acts immediately, `promote-batch` plans the promotion of many lessons at once — grouping them by domain bucket and drafting backlog items (BBs) that describe the rules to be created, with the WRONG/CORRECT examples from each lesson inlined. Execution happens later via `/planwise backlog`. Add `--dry-run` to see the grouping plan without writing any files.

**The lesson lifecycle.** Lessons graduate through `documented → promoted → applied | rule` (plus `orphaned` for content whose owning item closed without landing it, `superseded` for a lesson a newer one replaces, and the final `discarded` for a lesson whose owning item closed with the decision not to land it); the vocabulary is declared as `lesson_statuses:` in `config.yaml`, beside the backlog `statuses:`. When `promote-batch` fully captures a lesson into actionable backlog item(s), the lesson flips to the stable `promoted` status and moves to the archive right away — the backlog item becomes the live owner of the work (archived ≠ landed). When that item ships, `curate --phase=promote` lands the lesson as `applied` or `rule`. A lesson promoted one at a time skips the middle state and lands directly.

> **What are lessons learned?** When something goes wrong (or right!), planwise can capture that insight so you don't repeat mistakes or forget what worked.

> **Curate before you batch-promote.** `promote-batch` will refuse to run if any lessons in the master index aren't yet categorised. Run `/planwise lessons curate --phase=categorize` first to keep the bucketing file in sync.

#### How `lessons` works

```mermaid
flowchart LR
    A([Run command]) --> B[Search, capture,<br/>promote, curate,<br/>or batch-draft] --> C([Done])
```

---

## 8. `/planwise doctor`

**Audit your project's planwise health — read-only unless you explicitly opt in to cleanup.**

```
/planwise doctor
```

`doctor` opens with a version-state gate, then runs a set of read-only checks and prints a report. A bare `doctor` never writes a file and exits cleanly even when it flags something:

- **Version-state gate** — before any diagnostics, verifies the project is initialized and the pinned `plugin_version` matches the installed plugin; when it doesn't, recommends `/planwise init` or `/planwise upgrade` and stops there. It also prints a non-stopping advisory when the running copy is not the project's marketplace install. The advisory never changes the gate's verdict.
- **Rule scope** — lists any `.claude/rules/**` still scoped to plan/backlog/lessons paths. These inject into every plan-brief read and can overflow a 200K-window task-runner, so `doctor` flags them with their size.
- **Token Saver overhead staleness** — reports the stored `/context`-measured overheads and flags them stale after a plugin upgrade or a change in your agent/skill count.
- **Read-gate scan** — checks your active plan's files against the Read-tool limits (the ~25K-token page cap on text, plus the 256 KiB byte cap) and flags any over one default Read page. A flagged file stays readable: read it whole with `allow_large` (Claude Code v2.1.296 or later), in pages, or by Grep. A split is advice, not a gate.
- **CLI-version drift** — reports when your CLI build has moved past the version `verified_cli_version` in `config.yaml` was last measured against. `/planwise init` probes `claude --version` to set it. `/planwise upgrade` refreshes it whenever the plugin version changes. The stage only reports. It never writes.
- **Stale de-scoped rule sweep** — finds rule copies left behind in `.claude/rules/planwise/` by older versions; those rules are now loaded on demand from the plugin instead.
- **Installed rule divergence lint** — classifies every still-installed rule against its shipped counterpart: a stale copy of an older shipped version (run [`/planwise upgrade`](#10-planwise-upgrade) — it refreshes it safely), a genuine customization (re-home it — never delete), or not analyzable (diff it manually).
- **Orphaned agent mirror sweep** — flags agent copies under `.claude/agents/` left behind by older versions that mirrored agents into the project; agents now run directly from the plugin, so copies you never edited are safe to remove.
- **Index drift audits** — compares the plans index with the generator's render of every Master Plan, and says so loudly when nothing could be compared. It also checks the backlog index against archival state, and the lessons index against its ID counter.
- **Feedback capability probe** — checks the three gates that decide whether [`/planwise feedback`](#12-planwise-feedback) actually posts (`feedback.enabled`, `gh` resolvable on PATH or at a known install location, `gh` authenticated) and names the one-line remedy for each unmet gate. The fallback is silent by design, so without this check a consumer can draft reports for months believing they were filed.
- **Upgrade recovery-leftover sweep** — walks the backup, transfer, and conflict directories that past [`/planwise upgrade`](#10-planwise-upgrade) runs left behind. They accumulate per upgrade and nothing purges them on its own, so the sweep sorts each one into what still needs you (unresolved conflicts, transferred customizations awaiting a re-homing decision) and what is now discardable (pre-change backups, consumed caches).
- **Feedback directory presence check** — reports whether the directory your feedback drafts are written to actually exists. A project whose config predates the setting, or whose directory was removed by hand, would otherwise discover the gap only when the first draft failed to write.
- **Settings-grant sweep** — reads `.claude/settings.json` and `.claude/settings.local.json` for read-permission grants that point into the plugin cache. It never writes. [`/planwise upgrade`](#10-planwise-upgrade) is the only command that normalizes a grant, and only after it asks.
- **Thrifty-sonic env var sweep** — checks that `CLAUDE_CODE_THRIFTY_SONIC` is `"false"` in both your user and project `settings.json`. It never writes. [`/planwise upgrade`](#10-planwise-upgrade) offers to set it, and `/planwise init` sets it for new projects.
- **Task-tools advisory** — reports whether the Claude Code Task tools are available in this session. Newer model families omit them, and `/planwise run` then tracks progress in its recovery file only. The report names the setting that turns them on and never edits it.
- **Backlog item body-status audit** — finds a legacy `**Status:**` line left under an item's title, so the frontmatter `status:` stays the only status field. It strips a line only after you consent.
- **Backlog index shape audit** — classifies your backlog index as generated, hand-authored, or unrecognized, flags a changelog only when a re-split would change its layout, lists any kept-whole oversized entry as `oversized entry:`, and names the fix: [`/planwise upgrade`](#10-planwise-upgrade) for a hand-authored index, or `migrate_backlog_index.py --split-changelog` for a changelog a re-split would change.
- **Lessons index shape audit** — classifies your lessons index as generated, hand-authored, or unrecognized, and names the fix: [`/planwise upgrade`](#10-planwise-upgrade) for a hand-authored index.
- **Plans index shape audit** — classifies your plans index as generated, hand-authored, or unrecognized, counts what a migration would move, and names the fix: [`/planwise upgrade`](#10-planwise-upgrade) for a hand-authored index.
- **Project read-gate scan** — checks your `.claude/` rules, agents and skills, and every in-progress plan's files, against the same Read-tool limits. For each file it flags, it names the open backlog item that tracks it, or prints a line to file one.
- **Section-citation check** — resolves your own rules' citations of plugin reference sections against the installed plugin. It reports each citation whose section moved or no longer exists, so you can repoint it after an upgrade.
- **Config keys** — lists any of `project.planwise_root`, `plans_dir` or `backlog_dir` that is missing from `config.yaml`. [`/planwise upgrade`](#10-planwise-upgrade) fills them in. It also flags a `context.launch_model` or `context.launch_effort` value that the auto-run launch line cannot use.

**Opt-in writers:** three `doctor` flags write, and none runs unless you ask for it by name. Two clean up; the third creates one missing directory. The index and body-status audits also offer a fix, which runs only after you say yes.

| Invocation | What it changes | What it never touches | Backup + audit log |
|---|---|---|---|
| `/planwise doctor --prune-stale` | Deletes only what the stale-rule sweep and the mirror sweep flagged as provably removable | Any rule or agent copy carrying content of your own — always preserved in place | `{planwise_root}/upgrade-backups/prune-{date}/`, beside a `PRUNED.md` log |
| `/planwise doctor --prune-upgrade-leftovers` | Deletes only the leftovers the recovery sweep flagged as discardable — pre-change backups and consumed caches | Unresolved conflict sidecars and transferred customizations — never offered for deletion, no matter what | `{planwise_root}/upgrade-prune-logs/upgrade-leftovers-{date}/`, beside a `PRUNED-LEFTOVERS.md` log |
| `/planwise doctor --create-feedback-dir` | Creates the feedback drafts directory the presence check reported missing — that one directory, nothing else, and only after you confirm | Any existing directory or its contents; it never renames, never deletes, and never runs when the directory is already there | None — it only adds an empty directory, so there is nothing to back up |

Both pruners copy every path into their run's log folder before removing it, so a prune stays recoverable. A copy that fails leaves the original in place rather than delete without a backup, and a same-day rerun gets its own numbered folder instead of overwriting an earlier run's log. The two prune flags target unrelated artifact classes and write to separate log roots, so one is never a shorthand for the other. `--prune-upgrade-leftovers` confirms with you once per class of leftover before it removes anything, and accepts `--prune-classes` to narrow the run further — `--prune-classes inert` drops the consumed caches and keeps the backups.

Run it any time for a quick health check — especially right after a [`/planwise upgrade`](#10-planwise-upgrade).

#### How `doctor` works

```mermaid
flowchart LR
    A([Run command]) --> B[Version gate] --> C[Read-only checks:<br/>rules, mirrors, indexes,<br/>overheads, read gates] --> D([Get report])
```

---

## 9. `/planwise token-saver`

**Toggle Token Saver mode and manage per-plan overrides.**

Token Saver is an optional budget mode that keeps each task session lean — under a ~150K carrying-cost target — instead of letting context balloon across turns. When it's on, planwise:

- **Sizes tasks by carrying cost**, warning (or splitting) a task whose Required Context would push a runner past its measured budget.
- **Flags files that are too large to read in one pass** — a file over one default Read page (~25K tokens) or at the 256 KiB byte cap is flagged. It stays readable: read it whole with `allow_large: true` (Claude Code v2.1.296 or later), in `offset`/`limit` pages, or by Grep. A split is advice, not a gate. Measure any file yourself with `scripts/measure_files.py` (KiB + estimated tokens + gate level per file). (This is a separate gate from the budget: a file can fit the budget yet still be unreadable in a single Read.)
- **Routes a genuinely oversized, indivisible file to the 1M (Opus) window** via a `1M-exception` marker — but only for a *cost*-reason overflow. A file that is too large to *read* is never fixed by the bigger window (the Claude 5 tokenizer hits the page cap on fewer bytes than Haiku 4.5's); it is paged or refactored instead.

**Toggle it anytime** — you don't have to wait for an init or upgrade:

```
/planwise token-saver on        # enable + re-measure overheads
/planwise token-saver off        # disable (verified no-op — no scan, no ladder)
/planwise token-saver status     # report the default, when it was measured, and staleness
```

- **`on` re-calibrates.** Enabling re-captures a live `/context` report so the measured overheads reflect your current install — the same calibration `/planwise upgrade` runs. (If the capture can't run, it falls back to conservative defaults and tells you to re-run from an interactive session.)
- **`off` is a verified no-op.** Disabling turns the budget engine off cleanly — no read-gate scan, no task-budget ladder, no exceptions — and leaves the measured overheads in place for a future re-enable.
- **`status` is read-only.** It prints the project default, the date it was measured, and whether that measurement is stale (after a plugin upgrade or an agent/skill count change), recommending a one-command re-measure.

**Override it for a single plan.** `context.token_saver` in `config.yaml` is the project-wide default. A single plan can opt in or out independently via a `Token Saver:` field in its Master Plan — without changing `config.yaml` and without recalibrating (the measured overheads are project-level, since there is one `/context` calibration per install):

```
/planwise token-saver on --plan MyFeature        # override one plan ON
/planwise token-saver off --plan MyFeature        # override one plan OFF
/planwise token-saver --plan MyFeature inherit    # drop the override → re-inherit the default
/planwise token-saver status --plan MyFeature     # show the plan's effective value
```

**Thresholds are measured, not guessed.** The budget is keyed to your install's real footprint: `/planwise init` and `/planwise upgrade` capture a live `/context` report and write the measured overheads into `config.yaml`, and the per-task ceilings are derived from those numbers. Toggling only flips enforcement on or off; the budget numbers always come from a real measurement. Run [`/planwise doctor`](#8-planwise-doctor) any time for a read-only audit of those numbers.

#### How `token-saver` works

```mermaid
flowchart LR
    A([Run command]) --> B[on / off / status<br/>± --plan] --> C[Flip + re-measure,<br/>or just report] --> D([Done])
```

---

## 10. `/planwise upgrade`

**Refresh installed rules and config after a plugin update.**

When a new plugin version is published, upgrading happens in two stages:

1. **Refresh the plugin source**

   ```
   /plugin marketplace update
   /plugin install planwise@planwise-marketplace
   ```

   This updates the plugin's handlers, references, templates, and scripts to the latest version. Files Claude reads directly from the plugin directory are now current.

2. **Propagate updates into your project's `.claude/` directory**

   ```
   /planwise upgrade
   ```

   `/plugin install` does not refresh the rules in `.claude/rules/planwise/` — those were installed during `/planwise init` and are skip-if-exists thereafter, except the two [style rules](#style-rules), which `/planwise upgrade` installs, refreshes, and removes by config key. (Agents need no propagation step at all: they run directly from the plugin, invoked as `planwise:<name>`, so Stage 1 alone updates them.) `/planwise upgrade`:

   - Bumps the pinned `plugin_version:` in your `config.yaml`
   - Migrates a hand-authored backlog, lessons or plans index, backing up every file first. A refusal names the fix.
   - Adds any new top-level config keys (the additive merge previously available via `--migrate`), including the `upgrade:` block described below
   - Fills in a missing `project.planwise_root`, `plans_dir` or `backlog_dir` with the folders planwise already used. A re-run changes nothing.
   - **States the drafting behaviour once:** when the config has no `feedback.drafts` key, the upgrade asks about `feedback.drafts` and `feedback.enabled`, writes the answers (or the `notify` default when unattended), and prints a `Feedback drafting:` entry once.
   - Backfills missing lessons scaffolding — seeds the generated lessons index (hub, overflow leaves, Archive shards) and the categorization file that gates `lessons curate` / `promote-batch` when either is absent (idempotent; an existing file, customised or not, is preserved verbatim)
   - Refreshes installed rules whose local body still matches the previously-shipped body
   - **Auto-adopts stale copies:** a diverged file whose content is a clean structural subset of the newer shipped version (an old copy you never edited, that the plugin has since grown), or matches a body an earlier release shipped, is refreshed in place — rules keep your `paths:` line. Before any overwrite or removal, the pre-change file is copied under `{planwise_root}/upgrade-backups/<from>-to-<to>/` (with a `DISPOSITIONS.md` log), so every automatic disposition is recoverable even without git
   - **Hands off customisations per `upgrade.customization_handoff`:** under `report+relocate` (the shipped default), a file that carries content of your own is first transferred verbatim — with a provenance header — to `{planwise_root}/upgrade-transfers/<from>-to-<to>/` as a dormant preservation document (outside `.claude/rules/`, never loaded as a rule), the transfer is verified by reading it back, and only then is the shipped body adopted in place. Under `report` / `report+issue` — or whenever a transfer, backup, or adoption write fails, or the verdict isn't analyzable — the file is preserved in place and a `.new` sidecar is written under `{planwise_root}/upgrade-conflicts/<from>-to-<to>/` for manual merge. Either way, your content is never destroyed. Each later upgrade also re-reads the transfer files an earlier upgrade left behind and compares each with the current shipped file. It prints one verdict per file, and it offers to delete a file only when the shipped file now carries its content, or the file holds an earlier shipped body with no edits, after your confirm
   - **Retires de-scoped rules:** author-time rules that are now loaded on demand from the plugin's `references/` are removed from `.claude/rules/planwise/` when your installed copy is untouched **or is a high-confidence stale subset** of the grown shipped reference, or matches a body an earlier release shipped (backed up first). Under `report+relocate`, a copy with content of your own is transferred to `upgrade-transfers/` before removal; under the conservative handoff modes it is **preserved byte-for-byte with an action-required notice**. A copy whose only edit is its `paths:` line is preserved while `upgrade.descope_preserve_paths_edits` is `true` (the default) — re-home it as a project-local rule, re-scope its `paths:`, or upstream the change.
   - **Re-calibrates Token Saver** overheads (the same `/context` capture `token-saver on` runs) so the budget tracks your current install.
   - **Recommends the to-do list tools:** when `CLAUDE_CODE_ENABLE_TODO_TOOLS` is absent from the project settings, the upgrade recommends adding it. An unattended run adds it.
   - **Over-scope advisory:** after upgrading, the script lists any `.claude/rules/**` still scoped to plan/backlog/lessons paths. Run [`/planwise doctor`](#8-planwise-doctor) any time for the full read-only report.

   See `handlers/upgrade.md` for the full workflow. The skill's preflight prints an upgrade card first; the handler is its fallback.

> Running `/planwise init` after a plugin update detects the pinned-version drift and surfaces a SKIPPED row pointing at this command, so the prompt is reachable even if you forget the recipe.

**A note on "already up to date":** this comparison is entirely local — it checks your pinned `plugin_version:` against the plugin files already sitting in your local cache, never the marketplace source directly. If you haven't run Stage 1's refresh in a while, `/planwise upgrade` can report "already up to date" even though a newer release exists upstream, because fetching new versions into the local cache is Claude Code's own job, not this plugin's. Run `/plugin marketplace update` + `/plugin install planwise@planwise-marketplace` periodically so the comparison has something current to compare against.

**The update banner.** With the hooks module loaded, each interactive session start checks whether the running plugin, the installed copy or your project's `plugin_version:` pin is behind. When one is, a banner appears above the prompt with three buttons. `Update Now` runs the plugin update, or `/planwise upgrade` when only the project pin is behind. Before the plugin update, it checks that the local marketplace copy reached the newest release. When Claude Code's refresh left that copy behind, `Update Now` fast-forwards it with `git pull --ff-only`, and only when the copy has no local changes. When the copy stays behind, or the update installs no newer version, the banner stays and the transcript names the command to run in a terminal. `Later` hides the banner for now and `Dismiss` closes it. After a plugin update the banner offers `Reload` in place of `Update Now`. The check reads local files and asks GitHub for the release list at most once every 6 hours. The banner draws before the feedback cards. A feedback card waits until you hide or close the banner.

Set the `update_check` plugin option with `/plugin configure`. `on` runs the check and shows the banner. `offline` makes no GitHub request and still compares local files. `off` runs nothing. An unset value reads as `on`.

Without the hooks module, update by hand. Run `claude plugin update planwise@planwise-marketplace`, restart Claude Code, then run `/planwise upgrade`.

---

## 11. `/planwise help`

**Show all available commands at a glance.**

```
/planwise help
```

Shows all available commands and links to this full user guide — served inline by the `/planwise` skill router rather than a separate handler file.

#### How `help` works

```mermaid
flowchart LR
    A([Run command]) --> B[See command list<br/>&amp; docs link]
```

---

## 12. `/planwise feedback`

**Report a planwise bug, lesson, or idea upstream.**

```
/planwise feedback
```

Walks you through a short prompt — bug, lesson, or idea — and drafts a submission from what you type. Only your answers to the prompt go into the draft; file contents, repo paths, and config values are never included.

**On by default, and an interactive run asks first.** Posting upstream requires `feedback.enabled: true` in your `config.yaml`. A manual interactive run also requires a confirmation that shows any possible duplicates found in the tracker, then the exact body, before anything is sent. You can post as a new issue, comment on an existing one instead, or cancel. The engine suggests a comment only on an open issue that its maintainers have not taken in yet. That issue must also be of your report's kind, and its title must be on the same subject. Every other match gets a new issue that names it. While `feedback.enabled` is not `true` (the key is absent or set to `false`), an interactive `feedback` run offers to set it to `true` for you, or to keep only the draft. With posting on, Auto Mode, backlog loop sessions and harvest post without asking, once `prepare-post` passes. A blocked draft gets a `.blocked` record. Fix it, then use `/planwise feedback --drafts` or `--post <draftId>`. With posting off, the draft stays on disk and the run prints the file path instead.

**Privacy.** The submitted body never contains your file contents, repo paths, or config values — only what you wrote in the prompt. If `gh` isn't installed, isn't authenticated, or you decline the post, your draft is preserved locally and the issues URL is printed so you can file it by hand.

**Needs the [GitHub CLI](https://cli.github.com/) (`gh`) to post directly** — see [Requirements](#requirements) for the install command and the two gates that follow it. `/planwise init` and `/planwise upgrade` offer to install it when it's missing — always as a question, never silently. Because the draft fallback is silent by design, [`/planwise doctor`](#8-planwise-doctor) also probes all three posting gates (`feedback.enabled`, `gh` resolvable on PATH or at a known install location, `gh` authenticated) and tells you whether reports are actually posting or quietly landing in your local feedback directory (`Feedback/` by default).

#### How `feedback` works

```mermaid
flowchart LR
    A([Run command]) --> B[Answer bug/lesson/idea<br/>prompt] --> C[Review draft &amp;<br/>duplicates] --> D([Confirm &amp; post/comment,<br/>or save locally])
```

#### Checking status and archiving posted drafts

```
/planwise feedback --status
/planwise feedback --sweep
```

`--status` lists every local draft in `Feedback/` and whether it's been posted — a marked draft shows its issue number, state, and title (one read-only lookup per issue); a draft with no marker is listed as not known to have been posted, since it may have been filed by hand instead of through this command. It makes no changes and asks no questions.

`--sweep` finds drafts already marked posted and offers to archive them — move each one, together with its marker, into `Feedback/Archive`. It never deletes anything, and it never touches a draft with no posted marker. It always lists the candidates first; nothing moves until you confirm, and Cancel is the pre-selected default. On a non-interactive session, including Auto Mode, it lists the candidates and stops without moving anything.

### Drafts Claude writes for you

While you work, Claude may notice a planwise bug, lesson, or idea and save it as a feedback draft in your feedback directory, without interrupting you. A draft is never sent until you approve it. On the typed `--post` and `--drafts` routes, the per-draft question is your consent. Run `/planwise feedback --drafts` to review the queued drafts and post, edit, or discard each one (`--all` also lists discarded and posted drafts). Run `/planwise feedback --post <draftId>` to review and post one named draft. `<draftId>` is the `draft_id` frontmatter value, the same id that `scripts/feedback_drafts.py discard|promote <id>` take. The `feedback.drafts` key in `config.yaml` sets the behavior: `notify` (the default) tells you a draft was saved, `quiet` saves it without a message, and `off` writes no drafts. Drafts sit in the main checkout's feedback folder, including drafts from a linked git worktree, and `/planwise init` adds a `.gitignore` line for them.

Through its hooks module, which Claude Code loads by default, the plugin also registers the tool `mcp__planwise__draft_feedback`, which Claude calls silently. It writes the same draft file, so `/planwise feedback --drafts` reviews tool-written and hand-saved drafts together. Setting `feedback.drafts: off` registers no tool. The same module answers every plan-mode dialog of a loop iteration it re-entered in a run started with `--plan-exit`. A message you type, or send by Remote Control, in that iteration hands both plan dialogs back to you. A loop passes `--plan-exit` whenever the module is loaded, and the backlog phase of an auto run always passes it. In an older run file with no `plan_exit` key, it answers only for a next queued item with disposition `plan`, and the item taken instead of a skipped one in the same turn is still covered. It also answers the next message after `/planwise plan --plan-mode`, but only when that message starts within 5 minutes, and whatever it says is covered. `handlers/backlog-Part-2-LoopMode.md` § Route C in a loop run lists its limits. The module also answers the permission check when the main session launches the plan-bodies workflow by name, so no dialog opens for that launch. It leaves a denied check, every other workflow, an inline script, a script path and a subagent's call as they are. Claude Code's built-in guard `cc-plugin-sec-default` changes both. It loads with managed settings, or under a Team or Enterprise login. The launch then asks you in default mode, and auto mode decides it in auto mode. The plan-mode dialogs wait for you. `references/auto-run.md` § Guards in an Auto-Run Turn gives the measurement.

When the tool queues a draft, meaning the helper admitted it, the card component `hooks/feedback-card.tsx`, which the hooks module (`hooks/register.ts`) loads, shows a review card above the prompt. A draft the helper refuses shows no card. The card opens with a `Planwise Plugin for Claude Code` badge, names the draft's kind and title, and previews its first lines. Press `1` to review the queued drafts, `2` to post this draft, or `0` to dismiss the card. Your press on `2` is the consent for that draft, and no question follows it. The press posts an issue, or a comment when the draft matches an open issue. It runs the post script directly, outside the permission check, so a `permissions.deny` entry does not stop it. The press is your own action. The card follows your session: when the session leaves a git worktree that is then removed, the press uses the config of the folder the session is in now, and prints one line that names it. When the draft is no longer queued, because it was posted another way or discarded, the press clears the card and posts nothing. Press the key when the prompt is empty, or focus the band with ctrl+x tab. A digit typed into a prompt that already holds text stays text. The card shows for at most the first three drafts of a session, and it yields to a survey, to a running turn and to the update banner. At session start a queued draft's card waits for the update check, for at most 5 seconds. A draft that replaces one you have not seen yet does not use up one of the three. After you dismiss two cards, it offers to turn drafts off. Answer `Turn off` to run `scripts/feedback_drafts.py disable-drafts`, which sets `feedback.drafts: off` in the `config.yaml` of the folder the session is in, or in the draft's own config when that folder holds none. The card prints the path it wrote, and the change takes effect next session. If the helper cannot write a valid config, nothing changes and drafts stay on. Any other answer keeps drafts on. The card appears on the terminal and desktop surfaces only.

---

## 13. `/planwise harvest`

**Run the lesson-to-artifact chain end to end, unattended.**

```
/planwise harvest [<scope>] [--dry-run] [--resume] [--max-items=N]
                  [--include-existing] [--no-auto-approve]
```

`harvest` chains four stages together so you don't have to run each by hand: it categorises your documented lessons into their domain buckets, promotes them in batch into backlog items, processes each resulting item through the triage handler, then lands the lessons whose owning items shipped. The order is forced — the final stage can't land a lesson until the per-item stage has flipped its owning item to COMPLETE.

1. **Categorise** — sync the categorisation file and set each lesson's origin, promotion target and check answer.
2. **Promote** — resolve the scope, group lessons by bucket, draft the backlog items, and capture each lesson.
3. **Process** — pre-flight, triage, route, and dispatch a foreground agent for every item this run created.
4. **Land** — set the final status and artifact pointer on every lesson whose owning item reached COMPLETE. A lesson whose owner decided to discard it takes `discarded` and never lands.

A bare `/planwise harvest` is a **read-only report** — the uncategorised lessons, whether the promotion gate would block, and the exact invocation to run next. `--dry-run` plans the whole run and writes nothing; `--resume` picks back up at the last completed stage. Advance approval is on by default so the chain can run unattended (`--no-auto-approve` turns it off) — the safety net either way is the same one: `harvest` makes no commits, ever, so every change it lands sits in your working tree for a single `git diff` review at the end of the run.

#### How `harvest` works

```mermaid
flowchart LR
    A([Run command]) --> B[Categorise<br/>lessons] --> C[Promote to<br/>backlog items] --> D[Process &amp;<br/>route each item] --> E[Land completed<br/>lessons] --> F([Working-tree diff<br/>to review])
```

---

## Quick reference

| Command | What it does |
|---------|-------------|
| `/planwise init` | Set up planwise in your project (once) |
| `/planwise plan [name]` | Create a new session plan (with `context.plan_auto_run`, the chain continues into review and the auto run) |
| `/planwise plan --scaffold [abbrev]` | Build a plan from a Discovery phase |
| `/planwise plan --plan-mode <prompt>` | Design first, then write the plan files. Under `claude --bg` it needs no one present, except with managed settings or a Team or Enterprise login |
| `/planwise review` | AI-review a plan before running it |
| `/planwise run` | Execute a planned session |
| `/planwise run --answer [plan]` | Answer the questions that an unattended run or plan chain left for you, and review the decisions that it took |
| `/planwise backlog` | Triage and work on backlog items (optionally one per session, looping) |
| `/planwise list [--active] [--no-check]` | See all plans and their status (no model tool calls without a flag) |
| `/planwise lessons` | Search the lessons learned index |
| `/planwise lessons capture` | Capture a lesson mid-session |
| `/planwise lessons promote <id>` | Promote one lesson to a rule/skill/hook/agent |
| `/planwise lessons curate [--phase=X]` | Categorise new lessons and log promotions |
| `/planwise lessons promote-batch <scope>` | Plan promotion of many lessons as backlog items |
| `/planwise doctor` | Audit install health — version gate, stale/diverged rules, orphaned agent mirrors, index drift, backlog/lessons/plans index shape audits, backlog item body status lines, feedback capability, Token Saver staleness, upgrade leftovers (`--prune-stale` and `--prune-upgrade-leftovers` clean up, `--create-feedback-dir` creates the missing drafts directory, each opt-in) |
| `/planwise token-saver on\|off\|status` | Toggle Token Saver mode anytime (`--plan` to override one plan) |
| `/planwise upgrade` | Refresh installed rules + config after a plugin update |
| `/planwise help` | Show available commands and link to user guide |
| `/planwise feedback` | Report a planwise bug, lesson, or idea upstream (`--status` to check posting state, `--sweep` to archive posted drafts, `--drafts` to review, post, or discard drafts Claude wrote; `--post <draftId>` to review and post one) |
| `/planwise harvest` | Run the lesson-to-artifact chain end to end, unattended |

---

## How it works under the hood

planwise is built entirely on markdown files and Python scripts — no databases, no servers, no external services. Everything lives in your project folder and gets version-controlled with your code.

### Custom agents

planwise uses sixteen specialized AI agents behind the scenes:

| Agent | What it does |
|-------|-------------|
| **review-discovery** | Measures the plan tree once at the start of a review — line and byte counts, heading map, and the check anchors every reviewer then cites |
| **structural-reviewer** | Validates plan file structure, naming, and cross-references |
| **plan-reviewer** | Deep content review — task specs, estimates, dependencies |
| **task-runner** | Executes individual tasks during DELEGATED plan runs |
| **fix-agent** | Applies targeted code fixes for small backlog items |
| **rule-comparator** | Classifies a diverged installed rule against the shipped version during `/planwise upgrade` — stale copy vs. genuine customization |
| **backlog-preflight** | Proves backlog candidates against the live repository before anything is designed or filed |
| **backlog-planner** | Designs the solution for one backlog item: approach, numbered steps, verification, or the questions only the user can answer; never authors a session plan |
| **backlog-author** | Files or rewrites backlog items from the planner's designs, writes the executable sections and the `refined` flag, and regenerates the index |
| **backlog-item-classifier** | Drafts the map for the `/planwise upgrade` heading re-parent step: the core section for each item heading the synonym table cannot place, a short title for each over-cap title and a Summary for each item without one; writes only the map file and never edits an item |
| **plan-author** | Writes one plan session's bodies file from the metadata spec, the `plan_build.py keys` output and the plan-notes state file when plan authoring is delegated, then lints it; stops with the open questions when any remain |
| **plan-preflight** | Checks the metadata spec, the bodies folder, the plan bodies file and the notes file before the plan-bodies workflow starts any author, and reports the loaded plugin's root; writes nothing |
| **ei-extractor** | Extracts one sprint's Execution Input and its Deferred / Out-of-Scope Log from the Meta-plan's discovery sources when `/planwise plan --scaffold` fans out, copying content verbatim and reporting measured retention |
| **sprint-scaffolder** | Fills one sprint's rendered plan files, or one planned unit of at most 8 of them (Sprint Plan, Orchestration and Recovery files, task files, Sprint Signoff), from the metadata spec and the sprint's Execution Input; returns BLOCKED on a missing input and never executes the plan |
| **scaffold-harmonizer** | Runs once after every sprint is filled, restores template wording for the deviations the gate reports, and reports to the caller what a heading or line restore cannot fix |
| **release-reviewer** | Reviews a finished plan's change against the original requirements, from a packet folder alone, where it writes only `review.md`, and gives one verdict per requirement with a file and a function as evidence; never sees the plan |

You don't need to interact with these directly — they're called automatically when you use `/planwise plan`, `/planwise review`, `/planwise run`, `/planwise backlog`, `/planwise lessons`, `/planwise upgrade`, and `/planwise harvest`. Agents run straight from the plugin (invoked as `planwise:<name>`); nothing is copied into your project.

### Configuration

After running `/planwise init`, your settings live in `planwise/config.yaml`. Here are the key things you might want to customize:

| Setting | What it controls | Default |
|---------|-----------------|---------|
| `project.name` | Your project name (used in headers) | Set during init |
| `abbreviations` | Category prefixes for plans (APP, BUG, etc.) | 4 defaults |
| `scoring` | How backlog items are scored and ranked | Sensible defaults |
| `build_commands.default` | Command to verify builds after changes. An empty value means not configured | `""` |
| `build_commands.lint` | Lint command a gate runs on changed files. It also satisfies the lint half of the task-file lint. It may be the build command when the build fails on warnings. A gate runs a command that takes no file path as written | `""` |
| `build_commands.test` | Test command a layer gate runs. An empty value means not configured, and the scaffolded gate keeps its marker for the author | `""` |
| `context.token_saver` | Token Saver mode default (see [§9](#9-planwise-token-saver)) | `false` |
| `context.plan_authoring` | Who writes a plan's task bodies: `workflow` (the plan-bodies workflow, with no opt-in question), `delegated` (the plan-author agent, one session per dispatch) or `inline` (the plan handler itself) | `workflow` |
| `context.plan_inline_max_sessions` | The plan size gate: a plan spec with at most this many sessions authors its task bodies inline, whatever `context.plan_authoring` says. `0` turns the gate off, and a negative or non-numeric value falls back to `1` | `1` |
| `context.plan_auto_run` | Whether one `/planwise plan` continues into review and the [auto run](#auto-run) (see [Plan chain](#plan-chain)). `true` turns the chain on. No command-line flag does | `false` |
| `context.skip_review` | Whether `/planwise plan` skips the review, for every plan, chain or not. `true` skips it, a plan of 2 or more sprints included | `false` |
| `context.launch_model`, `context.launch_effort` | Model and effort level in the [auto run](#auto-run) launch line. The effort is `low`, `medium`, `high`, `xhigh` or `max` | `opus`, `high` |
| `context.auto_run_land` | Whether an [auto run](#auto-run) that completes its plan pushes its branch onto `origin`'s default branch. `on` pushes, as a fast-forward only. `off` pushes nothing. Any other value reads as `off` | `on` |
| `context.auto_run_questions` | What an [auto run](#auto-run) does with a filed item that holds an unanswered question. `leave-open` files the item with the question open, and the backlog loop excludes it. `stop` ends the run at the boundary with the stop `unanswered-question`. `assume` answers each question that names a recommended option, marked `Assumed:`, and never answers an item from a refused tool call. Any other value reads as `leave-open` | `leave-open` |
| `context.auto_run_decisions` | How an unattended [plan chain](#plan-chain) or [auto run](#auto-run) treats a question of its own. `recommend` takes the recommended option and records it as an assumed decision, and it parks a question that only you can settle. `/planwise run --answer` shows you both. `stop` stops the run or the chain at every question with no documented default. An absent key reads as `recommend`, and any other value reads as `stop` | `recommend` |
| `context.auto_run_session_cap` | Whether an [auto run](#auto-run) has a limit on its plan sessions. `on` stops the run at `context.auto_run_max_sessions`. `off` sets no limit. Any other value reads as `on` | `on` |
| `context.auto_run_max_sessions` | The number of plan sessions after which an [auto run](#auto-run) stops, as a whole number. A value that is no number or is below 1 reads as `10` | `10` |
| `context.release_review` | Whether a finished plan gets a release review: an agent that never saw the plan compares the original requirements with the diff and gives one verdict per requirement. `off` skips it, and the session summary records the skip. Any other value reads as `on` | `on` |
| `plan_names.folder_max`, `plan_names.file_max`, `plan_names.path_max` | Length caps, in characters, for the names `/planwise plan` generates: a sprint or session folder, a task file, and any generated path from the project root. The plan writer cuts an over-cap Name on a word boundary and refuses a plan whose path is still over `path_max` | `40`, `80`, `160` |
| `upgrade.customization_handoff` | How upgrade hands off files you've customised (see [§10](#10-planwise-upgrade)) | `report+relocate` |

**Cost of each `context.plan_authoring` mode.** Each row is one unattended planning run of the same small change: two files, under 10 lines, one session and one task. The runs used Claude Code 2.1.358 on 2026-12-24, plan tier `max`, Opus 5.6 at `high` effort, the plan review skipped, and the plan size gate off (`context.plan_inline_max_sessions: 0`).

| Mode | Wall time | Agents | Tokens | USD |
|------|-----------|--------|--------|-----|
| inline | 4 min 3 s | 0 | 3.51M | 2.91 |
| delegated | 4 min 4 s | 1 | 3.80M | 3.13 |
| workflow | 7 min 57 s | 4 | 6.72M | 4.69 |

The figures cover the plan phase only, from launch to the hand-off to the run. Most of the tokens are cache reads. One run per mode shows the order of size, not an average. At the default gate value of `1`, a plan this small takes the inline route in every mode.

### Style Rules

planwise installs two global rules that shape how Claude writes. `plain-language` asks for short sentences, active voice, and one term per concept. `plain-presentation` sets conventions for tables, lists, headings, and code blocks.

Both rules are on by default. `/planwise init` and every `/planwise upgrade` run install them. The location follows the install scope: `~/.claude/rules/planwise/` for `user`, otherwise the project's `.claude/rules/planwise/`.

Each rule has its own key in `config.yaml`:

```yaml
style:
  plain_language: on        # style.plain_language
  plain_presentation: on    # style.plain_presentation
```

A key accepts `on`, `off`, `true`, or `false`, in any case. A malformed value prints a warning on stderr and counts as `on`.

The two rules cost about 1,400 to 1,600 tokens per session: 1,560 by a conservative byte estimate, 1,418 measured with `/context` in another project before the credit line moved to this README. The rules are global, so spawned subagents receive them, except Explore and Plan subagents.

To turn a rule off, set its key to `off` and run `/planwise upgrade`. The change applies on that run, also when the plugin version is already current. The run removes an untouched copy and keeps an edited copy. An added `paths:` line counts as an edit. The run never removes a symlinked copy.

planwise installs no second copy when a file of the same name sits at the top level of `.claude/rules/` or `~/.claude/rules/`. It reports the existing copy.

`/planwise doctor` Stage 23 prints one line per rule and one token summary line. Each rule shows one state: `OK`, `DUPLICATE`, `CUSTOMIZED`, `MISSING`, `OFF`, or `MISMATCH`. It treats an `off` key as a finding to confirm and reports a rule that loads twice.

Evidence for `plain-language`: in a controlled comparison it gave shorter sentences on 10 of 10 test prompts. It won a blinded human read and passed all six correctness guards. A later rerun on one model at one repetition made 5 of 6 answers plainer and dropped a small amount of detail on 3.

Evidence for `plain-presentation`: it follows four published style guides. Structure checks and human review verified it. No prompt campaign tested it.

*Sources: Google developer documentation style guide, Microsoft Writing Style Guide, Chicago Manual of Style chapter 3, IEEE Editorial Style Manual for Authors.*

### Plugin file structure

```
planwise/                           # Plugin root
  .claude-plugin/
    plugin.json                     # Plugin identity
  skills/planwise/SKILL.md          # The /planwise command router
  handlers/                         # Subcommand handlers (init, plan, review, run, upgrade, doctor, token-saver, backlog, list, lessons, feedback, harvest; help is served inline by the skill router)
  agents/                           # 16 custom AI agents (invoked as planwise:<name>; not mirrored into the project)
  references/                       # Knowledge base documents (4 installed as path-scoped rules + 2 installed as global style rules + the rest handler-loaded in-place / consumed inline, incl. the de-scoped session/scaffolding/orchestration/conventions/verification rules)
  templates/                        # Markdown templates
  manifests/                        # Artifact manifest and agent history
  seed/                             # Index file seeds for init
  scripts/                          # Python scripts (backlog + index-reconcile utilities, init_project.py, token_saver.py, structural_compare.py, list_plans.py, skill_preflight.py (the zero-call list, the upgrade card and the plan Config Gate), scaffold_render.py (the plan skeleton render) and scaffold_plan.py (its command-line entry, the spec lint and the adapter that offers each name of the modules behind it), plan_schema_1.py and plan_schema_2.py (the format, the schema and the lint rules of a build spec), plan_spec_base.py (what every rule on a spec reads), plan_value_forms.py (the test of one value), plan_life_rules.py, plan_step_rules.py, plan_command_rules.py, plan_criteria_rules.py, plan_measured_rules.py and plan_answer_rules.py (the rules of version 2), shell_scan.py (the reader of a typed command), plan_headings.py (the heading and scope-line checks), plan_files.py (the search for the files of a plan), plan_names.py (the name caps and the built names), plan_build.py (the plan build driver: keys, lint, build, add-sessions, register) and plan_add_sessions.py (its add-sessions mode), plan_register.py (its register mode) and plan_chain.py (the plan chain's state file), lint_context_part.py (the lint of a Consolidated Context Part), discovery_repairs.py (the repairs table of a Discovery plan), auto_run.py (the auto run's state file), plan_decisions.py (the decision ledger of an unattended run) and plan_dependencies.py (the dependency reader it uses), release_review.py (the release review's requirements copy, packet and report check))
  hooks/                            # hooks.json and register.ts — the compaction-and-re-entry module for the backlog loop and the auto run (logic in loop/ and auto-run/); agent-guard.ts — the task-runner dispatch guard (plugin option agent_guard: reports by default, refuses when set to deny; refuses a spawn prompt with a surviving placeholder or a missing canonical constraint at either value; where Claude Code's built-in guard cc-plugin-sec-default loads, deny still refuses a Bash verb and a background spawn, but does not block a runner that stops unfinished) and the release-reviewer boundary (at every value it refuses a read or a write outside the packet folder, where the agent writes only `review.md`); update-check.ts and update-banner.tsx — the session update check and its banner (plugin option update_check: on, offline or off)
  examples/                         # Sample outputs
  config.yaml.template              # Config template
```

---

## Uninstalling

To remove the plugin:

```
/plugin uninstall planwise
```

To remove the marketplace:

```
/plugin marketplace remove planwise-marketplace
```

> **Note:** Uninstalling the plugin does **not** delete your `planwise/` project folder or any of your plans, backlogs, or lessons. Your data is always safe.

---

## Troubleshooting

**"Command not found" when typing `/planwise`**
- Make sure you installed the plugin from the marketplace
- Run `/reload-plugins` or restart Claude Code to activate newly installed plugins

**"Config not found" when running a subcommand**
- Run `/planwise init` first — most commands need the project to be initialized

**Python scripts show errors**
- Check that Python 3.10+ is installed: `python --version`
- If you see YAML-related warnings, install PyYAML: `pip install pyyaml`. It is optional for day-to-day use, but `/planwise upgrade` requires it — see [Requirements](#requirements)

**Plans or backlog seem out of date after a plugin update**
- Run the two-step upgrade recipe: `/plugin marketplace update` + `/plugin install planwise@planwise-marketplace`, then `/planwise upgrade` to propagate refreshed rules into your project

**`config.yaml` won't parse after an upgrade**
- Versions before 1.0.5 could leave `config.yaml` with a corrupted key after an upgrade. First get 1.0.5 or later (`/plugin marketplace update` + `/plugin install planwise@planwise-marketplace`). If `config.yaml` no longer parses, run `/planwise doctor` — it prints a `Config parse check` block naming the offending key and the fix when the corruption is a recognised one, before failing loud. Open `config.yaml`, find the line the report names, and delete any leftover indented lines still sitting beneath a single-line `{...}` value on that line — the value already carries them. Re-run `/planwise doctor` to confirm the file parses.

**`/planwise upgrade` or `/planwise doctor` can't find its own scripts**
- Your `config.yaml`'s `plugin_root:` still points at a cache directory that's been removed — a version-pinned path a later plugin update reaped. This is a manual pin repair and needs no working handler: edit `config.yaml` directly, set `plugin_root:` to your current plugin cache path (under `~/.claude/plugins/cache/planwise-marketplace/planwise` — either the version-agnostic parent or the current version's subdirectory), confirm the version by reading that path's `.claude-plugin/plugin.json` directly, then run `/planwise upgrade` normally — it repoints `plugin_root:` for you from then on.

**Token Saver always shows "uncalibrated" on Windows**
- The `/context` capture needs a real console; run `/planwise token-saver on` from an interactive Claude Code session so the measured overheads can be captured

**Not sure which command to use?**
- Run `/planwise help` to see all available commands and a link to the full user guide

**Something in planwise itself looks broken, or you have an idea**
- Run `/planwise feedback`, or open an issue directly at https://github.com/gabgoss/planwise/issues

---

## License

GNU Affero General Public License v3.0 or later (AGPL-3.0-or-later) — Copyright (c) 2026 Gabriel Gosselin. See the repository's `LICENSE` file for the full text.
