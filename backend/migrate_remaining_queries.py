"""
Final pass: Convert remaining db.execute patterns to MongoDB queries.
Handles inline queries and more complex patterns.
"""

import re
from pathlib import Path
from typing import Tuple

def convert_inline_queries(content: str) -> str:
    """Convert inline db.execute patterns."""
    
    # Pattern: obj = await db.execute(select(Model).where(...)).scalar_one_or_none()
    pattern1 = r'(\w+)\s*=\s*await\s+(?:self\.)?db\.execute\(\s*select\((\w+)\)\.(?:where|filter)\((.*?)\)\s*\)\.scalar_one_or_none\(\)'
    def replace1(match):
        var_name, model, conditions = match.groups()
        return f'{var_name} = await {model}.find_one({conditions})'
    content = re.sub(pattern1, replace1, content, flags=re.DOTALL)
    
    # Pattern: objs = await db.execute(select(Model).where(...)).scalars().all()
    pattern2 = r'(\w+)\s*=\s*await\s+(?:self\.)?db\.execute\(\s*select\((\w+)\)\.(?:where|filter)\((.*?)\)\s*\)\.scalars\(\)\.all\(\)'
    def replace2(match):
        var_name, model, conditions = match.groups()
        return f'{var_name} = await {model}.find({conditions}).to_list()'
    content = re.sub(pattern2, replace2, content, flags=re.DOTALL)
    
    # Pattern: result = await db.execute(select(Model)) without where
    #          obj = result.scalar_one_or_none()
    pattern3 = r'result\s*=\s*await\s+(?:self\.)?db\.execute\(\s*select\((\w+)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)'
    def replace3(match):
        model, var_name = match.groups()
        return f'{var_name} = await {model}.find_one()'
    content = re.sub(pattern3, replace3, content, flags=re.DOTALL)
    
    # Pattern: result = await db.execute(select(Model))
    #          objs = result.scalars().all()
    pattern4 = r'result\s*=\s*await\s+(?:self\.)?db\.execute\(\s*select\((\w+)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)'
    def replace4(match):
        model, var_name = match.groups()
        return f'{var_name} = await {model}.find().to_list()'
    content = re.sub(pattern4, replace4, content, flags=re.DOTALL)
    
    # Pattern: Simple inline without variable assignment first
    pattern5 = r'await\s+(?:self\.)?db\.execute\(\s*select\((\w+)\)\.(?:where|filter)\((.*?)\)\s*\)\.scalar_one_or_none\(\)'
    def replace5(match):
        model, conditions = match.groups()
        return f'await {model}.find_one({conditions})'
    content = re.sub(pattern5, replace5, content, flags=re.DOTALL)
    
    return content

def convert_query_with_order_limit(content: str) -> str:
    """Convert queries with order_by, limit, offset."""
    
    # Pattern with order_by and limit
    pattern = r'result\s*=\s*await\s+(?:self\.)?db\.execute\(\s*select\((\w+)\)\.(?:where|filter)\((.*?)\)\.order_by\((.*?)\)\.limit\((\d+)\)(?:\.offset\((\d+)\))?\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)'
    
    def replace(match):
        model, conditions, order, limit, offset, var_name = match.groups()
        # Build MongoDB query
        query = f'{var_name} = await {model}.find({conditions})'
        # Add sort if needed
        if order:
            # This needs manual review for sort direction
            query += f'.sort("{order}")'
        query += f'.limit({limit})'
        if offset:
            query += f'.skip({offset})'
        query += '.to_list()'
        return query
    
    content = re.sub(pattern, replace, content, flags=re.DOTALL)
    
    return content

def convert_simple_conditions(content: str) -> str:
    """Convert common SQL WHERE conditions to MongoDB operators."""
    
    # Model.field == value stays the same (Beanie supports it)
    # Model.field != value → Model.field != value
    # Model.field.in_([list]) → Model.field.in_([list])
    # These work in Beanie, so just ensure the query is using MongoDB style
    
    return content

def clean_result_variables(content: str) -> str:
    """Remove unused 'result' variables after conversion."""
    
    # If result is no longer used, we can remove the line
    # But this is risky, so we'll leave it for manual cleanup
    
    return content

def migrate_file(file_path: Path) -> Tuple[bool, str]:
    """Migrate remaining patterns in a file."""
    try:
        content = file_path.read_text(encoding='utf-8')
        original_content = content
        
        # Apply conversions
        content = convert_inline_queries(content)
        content = convert_query_with_order_limit(content)
        content = convert_simple_conditions(content)
        content = clean_result_variables(content)
        
        # Clean up whitespace
        content = re.sub(r'\n\n\n+', '\n\n', content)
        
        if content != original_content:
            file_path.write_text(content, encoding='utf-8')
            
            # Check if db.execute still remains
            if 'db.execute' in content or 'self.db.execute' in content:
                return True, "Migrated (still has complex queries)"
            else:
                return True, "Fully migrated"
        else:
            return False, "No changes"
            
    except Exception as e:
        return False, f"Error: {str(e)}"

def migrate_all_remaining():
    """Migrate all remaining files."""
    base_path = Path(__file__).parent / "src"
    
    if not base_path.exists():
        print(f"Source directory not found: {base_path}")
        return
    
    # Get files that still have db.execute
    all_files = list(base_path.rglob("*.py"))
    files_with_execute = []
    
    for f in all_files:
        try:
            content = f.read_text(encoding='utf-8')
            if 'db.execute' in content or 'self.db.execute' in content:
                files_with_execute.append(f)
        except:
            pass
    
    print(f"Processing {len(files_with_execute)} files with db.execute patterns")
    print("=" * 80)
    
    fully_migrated = 0
    partially_migrated = 0
    no_changes = 0
    errors = 0
    
    for file_path in files_with_execute:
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
    print(f"\nFinal Migration Pass Summary:")
    print(f"  Fully migrated: {fully_migrated}")
    print(f"  Partially migrated: {partially_migrated}")
    print(f"  No changes: {no_changes}")
    print(f"  Errors: {errors}")
    print(f"  Total processed: {len(files_with_execute)}")

if __name__ == "__main__":
    migrate_all_remaining()
