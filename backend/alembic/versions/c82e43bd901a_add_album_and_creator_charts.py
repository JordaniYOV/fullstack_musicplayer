"""Add album/creator growth charts and snapshot cutoffs.

Revision ID: c82e43bd901a
Revises: b91c62a45e80
"""

from alembic import op
import sqlalchemy as sa

revision = "c82e43bd901a"
down_revision = "b91c62a45e80"
branch_labels = None
depends_on = None


def _create_chart(kind: str, entity_table: str) -> None:
    table = f"{kind}chart"
    entity_column = f"{kind}_id"
    op.create_table(
        table,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("period_type", sa.String(7), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("positive_count", sa.Integer(), nullable=False),
        sa.Column("negative_count", sa.Integer(), nullable=False),
        sa.Column("net_growth", sa.Integer(), nullable=False),
        sa.Column("rank_position", sa.Integer(), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(entity_column, sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint([entity_column], [f"{entity_table}.id"], ondelete="CASCADE"),
        sa.CheckConstraint("period_type IN ('daily', 'weekly', 'monthly')", name=f"ck_{kind}_chart_period"),
        sa.CheckConstraint("positive_count >= 0 AND negative_count >= 0 AND "
                           "net_growth = positive_count - negative_count AND net_growth > 0",
                           name=f"ck_{kind}_chart_counts"),
        sa.CheckConstraint("rank_position BETWEEN 1 AND 100", name=f"ck_{kind}_chart_rank"),
        sa.UniqueConstraint("period_type", "period_start", entity_column, name=f"uq_{kind}_chart_entity"),
        sa.UniqueConstraint("period_type", "period_start", "rank_position", name=f"uq_{kind}_chart_rank"),
    )
    op.create_index(f"idx_{kind}_chart_period_rank", table, ["period_type", "period_start", "rank_position"])


def upgrade() -> None:
    _create_chart("album", "album")
    _create_chart("creator", "creatorprofile")
    op.create_table(
        "activitychartsnapshot",
        sa.Column("chart_kind", sa.String(8), nullable=False),
        sa.Column("period_type", sa.String(7), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("chart_kind", "period_type", "period_start"),
        sa.CheckConstraint("chart_kind IN ('albums', 'creators')", name="ck_activity_snapshot_kind"),
        sa.CheckConstraint("period_type IN ('daily', 'weekly', 'monthly')", name="ck_activity_snapshot_period"),
    )


def downgrade() -> None:
    op.drop_table("activitychartsnapshot")
    op.drop_table("creatorchart")
    op.drop_table("albumchart")
