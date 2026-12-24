import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_thread_cost.provider import Provider, animal_emoji
from codex_thread_cost.server import URI, respond


class AnimalProfile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "SOUL.animal.json"
        mocked = patch("pathlib.Path.home", return_value=self.root)
        mocked.start()
        self.addCleanup(mocked.stop)
        self.provider = Provider(home=self.root / "alternate-codex")
        self.state = {
            "config": {"statusline_items": ["model", "model", "current-dir"]},
            "thread": {"model": {"display_name": "Test model"}},
        }

    def write(self, emoji):
        self.path.write_text(
            json.dumps({"animal": {"emoji": emoji}, "private": "never render"}),
            encoding="utf-8",
        )

    def test_first_in_mcp_response_and_live_updates(self):
        params = {
            "uri": URI,
            "_meta": {"com.openai/codex-statusline-state": self.state},
        }
        baseline = self.provider.render(self.state)
        for emoji in ("🦉", "🐈", "🐘", "🕊️", "🐺"):
            self.write(emoji)
            raw = respond("resources/read", params, self.provider)["contents"][0][
                "text"
            ]
            children = json.loads(raw)["children"]
            self.assertEqual(children[0]["children"], [emoji])
            self.assertEqual(children[1:], baseline["children"])
            self.assertNotIn("never render", raw)
        self.path.unlink()
        self.assertEqual(self.provider.render(self.state), baseline)

    def test_emoji_precedes_cost_without_configured_fields(self):
        baseline = self.provider.render({})
        self.write("🦇")
        result = self.provider.render({})
        self.assertEqual(result["children"][0]["children"], ["🦇"])
        self.assertEqual(result["children"][1], baseline)

    def test_invalid_or_unreadable_profile(self):
        baseline = self.provider.render(self.state)
        for data in (b"", b"\xff", b"[]", b"null", b'{"animal": 42}', b"[" * 2000):
            self.path.write_bytes(data)
            self.assertIsNone(animal_emoji())
        for value in (None, 1, "", "a", {}, [], "🐻🦉", "🐯\n", "\x1b[0m", "\ud800"):
            self.write(value)
            self.assertEqual(self.provider.render(self.state), baseline)
        self.write("🐯")
        with self.path.open("ab") as f:
            f.write(b" " * 65536)
        self.assertIsNone(animal_emoji())
        self.path.unlink()
        self.path.mkdir()
        self.assertIsNone(animal_emoji())

    def test_skip_symlink(self):
        source = self.root / "mascot"
        self.write("🦅")
        self.path.rename(source)
        try:
            self.path.symlink_to(source)
        except OSError:
            self.skipTest("Creating a symlink is unavailable")
        self.assertIsNone(animal_emoji())
