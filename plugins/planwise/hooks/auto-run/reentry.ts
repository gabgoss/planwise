// Builds the re-entry arguments of an auto run from two fixed templates and an id.
// An id outside the safe character set yields `null`; it never throws.
import { reentryArgs } from '../loop/reentry.ts'

/** The characters an id may hold: letters, digits, dot, underscore and dash. */
export const SAFE_ID_RE = /^[A-Za-z0-9._-]+$/

/**
 * Whether an id may be placed in a command line.
 *
 * @param id the run id or loop run id
 * @returns true when the id is non-empty and holds only safe characters
 */
export const isSafeId = (id: string): boolean => SAFE_ID_RE.test(id)

/**
 * The arguments that re-enter the run handler for one auto run.
 *
 * @param runId the auto run id
 * @returns the argument string, or `null` when the id fails the check
 */
export const autoReentryArgs = (runId: string): string | null => (isSafeId(runId) ? 'run --auto-resume ' + runId : null)

/**
 * The arguments that re-enter the backlog loop of an auto run's backlog phase.
 *
 * @param loopRunId the loop run id the state file names
 * @returns the loop module's argument string, or `null` when the id fails the check
 */
export const backlogReentryArgs = (loopRunId: string): string | null => (isSafeId(loopRunId) ? reentryArgs(loopRunId) : null)
