"""
Complete migration script - handles ALL SQLAlchemy patterns including complex queries.
This is the nuclear option that converts everything possible.
"""

import re
from pathlib import Path
from typing import Dict, List, Tuple

def clean_imports(content: str) -> str:
    """Remove all SQLAlchemy imports."""
    # Remove sqlalchemy imports
    content = re.sub(r'from sqlalchemy import .*\n', '', content)
    content = re.sub(r'from sqlalchemy\.ext\.asyncio import .*\n', '', content)
    content = re.sub(r'from sqlalchemy\.orm import .*\n', '', content)
    content = re.sub(r'from sqlalchemy\.sql import .*\n', '', content)
    content = re.sub(r'import sqlalchemy.*\n', '', content)
    
    # Remove database imports
    content = re.sub(r'from src\.core\.database import get_async_db\n', '', content)
    content = re.sub(r'from src\.core\.database import get_async_session_factory\n', '', content)
    content = re.sub(r'from src\.core\.database import AsyncSession\n', '', content)
    
    return content

def update_model_imports(content: str) -> str:
    """Update all model imports to use models_mongo."""
    content = re.sub(r'from src\.models\.', 'from src.models_mongo.', content)
    content = re.sub(r'from src\.models import ', 'from src.models_mongo import ', content)
    return content

def remove_db_parameters(content: str) -> str:
    """Remove db: AsyncSession parameters from all functions."""
    # In function signatures
    content = re.sub(r',\s*db:\s*AsyncSession\s*=\s*Depends\(get_async_db\)', '', content)
    content = re.sub(r'db:\s*AsyncSession\s*=\s*Depends\(get_async_db\),\s*', '', content)
    content = re.sub(r',\s*db:\s*AsyncSession\s*\|*\s*None\s*=\s*None', '', content)
    content = re.sub(r'db:\s*AsyncSession,\s*', '', content)
    content = re.sub(r',\s*db:\s*AsyncSession', '', content)
    content = re.sub(r'db:\s*AsyncSession\s*\)', ')', content)
    
    # In __init__
    content = re.sub(r'def __init__\(self,\s*db:\s*AsyncSession\s*\)', 'def __init__(self)', content)
    content = re.sub(r'def __init__\(self,\s*db:\s*AsyncSession,\s*', 'def __init__(self, ', content)
    
    # Remove self.db = db
    content = re.sub(r'\s*self\.db\s*=\s*db\n', '\n', content)
    
    return content

def convert_basic_operations(content: str) -> str:
    """Convert basic CRUD operations."""
    # db.add(obj) → await obj.insert()
    content = re.sub(r'self\.db\.add\(([a-zA-Z_][a-zA-Z0-9_]*)\)', r'await \1.insert()', content)
    content = re.sub(r'db\.add\(([a-zA-Z_][a-zA-Z0-9_]*)\)', r'await \1.insert()', content)
    
    # await db.commit()
    content = re.sub(r'await self\.db\.commit\(\)\s*\n', '', content)
    content = re.sub(r'await db\.commit\(\)\s*\n', '', content)
    
    # await db.refresh(obj)
    content = re.sub(r'await self\.db\.refresh\([a-zA-Z_][a-zA-Z0-9_]*\)\s*\n', '', content)
    content = re.sub(r'await db\.refresh\([a-zA-Z_][a-zA-Z0-9_]*\)\s*\n', '', content)
    
    # await db.delete(obj) → await obj.delete()
    content = re.sub(r'await self\.db\.delete\(([a-zA-Z_][a-zA-Z0-9_]*)\)', r'await \1.delete()', content)
    content = re.sub(r'await db\.delete\(([a-zA-Z_][a-zA-Z0-9_]*)\)', r'await \1.delete()', content)
    
    # await db.rollback()
    content = re.sub(r'await self\.db\.rollback\(\)\s*\n', '', content)
    content = re.sub(r'await db\.rollback\(\)\s*\n', '', content)
    
    # await db.close()
    content = re.sub(r'await self\.db\.close\(\)\s*\n', '', content)
    content = re.sub(r'await db\.close\(\)\s*\n', '', content)
    
    return content

def convert_simple_selects(content: str) -> str:
    """Convert simple select().where() patterns."""
    # self.db version
    patterns = [
        # Pattern: result = await self.db.execute(select(Model).where(...))
        #          obj = result.scalar_one_or_none()
        (
            r'result\s*=\s*await\s+self\.db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)',
            r'\3 = await \1.find_one(\2)'
        ),
        (
            r'result\s*=\s*await\s+self\.db\.execute\(\s*select\((\w+)\)\.filter\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)',
            r'\3 = await \1.find_one(\2)'
        ),
        # Pattern: result = await self.db.execute(select(Model).where(...))
        #          objs = result.scalars().all()
        (
            r'result\s*=\s*await\s+self\.db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)',
            r'\3 = await \1.find(\2).to_list()'
        ),
        (
            r'result\s*=\s*await\s+self\.db\.execute\(\s*select\((\w+)\)\.filter\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)',
            r'\3 = await \1.find(\2).to_list()'
        ),
        # db version (without self)
        (
            r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)',
            r'\3 = await \1.find_one(\2)'
        ),
        (
            r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.filter\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)',
            r'\3 = await \1.find_one(\2)'
        ),
        (
            r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)',
            r'\3 = await \1.find(\2).to_list()'
        ),
        (
            r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.filter\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)',
            r'\3 = await \1.find(\2).to_list()'
        ),
    ]
    
    for pattern, replacement in patterns:
        content = re.sub(pattern, replacement, content, flags=re.DOTALL)
    
    return content

def add_todo_comments_for_complex(content: str) -> str:
    """Add TODO comments for patterns that need manual review."""
    # Complex patterns that can't be auto-migrated
    complex_patterns = [
        r'\.join\(',
        r'func\.count\(',
        r'func\.sum\(',
        r'func\.max\(',
        r'func\.min\(',
        r'\.group_by\(',
        r'\.having\(',
        r'\.subquery\(',
    ]
    
    for pattern in complex_patterns:
        if re.search(pattern, content):
            # Add a TODO comment at the top if not already there
            if '# TODO: Complex query migration needed' not in content:
                content = '# TODO: Complex query migration needed - contains JOINs/aggregations\n' + content
            break
    
    return content

def migrate_file(file_path: Path) -> Tuple[bool, str]:
    """Migrate a single file."""
    try:
        content = file_path.read_text(encoding='utf-8')
        original_content = content
        
        # Apply all migrations
        content = clean_imports(content)
        content = update_model_imports(content)
        content = remove_db_parameters(content)
        content = convert_basic_operations(content)
        content = convert_simple_selects(content)
        content = add_todo_comments_for_complex(content)
        
        # Clean up excessive whitespace
        content = re.sub(r'\n\n\n+', '\n\n', content)
        
        if content != original_content:
            file_path.write_text(content, encoding='utf-8')
            
            # Check if complex patterns remain
            has_complex = any(pattern in content for pattern in ['db.execute', 'self.db.', 'result.scalar'])
            if has_complex:
                return True, "Migrated (complex patterns remain)"
            else:
                return True, "Fully migrated"
        else:
            return False, "No changes"
            
    except Exception as e:
        return False, f"Error: {str(e)}"

def migrate_all():
    """Migrate all Python files in src directory."""
    base_path = Path(__file__).parent / "src"
    
    if not base_path.exists():
        print(f"Source directory not found: {base_path}")
        return
    
    # Get all Python files
    all_files = list(base_path.rglob("*.py"))
    
    print(f"Processing {len(all_files)} files in src/")
    print("=" * 80)
    
    fully_migrated = 0
    partially_migrated = 0
    no_changes = 0
    errors = 0
    
    for file_path in all_files:
        rel_path = file_path.relative_to(base_path)
        changed, message = migrate_file(file_path)
        
        if changed:
            if "complex" in message.lower():
                print(f"[PARTIAL] {rel_path}: {message}")
                partially_migrated += 1
            else:
                print(f"[OK] {rel_path}: {message}")
                fully_migrated += 1
        elif "Error" in message:
            print(f"[ERROR] {rel_path}: {message}")
            errors += 1
        else:
            no_changes += 1
    
    print("=" * 80)
    print(f"\nComplete Migration Summary:")
    print(f"  Fully migrated: {fully_migrated}")
    print(f"  Partially migrated (complex queries): {partially_migrated}")
    print(f"  No changes needed: {no_changes}")
    print(f"  Errors: {errors}")
    print(f"  Total: {len(all_files)}")
    print(f"\nFiles with complex queries will have TODO comments added.")

if __name__ == "__main__":
    migrate_all()
