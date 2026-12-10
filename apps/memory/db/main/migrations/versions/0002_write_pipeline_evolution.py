"""Personal write provenance, reversible versions, and per-owner extraction settings."""

from alembic import op

revision = "0002_write_pipeline_evolution"
down_revision = "0001_memory_foundation"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE memory_items
          DROP CONSTRAINT memory_items_status_check,
          ADD CHECK (status IN ('active','expired','deleted','superseded')),
          ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK (version > 0),
          ADD COLUMN superseded_by uuid REFERENCES memory_items(id),
          ADD COLUMN source_type text NOT NULL DEFAULT 'explicit'
            CHECK (source_type IN ('explicit','manual_ui','implicit_run','implicit_goal')),
          ADD COLUMN confidence double precision NOT NULL DEFAULT 1
            CHECK (confidence BETWEEN 0 AND 1),
          ADD COLUMN evidence_snippet varchar(300),
          ADD COLUMN idempotency_key varchar(128),
          ADD COLUMN content_hash varchar(32),
          ADD COLUMN invalidated_at timestamptz
    """)
    op.execute("""CREATE FUNCTION memory_content_hash(value text) RETURNS text
        LANGUAGE sql STABLE STRICT AS $$
        SELECT left(encode(sha256(convert_to(
            lower(btrim(regexp_replace(value,'[[:space:]]+', ' ', 'g'))),'UTF8')), 'hex'),32)
        $$""")
    op.execute("UPDATE memory_items SET content_hash=memory_content_hash(content)")
    op.execute("ALTER TABLE memory_items ALTER COLUMN content_hash SET NOT NULL")
    op.execute("""CREATE FUNCTION memory_stamp_hash() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN NEW.content_hash := public.memory_content_hash(NEW.content); RETURN NEW; END $$""")
    op.execute("""CREATE TRIGGER memory_stamp_hash BEFORE INSERT OR UPDATE OF content
        ON memory_items
        FOR EACH ROW EXECUTE FUNCTION memory_stamp_hash()""")
    op.execute(
        "CREATE UNIQUE INDEX memory_tenant_idempotency_uk "
        "ON memory_items (tenant_id,idempotency_key) WHERE idempotency_key IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX memory_deleted_hash_idx ON memory_items "
        "(tenant_id,workspace_id,user_id,content_hash) WHERE status='deleted'"
    )
    op.execute(
        "CREATE INDEX memory_superseded_by_idx ON memory_items (superseded_by) "
        "WHERE superseded_by IS NOT NULL"
    )
    op.execute("CREATE INDEX memory_entity_tags_gin ON memory_items USING gin (entity_tags)")
    op.execute("""
        CREATE TABLE memory_user_settings (
          tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL,
          user_id varchar(128) NOT NULL, auto_extract_enabled boolean NOT NULL DEFAULT true,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (tenant_id,workspace_id,user_id)
        )
    """)
    op.execute("""GRANT UPDATE (superseded_by, invalidated_at, content, memory_type, memory_tier,
        entity_tags, valid_to, source_type, confidence) ON memory_items
        TO compass_memory_runtime""")
    op.execute("""GRANT SELECT,INSERT,UPDATE (auto_extract_enabled,updated_at)
        ON memory_user_settings TO compass_memory_runtime""")


def downgrade() -> None:
    op.drop_table("memory_user_settings")
    op.execute("DROP TRIGGER memory_stamp_hash ON memory_items")
    op.execute("DROP FUNCTION memory_stamp_hash()")
    op.execute("DROP FUNCTION memory_content_hash(text)")
    # Keep historical versions invisible to readers on the older schema.
    op.execute("UPDATE memory_items SET status='deleted' WHERE status='superseded'")
    op.execute("""REVOKE UPDATE (content, memory_type, memory_tier, entity_tags, valid_to)
        ON memory_items FROM compass_memory_runtime""")
    op.execute("DROP INDEX memory_entity_tags_gin")
    op.execute("""ALTER TABLE memory_items DROP CONSTRAINT memory_items_status_check,
        ADD CHECK (status IN ('active','expired','deleted')), DROP COLUMN version,
        DROP COLUMN superseded_by, DROP COLUMN source_type, DROP COLUMN confidence,
        DROP COLUMN evidence_snippet, DROP COLUMN idempotency_key, DROP COLUMN content_hash,
        DROP COLUMN invalidated_at""")
