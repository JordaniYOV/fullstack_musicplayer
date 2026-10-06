"""Add the user activity journal.

Revision ID: b91c62a45e80
Revises: 8cbb7b05bea5
"""

from alembic import op
import sqlalchemy as sa

revision = "b91c62a45e80"
down_revision = "8cbb7b05bea5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "useractivityevent",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.Enum(
            "play_batch_submitted", "track_liked", "track_unliked", "album_saved",
            "album_unsaved", "creator_followed", "creator_unfollowed",
            name="user_activity_type", native_enum=False, create_constraint=True,
        ), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("records_count", sa.Integer(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(event_type = 'play_batch_submitted' AND entity_id IS NULL "
            "AND records_count IS NOT NULL AND records_count > 0) OR "
            "(event_type <> 'play_batch_submitted' AND entity_id IS NOT NULL "
            "AND records_count IS NULL)", name="ck_user_activity_payload",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_user_activity_user_time", "useractivityevent", ["user_id", "occurred_at"])
    op.create_index("idx_user_activity_type_time_entity", "useractivityevent", ["event_type", "occurred_at", "entity_id"])


def downgrade() -> None:
    op.drop_table("useractivityevent")
