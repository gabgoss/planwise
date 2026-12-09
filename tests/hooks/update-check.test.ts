import { test } from 'node:test'
import assert from 'node:assert/strict'
import { register as registerLoader } from 'node:module'

// update-check.ts imports the engine's `claude-code` module for types only, and feedback/names.ts and
// loop/reentry.ts may value-import it. This loader hook resolves it to a stub, as draft-feedback.test.ts does.
const stubUrl = (source: string): string => 'data:text/javascript,' + encodeURIComponent(source)
const loaderSource = `
const stubs = {
  'claude-code': ${JSON.stringify(stubUrl('export const atom = (ref, initial) => ({ ref, initial }); export const read = async () => undefined; export const update = async () => undefined'))},
}
export async function resolve(specifier, context, next) {
  if (specifier === 'claude-code') return { url: stubs['claude-code'], shortCircuit: true }
  return next(specifier, context)
}
`
registerLoader(stubUrl(loaderSource), import.meta.url)

// The module under test. UPDATE_CHECK_URL points the same tests at another copy of the module.
const target = process.env.UPDATE_CHECK_URL ?? new URL('../../plugins/planwise/hooks/update-check.ts', import.meta.url).href
const { onSessionStart, checkNow, pressUpdateNow, runScript, cardLines, buttonsOf, CACHE_KEY, PENDING_KEY, CACHE_TTL_MS, REDRAW_MS, HOLD_MS } = await import(target)

/** Lets the promise chain of a fired timer body run to its end. */
const flush = async (): Promise<void> => {
  for (let i = 0; i < 20; i++) await new Promise((resolve) => setImmediate(resolve))
}

const NOW = 1_700_000_000_000
const ROOT = 'C:\\work\\proj'
const SLASHED = 'C:/work/proj'
const MAIN = 'C:/work/main'
const COMMANDS = [{ name: 'planwise:planwise', source: 'skill', plugin: 'planwise' }]

type Check = { verdict: string; running?: string | null; installed?: string | null; latest?: string | null; pin?: string | null; repo?: string | null; main_root?: string | null }
type Resp = { status: number; ok: boolean; text: string; headers: Record<string, string> }

const okList: Resp = {
  status: 200,
  ok: true,
  text: JSON.stringify([{ tag_name: 'planwise--v1.0.9' }, { tag_name: 'planwise--v1.0.7' }]),
  headers: { etag: 'W/"new"' },
}

/** A fake host: in-memory store, recorded calls, a scripted `check` output and a scripted fetch. */
const world = (
  opts: {
    store?: Record<string, unknown>
    check?: (args: readonly string[]) => Check
    fetch?: () => Promise<Resp>
    runCommand?: () => Promise<unknown>
    update?: { exitCode: number; stdout: string }
    exists?: (path: string) => boolean
  } = {},
) => {
  const store = new Map<string, unknown>(Object.entries(opts.store ?? {}))
  const runs: (readonly string[])[] = []
  const fetches: { url: string; init: { headers?: Record<string, string> } }[] = []
  const commands: { command: string; args?: string }[] = []
  const offers: unknown[] = []
  const storeSets: { key: string; value: unknown }[] = []
  const logs: { text: string; to: string }[] = []
  const timers: { ms: number; fn: () => void }[] = []
  const redraws: number[] = []
  let busy = false
  let offer: unknown = null
  const host = {
    after: (ms: number, fn: () => void) => (timers.push({ ms, fn }), { cancel: () => undefined }),
    now: async () => NOW,
    pluginRoot: () => 'C:/plugins/planwise',
    projectRoot: async () => ROOT,
    exists: async (p: string) => (opts.exists ?? ((q: string) => q === SLASHED || q === MAIN))(p),
    run: async (argv: readonly string[]) => {
      runs.push(argv)
      if (argv.includes('update')) return { exitCode: opts.update?.exitCode ?? 0, stdout: opts.update?.stdout ?? '', stderr: '' }
      const body = (opts.check ?? (() => ({ verdict: 'CURRENT' })))(argv)
      const full = { running: '1.0.8', installed: '1.0.8', latest: null, pin: null, repo: null, ...body }
      return { exitCode: 0, stdout: JSON.stringify(full) + '\n', stderr: '' }
    },
    fetch: async (url: string, init: { headers?: Record<string, string> }) => {
      fetches.push({ url, init })
      return (opts.fetch ?? (async () => okList))()
    },
    storeGet: async (key: string) => store.get(key),
    storeSet: async (key: string, value: unknown) => void (store.set(key, value), storeSets.push({ key, value })),
    listCommands: async () => COMMANDS,
    runCommand: async (command: string, args?: string) => {
      commands.push({ command, args })
      return (opts.runCommand ?? (async () => ({})))()
    },
    setOffer: async (value: unknown) => void (offers.push(value), (offer = value)),
    uiLog: (text: string, to: string) => void logs.push({ text, to }),
    redraw: () => void redraws.push(1),
    readOffer: async () => offer,
    readBusy: async () => busy,
    setBusy: async (value: boolean) => void (busy = value),
  }
  return { host, store, runs, fetches, commands, offers, storeSets, logs, timers, redraws, setOffer: (v: unknown) => void (offer = v) }
}

const checkRuns = (w: ReturnType<typeof world>) => w.runs.filter((a) => a.includes('check'))
const lastOffer = (w: ReturnType<typeof world>) => w.offers[w.offers.length - 1] as { verdict: string } | null
const withRepo = (verdict: string, extra: Partial<Check> = {}) => (args: readonly string[]): Check => ({
  verdict,
  repo: 'gabgoss/planwise',
  latest: args.includes('--latest') ? '1.0.9' : null,
  ...extra,
})

test('1 not interactive arms no timer', () => {
  const w = world()
  onSessionStart(w.host as never, false, {})
  assert.equal(w.timers.length, 0)
  onSessionStart(w.host as never, true, {})
  // The check timer, one redraw request once the start screen has settled, then the hold cap.
  assert.deepEqual(w.timers.map((t) => t.ms), [0, REDRAW_MS, HOLD_MS])
  w.timers[1]!.fn()
  assert.equal(w.redraws.length, 1)
})

// The `settled` callback: register.ts offers the feedback cards from it, so the update card draws first.

test('1c settled runs at once when the session is not interactive', () => {
  const w = world()
  let settled = 0
  onSessionStart(w.host as never, false, {}, () => void settled++)
  assert.equal(settled, 1)
  assert.equal(w.timers.length, 0)
})

test('1d settled waits for the check, runs once when it ends, and the cap then does nothing', async () => {
  const w = world({ check: () => ({ verdict: 'PROJECT_BEHIND', pin: '9.8.0', running: '9.9.0', installed: '9.9.0' }) })
  let settled = 0
  let offerAtSettle: unknown = 'never ran'
  onSessionStart(w.host as never, true, { update_check: 'offline' }, () => {
    settled++
    offerAtSettle = lastOffer(w)
  })
  assert.equal(settled, 0, 'nothing may run before the check')
  w.timers[0]!.fn()
  await flush()
  assert.equal(settled, 1)
  // The offer is already set when the feedback cards are released.
  assert.equal((offerAtSettle as { verdict: string } | null)?.verdict, 'PROJECT_BEHIND')
  w.timers.find((t) => t.ms === HOLD_MS)!.fn()
  assert.equal(settled, 1)
})

test('1e settled runs at the cap while the check still runs, and the late end does nothing', async () => {
  const w = world()
  type RunOut = { exitCode: number; stdout: string; stderr: string }
  let finish: (value: RunOut) => void = () => {}
  w.host.run = () => new Promise<RunOut>((resolve) => (finish = resolve))
  let settled = 0
  onSessionStart(w.host as never, true, { update_check: 'offline' }, () => void settled++)
  w.timers[0]!.fn()
  await flush()
  assert.equal(settled, 0, 'the check has not ended')
  w.timers.find((t) => t.ms === HOLD_MS)!.fn()
  assert.equal(settled, 1)
  finish({ exitCode: 0, stdout: JSON.stringify({ verdict: 'CURRENT' }) + '\n', stderr: '' })
  await flush()
  assert.equal(settled, 1)
})

test('1f settled runs when the check is off and when the timer body fails', async () => {
  const off = world()
  let offSettled = 0
  onSessionStart(off.host as never, true, { update_check: 'off' }, () => void offSettled++)
  off.timers[0]!.fn()
  await flush()
  assert.equal(offSettled, 1)
  assert.equal(off.runs.length, 0)
  // The last timer is the redraw request for a card the callback set.
  assert.deepEqual(off.timers.map((t) => t.ms), [0, REDRAW_MS, HOLD_MS, REDRAW_MS])

  const failing = world()
  failing.host.projectRoot = async () => Promise.reject(new Error('no root'))
  let failSettled = 0
  onSessionStart(failing.host as never, true, {}, () => void failSettled++)
  failing.timers[0]!.fn()
  await flush()
  assert.equal(failSettled, 1)
  assert.ok(failing.logs.some((l) => l.text.includes('timer body failed: no root')), JSON.stringify(failing.logs))
})

test('1g a settled callback that throws stays inside the session start', () => {
  const w = world()
  assert.doesNotThrow(() =>
    onSessionStart(w.host as never, false, {}, () => {
      throw new Error('card failed')
    }),
  )
  assert.ok(w.logs.some((l) => l.text.includes('settled callback failed: card failed')), JSON.stringify(w.logs))
})

test('1b an offer arms one redraw request; no offer arms none', async () => {
  const behind = world({ check: () => ({ verdict: 'PROJECT_BEHIND', pin: '9.8.0', running: '9.9.0', installed: '9.9.0' }) })
  await checkNow(behind.host as never, { update_check: 'offline' })
  assert.equal(lastOffer(behind)?.verdict, 'PROJECT_BEHIND')
  assert.deepEqual(behind.timers.map((t) => t.ms), [REDRAW_MS])
  behind.timers[0]!.fn()
  assert.equal(behind.redraws.length, 1)

  const current = world()
  await checkNow(current.host as never, { update_check: 'offline' })
  assert.equal(lastOffer(current), null)
  assert.equal(current.timers.length, 0)
})

test('2 opt-out off stops the timer body: no script, no fetch, no offer', async () => {
  const w = world({ check: withRepo('PLUGIN_BEHIND') })
  await checkNow(w.host as never, { update_check: 'off' })
  assert.equal(w.runs.length, 0)
  assert.equal(w.fetches.length, 0)
  assert.equal(w.offers.length, 0)
})

test('3 opt-out offline skips the fetch and still runs check', async () => {
  const w = world({ check: withRepo('PLUGIN_BEHIND') })
  await checkNow(w.host as never, { update_check: 'offline' })
  assert.equal(w.fetches.length, 0)
  assert.equal(checkRuns(w).length, 1)
  assert.equal(lastOffer(w)?.verdict, 'PLUGIN_BEHIND')
})

test('4 a fresh cache skips the fetch and feeds its latest to the second check', async () => {
  const w = world({
    store: { [CACHE_KEY]: { checkedAt: NOW - 1000, latest: '1.0.9', etag: 'e1' } },
    check: withRepo('PLUGIN_BEHIND'),
  })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.equal(w.fetches.length, 0)
  assert.equal(checkRuns(w).length, 2)
  assert.ok(checkRuns(w)[1]!.includes('--latest'))
})

test('5 a stale cache fetches with If-None-Match and stores the result', async () => {
  const w = world({
    store: { [CACHE_KEY]: { checkedAt: NOW - CACHE_TTL_MS - 1, latest: '1.0.7', etag: 'e1' } },
    check: withRepo('PLUGIN_BEHIND'),
  })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.equal(w.fetches.length, 1)
  assert.equal(w.fetches[0]!.url, 'https://api.github.com/repos/gabgoss/planwise/releases?per_page=30')
  assert.equal(w.fetches[0]!.init.headers?.['if-none-match'], 'e1')
  assert.deepEqual(w.store.get(CACHE_KEY), { checkedAt: NOW, latest: '1.0.9', etag: 'W/"new"' })
})

test('6 a 304 keeps the cached latest and etag and re-dates the cache', async () => {
  const w = world({
    store: { [CACHE_KEY]: { checkedAt: NOW - CACHE_TTL_MS - 1, latest: '1.0.9', etag: 'e1' } },
    fetch: async () => ({ status: 304, ok: false, text: '', headers: {} }),
    check: withRepo('PLUGIN_BEHIND'),
  })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.deepEqual(w.store.get(CACHE_KEY), { checkedAt: NOW, latest: '1.0.9', etag: 'e1' })
  assert.equal(checkRuns(w).length, 2)
})

test('7 a fetch failure keeps the cache and still runs the script', async () => {
  const stale = { checkedAt: NOW - CACHE_TTL_MS - 1, latest: '1.0.7', etag: 'e1' }
  const w = world({
    store: { [CACHE_KEY]: stale },
    fetch: async () => Promise.reject(new Error('offline')),
    check: withRepo('PLUGIN_BEHIND'),
  })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.deepEqual(w.store.get(CACHE_KEY), stale)
  assert.equal(w.storeSets.filter((s) => s.key === CACHE_KEY).length, 0)
  assert.ok(checkRuns(w).length >= 1)
  assert.ok(w.logs.some((l) => l.to === 'debug' && l.text.includes('release fetch failed')))
})

test('8 a check result with repo null skips the fetch', async () => {
  const w = world({ check: () => ({ verdict: 'CURRENT', repo: null }) })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.equal(w.fetches.length, 0)
  assert.equal(checkRuns(w).length, 1)
})

test('9 the marker with PROJECT_BEHIND runs the skill with upgrade args and sets no offer', async () => {
  const marker = { target: '1.0.8', writtenAt: 5 }
  const w = world({ store: { [PENDING_KEY]: { [SLASHED]: marker } }, check: () => ({ verdict: 'PROJECT_BEHIND', repo: null, pin: '1.0.5' }) })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.deepEqual(w.commands, [{ command: 'planwise:planwise', args: 'upgrade' }])
  assert.equal(lastOffer(w), null)
  // The entry equals the running version, so it is not stale and survives.
  assert.equal(w.storeSets.filter((s) => s.key === PENDING_KEY).length, 0)
})

test('10 the marker with CURRENT clears the marker, and an older target is cleared as stale', async () => {
  const equal = world({ store: { [PENDING_KEY]: { [SLASHED]: { target: '1.0.8', writtenAt: 5 } } }, check: () => ({ verdict: 'CURRENT', repo: null }) })
  await checkNow(equal.host as never, { update_check: 'on' })
  assert.deepEqual(equal.store.get(PENDING_KEY), {})
  assert.equal(equal.commands.length, 0)

  const old = world({ store: { [PENDING_KEY]: { [SLASHED]: { target: '1.0.5', writtenAt: 5 } } }, check: () => ({ verdict: 'PROJECT_BEHIND', repo: null, pin: '1.0.4' }) })
  await checkNow(old.host as never, { update_check: 'on' })
  assert.deepEqual(old.store.get(PENDING_KEY), {})
  assert.equal(old.commands.length, 0)
  assert.equal(lastOffer(old)?.verdict, 'PROJECT_BEHIND')
})

test('11 with no marker for this project, PROJECT_BEHIND sets the offer and runs nothing', async () => {
  const w = world({ store: { [PENDING_KEY]: { 'C:/other/project': { target: '1.0.8', writtenAt: 5 } } }, check: () => ({ verdict: 'PROJECT_BEHIND', repo: null, pin: '1.0.5' }) })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.equal(w.commands.length, 0)
  assert.equal(lastOffer(w)?.verdict, 'PROJECT_BEHIND')
})

test('12 the marker lives in the store under pendingUpgrade, and no script call gets --data-dir', async () => {
  const w = world({
    update: { exitCode: 0, stdout: JSON.stringify({ result: 'UPDATED', installed: '1.0.9' }) + '\n' },
    check: () => ({ verdict: 'CURRENT', repo: null }),
  })
  w.setOffer({ verdict: 'PLUGIN_BEHIND', running: '1.0.7', installed: '1.0.7', latest: '1.0.9', pin: null, confirmCommand: null, declaredCommand: null })
  await pressUpdateNow(w.host as never)
  assert.equal(PENDING_KEY, 'pendingUpgrade')
  const written = w.store.get(PENDING_KEY) as Record<string, { target: string }>
  assert.equal(written[SLASHED]?.target, '1.0.9')
  assert.equal(lastOffer(w)?.verdict, 'RESTART')
  await checkNow(w.host as never, { update_check: 'off' })
  const w2 = world({ check: () => ({ verdict: 'CURRENT' }) })
  await checkNow(w2.host as never, { update_check: 'on' })
  for (const argv of [...w.runs, ...w2.runs]) assert.ok(!argv.includes('--data-dir'))
})

test('13 a rejected auto-upgrade run keeps the marker, logs, and sets the PROJECT_BEHIND offer', async () => {
  const marker = { target: '1.0.8', writtenAt: 5 }
  const w = world({
    store: { [PENDING_KEY]: { [SLASHED]: marker } },
    check: () => ({ verdict: 'PROJECT_BEHIND', repo: null, pin: '1.0.5' }),
    runCommand: async () => Promise.reject(new Error('no command named /planwise:planwise in this session')),
  })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.equal(w.commands.length, 1)
  assert.deepEqual((w.store.get(PENDING_KEY) as Record<string, unknown>)[SLASHED], marker)
  assert.equal(lastOffer(w)?.verdict, 'PROJECT_BEHIND')
  assert.ok(w.logs.some((l) => l.to === 'debug' && l.text.includes('auto-upgrade rejected')))
})

test('15 a refused update shows the declared command and the terminal command, and writes no marker', async () => {
  // The script's report for a marketplace-declared command that needs a person to accept it.
  const refusal = { result: 'NEEDS_CONFIRM', command: 'python', retry: 'claude plugin update planwise@planwise-marketplace --scope project' }
  const w = world({
    update: { exitCode: 3, stdout: JSON.stringify(refusal) + '\n' },
    check: () => ({ verdict: 'CURRENT', repo: null }),
  })
  const offer = { verdict: 'PLUGIN_BEHIND', running: '1.0.7', installed: '1.0.7', latest: '1.0.9', pin: null, confirmCommand: null, declaredCommand: null }
  w.setOffer(offer)
  await pressUpdateNow(w.host as never)
  const shown = lastOffer(w) as typeof offer
  assert.equal(shown.verdict, 'NEEDS_CONFIRM')
  assert.equal(shown.declaredCommand, 'python')
  assert.equal(shown.confirmCommand, refusal.retry)
  assert.equal(w.storeSets.filter((s) => s.key === PENDING_KEY).length, 0)
  const lines = cardLines(shown) as string[]
  assert.ok(lines[0]!.includes('python') && lines[0]!.includes('1.0.9'))
  assert.equal(lines[1], refusal.retry)
  // No update button remains, because the CLI ignores acceptance inside a Claude Code session.
  assert.deepEqual(buttonsOf('NEEDS_CONFIRM'), { later: false, now: null })
})

test('15b exit 3 without a readable NEEDS_CONFIRM result is a failed update and leaves the offer alone', async () => {
  const w = world({ update: { exitCode: 3, stdout: 'not json\n' }, check: () => ({ verdict: 'CURRENT', repo: null }) })
  w.setOffer({ verdict: 'PLUGIN_BEHIND', running: '1.0.7', installed: '1.0.7', latest: '1.0.9', pin: null, confirmCommand: null, declaredCommand: null })
  await pressUpdateNow(w.host as never)
  assert.equal(w.offers.length, 0)
  assert.ok(w.logs.some((l) => l.to === 'transcript' && l.text.includes('plugin update failed (exit 3)')))
})

test('16 a pending entry whose root no longer exists is pruned on the next check', async () => {
  const marker = { target: '1.0.8', writtenAt: 5 }
  // PROJECT_BEHIND keeps this project's own entry (case 9), so the store shows only the prune.
  const w = world({ store: { [PENDING_KEY]: { [SLASHED]: marker, 'C:/gone/wt': marker } }, check: () => ({ verdict: 'PROJECT_BEHIND', repo: null, pin: '1.0.5' }) })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.deepEqual(w.store.get(PENDING_KEY), { [SLASHED]: marker })
  assert.equal(w.storeSets.filter((s) => s.key === PENDING_KEY).length, 1)
})

test('17 a worktree session finds the marker stored under its main root and runs the upgrade', async () => {
  const marker = { target: '1.0.8', writtenAt: 5 }
  const w = world({
    store: { [PENDING_KEY]: { [MAIN]: marker } },
    check: () => ({ verdict: 'PROJECT_BEHIND', repo: null, pin: '1.0.5', main_root: MAIN }),
  })
  await checkNow(w.host as never, { update_check: 'on' })
  assert.deepEqual(w.commands, [{ command: 'planwise:planwise', args: 'upgrade' }])
  assert.equal(lastOffer(w), null)
})

test('18 a press from a worktree writes the marker under main_root', async () => {
  const w = world({
    update: { exitCode: 0, stdout: JSON.stringify({ result: 'UPDATED', installed: '1.0.9', main_root: MAIN }) + '\n' },
    check: () => ({ verdict: 'CURRENT', repo: null }),
  })
  w.setOffer({ verdict: 'PLUGIN_BEHIND', running: '1.0.7', installed: '1.0.7', latest: '1.0.9', pin: null, confirmCommand: null, declaredCommand: null })
  await pressUpdateNow(w.host as never)
  const written = w.store.get(PENDING_KEY) as Record<string, { target: string }>
  assert.equal(written[MAIN]?.target, '1.0.9')
  assert.equal(written[SLASHED], undefined)
})

test('19 the RESTART card and marker name the version the script installed, not latest', async () => {
  const w = world({
    update: { exitCode: 0, stdout: JSON.stringify({ result: 'UPDATED', installed: '1.0.8' }) + '\n' },
    check: () => ({ verdict: 'CURRENT', repo: null }),
  })
  w.setOffer({ verdict: 'PLUGIN_BEHIND', running: '1.0.7', installed: '1.0.7', latest: '1.0.9', pin: null, confirmCommand: null, declaredCommand: null })
  await pressUpdateNow(w.host as never)
  const written = w.store.get(PENDING_KEY) as Record<string, { target: string }>
  assert.equal(written[SLASHED]?.target, '1.0.8')
  const shown = lastOffer(w) as { verdict: string; installed: string }
  assert.equal(shown.verdict, 'RESTART')
  assert.equal(shown.installed, '1.0.8')
  assert.ok((cardLines(shown) as string[])[0]!.includes('Planwise 1.0.8 is installed'))
})

test('20 a no-op update logs the terminal command and keeps the PLUGIN_BEHIND offer', async () => {
  const report = { result: 'FAILED', detail: 'the update finished but planwise is still 1.0.7', retry: 'claude plugin marketplace update planwise-marketplace' }
  const w = world({ update: { exitCode: 1, stdout: JSON.stringify(report) + '\n' }, check: () => ({ verdict: 'CURRENT', repo: null }) })
  w.setOffer({ verdict: 'PLUGIN_BEHIND', running: '1.0.7', installed: '1.0.7', latest: '1.0.9', pin: null, confirmCommand: null, declaredCommand: null })
  await pressUpdateNow(w.host as never)
  assert.equal(w.offers.length, 0)
  assert.equal(w.storeSets.filter((s) => s.key === PENDING_KEY).length, 0)
  const line = w.logs.find((l) => l.to === 'transcript' && l.text.includes('plugin update failed (exit 1)'))
  assert.ok(line !== undefined && line.text.endsWith('Run this in a terminal: ' + report.retry))
})

test('22 a run stopped late is never re-run with the next python; a failed start still moves on', async () => {
  const realNow = Date.now
  let clock = 0
  Date.now = () => clock
  try {
    const late: (readonly string[])[] = []
    const lateHost = {
      pluginRoot: () => 'C:/plugins/planwise',
      uiLog: () => undefined,
      run: async (argv: readonly string[]) => {
        late.push(argv)
        clock += 700_000 // the update ran until its timeout, and may have done part of its work
        throw new Error('timed out')
      },
    }
    const stopped = await runScript(lateHost as never, ['update'], 720_000)
    assert.equal(late.length, 1)
    assert.equal(stopped?.exitCode, -1)
    assert.ok(stopped?.stderr.includes('update_check.py update stopped: '))

    const early: (readonly string[])[] = []
    const earlyHost = { ...lateHost, run: async (argv: readonly string[]) => (early.push(argv), Promise.reject(new Error('ENOENT'))) }
    assert.equal(await runScript(earlyHost as never, ['check'], 30_000), null)
    assert.ok(early.length > 1)
  } finally {
    Date.now = realNow
  }
})

test('21 Update Now passes the offer latest, so the script can confirm the marketplace clone', async () => {
  const w = world({ update: { exitCode: 0, stdout: JSON.stringify({ result: 'UPDATED', installed: '1.0.9' }) + '\n' }, check: () => ({ verdict: 'CURRENT', repo: null }) })
  w.setOffer({ verdict: 'PLUGIN_BEHIND', running: '1.0.7', installed: '1.0.7', latest: '1.0.9', pin: null, confirmCommand: null, declaredCommand: null })
  await pressUpdateNow(w.host as never)
  const updateRun = w.runs.find((a) => a.includes('update'))!
  assert.deepEqual(updateRun.slice(updateRun.indexOf('--latest')), ['--latest', '1.0.9'])
})

test('14 an unset update_check behaves as on: a stale cache fetches', async () => {
  const w = world({ check: withRepo('PLUGIN_BEHIND') })
  await checkNow(w.host as never, {})
  assert.equal(w.fetches.length, 1)
  assert.equal(checkRuns(w).length, 2)
  assert.equal(lastOffer(w)?.verdict, 'PLUGIN_BEHIND')
})
