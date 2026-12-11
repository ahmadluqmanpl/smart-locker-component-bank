"""Explicit local integration check: in-memory accounts, real Mailpit SMTP, no live DB writes."""
from io import BytesIO
import json
import re
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from app import create_app
from app.extensions import db
from app.models import *
from app.services.notifications import dispatch_one, verification_secret


def main():
    with TemporaryDirectory(prefix='phase2-mailpit-') as upload_dir:
        run(upload_dir)


def run(upload_dir):
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
                      'SCHEMATIC_UPLOAD_DIR': upload_dir,
                      'ENABLE_TEST_LECTURER': True, 'SMTP_HOST': 'mailpit', 'SMTP_PORT': 1025,
                      'SMTP_USERNAME': '', 'SMTP_USE_TLS': 'false', 'SMTP_USE_SSL': 'false'})
    with app.app_context():
        db.create_all()
        lecturer = User(full_name='Local Mailpit Lecturer Fixture', institutional_id='LOCAL-LECT',
            email='phase2.lecturer@utem.edu.my', role=Role.LECTURER, email_verified_at=now())
        lecturer.set_password('local-check-password-123')
        component = Component(sku='LOCAL-CHECK', name='Integration fixture', category='Resistor',
            subcategory='General', specification='10k ohm', physical_stock=3)
        db.session.add_all([lecturer, component])
        db.session.commit()
        client = app.test_client()
        def tokens(path, *names):
            from flask import g
            g.pop('csrf_token', None)  # isolated requests share this script's outer app context
            page = client.get(path).get_data(as_text=True)
            return {name: re.search(rf'name="{name}" value="([^"]+)"', page)[1] for name in names}

        def token(path):
            return tokens(path, 'csrf_token')['csrf_token']
        response = client.post('/register', data=dict(csrf_token=token('/register'), role='student',
            full_name='Local Mailpit Student Fixture', institutional_id='PHASE2CHECK',
            email='phase2check@student.utem.edu.my', password='local-check-password-123', consent='yes'))
        assert response.status_code == 302
        row = db.session.execute(db.select(NotificationOutbox)).scalar_one()
        token_id = row.payload['token_id']
        assert dispatch_one()
        path = f'/verify/{token_id}/{verification_secret(token_id)}'
        assert client.post(path, data={'csrf_token': token(path)}).status_code == 302
        assert client.post('/login', data={'csrf_token': token('/login'), 'email': 'phase2check@student.utem.edu.my', 'password': 'local-check-password-123'}).status_code == 302
        assert client.post('/student/cart', data={'csrf_token': token('/student/cart'), 'component_id': component.id, 'quantity': 2}).status_code == 302
        fields = tokens('/student/cart', 'csrf_token', 'checkout_token')
        assert client.post('/student/checkout', data=dict(fields, lecturer_id=lecturer.id,
            project_title='Local integration check', purpose='Mailpit verification',
            schematic=(BytesIO(b'%PDF-1.4\n%%EOF\n'), 'mailpit.pdf'))).status_code == 302
        assert dispatch_one()
        with client.session_transaction() as session:
            session['user_id'] = lecturer.id
        order = db.session.execute(db.select(ComponentRequest)).scalar_one()
        path = f'/requests/{order.id}'
        download = client.get(f'{path}/schematic?download=1')
        try:
            assert download.status_code == 200 and download.data == b'%PDF-1.4\n%%EOF\n'
        finally:
            download.close()
        assert client.post(f'/lecturer/requests/{order.id}/reject', data={'csrf_token': token(path), 'reason': 'Local test complete'}).status_code == 302
        assert dispatch_one()
        assert component.reserved_stock == 0
        assert db.session.query(NotificationOutbox).filter_by(state=NotificationState.SENT).count() == 3
        with urlopen('http://mailpit:8025/api/v1/messages', timeout=5) as response:
            messages = json.load(response)
        print(json.dumps({'result': 'passed', 'sent': 3, 'mailpit_messages': messages['total'],
            'flow': 'registration → verification → login → cart → checkout → lecturer rejection',
            'database': 'SQLite in-memory; live PostgreSQL unchanged'}))


if __name__ == '__main__':
    main()
