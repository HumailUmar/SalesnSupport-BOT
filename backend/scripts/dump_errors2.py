import sys
from pathlib import Path
import subprocess
import re

BASE_DIR = Path("src")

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
    fp = BASE_DIR / f
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(fp)], capture_output=True, text=True)
    if r.returncode != 0:
        err = r.stderr.strip()
        m = re.search(r'line (\d+)', err)
        if m:
            ln = int(m.group(1))
            lines = fp.read_text(encoding="utf-8").splitlines()
            start = max(0, ln - 4)
            end = min(len(lines), ln + 2)
            print(f"=== {f} : ERROR at line {ln} ===")
            for i in range(start, end):
                print(f"{i+1}: {repr(lines[i])}")
            print("")
        else:
            print(f"=== {f} : NO LINE INFO ===")
            print(err)

