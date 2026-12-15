"""Staff-issued controller commands and the stored load-cell factor."""
from alembic import op
import sqlalchemy as sa

revision = 'c8d2e3f4a5b6'
down_revision = 'b7c1d2e3f4a5'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('locker_commands',
        sa.Column('device_id', sa.String(length=64), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('locker_id', sa.Integer(), nullable=True),
        sa.Column('requested_by_id', sa.Integer(), nullable=True),
        sa.Column('token', sa.Uuid(), nullable=False),
        sa.Column('grams', sa.Float(), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['device_id'], ['device_presence.device_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['locker_id'], ['lockers.id']),
        sa.ForeignKeyConstraint(['requested_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('device_id'))
    op.add_column('lockers', sa.Column('cal_factor', sa.Float(), nullable=True))


def downgrade():
    op.drop_column('lockers', 'cal_factor')
    op.drop_table('locker_commands')
