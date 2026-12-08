// Reads the auto-run marker from the final non-blank line of a finished answer.
// A marker on any earlier line does not count.
import { AUTO_MARKER_RE } from './names.ts'
import type { AutoPhase } from './names.ts'

/** The four fields of one auto-run marker line. */
export type AutoMarker = {
  runId: string
  seq: number
  phase: AutoPhase
  statePath: string
}

/**
 * The final non-blank line of an answer.
 *
 * @param answer the full text of the finished answer
 * @returns the last line after trailing blank lines are dropped, or an empty string
 */
export const finalLine = (answer: string): string => answer.trimEnd().split(/\r?\n/).pop() ?? ''

/**
 * Parse the final non-blank line of the answer as an auto-run marker.
 *
 * @param answer the full text of the finished answer
 * @returns the marker on the final line, or `null` when that line is not a marker
 */
export const parseAutoMarker = (answer: string): AutoMarker | null => {
  const match = AUTO_MARKER_RE.exec(finalLine(answer))
  if (match === null) return null
  return {
    runId: match[1] ?? '',
    seq: Number(match[2]),
    phase: (match[3] ?? 'stopped') as AutoPhase,
    statePath: match[4] ?? '',
  }
}
