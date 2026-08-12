"""
Test script for MongoDB Atlas connection and Beanie initialization.

This script validates that:
1. MongoDB Atlas connection is properly configured
2. All 132 Beanie Document models can be initialized without errors
3. Basic CRUD operations work correctly

Usage:
    python test_mongo_init.py
"""

import asyncio
import logging
import sys
from pathlib import Path

# Add src to Python path
sys.path.insert(0, str(Path(__file__).parent / "src"))

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s: %(message)s",
)


async def test_mongo_connection():
    """Test MongoDB Atlas connection and Beanie initialization."""
    print("\n" + "=" * 70)
    print("MongoDB Atlas Connection & Beanie Initialization Test")
    print("=" * 70 + "\n")

    try:
        # Step 1: Check environment variables
        print("Step 1: Checking configuration...")
        from src.config import settings

        if not settings.mongodb_uri:
            print("❌ MONGODB_URI is not set in environment variables")
            print("   Add it to your .env file — see .env.example")
            return False

        print(f"✓ MongoDB URI configured")
        print(f"✓ Database: {settings.mongodb_database}")
        print(f"✓ Max pool size: {settings.mongodb_max_pool_size}")

        # Step 2: Initialize MongoDB connection and Beanie
        print("\nStep 2: Initializing MongoDB connection...")
        from src.core.mongodb import init_mongo_db, get_mongo_database

        await init_mongo_db()
        print("✓ MongoDB connection established")
        print("✓ Beanie initialized with all document models")

        # Step 3: Verify database connectivity
        print("\nStep 3: Testing database operations...")
        database = get_mongo_database()

        # Ping the database
        await database.client.admin.command("ping")
        print("✓ Database ping successful")

        # List collections
        collections = await database.list_collection_names()
        print(f"✓ Found {len(collections)} existing collections")

        # Step 4: Test document count
        print("\nStep 4: Checking document models registry...")
        from src.models_mongo import ALL_MONGO_DOCUMENTS

        print(f"✓ {len(ALL_MONGO_DOCUMENTS)} Beanie Document models registered")

        # Print first 10 models as sample
        print("\n   Sample models (first 10):")
        for i, doc_class in enumerate(ALL_MONGO_DOCUMENTS[:10], 1):
            collection_name = getattr(
                doc_class.Settings, "name", doc_class.__name__.lower()
            )
            print(f"   {i:2d}. {doc_class.__name__:40s} → {collection_name}")

        # Step 5: Test a simple CRUD operation (optional)
        print("\nStep 5: Testing basic CRUD operations...")
        from src.models_mongo.activity_log import ActivityLog, ActivityType

        # Create a test document
        test_log = ActivityLog(
            id="test-validation-" + str(asyncio.get_event_loop().time()),
            activity_type=ActivityType.SYSTEM,
            action="test_mongo_init",
            description="MongoDB validation script",
            activity_metadata={"test": "MongoDB validation script"},
        )

        # Insert
        await test_log.insert()
        print(f"✓ Document inserted: {test_log.id}")

        # Find
        found = await ActivityLog.get(test_log.id)
        assert found is not None
        print(f"✓ Document retrieved: {found.action}")

        # Update
        if found.activity_metadata:
            found.activity_metadata["validated"] = True
        else:
            found.activity_metadata = {"validated": True}
        await found.save()
        print("✓ Document updated")

        # Delete
        await found.delete()
        print("✓ Document deleted")

        # Verify deletion
        deleted_check = await ActivityLog.get(test_log.id)
        assert deleted_check is None
        print("✓ Deletion verified")

        # Step 6: Summary
        print("\n" + "=" * 70)
        print("✅ ALL TESTS PASSED")
        print("=" * 70)
        print(f"\n✓ MongoDB Atlas connection: OK")
        print(f"✓ Beanie initialization: OK")
        print(f"✓ {len(ALL_MONGO_DOCUMENTS)} document models: OK")
        print(f"✓ CRUD operations: OK")
        print("\nMongoDB integration is ready for use!")
        print("=" * 70 + "\n")

        return True

    except Exception as e:
        print(f"\n❌ ERROR: {type(e).__name__}: {e}")
        logging.exception("MongoDB initialization test failed")
        print("\n" + "=" * 70)
        print("❌ TEST FAILED")
        print("=" * 70 + "\n")
        return False

    finally:
        # Cleanup
        try:
            from src.core.mongodb import close_mongo_db

            await close_mongo_db()
            print("✓ MongoDB connection closed")
        except Exception:
            pass


async def main():
    """Main entry point."""
    success = await test_mongo_connection()
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    asyncio.run(main())
