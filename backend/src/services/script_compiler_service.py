"""Compiles one bot's full operating script -- Persona/Identity, the
negotiation stage ladder, and Pricing/Instalment/Escalation configuration --
into a single Markdown document.

This is the Admin Panel's "Full Script" preview: everything an admin
configures across the Persona page, the Negotiation Stages page, and Engine
Room's own settings, combined into what should be the one thing driving the
bot's behavior -- no separate hardcoded script living in the AI Engine.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from src.services.ai_module_admin_service import AIModuleAdminError, AIModuleAdminService
from src.services.negotiation_stage_service import NegotiationStageConfigService
from src.services.product_config_service import ProductConfigService

logger = logging.getLogger(__name__)


class ScriptCompilerService:
    """Assembles the full compiled script for one bot."""

    async def compile(self, tenant_id: str, bot_id: str, ai_customer_config_id: Optional[str]) -> str:
        """The script this bot actually runs on.

        Returns the admin's hand-edited override when one is saved; otherwise
        generates from persona + stages + config. Every consumer goes through
        here, so an edited script is what reaches AI_module too — an override
        that only changed the Admin Panel preview would be worse than useless.
        """
        override = await self.get_override(tenant_id, bot_id)
        if override:
            return override
        return await self.generate(tenant_id, bot_id, ai_customer_config_id)

    async def generate(
        self, tenant_id: str, bot_id: str, ai_customer_config_id: Optional[str]
    ) -> str:
        """Build the script from its sources, ignoring any override.

        Kept separate from `compile` so the Full Script page can show an admin
        what the generated version *would* say while their own edit is active —
        without that, reverting is a leap of faith.
        """
        persona: Optional[dict] = None
        persona_error: Optional[str] = None
        if ai_customer_config_id:
            try:
                persona = await AIModuleAdminService().get_bot(ai_customer_config_id)
            except AIModuleAdminError as e:
                persona_error = str(e)

        return await self._compile_sections(tenant_id, bot_id, persona, persona_error)

    async def compile_from_persona_payload(self, tenant_id: str, bot_id: str, persona: dict) -> str:
        """Build using a persona dict already in hand -- for injecting
        `full_script` into the outbound AI_module create/update payload,
        where the payload being saved already IS the complete persona form
        (avoids a chicken-and-egg round-trip fetch on first create, before
        AI_module has a CustomerConfig id for this bot yet).

        Respects an override for the same reason `compile` does: this is the
        path that actually ships the script to AI_module, so ignoring the
        admin's edit here would mean their saved changes never took effect.
        """
        override = await self.get_override(tenant_id, bot_id)
        if override:
            return override
        return await self._compile_sections(tenant_id, bot_id, persona, None)

    # ------------------------------------------------------------------
    # Override storage
    # ------------------------------------------------------------------

    async def get_override(self, tenant_id: str, bot_id: str) -> Optional[str]:
        """The saved hand-edited script for this bot, if any."""
        config = await ProductConfigService().get_config(
            tenant_id, bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        )
        if not config:
            return None
        # Treat whitespace-only as absent: an admin who selects-all-and-deletes
        # means "go back to generated", not "run on an empty script".
        override = (config.full_script_override or "").strip()
        return config.full_script_override if override else None

    async def get_override_meta(self, tenant_id: str, bot_id: str) -> Optional[Any]:
        """When the override was last saved, or None if there isn't one."""
        config = await ProductConfigService().get_config(
            tenant_id, bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        )
        return getattr(config, "full_script_override_at", None) if config else None

    async def save_override(self, tenant_id: str, bot_id: str, script: str) -> None:
        """Pin a hand-written script for this bot.

        An empty or whitespace-only script clears the override instead of
        saving a blank document — see `get_override`.
        """
        if not (script or "").strip():
            await self.clear_override(tenant_id, bot_id)
            return

        await self._write(
            tenant_id,
            bot_id,
            {
                "full_script_override": script,
                "full_script_override_at": datetime.now(timezone.utc),
            },
        )

    async def clear_override(self, tenant_id: str, bot_id: str) -> None:
        """Return this bot to the generated script."""
        await self._write(
            tenant_id, bot_id, {"full_script_override": None, "full_script_override_at": None}
        )

    async def push_to_ai_module(
        self, ai_customer_config_id: Optional[str], script: str
    ) -> dict[str, Any]:
        """Send the script to AI_module now, rather than at the next bot save.

        Without this, an edited script only reached AI_module the next time
        somebody happened to save the Persona page — so an admin could edit the
        script, see it saved, and have the bot carry on using the old one
        indefinitely.

        **Read-modify-write, deliberately.** AI_module's endpoint is a `PUT` over
        the whole CustomerConfig, so sending `{"full_script": ...}` alone would
        blank every other persona field. The current config is fetched and the
        script merged into it.

        Never raises. A failed push must not fail the save — the script is
        already persisted locally and the next Persona save will carry it — so
        the outcome is reported back for the UI to surface instead.
        """
        if not ai_customer_config_id:
            return {
                "synced": False,
                "stored": False,
                "sync_error": (
                    "This bot has no AI_module persona yet — save the Persona page "
                    "once and the script will be sent with it."
                ),
            }

        service = AIModuleAdminService()
        try:
            current = await service.get_bot(ai_customer_config_id)
        except AIModuleAdminError as e:
            return {
                "synced": False,
                "stored": False,
                "sync_error": f"Could not read the bot from AI_module: {e}",
            }

        payload = dict(current or {})
        payload["full_script"] = script
        # Strip server-managed fields that AI_module rejects or would overwrite
        # oddly on a round-trip. Left in place if absent — this is a best-effort
        # cleanup of a payload we did not author.
        for key in ("id", "created_at", "updated_at"):
            payload.pop(key, None)

        try:
            await service.update_bot(ai_customer_config_id, payload)
        except AIModuleAdminError as e:
            return {
                "synced": False,
                "stored": False,
                "sync_error": f"AI_module rejected the update: {e}",
            }

        # A 200 only means AI_module accepted the request — not that it kept the
        # field. Its CustomerConfig schema has no `full_script`, so Pydantic
        # drops it silently and the call still succeeds. Reporting that as
        # "delivered" would be a lie the admin acts on, so it is verified by
        # reading the config back.
        stored = await self._verify_stored(service, ai_customer_config_id, script)
        if not stored:
            logger.warning(
                "AI_module accepted the update for %s but did not persist full_script "
                "— its CustomerConfig schema is missing the field",
                ai_customer_config_id,
            )
            return {
                "synced": True,
                "stored": False,
                "sync_error": (
                    "AI_module accepted the update but discarded the script — its "
                    "CustomerConfig schema has no `full_script` field yet. The bot is "
                    "still running its own built-in script until that field is added "
                    "on the AI_module side."
                ),
            }

        logger.info("Pushed full_script to AI_module config %s", ai_customer_config_id)
        return {"synced": True, "stored": True, "sync_error": None}

    @staticmethod
    async def _verify_stored(
        service: AIModuleAdminService, ai_customer_config_id: str, script: str
    ) -> bool:
        """Read the config back and check the script actually survived.

        Costs one extra round-trip, on an admin action rather than a hot path —
        cheap next to telling someone their edit is live when it isn't.
        """
        try:
            after = await service.get_bot(ai_customer_config_id)
        except AIModuleAdminError:
            # Can't confirm either way. Treat as not-stored so the UI errs
            # toward warning rather than false reassurance.
            return False
        return (after or {}).get("full_script") == script

    async def _write(self, tenant_id: str, bot_id: str, updates: dict) -> None:
        config_service = ProductConfigService()
        product_id = bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        updated = await config_service.update_config(tenant_id, product_id, updates)
        if not updated:
            # No saved config row for this bot yet — the Full Script page can
            # legitimately be the first thing an admin touches.
            await config_service.create_config(
                tenant_id=tenant_id, product_id=product_id, **updates
            )

    async def _compile_sections(
        self,
        tenant_id: str,
        bot_id: str,
        persona: Optional[dict],
        persona_error: Optional[str],
    ) -> str:
        sections = [
            self._format_persona(persona, persona_error),
            await self._negotiation_section(tenant_id, bot_id),
            await self._pricing_instalment_escalation_section(tenant_id, bot_id),
        ]
        return "\n\n".join(s for s in sections if s)

    def _format_persona(self, persona: Optional[dict], persona_error: Optional[str]) -> str:
        if persona_error:
            return f"## Persona / Identity\n\n_Could not load persona from AI_module: {persona_error}_"
        if not persona:
            return (
                "## Persona / Identity\n\n"
                "_No persona configured yet for this bot -- fill in the Persona page first._"
            )

        def g(key: str, default: Any = "") -> Any:
            return persona.get(key, default)

        lines = [
            "## Persona / Identity",
            "",
            f"- **Persona Name:** {g('name')}",
            f"- **Agent Name:** {g('agent_name')}",
            f"- **Role:** {g('role')}",
            f"- **Business Name:** {g('business_name')}",
            f"- **Tone:** {g('tone')}",
            f"- **Response Style:** {g('response_style')}",
            "",
            "### Identity Script",
            g("ai_identity_script") or "_(not set)_",
            "",
            "### Out-of-Context Message",
            g("out_of_context_message") or "_(not set)_",
            "",
            "### Language",
            f"- Default language: {g('language_default', 'en')}",
            f"- Auto-detect language: {g('language_auto_detect', True)}",
            "",
            "### Memory / Session / Mimicry",
            f"- Memory window: {g('memory_window_n', 20)} messages",
            f"- Session timeout: {g('session_timeout_hours', 24)} hours",
            f"- Price validity: {g('price_validity_hours', 24)} hours",
            f"- Debounce window: {g('debounce_window_seconds', 2)} seconds",
            f"- Chunk size: {g('chunk_size', 1000)}",
            "",
            "### Mode Switching / Question Bank",
            f"- Support keywords: {', '.join(g('support_keywords') or []) or '_(none)_'}",
            f"- Question bank confidence threshold: {g('question_bank_confidence_threshold', 0.5)}",
            "",
            "### Escalation",
            f"- Escalation keywords: {', '.join(g('escalation_keywords') or []) or '_(none)_'}",
            "- Escalation handover message:",
            g("escalation_handover_message") or "_(not set)_",
            f"- Escalate on unpriceable quote: {g('escalate_on_unpriceable_quote', True)}",
            "",
            "### Voice / File Reading",
            f"- Voice enabled: {g('feature_voice_enabled', False)}",
            f"- File reading enabled: {g('feature_file_reading_enabled', False)}",
            "",
            "### Widget Basics",
            f"- Welcome message: {g('welcome_message') or '_(not set)_'}",
            f"- Offline message: {g('offline_message') or '_(not set)_'}",
            f"- Enabled: {g('enabled', True)}",
        ]
        return "\n".join(lines)

    async def _negotiation_section(self, tenant_id: str, bot_id: str) -> str:
        stages = await NegotiationStageConfigService().get_stages(tenant_id, bot_id)

        lines = ["## Negotiation Stages", ""]
        if not stages:
            lines.append("_No negotiation stages configured._")
            return "\n".join(lines)

        for i, stage in enumerate(stages):
            stage_num = i + 1
            # Describe what the stage DOES, in the tenant's own vocabulary,
            # rather than printing a `price_source` enum value whose ten options
            # named columns of one business's pricing table.
            behavior_bits = []
            if stage.get("use_client_budget"):
                behavior_bits.append("quotes the client's stated budget")
            elif stage.get("price_point"):
                behavior_bits.append(f"quotes price point \"{stage['price_point']}\"")
            else:
                behavior_bits.append("no price change")
            if stage.get("discount_percentage") is not None:
                behavior_bits.append(f"discount: {stage['discount_percentage']}%")
            if stage.get("allow_below_floor"):
                behavior_bits.append("may go below the floor price")
            if stage.get("can_offer_instalment"):
                behavior_bits.append("can offer instalment")
            if stage.get("skip_if_urgent"):
                behavior_bits.append("skipped for urgent orders")

            lines.append(f"**Stage {stage_num}: {stage.get('name', f'Stage {stage_num}')}**")
            lines.append(stage.get("template") or "_(no script text set)_")
            lines.append(f"_({', '.join(behavior_bits)})_")
            lines.append("")

        return "\n".join(lines).rstrip()

    async def _pricing_instalment_escalation_section(self, tenant_id: str, bot_id: str) -> str:
        config = await ProductConfigService().get_config(
            tenant_id, bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
        )

        def cf(attr: str, default: Any = None) -> Any:
            value = getattr(config, attr, None) if config else None
            return value if value is not None else default

        currency = cf("currency_code") or "_(not set)_"

        lines = [
            "## Pricing & Fees",
            "",
            f"- Currency: {currency}",
            f"- VAT rate: {cf('vat_rate', 0.05)}",
            f"- Transaction fee rate: {cf('transaction_fee_rate', 0.04)}",
            f"- Discount validity: {cf('negotiation_discount_validity_hours', 24)} hours",
            f"- Break-even enforcement: {cf('break_even_enforcement', True)}",
            f"- 50/50 payment plan enabled: {cf('fifty_fifty_enabled', True)}",
            (
                f"- **Urgent order rule:** any order whose deadline is fewer than "
                f"{cf('urgent_deadline_days', 3)} days away is urgent — full payment "
                f"upfront only (no instalment plan of any kind, no 50/50 split), and "
                f"any negotiation stage marked \"skipped for urgent orders\" is bypassed."
            ),
            "",
            "## Instalment Plans",
            "",
            await self._instalment_plans_lines(tenant_id, bot_id),
            (
                f"- Urgent-order deadline threshold: {cf('urgent_deadline_days', 3)} days "
                f"— see the Urgent order rule under Pricing & Fees; no instalment plan "
                f"applies once an order falls inside this window."
            ),
            "",
            "## Escalation",
            "",
            f"- Trigger keywords: {', '.join(cf('escalation_trigger_keywords', []) or []) or '_(none)_'}",
            f"- Sales contact: {cf('escalation_sales_contact') or '_(not set)_'}",
            f"- Support contact: {cf('escalation_support_contact') or '_(not set)_'}",
            f"- Auto-release timer: {cf('auto_release_minutes', 15)} minutes",
        ]

        custom = self._custom_settings_section(config)
        if custom:
            lines.extend(["", custom])

        return "\n".join(lines)

    async def _instalment_plans_lines(self, tenant_id: str, bot_id: str) -> str:
        """Render this bot's own admin-defined instalment plan templates.

        This is what the Instalment Plans page feeds into the compiled script —
        the same page-to-script flow every other config page has. Rendered as
        offers the bot can actually make, not as raw field names, so the model
        can quote a plan to a client directly.
        """
        from src.services.instalment_template_service import InstalmentTemplateService

        try:
            templates = await InstalmentTemplateService().list_templates(
                tenant_id, bot_id or None, active_only=True
            )
        except Exception:
            logger.warning("Could not load instalment plan templates", exc_info=True)
            templates = []

        if not templates:
            return (
                "_No instalment plans configured — the bot offers full payment only "
                "(plus the 50/50 split if enabled above)._"
            )

        lines = ["These are the ONLY payment plans that may be offered:", ""]
        for t in templates:
            bits: list[str] = []
            bits.append(
                f"applies to **{t.task_name}** only" if t.task_name else "available for any task"
            )

            if t.percentages:
                pct = " / ".join(f"{p:g}%" for p in t.percentages)
                bits.append(f"{len(t.percentages)} payments split {pct}")
            elif t.instalment_count:
                bits.append(f"{t.instalment_count} equal payments")
            elif t.max_instalments:
                bits.append(f"equal payments, up to {t.max_instalments} instalments")
            else:
                bits.append("equal payments, one per milestone")

            cadence = getattr(t.cadence, "value", str(t.cadence))
            if cadence == "monthly":
                bits.append("monthly")
            elif cadence == "weekly":
                bits.append("weekly")
            elif cadence == "spread_to_deadline":
                bits.append("spread between sale date and deadline")
            elif cadence == "on_supplied_dates":
                bits.append(
                    f"due against agreed delivery/milestone dates "
                    f"({t.due_buffer_days} day(s) before each)"
                )

            if t.first_due_on_sale:
                bits.append("first payment on the day of sale")
            if t.max_months_span:
                bits.append(f"never spread beyond {t.max_months_span} months")

            line = f"- **{t.name}**: " + "; ".join(bits) + "."
            if t.milestone_labels:
                line += f" Instalment labels: {', '.join(t.milestone_labels)}."
            if t.description:
                line += f" ({t.description})"
            lines.append(line)

        lines += [
            "",
            "- Always quote the full price first; offer a plan only when the client asks.",
            "- Never invent a plan shape that is not listed here.",
        ]
        return "\n".join(lines)

    def _custom_settings_section(self, config) -> str:
        """Render whatever bespoke settings THIS bot actually has, instead of a
        fixed list of field names.

        Previously this section enumerated one tenant's academic instalment
        fields (DBA month-wise/chapter-wise, MBA monthly, single assignment) and
        writer-meeting fees by name, so every bot's compiled script advertised
        them whether or not they meant anything for that business. Those fields
        now live in `custom_settings` (Phase A2), and a bot that has none simply
        gets no section at all."""
        settings = (getattr(config, "custom_settings", None) or {}) if config else {}
        if not settings:
            return ""

        lines = ["## Business Rules", ""]
        for key in sorted(settings):
            value = settings[key]
            if value is None:
                continue
            label = key.replace("_", " ").capitalize()
            lines.append(f"- {label}: {value}")

        # Every value was null -- nothing worth a heading.
        return "\n".join(lines) if len(lines) > 2 else ""
