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


def send_numbers(payload, url=None, timeout=10):
    """POST the numbers block (and nothing else) to the collection server. Returns (ok, message)."""
    import urllib.error
    import urllib.request

    url = url or submit_url()
    if not url:
        return False, "no address to send to"
    body = json.dumps(validate_numbers(payload)).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json", "User-Agent": f"horoscode/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300, f"status {resp.status}"
    except urllib.error.HTTPError as e:
        return False, f"refused ({e.code})"
    except Exception as e:  # offline, DNS, TLS, timeout: the page still works
        return False, f"could not reach the server ({type(e).__name__})"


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


def load_cohort(path=None):
    """The installed cohort, or None when there is none or it is too small to trust."""
    path = path or os.environ.get("PRAXOS_AUDIT_COHORT") or COHORT_PATH
    try:
        with open(path, encoding="utf-8") as fh:
            cohort = json.load(fh)
    except (OSError, ValueError):
        return None
    return cohort if isinstance(cohort, dict) and int(cohort.get("n") or 0) >= MIN_COHORT else None
