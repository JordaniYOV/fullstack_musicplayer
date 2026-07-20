"""Fix userrole enum case.

Revision ID: fix_userrole_case
Revises:
Create Date: 2026-07-18 23:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "fix_userrole_case"
down_revision: Union[str, Sequence[str], None] = "50ead24fb310"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema - fix enum case."""
    # PostgreSQL enum types cannot be changed directly
    # We need to drop and recreate the enum
    op.execute("DROP TYPE IF EXISTS userrole CASCADE")
    op.execute("""
        CREATE TYPE userrole AS ENUM ('guest', 'user', 'creator', 'admin')
    """)


def downgrade() -> None:
    """Downgrade schema - recreate old enum."""
    op.execute("DROP TYPE IF EXISTS userrole CASCADE")
    op.execute("""
        CREATE TYPE userrole AS ENUM ('GUEST', 'USER', 'CREATOR', 'ADMIN')
    """)
