"""Align derived vectors with the Agent embedder and index current memories."""

from alembic import op

revision = "0003_hybrid_search_indexes"
down_revision = "0002_write_pipeline_evolution"


def require_empty_embeddings() -> None:
    # Hold the lock until commit, including the type change and index build.
    op.execute("LOCK TABLE memory_items IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        DECLARE populated bigint;
        BEGIN
            SELECT count(*) INTO populated FROM memory_items WHERE embedding IS NOT NULL;
            IF populated > 0 THEN
                RAISE EXCEPTION USING MESSAGE =
                    'Memory vector dimension change blocked: ' || populated || ' nonempty vectors';
            END IF;
        END $$
    """)


def upgrade() -> None:
    require_empty_embeddings()
    op.execute("ALTER TABLE memory_items ALTER COLUMN embedding TYPE vector(1024)")
    op.execute("""
        CREATE INDEX memory_active_embedding_hnsw ON memory_items
        USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)
        WHERE status = 'active' AND embedding IS NOT NULL
    """)


def downgrade() -> None:
    require_empty_embeddings()
    op.execute("DROP INDEX memory_active_embedding_hnsw")
    op.execute("ALTER TABLE memory_items ALTER COLUMN embedding TYPE vector(1536)")
