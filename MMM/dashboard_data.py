"""Gathers every artefact the orchestration dashboard shows: the roadmap
and done descriptions, the rules, the repo's context files, the agent
definitions, and the OpenCode sessions this machine has recorded for the
repository.

Every read and the one write resolve against the working repository that
settings.WORKING_REPO names, so a deployment can report on the canonical
working repository's live files — uncommitted work included — instead of
its own checkout: production passes that path through its deployment
environment, while local and PR deployments default to their own checkout.

This module is the single seam for dashboard data: every function returns
plain data shaped for the template, so a later OpenCode server-API
integration can replace the on-disk reading in opencode_sessions() with the
same data shape fetched from the API and the views and template keep
working unchanged.

The dashboard's one write, editing the root STEERING.md, lives here too,
next to the reads, so every access to that file goes through steering_path().
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings

PROMPT_PREVIEW_CHARS = 240


def working_repo():
    return Path(settings.WORKING_REPO)


def steering_path():
    return working_repo() / "STEERING.md"


def steering_content():
    steering = steering_path()
    if not steering.exists():
        return ""
    return steering.read_text()


def save_steering(content):
    steering_path().write_text(content)


def opencode_db_path():
    return Path.home() / ".local/share/opencode/opencode.db"


def roadmap_goals():
    return _description_entries(working_repo() / "roadmap")


def done_items():
    return _description_entries(working_repo() / "done")


def rules_files():
    repo = working_repo()
    return _file_entries(
        [("rules.md", repo / "rules.md")]
        + [(f"rules/{rule.name}", rule) for rule in sorted((repo / "rules").glob("*.md"))]
    )


def context_files():
    repo = working_repo()
    return _file_entries(
        [
            ("AGENTS.md", repo / "AGENTS.md"),
            ("STEERING.md", steering_path()),
        ]
    )


def agent_definitions():
    agents_dir = working_repo() / ".opencode" / "agents"
    return _file_entries([(agent.stem, agent) for agent in sorted(agents_dir.glob("*.md"))])


def opencode_sessions():
    """Read the sessions OpenCode stored on disk for the working
    repository, newest first, straight from its local database file."""
    db_path = opencode_db_path()
    if not db_path.exists():
        return []
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        session_rows = connection.execute(
            """
            SELECT id, title, agent, model, time_created, time_updated
            FROM session_v2
            WHERE directory = ?
            ORDER BY time_updated DESC
            """,
            (str(working_repo()),),
        ).fetchall()
        message_counts = dict(
            connection.execute(
                "SELECT session_id, COUNT(*) FROM session_message GROUP BY session_id"
            )
        )
        first_prompts = dict(
            connection.execute(
                """
                SELECT m.session_id, m.data
                FROM session_message AS m
                JOIN (
                    SELECT session_id, MIN(seq) AS first_seq
                    FROM session_message
                    WHERE type = 'user'
                    GROUP BY session_id
                ) AS first_user
                ON m.session_id = first_user.session_id AND m.seq = first_user.first_seq
                """
            )
        )
    finally:
        connection.close()
    sessions = []
    for session_id, title, agent, model, created_ms, updated_ms in session_rows:
        sessions.append(
            {
                "id": session_id,
                "shortId": session_id[:14],
                "title": title or "(untitled)",
                "agent": agent or "",
                "model": _model_name(model),
                "timeCreated": _epoch_datetime(created_ms),
                "timeUpdated": _epoch_datetime(updated_ms),
                "messageCount": message_counts.get(session_id, 0),
                "promptPreview": _prompt_preview(first_prompts.get(session_id)),
            }
        )
    return sessions


def _description_entries(area_dir):
    if not area_dir.exists():
        return []
    return _file_entries(
        (description.relative_to(area_dir).as_posix(), description)
        for description in sorted(area_dir.rglob("description.txt"))
    )


def _file_entries(named_paths):
    entries = []
    for name, path in named_paths:
        if path.exists():
            entries.append({"name": name, "content": path.read_text()})
    return entries


def _epoch_datetime(epoch_ms):
    return datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc)


def _model_name(model_json):
    if not model_json:
        return ""
    try:
        return json.loads(model_json).get("id", "")
    except ValueError:
        return model_json


def _prompt_preview(message_data):
    if not message_data:
        return ""
    prompt = json.loads(message_data).get("text", "")
    if len(prompt) > PROMPT_PREVIEW_CHARS:
        return prompt[:PROMPT_PREVIEW_CHARS] + "…"
    return prompt
