import sys
from pathlib import Path
import subprocess

BASE_DIR = Path("src")

fixes = [
    ("services/app_store/apple_app_store_connector.py", "            self.app_store_source.status = \"error\"\n                        return {\n                \"success\": False,", "            self.app_store_source.status = \"error\"\n            return {\n                \"success\": False,"),
    
    ("services/app_store/google_play_connector.py", "                    db_result = await AppReview.find().to_list())\n                    )\n                    reviews_to_sync = list(db_result.scalars().all())", "                    reviews_to_sync = await AppReview.find(In(AppReview.review_id, review_ids)).to_list()"),
    
    ("services/app_store/review_analysis_service.py", "    if not review:\n            raise ValueError(f\"Review not found: {review_id}\")\n\n        logger.info(f\"Analyzing review {review_id} (rating: {review.rating})\")", "    if not review:\n        raise ValueError(f\"Review not found: {review_id}\")\n\n    logger.info(f\"Analyzing review {review_id} (rating: {review.rating})\")"),
    
    ("services/app_store/review_sync_service.py", "                count_result = await AppReview.find().to_list()\n                )\n                source.total_reviews_collected = len(list(count_result.scalars().all()))", "                source.total_reviews_collected = await AppReview.find(AppReview.app_store_source_id == str(source.id)).count()"),
    
    ("services/audit_chain_service.py", "    if tenant_id:\n        result = await ActivityLog.find().to_list()\n            .order_by(ActivityLog.created_at.desc())\n            .limit(1)\n        )\n    prev_entry = result", "    if tenant_id:\n        result = await ActivityLog.find(ActivityLog.tenant_id == str(tenant_id)).sort(-ActivityLog.created_at).limit(1).to_list()\n        prev_entry = result[0] if result else None"),
    
    ("services/auth_service.py", "        if is_locked:\n            raise ValueError(lock_message)\n\n        result = await Account.find().to_list())\n    account = result\n\n        if not account:", "        if is_locked:\n            raise ValueError(lock_message)\n\n        account = await Account.find_one(Account.email == email)\n\n        if not account:"),
    
    ("services/automation_service.py", "        # Find all executions with due steps\n        result = await AutomationExecution.find().to_list()\n            )\n            )\n        )\n    executions = result", "        # Find all executions with due steps\n        executions = await AutomationExecution.find(\n            AutomationExecution.status == \"in_progress\",\n            AutomationExecution.next_step_due_at <= datetime.now(UTC)\n        ).to_list()"),
    
    ("services/billing/agent_pricing_service.py", "    async def get_agent_pricing(agent_id: UUID) -> AgentPricing | None:\n        \"\"\"Get pricing configuration for an agent\"\"\"\n        result = await AgentPricing.find().to_list())\n        return result.scalar_one_or_none()", "    async def get_agent_pricing(agent_id: UUID) -> AgentPricing | None:\n        \"\"\"Get pricing configuration for an agent\"\"\"\n        return await AgentPricing.find_one(AgentPricing.agent_id == str(agent_id))"),
    
    ("services/billing/agent_user_subscription_service.py", "        stmt = select(AgentUserSubscription).where(\n            AgentUserSubscription.agent_id == agent_id,\n            AgentUserSubscription.status == SubscriptionAccessStatus.ACTIVE)\n\n        if subscriber_tenant_id is not None:\n            stmt = stmt.where(AgentUserSubscription.subscriber_tenant_id == subscriber_tenant_id)\n        elif guest_token is not None:\n            token_hash = _hash_token(guest_token)\n            stmt = stmt.where(AgentUserSubscription.guest_token_hash == token_hash)\n\n        result = await db.execute(stmt)\n    sub = result\n        if sub is None:\n            return False", "        query = [\n            AgentUserSubscription.agent_id == str(agent_id),\n            AgentUserSubscription.status == SubscriptionAccessStatus.ACTIVE\n        ]\n        if subscriber_tenant_id is not None:\n            query.append(AgentUserSubscription.subscriber_tenant_id == str(subscriber_tenant_id))\n        elif guest_token is not None:\n            token_hash = _hash_token(guest_token)\n            query.append(AgentUserSubscription.guest_token_hash == token_hash)\n\n        sub = await AgentUserSubscription.find_one(*query)\n        if sub is None:\n            return False"),
    
    ("services/billing/credit_service.py", "    async def get_balance(self, tenant_id: UUID) -> CreditBalance | None:\n        \"\"\"Get credit balance for a tenant\"\"\"\n        balance = await CreditBalance.find_one(CreditBalance.tenant_id == tenant_id))\n        return result.scalar_one_or_none()", "    async def get_balance(self, tenant_id: UUID) -> CreditBalance | None:\n        \"\"\"Get credit balance for a tenant\"\"\"\n        return await CreditBalance.find_one(CreditBalance.tenant_id == str(tenant_id))")
]

for rel, old, new in fixes:
    fp = BASE_DIR / rel
    if fp.exists():
        content = fp.read_text(encoding="utf-8")
        if old in content:
            fp.write_text(content.replace(old, new), encoding="utf-8")
            print(f"Fixed {rel}")
        else:
            print(f"Old content not found in {rel}")

files = [
    "services/app_store/apple_app_store_connector.py",
    "services/app_store/google_play_connector.py",
    "services/app_store/review_analysis_service.py",
    "services/app_store/review_sync_service.py",
    "services/audit_chain_service.py",
    "services/auth_service.py",
    "services/automation_service.py",
    "services/billing/agent_pricing_service.py",
    "services/billing/agent_user_subscription_service.py",
    "services/billing/credit_service.py"
]

for f in files:
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(BASE_DIR / f)], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"OK: {f}")
    else:
        print(f"ERR {f}: {r.stderr.strip().split(chr(10))[-1]}")

