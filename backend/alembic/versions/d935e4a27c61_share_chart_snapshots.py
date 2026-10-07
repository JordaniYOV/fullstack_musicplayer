"""Allow track snapshots and index event timestamps for period scans.

Revision ID: d935e4a27c61
Revises: c82e43bd901a
"""

from alembic import op
import sqlalchemy as sa

revision = "d935e4a27c61"
down_revision = "c82e43bd901a"
branch_labels = None
depends_on = None


def _replace_kind_constraint(kinds: str) -> None:
    with op.batch_alter_table("activitychartsnapshot") as batch:
        batch.drop_constraint("ck_activity_snapshot_kind", type_="check")
        batch.create_check_constraint("ck_activity_snapshot_kind", f"chart_kind IN ({kinds})")


def upgrade() -> None:
    _replace_kind_constraint("'albums', 'creators', 'tracks'")
    op.create_index("idx_playevent_played_at", "playevent", ["played_at"])


def downgrade() -> None:
    op.drop_index("idx_playevent_played_at", table_name="playevent")
    op.execute(sa.text("DELETE FROM activitychartsnapshot WHERE chart_kind = 'tracks'"))
    _replace_kind_constraint("'albums', 'creators'")
