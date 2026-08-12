"""Tenant-defined support scenarios: CRUD, intent matching, and execution.

The generic replacement for `QuestionBankService`'s forty-branch
`execute_scenario_action` chain and its hardcoded `INTENT_KEYWORDS` map.

Two things changed, and only two:

1. **Scenarios are data.** Code, name, category, keywords and response template
   live in `tenant_support_scenarios`, per tenant and bot, editable from the
   Admin Panel. Previously they were Python literals, so adding a scenario for a
   new business meant a code change and a deploy.

2. **Forty branches became seven primitives.** Each scenario names one
   `ScenarioAction` plus its parameters. The primitives are the same operations
   the bespoke handlers were built from — they were simply keyed to literal
   `QB_nn` codes rather than being selectable.

`QuestionBankService` is retained untouched. `execute` falls back to it when a
tenant has defined no scenarios of their own, so the existing tenant keeps
working exactly as before until they migrate (see
`scripts/seed_question_bank_scenarios.py`).
"""

import logging
from typing import Any, Optional

from src.models_mongo.question_bank_scenario import QuestionBankScenario, ScenarioAction
from src.schemas.crm_bridge import OrderAddCommentRequest, TeamNotificationRequest
from src.services.crm_bridge_service import CRMBridgeService
from src.services.question_bank_service import (
    ScenarioExecutionRequest,
    ScenarioExecutionResponse,
)

logger = logging.getLogger(__name__)


class QuestionBankScenarioService:
    """Executes tenant-defined scenarios via a small set of action primitives."""

    def __init__(self):
        self.crm = CRMBridgeService()

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    async def list_scenarios(
        self, tenant_id: str, bot_id: Optional[str], active_only: bool = True
    ) -> list[QuestionBankScenario]:
        query: dict[str, Any] = {"tenant_id": tenant_id, "bot_id": bot_id}
        if active_only:
            query["is_active"] = True
        return await QuestionBankScenario.find(query).to_list()

    async def get_scenario(
        self, tenant_id: str, bot_id: Optional[str], code: str
    ) -> Optional[QuestionBankScenario]:
        return await QuestionBankScenario.find_one(
            QuestionBankScenario.tenant_id == tenant_id,
            QuestionBankScenario.bot_id == bot_id,
            QuestionBankScenario.code == code,
        )

    async def create_scenario(
        self, tenant_id: str, bot_id: Optional[str], **fields: Any
    ) -> QuestionBankScenario:
        scenario = QuestionBankScenario(tenant_id=tenant_id, bot_id=bot_id, **fields)
        await scenario.insert()
        return scenario

    async def update_scenario(
        self, tenant_id: str, bot_id: Optional[str], code: str, updates: dict[str, Any]
    ) -> Optional[QuestionBankScenario]:
        scenario = await self.get_scenario(tenant_id, bot_id, code)
        if not scenario:
            return None

        editable = {
            "name",
            "category",
            "keywords",
            "action",
            "action_params",
            "response_template",
            "requires_crm_data",
            "is_active",
        }
        for key, value in updates.items():
            if key in editable and value is not None:
                setattr(scenario, key, value)

        await scenario.save()
        return scenario

    async def delete_scenario(self, tenant_id: str, bot_id: Optional[str], code: str) -> bool:
        scenario = await self.get_scenario(tenant_id, bot_id, code)
        if not scenario:
            return False
        await scenario.delete()
        return True

    # ------------------------------------------------------------------
    # Intent matching
    # ------------------------------------------------------------------

    async def match_intent(
        self, tenant_id: str, bot_id: Optional[str], raw_query: str
    ) -> Optional[str]:
        """Best-matching scenario code for a client message, or None.

        Same highest-keyword-count scoring as the hardcoded router it replaces —
        the difference is that the keywords are the tenant's own. Returning None
        means "unrecognised", which the caller turns into a holding message plus
        an escalation, exactly as before.
        """
        if not raw_query:
            return None

        best_code: Optional[str] = None
        best_score = 0
        for scenario in await self.list_scenarios(tenant_id, bot_id):
            score = scenario.matches(raw_query)
            if score > best_score:
                best_score = score
                best_code = scenario.code

        return best_code if best_score > 0 else None

    async def has_scenarios(self, tenant_id: str, bot_id: Optional[str]) -> bool:
        """Whether this tenant/bot has defined any scenarios of their own.

        Decides whether the generic path or the legacy `QuestionBankService`
        handles a request — the switch that lets both coexist during migration.
        """
        return await QuestionBankScenario.find(
            {"tenant_id": tenant_id, "bot_id": bot_id, "is_active": True}
        ).count() > 0

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def execute(
        self, request: ScenarioExecutionRequest, bot_id: Optional[str] = None
    ) -> ScenarioExecutionResponse:
        """Run the scenario named by `request.scenario_code`.

        Falls back to the legacy forty-branch service when this tenant has no
        scenario by that code, so a partially-migrated tenant keeps working.
        """
        scenario = await self.get_scenario(request.tenant_id, bot_id, request.scenario_code)
        if not scenario:
            from src.services.question_bank_service import QuestionBankService

            logger.info(
                "No tenant-defined scenario '%s' — falling back to the built-in handler",
                request.scenario_code,
            )
            return await QuestionBankService().execute_scenario_action(request)

        handlers = {
            ScenarioAction.CRM_READ: self._crm_read,
            ScenarioAction.CRM_WRITE: self._crm_write,
            ScenarioAction.ESCALATE: self._escalate,
            ScenarioAction.LOG_FEEDBACK: self._log_feedback,
            ScenarioAction.CREATE_ORDER: self._create_order,
            ScenarioAction.NOTIFY_TEAM: self._notify_team,
            ScenarioAction.REPLY_ONLY: self._reply_only,
        }
        handler = handlers.get(scenario.action, self._reply_only)
        return await handler(request, scenario)

    def _respond(
        self,
        scenario: QuestionBankScenario,
        *,
        success: bool,
        action_taken: str,
        message: str,
        data: Optional[dict[str, Any]] = None,
    ) -> ScenarioExecutionResponse:
        """Build a response carrying this scenario's own template."""
        return ScenarioExecutionResponse(
            success=success,
            action_taken=action_taken,
            data=data or {},
            message=message,
            response_template=scenario.response_template,
            requires_crm_data=scenario.requires_crm_data,
        )

    async def _crm_read(
        self, request: ScenarioExecutionRequest, scenario: QuestionBankScenario
    ) -> ScenarioExecutionResponse:
        read_type = scenario.action_params.get("read_type", "status")

        if not request.order_id:
            return self._respond(
                scenario,
                success=False,
                action_taken=f"read_{read_type}",
                message="Order ID missing.",
            )

        # Each read maps to one CRM call. Unknown read types are reported rather
        # than silently returning empty data, since a typo'd `read_type` in an
        # admin-authored scenario is a configuration error worth surfacing.
        readers = {
            "status": lambda: self.crm.get_order(request.order_id, request.tenant_id),
            "deadline": lambda: self.crm.get_order_deadline(request.order_id, request.tenant_id),
            "submission": lambda: self.crm.get_order_submission(request.order_id, request.tenant_id),
            "grades": lambda: self.crm.get_order_grades(request.order_id, request.tenant_id),
        }
        reader = readers.get(read_type)
        if not reader:
            return self._respond(
                scenario,
                success=False,
                action_taken=f"read_{read_type}",
                message=f"Unknown read_type '{read_type}' on scenario '{scenario.code}'.",
            )

        try:
            result = await reader()
        except Exception as e:
            logger.error(f"CRM read '{read_type}' failed: {e}", exc_info=True)
            return self._respond(
                scenario,
                success=False,
                action_taken=f"read_{read_type}",
                message="Failed to read from CRM.",
            )

        data: dict[str, Any] = {}
        if read_type == "status":
            data["status"] = getattr(result, "status", None) or "Unknown"
        elif read_type == "deadline":
            data["deadline"] = getattr(result, "original_deadline", None)
        elif read_type == "submission":
            data["is_submitted"] = getattr(result, "is_submitted", None)
        elif read_type == "grades":
            data["grade"] = getattr(result, "grade", None)

        return self._respond(
            scenario,
            success=True,
            action_taken=f"read_{read_type}",
            message="Read successful.",
            data=data,
        )

    async def _crm_write(
        self, request: ScenarioExecutionRequest, scenario: QuestionBankScenario
    ) -> ScenarioExecutionResponse:
        if not request.order_id:
            return self._respond(
                scenario, success=False, action_taken="crm_write", message="Order ID missing."
            )

        comment = scenario.action_params.get("comment") or scenario.name
        try:
            await self.crm.add_order_comment(
                OrderAddCommentRequest(
                    tenant_id=request.tenant_id,
                    order_id=request.order_id,
                    comment=comment,
                    comment_type=scenario.action_params.get("comment_type", "note"),
                    added_by="bot",
                )
            )
        except Exception as e:
            logger.error(f"CRM write failed: {e}", exc_info=True)
            return self._respond(
                scenario, success=False, action_taken="crm_write", message="Failed to write to CRM."
            )

        return self._respond(
            scenario, success=True, action_taken="crm_write", message="Comment recorded."
        )

    async def _escalate(
        self, request: ScenarioExecutionRequest, scenario: QuestionBankScenario
    ) -> ScenarioExecutionResponse:
        reason = scenario.action_params.get("reason") or scenario.name
        priority = scenario.action_params.get("priority", "normal")

        try:
            await self.crm.send_team_notification(
                TeamNotificationRequest(
                    tenant_id=request.tenant_id,
                    notification_type="escalation",
                    conversation_id=request.conversation_id,
                    client_id=request.client_id,
                    order_id=request.order_id,
                    title=reason,
                    message=f"Scenario '{scenario.code}' escalated: {reason}",
                    priority=priority,
                )
            )
        except Exception as e:
            logger.error(f"Escalation notification failed: {e}", exc_info=True)

        return self._respond(
            scenario,
            success=True,
            action_taken="escalate",
            message=f"Escalated: {reason}",
            data={"escalated": True, "reason": reason, "priority": priority},
        )

    async def _log_feedback(
        self, request: ScenarioExecutionRequest, scenario: QuestionBankScenario
    ) -> ScenarioExecutionResponse:
        feedback = request.parameters.get("feedback") or request.parameters.get("raw_query", "")
        if not request.order_id:
            return self._respond(
                scenario, success=False, action_taken="log_feedback", message="Order ID missing."
            )

        try:
            await self.crm.add_order_comment(
                OrderAddCommentRequest(
                    tenant_id=request.tenant_id,
                    order_id=request.order_id,
                    comment=f"Client feedback: {feedback}",
                    comment_type="feedback",
                    added_by="client",
                )
            )
        except Exception as e:
            logger.error(f"Feedback logging failed: {e}", exc_info=True)
            return self._respond(
                scenario,
                success=False,
                action_taken="log_feedback",
                message="Failed to record feedback.",
            )

        return self._respond(
            scenario,
            success=True,
            action_taken="log_feedback",
            message="Feedback recorded.",
            data={"feedback": feedback},
        )

    async def _create_order(
        self, request: ScenarioExecutionRequest, scenario: QuestionBankScenario
    ) -> ScenarioExecutionResponse:
        """Hand the conversation to sales to open a new order.

        Deliberately notifies rather than writing an order directly: what
        constitutes a valid new order differs per business, and inventing one
        from a chat message is the kind of side effect that should stay with a
        human.
        """
        try:
            await self.crm.send_team_notification(
                TeamNotificationRequest(
                    tenant_id=request.tenant_id,
                    notification_type="new_order_opportunity",
                    conversation_id=request.conversation_id,
                    client_id=request.client_id,
                    title=scenario.action_params.get("title") or scenario.name,
                    message=scenario.action_params.get("message")
                    or f"Client raised '{scenario.name}' — possible new order.",
                    priority=scenario.action_params.get("priority", "normal"),
                )
            )
        except Exception as e:
            logger.error(f"New-order notification failed: {e}", exc_info=True)

        return self._respond(
            scenario,
            success=True,
            action_taken="create_order",
            message="Sales notified of a new order opportunity.",
        )

    async def _notify_team(
        self, request: ScenarioExecutionRequest, scenario: QuestionBankScenario
    ) -> ScenarioExecutionResponse:
        try:
            await self.crm.send_team_notification(
                TeamNotificationRequest(
                    tenant_id=request.tenant_id,
                    notification_type=scenario.action_params.get("notification_type", "general"),
                    conversation_id=request.conversation_id,
                    client_id=request.client_id,
                    order_id=request.order_id,
                    title=scenario.action_params.get("title") or scenario.name,
                    message=scenario.action_params.get("message") or scenario.name,
                    priority=scenario.action_params.get("priority", "normal"),
                )
            )
        except Exception as e:
            logger.error(f"Team notification failed: {e}", exc_info=True)
            return self._respond(
                scenario,
                success=False,
                action_taken="notify_team",
                message="Failed to notify the team.",
            )

        return self._respond(
            scenario, success=True, action_taken="notify_team", message="Team notified."
        )

    async def _reply_only(
        self, request: ScenarioExecutionRequest, scenario: QuestionBankScenario
    ) -> ScenarioExecutionResponse:
        return self._respond(
            scenario,
            success=True,
            action_taken="reply_only",
            message=f"Answered from template: {scenario.name}",
        )
