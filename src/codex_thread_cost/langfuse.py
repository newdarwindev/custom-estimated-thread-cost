"""Read-only Langfuse client; never exports observations."""

import base64
import json
import math
import ssl
import time
from collections import defaultdict
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class Client:
    def __init__(self, config):
        self.url = config["base_url"].rstrip("/")
        if not self.url.startswith("https://"):
            raise ValueError("HTTPS required")
        self.context = ssl.create_default_context(cafile=config.get("ca_file"))
        token = base64.b64encode(
            f"{config['public_key']}:{config['secret_key']}".encode()
        ).decode()
        self.headers = {"Authorization": "Basic " + token}

    def pages(self, endpoint="v2/observations", **query):
        deadline = time.monotonic() + 45
        cursor = None
        seen = set()
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("Query deadline exceeded")
            params = dict(
                query,
                limit=100,
                fields="core,basic,time,metadata,model,usage,metrics,trace_context",
            )
            if cursor:
                params["cursor"] = cursor
            request = Request(
                self.url + "/api/public/" + endpoint + "?" + urlencode(params),
                headers=self.headers,
            )
            with urlopen(request, context=self.context, timeout=20) as response:
                body = json.load(response)
            yield from body["data"]
            cursor = body.get("meta", {}).get("cursor")
            if not cursor:
                break
            if cursor in seen:
                raise ValueError("Repeated pagination cursor")
            seen.add(cursor)

    def observations(self, session_id):
        # Query exact sessions first, then whole traces to include child spans.
        def filtered(column, value):
            query = json.dumps(
                [{"type": "string", "column": column, "operator": "=", "value": value}]
            )
            for row in self.pages(filter=query):
                if row.get(column) != value:
                    raise ValueError("Langfuse returned an unrelated observation")
                yield row

        roots = list(filtered("sessionId", session_id))
        yield from roots
        for trace_id in sorted({row["traceId"] for row in roots}):
            yield from filtered("traceId", trace_id)


def observations_for_turn(observations, turn_id):
    turns_by_trace = defaultdict(set)
    for row in observations:
        trace = row.get("traceId")
        turn = row.get("metadata", {}).get("codex.turn_id")
        if trace and turn:
            turns_by_trace[trace].add(turn)

    matched = []
    for row in observations:
        turn = row.get("metadata", {}).get("codex.turn_id")
        if turn == turn_id or (
            not turn and turns_by_trace.get(row.get("traceId")) == {turn_id}
        ):
            matched.append(row)
    return matched


def total_cost(observations):
    seen = set()
    total = 0.0
    missing = False
    generations = 0
    for item in observations:
        if item.get("type") != "GENERATION" or item["id"] in seen:
            continue
        seen.add(item["id"])
        generations += 1
        cost = item.get("calculatedTotalCost")
        if cost is None:
            cost = item.get("totalCost")
        if cost is None:
            cost = item.get("costDetails", {}).get("total")
        if (
            not isinstance(cost, (int, float))
            or isinstance(cost, bool)
            or not math.isfinite(cost)
            or cost < 0
        ):
            missing = True
        else:
            total += cost
    return total, missing or generations == 0
