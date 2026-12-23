// Reads the plan-chain marker from the final non-blank line of a finished answer.
// A marker on any earlier line does not count.
import { finalLine } from '../auto-run/parse-marker.ts'
import { CHAIN_MARKER_RE } from './names.ts'
import type { ChainStage } from './names.ts'

/** The four fields of one plan-chain marker line. */
export type ChainMarker = {
  runId: string
  seq: number
  stage: ChainStage
  statePath: string
}

/**
 * Parse the final non-blank line of the answer as a plan-chain marker.
 *
 * @param answer the full text of the finished answer
 * @returns the marker on the final line, or `null` when that line is not a marker
 */
export const parseChainMarker = (answer: string): ChainMarker | null => {
  const match = CHAIN_MARKER_RE.exec(finalLine(answer))
  if (match === null) return null
  return {
    runId: match[1] ?? '',
    seq: Number(match[2]),
    stage: (match[3] ?? 'stopped') as ChainStage,
    statePath: match[4] ?? '',
  }
}

/**
 * The last plan-chain marker that stands on a line of its own anywhere in the answer, as the backlog loop reads its
 * marker. The state-file check of the boundary still rejects an older marker.
 *
 * @param answer the full text of the finished answer
 * @returns the last marker found, or `null` when no line is one
 */
export const lastChainMarker = (answer: string): ChainMarker | null =>
  answer
    .split(/\r?\n/)
    .reverse()
    .map(parseChainMarker)
    .find((marker) => marker !== null) ?? null
