"""Read session logs from several coding agents as one stream.

Every supported tool is converted to the Claude Code row shape the analyzers already understand:

    {"type": "user"|"assistant", "timestamp": iso,
     "message": {"content": [text / tool_use blocks], "stop_reason": "end_turn"|"tool_use"},
     ["isCompactSummary": True]}

so that the same measurements work everywhere. Beyond the words, three things are normalised
because the four letters depend on them:

  * tool calls become `Edit` / `Write` (with `file_path`) or `Bash` (with `command`);
  * the end of an agent's turn is marked with stop_reason "end_turn";
  * the person cutting a run short becomes a user row "[Request interrupted by user]".

Supported: Claude Code, Codex CLI, Antigravity, Gemini CLI, Hermes, Pi.
Pi is built from its documented format and has not been run against a real install.
Nothing leaves the machine.
"""

from datetime import datetime, timezone
import atexit
import glob
import hashlib
import json
import os
import posixpath
import re
import shutil
import sqlite3
import tempfile
import time

TOOLS = ("claude", "codex", "antigravity", "gemini", "hermes", "pi")

DEFAULT_ROOTS = {
    "claude": "~/.claude/projects",
    "codex": "~/.codex/sessions",
    "antigravity": "~/.gemini/antigravity/brain",
    "gemini": "~/.gemini/tmp",
    "hermes": "~/.hermes/state.db",
    "pi": os.environ.get("PI_CODING_AGENT_SESSION_DIR") or os.path.join(os.environ.get("PI_CODING_AGENT_DIR") or "~/.pi/agent", "sessions"),
}

INTERRUPT_TEXT = "[Request interrupted by user]"

_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
_AGY_META_RE = re.compile(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", re.S)
# Text a harness injects into the user slot. It is not something the person typed.
_CODEX_INJECTED_RE = re.compile(
    r"^\s*(<environment_context|<INSTRUCTIONS|<user_instructions|<permissions instructions|"
    r"<collaboration_mode|<turn_aborted|# AGENTS\.md)",
    re.I,
)
_AGY_INTER_SESSION_RE = re.compile(r"\[Praxos inbox\]|sender=.*\[Message\]", re.S)
_CODEX_COMPACTION_EVENTS = ("context_compacted", "thread_compacted")
_PATCH_FILE_RE = re.compile(r"\*\*\* (?:Add|Update|Delete) File: ([^\n\\\"']+)")

# tool names per agent -> the two kinds the facets care about
_EDIT_NAMES = {"edit", "edit_file", "replace", "multiedit", "apply_patch", "patch", "str_replace_editor"}
_WRITE_NAMES = {"write", "write_file", "create_file"}
_SHELL_NAMES = {"bash", "shell", "exec", "exec_command", "shell_command", "run_command", "run_shell_command", "terminal", "local_shell_call", "execute_code"}
_SUBAGENT_NAMES = {"invoke_subagent": "Agent", "send_message": "SendMessage", "task": "Agent", "delegate": "Agent"}


def _text(text):
    return {"type": "text", "text": text}


def _iso(epoch):
    try:
        return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OSError):
        return ""


def _abs(path, cwd):
    if not isinstance(path, str) or not path.strip():
        return None
    path = path.strip()
    return path if is_absolute(path) or not cwd else (posixpath if cwd.startswith("/") else os.path).join(cwd, path)


_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def is_absolute(path):
    """True for /unix/paths, C:\\windows\\paths and \\\\network\\shares, whichever machine reads the log."""
    return path.startswith(("/", "\\\\")) or bool(_DRIVE_RE.match(path))


def get_tz(name):
    """A tzinfo for an IANA name. Falls back to the machine's own offset where the zone database
    is missing (Windows without the tzdata package), and to UTC as a last resort."""
    if name and name != "local":
        try:
            from zoneinfo import ZoneInfo

            return ZoneInfo(name)
        except Exception:  # ZoneInfoNotFoundError, or no tz database at all
            pass
    try:
        return datetime.now().astimezone().tzinfo or timezone.utc
    except Exception:
        return timezone.utc


def _unquote(value):
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        try:
            inner = json.loads(value)
            return inner if isinstance(inner, str) else value
        except ValueError:
            return value[1:-1]
    return value


def _tool_blocks(name, args, cwd=None):
    """Normalised tool_use blocks for one tool call of any agent."""
    low = str(name or "tool").lower()
    args = args if isinstance(args, (dict, str)) else {}
    blocks = []
    if isinstance(args, str):
        try:
            parsed = json.loads(args)
            args = parsed if isinstance(parsed, dict) else {"_raw": args}
        except ValueError:
            args = {"_raw": args}
    # some agents store each argument as a JSON-encoded string ('"/abs/path"')
    args = {k: (_unquote(v) if isinstance(v, str) else v) for k, v in args.items()}
    raw = args.get("_raw") if isinstance(args.get("_raw"), str) else ""
    command = next((args[k] for k in ("command", "CommandLine", "cmd", "code", "input", "script") if isinstance(args.get(k), str)), "") or raw
    if isinstance(args.get("command"), list):
        command = " ".join(str(c) for c in args["command"])
    path = next((args[k] for k in ("file_path", "path", "Path", "TargetFile", "AbsolutePath", "filePath", "notebook_path") if isinstance(args.get(k), str)), None)

    patched = _PATCH_FILE_RE.findall(command) if command else []
    for p in patched[:20]:
        ap = _abs(p, cwd)
        if ap:
            blocks.append({"type": "tool_use", "name": "Edit", "input": {"file_path": ap}})
    if low in _EDIT_NAMES and path and not patched:
        blocks.append({"type": "tool_use", "name": "Edit", "input": {"file_path": _abs(path, cwd)}})
    elif low in _WRITE_NAMES and path:
        blocks.append({"type": "tool_use", "name": "Write", "input": {"file_path": _abs(path, cwd)}})
    elif low in _SHELL_NAMES or (command and not blocks and low not in _EDIT_NAMES and low not in _WRITE_NAMES and not path):
        blocks.append({"type": "tool_use", "name": "Bash", "input": {"command": command[:6000]}})
    elif low in _SUBAGENT_NAMES:
        blocks.append({"type": "tool_use", "name": _SUBAGENT_NAMES[low], "input": {}})
    elif not blocks:
        blocks.append({"type": "tool_use", "name": str(name or "tool"), "input": {}})
    if patched and low in _SHELL_NAMES:
        blocks.append({"type": "tool_use", "name": "Bash", "input": {"command": command[:6000]}})
    return blocks


def _assistant(ts, blocks, stop):
    return {"type": "assistant", "timestamp": ts, "message": {"content": blocks, "stop_reason": stop}}


def _user(ts, text):
    return {"type": "user", "timestamp": ts, "origin": {"kind": "human"}, "message": {"content": [_text(text)]}}


def _interrupt(ts):
    return {"type": "user", "timestamp": ts, "message": {"content": [_text(INTERRUPT_TEXT)]}}


def _compaction(ts):
    return {"type": "user", "timestamp": ts, "isCompactSummary": True, "message": {"content": ""}}


def _texts_of(content):
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and isinstance(b.get("text"), str):
                yield b["text"]


# ----------------------------------------------------------------------------- formats


def detect_format(path):
    """Which agent wrote this session file."""
    base = os.path.basename(path)
    if base.endswith("-hermes.jsonl"):
        return "claude"  # already exported into the common shape
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            if path.endswith(".json"):
                head = fh.read(4000)
                return "gemini" if '"messages"' in head or '"sessionId"' in head else "claude"
            for i, line in enumerate(fh):
                if i > 60:
                    break
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                tp = obj.get("type") if isinstance(obj, dict) else None
                if tp in ("USER_INPUT", "PLANNER_RESPONSE", "SYSTEM_MESSAGE"):
                    return "antigravity"
                if tp in ("session_meta", "response_item", "event_msg", "turn_context"):
                    return "codex"
                if tp == "session" and i == 0:
                    return "pi"
                if tp in ("user", "assistant", "system", "custom-title", "ai-title", "summary"):
                    return "claude"
    except OSError:
        pass
    return "claude"


def session_id(path, fmt=None):
    """Stable 8-character id for a session file, unique across tools."""
    fmt = fmt or detect_format(path)
    base = os.path.basename(path)
    if fmt == "antigravity":
        m = _UUID_RE.search(os.path.dirname(path))
        return (m.group(0) if m else base)[:8]
    if fmt == "codex":
        found = _UUID_RE.findall(base)
        return (found[-1] if found else base)[:8]
    if fmt == "gemini":
        return hashlib.md5(os.path.abspath(path).encode()).hexdigest()[:8]
    if fmt == "pi":
        return (base.rsplit("_", 1)[-1] if "_" in base else base)[:8]
    return base[:8]


def _iter_codex(path):
    cwd = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            p = o.get("payload")
            if not isinstance(p, dict):
                continue
            tp, ts, ptype = o.get("type"), o.get("timestamp") or "", p.get("type")
            if tp == "session_meta":
                cwd = p.get("cwd") or cwd
            elif tp == "turn_context":
                cwd = p.get("cwd") or cwd
            elif tp == "event_msg":
                if ptype in _CODEX_COMPACTION_EVENTS:
                    yield _compaction(ts)
                elif ptype == "task_complete":
                    yield _assistant(ts, [], "end_turn")
                elif ptype == "turn_aborted":
                    yield _interrupt(ts)
            elif tp == "response_item":
                if ptype in ("custom_tool_call", "function_call", "local_shell_call"):
                    args = p.get("input") if p.get("input") is not None else p.get("arguments")
                    if ptype == "local_shell_call" and isinstance(p.get("action"), dict):
                        args = p["action"]
                    yield _assistant(ts, _tool_blocks(p.get("name") or ptype, args, cwd), "tool_use")
                elif ptype == "message" and p.get("role") in ("user", "assistant"):
                    texts = [t for t in _texts_of(p.get("content")) if t and t.strip()]
                    if p["role"] == "user":
                        for t in texts:
                            if not _CODEX_INJECTED_RE.match(t):
                                yield _user(ts, t)
                    elif texts:
                        yield _assistant(ts, [_text(t) for t in texts], None)


def _iter_antigravity(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            tp = o.get("type")
            ts = o.get("created_at") or o.get("timestamp") or ""
            raw = o.get("content") if isinstance(o.get("content"), str) else ""
            if tp == "USER_INPUT":
                is_summary = "<CONTEXT_SUMMARY>" in raw
                if is_summary:
                    yield _compaction(ts)
                reqs = [r.strip() for r in _USER_REQ_RE.findall(raw) if r.strip()]
                if not reqs and not is_summary:
                    plain = _AGY_META_RE.sub("", raw).strip()
                    reqs = [plain] if plain else []
                for r in reqs:
                    yield _user(ts, r)
            elif tp == "SYSTEM_MESSAGE":
                if "<CONTEXT_SUMMARY>" in raw:
                    yield _compaction(ts)
                elif _AGY_INTER_SESSION_RE.search(raw):
                    yield {"type": "user", "timestamp": ts, "message": {"content": [_text("Another Claude session sent a message")]}}
            elif tp == "PLANNER_RESPONSE":
                blocks = [_text(raw.strip())] if raw.strip() else []
                calls = [tc for tc in (o.get("tool_calls") or []) if isinstance(tc, dict)]
                for tc in calls:
                    blocks += _tool_blocks(tc.get("name"), tc.get("args"))
                if blocks:
                    yield _assistant(ts, blocks, "tool_use" if calls else "end_turn")
                if str(o.get("status") or "").lower() in ("cancelled", "canceled", "interrupted", "aborted"):
                    yield _interrupt(ts)


def _iter_gemini(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return
    for m in data.get("messages") or []:
        if not isinstance(m, dict):
            continue
        ts, kind = m.get("timestamp") or "", m.get("type")
        text = "\n".join(t for t in _texts_of(m.get("content")) if t and t.strip()).strip()
        if kind == "user":
            if text:
                yield _user(ts, text)
        elif kind == "gemini":
            calls = [c for c in (m.get("toolCalls") or []) if isinstance(c, dict)]
            blocks = [_text(text)] if text else []
            for c in calls:
                blocks += _tool_blocks(c.get("name"), c.get("args"))
            if blocks:
                yield _assistant(ts, blocks, "tool_use" if calls else "end_turn")
            if any(c.get("status") == "cancelled" for c in calls):
                yield _interrupt(ts)


def _iter_pi(path):
    cwd = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            kind, ts = e.get("type"), e.get("timestamp") or ""
            if isinstance(ts, (int, float)):
                ts = _iso(ts / 1000.0 if ts > 1e11 else ts)
            if kind == "session":
                cwd = e.get("cwd") or cwd
            elif kind == "compaction":
                yield _compaction(ts)
            elif kind == "message" and isinstance(e.get("message"), dict):
                msg = e["message"]
                content = msg.get("content")
                text = "\n".join(t for t in _texts_of(content) if t and t.strip()).strip()
                if msg.get("role") == "user":
                    if text:
                        yield _user(ts, text)
                elif msg.get("role") == "assistant":
                    calls = [b for b in content if isinstance(b, dict) and b.get("type") == "toolCall"] if isinstance(content, list) else []
                    blocks = [_text(text)] if text else []
                    for b in calls:
                        blocks += _tool_blocks(b.get("name"), b.get("arguments"), cwd)
                    stop = str(msg.get("stopReason") or "")
                    if blocks:
                        yield _assistant(ts, blocks, "tool_use" if calls or stop == "toolUse" else "end_turn")
                    if stop == "aborted":
                        yield _interrupt(ts)


def _iter_claude(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj


_READERS = {"codex": _iter_codex, "antigravity": _iter_antigravity, "gemini": _iter_gemini, "pi": _iter_pi}


def iter_rows(path, fmt=None):
    """Yield Claude-shaped rows for any supported session file."""
    return _READERS.get(fmt or detect_format(path), _iter_claude)(path)


# ----------------------------------------------------------------------------- Hermes (one SQLite file)


def _export_hermes(db_path, cutoff, min_messages=6):
    """Hermes keeps every session in one database. Write each as a common-shape JSONL in a temp folder."""
    out = []
    try:
        con = sqlite3.connect("file:" + db_path + "?mode=ro", uri=True)
        sessions = con.execute("select id, cwd, started_at, last_activity_at from sessions").fetchall()
    except sqlite3.Error:
        return out
    tmp = tempfile.mkdtemp(prefix="praxos-audit-hermes-")
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)  # a working copy of the sessions: gone when the run ends
    for sid, cwd, started, last in sessions:
        if cutoff and (last or started or 0) < cutoff:
            continue
        try:
            rows = con.execute(
                "select role, content, tool_calls, finish_reason, timestamp from messages where session_id = ? order by timestamp, id", (sid,)
            ).fetchall()
        except sqlite3.Error:
            continue
        if len(rows) < min_messages:
            continue
        path = os.path.join(tmp, f"{hashlib.md5(str(sid).encode()).hexdigest()[:8]}-hermes.jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for role, content, tool_calls, finish, ts in rows:
                iso, text = _iso(ts), (content or "").strip() if isinstance(content, str) else ""
                if role == "user" and text:
                    fh.write(json.dumps(_user(iso, text)) + "\n")
                elif role == "assistant":
                    blocks = [_text(text)] if text else []
                    calls = []
                    try:
                        calls = json.loads(tool_calls) if tool_calls else []
                    except ValueError:
                        calls = []
                    for c in calls if isinstance(calls, list) else []:
                        fn = c.get("function") if isinstance(c, dict) and isinstance(c.get("function"), dict) else {}
                        blocks += _tool_blocks(fn.get("name"), fn.get("arguments"), cwd)
                    if blocks:
                        fh.write(json.dumps(_assistant(iso, blocks, "tool_use" if calls or finish == "tool_calls" else "end_turn")) + "\n")
        out.append({"tool": "hermes", "path": path, "sid": os.path.basename(path)[:8], "mtime": float(last or started or 0), "bytes": os.path.getsize(path)})
    return out


# ----------------------------------------------------------------------------- discovery


def discover_sessions(days=30, tools=None, roots=None, min_bytes=20_000):
    """Find session files across tools, newest first.

    Returns a list of {"tool", "path", "sid", "mtime", "bytes"}.
    """
    tools = [t for t in (tools or TOOLS) if t in TOOLS]
    roots = dict(DEFAULT_ROOTS, **(roots or {}))
    cutoff = time.time() - days * 86400 if days else 0
    patterns = {
        "claude": ["*/*.jsonl"],
        "codex": ["**/*.jsonl"],
        "antigravity": ["*/.system_generated/logs/transcript.jsonl"],
        "gemini": ["*/chats/session-*.json"],
        "pi": ["*/*.jsonl"],
    }
    found = []
    for tool in tools:
        root = os.path.expanduser(roots[tool])
        if tool == "hermes":
            if os.path.isfile(root):
                found += [s for s in _export_hermes(root, cutoff) if s["bytes"] >= min(min_bytes, 4_000)]
            continue
        if not os.path.isdir(root):
            continue
        for pat in patterns[tool]:
            for path in glob.glob(os.path.join(root, pat), recursive=True):
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                if st.st_size < min_bytes or st.st_mtime < cutoff:
                    continue
                found.append({"tool": tool, "path": path, "sid": session_id(path, tool), "mtime": st.st_mtime, "bytes": st.st_size})
    found.sort(key=lambda s: -s["mtime"])
    return found


def session_owner(path, max_lines=4000):
    """Account id recorded in a Claude Code log, or None. Used to leave out a teammate's restored sessions."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i > max_lines:
                    break
                if '"session-owner"' in line:
                    try:
                        return json.loads(line).get("accountUuid")
                    except ValueError:
                        continue
    except OSError:
        pass
    return None


def pick_sessions(found, limit):
    """Keep at most `limit` sessions, sharing the places between agents by how many sessions each has.

    Agents log very differently (a Claude Code session can be a hundred times the size of a Codex one), so
    taking the largest files overall would drop every agent but the wordiest. Within an agent, larger first.
    """
    if len(found) <= limit:
        return sorted(found, key=lambda s: -s["bytes"])
    by_tool = {}
    for s in sorted(found, key=lambda s: -s["bytes"]):
        by_tool.setdefault(s["tool"], []).append(s)
    share = {t: max(1, round(limit * len(v) / len(found))) for t, v in by_tool.items()}
    while sum(share.values()) > limit:  # rounding and the one-each floor can overshoot: trim the largest share
        t = max(share, key=lambda k: share[k])
        share[t] -= 1
    kept = [s for t, v in by_tool.items() for s in v[: share[t]]]
    rest = sorted((s for t, v in by_tool.items() for s in v[share[t] :]), key=lambda s: -s["bytes"])
    return sorted(kept + rest[: limit - len(kept)], key=lambda s: -s["bytes"])


def _started_by_a_program(s):
    """Why a session was started by a script or another agent rather than a person, from the log's own markers."""
    path, tool = s["path"], s["tool"]
    try:
        if tool == "claude":
            with open(path, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh):
                    if i > 40:
                        break
                    if '"entrypoint":"sdk' in line.replace(" ", ""):
                        return "headless"
        elif tool == "codex":
            with open(path, encoding="utf-8", errors="replace") as fh:
                meta = (json.loads(fh.readline() or "{}").get("payload") or {})
            src = meta.get("source")
            if isinstance(src, dict) and "subagent" in src:
                return "subagent"
            if src == "exec" or meta.get("originator") == "codex_exec":
                return "headless"
    except (OSError, ValueError):
        pass
    return None


# openers that agents write themselves when a person resumes or continues a conversation
RESUMED_RE = re.compile(r"\s*(this session is being continued|continue from where|caveat: the messages below)", re.I)


def _first_prompt(s, max_rows=300):
    try:
        for i, r in enumerate(iter_rows(s["path"], s["tool"])):
            if i > max_rows:
                break
            if r.get("type") == "user":
                t = " ".join(_texts_of((r.get("message") or {}).get("content")))
                if t.strip() and not t.lstrip().startswith("<"):
                    return t.strip()
    except Exception:
        pass
    return None


def drop_automated(found, min_template_chars=80, min_repeats=3):
    """Leave out sessions a program started: headless runs, agents' subagents, and scheduled routines.

    Routines run in an ordinary window carry no marker, so a long first prompt that starts three or more sessions,
    once numbers are ignored, counts as a template. Short openers ("continue", "hi") never do.
    Returns (kept, {reason: count}).
    """
    reasons, firsts = {}, {}
    for s in found:
        why = _started_by_a_program(s)
        if why:
            reasons[s["path"]] = why
            continue
        text = _first_prompt(s)
        if text and len(text) >= min_template_chars and not RESUMED_RE.match(text):
            key = re.sub(r"\s+", " ", re.sub(r"[0-9a-f]{7,}|\d+", "#", text.lower()))[:240]
            firsts.setdefault(key, []).append(s["path"])
    for paths in firsts.values():
        if len(paths) >= min_repeats:
            for p in paths:
                reasons[p] = "repeated"
    kept = [s for s in found if s["path"] not in reasons]
    counts = {}
    for why in reasons.values():
        counts[why] = counts.get(why, 0) + 1
    return kept, counts


def keep_own_sessions(found):
    """Drop sessions recorded under a different account than most of this machine's sessions.

    Sessions with no owner recorded are kept. Returns (kept, n_dropped).
    """
    owners = {s["path"]: session_owner(s["path"]) for s in found if s["tool"] == "claude"}
    known = [o for o in owners.values() if o]
    if not known:
        return found, 0
    mine = max(set(known), key=known.count)
    kept = [s for s in found if owners.get(s["path"]) in (None, mine)]
    return kept, len(found) - len(kept)


def local_tz_name():
    """Best-effort IANA name of the machine's time zone, 'UTC' when it cannot be read."""
    tz = os.environ.get("TZ")
    if tz and "/" in tz:
        return tz.lstrip(":")
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return "local"  # no IANA name to be had (Windows): get_tz() uses the machine's own offset
