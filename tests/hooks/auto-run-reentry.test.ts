import { test } from 'node:test'
import assert from 'node:assert/strict'
import { autoReentryArgs, backlogReentryArgs, isSafeId } from '../../plugins/planwise/hooks/auto-run/reentry.ts'

test('isSafeId: letters, digits, dot, underscore and dash pass', () => {
  assert.equal(isSafeId('20261207-101500'), true)
  assert.equal(isSafeId('run_1.a-b'), true)
})

test('isSafeId: an id with a space is refused', () => {
  assert.equal(isSafeId('run 1'), false)
})

test('isSafeId: an empty id and a shell metacharacter are refused', () => {
  assert.equal(isSafeId(''), false)
  assert.equal(isSafeId('r1;rm'), false)
  assert.equal(isSafeId('r1\nx'), false)
  assert.equal(isSafeId('$(x)'), false)
})

test('autoReentryArgs: a safe id fills the run template', () => {
  assert.equal(autoReentryArgs('r1'), 'run --auto-resume r1')
})

test('autoReentryArgs: an unsafe id returns null and never throws', () => {
  assert.equal(autoReentryArgs('r 1'), null)
  assert.equal(autoReentryArgs(''), null)
})

test('backlogReentryArgs: a safe id fills the loop template', () => {
  assert.equal(backlogReentryArgs('l1'), 'backlog --loop-resume l1')
})

test('backlogReentryArgs: an unsafe id returns null', () => {
  assert.equal(backlogReentryArgs('l 1'), null)
  assert.equal(backlogReentryArgs('a&b'), null)
})
