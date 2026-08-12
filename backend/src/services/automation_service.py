"""
Automated Follow-Up Engine Service

Manages time-based automated follow-up sequences for client interactions.
Supports multiple trigger events and stops automatically when client responds.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from beanie.operators import Or

from src.models_mongo.automation_opt_out import AutomationOptOut
from src.models_mongo.automation_sequence import AutomationExecution, AutomationSequence, AutomationStep
from src.schemas.automation import (
    AutomationExecutionStatusResponse,
    AutomationSequenceCreate,
    AutomationStepSchema,
    AutomationTriggerRequest,
    AutomationTriggerResponse,
)

logger = logging.getLogger(__name__)


class AutomationService:
    """Service for managing automated follow-up sequences."""

    async def create_sequence(
        self,
        request: AutomationSequenceCreate
    ) -> AutomationSequence:
        """
        Create a new automation sequence with steps.

        Args:
            request: Sequence creation request

        Returns:
            Created AutomationSequence
        """
        # Create sequence
        sequence = AutomationSequence(
            tenant_id=request.tenant_id,
            bot_id=request.bot_id,
            name=request.name,
            trigger_event=request.trigger_event,
            client_type=request.client_type,
            description=request.description,
            priority=request.priority,
            is_active=True,
        )

        await sequence.insert()

        # Create steps (separate collection, keyed by sequence_id)
        for step_data in request.steps:
            step = AutomationStep(
                sequence_id=str(sequence.id),
                step_number=step_data.step_number,
                delay_hours=step_data.delay_hours,
                message_template=step_data.message_template,
                crm_action=step_data.crm_action,
                crm_action_data=step_data.crm_action_data,
                additional_action=step_data.additional_action,
                additional_action_data=step_data.additional_action_data,
                is_final_step=step_data.is_final_step,
                escalate_if_no_response=step_data.escalate_if_no_response,
                notes=step_data.notes
            )
            await step.insert()

        logger.info(
            f"Created automation sequence: id={sequence.id}, "
            f"name={request.name}, steps={len(request.steps)}"
        )

        return sequence
    
    async def trigger_sequence(
        self,
        request: AutomationTriggerRequest
    ) -> Tuple[AutomationExecution, AutomationTriggerResponse]:
        """
        Trigger an automation sequence.
        
        Args:
            request: Trigger request
            
        Returns:
            Tuple of (AutomationExecution, AutomationTriggerResponse)
        """
        # BRD §09 / H9 — never start a sequence for a client who opted out.
        if await self.is_client_opted_out(request.tenant_id, request.client_id, bot_id=request.bot_id):
            raise ValueError(
                f"Client {request.client_id} has opted out of automated follow-up messaging"
            )

        # Check if execution already running for this conversation.
        # G9: scope the clobber-check to the same order_id (or, for
        # conversation-level triggers with no order_id, to other
        # conversation-level executions) so multiple orders in one
        # conversation each keep their own independent sequence instead of
        # a new order's trigger silently killing another order's follow-up.
        existing = await self._get_active_execution(
            request.conversation_id, request.order_id, scope_to_order=True
        )
        if existing:
            logger.warning(
                f"Active automation already running for conversation: {request.conversation_id}"
                + (f", order: {request.order_id}" if request.order_id else "")
            )
            # Stop existing and start new one
            await self.stop_execution(existing.id, "new_sequence_triggered")
        
        # Find sequence to execute
        if request.sequence_id:
            sequence = await self._get_sequence_by_id(request.sequence_id)
        else:
            sequence = await self._find_sequence_for_trigger(
                request.tenant_id,
                request.trigger_event,
                request.is_recurring_client,
                bot_id=request.bot_id,
            )
        
        if not sequence:
            raise ValueError(
                f"No active automation sequence found for trigger: {request.trigger_event}"
            )
        
        if not sequence.is_active:
            raise ValueError(f"Automation sequence is not active: {sequence.id}")
        
        # Get first step
        first_step = await self._get_sequence_steps(sequence.id)
        if not first_step:
            raise ValueError(f"Automation sequence has no steps: {sequence.id}")
        
        # Calculate next step time
        next_step_at = datetime.utcnow() + timedelta(hours=first_step[0].delay_hours)
        
        # Create execution
        # trigger_event is required (TRD 6.5 + DB NOT NULL); fall back to sequence's own trigger_event
        trigger_event = request.trigger_event or sequence.trigger_event
        execution = AutomationExecution(
            tenant_id=request.tenant_id,
            bot_id=request.bot_id,
            sequence_id=sequence.id,
            conversation_id=request.conversation_id,
            client_id=request.client_id,
            order_id=request.order_id,
            trigger_event=trigger_event,
            status="active",
            current_step_number=0,
            next_run_at=next_step_at,
            context_data=request.context_data,
            completed_steps=[],
            failed_steps=[],
        )
        
        await execution.insert()

        logger.info(
            f"Triggered automation: execution_id={execution.id}, "
            f"sequence={sequence.name}, conversation={request.conversation_id}"
        )
        
        response = AutomationTriggerResponse(
            success=True,
            message=f"Automation sequence '{sequence.name}' triggered successfully",
            execution_id=str(execution.id),
            sequence_id=str(sequence.id),
            sequence_name=sequence.name,
            total_steps=len(first_step),
            first_step_at=next_step_at,
            next_step_at=next_step_at
        )
        
        return execution, response
    
    async def execute_pending_steps(self) -> List[Dict]:
        """
        Execute all pending automation steps that are due.
        
        This method is called by Celery scheduler.
        
        Returns:
            List of execution results
        """
        # Find all executions with due steps
        executions = await AutomationExecution.find(
            AutomationExecution.status == "active",
            AutomationExecution.next_run_at <= datetime.utcnow()
        ).to_list()

        results = []
        for execution in executions:
            try:
                result = await self._execute_next_step(execution)
                results.append(result)
            except Exception as e:
                logger.error(
                    f"Error executing automation step: execution_id={execution.id}, error={e}",
                    exc_info=True
                )
                execution.error_message = str(e)
                execution.status = "stopped"
                execution.stop_reason = "error"
                await execution.save()

        return results

    async def stop_execution(
        self,
        execution_id: str,
        reason: str
    ) -> AutomationExecution:
        """
        Stop an automation execution.

        Args:
            execution_id: Execution ID
            reason: Stop reason (client_responded, manually_stopped, error)

        Returns:
            Updated AutomationExecution
        """
        execution = await AutomationExecution.get(str(execution_id))

        if not execution:
            raise ValueError(f"Automation execution not found: {execution_id}")

        execution.stop_execution(reason)

        await execution.save()

        logger.info(
            f"Stopped automation: execution_id={execution_id}, reason={reason}"
        )
        
        return execution
    
    async def is_client_opted_out(self, tenant_id: str, client_id: str, bot_id: Optional[str] = None) -> bool:
        """BRD §09 / H9 — has this client opted out of automated messaging?
        Scoped per bot (matching AutomationOptOut's unique index) -- omitted,
        bot_id matches only opt-outs recorded before the multi-bot migration."""
        if not client_id:
            return False
        record = await AutomationOptOut.find_one(
            AutomationOptOut.tenant_id == tenant_id,
            AutomationOptOut.bot_id == bot_id,
            AutomationOptOut.client_id == client_id,
        )
        return record is not None

    async def opt_out_client(
        self,
        tenant_id: str,
        client_id: str,
        bot_id: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> AutomationOptOut:
        """Record a client opt-out and immediately stop any active sequence
        they're currently in. Idempotent — opting out an already-opted-out
        client just returns the existing record."""
        existing = await AutomationOptOut.find_one(
            AutomationOptOut.tenant_id == tenant_id,
            AutomationOptOut.bot_id == bot_id,
            AutomationOptOut.client_id == client_id,
        )
        if existing:
            return existing

        record = AutomationOptOut(tenant_id=tenant_id, bot_id=bot_id, client_id=client_id, reason=reason)
        await record.insert()

        active_executions = await AutomationExecution.find(
            AutomationExecution.tenant_id == tenant_id,
            AutomationExecution.client_id == client_id,
            AutomationExecution.status == "active",
        ).to_list()
        for execution in active_executions:
            await self.stop_execution(str(execution.id), "client_opted_out")

        logger.info(f"Client opted out of automation: tenant={tenant_id}, client={client_id}")
        return record

    async def stop_execution_by_conversation(
        self,
        conversation_id: str,
        reason: str = "client_responded"
    ) -> List[AutomationExecution]:
        """Stop automation when client responds.

        G9: a conversation can carry several concurrent order-scoped
        executions at once; a client reply must stop *all* of them (H4 —
        "the automation stops immediately"), not just the most recent one.
        """
        executions = await AutomationExecution.find(
            AutomationExecution.conversation_id == conversation_id,
            AutomationExecution.status == "active",
        ).to_list()

        return [
            await self.stop_execution(str(execution.id), reason)
            for execution in executions
        ]
    
    async def get_execution_status(
        self,
        execution_id: Optional[str] = None,
        conversation_id: Optional[str] = None
    ) -> Optional[AutomationExecution]:
        """Get automation execution status."""
        if execution_id:
            return await AutomationExecution.get(str(execution_id))

        elif conversation_id:
            return await self._get_active_execution(conversation_id)
        
        raise ValueError("Either execution_id or conversation_id must be provided")
    
    async def _execute_next_step(
        self,
        execution: AutomationExecution
    ) -> Dict:
        """Execute the next step in an automation sequence."""
        # Get sequence and steps
        sequence = await self._get_sequence_by_id(str(execution.sequence_id))
        if not sequence:
            raise ValueError(f"Sequence not found: {execution.sequence_id}")
        
        steps = await self._get_sequence_steps(str(execution.sequence_id))
        if not steps:
            raise ValueError(f"No steps found for sequence: {execution.sequence_id}")
        
        # Determine which step to execute
        next_step_number = (execution.current_step_number or 0) + 1
        
        if next_step_number > len(steps):
            # All steps completed
            execution.complete_execution()
            await execution.save()
            logger.info(f"Automation completed: execution_id={execution.id}")
            return {
                "execution_id": str(execution.id),
                "status": "completed",
                "message": "All steps completed"
            }
        
        step = steps[next_step_number - 1]
        
        # Execute step actions
        message_sent = await self._send_message(execution, step)
        crm_updated = await self._execute_crm_action(execution, step)
        
        # Execute additional action
        if step.additional_action:
            await self._execute_additional_action(execution, step)
        
        # Mark step as completed
        execution.complete_step(next_step_number, message_sent, crm_updated)
        
        # Check if this is the final step
        if step.is_final_step or next_step_number == len(steps):
            # Check if escalation needed
            if step.escalate_if_no_response:
                await self._escalate_to_senior(execution, step)

            execution.complete_execution()
            await execution.save()

            return {
                "execution_id": str(execution.id),
                "step": next_step_number,
                "status": "completed",
                "message": "Final step executed"
            }
        
        # Schedule next step
        next_step_obj = steps[next_step_number]
        next_step_time = datetime.utcnow() + timedelta(hours=next_step_obj.delay_hours)
        
        execution.advance_step(next_step_number, next_step_obj.delay_hours)

        await execution.save()

        logger.info(
            f"Executed automation step: execution_id={execution.id}, "
            f"step={next_step_number}/{len(steps)}, next_at={next_step_time}"
        )
        
        return {
            "execution_id": str(execution.id),
            "step": next_step_number,
            "status": "active",
            "next_step_at": next_step_time.isoformat()
        }
    
    async def _send_message(
        self,
        execution: AutomationExecution,
        step: AutomationStep
    ) -> bool:
        """
        Send follow-up message to client.
        
        Replaces template placeholders with actual values and uses
        intelligent channel selection (WhatsApp vs app).
        """
        try:
            from src.services.channel_selection_service import ChannelSelectionService
            from src.services.performance.rate_limiter import get_rate_limiter
            from src.services.product_config_service import ProductConfigService

            # BRD §09 / H9 — an opt-out recorded mid-sequence must stop
            # delivery even though trigger_sequence already checked once.
            if await self.is_client_opted_out(execution.tenant_id, execution.client_id, bot_id=execution.bot_id):
                logger.info(
                    f"Skipping automation message — client opted out "
                    f"(execution={execution.id}, client={execution.client_id})"
                )
                await self.stop_execution(str(execution.id), "client_opted_out")
                return False

            config = await ProductConfigService().get_config(
                execution.tenant_id, execution.bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
            )

            # BRD §09 / H9 — token-bucket rate limit on all outbound
            # automation, per tenant, to stay clear of WhatsApp spam-ban
            # thresholds. Fails open (allows the send) if Redis is down --
            # a missed rate-limit check is safer than silently losing every
            # follow-up in the system.
            rate_limit = (config.automation_rate_limit_per_hour if config else None) or 20
            allowed = await get_rate_limiter().is_allowed(
                key=f"automation:{execution.tenant_id}",
                max_requests=rate_limit,
                window=3600,
            )
            if not allowed:
                logger.warning(
                    f"Automation rate limit hit for tenant {execution.tenant_id} "
                    f"({rate_limit}/hour) — deferring message for execution {execution.id}"
                )
                return False

            # Replace template variables
            message = self._replace_template_variables(
                step.message_template,
                execution.context_data or {}
            )

            # BRD §09 / H9 — every automation message carries a clear opt-out.
            opt_out_footer = (
                (config.automation_opt_out_footer if config else None)
                or "Reply STOP to opt out of these updates."
            )
            if opt_out_footer and opt_out_footer not in message:
                message = f"{message}\n\n{opt_out_footer}"

            # Determine context from trigger event
            context = execution.trigger_event or 'general'

            # Get client contact info from context
            client_phone = execution.context_data.get('client_phone') if execution.context_data else None
            client_email = execution.context_data.get('client_email') if execution.context_data else None

            # Select channel intelligently
            channel_service = ChannelSelectionService()
            selected_channel = await channel_service.select_channel(
                tenant_id=execution.tenant_id,
                client_id=execution.client_id,
                context=context,
                client_phone=client_phone,
                client_email=client_email
            )

            # BRD §09 / H9 — WhatsApp's 24h customer-service window: outside
            # it, only pre-approved template messages may be sent free-form.
            # This engine doesn't manage Meta template approval, so instead
            # of risking a policy violation, fall back to the app channel
            # when the window has lapsed.
            if selected_channel == "whatsapp":
                window_hours = (config.automation_whatsapp_window_hours if config else None) or 24
                last_activity_at = await self._get_conversation_last_activity(execution.conversation_id)
                if last_activity_at and (datetime.utcnow() - last_activity_at) > timedelta(hours=window_hours):
                    fallback = await channel_service.select_fallback_channel(
                        primary_channel="whatsapp",
                        tenant_id=execution.tenant_id,
                        client_id=execution.client_id,
                    )
                    logger.warning(
                        f"WhatsApp 24h window lapsed (last activity {last_activity_at}) — "
                        f"falling back to '{fallback}' for execution {execution.id}"
                    )
                    selected_channel = fallback

            logger.info(
                f"Selected channel: {selected_channel} for automation "
                f"(conversation={execution.conversation_id}, context={context})"
            )

            # Push the rendered follow-up through Bot Engine (ARCHITECTURE.md
            # §3.2's POST /bot/message/send) -- see AIModuleBridgeService.
            # send_message's own docstring for why the fully-rendered text is
            # passed as template_name rather than variables.
            from src.services.ai_module_bridge_service import AIModuleBridgeService

            sent = await AIModuleBridgeService().send_message(
                conversation_id=execution.conversation_id,
                phone_number=client_phone,
                template_name=message,
                variables={
                    "trigger_event": execution.trigger_event,
                    "step_number": step.step_number,
                },
            )

            logger.info(
                f"Sent automation message via Bot Engine (delivered={sent}): "
                f"conversation={execution.conversation_id}, "
                f"message_preview={message[:100]}..."
            )

            # Store selected channel in execution metadata for tracking
            if execution.context_data is None:
                execution.context_data = {}
            execution.context_data['selected_channel'] = selected_channel
            execution.context_data['message_sent_at'] = datetime.utcnow().isoformat()
            execution.context_data['bot_engine_delivered'] = sent

            return sent
            
        except Exception as e:
            logger.error(f"Error sending automation message: {e}", exc_info=True)
            return False
    
    async def _execute_crm_action(
        self,
        execution: AutomationExecution,
        step: AutomationStep
    ) -> bool:
        """Execute CRM action at this automation step (TRD §4.5.3 / §4.7.3).

        Supported ``step.crm_action`` values:
          - ``update_lead_status``  : PATCH lead status (data.new_status)
          - ``add_comment``         : add order or lead comment (data.comment, data.target)
          - ``mark_priority``       : mark order as priority (data.reason)
          - ``escalate``            : escalate to team (delegates to _escalate_to_senior)
        """
        if not step.crm_action:
            return True

        action = (step.crm_action or "").lower()
        action_data = step.crm_action_data or {}
        conversation_id = execution.conversation_id
        client_id = execution.client_id
        tenant_id = str(execution.tenant_id)
        order_id = execution.order_id or action_data.get("order_id")

        try:
            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import (
                LeadUpdateStatusRequest,
                LeadAddCommentRequest,
                OrderAddCommentRequest,
                MarkPriorityRequest,
                TeamNotificationRequest,
            )
            crm = CRMBridgeService()

            if action == "update_lead_status":
                new_status = action_data.get("new_status") or action_data.get("lead_status")
                if not new_status:
                    logger.warning(f"CRM update_lead_status missing new_status (execution {execution.id})")
                    return False
                await crm.update_lead_status(LeadUpdateStatusRequest(
                    tenant_id=tenant_id,
                    client_id=client_id,
                    conversation_id=conversation_id,
                    new_status=new_status,
                    comment=action_data.get("comment"),
                ))
                return True

            if action == "add_comment":
                comment = action_data.get("comment", f"Automation step {step.step_number}")
                target = action_data.get("target", "lead")  # 'lead' or 'order'
                if target == "order" and order_id:
                    await crm.add_order_comment(OrderAddCommentRequest(
                        tenant_id=tenant_id,
                        order_id=order_id,
                        comment=comment,
                        author="engine-room-automation",
                    ))
                else:
                    await crm.add_lead_comment(LeadAddCommentRequest(
                        tenant_id=tenant_id,
                        client_id=client_id,
                        conversation_id=conversation_id,
                        comment=comment,
                        author="engine-room-automation",
                    ))
                return True

            if action == "mark_priority" and order_id:
                await crm.mark_priority(MarkPriorityRequest(
                    tenant_id=tenant_id,
                    order_id=order_id,
                    reason=action_data.get("reason", "Automation escalation"),
                    priority_level=action_data.get("priority_level", "high"),
                ))
                return True

            if action == "escalate":
                await self._escalate_to_senior(execution, step)
                return True

            logger.info(
                f"Unhandled CRM action '{action}' — no-op (execution {execution.id})"
            )
            return True

        except Exception as e:
            logger.error(
                f"CRM action failed: action={action}, execution={execution.id}, err={e}",
                exc_info=True,
            )
            return False
    
    async def _execute_additional_action(
        self,
        execution: AutomationExecution,
        step: AutomationStep
    ) -> bool:
        """Execute additional action (notify team, escalate, etc.)."""
        if not step.additional_action:
            return True

        try:
            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import TeamNotificationRequest, MarkPriorityRequest

            action = (step.additional_action or "").lower()
            data = step.additional_action_data or {}
            tenant_id = str(execution.tenant_id)
            conversation_id = execution.conversation_id

            if action == "notify_team":
                crm = CRMBridgeService()
                await crm.send_team_notification(TeamNotificationRequest(
                    tenant_id=tenant_id,
                    notification_type=data.get("notification_type", "automation"),
                    conversation_id=conversation_id,
                    client_id=execution.client_id,
                    title=data.get("title", f"Automation step {step.step_number}"),
                    message=data.get(
                        "message",
                        f"Automation sequence step {step.step_number} triggered for "
                        f"conversation {conversation_id}.",
                    ),
                    priority=data.get("priority", "normal"),
                ))
                return True

            if action == "escalate_senior":
                await self._escalate_to_senior(execution, step)
                return True

            if action == "mark_urgent" and execution.order_id:
                crm = CRMBridgeService()
                await crm.mark_priority(MarkPriorityRequest(
                    tenant_id=tenant_id,
                    order_id=execution.order_id,
                    reason=data.get("reason", "Marked urgent by automation"),
                    priority_level="urgent",
                ))
                return True

            logger.info(
                f"Unhandled additional_action '{action}' — no-op (execution {execution.id})"
            )
            return True

        except Exception as e:
            logger.error(f"Additional action failed: {e}", exc_info=True)
            return False
    
    async def _escalate_to_senior(
        self,
        execution: AutomationExecution,
        step: AutomationStep
    ) -> None:
        """Escalate to senior team member (TRD §4.5.3 — final-step escalation)."""
        try:
            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import TeamNotificationRequest, LeadUpdateStatusRequest

            crm = CRMBridgeService()
            tenant_id = str(execution.tenant_id)

            # 1. Update lead status to Escalated in CRM.
            try:
                await crm.update_lead_status(LeadUpdateStatusRequest(
                    tenant_id=tenant_id,
                    client_id=execution.client_id,
                    conversation_id=execution.conversation_id,
                    new_status="Escalated — Senior Team",
                    comment=(
                        f"Automation sequence reached final step {step.step_number} "
                        f"without client response."
                    ),
                ))
            except Exception as inner:
                logger.warning(f"Lead-status update during escalation failed: {inner}")

            # 2. Send urgent team notification.
            await crm.send_team_notification(TeamNotificationRequest(
                tenant_id=tenant_id,
                notification_type="automation_escalation",
                conversation_id=execution.conversation_id,
                client_id=execution.client_id,
                title="Automation Escalation — Senior Team Required",
                message=(
                    f"Client has not responded through all automation steps. "
                    f"Conversation: {execution.conversation_id}. "
                    f"Trigger: {execution.trigger_event}."
                ),
                priority="urgent",
            ))

            # 3. Record on the execution row.
            execution.escalate(escalated_to="senior_team")
            logger.info(
                f"Escalated to senior team: execution={execution.id}, "
                f"conversation={execution.conversation_id}, step={step.step_number}"
            )

        except Exception as e:
            logger.error(f"Escalation failed: {e}", exc_info=True)
    
    def _replace_template_variables(
        self,
        template: str,
        context: Dict
    ) -> str:
        """Replace template variables with actual values."""
        message = template
        
        # Replace placeholders like {client_name}, {amount}, etc.
        for key, value in context.items():
            placeholder = f"{{{key}}}"
            if placeholder in message:
                message = message.replace(placeholder, str(value))
        
        return message
    
    async def _get_conversation_last_activity(self, conversation_id: str) -> Optional[datetime]:
        """Last activity timestamp for a conversation, used for the WhatsApp
        24h customer-service window check. Returns None (window check
        skipped) if the conversation can't be found rather than blocking
        delivery on a lookup failure."""
        try:
            from src.models_mongo.conversation import Conversation

            conversation = await Conversation.get(conversation_id)
            if not conversation:
                return None
            return conversation.last_activity_at or conversation.created_at
        except Exception as e:
            logger.warning(f"Could not look up conversation last activity for {conversation_id}: {e}")
            return None

    async def _get_active_execution(
        self,
        conversation_id: str,
        order_id: Optional[str] = None,
        scope_to_order: bool = False,
    ) -> Optional[AutomationExecution]:
        """Get an active automation execution for a conversation.

        By default (``scope_to_order=False``) returns the most recently
        created active execution regardless of order -- a convenience
        lookup for generic status checks. When ``scope_to_order=True`` (G9),
        the search is scoped to executions carrying the same `order_id` (or,
        when `order_id` is None, to other conversation-level executions that
        also have no order_id) so multiple orders in one conversation don't
        clobber each other's follow-up sequences.
        """
        filters = [
            AutomationExecution.conversation_id == conversation_id,
            AutomationExecution.status == "active",
        ]
        if scope_to_order:
            if order_id:
                filters.append(AutomationExecution.order_id == order_id)
            else:
                filters.append(AutomationExecution.order_id == None)  # noqa: E711
        return await (
            AutomationExecution.find(*filters)
            .sort(-AutomationExecution.created_at)
            .first_or_none()
        )

    async def _get_sequence_by_id(self, sequence_id: str) -> Optional[AutomationSequence]:
        """Get automation sequence by ID."""
        return await AutomationSequence.get(str(sequence_id))

    async def _find_sequence_for_trigger(
        self,
        tenant_id: str,
        trigger_event: str,
        is_recurring_client: bool,
        bot_id: Optional[str] = None,
    ) -> Optional[AutomationSequence]:
        """Find best matching sequence for trigger event. bot_id is optional
        -- omitted, it matches every bot under the tenant (pre-multi-bot behavior)."""
        # Determine client type filter
        if is_recurring_client:
            client_type_filter = Or(
                AutomationSequence.client_type == "recurring",
                AutomationSequence.client_type == "all"
            )
        else:
            client_type_filter = Or(
                AutomationSequence.client_type == "new",
                AutomationSequence.client_type == "all"
            )

        filters = [
            AutomationSequence.tenant_id == tenant_id,
            AutomationSequence.trigger_event == trigger_event,
            AutomationSequence.is_active == True,  # noqa: E712
            client_type_filter
        ]
        if bot_id:
            filters.append(AutomationSequence.bot_id == bot_id)

        return await (
            AutomationSequence.find(*filters)
            .sort(+AutomationSequence.priority)
            .first_or_none()
        )

    async def _get_sequence_steps(self, sequence_id: str) -> List[AutomationStep]:
        """Get all steps for a sequence in order."""
        return await (
            AutomationStep.find(AutomationStep.sequence_id == sequence_id)
            .sort(+AutomationStep.step_number)
            .to_list()
        )

    async def get_step_counts(self, sequence_ids: List[str]) -> Dict[str, int]:
        """Batch-count steps per sequence (no relationship eager-load in Mongo)."""
        if not sequence_ids:
            return {}
        pipeline = [
            {"$match": {"sequence_id": {"$in": sequence_ids}}},
            {"$group": {"_id": "$sequence_id", "count": {"$sum": 1}}},
        ]
        rows = await AutomationStep.get_motor_collection().aggregate(pipeline).to_list(length=len(sequence_ids))
        return {row["_id"]: row["count"] for row in rows}

    async def list_sequences(
        self,
        tenant_id: str,
        bot_id: Optional[str] = None,
        trigger_event: Optional[str] = None,
        is_active: Optional[bool] = None
    ) -> List[AutomationSequence]:
        """List automation sequences with filters."""

        filters = [AutomationSequence.tenant_id == tenant_id]
        if bot_id:
            filters.append(AutomationSequence.bot_id == bot_id)

        if trigger_event:
            filters.append(AutomationSequence.trigger_event == trigger_event)

        if is_active is not None:
            filters.append(AutomationSequence.is_active == is_active)

        return await AutomationSequence.find(*filters).sort(+AutomationSequence.priority).to_list()

    async def list_executions(
        self,
        tenant_id: str,
        bot_id: Optional[str] = None,
        status: Optional[str] = None,
        active_only: bool = False
    ) -> List[AutomationExecution]:
        """List automation executions with filters."""
        filters = [AutomationExecution.tenant_id == tenant_id]
        if bot_id:
            filters.append(AutomationExecution.bot_id == bot_id)

        if active_only:
            filters.append(AutomationExecution.status == "active")
        elif status:
            filters.append(AutomationExecution.status == status)

        return await AutomationExecution.find(*filters).sort(-AutomationExecution.created_at).to_list()
