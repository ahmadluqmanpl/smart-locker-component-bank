"""Store the last reported advisory weight warning."""
from alembic import op
import sqlalchemy as sa

revision = 'f2bd964a71e0'
down_revision = 'c87a22b902a1'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('lockers', sa.Column('weight_warning', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column('lockers', 'weight_warning')
