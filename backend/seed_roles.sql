-- Seed system roles
-- Check if roles already exist
DO $$
DECLARE
    role_count INT;
BEGIN
    SELECT COUNT(*) INTO role_count FROM roles WHERE is_system = true;
    
    IF role_count = 0 THEN
        -- Insert system roles
        INSERT INTO roles (id, name, description, is_system, is_default, tenant_id, created_at, updated_at)
        VALUES
            (gen_random_uuid(), 'owner', 'Full system access - tenant owner', true, false, NULL, NOW(), NOW()),
            (gen_random_uuid(), 'admin', 'Administrative access', true, false, NULL, NOW(), NOW()),
            (gen_random_uuid(), 'member', 'Standard member access', true, true, NULL, NOW(), NOW()),
            (gen_random_uuid(), 'viewer', 'Read-only access', true, false, NULL, NOW(), NOW());
        
        RAISE NOTICE 'System roles seeded successfully';
    ELSE
        RAISE NOTICE 'System roles already exist (% roles found)', role_count;
    END IF;
END $$;

-- Verify
SELECT name, description, is_system, is_default 
FROM roles 
WHERE is_system = true 
ORDER BY name;
