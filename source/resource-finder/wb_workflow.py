"""Patch-wide preflight and portable UI settings helpers."""
from pathlib import Path
import json,time,uuid,os,re,collections,tempfile
import core,leader_ui,specialk_mods
import studio_store

class MultipleInstallations(ValueError):
    def __init__(self,candidates):
        self.candidates=tuple(candidates)
        super().__init__('섀도우버스 설치본이 여러 개입니다. 사용할 설치본을 선택해주세요.')

def is_game_dat(path):
    path=Path(path)
    return path.is_dir() and [p.name.casefold() for p in (path,path.parent,path.parent.parent)]==['dat','persistent','shadowversewb_data']

def _fixed_drives():
    if os.name!='nt':return []
    import ctypes
    api=ctypes.windll.kernel32
    mask=api.GetLogicalDrives()
    drives=[Path(chr(65+n)+':\\') for n in range(26) if mask & (1<<n)]
    return [d for d in drives if api.GetDriveTypeW(str(d))==3]

def _steam_roots():
    if os.name=='nt':
        import winreg
        for hive,key,value in (
            (winreg.HKEY_CURRENT_USER,r'Software\Valve\Steam','SteamPath'),
            (winreg.HKEY_LOCAL_MACHINE,r'Software\WOW6432Node\Valve\Steam','InstallPath'),
            (winreg.HKEY_LOCAL_MACHINE,r'Software\Valve\Steam','InstallPath')):
            try:
                with winreg.OpenKey(hive,key) as handle:
                    path=winreg.QueryValueEx(handle,value)[0]
                    if isinstance(path,str) and path:yield Path(path)
            except OSError:pass
    for key in ('ProgramFiles(x86)','ProgramFiles'):
        if os.environ.get(key):yield Path(os.environ[key])/'Steam'
    for drive in _fixed_drives():
        for name in ('SteamLibrary','Steam','Games/Steam'):yield drive/name

def _steam_libraries(manifest):
    try:
        raw=manifest.read_text(encoding='utf-8-sig')
    except (OSError,ValueError):return
    for value in re.findall(r'"path"\s*"([^"\r\n]+)"',raw,re.I):
        library=Path(value.replace('\\\\','\\'))
        if library.is_absolute():yield library

def _steam_games():
    visited=set()
    for root in _steam_roots():
        if root in visited:continue
        visited.add(root)
        yield root/'steamapps/common/ShadowverseWB'
        for library in _steam_libraries(root/'steamapps/libraryfolders.vdf'):
            if library!=root:yield library/'steamapps/common/ShadowverseWB'

def _epic_games():
    program_data=os.environ.get('ProgramData')
    if program_data:
        epic=Path(program_data)/'Epic'
        installed=epic/'UnrealEngineLauncher/LauncherInstalled.dat'
        manifests=epic/'EpicGamesLauncher/Data/Manifests'
        try:items=sorted(manifests.glob('*.item'))
        except OSError:items=[]
        for path in [installed,*items]:
            try:info=json.loads(path.read_text(encoding='utf-8-sig'))
            except (OSError,ValueError):continue
            if not isinstance(info,dict):continue
            records=info.get('InstallationList') if path==installed else [info]
            if not isinstance(records,list):continue
            for record in records:
                if not isinstance(record,dict) or record.get('bIsIncompleteInstall'):continue
                value=record.get('InstallLocation')
                if isinstance(value,str) and value and Path(value).is_absolute():yield Path(value)
    roots=[Path(os.environ[k])/'Epic Games' for k in ('ProgramFiles','ProgramFiles(x86)') if os.environ.get(k)]
    for drive in _fixed_drives():
        roots.extend((drive/'Epic Games',drive/'Games/Epic Games',drive/'EpicGames',drive/'Games',drive))
    for root in roots:
        for folder in (root,root/'Library'):
            try:yield from sorted(folder.glob('Shadowverse*'))
            except OSError:continue

def detect_game_installation():
    """Prefer a playable Steam install over Epic without scanning entire drives."""
    seen=set()
    for candidates in (_steam_games,_epic_games):
        for game in candidates():
            if game in seen or game.anchor.startswith('\\\\'):continue
            seen.add(game)
            try:
                dat=game/'ShadowverseWB_Data/Persistent/dat'
                if (game/'ShadowverseWB.exe').is_file() and is_game_dat(dat):
                    return game.resolve(),dat.resolve()
            except (OSError,ValueError,RuntimeError):continue
    return None

def bundle_record(dat):
    return Path(dat).parent/'.wb-swap'/'mod-folder.json'

def saved_bundle(dat):
    if not dat or not is_game_dat(dat):return ''
    try:
        record=json.loads(bundle_record(dat).read_text(encoding='utf-8'))
        if not isinstance(record,dict) or record.get('schema')!=1:return ''
        path=Path(record['mod_bundle_directory'])
        if path.is_absolute() and path!=Path(path.anchor) and path.is_dir():return str(path)
    except (OSError,ValueError,TypeError,KeyError):pass
    return ''

def remember_bundle(dat,mod,replace=False):
    if not dat or not mod or not is_game_dat(dat):return
    folder=Path(mod)
    if not folder.is_absolute() or folder==Path(folder.anchor) or not folder.is_dir():return
    target=bundle_record(dat)
    if not replace and saved_bundle(dat):return
    core.write_json(target,dict(schema=1,mod_bundle_directory=str(folder)))

def startup_installation(prefs,auto=True):
    folder=prefs.get('game_install_directory',prefs.get('steam_library_directory',''))
    automatic=bool(prefs.get('auto_game_installation',False))
    if auto and (not folder or automatic):
        match=detect_game_installation()
        if match:return str(match[0]),str(match[1]),True
    if folder:
        try:return folder,str(resolve_dat(folder,prefs.get('resolved_game_dat_directory'))),automatic
        except (ValueError,OSError,RuntimeError):pass
    return folder,'',automatic

def find_dat_folders(folder):
    if not folder:raise ValueError('스팀/에픽 설치 폴더를 설정해주세요.')
    root=Path(folder).expanduser().resolve()
    if not root.is_dir():raise ValueError('존재하는 스팀/에픽 설치 폴더를 선택해주세요.')
    # A selected game subdirectory belongs to the closest game installation.
    for parent in (root,*root.parents):
        for candidate in (parent,parent/'Persistent/dat',parent/'ShadowverseWB_Data/Persistent/dat'):
            if is_game_dat(candidate):return [candidate.resolve()]
    found=set();starts=[root]
    # The Steam client can have game libraries on other drives.
    for manifest in (root/'steamapps/libraryfolders.vdf',root/'libraryfolders.vdf'):
        for library in _steam_libraries(manifest):
            candidate=library/'steamapps/common/ShadowverseWB/ShadowverseWB_Data/Persistent/dat'
            if is_game_dat(candidate):found.add(candidate.resolve())
    # Epic's launcher and Library may be siblings in the installation folder.
    if root.name.casefold()=='launcher' and (root.parent/'Library').is_dir():starts.append(root.parent/'Library')
    pending=collections.deque((p,0) for p in starts);visited=set()
    skip={'shadowversewb_data','node_modules','.git','$recycle.bin','system volume information','logs','webcache','webcache_4430','shadercache','depotcache','userdata'}
    while pending:
        current,depth=pending.popleft()
        resolved=current.resolve()
        if resolved in visited:continue
        visited.add(resolved)
        if len(visited)>8000:raise ValueError('선택한 폴더의 범위가 너무 넓습니다. Steam·Epic 또는 게임 폴더를 선택해주세요.')
        candidate=current/'ShadowverseWB_Data/Persistent/dat'
        if is_game_dat(candidate):found.add(candidate.resolve());continue
        if depth>=6:continue
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name.casefold() not in skip and entry.is_dir(follow_symlinks=False):pending.append((Path(entry.path),depth+1))
        except OSError:continue
    return sorted(found,key=lambda p:str(p).casefold())

def resolve_dat(folder,preferred_dat=None):
    candidates=find_dat_folders(folder)
    if preferred_dat:
        preferred=Path(preferred_dat).resolve()
        if preferred in candidates:return preferred
    if len(candidates)==1:return candidates[0]
    if len(candidates)>1:raise MultipleInstallations(candidates)
    raise ValueError('섀도우버스 dat 폴더를 찾지 못했습니다. 스팀/에픽 설치 폴더, 게임 폴더 또는 그 안의 폴더를 선택해주세요.')

def studio_order(mod,lid,folders=()):
    """Read the latest numbered package layout, even after a fresh library scan."""
    if not mod or not str(lid).isdigit():return folders
    root=Path(mod)/'.wb-swap/leader-studio'/str(lid)
    latest=-1
    order=None
    vacated={}
    try:
        if not root.is_absolute() or not root.is_dir():return folders
    except (OSError,ValueError):return folders
    for slot in range(1,6):
        marker=root/str(slot)/'change.json'
        try:
            data=json.loads(marker.read_text('utf-8-sig'))
            if not isinstance(data,dict) or data.get('leader_id')!=lid or data.get('slot')!=slot:continue
            layout=data.get('order')
            if not isinstance(layout,list) or len(layout)>5 or not all(isinstance(f,str) for f in layout):continue
            if data.get('removed') and slot<=len(layout):vacated[slot-1]=layout[slot-1]
            stamp=data.get('order_time')
            if stamp is None:stamp=marker.stat().st_mtime_ns
            if type(stamp) is int and stamp>latest:
                latest,order=stamp,layout
        except (OSError,ValueError):continue
    if order is None:return folders
    # Retain packages registered after the snapshot without duplicating a moved entry.
    order.extend(['']*max(0,min(5,len(folders))-len(order)))
    known={Path(f) for f in order if f}
    for i,folder in enumerate(folders[:5]):
        if folder and (not order[i] or vacated.get(i)==order[i]) and Path(folder) not in known:
            order[i]=folder
            known.add(Path(folder))
    return order

def place_variants(variants,folders,reserved=(),previous=()):
    """Pin known packages first. New packages can only fill unclaimed, unsaved slots."""
    slots=[dict(folder=f,items=[]) for f in folders[:5]]
    slots.extend(dict(folder='',items=[]) for _ in range(5-len(slots)))
    by_folder={Path(v['folder']):i for i,v in enumerate(slots) if v['folder']}
    new=[]
    for variant in variants:
        i=by_folder.get(Path(variant['folder']))
        if i is None or slots[i]['items']:new.append(variant)
        else:slots[i]=variant
    # Deduplication may choose a different folder for a byte-identical copy.
    def identity(v):
        return tuple((r['stable_name'],r['source_sha']) for r in v['items'])
    aliases={identity(v):i for i,v in enumerate(previous) if v['items']}
    remaining=[]
    for variant in new:
        i=aliases.get(identity(variant)) if aliases else None
        if i is not None and not slots[i]['items']:slots[i]=variant
        else:remaining.append(variant)
    free=[i for i,v in enumerate(slots) if not v['items'] and i+1 not in reserved]
    for i,variant in zip(free,remaining):slots[i]=variant
    while slots and not slots[-1]['items'] and len(slots) not in reserved:slots.pop()
    return slots,max(0,len(remaining)-len(free))

def ordered_variants(items,lid,folders=()):
    studio=collections.defaultdict(list)
    errors={}
    regular=[]
    for item in items:
        if item.get('leader_id')!=lid:continue
        if not item.get('studio_slot'):regular.append(item)
        elif item.get('studio_error') and item['studio_slot'] in range(1,6):
            errors[item['studio_slot']]=item['studio_error']
        elif item.get('status')=='분류 완료' and item['studio_slot'] in range(1,6):
            studio[item['studio_slot']].append(item)
    variants,_=place_variants(leader_ui.variants_for(regular,lid),folders,set(studio)|set(errors))
    # Keep the underlying package order, including when a numbered save masks a package.
    for number,saved in studio.items():
        variants[number-1]['items']=saved
    for number,error in errors.items():
        variants[number-1]=dict(folder=variants[number-1]['folder'],items=[],error=error)
    return variants

def available_slot(variants,index):
    return isinstance(index,int) and 0<=index<len(variants) and bool(variants[index]['items'])

def selected_slot(variants,index):
    if isinstance(index,int) and 0<=index<len(variants) and variants[index].get('error'):return index
    if available_slot(variants,index):return index
    return next((i for i,v in enumerate(variants) if v['items']),
                next((i for i,v in enumerate(variants) if v.get('error')),0))

import card_dds,leader_batch

def apply_enabled(catalog,base,items,disabled,slots,folders,backup_root,log=lambda s:None,dds_root=None,card_base=None,sessions=None,confirm=None):
    """Prepare every enabled leader before a single write; keep per-leader restores."""
    core.guard_game_closed()
    root=core.HOME/'staging'
    root.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=root,prefix='auto-') as folder:
        return _apply_enabled(catalog,base,items,disabled,slots,folders,backup_root,log,dds_root,card_base,Path(folder),sessions or {},confirm)

def _apply_enabled(catalog,base,items,disabled,slots,folders,backup_root,log,dds_root,card_base,stage,sessions,confirm):
    restores={};skipped=[]
    studio_errors={};active_studio=[]
    all_plans=[];groups={};targets=set();dds_plans=[];dds_groups={}
    ids={i.get('leader_id') for i in items if i.get('leader_id')}
    for lid in sorted(ids | (set(disabled) & sessions.keys())):
        variants=ordered_variants(items,lid,folders.get(lid,[]))
        if not variants:
            if lid in disabled and sessions.get(lid) and catalog is not None:
                path=Path(sessions[lid])
                if not path.is_file():skipped.append(lid);continue
                prepared=core.prepare_restore(catalog,path)
                leader_batch.check_owner(catalog,lid,prepared[1])
                restores[lid]=prepared
            continue
        selected=selected_slot(variants,slots.get(lid,0))
        if variants[selected].get('error'):
            studio_errors[lid]=variants[selected]['error']
            skipped.append(lid)
            log(studio_errors[lid])
            continue
        selected_items=variants[selected]['items']
        for row in selected_items:
            if row.get('studio_slot'):
                studio_store.guard_active(row)
                active_studio.append(row)
        dds=[i for i in selected_items if i.get('kind')=='dds']
        if dds:
            dds_plan=specialk_mods.prepare(dds_root,lid,dds,lid in disabled);dds_plans.append(dds_plan)
            dds_groups[lid]=[dict(status='이미 적용됨' if lid not in disabled else '비활성화 선택',stable_name=i['stable_name'],target=str(specialk_mods.target(dds_root,Path(i['source']).name))) for i in dds]
        if lid in disabled:
            if len(dds)!=len(selected_items) or (catalog is not None and sessions.get(lid)):
                path=sessions.get(lid)
                if not path or not Path(path).is_file():skipped.append(lid)
                else:
                    prepared=core.prepare_restore(catalog,path)
                    leader_batch.check_owner(catalog,lid,prepared[1])
                    restores[lid]=prepared
            continue
        plans=[]
        for item in selected_items:
            if item.get('kind')=='dds':continue
            log(f'자동 적용 검사 · {lid} · {item["stable_name"]}')
            plan=core.prepare(catalog,item,base,stage)
            if plan.get('error') or plan.get('status')=='확인 필요':raise ValueError('자동 적용 검사 실패: '+item['stable_name'])
            if plan['target'] in targets:raise ValueError('서로 다른 MOD가 같은 대상 파일을 변경합니다: '+plan['target'])
            targets.add(plan['target']);plans.append(plan)
        if plans:groups[lid]=plans;all_plans.extend(plans)
    result=dict(leaders=len(groups),changed=sum(p['status']=='적용 준비 완료' for p in all_plans),same=sum(p['status']=='이미 적용됨' for p in all_plans),cleaned=sum(bool(p.get('cleanup')) for p in all_plans),sessions={},plans=groups)
    protected={Path(i['source']).name for i in items if i.get('kind')=='dds'}
    protected.update(op['name'] for plan in dds_plans for op in plan['ops'])
    cards=card_dds.prepare(card_base,dds_root,protected)
    result.update(restored=list(restores),skipped=skipped,studio_errors=studio_errors)
    operations=[op for plan in dds_plans for op in plan['ops']]
    counts=dict(replace=result['changed'],same=result['same'],restore=sum(len(v[2]) for v in restores.values()),
                skipped=len(skipped),clean=result['cleaned'],copy=sum(op['action']=='copy' for op in operations),
                delete=sum(op['action']=='delete' for op in operations),generic=sum(a!=b for _,_,a,b in cards),
                studio_errors=dict(studio_errors))
    if confirm and not confirm(counts):
        result['cancelled']=True
        return result
    # A confirmation dialog can remain open while another process saves the slot.
    for row in active_studio:
        studio_store.guard_active(row)
    batch=leader_batch.Batch(backup_root)
    batch.collect(all_plans,restores,dds_plans,cards)
    with batch as backup_root:
        # core validates all hashes and backs up all changes before touching the game.
        session=core.apply_plan(catalog,all_plans,backup_root) if all_plans else None
        if session:
            import json
            record=json.loads(Path(session).read_text(encoding='utf-8'))
            for lid,plans in groups.items():
                names={p['stable_name'] for p in plans};old={p['cleanup']['path'] for p in plans if p.get('cleanup')}
                subset=dict(record);subset['plans']=[p for p in record['plans'] if p['stable_name'] in names];subset['cleanups']=[p for p in record.get('cleanups',[]) if p['path'] in old]
                if not subset['plans'] and not subset['cleanups']:continue
                leader_batch.retain_original(catalog,lid,subset,sessions.get(lid))
                subset['completed']=list(range(len(subset['plans'])));subset['cleanup_completed']=list(range(len(subset['cleanups'])));subset['leader_id']=lid;subset['batch_session']=str(session)
                child=Path(session).with_name(f'leader-{lid}.json');core.write_json(child,subset);result['sessions'][lid]=str(child)
            core.write_json(Path(session).with_name('leader-sessions.json'),result['sessions'])
        for path,_,_ in restores.values():core.restore(catalog,path)
        dds_result=specialk_mods.apply(dds_plans,backup_root) if dds_plans else dict(copied=0,deleted=0)
        result['cards']=card_dds.apply(cards,backup_root)
        result['dds']=dds_result;result['leaders']=len(set(groups)|set(dds_groups)|set(restores));result['plans'].update(dds_groups)
        return result
    


# Keep session records and recovery files in the local profile. Mirror only UI choices.
MIRROR_FIELDS={'hide_male_animals':bool,'show_unowned':bool,'color_unowned':bool,
               'selected_mod_slots':dict,'leader_mod_folders':dict,'disabled':list,
               'backup_directory':str,'special_k_directory':str,'mod_bundle_directory':str}

def mirror_preferences(dat,prefs):
    if not dat or not is_game_dat(dat):return
    data={k:prefs[k] for k in MIRROR_FIELDS if k in prefs}
    path=bundle_record(dat).with_name('app-settings.json')
    record=dict(schema=1,settings=data)
    try:
        if json.loads(path.read_text(encoding='utf8'))==record:return
    except (OSError,ValueError):pass
    core.write_json(path,record)

def load_preferences(dat,prefs,local_path):
    if not dat or not is_game_dat(dat):return prefs
    path=bundle_record(dat).with_name('app-settings.json')
    try:
        if prefs and local_path.exists() and local_path.stat().st_mtime_ns>=path.stat().st_mtime_ns:return prefs
        record=json.loads(path.read_text(encoding='utf8'))
        if not isinstance(record,dict) or record.get('schema')!=1:return prefs
        data=record.get('settings')
        if not isinstance(data,dict):return prefs
        result=prefs.copy()
        for key,kind in MIRROR_FIELDS.items():
            v=data.get(key)
            if type(v) is not kind:continue
            if kind is str and v:
                if not Path(v).is_absolute() or not Path(v).name:continue
                if key=='special_k_directory' and not specialk_mods.saved_texture_root(v):continue
                if key=='mod_bundle_directory' and not Path(v).is_dir():continue
            if kind is list and not all(isinstance(x,str) for x in v):continue
            if key=='selected_mod_slots' and not all(type(x) is int and 0<=x<=5 for x in v.values()):continue
            if key=='leader_mod_folders' and not all(isinstance(x,list) and all(isinstance(y,str) for y in x) for x in v.values()):continue
            result[key]=v
        return result
    except (OSError,ValueError,TypeError):return prefs
