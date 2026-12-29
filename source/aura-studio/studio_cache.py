"""Optional content-addressed studio metadata. No paths, slot IDs or image files.

The caller verifies the current inputs before lookup. Deleting a mod leaves no
references to resolve. Unused entries expire and share a single size budget.
"""
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path

# Bump on changes to the corresponding algorithm or stored result schema.
_FIT_VERSION = b'feature_fit:1'
_PLACEMENT_VERSION = b'native-placement:1'
_ANALYSIS_VERSION = b'analysis:1'
_MAX_BYTES = 32 * 1024 * 1024
_MAX_FILES = 2048
_MAX_ENTRY = 1024 * 1024
_MAX_AGE = 30 * 86400
_lock = threading.Lock()
_own_file = re.compile(r'[0-9a-f]{64}\.wbmeta')
_temp_file = re.compile(r'wbmeta-[a-z0-9_]+\.tmp')


@lru_cache(maxsize=1)
def _test_dir():
    return tempfile.TemporaryDirectory(prefix='studio-cache-')


def _folder():
    override = os.environ.get('WB_STUDIO_CACHE_DIR')
    if override:
        return Path(override)
    if '--test' in sys.argv:
        return Path(_test_dir().name)
    local = os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local'
    return Path(local) / 'WB Swap/cache/studio'


def _number(x):
    return type(x) in (int, float) and abs(x) <= 1e9 and math.isfinite(x)


def valid_fit(result):
    """Accept only the positive, axis-preserving estimate from feature_fit."""
    fields = {'s', 'x', 'y', 'angle', 'points', 'mask', 'total', 'inliers'}
    if not isinstance(result, dict) or result.keys() != fields:
        return False
    total, count = result['total'], result['inliers']
    points, mask = result['points'], result['mask']
    return (all(_number(result[k]) for k in ('s', 'x', 'y', 'angle'))
            and .08 <= result['s'] <= 12 and result['angle'] == 0
            and type(total) is int and type(count) is int and 10 <= count <= total <= 4096
            and isinstance(points, list) and isinstance(mask, list)
            and len(points) == len(mask) == total
            and all(type(flag) is bool for flag in mask) and sum(mask) == count
            and all(isinstance(row, list) and len(row) == 4 and all(map(_number, row))
                    for row in points))


def valid_analysis(result):
    if not isinstance(result, dict):
        return False
    if result.keys() == {'notes'}:
        notes = result['notes']
        return (isinstance(notes, list) and len(notes) <= 256
                and all(isinstance(s, str) and len(s) <= 512 and 'data:image/' not in s.lower()
                        for s in notes))
    if result.keys() != {'p', 'points', 'inliers'}:
        return False
    pos = result['p']
    return (isinstance(pos, dict) and pos.keys() == {'x', 'y', 's'}
            and all(map(_number, pos.values())) and pos['s'] > 0
            and type(result['inliers']) is int and isinstance(result['points'], list)
            and (result['points'] == [] and result['inliers'] == 0
                 or 10 <= result['inliers'] <= len(result['points']) <= 4096
                 and all(isinstance(row, list) and len(row) == 4 and all(map(_number, row))
                         for row in result['points'])))


def _prune(folder):
    # scandir supplies size and timestamps on Windows without opening each file.
    rows = []
    now = time.time()
    with os.scandir(folder) as entries:
        for entry in entries:
            if not entry.is_file(follow_symlinks=False):
                continue
            try:
                if _own_file.fullmatch(entry.name):
                    st = entry.stat(follow_symlinks=False)
                    rows.append((st.st_mtime, entry.path, st.st_size))
                elif _temp_file.fullmatch(entry.name) and entry.stat().st_mtime < now - 86400:
                    os.unlink(entry.path)
            except OSError:
                continue
    total = count = 0
    for stamp, path, size in sorted(rows, reverse=True):
        if stamp >= now - _MAX_AGE and count < _MAX_FILES and total + size <= _MAX_BYTES:
            total += size
            count += 1
        else:
            try:
                os.unlink(path)
            except OSError:
                pass


@lru_cache(maxsize=1)
def _startup_cleanup(folder):
    if folder.is_dir():
        _prune(folder)


def _read(key, validate):
    try:
        folder = _folder()
        path = folder / (key.hex() + '.wbmeta')
        with _lock:
            _startup_cleanup(folder)
            if path.is_symlink():
                return None
            stamp = path.stat().st_mtime
            if stamp < time.time() - _MAX_AGE:
                path.unlink(missing_ok=True)
                return None
            with path.open('rb') as f:
                checksum, data = f.read(32), f.read(_MAX_ENTRY + 1)
            if len(data) > _MAX_ENTRY or checksum != hashlib.sha256(key + data).digest():
                return None
            result = json.loads(data)
            if not validate(result):
                return None
            if stamp < time.time() - 3600:
                os.utime(path)
            return result
    except (OSError, ValueError, RecursionError):
        return None


def _write(key, result, validate):
    if not validate(result):
        return False
    try:
        data = json.dumps(result, allow_nan=False, ensure_ascii=False, separators=(',', ':')).encode()
        if len(data) > _MAX_ENTRY or len(data) + 32 > _MAX_BYTES:
            return False
        folder = _folder()
        with _lock:
            folder.mkdir(parents=True, exist_ok=True)
            f = tempfile.NamedTemporaryFile(dir=folder, prefix='wbmeta-', suffix='.tmp', delete=False)
            tmp = Path(f.name)
            try:
                with f:
                    f.write(hashlib.sha256(key + data).digest() + data)
                os.replace(tmp, folder / (key.hex() + '.wbmeta'))
            finally:
                tmp.unlink(missing_ok=True)
            _prune(folder)
        return True
    except (OSError, ValueError, TypeError, RecursionError):
        return False


def _fit_key(ref, src):
    inputs = hashlib.sha256(ref).digest() + hashlib.sha256(src).digest()
    return hashlib.sha256(_FIT_VERSION + inputs).digest()


def _analysis_key(key):
    # JS includes analyzer version, kind and verified input content in this digest.
    if isinstance(key, str) and re.fullmatch('[0-9a-f]{64}', key):
        return hashlib.sha256(_ANALYSIS_VERSION + bytes.fromhex(key)).digest()


def read_fit(ref, src):
    return _read(_fit_key(ref, src), valid_fit)


def write_fit(ref, src, result):
    return _write(_fit_key(ref, src), result, valid_fit)


def placement_key(ref, src, size):
    """Separate final placements from the web editor's feature correspondences."""
    if isinstance(ref, tuple):
        w, h, pixels = ref
        header = f'rgba:{w}x{h}'.encode()
    else:
        header, pixels = b'png', ref
    digest = hashlib.sha256(b'|'.join((_PLACEMENT_VERSION, _FIT_VERSION, header, str(size).encode())))
    digest.update(hashlib.sha256(pixels).digest())
    digest.update(hashlib.sha256(src).digest())
    return digest.digest()


def _valid_placement(result):
    if not isinstance(result, dict) or result.keys() != {'place', 'method', 'inliers', 'total'}:
        return False
    p, n, total = result['place'], result['inliers'], result['total']
    return (isinstance(p, (list, tuple)) and len(p) == 3 and all(map(_number, p)) and p[0] > 0
            and type(n) is int and type(total) is int
            and ((result['method'] == 'sift' and 10 <= n <= total <= 4096)
                 or (result['method'] == 'bounds' and n == total == 0)))


def read_placement(key):
    return _read(key, _valid_placement)


def write_placement(key, result):
    return _write(key, result, _valid_placement)


def read_analysis(key):
    digest = _analysis_key(key)
    return _read(digest, valid_analysis) if digest else None


def write_analysis(key, result):
    digest = _analysis_key(key)
    return _write(digest, result, valid_analysis) if digest else False
