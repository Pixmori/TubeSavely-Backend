"""Allow feedback from guests.

Revision ID: allow_guest_feedback
Revises: payment_reversals_and_events
"""
import sqlalchemy as sa
from alembic import op

revision = "allow_guest_feedback"
down_revision = "payment_reversals_and_events"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("feedbacks") as batch:
        batch.alter_column("user_id", existing_type=sa.Integer(), nullable=True)


def downgrade():
    feedbacks = sa.table("feedbacks", sa.column("user_id", sa.Integer()))
    guest_exists = sa.select(1).select_from(feedbacks).where(feedbacks.c.user_id.is_(None)).limit(1)
    if op.get_bind().execute(guest_exists).scalar() is not None:
        raise RuntimeError(
            "Cannot make feedbacks.user_id NOT NULL while guest feedback exists. "
            "To roll back the application and preserve guest feedback, keep this migration file "
            "in the deployment and leave the migration applied."
        )

    with op.batch_alter_table("feedbacks") as batch:
        batch.alter_column("user_id", existing_type=sa.Integer(), nullable=False)
