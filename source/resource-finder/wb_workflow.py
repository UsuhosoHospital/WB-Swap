"""Patch-wide preflight and portable UI settings helpers."""
from pathlib import Path
import json,time,uuid,os,re,collections
import core,leader_ui,specialk_mods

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

def ordered_variants(items,lid,folders=()):
    variants=leader_ui.variants_for(items,lid)
    order={str(Path(folder).resolve()):i for i,folder in enumerate(folders)}
    variants.sort(key=lambda v:(order.get(v['folder'],len(order)),v['folder']))
    return variants[:5]

import card_dds

def apply_enabled(catalog,base,items,disabled,slots,folders,backup_root,log=lambda s:None,dds_root=None,card_base=None):
    """Prepare every enabled leader before a single write; keep per-leader restores."""
    core.guard_game_closed()
    stage=core.HOME/'staging'/('auto-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
    all_plans=[];groups={};targets=set();dds_plans=[];dds_groups={}
    for lid in sorted({i.get('leader_id') for i in items if i.get('leader_id')}):
        variants=ordered_variants(items,lid,folders.get(lid,[]))
        if not variants:continue
        selected=slots.get(lid,0)
        if not isinstance(selected,int) or not 0<=selected<len(variants):selected=0
        selected_items=variants[selected]['items']
        dds=[i for i in selected_items if i.get('kind')=='dds']
        if dds:
            dds_plan=specialk_mods.prepare(dds_root,lid,dds,lid in disabled);dds_plans.append(dds_plan)
            dds_groups[lid]=[dict(status='이미 적용됨' if lid not in disabled else '비활성화 선택',stable_name=i['stable_name'],target=str(specialk_mods.target(dds_root,Path(i['source']).name))) for i in dds]
        if lid in disabled:continue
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
    if not all_plans and not dds_plans and not cards:return result
    # core validates all hashes and backs up all changes before touching the game.
    session=core.apply_plan(catalog,all_plans,backup_root) if all_plans else None
    if session:
        import json
        record=json.loads(Path(session).read_text(encoding='utf-8'))
        for lid,plans in groups.items():
            names={p['stable_name'] for p in plans};old={p['cleanup']['path'] for p in plans if p.get('cleanup')}
            subset=dict(record);subset['plans']=[p for p in record['plans'] if p['stable_name'] in names];subset['cleanups']=[p for p in record.get('cleanups',[]) if p['path'] in old]
            if not subset['plans'] and not subset['cleanups']:continue
            subset['completed']=list(range(len(subset['plans'])));subset['cleanup_completed']=list(range(len(subset['cleanups'])));subset['leader_id']=lid;subset['batch_session']=str(session)
            child=Path(session).with_name(f'leader-{lid}.json');core.write_json(child,subset);result['sessions'][lid]=str(child)
        core.write_json(Path(session).with_name('leader-sessions.json'),result['sessions'])
    dds_result=specialk_mods.apply(dds_plans,backup_root) if dds_plans else dict(copied=0,deleted=0)
    result['cards']=card_dds.apply(cards,backup_root)
    result['dds']=dds_result;result['leaders']=len(set(groups)|set(dds_groups));result['plans'].update(dds_groups)
    return result

