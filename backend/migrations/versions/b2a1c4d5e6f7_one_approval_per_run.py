"""one approval per run

Revision ID: b2a1c4d5e6f7
Revises: 874f2e045bea
"""

from alembic import op

revision = "b2a1c4d5e6f7"
down_revision = "874f2e045bea"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_approvals_run_id", table_name="approvals")
    op.create_index("ix_approvals_run_id", "approvals", ["run_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_approvals_run_id", table_name="approvals")
    op.create_index("ix_approvals_run_id", "approvals", ["run_id"])
