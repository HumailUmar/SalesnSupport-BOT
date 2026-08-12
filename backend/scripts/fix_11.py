import sys, re
from pathlib import Path

BASE_DIR = Path("src")
files = [
  "controllers/dashboard_controller.py",
  "controllers/database_connections.py",
  "controllers/oauth/apps.py",
  "controllers/oauth/tokens.py",
  "controllers/teams.py",
  "controllers/widgets.py",
  "services/app_store/review_analysis_service.py",
  "services/integrations/integration_config_service.py",
  "services/oauth/oauth_app_service.py",
  "services/slack/slack_bot_manager.py",
  "services/telegram/telegram_bot_manager.py"
]

for f in files:
    fp = BASE_DIR / f
    content = fp.read_text(encoding="utf-8")
    original = content
    
    # Fix the trailing comma issue in async def
    content = re.sub(r'async def (\w+)\(,\s*\n', r'async def \1(\n', content)
    
    # Fix the inline comment issue inside function calls
    # OAuthApp.tenant_id == None  # noqa: E711,
    content = re.sub(r'== None\s*# noqa: E711\s*,', r'== None,  # noqa: E711', content)
    content = re.sub(r'== None\s*# noqa: E711\s*\)', r'== None)  # noqa: E711', content)
    
    if content != original:
        fp.write_text(content, encoding="utf-8")
        print(f"Fixed {f}")
        
