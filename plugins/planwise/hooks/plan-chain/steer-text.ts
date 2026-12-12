// Builds the instructions a compaction hands the summarizer at a plan-chain boundary.
// They say what the summary must keep and what it may drop.
import type { ChainStage } from './names.ts'

/** What one plan-chain boundary hands the summarizer. */
export type ChainSteerInput = {
  runId: string
  statePath: string
  stage: ChainStage
  args: string
  closed: string
}

/**
 * The summarizer instructions for one plan-chain boundary.
 *
 * @param input the chain id, the state path, the next stage, the re-entry args and a phrase naming what just closed
 * @returns the instructions text
 */
export const chainSteerText = (input: ChainSteerInput): string =>
  [
    'This compaction sits between two turns of a /planwise plan chain. The summary MUST keep, verbatim:',
    `1. The plan chain id: ${input.runId}.`,
    `2. The chain state file path: ${input.statePath}.`,
    `3. The next stage: ${input.stage}.`,
    `4. The re-entry command line: /planwise ${input.args}.`,
    `5. What just closed: ${input.closed}, and its outcome.`,
    'Drop task-runner output, diffs and tool output. The chain state file is the record.',
  ].join('\n')
