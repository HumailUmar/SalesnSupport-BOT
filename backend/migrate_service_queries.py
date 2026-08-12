"""
Second-pass migration for services: Convert complex queries to Beanie.
"""

import re
from pathlib import Path

def convert_service_queries(content: str) -> str:
    """Convert SQLAlchemy query patterns to Beanie in services."""
    
    # Pattern 1: self.db.execute(select(Model).where(...)) with scalar_one_or_none
    pattern1 = r'result\s*=\s*await\s+self\.db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)'
    def replace1(match):
        model, where_clause, var_name = match.groups()
        return f'{var_name} = await {model}.find_one({where_clause})'
    content = re.sub(pattern1, replace1, content, flags=re.DOTALL)
    
    # Pattern 2: self.db.execute(select(Model).filter(...)) with scalar_one_or_none
    pattern2 = r'result\s*=\s*await\s+self\.db\.execute\(\s*select\((\w+)\)\.filter\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)'
    def replace2(match):
        model, filter_clause, var_name = match.groups()
        return f'{var_name} = await {model}.find_one({filter_clause})'
    content = re.sub(pattern2, replace2, content, flags=re.DOTALL)
    
    # Pattern 3: self.db.execute(select(Model).where(...)) with scalars().all()
    pattern3 = r'result\s*=\s*await\s+self\.db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)'
    def replace3(match):
        model, where_clause, var_name = match.groups()
        return f'{var_name} = await {model}.find({where_clause}).to_list()'
    content = re.sub(pattern3, replace3, content, flags=re.DOTALL)
    
    # Pattern 4: self.db.execute(select(Model).filter(...)) with scalars().all()
    pattern4 = r'result\s*=\s*await\s+self\.db\.execute\(\s*select\((\w+)\)\.filter\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)'
    def replace4(match):
        model, filter_clause, var_name = match.groups()
        return f'{var_name} = await {model}.find({filter_clause}).to_list()'
    content = re.sub(pattern4, replace4, content, flags=re.DOTALL)
    
    # Pattern 5: Simple db.execute patterns (without self.)
    pattern5 = r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalar_one_or_none\(\)'
    def replace5(match):
        model, where_clause, var_name = match.groups()
        return f'{var_name} = await {model}.find_one({where_clause})'
    content = re.sub(pattern5, replace5, content, flags=re.DOTALL)
    
    pattern6 = r'result\s*=\s*await\s+db\.execute\(\s*select\((\w+)\)\.where\((.*?)\)\s*\)\s*\n\s*(\w+)\s*=\s*result\.scalars\(\)\.all\(\)'
    def replace6(match):
        model, where_clause, var_name = match.groups()
        return f'{var_name} = await {model}.find({where_clause}).to_list()'
    content = re.sub(pattern6, replace6, content, flags=re.DOTALL)
    
    return content


def migrate_service_file_queries(file_path: Path) -> tuple[bool, str]:
    """Migrate queries in a service file."""
    try:
        content = file_path.read_text(encoding='utf-8')
        original_content = content
        
        content = convert_service_queries(content)
        
        # Clean up extra whitespace
        content = re.sub(r'\n\n\n+', '\n\n', content)
        
        if content != original_content:
            file_path.write_text(content, encoding='utf-8')
            return True, "Converted queries"
        else:
            return False, "No queries to convert"
            
    except Exception as e:
        return False, f"Error: {str(e)}"


def migrate_all_service_queries():
    """Migrate query patterns in all services."""
    base_path = Path(__file__).parent / "src" / "services"
    
    if not base_path.exists():
        print(f"Services directory not found: {base_path}")
        return
    
    service_files = list(base_path.rglob("*.py"))
    
    print(f"Processing {len(service_files)} service files for query conversion")
    print("=" * 80)
    
    converted_count = 0
    skipped_count = 0
    error_count = 0
    
    for file_path in service_files:
        rel_path = file_path.relative_to(base_path)
        changed, message = migrate_service_file_queries(file_path)
        
        if changed:
            print(f"[OK] {rel_path}: {message}")
            converted_count += 1
        elif "Error" in message:
            print(f"[ERROR] {rel_path}: {message}")
            error_count += 1
        else:
            skipped_count += 1
    
    print("=" * 80)
    print(f"\nService Query Conversion Summary:")
    print(f"  Converted: {converted_count}")
    print(f"  Skipped: {skipped_count}")
    print(f"  Errors: {error_count}")
    print(f"  Total: {len(service_files)}")


if __name__ == "__main__":
    migrate_all_service_queries()
