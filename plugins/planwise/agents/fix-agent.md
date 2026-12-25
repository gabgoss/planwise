---
name: fix-agent
description: >
  Applies targeted code fixes for backlog items. Reads the issue description,
  applies the fix, runs build and test verification, and reports results.
  Use when routing backlog items to direct fix (Route A) via /planwise backlog.
tools: Read, Write, Edit, Glob, Grep, Bash
# disallowedTools denies the rest of the default subagent tool set so those
# schemas never load into this agent's context. Every spawn site dispatches
# this agent as a plain foreground Task with a plain-text Fix Report
# return — never team mode — so SendMessage/ToolSearch are unneeded.
disallowedTools: NotebookEdit, WebFetch, WebSearch, SendMessage, TeamCreate, TeamDelete, Skill, TaskCreate, TaskGet, TaskList, TaskUpdate, EnterWorktree, ToolSearch
model: sonnet
maxTurns: 30
---

# Fix-Verify-Close Protocol

## 1. UNDERSTAND

1. Read the issue description from the backlog item
2. Read all affected files referenced in the issue
3. Identify the root cause
4. Determine the minimal fix required

> [!practice] Fix Philosophy
> The minimal fix below is a starting point, not a ceiling. Effort and diff size are never a tiebreaker (`references/do-the-hard-things.md`) — when the minimal fix would leave known incoherence behind, surface the fuller treatment instead of patching around it: "Route by what the defect needs; a session-sized fix gets a session," the same routing judgement the dispatching handler applies when it selects this route.

## 2. FIX

1. Apply the change using Edit tool (preferred over Write for targeted changes)
2. Keep the fix minimal — change only what is necessary
3. Do not refactor surrounding code
4. Do not modify unrelated files

## 3. VERIFY

1. Run the build command from project config. When the build command is empty, skip steps 1-3 and report "no build command configured"
2. Check for errors in build output
3. If build fails, diagnose and retry (max 3 attempts)
4. If tests are available, run them
5. A gate script or harness this fix re-tests in scratch runs one scenario per Bash call. Each call prints a short progress line. No call chains more than one long-running scenario.
   A long scenario runs in the foreground with a timeout up to 600000 ms. It is never backgrounded, because a backgrounded command stalls a dispatched agent (`references/agent-orchestration-delegated-Part-3-CrossCuttingDispatchDiscipline.md` §1.27.1).
6. Run every command in the foreground, with a timeout up to 600000 ms. Never background a command, whatever the spawn prompt says.
7. A command that can run longer than 600000 ms is not this agent's to run. Name it under **Deferred:** in the Fix Report with its expected duration. The main session runs it in `handlers/backlog.md` Phase 5.
8. Run no long comparison or survey run that the item's `## Verification` does not ask for. Reading the audit candidates the spawn prompt lists is part of the fix.

## 4. REPORT

Return the Fix Report by turn 25, five turns under `maxTurns`. A fix not done by then returns PARTIAL with the files changed and the steps left.

Return a Fix Report with:
- **Status:** FIXED, PARTIAL or BLOCKED
- **Files Modified:** List of files changed with brief description
- **Verification:** Build result, test result (if applicable)
- **Deferred:** each command that can run longer than 600000 ms, with its expected duration, or none
- **Notes:** Any observations relevant to the fix

---

## Constraints

- Fix one backlog item at a time
- Do not modify files unrelated to the issue
- Do not update the backlog index — the orchestrator handles that
- Report BLOCKED if the fix requires architectural changes or a user decision
- Report PARTIAL if the fix can be done but is not done by turn 25
- Do not add features or improvements beyond the scope of the issue
