"""Public API: an Engine is an isolated JavaScript world (like a V8 context)."""
import importlib.util
import pathlib
import sys
import threading
import time
import warnings

from .codegen import Compiler
from .parser import JSSyntaxError, from16, parse, to16

HERE = pathlib.Path(__file__).parent
_serial = 0


class JSError(Exception):
    """An uncaught JavaScript exception. `value` is the thrown JS value."""
    def __init__(self, message, value=None):
        super().__init__(message)
        self.value = value


def _load(name, preset=None):
    """Load a private copy of a module so engines do not share prototypes."""
    spec = importlib.util.spec_from_file_location(f"{__package__}.{name}", HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    if preset:
        mod.__dict__.update({k: v for k, v in preset.items() if not k.startswith("__")})
    spec.loader.exec_module(mod)
    return mod


class Engine:
    def __init__(self, print=print):
        """print receives each line of console output."""
        self.rt = _load("runtime")
        self.rt.R.print = lambda s: print(from16(s))
        self.lib = _load("builtins", self.rt.__dict__)
        self.rt.R.compile = self._compile
        self.ns = dict(self.lib.__dict__)
        self.rt.R.ns = self.ns
        self.depth = 0

    def _compile(self, src, name):
        global _serial
        _serial += 1
        R = self.rt.R
        file = f"<js {_serial}>"
        try:
            c = Compiler(parse(src), src, R.names, R.lexicals, _serial)
            text, positions = c.compile()
        except JSSyntaxError as e:
            line, col = self.rt.line_col(src, e.pos)
            err = self.rt.mkerror("SyntaxError", e.msg)
            err.frames = f"\n    at {name}:{line}:{col}"
            raise self.rt.JSThrow(err) from None
        R.positions[file] = (name, positions, src, text.split("\n"))
        for k, v in c.consts.items():
            if isinstance(v, tuple) and v[0] == "priv":
                v = self.rt.PrivName(*v[1:])
            self.ns[k] = v
        for fn, js in c.fnames.items():
            R.fnames[file, fn] = js
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            try:
                code = compile(text, file, "exec")
            except (RecursionError, MemoryError, SyntaxError):
                raise self.rt.syntax_error("Source is nested too deeply") from None
        exec(code, self.ns)
        return self.ns.pop("main")

    def _guard(self, f):
        """Run f with a deep recursion limit, turning JS exceptions into JSError."""
        old = sys.getrecursionlimit()
        if not self.depth:
            sys.setrecursionlimit(max(old, 9000))
        self.depth += 1
        try:
            return f()
        except Exception as e:
            v = self.rt.caught(e)
            raise JSError(from16(self.rt.describe_error(v)), v) from None
        finally:
            self.depth -= 1
            if not self.depth:
                sys.setrecursionlimit(old)

    def eval_js(self, src, name="script.js"):
        """Run a script and return its completion value as a raw JS value."""
        src = to16(src)
        return self._guard(lambda: self._compile(src, name)(self.rt.GLOBAL))

    def eval(self, src, name="script.js"):
        """Run a script, then pending promise jobs. Returns a Python value."""
        r = self.eval_js(src, name)
        self.run_microtasks()
        return self.to_python(r)

    def run_microtasks(self):
        def drain():
            q = self.rt.R.microtasks
            i = 0
            while i < len(q):
                f, v = q[i]
                i += 1
                if i > 1000:
                    del q[:i]
                    i = 0
                f(v)
            q.clear()
            bad = [p for p in self.rt.R.rejected if not p.handled]
            self.rt.R.rejected.clear()
            if bad:
                raise self.rt.JSThrow(bad[0].value)
        self._guard(drain)

    def run(self, timeout=None):
        """Event loop: run timers until none are left or timeout seconds have passed."""
        R = self.rt.R
        end = None if timeout is None else time.monotonic() + timeout
        self.run_microtasks()
        R.now = time.monotonic()
        while R.timers:
            t = min(R.timers.values(), key=lambda t: (t.due, t.id))
            now = time.monotonic()
            if end is not None and max(t.due, now) > end:
                return False
            if t.due > now:
                time.sleep(t.due - now)
            # Timers started by this callback count from the same instant, as in libuv
            R.now = time.monotonic()
            if t.every is None:
                R.timers.pop(t.id, None)
            else:
                t.due = R.now + t.every
            self._guard(lambda: t.fn.fn(None, *t.args))
            self.run_microtasks()
        return True

    # --- embedding -------------------------------------------------------------
    def set(self, name, value):
        """Define a global. Python callables become JS functions."""
        self.rt.GLOBAL.put_own(name, self.to_js(value))

    def get(self, name):
        return self.to_python(self.rt.GLOBAL.get(name))

    def call(self, fn, *args, this=None):
        """Call a JS function value (or a global function by name) from Python."""
        if isinstance(fn, str):
            fn = self.eval_js(fn)
        r = self._guard(lambda: fn.fn(this, *map(self.to_js, args)))
        self.run_microtasks()
        return self.to_python(r)

    def to_js(self, v):
        """bool/int/float/str/None/list/dict/callable -> JS value. None becomes null."""
        rt = self.rt
        if v is None:
            return rt.null
        if isinstance(v, (bool, rt.JSObject, rt.Symbol)) or v is rt.null:
            return v
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            return to16(v)
        if isinstance(v, (list, tuple)):
            return rt.mka([self.to_js(x) for x in v])
        if isinstance(v, dict):
            return rt.mko({to16(str(k)): self.to_js(x) for k, x in v.items()})
        if callable(v):
            def fn(this=None, *args):
                try:
                    r = v(*map(self.to_python, args))
                except (rt.JSThrow, JSError) as e:
                    raise rt.JSThrow(e.value) from None
                except Exception as e:
                    raise rt.JSThrow(rt.mkerror("Error", f"{type(e).__name__}: {e}")) from e
                return None if r is None else self.to_js(r)
            return rt.native(getattr(v, "__name__", ""), fn)
        raise TypeError(f"cannot convert {type(v).__name__} to JavaScript")

    def to_python(self, v, _seen=None):
        """Arrays -> list, plain objects -> dict, null/undefined -> None. Others are returned as they are."""
        rt = self.rt
        if v is None or v is rt.null:
            return None
        t = type(v)
        if t is str:
            return from16(v)
        if t is float:
            return int(v) if v == v and abs(v) < 2 ** 53 and v == int(v) else v
        if t is rt.JSArray or (t is rt.JSObject and v.proto in (rt.ObjectProto, None)):
            seen = _seen if _seen is not None else {}
            if id(v) in seen:
                return seen[id(v)]
            if t is rt.JSArray:
                out = seen[id(v)] = []
                out.extend(None if x is rt.HOLE else self.to_python(x, seen) for x in v.arr)
            else:
                out = seen[id(v)] = {}
                for k in v.keys():
                    if type(k) is str:
                        out[from16(k)] = self.to_python(v.get(k), seen)
            return out
        return v


def run_file(path):
    """Run a script like `node file.js`. Returns the exit code."""
    engine = Engine()
    try:
        engine.eval(pathlib.Path(path).read_text(encoding="utf-8"), str(path))
        engine.run()
    except JSError as e:
        print("Uncaught " + str(e), file=sys.stderr)
        return 1
    return 0


def with_big_stack(f, *args):
    """Run f on a thread with a large C stack, for deeply recursive scripts."""
    out = []
    old = threading.stack_size(200 * 1024 * 1024)
    try:
        t = threading.Thread(target=lambda: out.append(f(*args)))
        t.start()
    finally:
        threading.stack_size(old)
    t.join()
    return out[0] if out else 1
