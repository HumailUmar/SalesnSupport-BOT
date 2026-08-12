"""
LLM Cost Service

Calculates, records, and aggregates LLM API costs using existing pricing sources
(DB routing_rules, _BUILTIN_COSTS, llm_provider_comparison_data.MODEL_COMPARISON_DATA).

No new hardcoded pricing dicts — all resolution flows through existing sources.
"""

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

logger = logging.getLogger(__name__)

# Module-level set keeps strong references to background tasks (prevents GC).
_background_tasks: set[asyncio.Task] = set()


# ---------------------------------------------------------------------------
# Pricing resolution
# ---------------------------------------------------------------------------


def _resolve_pricing(
    model_name: str,
    routing_rules: dict | None,
) -> tuple[float | None, float | None]:
    """
    Return (input_cost_per_1k, output_cost_per_1k) in USD.

    Priority:
    1. routing_rules["cost_per_1k_input/output"]  — DB, per-config override
    2. model_router._BUILTIN_COSTS / _BUILTIN_OUTPUT_COSTS — exact-match tables
    3. llm_provider_comparison_data.MODEL_COMPARISON_DATA — prefix-match, convert 1M -> 1k
    4. None, None                                  — unknown model, cost not tracked
    """
    # 1. DB override wins
    if routing_rules:
        inp = routing_rules.get("cost_per_1k_input")
        out = routing_rules.get("cost_per_1k_output")
        if inp is not None:
            return float(inp), float(out) if out is not None else None

    # Normalize model name: strip trailing date suffixes like -20241022
    normalized = re.sub(r"-\d{8}$", "", model_name.lower())

    try:
        from src.services.agents.routing.model_router import _BUILTIN_COSTS, _BUILTIN_OUTPUT_COSTS
    except ImportError:
        return None, None

    try:
        from src.services.agents.llm_provider_comparison_data import MODEL_COMPARISON_DATA
    except ImportError:
        MODEL_COMPARISON_DATA = {}

    builtin_inp: float | None = None
    builtin_out: float | None = None
    preset_inp: float | None = None
    preset_out: float | None = None

    # 2. Exact-match against built-in tables (normalized strips date suffix)
    for key in _BUILTIN_COSTS:
        if normalized == key or normalized.startswith(key + "-") or key == normalized:
            builtin_inp = _BUILTIN_COSTS[key]
            builtin_out = _BUILTIN_OUTPUT_COSTS.get(key)
            break

    # 3. Prefix-match MODEL_COMPARISON_DATA for additional coverage
    for preset_key, preset in MODEL_COMPARISON_DATA.items():
        if normalized.startswith(preset_key.lower()) or preset_key.lower() in normalized:
            raw_inp = preset.get("cost_input_per_1m") or 0
            raw_out = preset.get("cost_output_per_1m") or 0
            preset_inp = raw_inp / 1000 if raw_inp else None
            preset_out = raw_out / 1000 if raw_out else None
            break

    if builtin_inp is not None:
        # Use builtin output rate first; fall back to preset if not declared
        out_rate = builtin_out if builtin_out is not None else preset_out
        return builtin_inp, out_rate

    if preset_inp is not None:
        return preset_inp, preset_out

    return None, None


def calculate_cost(
    model_name: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
    routing_rules: dict | None = None,
) -> float | None:
    """
    Calculate estimated USD cost for one LLM call.

    Anthropic cache pricing:
      cache_read_tokens:     10% of input rate
      cache_creation_tokens: 125% of input rate (5-min TTL tier)
    Returns None when model pricing is unknown.
    """
    inp_rate, out_rate = _resolve_pricing(model_name, routing_rules)
    if inp_rate is None:
        return None

    billable_input = max(0, input_tokens - cache_read_tokens - cache_creation_tokens)
    cost = (
        (billable_input * inp_rate / 1000)
        + (cache_read_tokens * inp_rate * 0.10 / 1000)
        + (cache_creation_tokens * inp_rate * 1.25 / 1000)
        + ((output_tokens * out_rate / 1000) if out_rate else 0)
    )
    return round(cost, 8)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


async def _persist_llm_usage(payload: dict) -> None:
    """Write one LLMTokenUsage document."""
    from src.models_mongo.llm_token_usage import LLMTokenUsage

    try:
        await LLMTokenUsage(**payload).insert()
    except Exception as e:
        logger.error(f"LLM usage persist error: {e}")


def fire_persist_llm_usage(
    tenant_id: UUID,
    provider: str,
    model_name: str,
    input_tokens: int,
    output_tokens: int,
    agent_id: UUID | None = None,
    conversation_id: UUID | None = None,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
    cached_input_tokens: int = 0,
    optimization_flags: dict | None = None,
    routing_rules: dict | None = None,
) -> None:
    """
    Non-blocking fire-and-forget DB write.

    Schedules a background asyncio task with a strong reference to prevent GC.
    Never raises — all errors are logged and swallowed.
    """
    try:
        cost = calculate_cost(
            model_name,
            input_tokens,
            output_tokens,
            cache_read_tokens,
            cache_creation_tokens,
            routing_rules,
        )
        payload = {
            "tenant_id": str(tenant_id),
            "provider": provider,
            "model_name": model_name,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": cache_read_tokens or None,
            "cache_creation_tokens": cache_creation_tokens or None,
            "cached_input_tokens": cached_input_tokens or None,
            "estimated_cost_usd": cost,
            "optimization_flags": optimization_flags,
            "agent_id": str(agent_id) if agent_id else None,
            "conversation_id": str(conversation_id) if conversation_id else None,
        }
        task = asyncio.create_task(_persist_llm_usage(payload))
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
    except Exception as e:
        logger.error(f"fire_persist_llm_usage scheduling error: {e}")


# ---------------------------------------------------------------------------
# Analytics queries (called by billing controller)
# ---------------------------------------------------------------------------


async def get_cost_summary(
    tenant_id: UUID,
    start_date: datetime,
    end_date: datetime,
    agent_id: UUID | None = None,
) -> dict:
    """Aggregate token counts and cost for a time period."""

    from src.models_mongo.llm_token_usage import LLMTokenUsage

    match: dict = {
        "tenant_id": str(tenant_id),
        "created_at": {"$gte": start_date, "$lt": end_date},
    }
    if agent_id:
        match["agent_id"] = str(agent_id)

    pipeline = [
        {"$match": match},
        {
            "$group": {
                "_id": None,
                "total_input_tokens": {"$sum": "$input_tokens"},
                "total_output_tokens": {"$sum": "$output_tokens"},
                "total_cache_read_tokens": {"$sum": "$cache_read_tokens"},
                "total_cache_creation_tokens": {"$sum": "$cache_creation_tokens"},
                "total_cached_input_tokens": {"$sum": "$cached_input_tokens"},
                "total_cost_usd": {"$sum": "$estimated_cost_usd"},
                "total_calls": {"$sum": 1},
            }
        },
    ]

    rows = await LLMTokenUsage.get_motor_collection().aggregate(pipeline).to_list(length=1)
    row = rows[0] if rows else {}

    return {
        "total_input_tokens": int(row.get("total_input_tokens") or 0),
        "total_output_tokens": int(row.get("total_output_tokens") or 0),
        "total_cache_read_tokens": int(row.get("total_cache_read_tokens") or 0),
        "total_cache_creation_tokens": int(row.get("total_cache_creation_tokens") or 0),
        "total_cached_input_tokens": int(row.get("total_cached_input_tokens") or 0),
        "total_cost_usd": float(row.get("total_cost_usd") or 0),
        "total_calls": int(row.get("total_calls") or 0),
        "period_start": start_date.isoformat(),
        "period_end": end_date.isoformat(),
    }


async def get_cost_by_model(
    tenant_id: UUID,
    start_date: datetime,
    end_date: datetime,
) -> list[dict]:
    """Cost breakdown grouped by (provider, model_name)."""

    from src.models_mongo.llm_token_usage import LLMTokenUsage

    pipeline = [
        {
            "$match": {
                "tenant_id": str(tenant_id),
                "created_at": {"$gte": start_date, "$lt": end_date},
            }
        },
        {
            "$group": {
                "_id": {"provider": "$provider", "model_name": "$model_name"},
                "input_tokens": {"$sum": "$input_tokens"},
                "output_tokens": {"$sum": "$output_tokens"},
                "cost_usd": {"$sum": "$estimated_cost_usd"},
                "calls": {"$sum": 1},
            }
        },
        # $sum of a null field yields 0, which sorts before real costs anyway —
        # mirrors the original's nulls_last() intent (highest-cost first).
        {"$sort": {"cost_usd": -1}},
    ]

    rows = await LLMTokenUsage.get_motor_collection().aggregate(pipeline).to_list(length=None)
    return [
        {
            "provider": r["_id"]["provider"],
            "model_name": r["_id"]["model_name"],
            "input_tokens": int(r.get("input_tokens") or 0),
            "output_tokens": int(r.get("output_tokens") or 0),
            "cost_usd": float(r.get("cost_usd") or 0),
            "calls": int(r.get("calls") or 0),
        }
        for r in rows
    ]


async def get_savings_estimate(
    tenant_id: UUID,
    start_date: datetime,
    end_date: datetime,
) -> dict:
    """
    Estimate savings from caching vs a baseline of no caching.

    baseline_cost: what the same tokens would cost at full input rate
    actual_cost:   estimated_cost_usd (already accounts for reduced cache rates)
    savings:       baseline_cost - actual_cost
    """

    from src.models_mongo.llm_token_usage import LLMTokenUsage

    match = {
        "tenant_id": str(tenant_id),
        "created_at": {"$gte": start_date, "$lt": end_date},
    }

    pipeline = [
        {"$match": match},
        {
            "$group": {
                "_id": None,
                "actual_cost": {"$sum": "$estimated_cost_usd"},
                "total_calls": {"$sum": 1},
                "total_cached_tokens": {
                    "$sum": {
                        "$add": [
                            {"$ifNull": ["$cache_read_tokens", 0]},
                            {"$ifNull": ["$cache_creation_tokens", 0]},
                            {"$ifNull": ["$cached_input_tokens", 0]},
                        ]
                    }
                },
                "response_cache_hits": {
                    "$sum": {
                        "$cond": [{"$eq": ["$optimization_flags.response_cache_hit", True]}, 1, 0]
                    }
                },
                "batch_calls": {
                    "$sum": {
                        "$cond": [
                            {"$ne": [{"$ifNull": ["$optimization_flags.batch_id", None]}, None]},
                            1,
                            0,
                        ]
                    }
                },
            }
        },
    ]

    rows = await LLMTokenUsage.get_motor_collection().aggregate(pipeline).to_list(length=1)
    row = rows[0] if rows else {}

    actual_cost = float(row.get("actual_cost") or 0)
    total_cached = int(row.get("total_cached_tokens") or 0)

    # Rough baseline: compute what caching saved (average rate not available here,
    # so we report token counts and let the UI do the math if needed)
    return {
        "actual_cost_usd": actual_cost,
        "total_cached_tokens": total_cached,
        "response_cache_hits": int(row.get("response_cache_hits") or 0),
        "batch_calls": int(row.get("batch_calls") or 0),
        "total_calls": int(row.get("total_calls") or 0),
    }
