import sys, re, subprocess, tempfile
from pathlib import Path

BASE_DIR = Path("src")

def get_error(content):
    with tempfile.NamedTemporaryFile(suffix=".py", mode="w", encoding="utf-8", delete=False) as f:
        f.write(content)
        f_name = f.name
    
    r = subprocess.run([sys.executable, '-m', 'py_compile', f_name], capture_output=True, text=True)
    Path(f_name).unlink()
    
    if r.returncode == 0:
        return None, None
    
    err = r.stderr.strip()
    m = re.search(r'line (\d+)', err)
    if m:
        return int(m.group(1)), err.split('\n')[-1]
    return None, err.split('\n')[-1]

def fix_content(content):
    lines = content.splitlines(keepends=True)
    iters = 0
    while iters < 50:
        line_no, msg = get_error(''.join(lines))
        if not line_no:
            if msg is None:
                return ''.join(lines), True # fixed
            return ''.join(lines), False # couldn't parse line no
        
        idx = line_no - 1
        if "unmatched ')'" in msg or "invalid syntax" in msg or "was never closed" in msg:
            stripped = lines[idx].strip()
            if stripped in (')', '),', ');', '])'):
                lines[idx] = ''
            elif stripped.endswith(')'):
                lines[idx] = lines[idx].rstrip()[:-1] + '\n'
            elif stripped.endswith('),'):
                lines[idx] = lines[idx].rstrip()[:-2] + ',\n'
            elif ".to_list())" in lines[idx]:
                lines[idx] = lines[idx].replace(".to_list())", ".to_list()")
            elif "None = result" in lines[idx] or "sub = result" in lines[idx]:
                lines[idx] = ''
            elif "was never closed" in msg:
                lines[idx] = lines[idx].rstrip() + ')\n'
            else:
                lines[idx] = lines[idx].replace(')', '', 1)
        
        elif "unexpected indent" in msg or "unindent does not match" in msg:
            p_indent = len(lines[idx]) - len(lines[idx].lstrip())
            expected = 0
            # Look up for a valid block
            for j in range(idx - 1, -1, -1):
                prev = lines[j]
                if prev.strip() and not prev.strip().startswith('#'):
                    prev_indent = len(prev) - len(prev.lstrip())
                    if prev_indent < p_indent:
                        expected = prev_indent
                        if prev.strip().endswith(':'):
                            expected += 4
                        break
            lines[idx] = ' ' * expected + lines[idx].lstrip()
            
        elif "expected an indented block" in msg:
            expected = len(lines[idx-1]) - len(lines[idx-1].lstrip()) + 4
            lines.insert(idx, ' ' * expected + 'pass\n')
            
        iters += 1
    
    return ''.join(lines), False

def process_file(rel):
    fp = BASE_DIR / rel
    if not fp.exists(): return
    content = fp.read_text(encoding="utf-8")
    original = content
    new_content, success = fix_content(content)
    if new_content != original:
        fp.write_text(new_content, encoding="utf-8")
    print(f"{'OK' if success else 'FAIL'}: {rel}")

broken = Path("../broken_files.txt").read_text().splitlines() if Path("../broken_files.txt").exists() else []
if not broken:
    # Just run on everything in src/services, src/controllers, src/tasks
    for d in ["services", "controllers", "tasks"]:
        for f in (BASE_DIR / d).rglob("*.py"):
            r = subprocess.run([sys.executable, '-m', 'py_compile', str(f)], capture_output=True)
            if r.returncode != 0:
                process_file(f.relative_to(BASE_DIR))
else:
    for f in broken:
        process_file(f)

