---
description: Token budget management, and the read-gate canonical — Read-Tool Hard Limits, reading discipline, and Large-File Read Tactics — for session planning
consult-when: Managing token budget during a planning session — Read-Tool hard limits, large-file tactics, the split segment index
---

# Session Context Budget

**Purpose:** Token budget management and the read-gate canonical (Read-Tool Hard Limits, reading discipline, Large-File Read Tactics) for planning sessions.
**Companion files:** [session-planning-protocol.md](session-planning-protocol.md) (protocol, hierarchy, delegation), [session-plan-requirements.md](session-plan-requirements.md) (file specifications, task templates), [token-saver-profile.md](token-saver-profile.md) (carrying-cost budget when Token Saver is on), [context-loading-and-conservation.md](context-loading-and-conservation.md) (Meta-Plan decision, conservation tactics)

---

## 5. Token Budget

### Context Window Tier

All token budgets in planwise scale with the user's Claude plan tier. The tier is recorded in `config.yaml` under the `context:` block:

```yaml
context:
  plan_tier: "pro"        # "pro" or "max"
  context_window: 200000  # 200000 or 1000000
```

| Plan tier | `context_window` | Source |
|-----------|-----------------|--------|
| `pro` | 200,000 | Claude Pro plan default |
| `max` | 1,000,000 | Claude Max plan default |

> [!constraint] Backward Compatibility — Default to Pro
> When the `context:` block is missing from `config.yaml` (configs generated before this field was added), handlers MUST default to `plan_tier: pro` / `context_window: 200000`. NEVER assume a missing block means Max — older configs were authored against Pro budgets and silently upgrading them would over-budget every plan.
>
> Reference pseudocode:
>
> ```python
> ctx = config.get("context", {}) or {}
> context_window = int(ctx.get("context_window", 200000))
> plan_tier = ctx.get("plan_tier", "pro")
> ```

### Tier-Specific Budget Table

The same fixed overhead applies on both tiers; only the available-for-work budget scales:

| Component | Pro (200K) | Max (1M) | Notes |
|-----------|-----------|----------|-------|
| System prompt | ~4K | ~4K | Fixed |
| System tools | ~22K | ~22K | Fixed |
| Global rules + CLAUDE.md | ~27K | ~27K | Always loaded |
| Skills + agents (descriptions) | ~1K | ~1K | Always loaded |
| **Subagent / fixed overhead total** | **~54K** | **~54K** | Empirical (from `/context` on fresh session) |
| Autocompact buffer | ~33K | ~33K | Reserved by system |
| Path-specific rules | ~6-23K | ~6-23K | Varies by domains touched |
| Safety margin | ~13K | ~13K | Errors, iteration, conversation growth |
| **Total fixed overhead** | **~100K** | **~100K** | Constant across tiers |
| **Available for work** | **~100K** | **~900K** | Window − overhead |
| Practical session limit | ~100K | ~400K | Soft target — above this, recovery + review get harder even if it fits |
| Meta-Plan threshold | > 100K | > 500K | `min(80% × available, 500K)` |
| Subagent window (by model) | Haiku 4.5 → 200K | every other current model → 1M | **Set by the DISPATCHED model, NOT the parent tier.** See [§ Subagent Context Window](#subagent-context-window). |
| DELEGATED check (per subagent) | `task + rules + 54K < 200K` (Haiku 4.5) | `task + rules + 54K < 1M` (every other current model) | Check the **dispatched model's** window — not the parent `context_window`. |

The Max practical session limit (400K) is intentionally below the available budget (900K). Sessions beyond ~400K become harder to review, recover, and reason about even when they technically fit — Meta-Plan is preferred for sustained work above this point.

### Subagent Context Window

> [!constraint] A subagent's window is the DISPATCHED MODEL's window — NOT the parent tier
> A spawned subagent (e.g., a DELEGATED `task-runner`) gets a fresh context window sized by **the model it runs on**, independent of the orchestrator's account tier:
>
> | Dispatched model | Context window (API) |
> |------------------|----------------------|
> | Sonnet 5.5 | 1M |
> | Sonnet 5 | 1M |
> | Sonnet 4.6 | 1M |
> | Haiku 5.5 | 1M |
> | Haiku 4.5 | 200K |
> | Opus 4.6 and later, and Fable | 1M |
>
> Haiku 4.5 is the only current model with a **200K** window. A Haiku 4.5 runner stays at 200K even when the orchestrator is on Max (1M) — the parent's tier does NOT raise the child's window.
> The per-subagent DELEGATED budget check is therefore
> `task estimate + injected path-rule tokens + ~54K overhead < the DISPATCHED MODEL's window`,
> NOT the parent `context_window`. The ~54K is the assumed start cost. Once measured, the config's `token_saver_session_start_range` median replaces it. `injected path-rule tokens` counts every rule whose `paths:` matches a file the runner reads or writes, including its own task brief under the plans directory. The plan-path share is the total that `python {plugin_root}/scripts/init_project.py --doctor --project-root {project_root}` flags. When that surface is large enough to overflow a 200K-window model on its first plan-brief read, either raise the dispatch to a 1M-window model (see [`agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md`](agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md#119-model-floor-bridge-delegated--temporary) §1.19) or shrink the surface (`/planwise doctor`).

### Threshold Formulas

When authoring or reviewing a plan, compute thresholds from `context_window`:

```
fixed_overhead          = 100_000            # constant across tiers — TIER-SIZING domain only
                                             #   (see "Two Overhead Constants, Two Domains" below)
available_for_work      = context_window - fixed_overhead

# Meta-Plan threshold — work that does not fit in one session
meta_plan_threshold     = min(0.80 * available_for_work, 500_000)

# Practical session limit — soft target for one session's working set
practical_session_limit = min(available_for_work, 400_000)  # cap at 400K on Max

# DELEGATED check — per-subagent budget (see § Subagent Context Window)
# subagent_model_window = window of the model the DELEGATED task is dispatched to:
#   Haiku 4.5 200,000; every other current model 1,000,000 — NOT the parent context_window
delegated_cap           = subagent_model_window
```

| Variable | Pro (200K) | Max (1M) |
|----------|-----------|----------|
| `fixed_overhead` | 100,000 | 100,000 |
| `available_for_work` | 100,000 | 900,000 |
| `meta_plan_threshold` | 100,000 | 500,000 |
| `practical_session_limit` | 100,000 | 400,000 |

`delegated_cap` is **independent of the parent tier** — it is the window of the model the DELEGATED task is dispatched to (see [§ Subagent Context Window](#subagent-context-window)):

| Variable | Haiku 4.5 | Every other current model (Sonnet 4.6+, Haiku 5.5, Opus 4.6+, Fable) |
|----------|-----------|----------------------------------------------------------------------|
| `delegated_cap` (= `subagent_model_window`) | 200,000 | 1,000,000 |

> **Note (threshold precedence):** Where the formula above and these per-tier tables disagree, the **tables are canonical**. On Pro the formula's `0.80 × available_for_work` yields 80K, but the Tier-Specific Budget Table and the per-tier table above both set `meta_plan_threshold = 100K` on Pro (500K on Max) — use the table value. The formula is a derivation aid for non-standard tiers; the tables are the binding decision boundary. `handlers/plan.md` branches on 100K/500K, matching the tables.

Handlers that branch on a hardcoded number (e.g., "if total > 100K → Meta-Plan") MUST instead read the relevant variable from this table.

> [!constraint] Two Overhead Constants, Two Domains — Scoped, Never Summed
> This file's `fixed_overhead` and Token Saver's calibrated per-actor overheads are **two quantities in two models**, not two measurements of one quantity. Each is operative in its own domain:
>
> | Constant | Operative domain | Drives | Source |
> |----------|------------------|--------|--------|
> | `fixed_overhead` = 100,000 | **Tier / Meta-Plan sizing boundary** | `available_for_work`, `meta_plan_threshold`, `practical_session_limit` — the per-tier tables above, which `handlers/plan.md` branches on | Documented constant, this file |
> | `token_saver_runner_overhead`, `token_saver_orchestrator_overhead` | **Token-Saver per-actor budgets** | `available_per_task`, `critical`, `warn` (the engine's `derive_thresholds`) | Measured per install by `/planwise calibrate`; see [token-saver-profile.md](token-saver-profile.md) |
>
> **Never sum them.** Their category breakdowns overlap — the system prompt and the system tools are counted inside both — so adding them double-counts that shared block. They also disagree in magnitude (a measured per-actor overhead runs well below 100,000), and that disagreement is expected rather than an error to reconcile: one bounds a whole session against a tier window, the other bounds a single actor's working set.
>
> **Outside its own domain, each constant is non-operative.** `fixed_overhead` never enters a Token-Saver per-actor budget, and a calibrated per-actor overhead never enters `available_for_work` / `meta_plan_threshold` / `practical_session_limit`. Neither replaces the other; deleting either would break a live consumer.
>
> **Which figure a formula uses.** Formulas in *this* file consume the tier model: `available_for_work = context_window − fixed_overhead`, and the `~54K` that appears in the Tier-Specific Budget Table, the DELEGATED checks, and the Context Budget Gate is the **always-loaded static component of that same 100,000** — not the calibrated per-actor constant. Formulas in [token-saver-profile.md](token-saver-profile.md) consume the calibrated constants by name. Token Saver's *uncalibrated fallback* starts near that same ~54K figure by construction; once `/planwise calibrate` has run, the Token-Saver formulas use the **measured** value while this file's tier tables keep their documented ones.

### Session Limits

**Available for work** scales by tier — see the Tier-Specific Budget Table above. On Pro (the backward-compatible default), available for work is ~100K. On Max, it's ~900K with a soft practical session limit of ~400K.

### Context Accumulation Patterns

The thresholds below are expressed for the Pro tier (the backward-compatible default). On Max, multiply each by `available_for_work / 100_000` and cap "Too Large" at `meta_plan_threshold` (see the Threshold Formulas table — on Max that cap is 500K, not 9×).

| Pattern | Initial Load (Pro) | Growth During Work | Total (Pro) | Guideline |
|---------|--------------------|-------------------|-------------|-----------|
| Discovery | < 30K | +40-50K | ~70-80K | Don't know all files upfront; discover as you work |
| Planned | 30-70K | +10-20K | ~80-90K | Know most files upfront; few discoveries during work |
| Front-loaded | 70-90K | +5-10K | ~95-100K | Know all files upfront; load everything before starting |
| **Too Large** | > `meta_plan_threshold` | - | - | **MUST use Meta-Plan** (delegate to agents with fresh context) |

**Key insight:** The problem isn't initial load — it's unplanned accumulation during execution. The tier sets the ceiling; the pattern names are tier-relative.

### Session Sizing Principle

**Quality over short sessions.** Each session gets its own orchestrator with a fresh `available_for_work` budget (~100K on Pro, ~900K on Max — but practically capped at ~400K on Max). If a sprint's tasks don't fit comfortably in one session, split into 2, 3, or 4 sessions — each with its own Orchestration and Recovery files. Never cram tasks into fewer sessions at the cost of execution quality.

> [!constraint] Session Sizing — Split Rather Than Cram
> The token figures below assume the Pro tier (`practical_session_limit = 100K`). On Max, substitute the tier's `practical_session_limit` (~400K) — the split-vs-cram principle is identical; the absolute thresholds scale.
>
> WRONG — all tasks crammed into one session regardless of token cost; no Orchestration/Recovery for the overflowed work:
> ```
> PI-S02-Sprint-Plan.md
>   Session-01-AllWork/
>     PI-S02-01-Orchestration.md      ← 8 tasks totaling ~140K tokens
>     PI-S02-01-Recovery.md
>     PI-S02-01-01-Haiku-ScanFiles.md
>     PI-S02-01-02-Haiku-CountRows.md
>     PI-S02-01-03-Sonnet-GenEntities.md
>     PI-S02-01-04-Sonnet-GenControllers.md
>     PI-S02-01-05-Sonnet-GenViews.md
>     PI-S02-01-06-Opus-ReviewDesign.md
>     PI-S02-01-07-Sonnet-GenMigration.md
>     PI-S02-01-08-Sonnet-GenSeeding.md
> ```
> CORRECT — sprint split into sessions that each fit within 100K budget; each has its own Orchestration and Recovery:
> ```
> PI-S02-Sprint-Plan.md
>   Session-01-ScanAndModel/           ← ~45K tokens
>     PI-S02-01-Orchestration.md
>     PI-S02-01-Recovery.md
>     PI-S02-01-01-Haiku-ScanFiles.md
>     PI-S02-01-02-Haiku-CountRows.md
>     PI-S02-01-03-Sonnet-GenEntities.md
>   Session-02-ControllersAndViews/    ← ~60K tokens
>     PI-S02-02-Orchestration.md
>     PI-S02-02-Recovery.md
>     PI-S02-02-01-Sonnet-GenControllers.md
>     PI-S02-02-02-Sonnet-GenViews.md
>     PI-S02-02-03-Opus-ReviewDesign.md
>   Session-03-DataLayer/              ← ~40K tokens
>     PI-S02-03-Orchestration.md
>     PI-S02-03-Recovery.md
>     PI-S02-03-01-Sonnet-GenMigration.md
>     PI-S02-03-02-Sonnet-GenSeeding.md
> ```

### Reading Discipline (BINDING)

> [!constraint] Read Files Fully
> | Behavior | Result |
> |----------|--------|
> | ✅ Read file completely before using | Accurate context, correct decisions |
> | ❌ Skim or read partial lines | Context confusion, failures, hallucinations |
> | ❌ Infer file contents without reading | Wrong assumptions, rework required |
>
> The accumulation patterns above describe HOW MANY files you'll load and WHEN — not how thoroughly you read them. All files are read fully. Always.

### Budget Allocation

The overhead is identical on both tiers; only the working budget changes. Read `context.context_window` from `config.yaml` and subtract fixed overhead:

```
Context Budget ({context_window} total)
├── System prompt             ~4K (fixed)
├── System tools              ~22K (fixed)
├── Autocompact buffer        ~33K (reserved by system)
├── Global rules + CLAUDE.md  ~27K (always loaded)
├── Skills + agents (desc.)   ~1K (always loaded)
├── Path-specific rules       ~6-23K (varies by domains touched)
├── Safety margin             ~13K (errors, iteration, conversation growth)
└── Available for work        ~{context_window − 100K} max
    Total fixed overhead:     ~54K subagent overhead + ~33K autocompact + ~13K safety
                              = ~100K (empirical, from /context on fresh session)
```

Pro (200K): available_for_work ≈ 100K. Max (1M): available_for_work ≈ 900K (with a 400K practical session cap — see the tier-specific budget table).

### Domain Rule Costs

Path-specific rules load based on files you're working with:

Run `/context` to measure your project's domain rule costs. Add rows with your project's file patterns and costs.

| Domain | Files Matching | Additional Rules |
|--------|----------------|------------------|
| *(your domain)* | *(your file pattern)* | *(measured cost)* |

**Estimate before starting:** Global (check with /context) + Domain rules + Work files + Growth = Total

### Task-Level Estimation (BINDING)

Task token estimates MUST be computed bottom-up from measured file sizes, not just matched to qualitative categories (Small/Medium/Large). The `/planwise plan` handler's Step 8c enforces this.

**Measurement:** run `measure_files.py` over every Required Context file — tokens = bytes ÷ the assigned model's bytes-per-token ratio (see [Read-Tool Hard Limits](#read-tool-hard-limits)). For a file that does not exist yet, estimate its byte size and divide: on the Claude 5 family ≈ bytes ÷ 2.9 for prose, ÷ 2.7 for code, ÷ 2.6 for dense markdown (tables, link-heavy rows), ÷ 2.3 for a cleared notebook, ÷ 2.0 for raw JSON. Never derive a token figure from a line count.

**Formula:** `Task Estimate = (sum of Required Context file tokens) + (estimated output tokens)`
**DELEGATED check:** `Task Estimate + injected path-rule tokens + start cost < the dispatched model's window` (see [§ Subagent Context Window](#subagent-context-window))

### A Delegated Code Task's Estimate Counts the Edit-Run-Fix Loop

For a code-producing delegated task, the bottom-up estimate above counts the reads and the output. It does not count the loop: edit, run the suite, read the failure, fix, re-run, battery, sweep. That loop dominates the cost and drives turns more than tokens. This subsection extends the tool-call estimate for large edit tasks in `agent-orchestration-delegated.md` §1.12 to the verify loop.

> [!constraint] Budget for the loop and for one resume
> - **Budget for the loop and for one resume.** Plan a code task with an explicit resume allowance. Report a session estimate as a range, not as the sum of the read and write figures.
> - **Order the spawn prompt for the cap.** See the write-by-turn subsection in `agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md` §1.17.5. On a capped return, check the landed state on disk first, then resume the same runner.

Measured calibration, four dispatches of one session:

| Dispatch | Estimate | Harness-reported | Turn cap hit |
|---|---:|---:|---|
| Task A (parser) | ~42K | ~317K | yes |
| Task B (scan and render) | ~45K | ~254K | no (at 73 tool uses) |
| Task C (splitter, check, write) | ~50K | ~392K | yes |
| Task D (tests, status flip) | ~40K | ~320K | yes |

The session scaffolded six tasks at ~33K-50K each, about 250K in total. Its dispatches summed to about 3.25M tokens. Each capped runner stopped mid-work with its code on disk and its summary and Recovery row missing. A resume of the same runner finished it every time.

**Applies to** DELEGATED sessions whose tasks write code and tests, and to the scaffold estimates for such tasks.

### Task Sizing Categories

The task-size thresholds below are expressed for the Pro tier. On Max, scale by the same ratio used for session limits — a "Too Large" task on Pro is ~80% of `practical_session_limit`. The "always split a task above 80% of one session" principle is tier-invariant.

| Task Size | Token Estimate (Pro) | Guideline |
|-----------|---------------------|-----------|
| Small | < 20K | Single file, simple lookup |
| Medium | 20-50K | Multi-file, code generation |
| Large | 50-80K | Complex analysis, multiple entities |
| Too Large | > 80K (Pro) / > 320K (Max practical) | **MUST SPLIT** |

**These categories are a cross-check, not the primary estimate.** Always compute the bottom-up estimate first, then compare against the category. Use the HIGHER of the two.

Split a Too Large task, or one that trips the delegated turn-cap trigger (`agent-orchestration-delegated.md` §1.12), at a natural seam. A natural seam is a user deploy gate, or engine and tests first with adapters second. Never split mid-step, and never split by line count.

### Per-Operation Cost Reference

Use these tables to compute bottom-up token estimates for each task.

**File Read Costs:**

| Operation | Approx. Tokens | Heuristic |
|-----------|----------------|-----------|
| Read file | bytes ÷ 2.0–4.0 | Measure with `measure_files.py`; ratio set by reading model + content class (json 2.0 … Haiku prose 4.0) |
| Read 5 KiB file | ~2K | Small config, helper |
| Read 15 KiB file | ~5-6K | Medium file |
| Read 30 KiB file | ~10-12K | Large reference doc or entity |
| Read 60 KiB file | ~20-23K | At/near the 22K token warn — page it or split it |
| Read a section span (`§X`–`§Y`) | bytes of the resolved range ÷ 2.6–3.3 | Resolve both headings in the live file first; where the last section runs to EOF the span is the range to EOF, not to an assumed next heading |
| Consume a command corpus (`Grep` family, file-set loop, script report) | returned bytes ÷ 2.6–3.3 | **Not a file — no file measurement prices it.** Dry-run the command once at its declared scope and price the volume it returned; price each command family separately |

**Output Generation Costs:**

| Operation | Approx. Tokens | Scaling Factor |
|-----------|----------------|----------------|
| Generate C# entity | ~3-5K per entity | Scale by property count |
| Generate controller | ~5-8K | Scale by action count |
| Generate Razor view | ~3-6K | Scale by complexity |
| Generate migration | ~2-4K | Scale by entity count |
| Error analysis + fix | ~5-10K | Includes iteration |
| Complex decision (Opus) | ~10-20K | Architecture/trade-offs |

**Overhead Costs (DELEGATED mode):** see the [Tier-Specific Budget Table](#tier-specific-budget-table) above (System prompt ~4K, System tools ~22K, Global rules + CLAUDE.md ~27K, Skills + agents ~1K — ~54K subagent overhead total).

### Per-Invocation Structural Floor

Every subcommand invocation carries a block of instruction text that a runtime `/context` snapshot **structurally cannot observe**: the skill body, the base-context references the skill body links (the hazard below: they never load), the handler body, and the always-load references. Calibration measures the static categories a *fresh* session reports; this block arrives as transcript content during the invocation, landing in `messages` rather than in any static category. It is therefore invisible to calibration by construction, and must be accounted for separately when budgeting a session that will issue subcommands.

Figures are labelled by the tree they were measured on — **dev** (the tree the plugin is developed in) or **installed** (the tree a consumer has on disk). The two differ in line counts, so their figures are not comparable.

> [!hazard] Historical measurement basis
> The tables below were measured under the superseded per-line token model ("At 13 tok/line" columns) and stay as the record of those probes. Measure a fresh floor with `measure_files.py` (bytes ÷ bytes-per-token), never a per-line rate.

**Whole-path floor** — skill body + base context + handler body + always-load references:

| Tree | Lines | At 13 tok/line | At the measured 15.42–15.91 tok/line rate |
|------|-------|----------------|-------------------------------------------|
| dev | 2,193 | 28,509 | ≈34.2K |
| installed | 2,479 | 32,227 | ≈38.7K |

**Per-subcommand floors** (installed tree; **skill body EXCLUDED** — handler body + base context + always-load references only):

| Subcommand | Lines | At 13 tok/line |
|------------|-------|----------------|
| `plan` | 4,329 | ~56.3K |
| `review` | 2,953 | ~38.4K |
| `run` | 2,386 | ~31.0K |
| `backlog` | 1,901 | ~24.7K |

> [!constraint] The two tables cover DIFFERENT components — never compare a row across them
> The whole-path floor **includes** the skill body; the per-subcommand rows **exclude** it. So one subcommand legitimately carries three different numbers: `run` appears as **2,193** (dev, whole path), **2,386** (installed, skill body excluded), and **2,479** (installed, whole path). The `2,479 − 2,386 = 93`-line gap is exactly the installed skill body — a component boundary, not a disagreement between measurements. A floor figure quoted without both its tree and its component set is unusable; always carry both labels.

> [!constraint] This is an upper bound on what the instruction text MANDATES — not a measurement of what loads
> The line counts above say what the shipped text *instructs* an invocation to read. Whether every mandated read actually issues is a separate, empirical question, and predictions have missed both ways: ~2.9× over the measured cost on one minimal handler, under it on a heavier one.
>
> **Current verdict: the base-context references do NOT load.** A superseded reading — `mandated-loads-issue (measured +32,692 tok ≥ predicted floor 15,873 tok; ~2.06× the prediction)` — inferred compliance from an aggregate `messages` delta. Per-Read attribution of that transcript refutes it: the invocation read its handler body and one handler-directed reference, and the rest was its own runtime work (project-file reads and a reconciliation script). The ~2.9× over-prediction has the same cause: both predictions counted a base context that never loaded.

> [!hazard] "Pre-injected with this skill" is a claim no component implements
> The skill body is injected. It **links** the base-context references rather than inlining them, and a handler reads one only when one of its steps cites it. In the measured invocations no step did, so nobody loaded them.
>
> Measured three ways, across two CLI versions: zero Read calls against any base-context reference, and the H1 title string of each of those files appears **zero times** in the transcripts. A zero-runtime-tool-call subcommand measured **6.2K tokens** of `messages` against a **24.7K** prediction that assumed the base context loaded.
>
> **What actually loads per invocation:** the skill body, the handler body, and the handler's own *always load* references (`derive_structural_floor()` also counts its `-Part-N-` files as a full-run ceiling, and whether a Part loads in a given mode is not measured). Budget those, never the linked base context, and never store it as a calibrated input: `derive_structural_floor()` in `scripts/context_calibration.py` excludes it.

**Superseded: the conditional-loading opportunity.** An earlier note estimated 10–20K per invocation recoverable by making unreachable references conditional. That saving is **not available**: the set costs zero today. Its 1,215 lines / 67,418 bytes (≈22.5K tokens) are what it *would* cost if it loaded. The open question is the opposite one: decide per reference whether it *should* load, in a per-reference reachability pass, never a blanket one. The failure mode, a handler silently losing a convention it depended on, is already live.

#### Which Handlers Carry a Required References Section

Three cases decide it:

- A top-level handler with an always-load reference carries the section.
- A continuation inherits its parent's section: a `-Part-N-` file, `init-fallback.md`, `plan-discovery.md`, `plan-scaffolding.md` or `plan-chaining.md`.
- A handler with no always-load reference needs no section, and cites each reference at the step that reads it. No section lists a base-context reference as loaded.

### Agent Assignment

| Task Type | Agent | Examples |
|-----------|-------|----------|
| Lookups, counts | **Haiku** | Counts, find files |
| Code generation | **Sonnet** | Entities, controllers, views |
| Architecture/decisions | **Opus** | Design, trade-offs, analysis, grading work against its requirements |

### Token Estimate Reconciliation (BINDING)

Token estimates MUST reconcile at three levels:

```
Task context subtotal  ──must equal──►  Task header Estimated Tokens
     ↓ (sum of all tasks)
Orchestration Total Estimated  ──must equal──►  Sprint Plan Sessions table Est. Tokens
     ↓ (sum of all sessions)
Sprint Plan header Estimated Tokens
```

| Check | Formula | When to Verify |
|-------|---------|----------------|
| Task reads | Sum of the Required Context `~Tokens` cells = the Context subtotal reads term | After writing each task file |
| Task internal | Context subtotal = Task header `Estimated Tokens` | After writing each task file |
| `task-role` | Required Context `Role` = `READ`, `EDIT` or `CREATE`, else `UNREAD` | After writing each task file |
| Session total | Sum of task `Est. Tokens` = Orchestration `Total Estimated` | After writing orchestration |
| Sprint total | Sum of session `Est. Tokens` = Sprint Plan header `Estimated Tokens` | After writing sprint plan |
| `surface-tokens` | `~Tokens` = highest citing task row | After the build |
| `surface-kib` | `KiB` = that row's `KiB` | After the build |
| `surface-rows` | Paths = paths the tasks cite, exact | After the build |
| `surface-total` | Total = sum of `~Tokens` cells | After the build |
| `surface-files` | File count = rows, exact | After the build |
| `writeset-tokens` | Cited path's `~Tokens` = highest citing row of the sprint | After the build |
| `writeset-kib` | `KiB` = that row's `KiB` | After the build |
| `master-count` | `Count` = distinct Write-Set paths, exact | After the build |
| `master-sizes` | `KiB`, `~Tokens` = sums over those paths | After the build |
| `master-total` | Total = sum over distinct paths, all sprints | After the build |
| `master-files` | Path count = those paths, exact | After the build |

**Enforcement:** The `/planwise plan` handler's Step 8c computes estimates bottom-up. Its Step 9b (Post-Pass Harmonization) runs `estimate_reconcile.py check` over the scaffold. The `/planwise review` handler runs the same checker through the review discovery pass, and Reviewer Check 132 reads the result. Reviewer Check 024 covers both task levels: the Required Context row sum and the task-internal total. Template comments in orchestration, sprint plan, and task file templates remind the planner to verify.

#### Reviewer Check 024 — Task Token-Estimate Arithmetic Gate

- **Severity / Role / Type:** BLOCKER | Task Reviewer | NEW
- **What:** Task header `Estimated Tokens` = Required Context subtotal + output tokens. The Required Context `~Tokens` cells sum to the subtotal's reads term. No `~?` placeholders. Deviation ≤10%.
- **Detection:** Extract header value + subtotal line. `abs(header - subtotal) / header > 0.10` → BLOCKER. Any `~?` → BLOCKER. Sum the `~Tokens` cells of the Required Context table. When the sum differs from the subtotal's reads term by more than 10% of the sum → BLOCKER. The Estimate Reconciliation section of the review discovery fact sheet carries the same comparison as a `MISMATCH task-reads` line. The row of that table that names the task file itself carries a `KiB` figure that must sit within 3% of the file's bytes. The fact sheet reports a larger drift as a `MISMATCH task-self` line, and each such line is a BLOCKER.
- **Finding template:**
```
[BLOCKER] Task token-estimate arithmetic gate failed
File: {task file path} | Location: Header Estimated Tokens vs Required Context subtotal
Issue: Header "{header_value}" deviates {deviation_pct}% from subtotal "{subtotal_value}"
Fix: Reconcile per references/session-context-budget.md Token Estimate Reconciliation | Confidence: HIGH
```

#### Reviewer Check 132 — Session and Sprint Token-Estimate Rollup Gate

- **Severity / Role / Type:** BLOCKER | Task Reviewer | NEW
- **What:** Each session total and sprint total equals the figures it rolls up from, within 10%. The pairs are the session and sprint rows of the reconciliation table above: orchestration task-list cells against task headers, the orchestration `Total Estimated` against its cells, the Sprint Plan session row against the orchestration total, and the Sprint Plan header against its session rows. The derived pairs are the `surface-*` (Session Surface), `writeset-*` (Sprint Plan Write-Set) and `master-*` (Master Plan Write-Sets) rows. A pair whose cell is absent is silent.
- **Detection:** Read the review discovery fact sheet's Estimate Reconciliation section. It holds the verbatim output of `estimate_reconcile.py check` and its exit code. The script drops any drift at or under 10%, except at `surface-rows`, `surface-files`, `master-count` and `master-files`, which are exact.
  - Each `MISMATCH` line whose level is not `task`, `task-reads` or `task-self` → one BLOCKER. Check 024 owns the three task levels, so skip those lines here.
  - Any `UNREAD` lines → one WARNING that lists them. An `UNREAD` line does not change the exit code, so exit 0 can still carry one.
  - A `sessions=0` total line → not applicable, no finding.
  - The section is missing, or reads `exit: 2` → report it to the lead as an unrun check, never as a plan finding.
- **Finding template:**
```
[BLOCKER] Session or sprint token-estimate rollup gate failed
File: {file from the MISMATCH line} | Location: line {line}, level {level}
Issue: Declared "{declared}" but the figures it rolls up from total "{expected}" ({pct}% drift)
Fix: Reconcile per references/session-context-budget.md Token Estimate Reconciliation, then re-run estimate_reconcile.py check | Confidence: HIGH
```

### Context Accumulation Formula

> [!gate] Context Budget Gate
> ```
> Total Context = Fixed Overhead (54K) + Autocompact (33K)
>               + Domain Rules (6-23K) + Files Loaded + Conversation Growth
>
> Available for work ≈ context_window − 100K (from config.yaml; default 200K → 100K)
>
> If (Files to Load + Expected Growth) > meta_plan_threshold → Use Meta-Plan
>   Pro tier: meta_plan_threshold = 100K
>   Max tier: meta_plan_threshold = 500K
> ```

### File Size Limits

**No line limit.** File size is governed by the Read tool's mechanical gates, and those are **measured, never estimated from line counts**. Before assigning a file to a reader — and after generating any artifact a runner must read — measure it:

```bash
python "{plugin_root}/scripts/measure_files.py" {file} [{file} ...] [--model {reading model}] [--md]
```

Three criteria, in priority order — **whichever comes first binds**:

1. **Tokens (primary):** stay under **22,000** (`READ_TOKEN_WARN`) at the reading model's bytes-per-token ratio; the page cap is 25,000 (`READ_PAGE_CAP_TOKENS`), one default Read page. On text this gate binds first — roughly 3.6× before the byte gate. A file past it stays readable by the routes in [Read-Tool Hard Limits](#read-tool-hard-limits).
2. **Bytes:** stay under **245,760** (240 KiB, `READ_BYTE_WARN`); the hard refusal cap is 262,144 (256 KiB, `READ_FILE_BYTE_CAP`).
3. **Lines (distant third, defensive):** stay under **2,000** (`READ_LINE_CAP`) — the first-page line window. It binds alone only on many-short-line files that pass gates 1–2.

The binding targets are the **WARN thresholds**, deliberately below the hard caps, so a compliant file never even triggers a warning. When the reading model is unknown, use the most-restrictive ratio (2.6 bytes/token).

#### Multi-Part Output Convention

Any artifact (task output, specification, consolidated context) may span multiple files:

```
{Abbrev}-{ArtifactName}-Part-1-{Topic}.md
{Abbrev}-{ArtifactName}-Part-2-{Topic}.md
{Abbrev}-{ArtifactName}-Part-3-{Topic}.md
```

Each part MUST:
- Land OK on all three gates above (measure with `measure_files.py`)
- Have a descriptive topic suffix
- Be self-contained enough to feed a downstream task independently
- Cross-reference other parts where needed

**Not limited to one file.** Tasks produce full-detail outputs. If a task needs 3 files to capture the full specification, that is correct — do NOT compress detail away to dodge a split.

#### Page-Cap Procedure

**Purpose:** What to do when a shipped markdown file reaches the read warn. Detect the file, file an item for it, choose a disposition, and split only as the last resort.

1. **Detection.**
   - In plugin development, the budget test `tests/test_shipped_markdown_budget.py` scans the shipped tree. It fails when a file reaches Warn or worse without an allowlist entry, and it lists each unlisted file.
   - Pytest hides the output of a passing test. Run the budget test with `-s` to print the full worklist even when it passes.
   - In a consumer project, the doctor stage `Consumer Read-Gate Scan` names each Warn or Critical file. It also reports whether a backlog item names that file.
2. **Filing.** File one backlog item per file with `/planwise backlog`. Title it `` Refactor `<file>` below the read warn ``. The item records the disposition chosen at step 3.
3. **Disposition, in this order.** Stop at the first one that brings the file under the warn.
   1. **Compress.** Keep the rule plus one WRONG/CORRECT example, and cut the rest.
   2. **Promote to code.** Move the check into a script or a test. The prose then becomes a pointer to that check.
   3. **Merge.** Move the content into a sibling reference that has room for it.
   4. **Split, last.** Split only when the first three cannot bring the file under the warn.

   A consumer can compress, promote and merge by hand. After each edit, check the section citations with the shipped `scripts/check_section_citations.py`. Only plugin development can split.
4. **Split, when still needed (plugin development).** The split tool and the reference-library generator are development tools in the plugin repository. They do not ship. Run these five steps in order:
   1. Run the split tool, `tools/split_reference.py`, with `--apply`. Without `--apply` the run is a dry run and writes nothing.
   2. Run the shipped `scripts/check_section_citations.py`. It must exit 0.
   3. Rerun the reference-library generator, `tools/gen_reference_library.py`.
   4. Run the reachability test, `tests/test_reviewer_reference_reachability.py`, a development-only file. It must pass.
   5. Run the full test suite. It must pass.

   The split tool prints a level for each file it touches: OK, WARN or OVER. `--apply` refuses when the source remainder or the new Part measures WARN or worse. It refuses any other touched file only when that file's level rises. A citer that only gains a repointed citation at an unchanged level is reported, not refused. `--allow-warn` waives the refusal for one run, for a WARN result and an OVER result alike. The report then lists every waived file.

   **Segment index.** A split family names its files and its sections in the files themselves. No separate map exists. A reader finds the file that holds a section from three parts:
   - **Name.** Each Part is `{stem}-Part-{N}-{Topic}.md`. The first file keeps the original name `{stem}.md` as Part 1.
   - **Description.** Each Part's `description:` line says `Part k of N`. It names the Part-1 file, and it gives the `§` range the Part holds when the family numbers its sections.
   - **Held-in line.** The source file keeps one line where each moved section stood. It reads `> - §N Title — held in` and then a link to the Part that now holds that section.

   A family written in parts from the start names its first file `{stem}-Part-1-{Topic}.md` and gives every Part the same description and held-in lines. A handler Part opens its body with `Part k of N` and links its parent file. The rule comparator reads only the registry's rule references, so a handler Part needs no `description:` range.

This procedure covers the writer's side. For reading a file that is already over a gate, use [Page Large Files — Do Not Trust One Read](#reading-discipline-with-read-gates-binding) and Step 1 of [Large-File Read Tactics](#large-file-read-tactics).

#### Size Targets Are Stated in Bytes

**Purpose:** Keep a size target from carrying an expired bytes-per-token ratio.

- Write a size target in a brief, task file or plan in bytes. Or name the `measure_files.py` `--model` and the plugin version that produced each token figure.
- A bare token figure carries the ratio that was current when it was written. The ratio changes between plugin versions, so a stale figure can sit above the ceiling while the gate reports OK. Read the ratio from the installed tool, never from prose.
- Re-measure one landed artifact with the installed tool before the next dispatch. If the ratio differs from the one a target used, restate every token-denominated target.
- Add a split index up front when a Part's estimate sits within 20% of the ceiling under the installed tool. The index file keeps the declared name. It carries one line, `**Split index:** {sub-part file} ({sections it holds}); {sub-part file} ({sections it holds})`, that names each sub-part and the section titles or `§` range it holds. A writer who splits a file after its readers were scaffolded leaves this line. `/planwise run` checks it at READ, at pre-task setup and at closeout.

> [!constraint] State the Target in Bytes, With the Tool Reading Beside It
> WRONG — a bare token figure:
> ```
> Target: 17,500 Sonnet tokens
> ```
> CORRECT — bytes first, with the tool and version that produced the token figure:
> ```
> Target: 52,000 bytes (measure_files.py --model sonnet, plugin 9.9.9: ~17,500 tokens)
> ```

### File Size Limits — Generated Artifacts (BINDING)

**Generated planwise artifacts that a runner MUST read** — task files, Orchestration, Recovery, Consolidated Context parts, Execution Inputs, and task Output files — carry a split target regardless of `context.token_saver`: each SHOULD land **OK on all three Read-tool gates** (see [Read-Tool Hard Limits](#read-tool-hard-limits) below) for the model that will read it. A generated artifact that trips any gate is over one default Read page and should be split into multi-parts. A missed split is a WARNING, not a refusal: the file stays readable by a read route. (The gates are harness facts, not a carrying-cost policy — Token Saver's config-gated budget system is separate.)

> [!constraint] Generated-Artifact Split — Measured, Not Line-Counted
> WRONG — a planwise-generated Consolidated Context part is judged by its line count alone; at 9,200 bytes-per-100-lines of dense tables the file is ~44K tokens, and a runner's single Read returns only the first ~21K tokens of it:
> ```
> wc -l PI-Consolidated-Context-Part-1.md   # 480 → "small file, fine"  ← INSUFFICIENT: lines do not predict the gate
> ```
> CORRECT — measure all three gates at once; split on whichever trips first:
> ```
> python "{plugin_root}/scripts/measure_files.py" PI-Consolidated-Context-Part-1.md --model sonnet
> #   tokens (primary): must stay < 22,000 (warn) / 25,000 (one default page)
> #   bytes:            must stay < 245,760 (warn) / 262,144 (hard cap)
> #   lines:            must stay < 2,000 (defensive first-page window)
> # → split into Part-1a / Part-1b if ANY gate reports WARN or OVER
> ```

The trigger is **token OR byte OR line — in that priority order, whichever fires first**. External source/context files a runner reads but does NOT generate (codebase modules, third-party docs) keep the advisory treatment: warn, apply the [Large-File Read Tactics](#large-file-read-tactics) ladder, and file a refactor backlog item — they are not hard-split because the runner does not own them.

---

## Read Gates and Large-File Read Tactics

The read-gate canonical: the Read tool's fixed mechanical limits, the discipline for respecting them, and the tactics for a file that exceeds one. These constants and rules apply regardless of `context.token_saver` — they are harness facts, not a carrying-cost policy (the config-gated Token Saver budget system lives in [token-saver-profile.md](token-saver-profile.md)).

### Read-Tool Hard Limits

The Read tool has three mechanical limits, SEPARATE from the carrying-cost budget — a file can fit the session budget yet be unreadable in one Read. These constants are **FIXED harness facts** (every cell empirically re-measured 2026-09-07 across four models; re-validate via headless `claude -p --model X`), defined as module-level constants in `scripts/read_limits.py` (re-exported by `scripts/token_saver.py`) — they are **NOT** `/context`-measured and are **NOT** written by `calibrate()`. Measure any file against them with `scripts/measure_files.py`. No shipped file pins the CLI build these were measured against; the build a project's harness was last confirmed against is consumer-side state in that project's own `config.yaml` (`context.verified_cli_version`), tracked per [`doctor-Part-3-TokenSaverAndBookkeepingReadGates.md`](../handlers/doctor-Part-3-TokenSaverAndBookkeepingReadGates.md) § Step 6.

Gate priority: **tokens first, then bytes, then lines — whichever comes first.** The caps and warn thresholds are identical on every model; only the tokenizer weight (bytes-per-token) differs.

**Read routes past a cap.** A file over one default Read page has three read routes: read it whole with `allow_large: true` (Claude Code v2.1.296 or later), read it in `offset`/`limit` pages, or Grep for the section you need. Name `allow_large` only when the project's `context.verified_cli_version` is v2.1.296 or later. Below that version, or with no recorded version, the routes are pages and Grep only. `allow_large` lifts the 256 KiB byte gate and the ~25K-token page cap. The 2,000-line window is a defensive limit, not a measured harness stop, and `allow_large` is not shown to lift it. For a core or to-be-edited file, consider a split or refactor. That is advice, not a gate: an over-cap file stays readable and blocks no work. `scripts/read_limits.py` `read_routes_advice()` prints the same routes.

| Model family | Token cap (hard) | Token warn | Byte cap (hard) | Byte warn | Line gate | Bytes-per-token (text measured 2026-09-07; notebook and json 2026-09-23) |
|---|---|---|---|---|---|---|
| Opus 5 | 25,000 | 22,000 | 262,144 (256 KiB) | 245,760 (240 KiB) | 2,000 (defensive) | dense markdown 2.6 · prose 2.9 · code 2.7 · notebook 2.3 · json 2.0 |
| Sonnet 5 | 25,000 | 22,000 | 262,144 | 245,760 | 2,000 (defensive) | same tokenizer as Opus: 2.6 · 2.9 · 2.7 · 2.3 · 2.0 |
| Fable 5 | 25,000 | 22,000 | 262,144 | 245,760 | 2,000 (defensive) | same tokenizer as Opus: 2.6 · 2.9 · 2.7 · 2.3 · 2.0 |
| Haiku 4.5 | 25,000 | 22,000 | 262,144 | 245,760 | 2,000 (defensive) | dense markdown 3.5 · prose 4.0 · code 3.6 · notebook 3.3 · json 2.7 |

The two structured classes are selected by file extension, never by guessing: `measure_files.py` and `classify_file()` (which also takes the project's `cli_version`; see the level model below the gate list) price a `.ipynb` at the **notebook** ratio and a `.json` / `.jsonl` / `.ndjson` at the **json** ratio unless an explicit content class overrides them. Every other extension takes the dense-markdown fallback. The notebook ratio is on-disk bytes per token of the Read tool's *rendered cell view* of an outputs-cleared notebook — the tool renders a notebook rather than returning its raw JSON, and counts tokens on the rendering (the same bytes measured 31,395 tokens as `.ipynb` and 37,176 as `.json`). For a notebook that still carries outputs the renderer elides large ones, so the estimate is an upper bound; measure the cleared file.

> [!constraint] The tokenizer splits by model GENERATION, not by model size
> Opus 5, Sonnet 5 and Fable 5 return the **same** token count for the same file — measured to within 1–2 tokens over ~54K. Haiku 4.5 alone is lighter, by ~1.31–1.38×. Do not group models by size or by cost tier when estimating.
>
> A superseded reading placed Sonnet in a *"~1.44× lighter Haiku/Sonnet family"*. That grouping is measured false, and it under-estimated Sonnet's token cost by **~42%** — the unsafe direction, because it returns a passing verdict for a file the harness then refuses to read whole. A 90 KB dense-markdown file rated "Warn, readable" under the old Sonnet ratio actually measures ~34.5K tokens and hard-errors.
>
> Note also that **code tokenizes denser than prose** (2.7 vs 2.9 on the Claude 5 family), not lighter. Each cell is rounded DOWN from its measurement, because a smaller ratio estimates more tokens and so fires the gate sooner.

- **Token page-cap gate (PRIMARY; model-dependent ratio):** a file above **~25,000 tokens** (`READ_PAGE_CAP_TOKENS`) does not return whole from a default Read; with `allow_large: true` on v2.1.296 or later it does. Without an explicit `limit`, the Read soft-truncates to a first page of **~21,200 tokens (~85% of the cap)** plus a `PARTIAL view` banner reporting the file's exact total; with an explicit `limit` spanning more than the cap it **hard-errors with zero content** (the error still reports the exact token count — a zero-cost measurement oracle). Warn at **~22,000 tokens** (`READ_TOKEN_WARN`) — the warn threshold produces **no runtime marker**, so it MUST be checked proactively (`measure_files.py`), never waited for.
- **Byte gate (model-independent):** a file **larger than 262,144 bytes (256 KiB)** (`READ_FILE_BYTE_CAP`) is refused outright unless `offset`/`limit` or (v2.1.296 or later) `allow_large: true` is passed — no partial page, no pointer, and the error reads `exceeds maximum allowed size (256KB)`. The boundary is strictly greater-than, measured at one-byte resolution: 262,145 bytes refuses, 262,144 does not. `classify_file` compares with `>=` and so flags the one exact-cap size a byte early; that conservatism is unreachable in practice, because 256 KiB of text is already Critical on the token gate (a measured 100,610 tokens). Warn at **245,760 bytes (240 KiB)** (`READ_BYTE_WARN`).
- **Line gate (DISTANT THIRD, defensive):** **2,000 lines** (`READ_LINE_CAP`) — the first-page line window; a per-model total-read ceiling of roughly 10–20 pages is reported but UNCONFIRMED (measured sessions returned 3,000+-line single pages). Treat < 2,000 lines as the defensive target for generated artifacts; it binds alone only on many-short-line files that pass the token and byte gates. The window is a defensive limit, not a measured harness stop, and `allow_large` is not shown to lift it.

**Estimating tokens:** `tokens ≈ bytes ÷ bytes-per-token` for the READING model, gate-conservative — unknown reader or content class → **2.6 B/tok** (the densest measured content on the heaviest tokenizer). Line-based token rates are unreliable and MUST NOT be used: measured per-line rates ranged 7–365 tokens/line depending on content; bytes predict the gate, lines do not.

These FOLD into the per-file warning ladder. `token_saver.classify_file()` computes `level = max(cost_level, read_level)` and tags `reason = cost | read` naming whichever gate drove the level. Its `cli_version` argument is the project's `context.verified_cli_version`. At v2.1.296 or later a token page-cap or byte-cap crossing is Warn, because `allow_large: true` reads the file whole. Below that version, or with no version, those crossings stay Critical. The line window stays Critical at every version. The `read_gates` field names the caps crossed, and `advice` carries the `read_routes_advice()` text:

> [!constraint] A `read`-reason Critical Is NOT 1M-Exception-Resolvable
> WRONG — a runner hits a `read`-reason Critical and escalates the dispatch to Opus (1M window) expecting the larger window to absorb it:
> ```
> classify_file(...) → {level: Critical, reason: read}   → "route to Opus, the 1M window fixes it"  ← FALSE
> ```
> CORRECT — routing to Opus does NOT raise the per-Read page cap, and the Claude 5 tokenizer (Opus, Sonnet and Fable alike) trips the token gate on FEWER bytes than Haiku 4.5 — ~65 KB of dense markdown against ~87 KB. The remedy is a **read route**. On a verified v2.1.296 or later, `allow_large: true` reads a token- or byte-gated file whole; size that read against the context window still free, not against the model's total window. Otherwise read `offset`/`limit` pages or Grep. For a core or to-be-edited dependency, a refactor + backlog item is advice:
> ```
> classify_file(...) → {level: Warn|Critical, reason: read, read_gates, advice}
>   → verified v2.1.296+ and only token/byte fired, file fits the free window: Read(allow_large: true)
>   → else: Read(offset/limit) pages, or Grep the needed section
>   → if it is a core/edited dependency: consider a split/refactor + backlog item
> ```
> A `cost`-reason Critical is a budget overflow (split the task / trim Required Context). A `read`-reason level is a mechanical Read limit (a read route, then refactor as advice). The 1M exception addresses neither.

### Reading Discipline With Read Gates (BINDING)

The [Read Files Fully](#reading-discipline-binding) rule still holds — read all relevant content, never skim or infer. This section adds one refinement: when a single Read **cannot** deliver a whole file (above the token page-cap, ≥ 256 KiB, or past the line window), reading "fully" means an `allow_large: true` read (verified v2.1.296 or later, token or byte gate only) or **paging** it, not trusting one default Read returned everything.

> [!constraint] Page Large Files — Do Not Trust One Read
> WRONG — runner issues one Read on a ~70 KB dense file, gets the first page back, and proceeds as if it read the whole file:
> ```
> Read(path)   → returns only the first ~21,200 tokens (~85% of the 25K cap) silently truncated → runner acts on partial context
> ```
> CORRECT — when a file exceeds a gate, page it with `offset`/`limit` (or Grep the needed sections) AND check the returned content for the `PARTIAL view` truncation header before assuming completeness:
> ```
> Read(path, offset=1, limit=900) → check for "PARTIAL view" header
> Read(path, offset=901, limit=900) → … continue until the whole file is covered
> # or: Grep(pattern, path, output_mode: "content", context: 30) for a known section
> ```
> "Read fully" is satisfied by paged reads that together cover the file — NOT by one Read that silently returned only the first page. Size each page so its window stays under the cap: an explicit `limit` whose window spans MORE than ~25K tokens does not clamp — it hard-errors with zero content (budget ~21K tokens per page; the truncation banner's `offset`/`limit` hint is a safe next-page size).

### Large-File Read Tactics

> [!practice] Ladder for Files Exceeding a Read-Tool Gate
> The Read tool has three mechanical gates — tokens, bytes, lines; see [Read-Tool Hard Limits](#read-tool-hard-limits) above (NOT a single line-count budget). When a file crosses only the token or byte gate and the project's `context.verified_cli_version` is v2.1.296 or later, read it whole with `allow_large: true` when it fits the free context window. Otherwise, apply this ladder in order — stop at the first step that succeeds. A split or refactor stays advice. A `read`-reason Critical is NOT resolvable by routing to a 1M-window model (see the constraint above).

**Step 1 — Paged Read (`offset`/`limit`):** Read the file in pages that each stay under the gate, then stitch them — see [Page Large Files — Do Not Trust One Read](#reading-discipline-with-read-gates-binding) above for the WRONG/CORRECT pattern and the `PARTIAL view` truncation-header check.

**Step 2 — Output-clear pre-step:** Clear conversation output buffer before reading. Freed budget enables a larger Read call. Effective when the conversation history is large but the file itself is borderline.

**Step 3 — Substitution:** Read a smaller substitute:
- Adjacent `*.md` documentation next to the `{src/module/file.ext}` source file
- A smaller version-compatible equivalent (e.g., a config file that describes the large source file's structure)

**Step 4 — Grep-based scanning:** Use Grep with `output_mode: "content"` and context lines to extract the needed sections without a full Read. Effective when you know which section or function you need.

```bash
# Example: extract a specific function from a large file
Grep(pattern: "def {symbol}", path: "{src/module/file.ext}", output_mode: "content", context: 30)
```

**Step 5 — Script-based extraction:** For structured files (JSON/YAML), use a Bash command via `jq`/`yq` to project only relevant fields:

```bash
# Example: extract a specific key from a large YAML config
Bash("yq '.{config-field}' {src/module/file.ext}")
```

#### Module Split Threshold (cross-reference)

For adapter/client modules whose row dataclass exceeds 75-80 fields, see the Module Split Threshold subsection in `references/task-file-and-tracking-requirements.md`. Large-file read tactics are orthogonal to the module split decision — apply both when applicable.

---

*Companion files: [session-planning-protocol.md](session-planning-protocol.md), [session-plan-requirements.md](session-plan-requirements.md), [token-saver-profile.md](token-saver-profile.md), [context-loading-and-conservation.md](context-loading-and-conservation.md)*
