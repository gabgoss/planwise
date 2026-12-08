// Constants for the auto-run module: the marker pattern, the phase names and the log prefix.
// The deferral limits are the loop module's, in ../loop/names.ts.

/** The marker line `auto_run.py` prints as the last line of a turn. One whole line, four fields. */
export const AUTO_MARKER_RE = /^PLANWISE AUTO RUN: run=(\S+) seq=(\d+) phase=(run|backlog|done|stopped) state=(.+?)\s*$/

/** Every phase the state file and the marker can carry. */
export const AUTO_PHASES = ['run', 'backlog', 'done', 'stopped'] as const

/** One phase name. */
export type AutoPhase = (typeof AUTO_PHASES)[number]

/** The phases that end a run: the module takes no action on them. */
export const ENDED_PHASES: readonly AutoPhase[] = ['done', 'stopped']

/** The prefix of every log line the auto-run module writes. */
export const AUTO_LOG_PREFIX = 'auto run:'
