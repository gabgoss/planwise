import { test } from 'node:test'
import assert from 'node:assert/strict'
import { autoKeyOf, checkState, decideAuto, loopReturnOf } from '../../plugins/planwise/hooks/auto-run/decide.ts'
import type { AutoMarker } from '../../plugins/planwise/hooks/auto-run/parse-marker.ts'

const marker = (over: Partial<AutoMarker> = {}): AutoMarker => ({
  runId: 'r1',
  seq: 4,
  phase: 'run',
  statePath: 'a.json',
  ...over,
})

const input = (over: Record<string, unknown> = {}) => ({
  marker: marker() as AutoMarker | null,
  lastKey: null as string | null,
  turnRunning: false,
  pendingQuestion: false,
  ...over,
})

test('autoKeyOf: the key joins run id and seq', () => {
  assert.equal(autoKeyOf(marker()), 'auto:r1:4')
})

test('decideAuto: no marker is none', () => {
  assert.deepEqual(decideAuto(input({ marker: null })), { action: 'none', reason: 'no-marker' })
})

test('decideAuto: done and stopped end the run', () => {
  assert.deepEqual(decideAuto(input({ marker: marker({ phase: 'done' }) })), { action: 'none', reason: 'run-ended' })
  assert.deepEqual(decideAuto(input({ marker: marker({ phase: 'stopped' }) })), { action: 'none', reason: 'run-ended' })
})

test('decideAuto: the latched key is none', () => {
  assert.deepEqual(decideAuto(input({ lastKey: 'auto:r1:4' })), { action: 'none', reason: 'already-latched' })
})

test('decideAuto: seq plus one is not latched', () => {
  assert.deepEqual(decideAuto(input({ lastKey: 'auto:r1:3' })), { action: 'reenter', reason: 'ok' })
  assert.deepEqual(decideAuto(input({ marker: marker({ seq: 5 }), lastKey: 'auto:r1:4' })), { action: 'reenter', reason: 'ok' })
})

test('decideAuto: a different run id is not latched', () => {
  assert.deepEqual(decideAuto(input({ lastKey: 'auto:r2:4' })), { action: 'reenter', reason: 'ok' })
})

test('decideAuto: a running turn defers, and so does a pending question', () => {
  assert.deepEqual(decideAuto(input({ turnRunning: true })), { action: 'defer', reason: 'turn-running' })
  assert.deepEqual(decideAuto(input({ pendingQuestion: true })), { action: 'defer', reason: 'pending-question' })
})

test('decideAuto: the latch wins over a running turn', () => {
  assert.equal(decideAuto(input({ lastKey: 'auto:r1:4', turnRunning: true })).action, 'none')
})

test('decideAuto: both phases run and backlog reenter', () => {
  assert.equal(decideAuto(input()).action, 'reenter')
  assert.equal(decideAuto(input({ marker: marker({ phase: 'backlog' }) })).action, 'reenter')
})

const state = (over: Record<string, unknown> = {}): string =>
  JSON.stringify({ run_id: 'r1', ended: null, phase: 'run', seq: 4, current: { loop_run: 'l1' }, ...over })

test('checkState: a matching run state returns the run target', () => {
  assert.deepEqual(checkState(state(), marker()), { kind: 'run', runId: 'r1' })
})

test('checkState: a missing ended key counts as not ended', () => {
  const text = JSON.stringify({ run_id: 'r1', phase: 'run', seq: 4 })
  assert.deepEqual(checkState(text, marker()), { kind: 'run', runId: 'r1' })
})

test('checkState: a matching backlog state returns the loop run id', () => {
  const m = marker({ phase: 'backlog' })
  assert.deepEqual(checkState(state({ phase: 'backlog' }), m), { kind: 'backlog', runId: 'r1', loopRunId: 'l1' })
})

test('checkState: text that is not JSON returns null', () => {
  assert.equal(checkState('{not json', marker()), null)
  assert.equal(checkState('', marker()), null)
})

test('checkState: JSON that is not an object returns null', () => {
  assert.equal(checkState('[1,2]', marker()), null)
  assert.equal(checkState('"x"', marker()), null)
  assert.equal(checkState('null', marker()), null)
})

test('checkState: a different run_id returns null', () => {
  assert.equal(checkState(state({ run_id: 'r2' }), marker()), null)
})

test('checkState: an ended run returns null', () => {
  assert.equal(checkState(state({ ended: '2026-12-07T10:00:00Z' }), marker()), null)
})

test('checkState: a different phase returns null', () => {
  assert.equal(checkState(state({ phase: 'backlog' }), marker()), null)
  assert.equal(checkState(state(), marker({ phase: 'backlog' })), null)
})

test('checkState: a different seq returns null', () => {
  assert.equal(checkState(state({ seq: 5 }), marker()), null)
  assert.equal(checkState(state({ seq: '4' }), marker()), null)
})

test('checkState: a done or stopped marker returns null even when the file agrees', () => {
  assert.equal(checkState(state({ phase: 'done' }), marker({ phase: 'done' })), null)
})

test('checkState: a backlog phase without current.loop_run returns null', () => {
  const m = marker({ phase: 'backlog' })
  assert.equal(checkState(state({ phase: 'backlog', current: {} }), m), null)
  assert.equal(checkState(state({ phase: 'backlog', current: null }), m), null)
  assert.equal(checkState(state({ phase: 'backlog', current: undefined }), m), null)
})

test('checkState: a backlog phase with an unsafe or non-string loop_run returns null', () => {
  const m = marker({ phase: 'backlog' })
  assert.equal(checkState(state({ phase: 'backlog', current: { loop_run: 'a b' } }), m), null)
  assert.equal(checkState(state({ phase: 'backlog', current: { loop_run: '' } }), m), null)
  assert.equal(checkState(state({ phase: 'backlog', current: { loop_run: 7 } }), m), null)
})

const loopFile = (over: Record<string, unknown> = {}): string =>
  JSON.stringify({ run_id: 'l1', auto_run: 'r1', ...over })

test('loopReturnOf: a loop run file with the key returns the auto run id', () => {
  assert.equal(loopReturnOf(loopFile(), 'l1'), 'r1')
})

test('loopReturnOf: a loop run file without the key returns null', () => {
  assert.equal(loopReturnOf(JSON.stringify({ run_id: 'l1' }), 'l1'), null)
  assert.equal(loopReturnOf(loopFile({ auto_run: null }), 'l1'), null)
  assert.equal(loopReturnOf(loopFile({ auto_run: '' }), 'l1'), null)
  assert.equal(loopReturnOf(loopFile({ auto_run: 5 }), 'l1'), null)
})

test('loopReturnOf: a run_id that differs from the given id returns null', () => {
  assert.equal(loopReturnOf(loopFile({ run_id: 'l2' }), 'l1'), null)
})

test('loopReturnOf: text that does not parse returns null', () => {
  assert.equal(loopReturnOf('nope', 'l1'), null)
  assert.equal(loopReturnOf('[]', 'l1'), null)
})
