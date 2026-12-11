"""Private schematic metadata and durable checkout replay protection."""
from alembic import op
import sqlalchemy as sa

revision = 'e64afe0d81c2'
down_revision = 'b8399a708aa1'
branch_labels = None
depends_on = None


def upgrade():
    # Historical requests have no file or checkout token.
    with op.batch_alter_table('requests') as batch:
        batch.add_column(sa.Column('schematic_storage_key', sa.String(40)))
        batch.add_column(sa.Column('schematic_original_filename', sa.String(255)))
        batch.add_column(sa.Column('schematic_mime_type', sa.String(32)))
        batch.add_column(sa.Column('schematic_size_bytes', sa.Integer()))
        batch.add_column(sa.Column('schematic_uploaded_at', sa.DateTime(timezone=True)))
        batch.add_column(sa.Column('checkout_token', sa.String(64)))
        batch.create_unique_constraint('uq_requests_checkout_token', ['checkout_token'])


def downgrade():
    with op.batch_alter_table('requests') as batch:
        batch.drop_constraint('uq_requests_checkout_token', type_='unique')
        for column in ('checkout_token', 'schematic_uploaded_at', 'schematic_size_bytes',
                       'schematic_mime_type', 'schematic_original_filename', 'schematic_storage_key'):
            batch.drop_column(column)
