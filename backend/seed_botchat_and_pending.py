"""
BotChat + Pending Requests Demo Data Seeder

Complements seed_full_demo_data.py (Pricing/Negotiations/Payments/Instalments/
Automation/Settings/CRM) by seeding the two pages that script doesn't cover:
- BotChat: an Agent + a couple of Conversations with Messages
- PendingRequests: an account with status=INACTIVE awaiting admin approval

Idempotent: safe to re-run, uses deterministic natural keys to skip existing rows.
"""

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from src.models_mongo.agent import Agent
from src.models_mongo.conversation import Conversation, ConversationStatus
from src.models_mongo.message import Message, MessageRole, MessageStatus
from src.models_mongo.tenant import Account, AccountStatus, Tenant, TenantAccountJoin

TARGET_ACCOUNT_EMAIL = "moiz@gmail.com"
PENDING_ACCOUNT_EMAIL = "pending.demo@example.com"


async def seed():
    print("=" * 80)
    print("BOTCHAT + PENDING REQUESTS DEMO DATA SEEDER")
    print("=" * 80)

    account = await Account.find_one(Account.email == TARGET_ACCOUNT_EMAIL)
    if not account:
        print(f"! Account {TARGET_ACCOUNT_EMAIL} not found — seed the admin account first.")
        return

    join = await TenantAccountJoin.find_one(TenantAccountJoin.account_id == account.id)
    if not join:
        print(f"! No tenant linked to account {TARGET_ACCOUNT_EMAIL}")
        return

    tenant_id = join.tenant_id
    tenant = await Tenant.get(tenant_id)
    print(f"Seeding into tenant: {tenant.name} ({tenant_id})")

    # ------------------------------------------------------------------
    # 1. Agents
    # ------------------------------------------------------------------
    print("\n[1/2] Agents + conversations + messages...")

    agent_defs = [
        dict(
            agent_name="Sales Assistant",
            slug="sales-assistant-demo",
            description="Handles inbound sales inquiries and negotiates pricing.",
            agent_type="LLM",
            llm_config={"provider": "openai", "model": "gpt-4o-mini", "temperature": 0.7},
        ),
        dict(
            agent_name="Support Agent",
            slug="support-agent-demo",
            description="Answers client support questions and escalates when needed.",
            agent_type="LLM",
            llm_config={"provider": "openai", "model": "gpt-4o-mini", "temperature": 0.3},
        ),
    ]

    convo_samples = [
        [
            (MessageRole.USER, "Hi, I need a quote for a business management assignment."),
            (MessageRole.ASSISTANT, "Sure! Could you share the university and word count so I can prepare a quote?"),
            (MessageRole.USER, "University of Leicester, around 3000 words."),
            (MessageRole.ASSISTANT, "Got it — I can offer this at AED 1000. Would that work for you?"),
        ],
        [
            (MessageRole.USER, "Is my payment link still valid?"),
            (MessageRole.ASSISTANT, "Let me check — yes, your payment link is valid for another 18 hours."),
        ],
    ]

    created_agents = 0
    created_convos = 0
    created_msgs = 0

    for a_def, msgs in zip(agent_defs, convo_samples):
        agent = await Agent.find_one(Agent.tenant_id == tenant_id, Agent.slug == a_def["slug"])
        if not agent:
            agent = Agent(tenant_id=tenant_id, **a_def)
            await agent.insert()
            created_agents += 1

        convo = await Conversation.find_one(
            Conversation.tenant_id == tenant_id,
            Conversation.agent_id == agent.id,
        )
        if not convo:
            convo = Conversation(
                tenant_id=tenant_id,
                agent_id=agent.id,
                title=f"Chat with {agent.agent_name}",
                status=ConversationStatus.ACTIVE,
                source="web",
                client_name="Demo Client",
                message_count=len(msgs),
                last_activity_at=datetime.now(UTC),
            )
            await convo.insert()
            created_convos += 1

            base_time = datetime.now(UTC) - timedelta(minutes=len(msgs) * 2)
            for i, (role, content) in enumerate(msgs):
                msg = Message(
                    conversation_id=convo.id,
                    role=role,
                    content=content,
                    status=MessageStatus.COMPLETED,
                    position=i,
                )
                msg.created_at = base_time + timedelta(minutes=i * 2)
                await msg.insert()
                created_msgs += 1

    print(f"  created {created_agents} new agents, {created_convos} new conversations, {created_msgs} new messages")

    # ------------------------------------------------------------------
    # 2. Pending account (for PendingRequests page)
    # ------------------------------------------------------------------
    print("\n[2/2] Pending account request...")

    pending = await Account.find_one(Account.email == PENDING_ACCOUNT_EMAIL)
    if not pending:
        pending = Account(
            email=PENDING_ACCOUNT_EMAIL,
            name="Pending Demo User",
            password_hash="$2b$12$dummy.hash.not.a.real.login",
            status=AccountStatus.INACTIVE,
            interface_language="en-US",
            timezone="UTC",
            auth_provider="local",
            two_factor_enabled="false",
            is_platform_admin="false",
        )
        await pending.insert()
        print(f"  created pending account: {pending.email} (status=INACTIVE)")
    else:
        print(f"  pending account already exists: {pending.email}")

    print("\nDone.")


async def main():
    from src.core.mongodb import init_mongo_db

    await init_mongo_db()
    await seed()


if __name__ == "__main__":
    asyncio.run(main())
