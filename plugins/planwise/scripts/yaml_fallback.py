"""A reader for the YAML planwise writes, for a Python that has no PyYAML.

`safe_load` returns what `yaml.safe_load` returns for the shapes listed here. For
any other shape it raises `UnreadableYaml` with the line and the reason. It does
not guess, so a config is never read as something it does not say.

Read:
  * block mappings and block sequences, including a sequence at its key's column
  * flow sequences and mappings written on one line
  * plain scalars over one or more lines, quoted scalars on one line, and `>` and
    `|` block scalars
  * comments, one leading `---`, and the YAML 1.1 types PyYAML resolves

Refused: anchors, aliases, tags, directives, a second document, `? ` and `<<`
keys, a tab outside a quoted value, block scalar or comment, a flow or quoted
value over two lines, `: ` inside a plain value, an indentation indicator on a
block scalar, and a line that fits no open block.

Standard library only, so any script may import it without a cycle.
"""

import datetime
import re

_BOOL_VALUES = {"yes": True, "no": False, "true": True, "false": False, "on": True, "off": False}
_BOOL = re.compile(r"^(?:yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF)$")
_NULL = re.compile(r"^(?:~|null|Null|NULL|)$")
_FLOAT = re.compile(
    r"""^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?
    |\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?
    |[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*
    |[-+]?\.(?:inf|Inf|INF)
    |\.(?:nan|NaN|NAN))$""",
    re.VERBOSE,
)
_INT = re.compile(
    r"""^(?:[-+]?0b[0-1_]+
    |[-+]?0[0-7_]+
    |[-+]?(?:0|[1-9][0-9_]*)
    |[-+]?0x[0-9a-fA-F_]+
    |[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$""",
    re.VERBOSE,
)
_TIMESTAMP_SHAPE = re.compile(
    r"""^(?:[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]
    |[0-9][0-9][0-9][0-9]-[0-9][0-9]?-[0-9][0-9]?
     (?:[Tt]|[ \t]+)[0-9][0-9]?
     :[0-9][0-9]:[0-9][0-9](?:\.[0-9]*)?
     (?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?)$""",
    re.VERBOSE,
)
_TIMESTAMP = re.compile(
    r"""^(?P<year>[0-9][0-9][0-9][0-9])
    -(?P<month>[0-9][0-9]?)
    -(?P<day>[0-9][0-9]?)
    (?:(?:[Tt]|[ \t]+)
    (?P<hour>[0-9][0-9]?)
    :(?P<minute>[0-9][0-9])
    :(?P<second>[0-9][0-9])
    (?:\.(?P<fraction>[0-9]*))?
    (?:[ \t]*(?P<tz>Z|(?P<tz_sign>[-+])(?P<tz_hour>[0-9][0-9]?)
    (?::(?P<tz_minute>[0-9][0-9]))?))?)?$""",
    re.VERBOSE,
)

# The double-quoted escapes, as PyYAML reads them.
_ESCAPES = {
    "0": "\0", "a": "\x07", "b": "\x08", "t": "\x09", "\t": "\x09", "n": "\x0a",
    "v": "\x0b", "f": "\x0c", "r": "\x0d", "e": "\x1b", " ": " ", '"': '"',
    "\\": "\\", "/": "/", "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029",
}
_HEX_WIDTHS = {"x": 2, "u": 4, "U": 8}
# PyYAML takes a key only when its colon sits at most this far from the key's start.
_MAX_KEY_SPAN = 1024

# Characters PyYAML rejects, or treats as a line break this reader does not split on.
_UNREAD_CHARACTERS = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufffe\uffff]"
)
_COMMENT = re.compile(r"(?:^| )#")
_KEY_COLON = re.compile(r":(?= |$)")
_FLOW_PLAIN_END = re.compile(r"[,\[\]{}?]|:(?= |$|[,\[\]{}])| #")
_BLOCK_HEADER = re.compile(r"^([>|])([+-]?)(?: +#[^\r\n]*| *)$")


class UnreadableYaml(ValueError):
    """A shape this reader does not read. `line` counts from 1."""

    def __init__(self, line: int, reason: str):
        super().__init__(f"line {line}: {reason}")
        self.line = line
        self.reason = reason


def split_inline_comment(s: str) -> tuple[str, str]:
    """Split a YAML value fragment into (body, comment).

    The comment starts at the first `#` that is preceded by whitespace and sits
    outside single- and double-quoted spans. It includes the whitespace run
    before the `#`. The comment is "" when there is none. A quote opens a span
    only at the start of the fragment or after whitespace or one of `[{,:`, so
    an apostrophe inside a plain word does not open one.
    """
    quote = ""
    prev = ""
    for i, ch in enumerate(s):
        if quote:
            if quote == '"' and ch == "\\":
                prev = ch
                continue
            if ch == quote and not (quote == '"' and prev == "\\"):
                quote = ""
        elif ch in "'\"" and (i == 0 or s[i - 1].isspace() or s[i - 1] in "[{,:"):
            quote = ch
        elif ch == "#" and i > 0 and s[i - 1].isspace():
            start = i
            while start > 0 and s[start - 1].isspace():
                start -= 1
            return s[:start], s[start:]
        prev = ch
    return s, ""


def safe_load(text: str):
    """Return what `yaml.safe_load(text)` returns, or raise `UnreadableYaml`."""
    text = text.removeprefix("\ufeff")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    unread = _UNREAD_CHARACTERS.search(text)
    if unread:
        raise UnreadableYaml(text.count("\n", 0, unread.start()) + 1, "a control or line-separator character")
    reader = _Reader(text)
    try:
        return reader.document()
    except (RecursionError, OverflowError) as exc:
        raise UnreadableYaml(max(reader.i, 1), "a value too large or nested too deeply") from exc


def _resolve(text: str, line: int):
    """Type a plain scalar the way PyYAML's YAML 1.1 resolver does."""
    if _NULL.match(text):
        return None
    if _BOOL.match(text):
        return _BOOL_VALUES[text.lower()]
    try:
        if _FLOAT.match(text):
            return _float(text)
        if _INT.match(text):
            return _int(text)
        if _TIMESTAMP_SHAPE.match(text):
            return _timestamp(text)
    except (ValueError, IndexError) as exc:
        raise UnreadableYaml(line, f"a value YAML types but cannot build: {text!r}") from exc
    if text in ("<<", "="):
        raise UnreadableYaml(line, f"the special value {text!r}")
    return text


def _sexagesimal(value: str, number):
    total, base = number(0), 1
    for part in reversed(value.split(":")):
        total += number(part) * base
        base *= 60
    return total


def _signed(text: str) -> tuple[int, str]:
    value = text.replace("_", "")
    sign = -1 if value.startswith("-") else 1
    return sign, value[1:] if value[:1] in ("+", "-") else value


def _int(text: str) -> int:
    sign, value = _signed(text)
    if value == "0":
        return 0
    if value.startswith(("0b", "0x")):
        return sign * int(value, 0)
    if value[0] == "0":
        return sign * int(value, 8)
    if ":" in value:
        return sign * _sexagesimal(value, int)
    return sign * int(value)


def _float(text: str) -> float:
    sign, value = _signed(text.lower())
    if value == ".inf":
        return sign * float("inf")
    if value == ".nan":
        return float("nan")
    if ":" in value:
        return sign * _sexagesimal(value, float)
    return sign * float(value)


def _timestamp(text: str):
    match = _TIMESTAMP.match(text)
    if match is None:
        raise ValueError(text)
    values = match.groupdict()
    day = (int(values["year"]), int(values["month"]), int(values["day"]))
    if not values["hour"]:
        return datetime.date(*day)
    fraction = int((values["fraction"] or "")[:6].ljust(6, "0"))
    zone = None
    if values["tz_sign"]:
        delta = datetime.timedelta(hours=int(values["tz_hour"]), minutes=int(values["tz_minute"] or 0))
        zone = datetime.timezone(-delta if values["tz_sign"] == "-" else delta)
    elif values["tz"]:
        zone = datetime.timezone.utc
    clock = (int(values["hour"]), int(values["minute"]), int(values["second"]))
    return datetime.datetime(*day, *clock, fraction, tzinfo=zone)


def _is_item(body: str) -> bool:
    return body == "-" or body.startswith("- ")


def _is_marker(raw: str) -> bool:
    return raw[:3] in ("---", "...") and raw[3:4] in ("", " ", "\t")


def _check_plain_start(text: str, line: int, *, flow: bool = False) -> None:
    """Refuse a plain scalar that starts with a character YAML reserves."""
    first, second = text[0], text[1:2]
    if first in "&*!":
        raise UnreadableYaml(line, "an anchor, alias or tag")
    if first in ",[]{}#|>'\"%@`":
        raise UnreadableYaml(line, f"a plain value cannot start with {first!r}")
    if first in "-?:" and (second in ("", " ") or (flow and first != "-")):
        raise UnreadableYaml(line, f"a {first!r} indicator this reader does not read here")


def _plain_line(text: str, line: int) -> tuple[str, bool]:
    """Return (the plain scalar text on one line, whether a comment ended it)."""
    comment = _COMMENT.search(text)
    if comment:
        text = text[: comment.start()]
    text = text.rstrip(" ")
    if "\t" in text:
        raise UnreadableYaml(line, "a tab outside a quoted value")
    if _KEY_COLON.search(text):
        raise UnreadableYaml(line, "`: ` inside a plain value")
    return text, comment is not None


def _quoted(text: str, pos: int, line: int) -> tuple[str, int]:
    """Read the quoted scalar that opens at `pos`. Returns (value, offset after it)."""
    quote = text[pos]
    out = []
    i = pos + 1
    while i < len(text):
        ch = text[i]
        if ch == quote:
            if quote == "'" and text[i + 1 : i + 2] == "'":
                out.append("'")
                i += 2
                continue
            return "".join(out), i + 1
        if ch == "\\" and quote == '"':
            code = text[i + 1 : i + 2]
            if code in _ESCAPES:
                out.append(_ESCAPES[code])
                i += 2
                continue
            width = _HEX_WIDTHS.get(code, 0)
            digits = text[i + 2 : i + 2 + width]
            if not width or len(digits) != width or digits.strip("0123456789abcdefABCDEF"):
                raise UnreadableYaml(line, "an escape this reader does not read")
            if int(digits, 16) > 0x10FFFF:
                raise UnreadableYaml(line, "an escape past the last character")
            out.append(chr(int(digits, 16)))
            i += 2 + width
            continue
        out.append(ch)
        i += 1
    raise UnreadableYaml(line, "a quoted value that does not close on its line")


def _spaces(text: str, pos: int) -> int:
    while text[pos : pos + 1] == " ":
        pos += 1
    return pos


def _flow_node(text: str, pos: int, line: int):
    """Read one value inside a flow collection. Returns (value, offset after it)."""
    if text[pos] in "[{":
        return _flow(text, pos, line)
    if text[pos] in "'\"":
        return _quoted(text, pos, line)
    stop = _FLOW_PLAIN_END.search(text, pos)
    end = stop.start() if stop else len(text)
    piece = text[pos:end].rstrip(" ")
    if not piece:
        raise UnreadableYaml(line, "an empty entry in a flow value")
    if "\t" in piece:
        raise UnreadableYaml(line, "a tab outside a quoted value")
    _check_plain_start(text[pos:], line, flow=True)  # the next character decides, as in `[-]`
    return _resolve(piece, line), end


def _flow(text: str, pos: int, line: int):
    """Read the flow collection that opens at `pos`. Returns (value, offset after it)."""
    closer = "]" if text[pos] == "[" else "}"
    items: list = []
    mapping: dict = {}
    pos += 1
    while True:
        pos = _spaces(text, pos)
        if pos >= len(text):
            raise UnreadableYaml(line, "a flow value that does not close on its line")
        if text[pos] == closer:
            return (items if closer == "]" else mapping), pos + 1
        if closer == "]":
            value, pos = _flow_node(text, pos, line)
            items.append(value)
        else:
            if text[pos] in "[{":
                raise UnreadableYaml(line, "a collection used as a key")
            start = pos
            key, pos = _flow_node(text, pos, line)
            pos = _spaces(text, pos)
            value = None
            if text[pos : pos + 1] == ":":
                _check_key_span(pos - start, line)
                pos = _spaces(text, pos + 1)
                if text[pos : pos + 1] not in ("", ",", "}"):
                    value, pos = _flow_node(text, pos, line)
            mapping[key] = value
        pos = _spaces(text, pos)
        if text[pos : pos + 1] == ",":
            pos += 1
        elif text[pos : pos + 1] != closer:
            raise UnreadableYaml(line, "a flow value this reader does not read on one line")


def _check_key_span(span: int, line: int) -> None:
    if span > _MAX_KEY_SPAN:
        raise UnreadableYaml(line, f"a key longer than {_MAX_KEY_SPAN} characters")


def _split_key(body: str, line: int):
    """Return (key, text after the colon) when `body` is a `key:` line, else None."""
    if body[0] in "'\"":
        try:
            key, end = _quoted(body, 0, line)
        except UnreadableYaml:
            return None  # the value reader reports it
        tail = body[end:].lstrip(" ")
        if tail != ":" and not tail.startswith(": "):
            return None
        _check_key_span(len(body) - len(tail), line)
        return key, tail[1:]
    if body[0] in "[{|>":
        return None
    colon = _KEY_COLON.search(body)
    if colon is None or _COMMENT.search(body[: colon.start()]):
        return None
    head = body[: colon.start()].rstrip(" ")
    if not head:
        raise UnreadableYaml(line, "a `:` with no key")
    _check_key_span(colon.start(), line)
    if "\t" in head:
        raise UnreadableYaml(line, "a tab outside a quoted value")
    _check_plain_start(head, line)
    if head == "<<":
        raise UnreadableYaml(line, "a `<<` merge key")
    return _resolve(head, line), body[colon.end() :]


class _Reader:
    """A recursive reader over the lines of one document. `i` is the next line."""

    def __init__(self, text: str):
        self.lines = text.split("\n")
        self.final_newline = text.endswith("\n")
        if self.final_newline:
            self.lines.pop()
        self.i = 0

    def document(self):
        while self.i < len(self.lines) and self.lines[self.i].lstrip(" ")[:1] in ("", "#"):
            self.i += 1
        if self.i < len(self.lines):
            first = self.lines[self.i]
            if first.startswith("%"):
                raise UnreadableYaml(self.i + 1, "a directive")
            if first.startswith("---") and _is_marker(first):
                if first[3:].lstrip(" ")[:1] not in ("", "#"):
                    raise UnreadableYaml(self.i + 1, "a value or a tab on the document marker line")
                self.i += 1
        value = self.node(0, -1)
        if self.peek() is not None:
            raise UnreadableYaml(self.i + 1, "a line that fits no open block")
        return value

    def peek(self):
        """Skip blank and comment lines. Return (indent, text) of the next line, or None."""
        while self.i < len(self.lines):
            raw = self.lines[self.i]
            body = raw.lstrip(" ")
            if body == "" or body.startswith("#"):
                self.i += 1
                continue
            if body.startswith("\t"):
                raise UnreadableYaml(self.i + 1, "a tab in the indentation")
            indent = len(raw) - len(body)
            if indent == 0 and _is_marker(raw):
                raise UnreadableYaml(self.i + 1, "a second document or an end marker")
            return indent, body
        return None

    def node(self, min_indent: int, parent_indent: int):
        """Read the block node that starts on the next line, if it is indented enough."""
        found = self.peek()
        if found is None or found[0] < min_indent:
            return None
        indent, body = found
        if _is_item(body):
            return self.sequence(indent)
        if _split_key(body, self.i + 1) is not None:
            return self.mapping(indent)
        self.i += 1
        return self.value(body, parent_indent)

    def mapping(self, indent: int) -> dict:
        result: dict = {}
        while True:
            found = self.peek()
            if found is None or found[0] < indent:
                return result
            if found[0] > indent:
                raise UnreadableYaml(self.i + 1, "indentation that fits no open block")
            if _is_item(found[1]):
                return result  # the caller refuses it unless it belongs there
            split = _split_key(found[1], self.i + 1)
            if split is None:
                raise UnreadableYaml(self.i + 1, "a line in a mapping that is not a `key:` line")
            key, rest = split
            self.i += 1
            result[key] = self.entry(rest, indent)

    def entry(self, rest: str, indent: int):
        """The value of a `key:` at column `indent`, from the text after its colon."""
        text = rest.lstrip(" ")
        if text and not text.startswith("#"):
            return self.value(text, indent)
        found = self.peek()
        if found is None:
            return None
        if found[0] > indent:
            return self.node(found[0], indent)
        if found[0] == indent and _is_item(found[1]):
            return self.sequence(indent)  # a sequence at its key's column
        return None

    def sequence(self, indent: int) -> list:
        items: list = []
        while True:
            found = self.peek()
            if found is None or found[0] < indent:
                return items
            if found[0] > indent:
                raise UnreadableYaml(self.i + 1, "indentation that fits no open block")
            if not _is_item(found[1]):
                return items
            rest = found[1][1:]
            text = rest.lstrip(" ")
            if text and not text.startswith("#"):
                # Read the item's own line as a node that starts at the text's column.
                column = indent + 1 + len(rest) - len(text)
                self.lines[self.i] = " " * column + text
                items.append(self.node(column, indent))
                continue
            self.i += 1
            below = self.peek()
            items.append(self.node(below[0], indent) if below and below[0] > indent else None)

    def value(self, text: str, parent_indent: int):
        """Read a value that starts on the line just taken."""
        line = self.i
        if text[0] in "|>":
            return self.block_scalar(text, parent_indent)
        if text[0] in "'\"[{":
            read = _quoted if text[0] in "'\"" else _flow
            value, end = read(text, 0, line)
            if text[end:].lstrip(" ")[:1] not in ("", "#"):
                raise UnreadableYaml(line, "text after a quoted or flow value")
            return value
        return self.plain(text, parent_indent)

    def plain(self, text: str, parent_indent: int):
        """Read a plain scalar and the deeper-indented lines that continue it."""
        line = self.i
        first, commented = _plain_line(text, line)
        _check_plain_start(first, line)
        pieces = [first]
        blanks = 0
        while not commented and self.i < len(self.lines):
            raw = self.lines[self.i]
            body = raw.lstrip(" ")
            if body == "":
                blanks += 1
                self.i += 1
                continue
            indent = len(raw) - len(body)
            if indent <= parent_indent or body.startswith("#") or (indent == 0 and _is_marker(raw)):
                break
            piece, commented = _plain_line(body, self.i + 1)
            self.i += 1
            pieces.append(("\n" * blanks or " ") + piece)
            blanks = 0
        return _resolve("".join(pieces), line)

    def block_scalar(self, header: str, parent_indent: int) -> str:
        """Read a `>` or `|` scalar, folding and chomping as PyYAML does."""
        line = self.i
        match = _BLOCK_HEADER.match(header)
        if not match:
            raise UnreadableYaml(line, "a block scalar header this reader does not read")
        style, chomp = match.group(1), match.group(2)
        indent = self._block_indent(max(parent_indent + 1, 1))
        out: list = []
        line_break = ""
        folds = False  # the last content line may fold into the next one
        breaks = 0
        while self.i < len(self.lines):
            raw = self.lines[self.i]
            has_newline = self.i < len(self.lines) - 1 or self.final_newline
            if raw.strip(" ") == "" and (indent is None or len(raw) <= indent):
                breaks += has_newline
                self.i += 1
                continue
            if indent is None or len(raw) - len(raw.lstrip(" ")) < indent:
                break
            content = raw[indent:]
            if out:
                if style == ">" and line_break == "\n" and folds and content[0] not in " \t":
                    out.append("" if breaks else " ")
                else:
                    out.append(line_break)
            out.append("\n" * breaks + content)
            folds = content[0] not in " \t"
            line_break = "\n" if has_newline else ""
            breaks = 0
            self.i += 1
        if chomp != "-":
            out.append(line_break)
        if chomp == "+":
            out.append("\n" * breaks)
        return "".join(out)

    def _block_indent(self, minimum: int):
        """The column of a block scalar's text, or None when the scalar is empty."""
        widest_blank = 0
        for raw in self.lines[self.i :]:
            body = raw.lstrip(" ")
            if body == "":
                widest_blank = max(widest_blank, len(raw))
                continue
            indent = len(raw) - len(body)
            if indent < minimum:
                return None
            if widest_blank > indent:
                raise UnreadableYaml(self.i + 1, "a blank line indented past a block scalar's text")
            return indent
        return None
