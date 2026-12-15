"""Application version.

The repository-root ``VERSION`` file is the single source of truth: bump it,
add a CHANGELOG entry and tag the commit ``v<version>``.
"""
from pathlib import Path

_VERSION_FILE = Path(__file__).resolve().parent.parent / 'VERSION'


def read_version() -> str:
    try:
        return _VERSION_FILE.read_text(encoding='utf-8').strip() or '0.0.0'
    except OSError:
        return '0.0.0'


__version__ = read_version()
