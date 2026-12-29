"""Read WB Swap's versioned leader packages without modifying either installation."""
import io,os,json,sys
from pathlib import Path
import core,wb_workflow as wf,leader_override,card_mode

def profile():
    home=Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData/Local')/'WB Swap'
    if getattr(sys,'frozen',False):return home
    dirs=[home]+sorted((Path(__file__).resolve().parent.parent/'release').glob('WB_Swap_v*'),reverse=True)
    return next((d for d in dirs if (d/'settings/preferences.json').is_file()),home)

def preferences():
    path=profile()/'settings/preferences.json'
    prefs=json.loads(path.read_text('utf-8-sig')) if path.is_file() else {}
    if not isinstance(prefs,dict):raise ValueError('WB Swap 설정을 확인하세요.')
    # The launcher may have a different selection from the saved profile.
    # An explicitly empty selection must not reopen a previous MOD or SK folder.
    for var,key in (('WB_STUDIO_MOD','mod_bundle_directory'),
                    ('WB_STUDIO_SK','special_k_directory'),
                    ('WB_STUDIO_BACKUP','backup_directory')):
        if var in os.environ or getattr(sys,'frozen',False):
            value=os.environ.get(var,'').strip()
            if value and not Path(value).is_absolute():raise ValueError('WB Swap 폴더 경로를 확인하세요.')
            prefs[key]=value
    return prefs

def configured_dat(prefs):
    # A packaged studio must never autodetect a second installation or consult
    # a stale preference to break a tie between two launcher candidates.
    supplied=os.environ.get('WB_STUDIO_GAME','').strip()
    if getattr(sys,'frozen',False):
        if not supplied or not Path(supplied).is_absolute():
            raise ValueError('WB Swap에서 게임 설치 폴더를 다시 설정하세요.')
        dat=wf.resolve_dat(supplied)
    else:
        folder=supplied or prefs.get('game_install_directory') or prefs.get('steam_library_directory')
        preferred=prefs.get('resolved_game_dat_directory')
        dat=wf.resolve_dat(folder or preferred,preferred) if folder or preferred else wf.startup_installation({})[1]
    if not dat or not wf.is_game_dat(dat):
        raise ValueError('WB Swap에서 게임 설치 폴더를 다시 설정하세요.')
    return Path(dat).resolve()


def _check_folder(root,items,stamp,changes=None):
    """Cheap presence/mtime check. Never infer identities from paths."""
    import stat,card_dds
    skip={'.wb-swap',card_dds.FOLDER.casefold()}
    expected=set()
    for row in items:
        if row.get('studio_slot') or not row.get('source'):continue
        source=Path(row['source'])
        if not source.is_relative_to(root):continue
        parts=source.relative_to(root).parts
        if parts and '..' not in parts and not skip.intersection(x.casefold() for x in parts):
            expected.add(source)
    added=changed=0
    todo=[root]
    while todo:
        with os.scandir(todo.pop()) as entries:
            for entry in entries:
                if entry.name.casefold() in skip:continue
                info=entry.stat(follow_symlinks=False)
                if getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:continue
                if stat.S_ISDIR(info.st_mode):
                    todo.append(entry.path)
                    continue
                path=Path(entry.path)
                if not stat.S_ISREG(info.st_mode) or path.suffix.lower()=='.zip':continue
                if path in expected:
                    expected.remove(path)
                    if info.st_mtime_ns>stamp:
                        changed+=1
                        if changes is not None:changes.add(path)
                    continue
                if path.suffix.lower()!='.dds':
                    with path.open('rb') as file:
                        if file.read(8)!=b'UnityFS\0':continue
                added+=1
                if changes is not None:changes.add(path)
    return added,changed,len(expected)

_notice=''

def cache_warning():
    """Status of the most recent in-memory library, scoped to this studio process."""
    return _notice

def _catalog(settings):
    dat=configured_dat(settings)
    # Explicit manifest suppresses the automatic history archive.
    return core.Catalog.scan(dat,manifest=core.find_manifest(dat))

def _verified_row(cat,path,entry):
    """Same identity checks as core.scan_mods; no cache, key guessing or image export."""
    data=path.read_bytes()
    if not data.startswith(b'UnityFS\0'):raise ValueError('번들 형식 오류')
    env=core.load_bundle(data,core.KNOWN_BASE,entry['key'])
    names=core.objects(env,'AssetBundle')
    stable=entry['name']
    if len(names)!=1 or next(iter(names)).removesuffix('.a')!=stable:
        raise ValueError('목록과 내부 리소스 이름 불일치')
    target=cat.resolve(stable)
    textures=[dict(name=n,width=o.m_Width,height=o.m_Height) for n,o in core.objects(env,'Texture2D').items()]
    if not textures:raise ValueError('이미지 텍스처 없음')
    lid,label=cat.leader(stable)
    return dict(source=str(path),old_hash=path.name,status='분류 완료',stable_name=stable,error='',
                source_sha=core.digest(data),key=entry['key'],base=core.KNOWN_BASE.hex(),textures=textures,
                leader=label,leader_id=lid,target_hash=target['hash'])

def _refresh(cat,root,lid,paths):
    history=core.resource_history.previous_bundles(cat,root,(p.name for p in paths),lambda _:None)
    rows=[];failed=0
    for path in sorted(paths):
        entry=cat.byhash.get(path.name) or history.get(path.name)
        if not entry or entry.get('raw'):
            failed+=1
            continue
        if cat.leader(entry['name'])[0]!=lid:continue
        try:
            if path.resolve()!=path or not path.is_relative_to(root):raise ValueError()
            row=_verified_row(cat,path,entry)
            if path.name not in cat.byhash:row['from_history']=True
            rows.append(row)
        except Exception:
            failed+=1
    cat.ensure_current()
    return rows,failed

def _place(lid,previous,rows,folders,reserved):
    """Preserve old positions even if a whole package vanished; saves win in the server."""
    old,_=wf.place_variants(wf.leader_ui.variants_for(previous,lid),folders,reserved)
    order=[v['folder'] for v in old]+list(folders[len(old):])
    return wf.place_variants(wf.leader_ui.variants_for(rows,lid),order,reserved,old)

def variants(lid,catalog=None):
    global _notice
    _notice=''
    home=profile()
    cache=home/'data/state/mod-library.json'
    settings=preferences()
    if not settings:return []
    stamp=cache.stat().st_mtime_ns if cache.is_file() else 0
    items=json.loads(cache.read_text(encoding='utf-8-sig')) if stamp else []
    if not isinstance(items,list):raise ValueError('모드 목록 형식 오류')
    mod=settings.get('mod_bundle_directory')
    root=Path(mod) if mod else None
    roots=[Path(p).resolve() for p in (mod,settings.get('special_k_directory'),home/'data/backups/specialk-disabled') if p]
    core.HOME=home/'data'
    previous=[];rows=[];changed=set();notes=[]
    if root:
        if root.is_absolute() and not root.anchor.startswith(chr(92)) and root.is_dir():
            try:_check_folder(root,items,stamp,changed)
            except OSError:notes.append('일부 모드 폴더에 접근할 수 없습니다.')
        else:notes.append('모드 번들 폴더를 확인하세요.')
    removed=0;added=set()
    for item in items:
        if item.get('studio_slot') or item.get('leader_id')!=lid or not item.get('source'):continue
        path=Path(item['source']).resolve()
        if not any(path.is_relative_to(r) for r in roots):continue
        previous.append(item)
        if not path.is_file():
            removed+=1
            continue
        if root and path.is_relative_to(root):
            # Detect edits that preserved the old timestamp, but only for this leader.
            try:
                if core.digest(path.read_bytes())!=item['source_sha']:
                    changed.add(path)
                    continue
                changed.discard(path)
            except (OSError,KeyError):
                removed+=1
                continue
        rows.append(item)
    if removed:notes.append(f'없거나 읽지 못한 파일 {removed}개 제외')
    pending={p for p in changed if p.suffix.lower()!='.dds'}
    if changed-pending:notes.append('DDS 변경은 정식 WB Swap에서 다시 검사하세요.')
    if pending:
        try:
            cat=catalog() if catalog else _catalog(settings)
            fresh,failed=_refresh(cat,root,lid,pending)
            for item in fresh:
                if any(x['stable_name']==item['stable_name'] and Path(x['source']).parent.parent==Path(item['source']).parent.parent and x['source_sha']!=item['source_sha'] for x in rows):
                    failed+=1
                    continue
                rows.append(item)
                added.add(item['source'])
            if failed:notes.append(f'확인하지 못한 번들 {failed}개 제외')
        except Exception:
            notes.append('변경된 번들을 확인하지 못했습니다. 정식 WB Swap에서 다시 검사하세요.')
    import studio_save
    reserved=studio_save.reserved_slots(lid)
    folders=wf.studio_order(root,lid,settings.get('leader_mod_folders',{}).get(lid,[]))
    result,skipped=_place(lid,previous,rows,folders,reserved)
    visible=sum(item['source'] in added for n,v in enumerate(result,1) if n not in reserved for item in v['items'])
    if visible:notes.insert(0,f'작업실에서 확인한 번들 {visible}개 반영')
    if skipped:notes.append(f'빈 번호가 없어 새 모드 {skipped}개 제외')
    _notice=' · '.join(notes)
    return result

def describe(v,lid):
    rows=[]
    for i in v['items']:
        name=i['stable_name']
        base=name.split('/')[-1]
        kind='image'
        if name in ('Prefabs/LeaderSkin/class_'+lid,'Prefabs/LeaderSkin/vs_'+lid):
            kind=base.split('_')[0]
        elif 'pict_leader_' in name:kind='portrait'
        elif 'LeaderSkinVs/' in name:kind='still'
        rows.append(dict(resource=name,name=base,kind=kind,custom=bool(leader_override.revision(i))))
    return rows

def original(i):
    p=Path(i['source'])
    if not p.is_file() or core.digest(p.read_bytes())!=i['source_sha']:
        raise ValueError('모드 파일이 변경되었습니다. WB Swap에서 다시 검색한 뒤 작업실을 여세요.')

def source_bytes(item):
    """Capture the exact, validated input once, including WB edits of saved slots."""
    raw=Path(item['source']).read_bytes()
    if core.digest(raw)!=item['source_sha']:
        raise ValueError('모드 파일이 변경되었습니다. 다시 검색한 뒤 열어 주세요.')
    try:
        custom=leader_override.location(item).read_bytes()
    except FileNotFoundError:
        return item,raw,False
    return dict(item,source_sha=core.digest(custom)),custom,True


def assets(i,png):
    item,raw,_=source_bytes(i)
    return decode_assets(item,raw,png)


def decode_assets(i,raw,png):
    if i.get('kind')=='dds':
        if not raw.startswith(b'DDS '):raise ValueError('DDS 헤더 손상')
        return {'input.png':png(card_mode.upright(io.BytesIO(raw)))}
    env=core.load_bundle(raw,bytes.fromhex(i['base']),i['key'])
    name=i['stable_name'].split('/')[-1]
    textures=core.objects(env,'Texture2D')
    if not i['stable_name'].startswith('Prefabs/'):
        if not textures:raise ValueError('이 리소스에는 이미지가 없습니다.')
        return {'input.png':png((textures.get(name) or next(iter(textures.values()))).image)}
    data={n:core.script_bytes(t) for n,t in core.objects(env,'TextAsset').items() if n in (name+'.skel',name+'.atlas')}
    if len(data)!=2 or name not in textures:raise ValueError('모션 구성 파일이 부족합니다.')
    data[name+'.png']=png(textures[name].image)
    return data
