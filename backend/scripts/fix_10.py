import sys
from pathlib import Path

BASE_DIR = Path("src")

fixes = [
    ("services/agents/chat_service.py", "                return None", "            return None"),
    ("services/agents/context_file_processor.py", "                        logger.error(f\"Error processing file {filename}: {e}\")", "            logger.error(f\"Error processing file {filename}: {e}\")"),
    ("services/agents/conversation_memory_service.py", "                        return False", "            return False"),
    ("services/agents/creator_profile_service.py", "        profile = await CreatorProfile.find_one(CreatorProfile.username == username))\n        return result.scalar_one_or_none()", "        return await CreatorProfile.find_one(CreatorProfile.username == username)"),
    ("services/agents/internal_tools/followup_tools.py", "            result = await FollowupHistory.find().to_list()\n                .order_by(FollowupHistory.sent_at.desc())\n            )\n            history = list(result.scalars().all())", "            history = await FollowupHistory.find().sort(-FollowupHistory.sent_at).to_list()"),
    ("services/agents/internal_tools/image_generation_tools.py", "    try:\n    except Exception:\n        pass\n        ", ""),
    ("services/agents/internal_tools/platform_tools.py", "        result = await OAuthApp.find().to_list()),\n                func.lower(OAuthApp.provider) == provider.lower(),\n                OAuthApp.is_active.is_(True),\n                OAuthApp.api_token.isnot(None))", "        result = await OAuthApp.find(\n                OAuthApp.provider == provider,\n                OAuthApp.is_active == True,\n                OAuthApp.api_token != None\n        ).to_list()"),
    ("services/agents/internal_tools/spawn_agent_tool.py", "    try:\n    except Exception:\n        pass\n        ", ""),
    ("services/agents/internal_tools/twitter_tools.py", "                    user_token.token_expires_at = datetime.now(UTC) + timedelta(seconds=int(refreshed[\"expires_in\"]))\n                        logger.info(\"Refreshed user Twitter token (OAuth app: '%s')\", oauth_app.app_name)", "                    user_token.token_expires_at = datetime.now(UTC) + timedelta(seconds=int(refreshed[\"expires_in\"]))\n                logger.info(\"Refreshed user Twitter token (OAuth app: '%s')\", oauth_app.app_name)")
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
    else:
        print(f"Not found: {rel}")

import subprocess
import os

print("\n--- document_tools.py ---")
doc_tools = BASE_DIR / "services/agents/internal_tools/document_tools.py"
if doc_tools.exists():
    lines = doc_tools.read_text(encoding="utf-8").splitlines()
    for i in range(30, min(55, len(lines))):
        print(f"{i+1}: {repr(lines[i])}")

