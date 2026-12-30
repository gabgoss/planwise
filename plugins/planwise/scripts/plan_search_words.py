#!/usr/bin/env python3
"""Read which text a check searches, in which files, and whether the check wants it there.

`_searches(check, up, folder)` gives one `Search` for each pattern of a search command and for each `has` or `not` text of `expect`. The rules of
`plan_producer_rules.py`, `plan_lint_rules.py` and `plan_ledgers.py` read them:

* `form` is the pattern as Python reads it, by `_python_re`, which knows the signs of `grep`, of `grep -E` and of `rg`. `_texts` gives what it reads at
  once: a line, or the whole text for a search over several lines. A citation whose value only the run knows, such as `{fact:rows}`, stands for its own signs.
* `wanted` is `present`, `absent`, or `open` when another command reads the count or turns the result into the exit code, or when `expect` allows both.
  `_ends_well` walks through the commands once with a hit and once without one. Nobody knows the exit code of a program, so a test of it lets the
  commands go on to the search. An upper limit such as `<= 3` allows both when no other entry demands a hit.
* `proof` says that the search alone gives the result and how it reads its files, by `_proof`.

`_groups(searches)` puts the alternatives of one command together, because one of them is enough.

`_listing(part)` reads the filters of a command that lists files, such as `find`, `rg --files`, `fd`, `git ls-files` and `ls`. `_listed_keys` gives the
patterns of the files in its list, and `_excluded` and `_ignored` those that a pathspec or a glob leaves out.

What it cannot see: the pattern of a search behind `xargs` or `find -exec`, a pattern of `grep -v`, a pattern without a letter or a digit,
and what an exit code means that a command other than `test` or `exit` computes. Such a search is `open`.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import re
from collections import namedtuple
from itertools import pairwise

from plan_fields import _plain, _spread
from plan_output_rules import _name_of, _operands

# Programs whose output is text of their input.
PASS_ON = {"grep", "egrep", "fgrep", "zgrep", "rg", "awk", "gawk", "sed", "cat", "head", "tail", "sort", "uniq", "tr", "cut", "wc", "tee", "nl"}
# Programs that hand on a count from the pipe, and every other one reads it.
HANDS_ON = {"cat", "tee", "head", "tail", "tr", "sort"}
# An entry of `expect` about the output, and one that only a hit meets.
OUTPUT_RE = re.compile(r"[<>=!]|(?:has|not) |empty|same as")
HIT_RE = re.compile(r"(?:>=|={1,2})\s*[1-9]\d*|>\s*\d+|!=\s*0")
COMPARES = {"-eq": "==", "=": "==", "==": "==", "-ne": "!=", "!=": "!=", "-gt": ">", "-lt": "<", "-ge": ">=", "-le": "<="}
CLASSES = {"space": r"\s", "digit": "0-9", "alpha": "A-Za-z", "alnum": "A-Za-z0-9", "upper": "A-Z", "lower": "a-z", "blank": r" \t", "punct": r"!-/:-@\[-`{-~", "xdigit": "0-9A-Fa-f"}
# A citation that `_plain` leaves in a text, because its value is not known yet.
CITED_RE = re.compile(r"(?<!\{)\{(?:fact|claim|census):[^{}]+\}(?!\})")
# One searched text: what a message shows; the compiled pattern, or None when nobody can take it apart; its literal words, a tuple of pieces for
# each alternative; the files that the search reads, or None for the output of programs; those programs; and `present`, `absent` or `open`.
# `mates` is a number that the alternatives of one command share, or None: one of them is enough. `proof` is that of `_proof`.
Search = namedtuple("Search", "shown form pieces files tools wanted mates proof", defaults=(None, None))
OTHER = "\0"  # an exit code that only a run of another command than the search can tell
# The options that leave each line of a file in the search, by the name of `SEARCHES`.
WHOLE_RE = {kind: re.compile(rf"-(?:[ceEFGPnhHowxilasbNSIqy{more}]|m[1-9]\d*|[ABCj]\d+)|--(?:colou?r(?:=.*)?|line-buffered|(?:no-)?heading|trim|stats)", re.DOTALL)
            for kind, more in (("grep", "rR"), ("rg", ".uL"))}

# A pathspec of git with a sign in front: what remains behind the sign, or an excluded path, which names no file to look at.
MAGIC_RE = re.compile(r":(?:\((?P<words>[^()]*)\)|(?P<signs>[/!^]+):?)")
# `rg --files` and `fd` with their options that take a value, and the options of `fd` that open each file or ask for its state.
FD_VALUES = {"-e", "--extension", "-t", "--type", "-d", "--max-depth", "--min-depth", "-E", "--exclude", "-c", "--color", "-j", "--threads", "-S", "--size", "--changed-within", "--changed-before", "-o", "--owner"}
RG_VALUES = {"-g", "--glob", "--iglob", "-t", "--type", "-T", "--type-not", "-d", "--max-depth", "--sort", "--sortr", "-j", "--threads"}
# The options of the listers that leave no file out of the list by its name, those of `find` with a value apart, and the words of `find` that run a program.
HARMLESS = {"rg": re.compile(r"-[uL.0]+|--(?:files|hidden|no-ignore[\w-]*|unrestricted|follow|null|sort|sortr|threads)|-j"),
            "fd": re.compile(r"-[HIuasiLg0cjxXS]+|--(?:hidden|no-ignore[\w-]*|unrestricted|absolute-path|case-sensitive|ignore-case|follow|glob|print0|color|threads|size|changed-within|changed-before|exec|exec-batch)"),
            "git": re.compile(r"-[zcostv]+|--(?:cached|others|stage|exclude-standard|full-name|recurse-submodules|deduplicate)"),
            "find": re.compile(r"-(?:empty|print0?|a|and|xdev|mount|follow|depth)|[()]")}
FIND_ASKS = {"-size", "-newer", "-mtime", "-mmin", "-printf"}
FIND_RUNS = {"-exec", "-execdir", "-ok", "-okdir"}
# The options that leave files out of the list of `ls`, of `tree` and of `Get-ChildItem`, which alone knows no case, and the one of `ls` that lists only what it names.
NARROWS = {"ls": re.compile(r"--(?:ignore|hide)(?:=.*)?|-[A-Za-z0-9]*I.*"), "tree": re.compile(r"-[A-Za-z]*[PILd][A-Za-z]*|--(?:gitignore|filelimit)(?:=.*)?"),
           "powershell": re.compile(r"-(?:include|exclude|depth|directory|ad|hidden|readonly|system|attributes)(?::.*)?", re.IGNORECASE)}
NAMED_ONLY_RE = re.compile(r"-[A-Za-z0-9]*d[A-Za-z0-9]*|--directory")


def _patterns(words, kind):
    """(the patterns, the letters of the options, True when a file holds more patterns) of a search."""
    import scaffold_plan as sp
    letters, valued, others, plain = sp.SEARCHES[kind]
    given, operands, flags, rest = [], [], set(), iter(words)
    for word in rest:
        name, equals, value = word[2:].partition("=")
        if word == "--":
            operands += rest
        elif not re.match(r"-.", word):
            operands.append(word)
        elif word.startswith("--"):
            letter = valued.get(name) or plain.get(name)
            value = (value if equals else next(rest, "")) if name in valued or name in others else ""
            flags |= {letter} if letter else set()
            given += [value] if letter == "e" else []
        else:
            for k, letter in enumerate(word[1:], 2):
                flags.add(letter)
                if letter in letters:
                    value = word[k:] or next(rest, "")
                    given += [value] if letter == "e" else []
                    break
    return (given if {"e", "f"} & flags else operands[:1]), flags, "f" in flags


def _python_re(text, flags, kind):
    """A pattern of `grep` or `rg` as Python reads it."""
    if "F" in flags:
        return re.escape(text)
    rust = kind == "rg" or "P" in flags
    basic, out, k = not rust and "E" not in flags, [], 0
    while k < len(text):
        if cited := CITED_RE.match(text, k):
            # Its value starts and ends a word, and its braces do not.
            out[-1:] = [r"(?<!\w)"] if out[-1:] == [r"\b"] else out[-1:]
            k = cited.end()
            edge = re.compile(r"\\[b>]").match(text, k)
            out += [re.escape(cited[0]), *([r"(?!\w)"] if edge else [])]
            k = edge.end() if edge else k
            continue
        c, behind = text[k], text[k + 1:k + 2]
        # In a basic pattern `^` is an anchor only at such a start, and a sign of repetition stands for itself there or behind the anchor.
        start = basic and (not out or out[-1] in ("(", "|"))
        leading = start or (basic and out[-1] == "^")
        if c == "[" and (m := re.compile(r"\[(\^?)(\]?(?:\[:\w+:\]|[^\]])*)\]").match(text, k)):
            inner = m[2] if rust else m[2].replace("\\", "\\\\")
            inner = re.sub(r"\[:(\w+):\]", lambda name: CLASSES.get(name[1], ""), inner)
            out.append(f"[{m[1]}{inner}]")
            k = m.end()
            continue
        if c == "\\" and behind:
            out.append(behind if basic and behind in "(){}|+?" and not (leading and behind in "{+?") else r"\b" if behind in "<>" else c + behind)
            k += 2
            continue
        out.append("\\" + c if (basic and (c in "(){}|+?" or (c == "^" and not start))) or (c == "*" and (leading or not k)) else c)
        k += 1
    return "".join(out)


def _pieces(form):
    """The literal words of a Python pattern: for each alternative its pieces between the signs that stand for other text."""
    text = ""
    for m in re.finditer(r"\\[wWsSdDbBnrt]|\\(.)|\[\^?\]?[^\]]*\]|(\|)|\{[\d,]*\}|([.*+?()^$])|([^\\])", form, re.DOTALL):
        text += m[1] or ("\1" if m[2] else m[4] or "\0")
    return tuple(found for part in text.split("\1") if (found := tuple(piece for piece in part.split("\0") if re.search(r"\w", piece))))


def _compiled(form, flags=()):
    try:
        return re.compile(form, (re.IGNORECASE if "i" in flags else 0) | (re.MULTILINE if "whole" in flags else 0) | (re.DOTALL if {"whole", "dot"} <= set(flags) else 0))
    except (re.error, OverflowError):
        return None


def _texts(search, text):
    """What a pattern reads at once: each line of a text, or all of it for `rg -U` and `grep -z`. The line ends of Windows are line ends too."""
    text = text.replace("\r\n", "\n")
    return [text] if search.form.flags & re.MULTILINE else text.split("\n")


def _open_text(text):
    """A text holds a variable of the shell."""
    return re.search(r"(?<!\\)\$(?:[A-Za-z_({]|\d)", text) is not None


def _named_files(part, words, folder, up):
    """The keys of the files among the words of a command."""
    import scaffold_plan as sp
    folder = sp._in_folder(folder, part.folder)
    words = [*words, *(target for sign, target in part.redirects if sign.endswith("<"))]
    return [sp._file_key(sp._in_folder(folder, str(word)), up) for word in words if word]


def _source_of(parts, folder, up):
    """(the files, the programs) that supply what the last one of these commands of a pipe prints."""
    import scaffold_plan as sp
    files, tools = [], []
    for part in parts:
        words = sp._launched(list(part.bare))
        program = os.path.basename(words[0]).lower() if words else ""
        if program in sp._SEARCHES or words[:2] == ["git", "grep"]:
            names = sp._search_words(words[1 + (program == "git"):], "rg" if program == "rg" else "grep")[1]
        elif program in PASS_ON:
            names = [word for word in words[1:] if not word.startswith("-") and (program not in ("awk", "gawk", "sed", "tr") or sp._is_path_word(word))]
            names = names[1:] if program in ("awk", "gawk", "sed") and names and re.search(r"[{}\s;]|^s/|/[a-z]*$", names[0]) else names
            names = [name for name in names if not re.fullmatch(r"[\d,+-]+", name)]
        else:
            names = []
            if program and program not in ("cd", "pushd", "popd", "set", "export", "true", ":", "xargs"):
                tools.append(part)
        files += _named_files(part, names, folder, up)
    return files, tools


def _proof(part, parts, options, kind, expect):
    """How a search reads what it names when it alone gives the result, so that a line of a file decides it: `files` for the named files only, `folders`
    for all below a folder too, and `known` for the files there that git does not ignore. None: another command, a filter, an option or a redirect
    stands between the line and the result."""
    import scaffold_plan as sp
    others = [other for other in parts if other is not part]
    if part is not parts[-1] or part.nested or part.before in sp.PIPES or list(part.front) not in ([], ["!"]) or any(other.words[:1] not in (["cd"], ["pushd"]) for other in others):
        return None
    if kind == "git" or not all(WHOLE_RE[kind].fullmatch(option) for option in options):
        return None
    shows, counts = not sp._to_file(part) and "-q" not in options, "-c" in options
    if part.front:
        sure = "exit 0" in expect
    else:
        sure = "exit 1" in expect or (shows and (any(re.fullmatch(r"<?= 0", entry) for entry in expect) if counts else "empty" in expect))
    return None if not sure else "known" if kind == "rg" else "folders" if {"-r", "-R"} & set(options) else "files"


def _lists_files(words):
    """`rg --files` names files and searches no text."""
    return words[:1] == ["rg"] and bool({"--files", "--type-list"} & set(words[:words.index("--") if "--" in words else None]))


def _counts(part):
    """A command prints a number in place of the lines that it finds or gets."""
    import scaffold_plan as sp
    words = sp._launched(list(part.bare))
    kind = "git" if words[:2] == ["git", "grep"] else "rg" if words[:1] == ["rg"] else "grep"
    return words[:1] == ["wc"] or ((kind == "git" or (words and words[0] in sp._SEARCHES)) and "c" in _patterns(words[2 if kind == "git" else 1:], kind)[1])


def _ends_well(parts, search, is_hit):
    """The commands end with the exit code 0 when this search has a hit, or none. None: a command uses the exit code in a way that nobody can follow.

    Each other command, also one behind `!`, ends as its author wants it: well, except `false`, `exit <n>` and a test of `$?` or of a variable that holds it.
    A test of the code of another command than the search passes, or fails when the search runs only then, as behind `[ $? -ne 2 ] && exit 1`.
    """
    from plan_edges import _Lost
    from plan_take_rules import SETTINGS

    class Ends(_Lost):
        code, names, stops, is_clear, runs, passes = 0, {}, False, True, False, True

        def pipe(self, nodes):
            good, is_known, has_lists = True, True, any(not hasattr(node, "bare") for node in nodes)
            for node in nodes:
                if not hasattr(node, "bare"):
                    good = self.run(node)
                    is_known = self.code != OTHER
                elif node is search:
                    self.runs = is_known = True
                    good = is_hit != ("!" in node.front)
                    break  # what a filter behind it prints says the same
                elif node.bare or not has_lists:
                    self.ran.add(id(node))
                    good = self.ends(node)
                    is_known = good is not None or str(node.bare[0] if node.bare else "") in SETTINGS - {"test", "[", "[["}
                    good = good is None or good != ("!" in node.front)
            self.code = OTHER if not is_known else 0 if good else 1
            last = nodes[-1]
            if self.stops and not good and hasattr(last, "bare") and last.after not in ("&&", "||") and "!" not in last.front:
                self.over = True
            return good

        def value(self, word):
            """The number that a word of a test stands for, `OTHER`, or None."""
            word = word.strip("\"'")
            held = {"?": self.code, **self.names}
            if OTHER in [held.get(name) for name in re.findall(r"\$?\{?(\?|\w+)", word)]:
                return OTHER
            name = re.fullmatch(r"\$\{?(\?|\w+)\}?", word)
            word = (str(self.code) if name[1] == "?" else self.names.get(name[1], "")) if name else word
            return int(word) if re.fullmatch(r"-?\d+", word) else None

        def ends(self, node):
            """The command ends well, or None when only its run can tell."""
            words = list(map(str, node.bare))
            if not words:
                for name, value in (form.groups() for word in node.words if (form := re.fullmatch(r"(\w+)=(.*)", str(word), re.DOTALL))):
                    number = self.value(value)
                    self.names = {**self.names, name: "" if number is None else str(number)}
                    self.is_clear = self.is_clear and not (number is None and "$?" in value)
                # The code of `x=$(...)` is that of the command inside.
                return None if any("$(" in str(getattr(word, "outer", word)) and "$((" not in str(getattr(word, "outer", word)) for word in node.words) else True
            if words[0] == "set" and (any(re.fullmatch(r"-\w*e\w*", word) for word in words) or "errexit" in words):
                self.stops = True
            used = [word for word in words if re.search(r"\$\{?\?|LASTEXITCODE", word) or any(re.search(rf"\$\{{?{name}\b", word) for name in self.names)]
            if words[0] in ("exit", "return"):
                self.over = True
                number = self.value(words[1]) if words[1:] else self.code
                self.is_clear = self.is_clear and not (number is None and used)
                return number in (0, OTHER)
            if used and words[0] in ("test", "[", "[["):
                if any(self.value(word) == OTHER for word in used):
                    return None if self.passes else False
                rest = [word for word in words[1:] if word not in ("]", "]]")]
                one, two = (self.value(rest[0]), self.value(rest[2])) if len(rest) == 3 and rest[1] in COMPARES else (None, None)
                if one is not None and two is not None:
                    return {"==": one == two, "!=": one != two, ">": one > two, "<": one < two, ">=": one >= two, "<=": one <= two}[COMPARES[rest[1]]]
            self.is_clear = self.is_clear and not (used and words[0] not in ("echo", "printf"))
            return False if words[0] == "false" else None

    listed = [part for part in parts if part.list is not None]
    walk = Ends(listed, lambda part, word: False)
    if not walk.runs:
        Ends.passes = False
        other = Ends(listed, lambda part, word: False)
        walk = other if other.runs else walk
    return not walk.needs if walk.is_clear else None


def _wanted(expect, letters, part, parts):
    """`present`, `absent` or `open` for the lines that a search finds."""
    behind = [other for other in parts[parts.index(part) + 1:] if (other.list, other.place) == (part.list, part.place) and not other.nested]
    pipe = [part, *behind]
    if any(_counts(one) and any(other.front[:1] == ["xargs"] or not {*map(str, other.bare[:1])} <= HANDS_ON for other in pipe[k + 1:]) for k, one in enumerate(pipe)):
        return "open"  # another command reads the count
    if any(re.fullmatch(r"<?= 0|< 1|empty|exit 1", entry) for entry in expect):
        found = "absent"
    else:
        prints = not {"c", "q"} & letters
        demands = any(HIT_RE.fullmatch(entry) or (entry == "exit 0" and not behind) or (prints and entry.startswith('has "')) for entry in expect)
        found = "present" if demands or not any(re.match(r"same as|<", entry) for entry in expect) else "open"
    codes = [entry for entry in expect if re.fullmatch(r"exit \d+", entry)]
    if len(parts) > 1 and found != "open" and ((codes and "q" in letters) or not any(map(OUTPUT_RE.match, expect))):
        is_good = codes[:1] in ([], ["exit 0"])
        hit, miss = (_ends_well(parts, part, is_hit != ("L" in letters)) for is_hit in (True, False))
        lacks = "!" in part.front or "L" in letters
        if hit is None or miss is None or (hit == is_good, miss == is_good) != ((True, False) if (found == "present") != lacks else (False, True)):
            return "open"
    return found


def _searches(check, up, folder):
    """Each text that a check searches, those of the command first and then those of `expect`."""
    import scaffold_plan as sp
    command, powershell = _spread(check["command"], up), sp._is_powershell(check, up["task"])
    parts, found = sp._scan(command, powershell).parts, []
    expect = [_plain(entry, up).strip() for entry in sp._spec_strings(check.get("expect"))]
    swapped = {"absent": "present", "present": "absent", "open": "open"}
    for k, part in enumerate(parts):
        words = sp._launched(list(part.bare))
        kind = "git" if words[:2] == ["git", "grep"] else "rg" if words[:1] == ["rg"] else "grep"
        if not words or not (kind == "git" or words[0] in sp._SEARCHES) or _lists_files(words):
            continue
        if any(_counts(other) for other in parts[:k] if (other.list, other.place) == (part.list, part.place) and other.nested == part.nested):
            continue  # it reads a number and no text of a file
        rest = words[2 if kind == "git" else 1:]
        patterns, flags, more = _patterns(rest, kind)
        flags |= {"egrep": {"E"}, "fgrep": {"F"}}.get(words[0], set())
        if "v" in flags:
            continue
        options, names = sp._search_words(rest, kind)
        files, tools, proof = _named_files(part, names, folder, up), None, _proof(part, parts, options, kind, expect)
        if not files:
            front = [other for other in parts[:k] if (other.list, other.place) == (part.list, part.place)]
            files, tools = _source_of(front, folder, up) if front else (_named_files(part, ["."], folder, up), None)
        # `-L` of `rg` follows links.
        wanted = "open" if part.nested or {"if", "elif", "while", "until"} & set(part.front) else _wanted(expect, flags - ({"L"} if kind == "rg" else set()), part, parts)
        own = swapped[wanted] if ("L" in flags and kind != "rg") != ("!" in part.front) else wanted
        flags |= {"whole"} if {"rg": "U", "grep": "z"}.get(kind) in flags else set()
        flags |= {"dot"} if kind == "rg" and [option for option in options if option.endswith("multiline-dotall")][-1:] == ["--multiline-dotall"] else set()
        texts = [*patterns, *(["the patterns of a file"] if more else [])]
        for text in texts:
            form = _python_re(str(text), flags, kind)
            pieces = _pieces(form)
            if not pieces and not _open_text(text):
                continue  # such as `^## `, which any writer of the file can give
            form = rf"(?<!\w)(?:{form})(?!\w)" if "w" in flags else rf"^(?:{form})$" if "x" in flags else form
            opened = more or _open_text(str(text)) or getattr(text, "live", False)
            found.append(Search(str(text), None if opened else _compiled(form, flags), pieces, files, tools, own, k if len(texts) > 1 and own == "present" else None, proof))
    last = [part for part in parts if not part.nested and parts and (part.list, part.place) == (parts[-1].list, parts[-1].place)] or parts
    shown = parts[-1] if parts else None  # `cat` alone shows each line of its files
    whole = shown and shown.bare[:1] == ["cat"] and not any(word.startswith("-") for word in shown.bare[1:]) and not sp._to_file(shown) and _proof(shown, parts, (), "grep", ["exit 1"])
    for entry in expect:
        if form := re.fullmatch(r'(has|not) "(.+)"', entry, re.DOTALL):
            files, tools = _source_of(parts if any(p.after in ("&&", ";") or p.before in ("&&", ";") for p in last) else last, folder, up)
            found.append(Search(form[2], None if _open_text(form[2]) else re.compile(re.escape(form[2])), ((form[2],),), files, tools, "present" if form[1] == "has" else "absent", None, whole or None))
    return found


def _groups(searches):
    """The places of the searches, those of the alternatives of one command together."""
    found = {}
    for k, search in enumerate(searches):
        found.setdefault(("one", k) if search.mates is None else search.mates, []).append(k)
    return list(found.values())


# ---- the list of files that a lister gives

def _given(words, valued):
    """(option, value or None) of each option of a command, with the value behind it, behind `=` or directly at its letter."""
    rest = iter(words)
    for word in rest:
        if word == "--":
            return
        if re.match(r"-.", word):
            name, sign, value = word.partition("=") if word.startswith("--") else (word[:2], word[2:], word[2:])
            yield (name, value if sign else str(next(rest, ""))) if name in valued else (word, None)


def _listing(part):
    """What a lister leaves in its list: (the globs, one of which each file has, [(the kind, the text)] of what it leaves out, the deepest level
    or None), or None when nobody can read one of its filters. A glob without a slash is one of the name, and another one is of the whole path."""
    words, program, names, left, deepest, joined = [str(word) for word in part.bare[1:]], _name_of(part.bare), [], [], None, 0
    if program == "find":
        cut = next((k for k, word in enumerate(words) if re.match(r"-[^HLP]|[(!]", word)), len(words))
        out, rest, starts = False, iter(words[cut:]), [word.rstrip("/") for word in words[:cut] if not word.startswith("-")] or ["."]
        for word in rest:
            if word in FIND_RUNS:
                break
            if word in ("!", "-not"):
                out = not out
                continue
            if word in ("-o", "-or"):
                joined += 1
            elif HARMLESS["find"].fullmatch(word):
                if out and word == "(":
                    return None
            else:
                value = next(rest, "")
                if word in ("-name", "-iname"):
                    left, names = ([*left, ("name", value)], names) if out else (left, [*names, value])
                elif word in ("-path", "-ipath", "-wholename"):
                    if not out and not value.startswith(("*", *starts)):
                        return None  # `find` spells each file with the folder from which it starts
                    left, names = ([*left, ("path", value)], names) if out else (left, [*names, value if "/" in value else f"*/{value}"])
                elif word == "-mindepth" and value in ("0", "1"):
                    pass  # only the folder from which it starts goes
                elif word == "-maxdepth" and value.isdigit():
                    deepest = int(value)
                elif word not in FIND_ASKS and (word, value, out) not in (("-type", "f", False), ("-type", "d", True)):
                    return None
            out = False
        if joined != max(len(names) - 1, 0) or (joined and left):
            return None
    elif program in ("rg", "fd", "fdfind"):
        kind = "rg" if program == "rg" else "fd"
        cut = next((k for k, word in enumerate(words) if word in ("-x", "-X", "--exec", "--exec-batch")), len(words))
        options = list(_given(words[:cut], RG_VALUES if kind == "rg" else FD_VALUES))
        for option, value in options:
            if kind == "rg" and option in ("-g", "--glob", "--iglob"):
                if value.startswith("!"):
                    left.append(("glob", value[1:]))
                elif left or value.endswith("/"):
                    return None  # a later glob takes a file back into the list, and one of a folder lists no file
                else:
                    names.append(value)
            elif kind == "fd" and option in ("-e", "--extension"):
                names.append(f"*.{value.lstrip('.')}")
            elif kind == "fd" and option in ("-E", "--exclude") and "/" not in value:
                left.append(("glob", value))
            elif option in ("-d", "--max-depth") and value.isdigit():
                deepest = int(value)
            elif not HARMLESS[kind].fullmatch(option) and (option, value) not in (("-t", "f"), ("--type", "f"), ("--type", "file")):
                return None
        pattern = _operands(words[:cut], FD_VALUES)[:1] if kind == "fd" else []
        if pattern and pattern[0] not in (".", ""):
            ending = re.fullmatch(r"\\(\.\w+)\$", pattern[0])
            globs = any(option in ("-g", "--glob") for option, _value in options)
            if names or not (ending or globs):
                return None
            names = [pattern[0] if globs else f"*{ending[1]}"]
        while any(name.startswith("**/") for name in names):  # such a glob starts in any folder
            names = [re.sub(r"^\*\*/", "" if "/" not in name[3:] else "*/", name) for name in names]
        flat = [(name, hit.start()) for name in names if "/" in name for hit in re.finditer(r"(?<!\*)\*(?!\*)", name) if hit.start() or not name.startswith("*/")]
        if flat and len(names) > 1:
            return None  # what one of them leaves out can stand in the list by the other one
        left += [("path", f"{name[:at]}*/{name[at:]}".strip("/")) for name, at in flat]  # one star stays in its folder
    elif program == "git":
        if any(not HARMLESS["git"].fullmatch(option) for option, _value in _given(words[1:], ())):
            return None
        for word in words[1:]:
            if word.startswith(":"):
                if _excluded(word, "", None) is None:
                    return None
                left.append(("spec", word))
    else:
        kind = {"tree": "tree", "ls": "ls", "dir": "ls"}.get(program)
        if any(map(NARROWS["powershell"].fullmatch, words)) or (kind and any(map(NARROWS[kind].fullmatch, words))):
            return None
        if kind == "ls" and any(map(NAMED_ONLY_RE.fullmatch, words)):
            if any(word.endswith("/") for word in words):
                return None  # it lists only folders
            deepest = 0
        names = [value for option, value in pairwise(words) if option.lower() == "-filter"]
    return None if any(re.search(r"[$`{\\]", text) for text in (*names, *(text for _kind, text in left))) else (names, left, deepest)


def _excluded(word, folder, up):
    """The globs of the files that a pathspec of git leaves out, or None for another word."""
    import scaffold_plan as sp
    magic = MAGIC_RE.match(word)
    words, signs = ((magic["words"] or "").split(","), magic["signs"] or "") if magic else ((), "")
    if "exclude" not in words and not re.search(r"[!^]", signs):
        return None
    path = word[magic.end():]
    key = path if up is None else sp._file_key(path if "top" in words or "/" in signs else sp._in_folder(folder, path), up)
    return ["*"] if re.search(r"[$`]", path) else [key, f"{key}/*"]


def _ignored(text, folder, up):
    """The globs of the files that a glob with the rules of `.gitignore` covers, or None when nobody can read it."""
    import scaffold_plan as sp
    text = re.sub(r"^\*\*/", "", text)
    if re.search(r"[$`{\\]", text):
        return None
    name = text.strip("/")
    if "/" in text.rstrip("/"):
        key = sp._file_key(sp._in_folder(folder, name), up)
        return [key, f"{key}/*"]
    return [name, f"*/{name}", f"{name}/*", f"*/{name}/*"]


def _listed_keys(names, starts, folder, up):
    """The patterns of the files that a lister puts into its list, from the keys of the folders where it starts and the globs of `_listing`."""
    import scaffold_plan as sp
    found = set()
    for name in names:
        for start in starts:
            front = "" if start == "." else f"{start}/"
            if "/" not in name.strip("/"):
                name = name.strip("/")
                found |= {f"{front}{name}"} | (set() if name.startswith("*") else {f"{front}*/{name}"})  # it stands at any depth
            elif name.startswith("*"):
                found |= {f"{front}{name}", f"{front}{name.removeprefix('*/')}", *([name.removeprefix("*/")] if name.removeprefix("*/").startswith(front) else [])}
            else:
                key = sp._file_key(sp._in_folder(folder, name.strip("/")), up)
                if sp._below(re.split(r"/[^/]*[*?\[]", key)[0], start) is not None or start == ".":
                    found |= {key, key.replace("/**/", "/")}
    return found
