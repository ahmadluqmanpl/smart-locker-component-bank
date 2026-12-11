"""Persist ESP32 presence and locker inspections."""
from alembic import op
import sqlalchemy as sa

revision = '5f2a7bd840ce'
down_revision = '35a1c7e920bf'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('device_presence',
        sa.Column('device_id', sa.String(64), primary_key=True),
        sa.Column('last_heartbeat_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_boot_at', sa.DateTime(timezone=True)),
        sa.Column('fault', sa.Boolean()),
        sa.Column('halted', sa.Boolean()))
    op.add_column('lockers', sa.Column('observed_door_state',
        sa.Enum('OPEN', 'CLOSED', 'UNKNOWN', name='observed_door_state', native_enum=False)))
    op.add_column('lockers', sa.Column('observed_at', sa.DateTime(timezone=True)))
    op.add_column('lockers', sa.Column('inspection_fault', sa.Boolean(),
        nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column('lockers', 'inspection_fault')
    op.drop_column('lockers', 'observed_at')
    op.drop_column('lockers', 'observed_door_state')
    op.drop_table('device_presence')
