"""Tests for the substitution of the shell variables a task file declares.

Covers ``declared_variables`` and ``substitute`` directly, and the linter end
to end. Every tree is built under a temporary directory outside the shipped
plugin tree.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from lint_verification_gates import _lint, coverage_line, execute_command


def _fence(*lines, info="bash"):
    return "\n".join([f"```{info}", *lines, "```", ""])


def _resolve(text, command):
    import lint_gate_variables as variables

    return variables.substitute(command, variables.declared_variables(text))


class TestDeclarations(unittest.TestCase):
    def test_the_plain_declaration_forms_are_read(self):
        for line in (
            "SRV=src",
            "export SRV=src",
            "SRV='src'",
            'SRV="src"',
            "SRV=src   # the source folder",
            "  SRV=src",
            "> SRV=src",
        ):
            with self.subTest(line=line):
                text = _fence(line)
                if line.startswith(">"):
                    text = "> ```bash\n> SRV=src\n> ```\n"
                self.assertEqual(_resolve(text, "ls $SRV"), ("ls src", None))

    def test_a_crlf_file_reads_the_same(self):
        self.assertEqual(_resolve("```bash\r\nSRV=src\r\n```\r\n", "ls $SRV"), ("ls src", None))

    def test_a_line_outside_a_fence_declares_nothing(self):
        self.assertEqual(_resolve("SRV=src\n", "ls $SRV"), ("ls $SRV", None))

    def test_an_environment_prefix_declares_nothing(self):
        self.assertEqual(_resolve(_fence("SRV=src python x.py"), "ls $SRV"), ("ls $SRV", None))

    def test_a_value_with_no_static_reading_gives_a_reason(self):
        cases = {
            "SRV=$(git rev-parse HEAD)": "command substitution",
            "SRV=`git rev-parse HEAD`": "command substitution",
            'SRV="$HOME/src"': "expansion",
            "SRV=$OTHER": "expansion",
            "SRV=*.py": "metacharacter",
            "SRV='a|b'": "metacharacter",
            "SRV=a#b": "holds",
            r"SRV=C:\src": "holds",
            "SRV=": "empty",
            "SRV+=more": "changes",
            "SRV=other; ls": "changes",
            "for SRV in a b; do": "changes",
            "read -r SRV": "changes",
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                resolved, reason = _resolve(_fence("SRV=src", line), "ls $SRV")
                self.assertIsNone(resolved)
                self.assertIn(expected, reason)
                self.assertIn("SRV", reason)

    def test_two_different_values_give_a_reason_and_a_repeat_does_not(self):
        resolved, reason = _resolve(_fence("SRV=one") + _fence("SRV=two"), "ls $SRV")
        self.assertIsNone(resolved)
        self.assertIn("two different values", reason)
        self.assertEqual(_resolve(_fence("SRV=one", "SRV=one"), "ls $SRV"), ("ls one", None))


class TestSubstitution(unittest.TestCase):
    TEXT = _fence("SRV=src")

    def test_quoting_decides_what_expands(self):
        cases = {
            "ls $SRV/a": "ls src/a",
            "ls ${SRV}/a": "ls src/a",
            'ls "$SRV/a"': 'ls "src/a"',
            "ls '$SRV/a'": "ls '$SRV/a'",
            'ls "it\'s $SRV"': 'ls "it\'s src"',
            r"ls \$SRV": r"ls \$SRV",
            r'ls "\$SRV"': r'ls "\$SRV"',
            "ls $$SRV": "ls $$SRV",
            "ls $SRVX ${SRV:-x}": "ls $SRVX ${SRV:-x}",
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(_resolve(self.TEXT, command), (expected, None))


class TestRebindingForms(unittest.TestCase):
    def test_every_line_that_may_rebind_a_name_gives_a_reason(self):
        for line in (
            "true && SRV=other",
            "cd d; SRV=other",
            "then SRV=other",
            "A=1 SRV=other",
            "declare SRV=other",
            "local SRV=other",
            "readonly SRV=other",
            "typeset -x SRV=other",
            "unset SRV",
            "unset -v A SRV",
            "ls | while read SRV",
            'read -p "a name" SRV',
            "printf -v SRV '%s' other",
            'SRV=a"b"',
            "SRV=(a b)",
            "SRV[0]=other",
            ": ${SRV:=other}",
            "((SRV++))",
            'eval "SRV=other"',
            "mapfile -t SRV",
            "getopts ab SRV",
            "source env.sh",
            ". ./env.sh",
            'eval "$(tool env)"',
            "! SRV=other",
            "time read SRV",
            "builtin read SRV",
            "command unset SRV",
            "< x.txt read SRV",
        ):
            with self.subTest(line=line):
                resolved, reason = _resolve(_fence("SRV=src", line), "ls $SRV")
                self.assertIsNone(resolved)
                self.assertIn("SRV", reason)

    def test_a_line_that_binds_nothing_keeps_the_value(self):
        for line in (
            "# SRV=other",
            "ls x   # expect SRV=1",
            "ls --SRV=other",
            "SRV=other python x.py",
            "source .venv/Scripts/activate",
            ". .venv/bin/activate",
            "Grep pattern='SRV=x' path='src'",
            "grep -c alpha $SRV/a.py",
        ):
            with self.subTest(line=line):
                self.assertEqual(_resolve(_fence("SRV=src", line), "ls $SRV"), ("ls src", None))

    def test_a_heredoc_body_declares_nothing(self):
        text = _fence("SRV=src", "cat <<'EOF' > x.txt", "SRV=fake", "EOF")
        self.assertEqual(_resolve(text, "ls $SRV"), ("ls src", None))

    def test_only_a_real_heredoc_hides_the_lines_after_it(self):
        for line in ('grep -c "<<EOF" x.md', "echo $((1<<n))", "((x = 1 << shift))"):
            with self.subTest(line=line):
                resolved, reason = _resolve(_fence("SRV=src", line, "SRV=other"), "ls $SRV")
                self.assertIsNone(resolved)
                self.assertIn("SRV", reason)

    def test_a_line_that_continues_a_string_or_a_command_declares_no_value(self):
        for lines in (('python -c "', "SRV=fake", '"'), ("env \\", "SRV=fake")):
            with self.subTest(lines=lines):
                resolved, reason = _resolve(_fence(*lines), "ls $SRV")
                self.assertIsNone(resolved)
                self.assertIn("SRV", reason)

    def test_a_source_line_leaves_a_later_declaration_alone(self):
        self.assertEqual(_resolve(_fence("source env.sh", "SRV=src"), "ls $SRV"), ("ls src", None))

    def test_a_declaration_inside_a_block_has_no_static_value(self):
        for lines in (
            ("if test -f x; then", "  SRV=src", "fi"),
            ("for d in a b; do", "  SRV=src", "done"),
            ("case $x in", "  SRV=src", "esac"),
            ("test -f x || {", "  SRV=src", "}"),
            ("setup() {", "  SRV=src", "}"),
        ):
            with self.subTest(lines=lines):
                resolved, reason = _resolve(_fence(*lines), "ls $SRV")
                self.assertIsNone(resolved)
                self.assertIn("block", reason)

    def test_a_declaration_after_a_closed_block_is_read(self):
        for lines in (
            ("if test -f x; then", "  ls", "fi", "SRV=src"),
            ("for d in a b; do ls; done", "SRV=src"),
            ("setup() {", "  ls", "}", "SRV=src"),
            ('grep -c "if " x.py', "SRV=src"),
        ):
            with self.subTest(lines=lines):
                self.assertEqual(_resolve(_fence(*lines), "ls $SRV"), ("ls src", None))

    def test_only_a_shell_fence_declares(self):
        for info in ("python", "yaml", "console", "powershell", "text"):
            with self.subTest(info=info):
                text = _fence('mode="strict"', info=info)
                self.assertEqual(_resolve(text, "ls $mode"), ("ls $mode", None))
        for info in ("", "bash", "sh", "shell", "zsh", "bash title"):
            with self.subTest(info=info):
                text = _fence('mode="strict"', info=info)
                self.assertEqual(_resolve(text, "ls $mode"), ("ls strict", None))


class TestPluginRootValues(unittest.TestCase):
    ROOT = "C:/Users/O'Brien/Program Files (x86)/plugin"

    def _resolve(self, declaration, command, root=ROOT):
        import lint_gate_variables as variables

        return variables.substitute(command, variables.declared_variables(_fence(declaration), root))

    def test_a_double_quoted_use_takes_any_ordinary_root(self):
        self.assertEqual(
            self._resolve('R="{plugin_root}/scripts"', 'ls "$R/a.py"'),
            (f'ls "{self.ROOT}/scripts/a.py"', None),
        )

    def test_an_unquoted_use_of_a_root_with_a_quote_gives_a_reason(self):
        resolved, reason = self._resolve('R="{plugin_root}/scripts"', "ls $R/a.py")
        self.assertIsNone(resolved)
        self.assertIn("double quotes", reason)

    def test_a_declaration_the_shell_would_split_gives_a_reason(self):
        for declaration in ("R={plugin_root}/scripts", 'R="{plugin_root}"/scripts'):
            with self.subTest(declaration=declaration):
                resolved, reason = self._resolve(declaration, 'ls "$R"', "C:/a b/plugin")
                self.assertIsNone(resolved)
                self.assertIn("R", reason)


class TestLinter(unittest.TestCase):
    def _plan(self, declarations, gates):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "src").mkdir()
        (root / "src" / "a.py").write_text("alpha\nalpha\n", encoding="utf-8")
        (root / "TASK-01-Variables.md").write_text(
            "# Task: Variables\n\n## Verification Commands\n\n**Before:**\n"
            + _fence(*declarations)
            + "\n**After:**\n"
            + _fence(*(f"{gate}   # expect 2" for gate in gates)),
            encoding="utf-8",
        )
        findings, context = _lint(root, True)
        return findings, context, [c for c in context.commands if c.block == "After"]

    def test_a_declared_variable_runs_in_every_unquoted_and_double_quoted_form(self):
        gates = [
            "grep -c alpha $SRV/a.py",
            'grep -c alpha "$SRV/a.py"',
            "grep -c alpha ${SRV}/a.py",
        ]
        findings, context, commands = self._plan(["SRV=src"], gates)
        self.assertEqual(coverage_line(context), "Coverage: checked 3 of 3 gates; 0 refused.")
        self.assertEqual([c.result["stdout"].strip() for c in commands], ["2", "2", "2"])
        self.assertEqual([c.command for c in commands], gates)
        self.assertEqual([c.is_placeholder for c in commands], [False] * 3)
        # The measured value is read from the substituted command.
        self.assertEqual(len([f for f in findings if f["check"] == 1]), 3)

    def test_a_single_quoted_reference_stays_the_literal_name(self):
        _, _, commands = self._plan(["SRV=src"], ["grep -c alpha '$SRV/a.py'"])
        self.assertTrue(commands[0].result["executed"])
        self.assertEqual(commands[0].result["returncode"], 2)

    def test_a_substituted_command_meets_the_allowlist_by_name(self):
        _, _, commands = self._plan(["PY=python"], ["$PY -m pytest src"])
        self.assertFalse(commands[0].result["executed"])
        self.assertIn("'python' is not on the read-only allowlist", commands[0].result["reason"])

    def test_every_refusal_names_its_reason(self):
        cases = [
            (["B=$(git rev-parse HEAD)"], "grep -c $B src/a.py", "command substitution"),
            (["C=one", "C=two"], "grep -c $C src/a.py", "two different values"),
            (["D=*.py"], "grep -c alpha $D", "metacharacter"),
        ]
        for declarations, gate, expected in cases:
            with self.subTest(gate=gate):
                _, _, commands = self._plan(declarations, [gate])
                self.assertFalse(commands[0].result["executed"])
                self.assertEqual(commands[0].result["disposition"], "UNCERTAIN")
                self.assertIn(expected, commands[0].result["reason"])

    def test_the_environment_is_never_read(self):
        with patch.dict(os.environ, {"SRV": "src"}):
            _, _, commands = self._plan(["OTHER=x"], ["grep -c alpha $SRV/a.py"])
        self.assertFalse(commands[0].result["executed"])
        self.assertIn("($)", commands[0].result["reason"])

    def test_a_native_call_expands_nothing(self):
        _, _, commands = self._plan(["SRV=src"], ["Grep pattern='$SRV' path='src'"])
        self.assertEqual(commands[0].resolved, "")

    def test_a_variable_cannot_name_a_native_tool(self):
        _, _, commands = self._plan(["T=Grep"], ["$T pattern=alpha path=src"])
        self.assertFalse(commands[0].result["executed"])
        self.assertIn("native tool", commands[0].result["reason"])

    def test_the_plugin_root_token_resolves_inside_a_value(self):
        _, _, commands = self._plan(
            ['R="{plugin_root}/scripts"'], ['grep -c "def declared_variables" "$R/lint_gate_variables.py"']
        )
        self.assertTrue(commands[0].result["executed"], commands[0].result.get("reason"))
        self.assertEqual(commands[0].result["stdout"].strip(), "1")

    def test_a_static_check_reads_the_substituted_target(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "src").mkdir()
        (root / "src" / "a.py").write_bytes(b"alpha\r\n")
        (root / "TASK-01-Variables.md").write_text(
            "# Task: Variables\n\n## Verification Commands\n\n**After:**\n"
            + _fence("SRV=src", "grep -cU 'alpha$' $SRV/a.py   # expect 1"),
            encoding="utf-8",
        )
        findings, _ = _lint(root, True)
        severities = [f["severity"] for f in findings if f["check"] == 9]
        self.assertEqual(severities, ["ERROR"], findings)

    def test_a_brace_group_in_a_pattern_is_not_a_template_slot(self):
        gates = [
            "Glob pattern='**/*.{py,md}' path='src'",
            "Grep pattern=alpha path=src glob=*.{py,md} output_mode=count",
            "grep -c -E 'al{1,3}pha' src/a.py",
        ]
        _, context, commands = self._plan(["SRV=src"], gates)
        self.assertEqual([c.is_placeholder for c in commands], [False] * 3)
        self.assertEqual(coverage_line(context), "Coverage: checked 3 of 3 gates; 0 refused.")

    def test_a_template_slot_is_still_a_placeholder_and_a_shell_brace_list_is_refused(self):
        _, _, commands = self._plan(["SRV=src"], ["grep -c alpha {Abbrev}/a.py", "grep -c alpha src/{a,b}.py"])
        self.assertEqual([c.is_placeholder for c in commands], [True, False])
        self.assertFalse(commands[1].result["executed"])

    def test_check_50_still_warns_on_the_verbatim_text(self):
        findings, _, _ = self._plan(["SRV=src"], ["git diff --name-only 1bc4e0a -- $SRV | wc -l"])
        messages = [f["message"] for f in findings if f["check"] == 50]
        self.assertTrue(any("$SRV" in message for message in messages), messages)

    def test_a_constructed_command_with_no_substitution_runs_verbatim(self):
        _, context, commands = self._plan(["SRV=src"], ["grep -c alpha src/a.py"])
        self.assertEqual(commands[0].resolved, "")
        self.assertTrue(execute_command(commands[0], plan_root=context.plan_root)["executed"])


if __name__ == "__main__":
    unittest.main()
