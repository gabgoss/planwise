"""Read a typed command as a shell reads it, and run none. Every rule on commands takes its words from here.

* `_scan(text, ...)`: the commands of a text. Its docstring says what the scanner knows and what it leaves out.
* `_bare_words`, `_option_words`, `_work_folders`, `_script_of`, `_find_clauses`: the program behind its wrappers, its options, its folder, and the commands that it runs itself.
* `_shell_scripts(text, ...)`: the simple commands of a line, with those of each script in it.
* `_prints_count`, `_names_set`, `_search_words`, `_is_stream`: whether a count comes out, which variables a command sets, the files of a search, and where a redirect goes.

The constants hold the programs that the scanner knows by name.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import posixpath
import re
from collections import deque, namedtuple
from itertools import pairwise

from plan_spec_base import _is_text, path_kind

# The names that bash and PowerShell set for each command. Those of PowerShell have no case. An environment variable of the machine is none of them.
SHELL_NAME_RE = re.compile(
    "HOME|PATH|PWD|OLDPWD|SHELL|IFS|RANDOM|SECONDS|LINENO|REPLY|PPID|UID|EUID|HOSTNAME|OSTYPE|HOSTTYPE|MACHTYPE|BASH|BASHPID|"
    "BASH_SOURCE|BASH_VERSION|BASH_REMATCH|FUNCNAME|OPTARG|OPTIND|PIPESTATUS|EPOCHSECONDS|EPOCHREALTIME|_|"
    "(?i:null|true|false|args|input|this|LASTEXITCODE|PSScriptRoot|PSVersionTable)")
# The variables of the temp folder and of the profile, which the host sets. PowerShell reads them behind `$env:` only.
HOST_NAME_RE = re.compile("TMPDIR|TEMP|TMP|LOCALAPPDATA|APPDATA|USERPROFILE")
ASSIGN_RE = re.compile(r"([A-Za-z_]\w*)(?:\[[^\[\]]*\])?\+?=")
_SEARCHES = ("grep", "egrep", "fgrep", "zgrep", "rg")

# A property that holds a number, and a value of PowerShell in front of the parentheses that such a property follows.
COUNT_PROPERTY_RE = re.compile(r"(?:\$[\w.]+)?\.(?:Count|Length|LongLength|Lines|Words|Characters|Sum)", re.IGNORECASE)
VALUE_RE = re.compile(r"@|[$.][\w.]+|\[[\w.,\[\]]+\]::\w+")
# An expression of PowerShell in the place of a program: a type with a variable or a member, a cast, a range, an array.
EXPRESSION_RE = re.compile(r"\[[A-Za-z][\w.,\[\]]*\](?:\$|::).*|\[(?:void|xml|int|long|double|decimal|string|bool|char|byte|datetime|version|regex|guid|array)(?:\[\])?\]|"
                           r"-?\d+\.\.-?\d+|@", re.IGNORECASE | re.DOTALL)
# Programs that hand a count on from their input, and those that only stand in when the count fails.
FILTERS = {"tr", "cat", "tee", "head", "tail", "cut", "sort", "sed", "awk", "xargs", "out-string", "out-host", "select-object"}
FALLBACKS = {"echo", "printf", "exit"}


def _program(command, powershell=False):
    """The first word of a command behind its assignments, or None when it holds assignments only."""
    for part in _scan(command, powershell).parts:
        if part.script == 0 and not part.nested:
            for word in part.words:
                if word not in ("!", "{") and not ASSIGN_RE.match(word):
                    return word
    return None


def _is_program(word):
    """The word has the form of a program or a script. Nobody looks for it on this machine."""
    if word.startswith(("$", "((")) or word in ("[", "[[", ".", ":") or EXPRESSION_RE.fullmatch(word):
        return True
    if word.startswith("-") or not re.fullmatch(r"[\w.~@%+/\\: &()-]+;?", word) or not re.search(r"[A-Za-z]", word):
        return False
    if re.search(r"[&()]", word) and not re.search(r"[/\\]", word):  # only a folder such as `Program Files (x86)` has these signs
        return False
    # A capital word opens prose or names a tool of the host, such as Grep. A cmdlet has a hyphen.
    return word == "Rscript" or not (re.fullmatch(r"[A-Z][a-z]+", word) or path_kind(word.rstrip(";")) != "code")


def _to_file(part):
    """A file takes the output of a command."""
    return any(re.fullmatch(r"(?:1?|&)>[>|]?|>&", sign) and not _is_stream(sign, target) for sign, target in part.redirects)


def _hands_on(part):
    """A command at the end of a pipe prints the count that it reads."""
    program, rest = part.bare[0].lower() if part.bare else "", part.bare[1:]
    if program == "echo":
        return part.front[:1] == ["xargs"]
    return program in FILTERS and not (program in ("sed", "awk") and any(re.search(r"\bexit\b|\bq\d*\b", word) for word in rest))


def _is_value(part):
    """The part begins a command, or goes on behind a value of PowerShell and its parentheses."""
    while part.behind is not None:
        part = part.behind
        if len(part.words) != 1 or not VALUE_RE.fullmatch(part.words[0]):
            return False
    return True


def _prints_count(command, powershell=False):
    """The last program of a command prints a count, and no file takes it. A filter behind the count prints it too, and
    a command such as `|| echo 0` only stands in for it."""
    parts = [part for part in _scan(command, powershell).parts if part.script == 0 and not part.nested]
    while parts:
        last = parts[-1]
        if last.bare[:1] in (["true"], [":"]) or (last.before == "||" and last.bare and last.bare[0] in FALLBACKS):
            parts.pop()
        elif _to_file(last):
            return False
        elif last.before in PIPES and len(parts) > 1 and _hands_on(last):
            parts.pop()
        else:
            break
    if not parts:
        return False
    if len(last.words) == 1 and COUNT_PROPERTY_RE.fullmatch(last.words[0]):
        return _is_value(last)
    program, words, kind = (last.bare or [""])[0], last.bare[1:], "grep"
    if program == "git":
        program, words, kind = (words or [""])[0], words[1:], "git"
        if program == "rev-list":
            return "--count" in words
    if program in _SEARCHES:
        return "-c" in _search_words(words, "rg" if program == "rg" else kind)[0]
    return program == "wc" or program.lower() in ("measure-object", "measure")


# The git verbs that rewrite the shared tree or index, each with the words behind it that change nothing. The prompt
# skeleton of the orchestration template gives a runner the same list.
FORBIDDEN_VERBS = {"stash": ("list", "show"), "checkout": (), "switch": (), "reset": (), "restore": (), "clean": ("-n",), "add": ("-N",),
                   "commit": ()}
SHELL_KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{", "}"}
SHELL_FRAMES = {"for", "case", "select", "function", "done", "fi", "esac"}
# The words that open a compound command, and those that close one.
SHELL_OPENERS = {"if", "for", "while", "until", "select", "case", "{"}
SHELL_CLOSERS = {"}", "done", "fi", "esac"}
PIPES = ("|", "|&")


def _valued(letters, names=""):
    """The pattern of an option whose value is the next word: a cluster that ends in such a letter, or a long name without `=`."""
    return re.compile(rf"-[^\W{letters}]*[{letters}]" + (f"|--(?:{names})" if names else ""))


# Programs that run the command behind them, each with its options that take the next word as their value.
SHELL_WRAPPERS = {
    "sudo": _valued("ughpCTrtUDR", "user|group|host|prompt|close-from|command-timeout|role|type|other-user|chdir|chroot"),
    "env": _valued("uCP", "unset|chdir"), "command": None, "exec": _valued("a"), "nohup": None, "nice": _valued("n", "adjustment"),
    "timeout": _valued("sk", "signal|kill-after"), "time": _valued("fo", "format|output"),
    "xargs": _valued("adEILnPs", "arg-file|delimiter|max-args|max-chars|max-lines|max-procs|process-slot-var"),
    "setsid": None, "stdbuf": _valued("ioe", "input|output|error"), "winpty": None, "unbuffer": None, "ionice": _valued("cnpPu", "class|classdata"), "doas": _valued("uC"),
}
SHELLS = {"bash", "sh", "zsh", "dash", "pwsh", "powershell"}
SHELL_VALUES = _valued("oO", "rcfile|init-file")
# The commands of PowerShell that run a text.
TEXT_RUNNERS = {"iex", "invoke-expression"}
# The options of PowerShell with a value behind them. Each may be cut short.
POWERSHELL_VALUES = re.compile(r"-(?:ex\w*|ep|w\w*|v\w*|inp\w*|if|o\w*|config\w*|cus\w*|ps\w*|se\w*)")
# The options of a wrapper and of a program that name the folder in which the command works. `-C` of git stands in `_bare_words`.
WRAPPER_FOLDERS = {"env": ("-C", "--chdir"), "sudo": ("-D", "--chdir")}
WORKS_IN = {
    "make": ("-C", "--directory"), "gmake": ("-C", "--directory"), "ninja": ("-C",), "npm": ("-C", "--prefix"), "pnpm": ("-C", "--dir", "--prefix"),
    "yarn": ("--cwd",), "bun": ("--cwd",), "uv": ("--directory",), "poetry": ("-C", "--directory"), "go": ("-C",),
    "cargo": ("-C",), "tar": ("-C", "--directory"), "just": ("-d", "--working-directory"),
}
# The options that only select a project, so the other paths still start from the folder of the caller.
PROJECTS = {"uv": ("--project",), "poetry": ("-P", "--project"), "cargo": ("--manifest-path",)}
# The options whose file a program opens before it changes its folder.
OPENS_FIRST = {"tar": ("-f", "--file"), "just": ("-f", "--justfile")}
# The letters of tar with a value, and a cluster of its letters in which `-C` or `-f` takes one.
TAR_VALUES = "bCfFgHIKLNTVX"
TAR_CLUSTER_RE = re.compile(rf"-([^\W{TAR_VALUES}]*)([Cf])(.*)", re.DOTALL)
# Programs that set the variables named behind them, each with its options that take the next word as their value.
SETTERS = {"read": _valued("dinNptu"), "mapfile": _valued("dnOsuCc"), "readarray": _valued("dnOsuCc"),
           **dict.fromkeys(("declare", "local", "typeset", "export", "readonly"))}
EXECUTES = {"-exec", "-execdir", "-ok", "-okdir"}
GOES_TO = {"cd", "chdir", "pushd", "set-location", "push-location"}
GOES_BACK = {"popd", "pop-location"}
# A path that starts at a drive or at a home folder.
ANCHORED_RE = re.compile(r"[A-Za-z]:|~")

BLANK_RE = re.compile(r"(?:[^\S\n]|\\\n)+")
BLANK_PS_RE = re.compile(r"(?:[^\S\n]|`\n)+")  # in PowerShell a backtick takes the place of the backslash
MARK_RE = re.compile(r"(?P<sign>\d*(?:<<<|<<-?|<&|<>|<(?!\()|>>|>&|>\||>(?!\())|&>>?)|;;&|;[;&]?|&&|\|\||\|&?|&|[\n()]")
PLAIN_RE = re.compile(r"[^\s;&|<>()'\"\\$`]+")
HEREDOC_END_RE = re.compile(r"""(?:'[^'\n]+'|"[^"\n]+"|\\.|[^\s;|&<>()'"\\])+""")
WINDOWS_RE = re.compile(r"(?:[A-Za-z]:|\.\.?|~)\\")
IN_SUM_RE = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|[()]""", re.DOTALL)
SUM_SETS_RE = re.compile(r"(?<!\w)([A-Za-z_]\w*)(?:\+\+|--|\s*(?:[-+*/%&|^]|<<|>>)?=(?!=))")
IN_BACKTICKS_RE = re.compile(r"(?:\\.|[^\\`])*", re.DOTALL)
# `$name:text` of PowerShell is no variable of bash, and `${name:-text}` holds its own default.
VARIABLE_RE = re.compile(r"\$(?:(?i:env):(?P<outer>\w+)|(?P<name>[A-Za-z_]\w*)(?!\w|:[A-Za-z]))")
BRACE_RE = re.compile(r"(?i:env):(?P<outer>\w+)\}|(?P<name>[A-Za-z_]\w*)(?P<default>:?[-=+])?")


class Word(str):
    """A word as the program gets it, without its quotes. `outer` has `$()` for each substitution and 0 for arithmetic.

    `marks` is None, or it holds `text` and `outer` once more with NUL in place of each sign that a quote or a backslash
    protects or a variable gives. A word has it where a brace of bash or a comma of PowerShell may part it.
    """

    def __new__(cls, text, outer=None, marks=None):
        word = super().__new__(cls, text)
        word.outer = text if outer is None else outer
        word.marks = marks
        return word

    @property
    def live(self):
        return "$()" in self.outer and self.outer != self


# A word whose brace lists give more names than this stays one word.
MOST_NAMES = 1000
RANGE_RE = re.compile(r"\{(?:(-?\d{1,9})\.\.(-?\d{1,9})|([A-Za-z])\.\.([A-Za-z]))(?:\.\.(-?\d{1,9}))?\}")


def _expanded(word):
    """The words for which a word of bash with `{x,y}` or `{1..3}` stands. A quoted brace, `${name}` and `{x}` stand for themselves."""
    if word.marks is None:
        return [word]
    try:
        pairs = zip(_brace_names(word, word.marks[0]), _brace_names(word.outer, word.marks[1]), strict=True)
    except OverflowError:
        return [Word(word, word.outer)]
    return [Word(text, outer) for text, outer in pairs if text] or [Word(word, word.outer)]


def _brace_names(text, marks):
    """The names for which a text stands. More than `MOST_NAMES` of them end in an OverflowError, so no caller sees a part of them."""
    start = marks.find("{") if marks.count("{") <= 20 else -1
    while start >= 0:
        depth, cuts, end = 0, [start], None
        for k in range(start, len(marks)):
            depth += {"{": 1, "}": -1}.get(marks[k], 0)
            if depth == 0:
                end = k
                break
            if depth == 1 and marks[k] == ",":
                cuts.append(k)
        if end is not None:
            ranged, names = RANGE_RE.fullmatch(marks, start, end + 1), []
            if len(cuts) > 1:
                names = [name for a, b in pairwise([*cuts, end]) for name in _brace_names(text[a + 1:b], marks[a + 1:b])]
            elif ranged:
                names = _range_names(ranged)
            if names:
                tails = _brace_names(text[end + 1:], marks[end + 1:])
                if len(names) * len(tails) > MOST_NAMES:
                    raise OverflowError
                return [text[:start] + name + tail for name in names for tail in tails]
        start = marks.find("{", start + 1)
    return [text]


def _range_names(found):
    """The members of `{1..3}`, `{01..10}` or `{a..e..2}`."""
    first, last, letter, end, step = found.groups()
    one, two = (ord(letter), ord(end)) if letter else (int(first), int(last))
    step = max(abs(int(step or 1)), 1)
    if abs(two - one) // step >= MOST_NAMES:
        raise OverflowError
    numbers = range(one, two + 1, step) if one <= two else range(one, two - 1, -step)
    if letter:
        return [chr(number) for number in numbers]
    width = max(len(first), len(last)) if any(re.match(r"-?0\d", side) for side in (first, last)) else 0
    return [f"{number:0{width}d}" for number in numbers]


def _listed(words):
    """The words of a command of PowerShell in which each list is one word, as in `out1, out2`. In bash a comma is a letter."""
    found = []
    for word in words:
        marks = getattr(word, "marks", None)
        before = getattr(found[-1], "marks", None) if found else None
        if (before and before[0].endswith(",")) or (found and marks and marks[0].startswith(",")):
            last = found.pop()
            before, marks = (own or ("\0" * len(one), "\0" * len(getattr(one, "outer", one))) for own, one in ((before, last), (marks, word)))
            word = Word(str(last) + word, getattr(last, "outer", last) + getattr(word, "outer", word), (before[0] + marks[0], before[1] + marks[1]))
        found.append(word)
    return found


def _members(word):
    """The members of a list of PowerShell that stands in one word."""
    marks = getattr(word, "marks", None)
    if not marks or "," not in marks[0]:
        return [word]

    def pieces(text, own):
        cuts = [-1, *(k for k, sign in enumerate(own) if sign == ","), len(own)]
        return [text[a + 1:b] for a, b in pairwise(cuts)]
    return [Word(text, outer) for text, outer in zip(pieces(word, marks[0]), pieces(word.outer, marks[1]), strict=True) if text]


class CommandList:
    """The commands of one text, between two parentheses, or of one compound command such as a loop.

    `now` is the number of the entry that the walk reads, and the commands of one pipe share an entry. `above` is the
    list around this one and `place` its entry there, or None. The commands of a substitution have no list above.
    `head` says that the walk is between `while` or `until` and its `do`.
    """

    __slots__ = ("above", "head", "now", "place")

    def __init__(self, above=None, head=False):
        self.above, self.place, self.now, self.head = above, above.now if above else 0, 0, head


class Part:
    """One simple command.

    `words` are its words, with each brace list of bash expanded, and `typed` holds them as they were typed, with the redirects. `redirects` holds [sign, target], where the
    target of a here-document is its text. `bare` starts at the program, and `front` holds the wrappers and the options
    of git before it. `plain` is `bare` without the options that name a folder. `list` and `place` say which entry of
    which `CommandList` it is, where a word that closes a compound command stands beside the whole one, and `head` that
    it is a condition of a loop. `script` is 0 for the line itself, and `nested` marks a command of a substitution or
    of `find -exec`. `folder` is where an option or an earlier `cd` lets it work, and `shell` the folder of the shell,
    which opens the redirects there. `named` holds (folder, path) for each other path that it names. `before` and
    `after` are the operators around it, and `behind` is the command in front of the parentheses that it follows.
    """

    def __init__(self, script, nested, before="\n", behind=None):
        self.words, self.typed, self.redirects, self.bare, self.front, self.plain, self.named = [], [], [], [], [], [], []
        self.list, self.place, self.head = None, 0, False
        self.script, self.nested, self.folder, self.shell = script, nested, "", ""
        self.before, self.after, self.behind = before, "\n", behind


Scan = namedtuple("Scan", "parts names uses left_open")


class _Scanner:
    """The walk of `_scan` over one text. `at` is the place of the walk, and each method reads on from there."""

    DEEPEST = 30  # an opening sign below this depth is text, so the work stays in proportion to the length
    RUNS = 4  # the levels that a script counts for, because its text is read once more

    def __init__(self, text, powershell=False):
        self.text, self.at, self.depth, self.powershell = text.replace("\r\n", "\n"), 0, 0, powershell
        self.parts, self.names, self.uses, self.exported = [], set(), [], set()
        self.caseless = set()  # the names that PowerShell sets, in lower case
        self.scripts, self.script, self.nested, self.quiet, self.list = 1, 0, False, False, CommandList()
        # The folders of `pushd` with the current one last, the folder that `cd -` goes back to, and whether a sourced
        # file may have set any name.
        self.place = self.begun = (("",), "", False)
        self.waiting = []  # the here-documents whose text starts on the next line
        self.left_open = False  # a quote, a parenthesis, a brace or a backtick never closes

    # ---- the walk

    def commands(self, inside=False):
        """Read commands up to the end of the text, or `inside` parentheses up to the closing one, and then return True."""
        part, sign, opened, behind, leading, test = None, "", "\n", None, True, False
        base, blanks = self.list, BLANK_PS_RE if self.powershell else BLANK_RE
        while self.at < len(self.text):
            blank = blanks.match(self.text, self.at)
            if blank:
                self.at = blank.end()
                continue
            if self.text[self.at] == "#":
                end = self.text.find("\n", self.at)
                self.at = end if end >= 0 else len(self.text)
                continue
            start = self.at
            word = self.arithmetic(start, start) if not test and self.text.startswith("((", start) else None
            mark = None if word else MARK_RE.match(self.text, self.at)
            if mark and not mark["sign"] and (not test or mark[0] in (";", "\n")):
                self.at = mark.end()
                if part is None and mark[0] == "\n" and opened in (*PIPES, "&&", "||"):  # the operator waits for its command
                    self.heredocs()
                    continue
                self.end(part, opened, mark[0], base)
                behind, part, sign, opened, leading, test = part, None, "", mark[0], True, False
                if opened not in (*PIPES, "(", ")"):
                    self.list.now += 1
                if opened == "&":  # the list ran in the background
                    self.place = self.begun
                elif opened[0] in ";\n":
                    self.begun = self.place
                if opened == "\n":
                    self.heredocs()
                elif opened == ")" and inside:
                    return True
                elif opened == "(" and self.depth < self.DEEPEST:
                    opened = ")"
                    self.group(self.nested)
                    continue
                behind = None
                continue
            if part is None:
                part = Part(self.script, self.nested, opened, behind)
                self.parts.append(part)
            if mark and not test:
                self.at, sign = mark.end(), mark[0]
                part.typed.append(Word(sign))
                if sign.lstrip("0123456789") in ("<<", "<<-"):
                    self.await_heredoc(part, sign)
                    sign = ""
                continue
            if mark:  # an operator of `[[ ]]`
                self.at = mark.end()
                word = Word(mark[0])
            word = Word(*word) if isinstance(word, tuple) else word or self.word(leading or part.words[-1:] == ["{"])
            part.typed.append(word)
            if sign:
                part.redirects.append([sign, word])
                sign = ""
            else:
                sets = ASSIGN_RE.match(word) and all(ASSIGN_RE.match(own) for own in part.words)
                part.words += [word] if self.powershell or test or sets else _expanded(word)
                test = (leading and word == "[[") or (test and word != "]]")
                leading = leading and word in SHELL_KEYWORDS
        self.end(part, opened, "\n", base)
        return False

    def word(self, first=False):
        """One word. `first` says that it opens a command, where PowerShell sets a variable."""
        start, text, outer, plains, parted = self.at, [], [], [], False
        windows = self.powershell or WINDOWS_RE.match(self.text, start)  # outside quotes, the backslash of a Windows path separates folders
        while self.at < len(self.text):
            plain = PLAIN_RE.match(self.text, self.at)
            char = self.text[self.at]
            if plain:
                self.at = plain.end()
                piece = plain[0], plain[0]
                parted = parted or ("," if self.powershell else "{") in plain[0]
            elif char == "'":
                piece = self.single(self.at + 1)
            elif char == '"':
                piece = self.quoted()
            elif char == "\\":
                after = self.text[self.at + 1:self.at + 2]
                folder = self.powershell or (windows and after.strip("\"'").strip())
                self.at += 1 if folder else 2
                piece = ("/" if folder else after.strip("\n") or ("" if after else char),) * 2
            elif char == "$":
                piece = self.dollar(first=first and len(text) < 2 and re.fullmatch(r"\{?(?:\[[\w.\[\]]+\])?", "".join(text)))
            elif char == "`":
                piece = self.escaped() if self.powershell else self.backticks()
            elif char in "<>" and self.text.startswith("(", self.at + 1) and self.depth < self.DEEPEST:
                piece = self.substitution()
            elif char == "(" and self.depth < self.DEEPEST and len(text) == 1 and ASSIGN_RE.fullmatch(text[0]):
                piece = self.array()
            elif self.at > start:
                break
            else:
                self.at += 1
                piece = char, char
            text.append(piece[0])
            outer.append(piece[1])
            plains.append(plain is not None)
        marks = tuple("".join(one if plain else "\0" * len(one) for one, plain in zip(own, plains, strict=True)) for own in (text, outer)) if parted else None
        return Word("".join(text), "".join(outer), marks)

    def single(self, start, form=None):
        """The text between single quotes. An open quote stays in the word, which then runs to the end of the text."""
        escaped = form and form.match(self.text, start)
        end = escaped.end() if escaped else self.text.find("'", start)
        closed = end >= 0 and self.text.startswith("'", end)
        text = self.text[start:end] if closed else "'" + self.text[start:]
        self.at = end + 1 if closed else len(self.text)
        self.left_open = self.left_open or not closed
        return text, text

    def quoted(self):
        """The text between double quotes. The commands of its substitutions are a script of their own."""
        script, self.script = self.script, self.new_script()
        self.at += 1
        text, outer, closed = self.expand('"')
        self.script = script
        self.left_open = self.left_open or not closed
        return (text, outer) if closed else ('"' + text, '"' + outer)

    def escaped(self):
        """The sign behind a backtick of PowerShell."""
        after = self.text[self.at + 1:self.at + 2].strip("\n")
        self.at += 2
        return after, after

    def expand(self, stop=""):
        """(text, outer, closed) of a text where only `$`, a backtick and a backslash have a meaning, up to the sign `stop`."""
        text, outer = [], []
        plain = re.compile(r'[^"\\$`]+' if stop else r"[^\\$`]+")
        while self.at < len(self.text):
            found, char = plain.match(self.text, self.at), self.text[self.at]
            if found:
                self.at = found.end()
                piece = found[0], found[0]
            elif char == stop:
                self.at += 1
                return "".join(text), "".join(outer), True
            elif char == "\\" and self.powershell:
                self.at += 1
                piece = char, char
            elif char == "`" and self.powershell:
                piece = self.escaped()
            elif char == "\\":
                after = self.text[self.at + 1:self.at + 2]
                self.at += 2
                piece = ((after.strip("\n") if after in tuple('"\\$`\n') else char + after),) * 2
            else:
                piece = self.dollar(quoted=True) if char == "$" else self.backticks()
            text.append(piece[0])
            outer.append(piece[1])
        return "".join(text), "".join(outer), False

    def dollar(self, quoted=False, first=False):
        """What stands behind a `$`: arithmetic, a substitution, a variable, a quote or nothing."""
        start, deep = self.at, self.depth >= self.DEEPEST
        if self.text.startswith("$(", start) and not deep:
            total = self.arithmetic(start, start + 1) if self.text.startswith("((", start + 1) else None
            return total or self.substitution()
        if self.text.startswith("${", start) and not deep:
            return self.brace(quoted, first)
        if not quoted and self.text.startswith("$'", start):
            return self.single(start + 2, re.compile(r"(?:\\.|[^'\\])*", re.DOTALL))
        if not quoted and self.text.startswith('$"', start):
            self.at += 1
            return self.quoted()
        found = VARIABLE_RE.match(self.text, start)
        self.at = found.end() if found else start + 1
        if found:
            self.variable(found["name"], found["outer"], first)
        return (self.text[start:self.at],) * 2

    def variable(self, name, outer, first):
        """Note a name that is read, or one that PowerShell sets where a command begins. A name of the environment has no case."""
        if self.quiet:
            return
        if first and re.compile(r"\s*\+?=(?!=)" if outer else r"\s*=(?!=)|\s+in\s").match(self.text, self.at):
            if outer:
                self.exported.add(outer.upper())
            else:
                self.names.add(name)
                self.caseless.add(name.lower())
        elif self.place[2]:
            return
        elif name:
            self.uses.append(name)
        elif outer.upper() not in self.exported and not any(names.fullmatch(outer.upper()) for names in (SHELL_NAME_RE, HOST_NAME_RE)):
            self.uses.append(outer)

    def brace(self, quoted, first):
        """`${name}`, with the text behind the name, which may hold quotes and substitutions."""
        start, outer = self.at, ["${"]
        self.at += 2
        self.depth += 1
        found = BRACE_RE.match(self.text, self.at)
        if found and found["outer"]:
            self.at = found.end()
            self.variable(None, found["outer"], first)
            self.depth -= 1
            return (self.text[start:self.at],) * 2
        if found and not found["default"]:
            self.variable(found["name"], None, False)
        elif found and found["default"].endswith("=") and not self.quiet:
            self.names.add(found["name"])
        while self.at < len(self.text):
            plain, char = re.compile(r"[^}'\"\\$`]+").match(self.text, self.at), self.text[self.at]
            if plain:
                self.at = plain.end()
                outer.append(plain[0])
            elif char == "$":
                outer.append(self.dollar(quoted)[1])
            elif char == "`":
                outer.append(self.backticks()[1])
            elif char == '"':
                outer.append(self.quoted()[1])
            elif char == "'" and not quoted:
                outer.append(self.single(self.at + 1)[1])
            else:
                self.at += 2 if char == "\\" else 1
                outer.append(char)
                if char == "}":
                    break
        else:
            self.left_open = True
        self.depth -= 1
        return self.text[start:self.at], "".join(outer)

    def group(self, nested):
        """The commands up to the closing parenthesis. They run in a subshell, so their folder ends with it."""
        kept = self.place, self.begun, self.nested, self.list
        self.begun, self.nested, self.list = self.place, nested, CommandList(None if nested else self.list)
        self.depth += 1
        self.left_open = not self.commands(inside=True) or self.left_open
        self.depth -= 1
        self.place, self.begun, self.nested, self.list = kept

    def substitution(self):
        """`$(...)`, `<(...)` or `>(...)`."""
        start = self.at
        self.at += 2
        self.group(True)
        return self.text[start:self.at], self.text[start] + "()"

    def backticks(self):
        if self.depth >= self.DEEPEST:
            self.at += 1
            return "`", "`"
        found = IN_BACKTICKS_RE.match(self.text, self.at + 1)
        self.at = found.end() + 1
        self.left_open = self.left_open or self.at > len(self.text)
        text = re.sub(r"\\([\\$`])", r"\1", found[0])
        kept = self.place, self.begun, self.nested, self.list
        self.begun, self.nested, self.list = self.place, True, CommandList()
        self.within(text, self.commands)
        self.place, self.begun, self.nested, self.list = kept
        return f"$({text})", "$()"

    def arithmetic(self, start, opened):
        """The text of `((...))` or `$((...))` whose parentheses open at `opened`, or None when a subshell opens there."""
        if self.depth >= self.DEEPEST:
            return None
        level = 0
        for found in IN_SUM_RE.finditer(self.text, opened + 2):
            level += {"(": 1, ")": -1}.get(found[0], 0)
            if level < 0:
                break
        if level >= 0 or not self.text.startswith("))", found.start()):
            return None
        self.at = found.end() + 1
        inner, nested, self.nested = self.text[opened + 2:found.start()], self.nested, True
        if not self.quiet:
            self.names.update(SUM_SETS_RE.findall(inner))
        self.within(inner, self.expand)
        self.nested = nested
        return self.text[start:self.at], "0"

    def array(self):
        """The members of `name=(...)`, which are words and no commands."""
        start, outer = self.at, []
        self.at += 1
        self.depth += 1
        while self.at < len(self.text) and self.text[self.at] != ")":
            blank = re.compile(r"\s+").match(self.text, self.at)
            if blank:
                self.at = blank.end()
            else:
                outer.append(self.word().outer)
        self.at += 1
        self.depth -= 1
        return self.text[start:self.at], f"({' '.join(outer)})"

    def within(self, text, read):
        """Read another text with this method, and then go on behind it in the text of now."""
        kept = self.text, self.at, self.waiting
        self.text, self.at, self.waiting = text, 0, []
        self.depth += 1
        found = read()
        self.depth -= 1
        self.text, self.at, self.waiting = kept
        return found

    def await_heredoc(self, part, sign):
        blank = BLANK_RE.match(self.text, self.at)
        self.at = blank.end() if blank else self.at
        end = HEREDOC_END_RE.match(self.text, self.at)
        if end:
            self.at = end.end()
            name = re.sub(r"['\"\\]", "", end[0])
            entry = [sign, Word("")]
            part.redirects.append(entry)
            part.typed.append(Word(end[0]))
            last = re.compile(("^\t*" if sign.endswith("-") else "^") + re.escape(name) + r"[ \t\r]*$", re.MULTILINE)
            self.waiting.append((last, name == end[0], part, entry))

    def heredocs(self):
        """The text of the here-documents that wait at a line end. A shell without a script of its own runs it."""
        waiting, self.waiting = self.waiting, []
        for name, plain, part, entry in waiting:
            last = name.search(self.text, self.at)
            text = outer = self.text[self.at:last.start() if last else len(self.text)]
            self.at = last.end() if last else len(self.text)
            if plain and self.depth < self.DEEPEST:
                script, nested, self.script, self.nested = self.script, self.nested, self.new_script(), True
                text, outer, _closed = self.within(text, self.expand)
                self.script, self.nested = script, nested
            entry[1] = Word(text, outer)
            if _script_of(part.bare)[1]:
                self.run(outer, part)

    # ---- what one command does

    def new_script(self):
        self.scripts += 1
        return self.scripts - 1

    def end(self, part, opened, mark, base):
        """The end of a simple command at an operator. A compound command that it opens or closes ends within the list `base`."""
        if part is None:
            return
        part.after = mark
        for word in part.words:
            if word in SHELL_OPENERS:
                self.list = CommandList(self.list, head=word in ("while", "until"))
            elif word in SHELL_CLOSERS and self.list is not base:
                self.list = self.list.above
            elif word == "do":
                self.list.head = False
            if word not in SHELL_KEYWORDS:
                break
        part.list, part.place, part.head = self.list, self.list.now, self.list.head
        self.finish(part)
        if part.bare and not {"|", "|&"} & {opened, mark}:  # a side of a pipe runs in a subshell, so its `cd` does not last
            self.go(part.bare)

    def finish(self, part):
        """Fill in the program, its folder and the names that it sets, and read the scripts that it runs."""
        part.bare, folder, part.front = _bare_words(part.words)
        part.shell = self.place[0][-1]
        begins = _in_folder(part.shell, folder) if folder else part.shell
        part.folder, part.plain, part.named = _work_folders(part.bare, begins)
        if not self.quiet:
            self.names.update(_names_set(part))
        if self.depth >= self.DEEPEST or not part.bare:
            return
        script, reads_input = _script_of(part.bare)
        if script:
            self.run(script, part)
        for sign, target in part.redirects if reads_input else []:
            if sign.endswith("<<<"):
                self.run(target.outer, part)
        if part.bare[0] == "find":
            part.bare, clauses = _find_clauses(part.bare)
            for words in filter(None, clauses):
                own = Part(part.script, True)
                own.words, own.typed, own.list, own.place, own.head = words, list(words), part.list, part.place, part.head
                self.parts.append(own)
                self.depth += 1
                self.finish(own)
                self.depth -= 1

    def run(self, text, part):
        """Read a text that a shell of its own runs. The `$name` in it is not for the outer shell."""
        if self.depth >= self.DEEPEST:
            return
        kept = self.place, self.begun, self.script, self.nested, self.quiet, self.list, self.powershell
        self.place = self.begun = ((part.folder,), "", False)
        self.script, self.nested, self.quiet, self.list = self.new_script(), False, True, CommandList()
        # `cmd` reads a backslash as PowerShell does, as the sign between two folders.
        self.powershell = part.bare[0].lower() == "cmd" or (self.powershell and part.bare[0].lower() in ("pwsh", "powershell", *TEXT_RUNNERS))
        self.depth += self.RUNS
        self.within(text, self.commands)
        self.depth -= self.RUNS
        self.place, self.begun, self.script, self.nested, self.quiet, self.list, self.powershell = kept

    def go(self, bare):
        """What a command leaves for those behind it in the same shell: the folder of `cd` and its kin, where one that a
        substitution names is not known, so the folder stays; and that a sourced file, or `eval` of an output, set names."""
        (*below, cwd), back, loose = self.place
        goes = bare[0].lower()
        if (goes in ("source", ".") and len(bare) > 1) or (goes == "eval" and any(word.live for word in bare)):
            self.place = ((*below, cwd), back, True)
        elif goes in GOES_BACK:
            self.place = (tuple(below) or (cwd,), cwd, loose)
        elif goes in GOES_TO:
            to = next((word for word in bare[1:] if word == "-" or not word.startswith("-")), None)
            if (to is None and goes.startswith("push")) or getattr(to, "live", False):
                return
            target = back if to == "-" else _in_folder(cwd, to or "~")
            if len(target) <= 1024:  # a longer one comes from no real command, and each step would cost its length
                self.place = ((*below, *([cwd] if goes.startswith("push") else []), target), cwd, loose)


def _scan(command, powershell=False):
    """The commands of a text as a shell reads them. Every rule on a typed command reads this result, and none the text.

    `parts` holds one `Part` for each simple command, in the order in which they begin. `names` holds the variables that
    the text sets. `uses` holds those that it reads, and a variable of the environment only when nothing set it before.
    Behind a sourced file no use counts, because the file may set each name. A name that `$name =` sets has no case.
    `left_open` says that a quote, a parenthesis, a brace or a backtick never closes, so a shell would run nothing.
    With `powershell` a backslash separates folders, a backtick is the escape sign, and no name has a case.
    The walk knows escapes, a backslash at a line end, the quotes, `$(...)`, backticks, `<(...)`, `${...}`, `$((...))`,
    `((...))`, `[[...]]`, arrays, comments and here-documents, each in the others. The commands of a substitution stand
    beside the others, and those between double quotes or in a here-document form a script of their own. So do the texts
    that `bash -c`, `pwsh -Command`, `cmd /c`, `eval`, `iex`, or a shell with a here-document or `<<<` runs.

    An open sign runs to the end of the text, and an open quote stays in its word. No text raises an error. Left out are
    the text that a pipe or a file gives to a shell, an encoded PowerShell command, the here-strings of PowerShell and,
    without `powershell`, its escapes, aliases, the body of a function at its call, and a pattern of `case` within `$(...)`, whose `)` ends it.
    """
    walk = _Scanner(command, powershell)
    walk.commands()
    caseless = walk.caseless | {name.lower() for name in walk.names} if powershell else walk.caseless
    names = walk.names | {name for name in walk.uses if name.lower() in caseless or (powershell and SHELL_NAME_RE.fullmatch(name.upper()))}
    return Scan([part for part in walk.parts if part.typed], names, walk.uses, walk.left_open)


def _is_powershell(row, task=None):
    """The `shell` of a command, or else of its task, is PowerShell."""
    shell = next((obj["shell"] for obj in (row, task or {}) if _is_text(obj.get("shell"))), "")
    return bool(re.match(r"\s*(?:powershell|pwsh)", shell, re.IGNORECASE))


def _shell_words(text, powershell=False):
    """The words of one command, such as a pattern of `forbids`."""
    return [word for part in _scan(text, powershell).parts if part.script == 0 and not part.nested for word in part.typed]


def _in_folder(folder, path):
    path = re.sub(r"^(?:\$HOME|\$\{HOME\}|\$env:(?:HOME|USERPROFILE))(?=[\\/]|$)", "~", path)
    return path if ANCHORED_RE.match(path) else posixpath.join(folder, path)


def _options(words, valued, mixed=False):
    """The options in front of the operands, without the values behind them. With `mixed`, those behind an operand too."""
    rest = iter(words)
    for word in rest:
        if word == "--" or not (mixed or re.match(r"-.", word)):
            return
        if re.match(r"-.", word):
            yield word
            if valued and valued.fullmatch(word):
                next(rest, None)


def _option_words(bare, valued):
    """(option or "", its value, the words that both take) for the words behind a program. Only the options in `valued` take a value."""
    rest, tar = iter(bare[1:]), bare[0] == "tar"
    if tar and re.match(r"[^-]", "".join(bare[1:2])):  # the old form `tar xfC a.tar docs`: the values follow in the order of the letters
        letters = next(rest)
        yield "", None, [letters]
        for letter in letters:
            value = next(rest, None) if letter in TAR_VALUES else None
            if value is not None:
                yield f"-{letter}" if f"-{letter}" in valued else "", value, [value]
    for word in rest:
        name, equals, value = word.partition("=")
        cluster = TAR_CLUSTER_RE.fullmatch(word) if tar else None
        if cluster:
            name, value = f"-{cluster[2]}", cluster[3]
            if name == "-C" and cluster[1]:
                yield "", None, [Word(f"-{cluster[1]}")]
        elif word[:2] in valued:
            name, value = word[:2], word[2:]
        elif word == "--" or name not in valued or not name.startswith("--"):
            yield "", None, [word]
            if word == "--":
                yield from (("", None, [operand]) for operand in rest)
            continue
        behind = next(rest, None) if not value and not equals else None
        yield name, Word(value, word.outer) if behind is None else behind, [word] if behind is None else [word, behind]


def _work_folders(bare, begins):
    """(the folder in which a program works, its words without the options that name this folder or a project, the paths that it names).

    `begins` is the folder in which the program starts. Each path stands as (the folder from which it counts, path). tar takes
    its words in their order, so each `-C` holds for the words behind it only.
    """
    if not bare:
        return begins, bare, []
    works, projects, first = (table.get(bare[0], ()) for table in (WORKS_IN, PROJECTS, OPENS_FIRST))
    folder, kept, named = begins, bare[:1], []
    for option, value, typed in _option_words(bare, (*works, *projects, *first)):
        if option in works:
            to = _in_folder(folder, value) if value and not value.live else folder
            folder = to if len(to) <= 1024 else folder  # a longer one comes from no real command
            if bare[0] == "tar":
                named.append((folder, ""))
            continue
        if option not in projects:
            kept += typed
        if option:
            paths = [value] if value not in ("", "-") and not value.live else []
        else:
            paths = [word for word in typed if "/" in word and "://" not in word and not word.startswith("-") and not word.live]
        named += [(begins if option in first else folder if bare[0] == "tar" else None, path) for path in paths]
    return folder, kept, [(folder if start is None else start, path) for start, path in named]


def _bare_words(words):
    """(the words from the program on, the folder of git or of a wrapper, the wrappers and the options of git before it)."""
    rest, front, folder, alone = deque(words), [], None, []
    while rest:
        wrapper = posixpath.basename(rest[0])
        if rest[0] in SHELL_KEYWORDS:
            front.append(rest.popleft())
        elif ASSIGN_RE.match(rest[0]):
            rest.popleft()
        elif wrapper in SHELL_WRAPPERS:
            if wrapper == "command" and len(rest) > 1 and re.fullmatch(r"-p*[vV][pvV]*", rest[1]):
                break  # it only looks the program up
            alone = [Word(wrapper)]
            front.append(rest.popleft())
            while rest and rest[0].startswith("-"):
                option, valued = rest.popleft(), SHELL_WRAPPERS[wrapper]
                script = re.match(r"-[^\W\duCPS]*S|--split-string=?", option) if wrapper == "env" else None
                if script:  # its value holds the command
                    rest.extendleft(reversed(_shell_words(option[script.end():] or (rest.popleft() if rest else ""))))
                    break
                front.append(option)
                if option == "--":
                    break
                value = option.partition("=")[2]
                if valued and valued.fullmatch(option) and rest:
                    front.append(rest.popleft())
                    value = front[-1]
                if value and option.partition("=")[0] in WRAPPER_FOLDERS.get(wrapper, ()) and not (option.live or front[-1].live):
                    folder = _in_folder(folder or "", value)
            if wrapper == "timeout" and rest:  # the duration
                front.append(rest.popleft())
        else:
            break
    if not rest:
        return alone, None, front  # a wrapper with nothing behind it, such as `env`, is the program itself
    if rest[0] in SHELL_FRAMES:
        return [], None, front
    program = rest.popleft()
    if not program.outer.startswith(("$", "((")):
        program = Word(posixpath.basename(program.replace("\\", "/")).removesuffix(".exe") or program)
    while program == "git" and rest and rest[0].startswith("-"):
        front.append(rest.popleft())
        if front[-1] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and rest:
            if front[-1] == "-C" and not rest[0].live:
                folder = _in_folder(folder or "", rest[0])
            front.append(rest.popleft())
    return [program, *rest], folder, front


def _script_of(bare):
    """(the text that a shell or `eval` runs from its own words or None, whether it runs its standard input)."""
    program, rest = (bare or [""])[0].lower(), deque(bare[1:])
    if program == "eval":
        return " ".join(word.outer for word in rest), False
    if program in TEXT_RUNNERS:
        return " ".join(word.outer for word in rest if not re.fullmatch(r"-c\w*", word, re.IGNORECASE)) or None, False
    if program == "cmd":  # Git Bash writes `//c`
        while rest and re.fullmatch(r"//?[A-Za-z](?::\w+)?", rest[0]):
            if rest.popleft().lower().strip("/") in ("c", "k"):
                return " ".join(word.outer for word in rest) or None, False
        return None, False
    if program not in SHELLS:
        return None, False
    if program in ("pwsh", "powershell"):
        while rest:
            word = rest.popleft()
            low = word.lower()
            if not low.startswith("-"):  # the first operand is a script file for pwsh, and a command for powershell
                return (" ".join(w.outer for w in (word, *rest)) if program == "powershell" else None), False
            if len(low) > 1 and "-command".startswith(low):
                return " ".join(w.outer for w in rest), False
            if len(low) > 1 and "-file".startswith(low):
                return None, False
            if POWERSHELL_VALUES.fullmatch(low) and rest:
                rest.popleft()
        return None, True
    given = piped = False
    while rest and re.match(r"[-+].", rest[0]) and rest[0] != "--":
        word = rest.popleft()
        given = given or bool(re.match(r"-\w*c", word))
        piped = piped or bool(re.match(r"-\w*s", word))
        if SHELL_VALUES.fullmatch(word.replace("+", "-", 1)) and rest:
            rest.popleft()
    if rest and rest[0] in ("--", "-"):
        rest.popleft()
    if given:
        return (rest[0].outer if rest else None), False
    return None, piped or not rest


def _find_clauses(bare):
    """(the words of `find` itself, the command of each `-exec` and its kin)."""
    kept, clauses, clause = [], [], None
    for word in bare:
        if clause is None:
            kept.append(word)
            if word in EXECUTES:
                clause = []
                clauses.append(clause)
        elif word in (";", "+"):
            clause = None
        else:
            clause.append(word)
    return kept, clauses


def _names_set(part):
    """The variables that a command sets: by `NAME=`, as the variable of a loop, or as an operand of `read` and its kin."""
    names = {found[1] for word in part.words if (found := ASSIGN_RE.match(word))}
    opening = next((k for k, word in enumerate(part.words) if word not in SHELL_KEYWORDS), len(part.words))
    if part.words[opening:opening + 1] in (["for"], ["select"]):
        names.update(part.words[opening + 1:opening + 2])
    program, rest = (part.bare or [""])[0], iter(part.bare[1:])
    if program in SETTERS:
        for word in rest:
            if SETTERS[program] and SETTERS[program].fullmatch(word):
                next(rest, None)
            elif not word.startswith("-"):
                names.add(word.split("=")[0])
    elif program == "printf":
        option = next(rest, "")
        names.update([option[2:] or next(rest, "")] if option.startswith("-v") else [])
    elif program == "getopts":
        names.update(part.bare[2:3])
    elif program == "let":
        names.update(name for word in rest for name in SUM_SETS_RE.findall(word))
    return names


def _shell_scripts(command, powershell=False):
    """The simple commands of a command line, one list for the line and one for each script in it.

    A command that only closes a loop or a subshell stands here for its redirect, and its `bare` is empty.
    """
    scripts = {0: []}
    for part in _scan(command, powershell).parts:
        if part.bare or part.redirects:
            scripts.setdefault(part.script, []).append(part)
    return [scripts[number] for number in sorted(scripts)]


DELETERS = {"rm", "rmdir", "unlink", "shred", "truncate", "del", "erase", "rd", "remove-item", "clear-content"}


def _is_stream(sign, target):
    """A redirect goes to a stream such as `2>&1`, to a process, and to no file."""
    return target.startswith(">(") or (sign.endswith("&") and bool(re.fullmatch(r"\d+-?|-|\$\w+", target)))


# The options of a search with a value behind them, by letter and by long name, and the long names of the other letters.
_GREP_LONG = {"count": "c", "recursive": "r", "dereference-recursive": "R", "ignore-case": "i", "invert-match": "v", "word-regexp": "w",
              "line-regexp": "x", "extended-regexp": "E", "fixed-strings": "F", "basic-regexp": "G", "perl-regexp": "P", "files-with-matches": "l",
              "files-without-match": "L", "line-number": "n", "no-filename": "h", "with-filename": "H", "only-matching": "o", "quiet": "q",
              "silent": "q", "no-messages": "s", "text": "a", "null": "Z", "null-data": "z", "byte-offset": "b"}
_GREP_VALUES = {"regexp": "e", "file": "f", "max-count": "m", "after-context": "A", "before-context": "B", "context": "C"}
SEARCHES = {
    "grep": ("efmABCdD", {**_GREP_VALUES, "directories": "d", "devices": "D"}, ("include", "exclude", "exclude-from", "exclude-dir", "label"), _GREP_LONG),
    "rg": ("efmABCgtTjMrEd", {**_GREP_VALUES, "glob": "g", "type": "t", "type-not": "T", "threads": "j", "max-columns": "M", "replace": "r",
                              "encoding": "E", "max-depth": "d"}, ("iglob", "sort", "sortr"),
           {"count": "c", "ignore-case": "i", "smart-case": "S", "case-sensitive": "s", "invert-match": "v", "word-regexp": "w", "line-regexp": "x",
            "fixed-strings": "F", "files-with-matches": "l", "line-number": "n", "no-line-number": "N", "no-filename": "I", "with-filename": "H",
            "only-matching": "o", "quiet": "q", "text": "a", "multiline": "U", "pcre2": "P", "hidden": ".", "unrestricted": "u", "follow": "L"}),
    "git": ("efmABC", _GREP_VALUES, ("max-depth", "threads"), {**_GREP_LONG, "name-only": "l"}),
}


def _search_words(words, kind):
    """(the options in one spelling each with its value, the files) of a search. The pattern is in neither."""
    letters, valued, others, plain = SEARCHES[kind]
    flags, files, operands, given, rest = [], [], [], False, iter(words)

    def take(letter, value):
        nonlocal given
        given = given or letter in ("e", "f")
        if letter == "f":
            files.append(value)
        flags.append(f"-{letter}" if letter in ("e", "f") else f"-{letter}{value}")

    for word in rest:
        name, equals, value = word[2:].partition("=")
        if word == "--":
            operands += [w.outer for w in rest]
        elif not re.match(r"-.", word):
            operands.append(word.outer)
        elif word.startswith("--"):
            if name in valued:
                take(valued[name], value if equals else next(rest, ""))
            elif name in others:
                flags.append(f"--{name}={value if equals else next(rest, '')}")
            else:
                flags.append(f"-{plain[name]}" if name in plain and not equals else str(word))
        else:
            for k, letter in enumerate(word[1:], 2):
                if letter in letters:
                    take(letter, word[k:] or next(rest, ""))
                    break
                flags.append(f"-{letter}")
    return flags, files + operands[0 if given else 1:]
