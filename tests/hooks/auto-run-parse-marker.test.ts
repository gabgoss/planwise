import { test } from 'node:test'
import assert from 'node:assert/strict'
import { finalLine, parseAutoMarker } from '../../plugins/planwise/hooks/auto-run/parse-marker.ts'

const line = (run: string, seq: number, phase: string, state: string): string =>
  `PLANWISE AUTO RUN: run=${run} seq=${seq} phase=${phase} state=${state}`

const STATE = 'planwise/Plans/AutoRun/runs/r1.json'

test('parseAutoMarker: a marker on the final line yields its four fields', () => {
  const m = parseAutoMarker('Session closed.\n' + line('r1', 4, 'run', STATE))
  assert.deepEqual(m, { runId: 'r1', seq: 4, phase: 'run', statePath: STATE })
})

test('parseAutoMarker: blank lines after the marker do not hide it', () => {
  const m = parseAutoMarker(line('r1', 0, 'backlog', STATE) + '\n\n   \n')
  assert.equal(m?.phase, 'backlog')
  assert.equal(m?.seq, 0)
})

test('parseAutoMarker: a CRLF answer parses and the state path keeps no carriage return', () => {
  const m = parseAutoMarker('Done.\r\n' + line('r1', 2, 'done', STATE) + '\r\n')
  assert.equal(m?.phase, 'done')
  assert.equal(m?.statePath, STATE)
})

test('parseAutoMarker: a marker above another final line returns null', () => {
  assert.equal(parseAutoMarker(line('r1', 1, 'run', STATE) + '\nThat is all for this step.'), null)
})

test('parseAutoMarker: a quoted marker above a loop marker returns null', () => {
  const loop = 'BACKLOG LOOP: run=l1 done=412 remaining=3 state=planwise/Backlog/Backlog-Runs/a.json'
  assert.equal(parseAutoMarker('> ' + line('r1', 1, 'backlog', STATE) + '\n' + loop), null)
  assert.equal(parseAutoMarker(line('r1', 1, 'backlog', STATE) + '\n' + loop), null)
})

test('parseAutoMarker: a quoted marker alone on the final line returns null', () => {
  assert.equal(parseAutoMarker('> ' + line('r1', 1, 'run', STATE)), null)
})

test('parseAutoMarker: a marker inside a closed code fence returns null', () => {
  assert.equal(parseAutoMarker('```\n' + line('r1', 1, 'run', STATE) + '\n```'), null)
})

test('parseAutoMarker: no marker and an empty answer return null', () => {
  assert.equal(parseAutoMarker('Item closed.'), null)
  assert.equal(parseAutoMarker(''), null)
})

test('parseAutoMarker: a paraphrase returns null', () => {
  assert.equal(parseAutoMarker('Auto run finished: run=r1 seq=1 phase=run state=a.json'), null)
})

test('parseAutoMarker: an unknown phase returns null', () => {
  assert.equal(parseAutoMarker(line('r1', 1, 'paused', STATE)), null)
})

test('parseAutoMarker: a seq that is not a number returns null', () => {
  assert.equal(parseAutoMarker(line('r1', 1, 'run', STATE).replace('seq=1', 'seq=x')), null)
})

test('parseAutoMarker: a Windows path with spaces survives in state=', () => {
  const state = 'C:\\Users\\Some User\\My Project\\runs\\run 1.json'
  assert.equal(parseAutoMarker(line('r1', 3, 'stopped', state))?.statePath, state)
})

test('finalLine: returns the last non-blank line', () => {
  assert.equal(finalLine('a\nb\n\n  \n'), 'b')
  assert.equal(finalLine(''), '')
})
