import sys
from pathlib import Path
import subprocess

BASE_DIR = Path("src")

fixes = [
    ("services/agents/creator_profile_service.py", "                        return profile", "            return profile"),
    
    ("services/agents/internal_tools/image_generation_tools.py", "    try:\n    except Exception:\n        pass\n        ", ""),
    ("services/agents/internal_tools/image_generation_tools.py", "    try:\n    except Exception:\n        pass", ""),
    
    ("services/agents/internal_tools/platform_tools.py", "        existing = await Agent.find_one(\n                Agent.tenant_id == tenant_id,\n                Agent.agent_name == agent_name_slug)\n        )\n        if existing.scalar_one_or_none():", "        existing = await Agent.find_one(\n                Agent.tenant_id == str(tenant_id),\n                Agent.agent_name == agent_name_slug)\n        if existing:"),
    
    ("services/agents/internal_tools/spawn_agent_tool.py", "from uuid import UUID as _UUID\n\n    from src.models_mongo.agent import Agent\n        from src.models_mongo.agent_sub_agent import AgentSubAgent", "from uuid import UUID as _UUID\n\n    from src.models_mongo.agent import Agent\n    from src.models_mongo.agent_sub_agent import AgentSubAgent"),
    
    ("services/agents/tool_registrations/scheduler_tools_registry.py", "        try:\n        except Exception:\n            pass", ""),
    
    ("services/agents/workflow_persistence_service.py", "                        logger.debug(f\"Workflow {execution_id} marked as started\")", "            logger.debug(f\"Workflow {execution_id} marked as started\")"),
    
    ("services/app_store/apple_app_store_connector.py", "                    result = await AppReview.find().to_list())\n                    )\n                    reviews_to_sync = list(result.scalars().all())", "                    reviews_to_sync = await AppReview.find(In(AppReview.review_id, review_ids)).to_list()"),
    
    ("services/app_store/google_play_connector.py", "                    db_result = await AppReview.find().to_list()\n                    )\n                    existing_review = db_result.scalar_one_or_none()", "                    existing_review = await AppReview.find_one(AppReview.app_store_source_id == str(self.app_store_source.id), AppReview.review_id == normalized_data['review_id'])"),
    
    ("services/app_store/review_analysis_service.py", "        result = await self.db_session.execute(stmt)\n    review = result\n\n        if not review:", "    review = await AppReview.find_one(AppReview.id == str(review_id))\n    if not review:"),
    
    ("services/app_store/review_sync_service.py", "                existing_kb = await AppReview.find_one(\n                        AppReview.app_store_source_id == source_id, AppReview.review_id == normalized_data[\"review_id\"]\n                    )\n                )\n                existing_review = existing_result.scalar_one_or_none()", "                existing_review = await AppReview.find_one(\n                        AppReview.app_store_source_id == str(source_id), AppReview.review_id == normalized_data[\"review_id\"]\n                    )"),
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

files = [
    "services/agents/creator_profile_service.py",
    "services/agents/internal_tools/image_generation_tools.py",
    "services/agents/internal_tools/platform_tools.py",
    "services/agents/internal_tools/spawn_agent_tool.py",
    "services/agents/tool_registrations/scheduler_tools_registry.py",
    "services/agents/workflow_persistence_service.py",
    "services/app_store/apple_app_store_connector.py",
    "services/app_store/google_play_connector.py",
    "services/app_store/review_analysis_service.py",
    "services/app_store/review_sync_service.py"
]

for f in files:
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(BASE_DIR / f)], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"OK: {f}")
    else:
        print(f"ERR {f}: {r.stderr.strip().split(chr(10))[-1]}")

