# Run from the repo root: 
import contextlib
import gzip
import io
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from net.pull import pull_webpage

HTML = "text/html; charset=utf-8"
BIG_ROWS = 5000


PAGES = {
    "/basic": (200, HTML, "<html><body><h1>Scutoid</h1><p>ScBr</p></body></html>"),
    "/attrs": (200, HTML, '<a href="/next" class="nav" id="go">Next</a>'),
    "/media": (200, HTML, '<p>keep</p><img src="a.png"><video src="a.mp4"></video><audio src="a.mp3"></audio>'),
    "/code": (200, HTML, "<style>p{color:red}</style><p>keep</p><script>alert('gone')</script>"),
    "/embeds": (200, HTML, '<p>keep</p><iframe src="/x"></iframe><embed src="x"><canvas></canvas>'),
    "/nested": (200, HTML, "<p>keep</p><svg><style>a{}</style><svg><script>gone</script></svg></svg>"),
    "/broken": (200, HTML, "<div><p>one<p>two<b>three</div>"),
    "/empty": (200, HTML, ""),
    "/utf8": (200, HTML, "<p>héllo 日本語</p>"),
    "/metacharset": (200, "text/html", '<meta charset="utf-8"><p>héllo 日本語</p>'),
    "/big": (200, HTML, "<table>" + "<tr><td>cell</td><td><img src='x'></td></tr>" * BIG_ROWS + "</table>"),
    "/403": (403, HTML, "<p>forbidden</p>"),
    "/404": (404, HTML, "<p>not found</p>"),
    "/500": (500, HTML, "<p>server error</p>"),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redirect":
            return self.reply(302, HTML, b"", {"Location": "/basic"})
        if self.path == "/loop":
            return self.reply(302, HTML, b"", {"Location": "/loop"})
        if self.path == "/agent":
            return self.reply(200, HTML, self.headers.get("User-Agent", "").encode())
        if self.path == "/gzip":
            body = gzip.compress(b"<p>unzipped</p>")
            return self.reply(200, HTML, body, {"Content-Encoding": "gzip"})
        if self.path == "/slow":
            # Longer than the 5s timeout in pull_webpage
            self.server.stopping.wait(8)
            self.close_connection = True
            return
        status, ctype, body = PAGES[self.path]
        self.reply(status, ctype, body.encode("utf-8"))

    def reply(self, status, ctype, body, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def has(*wanted, without=()):
    """Check that the page has every string in wanted and none in without."""
    def check(page):
        return (
            isinstance(page, str)
            and all(text in page for text in wanted)
            and not any(text in page for text in without)
        )
    return check


def failed(page):
    return page is None


def build_tests(base, dead_url):
    # (name, url, check)
    return [
        ("live: google.com", "https://google.com", has("<html", without=["<script", "<img"])),
        ("live: example.com", "https://example.com", has("Example Domain")),
        ("live: unknown domain", "https://scbr-test.invalid", failed),
        ("basic page", base + "/basic", has("<h1>Scutoid</h1>", "<p>ScBr</p>")),
        ("attributes kept", base + "/attrs", has('href="/next"', 'class="nav"', 'id="go"')),
        ("img/video/audio removed", base + "/media", has("keep", without=["<img", "<video", "<audio"])),
        ("script/style removed", base + "/code", has("keep", without=["<script", "<style", "alert", "color"])),
        ("iframe/embed/canvas removed", base + "/embeds", has("keep", without=["<iframe", "<embed", "<canvas"])),
        ("nested removed tags", base + "/nested", has("keep", without=["svg", "style", "gone"])),
        ("broken html", base + "/broken", has("one", "two", "three", "</div>")),
        ("empty page", base + "/empty", lambda page: page == ""),
        ("utf-8 from header", base + "/utf8", has("héllo 日本語")),
        ("utf-8 from meta tag only", base + "/metacharset", has("héllo 日本語")),
        ("gzip response", base + "/gzip", has("<p>unzipped</p>")),
        ("user agent sent", base + "/agent", has("ScutoidBrowser/0.1 (")),
        ("follows redirect", base + "/redirect", has("Scutoid")),
        ("redirect loop", base + "/loop", failed),
        ("large page", base + "/big",
         lambda page: has(without=["<img"])(page) and page.count("<tr>") == BIG_ROWS),
        ("403 error", base + "/403", failed),
        ("404 error", base + "/404", failed),
        ("500 error", base + "/500", failed),
        ("connection refused", dead_url, failed),
        ("timeout", base + "/slow", failed),
        ("url without http://", "google.com", failed),
        ("empty url", "", failed),
    ]


def run_test(url, check):
    """Return (passed, seconds, detail)."""
    log = io.StringIO()
    start = time.perf_counter()
    try:
        # pull_webpage prints its errors, only show them if the test fails
        with contextlib.redirect_stdout(log):
            page = pull_webpage(url)
    except Exception as e:
        return False, time.perf_counter() - start, f"raised {type(e).__name__}: {e}"
    seconds = time.perf_counter() - start
    if check(page):
        return True, seconds, ""
    return False, seconds, log.getvalue().strip() or f"unexpected result: {ascii(page)[:200]}"


def benchmark_pull():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.stopping = threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()

    # Bound but not listening, so connections to it are refused
    dead = socket.socket()
    dead.bind(("127.0.0.1", 0))

    try:
        tests = build_tests(
            f"http://127.0.0.1:{server.server_port}",
            f"http://127.0.0.1:{dead.getsockname()[1]}",
        )
        print(f"Pull benchmark -- {len(tests)} Tests")
        passed = 0
        total = 0
        for i, (name, url, check) in enumerate(tests, 1):
            ok, seconds, detail = run_test(url, check)
            passed += ok
            total += seconds
            print(f"Test {i:2} of {len(tests)}  {'PASS' if ok else 'FAIL'}  {seconds * 1000:8.1f} ms  {name}")
            if detail:
                print(f"    {detail}")
        print(f"{passed}/{len(tests)} passed in {total:.2f}s")
        return passed == len(tests)
    finally:
        server.stopping.set()
        server.shutdown()
        server.server_close()
        dead.close()


if __name__ == "__main__":
    sys.exit(0 if benchmark_pull() else 1)
