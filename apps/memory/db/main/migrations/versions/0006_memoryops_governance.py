"""Memory governance, scoped audit, consolidation, deletion and evaluation records."""

from alembic import op

revision = "0006_memoryops_governance"
down_revision = "0005_profile_document"

ROLE = "compass_memory_runtime"
SCOPE = "tenant_id varchar(128) NOT NULL, workspace_id varchar(128) NOT NULL"
CREATED = "created_at timestamptz NOT NULL DEFAULT now()"
TABLES = {
    "memory_audit_events": f"""
        {SCOPE}, user_id varchar(128) NOT NULL, run_id varchar(128), memory_id uuid,
        stage text NOT NULL CHECK(stage IN ('preload','search','apply','extract','store',
        'evolve')),
        event_type varchar(64) NOT NULL, outcome text NOT NULL
          CHECK(outcome IN ('ok','skipped','degraded','rejected','error')),
        reason_code varchar(64), latency_ms integer CHECK(latency_ms >= 0),
        payload_json jsonb NOT NULL DEFAULT '{{}}'
        CHECK(octet_length(payload_json::text)<=2048),
        {CREATED}""",
    "memory_consolidation_runs": f"""
        {SCOPE}, scope_level text NOT NULL, memory_type text NOT NULL,
        result_memory_id uuid NOT NULL, source_memory_ids uuid[] NOT NULL,
        source_snapshot_json jsonb NOT NULL, status text NOT NULL DEFAULT 'applied'
          CHECK(status IN ('applied','rolled_back','invalidated')),
        triggered_by varchar(128) NOT NULL, {CREATED}, rolled_back_at timestamptz""",
    "memory_deletion_receipts": f"""
        {SCOPE}, actor_user_id varchar(128) NOT NULL, receipt_code text NOT NULL UNIQUE,
        idempotency_key varchar(128) NOT NULL, target_key varchar(160) NOT NULL,
        target_scope text NOT NULL CHECK(target_scope IN ('item','run_batch')),
        scrubbed_memory_ids uuid[] NOT NULL, revoked_hash_count integer NOT NULL,
        invalidated_summary_ids uuid[] NOT NULL, zero_residue_verified boolean NOT NULL,
        probe_detail_json jsonb NOT NULL, {CREATED},
        UNIQUE(tenant_id,workspace_id,actor_user_id,idempotency_key)""",
    "memory_ops_incidents": f"""
        {SCOPE}, code text NOT NULL UNIQUE, severity text NOT NULL CHECK(severity IN ('P1','P2',
        'P3')),
        phase text NOT NULL DEFAULT 'pending_review' CHECK(phase IN
          ('pending_review','pending_auth','fixing','pending_verify','closed')),
        root_cause text NOT NULL DEFAULT 'unconfirmed', title text NOT NULL, detector_name text
        NOT NULL,
        ai_confidence double precision, source_run_id varchar(128), target_memory_id uuid,
        evidence_count integer NOT NULL DEFAULT 1, action_kind text NOT NULL,
        proposal_json jsonb NOT NULL DEFAULT '{{}}', todo_action text NOT NULL DEFAULT '',
        owner_user_id varchar(128), reviewed_by varchar(128), reviewed_at timestamptz,
        authorized_by varchar(128), authorized_at timestamptz, baseline_reproduced boolean NOT
        NULL DEFAULT false,
        candidate_passed boolean NOT NULL DEFAULT false, replay_evidence_json jsonb NOT NULL
        DEFAULT '{{}}',
        history_json jsonb NOT NULL DEFAULT '[]', updated_at timestamptz NOT NULL DEFAULT now(),
        {CREATED}""",
    "memory_eval_runs": f"""
        {SCOPE}, suite_kind text NOT NULL CHECK(suite_kind IN ('baseline_100','rolling_30d',
        'three_way','redteam')),
        version_label varchar(128) NOT NULL, mdrr_failed integer, mdrr_total integer,
        mbvg_score double precision,
        blind_distribution_json jsonb, blind_samples_json jsonb, stage_diagnostics_json jsonb,
        scorecard_json jsonb, redteam_results_json jsonb, {CREATED}""",
}

INDEXES = {
    "memory_mid_expiring_idx": "memory_items(tenant_id,workspace_id,valid_to)"
    " WHERE status='active' AND memory_tier='mid_term'",
    "memory_conflict_active_idx": "memory_items(tenant_id,workspace_id,updated_at)"
    " WHERE status='active' AND conflict_state <> 'none'",
    "memory_dormant_idx": "memory_items(tenant_id,workspace_id,created_at,last_hit_at)"
    " WHERE status='active'",
    "memory_ws_deleted_hash_idx": "memory_items(tenant_id,workspace_id,content_hash)"
    " WHERE status='deleted' AND scope_level='workspace'",
    "memory_audit_run_idx": "memory_audit_events(tenant_id,workspace_id,run_id,created_at)",
    "memory_audit_time_idx": "memory_audit_events(tenant_id,workspace_id,created_at)",
    "memory_consolidation_sources_idx": "memory_consolidation_runs USING gin(source_memory_ids)",
}


def stamp(condition=""):
    op.execute("DROP TRIGGER memory_stamp_hash ON memory_items")
    op.execute(f"""CREATE TRIGGER memory_stamp_hash BEFORE INSERT OR UPDATE OF content ON
        memory_items
        FOR EACH ROW {condition} EXECUTE FUNCTION memory_stamp_hash()""")


def upgrade():
    op.execute("""ALTER TABLE memory_items ADD hit_count bigint NOT NULL DEFAULT 0,
        ADD last_hit_at timestamptz, ADD conflict_state text NOT NULL DEFAULT 'none'
          CHECK(conflict_state IN ('none','suspected','confirmed')), ADD consolidation_run_id
          uuid""")
    stamp("WHEN (NEW.status <> 'deleted' OR NEW.content_hash IS NULL)")
    op.execute("""UPDATE memory_items SET content='[PURGED]',embedding=NULL,
        evidence_snippet=NULL,entity_tags='[]' WHERE status='deleted'""")
    for table, columns in TABLES.items():
        op.execute(
            f"CREATE TABLE {table} (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), {columns})"
        )
        mutable = table in {"memory_consolidation_runs", "memory_ops_incidents"}
        op.execute(f"GRANT SELECT, INSERT{', UPDATE' if mutable else ''} ON {table} TO {ROLE}")
    for name, expression in INDEXES.items():
        op.execute(f"CREATE INDEX {name} ON {expression}")
    op.execute("""CREATE UNIQUE INDEX memory_incidents_open_dedup_uk ON memory_ops_incidents
        (tenant_id,workspace_id,target_memory_id,detector_name) NULLS NOT DISTINCT WHERE phase
        <> 'closed'""")
    op.execute(f"""GRANT UPDATE(embedding,evidence_snippet,hit_count,last_hit_at,conflict_state,
        consolidation_run_id) ON memory_items TO {ROLE}""")


def downgrade():
    stamp()
    for name in INDEXES:
        op.execute(f"DROP INDEX {name}")
    for table in reversed(TABLES):
        op.drop_table(table)
    op.execute(f"REVOKE UPDATE(embedding,evidence_snippet) ON memory_items FROM {ROLE}")
    op.execute("""ALTER TABLE memory_items DROP COLUMN hit_count, DROP COLUMN last_hit_at,
        DROP COLUMN conflict_state, DROP COLUMN consolidation_run_id""")
