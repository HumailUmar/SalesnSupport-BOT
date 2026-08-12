"""
Automated migration script for services: SQLAlchemy → Beanie
Migrates all service files from PostgreSQL to MongoDB patterns.
"""

import re
from pathlib import Path

def migrate_service_file(file_path: Path) -> tuple[bool, str]:
    """
    Migrate a single service file from SQLAlchemy to Beanie.
    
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
        content = re.sub(
            r'from src\.core\.database import get_async_session_factory\n',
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
        
        # Step 4: Remove db: AsyncSession parameters from __init__ and methods
        # Class __init__ pattern
        content = re.sub(
            r'def __init__\(self,\s*db:\s*AsyncSession\s*\)',
            'def __init__(self)',
            content
        )
        content = re.sub(
            r'def __init__\(self,\s*db:\s*AsyncSession,\s*',
            'def __init__(self, ',
            content
        )
        
        # Store db in self pattern - remove it
        content = re.sub(
            r'self\.db\s*=\s*db\n',
            '',
            content
        )
        
        # Method parameters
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
        content = re.sub(
            r',\s*db:\s*AsyncSession\s*\|*\s*None\s*=\s*None',
            '',
            content
        )
        content = re.sub(
            r'db:\s*AsyncSession,\s*',
            '',
            content
        )
        content = re.sub(
            r',\s*db:\s*AsyncSession',
            '',
            content
        )
        
        # Step 5: Replace common SQLAlchemy patterns
        
        # db.add(obj) → await obj.insert()
        content = re.sub(
            r'self\.db\.add\(([a-zA-Z_][a-zA-Z0-9_]*)\)',
            r'await \1.insert()',
            content
        )
        content = re.sub(
            r'db\.add\(([a-zA-Z_][a-zA-Z0-9_]*)\)',
            r'await \1.insert()',
            content
        )
        
        # await self.db.commit() → (remove)
        content = re.sub(
            r'await self\.db\.commit\(\)\n',
            '',
            content
        )
        content = re.sub(
            r'await db\.commit\(\)\n',
            '',
            content
        )
        
        # await self.db.refresh(obj) → (remove)
        content = re.sub(
            r'await self\.db\.refresh\([a-zA-Z_][a-zA-Z0-9_]*\)\n',
            '',
            content
        )
        content = re.sub(
            r'await db\.refresh\([a-zA-Z_][a-zA-Z0-9_]*\)\n',
            '',
            content
        )
        
        # await self.db.delete(obj) → await obj.delete()
        content = re.sub(
            r'await self\.db\.delete\(([a-zA-Z_][a-zA-Z0-9_]*)\)',
            r'await \1.delete()',
            content
        )
        content = re.sub(
            r'await db\.delete\(([a-zA-Z_][a-zA-Z0-9_]*)\)',
            r'await \1.delete()',
            content
        )
        
        # await self.db.rollback() → (remove)
        content = re.sub(
            r'await self\.db\.rollback\(\)\n',
            '',
            content
        )
        content = re.sub(
            r'await db\.rollback\(\)\n',
            '',
            content
        )
        
        # Step 6: Remove self.db usage in queries (will need manual review)
        # Just flag them by leaving them as-is
        
        # Step 7: Clean up empty lines
        content = re.sub(r'\n\n\n+', '\n\n', content)
        
        # Step 8: Clean up empty __init__ methods
        content = re.sub(
            r'def __init__\(self\):\s*pass',
            'pass  # No db session needed for MongoDB',
            content
        )
        
        if content != original_content:
            file_path.write_text(content, encoding='utf-8')
            return True, "Migrated successfully"
        else:
            return False, "No changes needed"
            
    except Exception as e:
        return False, f"Error: {str(e)}"


def migrate_all_services():
    """Migrate all service files."""
    base_path = Path(__file__).parent / "src" / "services"
    
    if not base_path.exists():
        print(f"Services directory not found: {base_path}")
        return
    
    # Find all Python files
    service_files = list(base_path.rglob("*.py"))
    
    print(f"Found {len(service_files)} service files")
    print("=" * 80)
    
    migrated_count = 0
    skipped_count = 0
    error_count = 0
    
    for file_path in service_files:
        rel_path = file_path.relative_to(base_path)
        changed, message = migrate_service_file(file_path)
        
        if changed:
            print(f"[OK] {rel_path}: {message}")
            migrated_count += 1
        elif "Error" in message:
            print(f"[ERROR] {rel_path}: {message}")
            error_count += 1
        else:
            skipped_count += 1
    
    print("=" * 80)
    print(f"\nServices Migration Summary:")
    print(f"  Migrated: {migrated_count}")
    print(f"  Skipped: {skipped_count}")
    print(f"  Errors: {error_count}")
    print(f"  Total: {len(service_files)}")
    print(f"\nNote: Complex queries and self.db patterns need manual review!")


if __name__ == "__main__":
    migrate_all_services()
