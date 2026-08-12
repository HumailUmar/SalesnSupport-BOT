"""Agent service - business logic for AI config and customer config management."""

from typing import Any

from loguru import logger

from app.mongo.documents.ai_config import AIConfig
from app.mongo.documents.customer import CustomerConfig
from app.schemas.agent import (
    AIConfigCreate,
    AIConfigUpdate,
    CustomerConfigCreate,
    CustomerConfigResponse,
    AIConfigResponse,
)


# Support Bot Script §6/§11 per-product settings, managed by the Admin Panel.
# Kept as one list so `create_customer_config` can pass through only the ones
# actually supplied — see the comment at its call site for why that matters.
_SUPPORT_SETTING_FIELDS = (
    "default_currency",
    "outreach_file_ready_message",
    "outreach_submission_confirmed_message",
    "outreach_results_available_message",
    "outreach_revision_ready_message",
    "order_status_template_in_progress",
    "order_status_template_delayed",
    "order_status_template_completed",
    "escalation_contact_support",
    "escalation_contact_sales",
    "followup_escalation_days",
    "file_sharing_contact",
    "feature_file_sharing_enabled",
)


def _resolve_engine_room_bot_link(
    config: CustomerConfig, update_data: dict[str, Any]
) -> None:
    """Decide what an update payload does to ``engine_room_bot_id``.

    Mutates ``update_data`` in place. The link is what tags every record
    Engine Room creates for this product with the right bot (``?bot_id=``,
    see ``services/crm_client.py::_BOT_SCOPED_PATHS``); losing it is silent
    and only shows up as "this bot's conversations appear under every bot",
    so the three cases are resolved explicitly rather than by the generic
    ``setattr`` loop:

    - **key absent** -- ``exclude_unset=True`` already dropped it; the stored
      link survives. This is the common case (any caller that predates the
      field, and this module's own ``PUT /api/settings/widget``).
    - **explicit ``null``** -- treated as "not supplied", NOT as "unlink".
      Engine Room's Persona tab round-trips the whole config it last read, so
      a payload assembled before the link existed (or a client-side model that
      simply doesn't carry the field) would otherwise clear a working link on
      an unrelated save. Rejecting a genuine unlink costs one explicit call;
      accepting a spurious one silently un-tags every future record.
    - **explicit ``""``** -- the documented way to actually unlink, since it
      cannot be produced by a model that never knew about the field.
    """
    if "engine_room_bot_id" not in update_data:
        return

    incoming = update_data["engine_room_bot_id"]
    current = config.engine_room_bot_id

    if incoming is None:
        del update_data["engine_room_bot_id"]
        if current:
            logger.warning(
                "engine_room_bot_link_clear_ignored product_id={} bot_id={} -- "
                "update payload sent engine_room_bot_id=null; keeping the "
                'existing link (send "" to unlink deliberately)',
                config.id, current,
            )
        return

    normalized = incoming.strip() or None
    update_data["engine_room_bot_id"] = normalized

    if normalized == current:
        return
    if normalized is None:
        logger.info(
            "engine_room_bot_link_removed product_id={} previous_bot_id={}",
            config.id, current,
        )
    else:
        logger.info(
            "engine_room_bot_link_changed product_id={} previous_bot_id={} new_bot_id={}",
            config.id, current, normalized,
        )


def _initial_full_script_mode(data: CustomerConfigCreate) -> bool:
    """Decide ``full_script_mode`` for a BRAND NEW ``CustomerConfig`` only.

    Closes the gap found 2026-08-06: ``full_script_mode`` defaults to
    ``False``, and nothing ever set it to ``True`` automatically, so even
    once ``full_script`` correctly round-tripped (see ``full_script_
    service.py``), a newly created tenant would silently run this module's
    old academic-hardcoded pipeline until a human separately remembered to
    flip the flag via the CLI or an explicit API call — "generic-capable,
    not yet generic" for every single new bot, indefinitely.

    - **Caller explicitly set it** (``True`` or ``False``) — respected
      exactly, no inference. This is the common case for any caller that
      already knows about the field.
    - **Caller left it unset** (``None``) **and this same create payload
      already carries a real ``full_script`` AND a linked
      ``engine_room_bot_id``** — auto-enable. Engine Room's own brief
      confirms they inject ``full_script`` on every create/update, so a
      bot THEY provision arrives with a real script already in the same
      call that creates it; a `engine_room_bot_id` is required too because
      full-script mode's other tool calls (pricing/scenarios/payments) are
      unreliable without it (see ``CustomerConfig.full_script_mode``'s own
      doc comment) — auto-enabling without a working bot link would trade
      one broken default for another.
    - **Otherwise** — ``False``, the unchanged existing default. This
      module's own demo/seed tooling and the entire test suite never send
      ``full_script`` on create, so nothing about their behaviour changes.

    Deliberately CREATE-only. See ``update_customer_config`` — an update to
    an EXISTING config never auto-flips this, on purpose: silently
    switching a live tenant's entire reply pipeline as a side effect of an
    unrelated field showing up is exactly the class of high-blast-radius
    action this project's own history says needs an explicit human
    decision, not an inference. A brand new config has no prior live
    behaviour to disrupt, which is what makes auto-enabling safe here and
    nowhere else.
    """
    if data.full_script_mode is not None:
        return bool(data.full_script_mode)
    has_script = bool((data.full_script or "").strip())
    has_bot_link = bool((data.engine_room_bot_id or "").strip())
    return has_script and has_bot_link


def _resolve_full_script_update(
    config: CustomerConfig, update_data: dict[str, Any]
) -> None:
    """Decide what an update payload does to ``full_script``.

    Same three-way shape as :func:`_resolve_engine_room_bot_link` above, for
    the same underlying reason: Engine Room's brief says it injects
    ``full_script`` on EVERY create/update, so an explicit ``null`` reaching
    here would be anomalous, not a deliberate clear — and since this field
    is the bot's entire operating document in full-script mode, silently
    blanking it on an unrelated save would break that bot's real behaviour
    (a blank system prompt), not just mis-tag some records the way a lost
    ``engine_room_bot_id`` link does. Treated as opaque text throughout —
    never parsed, per Engine Room's own instruction.

    - **key absent** — unchanged, the stored script survives.
    - **explicit ``null``** — treated as "not supplied"; the stored script
      survives, and this is logged since it's an unexpected shape for a
      field Engine Room says it always sends populated.
    - **explicit ``""`` or a real string** — applied as given. An empty
      string is accepted at face value (an admin might genuinely clear it
      while `full_script_mode` is off) rather than second-guessed the way
      the bot-link field's empty string has special "unlink" meaning here —
      there's no equivalent special value for this field.
    """
    if "full_script" not in update_data:
        return

    incoming = update_data["full_script"]
    if incoming is None:
        del update_data["full_script"]
        if config.full_script:
            logger.warning(
                "full_script_clear_ignored product_id={} -- update payload "
                "sent full_script=null; keeping the existing stored script",
                config.id,
            )


class AgentService:
    """Handles agent configuration business logic."""

    def __init__(self, db: Any = None) -> None:
        pass

    async def _assert_workspace_mode_allowed(
        self,
        user_id: str,
        workspace_mode: str | None,
        *,
        plan: str = "free",
    ) -> None:
        if (workspace_mode or "").strip().lower() != "container":
            return
        from fastapi import HTTPException, status

        from app.workspace.policy import container_block_reason
        from app.workspace.types import WorkspaceMode

        block = container_block_reason(
            plan=plan,
            subscription_active=True,
            workspace_mode_override="container",
            requested_mode=WorkspaceMode.CONTAINER,
        )
        if block:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=block,
            )

    async def create_ai_config(
        self, user_id: str, data: AIConfigCreate
    ) -> AIConfigResponse:
        """Create a new AI configuration."""
        # If setting as default, unset other defaults
        if data.is_default:
            await self._unset_default_ai_configs(user_id)

        config = AIConfig(
            user_id=user_id,
            name=data.name,
            provider=data.provider,
            model=data.model,
            api_key=data.api_key,
            api_base=data.api_base,
            system_prompt=data.system_prompt,
            temperature=data.temperature,
            max_tokens=data.max_tokens,
            is_default=data.is_default,
        )
        await config.insert()
        return AIConfigResponse.model_validate(config)

    async def list_ai_configs(
        self, user_id: str
    ) -> list[AIConfigResponse]:
        """List all AI configs for a user."""
        configs = (
            await AIConfig.find(AIConfig.user_id == user_id)
            .sort(-AIConfig.created_at)
            .to_list()
        )
        return [AIConfigResponse.model_validate(c) for c in configs]

    async def get_ai_config(
        self, config_id: str, user_id: str
    ) -> AIConfigResponse | None:
        """Get a specific AI config."""
        config = await AIConfig.find_one(AIConfig.id == config_id, AIConfig.user_id == user_id)
        if config is None:
            return None
        return AIConfigResponse.model_validate(config)

    async def update_ai_config(
        self, config_id: str, user_id: str, data: AIConfigUpdate
    ) -> AIConfigResponse | None:
        """Update an AI config."""
        config = await AIConfig.find_one(AIConfig.id == config_id, AIConfig.user_id == user_id)
        if config is None:
            return None

        update_data = data.model_dump(exclude_unset=True)

        # Keep existing key when the client omits or sends an empty api_key
        if "api_key" in update_data and not (update_data.get("api_key") or "").strip():
            update_data.pop("api_key")

        # If setting as default, unset other defaults
        if update_data.get("is_default"):
            await self._unset_default_ai_configs(user_id, exclude_id=config_id)

        for key, value in update_data.items():
            setattr(config, key, value)

        await config.save()
        return AIConfigResponse.model_validate(config)

    async def delete_ai_config(
        self, config_id: str, user_id: str
    ) -> bool:
        """Delete an AI config."""
        config = await AIConfig.find_one(AIConfig.id == config_id, AIConfig.user_id == user_id)
        if config is None:
            return False
        await config.delete()
        return True

    async def create_customer_config(
        self, user_id: str, data: CustomerConfigCreate
    ) -> CustomerConfigResponse:
        """Create a new customer config."""
        from app.services.skill_filter import filter_tenant_skill_ids

        skill_ids = await filter_tenant_skill_ids(user_id, data.skill_ids)
        await self._assert_workspace_mode_allowed(user_id, data.workspace_mode)
        config = CustomerConfig(
            name=data.name,
            short_code=(data.short_code.strip() if data.short_code else None),
            user_id=user_id,
            ai_config_id=data.ai_config_id,
            skill_ids=skill_ids,
            knowledge_base_ids=data.knowledge_base_ids,
            auto_reply_rules=[rule.model_dump() for rule in data.auto_reply_rules],
            channel_prompt=data.channel_prompt,
            welcome_message=data.welcome_message,
            offline_message=data.offline_message,
            theme=data.theme,
            domains=data.domains,
            position=data.position,
            enabled=data.enabled,
            widget_session_ttl_hours=data.widget_session_ttl_hours,
            workspace_mode=data.workspace_mode,
            agent_name=data.agent_name,
            role=data.role,
            business_name=data.business_name,
            tone=data.tone,
            response_style=data.response_style,
            ai_identity_script=data.ai_identity_script,
            out_of_context_message=data.out_of_context_message,
            emoji_enabled=data.emoji_enabled,
            typing_delay_enabled=data.typing_delay_enabled,
            typing_speed_min_ms=data.typing_speed_min_ms,
            typing_speed_max_ms=data.typing_speed_max_ms,
            response_delay_min_ms=data.response_delay_min_ms,
            response_delay_max_ms=data.response_delay_max_ms,
            language_default=data.language_default,
            language_auto_detect=data.language_auto_detect,
            session_timeout_hours=data.session_timeout_hours,
            debounce_window_seconds=data.debounce_window_seconds,
            memory_window_n=data.memory_window_n,
            price_validity_hours=data.price_validity_hours,
            unsupported_message_fallback=data.unsupported_message_fallback,
            support_keywords=data.support_keywords,
            question_bank_confidence_threshold=data.question_bank_confidence_threshold,
            escalation_keywords=data.escalation_keywords,
            escalation_handover_message=data.escalation_handover_message,
            feature_voice_enabled=data.feature_voice_enabled,
            feature_file_reading_enabled=data.feature_file_reading_enabled,
            unsupported_file_message=data.unsupported_file_message,
            grade_failure_threshold=data.grade_failure_threshold,
            grade_low_threshold=data.grade_low_threshold,
            chunk_size=data.chunk_size,
            escalate_on_unpriceable_quote=data.escalate_on_unpriceable_quote,
            urgent_deadline_hours=data.urgent_deadline_hours,
            # Stored stripped-or-None so `""`/whitespace can never become a
            # literal `?bot_id=` value on the wire (CrmClient normalizes too,
            # but the stored field is what diagnostics and the Persona tab read
            # back, and those must agree with what actually gets sent).
            engine_room_bot_id=(data.engine_room_bot_id or "").strip() or None,
            full_script_mode=_initial_full_script_mode(data),
            full_script=data.full_script,
            # Support Bot Script §6/§11 settings. Splatted from a None-filtered
            # dict rather than listed as explicit kwargs: several of them carry
            # the script's verbatim default ON THE DOCUMENT, and passing the
            # schema's `None` for an omitted field would overwrite that default
            # with nothing — silently un-configuring the milestone messages for
            # every product created through this endpoint.
            **{
                field: value
                for field in _SUPPORT_SETTING_FIELDS
                if (value := getattr(data, field, None)) is not None
            },
        )
        await config.insert()
        if config.engine_room_bot_id:
            logger.info(
                "engine_room_bot_link_created product_id={} bot_id={}",
                config.id, config.engine_room_bot_id,
            )
        if config.full_script_mode and data.full_script_mode is None:
            logger.info(
                "full_script_mode_auto_enabled product_id={} bot_id={} -- "
                "create payload carried a full_script and a linked "
                "engine_room_bot_id with no explicit full_script_mode, so "
                "this new product was opted into full-script mode "
                "automatically (see _initial_full_script_mode)",
                config.id, config.engine_room_bot_id,
            )
        return CustomerConfigResponse.model_validate(config)

    async def list_customer_configs(
        self, user_id: str
    ) -> list[CustomerConfigResponse]:
        """List all customer configs for a user."""
        configs = (
            await CustomerConfig.find(CustomerConfig.user_id == user_id)
            .sort(-CustomerConfig.created_at)
            .to_list()
        )
        return [CustomerConfigResponse.model_validate(c) for c in configs]

    async def get_customer_config(
        self, config_id: str, user_id: str
    ) -> CustomerConfigResponse | None:
        """Get a specific customer config."""
        config = await CustomerConfig.find_one(
            CustomerConfig.id == config_id,
            CustomerConfig.user_id == user_id,
        )
        if config is None:
            return None
        return CustomerConfigResponse.model_validate(config)

    async def update_customer_config(
        self, config_id: str, user_id: str, data: CustomerConfigCreate
    ) -> CustomerConfigResponse | None:
        """Update a customer config."""
        config = await CustomerConfig.find_one(
            CustomerConfig.id == config_id,
            CustomerConfig.user_id == user_id,
        )
        if config is None:
            return None

        from app.services.skill_filter import filter_tenant_skill_ids

        update_data = data.model_dump(exclude_unset=True)
        next_mode = update_data.get("workspace_mode", config.workspace_mode)
        await self._assert_workspace_mode_allowed(
            user_id,
            next_mode,
            plan=config.plan or "free",
        )
        _resolve_engine_room_bot_link(config, update_data)
        _resolve_full_script_update(config, update_data)
        for key, value in update_data.items():
            if key == "auto_reply_rules":
                value = [rule.model_dump() for rule in data.auto_reply_rules]
            if key == "skill_ids" and value is not None:
                value = await filter_tenant_skill_ids(user_id, value)
            setattr(config, key, value)

        await config.save()
        return CustomerConfigResponse.model_validate(config)

    async def delete_customer_config(
        self, config_id: str, user_id: str
    ) -> bool:
        """Delete a customer (product) config."""
        config = await CustomerConfig.find_one(
            CustomerConfig.id == config_id,
            CustomerConfig.user_id == user_id,
        )
        if config is None:
            return False
        await config.delete()
        return True

    async def _unset_default_ai_configs(
        self, user_id: str, exclude_id: str | None = None
    ) -> None:
        """Unset all default AI configs for a user, optionally excluding one."""
        criteria = [AIConfig.user_id == user_id, AIConfig.is_default == True]  # noqa: E712
        if exclude_id:
            criteria.append(AIConfig.id != exclude_id)

        configs = await AIConfig.find(*criteria).to_list()
        for config in configs:
            config.is_default = False
            await config.save()
