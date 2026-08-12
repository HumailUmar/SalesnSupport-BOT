import sys
from pathlib import Path

BASE_DIR = Path("src")

files = [
    ("services/auth_service.py", 347),
    ("services/automation_service.py", 177),
    ("services/billing/agent_user_subscription_service.py", 56)
]

for f, ln in files:
    fp = BASE_DIR / f
    if fp.exists():
        lines = fp.read_text(encoding="utf-8").splitlines()
        start = max(0, ln - 15)
        end = min(len(lines), ln + 5)
        print(f"=== {f} : {ln} ===")
        for i in range(start, end):
            print(f"{i+1}: {lines[i]}")
        print("")
