# Handler: /planwise plan — Part 4: Task Files and Estimates

**Part 4 of 4.** Read it between Part 2 and Part 3. See [`plan.md`](plan.md) for the full four-part pointer table, the Config Gate, the Required References, the index-shape gate and Step 0. [`plan-Part-2-GatherAndGenerate.md`](plan-Part-2-GatherAndGenerate.md) covers Steps 1-7. [`plan-Part-3-VerifyConfirmAndReview.md`](plan-Part-3-VerifyConfirmAndReview.md) covers Steps 8d-10.

This file covers **Steps 8-8c**: search the lessons, generate the task files, keep the lessons item of the checklist, and validate the token estimates.

---

## Workflow (continued)

### Step 8: Generate Task Files

**Steps 8 through 8e repeat for EVERY Orchestration file created in Step 6 — every session of every sprint, not one per sprint.** Finish one session's task files before moving to the next, and one sprint's sessions before moving to the next sprint. Step 8d (Update Plans Index) is the one exception: it runs once, after every sprint has been scaffolded.

In a chain turn, as [`plan.md`](plan.md) heading "Step 0: Detect Mode" defines it, each sprint ends its turn on the `--boundary --stage author` call of [`plan-chaining.md`](plan-chaining.md) heading "Author Turn".

**Search the lessons index for the artifact classes this plan will touch, before authoring task files.**

A plan that will author schema definitions, verification greps, generated notebooks, module docstrings, or any other recurring artifact class should search the lessons index for each class before writing task files, and cite the hits inline in the Required Context or Verification Commands of the tasks that touch them:

```
Grep  pattern='{artifact_class_keyword}'  path='{lessons_dir}'  glob='**/LL-*.md'  -i=true  output_mode='files_with_matches'
```

Capture is a store, not a channel — a lesson reaches a runner only when it is cited in the artifact that runner actually reads (a task file's Required Context, its Verification Commands, or a coordination-flag block).

A lesson sitting correctly indexed and uncited is delivered to nobody.

The payoff scales with repetition: a plan that repeats one task chain across several sprints misses the same lesson once per repetition unless it is cited.

**CRITICAL:** Create ONE task file per task in the Orchestration task list.

On the default path of Steps 4-7, `build` has already written one task file per task and its Task Files table row, and each task's text lives in its session's bodies file. The steps below are the fallback.

For each task, create a file using the [task-file.md](../templates/task-file.md) template.

**File name pattern:** `{Abbrev}-S{XX}-{YY}-{##}-{Agent}-{TaskName}.md` (`{XX}` = the sprint being processed, `{YY}` = the session being processed — both loop variables, neither a literal `01`)

After creating task files, update the Orchestration file's Task Files table with links.

> [!constraint] Repair a Built File in Its Bodies File, Then Rebuild
> WRONG — a built file needs several repairs after a lint or a scan, and each repair is its own `Edit` on that file. The next `build` prints `CHANGED:` and exits 2:
> ```
> Edit {Abbrev}-Master-Plan.md  … Edit {Abbrev}-Master-Plan.md   # one tool use per repair
> ```
> CORRECT — edit the bodies file or the spec, then run `plan_build.py build` once:
> ```
> Edit {Abbrev}-bodies-plan.md → plan_build.py build   # all repairs in one build
> ```
> A file no bodies file feeds takes the whole-file rule: `Read` the file once, then `Write` the whole corrected file once. Never apply the whole-file Write or `build --force` to a file listed under a Sprint Plan's `## Cross-Sprint File Touches`, because either discards a co-writer's change. Repair that file with targeted `Edit` calls. The rule's acceptance counts two figures, each with its basis: repair tool uses (each `Edit` or `Write` call) and distinct requests (each model response, which can carry several tool calls). Several `Edit` calls can share one request, so a whole-file Write can save tool uses and no requests.

### Step 8b: Keep the Template's Lessons Item in the Post-Session Checklist

The orchestration template is the one source of the lessons item. Each Orchestration file keeps this line from [orchestration.md](../templates/orchestration.md) verbatim in its `## Post-Session Checklist`:

```
- [ ] **Capture lessons** — ask "Were any lessons learned?" If yes, create lesson file and run the generator
```

Do not reword the line, and do not add a second lessons item. A plan review grades any other wording as template drift.

The next lesson id, the lesson file template and the required frontmatter are run-time detail. They live in [run.md](run.md) § Step 4.2: Lesson Capture, which the runner follows when it reaches this checklist item.

### Step 8c: Validate Token Estimates (Bottom-Up)

**Shared-context pre-pass (measure once, fan out):** Before computing per-task estimates, build the set of files cited in the Required Context of **two or more** tasks (group Required Context rows by file path across the whole session). For each such shared file, measure it **ONCE** — `measure_files.py` on the live file — and record its KiB and tokens once; then write the **IDENTICAL** `KiB` / `~Tokens` values into every citing task's row. A multiply-cited file's size is a single source of truth, never a per-task guess — otherwise one estimation error replicates silently into every citing task's Context subtotal and header `Estimated Tokens`. If a shared doc is edited during authoring, re-measure it and re-fan the new value into all citing rows, then re-roll the affected subtotals, headers, and session totals. The drift is direction-agnostic: an over-estimate merely inflates budgets, but an under-estimate can mis-route a file in the Token Saver Large-File Scan below or under-budget a DELEGATED dispatch.

**Default path: the build report carries the estimates.** The `estimates` gate of `plan_build.py build` runs the `--scan --write-estimates` write-back once per session, so run no scan command here. Read the `gate=estimates` line and its `sessions=`, `tasks=` and `failed=` figures. A `failed=` above 0 means a session's write-back failed. One detail line names each failure, so read that line, repair the cause in the bodies or the spec, and rebuild. Never hand-edit a built file.

The scan owns the content-class decision: it prices each row from the live file under the class its suffix gives, so a code file prices at the code ratio. It writes each resolvable row's `KiB` and `~Tokens` cells, every task's Context subtotal and `Estimated Tokens` header, the Orchestration Session Task List cell and `**Total Estimated:**`, and the Sprint Plan Sessions row. It also re-rolls the derived surface: the rows and total line of the Orchestration's `## Session Surface` block, the `KiB` and `~Tokens` cells of the Sprint Plan's `## Write-Set` table, and the `Count`, `KiB` and `~Tokens` cells and the `**Write-set total:**` line of the Master Plan. The render writes each task and Write-Set `Role` cell. The write-back changes only one kind: `READ (plan-time estimate)` becomes `READ` on a row it measured. Where no render ran, the author writes `READ`, `EDIT` or `CREATE` in each `Role` cell from the task's outputs. An output that exists is `EDIT`, one that does not exist yet is `CREATE`, and anything else is `READ`. A `READ` row whose file does not exist yet is `READ (plan-time estimate)`, as the render writes it. Nobody writes a size by hand. A flagged row of a task's Required Context, `CREATE` or `READ`, keeps its seed until the file lands. A Write-Set `CREATE` row takes the highest figure of a Required Context row that cites the path. A path that no row cites takes its measured size once it exists, and until then a share of its task's output tokens. A Write-Set or `### Write-Sets` table without these columns stays as it is, with no report. The write-back still re-rolls a `**Write-set total:**` line without that table once every sprint has a sized Write-Set. An Orchestration without the `## Session Surface` heading also stays as it is. With the heading, other columns or a missing total line are a reported failure. The rule never to hand-edit a built file covers these cells too. The scan prices every citing row from the same file, so the shared-context pre-pass above holds by construction. It leaves command-corpus, plan-output, missing, prose and qualified rows as authored, and reports each one. This mode computes no Warn levels. The `scan` gate of `build` runs the Token Saver Large-File Scan below, so read `gate=scan` for its result. Run that scan's command by hand only on the fallback path. Then apply items 2-5 below to the written figures.

**Fallback: the per-task measure loop.** When `build` did not write the tree, because `plan_build.py` is absent or the run took the per-template fallback, run this write-back once per session, from the project root, naming every task file of the session with its own `--task`:

```bash
python "{plugin_root}/scripts/token_saver.py" --scan --plan {plan_path} --write-estimates --task {task file} [--task {task file} ...]
```

`--dry-run` prints the changes and writes nothing. Exit 0 is success with or without changes. Exit 2 is a usage error (no `--task` refuses, as does a `--task` outside `{plan_path}`). Exit 3 is a failed write. When `token_saver.py` is absent or this command exits non-zero, measure with the steps below. For a row the scan left as authored, measure only that row with item 1.

For each task in the session, compute a bottom-up token estimate:

1. **Measure Required Context files:** Run `python "{plugin_root}/scripts/measure_files.py" {files...} --model {task's Agent} --md` over every file in the task's Required Context table — it reports each file's KiB and measured tokens and emits ready-to-paste table rows. Add `--content code` for a code file, so its price matches the scan's code class
2. **Convert to tokens:** For files that do not exist yet, estimate byte size ÷ the reading model's bytes-per-token ratio (≈2.9 prose, ≈2.7 code, ≈2.6 dense markdown; see [Per-Operation Cost Reference](../references/session-context-budget.md#per-operation-cost-reference)) — never lines × a rate
3. **Add output cost:** Estimate output generation tokens from the operation-level table. When the output enumerates a table's columns, price it by column count per `references/task-content-fidelity.md` §9.A.18 and write the arithmetic into the task's Context subtotal. When the output is one row per {entity}, price it from the count taken at scaffold time per `references/discovery-and-exit-criteria.md` §15.4, and declare the split per `references/task-content-fidelity.md` §9.A.7 when it crosses the target
4. **Compare:** If the bottom-up estimate exceeds the qualitative category estimate ([Task Sizing Categories](#task-sizing-categories) below), use the higher number
5. **DELEGATED check:** For DELEGATED tasks, verify `(task estimate + injected path-rule tokens + 54K overhead) < the dispatched model's window` per subagent. A subagent's window is set by its **dispatched model** (Haiku 4.5 200K, every other current model 1M), NOT the parent tier — a Haiku 4.5 runner is 200K even when the orchestrator is on Max. See `references/session-context-budget.md` [§ Subagent Context Window](../references/session-context-budget.md#subagent-context-window). This window check does not replace the per-task ceiling check: a task whose estimate plus the runner overhead exceeds the session target still carries `1M (cost)` in its `**Token Budget:**` exception field, whatever its dispatched model's window holds. The Token Saver Large-File Scan below fails an over-ceiling task that lacks it.

On the fallback path, update the task's `Estimated Tokens` field and the Orchestration Session Task List with the validated estimates. On the default path, the build wrote them. Where items 3-5 raise a figure, raise the task's `output_k` or `working_k` in the spec and rebuild.

#### Task Sizing Categories

The task-size thresholds below are expressed for the Pro tier. On Max, scale by the same ratio used for session limits — a "Too Large" task on Pro is ~80% of `practical_session_limit`. The "always split a task above 80% of one session" principle is tier-invariant.

| Task Size | Token Estimate (Pro) | Guideline |
|-----------|---------------------|-----------|
| Small | < 20K | Single file, simple lookup |
| Medium | 20-50K | Multi-file, code generation |
| Large | 50-80K | Complex analysis, multiple entities |
| Too Large | > 80K (Pro) / > 320K (Max practical) | **MUST SPLIT** |

**These categories are a cross-check, not the primary estimate.** Always compute the bottom-up estimate first, then compare against the category. Use the HIGHER of the two.

#### Token Saver Large-File Scan (gated on the **effective** Token Saver value)

Resolve the **effective** Token Saver value for THIS plan ONCE here — it gates the entire scan, and the resulting flags (`1M-exception`, etc.) are baked into the task files so the spawned runner never re-resolves. Read the plan's Master-Plan `Token Saver:` field (`on`→True, `off`→False, `inherit`/absent→None), then call `config_loader.get_effective_token_saver_config(config, plan_override)` — the per-plan override wins over the project `context.token_saver` default; the project key is the fallback. The measured overheads (`token_saver_runner_overhead`, `token_saver_session_target`, etc.) are ALWAYS project-level and never overridden per-plan.

When the effective `token_saver` is `true`, after the bottom-up estimate above, run a per-file large-file scan over **every** Required Context file in **every** task. This is the plan-author-time instance of the per-file warning ladder anchored in `references/task-content-fidelity.md` §9.A.8 (levels, formulas, and the `reason=cost|read` contract live there — read it before authoring the scan output). The scan folds the carrying-cost ladder and the two FIXED Read-tool gates into one verdict, so it also catches files that are unreadable in a single Read — including files a task will push past a gate once it edits them.

**Run the scan — do not hand-annotate it.** The scan is a shipped tool, not a procedure to reproduce by judgement:

```bash
python "{plugin_root}/scripts/token_saver.py" --scan --plan {plan_path} --config {config} [--json]
```

It walks every task file under `{plan_path}`, reads each task's assigned **Agent**, resolves every Required Context row to a path, classifies it, prints one recommendation block per Warn-or-worse file with the citing tasks, prints the backlog filing worklist, and **exits non-zero when any file lands Warn or Critical without a handled row, or when a task's `**Estimated Tokens:**` plus the runner overhead exceeds the session target and the task carries no `1M (cost)` or `1M-exception` flag**. It prints each such over-ceiling task as a `  - {task}` worklist line, and the plan is not built while one remains. A `read`-reason Critical row is handled only when its task records `exception: paged-read (read)` and the row carries `⚠ PAGED`. A handled row stays in the report and leaves the worklist. Add `--projected {path}={bytes}` for a file this plan will grow. Rows that are not files — a command corpus, a not-yet-written output, a glob — are reported by reason rather than classified.

Run it rather than reproducing it by judgement. Why a *correct* hand-written annotation is the worst case, with the WRONG/CORRECT pair, is [`references/task-content-fidelity.md`](../references/task-content-fidelity.md) §9.A.15.

The contract the tool implements, for reference when reading its output:

1. **Cost thresholds** are derived from the measured overhead, never hardcoded:

   ```
   thresholds = token_saver.derive_thresholds(
       session_target = context.token_saver_session_target,   # default 150000
       runner_overhead = context.token_saver_runner_overhead)  # measured by /planwise calibrate
   # → {available_per_task, critical, warn}
   ```

2. **Each Required Context file is classified** against the runner that will read it (the task's assigned **Agent** — tokens = bytes ÷ that model family's bytes-per-token ratio; the byte cap and line window are model-independent). For a file the **same task will modify**, the projected byte delta (projected added lines × the file's observed average bytes/line) is passed so a file that *will* cross a gate post-edit is flagged pre-emptively:

   ```
   verdict = token_saver.classify_file(
       path,
       model = <task's Agent, lowercased>,
       projected_added_bytes = <bytes this task adds to this file, else 0>,
       thresholds = thresholds,
       cli_version = <read_verified_cli_version(config path)>)   # context.verified_cli_version, "" if unrecorded
   # → {level, reason, bytes, tokens, lines}; level = max(cost_level, read_level)
   ```

   Token figures come from **bytes ÷ the reading model's ratio**. Never derive one from a line count: measured per-line rates range 7–365 tokens/line by content, so a per-line band under-reports exactly the dense index files this scan exists to catch.

3. **Emit a recommendation block per file** at **Notice / Warn / Critical** (Green files are silent), naming the driving `reason`:
   - **Notice** — advisory only. Docs/specs → note a Multi-Part split is advisable; code → note for awareness. No backlog item.
   - **Warn** (`reason=cost` ≥ `warn`, or `reason=read` ≥ 240 KiB / ≥ 22K model-tok) — recommend the remedy by file type (below) **and file a backlog item** via the consumer project's backlog mechanism (`handlers/backlog-Part-5-CloseAndFollowUp.md` Phase 7 create flow — generic, no project identifiers).
   - **Critical / `reason=cost`** (≥ `critical`) — warn + file a backlog item + flag the task **`1M-exception`** (dispatch on Opus / 1M) so the plan still completes; the file won't fit a lean task even alone.
   - **Critical / `reason=read`** (≥ 25K model-tok page cap OR ≥ 256 KiB byte cap OR ≥ 2,000 lines) — an advisory plus a backlog item, never a gate. A file over one default Read page has three read routes: read it whole with `allow_large: true` (Claude Code v2.1.296 or later), read it in `offset`/`limit` pages, or Grep for the section you need. Name `allow_large` only when the project's `context.verified_cli_version` is v2.1.296 or later. Below that version, or with no recorded version, the routes are pages and Grep only. The 2,000-line window is a defensive limit, not a measured harness stop, and `allow_large` is not shown to lift it. For a core or to-be-edited file, consider a split or refactor. That is advice: an over-cap file stays readable and blocks no work. Do **NOT** flag `1M-exception`: the 1M window does not raise the per-Read page cap, and the Claude 5 tokenizer trips it on *fewer bytes* than Haiku 4.5's.
   - The scan is **never a hard stop for a file** — a source-file Critical advises and files an item; it does not abort planning. The one exception is the task-level finding: an over-ceiling task without its 1M flag stops the build until the flag is added or the task is split. A task in a session the Master Plan's Session Completion Tracking table marks COMPLETE is listed as already run and does not stop the build.

4. **Differentiate the remedy by file type** in the recommendation:
   - **Code** → refactor into smaller modules.
   - **Doc / spec / Execution Input** → Multi-Part split (existing [Multi-Part Output Convention](../references/session-context-budget.md#file-size-limits)).
   - **Dense (notebook / minified / compressed JSON)** → measure precisely (`measure_files.py` auto-detects the notebook and json classes from the extension; minified files take the conservative text ratio) and extract only the needed sections.

5. **Generated artifacts the plan itself authors** that a runner MUST read — task files, Orchestration, Recovery, Consolidated Context parts, Execution Inputs, task Output files — carry a read-gate ceiling: a Multi-Part split is advised to keep them under one default Read page, and an over-ceiling one is a WARNING, never a gate, per `references/session-context-budget.md` [§ File Size Limits — Generated Artifacts](../references/session-context-budget.md#file-size-limits--generated-artifacts-binding). External source files the runner reads but does not generate stay advisory (warn + backlog + read tactics).

> [!constraint] Read-Reason Critical Is NOT `1M-Exception`-Resolvable
> WRONG — a Required Context file scans Critical with `reason=read`; the planner flags the task `1M-exception` and dispatches it to Opus, expecting the 1M window to absorb the file:
> ```
> # 280 KiB external doc → classify_file(..., cli_version=<v2.1.296 or later>) → {level: Warn, reason: read} (advisory; Critical only below v2.1.296 or with no recorded version)
> Task flagged: 1M-exception   ← WRONG: the per-Read page cap is unchanged by the window,
>                                and the Claude 5 tokenizer trips the token gate on FEWER bytes than Haiku 4.5's
> ```
> CORRECT — `reason=read` Critical recommends a paged read / refactor and files a backlog item; only `reason=cost` Critical earns `1M-exception`:
> ```
> # reason=read  → paged read (offset/limit/Grep) for read-only; refactor+backlog for a to-be-edited dep
> # reason=cost  → flag 1M-exception (Opus/1M); plan still completes
> ```

Go on with Step 8d in Part 3.
