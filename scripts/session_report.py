#!/usr/bin/env python3
"""Deterministic report of this repository's OpenCode agent sessions and failure signals;
the PR signal lines are read live from gh, so only the git-derived lines repeat over a closed window.
Usage:
    python3 scripts/session_report.py
    python3 scripts/session_report.py --date 2026-12-01
"""

import argparse
import base64
import json
import sqlite3
import subprocess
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

COMMAND_TIMEOUT_SECONDS = 30

FAILED_CHECK_CONCLUSIONS = {"FAILURE", "TIMED_OUT", "STARTUP_FAILURE", "CANCELLED"}

OUTSIDE_IDENTITY_LABEL = "commits authored outside the agent identity (user direction arrived directly)"


def report_window(date_text):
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


def failure_signals(start_ms, end_ms, repo=REPO_ROOT, gh_command="gh"):
    """Objective failure signals of the window as ordered groups of
    {label, entries: [{text, url}], unavailable}; never raises on a gh or git failure."""
    closed_group = {"label": "PRs closed unmerged", "entries": [], "unavailable": ""}
    failing_group = {"label": "PRs with failing checks", "entries": [], "unavailable": ""}
    changes_group = {"label": "PRs with changes requested", "entries": [], "unavailable": ""}
    revert_group = {"label": "reverts", "entries": [], "unavailable": ""}
    outside_group = {"label": OUTSIDE_IDENTITY_LABEL, "entries": [], "unavailable": ""}

    closed_output, closed_reason = _command_output(
        [gh_command, "pr", "list", "--state", "closed",
         "--json", "number,title,url,closedAt,mergedAt", "--limit", "50"],
        repo,
    )
    closed_group["unavailable"] = closed_reason
    for pull_request in json.loads(closed_output or "[]"):
        closed_ms = _github_time_ms(pull_request.get("closedAt"))
        if not pull_request.get("mergedAt") and closed_ms is not None and start_ms <= closed_ms < end_ms:
            closed_group["entries"].append(_pull_request_entry(pull_request, ""))

    open_output, open_reason = _command_output(
        [gh_command, "pr", "list", "--state", "open",
         "--json", "number,title,url,statusCheckRollup,reviewDecision", "--limit", "50"],
        repo,
    )
    failing_group["unavailable"] = open_reason
    changes_group["unavailable"] = open_reason
    for pull_request in json.loads(open_output or "[]"):
        failing_checks = [
            check.get("name") or check.get("context") or "(unnamed check)"
            for check in pull_request.get("statusCheckRollup") or []
            if (check.get("conclusion") or check.get("state")) in FAILED_CHECK_CONCLUSIONS
        ]
        if failing_checks:
            failing_group["entries"].append(
                _pull_request_entry(pull_request, f" ({', '.join(failing_checks)})")
            )
        if pull_request.get("reviewDecision") == "CHANGES_REQUESTED":
            changes_group["entries"].append(_pull_request_entry(pull_request, ""))

    log_output, log_reason = _command_output(
        ["git", "log", "--no-merges",
         f"--since={datetime.fromtimestamp(start_ms / 1000).astimezone().isoformat()}",
         f"--until={datetime.fromtimestamp(end_ms / 1000).astimezone().isoformat()}",
         "--format=%h%x1f%an%x1f%ct%x1f%s"],
        repo,
    )
    identity_output, identity_reason = _command_output(["git", "config", "user.name"], repo)
    agent_identity = identity_output.strip()
    revert_group["unavailable"] = log_reason
    outside_group["unavailable"] = log_reason or identity_reason or (
        "" if agent_identity else "git config user.name is unset"
    )
    for line in log_output.splitlines():
        short_hash, author, commit_seconds, subject = line.split("\x1f", 3)
        if not start_ms <= int(commit_seconds) * 1000 < end_ms:
            continue
        commit_entry = {"text": f"{short_hash} {subject} ({author})", "url": ""}
        if subject.lower().startswith("revert"):
            revert_group["entries"].append(commit_entry)
        if agent_identity and author != agent_identity:
            outside_group["entries"].append(commit_entry)
    return [closed_group, failing_group, changes_group, revert_group, outside_group]


def _command_output(command, repo):
    try:
        completed = subprocess.run(
            command, cwd=repo, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_SECONDS
        )
    except FileNotFoundError:
        return "", f"{Path(command[0]).name} is not installed"
    except (OSError, subprocess.TimeoutExpired) as error:
        return "", f"{Path(command[0]).name} failed: {error}"
    if completed.returncode != 0:
        reason = (completed.stderr or completed.stdout).strip().splitlines()
        return "", (
            f"{Path(command[0]).name} failed:"
            f" {reason[0] if reason else f'exit {completed.returncode}'}"
        )
    return completed.stdout, ""


def _github_time_ms(time_text):
    if not time_text:
        return None
    return int(datetime.fromisoformat(time_text.replace("Z", "+00:00")).timestamp() * 1000)


def _pull_request_entry(pull_request, detail):
    return {
        "text": f"#{pull_request['number']} {pull_request['title']}{detail}",
        "url": pull_request["url"],
    }


def print_failure_signals(signal_groups):
    print()
    print("failure signals")
    for group in signal_groups:
        if group["unavailable"]:
            print(f"  {group['label']}: unavailable: {group['unavailable']}")
        elif not group["entries"]:
            print(f"  {group['label']}: none")
        else:
            print(f"  {group['label']}: {len(group['entries'])}")
            for entry in group["entries"]:
                print(f"    {entry['text']}" + (f" — {entry['url']}" if entry["url"] else ""))


def print_report(start_ms, end_ms, window_label, sessions, signal_groups):
    print(f"OpenCode session report — {REPO_ROOT}")
    print(f"window: {window_label}")
    print(f"window bounds: {_moment_text(start_ms)} — {_moment_text(end_ms)}")
    print(f"sessions: {len(sessions)}")
    print_failure_signals(signal_groups)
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
    print_report(start_ms, end_ms, window_label, sessions, failure_signals(start_ms, end_ms))
    return 0


if __name__ == "__main__":
    sys.exit(main())
