// Pure decisions of the auto-run module: the latch key, the turn decision,
// the state-file check and the return from a finished backlog loop.
// Nothing here calls the engine, so node:test covers all of it.
import { ENDED_PHASES } from './names.ts'
import type { AutoMarker } from './parse-marker.ts'
import { isSafeId } from './reentry.ts'

/**
 * The latch key of one auto-run marker.
 *
 * @param marker the parsed marker
 * @returns `auto:<run>:<seq>`
 */
export const autoKeyOf = (marker: AutoMarker): string => 'auto:' + marker.runId + ':' + marker.seq

/** What `decideAuto` reads. `lastKey` is the latch, compared with `autoKeyOf(marker)`. */
export type AutoDecideInput = {
  marker: AutoMarker | null
  lastKey: string | null
  turnRunning: boolean
  pendingQuestion: boolean
}

export type AutoDecideReason = 'no-marker' | 'run-ended' | 'already-latched' | 'turn-running' | 'pending-question' | 'ok'

export type AutoDecision = {
  action: 'reenter' | 'defer' | 'none'
  reason: AutoDecideReason
}

/**
 * Pick the action for one completed turn that may carry an auto-run marker.
 *
 * @param input the marker, the latch and the two liveness flags
 * @returns the action and the reason for it
 */
export const decideAuto = (input: AutoDecideInput): AutoDecision => {
  const { marker } = input
  if (marker === null) return { action: 'none', reason: 'no-marker' }
  if (ENDED_PHASES.includes(marker.phase)) return { action: 'none', reason: 'run-ended' }
  if (input.lastKey === autoKeyOf(marker)) return { action: 'none', reason: 'already-latched' }
  if (input.turnRunning) return { action: 'defer', reason: 'turn-running' }
  if (input.pendingQuestion) return { action: 'defer', reason: 'pending-question' }
  return { action: 'reenter', reason: 'ok' }
}

/** Where a validated state file sends the next step. */
export type AutoTarget = { kind: 'run'; runId: string } | { kind: 'backlog'; runId: string; loopRunId: string }

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)

const parseRecord = (text: string): Record<string, unknown> | null => {
  try {
    const value: unknown = JSON.parse(text)
    return isRecord(value) ? value : null
  } catch {
    return null
  }
}

/**
 * Check the state file against the marker and name the next step.
 *
 * @param text the state file's text
 * @param marker the marker the turn ended on
 * @returns the run target, the backlog target with its loop run id, or `null` when the JSON does not
 *   parse, `run_id` differs, `ended` is set, the phase or `seq` differs from the marker, or a backlog
 *   phase names no safe loop run id
 */
export const checkState = (text: string, marker: AutoMarker): AutoTarget | null => {
  const state = parseRecord(text)
  if (state === null || state.run_id !== marker.runId) return null
  if (state.ended !== null && state.ended !== undefined) return null
  if (state.phase !== marker.phase || state.seq !== marker.seq) return null
  if (marker.phase === 'run') return { kind: 'run', runId: marker.runId }
  if (marker.phase !== 'backlog' || !isRecord(state.current)) return null
  const loopRunId = state.current.loop_run
  if (typeof loopRunId !== 'string' || !isSafeId(loopRunId)) return null
  return { kind: 'backlog', runId: marker.runId, loopRunId }
}

/**
 * The auto run a finished backlog loop returns to.
 *
 * @param text the loop run file's text
 * @param loopRunId the loop run id the loop marker named
 * @returns the auto run id when the file's `run_id` matches and it holds a non-empty `auto_run` string, else `null`
 */
export const loopReturnOf = (text: string, loopRunId: string): string | null => {
  const run = parseRecord(text)
  if (run === null || run.run_id !== loopRunId) return null
  const autoRun = run.auto_run
  return typeof autoRun === 'string' && autoRun !== '' ? autoRun : null
}
