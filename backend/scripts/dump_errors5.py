import sys, re, subprocess
from pathlib import Path

BASE_DIR = Path("src")
broken = Path("../broken_files.txt").read_text().splitlines() if Path("../broken_files.txt").exists() else []

for f in broken[:20]: # show first 20 errors
    r = subprocess.run([sys.executable, '-m', 'py_compile', f], capture_output=True, text=True)
    if r.returncode != 0:
        err = r.stderr.strip()
        m = re.search(r'line (\d+)', err)
        line_no = int(m.group(1)) if m else '?'
        print(f"--- {f} : Line {line_no} ---")
        print(err.split('\n')[-1])
        if line_no != '?':
            lines = Path(f).read_text(encoding="utf-8").splitlines()
            start = max(0, line_no - 4)
            end = min(len(lines), line_no + 1)
            for i in range(start, end):
                print(f"{i+1}: {repr(lines[i])}")
        print("")
