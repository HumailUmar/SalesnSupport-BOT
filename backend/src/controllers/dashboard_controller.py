"""
Dashboard controller for Engine Room statistics.

Provides real aggregated statistics from the database.
"""

import uuid
from collections import Counter
from typing import Any, Dict, List, Optional
from datetime import datetime, date

from beanie.operators import In, Or
from dateutil.relativedelta import relativedelta
from fastapi import APIRouter, Depends, File, UploadFile, HTTPException

from src.middleware.auth_middleware import get_current_account, get_current_tenant_id
from src.middleware.bot_context import get_verified_bot_id
from src.models_mongo.automation_sequence import AutomationSequence, AutomationExecution
from src.models_mongo.instalment_plan import InstalmentPlan, InstalmentSchedule
from src.models_mongo.negotiation_state import NegotiationState
from src.models_mongo.payment import Payment, PaymentStatus
from src.models_mongo.product_config import ProductConfig
from src.services.product_config_service import ProductConfigService
from src.utils.config_helper import get_payment_open_url

router = APIRouter()

PENDING_PAYMENT_STATUSES = [
    PaymentStatus.PENDING.value,
    PaymentStatus.LINK_GENERATED.value,
    PaymentStatus.LINK_OPENED.value,
    PaymentStatus.PAYMENT_STARTED.value,
    PaymentStatus.PAYMENT_PENDING.value,
]


@router.get("/api/v1/engine-room/dashboard/stats")
async def get_dashboard_stats(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get dashboard statistics from real database data, optionally scoped to one bot."""

    # Calendar month boundaries for "vs last month" deltas
    today = date.today()
    this_month_start = datetime.combine(today.replace(day=1), datetime.min.time())
    last_month_start = this_month_start - relativedelta(months=1)
    today_end = datetime.combine(today, datetime.max.time())

    payment_filters = [Payment.tenant_id == str(tenant_id)]
    negotiation_filters = [NegotiationState.tenant_id == str(tenant_id)]
    instalment_filters = [InstalmentPlan.tenant_id == str(tenant_id)]
    execution_filters = [AutomationExecution.tenant_id == str(tenant_id)]
    if bot_id:
        payment_filters.append(Payment.bot_id == bot_id)
        negotiation_filters.append(NegotiationState.bot_id == bot_id)
        instalment_filters.append(InstalmentPlan.bot_id == bot_id)
        execution_filters.append(AutomationExecution.bot_id == bot_id)

    payments = await Payment.find(*payment_filters).to_list()
    negotiations = await NegotiationState.find(*negotiation_filters).to_list()
    instalment_plans = await InstalmentPlan.find(*instalment_filters).to_list()
    plan_ids = [str(p.id) for p in instalment_plans]
    instalment_schedules = (
        await InstalmentSchedule.find(In(InstalmentSchedule.plan_id, plan_ids)).to_list() if plan_ids else []
    )
    automation_executions = await AutomationExecution.find(*execution_filters).to_list()

    def _revenue_between(start: datetime, end: datetime) -> float:
        return sum(
            p.total_amount
            for p in payments
            if p.status == PaymentStatus.PAYMENT_SUCCEEDED.value and p.completed_at and start <= p.completed_at < end
        )

    total_revenue = sum(p.total_amount for p in payments if p.status == PaymentStatus.PAYMENT_SUCCEEDED.value)

    revenue_this_month = _revenue_between(this_month_start, today_end)
    revenue_last_month = _revenue_between(last_month_start, this_month_start)
    if revenue_last_month > 0:
        revenue_change_pct = round((revenue_this_month - revenue_last_month) / revenue_last_month * 100, 1)
    else:
        revenue_change_pct = 100.0 if revenue_this_month > 0 else 0.0

    # Active Negotiations
    active_negotiations = sum(1 for n in negotiations if n.status == "active")

    def _created_between(items, start: datetime, end: datetime):
        return sum(1 for item in items if item.created_at and start <= item.created_at < end)

    new_negotiations_this_month = _created_between(negotiations, this_month_start, today_end)
    new_negotiations_last_month = _created_between(negotiations, last_month_start, this_month_start)
    active_negotiations_change = new_negotiations_this_month - new_negotiations_last_month

    # Pending Payments
    pending_payments_list = [p for p in payments if p.status in PENDING_PAYMENT_STATUSES]
    pending_payments = len(pending_payments_list)
    new_pending_this_month = _created_between(pending_payments_list, this_month_start, today_end)
    new_pending_last_month = _created_between(pending_payments_list, last_month_start, this_month_start)
    pending_payments_change = new_pending_this_month - new_pending_last_month

    # Total Clients (unique client_ids from negotiations)
    total_clients = len({n.client_id for n in negotiations})

    def _distinct_clients_between(start: datetime, end: datetime) -> int:
        return len({n.client_id for n in negotiations if n.created_at and start <= n.created_at < end})

    new_clients_this_month = _distinct_clients_between(this_month_start, today_end)
    new_clients_last_month = _distinct_clients_between(last_month_start, this_month_start)
    total_clients_change = new_clients_this_month - new_clients_last_month

    # Active Instalments
    active_instalments = sum(1 for p in instalment_plans if p.status == "active")
    new_instalments_this_month = _created_between(instalment_plans, this_month_start, today_end)
    new_instalments_last_month = _created_between(instalment_plans, last_month_start, this_month_start)
    active_instalments_change = new_instalments_this_month - new_instalments_last_month

    # Overdue Instalments
    overdue_instalments = sum(
        1 for s in instalment_schedules if s.status in ("pending", "overdue") and s.due_date < today
    )

    def _overdue_due_between(start: datetime, end: datetime) -> int:
        return sum(
            1
            for s in instalment_schedules
            if s.status in ("pending", "overdue")
            and start.date() <= s.due_date < end.date()
            and s.due_date < today
        )

    overdue_this_month = _overdue_due_between(this_month_start, today_end)
    overdue_last_month = _overdue_due_between(last_month_start, this_month_start)
    overdue_instalments_change = overdue_this_month - overdue_last_month

    # Active Automations
    automation_active = sum(1 for e in automation_executions if e.status == "active")
    new_automations_this_month = _created_between(automation_executions, this_month_start, today_end)
    new_automations_last_month = _created_between(automation_executions, last_month_start, this_month_start)
    automation_active_change = new_automations_this_month - new_automations_last_month

    # Total Conversations (unique conversation_ids)
    total_conversations = len({n.conversation_id for n in negotiations})

    def _distinct_conversations_between(start: datetime, end: datetime) -> int:
        return len({n.conversation_id for n in negotiations if n.created_at and start <= n.created_at < end})

    new_conversations_this_month = _distinct_conversations_between(this_month_start, today_end)
    new_conversations_last_month = _distinct_conversations_between(last_month_start, this_month_start)
    total_conversations_change = new_conversations_this_month - new_conversations_last_month

    # ------------------------------------------------------------------
    # Revenue trend — last 6 calendar months, successful payments
    # ------------------------------------------------------------------
    revenue_trend = []
    for i in range(5, -1, -1):
        month_start = this_month_start - relativedelta(months=i)
        month_end = month_start + relativedelta(months=1)
        amount = _revenue_between(month_start, month_end)
        revenue_trend.append({"month": month_start.strftime("%b"), "revenue": amount})

    # ------------------------------------------------------------------
    # Payment status distribution
    # ------------------------------------------------------------------
    status_counts = Counter(p.status for p in payments)
    status_distribution = [
        {"name": "Completed", "value": status_counts.get(PaymentStatus.PAYMENT_SUCCEEDED.value, 0)},
        {
            "name": "In Progress",
            "value": sum(
                status_counts.get(s, 0)
                for s in [
                    PaymentStatus.LINK_GENERATED.value,
                    PaymentStatus.LINK_OPENED.value,
                    PaymentStatus.PAYMENT_STARTED.value,
                    PaymentStatus.PAYMENT_PENDING.value,
                ]
            ),
        },
        {"name": "Pending", "value": status_counts.get(PaymentStatus.PENDING.value, 0)},
        {
            "name": "Failed",
            "value": sum(
                status_counts.get(s, 0)
                for s in [
                    PaymentStatus.PAYMENT_FAILED.value,
                    PaymentStatus.ABANDONED.value,
                    PaymentStatus.EXPIRED.value,
                ]
            ),
        },
    ]

    return {
        "total_revenue": float(total_revenue),
        "total_revenue_change": revenue_change_pct,
        "active_negotiations": active_negotiations,
        "active_negotiations_change": active_negotiations_change,
        "pending_payments": pending_payments,
        "pending_payments_change": pending_payments_change,
        "total_clients": total_clients,
        "total_clients_change": total_clients_change,
        "active_instalments": active_instalments,
        "active_instalments_change": active_instalments_change,
        "overdue_instalments": overdue_instalments,
        "overdue_instalments_change": overdue_instalments_change,
        "automation_active": automation_active,
        "automation_active_change": automation_active_change,
        "total_conversations": total_conversations,
        "total_conversations_change": total_conversations_change,
        "revenue_trend": revenue_trend,
        "status_distribution": status_distribution,
    }


@router.get("/api/v1/engine-room/dashboard/recent-activity")
async def get_recent_activity(
    limit: int = 10,
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get a unified recent-activity feed, built from real records (no mock data),
    optionally scoped to one bot."""

    activities: List[Dict[str, Any]] = []

    # Successful payments
    _payment_filters = [Payment.tenant_id == str(tenant_id), Payment.status == PaymentStatus.PAYMENT_SUCCEEDED.value]
    _negotiation_filters = [NegotiationState.tenant_id == str(tenant_id)]
    _instalment_filters = [InstalmentPlan.tenant_id == str(tenant_id)]
    if bot_id:
        _payment_filters.append(Payment.bot_id == bot_id)
        _negotiation_filters.append(NegotiationState.bot_id == bot_id)
        _instalment_filters.append(InstalmentPlan.bot_id == bot_id)

    payments = await Payment.find(*_payment_filters).to_list()
    payments.sort(key=lambda p: p.completed_at or p.created_at, reverse=True)
    for payment in payments[:limit]:
        activities.append(
            {
                "type": "payment",
                "message": f"Payment received from {payment.client_id}",
                "amount": float(payment.total_amount) if payment.total_amount else 0,
                "timestamp": payment.completed_at or payment.created_at,
            }
        )

    # Recently started negotiations
    negotiations = await (
        NegotiationState.find(*_negotiation_filters)
        .sort(-NegotiationState.created_at)
        .limit(limit)
        .to_list()
    )
    for negotiation in negotiations:
        activities.append(
            {
                "type": "negotiation",
                "message": f"New negotiation started with {negotiation.client_id}",
                "amount": None,
                "timestamp": negotiation.created_at,
            }
        )

    # Overdue instalments
    today = date.today()
    instalment_plans = await InstalmentPlan.find(*_instalment_filters).to_list()
    plan_client_by_id = {str(p.id): p.client_id for p in instalment_plans}
    plan_ids = list(plan_client_by_id.keys())
    overdue_schedules = (
        await InstalmentSchedule.find(
            In(InstalmentSchedule.plan_id, plan_ids),
            In(InstalmentSchedule.status, ["pending", "overdue"]),
        ).to_list()
        if plan_ids
        else []
    )
    overdue_schedules = [s for s in overdue_schedules if s.due_date < today]
    overdue_schedules.sort(key=lambda s: s.due_date, reverse=True)
    for schedule in overdue_schedules[:limit]:
        client_id = plan_client_by_id.get(schedule.plan_id)
        activities.append(
            {
                "type": "alert",
                "message": f"Instalment #{schedule.instalment_number} overdue for {client_id}",
                "amount": None,
                "timestamp": datetime.combine(schedule.due_date, datetime.min.time()) if schedule.due_date else None,
            }
        )

    # Recently completed automation executions
    _execution_filters = [
        AutomationExecution.tenant_id == str(tenant_id),
        AutomationExecution.status == "completed",
        AutomationExecution.completed_at != None,  # noqa: E711
    ]
    if bot_id:
        _execution_filters.append(AutomationExecution.bot_id == bot_id)
    automations = await AutomationExecution.find(*_execution_filters).to_list()
    automations.sort(key=lambda a: a.completed_at, reverse=True)
    for execution in automations[:limit]:
        activities.append(
            {
                "type": "automation",
                "message": f"Automation sequence completed for {execution.client_id}",
                "amount": None,
                "timestamp": execution.completed_at,
            }
        )

    # Merge, sort by recency, cap to `limit`
    activities = [a for a in activities if a["timestamp"] is not None]
    activities.sort(key=lambda a: a["timestamp"], reverse=True)
    activities = activities[:limit]

    return [
        {
            "id": f"{a['type']}-{i}",
            "type": a["type"],
            "message": a["message"],
            "amount": a["amount"],
            "timestamp": a["timestamp"].isoformat(),
        }
        for i, a in enumerate(activities)
    ]


async def _find_config(tenant_id: str, bot_id: Optional[str]) -> Optional[ProductConfig]:
    """Locate a bot's saved config, or the tenant's default row when no bot_id
    was supplied.

    Mirrors ProductConfigService.get_config's pre-rename fallback: rows created
    before the default product_id stopped being "academic-support" are still
    keyed to it, so the default lookup checks the old key too. A real bot_id is
    never remapped -- only the no-bot_id default path.
    """
    effective_product_id = bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
    config = await ProductConfig.find_one(
        ProductConfig.tenant_id == tenant_id,
        ProductConfig.product_id == effective_product_id,
    )
    if config or bot_id:
        return config

    return await ProductConfig.find_one(
        ProductConfig.tenant_id == tenant_id,
        ProductConfig.product_id == ProductConfigService.LEGACY_DEFAULT_PRODUCT_ID,
    )


@router.get("/api/v1/engine-room/settings")
async def get_settings(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get Engine Room settings from product_config, scoped to one bot.
    Falls back to the tenant's default product_id when bot_id is omitted
    (pre-multi-bot callers)."""

    config = await _find_config(str(tenant_id), bot_id)

    if not config:
        # Return default settings if no config exists
        return {
            "vat_percentage": 5.0,
            "transaction_fee_percentage": 4.0,
            "negotiation_max_stages": 13,
            "negotiation_discount_validity_hours": 24,
            "stripe_enabled": True,
            "meezan_enabled": True,
            "urgent_deadline_days": 3,
        }

    return {
        "vat_percentage": float(config.vat_rate * 100) if config.vat_rate else 5.0,
        "transaction_fee_percentage": float(config.transaction_fee_rate * 100) if config.transaction_fee_rate else 4.0,
        "negotiation_max_stages": config.negotiation_max_stages or 13,
        "negotiation_discount_validity_hours": config.negotiation_discount_validity_hours or 24,
        "stripe_enabled": config.stripe_enabled,
        "meezan_enabled": config.meezan_enabled,
        "currency_code": config.currency_code,
        "urgent_deadline_days": config.urgent_deadline_days if config.urgent_deadline_days is not None else 3,
    }


@router.put("/api/v1/engine-room/settings")
async def update_settings(
    settings: Dict[str, Any],
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Update Engine Room settings in product_config, scoped to one bot.
    Falls back to the tenant's default product_id when bot_id is omitted
    (pre-multi-bot callers)."""

    effective_product_id = bot_id or ProductConfigService.DEFAULT_PRODUCT_ID
    config = await _find_config(str(tenant_id), bot_id)

    is_new = config is None
    if is_new:
        config = ProductConfig(
            tenant_id=str(tenant_id),
            product_id=effective_product_id,
        )

    # Update settings
    if "vat_percentage" in settings:
        config.vat_rate = settings["vat_percentage"] / 100.0

    if "transaction_fee_percentage" in settings:
        config.transaction_fee_rate = settings["transaction_fee_percentage"] / 100.0

    if "negotiation_max_stages" in settings:
        config.negotiation_max_stages = settings["negotiation_max_stages"]

    if "negotiation_discount_validity_hours" in settings:
        config.negotiation_discount_validity_hours = settings["negotiation_discount_validity_hours"]

    if "stripe_enabled" in settings:
        config.stripe_enabled = settings["stripe_enabled"]

    if "meezan_enabled" in settings:
        config.meezan_enabled = settings["meezan_enabled"]

    if "urgent_deadline_days" in settings:
        config.urgent_deadline_days = settings["urgent_deadline_days"]

    config.updated_at = datetime.utcnow()

    if is_new:
        await config.insert()
    else:
        await config.save()

    return {"success": True, "message": "Settings updated successfully"}


@router.get("/api/v1/engine-room/negotiation/list")
async def get_negotiations(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get all negotiations from database, optionally scoped to one bot."""

    _filters = [NegotiationState.tenant_id == str(tenant_id)]
    if bot_id:
        _filters.append(NegotiationState.bot_id == bot_id)
    negotiations = await (
        NegotiationState.find(*_filters)
        .sort(-NegotiationState.created_at)
        .to_list()
    )

    return [
        {
            "id": str(neg.id),
            "tenant_id": str(neg.tenant_id),
            "conversation_id": neg.conversation_id,
            "client_id": neg.client_id,
            "task_name": neg.task_name,
            "client_region": neg.client_region,
            "status": neg.status,
            "current_stage": neg.current_stage,
            "max_stage": neg.max_stage,
            "initial_price": float(neg.initial_price) if neg.initial_price is not None else 0,
            "current_price": float(neg.current_price) if neg.current_price is not None else 0,
            "break_even_price": float(neg.break_even_price) if neg.break_even_price is not None else 0,
            "is_recurring_client": neg.is_recurring_client,
            "is_urgent": neg.is_urgent,
            "client_stated_budget": float(neg.client_stated_budget) if neg.client_stated_budget is not None else None,
            "last_discount_offered": float(neg.last_discount_offered) if neg.last_discount_offered is not None else None,
            "discount_valid_until": neg.discount_valid_until.isoformat() if neg.discount_valid_until else None,
            "created_at": neg.created_at.isoformat() if neg.created_at else None,
            "updated_at": neg.updated_at.isoformat() if neg.updated_at else None,
        }
        for neg in negotiations
    ]


## NOTE: POST /api/v1/engine-room/negotiation/advance used to be duplicated
## here with a crude reimplementation (direct negotiation.advance_stage(),
## bypassing NegotiationService entirely -- no price recalculation, no
## break-even floor, no discount handling, no client_stated_budget support).
## Since dashboard_controller is registered before negotiation_controller in
## router_registry.py, this duplicate silently *shadowed* the real,
## documented (ENGINE_ROOM_API.md), fully-featured implementation in
## negotiation_controller.py for every caller (Bot Engine included) -- FastAPI
## matches routes in registration order. Removed; the real implementation
## now actually receives these requests. Admin-panel reads (negotiation/list
## above) are unaffected -- no route collision there.


@router.get("/api/v1/engine-room/payments/list")
async def get_payments(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get all payments from database, optionally scoped to one bot."""

    _filters = [Payment.tenant_id == str(tenant_id)]
    if bot_id:
        _filters.append(Payment.bot_id == bot_id)
    payments = await Payment.find(*_filters).sort(-Payment.created_at).to_list()

    return [
        {
            "id": str(payment.id),
            "client_id": payment.client_id,
            "conversation_id": payment.conversation_id,
            "provider": payment.provider,
            "status": payment.status,
            "currency": payment.currency or "AED",
            "amount": float(payment.amount) if payment.amount else 0,
            "total_amount": float(payment.total_amount) if payment.total_amount else 0,
            # Tracking URL, not the raw provider URL — see get_payment_open_url().
            "payment_link": get_payment_open_url(str(payment.id)) if payment.payment_link else None,
            "created_at": payment.created_at.isoformat() if payment.created_at else None,
            "updated_at": payment.updated_at.isoformat() if payment.updated_at else None,
        }
        for payment in payments
    ]


@router.get("/api/v1/engine-room/instalments/list")
async def get_instalments(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get all instalment plans from database, optionally scoped to one bot."""

    _filters = [InstalmentPlan.tenant_id == str(tenant_id)]
    if bot_id:
        _filters.append(InstalmentPlan.bot_id == bot_id)
    plans = await (
        InstalmentPlan.find(*_filters).sort(-InstalmentPlan.created_at).to_list()
    )

    return [
        {
            "id": str(plan.id),
            "tenant_id": str(plan.tenant_id),
            "client_id": plan.client_id,
            "conversation_id": plan.conversation_id,
            "order_id": plan.order_id,
            "order_type": plan.order_type,
            "plan_type": plan.plan_type,
            "total_amount": float(plan.total_amount) if plan.total_amount else 0,
            "total_instalments": plan.total_instalments,
            "instalments_paid": plan.instalments_paid,
            "amount_paid": float(plan.amount_paid) if plan.amount_paid else 0,
            "amount_pending": float(plan.amount_pending) if plan.amount_pending else 0,
            "status": plan.status,
            "created_at": plan.created_at.isoformat() if plan.created_at else None,
            "updated_at": plan.updated_at.isoformat() if plan.updated_at else None,
        }
        for plan in plans
    ]


# Alias for frontend compatibility (frontend calls /plans instead of /list)
@router.get("/api/v1/engine-room/instalments/plans")
async def get_instalment_plans_alias(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Alias endpoint for /instalments/list - frontend compatibility."""
    return await get_instalments(current_account, tenant_id, bot_id)


@router.get("/api/v1/engine-room/automation/sequences")
async def get_automation_sequences(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get automation sequences from database, optionally scoped to one bot."""

    _filters = [AutomationSequence.tenant_id == str(tenant_id)]
    if bot_id:
        _filters.append(AutomationSequence.bot_id == bot_id)
    sequences = await (
        AutomationSequence.find(*_filters)
        .sort(-AutomationSequence.created_at)
        .to_list()
    )

    return [
        {
            "id": str(seq.id),
            "name": seq.name,
            "trigger_event": seq.trigger_event,
            "client_type": seq.client_type,
            "is_active": seq.is_active,
            "priority": seq.priority,
            "description": seq.description,
            "created_at": seq.created_at.isoformat() if seq.created_at else None,
            "updated_at": seq.updated_at.isoformat() if seq.updated_at else None,
        }
        for seq in sequences
    ]


@router.get("/api/v1/engine-room/automation/executions")
async def get_automation_executions(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get automation executions from database, optionally scoped to one bot."""

    _filters = [AutomationExecution.tenant_id == str(tenant_id)]
    if bot_id:
        _filters.append(AutomationExecution.bot_id == bot_id)
    executions = await (
        AutomationExecution.find(*_filters)
        .sort(-AutomationExecution.created_at)
        .limit(100)
        .to_list()
    )

    return [
        {
            "id": str(execution.id),
            "sequence_id": str(execution.sequence_id) if execution.sequence_id else None,
            "client_id": execution.client_id,
            "conversation_id": execution.conversation_id,
            "status": execution.status,
            "current_step": execution.current_step_number,
            "completed_at": execution.completed_at.isoformat() if execution.completed_at else None,
            "created_at": execution.created_at.isoformat() if execution.created_at else None,
        }
        for execution in executions
    ]


@router.get("/api/v1/engine-room/crm/clients")
async def get_crm_clients(
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
    bot_id: Optional[str] = Depends(get_verified_bot_id),
):
    """Get unique clients from negotiations (CRM data would require external
    integration), optionally scoped to one bot."""

    _negotiation_filters = [NegotiationState.tenant_id == str(tenant_id)]
    _payment_filters = [Payment.tenant_id == str(tenant_id), Payment.status == PaymentStatus.PAYMENT_SUCCEEDED.value]
    if bot_id:
        _negotiation_filters.append(NegotiationState.bot_id == bot_id)
        _payment_filters.append(Payment.bot_id == bot_id)

    negotiations = await NegotiationState.find(*_negotiation_filters).to_list()
    payments = await Payment.find(*_payment_filters).to_list()

    # Aggregate per-client stats from negotiations
    per_client: dict[str, dict[str, Any]] = {}
    for neg in negotiations:
        stats = per_client.setdefault(
            neg.client_id, {"total_orders": 0, "first_contact": None, "is_recurring": False}
        )
        stats["total_orders"] += 1
        if stats["first_contact"] is None or (neg.created_at and neg.created_at < stats["first_contact"]):
            stats["first_contact"] = neg.created_at
        if neg.is_recurring_client:
            stats["is_recurring"] = True

    # Most recent university/degree per client (best-effort, no real CRM profile exists yet)
    latest_detail: dict[str, tuple] = {}
    latest_created: dict[str, datetime] = {}
    for neg in sorted(negotiations, key=lambda n: n.created_at or datetime.min):
        if neg.client_id not in latest_created or (neg.created_at and neg.created_at >= latest_created[neg.client_id]):
            latest_detail[neg.client_id] = (neg.university, neg.degree)
            latest_created[neg.client_id] = neg.created_at or datetime.min

    # Total spent per client, from successful payments
    total_spent_by_client: dict[str, float] = {}
    for payment in payments:
        total_spent_by_client[payment.client_id] = total_spent_by_client.get(payment.client_id, 0.0) + float(
            payment.total_amount or 0
        )

    return [
        {
            "id": client_id,
            "tenant_id": str(tenant_id),
            "name": client_id,
            "email": None,
            "phone_number": client_id,
            "university": latest_detail.get(client_id, (None, None))[0],
            "degree": latest_detail.get(client_id, (None, None))[1],
            "is_recurring": bool(stats["is_recurring"]),
            "total_orders": stats["total_orders"],
            "total_spent": total_spent_by_client.get(client_id, 0.0),
            "created_at": stats["first_contact"].isoformat() if stats["first_contact"] else None,
        }
        for client_id, stats in per_client.items()
    ]


@router.get("/api/v1/engine-room/conversations")
async def get_conversations(
    bot_id: str | None = None,
    product_id: str | None = None,
    status_filter: str | None = None,
    search: str | None = None,
    skip: int = 0,
    limit: int = 50,
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
):
    """List real bot conversations from the shared `conversations`/`negotiation_states`
    collections (jointly owned with AI_module — see models_mongo/conversation.py's
    module docstring). Each row is enriched with its negotiation stage/price and
    payment status so the Admin Panel doesn't need three separate round trips.

    - **bot_id**: scope to one native Bot — expands to every AI_module
      CustomerConfig id linked to it, which is what `product_id` actually holds
      on this collection (see `BotScopeService`). Prefer this over `product_id`.
    - **product_id**: filter to one specific AI_module product/CustomerConfig.
    - **status_filter**: ACTIVE | ARCHIVED | DELETED | ESCALATED | CLOSED
    - **search**: matches client name, phone, or conversation title (case-insensitive)
    """
    from beanie.operators import In, Or, RegEx
    from src.models_mongo.conversation import Conversation
    from src.services.bot_scope_service import BotScopeService

    filters: list = [Conversation.tenant_id == str(tenant_id)]
    if bot_id:
        filters.append(In(Conversation.product_id, await BotScopeService.customer_config_ids(bot_id)))
    if product_id:
        filters.append(Conversation.product_id == product_id)
    if status_filter:
        filters.append(Conversation.status == status_filter.upper())
    if search:
        filters.append(
            Or(
                RegEx(Conversation.client_name, search, "i"),
                RegEx(Conversation.client_phone, search, "i"),
                RegEx(Conversation.title, search, "i"),
            )
        )

    conversations = await (
        Conversation.find(*filters)
        .sort(-Conversation.last_activity_at)
        .skip(max(skip, 0))
        .limit(min(max(limit, 1), 200))
        .to_list()
    )

    conversation_ids = [c.id for c in conversations]
    negotiations_by_conv = {}
    payments_by_conv = {}
    if conversation_ids:
        negotiations = await NegotiationState.find(
            In(NegotiationState.conversation_id, conversation_ids)
        ).to_list()
        for neg in negotiations:
            negotiations_by_conv[neg.conversation_id] = neg

        payments = await Payment.find(In(Payment.conversation_id, conversation_ids)).to_list()
        for pay in payments:
            existing = payments_by_conv.get(pay.conversation_id)
            if not existing or (pay.created_at and pay.created_at > existing.created_at):
                payments_by_conv[pay.conversation_id] = pay

    results = []
    for conv in conversations:
        row = conv.to_dict()
        neg = negotiations_by_conv.get(conv.id)
        if neg:
            row["negotiation"] = {
                "current_stage": neg.current_stage,
                "current_price": neg.current_price,
                "break_even_price": neg.break_even_price,
                "status": neg.status,
            }
        pay = payments_by_conv.get(conv.id)
        if pay:
            row["payment"] = {
                "payment_id": str(pay.id),
                "provider": pay.provider,
                "status": pay.status,
                "total_amount": pay.total_amount,
            }
        row["client_id"] = conv.client_id
        row["client_name"] = conv.client_name
        row["client_phone"] = conv.client_phone
        row["order_id"] = conv.order_id
        results.append(row)

    return results


@router.get("/api/v1/engine-room/conversations/{conversation_id}")
async def get_conversation_detail(
    conversation_id: str,
    bot_id: str | None = None,
    current_account=Depends(get_current_account),
    tenant_id: uuid.UUID = Depends(get_current_tenant_id),
):
    """Full transcript for one conversation — the real bot conversation + its
    messages, from the shared `conversations`/`messages` collections, plus its
    negotiation and payment state if any.

    Pass **bot_id** to assert the conversation belongs to that bot; a mismatch
    is a 404, same as an unknown id. Callers rendering inside a bot workspace
    should always send it — without it this is tenant-scoped only, and a
    conversation id from a sibling bot would resolve.
    """
    from src.models_mongo.conversation import Conversation
    from src.models_mongo.message import Message
    from src.services.bot_scope_service import BotScopeService

    conversation = await Conversation.get(conversation_id)
    if not conversation or conversation.tenant_id != str(tenant_id):
        raise HTTPException(
            status_code=404, detail=f"Conversation not found: {conversation_id}"
        )
    if bot_id and not await BotScopeService.owns_conversation(bot_id, conversation):
        raise HTTPException(
            status_code=404, detail=f"Conversation not found for this bot: {conversation_id}"
        )

    messages = await (
        Message.find(Message.conversation_id == conversation_id)
        .sort(+Message.created_at)
        .to_list()
    )

    data = conversation.to_dict(include_messages=True, messages=messages)
    data["client_id"] = conversation.client_id
    data["client_name"] = conversation.client_name
    data["client_phone"] = conversation.client_phone
    data["order_id"] = conversation.order_id

    negotiation = await NegotiationState.find_one(
        NegotiationState.conversation_id == conversation_id
    )
    if negotiation:
        data["negotiation"] = negotiation.to_dict()

    payment = await (
        Payment.find(Payment.conversation_id == conversation_id)
        .sort(-Payment.created_at)
        .first_or_none()
    )
    if payment:
        data["payment"] = payment.to_dict()

    return data
