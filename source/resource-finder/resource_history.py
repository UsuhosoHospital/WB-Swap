"""Content-addressed snapshots shared across portable installs, outside game dat."""
from collections import defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile


def roots(dat, mod=''):
    folders = [Path(dat).parent]
    if mod and Path(mod).is_dir():
        folders.append(Path(mod))
    return tuple(dict.fromkeys(p / '.wb-swap' / 'resource-lists' for p in folders))


def _store(folders, name, data, log):
    written = False
    for folder in folders:
        try:
            dest = folder / name
            if dest.is_file() and dest.stat().st_size == len(data) and dest.read_bytes() == data:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=folder, suffix='.tmp', delete=False) as f:
                tmp = Path(f.name)
            try:
                tmp.write_bytes(data)
                os.replace(tmp, dest)
                written = True
            finally:
                tmp.unlink(missing_ok=True)
        except OSError as exc:
            log(f'리소스 목록 백업 실패 · {folder} · {exc}')
    return written


def archive(cat, raw, mod, log):
    if sha256(raw).hexdigest() != cat.signature:
        raise ValueError('읽는 도중 패치 목록이 변경되었습니다. 다시 검색해 주세요.')
    if _store(roots(cat.dat, mod), cat.signature + '.manifest', raw, log):
        log(f'리소스 목록 백업 완료 · {len(cat.entries):,}개 · {cat.signature[:12]}')


def _snapshots(cat, mod, suffix, limit, log):
    seen = {cat.signature} if suffix == '.manifest' else set()
    for folder in roots(cat.dat, mod):
        try:
            paths = sorted(folder.glob('*' + suffix))
        except OSError as exc:
            log(f'이전 목록 조회 실패 · {exc}')
            continue
        for path in paths:
            checksum = path.name[:-len(suffix)]
            if not re.fullmatch('[a-f0-9]{64}', checksum) or checksum in seen:
                continue
            try:
                if path.stat().st_size > limit or path.is_symlink():
                    raise ValueError('크기 또는 경로 오류')
                data = path.read_bytes()
                if sha256(data).hexdigest() != checksum:
                    raise ValueError('백업 내용 불일치')
            except (OSError, ValueError) as exc:
                log(f'이전 목록 건너뜀 · {path.name} · {exc}')
                continue
            seen.add(checksum)
            yield checksum, data


def previous_bundles(cat, mod, filenames, log):
    """Resolve exact old file IDs only. A historical path never becomes a write target."""
    wanted = {name for name in filenames if name not in cat.byhash
              and re.fullmatch('[A-Z2-7]{20,40}', name)}
    matches = {}
    if not wanted:
        return matches
    for signature, raw in _snapshots(cat, mod, '.manifest', 16 << 20, log):
        try:
            rows = [e for e in cat.parse_entries(raw) if not e['raw'] and e['hash'] in wanted]
            if any(not isinstance(e.get('name'), str) or e.get('key') is None for e in rows):
                raise ValueError('리소스 정보 누락')
            for entry in rows:
                code = entry['hash']
                prior = matches.setdefault(code, entry)
                if prior is None or (prior['name'], prior['key']) != (entry['name'], entry['key']):
                    matches[code] = None
        except (ValueError, TypeError, KeyError, IndexError, StopIteration, OverflowError, RuntimeError) as exc:
            log(f'이전 목록 형식 오류 · {signature[:12]} · {exc}')
    return matches


def card_sources(cat, mod, slots, files, log):
    """Remember original DDS IDs separately. Neither custom skins nor paths are archived."""
    current = {s.entry['name']: s.filename.lower() for s in slots.values()}
    if not current:
        return {}
    raw = json.dumps(current, sort_keys=True, separators=(',', ':')).encode()
    checksum = sha256(raw).hexdigest()
    _store(roots(cat.dat, mod), checksum + '.cards.json', raw, log)
    unused = set(files).difference(current.values())
    if not unused:
        return {}
    owners = defaultdict(set)
    for sig, data in _snapshots(cat, mod, '.cards.json', 8 << 20, log):
        if sig == checksum:
            continue
        try:
            rows = json.loads(data)
            if not isinstance(rows, dict):
                raise ValueError('잘못된 카드 목록')
            for name, filename in rows.items():
                if (isinstance(filename, str) and filename in unused
                        and re.fullmatch(r'[a-f0-9]{8}\.dds', filename)):
                    owners[filename].add(name)
        except (ValueError, RecursionError) as exc:
            log(f'이전 카드 목록 건너뜀 · {sig[:12]} · {exc}')
    by_name = defaultdict(list)
    for filename, names in owners.items():
        if len(names) == 1:
            by_name[next(iter(names))].append(files[filename])
    return {name: paths[0] for name, paths in by_name.items()
            if name in current and current[name] not in files and len(paths) == 1}
