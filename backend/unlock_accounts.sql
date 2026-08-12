-- Unlock all locked accounts and reset failed login attempts
UPDATE accounts 
SET 
    is_locked = false,
    failed_login_attempts = 0,
    locked_until = NULL,
    updated_at = NOW()
WHERE is_locked = true OR failed_login_attempts > 0;

-- Show all accounts
SELECT 
    email,
    is_active,
    is_locked,
    failed_login_attempts,
    locked_until,
    is_verified
FROM accounts
ORDER BY created_at DESC;
