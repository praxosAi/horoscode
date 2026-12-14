"""Collection endpoint for the numbers a Horoscode run sends (unless the person says no) or its page sends.

A plain WSGI app with no dependencies beyond the praxos-audit package itself, so it can sit behind any
Python web server (gunicorn, uwsgi, a serverless WSGI adapter).

    POST /submit   body: the JSON block shown on the page, or {"numbers": block, "device": 32 hex, "code": 8 chars}
                   -> 204; 400 bad shape, 409 code belongs to another device, 413 too large, 429 daily cap reached
    GET  /compare/<code>                                        -> 200 that code's latest type, letters, prompts, days and
                   the counts in COMPARED; never which agents. 404 if the code is unknown
    GET  /health                                                -> 200 "ok"
    GET  /stats                                                 -> 200 JSON totals: a count, then medians and deciles once there are enough people

What is stored: one line per accepted submission, holding the day it arrived, the validated numbers, and for
newer clients the person's share code and a SHA-256 hash of their computer's random device value. Nothing else:
no IP address, no user agent, no cookies. The device value is random, made on the person's computer, and is
not derived from the machine or any account; the server never sees it unhashed in storage. Anything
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

import hashlib  # noqa: E402
import re  # noqa: E402

from praxos_audit.telemetry import CODE_RE, DEVICE_RE, MAX_BYTES, clean_code, compute_stats, validate_numbers  # noqa: E402

_LOCK = threading.Lock()
CORS = [
    ("Access-Control-Allow-Origin", "*"),  # the page is a local file, so its origin is "null"
    ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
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


# the counts a comparison between two people shows: the same anonymous numbers the person chose to share
COMPARED = ("HV.parallel", "HV.live", "BS.multi_ask", "BS.files", "AC.leash", "AC.cuts", "FD.gap", "FD.skim")
_CACHE = {"key": None, "rows": [], "codes": {}, "stats": b""}


def _load():
    """Rows, the latest row per code, and the totals, re-read only when the store changes."""
    try:
        st = os.stat(_store_path())
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    if key != _CACHE["key"]:
        rows = []
        if key:
            with open(_store_path(), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                        rows.append({"day": r["day"], "device": r.get("device"), "code": r.get("code"), "payload": validate_numbers(r["payload"])})
                    except (ValueError, KeyError, TypeError):
                        pass
        codes, latest = {}, {}
        for r in rows:
            if r["code"]:
                codes[r["code"]] = r
            latest[r["device"] or id(r)] = r  # one per computer; older rows without a device each count once
        _CACHE.update(key=key, rows=rows, codes=codes, stats=json.dumps(compute_stats([r["payload"] for r in latest.values()]), separators=(",", ":")).encode("utf-8"))
    return _CACHE


def app(environ, start_response):
    method, path = environ.get("REQUEST_METHOD", "GET"), environ.get("PATH_INFO", "/")

    def reply(status, body=b"", extra=(), ctype="text/plain; charset=utf-8"):
        start_response(status, CORS + [("Content-Type", ctype), ("Content-Length", str(len(body)))] + list(extra))
        return [body]

    if method == "OPTIONS":
        return reply("204 No Content")
    if method == "GET" and path.rstrip("/") in ("/health", ""):
        return reply("200 OK", b"ok")
    if method == "GET" and path.rstrip("/") == "/stats":
        with _LOCK:
            body = _load()["stats"]
        return reply("200 OK", body, extra=[("Cache-Control", "max-age=300")], ctype="application/json")
    if method == "GET" and path.startswith("/compare/"):
        code = clean_code(path[len("/compare/"):])
        with _LOCK:
            row = _load()["codes"].get(code) if code else None
        if not row:
            return reply("404 Not Found", b"no such code")
        p = row["payload"]
        out = {"sign": p["sign"], "letters": p["letters"], "prompts": p["prompts"], "active_days": p["active_days"], "day": row["day"],
               "facets": {k: v for k, v in p["facets"].items() if k in COMPARED}}
        body = json.dumps(out, separators=(",", ":")).encode("utf-8")
        return reply("200 OK", body, extra=[("Cache-Control", "max-age=60")], ctype="application/json")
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
        body = json.loads(environ["wsgi.input"].read(length).decode("utf-8"))
        device = code = None
        if isinstance(body, dict) and "numbers" in body:
            device, code = body.get("device"), body.get("code")
            if not (isinstance(device, str) and re.match(DEVICE_RE, device) and isinstance(code, str) and re.match(CODE_RE, code)) or set(body) != {"numbers", "device", "code"}:
                raise ValueError("identity")
            body, device = body["numbers"], hashlib.sha256(device.encode("ascii")).hexdigest()
        payload = validate_numbers(body)
    except (ValueError, UnicodeDecodeError, RecursionError, TypeError):
        return reply("400 Bad Request", b"shape")
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    row = {"day": day, "payload": payload}
    if code:
        row = {"day": day, "device": device, "code": code, "payload": payload}
    line = json.dumps(row, separators=(",", ":"))
    with _LOCK:
        if code:
            owner = _load()["codes"].get(code)
            if owner and owner["device"] != device:
                return reply("409 Conflict", b"code taken")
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
