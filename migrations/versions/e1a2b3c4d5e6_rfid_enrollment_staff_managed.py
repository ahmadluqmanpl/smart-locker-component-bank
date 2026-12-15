"""Explicit staff-managed flag for tap-enrolment windows.

A staff member replacing their own card from Accounts has actor_id == user_id, so
the mode can no longer be inferred from unequal ids.
"""
from alembic import op
import sqlalchemy as sa

revision = 'e1a2b3c4d5e6'
down_revision = 'd1e2f3a4b5c6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('rfid_enrollment_sessions',
                  sa.Column('staff_managed', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column('rfid_enrollment_sessions', 'staff_managed')
