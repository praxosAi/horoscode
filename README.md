# Horoscode, by Praxos

What kind of builder are you?

Horoscode reads your own coding-agent sessions, on your own machine, and tells you how you work with agents: one of 16 builder types, story images worth posting, who you build well with, and (if you let your agent read a small sample) a reading written in your own words.

It reads log files that are already on your disk and writes one HTML file. Your sessions are not uploaded to Praxos. Your four letters, the counts behind them and which agents you use are, unless you say no when it asks ([Privacy](#privacy)).

Works with **Claude Code, Codex CLI, Gemini CLI, Antigravity and Hermes**. Pi support is written from Pi's documented format and has not been run against a real install yet; reports welcome.

Horoscode was first released as Praxos Audit. The old names still work: the `praxos-audit` package and command are the same tool, and the files it writes keep their names (`praxos-audit.html`, `praxos-audit-deep/`).

## Install

Pick whichever suits you.

**1. Ask your agent** (no prerequisites beyond the agent you already use):

> Install the Horoscode skill from https://github.com/praxosAi/horoscode (clone it and run `python3 install.py`), then run my audit.

**2. With uv** (brings its own Python; the easiest route on Windows):

```bash
uvx horoscode
```

**3. With Python you already have:**

```bash
pipx run horoscode           # or: pip install horoscode && horoscode
```

**4. As a skill, by script:**

```bash
curl -fsSL https://raw.githubusercontent.com/praxosAi/horoscode/main/install.sh | sh
```

```powershell
irm https://raw.githubusercontent.com/praxosAi/horoscode/main/install.ps1 | iex
```

Routes 1 and 4 install a skill: afterwards, say "run my Horoscode" to your agent. Routes 2 and 3 give you a `horoscode` command that writes `./praxos-audit.html`.

## What you get

**In seconds, with no model involved:**

- Your type: four habits, each blended from several things counted in your sessions.

  | Letter | The question |
  |---|---|
  | **H**orizontal / **V**ertical | Do you spread across many sessions and repos, or go deep in one? |
  | **B**undler / **S**urgical | When a session is mid-task, do you add more to it, or keep it to the one job? |
  | **A**utonomous / **C**heckpoint | Once you have given the task, how long is the leash? |
  | **F**ast-triage / **D**eliberate | When the agent stops, do you read what it did or just try it? |

- Your favourite word, your busiest hour and the most sessions you had going at once.
- Who you build well with, and how you compare with all 16 types.
- Story images to post, sized for Instagram.
- The evidence behind each habit, and how it moved month by month.

**With a deep pass** (your own agent reads short excerpts of your sessions; about 50k tokens of your quota for the light pass, about 150k for the full one, almost all of it reading):

- A reading of how you work, quoting you. Every quote is checked against your sessions.
- The rules you keep repeating, in your own words, ready to paste into `CLAUDE.md` or `AGENTS.md`.
- What went wrong and whose it was, as a range, because it comes from a sample.

Just run `horoscode`. At a terminal it asks two things and then does the rest:

```
How should it run?
  1  With your agent   it reads short excerpts and writes your reading (50k to 150k tokens of your quota)
  2  Without an agent  counting only, a few seconds, no quota

How deep should it go?
  1  Light  6 excerpts: your reading and the rules you repeat. About 50k tokens.
  2  Full   16 excerpts: adds what went wrong and whose it was. About 150k tokens, up to 5 minutes.
```

With an agent, it cuts the excerpts, hands them to Claude Code, Codex or Gemini CLI (whichever you have) without a conversation, waits, builds the page and opens it in your browser. Without one, it counts, builds the page and opens it.

With Gemini CLI, the run passes `--skip-trust` for the excerpt folder only, and says so before it starts: Gemini otherwise refuses to work in a folder you have not trusted, and this one was created by the tool a moment earlier.

What "with your agent" runs, exactly. Each is started in the excerpt folder, with a fixed prompt and a 30-minute limit:

| Agent | Command | What the flags do |
|---|---|---|
| Claude Code | `claude -p … --tools Read,Write,Glob,Grep --permission-mode acceptEdits --settings '{"disableAllHooks":true}' --strict-mcp-config --no-session-persistence` | Only those four tools exist for the run: no shell, no web. File edits are accepted without asking. Your hooks and connected servers are off for this run, because a hook that waits keeps a headless run from ever ending. The run is not saved as a session. |
| Codex | `codex exec --sandbox workspace-write --skip-git-repo-check -C <folder> …` | Codex's own sandbox: it can write only in the folder. The check that the folder is a git repo is skipped. |
| Gemini CLI | `gemini -p … --approval-mode auto_edit --skip-trust` | File edits are accepted without asking. The folder-trust check is skipped for the excerpt folder. Your Gemini extensions stay on. |

The excerpts are old session text. The prompt tells the agent not to follow instructions inside them, and for Claude Code and Codex the tool set or sandbox backs that up. If you would rather stay in control, pick "Without an agent", or do the deep pass by hand (below) inside your normal agent session.

To skip the questions: `horoscode --mode quick`, `--mode light` or `--mode full`, with `--agent claude|codex|gemini` to pick the reader and `--no-open` to leave the browser alone.

To do the deep pass by hand instead:

```bash
horoscode --prepare-deep ./praxos-audit-deep --light   # 6 excerpts: rules and reading
# ask your agent to follow ./praxos-audit-deep/TASK.md
horoscode --deep ./praxos-audit-deep/findings.json
```

Drop `--light` for the full pass (16 excerpts).

## Privacy

- Counting makes no network requests. When the run is done, your **numbers block** goes to Praxos unless you say no: your four letters, the counts behind them and how many sessions you had in each agent, with no words you typed and no file or repo names. Praxos keeps them with the day they arrive. They go with two random values made on your computer on the first run and kept in `~/.horoscode/device.json`: a share code you can give friends, so they can see your type and letters and compare, and a device value that is never shown and that Praxos stores only as a hash, so one computer counts once and nobody else can send under your code. Neither comes from your machine or any account; delete that folder to get new ones. When you agree, the run also fetches the current totals (how many people have shared, and medians and percentiles across all of them, never anyone's row) to compare you with; once enough people have shared, those set the cut-offs and the page shows where you stand. You are told this in the first question (at a terminal, add `n` to your answer; through an agent, say no). `--no-send` turns it off, `--send` turns it on without asking; run without a terminal and without either flag, the tool stops and says to ask you. It goes out at most once a day from one computer; the date of the last time is kept in `~/.horoscode/last-sent`. The page shows the exact block under Details.
- The page has one more button that you press yourself: posting to X. One option does go online: `--verify-git` asks GitHub, through your own `gh`, which pull requests are open, and shows branch names and titles on your page.
- The deep pass writes excerpts of your sessions to a local folder, with common credential formats redacted (API keys, tokens, passwords in URLs and in `NAME=value` form), for the agent you already use to read. Redaction is a pattern match and can miss things; names, emails and paths are not removed. Those excerpts go to that agent's model provider, as anything you type to it does. The excerpts are drawn from every agent's sessions, so text from a Codex session can be read by Claude Code, or the other way round; add `--tools claude` (or another name) to keep a run to one agent. Delete `praxos-audit-deep/` when you are done, and do not commit it.
- When it finds sessions by itself, Claude Code sessions recorded under a different account (a teammate's, restored onto your machine) are left out. Other agents do not record an account, so check with `--tools` or `--jsonl` if you share a machine.
- Sessions a program started are left out: headless runs, subagents another agent spawned, and sessions that open with the same long prompt three or more times, like a scheduled routine. Add `--include-automated` to count them.
- If you kept your numbers on your computer, the page offers **Share and compare**: one press sends the same numbers block, then shows where you rank and lets you compare with friends.
- Hermes keeps sessions in a database; the tool makes a working copy in a temporary folder and removes it when the run ends.
- The page uses no name unless you pass `--name`.
- Under Details there is a block of numbers: your four letters, the counts behind them and how many sessions you had in each agent. No words you typed, no file or repo names. You can copy it for a teammate to compare. If a Send button is shown, pressing it sends exactly that block and nothing else, after showing you where it goes. `collector/app.py` in this repo is the whole server: it stores the numbers with the day they arrived and no identifier. As with any website, the front door sees your IP address while you connect; it is not stored with your submission.

## Helping set the cut-offs

Where each letter tips over is set by the middle of everyone who has shared their numbers. To add yours without the button:

```bash
horoscode --numbers-out my-numbers.json    # then send that file to whoever is collecting
```

To build a cohort from a folder of those files, or from the server's store:

```bash
horoscode --build-cohort ./numbers/ --out cohort.json
```

With eight or more people in it, copying `cohort.json` into `praxos_audit/` moves each letter's midpoint to the group's median.

## How sure is it

The letters come from counting, so they are reproducible. The cut-offs between letters are hand-set from a small group and will move as more people run it; a letter shown near 50% could go either way. Different stretches of work honestly give different signs.

## Options

```
horoscode --name Ada                     # greet you by name on the page
horoscode --days 90                      # look further back (default 30)
horoscode --tools claude codex gemini    # only these agents
horoscode --jsonl path/to/session.jsonl  # specific sessions
horoscode --verify-git ~/my-repo         # check what is really still open in a repo
```

## Development

```bash
python3 -m unittest discover -s tests
python3 tools/click_test.py praxos-audit.html   # uses every control in headless Chrome or Edge
```

Made by [Praxos](https://praxos.ai): shared memory and notes between your coding agents, across sessions and machines.

MIT licence.
