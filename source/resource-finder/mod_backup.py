"""Gather the user's mod sources independently of the current screen and filters."""
from collections import Counter
from datetime import datetime
import os
from pathlib import Path
import re
import stat
import uuid

import backup_zip
import specialk_mods

FOLDER = '모든 모드 백업'
PREFIX = 'WB_Swap_Mods_'
ARCHIVES = {'.zip', '.7z', '.rar'}
BUNDLES = {'.bundle', '.unity3d', '.ab'}


def _error(error):
    raise error


def _checked(path):
    # A subtree can have a link in an intermediate component, e.g. .wb-swap.
    # The selected roots have already been resolved before being joined.
    if path.resolve() != path:
        raise ValueError(f'연결된 파일이나 폴더가 있습니다. 실제 경로를 확인해 주세요. {path}')
    return path


def _walk(folder, excluded=()):
    """Do not follow directory links into unrelated data or silently miss a subtree."""
    try:
        mode = _checked(folder).stat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(mode):
        raise NotADirectoryError(f'백업할 폴더를 확인해 주세요. {folder}')
    for base, dirs, names in os.walk(folder, onerror=_error):
        here = Path(base)
        dirs[:] = sorted(d for d in dirs if here/d not in excluded)
        names.sort()
        for name in [*dirs, *names]:
            path = here/name
            if path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction()):
                raise ValueError(f'연결된 파일이나 폴더가 있습니다. 실제 경로를 확인해 주세요. {path}')
        for name in names:
            yield here/name


def _mod_file(path):
    ext = path.suffix.lower()
    if ext in ARCHIVES:
        return not path.name.casefold().startswith(PREFIX.casefold())
    if ext == '.dds' or ext in BUNDLES:
        return True
    if ext in ('.tmp', '.lock', '.pending', '.before', '.orphan'):
        return False
    # WB bundles can be extensionless or renamed. Include unclassified ones too.
    with path.open('rb') as src:
        return src.read(8) == b'UnityFS\0'


def _directory(value, label):
    path = Path(value).expanduser()
    if not path.is_absolute() or not path.name:
        raise ValueError(f'{label} 경로를 확인해 주세요.')
    return path.resolve()


def collect(*, mod, sk, data, backup, dat=''):
    """Return relative ZIP members and a map for restoring each distinct source."""
    data = Path(data).resolve()
    bundle = _directory(mod, '모드 번들 폴더') if mod else None
    textures = specialk_mods.saved_texture_root(sk) if sk else None
    backup_root = _directory(backup, '백업 폴더')
    destination = _checked(backup_root / FOLDER)
    if bundle and not bundle.is_dir():
        raise FileNotFoundError(f'모드 번들 폴더를 찾을 수 없습니다. {bundle}')
    if sk and not textures:
        raise FileNotFoundError(f'Special K 폴더를 찾을 수 없습니다. {sk}')
    game = Path(dat).resolve() if dat else None
    sources = {'data': data}
    if bundle:
        sources['mod_bundle'] = bundle
    if textures:
        sources['SpecialK/textures'] = textures
    if any(root.is_relative_to(destination) for root in sources.values()):
        raise ValueError('모드 원본이 있는 폴더와 백업 경로를 분리해 주세요.')
    if game and (destination.is_relative_to(game) or any(root.is_relative_to(game) for root in sources.values())):
        raise ValueError('게임 dat 폴더 밖에 모드와 백업 폴더를 지정해 주세요.')

    files = {}
    counts = Counter()

    def add(prefix, path, group):
        key = prefix + '/' + path.relative_to(sources[prefix]).as_posix()
        files[key] = path
        counts[group] += 1

    if bundle:
        hidden = bundle/'.wb-swap'
        for path in _walk(bundle, {hidden, destination, backup_root, game, data, textures}):
            if _mod_file(path):
                if textures and path.is_relative_to(textures) and path.suffix.lower() == '.dds':
                    continue
                add('mod_bundle', path, 'bundle')
        # Include current and past saved slots. Staging files and locks are transient.
        studio = hidden/'leader-studio'
        for path in _walk(studio, {destination}):
            parts = path.relative_to(studio).parts
            if len(parts) < 3 or not parts[0].isdigit() or parts[1] not in ('1', '2', '3', '4', '5'):
                continue
            if len(parts) > 3 and not re.fullmatch('[0-9a-f]{32}', parts[2]):
                continue
            if path.suffix.lower() in {'.json', '.bundle', '.bin', '.dds'}:
                add('mod_bundle', path, 'studio')

    if textures:
        for path in _walk(textures, {destination, game, data, backup_root}):
            if path.suffix.lower() == '.dds':
                add('SpecialK/textures', path, 'special_k')

    for relative, group in (('cards/custom', 'custom_cards'), ('leader-custom', 'custom_leaders'),
                            ('backups/specialk-disabled', 'disabled_special_k')):
        for path in _walk(data/relative, {destination}):
            if path.suffix.lower() in {'.dds', '.bundle'}:
                add('data', path, group)

    if not files:
        raise ValueError('백업할 모드가 없습니다. 모드 번들 또는 Special K 폴더를 확인해 주세요.')

    for relative in ('cards/disabled.json', 'state/specialk-installed.json'):
        path = _checked(data/relative)
        if path.is_file():
            add('data', path, 'settings')
    cards = _checked(data/'cards')
    if cards.is_dir():
        for path in sorted(cards.iterdir()):
            if re.fullmatch(r'pending-[0-9a-f]{16}\.json', path.name) and _checked(path).is_file():
                add('data', path, 'settings')
    # Preserve the content-addressed matching catalog once, including older patches.
    if game and game.name.casefold() == 'dat':
        sources['Persistent'] = game.parent
        disabled = _checked(game.parent/'.wb-swap/cards-disabled.json')
        if disabled.is_file() and 'data/cards/disabled.json' not in files:
            add('Persistent', disabled, 'settings')
    seen = set()
    for prefix in ('mod_bundle', 'Persistent'):
        if prefix not in sources:
            continue
        for path in _walk(sources[prefix]/'.wb-swap/resource-lists', {destination}):
            if path.name not in seen and re.fullmatch(r'[0-9a-f]{64}\.(?:manifest|cards\.json)', path.name):
                add(prefix, path, 'catalog')
                seen.add(path.name)

    info = {'counts': dict(counts), 'locations': {k: str(v) for k, v in sources.items()}}
    return destination, files, info


def create(*, version, selection, progress=None, **folders):
    destination, files, info = collect(**folders)
    created = datetime.now().astimezone()
    target = destination / f'{PREFIX}{created:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.zip'
    info.update(schema=1, version=version, created=created.isoformat(), selection=selection)
    path = backup_zip.write_archive(target, files, info, progress)
    return path, len(files), info['counts'].get('special_k', 0)
