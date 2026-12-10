-- memory/main | Feature 962 | 0002_write_pipeline_evolution -> 0003_hybrid_search_indexes | PostgreSQL 17 + pgvector
BEGIN;

-- Running upgrade 0002_write_pipeline_evolution -> 0003_hybrid_search_indexes

LOCK TABLE memory_items IN ACCESS EXCLUSIVE MODE;

DO $$
        DECLARE populated bigint;
        BEGIN
            SELECT count(*) INTO populated FROM memory_items WHERE embedding IS NOT NULL;
            IF populated > 0 THEN
                RAISE EXCEPTION USING MESSAGE =
                    'Memory vector dimension change blocked: ' || populated || ' nonempty vectors';
            END IF;
        END $$;

ALTER TABLE memory_items ALTER COLUMN embedding TYPE vector(1024);

CREATE INDEX memory_active_embedding_hnsw ON memory_items
        USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)
        WHERE status = 'active' AND embedding IS NOT NULL;

UPDATE alembic_version SET version_num='0003_hybrid_search_indexes' WHERE alembic_version.version_num = '0002_write_pipeline_evolution';

COMMENT ON TABLE alembic_version IS 'compass:memory/main@259e7c8f9700be5dc492d5fa0ab7aac3cb75d0dbfd9e8f80a498cb82416bdec2';

COMMIT;

