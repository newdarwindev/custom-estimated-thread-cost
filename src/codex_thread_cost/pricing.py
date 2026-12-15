"""Read-only estimates for generations ingested before their model was priced."""

import math
import re
from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Cost:
    amount: float | None
    pending: bool
    estimated: bool


def _valid(value):
    return type(value) in (int, float) and value >= 0 and math.isfinite(value)


def _reported(row):
    for key in ("calculatedTotalCost", "totalCost"):
        if row.get(key) is not None:
            return row[key]
    details = row.get("costDetails")
    return details.get("total") if isinstance(details, dict) else None


def _unpriced(row):
    return (
        row.get("type") == "GENERATION"
        and _reported(row) is None
        and row.get("costDetails") in (None, {})
        and row.get("inputCost") is None
        and row.get("outputCost") is None
        and isinstance(row.get("model"), str)
        and bool(row["model"])
        and bool(row.get("usageDetails"))
    )


def project_catalog(observations, client):
    """Use only unambiguous, exact project rules. Never run remote regexes."""
    wanted = {row["model"] for row in observations if _unpriced(row)}
    if not wanted:
        return {}
    matches = defaultdict(list)
    try:
        for model in client.models():
            name = model["modelName"]
            if name in wanted and model.get("isLangfuseManaged") is False:
                matches[name].append(model)
    except (OSError, KeyError, TypeError, ValueError):
        # The optional models API may be unavailable to a read-only key.
        return {}
    catalog = {}
    for name, models in matches.items():
        pattern = "^" + re.escape(name) + "$"
        model = models[0]
        if (
            len(models) == 1
            and model.get("matchPattern") in (pattern, pattern.replace(r"\-", "-"))
            and model.get("unit") == "TOKENS"
            and not model.get("startDate")
        ):
            catalog[name] = model.get("pricingTiers")
    return catalog


def _matches(condition, tier, usage):
    # Support the collector's service tier and combined input thresholds.
    # An unknown condition must never silently select the default rate.
    if (
        condition.get("source") == "model_parameters"
        and condition.get("key") == "service_tier"
        and condition.get("operator") == "in"
        and isinstance(condition.get("values"), list)
    ):
        return tier in condition["values"]
    if (
        condition.get("usageDetailPattern") == "^(input|input_cached_tokens)$"
        and condition.get("operator") == "gt"
        and _valid(condition.get("value"))
    ):
        return usage["input"] + usage.get("input_cached_tokens", 0) > condition["value"]
    raise ValueError("Unsupported pricing condition")


def _estimate(row, tiers):
    usage = row["usageDetails"]
    params = row.get("modelParameters")
    if params is None:
        params = {}
    if not isinstance(usage, dict) or not isinstance(params, dict) or not tiers:
        return None
    # Langfuse splits cached input and reasoning output into additive buckets.
    # An inclusive or incomplete token count would double-count or undercharge.
    if not {"input", "output", "total"} <= usage.keys() or not all(
        type(n) is int and n >= 0 for n in usage.values()
    ):
        return None
    tokens = {k: n for k, n in usage.items() if k != "total" and n}
    if not tokens or sum(tokens.values()) != usage["total"]:
        return None
    service = params.get("service_tier")
    if service not in (None, "auto", "default", "standard", "fast", "priority"):
        return None
    try:
        (default,) = [t for t in tiers if t["isDefault"]]
        if default["conditions"]:
            return None
        prices = default["prices"]
        for tier in sorted(tiers, key=lambda t: t["priority"]):
            if tier["isDefault"]:
                continue
            if not tier["conditions"]:
                return None
            if all(_matches(c, service, usage) for c in tier["conditions"]):
                prices = tier["prices"]
                break
        if all(_valid(prices[k]) for k in tokens):
            return math.fsum(n * prices[k] for k, n in tokens.items())
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
        return None
    return None


def summarize(observations, catalog=None):
    generations = {}
    for row in observations:
        if row.get("type") == "GENERATION":
            # Session and trace queries can straddle a server-side update.
            if row["id"] not in generations or _valid(_reported(row)):
                generations[row["id"]] = row

    amounts = []
    estimated = False
    for row in generations.values():
        amount = _reported(row)
        if catalog and _unpriced(row):
            amount = _estimate(row, catalog.get(row["model"]))
            estimated |= amount is not None
        if _valid(amount):
            amounts.append(amount)
    return Cost(
        math.fsum(amounts) if amounts else None,
        not amounts or len(amounts) != len(generations),
        estimated,
    )
