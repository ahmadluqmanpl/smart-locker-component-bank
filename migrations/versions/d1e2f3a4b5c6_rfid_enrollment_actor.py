"""Who opened an RFID enrollment window: the account itself or a staff member."""
from alembic import op
import sqlalchemy as sa

revision = 'd1e2f3a4b5c6'
down_revision = 'c8d2e3f4a5b6'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('rfid_enrollment_sessions', sa.Column('actor_id', sa.Integer(), nullable=True))
    # SQLite cannot ALTER in a foreign key; the model still declares it for create_all.
    if op.get_bind().dialect.name == 'postgresql':
        op.create_foreign_key('fk_rfid_enrollment_actor_users', 'rfid_enrollment_sessions', 'users',
                              ['actor_id'], ['id'], ondelete='SET NULL')


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        op.drop_constraint('fk_rfid_enrollment_actor_users', 'rfid_enrollment_sessions', type_='foreignkey')
    op.drop_column('rfid_enrollment_sessions', 'actor_id')
