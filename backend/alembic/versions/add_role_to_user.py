"""Add role column to user table.

Revision ID: add_role_to_user
Revises: fix_userrole_case
Create Date: 2026-07-18 23:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "add_role_to_user"
down_revision: Union[str, Sequence[str], None] = "fix_userrole_case"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema - add role column to user table."""
    # Make sure the enum type exists (drop if it exists with wrong values)
    op.execute("DROP TYPE IF EXISTS userrole CASCADE")
    op.execute("""
        CREATE TYPE userrole AS ENUM ('guest', 'user', 'creator', 'admin')
    """)

    # Add the role column with a default value
    op.add_column('user', sa.Column('role', sa.Enum('guest', 'user', 'creator', 'admin', name='userrole'), server_default='user'))

    # Update existing users to have the default role
    op.execute("""
        UPDATE "user" SET role = 'user' WHERE role IS NULL
    """)


def downgrade() -> None:
    """Downgrade schema - remove role column."""
    op.drop_column('user', 'role')
    op.execute("DROP TYPE IF EXISTS userrole CASCADE")
