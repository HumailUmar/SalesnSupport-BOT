import sys
from pathlib import Path
import subprocess
import re

BASE_DIR = Path("src")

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
    "services/data_sources/digest/service.py",
    "services/data_sources/document_processor.py"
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

