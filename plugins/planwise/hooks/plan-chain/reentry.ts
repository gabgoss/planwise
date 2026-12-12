// Builds the re-entry arguments of a plan chain from fixed templates, a stage, an id and a state path.
// An unsafe id yields `null`, and an unsafe state path falls back to the id. It never throws.
import { isSafeId } from '../auto-run/reentry.ts'
import { ENDED_CHAIN_STAGES } from './names.ts'
import type { ChainStage } from './names.ts'

/** A state path holds no whitespace and no quote character, so it stays one argument. */
const UNSAFE_PATH_RE = /[\s"'`]/

/** The resume command of a chain, with the text of the script's RESUME_COMMAND. */
const RESUME_TEMPLATE = '/planwise plan --auto-resume {run}'

/**
 * Whether a state path may be placed in a command line.
 *
 * @param statePath the marker's `state=` path
 * @returns true when the path is non-empty and holds no whitespace or quote character
 */
export const isSafeStatePath = (statePath: string): boolean => statePath !== '' && !UNSAFE_PATH_RE.test(statePath)

/**
 * The arguments that re-enter the next turn of a plan chain.
 *
 * @param stage the marker's stage
 * @param runId the chain id
 * @param statePath the marker's `state=` path, which the review turn takes in place of the id
 * @returns `review --chain <state path>` at stage `review`, or `review --chain <id>` there when the state
 *   path is empty or holds whitespace or a quote character; `plan --auto-resume <id>` at every other live
 *   stage; `null` for an ended stage or an unsafe id
 */
export const chainReentryArgs = (stage: ChainStage, runId: string, statePath: string): string | null => {
  if (ENDED_CHAIN_STAGES.includes(stage) || !isSafeId(runId)) return null
  if (stage === 'review') return 'review --chain ' + (isSafeStatePath(statePath) ? statePath : runId)
  return 'plan --auto-resume ' + runId
}

/**
 * The resume command of a chain, for the resume line a person reads.
 *
 * @param runId the chain id
 * @returns `/planwise plan --auto-resume <id>`, or `null` when the id fails the check
 */
export const chainResumeCommand = (runId: string): string | null => (isSafeId(runId) ? RESUME_TEMPLATE.replace('{run}', runId) : null)
