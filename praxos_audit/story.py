"""Turn an AuditReport into the `story` the page draws: which scenes exist, and every word and number in them.

The template only draws. Anything that depends on the data (is there enough of it, which sentence is true for
this person) is decided here, so it can be tested. Saved images say "you", or the person's name when there is
one ({"you": ..., "named": ...}); they never say "I". The caption is the one text in the person's own voice.
"""

import re

from .pairs import pair_line, pair_line_for_card
from .telemetry import MIN_COHORT, MIN_PERCENTILES, rank
from .research_catalog import ARCHETYPE_ORDER, ARCHETYPES, LINKS

HABITS = {  # letter: (habit, its opposite, phrase used in the definition)
    "H": ("Many sessions", "one session", "runs many sessions"),
    "V": ("One session", "many sessions", "stays in one session"),
    "B": ("Keeps adding", "one job each", None),
    "S": ("One job each", "keeps adding", None),
    "A": ("Lets it run", "short leash", "lets the agent run"),
    "C": ("Short leash", "lets it run", "checks in often"),
    "F": ("Replies fast", "reads first", "replies fast"),
    "D": ("Reads first", "replies fast", "reads before replying"),
}
WORDS = {"H": "Horizontal", "V": "Vertical", "B": "Bundler", "S": "Surgical", "A": "Autonomous", "C": "Checkpoint", "F": "Fast-triage", "D": "Deliberate"}
OPPOSITE = {"H": "V", "V": "H", "B": "S", "S": "B", "A": "C", "C": "A", "F": "D", "D": "F"}
QUESTIONS = {
    "HV": "How many sessions do you keep going?",
    "BS": "Do you keep adding to a busy session?",
    "AC": "How long do you let the agent run?",
    "FD": "Do you read before you reply?",
}
FLIP = {
    "H": "Open more sessions", "V": "Stick to one session", "B": "Keep adding to a session", "S": "Give each session one job",
    "A": "Let your agents run longer", "C": "Check in more often", "F": "Reply faster", "D": "Read more before you reply",
}
# code: (line, with the best match, with the clash)
TYPE_LINES = {
    "HBAF": ("Every front open, every agent told to go.", "You start everything. They read everything.", "They say go too. Nobody remembers who touched staging."),
    "HBAD": ("Big bets in parallel, read later.", "You launch it. They land it.", "They come back late too. Nothing gets a second look."),
    "HSAF": ("Many sessions, one clean shot each.", "You bring the volume. They bring the last check.", "You close a job. They reopen it."),
    "HSAD": ("Hands off clean jobs, reads every result.", "You plan it. They ride it.", "They want an answer. You still want to read the diff."),
    "HBCF": ("Every session gets one more job.", "You start ten things. They finish them.", "They close a job. You reopen it."),
    "HBCD": ("Looks everywhere before answering.", "You find it. They finish it.", "They wander wide too. Nothing gets a second look."),
    "HSCF": ("A quick rally in every window.", "They write the long brief. You catch what it missed.", "You want a reply now. They still want to read the diff."),
    "HSCD": ("Several tidy queues, each one read.", "They pour it in. You sort it out.", "You want to read it first. They already shipped it."),
    "VSAD": ("One long clean run, read to the end.", "They find the work. You make sure it is right.", "You read it first. They do not."),
    "VSAF": ("Says go, then a quick yes.", "You bring the speed. They take the last look.", "You shipped it. They wanted to read it first."),
    "VBAF": ("Pours the whole backlog into one session.", "You pour it in. They sort it out.", "You say go. They read every line first."),
    "VBAD": ("One long brief, then walks away.", "You write the brief. They catch what it missed.", "You set a direction. They change it twice."),
    "VSCF": ("Nothing moves far without a stamp.", "They bring the speed. You take the last look.", "You give a session one job. They give it five."),
    "VSCD": ("One job, every step read.", "They launch it. You land it.", "You keep it to one job. They add a btw."),
    "VBCD": ("One session at a time, read closely.", "They start ten things. You finish them.", "You go deep. They surface with questions."),
    "VBCF": ("One session, steered every turn.", "They plan it. You ride it.", "You want a say every turn. They want to hand it over."),
}
TIPS = {
    "open_asks": ("Let agents pick a default", "Ask for 2 options and a default. Work keeps moving while you are busy with something else.", "An agent can send you a note outside the session, so you can answer when it suits you."),
    "repeated_rules": ("Say it once", "Put a decision in CLAUDE.md or AGENTS.md, and that repo stops asking you about it.", "Praxos remembers the decision, and any connected session can look it up."),
    "cold_threads": ("Leave yourself a bookmark", "Before you switch, ask for the next step in 3 lines. Coming back takes a minute.", "Each session stays linked to its commits and can be reloaded where you stopped."),
    "blind_parallel": ("Give each session its own corner", "Name its branch or folder in the first prompt, and your sessions stay out of each other’s way.", "Your live sessions are listed together, and one can leave a note for another."),
    "compactions": ("Save the decisions first", "Before a long session compacts, ask for a short list of what was decided.", "The session is kept outside the context window, so earlier decisions can be looked up."),
    "cold_returns": ("End on the next step", "Finish a working block by asking for the one next action.", "A past session can be reloaded with its context, on this machine or another."),
}
OWNER_LABELS = {"agent": "The agent", "tooling": "The tools", "missing context": "Missing context", "me": "You", "someone else": "Someone else"}
PANEL_TITLES = {
    "What it's like to be your agent": "What it is like to be your agent",
    "The part you won't like": "The catch",
    "Where it goes wrong": "When it breaks",
}
SCENE_NAMES = {
    "start": "Start", "prompts": "Prompts", "word": "Your words", "hours": "Hours", "guess": "Guess", "asks": "Questions", "verdict": "Was it you?",
    "type": "Your type", "why": "Why this type", "match": "Best match", "reading": "Your reading", "invite": "Go deeper", "share": "Share", "tips": "Ideas",
}
DEEP_PROMPT = "Run the Horoscode deep pass."
MAX_PANELS = 5


def _n(v):
    return f"{int(round(v)):,}"


def _count(n, one, many=None):
    return f"{_n(n)} {one if int(round(n)) == 1 else many or one + 's'}"


def article(name):
    return "" if name.startswith("The ") else "an" if name[0] in "AEIOU" else "a"


def define(name, code):
    many = code[0] == "H"
    second = ("keeps adding to them" if many else "keeps adding to it") if code[1] == "B" else ("gives each one job" if many else "gives it one job")
    art = article(name)
    return f"{art.capitalize() + ' ' if art else ''}{name} {HABITS[code[0]][2]}, {second}, {HABITS[code[2]][2]} and {HABITS[code[3]][2]}."


def all_types():
    out = []
    for tid in ARCHETYPE_ORDER:
        t = ARCHETYPES[tid]
        out.append({"id": tid, "name": t["name"], "code": t["code"], "def": define(t["name"], t["code"]), "habits": [HABITS[c][0] for c in t["code"]]})
    return out


def whole_shares(values):
    """Whole numbers that add up to 100, in the same proportions (largest remainder)."""
    total = float(sum(values))
    if total <= 0:
        return None
    exact = [100.0 * v / total for v in values]
    out = [int(e) for e in exact]
    for i in sorted(range(len(exact)), key=lambda i: out[i] - exact[i])[: 100 - sum(out)]:
        out[i] += 1
    return out


def _clean_name(name):
    name = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f<>]", " ", str(name or ""))).strip()
    return name[:24].strip() or None


def _word(report):
    fp = report.get("prompt_fingerprint") or {}
    tics = [[t["word"], int(t["count"])] for t in fp.get("top_tics") or [] if t.get("word") and t.get("count")]
    if tics and tics[0][1] >= 15:
        return {"word": tics[0][0], "count": tics[0][1], "others": [t for t in tics[1:5] if t[1] >= 3]}
    med = fp.get("median_prompt_chars")
    if not med:
        return None
    if med <= 100:
        title = {"you": "You do not waste words", "named": "{name} does not waste words"}
    elif med >= 400:
        title = {"you": "You like to explain", "named": "{name} likes to explain"}
    else:
        title = {"you": "This is your typical prompt", "named": "This is {name}’s typical prompt"}
    return {"chars": int(round(med)), "title": title}


def _hours(report):
    ch = report.get("chronotype") or {}
    grid = ch.get("heatmap") or []
    if not ch.get("has_heatmap") or len(grid) != 7:
        return None
    hours = [sum(int(row[h] or 0) for row in grid) for h in range(24)]
    total = sum(hours)
    if not total:
        return None
    peak = hours.index(max(hours))
    night = round(100.0 * sum(hours[h] for h in (22, 23, 0, 1, 2, 3, 4)) / total)
    if peak < 6:
        title = {"you": "Most people are asleep. You are typing."}
    elif night >= 25 and peak >= 12:
        title = {"you": "You start late and finish later."}
    elif night < 10:
        title = {"you": "You work in daylight."}
    else:
        title = {"you": "This is when you build."}
    return {"bars": hours, "peak": peak, "night": night, "title": title, "theme": "midnight" if night >= 25 or peak < 6 else "warm"}


def _guess(report):
    peak = (report.get("multitasking") or {}).get("peak_distinct_1h")
    if not peak or peak < 2:
        return None
    v = int(round(peak))
    return {"answer": v, "options": sorted({max(1, int(v / 2 + 0.5)), v, v + max(2, -(-v // 2))})}


def _asks(report, sampled):
    m = report.get("metrics") or {}
    keys = ("clean_1pass_pct", "partial_pct", "deferred_pct", "unanswered_pct")
    vals = [m.get(k) for k in keys]
    total = m.get("agent_prompts_total") or 0
    if total < 20 or any(v is None for v in vals):
        return None
    if not whole_shares(vals):
        return None
    # the two shares people read are rounded as usual; the two between them take up the slack
    answered = round(vals[0])
    none = min(round(vals[3]), 100 - answered)
    left = 100 - answered - none
    middle = whole_shares(vals[1:3])
    if middle:
        partial = round(left * vals[1] / (vals[1] + vals[2]))
        shares = [answered, partial, left - partial, none]
    else:
        shares = [answered + left, 0, 0, none]
    rows = zip(("Answered first time", "Partly answered", "Put off", "No answer"), shares, ("green", "cobalt", "amber", "ls"))
    return {"total": int(total), "sampled": sampled, "answered": shares[0], "unanswered": shares[3], "squares": [list(r) for r in rows]}


def _verdict(report, sampled):
    v = (report.get("share_card") or {}).get("verdict")
    if not v:
        return None
    me = int(round(v["me_pct"]))
    title = "Mostly not." if me < 40 else "About half of it." if me <= 60 else "More often than not, yes."
    return {
        "not_me": 100 - me, "me": me, "title": title, "found": v["total_findings"], "margin": v["margin_pts"] if v.get("sampled") else None, "sampled": sampled,
        "split": [{"label": OWNER_LABELS.get(s["label"], s["label"].capitalize()), "pct": round(s["pct"]), "me": bool(s["is_me"])} for s in v["split"]],
    }


def _plain_signal(axis_id, letter, report):
    """One true sentence for an axis without counted signals (older study runs, very small samples)."""
    m, mt = report.get("metrics") or {}, report.get("multitasking") or {}
    solo, asks, run = mt.get("solo_1_pct"), m.get("compound_prompt_pct"), m.get("p90_burst_run")
    gap = mt.get("median_reply_gap_s") or m.get("median_reply_gap_s")
    if axis_id == "HV" and solo is not None:
        return f"{solo:.0f}% of your prompts went out with one session active" if letter == "V" else f"{100 - solo:.0f}% of your prompts went out with more than one session active"
    if axis_id == "BS" and asks is not None:
        return f"{asks:.0f}% of your prompts carry more than one ask"
    if axis_id == "AC" and run:
        return f"One run in ten goes past {run:.0f} agent messages"
    if axis_id == "FD" and gap:
        return f"{gap:.0f} seconds is your typical reply"
    return None


def _axes(report):
    out = []
    for a in ((report.get("archetype") or {}).get("builder_code") or {}).get("axes") or []:
        habit, other, _ = HABITS[a["letter"]]
        signals = [
            # length is the signal's real pull on the score: strength 0-1, weight 1-3, half the track each way
            {"text": f["label"][:1].upper() + f["label"][1:], "toward": f["leans"] == a["letter"], "len": round(f["strength"] * f["weight"] / 3.0 * 50)}
            for f in a.get("facets") or []
        ]
        toward = sorted((s for s in signals if s["toward"]), key=lambda s: -s["len"])
        against = sorted((s for s in signals if not s["toward"]), key=lambda s: -s["len"])
        pct = int(round(a["pct"]))
        left = a["id"][0]
        dec = ((report.get("comparison") or {}).get("letters") or {}).get(a["id"])
        my_rank = None
        if dec:
            r = rank(pct / 100.0 if a["letter"] == left else 1 - pct / 100.0, dec)
            my_rank = r if a["letter"] == left else 100 - r
        out.append({
            "rank": my_rank, "rank_n": (report.get("comparison") or {}).get("n") if dec else None,
            "question": QUESTIONS[a["id"]], "habit": habit, "other": other, "pct": pct,
            "letter": a["letter"], "word": WORDS[a["letter"]], "other_letter": OPPOSITE[a["letter"]], "other_word": WORDS[OPPOSITE[a["letter"]]],
            "firm": "close call" if pct < 60 else "clear lean" if pct < 75 else "no doubt",
            "top": toward[:2] + against[:1], "rest": toward[2:] + against[1:], "plain": None if signals else _plain_signal(a["id"], a["letter"], report),
        })
    return out


def _facts(report):
    """Counted facts that can stand in for a picture: value, label."""
    fp, mt, ch, m = (report.get(k) or {} for k in ("prompt_fingerprint", "multitasking", "chronotype", "metrics"))
    out = []
    if (ch.get("longest_streak_days") or 0) >= 3:
        out.append({"value": _n(ch["longest_streak_days"]), "label": "days in a row with an agent"})
    longest = (mt.get("longest_session") or {}).get("human_turns") or 0
    if longest >= 20:
        out.append({"value": _n(longest), "label": "prompts in your longest session"})
    if (mt.get("subagent_calls") or 0) >= 10:
        out.append({"value": _n(mt["subagent_calls"]), "label": "subagents sent out"})
    if fp.get("politeness_pct") is not None:
        out.append({"value": f"{fp['politeness_pct']:.0f}%" if fp["politeness_pct"] >= 1 else "Under 1%", "label": "of your prompts say please or thanks"})
    if (fp.get("novels_equivalent") or 0) >= 1.5:
        out.append({"value": _n(fp["novels_equivalent"]), "label": "novels’ worth of agent replies"})
    if (m.get("compaction_count") or 0) >= 3:
        out.append({"value": _n(m["compaction_count"]), "label": "times a session grew too long and was compacted"})
    return out


def _first_sentence(text):
    parts = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)
    return parts[0], (parts[1] if len(parts) > 1 else "")


def _clip_words(text, limit):
    """Whole sentences up to `limit` words; the first one is always kept."""
    out, rest = _first_sentence(text)
    while rest:
        nxt, rest = _first_sentence(rest)
        if len((out + " " + nxt).split()) > limit:
            break
        out += " " + nxt
    return out


def _reading(report, verdict):
    sections = ((report.get("reading") or {}).get("sections") or [])[:MAX_PANELS]
    if not sections:
        return None
    facts, panels = _facts(report), []
    for i, s in enumerate(sections):
        raw = str(s.get("title") or "").replace("’", "'")
        title = PANEL_TITLES.get(raw, raw) or "Your reading"
        text = str(s.get("text") or "")
        first, rest = _first_sentence(re.sub(r"\s+", " ", text))
        headline = s.get("headline")
        if not headline and len(first.split()) <= 12 and rest:
            headline, body = first.rstrip("."), rest
        else:
            body = text if not headline else rest or text
        short = s.get("short") or _clip_words(re.sub(r"\s+", " ", body), 35)
        if i == 0:
            visual = {"kind": "portrait"}
        elif i == MAX_PANELS - 1 and verdict:
            visual = {"kind": "split"}
        elif s.get("quote"):
            visual = {"kind": "quote", "lines": [s["quote"]]}
        elif s.get("number"):
            visual = {"kind": "number", **s["number"]}
        elif facts:
            visual = {"kind": "number", **facts.pop(0)}
        else:
            visual = {"kind": "portrait"}
        panels.append({"title": title, "headline": headline or title, "short": short, "text": [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()], "visual": visual})
    return panels


def _recap(s, report):
    out = [{"value": _n(s["prompts"]), "you": "prompts"}]
    if s["hours"]:
        out.append({"value": f"{s['hours']['peak']:02d}:00", "you": "busiest hour"})
    if s["asks"]:
        out.append({"value": f"{s['asks']['unanswered']}%", "you": "questions left on read"})
    if s["verdict"]:
        out.append({"value": f"{s['verdict']['not_me']}%", "you": "of failures not on you"})
    if s["guess"]:
        out.append({"value": _n(s["guess"]["answer"]), "you": "sessions in one hour"})
    streak = (report.get("chronotype") or {}).get("longest_streak_days") or 0
    if streak >= 2:
        out.append({"value": _count(streak, "day"), "you": "longest streak"})
    out.append({"value": _n(s["days"]), "you": "active days"})
    return out[:4]


def _type_share(report, code):
    """ "About 1 in 9 of 140 runs", once there are enough to say it. Runs, not people: one person can send on several days."""
    comp = report.get("comparison") or {}
    n, count = comp.get("n") or 0, (comp.get("signs") or {}).get(code, 0)
    if n < MIN_PERCENTILES or not count:
        return None
    if count == 1:
        return f"The only one in {n:,} runs so far"
    return f"About 1 in {round(n / count)} of {n:,} runs" if n / count >= 1.5 else f"{round(100 * count / n)}% of {n:,} runs"


def _details(report, level, sampled):
    sess, charts, coh = report.get("session") or {}, report.get("charts") or {}, report.get("cohort") or {}
    comp = report.get("comparison") or {}
    live = comp if comp.get("n", 0) >= MIN_COHORT and comp.get("midpoints") else None
    excerpts = (sess.get("deep_sample") or {}).get("excerpts")
    if level == 1:
        privacy = "Counted on this computer." + (" Your numbers block (below) was sent to Praxos; nothing else was." if report.get("numbers_sent") else " Nothing was uploaded.")
    else:
        what = f"{excerpts} short excerpts" if excerpts else "parts of your sessions"
        privacy = f"Counted on this computer. Your own agent read {what}, so those went to its model provider. " + ("Praxos received only your numbers block (below)." if report.get("numbers_sent") else "Praxos received nothing.")
    trend = []
    for row in report.get("letter_trend") or []:
        cells = []
        for ax in ("HV", "BS", "AC", "FD"):
            p = row.get(ax)
            cells.append(None if p is None else f"{HABITS[ax[0] if p >= 0.5 else ax[1]][0]} {round(100 * max(p, 1 - p))}%")
        trend.append({"month": row["month"], "cells": cells})
    curve = [b for b in charts.get("concurrency_curve") or [] if (b.get("human_turns") or 0) >= 30]
    names = {"0": "One session", "1-2": "Two or three", "3+": "Four or more"}
    open_loops = report.get("verified_open_loops") or {}
    slipped = [{"when": r.get("age_display") or "", "what": r.get("summary") or "", "kind": "Open in git"} for r in (open_loops.get("items") or [])[:5]]
    slipped += [{"when": r.get("date_display") or "", "what": r.get("summary") or "", "kind": r.get("pattern_label") or ""} for r in (report.get("historical_receipts") or [])[:5] if sess.get("audit_depth") != "pass0_only"]  # counting alone cannot tell a loose end from a long pause
    return {
        "privacy": privacy,
        "offer": None if sampled or level == 3 else {"text": "A full deep pass adds your agents’ questions and whose fault things were. It reads 16 short excerpts and uses around 150k tokens of your own quota.", "prompt": "Run the full Horoscode deep pass."},
        "rules": [{"text": r["text"], "said": r["said"], "times": r.get("times")} for r in report.get("standing_rules") or [] if r.get("text") and r.get("said")][:6],
        "trend": trend if len(trend) >= 2 else [],
        "parallel": [{"label": names.get(b["bucket"], b["bucket"]), "pct": round(b["strain_pct"])} for b in curve] if len(curve) >= 2 else [],
        "slipped": slipped,
        "method": [x for x in (
            ["Prompts read", _n(sess.get("human_turns") or 0)],
            ["Agent replies", _n(sess.get("assistant_turns") or 0)],
            ["Dates", sess["date_range"]] if sess.get("date_range") else None,
            ["Cut-offs set from", _count(live["n"], "shared run", "shared runs")] if live else ["Cut-offs set from", _count(coh["cohort_n_engineers"], "person", "people")] if coh.get("cohort_n_engineers") else None,
        ) if x],
        "numbers": report.get("numbers") or report.get("telemetry") or {},
        "sent": bool(report.get("numbers_sent")),
    }


def build_story(report):
    sess, arch, m = report.get("session") or {}, report.get("archetype") or {}, report.get("metrics") or {}
    primary = arch.get("primary") or {}
    tid = primary["id"]
    spec = ARCHETYPES[tid]
    code, name = spec["code"], spec["name"]
    line, best_line, clash_line = TYPE_LINES[code]
    comp = spec["compatibility"]
    sampled = sess.get("audit_depth") == "sampled"

    next_door = None
    runner = ARCHETYPES.get((arch.get("runner_up") or {}).get("id"))
    if runner:
        diff = [c for c, mine in zip(runner["code"], code) if c != mine]
        if len(diff) == 1:
            end = "and that would be you." if runner["name"].startswith("The ") else "and you would be one."
            next_door = f"{runner['name']}. {FLIP[diff[0]]} {end}"

    ratio = m.get("assistant_to_human_char_ratio")
    s = {
        "name": _clean_name(report.get("person_name")),
        "id": tid, "type": name, "article": article(name), "code": code, "def": define(name, code), "line": line,
        "good_at": spec["superpower"], "next_door": next_door, "low_sample": bool(sess.get("low_sample_warning")),
        "prompts": int(sess.get("human_turns") or 0), "replies": int(sess.get("assistant_turns") or 0), "days": int(sess.get("active_days") or 0),
        "ratio": min(12, int(round(ratio))) if ratio and ratio >= 1.5 else None,
        "word": _word(report), "hours": _hours(report), "guess": _guess(report), "asks": _asks(report, sampled), "verdict": _verdict(report, sampled),
        "axes": _axes(report),
        "best": {"id": comp["best_match_id"], "name": ARCHETYPES[comp["best_match_id"]]["name"], "line": {"you": best_line}},
        "pairs": {t: pair_line(code, ARCHETYPES[t]["code"]) for t in ARCHETYPE_ORDER},
        "clash": {"id": comp["clash_with_id"], "name": ARCHETYPES[comp["clash_with_id"]]["name"], "line": {"you": clash_line}},
    }
    s["reading"] = _reading(report, s["verdict"])
    s["quote"] = next((p["visual"]["lines"][0] for p in s["reading"] or [] if p["visual"]["kind"] == "quote"), None)
    level = 3 if s["verdict"] or s["asks"] else 2 if s["reading"] else 1
    s["level"] = level
    s["recap"] = _recap(s, report)
    s["share"] = _type_share(report, code)
    s["share_code"] = report.get("share_code")
    s["tips"] = [{"id": b["id"], "title": TIPS[b["id"]][0], "idea": TIPS[b["id"]][1], "praxos": TIPS[b["id"]][2]} for b in report.get("praxos_bridge") or [] if b.get("id") in TIPS][:3]
    s["invite"] = DEEP_PROMPT
    s["details"] = _details(report, level, sampled)
    art = s["article"] + " " if s["article"] else ""
    s["caption"] = f"I’m {art}{name}. {line}\nWhat are you? {LINKS['run_command']}"
    names = {ARCHETYPES[t]["code"]: ARCHETYPES[t]["name"] for t in ARCHETYPE_ORDER}
    s["pair_cards"] = {t: pair_line_for_card(code, ARCHETYPES[t]["code"], names) for t in ARCHETYPE_ORDER}
    s["praxos_line"] = ("Your sessions run side by side and can’t see each other. " if code[0] == "H" else "") + (
        "Praxos is team messaging where chats, calls and AI sessions share one memory.")
    s["links"] = {"praxos": LINKS["praxos"], "shown": LINKS["run_command"], "product": LINKS["product_name"], "byline": LINKS["byline"]}

    present = {
        "word": s["word"], "hours": s["hours"], "guess": s["guess"], "asks": s["asks"], "verdict": s["verdict"],
        "reading": s["reading"], "invite": not s["reading"], "tips": s["tips"],
    }
    order = ("start", "prompts", "word", "hours", "guess", "asks", "verdict", "type", "why", "match", "reading", "invite", "tips", "share")
    s["scenes"] = [{"id": i, "name": SCENE_NAMES[i]} for i in order if present.get(i, True)]
    return s
