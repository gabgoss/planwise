---
description: The question dialog — how an answer command briefs the user, builds each AskUserQuestion call from the payload of a script, and stores the answer
consult-when: An answer command asks the user the questions that a script listed — write the briefing, fill the dialog fields, fit the choices into the options, or store a click, typed words or a skip
---

# Question Dialog

**Purpose:** Hold one set of rules for each command that lists recorded questions, asks the user and records the answers. The answer step of `/planwise backlog` and the answer step of `/planwise run` both read this file. A caller states only its own values: the slots of the briefing, the header, the context sentences, its extra options, the text of the skip option and its commands.

---

## The Question Payload

A script lists the questions as one JSON line. Each entry holds these keys beside the keys of the caller:

| Key | Carries |
|---|---|
| `q`, `question` | the question number and the question text |
| `options` | the `Options:` line as one text |
| `choices` | the options split per letter: `[{"letter": "A", "text": "..."}, ...]` |
| `recommendation` | the recommendation as one text |
| `recommended`, `reason` | the recommended letter and its one-sentence reason |
| `context`, `evidence` | what the user must know to decide, and the reading behind the question |

A missing value is `null`, or `[]` for `choices`. Never read a file by hand to recover a field that the payload carries.

---

## The Briefing

The user answers from what the dialog shows. Give the context first: what the subject is, what is already decided, and what is recommended. Print one block per subject, before its first question. A subject is an item or a plan, and the caller names it:

> [!template] Question Briefing Block
> ```
> {KIND}: {id} — {title}
> {one line of facts}
>
> ## What This Is About
>
> {2-4 sentences}
>
> ## Already Decided
>
> {the decisions on record, or "Nothing recorded."}
>
> ## Open Questions
>
> - {question id}: {question} — recommended: {recommended, or "none"}
> ```

---

## The Dialog

Ask one question per `AskUserQuestion` call. The user may see only the dialog while it is open, so each question carries its own context:

| `AskUserQuestion` field | Value |
|---|---|
| `header` | the header of the caller, 12 characters at most. Shorten the name in it, never the question id |
| `question` | the context sentences of the caller, then the question text, then `Why: {context or evidence}`. Four sentences at most |
| option `label` | `({letter}) {choice text}`. The dialog shows a label on one line, so when the choice text runs past eight words, shorten it and open that option's `description` with the full choice text |
| option order | the recommended choice first with ` (Recommended)` appended to its label, then the other choices in letter order, then the extra options of the caller, then `Skip this question` |
| recommended option `description` | `reason`, after the full choice text when its label was shortened |
| other option `description` | the full choice text when its label was shortened. Otherwise `Not the recommended choice.` or the caller's own words for it. With `recommended` null, `No recommendation recorded.` |
| `Skip this question` `description` | the text of the caller. It says what stays open |
| `preview` | none. The context sits in the question and the descriptions |

---

## The Number of Options

The tool takes 2 to 4 options for each question, and it refuses any other number. `Skip this question` always keeps its place.

- **The choices do not fit.** Keep the recommended choice, then as many others as fit, in letter order. Add one line to the question text for each choice that is left out, with its letter and its full text. Say there that the user can type a letter.
- **There is no choice.** Open no dialog. Heading "A Question With No Choices" says how to ask.

---

## A Question With No Choices

A click returns the label of an option and no other text. So no option can stand for an answer in the user's own words. When `choices` is empty, ask in plain text:

1. Print the question id, and the text that the `question` field of the dialog would hold. Add the `options` text and the `recommendation` when the payload carries them.
2. Ask the user to type the answer. Then name the words that they can type in place of an answer, each with its description from the caller: each extra option of the caller in lower case, such as `reject`, and then `skip`.
3. End the turn. The next message of the user is the reply. Ask the next question only after it.

When the reply holds no answer, say what is missing and ask again in plain text. One case is a reply that accepts a recommendation when none is recorded. Never open a dialog for such a question, also not after several replies.

---

## What an Answer Stores

| The user | Store |
|---|---|
| clicks a choice | `({letter}) {full choice text}`, also when the label was shortened. Notes that the user typed on the option follow on the next line, as typed |
| types words | the words as typed. Words that are only the letter of a choice also give that letter |
| clicks `Skip this question`, or types `skip` | nothing. The question stays open |
| only postpones, as with the word "later", typed or clicked | nothing. The reply is no answer, so treat it as a skip |
| accepts a recommendation that names no letter | the text of the `recommendation`, and then the words as typed on the next line |
| gives no words, as with an empty text entry of the dialog | nothing. Ask for the words in plain text, never in the same dialog again, then store them as typed |
| asks a question back | nothing, because a question is no answer. Reply to it, then ask again |

Write the text to a scratch file with the `Write` tool, and pass that file to the command of the caller. Never put the words of the user on a command line, because a quote or a line break in them can change the command.

---

## What a Script Refuses

The script that records an answer exits 1 and writes nothing when the text:

- is empty
- holds a heading line
- holds an unclosed fence
- holds a thematic-break line

A caller names the other refusals of its script. On a refusal, show the message, correct the text with the user and run the call again. Never edit the stored record by hand to get around a refusal.
