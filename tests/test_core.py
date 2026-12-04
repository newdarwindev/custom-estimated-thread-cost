import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path

from codex_thread_cost.langfuse import total_cost
from codex_thread_cost.provider import Provider
from codex_thread_cost.receipts import find_rollout, inspect
from codex_thread_cost.server import URI, respond


class Costs(unittest.TestCase):
    def test_deduplicates_generations_and_ignores_aggregates(self):
        generation = {"id": "g", "type": "GENERATION", "calculatedTotalCost": 0.12}
        self.assertEqual(
            total_cost(
                [
                    generation,
                    generation,
                    {"id": "parent", "type": "AGENT", "totalCost": 10},
                ]
            ),
            (0.12, False),
        )

    def test_zero_is_distinct_from_unknown(self):
        self.assertEqual(
            total_cost([{"id": "a", "type": "GENERATION", "totalCost": 0}]), (0, False)
        )
        for value in (None, -1, float("nan"), True):
            self.assertEqual(
                total_cost([{"id": "a", "type": "GENERATION", "totalCost": value}]),
                (0, True),
            )
        self.assertEqual(total_cost([]), (0, True))


class Receipts(unittest.TestCase):
    def test_receipt_lifecycle(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "rollout-abc.jsonl"
            file.write_text(
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {"type": "task_complete", "turn_id": "turn"},
                    }
                )
                + "\n"
            )
            self.assertEqual(inspect(file)[0], "awaiting")
            directory = Path(str(file) + ".langfuse-attempts")
            directory.mkdir()
            stem = directory / hashlib.sha256(b"turn").hexdigest()
            Path(str(stem) + ".attempt.json").write_text("{}")
            self.assertEqual(inspect(file)[0], "logging")
            Path(str(stem) + ".outcome.json").write_text('{"status":"uncertain"}')
            self.assertEqual(inspect(file)[0], "uncertain")
            Path(str(file) + ".langfuse").write_text("turn\n")
            self.assertEqual(inspect(file)[0], "accepted")

    def test_rejects_path_injection(self):
        self.assertIsNone(find_rollout(Path("/tmp"), "../../etc/passwd"))


class Protocol(unittest.TestCase):
    def test_selected_fields_share_the_footer_with_custom_cost(self):
        selections = [
            "model-with-reasoning",
            "current-dir",
            "thread-name",
            "model",
            "reasoning",
            "permissions",
            "approval-mode",
            "weekly-limit",
            "used-tokens",
            "estimated-thread-cost",
        ]
        state = {
            "config": {"statusline_items": selections},
            "thread": {
                "name": "Review release",
                "model": {"display_name": "GPT", "reasoning_level": "high"},
                "workspace": {"cwd": str(Path.home() / "project")},
                "permissions": {"display_name": "Full Access"},
                "approval": {"policy": "never"},
                "usage": {"total": {"total_input_tokens": 1200, "output_tokens": 34}},
            },
            "account": {
                "rate_limits": [
                    {
                        "limit_id": "codex",
                        "primary_limit": {"window_minutes": 300, "used_percent": 12},
                        "secondary_limit": {"window_minutes": 10080, "used_percent": 8},
                    }
                ]
            },
        }
        provider = Provider()
        footer = provider.render(state)
        self.assertEqual(footer["props"]["wrap"], "wrap")
        self.assertEqual(
            [segment["children"][0] for segment in footer["children"]],
            [
                "GPT high",
                str(Path("~") / "project"),
                "Review release",
                "high",
                "🔒 Full Access",
                "🛂 never",
                "📅 92%",
                "🪙 1,234",
                "⏳ Awaiting logging",
            ],
        )
        self.assertEqual(
            [segment["props"]["color"] for segment in footer["children"]],
            [
                "status-model",
                "status-path",
                "status-thread",
                "status-model",
                "status-mode",
                "status-mode",
                "status-limit",
                "status-usage",
                "status-state",
            ],
        )
        state["config"]["statusline_items"] = [
            "estimated-thread-cost",
            "unknown",
            "thread-name",
        ]
        self.assertEqual(
            [part["children"][0] for part in provider.render(state)["children"]],
            ["⏳ Awaiting logging", "Review release"],
        )
        state["config"]["statusline_items"] = ["thread-name"]
        self.assertEqual(
            [part["children"][0] for part in provider.render(state)["children"]],
            ["Review release", "⏳ Awaiting logging"],
        )

    def test_discovery_and_read_are_nonblocking(self):
        class Slow:
            def __init__(self, config):
                time.sleep(0.5)

        provider = Provider(config={}, client_factory=Slow)
        tool = respond("tools/list", {}, provider)["tools"][0]
        self.assertEqual(tool["title"], "custom-estimated-thread-cost")
        start = time.monotonic()
        result = respond(
            "resources/read",
            {
                "uri": URI,
                "_meta": {
                    "com.openai/codex-statusline-state": {"thread": {"id": "abc"}}
                },
            },
            provider,
        )
        self.assertLess(time.monotonic() - start, 0.1)
        self.assertEqual(
            json.loads(result["contents"][0]["text"])["children"],
            ["⏳ Awaiting logging"],
        )
        self.assertNotIn("def", provider.entries)

    def test_errors(self):
        with self.assertRaises(ValueError):
            respond("resources/read", {"uri": "bad"}, Provider())
        with self.assertRaises(KeyError):
            respond("unknown", {}, Provider())


if __name__ == "__main__":
    unittest.main()
