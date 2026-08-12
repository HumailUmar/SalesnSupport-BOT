import subprocess
from pathlib import Path

BASE_DIR = Path("src")
broken = Path("../broken_files.txt").read_text().splitlines() if Path("../broken_files.txt").exists() else []

still_broken = []
for f in broken:
    fp = BASE_DIR / f.replace('src\\', '')
    if not fp.exists(): continue
    r = subprocess.run(['python', '-m', 'py_compile', str(fp)], capture_output=True, text=True)
    if r.returncode != 0:
        still_broken.append((str(fp), r.stderr.strip().split('\n')[-1]))

print(f"Still broken: {len(still_broken)}")
for f, e in still_broken[:15]:
    print(f"{f}: {e}")

