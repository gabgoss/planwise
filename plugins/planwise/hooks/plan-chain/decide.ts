// Pure decisions of the plan-chain module: the latch key, the turn decision,
// the state-file check and the token gate. Nothing here calls the engine, so node:test covers all of it.
// Every state key is read through CHAIN_STATE_KEYS or CHAIN_GATE_KEYS, never through a literal of its own.
import { CHAIN_GATE_KEYS, CHAIN_MODES, CHAIN_STATE_KEYS, ENDED_CHAIN_STAGES, GATE_ALWAYS, GATE_TOKENS } from './names.ts'
import type { ChainMode, ChainStage, GateKind } from './names.ts'
import type { ChainMarker } from './parse-marker.ts'

/**
 * The latch key of one plan-chain marker.
 *
 * @param marker the parsed marker
 * @returns `chain:<run>:<seq>`
 */
export const chainKeyOf = (marker: ChainMarker): string => 'chain:' + marker.runId + ':' + marker.seq

/** What `decideChain` reads. `lastKey` is the latch, compared with `chainKeyOf(marker)`. */
export type ChainDecideInput = {
  marker: ChainMarker | null
  lastKey: string | null
  turnRunning: boolean
  pendingQuestion: boolean
}

export type ChainDecideReason = 'no-marker' | 'chain-ended' | 'already-latched' | 'turn-running' | 'pending-question' | 'ok'

export type ChainDecision = {
  action: 'reenter' | 'defer' | 'none'
  reason: ChainDecideReason
}

/**
 * Pick the action for one completed turn that may carry a plan-chain marker.
 *
 * @param input the marker, the latch and the two liveness flags
 * @returns the action and the reason for it
 */
export const decideChain = (input: ChainDecideInput): ChainDecision => {
  const { marker } = input
  if (marker === null) return { action: 'none', reason: 'no-marker' }
  if (ENDED_CHAIN_STAGES.includes(marker.stage)) return { action: 'none', reason: 'chain-ended' }
  if (input.lastKey === chainKeyOf(marker)) return { action: 'none', reason: 'already-latched' }
  if (input.turnRunning) return { action: 'defer', reason: 'turn-running' }
  if (input.pendingQuestion) return { action: 'defer', reason: 'pending-question' }
  return { action: 'reenter', reason: 'ok' }
}

/** The compaction rule of the next turn, as the state file records it. */
export type ChainGate = { kind: GateKind; limit: number | null }

/** What a validated state file hands the module. */
export type ChainStateView = {
  stage: ChainStage
  mode: ChainMode | null
  gate: ChainGate | null
}

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)

const parseRecord = (text: string): Record<string, unknown> | null => {
  try {
    const value: unknown = JSON.parse(text)
    return isRecord(value) ? value : null
  } catch {
    return null
  }
}

const gateOf = (value: unknown): ChainGate | null => {
  if (!isRecord(value)) return null
  const kind = value[CHAIN_GATE_KEYS.kind]
  const limit = value[CHAIN_GATE_KEYS.limit]
  if (kind !== GATE_TOKENS && kind !== GATE_ALWAYS) return null
  return { kind, limit: typeof limit === 'number' && Number.isFinite(limit) ? limit : null }
}

const modeOf = (value: unknown): ChainMode | null => {
  const found = CHAIN_MODES.find((mode) => mode === value)
  return found ?? null
}

/**
 * Check the state file against the marker.
 *
 * @param text the state file's text
 * @param marker the marker the turn ended on
 * @returns the stage, the mode and the gate, or `null` when the JSON does not parse, the run id differs,
 *   the stop key is set, or the stage or `seq` differs from the marker. A mode or gate the file holds in
 *   an unknown shape comes back as `null`.
 */
export const checkChainState = (text: string, marker: ChainMarker): ChainStateView | null => {
  const state = parseRecord(text)
  if (state === null || state[CHAIN_STATE_KEYS.runId] !== marker.runId) return null
  const stop = state[CHAIN_STATE_KEYS.stop]
  if (stop !== null && stop !== undefined) return null
  if (state[CHAIN_STATE_KEYS.stage] !== marker.stage || state[CHAIN_STATE_KEYS.seq] !== marker.seq) return null
  return { stage: marker.stage, mode: modeOf(state[CHAIN_STATE_KEYS.mode]), gate: gateOf(state[CHAIN_STATE_KEYS.gate]) }
}

export type GateReason = 'always' | 'no-gate' | 'usage-failed' | 'no-limit' | 'at-limit' | 'below-limit'

export type GateDecision = {
  compact: boolean
  reason: GateReason
}

/**
 * Whether the boundary compacts. A gate of kind `always` compacts. A gate of kind `tokens` compacts when
 * the usage reading is at or above its limit, and skips the compaction below it, so the next turn starts
 * at once. A failed or null usage reading compacts. A missing gate, or a `tokens` gate with no limit,
 * compacts too, because the module cannot tell that the session is below a limit.
 *
 * @param gate the gate the state file records, or `null`
 * @param usageTokens the session's token count before the compaction, or `null` when the usage read failed
 * @returns whether to compact, and the reason
 */
export const gateDecision = (gate: ChainGate | null, usageTokens: number | null): GateDecision => {
  if (gate === null) return { compact: true, reason: 'no-gate' }
  if (gate.kind === GATE_ALWAYS) return { compact: true, reason: 'always' }
  if (usageTokens === null || !Number.isFinite(usageTokens)) return { compact: true, reason: 'usage-failed' }
  if (gate.limit === null) return { compact: true, reason: 'no-limit' }
  if (usageTokens >= gate.limit) return { compact: true, reason: 'at-limit' }
  return { compact: false, reason: 'below-limit' }
}
