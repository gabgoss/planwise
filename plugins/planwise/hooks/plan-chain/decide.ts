// Pure decisions of the plan-chain module: the latch key, the turn decision,
// the state-file check and the token gate. Nothing here calls the engine, so node:test covers all of it.
// Every state key is read through CHAIN_STATE_KEYS or CHAIN_GATE_KEYS, never through a literal of its own.
import { CHAIN_GATE_KEYS, CHAIN_HANDOFF_KEYS, CHAIN_MODES, CHAIN_STAGES, CHAIN_STATE_KEYS, ENDED_CHAIN_STAGES, GATE_ALWAYS, GATE_TOKENS } from './names.ts'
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

/** A `/planwise plan` prompt, with the plugin prefix or without it. The group holds its arguments. */
const PLAN_PROMPT_RE = /^\s*\/planwise(?::planwise)?\s+plan(?:\s+([\s\S]*))?$/

/** The two prompts that pick a chain up again: `plan --auto-resume <id>` and `review --chain <id or state path>`. */
const RESUME_PROMPT_RE = /^\s*\/planwise(?::planwise)?\s+(?:plan\s+--auto-resume|review\s+--chain)\s+(\S+)/

/** The flags and phrases that the plan handler's Step 0 routes to Discovery or Scaffolding, which start no chain. */
const OTHER_MODE_RE = /(?:^|\s)--(?:meta|scaffold(?:-per-sprint)?)(?=\s|$)|meta-plan|discovery phase|consolidated context|\bscaffold|from discovery/i

/** The flags of a Discovery or Scaffolding call. A phrase alone may still resolve to a Standard plan. */
const OTHER_MODE_FLAG_RE = /(?:^|\s)--(?:meta|scaffold(?:-per-sprint)?)(?=\s|$)/i

/** The `--plan-mode` flag of the plan command, as one whole word. */
const PLAN_MODE_FLAG_RE = /(^|\s)--plan-mode(?=\s|$)/g

/** A prompt that enters a plan chain: a new chain's start turn, or a chain picked up again. */
export type ChainLaunch = {
  kind: 'start' | 'resume'
  /** The one token of the arguments, which starts a chain only when it names an existing file. Null otherwise. */
  file: string | null
  /** The chain id or the state path that a resume names. Null for a start. */
  chain: string | null
}

/**
 * How a launch prompt enters a plan chain, by the mode detection and the input class rule of the plan handler's Step 0.
 *
 * @param text the prompt text of a `prompt.submit` event
 * @returns the launch; null for any other prompt, no arguments, and a Discovery or Scaffolding call
 */
export const chainLaunchOf = (text: unknown): ChainLaunch | null => {
  if (typeof text !== 'string') return null
  const resumed = RESUME_PROMPT_RE.exec(text)?.[1]
  if (resumed !== undefined) return { kind: 'resume', file: null, chain: resumed }
  // The flag is no part of the input: a plan name beside it is still one token.
  const args = (PLAN_PROMPT_RE.exec(text)?.[1] ?? '').replace(PLAN_MODE_FLAG_RE, '$1').trim()
  if (args === '' || args.startsWith('--auto-resume') || OTHER_MODE_RE.test(args)) return null
  // A single token is a design file when the file exists, and a plan name otherwise.
  return { kind: 'start', file: /\s/.test(args) ? null : args.replace(/^@/, ''), chain: null }
}

/**
 * Whether a launch prompt asks for one plan-mode plan: a `/planwise plan` prompt with the `--plan-mode` flag.
 * A resume, and a call with a Discovery or Scaffolding flag, ignore it. A phrase such as "scaffold" does not decide
 * here: the handler may still route such a prompt to Standard, and a dialog no one answers would then wait with no end.
 *
 * @param text the prompt text of a `prompt.submit` event
 * @returns true when the flag approves the plan dialogs of this plan
 */
export const planModeLaunchOf = (text: unknown): boolean => {
  if (typeof text !== 'string' || RESUME_PROMPT_RE.test(text)) return false
  const args = PLAN_PROMPT_RE.exec(text)?.[1] ?? ''
  return args.search(PLAN_MODE_FLAG_RE) !== -1 && !OTHER_MODE_FLAG_RE.test(args)
}

/** What a chain's state file says comes next: a live stage, or the auto-run marker of a hand-off. */
export type ChainNext = { seq: number; session: string | null } & ({ marker: ChainMarker } | { autoMarker: string })

/**
 * Reads the next step of a chain from its state file, for a turn that ended with no marker.
 *
 * @param text the state file text
 * @param statePath the file's path, which the marker carries
 * @returns the live stage as a marker, or the hand-off's auto-run marker line; null for a stopped or closed chain,
 *   and for a file that is not a chain state
 */
export const chainNextOf = (text: string, statePath: string): ChainNext | null => {
  const state = parseRecord(text)
  if (state === null) return null
  const runId = state[CHAIN_STATE_KEYS.runId]
  const seq = state[CHAIN_STATE_KEYS.seq]
  const stage = CHAIN_STAGES.find((s) => s === state[CHAIN_STATE_KEYS.stage])
  if (typeof runId !== 'string' || typeof seq !== 'number' || stage === undefined) return null
  const owner = state[CHAIN_STATE_KEYS.session]
  const session = typeof owner === 'string' && owner !== '' ? owner : null
  if (stage === 'done') {
    const handoff = state[CHAIN_HANDOFF_KEYS.handoff]
    const line = typeof handoff === 'object' && handoff !== null ? (handoff as Record<string, unknown>)[CHAIN_HANDOFF_KEYS.marker] : undefined
    return typeof line === 'string' ? { seq, session, autoMarker: line } : null
  }
  return ENDED_CHAIN_STAGES.includes(stage) ? null : { seq, session, marker: { runId, seq, stage, statePath } }
}

/** A chain id's leading time stamp, `YYYYMMDD-HHMMSS` in local time, as `plan_chain.py` writes it. */
export const chainStampOf = (at: Date): string => {
  const two = (n: number): string => String(n).padStart(2, '0')
  return `${at.getFullYear()}${two(at.getMonth() + 1)}${two(at.getDate())}-${two(at.getHours())}${two(at.getMinutes())}${two(at.getSeconds())}`
}
