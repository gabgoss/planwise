// Constants for the plan-chain module: the marker pattern, the stage names, the gate kinds,
// the state key names and the log prefix. `scripts/plan_chain.py` is the producer of each one.

/** The marker line `plan_chain.py` prints as the last line of a turn. One whole line, four fields. */
export const CHAIN_MARKER_RE = /^PLANWISE PLAN CHAIN: run=(\S+) seq=(\d+) stage=(design|author|review|fix|close|done|stopped) state=(.+?)\s*$/

/** Every stage the state file and the marker can carry. */
export const CHAIN_STAGES = ['design', 'author', 'review', 'fix', 'close', 'done', 'stopped'] as const

/** One stage name. */
export type ChainStage = (typeof CHAIN_STAGES)[number]

/** The stages that end a chain: the module takes no action on them. */
export const ENDED_CHAIN_STAGES: readonly ChainStage[] = ['done', 'stopped']

/** The gate kind that compacts at or above a token limit. */
export const GATE_TOKENS = 'tokens'

/** The gate kind that compacts every time. */
export const GATE_ALWAYS = 'always'

/** Both gate kinds. */
export const GATE_KINDS = [GATE_TOKENS, GATE_ALWAYS] as const

/** One gate kind. */
export type GateKind = (typeof GATE_KINDS)[number]

/** The two chain modes the state file can carry. */
export const CHAIN_MODES = ['attended', 'unattended'] as const

/** One chain mode. */
export type ChainMode = (typeof CHAIN_MODES)[number]

/** The top-level state keys the module reads, each as the script writes it. */
export const CHAIN_STATE_KEYS = { runId: 'run_id', seq: 'seq', stage: 'stage', mode: 'mode', gate: 'gate', stop: 'stop', session: 'session' } as const

/** The keys of a handed-off chain's `handoff` record that the module reads, as the script writes them. */
export const CHAIN_HANDOFF_KEYS = { handoff: 'handoff', marker: 'marker' } as const

/** The folder of chain state files under the plans dir, as `plan_chain.py` names it. */
export const CHAINS_DIRNAME = 'Plan-Chains'

/** The keys inside the state's `gate` record, each as the script writes it. */
export const CHAIN_GATE_KEYS = { kind: 'kind', limit: 'limit' } as const

/**
 * How long after a session start its first prompt still counts as the launch prompt. The engine submitted the
 * launch prompt of `claude --bg` 126 and 131 ms after the start in two logged runs on CLI 2.1.346. A later first
 * prompt may come from a person who attached to a restarted session.
 */
export const LAUNCH_WINDOW_MS = 10_000

/** The prefix of every log line the plan-chain module writes. */
export const CHAIN_LOG_PREFIX = 'plan chain:'
