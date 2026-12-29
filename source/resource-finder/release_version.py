"""Give changed application builds a unique patch number, including offline builds."""
import hashlib
import json
from pathlib import Path


def app_fingerprint(root):
    digest = hashlib.sha256()
    for p in sorted([*root.glob('*.py'), *root.glob('assets/**/*')]):
        if not p.is_file() or p.name.startswith('test_') or p.name in (
                'wb_version.py', 'release_version.py', 'build_portable.py'):
            continue
        digest.update(p.relative_to(root).as_posix().encode() + b'\0')
        digest.update(hashlib.sha256(p.read_bytes()).digest())
    studio = root.parent / 'aura-studio'
    for f in sorted([*studio.glob('*.py'), *studio.glob('native_studio/*.py'),
                     studio/'native_studio/pose.js', studio/'motion-transfer.js',
                     studio/'requirements-native.txt', studio/'package-lock.json']):
        if f.name == 'studio_legacy.py':
            continue
        if f.is_file() and not f.name.endswith('_test.py') and f.name not in ('native_check.py', 'swap_dev.py', 'build_window.py'):
            digest.update(f.relative_to(studio).as_posix().encode() + b'\0')
            digest.update(hashlib.sha256(f.read_bytes()).digest())
    return digest.hexdigest()


def next_version(current, previous, fingerprint):
    if previous.get('version') != current or previous.get('source_signature') == fingerprint:
        return current
    major, minor, patch = current.split('.')
    return f'{major}.{minor}.{int(patch)+1}'


def prepare_version(root, current):
    path = root / 'release.json'
    previous = json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
    signature = app_fingerprint(root)
    number = next_version(current, previous, signature)
    if number != current:
        (root / 'wb_version.py').write_text(f"VERSION = '{number}'\n",encoding='utf8')
    return number, signature
