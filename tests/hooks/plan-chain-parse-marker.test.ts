import { test } from 'node:test'
import assert from 'node:assert/strict'
import { parseChainMarker } from '../../plugins/planwise/hooks/plan-chain/parse-marker.ts'

const line = (run: string, seq: number, stage: string, state: string): string =>
  `PLANWISE PLAN CHAIN: run=${run} seq=${seq} stage=${stage} state=${state}`

const STATE = 'C:/work/planwise/Plans/Plan-Chains/20261212-131105.json'

test('parseChainMarker: a marker on the final line yields its four fields', () => {
  const m = parseChainMarker('Sprint 1 is authored.\n' + line('20261212-131105', 3, 'author', STATE))
  assert.deepEqual(m, { runId: '20261212-131105', seq: 3, stage: 'author', statePath: STATE })
})

test('parseChainMarker: every stage parses', () => {
  for (const stage of ['design', 'author', 'review', 'fix', 'close', 'done', 'stopped']) {
    assert.equal(parseChainMarker(line('c1', 1, stage, STATE))?.stage, stage)
  }
})

test('parseChainMarker: blank lines after the marker do not hide it', () => {
  const m = parseChainMarker(line('c1', 0, 'design', STATE) + '\n\n   \n')
  assert.equal(m?.stage, 'design')
  assert.equal(m?.seq, 0)
})

test('parseChainMarker: a CRLF answer parses and the state path keeps no carriage return', () => {
  const m = parseChainMarker('Done.\r\n' + line('c1', 2, 'review', STATE) + '\r\n')
  assert.equal(m?.stage, 'review')
  assert.equal(m?.statePath, STATE)
})

test('parseChainMarker: a marker above another final line returns null', () => {
  assert.equal(parseChainMarker(line('c1', 1, 'author', STATE) + '\nThat is all for this sprint.'), null)
})

test('parseChainMarker: a quoted chain marker above an auto-run marker returns null', () => {
  const auto = 'PLANWISE AUTO RUN: run=r1 seq=1 phase=run state=C:/work/planwise/Plans/Auto-Runs/r1.json'
  assert.equal(parseChainMarker('> ' + line('c1', 4, 'review', STATE) + '\n' + auto), null)
  assert.equal(parseChainMarker(line('c1', 4, 'review', STATE) + '\n' + auto), null)
})

test('parseChainMarker: a quoted marker alone on the final line returns null', () => {
  assert.equal(parseChainMarker('> ' + line('c1', 1, 'author', STATE)), null)
})

test('parseChainMarker: no marker and an empty answer return null', () => {
  assert.equal(parseChainMarker('Plan built.'), null)
  assert.equal(parseChainMarker(''), null)
})

test('parseChainMarker: a paraphrase returns null', () => {
  assert.equal(parseChainMarker('Plan chain finished: run=c1 seq=1 stage=author state=a.json'), null)
})

test('parseChainMarker: an unknown stage returns null', () => {
  assert.equal(parseChainMarker(line('c1', 1, 'paused', STATE)), null)
})

test('parseChainMarker: a seq that is not a number returns null', () => {
  assert.equal(parseChainMarker(line('c1', 1, 'author', STATE).replace('seq=1', 'seq=x')), null)
})

test('parseChainMarker: a Windows path with spaces survives in state=', () => {
  const state = 'C:/Users/Some User/My Project/planwise/Plans/Plan-Chains/c 1.json'
  assert.equal(parseChainMarker(line('c1', 3, 'stopped', state))?.statePath, state)
})
