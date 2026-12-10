"""Multi-mode session audit ingestion, git open-loop verification, and seed cohort builder."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import glob
import json
import os
import re
import statistics
import subprocess
from zoneinfo import ZoneInfo

from .adapters import discover_sessions, get_tz, iter_rows, session_id
from .scoring import (
    build_roast_line,
    build_telemetry_payload,
    classify_archetype,
    compute_badges,
    compute_cohort_percentiles,
    score_dimensions,
)

DEFAULT_SEED_COHORT_PATH = os.path.join(os.path.dirname(__file__), "seed_cohort.json")

COMPACT_RE = re.compile(r"^\s*This session is being continued from a previous conversation", re.I)
INTER_SESSION_RE = re.compile(r"^\s*Another Claude session sent a message", re.I)
INJECTED_CHECK = re.compile(
    r"^\s*(<system-reminder|<task-notification|<local-command|<command-name|\[SYSTEM NOTIFICATION|"
    r"Another Claude session sent a message|This session is being continued from a previous conversation|"
    r"Caveat: The messages below|\[Request interrupted|Stop hook|<artifact-content-authored-by-others|"
    r"Base directory for this skill:|\[Image: original|## Context Usage|## Page contract|"
    r"\[Cross-session idle notice\]|\[Praxos inbox\]|\[Artifact comment)",
    re.I,
)
STRIP_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
LIST_LINE_RE = re.compile(r"^\s*(?:\d+[.)]|[-*]\s+\*\*)", re.M)
COMPOUND_HUMAN_RE = re.compile(r"\b(also|btw|one more|another thing)\b", re.I)
SOFT_ASK_RE = re.compile(r"\b(could you|would you|can you|if you could|would you mind)\b", re.I)
POLITE_RE = re.compile(r"\b(please|pls|plz|thank you|thanks|thx|sorry|apologies)\b", re.I)
TIC_WORDS = ("also", "ok", "why", "actually", "btw", "wait", "stop", "please", "thanks", "quick", "sorry")
TIC_PATTERNS = {w: re.compile(rf"\b{w}\b", re.I) for w in TIC_WORDS}
DAY_LABELS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
STATE_STRAIN_RE = re.compile(
    r"\b(status|where are we|what is this|explain|again|forgot|thought|already|confused|wait|why|wrong|stop|trouble|lost)\b",
    re.I,
)
SECRET_REDACT_RE = re.compile(
    r"(?:"
    r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{12,}"  # OpenAI / Anthropic / Stripe (sk-..., sk_live_...)
    r"|\b(?:whsec|npm|hf|r8|sbp|dapi|glpat|shpat|dop_v1|pypi)[-_][A-Za-z0-9_-]{12,}"  # other vendor prefixes
    r"|\bSG\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"  # SendGrid
    r"|\b\d{8,10}:AA[A-Za-z0-9_-]{30,}"  # Telegram bot
    r"|https://hooks\.slack\.com/services/[A-Za-z0-9/]+|https://discord(?:app)?\.com/api/webhooks/[A-Za-z0-9/_-]+"
    r"|(?<=://)[^/\s:@]*:[^@\s/]{3,}(?=@)"  # password in a URL or connection string"
    r"|\bgh[pousr]_[A-Za-z0-9]{12,}|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}"
    r"|\bAIza[0-9A-Za-z_-]{20,}|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bpx[a-z]{1,4}_[A-Za-z0-9_-]{6,}"  # Praxos tokens (pxhm_, pxag_, ...)
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}"  # JWT
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|(?i:bearer|basic)\s+[A-Za-z0-9._~+/=-]{16,}"
    # NAME=value, "name": "value", name: value, where the name mentions a key, secret, token or password
    r"|(?i:[A-Za-z0-9_.-]*(?:api[_-]?key|apikey|secret|token|passw(?:or)?d|pwd|accountkey|access[_-]?key|private[_-]?key|credential|sig)[A-Za-z0-9_-]*)[\"']?\s*[=:]\s*[\"']?[^\s\"',;&]{6,}"
    r"|(?i:(?:curl\s+(?:-\S+\s+)*-u|sshpass\s+-p)\s+)\S+"
    r"|\b[A-Za-z0-9_-]{48,}\b"  # any other very long opaque string
    r")"
)

GAP_BUCKET_ORDER = ["<5m", "5-30m", "30m-3h", "3h-12h", ">12h"]

DELEGATION_PLAIN_LABELS = {
    "founder_only": "Founder judgment",
    "missing_standing_policy": "Missing standing rule",
    "permission_theater_or_filler": "Permission theater",
    "agent_self_verifiable": "Agent self-checkable",
}

PATTERN_PLAIN_LABELS = {
    "abandoned_thread": "Abandoned thread",
    "no": "Unanswered ask",
    "deferred": "Deferred ask",
    "yes_partial": "Partial answer",
    "long_burst": "Long autonomous burst",
    "long_gap": "Multi-hour re-entry",
}


def load_seed_cohort(path=None):
    target = path or DEFAULT_SEED_COHORT_PATH
    if os.path.exists(target):
        with open(target, encoding="utf-8") as fh:
            return json.load(fh)
    return {"cohort_name": "Initial Praxos Seed Cohort", "n_sessions": 0, "n_engineers": 0, "distributions": {}}


def _sanitize_text(text, max_len=190):
    if not text:
        return ""
    cleaned = SECRET_REDACT_RE.sub("[redacted-token]", str(text))
    cleaned = re.sub(r"\s*(?:\bfrom\s+|\binside\s+)?\(?\bn=\d+\b\)?", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def _fmt_duration_s(sec):
    if sec is None:
        return "-"
    s = int(round(float(sec)))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    hours = s / 3600.0
    if hours < 48:
        return f"{hours:.1f}h"
    return f"{hours / 24.0:.1f}d"


def _fmt_ts_short(ts_local):
    if not ts_local:
        return "Earlier in session"
    # Expected ISO like 2026-10-12T17:23:09-03:00
    s = str(ts_local)
    if len(s) >= 16 and "T" in s:
        return f"{s[:10]} {s[11:16]}"
    return s[:16]


def _compute_nonclean_stats(td):
    """Return (count, wait_s_median, resurfaced_pct, options_ge_4_pct) across non-clean prompts."""
    if not isinstance(td, dict) or not td:
        return (0, None, None, None)
    nc = td.get("non_clean_all") or {}
    if int(nc.get("count") or 0) > 0:
        return (
            int(nc.get("count") or 0),
            nc.get("wait_s_median"),
            nc.get("resurfaced_pct"),
            nc.get("options_ge_4_pct"),
        )
    tot_c = 0
    wait_w = wait_n = 0.0
    res_w = res_n = 0.0
    opt_w = opt_n = 0.0
    for st_k in ("yes_partial", "deferred", "no"):
        row = td.get(st_k) or {}
        c = int(row.get("count") or 0)
        if c <= 0:
            continue
        tot_c += c
        if row.get("wait_s_median") is not None:
            wait_w += float(row["wait_s_median"]) * c
            wait_n += c
        if row.get("resurfaced_pct") is not None:
            res_w += float(row["resurfaced_pct"]) * c
            res_n += c
        if row.get("options_ge_4_pct") is not None:
            opt_w += float(row["options_ge_4_pct"]) * c
            opt_n += c
    if tot_c <= 0:
        return (0, None, None, None)
    return (
        tot_c,
        round(wait_w / wait_n) if wait_n > 0 else None,
        round(res_w / res_n, 1) if res_n > 0 else None,
        round(opt_w / opt_n, 1) if opt_n > 0 else None,
    )


def _extract_pass0_metrics(pass0, calibration=None, pass1=None):
    ov = pass0.get("overview", {}) or {}
    ch = pass0.get("chatter_and_bash_tax", {}) or {}
    hp = pass0.get("human_prompt_habits", {}) or {}
    cc = pass0.get("concurrency_load_30m", {}) or {}
    gap = pass0.get("gap_vs_preceding_assistant", {}) or {}
    bursts = pass0.get("assistant_burst_runs", []) or []
    long_gaps = pass0.get("long_gap_reentries", []) or []
    strain_hits = pass0.get("lexical_strain_hits", []) or []

    h_cnt = int(ov.get("human_count") or 0)
    a_cnt = int(ov.get("assistant_count") or 0)
    days = int(ov.get("active_local_days") or 0)
    inter_cnt = int(ov.get("inter_session_count") or 0)

    # Gap distribution
    gap_counts = {b: int((gap.get(b) or {}).get("count") or 0) for b in GAP_BUCKET_ORDER}
    gap_total = sum(gap_counts.values())
    if gap_total > 0:
        fast_cnt = gap_counts["<5m"] + gap_counts["5-30m"]
        lg_cnt = gap_counts["3h-12h"] + gap_counts[">12h"]
        fast_reply_pct = round(100.0 * fast_cnt / gap_total, 1)
        long_gap_pct = round(100.0 * lg_cnt / gap_total, 1)
    else:
        fast_reply_pct = None
        long_gap_pct = round(100.0 * len(long_gaps) / h_cnt, 1) if h_cnt > 0 else 0.0

    # Concurrency
    c0 = cc.get("0") or {}
    c12 = cc.get("1-2") or {}
    c3p = cc.get("3+") or {}
    c_tot = sum(int((cc.get(k) or {}).get("human_turns") or 0) for k in ("0", "1-2", "3+"))
    if c_tot > 0:
        c_multi = int(c12.get("human_turns") or 0) + int(c3p.get("human_turns") or 0)
        c_3_turns = int(c3p.get("human_turns") or 0)
        conc_multi_pct = round(100.0 * c_multi / c_tot, 1)
        conc_3plus_pct = round(100.0 * c_3_turns / c_tot, 1)
        s0 = c0.get("strain_pct")
        s3 = c3p.get("strain_pct")
        strain_3p_delta = round(float(s3) - float(s0), 1) if (s0 is not None and s3 is not None) else None
    else:
        conc_multi_pct = None
        conc_3plus_pct = None
        strain_3p_delta = None

    consec_cnt = hp.get("consecutive_human_turns")
    consec_pct = round(100.0 * float(consec_cnt) / h_cnt, 1) if (consec_cnt is not None and h_cnt > 0) else None
    strain_turns = len({x.get("n") for x in strain_hits if isinstance(x, dict) and x.get("n") is not None})
    if strain_turns == 0 and strain_hits:
        strain_turns = min(h_cnt, len(strain_hits))
    strain_pct = round(100.0 * strain_turns / h_cnt, 1) if h_cnt > 0 else 0.0

    burst_counts = sorted(
        int(b.get("count") or 0) for b in bursts if isinstance(b, dict) and b.get("count") is not None
    )
    b_max = max(burst_counts, default=0)
    p90_burst = burst_counts[min(len(burst_counts) - 1, int(0.9 * (len(burst_counts) - 1)))] if burst_counts else None
    bursts_per_100 = round(100.0 * len(bursts) / h_cnt, 1) if h_cnt > 0 else 0.0

    metrics = {
        "human_count": h_cnt,
        "assistant_count": a_cnt,
        "human_chars": int(ov.get("human_chars") or 0),
        "assistant_chars": int(ov.get("assistant_chars") or 0),
        "active_local_days": days,
        "paste_count": int(ov.get("paste_count") or 0),
        "compaction_count": int(ov.get("compaction_count") or 0),
        "inter_session_count": inter_cnt,
        "inter_session_per_100_human": round(100.0 * inter_cnt / h_cnt, 1) if h_cnt > 0 else 0.0,
        "assistant_to_human_ratio": float(ov.get("assistant_to_human_ratio") or (round(a_cnt / h_cnt, 2) if h_cnt else 0.0)),
        "assistant_to_human_char_ratio": float(ov.get("assistant_to_human_char_ratio") or 0.0),
        "compound_prompt_pct": hp.get("compound_prompt_pct"),
        "consecutive_human_pct": consec_pct,
        "zero_tool_assistant_pct": ch.get("zero_tool_assistant_pct"),
        "burst_runs_count": len(bursts),
        "burst_runs_per_100_human": bursts_per_100,
        "max_burst_run": b_max,
        "p90_burst_run": p90_burst,
        "concurrent_turn_pct": conc_multi_pct,
        "concurrent_3plus_pct": conc_3plus_pct,
        "strain_3plus_delta_pct": strain_3p_delta,
        "strain_pct": strain_pct,
        "fast_reply_pct": fast_reply_pct,
        "long_gap_pct": long_gap_pct,
    }

    # Merge Calibration metrics if available
    if calibration:
        tot_dedup = int(calibration.get("agent_prompts_turn_dedup_total") or 0)
        td = calibration.get("turn_dedup_by_status") or {}
        if tot_dedup > 0 and td:
            yc = td.get("yes_complete") or {}
            yp = td.get("yes_partial") or {}
            df = td.get("deferred") or {}
            no = td.get("no") or {}
            _, nc_wait, nc_resurf, nc_opt4 = _compute_nonclean_stats(td)
            metrics["agent_prompts_total"] = tot_dedup
            metrics["clean_1pass_count"] = int(yc.get("count") or 0)
            metrics["clean_1pass_pct"] = round(100.0 * int(yc.get("count") or 0) / tot_dedup, 1)
            metrics["partial_pct"] = round(100.0 * int(yp.get("count") or 0) / tot_dedup, 1)
            metrics["deferred_pct"] = round(100.0 * int(df.get("count") or 0) / tot_dedup, 1)
            metrics["unanswered_pct"] = round(100.0 * int(no.get("count") or 0) / tot_dedup, 1)
            metrics["wait_med_clean_s"] = yc.get("wait_s_median")
            metrics["wait_med_nonclean_s"] = nc_wait
            metrics["resurfaced_nonclean_pct"] = nc_resurf
            metrics["options_ge4_pct"] = nc_opt4

        sw = calibration.get("thread_switches") or {}
        sw_tot = int(sw.get("total_switches") or 0)
        if sw_tot > 0:
            prev_c = sw.get("prev_status_counts") or {}
            fate_c = sw.get("final_thread_fate_counts") or {}
            fin = int(prev_c.get("finished") or 0)
            mid_work = int(prev_c.get("unfinished_parked") or 0) + int(prev_c.get("unfinished_dropped") or 0)
            nr = int(fate_c.get("never_resumed_in_session") or 0)
            metrics["total_switches"] = sw_tot
            metrics["switches_per_100_human"] = round(100.0 * sw_tot / h_cnt, 1) if h_cnt > 0 else None
            metrics["never_resumed_count"] = nr
            metrics["never_resumed_pct"] = round(100.0 * nr / sw_tot, 1)
            metrics["finished_before_switch_pct"] = round(100.0 * fin / sw_tot, 1)
            metrics["mid_work_switch_pct"] = round(100.0 * mid_work / sw_tot, 1)
            metrics["resume_hours_median"] = sw.get("resume_hours_median")

        dc = calibration.get("delegation_class_counts") or {}
        dc_tot = sum(int(v or 0) for v in dc.values())
        if dc_tot > 0:
            metrics["permission_theater_pct"] = round(100.0 * int(dc.get("permission_theater_or_filler") or 0) / dc_tot, 1)
            metrics["missing_standing_policy_pct"] = round(100.0 * int(dc.get("missing_standing_policy") or 0) / dc_tot, 1)
            metrics["missing_standing_policy_count"] = int(dc.get("missing_standing_policy") or 0)

    return metrics


FRICTION_OWNER_SPECS = {
    "agent_intrinsic_error": {"label": "Agent error", "tone": "accent"},
    "platform_gap": {"label": "Platform & tool gap", "tone": "warn"},
    "missing_context_inbox_fixable": {"label": "Missing shared context", "tone": "ink"},
    "human_lapse": {"label": "Human lapse", "tone": "neg"},
    "teammate_or_external": {"label": "Teammate / external", "tone": "muted"},
}


def _extract_friction_attribution(pass2_items):
    """Aggregate Pass 2 lapse_owner & proven_cost attribution across one or more sessions."""
    if not isinstance(pass2_items, list) or not pass2_items:
        return [], {}
    owner_counts = Counter()
    total_coded = 0
    proven_cost = 0
    for it in pass2_items:
        if not isinstance(it, dict):
            continue
        total_coded += 1
        if it.get("cost_status") == "proven_cost":
            proven_cost += 1
        lo = it.get("lapse_owner")
        if lo in FRICTION_OWNER_SPECS:
            owner_counts[lo] += 1
    if total_coded <= 0 or not owner_counts:
        return [], {}
    owner_total = sum(owner_counts.values()) or total_coded
    rows = []
    for k, cnt in owner_counts.most_common():
        spec = FRICTION_OWNER_SPECS[k]
        rows.append(
            {
                "key": k,
                "label": spec["label"],
                "tone": spec["tone"],
                "count": cnt,
                "pct": round(100.0 * cnt / owner_total, 1),
            }
        )
    human_cnt = owner_counts.get("human_lapse", 0)
    summary = {
        "total_coded_findings": total_coded,
        "proven_cost_findings": proven_cost,
        "human_lapse_pct": round(100.0 * human_cnt / owner_total, 1),
    }
    return rows, summary


def _load_inbox_backtests(paths):
    """Aggregate one or more INBOX_BACKTEST_*.json files into a clean comparison summary."""
    docs = []
    for p in paths:
        if p and os.path.exists(p):
            try:
                d = _read_json(p)
                if isinstance(d, dict) and (d.get("combined_actionable") or d.get("rules")):
                    docs.append(d)
            except Exception:
                continue
    if not docs:
        return None

    tot_days = sum(int(d.get("active_local_days") or 0) for d in docs)
    tot_proven = sum(int(d.get("proven_cost_findings") or 0) for d in docs)
    comb_fires = 0
    comb_matched = 0
    base_fires = 0
    base_matched = 0
    rule_agg = {}

    for d in docs:
        ca = d.get("combined_actionable") or {}
        comb_fires += int(ca.get("total_fires") or 0)
        comb_matched += int(ca.get("matched_proven_cost") or 0)
        for r in (d.get("rules") or []):
            r_id = r.get("rule")
            if not r_id:
                continue
            if r_id == "BASELINE_naive_all_no":
                base_fires += int(r.get("total_fires") or 0)
                base_matched += int(r.get("matched_proven_cost") or 0)
            else:
                cur = rule_agg.setdefault(
                    r_id,
                    {"rule": r_id, "description": r.get("description") or r_id, "total_fires": 0, "matched_proven_cost": 0},
                )
                cur["total_fires"] += int(r.get("total_fires") or 0)
                cur["matched_proven_cost"] += int(r.get("matched_proven_cost") or 0)

    comb_prec = round(100.0 * comb_matched / comb_fires, 1) if comb_fires > 0 else 0.0
    base_prec = round(100.0 * base_matched / base_fires, 1) if base_fires > 0 else 0.0
    top_rules = []
    for r_id in ("rule_boundary_unfinished", "rule_overload_card", "rule_partial_followup", "rule_no_reply_gated"):
        if r_id in rule_agg and rule_agg[r_id]["total_fires"] > 0:
            row = rule_agg[r_id]
            top_rules.append(
                {
                    "rule": r_id,
                    "description": row["description"],
                    "total_fires": row["total_fires"],
                    "matched_proven_cost": row["matched_proven_cost"],
                    "est_precision_pct": round(100.0 * row["matched_proven_cost"] / row["total_fires"], 1),
                }
            )

    return {
        "sessions_count": len(docs),
        "active_local_days": tot_days,
        "proven_cost_findings": tot_proven,
        "combined_fires": comb_fires,
        "combined_matched": comb_matched,
        "combined_precision_pct": comb_prec,
        "fires_per_active_day": round(comb_fires / tot_days, 2) if tot_days > 0 else None,
        "baseline_fires": base_fires,
        "baseline_matched": base_matched,
        "baseline_precision_pct": base_prec,
        "precision_lift_pts": round(comb_prec - base_prec, 1),
        "top_rules": top_rules,
    }


def _build_charts_from_raw(pass0, calibration=None, pass1=None, friction_rows=None):
    charts = {}

    # 1. Daily activity series
    daily = (pass0.get("overview") or {}).get("daily_counts") or {}
    sorted_days = sorted(daily.items())
    if sorted_days:
        charts["daily_activity"] = {
            "labels": [d[5:] if len(d) >= 10 else d for d, _ in sorted_days],
            "iso_dates": [d for d, _ in sorted_days],
            "human": [int((v or {}).get("human") or 0) for _, v in sorted_days],
            "assistant": [int((v or {}).get("assistant") or 0) for _, v in sorted_days],
        }
    else:
        charts["daily_activity"] = {"labels": [], "iso_dates": [], "human": [], "assistant": []}

    # 2. Options cliff from pass1_stitched ledger
    options_cliff = []
    if pass1 and isinstance(pass1.get("ledger"), list):
        buckets = {"1": [0, 0], "2": [0, 0], "3": [0, 0], "4+": [0, 0]}
        for item in pass1["ledger"]:
            if not isinstance(item, dict):
                continue
            if item.get("item_type") not in ("agent_question", "agent_decision_proposal"):
                continue
            oc = item.get("options_count")
            if oc is None:
                continue
            try:
                oc_i = int(oc)
            except (TypeError, ValueError):
                continue
            key = "1" if oc_i <= 1 else ("2" if oc_i == 2 else ("3" if oc_i == 3 else "4+"))
            buckets[key][0] += 1
            if item.get("answered") == "yes_complete":
                buckets[key][1] += 1
        for k in ("1", "2", "3", "4+"):
            tot, clean = buckets[k]
            if tot > 0:
                options_cliff.append(
                    {
                        "label": f"{k} opt" if k == "1" else f"{k} opts",
                        "bucket": k,
                        "clean_pct": round(100.0 * clean / tot, 1),
                        "clean": clean,
                        "total": tot,
                    }
                )
    charts["options_cliff"] = options_cliff

    # 3. Concurrency curve (30m sibling window)
    cc = pass0.get("concurrency_load_30m") or {}
    conc_rows = []
    label_map = {"0": "Solo (0)", "1-2": "1-2 active", "3+": "3+ active"}
    for key in ("0", "1-2", "3+"):
        row = cc.get(key)
        if isinstance(row, dict) and int(row.get("human_turns") or 0) > 0:
            conc_rows.append(
                {
                    "bucket": key,
                    "label": label_map[key],
                    "human_turns": int(row.get("human_turns") or 0),
                    "median_gap_s": float(row.get("median_gap_s") or 0),
                    "long_gap_pct": float(row.get("long_gap_pct") or 0),
                    "strain_pct": float(row.get("strain_pct") or 0),
                }
            )
    charts["concurrency_curve"] = conc_rows

    # 4. Reply latency vs message size
    gap = pass0.get("gap_vs_preceding_assistant") or {}
    lat_rows = []
    for b in GAP_BUCKET_ORDER:
        row = gap.get(b)
        if isinstance(row, dict) and int(row.get("count") or 0) > 0:
            lat_rows.append(
                {
                    "label": b,
                    "count": int(row.get("count") or 0),
                    "median_prev_chars": int(row.get("median_prev_chars") or 0),
                    "mean_prev_list_lines": float(row.get("mean_prev_list_lines") or 0),
                }
            )
    charts["latency_vs_size"] = lat_rows

    # 5. Delegation mix
    del_rows = []
    if calibration and calibration.get("delegation_class_counts"):
        dc = calibration["delegation_class_counts"]
        for raw_k, plain in DELEGATION_PLAIN_LABELS.items():
            c = int(dc.get(raw_k) or 0)
            if c > 0:
                del_rows.append({"key": raw_k, "label": plain, "value": c})
        del_rows.sort(key=lambda r: -r["value"])
    charts["delegation_breakdown"] = del_rows
    charts["friction_attribution"] = list(friction_rows or [])

    return charts


def _plain_pass2_pattern(category):
    """Map internal Pass 2 category codes to plain-English UI labels."""
    c = (category or "").lower()
    if "reexplain" in c or "forgot" in c:
        return "Repeated preference"
    if "unverified" in c or "assumed" in c or "believed" in c:
        return "Assumed done"
    if "permission_theater" in c or "chatter" in c:
        return "Permission theater"
    if "inter_session" in c or "misroute" in c or "relay" in c:
        return "Cross-session relay"
    if "switch" in c or "abandon" in c or "drop" in c:
        return "Unfinished pivot"
    if "compound" in c or "tail" in c or "skip" in c:
        return "Skipped list tail"
    if "setup" in c or "hang" in c or "mcp" in c:
        return "Tool setup stall"
    return "Proven workflow leak"


def _extract_historical_receipts(pass0, calibration=None, pass1=None, pass2=None):
    """Extract chronological historical receipts from session artifacts (always marked Historical)."""
    receipts = []
    seen = set()

    # Source 0: Pass 2 deduped proven-cost findings
    if isinstance(pass2, list) and pass2:
        sev_rank = {"high": 3, "medium": 2, "low": 1}
        p2_candidates = []
        for item in pass2:
            if not isinstance(item, dict):
                continue
            if item.get("cost_status") != "proven_cost" or item.get("fp_noise_risk") == "high":
                continue
            sev = sev_rank.get(str(item.get("severity") or "").lower(), 1)
            inc = item.get("incubation_hours")
            try:
                inc_val = float(inc) if inc is not None else 0.0
            except (TypeError, ValueError):
                inc_val = 0.0
            p2_candidates.append((sev, inc_val, item))
        p2_candidates.sort(key=lambda t: (-t[0], -t[1]))
        for _, inc_val, item in p2_candidates[:14]:
            summary = _sanitize_text(item.get("missing_thing") or item.get("proposal_what"))
            if not summary or summary.lower() in seen:
                continue
            seen.add(summary.lower())
            detail = _sanitize_text(item.get("work_cost") or item.get("evidence_note"), 120)
            lag_display = f"{inc_val:.1f}h" if inc_val > 0 else "Proven cost"
            receipts.append(
                {
                    "id": f"rec-p2-{len(receipts) + 1}",
                    "ts_sort": str(item.get("ts_utc") or item.get("ts_local") or ""),
                    "date_display": _fmt_ts_short(item.get("ts_local")),
                    "pattern_label": _plain_pass2_pattern(item.get("category")),
                    "summary": summary,
                    "detail": detail,
                    "lag_display": lag_display,
                    "status": "historical",
                    "status_label": "Historical",
                }
            )

    # Source 1: Abandoned / unresumed switches from pass1_stitched
    if pass1 and isinstance(pass1.get("switches"), list):
        for sw in pass1["switches"]:
            if not isinstance(sw, dict):
                continue
            if sw.get("final_thread_fate") != "never_resumed_in_session":
                continue
            summary = _sanitize_text(sw.get("prev_open_work") or sw.get("previous_thread") or sw.get("human_quote"))
            if not summary or summary.lower() in seen:
                continue
            seen.add(summary.lower())
            receipts.append(
                {
                    "id": f"rec-sw-{len(receipts) + 1}",
                    "ts_sort": str(sw.get("ts_utc") or sw.get("ts_local") or ""),
                    "date_display": _fmt_ts_short(sw.get("ts_local")),
                    "pattern_label": PATTERN_PLAIN_LABELS["abandoned_thread"],
                    "summary": summary,
                    "detail": _sanitize_text(sw.get("new_thread"), 110),
                    "lag_display": "Never resumed",
                    "status": "historical",
                    "status_label": "Historical",
                }
            )

    # Source 2: Non-clean resurfaced asks from pass1_stitched ledger
    if pass1 and isinstance(pass1.get("ledger"), list):
        candidates = []
        for item in pass1["ledger"]:
            if not isinstance(item, dict):
                continue
            ans = item.get("answered")
            if ans not in ("no", "yes_partial", "deferred"):
                continue
            # Prefer high-impact items (resurfaced, 4+ options, or long wait)
            score = 0
            if item.get("resurfaced_or_contradicted"):
                score += 3
            if (item.get("options_count") or 0) >= 4:
                score += 2
            wait_s = item.get("wait_s") or 0
            if wait_s >= 3600:
                score += 2
            if ans == "no":
                score += 1
            candidates.append((score, wait_s, item))
        candidates.sort(key=lambda t: (-t[0], -(t[1] or 0)))
        for _, wait_s, item in candidates[:30]:
            summary = _sanitize_text(item.get("summary") or item.get("exact_quote"))
            if not summary or summary.lower() in seen:
                continue
            seen.add(summary.lower())
            ans = item.get("answered") or "no"
            opts = item.get("options_count")
            lag = _fmt_duration_s(wait_s) if wait_s else ("Deferred" if ans == "deferred" else "Skipped")
            detail = f"{opts} options presented" if opts and int(opts) >= 2 else "Turned past in stream"
            receipts.append(
                {
                    "id": f"rec-led-{len(receipts) + 1}",
                    "ts_sort": str(item.get("ts_utc") or item.get("ts_local") or ""),
                    "date_display": _fmt_ts_short(item.get("ts_local")),
                    "pattern_label": PATTERN_PLAIN_LABELS.get(ans, "Unresolved ask"),
                    "summary": summary,
                    "detail": detail,
                    "lag_display": lag,
                    "status": "historical",
                    "status_label": "Historical",
                }
            )

    # Source 3: Pass 0 fallback hotspots when Pass 1 isn't present
    if len(receipts) < 6:
        for lg in (pass0.get("long_gap_reentries") or [])[:8]:
            if not isinstance(lg, dict):
                continue
            summary = _sanitize_text(lg.get("human_preview") or lg.get("assistant_preview"))
            if not summary or summary.lower() in seen:
                continue
            seen.add(summary.lower())
            hrs = lg.get("gap_hours")
            lag = f"{hrs:.1f}h gap" if hrs is not None else "Long gap"
            receipts.append(
                {
                    "id": f"rec-lg-{len(receipts) + 1}",
                    "ts_sort": str(lg.get("ts_local") or ""),
                    "date_display": _fmt_ts_short(lg.get("ts_local")),
                    "pattern_label": PATTERN_PLAIN_LABELS["long_gap"],
                    "summary": summary,
                    "detail": f"Turn #{lg.get('n', '?')} re-entry after idle gap",
                    "lag_display": lag,
                    "status": "historical",
                    "status_label": "Historical",
                }
            )
        for b in sorted(
            (x for x in (pass0.get("assistant_burst_runs") or []) if isinstance(x, dict)),
            key=lambda x: -int(x.get("count") or 0),
        )[:6]:
            cnt = int(b.get("count") or 0)
            if cnt < 8:
                continue
            summary = f"{cnt} consecutive assistant turns ({int(b.get('total_chars') or 0):,} chars) without human check-in"
            if summary.lower() in seen:
                continue
            seen.add(summary.lower())
            receipts.append(
                {
                    "id": f"rec-br-{len(receipts) + 1}",
                    "ts_sort": str(b.get("ts_local_start") or ""),
                    "date_display": _fmt_ts_short(b.get("ts_local_start")),
                    "pattern_label": PATTERN_PLAIN_LABELS["long_burst"],
                    "summary": summary,
                    "detail": f"Turns #{b.get('n_start', '?')}-#{b.get('n_end', '?')}",
                    "lag_display": f"{cnt} msgs",
                    "status": "historical",
                    "status_label": "Historical",
                }
            )

    receipts.sort(key=lambda r: r.get("ts_sort") or "", reverse=True)
    return receipts[:24]


def _extract_standing_rules(calibration, primary_archetype):
    rules = []
    seen = set()
    if calibration and isinstance(calibration.get("standing_policy_candidates"), list):
        for item in calibration["standing_policy_candidates"]:
            if not isinstance(item, dict):
                continue
            pol = _sanitize_text(item.get("policy"), 240)
            if not pol:
                continue
            norm = re.sub(r"[^a-z0-9]+", " ", pol.lower()).strip()[:60]
            if norm in seen:
                continue
            seen.add(norm)
            rules.append(
                {
                    "id": f"rule-sess-{len(rules) + 1}",
                    "text": pol,
                    "source": "session_extracted",
                    "source_label": "Extracted from session",
                    "default_checked": len(rules) < 5,
                }
            )
            if len(rules) >= 10:
                break

    if len(rules) < 4:
        for text in primary_archetype.get("starter_rules", []):
            norm = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()[:60]
            if norm in seen:
                continue
            seen.add(norm)
            rules.append(
                {
                    "id": f"rule-arch-{len(rules) + 1}",
                    "text": text,
                    "source": "archetype_starter",
                    "source_label": f"{primary_archetype['name']} starter",
                    "default_checked": len(rules) < 5,
                }
            )
    return rules


def verify_git_open_loops(repo_path, lookback_days=7):
    """Verify genuinely live open loops (last ~7 days) using read-only git/gh commands."""
    if not repo_path or not os.path.isdir(repo_path):
        return {
            "state": "not_run",
            "repo_name": None,
            "lookback_days": lookback_days,
            "items": [],
        }

    repo_name = os.path.basename(os.path.abspath(repo_path))
    # Verify inside a git repository
    try:
        chk = subprocess.run(
            ["git", "-C", repo_path, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if chk.returncode != 0 or chk.stdout.strip() != "true":
            return {
                "state": "not_git_repo",
                "repo_name": repo_name,
                "lookback_days": lookback_days,
                "items": [],
            }
    except Exception:
        return {"state": "not_run", "repo_name": repo_name, "lookback_days": lookback_days, "items": []}

    items = []
    cutoff_ts = datetime.now(timezone.utc) - timedelta(days=lookback_days)

    # 1. Dirty working tree
    try:
        st = subprocess.run(
            ["git", "-C", repo_path, "status", "--porcelain"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if st.returncode == 0:
            lines = [ln for ln in st.stdout.splitlines() if ln.strip()]
            if lines:
                items.append(
                    {
                        "id": "open-wt",
                        "source": "Git working tree",
                        "age_display": "Current",
                        "summary": f"{len(lines)} uncommitted local change(s) in {repo_name}",
                        "ref": lines[0].strip()[:80],
                    }
                )
    except Exception:
        pass

    # 2. Recent unmerged branches (last 7 days)
    try:
        br = subprocess.run(
            [
                "git",
                "-C",
                repo_path,
                "for-each-ref",
                "--no-merged=HEAD",
                "--sort=-committerdate",
                "--format=%(refname:short)|%(committerdate:unix)|%(committerdate:relative)|%(subject)",
                "refs/heads",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if br.returncode == 0:
            for ln in br.stdout.splitlines():
                parts = ln.split("|", 3)
                if len(parts) < 4:
                    continue
                bname, unix_s, rel_age, subj = parts
                try:
                    dt = datetime.fromtimestamp(int(unix_s), tz=timezone.utc)
                except ValueError:
                    continue
                if dt >= cutoff_ts:
                    items.append(
                        {
                            "id": f"open-br-{len(items) + 1}",
                            "source": "Unmerged branch",
                            "age_display": rel_age,
                            "summary": _sanitize_text(f"{bname}: {subj}", 140),
                            "ref": bname,
                        }
                    )
                    if len(items) >= 8:
                        break
    except Exception:
        pass

    # 3. Git stash within 7 days
    try:
        sl = subprocess.run(
            ["git", "-C", repo_path, "stash", "list", "--format=%gd|%ct|%cr|%gs"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if sl.returncode == 0:
            for ln in sl.stdout.splitlines():
                parts = ln.split("|", 3)
                if len(parts) < 4:
                    continue
                ref, unix_s, rel_age, msg = parts
                try:
                    dt = datetime.fromtimestamp(int(unix_s), tz=timezone.utc)
                except ValueError:
                    continue
                if dt >= cutoff_ts:
                    items.append(
                        {
                            "id": f"open-stash-{len(items) + 1}",
                            "source": "Git stash",
                            "age_display": rel_age,
                            "summary": _sanitize_text(msg, 140),
                            "ref": ref,
                        }
                    )
    except Exception:
        pass

    # 4. Optional open PRs via gh (strict 3s timeout, silent on auth missing)
    try:
        pr = subprocess.run(
            ["gh", "pr", "list", "--author", "@me", "--state", "open", "--limit", "5", "--json", "number,title,updatedAt"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=3,
        )
        if pr.returncode == 0 and pr.stdout.strip().startswith("["):
            for p in json.loads(pr.stdout):
                items.append(
                    {
                        "id": f"open-pr-{p.get('number')}",
                        "source": "Open PR",
                        "age_display": str(p.get("updatedAt") or "")[:10],
                        "summary": _sanitize_text(f"#{p.get('number')} {p.get('title')}", 140),
                        "ref": f"PR #{p.get('number')}",
                    }
                )
    except Exception:
        pass

    return {
        "state": "verified_open" if items else "verified_clean",
        "repo_name": repo_name,
        "lookback_days": lookback_days,
        "items": items[:12],
    }


def _init_trace_locals():
    return {
        "heatmap": [[0] * 24 for _ in range(7)],
        "local_days": set(),
        "tic_counts": Counter(),
        "prompt_lens": [],
        "non_paste_count": 0,
        "polite_turns": 0,
        "soft_turns": 0,
        "soft_phrases": Counter(),
    }


def _update_trace_locals(loc, ts_local, txt, is_paste=False):
    if ts_local:
        ts_str = str(ts_local)
        if len(ts_str) >= 10:
            loc["local_days"].add(ts_str[:10])
        if len(ts_str) >= 13 and "T" in ts_str:
            try:
                dt = datetime.fromisoformat(ts_str[:19])
                loc["heatmap"][dt.weekday()][dt.hour] += 1
            except ValueError:
                pass
    if txt and not is_paste and len(txt) < 2000:
        clean_t = txt.strip()
        if clean_t:
            loc["non_paste_count"] += 1
            loc["prompt_lens"].append(len(clean_t))
            if POLITE_RE.search(clean_t):
                loc["polite_turns"] += 1
            soft = SOFT_ASK_RE.findall(clean_t)
            if soft:
                loc["soft_turns"] += 1
                loc["soft_phrases"].update(s.lower() for s in soft)
            for w, pat in TIC_PATTERNS.items():
                hits = len(pat.findall(clean_t))
                if hits:
                    loc["tic_counts"][w] += hits


def _compute_prompt_fingerprint_and_chronotype(session_traces, metrics, charts):
    """Aggregate strictly local verbal habits and 7x24 local-hour chronotype heatmap."""
    heatmap = [[0] * 24 for _ in range(7)]
    local_days = set((charts.get("daily_activity") or {}).get("iso_dates") or [])
    tic_counts = Counter()
    prompt_lens = []
    non_paste_cnt = 0
    polite_cnt = 0
    soft_cnt = 0
    soft_phrases = Counter()

    for t in session_traces or []:
        hm = t.get("heatmap")
        if hm and len(hm) == 7:
            for d in range(7):
                row = hm[d]
                for h in range(24):
                    heatmap[d][h] += int(row[h] or 0)
        for day_str in (t.get("local_days") or []):
            local_days.add(day_str)
        for w, c in (t.get("tic_counts") or {}).items():
            tic_counts[w] += int(c or 0)
        prompt_lens.extend(t.get("prompt_lens") or [])
        non_paste_cnt += int(t.get("non_paste_count") or 0)
        polite_cnt += int(t.get("polite_turns") or 0)
        soft_cnt += int(t.get("soft_turns") or 0)
        soft_phrases.update(t.get("soft_phrases") or {})

    if non_paste_cnt > 0:
        pol_pct = round(100.0 * polite_cnt / non_paste_cnt, 1)
        if pol_pct < 5.0:
            pol_label = "Zero-Fluff Commander"
        elif pol_pct < 15.0:
            pol_label = "Crisp Collaborator"
        else:
            pol_label = "Polite Overlord"
    else:
        pol_pct = None
        pol_label = "Not measured"

    top_tics = [
        {"word": w, "count": int(c)}
        for w, c in sorted(tic_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        if c > 0
    ][:5]
    a_chars = float(metrics.get("assistant_chars") or 0.0)
    novels = round(a_chars / 300000.0, 1)
    med_chars = int(round(statistics.median(prompt_lens))) if prompt_lens else None

    fingerprint = {
        "has_text_signals": non_paste_cnt > 0,
        "politeness_pct": pol_pct,
        "politeness_label": pol_label,
        "soft_ask_pct": round(100.0 * soft_cnt / non_paste_cnt, 1) if non_paste_cnt > 0 else None,
        "soft_ask_phrase": soft_phrases.most_common(1)[0][0] if soft_phrases else None,
        "top_tics": top_tics,
        "median_prompt_chars": med_chars,
        "novels_equivalent": novels,
        "compactions_survived": int(metrics.get("compaction_count") or 0),
    }

    total_heat = sum(sum(r) for r in heatmap)
    max_cell = max((max(r) for r in heatmap), default=0)
    sorted_dates = []
    for ds in sorted(local_days):
        try:
            sorted_dates.append(datetime.strptime(ds[:10], "%Y-%m-%d").date())
        except ValueError:
            pass
    longest_streak = 0
    cur_streak = 0
    prev_d = None
    for d in sorted(set(sorted_dates)):
        if prev_d and (d - prev_d).days == 1:
            cur_streak += 1
        else:
            cur_streak = 1
        if cur_streak > longest_streak:
            longest_streak = cur_streak
        prev_d = d
    if longest_streak == 0 and metrics.get("active_local_days"):
        longest_streak = 1

    if total_heat > 0:
        night_hours = (22, 23, 0, 1, 2, 3, 4)
        morning_hours = (5, 6, 7, 8, 9, 10)
        night_cnt = sum(heatmap[d][h] for d in range(7) for h in night_hours)
        morn_cnt = sum(heatmap[d][h] for d in range(7) for h in morning_hours)
        night_pct = round(100.0 * night_cnt / total_heat, 1)
        morn_pct = round(100.0 * morn_cnt / total_heat, 1)
        hour_sums = [sum(heatmap[d][h] for d in range(7)) for h in range(24)]
        peak_h = max(range(24), key=lambda h: (hour_sums[h], -h))
        day_sums = [sum(heatmap[d]) for d in range(7)]
        peak_d = max(range(7), key=lambda d: (day_sums[d], -d))
        if night_pct >= 25.0:
            ch_label = "Midnight Architect"
        elif night_pct >= 15.0:
            ch_label = "Night Owl"
        elif morn_pct >= 30.0:
            ch_label = "Early Riser"
        else:
            ch_label = "Daylight Builder"
        chronotype = {
            "has_heatmap": True,
            "heatmap": heatmap,
            "max_cell": max_cell,
            "night_pct": night_pct,
            "morning_pct": morn_pct,
            "peak_hour": peak_h,
            "peak_hour_label": f"{peak_h:02d}:00",
            "peak_day_label": DAY_LABELS[peak_d],
            "longest_streak_days": longest_streak,
            "label": ch_label,
        }
    else:
        chronotype = {
            "has_heatmap": False,
            "heatmap": heatmap,
            "max_cell": 0,
            "night_pct": None,
            "morning_pct": None,
            "peak_hour": None,
            "peak_hour_label": "-",
            "peak_day_label": "-",
            "longest_streak_days": longest_streak,
            "label": "Pass 0 timing unavailable",
        }
    return fingerprint, chronotype


def _load_filtered_trace(run_dir, sid, pass0=None):
    """Extract timestamp, gap, span, tool delegation, and local prompt/hour trace from filtered/<sid>.jsonl."""
    fpath = os.path.join(run_dir, "filtered", f"{sid}.jsonl")
    ov = (pass0 or {}).get("overview") or {}
    label = ov.get("label") or sid
    active_days = int(ov.get("active_local_days") or 0)
    inter_cnt = int(ov.get("inter_session_count") or 0)
    strain_ns = {
        x.get("n")
        for x in ((pass0 or {}).get("lexical_strain_hits") or [])
        if isinstance(x, dict) and x.get("n") is not None
    }

    send_calls = 0
    sub_calls = 0
    ts_list = []
    gap_list = []
    day_set = set()
    human_events = []  # (epoch, gap_s_or_none, is_strain)
    loc = _init_trace_locals()

    if os.path.exists(fpath):
        with open(fpath, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                who = r.get("who")
                if who == "human":
                    ep = _parse_epoch(r.get("ts"))
                    gs = r.get("gap_s")
                    try:
                        gs_f = float(gs) if gs is not None and float(gs) >= 0 else None
                    except (TypeError, ValueError):
                        gs_f = None
                    if gs_f is not None:
                        gap_list.append(gs_f)
                    if r.get("ts_local"):
                        day_set.add(str(r["ts_local"])[:10])
                    n_val = r.get("n")
                    txt = r.get("text") or ""
                    _update_trace_locals(loc, r.get("ts_local"), txt, is_paste=bool(r.get("is_paste")))
                    is_st = (n_val in strain_ns) if n_val is not None else bool(STATE_STRAIN_RE.search(txt))
                    if ep is not None:
                        ts_list.append(ep)
                        human_events.append((ep, gs_f, is_st))
                elif who == "assistant":
                    tools = r.get("tools")
                    if isinstance(tools, dict):
                        send_calls += int(tools.get("SendMessage") or 0)
                        for tk in ("SendMessage", "Agent", "Task", "mcp__praxos__praxos_post_message"):
                            sub_calls += int(tools.get(tk) or 0)
                    elif isinstance(tools, list):
                        for tk in tools:
                            if tk == "SendMessage":
                                send_calls += 1
                            if tk in ("SendMessage", "Agent", "Task", "mcp__praxos__praxos_post_message"):
                                sub_calls += 1

    if send_calls == 0 and pass0:
        for pair in ((pass0.get("tool_summary") or {}).get("top_15_tools") or []):
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                tk, cnt = pair[0], int(pair[1] or 0)
                if tk == "SendMessage":
                    send_calls += cnt
                if tk in ("SendMessage", "Agent", "Task", "mcp__praxos__praxos_post_message"):
                    sub_calls += cnt

    ts_list.sort()
    span_days = max(1, round((ts_list[-1] - ts_list[0]) / 86400.0) + 1) if len(ts_list) >= 2 else (active_days or 1)
    h_cnt = int(ov.get("human_count") or len(human_events))
    return {
        "sid": sid,
        "sid8": sid[:8],
        "label": label,
        "human_turns": h_cnt,
        "active_days": active_days or len(day_set) or 1,
        "span_days": span_days,
        "inter_session_count": inter_cnt,
        "send_message_calls": send_calls,
        "subagent_calls": sub_calls,
        "human_epochs": ts_list,
        "human_events": human_events,
        "gap_seconds": gap_list,
        "heatmap": loc["heatmap"],
        "local_days": sorted(loc["local_days"] | day_set),
        "tic_counts": dict(loc["tic_counts"]),
        "prompt_lens": loc["prompt_lens"],
        "non_paste_count": loc["non_paste_count"],
        "polite_turns": loc["polite_turns"],
        "soft_turns": loc["soft_turns"],
        "soft_phrases": dict(loc["soft_phrases"]),
    }


def _collect_run_sibling_epochs(run_dir, exclude_sid=None):
    """Collect human epoch lists across sibling sessions inside the same run_dir/filtered/."""
    out = {}
    fdir = os.path.join(run_dir, "filtered")
    if not os.path.isdir(fdir):
        return out
    for fp in sorted(glob.glob(os.path.join(fdir, "*.jsonl"))):
        sid = os.path.splitext(os.path.basename(fp))[0]
        if exclude_sid and sid == exclude_sid:
            continue
        eps = []
        with open(fp, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("who") == "human" and r.get("ts"):
                    ep = _parse_epoch(r["ts"])
                    if ep is not None:
                        eps.append(ep)
        if eps:
            eps.sort()
            out[sid[:8]] = eps
    return out


def _compute_multitasking_profile(session_traces, sibling_epochs=None, fallback_metrics=None):
    """Compute 1 / 2 / 3-4 / 5+ session concurrency, peak active in 1h, median gap, top sessions, and style."""
    traces = [t for t in (session_traces or []) if t.get("human_turns", 0) > 0]
    epoch_map = {}
    for k, v in (sibling_epochs or {}).items():
        if v:
            epoch_map[k[:8]] = sorted(v)
    for t in traces:
        if t.get("human_epochs"):
            epoch_map[t["sid8"]] = sorted(t["human_epochs"])

    b1 = b2 = b34 = b5p = 0
    peak_1h = 1
    conc_buckets = {"0": [], "1-2": [], "3+": []}
    all_gaps = []
    tot_send = 0
    tot_sub = 0
    tot_inter = 0

    for t in traces:
        tot_send += int(t.get("send_message_calls") or 0)
        tot_sub += int(t.get("subagent_calls") or 0)
        tot_inter += int(t.get("inter_session_count") or 0)
        all_gaps.extend(t.get("gap_seconds") or [])
        events = t.get("human_events") or [(ep, None, False) for ep in (t.get("human_epochs") or [])]
        sid8 = t["sid8"]
        for ep, gs, is_st in events:
            lo, hi = ep - 1800.0, ep + 1800.0
            sibs = 0
            for osid8, oeps in epoch_map.items():
                if osid8 == sid8:
                    continue
                idx = bisect_left(oeps, lo)
                if idx < len(oeps) and oeps[idx] <= hi:
                    sibs += 1
            tot_sim = 1 + sibs
            if tot_sim == 1:
                b1 += 1
            elif tot_sim == 2:
                b2 += 1
            elif tot_sim <= 4:
                b34 += 1
            else:
                b5p += 1
            if tot_sim > peak_1h:
                peak_1h = tot_sim
            cbk = "0" if sibs == 0 else ("1-2" if sibs <= 2 else "3+")
            conc_buckets[cbk].append((gs, is_st))

    tot_pts = b1 + b2 + b34 + b5p
    conc_rows = []
    if tot_pts > 0:
        solo_1_pct = round(100.0 * b1 / tot_pts, 1)
        conc_2_pct = round(100.0 * b2 / tot_pts, 1)
        conc_3_4_pct = round(100.0 * b34 / tot_pts, 1)
        conc_5plus_pct = round(100.0 * b5p / tot_pts, 1)
        conc_turn_pct = round(100.0 * (tot_pts - b1) / tot_pts, 1)
        conc_3plus_pct = round(conc_3_4_pct + conc_5plus_pct, 1)
        has_measured = len(epoch_map) >= 2 or tot_sim_nonzero(sibling_epochs, traces)
        label_map = {"0": "Solo (0)", "1-2": "1-2 active", "3+": "3+ active"}
        for key in ("0", "1-2", "3+"):
            blist = conc_buckets[key]
            if not blist:
                continue
            gaps_b = [g for g, _ in blist if g is not None]
            lg_b = sum(1 for g in gaps_b if g >= 10800.0)
            st_b = sum(1 for _, st in blist if st)
            conc_rows.append(
                {
                    "bucket": key,
                    "label": label_map[key],
                    "human_turns": len(blist),
                    "median_gap_s": round(statistics.median(gaps_b)) if gaps_b else 0,
                    "long_gap_pct": round(100.0 * lg_b / len(blist), 1),
                    "strain_pct": round(100.0 * st_b / len(blist), 1),
                }
            )
    else:
        fm = fallback_metrics or {}
        c_turn = fm.get("concurrent_turn_pct")
        c_3p = fm.get("concurrent_3plus_pct")
        has_measured = c_turn is not None
        if c_turn is not None:
            solo_1_pct = round(max(0.0, 100.0 - float(c_turn)), 1)
            c3 = float(c_3p or 0.0)
            conc_2_pct = round(max(0.0, float(c_turn) - c3), 1)
            conc_3_4_pct = round(c3 * 0.78 if c3 >= 12.0 else c3, 1)
            conc_5plus_pct = round(max(0.0, c3 - conc_3_4_pct), 1)
            conc_turn_pct = round(float(c_turn), 1)
            conc_3plus_pct = round(c3, 1)
            peak_1h = 5 if conc_5plus_pct > 0 else (3 if c3 > 0 else (2 if conc_2_pct > 0 else 1))
        else:
            solo_1_pct = conc_2_pct = conc_3_4_pct = conc_5plus_pct = None
            conc_turn_pct = conc_3plus_pct = None
        tot_inter = int(fm.get("inter_session_count") or 0)

    fb_gap = (fallback_metrics or {}).get("median_reply_gap_s")
    med_gap_s = round(statistics.median(all_gaps)) if all_gaps else (
        int(round(float(fb_gap))) if fb_gap is not None else None
    )

    sorted_traces = sorted(traces, key=lambda x: -int(x.get("human_turns") or 0))
    top_sessions = [
        {
            "sid": t["sid"],
            "label": t["label"],
            "human_turns": t["human_turns"],
            "span_days": t["span_days"],
            "active_days": t["active_days"],
            "inter_session_count": t["inter_session_count"],
            "send_message_calls": t["send_message_calls"],
        }
        for t in sorted_traces[:5]
    ]
    if top_sessions:
        longest = {
            "sid": top_sessions[0]["sid"],
            "label": top_sessions[0]["label"],
            "human_turns": top_sessions[0]["human_turns"],
            "span_days": top_sessions[0]["span_days"],
            "active_days": top_sessions[0]["active_days"],
        }
    else:
        fm = fallback_metrics or {}
        longest = {
            "sid": "session",
            "label": "Primary session",
            "human_turns": int(fm.get("human_count") or 0),
            "span_days": int(fm.get("active_local_days") or 1),
            "active_days": int(fm.get("active_local_days") or 1),
        }

    # Classify parallelism style
    if solo_1_pct is None:
        style = "Single-session audit"
        style_detail = (
            f"{tot_inter} inter-session relays (run with --claude-dir for concurrency overlay)"
            if tot_inter > 0
            else "Pass --claude-dir or multiple session files to measure parallel window overlap"
        )
    elif conc_3plus_pct >= 20.0 or peak_1h >= 5:
        style = "Horizontal"
        style_detail = f"{conc_3plus_pct:.1f}% turns at 3+ concurrent tabs (peak {peak_1h} distinct in 1h)"
    elif solo_1_pct >= 50.0 and (tot_send >= 50 or tot_inter >= 50 or tot_sub >= 100):
        style = "Vertical"
        parts = []
        if tot_send > 0:
            parts.append(f"{tot_send} SendMessage")
        if tot_inter > 0:
            parts.append(f"{tot_inter} inter-session relays")
        if not parts and tot_sub > 0:
            parts.append(f"{tot_sub} subagent calls")
        style_detail = f"1 main tab {solo_1_pct:.1f}% of turns + " + " / ".join(parts)
    elif conc_turn_pct is not None and conc_turn_pct >= 35.0 and (tot_send >= 30 or tot_inter >= 30):
        style = "Hybrid"
        style_detail = f"{conc_turn_pct:.1f}% concurrent tabs + {tot_send or tot_inter} agent relays"
    else:
        style = "Sequential"
        style_detail = f"1 session at a time {solo_1_pct:.1f}% of turns (peak {peak_1h} in 1h)"

    return {
        "has_measured_concurrency": bool(has_measured),
        "solo_1_pct": solo_1_pct,
        "conc_2_pct": conc_2_pct,
        "conc_3_4_pct": conc_3_4_pct,
        "conc_5plus_pct": conc_5plus_pct,
        "concurrent_turn_pct": conc_turn_pct,
        "concurrent_3plus_pct": conc_3plus_pct,
        "peak_distinct_1h": peak_1h if solo_1_pct is not None else None,
        "median_reply_gap_s": med_gap_s,
        "longest_session": longest,
        "top_sessions": top_sessions,
        "sessions_measured": len(traces) or 1,
        "send_message_calls": tot_send,
        "subagent_calls": tot_sub,
        "inter_session_count": tot_inter,
        "parallelism_style": style,
        "parallelism_detail": style_detail,
    }, conc_rows


def tot_sim_nonzero(sibling_epochs, traces):
    return bool(sibling_epochs) or len([t for t in traces if t.get("human_epochs")]) >= 2


def _assemble_report(
    session_id,
    session_label,
    metrics,
    charts,
    historical_receipts,
    calibration=None,
    seed_cohort_path=None,
    verify_git=None,
    inbox_backtest=None,
    multitasking=None,
    session_traces=None,
    facets=None,
):
    scored = score_dimensions(metrics)
    seed_cohort = load_seed_cohort(seed_cohort_path)
    cohort_info = compute_cohort_percentiles(scored, seed_cohort)
    if multitasking is None:
        multitasking, _ = _compute_multitasking_profile([], fallback_metrics=metrics)
    arch_result = classify_archetype(scored, metrics, multitasking=multitasking, facets=(facets or {}).get("axes"))
    telemetry = build_telemetry_payload(metrics, arch_result["primary"]["id"])
    standing_rules = _extract_standing_rules(calibration, arch_result["primary"])
    open_check = verify_git_open_loops(verify_git) if verify_git else {
        "state": "not_run",
        "repo_name": None,
        "lookback_days": 7,
        "items": [],
    }
    fingerprint, chronotype = _compute_prompt_fingerprint_and_chronotype(session_traces, metrics, charts)
    badges = compute_badges(metrics, multitasking, fingerprint, chronotype)
    roast_info = build_roast_line(
        arch_result["primary"]["id"],
        arch_result["builder_code"],
        metrics,
        multitasking,
        fingerprint,
        chronotype,
    )

    h_cnt = int(metrics.get("human_count") or 0)
    a_cnt = int(metrics.get("assistant_count") or 0)
    days = int(metrics.get("active_local_days") or 0)
    date_range = None
    iso_dates = (charts.get("daily_activity") or {}).get("iso_dates") or []
    if iso_dates:
        date_range = f"{iso_dates[0]} to {iso_dates[-1]}"

    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "session": {
            "id": str(session_id),
            "label": str(session_label),
            "human_turns": h_cnt,
            "assistant_turns": a_cnt,
            "total_turns": h_cnt + a_cnt,
            "active_days": days,
            "date_range": date_range or "Single session",
            "audit_depth": scored["audit_depth"],
            "low_sample_warning": scored["low_sample_warning"],
        },
        "scores": scored,
        "cohort": cohort_info,
        "archetype": arch_result,
        "metrics": metrics,
        "charts": charts,
        "multitasking": multitasking,
        "prompt_fingerprint": fingerprint,
        "chronotype": chronotype,
        "fun_addon": {
            "badges": badges,
            "roast_line": roast_info["roast_line"],
            "clean_caption": roast_info["clean_caption"],
        },
        "historical_receipts": historical_receipts,
        "verified_open_loops": open_check,
        "standing_rules": standing_rules,
        "inbox_backtest": inbox_backtest,
        "telemetry": telemetry,
        "letter_trend": (facets or {}).get("trend") or [],
        "facet_values": (facets or {}).get("values") or {},
        "facet_raw": (facets or {}).get("raw") or {},
    }


def _pick_session_file(files, sid=None):
    if not files:
        return None
    if sid:
        for f in sorted(files):
            if sid in os.path.basename(f):
                return f
    return sorted(files)[0]


def _read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_run_dir(run_dir, sid=None, seed_cohort_path=None, verify_git=None, claude_dir=None):
    """Ingest a transcript-study run directory (pass0 + optional calibration + pass1/pass2)."""
    run_dir = os.path.abspath(run_dir)
    pass0_files = glob.glob(os.path.join(run_dir, "pass0", "*.json"))
    p0_path = _pick_session_file(pass0_files, sid)
    if not p0_path:
        raise FileNotFoundError(f"No pass0/*.json found under {run_dir}")

    inferred_sid = sid or os.path.splitext(os.path.basename(p0_path))[0]
    pass0 = _read_json(p0_path)

    cal_path = _pick_session_file(glob.glob(os.path.join(run_dir, "calibration_*.json")), inferred_sid)
    calibration = _read_json(cal_path) if cal_path else None

    p1_path = _pick_session_file(glob.glob(os.path.join(run_dir, "pass1_stitched_*.json")), inferred_sid)
    pass1 = _read_json(p1_path) if p1_path else None

    p2_path = _pick_session_file(glob.glob(os.path.join(run_dir, "pass2_dedup_*.json")), inferred_sid)
    pass2 = _read_json(p2_path) if p2_path else None

    ib_path = _pick_session_file(glob.glob(os.path.join(run_dir, "INBOX_BACKTEST_*.json")), inferred_sid)
    if not ib_path:
        standalone_ib = os.path.join(run_dir, "INBOX_BACKTEST.json")
        if os.path.exists(standalone_ib):
            ib_path = standalone_ib
    inbox_backtest = _load_inbox_backtests([ib_path] if ib_path else [])

    label = (pass0.get("overview") or {}).get("label") or inferred_sid
    metrics = _extract_pass0_metrics(pass0, calibration, pass1)
    friction_rows, friction_summary = _extract_friction_attribution(pass2)
    metrics.update(friction_summary)
    charts = _build_charts_from_raw(pass0, calibration, pass1, friction_rows=friction_rows)
    receipts = _extract_historical_receipts(pass0, calibration, pass1, pass2)

    trace = _load_filtered_trace(run_dir, inferred_sid, pass0)
    sibs = _collect_run_sibling_epochs(run_dir, exclude_sid=inferred_sid)
    if claude_dir:
        sibs.update(_build_sibling_epochs(claude_dir, {inferred_sid[:8]}))
    multitasking, conc_rows = _compute_multitasking_profile([trace], sibling_epochs=sibs, fallback_metrics=metrics)
    if metrics.get("concurrent_turn_pct") is None and multitasking.get("has_measured_concurrency"):
        metrics["concurrent_turn_pct"] = multitasking["concurrent_turn_pct"]
        metrics["concurrent_3plus_pct"] = multitasking["concurrent_3plus_pct"]
    if not charts.get("concurrency_curve") and len(conc_rows) >= 2 and multitasking.get("has_measured_concurrency"):
        charts["concurrency_curve"] = conc_rows

    return _assemble_report(
        session_id=inferred_sid,
        session_label=label,
        metrics=metrics,
        charts=charts,
        historical_receipts=receipts,
        calibration=calibration,
        seed_cohort_path=seed_cohort_path,
        verify_git=verify_git,
        inbox_backtest=inbox_backtest,
        multitasking=multitasking,
        session_traces=[trace],
    )


def load_multi_run_dirs(run_specs, label=None, seed_cohort_path=None, verify_git=None, claude_dir=None, facet_paths=None, tz_name="UTC"):
    """Aggregate multiple run directories (or <run_dir>:<sid> specs) into one combined rollup report."""
    session_bundles = []
    ib_paths = []
    session_traces = []
    run_sibs = {}
    seen_rdirs = set()
    for spec in run_specs:
        if ":" in spec and not os.path.isdir(spec):
            rdir, sid_filter = spec.rsplit(":", 1)
        else:
            rdir, sid_filter = spec, None
        rdir = os.path.abspath(rdir)
        if rdir not in seen_rdirs:
            seen_rdirs.add(rdir)
            run_sibs.update(_collect_run_sibling_epochs(rdir))
        pass0_files = sorted(glob.glob(os.path.join(rdir, "pass0", "*.json")))
        if sid_filter:
            pass0_files = [f for f in pass0_files if sid_filter in os.path.basename(f)]
        if not pass0_files:
            raise FileNotFoundError(f"No pass0/*.json matched spec {spec}")
        for p0_path in pass0_files:
            sid = os.path.splitext(os.path.basename(p0_path))[0]
            p0 = _read_json(p0_path)
            if int((p0.get("overview") or {}).get("human_count") or 0) < 5:
                continue
            cal_path = _pick_session_file(glob.glob(os.path.join(rdir, "calibration_*.json")), sid)
            cal = _read_json(cal_path) if cal_path else None
            p1_path = _pick_session_file(glob.glob(os.path.join(rdir, "pass1_stitched_*.json")), sid)
            p1 = _read_json(p1_path) if p1_path else None
            p2_path = _pick_session_file(glob.glob(os.path.join(rdir, "pass2_dedup_*.json")), sid)
            p2 = _read_json(p2_path) if p2_path else None
            ib_path = _pick_session_file(glob.glob(os.path.join(rdir, "INBOX_BACKTEST_*.json")), sid)
            if not ib_path:
                standalone_ib = os.path.join(rdir, "INBOX_BACKTEST.json")
                if os.path.exists(standalone_ib):
                    ib_path = standalone_ib
            if ib_path and ib_path not in ib_paths:
                ib_paths.append(ib_path)
            session_bundles.append((sid, p0, cal, p1, p2))
            session_traces.append(_load_filtered_trace(rdir, sid, p0))

    if not session_bundles:
        raise ValueError("No valid sessions with >=5 human turns matched run_specs")

    if claude_dir:
        run_sibs.update(_build_sibling_epochs(claude_dir, {t["sid8"] for t in session_traces}))

    inbox_backtest = _load_inbox_backtests(ib_paths)

    if len(session_bundles) == 1:
        sid, p0, cal, p1, p2 = session_bundles[0]
        m = _extract_pass0_metrics(p0, cal, p1)
        fr_rows, fr_sum = _extract_friction_attribution(p2)
        m.update(fr_sum)
        ch = _build_charts_from_raw(p0, cal, p1, friction_rows=fr_rows)
        rec = _extract_historical_receipts(p0, cal, p1, p2)
        mt, conc_rows = _compute_multitasking_profile(session_traces, sibling_epochs=run_sibs, fallback_metrics=m)
        if m.get("concurrent_turn_pct") is None and mt.get("has_measured_concurrency"):
            m["concurrent_turn_pct"] = mt["concurrent_turn_pct"]
            m["concurrent_3plus_pct"] = mt["concurrent_3plus_pct"]
        if not ch.get("concurrency_curve") and len(conc_rows) >= 2 and mt.get("has_measured_concurrency"):
            ch["concurrency_curve"] = conc_rows
        return _assemble_report(
            session_id=sid,
            session_label=label or (p0.get("overview") or {}).get("label") or sid,
            metrics=m,
            charts=ch,
            historical_receipts=rec,
            calibration=cal,
            seed_cohort_path=seed_cohort_path,
            verify_git=verify_git,
            inbox_backtest=inbox_backtest,
            multitasking=mt,
            session_traces=session_traces,
        )

    # Merge Pass 0 across sessions
    merged_daily = defaultdict(lambda: {"human": 0, "assistant": 0})
    merged_gap = {b: {"count": 0, "_chars_w": 0.0, "_lines_w": 0.0} for b in GAP_BUCKET_ORDER}
    merged_cc = {k: {"human_turns": 0, "_gap_w": 0.0, "_lg_w": 0.0, "_st_w": 0.0} for k in ("0", "1-2", "3+")}
    all_bursts = []
    all_strain = []
    all_long_gaps = []
    tot_h = tot_a = tot_hc = tot_ac = tot_paste = tot_comp = tot_inter = 0
    non_paste_w = comp_prompt_w = zero_tool_w = zt_a_w = consec_h = 0.0

    # Merge calibration across calibrated sessions
    has_cal = False
    has_sw = False
    cal_tot_dedup = 0
    cal_status_counts = Counter()
    cal_wait_clean_w = cal_wait_clean_n = cal_wait_nc_w = cal_wait_nc_n = 0.0
    cal_resurf_w = cal_resurf_n = cal_opt4_w = cal_opt4_n = 0.0
    sw_tot = sw_fin = sw_mid = sw_nr = 0
    sw_res_h_w = sw_res_h_n = 0.0
    del_counts = Counter()
    standing_candidates = []
    merged_ledger = []
    merged_switches = []
    merged_pass2 = []
    merged_receipts = []

    for idx, (sid, p0, cal, p1, p2) in enumerate(session_bundles):
        ov = p0.get("overview") or {}
        h_c = int(ov.get("human_count") or 0)
        a_c = int(ov.get("assistant_count") or 0)
        tot_h += h_c
        tot_a += a_c
        tot_hc += int(ov.get("human_chars") or 0)
        tot_ac += int(ov.get("assistant_chars") or 0)
        tot_paste += int(ov.get("paste_count") or 0)
        tot_comp += int(ov.get("compaction_count") or 0)
        tot_inter += int(ov.get("inter_session_count") or 0)

        for day, cnts in (ov.get("daily_counts") or {}).items():
            merged_daily[day]["human"] += int((cnts or {}).get("human") or 0)
            merged_daily[day]["assistant"] += int((cnts or {}).get("assistant") or 0)

        hp = p0.get("human_prompt_habits") or {}
        if hp.get("compound_prompt_pct") is not None and h_c > 0:
            np_c = max(1, int(hp.get("non_paste_human_count") or (h_c - int(ov.get("paste_count") or 0))))
            non_paste_w += np_c
            comp_prompt_w += float(hp["compound_prompt_pct"]) * np_c / 100.0
        if hp.get("consecutive_human_turns") is not None:
            consec_h += float(hp["consecutive_human_turns"])

        ch_tax = p0.get("chatter_and_bash_tax") or {}
        if ch_tax.get("zero_tool_assistant_pct") is not None and a_c > 0:
            zt_a_w += a_c
            zero_tool_w += float(ch_tax["zero_tool_assistant_pct"]) * a_c / 100.0

        cc = p0.get("concurrency_load_30m") or {}
        for k in ("0", "1-2", "3+"):
            row = cc.get(k)
            if isinstance(row, dict) and int(row.get("human_turns") or 0) > 0:
                ht = int(row["human_turns"])
                merged_cc[k]["human_turns"] += ht
                merged_cc[k]["_gap_w"] += float(row.get("median_gap_s") or 0) * ht
                merged_cc[k]["_lg_w"] += float(row.get("long_gap_pct") or 0) * ht
                merged_cc[k]["_st_w"] += float(row.get("strain_pct") or 0) * ht

        gap = p0.get("gap_vs_preceding_assistant") or {}
        for b in GAP_BUCKET_ORDER:
            row = gap.get(b)
            if isinstance(row, dict) and int(row.get("count") or 0) > 0:
                gc = int(row["count"])
                merged_gap[b]["count"] += gc
                merged_gap[b]["_chars_w"] += float(row.get("median_prev_chars") or 0) * gc
                merged_gap[b]["_lines_w"] += float(row.get("mean_prev_list_lines") or 0) * gc

        all_bursts.extend(p0.get("assistant_burst_runs") or [])
        for st_hit in (p0.get("lexical_strain_hits") or []):
            if isinstance(st_hit, dict):
                copy_hit = dict(st_hit)
                if copy_hit.get("n") is not None:
                    copy_hit["n"] = f"{idx}:{copy_hit['n']}"
                all_strain.append(copy_hit)
        all_long_gaps.extend(p0.get("long_gap_reentries") or [])

        if cal:
            td = cal.get("turn_dedup_by_status") or {}
            tot_d = int(cal.get("agent_prompts_turn_dedup_total") or 0)
            if tot_d > 0 and td:
                has_cal = True
                cal_tot_dedup += tot_d
                for st_k in ("yes_complete", "yes_partial", "deferred", "no"):
                    cal_status_counts[st_k] += int((td.get(st_k) or {}).get("count") or 0)
                yc = td.get("yes_complete") or {}
                if yc.get("wait_s_median") is not None and int(yc.get("count") or 0) > 0:
                    cal_wait_clean_w += float(yc["wait_s_median"]) * int(yc["count"])
                    cal_wait_clean_n += int(yc["count"])
                nc_c, nc_wait, nc_resurf, nc_opt4 = _compute_nonclean_stats(td)
                if nc_c > 0:
                    if nc_wait is not None:
                        cal_wait_nc_w += float(nc_wait) * nc_c
                        cal_wait_nc_n += nc_c
                    if nc_resurf is not None:
                        cal_resurf_w += float(nc_resurf) * nc_c
                        cal_resurf_n += nc_c
                    if nc_opt4 is not None:
                        cal_opt4_w += float(nc_opt4) * nc_c
                        cal_opt4_n += nc_c
            sw = cal.get("thread_switches") or {}
            st_cnt = int(sw.get("total_switches") or 0)
            if st_cnt > 0:
                has_sw = True
                sw_tot += st_cnt
                pc = sw.get("prev_status_counts") or {}
                fc = sw.get("final_thread_fate_counts") or {}
                sw_fin += int(pc.get("finished") or 0)
                sw_mid += int(pc.get("unfinished_parked") or 0) + int(pc.get("unfinished_dropped") or 0)
                sw_nr += int(fc.get("never_resumed_in_session") or 0)
                if sw.get("resume_hours_median") is not None:
                    sw_res_h_w += float(sw["resume_hours_median"]) * st_cnt
                    sw_res_h_n += st_cnt
            for dk, dv in (cal.get("delegation_class_counts") or {}).items():
                del_counts[dk] += int(dv or 0)
            standing_candidates.extend(cal.get("standing_policy_candidates") or [])

        if p1:
            merged_ledger.extend(p1.get("ledger") or [])
            merged_switches.extend(p1.get("switches") or [])
        if isinstance(p2, list):
            merged_pass2.extend(p2)
        merged_receipts.extend(_extract_historical_receipts(p0, cal, p1, p2))

    # Finalize merged synthetic pass0 / cal / pass1 objects
    final_gap = {}
    for b, row in merged_gap.items():
        if row["count"] > 0:
            final_gap[b] = {
                "count": row["count"],
                "median_prev_chars": round(row["_chars_w"] / row["count"]),
                "mean_prev_list_lines": round(row["_lines_w"] / row["count"], 2),
            }
        else:
            final_gap[b] = {"count": 0}

    final_cc = {}
    for k, row in merged_cc.items():
        if row["human_turns"] > 0:
            final_cc[k] = {
                "human_turns": row["human_turns"],
                "median_gap_s": round(row["_gap_w"] / row["human_turns"]),
                "long_gap_pct": round(row["_lg_w"] / row["human_turns"], 1),
                "strain_pct": round(row["_st_w"] / row["human_turns"], 1),
            }

    merged_p0 = {
        "overview": {
            "label": label or f"Combined rollup ({len(session_bundles)} sessions)",
            "human_count": tot_h,
            "assistant_count": tot_a,
            "human_chars": tot_hc,
            "assistant_chars": tot_ac,
            "paste_count": tot_paste,
            "compaction_count": tot_comp,
            "inter_session_count": tot_inter,
            "active_local_days": len(merged_daily),
            "daily_counts": dict(sorted(merged_daily.items())),
            "assistant_to_human_ratio": round(tot_a / tot_h, 2) if tot_h else 0.0,
            "assistant_to_human_char_ratio": round(tot_ac / tot_hc, 2) if tot_hc else 0.0,
        },
        "chatter_and_bash_tax": {
            "zero_tool_assistant_pct": round(100.0 * zero_tool_w / zt_a_w, 1) if zt_a_w > 0 else None,
        },
        "human_prompt_habits": {
            "compound_prompt_pct": round(100.0 * comp_prompt_w / non_paste_w, 1) if non_paste_w > 0 else None,
            "consecutive_human_turns": int(consec_h) if non_paste_w > 0 else None,
        },
        "concurrency_load_30m": final_cc,
        "gap_vs_preceding_assistant": final_gap,
        "assistant_burst_runs": all_bursts,
        "lexical_strain_hits": all_strain,
        "long_gap_reentries": all_long_gaps,
    }

    merged_cal = None
    if has_cal or has_sw or standing_candidates:
        merged_cal = {
            "agent_prompts_turn_dedup_total": cal_tot_dedup if has_cal else 0,
            "turn_dedup_by_status": {
                "yes_complete": {
                    "count": cal_status_counts["yes_complete"],
                    "wait_s_median": round(cal_wait_clean_w / cal_wait_clean_n) if cal_wait_clean_n > 0 else None,
                },
                "yes_partial": {"count": cal_status_counts["yes_partial"]},
                "deferred": {"count": cal_status_counts["deferred"]},
                "no": {"count": cal_status_counts["no"]},
                "non_clean_all": {
                    "count": int(cal_wait_nc_n or cal_resurf_n),
                    "wait_s_median": round(cal_wait_nc_w / cal_wait_nc_n) if cal_wait_nc_n > 0 else None,
                    "resurfaced_pct": round(cal_resurf_w / cal_resurf_n, 1) if cal_resurf_n > 0 else None,
                    "options_ge_4_pct": round(cal_opt4_w / cal_opt4_n, 1) if cal_opt4_n > 0 else None,
                },
            } if has_cal else {},
            "thread_switches": {
                "total_switches": sw_tot,
                "prev_status_counts": {"finished": sw_fin, "unfinished_parked": sw_mid, "unfinished_dropped": 0},
                "final_thread_fate_counts": {"never_resumed_in_session": sw_nr},
                "resume_hours_median": round(sw_res_h_w / sw_res_h_n, 2) if sw_res_h_n > 0 else None,
            } if has_sw else {},
            "delegation_class_counts": dict(del_counts),
            "standing_policy_candidates": standing_candidates,
        }

    merged_p1 = {"ledger": merged_ledger, "switches": merged_switches} if (merged_ledger or merged_switches) else None
    metrics = _extract_pass0_metrics(merged_p0, merged_cal, merged_p1)
    fr_rows, fr_sum = _extract_friction_attribution(merged_pass2)
    metrics.update(fr_sum)
    charts = _build_charts_from_raw(merged_p0, merged_cal, merged_p1, friction_rows=fr_rows)

    multitasking, conc_rows = _compute_multitasking_profile(session_traces, sibling_epochs=run_sibs, fallback_metrics=metrics)
    if multitasking.get("has_measured_concurrency") and (metrics.get("concurrent_turn_pct") is None or claude_dir):
        metrics["concurrent_turn_pct"] = multitasking["concurrent_turn_pct"]
        metrics["concurrent_3plus_pct"] = multitasking["concurrent_3plus_pct"]
    if not charts.get("concurrency_curve") and len(conc_rows) >= 2 and multitasking.get("has_measured_concurrency"):
        charts["concurrency_curve"] = conc_rows

    # Deduplicate receipts across merged sessions
    seen_r = set()
    uniq_receipts = []
    merged_receipts.sort(key=lambda r: r.get("ts_sort") or "", reverse=True)
    for r in merged_receipts:
        key = r["summary"].lower()
        if key not in seen_r:
            seen_r.add(key)
            uniq_receipts.append(r)

    rollup_id = f"rollup-{len(session_bundles)}s"
    return _assemble_report(
        session_id=rollup_id,
        session_label=label or f"Combined rollup ({len(session_bundles)} sessions)",
        metrics=metrics,
        charts=charts,
        historical_receipts=uniq_receipts[:24],
        calibration=merged_cal,
        seed_cohort_path=seed_cohort_path,
        verify_git=verify_git,
        inbox_backtest=inbox_backtest,
        multitasking=multitasking,
        session_traces=session_traces,
        facets=_safe_facets(facet_paths, tz_name) if facet_paths else None,
    )


def _extract_texts(content):
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                yield b.get("text") or ""


def _extract_tools(content):
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                name = b.get("name")
                if name:
                    yield name


def _parse_epoch(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _build_sibling_epochs(claude_dir, exclude_sids):
    by_sid = {}
    if not claude_dir or not os.path.isdir(claude_dir):
        return by_sid
    for root, _, files in os.walk(claude_dir):
        for fn in files:
            if not fn.endswith(".jsonl"):
                continue
            sid = fn[:8]
            if sid in exclude_sids:
                continue
            fp = os.path.join(root, fn)
            if os.path.getsize(fp) < 20_000:
                continue
            epochs = []
            with open(fp, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"user"' not in line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if obj.get("isSidechain") or obj.get("type") != "user" or obj.get("isCompactSummary"):
                        continue
                    ep = _parse_epoch(obj.get("timestamp"))
                    if ep is None:
                        continue
                    content = (obj.get("message") or {}).get("content")
                    texts = [t for t in _extract_texts(content) if t.strip()]
                    if not texts or INJECTED_CHECK.match(texts[0]):
                        continue
                    epochs.append(ep)
            if epochs:
                epochs.sort()
                by_sid[sid] = epochs
    return by_sid


def _safe_facets(paths, tz_name):
    """Facets are an upgrade, never a reason to fail the audit."""
    try:
        from .facets import compute_facets

        return compute_facets(paths, tz_name)
    except Exception:  # pragma: no cover - defensive: unknown log shapes
        return None


def analyze_jsonl_files(jsonl_paths, label=None, tz_name="UTC", claude_dir=None, seed_cohort_path=None, verify_git=None):
    """Self-contained zero-dependency Pass 0 analyzer for raw Claude Code .jsonl session logs."""
    tz = get_tz(tz_name)
    rows = []
    exclude_sids = set()
    per_file_meta = {}

    for path in jsonl_paths:
        fsid = session_id(path)
        exclude_sids.add(fsid)
        per_file_meta.setdefault(fsid, {"human_turns": 0, "epochs": [], "days": set(), "send_calls": 0, "sub_calls": 0, "inter_cnt": 0})
        for obj in iter_rows(path):
            if obj.get("isSidechain"):
                continue
            typ = obj.get("type")
            if typ not in ("user", "assistant"):
                continue
            ts = obj.get("timestamp") or ""
            ep = _parse_epoch(ts)
            ts_local = ""
            if ep is not None:
                ts_local = datetime.fromtimestamp(ep, tz=timezone.utc).astimezone(tz).isoformat(timespec="seconds")
            content = (obj.get("message") or {}).get("content")
            if typ == "user":
                if obj.get("isCompactSummary"):
                    rows.append({"who": "event", "event": "compaction", "ts": ts, "ts_local": ts_local, "epoch": ep, "text": "", "_sid8": fsid})
                    continue
                raw_parts = [STRIP_REMINDER_RE.sub("", t) for t in _extract_texts(content)]
                full = "\n".join(p for p in raw_parts if p.strip()).strip()
                if not full:
                    continue
                if COMPACT_RE.match(full):
                    rows.append({"who": "event", "event": "compaction", "ts": ts, "ts_local": ts_local, "epoch": ep, "text": "", "_sid8": fsid})
                    continue
                if INTER_SESSION_RE.match(full):
                    per_file_meta[fsid]["inter_cnt"] += 1
                    rows.append({"who": "event", "event": "inter_session_message", "ts": ts, "ts_local": ts_local, "epoch": ep, "text": "", "_sid8": fsid})
                    continue
                if INJECTED_CHECK.match(full):
                    continue
                per_file_meta[fsid]["human_turns"] += 1
                if ep is not None:
                    per_file_meta[fsid]["epochs"].append(ep)
                if ts_local:
                    per_file_meta[fsid]["days"].add(ts_local[:10])
                rows.append(
                    {
                        "who": "human",
                        "ts": ts,
                        "ts_local": ts_local,
                        "epoch": ep,
                        "text": full,
                        "chars": len(full),
                        "is_paste": len(full) >= 2000,
                        "_sid8": fsid,
                    }
                )
            else:
                tools = list(_extract_tools(content))
                for tk in tools:
                    if tk == "SendMessage":
                        per_file_meta[fsid]["send_calls"] += 1
                    if tk in ("SendMessage", "Agent", "Task", "mcp__praxos__praxos_post_message"):
                        per_file_meta[fsid]["sub_calls"] += 1
                parts = [t.strip() for t in _extract_texts(content) if t and t.strip()]
                full = "\n".join(parts)
                if not full and not tools:
                    continue
                rows.append(
                    {
                        "who": "assistant",
                        "ts": ts,
                        "ts_local": ts_local,
                        "epoch": ep,
                        "text": full,
                        "chars": len(full),
                        "tools": tools,
                        "_sid8": fsid,
                    }
                )

    # Sort chronologically if timestamps exist
    rows.sort(key=lambda r: r.get("epoch") or 0.0)

    # An assistant turn is a message with words in it. Tool calls belong to the nearest spoken turn,
    # the same way the transcript-study filter counts them, so thresholds mean the same in both paths.
    folded, pending_tools, last_spoken = [], [], None
    for r in rows:
        if r["who"] == "assistant" and not r.get("text"):
            pending_tools.extend(r.get("tools") or [])
            continue
        if r["who"] == "assistant":
            r["tools"] = pending_tools + list(r.get("tools") or [])
            pending_tools, last_spoken = [], r
        elif r["who"] == "human":
            if last_spoken is not None:
                last_spoken["tools"] = list(last_spoken.get("tools") or []) + pending_tools
            pending_tools = []
        folded.append(r)
    if last_spoken is not None and pending_tools:
        last_spoken["tools"] = list(last_spoken.get("tools") or []) + pending_tools
    rows = folded
    for idx, r in enumerate(rows, 1):
        r["n"] = idx

    # Build synthetic Pass 0 dict compatible with _extract_pass0_metrics
    h_rows = [r for r in rows if r["who"] == "human"]
    a_rows = [r for r in rows if r["who"] == "assistant"]
    inter_cnt = sum(1 for r in rows if r["who"] == "event" and r.get("event") == "inter_session_message")
    compact_cnt = sum(1 for r in rows if r["who"] == "event" and r.get("event") == "compaction")

    daily = defaultdict(lambda: {"human": 0, "assistant": 0})
    for r in rows:
        day = (r.get("ts_local") or "")[:10]
        if day and r["who"] in ("human", "assistant"):
            daily[day][r["who"]] += 1

    non_paste = [r for r in h_rows if not r.get("is_paste")]
    compound_cnt = sum(
        1
        for r in non_paste
        if "\n\n" in r["text"] or COMPOUND_HUMAN_RE.search(r["text"]) or len(LIST_LINE_RE.findall(r["text"])) >= 2
    )
    zero_tool_a = sum(1 for r in a_rows if not r.get("tools"))

    # Consecutive human turns & bursts
    consec_human = 0
    bursts = []
    cur_burst = []
    last_who = None
    for r in rows:
        w = r["who"]
        if w == "human":
            if cur_burst and len(cur_burst) >= 4:
                bursts.append(
                    {
                        "n_start": cur_burst[0]["n"],
                        "n_end": cur_burst[-1]["n"],
                        "count": len(cur_burst),
                        "total_chars": sum(x["chars"] for x in cur_burst),
                        "ts_local_start": cur_burst[0]["ts_local"],
                    }
                )
            cur_burst = []
            if last_who == "human":
                consec_human += 1
            last_who = "human"
        elif w == "assistant":
            cur_burst.append(r)
            last_who = "assistant"
    if len(cur_burst) >= 4:
        bursts.append(
            {
                "n_start": cur_burst[0]["n"],
                "n_end": cur_burst[-1]["n"],
                "count": len(cur_burst),
                "total_chars": sum(x["chars"] for x in cur_burst),
                "ts_local_start": cur_burst[0]["ts_local"],
            }
        )

    # Gap buckets & lexical strain & long gaps
    gap_buckets = {b: {"chars": [], "lines": []} for b in GAP_BUCKET_ORDER}
    strain_hits = []
    long_gaps = []
    last_asst = None
    prev_msg = None
    for r in rows:
        if r["who"] not in ("human", "assistant"):
            continue
        gap_s = None
        if prev_msg and prev_msg.get("epoch") is not None and r.get("epoch") is not None:
            gap_s = max(0.0, r["epoch"] - prev_msg["epoch"])
        if r["who"] == "human":
            r["_gap_s"] = gap_s
            if STATE_STRAIN_RE.search(r["text"]):
                strain_hits.append({"n": r["n"], "ts_local": r["ts_local"]})
            if last_asst is not None and gap_s is not None:
                if gap_s < 300:
                    bk = "<5m"
                elif gap_s < 1800:
                    bk = "5-30m"
                elif gap_s < 10800:
                    bk = "30m-3h"
                elif gap_s < 43200:
                    bk = "3h-12h"
                else:
                    bk = ">12h"
                gap_buckets[bk]["chars"].append(last_asst["chars"])
                gap_buckets[bk]["lines"].append(len(LIST_LINE_RE.findall(last_asst["text"])))
                if gap_s >= 10800:
                    long_gaps.append(
                        {
                            "n": r["n"],
                            "ts_local": r["ts_local"],
                            "gap_hours": round(gap_s / 3600.0, 2),
                            "human_preview": _sanitize_text(r["text"], 140),
                        }
                    )
        else:
            last_asst = r
        prev_msg = r

    gap_summary = {}
    for bk, vals in gap_buckets.items():
        if vals["chars"]:
            gap_summary[bk] = {
                "count": len(vals["chars"]),
                "median_prev_chars": round(statistics.median(vals["chars"])),
                "mean_prev_list_lines": round(sum(vals["lines"]) / len(vals["lines"]), 2),
            }
        else:
            gap_summary[bk] = {"count": 0}

    # Concurrency lookup if claude_dir provided
    conc_summary = {}
    sib_index = _build_sibling_epochs(claude_dir, exclude_sids) if claude_dir else {}
    if sib_index and h_rows:
        conc_buckets = {"0": [], "1-2": [], "3+": []}
        for r in h_rows:
            ep = r.get("epoch")
            if ep is None:
                continue
            lo, hi = ep - 1800.0, ep + 1800.0
            active_sibs = 0
            for seps in sib_index.values():
                idx = bisect_left(seps, lo)
                if idx < len(seps) and seps[idx] <= hi:
                    active_sibs += 1
            bk = "0" if active_sibs == 0 else ("1-2" if active_sibs <= 2 else "3+")
            conc_buckets[bk].append(r)
        for bk, blist in conc_buckets.items():
            if not blist:
                continue
            gaps_b = [x["_gap_s"] for x in blist if x.get("_gap_s") is not None]
            lg_b = sum(1 for g in gaps_b if g >= 10800)
            st_b = sum(1 for x in blist if STATE_STRAIN_RE.search(x["text"]))
            conc_summary[bk] = {
                "human_turns": len(blist),
                "median_gap_s": round(statistics.median(gaps_b)) if gaps_b else 0,
                "long_gap_pct": round(100.0 * lg_b / len(blist), 1),
                "strain_pct": round(100.0 * st_b / len(blist), 1),
            }

    sid = session_id(jsonl_paths[0]) if len(jsonl_paths) == 1 else f"rollup-{len(jsonl_paths)}s"
    h_chars = sum(r["chars"] for r in h_rows)
    a_chars = sum(r["chars"] for r in a_rows)
    pass0 = {
        "overview": {
            "label": label or sid,
            "human_count": len(h_rows),
            "assistant_count": len(a_rows),
            "human_chars": h_chars,
            "assistant_chars": a_chars,
            "paste_count": sum(1 for r in h_rows if r.get("is_paste")),
            "compaction_count": compact_cnt,
            "inter_session_count": inter_cnt,
            "active_local_days": len(daily),
            "daily_counts": dict(sorted(daily.items())),
            "assistant_to_human_ratio": round(len(a_rows) / len(h_rows), 2) if h_rows else 0.0,
            "assistant_to_human_char_ratio": round(a_chars / h_chars, 2) if h_chars else 0.0,
        },
        "chatter_and_bash_tax": {
            "zero_tool_assistant_pct": round(100.0 * zero_tool_a / len(a_rows), 1) if a_rows else 0.0,
        },
        "human_prompt_habits": {
            "compound_prompt_pct": round(100.0 * compound_cnt / len(non_paste), 1) if non_paste else 0.0,
            "consecutive_human_turns": consec_human,
        },
        "concurrency_load_30m": conc_summary,
        "gap_vs_preceding_assistant": gap_summary,
        "assistant_burst_runs": bursts,
        "lexical_strain_hits": strain_hits,
        "long_gap_reentries": long_gaps,
    }

    metrics = _extract_pass0_metrics(pass0)
    charts = _build_charts_from_raw(pass0)
    receipts = _extract_historical_receipts(pass0)

    jsonl_traces = []
    events_by_sid = defaultdict(list)
    loc_by_sid = defaultdict(_init_trace_locals)
    for r in h_rows:
        sid_k = r.get("_sid8") or sid
        _update_trace_locals(loc_by_sid[sid_k], r.get("ts_local"), r.get("text") or "", is_paste=bool(r.get("is_paste")))
        if r.get("epoch") is not None:
            events_by_sid[sid_k].append((r["epoch"], r.get("_gap_s"), bool(STATE_STRAIN_RE.search(r["text"]))))
    for fsid, meta in per_file_meta.items():
        eps = sorted(meta["epochs"])
        span_d = max(1, round((eps[-1] - eps[0]) / 86400.0) + 1) if len(eps) >= 2 else (len(meta["days"]) or 1)
        floc = loc_by_sid[fsid]
        jsonl_traces.append(
            {
                "sid": fsid,
                "sid8": fsid,
                "label": fsid,
                "human_turns": meta["human_turns"],
                "active_days": len(meta["days"]) or 1,
                "span_days": span_d,
                "inter_session_count": meta["inter_cnt"],
                "send_message_calls": meta["send_calls"],
                "subagent_calls": meta["sub_calls"],
                "human_epochs": eps,
                "human_events": events_by_sid.get(fsid, []),
                "gap_seconds": [g for _, g, _ in events_by_sid.get(fsid, []) if g is not None],
                "heatmap": floc["heatmap"],
                "local_days": sorted(floc["local_days"] | meta["days"]),
                "tic_counts": dict(floc["tic_counts"]),
                "prompt_lens": floc["prompt_lens"],
                "non_paste_count": floc["non_paste_count"],
                "polite_turns": floc["polite_turns"],
                "soft_turns": floc["soft_turns"],
                "soft_phrases": dict(floc["soft_phrases"]),
            }
        )
    multitasking, conc_rows = _compute_multitasking_profile(jsonl_traces, sibling_epochs=sib_index, fallback_metrics=metrics)
    if multitasking.get("has_measured_concurrency") and metrics.get("concurrent_turn_pct") is None:
        metrics["concurrent_turn_pct"] = multitasking["concurrent_turn_pct"]
        metrics["concurrent_3plus_pct"] = multitasking["concurrent_3plus_pct"]
    if not charts.get("concurrency_curve") and len(conc_rows) >= 2 and multitasking.get("has_measured_concurrency"):
        charts["concurrency_curve"] = conc_rows

    return _assemble_report(
        session_id=sid,
        session_label=label or sid,
        metrics=metrics,
        charts=charts,
        historical_receipts=receipts,
        calibration=None,
        seed_cohort_path=seed_cohort_path,
        verify_git=verify_git,
        multitasking=multitasking,
        session_traces=jsonl_traces,
        facets=_safe_facets(jsonl_paths, tz_name),
    )


def load_input_json(json_path, seed_cohort_path=None, verify_git=None):
    """Ingest a clean standalone audit_input.json schema."""
    with open(json_path, encoding="utf-8") as fh:
        data = json.load(fh)

    sid = data.get("session_id") or os.path.splitext(os.path.basename(json_path))[0]
    label = data.get("label") or sid
    metrics = dict(data.get("metrics") or {})
    charts = dict(data.get("charts") or {})
    calibration = data.get("calibration")
    raw_receipts = data.get("historical_receipts") or []
    receipts = []
    for i, r in enumerate(raw_receipts, 1):
        receipts.append(
            {
                "id": r.get("id") or f"rec-ext-{i}",
                "ts_sort": r.get("ts_sort") or r.get("date_display") or "",
                "date_display": r.get("date_display") or "Earlier in session",
                "pattern_label": r.get("pattern_label") or "Historical drop",
                "summary": _sanitize_text(r.get("summary") or ""),
                "detail": _sanitize_text(r.get("detail") or "", 110),
                "lag_display": str(r.get("lag_display") or "-"),
                "status": "historical",
                "status_label": "Historical",
            }
        )

    if data.get("standing_rules") and not calibration:
        calibration = {
            "standing_policy_candidates": [
                {"policy": (x["text"] if isinstance(x, dict) else str(x))} for x in data["standing_rules"]
            ]
        }

    return _assemble_report(
        session_id=sid,
        session_label=label,
        metrics=metrics,
        charts=charts,
        historical_receipts=receipts,
        calibration=calibration,
        seed_cohort_path=seed_cohort_path,
        verify_git=verify_git,
    )


def build_seed_cohort(runs_dir, out_path=None):
    """Build anonymized seed_cohort.json strictly from non-overlapping real runs on disk."""
    runs_dir = os.path.abspath(runs_dir)
    # Which runs belong to which person is private study data, so it lives beside the runs, not here.
    spec_path = os.path.join(runs_dir, "cohort_specs.json")
    if not os.path.exists(spec_path):
        raise FileNotFoundError(f"{spec_path} is missing: it lists each person's run folders and session ids.")
    with open(spec_path, encoding="utf-8") as fh:
        cohort_spec = json.load(fh)
    host_engineer = cohort_spec.get("host_engineer")
    engineer_specs = []
    for eng, items in (cohort_spec.get("engineers") or {}).items():
        for item in items:
            if item.get("sid"):
                engineer_specs.append((eng, item["folder"], item["sid"]))
            else:
                for p0_path in sorted(glob.glob(os.path.join(runs_dir, item["folder"], "pass0", "*.json"))):
                    engineer_specs.append((eng, item["folder"], os.path.splitext(os.path.basename(p0_path))[0]))

    distributions = {
        "coordination_index": [],
        "context_switching": [],
        "decision_throughput": [],
        "loop_closure": [],
        "scope_hygiene": [],
        "delegation_efficiency": [],
    }
    n_full_cal = 0
    seen_engineers = set()
    traces_by_eng = defaultdict(list)
    metrics_by_eng = defaultdict(list)
    sibs_cache = {}
    for eng, folder, sid in engineer_specs:
        rdir = os.path.join(runs_dir, folder)
        if not os.path.isdir(rdir):
            continue
        p0_path = os.path.join(rdir, "pass0", f"{sid}.json")
        if not os.path.exists(p0_path):
            continue
        pass0 = _read_json(p0_path)
        cal_path = os.path.join(rdir, f"calibration_{sid}.json")
        cal = _read_json(cal_path) if os.path.exists(cal_path) else None
        metrics = _extract_pass0_metrics(pass0, cal)
        trace = _load_filtered_trace(rdir, sid, pass0)
        if rdir not in sibs_cache:
            sibs_cache[rdir] = _collect_run_sibling_epochs(rdir)
        if metrics.get("concurrent_turn_pct") is None and trace.get("human_epochs") and len(sibs_cache[rdir]) >= 2:
            mt_s, _ = _compute_multitasking_profile([trace], sibling_epochs=sibs_cache[rdir], fallback_metrics=metrics)
            if mt_s.get("has_measured_concurrency"):
                metrics["concurrent_turn_pct"] = mt_s["concurrent_turn_pct"]
                metrics["concurrent_3plus_pct"] = mt_s["concurrent_3plus_pct"]
        if int(metrics.get("human_count") or 0) < 5:
            continue
        if cal:
            n_full_cal += 1
        seen_engineers.add(eng)
        traces_by_eng[eng].append(trace)
        metrics_by_eng[eng].append(metrics)
        scored = score_dimensions(metrics)
        distributions["coordination_index"].append(scored["coordination_index"])
        for d_id, d_obj in scored["dimensions"].items():
            distributions[d_id].append(d_obj["score"])

    for k in distributions:
        distributions[k].sort()

    # Compute engineer-level multitasking baselines
    host_claude = os.path.expanduser("~/.claude/projects")
    host_sibs = {}
    if host_engineer and os.path.isdir(host_claude):
        all_host = _build_sibling_epochs(host_claude, exclude_sids=set())
        if any(sid[:8] in all_host for eng, _, sid in engineer_specs if eng == host_engineer):
            host_sibs = all_host

    eng_profiles = []
    for eng in sorted(seen_engineers):
        etraces = traces_by_eng[eng]
        sibs = dict(host_sibs) if eng == host_engineer else {}
        for t in etraces:
            if t.get("human_epochs"):
                sibs[t["sid8"]] = t["human_epochs"]
        mt_eng, _ = _compute_multitasking_profile(etraces, sibling_epochs=sibs)
        if mt_eng.get("solo_1_pct") is not None:
            eng_profiles.append(mt_eng)

    mt_baselines = None
    if eng_profiles:
        peaks = sorted(int(p["peak_distinct_1h"]) for p in eng_profiles if p.get("peak_distinct_1h") is not None)
        gaps = [float(p["median_reply_gap_s"]) for p in eng_profiles if p.get("median_reply_gap_s") is not None]
        longs = sorted(int(p["longest_session"]["human_turns"]) for p in eng_profiles if p.get("longest_session"))
        n_ep = len(eng_profiles)
        mt_baselines = {
            "n_engineers": n_ep,
            "solo_1_pct_avg": round(sum(p["solo_1_pct"] for p in eng_profiles) / n_ep, 1),
            "conc_2_pct_avg": round(sum(p["conc_2_pct"] for p in eng_profiles) / n_ep, 1),
            "conc_3_4_pct_avg": round(sum(p["conc_3_4_pct"] for p in eng_profiles) / n_ep, 1),
            "conc_5plus_pct_avg": round(sum(p["conc_5plus_pct"] for p in eng_profiles) / n_ep, 1),
            "concurrent_turn_pct_avg": round(sum(p["concurrent_turn_pct"] for p in eng_profiles) / n_ep, 1),
            "peak_distinct_1h_avg": round(sum(peaks) / len(peaks), 1) if peaks else None,
            "peak_distinct_1h_median": peaks[len(peaks) // 2] if peaks else None,
            "median_reply_gap_s_avg": round(sum(gaps) / len(gaps)) if gaps else None,
            "longest_session_turns_median": longs[len(longs) // 2] if longs else None,
        }

    n_sessions = len(distributions["coordination_index"])
    n_eng = len(seen_engineers)
    cohort = {
        "schema_version": 1,
        "cohort_name": "Initial Praxos Seed Cohort",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "n_sessions": n_sessions,
        "n_engineers": n_eng,
        "n_full_calibration": n_full_cal,
        "note": f"Empirical seed distributions across {n_sessions} non-overlapping sessions from {n_eng} engineers ({n_full_cal} with full LLM calibration).",
        "distributions": distributions,
        "multitasking_baselines": mt_baselines,
    }
    target = out_path or DEFAULT_SEED_COHORT_PATH
    with open(target, "w", encoding="utf-8") as fh:
        json.dump(cohort, fh, indent=2)
    return cohort


def load_audit_report(
    run_dir=None,
    run_dirs=None,
    sid=None,
    jsonl_paths=None,
    input_json=None,
    label=None,
    tz_name="UTC",
    claude_dir=None,
    seed_cohort_path=None,
    verify_git=None,
):
    """Unified entrypoint dispatching across study run dirs, raw .jsonl files, or standalone JSON."""
    from .scoring import build_praxos_bridge, build_share_card, build_tensions
    from .telemetry import build_numbers

    report = _load_audit_report(
        run_dir=run_dir,
        run_dirs=run_dirs,
        sid=sid,
        jsonl_paths=jsonl_paths,
        input_json=input_json,
        label=label,
        tz_name=tz_name,
        claude_dir=claude_dir,
        seed_cohort_path=seed_cohort_path,
        verify_git=verify_git,
    )
    report["share_card"] = build_share_card(report)
    report["praxos_bridge"] = build_praxos_bridge(report)
    report["tensions"] = build_tensions(report)
    report["numbers"] = build_numbers(report)
    return report


def _load_audit_report(
    run_dir=None,
    run_dirs=None,
    sid=None,
    jsonl_paths=None,
    input_json=None,
    label=None,
    tz_name="UTC",
    claude_dir=None,
    seed_cohort_path=None,
    verify_git=None,
):
    if input_json:
        return load_input_json(input_json, seed_cohort_path=seed_cohort_path, verify_git=verify_git)
    if jsonl_paths:
        return analyze_jsonl_files(
            jsonl_paths,
            label=label,
            tz_name=tz_name,
            claude_dir=claude_dir,
            seed_cohort_path=seed_cohort_path,
            verify_git=verify_git,
        )
    if run_dirs:
        return load_multi_run_dirs(
            run_dirs,
            label=label,
            seed_cohort_path=seed_cohort_path,
            verify_git=verify_git,
            claude_dir=claude_dir,
        )
    if run_dir:
        return load_run_dir(
            run_dir,
            sid=sid,
            seed_cohort_path=seed_cohort_path,
            verify_git=verify_git,
            claude_dir=claude_dir,
        )
    raise ValueError("Specify one of run_dir, run_dirs, jsonl_paths, or input_json")

