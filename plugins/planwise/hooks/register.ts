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
import { findConfig, readScalar, resolvePlansDir } from './feedback/config-read.ts'
import { recountBlocked } from './feedback/blocked.ts'
import { register as registerFeedbackCard } from './feedback-card.tsx'
import { register as registerUpdateBanner } from './update-banner.tsx'
import { hostOf as updateCheckHostOf, onSessionStart as updateCheckStart } from './update-check.ts'
import { failureText, isCurrent, keyOf, releaseLatch, stepOf } from './loop/boundary.ts'
import type { BoundaryStep } from './loop/boundary.ts'
import { decide } from './loop/decide.ts'
import { DEFER_MS, MAX_DEFERRALS } from './loop/names.ts'
import type { LoopMarker } from './loop/parse-marker.ts'
import { parseLoopMarker } from './loop/parse-marker.ts'
import { reentryArgs, skillNameOf } from './loop/reentry.ts'
import { steerText } from './loop/steer-text.ts'
import { decide as decidePlanExit, nextIsPlanItem } from './plan-exit/decide.ts'
import type { PlanContext } from './plan-exit/decide.ts'
import { endsOnLoopMarker, isPlanModeMarker } from './plan-exit/marker.ts'
import { AUTO_RUN_CONTEXT, LEFT_TO_USER, PLAN_SESSION_WAIT_MS, answeredLine } from './plan-exit/names.ts'
import { decide as decideWorkflow } from './workflow-approval/decide.ts'
import { LEFT_AS_DECIDED, answeredLine as workflowAnsweredLine } from './workflow-approval/names.ts'

type Host = {
  after: (ms: number, fn: () => void) => Timer
  compact: (instructions: string) => Promise<{ skip?: string }>
  runCommand: (command: string, args: string) => Promise<unknown>
  listCommands: () => Promise<CommandInfo[]>
  read: (path: string) => Promise<unknown>
  exists: ConfigFs['exists']
  list: ConfigFs['list']
  root: () => Promise<string>
  uiLog: (text: string, to?: 'debug' | 'transcript') => void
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
   * command runs; cleared at every main-loop turn end and at session end.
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
}

/** The auto run one turn belongs to. The state path is null when this session holds no state file for it. */
type AutoTurn = { runId: string; statePath: string | null }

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
type Entry = { args: string; arm: boolean; runPhase?: boolean; auto?: AutoTurn | null }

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
  `Add an allow rule for ${tool} to run it without a prompt, or stop the run and give this as the stop reason.`

/** The deny message a plan dialog the module cannot answer gets in an unattended turn. */
const planDialogDenied = (tool: string): string =>
  `${tool} opens a plan dialog that no one answers in an unattended auto run. ` +
  'Continue without it, or stop the run and give this as the stop reason.'

/** The refusal a question gets in an unattended turn. The model reads it as the tool's error. */
const QUESTION_DENIED =
  'AskUserQuestion is refused in an unattended auto run: no one is present to answer. ' +
  'Take the default the handler names for this question, or stop the run and give the question as the stop reason.'

/**
 * One boundary: the latch key, the run id, the steer text and the two checks around compaction.
 * The loop marker, the auto-run marker and the auto-run loop end each build one.
 */
type Descriptor = {
  key: string
  runId: string
  /** Runs before compaction. False logs its own note, releases the latch and compacts nothing. Absent means admitted. */
  admit?: (host: Host) => Promise<boolean>
  /** The compaction instructions, built after the admit check passed. */
  steer: () => string
  /** Runs after compaction. Null logs its own note, releases the latch and runs nothing. */
  resolve: (host: Host) => Promise<Entry | null>
  say: Say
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
 * Whether the first loop iteration of the backlog phase queues a plan item. A missing config or loop
 * run file logs one note and answers no, so that turn is not armed. The command still runs.
 */
const backlogPlanNext = async (host: Host, loopRunId: string): Promise<boolean> => {
  const path = await loopRunPath(host, loopRunId)
  const text = path === null ? null : await readText(host, path)
  if (text === null) {
    host.uiLog(`${AUTO_LOG_PREFIX} ${path === null ? 'no planwise config found' : `loop run file ${path} is unreadable`}; the first loop iteration is not armed`)
    return false
  }
  return nextIsPlanItem(text, loopRunId)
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
      const arm = checked.target.kind === 'backlog' && (await backlogPlanNext(host, checked.target.loopRunId))
      // The run phase re-enters with the auto-run plan context. The backlog phase keeps the loop's rule.
      return { args: checked.args, arm, runPhase: checked.target.kind === 'run', auto: run }
    },
    say: autoSay(run),
  }
}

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
    runCommand: (command: string, args: string) => $.command.run({ command, args }),
    listCommands: () => $.command.list(),
    read: (path: string) => $.fs.read(path),
    exists: (path: string) => $.fs.exists(path),
    list: (path: string) => $.fs.list(path),
    root: () => $.session.root(),
    uiLog: (text: string, to?: 'debug' | 'transcript') => (to === undefined ? $.ui.log(text) : $.ui.log(text, { to })),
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
  }

  /** Sets or clears the auto-turn flag, and hands it to the build_plan permission step. */
  const setAutoTurn = (run: AutoTurn | null): void => {
    session.autoTurn = run
    setUnattended(run !== null)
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
  }

  /** Arms the turn after a plan-mode marker. The arming expires when no turn starts in time. */
  const armPlanSession = (host: Host): void => {
    cancelPlanWait()
    session.planContext = 'plan-session'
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
    session.lastKey = releaseLatch(session.lastKey, d.key)
    if (session.planContext === 'loop' || session.planContext === AUTO_RUN_CONTEXT) disarm()
  }

  /**
   * The boundary of one loop marker with items remaining. One read of the run file decides the arming
   * (the next queued item is a plan item) and the auto-turn flag (the file names an auto run).
   * An unreadable file means neither.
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
        arm: armKeyMatches && text !== null && nextIsPlanItem(text, marker.runId),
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
    let skipped: string | undefined
    try {
      skipped = (await host.compact(d.steer())).skip
    } catch {
      // Compaction rejects while a turn still runs: treat it as a deferral.
      return retry(host, d, token, deferrals, stepOf({ turnRunning: true, pendingQuestion: false, deferrals, max: MAX_DEFERRALS }))
    }
    // Nothing is awaited between the checks below and the re-entry.
    const entry = await d.resolve(host)
    if (!isCurrent(token, session.token)) return
    if (entry === null) return release(d)
    host.uiLog(d.say.compacted(skipped))
    // The only sets of 'loop' and 'auto-run', and only while the session is idle. A run-phase re-entry
    // gets the auto-run context. Otherwise the re-entered turn is armed for a plan item.
    disarm()
    const idle = !session.turnRunning && !session.pendingQuestion
    if (entry.runPhase === true && idle) session.planContext = AUTO_RUN_CONTEXT
    else if (entry.arm && session.armKey === d.key && idle) session.planContext = 'loop'
    // The handler prints its marker after the work it waits on. An agent still tracked at this
    // re-entry must not hold back the re-entered turn's resume line, so the boundary clears both sets.
    session.liveAgents.clear()
    session.pendingAgents.clear()
    // The auto-turn flag is set just before the command: its own turn end clears it.
    const auto = entry.auto ?? null
    setAutoTurn(auto)
    await host.runCommand(skillName, entry.args).then(
      () => host.uiLog(d.say.resolved()),
      (err: unknown) => {
        // A late rejection clears only the flag this re-entry set, never a newer one.
        if (auto !== null && session.autoTurn === auto) setAutoTurn(null)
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
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'session.start hook', failureText(next.error))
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
    session.turnRunning = true
    // The opted-in turn may outlast the wait. Its own turn.complete clears the arming.
    cancelPlanWait()
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'turn.start hook', failureText(next.error))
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
    if (e.reason !== 'answer') {
      if (autoTurn !== null) hostOf($).uiLog(resumeLine(`the turn ended on ${e.reason}`, autoTurn))
      return next(e)
    }
    // A session that is not interactive starts no boundary, so a turn of the run stops here.
    if (!session.interactive) {
      if (autoTurn !== null) hostOf($).uiLog(resumeLine('an auto run needs an interactive session', autoTurn))
      return next(e)
    }
    // First the auto marker, which counts only on the final line.
    const auto = parseAutoMarker(e.answer)
    if (auto !== null) {
      onAutoMarker(hostOf($), auto)
      return next(e)
    }
    const marker = parseLoopMarker(e.answer)
    // A background agent of the turn may still run. Its notification wakes the main loop, so say that instead.
    if (autoTurn !== null && marker === null) hostOf($).uiLog(noMarkerLine(autoTurn, session.liveAgents.size, session.pendingAgents.size))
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
    if (!PLAN_TOOLS.includes(e.tool_name)) {
      if (session.autoTurn === null) return next(e)
      host.uiLog(`${AUTO_LOG_PREFIX} denied the permission prompt for ${e.tool_name} in an unattended turn of run ${session.autoTurn.runId}`)
      return { decision: { behavior: 'deny', message: permissionDenied(e.tool_name) } }
    }
    // A subagent's ask is never answered here.
    const context = e.agent_id === undefined ? session.planContext : 'none'
    const answer = decidePlanExit({ tool: e.tool_name, context })
    if (answer.action === 'next') {
      if (session.autoTurn !== null) {
        host.uiLog(`${AUTO_LOG_PREFIX} denied the permission prompt for ${e.tool_name} in an unattended turn of run ${session.autoTurn.runId}`)
        return { decision: { behavior: 'deny', message: planDialogDenied(e.tool_name) } }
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
    setAutoTurn(null)
    session.liveAgents.clear()
    session.pendingAgents.clear()
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'classic.SessionEnd hook', failureText(next.error))
    return next(e)
  })
}
