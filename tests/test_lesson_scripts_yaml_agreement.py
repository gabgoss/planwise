#!/usr/bin/env python3
"""`lesson_scripts.py` reads and edits a lesson's frontmatter without a YAML package. These tests
hold it to PyYAML: for each text below, either both give the same status, id and `scripts:`
entries, or `parse_lesson` names a problem. They never give two different answers.

The same holds for an edit: PyYAML reads the expected list in the planned text, and every other
field as before.

Run from the project root:
    python -B -m pytest -q -c cloned-repos/planwise/pytest.ini cloned-repos/planwise/tests/test_lesson_scripts_yaml_agreement.py
"""

import re
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.dont_write_bytecode = True
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import capture_record
import lesson_scripts
from test_lesson_scripts import _Tree

A, B = "Scripts/LL-001/a.py", "Scripts/LL-001/b.py"
HEAD = "id: LL-001\ntitle: Sample\nstatus: rule\n"

# Texts that both read in the same way. The key names the case, the value is the frontmatter.
AGREE = {
    f"list: {name}": HEAD + value for name, value in {
        "none": "",
        "empty": "scripts:\n",
        "empty with a comment": "scripts:  # none yet\n  # none here\n",
        "null": "scripts: null  # none\n",
        "tilde": "scripts: ~\n",
        "inline empty": "scripts: []\n",
        "inline plain": f"scripts: [{A}, {B}]\n",
        "inline without a space": f"scripts: [{A},{B}]\n",
        "inline two apostrophes": "scripts: [Scripts/LL-002/it's.py, Scripts/LL-001/bob's.py]\n",
        "inline inner double quotes": 'scripts: [S/a"b.py, S/c"d.py]\n',
        "inline quoted": f"scripts: ['{A}', \"{B}\"]\n",
        "inline doubled apostrophe": "scripts: ['S/it''s.py', S/b's.py]\n",
        "inline escapes": 'scripts: ["S/a\\"b, c.py", "S\\\\d.py"]\n',
        "inline quoted comma": f"scripts: ['S/a, b.py', \"S/c, d.py\", {A}]\n",
        "inline quoted hash": "scripts: ['S/a #1.py', \"S/b #2.py\"]  # note, it's\n",
        "inline hash without a space": "scripts: [S/a#1.py, S/b.py]\n",
        "inline quoted colon": "scripts: ['S/a: b.py']\n",
        "inline colon without a space": "scripts: [S/a:b.py]\n",
        "inline quoted brackets": "scripts: ['S/[a].py', \"S/{b}.py\"]\n",
        "inline trailing comma": f"scripts: [{A}, ]\n",
        "inline over lines": f"scripts: [{A},  # it's one, [first]\n  # {B}, it's\n  {B}\n  ]  # end\n",
        "inline quoted hash on a later line": f"scripts: [{A},\n  'S/a #1.py', 'S/b #2.py']\n",
        "block plain": f"scripts:\n  - {A}\n  - {B}\n",
        "block unindented": f"scripts:  # kept\n- {A}\n# between\n- {B}\n",
        "block apostrophes": "scripts:\n  - S/it's.py\n  - S/bob's.py\n",
        "block quoted": f"scripts:\n  - '{A}'\n  - \"{B}\"  # note\n",
        "block escapes": 'scripts:\n  - "S\\\\a \\"b\\".py"\n  - \'S/it\'\'s.py\'\n',
        "block comma": "scripts:\n  - S/a, b.py\n",
        "block hash": "scripts:\n  - S/a#1.py # note\n  - 'S/b #2.py'\n",
        "block quoted colon": "scripts:\n  - 'S/a: b.py'\n  - S/a:b.py\n",
        "block brackets": "scripts:\n  - S/[a].py\n  - S/{b}.py\n",
        "block quoted typed words": "scripts:\n  - 'null'\n  - \"12\"\n",
        "block no-break space": "scripts:\n  - S/a\u00a0\n  - \u00a0b\n",
        "block comments at every place": (
            f"# above\nscripts:  # key\n  # first\n  - {A}  # one\n# column 0\n      # deep\n  - {B}\n  # last\n"
        ),
        "comment that looks like a list": f"# scripts: [{A}\nscripts:\n  - {B}\n",
    }.items()
} | {
    f"around: {name}": value for name, value in {
        "literal scalar above, comments in the list": (
            HEAD + f"enforced-by: |\n  hook: fires\n  # text\nscripts:\n  # a comment\n  - {A}\n  # last\n"
        ),
        "folded scalar above an inline list over lines": (
            HEAD + f"enforced-by: >-\n  one\n  two\nscripts: [{A},  # one\n  # two\n  {B}]\n  # three\n"
        ),
        "literal scalar above the template comment": (
            HEAD + "enforced-by: |\n  text\n# scripts:   # written by the script\n  # indented\n# rule-as:\n"
        ),
        "literal scalar below": f"id: LL-001\nscripts:\n  - {A}\nstatus: rule\nnote: |+\n  scripts:\n  - {B}\n  status: open\n",
        "scalar with a quote that never closes": HEAD + f"note: >\n  it's \"open\n  'more\nscripts: [{A}]\n",
        "quoted title": f"id: LL-001\ntitle: \"A (#1): it's \\\"so\\\"\"  # t\nstatus: rule\nscripts: [{A}]\n",
        "title with an apostrophe": f"id: LL-001\ntitle: It's a plugin's \"title\"\nstatus: rule\nscripts: [{A}]\n",
        "wrapped plain title": f"id: LL-001\ntitle: one\n  it's 'two\nstatus: rule\nscripts: [{A}]\n",
        "wrapped quoted title": f"id: LL-001\ntitle: \"one\n  two: three # four\"\nstatus: rule\nscripts: [{A}]\n",
        "wrapped inline list": f"id: LL-001\ntechnology: [a, 'b, c',  # it's\n  \"d]\"]\nstatus: rule\nscripts: [{A}]\n",
        "inline map": f"id: LL-001\nmeta: {{a: 'x}}', \"b\":\"y]\", c: it's}}\nstatus: rule\nscripts: [{A}]\n",
        "nested block values": (
            f"id: LL-001\nmeta:\n  a: 'x'\n  b: [1, 2]\n  c:\n    - it's\n    - \"q\": 'r'\nstatus: rule\nscripts: [{A}]\n"
        ),
        "anchor, alias and tag of another field": f"{HEAD}a: &x one\nb: *x\nc: !!str 12\nscripts: [{A}]\n",
        "duplicate key of another field": f"{HEAD}a: one\na: two\nscripts: [{A}]\n",
        "quoted status and id": f"id: 'LL-001'\nstatus: \"rule\"  # landed\nscripts: [{A}]\n",
        "status and id on the next line": f"id:\n  LL-001\nstatus:  # c\n  # d\n  rule\nscripts: [{A}]\n",
        "id as a number": f"id: 001\nstatus: rule\nscripts: [{A}]\n",
        "no id": f"status: rule\nscripts: [{A}]\n",
    }.items()
}

# Texts that the reader refuses: YAML reads something else, or stops with an error.
REFUSED = {
    f"list: {name}": HEAD + value for name, value in {
        "scalar": f"scripts: {A}\n",
        "quoted scalar": "scripts: ''\n",
        "a word that only looks like null": "scripts: nUll\n",
        "map": f"scripts:\n  a: {A}\n",
        "inline map": f"scripts: {{a: {A}}}\n",
        "literal scalar": f"scripts: |\n  - {A}\n",
        "folded scalar": f"scripts: >\n  - {A}\n",
        "anchor": f"scripts: &x [{A}]\n",
        "alias": "a: &x [b]\nscripts: *x\n",
        "tag": f"scripts: !!seq [{A}]\n",
        "tag above a block list": f"scripts: !!seq\n  - {A}\n",
        "inline without an end": f"scripts: [{A}\n",
        "inline text behind it": f"scripts: [{A}] b\n",
        "inline a line behind it": f"scripts: [{A}]\n  - {B}\n",
        "inline empty item": f"scripts: [{A}, , {B}]\n",
        "inline comma first": f"scripts: [, {A}]\n",
        "inline nested list": f"scripts: [[{A}], {B}]\n",
        "inline nested map": f"scripts: [{{a: {A}}}]\n",
        "inline pair": f"scripts: [a: {A}]\n",
        "inline quoted pair": f"scripts: ['a':{A}]\n",
        "inline item over lines": "scripts: [S/a\n  b.py]\n",
        "inline quoted item over lines": "scripts: ['S/a\n  b.py']\n",
        "inline quote that never closes": f"scripts: ['{A}, {B}]\n",
        "inline text behind a quote": f"scripts: ['{A}' b, {B}]\n",
        "inline hash in an item": f"scripts: [S/a #1.py, {A}]\n",
        "inline hash behind a comma": f"scripts: [{A},#b\n  {B}]\n",
        "inline without a space behind the key": f"scripts:[{A}]\n",
        "inline tab": f"scripts: [{A},\t{B}]\n",
        "block nested list": f"scripts:\n  - - {A}\n",
        "block inline item": f"scripts:\n  - [{A}]\n",
        "block pair": f"scripts:\n  - a: {A}\n",
        "block colon at the end": "scripts:\n  - S/a:\n",
        "block quoted pair": f"scripts:\n  - 'a': {A}\n",
        "block empty item": f"scripts:\n  -\n  - {A}\n",
        "block item that is a comment": f"scripts:\n  - # none\n  - {A}\n",
        "block item over lines": "scripts:\n  - S/a\n    b.py\n",
        "block literal item": f"scripts:\n  - |\n    {A}\n",
        "block text behind a quote": f"scripts:\n  - '{A}' b\n",
        "block quote that never closes": f"scripts:\n  - '{A}\n  - {B}\n",
        "block two indentations": f"scripts:\n  - {A}\n    - {B}\n",
        "block no space": f"scripts:\n  -{A}\n",
        "block tab indentation": f"scripts:\n\t- {A}\n",
        "block tab behind the dash": f"scripts:\n  -\t{A}\n",
        "block tab before the comment": f"scripts:\n  - {A}\t# note\n",
        "block and a value": f"scripts: null\n  - {A}\n",
        "hexadecimal escape": 'scripts:\n  - "Scripts\\x2fLL-001/a.py"\n',
        "slash escape": 'scripts: ["Scripts\\/LL-001/a.py"]\n',
        "control escape": 'scripts: ["S/a\\tb.py"]\n',
        **{f"item {item!r}": f"scripts:\n  - {item}\n" for item in (
            "null", "~", "12", "1.5", "0x1F", "1:30", ".5", "-.inf", "2026-01-01", "2026-01-01 10:00:00", "true", "No",
            "=", "<<", "&x a", "*x", "!!str a", "!t a", "@a", "`a`", "%a", "? a", ", a", "] a", "> a")},
        **{f"inline item {item!r}": f"scripts: [{item}]\n" for item in ("null", "12", "2026-01-01", "off", "&x a", "!!str a")},
        "twice": f"scripts: [{A}]\nscripts: [{B}]\n",
        "quoted key": f"\"scripts\": [{A}]\n",
        "space before the colon": f"scripts : [{A}]\n",
        "merge key": f"<<: {{scripts: [{A}]}}\n",
        "explicit key": f"? scripts\n: [{A}]\n",
    }.items()
} | {
    f"around: {name}": value for name, value in {
        "status inside a quoted title": "id: LL-001\ntitle: \"one\nstatus: rule\n  two\"\n",
        "status inside a single-quoted title": "id: LL-001\nstatus: open\ntitle: 'one\nstatus: rule\n  two'\n",
        "status inside an inline list": "id: LL-001\ntags: [a,\nstatus: rule\n  ]\n",
        "status inside an inline map": "id: LL-001\nmeta: {a: b,\nstatus: rule,\n  c: d}\n",
        "status inside a tagged string": "id: LL-001\ntitle: !!str \"one\nstatus: rule\n  two\"\n",
        "status inside a quoted title on the next line": "id: LL-001\ntitle:\n  \"one\nstatus: rule\n  two\"\n",
        "status inside a nested string": "id: LL-001\nmeta:\n  - a: 'one\nstatus: rule\n  two'\n",
        "list inside a quoted title": f"{HEAD}note: 'a\nscripts:\n  - {A}\n  b'\n",
        "status twice": f"{HEAD}status: open\n",
        "status with a quoted twin": f"{HEAD}\"status\": open\n",
        "status over lines": "id: LL-001\nstatus: rule\n  more\n",
        "status with an anchor": "id: LL-001\nstatus: &x rule\n",
        "status is an alias": "id: LL-001\na: &x rule\nstatus: *x\n",
        "status with a tag": "id: LL-001\nstatus: !!str rule\n",
        "status is a list": "id: LL-001\nstatus: [rule]\n",
        "status is a literal scalar": "id: LL-001\nstatus: |\n  rule\n",
        "status without a space": "id: LL-001\nstatus:rule\n",
        "status with a space before the colon": "id: LL-001\nstatus : rule\n",
        "status from a merge key": "id: LL-001\n<<: {status: rule}\n",
        "status with an escape": "id: LL-001\nstatus: \"ru\\x6ce\"\n",
        "status is null": "id: LL-001\nstatus: null\n",
        "status is a boolean": "id: LL-001\nstatus: on\n",
        "status is a date": "id: LL-001\nstatus: 2026-01-01\n",
        "id over lines": "id: LL-001\n  b\nstatus: rule\n",
        "second id": "id: LL-001\nid: LL-002\nstatus: rule\n",
        "document end": f"{HEAD}...\n",
        "document start with a value": f"{HEAD}--- a\n",
        "blank line": f"{HEAD}\nscripts: [{A}]\n",
        "tab line": f"{HEAD}\ta: b\n",
        "list behind a value": f"{HEAD}a: b\n- c\n",
        "lone carriage return": "id: LL-001\ntitle: a\rstatus: open\nstatus: rule\n",
        "next-line character": "id: LL-001\ntitle: a\u0085status: open\nstatus: rule\n",
        "line separator": "id: LL-001\ntitle: a\u2028status: open\nstatus: rule\n",
        "null character": "id: LL-001\ntitle: a\0b\nstatus: rule\n",
    }.items()
}

# One field that YAML stops at. YAML has no answer for the text, and real lessons hold such a
# title. The lines of the other fields are certain, so the lesson stays readable.
ONLY_THIS_FIELD_IS_WRONG = {
    "colon in a plain title": "title: Hooks: it's a trap\n",
    "text behind a bracket": "title: [WIP] A title\n",
    "text behind a quote": "title: \"One\" and 'two'\n",
    "code span": "title: `run` fails\n",
    "percent sign": "title: %TEMP% is empty\n",
    "bold text": "title: **never** do it\n",
}


def lesson(frontmatter, newline="\n"):
    return f"---\n{frontmatter}---\n\n# Sample\n\nstatus: open\n".replace("\n", newline)


def by_yaml(text):
    """The fields that PyYAML reads, or None when it stops with an error. The id comes as written,
    because YAML reads `010` as the number 8 and every lesson reader takes its digits."""
    front = re.match(r"---\r?\n(.*?)^---\r?$", text, re.DOTALL | re.MULTILINE)[1]
    try:
        fields, written = yaml.safe_load(front), yaml.load(front, yaml.BaseLoader)
    except (yaml.YAMLError, ValueError):
        return None
    if isinstance(fields, dict) and "id" in fields:
        fields["id"] = written["id"]
    return fields


def others(fields):
    return {key: value for key, value in fields.items() if key != "scripts"}


class _Agreement(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="lesson_yaml_test_")
        self.addCleanup(holder.cleanup)
        self.path = Path(holder.name) / "LL-001-Sample.md"
        self.path.write_bytes(b"")  # an edit is planned only for a file that can be written

    def each(self, table):
        for name, frontmatter in table.items():
            for newline in ("\n", "\r\n"):
                text = lesson(frontmatter, newline)
                yield f"{name}, {newline!r}", text, lesson_scripts.parse_lesson(self.path, text)

    def assert_same(self, read, fields):
        self.assertIsNone(read.problem)
        self.assertEqual(read.status, fields["status"])
        self.assertEqual(list(read.entries), fields.get("scripts") or [])
        self.assertIn(re.sub(r"^LL-", "", fields.get("id", "001")).lstrip("0"), ("1",))


class ReaderTests(_Agreement):
    def test_both_give_the_same_answer(self):
        for case, text, read in self.each(AGREE):
            with self.subTest(case=case):
                fields = by_yaml(text)
                self.assertIsNotNone(fields, "the case is wrong: YAML does not read it")
                self.assert_same(read, fields)

    def test_the_reader_refuses_what_yaml_reads_in_another_way(self):
        for case, _text, read in self.each(REFUSED):
            with self.subTest(case=case):
                self.assertIsNotNone(read.problem, f"read as {read.status!r}, {read.entries}")
                self.assertIsNone(read.status)

    def test_a_field_that_yaml_stops_at_does_not_hide_the_others(self):
        rest = f"id: LL-001\nstatus: rule\nscripts: [{A}]\n"
        for case, text, read in self.each({name: field + rest for name, field in ONLY_THIS_FIELD_IS_WRONG.items()}):
            with self.subTest(case=case):
                self.assertIsNone(by_yaml(text), "the case is wrong: YAML reads it")
                self.assert_same(read, by_yaml(lesson(rest)))

    def test_the_shipped_lesson_template_reads(self):
        template = (PLUGIN / "templates" / "lesson.md").read_text(encoding="utf-8")
        front = re.search(r"^---\n(id: .*?)^---$", template.replace("\r\n", "\n"), re.DOTALL | re.MULTILINE)[1]
        text = lesson(front.replace("{NNN}", "001"))
        self.assert_same(lesson_scripts.parse_lesson(self.path, text), by_yaml(text))


class EditTests(_Agreement):
    def test_an_edit_changes_the_list_and_no_other_field(self):
        new = ["Scripts/LL-001/new.py", "Scripts/LL-001/run #1: it's.py", "Scripts/LL-001/[x], {y}.py"]
        for case, text, read in self.each(AGREE):
            with self.subTest(case=case):
                entries = list(read.entries)
                edits = [(new, []), ([], entries), ([], entries[:1]), ([], entries[1:]), (new[:1], entries)]
                for add, remove in edits:
                    plan = lesson_scripts.plan_list_edit(read, add=add, remove=remove)
                    after = by_yaml(plan.text)
                    self.assertIsNotNone(after, plan.text)
                    self.assertEqual(after.get("scripts") or [], [e for e in entries if e not in remove] + add, plan.text)
                    self.assertEqual(others(after), others(by_yaml(text)), plan.text)

    def test_yaml_reads_each_entry_of_the_capture_record(self):
        """The last name makes the whole entry look like a number to a YAML reader."""
        names = ("a.py", "run #1.py", "it's.py", "[x], {y}.py", "a:b.py", " two  spaces.py", "0")
        records = [capture_record.Record(f"{number:016d}", "1" * 16, name) for number, name in enumerate(names)]
        for case, text, read in self.each(AGREE):
            with self.subTest(case=case):
                once = lesson_scripts.plan_list_edit(read, add=[A], record=records[:3]).text
                again = lesson_scripts.parse_lesson(self.path, once)
                plan = lesson_scripts.plan_list_edit(again, add=[B], record=records)
                after = by_yaml(plan.text)
                self.assertIsNotNone(after, plan.text)
                self.assertEqual(after.pop("captured-scripts"), [" ".join(record) for record in records], plan.text)
                self.assertEqual(others(after), others(by_yaml(text)), plan.text)
                self.assertEqual(capture_record.read(plan.text), (records, []))

    def test_an_attach_and_a_detach_give_the_first_bytes_back(self):
        for case, text, read in self.each({name: front for name, front in AGREE.items() if "\nscripts:" not in f"\n{front}"}):
            with self.subTest(case=case):
                added = lesson_scripts.plan_list_edit(read, add=[A])
                again = lesson_scripts.parse_lesson(self.path, added.text)
                self.assertEqual(lesson_scripts.plan_list_edit(again, remove=[A]).text, text)

    def test_the_read_back_sees_a_change_of_another_field(self):
        """The check behind the edit, without the code that avoids the change."""
        text = lesson(HEAD + "enforced-by: |\n  text\n")
        moved = text.replace("  text\n", "  text\n  # a comment\n")
        fence = text[: text.rindex("---\n\n")].count("\n")
        self.assertNotEqual(lesson_scripts._other_fields(text, fence), lesson_scripts._other_fields(moved, fence + 1))


class OnDiskTests(_Tree):
    """The same defects through the command line, with the files that they lose or change."""

    def other(self, scripts, prefix=b"", status="open"):
        return self.lesson("LL-002", data=prefix + f"---\nid: LL-002\nstatus: {status}\n{scripts}---\n".encode())

    def test_a_file_in_an_inline_list_with_apostrophes_is_kept(self):
        self.fill(files={"bob's.py": b"bob\n"})
        self.lesson(status="applied", scripts=["Scripts/LL-001/bob's.py"])
        self.other("scripts: [Scripts/LL-002/it's.py, Scripts/LL-001/bob's.py]\n")
        before = self.snapshot()
        self.assert_refused(self.detach(), before)
        self.assert_refused(self.detach("--discard"), before)

    def test_an_attach_keeps_the_entries_of_an_inline_list_with_apostrophes(self):
        path = self.other("scripts: [Scripts/LL-002/it's.py, Scripts/LL-002/bob's.py]\n")
        result = self.attach(self.source("c.py"), lesson="LL-002")
        self.assertEqual(result.returncode, 0, self.context(result))
        self.assertEqual(by_yaml(path.read_text(encoding="utf-8") + "\n")["scripts"],
                         [f"Scripts/LL-002/{name}" for name in ("it's.py", "bob's.py", "c.py")])

    def test_a_comment_of_a_removed_list_does_not_become_text(self):
        self.fill(files={"a.py": b"1\n"})
        path = self.lesson(data=lesson(
            f"id: LL-001\nstatus: applied\nenforced-by: |\n  hook: fires\nscripts:\n  # helper\n  - {A}\n  # end\n").encode())
        self.assert_detached(self.detach(), ("a.py",))
        text = path.read_text(encoding="utf-8")
        self.assertEqual(by_yaml(text)["enforced-by"], "hook: fires\n")
        self.assertIn("  hook: fires\n# helper\n# end\n---\n", text)

    def test_an_unreadable_lesson_that_spells_the_folder_in_another_way_refuses(self):
        self.fill(files={"a.py": b"1\n"})
        self.lesson(status="applied", scripts=[A])
        mark = b"\xef\xbb\xbf"
        for entry in ("Scripts\\LL-001\\a.py", "Scripts\\\\LL-001\\\\a.py", "scripts//ll-001/a.py", "Scripts/./LL-001/a.py",
                      "./Scripts/.//LL-001/a.py", "Scripts/LL-1/a.py", "SCRIPTS/LL-0001/a.py", "Scripts/LL-002/../LL-001/a.py",
                      "Scripts/LL-001", '"Scripts\\x2fLL-001\\u002fa.py"', '"Scripts/\\\n    LL-001/a.py"'):
            for encoding in ("utf-8", "utf-16", "utf-32"):
                with self.subTest(entry=entry, encoding=encoding):
                    path = self.other("", prefix=mark)
                    text = f"---\nid: LL-002\nstatus: open\nscripts:\n  - {entry}\n---\n"
                    path.write_bytes(mark + text.encode() if encoding == "utf-8" else text.encode(encoding))
                    before = self.snapshot()
                    self.assert_refused(self.detach(), before)
        with self.subTest(case="an escape in a lesson with nothing else wrong"):
            self.other('scripts: ["Scripts\\x2fLL-001/a.py"]\n')
            before = self.snapshot()
            self.assert_refused(self.detach(), before)

    def test_an_unreadable_lesson_that_names_only_other_folders_refuses_too(self):
        listed = "".join(f"  - {entry}\n" for entry in (
            "Scripts/LL-002/LL-001.py", "Scripts/LL-0010/a.py", "Scripts/LL-001-old/a.py", "Scripts\\LL-011\\a.py", "LL-001/a.py"))
        self.fill()
        self.lesson(status="rule", scripts=[f"Scripts/LL-001/{name}" for name in ("first.py", "second.sh")])
        self.other(f"scripts:\n{listed}", prefix=b"\xef\xbb\xbf")
        before = self.snapshot()
        self.assert_refused(self.detach(), before)


if __name__ == "__main__":
    unittest.main()
