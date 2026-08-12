import subprocess
from pathlib import Path

BASE_DIR = Path("src")
broken = []

for d in ["services", "controllers", "tasks"]:
    for f in (BASE_DIR / d).rglob("*.py"):
        r = subprocess.run(['python', '-m', 'py_compile', str(f)], capture_output=True)
        if r.returncode != 0:
            broken.append(f)

print(f"Total broken: {len(broken)}")
for f in broken[:10]:
    r = subprocess.run(['python', '-m', 'py_compile', str(f)], capture_output=True, text=True)
    print(f"{f}: {r.stderr.strip().split(chr(10))[-1]}")
