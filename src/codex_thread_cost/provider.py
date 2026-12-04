"""Nonblocking, thread-isolated statusline state."""

import json
import os
import threading
import time
from pathlib import Path
from urllib.error import HTTPError

from .langfuse import Client, total_cost
from .receipts import descendant_threads, expected_observations, find_rollout, inspect

LABELS = {
    "awaiting": "⏳ Awaiting logging",
    "logging": "📤 Logging",
    "indexing": "🔎 Indexing",
    "pricing": "🧮 Pricing pending",
    "uncertain": "⚠️ Logging uncertain",
    "skipped": "⏭️ Logging skipped",
    "unavailable": "🌐 Unavailable",
    "setup": "⚙️ Setup required",
}


def weekly_limit(account):
    for snapshot in account.get("rate_limits", []):
        if snapshot.get("limit_id") == "codex":
            primary = snapshot.get("primary_limit") or {}
            secondary = snapshot.get("secondary_limit") or {}
            window = primary if primary.get("window_minutes") == 10080 else secondary
            if (used := window.get("used_percent")) is not None:
                return f"Weekly {max(0, 100 - used):.0f}% left"
    return None


def selected_fields(state):
    thread = state.get("thread", {})
    model = thread.get("model", {})
    name = model.get("display_name") or model.get("id")
    reasoning = model.get("reasoning_level")
    tier = (model.get("service_tier_display_name") or "").lower()
    cwd = thread.get("workspace", {}).get("cwd")
    if cwd and Path(cwd).is_relative_to(Path.home()):
        cwd = str(Path("~") / Path(cwd).relative_to(Path.home()))
    policy = thread.get("approval", {}).get("policy")
    tokens = thread.get("usage", {}).get("total", {})
    used = tokens.get("total_input_tokens", 0) + tokens.get("output_tokens", 0)
    return {
        "model-with-reasoning": " ".join(filter(None, (name, reasoning, tier))),
        "current-dir": cwd,
        "thread-name": thread.get("name"),
        "model": name,
        "reasoning": reasoning,
        "permissions": thread.get("permissions", {}).get("display_name"),
        "approval-mode": f"Approval: {policy}" if policy else None,
        "weekly-limit": weekly_limit(state.get("account", {})),
        "used-tokens": f"{used:,} used" if used else None,
    }


class Provider:
    def __init__(self, config=None, home=None, client_factory=Client):
        self.home = Path(home or os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        self.config = config
        self.client_factory = client_factory
        self.entries = {}
        self.lock = threading.Lock()

    def render(self, state):
        selections = state.get("config", {}).get("statusline_items", [])
        cost = self.render_cost(state)
        fields = selected_fields(state)
        fields["estimated-thread-cost"] = cost
        selections = list(dict.fromkeys([*selections, "estimated-thread-cost"]))
        segments = [fields[item] for item in selections if fields.get(item)]
        if segments == [cost]:
            return cost
        return {
            "type": "row",
            "props": {"gap": 2, "wrap": "wrap"},
            "children": [
                {"type": "text", "children": [segment]} for segment in segments
            ],
        }

    def render_cost(self, state):
        thread = state.get("thread", {}).get("id")
        if not thread:
            return LABELS["awaiting"]
        with self.lock:
            entry = self.entries.setdefault(
                thread, {"state": "awaiting", "cost": None, "next": 0, "busy": False}
            )
            if not entry["busy"] and time.monotonic() >= entry["next"]:
                entry["busy"] = True
                threading.Thread(
                    target=self.refresh, args=(thread,), daemon=True
                ).start()
            cost, status = entry["cost"], entry["state"]
        amount = f"💰 ~${cost:.4f}" if cost is not None else ""
        if status == "ready":
            return amount
        return (
            (amount + " · " if amount else "")
            + LABELS[status]
            + (" (stale)" if amount else "")
        )

    def refresh(self, thread):
        cost = None
        status = "awaiting"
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
                with self.lock:
                    self.entries[thread]["state"] = (
                        "indexing" if status == "accepted" else status
                    )
                if not ack and status != "accepted":
                    return
                observations = []
                for session in sorted(descendant_threads(self.home, thread)):
                    observations.extend(client.observations(session))
                if observations:
                    cost, missing = total_cost(observations)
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
                            if missing
                            else "ready"
                        )
                elif status == "accepted":
                    status = "indexing"
        except (FileNotFoundError, KeyError, ValueError):
            status = "setup"
        except HTTPError as error:
            status = "setup" if error.code in (401, 403) else "unavailable"
        except Exception:
            status = "unavailable"
        finally:
            with self.lock:
                entry = self.entries[thread]
                if cost is not None:
                    entry["cost"] = cost
                entry.update(
                    state=status,
                    busy=False,
                    next=time.monotonic()
                    + (60 if status in ("ready", "unavailable", "setup") else 5),
                )
