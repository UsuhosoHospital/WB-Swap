"""DDS discovery, conservative face matching, and verified Special K file management."""
from pathlib import Path
import os,re,json,time,uuid,shutil,hashlib,stat
from PIL import Image,ImageChops,ImageStat
import core,leader_ui,card_dds

PROFILE='Shadowverse Worlds Beyond'
NOTICE='비활성화 후 적용 시 스페셜K에서만 파일을 지워 안 보이게 합니다'

_TEXTURE_PARTS = ('SK_Res', 'inject', 'textures')

def _profiles(base):
    return base/'Profiles'/PROFILE, base/PROFILE

def _textures_under(folder, parts):
    # Applying DDS creates missing folders. Discovery must never create them.
    current = folder
    for name in parts:
        current = current/name
        try:
            mode = current.stat().st_mode
        except FileNotFoundError:
            if current.is_symlink():
                raise
            break
        if not stat.S_ISDIR(mode):
            raise ValueError('Special K 경로에 같은 이름의 파일이 있습니다. 폴더를 확인해 주세요.')
    return folder.joinpath(*parts)

def _texture_path(folder):
    name = folder.name.casefold()
    if name == 'textures':
        return folder
    if name == 'inject':
        return _textures_under(folder, _TEXTURE_PARTS[2:])
    if name == 'sk_res':
        return _textures_under(folder, _TEXTURE_PARTS[1:])
    if name == PROFILE.casefold():
        return _textures_under(folder, _TEXTURE_PARTS)
    for profile in _profiles(folder):
        if profile.is_dir():
            return _textures_under(profile, _TEXTURE_PARTS)
    return None

def texture_root(path):
    try:
        folder = Path(path).expanduser().resolve()
        if not path or not folder.is_dir():
            raise ValueError('존재하는 Special K 폴더를 선택해 주세요.')
        target = _texture_path(folder)
    except (OSError, RuntimeError, TypeError) as error:
        raise ValueError('Special K 폴더에 접근할 수 없습니다. 경로를 확인해 주세요.') from error
    if target is None:
        raise ValueError('Special K, 게임 프로필 또는 inject/textures 폴더를 선택해 주세요.')
    return target

def saved_texture_root(value):
    """Restore a custom DDS folder or a known profile awaiting its first DDS."""
    try:
        folder = Path(value).expanduser()
        if not folder.is_absolute() or not folder.name:
            return None
        folder = folder.resolve()
        if not folder.name:
            return None
        if folder.is_dir():
            return _texture_path(folder) or folder
        if folder.name.casefold() == 'textures':
            for parent in folder.parents[:len(_TEXTURE_PARTS)]:
                if parent.is_dir():
                    return folder if _texture_path(parent) == folder else None
    except (OSError, RuntimeError, TypeError, ValueError):
        pass
    return None

def _search_bases():
    home = Path.home()
    local = Path(os.environ.get('LOCALAPPDATA') or home/'AppData/Local')
    yield local/'Programs/Special K'
    yield home/'Documents/My Mods/SpecialK'
    yield home/'OneDrive/Documents/My Mods/SpecialK'
    if os.environ.get('OneDrive'):
        yield Path(os.environ['OneDrive'])/'Documents/My Mods/SpecialK'
    for key in ('PROGRAMFILES', 'PROGRAMFILES(X86)'):
        if os.environ.get(key):
            yield Path(os.environ[key])/'Special K'
    try:
        for user in (Path(home.anchor)/'Windows.old/Users').iterdir():
            yield user/'AppData/Local/Programs/Special K'
    except OSError:
        pass

def discover():
    """Find distinct game profiles without walking drives or writing to them."""
    found = {}
    for base in _search_bases():
        for profile in _profiles(base):
            try:
                if profile.is_dir():
                    target = _textures_under(profile, _TEXTURE_PARTS)
                    found.setdefault(target.resolve(), target)
            except (OSError, RuntimeError, ValueError):
                continue
    return list(found.values())

def rgb(image,size=(16,16)):
    image=image.convert('RGBA');bg=Image.new('RGBA',image.size,'#191f29');bg.alpha_composite(image)
    return bg.convert('RGB').resize(size,Image.Resampling.BILINEAR)

def match_face(paths):
    identities_path=leader_ui.ASSETS/'dds-image-identities.json'
    identities=json.loads(identities_path.read_text(encoding='utf-8')) if identities_path.exists() else {}
    for p in paths:
        with Image.open(p) as source:
            if source.width*source.height>2*1024*1024:continue
            image=source.convert('RGBA');fingerprint=hashlib.sha256(str(image.size).encode()+image.tobytes()).hexdigest()
            lid=identities.get(fingerprint)
            if lid:
                with Image.open(leader_ui.ASSETS/'dds-faces'/f'{lid}.png') as face:return lid,0.0,face.copy()
    refs={}
    for p in (leader_ui.ASSETS/'faces').glob('*.png'):
        with Image.open(p) as im:refs[p.stem]=rgb(im)
    for p in (leader_ui.ASSETS/'dds-faces').glob('*.png'):
        with Image.open(p) as im:refs[p.stem]=rgb(im)
    scores={lid:1.0 for lid in refs};best_crops={}
    candidates=[]
    for p in paths:
        with Image.open(p) as im:candidates.append((min(im.size),im.width*im.height,p))
    # UI headers are more reliable for identity than a disassembled Spine atlas.
    for _,_,p in sorted(candidates)[:2]:
        with Image.open(p) as source:
            image=source.convert('RGBA');image.thumbnail((768,768),Image.Resampling.LANCZOS)
        for angle in (0,180):
            oriented=image.rotate(angle);w,h=oriented.size
            for fraction in (.5,.65,.75,.9,1.0):
                side=max(32,round(min(w,h)*fraction));step=max(8,side//10)
                for y in sorted(set(range(0,h-side+1,step))|{h-side}):
                    for x in sorted(set(range(0,w-side+1,step))|{w-side}):
                        crop=oriented.crop((x,y,x+side,y+side));sample=rgb(crop)
                        for lid,ref in refs.items():
                            score=sum(ImageStat.Stat(ImageChops.difference(sample,ref)).mean)/(3*255)
                            if score<scores[lid]:scores[lid]=score;best_crops[lid]=crop
    ranked=sorted(scores,key=scores.get)
    match_face.last_scores=[(lid,scores[lid]) for lid in ranked[:5]]
    if ranked and scores[ranked[0]]<.065 and scores[ranked[1]]-scores[ranked[0]]>.03:
        return ranked[0],scores[ranked[0]],best_crops[ranked[0]]
    return None,min(scores.values(),default=1),None

def scan(folder,log=lambda s:None):
    if not folder or not Path(folder).is_dir():return []
    groups={}
    for p in Path(folder).rglob('*'):
        if '.wb-swap' not in p.parts and not card_dds.reserved(p,folder) and p.is_file() and p.suffix.lower()=='.dds':groups.setdefault(p.parent,[]).append(p)
    manifest=leader_ui.ASSETS/'dds-known-files.json'
    known=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    saved=core.HOME/'state/dds-identities.json'
    cache=json.loads(saved.read_text(encoding='utf-8')) if saved.exists() else {}
    results=[];leaders={c['id']:c['name'] for c in leader_ui.load_leaders()}
    for package,paths in sorted(groups.items()):
        hashes={str(p):core.digest(p.read_bytes()) for p in paths};key=core.digest(''.join(sorted(hashes.values())).encode())
        lid=cache.get(key,{}).get('leader_id');confidence=cache.get(key,{}).get('score')
        verified={known[p.name]['leader_id'] for p in paths if p.name in known and hashes[str(p)]==known[p.name]['sha256']}
        if len(verified)==1 and all(p.name in known and hashes[str(p)]==known[p.name]['sha256'] for p in paths):lid=verified.pop();confidence=0.0
        if lid not in leaders:
            log('DDS 얼굴 대조 · '+package.name)
            lid,confidence,face=match_face(paths)
            if lid:
                cache[key]=dict(leader_id=lid,score=confidence)
                # Keep the curated framing where available, instead of replacing it
                # with a slightly shifted search window.
                reference=leader_ui.ASSETS/'dds-faces'/f'{lid}.png'
                dest=core.HOME/'state/dds-faces'/f'{lid}.png';dest.parent.mkdir(parents=True,exist_ok=True)
                with Image.open(reference) if reference.exists() else face as im:im.convert('RGBA').resize((63,63),Image.Resampling.LANCZOS).save(dest)
        for p in paths:
            with Image.open(p) as im:size=im.size;im.load()
            results.append(dict(kind='dds',package=str(package.resolve()),source=str(p.resolve()),source_sha=hashes[str(p)],old_hash=p.stem,target_hash=p.stem,stable_name='DDS/'+p.name,leader_id=lid,leader=leaders.get(lid,'미분류'),status='분류 완료' if lid else '확인 필요',error='' if lid else '얼굴을 확실하게 대조하지 못해 자동 적용에서 제외했습니다.',textures=[dict(name=p.name,width=size[0],height=size[1])],match_score=confidence))
    core.write_json(saved,cache)
    return results

def disabled_archive(lid):return core.HOME/'backups/specialk-disabled'/lid

def scan_connected(root,existing=(),mod=''):
    """Recognize verified installed DDS and archived originals without embedding MODs."""
    mixed=card_dds.sources(mod,leaders_only=True)
    manifest=leader_ui.ASSETS/'dds-known-files.json'
    known=json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
    occupied={(i.get('leader_id'),Path(i['source']).name.casefold()) for i in existing if i.get('kind')=='dds'}
    names={c['id']:c['name'] for c in leader_ui.load_leaders()};results=[]
    for name,record in known.items():
        lid=record['leader_id'];sha=record['sha256']
        if (lid,name.casefold()) in occupied:continue
        candidates=[mixed.get(name.casefold()),disabled_archive(lid)/name]
        if root:candidates.append(Path(root)/name)
        import leader_override
        custom=leader_override.location(dict(kind='dds',source=name,package='Special K connected/'+lid,source_sha=sha,stable_name='DDS/'+name))
        if custom.is_file():candidates.append(custom.parent/'original'/name)
        for source in candidates:
            if not source or not source.is_file() or core.digest(source.read_bytes())!=sha:continue
            with Image.open(source) as image:size=image.size
            results.append(dict(kind='dds',package='Special K connected/'+lid,source=str(source.resolve()),source_sha=sha,old_hash=Path(name).stem,target_hash=Path(name).stem,stable_name='DDS/'+name,leader_id=lid,leader=names[lid],status='분류 완료',error='',textures=[dict(name=name,width=size[0],height=size[1])]))
            break
    return results

def ledger_path():return core.HOME/'state/specialk-installed.json'
def ledger():
    p=ledger_path();return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
def key(root,lid):return str(Path(root).resolve()).casefold()+'|'+lid

def target(root,name):
    if not re.fullmatch(r'[0-9a-fA-F]{8}(?:_[0-9a-fA-F]{8})?\.dds',name,re.I):raise ValueError('지원하지 않는 DDS 해시 파일명: '+name)
    root=Path(root).resolve();p=root/name
    if p.resolve().parent!=root:raise ValueError('DDS 대상이 지정 폴더 밖을 가리킵니다.')
    return p

def prepare(root,lid,items,disabled=False):
    if not root:raise ValueError('Special K 폴더를 먼저 지정해주세요.')
    root=Path(root).resolve()
    if root.exists() and not root.is_dir():raise ValueError('Special K 경로가 폴더가 아닙니다.')
    record=ledger().get(key(root,lid),{});old=record.get('files',{})
    requested={Path(i['source']).name:i for i in items};ops=[]
    for name,item in requested.items():
        if core.digest(Path(item['source']).read_bytes())!=item['source_sha']:raise ValueError('DDS 원본이 변경되었습니다. 다시 검색해주세요.')
        target(root,name)
    if not disabled:
        import leader_override
        requested={name:leader_override.effective(i) for name,i in requested.items()}
    for name in sorted(set(old)|set(requested)):
        p=target(root,name);before=core.digest(p.read_bytes()) if p.exists() else None
        item=requested.get(name);expected=old.get(name)
        remove=disabled or item is None
        if remove:
            # Existing identical user-installed DDS can be disabled as well, but
            # never remove a foreign/modified file just because its name matches.
            expected=expected or (item['source_sha'] if item else None)
            if before and before!=expected:raise ValueError('다른 내용의 DDS 파일은 삭제하지 않습니다: '+name)
            if before:ops.append(dict(action='delete',target=str(p),before=before,name=name))
        elif before!=item['source_sha']:
            ops.append(dict(action='copy',target=str(p),before=before,source=item['source'],after=item['source_sha'],name=name))
    return dict(root=str(root),leader_id=lid,disabled=disabled,ops=ops,files={} if disabled else {n:i['source_sha'] for n,i in requested.items()})

def apply(plans,backup_root):
    core.guard_game_closed();records=ledger();copied=deleted=0
    # Revalidate every operation immediately before any mutation.
    for plan in plans:
        for op in plan['ops']:
            p=target(plan['root'],op['name'])
            now=core.digest(p.read_bytes()) if p.exists() else None
            if now!=op['before']:raise ValueError('검사 이후 Special K 파일이 바뀌었습니다: '+op['name'])
            if op['action']=='copy' and core.digest(Path(op['source']).read_bytes())!=op['after']:raise ValueError('DDS 원본이 변경되었습니다.')
    session=Path(backup_root)/('specialk-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
    if any(p['ops'] for p in plans):
        session.mkdir(parents=True)
        # Back up files that will be overwritten. Disabled DDS are permanently
        # unlinked from Special K, while the MOD source remains untouched.
        for plan in plans:
            for op in plan['ops']:
                if op['action']=='copy' and op['before']:
                    dest=session/(plan['leader_id']+'-'+op['name']);shutil.copy2(op['target'],dest)
                    if core.digest(dest.read_bytes())!=op['before']:raise ValueError('DDS 백업 검증 실패')
        core.write_json(session/'operations.json',dict(state='prepared',plans=plans))
    # Drache's installed-only textures must remain recoverable in portable data.
    for plan in plans:
        if plan['leader_id']!='1007':continue
        for op in plan['ops']:
            if op['action']!='delete':continue
            dest=disabled_archive('1007')/op['name'];dest.parent.mkdir(parents=True,exist_ok=True)
            if dest.exists() and core.digest(dest.read_bytes())!=op['before']:raise ValueError('드라이첸 백업에 다른 파일이 있습니다: '+op['name'])
            if not dest.exists():
                temp=dest.with_name(dest.name+'.tmp-'+uuid.uuid4().hex[:8])
                try:shutil.copy2(op['target'],temp);os.replace(temp,dest)
                finally:temp.unlink(missing_ok=True)
            if core.digest(dest.read_bytes())!=op['before']:raise ValueError('드라이첸 백업 검증 실패')
    for plan in plans:
        for op in plan['ops']:
            p=target(plan['root'],op['name'])
            if (core.digest(p.read_bytes()) if p.exists() else None)!=op['before']:raise ValueError('Special K 파일 변경: '+p.name)
            if op['action']=='delete':p.unlink();deleted+=1
            else:
                p.parent.mkdir(parents=True,exist_ok=True);temp=p.with_name(p.name+'.swap-'+uuid.uuid4().hex[:8])
                try:shutil.copyfile(op['source'],temp);os.replace(temp,p)
                finally:temp.unlink(missing_ok=True)
                copied+=1
        records[key(plan['root'],plan['leader_id'])]=dict(files=plan['files'])
        core.write_json(ledger_path(),records)
    if session.exists():core.write_json(session/'operations.json',dict(state='applied',plans=plans))
    return dict(copied=copied,deleted=deleted)

def preview(item):
    if core.digest(Path(item['source']).read_bytes())!=item['source_sha']:raise ValueError('DDS 원본이 변경되었습니다.')
    with Image.open(item['source']) as im:
        image=im.convert('RGBA').transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        size=image.size;image.thumbnail((950,650),Image.Resampling.LANCZOS)
    return [(Path(item['source']).name,size,image)]

def verify_isolated(folder,report):
    import tempfile
    from unittest.mock import patch
    (core.HOME/'tmp').mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as temp:
        temp=Path(temp)
        with patch.object(core,'HOME',temp/'state-root'),patch.object(core,'guard_game_closed'):
            items=scan(folder)
            assert len(items)==5 and all(i['leader_id']=='1503' and i['status']=='분류 완료' for i in items)
            originals={i['source']:core.digest(Path(i['source']).read_bytes()) for i in items}
            root=temp/'Special K/Profiles'/PROFILE/'SK_Res/inject/textures';root.mkdir(parents=True)
            untouched=root/'00000000.dds';untouched.write_bytes(b'unrelated texture')
            copied=apply([prepare(root,'1503',items)],temp/'backups')
            assert copied['copied']==5
            assert all((root/Path(i['source']).name).read_bytes()==Path(i['source']).read_bytes() for i in items)
            assert all(preview(i) for i in items)
            deleted=apply([prepare(root,'1503',items,True)],temp/'backups')
            assert deleted['deleted']==5 and untouched.read_bytes()==b'unrelated texture'
            assert all(core.digest(Path(p).read_bytes())==sha for p,sha in originals.items())
    core.write_json(report,dict(status='passed',files=5,leader_id='1503',image_identity=True,dds_previews=True,copy_count=5,delete_count=5,originals_unchanged=True,unrelated_files_unchanged=True,real_specialk_folder_modified=False))


def verify_drache(folder,report):
    import tempfile
    from unittest.mock import patch
    (core.HOME/'tmp').mkdir(parents=True,exist_ok=True)
    sources=list(Path(folder).glob('*.dds'));originals={p:core.digest(p.read_bytes()) for p in sources}
    with tempfile.TemporaryDirectory(dir=core.HOME/'tmp') as temp:
        temp=Path(temp);root=temp/'Special K/SK_Res/inject/textures';root.mkdir(parents=True)
        for source in sources:shutil.copy2(source,root/source.name)
        other=root/'ABCDEF01.dds';other.write_bytes(b'unrelated')
        with patch.object(core,'HOME',temp/'portable/data'),patch.object(core,'guard_game_closed'):
            items=scan_connected(root);assert len(items)==5 and all(i['leader_id']=='1007' for i in items)
            result=apply([prepare(root,'1007',items,True)],temp/'custom-backup');assert result['deleted']==5
            assert all((disabled_archive('1007')/p.name).read_bytes()==p.read_bytes() for p in sources)
            restored=scan_connected(root);assert len(restored)==5
            result=apply([prepare(root,'1007',restored)],temp/'custom-backup');assert result['copied']==5
            assert all((root/p.name).read_bytes()==p.read_bytes() for p in sources)
            assert other.read_bytes()==b'unrelated'
    assert all(core.digest(p.read_bytes())==sha for p,sha in originals.items())
    core.write_json(report,dict(status='passed',leader_id='1007',files=5,portable_backup=True,disabled_deleted=5,reactivated_restored=5,originals_unchanged=True,real_specialk_folder_modified=False))
