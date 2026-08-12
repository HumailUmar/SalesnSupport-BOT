"""
Automated migration script for controllers: SQLAlchemy → Beanie
Migrates all controller files from PostgreSQL to MongoDB patterns.
"""

import re
from pathlib import Path

def migrate_controller_file(file_path: Path) -> tuple[bool, str]:
    """
    Migrate a single controller file from SQLAlchemy to Beanie.
    
    Returns: (changed, message)
    """
    try:
        content = file_path.read_text(encoding='utf-8')
        original_content = content
        
        # Step 1: Remove SQLAlchemy imports
        content = re.sub(
            r'from sqlalchemy import .*\n',
            '',
            content
        )
        content = re.sub(
            r'from sqlalchemy\.ext\.asyncio import AsyncSession\n',
            '',
            content
        )
        content = re.sub(
            r'from sqlalchemy\.orm import .*\n',
            '',
            content
        )
        
        # Step 2: Remove get_async_db import
        content = re.sub(
            r'from src\.core\.database import get_async_db\n',
            '',
            content
        )
        
        # Step 3: Replace model imports (src.models → src.models_mongo)
        content = re.sub(
            r'from src\.models\.',
            'from src.models_mongo.',
            content
        )
        content = re.sub(
            r'from src\.models import ',
            'from src.models_mongo import ',
            content
        )
        
        # Step 4: Remove db: AsyncSession parameters from function signatures
        # This is complex, so we'll do it carefully
        content = re.sub(
            r',\s*db:\s*AsyncSession\s*=\s*Depends\(get_async_db\)',
            '',
            content
        )
        content = re.sub(
            r'db:\s*AsyncSession\s*=\s*Depends\(get_async_db\),\s*',
            '',
            content
        )
        
        # Step 5: Replace common SQLAlchemy patterns with Beanie equivalents
        # Note: This handles simple cases. Complex queries may need manual review.
        
        # Pattern: result = await db.execute(select(Model).where(...))
        # → await Model.find(...)
        # This is complex and may not catch all cases
        
        # Pattern: db.add(obj) → await obj.insert()
        content = re.sub(
            r'db\.add\(([a-zA-Z_][a-zA-Z0-9_]*)\)',
            r'await \1.insert()',
            content
        )
        
        # Pattern: await db.commit() → (remove, Beanie auto-commits)
        content = re.sub(
            r'await db\.commit\(\)\n',
            '',
            content
        )
        
        # Pattern: await db.refresh(obj) → (remove, Beanie doesn't need this)
        content = re.sub(
            r'await db\.refresh\([a-zA-Z_][a-zA-Z0-9_]*\)\n',
            '',
            content
        )
        
        # Pattern: await db.delete(obj) → await obj.delete()
        content = re.sub(
            r'await db\.delete\(([a-zA-Z_][a-zA-Z0-9_]*)\)',
            r'await \1.delete()',
            content
        )
        
        # Pattern: await db.rollback() → (remove)
        content = re.sub(
            r'await db\.rollback\(\)\n',
            '',
            content
        )
        
        # Step 6: Clean up empty lines (more than 2 consecutive)
        content = re.sub(r'\n\n\n+', '\n\n', content)
        
        if content != original_content:
            file_path.write_text(content, encoding='utf-8')
            return True, "Migrated successfully"
        else:
            return False, "No changes needed"
            
    except Exception as e:
        return False, f"Error: {str(e)}"


def migrate_all_controllers():
    """Migrate all controller files."""
    base_path = Path(__file__).parent / "src" / "controllers"
    
    if not base_path.exists():
        print(f"Controllers directory not found: {base_path}")
        return
    
    # Find all Python files
    controller_files = list(base_path.rglob("*.py"))
    
    print(f"Found {len(controller_files)} controller files")
    print("=" * 80)
    
    migrated_count = 0
    skipped_count = 0
    error_count = 0
    
    for file_path in controller_files:
        rel_path = file_path.relative_to(base_path)
        changed, message = migrate_controller_file(file_path)
        
        if changed:
            print(f"✅ {rel_path}: {message}")
            migrated_count += 1
        elif "Error" in message:
            print(f"❌ {rel_path}: {message}")
            error_count += 1
        else:
            skipped_count += 1
    
    print("=" * 80)
    print(f"\nMigration Summary:")
    print(f"  Migrated: {migrated_count}")
    print(f"  Skipped: {skipped_count}")
    print(f"  Errors: {error_count}")
    print(f"  Total: {len(controller_files)}")
    print(f"\nNote: Complex queries may need manual review!")


if __name__ == "__main__":
    migrate_all_controllers()
