"""Unified, fully admin-managed negotiation stage ladder.

Supersedes NegotiationService.NEGOTIATION_STAGES/DEFAULT_STAGE_TEMPLATES
(hardcoded Python dicts) and the text-only-override / custom-appended-only
split previously on ProductConfig (negotiation_stage_templates,
custom_negotiation_stages) with one ordered list an admin can freely
add/edit/delete/reorder from the frontend. List position IS the stage
number -- index 0 is Stage 1, moving an entry to index 7 makes it Stage 8.

Existing per-tenant script-text overrides and custom stages are folded into
this list exactly once (see `_build_migrated_stages`) and the legacy fields
are left in place afterward, untouched -- they become read-only migration
source data, never deleted.
"""

import logging
import uuid
from typing import Any, Optional

from src.services.product_config_service import ProductConfigService

logger = logging.getLogger(__name__)


# Legacy NegotiationService.NEGOTIATION_STAGES `price_source` values mapped
# onto the new, more descriptive enum used by the unified stage model.
_LEGACY_PRICE_SOURCE_MAP = {
    "opening_price": "opening_price",
    "hold": "hold",
    "opening_minus_10pct": "opening_minus_pct",
    "second_offer": "second_offer",
    "third_offer": "third_offer",
    "fixed_minus_discount_1": "pricing_table_first_discount",
    "client_budget": "client_budget",
    "client_budget_below_be": "client_budget_below_break_even",
}

# LEGACY. The fixed ten values a stage's price could come from, each pointing
# at one of `PricingRule`'s six hardcoded price columns. Retained only so
# stages saved before Phase C keep computing the same prices -- see
# `NegotiationService._calculate_stage_price`, which tries the generic
# `price_point` path first and falls back to this. New stages authored in the
# Admin Panel never set `price_source`.
VALID_PRICE_SOURCES = {
    "hold",
    "opening_price",
    "second_offer",
    "third_offer",
    "opening_minus_pct",
    "third_offer_minus_pct",
    "pricing_table_first_discount",
    "pricing_table_second_discount",
    "client_budget",
    "client_budget_below_break_even",
}

# Legacy `price_source` -> the generic `PricingItem.price_points` key the
# pricing backfill writes (see scripts/backfill_pricing_items.py's
# PRICE_POINT_MAP). Used to migrate saved stages onto the generic model without
# an admin having to re-author their ladder.
_LEGACY_PRICE_SOURCE_TO_POINT = {
    "opening_price": "opening",
    "second_offer": "second",
    "third_offer": "third",
    "opening_minus_pct": "opening",
    "third_offer_minus_pct": "third",
    "pricing_table_first_discount": "third",
    "pricing_table_second_discount": "third",
}

# Legacy sources that aren't a price point at all — they read the client's own
# stated budget. These become the `use_client_budget` / `allow_below_floor`
# booleans, which say what the stage *does* rather than naming a column.
_LEGACY_BUDGET_SOURCES = {"client_budget", "client_budget_below_break_even"}

_EDITABLE_STAGE_FIELDS = {
    "name",
    "template",
    "kind",
    # Generic (Phase C): what price this stage should quote.
    "price_point",
    "use_client_budget",
    "allow_below_floor",
    "discount_percentage",
    # Legacy, still writable so an existing ladder can be edited without
    # silently losing its price behaviour.
    "price_source",
    "can_offer_discount",
    "can_offer_instalment",
    "skip_if_urgent",
}


def migrate_stage_shape(stage: dict[str, Any]) -> dict[str, Any]:
    """Project a saved stage onto the generic fields, in memory.

    Applied on read rather than as a destructive rewrite, so a tenant's stored
    ladder is never mutated behind their back and rolling back Phase C is just
    a code change. A stage that already carries `price_point` or the budget
    booleans is returned untouched — an admin's own edit always wins over the
    projection.
    """
    if "price_point" in stage or "use_client_budget" in stage:
        return stage

    source = stage.get("price_source") or "hold"
    projected = dict(stage)

    if source in _LEGACY_BUDGET_SOURCES:
        projected["use_client_budget"] = True
        projected["allow_below_floor"] = source == "client_budget_below_break_even"
        projected["price_point"] = None
    else:
        projected["use_client_budget"] = False
        projected["allow_below_floor"] = False
        projected["price_point"] = _LEGACY_PRICE_SOURCE_TO_POINT.get(source)

    return projected


class NegotiationStageConfigService:
    """Loads/mutates a tenant+bot's fully dynamic negotiation stage list."""

    async def get_stages(self, tenant_id: str, product_id: str) -> list[dict[str, Any]]:
        """Admin-facing: the stage list actually saved for this tenant/bot.

        Migrates legacy per-tenant script overrides / custom-appended stages
        into the unified model exactly once, but only when there's real
        legacy data to carry forward. A genuinely new bot -- no saved
        `negotiation_stages` and no legacy fields set -- returns an empty
        list without writing anything, so the Admin Panel shows a blank
        ladder to build from scratch instead of a pre-filled one nobody
        configured. See `get_effective_stages` for what a live negotiation
        falls back to while this is still empty."""
        config_service = ProductConfigService()
        config = await config_service.get_config(tenant_id, product_id)

        if config and config.negotiation_stages:
            return [migrate_stage_shape(stage) for stage in config.negotiation_stages]

        if config and (config.negotiation_stage_templates or config.custom_negotiation_stages):
            migrated = self._build_migrated_stages(config)
            await self._save(tenant_id, product_id, migrated)
            return [migrate_stage_shape(stage) for stage in migrated]

        return []

    async def get_effective_stages(self, tenant_id: str, product_id: str) -> list[dict[str, Any]]:
        """Runtime-facing: the stage list a live negotiation actually runs.

        Returns exactly what this bot has configured -- and an empty list when
        it has configured nothing.

        This used to fall back to the built-in 13-stage ladder, which was
        written for one academic-writing tenant ("the standard your university
        expects", "free plagiarism report"). Any new tenant whose admin hadn't
        reached the Negotiation Stages page yet had their bot silently
        negotiating with someone else's script, in someone else's business's
        voice. Running with no scripted stages is the safer failure: callers
        already handle a short/empty ladder (max_stage floors at 1, and stage
        lookups are bounds-checked), so the bot falls back to a plain
        currency-correct offer line instead of inventing domain claims.

        The default ladder itself is still reachable via `_build_migrated_stages`
        for tenants with real legacy data to carry forward -- see `get_stages`."""
        stages = await self.get_stages(tenant_id, product_id)
        if not stages:
            logger.info(
                "No negotiation stages configured for %s:%s -- running unscripted",
                tenant_id, product_id,
            )
        return stages

    def _build_migrated_stages(self, config) -> list[dict[str, Any]]:
        """Seed the unified list from today's hardcoded defaults plus
        whatever this tenant/bot had already saved in the legacy fields --
        nothing already configured is lost."""
        # Imported locally to avoid a module-level import cycle
        # (negotiation_service imports this module too).
        from src.services.negotiation_service import NegotiationService

        overrides = (config.negotiation_stage_templates if config else None) or {}
        custom_stages = (config.custom_negotiation_stages if config else None) or []

        stages: list[dict[str, Any]] = []
        for stage_num, stage_cfg in sorted(NegotiationService.NEGOTIATION_STAGES.items()):
            default_template = NegotiationService.DEFAULT_STAGE_TEMPLATES.get(stage_num, "")
            template = overrides.get(str(stage_num)) or default_template
            legacy_source = stage_cfg.get("price_source", "hold")
            price_source = _LEGACY_PRICE_SOURCE_MAP.get(legacy_source, "hold")

            discount_percentage = None
            if legacy_source == "opening_minus_10pct":
                discount_percentage = float(stage_cfg.get("discount_percentage_literal", 10.0))

            stages.append(
                {
                    "id": str(uuid.uuid4()),
                    "name": stage_cfg.get("name", f"Stage {stage_num}"),
                    "template": template,
                    "kind": stage_cfg.get("kind", "usp"),
                    "price_source": price_source,
                    "discount_percentage": discount_percentage,
                    "can_offer_discount": bool(stage_cfg.get("can_offer_discount", False)),
                    "can_offer_instalment": bool(stage_cfg.get("can_offer_instalment", False)),
                    # Only the legacy stage-3 (50/50 plan) swaps out for
                    # urgent orders -- generalizes the old hardcoded
                    # stage-number check in NegotiationService.advance_negotiation.
                    "skip_if_urgent": stage_num == 3,
                }
            )

        for custom in custom_stages:
            stages.append(
                {
                    "id": custom.get("id") or str(uuid.uuid4()),
                    "name": custom.get("name", "Custom stage"),
                    "template": custom.get("template", ""),
                    "kind": "usp",
                    "price_source": "hold",
                    "discount_percentage": None,
                    "can_offer_discount": False,
                    "can_offer_instalment": False,
                    "skip_if_urgent": False,
                }
            )

        return stages

    async def add_stage(
        self,
        tenant_id: str,
        product_id: str,
        *,
        name: str,
        template: str,
        kind: str = "usp",
        price_point: Optional[str] = None,
        use_client_budget: bool = False,
        allow_below_floor: bool = False,
        discount_percentage: Optional[float] = None,
        can_offer_discount: bool = False,
        can_offer_instalment: bool = False,
        skip_if_urgent: bool = False,
    ) -> list[dict[str, Any]]:
        """Append a new stage at the end. Admin repositions it afterward via
        `reorder_stages` if it needs to fire earlier.

        `price_point` is a key into this bot's own `PricingItem.price_points`
        and is validated against nothing here on purpose: a bot may author its
        ladder before uploading pricing, and different segments legitimately
        carry different tiers. An unresolvable price point simply holds the
        current price at runtime.
        """
        stages = list(await self.get_stages(tenant_id, product_id))
        stages.append(
            {
                "id": str(uuid.uuid4()),
                "name": name,
                "template": template,
                "kind": kind,
                "price_point": price_point,
                "use_client_budget": use_client_budget,
                "allow_below_floor": allow_below_floor,
                "discount_percentage": discount_percentage,
                "can_offer_discount": can_offer_discount,
                "can_offer_instalment": can_offer_instalment,
                "skip_if_urgent": skip_if_urgent,
            }
        )
        await self._save(tenant_id, product_id, stages)
        return stages

    async def update_stage(
        self, tenant_id: str, product_id: str, stage_id: str, updates: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Edit any subset of a stage's fields in place. Does not change its
        position -- use `reorder_stages` for that."""
        stages = list(await self.get_stages(tenant_id, product_id))
        match = next((s for s in stages if s.get("id") == stage_id), None)
        if not match:
            raise ValueError(f"No negotiation stage with id '{stage_id}'")

        for key, value in updates.items():
            if key not in _EDITABLE_STAGE_FIELDS or value is None:
                continue
            if key == "price_source" and value not in VALID_PRICE_SOURCES:
                continue
            match[key] = value

        await self._save(tenant_id, product_id, stages)
        return stages

    async def delete_stage(
        self, tenant_id: str, product_id: str, stage_id: str
    ) -> list[dict[str, Any]]:
        """Remove a stage -- every stage after it shifts down one position
        (its stage number), since numbering is purely positional. Refuses to
        delete the last remaining stage."""
        stages = list(await self.get_stages(tenant_id, product_id))
        if len(stages) <= 1:
            raise ValueError("Cannot delete the only remaining negotiation stage")

        remaining = [s for s in stages if s.get("id") != stage_id]
        if len(remaining) == len(stages):
            raise ValueError(f"No negotiation stage with id '{stage_id}'")

        await self._save(tenant_id, product_id, remaining)
        return remaining

    async def reorder_stages(
        self, tenant_id: str, product_id: str, stage_ids: list[str]
    ) -> list[dict[str, Any]]:
        """Persist a new full ordering -- `stage_ids` must be a permutation
        of the current stage ids. This is how "priority follows stage
        number" is implemented: moving an id earlier/later in this list is
        what changes when it executes."""
        stages = list(await self.get_stages(tenant_id, product_id))
        by_id = {s["id"]: s for s in stages}

        if len(stage_ids) != len(stages) or set(stage_ids) != set(by_id.keys()):
            raise ValueError("stage_ids must be a permutation of the current stage ids")

        reordered = [by_id[sid] for sid in stage_ids]
        await self._save(tenant_id, product_id, reordered)
        return reordered

    async def _save(self, tenant_id: str, product_id: str, stages: list[dict[str, Any]]) -> None:
        config_service = ProductConfigService()
        updated = await config_service.update_config(
            tenant_id, product_id, {"negotiation_stages": stages}
        )
        if not updated:
            await config_service.create_config(
                tenant_id=tenant_id, product_id=product_id, negotiation_stages=stages
            )
