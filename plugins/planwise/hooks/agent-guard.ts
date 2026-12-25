// Guard for two planwise agents. Nine checks: eight scoped to a planwise:task-runner, and one, the
// reviewer check, scoped to a planwise:release-reviewer:
//
// - spawn-prompt: an Agent call for planwise:task-runner whose prompt lacks a runner clause
//   (references/agent-orchestration-delegated.md §1.8; Part-2 §1.17.5; Part-3 §1.23, §1.27.1, §1.29.1).
//   The clause list only reports.
// - ready-prompt: the same call, when the preflight script's prompt check finds a surviving
//   placeholder or a missing canonical HARD CONSTRAINT. It is refused at every value. A check
//   that cannot run logs one line and lets the call proceed.
// - background-call: an Agent call for planwise:task-runner with run_in_background: true
//   (references/agent-orchestration-delegated-Part-2-DispatchMechanicsAndReturns.md §1.21).
// - runner-stop: a planwise:task-runner that stops with no status block and an ending that looks
//   unfinished: a dispatch-voice reply, or a last line cut mid-action (Part-2 §1.17.1). A missing
//   status block alone never counts, and a message reporting the block sent by SendMessage
//   passes. It cannot see the working tree, so the clean-tree signal of that section is not
//   checked here.
// - Bash-verb: a Bash call made inside a planwise:task-runner that runs a bare `cd`, or a
//   file-tree read verb (cat, head, tail, sed -n, awk, find, ls -R) in command position, not fed
//   by a pipe (references/native-tool-use.md, Forbidden Verbs for File Operations), or a git
//   verb that rewrites the shared working tree or index, in any pipe stage: stash (not list or
//   show), checkout, switch, reset, restore, clean (not -n or --dry-run), add (not -N or
//   --intent-to-add) and commit. Git global options (-C, -c, --git-dir, --work-tree, --no-pager)
//   are skipped first. A here-document body is not a command, and a command the parser cannot
//   read passes.
// - reviewer: a Read, Write, Grep or Glob call made inside a planwise:release-reviewer whose path
//   is missing or lies outside its packet folder, a Glob pattern that is absolute or holds a `..`,
//   and a Write of anything but review.md directly in the packet folder. The reviewer judges a
//   change without the plan, so it must not reach one. The packet is the one its spawn prompt
//   names. A prompt that names none, or more than one, logs a line and opens any packet folder.
//   A resumed reviewer keeps its packet.
//   Limit: where the hooks module does not load, only the agent's prompt holds the boundary.
//   Limit: the reviewer is not meant for a workflow. One that a workflow starts is held under its
//   first agent id only: the host retries a stalled workflow agent under a new id and does not
//   raise agent.spawn again, so nothing holds the retry.
//
// Three of the task-runner checks guard a blind runner: one whose spawn prompt holds the BLIND DISPATCH block of
// handlers/run.md. The task's declaration is the consent, so they refuse at every value:
// - blind-prompt: the Agent call. The hook writes the prompt into the Output directory and runs the
//   preflight script's blind check on it. A finding, or an input the check cannot read, refuses. A
//   check that cannot run logs one line and lets the call proceed.
// - blind-call: a tool call by that runner that names a Recovery file or a withheld path, and a Grep
//   or Glob of it with no path or over a folder that holds such a file, and a command that changes
//   folder. A file the check reports as released, which the user accepted, stays open. A command or
//   script that reaches a withheld file without naming it is not seen.
// - blind-message: a SendMessage to that runner that is neither one of the three fixed messages nor a
//   bare shutdown request.
// The blind records live in module memory, so a module reload drops them. They outlast the runner,
// because a message can resume it.
//
// Config key: the plugin option `agent_guard`, read from register()'s options.
//   absent, or any value but "deny"  -> report-only: log one line and let the call proceed.
//   "deny"                           -> refuse a background-call or Bash-verb call with { deny },
//                                       and block a runner-stop with a resume directive.
// The spawn-prompt check reports, and the ready-prompt, blind and reviewer checks refuse, at every
// value. Where the host's built-in guard cc-plugin-sec-default loads, it skips classic.SubagentStop.
// The runner-stop check is then lost at every value: no block and no log line.
//
// Scope: nothing fires outside a planwise:task-runner and a planwise:release-reviewer. Another
// plugin's Agent call, a workflow agent() spawn of any other agent and a Bash call outside a
// runner pass untouched. Every handler fails open: its .catch logs the failure and passes the call
// on, as the module's other handlers do.
import type { EngineInterface, On, PluginOptions } from 'claude-code'

import { PYTHON_CANDIDATES, START_FAILURE_WINDOW_MS } from './feedback/names.ts'
import { failureText } from './loop/boundary.ts'

export const RUNNER = 'planwise:task-runner'
export const REVIEWER = 'planwise:release-reviewer'
/** The start of a packet folder's name. It equals PACKET_PREFIX of scripts/release_review.py. */
export const PACKET_PREFIX = 'planwise-release-review-'
export const OPTION_KEY = 'agent_guard'

export type Mode = 'report' | 'deny'

/** The option value, as a mode. Anything but "deny" reports. */
export function modeOf(options: PluginOptions | undefined): Mode {
  return options !== undefined && options[OPTION_KEY] === 'deny' ? 'deny' : 'report'
}

/** The runner clauses a spawn prompt must hold, each matched literally. */
export const CLAUSES: readonly string[] = [
  'You are dispatched to execute ONE task:',
  '## HARD CONSTRAINTS',
  'Execute ONLY',
  '## SCOPE BOUNDARY',
  'SendMessage',
  'Do NOT proceed to task',
  'FOREGROUND',
  'Write by tool call ',
]

/**
 * The clauses `prompt` lacks, in CLAUSES order. A clause left with its `{W}` slot unfilled counts
 * as lacking. A prompt that is not a string lacks none.
 */
export function missingClauses(prompt: unknown): string[] {
  if (typeof prompt !== 'string') return []
  return CLAUSES.filter((c) => !prompt.includes(c) || prompt.includes(`${c}{W}`))
}

const READ_VERBS = new Set(['cat', 'head', 'tail', 'awk', 'find'])

// A here-document operator: `<<WORD`, `<<-WORD`, `<<'WORD'` or `<<"WORD"`. `<<<` is a here-string.
const HEREDOC = /^<<(-?)[ \t]*(['"]?)([A-Za-z_][A-Za-z0-9_]*)\2/

/**
 * Splits a command into its stages: the outer list is the sequence, the inner one the pipes.
 * A here-document body is skipped, not split. Returns null when the command cannot be parsed
 * with confidence (an unclosed quote, or a here-document with no closing line), so the caller
 * under-blocks rather than over-blocks.
 */
function stagesOf(command: string): string[][] | null {
  const seqs: string[][] = [[]]
  let cur = ''
  let quote: string | null = null
  const pending: { word: string; tabs: boolean }[] = []
  const push = () => {
    seqs[seqs.length - 1]!.push(cur)
    cur = ''
  }
  for (let i = 0; i < command.length; i++) {
    const ch = command[i]!
    if (quote !== null) {
      if (quote === '"' && ch === '\\') {
        cur += ch + (command[i + 1] ?? '')
        i++
        continue
      }
      if (ch === quote) quote = null
      cur += ch
    } else if (ch === '\\') {
      cur += ch + (command[i + 1] ?? '')
      i++
    } else if (ch === "'" || ch === '"') {
      quote = ch
      cur += ch
    } else if (ch === '<' && command[i + 1] === '<' && command[i + 2] !== '<') {
      const m = HEREDOC.exec(command.slice(i))
      if (m === null) {
        cur += ch
        continue
      }
      pending.push({ word: m[3]!, tabs: m[1] === '-' })
      cur += m[0]
      i += m[0].length - 1
    } else if ((ch === '&' || ch === '|') && command[i + 1] === ch) {
      push()
      seqs.push([])
      i++
    } else if (ch === ';' || ch === '\n') {
      push()
      seqs.push([])
      if (ch === '\n' && pending.length > 0) {
        // Skip each pending here-document body, through its closing line.
        let pos = i + 1
        for (const doc of pending) {
          for (;;) {
            if (pos >= command.length) return null
            const end = command.indexOf('\n', pos)
            const line = (end === -1 ? command.slice(pos) : command.slice(pos, end)).replace(/\r$/, '')
            pos = end === -1 ? command.length : end + 1
            if ((doc.tabs ? line.replace(/^\t+/, '') : line) === doc.word) break
          }
        }
        pending.length = 0
        i = pos - 1
      }
    } else if (ch === '|') {
      push()
    } else {
      cur += ch
    }
  }
  if (quote !== null || pending.length > 0) return null
  push()
  return seqs
}

/** The words of one stage: a leading subshell `(` or group `{` and VAR=value assignments dropped. */
function wordsOf(stage: string): string[] {
  const words = stage.trim().replace(/^[({\s]+/, '').split(/\s+/).filter((w) => w.length > 0)
  while (words.length > 0 && /^[A-Za-z_][A-Za-z0-9_]*=/.test(words[0]!)) words.shift()
  return words
}

// Git global options that take a separate value word, and the ones that stand alone.
const GIT_VALUE_OPTIONS = new Set(['-C', '-c', '--git-dir', '--work-tree', '--namespace'])
// Git subcommands that rewrite the shared working tree or index, whatever their arguments.
const GIT_REWRITE_SUBS = new Set(['checkout', 'switch', 'reset', 'restore', 'commit'])

/**
 * The `git <sub>` the git check reports for one stage, or null. The words start at `git`. Global
 * options are skipped first. A read-only call, and the two carve-outs (`add -N`, `clean -n`),
 * report nothing.
 */
function gitVerbOf(words: string[]): string | null {
  let i = 1
  while (i < words.length && words[i]!.startsWith('-')) {
    i += GIT_VALUE_OPTIONS.has(words[i]!) ? 2 : 1
  }
  const sub = words[i]
  if (sub === undefined) return null
  const rest = words.slice(i + 1)
  if (GIT_REWRITE_SUBS.has(sub)) return `git ${sub}`
  if (sub === 'stash') return rest[0] === 'list' || rest[0] === 'show' ? null : 'git stash'
  if (sub === 'clean') {
    const dry = rest.some((w) => w === '--dry-run' || /^-[A-Za-z]*n/.test(w))
    return dry ? null : 'git clean'
  }
  if (sub === 'add') {
    const intent = rest.some((w) => w === '-N' || w === '--intent-to-add')
    return intent ? null : 'git add'
  }
  return null
}

/**
 * The verbs of `command` the Bash-verb check reports, in order. A read verb or a bare cd
 * counts only as the first stage of a sequence, and a git verb counts in any pipe stage. A command the parser
 * cannot read with confidence reports nothing.
 */
export function bareVerbs(command: unknown): string[] {
  if (typeof command !== 'string') return []
  const seqs = stagesOf(command)
  if (seqs === null) return []
  const found: string[] = []
  for (const seq of seqs) {
    const words = wordsOf(seq[0] ?? '')
    const verb = words[0]
    if (verb === 'cd') found.push('cd')
    else if (verb !== undefined && READ_VERBS.has(verb)) found.push(verb)
    else if (verb === 'sed' && words.includes('-n')) found.push('sed -n')
    else if (verb === 'ls' && words.some((w) => /^-[A-Za-z]*R/.test(w))) found.push('ls -R')
    for (const stage of seq) {
      const stageWords = wordsOf(stage)
      if (stageWords[0] !== 'git') continue
      const hit = gitVerbOf(stageWords)
      if (hit !== null) found.push(hit)
    }
  }
  return found
}

/** The refusal or report text for the verbs `bareVerbs` returned. Read verbs keep their text. */
export function verbReason(verbs: string[]): string {
  const git = verbs.filter((v) => v.startsWith('git '))
  const read = verbs.filter((v) => !v.startsWith('git '))
  const parts: string[] = []
  if (read.length > 0) parts.push(`${read.join(', ')} in command position; use Read, Grep or Glob for files, and absolute paths instead of cd`)
  if (git.length > 0) {
    parts.push(
      `${git.join(', ')} rewrites the shared working tree or index; the orchestrator stages and commits. ` +
        'To read an old revision, run git show "<rev>:<path>" > <copy>',
    )
  }
  return parts.join('; ')
}

// A message that reports the status block delivered: a runner told to send it by SendMessage
// often ends with no TASK_STATUS line of its own.
const DELIVERED = /\b(?:SendMessage|status block)\b/i
const DELIVERY_VERB = /\b(?:sent|delivered|called)\b/i
// A closing line that names the end of the work, not a next action.
const TERMINAL = /^(?:Now,? )?(?:I'll|I will|let me) (?:stop|end|finish|wrap up|return|hand (?:back|off))\b/i

/**
 * True when a runner's last message looks unfinished. An absent message is not judged, and the
 * absence of a status block alone never counts: the message needs a positive sign, a
 * dispatch-voice reply or a last line cut mid-action. A message that reports the status block
 * delivered is finished.
 */
export function looksUnfinished(message: unknown): boolean {
  if (typeof message !== 'string' || message.trim() === '') return false
  if (message.includes('TASK_STATUS:') || message.includes('BRIEF COLLISION')) return false
  const text = message.trim()
  if (DELIVERED.test(text) && DELIVERY_VERB.test(text)) return false
  const lines = text.split(/\r?\n/).filter((l) => l.trim() !== '')
  const last = lines[lines.length - 1]!.trim()
  const dispatchVoice = /\bI(?:'ve| have) (?:dispatched|launched|spawned)\b|\bI'll report back\b/i.test(text)
  if (dispatchVoice) return true
  if (TERMINAL.test(last)) return false
  return last.endsWith(':') || /^(?:Let me|Now (?:let me|I'll|I will)|Next,? I'll)\b/i.test(last)
}

// An absolute path, after `\` is read as `/`: a leading slash, or a drive letter, a colon and a slash.
const ABSOLUTE = /^(?:[A-Za-z]:)?\//

/**
 * An absolute path with `/` as its separator and `.` and `..` resolved, or null for a relative
 * path, a `~` path and a path that climbs above its root. A path with a drive letter is lowercased,
 * because Windows ignores case. The path code is written by hand because the engine loads this
 * module and a hook imports no node: module.
 */
function canonical(path: unknown): string | null {
  if (typeof path !== 'string') return null
  const slashed = path.replace(/\\/g, '/')
  if (!ABSOLUTE.test(slashed)) return null
  const names: string[] = []
  for (const name of slashed.replace(ABSOLUTE, '').split('/')) {
    if (name === '' || name === '.') continue
    if (name !== '..') names.push(name)
    else if (names.pop() === undefined) return null
  }
  return slashed.startsWith('/') ? `/${names.join('/')}` : `${slashed.slice(0, 2)}/${names.join('/')}`.toLowerCase()
}

/** The canonical packet folder that `path` is or lies in, or null. */
function packetOf(path: unknown): string | null {
  const names = (canonical(path) ?? '').split('/')
  for (let i = names.length - 1; i >= 0; i--) {
    const name = names[i]!
    if (name.startsWith(PACKET_PREFIX) && name.length > PACKET_PREFIX.length) return names.slice(0, i + 1).join('/')
  }
  return null
}

/** True when `path` is `packet` or lies inside it. With no `packet`, any packet folder counts. */
export function insidePacket(path: unknown, packet: string | null = null): boolean {
  if (packet === null) return packetOf(path) !== null
  const full = canonical(path)
  return full !== null && (full === packet || full.startsWith(`${packet}/`))
}

// A packet name in running text, then the rest of its path. The name's own part holds the characters
// of Python's mkdtemp only, so punctuation after it is never part of it. A name that goes on with a
// hyphen or a dot is another folder or a file, and is no mention.
const PACKET_MENTION = new RegExp(
  `${PACKET_PREFIX}[A-Za-z0-9_]+(?![A-Za-z0-9_]|[-.][A-Za-z0-9_])([\\\\/][^\\s"'\`<>|*?:,;()[\\]{}]*)?`,
  'g',
)
// Where an absolute path can start in running text: a drive, or a slash at the line start, after a
// space or after an opener. An underscore opens only when it follows one of these itself, because a
// folder name can end in one.
const PATH_START = /(?<![A-Za-z0-9])[A-Za-z]:[\\/]|(?<=(?:^|[\s"'`(<[=,*:\u2014\u2018\u201c])_*)[\\/]/g

// An apostrophe inside a name, such as O'Brien: straight or curly, between two letters or digits.
const APOSTROPHE = /(?<=[\p{L}\p{N}])['\u2019](?=[\p{L}\p{N}])/gu
// A character that ends a path in running text, so the text around it is not one path.
const QUOTE_OR_MARK = /["'`<>|*?:\u2018\u2019\u201c\u201d]/

/**
 * The one packet folder that a spawn prompt names by absolute path, or null when it names none or
 * more than one. Two spellings of one folder, and a file inside it, count as that folder. A path
 * may hold a space, so its start is the nearest one before the packet name on the same line.
 */
export function promptPacket(prompt: unknown): string | null {
  if (typeof prompt !== 'string') return null
  const found = new Set<string>()
  for (const mention of prompt.matchAll(PACKET_MENTION)) {
    const before = prompt.slice(0, mention.index).split(/[\r\n]/).pop()!
    const start = [...before.matchAll(PATH_START)].pop()
    if (start === undefined) continue
    const head = before.slice(start.index)
    if (QUOTE_OR_MARK.test(head.slice(2).replace(APOSTROPHE, ''))) continue
    // Underscores that open italics or bold right before the path also close it, after the name.
    const opened = /_*$/.exec(before.slice(0, start.index))![0]
    const closes = opened !== '' && mention[1] === undefined && mention[0].endsWith(opened)
    const packet = packetOf(head + (closes ? mention[0].slice(0, -opened.length) : mention[0]))
    if (packet !== null) found.add(packet)
  }
  return found.size === 1 ? [...found][0]! : null
}

/**
 * True when a Glob pattern can reach outside its `path`: it holds a `..`, or it can be absolute.
 * The tool walks from the literal start of an absolute pattern, so a packet name later in it proves
 * nothing. `path` already names the packet, so no absolute pattern is needed.
 */
function patternLeaves(pattern: unknown): boolean {
  if (typeof pattern !== 'string') return false
  const slashed = pattern.replace(/\\/g, '/')
  // Braces and commas split too, so a `..` inside an alternation such as {../a,b} counts.
  if (slashed.split(/[/{},]/).includes('..')) return true
  // A colon can only spell a drive. It counts anywhere, because {C,D}:/x spells one too.
  if (/^[~/]/.test(slashed) || slashed.includes(':')) return true
  // A leading brace: an alternative that starts at the root or at home, or an empty one.
  return slashed.startsWith('{') && /[{,][~/,}]/.test(slashed)
}

/**
 * The refusal text for a release reviewer's call, or null when the call may go on. `packet` is the
 * folder the reviewer is bound to, or null for any packet folder. Only the four file tools are
 * judged: the agent's tools list withholds the rest, and the host's hand-back tools must pass.
 */
export function reviewerRefusal(tool: string, input: Record<string, unknown>, packet: string | null = null): string | null {
  const shown = (value: unknown): string => (typeof value === 'string' && value !== '' ? value : 'no path')
  const outside = (value: unknown): string =>
    `agent guard: the release reviewer works only inside its packet folder, and ${tool} on ${shown(value)} is outside it`
  const hint = '. Use an absolute path inside the folder that your prompt names'
  const file = input['file_path']
  // The folder of a file is judged, so a file that only carries the prefix in its own name is outside.
  const folder = typeof file === 'string' ? `${file}/..` : undefined
  if (tool === 'Read') return insidePacket(folder, packet) ? null : outside(file) + hint
  if (tool === 'Write') {
    // packet.json and the items are what the report check trusts, so only the report may be written.
    const home = packet ?? packetOf(folder)
    if (home !== null && canonical(file) === `${home}/review.md`) return null
    return `agent guard: the release reviewer writes only review.md, directly in its packet folder, and Write on ${shown(file)} is not that file`
  }
  if (tool === 'Grep' || tool === 'Glob') {
    if (!insidePacket(input['path'], packet)) return outside(input['path']) + hint
    if (tool === 'Glob' && patternLeaves(input['pattern'])) {
      return `${outside(input['pattern'])}, or can be absolute. Give the folder as path, and a pattern relative to it`
    }
  }
  return null
}

export const RESUME_DIRECTIVE =
  'You stopped before your task finished: no status block, and your last message reads as unfinished. ' +
  'Resume the task yourself, with your own tool calls. Do not dispatch another agent.'

/** The text before the findings of a refused prompt. */
export const PROMPT_HOLD =
  "agent guard: this task-runner prompt is not ready. Fill each PLACEHOLDER with the task's value, or delete " +
  'its line where the dispatch text says to omit it. A token the task needs literally, such as a quoted ' +
  'template placeholder, stays: write it inside backticks on one line, as `{task-id}`, and the check passes it. For each ' +
  "MISSING item, replace the prompt's older wording of that rule with the text in templates/orchestration.md, " +
  'or add the item when the prompt has none. Then dispatch again.'

const CHECK_TIMEOUT_MS = 30_000

/** A line the prompt check prints for one thing wrong with the prompt. */
const FINDING = /^(?:PLACEHOLDER|MISSING) /m

type Run = { exitCode: number; stdout: string; stderr: string }

type Host = {
  log: (text: string) => void
  pluginRoot: () => string
  read: (path: string) => Promise<unknown>
  write: (path: string, text: string) => Promise<void>
  run: (argv: readonly string[], init: { stdin: string; timeoutMs: number }) => Promise<Run>
}

/**
 * The closure table over `$`. It sits at module scope because the engine's validator refuses a `$`
 * handed to a function nested inside register(), and that refusal unloads the whole module.
 */
function hostOf($: EngineInterface): Host {
  return {
    log: (text: string) => $.ui.log(text),
    pluginRoot: () => $.plugin.root,
    read: (path: string) => $.fs.read(path),
    write: (path: string, text: string) => $.fs.write(path, text),
    run: (argv, init) => $.process.run(argv, init),
  }
}

/** True when a run is the prompt check's own answer: clean, a finding, or an input it could not read. */
const isAnswer = (run: Run): boolean =>
  run.exitCode === 0 ||
  (run.exitCode === 1 && FINDING.test(run.stdout)) ||
  (run.exitCode === 2 && run.stdout.startsWith('error:'))

/**
 * Runs one subcommand of the preflight script under each interpreter name in turn.
 * It moves on when a name gives no answer: the run rejects at once, or it ends some other way, as a
 * missing or wrong interpreter does. A second run is safe, because the script writes nothing. A run
 * that is stopped is not retried. A string answer says why no run finished.
 */
async function runPreflight(
  host: Host,
  args: readonly string[],
  init: { stdin: string; timeoutMs: number },
  answers: (run: Run) => boolean,
): Promise<Run | string> {
  const script = host.pluginRoot() + '/scripts/dispatch_preflight.py'
  let why = ''
  let last: Run | null = null
  for (const python of PYTHON_CANDIDATES) {
    const started = Date.now()
    try {
      // -X utf8 keeps the script's output UTF-8 on a console with another code page.
      const run = await host.run([python, '-B', '-X', 'utf8', script, ...args], init)
      if (answers(run)) return run
      last = run
    } catch (err) {
      why = err instanceof Error ? err.message : String(err)
      if (Date.now() - started >= START_FAILURE_WINDOW_MS) return why
    }
  }
  return last ?? why
}

/** Why a finished or unfinished run is no answer, as one line. */
const noAnswer = (run: Run | string): string =>
  typeof run === 'string' ? run : `exit ${run.exitCode}: ${(run.stdout.trim() || run.stderr.trim()).split(/\r?\n/).pop()}`

/**
 * The refusal for a prompt that is not ready, or null. Only a run that exits 1 and names a finding
 * refuses. Every other failure is logged and passes, a crashed script's exit 1 among them.
 */
async function promptRefusal(host: Host, prompt: string): Promise<string | null> {
  const run = await runPreflight(host, ['prompt', '--prompt', '-'], { stdin: prompt, timeoutMs: CHECK_TIMEOUT_MS }, isAnswer)
  if (typeof run !== 'string') {
    if (run.exitCode === 0) return null
    if (run.exitCode === 1 && FINDING.test(run.stdout)) return `${PROMPT_HOLD}\n${run.stdout.trim()}`
  }
  host.log(`agent guard: the prompt check did not run, so the call proceeds: ${noAnswer(run)}`)
  return null
}

// --- blind dispatch -----------------------------------------------------------

/** The heading of the block that a blind spawn prompt holds (handlers/run.md Step 3.2). */
export const BLIND_HEADING = '## BLIND DISPATCH — Recovery Handling'

// A prompt is blind when a line of it opens the block, as the task-runner reads it. A quoted heading
// inside a line does not, and a heading retyped after the first two words still does.
const BLIND_BLOCK = new RegExp(`^${BLIND_HEADING.split(' — ')[0]}\\b`, 'm')

/** The status-block re-request of handlers/run.md Step 3.3. */
export const STATUS_REQUEST =
  'Deliver your status block now by calling the SendMessage tool with to="main". Plain-text output does not reach me.'

// The third fixed message. The heading must be one of the task file's Required headings.
const HEADING_REQUEST = /^Your output lacks the required heading ([^\r\n]+)\. Add it, then return your status block\.$/

/** The text before the findings of a refused blind prompt. */
export const BLIND_HOLD =
  'agent guard: the blind check refused this task-runner prompt. Settle each line below as handlers/run.md ' +
  'says for the blind check, then dispatch again.'

const BLIND_TIMEOUT_MS = 60_000
const BLIND_FINDING = /^(?:withheld|holds|unresolved|relay|conflict): /m
const TASK_ID = /^([A-Za-z0-9]+(?:-META)?-S\d+-\d+-\d+[A-Za-z]?)-/

const isBlindAnswer = (run: Run): boolean =>
  run.exitCode === 0 ||
  (run.exitCode === 1 && BLIND_FINDING.test(run.stdout)) ||
  (run.exitCode === 2 && run.stdout.startsWith('error:'))

/** The value of the first `Label: value` line of a prompt, its backticks dropped, or ''. */
export function lineValue(prompt: string, label: string): string {
  const found = new RegExp(`^${label}:[ \\t]*(.*?)[ \\t]*$`, 'm').exec(prompt)
  return found === null ? '' : found[1]!.replace(/`/g, '')
}

const isAbsolute = (path: string): boolean => /^(?:[A-Za-z]:(?:[\\/]|$)|[\\/])/.test(path)

// A drive as a Unix-like shell on Windows spells it: /c/, /mnt/c/ or /cygdrive/c/.
const SHELL_DRIVE = /^\/+(?:mnt\/|cygdrive\/)?([A-Za-z])(?=\/|$)/
const hasDrive = (root: string): boolean => /^[A-Za-z]:/.test(root)

/** `path` with forward slashes and no `.`, `..` or empty segment left to resolve. */
export function normalPath(path: string): string {
  const parts: string[] = []
  for (const part of path.replace(/\\/g, '/').split('/')) {
    if (part === '.' || (part === '' && parts.length > 0)) continue
    if (part === '..' && parts.length > 0 && parts[parts.length - 1] !== '..' && parts[parts.length - 1] !== '') parts.pop()
    else parts.push(part)
  }
  return parts.join('/')
}

/** `path` as a full path: a relative one starts at `root`, and a shell drive reads as its letter. */
function under(root: string, path: string): string {
  let flat = path.replace(/\\/g, '/')
  if (hasDrive(root)) flat = flat.replace(SHELL_DRIVE, '$1:')
  return normalPath(isAbsolute(flat) ? flat : `${root}/${flat}`)
}
const folderOf = (path: string): string => path.slice(0, Math.max(0, path.lastIndexOf('/')))

/** The task id a task file's name starts with, or ''. */
const taskIdOf = (taskFile: string): string => TASK_ID.exec(normalPath(taskFile).split('/').pop() ?? '')?.[1] ?? ''

/** What a blind runner's prompt says it must not reach. Every path is absolute with forward slashes. */
export type Blind = { taskFile: string; root: string; recovery: string; withheld: string[]; released: string[] }

/** Reads the blind facts from a filled spawn prompt. A missing line leaves its field empty. */
export function blindOf(prompt: string): Blind {
  const root = normalPath(lineValue(prompt, 'Project root'))
  const taskLine = lineValue(prompt, 'Task file')
  const taskFile = taskLine === '' ? '' : under(root, taskLine)
  const id = taskIdOf(taskFile)
  const recovery = id === '' ? '' : `${folderOf(taskFile)}/${id.replace(/-\d+[A-Za-z]?$/, '')}-Recovery.md`
  const listed = lineValue(prompt, 'Withheld paths')
  const paths = listed === 'none' ? [] : listed.split(',').map((p) => p.trim()).filter((p) => p !== '')
  const withheld = [...(recovery === '' ? [] : [recovery]), ...paths.map((p) => under(root, p))]
  return { taskFile, root, recovery, withheld, released: [] }
}

/** The paths one line of the blind check names, such as its `withheld paths:` line. */
function reported(stdout: string, label: string, root: string): string[] {
  const listed = lineValue(stdout.replace(/\r/g, ''), label)
  return listed === '' || listed === 'none' ? [] : listed.split(',').map((p) => under(root, p.trim()))
}

/** What a clean blind check found: the paths it withholds, and the withheld rows the user accepted. */
type Checked = { withheld: string[]; released: string[] }

/** `path` as whole segments of a lower-case text. `before` and `after` name more that may not touch it. */
const naming = (path: string, before = '', after = ''): RegExp =>
  new RegExp(`(?<![\\w.${before}-])${path.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?![\\w${after}-]|\\.\\w)`, 'g')

/** `path` from `base`, or '' when it is not under it. */
const from = (base: string, path: string): string => (path.startsWith(`${base}/`) ? path.slice(base.length + 1) : '')

/** The spellings a command may hold of a withheld path: in full, from the project root, from the task folder. */
function spellings(blind: Blind, path: string): RegExp[] {
  const full = path.toLowerCase()
  const short = from(blind.root.toLowerCase(), full)
  const local = from(folderOf(blind.taskFile).toLowerCase(), full)
  // A one-word name at the project root counts only by what a word resolves to: an inner file may
  // share it, as a README does.
  const found = [full, ...(short.includes('/') ? [short] : []), ...(/[./]/.test(local) ? [local] : [])]
  return found.map((s) => naming(s))
}

/** The spellings to cut out for a released path: only where no other folder or file name joins it. */
function releasedSpellings(blind: Blind, path: string): RegExp[] {
  const full = path.toLowerCase()
  const short = from(blind.root.toLowerCase(), full)
  return [naming(full, '', '/'), ...(short === '' ? [] : [naming(short, '/', '/')])]
}

// What ends one word of a command.
const WORD_BREAKS = /[\s"'`<>|;&()=,]+/

// A session's Recovery file, or a wildcard over such names, in lower-case text. A file that only ends
// in "-recovery.md", such as a disaster-recovery note, is an ordinary file.
const RECOVERY_NAME = /(?:s\d+-\d+-|[*?\]}][\w.-]*)recovery\.md(?![\w-])/

// Verbs besides `cd` that move a shell to another folder.
const MOVES = /(?:^|[;&|({\n])\s*(?:chdir|pushd|sl|set-location|push-location)(?![\w-])/i

/** The folders a command's words may start at: the given one, and each a `-C` option names. */
const startsOf = (words: string[], base: string): string[] => [
  base,
  ...words.flatMap((word, i) => (words[i - 1] === '-c' ? [under(base, word)] : [])),
]

/** A word, and the path after its revision when it reads `rev:path`. */
const pathsIn = (word: string): string[] => {
  const after = /^[^:/]{2,}:(.+)$/.exec(word)?.[1]
  return after === undefined ? [word] : [word, after]
}

/** True when `word`, read from the folder `base`, is `path` or lies under it. Both are lower case. */
function reaches(blind: Blind, word: string, base: string, path: string): boolean {
  // Where `~` or a variable leads is unknown, so a word that ends in the path's root spelling counts.
  if (word.startsWith('~') || word.startsWith('$')) {
    const short = from(blind.root.toLowerCase(), path)
    return short !== '' && word.endsWith(`/${short}`)
  }
  const at = under(base, word).toLowerCase()
  return at === path || at.startsWith(`${path}/`)
}

const PATH_KEYS = ['file_path', 'path', 'notebook_path'] as const

/** A call's value as the name tests read it: lower case, forward slashes, no `./` and no shell drive. */
function flatText(value: string, root: string): string {
  const flat = value
    .replace(/\\/g, '/')
    .replace(/\/\.(?=\/)/g, '')
    .replace(/(^|[\s"'=(])(?:\.\/)+/g, '$1')
    .toLowerCase()
  return hasDrive(root) ? flat.replace(/(^|[\s"'=(])\/(?:mnt\/|cygdrive\/)?([a-z])\//g, '$1$2:/') : flat
}

/** The reason a blind runner's tool call is refused, or null. */
export function blindCall(blind: Blind, call: Record<string, unknown>): string | null {
  const refused = (what: string) => `this task-runner is blind, and the call ${what}. Leave that file unread and go on with your task.`
  const tool = call['tool']
  const command = call['command']
  // The shell keeps its folder between calls, so a later bare name could not be checked.
  if (typeof command === 'string' && (bareVerbs(command).includes('cd') || MOVES.test(command))) {
    return 'this task-runner is blind, and the call changes folder, so the files it names cannot be checked. Give full paths instead.'
  }
  const released = new Set(blind.released.map((p) => p.toLowerCase()))
  const within = typeof call['path'] === 'string' ? under(blind.root, call['path']) : blind.root
  // A Grep pattern is the text searched for, not a path.
  const keys = [...PATH_KEYS, 'glob', 'command', ...(tool === 'Glob' ? ['pattern'] : [])]
  for (const key of keys) {
    const value = call[key]
    if (typeof value !== 'string') continue
    let text = flatText(value, blind.root).replace(/\$\(pwd\)|\$\{pwd\}|\$pwd(?!\w)/g, blind.root.toLowerCase())
    for (const open of blind.released) {
      for (const spelled of releasedSpellings(blind, open)) text = text.replace(spelled, ' ')
    }
    if (RECOVERY_NAME.test(text)) return refused('names a Recovery file')
    // A Glob pattern and a Grep glob start at the call's path, a command at the project root.
    const base = key === 'pattern' || key === 'glob' ? within : blind.root
    const words = text.split(WORD_BREAKS).filter((w) => w !== '')
    const starts = startsOf(words, base)
    const named = words.flatMap(pathsIn)
    const held = blind.withheld.find((w) => {
      const path = w.toLowerCase()
      return (
        spellings(blind, w).some((s) => text.search(s) !== -1) ||
        starts.some((start) =>
          named.some((word) => reaches(blind, word, start, path) && !released.has(under(start, word).toLowerCase())),
        )
      )
    })
    if (held !== undefined) return refused(`names the withheld path ${held}`)
  }
  for (const key of PATH_KEYS) {
    const value = call[key]
    if (typeof value !== 'string' || value === '') continue
    if (value.startsWith('~')) return refused('gives its path with ~, which cannot be compared: give the full path')
    const at = under(blind.root, value).toLowerCase()
    if (released.has(at)) continue
    const held = blind.withheld.find((w) => at === w.toLowerCase() || at.startsWith(`${w.toLowerCase()}/`))
    if (held !== undefined) return refused(`reads the withheld path ${held}`)
  }
  if (tool !== 'Grep' && tool !== 'Glob') return null
  const path = call['path']
  if (typeof path !== 'string' || path === '') return refused(`is a ${tool} with no path, which searches the withheld files`)
  const searched = [under(blind.root, path)]
  // A Glob pattern can leave its path by `..` or by a full path of its own.
  const pattern = call['pattern']
  if (tool === 'Glob' && typeof pattern === 'string') {
    searched.push(under(searched[0]!, pattern.split(/[*?[{]/)[0]!))
  }
  for (const folder of searched.map((s) => s.toLowerCase())) {
    const held = blind.withheld.find((w) => {
      const holds = folderOf(w.toLowerCase())
      return holds === folder || holds.startsWith(`${folder}/`)
    })
    if (held !== undefined) return refused(`searches a folder that holds the withheld path ${held}`)
  }
  return null
}

/** The lines outside every fenced block, as batch_gate.py skips them. */
function unfenced(text: string): string[] {
  const found: string[] = []
  let fence = ''
  for (const line of text.split(/\r?\n/)) {
    const mark = /^ {0,3}(`{3,}|~{3,})/.exec(line)
    if (mark !== null) {
      const run = mark[1]!
      if (fence === '') fence = run
      else if (run[0] === fence[0] && run.length >= fence.length && line.slice(mark[0].length).trim() === '') fence = ''
    } else if (fence === '') found.push(line)
  }
  return found
}

/** The heading labels a task file lists under `**Required headings:**`, read as batch_gate.py reads them. */
export function requiredHeadings(task: string): string[] {
  const lines = unfenced(task)
  const at = lines.findIndex((l) => l.trimStart().startsWith('**Required headings:**'))
  if (at === -1) return []
  const spans = (line: string) => [...line.matchAll(/`([^`]+)`/g)].map((m) => m[1]!.trim()).filter((s) => s !== '')
  const found = spans(lines[at]!.replace(/<!--.*?-->/g, ''))
  for (const line of lines.slice(at + 1)) {
    if (!/^\s*[-*+]\s/.test(line)) break
    found.push(...spans(line).slice(0, 1))
  }
  return found
}

/** True when `message` is one a blind runner may get. An unreadable task file allows no heading. */
async function fixedMessage(host: Host, message: unknown, taskFiles: string[]): Promise<boolean> {
  // A bare shutdown request carries no text, so it tells the runner nothing.
  if (typeof message === 'object' && message !== null) {
    const fields = message as Record<string, unknown>
    return fields['type'] === 'shutdown_request' && Object.keys(fields).length === 1
  }
  if (typeof message !== 'string') return false
  const text = message.trim()
  if (text === STATUS_REQUEST || text === RESUME_DIRECTIVE) return true
  const asked = HEADING_REQUEST.exec(text)?.[1]!.replace(/`/g, '').trim()
  if (asked === undefined) return false
  for (const taskFile of taskFiles) {
    let task: string
    try {
      task = String(await host.read(taskFile))
    } catch {
      return false
    }
    if (!requiredHeadings(task).some((h) => h === asked || h.replace(/^#+\s+/, '') === asked)) return false
  }
  return true
}

/**
 * Writes a blind prompt into its Output directory and runs the blind check on it. It refuses on a
 * finding, on an input the check cannot read, and on a prompt with no task file to check. A check
 * that cannot run is logged and passes. A clean check also gives what it withholds and releases.
 */
async function blindCheck(host: Host, prompt: string): Promise<Checked & { refusal: string | null }> {
  const refuse = (refusal: string) => ({ refusal, withheld: [], released: [] })
  const pass = (found: Checked) => ({ refusal: null, ...found })
  const blind = blindOf(prompt)
  const id = taskIdOf(blind.taskFile)
  const outputs = lineValue(prompt, 'Output directory')
  if (id === '' || blind.root === '' || outputs === '') {
    return refuse(`${BLIND_HOLD}\nThe prompt needs a Task file: line naming a task file, an Output directory: line and a Project root: line.`)
  }
  const written = `${under(blind.root, outputs)}/${id}-blind-prompt.md`
  const args = ['blind', '--candidate', blind.taskFile, '--recovery', blind.recovery, '--prompt', written]
  const source = lineValue(prompt, 'Environment source')
  if (source !== '' && source !== 'none') args.push('--env-source', under(blind.root, source))
  let run: Run | string
  try {
    await host.write(written, prompt)
    run = await runPreflight(host, args, { stdin: '', timeoutMs: BLIND_TIMEOUT_MS }, isBlindAnswer)
  } catch (err) {
    run = err instanceof Error ? err.message : String(err)
  }
  if (typeof run !== 'string') {
    if (run.exitCode === 0) {
      return pass({
        withheld: reported(run.stdout, 'withheld paths', blind.root),
        released: reported(run.stdout, 'released paths', blind.root),
      })
    }
    if (isBlindAnswer(run)) return refuse(`${BLIND_HOLD}\n${run.stdout.trim()}`)
  }
  host.log(`agent guard: the blind check did not run, so the call proceeds: ${noAnswer(run)}`)
  return pass({ withheld: [], released: [] })
}

export function register(on: On, options: PluginOptions) {
  const mode = modeOf(options)
  // Agent ids started as planwise:task-runner by the Agent tool. A workflow agent() is never one.
  const runners = new Set<string>()
  // Agent ids started or resumed as planwise:release-reviewer, each with the packet folder it is
  // bound to, or null for any. The first entry of an id stays: a resume never changes it.
  const reviewers = new Map<string, string | null>()
  // The blind runners among them, each with the names SendMessage may address it by.
  const blinds = new Map<string, Blind & { addresses: string[] }>()
  // What the check found for a prompt, from the Agent call to the spawn it starts.
  const checked = new Map<string, Checked>()

  const failed = (host: Host, where: string, why: string): void => {
    host.log(`agent guard: ${where} failed: ${why}`)
  }

  const holdReviewer = (host: Host, agentId: string, prompt: unknown): void => {
    if (reviewers.has(agentId)) return
    const packet = promptPacket(prompt)
    reviewers.set(agentId, packet)
    if (packet === null) host.log(`agent guard: the prompt of a ${REVIEWER} does not name exactly one packet folder, so any packet folder is open to it`)
  }

  on('agent.spawn', async ($, e, next) => {
    // A resumed run keeps its id, so it is held before it goes on. This also covers a reviewer that
    // started before this module was loaded.
    if (e.subagentType === REVIEWER && e.resume !== undefined) holdReviewer(hostOf($), e.resume.agentId, e.prompt)
    const answer = await next(e)
    if (e.subagentType === RUNNER && e.workflow === undefined && 'agentId' in answer && typeof answer.agentId === 'string') {
      runners.add(answer.agentId)
      if (typeof e.prompt === 'string' && BLIND_BLOCK.test(e.prompt)) {
        const team = answer.teammateId
        const addresses = [answer.agentId, e.name, team, team?.split('@')[0], team === undefined ? undefined : '*']
        const facts = blindOf(e.prompt)
        const found = checked.get(e.prompt)
        blinds.set(answer.agentId, {
          ...facts,
          // The check computes the list, so it holds even where the prompt's line is laid out otherwise.
          withheld: [...new Set([...facts.withheld, ...(found?.withheld ?? [])])],
          released: found?.released ?? [],
          addresses: addresses.filter((a): a is string => !!a),
        })
      }
    }
    // The boundary belongs to the agent and not to its caller, so a workflow spawn counts here.
    if (e.subagentType === REVIEWER && 'agentId' in answer && typeof answer.agentId === 'string') {
      holdReviewer(hostOf($), answer.agentId, e.prompt)
    }
    return answer
  }).catch(($, e, next) => {
    failed(hostOf($), 'agent.spawn hook', failureText(next.error))
    return next(e)
  })

  on('tool.call', async ($, e, next) => {
    const host = hostOf($)
    // First, and at every option value: the reviewer never leaves its packet folder.
    const packet = e.agentId === undefined ? undefined : reviewers.get(e.agentId)
    if (packet !== undefined) {
      const refusal = reviewerRefusal(e.tool, e, packet)
      if (refusal !== null) return { deny: refusal }
    }
    const blind = e.agentId === undefined ? undefined : blinds.get(e.agentId)
    if (blind !== undefined) {
      const why = blindCall(blind, e as unknown as Record<string, unknown>)
      if (why !== null) return { deny: `agent guard: ${why}` }
    }
    if (e.tool === 'SendMessage') {
      // The tool also takes a name with a ` [ref]` after it, or with its `@team`.
      const to = typeof e['to'] === 'string' ? e['to'].replace(/\s*\[[^\]]*\]\s*$/, '').trim().toLowerCase() : ''
      const named = to === '' ? [] : [to, to.split('@')[0]!]
      const told = [...blinds.values()].filter((b) => b.addresses.some((a) => named.includes(a.toLowerCase())))
      if (told.length > 0 && !(await fixedMessage(host, e['message'], told.map((b) => b.taskFile)))) {
        return {
          deny:
            'agent guard: a blind task-runner gets only the three fixed messages of handlers/run.md Step 3.4. ' +
            'Do not steer it: dispatch a fresh runner with a checked prompt instead. ' +
            'For another agent that shares its name, use that agent\'s id.',
        }
      }
    }
    if (e.tool === 'Agent' && e['subagent_type'] === RUNNER) {
      const missing = missingClauses(e['prompt'])
      if (missing.length > 0) host.log(`agent guard (report): a ${RUNNER} spawn prompt lacks: ${missing.join('; ')}`)
      if (e['run_in_background'] === true) {
        const why = `a ${RUNNER} call sets run_in_background: true; dispatch it in the foreground (run_in_background: false)`
        if (mode === 'deny') return { deny: `agent guard: ${why}` }
        host.log(`agent guard (report): ${why}`)
      }
      if (typeof e['prompt'] === 'string') {
        const refusal = await promptRefusal(host, e['prompt'])
        if (refusal !== null) return { deny: refusal }
        if (BLIND_BLOCK.test(e['prompt'])) {
          const check = await blindCheck(host, e['prompt'])
          if (check.refusal !== null) return { deny: check.refusal }
          checked.set(e['prompt'], check)
        }
      }
      return next(e)
    }
    if (e.tool === 'Bash' && e.agentId !== undefined && runners.has(e.agentId)) {
      const verbs = bareVerbs(e['command'])
      if (verbs.length > 0) {
        const why = verbReason(verbs)
        if (mode === 'deny') return { deny: `agent guard: ${why}` }
        host.log(`agent guard (report): ${why}`)
      }
    }
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'tool.call hook', failureText(next.error))
    return next(e)
  })

  on('classic.SubagentStop', async ($, e, next) => {
    // Only an id recorded from a non-workflow spawn counts. The stop event carries no workflow
    // marker, so its agent_type alone would also match a workflow agent typed as the runner.
    const isRunner = runners.has(e.agent_id)
    if (!isRunner || e.stop_hook_active === true || !looksUnfinished(e.last_assistant_message)) return next(e)
    if (mode === 'deny') return { block: RESUME_DIRECTIVE }
    hostOf($).log(`agent guard (report): a ${RUNNER} stopped and looks unfinished`)
    return next(e)
  }).catch(($, e, next) => {
    failed(hostOf($), 'classic.SubagentStop hook', failureText(next.error))
    return next(e)
  })
}
