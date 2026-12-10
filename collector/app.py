"""Collection endpoint for the numbers a Horoscode run sends (unless the person says no) or its page sends.

A plain WSGI app with no dependencies beyond the praxos-audit package itself, so it can sit behind any
Python web server (gunicorn, uwsgi, a serverless WSGI adapter).

    POST /submit   body: the JSON block shown on the page       -> 204; 400 bad shape, 413 too large, 429 daily cap reached
    GET  /health                                                -> 200 "ok"

What is stored: one line per accepted submission, holding the day it arrived and the validated
numbers. Nothing else. No IP address, no user agent, no cookies, no identifier of any kind. Anything
that is not exactly the allowed shape is rejected by `validate_numbers`, the same check the page uses.

    PRAXOS_AUDIT_STORE       file to append to (default ./submissions.jsonl)
    PRAXOS_AUDIT_DAILY_CAP   most submissions accepted per UTC day (default 5000), so a flood cannot fill the store

Per-client rate limiting and TLS belong to whatever sits in front of this. That front door will see
client addresses, as any web server does; this app never reads or stores them.

Local run:  python3 -m collector.app 8787
"""

from datetime import datetime, timezone
import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from praxos_audit.telemetry import MAX_BYTES, validate_numbers  # noqa: E402

_LOCK = threading.Lock()
CORS = [
    ("Access-Control-Allow-Origin", "*"),  # the page is a local file, so its origin is "null"
    ("Access-Control-Allow-Methods", "POST, OPTIONS"),
    ("Access-Control-Allow-Headers", "Content-Type"),
    ("Access-Control-Max-Age", "86400"),
]


def _store_path():
    return os.environ.get("PRAXOS_AUDIT_STORE") or "submissions.jsonl"


_TODAY = {"day": None, "n": 0}


def _count_today(day):
    """Rows stored today. Read from the file once per day (or restart), then kept in memory."""
    if _TODAY["day"] != day:
        try:
            with open(_store_path(), encoding="utf-8") as fh:
                n = sum(1 for line in fh if line.startswith('{"day":"' + day))
        except OSError:
            n = 0
        _TODAY.update(day=day, n=n)
    return _TODAY["n"]


def app(environ, start_response):
    method, path = environ.get("REQUEST_METHOD", "GET"), environ.get("PATH_INFO", "/")

    def reply(status, body=b"", extra=()):
        start_response(status, CORS + [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body)))] + list(extra))
        return [body]

    if method == "OPTIONS":
        return reply("204 No Content")
    if method == "GET" and path.rstrip("/") in ("/health", ""):
        return reply("200 OK", b"ok")
    if method != "POST" or path.rstrip("/") != "/submit":
        return reply("404 Not Found", b"not found")
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if length <= 0:
        return reply("400 Bad Request", b"empty")
    if length > MAX_BYTES:
        return reply("413 Payload Too Large", b"size")
    try:
        payload = validate_numbers(json.loads(environ["wsgi.input"].read(length).decode("utf-8")))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return reply("400 Bad Request", b"shape")
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    line = json.dumps({"day": day, "payload": payload}, separators=(",", ":"))
    with _LOCK:
        if _count_today(day) >= int(os.environ.get("PRAXOS_AUDIT_DAILY_CAP") or 5000):
            return reply("429 Too Many Requests", b"cap")
        with open(_store_path(), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        _TODAY["n"] += 1
    return reply("204 No Content")


if __name__ == "__main__":
    from wsgiref.simple_server import make_server

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
    print(f"collecting on http://127.0.0.1:{port}/submit -> {_store_path()}")
    make_server("127.0.0.1", port, app).serve_forever()
