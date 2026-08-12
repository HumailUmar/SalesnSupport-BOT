"""Test password hashing and verification."""
import asyncio
from sqlalchemy import select
from src.core.database import get_db
from src.models.tenant import Account
from src.services.auth_service import AuthService

async def test_password():
    """Test password for the test user."""
    email = "testuser@example.com"
    password = "K9#mPx7$Qz2!Wn4@Yr8"
    
    print(f"Testing authentication for: {email}")
    print(f"Password: {password}")
    
    db_gen = get_db()
    db = await anext(db_gen)
    
    try:
            # Get the account
            result = await db.execute(select(Account).filter_by(email=email))
            account = result.scalar_one_or_none()
            
            if not account:
                print(f"ERROR: Account not found!")
                return
            
            print(f"\nAccount found:")
            print(f"  ID: {account.id}")
            print(f"  Email: {account.email}")
            print(f"  Status: {account.status}")
            print(f"  Has password_hash: {account.password_hash is not None}")
            
            if account.password_hash:
                print(f"  Password hash (first 50 chars): {account.password_hash[:50]}...")
                
                # Try to verify
                is_valid = AuthService.verify_password(password, account.password_hash)
                print(f"\nPassword verification: {is_valid}")
                
                if not is_valid:
                    # Test hashing a new password
                    test_hash = AuthService.hash_password(password)
                    print(f"\nTest hash (first 50 chars): {test_hash[:50]}...")
                    test_verify = AuthService.verify_password(password, test_hash)
                    print(f"Test verification: {test_verify}")
            
            # Try authenticate method
            print(f"\nTrying AuthService.authenticate...")
            try:
                auth_result = await AuthService.authenticate(db, email, password)
                if auth_result:
                    print(f"SUCCESS: Authentication successful!")
                    print(f"  Authenticated account: {auth_result.email}")
                else:
                    print(f"FAILED: Authentication returned None")
            except ValueError as e:
                print(f"ERROR: {e}")
                
    except Exception as e:
        print(f"ERROR: {e}")
        import traceback
        traceback.print_exc()
    finally:
        await db_gen.aclose()

if __name__ == "__main__":
    asyncio.run(test_password())
