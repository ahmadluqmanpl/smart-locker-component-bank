"""Per-bay advisory weight-check switch."""
from alembic import op
import sqlalchemy as sa

revision = 'b7c1d2e3f4a5'
down_revision = 'e64afe0d81c2'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('lockers', sa.Column('weight_check_enabled', sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    op.drop_column('lockers', 'weight_check_enabled')
