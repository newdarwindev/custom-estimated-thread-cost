"""Nonblocking, thread-isolated statusline state."""

import errno
import json
import os
import socket
import ssl
import stat
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError

from .branch_changes import BranchChanges
from .langfuse import Client, observations_for_turn
from .pricing import project_catalog, summarize
from .receipts import descendant_threads, expected_observations, find_rollout, inspect
from .thread_status import saved_permissions, saved_thread_status, token_count

LABELS = {
    "awaiting": "⏳",
    "logging": "📤 Logging",
    "indexing": "🔎 Indexing",
    "pricing": "🧮 Pricing pending",
    "uncertain": "⚠️ Logging uncertain",
    "skipped": "⏭️ Logging skipped",
    "unavailable": "🌐 Unavailable",
    "setup": "⚙️ Setup required",
}

FIELD_COLORS = {
    "model-with-reasoning": "status-model",
    "current-dir": "status-path",
    "thread-name": "status-thread",
    "model": "status-model",
    "reasoning": "status-model",
    "permissions": "status-mode",
    "approval-mode": "status-mode",
    "weekly-limit": "status-limit",
    "used-tokens": "status-usage",
}


def colored(text, color):
    return {"type": "text", "props": {"color": color}, "children": [text]}


def animal_emoji():
    """Read only the user's local mascot. Ignore broken or non-regular profiles."""
    try:
        path = Path.home() / "SOUL.animal.json"
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 65_536:
            return None
        with path.open("rb") as stream:
            raw = stream.read(65_537)
        if len(raw) > 65_536:
            return None
        emoji = json.loads(raw.decode("utf-8"))["animal"]["emoji"]
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError):
        return None
    # Accept one pictograph with optional variation selector (e.g. bear or dove).
    # No arbitrary strings, terminal control characters, or escape sequences.
    if not isinstance(emoji, str):
        return None
    base = emoji.removesuffix("\ufe0f")
    if len(base) == 1 and (
        0x1F300 <= ord(base) <= 0x1FAFF or 0x2600 <= ord(base) <= 0x27BF
    ):
        return emoji
    return None


def dollars(cost, estimated=False):
    return ("≈$" if estimated else "$") + f"{cost:.3f}".rstrip("0").rstrip(".")


def error_reason(error):
    """Give a short connection failure without exposing URLs or credentials."""
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, URLError):
        return error_reason(error.reason)
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, ssl.SSLError):
        return "TLS"
    if isinstance(error, socket.gaierror):
        return "DNS"
    if isinstance(error, ConnectionRefusedError):
        return "refused"
    if isinstance(error, OSError):
        return (
            "unreachable"
            if error.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH)
            else "network"
        )
    return type(error).__name__


def weekly_limit(account):
    for snapshot in account.get("rate_limits", []):
        if snapshot.get("limit_id") == "codex":
            primary = snapshot.get("primary_limit") or {}
            secondary = snapshot.get("secondary_limit") or {}
            window = primary if primary.get("window_minutes") == 10080 else secondary
            if (used := window.get("used_percent")) is not None:
                return f"📅 {max(0, 100 - used):.0f}%"
    return None


def selected_fields(state, home, selections):
    thread = state.get("thread", {})
    model = thread.get("model", {})
    name = model.get("display_name") or model.get("id")
    reasoning = model.get("reasoning_level")
    tier = (model.get("service_tier_display_name") or "").lower()
    cwd = thread.get("workspace", {}).get("cwd")
    if cwd and Path(cwd).is_relative_to(Path.home()):
        cwd = str(Path("~") / Path(cwd).relative_to(Path.home()))
    policy = thread.get("approval", {}).get("policy")
    permissions = thread.get("permissions", {}).get("display_name")
    thread_name = (thread.get("name") or "").strip()
    used = token_count(thread.get("usage", {}))
    if (
        ("thread-name" in selections and not thread_name)
        or ("permissions" in selections and not permissions)
        or ("used-tokens" in selections and used is None)
    ):
        stored = saved_thread_status(home, thread.get("id"))
        thread_name = thread_name or (stored.get("name") or "").strip()
        permissions = permissions or saved_permissions(stored.get("sandbox_policy"))
        if used is None:
            used = stored.get("tokens_used")
    return {
        "model-with-reasoning": " ".join(filter(None, (name, reasoning, tier))),
        "current-dir": cwd,
        "thread-name": thread_name,
        "model": name,
        "reasoning": reasoning,
        "permissions": f"🔒 {permissions}" if permissions else None,
        "approval-mode": f"🛂 {policy}" if policy else None,
        "weekly-limit": weekly_limit(state.get("account", {})),
        "used-tokens": f"🪙 {used:,}" if isinstance(used, int) and used > 0 else None,
    }


class Provider:
    def __init__(self, config=None, home=None, client_factory=Client):
        self.home = Path(home or os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        self.config = config
        self.client_factory = client_factory
        self.entries = {}
        self.lock = threading.Lock()
        self.branch_changes = BranchChanges()

    def render(self, state):
        selections = state.get("config", {}).get("statusline_items", [])
        fields = {
            item: colored(value, FIELD_COLORS[item])
            for item, value in selected_fields(state, self.home, selections).items()
            if value
        }
        fields["estimated-thread-cost"] = self.render_cost(state)
        cwd = state.get("thread", {}).get("workspace", {}).get("cwd")
        if "branch-changes" in selections and cwd:
            changes = self.branch_changes.read(cwd)
            if changes is not None:
                added, deleted = changes
                fields["branch-changes"] = {
                    "type": "text",
                    "children": [
                        colored(f"+{added}", "green"),
                        " ",
                        colored(f"-{deleted}", "red"),
                    ],
                }
        selections = list(dict.fromkeys([*selections, "estimated-thread-cost"]))
        if "model-with-reasoning" in selections:
            fields.pop("model", None)
        segments = [fields[item] for item in selections if item in fields]
        if mascot := animal_emoji():
            segments.insert(0, colored(mascot, "status-model"))
        if len(segments) == 1:
            return segments[0]
        return {
            "type": "row",
            "props": {"gap": 2, "wrap": "wrap"},
            "children": segments,
        }

    def render_cost(self, state):
        thread = state.get("thread", {}).get("id")
        if not thread:
            return colored(LABELS["awaiting"], "status-state")
        with self.lock:
            entry = self.entries.setdefault(
                thread, {"state": "awaiting", "cost": None, "next": 0, "busy": False}
            )
            if not entry["busy"] and time.monotonic() >= entry["next"]:
                entry["busy"] = True
                threading.Thread(
                    target=self.refresh, args=(thread,), daemon=True
                ).start()
            cost = entry["cost"]
            last_cost = entry.get("last_cost")
            estimated = entry.get("estimated", False)
            last_estimated = entry.get("last_estimated", False)
            status = entry["state"]
            updated_at = entry.get("updated_at")
            reason = entry.get("error")
        if cost is None:
            label = LABELS[status] + (f" ({reason})" if reason else "")
            return colored(label, "status-state")
        amounts = [
            colored(f"💰 {dollars(cost, estimated)}", "cyan"),
            " / ",
            colored(
                dollars(last_cost, last_estimated) if last_cost is not None else "—",
                "yellow",
            ),
        ]
        if status != "ready":
            age = (
                f" {int((time.monotonic() - updated_at) / 60)}m old"
                if updated_at
                else ""
            )
            label = f"{LABELS[status]} 🕰️{age}"
            if reason:
                label += f" ({reason})"
            amounts.extend([" · ", colored(label, "status-state")])
        return {"type": "text", "children": amounts}

    def refresh(self, thread):
        cost = None
        last_cost = None
        status = "awaiting"
        reason = None
        try:
            config = self.config
            if config is None:
                filename = os.environ.get(
                    "CODEX_THREAD_COST_CONFIG",
                    str(Path.home() / ".config/codex-thread-cost/config.json"),
                )
                config = json.loads(Path(filename).read_text())
            if config.get("credentials_file"):
                config = dict(
                    config,
                    **json.loads(
                        Path(config["credentials_file"]).expanduser().read_text()
                    ),
                )
            client = self.client_factory(config)
            rollout = find_rollout(self.home, thread)
            if rollout:
                status, completed, ack = inspect(rollout)
                last_turn = completed[-1] if completed else None
                with self.lock:
                    entry = self.entries[thread]
                    entry["state"] = "indexing" if status == "accepted" else status
                    if entry.get("last_turn") != last_turn:
                        entry.update(last_turn=last_turn, last_cost=None)
                if not ack and status != "accepted":
                    return
                observations = []
                for session in sorted(descendant_threads(self.home, thread)):
                    observations.extend(client.observations(session))
                if observations:
                    catalog = project_catalog(observations, client)
                    cost = summarize(observations, catalog)
                    if last_turn and (last_turn in ack or status == "accepted"):
                        turn_observations = observations_for_turn(
                            observations, last_turn
                        )
                        turn_cost = summarize(turn_observations, catalog)
                        if not turn_cost.pending and len(
                            {row["id"] for row in turn_observations}
                        ) >= expected_observations(rollout, [last_turn]):
                            last_cost = turn_cost
                    # Every acknowledged turn must be queryable before the total
                    # can be considered current, including zero-cost turns.
                    visible = {
                        o.get("metadata", {}).get("codex.turn_id") for o in observations
                    }
                    if status == "accepted":
                        status = (
                            "indexing"
                            if (
                                not set(completed).issubset(visible)
                                or len({o["id"] for o in observations})
                                < expected_observations(rollout, completed)
                            )
                            else "pricing"
                            if cost.pending
                            else "ready"
                        )
                elif status == "accepted":
                    status = "indexing"
        except (FileNotFoundError, KeyError, ValueError):
            status = "setup"
        except HTTPError as error:
            status = "setup" if error.code in (401, 403) else "unavailable"
            reason = error_reason(error)
        except Exception as error:
            status = "unavailable"
            reason = error_reason(error)
        finally:
            with self.lock:
                entry = self.entries[thread]
                if cost is not None and cost.amount is not None:
                    entry["cost"] = cost.amount
                    entry["estimated"] = cost.estimated
                    entry["updated_at"] = time.monotonic()
                if last_cost is not None:
                    entry["last_cost"] = last_cost.amount
                    entry["last_estimated"] = last_cost.estimated
                entry.update(
                    state=status,
                    error=reason,
                    busy=False,
                    next=time.monotonic()
                    + (60 if status in ("ready", "unavailable", "setup") else 5),
                )
