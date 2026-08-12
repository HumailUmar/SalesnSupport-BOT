import sys
from pathlib import Path

BASE_DIR = Path("src")

sql_files = []
for d in ["services", "controllers", "tasks"]:
    for f in (BASE_DIR / d).rglob("*.py"):
        content = f.read_text(encoding="utf-8", errors="ignore")
        if "db.execute" in content or "AsyncSession" in content or "sqlalchemy" in content:
            sql_files.append(str(f.relative_to(BASE_DIR)).replace('\\', '/'))

print(f"Total SQL files remaining: {len(sql_files)}")
with open("sql_files_to_migrate.txt", "w") as f:
    for sf in sql_files:
        f.write(sf + "\n")
        
