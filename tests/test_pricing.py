import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from profile_home import use_empty_home

from codex_thread_cost.langfuse import Client
from codex_thread_cost.pricing import Cost, project_catalog, summarize
from codex_thread_cost.provider import Provider


def setUpModule():
    use_empty_home()


def generation(**changes):
    return {
        "id": "g",
        "type": "GENERATION",
        "model": "test-1.2",
        "metadata": {"codex.turn_id": "turn"},
        "costDetails": {},
        "totalCost": None,
        "usageDetails": {
            "input": 1000,
            "input_cached_tokens": 2000,
            "output": 300,
            "output_reasoning_tokens": 100,
            "total": 3400,
        },
    } | changes


def rule():
    fast = {
        "source": "model_parameters",
        "key": "service_tier",
        "operator": "in",
        "values": ["fast", "priority"],
    }
    long = {
        "usageDetailPattern": "^(input|input_cached_tokens)$",
        "operator": "gt",
        "value": 272000,
    }

    def tier(priority, conditions, i, c, o):
        return {
            "priority": priority,
            "isDefault": priority == 0,
            "conditions": conditions,
            "prices": {
                "input": i / 1e6,
                "input_cached_tokens": c / 1e6,
                "output": o / 1e6,
                "output_reasoning_tokens": o / 1e6,
            },
        }

    return {
        "modelName": "test-1.2",
        "matchPattern": r"^test\-1\.2$",
        "unit": "TOKENS",
        "isLangfuseManaged": False,
        "pricingTiers": [
            tier(0, [], 8, 0.4, 40),
            tier(3, [long], 16, 0.8, 60),
            tier(2, [fast], 16, 0.8, 80),
            tier(1, [fast, long], 32, 1.6, 120),
        ],
    }


class Pricing(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.models.return_value = [rule()]
        self.catalog = project_catalog([generation()], self.client)

    def test_numbered_catalog_pages_only_for_unpriced_rows(self):
        client = Client(
            {"base_url": "https://example.com", "public_key": "p", "secret_key": "s"}
        )
        with patch.object(client, "get") as get:
            self.assertEqual(project_catalog([generation(totalCost=0)], client), {})
            get.assert_not_called()
            get.side_effect = [
                {"data": [], "meta": {"totalPages": 2}},
                {"data": [rule()], "meta": {"totalPages": 2}},
            ]
            self.assertEqual(project_catalog([generation()], client), self.catalog)
            get.assert_called_with("models", page=2, limit=100)

    def test_cost_precedence_and_deduplication(self):
        row = generation()
        self.assertAlmostEqual(summarize([row, row], self.catalog).amount, 0.0248)
        for field in (
            {"totalCost": 0},
            {"calculatedTotalCost": 0},
            {"costDetails": {"total": 0}},
        ):
            for rows in ([row, row | field], [row | field, row]):
                self.assertEqual(summarize(rows, self.catalog), Cost(0, False, False))
        partial = summarize(
            [row, generation(id="other", model="unknown")], self.catalog
        )
        self.assertTrue(partial.estimated and partial.pending)
        self.assertAlmostEqual(partial.amount, 0.0248)

    def test_per_generation_tiers_count_cached_input_at_boundary(self):
        for cached, service, expected in [
            (271000, "default", 0.1324),
            (271000, "fast", 0.2648),
            (271001, None, 0.2568008),
            (271001, "priority", 0.5136016),
        ]:
            with self.subTest(cached=cached, service=service):
                row = generation(modelParameters={"service_tier": service})
                row["usageDetails"].update(
                    input_cached_tokens=cached, total=1400 + cached
                )
                cost = summarize([row, generation(id="second")], self.catalog)
                self.assertAlmostEqual(cost.amount, expected + 0.0248)
                self.assertTrue(cost.estimated)
                self.assertFalse(cost.pending)

    def test_no_guess_for_ambiguous_or_incomplete_data(self):
        for changes in [
            {"totalCost": -1},
            {"totalCost": False},
            {"inputCost": 0.5},
            {"costDetails": {"input": 1}},
            {"model": "test-1.2-preview"},
            {"modelParameters": {"service_tier": "unknown"}},
            {"usageDetails": {"input": 10, "output": 1, "total": 10}},
            {"usageDetails": {"input": 10, "output": True, "total": 11}},
            {"usageDetails": {"input": 10, "output": -1, "total": 9}},
            {"usageDetails": {"input": 10, "output": 1, "audio": 1, "total": 12}},
            {"usageDetails": {}},
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(
                    summarize([generation(**changes)], self.catalog),
                    Cost(None, True, False),
                )
        bad = rule()
        bad["pricingTiers"][1]["conditions"] = [{"operator": "unknown"}]
        for rules in [
            [rule(), rule()],
            [rule() | {"matchPattern": ".*"}],
            [rule() | {"unit": "SECONDS"}],
            [rule() | {"isLangfuseManaged": True}],
            [rule() | {"startDate": "2027-01-01"}],
            [bad],
        ]:
            self.client.models.return_value = rules
            rows = [generation()]
            self.assertEqual(
                summarize(rows, project_catalog(rows, self.client)),
                Cost(None, True, False),
            )
        self.client.models.side_effect = HTTPError(
            "https://example.com", 403, "", {}, None
        )
        self.assertEqual(project_catalog([generation()], self.client), {})

    def test_footer_distinguishes_missing_estimated_and_reported_prices(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "sessions").mkdir()
            file = home / "sessions/rollout-abc.jsonl"
            records = [
                {"type": "session_meta", "payload": {"id": "abc"}},
                {
                    "type": "event_msg",
                    "payload": {"type": "task_complete", "turn_id": "turn"},
                },
            ]
            file.write_text("".join(json.dumps(r) + "\n" for r in records))
            Path(str(file) + ".langfuse").write_text("turn\n")
            self.client.observations.return_value = [generation(), generation()]
            provider = Provider(
                config={}, home=home, client_factory=lambda _: self.client
            )
            provider.entries["abc"] = {
                "cost": None,
                "busy": True,
                "state": "awaiting",
                "next": 0,
            }

            def footer():
                provider.refresh("abc")
                return provider.render_cost({"thread": {"id": "abc"}})["children"]

            self.client.models.return_value = []
            self.assertEqual(footer(), ["🧮 Pricing pending"])
            self.client.models.return_value = [rule()]
            display = footer()
            self.assertEqual(display[0]["children"], ["💰 ≈$0.025"])
            self.assertEqual(display[2]["children"], ["≈$0.025"])
            self.assertEqual(provider.entries["abc"]["state"], "ready")
            previous = generation(id="previous", metadata={"codex.turn_id": "older"})
            self.client.observations.return_value = [
                previous,
                generation(totalCost=0.1),
            ]
            display = footer()
            self.assertEqual(display[0]["children"], ["💰 ≈$0.125"])
            self.assertEqual(display[2]["children"], ["$0.1"])
            self.client.observations.return_value = [generation(totalCost=0)]
            display = footer()
            self.assertEqual(display[0]["children"], ["💰 $0"])
            self.assertEqual(display[2]["children"], ["$0"])
