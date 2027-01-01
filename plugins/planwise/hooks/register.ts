// Backlog loop hooks module. Contract: handlers/backlog-Part-2-LoopMode.md.
// After a one-item backlog session prints its BACKLOG LOOP marker, this module
// compacts the session and re-enters the handler with --loop-resume. The auto-run
// marker and the end of a loop started by an auto run use the same boundary.
import type { CommandInfo, EngineInterface, On, PluginOptions, Timer } from 'claude-code'

import { register as registerAgentGuard } from './agent-guard.ts'
import { autoKeyOf, checkState, decideAuto, loopReturnOf } from './auto-run/decide.ts'
import { AUTO_LOG_PREFIX, ENDED_PHASES } from './auto-run/names.ts'
import type { AutoMarker } from './auto-run/parse-marker.ts'
import { parseAutoMarker } from './auto-run/parse-marker.ts'
import { autoReentryArgs, backlogReentryArgs } from './auto-run/reentry.ts'
import { autoSteerText } from './auto-run/steer-text.ts'
import { hostOf as buildPlanHostOf, onSessionStart as buildPlanStart, register as registerBuildPlan, setUnattended } from './build-plan.ts'
import { currentDraftsDir, draftsDirOf, hostOf as draftFeedbackHostOf, offerQueuedDraft, onSessionStart as draftFeedbackStart, register as registerDraftFeedback } from './draft-feedback.ts'
import { blockedHostOf, register as registerBlockedCard } from './blocked-card.tsx'
import type { ConfigFs } from './feedback/config-read.ts'
import { findConfig, findConfigUpward, isYamlTrue, mainCheckoutDir, readRawScalar, readScalar, resolvePlansDir } from './feedback/config-read.ts'
import { recountBlocked } from './feedback/blocked.ts'
import { register as registerFeedbackCard } from './feedback-card.tsx'
import { register as registerUpdateBanner } from './update-banner.tsx'
import { hostOf as updateCheckHostOf, onSessionStart as updateCheckStart } from './update-check.ts'
import { failureText, isCurrent, keyOf, releaseLatch, stepOf } from './loop/boundary.ts'
import type { BoundaryStep } from './loop/boundary.ts'
import { decide } from './loop/decide.ts'
import { DEFER_MS, MAX_DEFERRALS, PLUGIN_NAME } from './loop/names.ts'
import type { LoopMarker } from './loop/parse-marker.ts'
import { parseLoopMarker } from './loop/parse-marker.ts'
import { reentryArgs, skillNameOf } from './loop/reentry.ts'
import { steerText } from './loop/steer-text.ts'
import { decide as decidePlanExit, runArmsPlanDialogs } from './plan-exit/decide.ts'
import type { PlanContext } from './plan-exit/decide.ts'
import { endsOnLoopMarker, isPlanModeMarker } from './plan-exit/marker.ts'
import { AUTO_RUN_CONTEXT, LEFT_TO_USER, PLAN_LAUNCH_ARMED, PLAN_SESSION_WAIT_MS, answeredLine } from './plan-exit/names.ts'
import { decide as decideWorkflow } from './workflow-approval/decide.ts'
import { LEFT_AS_DECIDED, answeredLine as workflowAnsweredLine } from './workflow-approval/names.ts'
import { chainKeyOf, chainLaunchOf, chainNextOf, chainStampOf, checkChainState, decideChain, gateDecision, planModeLaunchOf } from './plan-chain/decide.ts'
import type { ChainLaunch, ChainStateView } from './plan-chain/decide.ts'
import { CHAIN_LOG_PREFIX, CHAINS_DIRNAME, ENDED_CHAIN_STAGES, GATE_TOKENS, LAUNCH_WINDOW_MS } from './plan-chain/names.ts'
import type { ChainMode } from './plan-chain/names.ts'
import type { ChainMarker } from './plan-chain/parse-marker.ts'
import { parseChainMarker } from './plan-chain/parse-marker.ts'
import { chainReentryArgs, chainResumeCommand } from './plan-chain/reentry.ts'
import { chainSteerText } from './plan-chain/steer-text.ts'

type Host = {
  after: (ms: number, fn: () => void) => Timer
  compact: (instructions: string) => Promise<{ skip?: string }>
  /** The session's context token count before any compaction, or null when the read fails or has no count. */
  usage: () => Promise<number | null>
  runCommand: (command: string, args: string) => Promise<unknown>
  listCommands: () => Promise<CommandInfo[]>
  read: (path: string) => Promise<unknown>
  exists: ConfigFs['exists']
  list: ConfigFs['list']
  root: () => Promise<string>
  uiLog: (text: string, to?: 'debug' | 'transcript') => void
  /** Whether this is a background session. A failed read counts as no. */
  background: () => Promise<boolean>
  /** How many prompts this session already holds. A failed read counts as none. */
  turns: () => Promise<number>
  /** This session's id, or null when the read fails. */
  sessionId: () => Promise<string | null>
}

/** One record of module memory. Every field resets with the process. */
type Session = {
  skillName: string | null
  interactive: boolean
  turnRunning: boolean
  pendingQuestion: boolean
  lastKey: string | null
  timer: Timer | null
  token: number
  /** Which planwise context may answer a plan dialog. 'none' leaves every dialog to the person. */
  planContext: PlanContext
  /** Key of the last marker that was the final line of its answer, or null. Only that marker's boundary arms. */
  armKey: string | null
  /** The expiry of a 'plan-session' arming that still waits for its turn. Separate from the boundary's `timer`. */
  planTimer: Timer | null
  /** The auto run the last auto marker named, with its state file. An ended run clears it. */
  autoRun: { runId: string; statePath: string } | null
  /**
   * The auto-turn flag: the run whose re-entered turn runs now, or null. Set just before the re-entry
   * command runs; cleared at every main-loop turn end, at session end and by a prompt from the person.
   */
  autoTurn: AutoTurn | null
  /**
   * The ids of the subagents whose turn has started and not completed. A main-loop turn of the run that
   * ends while one still runs is not a stop: the agent's notification wakes the main loop again.
   * A re-entry boundary, an ended marker and a session end clear this set.
   */
  liveAgents: Set<string>
  /**
   * The ids of the subagents whose turn has completed but whose notification has not yet woken the main
   * loop. The next main-loop turn.start is that wake and clears the set.
   * A re-entry boundary, an ended marker and a session end clear it too.
   */
  pendingAgents: Set<string>
  /**
   * The plan chain whose re-entered turn runs now, or null. Set just before the chain's re-entry command.
   * An attended chain's turn end clears it. An unattended chain keeps it across every answer end of an
   * interactive session while the chain is live, so a turn that a background notice wakes stays unattended.
   * A prompt the person types (origin `composer`) takes the chain over and clears it. So do a loop marker,
   * an ended chain marker, an auto marker, any other end reason, a session that is not interactive, and session end.
   */
  chainTurn: ChainTurn | null
  /** The time until which the first prompt of the session still counts as its launch prompt, or 0. */
  launchUntil: number
  /** The running check of a launch prompt, or null. The question and permission hooks wait for it. */
  launchCheck: Promise<void> | null
  /**
   * How the launch prompt of a background session entered a plan chain, or null. No boundary set `chainTurn` for
   * that turn, and no one is present to answer. It holds across an answer end with no marker, so a turn that a
   * background notice wakes stays unattended. A marker, a typed prompt, any other end reason, a session that is
   * not interactive, and session end clear it.
   */
  chainLaunch: ChainLaunch['kind'] | null
  /** When the person's prompt for a new chain arrived, until its start turn is settled. Its chain id is not older. */
  launchedAt: Date | null
  /** The chain that a background launch resumed, as its state file stood at the launch, or null. */
  launchChain: ChainTurn | null
  /** How many prompts arrived. A chain step that waits on a file read is dropped when this count moved. */
  prompts: number
  /** How many prompts the person sent, typed or by Remote Control. A boundary arms nothing when this count moved while it ran. */
  personPrompts: number
  /** `personPrompts` when the boundary of this token first went ahead. A retry of the same boundary keeps the count. */
  boundaryStart: { token: number; personPrompts: number } | null
  /**
   * Set when the launch prompt of a session with no person at the dialog carries `--plan-mode`, or null. The flag
   * approves one plan: `armed` answers its plan dialogs, and an ExitPlanMode that ran turns it to `used`. A failed one
   * keeps it for the retry. In both states a build_plan call that needs permission is refused at once, not asked, so
   * the plan files take the script's Bash form. It outlives an answer end, for a turn that a background notice wakes.
   * Any other prompt clears it, and so does whatever clears `chainLaunch`.
   */
  planLaunch: 'armed' | 'used' | null
  /**
   * The engine's own list of running background work, read from the last main-loop `classic.Stop`, or null
   * when no such event came since the last main-loop turn end. The engine fires it just before `turn.complete`.
   */
  lastStop: { tasks: number; crons: number } | null
  /** True when a prompt other than a typed one arrived after the last main-loop `classic.Stop`, or a re-entry is still queued. */
  noticeSinceStop: boolean
  /**
   * True from the module's own re-entry prompt until a main-loop turn that is not a notice wake starts. The engine
   * may raise that prompt before the stop of the turn that runs meanwhile, and the stop must not discard it.
   */
  reentryQueued: boolean
  /**
   * The chain whose no-marker resume line waits on background work, or null. A later main-loop turn end
   * decides it again. A marker, a takeover and session end drop it.
   */
  heldResume: ChainTurn | null
  /** The chain whose resume line already printed, or null. A re-entry, a marker, a takeover and session end clear it. */
  printedResume: ChainTurn | null
  /** The settle wait before a held resume line prints. A completion notice cancels it. */
  settleTimer: Timer | null
  /** True once a prompt of an unknown origin was logged for the current chain turn. */
  unknownOriginLogged: boolean
  /** Key of the chain boundary that set the 'plan-session' arming, or null. Only that boundary's release clears it. */
  chainArmKey: string | null
}

/** The auto run one turn belongs to. The state path is null when this session holds no state file for it. */
type AutoTurn = { runId: string; statePath: string | null }

/** One field of an event whose shape the module does not declare, or undefined. */
const fieldOf = (value: unknown, key: string): unknown => (typeof value === 'object' && value !== null ? (value as Record<string, unknown>)[key] : undefined)

/** The length of an event's list field. A missing or malformed field counts as empty. */
const countOf = (value: unknown): number => (Array.isArray(value) ? value.length : 0)

/**
 * How long a no-marker chain turn end with an empty background list waits for a queued completion notice
 * before it prints the resume line. The engine drops an ended task from its list before it delivers the
 * task's notice. In one measured run on CLI 2.1.346 every such notice arrived 22 to 51 ms after `classic.Stop`
 * (8 cases). The wait is about fifteen times that maximum.
 */
export const CHAIN_SETTLE_MS = 750

/** The plan chain one turn belongs to, with the mode its state file gave. A null mode counts as attended. */
type ChainTurn = { runId: string; statePath: string; mode: ChainMode | null; /** The state's `seq` when the turn began. */ seq: number }

/** The lines one boundary logs. Each marker kind keeps its own prefix. */
type Say = {
  abandoned: () => string
  compacted: (skipped: string | undefined) => string
  resolved: () => string
  rejected: (why: string) => string
  failed: (why: string) => string
  /** The line for a boundary that found no skill to re-enter, or null when the skill lookup's own line is enough. */
  unrun: () => string | null
}

/**
 * What the boundary runs after compaction, and whether that turn may be armed for a plan dialog.
 * `runPhase` arms the auto-run plan context. `auto` names the run the re-entered turn belongs to.
 */
type Entry = {
  args: string
  arm: boolean
  runPhase?: boolean
  auto?: AutoTurn | null
  /** Arms the 'plan-session' context for the re-entered turn: a chain's design stage. */
  planSession?: boolean
  /** The chain the re-entered turn belongs to. Only a chain boundary sets it. */
  chain?: ChainTurn
}

/** A chain's resume line: what stopped, the chain's own resume command, and its state file. */
const chainResumeLine = (what: string, run: ChainTurn): string => {
  const command = chainResumeCommand(run.runId)
  return `${CHAIN_LOG_PREFIX} ${what}; ${command === null ? 'resume from the state file' : `resume with ${command}`} (state file ${run.statePath})`
}

/**
 * The resume line: what stopped, the command that picks the run up again, and the state file when
 * the module holds it.
 */
const resumeTail = (run: AutoTurn): string =>
  `resume with /planwise run --auto-resume ${run.runId}${run.statePath === null ? '' : ` (state file ${run.statePath})`}`
const resumeLine = (what: string, run: AutoTurn): string => `${AUTO_LOG_PREFIX} ${what}; ${resumeTail(run)}`

/**
 * The line for a turn of the run that ends with no marker. A subagent may still run, or may have finished
 * without reporting yet. Either way the turn end is not a stop, so the line says the run goes on.
 * It words each kind apart. A live agent still runs. A pending agent has finished and has not reported.
 * The line still names the resume command, for an agent that is killed or a woken turn that ends silently.
 * With neither kind it is the resume line.
 */
const noMarkerLine = (run: AutoTurn, live: number, pending: number): string => {
  const total = live + pending
  if (total === 0) return resumeLine('the turn ended with no marker', run)
  const agents = (n: number): string => `${n} background ${n === 1 ? 'agent' : 'agents'}`
  const parts: string[] = []
  if (live > 0) parts.push(`${agents(live)} ${live === 1 ? 'still runs' : 'still run'}`)
  if (pending > 0) parts.push(`${agents(pending)} ${pending === 1 ? 'has' : 'have'} finished and ${pending === 1 ? 'has' : 'have'} not reported yet`)
  const tail = total === 1 ? 'the run goes on when it reports. If it does not' : 'the run goes on when they report. If they do not'
  return `${AUTO_LOG_PREFIX} the turn ended with no marker while ${parts.join(' and ')}; ${tail}, ${resumeTail(run)}`
}

/** The tools whose permission dialog is a plan dialog. They keep the plan-exit path. */
const PLAN_TOOLS: readonly string[] = ['ExitPlanMode', 'EnterPlanMode']

/** The deny message a non-plan permission prompt gets in an unattended turn. */
const permissionDenied = (tool: string): string =>
  `${tool} needs a permission prompt, and an unattended auto run asks no one. ` +
  'Never grant the permission yourself, and go on with the work that does not need this call. ' +
  'In a subagent, return the refused call to the turn that started you. ' +
  'In the main turn, park it with the class permission when it stops a task, as the heading "Real User Gates" of references/auto-mode-policy.md says. Else record it as a candidate. ' +
  'Where context.auto_run_decisions reads stop, record the candidate in both cases. ' +
  'A call that the run itself needs, such as the push or a run script, is no candidate: stop the run, as the heading "Stop" of handlers/run-Part-2-AutoRun.md says. ' +
  'In a backlog loop, park nothing: record the call with auto_run.py --loop-candidate. ' +
  'When a state script itself is refused, do not try it again: name the call in your final message and end the turn.'

/** The deny message a plan dialog the module cannot answer gets in an unattended turn. */
const planDialogDenied = (tool: string): string =>
  `${tool} opens a plan dialog that no one answers in an unattended auto run. ` +
  'Continue without it, or stop the run and give this as the stop reason.'

/** The refusal a question gets in an unattended turn. The model reads it as the tool's error. */
const QUESTION_DENIED =
  'AskUserQuestion is refused in an unattended auto run: no one is present to answer. ' +
  'Take the default the handler names for this question. With no default, settle the question by your recommendation or park it, ' +
  'as the heading "Real User Gates" of references/auto-mode-policy.md says, and go on. ' +
  'Where context.auto_run_decisions reads stop, stop the run and give the question as the stop reason.'

/** The deny message a non-plan permission prompt gets in an unattended plan chain turn. */
const chainPermissionDenied = (tool: string): string =>
  `${tool} needs a permission prompt, and an unattended plan chain asks no one. ` +
  'Never grant the permission yourself. In a subagent, return the refused call to the turn that started you. ' +
  'In the main turn, take the other route that the handler names for this call. The heading "Stops" of handlers/plan-chaining.md names the route of a call that the current stage itself needs. ' +
  'With no such route, park the call with the class permission when a task of the plan needs it, as the heading "Real User Gates" of references/auto-mode-policy.md says, and go on. ' +
  'Where context.auto_run_decisions reads stop and the handler names no such route, stop the chain and give this as the stop reason in place of parking it. ' +
  'With either value, go on without a call that nothing needs. ' +
  'When a state script itself is refused, do not try it again: name the call in your final message and end the turn.'

/** The deny message a non-plan permission prompt gets in the start turn of a background chain. No ledger exists yet, so nothing can be parked. */
const chainStartPermissionDenied = (tool: string): string =>
  `${tool} needs a permission prompt, and an unattended plan chain asks no one. ` +
  'Never grant the permission yourself, and park nothing in the start turn. ' +
  'Go on when the start does not need this call. Otherwise name the call in your final message and end the turn. ' +
  'When plan_chain.py --init already ran, first stop the chain with plan_chain.py --stop --reason other, and end the turn on the marker that it prints. ' +
  'When that call is refused too, do not try it again, and end the turn.'

/** The deny message a plan dialog the module cannot answer gets in an unattended plan chain turn. */
const chainPlanDialogDenied = (tool: string): string =>
  `${tool} opens a plan dialog that no one answers in an unattended plan chain. ` +
  'Continue without it, or stop the chain and give this as the stop reason.'

/** The refusal a question gets in an unattended plan chain turn. */
const CHAIN_QUESTION_DENIED =
  'AskUserQuestion is refused in an unattended plan chain: no one is present to answer. ' +
  'Take the default the handler names for this question. With no default, settle the question by your recommendation or park it, ' +
  'as the heading "Real User Gates" of references/auto-mode-policy.md says, and go on. ' +
  'Where context.auto_run_decisions reads stop, stop the chain and give the question as the stop reason.'

/** The refusal a question gets in the start turn of a background chain. No chain exists yet, so none can stop. */
const CHAIN_START_QUESTION_DENIED =
  'AskUserQuestion is refused in an unattended plan chain: no one is present to answer, and the start turn asks nothing. ' +
  'Start the chain. A later turn takes the default for this question, settles it or parks it, ' +
  'as the heading "Real User Gates" of references/auto-mode-policy.md says. ' +
  'Where context.auto_run_decisions reads stop, that turn stops the chain with it.'

/**
 * One boundary: the latch key, the run id, the steer text and the two checks around compaction.
 * The loop marker, the auto-run marker and the auto-run loop end each build one.
 */
type Descriptor = {
  key: string
  runId: string
  /** Runs before compaction. False logs its own note, releases the latch and compacts nothing. Absent means admitted. */
  admit?: (host: Host) => Promise<boolean>
  /**
   * Runs after the admit check and before compaction. A string skips the compaction and names why; the
   * boundary goes on to `resolve`. Null compacts. Absent compacts, as every non-chain boundary does.
   */
  gate?: (host: Host) => Promise<string | null>
  /** The compaction instructions, built after the admit check passed. */
  steer: () => string
  /** Runs after compaction. Null logs its own note, releases the latch and runs nothing. */
  resolve: (host: Host) => Promise<Entry | null>
  say: Say
  /** The run id of a chain boundary. A failed chain boundary clears the unattended chain turn of this run. */
  chainRun?: string
}

/** The loop marker's lines. Their text is unchanged from the loop-only module. */
const loopSay = (runId: string): Say => ({
  abandoned: () => `backlog loop: abandoned after ${MAX_DEFERRALS} deferrals`,
  compacted: (skipped) =>
    skipped === undefined ? `backlog loop: compacted; re-entering run ${runId}` : `backlog loop: compaction skipped (${skipped}); re-entering run ${runId}`,
  resolved: () => `backlog loop: re-entry resolved for run ${runId}`,
  rejected: (why) => `backlog loop: re-entry rejected: ${why}`,
  failed: (why) => `backlog loop: boundary failed: ${why}`,
  unrun: () => null,
})

/** The auto run's lines, in the same shapes as the loop's. Every abandon line is a resume line. */
const autoSay = (run: AutoTurn): Say => ({
  abandoned: () => resumeLine(`abandoned after ${MAX_DEFERRALS} deferrals`, run),
  compacted: (skipped) =>
    skipped === undefined
      ? `${AUTO_LOG_PREFIX} compacted; re-entering run ${run.runId}`
      : `${AUTO_LOG_PREFIX} compaction skipped (${skipped}); re-entering run ${run.runId}`,
  resolved: () => `${AUTO_LOG_PREFIX} re-entry resolved for run ${run.runId}`,
  rejected: (why) => resumeLine(`re-entry rejected: ${why}`, run),
  failed: (why) => resumeLine(`boundary failed: ${why}`, run),
  unrun: () => resumeLine('no planwise skill to re-enter', run),
})

/** Reads a file as text. An unreadable file reads as null. */
const readText = async (host: Host, path: string): Promise<string | null> => {
  try {
    return String(await host.read(path))
  } catch {
    return null
  }
}

/** The re-entry args of a state-check target, or null for an unsafe id. */
const argsOf = (target: NonNullable<ReturnType<typeof checkState>>): string | null =>
  target.kind === 'run' ? autoReentryArgs(target.runId) : backlogReentryArgs(target.loopRunId)

/** Whether a chain prompt really enters a chain: a resume does, and a start does when the config turns chains on. */
const entersChain = async (host: Host, launch: ChainLaunch): Promise<boolean> =>
  launch.kind === 'resume' || ((await chainConfigured(host)) && (await designFileExists(host, launch.file)))

/** The folder of loop run files under the backlog dir. The Python producer is `RUNS_DIRNAME` in backlog_loop.py. */
const LOOP_RUNS_DIRNAME = 'Backlog-Runs'

/**
 * The path of one loop run file, as the Python producer builds it: the backlog dir, resolved against
 * the directory that holds config.yaml (`project.backlog_dir`, or `Backlog`), then the runs folder.
 * A missing or unreadable config gives null.
 */
const loopRunPath = async (host: Host, loopRunId: string): Promise<string | null> => {
  try {
    const found = await findConfig({ exists: host.exists, read: host.read, list: host.list }, await host.root())
    if (found === null) return null
    const raw = readScalar(found.text, ['project', 'backlog_dir'])
    const backlogDir = resolvePlansDir(found.dir, raw === undefined || raw.trim() === '' ? 'Backlog' : raw)
    return `${backlogDir}/${LOOP_RUNS_DIRNAME}/${loopRunId}.json`
  } catch {
    return null
  }
}

/**
 * Whether the project's config turns plan chains on. A missing or unreadable config counts as off. A linked worktree
 * with no config takes the main checkout's: the `plan` preflight copies that one here, but only after this prompt.
 */
const chainConfigured = async (host: Host): Promise<boolean> => {
  try {
    const fs = { exists: host.exists, read: host.read, list: host.list }
    const root = await host.root()
    const main = async () => {
      const dir = await mainCheckoutDir(fs, root)
      return dir === null ? null : findConfigUpward(fs, dir)
    }
    const found = (await findConfigUpward(fs, root)) ?? (await main())
    return found !== null && isYamlTrue(readRawScalar(found.text, ['context', 'plan_auto_run']))
  } catch {
    return false
  }
}

/**
 * The note a chain prompt carries. A built-in plugin of Claude Code may add its own note to a prompt that asks for a
 * plan: write a short draft for review, then change nothing until the person says to start (measured 2026-12-23 on
 * CLI 2.1.357, where one chain never started). The config key already holds the person's go-ahead for a chain. A plan
 * outside a chain carries no such note, so that review step stays as it is there.
 */
const NO_WAIT =
  'Another note, beside this prompt or after a later tool call, may ask for a draft plan in a review file and for a wait until the person ' +
  'says to start. Use the review file as the handler\'s "Design Turn" says. The wait does not apply, with one exception: in the design turn ' +
  'of an attended chain the person approves the design, so wait there as the handler says.'
const CHAIN_NOTES: Record<ChainLaunch['kind'], string> = {
  // The handler's mode detection may still choose Discovery or Scaffolding, or ask about one. The note leaves that to it.
  start:
    'Follow the planwise plan handler from its first step. If its Step 0 routes this command into a plan chain, the project setting ' +
    `context.plan_auto_run: true is the person's go-ahead for that chain, from the design to the start of the work. ${NO_WAIT} ` +
    'If Step 0 routes it anywhere else, this note changes nothing.',
  resume:
    'This command continues a planwise plan chain that the person started. It needs no new go-ahead. ' +
    `Follow the handler section that the chain's stage names. ${NO_WAIT}`,
}

/**
 * The note a `--plan-mode` launch prompt carries when no person is at the dialog. The flag is the go-ahead for the one
 * plan, so a built-in request for a draft and a wait would stop the session with no one to answer it.
 */
const PLAN_LAUNCH_NOTE =
  'Follow the planwise plan handler from its first step. If its Step 0 runs the plan-mode design pass, the --plan-mode flag is the person\'s ' +
  'go-ahead to design this one plan and to write its plan files with no one present. Another note, beside this prompt or after a later tool ' +
  'call, may ask for a draft plan in a review file and for a wait until the person says to start. Write the design to that file, as the ' +
  'handler\'s "Plan-Mode Design Pass" says, and go on to the plan files in the same turn: the wait does not apply. ' +
  'The flag is no go-ahead for the work the plan describes. If Step 0 ignores the flag, this note changes nothing.'

/** The origins that carry the person's own words: the terminal, a `claude --bg` launch included, and Remote Control. */
const PERSON_ORIGINS: readonly unknown[] = ['composer', 'bridge']

/** Why an auto-run turn is attended from here on: the person sent a prompt in it, or while its boundary ran. */
const TYPED_TAKEOVER = 'a typed prompt took over the unattended turn, so this turn is attended'

/** The origins whose `--plan-mode` flag counts: the person's own, and the prompt argument of `claude -p`. */
const PLAN_LAUNCH_ORIGINS: readonly unknown[] = [...PERSON_ORIGINS, 'sdk']

/** The folder of this project's chain state files, or null with no config. The session root follows the session into its worktree. */
const chainsDirOf = async (host: Host): Promise<string | null> => {
  const found = await findConfigUpward({ exists: host.exists, read: host.read, list: host.list }, await host.root())
  if (found === null) return null
  const raw = readScalar(found.text, ['project', 'plans_dir'])
  return `${resolvePlansDir(found.dir, raw === undefined || raw.trim() === '' ? 'Plans' : raw)}/${CHAINS_DIRNAME}`
}

/** The state file of the chain that this session started: no older than its prompt, with this session's id in it. */
const startedChainPath = async (host: Host, since: Date): Promise<string | null> => {
  try {
    const [dir, own] = [await chainsDirOf(host), await host.sessionId()]
    if (dir === null || own === null) return null
    const stamp = chainStampOf(since)
    const names = (await host.list(dir)).map((entry) => entry.name).filter((name) => /^\d{8}-\d{6}.*\.json$/.test(name) && name.slice(0, stamp.length) >= stamp)
    for (const name of names.sort().reverse()) {
      const path = `${dir}/${name}`
      if (chainNextOf((await readText(host, path)) ?? '', path)?.session === own) return path
    }
    return null
  } catch {
    return null
  }
}

/**
 * The chain a resume prompt names, with its state file's `seq` as it stands now, or null when the file is not here. A
 * chain that started in the main checkout keeps its file there after the session enters a worktree.
 */
const resumedChain = async (host: Host, chain: string): Promise<ChainTurn | null> => {
  try {
    const dir = /[\\/]/.test(chain) ? null : await chainsDirOf(host)
    let statePath = dir === null ? chain : `${dir}/${chain}.json`
    let text = await readText(host, statePath)
    if (text === null && dir !== null) {
      const main = await mainCheckoutDir({ exists: host.exists, read: host.read, list: host.list }, dir)
      if (main !== null) {
        statePath = `${main}/${chain}.json`
        text = await readText(host, statePath)
      }
    }
    const next = chainNextOf(text ?? '', statePath)
    return next !== null && 'marker' in next ? { runId: next.marker.runId, statePath, mode: 'unattended', seq: next.seq } : null
  } catch {
    return null
  }
}

/** Whether a launch's single token names an existing file. A launch with no such token passes. */
const designFileExists = async (host: Host, file: string | null): Promise<boolean> => {
  if (file === null) return true
  try {
    return await host.exists(/^(?:[A-Za-z]:)?[\\/]/.test(file) ? file : `${await host.root()}/${file}`)
  } catch {
    return false
  }
}

/**
 * Whether the first loop iteration of the backlog phase is armed: when the run file holds plan_exit: true,
 * or for a plan item in an older run file. A missing config or loop run file logs one note and answers
 * no, so that turn is not armed. The command still runs.
 */
const backlogArmsPlanDialogs = async (host: Host, loopRunId: string): Promise<boolean> => {
  const path = await loopRunPath(host, loopRunId)
  const text = path === null ? null : await readText(host, path)
  if (text === null) {
    host.uiLog(`${AUTO_LOG_PREFIX} ${path === null ? 'no planwise config found' : `loop run file ${path} is unreadable`}; the first loop iteration is not armed`)
    return false
  }
  return runArmsPlanDialogs(text, loopRunId)
}

/**
 * The boundary of one auto marker. The state file must agree with the marker before compaction
 * and again after it, and the target comes from that second read.
 */
const autoDescriptor = (marker: AutoMarker): Descriptor => {
  const run: AutoTurn = { runId: marker.runId, statePath: marker.statePath }
  const check = async (host: Host): Promise<{ target: NonNullable<ReturnType<typeof checkState>>; args: string } | null> => {
    const target = checkState((await readText(host, marker.statePath)) ?? '', marker)
    const args = target === null ? null : argsOf(target)
    if (target === null || args === null) {
      host.uiLog(resumeLine(`state check failed for run ${marker.runId} at seq ${marker.seq}; nothing re-entered`, run))
      return null
    }
    return { target, args }
  }
  let admitted = ''
  return {
    key: autoKeyOf(marker),
    runId: marker.runId,
    admit: async (host) => {
      admitted = (await check(host))?.args ?? ''
      return admitted !== ''
    },
    steer: () =>
      autoSteerText({
        runId: marker.runId,
        statePath: marker.statePath,
        args: admitted,
        closed: marker.phase === 'run' ? 'a plan session; the plan continues' : 'the plan sessions; the backlog phase starts',
      }),
    resolve: async (host) => {
      const checked = await check(host)
      if (checked === null) return null
      // The compaction summary names the admitted command. Run no other one.
      if (checked.args !== admitted) {
        host.uiLog(resumeLine(`the state file changed during compaction for run ${marker.runId} at seq ${marker.seq}; nothing re-entered`, run))
        return null
      }
      // The backlog phase arms its first iteration as the loop boundary arms a later one.
      const arm = checked.target.kind === 'backlog' && (await backlogArmsPlanDialogs(host,checked.target.loopRunId))
      // The run phase re-enters with the auto-run plan context. The backlog phase keeps the loop's rule.
      return { args: checked.args, arm, runPhase: checked.target.kind === 'run', auto: run }
    },
    say: autoSay(run),
  }
}

/** The plan chain's lines, in the same shapes as the auto run's. Every abandon line is a chain resume line. */
const chainSay = (run: ChainTurn): Say => ({
  abandoned: () => chainResumeLine(`abandoned after ${MAX_DEFERRALS} deferrals`, run),
  compacted: (skipped) =>
    skipped === undefined
      ? `${CHAIN_LOG_PREFIX} compacted; re-entering run ${run.runId}`
      : `${CHAIN_LOG_PREFIX} compaction skipped (${skipped}); re-entering run ${run.runId}`,
  resolved: () => `${CHAIN_LOG_PREFIX} re-entry resolved for run ${run.runId}`,
  rejected: (why) => chainResumeLine(`re-entry rejected: ${why}`, run),
  failed: (why) => chainResumeLine(`boundary failed: ${why}`, run),
  unrun: () => chainResumeLine('no planwise skill to re-enter', run),
})

/**
 * The token count of one usage read: its `context.tokens` when that is a finite number, else null.
 * A null reading makes a token gate compact.
 */
const usageTokensOf = (usage: unknown): number | null => {
  if (typeof usage !== 'object' || usage === null) return null
  const context = (usage as { context?: unknown }).context
  if (typeof context !== 'object' || context === null) return null
  const tokens = (context as { tokens?: unknown }).tokens
  return typeof tokens === 'number' && Number.isFinite(tokens) ? tokens : null
}

/**
 * The boundary of one live chain marker. The state file must agree with the marker before compaction
 * and again after it. The gate and the mode come from that check, and the args from the marker's
 * stage, run id and state path, so the review stage re-enters by the state path.
 */
const chainDescriptor = (marker: ChainMarker): Descriptor => {
  const run: ChainTurn = { runId: marker.runId, statePath: marker.statePath, mode: null, seq: marker.seq }
  const check = async (host: Host): Promise<{ view: ChainStateView; args: string } | null> => {
    const view = checkChainState((await readText(host, marker.statePath)) ?? '', marker)
    const args = view === null ? null : chainReentryArgs(marker.stage, marker.runId, marker.statePath)
    if (view === null || args === null) {
      host.uiLog(chainResumeLine(`state check failed for run ${marker.runId} at seq ${marker.seq}; nothing re-entered`, run))
      return null
    }
    return { view, args }
  }
  let admitted: { view: ChainStateView; args: string } | null = null
  return {
    key: chainKeyOf(marker),
    runId: marker.runId,
    admit: async (host) => {
      admitted = await check(host)
      return admitted !== null
    },
    gate: async (host) => {
      const gate = admitted?.view.gate ?? null
      // Only a token gate reads the usage. A failed read is null, and a null reading compacts.
      const tokens = gate !== null && gate.kind === GATE_TOKENS ? await host.usage() : null
      const decision = gateDecision(gate, tokens)
      if (decision.compact) return null
      return `${tokens} tokens below the limit ${gate?.limit}`
    },
    steer: () =>
      chainSteerText({
        runId: marker.runId,
        statePath: marker.statePath,
        stage: marker.stage,
        args: admitted?.args ?? '',
        closed: `the turn that handed the chain to stage ${marker.stage}`,
      }),
    resolve: async (host) => {
      const checked = await check(host)
      if (checked === null) return null
      // The compaction summary names the admitted command, and the admitted mode and gate. Run no other one.
      if (admitted === null || checked.args !== admitted.args || !sameView(checked.view, admitted.view)) {
        host.uiLog(chainResumeLine(`the state file changed during compaction for run ${marker.runId} at seq ${marker.seq}; nothing re-entered`, run))
        return null
      }
      const chain: ChainTurn = { runId: marker.runId, statePath: marker.statePath, mode: checked.view.mode, seq: marker.seq }
      return { args: checked.args, arm: false, planSession: marker.stage === 'design', chain }
    },
    say: chainSay(run),
    chainRun: marker.runId,
  }
}

/** Whether two state checks agree on the parts the state file may change: the mode and the gate. */
const sameView = (a: ChainStateView, b: ChainStateView): boolean =>
  a.mode === b.mode && (a.gate === null || b.gate === null ? a.gate === b.gate : a.gate.kind === b.gate.kind && a.gate.limit === b.gate.limit)

/** The loop run file's `auto_run` key, or null when the file has none. An unreadable file has none. */
const autoRunOf = async (host: Host, marker: LoopMarker): Promise<string | null> => {
  const text = await readText(host, marker.statePath)
  return text === null ? null : loopReturnOf(text, marker.runId)
}

/** The boundary of a loop end whose run file names an auto run: back to the plan. */
const loopReturnDescriptor = (marker: LoopMarker, autoRun: { runId: string; statePath: string }): Descriptor => {
  const args = autoReentryArgs(autoRun.runId)
  return {
    key: 'return:' + keyOf(marker),
    runId: autoRun.runId,
    admit: async (host) => {
      // The run file may change while the boundary defers. Check the key again before compaction.
      const named = await autoRunOf(host, marker)
      if (named === autoRun.runId && args !== null) return true
      host.uiLog(resumeLine(`loop run ${marker.runId} no longer names run ${autoRun.runId}; nothing re-entered`, autoRun))
      return false
    },
    steer: () => autoSteerText({ runId: autoRun.runId, statePath: autoRun.statePath, args: args ?? '', closed: `backlog loop run ${marker.runId}` }),
    // Back to the plan: a run-phase re-entry.
    resolve: async () => (args === null ? null : { args, arm: false, runPhase: true, auto: autoRun }),
    say: autoSay(autoRun),
  }
}

/**
 * The closure table over `$`. It sits at module scope because the validator refuses a `$` handed
 * to a nested function. Every engine call the module makes is spelled here, one per member.
 */
function hostOf($: EngineInterface): Host {
  return {
    after: (ms: number, fn: () => void) => $.clock.after(ms, fn),
    compact: (instructions: string) => $.session.compact({ instructions }),
    usage: async () => {
      try {
        return usageTokensOf(await $.session.usage())
      } catch {
        return null
      }
    },
    runCommand: (command: string, args: string) => $.command.run({ command, args }),
    listCommands: () => $.command.list(),
    read: (path: string) => $.fs.read(path),
    exists: (path: string) => $.fs.exists(path),
    list: (path: string) => $.fs.list(path),
    root: () => $.session.root(),
    uiLog: (text: string, to?: 'debug' | 'transcript') => (to === undefined ? $.ui.log(text) : $.ui.log(text, { to })),
    background: async () => {
      try {
        // Claude Code sets this variable in a background session. The validator takes a literal name only.
        return Boolean(await $.env.get('CLAUDE_JOB_DIR'))
      } catch {
        return false
      }
    },
    sessionId: async () => {
      try {
        return await $.session.id()
      } catch {
        return null
      }
    },
    turns: async () => {
      try {
        return await $.session.turns()
      } catch {
        return 0
      }
    },
  }
}

export function register(on: On, options: PluginOptions) {
  void options
  registerDraftFeedback(on, options)
  registerBuildPlan(on, options)
  // AbovePrompt hooks nest first-outermost: the update card, then the feedback card, then the blocked banner.
  registerUpdateBanner(on, options)
  registerFeedbackCard(on, options)
  registerBlockedCard(on, options)
  registerAgentGuard(on, options)
  // `interactive` starts true: a module reload re-runs register() without a new session.start.
  const session: Session = {
    skillName: null,
    interactive: true,
    turnRunning: false,
    pendingQuestion: false,
    lastKey: null,
    timer: null,
    token: 0,
    planContext: 'none',
    armKey: null,
    planTimer: null,
    autoRun: null,
    autoTurn: null,
    liveAgents: new Set(),
    pendingAgents: new Set(),
    chainTurn: null,
    launchUntil: 0,
    launchCheck: null,
    chainLaunch: null,
    launchedAt: null,
    launchChain: null,
    prompts: 0,
    personPrompts: 0,
    boundaryStart: null,
    planLaunch: null,
    lastStop: null,
    noticeSinceStop: false,
    reentryQueued: false,
    heldResume: null,
    printedResume: null,
    settleTimer: null,
    unknownOriginLogged: false,
    chainArmKey: null,
  }

  /** The chain turn when it is unattended, or null. Only an unattended chain refuses questions and prompts. */
  const unattendedChain = (): ChainTurn | null => (session.chainTurn !== null && session.chainTurn.mode === 'unattended' ? session.chainTurn : null)

  /** Names the unattended chain turn that runs now, for a log line, or null. */
  const unattendedTurn = (): string | null => {
    const chain = unattendedChain()
    if (chain !== null) return `chain ${chain.runId}`
    return session.chainLaunch === null ? null : 'a chain this session launched'
  }

  /** Hands the unattended state to the build_plan permission step. */
  const syncUnattended = (): void => setUnattended(session.autoTurn !== null || unattendedTurn() !== null || session.planLaunch !== null)

  /** Sets or clears the plan-mode launch, and hands the unattended state to the build_plan permission step. */
  const setPlanLaunch = (state: Session['planLaunch']): void => {
    session.planLaunch = state
    syncUnattended()
  }

  /** Sets or clears the auto-turn flag, and hands it to the build_plan permission step. */
  const setAutoTurn = (run: AutoTurn | null): void => {
    session.autoTurn = run
    syncUnattended()
  }

  /** Sets or clears the chain turn, and hands the unattended flag to the build_plan permission step. */
  const setChainTurn = (run: ChainTurn | null): void => {
    session.chainTurn = run
    session.unknownOriginLogged = false
    syncUnattended()
  }

  /** Gives the launch prompt its wait from now on. The engine submits it just after the session start. */
  const closeLaunchWindow = (): void => {
    if (session.launchUntil > 0) session.launchUntil = Date.now() + LAUNCH_WINDOW_MS
  }

  /** Clears the launch flags of a chain and of a plan-mode plan, and drops a check that still runs. */
  const clearChainLaunch = (): void => {
    session.launchCheck = null
    session.launchChain = null
    session.chainLaunch = null
    setPlanLaunch(null)
  }

  /**
   * Checks one launch prompt and sets the flag when a plan chain starts with no person present. A resume names its
   * chain, so it needs no config key. A prompt or an end that arrives first drops the check. A prompt that starts no
   * chain and carries `--plan-mode` arms the plan dialogs of that plan, in a background session and in one that is
   * not interactive (`claude -p`).
   */
  const checkLaunch = (host: Host, launch: ChainLaunch | null, planMode: boolean): void => {
    let check: Promise<void> | null = null
    check = (async () => {
      const background = await host.background()
      const unattended = background && launch !== null && (await entersChain(host, launch))
      const resumed = unattended && launch !== null && launch.chain !== null ? await resumedChain(host, launch.chain) : null
      if (session.launchCheck !== check) return
      session.launchCheck = null
      if (!unattended || launch === null) {
        if (!planMode || (!background && session.interactive)) return
        setPlanLaunch('armed')
        host.uiLog(PLAN_LAUNCH_ARMED, 'debug')
        return
      }
      session.chainLaunch = launch.kind
      session.launchChain = resumed
      syncUnattended()
      host.uiLog(`${CHAIN_LOG_PREFIX} the launch prompt of a background session runs unattended`, 'debug')
    })()
    session.launchCheck = check
  }

  /** Cancels the settle wait of a held resume line. The held line itself stays. */
  const cancelSettle = (): void => {
    session.settleTimer?.cancel()
    session.settleTimer = null
  }

  /** Drops the held resume line and its wait, and the record of a printed one: the chain run moved on. */
  const dropHeld = (): void => {
    cancelSettle()
    session.heldResume = null
    session.printedResume = null
  }

  /** Prints the no-marker resume line of one chain, drops it, and records the print, so the run prints it once. */
  const printResume = (host: Host, run: ChainTurn): void => {
    const again = session.printedResume === run
    dropHeld()
    session.printedResume = run
    if (!again) host.uiLog(chainResumeLine('the turn ended with no marker', run))
  }

  /**
   * True for this module's own re-entry prompt: origin kind `plugin` with this plugin's name, and, when the prompt
   * names its command, the re-entry skill. Another plugin's prompt, or another command of this one, is not.
   */
  const isOwnReentry = (origin: unknown, command: unknown): boolean =>
    fieldOf(origin, 'kind') === 'plugin' &&
    fieldOf(origin, 'name') === PLUGIN_NAME &&
    (command === undefined || (session.skillName !== null && fieldOf(command, 'name') === session.skillName))

  /**
   * Goes on with a chain whose turn ended with no marker, when its state file moved on in that turn. The script
   * writes that file before it prints the marker, so the file is the record. The boundary checks it again.
   * A prompt that arrives during the reads wins: `prompts` is the count when the wait ended.
   *
   * @returns true when a boundary started
   */
  const recoverChain = async (host: Host, statePath: string, seenSeq: number, prompts: number): Promise<boolean> => {
    const token = session.token
    const next = chainNextOf((await readText(host, statePath)) ?? '', statePath)
    if (next === null || next.seq <= seenSeq) return false
    if (session.prompts !== prompts || !isCurrent(token, session.token) || session.turnRunning || session.pendingQuestion) return false
    const auto = 'autoMarker' in next ? parseAutoMarker(next.autoMarker) : null
    if ('autoMarker' in next && auto === null) return false
    host.uiLog(`${CHAIN_LOG_PREFIX} the turn ended with no marker; its state file moved on to seq ${next.seq}, so the chain goes on (state file ${statePath})`)
    clearChainLaunch()
    session.launchedAt = null
    dropHeld()
    if ('marker' in next) onChainMarker(host, next.marker)
    else if (auto !== null) {
      setChainTurn(null)
      onAutoMarker(host, auto)
    }
    return true
  }

  /** The end of a no-marker turn: the chain goes on from its state file, or its resume line prints. */
  const settleChain = (host: Host, run: ChainTurn): void => {
    const prompts = session.prompts
    void recoverChain(host, run.statePath, run.seq, prompts).then((went) => {
      if (!went && session.prompts === prompts && session.heldResume === run) printResume(host, run)
    })
  }

  /** The same wait for the start turn of a new chain, which the module has not seen a marker of. */
  const settleStart = (host: Host, since: Date): void => {
    cancelSettle()
    const timer = host.after(CHAIN_SETTLE_MS, () => {
      if (session.settleTimer !== timer || session.launchedAt !== since) return
      session.settleTimer = null
      const prompts = session.prompts
      void startedChainPath(host, since).then((path) => (path === null ? false : recoverChain(host, path, 0, prompts)))
    })
    session.settleTimer = timer
  }

  /**
   * Decides the no-marker resume line of a chain at a main-loop turn end, from the engine's background list.
   * Work in flight, or a notice already queued, holds the line: a later turn end decides. An empty list
   * prints it after the settle wait, unless a notice arrives first. With no `classic.Stop` for this turn end
   * the module cannot read the list, so it prints the line at once, as the module did before it read the list.
   * Only an agent whose turn it saw start and not end still holds the line then, and a debug line says so.
   */
  const decideResume = (host: Host, run: ChainTurn, stop: { tasks: number; crons: number } | null, noticed: boolean): void => {
    cancelSettle()
    session.heldResume = run
    if (stop === null) {
      if (session.liveAgents.size + session.pendingAgents.size === 0) return settleChain(host, run)
      host.uiLog(`${CHAIN_LOG_PREFIX} no stop event at this turn end and an agent still runs; a later turn end decides the resume line`, 'debug')
      return
    }
    // A cron alone does not hold the line: its next fire starts a turn, and that turn's prompt or start cancels the wait.
    if (stop.tasks > 0 || noticed) return
    const timer = host.after(CHAIN_SETTLE_MS, () => {
      if (session.settleTimer === timer && session.heldResume === run) settleChain(host, run)
    })
    session.settleTimer = timer
  }

  /** Logs a failure of one hook or of the boundary. Never throws. */
  const failed = (host: Host, where: string, why: string): void => {
    host.uiLog(`backlog loop: ${where} failed: ${why}`)
  }

  /** Cancels the wait of a plan-mode arming. The arming itself stays. */
  const cancelPlanWait = (): void => {
    session.planTimer?.cancel()
    session.planTimer = null
  }

  /** Leaves every dialog to the person again. */
  const disarm = (): void => {
    cancelPlanWait()
    session.planContext = 'none'
    session.chainArmKey = null
  }

  /**
   * Hands the plan dialogs back to a person who sent a prompt: clears every arming a re-entry set, and takes an auto-run
   * turn over, so its dialogs reach the person and are not denied. A plan-mode marker's arming stays, because the
   * person's next message is its trigger. `chainStays` is true when an unattended chain goes on in spite of the prompt.
   * Its design arming stays then, because without it the dialog would be denied, not left to the person.
   */
  const handBack = (host: Host, chainStays: boolean): void => {
    const reentered = session.planContext === 'loop' || session.planContext === AUTO_RUN_CONTEXT
    if (reentered || (session.chainArmKey !== null && !chainStays)) disarm()
    const run = session.autoTurn
    if (run === null) return
    setAutoTurn(null)
    host.uiLog(resumeLine(TYPED_TAKEOVER, run))
  }

  /** Arms the turn after a plan-mode marker. The arming expires when no turn starts in time. */
  const armPlanSession = (host: Host): void => {
    cancelPlanWait()
    session.planContext = 'plan-session'
    session.chainArmKey = null
    const timer = host.after(PLAN_SESSION_WAIT_MS, () => {
      // Only the arming this timer was set for may expire here.
      if (session.planTimer === timer) disarm()
    })
    session.planTimer = timer
  }

  /**
   * Releases the latch for one boundary, so the same marker printed again can start a new boundary.
   * Only a boundary's own arming is cleared: an older boundary must not wipe a newer plan-mode arming.
   */
  const release = (d: Descriptor): void => {
    // A failed chain boundary that still holds the latch ends its run's unattended turn: nothing re-enters it.
    const chain = unattendedChain()
    if (d.chainRun !== undefined && session.lastKey === d.key && chain !== null && chain.runId === d.chainRun) setChainTurn(null)
    session.lastKey = releaseLatch(session.lastKey, d.key)
    if (session.planContext === 'loop' || session.planContext === AUTO_RUN_CONTEXT) disarm()
    // A chain boundary clears only the 'plan-session' arming it set itself, never a plan-mode marker's.
    else if (session.planContext === 'plan-session' && session.chainArmKey === d.key) disarm()
  }

  /**
   * The boundary of one loop marker with items remaining. One read of the run file decides the arming
   * (armed when the run file holds plan_exit: true, or for a plan item in an older run file) and the
   * auto-turn flag (the file names an auto run). An unreadable file means neither.
   */
  const loopDescriptor = (marker: LoopMarker): Descriptor => ({
    key: keyOf(marker),
    runId: marker.runId,
    steer: () => steerText(marker),
    resolve: async (host) => {
      const armKeyMatches = session.armKey === keyOf(marker)
      const text = await readText(host, marker.statePath)
      const autoRunId = text === null ? null : loopReturnOf(text, marker.runId)
      const held = session.autoRun
      return {
        args: reentryArgs(marker.runId),
        arm: armKeyMatches && text !== null && runArmsPlanDialogs(text, marker.runId),
        auto: autoRunId === null ? null : { runId: autoRunId, statePath: held !== null && held.runId === autoRunId ? held.statePath : null },
      }
    },
    say: loopSay(marker.runId),
  })

  /** Resolves the re-entry skill from the command list and logs the result. */
  const resolveSkill = async (host: Host): Promise<void> => {
    session.skillName = skillNameOf(await host.listCommands())
    if (session.skillName === null) host.uiLog('backlog loop: no planwise skill found; re-entry disabled')
    else host.uiLog(`backlog loop: re-entry skill ${session.skillName}`, 'debug')
  }

  /** Arms the one pending timer. A newer boundary replaces it. */
  const schedule = (host: Host, d: Descriptor, token: number, deferrals: number, ms: number): void => {
    session.timer?.cancel()
    session.timer = host.after(ms, () => {
      void boundary(host, d, token, deferrals).then(undefined, (err: unknown) => {
        release(d)
        host.uiLog(d.say.failed(String(err)))
      })
    })
  }

  /** Defers the boundary, or gives up at the cap and releases the latch. */
  const retry = (host: Host, d: Descriptor, token: number, deferrals: number, step: BoundaryStep): void => {
    if (step === 'abandon') {
      host.uiLog(d.say.abandoned())
      release(d)
      return
    }
    schedule(host, d, token, deferrals + 1, DEFER_MS)
  }

  /** Latches one boundary, invalidates any older one and schedules it. `armed` lets it arm a plan dialog. */
  const begin = (host: Host, d: Descriptor, armed: boolean): void => {
    session.lastKey = d.key
    session.token += 1
    session.armKey = armed ? d.key : null
    schedule(host, d, session.token, 0, 0)
  }

  /** Compacts, then re-enters the handler. Defers while a turn or a question is still open. */
  const boundary = async (host: Host, d: Descriptor, token: number, deferrals: number): Promise<void> => {
    if (!isCurrent(token, session.token)) return
    const step = stepOf({ turnRunning: session.turnRunning, pendingQuestion: session.pendingQuestion, deferrals, max: MAX_DEFERRALS })
    if (step !== 'go') return retry(host, d, token, deferrals, step)
    if (session.boundaryStart?.token !== token) session.boundaryStart = { token, personPrompts: session.personPrompts }
    const personPrompts = session.boundaryStart.personPrompts
    if (session.skillName === null) await resolveSkill(host)
    const skillName = session.skillName
    if (skillName === null) {
      const line = d.say.unrun()
      if (line !== null) host.uiLog(line)
      return release(d)
    }
    if (d.admit !== undefined) {
      if (!(await d.admit(host))) return release(d)
      if (!isCurrent(token, session.token)) return
    }
    // The gate runs after the admit check. A skip goes straight on to resolve, with no compaction.
    const gated = d.gate === undefined ? null : await d.gate(host)
    if (d.gate !== undefined && !isCurrent(token, session.token)) return
    let skipped: string | undefined = gated ?? undefined
    if (gated === null) {
      try {
        skipped = (await host.compact(d.steer())).skip
      } catch {
        // Compaction rejects while a turn still runs: treat it as a deferral.
        return retry(host, d, token, deferrals, stepOf({ turnRunning: true, pendingQuestion: false, deferrals, max: MAX_DEFERRALS }))
      }
    }
    // Nothing is awaited between the checks below and the re-entry.
    const entry = await d.resolve(host)
    if (!isCurrent(token, session.token)) return
    if (entry === null) return release(d)
    // With no compaction to reject it, a turn or a question opened during the reads still defers the re-entry.
    if (gated !== null) {
      const again = stepOf({ turnRunning: session.turnRunning, pendingQuestion: session.pendingQuestion, deferrals, max: MAX_DEFERRALS })
      if (again !== 'go') return retry(host, d, token, deferrals, again)
    }
    host.uiLog(d.say.compacted(skipped))
    // The only sets of 'loop' and 'auto-run', and only while the session is idle. A run-phase re-entry
    // gets the auto-run context. Otherwise the re-entered turn is armed when the run file holds
    // plan_exit: true, or for a plan item in an older run file. A person who sent a prompt since this boundary
    // began is present, so nothing is armed. An unattended chain's design turn is the exception: its flag is set
    // again below, and an unarmed dialog would be denied there.
    disarm()
    const idle = !session.turnRunning && !session.pendingQuestion
    const typed = session.personPrompts !== personPrompts
    if (entry.runPhase === true && idle && !typed) session.planContext = AUTO_RUN_CONTEXT
    else if (entry.planSession === true && idle && (!typed || entry.chain?.mode === 'unattended')) {
      // A chain's design turn: its plan dialogs are answered as a plan-mode turn's are.
      session.planContext = 'plan-session'
      session.chainArmKey = d.key
      // The arming expires when no turn starts in time, as a plan-mode marker's does.
      const key = d.key
      const timer = host.after(PLAN_SESSION_WAIT_MS, () => {
        if (session.planTimer === timer && session.chainArmKey === key) disarm()
      })
      session.planTimer = timer
    } else if (entry.arm && session.armKey === d.key && idle && !typed) session.planContext = 'loop'
    // The handler prints its marker after the work it waits on. An agent still tracked at this
    // re-entry must not hold back the re-entered turn's resume line, so the boundary clears both sets.
    session.liveAgents.clear()
    session.pendingAgents.clear()
    // The auto-turn flag is set just before the command: its own turn end clears it. A prompt the person sent
    // meanwhile takes the turn over, as it does inside the turn.
    const autoEntry = entry.auto ?? null
    const auto = typed ? null : autoEntry
    if (typed && autoEntry !== null) host.uiLog(resumeLine(TYPED_TAKEOVER, autoEntry))
    setAutoTurn(auto)
    // A chain re-entry sets its chain turn the same way. Its mode decides whether the turn is unattended.
    const chain = entry.chain ?? null
    if (chain !== null) {
      dropHeld()
      setChainTurn(chain)
    }
    await host.runCommand(skillName, entry.args).then(
      () => host.uiLog(d.say.resolved()),
      (err: unknown) => {
        // A late rejection clears only the flag this re-entry set, never a newer one.
        if (auto !== null && session.autoTurn === auto) setAutoTurn(null)
        if (chain !== null && session.chainTurn === chain) setChainTurn(null)
        release(d)
        host.uiLog(d.say.rejected(err instanceof Error ? err.message : String(err)))
      },
    )
  }

  /** An auto marker on the final line. An ended run clears the memory; a live one starts a boundary. */
  const onAutoMarker = (host: Host, marker: AutoMarker): void => {
    if (ENDED_PHASES.includes(marker.phase)) {
      session.autoRun = null
      // An agent whose turn never completed must not hold back a later run's resume line.
      session.liveAgents.clear()
      session.pendingAgents.clear()
      return
    }
    const decision = decideAuto({ marker, lastKey: session.lastKey, turnRunning: false, pendingQuestion: session.pendingQuestion })
    if (decision.action === 'none') return
    session.autoRun = { runId: marker.runId, statePath: marker.statePath }
    begin(host, autoDescriptor(marker), true)
  }

  /** A chain marker on the final line. An ended chain clears the memory and the flag; a live one starts a boundary. */
  const onChainMarker = (host: Host, marker: ChainMarker): void => {
    if (ENDED_CHAIN_STAGES.includes(marker.stage)) {
      setChainTurn(null)
      session.liveAgents.clear()
      session.pendingAgents.clear()
      return
    }
    const decision = decideChain({ marker, lastKey: session.lastKey, turnRunning: false, pendingQuestion: session.pendingQuestion })
    if (decision.action === 'none') return
    begin(host, chainDescriptor(marker), true)
  }

  /** A loop marker with nothing remaining. Only a run file that names an auto run starts a boundary. */
  const onLoopEnd = async (host: Host, marker: LoopMarker): Promise<void> => {
    const autoRunId = await autoRunOf(host, marker)
    if (autoRunId === null) return
    const autoRun = session.autoRun
    if (autoRun === null || autoRun.runId !== autoRunId) {
      host.uiLog(resumeLine(`loop run ${marker.runId} ended for run ${autoRunId}, but this session holds no state file for it`, { runId: autoRunId, statePath: null }))
      return
    }
    const d = loopReturnDescriptor(marker, autoRun)
    if (session.lastKey === d.key) return
    begin(host, d, false)
  }

  on('session.start', async ($, e, next) => {
    disarm()
    clearChainLaunch()
    // The window stays open until every start hook has run. A session that holds a prompt already was reloaded or restarted.
    session.launchUntil = Number.POSITIVE_INFINITY
    if ((await hostOf($).turns()) > 0) session.launchUntil = 0
    const draftHost = draftFeedbackHostOf($)
    const blockedHost = blockedHostOf($)
    // Resolves the config and registers the tool. It offers no card: see the callback below.
    await draftFeedbackStart(draftHost)
    // Arms a timer and returns: the network and the upgrade run after session.start. The callback
    // runs once the check has settled, or at its cap, so the update card draws before a feedback
    // card and no card changes under a hotkey. Neither call is awaited: a slow count script must
    // not hold the steps below.
    updateCheckStart(updateCheckHostOf($), e.isInteractive !== false, options, () => {
      void offerQueuedDraft(draftHost)
      void recountBlocked(blockedHost, draftsDirOf())
    })
    await buildPlanStart(buildPlanHostOf($))
    session.interactive = e.isInteractive !== false
    await resolveSkill(hostOf($))
    const started = await next(e)
    closeLaunchWindow()
    return started
  }).catch(($, e, next) => {
    failed(hostOf($), 'session.start hook', failureText(next.error))
    closeLaunchWindow()
    return next(e)
  })

  on('turn.start', ($, e, next) => {
    // A subagent's turn also raises turn.start, with agentId set. It never counts as a main-loop turn.
    if (e.agentId !== undefined) {
      // A new turn of a finished agent counts it as live again, once.
      session.pendingAgents.delete(e.agentId)
      session.liveAgents.add(e.agentId)
      return next(e)
    }
    // A main-loop turn start is the wake of every finished agent's notification.
    session.pendingAgents.clear()
    session.lastStop = null
    session.turnRunning = true
    // A started turn ends with its own turn end, which decides a held resume line again: the settle wait stops here.
    cancelSettle()
    // A queued re-entry has run once a turn starts that is not a notice wake. A wake's text opens with its notice tag.
    const text = fieldOf(e, 'text')
    if (typeof text !== 'string' || !text.startsWith('<task-notification>')) session.reentryQueued = false
    // The opted-in turn may outlast the wait. Its own turn.complete clears the arming.
    cancelPlanWait()
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'turn.start hook', failureText(next.error))
    return next(e)
  })

  // Unmatched, and the only registration of this event in the module. The main loop's `classic.Stop` carries
  // the engine's list of running background work (shell, monitor, subagent and workflow tasks) and its crons.
  // A subagent's stop names its `agent_id` and is not a main-loop turn end.
  on('classic.Stop', ($, e, next) => {
    if (fieldOf(e, 'agent_id') === undefined || fieldOf(e, 'agent_id') === null) {
      session.lastStop = { tasks: countOf(fieldOf(e, 'background_tasks')), crons: countOf(fieldOf(e, 'session_crons')) }
      // A re-entry prompt raised before this stop has not run yet, so it still counts.
      session.noticeSinceStop = session.reentryQueued
    }
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'classic.Stop hook', failureText(next.error))
    return next(e)
  })

  // Unmatched, and the only registration of this event in the module. The prompt's origin says who raised it.
  // A prompt the person types (`composer`) takes an unattended chain over and clears its flag. In an attended
  // chain it prints a held resume line now, since the person is present, and drops it. Every other prompt keeps
  // the flag and starts a turn whose end decides a held resume line again, so it cancels the settle wait and counts
  // as a wake. A prompt from the person, typed or sent by Remote Control, also hands the plan dialogs of a re-entered
  // turn back and takes an auto-run turn over. A completion notice (`task-notification`) and the module's own
  // re-entry need nothing more. Any other origin, another plugin's prompt among them, is logged once.
  on('prompt.submit', ($, e, next) => {
    // Every way out of this hook goes through here. A chain prompt from the person, or this module's own re-entry,
    // carries the chain note. A `--plan-mode` launch with no person at the dialog carries its own. Text from any other
    // sender, such as another session or a channel, never does: the note speaks for the person.
    const enter = () => {
      const from = fieldOf(e, 'origin')
      const trusted = PERSON_ORIGINS.includes(fieldOf(from, 'kind')) || isOwnReentry(from, fieldOf(e, 'command'))
      const chainEntry = trusted ? chainLaunchOf(fieldOf(e, 'text')) : null
      if (chainEntry === null && !planMode) return next(e)
      const host = hostOf($)
      const noteOf = async (): Promise<string | null> => {
        if (chainEntry !== null && (await entersChain(host, chainEntry))) return CHAIN_NOTES[chainEntry.kind]
        return planMode && (!session.interactive || (await host.background())) ? PLAN_LAUNCH_NOTE : null
      }
      return noteOf().then((note) => next(note === null ? e : { ...e, context: [...(e.context ?? []), note] }))
    }
    const origin = fieldOf(e, 'origin')
    const kind = fieldOf(origin, 'kind')
    const chain = unattendedChain()
    session.prompts += 1
    // The person's own prompt may start a chain, in a terminal or in the background. Any other of their prompts ends the wait for one.
    if (PERSON_ORIGINS.includes(kind)) session.launchedAt = chainLaunchOf(fieldOf(e, 'text'))?.kind === 'start' ? new Date() : null
    // The launch prompt of `claude --bg` reads `composer`, as a typed one does. Only its place in the session tells them apart.
    const first = Date.now() < session.launchUntil
    const launch = first ? chainLaunchOf(fieldOf(e, 'text')) : null
    const planMode = first && PLAN_LAUNCH_ORIGINS.includes(kind) && planModeLaunchOf(fieldOf(e, 'text'))
    session.launchUntil = 0
    if (kind === 'composer') clearChainLaunch()
    // The flag approved the plan of its own launch prompt. Only a completion notice carries that work on.
    if (kind !== 'task-notification') setPlanLaunch(null)
    if (PERSON_ORIGINS.includes(kind)) {
      session.personPrompts += 1
      handBack(hostOf($), chain !== null && kind !== 'composer')
    }
    if (launch !== null || planMode) checkLaunch(hostOf($), launch, planMode)
    if (kind === 'composer') {
      const held = session.heldResume
      if (chain !== null) {
        setChainTurn(null)
        dropHeld()
        hostOf($).uiLog(chainResumeLine('a typed prompt took over the unattended chain, so this turn is attended', chain))
      } else if (held !== null) {
        dropHeld()
        hostOf($).uiLog(chainResumeLine('a typed prompt arrived while the chain waited on background work', held))
      }
      return enter()
    }
    session.noticeSinceStop = true
    cancelSettle()
    if (kind === 'task-notification') return enter()
    if (isOwnReentry(origin, fieldOf(e, 'command'))) {
      session.reentryQueued = true
      return enter()
    }
    if (chain !== null && !session.unknownOriginLogged) {
      session.unknownOriginLogged = true
      const label = kind === 'plugin' ? `plugin ${String(fieldOf(origin, 'name'))}` : String(kind)
      hostOf($).uiLog(`${CHAIN_LOG_PREFIX} a prompt of unknown origin ${label} kept the unattended chain flag of chain ${chain.runId}`)
    }
    return enter()
  }).catch(($, e, next) => {
    failed(hostOf($), 'prompt.submit hook', failureText(next.error))
    return next(e)
  })

  // The matcher is required: the engine refuses a second unmatched tool.call hook in one module,
  // and agent-guard.ts already holds the unmatched one. The refusal unloads the whole module.
  on('tool.call', { tool: 'AskUserQuestion' }, async ($, e, next) => {
    if (e.agentId !== undefined) return next(e)
    // An auto-run turn of the main loop has no one to answer. The refusal opens no question.
    if (session.autoTurn !== null) {
      hostOf($).uiLog(`${AUTO_LOG_PREFIX} refused AskUserQuestion in an unattended turn of run ${session.autoTurn.runId}`)
      return { deny: QUESTION_DENIED }
    }
    if (session.launchCheck !== null) await session.launchCheck
    // An unattended chain turn has no one to answer either. An attended chain's question reaches the person.
    const chain = unattendedChain()
    if (chain !== null) {
      hostOf($).uiLog(`${CHAIN_LOG_PREFIX} refused AskUserQuestion in an unattended turn of chain ${chain.runId}`)
      return { deny: CHAIN_QUESTION_DENIED }
    }
    // No boundary set a chain turn for the launch prompt. Its question would wait with no end.
    if (session.chainLaunch !== null) {
      hostOf($).uiLog(`${CHAIN_LOG_PREFIX} refused AskUserQuestion in an unattended turn of ${unattendedTurn()}`)
      return { deny: session.chainLaunch === 'start' ? CHAIN_START_QUESTION_DENIED : CHAIN_QUESTION_DENIED }
    }
    session.pendingQuestion = true
    try {
      return await next(e)
    } finally {
      session.pendingQuestion = false
    }
  }).catch(($, e, next) => {
    failed(hostOf($), 'tool.call hook', failureText(next.error))
    return next(e)
  })

  on('turn.complete', ($, e, next) => {
    if (e.agentId !== undefined) {
      // The agent stays counted until its notification wakes the main loop.
      if (session.liveAgents.delete(e.agentId)) session.pendingAgents.add(e.agentId)
      return next(e)
    }
    // Not awaited: a block written during this turn shows once the count returns.
    const blockedHost = blockedHostOf($)
    void currentDraftsDir(draftFeedbackHostOf($)).then((dir) => recountBlocked(blockedHost, dir))
    session.turnRunning = false
    // An arming covers one main-loop turn: every main-loop turn end clears it before any new set.
    disarm()
    // So does the auto-turn flag. A turn of the run that ends on another reason, or with no marker, logs the resume line.
    const autoTurn = session.autoTurn
    setAutoTurn(null)
    // An unattended chain keeps its flag across an answer end in an interactive session while the chain is live:
    // a background notice may wake its next turn. Any other end stops the chain, and an attended chain's turn ends here.
    // The engine's background list of this turn end is read and consumed first.
    const chainTurn = session.chainTurn
    const stop = session.lastStop
    const noticed = session.noticeSinceStop
    session.lastStop = null
    session.noticeSinceStop = false
    if (chainTurn !== null && (unattendedChain() === null || e.reason !== 'answer' || !session.interactive)) setChainTurn(null)
    // The launch flag follows the same rule: an answer end keeps it, for a turn that a background notice wakes.
    if (e.reason !== 'answer' || !session.interactive) {
      clearChainLaunch()
      session.launchedAt = null
    }
    // A turn that ends on another reason, or in a session that is not interactive, logs the resume line of its chain
    // turn below, or else of a line still held from an earlier turn end, and drops the held line.
    const stopped = chainTurn ?? session.heldResume
    if (e.reason !== 'answer' || !session.interactive) dropHeld()
    if (e.reason !== 'answer') {
      if (autoTurn !== null) hostOf($).uiLog(resumeLine(`the turn ended on ${e.reason}`, autoTurn))
      if (stopped !== null) hostOf($).uiLog(chainResumeLine(`the turn ended on ${e.reason}`, stopped))
      return next(e)
    }
    // A session that is not interactive starts no boundary, so a turn of the run stops here.
    if (!session.interactive) {
      if (autoTurn !== null) hostOf($).uiLog(resumeLine('an auto run needs an interactive session', autoTurn))
      if (stopped !== null) hostOf($).uiLog(chainResumeLine('a plan chain needs an interactive session', stopped))
      return next(e)
    }
    // First the auto marker, which counts only on the final line. It ends any chain turn.
    const auto = parseAutoMarker(e.answer)
    if (auto !== null) {
      setChainTurn(null)
      clearChainLaunch()
      session.launchedAt = null
      dropHeld()
      onAutoMarker(hostOf($), auto)
      return next(e)
    }
    // Then the chain marker, also on the final line only, before the loop marker.
    // Only the final line counts: another session may quote a chain's marker. A lost marker goes to the state file below.
    const chainMarker = parseChainMarker(e.answer)
    if (chainMarker !== null) {
      // The marker's boundary sets the chain turn of the next turn, by the mode its state file gives.
      clearChainLaunch()
      session.launchedAt = null
      dropHeld()
      onChainMarker(hostOf($), chainMarker)
      return next(e)
    }
    const marker = parseLoopMarker(e.answer)
    // A background agent of the turn may still run. Its notification wakes the main loop, so say that instead.
    if (autoTurn !== null && marker === null) hostOf($).uiLog(noMarkerLine(autoTurn, session.liveAgents.size, session.pendingAgents.size))
    // A turn end with no marker decides the resume line of this chain turn, or of a chain whose line is still
    // held from an earlier turn end, attended or unattended alike. The unattended flag stays. A line printed for
    // this chain run is not decided again. A loop marker stops the chain: it clears the flag and drops any held line.
    // A run whose line printed is still decided: its state file may move on later, and the line prints once.
    const resumeRun = chainTurn ?? session.heldResume ?? session.launchChain
    const idle = !noticed && (stop === null ? session.liveAgents.size + session.pendingAgents.size === 0 : stop.tasks === 0)
    if (resumeRun !== null && marker === null) decideResume(hostOf($), resumeRun, stop, noticed)
    else if (marker === null && session.launchedAt !== null && idle) settleStart(hostOf($), session.launchedAt)
    if (marker !== null) {
      clearChainLaunch()
      session.launchedAt = null
      if (chainTurn !== null) setChainTurn(null)
      dropHeld()
    }
    // The loop end goes to its own check before decide(), which answers 'remaining-zero' for it. Not awaited.
    if (marker !== null && marker.remaining === 0) {
      const host = hostOf($)
      void onLoopEnd(host, marker).then(undefined, (err: unknown) => failed(host, 'loop end', String(err)))
      return next(e)
    }
    // turnRunning is false here by construction; a pending question still defers, and the boundary re-checks both.
    const decision = decide({ marker, lastKey: session.lastKey, turnRunning: false, pendingQuestion: session.pendingQuestion })
    if (marker !== null && decision.action !== 'none') {
      begin(hostOf($), loopDescriptor(marker), endsOnLoopMarker(e.answer))
    } else if (marker === null && isPlanModeMarker(e.answer)) {
      armPlanSession(hostOf($))
    }
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'turn.complete hook', failureText(next.error))
    return next(e)
  })

  // Unmatched, and the only registration of this event in the module. The two plan tools take the
  // plan-dialog path. In an auto-run turn no one answers a prompt, so any prompt the module does not
  // answer is denied, for the main loop and for a subagent alike. Outside one, every such prompt is left alone.
  on('classic.PermissionRequest', async ($, e, next) => {
    const host = hostOf($)
    if (session.launchCheck !== null) await session.launchCheck
    if (!PLAN_TOOLS.includes(e.tool_name)) {
      if (session.autoTurn === null) {
        // An attended chain, and a session with no chain, leave the prompt to the person.
        const turn = unattendedTurn()
        if (turn === null) return next(e)
        host.uiLog(`${CHAIN_LOG_PREFIX} denied the permission prompt for ${e.tool_name} in an unattended turn of ${turn}`)
        const start = unattendedChain() === null && session.chainLaunch === 'start'
        return { decision: { behavior: 'deny', message: start ? chainStartPermissionDenied(e.tool_name) : chainPermissionDenied(e.tool_name) } }
      }
      host.uiLog(`${AUTO_LOG_PREFIX} denied the permission prompt for ${e.tool_name} in an unattended turn of run ${session.autoTurn.runId}`)
      return { decision: { behavior: 'deny', message: permissionDenied(e.tool_name) } }
    }
    // A subagent's ask is never answered here.
    // A resume launch may run the design turn, whose plan dialogs the design boundary would have armed.
    // A `--plan-mode` launch with no person at the dialog approved its one plan in the prompt.
    const launched = session.chainLaunch === 'resume' || session.planLaunch === 'armed'
    const armed = session.planContext === 'none' && launched ? 'plan-session' : session.planContext
    const context = e.agent_id === undefined ? armed : 'none'
    const answer = decidePlanExit({ tool: e.tool_name, context })
    if (answer.action === 'next') {
      if (session.autoTurn !== null) {
        host.uiLog(`${AUTO_LOG_PREFIX} denied the permission prompt for ${e.tool_name} in an unattended turn of run ${session.autoTurn.runId}`)
        return { decision: { behavior: 'deny', message: planDialogDenied(e.tool_name) } }
      }
      const turn = unattendedTurn()
      if (turn !== null) {
        host.uiLog(`${CHAIN_LOG_PREFIX} denied the permission prompt for ${e.tool_name} in an unattended turn of ${turn}`)
        return { decision: { behavior: 'deny', message: chainPlanDialogDenied(e.tool_name) } }
      }
      host.uiLog(LEFT_TO_USER, 'debug')
      return next(e)
    }
    host.uiLog(answeredLine(e.tool_name, context))
    return { decision: answer.decision }
  }).catch(($, e, next) => {
    failed(hostOf($), 'classic.PermissionRequest hook', failureText(next.error))
    return next(e)
  })

  // This event fires only for a call that succeeded. Leaving plan mode uses up the one plan the flag approved.
  on('classic.PostToolUse', { tool_name: 'ExitPlanMode' }, ($, e, next) => {
    const agent = fieldOf(e, 'agent_id')
    if ((agent === undefined || agent === null) && session.planLaunch === 'armed') setPlanLaunch('used')
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'classic.PostToolUse hook', failureText(next.error))
    return next(e)
  })

  // The matcher keeps this hook off every other tool's check. Core decides first, and only its ask is answered.
  on('tool.check', { tool: 'Workflow' }, async ($, e, next) => {
    const host = hostOf($)
    const core = await next(e)
    const answer = decideWorkflow({ tool: e.tool, input: e.input, toolUseId: e.tool_use_id, agentId: e.agentId, coreDecision: core.decision })
    if (answer.action === 'next') {
      host.uiLog(LEFT_AS_DECIDED, 'debug')
      return core
    }
    host.uiLog(workflowAnsweredLine(answer.name))
    return answer.decision
  }).catch(($, e, next) => {
    failed(hostOf($), 'tool.check hook', failureText(next.error))
    return next(e)
  })

  on('classic.SessionEnd', ($, e, next) => {
    session.timer?.cancel()
    session.timer = null
    session.token += 1
    disarm()
    session.armKey = null
    setChainTurn(null)
    session.launchUntil = 0
    clearChainLaunch()
    dropHeld()
    session.reentryQueued = false
    setAutoTurn(null)
    session.liveAgents.clear()
    session.pendingAgents.clear()
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'classic.SessionEnd hook', failureText(next.error))
    return next(e)
  })
}
