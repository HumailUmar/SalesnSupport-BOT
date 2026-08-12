import re
from pathlib import Path

BASE_DIR = Path("src")
broken = Path("../broken_files.txt").read_text().splitlines() if Path("../broken_files.txt").exists() else []

for rel in broken:
    f = BASE_DIR / rel.replace('src\\', '')
    if not f.exists(): continue
    
    content = f.read_text(encoding="utf-8")
    original = content
    
    # Fix the hardcoded 4-space indent and extra ) from the botched subagent script
    # Pattern: \n    var = result
    # We want to replace it with: proper indentation (match the previous line)
    
    lines = content.splitlines(keepends=True)
    for i in range(1, len(lines)):
        # Look for "    var = result" or similar
        m = re.match(r'^    (\w+) = result\s*$', lines[i])
        if m and "result = await " in lines[i-1]:
            # Get indentation of previous line
            prev_indent = len(lines[i-1]) - len(lines[i-1].lstrip())
            lines[i] = " " * prev_indent + lines[i].lstrip()
            
            # Also fix the previous line if it has .to_list())
            lines[i-1] = lines[i-1].replace(".to_list())", ".find_one()")
            lines[i] = " " * prev_indent + f"{m.group(1)} = result\n"
            
    content = "".join(lines)
    
    # Fix try/except/pass garbage
    content = re.sub(r'(\s+)try:\n\s+except Exception:\n\s+pass\n\s+from src\.models_mongo import (\w+)', r'\1from src.models_mongo import \2', content)
    
    if content != original:
        f.write_text(content, encoding="utf-8")
        print(f"Repaired {rel}")

