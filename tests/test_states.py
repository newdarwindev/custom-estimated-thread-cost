import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from profile_home import use_empty_home

from codex_thread_cost.provider import Provider
from codex_thread_cost.receipts import inspect


def setUpModule():
    use_empty_home()


class States(unittest.TestCase):
    def test_pricing_and_indexing(self):
        for turn, price, expected in [
            ("turn", None, "pricing"),
            ("other", 1, "indexing"),
            ("turn", 0, "ready"),
        ]:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as d:
                home = Path(d)
                (home / "sessions").mkdir()
                file = home / "sessions/rollout-abc.jsonl"
                file.write_text(
                    json.dumps({"type": "session_meta", "payload": {"id": "abc"}})
                    + "\n"
                    + json.dumps(
                        {
                            "type": "event_msg",
                            "payload": {"type": "task_complete", "turn_id": "turn"},
                        }
                    )
                    + "\n"
                )
                Path(str(file) + ".langfuse").write_text("turn\n")

                class Fake:
                    def __init__(self, config):
                        pass

                    def observations(self, thread):
                        return [
                            {
                                "id": "g",
                                "type": "GENERATION",
                                "totalCost": price,
                                "metadata": {"codex.turn_id": turn},
                            }
                        ]

                p = Provider(config={}, home=home, client_factory=Fake)
                p.entries["abc"] = {
                    "cost": None,
                    "busy": True,
                    "state": "awaiting",
                    "next": 0,
                }
                p.refresh("abc")
                self.assertEqual(p.entries["abc"]["state"], expected)

    def test_expired_attempt_and_skipped_outcome(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "rollout.jsonl"
            file.write_text(
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {"type": "task_complete", "turn_id": "t"},
                    }
                )
            )
            directory = Path(str(file) + ".langfuse-attempts")
            directory.mkdir()
            key = hashlib.sha256(b"t").hexdigest()
            attempt = directory / (key + ".attempt.json")
            attempt.write_text("{}")
            os.utime(attempt, (time.time() - 60, time.time() - 60))
            self.assertEqual(inspect(file)[0], "uncertain")
            (directory / (key + ".outcome.json")).write_text('{"status":"skipped"}')
            self.assertEqual(inspect(file)[0], "skipped")

    def test_missing_config_is_displayable(self):
        p = Provider(config={})
        p.entries["abc"] = {"cost": None, "busy": True, "state": "awaiting", "next": 0}
        p.refresh("abc")
        self.assertEqual(
            p.render({"thread": {"id": "abc"}})["children"], ["⚙️ Setup required"]
        )
