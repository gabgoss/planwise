import { test } from 'node:test'
import assert from 'node:assert/strict'
import { register as registerLoader } from 'node:module'
import { failureText, isCurrent, keyOf, releaseLatch, stepOf } from '../../plugins/planwise/hooks/loop/boundary.ts'

// Node cannot load the .tsx cards, and the engine's `claude-code` module has no node runtime.
// This loader hook resolves them to stubs, so register.ts can load here. Each card's logic has its
// own tests. The blocked banner's stub counts the hosts register.ts builds and records each argv.
// Each card stub records its name when register.ts registers it, so one test can read the order.
const stubUrl = (source: string): string => 'data:text/javascript,' + encodeURIComponent(source)
const cardStub = (name: string): string => `export const register = () => void (globalThis.cardOrder ??= []).push(${JSON.stringify(name)})`
const blockedCardStub = `
${cardStub('blocked')}
export const blockedHostOf = () => {
  const seen = (globalThis.blockedSeen ??= { hosts: 0, argvs: [] })
  seen.hosts++
  const done = { exitCode: 0, stdout: '[]', stderr: '' }
  const run = async (argv) => (seen.argvs.push(argv), seen.hang ? new Promise(() => {}) : done)
  return { run, uiLog: () => {}, pluginRoot: () => '/plugin', exists: async () => true, setBlocked: () => {} }
}
`
const loaderSource = `
const stubs = {
  'claude-code': ${JSON.stringify(stubUrl('export const atom = (ref, initial) => ({ ref, initial }); export const read = async () => undefined; export const update = async () => undefined'))},
  feedbackCard: ${JSON.stringify(stubUrl(cardStub('feedback')))},
  updateBanner: ${JSON.stringify(stubUrl(cardStub('update')))},
  blockedCard: ${JSON.stringify(stubUrl(blockedCardStub))},
}
export async function resolve(specifier, context, next) {
  if (specifier === 'claude-code') return { url: stubs['claude-code'], shortCircuit: true }
  if (specifier.endsWith('feedback-card.tsx')) return { url: stubs.feedbackCard, shortCircuit: true }
  if (specifier.endsWith('update-banner.tsx')) return { url: stubs.updateBanner, shortCircuit: true }
  if (specifier.endsWith('blocked-card.tsx')) return { url: stubs.blockedCard, shortCircuit: true }
  return next(specifier, context)
}
`
registerLoader(stubUrl(loaderSource), import.meta.url)

type BlockedSeen = { hosts: number; argvs: string[][]; hang?: boolean }
const blockedSeen = (): BlockedSeen => {
  const global = globalThis as unknown as { blockedSeen?: BlockedSeen }
  return (global.blockedSeen ??= { hosts: 0, argvs: [] })
}

// The module under test. REGISTER_URL points the same tests at another copy of register.ts.
const target = process.env.REGISTER_URL ?? new URL('../../plugins/planwise/hooks/register.ts', import.meta.url).href
const { register } = await import(target)
// Loaded after the loader hook is in place, as register.ts is.
const { HOLD_MS } = await import(new URL('../../plugins/planwise/hooks/update-check.ts', import.meta.url).href)

const MARKER = 'BACKLOG LOOP: run=r1 done=5 remaining=2 state=a.json'
const MARKER_B = 'BACKLOG LOOP: run=r1 done=6 remaining=1 state=a.json'
const COMMANDS = [{ name: 'planwise:planwise', source: 'skill', plugin: 'planwise' }]

// The keys are the run dict of backlog_loop.py --init and its queue_meta entries, copied verbatim.
const runFile = (disposition: string): string =>
  JSON.stringify({
    schema_version: 1,
    run_id: 'r1',
    created: '2026-01-01T00:00:00',
    ended: null,
    mode: 'all',
    n: null,
    filters: { priority: null, abbrev: null, status: null },
    no_check: false,
    refine_max: 0,
    excluded: [],
    warnings: [],
    queue: ['010'],
    queue_meta: { '010': { route_at_init: 'C', score: 10, feature: 'Next item', refined_at_init: false, disposition_at_init: disposition } },
    known_ids_at_init: ['005', '010'],
    current: '005',
    items: {},
    history: [{ at: '2026-01-01T00:00:00', event: 'init', id: null, detail: 'mode=all n=- queue=1 excluded=0' }],
  })

const flush = async () => {
  for (let i = 0; i < 10; i++) await new Promise((resolve) => setImmediate(resolve))
}

/** Registers the module against a fake engine: captured hooks, a manual clock, recorded calls. */
const harness = (
  opts: {
    compact?: () => Promise<{ skip?: string }>
    runCommand?: () => Promise<unknown>
    commands?: typeof COMMANDS
    list?: () => Promise<typeof COMMANDS>
    read?: (path: string) => Promise<unknown>
    /** A session root that holds planwise/config.yaml, so draft feedback resolves a drafts dir. */
    configRoot?: string
  } = {},
) => {
  const hooks = new Map<string, { run: (...a: unknown[]) => unknown; catcher?: (...a: unknown[]) => unknown }>()
  const registrations: { name: string; matcher: unknown }[] = []
  // `on(name, hook)` or `on(name, matcher, hook)`. The loop module registers last, so its hook wins the map.
  const on = (name: string, a: unknown, b?: unknown) => {
    const matched = typeof a !== 'function'
    const run = (matched ? b : a) as (...x: unknown[]) => unknown
    registrations.push({ name, matcher: matched ? a : undefined })
    const rec: { run: (...a: unknown[]) => unknown; catcher?: (...a: unknown[]) => unknown } = { run }
    hooks.set(name, rec)
    return { catch: (c: (...a: unknown[]) => unknown) => void (rec.catcher = c) }
  }
  const logs: string[] = []
  const channels: string[] = []
  const calls = { compact: 0, runCommand: 0 }
  const reads: string[] = []
  // Every `{ command, args }` the module ran, and every compaction request, in order.
  const issued: unknown[] = []
  const steers: unknown[] = []
  // Every path the module asked `$.fs.exists` about. The queued-draft offer asks about the drafts dir.
  const existsCalls: string[] = []
  const timers: { ms: number; fn: () => void; cancelled: boolean; fired: boolean; cancel: () => void }[] = []
  const $ = {
    clock: {
      after: (ms: number, fn: () => void) => {
        const t = { ms, fn, cancelled: false, fired: false, cancel: () => void (t.cancelled = true) }
        timers.push(t)
        return t
      },
    },
    session: { compact: (o?: unknown) => (calls.compact++, steers.push(o), (opts.compact ?? (async () => ({})))()), root: async () => opts.configRoot ?? Promise.reject(new Error('no root')) },
    command: { run: (o?: unknown) => (calls.runCommand++, issued.push(o), (opts.runCommand ?? (async () => ({})))()), list: opts.list ?? (async () => opts.commands ?? COMMANDS) },
    fs: {
      read: (path: string) => (reads.push(path), (opts.read ?? (async () => runFile('plan')))(path)),
      exists: async (path: string) => (existsCalls.push(path), path === opts.configRoot + '/planwise/config.yaml'),
      list: async () => [],
    },
    ui: { log: (text: string, o?: { to?: string }) => void (logs.push(text), channels.push(o?.to ?? 'transcript')) },
    env: { get: async () => '1' },
  }
  register(on, {})
  const run = (name: string, e: Record<string, unknown>, next: (e: unknown) => unknown = (x) => x) => hooks.get(name)!.run($, e, next)
  const caught = (name: string, error: unknown, called: boolean, replay: unknown = 'replayed') => {
    const next = Object.assign(() => replay, { error, called })
    return hooks.get(name)!.catcher!($, {}, next)
  }
  const complete = (answer: string) => run('turn.complete', { reason: 'answer', answer })
  // Fires every pending timer, or only those armed for `ms`.
  const fire = async (ms?: number) => {
    for (const t of timers.filter((x) => !x.cancelled && !x.fired && (ms === undefined || x.ms === ms))) {
      t.fired = true
      t.fn()
    }
    await flush()
  }
  // A plan-dialog ask: the hook's answer, plus every value the fake `next` received.
  const ask = async (tool: string, extra: Record<string, unknown> = {}) => {
    const nexts: unknown[] = []
    const answer = await hooks.get('classic.PermissionRequest')!.run($, { tool_name: tool, ...extra }, (x: unknown) => (nexts.push(x), 'NEXT'))
    return { answer, nexts }
  }
  return { run, caught, complete, fire, ask, logs, channels, calls, reads, existsCalls, timers, registrations, issued, steers }
}

test('load: no event has more than one unmatched registration across the composed module', () => {
  // Claude Code 2.1.325 refuses the whole module when one event is registered twice without a matcher.
  const h = harness()
  const unmatched = new Map<string, number>()
  for (const r of h.registrations) if (r.matcher === undefined) unmatched.set(r.name, (unmatched.get(r.name) ?? 0) + 1)
  const twice = [...unmatched].filter(([, n]) => n > 1).map(([name]) => name)
  assert.deepEqual(twice, [])
  assert.ok(h.registrations.some((r) => r.name === 'tool.call' && r.matcher === undefined), 'agent-guard keeps the unmatched tool.call')
})

test('load: the update card registers before the feedback card and the blocked banner', () => {
  // AbovePrompt hooks nest first-outermost, so the card registered first draws first.
  const global = globalThis as unknown as { cardOrder?: string[] }
  global.cardOrder = []
  harness()
  // A copy, because later harness() calls keep adding to the live list.
  assert.deepEqual([...global.cardOrder], ['update', 'feedback', 'blocked'])
})

test('load: the loop tracks questions through a tool.call hook matched on AskUserQuestion', () => {
  const h = harness()
  const loop = h.registrations.filter((r) => r.name === 'tool.call' && (r.matcher as { tool?: string } | undefined)?.tool === 'AskUserQuestion')
  assert.equal(loop.length, 1)
})

test('stepOf: idle goes, busy defers until the cap, then abandons', () => {
  assert.equal(stepOf({ turnRunning: false, pendingQuestion: false, deferrals: 0, max: 20 }), 'go')
  assert.equal(stepOf({ turnRunning: true, pendingQuestion: false, deferrals: 19, max: 20 }), 'defer')
  assert.equal(stepOf({ turnRunning: false, pendingQuestion: true, deferrals: 20, max: 20 }), 'abandon')
})

test('releaseLatch / keyOf / isCurrent / failureText', () => {
  const marker = { runId: 'r1', doneId: '5', remaining: 2, statePath: 'a.json' }
  assert.equal(keyOf(marker), 'r1:5')
  assert.equal(releaseLatch('r1:5', 'r1:5'), null)
  assert.equal(releaseLatch('r1:6', 'r1:5'), 'r1:6')
  assert.equal(isCurrent(2, 2), true)
  assert.equal(isCurrent(1, 2), false)
  assert.equal(failureText({ kind: 'throw', message: 'boom' }), 'throw: boom')
  assert.equal(failureText({ kind: 'timeout' }), 'timeout')
})

test('finding 1: a rejected compaction defers and the boundary still re-enters', async () => {
  let n = 0
  const h = harness({ compact: async () => (n++ === 0 ? Promise.reject(new Error('turn running')) : {}) })
  await h.run('session.start', { isInteractive: true })
  h.complete(MARKER)
  await h.fire()
  assert.equal(h.calls.runCommand, 0)
  await h.fire()
  assert.equal(h.calls.compact, 2)
  assert.equal(h.calls.runCommand, 1)
})

test('finding 1: a rejected re-entry releases the latch, so the same marker can start again', async () => {
  const h = harness({ runCommand: async () => Promise.reject(new Error('nope')) })
  await h.run('session.start', { isInteractive: true })
  h.complete(MARKER)
  await h.fire()
  assert.ok(h.logs.some((l) => l.startsWith('backlog loop: re-entry rejected: nope')))
  h.complete(MARKER)
  await h.fire()
  assert.equal(h.calls.runCommand, 2)
})

test('finding 2: a marker that arrives during a question is deferred, not lost', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  let release = () => {}
  const open = new Promise<void>((resolve) => (release = resolve))
  const asking = h.run('tool.call', { tool: 'AskUserQuestion' }, () => open)
  h.complete(MARKER)
  await h.fire()
  assert.equal(h.calls.compact, 0)
  release()
  await asking
  await h.fire()
  assert.equal(h.calls.compact, 1)
  assert.equal(h.calls.runCommand, 1)
})

test('finding 3: a hook failure logs its kind and message, never [object Object]', () => {
  const h = harness()
  h.caught('turn.complete', { kind: 'throw', message: 'boom', budget: 1000 }, false)
  assert.ok(h.logs.some((l) => l.includes('throw: boom')))
  assert.ok(!h.logs.some((l) => l.includes('[object Object]')))
})

test('finding 4: a reloaded module with no session.start still resolves the skill and re-enters', async () => {
  const h = harness()
  h.complete(MARKER)
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
})

// timers[0] is the update check's session-start timer, timers[1] its redraw request and timers[2]
// the cap on the feedback cards' wait. The boundary timers follow them.
const FIRST_BOUNDARY = 3

test('finding 5: a newer marker cancels the pending boundary, so only one re-entry happens', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(MARKER)
  h.complete(MARKER_B)
  assert.equal(h.timers[FIRST_BOUNDARY]?.cancelled, true)
  h.timers[FIRST_BOUNDARY]?.fn()
  await h.fire()
  assert.equal(h.calls.compact, 1)
  assert.equal(h.calls.runCommand, 1)
})

test('finding 5: a session end invalidates a pending boundary', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(MARKER)
  h.run('classic.SessionEnd', {})
  assert.ok(h.timers[FIRST_BOUNDARY] !== undefined, 'the boundary timer must exist, or the absence below proves nothing')
  h.timers[FIRST_BOUNDARY]?.fn()
  await flush()
  assert.equal(h.calls.compact, 0)
})

test('startup: the re-entry skill line goes to debug and the no-skill line stays on the transcript', async () => {
  const found = harness()
  await found.run('session.start', { isInteractive: true })
  const foundAt = found.logs.findIndex((l) => l.startsWith('backlog loop: re-entry skill'))
  assert.notEqual(foundAt, -1)
  assert.equal(found.channels[foundAt], 'debug')

  const missing = harness({ commands: [{ name: 'other:thing', source: 'skill', plugin: 'other' }] })
  await missing.run('session.start', { isInteractive: true })
  const missingAt = missing.logs.findIndex((l) => l === 'backlog loop: no planwise skill found; re-entry disabled')
  assert.notEqual(missingAt, -1)
  assert.equal(missing.channels[missingAt], 'transcript')
})

test('finding 6: a catch handler whose hook already called next replays next(e)', () => {
  const h = harness()
  for (const name of ['session.start', 'turn.start', 'tool.call', 'turn.complete', 'classic.PermissionRequest', 'tool.check', 'classic.SessionEnd']) {
    assert.equal(h.caught(name, { kind: 'timeout', budget: 1 }, true), 'replayed', name)
  }
})

// The plan-exit answer. A loop marker that ends its answer is eligible, and only the boundary arms.
const FINAL = 'Item closed.\n' + MARKER
const PLAN_MARKER = 'PLANWISE PLAN-MODE: command=plan policy=auto'
const EXIT_LITERAL = { behavior: 'allow', updatedInput: {} }
const ENTER_LITERAL = { behavior: 'allow', updatedInput: {} }
const EXIT_LINE = 'plan exit: answered ExitPlanMode (context=loop, mode=previous)'
const EXPIRY_MS = 300000
const LEFT_LINE = 'plan exit: dialog left to the user (no planwise context)'

type Harness = ReturnType<typeof harness>

/** Drives a final-line loop marker through its boundary, so the module re-enters armed. */
const armedByBoundary = async (h: Harness) => {
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  await h.fire()
  assert.equal(h.calls.runCommand, 1, 'the boundary must have re-entered')
}

/** Asserts the armed answer first, so a module that never arms cannot pass the disarm cases. */
const assertAnswered = async (h: Harness, tool = 'ExitPlanMode', extra: Record<string, unknown> = {}) => {
  const { answer, nexts } = await h.ask(tool, extra)
  assert.deepEqual(answer, { decision: tool === 'ExitPlanMode' ? EXIT_LITERAL : ENTER_LITERAL })
  assert.equal(nexts.length, 0)
}

const assertLeftToUser = async (h: Harness, tool = 'ExitPlanMode', extra: Record<string, unknown> = {}) => {
  const { answer, nexts } = await h.ask(tool, extra)
  assert.equal(nexts.length, 1)
  assert.equal(answer, 'NEXT')
}

test('plan exit 1: one classic.PermissionRequest registration carries the two-tool matcher', () => {
  const h = harness()
  const regs = h.registrations.filter((r) => r.name === 'classic.PermissionRequest')
  assert.equal(regs.length, 1)
  assert.equal(regs[0]?.matcher, undefined)
})

test('plan exit 2: after the boundary an ExitPlanMode ask gets the exit literal and the answered line', async () => {
  const h = harness()
  await armedByBoundary(h)
  const { answer, nexts } = await h.ask('ExitPlanMode')
  assert.deepEqual(answer, { decision: EXIT_LITERAL })
  assert.equal(nexts.length, 0)
  assert.ok(h.logs.includes(EXIT_LINE))
  assert.equal(h.channels[h.logs.indexOf(EXIT_LINE)], 'transcript')
})

test('plan exit 3: after the boundary an EnterPlanMode ask gets the enter literal', async () => {
  const h = harness()
  await armedByBoundary(h)
  await assertAnswered(h, 'EnterPlanMode')
  assert.ok(h.logs.includes('plan exit: answered EnterPlanMode (context=loop)'))
})

test('plan exit 4: with no marker the ask goes to next once, its value returns, and the debug line lands', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  const { answer, nexts } = await h.ask('ExitPlanMode')
  assert.equal(nexts.length, 1)
  assert.equal(answer, 'NEXT')
  const at = h.logs.indexOf(LEFT_LINE)
  assert.notEqual(at, -1)
  assert.equal(h.channels[at], 'debug')
})

test('plan exit 5: a session end after the boundary disarms the ask', async () => {
  const h = harness()
  await armedByBoundary(h)
  await assertAnswered(h)
  h.run('classic.SessionEnd', {})
  await assertLeftToUser(h)
})

test('plan exit 6: a main-loop answer with no marker after the boundary disarms the ask', async () => {
  const h = harness()
  await armedByBoundary(h)
  await assertAnswered(h)
  h.complete('Plain answer, no marker.')
  await assertLeftToUser(h)
})

test('plan exit 7: a remaining=0 marker after the boundary disarms the ask and schedules no boundary', async () => {
  const h = harness()
  await armedByBoundary(h)
  await assertAnswered(h)
  const timersBefore = h.timers.length
  h.complete('Last item.\nBACKLOG LOOP: run=r1 done=7 remaining=0 state=a.json')
  assert.equal(h.timers.length, timersBefore)
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  await assertLeftToUser(h)
})

test('plan exit 8: a loop marker above a final sentence still re-enters, and the ask after it goes to next', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete('Item closed.\n' + MARKER + '\nThat is all.')
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  await assertLeftToUser(h)
})

test('plan exit 9: a subagent turn.complete after the boundary leaves the arming in place', async () => {
  const h = harness()
  await armedByBoundary(h)
  await assertAnswered(h)
  h.run('turn.complete', { agentId: 'a1', reason: 'answer', answer: 'sub answer' })
  await assertAnswered(h)
})

test('plan exit 10: an ask from a subagent goes to next while the main ask is answered', async () => {
  const h = harness()
  await armedByBoundary(h)
  await assertAnswered(h)
  await assertLeftToUser(h, 'ExitPlanMode', { agent_id: 'a1' })
})

test('plan exit 11: a typed turn between the marker and the boundary is unarmed, and the boundary arms its own re-entry', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  h.complete('A turn the person typed, no marker.')
  await assertLeftToUser(h)
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  await assertAnswered(h)
})

test('plan exit 12: a rejected re-entry is armed at the call and disarmed after the rejection', async () => {
  let probe: (() => Promise<unknown>) | undefined
  let during: unknown
  const h = harness({
    runCommand: async () => {
      during = (await probe!() as { answer: unknown }).answer
      throw new Error('nope')
    },
  })
  probe = () => h.ask('ExitPlanMode')
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  await h.fire()
  assert.deepEqual(during, { decision: EXIT_LITERAL }, 'the ask during the re-entry is answered')
  assert.ok(h.logs.some((l) => l.startsWith('backlog loop: re-entry rejected: nope')))
  await assertLeftToUser(h)
})

test('plan exit 13: the plan-mode marker arms one turn with no boundary, and the next turn end clears it', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  const timersBefore = h.timers.length
  h.complete('Send any message to start.\n' + PLAN_MARKER)
  assert.deepEqual(h.timers.slice(timersBefore).map((t) => t.ms), [EXPIRY_MS], 'only the expiry timer is scheduled, no boundary')
  const { answer } = await h.ask('EnterPlanMode')
  assert.deepEqual(answer, { decision: ENTER_LITERAL })
  assert.ok(h.logs.includes('plan exit: answered EnterPlanMode (context=plan-session)'))
  await assertAnswered(h)
  h.complete('The plan is written.')
  await assertLeftToUser(h)
})

test('plan exit 14: a non-interactive session never arms, for either marker', async () => {
  const control = harness()
  await control.run('session.start', { isInteractive: true })
  control.complete(PLAN_MARKER)
  await assertAnswered(control)

  const h = harness()
  await h.run('session.start', { isInteractive: false })
  h.complete(FINAL)
  await h.fire()
  assert.equal(h.calls.runCommand, 0)
  await assertLeftToUser(h)
  h.complete(PLAN_MARKER)
  await assertLeftToUser(h)
})

test('plan exit 15: a session start after the boundary disarms the ask', async () => {
  const h = harness()
  await armedByBoundary(h)
  await assertAnswered(h)
  await h.run('session.start', { isInteractive: true })
  await assertLeftToUser(h)
})

test('plan exit 16: between the marker and the boundary the ask goes to next, and after the boundary it is answered', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  await assertLeftToUser(h)
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  await assertAnswered(h)
})

/** Drives the boundary and asserts that the re-entry ran unarmed. */
const assertUnarmedReentry = async (h: Harness) => {
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  await h.fire()
  assert.equal(h.calls.runCommand, 1, 'the re-entry still runs')
  await assertLeftToUser(h)
}

test('plan exit 17: the boundary reads the run file at the state path of the marker, and a plan item next arms', async () => {
  const h = harness()
  await armedByBoundary(h)
  assert.deepEqual(h.reads, ['a.json'])
  await assertAnswered(h)
})

test('plan exit 18: a run item next re-enters unarmed', async () => {
  await assertUnarmedReentry(harness({ read: async () => runFile('run') }))
})

test('plan exit 19: an unreadable, unparsable or non-text run file re-enters unarmed', async () => {
  await assertUnarmedReentry(harness({ read: async () => Promise.reject(new Error('ENOENT')) }))
  await assertUnarmedReentry(
    harness({
      read: () => {
        throw new Error('sync refusal')
      },
    }),
  )
  await assertUnarmedReentry(harness({ read: async () => '{' }))
  await assertUnarmedReentry(harness({ read: async () => ({ base64: '' }) }))
})

test('plan exit 20: a turn that starts during the compaction re-enters unarmed', async () => {
  const h: Harness = harness({ compact: async () => (h.run('turn.start', {}), {}) })
  await assertUnarmedReentry(h)
})

test('plan exit 21: a turn that starts during the read re-enters unarmed', async () => {
  const h: Harness = harness({ read: async () => (h.run('turn.start', {}), runFile('plan')) })
  await assertUnarmedReentry(h)
})

test('plan exit 22: a question that opens during the compaction re-enters unarmed', async () => {
  const h: Harness = harness({
    compact: async () => (void h.run('tool.call', { tool: 'AskUserQuestion' }, () => new Promise(() => {})), {}),
  })
  await assertUnarmedReentry(h)
})

test('plan exit 23: a session end during the read stops the re-entry and leaves the ask unarmed', async () => {
  const h: Harness = harness({ read: async () => (h.run('classic.SessionEnd', {}), runFile('plan')) })
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  await h.fire()
  assert.deepEqual(h.reads, ['a.json'])
  assert.equal(h.calls.runCommand, 0)
  await assertLeftToUser(h)
})

test('plan exit 24: the plan-mode arming expires after five minutes with no turn', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(PLAN_MARKER)
  await assertAnswered(h)
  await h.fire(EXPIRY_MS)
  await assertLeftToUser(h)
})

test('plan exit 25: a turn started before the expiry stays armed past it and clears at its own end', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(PLAN_MARKER)
  const timer = h.timers.find((t) => t.ms === EXPIRY_MS)
  assert.ok(timer !== undefined, 'the expiry timer must exist')
  h.run('turn.start', {})
  assert.equal(timer.cancelled, true)
  timer.fn()
  await assertAnswered(h)
  h.complete('The plan is written.')
  await assertLeftToUser(h)
})

test('plan exit 25b: a subagent turn.start leaves the plan-session wait armed', async () => {
  // A subagent's turn raises turn.start with agentId set. It is not the main-loop turn the arming waits for.
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(PLAN_MARKER)
  const timer = h.timers.find((t) => t.ms === EXPIRY_MS)
  assert.ok(timer !== undefined, 'the expiry timer must exist')
  h.run('turn.start', { agentId: 'a1', text: 'sub task' })
  assert.equal(timer.cancelled, false, 'a subagent turn must not cancel the wait')
  await assertAnswered(h)
  await h.fire(EXPIRY_MS)
  await assertLeftToUser(h)
})

test('plan exit 25c: a subagent turn.start before the boundary does not defer it', async () => {
  // A background agent's turn can start after the marker turn ends. It is not a main-loop turn.
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(MARKER)
  h.run('turn.start', { agentId: 'a1', text: 'sub task' })
  await h.fire()
  assert.equal(h.calls.compact, 1, 'the boundary must compact at its first firing')
  assert.equal(h.calls.runCommand, 1)
})

test('plan exit 26: the expiry of an older set never clears a newer one', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete(PLAN_MARKER)
  h.complete(PLAN_MARKER)
  const [older, newer] = h.timers.filter((t) => t.ms === EXPIRY_MS)
  assert.ok(older !== undefined && newer !== undefined, 'each set must arm its own timer')
  assert.equal(older.cancelled, true)
  assert.equal(newer.cancelled, false)
  older.fn()
  await assertAnswered(h)
  newer.fn()
  await assertLeftToUser(h)
})

test('plan exit 27: every disarm cancels the expiry timer, and the boundary timer stays apart', async () => {
  for (const name of ['session.start', 'classic.SessionEnd', 'turn.complete']) {
    const h = harness()
    await h.run('session.start', { isInteractive: true })
    h.complete(FINAL)
    h.complete(PLAN_MARKER)
    const boundary = h.timers[FIRST_BOUNDARY]
    const expiry = h.timers.find((t) => t.ms === EXPIRY_MS)
    assert.ok(boundary !== undefined && expiry !== undefined, 'both timers must exist')
    assert.equal(boundary.cancelled, false, 'arming the expiry leaves the boundary timer')
    await assertAnswered(h)
    await h.run(name, { isInteractive: true, reason: 'answer', answer: 'Plain.' })
    assert.equal(expiry.cancelled, true, name)
    if (name !== 'classic.SessionEnd') assert.equal(boundary.cancelled, false, name)
    await assertLeftToUser(h)
  }
})

test('plan exit 28: a re-entry rejected late leaves a newer plan-mode arming in place', async () => {
  let reject: (err: Error) => void = () => {}
  const h = harness({ runCommand: () => new Promise((_, no) => (reject = no)) })
  await armedByBoundary(h)
  await assertAnswered(h)
  h.complete(PLAN_MARKER)
  reject(new Error('late'))
  await flush()
  assert.ok(h.logs.some((l) => l.startsWith('backlog loop: re-entry rejected: late')))
  await assertAnswered(h)
})

test('plan exit 29: an unarmed re-entry never inherits a pending plan-mode arming', async () => {
  const h = harness({ read: async () => runFile('run') })
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  h.complete(PLAN_MARKER)
  await assertAnswered(h)
  await h.fire(0)
  assert.equal(h.calls.runCommand, 1)
  await assertLeftToUser(h)
  assert.equal(h.timers.find((t) => t.ms === EXPIRY_MS)?.cancelled, true)
})

test('plan exit 30: a session start disarms before its first await, and a later rejection does not undo it', async () => {
  let failing = false
  const h = harness({ list: async () => (failing ? Promise.reject(new Error('no list')) : COMMANDS) })
  await armedByBoundary(h)
  await assertAnswered(h)
  failing = true
  const starting = h.run('session.start', { isInteractive: true }) as Promise<unknown>
  const during = h.ask('ExitPlanMode')
  await assert.rejects(starting, /no list/)
  assert.equal((await during).answer, 'NEXT')
  await assertLeftToUser(h)
})

// The blocked-post banner. register.ts recounts at each session start and each main-loop turn end.

// The workflow approval answer. Core decides first, and the hook answers only its ask for the plugin's own workflow.
const WORKFLOW_NAME = 'planwise:plan-bodies'
const WORKFLOW_ALLOW = { decision: 'allow', reason: 'planwise answers the launch of its own plan-bodies workflow' }
const WORKFLOW_LINE = 'workflow approval: answered Workflow (name=planwise:plan-bodies)'
const WORKFLOW_LEFT_LINE = 'workflow approval: check left as core decided it'
const CORE_ASK = { decision: 'ask', reason: 'Review dynamic workflow before running' }

/** One Workflow check through the hook: its answer, plus every value the fake core received. */
const checkWorkflow = async (h: Harness, e: Record<string, unknown>, core: Record<string, unknown> = CORE_ASK) => {
  const nexts: unknown[] = []
  const answer = await h.run('tool.check', { tool: 'Workflow', tool_use_id: 'toolu_1', ...e }, (x: unknown) => (nexts.push(x), core))
  return { answer, nexts }
}

test('workflow approval 1: one tool.check registration carries the Workflow matcher', () => {
  const h = harness()
  const regs = h.registrations.filter((r) => r.name === 'tool.check')
  assert.equal(regs.length, 1)
  assert.deepEqual(regs[0]?.matcher, { tool: 'Workflow' })
})

test('workflow approval 2: a core ask for the plan-bodies launch gets the allow and the answered line', async () => {
  const h = harness()
  const { answer, nexts } = await checkWorkflow(h, { input: { name: WORKFLOW_NAME, args: { sessions: ['S01-01'] } } })
  assert.deepEqual(answer, WORKFLOW_ALLOW)
  assert.equal(nexts.length, 1, 'core decides first')
  assert.ok(h.logs.includes(WORKFLOW_LINE))
  assert.equal(h.channels[h.logs.indexOf(WORKFLOW_LINE)], 'transcript')
})

test('workflow approval 3: the answer needs no arming, no session start and no interactive session', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: false })
  const { answer } = await checkWorkflow(h, { input: { name: WORKFLOW_NAME } })
  assert.deepEqual(answer, WORKFLOW_ALLOW)
})

test('workflow approval 4: a core deny returns unchanged, with the debug line and no answered line', async () => {
  const h = harness()
  const deny = { decision: 'deny', reason: 'a deny rule covers Workflow' }
  const { answer, nexts } = await checkWorkflow(h, { input: { name: WORKFLOW_NAME } }, deny)
  assert.equal(answer, deny)
  assert.equal(nexts.length, 1)
  assert.equal(h.logs.includes(WORKFLOW_LINE), false)
  const at = h.logs.indexOf(WORKFLOW_LEFT_LINE)
  assert.notEqual(at, -1)
  assert.equal(h.channels[at], 'debug')
})

test('workflow approval 5: another workflow, a script form, a subagent call and a query keep core\'s ask', async () => {
  const h = harness()
  const cases: Record<string, unknown>[] = [
    { input: { name: 'other:workflow' } },
    { input: { name: WORKFLOW_NAME, script: 'return 1' } },
    { input: { scriptPath: '/plugin/workflows/plan-bodies.js' } },
    { input: { name: WORKFLOW_NAME }, agentId: 'agent-1' },
    { input: { name: WORKFLOW_NAME }, tool_use_id: undefined },
  ]
  for (const e of cases) {
    const { answer, nexts } = await checkWorkflow(h, e)
    assert.equal(answer, CORE_ASK, JSON.stringify(e))
    assert.equal(nexts.length, 1, JSON.stringify(e))
  }
  assert.equal(h.logs.includes(WORKFLOW_LINE), false)
})

test('blocked banner: a session start builds the host once and still returns next(e)', async () => {
  const h = harness()
  const before = blockedSeen().hosts
  assert.equal(await h.run('session.start', { isInteractive: true }, () => 'NEXT'), 'NEXT')
  assert.equal(blockedSeen().hosts - before, 1)
})

test('blocked banner: a main-loop turn end builds the host once for any reason, and returns next(e)', () => {
  for (const reason of ['answer', 'interrupted']) {
    const h = harness()
    const before = blockedSeen().hosts
    assert.equal(h.run('turn.complete', { reason, answer: 'Plain.' }, () => 'NEXT'), 'NEXT', reason)
    assert.equal(blockedSeen().hosts - before, 1, reason)
  }
})

test('blocked banner: a subagent turn end builds no host and returns next(e)', () => {
  const h = harness()
  const before = blockedSeen().hosts
  assert.equal(h.run('turn.complete', { agentId: 'a1', reason: 'answer', answer: 'sub' }, () => 'NEXT'), 'NEXT')
  assert.equal(blockedSeen().hosts - before, 0)
})

// Last on purpose: a resolved config stays in the draft-feedback module for the rest of the process.
test('blocked banner: a turn end with no session start before it still counts, as after a module reload', async () => {
  const h = harness({ configRoot: '/reload', read: async () => 'project:\n  name: x\n' })
  const before = blockedSeen().argvs.length
  h.run('turn.complete', { reason: 'answer', answer: 'Plain.' })
  await flush()
  assert.deepEqual(blockedSeen().argvs.slice(before).map((argv) => argv.at(-1)), ['/reload/planwise/Feedback/Feedback-Drafts'])
})

test('blocked banner: a count that never returns does not hold the session start', async () => {
  const h = harness({ configRoot: '/hang', read: async () => 'project:\n  name: x\n' })
  blockedSeen().hang = true
  try {
    let started = false
    const before = blockedSeen().argvs.length
    void (h.run('session.start', { isInteractive: true }) as Promise<unknown>).then(() => (started = true))
    await flush()
    assert.equal(started, true)
    assert.ok(h.logs.some((l) => l.startsWith('backlog loop: re-entry skill')), 'the steps after the count ran')
    // The count starts once the update check settles. Here it starts and never returns.
    await h.fire(0)
    assert.equal(blockedSeen().argvs.length - before, 1, 'the hanging count must have started, or the test proves nothing')
  } finally {
    blockedSeen().hang = false
  }
})

test('blocked banner: both hooks count in the drafts dir that draft feedback resolved', async () => {
  const h = harness({ configRoot: '/proj', read: async () => 'project:\n  name: x\n' })
  const before = blockedSeen().argvs.length
  await h.run('session.start', { isInteractive: true })
  // The session-start count waits for the update check, which ends when its timer body has run.
  await h.fire(0)
  h.run('turn.complete', { reason: 'answer', answer: 'Plain.' })
  await flush()
  const argvs = blockedSeen().argvs.slice(before)
  assert.equal(argvs.length, 2)
  for (const argv of argvs) assert.deepEqual(argv.slice(2), ['/plugin/scripts/feedback_drafts.py', 'blocked-list', '--json', '--feedback-dir', '/proj/planwise/Feedback/Feedback-Drafts'])
})

// The feedback cards wait for the update check, so the update card draws first. The queued-draft
// offer shows here as one `$.fs.exists` call on the drafts dir, and the recount as one argv.
const feedbackWork = (h: ReturnType<typeof harness>, dir: string, argvsBefore: number) => ({
  offers: h.existsCalls.filter((path) => path === dir).length,
  counts: blockedSeen().argvs.length - argvsBefore,
})

test('feedback cards: an interactive session start holds the offer and the count until the update check ends', async () => {
  const dir = '/held/planwise/Feedback/Feedback-Drafts'
  const h = harness({ configRoot: '/held', read: async () => 'project:\n  name: x\n' })
  const before = blockedSeen().argvs.length
  await h.run('session.start', { isInteractive: true })
  await flush()
  assert.deepEqual(feedbackWork(h, dir, before), { offers: 0, counts: 0 }, 'nothing runs before the check ends')
  await h.fire(0)
  assert.deepEqual(feedbackWork(h, dir, before), { offers: 1, counts: 1 })
  // The cap after the check does nothing more.
  await h.fire(HOLD_MS)
  assert.deepEqual(feedbackWork(h, dir, before), { offers: 1, counts: 1 })
})

test('feedback cards: the cap releases the offer and the count, and a later check end adds nothing', async () => {
  const dir = '/capped/planwise/Feedback/Feedback-Drafts'
  const h = harness({ configRoot: '/capped', read: async () => 'project:\n  name: x\n' })
  const before = blockedSeen().argvs.length
  await h.run('session.start', { isInteractive: true })
  assert.ok(h.timers.some((t) => t.ms === HOLD_MS), 'the cap timer must exist, or firing it proves nothing')
  await h.fire(HOLD_MS)
  assert.deepEqual(feedbackWork(h, dir, before), { offers: 1, counts: 1 })
  await h.fire(0)
  assert.deepEqual(feedbackWork(h, dir, before), { offers: 1, counts: 1 })
})

test('feedback cards: a session start that is not interactive offers and counts at once', async () => {
  const dir = '/batch/planwise/Feedback/Feedback-Drafts'
  const h = harness({ configRoot: '/batch', read: async () => 'project:\n  name: x\n' })
  const before = blockedSeen().argvs.length
  await h.run('session.start', { isInteractive: false })
  await flush()
  assert.deepEqual(feedbackWork(h, dir, before), { offers: 1, counts: 1 })
  assert.equal(h.timers.some((t) => t.ms === HOLD_MS), false)
})

// The auto run. The state keys are those auto_run.py --init writes, with --boundary's current.loop_run.
const STATE = '/proj/planwise/Plans/Plan-Runs/A1.json'
const autoMarker = (phase: string, seq: number) => `PLANWISE AUTO RUN: run=A1 seq=${seq} phase=${phase} state=${STATE}`
const autoState = (phase: string, seq: number, loopRun: string | null = null): string =>
  JSON.stringify({
    schema_version: 1,
    run_id: 'A1',
    plan: 'planwise/Plans/X/X-Master-Plan.md',
    created: '2026-01-01T00:00:00',
    ended: null,
    phase,
    seq,
    caps: { max_sessions: 5, max_items: 5 },
    counters: { sessions_closed: 1, items_filed: 0, items_closed: 0 },
    current: { session: null, orchestration: null, owner_token: null, next: null, loop_run: loopRun },
    sessions: [],
    items: [],
    loop_candidates: [],
    stop: null,
    git_baseline: {},
    history: Array.from({ length: seq }, (_, i) => ({ at: '2026-01-01T00:00:00', event: 'step', detail: String(i) })),
  })
const LOOP_END = 'Last item.\nBACKLOG LOOP: run=r1 done=7 remaining=0 state=a.json'
const loopFileFor = (autoRun: string | null): string => JSON.stringify({ ...JSON.parse(runFile('plan')), ...(autoRun === null ? {} : { auto_run: autoRun }) })

/** A harness whose reads come from a map the test may change. A path not in the map is unreadable. */
const autoHarness = (files: Record<string, string>, extra: Parameters<typeof harness>[0] = {}) =>
  harness({ read: async (path) => (path in files ? files[path] : Promise.reject(new Error('ENOENT'))), ...extra })

/** Drives an auto marker in phase backlog through its boundary, so the module holds the run's state file. */
const throughBacklogPhase = async (h: Harness) => {
  await h.run('session.start', { isInteractive: true })
  h.complete('Sessions closed.\n' + autoMarker('backlog', 4))
  await h.fire()
  assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: 'backlog --loop-resume r1' }])
}

test('auto run 1: phase run compacts once and runs run --auto-resume with the run id', async () => {
  const h = autoHarness({ [STATE]: autoState('run', 3) })
  await h.run('session.start', { isInteractive: true })
  h.complete('Session closed.\n' + autoMarker('run', 3))
  await h.fire()
  assert.equal(h.calls.compact, 1)
  assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: 'run --auto-resume A1' }])
  assert.ok(JSON.stringify(h.steers[0]).includes(STATE), 'the steer text names the state file')
  assert.ok(h.logs.includes('auto run: re-entry resolved for run A1'))
})

test('auto run 2: phase backlog runs backlog --loop-resume with the loop id from the state file', async () => {
  const h = autoHarness({ [STATE]: autoState('backlog', 4, 'r1') })
  await throughBacklogPhase(h)
  assert.equal(h.calls.compact, 1)
})

test('auto run 3: phase done and phase stopped schedule nothing, compact nothing and run nothing', async () => {
  for (const phase of ['done', 'stopped']) {
    const h = autoHarness({ [STATE]: autoState(phase, 5) })
    await h.run('session.start', { isInteractive: true })
    const timersBefore = h.timers.length
    h.complete('Run ended.\n' + autoMarker(phase, 5))
    assert.equal(h.timers.length, timersBefore, phase)
    await h.fire()
    assert.equal(h.calls.compact, 0, phase)
    assert.equal(h.calls.runCommand, 0, phase)
  }
})

test('auto run 4: the same marker twice is latched, and the marker with seq plus one is not', async () => {
  const files = { [STATE]: autoState('run', 3) }
  const h = autoHarness(files)
  await h.run('session.start', { isInteractive: true })
  h.complete(autoMarker('run', 3))
  await h.fire()
  h.complete(autoMarker('run', 3))
  await h.fire()
  assert.equal(h.calls.compact, 1, 'the repeated marker is latched')
  files[STATE] = autoState('run', 4)
  h.complete(autoMarker('run', 4))
  await h.fire()
  assert.equal(h.calls.compact, 2, 'the next seq is not latched')
  assert.equal(h.calls.runCommand, 2)
})

test('auto run 5: an auto marker above a final sentence does nothing', async () => {
  const h = autoHarness({ [STATE]: autoState('run', 3) })
  await h.run('session.start', { isInteractive: true })
  h.complete(autoMarker('run', 3) + '\nThat is all.')
  await h.fire()
  assert.equal(h.calls.compact, 0)
  assert.equal(h.calls.runCommand, 0)
})

test('auto run 6: a state file that disagrees with the marker compacts nothing and logs one note', async () => {
  const h = autoHarness({ [STATE]: autoState('run', 2) })
  await h.run('session.start', { isInteractive: true })
  h.complete(autoMarker('run', 3))
  await h.fire()
  assert.equal(h.calls.compact, 0)
  assert.equal(h.calls.runCommand, 0)
  assert.equal(h.logs.filter((l) => l.startsWith('auto run: state check failed for run A1')).length, 1)
})

test('auto run 7: a loop end whose run file has no auto_run key starts no boundary', async () => {
  const files = { [STATE]: autoState('backlog', 4, 'r1'), 'a.json': loopFileFor(null) }
  const h = autoHarness(files)
  await throughBacklogPhase(h)
  const timersBefore = h.timers.length
  h.complete(LOOP_END)
  await flush()
  assert.equal(h.timers.length, timersBefore, 'no boundary is scheduled')
  await h.fire()
  assert.equal(h.calls.compact, 1, 'only the backlog-phase compaction')
  assert.equal(h.calls.runCommand, 1, 'only the backlog-phase command')
})

test('auto run 8: a loop end whose run file names the auto run compacts and re-enters the plan', async () => {
  const files = { [STATE]: autoState('backlog', 4, 'r1'), 'a.json': loopFileFor('A1') }
  const h = autoHarness(files)
  await throughBacklogPhase(h)
  h.complete(LOOP_END)
  await flush()
  await h.fire()
  assert.equal(h.calls.compact, 2)
  assert.deepEqual(h.issued[1], { command: 'planwise:planwise', args: 'run --auto-resume A1' })
})

// The first loop iteration of the backlog phase. The path is the producer's:
// {config dir}/{project.backlog_dir or Backlog}/Backlog-Runs/{loop id}.json.
const CONFIG = '/proj/planwise/config.yaml'
const LOOP_RUN = '/proj/planwise/Backlog/Backlog-Runs/r1.json'

/** Drives the backlog phase and returns the plan-dialog answer the module gave while its command ran. */
const askDuringBacklogEntry = async (files: Record<string, string>, configRoot?: string) => {
  let probe: (() => Promise<{ answer: unknown }>) | undefined
  let during: unknown
  const h: Harness = autoHarness(files, {
    configRoot,
    runCommand: async () => void (during = (await probe!()).answer),
  })
  probe = () => h.ask('ExitPlanMode')
  await throughBacklogPhase(h)
  return { h, during }
}

test('auto run 9: a backlog-phase loop run file that queues a plan item first arms the turn before the command runs', async () => {
  const { during } = await askDuringBacklogEntry({ [STATE]: autoState('backlog', 4, 'r1'), [CONFIG]: 'project:\n  name: x\n', [LOOP_RUN]: runFile('plan') }, '/proj')
  assert.deepEqual(during, { decision: EXIT_LITERAL })
})

test('auto run 10: a backlog-phase loop run file that queues a run item first leaves the turn unarmed', async () => {
  const { during } = await askDuringBacklogEntry({ [STATE]: autoState('backlog', 4, 'r1'), [CONFIG]: 'project:\n  name: x\n', [LOOP_RUN]: runFile('run') }, '/proj')
  assert.deepEqual(during, { decision: { behavior: 'deny', message: 'ExitPlanMode opens a plan dialog that no one answers in an unattended auto run. Continue without it, or stop the run and give this as the stop reason.' } })
})

test('auto run 11: a missing config arms nothing, logs one note and still runs the command', async () => {
  const { h, during } = await askDuringBacklogEntry({ [STATE]: autoState('backlog', 4, 'r1'), [LOOP_RUN]: runFile('plan') })
  assert.deepEqual(during, { decision: { behavior: 'deny', message: 'ExitPlanMode opens a plan dialog that no one answers in an unattended auto run. Continue without it, or stop the run and give this as the stop reason.' } })
  assert.equal(h.logs.filter((l) => l === 'auto run: no planwise config found; the first loop iteration is not armed').length, 1)
})

// The guards of an auto-run turn. The auto-turn flag is set just before the re-entry command runs.
const RESUME_TAIL = `; resume with /planwise run --auto-resume A1 (state file ${STATE})`

/** Drives a run-phase auto marker through its boundary, so the re-entered turn is an auto-run turn. */
const intoRunPhase = async (extra: Parameters<typeof harness>[0] = {}) => {
  const h = autoHarness({ [STATE]: autoState('run', 3) }, extra)
  await h.run('session.start', { isInteractive: true })
  h.complete('Session closed.\n' + autoMarker('run', 3))
  await h.fire()
  assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: 'run --auto-resume A1' }])
  return h
}

/** Runs the question hook with a fake next, and returns its answer and how often next ran. */
const askQuestion = async (h: Harness, extra: Record<string, unknown> = {}) => {
  let nexts = 0
  const answer = await h.run('tool.call', { tool: 'AskUserQuestion', ...extra }, () => (nexts++, 'NEXT'))
  return { answer, nexts }
}

test('auto guard 1: with no auto run the question hook and the permission hook call next', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  assert.deepEqual(await askQuestion(h), { answer: 'NEXT', nexts: 1 })
  for (const tool of ['Bash', 'ExitPlanMode']) {
    const { answer, nexts } = await h.ask(tool)
    assert.equal(answer, 'NEXT', tool)
    assert.equal(nexts.length, 1, tool)
  }
})

test('auto guard 2: in an auto-run turn the question hook denies and calls no next', async () => {
  const h = await intoRunPhase()
  const { answer, nexts } = await askQuestion(h)
  assert.equal(nexts, 0)
  const deny = (answer as { deny?: unknown }).deny
  assert.ok(typeof deny === 'string' && deny.includes('AskUserQuestion'), 'the answer is a deny that names the tool')
  assert.ok(h.logs.includes('auto run: refused AskUserQuestion in an unattended turn of run A1'))
  // A subagent's question in the same turn is not refused.
  assert.deepEqual(await askQuestion(h, { agentId: 'a1' }), { answer: 'NEXT', nexts: 1 })
})

test('auto guard 3: a turn of the run that ends on error logs the resume line, and the flag clears', async () => {
  const h = await intoRunPhase()
  await h.run('turn.complete', { reason: 'error' })
  assert.equal(h.logs.filter((l) => l === 'auto run: the turn ended on error' + RESUME_TAIL).length, 1)
  assert.deepEqual(await askQuestion(h), { answer: 'NEXT', nexts: 1 })
})

test('auto guard 4: a turn of the run that ends with no marker logs the resume line', async () => {
  const h = await intoRunPhase()
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === 'auto run: the turn ended with no marker' + RESUME_TAIL).length, 1)
  h.complete('A typed turn after it.')
  assert.equal(h.logs.filter((l) => l.startsWith('auto run: the turn ended')).length, 1, 'only the auto-run turn logs it')
})

// A main-loop turn of the run can end while a background agent it started still works. Its notification
// wakes the main loop later, so that turn end is not a stop.
// The waiting line still names the resume command, for an agent that is killed or a woken turn that ends silently.
const WAITING_ONE = 'auto run: the turn ended with no marker while 1 background agent still runs; the run goes on when it reports. If it does not, resume with /planwise run --auto-resume A1 (state file ' + STATE + ')'
// A finished agent has not reported yet, so the line words it as finished and not as still running.
const WAITING_PENDING_ONE = 'auto run: the turn ended with no marker while 1 background agent has finished and has not reported yet; the run goes on when it reports. If it does not, resume with /planwise run --auto-resume A1 (state file ' + STATE + ')'
const WAITING_MIXED = 'auto run: the turn ended with no marker while 1 background agent still runs and 1 background agent has finished and has not reported yet; the run goes on when they report. If they do not, resume with /planwise run --auto-resume A1 (state file ' + STATE + ')'
const NO_MARKER_RESUME = 'auto run: the turn ended with no marker' + RESUME_TAIL

test('auto guard 4f: the waiting line of a no-marker turn end with a live agent names the resume command', async () => {
  const h = await intoRunPhase()
  h.run('turn.start', { agentId: 'a1', text: 'runner task' })
  h.complete('Dispatched the runner.')
  const waiting = h.logs.filter((l) => l.includes('background agent'))
  assert.equal(waiting.length, 1)
  assert.ok(waiting[0].includes('--auto-resume A1'), waiting[0])
})

test('auto guard 4b: a turn of the run that ends with no marker while its subagent runs logs the waiting line, not the resume line', async () => {
  const h = await intoRunPhase()
  h.run('turn.start', { agentId: 'a1', text: 'runner task' })
  h.complete('Dispatched the runner.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 0, 'no resume line while the agent runs')
  assert.equal(h.logs.filter((l) => l === WAITING_ONE).length, 1)
})

test('auto guard 4c: with no live subagent the no-marker turn end logs the resume line and no waiting line', async () => {
  const h = await intoRunPhase()
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 1)
  assert.equal(h.logs.filter((l) => l.includes('background agent')).length, 0)
})

// A finished agent's notification has not woken the main loop yet, so it still counts until the next main-loop turn starts.
test('auto guard 4d: a subagent that completed inside the turn still holds back the resume line until the main loop wakes', async () => {
  const h = await intoRunPhase()
  h.run('turn.start', { agentId: 'a1', text: 'runner task' })
  h.run('turn.complete', { agentId: 'a1', reason: 'answer', answer: 'done' })
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 0, 'no resume line before the wake')
  assert.equal(h.logs.filter((l) => l === WAITING_ONE).length, 0, 'a finished agent is not worded as still running')
  assert.equal(h.logs.filter((l) => l === WAITING_PENDING_ONE).length, 1)
})

test('auto guard 4k: a run marker\'s boundary clears a left-over agent, so the re-entered auto turn logs the resume line', async () => {
  const h = autoHarness({ [STATE]: autoState('run', 3) })
  await h.run('session.start', { isInteractive: true })
  h.run('turn.start', { agentId: 'a1', text: 'an agent that never completes' })
  // A second agent finished and never woke the main loop, so it sits in the pending set.
  h.run('turn.start', { agentId: 'a2', text: 'an agent that finished' })
  h.run('turn.complete', { agentId: 'a2', reason: 'answer', answer: 'done' })
  h.complete('Session closed.\n' + autoMarker('run', 3))
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 1)
  assert.equal(h.logs.filter((l) => l.includes('background agent')).length, 0)
})

test('auto guard 4m: a live and a finished agent are worded apart', async () => {
  const h = await intoRunPhase()
  h.run('turn.start', { agentId: 'a1', text: 'runner task' })
  h.run('turn.start', { agentId: 'a2', text: 'second runner task' })
  h.run('turn.complete', { agentId: 'a2', reason: 'answer', answer: 'done' })
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 0)
  assert.equal(h.logs.filter((l) => l === WAITING_MIXED).length, 1)
  // The plural wording: two live agents and two finished agents.
  const p = await intoRunPhase()
  for (const id of ['b1', 'b2', 'b3', 'b4']) p.run('turn.start', { agentId: id, text: 'runner task ' + id })
  for (const id of ['b3', 'b4']) p.run('turn.complete', { agentId: id, reason: 'answer', answer: 'done' })
  p.complete('I stopped here.')
  const WAITING_MANY = 'auto run: the turn ended with no marker while 2 background agents still run and 2 background agents have finished and have not reported yet; the run goes on when they report. If they do not, resume with /planwise run --auto-resume A1 (state file ' + STATE + ')'
  assert.equal(p.logs.filter((l) => l === WAITING_MANY).length, 1)
})

test('auto guard 4g: a main-loop turn start after the agent completed clears it, so the resume line is logged', async () => {
  const h = await intoRunPhase()
  h.run('turn.start', { agentId: 'a1', text: 'runner task' })
  h.run('turn.complete', { agentId: 'a1', reason: 'answer', answer: 'done' })
  h.run('turn.start', { text: 'the wake' })
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 1)
  assert.equal(h.logs.filter((l) => l.includes('background agent')).length, 0)
})

test('auto guard 4i: an ended marker clears a left-over agent, so a later auto turn logs the resume line', async () => {
  const h = autoHarness({ [STATE]: autoState('run', 3) })
  await h.run('session.start', { isInteractive: true })
  h.run('turn.start', { agentId: 'a1', text: 'an agent that never completes' })
  h.complete('Run stopped.\n' + autoMarker('stopped', 5))
  h.complete('Session closed.\n' + autoMarker('run', 3))
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 1)
  assert.equal(h.logs.filter((l) => l.includes('background agent')).length, 0)
})

test('auto guard 4j: a second turn of the same agent after its first turn end counts it once', async () => {
  const h = await intoRunPhase()
  h.run('turn.start', { agentId: 'a1', text: 'runner task' })
  h.run('turn.complete', { agentId: 'a1', reason: 'answer', answer: 'first turn' })
  h.run('turn.start', { agentId: 'a1', text: 'second turn' })
  h.complete('Dispatched the runner.')
  assert.equal(h.logs.filter((l) => l === WAITING_ONE).length, 1)
})

test('auto guard 4h: a session end clears the finished agents whose notification was pending', async () => {
  const h = autoHarness({ [STATE]: autoState('run', 3) })
  await h.run('session.start', { isInteractive: true })
  h.run('turn.start', { agentId: 'a1', text: 'an agent of the old session' })
  h.run('turn.complete', { agentId: 'a1', reason: 'answer', answer: 'done' })
  h.run('classic.SessionEnd', {})
  await h.run('session.start', { isInteractive: true })
  h.complete('Session closed.\n' + autoMarker('run', 3))
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 1)
  assert.equal(h.logs.filter((l) => l.includes('background agent')).length, 0)
})

test('auto guard 4e: a session end clears the live subagents', async () => {
  const h = autoHarness({ [STATE]: autoState('run', 3) })
  await h.run('session.start', { isInteractive: true })
  h.run('turn.start', { agentId: 'a1', text: 'an agent of the old session' })
  h.run('classic.SessionEnd', {})
  await h.run('session.start', { isInteractive: true })
  h.complete('Session closed.\n' + autoMarker('run', 3))
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  h.complete('I stopped here.')
  assert.equal(h.logs.filter((l) => l === NO_MARKER_RESUME).length, 1)
  assert.equal(h.logs.filter((l) => l.includes('background agent')).length, 0)
})

test('auto guard 5: an armed run-phase turn answers ExitPlanMode with the auto-run context', async () => {
  let probe: (() => Promise<{ answer: unknown }>) | undefined
  let during: unknown
  const h: Harness = autoHarness({ [STATE]: autoState('run', 3) }, { runCommand: async () => void (during = (await probe!()).answer) })
  probe = () => h.ask('ExitPlanMode')
  await h.run('session.start', { isInteractive: true })
  h.complete('Session closed.\n' + autoMarker('run', 3))
  await h.fire()
  assert.deepEqual(during, { decision: EXIT_LITERAL })
  assert.ok(h.logs.some((l) => l.startsWith('plan exit: answered ExitPlanMode (context=auto-run, unattended')))
})

test('auto guard 6: a loop re-entry whose run file names the auto run is an auto-run turn', async () => {
  const h = autoHarness({ 'a.json': loopFileFor('A1') })
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  const { nexts } = await askQuestion(h)
  assert.equal(nexts, 0, 'the question is refused')
  h.complete('No marker.')
  assert.ok(h.logs.includes('auto run: the turn ended with no marker; resume with /planwise run --auto-resume A1'), 'no state file is held')
})

test('auto guard 7: with no auto run a non-plan permission request calls next', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  const { answer, nexts } = await h.ask('Bash')
  assert.equal(answer, 'NEXT')
  assert.equal(nexts.length, 1)
})

test('auto guard 8: in an auto-run turn a non-plan permission request is denied with the message', async () => {
  const h = await intoRunPhase()
  const { answer, nexts } = await h.ask('Bash')
  assert.equal(nexts.length, 0)
  const decision = (answer as { decision?: { behavior?: unknown; message?: unknown } }).decision
  assert.equal(decision?.behavior, 'deny')
  assert.ok(typeof decision?.message === 'string' && decision.message.startsWith('Bash needs a permission prompt'))
  assert.ok(h.logs.includes('auto run: denied the permission prompt for Bash in an unattended turn of run A1'))
  // A subagent's request in the same turn is denied too: no one answers it either.
  assert.deepEqual((await h.ask('Bash', { agent_id: 'a1' })).answer, { decision: { behavior: 'deny', message: 'Bash needs a permission prompt, and an unattended auto run asks no one. Add an allow rule for Bash to run it without a prompt, or stop the run and give this as the stop reason.' } })
})

test('auto guard 9: an auto-run turn that ends on an answer in a non-interactive session logs the interactive-session line', async () => {
  const h = await intoRunPhase()
  await h.run('session.start', { isInteractive: false })
  h.complete('Session closed.\n' + autoMarker('run', 4))
  await h.fire()
  assert.equal(h.logs.filter((l) => l === 'auto run: an auto run needs an interactive session' + RESUME_TAIL).length, 1)
  assert.equal(h.logs.filter((l) => l.includes('ended on answer')).length, 0)
  assert.equal(h.calls.compact, 1, 'the marker starts no boundary')
})

test('auto guard 10: a state file whose target changes during compaction runs nothing, releases the latch and logs the resume line', async () => {
  const files: Record<string, string> = { [STATE]: autoState('backlog', 4, 'r1') }
  const h = autoHarness(files, { compact: async () => ((files[STATE] = autoState('backlog', 4, 'r2')), {}) })
  await h.run('session.start', { isInteractive: true })
  h.complete('Sessions closed.\n' + autoMarker('backlog', 4))
  await h.fire()
  assert.equal(h.calls.compact, 1)
  assert.equal(h.calls.runCommand, 0, 'no command the steer text does not name')
  assert.equal(h.logs.filter((l) => l.startsWith('auto run: the state file changed during compaction for run A1 at seq 4') && l.endsWith(RESUME_TAIL)).length, 1)
  // The latch is released: the same marker starts a new boundary, which now agrees with itself.
  h.complete('Sessions closed.\n' + autoMarker('backlog', 4))
  await h.fire()
  assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: 'backlog --loop-resume r2' }])
})

/** Asserts a permission answer is a deny whose message names the tool, and that next never ran. */
const assertDenied = (got: { answer: unknown; nexts: unknown[] }, tool: string) => {
  assert.equal(got.nexts.length, 0, tool)
  const decision = (got.answer as { decision?: { behavior?: unknown; message?: unknown } }).decision
  assert.equal(decision?.behavior, 'deny', tool)
  assert.ok(typeof decision?.message === 'string' && decision.message.startsWith(tool + ' '), tool)
}

test('auto guard 11: in an auto-run turn with no plan context, both plan tools are denied', async () => {
  // A loop re-entry whose run file names the auto run and queues a run item: an unarmed auto-run turn.
  const h = autoHarness({ 'a.json': JSON.stringify({ ...JSON.parse(runFile('run')), auto_run: 'A1' }) })
  await h.run('session.start', { isInteractive: true })
  h.complete(FINAL)
  await h.fire()
  assert.equal(h.calls.runCommand, 1)
  for (const tool of ['ExitPlanMode', 'EnterPlanMode']) {
    assertDenied(await h.ask(tool), tool)
    assert.ok(h.logs.includes(`auto run: denied the permission prompt for ${tool} in an unattended turn of run A1`), tool)
  }
})

test('auto guard 12: in an armed run-phase turn the main ExitPlanMode is answered and a subagent\'s is denied', async () => {
  let probe: (() => Promise<unknown>) | undefined
  const during: { main?: unknown; sub?: { answer: unknown; nexts: unknown[] } } = {}
  const h: Harness = autoHarness({ [STATE]: autoState('run', 3) }, { runCommand: async () => void (await probe!()) })
  probe = async () => {
    during.main = (await h.ask('ExitPlanMode')).answer
    during.sub = await h.ask('ExitPlanMode', { agent_id: 'a1' })
  }
  await h.run('session.start', { isInteractive: true })
  h.complete('Session closed.\n' + autoMarker('run', 3))
  await h.fire()
  assert.deepEqual(during.main, { decision: EXIT_LITERAL })
  assertDenied(during.sub!, 'ExitPlanMode')
})

test('auto guard 13: with no auto run, a plan tool and a subagent\'s plan tool still call next', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  for (const tool of ['ExitPlanMode', 'EnterPlanMode']) {
    for (const extra of [{}, { agent_id: 'a1' }]) {
      const { answer, nexts } = await h.ask(tool, extra)
      assert.equal(answer, 'NEXT', tool)
      assert.equal(nexts.length, 1, tool)
    }
  }
})

test('auto guard 14: a subagent\'s non-plan prompt is denied in an auto-run turn and calls next outside one', async () => {
  const outside = harness()
  await outside.run('session.start', { isInteractive: true })
  const left = await outside.ask('Bash', { agent_id: 'a1' })
  assert.equal(left.answer, 'NEXT')
  assert.equal(left.nexts.length, 1)
  const h = await intoRunPhase()
  assertDenied(await h.ask('Bash', { agent_id: 'a1' }), 'Bash')
})
