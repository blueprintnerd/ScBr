"""Scanner and parser: JavaScript source text -> AST.

Strings are handled as UTF-16 code units everywhere in the engine, so astral
characters are stored as surrogate pairs (see to16/from16).
"""
import re


class JSSyntaxError(Exception):
    def __init__(self, msg, pos=0):
        super().__init__(msg)
        self.msg = msg
        self.pos = pos


def to16(s):
    """Python text -> UTF-16 code unit string."""
    if s.isascii() or max(s) <= "\uffff":
        return s
    return "".join(
        c if c <= "\uffff" else chr(0xD800 + ((ord(c) - 0x10000) >> 10)) + chr(0xDC00 + ((ord(c) - 0x10000) & 0x3FF))
        for c in s)


def from16(s):
    """UTF-16 code unit string -> Python text (lone surrogates are replaced)."""
    if s.isascii():
        return s
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


class Node:
    def __init__(self, type, pos, **kw):
        self.type = type
        self.pos = pos
        self.__dict__.update(kw)

    def __repr__(self):
        return f"{self.type}({', '.join(f'{k}={v!r}' for k, v in self.__dict__.items() if k not in ('type', 'pos'))})"


KEYWORDS = set("""break case catch class const continue debugger default delete do else export extends
false finally for function if import in instanceof new null return super switch this throw true try
typeof var void while with enum""".split())

ID_START = r"(?:[A-Za-z_$]|[^\x00-\x7f\s\u2028\u2029\ufeff]|\\u[0-9a-fA-F]{4}|\\u\{[0-9a-fA-F]+\})"
ID_PART = r"(?:[A-Za-z0-9_$]|[^\x00-\x7f\s\u2028\u2029\ufeff]|[\u200c\u200d]|\\u[0-9a-fA-F]{4}|\\u\{[0-9a-fA-F]+\})"
IDENT = ID_START + ID_PART + "*"

SKIP_RE = re.compile(r"(?:[\s\ufeff]+|//[^\n\r\u2028\u2029]*|/\*[\s\S]*?\*/)+")
TOKEN_RE = re.compile(rf"""
  (?P<id>{IDENT})
 |(?P<num>0[xX][0-9a-fA-F_]+n?|0[oO][0-7_]+n?|0[bB][01_]+n?
     |(?:[0-9][0-9_]*n)|(?:[0-9][0-9_]*\.?[0-9_]*|\.[0-9][0-9_]*)(?:[eE][+-]?[0-9_]+)?)
 |(?P<str>"(?:[^"\\\n\r]|\\(?:\r\n|[\s\S]))*"|'(?:[^'\\\n\r]|\\(?:\r\n|[\s\S]))*')
 |(?P<priv>\#{IDENT})
 |(?P<punc>>>>=|\.\.\.|===|!==|\*\*=|<<=|>>=|>>>|&&=|\|\|=|\?\?=|=>|==|!=|<=|>=|&&|\|\||\?\?|\?\.(?![0-9])
     |\+\+|--|\+=|-=|\*=|/=|%=|&=|\|=|\^=|<<|>>|\*\*|[{{}}()\[\];,<>+\-*/%&|^!~?:=.@])
 |(?P<tick>`)
""", re.X)
REGEX_RE = re.compile(r"/((?:[^/\\\[\n\r]|\\[^\n\r]|\[(?:[^\]\\\n\r]|\\[^\n\r])*\])+)/([A-Za-z]*)")
TPL_RE = re.compile(r"((?:[^`\\$]|\\[\s\S]|\$(?!\{))*)(`|\$\{)")
ESC_RE = re.compile(r"\\(\r\n|u\{([0-9a-fA-F]+)\}|u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2})|([0-7]{1,3})|[\s\S])")
SIMPLE_ESC = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v",
              "\n": "", "\r": "", "\r\n": "", "\u2028": "", "\u2029": ""}


class BadEscape(Exception):
    pass


def _esc(m):
    g = m.group(1)
    if m.group(2):
        n = int(m.group(2), 16)
        if n > 0x10FFFF:
            raise BadEscape
        return to16(chr(n))
    if m.group(3) or m.group(4):
        return chr(int(m.group(3) or m.group(4), 16))
    if m.group(5):
        o = m.group(5)
        if int(o, 8) > 255:
            return chr(int(o[:2], 8)) + o[2:]
        return chr(int(o, 8))
    if g in ("u", "x"):
        raise BadEscape
    return SIMPLE_ESC.get(g, g)


def unescape(s):
    return ESC_RE.sub(_esc, s) if "\\" in s else s


BINARY = {"??": 1, "||": 2, "&&": 3, "|": 4, "^": 5, "&": 6, "==": 7, "!=": 7, "===": 7, "!==": 7,
          "<": 8, ">": 8, "<=": 8, ">=": 8, "instanceof": 8, "in": 8, "<<": 9, ">>": 9, ">>>": 9,
          "+": 10, "-": 10, "*": 11, "/": 11, "%": 11, "**": 12}
ASSIGN = {"=", "+=", "-=", "*=", "/=", "%=", "**=", "<<=", ">>=", ">>>=", "&=", "|=", "^=", "&&=", "||=", "??="}


class Parser:
    def __init__(self, src):
        self.src = src
        self.end = 0        # end of the previous token
        self.at = 0         # scan position
        self.in_fn = self.in_gen = self.in_async = False
        self.strict = False
        self.no_in = False
        self.cover = []     # positions of `{a = 1}` shorthands not yet turned into patterns
        if src.startswith("#!"):
            m = re.search(r"[\n\r]|$", src)
            self.at = m.start()
        self.next()

    # --- scanner ---------------------------------------------------------
    def error(self, msg=None, pos=None):
        if msg is None:
            if self.k == "eof":
                msg = "Unexpected end of input"
            elif self.k == "id":
                msg = f"Unexpected identifier '{self.v}'"
            elif self.k in ("num", "big"):
                msg = "Unexpected number"
            elif self.k == "str":
                msg = "Unexpected string"
            else:
                msg = f"Unexpected token '{self.k}'"
        raise JSSyntaxError(msg, self.p if pos is None else pos)

    def next(self):
        """Advance one token. k = kind (punctuators/keywords are their own kind), v = value."""
        self.end = self.at
        src = self.src
        m = SKIP_RE.match(src, self.at)
        self.nl = False
        if m:
            self.at = m.end()
            self.nl = re.search(r"[\n\r\u2028\u2029]", m.group()) is not None
        self.p = self.at
        if self.at >= len(src):
            self.k, self.v = "eof", None
            return
        m = TOKEN_RE.match(src, self.at)
        if not m:
            c = src[self.at]
            self.k = c
            self.error("Invalid or unexpected token")
        self.at = m.end()
        kind, text = m.lastgroup, m.group()
        self.escaped = False
        if kind == "punc":
            self.k = self.v = text
        elif kind == "id":
            if "\\" in text:
                text = unescape(text)
                self.escaped = True
                self.k = "id"
            else:
                self.k = text if text in KEYWORDS else "id"
            self.v = text
        elif kind == "num":
            self.number(text)
        elif kind == "str":
            self.k = "str"
            try:
                self.v = unescape(text[1:-1])
            except BadEscape:
                self.error("Invalid Unicode escape sequence")
        elif kind == "priv":
            self.k, self.v = "priv", text
        else:
            self.k = self.v = "`"

    def number(self, text):
        if re.match(ID_PART, self.src[self.at:self.at + 1] or " "):
            self.error("Invalid or unexpected token")
        if text.endswith("_") or "__" in text:
            self.error("Numeric separators are not allowed at the end of numeric literals")
        t = text.replace("_", "")
        big = t.endswith("n")
        if big:
            t = t[:-1]
        if t[:2].lower() in ("0x", "0o", "0b"):
            n = int(t, 0)
        elif re.fullmatch(r"0[0-7]+", t):
            if self.strict:
                self.error("Octal literals are not allowed in strict mode.")
            n = int(t, 8)
        elif big:
            n = int(t)
        else:
            n = float(t)
        self.k, self.v = ("big", n) if big else ("num", bigfloat(n))

    def template(self):
        """Current token is ` ; reads the whole template. Returns (cooked, raw, exprs)."""
        cooked, raws, exprs = [], [], []
        while True:
            m = TPL_RE.match(self.src, self.at)
            if not m:
                self.error("Unterminated template literal")
            raw = m.group(1).replace("\r\n", "\n").replace("\r", "\n")
            raws.append(raw)
            try:
                cooked.append(unescape(raw))
            except BadEscape:
                cooked.append(None)
            self.at = m.end()
            if m.group(2) == "`":
                break
            self.next()
            exprs.append(self.expression())
            if self.k != "}":
                self.error()
        self.next()
        return cooked, raws, exprs

    # --- helpers -----------------------------------------------------------
    def eat(self, k):
        if self.k == k:
            self.next()
            return True
        return False

    def expect(self, k):
        if self.k != k:
            self.error()
        self.next()

    def isid(self, v):
        return self.k == "id" and self.v == v and not self.escaped

    def semicolon(self):
        if self.k == ";":
            self.next()
        elif self.k != "}" and self.k != "eof" and not self.nl:
            self.error()

    def peek(self):
        """(kind, value, newline_before) of the token after the current one."""
        saved = self.k, self.v, self.p, self.at, self.end, self.nl, self.escaped
        try:
            self.next()
            return self.k, self.v, self.nl
        except JSSyntaxError:
            return "?", None, False
        finally:
            self.k, self.v, self.p, self.at, self.end, self.nl, self.escaped = saved

    def ident(self):
        if self.k != "id":
            self.error()
        name = self.v
        if (name == "yield" and (self.in_gen or self.strict)) or (name == "await" and self.in_async):
            self.error("Unexpected reserved word")
        if self.strict and name in ("let", "static", "implements", "interface", "package",
                                    "private", "protected", "public"):
            self.error("Unexpected strict mode reserved word")
        n = Node("Id", self.p, name=name)
        self.next()
        return n

    # --- statements ----------------------------------------------------------
    def program(self):
        body = self.body("eof")
        return Node("Fn", 0, name="", params=[], body=body, kind="script", arrow=False, gen=False,
                    is_async=False, strict=self.strict, start=0, stop=len(self.src), expr=False)

    def body(self, stop):
        """Statement list with directive prologue."""
        out = []
        prologue = True
        while self.k != stop:
            if prologue:
                raw = self.src[self.p + 1:self.at - 1]
                isstr = self.k == "str"
                s = self.statement(True)
                if isstr and s.type == "Expr" and s.e.type == "Str":
                    if raw == "use strict":
                        self.strict = True
                else:
                    prologue = False
                out.append(s)
            else:
                out.append(self.statement(True))
        return out

    def block(self):
        p = self.p
        self.expect("{")
        out = []
        while self.k != "}":
            out.append(self.statement(True))
        self.next()
        return Node("Block", p, body=out)

    def statement(self, decl=False):
        k, p = self.k, self.p
        m = getattr(self, "s_" + k, None) if k in KEYWORDS else None
        if m:
            if not decl and k in ("class", "const"):
                self.error()
            return m()
        if k == "{":
            return self.block()
        if k == ";":
            self.next()
            return Node("Empty", p)
        if k == "id" and not self.escaped:
            if self.v == "let":
                nk, nv, nl = self.peek()
                if nk in ("id", "[", "{"):
                    return self.declaration("let")
            elif self.v == "async":
                nk, nv, nl = self.peek()
                if nk == "function" and not nl:
                    return self.function(True)
        if k == "id":
            nk, _, _ = self.peek()
            if nk == ":":
                name = self.ident().name
                self.next()
                return Node("Label", p, name=name, body=self.statement())
        e = self.expression()
        self.semicolon()
        return Node("Expr", p, e=e)

    def s_var(self):
        return self.declaration("var")

    def s_const(self):
        return self.declaration("const")

    def declaration(self, kind, in_for=False):
        p = self.p
        self.next()
        decls = []
        while True:
            dp = self.p
            t = self.binding()
            init = None
            if self.eat("="):
                init = self.assignment()
                name_fn(init, t)
            elif not (in_for and (self.k == "in" or self.isid("of"))):
                if kind == "const" or t.type != "Id":
                    self.error("Missing initializer in " + ("const" if kind == "const" else "destructuring")
                               + " declaration")
            decls.append(Node("Decl", dp, target=t, init=init))
            if not self.eat(","):
                break
        if not in_for:
            self.semicolon()
        return Node("Var", p, kind=kind, decls=decls)

    def binding(self):
        """BindingIdentifier or destructuring pattern."""
        if self.k in ("[", "{"):
            ncover = len(self.cover)
            t = self.pattern(self.primary(), True)
            del self.cover[ncover:]
            return t
        return self.ident()

    def binding_default(self):
        p = self.p
        t = self.binding()
        if self.eat("="):
            old, self.no_in = self.no_in, False
            d = self.assignment()
            self.no_in = old
            name_fn(d, t)
            return Node("AsgPat", p, target=t, default=d)
        return t

    def s_function(self):
        return self.function(True)

    def s_class(self):
        return self.klass(True)

    def s_if(self):
        p = self.p
        self.next()
        self.expect("(")
        test = self.expression()
        self.expect(")")
        a = self.statement()
        b = self.statement() if self.eat("else") else None
        return Node("If", p, test=test, a=a, b=b)

    def s_for(self):
        p = self.p
        self.next()
        aw = False
        if self.isid("await"):
            aw = True
            self.next()
        self.expect("(")
        init = None
        self.no_in = True
        if self.k in ("var", "const") or (self.isid("let") and self.peek()[0] in ("id", "[", "{")):
            init = self.declaration(self.v, True)
        elif self.k != ";":
            ncover = len(self.cover)
            init = self.expression()
            if self.k == "in" or self.isid("of"):
                init = self.pattern(init)
                del self.cover[ncover:]
        self.no_in = False
        if init is not None and (self.k == "in" or self.isid("of")):
            kind = "ForOf" if self.k == "id" else "ForIn"
            self.next()
            right = self.assignment() if kind == "ForOf" else self.expression()
            self.expect(")")
            return Node(kind, p, left=init, right=right, body=self.statement(), aw=aw)
        self.expect(";")
        test = None if self.k == ";" else self.expression()
        self.expect(";")
        update = None if self.k == ")" else self.expression()
        self.expect(")")
        return Node("For", p, init=init, test=test, update=update, body=self.statement())

    def s_while(self):
        p = self.p
        self.next()
        self.expect("(")
        test = self.expression()
        self.expect(")")
        return Node("While", p, test=test, body=self.statement())

    def s_do(self):
        p = self.p
        self.next()
        body = self.statement()
        self.expect("while")
        self.expect("(")
        test = self.expression()
        self.expect(")")
        self.eat(";")
        return Node("DoWhile", p, test=test, body=body)

    def jump(self, type):
        p = self.p
        self.next()
        label = None
        if self.k == "id" and not self.nl:
            label = self.ident().name
        self.semicolon()
        return Node(type, p, label=label)

    def s_break(self):
        return self.jump("Break")

    def s_continue(self):
        return self.jump("Continue")

    def s_return(self):
        p = self.p
        if not self.in_fn:
            self.error("Illegal return statement")
        self.next()
        e = None
        if self.k not in (";", "}", "eof") and not self.nl:
            e = self.expression()
        self.semicolon()
        return Node("Return", p, e=e)

    def s_throw(self):
        p = self.p
        self.next()
        if self.nl:
            self.error("Illegal newline after throw")
        e = self.expression()
        self.semicolon()
        return Node("Throw", p, e=e)

    def s_try(self):
        p = self.p
        self.next()
        body = self.block()
        param = handler = final = None
        if self.eat("catch"):
            if self.eat("("):
                param = self.binding()
                self.expect(")")
            handler = self.block()
        if self.eat("finally"):
            final = self.block()
        if handler is None and final is None:
            self.error("Missing catch or finally after try")
        return Node("Try", p, body=body, param=param, handler=handler, final=final)

    def s_switch(self):
        p = self.p
        self.next()
        self.expect("(")
        disc = self.expression()
        self.expect(")")
        self.expect("{")
        cases = []
        while not self.eat("}"):
            cp = self.p
            if self.eat("default"):
                test = None
            else:
                self.expect("case")
                test = self.expression()
            self.expect(":")
            body = []
            while self.k not in ("case", "default", "}"):
                body.append(self.statement(True))
            cases.append(Node("Case", cp, test=test, body=body))
        return Node("Switch", p, disc=disc, cases=cases)

    def s_debugger(self):
        p = self.p
        self.next()
        self.semicolon()
        return Node("Empty", p)

    def s_with(self):
        self.error("'with' statements are not supported by this engine")

    def s_import(self):
        self.error("Cannot use import statement outside a module")

    def s_export(self):
        self.error("Unexpected token 'export'")

    # --- functions and classes -------------------------------------------------
    def function(self, decl=False):
        p = self.p
        is_async = False
        if self.k == "id":      # async
            is_async = True
            self.next()
        self.expect("function")
        gen = self.eat("*")
        name = ""
        if self.k == "id":
            saved = self.in_gen, self.in_async
            if not decl:
                self.in_gen, self.in_async = gen, is_async
            name = self.ident().name
            self.in_gen, self.in_async = saved
        elif decl:
            self.error()
        return self.function_rest(p, "FnDecl" if decl else "Fn", name, "function", gen, is_async)

    def function_rest(self, p, type, name, kind, gen=False, is_async=False):
        saved = self.in_fn, self.in_gen, self.in_async, self.strict, self.no_in
        self.in_fn, self.in_gen, self.in_async, self.no_in = True, gen, is_async, False
        params = self.params()
        self.expect("{")
        body = self.body("}")
        strict = self.strict
        self.in_fn, self.in_gen, self.in_async, self.strict, self.no_in = saved
        stop = self.at
        self.next()
        return Node(type, p, name=name, params=params, body=body, kind=kind, arrow=False, gen=gen,
                    is_async=is_async, strict=strict, start=p, stop=stop, expr=False)

    def params(self):
        self.expect("(")
        out = []
        while self.k != ")":
            p = self.p
            if self.eat("..."):
                out.append(Node("Rest", p, target=self.binding()))
                if self.k != ")":
                    self.error("Rest parameter must be last formal parameter")
                break
            out.append(self.binding_default())
            if self.k != ")":
                self.expect(",")
        self.next()
        return out

    def arrow(self, p, params, is_async):
        if self.nl:
            self.error()
        self.expect("=>")
        saved = self.in_fn, self.in_gen, self.in_async, self.strict
        self.in_fn, self.in_gen, self.in_async = True, False, is_async
        expr = self.k != "{"
        if expr:
            e = self.assignment()
            body = [Node("Return", e.pos, e=e)]
            stop = self.end
            strict = self.strict
            self.in_fn, self.in_gen, self.in_async, self.strict = saved
        else:
            old_in, self.no_in = self.no_in, False
            self.next()
            body = self.body("}")
            stop = self.at
            strict = self.strict
            self.in_fn, self.in_gen, self.in_async, self.strict = saved
            self.no_in = old_in
            self.next()
        return Node("Fn", p, name="", params=params, body=body, kind="arrow", arrow=True, gen=False,
                    is_async=is_async, strict=strict, start=p, stop=stop, expr=expr)

    def klass(self, decl=False):
        p = self.p
        self.next()
        saved_strict, self.strict = self.strict, True
        name = ""
        if self.k == "id":
            name = self.ident().name
        elif decl:
            self.error()
        sup = self.lhs() if self.eat("extends") else None
        self.expect("{")
        members = []
        ctor = None
        while self.k != "}":
            if self.eat(";"):
                continue
            m = self.member()
            if m.kind == "method" and not m.static and not m.computed and m.key == "constructor":
                if ctor:
                    self.error("A class may only have one constructor")
                ctor = m.value
                ctor.kind = "derived" if sup else "base"
                ctor.name = name
            else:
                members.append(m)
        stop = self.at
        self.strict = saved_strict
        self.next()
        return Node("ClassDecl" if decl else "Class", p, name=name, sup=sup, members=members, ctor=ctor,
                    start=p, stop=stop)

    def member(self):
        p = self.p
        static = False
        if self.isid("static") and self.peek()[0] not in ("(", "=", ";", "}"):
            static = True
            self.next()
            if self.k == "{":
                saved = self.in_fn, self.in_gen, self.in_async
                self.in_fn, self.in_gen, self.in_async = False, False, False
                b = self.block()
                self.in_fn, self.in_gen, self.in_async = saved
                return Node("Member", p, static=True, kind="block", key=None, computed=False, value=b)
        kind, gen, is_async = self.modifiers()
        key, computed = self.prop_name(True)
        if kind == "init":
            if self.k == "(":
                kind = "method"
            else:
                value = None
                if self.eat("="):
                    saved = self.in_fn, self.in_gen, self.in_async
                    self.in_fn, self.in_gen, self.in_async = True, False, False
                    value = self.assignment()
                    self.in_fn, self.in_gen, self.in_async = saved
                    if not computed:
                        name_fn(value, key.name if isinstance(key, Node) else key)
                self.semicolon()
                return Node("Member", p, static=static, kind="field", key=key, computed=computed, value=value)
        fname = "" if computed else key.name if isinstance(key, Node) else prop_text(key)
        fn = self.function_rest(p, "Fn", fname, "method", gen, is_async)
        fn.noself = True
        return Node("Member", p, static=static, kind=kind, key=key, computed=computed, value=fn)

    def modifiers(self):
        """get/set/async/* prefixes. Returns (kind, generator, async)."""
        kind, gen, is_async = "init", False, False
        if self.k == "id" and self.v in ("get", "set", "async") and not self.escaped:
            nk, _, nl = self.peek()
            if nk not in ("(", ",", "}", ":", "=", ";", "eof") and not (nl and self.v == "async"):
                if self.v == "async":
                    is_async = True
                    kind = "method"
                else:
                    kind = self.v
                self.next()
        if self.k == "*":
            gen = True
            kind = "method"
            self.next()
        return kind, gen, is_async

    def prop_name(self, private=False):
        """Returns (key, computed). Key is str, Node (computed) or Priv node."""
        if self.k == "[":
            self.next()
            old, self.no_in = self.no_in, False
            e = self.assignment()
            self.no_in = old
            self.expect("]")
            return e, True
        if self.k == "priv" and private:
            n = Node("Priv", self.p, name=self.v)
            self.next()
            return n, False
        if self.k in ("num", "str", "big"):
            v = self.v
        elif self.k == "id" or self.k in KEYWORDS:
            v = self.v
        else:
            self.error()
        self.next()
        return prop_text(v), False

    # --- expressions --------------------------------------------------------------
    def expression(self):
        p = self.p
        e = self.assignment()
        if self.k == ",":
            items = [e]
            while self.eat(","):
                items.append(self.assignment())
            return Node("Seq", p, items=items)
        return e

    def assignment(self):
        p = self.p
        if self.k == "id":
            if self.v == "yield" and self.in_gen:
                return self.yield_()
            if self.v == "async" and not self.escaped:
                nk, nv, nl = self.peek()
                if nk == "id" and not nl:
                    self.next()
                    param = self.ident()
                    return self.arrow(p, [param], True)
        ncover = len(self.cover)
        left = self.conditional()
        if left.type == "ArrowHead":
            del self.cover[ncover:]
            return self.arrow(p, [self.pattern(x, True) for x in left.items], left.is_async)
        if self.k == "=>" and left.type == "Id" and not getattr(left, "paren", False):
            return self.arrow(p, [left], False)
        if self.k in ASSIGN:
            op = self.k
            if op == "=":
                left = self.pattern(left)
                del self.cover[ncover:]
            elif left.type not in ("Id", "Mem"):
                self.error("Invalid left-hand side in assignment")
            if self.strict and left.type == "Id" and left.name in ("eval", "arguments"):
                self.error("Unexpected eval or arguments in strict mode")
            self.next()
            right = self.assignment()
            if op in ("=", "&&=", "||=", "??="):
                name_fn(right, left)
            return Node("Asg", p, op=op, target=left, value=right)
        if len(self.cover) > ncover and self.k not in (",", ")", "]", "}", "in") and not self.isid("of"):
            self.error("Invalid shorthand property initializer", self.cover[-1])
        return left

    def yield_(self):
        p = self.p
        self.next()
        if self.nl or self.k in (")", "]", "}", ",", ";", ":", "eof", "in"):
            return Node("Yield", p, arg=None, star=False)
        star = self.eat("*")
        return Node("Yield", p, arg=self.assignment(), star=star)

    def conditional(self):
        p = self.p
        test = self.binary(0)
        if self.k == "?":
            self.next()
            old, self.no_in = self.no_in, False
            a = self.assignment()
            self.no_in = old
            self.expect(":")
            return Node("Cond", p, test=test, a=a, b=self.assignment())
        return test

    def binary(self, minprec):
        p = self.p
        if self.k == "priv":
            left = Node("Priv", p, name=self.v)
            self.next()
            if self.k != "in":
                self.error()
        else:
            left = self.unary()
        while True:
            op = self.k
            prec = BINARY.get(op)
            if prec is None or prec <= minprec or (op == "in" and self.no_in):
                return left
            if op == "**" and left.type in ("Un", "Await") and not getattr(left, "paren", False):
                self.error("Unary operator used immediately before exponentiation expression. "
                           "Parenthesis must be used to disambiguate operator precedence")
            self.next()
            right = self.binary(prec - 1 if op == "**" else prec)
            if op in ("&&", "||", "??"):
                for x in (left, right):
                    if x.type == "Log" and not getattr(x, "paren", False) and (op == "??") != (x.op == "??"):
                        self.error()
                left = Node("Log", p, op=op, a=left, b=right)
            else:
                left = Node("Bin", p, op=op, a=left, b=right)

    def unary(self):
        k, p = self.k, self.p
        if k in ("!", "-", "+", "~", "typeof", "void", "delete"):
            self.next()
            a = self.unary()
            if k == "delete" and self.strict and a.type == "Id":
                self.error("Delete of an unqualified identifier in strict mode.")
            return Node("Un", p, op=k, a=a)
        if k in ("++", "--"):
            self.next()
            a = self.unary()
            if a.type not in ("Id", "Mem"):
                self.error("Invalid left-hand side expression in prefix operation")
            return Node("Upd", p, op=k, prefix=True, a=a)
        if k == "id" and self.v == "await" and self.in_async:
            self.next()
            return Node("Await", p, e=self.unary())
        e = self.lhs()
        if self.k in ("++", "--") and not self.nl:
            if e.type not in ("Id", "Mem"):
                self.error("Invalid left-hand side expression in postfix operation")
            e = Node("Upd", p, op=self.k, prefix=False, a=e)
            self.next()
        return e

    def args(self):
        self.expect("(")
        old, self.no_in = self.no_in, False
        out = []
        while self.k != ")":
            p = self.p
            if self.eat("..."):
                out.append(Node("Spread", p, e=self.assignment()))
            else:
                out.append(self.assignment())
            if self.k != ")":
                self.expect(",")
        self.no_in = old
        self.next()
        return out

    def lhs(self, call=True):
        p = self.p
        chain = False
        if self.k == "new":
            e = self.new()
        elif self.k == "super":
            self.next()
            if self.k not in ("(", ".", "["):
                self.error("'super' keyword unexpected here")
            e = Node("Super", p)
        elif self.k == "import":
            self.error("import is not supported by this engine")
        else:
            maybe_async = self.isid("async")
            e = self.primary()
            if e.type == "ArrowHead":
                return e
            if maybe_async and e.type == "Id" and self.k == "(" and not self.nl and call:
                items = self.arrow_items()
                if self.k == "=>" and not self.nl:
                    return Node("ArrowHead", p, items=items, is_async=True)
                e = Node("Call", p, f=e, args=[Node("Spread", x.pos, e=x.target) if x.type == "Rest" else x
                                               for x in items], opt=False)
        while True:
            k = self.k
            pos = self.p
            if k == ".":
                self.next()
                e = Node("Mem", pos, o=e, k=self.member_name(), computed=False, opt=False)
            elif k == "?.":
                if not call:
                    self.error("Invalid optional chain from new expression")
                chain = True
                self.next()
                if self.k == "(":
                    e = Node("Call", pos, f=e, args=self.args(), opt=True)
                elif self.k == "[":
                    e = self.index(e, pos, True)
                else:
                    e = Node("Mem", pos, o=e, k=self.member_name(), computed=False, opt=True)
            elif k == "[":
                e = self.index(e, pos, False)
            elif k == "(" and call:
                e = Node("Call", p, f=e, args=self.args(), opt=False)
            elif k == "`":
                if chain:
                    self.error("Invalid tagged template on optional chain")
                cooked, raws, exprs = self.template()
                e = Node("Tagged", p, tag=e, cooked=cooked, raws=raws, exprs=exprs)
            else:
                return Node("Chain", p, e=e) if chain else e

    def member_name(self):
        if self.k == "priv":
            n = Node("Priv", self.p, name=self.v)
            self.next()
            return n
        if self.k != "id" and self.k not in KEYWORDS:
            self.error()
        v = self.v
        self.next()
        return v

    def index(self, o, pos, opt):
        self.next()
        old, self.no_in = self.no_in, False
        k = self.expression()
        self.no_in = old
        self.expect("]")
        if k.type == "Str":
            return Node("Mem", pos, o=o, k=k.v, computed=False, opt=opt)
        return Node("Mem", pos, o=o, k=k, computed=True, opt=opt)

    def new(self):
        p = self.p
        self.next()
        if self.eat("."):
            if not self.isid("target") or not self.in_fn:
                self.error()
            self.next()
            return Node("NewTarget", p)
        f = self.lhs(False)
        return Node("New", p, f=f, args=self.args() if self.k == "(" else [])

    def arrow_items(self):
        """`( ... )` contents that could be arrow parameters or call arguments."""
        self.expect("(")
        old, self.no_in = self.no_in, False
        items = []
        while self.k != ")":
            p = self.p
            if self.eat("..."):
                items.append(Node("Rest", p, target=self.assignment()))
            else:
                items.append(self.assignment())
            if self.k != ")":
                self.expect(",")
        self.no_in = old
        self.next()
        return items

    def primary(self):
        k, p = self.k, self.p
        if k == "id":
            if self.v == "async" and not self.escaped:
                nk, _, nl = self.peek()
                if nk == "function" and not nl:
                    return self.function()
            return self.ident()
        if k == "num":
            n = Node("Num", p, v=self.v)
        elif k == "str":
            n = Node("Str", p, v=self.v)
        elif k == "big":
            n = Node("Big", p, v=self.v)
        elif k == "true" or k == "false":
            n = Node("Bool", p, v=k == "true")
        elif k == "null":
            n = Node("Null", p)
        elif k == "this":
            n = Node("This", p)
        elif k == "(":
            return self.paren()
        elif k == "[":
            return self.array()
        elif k == "{":
            return self.object()
        elif k == "function":
            return self.function()
        elif k == "class":
            return self.klass()
        elif k == "`":
            cooked, raws, exprs = self.template()
            if None in cooked:
                self.error("Invalid escape sequence in template", p)
            return Node("Tpl", p, cooked=cooked, exprs=exprs)
        elif k in ("/", "/="):
            m = REGEX_RE.match(self.src, p)
            if not m:
                self.error("Invalid regular expression: missing /")
            self.at = m.end()
            n = Node("Regex", p, pattern=m.group(1), flags=m.group(2))
        else:
            self.error()
        self.next()
        return n

    def paren(self):
        p = self.p
        items = self.arrow_items()
        if self.k == "=>" and not self.nl:
            return Node("ArrowHead", p, items=items, is_async=False)
        if not items or items[-1].type == "Rest":
            self.error()
        e = items[0] if len(items) == 1 else Node("Seq", p, items=items)
        e.paren = True
        return e

    def array(self):
        p = self.p
        self.next()
        old, self.no_in = self.no_in, False
        items = []
        while self.k != "]":
            q = self.p
            if self.eat(","):
                items.append(None)
                continue
            if self.eat("..."):
                items.append(Node("Spread", q, e=self.assignment()))
            else:
                items.append(self.assignment())
            if self.k != "]":
                self.expect(",")
        self.no_in = old
        self.next()
        return Node("Arr", p, items=items)

    def object(self):
        p = self.p
        self.next()
        old, self.no_in = self.no_in, False
        props = []
        while self.k != "}":
            q = self.p
            if self.eat("..."):
                props.append(Node("Prop", q, kind="spread", key=None, computed=False, value=self.assignment(),
                                  short=False))
            else:
                props.append(self.property())
            if self.k != "}":
                self.expect(",")
        self.no_in = old
        self.next()
        return Node("Obj", p, props=props)

    def property(self):
        p = self.p
        kind, gen, is_async = self.modifiers()
        k0, tokv = self.k, self.v
        escaped = self.escaped
        key, computed = self.prop_name()
        if kind == "init":
            if self.k == "(":
                kind = "method"
            elif self.eat(":"):
                v = self.assignment()
                if not computed:
                    name_fn(v, key)
                return Node("Prop", p, kind="init", key=key, computed=computed, value=v, short=False)
            else:
                if k0 != "id" or (tokv == "await" and self.in_async) or (tokv == "yield" and self.in_gen) or \
                        (escaped and tokv in KEYWORDS):
                    self.error()
                v = Node("Id", p, name=key)
                if self.k == "=":
                    self.cover.append(self.p)
                    self.next()
                    d = self.assignment()
                    name_fn(d, key)
                    v = Node("AsgPat", p, target=v, default=d)
                return Node("Prop", p, kind="init", key=key, computed=False, value=v, short=True)
        fn = self.function_rest(p, "Fn", "" if computed else key, "method", gen, is_async)
        fn.noself = True
        return Node("Prop", p, kind=kind, key=key, computed=computed, value=fn, short=False)

    # --- expression -> assignment pattern -------------------------------------------
    def pattern(self, e, binding=False):
        t = e.type
        if t in ("ObjPat", "ArrPat", "AsgPat"):
            if t == "AsgPat":
                e.target = self.pattern(e.target, binding)
            return e
        if t == "Id":
            if binding and getattr(e, "paren", False):
                self.error("Invalid destructuring assignment target", e.pos)
            return e
        if t == "Mem" and not binding:
            return e
        if t == "Rest":
            return Node("Rest", e.pos, target=self.pattern(e.target, binding))
        if getattr(e, "paren", False) and t in ("Arr", "Obj"):
            self.error("Invalid destructuring assignment target", e.pos)
        if t == "Asg" and e.op == "=":
            return Node("AsgPat", e.pos, target=self.pattern(e.target, binding), default=e.value)
        if t == "Arr":
            items = []
            for i, x in enumerate(e.items):
                if x is None:
                    items.append(None)
                elif x.type == "Spread":
                    if i != len(e.items) - 1:
                        self.error("Rest element must be last element", x.pos)
                    items.append(Node("Rest", x.pos, target=self.pattern(x.e, binding)))
                else:
                    items.append(self.pattern(x, binding))
            return Node("ArrPat", e.pos, items=items)
        if t == "Obj":
            props, rest = [], None
            for x in e.props:
                if x.kind == "spread":
                    rest = self.pattern(x.value, binding)
                elif x.kind == "init":
                    props.append(Node("PatProp", x.pos, key=x.key, computed=x.computed,
                                      target=self.pattern(x.value, binding)))
                else:
                    self.error("Invalid destructuring assignment target", x.pos)
            return Node("ObjPat", e.pos, props=props, rest=rest)
        self.error("Invalid destructuring assignment target" if binding else
                   "Invalid left-hand side in assignment", e.pos)


def bigfloat(n):
    try:
        return float(n)
    except OverflowError:
        return float("inf")


def prop_text(v):
    if isinstance(v, str):
        return v
    if isinstance(v, int):
        return str(v)
    from .numconv import num_to_str
    return num_to_str(v)


def name_fn(value, target):
    """Anonymous functions take the name of what they are assigned to."""
    if value.type in ("Fn", "Class") and not value.name and not getattr(value, "paren", False):
        name = target if isinstance(target, str) else target.name if target.type in ("Id", "Priv") else None
        if name:
            value.hint = name


def parse(src):
    p = Parser(src)
    try:
        tree = p.program()
    except RecursionError:
        raise JSSyntaxError("Source is nested too deeply", p.p) from None
    if p.cover:
        p.error("Invalid shorthand property initializer", p.cover[0])
    return tree
