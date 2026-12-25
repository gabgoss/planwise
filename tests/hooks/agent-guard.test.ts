import { test } from 'node:test'
import assert from 'node:assert/strict'

// The module under test. GUARD_URL points the same tests at another copy of agent-guard.ts.
const target = process.env.GUARD_URL ?? new URL('../../plugins/planwise/hooks/agent-guard.ts', import.meta.url).href
const guard = await import(target)
const { register, RUNNER, RESUME_DIRECTIVE, bareVerbs, looksUnfinished, missingClauses, modeOf } = guard
const { STATUS_REQUEST, blindOf, normalPath, requiredHeadings } = guard

// The clauses the spawn-prompt check must report, listed here and not imported, so a check
// dropped from the module fails this file.
const CLAUSES = [
  'You are dispatched to execute ONE task:',
  '## HARD CONSTRAINTS',
  'Execute ONLY',
  '## SCOPE BOUNDARY',
  'SendMessage',
  'Do NOT proceed to task',
  'FOREGROUND',
  'Write by tool call ',
]

type Rec = { run: (...a: unknown[]) => unknown; catcher?: (...a: unknown[]) => unknown }

/** A conforming runner spawn prompt: every clause the guard checks. */
const GOOD_PROMPT = [
  'You are dispatched to execute ONE task: T-01. The session has other tasks.',
  '## HARD CONSTRAINTS (non-negotiable)',
  '1a. Execute ONLY T-01.',
  '7. Run every pytest invocation in the FOREGROUND, with a timeout up to 600000 ms.',
  '## SCOPE BOUNDARY',
  '- In scope: the Output paths',
  'Deliver your status block by calling the SendMessage tool with to="main".',
  'Return after writing the expected output files. Do NOT proceed to task T-02.',
  'Write by tool call 40: write every file on your Output line by your 40th tool call.',
].join('\n')

// Prompts copied from workflows/plan-bodies.js: the preflight agent and a reader agent.
const PREFLIGHT_PROMPT = 'Preflight for a plan-bodies run. Report facts only. Write no file and author nothing.'
const READER_PROMPT = 'You are a reader for a plan-authoring run. Read these files and report facts. Do not edit any file.'

type Ran = { argv: string[]; init: { stdin: string; timeoutMs: number } }
type Script = (ran: Ran) => { exitCode: number; stdout: string; stderr: string } | Promise<never>

const passing: Script = () => ({ exitCode: 0, stdout: 'skeleton placeholders: 3\n', stderr: '' })

/** Registers the guard against a fake engine: captured hooks, recorded log lines and process runs. */
const harness = (options: Record<string, unknown> = {}, script: Script = passing) => {
  const hooks = new Map<string, Rec>()
  const on = (name: string, run: (...a: unknown[]) => unknown) => {
    const rec: Rec = { run }
    hooks.set(name, rec)
    return { catch: (c: (...a: unknown[]) => unknown) => void (rec.catcher = c) }
  }
  const logs: string[] = []
  const runs: Ran[] = []
  const files = new Map<string, string>()
  const writes = new Map<string, string>()
  const $ = {
    fs: {
      read: async (path: string) => {
        const text = files.get(path)
        if (text === undefined) throw new Error(`ENOENT: ${path}`)
        return text
      },
      write: async (path: string, text: string) => void writes.set(path, text),
    },
    ui: { log: (text: string) => void logs.push(text) },
    plugin: { root: '/plugin' },
    process: {
      run: async (argv: string[], init: Ran['init']) => {
        runs.push({ argv, init })
        return script({ argv, init })
      },
    },
  }
  register(on, options)
  let nextCalls = 0
  const passed = { passed: true }
  const run = (name: string, e: Record<string, unknown>, next: (e: unknown) => unknown = () => (nextCalls++, passed)) =>
    hooks.get(name)!.run($, e, next)
  const caught = (name: string, error: unknown, called: boolean) => {
    const next = Object.assign(() => (nextCalls++, 'replayed'), { error, called })
    return hooks.get(name)!.catcher!($, {}, next)
  }
  const spawnRunner = (agentId: string, extra: Record<string, unknown> = {}) =>
    run('agent.spawn', { subagentType: RUNNER, prompt: GOOD_PROMPT, ...extra }, () => ({ model: 'm', agentId }))
  return { run, caught, spawnRunner, logs, runs, files, writes, passed, nextCount: () => nextCalls }
}

const agentCall = (extra: Record<string, unknown> = {}) => ({
  tool: 'Agent',
  subagent_type: RUNNER,
  prompt: GOOD_PROMPT,
  run_in_background: false,
  ...extra,
})

// --- positive control ---

test('positive: a conforming runner call passes, in both modes, with no log', async () => {
  for (const options of [{}, { agent_guard: 'deny' }]) {
    const h = harness(options)
    assert.equal(await h.run('tool.call', agentCall()), h.passed)
    assert.equal(h.nextCount(), 1)
    assert.deepEqual(h.logs, [])
  }
})

// --- mutation controls, one per kind ---

test('mutation, spawn-prompt: each removed clause is reported by name, and the call proceeds', async () => {
  for (const clause of CLAUSES) {
    const h = harness({ agent_guard: 'deny' })
    const result = await h.run('tool.call', agentCall({ prompt: GOOD_PROMPT.replace(clause, '') }))
    assert.equal(result, h.passed, clause)
    assert.equal(h.logs.length, 1, clause)
    assert.ok(h.logs[0]!.includes(clause), `${clause} not named in: ${h.logs[0]}`)
  }
})

test('mutation, spawn-prompt: a write-by line with its figure unfilled is reported', async () => {
  const h = harness()
  await h.run('tool.call', agentCall({ prompt: GOOD_PROMPT.replace('Write by tool call 40', 'Write by tool call {W}') }))
  assert.equal(h.logs.length, 1)
  assert.ok(h.logs[0]!.endsWith(`lacks: ${CLAUSES[CLAUSES.length - 1]}`), h.logs[0])
})

test('mutation, background-call: run_in_background true is denied in deny mode', async () => {
  const h = harness({ agent_guard: 'deny' })
  const result = (await h.run('tool.call', agentCall({ run_in_background: true }))) as { deny?: string }
  assert.equal(typeof result.deny, 'string')
  assert.ok(result.deny!.includes('run_in_background'))
  assert.equal(h.nextCount(), 0)
})

test('mutation, runner-stop: an unfinished runner is blocked with the resume directive in deny mode', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  const result = await h.run('classic.SubagentStop', {
    agent_id: 'a1',
    agent_type: RUNNER,
    stop_hook_active: false,
    last_assistant_message: "I've dispatched the task-runner and I'll report back when it returns.",
  })
  assert.deepEqual(result, { block: RESUME_DIRECTIVE })
})

test('mutation, Bash-verb: a bare file read and a bare cd are denied inside a runner in deny mode', async () => {
  for (const [command, verb] of [['cat notes.md', 'cat'], ['cd /repo && ls', 'cd'], ['sed -n 10,40p f.md', 'sed -n'], ['ls -R src', 'ls -R']]) {
    const h = harness({ agent_guard: 'deny' })
    await h.spawnRunner('a1')
    const result = (await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command })) as { deny?: string }
    assert.equal(typeof result.deny, 'string', command)
    assert.ok(result.deny!.includes(verb!), `${verb} not named in: ${result.deny}`)
  }
})

test('mutation, git-verb: each tree-rewriting git verb is denied and named inside a runner in deny mode', async () => {
  for (const [command, verb] of [
    ['git stash', 'git stash'],
    ['git -C repo stash pop', 'git stash'],
    ['git checkout -- a.md', 'git checkout'],
    ['git switch main', 'git switch'],
    ['git reset --hard', 'git reset'],
    ['git restore a.md', 'git restore'],
    ['git clean -fd', 'git clean'],
    ['git add a.md', 'git add'],
    ['git commit -m x', 'git commit'],
    // Global options, a pipe stage and a later stage of a list all reach the verb.
    ['git -c core.autocrlf=false --no-pager commit -m x', 'git commit'],
    ['git --git-dir=.git --work-tree=. reset HEAD', 'git reset'],
    ['echo msg | git commit -F -', 'git commit'],
    ['git status && git stash push -m x', 'git stash'],
  ]) {
    const h = harness({ agent_guard: 'deny' })
    await h.spawnRunner('a1')
    const result = (await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command })) as { deny?: string }
    assert.equal(typeof result.deny, 'string', command)
    assert.ok(result.deny!.includes(verb!), `${verb} not named in: ${result.deny}`)
    assert.deepEqual(bareVerbs(command).filter((v: string) => v.startsWith('git ')), [verb], command)
  }
})

test('mutation, git-verb: report mode logs the verb and lets the call proceed', async () => {
  const h = harness({ agent_guard: 'report' })
  await h.spawnRunner('a1')
  assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command: 'git reset --hard' }), h.passed)
  assert.equal(h.logs.length, 1)
  assert.match(h.logs[0]!, /^agent guard \(report\): git reset rewrites the shared working tree or index/)
})

// --- scope controls ---

test('scope: another plugin\'s Agent call passes untouched, even in the background and with no clauses', async () => {
  const h = harness({ agent_guard: 'deny' })
  const result = await h.run('tool.call', { tool: 'Agent', subagent_type: 'other:runner', prompt: 'do it', run_in_background: true })
  assert.equal(result, h.passed)
  assert.deepEqual(h.logs, [])
})

test('scope: a Bash call outside a runner passes untouched', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  assert.equal(await h.run('tool.call', { tool: 'Bash', command: 'cat notes.md' }), h.passed)
  assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'b9', command: 'cd /x' }), h.passed)
  assert.deepEqual(h.logs, [])
})

test('scope: another agent type\'s stop passes untouched', async () => {
  const h = harness({ agent_guard: 'deny' })
  const result = await h.run('classic.SubagentStop', {
    agent_id: 'z1', agent_type: 'general-purpose', stop_hook_active: false, last_assistant_message: 'Let me check the file:',
  })
  assert.equal(result, h.passed)
})

// --- workflow scope controls ---

test('workflow scope: plan-bodies agents pass untouched and never count as runners', async () => {
  const h = harness({ agent_guard: 'deny' })
  const workflow = { runId: 'wf_1', agentIndex: 1 }
  await h.run('agent.spawn', { subagentType: 'planwise:plan-preflight', prompt: PREFLIGHT_PROMPT, workflow }, () => ({ model: 'm', agentId: 'w1' }))
  await h.run('agent.spawn', { subagentType: 'general-purpose', prompt: READER_PROMPT, workflow: { runId: 'wf_1', agentIndex: 2 } }, () => ({ model: 'm', agentId: 'w2' }))
  // Even a workflow spawn typed as the runner is not recorded: the guard keys on Agent-tool runners only.
  await h.run('agent.spawn', { subagentType: RUNNER, prompt: READER_PROMPT, workflow: { runId: 'wf_1', agentIndex: 3 } }, () => ({ model: 'm', agentId: 'w3' }))
  assert.equal(await h.run('tool.call', { tool: 'Agent', subagent_type: 'planwise:plan-preflight', prompt: PREFLIGHT_PROMPT }), h.passed)
  assert.equal(await h.run('tool.call', { tool: 'Agent', prompt: READER_PROMPT }), h.passed)
  for (const agentId of ['w1', 'w2', 'w3']) {
    assert.equal(await h.run('tool.call', { tool: 'Bash', agentId, command: 'cat notes.md' }), h.passed, agentId)
  }
  assert.deepEqual(h.logs, [])
})

// --- over-correction controls ---

test('over-correction, Bash-verb: ordinary commands inside a runner pass in deny mode', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  for (const command of [
    'git status',
    'git show HEAD:f.md | cat -A',
    'git -C repo diff -- a.md | grep -E \'^\\+\' | head -5',
    'python -B scripts/x.py --check',
    'echo "a; cd b"',
    'wc -l a.md',
  ]) {
    assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command }), h.passed, command)
  }
  assert.deepEqual(h.logs, [])
})

test('over-correction, git-verb: read-only git, the two carve-outs and other subcommands pass in deny mode', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  for (const command of [
    'git stash list',
    'git stash show -p',
    'git add -N a.md',
    'git add --intent-to-add a.md',
    'git clean -n',
    'git clean -nd',
    'git clean --dry-run -fd',
    'git show "$BASE:a.md" > /tmp/a.md',
    'git worktree add ../wt abc',
    'git -C repo log',
    'git --no-pager log -3',
    'git --exec-path',
    'git -c core.quotepath=false diff --stat',
    'git diff --cached --name-only | wc -l',
    'git rev-parse HEAD',
    'git',
    'echo "git commit -m x"',
  ]) {
    assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command }), h.passed, command)
    assert.deepEqual(bareVerbs(command), [], command)
  }
  assert.deepEqual(h.logs, [])
})

test('over-correction, spawn-prompt and background-call: a runner call carrying every clause passes', async () => {
  const h = harness({ agent_guard: 'deny' })
  assert.deepEqual(missingClauses(GOOD_PROMPT), [])
  assert.equal(await h.run('tool.call', agentCall()), h.passed)
})

test('over-correction, runner-stop: a finished runner and a repeated stop pass', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  const finished = 'Done.\nTASK_STATUS: COMPLETE\nTASK_ID: T-01'
  assert.equal(await h.run('classic.SubagentStop', { agent_id: 'a1', agent_type: RUNNER, stop_hook_active: false, last_assistant_message: finished }), h.passed)
  assert.equal(
    await h.run('classic.SubagentStop', { agent_id: 'a1', agent_type: RUNNER, stop_hook_active: true, last_assistant_message: 'Let me check:' }),
    h.passed,
  )
})

// --- review-fix controls ---

test('runner-stop: a runner that reports its SendMessage delivery passes; a mid-action stop blocks', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  for (const message of [
    'Status block sent via SendMessage to main.\nNow I\'ll stop here.',
    'Status block sent.\nNow I\'ll stop here.',
  ]) {
    assert.equal(
      await h.run('classic.SubagentStop', { agent_id: 'a1', agent_type: RUNNER, stop_hook_active: false, last_assistant_message: message }),
      h.passed,
      message,
    )
  }
  assert.deepEqual(
    await h.run('classic.SubagentStop', { agent_id: 'a1', agent_type: RUNNER, stop_hook_active: false, last_assistant_message: 'Step 3 ran.\nLet me check the output:' }),
    { block: RESUME_DIRECTIVE },
  )
  // A dispatch-voice reply that promises a later SendMessage is not a delivery.
  assert.equal(looksUnfinished("I've dispatched the task-runner and I'll report back by SendMessage."), true)
})

test('Bash-verb: a here-document body is not a command, and a subshell cd is denied', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  const heredoc = "python - <<'EOF'\nrows = load()\nhead = rows[:5]\nprint('it's done')\ncat = 1\nEOF"
  for (const command of [heredoc, 'git show HEAD:f.md | cat -A', 'git status', 'tee out.txt <<-EOF\n\tcd /x\n\tEOF']) {
    assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command }), h.passed, command)
  }
  const sub = (await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command: '(cd repo && cat f)' })) as { deny?: string }
  assert.equal(typeof sub.deny, 'string')
  assert.ok(sub.deny!.includes('cd'), `cd not named in: ${sub.deny}`)
  assert.deepEqual(bareVerbs('(cd repo && cat f)'), ['cd', 'cat'])
  assert.deepEqual(bareVerbs('{ head -3 a.md; }'), ['head'])
  // Uncertain parse under-blocks: an unclosed quote or an unterminated here-document reports nothing.
  assert.deepEqual(bareVerbs("cat 'a.md"), [])
  assert.deepEqual(bareVerbs("python - <<'EOF'\nhead = 1"), [])
  // A command after the here-document still counts.
  assert.deepEqual(bareVerbs("python - <<'EOF'\nx = 1\nEOF\ncat a.md"), ['cat'])
})

test('runner-stop: a workflow agent typed as the runner never counts, even mid-action', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.run('agent.spawn', { subagentType: RUNNER, prompt: READER_PROMPT, workflow: { runId: 'wf_1', agentIndex: 1 } }, () => ({ model: 'm', agentId: 'w1' }))
  const result = await h.run('classic.SubagentStop', {
    agent_id: 'w1', agent_type: RUNNER, stop_hook_active: false, last_assistant_message: 'Let me check the output:',
  })
  assert.equal(result, h.passed)
  assert.deepEqual(h.logs, [])
})

// --- throw control ---

test('throw: a failed hook logs its kind and lets the call proceed', () => {
  for (const name of ['tool.call', 'agent.spawn', 'classic.SubagentStop']) {
    const h = harness({ agent_guard: 'deny' })
    assert.equal(h.caught(name, { kind: 'throw', message: 'boom' }, false), 'replayed', name)
    assert.ok(h.logs.some((l) => l.includes('throw: boom')), name)
    assert.ok(!h.logs.some((l) => l.includes('[object Object]')), name)
  }
})

// --- malformed-event controls ---

test('malformed: a missing prompt, run_in_background, command or last message lets the call proceed', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  assert.equal(await h.run('tool.call', { tool: 'Agent', subagent_type: RUNNER }), h.passed)
  assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'a1' }), h.passed)
  assert.equal(await h.run('classic.SubagentStop', { agent_id: 'a1', agent_type: RUNNER }), h.passed)
  assert.deepEqual(h.logs, [])
})

// --- config-key controls ---

test('config key: absent, report or an unknown value reports and does not deny', async () => {
  for (const options of [{}, { agent_guard: 'report' }, { agent_guard: 'DENY' }, { agent_guard: true }]) {
    const h = harness(options)
    await h.spawnRunner('a1')
    assert.equal(await h.run('tool.call', agentCall({ run_in_background: true })), h.passed)
    assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command: 'cat a.md' }), h.passed)
    assert.equal(
      await h.run('classic.SubagentStop', { agent_id: 'a1', agent_type: RUNNER, stop_hook_active: false, last_assistant_message: 'Now I will run the tests:' }),
      h.passed,
    )
    assert.equal(h.logs.filter((l) => l.startsWith('agent guard (report):')).length, 3, JSON.stringify(options))
  }
  assert.equal(modeOf(undefined), 'report')
  assert.equal(modeOf({ agent_guard: 'deny' }), 'deny')
})

// --- refusal-text control ---

test('refusal text: a deny carries the reason the model reads as the error result', async () => {
  const h = harness({ agent_guard: 'deny' })
  await h.spawnRunner('a1')
  const bg = (await h.run('tool.call', agentCall({ run_in_background: true }))) as { deny: string }
  assert.match(bg.deny, /^agent guard: .*run_in_background: true.*foreground/)
  const bash = (await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command: 'head -5 a.md' })) as { deny: string }
  assert.match(bash.deny, /^agent guard: head in command position; use Read, Grep or Glob/)
  // A git hit has its own text: it names the verb and the git show read, and keeps no read-verb prefix.
  const git = (await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command: 'git stash' })) as { deny: string }
  assert.match(git.deny, /^agent guard: git stash rewrites the shared working tree or index/)
  assert.ok(git.deny.includes('git show "<rev>:<path>" > <copy>'), git.deny)
  assert.ok(!git.deny.includes('in command position'), git.deny)
  // A command that holds both kinds of hit carries both texts, the read-verb text first.
  const both = (await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command: 'cat a.md; git commit -m x' })) as { deny: string }
  assert.match(both.deny, /^agent guard: cat in command position; .*; git commit rewrites the shared/)
})

// --- manifest description control ---

test('manifests: hooks.json and plugin.json describe the git check', async () => {
  const { readFile } = await import('node:fs/promises')
  const hooks = JSON.parse(await readFile(new URL('../../plugins/planwise/hooks/hooks.json', import.meta.url), 'utf8'))
  assert.match(hooks.description, /git verbs that rewrite the shared working tree or index/)
  const plugin = JSON.parse(await readFile(new URL('../../plugins/planwise/.claude-plugin/plugin.json', import.meta.url), 'utf8'))
  const text: string = plugin.userConfig.agent_guard.description
  assert.match(text, /refuse a git verb that rewrites the shared working tree or index/)
  for (const verb of ['stash', 'checkout', 'switch', 'reset', 'restore', 'clean', 'add', 'commit']) {
    assert.ok(text.includes(verb), `${verb} not named in the agent_guard description`)
  }
})

// --- release reviewer: it works only inside its packet folder, at every option value ---

// Literals and not imports, so a changed constant in the module fails these tests.
const REVIEWER_NAME = 'planwise:release-reviewer'
const PREFIX = 'planwise-release-review-'
const WIN_PACKET = `C:\\Temp\\${PREFIX}ab12`
const POSIX_PACKET = `/tmp/${PREFIX}ab12`
const PLAN_FILE = 'C:/repo/planwise/Plans/Sample/ABC-Master-Plan.md'
const OPTION_VALUES = [{}, { agent_guard: 'report' }, { agent_guard: 'deny' }]

/** Spawns a reviewer whose prompt names `packet`, or no path at all when it is null. */
const spawnReviewer = (h: ReturnType<typeof harness>, agentId: string, packet: string | null = POSIX_PACKET, extra: Record<string, unknown> = {}) =>
  h.run(
    'agent.spawn',
    { subagentType: REVIEWER_NAME, prompt: packet === null ? 'Review the change.' : `Packet folder: ${packet}`, ...extra },
    () => ({ model: 'm', agentId }),
  )

/** The refusal text of one reviewer call, or null when the call went on. */
const refusalOf = async (h: ReturnType<typeof harness>, agentId: string, call: Record<string, unknown>): Promise<string | null> => {
  const result = (await h.run('tool.call', { agentId, ...call })) as { deny?: string }
  if (typeof result.deny === 'string') return result.deny
  assert.equal(result, h.passed)
  return null
}

const DENIED: [string, Record<string, unknown>][] = [
  ['a Read of a plan file', { tool: 'Read', file_path: PLAN_FILE }],
  ['a Grep with no path', { tool: 'Grep', pattern: 'x' }],
  ['a Glob with no path', { tool: 'Glob', pattern: '**/*.md' }],
  ['a Grep of the project', { tool: 'Grep', pattern: 'x', path: '/home/dev/repo' }],
  ['a Glob of the project', { tool: 'Glob', pattern: '*.md', path: 'C:/repo' }],
  ['a Write to the project', { tool: 'Write', file_path: 'C:/repo/review.md', content: 'x' }],
  ['a relative file_path', { tool: 'Read', file_path: `${PREFIX}ab12/items.txt` }],
  ['a home file_path', { tool: 'Read', file_path: `~/${PREFIX}ab12/items.txt` }],
  ['a drive-relative file_path', { tool: 'Read', file_path: `C:${PREFIX}ab12/items.txt` }],
  ['a missing file_path', { tool: 'Read' }],
  ['an empty file_path', { tool: 'Read', file_path: '' }],
  ['a packet path that leaves through .. with slashes', { tool: 'Read', file_path: `${POSIX_PACKET}/../notes.md` }],
  ['a packet path that leaves through .. with backslashes', { tool: 'Read', file_path: `${WIN_PACKET}\\files\\..\\..\\notes.md` }],
  ['a path that climbs above the root', { tool: 'Read', file_path: `/../${PREFIX}ab12/items.txt` }],
  ['a folder named exactly the prefix', { tool: 'Read', file_path: `/tmp/${PREFIX}/items.txt` }],
  ['a project file that carries the prefix in its own name', { tool: 'Read', file_path: `C:/repo/${PREFIX}notes.md` }],
  ['a Glob pattern that leaves the packet', { tool: 'Glob', pattern: '../../**', path: POSIX_PACKET }],
  ['a Glob pattern that leaves the packet inside braces', { tool: 'Glob', pattern: '{../a,b}/**', path: POSIX_PACKET }],
  ['a Glob with an absolute pattern outside', { tool: 'Glob', pattern: 'C:/repo/**', path: WIN_PACKET }],
  // `path` already names the packet, so an absolute pattern is never needed. The tool walks from the
  // pattern's literal start, so a packet name later in the pattern proves nothing.
  ['a Glob whose brace holds a packet name and the project', { tool: 'Glob', pattern: `C:/repo/{x/${PREFIX}a,planwise/Plans}/**`, path: WIN_PACKET }],
  ['the same Glob on a POSIX path', { tool: 'Glob', pattern: `/repo/{x/${PREFIX}a,planwise/Plans}/**`, path: POSIX_PACKET }],
  ['a Glob with a wildcard before a packet name', { tool: 'Glob', pattern: `/repo/*/${PREFIX}a/**`, path: POSIX_PACKET }],
  ['a Glob with an absolute pattern inside', { tool: 'Glob', pattern: `${POSIX_PACKET}/files/**`, path: POSIX_PACKET }],
  ['a Glob with an absolute backslash pattern inside', { tool: 'Glob', pattern: `${WIN_PACKET}\\files\\**`, path: WIN_PACKET }],
  ['a Glob brace with a drive alternative', { tool: 'Glob', pattern: '{C:/repo,files}/**', path: WIN_PACKET }],
  ['a Glob brace with a slash alternative', { tool: 'Glob', pattern: '{files,/etc}/**', path: POSIX_PACKET }],
  ['a Glob brace with an empty alternative before a slash', { tool: 'Glob', pattern: '{,files}/etc/**', path: POSIX_PACKET }],
  ['a Glob brace that spells a drive', { tool: 'Glob', pattern: '{C,D}:/repo/**', path: WIN_PACKET }],
  ['a Glob from the home folder', { tool: 'Glob', pattern: '~/**', path: POSIX_PACKET }],
  ...[WIN_PACKET, POSIX_PACKET].flatMap((packet): [string, Record<string, unknown>][] => [
    ['a Write of packet.json', { tool: 'Write', file_path: `${packet}/packet.json`, content: 'x' }],
    ['a Write of items.txt', { tool: 'Write', file_path: `${packet}/items.txt`, content: 'x' }],
    ['a Write of review.md in a subfolder', { tool: 'Write', file_path: `${packet}/files/review.md`, content: 'x' }],
    ['a Write of packet.json through ..', { tool: 'Write', file_path: `${packet}/review.md/../packet.json`, content: 'x' }],
  ]),
]

const ALLOWED: [string, Record<string, unknown>][] = [WIN_PACKET, POSIX_PACKET].flatMap((packet): [string, Record<string, unknown>][] => {
  const sep = packet.includes('\\') ? '\\' : '/'
  return [
    ['a Read of items.txt', { tool: 'Read', file_path: `${packet}${sep}items.txt` }],
    ['a Read under files/', { tool: 'Read', file_path: `${packet}${sep}files${sep}src${sep}config.py` }],
    ['a Read through a .. that stays inside', { tool: 'Read', file_path: `${packet}${sep}files${sep}..${sep}items.txt` }],
    ['a Write of review.md', { tool: 'Write', file_path: `${packet}${sep}review.md`, content: 'x' }],
    ['a Grep at the packet folder', { tool: 'Grep', pattern: '../x', path: packet }],
    ['a Glob at the packet folder', { tool: 'Glob', pattern: '**/*..py', path: packet }],
    ['a Glob with a brace', { tool: 'Glob', pattern: 'files/**/*.{ts,md}', path: packet }],
    ['a Glob that starts with a brace', { tool: 'Glob', pattern: '{files,base}/**', path: packet }],
  ]
})

test('reviewer, denied: a call that is not inside a packet is refused at every option value', async () => {
  for (const options of OPTION_VALUES) {
    // Bound to either packet, and bound to none: the case is refused each time.
    for (const packet of [null, WIN_PACKET, POSIX_PACKET]) {
      for (const [label, call] of DENIED) {
        const at = `${label}, ${JSON.stringify(call)}, bound to ${packet}, ${JSON.stringify(options)}`
        const h = harness(options)
        await spawnReviewer(h, 'r1', packet)
        const deny = await refusalOf(h, 'r1', call)
        assert.equal(typeof deny, 'string', at)
        assert.ok(deny!.includes(`and ${call.tool} on `), `${at}: tool not named in: ${deny}`)
        assert.equal(h.nextCount(), 0, at)
      }
    }
  }
})

test('reviewer, denied: the text names the path, the pattern or "no path"', async () => {
  const h = harness()
  await spawnReviewer(h, 'r1')
  const text = async (call: Record<string, unknown>) => ((await h.run('tool.call', { agentId: 'r1', ...call })) as { deny: string }).deny
  assert.equal(
    await text({ tool: 'Read', file_path: PLAN_FILE }),
    `agent guard: the release reviewer works only inside its packet folder, and Read on ${PLAN_FILE} is outside it. ` +
      'Use an absolute path inside the folder that your prompt names',
  )
  assert.ok((await text({ tool: 'Grep', pattern: 'x' })).includes('Grep on no path is outside it'))
  assert.ok((await text({ tool: 'Glob', pattern: '../../**', path: POSIX_PACKET })).includes('Glob on ../../** is outside it'))
  // A refused Write inside the packet names the one file that may be written.
  assert.match(await text({ tool: 'Write', file_path: `${POSIX_PACKET}/packet.json` }), /writes only review\.md.*packet\.json is not that file/)
})

test('reviewer, allowed: calls inside the packet and other tools pass at every option value', async () => {
  for (const options of OPTION_VALUES) {
    const h = harness(options)
    await spawnReviewer(h, 'any', null)
    await spawnReviewer(h, 'win', WIN_PACKET)
    await spawnReviewer(h, 'posix', POSIX_PACKET)
    h.logs.length = 0
    for (const [label, call] of [...ALLOWED, ['a hand-back tool', { tool: 'SubagentHandback', message: 'done' }] as [string, Record<string, unknown>]]) {
      const own = JSON.stringify(call).includes('Temp') ? 'win' : 'posix'
      for (const agentId of ['any', own]) {
        assert.equal(await h.run('tool.call', { agentId, ...call }), h.passed, `${label}, ${agentId}, ${JSON.stringify(call)}`)
      }
    }
    assert.deepEqual(h.logs, [])
  }
})

test('reviewer, scope: the denied Read passes for a runner, another agent and the main session', async () => {
  for (const options of OPTION_VALUES) {
    const h = harness(options)
    await h.spawnRunner('a1')
    await h.run('agent.spawn', { subagentType: 'planwise:plan-reviewer', prompt: 'x' }, () => ({ model: 'm', agentId: 'p1' }))
    await spawnReviewer(h, 'r1')
    const read = { tool: 'Read', file_path: PLAN_FILE }
    for (const call of [{ ...read, agentId: 'a1' }, { ...read, agentId: 'p1' }, read]) {
      assert.equal(await h.run('tool.call', call), h.passed, JSON.stringify(call))
    }
    assert.deepEqual(h.logs, [])
  }
})

test('reviewer, scope: a workflow reviewer is held, and a spawn answer with no agentId records nothing', async () => {
  const h = harness()
  await spawnReviewer(h, 'w1', POSIX_PACKET, { workflow: { runId: 'wf_1', agentIndex: 1 } })
  const held = (await h.run('tool.call', { tool: 'Read', agentId: 'w1', file_path: PLAN_FILE })) as { deny?: string }
  assert.equal(typeof held.deny, 'string')

  const none = harness()
  await none.run('agent.spawn', { subagentType: REVIEWER_NAME, prompt: 'x' }, () => ({ model: 'm' }))
  assert.equal(await none.run('tool.call', { tool: 'Read', file_path: PLAN_FILE }), none.passed)
  assert.equal(await none.run('tool.call', { tool: 'Read', agentId: 'undefined', file_path: PLAN_FILE }), none.passed)
})

test('reviewer, binding: the packet of the spawn prompt is the only folder that opens', async () => {
  const read = (file_path: string) => ({ tool: 'Read', file_path })
  // [prompt, paths that open, paths that do not]
  const cases: [string, string[], string[]][] = [
    [`Packet folder: ${POSIX_PACKET}`, [`${POSIX_PACKET}/items.txt`, `/tmp/x/../${PREFIX}ab12/items.txt`], [
      `/tmp/${PREFIX}old/review.md`, `/tmp/${PREFIX}ab123/items.txt`, `/other/${PREFIX}ab12/items.txt`, `${POSIX_PACKET}/../${PREFIX}old/review.md`,
      `/tmp/${PREFIX}AB12/items.txt`,
    ]],
    [`Packet folder: ${WIN_PACKET}.`, [`${WIN_PACKET}\\items.txt`, `c:/temp/${PREFIX}AB12/items.txt`], [`C:\\Temp\\${PREFIX}old\\review.md`]],
    // The same packet named twice, in two spellings and through its files, is one packet.
    [`Review \`${WIN_PACKET}\\\`. Read c:/temp/${PREFIX}ab12/items.txt first.`, [`${WIN_PACKET}\\items.txt`], [`C:/Temp/${PREFIX}old/review.md`]],
    // A folder name with a space, and another absolute path earlier on the line.
    [`Packet: C:\\Users\\Ann Lee\\Temp\\${PREFIX}ab12`, [`C:/Users/Ann Lee/Temp/${PREFIX}ab12/items.txt`], [`C:/Temp/${PREFIX}ab12/items.txt`]],
    [`The tool lives in C:/tools and /tmp/${PREFIX}ab12 is the packet`, [`${POSIX_PACKET}/items.txt`], [`/tmp/${PREFIX}old/items.txt`]],
    [`Packet: /tmp/${PREFIX}old/../${PREFIX}ab12`, [`${POSIX_PACKET}/items.txt`], [`/tmp/${PREFIX}old/items.txt`]],
  ]
  for (const [prompt, open, shut] of cases) {
    const h = harness()
    await spawnReviewer(h, 'r1', null, { prompt })
    assert.deepEqual(h.logs, [], prompt)
    for (const path of open) assert.equal(await refusalOf(h, 'r1', read(path)), null, `${prompt} -> ${path}`)
    for (const path of shut) assert.equal(typeof (await refusalOf(h, 'r1', read(path))), 'string', `${prompt} -> ${path}`)
  }
  // Every tool follows the binding, and two reviewers keep their own packets.
  const h = harness()
  const other = `/tmp/${PREFIX}cd34`
  await spawnReviewer(h, 'r1')
  await spawnReviewer(h, 'r2', other)
  for (const [agentId, own, foreign] of [['r1', POSIX_PACKET, other], ['r2', other, POSIX_PACKET]] as const) {
    for (const at of [
      (p: string) => ({ tool: 'Read', file_path: `${p}/review.md` }),
      (p: string) => ({ tool: 'Write', file_path: `${p}/review.md` }),
      (p: string) => ({ tool: 'Grep', pattern: 'x', path: p }),
      (p: string) => ({ tool: 'Glob', pattern: '**', path: p }),
    ]) {
      assert.equal(await refusalOf(h, agentId, at(own)), null, `${agentId} ${JSON.stringify(at(own))}`)
      assert.equal(typeof (await refusalOf(h, agentId, at(foreign))), 'string', `${agentId} ${JSON.stringify(at(foreign))}`)
    }
  }
})

test('reviewer, binding: punctuation and Markdown around the path are no part of the folder name', async () => {
  // Each form wraps the packet path p, with s as the path's own separator.
  const forms: [string, (p: string, s: string) => string][] = [
    ...['', '.', ',', ';', ':', '!', '?', ')', '...', '\u2026', '\u2014 then', '-- then', '`', '"', "'", '**'].map(
      (after): [string, (p: string) => string] => [`followed by ${after || 'nothing'}`, (p) => `Go to ${p}${after}`],
    ),
    ['followed by a separator', (p, s) => `Go to ${p}${s}`],
    ['followed by a separator and a full stop', (p, s) => `Go to ${p}${s}.`],
    ['followed by a file', (p, s) => `Read ${p}${s}items.txt`],
    ['followed by a file and a mark', (p, s) => `Read ${p}${s}items.txt!`],
    ['the folder and a file in it', (p, s) => `Go to ${p}! Read ${p}${s}items.txt, then write **${p}${s}review.md**.`],
    ['bold', (p) => `Go to **${p}** now`],
    ['underscore bold', (p) => `Go to __${p}__ now`],
    ['italics', (p) => `Go to *${p}* now`],
    ['underscore italics', (p) => `Go to _${p}_ now`],
    ['backticks', (p) => `Go to \`${p}\` now`],
    ['bold backticks', (p) => `Go to **\`${p}\`** now`],
    ['double quotes', (p) => `Go to "${p}" now`],
    ['single quotes', (p) => `Go to '${p}' now`],
    ['curly quotes', (p) => `Go to \u201c${p}\u201d now`],
    ['angle brackets', (p) => `Go to <${p}> now`],
    ['a link target', (p) => `Go to [the packet](${p}) now`],
    ['a link text and target', (p) => `Go to [${p}](${p}) now`],
    ['a colon with no space', (p) => `packet:${p}`],
    ['a bold label', (p) => `**Packet:**${p}`],
  ]
  const packets = [
    WIN_PACKET,
    POSIX_PACKET,
    `C:\\Users\\Ann Lee\\Temp\\${PREFIX}ab12`,
    // Names that mkdtemp can make, and parent folders that end in an underscore.
    `/tmp/${PREFIX}a_b1_2_`,
    `/home/ann_/tmp/${PREFIX}ab12`,
    `C:\\ann_\\Temp\\${PREFIX}ab12`,
  ]
  for (const packet of packets) {
    const s = packet.includes('\\') ? '\\' : '/'
    for (const [label, form] of forms) {
      const prompt = form(packet, s)
      const h = harness()
      await spawnReviewer(h, 'r1', null, { prompt })
      assert.deepEqual(h.logs, [], `${label}: ${prompt}`)
      assert.equal(await refusalOf(h, 'r1', { tool: 'Read', file_path: `${packet}${s}items.txt` }), null, `${label}: ${prompt}`)
      assert.equal(typeof (await refusalOf(h, 'r1', { tool: 'Read', file_path: `/tmp/${PREFIX}old/items.txt` })), 'string', `${label}: ${prompt}`)
    }
  }
  // A longer name is another folder or a file, so it binds nothing and never binds to its first part.
  for (const name of ['ab12-old', 'notes.md']) {
    const h = harness()
    await spawnReviewer(h, 'r1', null, { prompt: `Go to /tmp/${PREFIX}${name}` })
    assert.equal(h.logs.length, 1, name)
  }
})

test('reviewer, binding: an apostrophe inside a folder name is part of the path, and any other quote is not', async () => {
  for (const mark of ["'", '\u2019']) {
    for (const packet of [`C:/Users/Ann O${mark}Brien/Temp/${PREFIX}ab12`, `/home/Ann O${mark}Brien/tmp/${PREFIX}ab12`]) {
      for (const prompt of [`Packet folder: ${packet}`, `Packet folder: '${packet}'.`, `Packet folder: "${packet}"`, `Read 'C:/tools', then ${packet}/items.txt`]) {
        const h = harness()
        await spawnReviewer(h, 'r1', null, { prompt })
        assert.deepEqual(h.logs, [], prompt)
        assert.equal(await refusalOf(h, 'r1', { tool: 'Read', file_path: `${packet}/items.txt` }), null, prompt)
        assert.equal(typeof (await refusalOf(h, 'r1', { tool: 'Read', file_path: `/tmp/${PREFIX}old/items.txt` })), 'string', prompt)
      }
    }
  }
  // A quote that closes a path ends it: the text after it is no part of that path.
  for (const [open, close] of [["'", "'"], ['"', '"'], ['`', '`'], ['\u2018', '\u2019'], ['\u201c', '\u201d']]) {
    const h = harness()
    await spawnReviewer(h, 'r1', null, { prompt: `Not ${open}C:/repo${close} but temp/${PREFIX}ab12` })
    assert.equal(h.logs.length, 1, open)
  }
})

test('reviewer, binding: a prompt with no packet, or with two, logs one line and opens any packet', async () => {
  for (const prompt of [
    'Review the change.',
    `Packet: ${PREFIX}ab12`,
    `Packet: /tmp/${PREFIX}`,
    `Packet: /tmp/my-${PREFIX}ab12`,
    `Packets: ${POSIX_PACKET} and /tmp/${PREFIX}cd34`,
    undefined,
  ]) {
    const h = harness()
    await spawnReviewer(h, 'r1', null, { prompt })
    assert.equal(h.logs.length, 1, String(prompt))
    assert.match(h.logs[0]!, /^agent guard: /)
    assert.equal(await refusalOf(h, 'r1', { tool: 'Read', file_path: `/tmp/${PREFIX}zz99/items.txt` }), null, String(prompt))
    assert.equal(typeof (await refusalOf(h, 'r1', { tool: 'Read', file_path: PLAN_FILE })), 'string', String(prompt))
  }
})

test('reviewer, resume: a resumed reviewer is held from before the run goes on, and keeps its binding', async () => {
  const plan = { tool: 'Read', file_path: PLAN_FILE }
  const own = { tool: 'Read', file_path: `${POSIX_PACKET}/items.txt` }
  const old = { tool: 'Read', file_path: `/tmp/${PREFIX}old/review.md` }
  // A module that never saw the first spawn: the id counts while next() is still running.
  const fresh = harness()
  let during: string | null = null
  await fresh.run('agent.spawn', { subagentType: REVIEWER_NAME, prompt: 'Fix row 2.', resume: { agentId: 'r1' } }, async () => {
    during = await refusalOf(fresh, 'r1', plan)
    return { model: 'm', agentId: 'r1' }
  })
  assert.equal(typeof during, 'string')
  assert.equal(typeof (await refusalOf(fresh, 'r1', plan)), 'string')
  assert.equal(fresh.logs.length, 1)

  // A module that saw it: no resume message widens, moves or drops the binding, and none logs.
  for (const prompt of ['Fix row 2.', '', `Now read /tmp/${PREFIX}old`, `Compare ${POSIX_PACKET} and /tmp/${PREFIX}old`]) {
    const h = harness()
    await spawnReviewer(h, 'r1')
    await spawnReviewer(h, 'r1', null, { prompt, resume: { agentId: 'r1' } })
    assert.equal(await refusalOf(h, 'r1', own), null, prompt)
    assert.equal(typeof (await refusalOf(h, 'r1', old)), 'string', prompt)
    assert.deepEqual(h.logs, [], prompt)
  }

  // The resume of another agent records nothing.
  const other = harness()
  await other.run('agent.spawn', { subagentType: 'planwise:plan-reviewer', prompt: 'x', resume: { agentId: 'p1' } }, () => ({ model: 'm', agentId: 'p1' }))
  assert.equal(await refusalOf(other, 'p1', plan), null)
})

test('reviewer, contract: the agent file states the write rule, the N/A reason and the packet gaps', async () => {
  const { readFile } = await import('node:fs/promises')
  const agent = await readFile(new URL('../../plugins/planwise/agents/release-reviewer.md', import.meta.url), 'utf8')
  assert.match(agent, /`review\.md` is the only file a Write may name/)
  assert.match(agent, /PARTIAL, MISSING and N\/A need the `Difference` cell/)
  assert.match(agent, /refuses a report whose rows are all N\/A/)
  assert.match(agent, /the earlier version of each such file under `base\/`, beside `files\/`/)
  assert.match(agent, /`task-statement\.txt`[^\n]*may leave out parts of a backlog item/)
})

test('reviewer, contract: the agent file states the two table rules and shows one verdict table', async () => {
  const { readFile } = await import('node:fs/promises')
  const agent = await readFile(new URL('../../plugins/planwise/agents/release-reviewer.md', import.meta.url), 'utf8')
  assert.match(agent, /The report holds exactly one verdict table\..*draft table/)
  assert.match(agent, /No other table row carries a verdict word in its third cell/)
  assert.match(agent, /`base\/`/)
  // The sample report keeps both rules: one header row, and verdict words in its rows only.
  const sample = agent.split(/\r?\n/).filter((l) => l.startsWith('| # | Requirement | Verdict |'))
  assert.equal(sample.length, 1)
})

test('manifests: plugin.json, hooks.json and README.md say that the reviewer writes only review.md', async () => {
  const { readFile } = await import('node:fs/promises')
  for (const file of ['.claude-plugin/plugin.json', 'hooks/hooks.json', 'README.md']) {
    const text = await readFile(new URL(`../../plugins/planwise/${file}`, import.meta.url), 'utf8')
    const named = text.split(/\r?\n/).filter((l) => l.includes('release-reviewer') && l.includes('packet folder'))
    assert.ok(named.length > 0, file)
    for (const line of named) assert.match(line, /packet folder[^.;]*only `?review\.md`?/, file)
  }
})

test('reviewer, contract: the agent file covers a repo that the packet skips and a resume it cannot act on', async () => {
  const { readFile } = await import('node:fs/promises')
  const agent = await readFile(new URL('../../plugins/planwise/agents/release-reviewer.md', import.meta.url), 'utf8')
  assert.match(agent, /^\| `packet\.json` \|.*`skipped_repos`/m)
  assert.match(agent, /may be met in a repo or folder of `skipped_repos`[^\n]*PARTIAL[^\n]*`Difference` cell names[^\n]*not seen/)
  assert.match(agent, /`File` and `Function` cells are both `none`[^\n]*in code marks, exactly as its `label` in `skipped_repos`/)
  assert.match(agent, /DONE and PARTIAL need both the `File` cell and the `Function` cell\. The one exception is a PARTIAL row for a skipped repo/)
  assert.doesNotMatch(agent, /comes closest/)
  assert.match(agent, /MISSING is only for a requirement whose place the packet does hold/)
  assert.match(agent, /outdated, belongs to another plan or cannot be compared[^\n]*change nothing[^\n]*`TASK_STATUS: BLOCKED`[^\n]*`ISSUES`/)
})

test('reviewer, contract: the agent file, the script and the guard agree', async () => {
  const { readFile } = await import('node:fs/promises')
  const shipped = async (path: string) => (await readFile(new URL(`../../plugins/planwise/${path}`, import.meta.url), 'utf8')).split(/\r?\n/)
  const agent = await shipped('agents/release-reviewer.md')
  const script = await shipped('scripts/release_review.py')
  const constant = (name: string): string => {
    const line = script.find((l) => l.startsWith(`${name} = `))
    assert.ok(line !== undefined, `${name} not found in release_review.py`)
    return JSON.parse(line.slice(name.length + 3))
  }
  assert.ok(agent.includes(constant('REPORT_HEADER')), 'the report header is no line of the agent file')
  assert.equal(constant('PACKET_PREFIX'), PREFIX)
  assert.equal(guard.PACKET_PREFIX, PREFIX)
  assert.equal(guard.REVIEWER, REVIEWER_NAME)
  assert.ok(agent.includes('name: release-reviewer'))
  assert.ok(agent.includes('model: opus'))
  assert.deepEqual(agent.filter((l) => l.startsWith('tools:')), ['tools: Read, Write, Glob, Grep'])
  assert.ok(agent.some((l) => l.includes('`review.md`')))
})

// --- ready-prompt: the preflight script's verdict ---

const FINDINGS = 'skeleton: /plugin/templates/orchestration.md\nPLACEHOLDER {task-id}\nMISSING 3. Do NOT spawn sub-agents or create teams\n'
const failing: Script = () => ({ exitCode: 1, stdout: FINDINGS, stderr: '' })

test('ready-prompt: exit 1 refuses in report mode and in deny mode, with the findings and the backtick instruction', async () => {
  for (const options of [{}, { agent_guard: 'deny' }]) {
    const h = harness(options, failing)
    const result = (await h.run('tool.call', agentCall())) as { deny?: string }
    assert.equal(typeof result.deny, 'string', JSON.stringify(options))
    assert.ok(result.deny!.startsWith('agent guard: this task-runner prompt is not ready'), result.deny)
    assert.ok(result.deny!.includes('write it inside backticks'), result.deny)
    assert.ok(result.deny!.endsWith(FINDINGS.trim()), result.deny)
    assert.equal(h.nextCount(), 0)
    assert.equal(h.runs.length, 1)
  }
})

test('ready-prompt: the script gets the prompt bytes on stdin and a timeout', async () => {
  const h = harness()
  const prompt = GOOD_PROMPT + '\nPinned blocks:    rows: a \u2192 b\r\n'
  await h.run('tool.call', agentCall({ prompt }))
  assert.deepEqual(h.runs.map((r) => r.argv), [['python', '-B', '-X', 'utf8', '/plugin/scripts/dispatch_preflight.py', 'prompt', '--prompt', '-']])
  assert.equal(h.runs[0]!.init.stdin, prompt)
  assert.equal(h.runs[0]!.init.timeoutMs, 30000)
})

test('ready-prompt: exit 0 passes with no log', async () => {
  const h = harness({ agent_guard: 'deny' })
  assert.equal(await h.run('tool.call', agentCall()), h.passed)
  assert.deepEqual(h.logs, [])
  assert.equal(h.runs.length, 1)
})

test('ready-prompt: exit 2, and an exit 1 that names no finding, log one line and pass', async () => {
  for (const [exitCode, stdout, stderr] of [
    [2, 'error: the Task file: path names no file', ''],
    [1, '', 'Traceback (most recent call last):\nModuleNotFoundError: no module'],
  ] as const) {
    const h = harness({ agent_guard: 'deny' }, () => ({ exitCode, stdout, stderr }))
    assert.equal(await h.run('tool.call', agentCall()), h.passed, String(exitCode))
    assert.equal(h.logs.length, 1, String(exitCode))
    assert.ok(h.logs[0]!.startsWith('agent guard: the prompt check did not run'), h.logs[0])
    assert.ok(h.logs[0]!.includes(`exit ${exitCode}: ${(stdout || stderr).split('\n').pop()}`), h.logs[0])
  }
})

test('ready-prompt: a launch that rejects at once on every name logs and passes', async () => {
  const h = harness({ agent_guard: 'deny' }, () => Promise.reject(new Error('spawn ENOENT')))
  assert.equal(await h.run('tool.call', agentCall()), h.passed)
  assert.deepEqual(h.runs.map((r) => r.argv[0]), ['python', 'python3'])
  assert.equal(h.logs.length, 1)
  assert.ok(h.logs[0]!.includes('spawn ENOENT'), h.logs[0])
})

test('ready-prompt: a late rejection is a stopped run, so it logs, passes and is not retried', async (t) => {
  let now = 0
  t.mock.method(Date, 'now', () => now)
  const h = harness({ agent_guard: 'deny' }, () => {
    now += 30_000
    return Promise.reject(new Error('timed out'))
  })
  assert.equal(await h.run('tool.call', agentCall()), h.passed)
  assert.equal(h.runs.length, 1)
  assert.equal(h.logs.length, 1)
  assert.ok(h.logs[0]!.includes('timed out'), h.logs[0])
})

test('ready-prompt: a name that cannot run the script hands over to the next one', async () => {
  // The Windows not-found code, a Python 2 that rejects -X, and a version-manager shim.
  for (const [exitCode, stderr] of [[9009, ''], [2, 'Unknown option: -X'], [127, 'python: command not found']] as const) {
    const h = harness({}, (ran) => (ran.argv[0] === 'python' ? { exitCode, stdout: '', stderr } : failing(ran)))
    const result = (await h.run('tool.call', agentCall())) as { deny?: string }
    assert.equal(typeof result.deny, 'string', String(exitCode))
    assert.deepEqual(h.runs.map((r) => r.argv[0]), ['python', 'python3'], String(exitCode))
  }
})

test('ready-prompt: a background refusal in deny mode runs no script, and no other call does', async () => {
  const h = harness({ agent_guard: 'deny' }, failing)
  await h.spawnRunner('a1')
  const background = (await h.run('tool.call', agentCall({ run_in_background: true }))) as { deny: string }
  assert.match(background.deny, /run_in_background/)
  assert.equal(await h.run('tool.call', { tool: 'Agent', subagent_type: 'general-purpose', prompt: '{task-id}' }), h.passed)
  assert.equal(await h.run('tool.call', { tool: 'Agent', prompt: '{task-id}' }), h.passed)
  assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'a1', command: 'git status' }), h.passed)
  assert.equal(await h.run('tool.call', { tool: 'Agent', subagent_type: RUNNER }), h.passed)
  assert.deepEqual(h.runs, [])
})

// --- blind dispatch ---

// The block and the header lines are read from the files the orchestrator fills, so a change there
// reaches these cases.
const { readFile } = await import('node:fs/promises')
const shipped = async (path: string): Promise<string> =>
  (await readFile(new URL(`../../plugins/planwise/${path}`, import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
const RUN_HANDLER = await shipped('handlers/run.md')
const BLIND_FENCE = /```\n(## BLIND DISPATCH[\s\S]*?)\n```/.exec(RUN_HANDLER)![1]!
const SKELETON = (await shipped('templates/orchestration.md')).split('## Spawn-Prompt Skeleton')[1]!
const headerLine = (label: string, value: string): string => {
  const found = new RegExp(`^(${label}:[ \\t]*)\\{[^}\\n]*\\}`, 'm').exec(SKELETON)
  assert.ok(found, `the skeleton has no ${label}: line`)
  return found[1] + value
}

const ROOT = 'C:/proj'
const SESSION = `${ROOT}/planwise/Plans/Demo/Sprint-01-A/Session-01-B`
const TASK_FILE = `${SESSION}/QZX-S01-01-02-Task-Judge.md`
const RECOVERY = `${SESSION}/QZX-S01-01-Recovery.md`
const OUTPUTS = `${SESSION}/Outputs`
const PROMPT_FILE = `${OUTPUTS}/QZX-S01-01-02-blind-prompt.md`
const SHOWN = 'planwise/Plans/Demo/Sprint-01-A/Session-01-B'
const WITHHELD = `${SHOWN}/Outputs/QZX-parse.md, ${SHOWN}/QZX-S01-01-Orchestration.md, src/orchard/parse.py`

const blindPrompt = (envSource = 'none', withheld = WITHHELD): string =>
  [
    GOOD_PROMPT,
    headerLine('Task file', TASK_FILE),
    headerLine('Project root', ROOT),
    headerLine('Output directory', OUTPUTS),
    BLIND_FENCE.replace('{entries}', '01, census:ref_count')
      .replace('{the withheld paths the blind check prints, or none}', withheld)
      .replace('{the file the ENVIRONMENT DISCIPLINE paths came from, or none}', envSource),
  ].join('\n')

/** The prompt check passes, and the blind check answers as given. */
const blindAnswer = (exitCode: number, stdout: string, stderr = ''): Script => (ran) =>
  ran.argv[5] === 'blind' ? { exitCode, stdout, stderr } : passing(ran)

/** A harness with one running blind runner, `b1`, named `judge`, and one other runner, `a1`. */
const withBlindRunner = async (options: Record<string, unknown> = {}) => {
  const h = harness(options)
  await h.spawnRunner('b1', { prompt: blindPrompt(), name: 'judge' })
  await h.spawnRunner('a1')
  return h
}

const denied = async (h: ReturnType<typeof harness>, e: Record<string, unknown>): Promise<string | undefined> =>
  ((await h.run('tool.call', e)) as { deny?: string }).deny

test('blind-prompt: a finding refuses the spawn at both values, with the check lines', async () => {
  const stdout = 'blind entries: 2\nholds: planwise/x.md:3 (census:ref_count)\n'
  for (const options of [{}, { agent_guard: 'deny' }]) {
    const h = harness(options, blindAnswer(1, stdout))
    const deny = await denied(h, agentCall({ prompt: blindPrompt() }))
    assert.ok(deny?.startsWith('agent guard: the blind check refused'), deny)
    assert.ok(deny!.endsWith(stdout.trim()), deny)
    assert.equal(h.nextCount(), 0)
  }
})

test('blind-prompt: a clean check passes, after the prompt is written and checked', async () => {
  const h = harness({}, blindAnswer(0, 'blind entries: 2\n'))
  const prompt = blindPrompt()
  assert.equal(await h.run('tool.call', agentCall({ prompt })), h.passed)
  assert.equal(h.writes.get(PROMPT_FILE), prompt)
  assert.deepEqual(h.runs[1]!.argv, [
    'python', '-B', '-X', 'utf8', '/plugin/scripts/dispatch_preflight.py', 'blind',
    '--candidate', TASK_FILE, '--recovery', RECOVERY, '--prompt', PROMPT_FILE,
  ])
  assert.deepEqual(h.logs, [])
})

test('blind-prompt: the Environment source file goes to the check as --env-source', async () => {
  for (const [named, passed] of [['D:/env/CLAUDE.md', 'D:/env/CLAUDE.md'], ['`docs/env.md`', `${ROOT}/docs/env.md`]]) {
    const h = harness({}, blindAnswer(0, ''))
    await h.run('tool.call', agentCall({ prompt: blindPrompt(named) }))
    assert.deepEqual(h.runs[1]!.argv.slice(-2), ['--env-source', passed], named)
  }
})

test('blind-prompt: an input the check cannot read refuses, and a check that cannot run passes', async () => {
  const refused = harness({}, blindAnswer(2, 'error: [Errno 2] No such file or directory'))
  assert.match((await denied(refused, agentCall({ prompt: blindPrompt() })))!, /error: \[Errno 2\]/)
  const crashed = harness({ agent_guard: 'deny' }, blindAnswer(1, '', 'Traceback (most recent call last):\nKeyError: x'))
  assert.equal(await crashed.run('tool.call', agentCall({ prompt: blindPrompt() })), crashed.passed)
  assert.deepEqual(crashed.logs, ['agent guard: the blind check did not run, so the call proceeds: exit 1: KeyError: x'])
})

test('blind-prompt: a blind prompt with no line to check from is refused, and a plain prompt runs no blind check', async () => {
  for (const label of ['Task file', 'Project root', 'Output directory']) {
    const h = harness()
    const deny = await denied(h, agentCall({ prompt: blindPrompt().replace(new RegExp(`^${label}:.*$`, 'm'), '') }))
    assert.match(deny!, /needs a Task file: line/, label)
    assert.equal(h.writes.size, 0, label)
  }
  const plain = harness()
  assert.equal(await plain.run('tool.call', agentCall()), plain.passed)
  assert.equal(plain.runs.length, 1)
})

test('blind-call: a blind runner reaches no Recovery file and no withheld path, in report mode', async () => {
  const h = await withBlindRunner()
  const calls: Record<string, unknown>[] = [
    { tool: 'Read', file_path: RECOVERY },
    { tool: 'Read', file_path: 'C:\\proj\\planwise\\Plans\\Demo\\Sprint-01-A\\Session-01-B\\QZX-S01-01-Recovery.md' },
    { tool: 'Read', file_path: `${ROOT}/planwise/Plans/Demo/Other/ABC-S02-01-Recovery.md` },
    { tool: 'Read', file_path: `${OUTPUTS}/QZX-parse.md` },
    { tool: 'Read', file_path: `${SESSION}/../Session-01-B/Outputs/./qzx-parse.md` },
    { tool: 'Read', file_path: 'src/orchard/parse.py' },
    { tool: 'Write', file_path: `${ROOT}/src/orchard/parse.py`, content: 'x' },
    { tool: 'Bash', command: `head -5 ${SHOWN}/QZX-S01-01-Orchestration.md` },
    { tool: 'Bash', command: 'python -c "open(\'Outputs/QZX-parse.md\')"' },
    { tool: 'PowerShell', command: 'Get-Content .\\src\\orchard\\parse.py' },
    { tool: 'Glob', pattern: '**/*-Recovery.md', path: `${ROOT}/docs` },
    { tool: 'Grep', pattern: 'total', path: SESSION },
    { tool: 'Grep', pattern: 'total', path: `${ROOT}/src` },
    { tool: 'Grep', pattern: 'total', path: ROOT },
    { tool: 'Grep', pattern: 'total' },
    { tool: 'Glob', pattern: '*.md' },
    { tool: 'Glob', pattern: '../../**', path: `${ROOT}/docs/a` },
    { tool: 'Glob', pattern: `${ROOT}/src/**/*.py`, path: `${ROOT}/docs` },
  ]
  for (const call of calls) {
    const deny = await denied(h, { agentId: 'b1', ...call })
    assert.ok(deny?.startsWith('agent guard: this task-runner is blind'), `${JSON.stringify(call)} -> ${deny}`)
  }
  assert.equal(h.nextCount(), 0)
})

test('blind-call: a blind runner keeps its own reads and writes, and another runner is untouched', async () => {
  const h = await withBlindRunner()
  for (const call of [
    { tool: 'Read', file_path: TASK_FILE },
    { tool: 'Read', file_path: `${ROOT}/src/orchard/ledger.py` },
    { tool: 'Read', file_path: `${ROOT}/src/orchard/parse.pyi` },
    { tool: 'Write', file_path: `${OUTPUTS}/QZX-judge.md`, content: 'the Recovery file was not read' },
    { tool: 'Grep', pattern: 'total', path: `${ROOT}/src/orchard/ledger.py` },
    { tool: 'Glob', pattern: '**/*.md', path: `${ROOT}/docs` },
    { tool: 'Bash', command: 'python -B src/orchard/ledger.py' },
    { tool: 'SendMessage', to: 'main', message: 'TASK_STATUS: COMPLETE' },
  ]) {
    assert.equal(await h.run('tool.call', { agentId: 'b1', ...call }), h.passed, JSON.stringify(call))
  }
  for (const agentId of ['a1', undefined]) {
    assert.equal(await h.run('tool.call', { tool: 'Read', agentId, file_path: RECOVERY }), h.passed)
    assert.equal(await h.run('tool.call', { tool: 'Grep', agentId, pattern: 'total' }), h.passed)
  }
  assert.deepEqual(h.logs, [])
})

test('blind-message: only the three fixed messages reach a blind runner, by id or by name', async () => {
  const h = await withBlindRunner()
  h.files.set(TASK_FILE, '# Task\n\n**Required headings:** <!-- one label per line -->\n- `## Verdicts`\n- `Sample`\n\n## Notes\n')
  const heading = (name: string) => `Your output lacks the required heading ${name}. Add it, then return your status block.`
  for (const to of ['b1', 'judge', 'judge@team', 'judge [3fa9c1]', 'Judge']) {
    for (const message of ['The parser drops the last row.', `${STATUS_REQUEST} Also: 4127.`, heading('## Findings'), heading('Notes'), { type: 'note' }]) {
      const deny = await denied(h, { tool: 'SendMessage', to, message })
      assert.ok(deny?.startsWith('agent guard: a blind task-runner gets only'), `${to} ${JSON.stringify(message)}`)
    }
    for (const message of [STATUS_REQUEST, RESUME_DIRECTIVE, `${heading('## Verdicts')}\n`, heading('Verdicts'), heading('`Sample`')]) {
      assert.equal(await h.run('tool.call', { tool: 'SendMessage', to, message }), h.passed, `${to} ${message}`)
    }
  }
  for (const to of ['a1', 'main']) {
    assert.equal(await h.run('tool.call', { tool: 'SendMessage', to, message: 'The parser drops the last row.' }), h.passed, to)
  }
  h.files.clear()
  assert.ok(await denied(h, { tool: 'SendMessage', to: 'b1', message: heading('## Verdicts') }))
})

test('blind-message: a broadcast is held while a blind teammate runs', async () => {
  const h = harness()
  await h.run('agent.spawn', { subagentType: RUNNER, prompt: blindPrompt(), name: 'judge' }, () => ({ model: 'm', agentId: 'b1', teammateId: 'judge@s' }))
  assert.ok(await denied(h, { tool: 'SendMessage', to: '*', message: 'row 12 is wrong' }))
  const subagent = await withBlindRunner()
  assert.equal(await subagent.run('tool.call', { tool: 'SendMessage', to: '*', message: 'row 12 is wrong' }), subagent.passed)
})

test('blind literals: the status request and the heading request are the run handler\'s own', () => {
  assert.ok(RUN_HANDLER.includes(`\`${STATUS_REQUEST}\``))
  assert.ok(RUN_HANDLER.includes('`Your output lacks the required heading {heading}. Add it, then return your status block.`'))
})

test('blind helpers: the facts of a prompt, path resolving and the Required headings list', () => {
  assert.deepEqual(blindOf(blindPrompt('none', 'none')), { taskFile: TASK_FILE, root: ROOT, recovery: RECOVERY, withheld: [RECOVERY], released: [] })
  assert.deepEqual(blindOf(''), { taskFile: '', root: '', recovery: '', withheld: [], released: [] })
  assert.equal(normalPath('C:\\a\\.\\b\\..\\c\\'), 'C:/a/c')
  assert.equal(normalPath('/a//b/../c'), '/a/c')
  assert.deepEqual(requiredHeadings('**Required headings:** `## A`\n- `B` and `C`\nnot a bullet\n- `D`'), ['## A', 'B'])
  assert.deepEqual(requiredHeadings('## A'), [])
  assert.deepEqual(requiredHeadings('```\n**Required headings:** `## Sample`\n```\n**Required headings:** `## Real`'), ['## Real'])
})

test('blind-call: a file the check released stays open, and only that file', async () => {
  const older = 'planwise/Plans/Demo/Sprint-01-A/Session-00-Z/QZX-S01-00-Recovery.md'
  const inside = 'planwise/Plans/Demo/Sprint-01-A/Session-01-B/Outputs/parts/table.md'
  const prompt = blindPrompt('none', `${SHOWN}/Outputs/parts`)
  const h = harness({}, blindAnswer(0, `blind entries: 1\r\nreleased paths: ${older}, ${inside}\r\n`))
  await h.run('tool.call', agentCall({ prompt }))
  await h.spawnRunner('b1', { prompt })
  for (const call of [
    { tool: 'Read', file_path: `${ROOT}/${older}` },
    { tool: 'Read', file_path: `${ROOT}/${inside}` },
    { tool: 'Bash', command: `wc -l ${inside}` },
  ]) {
    assert.equal(await h.run('tool.call', { agentId: 'b1', ...call }), h.passed, JSON.stringify(call))
  }
  for (const call of [
    { tool: 'Read', file_path: RECOVERY },
    { tool: 'Read', file_path: `${OUTPUTS}/parts/other.md` },
    { tool: 'Bash', command: `cat ${inside} ${OUTPUTS}/parts/other.md` },
    { tool: 'Grep', pattern: 'x', path: `${OUTPUTS}/parts` },
  ]) {
    assert.ok(await denied(h, { agentId: 'b1', ...call }), JSON.stringify(call))
  }
})

test('blind-call: a shell drive path and a ~ path open no withheld folder or file', async () => {
  const h = await withBlindRunner()
  for (const call of [
    { tool: 'Grep', pattern: 'total', path: `/c/proj/${SHOWN}` },
    { tool: 'Grep', pattern: 'total', path: '//c/proj' },
    { tool: 'Grep', pattern: 'total', path: '/mnt/c/proj/src' },
    { tool: 'Glob', pattern: '/cygdrive/c/proj/**', path: `${ROOT}/docs` },
    { tool: 'Read', file_path: '/c/proj/src/orchard/parse.py' },
    { tool: 'Grep', pattern: 'total', path: '~/proj' },
    { tool: 'Read', file_path: '~/proj/notes.md' },
  ]) {
    assert.ok(await denied(h, { agentId: 'b1', ...call }), JSON.stringify(call))
  }
})

test('blind-call: a Grep pattern is searched text, and a root file name does not hold its namesakes', async () => {
  const h = harness()
  await h.spawnRunner('b1', { prompt: blindPrompt('none', 'README.md') })
  for (const call of [
    { tool: 'Grep', pattern: '-Recovery.md', path: `${ROOT}/src/x.py` },
    { tool: 'Grep', pattern: 'README.md', path: `${ROOT}/src/x.py` },
    { tool: 'Read', file_path: `${ROOT}/docs/api/README.md` },
    { tool: 'Bash', command: 'wc -l docs/api/README.md' },
  ]) {
    assert.equal(await h.run('tool.call', { agentId: 'b1', ...call }), h.passed, JSON.stringify(call))
  }
  for (const command of ['wc -l README.md', 'wc -l ./README.md', 'wc -l "README.md"', 'wc -l /c/proj/README.md']) {
    assert.ok(await denied(h, { tool: 'Bash', agentId: 'b1', command }), command)
  }
})

test('blind-prompt: only a line that opens the block makes a prompt blind', async () => {
  const quoted = `${GOOD_PROMPT}\nPinned blocks:    heading: \`## BLIND DISPATCH — Recovery Handling\``
  const plain = harness()
  assert.equal(await plain.run('tool.call', agentCall({ prompt: quoted })), plain.passed)
  assert.equal(plain.runs.length, 1)
  const retyped = harness({}, blindAnswer(1, 'relay: x'))
  assert.ok(await denied(retyped, agentCall({ prompt: blindPrompt().replace('DISPATCH — Recovery', 'DISPATCH - Recovery') })))
})

test('blind-message: a bare shutdown request reaches a blind runner, and one with a reason does not', async () => {
  const h = await withBlindRunner()
  assert.equal(await h.run('tool.call', { tool: 'SendMessage', to: 'b1', message: { type: 'shutdown_request' } }), h.passed)
  assert.ok(await denied(h, { tool: 'SendMessage', to: 'b1', message: { type: 'shutdown_request', reason: 'row 12 is wrong' } }))
})

test('blind-call: a command word is read as the path it resolves to', async () => {
  const h = harness()
  await h.spawnRunner('b1', { prompt: blindPrompt('none', 'results, LICENSE, README.md') })
  for (const command of [
    'cat results/rows.csv',
    'grep -r total results',
    'wc -l LICENSE',
    'wc -l "$PWD/README.md"',
    'cat $(pwd)/README.md',
    'cat <./README.md',
    'cat src/../README.md',
    'cat ~/proj/README.md',
    'cat $HOME/proj/README.md',
    `cat ${ROOT}/results/a/b.txt`,
  ]) {
    assert.ok(await denied(h, { tool: 'Bash', agentId: 'b1', command }), command)
  }
  for (const call of [
    { tool: 'Bash', command: 'cat docs/results.md docs/LICENSE.txt' },
    { tool: 'Glob', pattern: 'README.md', path: `${ROOT}/docs` },
    { tool: 'Grep', pattern: 'results', path: `${ROOT}/src`, glob: '*.py' },
  ]) {
    assert.equal(await h.run('tool.call', { agentId: 'b1', ...call }), h.passed, JSON.stringify(call))
  }
})

test('blind-call: a released file opens no file that shares its name', async () => {
  const notes = `${SHOWN}/notes.md`
  const doc = 'docs/a.md'
  const prompt = blindPrompt('none', `${SHOWN}/Outputs/notes.md, ${SHOWN}/x/${doc}, docs/parts/held.md`)
  const h = harness({}, blindAnswer(0, `released paths: ${notes}, ${doc}, docs/parts\n`))
  await h.run('tool.call', agentCall({ prompt }))
  await h.spawnRunner('b1', { prompt })
  for (const command of ['cat Outputs/notes.md', `cat x/${doc}`, 'cat docs/parts/held.md']) {
    assert.ok(await denied(h, { tool: 'Bash', agentId: 'b1', command }), command)
  }
  for (const command of [`cat ${notes}`, `wc -l ${ROOT}/${doc} ${doc}`]) {
    assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'b1', command }), h.passed, command)
  }
})

test('blind-prompt: the check\'s own withheld list is guarded when the prompt puts it on another line', async () => {
  const prompt = blindPrompt('none', 'none').replace('Withheld paths: none', 'Withheld paths:\n  src/orchard/parse.py')
  const h = harness({}, blindAnswer(0, 'blind entries: 1\r\nwithheld paths: src/orchard/parse.py\r\n'))
  await h.run('tool.call', agentCall({ prompt }))
  await h.spawnRunner('b1', { prompt })
  assert.ok(await denied(h, { tool: 'Read', agentId: 'b1', file_path: `${ROOT}/src/orchard/parse.py` }))
})

test('blind-call: a command that changes folder or names a revision path is held', async () => {
  const h = await withBlindRunner()
  for (const command of [
    'cd src/orchard && cat parse.py',
    `cd ${OUTPUTS} && head QZX-parse.md`,
    '(cd docs; ls)',
    'pushd src/orchard; cat parse.py',
    'Set-Location src/orchard; Get-Content parse.py',
    'git -C src/orchard show HEAD:./parse.py',
    'git -C src/orchard show HEAD:parse.py',
    `git -C ${SESSION} log -p -- Outputs/QZX-parse.md`,
  ]) {
    assert.ok(await denied(h, { tool: 'Bash', agentId: 'b1', command }), command)
  }
  for (const command of ['echo "a; cd b"', 'git -C src/orchard show HEAD:./ledger.py', 'python -B -c "print(1)"']) {
    assert.equal(await h.run('tool.call', { tool: 'Bash', agentId: 'b1', command }), h.passed, command)
  }
})

test('blind-call: a name that only ends like a Recovery file is an ordinary file', async () => {
  const h = await withBlindRunner()
  for (const file_path of [`${ROOT}/docs/disaster-recovery.md`, `${SESSION}/QZX-S01-01-02-Task-Judge-Recovery.md`]) {
    assert.equal(await h.run('tool.call', { tool: 'Read', agentId: 'b1', file_path }), h.passed, file_path)
  }
  for (const call of [
    { tool: 'Read', file_path: `${ROOT}/planwise/Plans/M/ABC-META-S1-01-Recovery.md` },
    { tool: 'Bash', command: 'cat planwise/Plans/*/*/*-Recovery.md' },
    { tool: 'Glob', pattern: '**/QZX-*-recovery.md', path: `${ROOT}/docs` },
  ]) {
    assert.ok(await denied(h, { agentId: 'b1', ...call }), JSON.stringify(call))
  }
})

// --- pure helpers ---

test('helpers: bareVerbs and looksUnfinished', () => {
  assert.deepEqual(bareVerbs('FOO=1 find . -name x'), ['find'])
  assert.deepEqual(bareVerbs("awk -F'|' '{print $1}' a.txt"), ['awk'])
  assert.deepEqual(bareVerbs('git log | tail -3'), [])
  assert.deepEqual(bareVerbs(undefined), [])
  assert.equal(looksUnfinished('All steps ran.'), false)
  assert.equal(looksUnfinished(''), false)
  assert.equal(looksUnfinished('Step 4 is next. Let me write the handler'), false)
  assert.equal(looksUnfinished('Step 4 is next.\nLet me write the handler'), true)
})

test('reviewer, contract: the agent file says which of two contradicting items holds', async () => {
  const { readFile } = await import('node:fs/promises')
  const agent = await readFile(new URL('../../plugins/planwise/agents/release-reviewer.md', import.meta.url), 'utf8')
  assert.match(agent, /the one with the higher number holds/)
  assert.match(agent, /names the number that overrides it/)
})
