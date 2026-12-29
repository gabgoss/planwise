# Design Document

A design names each part of the work and says how the part behaves. Copy this form, and replace each example with your own text.

- Write one `### <name>` heading per part, below `## Design Parts`.
- Give each part a line `**Kind:**`. A part may have several kinds, with commas between them.
- Say in the first sentences what the part does.
- Answer each question below its heading. The comment there holds the question.
- Answer the questions about the whole design below `## Design Questions`.

The script `plan_questions.py` finds each missing answer. The option `--design FILE` prints one `ASK:` line for each. The option `--form KIND` prints one part of this form.

## Design Parts

Each kind stands here once. Keep only the kinds that your design needs.

### totals per customer

**Kind:** code

It reads `data/invoices.csv` and writes one total per customer to `out/totals.csv`.

<!-- `walk-order` stands here too when the text tells a person or an agent what to do. -->

<!-- `what-is-lost` stands here too when the text says that the part replaces something. -->

#### cases

<!-- Give a table Input, From, Result with one accepted and one rejected input. For code and for a format, add an absent, an empty, a double, a wrongly shaped and a left-over input. For a pattern, a reader of text, a limit or a derived path, add the inputs that the script lists, or write that the group does not apply, and why. From names a real file, or reads `made up because ...`. Result may read `cannot happen because ...`. -->

<!-- The rows of each group:
- pattern: `file at the root`, `file in a deep folder`
- reader of text: `fenced block`, `last section`, `trailing comment`, `stale reference`
- limit: `just below`, `at the limit`, `just above`
- derived path: `real path`
The result of a `limit` row reads `before: ...; after: ...`. The `real path` row names a real file. -->

| Input | From | Result |
|---|---|---|
| accepted: a row with a customer and an amount | `data/invoices.csv` | the row counts |
| rejected: a row with the amount `ten` | made up because no row holds a word | refused with its line number |
| absent | made up because the file always exists here | refused, and the message names the file |
| empty | made up because the file always has rows | no row and no error |
| double | made up because no invoice stands twice | the second row is refused |
| wrongly shaped | made up because no row lacks a column | refused with its line number |
| left-over | made up because no run ever stopped halfway | cannot happen because each run writes a new file |

- pattern: does not apply, because one file is named
- reader of text: does not apply, because the file holds no prose
- limit: does not apply, because no number bounds the input
- derived path: does not apply, because no path is computed

#### call-fails

<!-- For each call to a tool, a file or a service: what happens on an error, an empty answer and no effect at all? Which of them reads like success? Asked when the text names a command, a file or a service. -->

- error: the run stops with exit 2 and names the call
- empty answer: the run writes no total and prints a warning
- no effect: the run reads its output again and stops when it is missing
- reads like success: the empty answer, so the warning names it

#### outside-target

<!-- Which test in the code refuses a target outside its folder? Give one real path that it must refuse, and what it returns. Asked when the text says that the part writes, deletes or starts something. -->

- test: `test_an_output_outside_the_out_folder_is_refused`
- refuses: `data/invoices.csv`
- returns: exit 2, and the file stays as it is

#### already-there

<!-- Give the search that looked for the same job in the project, and its hits. For each hit: extend it, replace it, or say why both stay and what keeps them equal. -->

- search: `Grep pattern='invoices.csv' path='tools'`

| Hit | Decision |
|---|---|
| `tools/print_invoice.py` | both stay because it prints one invoice; equal: both call `read_rows` |

### row of the totals file

**Kind:** format

One row holds a customer, a total and a currency.

<!-- `walk-order` stands here too when the text tells a person or an agent what to do. -->

<!-- `what-is-lost` stands here too when the text says that the part replaces something. -->

#### cases

<!-- Give a table Input, From, Result with one accepted and one rejected input. For code and for a format, add an absent, an empty, a double, a wrongly shaped and a left-over input. For a pattern, a reader of text, a limit or a derived path, add the inputs that the script lists, or write that the group does not apply, and why. From names a real file, or reads `made up because ...`. Result may read `cannot happen because ...`. -->

<!-- The rows of each group:
- pattern: `file at the root`, `file in a deep folder`
- reader of text: `fenced block`, `last section`, `trailing comment`, `stale reference`
- limit: `just below`, `at the limit`, `just above`
- derived path: `real path`
The result of a `limit` row reads `before: ...; after: ...`. The `real path` row names a real file. -->

| Input | From | Result |
|---|---|---|
| accepted: a row with a customer and an amount | `data/invoices.csv` | the row counts |
| rejected: a row with the amount `ten` | made up because no row holds a word | refused with its line number |
| absent | made up because the file always exists here | refused, and the message names the file |
| empty | made up because the file always has rows | no row and no error |
| double | made up because no invoice stands twice | the second row is refused |
| wrongly shaped | made up because no row lacks a column | refused with its line number |
| left-over | made up because no run ever stopped halfway | cannot happen because each run writes a new file |

- pattern: does not apply, because one file is named
- reader of text: does not apply, because the file holds no prose
- limit: does not apply, because no number bounds the input
- derived path: does not apply, because no path is computed

#### value-path

<!-- Give a table Value, Comes from, Written by, Read by, Exact form, Joined by. When can one thing count twice? Which later step changes the thing that the value describes? -->

| Value | Comes from | Written by | Read by | Exact form | Joined by |
|---|---|---|---|---|---|
| total | the amounts of `data/invoices.csv` | the export | the yearly report | a whole number of cents | the customer |

- counts twice: when a customer has two spellings
- changed by: the correction of an invoice after the export

#### already-there

<!-- Give the search that looked for the same job in the project, and its hits. For each hit: extend it, replace it, or say why both stay and what keeps them equal. -->

- search: `Grep pattern='invoices.csv' path='tools'`

| Hit | Decision |
|---|---|
| `tools/print_invoice.py` | both stay because it prints one invoice; equal: both call `read_rows` |

### each invoice has a customer

**Kind:** check

It reports each row whose customer is empty.

<!-- `walk-order` stands here too when the text tells a person or an agent what to do. -->

<!-- `what-is-lost` stands here too when the text says that the part replaces something. -->

#### cases

<!-- Give a table Input, From, Result with one accepted and one rejected input. For code and for a format, add an absent, an empty, a double, a wrongly shaped and a left-over input. For a pattern, a reader of text, a limit or a derived path, add the inputs that the script lists, or write that the group does not apply, and why. From names a real file, or reads `made up because ...`. Result may read `cannot happen because ...`. -->

<!-- The rows of each group:
- pattern: `file at the root`, `file in a deep folder`
- reader of text: `fenced block`, `last section`, `trailing comment`, `stale reference`
- limit: `just below`, `at the limit`, `just above`
- derived path: `real path`
The result of a `limit` row reads `before: ...; after: ...`. The `real path` row names a real file. -->

| Input | From | Result |
|---|---|---|
| accepted: a row with a customer and an amount | `data/invoices.csv` | the row counts |
| rejected: a row with the amount `ten` | made up because no row holds a word | refused with its line number |
| absent | made up because the file always exists here | refused, and the message names the file |
| empty | made up because the file always has rows | no row and no error |
| double | made up because no invoice stands twice | the second row is refused |
| wrongly shaped | made up because no row lacks a column | refused with its line number |
| left-over | made up because no run ever stopped halfway | cannot happen because each run writes a new file |

- pattern: does not apply, because one file is named
- reader of text: does not apply, because the file holds no prose
- limit: does not apply, because no number bounds the input
- derived path: does not apply, because no path is computed

#### check-errors

<!-- Which correct real input would it reject? Give the command over the existing files, the number of hits and how many are right, or the first task that measures it. Which real defect would it pass, which files or routes does it never read, and what finds that defect instead? -->

- rejects: a cash sale, which has no customer
- command: `Grep pattern=';;' path='data/invoices.csv' output_mode='count'`
- hits: 0
- right: 0
- passes: an invoice with the wrong customer
- never reads: the invoices on paper
- found by: the yearly audit

#### already-there

<!-- Give the search that looked for the same job in the project, and its hits. For each hit: extend it, replace it, or say why both stay and what keeps them equal. -->

- search: `Grep pattern='invoices.csv' path='tools'`

| Hit | Decision |
|---|---|
| `tools/print_invoice.py` | both stay because it prints one invoice; equal: both call `read_rows` |

### amounts in cents

**Kind:** rule

An amount is a whole number of cents.

<!-- `walk-order` stands here too when the text tells a person or an agent what to do. -->

<!-- `what-is-lost` stands here too when the text says that the part replaces something. -->

#### cases

<!-- Give a table Input, From, Result with one accepted and one rejected input. For code and for a format, add an absent, an empty, a double, a wrongly shaped and a left-over input. For a pattern, a reader of text, a limit or a derived path, add the inputs that the script lists, or write that the group does not apply, and why. From names a real file, or reads `made up because ...`. Result may read `cannot happen because ...`. -->

<!-- The rows of each group:
- pattern: `file at the root`, `file in a deep folder`
- reader of text: `fenced block`, `last section`, `trailing comment`, `stale reference`
- limit: `just below`, `at the limit`, `just above`
- derived path: `real path`
The result of a `limit` row reads `before: ...; after: ...`. The `real path` row names a real file. -->

| Input | From | Result |
|---|---|---|
| accepted: a row with a customer and an amount | `data/invoices.csv` | the row counts |
| rejected: a row with the amount `ten` | made up because no row holds a word | refused with its line number |
| absent | made up because the file always exists here | refused, and the message names the file |
| empty | made up because the file always has rows | no row and no error |
| double | made up because no invoice stands twice | the second row is refused |
| wrongly shaped | made up because no row lacks a column | refused with its line number |
| left-over | made up because no run ever stopped halfway | cannot happen because each run writes a new file |

- pattern: does not apply, because one file is named
- reader of text: does not apply, because the file holds no prose
- limit: does not apply, because no number bounds the input
- derived path: does not apply, because no path is computed

#### check-errors

<!-- Which correct real input would it reject? Give the command over the existing files, the number of hits and how many are right, or the first task that measures it. Which real defect would it pass, which files or routes does it never read, and what finds that defect instead? -->

- rejects: a cash sale, which has no customer
- command: `Grep pattern=';;' path='data/invoices.csv' output_mode='count'`
- hits: 0
- right: 0
- passes: an invoice with the wrong customer
- never reads: the invoices on paper
- found by: the yearly audit

#### already-there

<!-- Give the search that looked for the same job in the project, and its hits. For each hit: extend it, replace it, or say why both stay and what keeps them equal. -->

- search: `Grep pattern='invoices.csv' path='tools'`

| Hit | Decision |
|---|---|
| `tools/print_invoice.py` | both stay because it prints one invoice; equal: both call `read_rows` |

### life of an invoice

**Kind:** order

An invoice is open, then paid, then closed.

<!-- `what-is-lost` stands here too when the text says that the part replaces something. -->

#### walk-order

<!-- For each branch or state, give one input that reaches it while the rows above it stand. What happens after a stop, a second try and a split over two tasks? Who acts, and when? Which later steps does each branch skip, and where is it recorded? -->

| Branch | Input | Skips | Recorded in |
|---|---|---|---|
| paid | an open invoice and its payment | the reminder | the column `state` |
| closed | a paid invoice after 30 days | none | the column `state` |

- after a stop: the state stays, and the next run goes on from it
- after a second try: the same state
- after a split: the second task reads the column `state`
- who acts: the bookkeeper
- when: each Friday

#### already-there

<!-- Give the search that looked for the same job in the project, and its hits. For each hit: extend it, replace it, or say why both stay and what keeps them equal. -->

- search: `Grep pattern='invoices.csv' path='tools'`

| Hit | Decision |
|---|---|
| `tools/print_invoice.py` | both stay because it prints one invoice; equal: both call `read_rows` |

### nightly export

**Kind:** automatic action

It starts the export at midnight and writes the result to `out/export.log`.

<!-- `walk-order` stands here too when the text tells a person or an agent what to do. -->

<!-- `what-is-lost` stands here too when the text says that the part replaces something. -->

#### call-fails

<!-- For each call to a tool, a file or a service: what happens on an error, an empty answer and no effect at all? Which of them reads like success? Asked when the text names a command, a file or a service. -->

- error: the run stops with exit 2 and names the call
- empty answer: the run writes no total and prints a warning
- no effect: the run reads its output again and stops when it is missing
- reads like success: the empty answer, so the warning names it

#### outside-target

<!-- Which test in the code refuses a target outside its folder? Give one real path that it must refuse, and what it returns. Asked when the text says that the part writes, deletes or starts something. -->

- test: `test_an_output_outside_the_out_folder_is_refused`
- refuses: `data/invoices.csv`
- returns: exit 2, and the file stays as it is

#### off-switch

<!-- What may it touch? How does a person turn it off? In which case does it block correct work, and what then releases it? -->

- touches: the folder `out/`
- turned off by: the setting `nightly: off`
- blocks correct work: when a person runs the export at midnight
- released by: the end of the nightly run

#### already-there

<!-- Give the search that looked for the same job in the project, and its hits. For each hit: extend it, replace it, or say why both stay and what keeps them equal. -->

- search: `Grep pattern='invoices.csv' path='tools'`

| Hit | Decision |
|---|---|
| `tools/print_invoice.py` | both stay because it prints one invoice; equal: both call `read_rows` |

### speed of the export

**Kind:** experiment

It measures the time of one export with an index and without one.

<!-- `walk-order` stands here too when the text tells a person or an agent what to do. -->

<!-- `what-is-lost` stands here too when the text says that the part replaces something. -->

#### separates

<!-- What does each outcome show that no other outcome shows? Which version runs? Which one thing differs between the arms? What else could cause the same result? Where does the user need the result, where does the run measure it, and which record of a program proves it? -->

| Outcome | Shows | Record |
|---|---|---|
| the index is faster by 10 percent or more | the index pays for itself | `out/times.json` |
| any other time | the index is not worth its space | `out/times.json` |

- version: the export of this week
- differs: the index
- other cause: a warm cache, so each arm starts cold
- needed in: the nightly run
- measured in: a run by hand
- carries over: `out/export.log` shows the same time at night

### monthly sheet

**Kind:** removal

The sheet `data/monthly.csv` goes.

<!-- `walk-order` stands here too when the text tells a person or an agent what to do. -->

#### what-is-lost

<!-- List each file, field and behavior of the old form, by a command. Mark each one as kept, moved or dropped on purpose. -->

- command: `Grep pattern='^' path='data/monthly.csv' output_mode='content'`

| Member | Mark |
|---|---|
| the total per customer | moved to `out/totals.csv` |
| the total per month | kept in the yearly report |
| the note column | dropped because nobody fills it |

## Design Questions

### runs-where

<!-- From which folder, on which systems, with which encoding and which tools do these parts run? How does the host offer a new tool or command? Name the command that showed it, and each part that differs. -->

- folder: the project root
- systems: Windows and Linux
- encoding: UTF-8
- tools: Python 3.12
- offered: at once
- shown by: `python --version`
- differs: none

### binding-rules

<!-- Which project rules and locked decisions limit this design? Give each path and heading. Where two rules, gates or parts apply to one subject, which one wins? Asked when the project has rules. -->

| Path | Heading | Limits |
|---|---|---|
| `CLAUDE.md` | Amounts | each total is a whole number of cents |

- wins: the rule about amounts, before the form of the old sheet

### open-choice

<!-- Which choice is still open? Name who decides, the default, the time and where the answer is written, or write `none`. -->

| Choice | Decided by | Default | When | Written in |
|---|---|---|---|---|
| the currency of a foreign invoice | the owner | euro | before the first task | `docs/choices.md` |
