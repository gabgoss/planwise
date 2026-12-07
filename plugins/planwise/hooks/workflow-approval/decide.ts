// Decides whether the module answers a Workflow permission check or leaves it as core decided it.
import { ALLOW_REASON, PLAN_BODIES_WORKFLOW } from './names.ts'

/** One Workflow check as the `tool.check` hook sees it, with core's own decision. */
export type WorkflowCheck = {
  tool: string
  input: unknown
  toolUseId: string | undefined
  agentId: string | undefined
  coreDecision: string
}

/** The allow as the engine takes it. It carries a decision and a reason, and no permission update. */
export type WorkflowDecision = { decision: 'allow'; reason: string }

export type WorkflowAnswer = { action: 'answer'; name: string; decision: WorkflowDecision } | { action: 'next' }

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)

/**
 * Answers only a real main-session call of the plugin's own named workflow that core would put to the person.
 * A deny, a query, a subagent's call, another workflow, an inline script and a script path all stay as they are.
 *
 * @param check the check and core's decision on it
 * @returns the allow to give, or `next` to keep core's decision
 */
export const decide = (check: WorkflowCheck): WorkflowAnswer => {
  if (check.tool !== 'Workflow' || check.coreDecision !== 'ask') return { action: 'next' }
  if (check.toolUseId === undefined || check.agentId !== undefined) return { action: 'next' }
  if (!isRecord(check.input) || check.input.name !== PLAN_BODIES_WORKFLOW) return { action: 'next' }
  if (check.input.script !== undefined || check.input.scriptPath !== undefined) return { action: 'next' }
  return { action: 'answer', name: PLAN_BODIES_WORKFLOW, decision: { decision: 'allow', reason: ALLOW_REASON } }
}
