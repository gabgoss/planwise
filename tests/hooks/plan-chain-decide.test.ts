import { test } from 'node:test'
import assert from 'node:assert/strict'
import { chainKeyOf, chainLaunchOf, checkChainState, decideChain, gateDecision, planModeLaunchOf } from '../../plugins/planwise/hooks/plan-chain/decide.ts'
import type { ChainGate } from '../../plugins/planwise/hooks/plan-chain/decide.ts'
import type { ChainMarker } from '../../plugins/planwise/hooks/plan-chain/parse-marker.ts'

// A literal copy of the state file `plan_chain.py --init --input prompt --mode unattended` wrote
// in a scratch folder. Re-copy it when the script changes the file it writes.
const REAL_STATE = `{
  "schema_version": 1,
  "run_id": "20261212-131105",
  "created": "2026-12-12T13:11:05-06:00",
  "seq": 1,
  "stage": "design",
  "mode": "unattended",
  "chain": {
    "run": false,
    "review": true
  },
  "input": "prompt",
  "plan": null,
  "design": null,
  "gate": {
    "kind": "tokens",
    "limit": 400000
  },
  "sprints": {},
  "review": null,
  "handoff": null,
  "stop": null,
  "history": [
    {
      "at": "2026-12-12T13:11:05-06:00",
      "event": "init",
      "detail": "input prompt, mode unattended"
    }
  ]
}
`

const marker = (over: Partial<ChainMarker> = {}): ChainMarker => ({
  runId: '20261212-131105',
  seq: 1,
  stage: 'design',
  statePath: 'C:/work/planwise/Plans/Plan-Chains/20261212-131105.json',
  ...over,
})

const input = (over: Record<string, unknown> = {}) => ({
  marker: marker() as ChainMarker | null,
  lastKey: null as string | null,
  turnRunning: false,
  pendingQuestion: false,
  ...over,
})

const state = (over: Record<string, unknown> = {}): string => JSON.stringify({ ...JSON.parse(REAL_STATE), ...over })

test('chainKeyOf: the key joins run id and seq', () => {
  assert.equal(chainKeyOf(marker()), 'chain:20261212-131105:1')
})

test('decideChain: no marker is none', () => {
  assert.deepEqual(decideChain(input({ marker: null })), { action: 'none', reason: 'no-marker' })
})

test('decideChain: each live stage reenters', () => {
  for (const stage of ['design', 'author', 'review', 'fix', 'close'] as const) {
    assert.deepEqual(decideChain(input({ marker: marker({ stage }) })), { action: 'reenter', reason: 'ok' })
  }
})

test('decideChain: done and stopped end the chain', () => {
  assert.deepEqual(decideChain(input({ marker: marker({ stage: 'done' }) })), { action: 'none', reason: 'chain-ended' })
  assert.deepEqual(decideChain(input({ marker: marker({ stage: 'stopped' }) })), { action: 'none', reason: 'chain-ended' })
})

test('decideChain: the latched key is none', () => {
  assert.deepEqual(decideChain(input({ lastKey: 'chain:20261212-131105:1' })), { action: 'none', reason: 'already-latched' })
})

test('decideChain: seq plus one is not latched', () => {
  const m = marker({ seq: 2 })
  assert.deepEqual(decideChain(input({ marker: m, lastKey: 'chain:20261212-131105:1' })), { action: 'reenter', reason: 'ok' })
})

test('decideChain: an auto-run latch key of the same id is not the chain latch', () => {
  assert.equal(decideChain(input({ lastKey: 'auto:20261212-131105:1' })).action, 'reenter')
})

test('decideChain: a running turn defers, and so does a pending question', () => {
  assert.deepEqual(decideChain(input({ turnRunning: true })), { action: 'defer', reason: 'turn-running' })
  assert.deepEqual(decideChain(input({ pendingQuestion: true })), { action: 'defer', reason: 'pending-question' })
})

test('decideChain: the latch wins over a running turn', () => {
  assert.equal(decideChain(input({ lastKey: 'chain:20261212-131105:1', turnRunning: true })).action, 'none')
})

test('checkChainState: the real state file passes and yields stage, mode and gate', () => {
  assert.deepEqual(checkChainState(REAL_STATE, marker()), {
    stage: 'design',
    mode: 'unattended',
    gate: { kind: 'tokens', limit: 400000 },
  })
})

test('checkChainState: text that is not JSON, or JSON that is not an object, returns null', () => {
  assert.equal(checkChainState('{not json', marker()), null)
  assert.equal(checkChainState('', marker()), null)
  assert.equal(checkChainState('[1,2]', marker()), null)
  assert.equal(checkChainState('null', marker()), null)
})

test('checkChainState: a different run id returns null', () => {
  assert.equal(checkChainState(state({ run_id: '20261212-131106' }), marker()), null)
})

test('checkChainState: a set stop key returns null, whatever its literal', () => {
  for (const reason of ['build-failed', 'critical-question', 'review-needs-user', 'other']) {
    const stop = { reason, detail: 'x', action: 'stop', from: 'design', at: '2026-12-12T13:12:00-06:00' }
    assert.equal(checkChainState(state({ stop }), marker()), null)
  }
})

test('checkChainState: a stage that differs from the marker returns null', () => {
  assert.equal(checkChainState(state({ stage: 'author' }), marker()), null)
  assert.equal(checkChainState(REAL_STATE, marker({ stage: 'author' })), null)
})

test('checkChainState: a seq that differs from the marker returns null', () => {
  assert.equal(checkChainState(state({ seq: 2 }), marker()), null)
  assert.equal(checkChainState(state({ seq: '1' }), marker()), null)
})

test('checkChainState: known-bad arm, a hand-built state with assumed key names returns null', () => {
  const assumed = JSON.stringify({ run: '20261212-131105', seq: 1, stage: 'design', mode: 'unattended', gate: null, stop: null })
  assert.equal(checkChainState(assumed, marker()), null)
})

test('checkChainState: an always gate and an unknown gate shape come back as read', () => {
  assert.deepEqual(checkChainState(state({ gate: { kind: 'always', limit: null } }), marker())?.gate, { kind: 'always', limit: null })
  assert.equal(checkChainState(state({ gate: { kind: 'sometimes', limit: 5 } }), marker())?.gate, null)
  assert.equal(checkChainState(state({ mode: 'robot' }), marker())?.mode, null)
})

const tokensGate: ChainGate = { kind: 'tokens', limit: 400000 }

test('gateDecision: a tokens gate compacts at the limit', () => {
  assert.deepEqual(gateDecision(tokensGate, 400000), { compact: true, reason: 'at-limit' })
  assert.deepEqual(gateDecision(tokensGate, 400001), { compact: true, reason: 'at-limit' })
})

test('gateDecision: a tokens gate skips the compaction below the limit', () => {
  assert.deepEqual(gateDecision(tokensGate, 399999), { compact: false, reason: 'below-limit' })
})

test('gateDecision: a null usage reading compacts', () => {
  assert.deepEqual(gateDecision(tokensGate, null), { compact: true, reason: 'usage-failed' })
  assert.deepEqual(gateDecision(tokensGate, Number.NaN), { compact: true, reason: 'usage-failed' })
})

test('gateDecision: an always gate compacts whatever the reading', () => {
  assert.deepEqual(gateDecision({ kind: 'always', limit: null }, 10), { compact: true, reason: 'always' })
  assert.deepEqual(gateDecision({ kind: 'always', limit: null }, null), { compact: true, reason: 'always' })
})

test('gateDecision: a missing gate and a tokens gate with no limit compact', () => {
  assert.deepEqual(gateDecision(null, 10), { compact: true, reason: 'no-gate' })
  assert.deepEqual(gateDecision({ kind: 'tokens', limit: null }, 10), { compact: true, reason: 'no-limit' })
})

test('chainLaunchOf: the prompts that enter a chain, and those that do not', () => {
  const start = (file: string | null = null) => ({ kind: 'start', file, chain: null })
  const resume = (chain: string) => ({ kind: 'resume', file: null, chain })
  const cases: [unknown, unknown][] = [
    ['/planwise:planwise plan Add a word-count helper', start()],
    ['/planwise plan # Design\n\nA heading line.', start()],
    ['/planwise plan docs/design.md', start('docs/design.md')],
    ['/planwise plan @DESIGN', start('DESIGN')],
    ['/planwise plan MyPlan', start('MyPlan')],
    ['/planwise plan --auto-resume 20261223-100000', resume('20261223-100000')],
    ['/planwise review --chain 20261223-100000', resume('20261223-100000')],
    ['/planwise:planwise review --chain C:/p/Plan-Chains/C1.json', resume('C:/p/Plan-Chains/C1.json')],
    ['/planwise review Plans/MyPlan', null],
    ['/planwise plan', null],
    ['/planwise plan --auto-resume', null],
    ['/planwise plan --scaffold ABC', null],
    ['/planwise plan --scaffold-per-sprint ABC', null],
    ['/planwise plan --meta Consolidate the API docs', null],
    ['/planwise plan Write a meta-plan for the API docs', null],
    ['/planwise plan Build it From Discovery outputs', null],
    ['/planwise planner Add a helper', null],
    ['/planwise backlog 12 13', null],
    ['run /planwise plan Add a helper', null],
    [undefined, null],
  ]
  for (const [text, want] of cases) assert.deepEqual(chainLaunchOf(text), want, String(text))
})

test('planModeLaunchOf: the flag counts as a whole word of a Standard plan prompt', () => {
  const cases: [unknown, boolean][] = [
    ['/planwise:planwise plan --plan-mode Add a helper', true],
    ['/planwise plan Add a helper --plan-mode', true],
    ['/planwise plan MyPlan --plan-mode', true],
    ['/planwise plan --plan-mode', true],
    ['/planwise plan Add a helper', false],
    ['/planwise plan --plan-modes Add a helper', false],
    ['/planwise plan --plan-mode --meta Consolidate the docs', false],
    ['/planwise plan --scaffold ABC --plan-mode', false],
    ['/planwise plan --plan-mode Add a scaffold command', true],
    ['/planwise plan --auto-resume C1 --plan-mode', false],
    ['/planwise run --plan-mode', false],
    ['please use --plan-mode', false],
    [undefined, false],
  ]
  // Twice: a global pattern that kept its position would answer the second pass differently.
  for (const [text, want] of [...cases, ...cases]) assert.equal(planModeLaunchOf(text), want, String(text))
})

test('chainLaunchOf: the plan-mode flag is no part of the input', () => {
  assert.deepEqual(chainLaunchOf('/planwise plan --plan-mode Add a helper'), { kind: 'start', file: null, chain: null })
  assert.deepEqual(chainLaunchOf('/planwise plan MyPlan --plan-mode'), { kind: 'start', file: 'MyPlan', chain: null })
  assert.equal(chainLaunchOf('/planwise plan --plan-mode'), null)
})
