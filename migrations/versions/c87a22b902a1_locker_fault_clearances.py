"""Track fresh status snapshots and one-shot controller clearances."""
from alembic import op
import sqlalchemy as sa

revision = 'c87a22b902a1'
down_revision = '5f2a7bd840ce'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('device_presence', sa.Column('last_status_at', sa.DateTime(timezone=True)))
    op.create_table('locker_fault_clearances',
        sa.Column('device_id', sa.String(64), sa.ForeignKey('device_presence.device_id', ondelete='CASCADE'), primary_key=True),
        sa.Column('locker_id', sa.Integer(), sa.ForeignKey('lockers.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('requested_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('token', sa.Uuid(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('delivered_at', sa.DateTime(timezone=True)))


def downgrade():
    op.drop_table('locker_fault_clearances')
    op.drop_column('device_presence', 'last_status_at')
