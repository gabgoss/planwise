// Guard for two planwise agents. Five checks: four scoped to a planwise:task-runner, and one, the
// reviewer check, scoped to a planwise:release-reviewer:
//
// - spawn-prompt: an Agent call for planwise:task-runner whose prompt lacks a runner clause
//   (references/agent-orchestration-delegated.md §1.8; Part-3 §1.23, §1.27.1, §1.29.1).
//   Always report-only: the shipped handlers/run.md spawn does not carry every clause yet.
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
// Config key: the plugin option `agent_guard`, read from register()'s options.
//   absent, or any value but "deny"  -> report-only: log one line and let the call proceed.
//   "deny"                           -> refuse a background-call or Bash-verb call with { deny },
//                                       and block a runner-stop with a resume directive.
// The spawn-prompt check reports at every value. The reviewer check refuses at every value.
// Where the host's built-in guard cc-plugin-sec-default loads, it skips classic.SubagentStop. The
// runner-stop check is then lost at every value: no block and no log line.
//
// Scope: nothing fires outside a planwise:task-runner and a planwise:release-reviewer. Another
// plugin's Agent call, a workflow agent() spawn of any other agent and a Bash call outside a
// runner pass untouched. Every handler fails open: its .catch logs the failure and passes the call
// on, as the module's other handlers do.
import type { EngineInterface, On, PluginOptions } from 'claude-code'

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
]

/** The clauses `prompt` lacks, in CLAUSES order. A prompt that is not a string lacks none. */
export function missingClauses(prompt: unknown): string[] {
  if (typeof prompt !== 'string') return []
  return CLAUSES.filter((c) => !prompt.includes(c))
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

type Host = { log: (text: string) => void }

/**
 * The closure table over `$`. It sits at module scope because the engine's validator refuses a `$`
 * handed to a function nested inside register(), and that refusal unloads the whole module.
 */
function hostOf($: EngineInterface): Host {
  return { log: (text: string) => $.ui.log(text) }
}

export function register(on: On, options: PluginOptions) {
  const mode = modeOf(options)
  // Agent ids started as planwise:task-runner by the Agent tool. A workflow agent() is never one.
  const runners = new Set<string>()
  // Agent ids started or resumed as planwise:release-reviewer, each with the packet folder it is
  // bound to, or null for any. The first entry of an id stays: a resume never changes it.
  const reviewers = new Map<string, string | null>()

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
    if (e.tool === 'Agent' && e['subagent_type'] === RUNNER) {
      const missing = missingClauses(e['prompt'])
      if (missing.length > 0) host.log(`agent guard (report): a ${RUNNER} spawn prompt lacks: ${missing.join('; ')}`)
      if (e['run_in_background'] === true) {
        const why = `a ${RUNNER} call sets run_in_background: true; dispatch it in the foreground (run_in_background: false)`
        if (mode === 'deny') return { deny: `agent guard: ${why}` }
        host.log(`agent guard (report): ${why}`)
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
