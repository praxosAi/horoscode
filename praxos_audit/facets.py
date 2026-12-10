"""Four letters, each built from several counted facets (no model involved).

Each axis blends a handful of independent measurements, the way a personality inventory blends
several questions per trait. A facet that a log format cannot supply is simply left out.

    H / V   how wide you spread: sessions at once, switching between them, repos per session and per day
    B / S   how much you pile on: asks per prompt, messages typed mid-run, tasks per session, session length
    A / C   how long the leash is: tool calls per instruction, long runs, interruptions, status checks,
            "go" versus "stop here" wording, permission mode
    F / D   how much you read: reply time once the agent stops, replies faster than the output could be
            read, seconds per 1,000 characters, replies that report trying it

Midpoints and scales are hand-set from a handful of people and should be re-centred on the cohort
medians once there is a cohort worth the name.
"""

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timezone
import os
import re
import statistics
from zoneinfo import ZoneInfo

from .adapters import get_tz, is_absolute, iter_rows, session_id
from .ingest import COMPACT_RE, INJECTED_CHECK, INTER_SESSION_RE, STRIP_REMINDER_RE, _extract_texts, _parse_epoch

WINDOW_S = 1800.0
READ_CHARS_PER_S = 40.0  # generous: nobody reads prose and diffs faster than this
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
AUTO_MODES = {"auto", "acceptEdits", "bypassPermissions", "dontAsk"}

INTERRUPT_RE = re.compile(r"\[Request interrupted")
PING_RE = re.compile(
    r"\b(where are (you|we)|status\??$|any (update|progress)|progress\??$|how('s| is) it going|are you (done|still|stuck)|"
    r"still (running|going|working)|what are you doing|how (long|much longer)|eta\b|update\??$|done\??$|you there)",
    re.I,
)
STOP_RE = re.compile(
    r"\b(then stop|stop (after|there|when|once|at)|wait for me|before you (continue|proceed|go on|start)|check with me|"
    r"don'?t (do|touch|change) anything else|one (step|thing) at a time|step by step|ask me (first|before)|"
    r"show me (first|before)|plan first|don'?t (implement|code|write|build|start) (it )?yet|just (plan|propose|investigate|look))",
    re.I,
)
GO_RE = re.compile(
    r"\b(go ahead|do (it |them )?all|build (it )?all|until (it'?s |you'?re )?done|don'?t (ask|stop|wait)|no need to ask|"
    r"overnight|finish (it|everything|the rest)|end[- ]to[- ]end|keep going|without asking|proceed|go\.?$|ship it|just do it)",
    re.I,
)
MULTI_ASK_RE = re.compile(
    r"\b(also|btw|by the way|one more|another thing|while you'?re (at it|there)|additionally|separately|separate question|and then also|oh and)\b",
    re.I,
)
LIST_LINE_RE = re.compile(r"^\s*(?:\d+\s*[-.):]|[-*•])\s*\S", re.M)
COMMIT_RE = re.compile(r"\bgit\s+commit\b")
TRIED_RE = re.compile(
    r"\b(i (just )?(tested|tried|ran|checked|opened|clicked|reloaded)|tried it|it (works|worked|doesn'?t work|didn'?t work|crashes|crashed|fails|failed)|"
    r"still (broken|failing|not working|the same)|i('m| am) (getting|seeing)|now (it|i) (get|see|shows))",
    re.I,
)
NEW_BRANCH_RE = re.compile(r"\bgit\s+(?:checkout\s+-b|switch\s+-c|worktree\s+add)\b")
PR_CREATE_RE = re.compile(r"\bgh\s+pr\s+create\b")

# Midpoint and scale for every facet: a value at the midpoint is a coin toss, one scale away is certain.
# Hand-set from a few people. A cohort file (see telemetry.py) replaces the midpoints with real medians.
FACET_SCALES = {
    "HV.parallel": (20, 25, False),
    "HV.live": (1.8, 1.2, False),
    "HV.switch": (25, 25, False),
    "HV.breadth": (1.5, 1.0, False),
    "HV.repos_day": (1.6, 1.2, False),
    "BS.multi_ask": (22, 20, False),
    "BS.midrun": (12, 14, False),
    "BS.tasks": (40, 35, False),
    "BS.commits": (4, 6, False),
    "BS.files": (12, 15, False),
    "BS.length": (25, 40, False),
    "AC.leash": (6, 8, False),
    "AC.long_run": (40, 40, False),
    "AC.cuts": (3, 4, True),
    "AC.pings": (2, 3, True),
    "AC.words": (0.2, 0.6, False),
    "AC.mode": (50, 50, False),
    "FD.gap": (180, 150, True),
    "FD.skim": (20, 25, False),
    "FD.rate": (80, 70, True),
    "FD.tried": (8, 10, False),
}


def _scales():
    """Default scales, with midpoints moved to the cohort medians when a cohort is installed."""
    from .telemetry import load_cohort

    cohort = load_cohort()
    mids = (cohort or {}).get("midpoints") or {}
    return {k: ((mids[k] if k in mids else mid), scale, rev) for k, (mid, scale, rev) in FACET_SCALES.items()}


_repo_cache = {}


def _repo_of(path):
    """Name of the git repo a file lives in, or its top folders when the path is not on this disk.

    Works on a log from another machine too (a Windows path read on a Mac, or the reverse).
    """
    if not path or not isinstance(path, str) or not is_absolute(path):
        return None
    norm = path.replace("\\", "/")
    low = norm.lower()
    if low.startswith(("/tmp/", "/private/", "/var/", "/dev/")) or "/appdata/local/temp/" in low:
        return None  # scratch space is not a repo
    d = norm.rsplit("/", 1)[0]
    probe, seen = d, []
    while probe and probe != "/" and not re.match(r"^[A-Za-z]:$", probe):
        if probe in _repo_cache:
            root = _repo_cache[probe]
            break
        seen.append(probe)
        if os.path.exists(os.path.join(probe, ".git")):
            root = probe
            break
        probe = probe.rsplit("/", 1)[0] if "/" in probe else ""
    else:
        root = "/".join(d.split("/")[:5])
    for s in seen:
        _repo_cache[s] = root
    return root

def _toward(value, mid, scale, reverse=False):
    if value is None:
        return None
    s = 0.5 + (float(value) - mid) / (2.0 * scale)
    s = max(0.02, min(0.98, s))
    return 1.0 - s if reverse else s


def _median(vals):
    return statistics.median(vals) if vals else None


def _pctile(vals, q):
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, int(q * len(s)))]


def collect(paths, tz_name="UTC"):
    """One pass over the logs. Returns (prompt records, session records)."""
    tz = get_tz(tz_name)
    prompts, sessions = [], []
    for path in paths:
        sid = session_id(path)
        sess = {"sid": sid, "prompts": 0, "repos": set(), "new_branches": 0, "prs": 0, "commits": 0, "files": set(), "repo_edits": defaultdict(int), "months": set(), "enqueues": 0, "interrupts": 0, "start": None, "has_edits_info": False, "has_queue_info": False}
        day_repos = defaultdict(set)
        cur = None  # the instruction whose run is in progress
        agent_chars, last_stop, last_agent_ep, interrupt_pending, has_stop_info = 0, None, None, False, False
        for obj in iter_rows(path):
            typ = obj.get("type")
            if typ == "queue-operation":
                sess["has_queue_info"] = True
                content = obj.get("content")
                # Only what the person typed: notes from other sessions and harness notices also queue up.
                if (
                    obj.get("operation") == "enqueue"
                    and isinstance(content, str)
                    and content.strip()
                    and content.lstrip()[0] not in "<[{"
                    and not INJECTED_CHECK.match(content)
                    and not INTER_SESSION_RE.match(content)
                ):
                    sess["enqueues"] += 1
                continue
            if obj.get("isSidechain") or typ not in ("user", "assistant"):
                continue
            ep = _parse_epoch(obj.get("timestamp"))
            content = (obj.get("message") or {}).get("content")
            if typ == "assistant":
                msg = obj.get("message") or {}
                if msg.get("stop_reason"):
                    last_stop, has_stop_info = msg["stop_reason"], True
                last_agent_ep = ep or last_agent_ep
                for b in content if isinstance(content, list) else []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text":
                        agent_chars += len(b.get("text") or "")
                    elif b.get("type") == "tool_use":
                        if cur is not None:
                            cur["run_tools"] += 1
                        inp = b.get("input") if isinstance(b.get("input"), dict) else None
                        if inp is None:
                            continue
                        if b.get("name") in EDIT_TOOLS:
                            sess["has_edits_info"] = True
                            fpath = inp.get("file_path") or inp.get("notebook_path")
                            repo = _repo_of(fpath)
                            if repo:
                                sess["files"].add(fpath)
                                sess["repo_edits"][repo] += 1
                                sess["repos"].add(repo)
                                if ep:
                                    day_repos[datetime.fromtimestamp(ep, tz=timezone.utc).astimezone(tz).strftime("%Y-%m-%d")].add(repo)
                        elif b.get("name") == "Bash" and isinstance(inp.get("command"), str):
                            sess["new_branches"] += len(NEW_BRANCH_RE.findall(inp["command"]))
                            sess["prs"] += len(PR_CREATE_RE.findall(inp["command"]))
                            sess["commits"] += len(COMMIT_RE.findall(inp["command"]))
                continue

            # user rows
            if obj.get("isCompactSummary"):
                continue
            raw = "\n".join(p for p in (STRIP_REMINDER_RE.sub("", t) for t in _extract_texts(content)) if p.strip()).strip()
            if not raw:
                continue
            if INTERRUPT_RE.search(raw):
                interrupt_pending = True
                sess["interrupts"] += 1
                if cur is not None:
                    cur["cut"] = True
                continue
            origin = obj.get("origin")
            if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
                continue
            if COMPACT_RE.match(raw) or INTER_SESSION_RE.match(raw) or INJECTED_CHECK.match(raw):
                continue
            local = datetime.fromtimestamp(ep, tz=timezone.utc).astimezone(tz) if ep else None
            short = len(raw) < 160
            rec = {
                "sid": sid,
                "epoch": ep,
                "month": local.strftime("%Y-%m") if local else None,
                "is_ping": bool(short and PING_RE.search(raw)),
                "says_stop": bool(STOP_RE.search(raw)),
                "says_go": bool(GO_RE.search(raw)),
                "multi_ask": bool(len(raw) < 2000 and (MULTI_ASK_RE.search(raw) or len(LIST_LINE_RE.findall(raw)) >= 2 or raw.count("?") >= 2)),
                "tried": bool(TRIED_RE.search(raw)),
                "mode": obj.get("permissionMode"),
                "after_interrupt": interrupt_pending,
                "run_tools": 0,
                "cut": False,
                "reply_gap": None,
                "reply_chars": None,
                "others": 0,
            }
            if has_stop_info and last_stop == "end_turn" and ep and last_agent_ep and agent_chars > 0:
                gap = ep - last_agent_ep
                if 0 <= gap <= WINDOW_S:
                    rec["reply_gap"], rec["reply_chars"] = gap, agent_chars
            prompts.append(rec)
            cur = rec
            sess["prompts"] += 1
            sess["start"] = sess["start"] or rec["month"]
            if rec["month"]:
                sess["months"].add(rec["month"])
            agent_chars, interrupt_pending = 0, False
        sess["day_repos"] = [len(v) for v in day_repos.values()]
        if sess["prompts"]:
            sessions.append(sess)

    # how many *other* sessions were live around each prompt
    by_sid = defaultdict(list)
    for p in prompts:
        if p["epoch"] is not None:
            by_sid[p["sid"]].append(p["epoch"])
    for v in by_sid.values():
        v.sort()
    for p in prompts:
        if p["epoch"] is None:
            continue
        lo, hi = p["epoch"] - WINDOW_S, p["epoch"] + WINDOW_S
        n = 0
        for sid, eps in by_sid.items():
            if sid == p["sid"]:
                continue
            i = bisect_left(eps, lo)
            if i < len(eps) and eps[i] <= hi:
                n += 1
        p["others"] = n
    return prompts, sessions


def _axis(left, right, parts):
    """parts: (id, weight, score_toward_left or None, sentence). Returns the axis summary or None."""
    have = [(i, w, s, t) for i, w, s, t in parts if s is not None]
    total = sum(w for _, w, _, _ in parts)
    got = sum(w for _, w, _, _ in have)
    # 40%, not half: some facets exist only in one agent's logs, and their absence should not void a letter
    if len(have) < 2 or got < 0.4 * total:
        return None
    prob = sum(w * s for _, w, s, _ in have) / got
    facets = [
        {"id": i, "label": t, "leans": left if s >= 0.5 else right, "strength": round(abs(s - 0.5) * 2.0, 2), "weight": w}
        for i, w, s, t in have
    ]
    facets.sort(key=lambda f: -(f["strength"] * f["weight"]))
    return {"prob_left": round(prob, 3), "facets": facets}


def summarize(prompts, sessions):
    """Blend the facets into the four axes. Any axis without enough facets comes back missing."""
    n = len(prompts)
    if n < 15:
        return {}
    per100 = lambda c: 100.0 * c / n  # noqa: E731
    scales, raw = _scales(), {}

    def score(key, value):
        if value is None:
            return None
        raw[key] = round(float(value), 3)
        mid, scale, reverse = scales[key]
        return _toward(value, mid, scale, reverse)

    timed = sorted((p for p in prompts if p["epoch"] is not None), key=lambda p: p["epoch"])
    out = {}

    # ---- H / V
    c3 = per100(sum(1 for p in timed if p["others"] >= 2)) if timed else None
    mean_live = (sum(1 + p["others"] for p in timed) / len(timed)) if timed else None
    pairs = [(a, b) for a, b in zip(timed, timed[1:]) if b["epoch"] - a["epoch"] <= WINDOW_S]
    switch = (100.0 * sum(1 for a, b in pairs if a["sid"] != b["sid"]) / len(pairs)) if len(pairs) >= 20 else None
    edit_sessions = [s for s in sessions if s["repos"]]
    breadth = (sum(len(s["repos"]) for s in edit_sessions) / len(edit_sessions)) if len(edit_sessions) >= 3 else None
    day_counts = [c for s in sessions for c in s["day_repos"]]
    repos_day = (sum(day_counts) / len(day_counts)) if len(day_counts) >= 5 else None
    out["HV"] = _axis("H", "V", [
        ("parallel", 3, score("HV.parallel", c3), f"{c3:.0f}% of your prompts went out with three or more sessions active" if c3 is not None else ""),
        ("live", 2, score("HV.live", mean_live), f"{mean_live:.1f} sessions active, on average, when you type" if mean_live is not None else ""),
        ("switch", 2, score("HV.switch", switch), f"{switch:.0f}% of the time your next prompt goes to a different session" if switch is not None else ""),
        ("breadth", 2, score("HV.breadth", breadth), f"a session of yours edits {breadth:.1f} repos on average" if breadth is not None else ""),
        ("repos_day", 1, score("HV.repos_day", repos_day), f"{repos_day:.1f} repos edited by one session on a typical day" if repos_day is not None else ""),
    ])

    # ---- B / S
    multi = per100(sum(1 for p in prompts if p["multi_ask"]))
    q_sessions = [s for s in sessions if s["has_queue_info"]]
    q_prompts = sum(s["prompts"] for s in q_sessions)
    midrun = (100.0 * sum(s["enqueues"] for s in q_sessions) / q_prompts) if q_prompts >= 30 else None
    task_sessions = [s for s in sessions if s["new_branches"] + s["prs"] >= 1]
    many_tasks = (100.0 * sum(1 for s in task_sessions if s["new_branches"] + s["prs"] >= 2) / len(task_sessions)) if len(task_sessions) >= 4 else None
    sess_len = _median([s["prompts"] for s in sessions]) if len(sessions) >= 4 else None
    commit_sessions = [s["commits"] for s in sessions if s["commits"]]
    commits = _median(commit_sessions) if len(commit_sessions) >= 3 else None
    file_sessions = [len(s["files"]) for s in sessions if s["files"]]
    files = _median(file_sessions) if len(file_sessions) >= 3 else None
    out["BS"] = _axis("B", "S", [
        ("multi_ask", 3, score("BS.multi_ask", multi), f"{multi:.0f}% of your prompts carry more than one ask"),
        ("midrun", 3, score("BS.midrun", midrun), f"{midrun:.0f} messages typed while the agent was still working, per 100 prompts" if midrun is not None else ""),
        ("tasks", 2, score("BS.tasks", many_tasks), f"{many_tasks:.0f}% of your sessions that open a branch or PR open more than one" if many_tasks is not None else ""),
        ("commits", 2, score("BS.commits", commits), f"{commits:.0f} commits in a typical session that commits at all" if commits is not None else ""),
        ("files", 2, score("BS.files", files), f"{files:.0f} different files edited in a typical session" if files is not None else ""),
        ("length", 1, score("BS.length", sess_len), f"{sess_len:.0f} prompts in a typical session" if sess_len is not None else ""),
    ])

    # ---- A / C
    runs = [p["run_tools"] for p in prompts if not p["is_ping"]]
    leash = _median(runs)
    long_run = _pctile(runs, 0.9)
    has_interrupt_info = any(s["has_queue_info"] or s["interrupts"] for s in sessions)
    cuts = per100(sum(1 for p in prompts if p["cut"])) if has_interrupt_info else None
    pings = per100(sum(1 for p in prompts if p["is_ping"]))
    go_n, stop_n = sum(1 for p in prompts if p["says_go"]), sum(1 for p in prompts if p["says_stop"])
    words = ((go_n - stop_n) / float(go_n + stop_n)) if go_n + stop_n >= 10 else None
    moded = [p for p in prompts if p["mode"]]
    auto = (100.0 * sum(1 for p in moded if p["mode"] in AUTO_MODES) / len(moded)) if len(moded) >= 30 else None
    out["AC"] = _axis("A", "C", [
        ("leash", 3, score("AC.leash", leash), f"{leash:.0f} tool calls in a typical run before you speak again" if leash is not None else ""),
        ("long_run", 2, score("AC.long_run", long_run), f"one run in ten goes past {long_run:.0f} tool calls" if long_run is not None else ""),
        ("cuts", 3, score("AC.cuts", cuts), f"you cut into {cuts:.1f} runs per 100 prompts" if cuts is not None else ""),
        ("pings", 2, score("AC.pings", pings), f"{pings:.1f} status checks per 100 prompts"),
        ("words", 2, score("AC.words", words), f"{go_n} prompts said go, {stop_n} said stop here" if words is not None else ""),
        ("mode", 1, score("AC.mode", auto), f"{auto:.0f}% of prompts sent with permissions on auto" if auto is not None else ""),
    ])

    # ---- F / D
    replies = [(p["reply_gap"], p["reply_chars"]) for p in prompts if p["reply_gap"] is not None]
    if len(replies) >= 20:
        gap = _median([g for g, _ in replies])
        skim = 100.0 * sum(1 for g, c in replies if c / max(g, 1.0) > READ_CHARS_PER_S) / len(replies)
        rate = _median([1000.0 * g / c for g, c in replies if c >= 200])
        tried = 100.0 * sum(1 for p in prompts if p["reply_gap"] is not None and p["tried"]) / len(replies)
    else:
        gap = skim = rate = tried = None
    out["FD"] = _axis("F", "D", [
        ("gap", 3, score("FD.gap", gap), f"{gap:.0f} seconds is your typical reply once the agent stops" if gap is not None else ""),
        ("skim", 3, score("FD.skim", skim), f"{skim:.0f}% of your replies came faster than the output could be read" if skim is not None else ""),
        ("rate", 2, score("FD.rate", rate), f"{rate:.0f} seconds spent per 1,000 characters the agent wrote" if rate is not None else ""),
        ("tried", 1, score("FD.tried", tried), f"{tried:.0f}% of your replies report trying it out" if tried is not None else ""),
    ])
    repo_totals = defaultdict(int)
    for s in sessions:
        for r, c in s["repo_edits"].items():
            repo_totals[r] += c
    top_repos = [r.rstrip('/').rsplit('/', 1)[-1] for r, _ in sorted(repo_totals.items(), key=lambda kv: -kv[1])[:3]]
    out["raw"] = raw
    out["values"] = {"top_repos": top_repos, "sessions": len(sessions), "go": go_n, "stop": stop_n, "cuts_per_100": cuts, "pings_per_100": pings, "leash": leash, "skim_pct": skim, "tried_pct": tried, "midrun_per_100": midrun, "multi_ask_pct": multi}
    return {k: v for k, v in out.items() if v}


def trend(prompts, sessions, min_prompts=120):
    """The four probabilities month by month, for months with enough prompts to mean something."""
    months = sorted({p["month"] for p in prompts if p["month"]})
    rows = []
    for mo in months:
        ps = [p for p in prompts if p["month"] == mo]
        if len(ps) < min_prompts:
            continue
        ss = [s for s in sessions if mo in s["months"]] or sessions  # a long session counts in every month it was used
        summ = summarize(ps, ss)
        if summ:
            rows.append({"month": mo, "prompts": len(ps), **{ax: summ[ax]["prob_left"] for ax in summ if ax in ("HV", "BS", "AC", "FD")}})
    return rows


def compute_facets(paths, tz_name="UTC"):
    prompts, sessions = collect(paths, tz_name)
    axes = summarize(prompts, sessions)
    values, raw = axes.pop("values", {}), axes.pop("raw", {})
    return {"axes": axes, "trend": trend(prompts, sessions), "values": values, "raw": raw}
