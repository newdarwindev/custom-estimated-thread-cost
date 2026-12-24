import io
import json
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from profile_home import use_empty_home

from codex_thread_cost.langfuse import Client, connect_ipv4_first
from codex_thread_cost.provider import Provider
from codex_thread_cost.receipts import descendant_threads


def setUpModule():
    use_empty_home()


class Pagination(unittest.TestCase):
    def test_ipv4_is_tried_before_ipv6_and_falls_back(self):
        addresses = [
            (socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("::1", 8443, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 8443)),
        ]
        first = Mock()
        first.connect.side_effect = OSError("IPv4 unavailable")
        second = Mock()
        with (
            patch(
                "codex_thread_cost.langfuse.socket.getaddrinfo", return_value=addresses
            ),
            patch(
                "codex_thread_cost.langfuse.socket.socket", side_effect=[first, second]
            ) as make_socket,
        ):
            self.assertIs(connect_ipv4_first(("example.com", 8443), timeout=2), second)
        self.assertEqual(make_socket.call_args_list[0].args[0], socket.AF_INET)
        self.assertEqual(make_socket.call_args_list[1].args[0], socket.AF_INET6)
        first.close.assert_called_once()

    def test_empty_page_with_cursor_and_field_selection(self):
        client = Client(
            {"base_url": "https://example.com", "public_key": "pk", "secret_key": "sk"}
        )
        bodies = [
            {"data": [], "meta": {"cursor": "next"}},
            {"data": [{"id": "g"}], "meta": {}},
        ]
        with patch(
            "codex_thread_cost.langfuse.urlopen",
            side_effect=[io.BytesIO(json.dumps(b).encode()) for b in bodies],
        ) as request:
            self.assertEqual(list(client.pages()), [{"id": "g"}])
            self.assertIn("cursor=next", request.call_args_list[1].args[0].full_url)
            self.assertNotIn("io%2C", request.call_args_list[0].args[0].full_url)

    def test_repeated_cursor_fails(self):
        client = Client(
            {"base_url": "https://example.com", "public_key": "pk", "secret_key": "sk"}
        )
        body = json.dumps({"data": [], "meta": {"cursor": "same"}}).encode()
        with patch(
            "codex_thread_cost.langfuse.urlopen",
            side_effect=[io.BytesIO(body), io.BytesIO(body)],
        ):
            with self.assertRaises(ValueError):
                list(client.pages())

    def test_foreign_session_rejected(self):
        client = Client(
            {"base_url": "https://example.com", "public_key": "pk", "secret_key": "sk"}
        )
        with patch.object(client, "pages", return_value=iter([{"sessionId": "other"}])):
            with self.assertRaises(ValueError):
                list(client.observations("mine"))


class EndToEnd(unittest.TestCase):
    def test_stdio_round_trip_and_parse_error(self):
        messages = [
            "{",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "resources/read",
                    "params": {"uri": "ui://custom-estimated-thread-cost/footer"},
                }
            ),
        ]
        run = subprocess.run(
            [sys.executable, "-m", "codex_thread_cost.server"],
            input="\n".join(messages) + "\n",
            text=True,
            capture_output=True,
            check=True,
        )
        replies = [json.loads(s) for s in run.stdout.splitlines()]
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1]["id"], 1)
        self.assertEqual(
            json.loads(replies[2]["result"]["contents"][0]["text"])["children"],
            ["⏳"],
        )
        self.assertEqual(run.stderr, "")

    def test_parent_child_cost_and_receipt_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            sessions = home / "sessions"
            sessions.mkdir()
            root = sessions / "rollout-abc.jsonl"
            root.write_text(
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
            Path(str(root) + ".langfuse").write_text("turn\n")
            (sessions / "rollout-def.jsonl").write_text(
                json.dumps(
                    {
                        "type": "session_meta",
                        "payload": {"id": "def", "parent_thread_id": "abc"},
                    }
                )
                + "\n"
            )
            (sessions / "rollout-aaa.jsonl").write_text(
                json.dumps(
                    {
                        "type": "session_meta",
                        "payload": {"id": "aaa", "parent_thread_id": "def"},
                    }
                )
                + "\n"
            )
            self.assertEqual(descendant_threads(home, "abc"), {"abc", "def", "aaa"})

            class Fake:
                latest_visible = False

                def __init__(self, config):
                    pass

                def observations(self, session):
                    rows = [
                        {
                            "id": session,
                            "type": "GENERATION",
                            "totalCost": 0.1,
                            "metadata": {"codex.turn_id": "turn"},
                        }
                    ]
                    if self.latest_visible and session == "abc":
                        latest = {
                            "id": "latest",
                            "type": "GENERATION",
                            "totalCost": 0.04512,
                            "traceId": "latest-trace",
                        }
                        latest_root = {
                            "id": "latest-root",
                            "type": "AGENT",
                            "traceId": "latest-trace",
                            "metadata": {"codex.turn_id": "next"},
                        }
                        rows.extend([latest_root, latest, latest])
                    return rows

            p = Provider(config={}, home=home, client_factory=Fake)
            p.entries["abc"] = {
                "cost": None,
                "state": "awaiting",
                "busy": True,
                "next": 0,
            }
            p.refresh("abc")
            self.assertEqual(p.entries["abc"]["state"], "ready")
            snapshot = {"thread": {"id": "abc"}}
            self.assertEqual(
                p.render(snapshot)["children"],
                [
                    {
                        "type": "text",
                        "props": {"color": "cyan"},
                        "children": ["💰 $0.3"],
                    },
                    " / ",
                    {
                        "type": "text",
                        "props": {"color": "yellow"},
                        "children": ["$0.3"],
                    },
                ],
            )

            with root.open("a") as stream:
                stream.write(
                    json.dumps(
                        {
                            "type": "event_msg",
                            "payload": {"type": "task_complete", "turn_id": "next"},
                        }
                    )
                    + "\n"
                )
            Path(str(root) + ".langfuse").write_text("turn\nnext\n")
            p.refresh("abc")
            self.assertEqual(p.entries["abc"]["state"], "indexing")
            self.assertEqual(p.render(snapshot)["children"][2]["children"], ["—"])
            Fake.latest_visible = True
            p.refresh("abc")
            self.assertEqual(p.entries["abc"]["state"], "ready")
            self.assertEqual(
                p.render(snapshot)["children"][0]["children"], ["💰 $0.345"]
            )
            self.assertEqual(p.render(snapshot)["children"][2]["children"], ["$0.045"])

            class Failed(Fake):
                def observations(self, session):
                    raise HTTPError("https://example.com", 503, "", {}, None)

            p.client_factory = Failed
            p.refresh("abc")
            self.assertIn("🕰️", p.render(snapshot)["children"][-1]["children"][0])
            self.assertIn("HTTP 503", p.render(snapshot)["children"][-1]["children"][0])
            self.assertEqual(p.entries["abc"]["state"], "unavailable")

            class TimedOut(Fake):
                def observations(self, session):
                    raise URLError(TimeoutError("connection timed out"))

            p.client_factory = TimedOut
            p.refresh("abc")
            self.assertIn("timeout", p.render(snapshot)["children"][-1]["children"][0])


if __name__ == "__main__":
    unittest.main()
