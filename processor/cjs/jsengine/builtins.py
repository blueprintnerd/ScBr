"""Standard library. Loaded per engine with runtime.py's names already in scope."""
import functools
import math
import random
import re
import struct
import time
import unicodedata

from .numconv import JS_SPACE, decompose, int_radix, num_to_str, radix_str
from .regexp import RegexError, compile_regex

if "R" not in globals():        # only for editors; the engine fills these in
    from .runtime import *      # noqa: F401,F403


def method(o, name, length=0, fn=None):
    """Define a built-in method. Used as a decorator or directly."""
    def deco(f):
        label = f"[{name.desc}]" if type(name) is Symbol else name
        o.put_own(name, hidden(native(label, f, length)))
        return f
    return deco(fn) if fn else deco


def getter(o, name, fn, setter=None):
    label = f"[{name.desc}]" if type(name) is Symbol else name
    o.put_own(name, Prop(None, False, False, True, native("get " + label, fn),
                         setter and native("set " + label, setter, 1), True))


def make_class(name, length, call, ctor, proto=None, parent=None):
    proto = proto or PROTO.get(name) or JSObject(ObjectProto)
    PROTO[name] = proto
    c = native(name, call, length, ctor)
    if parent:
        c.proto = parent
    c.props["prototype"] = Prop(proto, False, False, False)
    proto.put_own("constructor", hidden(c))
    GLOBAL.put_own(name, hidden(c))
    return c


def proto_of(nt, name):
    p = getn(nt, "prototype")
    return p if isinstance(p, JSObject) else PROTO[name]


def need_new(name):
    def call(this=None, *_):
        raise type_error(f"Constructor {name} requires 'new'")
    return call


def tag(proto, name):
    proto.put_own(SYM_TAG, Prop(name, False, False, True))


def need_fn(f):
    if not callable_(f):
        raise type_error(f"{to_display(f)} is not a function")
    return f.fn


def rel(v, n, default=0):
    """Clamp a relative index such as the arguments of slice()."""
    i = toint(v, default)
    return int(max(n + i, 0) if i < 0 else min(i, n))


# --- Object ---------------------------------------------------------------------

def object_ctor(nt, v=None, *_):
    if nt is not None and nt is not ObjectC:
        return JSObject(proto_of(nt, "Object"))
    return JSObject(ObjectProto) if isnil(v) else toobj(v)


ObjectC = make_class("Object", 1, lambda this=None, v=None, *_: object_ctor(None, v), object_ctor)
FunctionC = make_class("Function", 1, lambda this=None, *a: make_function(*a), lambda nt, *a: make_function(*a))


def make_function(*args):
    args = [tostr(a) for a in args]
    body = args.pop() if args else ""
    src = f"(function anonymous({','.join(args)}\n) {{\n{body}\n}})"
    return R.compile(src, "anonymous")(GLOBAL)


def enum_keys(o):
    out = []
    for k in o.keys():
        if type(k) is str:
            p = o.get_own(k)
            if p is not MISSING and (type(p) is not Prop or p.e):
                out.append(k)
    return out


method(ObjectC, "keys", 1, lambda this, o=None, *_: mka(enum_keys(toobj(o))))


@method(ObjectC, "values", 1)
def _(this, o=None, *_):
    o = toobj(o)
    return mka([o.get(k) for k in enum_keys(o)])


@method(ObjectC, "entries", 1)
def _(this, o=None, *_):
    o = toobj(o)
    return mka([mka([k, o.get(k)]) for k in enum_keys(o)])


@method(ObjectC, "assign", 2)
def _(this, o=None, *sources):
    o = toobj(o)
    for s in sources:
        if not isnil(s):
            s = toobj(s)
            for k in s.keys():
                p = s.get_own(k)
                if p is not MISSING and (type(p) is not Prop or p.e):
                    setps(o, k, s.get(k))
    return o


@method(ObjectC, "create", 2)
def object_create(this, p=None, props=None, *_):
    if p is not null and not isobj(p):
        raise type_error(f"Object prototype may only be an Object or null: {to_display(p)}")
    o = JSObject(None if p is null else p)
    return o if props is None else define_props(None, o, props)


def define_or_throw(o, k, d):
    if not o.define(k, d):
        if o.get_own(k) is MISSING:
            raise type_error(f"Cannot define property {keystr(k)}, object is not extensible")
        raise type_error(f"Cannot redefine property: {keystr(k)}")
    return o


@method(ObjectC, "defineProperty", 3)
def _(this, o=None, k=None, d=None, *_):
    if not isobj(o):
        raise type_error("Object.defineProperty called on non-object")
    return define_or_throw(o, tokey(k), to_desc(d))


@method(ObjectC, "defineProperties", 2)
def define_props(this, o=None, props=None, *_):
    if not isobj(o):
        raise type_error("Object.defineProperties called on non-object")
    props = toobj(props)
    descs = []
    for k in props.keys():
        p = props.get_own(k)
        if type(p) is not Prop or p.e:
            descs.append((k, to_desc(props.get(k))))
    for k, d in descs:
        define_or_throw(o, k, d)
    return o


def own_desc(o, k):
    p = o.get_own(k)
    if p is MISSING or type(k) is PrivName:
        return None
    if type(p) is not Prop:
        return from_desc({"v": p, "w": True, "e": True, "c": True})
    if p.acc:
        return from_desc({"g": p.g, "s": p.s, "e": p.e, "c": p.c})
    return from_desc({"v": p.v, "w": p.w, "e": p.e, "c": p.c})


method(ObjectC, "getOwnPropertyDescriptor", 2, lambda this, o=None, k=None, *_: own_desc(toobj(o), tokey(k)))


@method(ObjectC, "getOwnPropertyDescriptors", 1)
def _(this, o=None, *_):
    o = toobj(o)
    return mko({k: own_desc(o, k) for k in o.keys()})


method(ObjectC, "getOwnPropertyNames", 1,
       lambda this, o=None, *_: mka([k for k in toobj(o).keys() if type(k) is str]))
method(ObjectC, "getOwnPropertySymbols", 1,
       lambda this, o=None, *_: mka([k for k in toobj(o).keys() if type(k) is Symbol]))
method(ObjectC, "getPrototypeOf", 1, lambda this, o=None, *_: toobj(o).get_proto() or null)


@method(ObjectC, "setPrototypeOf", 2)
def _(this, o=None, p=None, *_):
    if p is not null and not isobj(p):
        raise type_error(f"Object prototype may only be an Object or null: {to_display(p)}")
    if isobj(o) and not o.set_proto(None if p is null else p):
        raise type_error("#<Object> is not extensible")
    return o


def set_level(o, frozen):
    if not isobj(o):
        return o
    o.prevent_ext()
    if isinstance(o, JSArray):
        o.level = max(o.level, 2 if frozen else 1)
    if isinstance(o, JSTyped) and frozen and o.n:
        raise type_error("Cannot freeze array buffer views with elements")
    for k in list(o.keys()):
        p = o.get_own(k)
        if isinstance(o, JSArray) and type(k) is str and (k == "length" or is_index(k)):
            continue
        d = {"c": False}
        if frozen and not (type(p) is Prop and p.acc):
            d["w"] = False
        o.define(k, d)
    return o


def test_level(o, frozen):
    if not isobj(o):
        return True
    if o.is_ext():
        return False
    for k in o.keys():
        p = o.get_own(k)
        if type(p) is not Prop or p.c or (frozen and not p.acc and p.w):
            return False
    return True


method(ObjectC, "freeze", 1, lambda this, o=None, *_: set_level(o, True))
method(ObjectC, "seal", 1, lambda this, o=None, *_: set_level(o, False))
method(ObjectC, "isFrozen", 1, lambda this, o=None, *_: test_level(o, True))
method(ObjectC, "isSealed", 1, lambda this, o=None, *_: test_level(o, False))
method(ObjectC, "isExtensible", 1, lambda this, o=None, *_: isobj(o) and o.is_ext())
method(ObjectC, "preventExtensions", 1, lambda this, o=None, *_: (isobj(o) and o.prevent_ext(), o)[1])
method(ObjectC, "is", 2, lambda this, a=None, b=None, *_: same_value(a, b))
method(ObjectC, "hasOwn", 2, lambda this, o=None, k=None, *_: toobj(o).get_own(tokey(k)) is not MISSING)


@method(ObjectC, "fromEntries", 1)
def _(this, it=None, *_):
    o = JSObject(ObjectProto)
    for e in iterof(it):
        if not isobj(e):
            raise type_error(f"Iterator value {to_display(e)} is not an entry object")
        o.put_own(tokey(getp(e, 0.0)), getp(e, 1.0))
    return o


def group_by(items, f):
    f = need_fn(f)
    for i, v in enumerate(iterof(items)):
        yield f(None, v, float(i)), v


@method(ObjectC, "groupBy", 2)
def _(this, items=None, f=None, *_):
    o = JSObject(None)
    for k, v in group_by(items, f):
        k = tokey(k)
        if k not in o.props:
            o.props[k] = mka([])
        o.props[k].arr.append(v)
    return o


method(ObjectProto, "hasOwnProperty", 1, lambda this, k=None, *_: toobj(this).get_own(tokey(k)) is not MISSING)


@method(ObjectProto, "isPrototypeOf", 1)
def _(this, o=None, *_):
    while isobj(o):
        o = o.get_proto()
        if o is this:
            return True
    return False


@method(ObjectProto, "propertyIsEnumerable", 1)
def _(this, k=None, *_):
    p = toobj(this).get_own(tokey(k))
    return p is not MISSING and (type(p) is not Prop or p.e)


@method(ObjectProto, "toString")
def object_to_string(this=None, *_):
    if isnil(this):
        return "[object Undefined]" if this is None else "[object Null]"
    o = toobj(this)
    t = getp(o, SYM_TAG)
    if type(t) is str:
        return f"[object {t}]"
    c = "Function" if callable_(o) else o.cls
    return f"[object {c if c in ('Array', 'Arguments', 'Function', 'Error', 'Boolean', 'Number', 'String', 'Date', 'RegExp') else 'Object'}]"


method(ObjectProto, "toLocaleString", 0, lambda this, *_: callm(this, "toString"))
method(ObjectProto, "valueOf", 0, lambda this, *_: toobj(this))
getter(ObjectProto, "__proto__", lambda this, *_: toobj(this).get_proto() or null,
       lambda this, p=None, *_: (isobj(this) and (isobj(p) or p is null) and
                                 not this.set_proto(None if p is null else p) and need_fn(None), None)[1])

# --- Function ---------------------------------------------------------------------

method(FunctionProto, "call", 1, lambda this, t=None, *a: need_fn(this)(t, *a))


def arg_list(a):
    if isnil(a):
        return []
    if not isobj(a):
        raise type_error("CreateListFromArrayLike called on non-object")
    return aslist(a)


method(FunctionProto, "apply", 2, lambda this, t=None, a=None, *_: need_fn(this)(t, *arg_list(a)))


@method(FunctionProto, "bind", 1)
def _(this, t=None, *bound):
    target = need_fn(this)
    ctor = (lambda nt, *a: construct(this, *bound, *a, nt=this if nt is f else nt)) if is_ctor(this) else None
    n = getlen(this)
    f = native("bound " + tostr(getn(this, "name")), lambda _=None, *a: target(t, *bound, *a),
               max(0, int(n) - len(bound)) if type(n) is float and n < inf else 0, ctor)
    f.info.kind, f.info.src = "bound", this
    return f


method(FunctionProto, "toString", 0, lambda this, *_: fn_source(this) if not isinstance(this, JSFunction)
       or this.info.kind != "bound" else "function () { [native code] }")
R.has_instance = native("[Symbol.hasInstance]", lambda this, v=None, *_: callable_(this) and
                        ordinary_instance(this, v), 1)
FunctionProto.props[SYM_HAS] = Prop(R.has_instance, False, False, False)

# --- Symbol and other primitives -----------------------------------------------------


def symbol_ctor(nt, *_):
    raise type_error("Symbol is not a constructor")


SymbolC = make_class("Symbol", 0, lambda this=None, d=None, *_: Symbol(None if d is None else tostr(d)), symbol_ctor)
for _n, _s in (("iterator", SYM_ITER), ("asyncIterator", SYM_ASYNC_ITER), ("hasInstance", SYM_HAS),
               ("toPrimitive", SYM_PRIM), ("toStringTag", SYM_TAG), ("species", SYM_SPECIES),
               *((n, Symbol("Symbol." + n)) for n in ("match", "matchAll", "replace", "search", "split",
                                                      "isConcatSpreadable", "unscopables"))):
    SymbolC.props[_n] = Prop(_s, False, False, False)
_registry = {}


@method(SymbolC, "for", 1)
def _(this, k=None, *_):
    return _registry.setdefault(tostr(k), Symbol(tostr(k)))


method(SymbolC, "keyFor", 1, lambda this, s=None, *_: next((k for k, v in _registry.items() if v is s), None))


def this_value(this, t, name, fn="valueOf"):
    if type(this) is t:
        return this
    if isinstance(this, JSWrapper) and type(this.value) is t:
        return this.value
    raise type_error(f"{name}.prototype.{fn} requires that 'this' be a {name}")


method(PROTO["Symbol"], "toString", 0, lambda this, *_: repr(this_value(this, Symbol, "Symbol", "toString")))
getter(PROTO["Symbol"], "description", lambda this, *_: this_value(this, Symbol, "Symbol").desc)
method(PROTO["Symbol"], SYM_PRIM, 1, lambda this, *_: this_value(this, Symbol, "Symbol"))
tag(PROTO["Symbol"], "Symbol")


def wrapper(name, length, conv):
    def ctor(nt, *a):
        return JSWrapper(conv(None, *a), proto_of(nt, name), name)
    return make_class(name, length, conv, ctor)


def to_number(this=None, *a):
    if not a:
        return 0.0
    v = tonumeric(a[0])
    return bigfloat(v) if type(v) is int else v


def bigfloat(v):
    try:
        return float(v)
    except OverflowError:
        return inf if v > 0 else -inf


BooleanC = wrapper("Boolean", 1, lambda this=None, v=None, *_: truthy(v))
NumberC = wrapper("Number", 1, to_number)
StringC = wrapper("String", 1, lambda this=None, *a: (repr(a[0]) if type(a[0]) is Symbol else tostr(a[0])) if a else "")
for _t, _n in ((bool, "Boolean"), (float, "Number"), (str, "String"), (Symbol, "Symbol"), (int, "BigInt")):
    if _n == "BigInt":
        def to_bigint(v):
            if isobj(v):
                v = toprim(v, "number")
            if type(v) is int:
                return v
            if type(v) is bool:
                return int(v)
            if type(v) is str:
                r = parse_big(v)
                if r is None:
                    raise syntax_error(f"Cannot convert {v} to a BigInt")
                return r
            raise type_error(f"Cannot convert {tostr(v)} to a BigInt")

        def bigint_call(this=None, v=None, *_):
            if isobj(v):
                v = toprim(v, "number")
            if type(v) is float:
                if v != v or abs(v) == inf or v != int(v):
                    raise range_error(f"The number {num_to_str(v)} cannot be converted to a BigInt because it is "
                                      "not an integer")
                return int(v)
            return to_bigint(v)

        def bigint_ctor(nt, *_):
            raise type_error("BigInt is not a constructor")
        BigIntC = make_class("BigInt", 1, bigint_call, bigint_ctor)
    method(PROTO[_n], "valueOf", 0, lambda this, *_, t=_t, n=_n: this_value(this, t, n))
method(PROTO["Boolean"], "toString", 0, lambda this, *_: tostr(this_value(this, bool, "Boolean")))
method(PROTO["String"], "toString", 0, lambda this, *_: this_value(this, str, "String"))


@method(PROTO["BigInt"], "toString", 0)
def _(this, r=None, *_):
    v = this_value(this, int, "BigInt")
    return bigstr(v) if r is None or r == 10 else int_radix(v, int(r))


method(PROTO["BigInt"], "toLocaleString", 0, lambda this, *_: f"{this_value(this, int, 'BigInt'):,}")
tag(PROTO["BigInt"], "BigInt")
method(BigIntC, "asUintN", 2, lambda this, n=None, v=None, *_: to_bigint(v) % (1 << toint(n)))


@method(BigIntC, "asIntN", 2)
def _(this, n=None, v=None, *_):
    n = toint(n)
    v = to_bigint(v) % (1 << n)
    return v - (1 << n) if n and v >> (n - 1) else v


NumP = PROTO["Number"]
for _n, _v in (("MAX_SAFE_INTEGER", 9007199254740991.0), ("MIN_SAFE_INTEGER", -9007199254740991.0),
               ("MAX_VALUE", 1.7976931348623157e308), ("MIN_VALUE", 5e-324), ("EPSILON", 2.0 ** -52),
               ("POSITIVE_INFINITY", inf), ("NEGATIVE_INFINITY", -inf), ("NaN", nan)):
    NumberC.props[_n] = Prop(_v, False, False, False)


def is_int(v):
    return type(v) is float and v - v == 0 and v == int(v)


method(NumberC, "isInteger", 1, lambda this, v=None, *_: is_int(v))
method(NumberC, "isSafeInteger", 1, lambda this, v=None, *_: is_int(v) and abs(v) <= 9007199254740991)
method(NumberC, "isFinite", 1, lambda this, v=None, *_: type(v) is float and v - v == 0)
method(NumberC, "isNaN", 1, lambda this, v=None, *_: type(v) is float and v != v)
method(GLOBAL, "isNaN", 1, lambda this, v=None, *_: (lambda n: n != n)(to_num(v)))
method(GLOBAL, "isFinite", 1, lambda this, v=None, *_: (lambda n: n - n == 0)(to_num(v)))
_float_re = re.compile(r"[+-]?(?:Infinity|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)")


@method(GLOBAL, "parseFloat", 1)
def parse_float(this, s=None, *_):
    m = _float_re.match(tostr(s).strip(JS_SPACE))
    return float(m.group()) if m else nan


@method(GLOBAL, "parseInt", 2)
def parse_int(this, s=None, radix=None, *_):
    s = tostr(s).strip(JS_SPACE)
    r = int32(radix) if radix is not None else 0
    neg_ = s[:1] == "-"
    if s[:1] in ("+", "-"):
        s = s[1:]
    if r in (0, 16) and s[:2].lower() == "0x":
        s, r = s[2:], 16
    r = r or 10
    if not 2 <= r <= 36:
        return nan
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"[:r]
    n = 0
    low = s.lower()
    while n < len(low) and low[n] in digits:
        n += 1
    if not n:
        return nan
    v = bigfloat(int(low[:n], r)) if n < 4000 else inf
    return -v if neg_ else v


for _n in ("parseFloat", "parseInt"):
    NumberC.put_own(_n, hidden(G[_n]))


@method(NumP, "toString", 1)
def _(this, radix=None, *_):
    v = this_value(this, float, "Number")
    r = toint(radix, 10)
    if not 2 <= r <= 36:
        raise range_error("toString() radix argument must be between 2 and 36")
    return num_to_str(v) if r == 10 else radix_str(v, r)


def fixed(v, d):
    """Exact decimal rounding, half away from zero."""
    from decimal import ROUND_HALF_UP, Decimal, localcontext
    with localcontext(prec=500):
        return str(Decimal(v).quantize(Decimal(1).scaleb(-d), ROUND_HALF_UP))


@method(NumP, "toFixed", 1)
def to_fixed(this, d=None, *_):
    v = this_value(this, float, "Number")
    d = toint(d)
    if not 0 <= d <= 100:
        raise range_error("toFixed() digits argument must be between 0 and 100")
    if v != v or abs(v) >= 1e21:
        return num_to_str(v)
    s = fixed(abs(v), d)
    return "-" + s if v < 0 else s


def exp_digits(v, n):
    """n significant digits of v > 0 and its decimal exponent."""
    from decimal import ROUND_HALF_UP, Decimal, localcontext
    with localcontext(prec=n, rounding=ROUND_HALF_UP):
        t = (+Decimal(v)).as_tuple()
    digits = "".join(map(str, t.digits))
    return digits.ljust(n, "0"), t.exponent + len(digits) - 1


@method(NumP, "toPrecision", 1)
def _(this, p=None, *_):
    v = this_value(this, float, "Number")
    if p is None or v - v != 0:
        return num_to_str(v)
    p = toint(p)
    if not 1 <= p <= 100:
        raise range_error("toPrecision() argument must be between 1 and 100")
    sign, v = ("-", -v) if v < 0 else ("", v)
    digits, e = exp_digits(v, p) if v else ("0" * p, 0)
    if e < -6 or e >= p:
        return f"{sign}{digits[0]}{'.' + digits[1:] if p > 1 else ''}e{'+' if e >= 0 else '-'}{abs(e)}"
    if e >= 0:
        return sign + digits[:e + 1] + ("." + digits[e + 1:] if p > e + 1 else "")
    return sign + "0." + "0" * (-e - 1) + digits


@method(NumP, "toExponential", 1)
def _(this, d=None, *_):
    v = this_value(this, float, "Number")
    if v - v != 0:
        return num_to_str(v)
    sign, v = ("-", -v) if v < 0 else ("", v)
    if d is None:
        digits, e = decompose(v) if v else ("0", 1)
        e -= 1
    else:
        digits, e = exp_digits(v, toint(d) + 1) if v else ("0" * (toint(d) + 1), 0)
    return f"{sign}{digits[0]}{'.' + digits[1:] if len(digits) > 1 else ''}e{'+' if e >= 0 else '-'}{abs(e)}"


@method(NumP, "toLocaleString", 0)
def number_locale(this, loc=None, opts=None, *_):
    v = this_value(this, float, "Number")
    if v != v:
        return "NaN"
    if abs(v) == inf:
        return "∞" if v > 0 else "-∞"
    lo = opts.get("minimumFractionDigits") if isobj(opts) else None
    hi = opts.get("maximumFractionDigits") if isobj(opts) else None
    lo = toint(lo, 0)
    hi = toint(hi, max(3, lo))
    whole, _, frac = fixed(abs(v), hi).partition(".")
    frac = frac.rstrip("0").ljust(lo, "0")
    return ("-" if v < 0 else "") + f"{int(whole):,}" + ("." + frac if frac else "")


# --- Math -------------------------------------------------------------------------------

MathO = JSObject(ObjectProto)
GLOBAL.put_own("Math", hidden(MathO))
tag(MathO, "Math")
for _n, _v in (("PI", math.pi), ("E", math.e), ("LN2", math.log(2)), ("LN10", math.log(10)),
               ("LOG2E", 1 / math.log(2)), ("LOG10E", math.log10(math.e)), ("SQRT2", math.sqrt(2)),
               ("SQRT1_2", math.sqrt(0.5))):
    MathO.props[_n] = Prop(_v, False, False, False)


def math_fn(name, f):
    def g(this=None, x=None, *_):
        if type(x) is not float:
            x = to_num(x)
        try:
            return f(x)
        except OverflowError:
            return inf if x > 0 or name == "cosh" else -inf
        except ValueError:
            return nan
    method(MathO, name, 1, g)


def rounder(f):
    def g(x):
        if x - x != 0 or x == 0:
            return x
        return math.copysign(float(f(x)), x)
    return g


def logger(f):
    return lambda x: -inf if x == 0 else f(x)


for _n in "sin cos tan asin acos atan sinh cosh tanh asinh acosh exp expm1 sqrt".split():
    math_fn(_n, getattr(math, _n))
math_fn("cbrt", math.cbrt)
math_fn("atanh", lambda x: x * inf if abs(x) == 1 else math.atanh(x))
math_fn("log", logger(math.log))
math_fn("log2", logger(math.log2))
math_fn("log10", logger(math.log10))
math_fn("log1p", lambda x: -inf if x == -1 else math.log1p(x))
math_fn("abs", abs)
math_fn("floor", rounder(math.floor))
math_fn("ceil", rounder(math.ceil))
math_fn("trunc", rounder(math.trunc))
math_fn("round", rounder(lambda x: math.floor(x) + (x - math.floor(x) >= 0.5)))
math_fn("sign", lambda x: x if x != x or x == 0 else math.copysign(1.0, x))
math_fn("fround", lambda x: struct.unpack("f", struct.pack("f", x))[0])
math_fn("clz32", lambda x: float(32 - (int32(x) & 0xFFFFFFFF).bit_length()))
method(MathO, "random", 0, lambda this, *_: random.random())
method(MathO, "pow", 2, lambda this, a=None, b=None, *_: pow_(to_num(a), to_num(b)))
method(MathO, "atan2", 2, lambda this, a=None, b=None, *_: math.atan2(to_num(a), to_num(b)))
method(MathO, "imul", 2, lambda this, a=None, b=None, *_: float(int32(float(
    (int32(a) * int32(b)) & 0xFFFFFFFF))))
method(MathO, "hypot", 2, lambda this, *a: math.hypot(*map(to_num, a)))


def extreme(pick, start):
    def g(this=None, *a):
        r = start
        for x in a:
            if type(x) is not float:
                x = to_num(x)
            if x != x:
                r = nan
            elif x == r == 0:
                r = pick(r, x, key=lambda v: math.copysign(1, v))
            elif r == r:
                r = pick(r, x)
        return r
    return g


method(MathO, "max", 2, extreme(max, -inf))
method(MathO, "min", 2, extreme(min, inf))

# --- Iterators ------------------------------------------------------------------------------


def iter_proto(name):
    p = JSObject(IteratorProto)
    method(p, "next", 0, pyiter_next)
    tag(p, name)
    PROTO[name] = p
    return p


def pyiter_next(this=None, *_):
    if not isinstance(this, JSPyIter):
        raise type_error("next method called on incompatible receiver " + to_display(this))
    for v in this.it:
        return iter_result(v, False)
    return iter_result(None, True)


for _n in ("Array Iterator", "Map Iterator", "Set Iterator", "String Iterator", "RegExp String Iterator",
           "Iterator Helper"):
    iter_proto(_n)
method(PROTO["Iterator Helper"], "return", 0,
       lambda this, *_: (this.it.close(), iter_result(None, True))[1])


def pyiter(it, name):
    return JSPyIter(it, PROTO[name])


def iterator_ctor(nt, *_):
    if nt is IteratorC:
        raise type_error("Abstract class Iterator not directly constructable")
    return JSObject(proto_of(nt, "Iterator"))


IteratorC = make_class("Iterator", 0, need_new("Iterator"), iterator_ctor, IteratorProto)
method(IteratorProto, SYM_ITER, 0, lambda this, *_: this)
method(AsyncIteratorProto, SYM_ASYNC_ITER, 0, lambda this, *_: this)
tag(IteratorProto, "Iterator")


def direct_iter(o):
    if not isobj(o):
        raise type_error("Iterator helper called on non-object")
    return iter_protocol(o)


def helper(name, length=1):
    def deco(g):
        method(IteratorProto, name, length, lambda this, f=None, *_: pyiter(g(direct_iter(this), f), "Iterator Helper"))
    return deco


@helper("map")
def _(it, f):
    f = need_fn(f)
    for i, v in enumerate(it):
        yield f(None, v, float(i))


@helper("filter")
def _(it, f):
    f = need_fn(f)
    for i, v in enumerate(it):
        if truthy(f(None, v, float(i))):
            yield v


@helper("take")
def _(it, n):
    n = toint(n)
    i = 0
    while i < n:
        for v in it:
            break
        else:
            return
        i += 1
        yield v
    it.close()


@helper("drop")
def _(it, n):
    n = toint(n)
    for i, v in enumerate(it):
        if i >= n:
            yield v


@helper("flatMap")
def _(it, f):
    f = need_fn(f)
    for i, v in enumerate(it):
        yield from iterof(f(None, v, float(i)))


method(IteratorProto, "toArray", 0, lambda this, *_: mka(list(direct_iter(this))))
method(IteratorC, "from", 1, lambda this, o=None, *_: pyiter(iterof(o), "Iterator Helper"))
for _n in ("forEach", "some", "every", "find", "reduce"):
    method(IteratorProto, _n, 1, lambda this, *a, n=_n: callm(mka(list(direct_iter(this))), n, *a))

for _p, _step in ((GeneratorProto, gen_step), (AsyncGeneratorProto, agen_call)):
    for _m in ("next", "return", "throw"):
        method(_p, _m, 1, lambda this, v=None, *_, s=_step, m=_m: s(this, m, v))
tag(GeneratorProto, "Generator")
tag(AsyncGeneratorProto, "AsyncGenerator")

# --- Array -------------------------------------------------------------------------------------


def array_ctor(nt, *a):
    if len(a) == 1 and type(a[0]) is float:
        n = a[0]
        if n < 0 or n != int(n) or n >= 4294967296:
            raise range_error("Invalid array length")
        arr = []
        grow(arr, int(n))
    else:
        arr = list(a)
    return JSArray(arr, proto_of(nt, "Array"))


ArrayC = make_class("Array", 1, lambda this=None, *a: array_ctor(ArrayC, *a), array_ctor)
getter(ArrayC, SYM_SPECIES, lambda this, *_: this)


def is_array(v):
    while isinstance(v, JSProxy):
        v = v.target
    return isinstance(v, JSArray) and v.cls == "Array"


def aslist(o):
    """Python list of an array-like. For real arrays this is the live storage."""
    if isinstance(o, JSArray):
        return o.arr
    if type(o) is str:
        return list(o)
    o = toobj(o)
    n = to_length(getlen(o))
    return [o.get(str(i)) if o.has(str(i)) else HOLE for i in range(n)]


def val(v):
    return None if v is HOLE else v


def like(this, arr):
    """New array of the same species as `this`."""
    if type(this) is JSArray and this.proto is not ArrayProto:
        c = getn(this, "constructor")
        if isobj(c):
            c = getp(c, SYM_SPECIES)
            if not isnil(c) and c is not ArrayC:
                r = construct(c, 0.0)
                if isinstance(r, JSArray):
                    r.arr[:] = arr
                    return r
    return JSArray(arr)


def mutate(name, length=0):
    """Array method that edits its receiver: f(list, *args)."""
    def deco(f):
        def g(this=None, *a):
            if isinstance(this, JSArray):
                if this.level or not this.ext:
                    if this.level == 2:
                        raise type_error(f"Cannot assign to read only property '0' of object '{to_display(this)}'"
                                         if name in ("sort", "reverse", "fill", "copyWithin") else
                                         f"Cannot add property {len(this.arr)}, object is not extensible"
                                         if name in ("push", "unshift", "splice")
                                         else "Cannot delete property '" + str(len(this.arr) - 1) +
                                              "' of [object Array]")
                    if name in ("push", "unshift"):
                        raise type_error(f"Cannot add property {len(this.arr)}, object is not extensible")
                return f(this, this.arr, *a)
            o = toobj(this)
            arr = aslist(o)
            n = len(arr)
            r = f(this, arr, *a)
            for i, v in enumerate(arr):
                if v is not HOLE:
                    setps(o, str(i), v)
            for i in range(len(arr), n):
                o.delete(str(i))
            setps(o, "length", float(len(arr)))
            return r
        method(ArrayProto, name, length, g)
    return deco


@mutate("push", 1)
def _(this, arr, *a):
    arr.extend(a)
    return float(len(arr))


_slow_push = ArrayProto.props["push"].v.fn


def fast_push(this=None, *a):
    if type(this) is JSArray and this.ext and not this.level:
        this.arr.extend(a)
        return float(len(this.arr))
    return _slow_push(this, *a)


ArrayProto.props["push"].v.fn = fast_push
mutate("pop")(lambda this, arr, *_: val(arr.pop()) if arr else None)
mutate("shift")(lambda this, arr, *_: val(arr.pop(0)) if arr else None)


@mutate("unshift", 1)
def _(this, arr, *a):
    arr[:0] = a
    return float(len(arr))


@mutate("reverse")
def _(this, arr, *_):
    arr.reverse()
    return this


@mutate("splice", 2)
def _(this, arr, *a):
    n = len(arr)
    start = rel(a[0] if a else None, n)
    count = 0 if not a else n - start if len(a) == 1 else int(min(max(toint(a[1]), 0), n - start))
    out = arr[start:start + count]
    arr[start:start + count] = a[2:]
    return like(this, out)


@mutate("fill", 1)
def _(this, arr, v=None, a=None, b=None, *_):
    n = len(arr)
    lo, hi = rel(a, n), rel(b, n, n)
    if hi > lo:
        arr[lo:hi] = [v] * (hi - lo)
    return this


@mutate("copyWithin", 2)
def _(this, arr, t=None, a=None, b=None, *_):
    n = len(arr)
    t, lo, hi = rel(t, n), rel(a, n), rel(b, n, n)
    part = arr[lo:hi][:n - t]
    arr[t:t + len(part)] = part
    return this


def sort_values(arr, f):
    if f is not None and not callable_(f):
        raise type_error("The comparison function must be either a function or undefined: " + to_display(f))
    vals = [v for v in arr if v is not HOLE and v is not None]
    undef = [None] * sum(v is None for v in arr)
    if f is None:
        if all(type(v) is str for v in vals):
            vals.sort()
        else:
            vals.sort(key=tostr)
    else:
        call = f.fn

        def cmp(a, b):
            r = call(None, a, b)
            if type(r) is not float:
                r = to_num(r)
            return -1 if r < 0 else 1 if r > 0 else 0
        vals.sort(key=functools.cmp_to_key(cmp))
    return vals + undef


@mutate("sort", 1)
def _(this, arr, f=None, *_):
    out = sort_values(list(arr), f)
    arr[:] = out + [HOLE] * (len(arr) - len(out))
    return this


def amethod(name, length=0):
    """Read-only array method: f(this, list, *args)."""
    def deco(f):
        method(ArrayProto, name, length, lambda this=None, *a: f(this, aslist(this), *a))
        return f
    return deco


amethod("toSorted", 1)(lambda this, arr, f=None, *_: mka(sort_values([val(v) for v in arr], f)))
amethod("toReversed")(lambda this, arr, *_: mka([val(v) for v in reversed(arr)]))


@amethod("toSpliced", 2)
def _(this, arr, *a):
    r = mka([val(v) for v in arr])
    callm(r, "splice", *a)
    return r


@amethod("with", 2)
def _(this, arr, i=None, v=None, *_):
    i = toint(i)
    i = i + len(arr) if i < 0 else i
    if not 0 <= i < len(arr):
        raise range_error("Invalid index : " + tostr(float(i)))
    out = [val(x) for x in arr]
    out[i] = v
    return mka(out)


@amethod("at", 1)
def _(this, arr, i=None, *_):
    i = toint(i)
    i = i + len(arr) if i < 0 else i
    return val(arr[i]) if 0 <= i < len(arr) else None


amethod("slice", 2)(lambda this, arr, a=None, b=None, *_: like(this, arr[rel(a, len(arr)):rel(b, len(arr), len(arr))]))
_spreadable = SymbolC.props["isConcatSpreadable"].v


@method(ArrayProto, "concat", 1)
def _(this, *a):
    out = []
    for x in (toobj(this), *a):
        s = getp(x, _spreadable) if isobj(x) else None
        if truthy(s) if s is not None else is_array(x):
            out.extend(aslist(x))
        else:
            out.append(x)
    return like(this, out)


_joining = []


@amethod("join", 1)
def array_join(this, arr, sep=None, *_):
    if any(x is this for x in _joining):
        return ""
    _joining.append(this)
    try:
        return ("," if sep is None else tostr(sep)).join(
            [v if type(v) is str else "" if v is HOLE or isnil(v) else tostr(v) for v in arr])
    finally:
        _joining.pop()


method(ArrayProto, "toString", 0, lambda this, *_: callm(this, "join") if callable_(getn(toobj(this), "join"))
       else object_to_string(this))
method(ArrayProto, "toLocaleString", 0, lambda this, *_: ",".join(
    "" if v is HOLE or isnil(v) else tostr(callm(v, "toLocaleString")) for v in aslist(this)))


def live(this, arr):
    """(index, value) pairs, skipping holes and seeing changes made by callbacks."""
    n = len(arr)
    for i in range(n):
        if i >= len(arr):
            return
        v = arr[i]
        if v is not HOLE:
            yield float(i), v


@amethod("forEach", 1)
def _(this, arr, f=None, t=None, *_):
    f = need_fn(f)
    for i, v in live(this, arr):
        f(t, v, i, this)


@amethod("map", 1)
def _(this, arr, f=None, t=None, *_):
    f = need_fn(f)
    out = [HOLE] * len(arr)
    for i, v in live(this, arr):
        out[int(i)] = f(t, v, i, this)
    return like(this, out)


@amethod("filter", 1)
def _(this, arr, f=None, t=None, *_):
    f = need_fn(f)
    return like(this, [v for i, v in live(this, arr) if truthy(f(t, v, i, this))])


@amethod("some", 1)
def _(this, arr, f=None, t=None, *_):
    f = need_fn(f)
    return any(truthy(f(t, v, i, this)) for i, v in live(this, arr))


@amethod("every", 1)
def _(this, arr, f=None, t=None, *_):
    f = need_fn(f)
    return all(truthy(f(t, v, i, this)) for i, v in live(this, arr))


def finder(name, back, want_index):
    def g(this, arr, f=None, t=None, *_):
        f = need_fn(f)
        for i in range(len(arr) - 1, -1, -1) if back else range(len(arr)):
            v = val(arr[i]) if i < len(arr) else None
            if truthy(f(t, v, float(i), this)):
                return float(i) if want_index else v
        return -1.0 if want_index else None
    amethod(name, 1)(g)


finder("find", False, False)
finder("findIndex", False, True)
finder("findLast", True, False)
finder("findLastIndex", True, True)


def reducer(name, back):
    def g(this, arr, f=None, *init):
        f = need_fn(f)
        items = live(this, arr)
        if back:
            items = iter([(float(i), arr[i]) for i in range(len(arr) - 1, -1, -1) if arr[i] is not HOLE])
        if init:
            acc = init[0]
        else:
            for _, acc in items:
                break
            else:
                raise type_error("Reduce of empty array with no initial value")
        for i, v in items:
            acc = f(None, acc, v, i, this)
        return acc
    amethod(name, 1)(g)


reducer("reduce", False)
reducer("reduceRight", True)


@amethod("indexOf", 1)
def _(this, arr, x=None, start=None, *_):
    for i in range(rel(start, len(arr)), len(arr)):
        if seq(arr[i], x):
            return float(i)
    return -1.0


@amethod("lastIndexOf", 1)
def _(this, arr, x=None, *start):
    i = toint(start[0]) if start else len(arr) - 1
    i = int(min(i, len(arr) - 1) if i >= 0 else len(arr) + i)
    while i >= 0:
        if seq(arr[i], x):
            return float(i)
        i -= 1
    return -1.0


amethod("includes", 1)(lambda this, arr, x=None, start=None, *_: any(
    same_zero(val(v), x) for v in arr[rel(start, len(arr)):]))


def flatten(arr, depth):
    out = []
    for v in arr:
        if depth > 0 and is_array(v):
            out.extend(flatten(aslist(v), depth - 1))
        elif v is not HOLE:
            out.append(v)
    return out


amethod("flat")(lambda this, arr, d=None, *_: mka(flatten(arr, toint(d, 1))))


@amethod("flatMap", 1)
def _(this, arr, f=None, t=None, *_):
    f = need_fn(f)
    return mka(flatten([f(t, v, i, this) for i, v in live(this, arr)], 1))


def array_keys(o):
    i = 0
    while i < (len(o.arr) if isinstance(o, JSArray) else to_length(getlen(o))):
        yield float(i)
        i += 1


method(ArrayProto, "keys", 0, lambda this, *_: pyiter(array_keys(toobj(this)), "Array Iterator"))
method(ArrayProto, "entries", 0, lambda this, *_: pyiter(
    (mka([i, getp(this, i)]) for i in array_keys(toobj(this))), "Array Iterator"))


@method(ArrayProto, "values")
def _(this, *_):
    return pyiter(list_iter(this.arr) if isinstance(this, JSArray) else
                  (getp(this, i) for i in array_keys(toobj(this))), "Array Iterator")


R.array_values = ArrayProto.props["values"].v
ArrayProto.props[SYM_ITER] = hidden(R.array_values)
method(ArrayC, "isArray", 1, lambda this, v=None, *_: is_array(v))


def new_of(this, arr):
    if is_ctor(this) and this is not ArrayC:
        r = construct(this)
        if isinstance(r, JSArray):
            r.arr.extend(arr)
            return r
    return mka(arr)


method(ArrayC, "of", 0, lambda this, *a: new_of(this, list(a)))


@method(ArrayC, "from", 1)
def array_from(this, src=None, f=None, t=None, *_):
    if isnil(src):
        raise type_error(f"{tostr(src)} is not iterable")
    it = getp(src, SYM_ITER)
    items = (val(v) for v in aslist(src)) if isnil(it) else iterof(src)
    if f is None:
        return new_of(this, list(items))
    f = need_fn(f)
    return new_of(this, [f(t, v, float(i)) for i, v in enumerate(items)])


@method(ArrayC, "fromAsync", 1)
def _(this, src=None, f=None, *_):
    p = new_promise()

    def run():
        out = []
        it = AsyncIter(src)
        while True:
            r = yield it.step()
            if truthy(getn(r, "done")):
                return mka(out)
            v = getn(r, "value")
            out.append(v if f is None else (yield f.fn(None, v, float(len(out)))))
    async_step(run(), p, None, "next")
    return p


# --- String ----------------------------------------------------------------------------------------

StrP = PROTO["String"]


def smethod(name, length=0):
    def deco(f):
        def g(this=None, *a):
            if type(this) is not str:
                if isnil(this):
                    raise type_error(f"String.prototype.{name} called on null or undefined")
                this = tostr(this)
            return f(this, *a)
        method(StrP, name, length, g)
        return f
    return deco


def code_points(s):
    i = 0
    while i < len(s):
        n = 2 if "\ud800" <= s[i] <= "\udbff" and "\udc00" <= s[i + 1:i + 2] <= "\udfff" else 1
        yield s[i:i + n]
        i += n


def not_regex(x, name):
    if isinstance(x, JSRegExp):
        raise type_error(f"First argument to String.prototype.{name} must not be a regular expression")
    return tostr(x)


smethod("charAt", 1)(lambda s, i=None, *_: s[toint(i)] if 0 <= toint(i) < len(s) else "")
smethod("charCodeAt", 1)(lambda s, i=None, *_: float(ord(s[toint(i)])) if 0 <= toint(i) < len(s) else nan)


@smethod("codePointAt", 1)
def _(s, i=None, *_):
    i = toint(i)
    if not 0 <= i < len(s):
        return None
    c = from16(next(code_points(s[i:i + 2])))
    return float(ord(c)) if not "\ud800" <= s[i] <= "\udfff" or c != "\ufffd" else float(ord(s[i]))


@smethod("at", 1)
def _(s, i=None, *_):
    i = toint(i)
    i = i + len(s) if i < 0 else i
    return s[i] if 0 <= i < len(s) else None


smethod("indexOf", 1)(lambda s, x=None, i=None, *_: float(s.find(tostr(x), int(min(max(toint(i), 0), len(s))))))


@smethod("lastIndexOf", 1)
def _(s, x=None, i=None, *_):
    x, i = tostr(x), to_num(i)
    i = len(s) if i != i else int(min(max(i, 0), len(s)))
    return float(s.rfind(x, 0, i + len(x)))


smethod("includes", 1)(lambda s, x=None, i=None, *_: s.find(not_regex(x, "includes"), rel(i, len(s))) >= 0)
smethod("startsWith", 1)(lambda s, x=None, i=None, *_: s.startswith(not_regex(x, "startsWith"),
                                                                 int(min(max(toint(i), 0), len(s)))))
smethod("endsWith", 1)(lambda s, x=None, i=None, *_: s[:int(min(max(toint(i, len(s)), 0), len(s)))].endswith(
    not_regex(x, "endsWith")))
smethod("slice", 2)(lambda s, a=None, b=None, *_: s[rel(a, len(s)):rel(b, len(s), len(s))])


@smethod("substring", 2)
def _(s, a=None, b=None, *_):
    a, b = (int(min(max(toint(x, d), 0), len(s))) for x, d in ((a, 0), (b, len(s))))
    return s[min(a, b):max(a, b)]


@smethod("substr", 2)
def _(s, a=None, n=None, *_):
    a = rel(a, len(s))
    return s[a:a + int(min(max(toint(n, len(s)), 0), len(s)))]


def recase(f):
    return lambda s, *_: f(s) if s.isascii() else to16(f(from16(s))) if not any(
        "\ud800" <= c <= "\udfff" for c in s) else "".join(to16(f(from16(c))) if len(c) == 2 or not
                                                         "\ud800" <= c <= "\udfff" else c for c in code_points(s))


for _n in ("toUpperCase", "toLocaleUpperCase"):
    smethod(_n)(recase(str.upper))
for _n in ("toLowerCase", "toLocaleLowerCase"):
    smethod(_n)(recase(str.lower))
smethod("trim")(lambda s, *_: s.strip(JS_SPACE))
for _n in ("trimStart", "trimLeft"):
    smethod(_n)(lambda s, *_: s.lstrip(JS_SPACE))
for _n in ("trimEnd", "trimRight"):
    smethod(_n)(lambda s, *_: s.rstrip(JS_SPACE))


def padding(s, n, fill):
    n, fill = to_length(n) - len(s), " " if fill is None else tostr(fill)
    if n <= 0 or not fill:
        return ""
    if n > 536870888:
        raise range_error("Invalid string length")
    return (fill * (n // len(fill) + 1))[:n]


smethod("padStart", 2)(lambda s, n=None, f=None, *_: padding(s, n, f) + s)
smethod("padEnd", 2)(lambda s, n=None, f=None, *_: s + padding(s, n, f))


@smethod("repeat", 1)
def _(s, n=None, *_):
    n = toint(n)
    if n < 0 or n == inf:
        raise range_error("Invalid count value: " + tostr(float(n)))
    if n * len(s) > 536870888:
        raise range_error("Invalid string length")
    return s * n


smethod("concat", 1)(lambda s, *a: s + "".join(map(tostr, a)))


def collation_key(s):
    """Approximate ICU root collation: base letters, then accents, then lowercase first."""
    s = from16(s)
    d = unicodedata.normalize("NFD", s)
    base = [c for c in d if not unicodedata.combining(c)]

    def cls(c):
        return (0 if c.isspace() else 2 if c.isdigit() else 3 if c.isalpha() else 1, c.casefold())
    return ([cls(c) for c in base], [c for c in d if unicodedata.combining(c)], [c.isupper() for c in base], s)


def locale_compare(s, x=None, loc=None, opts=None, *_):
    a, b = collation_key(s), collation_key(tostr(x))
    if isobj(opts):
        if truthy(getn(opts, "numeric")):
            def nums(k):
                return [(2, int(t)) if t.isdigit() else (3 if t.isalpha() else 1, t.casefold())
                        for t in re.findall(r"\d+|\D", k[3])]
            a, b = (nums(a), *a[1:]), (nums(b), *b[1:])
        n = {"base": 1, "accent": 2, "case": 3}.get(getn(opts, "sensitivity"), 4)
        a, b = a[:n], b[:n]
    return float((a > b) - (a < b))


smethod("localeCompare", 1)(locale_compare)
smethod("normalize")(lambda s, f=None, *_: to16(unicodedata.normalize("NFC" if f is None else tostr(f), from16(s))))
smethod("isWellFormed")(lambda s, *_: not any(len(c) == 1 and "\ud800" <= c <= "\udfff" for c in code_points(s)))
smethod("toWellFormed")(lambda s, *_: "".join("\ufffd" if len(c) == 1 and "\ud800" <= c <= "\udfff" else c
                                             for c in code_points(s)))
smethod(SYM_ITER)(lambda s, *_: pyiter(code_points(s), "String Iterator"))
method(StringC, "fromCharCode", 1, lambda this, *a: "".join(chr(int32(x) & 0xFFFF) for x in a))


@method(StringC, "fromCodePoint", 1)
def _(this, *a):
    out = []
    for x in a:
        n = to_num(x)
        if not (0 <= n <= 0x10FFFF and n == int(n)):
            raise range_error("Invalid code point " + tostr(x))
        out.append(to16(chr(int(n))))
    return "".join(out)


@method(StringC, "raw", 1)
def _(this, t=None, *subs):
    raw = [tostr(x) for x in aslist(getn(t, "raw"))]
    return "".join(s + (tostr(subs[i]) if i < len(subs) and i < len(raw) - 1 else "") for i, s in enumerate(raw))


# --- RegExp -------------------------------------------------------------------------------------------

def mkregex(source, flags, proto=None):
    r = JSRegExp(proto or PROTO["RegExp"])
    try:
        r.pat, r.groups = compile_regex(source, flags)
    except RegexError as e:
        raise syntax_error(str(e)) from None
    r.source, r.flags = source, "".join(sorted(flags))
    r.props["lastIndex"] = Prop(0.0, True, False, False)
    return r


def regexp_ctor(nt, p=None, f=None, *_):
    if isinstance(p, JSRegExp):
        return mkregex(p.source, p.flags if f is None else tostr(f), proto_of(nt, "RegExp"))
    src = "" if p is None else tostr(p)
    src = re.sub(r"\\[\s\S]|\[(?:\\[\s\S]|[^\]\\])*\]|/", lambda m: "\\/" if m.group() == "/" else m.group(), src)
    src = src.replace("\n", "\\n").replace("\r", "\\r")
    return mkregex(src or "(?:)", "" if f is None else tostr(f), proto_of(nt, "RegExp"))


RegExpC = make_class("RegExp", 2, lambda this=None, p=None, f=None, *_: p if isinstance(p, JSRegExp) and f is None
                     else regexp_ctor(RegExpC, p, f), regexp_ctor)
RegP = PROTO["RegExp"]


def this_regex(r):
    if not isinstance(r, JSRegExp):
        raise type_error("Receiver is not a RegExp: " + to_display(r))
    return r


def reg_match(r, s):
    """Python match object honouring lastIndex, g and y."""
    last = r.props["lastIndex"]
    sticky = "y" in r.flags
    stateful = sticky or "g" in r.flags
    i = to_length(last.v) if stateful else 0
    m = None
    if i <= len(s):
        m = r.pat.match(s, i) if sticky else r.pat.search(s, i)
    if stateful:
        last.v = float(m.end()) if m else 0.0
    return m


def all_matches(r, s, i=0):
    """Every match from i on. Unlike re.finditer, an empty match always moves one character on."""
    while i <= len(s):
        m = r.pat.search(s, i)
        if not m:
            return
        yield m
        i = m.end() + (m.end() == m.start())


def match_array(r, s, m):
    a = mka([m.group(), *m.groups()])
    a.props.update({"index": float(m.start()), "input": s, "groups": groups_obj(r, m)})
    if "d" in r.flags:
        a.props["indices"] = mka([mka([float(x) for x in m.span(i)]) if m.span(i)[0] >= 0 else None
                                  for i in range(len(a.arr))])
    return a


def groups_obj(r, m):
    if not r.groups:
        return None
    g = JSObject(None)
    g.props = {k: m.group(i) for k, i in r.groups.items()}
    return g


def reg_exec(r, s):
    m = reg_match(r, s)
    return match_array(r, s, m) if m else null


method(RegP, "exec", 1, lambda this, s=None, *_: reg_exec(this_regex(this), tostr(s)))
method(RegP, "test", 1, lambda this, s=None, *_: reg_match(this_regex(this), tostr(s)) is not None)
method(RegP, "toString", 0, lambda this, *_: f"/{this_regex(this).source}/{this.flags}")
getter(RegP, "source", lambda this, *_: this.source if isinstance(this, JSRegExp) else "(?:)")
getter(RegP, "flags", lambda this, *_: this_regex(this).flags)
for _c, _n in (("g", "global"), ("i", "ignoreCase"), ("m", "multiline"), ("s", "dotAll"), ("u", "unicode"),
               ("y", "sticky"), ("d", "hasIndices"), ("v", "unicodeSets")):
    getter(RegP, _n, lambda this, *_, c=_c: c in this.flags if isinstance(this, JSRegExp) else None)


def to_regex(x, flags=""):
    return x if isinstance(x, JSRegExp) else regexp_ctor(RegExpC, x, flags)


@smethod("match", 1)
def _(s, x=None, *_):
    r = to_regex(x)
    if "g" not in r.flags:
        return reg_exec(r, s)
    r.props["lastIndex"].v = 0.0
    return mka([m.group() for m in all_matches(r, s)]) if r.pat.search(s) else null


@smethod("matchAll", 1)
def _(s, x=None, *_):
    if isinstance(x, JSRegExp) and "g" not in x.flags:
        raise type_error("String.prototype.matchAll called with a non-global RegExp argument")
    r = to_regex(x, "g")
    return pyiter((match_array(r, s, m) for m in all_matches(r, s, to_length(r.props["lastIndex"].v))),
                  "RegExp String Iterator")


@smethod("search", 1)
def _(s, x=None, *_):
    m = to_regex(x).pat.search(s)
    return float(m.start()) if m else -1.0


def expand(tpl, s, start, end, caps, names):
    """Replacement patterns: $$ $& $` $' $n $<name>."""
    def one(m):
        t = m.group()
        if t == "$$":
            return "$"
        if t == "$&":
            return s[start:end]
        if t == "$`":
            return s[:start]
        if t == "$'":
            return s[end:]
        if t[1] == "<":
            return t if names is None else tostr(names.get(t[2:-1]) if names.get(t[2:-1]) is not None else "")
        for n in (3, 2):
            i = int(t[1:n])
            if 1 <= i <= len(caps):
                return (caps[i - 1] or "") + t[n:]
        return t
    return re.sub(r"\$(?:\$|&|`|'|\d\d?|<[^>]*>)", one, tpl) if "$" in tpl else tpl


def replace(s, x, to, every):
    call = to.fn if callable_(to) else None
    tpl = None if call else tostr(to)
    out, pos = [], 0
    if isinstance(x, JSRegExp):
        if every and "g" not in x.flags:
            raise type_error("replaceAll must be called with a global RegExp")
        if "g" in x.flags:
            x.props["lastIndex"].v = 0.0
            matches = all_matches(x, s)
        else:
            m = reg_match(x, s)
            matches = [m] if m else []
        for m in matches:
            out.append(s[pos:m.start()])
            caps = m.groups()
            g = groups_obj(x, m)
            if call:
                out.append(tostr(call(None, m.group(), *caps, float(m.start()), s, *([g] if g else []))))
            else:
                out.append(expand(tpl, s, m.start(), m.end(), caps, g))
            pos = m.end()
        out.append(s[pos:])
        return "".join(out)
    x = tostr(x)
    i = s.find(x)
    while i >= 0:
        out.append(s[pos:i])
        out.append(tostr(call(None, x, float(i), s)) if call else expand(tpl, s, i, i + len(x), (), None))
        pos = i + len(x)
        if not every:
            break
        i = s.find(x, pos if x else pos + 1) if pos < len(s) or x else -1
    out.append(s[pos:])
    return "".join(out)


smethod("replace", 2)(lambda s, x=None, to=None, *_: replace(s, x, to, False))
smethod("replaceAll", 2)(lambda s, x=None, to=None, *_: replace(s, x, to, True))


@smethod("split", 2)
def _(s, sep=None, limit=None, *_):
    if sep is None:
        out = [s]
    elif isinstance(sep, JSRegExp):
        out, pos, i = [], 0, 0
        if not s:
            out = [] if sep.pat.fullmatch(s) else [s]
        else:
            while i < len(s):
                m = sep.pat.search(s, i)
                if not m or m.start() >= len(s):
                    break
                if m.end() == pos:
                    i += 1      # an empty match at the split point is ignored
                    continue
                out.append(s[pos:m.start()])
                out.extend(m.groups())
                pos = i = m.end()
                if m.start() == m.end():
                    i += 1
            out.append(s[pos:])
    else:
        sep = tostr(sep)
        out = s.split(sep) if sep else list(s)
    if limit is not None:
        out = out[:int32(limit) & 0xFFFFFFFF]
    return mka(out)


# --- Error ------------------------------------------------------------------------------------------------

def error_class(name, parent=None):
    def ctor(nt, msg=None, opts=None, *_):
        e = JSError(proto_of(nt, name))
        if msg is not None:
            e.props["message"] = hidden(tostr(msg))
        if isobj(opts) and opts.has("cause"):
            e.props["cause"] = hidden(opts.get("cause"))
        capture_stack(e, 2)
        e.props["stack"] = hidden(stack_header(e) + e.frames)
        return e
    c = make_class(name, 1, lambda this=None, *a: ctor(c, *a), ctor,
                   JSObject(PROTO["Error"]) if parent else None, parent)
    PROTO[name].props["name"] = hidden(name)
    PROTO[name].props["message"] = hidden("")
    return c


def stack_header(e):
    """V8 uses the constructor's name when `name` has not been customised."""
    try:
        return error_to_string(e)
    except JSThrow:
        return "Error"


ErrorC = error_class("Error")
method(PROTO["Error"], "toString", 0, lambda this, *_: error_to_string(this))
getter(PROTO["Error"], "stack", lambda this, *_: stack_header(this) + this.frames if isinstance(this, JSError) else None,
       lambda this, v=None, *_: this.put_own("stack", hidden(v)))
for _n in ("TypeError", "RangeError", "SyntaxError", "ReferenceError", "EvalError", "URIError"):
    error_class(_n, ErrorC)


@method(ErrorC, "captureStackTrace", 2)
def _(this, o=None, *_):
    if isinstance(o, JSError):
        capture_stack(o, 2)
        o.put_own("stack", hidden(stack_header(o) + o.frames))
    elif isobj(o):
        e = JSError(PROTO["Error"])
        capture_stack(e, 2)
        o.put_own("stack", hidden(error_to_string(o) + e.frames))


def aggregate(nt, errors=None, msg=None, *_):
    e = JSError(proto_of(nt, "AggregateError"))
    if msg is not None:
        e.props["message"] = hidden(tostr(msg))
    e.props["errors"] = hidden(mka(list(iterof(errors))))
    capture_stack(e, 2)
    return e


AggregateC = make_class("AggregateError", 2, lambda this=None, *a: aggregate(AggregateC, *a), aggregate,
                        JSObject(PROTO["Error"]), ErrorC)
PROTO["AggregateError"].props["name"] = hidden("AggregateError")
PROTO["AggregateError"].props["message"] = hidden("")

# --- Map, Set, WeakMap, WeakSet, WeakRef -----------------------------------------------------------------------


def collection(name, adder):
    def ctor(nt, it=None, *_):
        m = JSMap(proto_of(nt, name), name)
        if not isnil(it):
            add_ = getn(m, adder)
            if add_ is not PROTO[name].props[adder].v or name == "Map":
                for e in iterof(it):
                    if name == "Map":
                        if not isobj(e):
                            raise type_error(f"Iterator value {to_display(e)} is not an entry object")
                        add_.fn(m, getp(e, 0.0), getp(e, 1.0))
                    else:
                        add_.fn(m, e)
            else:
                for e in iterof(it):
                    m.put(e, e)
        return m
    c = make_class(name, 0, need_new(name), ctor)
    getter(c, SYM_SPECIES, lambda this, *_: this)
    tag(PROTO[name], name)

    def cmethod(mname, length=0):
        def deco(f):
            def g(this=None, *a):
                if not isinstance(this, JSMap) or this.cls != name:
                    raise type_error(f"Method {name}.prototype.{mname} called on incompatible receiver "
                                     + to_display(this))
                return f(this, *a)
            method(PROTO[name], mname, length, g)
        return deco
    cmethod("has", 1)(lambda m, k=None, *_: map_key(k) in m.index)
    cmethod("delete", 1)(lambda m, k=None, *_: m.remove(k))
    cmethod("clear")(lambda m, *_: m.clear())

    @cmethod("forEach", 1)
    def _(m, f=None, t=None, *_):
        f = need_fn(f)
        for e in m.entries():
            f(t, e[1], e[0], m)
    getter(PROTO[name], "size", lambda this, *_: float(len(this.index)))
    kind = name + " Iterator"
    cmethod("entries")(lambda m, *_: pyiter((mka([e[0], e[1]]) for e in m.entries()), kind))
    cmethod("values")(lambda m, *_: pyiter((e[1] for e in m.entries()), kind))
    cmethod("keys")(lambda m, *_: pyiter((e[0] for e in m.entries()), kind))
    PROTO[name].props[SYM_ITER] = PROTO[name].props["entries" if name == "Map" else "values"]
    return c, cmethod


MapC, _mm = collection("Map", "set")
SetC, _sm = collection("Set", "add")


@_mm("get", 1)
def _(m, k=None, *_):
    e = m.index.get(map_key(k))
    return e[1] if e else None


_mm("set", 2)(lambda m, k=None, v=None, *_: (m.put(k, v), m)[1])
_sm("add", 1)(lambda m, k=None, *_: (m.put(k, k), m)[1])


@method(MapC, "groupBy", 2)
def _(this, items=None, f=None, *_):
    m = JSMap(PROTO["Map"], "Map")
    for k, v in group_by(items, f):
        if map_key(k) not in m.index:
            m.put(k, mka([]))
        m.index[map_key(k)][1].arr.append(v)
    return m


def set_values(o):
    if isinstance(o, JSMap):
        return [e[0] for e in o.entries()]
    return list(iter_protocol(callm(o, "keys")))


def new_set(vals):
    s = JSMap(PROTO["Set"], "Set")
    for v in vals:
        s.put(v, v)
    return s


_sm("union", 1)(lambda m, o=None, *_: new_set(set_values(m) + set_values(o)))
_sm("intersection", 1)(lambda m, o=None, *_: new_set(
    [v for v in set_values(m) if truthy(callm(o, "has", v))] if len(m.index) <= getn(o, "size")
    else [v for v in set_values(o) if map_key(v) in m.index]))
_sm("difference", 1)(lambda m, o=None, *_: new_set(v for v in set_values(m) if not truthy(callm(o, "has", v))))
_sm("symmetricDifference", 1)(lambda m, o=None, *_: new_set(
    [v for v in set_values(m) if not truthy(callm(o, "has", v))] +
    [v for v in set_values(o) if map_key(v) not in m.index]))
_sm("isSubsetOf", 1)(lambda m, o=None, *_: all(truthy(callm(o, "has", v)) for v in set_values(m)))
_sm("isSupersetOf", 1)(lambda m, o=None, *_: all(map_key(v) in m.index for v in set_values(o)))
_sm("isDisjointFrom", 1)(lambda m, o=None, *_: not any(truthy(callm(o, "has", v)) for v in set_values(m)))


def weak_class(name, adder):
    import weakref

    def ctor(nt, it=None, *_):
        w = JSWeak(proto_of(nt, name))
        w.cls, w.data = name, weakref.WeakKeyDictionary()
        if not isnil(it):
            for e in iterof(it):
                callm(w, adder, *([getp(e, 0.0), getp(e, 1.0)] if name == "WeakMap" else [e]))
        return w

    def put_weak(w, k=None, v=None, *_):
        if not isobj(k):
            raise type_error(f"Invalid value used {'as weak map key' if name == 'WeakMap' else 'in weak set'}")
        w.data[k] = v
        return w
    make_class(name, 0, need_new(name), ctor)
    p = PROTO[name]
    tag(p, name)
    method(p, adder, 2 if name == "WeakMap" else 1, put_weak)
    method(p, "has", 1, lambda w, k=None, *_: isobj(k) and k in w.data)
    method(p, "delete", 1, lambda w, k=None, *_: isobj(k) and w.data.pop(k, MISSING) is not MISSING)
    if name == "WeakMap":
        method(p, "get", 1, lambda w, k=None, *_: w.data.get(k) if isobj(k) else None)


weak_class("WeakMap", "set")
weak_class("WeakSet", "add")


def weakref_ctor(nt, v=None, *_):
    if not isobj(v):
        raise type_error("WeakRef: target must be an object")
    import weakref
    w = JSWeak(proto_of(nt, "WeakRef"))
    w.cls, w.data = "WeakRef", weakref.ref(v)
    return w


make_class("WeakRef", 1, need_new("WeakRef"), weakref_ctor)
method(PROTO["WeakRef"], "deref", 0, lambda this, *_: this.data())
tag(PROTO["WeakRef"], "WeakRef")
make_class("FinalizationRegistry", 1, need_new("FinalizationRegistry"),
           lambda nt, f=None, *_: JSObject(proto_of(nt, "FinalizationRegistry")))
method(PROTO["FinalizationRegistry"], "register", 2, lambda this, *_: None)
method(PROTO["FinalizationRegistry"], "unregister", 1, lambda this, *_: False)

# --- Promise ------------------------------------------------------------------------------------------------------


def promise_ctor(nt, f=None, *_):
    if not callable_(f):
        raise type_error(f"Promise resolver {to_display(f)} is not a function")
    p = new_promise(proto_of(nt, "Promise"))
    ok, bad = resolvers(p)
    try:
        f.fn(None, ok, bad)
    except Exception as e:
        bad.fn(None, caught(e))
    return p


PromiseC = make_class("Promise", 1, lambda this=None, *_: need_fn_msg("Promise constructor cannot be invoked "
                                                                     "without 'new'"), promise_ctor)
PromP = PROTO["Promise"]
tag(PromP, "Promise")
getter(PromiseC, SYM_SPECIES, lambda this, *_: this)


def need_fn_msg(msg):
    raise type_error(msg)


def pycall(f):
    return (lambda v: f.fn(None, v)) if callable_(f) else None


@method(PromP, "then", 2)
def _(this, ok=None, bad=None, *_):
    if not isinstance(this, JSPromise):
        raise type_error("Method Promise.prototype.then called on incompatible receiver " + to_display(this))
    return promise_then(this, pycall(ok), pycall(bad),
                        new_promise(this.proto) if this.proto is not PromP else None)


method(PromP, "catch", 1, lambda this, f=None, *_: callm(this, "then", None, f))


@method(PromP, "finally", 1)
def _(this, f=None, *_):
    if not callable_(f):
        return callm(this, "then", f, f)

    def good(_=None, v=None, *a):
        return promise_then(to_promise(f.fn(None)), lambda x: v, None)

    def bad(_=None, e=None, *a):
        def again(x):
            raise JSThrow(e)
        return promise_then(to_promise(f.fn(None)), again, None)
    return callm(this, "then", native("", good, 1), native("", bad, 1))


def rejected(v):
    p = new_promise()
    settle(p, "rejected", v)
    return p


method(PromiseC, "resolve", 1, lambda this, v=None, *_: to_promise(v))
method(PromiseC, "reject", 1, lambda this, v=None, *_: rejected(v))


@method(PromiseC, "withResolvers")
def _(this, *_):
    p = new_promise()
    ok, bad = resolvers(p)
    return mko({"promise": p, "resolve": ok, "reject": bad})


@method(PromiseC, "try", 1)
def _(this, f=None, *a):
    try:
        return to_promise(need_fn(f)(None, *a))
    except Exception as e:
        return rejected(caught(e))


def combinator(name, on_ok, on_bad, finish):
    """Promise.all and friends. on_* return (stored value, settle now with state)."""
    @method(PromiseC, name, 1)
    def _(this, it=None, *_):
        out = new_promise()
        vals, left = [], [1]

        def done():
            left[0] -= 1
            if not left[0]:
                finish(out, vals)

        def hook(i, how):
            fired = []

            def f(this=None, v=None, *_):
                if fired:
                    return
                fired.append(1)
                if how is None:
                    return
                state, v = how(v)
                if state:
                    resolve_promise(out, v) if state == "fulfilled" else settle(out, state, v)
                else:
                    vals[i] = v
                    done()
            return native("", f, 1)
        try:
            for i, x in enumerate(iterof(it)):
                vals.append(None)
                left[0] += 1
                callm(callm(PromiseC, "resolve", x), "then", hook(i, on_ok), hook(i, on_bad))
        except Exception as e:
            settle(out, "rejected", caught(e))
        done()
        return out


def all_failed(out, vals):
    e = mkerror("AggregateError", "All promises were rejected")
    e.props["errors"] = hidden(mka(vals))
    settle(out, "rejected", e)


combinator("all", lambda v: (None, v), lambda e: ("rejected", e), lambda out, vals: resolve_promise(out, mka(vals)))
combinator("allSettled", lambda v: (None, mko({"status": "fulfilled", "value": v})),
           lambda e: (None, mko({"status": "rejected", "reason": e})),
           lambda out, vals: resolve_promise(out, mka(vals)))
combinator("any", lambda v: ("fulfilled", v), lambda e: (None, e), all_failed)
combinator("race", lambda v: ("fulfilled", v), lambda e: ("rejected", e), lambda out, vals: None)

# --- timers ---------------------------------------------------------------------------------------------------------


class Timer:
    def __init__(self, id, due, every, fn, args):
        self.id, self.due, self.every, self.fn, self.args = id, due, every, fn, args


R.timers = {}
R.timer_id = 0
R.now = time.monotonic()


def add_timer(repeat):
    def f(this=None, fn=None, ms=None, *args):
        need_fn(fn)
        ms = to_num(ms)
        ms = max(1.0, ms) / 1000 if 1 <= ms < 2147483648 else 0.001
        R.timer_id += 1
        R.timers[R.timer_id] = Timer(R.timer_id, R.now + ms, ms if repeat else None, fn, args)
        return float(R.timer_id)
    return f


method(GLOBAL, "setTimeout", 2, add_timer(False))
method(GLOBAL, "setInterval", 2, add_timer(True))
for _n in ("clearTimeout", "clearInterval"):
    method(GLOBAL, _n, 1, lambda this, i=None, *_: (R.timers.pop(i, None), None)[1])
method(GLOBAL, "queueMicrotask", 1, lambda this, f=None, *_: R.microtasks.append(
    ((lambda _, g=need_fn(f): g(None)), None)))

# --- JSON -----------------------------------------------------------------------------------------------------------------

JSONO = JSObject(ObjectProto)
GLOBAL.put_own("JSON", hidden(JSONO))
tag(JSONO, "JSON")
_json_tok = re.compile(r'[ \t\n\r]*(?:([{}\[\],:])|"((?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*)"'
                       r'|(-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)|(true|false|null))')
_json_esc = re.compile(r'\\(?:u([0-9a-fA-F]{4})|(.))')
_json_simple = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def json_parse(s):
    pos = 0

    def fail(at):
        while at < len(s) and s[at] in " \t\n\r":
            at += 1
        if at >= len(s):
            raise syntax_error("Unexpected end of JSON input")
        shown = f'"{s}"' if len(s) <= 40 else f'..."{s[max(0, at - 10):at + 10]}"...'
        raise syntax_error(f"Unexpected token '{s[at]}', {shown} is not valid JSON")

    def tok():
        nonlocal pos
        m = _json_tok.match(s, pos)
        if not m:
            fail(pos)
        start, pos = pos, m.end()
        return m, start

    def text(t):
        if "\\" not in t:
            return t
        return _json_esc.sub(lambda m: chr(int(m[1], 16)) if m[1] else _json_simple.get(m[2], m[2]), t)

    def value(m, start):
        nonlocal pos
        i = m.lastindex
        if i == 2:
            return text(m[2])
        if i == 3:
            return float(m[3])
        if i == 4:
            return {"true": True, "false": False, "null": null}[m[4]]
        if m[1] == "[":
            arr = []
            m, start = tok()
            if m[1] == "]":
                return mka(arr)
            while True:
                arr.append(value(m, start))
                m, start = tok()
                if m[1] == "]":
                    return mka(arr)
                if m[1] != ",":
                    fail(start)
                m, start = tok()
        if m[1] == "{":
            props = {}
            m, start = tok()
            if m[1] == "}":
                return mko(props)
            while True:
                if m.lastindex != 2:
                    fail(start)
                k = text(m[2])
                m, start = tok()
                if m[1] != ":":
                    fail(start)
                props[k] = value(*tok())
                m, start = tok()
                if m[1] == "}":
                    return mko(props)
                if m[1] != ",":
                    fail(start)
                m, start = tok()
        fail(start)
    v = value(*tok())
    if s[pos:].strip(" \t\n\r"):
        raise syntax_error(f"Unexpected non-whitespace character after JSON at position {pos}")
    return v


@method(JSONO, "parse", 2)
def _(this, s=None, f=None, *_):
    v = json_parse(tostr(s))
    if not callable_(f):
        return v

    def walk(o, k):
        v = o.get(k)
        if isobj(v):
            for x in enum_keys(v):
                r = walk(v, x)
                if r is None:
                    v.delete(x)
                else:
                    v.put_own(x, r)
        return f.fn(o, k, v)
    return walk(mko({"": v}), "")


_quote_re = re.compile(r'["\\\x00-\x1f]|[\ud800-\udbff][\udc00-\udfff]|[\ud800-\udfff]')
_quote_map = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def json_quote(s):
    def one(m):
        c = m.group()
        return c if len(c) == 2 else _quote_map.get(c) or f"\\u{ord(c):04x}"
    return '"' + _quote_re.sub(one, s) + '"'


@method(JSONO, "stringify", 3)
def json_stringify(this, v=None, f=None, space=None, *_):
    if isinstance(space, JSWrapper):
        space = space.value
    gap = " " * int(min(max(toint(space), 0), 10)) if type(space) is float else space[:10] if type(space) is str else ""
    allow = None
    if is_array(f):
        allow = list(dict.fromkeys(tostr(x) for x in aslist(f) if type(x) in (str, float) or isinstance(x, JSWrapper)))
    call = f.fn if callable_(f) else None
    stack = []

    def ser(holder, k, v, indent):
        if isobj(v) or type(v) is int:
            t = getp(v, "toJSON")
            if callable_(t):
                v = t.fn(v, k)
        if call:
            v = call(holder() if callable(holder) else holder, k, v)
        t = type(v)
        if t is str:
            return json_quote(v)
        if t is float:
            return num_to_str(v) if v - v == 0 else "null"
        if t is bool:
            return "true" if v else "false"
        if v is null:
            return "null"
        if t is int:
            raise type_error("Do not know how to serialize a BigInt")
        if not isobj(v) or callable_(v):
            return None
        if isinstance(v, JSWrapper) and type(v.value) is not Symbol:
            return ser(holder, k, v.value, indent)
        if any(x is v for x in stack):
            raise type_error("Converting circular structure to JSON\n    --> starting at object with constructor "
                             f"'{class_name(v)}'\n    --- property '{k}' closes the circle")
        stack.append(v)
        inner = indent + gap
        if is_array(v):
            parts = [ser(v, str(i), val(x), inner) or "null" for i, x in enumerate(list(aslist(v)))]
            a, b = "[", "]"
        else:
            parts = []
            for x in enum_keys(v) if allow is None else allow:
                r = ser(v, x, v.get(x), inner)
                if r is not None:
                    parts.append(json_quote(x) + (": " if gap else ":") + r)
            a, b = "{", "}"
        stack.pop()
        if not parts:
            return a + b
        if gap:
            return f"{a}\n{inner}" + f",\n{inner}".join(parts) + f"\n{indent}{b}"
        return a + ",".join(parts) + b
    return ser(lambda: mko({"": v}), "", v, "")


# --- Date ----------------------------------------------------------------------------------------------------------------------

DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def days_from_civil(y, m, d):
    """Days since 1970-01-01 in the proleptic Gregorian calendar (m is 1-12)."""
    y -= m <= 2
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    return era * 146097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719468


def civil_from_days(z):
    z += 719468
    era = z // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    m = mp + (3 if mp < 10 else -9)
    return yoe + era * 400 + (m <= 2), m, doy - (153 * mp + 2) // 5 + 1


def make_time(parts):
    """[year, month0, day, h, m, s, ms] as floats -> ms since the epoch (no time zone)."""
    if any(p - p != 0 for p in parts):
        return nan
    y, mo, d, h, mi, s, ms = map(int, parts)
    y, mo = y + mo // 12, mo % 12
    t = (days_from_civil(y, mo + 1, 1) + d - 1) * 86400000 + h * 3600000 + mi * 60000 + s * 1000 + ms
    return clip(float(t))


def clip(t):
    return float(int(t)) if t == t and abs(t) <= 8.64e15 else nan


def split_time(t):
    """ms -> [year, month0, day, h, m, s, ms, weekday]"""
    days, ms = divmod(int(t), 86400000)
    y, m, d = civil_from_days(days)
    return [y, m - 1, d, ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000, (days + 4) % 7]


def tz_offset(t):
    """Local time zone offset in ms at UTC time t."""
    secs = t / 1000
    if not 0 <= secs < 32503680000:
        # Outside what the C library handles: use the same date in a nearby year
        y = split_time(t)[0]
        secs = (t + make_time([1972.0 + (y - 1972) % 28, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0])
                - make_time([float(y), 0.0, 1.0, 0.0, 0.0, 0.0, 0.0])) / 1000
    try:
        return time.localtime(max(secs, 86400)).tm_gmtoff * 1000
    except (OSError, OverflowError, ValueError):
        return -time.timezone * 1000


def local(t):
    return t + tz_offset(t)


def to_utc(t):
    if t != t:
        return t
    return clip(t - tz_offset(t - tz_offset(t)))


_iso_re = re.compile(r"([+-]\d{6}|\d{4})(?:-(\d\d)(?:-(\d\d))?)?(?:[T ](\d\d):(\d\d)(?::(\d\d)(?:[.,](\d+))?)?)?\s*"
                     r"(Z|[+-]\d\d:?\d\d)?")


def parse_date(s):
    s = s.strip()
    m = _iso_re.fullmatch(s)
    if m:
        y, mo, d, h, mi, sec, ms, tz = m.groups()
        if not (1 <= int(mo or 1) <= 12 and 1 <= int(d or 1) <= 31 and int(h or 0) <= 24 and int(mi or 0) < 60
                and int(sec or 0) < 60):
            return nan
        t = make_time([float(y), float(mo or 1) - 1, float(d or 1), float(h or 0), float(mi or 0), float(sec or 0),
                       float((ms or "0").ljust(3, "0")[:3])])
        if tz and tz != "Z":
            return t - (1 if tz[0] == "+" else -1) * (int(tz[1:3]) * 60 + int(tz[-2:])) * 60000
        return t if tz or (h is None and "T" not in s) else to_utc(t)
    # Free-form dates such as "Dec 25, 1995 13:30 GMT+0100"
    s = re.sub(r"\([^)]*\)", " ", s)
    y = mo = d = None
    clock, tz = [0, 0, 0], None
    m = re.search(r"(\d\d?):(\d\d)(?::(\d\d))?\s*([ap]m)?", s, re.I)
    if m:
        clock = [int(m[1]), int(m[2]), int(m[3] or 0)]
        if m[4]:
            clock[0] = clock[0] % 12 + (12 if m[4].lower() == "pm" else 0)
        s = s[:m.start()] + " " + s[m.end():]
    m = re.search(r"\b(?:GMT|UTC|Z)?\s*([+-]\d{4})\b|\b(?:GMT|UTC|Z)\b", s)
    if m:
        tz = 0 if not m[1] else (1 if m[1][0] == "+" else -1) * (int(m[1][1:3]) * 60 + int(m[1][3:]))
        s = s[:m.start()] + " " + s[m.end():]
    m = re.search(r"\b(\d\d?)/(\d\d?)/(\d{4})\b", s)
    if m:
        mo, d, y = int(m[1]) - 1, int(m[2]), int(m[3])
    else:
        for w in re.findall(r"[A-Za-z]+|\d+", s):
            if w[0].isdigit():
                if len(w) > 2 or (d is not None and y is None):
                    y = int(w)
                elif d is None:
                    d = int(w)
            elif w[:3].title() in MONTHS:
                mo = MONTHS.index(w[:3].title())
            elif w[:3].title() not in DAYS:
                return nan
    if y is None or mo is None:
        return nan
    t = make_time([float(x) for x in (y, mo, d or 1, *clock, 0)])
    return to_utc(t) if tz is None else t - tz * 60000


def date_parts(args):
    p = [to_num(a) for a in args[:7]]
    p += [0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0][len(p):]
    if p[0] == p[0] and 0 <= int(p[0]) <= 99:
        p[0] = 1900.0 + int(p[0])
    return p


def now():
    return float(time.time_ns() // 1000000)


def date_ctor(nt, *a):
    d = JSDate(proto_of(nt, "Date"))
    if not a:
        d.t = now()
    elif len(a) == 1:
        v = a[0].t if isinstance(a[0], JSDate) else toprim(a[0]) if isobj(a[0]) else a[0]
        d.t = parse_date(v) if type(v) is str else clip(to_num(v))
    else:
        d.t = to_utc(make_time(date_parts(a)))
    return d


def fmt_date(t):
    y, m, d, *_, wd = split_time(local(t))
    return f"{DAYS[wd]} {MONTHS[m]} {d:02} {y:04}"


def fmt_clock(t):
    p = split_time(local(t))
    off = tz_offset(t) // 60000
    name = time.tzname[1 if time.localtime(min(max(t / 1000, 86400), 32503680000 - 1)).tm_isdst > 0 else 0]
    return (f"{p[3]:02}:{p[4]:02}:{p[5]:02} GMT{'+' if off >= 0 else '-'}{abs(off) // 60:02}{abs(off) % 60:02} "
            f"({name if name != 'UTC' else 'Coordinated Universal Time'})")


def fmt_iso(t):
    p = split_time(t)
    y = f"{p[0]:04}" if 0 <= p[0] <= 9999 else f"{'-' if p[0] < 0 else '+'}{abs(p[0]):06}"
    return f"{y}-{p[1] + 1:02}-{p[2]:02}T{p[3]:02}:{p[4]:02}:{p[5]:02}.{p[6]:03}Z"


def fmt_utc(t):
    p = split_time(t)
    return f"{DAYS[p[7]]}, {p[2]:02} {MONTHS[p[1]]} {p[0]:04} {p[3]:02}:{p[4]:02}:{p[5]:02} GMT"


def loc_date(t):
    p = split_time(local(t))
    return f"{p[1] + 1}/{p[2]}/{p[0]}"


def loc_time(t):
    p = split_time(local(t))
    return f"{p[3] % 12 or 12}:{p[4]:02}:{p[5]:02} {'PM' if p[3] >= 12 else 'AM'}"


DateC = make_class("Date", 7, lambda this=None, *_: f"{fmt_date(now())} {fmt_clock(now())}", date_ctor)
DateP = PROTO["Date"]
method(DateC, "now", 0, lambda this, *_: now())
method(DateC, "parse", 1, lambda this, s=None, *_: parse_date(tostr(s)))
method(DateC, "UTC", 7, lambda this, *a: make_time(date_parts(a)))


def this_date(d):
    if not isinstance(d, JSDate):
        raise type_error("this is not a Date object.")
    return d.t


for _n, _f in (("toString", lambda t: f"{fmt_date(t)} {fmt_clock(t)}"), ("toDateString", fmt_date),
               ("toTimeString", fmt_clock), ("toUTCString", fmt_utc), ("toGMTString", fmt_utc),
               ("toLocaleDateString", loc_date), ("toLocaleTimeString", loc_time),
               ("toLocaleString", lambda t: f"{loc_date(t)}, {loc_time(t)}")):
    method(DateP, _n, 0, lambda this, *_, f=_f: f(this_date(this)) if this_date(this) == this.t else "Invalid Date")


@method(DateP, "toISOString")
def _(this, *_):
    if this_date(this) != this.t:
        raise range_error("Invalid time value")
    return fmt_iso(this.t)


method(DateP, "toJSON", 1, lambda this, *_: callm(this, "toISOString") if this_date(this) == this.t else null)
method(DateP, SYM_PRIM, 1, lambda this, h=None, *_: this_date(this) if h == "number" else callm(this, "toString"))
for _n in ("getTime", "valueOf"):
    method(DateP, _n, 0, lambda this, *_: this_date(this))
method(DateP, "setTime", 1, lambda this, t=None, *_: (setattr(this, "t", clip(to_num(t))), this.t)[1])
method(DateP, "getTimezoneOffset", 0, lambda this, *_: -tz_offset(this.t) / 60000 if this.t == this.t else nan)
method(DateP, "getYear", 0, lambda this, *_: split_time(local(this.t))[0] - 1900.0 if this.t == this.t else nan)


def date_field(name, i):
    for utc in (False, True):
        u = "UTC" if utc else ""

        def get(this, *_, utc=utc):
            t = this_date(this)
            return float(split_time(t if utc else local(t))[i]) if t == t else nan
        method(DateP, f"get{u}{name}", 0, get)
        if name == "Day":
            continue

        def set_(this, *a, utc=utc):
            t = this_date(this)
            if t != t:
                if i:
                    return nan
                t = 0.0
            p = [float(x) for x in split_time(t if utc else local(t))[:7]]
            for j, v in enumerate(a[:3 if i < 3 else 4] or (None,)):
                if i + j < 7:
                    p[i + j] = to_num(v)
            t = make_time(p)
            this.t = t if utc else to_utc(t)
            return this.t
        method(DateP, f"set{u}{name}", 1, set_)


for _i, _n in enumerate(("FullYear", "Month", "Date", "Hours", "Minutes", "Seconds", "Milliseconds", "Day")):
    date_field(_n, _i)

# --- ArrayBuffer and typed arrays -------------------------------------------------------------------------------------------------


def int_conv(size, signed):
    mask = (1 << size * 8) - 1
    top = 1 << (size * 8 - 1)

    def conv(v):
        if type(v) is not float:
            v = to_num(v)
        if 0.0 <= v < top:
            return int(v)
        n = int(v) & mask if v - v == 0 else 0
        return n - mask - 1 if signed and n & top else n
    return conv


def big_conv(signed):
    def conv(v):
        n = to_bigint(v) & (1 << 64) - 1
        return n - (1 << 64) if signed and n >> 63 else n
    return conv


def f32(v):
    v = to_num(v)
    try:
        struct.pack("<f", v)
        return v
    except OverflowError:
        return math.copysign(inf, v)


TYPED.update({
    "Int8Array": ("b", 1, int_conv(1, True)), "Uint8Array": ("B", 1, int_conv(1, False)),
    "Uint8ClampedArray": ("B", 1, lambda v: (lambda n: 0 if n != n else round(min(max(n, 0), 255)))(to_num(v))),
    "Int16Array": ("h", 2, int_conv(2, True)), "Uint16Array": ("H", 2, int_conv(2, False)),
    "Int32Array": ("i", 4, int_conv(4, True)), "Uint32Array": ("I", 4, int_conv(4, False)),
    "Float32Array": ("f", 4, f32), "Float64Array": ("d", 8, to_num),
    "BigInt64Array": ("q", 8, big_conv(True)), "BigUint64Array": ("Q", 8, big_conv(False))})


def new_buffer(n, proto=None):
    b = JSBuffer(proto or PROTO["ArrayBuffer"])
    if not 0 <= n < 2 ** 33:
        raise range_error("Array buffer allocation failed")
    b.data = bytearray(n)
    return b


BufferC = make_class("ArrayBuffer", 1, need_new("ArrayBuffer"),
                     lambda nt, n=None, *_: new_buffer(toint(n), proto_of(nt, "ArrayBuffer")))
getter(PROTO["ArrayBuffer"], "byteLength", lambda this, *_: float(len(this.data)))
tag(PROTO["ArrayBuffer"], "ArrayBuffer")
method(BufferC, "isView", 1, lambda this, v=None, *_: isinstance(v, JSTyped))


@method(PROTO["ArrayBuffer"], "slice", 2)
def _(this, a=None, b=None, *_):
    out = new_buffer(0)
    n = len(this.data)
    out.data = this.data[rel(a, n):rel(b, n, n)]
    return out


TypedP = JSObject(ObjectProto)
TypedC = native("TypedArray", need_new("TypedArray"), 0, lambda nt, *_: need_fn_msg(
    "Abstract class TypedArray not directly constructable"))
TypedC.props["prototype"] = Prop(TypedP, False, False, False)
TypedP.props["constructor"] = hidden(TypedC)


def new_typed(kind, vals, proto=None):
    n = vals if type(vals) is int else len(vals)
    t = JSTyped(proto or PROTO[kind], kind, new_buffer(n * TYPED[kind][1]), 0, n)
    if type(vals) is not int:
        for i, v in enumerate(vals):
            t.put_at(i, val(v))
    return t


def typed_values(t):
    if not isinstance(t, JSTyped):
        raise type_error("this is not a typed array.")
    return [t.at(i) for i in range(t.n)]


def typed_class(kind):
    size = TYPED[kind][1]

    def ctor(nt, v=None, off=None, n=None, *_):
        proto = proto_of(nt, kind)
        if isinstance(v, JSBuffer):
            off = toint(off)
            if off % size:
                raise range_error(f"start offset of {kind} should be a multiple of {size}")
            rest = len(v.data) - off
            if n is None and rest % size:
                raise range_error(f"byte length of {kind} should be a multiple of {size}")
            n = rest // size if n is None else toint(n)
            if n * size > rest or rest < 0:
                raise range_error(f"Invalid typed array length: {n}")
            return JSTyped(proto, kind, v, off, n)
        if isinstance(v, JSTyped):
            return new_typed(kind, typed_values(v), proto)
        if isobj(v):
            return new_typed(kind, list(iterof(v)) if not isnil(getp(v, SYM_ITER)) else aslist(v), proto)
        n = toint(v)
        if n < 0:
            raise range_error(f"Invalid typed array length: {n}")
        return new_typed(kind, n, proto)
    c = make_class(kind, 3, need_new(kind), ctor, JSObject(TypedP), TypedC)
    for o in (c, PROTO[kind]):
        o.props["BYTES_PER_ELEMENT"] = Prop(float(size), False, False, False)
    method(c, "from", 1, lambda this, src=None, f=None, *_: new_typed(kind, array_from(ArrayC, src, f).arr))
    method(c, "of", 0, lambda this, *a: new_typed(kind, list(a)))


for _n in TYPED:
    typed_class(_n)
getter(TypedP, "length", lambda this, *_: float(this.n))
getter(TypedP, "byteLength", lambda this, *_: float(this.n * TYPED[this.kind][1]))
getter(TypedP, "byteOffset", lambda this, *_: float(this.off))
getter(TypedP, "buffer", lambda this, *_: this.buf)
getter(TypedP, SYM_TAG, lambda this, *_: this.kind if isinstance(this, JSTyped) else None)


def borrow(name, how):
    """Typed array method built on the Array version. how: value, array or self."""
    fn = ArrayProto.props[name].v.fn

    def g(this=None, *a):
        tmp = mka(typed_values(this))
        r = fn(tmp, *a)
        if how == "self":
            for i, v in enumerate(tmp.arr):
                this.put_at(i, v)
            return this
        return new_typed(this.kind, r.arr) if how == "array" else r
    method(TypedP, name, 1, g)


for _n in ("forEach some every find findIndex findLast findLastIndex reduce reduceRight indexOf lastIndexOf includes "
           "join at keys values entries").split():
    borrow(_n, "value")
for _n in "map filter slice toReversed with".split():
    borrow(_n, "array")
for _n in "fill reverse copyWithin".split():
    borrow(_n, "self")
method(TypedP, "toString", 0, lambda this, *_: callm(this, "join"))
TypedP.props[SYM_ITER] = TypedP.props["values"]


def typed_sorted(this, f):
    v = typed_values(this)
    if f is None:
        v.sort(key=lambda x: (x != x, x, math.copysign(1, x)))
        return v
    return sort_values(v, f)


@method(TypedP, "sort", 1)
def _(this, f=None, *_):
    for i, v in enumerate(typed_sorted(this, f)):
        this.put_at(i, v)
    return this


method(TypedP, "toSorted", 1, lambda this, f=None, *_: new_typed(this.kind, typed_sorted(this, f)))


@method(TypedP, "set", 1)
def _(this, src=None, off=None, *_):
    vals = typed_values(src) if isinstance(src, JSTyped) else aslist(src)
    off = toint(off)
    if off < 0 or off + len(vals) > this.n:
        raise range_error("offset is out of bounds")
    for i, v in enumerate(list(vals)):
        this.put_at(off + i, val(v))


@method(TypedP, "subarray", 2)
def _(this, a=None, b=None, *_):
    lo, hi = rel(a, this.n), rel(b, this.n, this.n)
    return JSTyped(this.proto, this.kind, this.buf, this.off + lo * TYPED[this.kind][1], max(hi - lo, 0))


def dataview_ctor(nt, b=None, off=None, n=None, *_):
    if not isinstance(b, JSBuffer):
        raise type_error("First argument to DataView constructor must be an ArrayBuffer")
    t = JSWeak(proto_of(nt, "DataView"))
    off = toint(off)
    t.cls, t.data = "DataView", (b, off, len(b.data) - off if n is None else toint(n))
    return t


make_class("DataView", 1, need_new("DataView"), dataview_ctor)
DV = PROTO["DataView"]
tag(DV, "DataView")
getter(DV, "buffer", lambda this, *_: this.data[0])
getter(DV, "byteOffset", lambda this, *_: float(this.data[1]))
getter(DV, "byteLength", lambda this, *_: float(this.data[2]))


def dv_access(kind):
    code, size, conv = TYPED[kind]

    def where(this, i):
        b, off, n = this.data
        i = toint(i)
        if i < 0 or i + size > n:
            raise range_error("Offset is outside the bounds of the DataView")
        return b.data, off + i

    def get(this, i=None, little=None, *_):
        data, at = where(this, i)
        v = struct.unpack_from(("<" if truthy(little) else ">") + code, data, at)[0]
        return v if kind.startswith("Big") else float(v)

    def set_(this, i=None, v=None, little=None, *_):
        v = conv(v)
        data, at = where(this, i)
        struct.pack_into(("<" if truthy(little) else ">") + code, data, at, v)
    method(DV, "get" + kind[:-5], 1, get)
    method(DV, "set" + kind[:-5], 2, set_)


for _n in TYPED:
    if "Clamped" not in _n:
        dv_access(_n)

# --- Reflect and Proxy ---------------------------------------------------------------------------------------------------------------

ReflectO = JSObject(ObjectProto)
GLOBAL.put_own("Reflect", hidden(ReflectO))
tag(ReflectO, "Reflect")


def rmethod(name, length):
    def deco(f):
        def g(this=None, o=None, *a):
            if not isobj(o):
                raise type_error(f"Reflect.{name} called on non-object")
            return f(o, *a)
        method(ReflectO, name, length, g)
    return deco


rmethod("get", 2)(lambda o, k=None, r=None, *_: o.get(tokey(k), r))
rmethod("set", 3)(lambda o, k=None, v=None, r=None, *_: o.set(tokey(k), v, r))
rmethod("has", 2)(lambda o, k=None, *_: o.has(tokey(k)))
rmethod("deleteProperty", 2)(lambda o, k=None, *_: o.delete(tokey(k)))
rmethod("ownKeys", 1)(lambda o, *_: mka([k for k in o.keys() if type(k) is not PrivName]))
rmethod("getPrototypeOf", 1)(lambda o, *_: o.get_proto() or null)
rmethod("setPrototypeOf", 2)(lambda o, p=None, *_: o.set_proto(None if p is null else p))
rmethod("defineProperty", 3)(lambda o, k=None, d=None, *_: o.define(tokey(k), to_desc(d)))
rmethod("getOwnPropertyDescriptor", 2)(lambda o, k=None, *_: own_desc(o, tokey(k)))
rmethod("isExtensible", 1)(lambda o, *_: o.is_ext())
rmethod("preventExtensions", 1)(lambda o, *_: o.prevent_ext())
rmethod("apply", 3)(lambda f, t=None, a=None, *_: need_fn(f)(t, *arg_list(a)))
rmethod("construct", 2)(lambda f, a=None, nt=None, *_: construct(f, *arg_list(a), nt=nt))


def proxy_ctor(nt, target=None, handler=None, *_):
    if not isobj(target) or not isobj(handler):
        raise type_error("Cannot create proxy with a non-object as target or handler")
    return (JSCallableProxy if callable_(target) else JSProxy)(target, handler)


ProxyC = make_class("Proxy", 2, need_new("Proxy"), proxy_ctor)


@method(ProxyC, "revocable", 2)
def _(this, t=None, h=None, *_):
    p = proxy_ctor(None, t, h)

    def revoke(this=None, *_):
        p.handler = None
    return mko({"proxy": p, "revoke": native("", revoke)})


# --- URI functions, globalThis, structuredClone -----------------------------------------------------------------------------------------

def uri_encoder(safe):
    safe = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.!~*'()" + safe)

    def f(this=None, s=None, *_):
        out = []
        for c in code_points(tostr(s)):
            if c in safe:
                out.append(c)
            elif len(c) == 1 and "\ud800" <= c <= "\udfff":
                raise JSThrow(mkerror("URIError", "URI malformed"))
            else:
                out.extend(f"%{b:02X}" for b in from16(c).encode())
        return "".join(out)
    return f


def uri_decoder(keep):
    def one(m):
        try:
            text = bytes.fromhex(m.group().replace("%", "")).decode()
        except ValueError:
            raise JSThrow(mkerror("URIError", "URI malformed")) from None
        return "".join(f"%{ord(c):02X}" if c in keep else to16(c) for c in text)

    def f(this=None, s=None, *_):
        s = tostr(s)
        if re.search(r"%(?![0-9a-fA-F]{2})", s):
            raise JSThrow(mkerror("URIError", "URI malformed"))
        return re.sub(r"(?:%[0-9a-fA-F]{2})+", one, s)
    return f


method(GLOBAL, "encodeURIComponent", 1, uri_encoder(""))
method(GLOBAL, "encodeURI", 1, uri_encoder(";/?:@&=+$,#"))
method(GLOBAL, "decodeURIComponent", 1, uri_decoder(""))
method(GLOBAL, "decodeURI", 1, uri_decoder(";/?:@&=+$,#"))
method(GLOBAL, "escape", 1, lambda this, s=None, *_: re.sub(
    r"[^A-Za-z0-9@*_+\-./]", lambda m: f"%{ord(m.group()):02X}" if m.group() < "\u0100" else f"%u{ord(m.group()):04X}",
    tostr(s)))
method(GLOBAL, "unescape", 1, lambda this, s=None, *_: re.sub(
    r"%u([0-9a-fA-F]{4})|%([0-9a-fA-F]{2})", lambda m: chr(int(m[1] or m[2], 16)), tostr(s)))
GLOBAL.put_own("globalThis", hidden(GLOBAL))
for _n, _v in (("undefined", None), ("NaN", nan), ("Infinity", inf)):
    GLOBAL.put_own(_n, Prop(_v, False, False, False))
# eval always runs in the global scope (an "indirect eval")
method(GLOBAL, "eval", 1, lambda this, s=None, *_: R.compile(s, "eval")(GLOBAL) if type(s) is str else s)


def clone_error(msg):
    e = mkerror("Error", msg)
    e.props["name"] = hidden("DataCloneError")
    return JSThrow(e)


@method(GLOBAL, "structuredClone", 1)
def _(this, v=None, *_):
    seen = {}

    def clone(v):
        if not isobj(v):
            if type(v) is Symbol:
                raise clone_error(f"{v!r} could not be cloned.")
            return v
        if id(v) in seen:
            return seen[id(v)]
        if callable_(v):
            raise clone_error(f"{to_display(v)} could not be cloned.")
        if isinstance(v, JSArray):
            r = seen[id(v)] = mka([])
            r.arr.extend(x if x is HOLE else clone(x) for x in v.arr)
        elif isinstance(v, JSMap):
            r = seen[id(v)] = JSMap(PROTO[v.cls], v.cls)
            for e in v.entries():
                r.put(clone(e[0]), clone(e[1]))
        elif isinstance(v, JSDate):
            r = JSDate(DateP)
            r.t = v.t
        elif isinstance(v, JSRegExp):
            r = mkregex(v.source, v.flags)
        elif isinstance(v, JSTyped):
            r = new_typed(v.kind, typed_values(v))
        elif isinstance(v, JSWrapper):
            r = toobj(v.value)
        elif isinstance(v, JSError):
            r = JSError(v.proto)
            r.props = dict(v.props)
        else:
            r = seen[id(v)] = JSObject(ObjectProto)
            for k in enum_keys(v):
                r.props[k] = clone(v.get(k))
        return r
    return clone(v)


# --- console -------------------------------------------------------------------------------------------------------------------------------

_ident_re = re.compile(r"[A-Za-z_]\w*\Z", re.A)


def quote(s):
    q = "'" if "'" not in s else '"' if '"' not in s else "`" if "`" not in s and "${" not in s else "'"
    out = []
    for c in code_points(s):
        if c == q or c == "\\":
            out.append("\\" + c)
        elif c < " " or c == "\x7f":
            out.append(_quote_map.get(c) if c in "\b\f\n\r\t" else "\\v" if c == "\v" else f"\\x{ord(c):02X}")
        elif len(c) == 1 and "\ud800" <= c <= "\udfff":
            out.append(f"\\u{ord(c):04X}")
        else:
            out.append(c)
    return q + "".join(out) + q


class Inspector:
    """Formats values the way Node's console.log does."""
    def __init__(self, depth=2):
        self.max = depth
        self.stack = []
        self.circular = []
        self.deepest = 0
        self.indent = 0

    def prim(self, v):
        if type(v) is str:
            return quote(v)
        if type(v) is float:
            return "-0" if v == 0 and math.copysign(1, v) < 0 else num_to_str(v)
        if type(v) is int:
            return bigstr(v) + "n"
        return repr(v) if type(v) is Symbol else tostr(v)

    def show(self, v, level=0, typed=False):
        if not isobj(v):
            return self.prim(v)
        if isinstance(v, JSProxy):
            return self.show(v.target, level) if v.handler else "<Revoked Proxy>"
        if any(x is v for x in self.stack):
            if not any(x is v for x in self.circular):
                self.circular.append(v)
            return f"[Circular *{next(i for i, x in enumerate(self.circular) if x is v) + 1}]"
        return self.obj(v, level)

    def key(self, k):
        if type(k) is Symbol:
            return repr(k)
        return k if _ident_re.match(k) else quote(k)

    def obj(self, v, level):
        name = class_name(v)
        nullproto = v.get_proto() is None
        t = v.get(SYM_TAG) if not isinstance(v, JSTyped) else None
        t = t if type(t) is str and t and t != name else ""
        keys = [k for k in v.keys() if (type(k) is str or type(k) is Symbol) and
                (lambda p: p is not MISSING and (type(p) is not Prop or p.e))(v.get_own(k))]
        braces = ["{", "}"]
        base = ""
        group = False
        items = None        # thunk producing the special entries

        def prefix(default, size=None):
            s = f"[{default}{f'({size})' if size is not None else ''}: null prototype] " if nullproto else \
                f"{name or default}{f'({size})' if size is not None else ''} "
            return s + (f"[{t}] " if t else "")
        if isinstance(v, JSArguments):
            braces[0] = "[Arguments] {"
            if not keys:
                return "[Arguments] {}"
        elif isinstance(v, JSArray):
            keys = [k for k in keys if type(k) is Symbol or not is_index(k or "x")]
            braces = ["[", "]"]
            if name != "Array" or t:
                braces[0] = prefix("Array", len(v.arr)) + "["
            group = True
            items = lambda: self.array(v.arr, level)
            if not v.arr and not keys:
                return braces[0] + "]"
        elif isinstance(v, JSTyped):
            keys = [k for k in keys if type(k) is Symbol or not is_index(k)]
            braces = [prefix(v.kind, v.n) + "[", "]"]
            group = True
            items = lambda: self.array(typed_values(v), level)
            if not v.n and not keys:
                return braces[0] + "]"
        elif isinstance(v, JSMap):
            braces[0] = prefix(v.cls, len(v.index)) + "{"
            if v.cls == "Map":
                items = lambda: [f"{self.sub(e[0], level)} => {self.sub(e[1], level)}" for e in v.entries()]
            else:
                items = lambda: [self.sub(e[0], level) for e in v.entries()]
            if not v.index and not keys:
                return braces[0] + "}"
        elif callable_(v):
            base = self.function(v, name, t, nullproto)
            if not keys:
                return base
        elif isinstance(v, JSError):
            base = self.error(v, keys)
            for k in ("cause", "errors"):
                if v.get_own(k) is not MISSING and k not in keys:
                    keys.append(k)
            if not keys:
                return base
        elif isinstance(v, JSRegExp):
            base = f"/{v.source}/{v.flags}"
            if not keys:
                return base
        elif isinstance(v, JSDate):
            base = fmt_iso(v.t) if v.t == v.t else "Invalid Date"
            if not keys:
                return base
        elif isinstance(v, JSWrapper):
            keys = [k for k in keys if type(k) is Symbol or not (type(v.value) is str and is_index(k))]
            base = f"[{v.cls}{f' ({name})' if name != v.cls and name else ''}: {self.prim(v.value)}]"
            if not keys:
                return base
        elif isinstance(v, JSPromise):
            braces[0] = prefix("Promise") + "{"
            items = lambda: ["<pending>"] if v.state == "pending" else \
                [("<rejected> " if v.state == "rejected" else "") + self.sub(v.value, level)]
        elif isinstance(v, JSWeak):
            braces[0] = prefix(v.cls) + "{"
            if v.cls != "DataView":
                items = lambda: ["<items unknown>"] if v.cls != "WeakRef" else [self.sub(v.data(), level)]
        elif isinstance(v, JSPyIter):
            return f"Object [{v.get(SYM_TAG)}] {{}}"
        elif isinstance(v, JSGenerator):
            braces[0] = "Object [Generator] {"
        elif isinstance(v, JSAsyncGenerator):
            braces[0] = "Object [AsyncGenerator] {"
        elif isinstance(v, JSBuffer):
            braces[0] = "ArrayBuffer {"
            items = lambda: [f"[Uint8Contents]: <{' '.join(f'{b:02x}' for b in v.data[:50])}>",
                             f"byteLength: {len(v.data)}"]
        else:
            if v is GLOBAL:
                braces[0] = "Object [global] {"
            elif nullproto:
                braces[0] = "[Object: null prototype] " + (f"[{t}] " if t else "") + "{"
            elif name != "Object" or t:
                braces[0] = prefix("Object") + "{"
            if not keys:
                return braces[0] + "}"
        if level > self.max:
            label = "Array" if isinstance(v, JSArray) else "Object: null prototype" if nullproto else name or "Object"
            return f"[{label}{f' [{t}]' if t else ''}]"
        self.stack.append(v)
        self.deepest = level
        out = items() if items else []
        special = len(out)
        for k in keys:
            out.append(self.prop(v, k, level))
        self.stack.pop()
        ref = next((i for i, x in enumerate(self.circular) if x is v), None)
        if ref is not None:
            ref = f"<ref *{ref + 1}> "
            if base:
                base = ref + base
            else:
                braces[0] = ref + braces[0]
        return self.layout(out, base, braces, group and special, level, v)

    def sub(self, v, level, by=2):
        self.indent += by
        r = self.show(v, level + 1)
        self.indent -= by
        return r

    def array(self, arr, level):
        out = []
        i = 0
        while i < len(arr) and len(out) < 100:
            if arr[i] is HOLE:
                j = i
                while j < len(arr) and arr[j] is HOLE:
                    j += 1
                out.append(f"<{j - i} empty item{'s' if j - i > 1 else ''}>")
                i = j
                continue
            out.append(self.sub(arr[i], level))
            i += 1
        if i < len(arr):
            out.append(f"... {len(arr) - i} more item{'s' if len(arr) - i > 1 else ''}")
        return out

    def prop(self, o, k, level):
        p = o.get_own(k)
        name = self.key(k)
        if type(p) is Prop:
            if not p.e:
                name = f"[{k}]"
            if p.acc:
                return f"{name}: [{'Getter/Setter' if p.g and p.s else 'Getter' if p.g else 'Setter'}]"
            p = p.v
        return f"{name}: {self.sub(p, level)}"

    def function(self, f, name, t, nullproto):
        info = f.info if isinstance(f, JSFunction) else f.target.info
        n = f.get("name")
        n = n if type(n) is str else ""
        if info.kind in ("base", "derived"):
            s = f"[class {n or '(anonymous)'}"
            parent = f.get_proto()
            if info.kind == "derived" and parent is not None and parent is not FunctionProto:
                s += f" extends {tostr(parent.get('name'))}"
            return s + "]"
        kind = ("Async" if info.is_async else "") + ("Generator" if info.gen else "") + "Function"
        s = f"[{kind}{': ' + n if n else ' (anonymous)'}]"
        return s + (" [null prototype]" if nullproto else "") + (f" [{t}]" if t and t != kind else "")

    def error(self, e, keys):
        s = e.get("stack")
        s = s if type(s) is str and s else error_to_string(e)
        for k in ("name", "message", "stack"):
            if k in keys and (k == "stack" or tostr(e.get(k)) in s):
                keys.remove(k)
        if "\n    at" not in s:
            s = f"[{s}]"
        return s.replace("\n", "\n" + " " * self.indent) if self.indent else s

    def layout(self, out, base, braces, group, level, v):
        entries = len(out)
        if group and entries > 6:
            out = self.columns(out, v)
        lead = f"{base} " if base else ""
        if self.deepest - level < 3 and entries == len(out):
            start = len(out) + self.indent + len(braces[0]) + len(base) + 10
            if sum(map(len, out)) + len(out) + start <= 80 and "\n" not in "".join(out) and "\n" not in base:
                return f"{lead}{braces[0]} {', '.join(out)} {braces[1]}" if out else f"{lead}{braces[0]}{braces[1]}"
        pad = "\n" + " " * self.indent
        return f"{lead}{braces[0]}{pad}  {f',{pad}  '.join(out)}{pad}{braces[1]}"

    def columns(self, out, v):
        """Arrange long arrays in aligned columns."""
        n = len(out)
        more = out[-1].startswith("... ") and out[-1].endswith(("more item", "more items"))
        n -= more
        widths = [len(s) + 2 for s in out[:n]]
        widest = max(widths)
        if widest * 3 + self.indent >= 80 or not (sum(widths) / widest > 5 or widest <= 8):
            return out
        bias = max(widest - 3 - math.sqrt(widest - sum(widths) / len(out)), 1)
        cols = int(min(math.floor(math.sqrt(2.5 * bias * n) / bias + 0.5), (80 - self.indent) // widest, 12, 15))
        if cols <= 1:
            return out
        col_w = [max(widths[i::cols]) for i in range(cols)]
        vals = v.arr if isinstance(v, JSArray) else None
        right = vals is None or all(type(x) in (float, int) for x in vals)
        rows = []
        for i in range(0, n, cols):
            row = out[i:min(i + cols, n)]
            cells = []
            for j, s in enumerate(row):
                last = j == len(row) - 1
                if right:
                    cells.append((s + ("" if last else ", ")).rjust(col_w[j] - (2 if last else 0)))
                else:
                    cells.append(s if last else (s + ", ").ljust(col_w[j]))
            rows.append("".join(cells))
        return rows + ([out[-1]] if more else [])


def inspect(v, depth=2):
    return Inspector(depth).show(v)


def format_log(args):
    if not args:
        return ""
    args = list(args)
    out = []
    if type(args[0]) is str and len(args) > 1 and "%" in args[0]:
        rest = args[1:]

        def one(m):
            c = m.group()[1]
            if c == "%":
                return "%"
            if not rest:
                return m.group()
            v = rest.pop(0)
            if c == "s":
                return v if type(v) is str else inspect(v, 0) if isobj(v) and not isinstance(v, JSError) \
                    else Inspector().prim(v) if not isobj(v) else tostr(v)
            if c in "di":
                n = nan if isobj(v) or type(v) is Symbol else to_num(v)
                return Inspector().prim(float(int(n)) if c == "i" and n - n == 0 else n)
            if c == "f":
                return Inspector().prim(parse_float(None, v))
            if c == "j":
                return tostr(json_stringify(None, v))
            return "" if c == "c" else inspect(v, 4 if c == "o" else 2)
        out.append(re.sub(r"%[sdifjoOc%]", one, args[0]))
        args = rest
    out += [v if type(v) is str else inspect(v) for v in args]
    return " ".join(out)


ConsoleO = JSObject(ObjectProto)
GLOBAL.put_own("console", hidden(ConsoleO))
_console = {"indent": "", "counts": {}, "times": {}}


def emit(text):
    R.print(_console["indent"] + text.replace("\n", "\n" + _console["indent"]))


for _n in ("log", "info", "debug", "warn", "error", "trace"):
    ConsoleO.props[_n] = native(_n, lambda this=None, *a: emit(format_log(a)))


def cmethod_(name):
    return lambda f: ConsoleO.props.__setitem__(name, native(name, f))


@cmethod_("group")
def _(this=None, *a):
    if a:
        emit(format_log(a))
    _console["indent"] += "  "


@cmethod_("groupEnd")
def _(this=None, *_):
    _console["indent"] = _console["indent"][:-2]


@cmethod_("assert")
def _(this=None, ok=None, *a):
    if not truthy(ok):
        emit("Assertion failed" + (": " + format_log(a) if a else ""))


@cmethod_("count")
def _(this=None, k="default", *_):
    n = _console["counts"][k] = _console["counts"].get(k, 0) + 1
    emit(f"{tostr(k)}: {n}")


@cmethod_("time")
def _(this=None, k="default", *_):
    _console["times"][k] = time.perf_counter()


@cmethod_("timeEnd")
def _(this=None, k="default", *_):
    if k in _console["times"]:
        emit(f"{tostr(k)}: {(time.perf_counter() - _console['times'].pop(k)) * 1000:.3f}ms")


cmethod_("dir")(lambda this=None, v=None, *_: emit(inspect(v)))
PerfO = JSObject(ObjectProto)
GLOBAL.put_own("performance", hidden(PerfO))
_start = time.perf_counter()
method(PerfO, "now", 0, lambda this, *_: (time.perf_counter() - _start) * 1000)
