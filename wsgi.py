from app import create_app
import os
from app.services.notifications import start_dispatcher

app = create_app()
from app.services.expiry import start_scheduler
start_scheduler(app)
if os.getenv('EMAIL_DISPATCHER_ENABLED', 'true').lower() == 'true':
    start_dispatcher(app)
