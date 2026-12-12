import { test } from 'node:test'
import assert from 'node:assert/strict'
import { chainSteerText } from '../../plugins/planwise/hooks/plan-chain/steer-text.ts'

const STATE = 'C:/work/planwise/Plans/Plan-Chains/c1.json'

const text = chainSteerText({
  runId: 'c1',
  statePath: STATE,
  stage: 'author',
  args: 'plan --auto-resume c1',
  closed: 'sprint 1 authoring',
})

test('chainSteerText: keeps the chain id and the state path', () => {
  assert.ok(text.includes('The plan chain id: c1.'))
  assert.ok(text.includes('The chain state file path: ' + STATE + '.'))
})

test('chainSteerText: keeps the next stage', () => {
  assert.ok(text.includes('The next stage: author.'))
})

test('chainSteerText: keeps the re-entry line as a /planwise command', () => {
  assert.ok(text.includes('/planwise plan --auto-resume c1.'))
})

test('chainSteerText: names what just closed and asks for its outcome', () => {
  assert.ok(text.includes('What just closed: sprint 1 authoring, and its outcome.'))
})

test('chainSteerText: holds seven lines and says what to drop', () => {
  assert.equal(text.split('\n').length, 7)
  assert.ok(text.includes('Drop task-runner output'))
})

test('chainSteerText: the review re-entry args reach the text unchanged', () => {
  const t = chainSteerText({ runId: 'c1', statePath: STATE, stage: 'review', args: 'review --chain ' + STATE, closed: 'the final boundary' })
  assert.ok(t.includes('/planwise review --chain ' + STATE + '.'))
})
