"""Number <-> string conversions with JavaScript's formatting rules."""
import math
import re


def num_to_str(x):
    if x != x:
        return "NaN"
    if x == math.inf:
        return "Infinity"
    if x == -math.inf:
        return "-Infinity"
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    if x < 0:
        return "-" + num_to_str(-x)
    digits, n = decompose(x)
    k = len(digits)
    if k <= n <= 21:
        return digits + "0" * (n - k)
    if 0 < n <= 21:
        return digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return "0." + "0" * -n + digits
    e = n - 1
    return digits[0] + ("." + digits[1:] if k > 1 else "") + ("e+" if e >= 0 else "e-") + str(abs(e))


def decompose(x):
    """Shortest digits and exponent n such that x = 0.digits * 10**n."""
    mant, _, exp = repr(x).partition("e")
    exp = int(exp or 0)
    whole, _, frac = mant.partition(".")
    if frac == "0":
        frac = ""
    digits = whole + frac
    n = len(whole) + exp
    stripped = digits.lstrip("0")
    n -= len(digits) - len(stripped)
    return stripped.rstrip("0") or "0", n


NUM_RE = re.compile(r"[+-]?(?:Infinity|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)")
JS_SPACE = " \t\n\r\v\f\u00a0\ufeff\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a" \
           "\u2028\u2029\u202f\u205f\u3000"


def str_to_num(s):
    s = s.strip(JS_SPACE)
    if not s:
        return 0.0
    if NUM_RE.fullmatch(s):
        return float(s)
    if s[:2].lower() in ("0x", "0o", "0b") and "_" not in s:
        try:
            return float(int(s, 0))
        except ValueError:
            return math.nan
    return math.nan


def radix_str(x, radix):
    if x != x or math.isinf(x):
        return num_to_str(x)
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    sign = "-" if x < 0 else ""
    x = abs(x)
    whole = int(x)
    frac = x - whole
    out = int_radix(whole, radix)
    if frac:
        out += "."
        delta = max(0.5 * (math.nextafter(x, math.inf) - x), 5e-324)
        while True:
            frac *= radix
            delta *= radix
            d = int(frac)
            frac -= d
            if frac > 0.5 or (frac == 0.5 and d & 1):
                if frac + delta > 1:
                    d += 1
                    # Propagate the carry
                    while d == radix:
                        out = out[:-1]
                        if out.endswith("."):
                            return sign + int_radix(whole + 1, radix)
                        d = chars.index(out[-1]) + 1
                        out = out[:-1]
                    out += chars[d]
                    break
            out += chars[d]
            if frac < delta:
                break
    return sign + out


def int_radix(n, radix):
    if radix == 10:
        return str(n)
    if n < 0:
        return "-" + int_radix(-n, radix)
    chars = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = []
    while True:
        n, d = divmod(n, radix)
        out.append(chars[d])
        if not n:
            return "".join(reversed(out))
