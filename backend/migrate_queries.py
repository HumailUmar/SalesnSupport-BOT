"""
Second-pass migration: Convert complex SQLAlchemy queries to Beanie.
Handles select() patterns and query execution.
"""

import re
from pathlib import Path
from typing import Dict, List

def convert_simple_select_where(content: str) -> str:
    """
    Convert: result = await db.execute(select(Model).where(...))
            model = result.scalar_one_or_none()
    To: model = await Model.find_one(...)
    """
    
    # Pattern 1: select(Model).where(...) with scalar_one_or_none
    pattern1 = r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)'
    
    def replace1(match):
        model = match.group(1)
        where_clause = match.group(2)
        var_name = match.group(3)
        return f'{var_name} = await {model}.find_one({where_clause})'
    
    content = re.sub(pattern1, replace1, content, flags=re.DOTALL)
    
    # Pattern 2: select(Model).filter(...) with scalar_one_or_none
    pattern2 = r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.filter\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)'
    
    def replace2(match):
        model = match.group(1)
        filter_clause = match.group(2)
        var_name = match.group(3)
        return f'{var_name} = await {model}.find_one({filter_clause})'
    
    content = re.sub(pattern2, replace2, content, flags=re.DOTALL)
    
    return content


def convert_select_all(content: str) -> str:
    """
    Convert: result = await db.execute(select(Model).where(...))
            models = result.scalars().all()
    To: models = await Model.find(...).to_list()
    """
    
    # Pattern: select with scalars().all()
    pattern = r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)'
    
    def replace(match):
        model = match.group(1)
        where_clause = match.group(2)
        var_name = match.group(3)
        return f'{var_name} = await {model}.find({where_clause}).to_list()'
    
    content = re.sub(pattern, replace, content, flags=re.DOTALL)
    
    # Pattern with filter instead of where
    pattern2 = r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.filter\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)'
    
    def replace2(match):
        model = match.group(1)
        filter_clause = match.group(2)
        var_name = match.group(3)
        return f'{var_name} = await {model}.find({filter_clause}).to_list()'
    
    content = re.sub(pattern2, replace2, content, flags=re.DOTALL)
    
    return content


def add_missing_beanie_patterns(content: str) -> str:
    """Add common Beanie import patterns if missing."""
    
    # If file still uses old patterns, ensure it doesn't import AsyncSession
    if 'AsyncSession' in content and 'from src.models_mongo' in content:
        content = content.replace('AsyncSession', '')
        content = re.sub(r',\s*,', ',', content)  # Clean up double commas
    
    return content


def migrate_file_queries(file_path: Path) -> tuple[bool, str]:
    """Migrate complex queries in a controller file."""
    try:
        content = file_path.read_text(encoding='utf-8')
        original_content = content
        
        # Apply conversions
        content = convert_simple_select_where(content)
        content = convert_select_all(content)
        content = add_missing_beanie_patterns(content)
        
        # Clean up extra whitespace
        content = re.sub(r'\n\n\n+', '\n\n', content)
        
        if content != original_content:
            file_path.write_text(content, encoding='utf-8')
            return True, "Converted queries"
        else:
            return False, "No queries to convert"
            
    except Exception as e:
        return False, f"Error: {str(e)}"


def migrate_all_query_patterns():
    """Migrate query patterns in all controllers."""
    base_path = Path(__file__).parent / "src" / "controllers"
    
    if not base_path.exists():
        print(f"Controllers directory not found: {base_path}")
        return
    
    controller_files = list(base_path.rglob("*.py"))
    
    print(f"Processing {len(controller_files)} controller files for query conversion")
    print("=" * 80)
    
    converted_count = 0
    skipped_count = 0
    error_count = 0
    
    for file_path in controller_files:
        rel_path = file_path.relative_to(base_path)
        changed, message = migrate_file_queries(file_path)
        
        if changed:
            print(f"✅ {rel_path}: {message}")
            converted_count += 1
        elif "Error" in message:
            print(f"❌ {rel_path}: {message}")
            error_count += 1
        else:
            skipped_count += 1
    
    print("=" * 80)
    print(f"\nQuery Conversion Summary:")
    print(f"  Converted: {converted_count}")
    print(f"  Skipped: {skipped_count}")
    print(f"  Errors: {error_count}")
    print(f"  Total: {len(controller_files)}")
    print(f"\nNote: Some complex queries may still need manual review!")


if __name__ == "__main__":
    migrate_all_query_patterns()
