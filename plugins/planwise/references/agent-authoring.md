---
description: Agent definition format, YAML frontmatter field reference, scope levels, naming conventions, and relationship to runtime contexts. Loads when authoring .claude/agents/ files.
consult-when: Authoring agent definitions — format, frontmatter, scope levels, naming
paths: .claude/agents/**
---

# Agent Authoring Reference

**Purpose:** Field-by-field reference for `.claude/agents/*.md` definition files.

---

## 1. Agent Definition Format

An agent definition is a Markdown file in `.claude/agents/` with YAML frontmatter. The file body becomes the system prompt extension when the agent runs.

- **`/agents`** command — view, create, edit, delete agents in the UI
- **`claude agents`** — list available agents from the CLI

**Distinction:** Agent definition (static config file) vs agent instance (running process). An agent definition configures behavior; an instance is a live execution context spawned from that definition.

---

## 2. Frontmatter Fields

### Quick Reference

| Field | Type | Required | Default | Constraints |
|-------|------|----------|---------|-------------|
| `name` | string | **Yes** | N/A | Lowercase, hyphens, max 64 chars. Must match filename. |
| `description` | string | **Yes** | N/A | Max 1024 chars. Drives delegation decisions. |
| `tools` | string | No | All tools | Comma-separated allowlist. `Agent(agent_type)` restricts spawning. |
| `disallowedTools` | string | No | None | Comma-separated denylist. Removed from `tools` set (or all tools). |
| `model` | string | No | `inherit` | `haiku`, `sonnet`, `opus`, or `inherit` |
| `effort` | string | No | Inherits the session's level (Claude Code's default is `high` on every current model; Opus 4.7 alone defaults to `xhigh`) | `low`, `medium`, `high`, `xhigh`, `max` — availability depends on the dispatched model |
| `permissionMode` | string | No | `default` | `default`, `acceptEdits`, `dontAsk`, `bypassPermissions`, `plan` |
| `maxTurns` | number | No | unlimited | Max agentic turns before agent stops |
| `skills` | list | No | None | Skill names to preload. Full SKILL.md injected at startup. |
| `mcpServers` | object | No | None | Reference existing servers or define inline. Not available in background. |
| `hooks` | object | No | None | PreToolUse, PostToolUse, Stop lifecycle hooks. Scoped to this agent. |
| `memory` | string | No | None | Persistent memory scope: `user`, `project`, or `local` |
| `background` | boolean | No | `false` | `true` = always run as background task. No AskUserQuestion. MCP access follows the `tools:` and `disallowedTools:` lists, not this field. |
| `isolation` | string | No | None | `worktree` = run in temporary git worktree |

### Required Fields

**`name`** — Must match the filename exactly (without `.md`). Lowercase letters, numbers, and hyphens only.

```yaml
# WRONG — name does not match file code-reviewer.md:
name: codeReviewer
# CORRECT:
name: code-reviewer
```

**`description`** — Claude uses this to decide when to delegate. Include: trigger conditions, expertise domain, what problems it solves. "Use proactively" signals automatic delegation without explicit user instruction.

> [!practice] Write descriptions for delegation
> PREFER descriptions that state trigger conditions: "Validates CSV files against database schema. Use proactively when processing CSV imports." over vague labels like "Does data stuff."

### Tool Control

**`tools`** — Allowlist. Agent receives only listed tools. Omit to inherit all tools.

**`disallowedTools`** — Denylist. Claude Code applies it first, then resolves `tools` against the tools left, so a tool named in both lists is removed. An entry with a specifier, such as `Bash(git push *)`, still removes the whole tool. Never name one tool in both lists.

```yaml
# tools omitted, so the agent inherits every tool except the denied ones:
disallowedTools: Write, Edit   # Result: every inherited tool except Write and Edit
```

**Common tool patterns:**

| Pattern | Tools | Use For |
|---------|-------|---------|
| Read-only | `Read, Glob, Grep` | Review, exploration, analysis |
| Analysis + shell | `Read, Glob, Grep, Bash` | Research with git queries |
| Code modification | `Read, Write, Edit, Glob, Grep` | Implementation, no shell |
| Full access | *(omit `tools`)* | Complex autonomous tasks |

### Execution Control

**`model`** — `haiku` (fast, cheap), `sonnet` (balanced), `opus` (most capable), `inherit` (same as parent).

| Model | Recommended Scope | Rationale |
|-------|-------------------|-----------|
| `haiku` | Read-only or restricted | Avoid high-stakes writes at low cost |
| `sonnet` | Code modification | Balanced cost/quality |
| `opus` | Full access or complex decisions | Reserve for high-stakes reasoning |

**`effort`** — `low`, `medium`, `high`, `xhigh`, `max`. Independent of `model:` — sets the reasoning-effort parameter for this agent's own dispatches, overriding the session's effort for that subagent only. Changing effort mid-session invalidates prompt cache, so pick a value for an agent's whole run rather than varying it turn-to-turn.

| Effort | Recommended Scope | Rationale |
|--------|--------------------|-----------|
| `low` | Not recommended for any dispatch that writes code or judges quality | Measured (see below): on the smaller model `low` passed 6 of 32 baseline runs against 20 of 28 at `high` (Fisher p = 0.0002) |
| `medium` | Task execution against a written brief (single- or multi-file edits, scripted verification) | Measured: indistinguishable from `high` on baseline pass rate on both models (19/28 vs 20/28, p = 1.0000; 28/28 vs 28/28) at 0.705× / 0.757× the cost |
| `high` | Review and judgment (defect finding, design decisions, ambiguous scope) | Claude Code's own default. Measured: the review floor — `medium` lost on the worst repetition (6 vs 7 defects found) and on one model's median (7.0 vs 8.0) |
| `xhigh` | No measured gain over `high` on either arm | Two to four times the thinking spend; execution 20/28 vs 24/28 (p = 0.3290) and 28/28 vs 28/28 — no significant difference |
| `max` | Reserved — not recommended for routine subagent dispatch | Highest cost; unmeasured |

### Shipped Effort Levels

The plugin pins `effort:` on the agents it measured, on agents assigned by role class, and on agents given an assigned level (the Basis column says which), and leaves the rest inheriting the session level.

| Agent | `effort:` | Basis |
|-------|-----------|-------|
| `task-runner` | `medium` (pinned) | Execution arm, measured 2026-09 |
| `plan-reviewer` | `high` (pinned) | Review arm, measured 2026-09 |
| `structural-reviewer` | `high` (pinned) | Review arm, measured 2026-09 |
| `backlog-preflight` | `medium` (pinned) | assigned by role class (execution → medium, judgment → high), not separately measured; re-measure per the clause below |
| `backlog-planner` | `high` (pinned) | assigned by role class (execution → medium, judgment → high), not separately measured; re-measure per the clause below |
| `backlog-author` | `medium` (pinned) | assigned by role class (execution → medium, judgment → high), not separately measured; re-measure per the clause below |
| `backlog-item-classifier` | `high` (pinned) | assigned by role class (execution → medium, judgment → high), not separately measured; re-measure per the clause below |
| `ei-extractor` | `high` (pinned) | assigned by role class (execution → medium, judgment → high), not separately measured; re-measure per the clause below |
| `sprint-scaffolder` | `high` (pinned) | assigned by role class (execution → medium, judgment → high), not separately measured; re-measure per the clause below |
| `scaffold-harmonizer` | `medium` (pinned) | assigned by role class (execution → medium, judgment → high), not separately measured; re-measure per the clause below |
| `plan-preflight` | `high` (pinned) | assigned; not measured (see the re-measure clause) |
| `release-reviewer` | `high` (pinned) | assigned by role class (execution → medium, judgment → high), not separately measured; re-measure per the clause below |
| `fix-agent`, `review-discovery`, `rule-comparator`, `plan-author` | inherited (not set) | Not yet measured |

**Workflow stages pin their own values.** A workflow agent with no agent type inherits the session's model and effort, whatever the plugin's agent files say. The plan-bodies workflow therefore names both on each such stage in `workflows/plan-bodies.js`: read `sonnet` at `medium`, author `opus` at `high`, review `sonnet` at `high`, apply `sonnet` at `medium`. The author and review values copy the model and effort of `plan-author` and `plan-reviewer`. The read and apply values are assigned by role class (execution → medium), not separately measured.

**How the values were measured.** Seven execution tasks with scripted graders (a newline round-trip, a diff-gate baseline, shell quoting, test-collection scope, an aggregate filter, and two under-specified briefs — one parse, one merge), 4 repetitions per cell, on Sonnet 5 and Opus 5, at each of `low`, `medium`, `high`, `xhigh`. The execution arm dispatched `claude --agent task-runner -p` against a frozen copy of the shipped agent file with only its `effort:` line changed. The review arm dispatched a reviewer against a document carrying eight seeded defects, 4 repetitions per cell at the same four levels, and counted defects found. Verdicts use one rule: a cheaper level HOLDS when its pass rate is at least the dearer level's, else it REGRESSES. The figures in the table above are the pooled baseline-run pass rates and the review medians from that grid.

**What a pinned value does.** An agent's `effort:` overrides the session's `/effort` setting and the `effortLevel` in `settings.json` for that agent's dispatches only. The Agent tool has no effort parameter, and a plugin-namespaced agent cannot be shadowed by a project-local copy, so a pinned value is the effective value on every dispatch of that agent. A session-level setting still governs everything that runs inline — the orchestrator in `/planwise run`, the planner in `/planwise plan`, and every agent in the inherited row.

**When to re-measure.** A pinned effort value is a cost claim about the models and the agent body it was measured on. Re-measure before changing a pinned value, and re-measure when the model family changes, when an agent's tool set or role changes class, or when a consumer's task mix differs from the corpus above. The review cells were n=4 per level, below the 20-per-level bar the measurement set for lowering a review floor. A consumer who wants `medium` on a reviewer should run 16 more review repetitions per cell at `medium` and `high` before changing it.

**`permissionMode`** — `default` (prompt on sensitive ops), `acceptEdits` (auto-accept edits), `dontAsk` (auto-deny prompts), `bypassPermissions` (skip all checks), `plan` (read-only planning).

**`maxTurns`** — Maximum API round-trips. No value = unlimited.

**`background`** — `true` = always run as background task. `AskUserQuestion` unavailable; permissions must be pre-approved. An `Agent` call that omits `run_in_background` also runs in the background (see [agent-orchestration.md](agent-orchestration.md) §9). On Claude Code 2.1.340 the `Agent` tool had no `run_in_background` property, and the harness started every subagent in the background.

**`isolation`** — `worktree` = isolated git worktree copy. Auto-cleaned if agent makes no changes.

### Context Injection

**`skills`** — Preloads skill content at startup. Full SKILL.md injected into context. Supporting files load only if Claude follows markdown links. Subagents do NOT inherit parent's skills — list explicitly.

```yaml
skills:
  - planwise
```

**`mcpServers`** — Reference existing configured servers by name or define inline. Background mode did not withhold MCP in the 2.1.310 measurement: a background `general-purpose` subagent listed a configured server's tool. An agent's own `mcpServers:` entry in background mode was not tested.

**`memory`** — Enables persistent memory across conversations. Auto-adds Read/Write/Edit tools regardless of `tools` field.

| Scope | Path | Version Controlled |
|-------|------|--------------------|
| `user` | `~/.claude/agent-memory/<name>/` | No — cross-project |
| `project` | `.claude/agent-memory/<name>/` | Yes — team-shared |
| `local` | `.claude/agent-memory-local/<name>/` | No — gitignored |

**`hooks`** — Lifecycle hooks scoped to this agent. Evaluated in declaration order.

```yaml
hooks:
  PreToolUse:
    - matcher: "Bash"
      hooks:
        - type: command
          command: "./scripts/validate.sh"
  Stop:
    - hooks:
        - type: command
          command: "python -c \"print('agent stopped')\""
```

### Validation Notes

- `name` must match filename without `.md` extension
- YAML booleans must be lowercase: `true` / `false`
- `effort` values are lowercase, same as `model`
- Use 2-space indentation (not tabs) in hooks YAML
- `memory: any` auto-enables Read/Write/Edit regardless of `tools`
- Parent `bypassPermissions` overrides subagent `permissionMode` — cannot be narrowed

**Minimal valid frontmatter:**
```yaml
---
name: my-agent
description: One-line summary of what this agent does and when to use it
---
```

**Full example (all 14 fields):**
```yaml
---
name: code-reviewer
description: Reviews pull request diffs for style violations and logic errors. Use proactively when files are modified.
tools: Read, Grep, Glob, Bash(git *)
disallowedTools: Write, Edit
model: sonnet
effort: high
permissionMode: dontAsk
maxTurns: 30
background: false
isolation: worktree
skills:
  - planwise
memory: project
mcpServers:
  my-server: {}
hooks:
  PreToolUse:
    - matcher: "Bash"
      hooks:
        - type: command
          command: "./scripts/pre-check.sh"
  Stop:
    - hooks:
        - type: command
          command: "./scripts/on-stop.sh"
---
```

---

## 2b. Common Configuration Mistakes

> [!constraint] `name` Must Match Filename Exactly
> WRONG — `name` field uses camelCase but file is `csv-validator.md`:
> ```yaml
> ---
> name: csvValidator
> description: Validates CSV files against database schema
> ---
> ```
> CORRECT — lowercase hyphens matching the filename:
> ```yaml
> ---
> name: csv-validator
> description: Validates CSV files against database schema
> ---
> ```

> [!pitfall] `tools` and `disallowedTools` Interaction
> **Problem:** listing `Bash(python *)` in both `tools` and `disallowedTools` cancels it out:
> ```yaml
> ---
> name: csv-validator
> description: Validates CSV files using Python analysis scripts
> tools: Read, Glob, Grep, Bash(python *)
> disallowedTools: Edit, Task, Bash(python *)
> ---
> ```
> **Solution:** `disallowedTools` removes from the `tools` grant; list only what you want removed:
> ```yaml
> ---
> name: csv-validator
> description: Validates CSV files using Python analysis scripts
> tools: Read, Glob, Grep, Bash(python *)
> disallowedTools: Edit, Task
> ---
> ```

> [!pitfall] `permissionMode: bypassPermissions` on a Restricted Agent
> **Problem:** bypassing all permission checks on a read-only exploration agent defeats the restriction:
> ```yaml
> ---
> name: visual-fix-agent
> description: Applies targeted code fixes based on VFA visual feedback
> tools: Read, Edit, Write, Glob, Grep, Bash(dotnet *)
> permissionMode: bypassPermissions
> ---
> ```
> **Solution:** use `acceptEdits` (auto-approves file edits only) or `dontAsk` (auto-denies prompts) for scoped automation:
> ```yaml
> ---
> name: visual-fix-agent
> description: Applies targeted code fixes based on VFA visual feedback
> tools: Read, Edit, Write, Glob, Grep, Bash(dotnet *)
> permissionMode: acceptEdits
> ---
> ```

> [!pitfall] `skills:` Preload vs File System Discovery
> **Problem:** An agent uses `skills: [planwise]` expecting to restrict which skills it can invoke. This does NOT restrict access. A subagent can still invoke unlisted project, user and plugin skills through the Skill tool.
> **Solution:** `skills:` is for CONTEXT INJECTION only — it injects SKILL.md content at agent startup so the agent has immediate domain knowledge without following links. `disallowedTools` cannot block one skill: an entry such as `Skill(execute)` removes the whole Skill tool. In an agent the Skill tool is all or nothing, so leave `Skill` out of `tools` or add `Skill` to `disallowedTools`. To stop Claude from invoking one skill, set `disable-model-invocation: true` in that skill's frontmatter; this applies to every agent, not just one. A `Skill(name)` rule in `permissions.deny` blocks one skill for the session (see [skill-authoring.md](skill-authoring.md), Skill Permission Control). Whether that rule reaches a subagent's own Skill calls is unverified, so probe it before an agent relies on it.
> ```yaml
> # CORRECT use of skills: — inject context at startup
> skills:
>   - planwise
> # To block every skill for this agent:
> disallowedTools: Skill
> ```

> [!pitfall] A `tools:` List That Leaves Out the MCP Tools the Agent Needs
> **Problem:** An agent uses `mcpServers` to connect to an external API, but its `tools:` allowlist names none of that server's tools. The agent cannot see or load them, even through `ToolSearch`, so it silently cannot reach the API. Background mode is not the cause: a background `general-purpose` subagent listed and called an MCP tool, while a background agent whose `tools:` list held no MCP tool saw none.
> **Solution:** Omit `tools:`, or add the server's tools to it. Do not remove `background: true` to restore MCP access; it does not withhold MCP.

---

## 3. Scope Levels and Priority

| Location | Scope | Priority | Use Case |
|----------|-------|----------|----------|
| `--agents` CLI flag | Current session only | 1 (highest) | Testing, one-off automation |
| `.claude/agents/` | Current project | 2 | Team-shared, version-controlled |
| `~/.claude/agents/` | All your projects | 3 | Personal workflow across projects |
| Plugin `agents/` directory | Where plugin is enabled | 4 (lowest) | Distributed tooling |

When multiple agents share the same name, the highest-priority location wins.

> [!practice] Example: `planwise`'s No-Mirror Design
> The `planwise` plugin illustrates the lowest-priority row above by design: its bundled `agents/` directory ships several agents, invoked as `planwise:<name>` — the plugin does not install a `.claude/agents/` mirror copy of them. This is the intended model, not a missing feature: a consumer who wants bare-name convenience, or a genuine override, opts in by authoring their own `.claude/agents/<name>.md`. The priority table above means that project-level file wins automatically — no cooperation from the plugin required. `/planwise doctor --prune-stale` conservatively removes now-orphaned mirror copies left behind by older installs, preserving any agent file a consumer has customized.

---

## 4. Naming Conventions

- **Filename:** lowercase, hyphens only, max 64 characters. Must match `name` field exactly.
- **Discovery:** Claude Code reads the agent folders when a session starts. An agent file created or edited later may not reach that session (see Section 5).
- Use the `/agents` command to view currently available agents.

**Descriptive, role-based names:**
```
code-reviewer       # Role-based
csv-validator       # Function-based
visual-fix-agent    # Workflow-based
```

---

## 5. Relationship to Runtime Contexts

An agent definition file maps to runtime behavior in two modes:

1. **`claude --agent <name>`** — Agent definition configures a **Main Session**: full context, all tools, can spawn subagents.
2. **`subagent_type: "<name>"` in Agent tool** — Agent definition configures a **Subagent**: no parent conversation, and the tools its frontmatter allows. It still loads CLAUDE.md and global rules. Measured 2026-10-25 on Claude Code 2.1.310: every planwise agent, whose `tools:` lists then omitted `Agent`, had no Agent tool. `planwise:task-runner` now denies `Agent` in `disallowedTools:` instead. `general-purpose`, which has no `tools:` list, had it. See [agent-orchestration.md](agent-orchestration.md) §2 and §3.

> [!practice] Empirically Verified: Agent Files Created or Edited Mid-Session
> The Claude Code subagents documentation says a watcher on `.claude/agents/` picks up an added or edited agent file within a few seconds. Three measured cases did not show that. Each result holds only for its build and invocation:
>
> | Change | Build and invocation | Result |
> |---|---|---|
> | Agent file created mid-session | 2.1.337, headless `claude -p`, file written by a hook process | The spawn failed with `Agent type '<name>' not found`, and the error listed the registered agents |
> | Agent file edited mid-session | 2.1.337, headless `claude -p`, file rewritten by a hook process, dispatched about 9 seconds later | The spawn ran the text and the `tools:` list that the session read at its start, and raised no error |
> | Agent file edited in a worktree | 2.1.337, interactive session started in the main checkout, file edited in a worktree the session entered | The spawn ran the main checkout's text, and raised no error. This may be a path effect, not a stale watcher |
>
> No run measured an interactive session that edits the file in its own checkout, with no worktree.

A stale definition raises no error, so detect it before you rely on an edit. Add one sentence that only the edited file holds. Dispatch the agent by name and ask it to quote that sentence. When the reply lacks the sentence, the session runs the old definition. Restart the session before the next dispatch depends on the edit.

### Built-in Subagent Types

| Type | Model | Tools | Purpose |
|------|-------|-------|---------|
| `Explore` | Sonnet in the measured run, under a Sonnet parent | No Edit, Write or NotebookEdit. Has Read, Glob, Grep, Bash, PowerShell, WebFetch and WebSearch | Fast codebase exploration |
| `Plan` | Inherit | Same set as `Explore` | Architecture planning |
| `general-purpose` | Inherit | 20 tools in the background, 31 in the foreground | Complex autonomous tasks |
| `Bash` | Inherit | Bash only | Terminal commands |
| `statusline-setup` | Sonnet | Read, Edit | Status line configuration |
| `claude-code-guide` | Haiku | Limited | Claude Code feature questions |

The `Explore`, `Plan` and `general-purpose` rows were measured 2026-10-25 on Claude Code 2.1.310, with tool lists self-reported. `Explore` and `Plan` load no CLAUDE.md and no rule files, so their prompt must carry everything they need. See [agent-orchestration.md](agent-orchestration.md) §2 and §3.

> [!practice] Claude Code Guide subagent_type
> The built-in guide agent's `subagent_type` string is `claude-code-guide` (lowercase, hyphenated) — confirmed against the live Claude Code agent registry (the Agent tool's available subagent types).

---

*Scoped to `.claude/agents/**` — loads only when authoring agent definition files.*
*An agent instruction that states a format, a cap or a threshold needs a writer that emits it or a gate that rejects the wrong form: see [rule-authoring.md](rule-authoring.md), "A Rule Is Not a Control: Pair Every Format Rule, Cap or Threshold With a Writer or a Gate".*

*Cross-reference: [rule-authoring.md](rule-authoring.md) for rule frontmatter and path-scoping conventions, [skill-authoring.md](skill-authoring.md) for skill frontmatter, [agent-orchestration.md](agent-orchestration.md) for invocation and team patterns.*
