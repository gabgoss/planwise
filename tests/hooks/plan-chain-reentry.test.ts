import { test } from 'node:test'
import assert from 'node:assert/strict'
import { chainReentryArgs, chainResumeCommand, isSafeStatePath } from '../../plugins/planwise/hooks/plan-chain/reentry.ts'

const ID = '20261212-131105'
const STATE = 'C:/work/planwise/Plans/Plan-Chains/20261212-131105.json'

test('chainReentryArgs: every live stage but review re-enters the plan by id', () => {
  for (const stage of ['design', 'author', 'fix', 'close'] as const) {
    assert.equal(chainReentryArgs(stage, ID, STATE), 'plan --auto-resume ' + ID)
  }
})

test('chainReentryArgs: review takes the state path', () => {
  assert.equal(chainReentryArgs('review', ID, STATE), 'review --chain ' + STATE)
})

test('chainReentryArgs: review falls back to the id for a state path with a space or empty', () => {
  assert.equal(chainReentryArgs('review', ID, 'C:/Users/Some User/p/c.json'), 'review --chain ' + ID)
  assert.equal(chainReentryArgs('review', ID, ''), 'review --chain ' + ID)
  assert.equal(chainReentryArgs('review', ID, 'C:/a"b.json'), 'review --chain ' + ID)
})

test('chainReentryArgs: review with an unsafe id returns null', () => {
  assert.equal(chainReentryArgs('review', 'c 1', STATE), null)
})

test('chainReentryArgs: each ended stage returns null', () => {
  assert.equal(chainReentryArgs('done', ID, STATE), null)
  assert.equal(chainReentryArgs('stopped', ID, STATE), null)
})

test('chainReentryArgs: an id with a space returns null and never throws', () => {
  assert.equal(chainReentryArgs('author', 'c 1', STATE), null)
  assert.equal(chainReentryArgs('design', '', STATE), null)
})

test('chainReentryArgs: a plan stage ignores a state path with a space', () => {
  assert.equal(chainReentryArgs('author', ID, 'C:/Users/Some User/p/c.json'), 'plan --auto-resume ' + ID)
})

test('isSafeStatePath: whitespace, quotes and the empty path are refused', () => {
  assert.equal(isSafeStatePath(STATE), true)
  assert.equal(isSafeStatePath(''), false)
  assert.equal(isSafeStatePath('a b.json'), false)
  assert.equal(isSafeStatePath("a'b.json"), false)
  assert.equal(isSafeStatePath('a\tb.json'), false)
})

test('chainResumeCommand: a safe id fills the resume template', () => {
  assert.equal(chainResumeCommand(ID), '/planwise plan --auto-resume ' + ID)
})

test('chainResumeCommand: an unsafe id returns null', () => {
  assert.equal(chainResumeCommand('c;1'), null)
})
