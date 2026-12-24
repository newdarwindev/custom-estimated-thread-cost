import hashlib
import json
import sqlite3
import subprocess
import tempfile
import time
import tomllib
import unittest
from pathlib import Path

from profile_home import use_empty_home

from codex_thread_cost.branch_changes import branch_changes
from codex_thread_cost.langfuse import total_cost
from codex_thread_cost.provider import Provider
from codex_thread_cost.receipts import find_rollout, inspect
from codex_thread_cost.server import URI, respond


def setUpModule():
    use_empty_home()


class BranchChanges(unittest.TestCase):
    def test_counts_committed_changes_against_the_remote_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(branch_changes(root))

            def git(*args):
                return subprocess.check_output(
                    [
                        "git",
                        "-c",
                        "user.name=Fixture",
                        "-c",
                        "user.email=fixture@example.com",
                        "-c",
                        "commit.gpgsign=false",
                        *args,
                    ],
                    cwd=root,
                    stderr=subprocess.DEVNULL,
                    text=True,
                ).strip()

            git("init", "-q", "-b", "main")
            file = root / "fixture.txt"
            file.write_text("keep\nremove\n")
            git("add", ".")
            git("commit", "-qm", "Base")
            self.assertEqual(branch_changes(root), (0, 0))
            git("update-ref", "refs/remotes/upstream/stable", git("rev-parse", "HEAD"))
            git(
                "symbolic-ref",
                "refs/remotes/upstream/HEAD",
                "refs/remotes/upstream/stable",
            )
            file.write_text("keep\nfirst\nsecond\n")
            git("add", ".")
            git("commit", "-qm", "Branch changes")
            file.write_text("staged change\n")
            git("add", ".")
            (root / "untracked.txt").write_text("untracked\n")
            self.assertEqual(branch_changes(root), (2, 1))

            provider = Provider(home=root)
            state = {
                "config": {"statusline_items": ["branch-changes"]},
                "thread": {"workspace": {"cwd": str(root)}},
            }
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                footer = provider.render(state)
                if footer["type"] == "row":
                    break
                time.sleep(0.01)
            self.assertEqual(
                footer["children"][0]["children"],
                [
                    {"type": "text", "props": {"color": "green"}, "children": ["+2"]},
                    " ",
                    {"type": "text", "props": {"color": "red"}, "children": ["-1"]},
                ],
            )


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
    def test_plugin_manifests_and_server_report_package_version(self):
        root = Path(__file__).resolve().parents[1]
        version = tomllib.loads((root / "pyproject.toml").read_text())["project"][
            "version"
        ]
        for manifest in ("plugin.json", ".codex-plugin/plugin.json"):
            self.assertEqual(
                json.loads((root / manifest).read_text())["version"], version
            )
        self.assertEqual(
            respond("initialize", {}, Provider())["serverInfo"]["version"], version
        )

    def test_sparse_snapshot_uses_saved_thread_fields_in_theme_colors(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            database = sqlite3.connect(home / "state_5.sqlite")
            try:
                database.execute(
                    "CREATE TABLE threads (id TEXT PRIMARY KEY, name TEXT, "
                    "sandbox_policy TEXT, tokens_used INTEGER)"
                )
                database.execute(
                    "INSERT INTO threads VALUES (?, ?, ?, ?)",
                    ("abc", "Resumed thread", '{"type":"disabled"}', 178000),
                )
                database.commit()
            finally:
                database.close()

            provider = Provider(home=home)
            provider.entries["abc"] = {
                "busy": True,
                "cost": None,
                "state": "awaiting",
                "next": 0,
            }
            state = {
                "config": {
                    "statusline_items": ["thread-name", "permissions", "used-tokens"]
                },
                "thread": {"id": "abc", "name": None, "usage": {}},
            }
            fields = provider.render(state)["children"][:3]
            self.assertEqual(
                [(row["children"][0], row["props"]["color"]) for row in fields],
                [
                    ("Resumed thread", "status-thread"),
                    ("🔒 Full Access", "status-mode"),
                    ("🪙 178,000", "status-usage"),
                ],
            )
            state["thread"].update(
                name="Renamed live",
                permissions={"display_name": "Read Only"},
                usage={"total": {"total_input_tokens": 121, "output_tokens": 9}},
            )
            fields = provider.render(state)["children"][:3]
            self.assertEqual(
                [row["children"][0] for row in fields],
                ["Renamed live", "🔒 Read Only", "🪙 130"],
            )

    def test_missing_local_data_does_not_add_placeholders(self):
        with tempfile.TemporaryDirectory() as directory:
            provider = Provider(home=directory)
            state = {
                "config": {
                    "statusline_items": ["thread-name", "permissions", "used-tokens"]
                },
                "thread": {"name": None, "usage": {}},
            }
            self.assertEqual(provider.render(state)["children"], ["⏳"])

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
                "⏳",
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
            ["⏳", "Review release"],
        )
        state["config"]["statusline_items"] = ["thread-name"]
        self.assertEqual(
            [part["children"][0] for part in provider.render(state)["children"]],
            ["Review release", "⏳"],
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
            ["⏳"],
        )
        self.assertNotIn("def", provider.entries)

    def test_errors(self):
        with self.assertRaises(ValueError):
            respond("resources/read", {"uri": "bad"}, Provider())
        with self.assertRaises(KeyError):
            respond("unknown", {}, Provider())


if __name__ == "__main__":
    unittest.main()
