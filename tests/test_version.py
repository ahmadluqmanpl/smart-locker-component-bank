"""Version metadata comes from the repository-root VERSION file."""
from pathlib import Path

from app.version import __version__


def test_version_file_is_semver():
    text = (Path(__file__).resolve().parent.parent / 'VERSION').read_text(encoding='utf-8').strip()
    assert text == __version__
    parts = text.split('.')
    assert len(parts) == 3 and all(part.isdigit() for part in parts)


def test_health_reports_the_version(app):
    response = app.test_client().get('/health')
    assert response.json['version'] == __version__
    assert app.config['APP_VERSION'] == __version__


def test_footer_shows_the_version(app):
    page = app.test_client().get('/login').get_data(as_text=True)
    assert f'v{__version__}' in page
