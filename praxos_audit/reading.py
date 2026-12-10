"""Check what the user's agent wrote in the reading against the excerpts and numbers it was given.

A quote only reaches the page as a quote if those words are really in the excerpts. A headline number only
reaches the page if it was counted. Everything is length-limited and has credentials removed.
"""

import glob
import json
import os
import re

from .ingest import SECRET_REDACT_RE

TURN_RE = re.compile(r"^\[[^\]\n]*\] (PERSON|AGENT): ", re.M)
QUOTED_RE = re.compile(r"“([^”\n]{1,400})”|\"([^\"\n]{1,400})\"")
NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
LIMITS = {"title": 80, "headline": 110, "short": 320, "text": 1600, "quote": 160}


def _norm(s):
    """Same words, whatever the spacing or the style of quotation mark."""
    s = str(s).replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip()


def _numbers(text):
    return {n.replace(",", "") for n in NUMBER_RE.findall(str(text))}


class Evidence:
    """What the agent was allowed to draw on: the excerpts and numbers.json in the deep-pass folder."""

    def __init__(self, folder):
        self.person, self.everyone, self.counted = "", "", set()
        for path in sorted(glob.glob(os.path.join(glob.escape(folder), "excerpt_*.txt"))):
            with open(path, encoding="utf-8", errors="replace") as fh:
                body = fh.read()
            self.everyone += "\n" + _norm(body)
            parts = TURN_RE.split(body)  # [header, who, text, who, text, ...]
            self.person += "\n" + "\n".join(_norm(t) for who, t in zip(parts[1::2], parts[2::2]) if who == "PERSON")
        self.found = bool(self.everyone)
        path = os.path.join(folder, "numbers.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                self.counted = _numbers(json.dumps(json.load(fh), ensure_ascii=False))

    def person_said(self, words):
        words = _norm(words).strip('"')
        return len(words) >= 2 and words in self.person

    def anyone_said(self, words):
        words = _norm(words).strip('"').rstrip(".,")
        return bool(words) and words.lower() in self.everyone.lower()


def _clean(value, key):
    if not isinstance(value, str):
        return ""
    return SECRET_REDACT_RE.sub("[redacted]", value).strip()[: LIMITS[key]]


def _quotes(text):
    return [a or b for a, b in QUOTED_RE.findall(text)]


def check_sections(sections, evidence=None, reviewed=False):
    """Return (clean sections, warnings). `reviewed` is for readings a person has already checked by hand."""
    ok = (lambda q: True) if reviewed else (evidence.anyone_said if evidence and evidence.found else (lambda q: False))
    out, warnings = [], []
    for s in sections if isinstance(sections, list) else []:
        if not isinstance(s, dict) or not _clean(s.get("text"), "text"):
            continue
        title, text = _clean(s.get("title"), "title"), _clean(s.get("text"), "text")
        row = {"title": title}

        def keep_true_quotes(m):
            words = m.group(1) or m.group(2)
            if ok(words):
                return f"“{words}”"
            if evidence and evidence.found:
                warnings.append(f"{title}: “{words[:60]}” is not in the excerpts, so it is no longer shown as a quote.")
            return words

        row["text"] = QUOTED_RE.sub(keep_true_quotes, text)
        for key in ("headline", "short"):
            value = _clean(s.get(key), key)
            if value and all(ok(q) for q in _quotes(value)):
                row[key] = QUOTED_RE.sub(lambda m: f"“{m.group(1) or m.group(2)}”", value)
            elif value:
                warnings.append(f"{title}: dropped a {key} with a quote that is not in the excerpts.")

        quote = s.get("quote")
        words = _clean(quote.get("text") if isinstance(quote, dict) else quote, "quote").strip('"“”')
        if words:
            if reviewed or (evidence and evidence.person_said(words)):
                row["quote"] = words
            else:
                warnings.append(f"{title}: dropped a quote you did not type.")
        elif evidence and evidence.found:  # readings written before quotes had their own field
            said = next((q for q in _quotes(text) if len(q.split()) >= 4 and len(q) <= LIMITS["quote"] and evidence.person_said(q)), None)
            if said:
                row["quote"] = said

        number = s.get("number")
        if isinstance(number, dict) and str(number.get("value") or "").strip():
            value, label = str(number["value"]).strip()[:12], _clean(number.get("label"), "title")
            known = _numbers(value)
            if label and (reviewed or (evidence and known and known <= evidence.counted)):
                row["number"] = {"value": value, "label": label}
            else:
                warnings.append(f"{title}: dropped the number {value}, which was not counted.")

        if evidence and evidence.found and not reviewed:
            unknown = sorted(_numbers(row.get("short", "") + " " + row["text"]) - evidence.counted - _numbers(evidence.everyone))
            if unknown:
                warnings.append(f"{title}: check these numbers, they are not in the data: {', '.join(unknown)}.")
        out.append(row)
        if len(out) == 6:
            break
    return out, warnings


def load_reading(path):
    """A hand-written reading: {"sections": [...], "reviewed": true} keeps its quotes; without the flag they lose their marks."""
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, dict):
        return None
    sections, _ = check_sections(raw.get("sections"), reviewed=raw.get("reviewed") is True)
    return {"sections": sections} if sections else None
