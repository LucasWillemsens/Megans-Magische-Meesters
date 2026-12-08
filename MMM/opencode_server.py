import base64
import json
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from django.utils.timezone import localtime, now

from .dashboard_data import day_stamp, working_repo

SERVER_TIMEOUT_SECONDS = 2.5

USAGE_METER_KEYS = (("Rolling", "rolling"), ("Weekly", "weekly"), ("Monthly", "monthly"))


def opencode_service_path():
    return Path.home() / ".local/state/opencode/service.json"


def server_report():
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


def send_prompt(prompt_text, session_id="", agent="", title=""):
    if not session_id:
        payload = {"location": {"directory": str(working_repo())}}
        if agent:
            payload["agent"] = agent
        if title:
            payload["title"] = title
        session_id = _request_json("/api/session", "POST", payload=payload)["data"]["id"]
    _request_json(
        f"/api/session/{quote(session_id, safe='')}/prompt",
        "POST",
        payload={"text": prompt_text},
    )
    return session_id


def _request_json(path, method="GET", query=None, payload=None):
    service = json.loads(opencode_service_path().read_text())
    url = f"{service['url'].rstrip('/')}{path}"
    if query is not None:
        url += "?" + urlencode(query)
    credentials = base64.b64encode(f"opencode:{service['password']}".encode()).decode()
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Authorization": f"Basic {credentials}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=SERVER_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode())


def _running_sessions():
    running_ids = _request_json("/api/session/active")["data"]
    briefs = []
    for session_id in sorted(running_ids):
        try:
            info = _request_json(f"/api/session/{session_id}")["data"]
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
    periods = []
    anthropic_periods = []
    anthropic_used = False
    for label, range_from, range_to in _usage_ranges():
        stats = _request_json(
            "/api/experimental/session/stats",
            query={"from": _epoch_ms(range_from), "to": _epoch_ms(range_to), "tools": "none"},
        )["data"]
        periods.append(_usage_row(label, stats["tokens"], stats["cost"]))
        anthropic_models = [
            model for model in stats["models"] if model["model"]["providerID"] == "anthropic"
        ]
        anthropic_tokens = {
            "input": sum(model["tokens"]["input"] for model in anthropic_models),
            "output": sum(model["tokens"]["output"] for model in anthropic_models),
            "reasoning": sum(model["tokens"]["reasoning"] for model in anthropic_models),
            "cache": {"read": sum(model["tokens"]["cache"]["read"] for model in anthropic_models)},
        }
        anthropic_cost = sum(model["cost"] for model in anthropic_models)
        anthropic_used = anthropic_used or any(model["steps"] for model in anthropic_models)
        anthropic_periods.append(_usage_row(label, anthropic_tokens, anthropic_cost))
    return {
        "periods": periods,
        "anthropicPeriods": anthropic_periods if anthropic_used else [],
    }


def _usage_row(label, tokens, cost):
    return {
        "label": label,
        "input": _token_count_text(tokens["input"]),
        "output": _token_count_text(tokens["output"]),
        "reasoning": _token_count_text(tokens["reasoning"]),
        "cacheRead": _token_count_text(tokens["cache"]["read"]),
        "cost": _cost_text(cost),
    }


def _usage_limits():
    payload = _request_json("/api/experimental/usage/limits")["data"]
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
                "resets": day_stamp(_epoch_moment(meter["resetsAt"])),
            }
        )
    budgets = [
        {
            "spent": _cost_text(budget["spent"]),
            "limit": _cost_text(budget["limit"]),
            "resets": day_stamp(_epoch_moment(budget["resetsAt"])),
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


def _token_count_text(count):
    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.2f}B"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(int(count))


def _cost_text(cost):
    return f"${cost:.2f}"
