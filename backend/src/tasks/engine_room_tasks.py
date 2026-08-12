"""
Engine Room Celery Background Tasks

Handles automated follow-up sequences and instalment reminders.
Part of the Engine Room module.
"""

import logging
from datetime import datetime, timedelta, UTC

from celery import shared_task

from src.models_mongo.automation_sequence import AutomationExecution, AutomationSequence, AutomationStep
from src.models_mongo.instalment_plan import InstalmentPlan, InstalmentSchedule
from src.services.automation_service import AutomationService

logger = logging.getLogger(__name__)


@shared_task(name="engine_room.execute_automation_steps", bind=True, max_retries=3)
def execute_automation_steps(self):
    """
    Execute pending automation steps that are due.
    
    Runs every 5 minutes via Celery Beat.
    Finds all active automation executions with next_run_at <= now,
    executes the current step, and schedules the next step.
    
    Returns:
        dict: Execution summary with steps_executed and errors
    """
    import asyncio

    async def _execute():
        try:
            # Use naive UTC — DB columns are `timestamp without time zone`.
            now = datetime.utcnow()

            # Find all active executions that are due
            executions = await (
                AutomationExecution.find(
                    AutomationExecution.status == "active",
                    AutomationExecution.next_run_at <= now,
                )
                .limit(100)  # Process batch of 100
                .to_list()
            )

            if not executions:
                logger.debug("No automation steps due for execution")
                return {"steps_executed": 0, "errors": 0}

            steps_executed = 0
            errors = 0

            for execution in executions:
                try:
                    # Get the sequence with steps
                    sequence = await AutomationSequence.get(execution.sequence_id)

                    if not sequence:
                        logger.error(f"Sequence not found for execution: {execution.id}")
                        execution.status = "failed"
                        execution.error_message = "Sequence not found"
                        errors += 1
                        await execution.save()
                        continue

                    # Get steps ordered by step_number
                    steps = await (
                        AutomationStep.find(AutomationStep.sequence_id == sequence.id)
                        .sort(AutomationStep.step_number)
                        .to_list()
                    )

                    if not steps:
                        logger.error(f"No steps found for sequence: {sequence.id}")
                        execution.status = "completed"
                        execution.completed_at = now
                        await execution.save()
                        continue

                    # Find current step
                    current_step = None
                    for step in steps:
                        if step.step_number == execution.current_step_number:
                            current_step = step
                            break

                    if not current_step:
                        logger.error(
                            f"Current step {execution.current_step_number} not found for execution: {execution.id}"
                        )
                        execution.status = "completed"
                        execution.completed_at = now
                        await execution.save()
                        continue

                    # Execute the step
                    success = await _execute_automation_step(execution, current_step)

                    if success:
                        steps_executed += 1

                        # Mark step as completed
                        if execution.completed_steps is None:
                            execution.completed_steps = []
                        execution.completed_steps.append(execution.current_step_number)

                        # Find next step
                        next_step = None
                        for step in steps:
                            if step.step_number > execution.current_step_number:
                                next_step = step
                                break

                        if next_step:
                            # Schedule next step (delay_hours per TRD 4.5.2 / model)
                            execution.current_step_number = next_step.step_number
                            execution.next_run_at = now + timedelta(hours=next_step.delay_hours)
                            logger.info(
                                f"Scheduled next step {next_step.step_number} for execution {execution.id} "
                                f"at {execution.next_run_at}"
                            )
                        else:
                            # All steps completed
                            execution.status = "completed"
                            execution.completed_at = now
                            logger.info(f"Automation execution completed: {execution.id}")
                    else:
                        # Step execution failed
                        errors += 1
                        if execution.failed_steps is None:
                            execution.failed_steps = []
                        execution.failed_steps.append(execution.current_step_number)

                        # Stop automation on failure
                        execution.status = "failed"
                        execution.error_message = f"Step {execution.current_step_number} failed"
                        logger.error(f"Automation step {execution.current_step_number} failed for execution: {execution.id}")

                    await execution.save()

                except Exception as e:
                    logger.error(f"Error executing automation {execution.id}: {e}", exc_info=True)
                    execution.status = "failed"
                    execution.error_message = str(e)[:500]
                    errors += 1
                    await execution.save()

            logger.info(f"Executed {steps_executed} automation steps with {errors} errors")
            return {"steps_executed": steps_executed, "errors": errors}

        except Exception as e:
            logger.error(f"Error in execute_automation_steps: {e}", exc_info=True)
            raise

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_execute())


async def _execute_automation_step(
    execution: AutomationExecution,
    step: AutomationStep,
) -> bool:
    """
    Execute a single automation step.

    Args:
        execution: Automation execution record
        step: Step to execute

    Returns:
        bool: True if successful, False otherwise
    """
    try:
        # TODO: Implement actual message sending via bot engine
        # For now, just log the action
        
        if step.action_type == "send_message":
            # Send message to client via bot
            logger.info(
                f"Sending message for automation {execution.id}: "
                f"conversation={execution.conversation_id}, "
                f"template={step.message_template[:50]}..."
            )
            
            # Call AgentOutputService to dispatch message on the client's last active channel
            from src.services.agent_output_service import AgentOutputService
            from src.schemas.agent_output import AgentOutputCreate
            
            # Determine channel based on conversation history or CRM client preference
            # Default to whatsapp for proactive outreach if unknown
            channel = "whatsapp" 
            if execution.conversation_id:
                # E.g. get from conversation metadata
                pass 
                
            output_service = AgentOutputService()
            await output_service.queue_output(AgentOutputCreate(
                tenant_id=execution.tenant_id,
                conversation_id=execution.conversation_id,
                agent_id="engine_room",
                channel=channel,
                content=step.message_template,
                message_type="automation_proactive",
                metadata={"automation_execution_id": str(execution.id)}
            ))
            
            return True
        
        elif step.action_type == "escalate":
            # Escalate to human agent
            logger.info(f"Escalating conversation {execution.conversation_id} to human")
            
            execution.status = "escalated"
            execution.escalated_at = datetime.utcnow()
            execution.escalated_to = "human_agent"  # TODO: Get from configuration
            
            # TODO: Create escalation ticket
            # from src.services.escalation_service import EscalationService
            # escalation_service = EscalationService(db)
            # await escalation_service.create_escalation(
            #     conversation_id=execution.conversation_id,
            #     reason="automation_escalation",
            #     metadata={"automation_execution_id": str(execution.id)}
            # )
            
            return True
        
        elif step.action_type == "tag_client":
            # Tag client in CRM
            logger.info(f"Tagging client for conversation {execution.conversation_id}")
            
            # TODO: Call CRM bridge service
            # from src.services.crm_bridge_service import CRMBridgeService
            # crm_service = CRMBridgeService()
            # await crm_service.tag_client(
            #     client_id=execution.client_id,
            #     tags=["automation_engaged"]
            # )
            
            return True
        
        else:
            logger.warning(f"Unknown action type: {step.action_type}")
            return False
        
    except Exception as e:
        logger.error(f"Error executing automation step: {e}", exc_info=True)
        return False


@shared_task(name="engine_room.check_overdue_instalments", bind=True, max_retries=3)
def check_overdue_instalments(self):
    """Send instalment reminders (TRD §4.4.7 + §4.5.1 missed_instalment).

    Rules:
      * Pre-due reminder — 3 days BEFORE due date (one-time, tracked via
        ``schedule.pre_due_reminder_sent``).
      * Overdue reminders — up to 3 (``follow_up_count < 3``).
      * After 3 overdue reminders with no payment → place the order on Hold
        via the CRM bridge and mark the plan status = 'hold'. Work does NOT
        stop until the sales team confirms (TRD §4.4.7 step 4).

    Runs daily via Celery Beat.
    """
    import asyncio

    from beanie.operators import In

    async def _check():
        try:
            now = datetime.utcnow().date()
            pre_due_target = now + timedelta(days=3)

            # Beanie has no cross-collection join — resolve active plan IDs first,
            # then filter instalment schedules by plan_id membership.
            active_plan_ids = [
                p.id for p in await InstalmentPlan.find(InstalmentPlan.status == "active").to_list()
            ]

            if not active_plan_ids:
                pre_due, overdue_instalments, hold_candidates = [], [], []
            else:
                # ---- 1) Pre-due reminders (3 days before due date) --------------
                pre_due = await (
                    InstalmentSchedule.find(
                        In(InstalmentSchedule.plan_id, active_plan_ids),
                        InstalmentSchedule.status == "pending",
                        InstalmentSchedule.due_date == pre_due_target,
                        # pre_due_reminder_sent column added by migration 008.
                        # Fall back to reminder_sent flag if the column
                        # does not yet exist in older DBs.
                    )
                    .limit(100)
                    .to_list()
                )

                # ---- 2) Overdue reminders (up to 3) -----------------------------
                overdue_instalments = await (
                    InstalmentSchedule.find(
                        In(InstalmentSchedule.plan_id, active_plan_ids),
                        InstalmentSchedule.status == "pending",
                        InstalmentSchedule.due_date < now,
                        InstalmentSchedule.follow_up_count < 3,
                    )
                    .limit(100)
                    .to_list()
                )

                # ---- 3) Hold escalation (>= 3 reminders, still unpaid) ----------
                hold_candidates = await (
                    InstalmentSchedule.find(
                        In(InstalmentSchedule.plan_id, active_plan_ids),
                        InstalmentSchedule.status == "pending",
                        InstalmentSchedule.due_date < now,
                        InstalmentSchedule.follow_up_count >= 3,
                    )
                    .limit(100)
                    .to_list()
                )

            if not (pre_due or overdue_instalments or hold_candidates):
                logger.debug("No instalment reminders / holds due")
                return {
                    "pre_due_sent": 0,
                    "reminders_sent": 0,
                    "holds_created": 0,
                    "errors": 0,
                }

            pre_due_sent = 0
            reminders_sent = 0
            holds_created = 0
            errors = 0

            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import (
                OrderAddCommentRequest,
                TeamNotificationRequest,
            )
            crm = CRMBridgeService()

            # ---- Handle pre-due reminders ----------------------------------
            for instalment in pre_due:
                try:
                    plan = await InstalmentPlan.get(instalment.plan_id)
                    if not plan:
                        continue
                    already_reminded = getattr(instalment, "pre_due_reminder_sent", False)
                    if already_reminded:
                        continue

                    logger.info(
                        f"Sending PRE-DUE reminder: plan={plan.id}, "
                        f"instalment={instalment.instalment_number}, due={instalment.due_date}"
                    )
                    # Route via CRM team notification (Bot Engine picks it up).
                    try:
                        await crm.send_team_notification(TeamNotificationRequest(
                            tenant_id=str(plan.tenant_id),
                            notification_type="instalment_pre_due_reminder",
                            conversation_id=plan.conversation_id,
                            client_id=plan.client_id,
                            order_id=plan.order_id,
                            title="Pre-due instalment reminder",
                            message=(
                                f"Instalment #{instalment.instalment_number} of AED "
                                f"{instalment.amount:,.2f} is due on {instalment.due_date}. "
                                f"Please prepare payment to avoid delay."
                            ),
                            priority="normal",
                        ))
                    except Exception as notify_err:
                        logger.warning(f"Pre-due notify failed: {notify_err}")
                    # Best-effort mark; field may not exist on older records.
                    try:
                        instalment.pre_due_reminder_sent = True
                    except Exception:
                        pass
                    instalment.updated_at = datetime.utcnow()
                    await instalment.save()
                    pre_due_sent += 1
                except Exception as e:
                    logger.error(f"Pre-due reminder failed for {instalment.id}: {e}", exc_info=True)
                    errors += 1

            # ---- Handle overdue reminders ----------------------------------
            for instalment in overdue_instalments:
                try:
                    plan = await InstalmentPlan.get(instalment.plan_id)
                    if not plan:
                        logger.error(f"Plan not found for instalment schedule: {instalment.id}")
                        errors += 1
                        continue

                    days_overdue = (now - instalment.due_date).days
                    logger.info(
                        f"Sending OVERDUE reminder: plan={plan.id}, "
                        f"instalment={instalment.instalment_number}, days_overdue={days_overdue}"
                    )
                    try:
                        await crm.send_team_notification(TeamNotificationRequest(
                            tenant_id=str(plan.tenant_id),
                            notification_type="instalment_overdue_reminder",
                            conversation_id=plan.conversation_id,
                            client_id=plan.client_id,
                            order_id=plan.order_id,
                            title="Overdue instalment reminder",
                            message=(
                                f"Instalment #{instalment.instalment_number} of AED "
                                f"{instalment.amount:,.2f} was due {days_overdue} day(s) ago. "
                                f"Please complete payment to avoid service interruption."
                            ),
                            priority="high" if days_overdue > 7 else "normal",
                        ))
                    except Exception as notify_err:
                        logger.warning(f"Overdue notify failed: {notify_err}")

                    instalment.reminder_sent = True
                    instalment.follow_up_count = (instalment.follow_up_count or 0) + 1
                    instalment.updated_at = datetime.utcnow()

                    if instalment.status == "pending":
                        instalment.status = "overdue"

                    await instalment.save()
                    reminders_sent += 1
                except Exception as e:
                    logger.error(f"Error sending reminder for instalment {instalment.id}: {e}", exc_info=True)
                    errors += 1

            # ---- TRD §4.4.7 step 4: Place order on Hold --------------------
            seen_plans = set()
            for instalment in hold_candidates:
                try:
                    if instalment.plan_id in seen_plans:
                        continue
                    seen_plans.add(instalment.plan_id)
                    plan = await InstalmentPlan.get(instalment.plan_id)
                    if not plan:
                        continue

                    # 1. Mark plan as 'hold' locally.
                    plan.status = "hold"
                    plan.updated_at = datetime.utcnow()
                    await plan.save()

                    # 2. CRM: add order comment + escalate to sales team.
                    if plan.order_id:
                        try:
                            await crm.add_order_comment(OrderAddCommentRequest(
                                tenant_id=str(plan.tenant_id),
                                order_id=plan.order_id,
                                comment=(
                                    f"Order placed on HOLD — instalment "
                                    f"#{instalment.instalment_number} unpaid after 3 reminders."
                                ),
                                author="engine-room-instalment-check",
                            ))
                        except Exception as e:
                            logger.warning(f"Order comment failed on hold: {e}")

                    try:
                        await crm.send_team_notification(TeamNotificationRequest(
                            tenant_id=str(plan.tenant_id),
                            notification_type="instalment_hold_escalation",
                            conversation_id=plan.conversation_id,
                            client_id=plan.client_id,
                            order_id=plan.order_id,
                            title="Instalment unpaid — order placed on Hold",
                            message=(
                                f"Client did not respond to 3 reminders for instalment "
                                f"#{instalment.instalment_number}. Order placed on Hold. "
                                f"Sales team action required."
                            ),
                            priority="urgent",
                        ))
                    except Exception as e:
                        logger.warning(f"Hold notification failed: {e}")

                    holds_created += 1
                    logger.warning(
                        f"Placed order on HOLD: plan={plan.id}, order={plan.order_id}"
                    )
                except Exception as e:
                    logger.error(f"Hold escalation failed for {instalment.id}: {e}", exc_info=True)
                    errors += 1

            logger.info(
                f"Instalment check complete: pre_due={pre_due_sent}, "
                f"overdue={reminders_sent}, holds={holds_created}, errors={errors}"
            )
            return {
                "pre_due_sent": pre_due_sent,
                "reminders_sent": reminders_sent,
                "holds_created": holds_created,
                "errors": errors,
            }

        except Exception as e:
            logger.error(f"Error in check_overdue_instalments: {e}", exc_info=True)
            raise

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_check())


@shared_task(name="engine_room.cleanup_expired_discounts", bind=True)
def cleanup_expired_discounts(self):
    """
    Clean up expired discount validity periods.
    
    Runs hourly via Celery Beat.
    Marks negotiation discounts as expired when validity period has passed.
    
    Returns:
        dict: Summary with expired_count
    """
    import asyncio

    async def _cleanup():
        try:
            from src.models_mongo.negotiation_state import NegotiationState

            # Use naive UTC — DB columns are `timestamp without time zone`.
            now = datetime.utcnow()

            # Find all negotiations with expired discounts
            expired_negotiations = await NegotiationState.find(
                NegotiationState.status == "active",
                NegotiationState.discount_valid_until != None,  # noqa: E711
                NegotiationState.discount_valid_until < now,
            ).to_list()

            for negotiation in expired_negotiations:
                # Clear discount validity
                negotiation.discount_valid_until = None
                logger.info(f"Expired discount for negotiation: {negotiation.id}")
                await negotiation.save()

            logger.info(f"Cleaned up {len(expired_negotiations)} expired discounts")
            return {"expired_count": len(expired_negotiations)}

        except Exception as e:
            logger.error(f"Error in cleanup_expired_discounts: {e}", exc_info=True)
            raise

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_cleanup())

@shared_task(name="engine_room.trigger_proactive_sales_outreach", bind=True)
def trigger_proactive_sales_outreach(self):
    """
    Auto-trigger 4 weeks before each assignment deadline (per client module schedule).
    Runs daily to check for upcoming deadlines and reach out to clients proactively.
    """
    import asyncio
    from datetime import date, timedelta

    from beanie.operators import In

    async def _execute():
        try:
            from src.services.automation_service import AutomationService
            from src.models_mongo.tenant import Tenant, TenantStatus
            from src.models_mongo.product_config import ProductConfig

            logger.info("Running daily proactive sales outreach check...")

            # Get all active tenants
            tenants = await Tenant.find(Tenant.status == TenantStatus.ACTIVE).to_list()

            for tenant in tenants:
                try:
                    # Get product config to check if proactive outreach is enabled
                    config = await ProductConfig.find_one(ProductConfig.tenant_id == tenant.id)

                    # Get weeks before from config (default 4)
                    weeks_before = config.proactive_outreach_weeks_before if config else 4
                    days_before = weeks_before * 7

                    # Calculate target date range
                    today = date.today()
                    target_date_start = today + timedelta(days=days_before - 1)
                    target_date_end = today + timedelta(days=days_before + 1)

                    # Get all scheduled assignments due in the target window
                    from src.models_mongo.client_module_schedule import ClientModuleSchedule

                    upcoming_assignments = await ClientModuleSchedule.find(
                        ClientModuleSchedule.tenant_id == tenant.id,
                        ClientModuleSchedule.status == 'scheduled',
                        ClientModuleSchedule.due_date >= target_date_start,
                        ClientModuleSchedule.due_date <= target_date_end,
                    ).to_list()

                    if not upcoming_assignments:
                        continue

                    logger.info(
                        f"Found {len(upcoming_assignments)} upcoming assignments "
                        f"for tenant {tenant.id} ({weeks_before} weeks out)"
                    )

                    # Trigger automation for each upcoming assignment
                    automation_service = AutomationService()

                    for assignment in upcoming_assignments:
                        try:
                            # Check if we already have an active automation for this
                            from src.models_mongo.automation_sequence import AutomationExecution

                            existing_automation = await AutomationExecution.find_one(
                                AutomationExecution.tenant_id == tenant.id,
                                AutomationExecution.client_id == assignment.client_id,
                                AutomationExecution.trigger_event == 'proactive_sales',
                                In(AutomationExecution.status, ['active', 'pending']),
                            )

                            if existing_automation:
                                logger.debug(
                                    f"Automation already active for client {assignment.client_id}"
                                )
                                continue

                            # Trigger proactive sales automation.
                            # NOTE: this used to call a nonexistent
                            # `automation_service.trigger_automation(...)` method
                            # (AttributeError, silently swallowed by the try/except
                            # below on every run) -- fixed 2026-07-23 to call the
                            # real `trigger_sequence` via its request schema.
                            from src.schemas.automation import AutomationTriggerRequest

                            await automation_service.trigger_sequence(
                                AutomationTriggerRequest(
                                    tenant_id=str(tenant.id),
                                    client_id=assignment.client_id,
                                    conversation_id=f"proactive_{assignment.client_id}_{assignment.id}",
                                    trigger_event='proactive_sales',
                                    is_recurring_client=True,
                                    context_data={
                                        'module_schedule_id': str(assignment.id),
                                        'module_name': assignment.module_name,
                                        'assignment_type': assignment.assignment_type,
                                        'due_date': assignment.due_date.isoformat(),
                                        'university': assignment.university,
                                        'degree': assignment.degree,
                                        'weeks_before_deadline': weeks_before,
                                    },
                                )
                            )

                            logger.info(
                                f"Triggered proactive sales for client {assignment.client_id}, "
                                f"assignment: {assignment.module_name}"
                            )

                        except Exception as e:
                            logger.error(
                                f"Failed to trigger automation for assignment {assignment.id}: {e}",
                                exc_info=True
                            )

                except Exception as e:
                    logger.error(
                        f"Error processing proactive sales for tenant {tenant.id}: {e}",
                        exc_info=True
                    )

            logger.info("Completed proactive sales outreach check")

        except Exception as e:
            logger.error(f"Error in trigger_proactive_sales_outreach: {e}", exc_info=True)

    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_execute())


@shared_task(name="engine_room.trigger_proactive_support_outreach", bind=True)
def trigger_proactive_support_outreach(self):
    """
    Auto-trigger support outreach at key project milestones.
    Checks for orders that have reached milestone dates (25%, 50%, 75% completion).
    """
    import asyncio
    from datetime import date, datetime, timedelta

    async def _execute():
        try:
            from src.services.automation_service import AutomationService
            from src.models_mongo.tenant import Tenant, TenantStatus
            from src.models_mongo.payment import Payment

            logger.info("Running proactive support milestone check...")

            # Get all active tenants
            tenants = await Tenant.find(Tenant.status == TenantStatus.ACTIVE).to_list()

            for tenant in tenants:
                try:
                    # Get all payments with orders that have deadlines
                    payments = await Payment.find(
                        Payment.tenant_id == tenant.id,
                        Payment.status == 'completed',
                        Payment.order_id != None,  # noqa: E711
                    ).to_list()

                    automation_service = AutomationService()
                    today = date.today()

                    for payment in payments:
                        try:
                            # Get order details from CRM to check milestone
                            # In real implementation, this would query CRM for order deadline
                            # and calculate if we're at a milestone (25%, 50%, 75%)

                            # For now, we'll use a simplified approach:
                            # Check if order was placed more than 7 days ago (first milestone)
                            if not payment.completed_at:
                                continue

                            days_since_payment = (datetime.utcnow() - payment.completed_at).days

                            # Trigger milestones at 7, 14, and 21 days
                            milestone = None
                            if days_since_payment == 7:
                                milestone = 'first_week'
                            elif days_since_payment == 14:
                                milestone = 'two_weeks'
                            elif days_since_payment == 21:
                                milestone = 'three_weeks'

                            if not milestone:
                                continue

                            # Check if we already sent this milestone
                            from src.models_mongo.automation_sequence import AutomationExecution

                            existing = await AutomationExecution.find_one(
                                AutomationExecution.tenant_id == tenant.id,
                                AutomationExecution.client_id == payment.client_id,
                                AutomationExecution.trigger_event == f'support_milestone_{milestone}',
                                AutomationExecution.status == 'completed',
                            )

                            if existing:
                                continue

                            # Trigger support milestone automation.
                            # Same `trigger_automation` -> `trigger_sequence` fix
                            # as the proactive-sales task above.
                            from src.schemas.automation import AutomationTriggerRequest

                            await automation_service.trigger_sequence(
                                AutomationTriggerRequest(
                                    tenant_id=str(tenant.id),
                                    client_id=payment.client_id,
                                    conversation_id=payment.conversation_id or f"support_{payment.client_id}_{payment.id}",
                                    trigger_event=f'support_milestone_{milestone}',
                                    order_id=payment.order_id,
                                    context_data={
                                        'payment_id': str(payment.id),
                                        'order_id': payment.order_id,
                                        'milestone': milestone,
                                        'days_since_payment': days_since_payment,
                                        'amount': float(payment.total_amount),
                                    },
                                )
                            )

                            logger.info(
                                f"Triggered support milestone ({milestone}) for "
                                f"client {payment.client_id}, order {payment.order_id}"
                            )

                        except Exception as e:
                            logger.error(
                                f"Failed to check milestone for payment {payment.id}: {e}",
                                exc_info=True
                            )

                except Exception as e:
                    logger.error(
                        f"Error processing support milestones for tenant {tenant.id}: {e}",
                        exc_info=True
                    )

            logger.info("Completed proactive support milestone check")

        except Exception as e:
            logger.error(f"Error in trigger_proactive_support_outreach: {e}", exc_info=True)

    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_execute())



@shared_task(name="engine_room.retry_payment_link_task", bind=True, max_retries=3)
def retry_payment_link_task(self, payment_id: str):
    """
    Retry payment link generation for a failed payment.
    """
    import asyncio

    async def _retry():
        payment = None
        try:
            from src.services.payment.payment_service import PaymentService
            service = PaymentService()

            logger.info(f"Retrying payment link generation for payment_id: {payment_id}")

            # Fetch payment
            from src.models_mongo.payment import Payment
            payment = await Payment.get(payment_id)

            if not payment:
                logger.error(f"Payment {payment_id} not found for retry")
                return

            if payment.status != "link_failed":
                logger.info(f"Payment {payment_id} status is {payment.status}, not retrying")
                return

            # Try generating the link again
            from src.schemas.payment import PaymentLinkRequest
            request = PaymentLinkRequest(
                tenant_id=payment.tenant_id,
                client_id=payment.client_id,
                order_id=payment.order_id,
                conversation_id=payment.conversation_id,
                amount=payment.amount,
                currency=payment.currency,
                provider="stripe", # Re-evaluates default logic internally
                is_instalment=payment.is_instalment,
                instalment_number=payment.instalment_number
            )

            # Reuse the same "link_failed" document instead of letting
            # create_payment_link mint a new row -- otherwise this row is
            # orphaned as "failed" forever while a second row carries the
            # retry through, showing up as a phantom failed-then-succeeded
            # duplicate in the Admin Panel.
            await service.create_payment_link(request, existing_payment=payment)

        except Exception as e:
            logger.error(f"Retry payment link failed: {e}", exc_info=True)

            # Escalate to human agent if retry fails
            if payment is not None:
                try:
                    from src.services.crm_bridge_service import CRMBridgeService
                    from src.schemas.crm_bridge import TeamNotificationRequest
                    crm = CRMBridgeService()
                    await crm.send_team_notification(TeamNotificationRequest(
                        tenant_id=payment.tenant_id,
                        notification_type="escalation",
                        order_id=payment.order_id,
                        client_id=payment.client_id,
                        conversation_id=payment.conversation_id,
                        title="PAYMENT GATEWAY FAILURE",
                        message=f"Payment link generation failed after retry for client {payment.client_id}. Agreed price: {payment.amount} {payment.currency}.",
                        priority="urgent",
                        additional_data={"payment_id": payment_id}
                    ))
                except Exception as crm_e:
                    logger.error(f"Failed to send escalation notification: {crm_e}")

            raise

    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_retry())


@shared_task(name="engine_room.retry_crm_order_creation_task", bind=True, max_retries=10)
def retry_crm_order_creation_task(self, request_data: dict, temp_order_id: str):
    """
    Retry CRM order creation if it failed previously.
    """
    import asyncio
    
    async def _retry():
        try:
            from src.services.crm_bridge_service import CRMBridgeService
            from src.schemas.crm_bridge import OrderCreateRequest
            
            logger.info(f"Retrying CRM order creation for temp_order_id: {temp_order_id}")
            
            crm = CRMBridgeService()
            request = OrderCreateRequest(**request_data)
            
            # Make the raw request directly to bypass the fallback wrapper
            result = await crm._make_request(
                "POST",
                "orders/create",
                data=request.dict()
            )
            
            if not result.get("success"):
                raise ValueError(result.get("message", "Failed to create order"))
                
            real_order_id = result['data'].get('order_id')
            logger.info(f"Successfully recovered order creation. Real order ID: {real_order_id}")
            
            # Here we would normally map temp_order_id to real_order_id in our local DB
            
        except Exception as e:
            logger.error(f"CRM retry order creation failed: {e}", exc_info=True)
            # Re-queue for another 5 minutes
            raise self.retry(exc=e, countdown=300)
    
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    
    return loop.run_until_complete(_retry())


@shared_task(name="engine_room.release_expired_escalations", bind=True)
def release_expired_escalations(self):
    """
    Auto-release escalations after timeout (default: 15 minutes).
    
    Escalations that haven't received agent response within the timeout
    are automatically returned to bot handling.
    
    Runs every 5 minutes.
    """
    import asyncio
    import os
    
    async def _execute():
        try:
            from src.services.escalation_service import EscalationService

            # Get timeout from config (default: 15 minutes)
            timeout_minutes = int(os.getenv('ESCALATION_TIMEOUT_MINUTES', '15'))

            service = EscalationService()
            released_count = await service.release_expired_escalations(
                timeout_minutes=timeout_minutes
            )

            logger.info(
                f"Auto-release task complete: {released_count} escalations released "
                f"(timeout: {timeout_minutes}min)"
            )

            return {
                'status': 'success',
                'released_count': released_count,
                'timeout_minutes': timeout_minutes
            }

        except Exception as e:
            logger.error(f"Error in release_expired_escalations: {e}", exc_info=True)
            raise
    
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    
    return loop.run_until_complete(_execute())


@shared_task(name="engine_room.cleanup_expired_message_batches", bind=True)
def cleanup_expired_message_batches(self):
    """
    Clean up expired message batches from Redis.
    
    Redis TTL handles most cleanup, but this task provides
    explicit cleanup and monitoring.
    
    Runs every hour.
    """
    import asyncio
    
    async def _execute():
        try:
            from src.services.message_batching_service import MessageBatchingService
            
            service = MessageBatchingService()
            cleared_count = await service.clear_expired_batches()
            
            logger.info(f"Message batch cleanup complete: {cleared_count} expired batches")
            
            return {
                'status': 'success',
                'cleared_count': cleared_count
            }
            
        except Exception as e:
            logger.error(f"Error in cleanup_expired_message_batches: {e}", exc_info=True)
            raise
    
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    
    return loop.run_until_complete(_execute())
