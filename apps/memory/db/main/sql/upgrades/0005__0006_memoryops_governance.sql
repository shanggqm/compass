-- memory/main | Feature 961 | 0005_profile_document -> 0006_memoryops_governance | PostgreSQL 17 + pgvector
BEGIN;

-- Running upgrade 0005_profile_document -> 0006_memoryops_governance

ALTER TABLE memory_items ADD hit_count bigint NOT NULL DEFAULT 0,
        ADD last_hit_at timestamptz, ADD conflict_state text NOT NULL DEFAULT 'none'
          CHECK(conflict_state IN ('none','suspected','confirmed')), ADD consolidation_run_id
          uuid;

DROP TRIGGER memory_stamp_hash ON memory_items;

CREATE TRIGGER memory_stamp_hash BEFORE INSERT OR UPDATE OF content ON
        memory_items
        FOR EACH ROW WHEN (NEW.status <> 'deleted' OR NEW.content_hash IS NULL) EXECUTE FUNCTION memory_stamp_hash();

UPDATE memory_items SET content='[PURGED]',embedding=NULL,
        evidence_snippet=NULL,entity_tags='[]' WHERE status='deleted';

CREATE TABLE memory_audit_events (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL, user_id varchar(128) NOT NULL, run_id varchar(128), memory_id uuid,
        stage text NOT NULL CHECK(stage IN ('preload','search','apply','extract','store',
        'evolve')),
        event_type varchar(64) NOT NULL, outcome text NOT NULL
          CHECK(outcome IN ('ok','skipped','degraded','rejected','error')),
        reason_code varchar(64), latency_ms integer CHECK(latency_ms >= 0),
        payload_json jsonb NOT NULL DEFAULT '{}'
        CHECK(octet_length(payload_json::text)<=2048),
        created_at timestamptz NOT NULL DEFAULT now());

GRANT SELECT, INSERT ON memory_audit_events TO compass_memory_runtime;

CREATE TABLE memory_consolidation_runs (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL, scope_level text NOT NULL, memory_type text NOT NULL,
        result_memory_id uuid NOT NULL, source_memory_ids uuid[] NOT NULL,
        source_snapshot_json jsonb NOT NULL, status text NOT NULL DEFAULT 'applied'
          CHECK(status IN ('applied','rolled_back','invalidated')),
        triggered_by varchar(128) NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), rolled_back_at timestamptz);

GRANT SELECT, INSERT, UPDATE ON memory_consolidation_runs TO compass_memory_runtime;

CREATE TABLE memory_deletion_receipts (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL, actor_user_id varchar(128) NOT NULL, receipt_code text NOT NULL UNIQUE,
        idempotency_key varchar(128) NOT NULL, target_key varchar(160) NOT NULL,
        target_scope text NOT NULL CHECK(target_scope IN ('item','run_batch')),
        scrubbed_memory_ids uuid[] NOT NULL, revoked_hash_count integer NOT NULL,
        invalidated_summary_ids uuid[] NOT NULL, zero_residue_verified boolean NOT NULL,
        probe_detail_json jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE(tenant_id,workspace_id,actor_user_id,idempotency_key));

GRANT SELECT, INSERT ON memory_deletion_receipts TO compass_memory_runtime;

CREATE TABLE memory_ops_incidents (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL, code text NOT NULL UNIQUE, severity text NOT NULL CHECK(severity IN ('P1','P2',
        'P3')),
        phase text NOT NULL DEFAULT 'pending_review' CHECK(phase IN
          ('pending_review','pending_auth','fixing','pending_verify','closed')),
        root_cause text NOT NULL DEFAULT 'unconfirmed', title text NOT NULL, detector_name text
        NOT NULL,
        ai_confidence double precision, source_run_id varchar(128), target_memory_id uuid,
        evidence_count integer NOT NULL DEFAULT 1, action_kind text NOT NULL,
        proposal_json jsonb NOT NULL DEFAULT '{}', todo_action text NOT NULL DEFAULT '',
        owner_user_id varchar(128), reviewed_by varchar(128), reviewed_at timestamptz,
        authorized_by varchar(128), authorized_at timestamptz, baseline_reproduced boolean NOT
        NULL DEFAULT false,
        candidate_passed boolean NOT NULL DEFAULT false, replay_evidence_json jsonb NOT NULL
        DEFAULT '{}',
        history_json jsonb NOT NULL DEFAULT '[]', updated_at timestamptz NOT NULL DEFAULT now(),
        created_at timestamptz NOT NULL DEFAULT now());

GRANT SELECT, INSERT, UPDATE ON memory_ops_incidents TO compass_memory_runtime;

CREATE TABLE memory_eval_runs (id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL, suite_kind text NOT NULL CHECK(suite_kind IN ('baseline_100','rolling_30d',
        'three_way','redteam')),
        version_label varchar(128) NOT NULL, mdrr_failed integer, mdrr_total integer,
        mbvg_score double precision,
        blind_distribution_json jsonb, blind_samples_json jsonb, stage_diagnostics_json jsonb,
        scorecard_json jsonb, redteam_results_json jsonb, created_at timestamptz NOT NULL DEFAULT now());

GRANT SELECT, INSERT ON memory_eval_runs TO compass_memory_runtime;

CREATE INDEX memory_mid_expiring_idx ON memory_items(tenant_id,workspace_id,valid_to) WHERE status='active' AND memory_tier='mid_term';

CREATE INDEX memory_conflict_active_idx ON memory_items(tenant_id,workspace_id,updated_at) WHERE status='active' AND conflict_state <> 'none';

CREATE INDEX memory_dormant_idx ON memory_items(tenant_id,workspace_id,created_at,last_hit_at) WHERE status='active';

CREATE INDEX memory_ws_deleted_hash_idx ON memory_items(tenant_id,workspace_id,content_hash) WHERE status='deleted' AND scope_level='workspace';

CREATE INDEX memory_audit_run_idx ON memory_audit_events(tenant_id,workspace_id,run_id,created_at);

CREATE INDEX memory_audit_time_idx ON memory_audit_events(tenant_id,workspace_id,created_at);

CREATE INDEX memory_consolidation_sources_idx ON memory_consolidation_runs USING gin(source_memory_ids);

CREATE UNIQUE INDEX memory_incidents_open_dedup_uk ON memory_ops_incidents
        (tenant_id,workspace_id,target_memory_id,detector_name) NULLS NOT DISTINCT WHERE phase
        <> 'closed';

GRANT UPDATE(embedding,evidence_snippet,hit_count,last_hit_at,conflict_state,
        consolidation_run_id) ON memory_items TO compass_memory_runtime;

UPDATE alembic_version SET version_num='0006_memoryops_governance' WHERE alembic_version.version_num = '0005_profile_document';

COMMENT ON TABLE alembic_version IS 'compass:memory/main@f2f2e68c7d02914f2164a8f23171719dec662b69f84d1c6092596fa565a18532';

COMMIT;
