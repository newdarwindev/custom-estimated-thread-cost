"""Observe the collector's durable files without modifying them."""

import hashlib
import json
import time
from pathlib import Path


def inspect(rollout):
    completed = []
    for line in rollout.read_text().splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        p = row.get("payload", {})
        if (
            row.get("type") == "event_msg"
            and p.get("type") in ("task_complete", "task_completed")
            and p.get("turn_id")
        ):
            completed.append(p["turn_id"])
    ack_file = Path(str(rollout) + ".langfuse")
    ack = set(ack_file.read_text().splitlines()) if ack_file.exists() else set()
    statuses = []
    for turn in completed:
        if turn in ack:
            statuses.append("accepted")
            continue
        stem = (
            Path(str(rollout) + ".langfuse-attempts")
            / hashlib.sha256(turn.encode()).hexdigest()
        )
        outcome = Path(str(stem) + ".outcome.json")
        attempt = Path(str(stem) + ".attempt.json")
        if outcome.exists():
            value = json.loads(outcome.read_text())
            status = value.get("status")
            statuses.append(
                "accepted"
                if status == "intake_accepted"
                else "skipped"
                if status == "skipped"
                else "uncertain"
            )
        elif attempt.exists():
            statuses.append(
                "logging" if time.time() - attempt.stat().st_mtime < 35 else "uncertain"
            )
        else:
            statuses.append("awaiting")
    for status in ("uncertain", "logging", "awaiting", "skipped"):
        if status in statuses:
            return status, completed, ack
    return "accepted" if statuses else "awaiting", completed, ack


def find_rollout(home, thread_id):
    if not thread_id or any(c not in "0123456789abcdef-" for c in thread_id.lower()):
        return None
    for directory in ("sessions", "archived_sessions"):
        for file in (home / directory).rglob(f"*{thread_id}.jsonl"):
            with file.open() as stream:
                header = json.loads(stream.readline())
            if header.get("payload", {}).get("id") == thread_id:
                return file
    return None


def descendant_threads(home, thread_id):
    """Resolve explicit parent_thread_id links, never titles or timestamps."""
    parents = {}
    for directory in ("sessions", "archived_sessions"):
        for file in (home / directory).rglob("*.jsonl"):
            try:
                with file.open() as stream:
                    row = json.loads(stream.readline())
                meta = row.get("payload", {})
                if row.get("type") == "session_meta" and meta.get("parent_thread_id"):
                    parents[meta["id"]] = meta["parent_thread_id"]
            except (OSError, ValueError, KeyError):
                continue
    result = {thread_id}
    while True:
        children = {child for child, parent in parents.items() if parent in result}
        if children <= result:
            return result
        result.update(children)


def expected_observations(rollout, turns):
    """Known intake count is a lower bound when receipts are unavailable."""
    total = 0
    for turn in turns:
        key = hashlib.sha256(turn.encode()).hexdigest()
        file = Path(str(rollout) + ".langfuse-attempts") / (key + ".outcome.json")
        if file.exists():
            total += json.loads(file.read_text()).get("intake_acked_observations", 0)
    return total
