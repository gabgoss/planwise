#!/usr/bin/env python3
"""Ask for the live schema before a database write: the rule `live_schema` of `RULES`, and the reader of a database target.

* `database_of(text)` gives (the name of the database, the text behind it) for a target typed as `database: <name>: <table>, <table>`, and None for
  another target. The text is empty when the target names no table.
* `sql_tables(text)` gives (the tables, the temporary names) of an SQL text. A table is a tuple of its name parts in small letters, without their
  quotes, as in `("dbo", "orders")`. It reads the names behind FROM, JOIN, INTO, UPDATE and TABLE.
* `live_schema` refuses a task without a complete claim for each table. The condition `outputs has sql` of `plan_conditions.py` says which tasks owe
  one: those with a `.sql` output or with an effect on a database. The tables are those of the targets, of the commands in `runs` and `checks`, and of
  each `new` of a change. `counted` of the claim opens with `table <name>`, and the claim holds `command`, `value`, `commit` and `date`. A task without
  a table name owes one claim. A task that has started, or that has no fields yet, is not tested.

What counts as an SQL text, because a sentence such as "update the count from the file" names no table:

* the words, the here-document and the input text of a program in `PROGRAMS`, and what `echo` or `cat` prints in the same command line
* a quoted text that opens with a statement, such as `INSERT INTO <name>` or `UPDATE <name> SET <column> =`. Its keywords are in capitals, or it holds
  a sign of SQL such as `*`, `=` or `;`, or it stands in a call such as `execute(...)`
* the whole text of a `new` with such a statement. In a `.sql` file the statement may open any line, and a part may open with a keyword in capitals
* never the pattern of a search, a `new` of a document, a commit message, and a text with an article such as "the" where a table stands

When the name of a created table fits the targets in two databases, each one owes its claim, and `value` may show that the table does not exist yet.

No table is: a table that the task itself creates, a name that `WITH` gives, a temporary table, a variable, a function, an alias behind UPDATE, a table of the system such as `sqlite_master`,
and a name that only the run knows, such as `{table}` or `$TABLE`. The command of a claim owes nothing, because it is the evidence.

What it cannot see: the SQL inside a file, a table that only a program or an object mapper knows, the table behind `USING`, `REFERENCES` or COPY, a
statement in small letters without a sign of SQL in a plain text, and whether the output in `value` shows the columns.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re
from collections import namedtuple

from plan_fields import _plain, _spread, lacks_fields

PROGRAMS = {"psql", "pgcli", "sqlite3", "sqlite", "litecli", "mysql", "mycli", "mariadb", "sqlcmd", "mssql-cli", "invoke-sqlcmd", "duckdb", "clickhouse", "clickhouse-client",
            "bq", "snowsql", "cockroach", "isql", "usql", "sqlplus", "trino", "presto", "hive", "beeline", "spark-sql"}
PRINTERS = {"echo", "printf", "write-output", "write-host", "cat"}
DOCUMENTS = (".md", ".txt", ".rst")
OWED = ("command", "value", "commit", "date")

# ---- the names of an SQL text
_PART = r'(?:"(?:[^"]|"")+"|`[^`]+`|\[[^\]\r\n]+\]|[#@]{0,2}[^\W\d]\w*)'
NAME = rf"{_PART}(?:\s*\.\s*{_PART})*"
TOKEN_RE = re.compile(rf"(?P<text>'(?:[^']|'')*')|(?P<name>{NAME})|(?P<number>\d[\w.]*)|(?P<sign>\S)")
CLAIM_RE = re.compile(rf"\s*table\s+(?P<name>{NAME})(?![\w{{$-])", re.IGNORECASE)
TARGET_RE = re.compile(r"\s*`?\s*database\s*:\s*(?P<rest>.*)", re.IGNORECASE | re.DOTALL)
ARTICLES = {"THE", "AN", "THIS", "THAT", "THESE", "THOSE", "EACH", "EVERY", "ITS", "THEIR", "YOUR", "OUR"}
# The words that are neither a table nor an alias.
RESERVED = ARTICLES | {
    "ADD", "ALTER", "AND", "AS", "CASCADE", "CASE", "COLUMN", "COLUMNS", "CROSS", "DEFAULT", "DELETE", "DISTINCT", "DO", "DROP", "DUMPFILE", "ELSE", "END",
    "EXCEPT", "EXEC", "EXECUTE", "EXISTS", "FETCH", "FOR", "FORCE", "FROM", "FULL", "GO", "GROUP", "HAVING", "IF", "IN", "INDEX", "INNER", "INSERT",
    "INTERSECT", "INTO", "IS", "JOIN", "KEY", "LEFT", "LIKE", "LIMIT", "MERGE", "MODIFY", "NATURAL", "NOT", "NOWAIT", "NULL", "OF", "OFFSET", "ON", "OPTION",
    "OR", "ORDER", "OUTER", "OUTFILE", "OUTPUT", "OVERRIDING", "PARTITION", "RENAME", "RESTRICT", "RETURNING", "RIGHT", "SELECT", "SET", "SKIP", "STDIN",
    "TABLE", "TABLESAMPLE", "THEN", "TO", "TRUNCATE", "UNION", "UPDATE", "USE", "USING", "VALUES", "WHEN", "WHERE", "WINDOW", "WITH"}
BEFORE_NAME = {"IF", "NOT", "EXISTS", "ONLY", "LATERAL", "TABLE", "IGNORE", "LOW_PRIORITY", "HIGH_PRIORITY", "DELAYED", "STATISTICS", "OVERWRITE"}
INSERTS = {"INSERT", "REPLACE", "MERGE", "IGNORE", "ROLLBACK", "ABORT", "FAIL", "LOW_PRIORITY", "HIGH_PRIORITY", "DELAYED"}
NO_UPDATE = {"ON", "FOR", "DO", "KEY", "OR", "AFTER", "BEFORE", "OF"}  # as in `ON UPDATE CASCADE` and `FOR UPDATE`
OPENERS = {"DELETE": "FROM", "TRUNCATE": "TABLE", "INSERT": "INTO", "MERGE": "INTO"}  # the word that can stand in front of the table
PART_FUNCTIONS = {"EXTRACT", "SUBSTRING", "TRIM", "OVERLAY", "POSITION"}  # as in `EXTRACT(year FROM day)`
SYSTEM = {"information_schema", "pg_catalog", "sys", "performance_schema", "temp", "pg_temp", "tempdb"}

# ---- what opens a statement
_ANY = r"[^\s(;,]+"
_IF = r"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?"
STATEMENT = (r"\(*\s*(?:EXPLAIN\s+(?:ANALYZE\s+|QUERY\s+PLAN\s+)?)?(?:"
             rf"SELECT\b(?P<columns>[^;]*?)\bFROM\s+\(*\s*(?P<read>{_ANY})"
             rf"|(?:INSERT\s+(?:OR\s+\w+\s+|IGNORE\s+)?|REPLACE\s+)INTO\s+(?P<into>{_ANY})"
             rf"|INSERT\s+(?!INTO\b)(?:IGNORE\s+|TOP\s*\([^)]*\)\s*)?(?P<placed>{_ANY})\s*(?:\([^)]*\)\s*)?(?:VALUES?\s*\(|SELECT\s|SET\s|DEFAULT\s+VALUES\b)"
             rf"|UPDATE\s+(?:OR\s+\w+\s+|ONLY\s+)?(?P<changed>{_ANY})\s+(?:(?:AS\s+)?\w+\s+)?SET\s+(?:\([^)]*\)|{_ANY}?)\s*="
             rf"|DELETE\s+(?:\w+\s+)?FROM\s+(?P<emptied>{_ANY})"
             rf"|DELETE\s+(?!FROM\b)(?P<gone>{_ANY})\s+WHERE\s[^;]*?(?:=|<|>|\bIN\s*\(|\bIS\s+(?:NOT\s+)?NULL\b)"
             rf"|TRUNCATE\s+(?!TABLE\b)(?:ONLY\s+)?(?P<cut>{_ANY})\s*(?:$|;|,|CASCADE\b|RESTRICT\b|RESTART\b|CONTINUE\b)"
             rf"|(?:CREATE\s+(?:\w+\s+){{0,3}}?|ALTER\s+|DROP\s+|TRUNCATE\s+)TABLE\s+{_IF}(?P<shaped>{_ANY})"
             rf"|MERGE\s+(?:INTO\s+)?(?P<merged>{_ANY})\s[^;]*?\bUSING\b"
             rf"|WITH\s+(?:RECURSIVE\s+)?{_ANY}\s*(?:\([^)]*\)\s*)?AS\s+(?:(?:NOT\s+)?MATERIALIZED\s+)?\()")
OPENS_RE = re.compile(r"\s*" + STATEMENT, re.IGNORECASE)
OPENS_LINE_RE = re.compile(r"(?:^|;)\s*" + STATEMENT, re.IGNORECASE | re.MULTILINE)
KEYWORD_RE = re.compile(r"\b(?:SELECT|FROM|INSERT|REPLACE|INTO|UPDATE|SET|DELETE|CREATE|ALTER|DROP|TRUNCATE|TABLE|MERGE|USING|WITH)\b", re.IGNORECASE)
SQL_SIGN_RE = re.compile(r"[;*=()<>]|\balter\s+table\s+\S+\s+(?:add|drop|rename|alter|modify)\b", re.IGNORECASE)
PART_OF_SQL_RE = re.compile(r"\s*(?:(?:LEFT|RIGHT|FULL|INNER|CROSS|OUTER)\s+)*(?:FROM|JOIN|INTO|UPDATE|TABLE)\s")
SENTENCE_END_RE = re.compile(r"[a-z]\.\s*$")
CALL_RE = re.compile(r"(?:exec\w*|read_sql\w*|sql|query\w*|prepare|fetch\w*)\s*\(\s*(?:\w+\s*,\s*)?[rfbu]{0,2}$", re.IGNORECASE)
QUOTED_RE = re.compile(r'"""(?P<a>.*?)"""|\'\'\'(?P<b>.*?)\'\'\'|"(?P<c>(?:\\.|[^"\\\n])*)"|\'(?P<d>(?:\\.|[^\'\\\n])*)\'|`(?P<e>(?:\\.|[^`\\])*)`', re.DOTALL)
JOINED_RE = re.compile(r"[\s+\\]*[rfbu]{0,2}", re.IGNORECASE)  # between two literals that make one text

# A table that a task names: its name parts, how the plan spells it, and the parts of the database of its target or ().
Table = namedtuple("Table", "parts shown base")


def _parts_of(name):
    """The parts of a name in small letters without their quotes. Between backticks a dot parts it too."""
    found = []
    for part in re.findall(_PART, name):
        bare = part[1:-1] if part[0] in '"`[' else part
        found += bare.split(".") if part[0] == "`" else [bare.replace('""', '"')]
    return tuple(part.strip().lower() for part in found)


def _tokens(text):
    """(kind, text, the word in capitals or "") for each token. The kind `hole` is a name that only the run completes, as in `orders_{year}`."""
    found = []
    for match in TOKEN_RE.finditer(text):
        kind, token = match.lastgroup, match[0]
        if kind == "name" and re.match(r"\.?[{$%]", text[match.end():match.end() + 2]):
            kind = "hole"
        found.append((kind, token, token.upper() if kind == "name" and re.fullmatch(r"\w+", token) else ""))
    return found


def _behind_group(tokens, at):
    """The place behind the parentheses that open at `at`, or `at` itself when none does."""
    if at >= len(tokens) or tokens[at][1] != "(":
        return at
    depth = 0
    for k in range(at, len(tokens)):
        depth += {"(": 1, ")": -1}.get(tokens[k][1], 0)
        if not depth:
            return k + 1
    return len(tokens)


def _statements(text):
    """(the tokens of each statement, the words of the whole text)."""
    from plan_program_texts import _uncommented
    tokens, statement = _tokens(_uncommented(text, "sql")), []
    words = {word for _kind, _token, word in tokens}
    for token in [*tokens, ("sign", ";", "")]:
        if token[1] != ";":
            statement.append(token)
            continue
        yield statement, words
        statement = []


def sql_tables(text):
    """(the tables that an SQL text names, the names of its temporary tables), both as tuples of name parts and in their order."""
    tables, temporary = [], []
    for statement, words in _statements(text):
        _read_statement(statement, words, tables, temporary)
    return list(dict.fromkeys(tables)), list(dict.fromkeys(temporary))


# The words between CREATE and TABLE that say nothing on whether the table stood before.
SORTS = {"VIRTUAL", "UNLOGGED", "EXTERNAL", "FOREIGN", "TRANSIENT", "COLUMN", "ROW", "MANAGED"}


def _created_in(statement, words):
    """The names behind `CREATE TABLE` and behind the INTO of a SELECT. `IF NOT EXISTS` and `OR REPLACE` say that a table can stand before the work, so they give none."""
    keys = [word for _kind, _token, word in statement] + [""]
    first = next(filter(None, keys), "")
    for k, key in enumerate(keys):
        at = k + 1
        while key == "CREATE" and at < len(keys) and keys[at] in SORTS:
            at += 1
        makes = key == "CREATE" and keys[at:at + 1] == ["TABLE"]
        copies = key == "INTO" and first in ("SELECT", "WITH") and keys[k - 1] not in INSERTS and not words & {"DECLARE", "FUNCTION", "PROCEDURE"}
        at = at + 1 if makes else k + 1
        if (makes or copies) and at < len(statement) and statement[at][0] == "name" and keys[at] not in RESERVED | {"TEMP", "TEMPORARY"}:
            yield _parts_of(statement[at][1])


def created_tables(text, known):
    """[(a table that an SQL text creates, its short name is free)]. `known` holds the tables that stand in front of the text, and those of the text join it.

    A table that somebody named before its creation stands before the work, so it is none. The short name is free when nobody used it up to the creation, as in
    `CREATE TABLE dbo.orders (...); INSERT INTO orders ...`.
    """
    found = []
    for statement, words in _statements(text):
        made = [parts for parts in _created_in(statement, words) if not any(name[-len(parts):] == parts for name in known)]
        _read_statement(statement, words, known, [])
        found += [(parts, not any(len(name) < len(parts) and parts[-len(name):] == name for name in known)) for parts in made]
    return found


def _is_created(name, created):
    """A name stands for a created table: the same name, or its free short one. A name with another schema in front can be a table that stands today, as in
    `CREATE TABLE orders AS SELECT * FROM archive.orders`. So a plan that means one table names it in one way."""
    return any(name == parts or (is_free and parts[-len(name):] == name) for parts, is_free in created)


def _read_statement(tokens, words, tables, temporary):
    """Add the tables of one statement. `words` are the words of the whole text."""
    def word(at):
        return tokens[at][2] if 0 <= at < len(tokens) else ""

    given, aliases, found, around = set(), set(), [], []
    if any(entry[2] == "WITH" for entry in tokens):
        for k, (kind, token, _word) in enumerate(tokens):
            at = _behind_group(tokens, k + 1)
            if kind == "name" and word(at) == "AS" and (word(k - 1) in ("WITH", "RECURSIVE") or (k and tokens[k - 1][1] == ",")):
                at += 1 + (word(at + 1) == "NOT")
                at += word(at) == "MATERIALIZED"
                given |= {_parts_of(token)} if at < len(tokens) and tokens[at][1] == "(" else set()
    first = next((entry[2] for entry in tokens if entry[2]), "")
    for k, (_kind, token, key) in enumerate(tokens):
        if token == "(":
            around.append(word(k - 1))
        elif token == ")" and around:
            around.pop()
        before = word(k - 1)
        if key == "FROM":
            names = not (before == "DISTINCT" or (around and around[-1] in PART_FUNCTIONS) or (first in ("COPY", "REVOKE") and not around) or "FETCH" in (before, word(k - 2)))
        elif key == "INTO":  # in a function `SELECT ... INTO name` fills a variable
            names = before in INSERTS or (first in ("SELECT", "WITH") and "DECLARE" not in words and "FUNCTION" not in words and "PROCEDURE" not in words)
        elif key == "UPDATE":
            names = before not in NO_UPDATE and not (k and tokens[k - 1][1] == ",")
        elif key in OPENERS:  # each can stand without the word in front of its table
            names = (not k or first == "EXPLAIN" or tokens[k - 1][1] == ")") and not _names_later(tokens, k + 1, OPENERS[key], word)
        else:
            names = key in ("JOIN", "TABLE")
        if names:
            _read_names(tokens, k, key, word, found, aliases, temporary)
    for key, parts in found:
        if (parts in given or (key == "UPDATE" and parts in aliases) or parts[0][:1] in ("#", "@") or parts[0] in SYSTEM or parts[-1].startswith(("sqlite_", "pg_"))
                or parts == ("dual",) or (parts in (("inserted",), ("deleted",)) and words & {"TRIGGER", "OUTPUT"})):
            continue
        tables.append(parts)


def _names_later(tokens, at, sign, word):
    """The word in front of the table follows behind the first word of a statement, so a name between the two is an alias or an option."""
    if word(at) == "TOP":
        at = _behind_group(tokens, at + 1)
    while at < len(tokens) and (tokens[at][0] in ("name", "hole") and word(at) not in (sign, "WHERE", "SELECT", "USING") or tokens[at][1] in (",", ".")):
        at += 1
    return word(at) == sign


def _read_names(tokens, at, key, word, found, aliases, temporary):
    """Add (the keyword, the name) for the name behind a keyword, and for each one behind a comma."""
    brief = {"TEMP", "TEMPORARY"}
    is_temporary = key == "TABLE" and bool(brief & {word(at - 1), word(at - 2)})
    while True:
        at += 1
        while at < len(tokens):
            if word(at) in BEFORE_NAME or (tokens[at][1] == "(" and key in ("FROM", "JOIN")):
                at += 1
            elif word(at) == "OR" and key == "UPDATE":
                at += 2
            elif word(at) == "TOP":
                at = _behind_group(tokens, at + 1) if tokens[at + 1:at + 2] and tokens[at + 1][1] == "(" else at + 2
            elif word(at) in brief and key == "INTO" and tokens[at + 1:at + 2] and tokens[at + 1][0] == "name":
                at, is_temporary = at + 1, True
            else:
                break
        if at >= len(tokens) or tokens[at][0] not in ("name", "hole") or word(at) in RESERVED:
            return
        parts, called = _parts_of(tokens[at][1]), tokens[at + 1:at + 2] and tokens[at + 1][1] == "("
        if tokens[at][0] == "name" and not (called and key in ("FROM", "JOIN")):
            if is_temporary:
                temporary.append(parts)
            else:
                found.append((key, parts))
        at = _behind_group(tokens, at + 1) if key != "INTO" else at + 1
        at += word(at) == "AS"
        if at < len(tokens) and tokens[at][0] == "name" and word(at) not in RESERVED:
            if _parts_of(tokens[at][1]) != parts:
                aliases.add(_parts_of(tokens[at][1]))
            at += 1
        if key in ("INTO", "JOIN") or at >= len(tokens) or tokens[at][1] != ",":
            return


# ---- which texts are SQL

def _is_statement(text, opens=OPENS_RE, called=False):
    """A text opens with a statement of SQL and is no sentence."""
    from plan_program_texts import _uncommented
    text = _uncommented(text, "sql")
    for match in (opens.match(text),) if opens is OPENS_RE else opens.finditer(text):
        if not match:
            return False
        named = [match[group] for group in ("read", "into", "changed", "emptied", "gone", "cut", "placed", "shaped", "merged") if match[group]]
        columns = match["columns"] or ""
        if any(name.upper() in ARTICLES for name in named) or any(name.upper() in ARTICLES for name in re.findall(r"\w+", columns)):
            continue
        capitals = all(key.isupper() for key in KEYWORD_RE.findall(match[0].replace(columns, " ", 1) if columns.strip() else match[0]))
        if called or ((capitals or SQL_SIGN_RE.search(text)) and not SENTENCE_END_RE.search(text)):
            return True
    return False


def _quoted_statements(text):
    """The statements between quotes in a program text or in a command. Literals side by side are one text."""
    found, end = [], None
    for match in QUOTED_RE.finditer(text):
        inner = re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "\n": ""}.get(m[1], m[1]), match[match.lastgroup] or "", flags=re.DOTALL)
        if end is not None and JOINED_RE.fullmatch(text[end:match.start()]):
            found[-1][1] += inner
        else:
            found.append([bool(CALL_RE.search(text[max(0, match.start() - 200):match.start()])), inner])
        end = match.end()
    return [inner for called, inner in found if _is_statement(inner, called=called)]


def _statements_of(text):
    """The SQL texts of a program text: the whole text when it opens with a statement, or else its quoted ones."""
    return [text] if _is_statement(text) else _quoted_statements(text)


def _command_texts(command, powershell, depth=0):
    """The SQL texts of a command."""
    import scaffold_plan as sp
    from plan_output_rules import TEXT_READERS, _name_of
    parts = [(part, _name_of(part.bare)) for part in sp._scan(command, powershell).parts]

    def is_client(part, program):
        return program in PROGRAMS or (program not in TEXT_READERS | PRINTERS | {"git", "gh"} and any(_name_of([word]) in PROGRAMS for word in part.bare[1:]))

    def nested(word):
        # A program text such as `import sqlite3; ...` names a database program too, and it is no command.
        return _command_texts(word, powershell, depth + 1) or _statements_of(word)

    clients, found = [is_client(*entry) for entry in parts], []
    for (part, program), client in zip(parts, clients, strict=True):
        given = [str(target) for sign, target in part.redirects if sign.lstrip("0123456789").startswith("<<")]
        words = [re.sub(r"^--?[\w-]+=", "", word) for word in part.bare[1:] if re.search(r"\s", word)]  # `--execute=...` is no comment of SQL
        if client or (any(clients) and program in PRINTERS):
            inner = [] if program in PROGRAMS or depth > 3 else [word for word in words if any(_name_of([typed]) in PROGRAMS for typed in word.split())]
            found += [text for word in inner for text in nested(word)]
            # In front of a program that is no client itself, a word is a statement only when it opens like one.
            found += [word for word in words if word not in inner and (program in PROGRAMS or program in PRINTERS or _is_statement(word, called=True))] + given
            continue
        for word in () if program in TEXT_READERS | PRINTERS | {"git", "gh"} else words:
            again = depth < 4 and any(_name_of([typed]) in PROGRAMS for typed in word.split())  # as in `ssh box 'psql -c "..."'`
            found += nested(word) if again else _statements_of(word)
        for text in given:
            found += [text] if _is_statement(text, OPENS_LINE_RE) else _quoted_statements(text)
    return found


def _new_texts(change, up):
    """The SQL texts in `new` of a change."""
    import scaffold_plan as sp
    if not sp._is_text(change.get("new")):
        return []
    text, endings = _plain(change["new"], up), set()
    for out in sp._home_outputs(change, up["task"], up):
        path = _plain(out["path"], up).strip(" `").lower()
        endings |= {path} if sp.path_kind(path) != "folder" else {ending.lower() for ending in out["endings"]} if sp._is_texts(out.get("endings")) else set()
    if endings and all(ending.endswith(DOCUMENTS) for ending in endings):
        return []
    if endings and all(ending.endswith(".sql") for ending in endings) and change.get("kind") != "design":
        in_part = PART_OF_SQL_RE.match(text) and not SENTENCE_END_RE.search(text)
        return [text] if in_part or _is_statement(text, OPENS_LINE_RE) else []
    return _statements_of(text)


# ---- the target of an effect

def database_of(text):
    """(the name of the database, the text with its tables) of the target of an effect, or None when the target is no database."""
    match = TARGET_RE.fullmatch(text) if isinstance(text, str) else None
    if not match:
        return None
    rest = match["rest"].strip().strip("`").strip()
    named = re.fullmatch(r"(.*?):(?:\s+(.*))?", rest, re.DOTALL) or re.fullmatch(r"(?![A-Za-z]:[\\/])([^:\s]+):(.*)", rest, re.DOTALL)
    return (named[1].strip(), (named[2] or "").strip()) if named else (rest, "")


def _target_tables(text, up):
    """The tables of the target of an effect. The members of a list fact are tables too."""
    import scaffold_plan as sp

    def members(match):
        value = (sp._cited(f"fact:{match[1]}", up, {}) or {}).get("value")
        return ", ".join(map(str, value)) if isinstance(value, list) and value else match[0]

    base, names = database_of(_plain(re.sub(r"(?<!\{)\{fact:([^{}]+)\}(?!\})", members, text), up)) or ("", "")
    base, found = _parts_of_base(base), []
    for entry in re.sub(r"\([^()]*\)|\{[^{}]*\}", " ", names.partition(";")[0]).split(","):
        for name in re.finditer(NAME, entry):
            if name[0].lower() not in ("and", "none"):
                found.append(Table(_parts_of(name[0]), name[0], base))
    return found


def _parts_of_base(base):
    name = re.split(r"[\\/]", base.strip(' `"').lower())[-1]
    return tuple(re.sub(r"\.(?:db|sqlite3?|duckdb|mdb|accdb)$", "", name).split(".")) if name else ()


# ---- the rule

def _means(name, table, bases):
    """A name stands for a table: one is the end of the other. A name with another database of the task in front does not."""
    whole = (*table.base, *table.parts)
    if whole[-len(name):] == name:
        return True
    front = name[:-len(table.parts)]
    return name[-len(table.parts):] == table.parts and not (front and any(front == base != table.base for base in bases))


def _tables_of(task, up):
    """(the tables that a task names, each once, whether it creates a table). The short name of a table that stands in full elsewhere adds none.

    A table that the task creates is none of them, because it has no live columns before the work.
    """
    import scaffold_plan as sp
    targets, texts = [], []
    for effect in sp._rows(task, "effects"):
        for table in _target_tables(effect["target"], up) if sp._is_text(effect.get("target")) else ():
            if not any(table.base == other.base and _means(table.parts, other, ()) for other in targets):
                targets.append(table)
    rows = [run for step in sp._rows(task, "steps") for run in sp._rows(step, "runs")] + [check for one in sp._rows(task, "criteria") for check in sp._rows(one, "checks")]
    created, known = [], []  # the runs stand in their order, so a table that an earlier one names stands before the work
    for row in rows:
        if sp._is_text(row.get("command")):
            more = _command_texts(_spread(row["command"], up), sp._is_powershell(row, task))
            for text in more:
                created += created_tables(text, known)
            texts += more
    written = [text for change in sp._rows(task, "changes") for text in _new_texts(change, up)]
    known = []  # a run may come behind the change that makes its table, so the runs say nothing here
    for text in written:
        created += created_tables(text, known)
    texts += written
    read = [sql_tables(text) for text in texts]
    temporary = {parts for _tables, names in read for parts in names}
    # A bare name frees only a target with the same name. A name with a schema frees the target that ends with it. A name that fits several
    # targets does not say which one it means, so it frees none. Each claim can then show that its table does not exist yet.
    freed = []
    for parts, _is_free in created:
        fits = [table for table in targets if parts == table.parts or (len(parts) > 1 and (*table.base, *table.parts)[-len(parts):] == parts)]
        freed += fits if len(fits) == 1 else []
    targets = [table for table in targets if table not in freed]
    named = sorted(dict.fromkeys(parts for tables, _names in read for parts in tables if parts not in temporary and not _is_created(parts, created)), key=len, reverse=True)
    bases, taken, more = [table.base for table in targets if table.base], set(), []
    for parts in named:
        same = [k for k, table in enumerate(targets) if _means(parts, table, bases)]
        free = [k for k in same if k not in taken]
        if same and (free or len(parts) <= min(len(targets[k].parts) for k in same)):
            taken |= {free[0]} if free and len(parts) > len(targets[free[0]].parts) else set()
        elif not any(_means(parts, table, ()) for table in more):
            more.append(Table(parts, ".".join(parts), ()))
    return targets + more, bool(created)


def _pairs(tables, claims, bases):
    """{the place of a table: the place of its claim}, where no claim serves two tables."""
    held = {}

    def give(k, tried):
        for n, name in enumerate(claims):
            if n not in tried and _means(name, tables[k], bases):
                tried.add(n)
                if n not in held or give(held[n], tried):
                    held[n] = k
                    return True
        return False

    for k in range(len(tables)):
        give(k, set())
    return {k: n for n, k in held.items()}


def live_schema(spec, config, root, tasks, errors, _notes):
    """Each table of a task that writes a database has a claim with the live query, its output, the commit and the date."""
    import scaffold_plan as sp
    from plan_conditions import CONDITIONS, Scope, sql_outputs
    for kind, where, up in tasks:
        task = up.get("task")
        if kind != "task" or not up["pending"] or lacks_fields(up):
            continue
        scope = Scope(2, spec, up["sprint"], up["session"], task, [up["session"]], [(up, task)], root, config, ())
        if not CONDITIONS["outputs has sql"](scope):
            continue
        (tables, creates), claims = _tables_of(task, up), []
        for at, claim in sp._located(task, "claims", where):
            match = CLAIM_RE.match(_plain(claim["counted"], up)) if sp._is_text(claim.get("counted")) else None
            if match:
                claims.append((_parts_of(match["name"]), at, [key for key in OWED if not sp._has(claim, key) or not str(claim[key]).strip()]))
        complete, partial = [row for row in claims if not row[2]], [row for row in claims if row[2]]
        form = ("Read the live columns with a query, and add an entry to `claims` with the kind figure, the query in 'command', what it printed in 'value', its 'commit' and "
                "'date', and a 'counted' that opens with `table {}`")
        if not tables:
            if complete or creates or not (any(sp._has(row, "target") and database_of(row["target"]) for row in sp._rows(task, "effects"))
                                or any(out.get("action") not in ("delete", "move") for _up, out in sql_outputs(scope))):
                continue
            errors += [f"{at}: the claim on the live table lacks {_told(lost)}" for _name, at, lost in partial] or [
                f"{where}: the task writes a database, and no claim shows the live columns of a table. " + form.format("<name>")]
            continue
        bases = [table.base for table in tables if table.base]
        done = _pairs(tables, [row[0] for row in complete], bases)
        left = [table for k, table in enumerate(tables) if k not in done]
        begun = _pairs(left, [row[0] for row in partial], bases)
        for k, table in enumerate(left):
            twice = table.base and any(other is not table and other.parts == table.parts for other in tables)
            name = ".".join([*table.base, table.shown]) if twice else table.shown
            if k in begun:
                _name, at, lost = partial[begun[k]]
                errors.append(f"{at}: the claim on the table {name} lacks {_told(lost)}, which show the live columns before the write")
            else:
                errors.append(f"{where}: the task writes a database, and no claim of its own shows the live columns of the table {name}. " + form.format(name))


def _told(keys):
    return " and ".join(f"'{key}'" for key in keys)
