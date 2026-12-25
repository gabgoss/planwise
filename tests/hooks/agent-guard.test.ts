import { test } from 'node:test'
import assert from 'node:assert/strict'

// The module under test. GUARD_URL points the same tests at another copy of agent-guard.ts.
const target = process.env.GUARD_URL ?? new URL('../../plugins/planwise/hooks/agent-guard.ts', import.meta.url).href
const guard = await import(target)
const { register, RUNNER, RESUME_DIRECTIVE, bareVerbs, looksUnfinished, missingClauses, modeOf } = guard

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
].join('\n')

// Prompts copied from workflows/plan-bodies.js: the preflight agent and a reader agent.
const PREFLIGHT_PROMPT = 'Preflight for a plan-bodies run. Report facts only. Write no file and author nothing.'
const READER_PROMPT = 'You are a reader for a plan-authoring run. Read these files and report facts. Do not edit any file.'

/** Registers the guard against a fake engine: captured hooks and recorded log lines. */
const harness = (options: Record<string, unknown> = {}) => {
  const hooks = new Map<string, Rec>()
  const on = (name: string, run: (...a: unknown[]) => unknown) => {
    const rec: Rec = { run }
    hooks.set(name, rec)
    return { catch: (c: (...a: unknown[]) => unknown) => void (rec.catcher = c) }
  }
  const logs: string[] = []
  const $ = { ui: { log: (text: string) => void logs.push(text) } }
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
  return { run, caught, spawnRunner, logs, passed, nextCount: () => nextCalls }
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
