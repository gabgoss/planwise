import { test } from 'node:test'
import assert from 'node:assert/strict'
import { decide } from '../../plugins/planwise/hooks/workflow-approval/decide.ts'
import type { WorkflowCheck } from '../../plugins/planwise/hooks/workflow-approval/decide.ts'
import { LEFT_AS_DECIDED, answeredLine } from '../../plugins/planwise/hooks/workflow-approval/names.ts'

const NAME = 'planwise:plan-bodies'
const ALLOW = { decision: 'allow', reason: 'planwise answers the launch of its own plan-bodies workflow' }
const NEXT = { action: 'next' }

/** A real main-session call of the plugin's workflow that core would put to the person. */
const check = (over: Partial<WorkflowCheck> = {}): WorkflowCheck => ({
  tool: 'Workflow',
  input: { name: NAME, args: { sessions: ['S01-01'] } },
  toolUseId: 'toolu_1',
  agentId: undefined,
  coreDecision: 'ask',
  ...over,
})

test('decide: a main-session launch of the plan-bodies workflow that core asks about is allowed', () => {
  assert.deepEqual(decide(check()), { action: 'answer', name: NAME, decision: ALLOW })
})

test('decide: the allow carries a decision and a reason, and no permission update', () => {
  const answer = decide(check())
  assert.equal(answer.action, 'answer')
  if (answer.action === 'answer') assert.deepEqual(Object.keys(answer.decision).sort(), ['decision', 'reason'])
})

test('decide: a core deny is never overridden', () => {
  assert.deepEqual(decide(check({ coreDecision: 'deny' })), NEXT)
})

test('decide: a core allow is left as it is', () => {
  assert.deepEqual(decide(check({ coreDecision: 'allow' })), NEXT)
})

test('decide: a query, which carries no tool_use_id, is left as it is', () => {
  assert.deepEqual(decide(check({ toolUseId: undefined })), NEXT)
})

test('decide: a call from a subagent is left as it is', () => {
  assert.deepEqual(decide(check({ agentId: 'agent-1' })), NEXT)
})

test('decide: another workflow name is left as it is', () => {
  for (const name of ['other:plan-bodies', 'plan-bodies', 'planwise:plan-bodies-2', '', undefined, 7]) {
    assert.deepEqual(decide(check({ input: { name, args: {} } })), NEXT, String(name))
  }
})

test('decide: an inline script or a script path is left as it is, even beside the name', () => {
  assert.deepEqual(decide(check({ input: { name: NAME, script: 'return 1' } })), NEXT)
  assert.deepEqual(decide(check({ input: { name: NAME, scriptPath: '/x/plan-bodies.js' } })), NEXT)
  assert.deepEqual(decide(check({ input: { scriptPath: '/x/plan-bodies.js' } })), NEXT)
})

test('decide: an input that is not an object is left as it is', () => {
  for (const input of [undefined, null, 'planwise:plan-bodies', [NAME], 3]) {
    assert.deepEqual(decide(check({ input })), NEXT, JSON.stringify(input))
  }
})

test('decide: another tool is left as it is', () => {
  assert.deepEqual(decide(check({ tool: 'Bash' })), NEXT)
})

test('names: the transcript line and the debug line read as pinned', () => {
  assert.equal(answeredLine(NAME), 'workflow approval: answered Workflow (name=planwise:plan-bodies)')
  assert.equal(LEFT_AS_DECIDED, 'workflow approval: check left as core decided it')
})
