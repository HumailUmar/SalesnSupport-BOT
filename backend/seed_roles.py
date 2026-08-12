"""
Seed system roles into the database.
Run this script after migrations to create the required system roles.
"""
import sys
import os
import asyncio

# Add parent directory to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.models_mongo.role import Role

SYSTEM_ROLES = [
    {
        "name": "owner",
        "description": "Full system access - tenant owner",
        "is_system": True,
        "is_default": False,
        "tenant_id": None,
    },
    {
        "name": "admin",
        "description": "Administrative access",
        "is_system": True,
        "is_default": False,
        "tenant_id": None,
    },
    {
        "name": "member",
        "description": "Standard member access",
        "is_system": True,
        "is_default": True,
        "tenant_id": None,
    },
    {
        "name": "viewer",
        "description": "Read-only access",
        "is_system": True,
        "is_default": False,
        "tenant_id": None,
    },
]


async def seed_roles():
    """Seed system roles into the database."""
    try:
        count = await Role.find(Role.is_system == True).count()  # noqa: E712

        if count > 0:
            print(f"✓ System roles already exist ({count} roles found)")
            return

        print("Seeding system roles...")

        for role in SYSTEM_ROLES:
            await Role(**role).insert()
            print(f"  ✓ Created role: {role['name']}")

        print("\n✓ System roles seeded successfully!")

        # Verify
        seeded_roles = await Role.find(Role.is_system == True).sort("name").to_list()  # noqa: E712
        print(f"\nSystem roles in database: {', '.join(r.name for r in seeded_roles)}")

    except Exception as e:
        print(f"✗ Error seeding roles: {e}")
        raise


if __name__ == "__main__":
    print("=== Seeding System Roles ===\n")

    async def main():
        from src.core.mongodb import init_mongo_db

        await init_mongo_db()
        await seed_roles()

    asyncio.run(main())
    print("\nDone!")
