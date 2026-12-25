"""Translate JavaScript regular expressions to Python `re` patterns.

Known gaps: lookbehind must have a fixed width (a limit of `re`), and \\p{...}
only covers general categories, a few scripts and the basic plane.
"""
import functools
import re
import unicodedata

from .parser import to16

SPACE = "\\t-\\r \\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000\\ufeff"
CLASSES = {"d": "0-9", "w": "A-Za-z0-9_", "s": SPACE}
NEGATED = {"D": "\\x00-/:-\\uffff", "W": "\\x00-/:-@\\[-\\^`{-\\uffff",
           "S": "\\x00-\\x08\\x0e-\\x1f!-\\x9f\\xa1-\\u167f\\u1681-\\u1fff\\u200b-\\u2027\\u202a-\\u202e"
                "\\u2030-\\u205e\\u2060-\\u2fff\\u3001-\\ufefe\\uff00-\\uffff"}
CONTROL = {"n": "\n", "r": "\r", "t": "\t", "v": "\v", "f": "\f", "0": "\0"}
PAIR = "[\\ud800-\\udbff][\\udc00-\\udfff]"
SCRIPTS = {"Latin": "LATIN", "Greek": "GREEK", "Cyrillic": "CYRILLIC", "Hebrew": "HEBREW", "Arabic": "ARABIC",
           "Hiragana": "HIRAGANA", "Katakana": "KATAKANA", "Han": "CJK UNIFIED", "Thai": "THAI", "Hangul": "HANGUL"}
LONG = {"Letter": "L", "Uppercase_Letter": "Lu", "Lowercase_Letter": "Ll", "Number": "N", "Decimal_Number": "Nd",
        "Punctuation": "P", "Symbol": "S", "Separator": "Z", "Mark": "M", "Other": "C", "Space_Separator": "Zs"}


class RegexError(Exception):
    pass


def ch(c):
    """Escape one code unit for use inside or outside a class."""
    return c if c.isalnum() and c < "\x80" else f"\\x{ord(c):02x}" if c < "\x80" else f"\\u{ord(c):04x}" \
        if c <= "\uffff" else f"\\U{ord(c):08x}"


@functools.lru_cache(None)
def prop_ranges(name, negate):
    name = name.split("=")[-1] if name.startswith(("gc=", "General_Category=")) else name
    if name.startswith(("Script=", "sc=", "Script_Extensions=", "scx=")):
        prefix = SCRIPTS.get(name.split("=")[1])
        if not prefix:
            raise RegexError("Invalid property name")

        def test(c):
            return unicodedata.name(c, "").startswith(prefix)
    elif name in ("Alphabetic", "Alpha"):
        test = str.isalpha
    elif name in ("Uppercase", "Lowercase"):
        test = str.isupper if name == "Uppercase" else str.islower
    elif name in ("White_Space",):
        test = str.isspace
    elif name in ("Emoji", "Emoji_Presentation", "Extended_Pictographic"):
        def test(c):
            return "\u2600" <= c <= "\u27bf" or (name == "Emoji" and c in "#*0123456789\xa9\xae")
    else:
        cat = LONG.get(name, name)
        if cat[:1] not in "LMNPSZC" or len(cat) > 2 or not cat:
            raise RegexError("Invalid property name")

        def test(c):
            return unicodedata.category(c).startswith(cat)
    out, start = [], None
    for i in range(0x10001):
        ok = i < 0x10000 and not 0xD800 <= i < 0xE000 and test(chr(i)) != negate
        if ok and start is None:
            start = i
        elif not ok and start is not None:
            out.append(ch(chr(start)) + ("-" + ch(chr(i - 1)) if i - 1 > start else ""))
            start = None
    return "".join(out)


class Translator:
    def __init__(self, src, flags):
        self.s = src
        self.i = 0
        self.unicode = "u" in flags or "v" in flags
        self.dotall, self.multi = "s" in flags, "m" in flags
        self.names = {}
        self.ngroups = 0
        self.open = []
        # Group names and count are needed before backreferences are translated
        bare = re.sub(r"\\[\s\S]|\[(?:\\[\s\S]|[^\]\\])*\]", lambda m: "_" * len(m.group()), src)
        for m in re.finditer(r"\((?!\?)|\(\?<(?![=!])([^>]*)>", bare):
            self.ngroups += 1
            if m.group(1) is not None:
                self.names[m.group(1)] = self.ngroups
        self.count = 0
        self.closed = set()

    def run(self):
        out = []
        s = self.s
        n = len(s)
        atom = False        # is there something for a quantifier to repeat
        while self.i < n:
            c = s[self.i]
            self.i += 1
            if c == "\\":
                out.append(self.escape())
                atom = True
            elif c == "[":
                out.append(self.klass())
                atom = True
            elif c == "(":
                out.append(self.group())
                atom = False
            elif c == ")":
                if not self.open:
                    raise RegexError("Unmatched ')'")
                g = self.open.pop()
                if g:
                    self.closed.add(g)
                out.append(")")
                atom = True
            elif c == ".":
                if self.unicode:
                    out.append(f"(?:{PAIR}|{'(?s:.)' if self.dotall else '[^\\n\\r\\u2028\\u2029]'})")
                else:
                    out.append("(?s:.)" if self.dotall else "[^\\n\\r\\u2028\\u2029]")
                atom = True
            elif c == "^":
                out.append("(?:^|(?<=[\\n\\r\\u2028\\u2029]))" if self.multi else "^")
                atom = False
            elif c == "$":
                out.append("(?=[\\n\\r\\u2028\\u2029]|\\Z)" if self.multi else "\\Z")
                atom = False
            elif c in "*+?" or (c == "{" and re.compile(r"\d+(,\d*)?\}").match(s, self.i)):
                if not atom:
                    raise RegexError("Nothing to repeat")
                if c == "{":
                    end = s.index("}", self.i) + 1
                    lo, _, hi = s[self.i:end - 1].partition(",")
                    if hi and int(hi) < int(lo):
                        raise RegexError("numbers out of order in {} quantifier")
                    c = s[self.i - 1:end]
                    self.i = end
                out.append(c)
                if s[self.i:self.i + 1] == "?":
                    out.append("?")
                    self.i += 1
                atom = False
            elif c == "|":
                out.append("|")
                atom = False
            else:
                if c in "{}]" and self.unicode:
                    raise RegexError("Lone quantifier brackets")
                if self.unicode and "\ud800" <= c <= "\udbff" and "\udc00" <= s[self.i:self.i + 1] <= "\udfff":
                    out.append(f"(?:{ch(c)}{ch(s[self.i])})")
                    self.i += 1
                else:
                    out.append(ch(c))
                atom = True
        if self.open:
            raise RegexError("Unterminated group")
        return "".join(out)

    def group(self):
        s = self.s
        if s[self.i:self.i + 1] != "?":
            self.count += 1
            self.open.append(self.count)
            return "("
        for p in ("?:", "?=", "?!", "?<=", "?<!"):
            if s.startswith(p, self.i):
                self.i += len(p)
                self.open.append(0)
                return "(" + p
        m = re.compile(r"\?<([A-Za-z_$][\w$]*)>").match(s, self.i)
        if not m:
            raise RegexError("Invalid group")
        self.i = m.end()
        self.count += 1
        self.open.append(self.count)
        return "("

    def backref(self, n):
        # A group that has not matched yet backreferences the empty string
        return f"(?({n})\\{n}|)" if n in self.closed else "(?:)"

    def escape(self):
        s = self.s
        if self.i >= len(s):
            raise RegexError("\\ at end of pattern")
        c = s[self.i]
        if c in "bB":
            self.i += 1
            w = "[A-Za-z0-9_]"
            return f"(?:(?<={w})(?!{w})|(?<!{w})(?={w}))" if c == "b" else f"(?:(?<={w})(?={w})|(?<!{w})(?!{w}))"
        if c in CLASSES:
            self.i += 1
            return f"[{CLASSES[c]}]"
        if c in NEGATED:
            self.i += 1
            neg = f"[^{CLASSES[c.lower()]}]"
            return f"(?:{PAIR}|{neg})" if self.unicode else neg
        if c in "pP" and self.unicode:
            return f"[{self.prop()}]"
        if c == "k" and self.names:
            m = re.compile(r"k<([^>]*)>").match(s, self.i)
            if not m or m.group(1) not in self.names:
                raise RegexError("Invalid named reference")
            self.i = m.end()
            return self.backref(self.names[m.group(1)])
        if "1" <= c <= "9":
            m = re.compile(r"\d+").match(s, self.i)
            n = int(m.group())
            if n <= self.ngroups:
                self.i = m.end()
                return self.backref(n)
        u = self.char()
        return "".join(map(ch, u)) if len(u) == 1 else "(?:" + "".join(map(ch, u)) + ")"

    def prop(self):
        m = re.compile(r"([pP])\{([^}]*)\}").match(self.s, self.i)
        if not m:
            raise RegexError("Invalid property name")
        self.i = m.end()
        return prop_ranges(m.group(2), m.group(1) == "P")

    def char(self):
        """Character escape after the backslash, as code units."""
        s = self.s
        c = s[self.i]
        self.i += 1
        if c == "x" or c == "u":
            if c == "u" and self.unicode and s[self.i:self.i + 1] == "{":
                end = s.find("}", self.i)
                v = int(s[self.i + 1:end], 16)
                self.i = end + 1
                return to16(chr(v))
            n = 2 if c == "x" else 4
            h = s[self.i:self.i + n]
            if re.fullmatch(f"[0-9a-fA-F]{{{n}}}", h):
                self.i += n
                u = chr(int(h, 16))
                m = re.compile(r"\\u([dD][c-fC-F][0-9a-fA-F]{2})").match(s, self.i)
                if self.unicode and "\ud800" <= u <= "\udbff" and m:
                    self.i = m.end()
                    u += chr(int(m.group(1), 16))
                return u
            if self.unicode:
                raise RegexError("Invalid Unicode escape")
            return c
        if c == "c" and s[self.i:self.i + 1].isalpha():
            self.i += 1
            return chr(ord(s[self.i - 1]) & 31)
        if "0" <= c <= "7" and not self.unicode:
            m = re.compile(r"[0-3]?[0-7]{0,2}").match(s, self.i - 1)
            self.i = m.end()
            return chr(int(m.group(), 8))
        if c in CONTROL:
            return CONTROL[c]
        if self.unicode and c.isalnum():
            raise RegexError("Invalid escape")
        return c

    def klass(self):
        s = self.s
        neg = s[self.i:self.i + 1] == "^"
        if neg:
            self.i += 1
        parts, astral = [], []
        while True:
            if self.i >= len(s):
                raise RegexError("Unterminated character class")
            c = s[self.i]
            if c == "]":
                self.i += 1
                break
            item = self.class_atom(parts)
            if item is None:
                continue
            if s[self.i:self.i + 1] == "-" and s[self.i + 1:self.i + 2] not in ("]", ""):
                self.i += 1
                hi = self.class_atom(parts)
                if hi is None:
                    parts += [ch(item), "\\-"] if len(item) == 1 else []
                    continue
                lo_c, hi_c = codepoint(item), codepoint(hi)
                if hi_c < lo_c:
                    raise RegexError("Range out of order in character class")
                if hi_c <= 0xFFFF:
                    parts.append(f"{ch(chr(lo_c))}-{ch(chr(hi_c))}")
                else:
                    if lo_c <= 0xFFFF:
                        parts.append(f"{ch(chr(lo_c))}-\\uffff")
                        lo_c = 0x10000
                    astral += pair_ranges(lo_c, hi_c)
                continue
            if len(item) == 1:
                parts.append(ch(item))
            else:
                astral.append("".join(map(ch, item)))
        body = "".join(parts)
        if neg:
            if not body and not astral:
                return "(?s:.)"
            if self.unicode:
                guard = f"(?!{'|'.join(astral)})" if astral else ""
                one = f"[^{body}]" if body else "(?s:.)"
                return f"(?:{guard}(?:{PAIR}|{one}))"
            return f"[^{body}]"
        if astral:
            return f"(?:{'|'.join(astral + ([f'[{body}]'] if body else []))})"
        return f"[{body}]" if body else "(?!)"

    def class_atom(self, parts):
        """Next class member: its code units, or None if a set was appended to parts."""
        s = self.s
        c = s[self.i]
        self.i += 1
        if c != "\\":
            if self.unicode and "\ud800" <= c <= "\udbff" and "\udc00" <= s[self.i:self.i + 1] <= "\udfff":
                self.i += 1
                return c + s[self.i - 1]
            return c
        c = s[self.i:self.i + 1]
        if c in CLASSES and c:
            self.i += 1
            parts.append(CLASSES[c])
            return None
        if c in NEGATED and c:
            self.i += 1
            parts.append(NEGATED[c])
            return None
        if c and c in "pP" and self.unicode:
            parts.append(self.prop())
            return None
        if c == "b":
            self.i += 1
            return "\b"
        if c == "-":
            self.i += 1
            return "-"
        if not c:
            raise RegexError("\\ at end of pattern")
        return self.char()


def codepoint(u):
    return ord(u) if len(u) == 1 else 0x10000 + ((ord(u[0]) - 0xD800) << 10) + ord(u[1]) - 0xDC00


def pair_ranges(lo, hi):
    out = []
    a, b = to16(chr(lo)), to16(chr(hi))
    if a[0] == b[0]:
        return [f"{ch(a[0])}[{ch(a[1])}-{ch(b[1])}]"]
    out.append(f"{ch(a[0])}[{ch(a[1])}-\\udfff]")
    if ord(b[0]) - ord(a[0]) > 1:
        out.append(f"[{ch(chr(ord(a[0]) + 1))}-{ch(chr(ord(b[0]) - 1))}][\\udc00-\\udfff]")
    out.append(f"{ch(b[0])}[\\udc00-{ch(b[1])}]")
    return out


@functools.lru_cache(500)
def compile_regex(source, flags):
    """Returns (compiled pattern, {group name: index})."""
    if len(set(flags)) != len(flags) or set(flags) - set("dgimsuvy"):
        raise RegexError(f"Invalid flags supplied to RegExp constructor '{flags}'")
    t = Translator(source, flags)
    try:
        pattern = t.run()
        return re.compile(pattern, re.I if "i" in flags else 0), t.names
    except RegexError as e:
        raise RegexError(f"Invalid regular expression: /{source}/{flags}: {e}") from None
    except (re.error, RecursionError, OverflowError, ValueError) as e:
        raise RegexError(f"Invalid regular expression: /{source}/{flags}: {e}") from None
