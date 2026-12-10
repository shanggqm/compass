-- memory/main | Feature 963 | 0001_memory_foundation -> 0002_write_pipeline_evolution | PostgreSQL 17 + pgvector
BEGIN;

-- Running upgrade 0001_memory_foundation -> 0002_write_pipeline_evolution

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
          ADD COLUMN invalidated_at timestamptz;

CREATE FUNCTION memory_content_hash(value text) RETURNS text
        LANGUAGE sql STABLE STRICT AS $$
        SELECT left(encode(sha256(convert_to(
            lower(btrim(regexp_replace(value,'[[:space:]]+', ' ', 'g'))),'UTF8')), 'hex'),32)
        $$;

UPDATE memory_items SET content_hash=memory_content_hash(content);

ALTER TABLE memory_items ALTER COLUMN content_hash SET NOT NULL;

CREATE FUNCTION memory_stamp_hash() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN NEW.content_hash := public.memory_content_hash(NEW.content); RETURN NEW; END $$;

CREATE TRIGGER memory_stamp_hash BEFORE INSERT OR UPDATE OF content
        ON memory_items
        FOR EACH ROW EXECUTE FUNCTION memory_stamp_hash();

CREATE UNIQUE INDEX memory_tenant_idempotency_uk ON memory_items (tenant_id,idempotency_key) WHERE idempotency_key IS NOT NULL;

CREATE INDEX memory_deleted_hash_idx ON memory_items (tenant_id,workspace_id,user_id,content_hash) WHERE status='deleted';

CREATE INDEX memory_superseded_by_idx ON memory_items (superseded_by) WHERE superseded_by IS NOT NULL;

CREATE INDEX memory_entity_tags_gin ON memory_items USING gin (entity_tags);

CREATE TABLE memory_user_settings (
          tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL,
          user_id varchar(128) NOT NULL, auto_extract_enabled boolean NOT NULL DEFAULT true,
          updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (tenant_id,workspace_id,user_id)
        );

GRANT UPDATE (superseded_by, invalidated_at, content, memory_type, memory_tier,
        entity_tags, valid_to, source_type, confidence) ON memory_items
        TO compass_memory_runtime;

GRANT SELECT,INSERT,UPDATE (auto_extract_enabled,updated_at)
        ON memory_user_settings TO compass_memory_runtime;

UPDATE alembic_version SET version_num='0002_write_pipeline_evolution' WHERE alembic_version.version_num = '0001_memory_foundation';

COMMENT ON TABLE alembic_version IS 'compass:memory/main@d124c614bff5590f5c5e250bc690f2e37b4561fb95d62e22145f63bdbc6ff08c';

COMMIT;
