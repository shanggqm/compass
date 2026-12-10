-- memory/main | Feature profile-document | 0004_personal_profile -> 0005_profile_document | PostgreSQL 17 + pgvector
BEGIN;

-- Running upgrade 0004_personal_profile -> 0005_profile_document

ALTER TABLE memory_items DROP CONSTRAINT memory_items_check1;

ALTER TABLE memory_items ADD CONSTRAINT memory_items_check1 CHECK ((memory_tier = 'mid_term' AND valid_to IS NOT NULL
    AND memory_type IN ('business_exception', 'action_tracking'))
    OR (memory_tier = 'long_term' AND memory_type IN
    ('user_preference', 'decision_trace', 'analytical_heuristic', 'entity_alias')) OR (memory_tier='long_term' AND scope_level='user'
    AND memory_type IN ('user_name','assistant_name','user_address')
    AND length(content) <= 64 AND content !~ '[[:cntrl:]]') OR (memory_tier='long_term' AND scope_level='user' AND memory_type='personal_profile'
    AND valid_to IS NULL));

UPDATE memory_items SET memory_type='user_preference', embedding=NULL,
            content=(CASE memory_type WHEN 'user_name' THEN '用户姓名：'
                WHEN 'assistant_name' THEN '助手昵称：' ELSE '日常称呼：' END) || content
        WHERE memory_type IN ('user_name','assistant_name','user_address')
          AND status='active' AND (valid_to IS NOT NULL OR valid_from > now());

WITH facts AS MATERIALIZED (
            SELECT id, tenant_id, workspace_id, user_id, memory_type, content,
                   row_number() OVER (PARTITION BY tenant_id,workspace_id,user_id,memory_type
                                      ORDER BY created_at DESC,id DESC) AS rank
            FROM memory_items WHERE status='active'
              AND memory_type IN ('user_name','assistant_name','user_address')
        ), documents AS (
            INSERT INTO memory_items (tenant_id,workspace_id,user_id,scope_level,memory_type,
                                      memory_tier,content,source_type)
            SELECT tenant_id,workspace_id,user_id,'user','personal_profile','long_term',
                string_agg((CASE memory_type WHEN 'user_name' THEN '用户姓名：'
                    WHEN 'assistant_name' THEN '助手昵称：' ELSE '日常称呼：' END) || content,
                    '。' ORDER BY memory_type) || '。','explicit'
            FROM facts WHERE rank=1 GROUP BY tenant_id,workspace_id,user_id
            RETURNING id,tenant_id,workspace_id,user_id
        )
        UPDATE memory_items old SET status='superseded',superseded_by=doc.id,
            invalidated_at=now(),updated_at=now()
        FROM facts JOIN documents doc USING (tenant_id,workspace_id,user_id)
        WHERE old.id=facts.id;

UPDATE alembic_version SET version_num='0005_profile_document' WHERE alembic_version.version_num = '0004_personal_profile';

COMMENT ON TABLE alembic_version IS 'compass:memory/main@88061fd9a815f64732c3ae8d1f818dc9eb903828fd687db5d6c90b96a2e08bf7';

COMMIT;

