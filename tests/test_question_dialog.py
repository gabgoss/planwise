"""Pins the one home of the question dialog rules, `references/question-dialog.md`.

An answer command cites that reference and states only its own values. The tests compare
the reference with the handlers that cite it, with the two producers in
`scripts/backlog_questions.py`, and with the second dialog table in
`references/backlog-creation-process.md`.

Each test runs its check on the shipped text, then on a copy in memory with one break, where
the check must fail. So a green run also shows that each check can see its subject.

Cannot see: a rule that a handler restates in other words, and a rule that the reference
drops without losing one of the pinned phrases, keys or headings.

Run with:  python -m pytest tests/test_question_dialog.py -q
"""

import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))

import backlog_questions

CITATION = "references/question-dialog.md"
ANSWER_STEP = "backlog-Part-3-Answers.md"
NO_CHOICES = "A Question With No Choices"
RULE_PHRASES = (
    "eight words", "letter order", "12 characters", "Four sentences", "thematic-break", "2 to 4 options",
)
ORDER_PARTS = ("recommended choice first", "` (Recommended)`", "letter order", "`Skip this question`")
SECTION = """## Open Questions

### Q1. Which store keeps the list?
The list must survive a restart.
Options: (A) a file (B) a database
Recommendation: A. One file is enough.
Evidence: the list holds ten lines.

Answer:
"""
# One refused text for each bullet of "What a Script Refuses", keyed by words of the bullet.
REFUSED = {
    "is empty": " \n",
    "heading line": "Use a file.\n## Why",
    "unclosed fence": "Use a file.\n```\nx = 1",
    "thematic-break line": "Use a file.\n\n---\n\nIt is enough.",
}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def section(text: str, title: str) -> str:
    """The body of `## {title}`, up to the next `## ` line outside a callout."""
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if match is None:
        raise AssertionError(f"no heading '## {title}'")
    return match.group(1)


def table_rows(text: str) -> list[str]:
    """The body rows of the tables in the text, without a head row and its rule."""
    lines = text.split("\n")
    return [
        line for n, line in enumerate(lines)
        if line.startswith("| ") and not (n + 1 < len(lines) and lines[n + 1].startswith("|---"))
    ]


class TestQuestionDialog(unittest.TestCase):
    def setUp(self):
        self.reference = read(PLUGIN / CITATION)
        self.process = read(PLUGIN / "references" / "backlog-creation-process.md")
        self.handlers = {
            path.name: text
            for path in sorted((PLUGIN / "handlers").glob("*.md"))
            if CITATION in (text := read(path))
        }

    def broken(self, text: str, old: str, new: str) -> str:
        """The text with one break. The replaced part must exist, or the arm proves nothing."""
        self.assertIn(old, text)
        return text.replace(old, new, 1)

    def assert_fails(self, check, *args):
        with self.assertRaises(AssertionError):
            check(*args)

    def check_one_home(self, handlers, reference):
        self.assertTrue(handlers, f"no handler names {CITATION}")
        for phrase in RULE_PHRASES:
            self.assertIn(phrase, reference)
            for name, text in handlers.items():
                self.assertNotIn(phrase, text, f"{name} restates a rule of {CITATION}")

    def test_dialog_rules_have_one_home(self):
        self.check_one_home(self.handlers, self.reference)
        for phrase in RULE_PHRASES:
            with self.subTest(phrase=phrase):
                bad = {name: f"{text}\n{phrase}\n" for name, text in self.handlers.items()}
                self.assert_fails(self.check_one_home, bad, self.reference)
        self.assert_fails(self.check_one_home, {}, self.reference)

    def check_keys(self, reference):
        blocks = backlog_questions.parse_question_blocks(SECTION)
        self.assertEqual(len(blocks), 1)
        self.assertTrue(all(blocks[0].values()), f"a line of the sample was not read: {blocks[0]}")
        rows = table_rows(section(reference, "The Question Payload"))
        named = [key for row in rows for key in re.findall(r"`([^`]+)`", row.split("|")[1])]
        self.assertEqual(sorted(named), sorted(blocks[0]))

    def test_dialog_keys_come_from_the_producer(self):
        self.check_keys(self.reference)
        self.assert_fails(self.check_keys, self.broken(self.reference, "`recommended`, `reason`", "`recommended`"))
        self.assert_fails(self.check_keys, self.broken(self.reference, "| `options` |", "| `options`, `answer` |"))

    def check_refusals(self, reference):
        bullets = [
            line for line in section(reference, "What a Script Refuses").split("\n") if line.startswith("- ")
        ]
        self.assertEqual(len(bullets), len(REFUSED), bullets)
        for words, text in REFUSED.items():
            self.assertEqual(sum(words in bullet for bullet in bullets), 1, words)
            with self.assertRaises(backlog_questions.QuestionError, msg=words):
                backlog_questions.validate_answer_text(text)

    def test_dialog_refusals_come_from_the_producer(self):
        self.assertEqual(backlog_questions.validate_answer_text("Use a file.\n"), "Use a file.")
        self.check_refusals(self.reference)
        self.assert_fails(self.check_refusals, self.broken(self.reference, "- holds an unclosed fence\n", ""))
        self.assert_fails(
            self.check_refusals, self.broken(self.reference, "- is empty\n", "- is empty\n- is too long\n")
        )

    def check_tables_agree(self, *texts):
        for text in texts:
            rows = table_rows(text)
            label = [row for row in rows if row.startswith("| option `label` |")]
            order = [row for row in rows if row.startswith("| option order |")]
            self.assertEqual((len(label), len(order)), (1, 1))
            self.assertIn("({letter}) {choice", label[0])
            self.assertIn("eight words", label[0])
            places = [order[0].find(part) for part in ORDER_PARTS]
            self.assertNotIn(-1, places, order[0])
            self.assertEqual(places, sorted(places), order[0])

    def test_dialog_two_tables_agree(self):
        self.check_tables_agree(self.reference, self.process)
        for old, new in (
            ("eight words", "ten words"),
            ("` (Recommended)`", "` (Default)`"),
            ("recommended choice first", "recommended choice last"),
        ):
            with self.subTest(old=old):
                self.assert_fails(self.check_tables_agree, self.broken(self.reference, old, new), self.process)
                self.assert_fails(self.check_tables_agree, self.reference, self.broken(self.process, old, new))

    def check_two_options(self, reference, handlers):
        body = section(reference, "The Number of Options")
        self.assertIn("2 to 4 options", body)
        bullets = [line for line in body.split("\n") if line.startswith("- **There is no choice.**")]
        self.assertEqual(len(bullets), 1)
        self.assertIn("Open no dialog.", bullets[0])
        self.assertIn(f'"{NO_CHOICES}"', bullets[0])
        self.assertTrue(handlers)
        for name, text in handlers.items():
            self.assertNotRegex(text, r"Skip this question`? alone", name)

    def test_dialog_never_has_one_option(self):
        self.check_two_options(self.reference, self.handlers)
        bad = self.broken(self.reference, "Open no dialog.", "Offer `Skip this question`.")
        self.assert_fails(self.check_two_options, bad, self.handlers)
        alone = {name: f"{text}\nOffer `Skip this question` alone.\n" for name, text in self.handlers.items()}
        self.assert_fails(self.check_two_options, self.reference, alone)

    def check_no_choices(self, reference, handlers):
        self.assertNotRegex(reference, r"Type an answer|Type something|\"Other\"")
        body = section(reference, NO_CHOICES)
        for part in ("ask in plain text:", "each extra option of the caller", "`reject`", "`skip`",
                     "ask again in plain text", "Never open a dialog"):
            self.assertIn(part, body)
        rows = [row for row in table_rows(section(reference, "What an Answer Stores")) if "gives no words" in row]
        self.assertEqual(len(rows), 1)
        self.assertIn("in plain text, never in the same dialog again", rows[0])
        self.assertTrue(handlers)
        for name, text in handlers.items():
            calls = [line for line in text.split("\n") if re.search(r"Ask one `AskUserQuestion` per ", line)]
            self.assertEqual(len(calls), 1, name)
            self.assertIn("with no `choices` opens no dialog: ask it in plain text", calls[0], name)

    def test_dialog_a_question_with_no_choices_is_asked_in_plain_text(self):
        self.check_no_choices(self.reference, self.handlers)
        for old, new in (
            ("Open no dialog.", "Offer `Type an answer`."),
            ("Open no dialog.", 'Name the entry "Other".'),
            ("ask in plain text:", "ask:"),
            ("each extra option of the caller", "no extra option"),
            ("and then `skip`", "and no other"),
            ("ask again in plain text", "ask again"),
            ("Never open a dialog", "Open a dialog"),
            ("in plain text, never in the same dialog again", "again"),
        ):
            with self.subTest(old=old, new=new):
                self.assert_fails(self.check_no_choices, self.broken(self.reference, old, new), self.handlers)
        for name, text in self.handlers.items():
            with self.subTest(handler=name):
                bad = {**self.handlers, name: self.broken(text, "opens no dialog", "opens a dialog")}
                self.assert_fails(self.check_no_choices, self.reference, bad)

    def check_own_values(self, handler):
        rows = table_rows(handler)
        self.assertIn("| `header` | `Q{n} {id}` |", rows)
        skip = [row for row in rows if row.startswith("| `Skip this question` `description` |")]
        self.assertEqual(len(skip), 1)
        self.assertIn("| `Leaves Answer: empty", skip[0])
        self.assertIn("--answer --id {item-id}", handler)
        self.assertEqual(len(re.findall(r"^\*\*2b\. Ask one", handler, re.MULTILINE)), 1)

    def test_dialog_answer_step_keeps_its_values(self):
        handler = self.handlers[ANSWER_STEP]
        self.check_own_values(handler)
        for part in ("`Q{n} {id}`", "Leaves Answer: empty", "--answer --id", "**2b. Ask one"):
            with self.subTest(part=part):
                self.assert_fails(self.check_own_values, self.broken(handler, part, "gone"))

    def check_postponement(self, reference):
        rows = [
            row for row in table_rows(section(reference, "What an Answer Stores"))
            if all(word in row for word in ("postpones", "later", "nothing", "skip"))
        ]
        self.assertEqual(len(rows), 1)

    def test_dialog_a_postponement_is_a_skip(self):
        self.check_postponement(self.reference)
        row = next(line for line in self.reference.split("\n") if "postpones" in line)
        self.assert_fails(self.check_postponement, self.broken(self.reference, row + "\n", ""))


if __name__ == "__main__":
    unittest.main()
