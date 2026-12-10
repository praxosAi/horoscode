"""Praxos Session Audit: research-grounded AI session diagnostic and page generator."""

__version__ = "0.3.7"

from .research_catalog import (
    ARCHETYPE_ORDER,
    ARCHETYPES,
    BUILDER_CODE_AXES,
    BUILDER_FAMILIES,
    CODE_TO_ARCHETYPE,
    DIMENSION_ORDER,
    DIMENSIONS,
    RESEARCH_PAPERS,
)
from .scoring import (
    assert_telemetry_privacy,
    build_telemetry_payload,
    classify_archetype,
    compute_builder_code,
    compute_cohort_percentiles,
    score_dimensions,
)
from .ingest import (
    analyze_jsonl_files,
    build_seed_cohort,
    load_audit_report,
    load_input_json,
    load_run_dir,
)
from .render import render_html, write_html

__all__ = [
    "__version__",
    "ARCHETYPE_ORDER",
    "ARCHETYPES",
    "DIMENSION_ORDER",
    "DIMENSIONS",
    "RESEARCH_PAPERS",
    "assert_telemetry_privacy",
    "build_telemetry_payload",
    "classify_archetype",
    "compute_cohort_percentiles",
    "score_dimensions",
    "analyze_jsonl_files",
    "build_seed_cohort",
    "load_audit_report",
    "load_input_json",
    "load_run_dir",
    "render_html",
    "write_html",
]
