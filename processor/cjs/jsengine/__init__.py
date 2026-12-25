"""JavaScript engine in pure Python, structured after V8's pipeline. See readme.md."""
from .engine import Engine, JSError

__all__ = ["Engine", "JSError"]
