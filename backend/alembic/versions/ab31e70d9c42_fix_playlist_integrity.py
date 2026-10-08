"""Cascade playlist links, store UTC timestamps and normalize track positions.

Revision ID: ab31e70d9c42
Revises: f7facf33a4c9
"""
from alembic import op
import sqlalchemy as sa

revision = "ab31e70d9c42"
down_revision = "f7facf33a4c9"
branch_labels = None
depends_on = None


def _foreign_keys(cascade: bool) -> None:
    for table, column, target in (
        ("playlist", "owner_id", "user"),
        ("playlisttrack", "playlist_id", "playlist"),
        ("playlisttrack", "track_id", "track"),
    ):
        name = f"{table}_{column}_fkey"
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(name, table, target, [column], ["id"],
                              ondelete="CASCADE" if cascade else None)


def upgrade() -> None:
    _foreign_keys(cascade=True)
    # Old datetime.utcnow values represent UTC, regardless of the DB session zone.
    op.alter_column("playlisttrack", "added_at", existing_type=sa.DateTime(),
                    type_=sa.DateTime(timezone=True),
                    postgresql_using="added_at AT TIME ZONE 'UTC'")
    op.execute(sa.text('''
        WITH positions AS (
            SELECT playlist_id, track_id,
                   row_number() OVER (
                       PARTITION BY playlist_id ORDER BY "order", added_at, track_id
                   ) - 1 AS position
            FROM playlisttrack
        )
        UPDATE playlisttrack AS link SET "order" = positions.position
        FROM positions
        WHERE link.playlist_id = positions.playlist_id AND link.track_id = positions.track_id
    '''))
    op.create_unique_constraint("uq_playlist_track_order", "playlisttrack", ["playlist_id", "order"])
    op.create_check_constraint("ck_playlist_track_order", "playlisttrack", '"order" >= 0')


def downgrade() -> None:
    op.drop_constraint("ck_playlist_track_order", "playlisttrack", type_="check")
    op.drop_constraint("uq_playlist_track_order", "playlisttrack", type_="unique")
    op.alter_column("playlisttrack", "added_at", existing_type=sa.DateTime(timezone=True),
                    type_=sa.DateTime(), postgresql_using="added_at AT TIME ZONE 'UTC'")
    _foreign_keys(cascade=False)
