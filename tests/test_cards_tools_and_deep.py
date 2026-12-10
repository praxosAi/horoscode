"""Share-card payload, multi-tool ingestion, and the sampled deep pass."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from praxos_audit import analyze_jsonl_files, render_html
from praxos_audit.adapters import detect_format, discover_sessions, iter_rows, session_id
from praxos_audit.deep import apply_deep_findings, load_findings, prepare_deep
from praxos_audit.research_catalog import ARCHETYPES, CODE_TO_ARCHETYPE
from praxos_audit.scoring import build_praxos_bridge, build_share_card


FAKE_KEY = "sk-" + "abcdefghijklmnop"  # assembled so no credential-shaped literal sits in the source


def _write_jsonl(rows, name):
    d = tempfile.mkdtemp()
    path = os.path.join(d, name)
    with open(path, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    return path


def _claude_session(n_turns=30):
    rows = []
    for i in range(n_turns):
        ts = f"2026-11-28T{10 + i // 6:02d}:{(i % 6) * 10:02d}:00Z"
        ts2 = f"2026-11-28T{10 + i // 6:02d}:{(i % 6) * 10 + 2:02d}:00Z"
        text = "wait, why did it skip the migration?" if i % 4 == 0 else f"Please fix item {i}.\n\nAlso update the docs."
        rows.append({"type": "user", "timestamp": ts, "message": {"content": text}})
        rows.append({"type": "assistant", "timestamp": ts2, "message": {"content": [{"type": "tool_use", "name": "Bash"}]}})
        rows.append({"type": "assistant", "timestamp": ts2, "message": {"content": [{"type": "tool_use", "name": "Edit"}]}})
        rows.append({"type": "assistant", "timestamp": ts2, "message": {"content": [{"type": "text", "text": f"Done with item {i}. Should I also deploy?"}]}})
    return rows


class TestAdapters(unittest.TestCase):
    def test_codex_and_antigravity_rows_become_claude_shaped(self):
        codex = _write_jsonl(
            [
                {"type": "session_meta", "timestamp": "2026-08-23T20:33:18Z", "payload": {}},
                {"type": "response_item", "timestamp": "2026-08-23T20:33:19Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>cwd</environment_context>"}]}},
                {"type": "response_item", "timestamp": "2026-08-23T20:33:20Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "add a health check"}]}},
                {"type": "response_item", "timestamp": "2026-08-23T20:33:25Z", "payload": {"type": "custom_tool_call", "name": "shell"}},
                {"type": "response_item", "timestamp": "2026-08-23T20:33:30Z", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Added."}]}},
                {"type": "event_msg", "timestamp": "2026-08-23T20:40:00Z", "payload": {"type": "context_compacted"}},
            ],
            "rollout-2026-08-23T20-33-18-01a030f8-ab52-7042-9536-c7e86c57295b.jsonl",
        )
        self.assertEqual(detect_format(codex), "codex")
        self.assertEqual(session_id(codex), "01a030f8")
        rows = list(iter_rows(codex))
        self.assertEqual([r["type"] for r in rows], ["user", "assistant", "assistant", "user"])
        self.assertTrue(rows[-1].get("isCompactSummary"))
        self.assertEqual(rows[1]["message"]["content"][0]["name"], "Bash")
        rep = analyze_jsonl_files([codex], label="codex")
        self.assertEqual(rep["session"]["human_turns"], 1)
        self.assertEqual(rep["session"]["assistant_turns"], 1)

        agy = _write_jsonl(
            [
                {"type": "USER_INPUT", "created_at": "2026-12-01T10:00:00Z", "content": "<USER_REQUEST>\nrename the module\n</USER_REQUEST><ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>"},
                {"type": "PLANNER_RESPONSE", "created_at": "2026-12-01T10:00:20Z", "content": "Renamed.", "tool_calls": [{"name": "run_command"}]},
            ],
            "transcript.jsonl",
        )
        self.assertEqual(detect_format(agy), "antigravity")
        rows = list(iter_rows(agy))
        self.assertEqual(rows[0]["message"]["content"][0]["text"], "rename the module")
        self.assertEqual(rows[1]["message"]["content"][1]["name"], "Bash")
        self.assertEqual(rows[1]["message"]["stop_reason"], "tool_use")

    def test_gemini_pi_and_hermes_are_read_with_edits_stops_and_interrupts(self):
        d = tempfile.mkdtemp()
        gem = os.path.join(d, "session-2026-02-26T00-28-c11462ec.json")
        with open(gem, "w") as fh:
            json.dump({"sessionId": "x", "messages": [
                {"type": "user", "timestamp": "2026-02-26T00:28:00Z", "content": "fix the parser"},
                {"type": "gemini", "timestamp": "2026-02-26T00:28:30Z", "content": "On it.", "toolCalls": [
                    {"name": "replace", "args": {"file_path": "/repo/a.py"}, "status": "success"},
                    {"name": "run_shell_command", "args": {"command": "git commit -m x"}, "status": "cancelled"}]},
                {"type": "gemini", "timestamp": "2026-02-26T00:29:00Z", "content": "Done."},
            ]}, fh)
        self.assertEqual(detect_format(gem), "gemini")
        rows = list(iter_rows(gem))
        self.assertEqual([b.get("name") for b in rows[1]["message"]["content"][1:]], ["Edit", "Bash"])
        self.assertIn("Request interrupted", rows[2]["message"]["content"][0]["text"])
        self.assertEqual(rows[3]["message"]["stop_reason"], "end_turn")

        pi = _write_jsonl([
            {"type": "session", "id": "abc12345", "cwd": "/repo"},
            {"type": "message", "id": "1", "timestamp": "2026-11-01T10:00:00Z", "message": {"role": "user", "content": "add a test"}},
            {"type": "message", "id": "2", "timestamp": "2026-11-01T10:00:20Z", "message": {"role": "assistant", "stopReason": "aborted", "content": [
                {"type": "text", "text": "Writing it."}, {"type": "toolCall", "name": "write", "arguments": {"path": "t.py", "content": "x"}}]}},
        ], "2026-11-01_abc12345.jsonl")
        self.assertEqual(detect_format(pi), "pi")
        rows = list(iter_rows(pi))
        self.assertEqual(rows[1]["message"]["content"][1]["input"]["file_path"], "/repo/t.py")
        self.assertIn("Request interrupted", rows[2]["message"]["content"][0]["text"])

        import sqlite3

        db = os.path.join(d, "state.db")
        con = sqlite3.connect(db)
        con.execute("create table sessions (id text, cwd text, started_at real, last_activity_at real)")
        con.execute("create table messages (id integer primary key, session_id text, role text, content text, tool_calls text, finish_reason text, timestamp real)")
        con.execute("insert into sessions values ('s1', '/repo', 1796000000, 1796000900)")
        for i in range(4):
            con.execute("insert into messages (session_id, role, content, tool_calls, finish_reason, timestamp) values ('s1','user',?,null,null,?)", (f"please do step {i}", 1796000000 + i * 100))
            con.execute("insert into messages (session_id, role, content, tool_calls, finish_reason, timestamp) values ('s1','assistant','ok',?,?,?)",
                        (json.dumps([{"function": {"name": "terminal", "arguments": json.dumps({"command": "ls"})}}]), "tool_calls", 1796000010 + i * 100))
        con.commit(); con.close()
        found = discover_sessions(days=None, tools=["hermes"], roots={"hermes": db}, min_bytes=100)
        self.assertEqual(len(found), 1)
        rows = list(iter_rows(found[0]["path"]))
        self.assertEqual(sum(1 for r in rows if r["type"] == "user"), 4)
        self.assertEqual(rows[1]["message"]["content"][1]["name"], "Bash")

    def test_windows_paths_and_missing_time_zone_database(self):
        from praxos_audit.adapters import get_tz, is_absolute
        from praxos_audit.facets import _repo_of

        self.assertTrue(is_absolute("C:\\dev\\team\\repo\\a.py"))
        self.assertTrue(is_absolute("/home/m/repo/a.py"))
        self.assertFalse(is_absolute("src/a.py"))
        self.assertEqual(_repo_of("C:\\dev\\team\\work\\app\\src\\a.py"), "C:/dev/team/work/app")
        self.assertIsNone(_repo_of("C:\\dev\\team\\AppData\\Local\\Temp\\x.py"))
        self.assertIsNotNone(get_tz("Not/AZone").utcoffset(None) if hasattr(get_tz("Not/AZone"), "utcoffset") else True)
        self.assertIsNotNone(get_tz("local"))
        win = _write_jsonl([
            {"type": "user", "timestamp": "2026-11-28T10:00:00Z", "message": {"content": "fix it"}},
            {"type": "assistant", "timestamp": "2026-11-28T10:00:20Z", "message": {"stop_reason": "end_turn", "content": [
                {"type": "text", "text": "Done."}, {"type": "tool_use", "name": "Edit", "input": {"file_path": "C:\\dev\\team\\work\\app\\src\\a.py"}}]}},
        ], "dddddddd-win.jsonl")
        rep = analyze_jsonl_files([win], label="win", tz_name="local")
        self.assertEqual(rep["session"]["human_turns"], 1)

    def test_discover_respects_roots_and_size(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "proj"))
        with open(os.path.join(d, "proj", "abcdef12-big.jsonl"), "w") as fh:
            fh.write("x" * 30_000)
        with open(os.path.join(d, "proj", "tiny.jsonl"), "w") as fh:
            fh.write("x")
        found = discover_sessions(days=1, tools=["claude"], roots={"claude": d})
        self.assertEqual([f["sid"] for f in found], ["abcdef12"])

    def test_tool_only_messages_do_not_count_as_agent_turns(self):
        path = _write_jsonl(_claude_session(30), "aaaaaaaa-test.jsonl")
        rep = analyze_jsonl_files([path], label="fold")
        self.assertEqual(rep["session"]["human_turns"], 30)
        self.assertEqual(rep["session"]["assistant_turns"], 30)
        self.assertGreater(rep["metrics"]["compound_prompt_pct"], 50)


class TestShareCard(unittest.TestCase):
    def test_card_without_and_with_verdict(self):
        path = _write_jsonl(_claude_session(40), "bbbbbbbb-test.jsonl")
        rep = analyze_jsonl_files([path], label="card")
        card = build_share_card(rep)
        self.assertEqual(CODE_TO_ARCHETYPE[card["code"]], card["sun"]["id"])
        self.assertIsNone(card["verdict"])
        self.assertLessEqual(len(card["stats"]), 3)
        self.assertFalse(card["roast"].startswith(card["code"]))

        rep["charts"]["friction_attribution"] = [
            {"key": "agent_intrinsic_error", "label": "Agent error", "count": 30, "pct": 60.0},
            {"key": "human_lapse", "label": "Human lapse", "count": 20, "pct": 40.0},
        ]
        card = build_share_card(rep)
        self.assertEqual(card["verdict"]["me_pct_display"], "40")
        self.assertFalse(card["verdict"]["thin_sample"])
        self.assertIn("verdict", [s["id"] for s in card["stats"]])
        html = render_html(rep)
        self.assertIn('"not_me": 60', html)

    def test_every_sign_name_is_unique_and_bridge_is_bounded(self):
        names = [a["name"] for a in ARCHETYPES.values()]
        self.assertEqual(len(names), len(set(names)))
        rep = {"metrics": {"unanswered_pct": 40, "agent_prompts_total": 100, "missing_standing_policy_count": 30, "never_resumed_count": 12, "compaction_count": 9}, "multitasking": {"peak_distinct_1h": 6, "concurrent_3plus_pct": 30}}
        bridge = build_praxos_bridge(rep)
        self.assertEqual(len(bridge), 3)
        for b in bridge:
            self.assertTrue(b["today"] and b["praxos"] and b["number"])


class TestDeepPass(unittest.TestCase):
    def test_prepare_then_merge(self):
        path = _write_jsonl(_claude_session(60), "cccccccc-test.jsonl")
        out = tempfile.mkdtemp()
        manifest = prepare_deep([path], out, n_excerpts=4, excerpt_chars=1500)
        self.assertGreaterEqual(len(manifest), 2)
        self.assertTrue(os.path.exists(os.path.join(out, "TASK.md")))
        with open(os.path.join(out, "excerpt_01.txt")) as fh:
            body = fh.read()
        self.assertIn("PERSON:", body)
        self.assertIn("AGENT:", body)

        owners = ["agent"] * 20 + ["me"] * 8 + ["tooling"] * 6 + ["missing_context"] * 6
        findings = [{"excerpt": "01", "when": "2026-11-28 10:00", "kind": "unanswered_ask" if o == "me" else "rework", "owner": o, "cost": "proven", "what": "Something went wrong " + FAKE_KEY + "."} for o in owners]
        findings.append({"owner": "nobody", "what": "malformed, dropped"})
        fpath = os.path.join(out, "findings.json")
        with open(fpath, "w") as fh:
            json.dump({"findings": findings, "repeated_rules": ["Run migrations in the background."], "asks": {"total": 40, "answered_first_time": 20, "partial": 4, "deferred": 2, "never": 14}}, fh)
        deep = load_findings(fpath)
        self.assertEqual(len(deep["findings"]), 40)
        self.assertNotIn(FAKE_KEY, deep["findings"][0]["what"])

        rep = analyze_jsonl_files([path], label="deep")
        apply_deep_findings(rep, deep)
        self.assertEqual(rep["session"]["audit_depth"], "sampled")
        self.assertEqual(rep["share_card"]["verdict"]["me_pct_display"], "20")
        self.assertEqual(rep["metrics"]["unanswered_pct"], 35.0)
        self.assertEqual(rep["standing_rules"][0]["source"], "session_extracted")
        self.assertEqual(len(rep["historical_receipts"]), 8)
        self.assertIn('"sampled": true', render_html(rep))



class TestSharedNumbers(unittest.TestCase):
    def _report(self):
        return analyze_jsonl_files([_write_jsonl(_claude_session(40), "eeeeeeee-test.jsonl")], label="numbers")

    def test_payload_is_numbers_only_and_validation_is_strict(self):
        from praxos_audit.telemetry import build_numbers, validate_numbers

        n = build_numbers(self._report())
        self.assertEqual(n["schema_version"], 2)
        self.assertEqual(len(n["sign"]), 4)
        self.assertTrue(n["facets"])
        text = json.dumps(n)
        self.assertNotIn("test.jsonl", text)
        self.assertNotIn("migration", text)  # a word from the prompts must never appear
        for bad in (
            dict(n, note="hello"),
            dict(n, sign="ZZZZ"),
            dict(n, facets={"HV.parallel": "lots"}),
            dict(n, facets={"my_repo_name": 3}),
            dict(n, sessions={"C:/secret/path": 1}),
            dict(n, tool_version="1.0; rm -rf"),
            dict(n, prompts=True),
        ):
            with self.assertRaises(ValueError):
                validate_numbers(bad)

    def test_collector_stores_valid_and_rejects_everything_else(self):
        import io

        from collector.app import app
        from praxos_audit.telemetry import build_numbers

        store = os.path.join(tempfile.mkdtemp(), "s.jsonl")
        os.environ["PRAXOS_AUDIT_STORE"] = store

        def call(method, path, body=b""):
            got = {}
            out = app({"REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body), "REMOTE_ADDR": "203.0.113.9", "HTTP_USER_AGENT": "probe"}, lambda s, h: got.update(status=s, headers=dict(h)))
            return got["status"], b"".join(out), got["headers"]

        try:
            good = json.dumps(build_numbers(self._report())).encode()
            self.assertTrue(call("POST", "/submit", good)[0].startswith("204"))
            self.assertTrue(call("OPTIONS", "/submit")[2]["Access-Control-Allow-Origin"] == "*")
            self.assertTrue(call("POST", "/submit", b'{"schema_version": 2, "note": "hi"}')[0].startswith("400"))
            self.assertTrue(call("POST", "/submit", b"not json")[0].startswith("400"))
            self.assertTrue(call("POST", "/submit", b"x" * 20000)[0].startswith("413"))
            os.environ["PRAXOS_AUDIT_DAILY_CAP"] = "1"
            self.assertTrue(call("POST", "/submit", good)[0].startswith("429"))
            os.environ.pop("PRAXOS_AUDIT_DAILY_CAP")
            self.assertTrue(call("POST", "/elsewhere", good)[0].startswith("404"))
            lines = open(store).read().strip().splitlines()
            self.assertEqual(len(lines), 1)
            stored = json.loads(lines[0])
            self.assertEqual(set(stored), {"day", "payload"})
            self.assertNotIn("203.0.113.9", lines[0])
            self.assertNotIn("probe", lines[0])
        finally:
            os.environ.pop("PRAXOS_AUDIT_STORE", None)

    def test_cohort_moves_a_letter_midpoint(self):
        from praxos_audit.facets import FACET_SCALES, _scales
        from praxos_audit.telemetry import build_cohort, build_numbers, load_cohort, read_submissions

        base = build_numbers(self._report())
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "store.jsonl"), "w") as fh:
            for i in range(10):
                p = json.loads(json.dumps(base))
                p["prompts"] = 400
                p["facets"] = {"FD.gap": 300 + i, "HV.parallel": 5 + i}
                fh.write(json.dumps({"day": "2026-12-08", "payload": p}) + "\n")
            fh.write("garbage line\n")
            fh.write(json.dumps({"payload": dict(base, sign="????")}) + "\n")
        good, bad = read_submissions(os.path.join(d, "store.jsonl"))
        self.assertEqual((len(good), bad), (10, 1))
        cohort = build_cohort(good)
        self.assertEqual(cohort["n"], 10)
        self.assertEqual(cohort["midpoints"]["FD.gap"], 304.5)
        path = os.path.join(d, "cohort.json")
        json.dump(cohort, open(path, "w"))
        os.environ["PRAXOS_AUDIT_COHORT"] = path
        try:
            self.assertEqual(load_cohort()["n"], 10)
            self.assertEqual(_scales()["FD.gap"][0], 304.5)
            self.assertEqual(_scales()["AC.leash"][0], FACET_SCALES["AC.leash"][0])  # untouched where the cohort is silent
        finally:
            os.environ.pop("PRAXOS_AUDIT_COHORT", None)
        self.assertIsNone(load_cohort(os.path.join(d, "missing.json")))


if __name__ == "__main__":
    unittest.main()
