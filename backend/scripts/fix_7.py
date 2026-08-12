import sys
from pathlib import Path
import subprocess

BASE_DIR = Path("src")

fixes = [
    ("services/agents/context_file_processor.py", "                        logger.error(f\"Error deleting file {context_file.filename}: {e}\")", "            logger.error(f\"Error deleting file {context_file.filename}: {e}\")"),
    
    ("services/agents/conversation_memory_service.py", "        result = await Message.find().to_list()\n            .order_by(Message.created_at.asc())\n            .limit(limit)\n        )", "        messages = await Message.find(Message.conversation_id == str(conversation_id)).sort(+Message.created_at).limit(limit).to_list()"),
    
    ("services/agents/creator_profile_service.py", "        result = await CreatorProfile.find().to_list())\n        return result.scalar_one_or_none()", "        return await CreatorProfile.find_one(CreatorProfile.tenant_id == str(tenant_id))"),
    
    ("services/agents/internal_tools/image_generation_tools.py", "        result = await db_session.execute(select(Agent.agent_metadata).where(Agent.id == agent_id))\n        agent_metadata: dict | # CONVERTED: Beanie single result\n    None = result", "        from src.models_mongo.agent import Agent\n        agent = await Agent.find_one(Agent.id == str(agent_id))\n        agent_metadata = agent.agent_metadata if agent else None"),
    
    ("services/agents/internal_tools/platform_tools.py", "        ).to_list()\n            .limit(1)\n        )\n    api_app = result\n        if api_app:", "        ).limit(1).to_list()\n        api_app = result[0] if result else None\n        if api_app:"),
    
    ("services/agents/internal_tools/spawn_agent_tool.py", "from uuid import UUID as _UUID\n\n        \n        from src.models_mongo.agent import Agent", "from uuid import UUID as _UUID\n\n    from src.models_mongo.agent import Agent"),
    
    ("services/agents/internal_tools/twitter_tools.py", "                                logger.info(\"Refreshed Twitter app token (OAuth app: '%s')\", oauth_app.app_name)", "                logger.info(\"Refreshed Twitter app token (OAuth app: '%s')\", oauth_app.app_name)"),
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
    "services/agents/context_file_processor.py",
    "services/agents/conversation_memory_service.py",
    "services/agents/creator_profile_service.py",
    "services/agents/internal_tools/image_generation_tools.py",
    "services/agents/internal_tools/platform_tools.py",
    "services/agents/internal_tools/spawn_agent_tool.py",
    "services/agents/internal_tools/twitter_tools.py"
]

for f in files:
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(BASE_DIR / f)], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"OK: {f}")
    else:
        print(f"ERR {f}: {r.stderr.strip().split(chr(10))[-1]}")

