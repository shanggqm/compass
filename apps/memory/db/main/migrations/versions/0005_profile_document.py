"""Consolidate permanent personal profile facts into one editable document per owner."""

from alembic import op

revision = "0005_profile_document"
down_revision = "0004_personal_profile"

BUSINESS = """(memory_tier = 'mid_term' AND valid_to IS NOT NULL
    AND memory_type IN ('business_exception', 'action_tracking'))
    OR (memory_tier = 'long_term' AND memory_type IN
    ('user_preference', 'decision_trace', 'analytical_heuristic', 'entity_alias'))"""
OLD = """(memory_tier='long_term' AND scope_level='user'
    AND memory_type IN ('user_name','assistant_name','user_address')
    AND length(content) <= 64 AND content !~ '[[:cntrl:]]')"""
DOCUMENT = """(memory_tier='long_term' AND scope_level='user' AND memory_type='personal_profile'
    AND valid_to IS NULL)"""


def constraint(condition):
    op.execute("ALTER TABLE memory_items DROP CONSTRAINT memory_items_check1")
    op.execute(
        "ALTER TABLE memory_items ADD CONSTRAINT memory_items_check1 CHECK (" + condition + ")"
    )


def upgrade() -> None:
    constraint(f"{BUSINESS} OR {OLD} OR {DOCUMENT}")
    # Retain the validity window and meaning of old time-limited facts.
    op.execute("""
        UPDATE memory_items SET memory_type='user_preference', embedding=NULL,
            content=(CASE memory_type WHEN 'user_name' THEN '用户姓名：'
                WHEN 'assistant_name' THEN '助手昵称：' ELSE '日常称呼：' END) || content
        WHERE memory_type IN ('user_name','assistant_name','user_address')
          AND status='active' AND (valid_to IS NOT NULL OR valid_from > now())
    """)
    op.execute("""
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
        WHERE old.id=facts.id
    """)


def downgrade() -> None:
    # Preserve the document and its versions as readable free text for older clients.
    op.execute(
        "UPDATE memory_items SET memory_type='user_preference' WHERE memory_type='personal_profile'"
    )
    constraint(f"{BUSINESS} OR {OLD}")
