-- memory/main | Feature personal-profile | 0003_hybrid_search_indexes -> 0004_personal_profile | PostgreSQL 17 + pgvector
BEGIN;

-- Running upgrade 0003_hybrid_search_indexes -> 0004_personal_profile

ALTER TABLE memory_items DROP CONSTRAINT memory_items_check1;

ALTER TABLE memory_items ADD CONSTRAINT memory_items_check1 CHECK ((memory_tier = 'mid_term' AND valid_to IS NOT NULL
    AND memory_type IN ('business_exception','action_tracking'))
    OR (memory_tier = 'long_term' AND memory_type IN
    ('user_preference','decision_trace','analytical_heuristic','entity_alias')) OR (memory_tier='long_term' AND scope_level='user'
    AND memory_type IN ('user_name','assistant_name','user_address')
    AND length(content) <= 64 AND content !~ '[[:cntrl:]]'));

UPDATE alembic_version SET version_num='0004_personal_profile' WHERE alembic_version.version_num = '0003_hybrid_search_indexes';

COMMENT ON TABLE alembic_version IS 'compass:memory/main@9f11080669ccb1da7b0e2005d5d98a92904b97b1add3e532e4f69e64bbfac1f8';

COMMIT;

