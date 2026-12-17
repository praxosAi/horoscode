"""The guided run: the questions, handing excerpts to an agent, and opening the page."""

import json
import os
import stat
import sys
import tempfile
import unittest

os.environ["PRAXOS_AUDIT_NO_OPEN"] = "1"  # never open a browser from the test suite
os.environ["PRAXOS_AUDIT_SUBMIT_URL"] = "http://127.0.0.1:9/submit"  # never reach the real collector
import tempfile as _t
os.environ["PRAXOS_AUDIT_STATE_DIR"] = _t.mkdtemp()  # never touch the real "sent today" marker
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from praxos_audit import guide
from praxos_audit.cli import main


def answers(*replies):
    it = iter(replies)
    return lambda prompt="": next(it)


class TestQuestions(unittest.TestCase):
    """At a terminal the type comes first; then the reading and the numbers. Enter means no reading, and send."""

    def test_enter_twice_is_no_reading_and_send(self):
        self.assertEqual(guide.ask_after(["claude"], input_fn=answers("", ""), out=lambda *_: None), (None, None, True))

    def test_reading_depths_and_keeping_the_numbers(self):
        self.assertEqual(guide.ask_after(["claude"], input_fn=answers("y", "y"), out=lambda *_: None), ("light", "claude", False))
        self.assertEqual(guide.ask_after(["claude", "codex"], input_fn=answers("full", "2", ""), out=lambda *_: None), ("full", "codex", True))

    def test_no_agent_means_no_reading_question(self):
        said = []
        self.assertEqual(guide.ask_after([], input_fn=answers(""), out=said.append), (None, None, True))
        self.assertFalse(any("reading" in s for s in said))
        self.assertTrue(any("go to Praxos" in s for s in said))

    def test_the_numbers_question_is_skipped_when_a_flag_already_decided(self):
        self.assertEqual(guide.ask_after(["claude"], ask_send=False, input_fn=answers(""), out=lambda *_: None), (None, None, None))

    def test_a_saved_reading_is_mentioned(self):
        said = []
        guide.ask_after(["claude"], saved_age="yesterday", input_fn=answers("", ""), out=said.append)
        self.assertTrue(any("yesterday" in s for s in said))

    def test_ask_and_open_report(self):
        self.assertEqual(guide.ask("q", [("a", ""), ("b", "")], default=2, input_fn=answers("x", "9", "no"), out=lambda *_: None), 2)
        self.assertFalse(guide.open_report("anything.html"))


class TestHandingToAnAgent(unittest.TestCase):
    def _fake_agent(self, body):
        d = tempfile.mkdtemp()
        script = os.path.join(d, "fakeagent")
        with open(script, "w") as fh:
            fh.write("#!" + sys.executable + "\n" + body)
        os.chmod(script, os.stat(script).st_mode | stat.S_IEXEC)
        return d

    def _with_fake(self, body, fn):
        d = self._fake_agent(body)
        old_path, old_agents = os.environ["PATH"], dict(guide.AGENTS)
        os.environ["PATH"] = d + os.pathsep + old_path
        guide.AGENTS["fakeagent"] = ("Fake Agent", lambda exe, folder: [exe, "go"])
        try:
            return fn()
        finally:
            os.environ["PATH"] = old_path
            guide.AGENTS.clear()
            guide.AGENTS.update(old_agents)

    @unittest.skipIf(os.name == "nt", "the fake agent is a unix script")
    def test_success_needs_a_fresh_findings_file(self):
        deep = tempfile.mkdtemp()
        with open(os.path.join(deep, "findings.json"), "w") as fh:
            fh.write('{"stale": true}')
        wrote = self._with_fake('import json\njson.dump({"findings": []}, open("findings.json", "w"))\n', lambda: guide.run_agent("fakeagent", deep, out=lambda *_: None))
        self.assertTrue(wrote)
        self.assertEqual(json.load(open(os.path.join(deep, "findings.json"))), {"findings": []})
        with open(os.path.join(deep, "findings.json"), "w") as fh:
            fh.write('{"stale": true}')
        self.assertFalse(self._with_fake("pass\n", lambda: guide.run_agent("fakeagent", deep, out=lambda *_: None)))

    @unittest.skipIf(os.name == "nt", "the fake agent is a unix script")
    def test_full_command_line_run_with_an_agent(self):
        rows = []
        for i in range(40):
            rows.append({"type": "user", "timestamp": f"2026-11-28T{10 + i // 6:02d}:{(i % 6) * 10:02d}:00Z", "message": {"content": f"fix item {i}, also update the docs"}})
            rows.append({"type": "assistant", "timestamp": f"2026-11-28T{10 + i // 6:02d}:{(i % 6) * 10 + 2:02d}:00Z", "message": {"content": [{"type": "text", "text": f"Done with {i}. Deploy too?"}]}})
        work = tempfile.mkdtemp()
        log = os.path.join(work, "ffffffff-test.jsonl")
        with open(log, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows))
        agent = 'import json\njson.dump({"findings": [], "repeated_rules": [{"rule": "Update the docs with every fix.", "said": "also update the docs", "times": 3}], "asks": {}}, open("findings.json", "w"))\n'
        old = os.getcwd()
        os.chdir(work)
        try:
            code = self._with_fake(agent, lambda: main(["--jsonl", log, "--mode", "light", "--agent", "fakeagent", "--out", "page.html", "--json-out", "page.json"]))
        finally:
            os.chdir(old)
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(os.path.join(work, "praxos-audit-deep", "TASK.md")))
        report = json.load(open(os.path.join(work, "page.json")))
        self.assertEqual(report["session"]["audit_depth"], "sampled")
        self.assertEqual(report["standing_rules"][0]["said"], "also update the docs")
        self.assertGreater(os.path.getsize(os.path.join(work, "page.html")), 10_000)


if __name__ == "__main__":
    unittest.main()


class TestRedaction(unittest.TestCase):
    """Secrets are assembled at run time so this file never holds anything that looks like one."""

    def test_common_secret_shapes_are_removed_and_plain_sentences_are_not(self):
        from praxos_audit.ingest import SECRET_REDACT_RE as R

        body = "abcDEF123456" + "ghiJKL7890mnop"
        secrets = [
            "AWS_SECRET_ACCESS_KEY=" + body, '"api_key": "' + body[:16] + '"', '"access_token":"' + body[:14] + '"',
            "postgres://admin:" + "hunter2pw" + "@db.internal:5432/app", "https://user:" + body[:10] + "@github.com/o/r.git",
            "sk" + "_live_" + body, "sk" + "-" + body, "gh" + "p_" + body, "npm" + "_" + body, "glpat" + "-" + body,
            "Authorization: Basic " + "dXNlcjpwYXNzd29yZA==", "password=" + "hunter2!", "curl -u admin:" + "hunter2" + " https://x", "px" + "hm_" + "abc12345",
        ]
        for s in secrets:
            self.assertNotEqual(R.sub("[redacted]", s), s, s[:24])
        self.assertNotIn("hunter2pw", R.sub("[redacted]", secrets[3]))
        for plain in ["the token count went over the limit", "password reset flow: user clicks the link", "pass key=value pairs to the function", "the secret to this is patience"]:
            self.assertEqual(R.sub("[redacted]", plain), plain)


class TestPickingAcrossAgents(unittest.TestCase):
    def test_every_agent_keeps_a_share_even_when_one_logs_far_more(self):
        from praxos_audit.adapters import pick_sessions

        found = [{"tool": "claude", "bytes": 20_000_000 + i, "path": f"c{i}"} for i in range(90)]
        found += [{"tool": "codex", "bytes": 200_000 + i, "path": f"x{i}"} for i in range(30)]
        found += [{"tool": "hermes", "bytes": 60_000, "path": "h0"}]
        kept = pick_sessions(found, 60)
        count = lambda t: sum(1 for s in kept if s["tool"] == t)
        self.assertEqual(len(kept), 60)
        self.assertEqual(count("hermes"), 1)
        self.assertGreaterEqual(count("codex"), 14)
        self.assertGreaterEqual(count("claude"), 40)
        self.assertEqual(len(pick_sessions(found[:10], 60)), 10)
        self.assertEqual(len({s["path"] for s in kept}), 60)


class TestSendingNumbers(unittest.TestCase):
    def _collector(self):
        import threading
        from wsgiref.simple_server import WSGIRequestHandler, make_server

        store = os.path.join(tempfile.mkdtemp(), "submissions.jsonl")
        os.environ["PRAXOS_AUDIT_STORE"] = store
        from collector.app import app

        class Quiet(WSGIRequestHandler):
            def log_message(self, *a):
                pass

        server = make_server("127.0.0.1", 0, app, handler_class=Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/submit", store

    def setUp(self):
        os.environ["PRAXOS_AUDIT_STATE_DIR"] = tempfile.mkdtemp()

    def test_an_agent_that_did_not_ask_is_told_to(self):
        import contextlib, io
        from unittest import mock

        out = io.StringIO()
        with mock.patch.object(guide, "at_a_terminal", return_value=False), mock.patch("praxos_audit.cli.discover_sessions") as find, contextlib.redirect_stdout(out):
            self.assertEqual(main([]), 2)
            self.assertEqual(main(["--prepare-deep", "d", "--light"]), 2)
        find.assert_not_called()
        self.assertIn("ask the user first", out.getvalue())

    def _rows(self):
        rows = []
        for i in range(30):
            rows.append({"type": "user", "timestamp": f"2026-11-28T{10 + i // 6:02d}:{(i % 6) * 10:02d}:00Z", "message": {"content": f"fix item {i}"}})
            rows.append({"type": "assistant", "timestamp": f"2026-11-28T{10 + i // 6:02d}:{(i % 6) * 10 + 2:02d}:00Z", "message": {"content": [{"type": "text", "text": "Done."}]}})
        work = tempfile.mkdtemp()
        log = os.path.join(work, "eeeeeeee-test.jsonl")
        with open(log, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows))
        return work, log

    def test_send_posts_only_the_numbers_block_and_the_page_says_so(self):
        sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
        url, store = self._collector()
        old = os.environ["PRAXOS_AUDIT_SUBMIT_URL"]
        os.environ["PRAXOS_AUDIT_SUBMIT_URL"] = url
        self.addCleanup(lambda: os.environ.__setitem__("PRAXOS_AUDIT_SUBMIT_URL", old))
        work, log = self._rows()
        self.assertEqual(main(["--jsonl", log, "--send", "--out", os.path.join(work, "p.html"), "--json-out", os.path.join(work, "p.json")]), 0)
        main(["--jsonl", log, "--send", "--out", os.path.join(work, "p2.html")])  # a rebuild the same day
        lines = open(store).read().splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(set(row), {"day", "device", "code", "payload"})
        from praxos_audit.telemetry import identity

        mine = identity()
        self.assertEqual(row["code"], mine["code"])
        self.assertNotEqual(row["device"], mine["device"])  # the server keeps only a hash
        self.assertEqual(len(row["device"]), 64)
        self.assertEqual(oct(os.stat(os.path.join(os.environ["PRAXOS_AUDIT_STATE_DIR"], "device.json")).st_mode & 0o777), "0o600")
        self.assertIn(mine["code"][:4] + "-" + mine["code"][4:], open(os.path.join(work, "p.html"), encoding="utf-8").read())
        self.assertEqual(row["payload"]["sessions"], {"claude": 1})
        self.assertNotIn("fix item", lines[0])
        self.assertTrue(json.load(open(os.path.join(work, "p.json")))["numbers_sent"])
        self.assertIn("were sent to Praxos the day this page was built", open(os.path.join(work, "p.html"), encoding="utf-8").read())

    def test_nothing_is_sent_without_a_question_or_a_flag(self):
        url, store = self._collector()
        old = os.environ["PRAXOS_AUDIT_SUBMIT_URL"]
        os.environ["PRAXOS_AUDIT_SUBMIT_URL"] = url
        self.addCleanup(lambda: os.environ.__setitem__("PRAXOS_AUDIT_SUBMIT_URL", old))
        work, log = self._rows()
        main(["--jsonl", log, "--out", os.path.join(work, "p.html")])
        main(["--jsonl", log, "--no-send", "--out", os.path.join(work, "p.html")])
        self.assertFalse(os.path.exists(store))

    def test_an_unreachable_server_does_not_break_the_run(self):
        work, log = self._rows()
        self.assertEqual(main(["--jsonl", log, "--send", "--out", os.path.join(work, "p.html"), "--json-out", os.path.join(work, "p.json")]), 0)
        self.assertFalse(json.load(open(os.path.join(work, "p.json")))["numbers_sent"])


class TestComparingWithEveryone(unittest.TestCase):
    """Totals from the collector: a count, then medians at 8 people, then percentiles and type shares at 20."""

    @staticmethod
    def payloads(n, seed=1):
        import random

        from praxos_audit.facets import FACET_SCALES

        rnd = random.Random(seed)
        out = []
        for i in range(n):
            letters = {ax: round(rnd.uniform(0.2, 0.8), 3) for ax in ("HV", "BS", "AC", "FD")}
            sign = ("H" if letters["HV"] >= 0.5 else "V") + ("B" if letters["BS"] >= 0.5 else "S") + ("A" if letters["AC"] >= 0.5 else "C") + ("F" if letters["FD"] >= 0.5 else "D")
            facets = {k: round(abs(mid + rnd.uniform(-scale, scale)), 3) for k, (mid, scale, _) in FACET_SCALES.items()}
            out.append({"schema_version": 2, "tool_version": "0.6.0", "sign": sign, "letters": letters, "facets": facets, "prompts": 300 + i, "active_days": 20, "sessions": {"claude": 5}, "depth": "pass0_only"})
        return out

    def test_what_the_totals_hold_at_each_size(self):
        from praxos_audit.telemetry import compute_stats, rank

        self.assertEqual(set(compute_stats(self.payloads(5))), {"schema_version", "n"})
        self.assertEqual(set(compute_stats(self.payloads(10))), {"schema_version", "n", "midpoints"})
        big = compute_stats(self.payloads(25))
        self.assertEqual(set(big), {"schema_version", "n", "midpoints", "deciles", "letters", "signs"})
        self.assertEqual(sum(big["signs"].values()), 25)
        self.assertTrue(all(len(v) == 9 for v in big["deciles"].values()))
        small = [p for p in self.payloads(12)]
        for p in small:
            p["prompts"] = 40
        self.assertEqual(compute_stats(small)["n"], 0)  # too little to count as a person
        d = [1, 2, 3, 4, 5, 6, 7, 8, 9]
        self.assertEqual((rank(0, d), rank(5, d), rank(5.5, d), rank(99, d)), (5, 50, 55, 95))

    def test_the_server_answers_and_the_page_shows_where_you_stand(self):
        import threading
        from wsgiref.simple_server import WSGIRequestHandler, make_server

        store = os.path.join(tempfile.mkdtemp(), "submissions.jsonl")
        with open(store, "w") as fh:
            for p in self.payloads(30):
                fh.write(json.dumps({"day": "2026-12-11", "payload": p}) + "\n")
        os.environ["PRAXOS_AUDIT_STORE"] = store
        from collector.app import app

        class Quiet(WSGIRequestHandler):
            def log_message(self, *a):
                pass

        server = make_server("127.0.0.1", 0, app, handler_class=Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        old = os.environ["PRAXOS_AUDIT_SUBMIT_URL"]
        os.environ["PRAXOS_AUDIT_SUBMIT_URL"] = f"http://127.0.0.1:{server.server_port}/submit"
        os.environ["PRAXOS_AUDIT_STATE_DIR"] = tempfile.mkdtemp()
        self.addCleanup(lambda: os.environ.__setitem__("PRAXOS_AUDIT_SUBMIT_URL", old))

        from praxos_audit.telemetry import fetch_stats

        got = fetch_stats()
        self.assertEqual(got["n"], 30)
        self.assertTrue(got["deciles"] and got["midpoints"] and got["signs"])
        self.assertNotIn("payload", json.dumps(got))

        rows = []
        for i in range(40):
            rows.append({"type": "user", "timestamp": f"2026-11-28T{10 + i // 6:02d}:{(i % 6) * 10:02d}:00Z", "message": {"content": f"fix item {i}"}})
            rows.append({"type": "assistant", "timestamp": f"2026-11-28T{10 + i // 6:02d}:{(i % 6) * 10 + 2:02d}:00Z", "message": {"content": [{"type": "text", "text": "Done."}]}})
        work = tempfile.mkdtemp()
        log = os.path.join(work, "dddddddd-test.jsonl")
        with open(log, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows))
        self.assertEqual(main(["--jsonl", log, "--send", "--out", os.path.join(work, "p.html"), "--json-out", os.path.join(work, "p.json")]), 0)
        report = json.load(open(os.path.join(work, "p.json")))
        self.assertEqual(report["comparison"]["n"], 30)
        page = open(os.path.join(work, "p.html"), encoding="utf-8").read()
        self.assertRegex(page, r'"rank": ?\d+')  # each habit gets a rank
        self.assertNotRegex(page, r"30 (people|runs)")  # and the page never says how many have shared

        main(["--jsonl", log, "--no-send", "--out", os.path.join(work, "q.html"), "--json-out", os.path.join(work, "q.json")])
        self.assertNotIn("comparison", json.load(open(os.path.join(work, "q.json"))))  # no consent, no call


class TestCompareWithAFriend(unittest.TestCase):
    def setUp(self):
        import threading
        from wsgiref.simple_server import WSGIRequestHandler, make_server

        self.store = os.path.join(tempfile.mkdtemp(), "submissions.jsonl")
        os.environ["PRAXOS_AUDIT_STORE"] = self.store
        os.environ["PRAXOS_AUDIT_STATE_DIR"] = tempfile.mkdtemp()
        from collector.app import app

        class Quiet(WSGIRequestHandler):
            def log_message(self, *a):
                pass

        server = make_server("127.0.0.1", 0, app, handler_class=Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        old = os.environ["PRAXOS_AUDIT_SUBMIT_URL"]
        os.environ["PRAXOS_AUDIT_SUBMIT_URL"] = self.base + "/submit"
        self.addCleanup(lambda: os.environ.__setitem__("PRAXOS_AUDIT_SUBMIT_URL", old))

    def get(self, path):
        import urllib.error
        import urllib.request

        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_a_code_shows_only_type_and_letters_and_cannot_be_taken_over(self):
        from praxos_audit.telemetry import clean_code, identity, send_numbers

        p = TestComparingWithEveryone.payloads(1)[0]
        me = identity(create=True)
        self.assertTrue(send_numbers(p, ident=me)[0])
        status, got = self.get("/compare/" + me["code"][:4].lower() + "-" + me["code"][4:])
        self.assertEqual(status, 200)
        self.assertEqual(set(got), {"sign", "letters", "prompts", "active_days", "day", "facets"})
        self.assertNotIn("sessions", got)  # which agents someone uses stays private
        self.assertEqual(self.get("/compare/23456789")[0], 404)
        self.assertEqual(clean_code(" 7k2m qx4p "), "7K2MQX4P")
        self.assertIsNone(clean_code("0OIL0OIL"))

        # another computer that picked the same code is refused, then takes a new code and gets through
        thief = {"device": "f" * 32, "code": me["code"], "registered": False}
        ok, _ = send_numbers(p, ident=thief)
        self.assertTrue(ok)
        self.assertNotEqual(thief["code"], me["code"])
        rows = [json.loads(l) for l in open(self.store)]
        self.assertEqual([r["code"] for r in rows], [me["code"], thief["code"]])

    def test_one_computer_counts_once_in_the_totals(self):
        from praxos_audit.telemetry import identity, send_numbers

        ps = TestComparingWithEveryone.payloads(9)
        me = identity(create=True)
        for p in ps[:3]:
            send_numbers(p, ident=me)
        for i, p in enumerate(ps[3:]):
            send_numbers(p, ident={"device": f"{i:032x}", "code": f"2222222{'23456789'[i]}", "registered": False})
        self.assertEqual(self.get("/stats")[1]["n"], 7)


class TestLeavingOutAutomatedSessions(unittest.TestCase):
    def _session(self, d, name, tool, lines):
        p = os.path.join(d, name)
        with open(p, "w") as fh:
            fh.write("\n".join(json.dumps(x) for x in lines))
        return {"path": p, "tool": tool, "bytes": 60_000}

    def test_headless_subagents_and_routines_are_left_out_and_people_are_not(self):
        from praxos_audit.adapters import drop_automated

        d = tempfile.mkdtemp()
        human = lambda i, text: [{"type": "user", "entrypoint": "cli", "timestamp": "2026-12-01T10:00:00Z", "message": {"content": text}}]
        routine = "Every morning: bump the dependencies in this repo, run the tests, and open a pull request if anything changed. Run 4521."
        resumed = "This session is being continued from a previous conversation that ran out of context. The summary below covers the earlier part."
        found = [
            self._session(d, "a.jsonl", "claude", [{"type": "user", "entrypoint": "sdk-cli", "message": {"content": "go"}}]),
            self._session(d, "b.jsonl", "codex", [{"type": "session_meta", "payload": {"source": {"subagent": {"thread_spawn": {}}}}}]),
            self._session(d, "c.jsonl", "codex", [{"type": "session_meta", "payload": {"source": "exec", "originator": "codex_exec"}}]),
            *[self._session(d, f"r{i}.jsonl", "claude", human(i, routine.replace("4521", str(4521 + i)))) for i in range(3)],
            *[self._session(d, f"s{i}.jsonl", "claude", human(i, resumed)) for i in range(3)],
            *[self._session(d, f"h{i}.jsonl", "claude", human(i, "continue")) for i in range(4)],
            self._session(d, "x.jsonl", "codex", [{"type": "session_meta", "payload": {"source": "cli", "originator": "codex-tui"}}]),
        ]
        kept, counts = drop_automated(found)
        self.assertEqual(counts, {"headless": 2, "subagent": 1, "repeated": 3})
        self.assertEqual(len(kept), 8)  # resumed conversations, short openers and an interactive Codex session stay
