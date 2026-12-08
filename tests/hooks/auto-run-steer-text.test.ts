import { test } from 'node:test'
import assert from 'node:assert/strict'
import { autoSteerText } from '../../plugins/planwise/hooks/auto-run/steer-text.ts'

const text = autoSteerText({
  runId: 'r1',
  statePath: 'planwise/Plans/AutoRun/runs/r1.json',
  args: 'run --auto-resume r1',
  closed: 'session S02-01',
})

test('autoSteerText: keeps the run id and the state path', () => {
  assert.ok(text.includes('The auto run id: r1.'))
  assert.ok(text.includes('The state file path: planwise/Plans/AutoRun/runs/r1.json.'))
})

test('autoSteerText: keeps the re-entry line as a /planwise command', () => {
  assert.ok(text.includes('/planwise run --auto-resume r1'))
})

test('autoSteerText: names what just closed and asks for its outcome', () => {
  assert.ok(text.includes('What just closed: session S02-01, and its outcome.'))
})

test('autoSteerText: holds six lines and says what to drop', () => {
  assert.equal(text.split('\n').length, 6)
  assert.ok(text.includes('Drop task-runner output'))
})

test('autoSteerText: the backlog re-entry args reach the text unchanged', () => {
  const t = autoSteerText({ runId: 'r1', statePath: 's.json', args: 'backlog --loop-resume l1', closed: 'item 412' })
  assert.ok(t.includes('/planwise backlog --loop-resume l1.'))
})
