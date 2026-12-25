"""Object model, operators and helpers called by generated code.

This file is loaded once per Engine (see engine.py), so every engine has its own
prototypes and globals, like a V8 context.

Value representation:
    undefined -> None       null   -> `null`      boolean -> bool
    number    -> float      BigInt -> int         string  -> str (UTF-16 units)
    symbol    -> Symbol     object -> JSObject
"""
import ast
import math
import sys

from .codegen import Info
from .numconv import int_radix, num_to_str, str_to_num
from .parser import from16, to16


class _Marker:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


MISSING = _Marker("MISSING")    # "no such property"
HOLE = _Marker("HOLE")          # hole in an array


class Null:
    def __bool__(self):
        return False

    def __repr__(self):
        return "null"


null = Null()
nan, inf = math.nan, math.inf


class State:
    """Mutable per-engine state."""
    new_target = None
    names = {}          # python variable -> JS variable
    positions = {}      # generated file name -> (js name, [js position per line], js source, python lines)

    def take_nt(self):
        nt, self.new_target = self.new_target, None
        return nt


R = State()


class Symbol:
    __slots__ = ("desc",)

    def __init__(self, desc=None):
        self.desc = desc

    def __repr__(self):
        return f"Symbol({self.desc or ''})"


class PrivName:
    __slots__ = ("name", "owner")

    def __init__(self, name, owner):
        self.name = name
        self.owner = owner      # class name if this is a private method, else None


class Cell:
    """Per-iteration variable captured by a closure."""
    __slots__ = ("v",)

    def __init__(self, *v):
        if v:
            self.v = v[0]


def setc(cell, v):
    cell.v = v
    return v


SYM_ITER = Symbol("Symbol.iterator")
SYM_ASYNC_ITER = Symbol("Symbol.asyncIterator")
SYM_HAS = Symbol("Symbol.hasInstance")
SYM_PRIM = Symbol("Symbol.toPrimitive")
SYM_TAG = Symbol("Symbol.toStringTag")
SYM_SPECIES = Symbol("Symbol.species")


class Prop:
    """Property that is not a plain writable/enumerable/configurable value."""
    __slots__ = ("v", "g", "s", "acc", "w", "e", "c")

    def __init__(self, v=None, w=True, e=True, c=True, g=None, s=None, acc=False):
        self.v, self.w, self.e, self.c, self.g, self.s, self.acc = v, w, e, c, g, s, acc


def hidden(v):
    return Prop(v, True, False, True)


# --- exceptions ---------------------------------------------------------------

class JSThrow(Exception):
    """A JavaScript `throw`."""
    def __init__(self, value):
        self.value = value

    def __str__(self):
        try:
            return from16(describe_error(self.value))
        except Exception:
            return "JavaScript exception"


class GenReturn(BaseException):
    """Unwinds a suspended generator when .return() is called."""
    def __init__(self, value):
        self.value = value


throw = JSThrow


def describe_error(v):
    if isinstance(v, JSError):
        s = getn(v, "stack")
        if type(s) is str:
            return s
    if isinstance(v, JSObject) and not isinstance(v, JSError):
        return "[object]"
    return to_display(v)


def mkerror(kind, msg):
    e = JSError(PROTO[kind])
    e.props["message"] = hidden(to16(msg))
    capture_stack(e)
    return e


def type_error(msg):
    return JSThrow(mkerror("TypeError", msg))


def range_error(msg):
    return JSThrow(mkerror("RangeError", msg))


def reference_error(msg):
    return JSThrow(mkerror("ReferenceError", msg))


def syntax_error(msg):
    return JSThrow(mkerror("SyntaxError", msg))


def line_col(src, pos):
    line = src.count("\n", 0, pos) + 1
    return line, pos - (src.rfind("\n", 0, pos) + 1) + 1


def capture_stack(e, depth=1):
    frames = []
    f = sys._getframe(depth)
    while f and len(frames) < 10:
        entry = R.positions.get(f.f_code.co_filename)
        if entry:
            name, positions, src, _ = entry
            line, col = line_col(src, positions[f.f_lineno - 1])
            fn = f.f_code.co_name
            jsname = R.fnames.get((f.f_code.co_filename, fn), "") if fn != "main" else ""
            where = f"{name}:{line}:{col}"
            frames.append(f"\n    at {jsname} ({where})" if jsname else f"\n    at {where}")
        f = f.f_back
    e.frames = "".join(frames)


def frame_expr(e):
    """AST of the generated expression that raised a Python error, or None."""
    tb = e.__traceback__
    while tb.tb_next:
        tb = tb.tb_next
    code = tb.tb_frame.f_code
    entry = R.positions.get(code.co_filename)
    return entry and code_expr(entry, code, tb.tb_lasti)


def code_expr(entry, code, lasti):
    pos = None
    for i, p in enumerate(code.co_positions()):
        if i * 2 == lasti:
            pos = p
            break
    if not pos or pos[0] is None or pos[0] != pos[1]:
        return None
    line = entry[3][pos[0] - 1].encode()
    try:
        return ast.parse(line[pos[2]:pos[3]].decode(), mode="eval").body
    except SyntaxError:
        return None


def js_text(x):
    """Turn generated Python back into the JavaScript expression, for messages."""
    if isinstance(x, ast.Name):
        return "this" if x.id == "this" else R.names.get(x.id, "(intermediate value)")
    if isinstance(x, ast.NamedExpr):
        return js_text(x.value)
    if isinstance(x, ast.Attribute):
        return js_text(x.value)
    if isinstance(x, ast.Constant):
        return "undefined" if x.value is None else display_const(x.value)
    if isinstance(x, ast.Subscript) and isinstance(x.value, ast.Name) and x.value.id == "G":
        return x.slice.value
    if isinstance(x, ast.Call):
        f = x.func
        if isinstance(f, ast.Name):
            if f.id in ("getn", "getsuper") and isinstance(x.args[1], ast.Constant):
                return ("(intermediate value)" if f.id == "getsuper" else js_text(x.args[0])) + "." + x.args[1].value
            if f.id == "getlen":
                return js_text(x.args[0]) + ".length"
            if f.id in ("getp", "callc"):
                return js_text(x.args[0]) + "[...]" + ("(...)" if f.id == "callc" else "")
            if f.id == "callm":
                return f"{js_text(x.args[0])}.{x.args[1].value}(...)"
        elif isinstance(f, ast.Attribute) and f.attr == "fn":
            return js_text(f.value) + "(...)"
    return "(intermediate value)"


def display_const(v):
    if type(v) is str:
        return '"' + v + '"'
    return num_to_str(v) if type(v) is float else str(v).lower()


def caught(e):
    """Python exception -> JavaScript value, for `catch`."""
    if type(e) is JSThrow:
        return e.value
    if isinstance(e, RecursionError):
        return mkerror("RangeError", "Maximum call stack size exceeded")
    if isinstance(e, AttributeError) and e.name in ("fn", "v"):
        x = frame_expr(e)
        if e.name == "v":
            return mkerror("ReferenceError", f"Cannot access '{js_text(x) if x else '?'}' before initialization")
        text = js_text(x) if x else ""
        if not text or text == "undefined":
            text = to_display(e.obj)
        return mkerror("TypeError", f"{text} is not a function")
    if isinstance(e, NameError):
        name = e.name
        if name is None:
            x = frame_expr(e)
            name = x.id if isinstance(x, ast.Name) else ""
        if name == "this":
            return mkerror("ReferenceError", "Must call super constructor in derived class before accessing "
                                             "'this' or returning from derived constructor")
        if name in R.names:
            return mkerror("ReferenceError", f"Cannot access '{R.names[name]}' before initialization")
    if isinstance(e, MemoryError):
        return mkerror("RangeError", "Invalid array length")
    raise e


# --- objects --------------------------------------------------------------------

def is_index(k):
    return k.isdigit() and k.isascii() and (k[0] != "0" or k == "0") and (len(k) < 10 or int(k) < 4294967295)


def order_keys(keys):
    """Integer keys ascending, then the rest in insertion order, then symbols."""
    out = [k for k in keys if type(k) is str]
    ints = [k for k in out if k and "0" <= k[0] <= "9" and is_index(k)]
    if ints:
        ints.sort(key=int)
        seen = set(ints)
        out = ints + [k for k in out if k not in seen]
    out += [k for k in keys if type(k) is Symbol]
    return out


class JSObject:
    __slots__ = ("props", "proto", "ext", "__weakref__")
    cls = "Object"
    exotic = False      # has own properties that are not in props

    def __init__(self, proto):
        self.props = {}
        self.proto = proto
        self.ext = True

    # Own-property protocol. Subclasses override these; k is str, Symbol or PrivName.
    def get_own(self, k):
        """Raw value, Prop or MISSING."""
        return self.props.get(k, MISSING)

    def put_own(self, k, p):
        """Store a raw value or Prop without checks."""
        self.props[k] = p
        return True

    def del_own(self, k):
        self.props.pop(k, None)

    def keys(self):
        return order_keys(self.props)

    # Internal methods
    def get_proto(self):
        return self.proto

    def set_proto(self, p):
        if p is self.proto:
            return True
        if not self.ext:
            return False
        q = p
        while q is not None:
            if q is self:
                raise type_error("Cyclic __proto__ value")
            q = q.proto
        self.proto = p
        return True

    def get(self, k, recv=None):
        if recv is None:
            recv = self
        o = self
        while o is not None:
            v = o.get_own(k)
            if v is not MISSING:
                if type(v) is Prop:
                    if v.acc:
                        return v.g.fn(recv) if v.g else None
                    return v.v
                return v
            o = o.proto
            if type(o) is JSProxy:
                return o.get(k, recv)
        return None

    def set(self, k, v, recv=None):
        """[[Set]]: returns False when the assignment is not allowed."""
        if recv is None:
            recv = self
        o = self
        while o is not None:
            p = o.get_own(k)
            if p is not MISSING:
                if type(p) is Prop:
                    if p.acc:
                        if p.s is None:
                            return False
                        p.s.fn(recv, v)
                        return True
                    if not p.w:
                        return False
                break
            o = o.proto
            if type(o) is JSProxy:
                return o.set(k, v, recv)
        if not isinstance(recv, JSObject):
            return False
        if o is not recv:
            p = recv.get_own(k)
            if type(p) is Prop and (p.acc or not p.w):
                return False
        if p is MISSING or (o is not recv and recv.get_own(k) is MISSING):
            if not recv.ext:
                return False
            return recv.put_own(k, v) is not False
        if type(p) is Prop:
            p.v = v
            return recv.put_own(k, p) is not False
        return recv.put_own(k, v) is not False

    def has(self, k):
        o = self
        while o is not None:
            if o.get_own(k) is not MISSING:
                return True
            o = o.proto
            if type(o) is JSProxy:
                return o.has(k)
        return False

    def delete(self, k):
        p = self.get_own(k)
        if p is MISSING:
            return True
        if type(p) is Prop and not p.c:
            return False
        self.del_own(k)
        return True

    def define(self, k, d):
        """[[DefineOwnProperty]] with a partial descriptor dict (v w e c g s)."""
        old = self.get_own(k)
        if old is MISSING:
            if not self.ext:
                return False
            if "g" in d or "s" in d:
                p = Prop(None, False, d.get("e", False), d.get("c", False), d.get("g"), d.get("s"), True)
            else:
                p = Prop(d.get("v"), d.get("w", False), d.get("e", False), d.get("c", False))
        else:
            o = old if type(old) is Prop else Prop(old)
            if not o.c:
                if d.get("c") or ("e" in d and d["e"] != o.e):
                    return False
                if o.acc:
                    if "v" in d or "w" in d or ("g" in d and d["g"] is not o.g) or ("s" in d and d["s"] is not o.s):
                        return False
                elif "g" in d or "s" in d:
                    return False
                elif not o.w and (d.get("w") or ("v" in d and not same_value(d["v"], o.v))):
                    return False
            if "g" in d or "s" in d:
                p = Prop(None, False, d.get("e", o.e), d.get("c", o.c), d.get("g", o.g), d.get("s", o.s), True)
            elif o.acc and not ("v" in d or "w" in d):
                p = Prop(None, False, d.get("e", o.e), d.get("c", o.c), o.g, o.s, True)
            else:
                p = Prop(d.get("v", o.v), d.get("w", False if o.acc else o.w), d.get("e", o.e), d.get("c", o.c))
        if not p.acc and p.w and p.e and p.c:
            p = p.v
        return self.put_own(k, p) is not False

    def prevent_ext(self):
        self.ext = False
        return True

    def is_ext(self):
        return self.ext


class JSArray(JSObject):
    __slots__ = ("arr", "level")     # level: 0 normal, 1 sealed, 2 frozen
    exotic = True
    cls = "Array"

    def __init__(self, arr, proto=None):
        self.props = {}
        self.proto = proto or ArrayProto
        self.ext = True
        self.arr = arr
        self.level = 0

    def get_own(self, k):
        if type(k) is str:
            if k == "length":
                return Prop(float(len(self.arr)), self.level < 2, False, False)
            if k and "0" <= k[0] <= "9" and is_index(k):
                i = int(k)
                if i < len(self.arr):
                    v = self.arr[i]
                    if v is HOLE:
                        return MISSING
                    return v if not self.level else Prop(v, self.level < 2, True, False)
                return MISSING
        return self.props.get(k, MISSING)

    def put_own(self, k, p):
        if type(k) is str:
            if k == "length":
                v = p.v if type(p) is Prop else p
                if type(p) is Prop and not p.w and self.level < 2:
                    self.ext = False
                return self.set_len(v)
            if k and "0" <= k[0] <= "9" and is_index(k):
                if type(p) is Prop:
                    if p.acc:
                        raise type_error("Accessors on array elements are not supported by this engine")
                    p = p.v
                self.put_index(int(k), p)
                return True
        self.props[k] = p
        return True

    def set_len(self, v):
        n = to_num(v)
        if not (0 <= n < 4294967296 and n == int(n)):
            raise range_error("Invalid array length")
        if self.level:
            return False
        n = int(n)
        arr = self.arr
        if n <= len(arr):
            del arr[n:]
        else:
            grow(arr, n)
        return True

    def put_index(self, i, v):
        arr = self.arr
        if i < len(arr):
            arr[i] = v
        else:
            if i > len(arr):
                grow(arr, i)
            arr.append(v)

    def del_own(self, k):
        if type(k) is str and k and is_index(k):
            self.arr[int(k)] = HOLE
        else:
            self.props.pop(k, None)

    def keys(self):
        return [str(i) for i, v in enumerate(self.arr) if v is not HOLE] + ["length"] + order_keys(self.props)


def grow(arr, n):
    if n - len(arr) > 50_000_000:
        raise range_error("Invalid array length")
    arr.extend([HOLE] * (n - len(arr)))


class JSArguments(JSArray):
    __slots__ = ()
    cls = "Arguments"


class JSFunction(JSObject):
    """fn is what a plain call runs; body is what `new` runs."""
    __slots__ = ("fn", "body", "info", "ctor", "init", "privs", "_props")
    cls = "Function"

    def __init__(self, fn, info, proto=None):
        self.fn = self.body = fn
        self.info = info
        self.ctor = None        # native constructor: ctor(new_target, *args)
        self.init = None        # class field initializer
        self.privs = None
        self._props = None
        self.proto = proto or FunctionProto
        self.ext = True

    @property
    def props(self):
        """Own properties are created on first use; most closures never need them."""
        p = self._props
        if p is None:
            i = self.info
            p = self._props = {"length": Prop(float(i.length), False, False, True),
                               "name": Prop(i.name, False, False, True)}
            if i.gen:
                p["prototype"] = Prop(JSObject(AsyncGeneratorProto if i.is_async else GeneratorProto),
                                      True, False, False)
            elif i.kind == "function" and not i.is_async:
                o = JSObject(ObjectProto)
                o.props["constructor"] = hidden(self)
                p["prototype"] = Prop(o, True, False, False)
        return p


class JSError(JSObject):
    __slots__ = ("frames",)
    cls = "Error"

    def __init__(self, proto):
        super().__init__(proto)
        self.frames = ""


class JSWrapper(JSObject):
    """Boxed primitive (new Number(1), Object("x"))."""
    __slots__ = ("value", "cls")
    exotic = True

    def __init__(self, value, proto, cls):
        super().__init__(proto)
        self.value = value
        self.cls = cls

    def get_own(self, k):
        if type(self.value) is str and type(k) is str:
            if k == "length":
                return Prop(float(len(self.value)), False, False, False)
            if k and is_index(k) and int(k) < len(self.value):
                return Prop(self.value[int(k)], False, True, False)
        return self.props.get(k, MISSING)

    def keys(self):
        own = order_keys(self.props)
        if type(self.value) is str:
            return [str(i) for i in range(len(self.value))] + ["length"] + own
        return own


class JSRegExp(JSObject):
    __slots__ = ("source", "flags", "pat", "groups")
    cls = "RegExp"


class JSDate(JSObject):
    __slots__ = ("t",)
    cls = "Date"


class JSPromise(JSObject):
    __slots__ = ("state", "value", "reactions", "handled")
    cls = "Promise"


class JSMap(JSObject):
    """Map or Set. Entries form a linked list so iteration survives mutation."""
    __slots__ = ("index", "head", "tail", "cls")

    def __init__(self, proto, cls):
        super().__init__(proto)
        self.cls = cls
        self.clear()

    def clear(self):
        old = getattr(self, "head", None)
        # entry: [key, value, next, prev, alive]
        self.head = self.tail = [None, None, None, None, True]
        self.index = {}
        while old:
            nxt = old[2]
            old[2], old[3], old[4] = None, self.head, False
            old = nxt

    def put(self, k, v):
        mk = map_key(k)
        e = self.index.get(mk)
        if e:
            e[1] = v
        else:
            e = [0.0 if type(k) is float and k == 0 else k, v, None, self.tail, True]
            self.tail[2] = e
            self.tail = self.index[mk] = e

    def remove(self, k):
        e = self.index.pop(map_key(k), None)
        if e is None:
            return False
        e[3][2] = e[2]
        if e[2]:
            e[2][3] = e[3]
        else:
            self.tail = e[3]
        e[4] = False
        return True

    def entries(self):
        e = self.head
        while True:
            while not e[4]:
                e = e[3]
            e = e[2]
            if e is None:
                return
            yield e


class JSWeak(JSObject):
    __slots__ = ("data", "cls")


class JSPyIter(JSObject):
    """JavaScript iterator backed by a Python iterator."""
    __slots__ = ("it",)
    cls = "Iterator"

    def __init__(self, it, proto):
        super().__init__(proto)
        self.it = it


class JSGenerator(JSObject):
    __slots__ = ("gen", "running", "started")
    cls = "Generator"


class JSAsyncGenerator(JSObject):
    __slots__ = ("gen", "queue", "running", "started")
    cls = "AsyncGenerator"


class JSBuffer(JSObject):
    __slots__ = ("data",)
    cls = "ArrayBuffer"


TYPED = {}      # kind -> (struct code, size, converter); filled in by builtins.py


class JSTyped(JSObject):
    __slots__ = ("buf", "off", "n", "kind", "cls", "view", "conv")
    exotic = True

    def __init__(self, proto, kind, buf, off, n):
        super().__init__(proto)
        code, size, self.conv = TYPED[kind]
        self.kind = self.cls = kind
        self.buf, self.off, self.n = buf, off, n
        self.view = memoryview(buf.data)[off:off + n * size].cast(code)

    def at(self, i):
        return self.view[i] if self.kind[:3] == "Big" else float(self.view[i])

    def put_at(self, i, v):
        v = self.conv(v)
        if i < self.n:
            self.view[i] = v

    def get_own(self, k):
        if type(k) is str and k and is_index(k):
            return self.at(int(k)) if int(k) < self.n else MISSING
        return self.props.get(k, MISSING)

    def put_own(self, k, p):
        if type(k) is str and k and is_index(k):
            self.put_at(int(k), p.v if type(p) is Prop else p)
        else:
            self.props[k] = p
        return True

    def keys(self):
        return [str(i) for i in range(self.n)] + order_keys(self.props)


class JSProxy(JSObject):
    __slots__ = ("target", "handler")

    def __init__(self, target, handler):
        self.target, self.handler = target, handler

    # Fast paths read .props and .proto directly; raising here sends them to get()/set()
    @property
    def props(self):
        raise AttributeError("props")

    @property
    def proto(self):
        return self.get_proto()

    @property
    def ext(self):
        return self.is_ext()

    @property
    def cls(self):
        return self.target.cls

    def trap(self, name):
        if self.handler is None:
            raise type_error(f"Cannot perform '{name}' on a proxy that has been revoked")
        f = getn(self.handler, name)
        if f is None or f is null:
            return None
        return lambda *a: f.fn(self.handler, self.target, *a)

    def get(self, k, recv=None):
        t = self.trap("get")
        if t is None:
            return self.target.get(k, recv or self)
        v = t(k, recv or self)
        p = self.target.get_own(k)
        if type(p) is Prop and not p.c and not p.acc and not p.w and not same_value(p.v, v):
            raise type_error(f"'get' on proxy: property '{keystr(k)}' is a read-only and non-configurable data "
                             "property on the proxy target but the proxy did not return its actual value")
        return v

    def set(self, k, v, recv=None):
        t = self.trap("set")
        if t is None:
            return self.target.set(k, v, recv or self)
        return truthy(t(k, v, recv or self))

    def has(self, k):
        t = self.trap("has")
        return self.target.has(k) if t is None else truthy(t(k))

    def delete(self, k):
        t = self.trap("deleteProperty")
        return self.target.delete(k) if t is None else truthy(t(k))

    def get_own(self, k):
        t = self.trap("getOwnPropertyDescriptor")
        if t is None:
            return self.target.get_own(k)
        d = t(k)
        if d is None:
            return MISSING
        d = to_desc(d)
        return Prop(d.get("v"), d.get("w", False), d.get("e", False), d.get("c", False), d.get("g"), d.get("s"),
                    "g" in d or "s" in d)

    def define(self, k, d):
        t = self.trap("defineProperty")
        return self.target.define(k, d) if t is None else truthy(t(k, from_desc(d)))

    def put_own(self, k, p):
        # Reached when the proxy is the receiver of a [[Set]]
        return self.define(k, {"v": p.v if type(p) is Prop else p} if self.get_own(k) is not MISSING
                           else {"v": p, "w": True, "e": True, "c": True})

    def keys(self):
        t = self.trap("ownKeys")
        return self.target.keys() if t is None else list(iterof(t()))

    def get_proto(self):
        t = self.trap("getPrototypeOf")
        if t is None:
            return self.target.get_proto()
        p = t()
        return None if p is null else p

    def set_proto(self, p):
        t = self.trap("setPrototypeOf")
        return self.target.set_proto(p) if t is None else truthy(t(null if p is None else p))

    def is_ext(self):
        t = self.trap("isExtensible")
        return self.target.is_ext() if t is None else truthy(t())

    def prevent_ext(self):
        t = self.trap("preventExtensions")
        return self.target.prevent_ext() if t is None else truthy(t())


class JSCallableProxy(JSProxy):
    __slots__ = ()

    def fn(self, this, *args):
        t = self.trap("apply")
        return self.target.fn(this, *args) if t is None else t(this, mka(list(args)))


class GlobalDict(dict):
    """Global variables. Plain values live in the dict itself so generated code can
    use G['x']; accessors and read-only properties live in `special`."""
    def __init__(self):
        self.special = {}

    def __missing__(self, k):
        p = self.special.get(k)
        if p is not None:
            return (p.g.fn(GLOBAL) if p.g else None) if p.acc else p.v
        lex = "L_" + _mangle(k)
        if lex in R.ns:
            return R.ns[lex]
        if k in R.lexicals:
            raise reference_error(f"Cannot access '{k}' before initialization")
        if GLOBAL.proto.has(k):
            return GLOBAL.get(k)
        raise reference_error(f"{k} is not defined")


def _mangle(k):
    from .scopes import mangle
    return mangle(k)


class JSGlobal(JSObject):
    __slots__ = ("hidden",)

    def __init__(self, proto):
        self.proto = proto
        self.ext = True
        self.hidden = set()     # names of non-enumerable plain values

    @property
    def props(self):
        raise AttributeError("props")

    def get_own(self, k):
        v = G.get(k, MISSING)
        if v is MISSING:
            return G.special.get(k, MISSING)
        return hidden(v) if k in self.hidden else v

    def put_own(self, k, p):
        self.hidden.discard(k)
        if type(p) is Prop:
            if p.acc or not p.w or not p.c:
                G.pop(k, None)
                G.special[k] = p
                return True
            if not p.e:
                self.hidden.add(k)
            p = p.v
        G.special.pop(k, None)
        G[k] = p
        return True

    def del_own(self, k):
        G.pop(k, None)
        G.special.pop(k, None)
        self.hidden.discard(k)

    def keys(self):
        return order_keys([*G, *G.special])


ObjectProto = JSObject(None)
_finfo = Info()
_finfo.name, _finfo.length, _finfo.kind, _finfo.gen, _finfo.is_async = "", 0, "native", False, False
_finfo.strict, _finfo.uses_nt, _finfo.src = True, False, None
FunctionProto = JSFunction(lambda this=None, *_: None, _finfo, ObjectProto)
ArrayProto = JSArray([], ObjectProto)
IteratorProto = JSObject(ObjectProto)
AsyncIteratorProto = JSObject(ObjectProto)
GeneratorProto = JSObject(IteratorProto)
AsyncGeneratorProto = JSObject(AsyncIteratorProto)
PROTO = {"Object": ObjectProto, "Function": FunctionProto, "Array": ArrayProto}
G = GlobalDict()
GLOBAL = JSGlobal(ObjectProto)


def isobj(v):
    return isinstance(v, JSObject)


def callable_(v):
    return isinstance(v, (JSFunction, JSCallableProxy))


def native(name, fn, length=0, ctor=None):
    i = Info()
    i.name, i.length, i.kind, i.gen, i.is_async = name, length, "native", False, False
    i.strict, i.uses_nt, i.src = True, False, None
    f = JSFunction(fn, i)
    f.ctor = ctor
    return f


# --- conversions --------------------------------------------------------------------

def truthy(v):
    return True if v and v == v else False


def to_display(v):
    """Short text for error messages."""
    if v is None:
        return "undefined"
    if type(v) is str:
        return '"' + v + '"'
    if isinstance(v, JSFunction):
        return fn_source(v)
    if isinstance(v, JSError):
        return error_to_string(v)
    if isinstance(v, JSArray):
        return "[object Array]"
    if isinstance(v, JSObject):
        return "#<" + (class_name(v) or "Object") + ">"
    if isinstance(v, Symbol):
        return repr(v)
    return tostr(v)


def class_name(o):
    p = o.get_proto()
    while p is not None:
        c = p.get_own("constructor")
        c = c.v if type(c) is Prop else c
        if isinstance(c, JSFunction):
            n = c.get("name")
            if type(n) is str and n:
                return n
        p = p.get_proto()
    return ""


def fn_source(f):
    i = getattr(f, "info", None)
    if i is None or i.src is None:
        return f"function {i.name if i else ''}() {{ [native code] }}"
    return i.src[i.start:i.stop]


def error_to_string(e):
    name, msg = e.get("name"), e.get("message")
    name = "Error" if name is None else tostr(name)
    msg = "" if msg is None else tostr(msg)
    return f"{name}: {msg}" if name and msg else name or msg


def toprim(o, hint="default"):
    f = getp(o, SYM_PRIM)
    if f is not None and f is not null:
        r = f.fn(o, hint)
        if not isinstance(r, JSObject):
            return r
    else:
        for name in ("toString", "valueOf") if hint == "string" else ("valueOf", "toString"):
            f = getn(o, name)
            if callable_(f):
                r = f.fn(o)
                if not isinstance(r, JSObject):
                    return r
    raise type_error("Cannot convert object to primitive value")


def tostr(v):
    t = type(v)
    if t is str:
        return v
    if t is float:
        return num_to_str(v)
    if t is bool:
        return "true" if v else "false"
    if v is None:
        return "undefined"
    if v is null:
        return "null"
    if t is int:
        return bigstr(v)
    if t is Symbol:
        raise type_error("Cannot convert a Symbol value to a string")
    return tostr(toprim(v, "string"))


tstr = tostr


def bigstr(v):
    try:
        return str(v)
    except ValueError:      # over Python's int -> str digit limit
        import decimal
        with decimal.localcontext(prec=decimal.MAX_PREC, Emax=decimal.MAX_EMAX):
            return str(decimal.Decimal(v))


def to_num(v):
    t = type(v)
    if t is float:
        return v
    if t is str:
        return str_to_num(v)
    if t is bool:
        return 1.0 if v else 0.0
    if v is None:
        return nan
    if v is null:
        return 0.0
    if t is int:
        raise type_error("Cannot convert a BigInt value to a number")
    if t is Symbol:
        raise type_error("Cannot convert a Symbol value to a number")
    return to_num(toprim(v, "number"))


tonum = to_num


def tonumeric(v):
    if type(v) is float:
        return v
    if isinstance(v, JSObject):
        v = toprim(v, "number")
    return v if type(v) is int else to_num(v)


def toint(v, default=0):
    """ToIntegerOrInfinity as int (or +-inf as float)."""
    if v is None:
        return default
    v = to_num(v)
    if v != v:
        return 0
    return v if v in (inf, -inf) else int(v)


def to_length(v):
    n = toint(v)
    return 0 if n <= 0 else min(n, 9007199254740991)


def int32(v):
    if type(v) is not float:
        v = to_num(v)
    try:
        n = int(v)
    except (ValueError, OverflowError):
        return 0
    if -2147483648 <= n <= 2147483647:
        return n
    n &= 0xFFFFFFFF
    return n - 0x100000000 if n & 0x80000000 else n


def tokey(k):
    t = type(k)
    if t is str or t is Symbol:
        return k
    if t is float:
        return num_to_str(k)
    if isinstance(k, JSObject):
        k = toprim(k, "string")
        return k if type(k) is Symbol else tostr(k)
    return tostr(k)


def pkey(k):
    return k if type(k) is float else tokey(k)


def keystr(k):
    return repr(k) if type(k) is Symbol else k


def toobj(v):
    if isinstance(v, JSObject):
        return v
    if v is None or v is null:
        raise type_error("Cannot convert undefined or null to object")
    name = {str: "String", float: "Number", bool: "Boolean", int: "BigInt", Symbol: "Symbol"}[type(v)]
    return JSWrapper(v, PROTO[name], name)


# --- property access --------------------------------------------------------------------

def prim_proto(o, k, verb="read"):
    t = type(o)
    if t is str:
        return PROTO["String"]
    if t is float:
        return PROTO["Number"]
    if t is bool:
        return PROTO["Boolean"]
    if t is int:
        return PROTO["BigInt"]
    if t is Symbol:
        return PROTO["Symbol"]
    if o is None or o is null:
        word = "undefined" if o is None else "null"
        if verb == "read":
            raise type_error(f"Cannot read properties of {word} (reading '{keystr(tokey(k))}')")
        raise type_error(f"Cannot set properties of {word} (setting '{keystr(tokey(k))}')")
    raise AssertionError(f"not a JavaScript value: {o!r}")


def getn(o, k):
    """o.k for a constant name other than length."""
    try:
        p = o
        v = p.props.get(k, MISSING)
        while v is MISSING:
            p = p.proto
            if p is None:
                return o.get(k) if o.exotic else None
            v = p.props.get(k, MISSING)
    except AttributeError as e:
        if e.name not in ("props", None):
            raise
        if isinstance(o, JSObject):
            return o.get(k)
        return prim_proto(o, k).get(k, o)
    if type(v) is Prop:
        if v.acc:
            return v.g.fn(o) if v.g else None
        return v.v
    return v


def getlen(o):
    if type(o) is JSArray:
        return float(len(o.arr))
    if type(o) is str:
        return float(len(o))
    if isinstance(o, JSObject):
        return o.get("length")
    return prim_proto(o, "length").get("length", o)


def getp(o, k):
    if type(k) is float:
        if type(o) is JSArray:
            if 0.0 <= k < len(o.arr):
                i = int(k)
                if i == k:
                    v = o.arr[i]
                    if v is not HOLE:
                        return v
        elif type(o) is str:
            if 0.0 <= k < len(o):
                i = int(k)
                if i == k:
                    return o[i]
            return None
        elif type(o) is JSTyped:
            return o.at(int(k)) if 0 <= k < o.n and k == int(k) else None
        if o is not None and o is not null:
            k = num_to_str(k)
    elif type(k) is not str and type(k) is not Symbol:
        if o is None or o is null:
            prim_proto(o, k)
        k = tokey(k)
    if k == "length":
        return getlen(o)
    if type(o) is str and type(k) is str and is_index(k or "x"):
        return o[int(k)] if int(k) < len(o) else None
    return getn(o, k)


def setp(o, k, v):
    if type(k) is float and type(o) is JSArray and 0.0 <= k < len(o.arr) and not o.level and k == int(k):
        o.arr[int(k)] = v
    else:
        put(o, k, v)
    return v


def setps(o, k, v):
    if type(k) is float and type(o) is JSArray and 0.0 <= k < len(o.arr) and not o.level and k == int(k):
        o.arr[int(k)] = v
    elif not put(o, k, v):
        k = tokey(k)
        if not isinstance(o, JSObject):
            raise type_error(f"Cannot create property '{keystr(k)}' on {typeof(o)} '{tostr(o)}'")
        p = o
        while p is not None and p.get_own(k) is MISSING:
            p = p.proto
        if p is None:
            raise type_error(f"Cannot add property {keystr(k)}, object is not extensible")
        if p.get_own(k).acc if type(p.get_own(k)) is Prop else False:
            raise type_error(f"Cannot set property {keystr(k)} of {to_display(o)} which has only a getter")
        raise type_error(f"Cannot assign to read only property '{keystr(k)}' of object '{to_display(o)}'")
    return v


def put(o, k, v):
    t = type(k)
    if t is float:
        if type(o) is JSArray and k >= 0.0 and not o.level:
            i = int(k) if k < 4294967295 else -1
            if i == k:
                arr = o.arr
                if i < len(arr):
                    arr[i] = v
                    return True
                if o.ext:
                    if i > len(arr):
                        grow(arr, i)
                    arr.append(v)
                    return True
                return False
        elif type(o) is JSTyped:
            if k == int(k) and 0 <= k:
                o.put_at(int(k), v)
            return True
        k = num_to_str(k) if o is not None and o is not null else k
    elif t is not str and t is not Symbol:
        k = tokey(k)
    if type(o) is JSObject:
        old = o.props.get(k, MISSING)
        if old is MISSING:
            # Add a property, unless something on the prototype chain has a say in it
            p = o.proto
            while type(p) is JSObject and k not in p.props:
                p = p.proto
            if p is None and o.ext:
                o.props[k] = v
                return True
        elif type(old) is not Prop:
            o.props[k] = v
            return True
    if isinstance(o, JSObject):
        return o.set(k, v)
    return prim_proto(o, k, "set").set(k, v, o)


def delete(o, k, strict):
    o = toobj(o)
    k = tokey(k)
    if type(o) is JSArray and o.level:
        ok = o.get_own(k) is MISSING
    else:
        ok = o.delete(k)
    if not ok and strict:
        raise type_error(f"Cannot delete property '{keystr(k)}' of {to_display(o)}")
    return ok


def getsuper(home, k, this):
    p = home.get_proto()
    return p.get(tokey(k), this) if p is not None else None


def setsuper(home, k, v, this):
    p = home.get_proto()
    (p or this).set(tokey(k), v, this)
    return v


def in_(k, o):
    if not isinstance(o, JSObject):
        raise type_error(f"Cannot use 'in' operator to search for '{tostr(k)}' in {tostr(o)}")
    return o.has(tokey(k))


def getpriv(o, k):
    p = o.props.get(k, MISSING) if isinstance(o, JSObject) and not isinstance(o, JSProxy) else MISSING
    if p is MISSING:
        if k.owner is not None:
            raise type_error(f"Receiver must be an instance of class {k.owner or 'anonymous'}")
        raise type_error(f"Cannot read private member {k.name} from an object whose class did not declare it")
    if type(p) is Prop:
        if p.acc:
            if p.g is None:
                raise type_error(f"'{k.name}' was defined without a getter")
            return p.g.fn(o)
        return p.v
    return p


def setpriv(o, k, v):
    p = o.props.get(k, MISSING) if isinstance(o, JSObject) and not isinstance(o, JSProxy) else MISSING
    if p is MISSING:
        raise type_error(f"Cannot write private member {k.name} to an object whose class did not declare it")
    if type(p) is Prop:
        if p.acc and p.s:
            p.s.fn(o, v)
            return v
        raise type_error(f"'{k.name}' was defined without a setter" if p.acc
                         else f"Private method '{k.name}' is not writable")
    o.props[k] = v
    return v


def haspriv(k, o):
    if not isinstance(o, JSObject):
        raise type_error(f"Cannot use 'in' operator to search for '{k.name}' in {tostr(o)}")
    return not isinstance(o, JSProxy) and k in o.props


def addpriv(o, k, v):
    if k in o.props:
        raise type_error("Cannot initialize " + k.name + " twice on the same object")
    o.props[k] = v


def deffield(o, k, v):
    if not o.define(k, {"v": v, "w": True, "e": True, "c": True}):
        raise type_error(f"Cannot redefine property: {keystr(k)}")


# --- globals ----------------------------------------------------------------------------

def setg(k, v, strict):
    if k in G:
        G[k] = v
        return v
    lex = "L_" + _mangle(k)
    if k in R.lexicals:
        if lex not in R.ns:
            raise reference_error(f"Cannot access '{k}' before initialization")
        if R.lexicals[k] == "const":
            constasg(v)
        R.ns[lex] = v
        return v
    if strict and not GLOBAL.has(k):
        raise reference_error(f"{k} is not defined")
    if not GLOBAL.set(k, v) and strict:
        raise type_error(f"Cannot assign to read only property '{k}' of object '#<Object>'")
    return v


def setlex(py, v):
    if py not in R.ns:
        raise reference_error(f"Cannot access '{R.names[py]}' before initialization")
    R.ns[py] = v
    return v


def declvar(k, is_fn):
    if k not in G and k not in G.special:
        G[k] = None


def typeofg(k):
    if k not in G and k not in G.special and not GLOBAL.has(k) and k not in R.lexicals:
        return "undefined"
    return typeof(G[k])


def constasg(v):
    raise type_error("Assignment to constant variable.")


# --- operators ----------------------------------------------------------------------------

def typeof(v):
    t = type(v)
    if t is str:
        return "string"
    if t is float:
        return "number"
    if t is bool:
        return "boolean"
    if v is None:
        return "undefined"
    if t is int:
        return "bigint"
    if t is Symbol:
        return "symbol"
    return "function" if callable_(v) else "object"


def isnil(v):
    return v is None or v is null


def add(a, b):
    ta, tb = type(a), type(b)
    if ta is tb and (ta is float or ta is str):
        return a + b
    if isinstance(a, JSObject):
        a = toprim(a)
    if isinstance(b, JSObject):
        b = toprim(b)
    if type(a) is str or type(b) is str:
        r = tostr(a) + tostr(b)
        if len(r) > 536870888:
            raise range_error("Invalid string length")
        return r
    a, b = numeric_pair(a, b)
    return a + b


def addn(a, b, *rest):
    a = add(a, b)
    for x in rest:
        a = a + x if type(a) is str and type(x) is str else add(a, x)
    return a


def numeric_pair(a, b):
    a, b = tonumeric(a), tonumeric(b)
    if type(a) is not type(b):
        raise type_error("Cannot mix BigInt and other types, use explicit conversions")
    return a, b


def sub(a, b):
    if type(a) is not float or type(b) is not float:
        a, b = numeric_pair(a, b)
    return a - b


def mul(a, b):
    if type(a) is not float or type(b) is not float:
        a, b = numeric_pair(a, b)
    return a * b


def div(a, b):
    if type(a) is not float or type(b) is not float:
        a, b = numeric_pair(a, b)
        if type(a) is int:
            if b == 0:
                raise range_error("Division by zero")
            q = abs(a) // abs(b)
            return q if (a < 0) == (b < 0) else -q
    if b:
        return a / b
    if a != a or a == 0 or b != b:
        return nan
    return math.copysign(inf, a) * math.copysign(1.0, b)


def mod(a, b):
    if type(a) is not float or type(b) is not float:
        a, b = numeric_pair(a, b)
        if type(a) is int:
            if b == 0:
                raise range_error("Division by zero")
            r = abs(a) % abs(b)
            return -r if a < 0 else r
    if b == 0 or a - a != 0 or b != b:
        return nan
    return math.fmod(a, b)


def pow_(a, b):
    if type(a) is not float or type(b) is not float:
        a, b = numeric_pair(a, b)
        if type(a) is int:
            if b < 0:
                raise range_error("Exponent must be non-negative")
            return a ** b
    if b != b or (abs(a) == 1 and abs(b) == inf):
        return nan
    try:
        return math.pow(a, b)
    except OverflowError:
        return -inf if a < 0 and math.fmod(b, 2) else inf
    except ValueError:
        if a == 0:
            return -inf if math.copysign(1, a) < 0 and abs(math.fmod(b, 2)) == 1 else inf
        return nan


def bits(op):
    def f(a, b):
        if type(a) is not float or type(b) is not float:
            a, b = numeric_pair(a, b)
            if type(a) is int:
                return op(a, b)
        return float(op(int32(a), int32(b)))
    return f


bor = bits(lambda a, b: a | b)
band = bits(lambda a, b: a & b)
bxor = bits(lambda a, b: a ^ b)


def shl(a, b):
    a, b = numeric_pair(a, b)
    if type(a) is int:
        return a << b if b >= 0 else a >> -b
    return float(int32(float((int32(a) << (int32(b) & 31)) & 0xFFFFFFFF)))


def shr(a, b):
    a, b = numeric_pair(a, b)
    if type(a) is int:
        return a >> b if b >= 0 else a << -b
    return float(int32(a) >> (int32(b) & 31))


def ushr(a, b):
    a, b = numeric_pair(a, b)
    if type(a) is int:
        raise type_error("BigInts have no unsigned right shift, use >> instead")
    return float((int32(a) & 0xFFFFFFFF) >> (int32(b) & 31))


def bnot(a):
    a = tonumeric(a)
    return ~a if type(a) is int else float(~int32(a))


def neg(a):
    return -tonumeric(a)


def inc(a):
    a = tonumeric(a)
    return a + 1.0 if type(a) is float else a + 1


def dec(a):
    a = tonumeric(a)
    return a - 1.0 if type(a) is float else a - 1


def seq(a, b):
    return type(a) is type(b) and a == b


def same_value(a, b):
    if type(a) is float and type(b) is float:
        return (a == b and math.copysign(1, a) == math.copysign(1, b)) or (a != a and b != b)
    return seq(a, b)


def same_zero(a, b):
    return seq(a, b) or (type(a) is float and type(b) is float and a != a and b != b)


def eq(a, b):
    ta, tb = type(a), type(b)
    if ta is tb:
        return a == b
    if isnil(a) or isnil(b):
        return isnil(a) and isnil(b)
    oa, ob = isinstance(a, JSObject), isinstance(b, JSObject)
    if oa and ob:
        return a is b
    if oa:
        return eq(toprim(a), b)
    if ob:
        return eq(a, toprim(b))
    if ta is Symbol or tb is Symbol:
        return False
    if ta is int or tb is int:
        x, y = (a, b) if ta is int else (b, a)
        if type(y) is str:
            y = parse_big(y)
            return y is not None and x == y
        return x == to_num(y)
    return to_num(a) == to_num(b)


def parse_big(s):
    s = s.strip()
    try:
        return int(s, 0 if s[:2].lower() in ("0x", "0o", "0b") else 10) if s and "_" not in s else 0 if not s else None
    except ValueError:
        return None


def comparer(op):
    def f(a, b):
        if type(a) is float and type(b) is float:
            return op(a, b)
        if isinstance(a, JSObject):
            a = toprim(a, "number")
        if isinstance(b, JSObject):
            b = toprim(b, "number")
        if type(a) is str and type(b) is str:
            return op(a, b)
        if type(a) is int and type(b) is str:
            b = parse_big(b)
            return b is not None and op(a, b)
        if type(b) is int and type(a) is str:
            a = parse_big(a)
            return a is not None and op(a, b)
        return op(tonumeric(a), tonumeric(b))
    return f


lt = comparer(lambda a, b: a < b)
gt = comparer(lambda a, b: a > b)
le = comparer(lambda a, b: a <= b)
ge = comparer(lambda a, b: a >= b)


def instanceof(v, f):
    if not isinstance(f, JSObject):
        raise type_error("Right-hand side of 'instanceof' is not an object")
    h = getp(f, SYM_HAS)
    if h is not None and h is not R.has_instance:
        return truthy(h.fn(f, v))
    if not callable_(f):
        raise type_error("Right-hand side of 'instanceof' is not callable")
    return ordinary_instance(f, v)


def ordinary_instance(f, v):
    if isinstance(f, JSFunction) and f.info.kind == "bound":
        return instanceof(v, f.info.src)
    if not isinstance(v, JSObject):
        return False
    p = getn(f, "prototype")
    if not isinstance(p, JSObject):
        raise type_error(f"Function has non-object prototype '{tostr(p)}' in instanceof check")
    v = v.get_proto()
    while v is not None:
        if v is p:
            return True
        v = v.get_proto()
    return False


# --- literals ----------------------------------------------------------------------------------

def mka(arr):
    return JSArray(arr)


def mkargs(args):
    a = JSArguments(list(args), ObjectProto)
    a.props[SYM_ITER] = hidden(R.array_values)
    return a


def mko(props):
    o = JSObject(ObjectProto)
    o.props = props
    return o


def mkobj(parts):
    o = JSObject(ObjectProto)
    for kind, k, v in parts:
        if kind == "spread":
            copy_props(o, v)
        elif kind == "proto":
            if isobj(v) or v is null:
                o.proto = None if v is null else v
        elif kind in ("get", "set"):
            def_accessor(o, k, kind, v, True)
            set_name(v, k, kind + " ")
        else:
            if type(v) is JSFunction and not v.info.name and v._props is None:
                set_name(v, k)
            o.props[k] = v
    return o


def set_name(f, k, prefix=""):
    name = f"[{k.desc}]" if type(k) is Symbol and k.desc else "" if type(k) is Symbol else k
    f.props["name"] = Prop(prefix + name, False, False, True)


def def_accessor(o, k, kind, f, enum):
    p = o.props.get(k)
    if type(p) is not Prop or not p.acc:
        p = o.props[k] = Prop(None, False, enum, True, acc=True)
    if kind == "get":
        p.g = f
    else:
        p.s = f


def copy_props(o, v, skip=()):
    if v is None or v is null:
        return o
    v = toobj(v)
    for k in v.keys():
        if k not in skip:
            p = v.get_own(k)
            if p is not MISSING and (type(p) is not Prop or p.e):
                o.props[k] = v.get(k)
    return o


def objrest(v, skip):
    return copy_props(JSObject(ObjectProto), v, [tokey(k) for k in skip])


def reqobj(v, key=None):
    if v is None or v is null:
        if key is not None:
            raise type_error(f"Cannot destructure property '{key}' of '{tostr(v)}' as it is {tostr(v)}.")
        raise type_error(f"Cannot destructure '{tostr(v)}' as it is {tostr(v)}.")
    return v


def unpack(v, n, rest):
    """First n values of an iterable, plus an array of the others if rest."""
    if type(v) is JSArray and plain_iter(v):
        arr = [None if x is HOLE else x for x in (v.arr if rest else v.arr[:n])]
    else:
        arr = []
        it = iterof(v)
        if rest:
            arr.extend(it)
        elif n:
            for x in it:
                arr.append(x)
                if len(arr) == n:
                    break
        it.close()
    if rest:
        tail = mka(arr[n:])
        del arr[n:]
    arr.extend([None] * (n - len(arr)))
    if rest:
        arr.append(tail)
    return arr


def tplobj(site):
    t = R.templates.get(id(site))
    if t is None:
        t = mka(list(site[0]))
        raw = mka(list(site[1]))
        raw.ext = t.ext = False
        raw.level = t.level = 2
        t.props["raw"] = Prop(raw, False, False, False)
        R.templates[id(site)] = t
    return t


# --- functions and classes ----------------------------------------------------------------------

def mkfn(fn, info):
    if info.gen or info.is_async:
        return coroutine_fn(fn, info)
    return JSFunction(fn, info)


def construct(f, *args, nt=None):
    if type(f) is not JSFunction:
        if isinstance(f, JSCallableProxy) and is_ctor(f):
            t = f.trap("construct")
            if t is None:
                return construct(f.target, *args, nt=f.target if nt is None or nt is f else nt)
            r = t(mka(list(args)), nt or f)
            if not isinstance(r, JSObject):
                raise type_error("proxy [[Construct]] must return an object")
            return r
        raise type_error(f"{ctor_text(f)} is not a constructor")
    if nt is None:
        nt = f
    info = f.info
    kind = info.kind
    if kind == "derived":
        if info.uses_nt:
            R.new_target = nt
        return f.body(None, *args)
    if f.ctor:
        return f.ctor(nt, *args)
    if kind not in ("function", "base") or info.gen or info.is_async:
        raise type_error(f"{ctor_text(f)} is not a constructor")
    p = getn(nt, "prototype")
    o = JSObject(p if isinstance(p, JSObject) else ObjectProto)
    if f.init or f.privs:
        init_fields(f, o)
    if info.uses_nt:
        R.new_target = nt
    r = f.body(o, *args)
    return r if isinstance(r, JSObject) else o


def ctor_text(f):
    fr = sys._getframe(2)
    entry = R.positions.get(fr.f_code.co_filename)
    x = entry and code_expr(entry, fr.f_code, fr.f_lasti)
    if isinstance(x, ast.Call) and x.args:
        return js_text(x.args[0])
    return to_display(f)


def is_ctor(f):
    while isinstance(f, JSCallableProxy):
        f = f.target
    return isinstance(f, JSFunction) and (f.ctor is not None or f.info.kind in ("base", "derived") or (
        f.info.kind == "function" and not f.info.gen and not f.info.is_async))


def init_fields(f, o):
    for k, p in f.privs or ():
        addpriv(o, k, p)
    if f.init:
        f.init(o)


def supercall(f, nt, *args):
    parent = f.get_proto()
    if not is_ctor(parent):
        raise type_error("Super constructor " + to_display(parent) + " of anonymous class is not a constructor")
    o = construct(parent, *args, nt=nt)
    if f.init or f.privs:
        init_fields(f, o)
    return o


def mkclass(info, parent, ctor, init, members):
    def refuse(this=None, *_):
        raise type_error(f"Class constructor {info.name} cannot be invoked without 'new'")

    proto_parent, fn_parent = ObjectProto, FunctionProto
    if parent is null:
        proto_parent = None
    elif parent is not MISSING:
        if not is_ctor(parent):
            raise type_error(f"Class extends value {to_display(parent)} is not a constructor or null")
        fn_parent = parent
        proto_parent = getn(parent, "prototype")
        proto_parent = None if proto_parent is null else proto_parent
    f = JSFunction(refuse, info, fn_parent)
    if ctor:
        f.body = ctor
    elif info.kind == "derived":
        f.body = lambda this, *args: supercall(f, R.take_nt(), *args)
    else:
        f.body = lambda this, *args: None
    proto = JSObject(proto_parent)
    proto.props["constructor"] = hidden(f)
    f.props["prototype"] = Prop(proto, False, False, False)
    f.init = init
    privs = {}
    static_privs = {}
    for m in members:
        if len(m) == 1:
            continue
        static, kind, k, fn = m
        if type(k) is PrivName:
            d = static_privs if static else privs
            if kind == "method":
                d[k] = Prop(fn, False, False, False)
            else:
                p = d.setdefault(k, Prop(acc=True))
                setattr(p, kind[0], fn)
            continue
        if not fn.info.name:
            set_name(fn, k)
        o = f if static else proto
        if kind == "method":
            o.props[k] = hidden(fn)
        else:
            def_accessor(o, k, kind, fn, False)
            set_name(fn, k, kind + " ")
    f.privs = list(privs.items()) or None
    f.props.update(static_privs)
    return f


def callm(o, k, *args):
    t = type(o)
    if t is JSArray or t is JSObject:
        # Methods usually sit on the object's prototype
        p = o.proto
        f = o.props.get(k, MISSING)
        if f is MISSING and type(p) in (JSObject, JSArray):
            f = p.props.get(k)
        if type(f) is Prop and not f.acc:
            f = f.v
        if type(f) is JSFunction:
            return f.fn(o, *args)
    f = getn(o, k)
    try:
        fn = f.fn
    except AttributeError:
        raise not_callable(o, k) from None
    return fn(o, *args)


def callc(o, k, *args):
    f = getp(o, k)
    try:
        fn = f.fn
    except AttributeError:
        raise not_callable(o, tokey(k)) from None
    return fn(o, *args)


def not_callable(o, k):
    f = sys._getframe(2)
    entry = R.positions.get(f.f_code.co_filename)
    x = entry and code_expr(entry, f.f_code, f.f_lasti)
    base = js_text(x.args[0]) if isinstance(x, ast.Call) and x.args else to_display(o)
    return type_error(f"{base}.{keystr(k)} is not a function")


# --- iteration -----------------------------------------------------------------------------------

def plain_iter(a):
    """Does array a still use the built-in iterator?"""
    return a.proto is ArrayProto and ArrayProto.props[SYM_ITER].v is R.array_values and not a.props


def list_iter(arr):
    i = 0
    while i < len(arr):
        v = arr[i]
        yield None if v is HOLE else v
        i += 1


def iterof(o):
    """Python generator over a JS iterable. Closing it early calls iterator.return()."""
    if type(o) is JSArray and plain_iter(o):
        return list_iter(o.arr)
    return iter_protocol(get_iterator(o))


def get_iterator(o):
    f = getp(o, SYM_ITER) if o is not None and o is not null else None
    if not callable_(f):
        fr = sys._getframe(2)
        if fr.f_code.co_name == "unpack":
            fr = fr.f_back
        entry = R.positions.get(fr.f_code.co_filename)
        x = entry and code_expr(entry, fr.f_code, fr.f_lasti)
        text = js_text(x.args[0]) if isinstance(x, ast.Call) and x.args else ""
        if text in ("", "(intermediate value)"):
            text = tostr(o) if isnil(o) else f"{typeof(o)} {to_display(o)}"
        raise type_error(f"{text} is not iterable")
    it = f.fn(o)
    if not isinstance(it, JSObject):
        raise type_error(f"Result of the Symbol.iterator method is not an object")
    return it


def iter_protocol(it):
    if type(it) is JSPyIter and not it.props:
        yield from it.it
        return
    nxt = getn(it, "next")
    while True:
        r = nxt.fn(it)
        if not isinstance(r, JSObject):
            raise type_error(f"Iterator result {to_display(r)} is not an object")
        if truthy(getn(r, "done")):
            return
        try:
            yield getn(r, "value")
        except GeneratorExit:
            ret = getn(it, "return")
            if ret is not None and ret is not null:
                ret.fn(it)
            raise


spread = iterof


def forin(o):
    if o is None or o is null:
        return
    o = toobj(o)
    seen = set()
    while o is not None:
        for k in o.keys():
            if type(k) is str and k not in seen:
                p = o.get_own(k)
                if p is MISSING:
                    continue
                seen.add(k)
                if type(p) is not Prop or p.e:
                    yield k
        o = o.get_proto()


def iter_result(v, done):
    return mko({"value": v, "done": done})


def map_key(v):
    t = type(v)
    if t is float:
        return ("n", v) if v == v else "\0nan"
    if t is bool or t is int:
        return (t, v)
    return v


# --- property descriptors ----------------------------------------------------------------------------

def to_desc(o):
    if not isinstance(o, JSObject):
        raise type_error(f"Property description must be an object: {to_display(o)}")
    d = {}
    for name, k in (("enumerable", "e"), ("configurable", "c"), ("writable", "w")):
        if o.has(name):
            d[k] = truthy(o.get(name))
    if o.has("value"):
        d["v"] = o.get("value")
    for name, k in (("get", "g"), ("set", "s")):
        if o.has(name):
            f = o.get(name)
            if f is not None and not callable_(f):
                raise type_error(f"{'Getter' if k == 'g' else 'Setter'} must be a function: {to_display(f)}")
            d[k] = f
    if ("g" in d or "s" in d) and ("v" in d or "w" in d):
        raise type_error("Invalid property descriptor. Cannot both specify accessors and a value or "
                         "writable attribute")
    return d


def from_desc(d):
    names = {"v": "value", "w": "writable", "g": "get", "s": "set", "e": "enumerable", "c": "configurable"}
    return mko({names[k]: d[k] for k in ("v", "w", "g", "s", "e", "c") if k in d})


# --- generators, promises and async functions ----------------------------------------------------------

class Await:
    """Wraps awaited values in async generators, where a bare yield means `yield`."""
    __slots__ = ("v",)

    def __init__(self, v):
        self.v = v


def resume(gen, started, mode, v):
    """Run a Python generator to its next yield. Returns (done, value)."""
    try:
        if mode == "next":
            return False, gen.send(v if started else None)
        if mode == "throw":
            return False, gen.throw(v)
        return False, gen.throw(GenReturn(v))
    except StopIteration as e:
        return True, e.value
    except GenReturn as e:
        return True, e.value


def gen_step(g, mode, v):
    if not isinstance(g, JSGenerator):
        raise type_error(f"{mode} method called on incompatible receiver {to_display(g)}")
    if g.running:
        raise type_error("Generator is already running")
    if g.gen is None or (not g.started and mode != "next"):
        g.gen = None
        if mode == "throw":
            raise JSThrow(v)
        return iter_result(v if mode == "return" else None, True)
    g.running = True
    try:
        done, r = resume(g.gen, g.started, mode, JSThrow(v) if mode == "throw" else v)
    except BaseException:
        g.gen = None
        raise
    finally:
        g.running = False
        g.started = True
    if done:
        g.gen = None
    return iter_result(r, done)


def yieldstar(o):
    it = get_iterator(o)
    nxt = getn(it, "next")
    sent, mode = None, "next"
    while True:
        if mode == "next":
            r = nxt.fn(it, sent)
        else:
            f = getn(it, mode)
            if f is None or f is null:
                if mode == "return":
                    raise GenReturn(sent)
                raise type_error("The iterator does not provide a 'throw' method")
            r = f.fn(it, sent)
        if not isinstance(r, JSObject):
            raise type_error(f"Iterator result {to_display(r)} is not an object")
        if truthy(getn(r, "done")):
            if mode == "return":
                raise GenReturn(getn(r, "value"))
            return getn(r, "value")
        try:
            sent, mode = (yield getn(r, "value")), "next"
        except JSThrow as e:
            sent, mode = e.value, "throw"
        except GenReturn as e:
            sent, mode = e.value, "return"


class AsyncIter:
    """Iterator used by for-await and yield* in async generators."""
    def __init__(self, o):
        f = getp(o, SYM_ASYNC_ITER)
        self.sync = f is None or f is null
        self.it = get_iterator(o) if self.sync else f.fn(o)
        self.next = getn(self.it, "next")
        self.done = False       # finished or failed, so there is nothing to close

    def more(self, r):
        if not isinstance(r, JSObject):
            raise type_error(f"Iterator result {to_display(r)} is not an object")
        self.result = r
        self.done = truthy(getn(r, "done"))
        return not self.done

    def close(self):
        f = getn(self.it, "return")
        return None if f is None or f is null else f.fn(self.it)

    def step(self):
        self.done = True
        r = self.next.fn(self.it)
        if not self.sync:
            return r
        if truthy(getn(r, "done")):
            return r
        return promise_then(to_promise(getn(r, "value")), lambda v: iter_result(v, False), None)


asynciter = AsyncIter


def ayieldstar(o):
    it = AsyncIter(o)
    while True:
        r = yield Await(it.step())
        if truthy(getn(r, "done")):
            return getn(r, "value")
        yield getn(r, "value")


def coroutine_fn(fn, info):
    if not info.gen:
        def start(this=None, *args):
            p = new_promise()
            gen = fn(this, *args)
            async_step(gen, p, None, "next")
            return p
    elif info.is_async:
        def start(this=None, *args):
            proto = getn(f, "prototype")
            g = JSAsyncGenerator(proto if isobj(proto) else AsyncGeneratorProto)
            g.gen, g.queue, g.running, g.started = fn(this, *args), [], False, False
            return g
    else:
        def start(this=None, *args):
            proto = getn(f, "prototype")
            g = JSGenerator(proto if isobj(proto) else GeneratorProto)
            g.gen, g.running, g.started = fn(this, *args), False, False
            return g
    f = JSFunction(start, info)
    return f


def async_step(gen, p, v, mode):
    """Drive an async function until its next await."""
    try:
        v = gen.send(v) if mode == "next" else gen.throw(v)
    except StopIteration as e:
        resolve_promise(p, e.value)
        return
    except Exception as e:
        settle(p, "rejected", caught(e))
        return
    try:
        q = to_promise(v)
    except JSThrow as e:
        q = new_promise()
        settle(q, "rejected", e.value)
    react(q, lambda v: async_step(gen, p, v, "next"), lambda e: async_step(gen, p, JSThrow(e), "throw"))


def agen_call(g, mode, v):
    p = new_promise()
    g.queue.append((mode, v, p))
    if not g.running:
        agen_next(g)
    return p


def agen_next(g):
    while g.queue and not g.running:
        mode, v, p = g.queue[0]
        if g.gen is None or (not g.started and mode != "next"):
            g.gen = None
            g.queue.pop(0)
            if mode == "throw":
                settle(p, "rejected", v)
            elif mode == "return":
                react(to_promise(v), lambda x, p=p: resolve_promise(p, iter_result(x, True)),
                      lambda e, p=p: settle(p, "rejected", e))
            else:
                resolve_promise(p, iter_result(None, True))
            continue
        g.running = True
        agen_step(g, mode, JSThrow(v) if mode == "throw" else v)


def agen_step(g, mode, v):
    started, g.started = g.started, True
    try:
        done, r = resume(g.gen, started, mode, v)
    except Exception as e:
        g.gen, g.running = None, False
        settle(g.queue.pop(0)[2], "rejected", caught(e))
        agen_next(g)
        return
    if not done and type(r) is Await:
        react(to_promise(r.v), lambda x: agen_step(g, "next", x), lambda e: agen_step(g, "throw", JSThrow(e)))
        return
    if done:
        g.gen = None
    g.running = False
    resolve_promise(g.queue.pop(0)[2], iter_result(r, done))
    agen_next(g)


def new_promise(proto=None):
    p = JSPromise(proto or PROTO["Promise"])
    p.state, p.value, p.reactions, p.handled = "pending", None, [], False
    return p


def to_promise(v):
    if isinstance(v, JSPromise):
        return v
    p = new_promise()
    resolve_promise(p, v)
    return p


def settle(p, state, v):
    if p.state != "pending":
        return
    p.state, p.value = state, v
    if state == "rejected" and not p.handled:
        R.rejected.append(p)
    for ok, bad in p.reactions:
        R.microtasks.append((ok if state == "fulfilled" else bad, v))
    p.reactions = None


def react(p, ok, bad):
    p.handled = True
    if p.state == "pending":
        p.reactions.append((ok, bad))
    else:
        R.microtasks.append((ok if p.state == "fulfilled" else bad, p.value))


def resolve_promise(p, v):
    if v is p:
        settle(p, "rejected", mkerror("TypeError", "Chaining cycle detected for promise #<Promise>"))
        return
    if isinstance(v, JSObject):
        try:
            then = getn(v, "then")
        except JSThrow as e:
            settle(p, "rejected", e.value)
            return
        if callable_(then):
            def job(_):
                ok, bad = resolvers(p)
                try:
                    then.fn(v, ok, bad)
                except Exception as e:
                    bad.fn(None, caught(e))
            R.microtasks.append((job, None))
            return
    settle(p, "fulfilled", v)


def resolvers(p):
    done = []

    def ok(this=None, v=None, *_):
        if not done:
            done.append(1)
            resolve_promise(p, v)

    def bad(this=None, v=None, *_):
        if not done:
            done.append(1)
            settle(p, "rejected", v)
    return native("", ok, 1), native("", bad, 1)


def promise_then(p, ok, bad, q=None):
    """ok/bad are Python callables taking one value, or None."""
    q = q or new_promise()

    def wrap(f, state):
        def run(v):
            if f is None:
                if state == "fulfilled":
                    resolve_promise(q, v)
                else:
                    settle(q, "rejected", v)
                return
            try:
                r = f(v)
            except Exception as e:
                settle(q, "rejected", caught(e))
            else:
                resolve_promise(q, r)
        return run
    react(p, wrap(ok, "fulfilled"), wrap(bad, "rejected"))
    return q


R.rejected = []
R.microtasks = []
R.templates = {}
R.fnames = {}
R.lexicals = {}
R.names = {}
R.positions = {}
