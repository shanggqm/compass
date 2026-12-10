"""Allow openai_decision adapter on model_provider."""

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_model_provider_adapter", "model_provider", type_="check")
    op.create_check_constraint(
        "ck_model_provider_adapter",
        "model_provider",
        "adapter IN ('litellm_chat','systemone_decision','openai_decision')",
    )


def downgrade():
    raise RuntimeError(
        "Restore a verified pre-upgrade backup to a new owned database; model records are retained."
    )
