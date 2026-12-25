"""Code generator: analyzed AST -> Python source.

Each JavaScript function becomes a Python function `def _fN(this, a, b, *_)`.
The names it calls (getn, add, callm, ...) are the helpers in runtime.py.
Labels, switch and fallthrough are lowered to Python loops: a jump that has to
cross an inner loop stores a target number in `_j` and breaks its way out.
"""
from .parser import JSSyntaxError, Node
from .scopes import Analyzer, mangle, static_type

BINOPS = {"+": "add", "-": "sub", "*": "mul", "/": "div", "%": "mod", "**": "pow_", "|": "bor", "&": "band",
          "^": "bxor", "<<": "shl", ">>": "shr", ">>>": "ushr", "==": "eq", "===": "seq", "<": "lt", ">": "gt",
          "<=": "le", ">=": "ge", "in": "in_", "instanceof": "instanceof"}
NATIVE = {"+", "-", "*", "<", ">", "<=", ">="}


class Info:
    """Static facts about a function, shared by all closures created from it."""
    __slots__ = ("name", "length", "kind", "strict", "uses_nt", "src", "start", "stop", "gen", "is_async")


class Loop:
    """A Python loop that JS jumps may target."""
    def __init__(self, labels, breaks, continues, update=None, once=False):
        self.labels = labels
        self.breaks = breaks            # target of unlabelled break
        self.continues = continues      # target of continue
        self.update = update            # emits code to run before `continue`
        self.once = once                # runs one time; `continue` leaves it with a break
        self.pending = {}               # jump id -> (target loop, is_continue)


class Fn:
    def __init__(self, node):
        self.node = node
        self.lines = []
        self.defs = []
        self.indent = 1
        self.temps = 0
        self.loops = []
        self.jumps = 0
        self.guards = []


class Compiler:
    def __init__(self, tree, src, names, lexicals, prefix):
        self.src = src
        self.names = names
        self.lexicals = lexicals    # script-level let/const known from earlier scripts: name -> kind
        self.prefix = prefix        # makes constant names unique per script
        self.consts = {}
        self.fnames = {}            # python function -> JS name, for stack traces
        self.privs = []
        self.n = 0
        self.tree = tree
        self.an = Analyzer(names)

    def compile(self):
        self.an.script(self.tree)
        top = self.tree.info.scope.names
        for name, b in top.items():
            if name in self.lexicals:
                raise JSSyntaxError(f"Identifier '{name}' has already been declared", 0)
        for name, _, pos in self.tree.vars:
            if name in self.lexicals:
                raise JSSyntaxError(f"Identifier '{name}' has already been declared", pos)
        lines = self.emit_function(self.tree, "main", 0)
        self.lexicals.update((name, b.kind) for name, b in top.items())
        text, positions = [], []
        for indent, s, pos in lines:
            text.append(" " * indent + s)
            positions.append(pos)
        return "\n".join(text) + "\n", positions

    # --- output helpers -----------------------------------------------------
    def out(self, s):
        self.f.lines.append((self.f.indent, s, self.pos))

    def temp(self):
        self.f.temps += 1
        return f"t{self.f.temps}"

    def const(self, value):
        self.n += 1
        name = f"I_{self.prefix}_{self.n}"
        self.consts[name] = value
        return name

    # --- functions --------------------------------------------------------------
    def emit_function(self, node, pyname, indent):
        """Returns the lines of the def (and of any factory around it)."""
        info = node.info
        saved = getattr(self, "f", None), getattr(self, "pos", 0)
        f = self.f = Fn(node)
        f.info = info
        self.pos = node.pos
        kind = node.kind
        derived = kind == "derived"
        this = "_this" if node.arrow or derived else "this"
        # Parameters
        sig, late = [this], []
        names = set()
        if info.args and not node.arrow:
            sig.append("*_a")
            late.append(("args", None))
        for i, p in enumerate(node.params):
            if p.type == "Rest":
                name = "_r"
                if not (info.args and not node.arrow):
                    sig.append("*_r")
                late.append((p, "mka(list(_r))" if not info.args or node.arrow else f"mka(list(_a[{i}:]))"))
                break
            if p.type == "Id" and p.b.py not in names:
                name = p.b.py
                # A later parameter of the same name wins
                if any(q.type == "Id" and q.name == p.name for q in node.params[i + 1:]):
                    name = f"_p{i}"
                else:
                    names.add(name)
            elif p.type == "AsgPat" and p.target.type == "Id" and p.target.b.py not in names:
                name = p.target.b.py
                names.add(name)
                late.append((p, name))
            else:
                name = f"_p{i}"
                late.append((p, name))
            if info.args and not node.arrow:
                self.out(f"{name} = _a[{i}] if len(_a) > {i} else None")
            else:
                sig.append(name + "=None")
        else:
            if not (info.args and not node.arrow) and kind != "script":
                sig.append("*_")
        # Prologue
        if info.uses_nt and not node.arrow and kind != "script":
            self.out("nt = R.take_nt()" if kind in ("function", "base", "derived") else "nt = None")
        elif kind == "script":
            self.out("_c = None")
        if kind == "function" and info.uses_this and not node.strict:
            self.out("if this is None or this is null: this = GLOBAL")
        for p, src in late:
            if p == "args":
                self.out(f"{info.args.py} = mkargs(_a)")
            elif p.type == "AsgPat" and p.target.type == "Id" and src == p.target.b.py:
                self.out(f"if {src} is None: {src} = {self.e(p.default)}")
            else:
                for s in self.assign(p, src):
                    self.out(s)
        params = set(names)
        if kind == "script":
            for n, k, _ in node.vars:
                self.out(f"declvar({n!a}, {k == 'fn'})")
        else:
            for n, k, _ in node.vars:
                b = info.scope.names[n]
                if b.kind != "param" and b.py not in params:
                    params.add(b.py)
                    self.out(f"{b.py} = None")
        self.hoist_functions(node.body)
        for s in node.body:
            self.s(s)
        if derived:
            self.f.lines.insert(0, (1, "if 0: this = None", node.pos))
            self.out("return this")
        elif kind == "script":
            self.out("return _c")
        # Assemble
        self.f, self.pos = saved
        frees = [b for b in sorted(info.free, key=lambda b: b.py) if b.boxed and b.func is info.parent]
        lines = []
        d = indent
        if frees:
            lines.append((d, f"def _m{pyname[2:]}({', '.join(b.py for b in frees)}):", node.pos))
            d += 1
        lines.append((d, f"def {pyname}({', '.join(sig)}):", node.pos))
        nonlocals = sorted({b.py for b in info.writes if b.func is not info and not b.boxed and not b.glob})
        globs = sorted({b.py for b in info.writes if b.glob})
        if node.arrow and getattr(f, "sets_this", False):
            nonlocals.append("this")
        if nonlocals:
            lines.append((d + 1, "nonlocal " + ", ".join(nonlocals), node.pos))
        if globs:
            lines.append((d + 1, "global " + ", ".join(globs), node.pos))
        if node.gen or node.is_async:
            lines.append((d + 1, "if 0: yield", node.pos))
        if f.jumps:
            lines.append((d + 1, "_j = 0", node.pos))
        for sub in f.defs:
            lines.extend((i + d, s, p) for i, s, p in sub)
        lines.extend((i + d, s, p) for i, s, p in f.lines)
        if len(lines) == 1:
            lines.append((d + 1, "pass", node.pos))
        if frees:
            lines.append((d, f"return {pyname}", node.pos))
        node.frees = frees
        return lines

    def closure(self, node):
        """Emit the function; returns the expression for the raw Python function."""
        self.n += 1
        name = f"_f{self.n}"
        self.fnames[name] = node.name or getattr(node, "hint", "")
        self.f.defs.append(self.emit_function(node, name, 1))
        if node.frees:
            return f"_m{name[2:]}({', '.join(b.py for b in node.frees)})"
        return name

    def info(self, node, kind=None):
        i = Info()
        i.name = node.name or getattr(node, "hint", "")
        i.length = 0
        for p in node.params:
            if p.type in ("AsgPat", "Rest"):
                break
            i.length += 1
        i.kind = kind or node.kind
        i.strict = node.strict
        i.uses_nt = node.info.uses_nt and node.kind in ("function", "base", "derived")
        i.src, i.start, i.stop = self.src, node.start, node.stop
        i.gen, i.is_async = node.gen, node.is_async
        return i

    def e_Fn(self, x):
        b = x.selfb
        fn = self.closure(x)
        code = f"mkfn({fn}, {self.const(self.info(x))})"
        if b and b.used:
            if b.boxed:
                return f"setc(({b.py}:=Cell()), {code})"
            return f"({b.py}:={code})"
        return code

    def hoist_functions(self, stmts):
        for s in stmts:
            while s.type == "Label":
                s = s.body
            if s.type == "FnDecl":
                self.pos = s.pos
                code = f"mkfn({self.closure(s)}, {self.const(self.info(s))})"
                self.out(self.store_stmt(s, code, True))

    # --- variables ------------------------------------------------------------------
    def load(self, x):
        b = x.b
        if b:
            return b.py + ".v" if b.boxed else b.py
        n = x.name
        if n == "undefined":
            return "None"
        if n in self.lexicals:
            return "L_" + mangle(n)
        return f"G[{n!a}]"

    def const_error(self, x, init):
        b = x.b
        if init:
            return None
        kind = b.kind if b else self.lexicals.get(x.name)
        if kind == "const":
            return "throw"
        if kind == "fname":
            return "throw" if self.f.node.strict else "ignore"
        return None

    def store(self, x, code, init=False):
        """Expression that assigns code to identifier x and evaluates to it."""
        bad = self.const_error(x, init)
        if bad:
            return f"constasg({code})" if bad == "throw" else f"({code})"
        b = x.b
        if b:
            return f"setc({b.py}, {code})" if b.boxed else f"({b.py}:={code})"
        if x.name in self.lexicals:
            return f"setlex({'L_' + mangle(x.name)!r}, {code})"
        return f"setg({x.name!a}, {code}, {self.f.node.strict})"

    def store_stmt(self, x, code, init=False):
        b = x.b
        if b and not self.const_error(x, init):
            return f"{b.py}.v = {code}" if b.boxed else f"{b.py} = {code}"
        return self.store(x, code, init)

    def enter_scope(self, scope):
        for b in scope.names.values():
            if b.boxed:
                self.out(f"{b.py} = Cell()")

    # --- assignment and destructuring -----------------------------------------------
    def assign(self, t, src, init=True):
        """List of expressions that together assign the value `src` to target t."""
        k = t.type
        if k == "Id":
            return [self.store(t, src, init)]
        if k == "Mem":
            return [self.set_member(t, src)]
        if k == "AsgPat":
            v = self.temp()
            return self.assign(t.target, f"({self.e(t.default)} if ({v}:={src}) is None else {v})", init)
        if k == "Rest":
            return self.assign(t.target, src, init)
        v = self.temp()
        if k == "ArrPat":
            rest = bool(t.items) and t.items[-1] is not None and t.items[-1].type == "Rest"
            n = len(t.items) - rest
            out = [f"({v}:=unpack({src}, {n}, {rest}))"]
            for i, x in enumerate(t.items):
                if x is not None:
                    out += self.assign(x, f"{v}[{i}]", init)
            return out
        if k == "ObjPat":
            first = t.props[0].key if t.props and not t.props[0].computed else None
            out = [f"({v}:=reqobj({src}, {first!a}))"]
            used = []
            for p in t.props:
                if p.computed:
                    key = self.temp()
                    out.append(f"({key}:=tokey({self.e(p.key)}))")
                    used.append(key)
                    out += self.assign(p.target, f"getp({v}, {key})", init)
                else:
                    used.append(ascii(p.key))
                    out += self.assign(p.target, self.getn(v, p.key), init)
            if t.rest:
                out += self.assign(t.rest, f"objrest({v}, [{', '.join(used)}])", init)
            return out
        raise JSSyntaxError("Invalid destructuring assignment target", t.pos)

    def priv(self, node):
        for names in reversed(self.privs):
            if node.name in names:
                return names[node.name]
        raise JSSyntaxError(f"Private field '{node.name}' must be declared in an enclosing class", node.pos)

    def getn(self, o, k):
        return f"getlen({o})" if k == "length" else f"getn({o}, {k!a})"

    def member(self, x, o, k):
        """Read property; o and k are code. k is None for static names."""
        if isinstance(x.k, Node) and x.k.type == "Priv":
            return f"getpriv({o}, {self.priv(x.k)})"
        if x.o.type == "Super":
            return f"getsuper({self.home(x.o)}, {k or ascii(x.k)}, this)"
        return f"getp({o}, {k})" if x.computed else self.getn(o, x.k)

    def home(self, sup):
        """Object whose prototype `super.x` starts from."""
        b = sup.home.py + (".v" if sup.home.boxed else "")
        f = self.f.info
        while f.node.arrow and f.parent:
            f = f.parent
        static = getattr(f.node, "static", None)
        if f.node.kind in ("base", "derived"):
            static = False
        return f"getn({b}, 'prototype')" if static is False else b

    def set_member(self, x, value, o=None, k=None):
        o = o or ("this" if x.o.type == "Super" else self.e(x.o))
        if isinstance(x.k, Node) and x.k.type == "Priv":
            return f"setpriv({o}, {self.priv(x.k)}, {value})"
        k = k or (self.e(x.k) if x.computed else ascii(x.k))
        if x.o.type == "Super":
            return f"setsuper({self.home(x.o)}, {k}, {value}, this)"
        return f"{'setps' if self.f.node.strict else 'setp'}({o}, {k}, {value})"

    def e_Asg(self, x):
        t, op = x.target, x.op
        if op == "=":
            if t.type == "Id":
                return self.store(t, self.e(x.value))
            if t.type == "Mem":
                return self.set_member(t, self.e(x.value))
            v = self.temp()
            parts = [f"({v}:={self.e(x.value)})"] + self.assign(t, v, False)
            return f"({', '.join(parts)}, {v})[-1]"
        op = op[:-1]
        logical = op in ("&&", "||", "??")
        if t.type == "Id":
            if logical:
                return self.logical(op, self.load(t), lambda: self.store(t, self.e(x.value)))
            return self.store(t, self.binary(op, t, x.value))
        o, k, oc, kc = self.ref(t)
        if logical:
            return self.logical(op, self.member(t, oc, kc), lambda: self.set_member(t, self.e(x.value), o, k))
        # Arguments evaluate left to right, so the setter call itself binds o and k
        return self.set_member(t, f"{BINOPS[op]}({self.member(t, o, k)}, {self.e(x.value)})", oc, kc)

    def ref(self, t):
        """Temps for a member reference (o, k) and the code that evaluates and binds them (oc, kc)."""
        if t.o.type == "Super":
            o = oc = "this"
        else:
            o = self.temp()
            oc = f"({o}:={self.e(t.o)})"
        if not t.computed:
            return o, None, oc, None
        k = self.temp()
        return o, k, oc, f"({k}:=pkey({self.e(t.k)}))"

    def e_Upd(self, x):
        t = x.a
        one = "+1.0" if x.op == "++" else "-1.0"
        num = static_type(t) == "n"
        fn = "inc" if x.op == "++" else "dec"
        if t.type == "Id":
            v = self.load(t)
            if num:
                new = self.store(t, f"{v}{one}")
                return new if x.prefix else f"({new}{'-1.0' if x.op == '++' else '+1.0'})"
            simple = "[" not in v
            step = f"({v}{one} if type({v}) is float else {fn}({v}))" if simple else f"{fn}({v})"
            if x.prefix or getattr(x, "unused", False):
                return self.store(t, step)
            old = self.temp()
            return f"(({old}:=tonumeric({v})), {self.store(t, f'{fn}({old})')})[0]"
        o, k, oc, kc = self.ref(t)
        if x.prefix or getattr(x, "unused", False):
            return self.set_member(t, f"{fn}({self.member(t, o, k)})", oc, kc)
        old = self.temp()
        first = self.member(t, oc, kc)
        return f"(({old}:=tonumeric({first})), {self.set_member(t, f'{fn}({old})', o, k)})[0]"

    # --- expressions ---------------------------------------------------------------
    def e(self, x):
        return getattr(self, "e_" + x.type)(x)

    def simple(self, x):
        """Can the code for x be repeated for free?"""
        return x.type == "Num" or (x.type == "Id" and (x.b is not None or x.name in self.lexicals))

    def e_Num(self, x):
        v = x.v
        return "1e999" if v == float("inf") else repr(v)

    def e_Str(self, x):
        return ascii(x.v)

    def e_Big(self, x):
        return hex(x.v)

    def e_Bool(self, x):
        return str(x.v)

    def e_Null(self, x):
        return "null"

    def e_This(self, x):
        return "this"

    def e_NewTarget(self, x):
        return "nt"

    def e_Id(self, x):
        return self.load(x)

    def e_Regex(self, x):
        return f"mkregex({x.pattern!a}, {x.flags!a})"

    def e_Tpl(self, x):
        parts = []
        for i, s in enumerate(x.cooked):
            if s:
                parts.append(ascii(s))
            if i < len(x.exprs):
                parts.append(self.e_Str(x.exprs[i]) if x.exprs[i].type == "Str" else f"tstr({self.e(x.exprs[i])})")
        if not parts:
            return "''"
        return parts[0] if len(parts) == 1 else f"''.join(({', '.join(parts)}))"

    def e_Tagged(self, x):
        site = self.const((x.cooked, x.raws))
        return self.call(x.tag, "".join(f", {self.e(a)}" for a in x.exprs), f", tplobj({site})", False)

    def e_Seq(self, x):
        return f"({', '.join(self.e(i) for i in x.items)})[-1]"

    def e_Cond(self, x):
        return f"({self.e(x.a)} if {self.test(x.test)} else {self.e(x.b)})"

    def test(self, x):
        """Code usable as a Python condition. NaN is the only value that needs help."""
        if x.type == "Log" and x.op != "??":
            terms = [x.b]
            a = x.a
            while a.type == "Log" and a.op == x.op:
                terms.append(a.b)
                a = a.a
            terms.append(a)
            return f"({(' and ' if x.op == '&&' else ' or ').join(self.test(t) for t in reversed(terms))})"
        if x.type == "Un" and x.op == "!":
            return f"(not {self.test(x.a)})"
        code = self.e(x)
        if static_type(x) in ("b", "s"):
            return code
        if self.simple(x):
            return f"({code} and {code}=={code})"
        t = self.temp()
        return f"(({t}:={code}) and {t}=={t})"

    def logical(self, op, a, b):
        t = self.temp()
        if op == "??":
            return f"({b()} if ({t}:={a}) is None or {t} is null else {t})"
        cond = f"(({t}:={a}) and {t}=={t})"
        return f"({b()} if {cond} else {t})" if op == "&&" else f"({t} if {cond} else {b()})"

    def e_Log(self, x):
        return self.logical(x.op, self.e(x.a), lambda: self.e(x.b))

    def e_Un(self, x):
        op, a = x.op, x.a
        if op == "!":
            return f"(not {self.test(a)})"
        if op == "typeof":
            if a.type == "Id" and a.b is None and a.name not in self.lexicals:
                return f"typeofg({a.name!a})"
            return f"typeof({self.e(a)})"
        if op == "void":
            return f"({self.e(a)}, None)[1]"
        if op == "delete":
            if a.type == "Chain":
                return self.chain(a.e, self.delete, "True")
            return self.delete(a)
        if static_type(a) == "n" and op != "~":
            return f"(-{self.e(a)})" if op == "-" else self.e(a)
        return f"{ {'-': 'neg', '+': 'tonum', '~': 'bnot'}[op]}({self.e(a)})"

    def delete(self, a):
        if a.type == "Mem":
            if isinstance(a.k, Node) and a.k.type == "Priv":
                raise JSSyntaxError("Private fields can not be deleted", a.pos)
            return f"delete({self.opt_base(a)}, {self.e(a.k) if a.computed else ascii(a.k)}, {self.f.node.strict})"
        if a.type == "Id":
            return f"delete(GLOBAL, {a.name!a}, False)" if a.b is None else "False"
        return f"({self.e(a)}, True)[1]"

    def e_Bin(self, x):
        if x.op == "+":
            # Flatten long concatenations so they do not nest
            terms = [x.b]
            a = x.a
            while a.type == "Bin" and a.op == "+":
                terms.append(a.b)
                a = a.a
            if len(terms) > (20 if static_type(x) == "n" else 2):
                terms.append(a)
                return f"addn({', '.join(self.e(t) for t in reversed(terms))})"
        return self.binary(x.op, x.a, x.b)

    def binary(self, op, a, b):
        if op in ("!=", "!=="):
            return f"(not {self.binary('=' + op[1:], a, b)})"
        if a.type == "Priv":
            return f"haspriv({self.priv(a)}, {self.e(b)})"
        ta, tb = static_type(a), static_type(b)
        ca, cb = self.e(a), self.e(b)
        if op in ("===", "=="):
            for c, o, oc in ((a, b, cb), (b, a, ca)):
                if c.type == "Null" or (c.type == "Id" and c.b is None and c.name == "undefined"):
                    if op == "==":
                        return f"isnil({oc})"
                    return f"({oc} is {'null' if c.type == 'Null' else 'None'})"
            if ta and ta == tb:
                return f"({ca}=={cb})"
            if op == "===":
                if a.type == "Str" or b.type == "Str":
                    return f"({ca}=={cb})"
                if self.simple(a) and self.simple(b):
                    return f"(type({ca}) is type({cb}) and {ca}=={cb})"
        elif op in NATIVE:
            if ta == tb == "n" or (op == "+" and ta == tb == "s"):
                return f"({ca}{op}{cb})"
            if self.simple(a) and self.simple(b):
                checks = " and ".join(f"type({c}) is float" for c, t in ((ca, ta), (cb, tb)) if t != "n")
                return f"({ca}{op}{cb} if {checks} else {BINOPS[op]}({ca}, {cb}))"
            if ta not in ("s", "b") and tb not in ("s", "b"):
                # Bind both operands first, then take the float path if possible
                checks = []
                ops = []
                for x, c, t in ((a, ca, ta), (b, cb, tb)):
                    if x.type == "Num":
                        ops.append(c)
                        continue
                    v = self.temp()
                    ops.append(v)
                    checks.append(f"(({v}:={c}) is None)" if t == "n" else f"(type({v}:={c}) is not float)")
                x, y = ops
                return f"({BINOPS[op]}({x}, {y}) if {' | '.join(checks)} else {x}{op}{y})"
        elif ta == "n" and b.type == "Num" and b.v > 0 and b.v < 1e300:
            if op == "/":
                return f"({ca}/{cb})"
            if op == "%" and self.simple(a):
                return f"({ca}%{cb} if {ca}>=0.0 else mod({ca}, {cb}))"
        if op == "%" and b.type == "Num" and 0 < b.v < 1e300:
            t = self.temp()
            return f"({t}%{cb} if type({t}:={ca}) is float and {t}>=0.0 else mod({t}, {cb}))"
        return f"{BINOPS[op]}({ca}, {cb})"

    def e_Arr(self, x):
        return f"mka([{', '.join('HOLE' if i is None else self.e(i) for i in x.items)}])"

    def e_Spread(self, x):
        return f"*spread({self.e(x.e)})"

    def e_Obj(self, x):
        home = x.home
        if all(p.kind in ("init", "method") and not p.computed and (p.key != "__proto__" or p.short)
               for p in x.props):
            code = f"mko({{{', '.join(f'{p.key!a}: {self.e(p.value)}' for p in x.props)}}})"
        else:
            parts = []
            for p in x.props:
                kind = p.kind
                key = "None" if kind == "spread" else f"tokey({self.e(p.key)})" if p.computed else ascii(p.key)
                if kind == "init" and p.key == "__proto__" and not p.computed and not p.short:
                    kind = "proto"
                parts.append(f"({kind!r}, {key}, {self.e(p.value)})")
            code = f"mkobj([{', '.join(parts)}])"
        if home.used:
            if home.boxed:
                return f"(({home.py}:=Cell()), setc({home.py}, {code}))[1]"
            return f"({home.py}:={code})"
        return code

    def e_Class(self, x):
        names = {}
        for m in x.members:
            if isinstance(m.key, Node) and m.key.type == "Priv" and not m.computed:
                if m.key.name not in names:
                    names[m.key.name] = self.const(
                        ("priv", m.key.name, None if m.kind == "field" else x.name or getattr(x, "hint", "")))
        self.privs.append(names)
        parts = []
        for b in (x.home, x.inner, *x.keys.values()):
            if b and b.boxed:
                parts.append(f"({b.py}:=Cell())")
        members = []
        for m in x.members:
            if m.kind == "block":
                continue
            if m.kind == "field":
                if m.computed:
                    b = x.keys[id(m)]
                    key = f"tokey({self.e(m.key)})"
                    members.append("(" + (f"setc({b.py}, {key})" if b.boxed else f"({b.py}:={key})") + ",)")
                continue
            key = f"tokey({self.e(m.key)})" if m.computed else self.priv(m.key) if isinstance(m.key, Node) \
                else ascii(m.key)
            members.append(f"({m.static}, {m.kind!r}, {key}, {self.e(m.value)})")
        if x.ctor:
            info = self.info(x.ctor)
            ctor = self.closure(x.ctor)
        else:
            info = Info()
            info.length, info.strict, info.uses_nt = 0, True, bool(x.sup)
            info.kind = "derived" if x.sup else "base"
            info.gen = info.is_async = False
            ctor = "None"
        info.name = x.name or getattr(x, "hint", "")
        info.src, info.start, info.stop = self.src, x.start, x.stop
        inits = [self.closure(fn) if fn else "None" for fn in x.inits]
        sup = self.e(x.sup) if x.sup else "MISSING"
        code = f"mkclass({self.const(info)}, {sup}, {ctor}, {inits[0]}, [{', '.join(members)}])"
        h = x.home
        parts.append(f"setc({h.py}, {code})" if h.boxed else f"({h.py}:={code})")
        hv = h.py + (".v" if h.boxed else "")
        for b in (x.inner, x.outer):
            if b and (b.used or b is x.outer):
                parts.append(f"setc({b.py}, {hv})" if b.boxed else f"({b.py}:={hv})")
        if x.inits[1]:
            parts.append(f"{inits[1]}({hv})")
        self.privs.pop()
        return f"({', '.join(parts)}, {hv})[-1]"

    # --- calls and optional chains ----------------------------------------------------
    def arglist(self, args):
        return "".join(", " + self.e(a) for a in args)

    def call(self, f, args, extra="", opt=False):
        args = extra + args
        if f.type == "Chain" and getattr(f, "paren", False) and f.e.type == "Mem":
            o = self.temp()
            m = f.e
            fn = self.chain(m, lambda m: self.member(m, f"({o}:={self.e(m.o)})", self.e(m.k) if m.computed else None))
            return f"({fn}).fn({o}{args})"
        if f.type == "Super":
            self.f.sets_this = True
            b = f.home.py + (".v" if f.home.boxed else "")
            return f"(this:=supercall({b}, nt{args}))"
        if f.type == "Mem":
            special = f.o.type == "Super" or (isinstance(f.k, Node) and f.k.type == "Priv")
            if special or opt:
                if f.o.type == "Super":
                    o, oc = "this", "this"
                else:
                    o = self.temp()
                    oc = f"({o}:={self.opt_base(f)})"
                fn = self.member(f, oc, self.e(f.k) if f.computed else None)
                return f"{self.guard(fn) if opt else fn}.fn({o}{args})"
            o = self.opt_base(f)
            if f.computed:
                return f"callc({o}, {self.e(f.k)}{args})"
            return f"callm({o}, {f.k!a}{args})"
        fn = self.e(f)
        return f"{self.guard(fn) if opt else fn}.fn(None{args})"

    def e_Call(self, x):
        if x.f.type == "Mem" or x.opt:
            # Callee guards must be registered before the arguments are generated
            mark = "\0"
            code = self.call(x.f, mark, "", x.opt)
            return code.replace(mark, self.arglist(x.args))
        return self.call(x.f, self.arglist(x.args))

    def e_New(self, x):
        return f"construct({self.e(x.f)}{self.arglist(x.args)})"

    def guard(self, code):
        """Stop the enclosing optional chain if code is null or undefined."""
        t = self.temp()
        self.f.guards[-1].append(f"({t}:={code}) is None or {t} is null")
        return t

    def opt_base(self, m):
        o = self.e(m.o)
        return self.guard(o) if m.opt else o

    def e_Mem(self, x):
        if x.o.type == "Super":
            return self.member(x, "this", self.e(x.k) if x.computed else None)
        o = self.opt_base(x)
        return self.member(x, o, self.e(x.k) if x.computed else None)

    def chain(self, x, gen, default="None"):
        self.f.guards.append([])
        code = gen(x)
        for g in reversed(self.f.guards.pop()):
            code = f"({default} if {g} else {code})"
        return code

    def e_Chain(self, x):
        return self.chain(x.e, self.e)

    def e_Yield(self, x):
        arg = self.e(x.arg) if x.arg else "None"
        if self.f.node.is_async:
            return f"(yield from ayieldstar({arg}))" if x.star else f"(yield (yield Await({arg})))"
        return f"(yield from yieldstar({arg}))" if x.star else f"(yield {arg})"

    def e_Await(self, x):
        return f"(yield {self.awaited(self.e(x.e))})"

    def awaited(self, code):
        return f"Await({code})" if self.f.node.gen else code

    # --- statements ---------------------------------------------------------------------
    def s(self, x):
        self.pos = x.pos
        getattr(self, "s_" + x.type)(x)

    def nested(self, x):
        self.f.indent += 1
        n = len(self.f.lines)
        if x is not None:
            self.s(x)
        if len(self.f.lines) == n:
            self.out("pass")
        self.f.indent -= 1

    def s_Expr(self, x):
        e = x.e
        if self.f.node.kind == "script":
            self.out("_c = " + self.e(e))
            return
        if e.type == "Upd":
            e.unused = True
            if e.a.type == "Id" and static_type(e.a) == "n" and not self.const_error(e.a, False):
                self.out(self.store_stmt(e.a, self.load(e.a) + ("+1.0" if e.op == "++" else "-1.0")))
                return
        if e.type == "Asg" and e.op == "+=" and e.target.type == "Id" and static_type(e.target) != "n" \
                and e.target.b and not e.target.b.boxed and not self.const_error(e.target, False):
            # `s += x` on its own line lets CPython append to strings in place
            v, t = e.target.b.py, self.temp()
            if e.value.type in ("Num", "Str", "Tpl") or self.simple(e.value):
                self.out(f"{t} = {self.e(e.value)}")
                self.out(f"if type({v}) is type({t}) is str: {v} += {t}")
                self.out(f"else: {v} = add({v}, {t})")
            else:
                old = self.temp()
                self.out(f"{old} = {v}")
                self.out(f"{t} = {self.e(e.value)}")
                self.out(f"if {old} is {v} and type({v}) is type({t}) is str:")
                self.out(f" {old} = None")
                self.out(f" {v} += {t}")
                self.out(f"else: {v} = add({old}, {t})")
            return
        if e.type == "Asg" and e.op == "=":
            if e.target.type == "Id":
                self.out(self.store_stmt(e.target, self.e(e.value)))
                return
            if e.target.type in ("ArrPat", "ObjPat"):
                for s in self.assign(e.target, self.e(e.value), False):
                    self.out(s)
                return
        if e.type == "Seq":
            for i in e.items:
                self.s_Expr(Node("Expr", i.pos, e=i))
            return
        self.out(self.e(e))

    def s_Var(self, x):
        for d in x.decls:
            self.pos = d.pos
            if d.init is None:
                if x.kind != "var":
                    self.out(self.store_stmt(d.target, "None", True))
            elif d.target.type == "Id":
                self.out(self.store_stmt(d.target, self.e(d.init), x.kind != "var"))
            else:
                for s in self.assign(d.target, self.e(d.init), x.kind != "var"):
                    self.out(s)

    def s_FnDecl(self, x):
        pass

    def s_Empty(self, x):
        pass

    def s_ClassDecl(self, x):
        self.out(self.e_Class(x))

    def s_FieldInit(self, x):
        v = self.e(x.value) if x.value else "None"
        if x.computed:
            self.out(f"deffield(this, {x.kb.py + ('.v' if x.kb.boxed else '')}, {v})")
        elif isinstance(x.key, Node):
            self.out(f"addpriv(this, {self.priv(x.key)}, {v})")
        else:
            self.out(f"deffield(this, {x.key!a}, {v})")

    def s_Block(self, x):
        self.enter_scope(x.scope)
        self.hoist_functions(x.body)
        for s in x.body:
            self.s(s)

    def s_If(self, x):
        word = "if"
        while True:
            test = self.test(x.test)
            self.out(f"{word} {test}:")
            self.nested(x.a)
            b = x.b
            if b is None:
                return
            # `elif` keeps long else-if ladders flat
            if b.type == "If":
                x = b
                word = "elif"
                continue
            self.out("else:")
            self.nested(b)
            return

    def s_Return(self, x):
        code = self.e(x.e) if x.e else "None"
        node = self.f.node
        if node.kind == "derived":
            t = self.temp()
            code = f"{t} if isobj({t}:={code}) else this" if x.e else "this"
        elif node.gen and node.is_async and x.e:
            code = f"(yield Await({code}))"
        self.out("return " + code)

    def s_Throw(self, x):
        self.out(f"raise throw({self.e(x.e)})")

    def s_Try(self, x):
        if x.final and (self.f.node.gen or self.f.node.is_async):
            # Python runs `finally` when it discards a suspended generator; JavaScript does not
            flag = self.temp()

            def body():
                if x.handler:
                    self.try_catch(x)
                else:
                    self.s(x.body)
            self.guarded(flag, body, lambda: self.s(x.final), "True")
            return
        self.try_catch(x)

    def guarded(self, flag, body, final, when):
        """try body finally final, skipping final if the generator is being discarded."""
        f = self.f
        self.out(f"{flag} = True")
        self.out("try:")
        f.indent += 1
        self.out("pass")
        body()
        f.indent -= 1
        self.out("except GeneratorExit:")
        self.out(f" {flag} = False")
        self.out(" raise")
        self.out("finally:")
        self.out(f" if {flag} and {when}:")
        f.indent += 2
        self.out("pass")
        final()
        f.indent -= 2

    def try_catch(self, x):
        self.out("try:")
        self.nested(x.body)
        if x.handler:
            name = f"_e{len(self.f.lines)}"
            self.out(f"except Exception as {name}:")
            self.f.indent += 1
            self.enter_scope(x.scope)
            v = f"caught({name})"
            if x.param:
                for s in self.assign(x.param, v):
                    self.out(s)
            else:
                self.out(v)
            self.s(x.handler)
            self.f.indent -= 1
        if x.final and not (self.f.node.gen or self.f.node.is_async):
            self.out("finally:")
            self.nested(x.final)

    # --- loops and jumps -------------------------------------------------------------------
    def loop(self, header, labels, breaks, continues, body, update=None, once=False):
        """Emit a Python loop around body() and dispatch jumps that cross it."""
        f = self.f
        self.out(header)
        lp = Loop(labels, breaks, continues, update, once)
        f.loops.append(lp)
        f.indent += 1
        n = len(f.lines)
        body()
        if len(f.lines) == n:
            self.out("pass")
        f.indent -= 1
        f.loops.pop()
        for jid, (target, cont) in lp.pending.items():
            self.out(f"if _j == {jid}:")
            f.indent += 1
            if f.loops[-1] is target:
                self.out("_j = 0")
                self.jump_here(target, cont)
            else:
                f.loops[-1].pending[jid] = (target, cont)
                self.out("break")
            f.indent -= 1

    def jump_here(self, target, cont):
        if cont and not target.once:
            if target.update:
                target.update()
            self.out("continue")
        else:
            self.out("break")

    def jump(self, x, cont):
        loops = self.f.loops
        for lp in reversed(loops):
            if x.label:
                if x.label in lp.labels and (lp.continues if cont else not lp.once):
                    break
            elif lp.continues if cont else lp.breaks:
                break
        else:
            if x.label:
                raise JSSyntaxError(f"Undefined label '{x.label}'", x.pos)
            raise JSSyntaxError("Illegal continue statement: no surrounding iteration statement" if cont
                                else "Illegal break statement", x.pos)
        if lp is loops[-1]:
            self.jump_here(lp, cont)
            return
        self.f.jumps += 1
        jid = self.f.jumps
        loops[-1].pending[jid] = (lp, cont)
        self.out(f"_j = {jid}")
        self.out("break")

    def s_Break(self, x):
        self.jump(x, False)

    def s_Continue(self, x):
        self.jump(x, True)

    def s_Label(self, x):
        labels = []
        while x.type == "Label":
            labels.append(x.name)
            x = x.body
        if x.type in ("For", "ForIn", "ForOf", "While", "DoWhile"):
            x.labels = labels
            self.s(x)
            return

        def body():
            self.s(x)
            self.out("break")
        self.loop("while True:", labels, False, False, body)

    def loop_body(self, x, update):
        """Loop body plus the code that runs after each iteration."""
        if update and has_continue_in_try(x.body):
            # `continue` must leave the try block before the update runs
            def once():
                self.s(x.body)
                self.out("break")
            self.loop("while True:", getattr(x, "labels", []), False, True, once, once=True)
        else:
            self.s(x.body)
        if update:
            update()

    def s_While(self, x):
        self.loop(f"while {self.test(x.test)}:", getattr(x, "labels", []), True, True, lambda: self.s(x.body))

    def s_DoWhile(self, x):
        def update():
            self.out(f"if not {self.test(x.test)}: break")
        self.loop("while True:", getattr(x, "labels", []), True, True, lambda: self.loop_body(x, update), update)

    def s_For(self, x):
        self.enter_scope(x.scope)
        if x.init:
            self.s(x.init if x.init.type == "Var" else Node("Expr", x.init.pos, e=x.init))
        boxed = [b for b in x.scope.names.values() if b.boxed]
        for b in boxed:     # closures made by the initializer keep their own copy
            self.out(f"{b.py} = Cell({b.py}.v)")

        def update():
            pos = self.pos
            for b in boxed:
                self.out(f"{b.py} = Cell({b.py}.v)")
            if x.update:
                script, self.f.node.kind = self.f.node.kind, "-"
                self.s_Expr(Node("Expr", x.update.pos, e=x.update))
                self.f.node.kind = script
            self.pos = pos
        test = self.test(x.test) if x.test else "True"
        self.loop(f"while {test}:", getattr(x, "labels", []), True, True,
                  lambda: self.loop_body(x, update if boxed or x.update else None),
                  update if boxed or x.update else None)

    def for_each(self, x, header, value):
        def body():
            self.enter_scope(x.scope)
            t, init = (x.left.decls[0].target, x.left.kind != "var") if x.left.type == "Var" else (x.left, False)
            for s in self.assign(t, value, init):
                self.out(s)
            self.s(x.body)
        self.loop(header, getattr(x, "labels", []), True, True, body)

    def s_ForIn(self, x):
        self.enter_scope(x.scope)
        v = self.temp()
        self.for_each(x, f"for {v} in forin({self.e(x.right)}):", v)

    def s_ForOf(self, x):
        self.enter_scope(x.scope)
        v = self.temp()
        if x.aw:
            it, flag = self.temp(), self.temp()
            self.out(f"{it} = asynciter({self.e(x.right)})")
            step = f"(yield {self.awaited(f'{it}.step()')})"
            self.guarded(flag, lambda: self.for_each(x, f"while {it}.more({step}):", f"getn({it}.result, 'value')"),
                         lambda: self.out(f"yield {self.awaited(f'{it}.close()')}"), f"not {it}.done")
        else:
            self.for_each(x, f"for {v} in iterof({self.e(x.right)}):", v)

    def s_Switch(self, x):
        d, c = self.temp(), self.temp()
        self.out(f"{d} = {self.e(x.disc)}")
        self.enter_scope(x.scope)
        default = len(x.cases)
        word = "if"
        for i, case in enumerate(x.cases):
            if case.test is None:
                default = i
                continue
            self.pos = case.pos
            same = f"{d}=={self.e(case.test)}" if case.test.type == "Str" else f"seq({d}, {self.e(case.test)})"
            self.out(f"{word} {same}: {c} = {i}")
            word = "elif"
        self.out(f"else: {c} = {default}" if word == "elif" else f"{c} = {default}")

        def body():
            for case in x.cases:
                self.hoist_functions(case.body)
            for i, case in enumerate(x.cases):
                if case.body:
                    self.pos = case.pos
                    self.out(f"if {c} <= {i}:")
                    self.f.indent += 1
                    n = len(self.f.lines)
                    for s in case.body:
                        self.s(s)
                    if len(self.f.lines) == n:
                        self.out("pass")
                    self.f.indent -= 1
            self.out("break")
        self.loop("while True:", [], True, False, body)


def has_continue_in_try(x, in_try=False):
    if isinstance(x, list):
        return any(has_continue_in_try(y, in_try) for y in x)
    if not isinstance(x, Node) or x.type in ("Fn", "FnDecl", "Class", "ClassDecl"):
        return False
    if x.type == "Continue":
        return in_try
    in_try = in_try or x.type == "Try"
    return any(has_continue_in_try(v, in_try) for k, v in x.__dict__.items()
               if isinstance(v, (Node, list)) and k != "scope")
