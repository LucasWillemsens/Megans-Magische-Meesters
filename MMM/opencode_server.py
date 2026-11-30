"""The local OpenCode server's HTTP API: the dashboard's live window into
what runs on this machine right now and what it consumes. The server
publishes its own url and password in the user-level state directory's
service.json, the password travels as the Basic credential the API
expects, and every read here is a GET — nothing writes through the API.

The operational page shows three reads: the sessions the server reports
running, each identified by what its own session info carries — title,
agent, model, tokens consumed — and kept to the working repository the
dashboard reports on; the token usage the server's statistics endpoint
totals for three ranges of the dashboard's local time, the day, the
calendar week, and the calendar month; and the usage limits of the
signed-in OpenCode Console workspace, the Go subscription's meters and
its budgets. server_report() runs the three and answers the template's
context directly: each part is None when the server did not deliver it
— this machine holds no service.json, no server answers it, or an
answer is not the JSON the API promises — so the dashboard renders its
unreachable state for that part and the page keeps working.
"""

import base64
import json
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from django.utils.timezone import localtime, now

from .dashboard_data import working_repo

SERVER_TIMEOUT_SECONDS = 2.5

USAGE_METER_KEYS = (("Rolling", "rolling"), ("Weekly", "weekly"), ("Monthly", "monthly"))


def opencode_service_path():
    """The service discovery file the local OpenCode server writes: its
    url and password, the two values every API read here needs."""
    return Path.home() / ".local/state/opencode/service.json"


def server_report():
    """Everything the dashboard's operational page reads from the local
    OpenCode server's API, as the template's context: the sessions
    running right now, the token usage of the day, the calendar week,
    and the calendar month, and the usage limits of the signed-in
    workspace. Each part is None when the server did not deliver it, so
    the page renders its unreachable state for that part instead of
    breaking."""
    report = {}
    for key, read in (
        ("runningSessions", _running_sessions),
        ("tokenUsage", _token_usage),
        ("usageLimits", _usage_limits),
    ):
        try:
            report[key] = read()
        except (OSError, ValueError, KeyError, TypeError):
            report[key] = None
    return report


def _fetch_json(path, query=None):
    """One GET the local OpenCode server answers with JSON: the service
    discovery file names the server and its password, the password
    travels as the Basic credential the server's API expects, and no
    proxy can stand between this machine and its own localhost. Raises
    OSError when no server answers within the timeout, ValueError when
    the answer is not JSON."""
    service = json.loads(opencode_service_path().read_text())
    url = f"{service['url'].rstrip('/')}{path}"
    if query is not None:
        url += "?" + urlencode(query)
    credentials = base64.b64encode(f"opencode:{service['password']}".encode()).decode()
    request = urllib.request.Request(url, headers={"Authorization": f"Basic {credentials}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=SERVER_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode())


def _running_sessions():
    """The sessions the server reports as running right now, newest
    update first, each as the row the operational page renders: its id
    and title, the agent and model working it, the clock time it was
    last updated, and the tokens it has consumed so far — only the
    working repository's, because the dashboard reports on that
    repository; a running session of another directory renders nowhere,
    and an id the server reports running but names no session info for
    stays absent."""
    running_ids = _fetch_json("/api/session/active")["data"]
    briefs = []
    for session_id in sorted(running_ids):
        try:
            info = _fetch_json(f"/api/session/{session_id}")["data"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if (info.get("location") or {}).get("directory") != str(working_repo()):
            continue
        tokens = info["tokens"]
        briefs.append(
            {
                "id": session_id,
                "title": info.get("title") or "(untitled)",
                "agent": info.get("agent") or "",
                "model": (info.get("model") or {}).get("id", ""),
                "timeUpdated": _epoch_moment(info["time"]["updated"]),
                "tokenCount": _token_count_text(
                    tokens["input"] + tokens["output"] + tokens["reasoning"]
                ),
            }
        )
    briefs.sort(key=lambda brief: brief["timeUpdated"], reverse=True)
    return briefs


def _token_usage():
    """The token usage of the day, the calendar week, and the calendar
    month — three ranges of the dashboard's local time the server's
    statistics endpoint totals: each range's input, output, and
    reasoning tokens, its cache reads, and its cost, one row of the
    operational page's usage table per range."""
    periods = []
    for label, range_from, range_to in _usage_ranges():
        stats = _fetch_json(
            "/api/experimental/session/stats",
            {"from": _epoch_ms(range_from), "to": _epoch_ms(range_to), "tools": "none"},
        )["data"]
        tokens = stats["tokens"]
        periods.append(
            {
                "label": label,
                "input": _token_count_text(tokens["input"]),
                "output": _token_count_text(tokens["output"]),
                "reasoning": _token_count_text(tokens["reasoning"]),
                "cacheRead": _token_count_text(tokens["cache"]["read"]),
                "cost": _cost_text(stats["cost"]),
            }
        )
    return {"periods": periods}


def _usage_limits():
    """The usage limits of the signed-in OpenCode Console workspace: the
    Go subscription's rolling, weekly, and monthly meters — each how
    full it is, whether it has limited the account, and when it resets
    — and the workspace's budgets, each how much of its spend limit is
    used and when that resets."""
    payload = _fetch_json("/api/experimental/usage/limits")["data"]
    go = payload.get("go") or {}
    meters = []
    for label, key in USAGE_METER_KEYS:
        meter = go.get(key)
        if meter is None:
            continue
        meters.append(
            {
                "label": label,
                "percent": int(round(meter["percent"])),
                "limited": bool(meter["limited"]),
                "resets": _reset_stamp(meter["resetsAt"]),
            }
        )
    budgets = [
        {
            "spent": _cost_text(budget["spent"]),
            "limit": _cost_text(budget["limit"]),
            "resets": _reset_stamp(budget["resetsAt"]),
        }
        for budget in payload.get("budgets") or []
    ]
    workspace = payload.get("workspace") or {}
    return {
        "workspace": workspace.get("name") or "",
        "usageUrl": workspace.get("usageURL") or "",
        "meters": meters,
        "budgets": budgets,
    }


def _usage_ranges():
    """The usage table's three ranges, each from a calendar boundary of
    the dashboard's local time to this moment: the day from this
    morning's midnight, the week from Monday's, the month from the
    first of the month's."""
    local_moment = localtime(now())
    midnight = local_moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return [
        ("Today", midnight, local_moment),
        ("This week", midnight - timedelta(days=local_moment.weekday()), local_moment),
        ("This month", midnight.replace(day=1), local_moment),
    ]


def _epoch_moment(epoch_ms):
    return datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc)


def _epoch_ms(moment):
    return int(moment.timestamp() * 1000)


def _reset_stamp(epoch_ms):
    """When one limit resets, as the dashboard shows it: the month, day,
    and clock time of its local instant, because a reset reaches beyond
    the day."""
    return localtime(_epoch_moment(epoch_ms)).strftime("%b %d %H:%M")


def _token_count_text(count):
    """One token count as the dashboard shows it: whole below a thousand,
    then one decimal of thousands or millions, two of billions."""
    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.2f}B"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(int(count))


def _cost_text(cost):
    """One cost figure as the dashboard shows it: United States dollars,
    always with its cents."""
    return f"${cost:.2f}"
