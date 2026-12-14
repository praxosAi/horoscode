"""Render an AuditReport dictionary into a self-contained single-file HTML page."""

import base64
from html import escape as html_escape
import json
import os
import re

from .research_catalog import ARCHETYPE_ORDER, LINKS
from .story import all_types, build_story

HERE = os.path.dirname(__file__)
TEMPLATE_PATH = os.path.join(HERE, "template.html")
SMALL_DIR = os.path.join(HERE, "assets", "archetypes")
DUO_DIR = os.path.join(os.path.dirname(__file__), "assets", "archetypes_duo")
CARD_DIR = os.path.join(HERE, "assets", "archetypes_card")
FONT_DIR = os.path.join(HERE, "assets", "fonts")
FONTS = [("Plex", w, f"plex-sans-{w}.woff2") for w in (400, 500, 600, 700)] + [("PlexMono", 400, "plex-mono-400.woff2")]


def _safe_json_for_script_tag(obj):
    raw = json.dumps(obj, ensure_ascii=False)
    # "<" never appears raw, so nothing in the data can open or close a tag
    return raw.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _data_uri(path, mime):
    with open(path, "rb") as fh:
        return f"data:{mime};base64," + base64.b64encode(fh.read()).decode("ascii")


def _art(story):
    """Large portraits only for the reader's type and best match, so the page stays small."""
    def card(tid, kind):
        path = os.path.join(CARD_DIR, f"{tid}__{kind}.jpg")
        return _data_uri(path if os.path.exists(path) else os.path.join(SMALL_DIR, f"{tid}.jpg"), "image/jpeg")

    return {
        "bust": {tid: card(tid, "bust_tall") for tid in {story["id"], story["best"]["id"]}},
        "ink": card(story["id"], "ink_white"),
        "small": {tid: _data_uri(os.path.join(SMALL_DIR, f"{tid}.jpg"), "image/jpeg") for tid in ARCHETYPE_ORDER},
        # line art at a size that prints well on the matchup card, for any pair the reader picks
        "duo": {tid: _data_uri(p, "image/jpeg") for tid in ARCHETYPE_ORDER if os.path.exists(p := os.path.join(DUO_DIR, f"{tid}.jpg"))},
    }


def _font_faces():
    return "\n".join(f"@font-face{{font-family:{fam};font-weight:{w};src:url({_data_uri(os.path.join(FONT_DIR, fn), 'font/woff2')}) format('woff2')}}" for fam, w, fn in FONTS)


def render_html(report):
    """Return the full standalone HTML page for an AuditReport dictionary."""
    with open(TEMPLATE_PATH, encoding="utf-8") as fh:
        tpl = fh.read()
    if "share_card" not in report:
        from .scoring import build_praxos_bridge, build_share_card

        report = dict(report, share_card=build_share_card(report), praxos_bridge=build_praxos_bridge(report))
    from .telemetry import build_numbers

    report = dict(report, numbers=build_numbers(report))  # always rebuilt, so late changes to the report are reflected
    story = build_story(report)
    story["links"]["submit_url"] = os.environ.get("PRAXOS_AUDIT_SUBMIT_URL", LINKS.get("submit_url", ""))
    story["links"]["compare_url"] = story["links"]["submit_url"].rsplit("/", 1)[0] + "/compare" if story["links"]["submit_url"] else ""
    parts = {
        "__PAGE_TITLE__": html_escape(f"{LINKS['product_name']}: {story['type']}"),
        "__PRODUCT__": html_escape(LINKS["product_name"]),
        "__BYLINE__": html_escape(LINKS["byline"]),
        "__FONT_FACES__": _font_faces(),
        "__STORY_JSON__": _safe_json_for_script_tag(story),
        "__TYPES_JSON__": _safe_json_for_script_tag(all_types()),
        "__ART_JSON__": _safe_json_for_script_tag(_art(story)),
    }
    # one pass, so a placeholder name inside somebody's data is never filled in
    return re.sub("|".join(parts), lambda m: parts[m.group(0)], tpl)


def write_html(report, out_path):
    """Write standalone HTML report to disk, creating parent directories if needed."""
    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    html = render_html(report)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return out_path
