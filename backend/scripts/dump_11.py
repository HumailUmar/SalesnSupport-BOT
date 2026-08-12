import sys, re, subprocess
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
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(BASE_DIR / f)], capture_output=True, text=True)
    if r.returncode != 0:
        err = r.stderr.strip()
        m = re.search(r'line (\d+)', err)
        line_no = int(m.group(1)) if m else '?'
        print(f"--- {f} : Line {line_no} ---")
        print(err.split('\n')[-1])
        if line_no != '?':
            lines = (BASE_DIR / f).read_text(encoding="utf-8").splitlines()
            start = max(0, line_no - 4)
            end = min(len(lines), line_no + 1)
            for i in range(start, end):
                print(f"{i+1}: {repr(lines[i])}")
        print("")
