import py_compile
from pathlib import Path

BASE_DIR = Path("src")
broken = []

for d in ["services", "controllers", "tasks"]:
    for f in (BASE_DIR / d).rglob("*.py"):
        try:
            py_compile.compile(str(f), doraise=True)
        except py_compile.PyCompileError as e:
            broken.append((str(f), str(e)))

print(f"Total broken: {len(broken)}")
for f, e in broken:
    # Get just the last line of the error which contains the syntax details
    err_line = e.strip().split('\n')[-1]
    print(f"{f}: {err_line}")

with open("../broken_files.txt", "w") as out:
    for f, _ in broken:
        out.write(f"{f}\n")

