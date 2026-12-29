"""Advisory leader inspection results. Never use cached data as file operations."""
import json
import os
from pathlib import Path
import tempfile

import card_dds
import core

SCHEMA = 1
FILENAME = 'leader-checks.json'


def paths(cat, mod):
    roots = [cat.dat.parent / '.wb-swap']
    if mod and Path(mod).is_dir():
        roots.append(Path(mod) / '.wb-swap')
    return [root / FILENAME for root in roots]


def identity(item):
    import leader_override
    key=(item['stable_name'], item['source_sha'], item['old_hash'])
    rev=leader_override.revision(item)
    return key+(rev,) if rev else key


def eligible(item):
    return (item.get('leader_id') and item.get('status') == '분류 완료'
            and item.get('kind') != 'dds')


def read(path):
    try:
        data = json.loads(path.read_text(encoding='utf8'))
        if (isinstance(data, dict) and data.get('schema') == SCHEMA
                and isinstance(data.get('checks'), dict)):
            return data['checks']
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def valid(result):
    return (isinstance(result, dict)
            and result.get('status') in ('이미 적용됨', '적용 준비 완료')
            and type(result.get('missing_count')) is int and result['missing_count'] >= 0
            and type(result.get('cleanup')) is bool)


def save(path, checks):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf8',
                                     suffix='.tmp', delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(dict(schema=SCHEMA, checks=checks),
                                  ensure_ascii=False, indent=2), encoding='utf8')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def inspect_all(cat, base, items, mod, cancelled=lambda: False, publish=None):
    """Use source digests from scan_mods and stream each distinct target once."""
    stats = dict(reused=0, checked=0, failed=0, warnings=[])
    results = {}
    targets = {}
    files = paths(cat, mod)
    previous = [read(path) for path in files]
    updated = {}

    def fingerprint(path):
        if path not in targets:
            targets[path] = card_dds.fingerprint(path).hex()
        return targets[path]

    cat.ensure_current()
    for item in items:
        if cancelled():
            return results, stats
        if not eligible(item):
            continue
        key = identity(item)
        if key in results:
            continue
        try:
            entry = cat.resolve(item['stable_name'])
            target_sha = fingerprint(cat.path(entry))
            orphan_sha = None
            if item['old_hash'] not in cat.byhash:
                old = cat.path({'hash': item['old_hash']})
                if old.exists():
                    orphan_sha = fingerprint(old)
            # Bind to this resource, not unrelated changes elsewhere in the manifest.
            token = core.digest(json.dumps([key,entry['hash'],target_sha,orphan_sha],
                                            ensure_ascii=False).encode())
            hit = next((db[token] for db in previous if valid(db.get(token))), None)
            if hit is not None:
                stats['reused'] += 1
                summary = {k:hit[k] for k in ('status','cleanup','missing_count')}
            else:
                report = core.prepare(cat, dict(item), base, None)
                if report['before_sha'] != target_sha:
                    raise ValueError('검사 중 설치 파일이 변경되었습니다.')
                summary = {k:report[k] for k in ('status','cleanup','missing_count')}
                stats['checked'] += 1
            updated[token] = summary
        except Exception as exc:
            stats['failed'] += 1
            summary = dict(status='확인 필요',error=str(exc))
        results[key] = summary
        if publish:
            publish(key, summary)
    if cancelled():
        return results, stats
    cat.ensure_current()
    for path, old in zip(files, previous):
        if old == updated:
            continue
        try:
            save(path, updated)
        except OSError as exc:
            stats['warnings'].append(str(exc))
    return results, stats

