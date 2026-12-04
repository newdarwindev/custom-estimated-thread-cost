"""Read footer metadata for a thread whose live status snapshot is incomplete."""

import json
import sqlite3
from contextlib import closing

PERMISSIONS = {
    "danger-full-access": "Full Access",
    "disabled": "Full Access",
    "read-only": "Read Only",
    "workspace-write": "Workspace",
    "managed": "Custom permissions",
    "external": "External sandbox",
    "external-sandbox": "External sandbox",
}


def saved_thread_status(home, thread_id):
    if not thread_id:
        return {}
    versions = [p for p in home.glob("state_*.sqlite") if p.stem[6:].isdigit()]
    if not versions:
        return {}
    database = max(versions, key=lambda p: int(p.stem[6:]))
    try:
        with closing(
            sqlite3.connect(
                database.resolve().as_uri() + "?mode=ro", uri=True, timeout=0
            )
        ) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(threads)")}
            selected = [
                name
                for name in ("name", "sandbox_policy", "tokens_used")
                if name in columns
            ]
            if not selected:
                return {}
            row = conn.execute(
                f"SELECT {', '.join(selected)} FROM threads WHERE id = ?",
                (thread_id,),
            ).fetchone()
            return dict(zip(selected, row)) if row else {}
    except (OSError, sqlite3.Error):
        return {}


def saved_permissions(policy):
    try:
        policy = json.loads(policy)
    except (ValueError, TypeError):
        return None
    return PERMISSIONS.get(policy.get("type")) if isinstance(policy, dict) else None


def token_count(usage):
    total = usage.get("total")
    if total is None:
        return None
    return total.get("total_input_tokens", 0) + total.get("output_tokens", 0)
