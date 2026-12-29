from __future__ import annotations
import card_dds
import resource_history
import studio_store
import os,sys,json,hashlib,uuid,re,shutil,threading,collections,copy,time,subprocess,warnings
warnings.filterwarnings("ignore",message="No valid Unity version found.*")
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
ROOT=Path(__file__).resolve().parent
if (ROOT/'deps').exists():sys.path.insert(0,str(ROOT/'deps'))
import msgpack,lz4.block,UnityPy
import bundle_support as bundle
import base_solver,legacy_bundle
UnityPy.config.FALLBACK_UNITY_VERSION='2022.3.21f1'
DEFAULT_DAT=''
DEFAULT_MOD=''
APP_DIR=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else ROOT.parent/'app'
HOME=APP_DIR/'data' if getattr(sys,'frozen',False) else ROOT.parent
KNOWN_BASE=bytes.fromhex('532b4631e4a7b9473e7cfb')

def digest(data):return hashlib.sha256(data).hexdigest()
def write_json(path,value):
    studio_store.atomic_json(path,value)
def read_value(raw):
    u=msgpack.Unpacker(raw=False,strict_map_key=False,max_buffer_size=256*1024*1024);u.feed(raw);value=next(u);return value,u.tell()
def table(raw,end,pair,*,max_size=None):
    v,_=read_value(raw[end+pair[0]:end+pair[0]+pair[1]])
    if isinstance(v,msgpack.ExtType) and v.code==99:
        size,skip=read_value(v.data)
        if max_size and (type(size) is not int or not 0<size<=max_size):
            raise ValueError('리소스 목록 크기 오류')
        v,_=read_value(lz4.block.decompress(v.data[skip:],uncompressed_size=size))
    if not isinstance(v,list):raise ValueError('지원하지 않는 목록 형식')
    return v

def find_manifest(dat,log=lambda s:None):
    candidates=[]
    for bucket in os.scandir(dat):
        if bucket.is_dir():
            for f in os.scandir(bucket.path):
                if f.is_file() and 512*1024<=f.stat().st_size<=16*1024*1024:candidates.append(f.path)
    log(f'패치 파일 목록 찾는 중 · 후보 {len(candidates):,}개')
    def probe(p):
        try:
            with open(p,'rb') as f:head=f.read(64)
            if 0x82<=head[0]<=0x88 and b'asset' in head:
                raw=Path(p).read_bytes();toc,end=read_value(raw)
                if isinstance(toc,dict) and 'asset' in toc and 'raw_asset' in toc:return p
        except (OSError,ValueError,StopIteration):pass
    with ThreadPoolExecutor(max_workers=8) as pool:found=[p for p in pool.map(probe,candidates) if p]
    if not found:raise ValueError('이 dat 폴더에서 게임 파일 목록을 찾지 못했습니다.')
    return Path(max(found,key=lambda p:Path(p).stat().st_mtime_ns))

class Catalog:
    def __init__(self,dat,manifest,entries,labels=None):
        self.dat=Path(dat).resolve();self.manifest=Path(manifest);self.entries=entries
        self.signature=digest(self.manifest.read_bytes());self.labels=labels or {}
        self.byname=collections.defaultdict(list);self.byhash={}
        for e in entries:self.byname[e['name']].append(e);self.byhash[e['hash']]=e
    @staticmethod
    def parse_entries(raw):
        toc,end=read_value(raw);entries=[]
        for name,fields in [('asset',['name','hash','asset_id','all_deps','key','size','category','group','checksum']),('raw_asset',['name','hash','size','category','flag','key'])]:
            for row in table(raw,end,toc[name],max_size=64<<20):
                e=dict(zip(fields,row)) if isinstance(row,list) else dict(row);e['raw']=name=='raw_asset';entries.append(e)
        return entries
    @classmethod
    def scan(cls,dat,log=lambda s:None,manifest=None,*,mod=''):
        path=Path(manifest) if manifest else find_manifest(dat,log)
        raw=path.read_bytes()
        entries=cls.parse_entries(raw)
        obj=cls(dat,path,entries)
        if manifest is None and entries:
            resource_history.archive(obj,raw,mod,log)
        try:
            master=obj.resolve('Master/mastermemory.bytes');data=obj.path(master).read_bytes();mt,me=read_value(data)
            translations=dict(table(data,me,mt['MasterTextLabel']))
            for row in table(data,me,mt['LeaderSkinMaster']):obj.labels[str(row[0])]=translations.get(f'LSPT_N{row[0]}',row[1])
        except Exception:obj.labels={'1224':'루미오르'}
        log(f'현재 패치 목록 {len(entries):,}개 · 리더 {len(obj.labels)}명')
        return obj
    def path(self,e):
        if not re.fullmatch(r'[A-Z2-7]{20,40}',e['hash']):raise ValueError('올바르지 않은 리소스 해시')
        return self.dat/e['hash'][:2]/e['hash']
    def resolve(self,name):
        rows=[e for e in self.byname.get(name,[]) if e.get('category')=='All'] or self.byname.get(name,[])
        if len(rows)!=1:raise ValueError('현재 패치에서 대상을 유일하게 찾지 못했습니다: '+name)
        return rows[0]
    def leader(self,name):
        for token in re.findall(r'(?<!\d)(1\d{3})(?!\d)',name):
            if token in self.labels:return token,self.labels[token]
        return '', '기타'
    def ensure_current(self):
        if digest(self.manifest.read_bytes())!=self.signature:raise ValueError('검사 중 패치 목록이 변경되었습니다. 패치 재검색부터 실행하세요.')

def verify_base(catalog,base):
    tested=0
    for e in catalog.entries:
        if e.get('category')!='All' or not 2000<e.get('size',0)<100000:continue
        p=catalog.path(e)
        if not p.exists():continue
        try:
            if not bundle.verify_bundle(str(p),base,e['key'])['ok']:return False
            tested+=1
            if tested>=2:return True
        except Exception:continue
    return False

def get_base(catalog,log=lambda s:None):
    cache=HOME/'state'/'base-key.json'
    if cache.exists():
        saved=json.loads(cache.read_text(encoding='utf-8'))
        candidate=bytes.fromhex(saved['base'])
        if saved.get('signature')==catalog.signature and verify_base(catalog,candidate):return candidate
    if verify_base(catalog,KNOWN_BASE):base=KNOWN_BASE
    else:
        log('이번 패치의 암호화 키 계산 중 · 게임 파일은 읽기만 합니다')
        rows=[]
        def probe(e):
            try:
                p=catalog.path(e);info=bundle.parse_bundle(str(p));nodes=info['nodes']
                return dict(p=str(p),n=e['name'],k=e['key'],ds=info['data_start'],n0=nodes[0],pre=repr([(n[0],n[1]) for n in nodes]))
            except Exception:return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            for row in pool.map(probe,[e for e in catalog.entries if e.get('category')=='All']):
                if row:rows.append(row)
        pairs=base_solver.pick_pairs(rows,80);base=None
        for length in range(2,65):
            eqs,used=base_solver.build_rows(pairs,length*8)
            if len(eqs)<64:continue
            piv,solution,null,ok=base_solver.gauss(eqs,length*8)
            if not ok or len(null)>12:continue
            for combo in range(1<<len(null)):
                v=solution
                for i,free in enumerate(null):
                    if combo>>i&1:v^=free
                candidate=v.to_bytes(length,'little')
                if base_solver.verify(candidate,rows):base=candidate;break
            if base:break
        if not base:raise ValueError('이번 패치의 키를 검증하지 못해 교체를 중단했습니다.')
    write_json(cache,dict(signature=catalog.signature,base=base.hex()));return base

def load_bundle(data,base,key):return UnityPy.load(bundle.decrypt_bytes(data,base,key))

def preview_textures(item):
    from PIL import Image
    raw=Path(item['source']).read_bytes()
    if digest(raw)!=item['source_sha']:raise ValueError('MOD 원본이 변경되었습니다. 다시 검색해주세요.')
    env=load_bundle(raw,bytes.fromhex(item['base']),item['key']);images=[]
    for name,texture in objects(env,'Texture2D').items():
        image=texture.image.convert('RGBA');size=image.size
        image.thumbnail((950,650),Image.Resampling.LANCZOS);images.append((name,size,image))
    return images
def objects(env,kind):
    result={}
    for o in env.objects:
        if o.type.name==kind:
            value=o.read()
            if value.m_Name in result:raise ValueError('중복된 내부 리소스 이름: '+value.m_Name)
            result[value.m_Name]=value
    return result

def atlas_layout(env):
    out={}
    for name,ob in objects(env,'TextAsset').items():
        if name.endswith('.atlas'):
            data=ob.m_Script;out[name]=digest(data.encode('utf-8','surrogateescape') if isinstance(data,str) else bytes(data))
    return out

def _studio_error(folder, reason):
    lid, slot = folder.parent.name, int(folder.name)
    message = f'스킨 작업실 {lid} {slot}번 읽기 실패 · {reason}'
    # Preserve the reservation. Removing this row would silently unmask an import.
    return dict(leader_id=lid, studio_slot=slot, source=str(folder/'current.json'),
                package=str(folder), stable_name='', source_sha='', old_hash='',
                status='확인 필요', error=message, studio_error=message)


def _studio_rows(catalog, folder):
    lid, slot = folder.parent.name, int(folder.name)
    revision = studio_store.ensure_present(folder)
    if not revision:
        return []
    path = studio_store.plain(folder/revision, directory=True)
    items = studio_store.json_file(path/'items.json')
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise ValueError('저장된 모드 항목 수 오류')
    # Older standalone WB packages contain only items and the packaged assets.
    if any((path/name).exists() for name in ('integrity.json','rows.json','index.json','state.bin')):
        studio_store.editor_layout(path,items,verify=True)
    names = set()
    for item in items:
        source = studio_store.check_item(path, item, lid, slot)
        if not isinstance(item['old_hash'],str) or not isinstance(item.get('target_hash',''),str):
            raise ValueError('리소스 해시 오류')
        name = item['stable_name']
        if name in names:
            raise ValueError('중복 리소스')
        names.add(name)
        if studio_store.digest_file(source) != item['source_sha']:
            raise ValueError('저장한 파일이 변경되었습니다.')
        if item.get('kind') == 'dds':
            item.setdefault('target_hash', source.stem)
        elif catalog is not None:
            item['target_hash'] = catalog.resolve(name)['hash']
        item.update(source=str(source), package=str(folder))
    if studio_store.pointer(folder) != revision:
        raise ValueError('읽는 중에 모드가 변경되었습니다. 다시 확인하세요.')
    return items


def _studio_folders(root):
    # change.json also catches a missing current.json after an interrupted write.
    return sorted({p.parent for name in ('current.json', 'change.json')
                   for p in root.glob('1[0-9][0-9][0-9]/[1-5]/' + name)})


def studio_items(catalog,modroot,log=lambda s:None,*,only=None):
    """A full scan quarantines damaged slots. A single-slot read stays strict."""
    root=Path(modroot).resolve()/'.wb-swap'/'leader-studio'
    if only is None:
        folders=_studio_folders(root)
    else:
        lid,slot=only
        if not re.fullmatch(r'1[0-9]{3}',lid) or type(slot) is not int or not 1<=slot<=5:
            raise ValueError('리더 또는 모드 번호 오류')
        folders=[root/lid/str(slot)]
    results=[]
    for folder in folders:
        try:
            rows=_studio_rows(catalog,folder)
            if only is not None and not rows:
                raise ValueError('현재 저장본이 없습니다.')
        except studio_store.ERRORS as exc:
            error=_studio_error(folder,exc)
            if only is not None:
                raise ValueError(error['error']) from exc
            results.append(error)
            log(error['error'])
        else:
            if rows:
                results.extend(rows)
                log(f'스킨 작업실 · {folder.parent.name} · {folder.name}번 · {len(rows)}개')
    return results

# rows=None keeps a revision just verified by a concurrent startup scan.
# rows=[] removes a slot. A nonempty list replaces it.
StudioChange=collections.namedtuple('StudioChange','token rows removed')

def _studio_stamp(path):
    try:
        stat=path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino,stat.st_mtime_ns,stat.st_size


def studio_changes(catalog,modroot,seen,library):
    """Observe both publications, including a commit interrupted before its notice."""
    modroot=Path(modroot).resolve()
    root=modroot/'.wb-swap'/'leader-studio'
    changes={};errors=[]
    known=collections.defaultdict(list)
    for row in library:
        if row.get('studio_slot'):
            known[row.get('leader_id'), row['studio_slot']].append(row)
    folders=set(_studio_folders(root))
    for lid, slot in known:
        if re.fullmatch(r'1[0-9]{3}',str(lid)) and type(slot) is int and 1 <= slot <= 5:
            folders.add(root/str(lid)/str(slot))
    for folder in sorted(folders):
        key=lid,slot=folder.parent.name,int(folder.name)
        marker=folder/'change.json'
        pointer=folder/'current.json'
        try:
            token=(_studio_stamp(marker),_studio_stamp(pointer))
            if token == seen.get(key):
                continue
            removed=set()
            if token[0] is not None:
                event=studio_store.json_file(marker)
                if (not isinstance(event,dict) or not re.fullmatch('[0-9a-f]{32}',event['change'])
                        or event['leader_id']!=lid or type(event['slot']) is not int or event['slot']!=slot
                        or event['action'] not in ('save','delete') or not isinstance(event['removed'],list)):
                    raise ValueError('변경 기록 형식 오류')
                for name in event['removed']:
                    file=Path(name)
                    if file.is_relative_to(modroot) and '..' not in file.parts and not file.is_file():
                        removed.add(file)
                if event['action']=='delete' and token[1] is None:
                    changes[key]=StudioChange(token,[],removed)
                    continue
            revision=studio_store.ensure_present(folder)
            if not revision:
                raise ValueError('현재 저장 기록을 찾을 수 없습니다.')
            # The initial full scan has already checked these exact files.
            current=known.get(key,[])
            if (catalog is not None and key not in seen and current
                    and all(not i.get('studio_error') and Path(i['source']).parent == folder/revision
                            for i in current)):
                changes[key]=StudioChange(token,None,removed)
                continue
            rows=studio_items(catalog,modroot,only=key)
            if token != (_studio_stamp(marker),_studio_stamp(pointer)):
                continue  # Concurrent publication. Retry on the next poll.
            changes[key]=StudioChange(token,rows,removed)
        except studio_store.ERRORS as exc:
            error=_studio_error(folder,exc)
            errors.append(error['error'])
            if not any(i.get('studio_error')==error['error'] for i in known.get(key,())):
                # Do not acknowledge the marker. A repair of the same file must be retried.
                changes[key]=StudioChange(None,[error],set())
    return changes,errors

def scan_mods(catalog,modroot,base,log=lambda s:None):
    files=[p for p in Path(modroot).rglob('*') if not card_dds.reserved(p,modroot) and '.wb-swap' not in p.parts and p.is_file() and p.suffix.lower() not in ('.zip','.dds')]
    legacy_bundle.BASE=base;templates=collections.defaultdict(set);results=[]
    saved_path=HOME/'state'/'mod-library.json'
    try:saved=json.loads(saved_path.read_text(encoding='utf-8'))
    except (OSError,ValueError):saved=[]
    known={item.get('source_sha'):item for item in saved if isinstance(item,dict) and not item.get('studio_slot') and item.get('stable_name') and item.get('key') is not None} if isinstance(saved,list) else {}
    # Collect known compression prefixes from this MOD set, without rendering images.
    for p in files:
        e=catalog.byhash.get(p.name)
        if not e:continue
        try:
            data=p.read_bytes();off,ci,ui,ct=legacy_bundle.header(data);plain=bundle.decrypt_bytes(data,base,e['key']);comp=plain[off:off+ci]
            if legacy_bundle.valid_info(legacy_bundle.decomp(comp,ui,ct),ui):templates[ct].add(comp[:8])
        except Exception:pass
    history=None
    for index,p in enumerate(files):
        log(f'MOD 내부 이름 확인 · {index+1}/{len(files)} · {p.name}')
        item=dict(source=str(p),old_hash=p.name,status='확인 필요',stable_name='',error='')
        try:
            with p.open('rb') as src:
                if src.read(8)!=b'UnityFS\0':continue
                src.seek(0)
                item['source_sha']=hashlib.file_digest(src,'sha256').hexdigest()
            previous=known.get(item['source_sha'])
            if previous and previous['stable_name'] in catalog.byname:
                item.update({k:previous[k] for k in ('stable_name','key','base','textures','leader','leader_id')})
                if previous.get('from_history'):item['from_history']=True
                if previous.get('resource_warning'):item['resource_warning']=previous['resource_warning']
                entry=catalog.resolve(item['stable_name']);item['target_hash']=entry['hash'];item['status']='분류 완료'
                results.append(item);continue
            data=p.read_bytes()
            e=catalog.byhash.get(p.name)
            archived=None
            if not e:
                if history is None:
                    history=resource_history.previous_bundles(catalog,modroot,(f.name for f in files),log)
                archived=history.get(p.name)
                if p.name in history and not archived:
                    raise ValueError('이전 목록에 서로 다른 연결 정보가 있어 자동 연결을 생략했습니다.')
                if archived:catalog.resolve(archived['name'])
            source_entry=e or archived
            key=source_entry['key'] if source_entry else legacy_bundle.recover(data,templates)
            if key is None:raise ValueError('현재 및 백업된 이전 목록에서 확인하지 못했습니다. 해당 MOD 제작 당시의 리소스 목록이 필요합니다.')
            env=load_bundle(data,base,key);names=objects(env,'AssetBundle')
            if len(names)!=1:raise ValueError('내부 번들 이름이 유일하지 않습니다.')
            stable=next(iter(names)).removesuffix('.a')
            if archived and next(iter(names))!=archived['name']+'.a':
                raise ValueError('이전 목록과 MOD 내부 리소스 이름이 달라 자동 연결을 생략했습니다.')
            entry=catalog.resolve(stable)
            item['textures']=[dict(name=n,width=o.m_Width,height=o.m_Height) for n,o in objects(env,'Texture2D').items()]
            if not item['textures']:raise ValueError('이미지 텍스처가 없는 번들입니다.')
            item.update(stable_name=stable,key=key,base=base.hex(),target_hash=entry['hash'],leader=catalog.leader(stable)[1],leader_id=catalog.leader(stable)[0],status='분류 완료')
            if archived:
                item['from_history']=True
                log(f'이전 목록으로 연결 · {p.name} → {stable}')
        except Exception as exc:item['error']=str(exc)
        results.append(item)
    results.extend(studio_items(catalog,modroot,log))
    return results

def script_bytes(ob):
    data=ob.m_Script
    return data.encode('utf-8','surrogateescape') if isinstance(data,str) else bytes(data)

def prepare(catalog,item,base,stage):
    import leader_override
    original_sha=item["source_sha"]
    item=leader_override.effective(item)
    # Read-only batch checks validate the manifest at the batch boundaries.
    if stage is not None:catalog.ensure_current()
    entry=catalog.resolve(item['stable_name']);source=Path(item['source']);target=catalog.path(entry)
    raw=source.read_bytes()
    if digest(raw)!=item['source_sha']:raise ValueError('MOD 원본이 분류 이후 변경되었습니다. MOD를 다시 분류하세요.')
    before=target.read_bytes();oldbase=bytes.fromhex(item['base'])
    decoded=bundle.decrypt_bytes(raw,oldbase,item['key'])
    mod=UnityPy.load(decoded);current=load_bundle(before,base,entry['key'])
    bundle_names=list(objects(mod,'AssetBundle'))
    if bundle_names!=[entry['name']+'.a']:raise ValueError('MOD 내부 이름과 현재 패치의 대상 이름이 다릅니다.')
    old=objects(mod,'Texture2D');new=objects(current,'Texture2D')
    oldtext=objects(mod,'TextAsset');newtext=objects(current,'TextAsset')
    missing=[dict(type=kind,name=name) for kind,original,replacement in
             [('Texture2D',new,old),('TextAsset',newtext,oldtext)] for name in sorted(set(original)-set(replacement))]
    previous_warning=item.get('resource_warning',{})
    item['resource_warning']=dict(signature=catalog.signature,missing_resources=missing,applicable=False)
    if missing:validate_mod_resources(mod)
    for name in set(newtext)&set(oldtext):
        if name.endswith('.skel'):
            oldversion=re.search(rb'[34]\.[0-9]+\.[0-9]+',script_bytes(oldtext[name])[:50])
            newversion=re.search(rb'[34]\.[0-9]+\.[0-9]+',script_bytes(newtext[name])[:50])
            if oldversion and newversion and oldversion.group().split(b'.')[:2]!=newversion.group().split(b'.')[:2]:
                raise ValueError('Spine 버전이 달라 이 MOD를 그대로 옮길 수 없습니다: '+name)
    # Preserve author-provided skeleton/atlas/texture sets, including custom
    # dimensions. Replacing just a PNG would break these deliberately repacked MODs.
    same=set(old)==set(new) and set(oldtext)==set(newtext)
    for name,src in old.items():
        payload=src.get_image_data()
        if not payload:raise ValueError('MOD 텍스처 데이터가 비어 있습니다: '+name)
        dst=new.get(name)
        if dst is None or (src.m_Width,src.m_Height,src.m_TextureFormat)!=(dst.m_Width,dst.m_Height,dst.m_TextureFormat) or payload!=dst.get_image_data():same=False
    for name,src in oldtext.items():
        if name not in newtext or script_bytes(src)!=script_bytes(newtext[name]):same=False
    cleanup=None
    oldhash=item['old_hash']
    if not item.get('studio_slot') and oldhash not in catalog.byhash:
        oldpath=catalog.path({'hash':oldhash})
        if oldpath.exists() and digest(oldpath.read_bytes())==original_sha:
            cleanup=dict(path=str(oldpath),sha=original_sha,hash=oldhash)
    saved_warning=previous_warning
    if same and saved_warning.get('signature')==catalog.signature:
        missing=saved_warning.get('missing_resources',missing)
    item['resource_warning']=dict(signature=catalog.signature,missing_resources=missing,applicable=True)
    warning=dict(missing_resources=missing,missing_count=len(missing))
    if stage is None:
        return dict(status='이미 적용됨' if same else '적용 준비 완료',before_sha=digest(before),cleanup=bool(cleanup),**warning)
    if same:return dict(status='이미 적용됨',stable_name=entry['name'],target=str(target),before_sha=digest(before),cleanup=cleanup,**warning)
    encoded=bundle.decrypt_bytes(decoded,base,entry['key'])
    if bundle.decrypt_bytes(encoded,base,entry['key'])!=decoded:raise ValueError('현재 패치용 번들의 무결성 검증에 실패했습니다.')
    stage=Path(stage);stage.mkdir(parents=True,exist_ok=True);out=stage/(entry['hash']+'.bundle');out.write_bytes(encoded)
    return dict(status='적용 준비 완료',stable_name=entry['name'],target=str(target),before_sha=digest(before),after_sha=digest(encoded),staged=str(out),manifest_signature=catalog.signature,source=str(source),method='스켈레톤·아틀라스·텍스처 세트 이식',cleanup=cleanup,**warning)

def validate_mod_resources(env):
    """A smaller authored bundle is valid when its own references remain intact."""
    for obj in env.objects:
        try:tree=obj.read_typetree()
        except Exception as exc:raise ValueError('MOD 내부 참조를 검증하지 못했습니다: '+obj.type.name) from exc
        def walk(value):
            if isinstance(value,dict):
                if value.get('m_FileID')==0 and value.get('m_PathID') and value['m_PathID'] not in obj.assets_file.objects:
                    raise ValueError('MOD 내부에서 참조하는 구성 파일이 없습니다: '+str(value['m_PathID']))
                for child in value.values():walk(child)
            elif isinstance(value,list):
                for child in value:walk(child)
        walk(tree)
    textures=objects(env,'Texture2D')
    for name,text in objects(env,'TextAsset').items():
        if not name.endswith('.atlas'):continue
        for page in re.findall(rb'(?m)^([^\r\n]+\.(?:png|jpg|jpeg))\r?$',script_bytes(text)):
            texture=Path(page.decode('utf-8').replace('\\','/')).stem
            if texture not in textures:raise ValueError('MOD 아틀라스의 이미지가 없습니다: '+texture)

def guard_game_closed():
    if sys.platform=='win32':
        result=subprocess.run(['tasklist','/FI','IMAGENAME eq ShadowverseWB.exe','/FO','CSV','/NH'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
        if b'shadowversewb.exe' in result.stdout.lower():raise ValueError('게임을 완전히 종료한 뒤 적용 또는 복원해주세요.')

def apply_plan(catalog,plans,backup_root,*,compact=False):
    guard_game_closed()
    catalog.ensure_current();todo=[p for p in plans if p['status']=='적용 준비 완료']
    cleanups=[copy.deepcopy(p['cleanup']) for p in plans if p.get('cleanup')]
    if not todo and not cleanups:return None
    for item in cleanups:
        if item['hash'] in catalog.byhash or catalog.path({'hash':item['hash']}).resolve()!=Path(item['path']).resolve():raise ValueError('옛 파일이 현재 패치에서 참조되어 정리를 중단했습니다.')
        if digest(Path(item['path']).read_bytes())!=item['sha']:raise ValueError('옛 파일 내용이 달라져 정리를 중단했습니다.')
    # All files are checked before any write. Keep per-file progress for crash recovery.
    for plan in todo:
        entry=catalog.resolve(plan['stable_name'])
        if Path(plan['target']).resolve()!=catalog.path(entry).resolve():raise ValueError('패치 대상 경로가 변경되었습니다.')
        if digest(Path(plan['target']).read_bytes())!=plan['before_sha']:raise ValueError('검사 이후 설치 파일이 변경되었습니다. 다시 검사하세요.')
        if digest(Path(plan['staged']).read_bytes())!=plan['after_sha']:raise ValueError('준비된 MOD 파일의 무결성 검사에 실패했습니다.')
    session=Path(backup_root)/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]);session.mkdir(parents=True)
    record=dict(dat=str(catalog.dat),manifest_signature=catalog.signature,plans=copy.deepcopy(todo),completed=[],cleanups=cleanups,cleanup_completed=[],state='backing_up')
    for i,plan in enumerate(record['plans']):
        backup=session/f'{i:03}.before';shutil.copy2(plan['target'],backup);plan['backup']=str(backup)
        if digest(backup.read_bytes())!=plan['before_sha']:raise ValueError('적용 전 백업 검증 실패')
    for i,item in enumerate(cleanups):
        backup=session/f'{i:03}.orphan';shutil.copy2(item['path'],backup);item['backup']=str(backup)
        if digest(backup.read_bytes())!=item['sha']:raise ValueError('옛 파일 백업 검증 실패')
    record['state']='applying';write_json(session/'session.json',record)
    # Large card batches use the complete, durable plan as the recovery journal.
    # restore() verifies each file against both versions even after process termination.
    try:
        for i,plan in enumerate(record['plans']):
            # Log intent before replacement; recovery verifies the exact resulting digest.
            record['pending']=i
            if not compact:write_json(session/'session.json',record)
            if digest(Path(plan['target']).read_bytes())!=plan['before_sha']:raise ValueError('교체 직전 파일 변경')
            target=Path(plan['target']);temp=target.with_name(target.name+'.swap-'+uuid.uuid4().hex[:8])
            try:shutil.copyfile(plan['staged'],temp);os.replace(temp,target)
            finally:temp.unlink(missing_ok=True)
            record['completed'].append(i);record['pending']=None
            if not compact:write_json(session/'session.json',record)
        for i,item in enumerate(cleanups):
            record['cleanup_pending']=i;write_json(session/'session.json',record)
            if digest(Path(item['path']).read_bytes())!=item['sha']:raise ValueError('정리 직전 옛 파일 내용이 바뀌었습니다.')
            Path(item['path']).unlink();record['cleanup_completed'].append(i);record['cleanup_pending']=None
            write_json(session/'session.json',record)
        record['state']='applied';write_json(session/'session.json',record)
    except Exception:
        record['state']='incomplete';write_json(session/'session.json',record)
        if compact:restore(catalog,session/'session.json')
        raise
    return session/'session.json'

def prepare_restore(catalog,session):
    catalog.ensure_current();path=Path(session);record=json.loads(path.read_text(encoding='utf-8'))
    if record.get('state') in ('rolled_back','rollback_incomplete'):raise ValueError('취소된 일괄 작업의 백업입니다.')
    if record['manifest_signature']!=catalog.signature or Path(record['dat']).resolve()!=catalog.dat:raise ValueError('다른 패치 또는 다른 설치 폴더의 백업입니다. 복원하지 않습니다.')
    todo=[]
    for p in record['plans']:
        actual=catalog.path(catalog.resolve(p['stable_name']))
        if actual.resolve()!=Path(p['target']).resolve():raise ValueError('백업 대상 경로가 일치하지 않습니다.')
        now=digest(actual.read_bytes())
        if now==p['before_sha']:continue
        if now!=p['after_sha']:raise ValueError('설치 파일이 추가로 변경되어 복원을 중단했습니다.')
        if digest(Path(p['backup']).read_bytes())!=p['before_sha']:raise ValueError('백업 무결성 검사 실패')
        todo.append((actual,p))
    for old in record.get('cleanups',[]):
        path_old=catalog.path({'hash':old['hash']})
        if old['hash'] in catalog.byhash or path_old.resolve()!=Path(old['path']).resolve():raise ValueError('옛 파일 경로가 현재 패치와 충돌합니다.')
        if path_old.exists() and digest(path_old.read_bytes())!=old['sha']:raise ValueError('옛 파일 위치에 다른 내용이 있어 복원을 중단했습니다.')
        if digest(Path(old['backup']).read_bytes())!=old['sha']:raise ValueError('옛 파일 백업 무결성 검사 실패')
    return path,record,todo

def restore(catalog,session):
    guard_game_closed()
    path,record,todo=prepare_restore(catalog,session)
    for actual,p in todo:
        temp=actual.with_name(actual.name+'.restore-'+uuid.uuid4().hex[:8])
        try:shutil.copyfile(p['backup'],temp);os.replace(temp,actual)
        finally:temp.unlink(missing_ok=True)
    for old in record.get('cleanups',[]):
        oldpath=Path(old['path']);oldpath.parent.mkdir(parents=True,exist_ok=True)
        if not oldpath.exists():
            temp=oldpath.with_name(oldpath.name+'.restore-'+uuid.uuid4().hex[:8])
            try:shutil.copyfile(old['backup'],temp);os.replace(temp,oldpath)
            finally:temp.unlink(missing_ok=True)
    record['state']='restored';write_json(path,record)
