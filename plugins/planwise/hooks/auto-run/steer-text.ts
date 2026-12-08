// Builds the instructions a compaction hands the summarizer at an auto-run boundary.
// They say what the summary must keep and what it may drop.

/** What one auto-run boundary hands the summarizer. */
export type AutoSteerInput = {
  runId: string
  statePath: string
  args: string
  closed: string
}

/**
 * The summarizer instructions for one auto-run boundary.
 *
 * @param input the run id, the state path, the re-entry args and a phrase naming what just closed
 * @returns the instructions text
 */
export const autoSteerText = (input: AutoSteerInput): string =>
  [
    'This compaction sits between two steps of a /planwise auto run. The summary MUST keep, verbatim:',
    `1. The auto run id: ${input.runId}.`,
    `2. The state file path: ${input.statePath}.`,
    `3. The re-entry command line: /planwise ${input.args}.`,
    `4. What just closed: ${input.closed}, and its outcome.`,
    'Drop task-runner output, diffs and tool output. The state file is the record.',
  ].join('\n')
