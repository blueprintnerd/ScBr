# jsengine

A JavaScript engine in pure Python (standard library only) for Scutoid Browser. It follows the
stages of V8, but it is a new implementation, not a translation of V8's C++.

| Stage in V8 | Here |
| --- | --- |
| Scanner, Parser | `parser.py`: source to AST |
| Scope analysis | `scopes.py`: resolves variables, finds captured loop variables and always-numeric ones |
| Ignition, TurboFan | `codegen.py`: AST to Python source, which CPython compiles |
| Objects, runtime | `runtime.py`: values, properties, operators, generators, promises |
| Builtins | `builtins.py`, `regexp.py` (JS regex to `re`), `numconv.py` |
| Isolate / Context | `engine.py`: the `Engine` class; each one has its own globals and prototypes |

Hidden classes, inline caches, the garbage collector and machine code have no counterpart: Python's
dicts, specializing interpreter and memory management do those jobs.

## Use

```python
from processor.cjs.jsengine import Engine, JSError

page = Engine(print=print)                  # receives console output
page.set("add", lambda a, b: a + b)         # expose Python to scripts
page.eval("var x = add(1, 2)", "page.js")   # 3 ends up in x
page.get("x")
page.run(timeout=5)                         # timers; stops after 5 seconds
```

Uncaught exceptions raise `JSError` with a JavaScript stack trace. From the repo root:

    python -m processor.cjs.jsengine file.js     # like `node file.js`; no file starts a prompt
    python -m processor.tests.testjs             # tests

## Not supported

- ES modules (`import`/`export`, `import()`), top-level `await`, `with`
- Direct `eval` seeing local variables (it runs in the global scope)
- `arguments` staying linked to parameters in sloppy mode
- Regex lookbehind of variable width; `Symbol.replace` and friends on custom objects
- `Intl`, `Atomics`, `SharedArrayBuffer`, WebAssembly, and the DOM

## Limits to know about

- Speed: far slower than V8, so heavy scripts will be slow.
- `eval()` cannot be interrupted: `while (true) {}` hangs the caller. `run(timeout)` is only checked
  between timers. Run untrusted pages in a separate process that you can kill.
- Scripts reach Python only through what you pass to `set()`, but this is not a hardened sandbox.
