# Run from the repo root: python -m processor.tests.testjs
# Each js/*.js script must print exactly what V8 printed (js/*.out, made with `node file.js > file.out`)
import pathlib
import sys

from ..cjs.jsengine import Engine, JSError

HERE = pathlib.Path(__file__).parent / "js"


def run_script(path):
    out = []
    engine = Engine(print=out.append)
    engine.eval(path.read_text(encoding="utf-8"), path.name)
    engine.run(timeout=30)
    return "\n".join(out).split("\n")


def test_script(path):
    want = path.with_suffix(".out").read_text(encoding="utf-8").rstrip("\n").split("\n")
    got = run_script(path)
    for i, (a, b) in enumerate(zip(want, got)):
        assert a == b, f"line {i + 1}\n  want: {a[:300]}\n  got:  {b[:300]}"
    assert len(want) == len(got), f"want {len(want)} lines, got {len(got)}"


def raises(f, text):
    try:
        f()
    except JSError as e:
        assert text in str(e), str(e)
        return e
    raise AssertionError("no JSError raised")


def test_embedding():
    e = Engine(print=lambda s: None)
    assert e.eval("[1, 2.5, 'a', null, {k: [true]}]") == [1, 2.5, "a", None, {"k": [True]}]
    assert e.eval("'😀'.length") == 2 and e.eval("'😀'") == "😀"
    e.set("add", lambda a, b: a + b)
    e.set("page", {"title": "Scutoid", "tags": ["a", "b"]})
    assert e.eval("add(page.tags.length, 40)") == 42
    e.eval("function greet(n) { return 'hi ' + n + this.x } var counter = 0")
    assert e.call("greet", "bob", this=e.to_js({"x": "!"})) == "hi bob!"
    assert e.eval("counter++; counter") == 1 and e.get("counter") == 1
    assert e.call(e.eval_js("x => x * 2"), 21) == 42


def test_scripts_share_globals():
    e = Engine(print=lambda s: None)
    e.eval("let a = 1; const b = 2; var c = 3; function late() { return defined }")
    assert e.eval("a += b + c; a") == 6
    raises(lambda: e.eval("let a = 5"), "already been declared")
    raises(lambda: e.eval("b = 5"), "Assignment to constant variable")
    e.eval("let defined = 'ok'")
    assert e.eval("late() + typeof globalThis.a + globalThis.c") == "okundefined3"


def test_isolation():
    a, b = Engine(), Engine()
    a.eval("Array.prototype.last = function () { return this[this.length - 1] }; var x = 1")
    assert a.eval("[1, 2].last()") == 2
    assert b.eval("typeof [].last + typeof x") == "undefinedundefined"


def test_errors():
    e = Engine(print=lambda s: None)
    err = raises(lambda: e.eval("\nfunction f() {\n  null.x;\n}\nf();", "page.js"), "reading 'x'")
    assert "at f (page.js:3:" in str(err) and "at page.js:5:" in str(err), str(err)
    raises(lambda: e.eval("let = = 1", "bad.js"), "bad.js:1")
    raises(lambda: e.eval("Promise.reject(new Error('lost'))"), "lost")

    def fail():
        raise ValueError("from python")
    e.set("fail", fail)
    assert e.eval("try { fail() } catch (e) { e.message }") == "ValueError: from python"


def test_stack_overflow():
    e = Engine(print=lambda s: None)
    for src in ("(function f() { f() })()", "(function f() { [1].map(f) })()", "var o = {get x() { return this.x }}; o.x",
                "(function f() { [2, 1].sort(f) })()", "var p = {toString() { return '' + this }}; '' + p",
                "(function f() { 'a'.replace(/a/, f) })()", "var a = []; for (var i = 0; i < 1e5; i++) a = [a]; a + ''",
                "JSON.parse('['.repeat(1e5))", "eval('('.repeat(1e4) + ')'.repeat(1e4))"):
        r = e.eval(f"try {{ {src}; 'none' }} catch (e) {{ e.name }}")
        assert r in ("RangeError", "SyntaxError"), (src, r)
    assert e.eval("1 + 1") == 2


def main():
    tests = [(p.stem + ".js", lambda p=p: test_script(p)) for p in sorted(HERE.glob("*.js"))]
    tests += [(n[5:].replace("_", " "), f) for n, f in list(globals().items())
              if n.startswith("test_") and f is not test_script]
    passed = 0
    for name, f in tests:
        try:
            f()
        except Exception as e:
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
        else:
            print(f"ok    {name}")
            passed += 1
    print(f"{passed}/{len(tests)} passed")
    return passed == len(tests)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(not main())
