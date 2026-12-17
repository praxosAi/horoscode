"""Command-line interface for Praxos Session Audit results-to-page generator."""

import argparse
import glob
import json
import os
import sys
import time

from . import guide
from .adapters import TOOLS, detect_format, discover_sessions, drop_automated, keep_own_sessions, local_tz_name, pick_sessions
from .ingest import build_seed_cohort, load_audit_report
from .render import write_html

DEEP_DIR = "praxos-audit-deep"


def rebuild_command(args, auto):
    """The exact command the reading agent should run afterwards: a skill install has no `praxos-audit` on the PATH."""
    script = os.path.abspath(sys.argv[0])
    parts = [sys.executable, script] if os.path.basename(script) == "praxos-audit-cli.py" else ["praxos-audit"]
    parts += ["--deep", os.path.join(os.path.abspath(args.prepare_deep), "findings.json")]
    parts += ["--days", str(args.days)] if auto else ["--jsonl", *map(os.path.abspath, args.jsonl)]
    if auto and args.tools:
        parts += ["--tools", *args.tools]
    if args.name:
        parts += ["--name", args.name]
    if args.send is not None:
        parts.append("--send" if args.send else "--no-send")
    parts += ["--out", os.path.abspath(args.out or "praxos-audit.html")]
    line = " ".join(f'"{p}"' if " " in p or "\\" in p else p for p in parts)
    return line if parts[0] == "praxos-audit" else f"{line}\n\n(In PowerShell, put `& ` in front.)"


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Build your Horoscode page from the coding-agent sessions on this computer."
    )
    src = p.add_mutually_exclusive_group(required=False)
    src.add_argument("--run-dir", help=argparse.SUPPRESS)
    src.add_argument("--run-dirs", nargs="+", help=argparse.SUPPRESS)
    src.add_argument("--jsonl", nargs="+", help="One or more raw session files (Claude Code, Codex CLI or Antigravity)")
    src.add_argument("--input-json", help="Path to a standalone audit_input.json file")
    src.add_argument("--build-cohort", metavar="SUBMISSIONS", help="Turn shared numbers (a JSONL store, a folder of .json files, or one file) into a cohort file of new letter midpoints")
    src.add_argument("--rebuild-seed-cohort", help=argparse.SUPPRESS)

    p.add_argument("--sid", help=argparse.SUPPRESS)
    p.add_argument("--label", help="Custom display label when analyzing raw --jsonl files")
    p.add_argument("--days", type=int, default=30, help="With no source given: audit every session touched in the last N days (default 30)")
    p.add_argument("--tools", nargs="+", choices=TOOLS, help="With no source given: limit discovery to these tools (default: all found)")
    p.add_argument("--max-sessions", type=int, default=None, help="With no source given: read at most N recent sessions, shared between agents (default: all of them)")
    p.add_argument("--mode", choices=["quick", "light", "full"], help="quick: count only. light / full: also hand 6 / 16 excerpts to your agent for a reading. Asked at a terminal when left out; quick otherwise")
    p.add_argument("--agent", choices=["auto", *guide.AGENTS, "none"], default="auto", help="Which agent reads the excerpts for --mode light/full (default: the one found; none = write the excerpts and stop)")
    p.add_argument("--agent-timeout", type=int, default=30, metavar="MINUTES", help="Give up on the agent after this long (default 30)")
    send = p.add_mutually_exclusive_group()
    send.add_argument("--send", dest="send", action="store_const", const=True, default=None, help="Send your numbers (four letters and counts, nothing you typed) to Praxos when done. Asked at a terminal; yes unless you say no")
    send.add_argument("--no-send", dest="send", action="store_const", const=False, help="Keep your numbers on this computer. Agents: only when the person said no")
    p.add_argument("--peek", action="store_true", help="Count and print the type only; write and send nothing. For agents, before they ask")
    p.add_argument("--include-automated", action="store_true", help="Also count sessions a program started: headless runs, subagents, scheduled routines")
    p.add_argument("--no-open", action="store_true", help="Do not open the finished page in the browser")
    p.add_argument("--prepare-deep", metavar="DIR", help="Write a bounded sample of session excerpts plus TASK.md into DIR for your own agent to read")
    p.add_argument("--light", action="store_true", help="With --prepare-deep: 6 excerpts, rules and reading only (about a third of the quota)")
    p.add_argument("--excerpts", type=int, default=None, help="How many excerpts --prepare-deep writes (default 16)")
    p.add_argument("--deep", metavar="FINDINGS_JSON", help=f"Merge the findings.json your agent wrote during the deep pass (found by itself in ./{DEEP_DIR})")
    p.add_argument("--no-deep", action="store_true", help=f"Ignore a findings.json in ./{DEEP_DIR} and only count")
    p.add_argument("--name", help="First name to greet on the page. Left out, the page uses no name")
    p.add_argument("--reading", metavar="JSON", help="A written reading to show on the page: {\"sections\": [{\"title\", \"text\"}], \"reviewed\": true}")
    p.add_argument("--tz", default=None, help="Local timezone for bucketing (default: this machine's zone)")
    p.add_argument("--claude-dir", help="Root ~/.claude/projects directory for +-30m concurrency lookup with --jsonl")
    p.add_argument("--seed-cohort", help="Optional custom seed_cohort.json path")
    p.add_argument("--verify-git", help="Optional repo path to check genuinely open git/PR loops in the last 7 days")
    p.add_argument("--out", help="Output HTML file path (required unless --rebuild-seed-cohort is used)")
    p.add_argument("--json-out", help="Optional path to save normalized AuditReport JSON")
    p.add_argument("--numbers-out", metavar="FILE", help="Also write the shareable numbers (the block at the bottom of the page) to FILE")
    return p.parse_args(argv)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy code page
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    args = parse_args(argv)
    from .telemetry import set_live_cohort

    set_live_cohort(None)  # one run, one comparison

    if args.build_cohort:
        from .telemetry import MIN_COHORT, build_cohort, read_submissions

        good, bad = read_submissions(args.build_cohort)
        cohort = build_cohort(good)
        out = args.out or "cohort.json"
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(cohort, fh, indent=1)
        print(
            f"{len(good)} valid submissions ({bad} rejected, {cohort['n_skipped_small']} too small to count). "
            f"Cohort of {cohort['n']} written to {out} with {len(cohort['midpoints'])} midpoints.\n"
            + (f"Install it by copying to praxos_audit/cohort.json (or set PRAXOS_AUDIT_COHORT)." if cohort["n"] >= MIN_COHORT else f"Below {MIN_COHORT} people, so the tool will keep its hand-set midpoints if you install it.")
        )
        return 0

    if args.rebuild_seed_cohort:
        cohort = build_seed_cohort(args.rebuild_seed_cohort, out_path=args.seed_cohort)
        print(
            f"Rebuilt seed cohort: N={cohort['n_sessions']} sessions across {cohort['n_engineers']} engineers "
            f"({cohort['n_full_calibration']} full calibration runs)."
        )
        return 0

    tz_name = args.tz or local_tz_name()
    sources = None
    if not (args.run_dir or args.run_dirs or args.jsonl or args.input_json):
        # Nobody to ask here (an agent is running this): the question has to have been put to the person first.
        if args.send is None and not args.peek and not guide.at_a_terminal():
            print(guide.ASK_FIRST)
            return 2
        found = discover_sessions(days=args.days, tools=args.tools, min_bytes=50_000)
        if not found:
            print(f"No coding-agent sessions over 50 KB in the last {args.days} days (looked for Claude Code, Codex, Gemini CLI, Antigravity, Hermes and Pi). Try --days 90.", file=sys.stderr)
            return 1
        found, n_other = keep_own_sessions(found)
        if n_other:
            print(f"Left out {n_other} sessions recorded under another account (a teammate's, restored here).")
        if not args.include_automated:
            found, auto = drop_automated(found)
            if auto:
                parts = {"headless": "run headless by a script", "subagent": "subagents an agent started", "repeated": "opened with the same long prompt, like a scheduled routine"}
                print(f"Left out {sum(auto.values())} sessions a program started ({'; '.join(f'{n} {parts[k]}' for k, n in auto.items())}). Add --include-automated to count them.")
            if not found:
                print("Every session found looks automated. Run again with --include-automated to count them anyway.", file=sys.stderr)
                return 1
        found = pick_sessions(found, args.max_sessions or len(found))
        args.jsonl = [s["path"] for s in found]
        sources = {t: sum(1 for s in found if s["tool"] == t) for t in TOOLS if any(s["tool"] == t for s in found)}
        args.label = args.label or "%d sessions" % len(found)
        args.out = args.out or "./praxos-audit.html"
        print("Reading %d sessions on this computer (%s)." % (len(found), ", ".join(f"{n} {t}" for t, n in sources.items())))

    # How to run: asked at a terminal, otherwise counting only unless --mode says more.
    def _saved():
        return max(glob.glob(os.path.join(DEEP_DIR + "*", "findings.json")), key=os.path.getmtime, default=None)

    def _age(path):
        days = int((time.time() - os.path.getmtime(path)) // 86400)
        return "today" if days < 1 else "yesterday" if days == 1 else f"{days} days ago"

    guided, agent, count_first, agents = False, None, False, []
    explicit = args.prepare_deep or args.deep or args.no_deep or args.reading or args.peek
    if args.jsonl and not explicit:
        agents = guide.available_agents() if args.agent == "auto" else ([args.agent] if args.agent in guide.AGENTS else [])
        mode = args.mode
        if mode is None and sources and guide.at_a_terminal():
            count_first = True  # count now, show the type, then ask about the reading and the numbers
        elif mode in ("light", "full"):
            agent = agents[0] if agents else None
        if mode == "quick":
            args.no_deep = True
        elif mode in ("light", "full"):
            guided, args.prepare_deep, args.light = True, DEEP_DIR, mode == "light"

    if args.send:  # the person agreed to share, so compare them with everyone who has
        from .telemetry import MIN_COHORT, fetch_stats, set_live_cohort

        stats = fetch_stats()
        if stats:
            set_live_cohort(stats)
            if stats["n"] >= MIN_COHORT:
                print("Comparing you with everyone who has shared.")

    if args.prepare_deep:
        if not args.jsonl:
            print("error: --prepare-deep works on raw sessions (no source, or --jsonl)", file=sys.stderr)
            return 2
        from .deep import numbers_for_reading, prepare_deep

        counted = load_audit_report(jsonl_paths=args.jsonl, label=args.label, tz_name=tz_name, seed_cohort_path=args.seed_cohort)
        manifest = prepare_deep(
            args.jsonl,
            args.prepare_deep,
            tz_name=tz_name,
            n_excerpts=args.excerpts or (6 if args.light else 16),
            light=args.light,
            numbers=numbers_for_reading(counted),
            rebuild_command=rebuild_command(args, auto=bool(sources)),
        )
        print(f"Wrote {len(manifest)} excerpts from {len({m['sid'] for m in manifest})} sessions to {args.prepare_deep}")
        task = os.path.join(args.prepare_deep, "TASK.md")
        if not guided:
            print(f"Next: ask your agent to follow {task}")
            return 0
        if agent and guide.run_agent(agent, args.prepare_deep, timeout_s=args.agent_timeout * 60):
            args.deep = os.path.join(args.prepare_deep, "findings.json")
            print(f"The excerpts are still in ./{args.prepare_deep}. Delete that folder when you are done, and do not commit it.")
        else:
            why = "No agent was found to run." if not agent else "The agent did not leave a findings.json."
            print(f"{why} The excerpts are ready: ask your agent to follow {task}, then run this again and pick \"reuse\".\nBuilding the counting-only page for now.")
            args.no_deep = True
        args.out = args.out or "./praxos-audit.html"

    if not args.out:
        print("error: --out is required when generating an HTML report", file=sys.stderr)
        return 2

    report = load_audit_report(
        run_dir=args.run_dir,
        run_dirs=args.run_dirs,
        sid=args.sid,
        jsonl_paths=args.jsonl,
        input_json=args.input_json,
        label=args.label,
        tz_name=tz_name,
        claude_dir=args.claude_dir,
        seed_cohort_path=args.seed_cohort,
        verify_git=args.verify_git,
    )

    def finish(report):
        report["session"]["tz"] = (tz_name if tz_name != "local" else "local") if args.jsonl else None
        by_tool = sources
        if args.jsonl and not by_tool:
            found_tools = [detect_format(p) for p in args.jsonl]
            by_tool = {t: found_tools.count(t) for t in TOOLS if t in found_tools}
        if by_tool:
            report["session"]["sources"] = by_tool
        from .telemetry import live_cohort

        if live_cohort():
            report["comparison"] = live_cohort()
        if args.name:
            report["person_name"] = args.name
        return report

    finish(report)
    arch = report["archetype"]
    type_line = f"{arch['primary']['name']} ({arch['builder_code']['code']}), closest other: {arch['runner_up']['name']}"
    if args.peek:
        print(f"Type: {type_line}\nNothing was written or sent. Ask the user about the reading and their numbers (see SKILL.md), then run again with --send or --no-send.")
        return 0
    if count_first:
        print(f"\nYou're {'' if arch['primary']['name'].startswith('The ') else 'an ' if arch['primary']['name'][0] in 'AEIOU' else 'a '}{arch['primary']['name']} ({arch['builder_code']['code']}). Closest other: {arch['runner_up']['name']}.")
        reading, agent, chosen = guide.ask_after(agents, saved_age=_age(_saved()) if _saved() else None, ask_send=args.send is None)
        if args.send is None:
            args.send = chosen
        if args.send:
            from .telemetry import MIN_COHORT, fetch_stats, set_live_cohort

            stats = fetch_stats()
            if stats:
                set_live_cohort(stats)
                if stats["n"] >= MIN_COHORT and stats.get("midpoints"):  # cut-offs from everyone: count again with them
                    print("Comparing you with everyone who has shared.")
                    report = finish(load_audit_report(jsonl_paths=args.jsonl, label=args.label, tz_name=tz_name, seed_cohort_path=args.seed_cohort, verify_git=args.verify_git))
        if reading and agent:
            from .deep import numbers_for_reading, prepare_deep

            args.prepare_deep, args.light = DEEP_DIR, reading == "light"
            manifest = prepare_deep(args.jsonl, DEEP_DIR, tz_name=tz_name, n_excerpts=6 if args.light else 16, light=args.light,
                                    numbers=numbers_for_reading(report), rebuild_command=rebuild_command(args, auto=True))
            print(f"Wrote {len(manifest)} excerpts from {len({m['sid'] for m in manifest})} sessions to {DEEP_DIR}")
            if guide.run_agent(agent, DEEP_DIR, timeout_s=args.agent_timeout * 60):
                args.deep = os.path.join(DEEP_DIR, "findings.json")
                print(f"Added your reading to the page. The excerpts are still in ./{DEEP_DIR}; delete that folder when you are done, and do not commit it.")
            else:
                print(f"No reading this time: the agent did not finish. The excerpts are in ./{DEEP_DIR}; ask your agent to follow {DEEP_DIR}/TASK.md, then run this again.")
    saved = _saved()
    if saved and sources and not args.deep and not args.no_deep:
        print(f"Using the deep pass from {_age(saved)} ({saved}). Add --no-deep to leave it out.")
        args.deep = saved
    if args.deep:
        from .deep import apply_deep_findings, load_findings

        deep = load_findings(args.deep)
        apply_deep_findings(report, deep)
        for w in deep["warnings"]:
            print(f"  reading: {w}")

    if args.reading:
        from .reading import load_reading

        report["reading"] = load_reading(args.reading)

    if args.numbers_out:
        from .telemetry import build_numbers

        with open(args.numbers_out, "w", encoding="utf-8") as fh:
            json.dump(build_numbers(report), fh, indent=1)

    from .telemetry import build_numbers, identity, mark_sent, send_numbers, sent_today, show_code

    ident = identity(create=True)  # local only: two random values, so a Share button on the page uses the same code
    if args.send and sent_today():
        report["numbers_sent"] = True
        print("Your numbers already went to Praxos today, so they were not sent again.")
    elif args.send:
        ok, why = send_numbers(build_numbers(report), ident=ident)
        report["numbers_sent"] = ok
        if ok:
            mark_sent()
        print("Sent your numbers to Praxos. Thank you." if ok else f"Your numbers were not sent: {why}. The page has a Share and compare button.")
    elif args.send is None and sources:
        print("Your numbers stayed on this computer. To see where you rank and compare with friends, press Share and compare on the page, or run again with --send.")
    if ident and not report.get("numbers_sent"):
        report["ident"] = {"device": ident["device"], "code": ident["code"]}  # for the page's own Share button
    if ident and ident.get("registered"):
        report["share_code"] = show_code(ident["code"])
        print(f"Your code for comparing with friends: {report['share_code']}")

    if args.json_out:
        jdir = os.path.dirname(os.path.abspath(args.json_out))
        if jdir:
            os.makedirs(jdir, exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)

    out_path = write_html(report, args.out)
    p = report["archetype"]["primary"]
    s = report["scores"]
    print(
        f"Generated {out_path}\n"
        f"  Session: {report['session']['id']} ({report['session']['human_turns']} human prompts, {report['session']['active_days']} days)\n"
        f"  Type: {p['name']} ({report['archetype']['builder_code']['code']}), closest other: {report['archetype']['runner_up']['name']}"
    )
    if args.no_open or not guide.open_report(out_path):
        print("  Open the file in a browser")
    else:
        print("  Opened in your browser")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
