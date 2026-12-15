"""Opt-in read-only integration check. Prints no credentials or transcripts."""

import argparse
import json
from pathlib import Path

from codex_thread_cost.langfuse import Client
from codex_thread_cost.pricing import project_catalog, summarize
from codex_thread_cost.provider import Provider

parser = argparse.ArgumentParser()
parser.add_argument("--config", required=True)
parser.add_argument("--thread", required=True)
args = parser.parse_args()
config = json.loads(Path(args.config).read_text())
if config.get("credentials_file"):
    config.update(json.loads(Path(config["credentials_file"]).expanduser().read_text()))
client = Client(config)
rows = list(client.observations(args.thread))
assert rows, "No logged observations found"
cost = summarize(rows, project_catalog(rows, client))
provider = Provider(config=config)
provider.entries[args.thread] = {
    "cost": None,
    "state": "awaiting",
    "next": 0,
    "busy": True,
}
provider.refresh(args.thread)
entry = provider.entries[args.thread]
print(
    json.dumps(
        {
            "observations": len({r["id"] for r in rows}),
            "cost_usd": cost.amount,
            "catalog_estimate": cost.estimated,
            "pricing_pending": cost.pending,
            "footer_state": entry["state"],
            "footer": provider.render({"thread": {"id": args.thread}}),
        },
        ensure_ascii=False,
    )
)
assert entry["state"] == "ready", (
    "Thread is not fully indexed, priced, and acknowledged"
)
assert cost.amount is not None and abs(entry["cost"] - cost.amount) < 0.0000001, (
    "Provider total differs"
)
