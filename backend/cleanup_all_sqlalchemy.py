"""
NUCLEAR CLEANUP - Remove ALL traces of SQLAlchemy from the codebase.
This is the absolute final pass.
"""

import re
from pathlib import Path

def clean_file(file_path: Path) -> tuple[bool, str]:
    """Remove all SQL Alchemy traces from a file."""
    try:
        content = file_path.read_text(encoding='utf-8')
        original = content
        
        # Remove ALL SQLAlchemy imports (comprehensive list)
        imports_to_remove = [
            r'from sqlalchemy import .*\n',
            r'import sqlalchemy.*\n',
            r'from sqlalchemy\.ext\.asyncio import .*\n',
            r'from sqlalchemy\.orm import .*\n',
            r'from sqlalchemy\.sql import .*\n',
            r'from sqlalchemy\.dialects import .*\n',
            r'from sqlalchemy\.engine import .*\n',
            r'from sqlalchemy\.types import .*\n',
            r'from sqlalchemy\.schema import .*\n',
            r'from src\.core\.database import get_async_db.*\n',
            r'from src\.core\.database import get_async_session_factory.*\n',
            r'from src\.core\.database import AsyncSession.*\n',
        ]
        
        for pattern in imports_to_remove:
            content = re.sub(pattern, '', content)
        
        # Update model imports
        content = re.sub(r'from src\.models\.', 'from src.models_mongo.', content)
        content = re.sub(r'from src\.models import ', 'from src.models_mongo import ', content)
        
        # Remove AsyncSession type hints that remain
        content = re.sub(r':\s*AsyncSession\s*=', '=', content)
        content = re.sub(r':\s*AsyncSession\s*\|', ':', content)
        content = re.sub(r'\|\s*AsyncSession', '', content)
        
        # Remove db parameters (ALL variations)
        db_param_patterns = [
            r',\s*db:\s*AsyncSession\s*=\s*Depends\(get_async_db\)',
            r'db:\s*AsyncSession\s*=\s*Depends\(get_async_db\),\s*',
            r',\s*db:\s*AsyncSession\s*\|*\s*None\s*=\s*None',
            r',\s*db:\s*AsyncSession',
            r'db:\s*AsyncSession,\s*',
            r',\s*db:\s*Any',  # Sometimes it gets converted to Any
        ]
        
        for pattern in db_param_patterns:
            content = re.sub(pattern, '', content)
        
        # Fix empty parameter lists
        content = re.sub(r'\(\s*,\s*', '(', content)
        content = re.sub(r',\s*\)', ')', content)
        content = re.sub(r'\(,\s*', '(', content)
        
        # Remove Depends(get_async_db) that might still be there
        content = re.sub(r'Depends\(get_async_db\),?\s*', '', content)
        
        # Clean up excessive blank lines
        content = re.sub(r'\n\n\n+', '\n\n', content)
        
        # Remove empty lines at start of file
        content = re.sub(r'^\n+', '', content)
        
        if content != original:
            file_path.write_text(content, encoding='utf-8')
            return True, "Cleaned"
        return False, "Already clean"
        
    except Exception as e:
        return False, f"Error: {e}"

def cleanup_all():
    """Clean all files."""
    base_path = Path(__file__).parent / "src"
    
    if not base_path.exists():
        print(f"Directory not found: {base_path}")
        return
    
    files = list(base_path.rglob("*.py"))
    
    print(f"Cleaning {len(files)} files...")
    print("=" * 60)
    
    cleaned = 0
    errors = 0
    
    for f in files:
        changed, msg = clean_file(f)
        if changed:
            cleaned += 1
        elif "Error" in msg:
            errors += 1
    
    print("=" * 60)
    print(f"Cleaned: {cleaned}")
    print(f"Already clean: {len(files) - cleaned - errors}")
    print(f"Errors: {errors}")
    print(f"Total: {len(files)}")

if __name__ == "__main__":
    cleanup_all()
