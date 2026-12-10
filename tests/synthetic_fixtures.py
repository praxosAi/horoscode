"""Synthetic fixtures covering all 16 Builder Types (H/V · B/S · A/C · F/D) for Horoscode tests."""

from praxos_audit.research_catalog import ARCHETYPES, ARCHETYPE_ORDER


def _make_metrics_for_code(code, base_overrides=None):
    is_h = code[0] == "H"
    is_b = code[1] == "B"
    is_a = code[2] == "A"
    is_f = code[3] == "F"
    m = {
        "human_count": 240,
        "assistant_count": 820 if is_a else 520,
        "active_local_days": 16,
        "inter_session_count": 90 if not is_h else 40,
        "inter_session_per_100_human": 37.5 if not is_h else 16.7,
        "assistant_to_human_ratio": 3.9 if is_a else 2.2,
        "assistant_to_human_char_ratio": 6.2 if is_a else 4.1,
        "concurrent_turn_pct": 64.0 if is_h else 18.0,
        "concurrent_3plus_pct": 34.0 if is_h else 4.0,
        "compound_prompt_pct": 42.0 if is_b else 14.0,
        "consecutive_human_pct": 11.0 if is_b else 5.0,
        "zero_tool_assistant_pct": 19.0,
        "burst_runs_per_100_human": 27.0 if is_a else 10.0,
        "p90_burst_run": 21 if is_a else 6,
        "max_burst_run": 68 if is_a else 14,
        "strain_pct": 18.0,
        "long_gap_pct": 6.0 if is_f else 12.0,
        "clean_1pass_pct": 58.0,
        "unanswered_pct": 22.0,
        "never_resumed_pct": 6.0,
        "finished_before_switch_pct": 38.0,
        "mid_work_switch_pct": 62.0,
        "median_reply_gap_s": 115 if is_f else 285,
        "wait_med_clean_s": 280 if is_f else 840,
        "fast_reply_pct": 85.0 if is_f else 62.0,
    }
    if base_overrides:
        m.update(base_overrides)
    return m


SYNTHETIC_ARCHETYPES = {}
for idx, aid in enumerate(ARCHETYPE_ORDER, 1):
    spec = ARCHETYPES[aid]
    entry = {
        "session_id": f"syn-{spec['code'].lower()}-{idx}",
        "label": f"Synthetic {spec['name']} ({spec['code']})",
        "metrics": _make_metrics_for_code(spec["code"]),
    }
    if aid == "air_traffic_controller":
        entry["historical_receipts"] = [
            {
                "date_display": "2026-11-18 19:11",
                "pattern_label": "Unanswered ask",
                "summary": "4+ option architecture choice deferred while merging 3 staging scripts.",
                "detail": "4 options presented",
                "lag_display": "4.2h",
            }
        ]
    SYNTHETIC_ARCHETYPES[aid] = entry
