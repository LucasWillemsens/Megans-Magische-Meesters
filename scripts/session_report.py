#!/usr/bin/env python3
"""Deterministic report of this repository's OpenCode agent sessions.

For every session of the working repository updated inside the report
window — the last 24 hours, or the calendar day --date names in local
time — the report prints the session's agent, model, token usage, tool
calls by name, failed tool calls with the permission denials among them,
and duration, then the token totals per model. The sessions, their tool
parts, and their stored token totals come from the same local session
database the dashboard reads, opened read-only; the per-session token
counts come from the local OpenCode server the dashboard's operational
page reads, and every session the server does not answer falls back to
its database-stored totals.

Usage:
    python3 scripts/session_report.py
    python3 scripts/session_report.py --date 2026-12-01
"""

import argparse
import base64
import json
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parent.parent
SESSION_DB_PATH = Path.home() / ".local/share/opencode/opencode.db"
SERVER_SERVICE_PATH = Path.home() / ".local/state/opencode/service.json"
SERVER_TIMEOUT_SECONDS = 2.5

FAILURE_KINDS = {
    "permission.rejected": "permission denied",
    "tool.execution": "execution error",
}


def report_window(date_text):
    """The epoch-millisecond window the report covers: the calendar day
    the date names, from its local midnight to the next day's, or the 24
    hours ending now when no date is given."""
    if date_text is None:
        end = datetime.now().astimezone()
        start = end - timedelta(hours=24)
        label = "last 24 hours"
    else:
        try:
            day = datetime.strptime(date_text, "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"--date must be YYYY-MM-DD, not {date_text!r}.")
        start = day.astimezone()
        end = (day + timedelta(days=1)).astimezone()
        label = f"calendar day {date_text}"
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000), label


def load_sessions(connection, start_ms, end_ms):
    """The working repository's sessions updated inside the window,
    newest update first, each with its agent, model, times, and the
    token totals its stored row carries."""
    rows = connection.execute(
        """
        SELECT id, parent_id, title, agent, model, time_created, time_updated,
               tokens_input, tokens_output, tokens_reasoning, tokens_cache_read
        FROM session_v2
        WHERE directory = ? AND time_updated >= ? AND time_updated < ?
        ORDER BY time_updated DESC, id
        """,
        (str(REPO_ROOT), start_ms, end_ms),
    ).fetchall()
    return [_session_from_row(row) for row in rows]


def _session_from_row(row):
    (session_id, parent_id, title, agent, model, created_ms, updated_ms,
     tokens_input, tokens_output, tokens_reasoning, tokens_cache_read) = row
    return {
        "id": session_id,
        "parent_id": parent_id,
        "title": title or "(untitled)",
        "agent": agent or "(none)",
        "model": _model_name(model),
        "created_ms": created_ms,
        "updated_ms": updated_ms,
        "tokens": {
            "input": tokens_input,
            "output": tokens_output,
            "reasoning": tokens_reasoning,
            "cache_read": tokens_cache_read,
        },
    }


def _model_name(model_json):
    if not model_json:
        return "(unknown)"
    try:
        return json.loads(model_json).get("id") or "(unknown)"
    except ValueError:
        return model_json


def load_tool_calls(connection, session_ids):
    """Per session, its tool calls counted by tool name and its failed
    calls counted by tool name and error type, from the tool parts the
    session database stores for it."""
    tool_calls = {session_id: {"calls": {}, "failures": {}} for session_id in session_ids}
    if not session_ids:
        return tool_calls
    rows = connection.execute(
        f"""
        SELECT session_id, json_extract(data, '$.name'),
               json_extract(data, '$.state.status'),
               json_extract(data, '$.state.error.type')
        FROM session_part
        WHERE type = 'tool' AND session_id IN ({",".join("?" for _ in session_ids)})
        """,
        session_ids,
    ).fetchall()
    for session_id, name, status, error_type in rows:
        tool_name = name or "(unnamed)"
        calls = tool_calls[session_id]["calls"]
        calls[tool_name] = calls.get(tool_name, 0) + 1
        if status == "error":
            failures = tool_calls[session_id]["failures"]
            failure_key = (tool_name, error_type or "(no error type)")
            failures[failure_key] = failures.get(failure_key, 0) + 1
    return tool_calls


def load_parent_titles(connection, parent_ids):
    """The titles of the sessions the given ids name, for the report to
    name what spawned each subagent session; an id the database holds no
    session for stays absent."""
    if not parent_ids:
        return {}
    ordered_ids = sorted(set(parent_ids))
    rows = connection.execute(
        f"""
        SELECT id, title FROM session_v2
        WHERE id IN ({",".join("?" for _ in ordered_ids)})
        """,
        ordered_ids,
    ).fetchall()
    return {session_id: title or "(untitled)" for session_id, title in rows}


def server_token_counts(session_ids):
    """Per-session token counts from the local OpenCode server, read the
    way the dashboard's operational page reads them, or None when no
    server answers at all — every count then comes from the database's
    stored totals. A session the server answers no counts for stays
    absent and equally falls back to its stored totals."""
    if not session_ids:
        return {}
    try:
        service = json.loads(SERVER_SERVICE_PATH.read_text())
        base_url = service["url"].rstrip("/")
        credentials = base64.b64encode(f"opencode:{service['password']}".encode()).decode()
    except (OSError, ValueError, KeyError):
        return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    counts = {}
    for session_id in session_ids:
        request = urllib.request.Request(
            f"{base_url}/api/session/{quote(session_id, safe='')}",
            headers={"Authorization": f"Basic {credentials}"},
        )
        try:
            with opener.open(request, timeout=SERVER_TIMEOUT_SECONDS) as response:
                tokens = json.loads(response.read().decode())["data"]["tokens"]
            counts[session_id] = {
                "input": tokens["input"],
                "output": tokens["output"],
                "reasoning": tokens["reasoning"],
                "cache_read": tokens["cache"]["read"],
            }
        except urllib.error.HTTPError:
            continue
        except (OSError, ValueError, KeyError, TypeError):
            break
    return counts


def print_report(start_ms, end_ms, window_label, sessions):
    """The whole report as plain text on stdout: the window, one block
    per session, then the token totals per model and overall."""
    print(f"OpenCode session report — {REPO_ROOT}")
    print(f"window: {window_label}")
    print(f"window bounds: {_moment_text(start_ms)} — {_moment_text(end_ms)}")
    print(f"sessions: {len(sessions)}")
    for session in sessions:
        _print_session_block(session)
    if sessions:
        _print_model_totals(sessions)


def _print_session_block(session):
    tokens = session["tokens"]
    total_tokens = tokens["input"] + tokens["output"] + tokens["reasoning"]
    print()
    print(f"session {session['id']} — {session['title']}")
    print(f"  agent: {session['agent']}, model: {session['model']}")
    print(
        f"  span: {_moment_text(session['created_ms'])} — {_moment_text(session['updated_ms'])}"
        f" (duration {_duration_text(session['updated_ms'] - session['created_ms'])})"
    )
    print(
        f"  tokens: input {tokens['input']}, output {tokens['output']},"
        f" reasoning {tokens['reasoning']}, cache read {tokens['cache_read']}"
        f" (total {total_tokens})"
    )
    calls = sorted(session["tool_calls"].items(), key=lambda item: (-item[1], item[0]))
    print("  tool calls: " + (", ".join(f"{name} {count}" for name, count in calls) or "none"))
    failures = sorted(
        session["failures"].items(),
        key=lambda item: (-item[1], item[0][0], item[0][1]),
    )
    print(
        "  failed: "
        + (
            ", ".join(
                f"{name} {count} ({_failure_kind(error_type)})"
                for (name, error_type), count in failures
            )
            or "none"
        )
    )
    if session["parent_title"]:
        print(f"  spawned by: {session['parent_title']}")


def _print_model_totals(sessions):
    totals = {}
    for session in sessions:
        model = session["model"]
        entry = totals.setdefault(
            model, {"sessions": 0, "input": 0, "output": 0, "reasoning": 0, "cache_read": 0}
        )
        entry["sessions"] += 1
        for key in ("input", "output", "reasoning", "cache_read"):
            entry[key] += session["tokens"][key]
    print()
    print("model totals")
    for model, entry in sorted(
        totals.items(),
        key=lambda item: (
            -(item[1]["input"] + item[1]["output"] + item[1]["reasoning"]),
            item[0],
        ),
    ):
        total_tokens = entry["input"] + entry["output"] + entry["reasoning"]
        print(
            f"  {model}: {entry['sessions']} sessions, input {entry['input']},"
            f" output {entry['output']}, reasoning {entry['reasoning']},"
            f" cache read {entry['cache_read']} (total {total_tokens})"
        )
    grand = {
        key: sum(entry[key] for entry in totals.values())
        for key in ("sessions", "input", "output", "reasoning", "cache_read")
    }
    grand_total_tokens = grand["input"] + grand["output"] + grand["reasoning"]
    print(
        f"  all models: {grand['sessions']} sessions, input {grand['input']},"
        f" output {grand['output']}, reasoning {grand['reasoning']},"
        f" cache read {grand['cache_read']} (total {grand_total_tokens})"
    )


def _failure_kind(error_type):
    return FAILURE_KINDS.get(error_type, error_type)


def _moment_text(epoch_ms):
    return datetime.fromtimestamp(epoch_ms / 1000).strftime("%Y-%m-%d %H:%M:%S")


def _duration_text(span_ms):
    total_seconds = max(span_ms, 0) // 1000
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def main():
    parser = argparse.ArgumentParser(
        description="Deterministic report of this repository's OpenCode agent sessions."
    )
    parser.add_argument(
        "--date",
        metavar="YYYY-MM-DD",
        default=None,
        help="Report the calendar day of this local date instead of the last 24 hours.",
    )
    args = parser.parse_args()
    try:
        start_ms, end_ms, window_label = report_window(args.date)
    except ValueError as error:
        print(f"session_report: {error}", file=sys.stderr)
        return 1
    if not SESSION_DB_PATH.exists():
        print(
            f"session_report: no OpenCode session database at {SESSION_DB_PATH}.",
            file=sys.stderr,
        )
        return 1
    connection = sqlite3.connect(f"file:{SESSION_DB_PATH}?mode=ro", uri=True)
    try:
        sessions = load_sessions(connection, start_ms, end_ms)
        session_ids = [session["id"] for session in sessions]
        tool_calls = load_tool_calls(connection, session_ids)
        parent_ids = [session["parent_id"] for session in sessions if session["parent_id"]]
        parent_titles = load_parent_titles(connection, parent_ids)
    except sqlite3.Error as error:
        print(f"session_report: reading {SESSION_DB_PATH} failed: {error}", file=sys.stderr)
        return 1
    finally:
        connection.close()
    server_counts = server_token_counts(session_ids)
    for session in sessions:
        session["tool_calls"] = tool_calls[session["id"]]["calls"]
        session["failures"] = tool_calls[session["id"]]["failures"]
        session["parent_title"] = parent_titles.get(session["parent_id"], "")
        if session["id"] in (server_counts or {}):
            session["tokens"] = server_counts[session["id"]]
    print_report(start_ms, end_ms, window_label, sessions)
    return 0


if __name__ == "__main__":
    sys.exit(main())
