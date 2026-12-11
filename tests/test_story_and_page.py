"""The page's data layer: which scenes exist, what they say, and what is never allowed through."""

import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from praxos_audit import load_input_json, render_html
from praxos_audit.deep import TASK_TEMPLATE, load_findings
from praxos_audit.reading import check_sections, load_reading
from praxos_audit.research_catalog import ARCHETYPES
from praxos_audit.story import PANEL_TITLES, TIPS, TYPE_LINES, build_story, whole_shares
from synthetic_fixtures import SYNTHETIC_ARCHETYPES

ATTACK = '<img src=x onerror="alert(1)"></script><script>alert(2)</script>'


def _report(aid="deep_diver"):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(SYNTHETIC_ARCHETYPES[aid], fh)
    try:
        return load_input_json(fh.name)
    finally:
        os.remove(fh.name)


def _deep_folder(sections):
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "excerpt_01.txt"), "w", encoding="utf-8") as fh:
        fh.write("SESSION x\n\n[2026-12-01 10:00] PERSON: no, that isn't it.\nTry the   other file.\n\n[2026-12-01 10:01] AGENT: It is ready for testing.\n")
    with open(os.path.join(d, "numbers.json"), "w", encoding="utf-8") as fh:
        json.dump({"unusual": ["20 files in a typical session", "1,103 subagents"]}, fh)
    path = os.path.join(d, "findings.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"reading": {"sections": sections}}, fh)
    return path


class TestStory(unittest.TestCase):
    def test_every_type_renders(self):
        for aid, spec in ARCHETYPES.items():
            rep = _report(aid)
            s = build_story(rep)
            self.assertEqual((s["id"], s["code"]), (aid, spec["code"]))
            self.assertEqual(len(s["axes"]), 4)
            self.assertTrue(s["next_door"], aid)
            self.assertLessEqual(len(s["recap"]), 4)
            html = render_html(rep)
            self.assertIsNone(re.search(r"__[A-Z_]+__", html), aid)
            self.assertNotRegex(html, r"(src|href)=\"https?://")
            self.assertLess(len(html), 2_000_000)

    def test_type_lines_can_be_turned_into_first_person(self):
        self.assertEqual(set(TYPE_LINES), {a["code"] for a in ARCHETYPES.values()})
        for line, best, clash in TYPE_LINES.values():
            self.assertNotRegex(line, r"(?i)\byou")
            for text in (best, clash):
                self.assertNotRegex(text, r"\byou|\bYou are|\bYour|\bYou['’]", text)

    def test_scenes_follow_the_data(self):
        rep = _report()
        for k in ("agent_prompts_total", "clean_1pass_pct", "partial_pct", "deferred_pct", "unanswered_pct"):
            rep["metrics"].pop(k, None)
        rep.update(chronotype={}, prompt_fingerprint={}, multitasking={}, praxos_bridge=[], share_card={"verdict": None})
        s = build_story(rep)
        self.assertEqual([x["id"] for x in s["scenes"]], ["start", "prompts", "type", "why", "match", "invite", "share"])
        self.assertEqual(s["level"], 1)
        self.assertIn("Nothing was uploaded", s["details"]["privacy"])

        rep["reading"] = {"sections": [{"title": "The tell", "text": "You ask why. Then you ask again."}]}
        s = build_story(rep)
        ids = [x["id"] for x in s["scenes"]]
        self.assertIn("reading", ids)
        self.assertNotIn("invite", ids)
        self.assertNotIn("Nothing was uploaded", s["details"]["privacy"])

    def test_sentences_agree_with_the_numbers(self):
        def hours(**at):
            grid = [[0] * 24 for _ in range(7)]
            for h, n in at.items():
                grid[0][int(h[1:])] = n
            return build_story(dict(_report(), chronotype={"has_heatmap": True, "heatmap": grid}))["hours"]

        self.assertEqual(hours(h13=50, h23=2)["title"]["you"], "You work in daylight.")
        self.assertEqual(hours(h18=30, h23=25)["title"]["you"], "You start late and finish later.")
        self.assertIn("asleep", hours(h5=30, h20=5)["title"]["you"])
        self.assertEqual(hours(h9=40, h23=30)["title"]["you"], "This is when you build.")

        def verdict(me):
            return build_story(dict(_report(), praxos_bridge=[], share_card={"verdict": {"me_pct": me, "total_findings": 50, "margin_pts": 5, "sampled": True, "split": []}}))["verdict"]

        self.assertEqual(verdict(10.5)["not_me"] + verdict(10.5)["me"], 100)
        self.assertEqual([verdict(v)["title"] for v in (10, 50, 80)], ["Mostly not.", "About half of it.", "More often than not, yes."])

    def test_shares_always_add_up(self):
        for vals in ([40.1, 12.2, 5.6, 42.1], [33.3, 33.3, 33.3, 0], [0, 0, 0, 100], [29.8, 15.8, 1.8, 52.6]):
            self.assertEqual(sum(whole_shares(vals)), 100)
        self.assertIsNone(whole_shares([0, 0, 0, 0]))

    def test_question_squares(self):
        for vals in ([40.1, 12.2, 5.6, 42.1], [29.8, 15.8, 1.8, 52.6], [67.9, 0, 3.6, 28.6], [50.5, 0, 0, 49.5]):
            rep = _report()
            rep["metrics"].update(zip(("agent_prompts_total", "clean_1pass_pct", "partial_pct", "deferred_pct", "unanswered_pct"), [57] + vals))
            a = build_story(rep)["asks"]
            self.assertEqual(sum(q[1] for q in a["squares"]), 100)
            self.assertTrue(all(q[1] >= 0 for q in a["squares"]))
            self.assertLessEqual(abs(a["unanswered"] - vals[3]), 0.5)

    def test_jokes_fit_the_numbers_they_are_about(self):
        from praxos_audit.scoring import build_tensions

        def please(pol, soft):
            out = build_tensions({"metrics": {"human_count": 100}, "prompt_fingerprint": {"politeness_pct": pol, "soft_ask_pct": soft, "soft_ask_phrase": "could you"}})
            return out[0]["line"] if out else None

        self.assertEqual(please(0.5, 10), "You say please in under 1% of your prompts. At least you say “could you”: 10%.")
        self.assertIn("even less", please(3.1, 2.1))
        self.assertIsNone(please(2.0, 2.8))  # "even less" would be false
        self.assertIsNone(please(20, 10))
        jokes = build_tensions({"facet_values": {"go": 169, "stop": 20, "cuts_per_100": 5.2, "skim_pct": 30, "tried_pct": 2}, "chronotype": {"night_pct": 30, "morning_pct": 1}})
        self.assertEqual([j["id"] for j in jokes], ["leash", "reading", "hours"])

    def test_every_matchup_has_its_own_line_from_both_sides(self):
        from praxos_audit.pairs import PAIRS, SELF, pair_line
        from praxos_audit.research_catalog import ARCHETYPE_ORDER, ARCHETYPES
        from praxos_audit.story import TYPE_LINES

        codes = [ARCHETYPES[t]["code"] for t in ARCHETYPE_ORDER]
        self.assertEqual((len(PAIRS), len(SELF)), (120, 16))
        lines = [pair_line(a, b) for a in codes for b in codes]
        self.assertFalse([x for x in lines if "{" in x or re.search(r"(^|\. )(you|they|your|their) ", x)])
        self.assertEqual(len(set(PAIRS.values()) | set(SELF.values())), 136)
        self.assertFalse(set(lines) & {x for t in TYPE_LINES.values() for x in t})
        self.assertEqual(pair_line("HBCF", "HSCF"), "Fast talkers, both of you. They stick to the subject. You change it.")
        self.assertEqual(pair_line("HSCF", "HBCF"), "Fast talkers, both of you. You stick to the subject. They change it.")

    def test_saved_images_never_speak_in_the_first_person(self):
        import re

        page = open(os.path.join(os.path.dirname(__file__), "..", "praxos_audit", "template.html"), encoding="utf-8").read()
        cards = page[page.index("const CARDS = {"):page.index("const usable = ")]
        words = " ".join(re.findall(r"'[^']*'|`[^`]*`", cards))
        self.assertIsNone(re.search(r"\b(I|I’m|my|My|me|Me)\b(?!\.)", words), words)

    def test_every_tip_the_scoring_can_pick_has_copy(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "praxos_audit", "scoring.py"), encoding="utf-8") as fh:
            src = fh.read()
        body = src[src.index("def build_praxos_bridge"): src.index("def build_tensions")]
        self.assertEqual(set(re.findall(r"add\(\s*\"(\w+)\"", body)), set(TIPS))


class TestReadingChecks(unittest.TestCase):
    def test_real_quotes_and_numbers_pass_and_invented_ones_do_not(self):
        path = _deep_folder([
            {"title": "The tell", "headline": "You say “that isn’t it”", "short": "Often.", "text": 'You typed "Try the other file." It had said "ready for testing".', "quote": {"text": "no, that isn't it. Try the other file.", "excerpt": "01"}, "number": {"value": "1,103", "label": "subagents"}},
            {"title": "The catch", "headline": "You typed “burn it down”", "text": 'You said "burn it all down now" 77 times.', "quote": {"text": "It is ready for testing.", "excerpt": "01"}, "number": {"value": "999", "label": "made up"}},
        ])
        good, bad = load_findings(path)["reading"]["sections"]
        self.assertEqual(good["quote"], "no, that isn't it. Try the other file.")
        self.assertEqual(good["number"]["value"], "1,103")
        self.assertIn("headline", good)
        self.assertIn("“ready for testing”", good["text"])
        self.assertNotIn("quote", bad)  # the agent said it, not the person
        self.assertNotIn("number", bad)
        self.assertNotIn("headline", bad)
        self.assertNotRegex(bad["text"], "[\"“”]")
        warnings = " ".join(load_findings(path)["warnings"])
        self.assertIn("77", warnings)

    def test_older_readings_get_a_picture_from_their_own_quotes(self):
        (s,) = load_findings(_deep_folder([{"title": "The part you won't like", "text": 'You typed "Try the other file." again.'}]))["reading"]["sections"]
        self.assertEqual(s["quote"], "Try the other file.")
        panel = build_story(dict(_report(), reading={"sections": [s, s]}))["reading"][1]
        self.assertEqual((panel["title"], panel["visual"]["kind"]), ("The catch", "quote"))

    def test_malformed_sections_are_dropped(self):
        for raw in (None, "x", [None, 3, {}, {"text": 5}, {"title": "t", "text": " "}]):
            self.assertEqual(check_sections(raw)[0], [])
        self.assertEqual(len(check_sections([{"title": 4, "text": "ok", "quote": 7, "number": "9", "headline": []}])[0]), 1)

    def test_hand_written_reading_needs_the_reviewed_flag(self):
        for reviewed in (True, False):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
                json.dump({"reviewed": reviewed, "sections": [{"title": "t", "text": "You said “go on then”.", "quote": "go on then"}]}, fh)
            s = load_reading(fh.name)["sections"][0]
            os.remove(fh.name)
            self.assertEqual("quote" in s, reviewed)
            self.assertEqual("“" in s["text"], reviewed)

    def test_prompt_asks_for_the_titles_the_page_uses(self):
        for title in ("How you work", "The tell", *PANEL_TITLES.values()):
            self.assertIn(f'"{title}"', TASK_TEMPLATE)
        self.assertIn('"headline"', TASK_TEMPLATE.format(n=3, rebuild="x"))


class TestPageSafety(unittest.TestCase):
    def test_nothing_in_the_data_becomes_markup(self):
        rep = _report()
        rep["person_name"] = ATTACK
        rep["reading"] = {"sections": [{"title": ATTACK, "headline": ATTACK, "short": ATTACK, "text": ATTACK, "quote": ATTACK, "number": {"value": ATTACK, "label": ATTACK}}] * 3}
        rep["standing_rules"] = [{"text": ATTACK + "__ART_JSON__", "said": ATTACK}]
        html = render_html(rep)
        self.assertNotIn("<img src=x", html)
        self.assertEqual(html.count("</script>"), 4)
        self.assertIn("__ART_JSON__", html)  # a placeholder name inside somebody's text stays text
        self.assertEqual(json.loads(re.search(r'id="story-data"[^>]*>(.*?)</script>', html, re.S).group(1))["reading"][0]["headline"], ATTACK)


if __name__ == "__main__":
    unittest.main()
