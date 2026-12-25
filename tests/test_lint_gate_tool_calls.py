#!/usr/bin/env python3
"""Tests for the ``Grep`` alternation matcher of ``lint_gate_tool_calls``.

Each alternation pattern writes its branches with a backslash-pipe, which the
native tool reads as a literal pipe. Each literal-pipe pattern anchors a real
pipe character and must stay silent.
"""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

import lint_gate_tool_calls as tool_calls

# The matcher before punctuation counted as a branch edge: a word character on
# each side. It is the known-bad arm of the new shapes.
_WORD_ONLY_RE = re.compile(r"(?<=\w)(?<!\\\w)\\\|(?=\w)")

# Alternations whose backslash-pipe sits beside punctuation.
_PUNCTUATION_ALTERNATIONS = {
    "escaped paren before the pipe": r"render_all\(\|render_core\(",
    "hyphen after the pipe": r"--post\|--drafts",
    "quote before the pipe": r'"build"\|--config',
    "escaped dollar after the pipe": r"USD\|\$[0-9]\|spend",
    "end anchor before a caret": r"0\r?$\|^GATE_B",
    "colon before a hyphen": r"CANDIDATE:\|--loop-candidate",
    "quoted string before a word": r'"delegated"\|plan_authoring"\]',
    "class escape on each side": r"\bfoo\b\|\bbar\b",
    "class escape after the pipe": r"TODO\|\s*FIXME",
    "group after the pipe": r"foo\|(bar)",
    "class on each side": r"[0-9]\|[a-z]",
    "escaped star before the pipe": r"\*\*Status\*\*\|Done",
    "dash-only branch": r"--post\|--\|--drafts",
    "group inside a table row": r"^\| run-(threshold \(refloor\)\|compact \(latched\))",
}

# The three patterns of the Check 8 fixture, all word alternations.
_WORD_ALTERNATIONS = {
    "frontmatter keys": r"^name:\|^description:",
    "parts words": r"split\|Parts\|no file-size",
    "section words": r"split\|500-line\|Splitting",
}

# Patterns whose backslash-pipe is a literal pipe.
_LITERAL_PIPE_GUARDS = {
    "quoted literal pipe in a call": r'startswith\("\|"\)',
    "anchored table row": r"^\| 1[12] ",
    "pipes between spaces": r"\| Check \|",
    "negated pipe class on each side": r"[^|]*\|[^|]*",
    "table row with a group": r"^\| *(C[0-9]{2}|FP) *\|",
    "separator row": r"^\|---\|---\|",
    "aligned separator row": r"\|:---\|---:\|",
    "separator with no leading pipe": r"---\|---",
    "table row with escaped punctuation": r"\|USD\|\$5\|",
    "table row with escaped parens": r"\|f\(\)\|\.claude",
    "table row with escaped brackets": r"\|\[x\]\|done",
    "escaped regex source beside a bare pipe": r"\(\[\^0-9\]\|\$\)|grep -w",
    "quoted string that ends in a pipe": r'split\("a\|"\)',
    "quoted string that starts with a pipe": r'"\|-"',
}


def _flagged(pattern):
    return tool_calls.grep_alternation_call(f"Grep  pattern='{pattern}'  path='x.md'")


class TestGrepAlternationCall(unittest.TestCase):
    def test_punctuation_alternations_are_flagged(self):
        for name, pattern in _PUNCTUATION_ALTERNATIONS.items():
            with self.subTest(name=name):
                self.assertIsNotNone(_flagged(pattern))

    def test_word_alternations_stay_flagged(self):
        for name, pattern in _WORD_ALTERNATIONS.items():
            with self.subTest(name=name):
                self.assertIsNotNone(_flagged(pattern))

    def test_literal_pipe_guards_are_silent(self):
        for name, pattern in _LITERAL_PIPE_GUARDS.items():
            with self.subTest(name=name):
                self.assertIsNone(_flagged(pattern))

    def test_word_only_matcher_misses_every_punctuation_shape(self):
        for name, pattern in _PUNCTUATION_ALTERNATIONS.items():
            with self.subTest(name=name):
                # A shape that also holds a word alternation would prove nothing.
                self.assertIsNone(_WORD_ONLY_RE.search(pattern))

    def test_a_wrong_line_is_a_counter_example(self):
        line = r"WRONG: Grep  pattern='f\(\|g\('"
        self.assertIsNone(tool_calls.grep_alternation_call(line))


if __name__ == "__main__":
    unittest.main()
