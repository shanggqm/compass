-- memory/main | Feature 963 | 0000 -> 0002_write_pipeline_evolution | PostgreSQL 17 + pgvector
BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL,
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001_memory_foundation

CREATE TABLE memory_items (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id varchar(128) NOT NULL,
            workspace_id varchar(128) NOT NULL,
            user_id varchar(128) NOT NULL,
            scope_level text NOT NULL CHECK (scope_level IN ('user', 'workspace')),
            memory_tier text NOT NULL CHECK (memory_tier IN ('mid_term', 'long_term')),
            memory_type text NOT NULL,
            status text NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'expired', 'deleted')),
            content text NOT NULL CHECK (length(trim(content)) BETWEEN 1 AND 500),
            entity_tags jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(entity_tags) = 'array'
                AND jsonb_array_length(entity_tags) <= 8),
            source_run_id varchar(128),
            valid_from timestamptz NOT NULL DEFAULT now(),
            valid_to timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            embedding vector(1536),
            CHECK (valid_to IS NULL OR valid_to > valid_from),
            CHECK ((memory_tier = 'mid_term' AND valid_to IS NOT NULL
                    AND memory_type IN ('business_exception', 'action_tracking'))
                OR (memory_tier = 'long_term' AND memory_type IN
                    ('user_preference', 'decision_trace', 'analytical_heuristic', 'entity_alias')))
        );

CREATE INDEX memory_active_scope ON memory_items
        (tenant_id, workspace_id, created_at DESC, id DESC) WHERE status = 'active';

GRANT SELECT, INSERT, UPDATE(status, updated_at) ON memory_items TO compass_memory_runtime;

GRANT SELECT ON alembic_version TO compass_memory_runtime;

INSERT INTO alembic_version (version_num) VALUES ('0001_memory_foundation') RETURNING alembic_version.version_num;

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

