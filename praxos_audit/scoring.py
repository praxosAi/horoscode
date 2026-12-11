"""Deterministic 5-dimension scoring, cohort percentiles, 8-archetype classifier, and telemetry."""

from .research_catalog import (
    ARCHETYPES,
    ARCHETYPE_ORDER,
    BUILDER_CODE_AXES,
    CODE_TO_ARCHETYPE,
    DIMENSIONS,
    DIMENSION_ORDER,
)

TELEMETRY_NUMERIC_KEYS = [
    "human_turns",
    "active_days",
    "assistant_to_human_ratio",
    "concurrent_turn_pct",
    "concurrent_3plus_pct",
    "compound_prompt_pct",
    "zero_tool_chatter_pct",
    "burst_runs_per_100_human",
    "clean_1pass_pct",
    "never_resumed_switch_pct",
    "median_reply_wait_s",
    "strain_hit_pct",
]


def _clamp(val, lo=0.0, hi=100.0):
    return max(lo, min(hi, float(val)))


def _num(metrics, key, default=None):
    v = metrics.get(key)
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def score_dimensions(metrics):
    """Score the 5 audit dimensions (0-100, higher is healthier) plus overall index.

    Supports both full Pass 0 + Pass 1/Calibration audits and Pass-0-only runs.
    Returns:
        {
            "coordination_index": int,
            "audit_depth": "full" | "pass0_only",
            "low_sample_warning": bool,
            "dimensions": {dim_id: {...}},
        }
    """
    h = _num(metrics, "human_count", 0.0)
    a = _num(metrics, "assistant_count", 0.0)
    low_sample = h < 15

    # Common Pass 0 signals
    strain_pct = _num(metrics, "strain_pct", 0.0)
    long_gap_pct = _num(metrics, "long_gap_pct", 0.0)
    compound_pct = _num(metrics, "compound_prompt_pct")
    consec_pct = _num(metrics, "consecutive_human_pct", 0.0) or 0.0
    zero_tool_pct = _num(metrics, "zero_tool_assistant_pct")
    bursts_per_100 = _num(metrics, "burst_runs_per_100_human", 0.0)
    max_burst = _num(metrics, "max_burst_run", 0.0)
    p90_burst = _num(metrics, "p90_burst_run")
    conc_3plus_pct = _num(metrics, "concurrent_3plus_pct")
    conc_multi_pct = _num(metrics, "concurrent_turn_pct")
    strain_3plus_delta = _num(metrics, "strain_3plus_delta_pct")

    # Optional Pass 1 / Calibration signals
    clean_1pass = _num(metrics, "clean_1pass_pct")
    unanswered_pct = _num(metrics, "unanswered_pct")
    never_resumed_pct = _num(metrics, "never_resumed_pct")
    finished_before_pct = _num(metrics, "finished_before_switch_pct")
    mid_work_switch_pct = _num(metrics, "mid_work_switch_pct")
    total_switches = _num(metrics, "total_switches")
    switches_per_100 = _num(metrics, "switches_per_100_human")
    if switches_per_100 is None and total_switches is not None and h > 0:
        switches_per_100 = round(100.0 * total_switches / h, 1)
    wait_clean_s = _num(metrics, "wait_med_clean_s")
    non_clean_wait_med_s = _num(metrics, "wait_med_nonclean_s")
    fast_reply_pct = _num(metrics, "fast_reply_pct", 50.0)
    options_ge4_rate = _num(metrics, "options_ge4_pct")

    # Delegation ratios
    perm_theater_pct = _num(metrics, "permission_theater_pct")
    missing_policy_pct = _num(metrics, "missing_standing_policy_pct")

    has_calibration = clean_1pass is not None
    has_switches = never_resumed_pct is not None

    # 1. Context-Switch Discipline (penalize actual friction: mid-work pivots, switch churn, re-entry lag, strain delta — NOT raw horizontal concurrency)
    if mid_work_switch_pct is not None:
        mid_pen = max(0.0, mid_work_switch_pct - 25.0) * 0.55
        freq_pen = min(18.0, max(0.0, (switches_per_100 if switches_per_100 is not None else 10.0) - 10.0) * 0.65)
        reentry_pen = (
            long_gap_pct * 0.65
            + max(0.0, strain_pct - 15.0) * 0.30
            + (max(0.0, strain_3plus_delta) * 0.60 if strain_3plus_delta is not None else 0.0)
        )
        context_switching = round(_clamp(94.0 - mid_pen - freq_pen - reentry_pen, 12.0, 96.0))
        cs_conf = "measured"
        cs_drivers = [f"{mid_work_switch_pct:.1f}% of switches happened mid-work"]
        if conc_multi_pct is not None:
            cs_drivers.append(f"{conc_multi_pct:.1f}% concurrent turns (±30m)")
        elif switches_per_100 is not None:
            cs_drivers.append(f"{switches_per_100:.1f} switches per 100 prompts")
        cs_drivers.append(f"{long_gap_pct:.1f}% >3h re-entry gaps")
    else:
        est_cs = (
            88.0
            - long_gap_pct * 1.15
            - strain_pct * 0.60
            - (max(0.0, strain_3plus_delta) * 0.65 if strain_3plus_delta is not None else 0.0)
        )
        context_switching = round(_clamp(est_cs, 14.0, 92.0))
        cs_conf = "pass0_estimated"
        cs_drivers = []
        if conc_multi_pct is not None:
            cs_drivers.append(f"{conc_multi_pct:.1f}% concurrent turns (±30m)")
        cs_drivers.extend([f"{long_gap_pct:.1f}% >3h re-entry gaps", f"{strain_pct:.1f}% re-grounding strain hits"])

    # 2. Decision Throughput (1-pass clean resolution vs unanswered & menu overload)
    if clean_1pass is not None:
        una_pen = (unanswered_pct or 0.0) * 0.55
        opt4_pen = (options_ge4_rate or 0.0) * 0.75
        strain_dt_pen = max(0.0, strain_pct - 22.0) * 0.15
        raw_dt = 43.0 + clean_1pass * 0.82 - una_pen - opt4_pen - strain_dt_pen
        if non_clean_wait_med_s is not None and non_clean_wait_med_s > 3600:
            raw_dt -= min(10.0, (non_clean_wait_med_s - 3600.0) / 1800.0)
        decision_throughput = round(_clamp(raw_dt, 10.0, 96.0))
        dt_conf = "measured"
        dt_drivers = [
            f"{clean_1pass:.1f}% resolved cleanly on 1st reply",
            f"{(unanswered_pct or 0.0):.1f}% unanswered asks",
        ]
        if options_ge4_rate is not None:
            dt_drivers.append(f"{options_ge4_rate:.1f}% non-clean asks had 4+ options")
        elif wait_clean_s is not None:
            dt_drivers.append(f"{int(round(wait_clean_s / 60.0))}m median clean reply time")
    else:
        est_dt = 56.0 + (fast_reply_pct - 45.0) * 0.45 - long_gap_pct * 0.8 - max(0.0, bursts_per_100 - 22.0) * 0.45
        decision_throughput = round(_clamp(est_dt, 18.0, 88.0))
        dt_conf = "pass0_estimated"
        dt_drivers = [
            f"{fast_reply_pct:.1f}% replies under 30m",
            f"{bursts_per_100:.1f} long agent bursts per 100 prompts",
        ]

    # 3. Loop Closure (returning to and closing interrupted/parked threads without double-penalizing mid-work switches)
    if never_resumed_pct is not None:
        fin_bonus = (finished_before_pct or 20.0) * 0.35
        raw_lc = 76.0 - never_resumed_pct * 1.75 + fin_bonus - long_gap_pct * 0.4
        loop_closure = round(_clamp(raw_lc, 12.0, 96.0))
        lc_conf = "measured"
        lc_drivers = [
            f"{never_resumed_pct:.1f}% of switched threads never resumed in-session",
            f"{(finished_before_pct or 0.0):.1f}% threads finished cleanly before switching",
        ]
    else:
        est_lc = 74.0 - long_gap_pct * 1.4 - strain_pct * 0.55 - max(0.0, max_burst - 30.0) * 0.25
        loop_closure = round(_clamp(est_lc, 16.0, 90.0))
        lc_conf = "pass0_estimated"
        lc_drivers = [
            f"{long_gap_pct:.1f}% multi-hour re-entries (>3h)",
            f"{strain_pct:.1f}% re-grounding strain hits",
        ]

    # 4. Prompt & Scope Hygiene (focused prompts vs bundled 'also'/'btw' multi-asks)
    eff_comp = compound_pct if compound_pct is not None else min(42.0, 18.0 + consec_pct * 0.5)
    raw_sh = 90.0 - eff_comp * 1.15 - consec_pct * 0.45 - strain_pct * 0.25
    if options_ge4_rate is not None:
        raw_sh -= options_ge4_rate * 0.45
    scope_hygiene = round(_clamp(raw_sh, 14.0, 96.0))
    sh_conf = "measured" if compound_pct is not None else "pass0_estimated"
    sh_drivers = [
        f"{eff_comp:.1f}% compound prompts ('also'/'btw'/lists)",
        f"{consec_pct:.1f}% back-to-back human follow-ups",
        f"{strain_pct:.1f}% state-strain prompts",
    ]

    # 5. Delegation & Signal Efficiency (low chatter tax, low repeated policies, p90-aware bounded bursts)
    ah_ratio = _num(metrics, "assistant_to_human_ratio", 3.0)
    eff_zt = zero_tool_pct if zero_tool_pct is not None else 20.0
    burst_outlier_pen = min(8.0, max(0.0, max_burst - 35.0) * 0.16)
    p90_burst_pen = min(10.0, max(0.0, (p90_burst if p90_burst is not None else 0.0) - 14.0) * 0.35)
    del_pen = (
        max(0.0, eff_zt - 14.0) * 0.75
        + max(0.0, ah_ratio - 4.0) * 4.5
        + burst_outlier_pen
        + p90_burst_pen
    )
    if perm_theater_pct is not None:
        del_pen += perm_theater_pct * 0.55
    if missing_policy_pct is not None:
        del_pen += missing_policy_pct * 0.45
    delegation_efficiency = round(_clamp(88.0 - del_pen, 15.0, 95.0))
    de_conf = "measured" if (zero_tool_pct is not None or perm_theater_pct is not None) else "pass0_estimated"
    de_drivers = [f"{eff_zt:.1f}% zero-tool assistant chatter"]
    if missing_policy_pct is not None:
        de_drivers.append(f"{missing_policy_pct:.1f}% repeated standing-rule asks")
    if perm_theater_pct is not None:
        de_drivers.append(f"{perm_theater_pct:.1f}% permission theater")
    de_drivers.append(f"longest burst {int(max_burst)} msgs" + (f" (p90 {int(round(p90_burst))})" if p90_burst is not None else ""))

    raw_scores = {
        "context_switching": context_switching,
        "decision_throughput": decision_throughput,
        "loop_closure": loop_closure,
        "scope_hygiene": scope_hygiene,
        "delegation_efficiency": delegation_efficiency,
    }
    confs = {
        "context_switching": cs_conf,
        "decision_throughput": dt_conf,
        "loop_closure": lc_conf,
        "scope_hygiene": sh_conf,
        "delegation_efficiency": de_conf,
    }
    drivers_map = {
        "context_switching": cs_drivers,
        "decision_throughput": dt_drivers,
        "loop_closure": lc_drivers,
        "scope_hygiene": sh_drivers,
        "delegation_efficiency": de_drivers,
    }

    if h == 0 and a <= 10:
        for d_id in DIMENSION_ORDER:
            raw_scores[d_id] = 50
            confs[d_id] = "insufficient_data"
            drivers_map[d_id] = ["Too few turns recorded to score this dimension reliably."]

    coordination_index = round(sum(raw_scores.values()) / len(DIMENSION_ORDER))
    audit_depth = "full" if (has_calibration and has_switches) else ("partial" if has_calibration or has_switches else "pass0_only")

    dim_objects = {}
    for d_id in DIMENSION_ORDER:
        spec = DIMENSIONS[d_id]
        drv = drivers_map[d_id]
        dim_objects[d_id] = {
            "id": d_id,
            "name": spec["name"],
            "short_name": spec["short_name"],
            "score": raw_scores[d_id],
            "confidence": confs[d_id],
            "description": spec["description"],
            "why_summary": " · ".join(drv),
            "drivers": drv,
            "research_anchor": spec["research_anchor"],
            "research_ids": list(spec["research_ids"]),
        }

    return {
        "coordination_index": coordination_index,
        "audit_depth": audit_depth,
        "low_sample_warning": low_sample,
        "dimensions": dim_objects,
    }


def _mid_rank_percentile(value, distribution):
    if not distribution:
        return None
    n = len(distribution)
    below = sum(1 for x in distribution if x < value)
    equal = sum(1 for x in distribution if x == value)
    pct = 100.0 * (below + 0.5 * equal) / n
    return int(round(_clamp(pct, 1.0, 99.0)))


def _median(vals):
    if not vals:
        return None
    s = sorted(vals)
    m = len(s)
    if m % 2 == 1:
        return round(s[m // 2], 1)
    return round((s[m // 2 - 1] + s[m // 2]) / 2.0, 1)


def compute_cohort_percentiles(scored, seed_cohort):
    """Attach empirical mid-rank percentiles vs. real seed_cohort distributions."""
    dist_map = (seed_cohort or {}).get("distributions", {})
    n_sessions = int((seed_cohort or {}).get("n_sessions", 0))
    n_engineers = int((seed_cohort or {}).get("n_engineers", 0))
    cohort_label = (seed_cohort or {}).get("cohort_name", "Initial Praxos Seed Cohort")

    idx_dist = dist_map.get("coordination_index", [])
    idx_pct = _mid_rank_percentile(scored["coordination_index"], idx_dist)
    idx_med = _median(idx_dist)

    for d_id, d_obj in scored["dimensions"].items():
        d_dist = dist_map.get(d_id, [])
        d_obj["cohort_percentile"] = _mid_rank_percentile(d_obj["score"], d_dist)
        d_obj["cohort_median"] = _median(d_dist)
        d_obj["cohort_n"] = len(d_dist) or n_sessions

    return {
        "cohort_name": cohort_label,
        "cohort_n_sessions": n_sessions,
        "cohort_n_engineers": n_engineers,
        "coordination_index_percentile": idx_pct,
        "coordination_index_median": idx_med,
        "multitasking_baselines": (seed_cohort or {}).get("multitasking_baselines"),
    }


def compute_builder_code(metrics, multitasking=None, facets=None):
    """Classify the 4 MBTI-style Builder Axes (H/V, B/S, A/C, F/D) deterministically."""
    mt = multitasking or {}
    h = _num(metrics, "human_count", 0.0)
    conc_multi = _num(mt, "concurrent_turn_pct")
    if conc_multi is None:
        conc_multi = _num(metrics, "concurrent_turn_pct", 0.0)
    conc_3p = _num(mt, "concurrent_3plus_pct")
    if conc_3p is None:
        conc_3p = _num(metrics, "concurrent_3plus_pct", 0.0)
    style = mt.get("parallelism_style")
    inter_cnt = _num(metrics, "inter_session_count", 0.0) or _num(mt, "inter_session_count", 0.0)
    send_cnt = _num(mt, "send_message_calls", 0.0)

    # Axis 1: H (Horizontal multi-tab) vs V (Vertical focused + subagents)
    eff_conc3p = max(conc_3p, 22.0) if style == "Horizontal" else conc_3p
    is_h = eff_conc3p >= 20.0
    p_h = _clamp(0.5 + (eff_conc3p - 20.0) / 55.0, 0.04, 0.96)
    if is_h:
        p_h = max(0.52, p_h)
    else:
        p_h = min(0.48, p_h)
    hv_pct = round(max(p_h, 1.0 - p_h) * 100.0)
    hv_driver = (
        f"{eff_conc3p:.1f}% turns at 3+ tabs ({conc_multi:.1f}% concurrent overall)"
        if is_h
        else (
            f"{(100.0 - eff_conc3p):.1f}% focused or 2-tab turns ({int(send_cnt or inter_cnt)} agent relays)"
            if (send_cnt or inter_cnt) > 0
            else f"{(100.0 - conc_multi):.1f}% single-tab sequential focus"
        )
    )

    # Axis 2: B (Bundler) vs S (Surgical)
    compound_pct = _num(metrics, "compound_prompt_pct", 24.0)
    is_b = compound_pct >= 33.0
    p_b = _clamp(0.5 + (compound_pct - 33.0) / 38.0, 0.04, 0.96)
    if is_b:
        p_b = max(0.52, p_b)
    else:
        p_b = min(0.48, p_b)
    bs_pct = round(max(p_b, 1.0 - p_b) * 100.0)
    bs_driver = f"{compound_pct:.1f}% compound prompts ('also'/'btw'/multi-item lists; split at 33%)"

    # Axis 3: A (Autonomous bursts) vs C (Checkpoint loops)
    bursts_per_100 = _num(metrics, "burst_runs_per_100_human", 14.0)
    p90_burst = _num(metrics, "p90_burst_run")
    max_burst = _num(metrics, "max_burst_run", 12.0)
    a_h = _num(metrics, "assistant_to_human_ratio", 2.5)
    eff_p90 = p90_burst if p90_burst is not None else max_burst * 0.38
    aut_z = (
        ((bursts_per_100 - 18.0) / 14.0) * 0.45
        + ((eff_p90 - 12.0) / 12.0) * 0.35
        + ((a_h - 3.0) / 1.5) * 0.20
    )
    p_a = _clamp(0.5 + aut_z * 0.35, 0.04, 0.96)
    is_a = p_a >= 0.50
    if is_a:
        p_a = max(0.52, p_a)
    else:
        p_a = min(0.48, p_a)
    ac_pct = round(max(p_a, 1.0 - p_a) * 100.0)
    ac_driver = (
        f"{bursts_per_100:.1f} bursts/100 turns · p90 burst {int(round(eff_p90))} msgs · {a_h:.2f}x A:H"
    )

    # Axis 4: F (Fast-triage <= 3m reply) vs D (Deliberate diff-first)
    gap_s = _num(mt, "median_reply_gap_s")
    if gap_s is None:
        gap_s = _num(metrics, "median_reply_gap_s")
    wait_clean_s = _num(metrics, "wait_med_clean_s")
    fast_reply_pct = _num(metrics, "fast_reply_pct")

    if gap_s is not None:
        is_f = gap_s <= 180.0
        p_f = _clamp(0.5 + (180.0 - gap_s) / 240.0, 0.04, 0.96)
        fd_driver = f"{int(round(gap_s))}s median reply gap (fast <= 180s)"
    elif wait_clean_s is not None:
        is_f = wait_clean_s <= 480.0
        p_f = _clamp(0.5 + (480.0 - wait_clean_s) / 600.0, 0.04, 0.96)
        fd_driver = f"{int(round(wait_clean_s))}s median clean answer time"
    elif fast_reply_pct is not None:
        is_f = fast_reply_pct >= 72.0
        p_f = _clamp(0.5 + (fast_reply_pct - 72.0) / 40.0, 0.04, 0.96)
        fd_driver = f"{fast_reply_pct:.1f}% replies under 30m"
    else:
        is_f = True
        p_f = 0.52
        fd_driver = f"{int(h)} recorded prompts"

    if is_f:
        p_f = max(0.52, p_f)
    else:
        p_f = min(0.48, p_f)
    fd_pct = round(max(p_f, 1.0 - p_f) * 100.0)

    # Where the logs allow it, each letter comes from a blend of counted facets instead of one number.
    fx = facets or {}
    facet_lists = {}

    def _blend(ax, p_old, driver_old):
        f = fx.get(ax)
        if not f:
            return p_old, driver_old
        p = float(f["prob_left"])
        p = max(0.52, p) if p >= 0.5 else min(0.48, p)
        facet_lists[ax] = f["facets"]
        return p, (f["facets"][0]["label"] if f["facets"] else driver_old)

    p_h, hv_driver = _blend("HV", p_h, hv_driver)
    p_b, bs_driver = _blend("BS", p_b, bs_driver)
    p_a, ac_driver = _blend("AC", p_a, ac_driver)
    p_f, fd_driver = _blend("FD", p_f, fd_driver)
    is_h, is_b, is_a, is_f = p_h >= 0.5, p_b >= 0.5, p_a >= 0.5, p_f >= 0.5
    hv_pct, bs_pct, ac_pct, fd_pct = (round(max(p, 1.0 - p) * 100.0) for p in (p_h, p_b, p_a, p_f))

    l1 = "H" if is_h else "V"
    l2 = "B" if is_b else "S"
    l3 = "A" if is_a else "C"
    l4 = "F" if is_f else "D"
    code = f"{l1}{l2}{l3}{l4}"

    axis_probs = {"H": round(p_h, 3), "B": round(p_b, 3), "A": round(p_a, 3), "F": round(p_f, 3)}
    axis_meta = [
        ("HV", l1, is_h, hv_pct, hv_driver),
        ("BS", l2, is_b, bs_pct, bs_driver),
        ("AC", l3, is_a, ac_pct, ac_driver),
        ("FD", l4, is_f, fd_pct, fd_driver),
    ]
    axes = []
    chosen_labels = []
    for (ax_id, let, is_left, pct, drv), spec in zip(axis_meta, BUILDER_CODE_AXES):
        side = spec["left"] if is_left else spec["right"]
        chosen_labels.append(side["label"])
        with_letter = [f for f in facet_lists.get(ax_id, []) if f["leans"] == let]
        if with_letter:
            drv = with_letter[0]["label"]
        axes.append(
            {
                "id": ax_id,
                "letter": let,
                "label": side["label"],
                "short": side["short"],
                "left_letter": spec["left"]["letter"],
                "left_label": spec["left"]["label"],
                "right_letter": spec["right"]["letter"],
                "right_label": spec["right"]["label"],
                "pct": pct,
                "is_left": is_left,
                "driver": drv,
                "question": spec.get("question"),
                "left_short": spec["left"]["short"],
                "right_short": spec["right"]["short"],
                "facets": facet_lists.get(ax_id, []),
            }
        )

    return {
        "code": code,
        "summary": " · ".join(chosen_labels),
        "probs": axis_probs,
        "axes": axes,
    }


def classify_archetype(scored, metrics, multitasking=None, facets=None):
    """Compute 0-100 affinity across all 16 Builder Types (1-to-1 with 4-letter code)."""
    dims = {k: v["score"] for k, v in scored["dimensions"].items()}
    builder_code = compute_builder_code(metrics, multitasking, facets)
    p = builder_code["probs"]
    primary_code = builder_code["code"]
    primary_id = CODE_TO_ARCHETYPE[primary_code]

    mt = multitasking or {}
    conc_multi = _num(mt, "concurrent_turn_pct") or _num(metrics, "concurrent_turn_pct", 0.0)
    conc_3p = _num(mt, "concurrent_3plus_pct") or _num(metrics, "concurrent_3plus_pct", 0.0)
    compound_pct = _num(metrics, "compound_prompt_pct", 24.0)
    bursts_100 = _num(metrics, "burst_runs_per_100_human", 14.0)
    max_burst = _num(metrics, "max_burst_run", 12.0)
    a_h = _num(metrics, "assistant_to_human_ratio", 2.5)
    med_gap_s = _num(mt, "median_reply_gap_s")
    clean_1pass = _num(metrics, "clean_1pass_pct")
    unanswered_pct = _num(metrics, "unanswered_pct")
    never_resumed = _num(metrics, "never_resumed_pct")
    send_cnt = _num(mt, "send_message_calls", 0.0)
    inter_cnt = _num(metrics, "inter_session_count", 0.0)

    # Continuous 4-axis match score across all 16 types so primary is always #1
    scores = {}
    for aid in ARCHETYPE_ORDER:
        spec = ARCHETYPES[aid]
        c = spec["code"]
        m1 = p["H"] if c[0] == "H" else (1.0 - p["H"])
        m2 = p["B"] if c[1] == "B" else (1.0 - p["B"])
        m3 = p["A"] if c[2] == "A" else (1.0 - p["A"])
        m4 = p["F"] if c[3] == "F" else (1.0 - p["F"])
        raw = (m1 * 0.30 + m2 * 0.25 + m3 * 0.25 + m4 * 0.20) * 100.0
        if c == primary_code:
            raw = max(raw, 82.0)
            raw = min(98.0, raw + 12.0)
        scores[aid] = round(_clamp(raw, 8, 98))

    ranked = sorted(ARCHETYPE_ORDER, key=lambda aid: (-scores[aid], ARCHETYPE_ORDER.index(aid)))
    if ranked[0] != primary_id:
        ranked.remove(primary_id)
        ranked.insert(0, primary_id)
    runner_id = ranked[1]

    why_matched = []
    if primary_code[0] == "H":
        why_matched.append(
            f"{conc_3p:.1f}% of prompts ran with 3+ concurrent windows ({conc_multi:.1f}% concurrent overall)."
        )
    else:
        relay_tot = int(send_cnt or inter_cnt)
        why_matched.append(
            f"Focused inside 1-2 tabs most of the time"
            + (f" while fanning out {relay_tot} internal agent messages." if relay_tot > 0 else " with sequential flow.")
        )

    if primary_code[1] == "B":
        why_matched.append(
            f"{compound_pct:.1f}% of prompts bundled multiple asks ('also'/'btw'/numbered lists); Scope Hygiene {dims['scope_hygiene']}/100."
        )
    else:
        why_matched.append(
            f"Only {compound_pct:.1f}% compound prompts keeps asks tight; Scope Hygiene {dims['scope_hygiene']}/100."
        )

    if primary_code[2] == "A":
        why_matched.append(
            f"{bursts_100:.1f} long agent bursts per 100 prompts (max {int(max_burst)} msgs, {a_h:.2f}x assistant ratio)."
        )
    else:
        chk_note = (
            f"{clean_1pass:.1f}% 1-pass clean resolution ({(unanswered_pct or 0.0):.1f}% unanswered)."
            if clean_1pass is not None
            else f"Tight checkpoint cadence with {bursts_100:.1f} bursts per 100 prompts."
        )
        why_matched.append(chk_note)

    if med_gap_s is not None:
        pace_lbl = "rapid under-3m triage" if med_gap_s <= 180 else "diff-first inspection"
        why_matched.append(f"{int(round(med_gap_s))}s median human reply gap ({pace_lbl}).")
    elif never_resumed is not None:
        why_matched.append(f"{never_resumed:.1f}% of interrupted threads went unresumed in-session.")

    all_affinities = [
        {
            "id": aid,
            "code": ARCHETYPES[aid]["code"],
            "family_id": ARCHETYPES[aid]["family_id"],
            "family_name": ARCHETYPES[aid]["family_name"],
            "name": ARCHETYPES[aid]["name"],
            "short_tag": ARCHETYPES[aid]["short_tag"],
            "score": scores[aid],
            "is_primary": aid == primary_id,
            "is_runner_up": aid == runner_id,
        }
        for aid in ranked
    ]

    p_spec = dict(ARCHETYPES[primary_id])
    p_spec["affinity_score"] = scores[primary_id]
    p_spec["why_matched"] = why_matched[:3]

    return {
        "primary": p_spec,
        "runner_up": {
            "id": runner_id,
            "code": ARCHETYPES[runner_id]["code"],
            "name": ARCHETYPES[runner_id]["name"],
            "short_tag": ARCHETYPES[runner_id]["short_tag"],
            "score": scores[runner_id],
        },
        "builder_code": builder_code,
        "all_affinities": all_affinities,
    }


def compute_badges(metrics, multitasking=None, fingerprint=None, chronotype=None):
    """Return deterministic earned telemetry badges with understated dry descriptions."""
    mt = multitasking or {}
    fp = fingerprint or {}
    ch = chronotype or {}
    badges = []

    h = int(_num(metrics, "human_count", 0) or 0)
    peak_1h = _num(mt, "peak_distinct_1h")
    med_gap = _num(mt, "median_reply_gap_s")
    send_cnt = int(_num(mt, "send_message_calls", 0) or 0)
    inter_cnt = int(_num(metrics, "inter_session_count", 0) or 0)
    compactions = int(_num(metrics, "compaction_count", 0) or 0)
    max_burst = int(_num(metrics, "max_burst_run", 0) or 0)
    comp_pct = _num(metrics, "compound_prompt_pct")
    pol_pct = _num(fp, "politeness_pct")
    novels = _num(fp, "novels_equivalent")
    night_pct = _num(ch, "night_pct")
    longest = mt.get("longest_session") or {}
    long_turns = int(longest.get("human_turns") or 0)
    long_span = int(longest.get("span_days") or 0)

    if peak_1h is not None and peak_1h >= 5:
        badges.append(
            {
                "id": "peak_tabs",
                "title": f"{int(peak_1h)}-Tab Peak",
                "stat": f"{int(peak_1h)} active in 1h",
                "detail": "Juggled at least 5 distinct live sessions within one 60-minute window.",
            }
        )
    if night_pct is not None and night_pct >= 25.0:
        badges.append(
            {
                "id": "midnight_architect",
                "title": "Midnight Architect",
                "stat": f"{night_pct:.0f}% late-night",
                "detail": "More than a quarter of prompts sent between 22:00 and 05:00 local time.",
            }
        )
    elif night_pct is not None and night_pct >= 15.0:
        badges.append(
            {
                "id": "night_owl",
                "title": "Night Owl",
                "stat": f"{night_pct:.0f}% late-night",
                "detail": "Meaningful share of engineering happens after 22:00 local time.",
            }
        )
    if pol_pct is not None and h >= 25:
        if pol_pct < 5.0:
            badges.append(
                {
                    "id": "zero_fluff",
                    "title": "Zero-Fluff Commander",
                    "stat": f"{pol_pct:.1f}% 'please/thanks'",
                    "detail": "Writes straight directives with minimal conversational pleasantries.",
                }
            )
        elif pol_pct >= 18.0:
            badges.append(
                {
                    "id": "polite_overlord",
                    "title": "Polite Overlord",
                    "stat": f"{pol_pct:.1f}% 'please/thanks'",
                    "detail": "Remembers to thank the model before shipping production migrations.",
                }
            )
    if med_gap is not None and med_gap >= 200:
        badges.append(
            {
                "id": "reads_diffs",
                "title": "Reads Every Diff",
                "stat": f"{int(round(med_gap))}s median gap",
                "detail": "Actually pauses to inspect agent edits before typing 'looks good'.",
            }
        )
    if send_cnt >= 100 or inter_cnt >= 200:
        badges.append(
            {
                "id": "subagent_orchestra",
                "title": "Subagent Orchestra",
                "stat": f"{max(send_cnt, inter_cnt):,} relays",
                "detail": "Coordinates dense multi-agent messages across specialized workers.",
            }
        )
    if compactions >= 5:
        badges.append(
            {
                "id": "compaction_survivor",
                "title": "Compaction Survivor",
                "stat": f"{compactions} compactions",
                "detail": "Kept coherent thread state across repeated context window compacts.",
            }
        )
    if novels is not None and novels >= 5.0:
        badges.append(
            {
                "id": "novels_read",
                "title": f"{novels:.0f} Novels Read",
                "stat": f"{novels:.1f}x books",
                "detail": "Equivalent volume of paperback prose generated and skimmed across sessions.",
            }
        )
    if comp_pct is not None and h >= 20:
        if comp_pct >= 35.0:
            badges.append(
                {
                    "id": "also_bundler",
                    "title": "Also/BTW Bundler",
                    "stat": f"{comp_pct:.0f}% multi-ask",
                    "detail": "Consistently slips at least one extra 'btw' feature into prompts.",
                }
            )
        elif comp_pct < 15.0:
            badges.append(
                {
                    "id": "surgical_prompter",
                    "title": "Surgical Prompter",
                    "stat": f"{comp_pct:.0f}% multi-ask",
                    "detail": "Keeps requests clean, singular, and free of trailing side quests.",
                }
            )
    if long_turns >= 400 or long_span >= 45:
        badges.append(
            {
                "id": "marathon_thread",
                "title": "Marathon Thread",
                "stat": f"{long_turns:,} turns / {long_span}d",
                "detail": "Maintained one flagship thread across hundreds of turns or weeks.",
            }
        )
    if max_burst >= 50:
        badges.append(
            {
                "id": "long_burst",
                "title": f"{max_burst}-Msg Burst",
                "stat": f"{max_burst} msgs solo",
                "detail": "Let an agent execute 50+ straight messages without touching the keyboard.",
            }
        )

    out = badges[:6]
    for idx, b in enumerate(out):
        b["default_selected"] = idx < 3
    return out


def build_roast_line(primary_id, builder_code, metrics, multitasking=None, fingerprint=None, chronotype=None):
    """Build an understated, data-backed 1-line dry humor caption + clean formal variant."""
    mt = multitasking or {}
    fp = fingerprint or {}
    ch = chronotype or {}
    code_str = (builder_code or {}).get("code") or ARCHETYPES[primary_id]["code"]

    h = int(_num(metrics, "human_count", 0) or 0)
    peak_1h = _num(mt, "peak_distinct_1h")
    pol_pct = _num(fp, "politeness_pct")
    night_pct = _num(ch, "night_pct")
    med_gap = _num(mt, "median_reply_gap_s")
    unans = _num(metrics, "unanswered_pct")
    comp = _num(metrics, "compound_prompt_pct")
    send_cnt = int(_num(mt, "send_message_calls", 0) or 0)
    top_tic = (fp.get("top_tics") or [{}])[0]
    tic_word = top_tic.get("word")
    tic_cnt = top_tic.get("count")

    if primary_id == "air_traffic_controller":
        bits = []
        if peak_1h and peak_1h >= 3:
            bits.append(f"runs {int(peak_1h)} tabs in one hour like a calm hobby")
        if pol_pct is not None and pol_pct < 6.0:
            bits.append(f"says 'please' {pol_pct:.1f}% of the time")
        if tic_word and tic_cnt and tic_cnt >= 20:
            bits.append(f"started {int(tic_cnt)} sentences with '{tic_word}'")
        if len(bits) >= 2:
            roast = f"{code_str} ({ARCHETYPES[primary_id]['name']}): {bits[0].capitalize()}, and {bits[1]}."
        else:
            roast = f"{code_str}: " + ARCHETYPES[primary_id]["roast_template"].format(peak_tabs=int(peak_1h or 5))
    elif primary_id == "systems_conductor":
        solo = _num(mt, "solo_1_pct")
        if send_cnt >= 100 and med_gap:
            roast = (
                f"{code_str} (Systems Conductor): Keeps {solo:.0f}% of prompts in 1 tab, "
                f"fires {send_cnt:,} subagent relays, and reads diffs for {round(med_gap / 60, 1)}m before nodding."
                if solo
                else f"{code_str}: Fires {send_cnt:,} subagent relays and actually reads the diff for {int(round(med_gap))}s."
            )
        else:
            roast = f"{code_str}: {ARCHETYPES[primary_id]['roast_template']}"
    elif primary_id == "bottlenecked_reviewer":
        if unans is not None and comp is not None:
            roast = (
                f"{code_str} (The Gatekeeper): Sends clean prompts ({comp:.0f}% multi-ask) "
                f"while ignoring {unans:.0f}% of agent follow-up questions with quiet dignity."
            )
        else:
            roast = f"{code_str}: {ARCHETYPES[primary_id]['roast_template']}"
    else:
        base = ARCHETYPES[primary_id]["roast_template"].format(peak_tabs=int(peak_1h or 4))
        tail = ""
        if night_pct is not None and night_pct >= 25.0:
            tail = f" ({night_pct:.0f}% sent past 22:00)."
        elif pol_pct is not None and pol_pct < 4.0 and h >= 20:
            tail = f" (Politeness index: {pol_pct:.1f}%)."
        roast = f"{code_str} ({ARCHETYPES[primary_id]['name']}): {base.rstrip('.')}{tail}"

    clean = (
        f"{code_str} · {ARCHETYPES[primary_id]['name']} across {h:,} prompts "
        f"({mt.get('parallelism_style') or 'Focused'} orchestration)."
    )
    return {"roast_line": roast, "clean_caption": clean}



def build_telemetry_payload(metrics, archetype_id):
    """Build exact 12-number anonymous telemetry payload with zero strings/quotes/paths."""
    if archetype_id not in ARCHETYPES:
        raise ValueError(f"Unknown archetype_id: {archetype_id}")

    def _opt_num(key, digits=2):
        v = metrics.get(key)
        if v is None:
            return None
        val = round(float(v), digits)
        return int(val) if digits == 0 else val

    payload = {
        "schema_version": 1,
        "archetype_id": archetype_id,
        "metrics": {
            "human_turns": _opt_num("human_count", 0) or 0,
            "active_days": _opt_num("active_local_days", 0) or 0,
            "assistant_to_human_ratio": _opt_num("assistant_to_human_ratio", 2) or 0.0,
            "concurrent_turn_pct": _opt_num("concurrent_turn_pct", 1),
            "concurrent_3plus_pct": _opt_num("concurrent_3plus_pct", 1),
            "compound_prompt_pct": _opt_num("compound_prompt_pct", 1),
            "zero_tool_chatter_pct": _opt_num("zero_tool_assistant_pct", 1),
            "burst_runs_per_100_human": _opt_num("burst_runs_per_100_human", 1),
            "clean_1pass_pct": _opt_num("clean_1pass_pct", 1),
            "never_resumed_switch_pct": _opt_num("never_resumed_pct", 1),
            "median_reply_wait_s": _opt_num("wait_med_clean_s", 0),
            "strain_hit_pct": _opt_num("strain_pct", 1),
        },
    }
    assert_telemetry_privacy(payload)
    return payload


def assert_telemetry_privacy(payload):
    """Strictly validate that telemetry payload contains ONLY schema enum + 12 numeric metrics."""
    if not isinstance(payload, dict):
        raise ValueError("Telemetry payload must be a dict")
    if set(payload.keys()) != {"schema_version", "archetype_id", "metrics"}:
        raise ValueError("Telemetry payload has unexpected top-level keys")
    if payload["archetype_id"] not in ARCHETYPES:
        raise ValueError("Telemetry archetype_id is not a valid enum")
    m = payload["metrics"]
    if not isinstance(m, dict) or list(m.keys()) != TELEMETRY_NUMERIC_KEYS:
        raise ValueError("Telemetry metrics keys do not match exact 12-number schema")
    for k, v in m.items():
        if v is not None and not isinstance(v, (int, float)):
            raise ValueError(f"Telemetry metric {k} must be numeric or null, got {type(v).__name__}")
        if isinstance(v, bool):
            raise ValueError(f"Telemetry metric {k} cannot be bool")
    return True


# ---------------------------------------------------------------------------
# Share card: sign, big three, three stats, and the "whose fault" verdict
# ---------------------------------------------------------------------------

_ROAST_PREFIX_CHARS = 4

FRICTION_SHORT_LABELS = {
    "agent_intrinsic_error": "agent",
    "missing_context_inbox_fixable": "missing context",
    "human_lapse": "me",
    "platform_gap": "tooling",
    "teammate_or_external": "someone else",
}
VERDICT_MIN_FINDINGS = 30
VERDICT_THIN_HUMAN_FINDINGS = 5
VERDICT_THIN_TOTAL = 40
VERDICT_CENSUS_TOTAL = 200


def _fmt_int(n):
    return f"{int(round(n)):,}"


def _stat_candidates(report):
    """Every card stat this person qualifies for, with how unusual it is (0 = ordinary)."""
    m = report.get("metrics") or {}
    mt = report.get("multitasking") or {}
    fp = report.get("prompt_fingerprint") or {}
    ch = report.get("chronotype") or {}
    h = _num(m, "human_count", 0.0) or 0.0
    out = []

    def add(key, value, label, score):
        if score is not None and score > 0:
            out.append({"id": key, "value": value, "label": label, "score": round(float(score), 2)})

    peak = _num(mt, "peak_distinct_1h")
    if peak is not None and peak >= 3:
        add("peak_sessions", _fmt_int(peak), "agent sessions active in a single hour", (peak - 3.0) / 2.0 + 0.5)
    night = _num(ch, "night_pct")
    if night is not None and h >= 20:
        add("night", f"{night:.0f}%", "of my prompts sent after 22:00", (night - 12.0) / 10.0)
    pol = _num(fp, "politeness_pct")
    if pol is not None and h >= 25:
        if pol < 6.0:
            add("please", f"{pol:.1f}%", "of my prompts said please or thanks", (10.0 - pol) / 4.0)
        elif pol >= 18.0:
            add("please", f"{pol:.0f}%", "of my prompts said please or thanks", (pol - 10.0) / 8.0)
    tics = fp.get("top_tics") or []
    if tics and h >= 25:
        t = tics[0]
        cnt = float(t.get("count") or 0)
        if cnt >= 15:
            add("tic", f"{_fmt_int(cnt)}×", f"prompts containing “{t.get('word')}”", (100.0 * cnt / h - 4.0) / 4.0 + 0.4)
        for t2 in tics[1:]:
            if t2.get("word") in ("stop", "wait", "why") and float(t2.get("count") or 0) >= 15:
                c2 = float(t2["count"])
                add("tic_" + t2["word"], f"{_fmt_int(c2)}×", f"prompts containing “{t2['word']}”", (100.0 * c2 / h - 2.0) / 2.0 + 0.6)
                break
    burst = _num(m, "max_burst_run")
    if burst is not None and burst >= 30:
        add("burst", _fmt_int(burst), "messages in my longest hands-off run", (burst - 20.0) / 20.0)
    novels = _num(fp, "novels_equivalent")
    if novels is not None and novels >= 2.0:
        add("novels", f"{novels:.0f}", "novels of agent output read", min(2.5, (novels - 2.0) / 8.0))
    unans = _num(m, "unanswered_pct")
    if unans is not None and (_num(m, "agent_prompts_total", 0.0) or 0.0) >= 30:
        add("unanswered", f"{unans:.0f}%", "of my agent’s questions never answered", (unans - 30.0) / 10.0)
    comp = _num(m, "compaction_count")
    if comp is not None and comp >= 8:
        add("compactions", _fmt_int(comp), "compactions survived", min(2.0, (comp - 5.0) / 20.0))
    subs = _num(mt, "subagent_calls")
    if subs is not None and subs >= 200:
        add("subagents", _fmt_int(subs), "subagents dispatched", min(2.5, (subs - 100.0) / 700.0))
    streak = _num(ch, "longest_streak_days")
    if streak is not None and streak >= 7:
        add("streak", f"{int(streak)}", "days in a row with an agent running", min(3.0, (streak - 5.0) / 8.0))
    cp = _num(m, "compound_prompt_pct")
    if cp is not None and h >= 25 and cp < 10.0:
        add("surgical", f"{cp:.0f}%", "of my prompts carry a second ask", (12.0 - cp) / 4.0)
    gap = _num(mt, "median_reply_gap_s")
    if gap is not None and h >= 25 and gap >= 200:
        add("reads_diffs", f"{gap / 60.0:.1f}m", "median read before I reply", (gap - 150.0) / 60.0)
    out.sort(key=lambda c: -c["score"])
    return out


def build_verdict(report):
    """First-person 'whose fault was it' split, or None when the deep pass has not been run."""
    rows = (report.get("charts") or {}).get("friction_attribution") or []
    total = sum(int(r.get("count") or 0) for r in rows)
    if total < VERDICT_MIN_FINDINGS:
        return None
    by_key = {r.get("key"): r for r in rows}
    me = by_key.get("human_lapse") or {"pct": 0.0, "count": 0}
    split = [
        {"key": r["key"], "label": FRICTION_SHORT_LABELS.get(r["key"], r.get("label") or r["key"]), "pct": float(r.get("pct") or 0.0), "is_me": r["key"] == "human_lapse"}
        for r in sorted(rows, key=lambda r: -float(r.get("pct") or 0.0))
        if float(r.get("pct") or 0.0) > 0
    ]
    me_pct = float(me.get("pct") or 0.0)
    # A sampled verdict is a rough share: show a whole number and say how far it could move.
    sampled = total < VERDICT_CENSUS_TOTAL
    p = me_pct / 100.0
    margin = round(196.0 * (p * (1.0 - p) / total) ** 0.5) if total else None
    return {
        "me_pct": me_pct,
        "me_pct_display": f"{me_pct:.0f}" if sampled else f"{me_pct:.1f}".rstrip("0").rstrip("."),
        "not_me_display": f"{100.0 - me_pct:.0f}" if sampled else f"{100.0 - me_pct:.1f}".rstrip("0").rstrip("."),
        "sampled": sampled,
        "margin_pts": margin,
        "me_count": int(me.get("count") or 0),
        "total_findings": total,
        "thin_sample": total < VERDICT_THIN_TOTAL or int(me.get("count") or 0) < VERDICT_THIN_HUMAN_FINDINGS,
        "split": split,
    }


def build_share_card(report):
    """Everything both share cards need, picked deterministically from the audit."""
    arch = report.get("archetype") or {}
    primary = arch.get("primary") or {}
    runner = arch.get("runner_up") or {}
    ch = report.get("chronotype") or {}
    sess = report.get("session") or {}
    code = (arch.get("builder_code") or {}).get("code") or primary.get("code") or ""
    order = ARCHETYPE_ORDER.index(primary["id"]) + 1 if primary.get("id") in ARCHETYPE_ORDER else None

    verdict = build_verdict(report)
    cands = _stat_candidates(report)
    picked = []
    for c in cands:
        if c["id"].split("_")[0] in {p["id"].split("_")[0] for p in picked}:
            continue
        picked.append(c)
        if len(picked) == (2 if verdict else 3):
            break
    stats = [{"value": p["value"], "label": p["label"], "id": p["id"]} for p in picked]
    if verdict:
        stats.insert(1 if stats else 0, {"value": f"{verdict['not_me_display']}%", "label": "of what went wrong wasn’t me", "id": "verdict"})

    roast = ((report.get("fun_addon") or {}).get("roast_line") or "").strip()
    if ": " in roast and roast[:_ROAST_PREFIX_CHARS].isupper():
        roast = roast.split(": ", 1)[1]

    return {
        "code": code,
        "sign_number": order,
        "sign_total": len(ARCHETYPE_ORDER),
        "sun": {"id": primary.get("id"), "name": primary.get("name"), "fit": primary.get("affinity_score")},
        "rising": {"id": runner.get("id"), "name": runner.get("name"), "fit": runner.get("score")} if runner.get("id") else None,
        "moon": {"name": ch.get("label"), "night_pct": ch.get("night_pct"), "peak_hour": ch.get("peak_hour_label")} if ch.get("has_heatmap") and ch.get("label") else None,
        "stats": stats,
        "stat_candidates": cands,
        "verdict": verdict,
        "roast": roast,
        "meta": f"{int(sess.get('human_turns') or 0):,} prompts · {int(sess.get('active_days') or 0)} days",
    }


def build_praxos_bridge(report, limit=3):
    """The person's own measured leaks, each with a free fix and what Praxos does about it."""
    m = report.get("metrics") or {}
    mt = report.get("multitasking") or {}
    out = []

    def add(key, score, number, leak, today, praxos):
        out.append({"id": key, "score": round(float(score), 2), "number": number, "leak": leak, "today": today, "praxos": praxos})

    unans = _num(m, "unanswered_pct")
    asks = _num(m, "agent_prompts_total", 0.0) or 0.0
    if unans is not None and asks >= 30 and unans >= 20:
        add(
            "open_asks", unans / 12.0, f"{unans:.0f}%",
            f"of the {_fmt_int(asks)} things your agents asked you never got an answer",
            "Tell agents to offer two or three options with a default, so silence still resolves to something.",
            "With Praxos an agent can leave you a note that reaches you outside the session, instead of a question buried in its reply.",
        )
    rules = _num(m, "missing_standing_policy_count")
    if rules is None and _num(m, "missing_standing_policy_pct") is not None and asks:
        rules = asks * _num(m, "missing_standing_policy_pct") / 100.0
    if rules is not None and rules >= 10:
        add(
            "repeated_rules", 1.5 + rules / 120.0, _fmt_int(rules),
            "asks were for a rule you had already given",
            "Paste the rules above into CLAUDE.md or AGENTS.md. That fixes this repo.",
            "Praxos remembers a decision once, and any session on any machine can ask for it.",
        )
    peak = _num(mt, "peak_distinct_1h")
    c3 = _num(mt, "concurrent_3plus_pct", 0.0) or 0.0
    if peak is not None and peak >= 3 and c3 >= 10:
        add(
            "blind_parallel", 1.0 + c3 / 20.0, _fmt_int(peak),
            "sessions active in one hour, none of them aware of the others",
            "Give each session one branch or folder to own, and say so in its first prompt.",
            "Praxos lists your live sessions, in every tool, and lets one leave a note for another.",
        )
    nr = _num(m, "never_resumed_count")
    if nr is not None and nr >= 5:
        add(
            "cold_threads", 0.8 + nr / 40.0, _fmt_int(nr),
            "threads you switched away from and never came back to",
            "Before you switch, have the agent write a three-line next step into the repo.",
            "Praxos keeps each session linked to the commits it produced, and can reload one where you stopped.",
        )
    comp = _num(m, "compaction_count")
    if comp is not None and comp >= 5:
        add(
            "compactions", 0.6 + comp / 40.0, _fmt_int(comp),
            "compactions, each one a chance to lose a decision",
            "Ask for a written-versus-queued summary before every compaction.",
            "Praxos keeps the session outside the context window, so what was decided before a compaction can be looked up again.",
        )
    lg = _num(m, "long_gap_pct")
    if lg is not None and lg >= 8 and not any(o["id"] == "cold_threads" for o in out):
        add(
            "cold_returns", 0.5 + lg / 10.0, f"{lg:.0f}%",
            "of your replies came more than three hours after the agent stopped",
            "End each working block by asking for the one next action.",
            "Praxos can reload a past session with its context, on this machine or another one.",
        )
    out.sort(key=lambda o: -o["score"])
    return out[:limit]


# ---------------------------------------------------------------------------
# Tensions: a hard number, then the neighbouring number that redeems it (or pointedly does not)
# ---------------------------------------------------------------------------


def build_tensions(report):
    """Paired facts in the person's own counts: a hard number, then the thing next to it that makes it funny.

    Second person. The agent writing the reading gets these as `facts_in_tension`; the page does not print them.
    """
    m = report.get("metrics") or {}
    fp = report.get("prompt_fingerprint") or {}
    ch = report.get("chronotype") or {}
    fv = report.get("facet_values") or {}
    out = []

    def add(tid, setup, punch):
        out.append({"id": tid, "line": f"{setup} {punch}"})

    def pct(v):
        return f"{v:.0f}%" if v >= 1 else "under 1%"

    pol, soft, phrase = _num(fp, "politeness_pct"), _num(fp, "soft_ask_pct"), fp.get("soft_ask_phrase") or "could you"
    if pol is not None and soft is not None and pol < 6.0 and (_num(m, "human_count", 0.0) or 0.0) >= 25:
        setup = f"You say please in {pct(pol)} of your prompts."
        if soft >= max(5.0, 3.0 * pol):
            add("please", setup, f"At least you say “{phrase}”: {pct(soft)}.")
        elif soft < 3.0 and soft < pol:
            add("please", setup, f"You say “{phrase}” even less.")

    go, stop, cuts = fv.get("go"), fv.get("stop"), fv.get("cuts_per_100")
    if go and cuts and go >= 3 * max(1, stop or 0) and cuts >= 4.0:
        add("leash", f"You tell it to go, {int(go)} times to {int(stop or 0)}.", f"And then you don’t let it: you cut into one run in {round(100.0 / cuts)}.")
    elif stop and go is not None and stop > go and cuts is not None and cuts < 3.0:
        add("leash", f"You said stop here {int(stop)} times and go {int(go)}.", "Then you left it alone anyway.")

    unans, back = _num(m, "unanswered_pct"), _num(m, "resurfaced_nonclean_pct")
    if unans is not None and unans >= 30 and back is not None:
        setup = f"{unans:.0f}% of what your agents asked you got no answer."
        if back >= 50:
            add("asks", setup, f"You did come back to {back:.0f}% of the ones you skipped.")
        elif back < 25:
            add("asks", setup, f"You came back to {pct(back)} of those. The rest are still waiting.")

    skim, tried = fv.get("skim_pct"), fv.get("tried_pct")
    if skim is not None and skim >= 25 and tried is not None:
        setup = f"{skim:.0f}% of your replies came faster than the output could be read."
        add("reading", setup, f"At least you try it: {tried:.0f}% of your replies say so." if tried >= 8 else f"You don’t often say you tried it, either: {pct(tried)}.")

    night, morning = _num(ch, "night_pct"), _num(ch, "morning_pct")
    if night is not None and morning is not None and night >= 25 and morning < 5:
        add("hours", f"{night:.0f}% of your prompts are sent after 22:00. Mornings get {pct(morning)}.", "At least it’s consistent.")
    return out
