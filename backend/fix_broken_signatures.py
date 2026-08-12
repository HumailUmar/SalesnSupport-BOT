"""
Fix broken function signatures after migration.
Handles cases like: def func(x, db: , y) → def func(x, y)
"""

import re
from pathlib import Path

def fix_broken_signatures(content: str) -> str:
    """Fix broken function parameter lists."""
    
    # Pattern: db: ,  (empty type hint followed by comma)
    content = re.sub(r'db:\s*,\s*', '', content)
    
    # Pattern: db: )  (empty type hint at end)
    content = re.sub(r'db:\s*\)', ')', content)
    
    # Pattern: , db:  (trailing empty param)
    content = re.sub(r',\s*db:\s*\)', ')', content)
    
    # Remove remaining sqlalchemy inspection imports
    content = re.sub(r'from sqlalchemy\.inspection import .*\n', '', content)
    
    # Clean up multiple commas
    content = re.sub(r',\s*,+', ',', content)
    
    # Clean up (,
    content = re.sub(r'\(\s*,', '(', content)
    
    # Clean up ,)
    content = re.sub(r',\s*\)', ')', content)
    
    return content

def process_file(file_path: Path) -> bool:
    """Process a single file."""
    try:
        content = file_path.read_text(encoding='utf-8')
        original = content
        
        content = fix_broken_signatures(content)
        
        if content != original:
            file_path.write_text(content, encoding='utf-8')
            return True
        return False
    except:
        return False

def fix_all():
    """Fix all files."""
    base_path = Path(__file__).parent / "src"
    files = list(base_path.rglob("*.py"))
    
    print(f"Fixing broken signatures in {len(files)} files...")
    
    fixed = 0
    for f in files:
        if process_file(f):
            fixed += 1
    
    print(f"Fixed {fixed} files")

if __name__ == "__main__":
    fix_all()
