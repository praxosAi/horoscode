"""The numbers that go to Praxos unless the person says no, and what a cohort of them is turned into.

`build_numbers` makes the payload, which is also the block the page shows. `send_numbers` posts it to the
collection server: the command line calls it at the end of a run that has --send, or when the person at the
terminal did not opt out in the first question, at most once a day per computer. The page's Send button posts
the same block for anyone whose run did not. `validate_numbers` is the single definition of what is allowed,
used by the builder, by `send_numbers`, by the collection server and by the cohort builder: numbers and a few
fixed words, nothing typed by anyone, no paths, no dates. The server adds the day each one arrives.
"""

import json
import os
import statistics
from datetime import date

from . import __version__
from .adapters import TOOLS

SCHEMA_VERSION = 2
AXES = ("HV", "BS", "AC", "FD")
DEPTHS = ("pass0_only", "partial", "sampled", "full")
COHORT_PATH = os.path.join(os.path.dirname(__file__), "cohort.json")
MIN_COHORT = 8  # below this many people the hand-set midpoints stay in force
MIN_PERCENTILES = 20  # below this many, no percentiles or type shares are shown
MAX_BYTES = 16_000


def _facet_keys():
    from .facets import FACET_SCALES

    return set(FACET_SCALES)


def build_numbers(report):
    """The shareable payload for one audit. Numbers and fixed words only."""
    arch = report.get("archetype") or {}
    code = (arch.get("builder_code") or {}).get("code") or ""
    probs = (arch.get("builder_code") or {}).get("probs") or {}
    sess = report.get("session") or {}
    allowed = _facet_keys()
    payload = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": __version__,
        "sign": code,
        "letters": {"HV": probs.get("H"), "BS": probs.get("B"), "AC": probs.get("A"), "FD": probs.get("F")},
        "facets": {k: v for k, v in (report.get("facet_raw") or {}).items() if k in allowed},
        "prompts": int(sess.get("human_turns") or 0),
        "active_days": int(sess.get("active_days") or 0),
        "sessions": {t: int(n) for t, n in (sess.get("sources") or {}).items() if t in TOOLS},
        "depth": sess.get("audit_depth") if sess.get("audit_depth") in DEPTHS else "pass0_only",
    }
    validate_numbers(payload)
    return payload


def submit_url():
    from .research_catalog import LINKS

    return os.environ.get("PRAXOS_AUDIT_SUBMIT_URL", LINKS.get("submit_url", ""))


def _sent_marker():
    home = os.environ.get("PRAXOS_AUDIT_STATE_DIR") or os.path.join(os.path.expanduser("~"), ".horoscode")
    return os.path.join(home, "last-sent")


def sent_today():
    """True if this computer already sent its numbers today: a rebuild or a second depth is not a second person."""
    try:
        with open(_sent_marker(), encoding="utf-8") as fh:
            return fh.read().strip() == date.today().isoformat()
    except OSError:
        return False


def mark_sent():
    try:
        os.makedirs(os.path.dirname(_sent_marker()), exist_ok=True)
        with open(_sent_marker(), "w", encoding="utf-8") as fh:
            fh.write(date.today().isoformat())
    except OSError:
        pass  # worst case the next run sends again


CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # no 0/O, 1/I/L: easy to read out and type
CODE_RE = "^[" + CODE_ALPHABET + "]{8}$"
DEVICE_RE = "^[0-9a-f]{32}$"


def _identity_path():
    return os.path.join(os.path.dirname(_sent_marker()), "device.json")


def new_code():
    import secrets

    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def show_code(code):
    return f"{code[:4]}-{code[4:]}" if code else None


def clean_code(text):
    """A code as someone typed it ("7k2m qx4p") in stored form, or None."""
    import re

    c = re.sub(r"[^0-9A-Za-z]", "", str(text or "")).upper()
    return c if re.match(CODE_RE, c) else None


def identity(create=False):
    """This computer's two random values, made the first time it shares and kept in ~/.horoscode/device.json.

    `device` is never shown and the server keeps only a hash of it; it lets the server count a computer once and
    keeps anyone else from sending under this computer's code. `code` is what the person gives friends. Neither is
    derived from the machine, an account or anything else; deleting the folder makes new ones.
    """
    import secrets

    path = _identity_path()
    try:
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)
        if clean_code(got.get("code")) and len(got.get("device") or "") == 32:
            return got
    except (OSError, ValueError, AttributeError):
        pass
    if not create:
        return None
    got = {"device": secrets.token_hex(16), "code": new_code(), "registered": False}
    _save_identity(got)
    return got


def _save_identity(got):
    path = _identity_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(got, fh)
        os.chmod(path, 0o600)
    except OSError:
        pass


def send_numbers(payload, url=None, timeout=10, ident=None):
    """POST the numbers block, with this computer's code and device value when given. Returns (ok, message)."""
    import urllib.error
    import urllib.request

    url = url or submit_url()
    if not url:
        return False, "no address to send to"
    validate_numbers(payload)
    for attempt in range(2):
        body = {"numbers": payload, "device": ident["device"], "code": ident["code"]} if ident else payload
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers={"Content-Type": "application/json", "User-Agent": f"horoscode/{__version__}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ok = 200 <= resp.status < 300
                if ok and ident and not ident.get("registered"):
                    ident["registered"] = True
                    _save_identity(ident)
                return ok, f"status {resp.status}"
        except urllib.error.HTTPError as e:
            if e.code == 409 and ident and attempt == 0:  # that code belongs to another computer: take a new one
                ident["code"], ident["registered"] = new_code(), False
                _save_identity(ident)
                continue
            return False, f"refused ({e.code})"
        except Exception as e:  # offline, DNS, TLS, timeout: the page still works
            return False, f"could not reach the server ({type(e).__name__})"
    return False, "refused"


def validate_numbers(payload):
    """Raise ValueError unless the payload is exactly the allowed shape. Returns the payload."""

    def num(v, lo, hi, allow_none=False):
        if v is None and allow_none:
            return True
        return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi

    if not isinstance(payload, dict):
        raise ValueError("not an object")
    if set(payload) != {"schema_version", "tool_version", "sign", "letters", "facets", "prompts", "active_days", "sessions", "depth"}:
        raise ValueError("unexpected or missing fields")
    if payload["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unknown schema version")
    tv = payload["tool_version"]
    if not isinstance(tv, str) or len(tv) > 12 or not all(c.isdigit() or c == "." for c in tv):
        raise ValueError("bad tool version")
    sign = payload["sign"]
    if not (isinstance(sign, str) and len(sign) == 4 and all(sign[i] in pair for i, pair in enumerate(AXES))):
        raise ValueError("bad sign")
    letters = payload["letters"]
    if not isinstance(letters, dict) or set(letters) != set(AXES) or not all(num(v, 0, 1, True) for v in letters.values()):
        raise ValueError("bad letters")
    facets = payload["facets"]
    if not isinstance(facets, dict) or not set(facets) <= _facet_keys() or not all(num(v, -1e7, 1e7) for v in facets.values()):
        raise ValueError("bad facets")
    if not num(payload["prompts"], 0, 1e7) or not num(payload["active_days"], 0, 5000):
        raise ValueError("bad counts")
    sessions = payload["sessions"]
    if not isinstance(sessions, dict) or not set(sessions) <= set(TOOLS) or not all(num(v, 0, 1e6) for v in sessions.values()):
        raise ValueError("bad sessions")
    if payload["depth"] not in DEPTHS:
        raise ValueError("bad depth")
    if len(json.dumps(payload)) > MAX_BYTES:
        raise ValueError("too large")
    return payload


def read_submissions(path):
    """Payloads from a JSONL store, a folder of .json files, or a single file. Invalid ones are skipped."""
    raw = []
    files = [path]
    if os.path.isdir(path):
        files = [os.path.join(path, f) for f in sorted(os.listdir(path)) if f.endswith((".json", ".jsonl"))]
    for f in files:
        with open(f, encoding="utf-8") as fh:
            text = fh.read().strip()
        if not text:
            continue
        try:
            docs = [json.loads(text)]
        except ValueError:
            docs = []
            for line in text.splitlines():
                try:
                    docs.append(json.loads(line))
                except ValueError:
                    pass
        for d in docs:
            raw.append(d.get("payload") if isinstance(d, dict) and "payload" in d else d)
    good, bad = [], 0
    for d in raw:
        try:
            good.append(validate_numbers(d))
        except ValueError:
            bad += 1
    return good, bad


def build_cohort(payloads, min_prompts=150):
    """Medians per facet across people with enough prompts to mean something."""
    used = [p for p in payloads if p["prompts"] >= min_prompts]
    by_facet = {}
    for p in used:
        for k, v in p["facets"].items():
            by_facet.setdefault(k, []).append(float(v))
    signs = {}
    for p in used:
        signs[p["sign"]] = signs.get(p["sign"], 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "n": len(used),
        "n_skipped_small": len(payloads) - len(used),
        "midpoints": {k: round(statistics.median(v), 3) for k, v in sorted(by_facet.items()) if len(v) >= max(3, len(used) // 2)},
        "signs": dict(sorted(signs.items(), key=lambda kv: -kv[1])),
    }


_LIVE = {"stats": None}


def compute_stats(payloads, min_prompts=150):
    """Totals across everyone who sent numbers. Never individual rows; below the thresholds, only the count.

    n >= MIN_COHORT adds the median of each facet (used as cut-offs). n >= MIN_PERCENTILES adds deciles of each
    facet and of each letter, and how many people have each type.
    """
    used = [p for p in payloads if p["prompts"] >= min_prompts]
    n = len(used)
    out = {"schema_version": SCHEMA_VERSION, "n": n}
    if n >= MIN_COHORT:
        out["midpoints"] = build_cohort(used, min_prompts)["midpoints"]
    if n >= MIN_PERCENTILES:
        by_facet, by_letter, signs = {}, {ax: [] for ax in AXES}, {}
        for p in used:
            for k, v in p["facets"].items():
                by_facet.setdefault(k, []).append(float(v))
            for ax in AXES:
                if p["letters"].get(ax) is not None:
                    by_letter[ax].append(float(p["letters"][ax]))
            signs[p["sign"]] = signs.get(p["sign"], 0) + 1
        dec = lambda v: [round(q, 4) for q in statistics.quantiles(v, n=10, method="inclusive")]  # noqa: E731
        out["deciles"] = {k: dec(v) for k, v in sorted(by_facet.items()) if len(v) >= max(MIN_PERCENTILES, n // 2)}
        out["letters"] = {ax: dec(v) for ax, v in by_letter.items() if len(v) >= MIN_PERCENTILES}
        out["signs"] = dict(sorted(signs.items(), key=lambda kv: -kv[1]))
    return out


def stats_url():
    base = submit_url()
    return base.rsplit("/", 1)[0] + "/stats" if base else ""


def compare_url():
    base = submit_url()
    return base.rsplit("/", 1)[0] + "/compare" if base else ""


def fetch_stats(timeout=6):
    """GET the totals from the collection server. Nothing is sent but the request itself. None on any failure."""
    import urllib.request

    url = stats_url()
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": f"horoscode/{__version__}"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            got = json.loads(resp.read(200_000).decode("utf-8"))
    except Exception:
        return None
    return _clean_stats(got)


def _clean_stats(got):
    """Keep only well-formed numbers from the server's answer."""
    if not isinstance(got, dict) or not isinstance(got.get("n"), int) or got["n"] < 0:
        return None
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) < 1e9  # noqa: E731
    deciles = lambda d: {k: v for k, v in d.items() if isinstance(v, list) and len(v) == 9 and all(map(num, v))} if isinstance(d, dict) else {}  # noqa: E731
    keys, n = _facet_keys(), got["n"]
    return {
        "n": n,
        "midpoints": {k: float(v) for k, v in (got.get("midpoints") or {}).items() if k in keys and num(v)} if n >= MIN_COHORT else {},
        "deciles": {k: v for k, v in deciles(got.get("deciles")).items() if k in keys} if n >= MIN_PERCENTILES else {},
        "letters": {k: v for k, v in deciles(got.get("letters")).items() if k in AXES} if n >= MIN_PERCENTILES else {},
        "signs": {k: v for k, v in (got.get("signs") or {}).items() if isinstance(k, str) and len(k) == 4 and isinstance(v, int) and v >= 0} if n >= MIN_PERCENTILES else {},
    }


def set_live_cohort(stats):
    _LIVE["stats"] = stats


def live_cohort():
    return _LIVE["stats"]


def rank(value, deciles):
    """Roughly what share of people (0-100) are below `value`, from nine decile cut points."""
    d = deciles
    if value <= d[0]:
        return 5
    if value >= d[8]:
        return 95
    for i in range(8):
        if d[i] <= value <= d[i + 1]:
            span = d[i + 1] - d[i]
            return int(round(10 * (i + 1) + (10 * (value - d[i]) / span if span else 5)))
    return 50


def load_cohort(path=None):
    """The cohort to set cut-offs from: the live totals when they are big enough, else an installed file."""
    live = _LIVE["stats"]
    if live and live.get("n", 0) >= MIN_COHORT and live.get("midpoints"):
        return live
    path = path or os.environ.get("PRAXOS_AUDIT_COHORT") or COHORT_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            cohort = json.load(fh)
    except (OSError, ValueError):
        return None
    return cohort if isinstance(cohort, dict) and int(cohort.get("n") or 0) >= MIN_COHORT else None
