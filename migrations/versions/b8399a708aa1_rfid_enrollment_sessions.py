"""Student RFID enrollment windows."""
from alembic import op
import sqlalchemy as sa

revision = 'b8399a708aa1'
down_revision = 'f2bd964a71e0'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'rfid_enrollment_sessions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('locker_id', sa.Integer(), sa.ForeignKey('lockers.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('status', sa.String(10), nullable=False, server_default='pending'),
        sa.Column('error_code', sa.String(40)),
        sa.Column('failure_reason', sa.String(200)),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('pending', 'completed', 'failed', 'expired', 'cancelled')", name='rfid_enrollment_status'),
    )
    pending = sa.text("status = 'pending'")
    op.create_index('uq_pending_rfid_enrollment_locker', 'rfid_enrollment_sessions', ['locker_id'],
                    unique=True, postgresql_where=pending, sqlite_where=pending)
    op.create_index('ix_rfid_enrollment_user_id', 'rfid_enrollment_sessions', ['user_id', 'id'])


def downgrade():
    op.drop_table('rfid_enrollment_sessions')
