from alembic import context
from app import create_app
from app.extensions import db

app = create_app()
with app.app_context():
    if context.is_offline_mode():
        context.configure(url=db.engine.url, target_metadata=db.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
    else:
        with db.engine.connect() as connection:
            context.configure(connection=connection, target_metadata=db.metadata, compare_type=True)
            with context.begin_transaction():
                context.run_migrations()
