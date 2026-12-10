"""Allow private, bounded personal profile fields in the versioned memory store."""

from alembic import op

revision = "0004_personal_profile"
down_revision = "0003_hybrid_search_indexes"

ORIGINAL = """(memory_tier = 'mid_term' AND valid_to IS NOT NULL
    AND memory_type IN ('business_exception','action_tracking'))
    OR (memory_tier = 'long_term' AND memory_type IN
    ('user_preference','decision_trace','analytical_heuristic','entity_alias'))"""
PROFILE = """(memory_tier='long_term' AND scope_level='user'
    AND memory_type IN ('user_name','assistant_name','user_address')
    AND length(content) <= 64 AND content !~ '[[:cntrl:]]')"""


def upgrade() -> None:
    op.execute("ALTER TABLE memory_items DROP CONSTRAINT memory_items_check1")
    op.execute(
        f"ALTER TABLE memory_items ADD CONSTRAINT memory_items_check1 CHECK ({ORIGINAL} OR {PROFILE})"
    )


def downgrade() -> None:
    # Existing profile values require backup and conversion before an older reader can load them.
    op.execute("ALTER TABLE memory_items DROP CONSTRAINT memory_items_check1")
    op.execute(f"ALTER TABLE memory_items ADD CONSTRAINT memory_items_check1 CHECK ({ORIGINAL})")
