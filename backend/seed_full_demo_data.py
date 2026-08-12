"""
Full Demo Data Seeder for Engine Room

Seeds realistic, varied data for every Engine Room page (Dashboard, Pricing,
Negotiations, Payments, Instalments, Automation, CRM) under the REAL logged-in
tenant/account (not a throwaway demo tenant), so the data is visible in the
browser session immediately.

Idempotent: safe to re-run, uses deterministic natural keys to skip existing rows.
"""

import asyncio
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).parent))

from src.models_mongo.automation_sequence import AutomationExecution, AutomationSequence, AutomationStep
from src.models_mongo.instalment_plan import InstalmentPlan, InstalmentSchedule
from src.models_mongo.negotiation_state import NegotiationState
from src.models_mongo.payment import Payment
from src.models_mongo.pricing_rule import PricingRule
from src.models_mongo.product_config import ProductConfig
from src.models_mongo.tenant import Account, Tenant, TenantAccountJoin


TARGET_ACCOUNT_EMAIL = "moiz@gmail.com"  # the account actually logged in via the browser


async def seed():
    print("=" * 80)
    print("ENGINE ROOM — FULL DEMO DATA SEEDER")
    print("=" * 80)

    # ------------------------------------------------------------------
    # 0. Resolve the real tenant the browser session logs into
    # ------------------------------------------------------------------
    account = await Account.find_one(Account.email == TARGET_ACCOUNT_EMAIL)
    if not account:
        print(f"! Account {TARGET_ACCOUNT_EMAIL} not found — register/log in via the frontend first.")
        return

    join = await TenantAccountJoin.find_one(TenantAccountJoin.account_id == account.id)
    if not join:
        print(f"! No tenant linked to account {TARGET_ACCOUNT_EMAIL}")
        return

    tenant_id = join.tenant_id
    tenant = await Tenant.get(tenant_id)
    print(f"Seeding into tenant: {tenant.name} ({tenant_id})")

    # ------------------------------------------------------------------
    # 1. Pricing Rules
    # ------------------------------------------------------------------
    print("\n[1/6] Pricing rules...")
    pricing_rules = [
        dict(client_region="UAE", university="University of Leicester", degree="BSc",
             task_name="Business Management Assignment", opening_price=1200.0, second_offer=1000.0,
             third_offer=900.0, first_discount=800.0, second_discount=750.0, break_even_cost=700.0),
        dict(client_region="UAE", university="University of Leicester", degree="Masters",
             task_name="Research Methods Assignment", opening_price=1500.0, second_offer=1300.0,
             third_offer=1200.0, first_discount=1100.0, second_discount=1000.0, break_even_cost=900.0),
        dict(client_region="UAE", university="ARU", degree="MBA",
             task_name="Strategic Management", opening_price=2000.0, second_offer=1800.0,
             third_offer=1600.0, first_discount=1500.0, second_discount=1400.0, break_even_cost=1300.0),
        dict(client_region="UAE", university="Any University", degree="Any Degree",
             task_name="dba", opening_price=3000.0, second_offer=2600.0,
             third_offer=2300.0, first_discount=2100.0, second_discount=1900.0, break_even_cost=1700.0),
        # Matches the exact values a tester is likely to type in the Pricing calculator demo
        dict(client_region="UAE", university="xyz", degree="dba",
             task_name="dba", opening_price=2800.0, second_offer=2500.0,
             third_offer=2200.0, first_discount=2000.0, second_discount=1800.0, break_even_cost=1600.0),
        dict(client_region="UAE", university="Cardiff Metropolitan University", degree="DBA",
             task_name="DBA Thesis", opening_price=6000.0, second_offer=5400.0,
             third_offer=4900.0, first_discount=4500.0, second_discount=4200.0, break_even_cost=3800.0),
        dict(client_region="UAE", university="Any University", degree="Any Degree",
             task_name="Marketing Assignment", opening_price=900.0, second_offer=800.0,
             third_offer=700.0, first_discount=650.0, second_discount=600.0, break_even_cost=550.0),
        dict(client_region="UAE", university="Middlesex University", degree="PhD",
             task_name="PhD Dissertation Chapter", opening_price=4500.0, second_offer=4000.0,
             third_offer=3600.0, first_discount=3300.0, second_discount=3000.0, break_even_cost=2700.0),
        dict(client_region="International", university="University of Leicester", degree="BSc",
             task_name="Business Management Assignment", opening_price=1500.0, second_offer=1300.0,
             third_offer=1200.0, first_discount=1100.0, second_discount=1000.0, break_even_cost=900.0),
        dict(client_region="International", university="ARU", degree="Masters",
             task_name="Dissertation", opening_price=5000.0, second_offer=4500.0,
             third_offer=4000.0, first_discount=3800.0, second_discount=3500.0, break_even_cost=3200.0),
        dict(client_region="International", university="Any University", degree="Any Degree",
             task_name="dba", opening_price=3800.0, second_offer=3400.0,
             third_offer=3000.0, first_discount=2800.0, second_discount=2500.0, break_even_cost=2200.0),
        dict(client_region="International", university="Coventry University", degree="MBA",
             task_name="Operations Management Report", opening_price=2200.0, second_offer=2000.0,
             third_offer=1800.0, first_discount=1650.0, second_discount=1500.0, break_even_cost=1350.0),
        dict(client_region="UAE", university="ARU", degree="MBA",
             task_name="MBA Full Module Bundle", opening_price=8000.0, second_offer=7200.0,
             third_offer=6500.0, first_discount=6000.0, second_discount=5500.0, break_even_cost=5000.0,
             is_module=True),
    ]

    created = 0
    for rd in pricing_rules:
        existing = await PricingRule.find_one(
            PricingRule.tenant_id == tenant_id,
            PricingRule.client_region == rd["client_region"],
            PricingRule.university == rd.get("university"),
            PricingRule.degree == rd.get("degree"),
            PricingRule.task_name == rd["task_name"],
        )
        if existing:
            continue
        rule = PricingRule(
            tenant_id=tenant_id,
            client_region=rd["client_region"], university=rd.get("university"), degree=rd.get("degree"),
            task_name=rd["task_name"], opening_price=rd["opening_price"], second_offer=rd["second_offer"],
            third_offer=rd["third_offer"], first_discount=rd["first_discount"],
            second_discount=rd["second_discount"], break_even_cost=rd["break_even_cost"],
            currency="AED", vat_rate=0.05, transaction_fee_rate=0.04,
            is_assignment=not rd.get("is_module", False), is_semester_based=False,
            is_module=rd.get("is_module", False), is_active=True,
        )
        await rule.insert()
        created += 1
    print(f"  created {created} new / {len(pricing_rules)} total pricing rules")

    # ------------------------------------------------------------------
    # 2. Negotiations
    # ------------------------------------------------------------------
    print("\n[2/6] Negotiations...")
    now = datetime.utcnow()
    negotiations = [
        dict(conv="demo-neg-001", client="client-001", task="Business Management Assignment",
             region="UAE", university="University of Leicester", degree="BSc",
             stage=1, initial=1200, current=1200, be=700, status="active", urgent=False),
        dict(conv="demo-neg-002", client="client-002", task="Research Methods Assignment",
             region="UAE", university="University of Leicester", degree="Masters",
             stage=5, initial=1500, current=1200, be=900, status="active", urgent=True),
        dict(conv="demo-neg-003", client="client-003", task="Strategic Management",
             region="UAE", university="ARU", degree="MBA",
             stage=13, initial=2000, current=1300, be=1300, status="completed", urgent=False,
             result="agreed", agreed=1300),
        dict(conv="demo-neg-004", client="client-004", task="dba",
             region="UAE", university=None, degree=None,
             stage=8, initial=3000, current=2100, be=1700, status="active", urgent=True),
        dict(conv="demo-neg-005", client="client-005", task="DBA Thesis",
             region="UAE", university="Cardiff Metropolitan University", degree="DBA",
             stage=13, initial=6000, current=3800, be=3800, status="completed", urgent=False,
             result="agreed", agreed=3800),
        dict(conv="demo-neg-006", client="client-006", task="Business Management Assignment",
             region="International", university="University of Leicester", degree="BSc",
             stage=3, initial=1500, current=1400, be=900, status="abandoned", urgent=False,
             result="expired"),
        dict(conv="demo-neg-007", client="client-007", task="Dissertation",
             region="International", university="ARU", degree="Masters",
             stage=10, initial=5000, current=3600, be=3200, status="escalated", urgent=True,
             result="escalated"),
        dict(conv="demo-neg-008", client="client-008", task="PhD Dissertation Chapter",
             region="UAE", university="Middlesex University", degree="PhD",
             stage=2, initial=4500, current=4500, be=2700, status="active", urgent=False),
        dict(conv="demo-neg-009", client="client-002", task="Operations Management Report",
             region="International", university="Coventry University", degree="MBA",
             stage=13, initial=2200, current=1350, be=1350, status="completed", urgent=False,
             result="agreed", agreed=1350),
        dict(conv="demo-neg-010", client="client-009", task="Marketing Assignment",
             region="UAE", university=None, degree=None,
             stage=1, initial=900, current=900, be=550, status="active", urgent=False),
    ]

    created = 0
    for i, nd in enumerate(negotiations):
        existing = await NegotiationState.find_one(NegotiationState.conversation_id == nd["conv"])
        if existing:
            continue
        neg = NegotiationState(
            tenant_id=tenant_id, conversation_id=nd["conv"], client_id=nd["client"],
            current_stage=nd["stage"], max_stage=13,
            task_name=nd["task"], client_region=nd["region"], university=nd.get("university"),
            degree=nd.get("degree"), initial_price=nd["initial"], current_price=nd["current"],
            break_even_price=nd["be"], agreed_price=nd.get("agreed"),
            price_history=[{"stage": 1, "price": nd["initial"], "timestamp": now.isoformat()}],
            is_urgent=nd["urgent"], is_recurring_client=(i % 3 == 0),
            instalment_offered=(nd["stage"] >= 8), status=nd["status"],
            negotiation_result=nd.get("result"),
            created_at=now - timedelta(days=10 - i), updated_at=now - timedelta(hours=i),
            completed_at=(now - timedelta(hours=i)) if nd["status"] == "completed" else None,
        )
        await neg.insert()
        created += 1
    print(f"  created {created} new / {len(negotiations)} total negotiations")

    # ------------------------------------------------------------------
    # 3. Payments
    # ------------------------------------------------------------------
    print("\n[3/6] Payments...")
    payments = [
        dict(conv="demo-neg-003", client="client-003", provider="stripe", amount=1300, status="payment_succeeded"),
        dict(conv="demo-neg-005", client="client-005", provider="meezan", amount=3800, status="payment_succeeded"),
        dict(conv="demo-neg-009", client="client-002", provider="stripe", amount=1350, status="payment_succeeded"),
        dict(conv="demo-neg-002", client="client-002", provider="stripe", amount=1200, status="link_generated"),
        dict(conv="demo-neg-004", client="client-004", provider="meezan", amount=2100, status="payment_pending"),
        dict(conv="demo-neg-007", client="client-007", provider="stripe", amount=3600, status="payment_failed"),
        dict(conv="demo-neg-001", client="client-001", provider="stripe", amount=1200, status="pending"),
        dict(conv="demo-neg-008", client="client-008", provider="meezan", amount=4500, status="link_opened"),
        dict(conv="demo-neg-006", client="client-006", provider="stripe", amount=1400, status="expired"),
        dict(conv="demo-neg-010", client="client-009", provider="meezan", amount=900, status="payment_started"),
    ]

    created = 0
    for i, pd in enumerate(payments):
        existing = await Payment.find_one(
            Payment.conversation_id == pd["conv"], Payment.client_id == pd["client"]
        )
        if existing:
            continue
        vat = round(pd["amount"] * 0.05, 2)
        fee = round(pd["amount"] * 0.04, 2)
        total = round(pd["amount"] + vat + fee, 2)
        pay = Payment(
            tenant_id=tenant_id, conversation_id=pd["conv"], client_id=pd["client"],
            provider=pd["provider"], amount=pd["amount"], currency="AED",
            vat_amount=vat, transaction_fee_amount=fee, total_amount=total,
            payment_link=f"https://pay.example.com/{uuid4().hex[:10]}" if pd["status"] != "pending" else None,
            payment_link_id=uuid4().hex[:16] if pd["status"] != "pending" else None,
            status=pd["status"], webhook_received=(pd["status"] == "payment_succeeded"),
            created_at=now - timedelta(days=9 - i), updated_at=now - timedelta(hours=i),
            completed_at=(now - timedelta(hours=i)) if pd["status"] == "payment_succeeded" else None,
        )
        await pay.insert()
        created += 1
    print(f"  created {created} new / {len(payments)} total payments")

    # ------------------------------------------------------------------
    # 4. Instalment Plans + Schedules
    # ------------------------------------------------------------------
    print("\n[4/6] Instalment plans...")
    today = date.today()
    plans = [
        dict(conv="demo-neg-004", client="client-004", order_type="dba_thesis", plan_type="monthly",
             total=2100.0, n=5, paid=2, status="active", deadline=today + timedelta(days=120)),
        dict(conv="demo-neg-005", client="client-005", order_type="dba_thesis", plan_type="chapter_wise",
             total=3800.0, n=4, paid=4, status="completed", deadline=today - timedelta(days=10)),
        dict(conv="demo-neg-007", client="client-007", order_type="mba_dissertation", plan_type="monthly",
             total=3600.0, n=3, paid=1, status="on_hold", deadline=today + timedelta(days=60)),
        dict(conv="demo-neg-008", client="client-008", order_type="single_assignment", plan_type="split",
             total=4500.0, n=2, paid=0, status="active", deadline=today + timedelta(days=30)),
        dict(conv="demo-neg-002", client="client-002", order_type="single_assignment", plan_type="split",
             total=1200.0, n=2, paid=1, status="active", deadline=today + timedelta(days=14)),
        dict(conv="demo-neg-009", client="client-002", order_type="mba_dissertation", plan_type="monthly",
             total=1350.0, n=3, paid=3, status="completed", deadline=today - timedelta(days=5)),
    ]

    created = 0
    for i, pd in enumerate(plans):
        existing = await InstalmentPlan.find_one(
            InstalmentPlan.conversation_id == pd["conv"], InstalmentPlan.client_id == pd["client"]
        )
        if existing:
            continue
        per_instalment = round(pd["total"] / pd["n"], 2)
        paid_amount = round(per_instalment * pd["paid"], 2)
        plan = InstalmentPlan(
            tenant_id=tenant_id, conversation_id=pd["conv"], client_id=pd["client"],
            order_id=f"ORD-{1000 + i}", order_type=pd["order_type"], plan_type=pd["plan_type"],
            total_amount=pd["total"], amount_paid=paid_amount, amount_pending=round(pd["total"] - paid_amount, 2),
            total_instalments=pd["n"], instalments_paid=pd["paid"],
            order_deadline=pd["deadline"], sale_date=today - timedelta(days=30 - i), status=pd["status"],
            created_at=now - timedelta(days=30 - i), updated_at=now - timedelta(hours=i),
            completed_at=(now - timedelta(days=5)) if pd["status"] == "completed" else None,
        )
        await plan.insert()

        for k in range(pd["n"]):
            due = pd["deadline"] - timedelta(days=(pd["n"] - k) * 20)
            if k < pd["paid"]:
                sched_status, paid_date = "paid", due
            elif due < today:
                sched_status, paid_date = "overdue", None
            else:
                sched_status, paid_date = "pending", None
            schedule = InstalmentSchedule(
                plan_id=plan.id, instalment_number=k + 1, amount=per_instalment,
                due_date=due, status=sched_status, paid_date=paid_date,
                created_at=now - timedelta(days=30 - i), updated_at=now - timedelta(hours=i),
            )
            await schedule.insert()
        created += 1
    print(f"  created {created} new / {len(plans)} total instalment plans (+ schedules)")

    # ------------------------------------------------------------------
    # 5. Automation Sequences + Executions
    # ------------------------------------------------------------------
    print("\n[5/6] Automation sequences & executions...")
    sequences = [
        dict(name="Mid-Negotiation Silence Follow-up", trigger="mid_negotiation_silence",
             client_type="all", priority=5,
             description="Follow up when a client goes silent mid-negotiation."),
        dict(name="Post-Quote Silence Follow-up", trigger="post_quote_silence",
             client_type="new", priority=8,
             description="Nudge new clients who haven't responded to a quote."),
        dict(name="Payment Link Reminder (Standard)", trigger="payment_link_sent_standard",
             client_type="all", priority=10,
             description="Standard cadence reminders after a payment link is sent."),
        dict(name="Payment Link Reminder (Urgent)", trigger="payment_link_sent_urgent",
             client_type="all", priority=3,
             description="Faster cadence reminders for urgent deadlines."),
        dict(name="Missed Instalment Recovery", trigger="missed_instalment",
             client_type="recurring", priority=4,
             description="Recovery sequence for clients who missed an instalment."),
        dict(name="Post-Agreement Pre-Payment Nudge", trigger="post_agreement_silence",
             client_type="all", priority=6,
             description="Nudge clients who agreed on price but haven't paid yet."),
    ]

    seq_ids = {}
    created = 0
    for sd in sequences:
        existing = await AutomationSequence.find_one(
            AutomationSequence.tenant_id == tenant_id,
            AutomationSequence.trigger_event == sd["trigger"],
            AutomationSequence.name == sd["name"],
        )
        if existing:
            seq_ids[sd["trigger"]] = existing.id
            continue
        seq = AutomationSequence(
            tenant_id=tenant_id, name=sd["name"], trigger_event=sd["trigger"],
            client_type=sd["client_type"], is_active=True, priority=sd["priority"],
            description=sd["description"],
        )
        await seq.insert()
        seq_ids[sd["trigger"]] = seq.id

        for step_no, delay in enumerate([2, 24, 72], start=1):
            step = AutomationStep(
                sequence_id=seq.id, step_number=step_no, delay_hours=delay,
                message_template=f"Hi {{client_name}}, following up on your {{order_id}} ({step_no}/3).",
                crm_action="add_comment", crm_action_data={"comment": f"Automated follow-up step {step_no} sent"},
                is_final_step=(step_no == 3), escalate_if_no_response=(step_no == 3),
            )
            await step.insert()
        created += 1
    print(f"  created {created} new / {len(sequences)} total automation sequences (+ steps)")

    executions = [
        dict(conv="demo-neg-002", client="client-002", trigger="mid_negotiation_silence", status="active", step=1),
        dict(conv="demo-neg-004", client="client-004", trigger="mid_negotiation_silence", status="active", step=2),
        dict(conv="demo-neg-006", client="client-006", trigger="post_quote_silence", status="stopped", step=2),
        dict(conv="demo-neg-001", client="client-001", trigger="payment_link_sent_standard", status="active", step=1),
        dict(conv="demo-neg-008", client="client-008", trigger="payment_link_sent_urgent", status="active", step=1),
        dict(conv="demo-neg-007", client="client-007", trigger="missed_instalment", status="escalated", step=3),
        dict(conv="demo-neg-002b", client="client-002", trigger="missed_instalment", status="completed", step=3),
        dict(conv="demo-neg-010", client="client-009", trigger="post_agreement_silence", status="active", step=1),
        dict(conv="demo-neg-003", client="client-003", trigger="post_agreement_silence", status="completed", step=3),
        dict(conv="demo-neg-009", client="client-002", trigger="payment_link_sent_standard", status="completed", step=3),
    ]

    created = 0
    for i, ed in enumerate(executions):
        existing = await AutomationExecution.find_one(
            AutomationExecution.conversation_id == ed["conv"],
            AutomationExecution.trigger_event == ed["trigger"],
        )
        if existing:
            continue
        seq_id = seq_ids.get(ed["trigger"])
        if not seq_id:
            continue
        execn = AutomationExecution(
            tenant_id=tenant_id, sequence_id=seq_id, conversation_id=ed["conv"],
            client_id=ed["client"], trigger_event=ed["trigger"], status=ed["status"],
            current_step_number=ed["step"], next_run_at=now + timedelta(hours=4),
            completed_steps=list(range(1, ed["step"])),
            created_at=now - timedelta(days=5 - (i % 5)), updated_at=now - timedelta(hours=i),
            completed_at=(now - timedelta(hours=i)) if ed["status"] == "completed" else None,
            stopped_at=(now - timedelta(hours=i)) if ed["status"] == "stopped" else None,
            stop_reason="client_responded" if ed["status"] == "stopped" else None,
            escalated_at=(now - timedelta(hours=i)) if ed["status"] == "escalated" else None,
            escalated_to="senior_sales@example.com" if ed["status"] == "escalated" else None,
        )
        await execn.insert()
        created += 1
    print(f"  created {created} new / {len(executions)} total automation executions")

    # ------------------------------------------------------------------
    # 6. Product Config (Settings page)
    # ------------------------------------------------------------------
    print("\n[6/6] Product config (settings)...")
    existing = await ProductConfig.find_one(
        ProductConfig.tenant_id == tenant_id, ProductConfig.product_id == "academic-support"
    )
    if not existing:
        config = ProductConfig(
            tenant_id=tenant_id, product_id="academic-support",
            product_name="Academic Support Bot", currency_code="AED",
            vat_rate=0.05, transaction_fee_rate=0.04,
            negotiation_max_stages=13, negotiation_discount_validity_hours=24,
            stripe_enabled=True, meezan_enabled=True,
        )
        await config.insert()
        print("  created product config")
    else:
        print("  product config already exists")

    print("\n" + "=" * 80)
    print("DONE — demo data seeded for every Engine Room page")
    print("=" * 80)


async def main():
    from src.core.mongodb import init_mongo_db

    await init_mongo_db()
    await seed()


if __name__ == "__main__":
    asyncio.run(main())
