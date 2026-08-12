import sys
from pathlib import Path
import subprocess

BASE_DIR = Path("src")

fixes = [
    ("services/app_store/google_play_connector.py", "            self.app_store_source.status = \"error\"\n                        return {\n                \"success\": False,", "            self.app_store_source.status = \"error\"\n            return {\n                \"success\": False,"),
    
    ("services/app_store/review_analysis_service.py", "    logger.info(f\"Analyzing review {review_id} (rating: {review.rating})\")\n\n        # Build analysis prompt\n        prompt = self._build_review_analysis_prompt(review)", "    logger.info(f\"Analyzing review {review_id} (rating: {review.rating})\")\n\n    # Build analysis prompt\n    prompt = self._build_review_analysis_prompt(review)"),
    
    ("services/app_store/review_sync_service.py", "        except Exception as e:\n            logger.error(f\"Error syncing source {source_id}: {e}\", exc_info=True)\n                        return {\"success\": False, \"error\": str(e)}", "        except Exception as e:\n            logger.error(f\"Error syncing source {source_id}: {e}\", exc_info=True)\n            return {\"success\": False, \"error\": str(e)}"),
    
    ("services/audit_chain_service.py", "    result = await ActivityLog.find().to_list()\n        .order_by(ActivityLog.created_at.asc())\n        .limit(limit)\n    )", "    return await ActivityLog.find().sort(+ActivityLog.created_at).limit(limit).to_list()"),
    
    ("services/auth_service.py", "        # Check if email already exists\n        result = await Account.find().to_list())\n    existing = result\n        if existing:", "        # Check if email already exists\n        existing = await Account.find_one(Account.email == email)\n        if existing:"),
    
    ("services/automation_service.py", "        if execution_id:\n            result = await AutomationExecution.find().to_list()\n            )\n            return result.scalar_one_or_none()", "        if execution_id:\n            return await AutomationExecution.find_one(AutomationExecution.id == str(execution_id))"),
    
    ("services/billing/agent_pricing_service.py", "        # Get slug for deep-link\n        profile_result = await AgentPublicProfile.find().to_list())\n        profile = profile_result.scalar_one_or_none()", "        # Get slug for deep-link\n        profile = await AgentPublicProfile.find_one(AgentPublicProfile.agent_id == str(agent_id))"),
    
    ("services/billing/agent_user_subscription_service.py", "        # Check expiry\n        if sub.expires_at and sub.expires_at < datetime.now(UTC):\n            sub.status = SubscriptionAccessStatus.EXPIRED\n                        return False", "        # Check expiry\n        if sub.expires_at and sub.expires_at < datetime.now(UTC):\n            sub.status = SubscriptionAccessStatus.EXPIRED\n            return False"),
    
    ("services/billing/credit_service.py", "        if not balance:\n            balance = CreditBalance(tenant_id=tenant_id, total_credits=0, used_credits=0, available_credits=0)\n            await balance.insert()\n                                return balance", "        if not balance:\n            balance = CreditBalance(tenant_id=str(tenant_id), total_credits=0, used_credits=0, available_credits=0)\n            await balance.insert()\n        return balance"),
    
    ("services/billing/llm_cost_service.py", "async def _persist_llm_usage(payload: dict) -> None:\n    \"\"\"Write one LLMTokenUsage row using a fresh DB session (never shares caller's session).\"\"\"\n        from src.models_mongo.llm_token_usage import LLMTokenUsage", "async def _persist_llm_usage(payload: dict) -> None:\n    \"\"\"Write one LLMTokenUsage row using a fresh DB session (never shares caller's session).\"\"\"\n    from src.models_mongo.llm_token_usage import LLMTokenUsage"),
    
    ("services/billing/plan_restriction_service.py", "    async def get_tenant_subscription(self, tenant_id: UUID) -> TenantSubscription | None:\n        \"\"\"Get the tenant's subscription record (any status)\"\"\"\n        result = await TenantSubscription.find().to_list()\n            .order_by(TenantSubscription.created_at.desc())\n        )\n        return result.scalar_one_or_none()", "    async def get_tenant_subscription(self, tenant_id: UUID) -> TenantSubscription | None:\n        \"\"\"Get the tenant's subscription record (any status)\"\"\"\n        return await TenantSubscription.find(TenantSubscription.tenant_id == str(tenant_id)).sort(-TenantSubscription.created_at).limit(1).first_or_none()"),
    
    ("services/billing/revenue_service.py", "    async def get_revenue_by_id(self, revenue_id: UUID) -> AgentRevenue | None:\n        \"\"\"Get revenue record by ID\"\"\"\n        result = await AgentRevenue.find().to_list())\n        return result.scalar_one_or_none()", "    async def get_revenue_by_id(self, revenue_id: UUID) -> AgentRevenue | None:\n        \"\"\"Get revenue record by ID\"\"\"\n        return await AgentRevenue.find_one(AgentRevenue.id == str(revenue_id))"),
    
    ("services/channel_selection_service.py", "        try:\n        except Exception:\n            pass\n        ", ""),
    ("services/channel_selection_service.py", "        try:\n        except Exception:\n            pass", ""),
    
    ("services/charts/chart_service.py", "    async def get_chart(self, chart_id: UUID, tenant_id: UUID) -> Chart | None:\n        \"\"\"Get a chart by ID.\"\"\"\n        result = await Chart.find().to_list())\n        return result.scalar_one_or_none()", "    async def get_chart(self, chart_id: UUID, tenant_id: UUID) -> Chart | None:\n        \"\"\"Get a chart by ID.\"\"\"\n        return await Chart.find_one(Chart.id == str(chart_id), Chart.tenant_id == str(tenant_id))"),
    
    ("services/company_brain/domain_service.py", "async def list_domains(tenant_id: UUID) -> list[BrainDomain]:\n    source = await BrainDomain.find_one(BrainDomain.tenant_id == tenant_id).order_by(BrainDomain.name))\n    return list(result.scalars().all())", "async def list_domains(tenant_id: UUID) -> list[BrainDomain]:\n    return await BrainDomain.find(BrainDomain.tenant_id == str(tenant_id)).sort(+BrainDomain.name).to_list()"),
    
    ("services/company_brain/query/brain_query.py", "    limit: int = 20 | None = None,", "    limit: int | None = 20,"),
    
    ("services/conversation_service.py", "        await conversation.insert()\n            logger.info(f\"Created conversation {conversation.id} for agent {agent_id}\")", "        await conversation.insert()\n        logger.info(f\"Created conversation {conversation.id} for agent {agent_id}\")"),
    
    ("services/data_analysis_service.py", "        \"\"\"\n            self.tenant_id = tenant_id\n        self.storage = get_storage_service()", "        \"\"\"\n        self.tenant_id = tenant_id\n        self.storage = get_storage_service()"),
    
    ("services/data_sources/digest/service.py", "                digest.status = DigestStatus.FAILED\n                digest.error = f\"No extractor registered for source type: {source_type}\"\n                    return digest", "                digest.status = DigestStatus.FAILED\n                digest.error = f\"No extractor registered for source type: {source_type}\"\n                return digest"),
]

for rel, old, new in fixes:
    fp = BASE_DIR / rel
    if fp.exists():
        content = fp.read_text(encoding="utf-8")
        if old in content:
            fp.write_text(content.replace(old, new), encoding="utf-8")
            print(f"Fixed {rel}")
        else:
            print(f"Old content not found in {rel} for: {repr(old)}")

# Compile test these
files = [
    "services/app_store/google_play_connector.py",
    "services/app_store/review_analysis_service.py",
    "services/app_store/review_sync_service.py",
    "services/audit_chain_service.py",
    "services/auth_service.py",
    "services/automation_service.py",
    "services/billing/agent_pricing_service.py",
    "services/billing/agent_user_subscription_service.py",
    "services/billing/credit_service.py",
    "services/billing/llm_cost_service.py",
    "services/billing/plan_restriction_service.py",
    "services/billing/revenue_service.py",
    "services/channel_selection_service.py",
    "services/charts/chart_service.py",
    "services/company_brain/domain_service.py",
    "services/company_brain/query/brain_query.py",
    "services/conversation_service.py",
    "services/data_analysis_service.py",
    "services/data_sources/digest/service.py"
]

for f in files:
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(BASE_DIR / f)], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"OK: {f}")
    else:
        print(f"ERR {f}: {r.stderr.strip().split(chr(10))[-1]}")

print("\n--- document_processor.py ---")
doc_tools = BASE_DIR / "services/data_sources/document_processor.py"
if doc_tools.exists():
    lines = doc_tools.read_text(encoding="utf-8").splitlines()
    for i in range(215, min(235, len(lines))):
        print(f"{i+1}: {repr(lines[i])}")

