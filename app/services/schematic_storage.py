"""Private, content-typed schematic storage for cart checkout."""
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from flask import current_app
from werkzeug.utils import secure_filename


MAX_SCHEMATIC_BYTES = 10 * 1024 * 1024
# Bound the request separately from the file so a full 10 MiB file fits in multipart.
MAX_CHECKOUT_BYTES = MAX_SCHEMATIC_BYTES + 64 * 1024
FORMATS = {
    'pdf': ('application/pdf', {'pdf'}),
    'png': ('image/png', {'png'}),
    'jpg': ('image/jpeg', {'jpg', 'jpeg'}),
    'webp': ('image/webp', {'webp'}),
}


class SchematicError(ValueError):
    pass


@dataclass(frozen=True)
class Schematic:
    extension: str
    original_filename: str
    mime_type: str
    content: bytes


def identify(header):
    if header.startswith(b'%PDF-'):
        return 'pdf'
    if header.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if header.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if header.startswith(b'RIFF') and header[8:12] == b'WEBP':
        return 'webp'
    return None


def validate(upload):
    if upload is None or not upload.filename:
        raise SchematicError('Choose a schematic file before submitting.')
    content = upload.stream.read(MAX_SCHEMATIC_BYTES + 1)
    if not content:
        raise SchematicError('The schematic file is empty.')
    if len(content) > MAX_SCHEMATIC_BYTES:
        raise SchematicError('The schematic must be 10 MB or smaller.')
    extension = identify(content[:12])
    if extension is None:
        raise SchematicError('Choose a valid PDF, PNG, JPG or WebP file. SVG and HTML are not allowed.')
    mime, accepted = FORMATS[extension]
    leaf = upload.filename.replace('\\', '/').rsplit('/', 1)[-1].strip()
    stem, suffix = os.path.splitext(leaf)
    if suffix and suffix[1:].lower() not in accepted:
        raise SchematicError('The schematic filename extension does not match its contents.')
    name = secure_filename(stem)[:240].strip('._') or 'schematic'
    return Schematic(extension, f'{name}{suffix.lower() or "." + extension}', mime, content)


def directory():
    root = Path(current_app.config['SCHEMATIC_UPLOAD_DIR']).resolve()
    static = Path(current_app.static_folder).resolve()
    if root == static or static in root.parents or root in static.parents:
        raise OSError('Schematic directory must be separate from static files')
    return root


def stored_path(key, mime):
    match = re.fullmatch(r'[0-9a-f]{32}\.(pdf|png|jpg|webp)', key or '')
    if not match or FORMATS[match[1]][0] != mime:
        return None
    path = directory() / key
    return path if path.is_file() and not path.is_symlink() else None


@contextmanager
def persist(schematic):
    """Publish atomically; retain the file only if the enclosed commit succeeds."""
    root = directory()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = f'{uuid4().hex}.{schematic.extension}'
    path = root / key
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix='.upload-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(schematic.content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        yield key
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
