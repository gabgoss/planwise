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
const { register, CHAIN_SETTLE_MS } = await import(target)
// Loaded after the loader hook is in place, as register.ts is.
const { HOLD_MS } = await import(new URL('../../plugins/planwise/hooks/update-check.ts', import.meta.url).href)

const MARKER = 'BACKLOG LOOP: run=r1 done=5 remaining=2 state=a.json'
const MARKER_B = 'BACKLOG LOOP: run=r1 done=6 remaining=1 state=a.json'
const COMMANDS = [{ name: 'planwise:planwise', source: 'skill', plugin: 'planwise' }]

// The keys are the run dict of backlog_loop.py --init and its queue_meta entries, copied verbatim.
const runFile = (disposition: string, planExit?: boolean): string =>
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
    // Left out when undefined, as in a run file written before the key.
    plan_exit: planExit,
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

/** The id that the fake `$.session.id()` returns. */
const OWN_SESSION = 'ea56bc2c-25a8-41c2-9c38-bb33b8c8ef4b'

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
    /** The `$.session.usage()` script. Absent, the read throws, as on a build without the call. */
    usage?: () => Promise<unknown>
    /** The `$.env.get` script. Absent, every variable reads '1'. */
    env?: (name: string) => Promise<string | undefined>
    /** The prompts the session already holds. */
    turns?: number
    /** The file names of each folder that `$.fs.list` knows. */
    dirs?: Record<string, string[]>
    /** Paths that exist beside the config. */
    paths?: string[]
    /** The session root, when it is not the config root. */
    root?: string
  } = {},
) => {
  const hooks = new Map<string, { run: (...a: unknown[]) => unknown; catcher?: (...a: unknown[]) => unknown }>()
  // A hook matched on one tool, by event and tool name. A run whose event names that tool reaches it.
  const byTool = new Map<string, { run: (...a: unknown[]) => unknown; catcher?: (...a: unknown[]) => unknown }>()
  const registrations: { name: string; matcher: unknown }[] = []
  // `on(name, hook)` or `on(name, matcher, hook)`. The loop module registers last, so its hook wins the map.
  const on = (name: string, a: unknown, b?: unknown) => {
    const matched = typeof a !== 'function'
    const run = (matched ? b : a) as (...x: unknown[]) => unknown
    registrations.push({ name, matcher: matched ? a : undefined })
    const rec: { run: (...a: unknown[]) => unknown; catcher?: (...a: unknown[]) => unknown } = { run }
    hooks.set(name, rec)
    const tool = matched ? (a as { tool?: unknown }).tool : undefined
    if (typeof tool === 'string') byTool.set(`${name} ${tool}`, rec)
    return { catch: (c: (...a: unknown[]) => unknown) => void (rec.catcher = c) }
  }
  const logs: string[] = []
  const channels: string[] = []
  // Every question a build_plan call put to the person.
  const questions: string[] = []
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
    session: {
      compact: (o?: unknown) => (calls.compact++, steers.push(o), (opts.compact ?? (async () => ({})))()),
      root: async () => opts.root ?? opts.configRoot ?? Promise.reject(new Error('no root')),
      turns: async () => opts.turns ?? 0,
      id: async () => OWN_SESSION,
      usage: () => (opts.usage ?? (async () => Promise.reject(new Error('no usage'))))(),
    },
    command: { run: (o?: unknown) => (calls.runCommand++, issued.push(o), (opts.runCommand ?? (async () => ({})))()), list: opts.list ?? (async () => opts.commands ?? COMMANDS) },
    fs: {
      read: (path: string) => (reads.push(path), (opts.read ?? (async () => runFile('plan')))(path)),
      exists: async (path: string) => (existsCalls.push(path), path === opts.configRoot + '/planwise/config.yaml' || (opts.paths ?? []).includes(path)),
      list: async (path: string) => (opts.dirs?.[path] ?? []).map((name) => ({ name, kind: 'file' })),
    },
    ui: {
      log: (text: string, o?: { to?: string }) => void (logs.push(text), channels.push(o?.to ?? 'transcript')),
      // The person answers Deny, so an asked build_plan call writes and runs nothing.
      ask: async (question: string) => (questions.push(question), 'Deny'),
    },
    tool: { check: async () => ({ decision: 'ask' }) },
    env: { get: opts.env ?? (async () => '1') },
  }
  register(on, {})
  const run = (name: string, e: Record<string, unknown>, next: (e: unknown) => unknown = (x) => x) =>
    (byTool.get(`${name} ${String(e.tool)}`) ?? hooks.get(name)!).run($, e, next)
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
  return { run, caught, complete, fire, ask, logs, channels, questions, calls, reads, existsCalls, timers, registrations, issued, steers }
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

test('plan exit 18b: a plan_exit run arms the re-entry whatever the next item is', async () => {
  const h = harness({ read: async () => runFile('run', true) })
  await armedByBoundary(h)
  await assertAnswered(h, 'EnterPlanMode')
  assert.ok(h.logs.includes('plan exit: answered EnterPlanMode (context=loop)'))
  await assertUnarmedReentry(harness({ read: async () => runFile('run', false) }))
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

test('auto run 10b: a backlog-phase loop run file with plan_exit arms the turn whatever it queues first', async () => {
  const { during } = await askDuringBacklogEntry({ [STATE]: autoState('backlog', 4, 'r1'), [CONFIG]: 'project:\n  name: x\n', [LOOP_RUN]: runFile('run', true) }, '/proj')
  assert.deepEqual(during, { decision: EXIT_LITERAL })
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

/** Every refusal of a question names the rule that settles or parks it, and the key that decides. */
const assertSettleOrPark = (deny: unknown, label: string) => {
  for (const part of ['Real User Gates', 'references/auto-mode-policy.md', 'context.auto_run_decisions'])
    assert.ok(String(deny).includes(part), `${label}: the deny names ${part}`)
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
  assertSettleOrPark(deny, 'auto run turn')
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
  assert.deepEqual((await h.ask('Bash', { agent_id: 'a1' })).answer, { decision: { behavior: 'deny', message: 'Bash needs a permission prompt, and an unattended auto run asks no one. Never grant the permission yourself, and go on with the work that does not need this call. In a subagent, return the refused call to the turn that started you. In the main turn, park it with the class permission when it stops a task, as the heading "Real User Gates" of references/auto-mode-policy.md says. Else record it as a candidate. Where context.auto_run_decisions reads stop, record the candidate in both cases. A call that the run itself needs, such as the push or a run script, is no candidate: stop the run, as the heading "Stop" of handlers/run-Part-2-AutoRun.md says. In a backlog loop, park nothing: record the call with auto_run.py --loop-candidate. When a state script itself is refused, do not try it again: name the call in your final message and end the turn.' } })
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

// The plan chain. The state keys are those plan_chain.py --init writes, as plan-chain-decide.test.ts copies them.
const CHAIN_STATE = '/proj/planwise/Plans/Plan-Chains/C1.json'
const chainMarker = (stage: string, seq: number, state = CHAIN_STATE) => `PLANWISE PLAN CHAIN: run=C1 seq=${seq} stage=${stage} state=${state}`
const chainState = (stage: string, seq: number, mode = 'unattended', gate: unknown = { kind: 'tokens', limit: 400000 }): string =>
  JSON.stringify({
    schema_version: 1, run_id: 'C1', created: '2026-12-12T13:11:05-06:00', seq, stage, mode, chain: { run: false, review: true },
    input: 'prompt', plan: null, design: null, gate, sprints: {}, review: null, handoff: null, stop: null,
    history: Array.from({ length: seq }, () => ({ at: '2026-12-12T13:11:05-06:00', event: 'step', detail: 'x' })),
  })
/** A usage result in the shape the live read gave: `context.tokens`, `window` and `percent`. */
const usageOf = (tokens: number) => async () => ({ context: { tokens, window: 1000000, percent: 11 } })
const CHAIN_RESUME = `resume with /planwise plan --auto-resume C1 (state file ${CHAIN_STATE})`

/** Drives one chain marker through its boundary. The state file agrees with the marker unless `files` says otherwise. */
const intoChain = async (stage: string, seq: number, o: { mode?: string; gate?: unknown; usage?: () => Promise<unknown>; files?: Record<string, string>; state?: string } = {}) => {
  const files = o.files ?? { [o.state ?? CHAIN_STATE]: chainState(stage, seq, o.mode, o.gate) }
  const h = autoHarness(files, o.usage === undefined ? {} : { usage: o.usage })
  await h.run('session.start', { isInteractive: true })
  h.complete('Stage done.\n' + chainMarker(stage, seq, o.state))
  await h.fire()
  return { h, files }
}

test('chain 1: stage author with a tokens gate below the limit re-enters plan --auto-resume with no compaction', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(113174) })
  assert.equal(h.calls.compact, 0)
  assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: 'plan --auto-resume C1' }])
  assert.ok(h.logs.includes('plan chain: compaction skipped (113174 tokens below the limit 400000); re-entering run C1'))
  assert.ok(h.logs.includes('plan chain: re-entry resolved for run C1'))
})

test('chain 2: at the limit, and with the gate of kind always, the boundary compacts once', async () => {
  for (const [name, o] of [
    ['at the limit', { usage: usageOf(400000) }],
    ['kind always', { gate: { kind: 'always', limit: null }, usage: usageOf(10) }],
  ] as const) {
    const { h } = await intoChain('author', 2, o)
    assert.equal(h.calls.compact, 1, name)
    assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: 'plan --auto-resume C1' }], name)
    assert.ok(h.logs.includes('plan chain: compacted; re-entering run C1'), name)
  }
})

test('chain 3: a usage read with no context.tokens, or one that throws, reads null and a tokens gate compacts once', async () => {
  for (const [name, usage] of [
    ['no context', async () => ({ tokens: 10 })],
    ['context without tokens', async () => ({ context: { window: 1000000 } })],
    ['tokens not a number', async () => ({ context: { tokens: '10' } })],
    ['throws', async () => Promise.reject(new Error('usage is not available'))],
  ] as const) {
    const { h } = await intoChain('author', 2, { usage })
    assert.equal(h.calls.compact, 1, name)
    assert.equal(h.calls.runCommand, 1, name)
  }
})

test('chain 4: stage review re-enters review --chain with the marker state path, and with the id for a path with a space', async () => {
  const { h } = await intoChain('review', 5, { gate: { kind: 'always', limit: null } })
  assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: `review --chain ${CHAIN_STATE}` }])
  const spaced = '/home/my plans/C1.json'
  const { h: s } = await intoChain('review', 5, { gate: { kind: 'always', limit: null }, state: spaced })
  assert.deepEqual(s.issued, [{ command: 'planwise:planwise', args: 'review --chain C1' }])
})

test('chain 5: stages done and stopped start nothing', async () => {
  for (const stage of ['done', 'stopped']) {
    const { h } = await intoChain(stage, 6, { gate: null })
    assert.equal(h.calls.compact, 0, stage)
    assert.equal(h.calls.runCommand, 0, stage)
  }
})

test('chain 6: the same marker twice is latched, and the marker with seq plus one is not', async () => {
  const { h, files } = await intoChain('author', 2, { usage: usageOf(10) })
  h.complete(chainMarker('author', 2))
  await h.fire()
  assert.equal(h.calls.runCommand, 1, 'the repeated marker is latched')
  files[CHAIN_STATE] = chainState('author', 3)
  h.complete(chainMarker('author', 3))
  await h.fire()
  assert.equal(h.calls.runCommand, 2, 'the next seq is not latched')
})

test('chain 7: a state file that disagrees with the marker re-enters nothing and logs the chain resume line', async () => {
  const { h } = await intoChain('author', 3, { files: { [CHAIN_STATE]: chainState('author', 2) } })
  assert.equal(h.calls.compact, 0)
  assert.equal(h.calls.runCommand, 0)
  assert.deepEqual(h.logs.filter((l) => l.startsWith('plan chain:')), [`plan chain: state check failed for run C1 at seq 3; nothing re-entered; ${CHAIN_RESUME}`])
})

test('chain 8: stage design arms the re-entered turn, and ExitPlanMode is answered in it', async () => {
  const { h } = await intoChain('design', 1, { mode: 'attended', usage: usageOf(10) })
  h.run('turn.start', {})
  const { answer, nexts } = await h.ask('ExitPlanMode')
  assert.equal((answer as { decision?: { behavior?: string } }).decision?.behavior, 'allow')
  assert.equal(nexts.length, 0)
  assert.ok(h.logs.includes('plan exit: answered ExitPlanMode (context=plan-session, mode=previous)'))
})

test('chain 9: an unattended chain keeps its flag across a turn end with no marker, and the next turn denies both prompts', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  h.complete('The workflow runs in the background.')
  h.run('turn.start', {})
  const question = await askQuestion(h)
  assert.equal(question.nexts, 0)
  assert.ok(String((question.answer as { deny?: unknown }).deny).includes('unattended plan chain'))
  assertSettleOrPark((question.answer as { deny?: unknown }).deny, 'chain turn')
  const prompt = await h.ask('Bash')
  assert.deepEqual(prompt.answer, { decision: { behavior: 'deny', message: 'Bash needs a permission prompt, and an unattended plan chain asks no one. Never grant the permission yourself. In a subagent, return the refused call to the turn that started you. In the main turn, take the other route that the handler names for this call. The heading "Stops" of handlers/plan-chaining.md names the route of a call that the current stage itself needs. With no such route, park the call with the class permission when a task of the plan needs it, as the heading "Real User Gates" of references/auto-mode-policy.md says, and go on. Where context.auto_run_decisions reads stop and the handler names no such route, stop the chain and give this as the stop reason in place of parking it. With either value, go on without a call that nothing needs. When a state script itself is refused, do not try it again: name the call in your final message and end the turn.' } })
  assert.ok(h.logs.includes('plan chain: refused AskUserQuestion in an unattended turn of chain C1'))
  assert.ok(h.logs.includes('plan chain: denied the permission prompt for Bash in an unattended turn of chain C1'))
})

test('chain 10: in an attended chain, and with no chain marker, both hooks call next', async () => {
  const { h } = await intoChain('author', 2, { mode: 'attended', usage: usageOf(10) })
  const none = autoHarness({})
  await none.run('session.start', { isInteractive: true })
  none.complete('Plain answer.')
  for (const s of [h, none]) {
    assert.deepEqual(await askQuestion(s), { answer: 'NEXT', nexts: 1 })
    const { answer, nexts } = await s.ask('Bash')
    assert.equal(answer, 'NEXT')
    assert.equal(nexts.length, 1)
  }
})

test('chain 11: a chain turn that ends on error logs the chain resume line', async () => {
  const { h } = await intoChain('author', 2, { mode: 'attended', usage: usageOf(10) })
  h.run('turn.start', {})
  h.run('turn.complete', { reason: 'error', answer: '' })
  assert.ok(h.logs.includes(`plan chain: the turn ended on error; ${CHAIN_RESUME}`))
})

test('chain 12: an auto-run marker after a chain clears the chain flag and takes the auto-run path', async () => {
  const { h, files } = await intoChain('author', 2, { usage: usageOf(10) })
  files[STATE] = autoState('run', 3)
  h.run('turn.start', {})
  h.complete('Plan built.\n' + autoMarker('run', 3))
  await h.fire()
  assert.deepEqual(h.issued.at(-1), { command: 'planwise:planwise', args: 'run --auto-resume A1' })
  h.run('turn.start', {})
  h.complete('Session closed with no marker.')
  assert.deepEqual(await askQuestion(h), { answer: 'NEXT', nexts: 1 })
})

test('chain 13: a quoted auto-run marker above a final chain marker takes the chain path only', async () => {
  const files = { [CHAIN_STATE]: chainState('author', 2), [STATE]: autoState('run', 3) }
  const h = autoHarness(files, { usage: usageOf(10) })
  await h.run('session.start', { isInteractive: true })
  h.complete(`The run will print:\n${autoMarker('run', 3)}\nNow:\n${chainMarker('author', 2)}`)
  await h.fire()
  assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: 'plan --auto-resume C1' }])
})

test('chain 14: an unattended chain turn that ends on error, or in a session that is not interactive, clears the flag', async () => {
  for (const end of ['error', 'not interactive']) {
    const { h } = await intoChain('author', 2, { usage: usageOf(10) })
    if (end !== 'error') await h.run('session.start', { isInteractive: false })
    h.run('turn.start', {})
    h.run('turn.complete', end === 'error' ? { reason: 'error', answer: '' } : { reason: 'answer', answer: 'Done.' })
    h.run('turn.start', {})
    assert.deepEqual(await askQuestion(h), { answer: 'NEXT', nexts: 1 }, end)
    assert.equal((await h.ask('Bash')).answer, 'NEXT', end)
  }
})

test('chain 15: a chain boundary that fails its state check clears the unattended flag of its own run', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  h.complete('Stage done.\n' + chainMarker('author', 3))
  await h.fire()
  assert.equal(h.calls.runCommand, 1, 'the state file still reads seq 2')
  h.run('turn.start', {})
  assert.deepEqual(await askQuestion(h), { answer: 'NEXT', nexts: 1 })
  assert.equal((await h.ask('Bash')).answer, 'NEXT')
})

test('chain 16: a turn that starts during the reads of a skipped compaction defers the re-entry until it ends', async () => {
  let typed = false
  const files = { [CHAIN_STATE]: chainState('author', 2) }
  const h: Harness = autoHarness(files, {
    usage: async () => {
      if (!typed) (typed = true), h.run('turn.start', {})
      return { context: { tokens: 10 } }
    },
  })
  await h.run('session.start', { isInteractive: true })
  h.complete('Stage done.\n' + chainMarker('author', 2))
  await h.fire()
  assert.equal(h.calls.runCommand, 0, 'no re-entry while the typed turn runs')
  h.complete('Typed reply.')
  await h.fire()
  assert.deepEqual(h.issued, [{ command: 'planwise:planwise', args: 'plan --auto-resume C1' }])
})

test('chain 17: a mode or a gate that changes during compaction re-enters nothing and logs the chain resume line', async () => {
  const always = { kind: 'always', limit: null }
  for (const after of [chainState('author', 2, 'unattended', always), chainState('author', 2, 'attended', { kind: 'tokens', limit: 1 })]) {
    const files = { [CHAIN_STATE]: chainState('author', 2, 'attended', always) }
    const h = autoHarness(files, { compact: async () => ((files[CHAIN_STATE] = after), {}) })
    await h.run('session.start', { isInteractive: true })
    h.complete('Stage done.\n' + chainMarker('author', 2))
    await h.fire()
    assert.equal(h.calls.compact, 1)
    assert.equal(h.calls.runCommand, 0)
    assert.ok(h.logs.includes(`plan chain: the state file changed during compaction for run C1 at seq 2; nothing re-entered; ${CHAIN_RESUME}`))
  }
})

test('chain 18: a chain turn that ends with no marker logs the chain resume line, unless an agent still runs', async () => {
  const line = `plan chain: the turn ended with no marker; ${CHAIN_RESUME}`
  const { h } = await intoChain('author', 2, { mode: 'attended', usage: usageOf(10) })
  h.run('turn.start', {})
  h.complete('Summary, and no marker.')
  await flush()
  assert.ok(h.logs.includes(line))
  const { h: w } = await intoChain('author', 2, { usage: usageOf(10) })
  w.run('turn.start', {})
  w.run('turn.start', { agentId: 'w1' })
  w.complete('The workflow runs in the background.')
  await flush()
  assert.ok(!w.logs.includes(line))
})

test('chain 20: an unattended chain turn that ends on a loop marker clears the flag', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  h.complete('Item done.\n' + MARKER)
  h.run('turn.start', {})
  assert.deepEqual(await askQuestion(h), { answer: 'NEXT', nexts: 1 })
  assert.equal((await h.ask('Bash')).answer, 'NEXT')
})

/** Asserts that the unattended chain flag holds: the question and the permission prompt are both refused. */
const assertChainDenies = async (h: Harness, label: string) => {
  const question = await askQuestion(h)
  assert.equal(question.nexts, 0, label)
  assert.ok(String((question.answer as { deny?: unknown }).deny).includes('unattended plan chain'), label)
  assert.equal(((await h.ask('Bash')).answer as { decision?: { behavior?: string } }).decision?.behavior, 'deny', label)
}

// The shapes below are copied from one logged engine run (CLI 2.1.346, `claude --bg`). At every main-loop turn end
// the engine fires `classic.Stop` with `agent_id` in its keys but no value (undefined), a `background_tasks` list of the
// running shell, monitor, subagent and workflow tasks, and `session_crons`, about 10 to 20 ms before `turn.complete`. An ended task leaves
// the list before its notice arrives. A completion notice is a `prompt.submit` with origin kind `task-notification`.
// A module re-entry through `$.command.run` raises one with origin kind `plugin` and a `command` key. A typed
// prompt, and the launch prompt of `claude --bg`, read `composer`. Only the fields the module reads are kept.
const SHELL_TASK = { id: 'bfv4opiyu', type: 'shell', status: 'running', description: 'sleep 8', command: 'sleep 8' }
const MONITOR_TASK = { id: 'b17kuq96v', type: 'monitor', status: 'running', description: 'ticks.py output', command: 'python -B ticks.py' }
// The logged description is shortened here. The entry is from the list a subagent's stop carried in the same run.
const WORKFLOW_TASK = { id: 'wq50b6dn2', type: 'workflow', status: 'running', description: 'Lab probe: starts one tiny agent that uses no tools.', name: 'tiny' }
// The logged main-loop stop leaves `agent_id` out of its fields, so the fixture leaves it out too.
const stopEvent = (tasks: unknown[], crons: unknown[] = []) => ({
  session_id: '9158a60a-b8ab-481d-b55c-ea1054e9e57e', permission_mode: 'default',
  hook_event_name: 'Stop', stop_hook_active: false, background_tasks: tasks, session_crons: crons,
})
const OUT = 'C:\\Users\\gabgo\\AppData\\Local\\Temp\\claude\\p\\s\\tasks\\'
const notice = (taskId: string, toolUseId: string) => ({
  text: `<task-notification>\n<task-id>${taskId}</task-id>\n<tool-use-id>${toolUseId}</tool-use-id>\n<output-file>${OUT}${taskId}.output</output-file>`,
  wait: false, origin: { kind: 'task-notification' },
})
const WORKFLOW_NOTICE = notice('wq50b6dn2', 'toolu_015qpWdp7LhgvRxPV9jWN3iD')
const SHELL_NOTICE = notice('bfv4opiyu', 'toolu_01Mv5aFhATYgBorsYxa98SKB')
const typed = (text: string) => ({ text, wait: false, origin: { kind: 'composer' } })
// The logged re-entry named the lab plugin and its command. The planwise names are put in its place.
const reentryPrompt = { text: '/planwise:planwise plan --auto-resume C1', wait: false, origin: { kind: 'plugin', name: 'planwise' }, command: { name: 'planwise:planwise', args: 'plan --auto-resume C1' } }
/** One main-loop turn end as the engine fires it: `classic.Stop` with the running list, then `turn.complete`. */
const endTurn = (h: Harness, answer: string, tasks: unknown[]) => {
  h.run('classic.Stop', stopEvent(tasks))
  h.complete(answer)
}
const submit = (h: Harness, e: Record<string, unknown>) => h.run('prompt.submit', e)
/** Fires the settle wait of a held resume line. A module with no such wait has no timer of that length. */
const settle = (h: Harness) => h.fire(CHAIN_SETTLE_MS ?? -1)
const NO_MARKER_LINE = `plan chain: the turn ended with no marker; ${CHAIN_RESUME}`
const resumeLines = (h: Harness) => h.logs.filter((l) => l === NO_MARKER_LINE).length
const assertCleared = async (h: Harness, label: string) => assert.deepEqual(await askQuestion(h), { answer: 'NEXT', nexts: 1 }, label)

test('chain 21: a Workflow launch keeps the flag across the turn end, and its wake turn is still unattended', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  submit(h, reentryPrompt)
  h.run('turn.start', {})
  endTurn(h, 'Waiting for the workflow\'s completion notice.', [WORKFLOW_TASK])
  await settle(h)
  assert.equal(resumeLines(h), 0, 'the running workflow holds the resume line')
  await assertChainDenies(h, 'between the turn end and the wake')
  submit(h, WORKFLOW_NOTICE)
  h.run('turn.start', {})
  await assertChainDenies(h, 'woken turn')
  endTurn(h, 'Summary, and no marker.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
  await assertChainDenies(h, 'the flag stays after the resume line')
})

test('chain 22: the person\'s typed prompt mid-chain takes the chain over and drops its held resume line', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting on the job.', [SHELL_TASK])
  submit(h, typed('status?'))
  await assertCleared(h, 'after the typed prompt')
  assert.equal(h.logs.filter((l) => l === `plan chain: a typed prompt took over the unattended chain, so this turn is attended; ${CHAIN_RESUME}`).length, 1)
  h.run('turn.start', {})
  endTurn(h, 'Status given.', [])
  await settle(h)
  assert.equal(resumeLines(h), 0, 'the takeover line already named the resume command')
})

test('chain 23: a plugin re-entry and a notice keep the flag, and an unknown origin keeps it and is logged once', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  submit(h, reentryPrompt)
  submit(h, SHELL_NOTICE)
  await assertChainDenies(h, 'plugin and task-notification')
  // Assumption: the kind `peer` comes from an older build's record, and the run on 2.1.346 logged none. A missing
  // origin is in no log.
  submit(h, { text: 'hand-back', wait: false, origin: { kind: 'peer' } })
  submit(h, { text: 'no origin', wait: false })
  await assertChainDenies(h, 'unknown origins')
  assert.equal(h.logs.filter((l) => l.startsWith('plan chain: a prompt of unknown origin')).length, 1)
})

test('chain 24: a notice pending when the re-entry is raised wakes first, and neither prompt clears the flag', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  assert.equal(h.calls.runCommand, 1, 'the re-entry is queued')
  // Measured order with a notice pending: the notice's wake turn runs first, and the re-entry's prompt arrives
  // just before that turn ends. The re-entered turn comes next.
  submit(h, SHELL_NOTICE)
  h.run('turn.start', {})
  await assertChainDenies(h, 'the notice wake')
  h.run('classic.Stop', stopEvent([]))
  submit(h, reentryPrompt)
  h.complete('The job reported.')
  await settle(h)
  assert.equal(resumeLines(h), 0, 'the queued re-entry holds the resume line')
  h.run('turn.start', {})
  await assertChainDenies(h, 'the re-entered turn')
})

test('chain 25: a no-marker end with an empty list prints the resume line only after the settle wait', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Summary, and no marker.', [])
  assert.equal(resumeLines(h), 0, 'nothing prints before the settle wait')
  await settle(h)
  assert.equal(resumeLines(h), 1)
  await settle(h)
  assert.equal(resumeLines(h), 1, 'printed once')
  await assertChainDenies(h, 'the flag stays')
})

test('chain 26: a running task holds the resume line, and a later empty turn end prints it', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting on the job and the monitor.', [SHELL_TASK, MONITOR_TASK])
  await settle(h)
  assert.equal(resumeLines(h), 0)
  submit(h, SHELL_NOTICE)
  h.run('turn.start', {})
  endTurn(h, 'The job reported.', [MONITOR_TASK])
  await settle(h)
  assert.equal(resumeLines(h), 0, 'the monitor still runs')
  submit(h, notice('b17kuq96v', 'toolu_018P1G1Vu6MdCxMxmpmEuLj4'))
  h.run('turn.start', {})
  endTurn(h, 'The monitor ended.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
})

test('chain 27: a notice inside the settle wait, or between the stop and the turn end, cancels the resume line', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting.', [])
  submit(h, WORKFLOW_NOTICE)
  await settle(h)
  assert.equal(resumeLines(h), 0, 'a notice inside the wait')
  h.run('turn.start', {})
  h.run('classic.Stop', stopEvent([]))
  submit(h, SHELL_NOTICE)
  h.complete('The workflow reported.')
  await settle(h)
  assert.equal(resumeLines(h), 0, 'a notice before the turn end')
  h.run('turn.start', {})
  endTurn(h, 'The job reported, and no marker.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
})

test('chain 28: an attended chain holds its resume line across later turn ends until the list is empty', async () => {
  const { h } = await intoChain('author', 2, { mode: 'attended', usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting for the workflow.', [WORKFLOW_TASK])
  await settle(h)
  assert.equal(resumeLines(h), 0)
  await assertCleared(h, 'the attended chain asks the person')
  submit(h, WORKFLOW_NOTICE)
  h.run('turn.start', {})
  endTurn(h, 'The workflow reported, and no marker.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
})

test('chain 29: a loop marker clears the flag and drops a held resume line', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting on the job.', [SHELL_TASK])
  submit(h, SHELL_NOTICE)
  h.run('turn.start', {})
  endTurn(h, 'Item done.\n' + MARKER, [])
  await settle(h)
  await assertCleared(h, 'loop marker')
  assert.equal(resumeLines(h), 0)
})

test('chain 30: with no stop event at a turn end the resume line prints with no settle wait and the flag stays', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  h.complete('Summary, and no marker.')
  await flush()
  assert.equal(resumeLines(h), 1)
  await assertChainDenies(h, 'the flag stays')
})

test('chain 31: a re-entry prompt raised before the stop of a notice wake still holds the resume line until its turn ends', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  submit(h, SHELL_NOTICE)
  h.run('turn.start', { text: SHELL_NOTICE.text })
  // The queued re-entry's prompt arrives before this turn's stop. The stop must not discard it.
  submit(h, reentryPrompt)
  endTurn(h, 'The job reported.', [])
  await settle(h)
  assert.equal(resumeLines(h), 0, 'the queued re-entry holds the line')
  // The re-entered turn starts with no further prompt.
  h.run('turn.start', {})
  await settle(h)
  assert.equal(resumeLines(h), 0, 'nothing prints while the re-entered turn runs')
  endTurn(h, 'Summary, and no marker.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
})

test('chain 32: a main-loop turn start inside the settle wait cancels it and keeps the line for that turn end', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting.', [])
  h.run('turn.start', {})
  await settle(h)
  assert.equal(resumeLines(h), 0, 'the started turn cancels the wait')
  endTurn(h, 'Done, and no marker.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
})

test('chain 33: a printed resume line is not printed again at a later no-marker end of the same chain run', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Summary, and no marker.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
  submit(h, SHELL_NOTICE)
  h.run('turn.start', { text: SHELL_NOTICE.text })
  endTurn(h, 'A late notice, and no marker.', [])
  await settle(h)
  h.run('turn.start', {})
  h.complete('A wake with no stop event, and no marker.')
  await settle(h)
  assert.equal(resumeLines(h), 1, 'printed once per chain run')
  await assertChainDenies(h, 'the flag stays')
})

test('chain 34: a stop that arrives after the turn end prints nothing more', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  h.complete('Summary, and no marker.')
  await flush()
  assert.equal(resumeLines(h), 1, 'no stop event: the line prints with no settle wait')
  h.run('classic.Stop', stopEvent([]))
  await settle(h)
  submit(h, SHELL_NOTICE)
  h.run('turn.start', { text: SHELL_NOTICE.text })
  endTurn(h, 'A late wake, and no marker.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
})

test('chain 35: a prompt of unknown origin inside the settle wait cancels it and keeps the flag', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting.', [])
  submit(h, { text: 'hand-back', wait: false, origin: { kind: 'peer' } })
  await settle(h)
  assert.equal(resumeLines(h), 0, 'the unknown prompt is a wake')
  await assertChainDenies(h, 'unknown origin keeps the flag')
  h.run('turn.start', {})
  endTurn(h, 'Handled, and no marker.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
})

test('chain 36: a stop that carries an agent id is not read as the main loop\'s stop', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  h.run('classic.Stop', { ...stopEvent([SHELL_TASK]), agent_id: 'a6d4f0c1e2b3a4958' })
  h.complete('Summary, and no marker.')
  await flush()
  assert.equal(resumeLines(h), 1, 'no main-loop stop: the line prints with no settle wait')
})

test('chain 37: a plugin prompt that is not this plugin\'s re-entry counts as an unknown origin', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  submit(h, { text: '/other:cmd go', wait: false, origin: { kind: 'plugin', name: 'other' }, command: { name: 'other:cmd', args: 'go' } })
  assert.equal(h.logs.filter((l) => l.startsWith('plan chain: a prompt of unknown origin plugin other')).length, 1)
  await assertChainDenies(h, 'a foreign plugin keeps the flag')
  const { h: g } = await intoChain('author', 2, { usage: usageOf(10) })
  submit(g, { text: '/planwise:other go', wait: false, origin: { kind: 'plugin', name: 'planwise' }, command: { name: 'planwise:other', args: 'go' } })
  assert.equal(g.logs.filter((l) => l.startsWith('plan chain: a prompt of unknown origin plugin planwise')).length, 1, 'another command of this plugin')
  // The foreign prompt queued before a stop does not hold the line as a re-entry does.
  g.run('turn.start', {})
  submit(g, { text: '/other:cmd go', wait: false, origin: { kind: 'plugin', name: 'other' }, command: { name: 'other:cmd', args: 'go' } })
  endTurn(g, 'Summary, and no marker.', [])
  await settle(g)
  assert.equal(resumeLines(g), 1)
})

test('chain 38: a typed prompt prints the held resume line of an attended chain once, with its reason', async () => {
  const { h } = await intoChain('author', 2, { mode: 'attended', usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting for the workflow.', [WORKFLOW_TASK])
  submit(h, typed('status?'))
  assert.equal(h.logs.filter((l) => l === `plan chain: a typed prompt arrived while the chain waited on background work; ${CHAIN_RESUME}`).length, 1)
  h.run('turn.start', { text: 'status?' })
  endTurn(h, 'The workflow still runs.', [])
  await settle(h)
  assert.equal(resumeLines(h), 0, 'the person\'s own turn does not print the chain\'s line')
})

test('chain 39: a non-answer end prints a held resume line with the end reason', async () => {
  const { h } = await intoChain('author', 2, { mode: 'attended', usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Waiting on the job.', [SHELL_TASK])
  submit(h, SHELL_NOTICE)
  h.run('turn.start', { text: SHELL_NOTICE.text })
  h.run('classic.Stop', stopEvent([]))
  h.run('turn.complete', { reason: 'error', answer: '' })
  assert.equal(h.logs.filter((l) => l === `plan chain: the turn ended on error; ${CHAIN_RESUME}`).length, 1)
  await settle(h)
  assert.equal(resumeLines(h), 0)
})

test('chain 40: a cron alone does not hold the resume line past the settle wait', async () => {
  const { h } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  // No logged stop held a cron entry. The module reads only the list's length.
  h.run('classic.Stop', stopEvent([], [{ id: 'cron1' }]))
  h.complete('Summary, and no marker.')
  assert.equal(resumeLines(h), 0, 'nothing prints before the settle wait')
  await settle(h)
  assert.equal(resumeLines(h), 1)
})

test('chain 19: the design arming expires when no turn starts in time', async () => {
  const { h } = await intoChain('design', 1, { mode: 'attended', usage: usageOf(10) })
  await h.fire(EXPIRY_MS)
  const { answer, nexts } = await h.ask('ExitPlanMode')
  assert.equal(answer, 'NEXT')
  assert.equal(nexts.length, 1)
})

// A prompt from the person hands the plan dialogs back. Each case asserts the armed answer first, so a module that
// never arms cannot pass. The two plan tools are asked in every case.
const PLAN_DIALOGS = ['ExitPlanMode', 'EnterPlanMode']
const TAKEOVER = 'auto run: a typed prompt took over the unattended turn, so this turn is attended'
const overBridge = (text: string) => ({ ...typed(text), origin: { kind: 'bridge' } })
const loopReentry = { ...reentryPrompt, text: '/planwise:planwise backlog --loop-resume r1', command: { name: 'planwise:planwise', args: 'backlog --loop-resume r1' } }
const allAnswered = async (h: Harness) => {
  for (const tool of PLAN_DIALOGS) await assertAnswered(h, tool)
}
const allLeftToUser = async (h: Harness) => {
  for (const tool of PLAN_DIALOGS) await assertLeftToUser(h, tool)
}

test('typed disarm 1: a typed message in a re-entered loop turn leaves both plan dialogs to the person', async () => {
  const h = harness()
  await armedByBoundary(h)
  h.run('turn.start', {})
  await allAnswered(h)
  submit(h, { ...typed('let me review the plan first'), turnId: 't1' })
  await allLeftToUser(h)
})

test('typed disarm 2: the module\'s own re-entry prompt and a completion notice keep both dialogs answered', async () => {
  const h: Harness = harness({ runCommand: async () => (submit(h, loopReentry), {}) })
  await armedByBoundary(h)
  await allAnswered(h)
  h.run('turn.start', {})
  submit(h, SHELL_NOTICE)
  await allAnswered(h)
})

test('typed disarm 3: a message typed during the compaction leaves the re-entered turn unarmed and attended', async () => {
  const h: Harness = harness({ compact: async () => (submit(h, typed('wait')), {}) })
  await armedByBoundary(h)
  await allLeftToUser(h)
  // The same in an auto run: the dialog reaches the person and is not denied.
  const a: Harness = autoHarness({ 'a.json': loopFileFor('A1') }, { compact: async () => (submit(a, typed('wait')), {}) })
  await armedByBoundary(a)
  await allLeftToUser(a)
  assert.equal(a.logs.filter((l) => l.startsWith(TAKEOVER)).length, 1)
  // A compaction that rejects is tried again. The message of the first try still counts, also after its own turn.
  let tries = 0
  const r: Harness = harness({
    compact: async () => {
      if (tries++ > 0) return {}
      submit(r, typed('wait'))
      r.run('turn.start', {})
      throw new Error('turn running')
    },
  })
  await r.run('session.start', { isInteractive: true })
  r.complete(FINAL)
  await r.fire()
  assert.equal(r.calls.runCommand, 0, 'the first try is deferred')
  r.complete('Waiting.')
  await r.fire()
  assert.equal(r.calls.runCommand, 1)
  await allLeftToUser(r)
  // The next boundary, with no message while it runs, arms again.
  const n: Harness = harness({ compact: async () => (n.calls.compact === 1 && submit(n, typed('wait')), {}) })
  await armedByBoundary(n)
  n.complete('Item closed.\n' + MARKER_B)
  await n.fire()
  await allAnswered(n)
})

test('typed disarm 4: a message after the plan-mode marker keeps the arming, because it is the trigger', async () => {
  const h = harness()
  await h.run('session.start', { isInteractive: true })
  h.complete('Send any message to start.\n' + PLAN_MARKER)
  submit(h, typed('go'))
  h.run('turn.start', {})
  await allAnswered(h)
})

test('typed disarm 5: a Remote Control message hands both dialogs back as a typed one does', async () => {
  const h = harness()
  await armedByBoundary(h)
  await allAnswered(h)
  submit(h, overBridge('let me review the plan first'))
  await allLeftToUser(h)
})

test('typed disarm 6: a typed message in an auto-run loop turn leaves the dialogs to the person and logs the takeover', async () => {
  const h = autoHarness({ 'a.json': loopFileFor('A1') })
  await armedByBoundary(h)
  await allAnswered(h)
  submit(h, typed('let me review the plan first'))
  await allLeftToUser(h)
  assert.deepEqual(h.logs.filter((l) => l.startsWith(TAKEOVER)), [TAKEOVER + '; resume with /planwise run --auto-resume A1'])
})

test('typed disarm 7: a typed message in a chain design turn hands its dialogs back', async () => {
  for (const mode of ['attended', 'unattended']) {
    const { h } = await intoChain('design', 1, { mode, usage: usageOf(10) })
    await allAnswered(h)
    submit(h, typed('let me review the plan first'))
    await allLeftToUser(h)
  }
  const { h: remote } = await intoChain('design', 1, { mode: 'attended', usage: usageOf(10) })
  submit(remote, overBridge('let me review the plan first'))
  await allLeftToUser(remote)
  // A Remote Control message does not take an unattended chain over. An unarmed dialog would be denied there.
  const { h: goesOn } = await intoChain('design', 1, { mode: 'unattended', usage: usageOf(10) })
  submit(goesOn, overBridge('status?'))
  await allAnswered(goesOn)
})

test('typed disarm 8: a typed message in a run-phase turn hands the dialogs, the questions and the prompts back', async () => {
  const h = await intoRunPhase()
  await allAnswered(h)
  submit(h, typed('let me review the plan first'))
  await allLeftToUser(h)
  assert.deepEqual(await askQuestion(h), { answer: 'NEXT', nexts: 1 })
  assert.equal((await h.ask('Bash')).answer, 'NEXT')
  assert.deepEqual(h.logs.filter((l) => l.startsWith(TAKEOVER)), [TAKEOVER + RESUME_TAIL])
})

// The launch prompt of a background session. No marker precedes its turn, so no boundary sets the chain turn. Under
// `claude --bg` a question asked there waited with no end (measured 2026-12-23 on CLI 2.1.357: the session read `waiting`,
// `input needed`). The launch prompt reads `composer`, as a typed one does, and comes just after the session start.
const BACKGROUND = async (name: string) => (name === 'CLAUDE_JOB_DIR' ? 'C:/Users/x/.claude/jobs/186e7527' : undefined)
const START = '/planwise:planwise plan Add a helper. Ask me one question first.'
const RESUME = '/planwise:planwise plan --auto-resume C1'
const configOf = (value: string) => ({ '/proj/planwise/config.yaml': `project:\n  name: "x"\ncontext:\n  skip_review: true\n  plan_auto_run: ${value}  # run the chain\n` })
type LaunchCase = Pick<NonNullable<Parameters<typeof harness>[0]>, 'dirs' | 'env' | 'turns' | 'paths' | 'root' | 'commands' | 'list'> & { prompt?: string; config?: string; files?: Record<string, string>; before?: (h: Harness) => unknown }
/** Runs a session start and its launch prompt, up to the first tool call of the turn. */
const launch = async (o: LaunchCase = {}) => {
  const files: Record<string, string> = { ...configOf(o.config ?? 'true'), ...o.files }
  const h = autoHarness(files, { usage: usageOf(10), configRoot: '/proj', ...o, env: o.env ?? BACKGROUND })
  try {
    await h.run('session.start', { isInteractive: true })
  } catch (error) {
    h.caught('session.start', error, false)
  }
  await o.before?.(h)
  submit(h, typed(o.prompt ?? START))
  h.run('turn.start', {})
  return Object.assign(h, { files })
}
const denyText = async (h: Harness) => String(((await askQuestion(h)).answer as { deny?: unknown }).deny)

test('chain 41: from the first tool call of a background launch, a question, a permission prompt and a plan dialog are refused', async () => {
  const h = await launch()
  assert.ok((await denyText(h)).includes('the start turn asks nothing'), 'the first call waits for the launch check')
  assertSettleOrPark(await denyText(h), 'start turn')
  await assertChainDenies(h, 'start turn')
  assert.equal(((await h.ask('ExitPlanMode')).answer as { decision?: { behavior?: string } }).decision?.behavior, 'deny')
  assert.ok(h.logs.includes('plan chain: refused AskUserQuestion in an unattended turn of a chain this session launched'))
  const prompt = await launch()
  assert.deepEqual((await prompt.ask('Bash')).answer, { decision: { behavior: 'deny', message: 'Bash needs a permission prompt, and an unattended plan chain asks no one. Never grant the permission yourself, and park nothing in the start turn. Go on when the start does not need this call. Otherwise name the call in your final message and end the turn. When plan_chain.py --init already ran, first stop the chain with plan_chain.py --stop --reason other, and end the turn on the marker that it prints. When that call is refused too, do not try it again, and end the turn.' } }, 'a permission prompt waits for the check too')
})

test('chain 42: a launch that starts no unattended chain keeps its questions', async () => {
  let skew = 0
  const cases: [string, LaunchCase][] = [
    ['a terminal session', { env: async () => undefined }],
    ['a failed environment read', { env: async () => Promise.reject(new Error('no env')) }],
    ['plan_auto_run off', { config: 'false' }],
    ['a quoted true, which the loader reads as off', { config: '"true"' }],
    ['a Discovery call', { prompt: '/planwise plan --meta Consolidate the docs' }],
    ['a session that holds a prompt already, as after a reload', { turns: 1 }],
    ['a plan name', { prompt: '/planwise plan MyPlan' }],
    ['another command', { prompt: '/planwise backlog 12 13' }],
    ['a plan prompt typed after another prompt', { before: (h) => submit(h, typed('hello')) }],
    ['a plan prompt typed after the launch window', { before: () => void (skew = 10_001) }],
  ]
  const now = Date.now
  Date.now = () => now() + skew
  try {
    for (const [label, o] of cases) await assertCleared(await launch(o), label)
  } finally {
    Date.now = now
  }
  assert.equal(skew, 10_001, 'the last case moved the clock')
})

test('chain 47: a launch is guarded with a design file, a yes in the config, a session root below it, and a failed start step', async () => {
  const cases: [string, LaunchCase][] = [
    ['a design file', { prompt: '/planwise plan docs/design.md', paths: ['/proj/docs/design.md'] }],
    ['a design file with an at sign and no extension', { prompt: '/planwise plan @DESIGN', paths: ['/proj/DESIGN'] }],
    ['a yes', { config: 'yes' }],
    ['a session started in a subfolder', { root: '/proj/src/lib' }],
    ['a review resume', { prompt: '/planwise review --chain C1', config: 'false' }],
  ]
  for (const [label, o] of cases) await assertChainDenies(await launch(o), label)
  const below = await launch({ root: '/proj/sub/repo', paths: ['/proj/sub/repo/.git'] })
  await assertCleared(below, 'the walk stops at a checkout root')
})

test('chain 48: a start hook that takes long, or fails, still leaves the launch prompt its window', async () => {
  const h = autoHarness(configOf('true'), { env: BACKGROUND, usage: usageOf(10), configRoot: '/proj' })
  const now = Date.now
  let skew = 0
  Date.now = () => now() + skew
  try {
    await h.run('session.start', { isInteractive: true }, async (x) => (skew += 60_000, x))
    submit(h, typed(START))
    await assertChainDenies(h, 'a slow start hook')
  } finally {
    Date.now = now
  }
  const f = autoHarness(configOf('true'), { env: BACKGROUND, usage: usageOf(10), configRoot: '/proj' })
  const error = new Error('start failed')
  await assert.rejects(async () => f.run('session.start', { isInteractive: true }, () => { throw error }))
  f.caught('session.start', error, true)
  submit(f, typed(START))
  await assertChainDenies(f, 'a failed start hook')
})

test('chain 43: a typed prompt, an error end, a session end and a marker each clear the launch flag', async () => {
  const taken = await launch()
  submit(taken, typed('use a table'))
  await assertCleared(taken, 'a typed prompt, while the check still runs')
  const later = await launch()
  await assertChainDenies(later, 'control')
  submit(later, typed(START))
  await assertCleared(later, 'a person who attached and typed a plan prompt')
  const failed = await launch()
  await assertChainDenies(failed, 'control')
  failed.run('turn.complete', { reason: 'error', answer: '' })
  await assertCleared(failed, 'an error end')
  const closed = await launch()
  closed.run('classic.SessionEnd', {})
  await assertCleared(closed, 'a session end')
  const stopped = await launch()
  await assertChainDenies(stopped, 'control')
  stopped.complete('Stopped.\n' + chainMarker('stopped', 2))
  await assertCleared(stopped, 'an ended chain marker')
})

test('chain 44: the start marker hands the guard to the chain turn of its boundary', async () => {
  const h = await launch({ files: { [CHAIN_STATE]: chainState('design', 1) } })
  await assertChainDenies(h, 'start turn')
  h.complete('Chain started.\n' + chainMarker('design', 1))
  await h.fire()
  assert.ok((await denyText(h)).includes('stop the chain'), 'the design turn has a chain to stop')
  assert.ok(h.logs.includes('plan chain: refused AskUserQuestion in an unattended turn of chain C1'))
})

test('chain 45: a resume launch needs no config key, keeps the guard across a background wait, and names the stop route', async () => {
  const h = await launch({ prompt: RESUME, config: 'false' })
  assert.ok((await denyText(h)).includes('stop the chain'))
  endTurn(h, 'Waiting for the workflow\'s completion notice.', [WORKFLOW_TASK])
  submit(h, WORKFLOW_NOTICE)
  h.run('turn.start', {})
  await assertChainDenies(h, 'woken turn')
})

test('chain 46: a resume launch answers the plan dialogs of a design turn, and leaves a subagent\'s denied', async () => {
  const h = await launch({ prompt: RESUME })
  for (const tool of ['EnterPlanMode', 'ExitPlanMode']) {
    assert.equal(((await h.ask(tool)).answer as { decision?: { behavior?: string } }).decision?.behavior, 'allow', tool)
  }
  assert.equal(((await h.ask('ExitPlanMode', { agent_id: 'a1' })).answer as { decision?: { behavior?: string } }).decision?.behavior, 'deny')
})

// The chain note. On CLI 2.1.357 the built-in plugin `cc-plugin-plan` added a note to every `/planwise plan` launch
// (4 of 4): write a draft in `plan-for-review.md` and change nothing until the person says to start.
const BUILTIN_NOTE = 'If the user is asking for a plan of the work, put the plan in plan-for-review.md and change nothing else until they tell you to start.'
/** Submits one prompt and returns the context entries that go down to the engine. */
const contextOf = async (h: Harness, e: Record<string, unknown>) =>
  ((await h.run('prompt.submit', e)) as { context?: string[] }).context ?? []

test('chain 49: a prompt that enters a chain carries the chain note after the notes it came with', async () => {
  const cases: [string, Record<string, unknown>, LaunchCase, string][] = [
    ['a launch', typed(START), {}, 'If its Step 0 routes this command into a plan chain'],
    ['a chain a person starts in a terminal', typed(START), { env: async () => undefined }, 'context.plan_auto_run: true'],
    ['a prompt that may still route to Discovery', typed('/planwise plan Consolidate the docs'), {}, 'If Step 0 routes it anywhere else, this note changes nothing'],
    ['a Remote Control prompt', { ...typed(START), origin: { kind: 'bridge' } }, {}, 'context.plan_auto_run: true'],
    ['the module\'s own re-entry, with the config key off', reentryPrompt, { config: 'false' }, 'continues a planwise plan chain'],
    ['a review resume', typed('/planwise review --chain C1'), { config: 'false' }, 'continues a planwise plan chain'],
  ]
  for (const [label, e, o, words] of cases) {
    const h = autoHarness(configOf(o.config ?? 'true'), { configRoot: '/proj', env: o.env ?? BACKGROUND })
    await h.run('session.start', { isInteractive: true })
    const context = await contextOf(h, { ...e, context: [BUILTIN_NOTE] })
    assert.equal(context.length, 2, label)
    assert.equal(context[0], BUILTIN_NOTE, 'the other note is left as it came')
    assert.ok(context[1]?.includes(words), label)
    assert.ok(context[1]?.includes('Use the review file') && context[1].includes('design turn of an attended chain'), `${label}: shares the file, and keeps the attended approval`)
    assert.equal(context[1]?.includes('plan_auto_run'), o.config !== 'false', `${label}: a resume makes no claim about the config key`)
  }
})

test('chain 50: a plan outside a chain keeps the built-in review step, and no other prompt gets the note', async () => {
  const cases: [string, string, string][] = [
    ['plan_auto_run off', START, 'false'],
    ['a plan name', '/planwise plan MyPlan', 'true'],
    ['a Discovery call', '/planwise plan --meta Consolidate the docs', 'true'],
    ['another command', '/planwise backlog 12 13', 'true'],
    ['a plain request for a plan', 'Plan a word-count helper for me.', 'true'],
  ]
  for (const [label, text, config] of cases) {
    const h = autoHarness(configOf(config), { configRoot: '/proj', env: BACKGROUND })
    assert.deepEqual(await contextOf(h, { ...typed(text), context: [BUILTIN_NOTE] }), [BUILTIN_NOTE], label)
  }
})

test('chain 51: a chain command that the person did not send never carries the chain note', async () => {
  const origins: unknown[] = [
    { kind: 'peer' }, { kind: 'peer-send-message' }, { kind: 'channel', server: 'slack' }, { kind: 'coordinator' },
    { kind: 'scheduled-trigger' }, { kind: 'unclassified' }, { kind: 'plugin', name: 'other' }, undefined,
  ]
  for (const origin of origins) {
    for (const text of [START, RESUME]) {
      const h = autoHarness(configOf('true'), { configRoot: '/proj', env: BACKGROUND })
      await h.run('session.start', { isInteractive: true })
      assert.deepEqual(await contextOf(h, { text, wait: false, origin, context: [BUILTIN_NOTE] }), [BUILTIN_NOTE], JSON.stringify(origin))
    }
  }
})

// A `--plan-mode` launch prompt with no person at the dialog. Measured 2026-12-23 on CLI 2.1.357: under `claude -p` with a
// permission prompt tool, an allow with `updatedInput: {}` leaves plan mode, and a bare allow does not.
const PLAN_LAUNCH = '/planwise:planwise plan --plan-mode Add a helper'

test('plan launch 1: a background launch with the flag answers one plan, then leaves the next dialog alone', async () => {
  const h = await launch({ prompt: PLAN_LAUNCH, config: 'false' })
  await assertAnswered(h, 'EnterPlanMode')
  await assertAnswered(h)
  assert.ok(h.logs.includes('plan exit: answered ExitPlanMode (context=plan-session, mode=previous)'))
  await assertAnswered(h) // The first call failed after the allow, so no PostToolUse came: the retry is answered too.
  h.run('classic.PostToolUse', { tool_name: 'ExitPlanMode', agent_id: 'a1' })
  await assertAnswered(h)
  h.run('classic.PostToolUse', { tool_name: 'ExitPlanMode' })
  await assertLeftToUser(h, 'EnterPlanMode')
  await assertLeftToUser(h)
})

test('plan launch 2: the arming outlives an answer end, for a turn that a background notice wakes', async () => {
  const h = await launch({ prompt: PLAN_LAUNCH, config: 'false' })
  await assertAnswered(h, 'EnterPlanMode')
  h.complete('Waiting for the exploration agents.')
  submit(h, WORKFLOW_NOTICE)
  h.run('turn.start', {})
  await assertAnswered(h)
})

test('plan launch 3: a session that is not interactive answers too, and its turn end clears the arming', async () => {
  const start = async () => {
    const h = autoHarness(configOf('false'), { env: async () => undefined, usage: usageOf(10), configRoot: '/proj' })
    await h.run('session.start', { isInteractive: false })
    submit(h, { text: PLAN_LAUNCH, wait: false, origin: { kind: 'sdk' } })
    h.run('turn.start', {})
    return h
  }
  await assertAnswered(await start())
  const ended = await start()
  await assertAnswered(ended, 'EnterPlanMode')
  ended.complete('The plan is written.')
  await assertLeftToUser(ended)
})

test('plan launch 4: no flag, a terminal session, a later prompt, a Discovery call and a subagent leave the dialog to the person', async () => {
  const cases: [string, LaunchCase][] = [
    ['no flag', { prompt: START }],
    ['a terminal session', { prompt: PLAN_LAUNCH, env: async () => undefined }],
    ['a plan prompt typed after another prompt', { prompt: PLAN_LAUNCH, before: (h) => submit(h, typed('hello')) }],
    ['a session that holds a prompt already', { prompt: PLAN_LAUNCH, turns: 1 }],
    ['a Discovery call', { prompt: '/planwise plan --plan-mode --meta Consolidate the docs' }],
  ]
  for (const [, o] of cases) await assertLeftToUser(await launch({ config: 'false', ...o }))
  const h = await launch({ prompt: PLAN_LAUNCH, config: 'false' })
  await assertLeftToUser(h, 'ExitPlanMode', { agent_id: 'a1' })
  await assertAnswered(h)
})

test('plan launch 5: any prompt but a notice, an error end and a session end each clear the arming', async () => {
  const ends: ((h: Harness) => unknown)[] = [
    (h) => submit(h, typed('use a table')),
    (h) => submit(h, { text: 'another plugin speaks', origin: { kind: 'plugin', name: 'other' } }),
    (h) => h.run('turn.complete', { reason: 'error', answer: '' }),
    (h) => h.run('classic.SessionEnd', {}),
  ]
  for (const end of ends) {
    const h = await launch({ prompt: PLAN_LAUNCH, config: 'false' })
    await assertAnswered(h, 'EnterPlanMode')
    end(h)
    await assertLeftToUser(h)
  }
})

test('plan launch 6: questions and other permission prompts stay with a person who may attach', async () => {
  await assertCleared(await launch({ prompt: PLAN_LAUNCH, config: 'false' }), 'a plan-mode launch')
})

test('plan launch 7: with plan_auto_run on, a prompt starts the chain and a plan name keeps the flag', async () => {
  await assertChainDenies(await launch({ prompt: PLAN_LAUNCH }), 'the chain start turn')
  await assertAnswered(await launch({ prompt: '/planwise plan MyPlan --plan-mode' }))
})

test('plan launch 8: the launch carries its own note beside the built-in one, only with no person at the dialog', async () => {
  const cases: [string, Record<string, unknown>, LaunchCase & { interactive?: boolean }, string | null][] = [
    ['a background launch', typed(PLAN_LAUNCH), { config: 'false' }, 'the --plan-mode flag is the person\'s go-ahead'],
    // Measured 2026-12-23 on CLI 2.1.357: the built-in note that follows a refused EnterPlanMode stopped a launch.
    ['a launch whose later tool call brings the built-in note', typed(PLAN_LAUNCH), { config: 'false' }, 'after a later tool call'],
    ['a launch with a review file', typed(PLAN_LAUNCH), { config: 'false' }, 'in the same turn: the wait does not apply'],
    ['a claude -p launch', { ...typed(PLAN_LAUNCH), origin: { kind: 'sdk' } }, { config: 'false', env: async () => undefined, interactive: false }, 'no go-ahead for the work'],
    ['a chain launch, which keeps the chain note', typed(PLAN_LAUNCH), {}, 'context.plan_auto_run: true'],
    ['a terminal session', typed(PLAN_LAUNCH), { config: 'false', env: async () => undefined }, null],
    ['no flag', typed(START), { config: 'false' }, null],
  ]
  for (const [label, e, o, words] of cases) {
    const h = autoHarness(configOf(o.config ?? 'true'), { configRoot: '/proj', env: o.env ?? BACKGROUND })
    await h.run('session.start', { isInteractive: o.interactive ?? true })
    const context = await contextOf(h, { ...e, context: [BUILTIN_NOTE] })
    assert.equal(context[0], BUILTIN_NOTE, label)
    assert.equal(context.length, words === null ? 1 : 2, label)
    if (words !== null) assert.ok(context[1]?.includes(words), label)
  }
})

test('plan launch 9: a flag the person did not send neither arms the dialogs nor carries the note', async () => {
  for (const origin of [{ kind: 'peer' }, { kind: 'channel', server: 'slack' }, { kind: 'scheduled-trigger' }, { kind: 'unclassified' }, { kind: 'plugin', name: 'other' }, undefined]) {
    const h = autoHarness(configOf('false'), { configRoot: '/proj', env: BACKGROUND })
    await h.run('session.start', { isInteractive: true })
    assert.deepEqual(await contextOf(h, { text: PLAN_LAUNCH, wait: false, origin, context: [BUILTIN_NOTE] }), [BUILTIN_NOTE], JSON.stringify(origin))
    await assertLeftToUser(h)
  }
})

test('plan launch 10: a build_plan call that needs permission is refused, not asked, from the launch to its last turn', async () => {
  // Measured 2026-12-23 on CLI 2.1.357: in auto mode the question of a background launch waited with no end.
  const build = async (h: Harness) =>
    String(((await h.run('tool.call', { tool: 'mcp__planwise__build_plan', action: 'keys', spec: { abbrev: 'QZX', plan_name: 'Demo' }, out: 'planwise/Plans/Demo' })) as { deny?: unknown }).deny)
  const h = await launch({ prompt: PLAN_LAUNCH, config: 'false' })
  await assertAnswered(h, 'EnterPlanMode')
  assert.ok((await build(h)).includes('an unattended run asks no one'), 'a host that refuses plan mode leaves the launch armed')
  await assertAnswered(h)
  h.run('classic.PostToolUse', { tool_name: 'ExitPlanMode' })
  await assertLeftToUser(h)
  assert.ok((await build(h)).includes('an unattended run asks no one'), 'after the plan is approved')
  assert.deepEqual(h.questions, [])
  submit(h, typed('go on'))
  assert.ok((await build(h)).includes('the user did not allow this call'), 'a person who typed is asked again')
  assert.equal(h.questions.length, 1)
  const attended = await launch({ prompt: PLAN_LAUNCH, config: 'false', env: async () => undefined })
  await build(attended)
  assert.equal(attended.questions.length, 1, 'a terminal session asks')
})

// A turn whose answer paraphrases the marker. On 2026-12-23 (CLI 2.1.357) a chain registered its design, its script
// printed the marker, and the answer ended on the sentence below. The chain then stood idle.
const PARAPHRASE = 'The design is registered as `planwise/Plans/P/P-Design-Document.md`, and the chain is now at stage `author`.'
const GOES_ON = 'plan chain: the turn ended with no marker; its state file moved on to seq'
const goesOn = (h: Harness) => h.logs.filter((l) => l.startsWith(GOES_ON)).length

test('chain 52: a turn that paraphrases its marker goes on from the state file', async () => {
  for (const mode of ['unattended', 'attended']) {
    const { h, files } = await intoChain('design', 1, { mode, usage: usageOf(10) })
    h.run('turn.start', {})
    files[CHAIN_STATE] = chainState('author', 2, mode)
    endTurn(h, PARAPHRASE, [])
    assert.equal(h.issued.length, 1, 'nothing starts before the settle wait')
    await settle(h)
    await h.fire()
    assert.deepEqual(h.issued[1], { command: 'planwise:planwise', args: 'plan --auto-resume C1' }, mode)
    assert.equal(goesOn(h), 1, mode)
    assert.equal(resumeLines(h), 0, 'the resume line is for a chain that did not move on')
  }
})

test('chain 53: a state file that did not move on, a stopped chain and a running task start nothing', async () => {
  // An attended design turn waits for the person in the sidebar, so its state file stays where it was.
  const still = await intoChain('design', 1, { mode: 'attended', usage: usageOf(10) })
  still.h.run('turn.start', {})
  endTurn(still.h, 'The design waits for your comments.', [])
  await settle(still.h)
  assert.equal(still.h.issued.length, 1)
  assert.equal(resumeLines(still.h), 1)

  const stopped = await intoChain('author', 2, { usage: usageOf(10) })
  stopped.h.run('turn.start', {})
  stopped.files[CHAIN_STATE] = chainState('stopped', 3)
  endTurn(stopped.h, 'The chain stopped.', [])
  await settle(stopped.h)
  assert.equal(stopped.h.issued.length, 1)

  const busy = await intoChain('author', 2, { usage: usageOf(10) })
  busy.h.run('turn.start', {})
  busy.files[CHAIN_STATE] = chainState('review', 3)
  endTurn(busy.h, 'Waiting for the workflow.', [WORKFLOW_TASK])
  await settle(busy.h)
  assert.equal(busy.h.issued.length, 1, 'a running task holds the chain')
})

test('chain 54: a hand-off whose answer lost the auto-run marker starts the run from the state file', async () => {
  const { h, files } = await intoChain('author', 2, { usage: usageOf(10) })
  h.run('turn.start', {})
  files[STATE] = autoState('run', 3)
  files[CHAIN_STATE] = JSON.stringify({ ...JSON.parse(chainState('done', 3)), handoff: { run: 'A1', state: STATE, marker: autoMarker('run', 3), at: '2026-12-23T13:58:12-06:00' } })
  endTurn(h, 'The plan is ready and the auto run starts.', [])
  await settle(h)
  await h.fire()
  assert.deepEqual(h.issued[1], { command: 'planwise:planwise', args: 'run --auto-resume A1' })
})

const CHAINS = '/proj/planwise/Plans/Plan-Chains'
const LATER = '29991231-235959'
/** A state file as `plan_chain.py` writes it, with the session that ran `--init`. */
const owned = (id: string, owner: string | null, stage = 'author', seq = 2, mode = 'unattended') =>
  JSON.stringify({ ...JSON.parse(chainState(stage, seq, mode)), run_id: id, session: owner })

test('chain 55: a start turn that lost its marker goes on with its own chain only', async () => {
  const cases: [string, string, string | null, LaunchCase, boolean][] = [
    ['a background launch', LATER, OWN_SESSION, {}, true],
    ['a terminal session', LATER, OWN_SESSION, { env: async () => undefined }, true],
    ['another session\'s chain in the same folder', LATER, 'another-session', {}, false],
    ['a state file with no owner', LATER, null, {}, false],
    ['a chain older than the prompt', '20200101-000000', OWN_SESSION, {}, false],
  ]
  for (const [label, id, owner, o, goes] of cases) {
    const h = await launch({ dirs: { [CHAINS]: [`${id}.json`, 'notes.txt'] }, files: { [`${CHAINS}/${id}.json`]: owned(id, owner) }, ...o })
    await askQuestion(h)
    endTurn(h, PARAPHRASE, [])
    await settle(h)
    await h.fire()
    assert.deepEqual(h.issued, goes ? [{ command: 'planwise:planwise', args: `plan --auto-resume ${id}` }] : [], label)
  }
})

test('chain 56: an answer that quotes a chain marker starts nothing, and never hides a loop marker', async () => {
  const quote = 'Its last marker reads:\n```\n' + chainMarker('design', 1) + '\n```\nThat chain is idle.'
  const h = autoHarness({ [CHAIN_STATE]: chainState('design', 1) }, { usage: usageOf(10) })
  await h.run('session.start', { isInteractive: true })
  submit(h, typed('why is chain C1 idle?'))
  endTurn(h, quote, [])
  await h.fire()
  assert.deepEqual(h.issued, [])
  const loop = harness()
  await loop.run('session.start', { isInteractive: true })
  loop.complete(quote + '\n' + MARKER)
  await loop.fire()
  assert.deepEqual(loop.issued.length, 1, 'the loop goes on')
})

test('chain 57: a background resume that lost its marker goes on, and prints the resume line when nothing moved', async () => {
  const path = `${CHAINS}/C1.json`
  for (const moved of [true, false]) {
    const files: Record<string, string> = { [path]: owned('C1', 'the-first-session', 'author', 2) }
    const h = await launch({ prompt: RESUME, config: 'false', files })
    await assertChainDenies(h, 'control')
    h.files[path] = owned('C1', 'the-first-session', moved ? 'review' : 'author', moved ? 3 : 2)
    endTurn(h, 'Sprint 1 is authored.', [])
    await settle(h)
    await h.fire()
    assert.equal(h.issued.length, moved ? 1 : 0)
    assert.equal(h.logs.filter((l) => l.includes('the turn ended with no marker; resume with')).length, moved ? 0 : 1)
  }
})

// A linked worktree whose main checkout never committed the planwise folder. The `plan` preflight copies the folder in
// after this prompt, so at the prompt only the main checkout holds a config. Measured 2026-12-24 on CLI 2.1.358: with no
// chain note, the built-in review step stopped both such sessions before the chain began.
const WT = '/proj/.claude/worktrees/w1'
const WT_GIT = { [`${WT}/.git`]: 'gitdir: /proj/.git/worktrees/w1\n', '/proj/.git/worktrees/w1/commondir': '../..\n', '/proj/.git/config': '[core]\n\tbare = false\n' }

test('chain 61: a launch in a worktree with no config yet takes the key from the main checkout', async () => {
  const inWorktree = { root: WT, paths: [`${WT}/.git`, '/proj/.git/HEAD'], files: WT_GIT }
  await assertChainDenies(await launch(inWorktree), 'guarded')
  for (const [config, notes] of [['true', 2], ['false', 1]] as const) {
    const h = autoHarness({ ...configOf(config), ...WT_GIT }, { ...inWorktree, configRoot: '/proj', env: BACKGROUND })
    await h.run('session.start', { isInteractive: true })
    assert.equal((await contextOf(h, { ...typed(START), context: [BUILTIN_NOTE] })).length, notes, config)
  }
  const own = { ...configOf('true'), ...WT_GIT, [`${WT}/planwise/config.yaml`]: configOf('false')['/proj/planwise/config.yaml'] }
  const h = autoHarness(own, { ...inWorktree, paths: [...inWorktree.paths, `${WT}/planwise/config.yaml`], configRoot: '/proj', env: BACKGROUND })
  await h.run('session.start', { isInteractive: true })
  assert.equal((await contextOf(h, { ...typed(START), context: [BUILTIN_NOTE] })).length, 1, 'the worktree\'s own config wins')
})

test('chain 62: a resume in a worktree goes on with the state file of the main checkout', async () => {
  const path = `${CHAINS}/C1.json`
  const files: Record<string, string> = { ...WT_GIT, [`${WT}/planwise/config.yaml`]: configOf('true')['/proj/planwise/config.yaml'], [path]: owned('C1', 'the-first-session', 'author', 2) }
  const h = await launch({ prompt: RESUME, root: WT, paths: [`${WT}/.git`, '/proj/.git/HEAD', `${WT}/planwise/config.yaml`], files })
  await assertChainDenies(h, 'control')
  h.files[path] = owned('C1', 'the-first-session', 'review', 3)
  endTurn(h, 'Sprint 1 is authored.', [])
  await settle(h)
  await h.fire()
  assert.equal(h.issued.length, 1)
})

test('chain 58: a typed prompt that arrives during the state read keeps the chain from starting its next turn', async () => {
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  let hold = false
  const files: Record<string, string> = { [CHAIN_STATE]: chainState('design', 1) }
  const h = autoHarness({}, { usage: usageOf(10), read: async (path) => (hold && path === CHAIN_STATE ? await gate : undefined, files[path] ?? Promise.reject(new Error('ENOENT'))) })
  await h.run('session.start', { isInteractive: true })
  h.complete(chainMarker('design', 1))
  await h.fire()
  assert.equal(h.issued.length, 1)
  h.run('turn.start', {})
  files[CHAIN_STATE] = chainState('author', 2)
  endTurn(h, PARAPHRASE, [])
  hold = true
  await settle(h)
  submit(h, typed('stop, I will take it from here'))
  release()
  await flush()
  await h.fire()
  assert.equal(h.issued.length, 1, 'the person took the chain over')
  assert.equal(goesOn(h), 0)
})

test('chain 59: a chain goes on after its resume line printed, and with no stop event', async () => {
  const { h, files } = await intoChain('design', 1, { usage: usageOf(10) })
  h.run('turn.start', {})
  endTurn(h, 'Nothing done yet.', [])
  await settle(h)
  assert.equal(resumeLines(h), 1)
  submit(h, SHELL_NOTICE)
  h.run('turn.start', { text: SHELL_NOTICE.text })
  files[CHAIN_STATE] = chainState('author', 2)
  h.complete(PARAPHRASE)
  await flush()
  await h.fire()
  assert.equal(h.issued.length, 2, 'no classic.Stop came for this turn end')
  assert.equal(goesOn(h), 1)
})

test('chain 60: a start turn whose agent still runs waits, also with no stop event', async () => {
  const h = await launch({ dirs: { [CHAINS]: [`${LATER}.json`] }, files: { [`${CHAINS}/${LATER}.json`]: owned(LATER, OWN_SESSION) } })
  await askQuestion(h)
  h.run('turn.start', { agentId: 'a1' })
  h.complete(PARAPHRASE)
  await settle(h)
  await h.fire()
  assert.deepEqual(h.issued, [])
})
