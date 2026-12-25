"""python -m processor.cjs.jsengine [file.js]   (no file: interactive prompt)"""
import sys

from .engine import Engine, JSError, run_file, with_big_stack


def repl():
    e = Engine()
    while True:
        try:
            src = input("> ")
        except EOFError:
            return 0
        except KeyboardInterrupt:
            print()
            continue
        try:
            v = e.eval_js(src, "repl")
            e.run()
            print(e.lib.inspect(v))
        except JSError as err:
            print("Uncaught " + str(err))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(with_big_stack(run_file, sys.argv[1]) if len(sys.argv) > 1 else repl())
