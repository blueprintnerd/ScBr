"""Scope analysis: resolves every identifier to a Binding (or to the global object).

It decides which variables need a Cell (captured by a closure while declared
inside a loop, so each iteration needs its own copy) and which can be proven to
always hold numbers, which lets the code generator emit plain float arithmetic.
"""
import re

from .parser import JSSyntaxError, Node

ARITH = {"-", "*", "/", "%", "**", "|", "&", "^", "<<", ">>"}
COMPARE = {"==", "!=", "===", "!==", "<", ">", "<=", ">=", "in", "instanceof"}


def mangle(name):
    return re.sub(r"[^A-Za-z0-9_]", lambda m: f"_x{ord(m.group()):x}_", name)


class Binding:
    def __init__(self, name, kind, func, inloop):
        self.name = name
        self.kind = kind        # var let const class fn param catch fname home
        self.func = func
        self.inloop = inloop
        self.captured = False
        self.glob = False       # script-level let/const/class, shared between scripts
        self.used = False
        self.num = kind in ("let", "const")
        self.values = []        # every expression assigned to it (None = unknown)
        self.py = ""

    @property
    def boxed(self):
        return self.captured and self.inloop and not self.glob


class Scope:
    def __init__(self, func, parent, inloop):
        self.func = func
        self.parent = parent
        self.inloop = inloop
        self.names = {}


class FuncInfo:
    def __init__(self, node, parent):
        self.node = node
        self.parent = parent
        self.free = set()
        self.writes = set()
        self.uses_this = self.uses_nt = False
        self.args = None
        self.is_async = node.is_async
        self.gen = node.gen


def pattern_names(t, out):
    k = t.type
    if k == "Id":
        out.append(t.name)
    elif k in ("AsgPat", "Rest"):
        pattern_names(t.target, out)
    elif k == "ArrPat":
        for x in t.items:
            if x:
                pattern_names(x, out)
    elif k == "ObjPat":
        for p in t.props:
            pattern_names(p.target, out)
        if t.rest:
            pattern_names(t.rest, out)
    return out


class Analyzer:
    def __init__(self, names):
        self.names = names      # python name -> JS name, for error messages
        self.count = 0
        self.bindings = []
        self.scope = None
        self.func = None

    def declare(self, scope, name, kind, pos=0):
        old = scope.names.get(name)
        if old:
            lexical = ("let", "const", "class")
            if kind in lexical or old.kind in lexical:
                raise JSSyntaxError(f"Identifier '{name}' has already been declared", pos)
            return old
        b = Binding(name, kind, scope.func, scope.inloop)
        self.count += 1
        b.py = f"v_{mangle(name)}_{self.count}"
        self.names[b.py] = name
        scope.names[name] = b
        self.bindings.append(b)
        return b

    def push(self, inloop=False):
        s = Scope(self.func, self.scope, inloop or (self.scope.inloop and self.scope.func is self.func))
        self.scope = s
        return s

    def pop(self):
        self.scope = self.scope.parent

    def resolve(self, name, write=False):
        s = self.scope
        while s:
            b = s.names.get(name)
            if b:
                break
            if name == "arguments" and s is getattr(s.func, "scope", None) and not s.func.node.arrow \
                    and s.func.node.kind != "script":
                b = s.func.args = self.declare(s, name, "param")
                break
            s = s.parent
        else:
            return None
        b.used = True
        f = self.func
        if b.func is not f:
            b.captured = True
            g = f
            while g is not b.func:
                g.free.add(b)
                g = g.parent
        if write:
            f.writes.add(b)
        return b

    # --- declarations -------------------------------------------------------
    def hoist_vars(self, x, out, top=True):
        """Collect `var` names (and sloppy block functions) without entering functions."""
        if isinstance(x, list):
            for y in x:
                self.hoist_vars(y, out, top)
            return
        if not isinstance(x, Node):
            return
        t = x.type
        if t == "Var":
            if x.kind == "var":
                for d in x.decls:
                    for n in pattern_names(d.target, []):
                        out.append((n, "var", x.pos))
        elif t == "FnDecl":
            if top or not self.func.node.strict:
                out.append((x.name, "fn", x.pos))
        elif t in ("If", "Label", "While", "DoWhile", "For", "ForIn", "ForOf", "Block", "Try", "Switch", "Case"):
            for key in ("init", "left", "body", "a", "b", "handler", "final", "cases"):
                self.hoist_vars(getattr(x, key, None), out, top and t == "Label")

    def lexical(self, scope, stmts, top=False):
        for s in stmts:
            while s.type == "Label":
                s = s.body
            if s.type == "Var" and s.kind != "var":
                for d in s.decls:
                    for n in pattern_names(d.target, []):
                        self.declare(scope, n, s.kind, d.pos)
            elif s.type == "ClassDecl":
                self.declare(scope, s.name, "class", s.pos)
            elif s.type == "FnDecl" and self.func.node.strict and not top:
                self.declare(scope, s.name, "fn", s.pos)

    # --- walk ------------------------------------------------------------------
    def script(self, node):
        f = self.func = FuncInfo(node, None)
        node.info = f
        s = self.scope = Scope(f, None, False)
        f.scope = s
        self.lexical(s, node.body, True)
        for b in s.names.values():
            b.glob = True
            b.num = False
            b.py = "L_" + mangle(b.name)
            self.names[b.py] = b.name
        node.vars = []
        self.hoist_vars(node.body, node.vars)
        for n, _, pos in node.vars:
            if n in s.names:
                raise JSSyntaxError(f"Identifier '{n}' has already been declared", pos)
        self.walk(node.body)
        self.infer()

    def function(self, node):
        saved = self.func, self.scope
        node.selfb = None
        if node.type == "Fn" and node.name and not node.arrow and not getattr(node, "noself", False):
            self.push()
            node.selfb = self.declare(self.scope, node.name, "fname")
        f = self.func = FuncInfo(node, saved[0])
        node.info = f
        s = self.scope = Scope(f, self.scope, False)
        f.scope = s
        for p in node.params:
            for n in pattern_names(p, []):
                self.declare(s, n, "param")
        node.vars = []
        self.hoist_vars(node.body, node.vars)
        for n, k, pos in node.vars:
            if n == "arguments" and n not in s.names and not node.arrow and k == "var":
                f.args = self.declare(s, n, "param")
            self.declare(s, n, k, pos)
        params = {n for p in node.params for n in pattern_names(p, [])}
        for st in node.body:
            if st.type == "Var" and st.kind != "var":
                for d in st.decls:
                    for n in pattern_names(d.target, []):
                        if n in params:
                            raise JSSyntaxError(f"Identifier '{n}' has already been declared", d.pos)
        self.lexical(s, node.body, True)
        for p in node.params:
            self.target(p, None)
        self.walk(node.body)
        self.func, self.scope = saved

    def walk(self, x):
        if x.__class__ is list:
            for y in x:
                if y is not None:
                    self.walk(y)
        elif x.__class__ is Node:
            m = getattr(self, "w_" + x.type, None)
            if m:
                m(x)
            else:
                for key, v in list(x.__dict__.items()):
                    if v.__class__ is Node or v.__class__ is list:
                        self.walk(v)

    def target(self, t, value):
        """Record an assignment to a pattern. value None = unknown type."""
        k = t.type
        if k == "Id":
            t.b = self.resolve(t.name, True)
            if t.b:
                t.b.values.append(value)
        elif k == "AsgPat":
            self.walk(t.default)
            self.target(t.target, None)
        elif k == "Rest":
            self.target(t.target, None)
        elif k == "ArrPat":
            for x in t.items:
                if x:
                    self.target(x, None)
        elif k == "ObjPat":
            for p in t.props:
                if p.computed:
                    self.walk(p.key)
                self.target(p.target, None)
            if t.rest:
                self.target(t.rest, None)
        else:
            self.walk(t)

    def w_Id(self, x):
        x.b = self.resolve(x.name)

    def w_Fn(self, x):
        self.function(x)

    def w_FnDecl(self, x):
        x.b = self.resolve(x.name, True)
        if x.b:
            x.b.values.append(None)
        self.function(x)

    def w_This(self, x):
        f = self.func
        while f.node.arrow and f.parent:
            f = f.parent
        f.uses_this = True

    def w_NewTarget(self, x):
        f = self.func
        while f.node.arrow and f.parent:
            f = f.parent
        f.uses_nt = True

    def w_Super(self, x):
        x.home = self.resolve("%home")
        if x.home is None:
            raise JSSyntaxError("'super' keyword unexpected here", x.pos)
        self.w_This(x)
        self.w_NewTarget(x)

    def w_Asg(self, x):
        if x.op != "=":
            self.walk(x.target)
        if x.target.type == "Id" and x.op != "=":
            v = Node("Bin", x.pos, op=x.op[:-1], a=x.target, b=x.value)
            self.target(x.target, None if x.op in ("&&=", "||=", "??=") else v)
        else:
            self.target(x.target, x.value)
        self.walk(x.value)

    def w_Upd(self, x):
        self.walk(x.a)
        if x.a.type == "Id":
            self.target(x.a, Node("Upd", x.pos, op=x.op, a=x.a, prefix=True))

    def w_Var(self, x):
        for d in x.decls:
            if d.init:
                self.walk(d.init)
                self.target(d.target, d.init)
            elif x.kind != "var":
                self.target(d.target, None)

    def w_Block(self, x):
        x.scope = self.push()
        self.lexical(x.scope, x.body)
        self.walk(x.body)
        self.pop()

    def w_Switch(self, x):
        self.walk(x.disc)
        x.scope = self.push()
        for c in x.cases:
            self.lexical(x.scope, c.body)
        self.walk(x.cases)
        self.pop()

    def loop_body(self, body):
        self.push(True)
        self.walk(body)
        self.pop()

    def w_While(self, x):
        self.walk(x.test)
        self.loop_body(x.body)

    w_DoWhile = w_While

    def w_For(self, x):
        lex = x.init is not None and x.init.type == "Var" and x.init.kind != "var"
        x.scope = self.push(lex)
        if lex:
            self.lexical(x.scope, [x.init])
        for part in (x.init, x.test, x.update):
            if part:
                self.walk(part)
        self.loop_body(x.body)
        self.pop()

    def w_ForIn(self, x):
        lex = x.left.type == "Var" and x.left.kind != "var"
        x.scope = self.push(lex)
        if lex:
            self.lexical(x.scope, [x.left])
        self.walk(x.right)
        self.target(x.left.decls[0].target if x.left.type == "Var" else x.left, None)
        self.loop_body(x.body)
        self.pop()

    w_ForOf = w_ForIn

    def w_Try(self, x):
        self.walk(x.body)
        if x.handler:
            x.scope = self.push()
            if x.param:
                for n in pattern_names(x.param, []):
                    self.declare(x.scope, n, "catch")
                self.target(x.param, None)
            self.walk(x.handler)
            self.pop()
        if x.final:
            self.walk(x.final)

    def w_Obj(self, x):
        self.push()
        x.home = self.declare(self.scope, "%home", "home")
        for p in x.props:
            if p.computed:
                self.walk(p.key)
            self.walk(p.value)
        self.pop()

    def w_Class(self, x):
        x.outer = None
        if x.type == "ClassDecl":
            x.outer = self.resolve(x.name, True)
            x.outer.values.append(None)
        self.push()
        x.home = self.declare(self.scope, "%home", "home")
        x.inner = self.declare(self.scope, x.name, "const") if x.name else None
        if x.inner:
            x.inner.values.append(None)
        x.keys = {}
        if x.sup:
            self.walk(x.sup)
        inst, static = [], []
        for m in x.members:
            if m.computed:
                self.walk(m.key)
            if m.kind == "field":
                if m.computed:
                    kb = self.declare(self.scope, f"%key{len(x.keys)}", "home")
                    x.keys[id(m)] = kb
                (static if m.static else inst).append(
                    Node("FieldInit", m.pos, key=m.key, computed=m.computed, value=m.value,
                         kname=x.keys[id(m)].name if m.computed else None))
            elif m.kind == "block":
                static.append(m.value)
            else:
                m.value.static = m.static
                self.walk(m.value)
        if x.ctor:
            self.walk(x.ctor)
        x.inits = []
        for items, st in ((inst, False), (static, True)):
            fn = None
            if items:
                fn = Node("Fn", x.pos, name="", params=[], body=items, kind="init", arrow=False, gen=False,
                          is_async=False, strict=True, start=x.pos, stop=x.pos, expr=False, noself=True, static=st)
                self.function(fn)
            x.inits.append(fn)
        self.pop()

    w_ClassDecl = w_Class

    def w_FieldInit(self, x):
        x.kb = self.resolve(x.kname) if x.computed else None
        if x.value:
            self.walk(x.value)

    # --- number inference ---------------------------------------------------------
    def infer(self):
        """Optimistic fixpoint: assume let/const are numbers until an assignment disagrees."""
        cands = [b for b in self.bindings if b.num]
        changed = True
        while changed:
            changed = False
            for b in cands:
                if b.num and not all(v is not None and static_type(v) == "n" for v in b.values):
                    b.num = False
                    changed = True


def static_type(x):
    """'n' number, 's' string, 'b' boolean or None when unknown."""
    t = x.type
    if t == "Num":
        return "n"
    if t in ("Str", "Tpl"):
        return "s"
    if t == "Bool":
        return "b"
    if t == "Id":
        return "n" if x.b and x.b.num else None
    if t == "Bin":
        op = x.op
        if op in COMPARE:
            return "b"
        if op == ">>>":
            return "n"
        a, b = static_type(x.a), static_type(x.b)
        if op == "+":
            return "s" if a == "s" or b == "s" else "n" if a == b == "n" else None
        # Mixing BigInt and Number throws, so one number operand is enough
        return "n" if a == "n" or b == "n" else None
    if t == "Un":
        if x.op == "!" or x.op == "delete":
            return "b"
        if x.op == "typeof":
            return "s"
        if x.op == "+":
            return "n"
        if x.op in ("-", "~"):
            return "n" if static_type(x.a) == "n" else None
        return None
    if t == "Upd":
        return "n" if static_type(x.a) == "n" else None
    if t == "Cond":
        a = static_type(x.a)
        return a if a == static_type(x.b) else None
    if t == "Asg":
        return static_type(x.value) if x.op == "=" else None
    return None
